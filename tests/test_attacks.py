"""What a hostile paired server, or someone with few rights here, could try. Each test says what must not work."""

import collections
import datetime
import decimal
import io
import json
import logging
import os
import pickle
import re
import socket
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import traceback
import unittest
import uuid
from http.server import BaseHTTPRequestHandler
from http.server import HTTPServer
from random import Random
from urllib.parse import urlencode
from unittest import mock

import transaction
from DateTime import DateTime
from OFS.userfolder import UserFolder
from persistent import Persistent
from Testing import ZopeTestCase

import otherproduct
import test_catalogs
import test_handlers
import test_servers
import test_transfer
import test_zmi
from Products.ZInSync import client
from Products.ZInSync import compare
from Products.ZInSync import handlers
from Products.ZInSync import jobs
from Products.ZInSync import package
from Products.ZInSync import rpc
from Products.ZInSync import signing
from Products.ZInSync import source
from Products.ZInSync import transfer
from Products.ZInSync import whole
from Products.ZInSync.content import ENCODING_VERSION
from Products.ZInSync.wire import CannotCopy
from test_handlers import LIMIT


INHERITED = (          # what Zope itself answers for every object
	"COPY", "HEAD", "OPTIONS", "absolute_url", "absolute_url_path", "getId", "getParentNode", "manage_form_title", "virtual_url_path", "zope_copyright",
)


def setUpModule():
	from Testing.ZopeTestCase import layer
	layer.ZopeLite.setUp()


def without_inherited(cls, base):
	"""The tests of the base class run in their own module."""
	for name in {n for n in dir(base) if n.startswith("test_")} - set(vars(cls)):
		setattr(cls, name, None)


def written(*records):
	"""A package of (record, data) made by hand."""
	stream = tempfile.TemporaryFile()
	writer = package.Writer(stream, LIMIT)
	for record, data in records:
		writer.add({k: v for k, v in record.items() if k != "data"}, len(data), [data])
	writer.close()
	return stream


class WhatTheApproverSees(test_transfer.Copying):
	def sent(self, path="news/page", text="evil"):
		self.copy()
		self.one.news.page.manage_edit(text, "A page")
		actions, _ = self.plan()
		return actions, [(record, data.read()) for record, data in package.read(self.pack(actions))]

	def test_two_records_for_one_object(self):
		"""One shown, the other one used."""
		actions, (evil,) = self.sent()
		innocent = json.loads(json.dumps(evil[0]))
		innocent["state"]["raw"] = "innocent"
		stream = written(evil, (innocent, b""))
		with self.assertRaises((CannotCopy, transfer.TransferError)):
			transfer.incoming(self.two, actions, stream)
		with self.assertRaises(transfer.TransferError):
			transfer.apply(self.two, actions, stream, tempfile.TemporaryFile(), LIMIT)

	def test_a_record_can_not_hide_lost_roles(self):
		_, (record,) = self.sent()
		self.two.news.page.aq_base.__ac_local_roles__ = {"ann": ["Manager"]}
		actions, _ = transfer.check(self.two, [transfer.clean_action({"path": "news/page", "action": "roles", "remove": {"ann": ["Manager"]}})], transfer.Rules())
		row, = transfer.incoming(self.two, actions, written(record))
		self.assertEqual([(i["label"], i["value"]) for i in row["items"]], [("local roles of ann", "Manager")])

	def test_a_record_can_not_describe_a_deletion(self):
		_, (record,) = self.sent()
		actions, _ = transfer.check(self.two, [{"path": "news/page", "action": "delete", "conflict": False, "class": "OFS.DTMLMethod.DTMLMethod"}], transfer.Rules())
		row, = transfer.incoming(self.two, actions, written(record))
		self.assertEqual(row["items"], [])

	def test_a_damaged_record_does_not_break_the_page(self):
		test_catalogs.fill(self.one)
		transaction.savepoint(optimistic=True)
		actions, _ = self.plan(("catalog",))
		records = [(record, data.read()) for record, data in package.read(self.pack(actions))]
		for extra in ({"d": [["indexes", 5]]}, {"d": [["indexes", {"d": [["a", "b"]]}]]}, {"l": [1]}, None):
			records[0][0]["extra"] = extra
			self.assertTrue(transfer.incoming(self.two, actions, written(*records)))

	def test_invisible_characters_are_shown(self):
		"""Characters that turn the writing direction make code look like something else."""
		for text in ("a = 1 \u202e# x", "b\u2066c", "d\u200be"):
			actions, records = self.sent(text=text)
			shown = str(transfer.incoming(self.two, actions, written(*records)))
			self.assertNotRegex(shown, "[\u202a-\u202e\u2066-\u2069\u200b]")
			self.assertIn("U+", shown)

	def test_changed_property_types_are_shown(self):
		self.copy()
		self.one.news.manage_addProperty("pick", "a", "string")
		self.copy()
		self.one.news.aq_base._properties = tuple({**p, "type": "lines"} if p["id"] == "pick" else p for p in self.one.news._properties)
		actions, _ = self.plan()
		row, = [r for r in transfer.incoming(self.two, actions, self.pack(actions)) if r["action"]["path"] == "news"]
		self.assertIn("lines", str(row["items"]))


