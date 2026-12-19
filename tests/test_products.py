"""Two Zopes with products that bring their own handlers, and ZInSync objects themselves. Skipped where those products are not installed."""

import importlib.util
import unittest

import test_servers
import test_zmi

from Products.ZInSync import compare
from Products.ZInSync import handlers

INSTALLED = all(importlib.util.find_spec(name) for name in ("Products.SiteReport", "Products.SocialPublisher"))


def setUpModule():
	from Testing.ZopeTestCase import layer
	layer.ZopeLite.setUp()


class Copies(test_zmi.Base):
	"""ZInSync objects are copied only if the settings allow it, and without anything that belongs to a server."""

	def test_zinsync_objects(self):
		self.folder.news.manage_addProduct["ZInSync"].manage_addZInSync("inner", "Inner")
		inner = self.folder.news.inner
		row = lambda: {r["path"]: r for r in compare.listing(self.folder, "", True)["entries"]}["news/inner"]
		with handlers.working_for(self.z):
			self.assertIn("belongs to one server", row()["excluded"])
		self.z.zinsyncs = True
		with handlers.working_for(self.z):
			before = row()["fingerprint"]
			handler = handlers.handler_for(inner)
			packed = handler.pack(inner)
			self.assertEqual(sorted(packed), ["title"])
			inner._peers["x"], inner.connections = "server", True
			self.assertEqual(row()["fingerprint"], before)
			inner.timeout = 12
			self.assertNotEqual(row()["fingerprint"], before)
			self.assertEqual(sorted(handler.pack(inner)), ["timeout", "title"])
			self.assertIn("belongs to one server", handlers.excluded(self.z))


@unittest.skipUnless(INSTALLED, "needs Products.SiteReport and Products.SocialPublisher")
class Together(test_servers.Pair):
	more = ("products",)

	def test_1_push_compare_undo(self):
		page = self.one.page("manage_handlers")
		self.assertEqual(page.count("Comes with its product"), 2)
		self.one.open(f"{self.one.base}/tools/social/manage_changeProperties", {"timeout:int": "44"})
		page, job = self.prepare("push", "tools")
		self.assertIn("3 added", page)
		self.assertNotIn("Not copied", page)
		self.assertIn("Done", self.run_job(job))
		self.assertEqual({p: s for p, s in self.status().items() if p.startswith("tools")}, {})
		self.assertIn("44", self.two.open(f"{self.two.base}/tools/social/manage_propertiesForm"))
		self.assertIn("Site Report", self.two.open(f"{self.two.base}/tools/report/manage_check"))
		self.assertIn("Done", self.undo(self.two)[1])
		self.assertEqual(self.status()["tools"], "Only here")

	def test_2_equal_with_deleting(self):
		_, job = self.prepare("push", "tools")
		self.run_job(job)
		self.one.open(f"{self.one.base}/tools/manage_delObjects", {"ids:list": "report"})
		page, job = self.prepare("push", "tools", mode="replace")
		self.assertIn("1 deleted", page)
		self.assertIn("Done", self.run_job(job, confirm_delete="1", confirm_conflict="1"))
		self.assertNotIn('"report"', self.two.open(f"{self.two.base}/tools/manage_main"))
		self.assertIn("Done", self.undo(self.two)[1])
		self.assertIn("Site Report", self.two.open(f"{self.two.base}/tools/report/manage_check"))


if __name__ == "__main__":
	unittest.main()
