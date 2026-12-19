"""Handlers made in the Handlers tab, for types whose product brings none (DESIGN.md, section 3.6).

Such a handler is only a description, a dictionary of plain values: {"class", "type", "folder", "values": {attribute: choice}, "texts": [attribute], "inner": [class]}.
"""

import hashlib
import json
import re
import time

from Acquisition import aq_base
from OFS.SimpleItem import Item
from persistent import Persistent
from ZODB.broken import Broken

import Products
from Products.ZInSync import compare
from Products.ZInSync import handlers
from Products.ZInSync.content import CannotCompare
from Products.ZInSync.content import class_name
from Products.ZInSync.content import clean_state
from Products.ZInSync.content import plain
from Products.ZInSync.handlers import TypeHandler
from Products.ZInSync.whole import package_of
from Products.ZInSync.wire import CannotCopy
from Products.ZInSync.wire import encode
from Products.ZInSync.wire import loaded_class

ALWAYS, NEW, NEVER = "always", "new", "never"
CHOICES = (ALWAYS, NEW, NEVER)
NAME = re.compile(r"[^\W\d]\w{0,199}")
CLASS = re.compile(r"[^\W\d]\w*(\.[^\W\d]\w*){1,19}")
MAX_VALUES = 500
SAMPLES = 20                   # objects looked at to make a handler
SECONDS = 8.0
NOT_VALUES = frozenset((       # they describe a class to Zope
	"meta_type", "icon", "zmi_icon", "zmi_show_add_dialog", "manage_options", "security", "isPrincipiaFolderish", "isAUserFolder", "isTopLevelPrincipiaApplicationObject", "_isAnSQLConnection",
	"_isAMailHost", "_proxy_roles", "_implicit_acquisition", "_locked_in_version",
))
OWN_WORDS = frozenset((        # in the name of a value: probably belongs to one server
	"password", "passwd", "pwd", "pass", "secret", "secrets", "token", "tokens", "key", "keys", "credential", "credentials", "identity", "csrf", "salt", "nonce",
	"session", "sessions", "cache", "cached", "log", "logs", "history", "queue", "jobs", "lock", "counter", "hits", "stats", "statistics",
))


def type_permission(cls):
	"""The permission Zope asks for to add this type by hand, or None."""
	for info in getattr(Products, "meta_types", ()):
		if str(info.get("name", "")).strip() == str(cls.meta_type).strip() and info.get("permission"):
			return info["permission"]
	return None


class DescribedHandler(TypeHandler):
	def __init__(self, description):
		values = description["values"]
		self.description = description
		self.classes = (description["class"],)
		self.folder = description["folder"]
		self.own = tuple(n for n, choice in values.items() if choice == NEVER)
		self.only_new = tuple(n for n, choice in values.items() if choice == NEW)
		self.inner = tuple(description["inner"])
		self.text = tuple(f"attribute {n}" for n in description["texts"])
		left_out = json.dumps([sorted(self.own), sorted(self.only_new)]).encode()
		self.method = "own-" + hashlib.sha256(left_out).hexdigest()[:12]

		self._copyable = {}

	def left_out(self, obj):
		"""Tried with the first object that has the value; the others of this type are alike."""
		base = aq_base(obj)
		for name, value in clean_state(base.__getstate__()).items():
			if name in self.own and not self._copyable.get(name):
				try:
					if aq_base(value) is not base:
						encode(value, _SameProduct(self.classes[0]), base)
					self._copyable[name] = "yes"
				except CannotCopy:
					self._copyable[name] = "no"
		return sorted(n for n, answer in self._copyable.items() if answer == "no" and n in base.__dict__)

	@property
	def change_permission(self):
		return type_permission(loaded_class(self.classes[0])) or "Manage properties"

	def ordered(self, obj):
		return self.folder and hasattr(aq_base(obj), "moveObjectsToTop")

	def parts(self, obj):
		result, state = super().parts(obj)
		unknown = sorted(set(state) - set(self.description["values"]))
		if unknown:
			raise CannotCompare(f"its value {unknown[0]} isn't in the handler yet: open this type in the Handlers tab and save it again")
		return result, state

	def create(self, cls, id):
		"""Made by its own constructor if that needs no more than an id, so that values that are never copied get a fresh start."""
		for args in ((id,), (id, "")):
			try:
				obj = cls(*args)
				break
			except Exception:
				continue
		else:
			obj = cls.__new__(cls)
		if getattr(aq_base(obj), "id", None) != id:
			obj.id = id
		return obj


