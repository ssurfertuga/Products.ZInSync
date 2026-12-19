"""The ZInSync object in one Zope: pages, forms, permissions, and the entry point for other servers."""

import html
import io
import json
import re
import time
import unittest
from unittest import mock
from urllib.parse import urlencode

from Testing import ZopeTestCase

import sample
from Products.ZInSync import client
from Products.ZInSync import signing
from Products.ZInSync import zinsync
from Products.ZInSync.content import ENCODING_VERSION

for name in ("ZInSync", "PythonScripts", "PageTemplates", "ZSQLMethods", "BTreeFolder2", "ExternalMethod", "MailHost", "OFSP"):
	ZopeTestCase.installProduct(name, quiet=1)

USER = ZopeTestCase.user_name
AUTH = f"{USER}:{ZopeTestCase.user_password}"
HOSTILE = ("<script>alert(1)</script>", '"><img src=x onerror=alert(1)>', "</textarea><b>broken</b>", '" onmouseover="alert(1)')
PAGES = ("manage_overview", "manage_compare", "manage_differences", "manage_servers", "manage_server?server=other", "manage_settings", "manage_handlers", "manage_about")


def setUpModule():
	from Testing.ZopeTestCase import layer
	layer.ZopeLite.setUp()


class Base(ZopeTestCase.FunctionalTestCase):
	def afterSetUp(self):
		self.setRoles(["Manager"])
		sample.fill(self.folder)
		self.folder.manage_addProduct["ZInSync"].manage_addZInSync("zinsync", "Test")
		self.z = self.folder.zinsync
		self.url = "/" + self.z.absolute_url(1)

	def get(self, page, basic=AUTH):
		return self.publish(f"{self.url}/{page}", basic=basic)

	def post(self, page, token=True, basic=AUTH, **fields):
		if token:
			fields["_authenticator"] = self.z._form_token()
		body = urlencode(fields).encode()
		return self.publish(f"{self.url}/{page}", basic=basic, request_method="POST", stdin=io.BytesIO(body),
			env={"CONTENT_TYPE": "application/x-www-form-urlencoded", "CONTENT_LENGTH": str(len(body))})

	def pair(self, **rights):
		self.post("manage_addServer", title="Other", address="https://example.org/zinsync")
		peer = self.z._peers["other"]
		if rights:
			self.post("manage_editServer", server="other", title="Other", address=peer.address, enabled="1", **rights)
		return peer


