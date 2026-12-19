"""Catalogs: every type of index, columns and lexicon arrive and work; entries stay on their server."""

import tempfile
from unittest import mock

import transaction
from Acquisition import aq_base
from Testing import ZopeTestCase

from Products.ZInSync import compare
from Products.ZInSync import handlers
from Products.ZInSync import source
from Products.ZInSync import transfer
from Products.ZInSync.handlers import catalogs
from Products.ZInSync.wire import CannotCopy
from test_handlers import LIMIT
from test_handlers import Fake

for name in ("ZInSync", "PythonScripts", "ZCatalog", "PluginIndexes", "ZCTextIndex"):
	ZopeTestCase.installProduct(name, quiet=1)


class Extra:
	def __init__(self, **values):
		self.__dict__.update(values)


SIMPLE = ("FieldIndex", "KeywordIndex", "DateIndex", "PathIndex", "BooleanIndex", "UUIDIndex")


def fill(folder, id="catalog"):
	"""A catalog with every type of index, two columns and two entries."""
	from Products.ZCTextIndex.Lexicon import CaseNormalizer
	from Products.ZCTextIndex.Lexicon import Splitter
	from Products.ZCTextIndex.Lexicon import StopWordRemover
	from Products.ZCTextIndex.ZCTextIndex import PLexicon
	folder.manage_addProduct["ZCatalog"].manage_addZCatalog(id, "All of it")
	catalog = folder[id]
	catalog._setObject("words", PLexicon("words", "Words", Splitter(), CaseNormalizer(), StopWordRemover()))
	for kind in SIMPLE:
		catalog.manage_addIndex("my" + kind, kind, Extra(indexed_attrs="title_of_day" if kind == "DateIndex" else "title"))
	catalog.manage_addIndex("title", "FieldIndex")
	catalog.manage_addIndex("text", "ZCTextIndex", Extra(doc_attr="title", lexicon_id="words", index_type="Okapi BM25 Rank"))
	catalog.manage_addIndex("range", "DateRangeIndex", Extra(since_field="start", until_field="stop"))
	catalog.manage_addIndex("topic", "TopicIndex")
	catalog._catalog.indexes["topic"].addFilteredSet("news", "PythonFilteredSet", "o.title == 'News'")
	catalog.manage_addIndex("both", "CompositeIndex", [{"id": "title", "meta_type": "FieldIndex", "attributes": ["title"]}, {"id": "id", "meta_type": "FieldIndex", "attributes": []}])
	catalog._catalog.indexes["myDateIndex"].index_naive_time_as_local = False
	catalog.manage_addColumn("id")
	catalog.manage_addColumn("title")
	return catalog


def entries(catalog, folder):
	for id, title in (("a", "The first News"), ("b", "Other")):
		if id not in folder.objectIds():
			folder.manage_addFolder(id, title)
		catalog.catalog_object(folder[id], f"/{id}", idxs=["title", "text", "topic", "both"])


