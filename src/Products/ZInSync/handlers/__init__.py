"""Type handlers: what counts as the content of an object (DESIGN.md, section 3.3).

A handler describes one class. Attributes it doesn't know are still compared, under their own name, so that nothing
is ever called "same" because a handler overlooked it.
"""

import logging
import threading
from contextlib import contextmanager
from functools import wraps
from importlib import import_module
from importlib import metadata

from AccessControl.Permission import getPermissions
from Acquisition import aq_base
from Acquisition import aq_inner
from Acquisition import aq_parent
from OFS.SimpleItem import Item
from ZODB.broken import Broken

from Products.ZInSync.content import CannotCompare
from Products.ZInSync.content import class_name
from Products.ZInSync.content import clean_state
from Products.ZInSync.content import fingerprint
from Products.ZInSync.content import plain
from Products.ZInSync.wire import ITSELF
from Products.ZInSync.wire import ITSELF_CODE
from Products.ZInSync.wire import CannotCopy
from Products.ZInSync.wire import decode
from Products.ZInSync.wire import encode
from Products.ZInSync.wire import loaded_class

LOG = logging.getLogger("Products.ZInSync")
GROUP = "zinsync.types"
NO_HANDLER = "there is no handler for this type, so it can be compared but not copied. Make one in the Handlers tab"

# Never content: identity, ownership, locks and caches. Local roles are reported on their own.
IGNORED = frozenset((
	"id", "__name__", "_owner", "__ac_local_roles__", "_dav_writelocks",
	"_EtagSupport__etag", "_properties", "__allow_groups__", "_filepath",
))
HOOKS = ("__before_traverse__", "__before_publishing_traverse__")          # what objects such as a Virtual Host Monster or Browser Id Manager add to their folder
CACHES = "__ZCacheManager_ids__"          # the ids of the cache managers in a folder
SECRET_WORDS = ("password", "passwd", "secret", "token", "key", "credential", "pwd")
_MISSING = object()


def permission_names():
	return {"_" + "".join(c if c.isalnum() or c == "_" else "_" for c in row[0]) + "_Permission": row[0] for row in getPermissions()}


def is_secret(name):
	name = name.lower()
	return any(word in name for word in SECRET_WORDS)


