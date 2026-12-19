"""Local roles: the role Owner of new objects, taking local roles away, and giving them back by undoing that."""

import html
import json
import re
import tempfile
import unittest
from unittest import mock
from urllib.parse import urlencode

from Testing import ZopeTestCase

import test_handlers
from Products.ZInSync import client
from Products.ZInSync import compare
from Products.ZInSync import handlers
from Products.ZInSync import peers
from Products.ZInSync import source
from Products.ZInSync import transfer
from test_handlers import LIMIT
from test_handlers import VAULT
from test_servers import Pair
from test_zmi import HOSTILE
from test_zmi import Base


def setUpModule():
	from Testing.ZopeTestCase import layer
	layer.ZopeLite.setUp()


def roles(obj):
	return handlers.local_roles(obj)


class NewObjects(test_handlers.Others):
	def test_the_role_of_the_original_decides(self):
		self.one.manage_addFolder("with")
		self.one.manage_addFolder("without")
		self.one["without"].manage_addDTMLMethod("inside", "", "text")
		for obj in (self.one["without"], self.one["without"].inside):
			obj.manage_delLocalRoles(list(roles(obj)))
		user = list(roles(self.one["with"]))[0]
		self.copy(paths=["with", "without"])
		self.assertEqual(roles(self.two["with"]), {user: ["Owner"]})
		self.assertEqual((roles(self.two["without"]), roles(self.two["without"].inside)), ({}, {}))
		self.assertNotIn("__ac_local_roles__", self.two["without"].aq_base.__dict__)

	def test_complete_copies(self):
		for with_owner in (True, False):
			if not with_owner:
				self.one.vault.manage_delLocalRoles(list(roles(self.one.vault)))
				self.two.manage_delObjects(["vault"])
			self.copy("vault", paths=["vault"])
			self.assertEqual(bool(roles(self.two.vault)), with_owner)

	def test_older_servers_do_not_say(self):
		self.one.manage_addFolder("old")
		self.one.old.manage_delLocalRoles(list(roles(self.one.old)))
		before = transfer.package.Writer.add
		with mock.patch.object(transfer.package.Writer, "add", lambda w, record, *more: before(w, {k: v for k, v in record.items() if k != "owner_role"}, *more)):
			self.copy(paths=["old"])
		self.assertTrue(roles(self.two.old))

	def test_undo_gives_back_what_was_there(self):
		for present in ({}, {"someone": ["Reviewer"]}):
			self.two.manage_addFolder("gone")
			self.two.gone.aq_base.__ac_local_roles__ = dict(present) or None
			self.copy(paths=["gone"])
			self.assertNotIn("gone", self.two.objectIds())
			self.undo()
			self.assertEqual(roles(self.two.gone), present)
			self.two.manage_delObjects(["gone"])


class LeftOut(test_handlers.Others):
	def test_values_that_can_not_be_copied_are_named(self):
		description, problems, missing = self.make(VAULT, file="always")
		self.assertEqual((description["values"]["helper"], problems, missing), ("never", [], ["helper"]))
		self.copy(paths=["vault"])
		action, = self.actions
		self.assertEqual(action["left_out"], "helper")
		row, = [r for r in compare.compare(self.entries(self.one), self.entries(self.two), {}) if r["path"] == "vault"]
		self.assertEqual(row["status"], "same")
		self.assertIn("can't be copied: helper", row["note"])


class LookAlikes(unittest.TestCase):
	def rows(self, here, there):
		sides = [{"items": {"a": {"digest": str(n), "value": source.readable(v), "kind": source.kind_of(v)}}} for n, v in enumerate((here, there))]
		return source.differences(*sides)[0]["note"]

	def test_same_text_other_type(self):
		self.assertEqual(self.rows("0", 0), "the same value, but stored as another type: text here, number there")
		self.assertEqual(self.rows("1", "2"), "")
		self.assertIn("stored differently", self.rows(["a, b"], ["a", "b"]))
		old = {"items": {"a": {"digest": "2", "value": "0"}}}          # a server with an older version doesn't say the type
		self.assertIn("stored differently", source.differences({"items": {"a": {"digest": "1", "value": "0", "kind": "number"}}}, old)[0]["note"])