class Forms(Base):
	def test_add_and_pair(self):
		answer = self.post("manage_addServer", title="Other", address="https://example.org/zinsync")
		body = answer.getBody().decode()
		peer = self.z._peers["other"]
		self.assertIn(signing.to_code(peer.key), body)
		self.assertFalse(peer.may_read)
		for page in PAGES:
			answer = self.get(page)
			self.assertEqual(answer.getStatus(), 200, page)
			text = answer.getBody().decode()
			self.assertNotIn(signing.to_code(peer.key), text)
			self.assertNotIn(signing.to_code(peer.key)[9:30], text)
			self.assertNotIn("<!--", text.split("<main", 1)[1])

	def test_bad_input(self):
		for fields in ({"title": ""}, {"title": "A", "address": "http://example.org/"}, {"title": "A", "pairing_code": "x"},
				{"title": "A", "address": "javascript:alert(1)"}):
			answer = self.post("manage_addServer", **fields)
			self.assertIn("alert-danger", answer.getBody().decode(), fields)
		self.assertEqual(len(self.z._peers), 0)
		self.pair()
		code = signing.to_code(self.z._peers["other"].key)
		self.assertIn("already in use", self.post("manage_addServer", title="B", pairing_code=code).getBody().decode())
		self.assertIn("already a server", self.post("manage_addServer", title="Other").getBody().decode())
		for fields in ({"may_read": "1"}, {"may_read": "1", "user": "nobody-here"}):
			answer = self.post("manage_editServer", server="other", title="Other", address="", **fields)
			self.assertIn("Nothing was saved", answer.getBody().decode())
			self.assertFalse(self.z._peers["other"].may_read)

	def test_settings(self):
		good = {"title": "T", "base_path": "/news/", "timeout": "10", "max_objects": "50"}
		self.assertIn("Saved", self.post("manage_editSettings", **good).getBody().decode())
		self.assertEqual((self.z.base_path, self.z.timeout, self.z.max_objects), ("news", 10, 50))
		for change in ({"base_path": ".."}, {"base_path": "missing"}, {"base_path": "news/page"}, {"timeout": "x"}, {"timeout": "1"}, {"max_objects": "0"}):
			self.assertIn("Nothing was saved", self.post("manage_editSettings", **{**good, **change}).getBody().decode(), change)
		self.assertEqual(self.z.base_path, "news")

	def test_forms_need_post_and_token(self):
		self.pair()
		forms = [n for n in dir(zinsync.ZInSync) if n in (
			"manage_addServer", "manage_editServer", "manage_testServer", "manage_newCode", "manage_enterCode", "manage_deleteServer",
			"manage_newIdentity", "manage_editSettings", "manage_saveHandler", "manage_deleteHandler", "manage_sendHandlers", "manage_getHandlers", "manage_refuseHandler")]
		self.assertEqual(len(forms), 13)
		before = self.z._peers["other"].key
		for form in forms:
			fields = {"server": "other", "title": "Changed", "confirm": "1", "timeout": "20", "max_objects": "20"}
			self.assertEqual(self.post(form, token=False, **fields).getStatus(), 403, form)
			self.assertEqual(self.get(f"{form}?{urlencode({**fields, '_authenticator': self.z._form_token()})}").getStatus(), 404, form)
		self.assertEqual(list(self.z._peers), ["other"])
		peer = self.z._peers["other"]
		self.assertEqual((peer.key, peer.next_key, peer.title, self.z.timeout), (before, None, "Other", 30))

	def test_permissions(self):
		self.pair()
		for page in PAGES:
			self.assertEqual(self.get(page, basic=None).getStatus(), 401, page)
		self.folder.acl_users._doAddUser("reader", "reader-password", ["Reader"], [])
		self.folder.manage_permission("ZInSync: Compare", ["Reader"], 1)
		self.folder.manage_permission("View management screens", ["Reader"], 1)
		self.assertEqual(self.get("manage_compare", basic="reader:reader-password").getStatus(), 200)
		for page in ("manage_servers", "manage_server?server=other", "manage_settings", "manage_handlers", "manage_handler?type=x"):
			self.assertEqual(self.get(page, basic="reader:reader-password").getStatus(), 401, page)
		for form in ("manage_addServer", "manage_newCode", "manage_editSettings"):
			self.assertEqual(self.post(form, basic="reader:reader-password", server="other").getStatus(), 401, form)

	def test_every_method_is_protected(self):
		"""A method without a declaration could be called from the web or from a script."""
		from Products.ZInSync import handler_pages
		from Products.ZInSync import jobs
		from Products.ZInSync import scripting
		from Products.ZInSync import zmi
		for cls in (zinsync.ZInSync, zmi.ManagementPages, jobs.Jobs, scripting.Scripting, handler_pages.HandlerPages):
			for name, value in vars(cls).items():
				if callable(value) and not name.startswith("__") and not name.endswith("__roles__") and name not in ("rpc", "security"):
					self.assertTrue(hasattr(zinsync.ZInSync, name + "__roles__") or name.startswith("_") and name.endswith("_page"), f"{cls.__name__}.{name}")

	def test_only_equals_change_a_server(self):
		self.pair(may_read="1", user=USER)
		peer = self.z._peers["other"]
		self.folder.acl_users._doAddUser("helper", "helper-password", ["Helper"], [])
		for permission in ("ZInSync: Manage peers", "View management screens"):
			self.folder.manage_permission(permission, ["Helper"], 1)
		from AccessControl.SecurityManagement import getSecurityManager, newSecurityManager, setSecurityManager
		previous = getSecurityManager()
		newSecurityManager(None, self.folder.acl_users.getUser("helper").__of__(self.folder.acl_users))
		token = self.z._form_token()
		setSecurityManager(previous)
		before = peer.key
		for form in ("manage_editServer", "manage_newCode", "manage_enterCode"):
			answer = self.post(form, token=False, basic="helper:helper-password", _authenticator=token, server="other", title="Other", address="", enabled="1",
				may_read="1", may_write="1", user=USER, pairing_code=signing.to_code(b"n" * 32))
			self.assertIn(b"only your own account", answer.getBody(), form)
		self.assertEqual((peer.may_write, peer.key, peer.next_key), (False, before, None))

	def test_scripts(self):
		"""Not from the web, and only with the permission."""
		for name in ("compare", "plan", "plan_undo", "run"):
			self.assertIn(self.get(f"{name}?server=other&paths=news&entry=1&plan=x").getStatus(), (403, 404), name)
			self.assertIn(self.post(name, server="other", paths="news", entry="1", plan="x").getStatus(), (403, 404), name)
		self.folder.manage_addProduct["PythonScripts"].manage_addPythonScript("calls")
		self.folder["calls"].ZPythonScript_edit("", "return container.zinsync.compare('nobody')")
		self.folder.manage_permission("View", ["Anonymous"], 1)
		self.assertIn(self.publish("/" + self.folder.absolute_url(1) + "/calls").getStatus(), (401, 403))
		with self.assertRaisesRegex(ValueError, "no server"):
			self.folder["calls"]()

	def test_handler_of_another_product(self):
		from Products.ZInSync import handlers
		class Mine(handlers.TypeHandler):
			classes = ("OFS.Folder.Folder",)
		good, bad = mock.Mock(**{"load.return_value": Mine}), mock.Mock(**{"load.side_effect": ImportError("x")})
		good.name, bad.name = "good", "bad"
		with mock.patch.object(handlers, "_registry", None), mock.patch.object(handlers.metadata, "entry_points", lambda group: [bad, good] if group == "zinsync.types" else []):
			with self.assertLogs("Products.ZInSync", "ERROR"):
				self.assertIsInstance(handlers.registry()["OFS.Folder.Folder"], Mine)

	def test_transfer_needs_its_permission(self):
		self.pair()
		self.folder.acl_users._doAddUser("reader", "reader-password", ["Reader"], [])
		for permission in ("ZInSync: Compare", "View management screens"):
			self.folder.manage_permission(permission, ["Reader"], 1)
		for page in ("manage_history", "manage_historyEntry?entry=1", "manage_transfer?job=x", "manage_approvals", "manage_approval?job=x"):
			self.assertEqual(self.get(page, basic="reader:reader-password").getStatus(), 401, page)
			self.assertEqual(self.get(page).getStatus(), 200, page)
		for form in ("manage_prepare", "manage_runTransfer", "manage_cancelTransfer", "manage_prepareRestore", "manage_decide"):
			self.assertEqual(self.post(form, basic="reader:reader-password", server="other").getStatus(), 401, form)
			self.assertEqual(self.post(form, token=False, server="other").getStatus(), 403, form)
			self.assertEqual(self.get(form).getStatus(), 404, form)
			self.assertIn(b"alert-danger", self.post(form, server="other", job="x", entry="99").getBody(), form)

	def test_rights_depend_on_each_other(self):
		self.pair(may_read="1", user=USER)
		peer = self.z._peers["other"]
		for fields in ({"may_write": "1"}, {"may_copy": "1"}, {"may_read": "1", "may_delete": "1"}, {"may_read": "1", "may_write": "1", "write_paths": "../x"}):
			answer = self.post("manage_editServer", server="other", title="Other", address="", enabled="1", user=USER, **fields)
			self.assertIn(b"Nothing was saved", answer.getBody(), fields)
		self.assertFalse(peer.may_write or peer.may_copy or peer.may_delete)
		self.post("manage_editServer", server="other", title="Other", address="", enabled="1", user=USER, may_read="1", may_write="1", write_paths="news/ordered\n\n /news/tree/ ")
		self.assertEqual((peer.may_write, peer.may_delete, peer.write_paths), (True, False, ("news/ordered", "news/tree")))

	def test_types_and_connections(self):
		self.pair()
		peer = self.z._peers["other"]
		self.assertIsNone(peer.write_types)
		rights = {"server": "other", "title": "Other", "address": "", "enabled": "1", "user": USER, "may_read": "1", "may_write": "1"}
		for extra in ({"limit_types": "1"}, {"limit_types": "1", "types:list": "os.system"}):
			self.assertIn(b"Nothing was saved", self.post("manage_editServer", **rights, **extra).getBody())
		self.post("manage_editServer", **rights, **{"limit_types": "1", "types:list": "OFS.Folder.Folder"})
		self.assertEqual(peer.write_types, ("OFS.Folder.Folder",))
		page = self.get("manage_server?server=other").getBody().decode()
		self.assertIn('value="OFS.Folder.Folder" checked', page)
		self.assertNotIn('value="OFS.Image.File" checked', page)
		self.post("manage_editServer", **rights)
		self.assertIsNone(peer.write_types)
		settings = {"title": "", "timeout": "30", "max_objects": "100"}
		self.assertFalse(self.z.connections)
		self.post("manage_editSettings", **settings, connections="1")
		self.assertTrue(self.z.connections)
		self.post("manage_editSettings", **settings)
		self.assertFalse(self.z.connections)

	def test_object_of_the_first_alpha(self):
		for name in ("_jobs", "_history", "_schema_version"):
			delattr(self.z.aq_base, name)
		self.assertEqual(self.get("manage_history").getStatus(), 200)

	def test_not_published(self):
		self.pair()
		for name in ("_peers", "peer?peer_id=other", "base", "server_id", "compare_with", "ask", "acting_user", "find_user?name=x", "differences_with",
				"test_peer", "_show_code", "_server_page", "_form_token", "_fill_compare", "base_path", "peer_by_key?key_id=x", "manage_afterClone"):
			self.assertIn(self.get(name).getStatus(), (401, 403, 404), name)

	def test_account_with_more_rights_is_refused(self):
		self.pair()
		self.folder.acl_users._doAddUser("helper", "helper-password", ["Helper"], [])
		self.folder.manage_permission("ZInSync: Manage peers", ["Helper", "Manager"], 1)
		self.folder.manage_permission("View management screens", ["Helper", "Manager"], 1)
		from AccessControl.SecurityManagement import newSecurityManager
		folder = self.folder.acl_users
		newSecurityManager(None, folder.getUser("helper").__of__(folder))
		with self.assertRaises(ValueError):
			self.z._acting_account(USER)
		self.assertEqual(self.z._acting_account("helper")[1], "helper")

	def test_hostile_values(self):
		for value in HOSTILE:
			self.folder.zinsync.title = value
			self.z._peers.clear()
			page = self.post("manage_addServer", title=value, address=value)
			self.check(page)
			self.check(self.post("manage_addServer", title=value))
			server = list(self.z._peers)[0]
			self.z._peers[server].user_id = value
			for target in ("manage_servers", "manage_settings", "manage_compare", f"manage_server?{urlencode({'server': server})}",
					f"manage_compare?{urlencode({'path': value, 'server': value})}", f"manage_differences?{urlencode({'path': value, 'server': server})}",
					f"manage_servers?{urlencode({'page_error': value, 'code': value, 'form': value})}",
					f"manage_server?{urlencode({'server': server, 'tested': value, 'page_message': value})}"):
				self.check(self.get(target))
			entry = {"path": value.replace("/", ""), "type": value, "class": value, "fingerprint": value, "exact": True, "folder": True, "roles": value}
			bad = {"items": {value: {"digest": "1", "value": value}, "source": {"digest": "2", "text": value}}, "type": value, "roles": {value: value}}
			self.z._peers[server].address = "https://example.org"
			replies = {"compare": {"entries": [entry], "next": None}, "source": bad}
			with mock.patch.object(client, "call", lambda a, k, s, operation, *rest: replies[operation]):
				self.check(self.get(f"manage_compare?{urlencode({'server': server, 'show': 'all', 'deep': '1'})}"))
				self.check(self.get(f"manage_differences?{urlencode({'server': server, 'path': 'news/page'})}"))
			with mock.patch.object(client, "call", mock.Mock(side_effect=client.PeerError(value))):
				self.check(self.get(f"manage_compare?{urlencode({'server': server})}"))

	def check(self, answer):
		self.assertEqual(answer.getStatus(), 200)
		text = answer.getBody().decode().split("<main", 1)[1]
		for value in HOSTILE:
			self.assertNotIn(value, text)

	def test_templates_quote_everything(self):
		"""Zope leaves a text with an apostrophe but no other special character as it is: safe between double quotes only."""
		import glob
		import os
		for path in glob.glob(os.path.join(os.path.dirname(zinsync.__file__), "www", "*.dtml")):
			with open(path) as stream:
				text = stream.read()
			self.assertNotRegex(text, r"='[^']*<dtml-var", path)
			self.assertNotRegex(text, r"=<dtml-var", path)
			self.assertNotIn("&dtml", text)
			self.assertNotIn("<!--", text)
			for tag in re.findall(r"<dtml-var ([^>]*)>", text):
				self.assertTrue(tag.endswith("html_quote") or tag.startswith(("manage_", '"manage_')), f"{path}: {tag}")

	def test_links_can_not_make_up_messages(self):
		self.pair()
		for page in ("manage_servers", "manage_server", "manage_settings", "manage_compare", "manage_differences"):
			query = urlencode({"server": "other", "page_message": "INVENTED", "page_error": "INVENTED", "code": "INVENTED", "zinsync_page": "INVENTED"})
			with mock.patch.object(client, "call", side_effect=client.PeerError("no")):
				answer = self.get(f"{page}?{query}")
			self.assertEqual(answer.getStatus(), 200, page)
			self.assertNotIn(b"INVENTED", answer.getBody().split(b"<main", 1)[1], page)

	def test_names_of_the_site_do_not_matter(self):
		for name in ("peers", "rows", "code", "choices", "path", "form_token", "here_url", "counts", "zinsync_rows"):
			self.folder.manage_addDTMLMethod(name, "", "SITE-OBJECT")
		self.pair()
		for page in PAGES:
			answer = self.get(page)
			self.assertEqual(answer.getStatus(), 200, page)
			self.assertNotIn(b"SITE-OBJECT", answer.getBody())

	def test_copy_has_no_keys(self):
		self.pair()
		identity = self.z.server_id()
		self.folder.manage_pasteObjects(self.folder.manage_copyObjects(["zinsync"]))
		copy = self.folder.copy_of_zinsync
		self.assertEqual(len(copy._peers), 0)
		self.assertNotEqual(copy.server_id(), identity)
		self.assertEqual(len(self.z._peers), 1)

	def test_unusable_answers(self):
		peer = self.pair()
		good = {"path": "news", "type": "Folder", "class": "x", "fingerprint": "1"}
		for answer in ({}, {"entries": "x"}, {"entries": [1]}, {"entries": [{"path": "../x"}]}, {"entries": [good], "next": 5}):
			with mock.patch.object(client, "call", return_value=answer):
				with self.assertRaises(client.PeerError, msg=answer):
					self.z.compare_with(peer)
		endless = mock.patch.object(client, "call", return_value={"entries": [good], "next": "news"})
		with endless, self.assertRaises(client.PeerError):
			self.z.compare_with(peer)
		self.assertIsNone(zinsync.clean_entry({"path": "elsewhere"}, ("news",)))


