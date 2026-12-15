"""Type handlers: what counts as the content of an object (DESIGN.md, section 3.3).

A handler describes one class. Attributes it doesn't know are still compared, under their own name, so that nothing
is ever called "same" because a handler overlooked it.
"""

import logging
from importlib import import_module
from importlib import metadata

from AccessControl.Permission import getPermissions
from Acquisition import aq_base
from ZODB.broken import Broken

from Products.ZInSync.content import CannotCompare
from Products.ZInSync.content import class_name
from Products.ZInSync.content import clean_state
from Products.ZInSync.content import fingerprint
from Products.ZInSync.content import plain
from Products.ZInSync.wire import CannotCopy
from Products.ZInSync.wire import encode

LOG = logging.getLogger("Products.ZInSync")
GROUP = "zinsync.types"

# Never content: identity, ownership, locks and caches. Local roles are reported on their own.
IGNORED = frozenset((
	"id", "__name__", "_owner", "__ac_local_roles__", "_dav_writelocks",
	"_EtagSupport__etag", "_properties", "__allow_groups__", "_filepath",
))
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
	derived or belong to one server. text: labels of source text shown as a line diff. exact: True when every
	difference found is a real one; False reports "unknown" instead of "different".
	"""

	classes = ()
	labels = {}
	ignored = ()
	text = ()
	exact = True
	folder = False
	connection = False           # belongs to one server, so it takes part only where the administrator allows it
	change_permission = "Manage properties"      # needed to update an object of this type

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
		base = aq_base(obj)
		state = base.__getstate__()
		if not isinstance(state, dict):
			raise CannotCompare("its stored state is not a dictionary")
		state = clean_state(state)
		for name in (*IGNORED, *self.ignored):
			state.pop(name, None)
		if self.folder:
			for name in ("_objects", *self.children(base)):
				state.pop(name, None)
		result = {}
		self._properties(base, state, result)
		self._permissions(state, result)
		result.update(self.extra(base, state))
		for name, value in state.items():
			default = getattr(type(base), name, _MISSING)
			if default is not _MISSING and type(default) is type(value) and default == value:
				continue            # stored, but the same as not stored
			result[self.labels.get(name, f"attribute {name}")] = plain(value)
		return result

	# Copying (DESIGN.md, section 4.5)

	def kept(self, obj):
		"""Attributes that a copy never carries and an update leaves alone."""
		names = {*IGNORED, *self.ignored} - {"_properties"}
		if self.folder:
			names.update(("_objects", *self.children(aq_base(obj))))
		return names

	def pack(self, obj):
		"""{attribute: encoded value} of everything that is copied."""
		base = aq_base(obj)
		kept = self.kept(base)
		result = {}
		for name, value in clean_state(base.__getstate__()).items():
			if name not in kept:
				try:
					result[name] = encode(value)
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

	def __init__(self, folder=False):
		self.folder = folder


class BrokenObject(CannotCompare):
	pass


_registry = None


def register(handler):
	for name in handler.classes:
		_registry[name] = handler


def registry():
	global _registry
	if _registry is None:
		from Products.ZInSync.handlers import zope_types
		_registry = {}
		for cls in zope_types.HANDLERS:
			register(cls())
		for entry in metadata.entry_points(group=GROUP):
			try:
				register(entry.load()())
			except Exception:
				LOG.exception("type handler %s can't be loaded: its types are compared without it", entry.name)
	return _registry


def copy_handler(name):
	"""(handler, class) for a full class name, only if a handler names it. CannotCopy otherwise: no other class is ever looked up."""
	handler = registry().get(name)
	if handler is None:
		raise CannotCopy("there is no handler for this type, so it can be compared but not copied")
	module, _, attribute = name.rpartition(".")
	try:
		return handler, getattr(import_module(module), attribute)
	except (ImportError, AttributeError):
		raise CannotCopy("its product is not installed on the receiving server") from None


def is_folder(obj):
	base = aq_base(obj)
	return bool(getattr(base, "isPrincipiaFolderish", 0)) and hasattr(base, "objectIds") and hasattr(base, "_getOb")


def handler_for(obj):
	handler = registry().get(class_name(obj))
	if handler is None:
		return GenericHandler(is_folder(obj))
	return handler


def copyable_types():
	"""[(full class name, name shown to people)] of what can be copied on this server, sorted by name."""
	result = []
	for name in registry():
		try:
			_, cls = copy_handler(name)
		except CannotCopy:
			continue                # its product is not installed
		result.append((name, str(getattr(cls, "meta_type", "") or name).strip()))
	return sorted(result, key=lambda t: t[1].lower())


def excluded(obj, connections=False):
	"""Why an object is listed but never compared, or "" if it is. connections: the administrator's setting for
	database connections and mail hosts. User folders and ZInSync objects are always excluded."""
	base = aq_base(obj)
	meta_type = str(getattr(base, "meta_type", "")).strip()
	if meta_type == "ZInSync":
		return "a ZInSync object belongs to one server"
	if getattr(base, "isAUserFolder", 0) or getattr(base, "id", None) == "acl_users" or meta_type in ("User Folder", "Pluggable Auth Service"):
		return "users belong to one server"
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
		return handler.content(obj), handler.exact
	except CannotCompare:
		raise
	except Exception as exc:
		LOG.exception("content of %s can't be read", class_name(obj))
		raise CannotCompare(f"reading it failed ({type(exc).__name__})") from None


def object_fingerprint(obj, content):
	return fingerprint([class_name(obj), content])


def local_roles(obj):
	base = aq_base(obj)
	roles = getattr(base, "__ac_local_roles__", None) or {}
	if callable(roles):
		roles = roles() or {}
	return {str(user): sorted(str(r) for r in names) for user, names in roles.items()}
