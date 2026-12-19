"""Stored values of an object as JSON and back, with their exact types.

Only the types listed here exist, and classes a handler allows by name. Nothing received can make Python load or run anything else.
"""

import base64
import re
import sys
import uuid
from datetime import date
from datetime import datetime
from datetime import time as day_time
from datetime import timedelta
from decimal import Decimal
from importlib import import_module

from BTrees.Length import Length
from DateTime import DateTime
from persistent.list import PersistentList
from persistent.mapping import PersistentMapping
from ZODB.blob import Blob

MAX_DEPTH = 60
PROTECTION = re.compile(r".*__roles__|__ac_\w+|__allow_\w+|_proxy_roles|acl_users|_.*_Permission", re.DOTALL)          # attributes that tell Zope who may use an object
MAX_BLOB = 16 * 1024 * 1024
TREE = re.compile(r"BTrees\.([A-Z]{2})BTree\.\1(BTree|TreeSet|Set|Bucket)")


class _Itself:
	def __repr__(self):
		return "the object itself"


ITSELF = _Itself()          # stands for an attribute that is the object it belongs to
ITSELF_CODE = {"itself": True}


class CannotCopy(Exception):
	"""The value or object can't be copied; the message says why."""


def type_name(cls):
	return f"{cls.__module__}.{cls.__qualname__}"


def loaded_class(name):
	"""The class with this full name, if an installed product has loaded it already. CannotCopy otherwise: nothing is imported for it."""
	module, _, attribute = str(name).rpartition(".")
	found = getattr(sys.modules.get(module), attribute, None)
	if not isinstance(found, type) or type_name(found) != name:
		raise CannotCopy(f"its product is not installed on the receiving server ({str(name)[:200]})")
	return found


class _Encoder:
	"""inner: full names of the classes whose objects may be part of a value. itself: the object the value belongs to, which is never part of it."""

	def __init__(self, inner, itself=None):
		self.inner = inner
		self.itself = itself
		self.seen = {}

	def encode(self, value, depth=0):
		if depth > MAX_DEPTH:
			raise CannotCopy("it is too deeply nested")
		if value is None or type(value) in (bool, int, str):
			return value
		if isinstance(value, bool):
			return bool(value)
		if isinstance(value, float):
			return {"f": repr(float(value))}
		if isinstance(value, int):
			return int(value)
		if isinstance(value, str):
			return str(value)
		if isinstance(value, (bytes, bytearray)):
			return {"b": base64.b64encode(bytes(value)).decode()}
		if isinstance(value, DateTime):
			return {"D": self.encode(value.__getstate__(), depth + 1)}
		if isinstance(value, datetime):
			return {"dt": value.isoformat()}
		if isinstance(value, date):
			return {"da": value.isoformat()}
		if type(value) is day_time:
			return {"ti": value.isoformat()}
		if type(value) is timedelta:
			return {"td": [value.days, value.seconds, value.microseconds]}
		if type(value) is Decimal:
			return {"dc": str(value)}
		if type(value) is uuid.UUID:
			return {"u": value.hex}
		for kind, tag in ((list, "l"), (tuple, "t"), (set, "s"), (frozenset, "fs"), (PersistentList, "pl")):
			if type(value) is kind:
				return {tag: [self.encode(item, depth + 1) for item in value]}
		for kind, tag in ((dict, "d"), (PersistentMapping, "pm")):
			if type(value) is kind:
				return {tag: self._pairs(value, depth)}
		return self._object(value, depth)

	def _pairs(self, value, depth):
		return [[self.encode(k, depth + 1), self.encode(v, depth + 1)] for k, v in value.items()]

	def _object(self, value, depth):
		if value is self.itself:
			raise CannotCopy("it holds a link back to the object")          # would bring all its values along, also those that are never copied
		if id(value) in self.seen:
			return {"r": self.seen[id(value)][0]}
		number = len(self.seen)
		name = type_name(type(value))
		if type(value) is Length:
			self.seen[id(value)] = number, value
			return {"bl": [number, int(value())]}
		if type(value) is Blob:
			self.seen[id(value)] = number, value
			with value.open("r") as stream:
				data = stream.read(MAX_BLOB + 1)
			if len(data) > MAX_BLOB:
				raise CannotCopy(f"it holds a file larger than {MAX_BLOB // 1024 // 1024} MB")
			return {"B": [number, base64.b64encode(data).decode()]}
		tree = TREE.fullmatch(name)
		if tree:
			self.seen[id(value)] = number, value
			items = self._pairs(value, depth) if tree[2] in ("BTree", "Bucket") else [self.encode(item, depth + 1) for item in value]
			return {"bt": [number, name, items]}
		if name in self.inner:
			self.seen[id(value)] = number, value
			return {"o": [number, name, self.encode(value.__getstate__(), depth + 1)]}
		raise CannotCopy(f"it holds a {name}")