class Taking(test_handlers.Others):
	def afterSetUp(self):
		super().afterSetUp()
		self.one.box.aq_base.__ac_local_roles__ = {"ann": ["Owner", "Manager"], "bob": ["Reviewer"]}
		self.one.box.inside.aq_base.__ac_local_roles__ = {"ann": ["Owner"]}

	def take(self, changes, rules=None):
		actions = [transfer.clean_action({"path": p, "action": "roles", "remove": r}) for p, r in changes.items()]
		self.done, self.skipped = transfer.check(self.one, actions, rules or transfer.Rules())
		stream = tempfile.TemporaryFile()
		transfer.package.Writer(stream, LIMIT).close()
		self.index = transfer.apply(self.one, self.done, stream, tempfile.TemporaryFile(), LIMIT)

	def test_take_and_give_back(self):
		mark = transfer.mark_of(self.one.box)
		self.take({"box": {"ann": ["Owner", "Other"], "eve": ["Owner"]}, "box/inside": {"ann": ["Owner"]}, "strict": {"ann": ["Manager"]}})
		self.assertEqual([(a["path"], a["remove"]) for a in self.done], [("box", {"ann": ["Owner"]}), ("box/inside", {"ann": ["Owner"]})])
		self.assertIn("doesn't have these", self.skipped[0]["note"])
		self.assertEqual((roles(self.one.box), roles(self.one.box.inside)), ({"ann": ["Manager"], "bob": ["Reviewer"]}, {}))
		self.assertEqual(transfer.mark_of(self.one.box), mark)
		self.one.box.manage_setLocalRoles("new", ["Editor"])          # a later change stays
		back, skipped = transfer.check(self.one, transfer.build_restore(self.one, self.done, self.index), transfer.Rules())
		self.assertEqual(skipped, [])
		stream = tempfile.TemporaryFile()
		transfer.package.Writer(stream, LIMIT).close()
		transfer.apply(self.one, back, stream, tempfile.TemporaryFile(), LIMIT, restoring=True)
		self.assertEqual(roles(self.one.box), {"ann": ["Manager", "Owner"], "bob": ["Reviewer"], "new": ["Editor"]})
		self.assertEqual([a["remove"] for a in transfer.build_restore(self.one, back, [])], [{"ann": ["Owner"]}] * 2)

	def test_changed_meanwhile(self):
		actions, _ = transfer.check(self.one, [{"path": "box", "action": "roles", "conflict": False, "remove": {"ann": ["Owner"]}}], transfer.Rules())
		self.one.box.manage_setLocalRoles("eve", ["Manager"])
		stream = tempfile.TemporaryFile()
		transfer.package.Writer(stream, LIMIT).close()
		with self.assertRaisesRegex(transfer.TransferError, "changed meanwhile"):
			transfer.apply(self.one, actions, stream, tempfile.TemporaryFile(), LIMIT)
		self.assertIn("ann", roles(self.one.box))

	def test_rules_and_rights(self):
		peer = peers.Peer("p", "P", "", "k")
		peer.may_write, peer.write_paths = True, ("strict",)
		self.take({"box": {"ann": ["Owner"]}}, transfer.Rules(peer))
		self.assertIn("at this path", self.skipped[0]["note"])
		peer.write_paths, peer.write_types = (), ("OFS.Folder.Folder",)
		self.take({"box": {"ann": ["Owner"]}}, transfer.Rules(peer))
		self.assertIn("type", self.skipped[0]["note"])
		self.one.box.manage_permission("Change permissions", ["Nobody"], 0)
		self.take({"box": {"ann": ["Owner"]}})
		self.assertIn("may not change local roles", self.skipped[0]["note"])
		self.folder.manage_addFolder("users")
		self.one.manage_addProduct["OFSP"].manage_addUserFolder()
		self.take({"acl_users": {"ann": ["Owner"]}, "nothing": {"ann": ["Owner"]}})
		self.assertEqual((len(self.done), len(self.skipped)), (0, 2))
		self.assertIn("ann", roles(self.one.box))

	def test_hostile_requests(self):
		for remove in (None, {}, [], {"ann": "Owner"}, {"ann": []}, {"ann": [1]}, {1: ["Owner"]}):
			with self.assertRaises(transfer.TransferError, msg=remove):
				transfer.clean_action({"path": "box", "action": "roles", "remove": remove})
		made = transfer.clean_action({"path": "box", "action": "roles", "remove": {"ann": ["Owner"]}, "give": {"eve": ["Manager"]}, "dest": "x"})
		self.assertEqual(set(made), {"path", "action", "conflict", "remove"})
		with self.assertRaises(transfer.TransferError):
			transfer.clean_action({"path": "box", "action": "roles", "give": {"eve": ["Manager"]}})
		with self.assertRaises(ValueError):
			transfer.clean_action({"path": "../box", "action": "roles", "remove": {"ann": ["Owner"]}})

	def test_listing(self):
		rows, complete = transfer.roles_below(self.one, ["box", "box/inside", "nothing"], 100)
		self.assertEqual([(r["path"], r["roles"]) for r in rows], [("box", {"ann": ["Manager", "Owner"], "bob": ["Reviewer"]}), ("box/inside", {"ann": ["Owner"]})])
		self.assertTrue(complete)
		self.assertFalse(transfer.roles_below(self.one, ["box"], 1)[1])


