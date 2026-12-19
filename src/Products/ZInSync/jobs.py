"""Transfers in progress, the history, and their steps (DESIGN.md, section 4)."""

import base64
import hashlib
import json
import logging
import secrets
import tempfile
import time

import transaction
from AccessControl import ClassSecurityInfo
from AccessControl import getSecurityManager
from AccessControl.class_init import InitializeClass
from AccessControl.SecurityManagement import newSecurityManager
from AccessControl.SecurityManagement import setSecurityManager
from BTrees.OOBTree import OOBTree
from persistent import Persistent
from persistent.list import PersistentList
from ZODB.blob import Blob
from ZODB.interfaces import IBlobStorage
from ZODB.POSException import ConflictError

from Products.ZInSync import client
from Products.ZInSync import compare
from Products.ZInSync import handlers
from Products.ZInSync import transfer
from Products.ZInSync.transfer import TransferError

LOG = logging.getLogger("Products.ZInSync")
IDLE = 30 * 60                 # seconds after which a transfer nobody continues is dropped
FINISHED = 24 * 3600           # seconds a finished one can still be looked at (the history stays)
STEP = 8.0                     # seconds of work in one request
PUSH, PULL, RESTORE = "push", "pull", "restore"          # started here
HERE = "here"                                            # changes only local roles on this server
STARTED_HERE = (PUSH, PULL, RESTORE, HERE)
RECEIVE, SEND = "receive", "send"                        # started by the other server
PREVIEW, RUNNING, DONE, FAILED, UNSURE = "preview", "running", "done", "failed", "unsure"
WAITING = "waiting"            # for approval on the receiving server
WAIT = 14 * 24 * 3600          # seconds it waits
HISTORY_LENGTH = 500           # entries of each server
MAX_PLAN = 64 * 1024 * 1024    # bytes of a list of changes
SMALLEST_PART = 16 * 1024      # bytes
OPEN_JOBS = 50                 # unfinished transfers of one server
MAX_ROLES = 2000               # objects with local roles in one list
OPEN_DATA = 3                  # times the largest transfer: what they may hold in all


class _Actions:
	"""The list of changes as its own record in the database, so that progress can be noted without storing it again."""

	_actions = ()

	@property
	def actions(self):
		return self._actions

	@actions.setter
	def actions(self, value):
		self._actions = PersistentList(value)


class Job(_Actions, Persistent):
	"""One transfer, as one of the two servers sees it."""

	peer_id = ""
	state = PREVIEW
	stage = ""
	message = ""
	remote_id = ""
	needs_approval = False       # told by the receiving server, for the preview
	approved_by = ""
	package = None               # Blob: what is sent
	parts = None                 # OOBTree number -> Blob: what was received
	size = 0
	sha256 = ""
	part = 0                     # bytes in one part that is sent
	count = 0                    # parts sent or received
	received = 0                 # bytes
	planned = 0                  # length of the received list of changes
	entry_id = 0                 # its entry in the history
	restores = 0                 # the history entry it undoes
	mode = transfer.MERGE
	roots = ()                   # what was selected
	complete = ()                # paths to copy completely
	compared = ""                # the server on the Compare page it was started from

	def __init__(self, kind, peer_id, user):
		self.id = secrets.token_hex(12)
		self.kind = kind
		self.peer_id = peer_id
		self.user = user
		self.created = self.touched = time.time()
		self.actions = []
		self.skipped = []


class Entry(_Actions, Persistent):
	"""One finished transfer in the history, with the backup of what it replaced."""

	backup = None                # Blob
	backup_size = 0
	index = ()                   # what the backup contains
	expired = False              # the base folder was changed since: its paths mean other objects
	approved_by = ""

	def __init__(self, kind, peer_id, peer_title, user, actions, state, message=""):
		self.time = time.time()
		self.kind, self.peer_id, self.peer_title, self.user = kind, peer_id, peer_title, user
		self.actions, self.state, self.message = actions, state, message


def blob_of(write):
	"""A new Blob filled by write(stream)."""
	blob = Blob()
	with blob.open("w") as stream:
		write(stream)
	return blob