class TypeHandler:
	"""Base of all handlers.

	classes: full class names it describes. labels: attribute -> name shown to people. ignored: attributes that are
	derived from others. own: attributes that belong to one server: never compared or copied, but kept in backups. only_new: attributes
	a new copy starts with; after that each server has its own. inner: full names of classes whose objects are stored as part of this one.
	text: labels of source text shown as a line diff. exact: True when every difference found is a real one; False reports "unknown" instead of "different".
	"""

	classes = ()
	labels = {}
	ignored = ()
	own = ()
	only_new = ()
	inner = ()
	method = ""                 # how fingerprints are made, if it can differ between servers
	extra_label = "bindings"    # for people: what pack_extra() holds
	text = ()
	exact = True
	folder = False
	connection = False           # belongs to one server, so it takes part only where the administrator allows it
	change_permission = "Manage properties"      # needed to update an object of this type
	add_permission = ""         # needed to add one, besides Zope's permission for adding the type
	advice = ""                 # for people: what to do after a transfer

	def children(self, obj):
		"""Ids of the sub-objects, or None when the type holds none."""
		return list(obj.objectIds()) if self.folder else None

	def ordered(self, obj):
		"""True when the order of the sub-objects means something."""
		return False

	def extra(self, obj, state):
		"""Content that isn't simply an attribute: {label: value}. May remove what it covered from state."""
		return {}

	def content(self, obj):
		"""{label: plain value} of everything that counts."""
		result, state = self.parts(obj)
		for name, value in state.items():
			result[self.labels.get(name, f"attribute {name}")] = plain(value, aq_base(obj))
		return result

	def parts(self, obj):
		"""({label: plain value} of properties, permissions and extras, {attribute: value} of the rest)."""
		base = aq_base(obj)
		state = base.__getstate__()
		if not isinstance(state, dict):
			raise CannotCompare("its stored state is not a dictionary")
		state = clean_state(state)
		for name in (*IGNORED, *self.ignored, *self.own, *self.only_new):
			state.pop(name, None)
		if self.folder:
			for name in ("_objects", *self.children(base), *self.links(base)):
				state.pop(name, None)
		result = {}
		self._properties(base, state, result)
		self._permissions(state, result)
		result.update(self.extra(base, state))
		for name, value in list(state.items()):
			default = getattr(type(base), name, _MISSING)
			if default is not _MISSING and type(default) is type(value) and default == value:
				del state[name]            # stored, but the same as not stored
		return result, state

	def links(self, base):
		"""Attributes of a folder that objects in it have put there: hooks, and links to themselves. They put them there again wherever they are added."""
		found = []
		state = base.__getstate__()
		if HOOKS[0] in state:
			inside = {str(getattr(aq_base(o), "meta_type", "")).replace(" ", "") for o in base.objectValues()}
			if all(str(handle).replace(" ", "") in inside for _, handle in state[HOOKS[0]]):          # any other hook was set by hand: it stays visible
				found += [name for name in HOOKS if name in state]
		if CACHES in state and set(state[CACHES]) <= set(base.objectIds()):
			found.append(CACHES)
		for name, value in state.items():
			if isinstance(value, Item) and name != "_tree":
				try:
					inside = aq_base(base._getOb(value.getId()))
				except (AttributeError, KeyError):
					continue
				if inside is aq_base(value):
					found.append(name)
		return found

	def partly(self, obj):
		"""Why this object can't be compared reliably or copied, although its type can. "" if it can."""
		return ""

	def left_out(self, obj):
		"""Names of values that are not compared because they can't be copied."""
		return []

	def secret(self, label):
		"""Is the value behind this label kept off every page?"""
		return is_secret(label)

	# Copying (DESIGN.md, section 4.5)

	def kept(self, obj, adding=False):
		"""Attributes that a copy never carries and an update leaves alone."""
		names = {*IGNORED, *self.ignored, *self.own} - {"_properties"}
		if not adding:
			names.update(self.only_new)
		if self.folder:
			names.update(("_objects", *self.children(aq_base(obj)), *self.links(aq_base(obj))))
		return names

	def needs_whole(self, obj):
		"""True when a backup must be a complete copy, because pack() leaves something out that can't be made again."""
		return any(name in aq_base(obj).__getstate__() for name in ((*self.own, HOOKS[0]) if self.folder else self.own))

	def unpack(self, value):
		return ITSELF if value == ITSELF_CODE else decode(value, self.inner)

	def pack(self, obj, adding=False):
		"""{attribute: encoded value} of everything that is copied. adding: for a new object."""
		base = aq_base(obj)
		kept = self.kept(base, adding)
		result = {}
		for name, value in clean_state(base.__getstate__()).items():
			if name not in kept:
				try:
					result[name] = ITSELF_CODE if aq_base(value) is base else encode(value, self.inner, base)
				except CannotCopy as exc:
					raise CannotCopy(f"its attribute {name} can't be copied: {exc}") from None
		return result

	def pack_extra(self, obj):
		"""Further plain values that rebuild() needs."""
		return {}

	def data(self, obj):
		"""(size, iterator of bytes) of a large content that is copied apart from the attributes."""
		return 0, ()

	def create(self, cls, id):
		"""A new, empty object."""
		return cls(id)

	def rebuild(self, obj, extra, data):
		"""Make everything derived from the copied attributes. obj is in its folder already; data is a file."""

	def finish(self, obj, extra):
		"""What can be made only when all objects of the transfer are in their place."""

	def say_extra(self, extra):
		"""What pack_extra() holds, for the person who approves."""
		text = ", ".join(f"{k}: {v}" for k, v in extra.items()) if isinstance(extra, dict) else str(extra)
		return text if len(text) <= 300 else text[:300] + "…"

	def _properties(self, base, state, result):
		if not hasattr(base, "propertyMap"):
			return
		fixed = {p["id"] for p in getattr(type(base), "_properties", ())}
		for prop in base.propertyMap():
			name = prop["id"]
			if name in fixed:
				continue            # part of the type: compared as an attribute
			value = state.pop(name, getattr(type(base), name, None))
			result[f"property {name}"] = [str(prop.get("type", "string")), plain(value), str(prop.get("select_variable", ""))]

	def _permissions(self, state, result):
		names = None
		for attribute in [a for a in state if a.startswith("_") and a.endswith("_Permission")]:
			names = names or permission_names()
			value = state.pop(attribute)
			if isinstance(value, (list, tuple)):
				# a list adds to the roles of the folder above, a tuple replaces them
				value = ["and inherited" if isinstance(value, list) else "only", sorted(str(role) for role in value)]
			result[f"permission {names.get(attribute, attribute)}"] = plain(value)
		for attribute, label in (("_proxy_roles", "proxy roles"), ("__ac_roles__", "roles defined here")):
			value = state.pop(attribute, None)
			if value:
				result[label] = sorted(str(role) for role in value)


class GenericHandler(TypeHandler):
	"""Any type without its own handler: equal content is "same", anything else is "unknown"."""

	exact = False
	method = "?"

	def __init__(self, folder=False):
		self.folder = folder

	def needs_whole(self, obj):
		return True


class BrokenObject(CannotCompare):
	pass


_registry = None


def register(handler):
	for name in handler.classes:
		_registry[name] = handler


def registry():
	global _registry
	if _registry is None:
		from Products.ZInSync.handlers import catalogs
		from Products.ZInSync.handlers import zope_types
		_registry = {}
		for cls in (*zope_types.HANDLERS, *catalogs.HANDLERS):
			register(cls())
		for entry in metadata.entry_points(group=GROUP):
			try:
				register(entry.load()())
			except Exception:
				LOG.exception("type handler %s can't be loaded: its types are compared without it", entry.name)
	return _registry


# The handlers made in the Handlers tab belong to one ZInSync object. It names itself here while it works.

_working = threading.local()