class Escalation(test_transfer.Copying):
	def test_filters_of_a_catalog_are_code(self):
		"""Zope evaluates them without protection: only a Manager may bring them, and the approver sees them."""
		test_catalogs.fill(self.one)
		transaction.savepoint(optimistic=True)
		actions, _ = self.plan(("catalog",))
		self.assertIn("o.title == 'News'", str(transfer.incoming(self.two, actions, self.pack(actions))))
		self.folder.__ac_roles__ = ("Editor",)
		self.limited()
		for permission in ("Add ZCatalogs", "Add Vocabularies", "Manage ZCatalogIndex Entries", "Manage Vocabulary", "Delete objects"):
			self.folder.manage_permission(permission, ["Editor", "Manager"], 1)
		actions, skipped = self.plan(("catalog",))
		if actions:
			with self.assertRaisesRegex(transfer.TransferError, "Manager"):
				transfer.apply(self.two, actions, self.pack(actions), tempfile.TemporaryFile(), LIMIT)
		self.assertNotIn("catalog", self.two.objectIds())

	def test_adding_a_catalog_needs_the_right_to_make_indexes(self):
		self.one.manage_addProduct["ZCatalog"].manage_addZCatalog("small", "")
		self.one.small.manage_addIndex("title", "FieldIndex")
		transaction.savepoint(optimistic=True)
		self.folder.__ac_roles__ = ("Editor",)
		self.limited()
		self.folder.manage_permission("Add ZCatalogs", ["Editor", "Manager"], 1)
		self.folder.manage_permission("Manage ZCatalogIndex Entries", ["Manager"], 0)
		actions, skipped = self.plan(("small",))
		self.assertEqual(actions, [])

	def test_undo_does_not_give_roles_back_to_anyone(self):
		"""Someone loses a role after a transfer, and undoes that transfer to get it again."""
		self.two.manage_addFolder("area")
		self.two.area.aq_base.__ac_local_roles__ = {ZopeTestCase.user_name: ["Manager"], "x": ["Owner"]}
		actions, _ = transfer.check(self.two, [{"path": "area", "action": "delete", "conflict": False}], transfer.Rules())
		backup = tempfile.TemporaryFile()
		index = transfer.apply(self.two, actions, written(), backup, LIMIT)
		self.folder.__ac_roles__ = ("Editor",)
		self.limited()
		for permission in ("Add Folders", "Delete objects"):
			self.folder.manage_permission(permission, ["Editor", "Manager"], 1)
		for may, works in ((False, False), (True, True)):
			self.folder.manage_permission("Change permissions", ["Editor", "Manager"] if may else ["Manager"], 0)
			back, skipped = transfer.check(self.two, transfer.build_restore(self.two, actions, index), transfer.Rules())
			self.assertEqual((len(back), skipped), (1, []))
			try:
				transfer.apply(self.two, back, backup, tempfile.TemporaryFile(), LIMIT, restoring=True)
				self.assertTrue(works, "the role came back")
			except transfer.TransferError as exc:
				self.assertFalse(works, exc)

	def test_protection_only_the_destination_has_stays(self):
		self.copy()
		for name, value in (("manage_secret__roles__", ("Manager",)), ("__roles_of_mine__", ("Manager",))):
			setattr(self.two.news.aq_base, name, value)
			self.one.news.title += "x"
			transaction.savepoint(optimistic=True)
			try:
				self.copy()
			except transfer.TransferError:
				pass
			self.assertEqual(getattr(self.two.news.aq_base, name, None), value)
			delattr(self.two.news.aq_base, name)

	def test_huge_order(self):
		started = time.monotonic()
		for n in range(300):
			self.two.manage_addProduct["OFSP"].manage_addFolder(f"f{n}")
		transfer._set_order(self.two, [f"x{n}" for n in range(300000)])
		self.assertLess(time.monotonic() - started, 3)


