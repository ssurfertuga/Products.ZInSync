"""Two throwaway Zopes on this machine, paired and compared through their ZMI pages like a person would."""

import base64
import html
import http.server
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from urllib.parse import urlencode

from Products.ZInSync import client
from Products.ZInSync import signing

HERE = os.path.dirname(os.path.abspath(__file__))
INTERPRETER = os.path.join(os.path.dirname(HERE), "devenv", "bin", "testpy")


def free_port():
	with socket.socket() as sock:
		sock.bind(("127.0.0.1", 0))
		return sock.getsockname()[1]


class Server:
	def __init__(self, side, root, base, *more):
		self.port = free_port()
		self.log = open(os.path.join(root, side + ".log"), "w+")
		self.process = subprocess.Popen([os.environ.get("ZINSYNC_TESTPY", INTERPRETER), os.path.join(HERE, "serve.py"), os.path.join(root, side), str(self.port), side, *more],
			stdout=self.log, stderr=self.log)
		self.site = f"http://127.0.0.1:{self.port}"
		self.base = f"{self.site}/{base}"
		self.url = f"{self.base}/zinsync"

	def wait(self):
		for _ in range(300):
			try:
				urllib.request.urlopen(self.site, timeout=5).close()
				return
			except urllib.error.HTTPError:
				return
			except OSError:
				if self.process.poll() is not None:
					break
				time.sleep(0.1)
		self.log.seek(0)
		raise RuntimeError("the test server did not start:\n" + self.log.read()[-3000:])

	def stop(self):
		self.process.terminate()
		self.process.wait(20)
		self.log.close()

	def open(self, url, fields=None, user="admin"):
		request = urllib.request.Request(url, data=urlencode(fields).encode() if fields is not None else None)
		request.add_header("Authorization", "Basic " + base64.b64encode(f"{user}:{user}-password".encode()).decode())
		with urllib.request.urlopen(request, timeout=60) as answer:
			return answer.read().decode()

	def page(self, name, **query):
		return self.open(f"{self.url}/{name}?{urlencode(query)}")

	def form(self, name, **fields):
		token = re.search(r'name="_authenticator" value="(\w+)"', self.page("manage_servers")).group(1)
		return self.open(f"{self.url}/{name}", {**fields, "_authenticator": token})


def statuses(page):
	"""{path: status} of the table in a Compare page."""
	found = {}
	for row in re.findall(r"<tr>\s*<td>(.*?)</tr>", page, re.S):
		cells = [html.unescape(re.sub(r"<small.*?</small>|<[^>]+>", "", c, flags=re.S)).strip() for c in re.split(r"</td>\s*<td>", row)]
		if "form=\"zinsync_select\"" in page:
			cells = cells[1:]
		found[cells[0]] = cells[2]
	return found


