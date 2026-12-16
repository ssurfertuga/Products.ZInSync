"""Copying between two folders of one Zope with the functions both servers use: content, undo, refusals, hostile packages."""

import io
import json
import tempfile
import unittest
from unittest import mock

import transaction
from AccessControl.SecurityManagement import newSecurityManager
from DateTime import DateTime
from Testing import ZopeTestCase

import sample
from Products.ZInSync import compare
from Products.ZInSync import package
from Products.ZInSync import transfer
from Products.ZInSync import wire
from Products.ZInSync.peers import Peer

for name in ("ZInSync", "PythonScripts", "PageTemplates", "ZSQLMethods", "BTreeFolder2", "ExternalMethod", "MailHost", "SQLAlchemyDA", "ZMySQLDA", "OFSP"):
	ZopeTestCase.installProduct(name, quiet=1)
SERVER = ("news/acl_users", "news/mail")        # always left out
LIMIT = 100 * 1024 * 1024


def setUpModule():
	from Testing.ZopeTestCase import layer
	layer.ZopeLite.setUp()


def entries(folder, path=""):
	try:
		return compare.listing(folder, path, True)["entries"]
	except compare.NotFound:
		return []


def peer(**rights):
	result = Peer("p", "P", "", b"k" * 32)
	for name, value in {"may_write": True, "may_delete": True, **rights}.items():
		setattr(result, name, value)
	return result


class Wire(unittest.TestCase):
	def test_values_keep_their_type(self):
		for value in (None, True, 0, 1.5, float("inf"), "é\udce9", b"\x00\xff", [1, [2]], (1, ("a",)), {"a": (1,), 2: b"x"}, {1, 2}, frozenset([1]), ()):
			back = wire.decode(json.loads(json.dumps(wire.encode(value))))
			self.assertEqual(back, value)
			self.assertIs(type(back), type(value))
		date = DateTime("2026/05/04 10:11:12.5 GMT+2")
		back = wire.decode(json.loads(json.dumps(wire.encode(date))))
		self.assertEqual((back.micros(), back.timezone()), (date.micros(), date.timezone()))

	def test_nothing_else(self):
		for value in (object(), print, wire.CannotCopy, iter([])):
			with self.assertRaises(wire.CannotCopy):
				wire.encode(value)
		for value in ([1], {}, {"x": 1}, {"b": "%%"}, {"d": [1]}, {"d": [[{"l": []}, 1]]}, {"l": 5}, {"f": "x"}, {"D": {"t": [1]}}, {"l": [1], "t": [1]}, 1.5):
			with self.assertRaises(wire.CannotCopy, msg=repr(value)):
				wire.decode(value)