class HiddenParts(test_handlers.Others):
	def test_users_hidden_in_a_complete_copy(self):
		"""A user folder that the folder doesn't list, but Zope asks for logins."""
		for name in ("__allow_groups__", "acl_users", "hidden"):
			users = UserFolder()
			users._doAddUser("intruder", "intruder", ["Manager"], [])
			self.one.manage_addFolder("trap")
			setattr(self.one.trap.aq_base, name, users)
			transaction.savepoint(optimistic=True)
			with mock.patch.object(transfer, "subtree", lambda *a, **k: iter(())):
				actions, stream = [{"path": "trap", "action": "add", "class": "OFS.Folder.Folder", "whole": True, "conflict": False, "source": transfer.mark_of(self.one.trap)}], tempfile.TemporaryFile()
				transfer.pack(self.one, [("trap", actions[0]["source"], "whole")], stream, LIMIT)
			with self.assertRaises(transfer.TransferError, msg=name):
				transfer.apply(self.two, actions, stream, tempfile.TemporaryFile(), LIMIT, rules=transfer.Rules(whole=True))
			self.assertNotIn("trap", self.two.objectIds())
			self.one.manage_delObjects(["trap"])

	def test_protection_inside_inner_objects(self):
		from Products.ZInSync import wire
		name = "Products.Other.thing.Note"
		for bad in ("write__roles__", "__ac_local_roles__", "__ac_roles__", "_proxy_roles", "_View_Permission", "acl_users", "__allow_groups__"):
			with self.assertRaises(CannotCopy, msg=bad):
				wire.decode({"o": [0, name, {"d": [["text", "x"], [bad, None]]}]}, (name,))


class FewRights(test_transfer.Copying):
	def test_a_property_is_not_a_permission(self):
		"""Defined as a property, a permission could be changed by anyone who may change properties."""
		self.copy()
		for name in ("_View_Permission", "_proxy_roles", "_owner", "_anything"):
			self.one.news.aq_base._properties = (*self.one.news._properties, {"id": name, "type": "lines", "mode": "wd"})
			transaction.savepoint(optimistic=True)
			actions, _ = self.plan(("news",))
			actions = [a for a in actions if a["path"] == "news"]
			if actions:
				with self.assertRaises(transfer.TransferError, msg=name):
					transfer.apply(self.two, actions, self.pack(actions), tempfile.TemporaryFile(), LIMIT)
			self.assertNotIn(name, self.two.news.propertyIds())
			self.one.news.aq_base._properties = self.one.news._properties[:-1]

	def test_a_base_folder_that_is_gone(self):
		"""It must not look like a folder without objects: "Make it equal" would delete everything."""
		z = zinsync_of(self.folder)
		z.base_path = "gone"
		with self.assertRaisesRegex(ValueError, "gone"):
			z.base()
		peer = mock.Mock(id="other", address="https://example.org")
		with self.assertRaisesRegex(ValueError, "gone"):
			z.compare_with(peer)

	def test_odd_local_roles(self):
		self.copy()
		self.two.news.aq_base.__ac_local_roles__ = {"ann": [], "bob": ["Editor"]}
		rows, complete = transfer.roles_below(self.two, ["news"], 10)
		self.assertEqual([r["roles"] for r in rows if r["path"] == "news"], [{"bob": ["Editor"]}])
		self.assertEqual(len(transfer.clean_roles({f"u{n}": ["Owner"] for n in range(1500)})), 1500)


def zinsync_of(folder):
	from Products.ZInSync.zinsync import manage_addZInSync
	if "zinsync" not in folder.objectIds():
		manage_addZInSync(folder, "zinsync")
	return folder.zinsync


