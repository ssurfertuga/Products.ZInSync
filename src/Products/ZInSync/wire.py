"""Stored values of an object as JSON and back, with their exact types.

Only the types listed here exist. A class name is never sent or read, so nothing received can make Python load or run anything.
"""

import base64
from datetime import date
from datetime import datetime

from DateTime import DateTime
from persistent.list import PersistentList
from persistent.mapping import PersistentMapping

MAX_DEPTH = 60


class CannotCopy(Exception):
	"""The value or object can't be copied; the message says why."""


def encode(value, depth=0):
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
		return {"D": encode(value.__getstate__(), depth + 1)}
	if isinstance(value, datetime):
		return {"dt": value.isoformat()}
	if isinstance(value, date):
		return {"da": value.isoformat()}
	for kind, tag in ((list, "l"), (tuple, "t"), (set, "s"), (frozenset, "fs"), (PersistentList, "pl")):
		if type(value) is kind:
			return {tag: [encode(item, depth + 1) for item in value]}
	for kind, tag in ((dict, "d"), (PersistentMapping, "pm")):
		if type(value) is kind:
			return {tag: [[encode(k, depth + 1), encode(v, depth + 1)] for k, v in value.items()]}
	raise CannotCopy(f"it holds a {type(value).__name__}")


def _date_time(value):
	state = decode(value)
	if not isinstance(state, tuple) or len(state) != 3:
		raise ValueError
	result = DateTime.__new__(DateTime)
	result.__setstate__(state)
	return result


def _sequence(kind):
	return lambda items: kind([decode(item) for item in items])


def _mapping(kind):
	return lambda items: kind({decode(k): decode(v) for k, v in items})


_DECODERS = {
	"f": float, "b": lambda v: base64.b64decode(v, validate=True), "D": _date_time,
	"dt": datetime.fromisoformat, "da": date.fromisoformat,
	"l": _sequence(list), "t": _sequence(tuple), "s": _sequence(set), "fs": _sequence(frozenset), "pl": _sequence(PersistentList),
	"d": _mapping(dict), "pm": _mapping(PersistentMapping),
}


def decode(value):
	if value is None or isinstance(value, (bool, int, str)):
		return value
	if isinstance(value, dict) and len(value) == 1:
		(tag, content), = value.items()
		if tag in _DECODERS:
			try:
				return _DECODERS[tag](content)
			except CannotCopy:
				raise
			except Exception:
				raise CannotCopy("a received value is damaged") from None
	raise CannotCopy("a received value has an unknown type")
