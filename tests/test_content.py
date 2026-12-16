"""Fingerprints: equal when the content is equal, different for every change that means something."""

import io
import unittest

import transaction
from DateTime import DateTime
from persistent.mapping import PersistentMapping
from Testing import ZopeTestCase

import sample
from Products.ZInSync import compare
from Products.ZInSync import handlers
from Products.ZInSync import source
from Products.ZInSync.content import CannotCompare
from Products.ZInSync.content import fingerprint
from Products.ZInSync.content import plain

for name in ("ZInSync", "PythonScripts", "PageTemplates", "ZSQLMethods", "BTreeFolder2", "ExternalMethod", "MailHost", "OFSP"):
	ZopeTestCase.installProduct(name, quiet=1)


def setUpModule():
	from Testing.ZopeTestCase import layer
	layer.ZopeLite.setUp()


def mark(obj):
	content, exact = handlers.describe(obj)
	return handlers.object_fingerprint(obj, content)


class Plain(unittest.TestCase):
	def test_different_values_differ(self):
		values = [None, False, 0, 0.0, "", b"", [], {}, "0", b"0", 1, True, 1.0, "1", [1], ["1"], [[1]], {"1": 1}, [["1", 1]], "ab", ["a", "b"], ["ab"]]
		marks = [fingerprint(v) for v in values]
		self.assertEqual(len(set(marks)), len(values))

	def test_order_of_mappings_and_sets_is_ignored(self):
		self.assertEqual(plain({"a": 1, "b": 2}), plain({"b": 2, "a": 1}))
		self.assertEqual(plain({3, 1, 2}), plain({2, 3, 1}))
		self.assertNotEqual(plain([1, 2]), plain([2, 1]))

	def test_unusual_values(self):
		loop = PersistentMapping()
		loop["self"] = loop
		plain(loop)
		self.assertNotEqual(plain(DateTime("2026/01/01")), plain(DateTime("2026/01/02")))
		fingerprint(plain("\udce9"))
		with self.assertRaises(CannotCompare):
			plain(x for x in ())
		deep = []
		for _ in range(500):
			deep = [deep]
		with self.assertRaises(CannotCompare):
			plain(deep)