class Pickles(test_handlers.Others):
	"""Records of a complete copy made by hand. Each tries to do more than describe one object."""

	def record(self, state):
		Thing = otherproduct.Thing
		return test_handlers.Others.__dict__["stored"](self, (Thing, state))

	def refused(self, state):
		with self.assertRaises(CannotCopy):
			whole.load(self.record(state), otherproduct.Thing)

	def test_a_class_is_not_changed(self):
		"""BUILD sets attributes of whatever was named before it: for a class, in the whole process."""
		for module, name in (("uuid", "UUID"), ("DateTime.DateTime", "DateTime"), ("ZPublisher.HTTPRequest", "record"), ("copyreg", "__newobj__"), ("copyreg", "_reconstructor"),
				("zope.interface.declarations", "Provides"), ("OFS.interfaces", "IItem"), ("OFS.SimpleItem", "SimpleItem"), ("Products.Other.thing", "Thing"), ("Missing", "V")):
			__import__(module)
			target = getattr(sys.modules[module], name)
			self.addCleanup(lambda t=target: "attacked" in getattr(t, "__dict__", {}) and delattr(t, "attacked"))
			for state in (b"N}X\x08\x00\x00\x00attackedK\x01s\x86", b"}X\x08\x00\x00\x00attackedK\x01s"):
				with self.subTest(name=name):
					self.refused(b"\x80\x03}X\x01\x00\x00\x00a" + f"c{module}\n{name}\n".encode() + state + b"bs.")
					self.assertNotIn("attacked", getattr(target, "__dict__", {}))

	def test_what_a_class_provides_is_not_changed(self):
		from OFS.SimpleItem import SimpleItem
		from zope.interface import implementedBy
		self.refused(b"\x80\x03}X\x01\x00\x00\x00aczope.interface.declarations\nimplementedBy\ncOFS.SimpleItem\nSimpleItem\n\x85R}X\x08\x00\x00\x00attackedK\x01sbs.")
		self.assertNotIn("attacked", implementedBy(SimpleItem).__dict__)

	def test_nothing_is_called(self):
		"""Constructors can open connections."""
		called = []

		class Dials(Persistent):
			def __init__(self, *args):
				called.append(args)

		class Plain:
			def __init__(self, *args):
				called.append(args)

		for cls in (Dials, Plain):
			cls.__module__, cls.__qualname__ = "Products.Other.thing", cls.__name__
			setattr(otherproduct.thing, cls.__name__, cls)
			self.addCleanup(delattr, otherproduct.thing, cls.__name__)
			name = cls.__name__.encode()
			for call in (b"cProducts.Other.thing\n" + name + b"\nK\x01\x85R", b"(K\x01iProducts.Other.thing\n" + name + b"\n", b"(cProducts.Other.thing\n" + name + b"\nK\x01o"):
				with self.subTest(call=call):
					self.refused(b"\x80\x03}X\x01\x00\x00\x00a" + call + b"s.")
		self.assertEqual(called, [])

	def test_no_memory_from_a_number(self):
		for name in (b"bytearray", b"bytes"):
			for code in (b"\x85R", b"\x85\x81"):
				self.refused(b"\x80\x03}X\x01\x00\x00\x00acbuiltins\n" + name + b"\nJ\x00\x00\x00\x04" + code + b"s.")

	def test_ordinary_values_still_arrive(self):
		values = {"id": "x", "a": datetime.datetime(2020, 1, 2, tzinfo=datetime.timezone.utc), "b": DateTime("2020/01/02 UTC"), "c": {1, 2}, "d": bytearray(b"abc"), "e": b"x\xff",
			"f": decimal.Decimal("1.5"), "g": uuid.UUID(int=5), "h": collections.OrderedDict(a=1), "i": collections.deque([1]), "j": otherproduct.Thing, "k": 1 + 2j, "l": frozenset((1,)), "m": collections.defaultdict(list, a=[1])}
		for protocol in (2, 3, 4, 5):
			stream = io.BytesIO()
			pickler = pickle.Pickler(stream, protocol)          # one for both, as Zope does
			pickler.dump(otherproduct.Thing)
			pickler.dump(values)
			data = stream.getvalue()
			got = whole.load(io.BytesIO(b"P" + bytes(8) + len(data).to_bytes(8, "big") + data), otherproduct.Thing).__dict__
			self.assertEqual({k: got[k] for k in values}, values)

	def test_speed(self):
		state = pickle.dumps({"id": "x", "rows": [{"n": n, "text": f"row {n}"} for n in range(200000)]}, 3)
		started = time.monotonic()
		whole.load(self.record(state), otherproduct.Thing)
		self.assertLess(time.monotonic() - started, 8, len(state))