class Catalogs(ZopeTestCase.ZopeTestCase):
	def afterSetUp(self):
		self.setRoles(("Manager",))
		for side in ("one", "two"):
			self.folder.manage_addFolder(side)
		self.one, self.two = self.folder.one, self.folder.two
		self.catalog = fill(self.one)
		entries(self.catalog, self.folder)
		transaction.savepoint(optimistic=True)
		context = handlers.working_for(Fake())
		context.__enter__()
		self.addCleanup(context.__exit__, None, None, None)

	def entries(self, side):
		return [e for e in compare.listing(side, "", True)["entries"] if e["path"]]

	def status(self):
		return {r["path"]: r["status"] for r in compare.compare(self.entries(self.one), self.entries(self.two), {})}

	def copy(self, *selected, mode=transfer.MERGE):
		sides = [[e for e in self.entries(s) if any(e["path"] == p or e["path"].startswith(p + "/") for p in selected)] for s in (self.one, self.two)]
		actions, skipped = transfer.build(*sides, mode, {}, set(selected))
		actions, refused = transfer.check(self.two, actions, transfer.Rules())
		self.skipped = skipped + refused
		stream, self.backup = tempfile.TemporaryFile(), tempfile.TemporaryFile()
		transfer.pack(self.one, [(a["path"], a["source"], a["action"]) for a in actions if a["action"] != "delete"], stream, LIMIT)
		self.index = transfer.apply(self.two, actions, stream, self.backup, LIMIT)
		transaction.savepoint(optimistic=True)
		self.actions = actions
		return {a["path"]: a["action"] for a in actions}

	def undo(self):
		actions, skipped = transfer.check(self.two, transfer.build_restore(self.two, self.actions, self.index), transfer.Rules(whole=True))
		self.assertEqual(skipped, [])
		transfer.apply(self.two, actions, self.backup, tempfile.TemporaryFile(), LIMIT, restoring=True)
		transaction.savepoint(optimistic=True)

	def test_everything_arrives_and_works(self):
		self.assertEqual(self.copy("catalog"), {"catalog": "add", "catalog/words": "add"})
		self.assertEqual(set(self.status().values()), {"same"})
		there = self.two.catalog
		self.assertEqual(sorted(there.indexes()), sorted(self.catalog.indexes()))
		self.assertEqual(sorted(there.schema()), ["id", "title"])
		self.assertEqual((len(there), len(self.catalog)), (0, 2))
		self.assertEqual({k: catalogs.settings(v) for k, v in there._catalog.indexes.items()}, {k: catalogs.settings(v) for k, v in self.catalog._catalog.indexes.items()})
		self.assertIs(aq_base(there._catalog.indexes["text"].index._lexicon), aq_base(there.words))
		entries(there, self.folder)
		for query in ({"title": "Other"}, {"text": "news"}, {"title": "The first News", "id": "a"}):
			self.assertEqual([b.id for b in there(**query)], [b.id for b in self.catalog(**query)], query)
			self.assertEqual(len(there(**query)), 1, query)
		self.assertEqual(set(self.status().values()), {"same"})          # entries don't count

	def test_an_update_keeps_the_other_entries(self):
		self.copy("catalog")
		entries(self.two.catalog, self.folder)
		kept = aq_base(self.two.catalog._catalog.indexes["title"])
		self.catalog.delIndex("both")
		self.catalog.manage_addIndex("size", "FieldIndex")
		self.catalog.delColumn("id")
		self.catalog.addColumn("color")
		self.catalog._catalog.indexes["range"]._edit("start", "other")
		status = self.status()
		self.assertEqual(status, {"catalog": "different", "catalog/words": "same"})
		self.assertEqual(self.copy("catalog"), {"catalog": "update"})
		there = self.two.catalog
		self.assertEqual(set(self.status().values()), {"same"})
		self.assertIs(aq_base(there._catalog.indexes["title"]), kept)
		self.assertEqual([(b.title, b.getPath()) for b in there(title="Other")], [("Other", "/b")])
		self.assertEqual(there._catalog.indexes["range"].getUntilField(), "other")
		self.undo()
		there = self.two.catalog
		self.assertIn("both", there.indexes())
		self.assertNotIn("size", there.indexes())
		self.assertEqual((sorted(there.schema()), len(there)), (["id", "title"], 2))

	def test_a_deleted_catalog_comes_back_with_its_entries(self):
		self.copy("catalog")
		entries(self.two.catalog, self.folder)
		self.one.manage_delObjects(["catalog"])
		self.assertEqual(self.copy("catalog"), {"catalog": "delete"})
		self.undo()
		self.assertEqual(len(self.two.catalog(text="news")), 1)

	def test_lexicon(self):
		self.copy("catalog")
		entries(self.two.catalog, self.folder)
		self.catalog.words._pipeline = self.catalog.words._pipeline[:1]
		self.assertEqual(self.status()["catalog/words"], "different")
		self.assertEqual(self.copy("catalog/words"), {"catalog/words": "update"})
		self.assertEqual(self.two.catalog.words.getPipelineNames(), ["Splitter"])
		self.assertEqual(self.two.catalog.words.length(), 2 + 1)          # its words stay: "the" was left out
		# another lexicon with the same id: the index doesn't keep the old one
		self.two.catalog.manage_delObjects(["words"])
		self.copy("catalog/words")
		self.assertIs(aq_base(self.two.catalog._catalog.indexes["text"].index._lexicon), aq_base(self.two.catalog.words))

	def test_a_missing_lexicon_changes_nothing(self):
		self.two.manage_addProduct["ZCatalog"].manage_addZCatalog("catalog", "Old")
		sides = [self.entries(self.one)[:1], self.entries(self.two)[:1]]
		actions, _ = transfer.check(self.two, transfer.build(*sides, transfer.SELF, {}, {"catalog"})[0], transfer.Rules())
		stream = tempfile.TemporaryFile()
		transfer.pack(self.one, [(a["path"], a["source"], a["action"]) for a in actions], stream, LIMIT)
		with self.assertRaisesRegex(transfer.TransferError, "needs the lexicon words"):
			transfer.apply(self.two, actions, stream, tempfile.TemporaryFile(), LIMIT)
		self.assertEqual((self.two.catalog.title, list(self.two.catalog.indexes())), ("Old", []))

	def test_an_unknown_index(self):
		with mock.patch.object(catalogs, "INDEXES", catalogs.INDEXES - {"Products.PluginIndexes.PathIndex.PathIndex.PathIndex"}):
			self.assertEqual(self.copy("catalog"), {})
			self.assertIn("myPathIndex is of a type that ZInSync doesn't know", self.skipped[0]["note"])
			self.assertTrue(self.skipped[0]["whole"])

	def test_what_people_see(self):
		self.copy("catalog")
		self.catalog.manage_addIndex("keywords", "KeywordIndex")
		sides = [source.details(s, "catalog", b"k" * 32) for s in (self.one, self.two)]
		rows = source.differences(*sides)
		self.assertEqual([(r["label"], r["here"], r["there"]) for r in rows], [("index keywords", "KeywordIndex, indexed_attrs: keywords", "(not set)")])
		handler = handlers.handler_for(self.catalog)
		self.assertIn("title (FieldIndex)", handler.say_extra(handler.pack_extra(self.catalog)))

	def test_hostile_indexes(self):
		good = "Products.PluginIndexes.FieldIndex.FieldIndex.FieldIndex"
		for name, kind, values in (
			("x", "os.system", {}), ("x", "OFS.Folder.Folder", {}), ("_x", good, {}), ("", good, {}), ("x", good, []), ("x", good, {"clear": "a"}), ("x", good, {"_index": "a"}),
			("x", good, {"index_object__roles__": None}), ("x", good, {"_View_Permission": ("Anonymous",)}), ("x", good, {"__class__": "a"}), ("x", good, {"_p_jar": "a"}), ("x", good, {1: 2}),
			("x", good.replace("Field", "Topic"), {"filteredSets": [["a", "Other", "1"]]}),
			("x", good.replace("Field", "Composite"), {"_components": [["a"]]}), ("x", "Products.ZCTextIndex.ZCTextIndex.ZCTextIndex", {"lexicon_id": "nothing"}),
			("x", "Products.ZCTextIndex.ZCTextIndex.ZCTextIndex", {"lexicon_id": "words", "_index_type": "Other", "_fieldname": "a"}),
		):
			with self.assertRaises(CannotCopy, msg=(name, kind, values)):
				catalogs.new_index(name, kind, values, self.catalog)
		for extra in ({}, {"columns": "id", "indexes": {}}, {"columns": [], "indexes": []}, {"columns": [], "indexes": {"a": good}}, {"columns": ["_a"], "indexes": {}}, {"columns": [1], "indexes": {}}):
			with self.assertRaises(CannotCopy, msg=extra):
				handlers.handler_for(self.catalog).finish(self.catalog, extra)

	def test_temporary_folder(self):
		if not ZopeTestCase.hasProduct("TemporaryFolder"):
			self.skipTest("Products.TemporaryFolder is not installed")
		ZopeTestCase.installProduct("TemporaryFolder", quiet=1)
		self.one.manage_addFolder("in")
		self.one["in"].manage_addProduct["TemporaryFolder"].constructTemporaryFolder("temporary")
		transaction.savepoint(optimistic=True)
		self.assertIn("memory of one server", handlers.excluded(self.one["in"].temporary))
		self.assertEqual(handlers.excluded(self.one["in"]), "")
		self.assertEqual(self.copy("in"), {"in": "add"})
		self.assertEqual([s["path"] for s in self.skipped], ["in/temporary"])
		self.assertEqual(list(self.two["in"].objectIds()), [])
