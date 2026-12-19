"""The ZInSync object: settings, paired servers and comparing."""

import hashlib
import hmac
import secrets
import time

from AccessControl import ClassSecurityInfo
from AccessControl import getSecurityManager
from AccessControl.class_init import InitializeClass
from AccessControl.Permissions import view_management_screens
from Acquisition import aq_base
from Acquisition import aq_inner
from Acquisition import aq_parent
from App.special_dtml import DTMLFile
from BTrees.LOBTree import LOBTree
from BTrees.OOBTree import OOBTree
from OFS.SimpleItem import SimpleItem
from zExceptions import Forbidden
from ZPublisher import zpublish

from Products.ZInSync import client
from Products.ZInSync import compare
from Products.ZInSync import handlers
from Products.ZInSync import rpc
from Products.ZInSync import signing
from Products.ZInSync import source
from Products.ZInSync.content import ENCODING_VERSION
from Products.ZInSync.handler_pages import HandlerPages
from Products.ZInSync.jobs import Jobs
from Products.ZInSync.scripting import Scripting
from Products.ZInSync.transfer import NoBaseFolder
from Products.ZInSync.zmi import ManagementPages

SCHEMA_VERSION = 3             # 2: _jobs, _history; 3: _own_handlers, _offers
DEFAULT_ID = "zinsync"
COMPARING = 600                # seconds for the list of objects of the other server
SLOW = 180                     # seconds to wait at least while the other server checks or applies a transfer

manage_addZInSyncForm = DTMLFile("www/add", globals())
manage_addZInSyncForm.__name__ = "manage_addZInSyncForm"


@zpublish(methods="POST")
def manage_addZInSync(self, id=DEFAULT_ID, title="", REQUEST=None):
	"""Add a ZInSync object. A new one knows no other server and accepts nothing."""
	id = str(id).strip() or DEFAULT_ID
	self._setObject(id, ZInSync(id, str(title).strip()))
	if REQUEST is not None:
		REQUEST.RESPONSE.redirect(f"{self._getOb(id).absolute_url()}/manage_servers")


def _text(value, limit=500):
	return value[:limit] if isinstance(value, str) else ""


def clean_entry(raw, parts):
	"""An entry received from another server, reduced to the fields and types expected. None if it isn't usable."""
	if not isinstance(raw, dict) or not isinstance(raw.get("path"), str):
		return None
	try:
		below = compare.split_path(raw["path"])
	except ValueError:
		return None
	if below[:len(parts)] != parts:
		return None
	entry = {"path": "/".join(below), "type": _text(raw.get("type")), "class": _text(raw.get("class"))}
	stamp = raw.get("modified")
	entry["modified"] = float(stamp) if isinstance(stamp, (int, float)) and 0 <= stamp < 1e11 else 0.0
	for name in ("denied", "folder", "exact"):
		entry[name] = raw.get(name) is True
	for name in ("excluded", "problem", "fingerprint", "roles", "why", "left_out"):
		if raw.get(name):
			entry[name] = _text(raw[name])
	if isinstance(raw.get("order"), list):
		entry["order"] = [i for i in raw["order"] if isinstance(i, str)]
	if not (entry["denied"] or entry.get("excluded") or entry.get("problem") or entry.get("fingerprint")):
		entry["problem"] = "no fingerprint received"
	return entry