class Copying(ZopeTestCase.ZopeTestCase):
	def afterSetUp(self):
		self.setRoles(["Manager"])
		self.folder.manage_addFolder("one")
		self.folder.manage_addFolder("two")
		self.one, self.two = self.folder.one, self.folder.two
		sample.fill(self.one)
		transaction.savepoint()

	def limited(self, *roles):
		"""Someone who may do everything here except what only the given roles allow."""
		self.setRoles(["Editor", *roles])
		for permission in ("Change Python Scripts", "Change DTML Methods", "Change proxy roles", "Change permissions", "View management screens", "Manage properties"):
			self.folder.manage_permission(permission, ["Editor", "Manager"], 1)

	def test_scripts_with_more_rights_stay_as_they_are(self):
		for side in (self.one, self.two):
			if "news" not in side.objectIds():
				sample.fill(side)
			side.news["adds"]._proxy_roles = ("Manager",)
		self.one.news["adds"].ZPythonScript_edit("", "return 'mine'\n")
		self.folder.__ac_roles__ = ("Editor",)
		self.limited()
		for roles, works in (((), False), (("Manager",), True)):
			self.limited(*roles)
			actions, _ = self.plan(("news/adds",))
			self.assertEqual(len(actions), 1)
			try:
				transfer.apply(self.two, actions, self.pack(actions), tempfile.TemporaryFile(), LIMIT)
				self.assertTrue(works)
			except transfer.TransferError as exc:
				self.assertFalse(works, exc)
				self.assertIn("proxy roles", str(exc))

	def test_reserved_attributes(self):
		from OFS.Folder import Folder
		for name in ("manage_main__roles__", "x__roles__", "acl_users", "REQUEST", "meta_type", "isAUserFolder", "__allow_access_to_unprotected_subobjects__", "_p_oid", "_delObject"):
			self.assertFalse(transfer._valid_name(Folder, name), name)
		for name in ("title", "contact", "_View_Permission"):
			self.assertTrue(transfer._valid_name(Folder, name), name)

	def test_undo_keeps_later_local_roles(self):
		self.copy()
		self.two.news.page.manage_setLocalRoles("someone", ["Manager"])
		self.one.news.page.manage_edit("new", "A page")
		self.copy()
		self.two.news.page.manage_delLocalRoles(["someone"])
		self.undo()
		self.assertIn("<p>one</p>", self.two.news.page.raw)
		self.assertNotIn("someone", dict(self.two.news.page.get_local_roles()))

	def test_what_the_approver_sees(self):
		self.one.news["adds"]._proxy_roles = ("Manager",)
		actions, _ = self.plan()
		rows = transfer.incoming(self.two, actions, self.pack(actions))
		seen = {row["action"]["path"]: {i["label"]: i for i in row["items"]} for row in rows}
		self.assertEqual(len(rows), len(actions))
		self.assertEqual([n["text"] for n in seen["news/page"]["source"]["lines"] if n["kind"] == "here"], ["<p>one</p>", "<p>two</p>", "<p>three</p>"])
		self.assertIn("return a + b", str(seen["news/adds"]["source"]["lines"]))
		self.assertEqual(seen["news/adds"]["proxy roles"]["value"], "Manager")
		self.assertEqual(seen["news"]["api_key"]["value"], "(not shown)")
		self.assertNotIn("sample-value", str(rows))
		self.assertEqual(seen["news"]["permission View"]["value"], "Manager, Authenticated")
		self.assertEqual(seen["news/big"]["data"]["value"], f"{len(sample.BIG)} bytes")
		self.copy()
		self.one.news.page.manage_edit("<p>one</p>\n<p>2</p>\n<p>three</p>\n", "A page")
		actions, _ = self.plan()
		row, = transfer.incoming(self.two, actions, self.pack(actions))
		self.assertEqual([i["label"] for i in row["items"]], ["source"])

	def test_only_the_chosen_types(self):
		folder, method = "OFS.Folder.Folder", "OFS.DTMLMethod.DTMLMethod"
		kept, skipped = self.plan(rules=transfer.Rules(peer(write_types=(folder, method))))
		self.assertEqual({a["class"] for a in kept}, {folder, method})
		self.assertIn("Script (Python)", " ".join(s["note"] for s in skipped))
		kept, _ = self.plan(rules=transfer.Rules(peer(write_types=(method,))))
		self.assertEqual(kept, [])                       # their folder would have to be made first
		self.copy()
		actions = [{"path": "news", "action": "delete", "conflict": False}]
		kept, skipped = transfer.check(self.two, [dict(actions[0])], transfer.Rules(peer(write_types=(folder, method))))
		self.assertEqual(kept, [])                       # it contains other types
		for name, allowed in (("news/page", 1), ("news/adds", 0)):
			kept, _ = transfer.check(self.two, [{"path": name, "action": "delete", "conflict": False}], transfer.Rules(peer(write_types=(method,))))
			self.assertEqual(len(kept), allowed, name)

	def plan(self, selected=("news",), mode=transfer.MERGE, baselines=None, rules=None):
		actions, skipped = [], []
		for path in selected:
			found, left = transfer.build(entries(self.one, path), entries(self.two, path), mode, baselines or {}, {path})
			actions += found
			skipped += left
		kept, refused = transfer.check(self.two, actions, rules or transfer.Rules())
		return kept, skipped + refused

	def pack(self, actions):
		stream = tempfile.TemporaryFile()
		transfer.pack(self.one, [(a["path"], a["source"], "whole" if a.get("whole") else a["action"]) for a in actions if a["action"] != "delete"], stream, LIMIT)
		return stream

	def copy(self, *args, **kw):
		actions, skipped = self.plan(*args, **kw)
		self.backup = tempfile.TemporaryFile()
		self.index = transfer.apply(self.two, actions, self.pack(actions), self.backup, LIMIT)
		self.actions = actions
		return {a["path"]: a["action"] for a in actions}, {s["path"]: s["note"] for s in skipped}

	def undo(self):
		kept, skipped = transfer.check(self.two, transfer.build_restore(self.two, self.actions, self.index), transfer.Rules())
		self.assertEqual(skipped, [])
		transfer.apply(self.two, kept, self.backup, tempfile.TemporaryFile(), LIMIT, restoring=True)
		return kept

	def status(self):
		rows = compare.compare(entries(self.one), entries(self.two), {})
		return {r["path"]: r["status"] for r in rows if r["status"] != compare.SAME}

	def snapshot(self, folder):
		return [(e["path"], e.get("fingerprint"), e.get("order"), e.get("roles")) for e in entries(folder)]

	def test_every_type_arrives_and_works(self):
		done, skipped = self.copy()
		self.assertEqual(set(done.values()), {"add"})
		self.assertEqual(len(done), 16)
		self.assertEqual(set(skipped), {"news/acl_users", "news/mail"})
		self.assertEqual(self.status(), {"news/acl_users": compare.NOT_COMPARED, "news/mail": compare.NOT_COMPARED})
		news = self.two.news
		self.assertIn("<p>two</p>", news.page())
		self.assertIn("Olá", news.document())
		self.assertEqual(news.adds(1), 3)
		self.assertIn("<p>text</p>", news.template())
		self.assertEqual(bytes(news.file.data), b"some data")
		self.assertEqual((bytes(news.big.data), news.big.get_size()), (sample.BIG, len(sample.BIG)))
		self.assertEqual(news.image.width, 1)
		self.assertEqual(news.ordered.objectIds(), ["c", "a", "b"])
		self.assertEqual((news.tree.objectCount(), list(news.tree.objectIds()), news.tree.leaf()), (1, ["leaf"], "leaf"))
		self.assertEqual(news.sql._arg.keys(), ["id"])
		self.assertEqual(str(news.sql.template()), "select * from t")
		self.assertEqual((news.external._module, news.external.getId()), ("module", "external"))
		self.assertEqual(news.getProperty("contact"), "someone")
		self.assertEqual(news.page.getOwner().getUserName(), ZopeTestCase.user_name)
		news.adds.ZPythonScript_edit("a", "return a * 2")
		self.assertEqual(news.adds(4), 8)

	def test_update_keeps_what_belongs_to_the_destination(self):
		self.copy()
		self.two.news.page.manage_setLocalRoles("editor", ["Owner", "Reviewer"])
		self.two.news.manage_addFolder("local_only")
		self.two.news.ordered.manage_addDTMLMethod("mine", "", "")
		self.two.news.ordered.moveObjectsToTop(["mine"])
		transaction.savepoint()
		oid = self.two.news.page._p_oid
		self.one.news.page.manage_edit("changed", "New title")
		self.one.news.page.manage_proxy(("Manager",))
		self.one.news.manage_changeProperties(contact="new")
		self.one.news.manage_delProperties(["api_key"])
		self.one.news["adds"].ZPythonScript_edit("x", "return x * 3\n")
		self.one.news.big.manage_upload(io.BytesIO(b"small now"))
		self.one.news.ordered.moveObjectsToTop(["b"])
		before = self.snapshot(self.two)
		done, _ = self.copy()
		self.assertEqual(done, {"news": "update", "news/adds": "update", "news/big": "update", "news/ordered": "update", "news/page": "update"})
		news = self.two.news
		self.assertEqual(news.page._p_oid, oid)
		self.assertEqual(news.page.get_local_roles_for_userid("editor"), ("Owner", "Reviewer"))
		self.assertEqual((news.page(), news.page.title, news.page._proxy_roles), ("changed", "New title", ("Manager",)))
		self.assertEqual((news.adds(2), bytes(news.big.data), news.contact, hasattr(news.aq_explicit, "api_key")), (6, b"small now", "new", False))
		self.assertIn("local_only", news.objectIds())
		self.assertEqual(news.ordered.objectIds(), ["b", "c", "a", "mine"])
		self.undo()
		self.assertEqual(self.snapshot(self.two), before)
		self.assertEqual(self.two.news.adds(1), 3)
		self.assertEqual(bytes(self.two.news.big.data), sample.BIG)

	def test_replace_deletes_and_undo_brings_back(self):
		self.copy()
		self.two.news.manage_addFolder("extra")
		self.two.news.extra.manage_addDTMLMethod("inner", "Inner", "inner text")
		self.two.news.extra.inner.manage_setLocalRoles("someone", ["Reviewer"])
		self.one.news.manage_delObjects(["page"])
		before = self.snapshot(self.two)
		self.assertEqual(self.copy()[0], {})
		done, _ = self.copy(mode=transfer.REPLACE)
		self.assertEqual(done, {"news/extra": "delete", "news/page": "delete"})
		self.assertEqual([a.get("inside") for a in self.actions], [1, None])
		self.assertNotIn("extra", self.two.news.objectIds())
		self.assertIn("mail", self.one.news.objectIds())
		self.undo()
		self.assertEqual(self.snapshot(self.two), before)
		self.assertEqual(self.two.news.extra.inner.get_local_roles_for_userid("someone"), ("Reviewer",))

	def test_other_type(self):
		self.copy()
		self.one.news.manage_delObjects(["page", "tree"])
		self.one.news.manage_addFolder("page")
		self.one.news.page.manage_addDTMLMethod("inside", "", "x")
		self.one.news.manage_addDTMLMethod("tree", "", "now a page")
		self.one.news.ordered.manage_delObjects(["a"])
		self.one.news.ordered.manage_addFolder("a")
		self.one.news.ordered.moveObjectToPosition("a", 1)
		before = self.snapshot(self.two)
		done, _ = self.copy()
		self.assertEqual(done, {"news/page": "swap", "news/page/inside": "add", "news/tree": "swap", "news/ordered/a": "swap"})
		self.assertEqual(self.two.news.ordered.objectIds(), ["c", "a", "b"])
		self.assertEqual(set(self.status()), {"news/acl_users", "news/mail"})
		self.undo()
		self.assertEqual(self.snapshot(self.two), before)

	def test_undo_of_additions(self):
		self.copy()
		kept = self.undo()
		self.assertEqual([(a["path"], a["action"], a["conflict"]) for a in kept], [("news", "delete", False)])
		self.assertEqual(self.two.objectIds(), [])

	def test_conflicts_are_marked(self):
		self.copy()
		marks = {e["path"]: e.get("fingerprint") for e in entries(self.two)}
		self.one.news.page.manage_edit("here", "")
		self.two.news.page.manage_edit("there", "")
		self.one.news.document.manage_edit("here", "")
		self.two.news.manage_addFolder("new_there")
		self.one.news.manage_delObjects(["file"])
		self.two.news.file.manage_upload(io.BytesIO(b"edited"))
		actions, _ = self.plan(mode=transfer.REPLACE, baselines=marks)
		self.assertEqual({a["path"]: a["conflict"] for a in actions}, {"news/page": True, "news/document": False, "news/new_there": False, "news/file": True})

	def test_edit_after_the_plan_stops_everything(self):
		self.copy()
		self.one.news.page.manage_edit("new", "")
		self.one.news.document.manage_edit("new", "")
		actions, _ = self.plan()
		stream = self.pack(actions)
		self.two.news.page.manage_edit("someone was faster", "")
		before = self.snapshot(self.two)
		with self.assertRaisesRegex(transfer.TransferError, "news/page was changed"):
			transfer.apply(self.two, actions, stream, tempfile.TemporaryFile(), LIMIT)
		self.assertEqual(self.snapshot(self.two), before)
		actions, _ = self.plan()
		self.one.news.page.manage_edit("changed at the source", "")
		with self.assertRaisesRegex(transfer.TransferError, "since the comparison"):
			self.pack(actions)

	def test_failure_in_the_middle_undoes_everything(self):
		self.copy()
		self.one.news.page.manage_edit("new", "")
		self.one.news.manage_delObjects(["file"])
		self.one.news.manage_addFolder("file")
		self.one.news.manage_addDTMLMethod("zz", "", "last")
		actions, _ = self.plan(mode=transfer.REPLACE)
		before = self.snapshot(self.two)
		original = transfer._place

		def fail(base, action, *args):
			if action["path"] == "news/zz":
				raise RuntimeError("inner detail")
			return original(base, action, *args)
		with mock.patch.object(transfer, "_place", fail), self.assertLogs("Products.ZInSync"):
			with self.assertRaises(transfer.TransferError) as caught:
				transfer.apply(self.two, actions, self.pack(actions), tempfile.TemporaryFile(), LIMIT)
		self.assertNotIn("inner detail", str(caught.exception))
		self.assertEqual(self.snapshot(self.two), before)
		self.assertEqual(self.two.news.adds(1), 3)

	def test_rules_of_the_peer(self):
		self.copy()
		self.one.news.page.manage_edit("new", "")
		self.one.news.tree.leaf.manage_edit("new", "")
		self.one.news.manage_delObjects(["file"])
		self.one.news.manage_delObjects(["image"])
		self.one.news.manage_addFolder("image")
		kept, skipped = self.plan(mode=transfer.REPLACE, rules=transfer.Rules(peer(may_delete=False, write_paths=("news/tree", "news/file", "news/image"))))
		self.assertEqual([a["path"] for a in kept], ["news/tree/leaf"])
		self.assertEqual({s["path"] for s in skipped}, {"news/page", "news/file", "news/image", *SERVER})

	def test_rights_of_the_account(self):
		self.copy()
		users = self.folder.acl_users
		users._doAddUser("helper", "x", ["Helper"], [])
		self.one.news.page.manage_edit("new", "")
		self.one.news.document.manage_edit("new", "")
		self.one.news.manage_addFolder("fresh")
		self.one.news.manage_addDTMLMethod("text", "", "")
		self.one.news.manage_delObjects(["file"])
		for permission in ("View management screens", "Change DTML Methods", "Add Folders"):
			self.two.news.manage_permission(permission, ["Helper"], 1)
			self.one.news.manage_permission(permission, ["Helper", "Manager"], 1)
		self.two.manage_permission("View management screens", ["Helper", "Manager"], 1)
		actions, _ = transfer.build(entries(self.one, "news"), entries(self.two, "news"), transfer.REPLACE, {}, {"news"})
		newSecurityManager(None, users.getUser("helper").__of__(users))
		kept, skipped = transfer.check(self.two, actions, transfer.Rules())
		self.assertEqual([a["path"] for a in kept], ["news/fresh", "news/page"])
		self.assertEqual({s["path"] for s in skipped}, {"news", "news/document", "news/file", "news/text"})

	def test_proxy_roles_and_permissions_need_rights(self):
		self.copy()
		users = self.folder.acl_users
		users._doAddUser("helper", "x", ["Helper"], [])
		for side in (self.one, self.two):
			for permission in ("View management screens", "Change DTML Methods", "Change proxy roles"):
				side.manage_permission(permission, ["Helper", "Manager"], 1)
		for change, text in ((lambda o: o.manage_proxy(("Manager",)), "proxy roles itself"), (lambda o: o.manage_permission("View", ["Manager"], 0), "permission settings")):
			point = transaction.savepoint()
			change(self.one.news.page)
			actions, _ = self.plan()
			stream = self.pack(actions)
			newSecurityManager(None, users.getUser("helper").__of__(users))
			with self.assertRaisesRegex(transfer.TransferError, text):
				transfer.apply(self.two, actions, stream, tempfile.TemporaryFile(), LIMIT)
			self.login()
			point.rollback()

	def test_locked_objects_are_left_alone(self):
		self.copy()
		self.one.news.page.manage_edit("new", "")
		with mock.patch("OFS.DTMLMethod.DTMLMethod.wl_isLocked", return_value=1, create=True):
			kept, skipped = self.plan()
		self.assertEqual(kept, [])
		self.assertIn("locked", {s["path"]: s["note"] for s in skipped}["news/page"])

	def test_what_holds_protected_things_is_not_deleted(self):
		self.copy()
		self.two.news.ordered.manage_addProduct["MailHost"].manage_addMailHost("mail", "", "localhost", 25)
		self.two.news.tree.manage_addProduct["ZInSync"].manage_addZInSync("zinsync")
		self.one.news.manage_delObjects(["ordered", "tree"])
		kept, skipped = self.plan(mode=transfer.REPLACE)
		self.assertEqual(kept, [])
		self.assertEqual({s["path"] for s in skipped}, {"news/ordered", "news/tree", "news/acl_users", "news/mail"})

	def test_unusable_plans(self):
		self.copy()
		mark = "0" * 64
		folder, method = "OFS.Folder.Folder", "OFS.DTMLMethod.DTMLMethod"
		for path, kind, cls in (
			("x/../y", "add", folder), ("news/acl_users", "add", folder), ("news/_secret", "add", method), ("news/a<b", "add", method), ("news/aq_parent", "add", method),
			("news/REQUEST", "add", method), ("news/page/x", "add", method), ("missing/x", "add", method), ("news/page", "add", method), ("news/nothing", "update", method),
			("news/file", "update", method), ("", "delete", ""), ("", "swap", folder), ("news/new", "add", "os.system"), ("news/new", "add", "OFS.userfolder.UserFolder"),
			("news/new", "add", "Products.MailHost.MailHost.MailHost"), ("news/new", "add", ""), ("news/new", "add", "Products.ZInSync.zinsync.ZInSync"),
			("news/manage_main", "add", method),
		):
			try:
				action = transfer.clean_action({"path": path, "action": kind, "class": cls, "type": "", "source": mark})
				kept, skipped = transfer.check(self.two, [action], transfer.Rules())
			except (ValueError, transfer.TransferError):
				continue
			self.assertEqual((kept, len(skipped)), ([], 1), (path, kind, cls))
		for raw in (None, {}, {"path": 1, "action": "add"}, {"path": "x", "action": "run"}, {"path": "x", "action": "add"}):
			with self.assertRaises(transfer.TransferError):
				transfer.clean_action(raw)

	def hostile(self, path, cls, change, source=None):
		"""Apply a package whose record was changed on the way."""
		self.one.news.page.manage_edit("new", "")
		actions, _ = self.plan()
		good = next(a for a in actions if a["path"] == path)
		stream = tempfile.TemporaryFile()
		writer = package.Writer(stream, LIMIT)
		for record, data in package.read(self.pack([good])):
			body = data.read()
			change(record)
			record.pop("data")
			writer.add(record, len(body), [body])
		writer.close()
		before = self.snapshot(self.two)
		with self.assertRaises(transfer.TransferError) as caught:
			transfer.apply(self.two, [good], stream, tempfile.TemporaryFile(), LIMIT)
		self.assertEqual(self.snapshot(self.two), before)
		return str(caught.exception)

	def test_hostile_packages(self):
		self.copy()
		code = lambda r: r["state"].__setitem__("_code", {"b": "AAAA"})
		for text, change in (
			("not equal", lambda r: r["state"].__setitem__("raw", "other text")),
			("not equal", lambda r: r["state"].__setitem__("surprise", "x")),
			("not allowed", lambda r: r["state"].__setitem__("manage_main", "x")),
			("not allowed", lambda r: r["state"].__setitem__("__class__", "x")),
			("not allowed", lambda r: r["state"].__setitem__("_owner", None)),
			("not allowed", lambda r: r["state"].__setitem__("__ac_local_roles__", {"d": []})),
			("not allowed", lambda r: r["state"].__setitem__("_p_jar", None)),
			("unknown type", lambda r: r["state"].__setitem__("raw", {"pickle": "x"})),
			("another type", lambda r: r.__setitem__("class", "OFS.Folder.Folder")),
			("doesn't contain", lambda r: r.__setitem__("path", "news/else")),
			("list of properties", lambda r: r["state"].__setitem__("_properties", {"l": [{"d": [["id", "manage_main"]]}]})),
			("damaged", lambda r: r.__setitem__("extra", {"l": []})),
		):
			with self.subTest(expected=text):
				self.assertIn(text, self.hostile("news/page", None, change))
		self.one.news["adds"].ZPythonScript_edit("", "return 1\n")
		self.assertIn("not allowed", self.hostile("news/adds", None, code))

	def test_damaged_packages(self):
		self.copy()
		self.one.news.page.manage_edit("new", "")
		actions, _ = self.plan()
		stream = self.pack(actions)
		stream.seek(0)
		whole = stream.read()
		for raw in (b"", whole[:10], whole[:30], whole[:-8], whole[:-1], b"x" + whole, whole[:18] + b"\xff" * 8 + whole[26:], whole[:18] + (5).to_bytes(8, "big") + whole[26:]):
			with self.assertRaises(transfer.TransferError):
				transfer.apply(self.two, actions, io.BytesIO(raw), tempfile.TemporaryFile(), LIMIT)
		self.assertNotEqual(self.two.news.page(), "new")
		with self.assertRaisesRegex(transfer.TransferError, "larger than"):
			transfer.pack(self.one, [(a["path"], a["source"], a["action"]) for a in actions], tempfile.TemporaryFile(), 100)

	def test_selection(self):
		self.assertEqual(transfer.top_paths(["a/b", "a", "a/b/c", "ab", "/c/"]), ["a", "ab", "c"])
		self.assertEqual(transfer.top_paths(["a", ""]), [""])
		kept, skipped = self.plan(["news/page"])
		self.assertEqual(kept, [])
		self.assertIn("doesn't exist on the receiving server", skipped[0]["note"])
		self.copy()
		self.one.news.manage_changeProperties(contact="x")
		self.one.news.page.manage_edit("y", "")
		self.assertEqual(self.copy(["news/page"])[0], {"news/page": "update"})
		self.two.news.manage_addFolder("extra")
		self.assertEqual(self.copy(["news/extra"])[0], {"news/extra": "delete"})