def encode(value, inner=(), itself=None):
	return _Encoder(inner, itself).encode(value)


class _Decoder:
	def __init__(self, inner):
		self.inner = inner
		self.seen = {}

	def decode(self, value):
		if value is None or isinstance(value, (bool, int, str)):
			return value
		if isinstance(value, dict) and len(value) == 1:
			(tag, content), = value.items()
			method = getattr(self, f"_is_{tag}", None) if isinstance(tag, str) and tag.isalpha() else None
			if method is not None:
				try:
					return method(content)
				except CannotCopy:
					raise
				except Exception:
					raise CannotCopy("a received value is damaged") from None
		raise CannotCopy("a received value has an unknown type")

	def _items(self, items):
		return [self.decode(item) for item in items]

	def _pairs(self, items):
		return [(self.decode(k), self.decode(v)) for k, v in items]

	def _is_f(self, content):
		return float(content)

	def _is_b(self, content):
		return base64.b64decode(content, validate=True)

	def _is_D(self, content):
		state = self.decode(content)
		if not isinstance(state, tuple) or len(state) != 3:
			raise ValueError
		result = DateTime.__new__(DateTime)
		result.__setstate__(state)
		return result

	def _is_dt(self, content):
		return datetime.fromisoformat(content)

	def _is_da(self, content):
		return date.fromisoformat(content)

	def _is_ti(self, content):
		return day_time.fromisoformat(content)

	def _is_td(self, content):
		return timedelta(*(int(n) for n in content))

	def _is_dc(self, content):
		return Decimal(content)

	def _is_u(self, content):
		return uuid.UUID(hex=content)

	def _is_l(self, content):
		return self._items(content)

	def _is_t(self, content):
		return tuple(self._items(content))

	def _is_s(self, content):
		return set(self._items(content))

	def _is_fs(self, content):
		return frozenset(self._items(content))

	def _is_pl(self, content):
		return PersistentList(self._items(content))

	def _is_d(self, content):
		return dict(self._pairs(content))

	def _is_pm(self, content):
		return PersistentMapping(self._pairs(content))

	def _new(self, number, value):
		if type(number) is not int or number in self.seen:
			raise ValueError
		self.seen[number] = value
		return value

	def _is_r(self, content):
		return self.seen[content]

	def _is_bl(self, content):
		return self._new(content[0], Length(int(content[1])))

	def _is_B(self, content):
		blob = self._new(content[0], Blob())
		with blob.open("w") as stream:
			stream.write(base64.b64decode(content[1], validate=True))
		return blob

	def _is_bt(self, content):
		number, name, items = content
		tree = TREE.fullmatch(name)
		module, _, attribute = name.rpartition(".")
		value = self._new(number, getattr(import_module(module), attribute)())
		if tree[2] in ("BTree", "Bucket"):
			value.update(self._pairs(items))
		else:
			value.update(self._items(items))
		return value

	def _is_o(self, content):
		number, name, state = content
		if name not in self.inner:
			raise CannotCopy(f"the handler doesn't allow an inner object of the type {str(name)[:200]}")
		cls = loaded_class(name)
		value = self._new(number, cls.__new__(cls))
		state = self.decode(state)
		if state is None:
			return value
		if isinstance(state, dict) and any(isinstance(key, str) and PROTECTION.fullmatch(key) for key in state):
			raise CannotCopy(f"an inner object of the type {name} has permission settings, which can't be copied")
		if hasattr(value, "__setstate__"):
			value.__setstate__(state)
		elif isinstance(state, dict):
			value.__dict__.update(state)
		else:
			raise CannotCopy(f"an inner object of the type {name} can't be made from its values")
		return value


def decode(value, inner=()):
	return _Decoder(inner).decode(value)