def sha256_of(stream):
	sha = hashlib.sha256()
	stream.seek(0)
	for chunk in iter(lambda: stream.read(1 << 20), b""):
		sha.update(chunk)
	return sha.hexdigest()


class Jobs:
	"""The part of a ZInSync object that transfers. None of it is published."""

	security = ClassSecurityInfo()
	security.declarePrivate(
		"start_transfer", "start_restore", "start_roles", "roles_on", "_apply_without_package", "_step_here_apply", "run_step", "look_again", "begin", "cancel", "_need_blobs", "_own_rules", "_job", "_new_job", "_check_open", "_drop_job", "_finish",
		"_limit", "_record", "_trim_history", "_drop_backup", "_accept_part", "_join_parts", "_check_again", "_apply_job", "_learn", "_sides", "_batches", "_plan_there", "_wanted",
		"_pack_job", "_part_of", "_push_result", "_step_push_pack", "_step_push_send", "_step_push_apply", "_step_pull_pack", "_step_pull_fetch",
		"_step_pull_apply", "_step_restore_apply", "waiting_jobs", "waiting_job", "incoming", "decide",
	)

	part_kb = 512
	max_transfer_mb = 200
	backup_count = 10
	backup_mb = 500

	def _limit(self):
		return int(self.max_transfer_mb) * 1024 * 1024

	def _own_rules(self, job):
		"""For changes started on this server."""
		if job.kind == RESTORE:
			complete = True              # the backup was made here
		elif job.kind == HERE:
			complete = False
		else:
			peer = self._peers.get(job.peer_id)
			complete = peer is not None and peer.may_whole
		return transfer.Rules(connections=self.connections, whole=complete)

	def _need_blobs(self):
		jar = self._p_jar
		if jar is not None and not IBlobStorage.providedBy(jar._storage):
			raise TransferError("this Zope has no blob storage, which transfers and backups need: set one up in zope.conf. Comparing works without")

	def _job(self, job_id, *kinds):
		job = self._jobs.get(str(job_id))
		if job is None or kinds and job.kind not in kinds:
			raise TransferError("this transfer doesn't exist or has expired: compare again")
		return job

	def _new_job(self, kind, peer_id):
		now = time.time()
		for old in list(self._jobs.values()):
			if now - old.touched > {PREVIEW: IDLE, RUNNING: IDLE, WAITING: WAIT}.get(old.state, FINISHED):
				del self._jobs[old.id]
		job = Job(kind, peer_id, getSecurityManager().getUser().getUserName())
		self._jobs[job.id] = job
		return job

	def _check_open(self, peer):
		"""Before a transfer is made for it: a refusal is an answer too, and Zope stores what was done before it."""
		mine = [j for j in self._jobs.values() if j.peer_id == peer.id]
		if sum(1 for j in mine if j.kind in (RECEIVE, SEND) and j.state in (PREVIEW, WAITING)) >= OPEN_JOBS:
			raise TransferError("too many unfinished transfers on the other server: finish or cancel some, or wait 30 minutes")
		if sum(j.size for j in mine if j.kind == SEND) >= OPEN_DATA * self._limit():
			raise TransferError("too much data waits to be fetched from the other server: finish or cancel other transfers, or wait 30 minutes")

	def _drop_job(self, job):
		if job.id in self._jobs:
			del self._jobs[job.id]

	def _finish(self, job, state, message=""):
		job.state, job.message, job.touched = state, message, time.time()
		job.package = job.parts = None

	# History and backups

	def _record(self, job, state, message=""):
		peer = self._peers.get(job.peer_id)
		brief = [{k: a[k] for k in ("path", "action", "type", "source", "order", "inside", "whole", "remove", "give") if k in a} for a in job.actions]
		entry = Entry(job.kind, job.peer_id, peer.title if peer is not None else "", job.user, brief, state, message)
		entry.approved_by = job.approved_by
		number = (self._history.maxKey() if self._history else 0) + 1
		self._history[number] = entry
		job.entry_id = number
		self._trim_history()
		return number

	def _trim_history(self):
		"""Each server has its own share, so that none can push out what another one did, or its backups."""
		entries, backups = {}, {}
		for number in reversed(list(self._history)):
			entry = self._history[number]
			entries[entry.peer_id] = entries.get(entry.peer_id, 0) + 1
			if entries[entry.peer_id] > HISTORY_LENGTH:
				del self._history[number]
			elif entry.backup is not None:
				kept = backups.setdefault(entry.peer_id, [])          # newest first
				if len(kept) < int(self.backup_count):
					kept.append(entry)
				else:
					self._drop_backup(entry)
		while sum(e.backup_size for kept in backups.values() for e in kept) > int(self.backup_mb) * 1024 * 1024:
			several = [kept for kept in backups.values() if len(kept) > 1]
			if several:
				self._drop_backup(max(several, key=lambda kept: sum(e.backup_size for e in kept)).pop())
			else:
				oldest = min(backups, key=lambda name: backups[name][0].time)
				if len(backups) == 1:
					break                    # the newest one always stays
				self._drop_backup(backups.pop(oldest)[0])

	def _drop_backup(self, entry):
		entry.backup, entry.backup_size, entry.index = None, 0, ()

	# The receiving side, for pushes from outside as well as for pulls and restores started here

	def _accept_part(self, job, number, data):
		if type(number) is not int or number < 0 or number > job.count:
			raise TransferError("a part is missing")
		if number in job.parts:
			return                       # repeated after a lost answer
		if number > self._limit() // SMALLEST_PART:
			raise TransferError("it arrives in too many parts")          # each one is a file
		if job.received + len(data) > self._limit():
			raise TransferError(f"the transfer is larger than the {self.max_transfer_mb} MB allowed on the receiving server")
		if sum(j.received for j in self._jobs.values() if j.parts is not None and j.peer_id == job.peer_id) + len(data) > OPEN_DATA * self._limit():
			raise TransferError("too much data of other transfers is waiting on the receiving server: finish or cancel those first")
		job.parts[number] = blob_of(lambda stream: stream.write(data))
		job.received += len(data)
		job.count = number + 1
		job.touched = time.time()

	def _check_again(self, job, rules):
		"""Between the plan and now an object, a permission or the person may have changed."""
		planned = {a["path"]: a.get("dest") for a in job.actions}
		kept, skipped = transfer.check(self.base(), [dict(a) for a in job.actions], rules)
		if skipped:
			raise TransferError(f"{skipped[0]['path'] or 'base folder'}: {skipped[0]['note']}")
		for action in kept:
			if action.get("dest") != planned[action["path"]]:
				raise TransferError(f"{action['path'] or 'base folder'} was changed on the receiving server meanwhile: compare again")

	def _join_parts(self, job, stream):
		for number in range(job.count):
			with job.parts[number].open("r") as source:
				stream.write(source.read())
		if stream.tell() != job.size or sha256_of(stream) != job.sha256:
			raise TransferError("the received data is damaged: start again")

	@handlers.in_context
	def _apply_job(self, job, rules, restoring=None):
		"""Check the package, change the objects, keep a backup. TransferError: nothing was changed."""
		self._check_again(job, rules)
		with tempfile.TemporaryFile() as stream, tempfile.TemporaryFile() as saved:
			if restoring is not None:
				with restoring.open("r") as source:
					for chunk in iter(lambda: source.read(1 << 20), b""):
						stream.write(chunk)
			else:
				self._join_parts(job, stream)
			limit = max(self._limit(), int(self.backup_mb) * 1024 * 1024)
			index = transfer.apply(self.base(), job.actions, stream, saved, limit, restoring is not None, rules)
			size = saved.tell()
			saved.seek(0)
			backup = None
			if index:
				backup = blob_of(lambda target: [target.write(c) for c in iter(lambda: saved.read(1 << 20), b"")])
		number = self._record(job, DONE)
		if backup is not None:
			entry = self._history[number]
			entry.backup, entry.backup_size, entry.index = backup, size, tuple(index)
			self._trim_history()
		return number

	def _learn(self, peer, actions):
		"""After a transfer both sides are equal: the starting point for the next comparison."""
		known = self._baselines_of(peer)
		for action in actions:
			path = action["path"]
			if action["action"] == transfer.ROLES:
				continue
			if action["action"] in transfer.DANGEROUS:
				for old in [p for p in known.keys(path, path + "0") if p == path or p.startswith(path + "/")]:
					del known[old]
			if action["action"] != transfer.DELETE:
				known[path] = action["source"]

	# Waiting for approval here

	def waiting_jobs(self):
		return sorted((j for j in self._jobs.values() if j.kind == RECEIVE and j.state == WAITING), key=lambda j: j.created)

	def waiting_job(self, job_id):
		job = self._job(job_id, RECEIVE)
		if job.state != WAITING:
			raise TransferError("this transfer isn't waiting any more")
		return job

	@handlers.in_context
	def incoming(self, job):
		"""What the waiting transfer contains, next to what is here now."""
		with tempfile.TemporaryFile() as stream:
			self._join_parts(job, stream)
			return transfer.incoming(self.base(), job.actions, stream, bool(self.connections))

	def decide(self, job, approve):
		"""Make the changes of a waiting transfer, or refuse it. They are made with the rights of the account chosen for that
		server, as without approval: approving can't give a transfer more rights than it had."""
		job.approved_by = name = getSecurityManager().getUser().getUserName()
		message = f"refused by {name} on the receiving server"
		if approve:
			peer = self._peers.get(job.peer_id)
			user = self.acting_user(peer) if peer is not None and peer.enabled and peer.may_write else None
			if user is None:
				raise TransferError("that server may not make changes here any more: refuse the transfer, or allow it again in the Servers tab")
			previous = getSecurityManager()
			newSecurityManager(None, user)
			try:
				self._apply_job(job, transfer.Rules(peer, self.connections))
			except TransferError as exc:
				message = str(exc)
			else:
				self._learn(peer, job.actions)
				self._finish(job, DONE)
				return
			finally:
				setSecurityManager(previous)
		self._record(job, FAILED, message)
		self._finish(job, FAILED, message)

	# Started here

	def _sides(self, peer, root, mode):
		deep = mode != transfer.SELF
		try:
			here = compare.listing(self.base(), root, deep, limit=int(self.max_objects) + 1, seconds=600, connections=bool(self.connections))["entries"]
		except compare.NotFound:
			here = []
		self._check_size(len(here))
		try:
			there = self._remote_entries(peer, root, deep)
		except client.PeerNotFound:
			there = []
		if not deep:
			here, there = ([e for e in side if e["path"] == root] for side in (here, there))
		return here, there

	@handlers.in_context
	def start_transfer(self, peer, kind, paths, mode, complete=()):
		"""Find out what would change and ask the receiving side. Nothing is changed. Returns a job to look at and run.
		complete: paths of objects to copy as they are stored."""
		if kind not in (PUSH, PULL) or mode not in transfer.MODES:
			raise TransferError("unknown kind of transfer")
		roots = transfer.top_paths(paths) if mode != transfer.SELF else sorted({"/".join(transfer.key(p)) for p in paths}, key=transfer.key)
		if not roots:
			raise TransferError("select at least one object")
		self._need_blobs()
		complete = {"/".join(transfer.key(p)) for p in complete} - {""}
		baselines = self._baselines_of(peer)
		actions, skipped = [], []
		for root in roots:
			here, there = self._sides(peer, root, mode)
			if not here and not there:
				raise TransferError(f"{root} exists on neither server")
			pair = (here, there) if kind == PUSH else (there, here)
			found, left = transfer.build(*pair, mode, baselines, {root}, complete)
			actions += found
			skipped += left
		job = self._new_job(kind, peer.id)
		job.mode, job.roots, job.complete = mode, tuple(roots), tuple(sorted(complete))
		if kind == PUSH:
			actions, refused = self._plan_there(peer, job, actions) if actions else ([], [])
		else:
			actions, refused = transfer.check(self.base(), actions, self._own_rules(job))
		job.actions, job.skipped = actions, skipped + refused
		return job

	@handlers.in_context
	def start_restore(self, number):
		entry = self._history.get(number)
		if entry is None or entry.state != DONE or entry.expired or entry.kind in (PUSH, SEND):
			raise TransferError("this entry can't be restored here")
		if entry.backup is None and any(a["action"] not in (transfer.ADD, transfer.ROLES) for a in entry.actions):
			raise TransferError("the backup of this transfer is no longer kept")
		actions = transfer.build_restore(self.base(), entry.actions, entry.index)
		job = self._new_job(RESTORE, entry.peer_id)
		job.restores = number
		job.actions, job.skipped = transfer.check(self.base(), actions, self._own_rules(job))
		return job

	# Local roles

	@handlers.in_context
	def roles_on(self, peer, paths):
		"""([{"path", "type", "roles"}], complete) of the objects with local roles at and below paths. peer: None for this server."""
		if peer is None:
			return transfer.roles_below(self.base(), paths, MAX_ROLES, bool(self.connections))
		answer = self.ask(peer, "roles", {"paths": list(paths)}, slow=True)
		rows = []
		for row in answer["rows"] if isinstance(answer.get("rows"), list) else ():
			if not isinstance(row, dict) or not isinstance(row.get("path"), str) or not isinstance(row.get("roles"), dict):
				raise client.PeerError("the answer can't be read")
			try:
				rows.append({"path": "/".join(transfer.key(row["path"])), "type": str(row.get("type", ""))[:200], "roles": transfer.clean_roles(row["roles"])})
			except (TransferError, ValueError):
				raise client.PeerError("the answer can't be read") from None
		return rows[:MAX_ROLES], answer.get("complete") is True

	@handlers.in_context
	def start_roles(self, peer, changes, compared=""):
		"""Take away local roles: {path: {user: [role]}}. Changes nothing yet. peer: None for this server. Returns a job to look at and run."""
		if not changes:
			raise TransferError("select at least one local role")
		actions = [{"path": "/".join(transfer.key(path)), "action": transfer.ROLES, "conflict": False, "remove": transfer.clean_roles(roles)} for path, roles in sorted(changes.items())]
		job = self._new_job(HERE if peer is None else PUSH, "" if peer is None else peer.id)
		job.compared = compared
		if peer is None:
			actions, job.skipped = transfer.check(self.base(), actions, self._own_rules(job))
		else:
			actions, job.skipped = self._plan_there(peer, job, actions)
		job.actions = actions
		return job

	def _batches(self, items):
		"""Lists small enough for one request."""
		batch, size = [], 0
		for item in items:
			length = len(json.dumps(item))
			if batch and size + length > int(self.part_kb) * 1024:
				yield batch, False
				batch, size = [], 0
			batch.append(item)
			size += length
		yield batch, True

	def _plan_there(self, peer, job, actions):
		for batch, last in self._batches(actions):
			answer = self.ask(peer, "plan", {"id": job.remote_id, "actions": batch, "last": last}, slow=True)
			job.remote_id = str(answer.get("id", ""))[:100]
		details, refused = answer.get("kept"), answer.get("skipped")
		if not isinstance(details, dict) or not isinstance(refused, list):
			raise client.PeerError("the answer can't be read")
		job.needs_approval = answer.get("approval") is True
		kept = []
		for action in actions:
			detail = details.get(action["path"])
			if isinstance(detail, dict):
				if type(detail.get("inside")) is int:
					action["inside"] = detail["inside"]
				if detail.get("type") and action["action"] in (transfer.DELETE, transfer.ROLES):
					action["type"] = str(detail["type"])[:200]
				kept.append(action)
		return kept, [{"path": str(r.get("path", ""))[:4000], "note": str(r.get("note", ""))[:500]} for r in refused if isinstance(r, dict)]

	@handlers.in_context
	def run_step(self, job):
		"""Some seconds of work. Connection errors leave the job as it is, so the step can be repeated."""
		job.touched = time.time()
		started = time.monotonic()
		try:
			while job.state == RUNNING:
				getattr(self, f"_step_{job.kind}_{job.stage}")(job)
				if time.monotonic() - started > STEP:
					break
		except ConflictError:
			raise
		except (TransferError, client.PeerRefused) as exc:
			self._record(job, FAILED, str(exc))
			self._finish(job, FAILED, str(exc))

	def _wanted(self, job):
		return [(a["path"], a["source"], transfer.WHOLE if a.get("whole") else a["action"]) for a in job.actions if a["action"] not in (transfer.DELETE, transfer.ROLES)]

	def _pack_job(self, job, wanted):
		def write(stream):
			transfer.pack(self.base(), wanted, stream, self._limit(), bool(self.connections))
		job.package = blob_of(write)
		# savepoint: a Blob can be read again only when it is stored
		transaction.savepoint(optimistic=True)
		with job.package.open("r") as stream:
			job.sha256 = sha256_of(stream)
			job.size = stream.tell()

	def _part_of(self, job, number, part):
		with job.package.open("r") as stream:
			stream.seek(number * part)
			return stream.read(part)

	def _step_push_pack(self, job):
		self._pack_job(job, self._wanted(job))
		job.part = int(self.part_kb) * 1024
		job.stage = "send"

	def _step_push_send(self, job):
		if job.count * job.part >= job.size:
			job.stage = "apply"
			return
		data = self._part_of(job, job.count, job.part)
		self.ask(self.peer(job.peer_id), "part", {"id": job.remote_id, "n": job.count, "data": base64.b64encode(data).decode()})
		job.count += 1

	def _step_push_apply(self, job):
		peer = self.peer(job.peer_id)
		try:
			answer = self.ask(peer, "apply", {"id": job.remote_id, "size": job.size, "sha256": job.sha256}, slow=True)
		except client.PeerRefused:
			raise
		except client.PeerError as exc:
			job.state, job.message = UNSURE, str(exc)
			return
		self._push_result(peer, job, answer)

	def _push_result(self, peer, job, answer):
		if answer.get("state") == DONE:
			self._learn(peer, job.actions)
			self._record(job, DONE)
			self._finish(job, DONE)
		elif answer.get("state") == WAITING:
			job.state, job.package = WAITING, None
		elif answer.get("state") == FAILED:
			raise TransferError(str(answer.get("message", ""))[:500])
		else:
			job.state, job.stage = RUNNING, "apply"          # it never got there: ask again

	def look_again(self, job):
		"""The answer to "apply" was lost, or the transfer waits for approval: ask what happened instead of repeating blindly."""
		if job.state not in (UNSURE, WAITING):
			return
		job.touched = time.time()
		peer = self.peer(job.peer_id)
		answer = self.ask(peer, "state", {"id": job.remote_id})
		try:
			self._push_result(peer, job, answer)
		except TransferError as exc:
			self._record(job, FAILED, str(exc))
			self._finish(job, FAILED, str(exc))

	def _step_pull_pack(self, job):
		peer = self.peer(job.peer_id)
		wanted = self._wanted(job)
		job.remote_id = ""
		for batch, last in self._batches(wanted):
			answer = self.ask(peer, "export", {"id": job.remote_id, "items": batch, "last": last}, slow=True)
			job.remote_id = str(answer.get("id", ""))[:100]
		size, sha = answer.get("size"), answer.get("sha256")
		if type(size) is not int or not isinstance(sha, str):
			raise client.PeerError("the answer can't be read")
		if size > self._limit():
			raise TransferError(f"the transfer is larger than {self.max_transfer_mb} MB: select less, or raise the limit in Settings")
		job.size, job.sha256, job.parts, job.count, job.received = size, sha[:64], OOBTree(), 0, 0
		job.stage = "fetch"

	def _step_pull_fetch(self, job):
		if job.received >= job.size:
			job.stage = "apply"
			return
		answer = self.ask(self.peer(job.peer_id), "fetch", {"id": job.remote_id, "offset": job.received, "size": int(self.part_kb) * 1024})
		try:
			data = base64.b64decode(answer.get("data", ""), validate=True)
		except (ValueError, TypeError):
			raise client.PeerError("the answer can't be read") from None
		if not data:
			raise TransferError("the received data is incomplete: start again")
		self._accept_part(job, job.count, data)

	def _step_pull_apply(self, job):
		peer = self.peer(job.peer_id)
		transaction.savepoint(optimistic=True)
		self._apply_job(job, self._own_rules(job))
		self._learn(peer, job.actions)
		self._finish(job, DONE)
		try:
			self.ask(peer, "cancel", {"id": job.remote_id})
		except client.PeerError:
			pass                         # it expires there by itself

	def _step_restore_apply(self, job):
		self._apply_without_package(job, self._history[job.restores].backup)

	def _step_here_apply(self, job):
		self._apply_without_package(job, None)

	def _apply_without_package(self, job, backup):
		if backup is None:
			backup = blob_of(lambda stream: transfer.package.Writer(stream, 1 << 20).close())
			transaction.savepoint(optimistic=True)
		self._apply_job(job, self._own_rules(job), restoring=backup)
		self._finish(job, DONE)

	def begin(self, job):
		"""From preview to running."""
		if job.state != PREVIEW or not job.actions:
			raise TransferError("this transfer can't be started")
		if any(a["action"] != transfer.DELETE for a in job.actions) and job.kind not in (RESTORE, HERE):
			self._need_blobs()
		job.state, job.stage = RUNNING, "apply" if job.kind in (RESTORE, HERE) else "pack"

	def cancel(self, job):
		if job.state == UNSURE:
			raise TransferError("first find out whether the other server has made the changes")
		if job.state == WAITING:
			self.look_again(job)
			if job.state != WAITING:
				raise TransferError("it was decided on the other server meanwhile")
		if job.state in (PREVIEW, RUNNING, WAITING) and job.remote_id:
			try:
				self.ask(self.peer(job.peer_id), "cancel", {"id": job.remote_id})
			except (client.PeerError, ValueError):
				pass
		self._drop_job(job)