for _cls in (NewObjects, LeftOut, Taking):
	for _name in [n for n in dir(test_handlers.Others) if n.startswith("test_")]:
		setattr(_cls, _name, None)          # they run in their own module


class Pages(Base):
	def test_overview(self):
		answer = self.get("manage_overview")
		self.assertIn("No server is paired", answer.getBody().decode())
		peer = self.pair(may_read="1", user=ZopeTestCase.user_name)
		self.assertIn("Not yet", self.get("manage_overview").getBody().decode())
		with mock.patch.object(client, "call", return_value={"entries": [], "next": None}):
			self.get("manage_compare?server=other&path=news&deep=1")
		self.assertEqual(peer.last_comparison[1], "news")
		text = self.get("manage_overview").getBody().decode()
		for part in ("Other", "Only here", "manage_compare?server=other&amp;path=news", "Nothing has been transferred"):
			self.assertIn(part, text)

	def test_the_address_of_the_object(self):
		self.assertEqual(self.get("").getStatus(), 302)
		self.assertTrue(self.get("").getHeader("Location").endswith("/manage_overview"))
		for page in ("", "manage_overview"):
			self.assertEqual(self.get(page, basic=None).getStatus(), 401)

	def test_overview_shows_only_what_the_tabs_would(self):
		self.pair()
		self.folder.acl_users._doAddUser("reader", "reader-password", ["Reader"], [])
		self.folder.manage_permission("View management screens", ["Reader"], 1)
		text = self.get("manage_overview", basic="reader:reader-password").getBody().decode().split("<main", 1)[1]
		self.assertNotIn("Other", text)
		self.assertNotIn("Last transfers", text)
		self.folder.manage_permission("ZInSync: Compare", ["Reader"], 1)
		text = self.get("manage_overview", basic="reader:reader-password").getBody().decode().split("<main", 1)[1]
		self.assertIn("Other", text)
		self.assertNotIn("manage_server?", text)

	def test_forms(self):
		self.pair()
		for form in ("manage_roles", "manage_prepareRoles"):
			self.assertEqual(self.post(form, token=False, server="other").getStatus(), 403)
			self.assertEqual(self.get(f"{form}?server=other").getStatus(), 404)
			self.assertEqual(self.post(form, basic=None, server="other").getStatus(), 401)
			self.assertIn("Nothing was changed", self.post(form, server="other", where="here").getBody().decode())
		for bad in ("x", "[]", "[1,2,3]", '["a","b"]', "{}"):
			self.assertIn("Nothing was changed", self.post("manage_prepareRoles", server="other", where="here", **{"roles:list": bad}).getBody().decode(), bad)

	def test_hostile_names(self):
		self.pair()
		for value in HOSTILE:
			self.folder.news.aq_base.__ac_local_roles__ = {value: [value]}
			text = self.post("manage_roles", server="other", where="here", **{"paths:list": "news"}).getBody().decode().split("<main", 1)[1]
			self.assertNotIn(value, text)
			row = {"path": "news", "type": value, "roles": {value: [value]}}
			with mock.patch.object(client, "call", return_value={"rows": [row], "complete": True}):
				text = self.post("manage_roles", server="other", where="there", **{"paths:list": "news"}).getBody().decode().split("<main", 1)[1]
			self.assertNotIn(value, text)
			answer = self.post("manage_prepareRoles", server="other", where="here", **{"roles:list": json.dumps(["news", value, value])})
			text = self.get(answer.getHeader("Location").split("/zinsync/")[1]).getBody().decode().split("<main", 1)[1]
			self.assertIn("news", text)
			self.assertNotIn(value, text)
		for answer in ({}, {"rows": [1]}, {"rows": [{"path": "../x", "roles": {"a": ["b"]}}]}, {"rows": [{"path": "x", "roles": {"a": "b"}}]}):
			with mock.patch.object(client, "call", return_value=answer):
				self.assertEqual(self.post("manage_roles", server="other", where="there", **{"paths:list": "news"}).getStatus(), 200)


