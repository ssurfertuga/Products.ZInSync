"""A package: the objects of one transfer or backup in a single stream (DESIGN.md, section 4.5).

Magic line; then for every object 8 bytes length, a JSON record, and the raw data the record announces; then a zero length.
"""

import json

from Products.ZInSync.wire import CannotCopy

MAGIC = b"ZInSync package 1\n"
MAX_RECORD = 64 * 1024 * 1024


class Window:
	"""A part of a file, usable as a file."""

	def __init__(self, stream, start, size):
		self.stream, self.start, self.size, self.position = stream, start, size, 0

	def seek(self, offset, whence=0):
		self.position = max(0, offset + {0: 0, 1: self.position, 2: self.size}[whence])
		return self.position

	def tell(self):
		return self.position

	def read(self, size=-1):
		left = max(0, self.size - self.position)
		size = left if size is None or size < 0 else min(size, left)
		self.stream.seek(self.start + self.position)
		data = self.stream.read(size)
		if len(data) != size:
			raise CannotCopy("the package is incomplete")
		self.position += size
		return data


class Writer:
	def __init__(self, stream, limit):
		self.stream, self.limit, self.size = stream, limit, 0
		self._write(MAGIC)

	def _write(self, data):
		self.size += len(data)
		if self.size > self.limit:
			raise CannotCopy(f"the transfer is larger than {self.limit // 1024 // 1024} MB: select less, or raise the limit in Settings")
		self.stream.write(data)

	def add(self, record, size=0, chunks=()):
		raw = json.dumps({**record, "data": size}).encode()
		if len(raw) > MAX_RECORD:
			raise CannotCopy("its content is too large")
		self._write(len(raw).to_bytes(8, "big") + raw)
		written = 0
		for chunk in chunks:
			self._write(chunk)
			written += len(chunk)
		if written != size:
			raise CannotCopy("its data changed while it was read")

	def close(self):
		self._write(bytes(8))


def read(stream):
	"""(record, Window on its data) for each object. No object comes twice: what is shown for approval must be what is used."""
	seen = set()
	stream.seek(0)
	if stream.read(len(MAGIC)) != MAGIC:
		raise CannotCopy("this is not a ZInSync package")
	position = len(MAGIC)
	while True:
		stream.seek(position)
		raw = stream.read(8)
		if len(raw) != 8:
			raise CannotCopy("the package is incomplete")
		length = int.from_bytes(raw, "big")
		if length == 0:
			return
		if length > MAX_RECORD:
			raise CannotCopy("the package is damaged")
		raw = stream.read(length)
		if len(raw) != length:
			raise CannotCopy("the package is incomplete")
		try:
			record = json.loads(raw)
			size = record["data"]
			if not isinstance(record["path"], str) or not isinstance(record["state"], dict) or type(size) is not int or size < 0:
				raise ValueError
		except (ValueError, KeyError, TypeError, RecursionError):
			raise CannotCopy("the package is damaged") from None
		if record["path"] in seen:
			raise CannotCopy("the package contains an object twice")
		seen.add(record["path"])
		position += 8 + length
		yield record, Window(stream, position, size)
		position += size
