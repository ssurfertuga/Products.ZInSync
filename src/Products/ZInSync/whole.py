"""Complete copies: an object exactly as Zope stores it, like an export in the ZMI (DESIGN.md, section 4.7).

For types without a handler, and for backups of what a handler doesn't copy. Stored records are Python pickles. Here they are read by a reader of our own,
that only finds classes of stored objects and a few harmless types, doesn't call constructors and changes nothing but the copy. It lowers the risk, but a server that sends complete copies must be trusted.

Format: for each record its kind ("P" record or "B" file), the id (8 bytes), the length (8 bytes) and the data.
"""

import _codecs
import copyreg
import datetime
import decimal
import io
import pickle
import sys
import tempfile
import types
import uuid
from collections import OrderedDict
from collections import defaultdict
from collections import deque

import transaction
from Acquisition import aq_base
from Acquisition import aq_inner
from Acquisition import aq_parent
from DateTime import DateTime
from DocumentTemplate.DT_String import String
from persistent import Persistent
from ZODB.blob import Blob
from ZODB.broken import Broken
from ZODB.serialize import referencesf
from zope.interface import declarations
from zope.interface.interface import InterfaceClass

from Products.ZInSync import handlers
from Products.ZInSync.wire import CannotCopy
from Products.ZInSync.wire import loaded_class
from Products.ZInSync.wire import type_name

RECORD, FILE = b"P", b"B"
MAX_RECORDS = 1000000
HARMLESS = {type_name(cls): cls for cls in (
	datetime.datetime, datetime.date, datetime.time, datetime.timedelta, datetime.timezone, decimal.Decimal, uuid.UUID,
	OrderedDict, defaultdict, deque, set, frozenset, bytearray, complex, object, list, dict, tuple, int, float, str, bytes, DateTime,
)}
HARMLESS_TYPES = frozenset(HARMLESS.values())
FUNCTIONS = {
	"copyreg._reconstructor": copyreg._reconstructor, "copyreg.__newobj__": copyreg.__newobj__, "_codecs.encode": _codecs.encode,
	"zope.interface.declarations.Provides": declarations.Provides, "zope.interface.declarations.implementedBy": declarations.implementedBy,
}
ZOPE = {"Shared.DC.Scripts.Bindings.NameAssignments", "Shared.DC.Scripts.Signature.FuncCode", "Shared.DC.ZRDB.Aqueduct.Args", "ZPublisher.HTTPRequest.record", "ZPublisher.BeforeTraverse.NameCaller", "ZPublisher.BeforeTraverse.MultiHook"}          # parts of scripts, SQL methods and catalogs
OLD_NAMES = {"copy_reg": "copyreg", "__builtin__": "builtins"}
NEVER = ("Products.ZInSync.",)          # identities and keys of one server


def package_of(name):
	"""The product a full class name belongs to."""
	parts = name.split(".")
	return ".".join(parts[:2 if parts[0] == "Products" else 1])


class _Reference:
	def __init__(self, oid):
		self.oid = oid


def _oid_of(reference):
	"""The id in a reference to another stored object."""
	if isinstance(reference, tuple) and len(reference) == 2:
		reference = reference[0]
	if isinstance(reference, str):
		reference = reference.encode("ascii")
	if not isinstance(reference, bytes) or len(reference) != 8:
		raise CannotCopy("it has a link to another database, or a weak link, which a copy can't have")
	return reference


class _Names(pickle.Unpickler):
	"""Reads a record of this server only to learn its class."""

	def persistent_load(self, reference):
		return _Reference(reference)


def _record_class(data):
	try:
		meta = _Names(io.BytesIO(data)).load()
	except (ImportError, AttributeError):
		return None
	while isinstance(meta, tuple):
		meta = meta[0]
	return meta


def _references(data):
	"""Ids of everything a record refers to."""
	found = []
	referencesf(data, found)          # reads the record without loading anything
	return found


def _oids(folder):
	"""Database ids of what is in a folder. Nothing is loaded for it."""
	for name in folder.objectIds():
		try:
			yield getattr(aq_base(folder._getOb(name)), "_p_oid", None)
		except (AttributeError, KeyError):
			continue


