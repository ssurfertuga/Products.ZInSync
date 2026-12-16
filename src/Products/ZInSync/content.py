"""The meaningful content of an object as plain values, and fingerprints of it (DESIGN.md, section 3).

Plain values are None, bool, int, float, str, bytes, Digest, and lists and dicts (str keys) of them.
"""

import hashlib
import struct
import uuid
from datetime import date
from datetime import datetime
from datetime import time as day_time
from datetime import timedelta
from decimal import Decimal

from Acquisition import aq_base
from BTrees.Length import Length
from DateTime import DateTime
from persistent import Persistent
from ZODB.blob import Blob

ENCODING_VERSION = 1           # changes whenever the same content would give another fingerprint
MAX_NODES = 200000             # values read from one object before it is called not comparable
MAX_DEPTH = 60
CHUNK = 64 * 1024


class CannotCompare(Exception):
	"""The object holds something that can't be turned into plain values."""


class Digest:
	"""Stands for bytes too large to carry around: their length and SHA-256."""

	def __init__(self, size, sha256):
		self.size = size
		self.sha256 = sha256

	def __eq__(self, other):
		return isinstance(other, Digest) and (self.size, self.sha256) == (other.size, other.sha256)

	__hash__ = None

	@classmethod
	def of_chunks(cls, chunks):
		total = 0
		sha = hashlib.sha256()
		for chunk in chunks:
			total += len(chunk)
			sha.update(chunk)
		return cls(total, sha.hexdigest())


def digest_bytes(data):
	return Digest.of_chunks([data])


def digest_stream(stream):
	return Digest.of_chunks(iter(lambda: stream.read(CHUNK), b""))


def _feed(sha, tag, data=b""):
	sha.update(tag + struct.pack(">Q", len(data)) + data)


def feed(sha, value):
	"""Add a plain value to a hash. Every value carries its type and length, so different values can't look alike."""
	if value is None:
		_feed(sha, b"N")
	elif isinstance(value, bool):
		_feed(sha, b"B", b"1" if value else b"0")
	elif isinstance(value, int):
		_feed(sha, b"I", str(value).encode())
	elif isinstance(value, float):
		_feed(sha, b"F", repr(value).encode())
	elif isinstance(value, str):
		_feed(sha, b"S", value.encode("utf-8", "surrogatepass"))
	elif isinstance(value, bytes):
		_feed(sha, b"Y", value)
	elif isinstance(value, Digest):
		_feed(sha, b"H", f"{value.size}:{value.sha256}".encode())
	elif isinstance(value, (list, tuple)):
		sha.update(b"L" + struct.pack(">Q", len(value)))
		for item in value:
			feed(sha, item)
	elif isinstance(value, dict):
		sha.update(b"D" + struct.pack(">Q", len(value)))
		for key in sorted(value):
			feed(sha, key)
			feed(sha, value[key])
	else:
		raise CannotCompare(f"not a plain value: {type(value).__name__}")


def fingerprint(value):
	sha = hashlib.sha256(b"ZInSync%d" % ENCODING_VERSION)
	feed(sha, value)
	return sha.hexdigest()


def class_name(obj):
	cls = type(aq_base(obj))
	return f"{cls.__module__}.{cls.__qualname__}"


SKIP_ATTRIBUTES = ("__parent__", "aq_parent", "aq_inner", "_p_jar", "_p_oid")


def clean_state(state):
	"""State without volatile attributes and links to the parent."""
	return {k: v for k, v in state.items() if not str(k).startswith("_v_") and k not in SKIP_ATTRIBUTES}


class _Reader:
	def __init__(self, itself=None):
		self.itself = itself
		self.seen = {}
		self.nodes = 0

	def read(self, value, depth=0):
		self.nodes += 1
		if self.nodes > MAX_NODES or depth > MAX_DEPTH:
			raise CannotCompare("too large or too deeply nested")
		if value is None or isinstance(value, (bool, int, float, str, Digest)):
			# int and str subclasses count as their plain value
			for plain_type in (bool, int, float, str):
				if isinstance(value, plain_type):
					return plain_type(value)
			return value
		if isinstance(value, (bytes, bytearray)):
			value = bytes(value)
			return value if len(value) <= CHUNK else digest_bytes(value)
		if isinstance(value, DateTime):
			return ["DateTime", value.micros(), value.timezone() or ""]
		if isinstance(value, (datetime, date, day_time)):
			return [type(value).__name__, value.isoformat()]
		if isinstance(value, (timedelta, Decimal, uuid.UUID)):
			return [type(value).__name__, str(value)]
		if isinstance(value, (list, tuple)):
			return [self.read(item, depth + 1) for item in value]
		if isinstance(value, (set, frozenset)):
			items = [self.read(item, depth + 1) for item in value]
			return ["set", sorted(items, key=fingerprint)]
		if isinstance(value, type) or callable(value) and hasattr(value, "__qualname__"):
			return ["name", f"{value.__module__}.{value.__qualname__}"]
		return self.read_object(aq_base(value), depth)

	def read_mapping(self, items, depth):
		# sorted before the values are read: what is met again is counted in the order of reading, which must not depend on the order of storing
		pairs = sorted(([self.read(k, depth + 1), v] for k, v in items), key=lambda pair: fingerprint(pair[0]))
		return ["mapping", [[k, self.read(v, depth + 1)] for k, v in pairs]]

	def read_object(self, value, depth):
		if isinstance(value, dict):
			return self.read_mapping(value.items(), depth)
		if value is self.itself:
			return ["itself"]
		key = value._p_oid if isinstance(value, Persistent) and value._p_oid else id(value)
		if key in self.seen:
			return ["again", self.seen[key][0]]
		self.seen[key] = (len(self.seen), value)        # keeps value alive, so its id() stays unique
		if isinstance(value, Blob):
			with value.open("r") as stream:
				return digest_stream(stream)
		name = class_name(value)
		if isinstance(value, Length):
			return [name, int(value())]
		if name.startswith("BTrees."):
			if hasattr(value, "items"):
				return [name, self.read_mapping(value.items(), depth)]
			return [name, [self.read(item, depth + 1) for item in value]]
		if isinstance(value, Persistent):
			state = value.__getstate__()
		else:
			state = getattr(value, "__dict__", None)
			if state is None:
				return [name, self.read_parts(value, name, depth)]
		if isinstance(state, dict):
			state = self.read_mapping(clean_state(state).items(), depth)
		else:
			state = self.read(state, depth + 1)
		return [name, state]

	def read_parts(self, value, name, depth):
		"""What Python would store of an object without a dictionary."""
		try:
			parts = value.__reduce_ex__(2)
		except Exception:
			raise CannotCompare(f"holds a {name}") from None
		if isinstance(parts, str):
			return ["name", parts]
		parts = [*parts, None, None, None][:5]
		return [self.read(part, depth + 1) for part in (*parts[:3], *(list(p) if p is not None else None for p in parts[3:]))]


def plain(value, itself=None):
	"""Any value found in an object as a plain value. CannotCompare if that isn't possible. itself: the object; a link to it isn't followed."""
	try:
		return _Reader(itself).read(value)
	except RecursionError:
		raise CannotCompare("too deeply nested") from None