class Object(test_zmi.Base):
	"""Against the ZInSync object, as an authentic paired server."""

	def afterSetUp(self):
		super().afterSetUp()
		self.peer = self.pair(may_read="1", may_copy="1", may_write="1", may_delete="1", user=ZopeTestCase.user_name)

	def entry(self, peer_id, size=0, kind=jobs.RECEIVE):
		job = jobs.Job(kind, peer_id, "someone")
		job.actions = [{"path": "news", "action": "add", "type": "Folder"}]
		number = self.z._record(job, jobs.DONE)
		if size:
			self.z._history[number].backup = jobs.blob_of(lambda s: s.write(b"x"))
			self.z._history[number].backup_size = size
			self.z._trim_history()
		return number

	def test_one_server_can_not_push_out_the_history_of_another(self):
		kept = self.entry("honest", 1000)
		for _ in range(jobs.HISTORY_LENGTH + 5):
			self.entry("other", kind=jobs.SEND)
		self.assertIn(kept, self.z._history)
		for _ in range(5):
			self.entry("other", 200 << 20)
		self.assertIsNotNone(self.z._history[kept].backup)
		self.assertLessEqual(sum(e.backup_size for e in self.z._history.values()), (500 << 20) + 1000)

	def test_a_new_base_folder_ends_old_undo(self):
		"""The paths in the history mean other objects then."""
		number = self.entry("other")
		self.folder.manage_addFolder("elsewhere")
		self.folder.elsewhere.manage_addFolder("news")
		self.assertIn("Saved", self.post("manage_editSettings", base_path="elsewhere", timeout="30", max_objects="1000").getBody().decode())
		with self.assertRaises(transfer.TransferError):
			self.z.start_restore(number)
		self.assertNotIn("manage_prepareRestore", self.get("manage_history").getBody().decode())

	def test_a_new_base_folder_does_not_move_the_limits(self):
		self.folder.manage_addFolder("a")
		self.folder.a.manage_addFolder("x")
		self.folder.manage_addFolder("x")
		self.z.base_path = "a"
		self.peer.write_paths = ("x",)
		self.post("manage_editSettings", base_path="", timeout="30", max_objects="1000")
		self.assertEqual(self.peer.write_paths, ("a/x",))
		self.folder.a.x.manage_addFolder("y")
		self.post("manage_editSettings", base_path="a/x/y", timeout="30", max_objects="1000")
		self.assertEqual((self.peer.write_paths, self.peer.may_write), ((), True))          # all of it is inside
		self.post("manage_editSettings", base_path="a", timeout="30", max_objects="1000")
		self.peer.write_paths = ("x",)
		self.post("manage_editSettings", base_path="x", timeout="30", max_objects="1000")
		self.assertFalse(self.peer.may_write)

	def test_a_removed_server_leaves_nothing_waiting(self):
		job = self.z._new_job(jobs.RECEIVE, "other")
		job.state = jobs.WAITING
		self.z._offers["other x.y"] = {"server": "Other", "time": 0, "handler": {"class": "x.y", "type": "X"}}
		self.post("manage_deleteServer", server="other", confirm="1")
		self.assertEqual((len(self.z._jobs), len(self.z._offers)), (0, 0))

	def test_one_server_can_not_fill_the_offers(self):
		def offer(n):
			return {"class": f"Products.X{n}.x.X", "type": "X", "folder": False, "values": {"a": "always"}, "texts": [], "inner": []}
		self.z.receive_handlers(self.peer, [offer(n) for n in range(200)])
		other = mock.Mock(id="honest", title="Honest")
		self.assertEqual(self.z.receive_handlers(other, [offer(1)])["new"], 1)

	def test_tiny_parts(self):
		"""Each part is a file on disk."""
		job = self.z._new_job(jobs.RECEIVE, "other")
		from BTrees.OOBTree import OOBTree
		job.parts = OOBTree()
		self.z.max_transfer_mb = 1
		with self.assertRaises(transfer.TransferError):
			for number in range(2000):
				self.z._accept_part(job, number, b"x")

	def test_an_internal_error_leaves_nothing_half_done(self):
		"""The change is made, then something unexpected fails: Zope would store the change without history or backup."""
		def fails(zinsync, peer, data):
			zinsync.title = "half done"
			raise OSError("disk full")
		transaction.savepoint()
		body = b"{}"
		headers = signing.sign_request(self.peer.key, "x", "hello", body, time.time())
		with mock.patch.dict(rpc.OPERATIONS, {"hello": (fails, None)}), mock.patch.object(transaction, "abort") as abort, mock.patch.object(transaction, "doom") as doom:
			answer = self.publish(f"{self.url}/rpc", request_method="POST", stdin=io.BytesIO(body), env={
				"CONTENT_TYPE": "application/json", "CONTENT_LENGTH": "2", **{"HTTP_" + k.upper().replace("-", "_"): v for k, v in headers.items()}})
		self.assertEqual(answer.getStatus(), 500)
		self.assertTrue(abort.called or doom.called)

	def test_refused_transfers_leave_nothing(self):
		"""Each refused request left a transfer, so the limit held nothing back."""
		for operation, kind in ((jobs.op_plan, jobs.RECEIVE), (jobs.op_export, jobs.SEND)):
			for _ in range(jobs.OPEN_JOBS + 20):
				try:
					operation(self.z, self.peer, {"actions": [], "items": [], "last": False})
				except transfer.TransferError:
					pass
			self.assertLessEqual(len(self.z._jobs), jobs.OPEN_JOBS)
			self.z._jobs.clear()

	def test_huge_plans(self):
		self.z.max_transfer_mb = 1
		number = None
		with self.assertRaises(transfer.TransferError):
			for n in range(100):
				data = {"actions": [{"path": f"n{n}", "action": "add", "source": "x", "class": "OFS.Folder.Folder", "order": ["x" * 200] * 1000}], "last": False}
				number = jobs.op_plan(self.z, self.peer, {**data, **({"id": number} if number else {})})["id"]

	def test_packages_to_fetch_have_a_limit(self):
		"""Each one is a file on disk."""
		for _ in range(jobs.OPEN_DATA + 1):
			job = self.z._new_job(jobs.SEND, "other")
			job.size = self.z._limit()
		with self.assertRaises(transfer.TransferError):
			jobs.op_export(self.z, self.peer, {"items": [], "last": True})

	def test_someone_with_more_rights_further_down(self):
		"""The account has no more roles at the ZInSync object, but in a folder next to it."""
		users = self.folder.acl_users
		for name in ("helper", "other"):
			users._doAddUser(name, name + "-password", ["Helper"], [])
		self.folder.manage_addFolder("below")
		self.folder.below.manage_setLocalRoles("other", ["Manager"])
		from AccessControl.SecurityManagement import newSecurityManager
		newSecurityManager(None, users.getUser("helper").__of__(users))
		with self.assertRaises(ValueError):
			self.z._acting_account("other")
		self.assertEqual(self.z._acting_account("helper")[1], "helper")

	def test_an_endless_list(self):
		"""Pages without content, each naming a next one."""
		pages = iter(range(10**9))
		with mock.patch.object(client, "call", side_effect=lambda *a, **k: {"entries": [], "next": f"a{next(pages):09}"}) as call:
			with self.assertRaises(client.PeerError):
				call.side_effect = [{"entries": [], "next": f"a{n:09}"} for n in range(3000)] + [AssertionError("endless")]
				self.z._remote_entries(self.peer, "", True)