def dump(obj, limit, backup=False):
	"""(size, file) with everything obj consists of. backup: stays on this server, so nothing is left out or refused."""
	obj_base = aq_base(obj)
	transaction.savepoint(optimistic=True)          # stores what was changed in this request, so that it can be read
	jar = obj_base._p_jar
	if jar is None:
		raise CannotCopy("it isn't stored yet")
	outside = set()
	place = aq_parent(aq_inner(obj))
	while place is not None:
		outside.add(getattr(aq_base(place), "_p_oid", None))
		if handlers.is_folder(place):
			outside.update(_oids(aq_base(place)))          # what is beside it, or beside a folder it is in
		place = aq_parent(aq_inner(place))
	outside -= {None, obj_base._p_oid}
	stream = tempfile.SpooledTemporaryFile(max_size=4 << 20)
	todo, done, size = [obj_base._p_oid], set(), 0
	while todo:
		oid = todo.pop(0)
		if oid in done:
			continue
		if oid in outside:
			raise CannotCopy("it has a link to the folder it is in, or to an object beside it, so a complete copy would take that along")
		done.add(oid)
		if len(done) > MAX_RECORDS:
			raise CannotCopy("it consists of too many records")
		try:
			data, _ = jar._storage.load(oid)
		except KeyError:
			raise CannotCopy("a part of it is missing in the database") from None
		cls = _record_class(data)
		if not isinstance(cls, type) or issubclass(cls, Broken):
			raise CannotCopy("it holds an object whose product is not installed on this server")
		name = type_name(cls)
		if not backup and name.startswith(NEVER):
			raise CannotCopy("it holds a ZInSync object, which belongs to one server")
		todo += _references(data)
		parts = [(RECORD, data)]
		if issubclass(cls, Blob):
			with jar.get(oid).open("r") as source:
				parts.append((FILE, source.read()))
		for kind, content in parts:
			size += 17 + len(content)
			if size > limit:
				raise CannotCopy(f"it is larger than {limit // 1024 // 1024} MB")
			stream.write(kind + oid + len(content).to_bytes(8, "big") + content)
	stream.seek(0)
	return size, stream


def _finder(packages):
	"""The only way from a name in a record to a class or function. packages: products whose own classes may be named."""
	def find(module, name):
		full = f"{OLD_NAMES.get(module, module)}.{name}"
		if full in HARMLESS:
			return HARMLESS[full]
		if full in FUNCTIONS:
			return FUNCTIONS[full]
		found = getattr(sys.modules.get(module), name, None)
		if isinstance(found, InterfaceClass) or full == "Missing.V" and found is not None:          # the empty value of catalogs
			return found
		if module not in OLD_NAMES and module != "builtins":
			found = loaded_class(full)
			if issubclass(found, (Persistent, String)) or full in ZOPE or package_of(full) in packages:
				return found
		raise CannotCopy(f"it names {full[:200]}, which a complete copy may not contain")
	return find


class _Links:
	"""For both readers: classes come from find, and links to other records from objects."""

	def __init__(self, stream, find, objects):
		super().__init__(stream)
		self.find, self.objects = find, objects

	def find_class(self, module, name):
		return self.find(module, name)

	def persistent_load(self, reference):
		oid = _oid_of(reference)
		if oid not in self.objects:
			raise CannotCopy("a part of it is missing")
		return self.objects[oid]


class _OwnReader(_Links, pickle.Unpickler):
	"""For backups, which were made on this server."""


NOT_CHANGED = (type, types.FunctionType, types.BuiltinFunctionType, types.ModuleType, declarations.Specification)          # shared by the whole Zope


class _StrictReader(_Links, pickle._Unpickler):
	"""For what another server sent. In a pickle every class can be called and changed once it is named, and the fast reader of Python can't be told not to.
	This slower one, written in Python, makes objects without their constructors and changes only objects that came with the copy."""

	dispatch = dict(pickle._Unpickler.dispatch)

	def check_call(self, function, args):
		if function in (bytes, bytearray) and any(isinstance(arg, int) for arg in args):
			raise CannotCopy("it reserves memory")
		if function is _codecs.encode and (len(args) != 2 or args[1] not in ("latin1", "latin-1")):
			raise CannotCopy("it asks for an unknown encoding")
		if function is copyreg._reconstructor and (len(args) != 3 or args[1] is not object and args[1] not in HARMLESS_TYPES or isinstance(args[2], int) and args[1] in (bytes, bytearray)):
			raise CannotCopy("it makes an object in an unknown way")
		if function is copyreg.__newobj__:
			self.check_new(args[0], args[1:])
		elif function not in HARMLESS_TYPES and not any(function is known for known in FUNCTIONS.values()) and not _reduces(function):
			raise CannotCopy(f"it calls {getattr(function, '__name__', type(function).__name__)[:200]}, which a complete copy may not do")

	def check_new(self, cls, args):
		if not isinstance(cls, type):
			raise CannotCopy("it makes an object of something that isn't a class")
		if issubclass(cls, (bytes, bytearray)) and any(isinstance(arg, int) for arg in args):
			raise CannotCopy("it reserves memory")

	def load_reduce(self):
		self.check_call(self.stack[-2], self.stack[-1])
		super().load_reduce()
	dispatch[pickle.REDUCE[0]] = load_reduce

	def load_newobj(self):
		self.check_new(self.stack[-2], self.stack[-1])
		super().load_newobj()
	dispatch[pickle.NEWOBJ[0]] = load_newobj

	def load_newobj_ex(self):
		self.check_new(self.stack[-3], self.stack[-2])
		super().load_newobj_ex()
	dispatch[pickle.NEWOBJ_EX[0]] = load_newobj_ex

	def _instantiate(self, cls, args):
		"""For the codes INST and OBJ, of very old records."""
		self.check_new(cls, args)
		if args:
			self.check_call(cls, args)
			self.append(cls(*args))
		else:
			self.append(cls.__new__(cls))

	def load_build(self):
		if isinstance(self.stack[-2], NOT_CHANGED) or self.stack[-2] is getattr(sys.modules.get("Missing"), "V", self):          # comes with ZCatalog, if that is installed
			raise CannotCopy("it changes something that belongs to the whole Zope")
		super().load_build()
	dispatch[pickle.BUILD[0]] = load_build