class Objects(ZopeTestCase.ZopeTestCase):
	def afterSetUp(self):
		self.setRoles(["Manager"])
		self.folder.manage_addFolder("one")
		self.folder.manage_addFolder("two")
		sample.fill(self.folder.one)
		sample.fill(self.folder.two)
		transaction.savepoint()
		self.one, self.two = self.folder.one.news, self.folder.two.news

	def test_built_separately_is_equal(self):
		rows = self.rows()
		self.assertEqual(len(rows), 19)
		for row in rows:
			expected = compare.NOT_COMPARED if row["path"].endswith(("acl_users", "mail")) else compare.SAME
			self.assertEqual(row["status"], expected, row)

	def rows(self, baselines=None):
		lists = [compare.listing(side, "", True)["entries"] for side in (self.folder.one, self.folder.two)]
		return compare.compare(*lists, baselines or {})

	def test_every_change_is_seen(self):
		changes = {
			"page": [lambda o: o.manage_edit("<p>one</p>\n", "A page"), lambda o: o.manage_edit(o.raw, "New"),
				lambda o: o.manage_proxy(("Manager",)), lambda o: o.manage_permission("View", ["Manager"], 0),
				lambda o: o.manage_permission("View", ["Manager"], 1)],
			"document": [lambda o: o.manage_edit("x", "A document"), lambda o: o.manage_addProperty("p", "v", "string")],
			"adds": [lambda o: o.ZPythonScript_edit("a, b=2", "return a - b\n"), lambda o: o.ZPythonScript_edit("a, b=3", o._body),
				lambda o: o.ZPythonScript_setTitle("New"), lambda o: o.ZBindings_edit({"name_context": "ctx"}),
				lambda o: o.manage_proxy(("Manager",))],
			"template": [lambda o: o.pt_edit("<b>x</b>", "text/html"), lambda o: o.pt_edit(o._text, "text/plain"), lambda o: o.pt_setTitle("New")],
			"file": [lambda o: o.manage_upload(io.BytesIO(b"other data")), lambda o: o.manage_edit("A file", "text/x-other"),
				lambda o: o.manage_edit("A file", o.content_type, "precondition")],
			"big": [lambda o: o.manage_upload(io.BytesIO(sample.BIG[:-1] + b"x")), lambda o: o.manage_upload(io.BytesIO(sample.BIG + b"x"))],
			"image": [lambda o: o.manage_upload(io.BytesIO(sample.PNG + b"x")), lambda o: o.manage_changeProperties(title="New")],
			"sql": [lambda o: o.manage_edit("Query", "db", "id:int", "select 1"), lambda o: o.manage_edit("Query", "other", "id:int", "select * from t"),
				lambda o: o.manage_edit("Query", "db", "id:string", "select * from t"), lambda o: o.manage_advanced(5, 100, 0, "", "")],
			"ordered": [lambda o: o.manage_changeProperties(title="New")],
			"tree": [lambda o: setattr(o, "title", "New")],
			"external": [lambda o: setattr(o, "_function", "other"), lambda o: setattr(o, "_module", "other"), lambda o: setattr(o, "title", "other")],
			"": [lambda o: o.manage_changeProperties(contact="else"), lambda o: o.manage_delProperties(["contact"]),
				lambda o: o._addRole("Editor"), lambda o: setattr(o, "unknown_attribute", 1)],
		}
		for name, edits in changes.items():
			for number, edit in enumerate(edits):
				with self.subTest(object=name, change=number):
					point = transaction.savepoint()
					obj = self.two[name] if name else self.two
					before = mark(obj)
					edit(obj)
					self.assertNotEqual(before, mark(obj))
					point.rollback()

	def test_meaningless_changes_are_ignored(self):
		page, big, script = self.two.page, self.two.big, self.two["adds"]
		before = [mark(o) for o in (page, big, script)]
		page.manage_setLocalRoles("someone", ["Owner"])
		page.http__refreshEtag()
		big.http__refreshEtag()
		big._v_anything = 1
		page.changeOwnership(self.folder.acl_users.getUser(ZopeTestCase.user_name), 0)
		script.Python_magic, script._code = b"x", None
		page._p_changed = True
		transaction.savepoint()
		self.assertEqual(before, [mark(o) for o in (page, big, script)])
		row = [r for r in self.rows() if r["path"] == "news/page"][0]
		self.assertEqual((row["status"], row["note"]), (compare.SAME, "local roles differ"))

	def test_same_data_in_other_pieces_is_equal(self):
		from OFS.Image import Pdata
		first, last = Pdata(sample.BIG[:1000]), Pdata(sample.BIG[1000:])
		first.next = last
		self.two.big.data = first
		self.assertEqual(mark(self.one.big), mark(self.two.big))
		self.two.big.data = sample.BIG
		self.assertEqual(mark(self.one.big), mark(self.two.big))

	def test_order(self):
		self.two.ordered.moveObjectsToTop(["b"])
		row = [r for r in self.rows() if r["path"] == "news/ordered"][0]
		self.assertEqual((row["status"], row["note"]), (compare.DIFFERENT, "order of the contents differs"))
		self.two.ordered.moveObjectsToBottom(["b"])
		self.two.ordered.manage_addDTMLMethod("extra", "", "")
		status = {r["path"]: r["status"] for r in self.rows()}
		self.assertEqual(status["news/ordered"], compare.SAME)
		self.assertEqual(status["news/ordered/extra"], compare.ONLY_THERE)

	def test_statuses(self):
		marks = {r["path"]: r["here"].get("fingerprint") for r in self.rows()}
		self.one.page.manage_edit("here", "A page")
		self.two.document.manage_edit("there", "A document")
		self.one["adds"].ZPythonScript_edit("", "return 1\n")
		self.two["adds"].ZPythonScript_edit("", "return 2\n")
		self.two.manage_delObjects(["file", "tree"])
		self.two.manage_addFolder("file")
		status = {r["path"]: r for r in self.rows(marks)}
		self.assertEqual(status["news/page"]["status"], compare.CHANGED_HERE)
		self.assertEqual(status["news/document"]["status"], compare.CHANGED_THERE)
		self.assertEqual(status["news/adds"]["status"], compare.CONFLICT)
		self.assertEqual(status["news/file"]["status"], compare.OTHER_TYPE)
		self.assertEqual(status["news/tree"]["status"], compare.ONLY_HERE)
		self.assertEqual(status["news/tree"]["inside"], 1)
		self.assertNotIn("news/tree/leaf", status)
		self.assertEqual({r["path"]: r["status"] for r in self.rows()}["news/page"], compare.DIFFERENT)

	def test_unknown_types(self):
		from OFS.SimpleItem import SimpleItem
		for side in (self.one, self.two):
			thing = SimpleItem()
			thing.id, thing.value = "thing", 1
			side._setObject("thing", thing)
		get = lambda: [r for r in self.rows() if r["path"] == "news/thing"][0]["status"]
		self.assertEqual(get(), compare.SAME)
		self.two.thing.value = 2
		self.assertEqual(get(), compare.UNKNOWN)
		self.assertEqual([r["here"] for r in source.differences(source.details(self.one, "thing", b"k"), source.details(self.two, "thing", b"k"))], ["(not shown)"])
		self.one.thing.value = self.two.thing.value = (x for x in ())
		self.assertEqual(get(), compare.UNKNOWN)

	def test_failing_handler_is_unknown(self):
		class Failing(handlers.TypeHandler):
			def content(self, obj):
				raise RuntimeError("secret detail")
		name = "OFS.DTMLMethod.DTMLMethod"
		original = handlers.registry()[name]
		handlers.registry()[name] = Failing()
		try:
			with self.assertLogs("Products.ZInSync"):
				row = [r for r in self.rows() if r["path"] == "news/page"][0]
		finally:
			handlers.registry()[name] = original
		self.assertEqual(row["status"], compare.UNKNOWN)
		self.assertNotIn("secret detail", row["note"])

	def test_pages_of_a_listing(self):
		whole = compare.listing(self.folder.one, "", True)["entries"]
		for size in (1, 2, 3, 5, 18, 19):
			collected, after = [], None
			while True:
				page = compare.listing(self.folder.one, "", True, after, limit=size)
				collected += page["entries"]
				after = page["next"]
				if after is None:
					break
			self.assertEqual([e["path"] for e in collected], [e["path"] for e in whole], size)

	def test_paths_stay_inside(self):
		for path in ("..", "news/../..", "./news", "news/\x00"):
			with self.assertRaises(ValueError):
				compare.listing(self.folder.one, path, True)
		for path in ("two", "acl_users", "news/page/raw", "news/objectIds", "news/page/news", "_owner", "news/acl_users/x"):
			with self.assertRaises(compare.NotFound, msg=path):
				compare.listing(self.folder.one, path, True)

	def test_details_and_differences(self):
		self.two.page.manage_edit("<p>one</p>\n<p>2</p>\n<p>three</p>\n", "Other")
		self.two.manage_changeProperties(api_key="different-value", contact="else")
		self.two.manage_setLocalRoles("someone", ["Owner"])
		here, there = (source.details(side, "page", b"k") for side in (self.one, self.two))
		rows = {r["label"]: r for r in source.differences(here, there)}
		self.assertEqual(sorted(rows), ["source", "title"])
		self.assertEqual([line["text"] for line in rows["source"]["lines"] if line["kind"] == "here"], ["<p>two</p>"])
		self.assertEqual([line["text"] for line in rows["source"]["lines"] if line["kind"] == "there"], ["<p>2</p>"])
		here, there = (source.details(side, "", b"k") for side in (self.one, self.two))
		self.assertNotIn("sample-value", repr(here))
		rows = {r["label"]: r for r in source.differences(here, there)}
		self.assertEqual(rows["property api_key"]["here"], "(not shown)")
		self.assertEqual(rows["property contact"]["there"], "else (string)")
		self.assertEqual([r["user"] for r in source.role_differences(here, there)], ["someone"])


if __name__ == "__main__":
	unittest.main()