for _name in [n for n in dir(Base) if n.startswith("test_")]:
	setattr(Pages, _name, None)


class TwoZopes(Pair):
	"""Through the pages, on both servers, with approval and from a script."""

	def ticked(self, where, *paths):
		"""(page with the list, values ticked in it)"""
		token = re.search(r'name="_authenticator" value="(\w+)"', self.one.page("manage_servers")).group(1)
		page = self.one.open(f"{self.one.url}/manage_roles", [("_authenticator", token), ("server", "two"), ("where", where), *(("paths:list", p) for p in paths)])
		return page, [html.unescape(v) for v in re.findall(r'name="roles:list" value="([^"]*)"[^>]* checked', page)], token

	def preview(self, where, *paths):
		_, values, token = self.ticked(where, *paths)
		page = self.one.open(f"{self.one.url}/manage_prepareRoles", [("_authenticator", token), ("server", "two"), ("where", where), *(("roles:list", v) for v in values)])
		return page, re.search(r'name="job" value="(\w+)"', page).group(1)

	def test_1_here_and_there(self):
		for server in (self.one, self.two):
			server.open(f"{server.base}/news/manage_addFolder", {"id": "made", "title": ""})
			server.open(f"{server.base}/news/made/manage_addDTMLMethod", {"id": "inside", "title": "", "file": "text"})
		for where, server in (("here", self.one), ("there", self.two)):
			page, values, _ = self.ticked(where, "news/made")
			self.assertEqual([json.loads(v) for v in values], [["news/made", "admin", "Owner"], ["news/made/inside", "admin", "Owner"]])
			page, job = self.preview(where, "news/made")
			self.assertIn("local roles removed from 2 objects", page)
			self.assertIn("admin: Owner", page)
			self.assertIn("Done", self.run_job(job))
			self.assertEqual(self.ticked(where, "news/made")[1], [])
			self.assertIn("Local roles removed", server.page("manage_history"))
			self.assertIn("Local roles removed", server.page("manage_overview"))
			page, result = self.undo(server)
			self.assertIn("Give back local roles", page)
			self.assertIn("Done", result)
			self.assertEqual(len(self.ticked(where, "news/made")[1]), 2)
			self.undo(server)                  # an undo can be undone
			self.assertEqual(self.ticked(where, "news/made")[1], [])

	def test_2_new_objects_have_no_owner(self):
		self.one.open(f"{self.one.base}/manage_addFolder", {"id": "clean", "title": ""})
		_, job = self.preview("here", "clean")
		self.run_job(job)
		_, job = self.prepare("push", "clean")
		self.assertIn("Done", self.run_job(job))
		self.assertEqual(self.ticked("there", "clean")[1], [])
		self.assertNotIn("clean", self.status())

	def test_3_approval_and_rights(self):
		self.two.open(f"{self.two.base}/manage_addFolder", {"id": "theirs", "title": ""})
		self.rights(needs_approval="1")
		_, job = self.preview("there", "theirs")
		self.assertIn("approves them there", self.run_job(job))
		there, = re.findall(r"manage_approval\?job=(\w+)", self.two.page("manage_approvals"))
		self.assertIn("1 transfer", self.two.page("manage_overview"))
		self.assertIn("local roles of admin", self.two.page("manage_approval", job=there))
		self.assertEqual(len(self.ticked("there", "theirs")[1]), 1)
		self.assertIn("Approved and done", self.two.form("manage_decide", job=there, decision="approve"))
		self.assertEqual(self.ticked("there", "theirs")[1], [])
		self.rights(may_write="", may_delete="")
		self.two.open(f"{self.two.base}/manage_addFolder", {"id": "others", "title": ""})
		_, values, token = self.ticked("there", "others")
		page = self.one.open(f"{self.one.url}/manage_prepareRoles", [("_authenticator", token), ("server", "two"), ("where", "there"), ("roles:list", values[0])])
		self.assertIn("allow changes", html.unescape(page))
		self.rights()

	def test_4_scripts(self):
		self.two.open(f"{self.two.base}/manage_addFolder", {"id": "scripted", "title": ""})
		body = "z = container.zinsync\nplan = z.plan_roles('scripted', server='Two')\nreturn '%s %s' % (len(plan['changes']), z.run(plan)['state'])"
		self.assertIn("1 done", self.script("takes", body))
		self.assertEqual(self.ticked("there", "scripted")[1], [])


del Pair