class Handlers(Base):
	"""The Handlers tab of one server."""

	THING, STRICT = "Products.Other.thing.Thing", "Products.Other.thing.Strict"

	def afterSetUp(self):
		super().afterSetUp()
		import otherproduct
		otherproduct.install()
		self.folder.manage_addFolder("other")
		otherproduct.fill(self.folder.other)

	def text(self, answer):
		self.assertEqual(answer.getStatus(), 200)
		return html.unescape(answer.getBody().decode())

	def test_make_change_remove(self):
		page = self.text(self.get("manage_handlers"))
		for words in ("Other Thing", "Comes with ZInSync", "Make a handler", "other/item"):
			self.assertIn(words, page)
		self.assertIn("not the name of a type", self.text(self.get("manage_handler?type=")))
		self.assertIn("already", self.text(self.get("manage_handler?type=OFS.Folder.Folder")))
		self.assertIn("is not installed", self.text(self.post("manage_saveHandler", type="Products.Missing.Thing")))
		self.assertIn("saved", self.text(self.post("manage_saveHandler", type=self.THING, value_color="new", value__token="nonsense")))
		saved = self.z._own_handlers[self.THING]
		self.assertEqual((saved["values"]["color"], saved["values"]["_token"], saved["texts"]), ("new", "never", []))
		self.text(self.post("manage_saveHandler", type=self.THING, value_color="always", text_template="1"))
		saved = self.z._own_handlers[self.THING]
		self.assertEqual((saved["values"]["color"], saved["texts"], saved["user"]), ("always", ["template"], USER))
		self.assertIn("Tick the box", self.text(self.post("manage_deleteHandler", type=self.THING)))
		self.assertIn("removed", self.text(self.post("manage_deleteHandler", type=self.THING, confirm="1")))
		self.assertEqual(len(self.z._own_handlers), 0)

	def test_missing_values_need_a_tick(self):
		self.assertIn("start without: <strong>_key", self.text(self.post("manage_saveHandler", type=self.STRICT)))
		self.assertEqual(len(self.z._own_handlers), 0)
		self.assertIn("saved", self.text(self.post("manage_saveHandler", type=self.STRICT, accept_missing="1")))

	def test_a_failing_trial_is_not_saved(self):
		with mock.patch("Products.Other.thing.Thing.__init__", lambda self, id: setattr(self, "_notes", 1) or setattr(self, "id", id)), \
				mock.patch("Products.ZInSync.transfer.set_state", lambda *args, **kw: None):
			self.assertIn("not equal", self.text(self.post("manage_saveHandler", type=self.THING)))
		self.assertEqual(len(self.z._own_handlers), 0)

	def test_the_handler_of_the_product_wins(self):
		from Products.ZInSync import handlers
		self.post("manage_saveHandler", type=self.THING)
		with mock.patch.dict(handlers.registry(), {self.THING: handlers.TypeHandler()}):
			self.assertIn("no longer used", self.text(self.get("manage_handlers")))
			with handlers.working_for(self.z):
				self.assertNotIsInstance(handlers.find(self.folder.other.item), type(self.z.own_handlers()[self.THING]))

	def test_hostile_names(self):
		for value in HOSTILE:
			for page in (self.get("manage_handler?" + urlencode({"type": value})), self.get("manage_handler?" + urlencode({"offer": value})), self.post("manage_saveHandler", type=value), self.post("manage_deleteHandler", type=value)):
				self.assertNotIn(value, page.getBody().decode())
		setattr(self.folder.other.item.aq_base, "color", HOSTILE[0])
		self.assertNotIn(HOSTILE[0], self.get(f"manage_handler?type={self.THING}").getBody().decode())

	def test_a_copied_object_keeps_its_handlers(self):
		self.post("manage_saveHandler", type=self.THING)
		self.assertIn(self.THING, self.z.own_handlers())