InitializeClass(Jobs)


# Operations of a paired server. Each runs as the local user chosen for that server.

def _remote_job(zinsync, peer, data, kind):
	job = zinsync._jobs.get(str(data.get("id")))
	if job is None or job.kind != kind or job.peer_id != peer.id:
		raise TransferError("this transfer doesn't exist or has expired: compare again")
	job.touched = time.time()
	return job


def op_plan(zinsync, peer, data):
	zinsync._need_blobs()
	if data.get("id"):
		job = _remote_job(zinsync, peer, data, RECEIVE)
	else:
		zinsync._check_open(peer)
		job = zinsync._new_job(RECEIVE, peer.id)
	if job.stage:
		raise TransferError("this transfer is already planned")
	if not isinstance(data.get("actions"), list):
		raise TransferError("the received list of changes is not valid")
	job.planned += len(json.dumps(data["actions"]))
	if job.planned > min(zinsync._limit(), MAX_PLAN):
		raise TransferError("the list of changes is too long: select less")
	job.actions = [*job.actions, *(transfer.clean_action(a) for a in data["actions"])]
	if len(job.actions) > int(zinsync.max_objects):
		raise TransferError(f"more than {zinsync.max_objects} changes: select less, or raise the limit on the receiving server")
	if data.get("last") is not True:
		return {"id": job.id}
	job.actions, skipped = transfer.check(zinsync.base(), job.actions, transfer.Rules(peer, zinsync.connections))
	known = zinsync._baselines_of(peer)
	for action in job.actions:
		if action["action"] == transfer.UPDATE and known.get(action["path"], action["dest"]) != action["dest"]:
			action["conflict"] = True        # whatever the other server says
	job.stage, job.parts = "open", OOBTree()
	return {"id": job.id, "kept": {a["path"]: {"inside": a.get("inside", 0), "type": a.get("type", "")} for a in job.actions}, "skipped": skipped,
		"approval": peer.needs_approval}


