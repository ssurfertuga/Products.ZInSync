"""Methods for Python Scripts, DTML and code of other products (DESIGN.md, section 8).

They have no docstring and are not published, so no web request can call them. Scripts need the same permissions as people.
"""

from AccessControl import ClassSecurityInfo
from AccessControl.class_init import InitializeClass

from Products.ZInSync import compare
from Products.ZInSync import jobs
from Products.ZInSync import permissions
from Products.ZInSync import transfer
from Products.ZInSync.transfer import TransferError


class Scripting:
	security = ClassSecurityInfo()
	security.declarePrivate("_named_peer", "_plan_of")

	def _named_peer(self, server):
		for peer in self._peers.values():
			if server in (peer.id, peer.title):
				return peer
		raise ValueError(f"there is no server {server} in the Servers tab")

	def _plan_of(self, job):
		return {
			"id": job.id,
			"changes": [{"path": a["path"], "action": a["action"], "type": a.get("type", ""), "conflict": bool(a.get("conflict")), "complete": bool(a.get("whole"))} for a in job.actions],
			"skipped": [{"path": s["path"], "note": s["note"]} for s in job.skipped],
			"deletes": any(a["action"] in transfer.DANGEROUS for a in job.actions),
			"overwrites": any(a.get("conflict") for a in job.actions),
			"needs_approval": job.needs_approval,
		}

	security.declareProtected(permissions.COMPARE, "compare")

	def compare(self, server, path="", deep=True, same=False):
		# [{"path", "status", "type", "note"}] of what differs; same: also what is equal
		self._upgrade()
		rows = self.compare_with(self._named_peer(server), path, deep)
		return [
			{"path": r["path"], "status": r["status"], "type": (r["here"] or r["there"]).get("type", ""), "note": r["note"]}
			for r in rows if same or r["status"] != compare.SAME or r["note"]
		]

	security.declareProtected(permissions.TRANSFER, "plan")

	def plan(self, server, paths, direction="push", mode=transfer.MERGE, complete=()):
		# what copying would change; changes nothing. complete: paths to copy as they are stored, for types without a handler
		self._upgrade()
		paths = [paths] if isinstance(paths, str) else list(paths)
		return self._plan_of(self.start_transfer(self._named_peer(server), direction, paths, mode, [complete] if isinstance(complete, str) else list(complete)))

	security.declareProtected(permissions.TRANSFER, "plan_roles")

	def plan_roles(self, paths, server="", roles=("Owner",), users=()):
		# what taking away local roles from these objects, and everything in them, would change; changes nothing
		# server: empty for this one. users: only theirs; empty: of every user
		self._upgrade()
		paths, roles, users = ([given] if isinstance(given, str) else list(given) for given in (paths, roles, users))
		peer = self._named_peer(server) if server else None
		rows, complete = self.roles_on(peer, paths)
		if not complete:
			raise TransferError("too many objects with local roles: choose a folder further down")
		changes = {}
		for row in rows:
			wanted = {user: kept for user, names in row["roles"].items() if (not users or user in users) and (kept := [n for n in names if n in roles])}
			if wanted:
				changes[row["path"]] = wanted
		if not changes:
			raise TransferError("none of these objects has such a local role")
		return self._plan_of(self.start_roles(peer, changes))

	security.declareProtected(permissions.TRANSFER, "plan_undo")

	def plan_undo(self, entry):
		# the same for undoing an entry of the history
		self._upgrade()
		return self._plan_of(self.start_restore(int(entry)))

	security.declareProtected(permissions.TRANSFER, "run")

	def run(self, plan, delete=False, overwrite=False):
		# make the changes of a plan; TransferError unless they are made, or wait for approval
		job = self._job(plan["id"] if isinstance(plan, dict) else plan, *jobs.STARTED_HERE)
		details = self._plan_of(job)
		if details["deletes"] and not delete:
			raise TransferError("this plan deletes objects: call run with delete=True")
		if details["overwrites"] and not overwrite:
			raise TransferError("this plan overwrites changes made at the destination: call run with overwrite=True")
		count = len(details["changes"])
		if not count:
			return {"state": jobs.DONE, "changes": 0, "entry": 0}
		self.begin(job)
		lost = 0
		while job.state in (jobs.RUNNING, jobs.UNSURE):
			if job.state == jobs.UNSURE:
				lost += 1
				if lost > 3:
					raise TransferError(f"the connection was lost while the changes were made: compare again to see the result ({job.message})")
				self.look_again(job)
			else:
				self.run_step(job)
		if job.state == jobs.FAILED:
			raise TransferError(job.message)
		return {"state": job.state, "changes": count, "entry": job.entry_id}


InitializeClass(Scripting)
