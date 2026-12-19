"""Every type that can be added, through comparing, a described handler, copying, complete copies and undo.

Not part of the usual tests: run it with the interpreter of a Zope that has many products: INTERPRETER tests/every_type.py"""

import importlib
import os
import sys
import tempfile
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[0:0] = [HERE, os.path.join(os.path.dirname(HERE), "src")]

import transaction  # noqa: E402
from Testing import ZopeTestCase  # noqa: E402

import Products  # noqa: E402
from Products.ZInSync import compare  # noqa: E402
from Products.ZInSync import described  # noqa: E402
from Products.ZInSync import handlers  # noqa: E402
from Products.ZInSync import transfer  # noqa: E402
from Products.ZInSync import whole  # noqa: E402

LIMIT = 100 << 20


def filled_catalog(folder):
	import test_catalogs
	test_catalogs.entries(test_catalogs.fill(folder), folder.aq_parent.aq_parent)


def plugin(module, name=None):
	"""A plugin of Pluggable Auth outside its user folder, where it may be copied."""
	def add(folder):
		cls = getattr(importlib.import_module(f"Products.PluggableAuthService.plugins.{module}"), name or module)
		try:
			made = cls("plugin", "Plugin")
		except TypeError:
			made = cls("plugin")
		folder._setObject("plugin", made)
	return add


ADD = {
	"Site Error Log": lambda f: f.manage_addProduct["SiteErrorLog"].manage_addErrorLog(),
	"Virtual Host Monster": lambda f: f.manage_addProduct["SiteAccess"].manage_addVirtualHostMonster("vhm"),
	"Browser Id Manager": lambda f: f.manage_addProduct["Sessions"].constructBrowserIdManager("browser_id_manager"),
	"Session Data Manager": lambda f: f.manage_addProduct["Sessions"].constructSessionDataManager("session_data_manager", path="/temp_folder/session_data"),
	"RAM Cache Manager": lambda f: f.manage_addProduct["StandardCacheManagers"].manage_addRAMCacheManager("ram"),
	"Accelerated HTTP Cache Manager": lambda f: f.manage_addProduct["StandardCacheManagers"].manage_addAcceleratedHTTPCacheManager("accelerated"),
	"ZCatalog": filled_catalog,          # every index type, a lexicon and entries
	"Local File System": lambda f: f.manage_addProduct["LocalFS"].manage_addLocalFS("localfs", "", tempfile.mkdtemp()),
	"Site Report": lambda f: f.manage_addProduct["SiteReport"].manage_addSiteReport("report"),
	"Social Publisher": lambda f: f.manage_addProduct["SocialPublisher"].manage_addSocialPublisher("social"),
	"Transient Object Container": lambda f: f.manage_addProduct["Transience"].constructTransientObjectContainer("transient"),
	"Temporary Folder": lambda f: f.manage_addProduct["TemporaryFolder"].constructTemporaryFolder("temporary"),
	**{f"plugin {name}": plugin(name) for name in (
		"ZODBUserManager", "ZODBRoleManager", "ZODBGroupManager", "HTTPBasicAuthHelper", "CookieAuthHelper", "InlineAuthHelper", "DomainAuthHelper", "SessionAuthHelper", "LocalRolePlugin",
		"DelegatingMultiPlugin", "SearchPrincipalsPlugin", "RecursiveGroupsPlugin", "DynamicGroupsPlugin", "ChallengeProtocolChooser", "RequestTypeSniffer", "ScriptablePlugin",
	)},
}


class Fake:
	zinsyncs, _p_oid = False, None

	def __init__(self):
		self.made = {}

	def own_handlers(self):
		return {name: described.DescribedHandler(d) for name, d in self.made.items()}