class TwoServers(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.root = tempfile.mkdtemp(prefix="zinsync-test-")
		cls.addClassCleanup(shutil.rmtree, cls.root, True)
		cls.one = Server("one", cls.root, "area")
		cls.addClassCleanup(cls.one.stop)
		cls.two = Server("two", cls.root, "deep/er")
		cls.addClassCleanup(cls.two.stop)
		cls.one.wait()
		cls.two.wait()
		page = cls.one.form("manage_addServer", title="Two", address=cls.two.url, allow_http="1")
		cls.code = re.search(r"zinsync1-[\w-]+", page).group()
		cls.two.form("manage_addServer", title="One", address=cls.one.url, allow_http="1", pairing_code=cls.code)
		for server, other, title in ((cls.one, cls.two, "Two"), (cls.two, cls.one, "One")):
			server.form("manage_editServer", server=title.lower(), title=title, address=other.url, allow_http="1", enabled="1", may_read="1", user="admin")

	def compare(self, server=None, **query):
		server = server or self.one
		return server.page("manage_compare", server="two" if server is self.one else "one", **{"deep": "1", **query})

	def edit(self, server, path, text, title=""):
		server.open(f"{server.base}/{path}/manage_edit", {"data": text, "title": title})

	def test_1_connection(self):
		page = self.one.form("manage_testServer", server="two")
		self.assertIn("Connected. There this server may compare", page)
		self.assertIn("plain HTTP", page)

	def test_2_equal(self):
		page = self.compare()
		self.assertIn("No differences", page)
		self.assertEqual(statuses(page), {})
		found = statuses(self.compare(self.two, show="all"))
		self.assertEqual(found.pop("news/acl_users"), "Not compared")
		self.assertEqual(found.pop("news/mail"), "Not compared")
		self.assertEqual(found.pop("zinsync"), "Not compared")
		self.assertEqual(set(found.values()), {"Same"})
		self.assertEqual(len(found), 17)

	def test_3_changes(self):
		self.compare()
		self.compare(self.two)
		self.edit(self.two, "news/page", "<p>one</p>\n<p>zwei & <b></p>\n<p>three</p>\n", "A page")
		self.edit(self.one, "news/ordered/a", "new text")
		self.two.open(f"{self.two.base}/manage_addFolder", {"id": "added", "title": ""})
		self.assertEqual(statuses(self.compare()), {"news/page": "Changed there", "news/ordered/a": "Changed here", "added": "Only there"})
		self.assertEqual(statuses(self.compare(self.two)), {"news/page": "Changed here", "news/ordered/a": "Changed there", "added": "Only here"})
		self.assertEqual(statuses(self.compare(path="news/ordered")), {"news/ordered/a": "Changed here"})
		self.assertEqual(statuses(self.compare(path="", deep="0")), {"added": "Only there"})
		self.assertEqual(statuses(self.compare(path="added")), {"added": "Only there"})
		page = html.unescape(self.one.page("manage_differences", server="two", path="news/page"))
		self.assertIn("<p>zwei & <b></p>", page)
		self.assertIn("<p>two</p>", page)
		self.assertIn("doesn't exist here", html.unescape(self.one.page("manage_differences", server="two", path="added")))
		self.edit(self.one, "news/page", "other", "A page")
		self.assertEqual(statuses(self.compare())["news/page"], "Changed on both sides")
		self.assertIn("neither server", self.compare(path="missing"))

	def test_4_new_code(self):
		page = self.one.form("manage_newCode", server="two")
		code = re.search(r"zinsync1-[\w-]+", page).group()
		self.assertIn("compared with", self.compare())
		self.assertIn("compared with", self.compare(self.two))
		self.two.form("manage_enterCode", server="one", pairing_code=code)
		self.assertIn("compared with", self.compare())
		self.assertIn("compared with", self.compare(self.two))
		self.assertIn("Connected", self.one.form("manage_testServer", server="two"))
		self.assertIn("compared with", self.compare())
		with self.assertRaises(client.PeerError):
			client.call(self.one.url, signing.from_code(self.code), "x", "hello", {}, allow_http=True)

	def test_5_switched_off_and_wrong_address(self):
		fields = {"server": "one", "title": "One", "address": self.one.url, "allow_http": "1", "may_read": "1", "user": "admin"}
		self.two.form("manage_editServer", **fields)
		self.assertIn("refused (HTTP 403)", self.compare().replace("Refused", "refused"))
		self.assertIn("switched off in the Servers tab", self.compare(self.two))
		self.two.form("manage_editServer", enabled="1", **fields)
		self.assertIn("compared with", self.compare())
		key = signing.from_code(self.code)
		for address, text in ((self.two.base + "/nothing", "HTTP"), (f"http://127.0.0.1:{free_port()}/x", "can't connect"), (self.two.base + "/news/page", "HTTP")):
			with self.assertRaises(client.PeerError) as caught:
				client.call(address, key, "x", "hello", {}, allow_http=True)
			self.assertIn(text, str(caught.exception))


class Between(http.server.ThreadingHTTPServer):
	"""Passes everything on to a server, and loses or repeats what a test asks for."""

	def __init__(self, target):
		self.target, self.lose, self.drop, self.twice, self.seen, self.copies = target, None, None, False, [], []
		between = self

		class Handler(http.server.BaseHTTPRequestHandler):
			def do_POST(self):
				body = self.rfile.read(int(self.headers["Content-Length"]))
				operation = self.headers["X-ZInSync-Operation"]
				between.seen.append(operation)
				if operation == between.drop:          # never arrives
					between.drop = None
					self.close_connection = True
					return
				copies = []
				for _ in range(2 if between.twice else 1):
					request = urllib.request.Request(between.target + self.path, data=body, headers=dict(self.headers.items()))
					try:
						with urllib.request.urlopen(request, timeout=60) as answer:
							status, headers, data = answer.status, answer.headers, answer.read()
					except urllib.error.HTTPError as exc:
						with exc:
							status, headers, data = exc.code, exc.headers, exc.read()
					copies.append((status, headers, data))
				between.copies += [c[0] for c in copies[1:]]
				status, headers, data = copies[0]
				if operation == between.lose:          # arrives, but the answer is lost
					between.lose = None
					self.close_connection = True
					return
				self.send_response(status)
				self.send_header("X-ZInSync-Signature", headers.get("X-ZInSync-Signature", ""))
				self.send_header("Content-Length", str(len(data)))
				self.end_headers()
				self.wfile.write(data)

			def log_message(self, *args):
				pass
		super().__init__(("127.0.0.1", 0), Handler)
		threading.Thread(target=self.serve_forever, daemon=True).start()


class Pair(unittest.TestCase):
	"""Two paired Zopes with a connection that tests can disturb, and what a person does in their pages."""

	more = ()

	@classmethod
	def setUpClass(cls):
		cls.root = tempfile.mkdtemp(prefix="zinsync-test-")
		cls.addClassCleanup(shutil.rmtree, cls.root, True)
		cls.one = Server("one", cls.root, "area", *cls.more)
		cls.addClassCleanup(cls.one.stop)
		cls.two = Server("two", cls.root, "deep/er", *cls.more)
		cls.addClassCleanup(cls.two.stop)
		cls.one.wait()
		cls.two.wait()
		cls.between = Between(cls.two.site)
		cls.addClassCleanup(cls.between.server_close)
		cls.addClassCleanup(cls.between.shutdown)
		cls.address = address = f"http://127.0.0.1:{cls.between.server_port}/deep/er/zinsync"
		page = cls.one.form("manage_addServer", title="Two", address=address, allow_http="1")
		code = re.search(r"zinsync1-[\w-]+", page).group()
		cls.two.form("manage_addServer", title="One", pairing_code=code)         # can't reach the first one
		cls.rights()
		cls.one.form("manage_editSettings", title="", timeout="10", max_objects="1000", part_kb="64")
		cls.one.page("manage_compare", server="two", deep="1")

	@classmethod
	def rights(cls, **fields):
		cls.two.form("manage_editServer", server="one", title="One", enabled="1", user="admin",
			**{"may_read": "1", "may_copy": "1", "may_write": "1", "may_delete": "1", **fields})

	def status(self):
		return statuses(self.one.page("manage_compare", server="two", deep="1"))

	def edit(self, server, path, text):
		server.open(f"{server.base}/{path}/manage_edit", {"data": text, "title": ""})

	def view(self, server, path):
		return server.open(f"{server.base}/{path}")

	def prepare(self, direction, *paths, mode="update", complete=()):
		token = re.search(r'name="_authenticator" value="(\w+)"', self.one.page("manage_servers")).group(1)
		fields = [("_authenticator", token), ("server", "two"), ("direction", direction), ("mode", mode), *(("paths:list", p) for p in paths), *(("complete:list", p) for p in complete)]
		page = self.one.open(f"{self.one.url}/manage_prepare", fields)
		found = re.search(r'name="job" value="(\w+)"', page)
		return page, found and found.group(1)

	def run_job(self, job, server=None, **confirm):
		server = server or self.one
		for _ in range(50):
			page = server.form("manage_runTransfer", job=job, **confirm)
			if 'id="zinsync_go"' not in page or "alert-danger" in page:
				return page
		self.fail("the transfer does not end")

	def undo(self, server):
		"""With the button in the first row of the history."""
		number = re.search(r'name="entry" value="(\d+)"', server.page("manage_history")).group(1)
		page = server.form("manage_prepareRestore", entry=number)
		job = re.search(r'name="job" value="(\w+)"', page).group(1)
		return page, self.run_job(job, server, confirm_delete="1", confirm_conflict="1")

	def waiting(self, path="news/page", complete=()):
		"""Push an object, which then waits: (job here, job there)."""
		_, job = self.prepare("push", path, complete=complete)
		self.assertIn("approves them there", self.run_job(job, confirm_conflict="1"))
		found = re.findall(r"manage_approval\?job=(\w+)", self.two.page("manage_approvals"))
		self.assertEqual(len(found), 1)
		return job, found[0]

	def script(self, name, body):
		"""Run a Python Script in the folder of the first server."""
		self.one.open(f"{self.one.base}/manage_addProduct/PythonScripts/manage_addPythonScript", {"id": name})
		self.one.open(f"{self.one.base}/{name}/ZPythonScriptHTML_editAction", {"title": "", "params": "", "body": body})
		return self.view(self.one, name)


class Transfers(Pair):
	"""Push, pull and undo between two Zopes, through the pages and with a bad connection."""

	def test_1_push_and_undo(self):
		self.edit(self.one, "news/page", "pushed text")
		self.one.open(f"{self.one.base}/news/manage_addFolder", {"id": "fresh", "title": "Fresh"})
		self.one.open(f"{self.one.base}/news/fresh/manage_addDTMLMethod", {"id": "inside", "title": "", "file": "inside text"})
		self.assertEqual(self.status(), {"news/page": "Changed here", "news/fresh": "Only here"})
		page, job = self.prepare("push", "news/page", "news/fresh")
		self.assertIn("2 added, 1 updated", page)
		self.assertNotIn("confirm_delete", page)
		self.assertIn("<p>two</p>", self.view(self.two, "news/page"))
		self.assertIn("Done", self.run_job(job))
		self.assertIn("pushed text", self.view(self.two, "news/page"))
		self.assertIn("inside text", self.view(self.two, "news/fresh/inside"))
		self.assertEqual(self.status(), {})
		page = self.one.page("manage_history")
		self.assertIn("Copied to Two", page)
		self.assertNotIn("manage_prepareRestore", page)          # undone where the change was made
		self.assertIn("Copied here by One", self.two.page("manage_history"))
		page, result = self.undo(self.two)
		self.assertIn("confirm_delete", page)
		self.assertIn("Done", result)
		self.assertIn("<p>two</p>", self.view(self.two, "news/page"))
		self.assertEqual(self.status(), {"news/page": "Changed there", "news/fresh": "Only here"})

	def test_2_pull_and_undo(self):
		page, job = self.prepare("pull", "news", mode="replace")
		self.assertIn("1 updated, 1 deleted", page)
		self.assertIn("confirm_delete", page)
		self.assertIn("Tick the box", self.one.form("manage_runTransfer", job=job))
		self.assertIn("Done", self.run_job(job, confirm_delete="1", confirm_conflict="1"))
		self.assertIn("<p>two</p>", self.view(self.one, "news/page"))
		self.assertEqual(self.status(), {})
		self.assertIn("Fetched by One", self.two.page("manage_history"))
		self.undo(self.one)
		self.assertEqual(self.status(), {"news/page": "Changed here", "news/fresh": "Only here"})
		self.assertIn("inside text", self.view(self.one, "news/fresh/inside"))

	def test_3_lost_answers(self):
		for operation in ("part", "apply", "drop apply"):
			with self.subTest(lost=operation):
				self.edit(self.one, "news/page", f"after losing {operation}")
				_, job = self.prepare("push", "news/page")
				if operation.startswith("drop"):
					self.between.drop = "apply"
				else:
					self.between.lose = operation
				page = self.run_job(job)
				if operation == "part":
					self.assertIn("alert-danger", page)
				else:
					self.assertIn("connection was lost", page)
				self.assertIn("Done", self.run_job(job))
				self.assertIn(f"after losing {operation}", self.view(self.two, "news/page"))
		self.between.twice = True
		self.edit(self.one, "news/page", "everything arrives twice")
		_, job = self.prepare("push", "news/page")
		page = self.run_job(job)
		self.between.twice = False
		self.assertIn("Done", page)
		self.assertEqual(set(self.between.copies), {409})
		self.assertEqual(self.two.page("manage_history").count("<td>Copied here by One"), 5)
		_, job = self.prepare("pull", "news/page")
		self.assertEqual(self.status(), {"news/fresh": "Only here"})

	def upload(self, server, method, letter, size, **fields):
		"""Files go as multipart: Zope limits ordinary form fields to 1 MB."""
		lines = "".join(f'--limit\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n' for k, v in fields.items())
		body = (lines + '--limit\r\nContent-Disposition: form-data; name="file"; filename="f"\r\n\r\n' + letter * size + "\r\n--limit--\r\n").encode()
		request = urllib.request.Request(f"{server.base}/{method}", data=body, headers={"Content-Type": "multipart/form-data; boundary=limit",
			"Authorization": "Basic " + base64.b64encode(b"admin:admin-password").decode()})
		urllib.request.urlopen(request, timeout=60).close()

	def test_4_large_file_in_parts(self):
		size = 3 * 1024 * 1024
		self.upload(self.one, "news/manage_addFile", "x", size, id="large", title="")
		self.between.seen.clear()
		_, job = self.prepare("push", "news/large")
		self.assertIn("Done", self.run_job(job))
		self.assertGreater(self.between.seen.count("part"), 45)
		self.assertEqual(len(self.view(self.two, "news/large")), size)
		self.upload(self.two, "news/large/manage_upload", "y", size * 4)
		self.one.form("manage_editSettings", title="", timeout="10", max_objects="1000", part_kb="4096")
		_, job = self.prepare("pull", "news/large")
		self.assertIn("Done", self.run_job(job))
		self.assertEqual(self.view(self.one, "news/large"), "y" * size * 4)
		self.upload(self.one, "news/large/manage_upload", "z", size * 4)
		_, job = self.prepare("push", "news/large")
		self.assertIn("Done", self.run_job(job))
		self.assertEqual(self.view(self.two, "news/large"), "z" * size * 4)

	def test_5_edit_in_between(self):
		self.edit(self.one, "news/page", "mine")
		_, job = self.prepare("push", "news/page")
		self.edit(self.two, "news/page", "someone else")
		page = self.run_job(job)
		self.assertIn("Nothing was changed", page)
		self.assertIn("meanwhile", page)
		self.assertIn("someone else", self.view(self.two, "news/page"))
		page, job = self.prepare("push", "news/page")
		self.assertIn("confirm_conflict", page)
		self.assertIn("Tick the box", self.one.form("manage_runTransfer", job=job))
		self.assertIn("Done", self.run_job(job, confirm_conflict="1"))

	def test_6_rights_taken_away(self):
		self.edit(self.one, "news/page", "not allowed")
		_, job = self.prepare("push", "news/page")
		self.rights(may_write="", may_delete="", may_copy="")
		self.assertIn("allow changes", html.unescape(self.run_job(job)))
		self.assertIn("allow changes", html.unescape(self.prepare("push", "news/page")[0]))
		_, job = self.prepare("pull", "news/page")
		self.assertIn("allow copying", html.unescape(self.run_job(job, confirm_conflict="1")))
		self.rights(may_delete="")
		self.two.open(f"{self.two.base}/news/manage_addFolder", {"id": "stays", "title": ""})
		page, job = self.prepare("push", "news", mode="replace")
		self.assertIn("allow deleting", html.unescape(page))
		self.assertIn("Done", self.run_job(job))
		self.assertIn("news/stays", self.status())
		self.rights()

	def test_8_approval(self):
		self.rights(needs_approval="1")
		self.edit(self.one, "news/page", "needs <b>approval</b>")
		present = self.view(self.two, "news/page")
		job, there = self.waiting()
		self.assertEqual(self.view(self.two, "news/page"), present)
		page = self.two.page("manage_approval", job=there)
		self.assertIn("needs &lt;b&gt;approval", page)
		self.assertIn("waits for approval", self.one.page("manage_history"))
		self.assertIn("Choose", self.two.form("manage_decide", job=there))
		self.assertIn("approves them there", self.one.form("manage_runTransfer", job=job))
		self.assertIn("Approved and done", self.two.form("manage_decide", job=there, decision="approve", confirm_conflict="1"))
		self.assertIn("needs <b>approval", self.view(self.two, "news/page"))
		self.assertIn("any more", html.unescape(self.two.form("manage_decide", job=there, decision="refuse")))
		self.assertIn("Done", self.one.form("manage_runTransfer", job=job))
		self.assertIn("decided by admin", self.two.page("manage_history"))
		# refused
		self.edit(self.one, "news/page", "second")
		job, there = self.waiting()
		self.assertIn("Refused", self.two.form("manage_decide", job=there, decision="refuse"))
		self.assertIn("refused by admin", self.one.form("manage_runTransfer", job=job))
		self.assertNotIn("second", self.view(self.two, "news/page"))
		# edited there while it waited
		job, there = self.waiting()
		self.edit(self.two, "news/page", "edited there")
		self.assertIn("meanwhile", self.two.form("manage_decide", job=there, decision="approve", confirm_conflict="1"))
		self.assertIn("edited there", self.view(self.two, "news/page"))
		self.assertIn("meanwhile", self.one.form("manage_runTransfer", job=job))
		# withdrawn, and the right taken away
		job, there = self.waiting()
		self.one.form("manage_cancelTransfer", job=job)
		self.assertIn("Nothing is waiting", self.two.page("manage_approvals"))
		job, there = self.waiting()
		self.rights(may_write="", may_delete="")
		self.assertIn("may not make changes", self.two.form("manage_decide", job=there, decision="approve", confirm_conflict="1"))
		self.assertIn("edited there", self.view(self.two, "news/page"))
		self.two.form("manage_decide", job=there, decision="refuse")
		self.rights()

	def test_9_scripts(self):
		self.edit(self.one, "news/page", "sent by a script")
		self.assertIn("news/page", self.script("looks", "return [r['path'] for r in container.zinsync.compare('Two')]"))
		self.assertIn("changes", self.script("plans", "return list(container.zinsync.plan('two', 'news/page'))"))
		with self.assertRaises(urllib.error.HTTPError):
			self.script("forgets", "z = container.zinsync\nreturn z.run(z.plan('two', 'news/page'))")
		self.assertNotIn("sent by a script", self.view(self.two, "news/page"))
		self.assertIn("done", self.script("sends", "z = container.zinsync\nreturn z.run(z.plan('two', 'news/page'), overwrite=True)['state']"))
		self.assertIn("sent by a script", self.view(self.two, "news/page"))
		self.assertIn("0 changes", self.script("again", "z = container.zinsync\nreturn '%d changes' % z.run(z.plan('two', 'news/page'))['changes']"))
		self.edit(self.two, "news/page", "made there")
		done = "z = container.zinsync\nr = z.run(z.plan('two', ['news/page'], 'pull'))\nz.run(z.plan_undo(r['entry']))\nreturn r['state']"
		self.assertIn("done", self.script("fetches", done))
		self.assertIn("sent by a script", self.view(self.one, "news/page"))

	def test_7_cancel(self):
		self.edit(self.one, "news/page", "cancelled")
		_, job = self.prepare("push", "news/page")
		self.one.form("manage_cancelTransfer", job=job)
		self.assertIn("expired", self.one.page("manage_transfer", job=job))
		self.assertEqual(self.status()["news/page"], "Changed here")


class OtherProducts(Pair):
	"""Types without a handler: one is made in the Handlers tab, sent to the other server and accepted there; the rest is copied completely."""

	more = ("others",)
	THING, VAULT = "Products.Other.thing.Thing", "Products.Other.thing.Vault"

	def test_1_handlers(self):
		page, job = self.prepare("push", "other/item")
		self.assertIn("Handlers tab", page)
		page = self.one.page("manage_handlers")
		self.assertIn("Other Thing", page)
		self.assertIn("Make a handler", page)
		page = self.one.page("manage_handler", type=self.THING)
		self.assertNotIn("made for item", page)
		self.assertRegex(page, r'name="value__token"[^>]*>(?s:.*?)<option value="never" selected')
		self.assertIn("every copy is equal", self.one.form("manage_saveHandler", type=self.THING, only_try="1"))
		self.assertNotIn("Made here", self.one.page("manage_handlers"))
		self.assertIn("saved", self.one.form("manage_saveHandler", type=self.THING))
		self.assertIn("Made here", self.one.page("manage_handlers"))
		page, job = self.prepare("push", "other/item")          # not known there yet
		self.assertIsNone(job and re.search("1 added", page))
		self.assertIn("1 wait there", self.one.form("manage_sendHandlers", server="two"))
		page = self.two.page("manage_handlers")
		self.assertIn("Look and save", page)
		number = re.search(r'name="offer" value="([^"]+)"', page).group(1)
		self.assertIn("Sent by One", self.two.page("manage_handler", offer=number))
		self.assertIn("saved", self.two.form("manage_saveHandler", offer=number))
		self.assertNotIn("Look and save", self.two.page("manage_handlers"))
		self.assertIn("1 are known", self.one.form("manage_sendHandlers", server="two"))
		self.assertIn("1 are known", self.one.form("manage_getHandlers", server="two"))
		page, job = self.prepare("push", "other/item")
		self.assertIn("1 added", page)
		self.assertIn("Done", self.run_job(job))
		self.assertEqual({k: v for k, v in self.status().items() if k.startswith("other")}, {"other/box": "Only here", "other/strict": "Only here", "other/vault": "Only here"})
		self.assertIn("Done", self.undo(self.two)[1])
		self.assertIn("other/item", self.status())

	def test_2_complete_copies(self):
		page, job = self.prepare("push", "other/vault")
		self.assertIn('name="complete:list" value="other/vault"', page)
		page, job = self.prepare("push", "other/vault", complete=["other/vault"])
		self.assertIn("doesn't accept complete copies", html.unescape(page))
		self.rights(may_whole="1")
		page, job = self.prepare("push", "other/vault", complete=["other/vault"])
		self.assertIn("Add completely", page)
		self.assertIn("passwords, keys and logs", page)
		self.assertIn("Done", self.run_job(job))
		self.assertNotIn("other/vault", self.status())
		self.assertIn("Done", self.undo(self.two)[1])
		self.assertIn("other/vault", self.status())
		self.rights()

	def test_3_complete_copies_with_approval_and_back(self):
		self.rights(may_whole="1", needs_approval="1")
		job, there = self.waiting("other/vault", complete=["other/vault"])
		self.assertIn("complete copy", self.two.page("manage_approval", job=there))
		self.assertIn("Approved and done", self.two.form("manage_decide", job=there, decision="approve", confirm_conflict="1", confirm_delete="1"))
		self.assertIn("Done", self.one.form("manage_runTransfer", job=job))
		self.rights()
		self.one.open(f"{self.one.base}/other/manage_delObjects", {"ids:list": "vault"})
		page, _ = self.prepare("pull", "other/vault", complete=["other/vault"])
		self.assertIn("doesn't accept complete copies", html.unescape(page))
		self.one.form("manage_editServer", server="two", title="Two", address=self.address, allow_http="1", enabled="1", may_whole="1")
		page, job = self.prepare("pull", "other/vault", complete=["other/vault"])
		self.assertIn("Add completely", page)
		self.assertIn("hand out complete copies", html.unescape(self.run_job(job)))          # the other server must allow it too
		self.rights(may_whole="1")
		page, job = self.prepare("pull", "other/vault", complete=["other/vault"])
		self.assertIn("Done", self.run_job(job))
		self.assertNotIn("other/vault", self.status())

	def test_4_scripts(self):
		self.rights(may_whole="1")
		body = "z = container.zinsync\np = z.plan('two', 'other/strict', complete='other/strict')\nreturn z.run(p)['state']"
		self.assertIn("done", self.script("whole", body))
		self.assertNotIn("other/strict", self.status())
		self.rights()


class OtherAnswers(unittest.TestCase):
	"""A web server that is not ZInSync, or someone in between."""

	def serve(self, respond):
		seen = []

		class Handler(http.server.BaseHTTPRequestHandler):
			def do_POST(self):
				body = self.rfile.read(int(self.headers["Content-Length"]))
				seen.append(self.path)
				respond(self, body)

			do_GET = do_POST

			def log_message(self, *args):
				pass
		server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
		threading.Thread(target=server.serve_forever, daemon=True).start()
		self.addCleanup(server.server_close)
		self.addCleanup(server.shutdown)
		return f"http://127.0.0.1:{server.server_port}", seen

	def fails(self, respond, text, **kw):
		address, seen = self.serve(respond)
		with self.assertRaises(client.PeerError) as caught:
			client.call(address, b"k" * 32, "me", "hello", {}, allow_http=True, **kw)
		self.assertIn(text, str(caught.exception))
		return seen

	def test_answers(self):
		def send(status, body=b"{}", **headers):
			def respond(handler, _):
				handler.send_response(status)
				for name, value in headers.items():
					handler.send_header(name.replace("_", "-"), value)
				handler.send_header("Content-Length", str(len(body)))
				handler.end_headers()
				handler.wfile.write(body)
			return respond
		self.assertEqual(len(self.fails(send(302, Location="http://127.0.0.1:9/"), "redirects")), 1)
		self.fails(send(401), "asks for a login")
		self.fails(send(200), "doesn't come from the paired ZInSync")
		self.fails(send(200, X_ZInSync_Signature="0" * 64), "doesn't come from the paired ZInSync")
		self.fails(lambda handler, _: time.sleep(2), "no answer within", timeout=1)
		self.fails(lambda handler, _: handler.connection.close(), "connect")

	def test_cut_off_answer(self):
		def respond(handler, _):
			handler.send_response(200)
			handler.send_header("Content-Length", "1000")
			handler.end_headers()
			handler.wfile.write(b"short")
		self.fails(respond, "")


if __name__ == "__main__":
	sys.exit(unittest.main())