JUNK = (None, True, -1, 0, 10**30, 1.5, "", "x", "/", "../x", "news", "news/page", "\x00", "\ud800", "x" * 5000, [], [[]], [None], ["news"], [["news", "x", "add"]], {}, {"a": 1}, {"path": "news"}, {"path": "news", "action": "roles", "remove": {"a": ["b"]}},
	[{"path": "", "action": "roles", "remove": {"a": ["b"]}}], [{"path": "news", "action": "update", "source": "x", "class": "OFS.Folder.Folder", "order": [{}, 1]}], [{"path": "new", "action": "add", "source": "x", "class": ["x"]}],
	[{"class": "Products.Other.thing.Thing", "values": {"a": "always"}, "texts": [{}], "inner": []}], [{"class": "OFS.Folder.Folder", "values": {"a": []}, "texts": [], "inner": []}], "AAAA", "=", 8 << 20)
FIELDS = ("path", "after", "recursive", "fingerprint", "paths", "id", "items", "last", "actions", "n", "data", "size", "sha256", "offset", "handlers")


class Junk(test_zmi.Base):
	"""Thousands of senseless requests: each gets an answer, none an internal error, and nothing changes."""

	def test_operations(self):
		self.pair(may_read="1", may_copy="1", may_write="1", may_delete="1", user=ZopeTestCase.user_name)
		peer = self.z._peers["other"]
		transaction.savepoint()
		user = self.folder.acl_users.getUserById(ZopeTestCase.user_name).__of__(self.folder.acl_users)
		from AccessControl.SecurityManagement import newSecurityManager
		newSecurityManager(None, user)
		random = Random(1)
		before = [(e["path"], e.get("fingerprint")) for e in compare.listing(self.folder, "", True, limit=10000)["entries"] if not e["path"].startswith("zinsync")]
		known, failed = [], set()
		for number in range(4000):
			name = random.choice([n for n in rpc.OPERATIONS if n != "hello"])
			data = {field: random.choice(JUNK) for field in random.sample(FIELDS, random.randint(0, 8))}
			if random.random() < 0.6:
				data["last"] = random.choice((True, False))
				data["fingerprint"] = ENCODING_VERSION
			if known and random.random() < 0.5:
				data["id"] = random.choice(known)
			try:
				data = json.loads(json.dumps(data))
				with handlers.working_for(self.z):
					answer = rpc.OPERATIONS[name][0](self.z, peer, data)
				json.dumps(answer).encode()
				if answer.get("id"):
					known = [*known[-20:], answer["id"]]
			except (rpc.Refused, transfer.TransferError, compare.NotFound, ValueError):
				pass
			except Exception as exc:
				failed.add((name, type(exc).__name__, str(exc)[:80], traceback.extract_tb(exc.__traceback__)[-1].name))
		self.assertEqual(failed, set())
		self.assertEqual([(e["path"], e.get("fingerprint")) for e in compare.listing(self.folder, "", True, limit=10000)["entries"] if not e["path"].startswith("zinsync")], before)

	def test_forms(self):
		"""Fields of unexpected types, which Zope makes from names such as server:list."""
		self.pair(may_read="1", user=ZopeTestCase.user_name)
		random, failed = Random(2), set()
		published = sorted({n for cls in type(self.z.aq_base).__mro__ if cls.__module__.startswith("Products.ZInSync") for n in vars(cls) if n.startswith("manage_") and not n.endswith("__roles__") and n != "manage_options"})
		self.assertGreater(len(published), 30)
		fields = ("server", "path", "paths", "complete", "job", "entry", "roles", "where", "direction", "mode", "type", "types", "offer", "title", "address", "user", "write_paths", "base_path", "timeout", "max_objects", "pairing_code", "show", "deep", "decision", "confirm", "limit_types", "may_read", "part_kb")
		for number in range(900):
			name = random.choice(published)
			form = {f"{field}{random.choice(('', '', ':list', ':tokens', ':lines', ':record', '.x:record', '.x:records', ':json'))}": random.choice(("", "x", "other", "news", "[1]", "{}", '["news","a","Owner"]', "-1", "99999999999999999999", "\x00", "é", "../x", "1")) for field in random.sample(fields, random.randint(0, 9))}
			# Zope 6.0 refuses what isn't JSON itself, before anything here is called
			form = {name: json.dumps(value) if name.endswith(":json") and value[:1] not in ("[", "{") else value for name, value in form.items()}
			if random.random() < 0.6:
				form["server"] = "other"
			with mock.patch.object(client, "call", side_effect=client.PeerError("no")):
				if name in ("manage_deleteServer", "manage_newIdentity", "manage_afterClone"):
					continue
				try:
					answer = self.post(name, **form)
				except Exception as exc:
					failed.add((name, type(exc).__name__, str(exc)[:90]))
					continue
			if answer.getStatus() >= 500:
				failed.add((name, answer.getStatus(), re.sub(rb"\s+", b" ", answer.getBody())[-160:]))
			self.assertNotIn(b"Traceback", answer.getBody())
		self.assertEqual(failed, set())

	def test_pages_without_a_base_folder(self):
		"""A message on the page, not an error page."""
		failed = set()
		self.pair(may_read="1", may_write="1", may_copy="1", user=ZopeTestCase.user_name)
		self.z.base_path = "gone"
		for name in sorted({n for cls in type(self.z.aq_base).__mro__ if cls.__module__.startswith("Products.ZInSync") for n in vars(cls) if n.startswith("manage_") and not n.endswith("__roles__") and n != "manage_options"}):
			for form in ({}, {"server": "other", "path": "news", "paths:list": "news", "direction": "push", "mode": "merge", "type": "OFS.Folder.Folder", "deep": "1", "show": "all"}):
				if name in ("manage_deleteServer", "manage_newIdentity", "manage_afterClone"):
					continue
				for send in (self.get, self.post):
					with mock.patch.object(client, "call", return_value={"entries": [], "next": None}):
						try:
							status = (send(f"{name}?{urlencode(form)}") if send == self.get else send(name, **form)).getStatus()
						except Exception as exc:
							status = repr(exc)
						if not isinstance(status, int) or status >= 500:
							failed.add((name, status))
		self.assertEqual(failed, set())

	def test_nothing_without_a_login(self):
		names = [n for n in dir(type(self.z.aq_base)) if not n.startswith("_")]
		self.assertGreater(len(names), 150)
		open_ones = set()
		for name in names:
			for send in (self.get, self.post):
				status = send(name, basic=None).getStatus()
				if status not in (401, 403, 404, 405) and name not in INHERITED:
					open_ones.add((name, status))
		self.assertEqual(open_ones, set())