class Every(ZopeTestCase.ZopeTestCase):
	def entries(self, side):
		return [e for e in compare.listing(side, "", True)["entries"] if e["path"]]

	def copy(self, *complete):
		a, skipped = transfer.build(self.entries(self.one), self.entries(self.two), transfer.MERGE, {}, {"in"}, complete)
		a, refused = transfer.check(self.two, a, transfer.Rules(whole=True))
		if skipped or refused:
			return f"not copied: {(skipped + refused)[0]['note']}"
		stream, backup = tempfile.TemporaryFile(), tempfile.TemporaryFile()
		transfer.pack(self.one, [(x["path"], x["source"], "whole" if x.get("whole") else x["action"]) for x in a], stream, LIMIT)
		transfer.apply(self.two, a, stream, tempfile.TemporaryFile(), LIMIT, rules=transfer.Rules(whole=True))
		transaction.savepoint(optimistic=True)
		rows = compare.compare(self.entries(self.one), self.entries(self.two), {})
		if any(r["status"] != compare.SAME for r in rows):
			return f"not equal afterwards: {[(r['path'], r['status'], r.get('note')) for r in rows if r['status'] != compare.SAME]}"
		# delete it there, and undo that
		before = [(e["path"], e.get("fingerprint")) for e in self.entries(self.two)]
		gone, _ = transfer.check(self.two, [{"path": "in", "action": "delete", "conflict": False}], transfer.Rules())
		if not gone:
			return "can't be deleted"
		index = transfer.apply(self.two, gone, stream, backup, LIMIT)
		back, refused = transfer.check(self.two, transfer.build_restore(self.two, gone, index), transfer.Rules(whole=True))
		if refused:
			return f"can't be undone: {refused[0]['note']}"
		transfer.apply(self.two, back, backup, tempfile.TemporaryFile(), LIMIT, restoring=True)
		return "ok" if before == [(e["path"], e.get("fingerprint")) for e in self.entries(self.two)] else "undo is not equal"

	def test_every_type(self):
		self.setRoles(["Manager"])
		for name, add in ADD.items():
			result = []
			for how in ("handler", "complete object", "complete folder"):
				point = transaction.savepoint()
				fake = Fake()
				with handlers.working_for(fake):
					try:
						for side in ("one", "two"):
							self.folder.manage_addFolder(side)
						self.one, self.two = self.folder.one, self.folder.two
						self.one.manage_addFolder("in")
						add(self.one["in"])
						transaction.savepoint(optimistic=True)
						obj = self.one["in"].objectValues()[0]
						kind = handlers.class_name(obj)
						if how == "handler" and kind not in handlers.registry():
							found = [obj]
							rows, inner, folder = described.look(kind, found)
							fake.made[kind] = described.clean({"class": kind, "type": obj.meta_type, "folder": folder, "values": {r["name"]: r["choice"] for r in rows}, "texts": [], "inner": inner})
							handlers._working.described = None
							problems, missing = described.trial(fake.made[kind], found)
							result.append(f"trial {problems or 'ok'}{' starts without ' + ', '.join(missing) if missing else ''}; never: {[r['name'] + (' (' + r['problem'] + ')' if r['problem'] else '') for r in rows if r['choice'] == 'never']}")
						path = "in/" + obj.getId()
						if how == "complete object":
							self.two.manage_addFolder("in")
							result.append(f"{how}: {self.whole(path)}")
						else:
							result.append(f"{how}: {self.copy(*(['in'] if how == 'complete folder' else []))}")
					except Exception as exc:
						result.append(f"{how}: {type(exc).__name__}: {str(exc)[:200]}")
						if "-v" in sys.argv:
							traceback.print_exc()
				point.rollback()
			print(f"{name}\n\t" + "\n\t".join(result))
		known = set(ADD) | {handlers.copy_handler(n)[1].meta_type.strip() for n, _ in handlers.copyable_types()}
		print("not tried:", sorted({str(i["name"]).strip() for i in Products.meta_types} - known))

	def whole(self, path):
		obj = self.one.unrestrictedTraverse(path)
		size, stream = whole.dump(obj, LIMIT)
		new = whole.load(stream, type(obj.aq_base))
		self.two["in"]._setObject(new.getId(), new)
		return "ok" if transfer.mark_of(self.two.unrestrictedTraverse(path)) == transfer.mark_of(obj) else "not equal"


if __name__ == "__main__":
	import unittest
	for product in ("ZInSync", "SiteErrorLog", "SiteAccess", "Sessions", "StandardCacheManagers", "ZCatalog", "PluginIndexes", "ZCTextIndex", "LocalFS", "SiteReport", "SocialPublisher", "Transience", "TemporaryFolder", "ZODBMountPoint",
			"PluggableAuthService", "GenericSetup", "PythonScripts", "PageTemplates", "ZSQLMethods", "ExternalMethod", "MailHost", "OFSP", "SQLAlchemyDA", "ZMySQLDA"):
		ZopeTestCase.installProduct(product, quiet=1)
	unittest.main(argv=["x"])