if __name__ == "__main__":
	unittest.main()


class Connections(ZopeTestCase.ZopeTestCase):
	"""Database connections and mail hosts: only where both administrators allow it."""

	def afterSetUp(self):
		from Products.SQLAlchemyDA.da import SAWrapper
		from Products.ZMySQLDA.DA import Connection
		self.setRoles(["Manager"])
		for side in ("one", "two"):
			self.folder.manage_addFolder(side)
		self.one, self.two = self.folder.one, self.folder.two
		mysql = Connection.__new__(Connection)
		mysql.id, mysql.title, mysql.connection_string, mysql.connect_on_load = "mysql", "M", "db@localhost user password-one", False
		mysql.use_unicode = mysql.charset = mysql.auto_create_db = mysql.timeout = None
		self.one._setObject("mysql", mysql)
		self.one._setObject("alchemy", SAWrapper("alchemy", "A"))
		self.one.alchemy.dsn = "sqlite://"
		self.one.manage_addProduct["MailHost"].manage_addMailHost("mail", "Mail", "localhost", 25)
		self.one.mail.smtp_pwd = "password-two"
		self.one.manage_addProduct["OFSP"].manage_addUserFolder()
		transaction.savepoint()

	def listing(self, folder, connections):
		return compare.listing(folder, "", True, connections=connections)["entries"]

	def plan(self, here, there, names=("mysql", "alchemy", "mail", "acl_users")):
		pick = lambda folder, c: [e for e in self.listing(folder, c) if e["path"] in names]
		actions, skipped = transfer.build(pick(self.one, here), pick(self.two, there), transfer.MERGE, {}, set(names))
		kept, refused = transfer.check(self.two, actions, transfer.Rules(connections=there))
		return kept, {s["path"] for s in skipped + refused}

	def test_both_sides_decide(self):
		everything = {"mysql", "alchemy", "mail", "acl_users"}
		for here, there in ((False, False), (False, True), (True, False)):
			kept, skipped = self.plan(here, there)
			self.assertEqual((kept, skipped), ([], everything), (here, there))
		with self.assertRaises(transfer.TransferError):
			transfer.pack(self.one, [("mail", transfer.mark_of(self.one.mail), "add")], io.BytesIO(), LIMIT)

	def copy(self):
		kept, skipped = self.plan(True, True)
		self.assertEqual(skipped, {"acl_users"})
		stream, backup = tempfile.TemporaryFile(), tempfile.TemporaryFile()
		transfer.pack(self.one, [(a["path"], a["source"], a["action"]) for a in kept], stream, LIMIT, True)
		transfer.apply(self.two, kept, stream, backup, LIMIT, rules=transfer.Rules(connections=True))
		return {a["path"]: a["action"] for a in kept}

	def test_copy_and_update(self):
		self.assertEqual(self.copy(), {"mysql": "add", "alchemy": "add", "mail": "add"})
		self.assertEqual(self.two.mysql.connection_string, "db@localhost user password-one")
		self.assertEqual(self.two.mail.smtp_pwd, "password-two")
		self.assertNotEqual(self.two.alchemy.util_id, self.one.alchemy.util_id)
		self.assertEqual(self.two.alchemy.query("select 1")[1], [(1,)])
		before = self.two.alchemy.util_id
		self.one.alchemy.dsn = "sqlite:///:memory:"
		self.assertEqual(self.copy(), {"alchemy": "update"})
		self.assertNotEqual(self.two.alchemy.util_id, before)

	def test_passwords_are_not_shown(self):
		from Products.ZInSync import source
		for name in ("mysql", "alchemy", "mail"):
			shown = json.dumps(source.details(self.one, name, b"k" * 32, True))
			self.assertNotIn("password-", shown)
			self.assertNotIn("sqlite:", shown)
			self.assertNotIn("password-", json.dumps(self.listing(self.one, True)))
			self.assertIn("problem", source.details(self.one, name, b"k" * 32))