def _reduces(cls):
	"""A class with its own way of being stored, which may need its constructor. Never one of stored objects: those are records of their own."""
	return isinstance(cls, type) and not issubclass(cls, Persistent) and (cls.__reduce__ is not object.__reduce__ or cls.__reduce_ex__ is not object.__reduce_ex__)


def _refuse_users(objects):
	"""A folder can hold a user folder without listing it, and Zope would ask it for logins."""
	for obj in objects:
		inside = getattr(obj, "__dict__", {})
		if getattr(type(obj), "isAUserFolder", 0) or inside.get("isAUserFolder") or "acl_users" in inside or "__allow_groups__" in inside:
			raise CannotCopy("it holds users, which belong to one server")
		if type_name(type(obj)).startswith(NEVER):
			raise CannotCopy("it holds a ZInSync object, which belongs to one server")


def load(stream, cls, backup=False):
	"""The object written by dump(), as a new one that isn't stored yet. cls: the class it must have. backup: made on this server."""
	records, files, first = {}, {}, None
	stream.seek(0)
	while True:
		head = stream.read(1)
		if not head:
			break
		oid, length = stream.read(8), int.from_bytes(stream.read(8), "big")
		data = stream.read(length)
		if head not in (RECORD, FILE) or len(oid) != 8 or len(data) != length:
			raise CannotCopy("the complete copy is damaged")
		(records if head == RECORD else files)[oid] = data
		first = first or oid
	if first not in records:
		raise CannotCopy("the complete copy is damaged")
	objects, states = {}, {}
	packages = {package_of(type_name(cls))}
	find = _finder(packages)
	try:
		for oid, data in records.items():
			reader = (_OwnReader if backup else _StrictReader)(io.BytesIO(data), find, {})
			meta = reader.load()
			args = ()
			if isinstance(meta, tuple):
				meta, args = meta[0], meta[1] or ()
				if isinstance(meta, tuple):          # (module, name), as some old records have it
					meta = find(*meta)
			if not isinstance(meta, type) or not issubclass(meta, Persistent) or issubclass(meta, Broken):
				raise CannotCopy("it holds something that isn't a stored object")
			if meta.__module__.startswith("Products."):
				packages.add(package_of(type_name(meta)))
			objects[oid] = meta.__new__(meta, *args)
			states[oid] = reader          # the same one reads the state: it may refer to what came with the class
		if type(objects[first]) is not cls:
			raise CannotCopy("the complete copy contains another type")
		for oid, reader in states.items():
			reader.objects = objects
			state = reader.load()
			if isinstance(objects[oid], Blob):
				objects[oid].__init__()
				with objects[oid].open("w") as target:
					target.write(files[oid])
			elif state is not None:
				objects[oid].__setstate__(state)
	except CannotCopy:
		raise
	except Exception as exc:
		raise CannotCopy(f"the complete copy can't be read ({type(exc).__name__})") from None
	if not backup:
		_refuse_users(objects.values())
	scripts = getattr(sys.modules.get("Products.PythonScripts.PythonScript"), "PythonScript", ())          # not every Zope has them
	for obj in objects.values():
		if isinstance(obj, scripts):
			obj._makeFunction()          # compiled here, never as received
	return objects[first]