class ZInSync(ManagementPages, HandlerPages, Scripting, Jobs, SimpleItem):
	"""Compares the folder it is placed in with the same folder on other Zope servers, and copies between them."""

	meta_type = "ZInSync"
	zmi_icon = "fas fa-exchange-alt"
	security = ClassSecurityInfo()
	security.declareObjectProtected(view_management_screens)

	title = ""
	base_path = ""               # below the folder that holds this object; "" is that folder itself
	timeout = 30
	max_objects = 20000
	connections = False          # also compare and copy database connections and mail hosts
	zinsyncs = False             # also compare and copy other ZInSync objects, without their servers and keys
	_schema_version = 0

	manage_options = (
		{"label": "Overview", "action": "manage_overview"},
		{"label": "Compare", "action": "manage_compare"},
		{"label": "Approval", "action": "manage_approvals"},
		{"label": "History", "action": "manage_history"},
		{"label": "Servers", "action": "manage_servers"},
		{"label": "Handlers", "action": "manage_handlers"},
		{"label": "Settings", "action": "manage_settings"},
	) + SimpleItem.manage_options + (
		{"label": "About", "action": "manage_about"},
	)

	def __init__(self, id, title=""):
		self.id = id
		self.title = title
		self._peers = OOBTree()             # id -> Peer
		self._baselines = OOBTree()         # peer id -> OOBTree path -> fingerprint when last equal
		self._baseline_version = ENCODING_VERSION
		self._renew_identity()
		self._upgrade()

	security.declarePrivate("_upgrade")

	def _upgrade(self):
		"""Bring an object made by an older version up to date. Cheap when there is nothing to do."""
		if self._schema_version >= SCHEMA_VERSION:
			return
		for name, kind in (("_jobs", OOBTree), ("_history", LOBTree), ("_own_handlers", OOBTree), ("_offers", OOBTree)):
			if name not in self.__dict__:
				setattr(self, name, kind())
		self._schema_version = SCHEMA_VERSION

	security.declarePrivate("_renew_identity")

	def _renew_identity(self):
		self._server_id = secrets.token_hex(16)
		self._form_key = secrets.token_bytes(32)

	security.declarePrivate("manage_afterClone")

	def manage_afterClone(self, item):
		"""A copy is another server entry point: it starts without the original's identity, servers and keys."""
		self._renew_identity()
		self._peers = OOBTree()
		self._baselines = OOBTree()
		self._jobs = OOBTree()
		self._history = LOBTree()
		self._offers = OOBTree()

	@security.protected(view_management_screens)
	@zpublish
	def index_html(self, REQUEST=None):
		"""Nothing to see on the website: managers go to the overview in the ZMI, everybody else is asked to log in."""
		if REQUEST is not None:
			REQUEST.RESPONSE.redirect(f"{self.absolute_url()}/manage_overview")
		return ""

	# Entry point for paired servers

	security.declarePublic("rpc")

	@zpublish(methods="POST")
	def rpc(self, REQUEST):
		"""Signed requests of paired servers; everything else is refused."""
		return rpc.handle(self, REQUEST)

	security.declarePrivate("server_id", "base", "peer", "peer_by_key", "acting_user", "find_user", "ask")

	def server_id(self):
		return self._server_id

	def base(self):
		"""The folder this object works in. Always the one that holds it, or one below."""
		try:
			return compare.locate(aq_parent(aq_inner(self)), compare.split_path(self.base_path))
		except compare.NotFound:
			# not NotFound: that would look like a folder without objects, and "Make it equal" would delete everything on the other side
			raise NoBaseFolder(f"the base folder {self.base_path}, chosen in the settings of {self.title or self.getId()}, doesn't exist") from None

	def peer(self, peer_id):
		peer = self._peers.get(str(peer_id))
		if peer is None:
			raise ValueError("this server is not in the list")
		return peer

	def peer_by_key(self, key_id):
		for peer in self._peers.values():
			for key in peer.accepted_keys():
				if hmac.compare_digest(signing.key_id(key).encode(), key_id.encode("utf-8", "replace")):
					return peer, key
		return None, None

	def find_user(self, name):
		"""(path of the user folder, user) of the nearest user with this name, or (None, None)."""
		place = aq_parent(aq_inner(self))
		while place is not None:
			folder = getattr(aq_base(place), "acl_users", None)
			if folder is not None:
				folder = folder.__of__(place)
				user = folder.getUser(name)
				if user is not None:
					return "/".join(folder.getPhysicalPath()), user.__of__(folder)
			place = aq_parent(aq_inner(place))
		return None, None

	def acting_user(self, peer):
		if not peer.user_id:
			return None
		path, user = self.find_user(peer.user_id)
		return user if path == peer.user_folder else None

	def ask(self, peer, operation, data, slow=False):
		if not peer.enabled:
			raise client.PeerError("this server is switched off in the Servers tab")
		if not peer.address:
			raise client.PeerError("no address is entered for this server, so only it can ask this one")
		return client.call(peer.address, peer.key, self._server_id, operation, data,
			max(int(self.timeout), SLOW) if slow else int(self.timeout), peer.allow_http)

	# Comparing

	security.declarePrivate("test_peer", "compare_with", "differences_with", "_remote_entries", "_remember", "_baselines_of", "_check_size")

	def test_peer(self, peer):
		"""Ask for the versions. Tries a new key first: a genuine answer shows that the other server has it."""
		for key in [k for k in (peer.next_key, peer.key) if k]:
			try:
				answer = client.call(peer.address, key, self._server_id, "hello", {}, int(self.timeout), peer.allow_http)
			except client.PeerError:
				if key == peer.key:
					raise
				continue
			peer.key_used(key)
			peer.last_seen = time.time()
			return answer

	def _remote_entries(self, peer, path, recursive):
		parts = compare.split_path(path)
		entries, after = [], None
		until = time.monotonic() + COMPARING
		while True:
			if time.monotonic() > until:
				raise client.PeerError("the other server takes too long to list its objects: choose a folder further down")
			answer = self.ask(peer, "compare", {
				"path": path, "recursive": recursive, "after": after, "fingerprint": ENCODING_VERSION,
			})
			received = answer.get("entries")
			if not isinstance(received, list):
				raise client.PeerError("the answer can't be read")
			for raw in received:
				entry = clean_entry(raw, parts)
				if entry is None:
					raise client.PeerError("the answer contains an unusable entry")
				entries.append(entry)
			self._check_size(len(entries))
			following = answer.get("next")
			if following is None:
				return entries
			if not received or not isinstance(following, str) or after is not None and compare.split_path(following) <= compare.split_path(after):
				raise client.PeerError("the answer can't be read")
			after = following

	def _check_size(self, count):
		if count > int(self.max_objects):
			raise client.PeerError(f"more than {self.max_objects} objects: choose a folder further down, or raise the limit in Settings")

	@handlers.in_context
	def compare_with(self, peer, path="", recursive=True):
		"""Rows of compare.compare() for everything below path."""
		path = "/".join(compare.split_path(path))
		try:
			limit = int(self.max_objects) + 1
			here = compare.listing(self.base(), path, recursive, limit=limit, seconds=600, connections=bool(self.connections))["entries"]
		except compare.NotFound:
			here = []
		self._check_size(len(here))
		try:
			there = self._remote_entries(peer, path, recursive)
		except client.PeerNotFound:
			there = []
		if not here and not there:
			raise client.PeerError("this path exists on neither server")
		rows = compare.compare(here, there, self._baselines_of(peer))
		self._remember(peer, rows)
		counts = {}
		for row in rows:
			counts[row["status"]] = counts.get(row["status"], 0) + 1
		peer.last_comparison = (time.time(), path, tuple(sorted(counts.items())))
		return rows

	def _baselines_of(self, peer):
		if self._baseline_version != ENCODING_VERSION:
			self._baselines = OOBTree()
			self._baseline_version = ENCODING_VERSION
		known = self._baselines.get(peer.id)
		if known is None:
			known = self._baselines[peer.id] = OOBTree()
		return known

	def _remember(self, peer, rows):
		"""Equal objects are the starting point to tell later which side changed."""
		known = self._baselines_of(peer)
		for row in rows:
			here, there = row["here"], row["there"]
			if here and there and here.get("fingerprint") and here["fingerprint"] == there.get("fingerprint"):
				if known.get(row["path"]) != here["fingerprint"]:
					known[row["path"]] = here["fingerprint"]

	@handlers.in_context
	def differences_with(self, peer, path):
		"""(details here, details there); {} for a side where the object doesn't exist."""
		path = "/".join(compare.split_path(path))
		try:
			here = source.details(self.base(), path, peer.key, bool(self.connections))
		except compare.NotFound:
			here = {}
		try:
			there = source.clean(self.ask(peer, "source", {"path": path}))
		except client.PeerNotFound:
			there = {}
		if not here and not there:
			raise client.PeerError("this path exists on neither server")
		return here, there

	# Protection of the forms against requests from other websites

	security.declarePrivate("_form_token", "_check_form")

	def _form_token(self):
		user = getSecurityManager().getUser()
		who = "/".join(aq_parent(aq_inner(user)).getPhysicalPath()) if aq_parent(aq_inner(user)) is not None else ""
		return hmac.new(self._form_key, f"{who}:{user.getId()}".encode(), hashlib.sha256).hexdigest()

	def _check_form(self, REQUEST):
		given = REQUEST.form.get("_authenticator", "")
		if not isinstance(given, str) or not hmac.compare_digest(given.encode("utf-8", "replace"), self._form_token().encode()):
			raise Forbidden("missing or wrong form token: reload the page and try again")


InitializeClass(ZInSync)