class JunkPackages(test_transfer.Copying):
	"""A good package with one value changed: refused or harmless, and the approval page always works."""

	def changed(self, value, random, depth=0):
		if isinstance(value, dict) and value and (depth < 2 or random.random() < 0.7):
			name = random.choice(sorted(value))
			return {**value, name: self.changed(value[name], random, depth + 1)}
		if isinstance(value, list) and value and random.random() < 0.8:
			n = random.randrange(len(value))
			return [*value[:n], self.changed(value[n], random, depth + 1), *value[n + 1:]]
		return random.choice((*JUNK, {"b": "AA"}, {"t": [1]}, {"d": [["a", 1]]}, {"itself": True}, {"r": 0}, {"dc": "1E+999999"}, {"f": "nan"}, {"pl": [{"l": []}]}, {"bt": [0, "BTrees.OOBTree.OOBTree", []]}))

	def test_packages(self):
		test_catalogs.fill(self.one)
		transaction.savepoint(optimistic=True)
		actions, _ = self.plan(("news", "catalog"))
		good = [(record, data.read()) for record, data in package.read(self.pack(actions))]
		random, unexpected = Random(3), set()
		for number in range(250):
			records = list(good)
			n = random.randrange(len(records))
			record = json.loads(json.dumps(self.changed({k: v for k, v in records[n][0].items() if k != "data"}, random)))
			records[n] = (record, records[n][1])
			stream = written(*records)
			try:
				transfer.incoming(self.two, actions, stream)
			except CannotCopy:
				pass
			with self.assertNoLogs("Products.ZInSync", "CRITICAL"):
				point = transaction.savepoint(optimistic=True)
				logging.disable(logging.CRITICAL)
				try:
					transfer.apply(self.two, [dict(a) for a in actions], stream, tempfile.TemporaryFile(), LIMIT)
					# it was accepted: then it must be equal to what was promised
					for action in actions:
						self.assertEqual(transfer.mark_of(self.two.unrestrictedTraverse(action["path"])), action["source"])
				except transfer.TransferError:
					self.assertEqual(list(self.two.objectIds()), [])
				finally:
					logging.disable(logging.NOTSET)
				point.rollback()