def op_roles(zinsync, peer, data):
	paths = data.get("paths")
	if not isinstance(paths, list) or len(paths) > int(zinsync.max_objects) or not all(isinstance(p, str) for p in paths):
		raise TransferError("the request is not valid")
	rows, complete = transfer.roles_below(zinsync.base(), paths, MAX_ROLES, bool(zinsync.connections))
	return {"rows": rows, "complete": complete}


def op_part(zinsync, peer, data):
	job = _remote_job(zinsync, peer, data, RECEIVE)
	if job.stage != "open" or job.state != PREVIEW:
		raise TransferError("this transfer doesn't accept data")
	try:
		raw = base64.b64decode(data.get("data"), validate=True)
	except (ValueError, TypeError):
		raise TransferError("a part is damaged") from None
	zinsync._accept_part(job, data.get("n"), raw)
	return {"received": job.received}


def op_apply(zinsync, peer, data):
	job = _remote_job(zinsync, peer, data, RECEIVE)
	if job.state == PREVIEW:
		if job.stage != "open":
			raise TransferError("this transfer is not planned completely")
		if type(data.get("size")) is not int or not isinstance(data.get("sha256"), str):
			raise TransferError("the request is not valid")
		job.size, job.sha256 = data["size"], data["sha256"][:64]
		try:
			if peer.needs_approval:
				with tempfile.TemporaryFile() as stream:
					zinsync._join_parts(job, stream)
					try:
						for _ in transfer.package.read(stream):
							pass
					except transfer.CannotCopy as exc:
						raise TransferError(str(exc)) from None
				zinsync._check_again(job, transfer.Rules(peer, zinsync.connections))
				job.state = WAITING
				return {"state": WAITING, "message": ""}
			zinsync._apply_job(job, transfer.Rules(peer, zinsync.connections))
			zinsync._learn(peer, job.actions)
			zinsync._finish(job, DONE)
		except TransferError as exc:
			zinsync._record(job, FAILED, str(exc))
			zinsync._finish(job, FAILED, str(exc))
	return {"state": job.state, "message": job.message}


