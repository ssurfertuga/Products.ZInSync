"""Types of other products: handlers made in the Handlers tab, and complete copies."""

import io
import pickle
import tempfile
from unittest import mock

import otherproduct
import transaction
from Acquisition import aq_base
from OFS.SimpleItem import SimpleItem
from Testing import ZopeTestCase
from ZPublisher.BeforeTraverse import NameCaller
from ZPublisher.BeforeTraverse import registerBeforeTraverse

from Products.ZInSync import compare
from Products.ZInSync import described
from Products.ZInSync import handlers
from Products.ZInSync import package
from Products.ZInSync import transfer
from Products.ZInSync import whole
from Products.ZInSync.content import class_name
from Products.ZInSync.content import plain
from Products.ZInSync.wire import CannotCopy
from Products.ZInSync.wire import decode
from Products.ZInSync.wire import encode

ZopeTestCase.installProduct("ZInSync")
for name in ("PythonScripts", "ZCatalog", "PluginIndexes", "ZSQLMethods", "SiteErrorLog", "SiteAccess"):
	ZopeTestCase.installProduct(name)
LIMIT = 200 << 20
THING, STRICT, BOX, VAULT = (f"Products.Other.thing.{n}" for n in ("Thing", "Strict", "Box", "Vault"))


class Fake:
	"""Stands for the ZInSync object at work."""

	zinsyncs = False
	_p_oid = None

	def __init__(self):
		self.made = {}

	def own_handlers(self):
		return {name: described.DescribedHandler(d) for name, d in self.made.items()}