class WithoutOthers(unittest.TestCase):
	def test_start_without_products_that_may_be_missing(self):
		"""Only what the package asks for in pyproject.toml may be needed to start."""
		code = """if True:
			import sys
			for name in ("Missing", "Products.ZCatalog", "Products.PluginIndexes", "Products.ZCTextIndex", "Products.MailHost", "Products.ExternalMethod", "Products.ZSQLMethods", "Products.BTreeFolder2",
					"Products.SiteErrorLog", "Products.PythonScripts", "Products.PluggableAuthService", "Products.Sessions", "Products.TemporaryFolder"):
				sys.modules[name] = None
			from Products.ZInSync import zinsync, whole, described, handler_pages
			from Products.ZInSync.handlers import registry
			registry()
			print("started")
		"""
		done = subprocess.run([os.environ.get("ZINSYNC_TESTPY", test_servers.INTERPRETER), "-c", textwrap.dedent(code)], capture_output=True, text=True, timeout=60)
		self.assertIn("started", done.stdout, done.stderr[-600:])


class Slow(unittest.TestCase):
	def test_a_dripping_answer(self):
		"""One byte at a time never reaches the waiting time of a connection."""
		class Drip(BaseHTTPRequestHandler):
			def do_POST(self):
				self.send_response(200)
				self.send_header("Content-Length", "1000")
				self.end_headers()
				try:
					for _ in range(40):
						self.wfile.write(b"x")
						self.wfile.flush()
						time.sleep(0.2)
				except OSError:
					pass

			def log_message(self, *args):
				pass

		server = HTTPServer(("127.0.0.1", 0), Drip)
		threading.Thread(target=server.serve_forever, daemon=True).start()
		self.addCleanup(server.shutdown)
		started = time.monotonic()
		with self.assertRaises(client.PeerError):
			client.call(f"http://127.0.0.1:{server.server_port}", b"k" * 32, "x", "hello", {}, 1, True)
		self.assertLess(time.monotonic() - started, 4)

	def test_senseless_answers(self):
		"""Not HTTP, or cut off: a message, not an error page."""
		for raw in (b"nonsense\r\n\r\n", b"", b"HTTP/1.1 200 OK\r\nContent-Length: 50\r\n\r\nshort", b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\nzz\r\n", b"HTTP/1.1 200 OK\r\n" + b"A: b\r\n" * 500 + b"\r\n"):
			listener = socket.create_server(("127.0.0.1", 0))

			def serve(listener=listener, raw=raw):
				connection, _ = listener.accept()
				connection.recv(65536)
				connection.sendall(raw)
				connection.close()
				listener.close()

			threading.Thread(target=serve, daemon=True).start()
			with self.assertRaises(client.PeerError, msg=raw[:40]):
				client.call(f"http://127.0.0.1:{listener.getsockname()[1]}", b"k" * 32, "x", "hello", {}, 2, True)

	def test_deeply_nested_answer(self):
		raw = b"[" * 200000
		answer = mock.MagicMock(status=200)
		answer.__enter__.return_value = answer
		with mock.patch.object(client, "_read", return_value=raw), mock.patch.object(client.signing, "answer_is_genuine", return_value=True), mock.patch("urllib.request.OpenerDirector.open", return_value=answer):
			with self.assertRaises(client.PeerError):
				client.call("http://127.0.0.1", b"k" * 32, "x", "hello", {}, 2, True)

	def test_texts_made_to_compare_slowly(self):
		one = "\n".join(str(n % 150) for n in range(40000))
		two = "\n".join(str((n * 7) % 150) for n in range(40000))
		done = threading.Event()
		threading.Thread(target=lambda: (source.line_diff(one, two), done.set()), daemon=True).start()
		self.assertTrue(done.wait(6), "still comparing")


without_inherited(WhatTheApproverSees, test_transfer.Copying)
without_inherited(Escalation, test_transfer.Copying)
without_inherited(HiddenParts, test_handlers.Others)
without_inherited(Object, test_zmi.Base)
without_inherited(Junk, test_zmi.Base)
without_inherited(JunkPackages, test_transfer.Copying)
without_inherited(FewRights, test_transfer.Copying)
without_inherited(Pickles, test_handlers.Others)