def op_state(zinsync, peer, data):
	job = _remote_job(zinsync, peer, data, RECEIVE)
	return {"state": job.state, "message": job.message}


def op_cancel(zinsync, peer, data):
	job = zinsync._jobs.get(str(data.get("id")))
	if job is not None and job.peer_id == peer.id and job.kind in (RECEIVE, SEND) and job.state in (PREVIEW, WAITING):
		zinsync._drop_job(job)
	return {}


def op_export(zinsync, peer, data):
	zinsync._need_blobs()
	if data.get("id"):
		job = _remote_job(zinsync, peer, data, SEND)
	else:
		zinsync._check_open(peer)
		job = zinsync._new_job(SEND, peer.id)
	items = data.get("items")
	if job.package is not None or not isinstance(items, list):
		raise TransferError("the request is not valid")
	for item in items:
		if not isinstance(item, list) or len(item) != 3 or not all(isinstance(i, str) for i in item):
			raise TransferError("the request is not valid")
		if item[2] == transfer.WHOLE and not peer.may_whole:
			raise TransferError(f"{item[0][:200]}: the other server doesn't hand out complete copies: allow them there, in the tab Servers, on its page for this server")
	job.actions = [*job.actions, *items]
	if len(job.actions) > int(zinsync.max_objects):
		raise TransferError("too many objects: select less")
	if data.get("last") is not True:
		return {"id": job.id}
	zinsync._pack_job(job, [tuple(item) for item in job.actions])
	job.actions = [{"path": path, "action": "", "type": ""} for path, _, _ in job.actions]
	zinsync._record(job, DONE)
	return {"id": job.id, "size": job.size, "sha256": job.sha256}


def op_fetch(zinsync, peer, data):
	job = _remote_job(zinsync, peer, data, SEND)
	offset, size = data.get("offset"), data.get("size")
	if job.package is None or type(offset) is not int or type(size) is not int or offset < 0 or not 0 < size <= 8 << 20:
		raise TransferError("the request is not valid")
	with job.package.open("r") as stream:
		stream.seek(offset)
		return {"data": base64.b64encode(stream.read(size)).decode()}