@contextmanager
def working_for(zinsync):
	previous = getattr(_working, "zinsync", None), getattr(_working, "described", None)
	_working.zinsync, _working.described = zinsync, None
	try:
		yield
	finally:
		_working.zinsync, _working.described = previous


def in_context(method):
	"""For methods of a ZInSync object that compare or copy."""
	@wraps(method)
	def wrapped(self, *args, **kw):
		with working_for(self):
			return method(self, *args, **kw)
	return wrapped


def zinsyncs_allowed():
	"""The administrator's setting for ZInSync objects other than the one at work."""
	return bool(getattr(getattr(_working, "zinsync", None), "zinsyncs", False))


def described():
	"""{full class name: handler} made in the Handlers tab."""
	zinsync = getattr(_working, "zinsync", None)
	if zinsync is None:
		return {}
	if _working.described is None:
		_working.described = zinsync.own_handlers()
	return _working.described


def find(name):
	"""The handler of a class, or None. One that comes with a product goes first."""
	return registry().get(name) or described().get(name)


def copy_handler(name):
	"""(handler, class) for a full class name, only if a handler names it. CannotCopy otherwise: no other class is ever looked up."""
	handler = find(name)
	if handler is None:
		raise CannotCopy(NO_HANDLER)
	if name not in registry():
		return handler, loaded_class(name)
	module, _, attribute = name.rpartition(".")
	try:
		return handler, getattr(import_module(module), attribute)
	except (ImportError, AttributeError):
		raise CannotCopy("its product is not installed on the receiving server") from None


def is_folder(obj):
	base = aq_base(obj)
	return bool(getattr(base, "isPrincipiaFolderish", 0)) and hasattr(base, "objectIds") and hasattr(base, "_getOb")


def handler_for(obj):
	handler = find(class_name(obj))
	if handler is None:
		return GenericHandler(is_folder(obj))
	return handler


def copyable_types():
	"""[(full class name, name shown to people)] of what can be copied on this server, sorted by name."""
	result = []
	for name in {**described(), **registry()}:
		try:
			_, cls = copy_handler(name)
		except CannotCopy:
			continue                # its product is not installed
		result.append((name, str(getattr(cls, "meta_type", "") or name).strip()))
	return sorted(result, key=lambda t: t[1].lower())


def _temporary(obj):
	"""A Temporary Folder shows itself as the folder in memory. What its container has stored tells what it is."""
	base = aq_base(obj)
	if str(getattr(base, "meta_type", "")).strip() in ("Temporary Folder", "Broken Temporary Folder"):
		return True
	container = aq_base(aq_parent(aq_inner(obj)))
	stored = getattr(container, "__dict__", {}).get(getattr(base, "id", None)) if is_folder(obj) else None
	return stored is not None and type(stored).__module__.startswith("Products.TemporaryFolder.")


def excluded(obj, connections=False):
	"""Why an object is listed but never compared, or "" if it is. connections: the administrator's setting for
	database connections and mail hosts. User folders, Temporary Folders and the ZInSync object at work are always excluded."""
	base = aq_base(obj)
	meta_type = str(getattr(base, "meta_type", "")).strip()
	if meta_type == "ZInSync":
		me = aq_base(getattr(_working, "zinsync", None))
		if me is None or not me.zinsyncs or me is base or me._p_oid is not None and me._p_oid == base._p_oid:
			return "a ZInSync object belongs to one server"
	if getattr(base, "isAUserFolder", 0) or getattr(base, "id", None) == "acl_users" or meta_type in ("User Folder", "Pluggable Auth Service"):
		return "users belong to one server"
	if _temporary(obj):
		return "a Temporary Folder exists only in the memory of one server: add it on the other one by hand"
	if connections:
		return ""
	if getattr(base, "_isAnSQLConnection", None):
		return "a database connection belongs to one server"
	if meta_type == "Mail Host" or getattr(registry().get(class_name(obj)), "connection", False):
		return "a mail host belongs to one server"
	return ""


def describe(obj):
	"""(content, exact) of an object. CannotCompare when it can't be read reliably."""
	if isinstance(aq_base(obj), Broken):
		raise BrokenObject("its product is not installed on this server")
	handler = handler_for(obj)
	try:
		return handler.content(obj), handler.exact and not handler.partly(obj)
	except CannotCompare:
		raise
	except Exception as exc:
		LOG.exception("content of %s can't be read", class_name(obj))
		raise CannotCompare(f"reading it failed ({type(exc).__name__})") from None


def object_fingerprint(obj, content):
	"""Starts with the method, if it can differ between servers: then two fingerprints say nothing about each other."""
	method = handler_for(obj).method
	return (f"{method}:" if method else "") + fingerprint([class_name(obj), content])


def same_method(one, other):
	return one.rpartition(":")[0] == other.rpartition(":")[0]


def local_roles(obj):
	base = aq_base(obj)
	roles = getattr(base, "__ac_local_roles__", None) or {}
	if callable(roles):
		roles = roles() or {}
	return {str(user): sorted(str(r) for r in names) for user, names in roles.items() if names}