def known_class(name):
	"""The class of objects a handler can be made for. ValueError otherwise."""
	if not isinstance(name, str) or not CLASS.fullmatch(name):
		raise ValueError("this is not the name of a type")
	if name in handlers.registry():
		raise ValueError("this type has a handler already, which comes with its product or with ZInSync")
	try:
		cls = loaded_class(name)
	except CannotCopy:
		raise ValueError(f"the product of {name} is not installed on this server") from None
	if not issubclass(cls, Persistent) or not issubclass(cls, Item) or issubclass(cls, Broken) or not getattr(cls, "meta_type", None) or getattr(cls, "isAUserFolder", 0) or getattr(cls, "isTopLevelPrincipiaApplicationObject", 0):
		raise ValueError("handlers can't be made for this type")
	return cls


def clean(raw):
	"""A description from a form or another server, checked. ValueError if it can't be used."""
	if not isinstance(raw, dict):
		raise ValueError("this is not a handler")
	name = raw.get("class")
	if not isinstance(name, str) or not CLASS.fullmatch(name) or len(name) > 500:
		raise ValueError("the handler names no type")
	values, texts, inner = raw.get("values"), raw.get("texts"), raw.get("inner")
	if not isinstance(values, dict) or len(values) > MAX_VALUES or not isinstance(texts, list) or not isinstance(inner, list) or len(inner) > 100:
		raise ValueError("the handler is damaged")
	for attribute, choice in values.items():
		if not isinstance(attribute, str) or not NAME.fullmatch(attribute) or attribute.startswith(("_v_", "_p_", "__")) or choice not in CHOICES or attribute in handlers.IGNORED:
			raise ValueError(f"the handler has an unusable value {str(attribute)[:100]}")
	for other in inner:
		if not isinstance(other, str) or not CLASS.fullmatch(other) or package_of(other) != package_of(name):
			raise ValueError("inner objects must belong to the same product")
	return {
		"class": name, "type": str(raw.get("type", ""))[:200], "folder": raw.get("folder") is True, "values": dict(sorted(values.items())),
		"texts": sorted({t for t in texts if isinstance(t, str) and values.get(t) == ALWAYS}), "inner": sorted(set(inner)),
	}


# Looking at the objects here

def objects(base, connections=False):
	"""Everything below base that may be compared."""
	for name in sorted(str(i) for i in base.objectIds()):
		obj = base._getOb(name)
		if handlers.excluded(obj, connections) or not compare.may_read(obj):
			continue
		yield obj
		if handlers.is_folder(obj):
			yield from objects(obj, connections)


def survey(base, limit, connections=False):
	"""([{"class", "type", "count", "example"}] of the types found, complete). Broken objects are left out."""
	found, started, number = {}, time.monotonic(), 0
	for obj in objects(base, connections):
		number += 1
		if number > limit or time.monotonic() - started > SECONDS:
			return sorted(found.values(), key=lambda t: t["type"].lower()), False
		if isinstance(aq_base(obj), Broken):
			continue
		name = class_name(obj)
		row = found.setdefault(name, {"class": name, "type": str(getattr(aq_base(obj), "meta_type", "") or name).strip(), "count": 0, "example": "/".join(obj.getPhysicalPath()[len(base.getPhysicalPath()):])})
		row["count"] += 1
	return sorted(found.values(), key=lambda t: t["type"].lower()), True


def samples(base, name, limit, connections=False):
	found, started = [], time.monotonic()
	for number, obj in enumerate(objects(base, connections)):
		if len(found) >= SAMPLES or number > limit or time.monotonic() - started > SECONDS:
			break
		if class_name(obj) == name:
			found.append(obj)
	return found


class _SameProduct:
	"""Names of the classes of one product, and which of them were asked for."""

	def __init__(self, name):
		self.package, self.used = package_of(name), set()

	def __contains__(self, name):
		if package_of(name) != self.package:
			return False
		self.used.add(name)
		return True


def suggestion(name):
	words = {w for w in re.split(r"_+|(?<=[a-z0-9])(?=[A-Z])", name) if w}
	return NEVER if {w.lower() for w in words} & OWN_WORDS else ALWAYS