class Rpc(Base):
	"""Requests as another server would send them, and others."""

	def ask(self, operation, data, key=None, now=None, sender="other-server", change=None, body=None, path="rpc"):
		key = key or self.z._peers["other"].key
		body = json.dumps(data).encode() if body is None else body
		headers = signing.sign_request(key, sender, operation, body, now or time.time())
		headers.update(change or {})
		env = {"HTTP_" + name.upper().replace("-", "_"): value for name, value in headers.items()}
		env.update({"CONTENT_TYPE": "application/json", "CONTENT_LENGTH": str(len(body))})
		answer = self.publish(f"{self.url}/{path}", request_method="POST", stdin=io.BytesIO(body), env=env)
		answer.genuine = signing.answer_is_genuine(key, headers["X-ZInSync-Nonce"], answer.getStatus(), answer.getBody(), answer.getHeader("X-ZInSync-Signature"))
		return answer

	def compare(self, **kw):
		return self.ask("compare", {"path": "", "recursive": True, "after": None, "fingerprint": ENCODING_VERSION}, **kw)

	def test_reading_needs_permission(self):
		self.pair()
		self.assertEqual(self.ask("hello", {}).getStatus(), 200)
		for operation in ("compare", "source"):
			answer = self.ask(operation, {"path": ""})
			self.assertEqual(answer.getStatus(), 403)
			self.assertTrue(answer.genuine)
			self.assertNotIn(b"news", answer.getBody())
		self.pair_again(may_read="1", user=USER)
		answer = self.compare()
		self.assertTrue(answer.genuine)
		self.assertIn("news/page", [e["path"] for e in json.loads(answer.getBody())["entries"]])

	def pair_again(self, **rights):
		self.post("manage_editServer", server="other", title="Other", address="", enabled="1", **rights)

	def test_unsigned_gets_one_answer(self):
		self.pair(may_read="1", user=USER)
		key = self.z._peers["other"].key
		answers = [
			self.publish(f"{self.url}/rpc", request_method="POST", stdin=io.BytesIO(b"{}"), env={"CONTENT_TYPE": "application/json", "CONTENT_LENGTH": "2"}),
			self.publish(f"{self.url}/rpc", basic=AUTH, request_method="POST", stdin=io.BytesIO(b"{}"), env={"CONTENT_TYPE": "application/json", "CONTENT_LENGTH": "2"}),
			self.compare(key=signing.new_key()),
			self.compare(change={"X-ZInSync-Signature": "0" * 64}),
			self.compare(change={"X-ZInSync-Signature": "é"}),
			self.compare(change={"X-ZInSync-Operation": "source"}),
			self.compare(change={"X-ZInSync-Time": "1"}),
			self.compare(key=signing.new_key(), change={"X-ZInSync-Key": signing.key_id(key)}),
			self.ask("compare", {}, body=b"x" * ((8 << 20) + 1)),
			self.ask("compare", {}, body=b""),
		]
		self.z._peers["other"].enabled = False
		answers.append(self.compare())
		for number, answer in enumerate(answers):
			self.assertEqual((answer.getStatus(), answer.getBody()), (403, b"refused\n"), number)
			self.assertIsNone(answer.getHeader("X-ZInSync-Signature"))
		self.assertIn(self.get("rpc", basic=None).getStatus(), (403, 404, 405))

	def test_signed_but_wrong(self):
		self.pair(may_read="1", user=USER)
		cases = {
			"clocks": self.compare(now=time.time() - 1000),
			"same identity": self.compare(sender=self.z.server_id()),
			"doesn't know this operation": self.ask("manage_deleteServer", {}),
			"compare differently": self.ask("compare", {"path": "", "fingerprint": 99}),
			"not valid": self.ask("compare", {}, body=b"[1]"),
			"not valid:": self.ask("compare", {}, body=b"{"),
			"not-found": self.ask("source", {"path": "missing"}),
			"not a path": self.ask("source", {"path": "news/../.."}),
			"not a path ": self.ask("source", {"path": ["news"]}),
		}
		for text, answer in cases.items():
			self.assertTrue(answer.genuine, text)
			self.assertIn(answer.getStatus(), (400, 404), text)
			self.assertIn(text.strip(), json.loads(answer.getBody())["error"])

	def test_sees_only_what_its_user_may(self):
		self.pair(may_read="1", user=USER)
		self.folder.news.ordered.manage_permission("View management screens", [], 0)
		entries = {e["path"]: e for e in json.loads(self.compare().getBody())["entries"]}
		self.assertEqual(entries["news/ordered"], {"path": "news/ordered", "denied": True})
		self.assertNotIn("news/ordered/a", entries)
		self.assertEqual(json.loads(self.ask("source", {"path": "news/ordered"}).getBody()), {"denied": True})
		self.assertIn("excluded", entries["news/acl_users"])
		self.assertNotIn("fingerprint", entries["news/mail"])
		self.assertNotIn("sample-value", self.ask("source", {"path": "news"}).getBody().decode())
		self.folder.acl_users._doDelUsers([USER])
		self.folder.acl_users._doAddUser("again", "again-password", ["Manager"], [])
		self.assertIn("account", json.loads(self.compare().getBody())["error"])

	def test_operations_need_their_right(self):
		operations = {"export": "copy", "fetch": "copy", "plan": "write", "part": "write", "apply": "write"}
		self.pair(may_read="1", user=USER)
		for operation in operations:
			self.assertEqual(self.ask(operation, {"id": "x"}).getStatus(), 403, operation)
		peer = self.z._peers["other"]
		peer.may_copy = peer.may_write = True
		for operation in (*operations, "state"):
			answer = self.ask(operation, {"id": "x"})
			self.assertEqual((answer.getStatus(), answer.genuine), (409, True), operation)

	def test_a_transfer_belongs_to_one_server(self):
		self.pair(may_read="1", may_write="1", may_copy="1", user=USER)
		self.post("manage_addServer", title="Second", address="")
		self.post("manage_editServer", server="second", title="Second", address="", enabled="1", may_read="1", may_write="1", may_copy="1", user=USER)
		plan = json.loads(self.ask("plan", {"actions": [], "last": True}).getBody())["id"]
		other = self.z._peers["second"].key
		for operation in ("part", "apply", "state"):
			self.assertEqual(self.ask(operation, {"id": plan, "n": 0, "data": ""}, key=other).getStatus(), 409, operation)
		self.ask("cancel", {"id": plan}, key=other)
		self.assertEqual(self.ask("state", {"id": plan}).getStatus(), 200)
		self.ask("cancel", {"id": plan})
		self.assertEqual(self.ask("state", {"id": plan}).getStatus(), 409)

	def test_the_same_request_twice(self):
		peer = self.pair(may_read="1", user=USER)
		headers = signing.sign_request(peer.key, "other-server", "compare", body := json.dumps({"path": "", "fingerprint": ENCODING_VERSION}).encode(), time.time())
		env = {"HTTP_" + k.upper().replace("-", "_"): v for k, v in headers.items()} | {"CONTENT_TYPE": "application/json", "CONTENT_LENGTH": str(len(body))}
		answers = [self.publish(f"{self.url}/rpc", request_method="POST", stdin=io.BytesIO(body), env=dict(env)).getStatus() for _ in range(2)]
		self.assertEqual(answers, [200, 409])

	def test_unfinished_transfers_are_limited(self):
		from Products.ZInSync import jobs
		self.pair(may_read="1", may_write="1", user=USER)
		with mock.patch.object(jobs, "OPEN_JOBS", 3):
			answers = [self.ask("plan", {"actions": [], "last": True}) for _ in range(4)]
		self.assertEqual([a.getStatus() for a in answers], [200, 200, 200, 409])
		self.z.max_transfer_mb = 1
		ids = [json.loads(a.getBody())["id"] for a in answers[:3]]
		with mock.patch.object(jobs, "OPEN_DATA", 1):
			answers = [self.ask("part", {"id": i, "n": 0, "data": "AAAA" * 200000}).getStatus() for i in ids]
		self.assertEqual(answers, [200, 409, 409])

	def test_bad_parts(self):
		self.pair(may_read="1", may_write="1", user=USER)
		self.z.max_transfer_mb = 1
		plan = json.loads(self.ask("plan", {"actions": [], "last": True}).getBody())["id"]
		data = "AAAA" * 200000
		for fields in ({"n": 1, "data": ""}, {"n": "0", "data": ""}, {"n": True, "data": ""}, {"n": -1, "data": ""}, {"n": 0, "data": "%"}, {"n": 0, "data": 5}, {"n": 0, "data": data * 2}):
			self.assertEqual(self.ask("part", {"id": plan, **fields}).getStatus(), 409, str(fields)[:60])
		self.assertEqual(self.ask("part", {"id": plan, "n": 0, "data": data}).getStatus(), 200)
		self.assertEqual(json.loads(self.ask("part", {"id": plan, "n": 0, "data": data}).getBody())["received"], 600000)
		self.assertEqual(self.ask("part", {"id": plan, "n": 1, "data": data}).getStatus(), 409)
		answer = json.loads(self.ask("apply", {"id": plan, "size": 600000, "sha256": "0" * 64}).getBody())
		self.assertEqual(answer["state"], "failed")
		self.assertIn("damaged", answer["message"])
		self.assertEqual(self.ask("part", {"id": plan, "n": 1, "data": ""}).getStatus(), 409)

	def test_export_stays_inside_its_rights(self):
		self.pair(may_read="1", may_copy="1", user=USER)
		from Products.ZInSync import transfer
		mark = transfer.mark_of(self.folder.news.page)
		good = self.ask("export", {"items": [["news/page", mark, "add"]], "last": True})
		self.assertEqual(good.getStatus(), 200)
		for path in ("news/acl_users", "news/mail", "zinsync", "news/../..", "news/missing", "news/acl_users/x"):
			self.assertIn(self.ask("export", {"items": [[path, mark, "add"]], "last": True}).getStatus(), (400, 409), path)
		self.assertEqual(self.ask("export", {"items": [["news/page", "0", "add"]], "last": True}).getStatus(), 409)
		self.folder.news.page.manage_permission("View management screens", [], 0)
		self.assertEqual(self.ask("export", {"items": [["news/page", mark, "add"]], "last": True}).getStatus(), 409)

	def test_offers(self):
		import otherproduct
		otherproduct.install()
		good = {"class": "Products.Other.thing.Thing", "type": "<b>x", "folder": False, "values": {"title": "always"}, "texts": [], "inner": []}
		self.pair()
		self.assertEqual(self.ask("offer", {"handlers": [good]}).getStatus(), 403)
		self.pair_again(may_read="1", user=USER)
		for bad in (None, "x", [1], [{}], [{**good, "inner": ["os.system"]}], [{**good, "values": {"_owner": "always"}}], [good] * 300):
			self.assertIn(self.ask("offer", {"handlers": bad}).getStatus(), (400, 409), str(bad)[:60])
		self.assertEqual(len(self.z._offers), 0)
		self.assertEqual(json.loads(self.ask("offer", {"handlers": [good, good]}).getBody()), {"new": 2, "same": 0})
		self.assertEqual((len(self.z._offers), len(self.z._own_handlers)), (1, 0))          # only waits
		page = self.get("manage_handlers").getBody().decode()
		self.assertIn("&lt;b&gt;x", page)
		self.assertNotIn("<b>x", page)
		self.assertEqual(json.loads(self.ask("handlers", {}).getBody()), {"handlers": []})
		self.assertIn(b"Refused", self.post("manage_refuseHandler", offer=list(self.z._offers)[0]).getBody())
		self.assertEqual(len(self.z._offers), 0)

	def test_new_code(self):
		peer = self.pair(may_read="1", user=USER)
		first = peer.key
		text = html.unescape(self.post("manage_newCode", server="other").getBody().decode())
		second = signing.from_code(re.search(r"zinsync1-[\w-]+", text).group())
		self.assertNotEqual(first, second)
		self.assertEqual(self.compare(key=first).getStatus(), 200)
		self.assertEqual(peer.key, first)
		self.assertEqual(self.compare(key=second).getStatus(), 200)
		self.assertEqual((peer.key, peer.next_key), (second, None))
		self.assertEqual(self.compare(key=first).getStatus(), 403)
		third = signing.new_key()
		self.post("manage_enterCode", server="other", pairing_code=signing.to_code(third))
		self.assertEqual(peer.key, third)
		self.assertEqual(self.compare(key=second).getStatus(), 200)
		peer.old_key_until = time.time() - 1
		self.assertEqual(self.compare(key=second).getStatus(), 403)

	def test_internal_error_says_little(self):
		self.pair(may_read="1", user=USER)
		with mock.patch("Products.ZInSync.compare.listing", side_effect=RuntimeError("inner detail")), self.assertLogs("Products.ZInSync"):
			answer = self.compare()
		self.assertEqual(answer.getStatus(), 500)
		self.assertTrue(answer.genuine)
		self.assertNotIn(b"inner detail", answer.getBody())


if __name__ == "__main__":
	unittest.main()
