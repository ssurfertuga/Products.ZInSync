"""Products of other people, without a handler for ZInSync. Made here, so that the tests need nothing installed."""

import sys
import types

import Products
from BTrees.Length import Length
from BTrees.OOBTree import OOBTree
from OFS.Folder import Folder
from OFS.SimpleItem import SimpleItem
from persistent import Persistent
from ZODB.blob import Blob

thing = types.ModuleType("Products.Other.thing")


class Note(Persistent):
	def __init__(self, text, about):
		self.text, self.about = text, about


class Thing(SimpleItem):
	"""Settings, a secret, notes in a tree, and a counter."""

	meta_type = "Other Thing"
	color = "blue"

	def __init__(self, id, title=""):
		self.id, self.title = id, title
		self._token = "made for " + id
		self._notes = OOBTree()
		self._hits = Length()
		self.template = "one\ntwo\n"

	def write(self, name, text):
		self._notes[name] = Note(text, self._notes)


class Strict(SimpleItem):
	"""Needs more than an id, and breaks without its key."""

	meta_type = "Other Strict"

	def __init__(self, id, title, size, unit):
		self.id, self.title, self.size, self._key = id, title, (size, unit), "k"

	def show(self):
		return f"{self.size[0]} {self.size[1]} {self._key}"


class Box(Folder):
	"""A folder with something of its own."""

	meta_type = "Other Box"
	label = ""


class Vault(SimpleItem):
	"""Holds what no description can copy: an object of another product, and a file."""

	meta_type = "Other Vault"

	def __init__(self, id):
		self.id = id
		self.helper = Helper(3)
		self.file = Blob()
		with self.file.open("w") as stream:
			stream.write(b"file in a blob")


class Helper(Persistent):
	def __init__(self, number):
		self.number = number


for cls in (Note, Thing, Strict, Box, Vault):
	cls.__module__ = thing.__name__
	setattr(thing, cls.__name__, cls)
foreign = types.ModuleType("Products.Elsewhere")
Helper.__module__ = foreign.__name__
foreign.Helper = Helper


def install():
	for module in (types.ModuleType("Products.Other"), thing, foreign):
		sys.modules.setdefault(module.__name__, module)
	if not any(info.get("name") == "Other Thing" for info in Products.meta_types):
		Products.meta_types += tuple({"name": c.meta_type, "permission": "Add Folders", "instance": c} for c in (Thing, Strict, Box, Vault))


def fill(folder):
	item = Thing("item", "An item")
	folder._setObject("item", item)
	folder.item.write("a", "first")
	folder.item.write("b", "second")
	folder.item._hits.change(5)
	folder._setObject("strict", Strict("strict", "S", 4, "cm"))
	folder._setObject("box", Box("box"))
	folder.box.label = "mine"
	folder.box.manage_addDTMLMethod("inside", "", "in the box")
	folder._setObject("vault", Vault("vault"))