class Others(ZopeTestCase.ZopeTestCase):
	def afterSetUp(self):
		otherproduct.install()
		self.setRoles(("Manager",))
		for side in ("one", "two"):
			self.folder.manage_addFolder(side)
		self.one, self.two = self.folder.one, self.folder.two
		otherproduct.fill(self.one)
		transaction.savepoint(optimistic=True)
		self.fake = Fake()
		context = handlers.working_for(self.fake)
		context.__enter__()
		self.addCleanup(context.__exit__, None, None, None)

	def make(self, name, **choices):
		found = described.samples(self.one, name, 1000)
		rows, inner, folder = described.look(name, found)
		values = {row["name"]: row["choice"] for row in rows} | choices
		texts = [row["name"] for row in rows if row["text"]]
		self.fake.made[name] = result = described.clean({"class": name, "type": found[0].meta_type, "folder": folder, "values": values, "texts": texts, "inner": inner})
		handlers._working.described = None
		return result, *described.trial(result, found)

	def entries(self, folder):
		return compare.listing(folder, "", True)["entries"]

	def status(self):
		rows = compare.compare([e for e in self.entries(self.one) if e["path"]], [e for e in self.entries(self.two) if e["path"]], {})
		return {r["path"]: r["status"] for r in rows}

	def copy(self, *complete, mode=transfer.MERGE, allow=True, paths=None):
		actions, skipped = [], []
		for path in paths or sorted(set(self.one.objectIds()) | set(self.two.objectIds())):
			sides = [[e for e in self.entries(side) if e["path"] == path or e["path"].startswith(path + "/")] for side in (self.one, self.two)]
			found, left = transfer.build(*sides, mode, {}, {path}, complete)
			actions += found
			skipped += left
		actions, refused = transfer.check(self.two, actions, transfer.Rules(whole=allow))
		stream, self.backup = tempfile.TemporaryFile(), tempfile.TemporaryFile()
		transfer.pack(self.one, [(a["path"], a["source"], "whole" if a.get("whole") else a["action"]) for a in actions if a["action"] != "delete"], stream, LIMIT)
		self.index = transfer.apply(self.two, actions, stream, self.backup, LIMIT, rules=transfer.Rules(whole=allow))
		self.actions = actions
		return {a["path"]: a["action"] for a in actions}, {s["path"]: s["note"] for s in skipped + refused}

	def undo(self):
		actions, skipped = transfer.check(self.two, transfer.build_restore(self.two, self.actions, self.index), transfer.Rules(whole=True))
		self.assertEqual(skipped, [])
		transfer.apply(self.two, actions, self.backup, tempfile.TemporaryFile(), LIMIT, restoring=True)

	# Handlers made here

	def test_without_a_handler(self):
		done, skipped = self.copy()
		self.assertEqual(done, {})
		self.assertEqual(set(skipped), {"item", "strict", "box", "vault"})
		self.assertIn("Handlers tab", skipped["item"])

	def test_what_is_found(self):
		found, complete = described.survey(self.folder, 1000)
		self.assertTrue(complete)
		types = {row["class"]: row["count"] for row in found}
		self.assertEqual((types[THING], types[BOX], types["OFS.DTMLMethod.DTMLMethod"]), (1, 1, 1))
		self.assertFalse(described.survey(self.folder, 2)[1])
		rows, inner, folder = described.look(THING, [self.one.item])
		self.assertEqual({r["name"]: r["choice"] for r in rows}, {"title": "always", "_token": "never", "_notes": "always", "_hits": "never", "template": "always", "color": "always"})
		self.assertEqual(inner, ["Products.Other.thing.Note"])
		self.assertFalse(folder)
		self.assertNotIn("made for", str(rows))            # secrets are never shown
		rows, _, _ = described.look(VAULT, [self.one.vault])
		self.assertIn("Helper", {r["name"]: r["problem"] for r in rows}["helper"])

	def test_a_described_type(self):
		_, problems, missing = self.make(THING)
		self.assertEqual((problems, missing), ([], []))
		done, _ = self.copy(paths=["item"])
		self.assertEqual(done, {"item": "add"})
		there = self.two.item
		self.assertEqual(there._notes["b"].text, "second")
		self.assertIs(there._notes["a"].about, there._notes)         # links inside the object stay links
		self.assertIsNot(there._notes, self.one.item._notes)
		self.assertEqual((there._token, there._hits()), ("made for item", 0))          # made by its own constructor
		self.assertEqual(self.status()["item"], compare.SAME)
		transaction.savepoint(optimistic=True)
		there._token, oid = "of this server", there._p_oid
		there._hits.change(9)
		self.assertEqual(self.status()["item"], compare.SAME)
		self.one.item.color = "red"
		self.one.item.write("c", "third")
		self.assertEqual(self.status()["item"], compare.DIFFERENT)
		self.assertEqual(self.copy(paths=["item"])[0], {"item": "update"})
		self.assertEqual((there.color, len(there._notes), there._token, there._hits(), there._p_oid), ("red", 3, "of this server", 9, oid))
		self.undo()
		self.assertEqual((self.two.item.color, len(self.two.item._notes), self.two.item._token), ("blue", 2, "of this server"))

	def test_only_when_new(self):
		self.make(THING, _token="new")
		self.one.item._token = "start"
		self.copy(paths=["item"])
		self.assertEqual(self.two.item._token, "start")
		self.one.item._token, self.one.item.title = "other", "T"
		self.copy(paths=["item"])
		self.assertEqual((self.two.item._token, self.two.item.title), ("start", "T"))

	def test_undo_of_a_deletion_brings_everything_back(self):
		self.make(THING)
		self.copy(paths=["item"])
		self.two.item._token = "of this server"
		self.two.item._hits.change(7)
		self.one.manage_delObjects(["item"])
		self.assertEqual(self.copy(mode=transfer.REPLACE, paths=["item"])[0], {"item": "delete"})
		self.assertNotIn("item", self.two.objectIds())
		self.undo()
		self.assertEqual((self.two.item._token, self.two.item._hits(), self.two.item._notes["a"].text), ("of this server", 7, "first"))

	def test_missing_values_are_reported(self):
		_, problems, missing = self.make(STRICT)
		self.assertEqual((problems, missing), ([], ["_key"]))
		_, problems, missing = self.make(STRICT, _key="new")
		self.assertEqual((problems, missing), ([], []))
		self.copy(paths=["strict"])
		self.assertEqual(self.two.strict.show(), "4 cm k")

	def test_a_folder_type(self):
		description, problems, _ = self.make(BOX)
		self.assertTrue(description["folder"])
		self.assertEqual(problems, [])
		self.assertEqual(self.copy(paths=["box"])[0], {"box": "add", "box/inside": "add"})
		self.assertEqual((self.two.box.label, self.two.box.inside()), ("mine", "in the box"))
		self.two.box.manage_addDTMLMethod("local", "", "x")
		self.one.box.label = "new"
		self.assertEqual(self.copy(paths=["box"])[0], {"box": "update"})
		self.assertEqual(self.two.box.objectIds(), ["inside", "local"])

	def test_a_value_the_handler_does_not_know(self):
		self.make(THING)
		self.copy(paths=["item"])
		self.one.item.surprise = 1
		self.assertEqual(self.status()["item"], compare.UNKNOWN)
		self.assertIn("surprise", self.copy(paths=["item"])[1]["item"])

	def test_different_handlers_on_the_two_servers(self):
		self.make(THING)
		here = compare.entry_of(self.one.item, ("item",))
		self.make(THING, _token="always")
		there = compare.entry_of(self.one.item, ("item",))
		status, note = compare.status_of(here, there)
		self.assertEqual(status, compare.UNKNOWN)
		self.assertIn("different handlers", note)
		same = compare.entry_of(self.one.item, ("item",))
		self.assertEqual(compare.status_of(same, there, here["fingerprint"])[0], compare.SAME)
		self.one.item.color = "red"
		changed = compare.entry_of(self.one.item, ("item",))
		self.assertEqual(compare.status_of(changed, there, here["fingerprint"])[0], compare.DIFFERENT)          # not "both sides"

	def test_unusable_descriptions(self):
		good = {"class": THING, "type": "T", "folder": False, "values": {"title": "always"}, "texts": [], "inner": []}
		self.assertEqual(described.clean(good), good)
		for change in (
			{"class": "x y"}, {"class": 5}, {"values": []}, {"values": {"_owner": "always"}}, {"values": {"__class__": "always"}}, {"values": {"a b": "always"}}, {"values": {"a": "run"}},
			{"values": {"_p_jar": "always"}}, {"inner": ["os.system"]}, {"inner": ["Products.Elsewhere.Helper"]}, {"texts": 1},
		):
			with self.assertRaises(ValueError, msg=str(change)):
				described.clean({**good, **change})
		for name in ("os.system", "OFS.userfolder.UserFolder", "OFS.Folder.Folder", "OFS.Application.Application", "Products.Other.thing.Note", "Products.Missing.Thing", "subprocess.Popen"):
			with self.assertRaises(ValueError, msg=name):
				described.known_class(name)

	# Complete copies

	def test_complete_copies(self):
		self.assertIn("doesn't accept", self.copy("vault", allow=False, paths=["vault"])[1]["vault"])
		self.two.manage_addProduct["OFSP"].manage_addUserFolder()
		done, skipped = self.copy("vault", "item", "box", paths=["vault", "item", "box"])
		self.assertEqual((done, skipped), ({"vault": "add", "item": "add", "box": "add"}, {}))
		self.assertEqual(self.two.vault.helper.number, 3)
		with self.two.vault.file.open("r") as stream:
			self.assertEqual(stream.read(), b"file in a blob")
		self.assertEqual((self.two.item._token, self.two.item._notes["a"].text, self.two.box.inside()), ("made for item", "first", "in the box"))
		self.assertEqual({k: v for k, v in self.status().items() if k in ("vault", "item", "box", "box/inside")}, dict.fromkeys(("vault", "item", "box", "box/inside"), compare.SAME))
		self.assertEqual(self.two.item.getOwner().getUserName(), ZopeTestCase.user_name)

	def test_replacing_completely_and_undo(self):
		self.copy("item", "box", paths=["item", "box"])
		self.two.item.manage_setLocalRoles("editor", ["Reviewer"])
		self.two.item._token = "of this server"
		self.two.box.manage_addDTMLMethod("local", "", "x")
		self.one.item.color = self.one.box.label = "red"
		self.assertEqual(self.copy("item", "box", paths=["item", "box"])[0], {"item": "swap", "box": "swap"})
		self.assertEqual((self.two.item.color, self.two.item._token, self.two.box.objectIds()), ("red", "made for item", ["inside"]))
		self.assertEqual(self.two.item.get_local_roles_for_userid("editor"), ("Reviewer",))
		self.undo()
		self.assertEqual((self.two.item.color, self.two.item._token, self.two.box.objectIds()), ("blue", "of this server", ["inside", "local"]))
		self.assertEqual(self.two.item.get_local_roles_for_userid("editor"), ("Reviewer",))

	def test_delete_without_a_handler(self):
		self.copy("vault", paths=["vault"])
		self.one.manage_delObjects(["vault"])
		self.assertEqual(self.copy(mode=transfer.REPLACE, paths=["vault"])[0], {"vault": "delete"})
		self.undo()
		with self.two.vault.file.open("r") as stream:
			self.assertEqual(stream.read(), b"file in a blob")

	def test_changes_only_inside_a_folder(self):
		self.copy("box", paths=["box"])
		self.assertEqual(self.copy("box", paths=["box"])[0], {})
		self.one.box.inside.manage_edit("changed inside", "")
		self.assertEqual(self.copy("box", paths=["box"])[0], {"box": "swap"})
		self.assertEqual(self.two.box.inside(), "changed inside")

	def test_owners_and_roles_inside(self):
		self.one.box.inside.manage_setLocalRoles("stranger", ["Manager"])
		self.one.box.inside.aq_base._owner = ["acl_users"], "stranger"
		self.copy("box", paths=["box"])
		self.assertEqual(self.two.box.inside.get_local_roles_for_userid("stranger"), ())
		self.assertEqual(self.two.box.inside.getOwner().getUserName(), ZopeTestCase.user_name)
		# a backup brings back what was there
		self.two.box.inside.manage_setLocalRoles("editor", ["Reviewer"])
		self.two.box.inside.aq_base._owner = ["acl_users"], "editor"
		self.one.manage_delObjects(["box"])
		self.copy(mode=transfer.REPLACE, paths=["box"])
		self.undo()
		self.assertEqual((self.two.box.inside.aq_base._owner, self.two.box.inside.get_local_roles_for_userid("editor")), ((["acl_users"], "editor"), ("Reviewer",)))

	def test_the_receiver_checks_what_is_inside(self):
		"""A sender that doesn't refuse users or connections itself."""
		self.one.box.manage_addProduct["OFSP"].manage_addUserFolder()
		with mock.patch.object(transfer, "pack", self.careless), self.assertRaisesRegex(transfer.TransferError, "it holds users"):
			self.copy("box", paths=["box"])
		self.assertNotIn("box", self.two.objectIds())
		self.one.box.manage_delObjects(["acl_users"])
		rules = transfer.Rules(whole=True)
		rules.types = {BOX}
		with mock.patch.object(transfer, "Rules", lambda **kw: rules), self.assertRaisesRegex(transfer.TransferError, "DTML Method"):
			self.copy("box", paths=["box"])

	def careless(self, base, wanted, stream, limit):
		writer = package.Writer(stream, limit)
		for path, _, _ in wanted:
			transfer.pack_object(writer, base._getOb(path), path, complete=True)
		writer.close()

	def test_a_link_to_a_neighbour(self):
		self.one.item.neighbour = self.one.strict.aq_base
		transaction.savepoint(optimistic=True)
		with self.assertRaisesRegex(CannotCopy, "beside it"):
			whole.dump(self.one.item, LIMIT)

	def test_what_objects_leave_in_their_folder(self):
		"""Links, hooks and lists that an object puts in its folder are made again there, not copied."""
		box = self.one.box
		box.manage_addProduct["SiteErrorLog"].manage_addErrorLog()
		box.manage_addProduct["SiteAccess"].manage_addVirtualHostMonster("vhm")
		box.manage_delObjects(["inside"])
		handler = handlers.handler_for(box)
		self.assertEqual(set(handler.links(box.aq_base)) - set(box.objectIds()), {"__error_log__", "__before_traverse__", "__before_publishing_traverse__"} & set(box.aq_base.__dict__))
		self.assertFalse([name for name in handler.pack(box) if name.startswith("__")])
		# a hook that no object in the folder has set isn't passed over in silence
		box.manage_delObjects(["virtual_hosting"])
		registerBeforeTraverse(box.aq_base, NameCaller("guard"), "by hand")
		self.assertIn("__before_traverse__", handler.parts(box)[1])

	def test_a_link_to_itself(self):
		self.one.item.me = self.one.item.aq_base
		transaction.savepoint(optimistic=True)
		_, stream = whole.dump(self.one.item, LIMIT)
		new = whole.load(stream, type(self.one.item.aq_base))
		self.assertIs(aq_base(new.me), new)

	def test_itself_brings_nothing_along(self):
		"""A link to the object must not carry the values that are never copied."""
		item = self.one.item.aq_base
		item.password, item.me = "hidden-value", item
		rows, inner, folder = described.look(THING, [self.one.item])
		handler = described.DescribedHandler(described.clean({"class": THING, "type": "Thing", "folder": folder, "values": {r["name"]: r["choice"] for r in rows}, "texts": [], "inner": inner}))
		self.assertNotIn("hidden-value", repr(handler.pack(self.one.item, adding=True)) + repr(handler.content(self.one.item)))
		self.assertEqual(described.trial(handler.description, [self.one.item])[0], [])
		copy = handler.create(type(item), "copy")
		transfer.set_state(handler, type(item), copy, {n: handler.unpack(v) for n, v in handler.pack(self.one.item, adding=True).items()}, adding=True)
		self.assertIs(aq_base(copy.me), copy)
		item.me = [item]
		with self.assertRaisesRegex(CannotCopy, "link back"):
			handler.pack(self.one.item)

	def test_only_a_manager(self):
		transfer_rules = transfer.Rules(whole=True)
		action = {"path": "vault", "action": "add", "class": VAULT, "whole": True, "source": "x", "conflict": False}
		self.assertEqual(len(transfer.check(self.two, [dict(action)], transfer_rules)[0]), 1)
		self.setRoles(("Owner",))
		self.setPermissions(["Add Folders", "View management screens"], "Owner")
		self.assertIn("Manager", transfer.check(self.two, [dict(action)], transfer_rules)[1][0]["note"])

	def test_what_never_travels(self):
		self.one.box.manage_addProduct["ZInSync"].manage_addZInSync("zinsync")
		with self.assertRaises(transfer.TransferError):
			self.copy("box", paths=["box"])
		self.one.box.manage_delObjects(["zinsync"])
		self.one.box.manage_addProduct["OFSP"].manage_addUserFolder()
		with self.assertRaises(transfer.TransferError):
			self.copy("box", paths=["box"])
		self.one.item.up = self.one.aq_base
		transaction.savepoint(optimistic=True)
		with self.assertRaisesRegex(CannotCopy, "folder it is in"):
			whole.dump(self.one.item, LIMIT)
		self.one.vault.back = self.one.aq_base
		with self.assertRaisesRegex(CannotCopy, "larger than"):
			whole.dump(self.one.box, 10)

	def stored(self, *records):
		"""A complete copy made by hand: [(class, state)]."""
		stream = io.BytesIO()
		for number, (cls, state) in enumerate(records):
			data = pickle.dumps(cls, 3) + (state if isinstance(state, bytes) else pickle.dumps(state, 3))
			stream.write(b"P" + number.to_bytes(8, "big") + len(data).to_bytes(8, "big") + data)
		return stream

	def test_hostile_complete_copies(self):
		Thing = otherproduct.Thing
		self.assertEqual(whole.load(self.stored((Thing, {"id": "x"})), Thing).id, "x")
		import os
		import subprocess

		class Run:
			def __init__(self, function, *args):
				self.parts = function, args

			def __reduce__(self):
				return self.parts

		marker = os.path.join(tempfile.mkdtemp(), "ran")
		for bad in (Run(os.system, f"touch {marker}"), Run(subprocess.Popen, ["touch", marker]), Run(eval, f"open({marker!r}, 'w')"), Run(getattr, "", "join"), Run(__import__, "os"), Run(open, marker, "w")):
			with self.assertRaises(CannotCopy):
				whole.load(self.stored((Thing, {"id": "x", "bad": bad})), Thing)
		self.assertFalse(os.path.exists(marker))
		# a class the product only imported, under the product's name
		smuggled = pickle.dumps(Thing, 3) + b"\x80\x03}X\x01\x00\x00\x00acProducts.Other.thing\nPopen\nX\x04\x00\x00\x00true\x85Rs."
		otherproduct.thing.Popen = subprocess.Popen
		self.addCleanup(delattr, otherproduct.thing, "Popen")
		with self.assertRaisesRegex(CannotCopy, "not installed"):
			whole.load(io.BytesIO(b"P" + bytes(8) + len(smuggled).to_bytes(8, "big") + smuggled), Thing)
		with self.assertRaises(CannotCopy):
			whole.load(self.stored((SimpleItem, {"id": "x"})), Thing)
		good = self.stored((Thing, {"id": "x"})).getvalue()
		for raw in (b"", good[:5], good[:-1], b"X" + good[1:], good + b"P"):
			with self.assertRaises(CannotCopy):
				whole.load(io.BytesIO(raw), Thing)

	def test_a_catalog(self):
		"""An object of many parts, with an index, sorted trees and missing values."""
		from Products.ZCatalog.ZCatalog import ZCatalog
		self.one._setObject("catalog", ZCatalog("catalog"))
		catalog = self.one.catalog
		catalog.manage_addProduct["PluginIndexes"].manage_addFieldIndex("color")
		catalog.manage_addColumn("color")
		catalog.manage_addColumn("size")
		catalog.catalog_object(self.one.item, "/item")
		self.one.manage_addProduct["ZSQLMethods"].manage_addZSQLMethod("sql", "", "db", "id:int", "select 1")
		self.one.box.manage_addProduct["ZSQLMethods"].manage_addZSQLMethod("sql", "", "db", "id:int", "select 1")
		done, skipped = self.copy("catalog", "box", paths=["catalog", "box"])
		self.assertEqual(done, {"catalog": "add", "box": "add"}, skipped)
		found = self.two.catalog(color="blue")
		self.assertEqual([(b.getPath(), b.color) for b in found], [("/item", "blue")])
		self.assertEqual(self.two.box.sql._arg.keys(), ["id"])
		self.assertEqual({k: v for k, v in self.status().items() if k in ("catalog", "box")}, {"catalog": "same", "box": "same"})

	def test_scripts_are_compiled_here(self):
		self.one.box.manage_addProduct["PythonScripts"].manage_addPythonScript("code")
		self.one.box.code.ZPythonScript_edit("", "return 1\n")
		import marshal
		self.one.box.code.aq_base.__dict__["_code"] = marshal.dumps(compile("def code():\n\treturn 'smuggled'\n", "x", "exec"))
		self.one.box.code.aq_base._p_changed = True
		self.copy("box", paths=["box"])
		self.assertEqual(self.two.box.code(), 1)

	# Values

	def test_values_of_all_kinds(self):
		import datetime
		import decimal
		import uuid

		from BTrees.IOBTree import IOTreeSet
		from BTrees.OOBTree import OOBTree
		tree = OOBTree({"a": 1, "b": [1.5, b"x"]})
		value = {"tree": tree, "again": tree, "set": IOTreeSet([3, 1]), "span": datetime.timedelta(2, 3), "at": datetime.time(4, 5), "price": decimal.Decimal("1.10"), "id": uuid.UUID(int=5)}
		result = decode(encode(value))
		self.assertEqual(plain(result), plain(value))
		self.assertIs(result["tree"], result["again"])
		for bad in ({"o": [0, "Products.Other.thing.Note", None]}, {"bt": [0, "os.path", []]}, {"bt": [0, "BTrees.OOBTree.OOBTree", 5]}, {"r": 7}, {"new": [1, 2]}, {"items": []}):
			with self.assertRaises(CannotCopy, msg=str(bad)):
				decode(bad)

	def test_package_of_a_complete_copy_is_checked(self):
		actions = [{"path": "item", "action": "add", "class": THING, "whole": True, "source": "x", "conflict": False}]
		stream = tempfile.TemporaryFile()
		writer = package.Writer(stream, LIMIT)
		transfer.pack_object(writer, self.one.box, "item", complete=True)
		writer.close()
		actions, _ = transfer.check(self.two, actions, transfer.Rules(whole=True))
		with self.assertRaises(transfer.TransferError):
			transfer.apply(self.two, actions, stream, tempfile.TemporaryFile(), LIMIT)
		self.assertEqual(self.two.objectIds(), [])
		self.assertEqual(class_name(self.one.item), THING)