def _kind(value):
	if value is None:
		return "nothing"
	for kinds, word in (((bool,), "yes or no"), ((int, float), "number"), ((str,), "text"), ((bytes, bytearray), "bytes"), ((list, tuple), "list"), ((set, frozenset), "set"), ((dict,), "mapping")):
		if isinstance(value, kinds):
			size = f", {len(value)} entries" if isinstance(value, (list, tuple, set, frozenset, dict)) else ""
			return word + size
	try:
		return f"{type(value).__name__}, {len(value)} entries"
	except TypeError:
		return type(value).__name__


def _example(name, value):
	if suggestion(name) == NEVER or handlers.is_secret(name):
		return "(not shown)"
	if value is None or isinstance(value, (bool, int, float, str)):
		text = str(value)
		return text if len(text) <= 80 else text[:80] + "…"
	return ""


def defaults(cls):
	"""{attribute: value} of what the product's own classes set for all their objects. Such a value is stored in an object only once it is changed."""
	result = {}
	for part in reversed(cls.__mro__):
		if package_of(f"{part.__module__}.{part.__qualname__}") == package_of(f"{cls.__module__}.{cls.__qualname__}"):
			result.update(vars(part))
	return {n: v for n, v in result.items()
		if NAME.fullmatch(n) and not n.startswith(("__", "_v_", "_p_")) and n not in handlers.IGNORED and n not in NOT_VALUES and not n.isupper() and not n.endswith(("_Permission", "__roles__"))
		and (v is None or type(v) in (bool, int, float, str, tuple))}


def look(name, found, present=None):
	"""([row of each value], [inner classes]) for the form. found: objects of the type; present: the description so far."""
	same = _SameProduct(name)
	plain_handler = TypeHandler()
	rows = {}
	folder = any(handlers.is_folder(obj) for obj in found)
	plain_handler.folder = folder
	for obj in found:
		_, state = plain_handler.parts(obj)
		for attribute, value in state.items():
			row = rows.setdefault(attribute, {"name": attribute, "kind": "", "example": "", "problem": "", "long": False})
			row["kind"] = row["kind"] or _kind(value)
			row["example"] = row["example"] or _example(attribute, value)
			row["long"] = row["long"] or isinstance(value, str) and "\n" in value
			try:
				if aq_base(value) is not aq_base(obj):
					encode(value, same, aq_base(obj))
			except CannotCopy as exc:
				row["problem"] = str(exc)
	for attribute, value in defaults(loaded_class(name)).items():
		if attribute not in rows:
			rows[attribute] = {"name": attribute, "kind": _kind(value), "example": _example(attribute, value), "problem": "", "long": False}
	before = present["values"] if present else {}
	for attribute in before:
		rows.setdefault(attribute, {"name": attribute, "kind": "", "example": "", "problem": "", "long": False})
	for attribute, row in rows.items():
		row["choice"] = before.get(attribute) or (NEVER if row["problem"] else suggestion(attribute))
		row["text"] = attribute in present["texts"] if present and attribute in before else row["long"]
	inner = same.used | set(present["inner"] if present else ())
	return [rows[n] for n in sorted(rows)], sorted(inner), folder or bool(present and present["folder"])


def trial(description, found):
	"""([problem], [value that a new copy starts without, or that can't be copied]). Copies each object in memory and compares; nothing is stored."""
	handler = DescribedHandler(description)
	cls = loaded_class(description["class"])
	problems, missing = [], set()
	from Products.ZInSync import transfer
	for obj in found:
		where = "/".join(obj.getPhysicalPath())
		try:
			record = json.loads(json.dumps({"state": handler.pack(obj, adding=True)}))
			state = {name: handler.unpack(value) for name, value in record["state"].items()}
			copy = handler.create(cls, obj.getId())
			transfer.set_state(handler, cls, copy, state, adding=True)
			handler.rebuild(copy, {}, None)
			if plain(handler.content(copy)) != plain(handler.content(obj)):
				names = sorted(n for n, v in handler.content(obj).items() if plain(handler.content(copy).get(n)) != plain(v))
				problems.append(f"{where}: the test copy is not equal ({', '.join(names)})")
			here = clean_state(aq_base(obj).__getstate__())
			missing |= {n for n in handler.own if n in here and not hasattr(aq_base(copy), n)} | set(handler.left_out(obj))
		except (CannotCopy, CannotCompare) as exc:
			problems.append(f"{where}: {exc}")
		except Exception as exc:
			problems.append(f"{where}: no copy can be made ({type(exc).__name__}: {str(exc)[:200]})")
	return problems, sorted(missing)
