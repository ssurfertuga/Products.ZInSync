"""The ZMI pages of a ZInSync object."""

import re
import time
from urllib.parse import urlencode

from AccessControl import ClassSecurityInfo
from AccessControl import getSecurityManager
from AccessControl.class_init import InitializeClass
from AccessControl.Permissions import view_management_screens
from App.special_dtml import DTMLFile
from DateTime import DateTime
from ZPublisher import zpublish

from Products.ZInSync import about
from Products.ZInSync import client
from Products.ZInSync import compare
from Products.ZInSync import handlers
from Products.ZInSync import jobs
from Products.ZInSync import permissions
from Products.ZInSync import signing
from Products.ZInSync import source
from Products.ZInSync import transfer
from Products.ZInSync.peers import Peer
from Products.ZInSync.transfer import TransferError

MAX_ROWS = 1000                # shown on one page
BADGES = {
	compare.SAME: "badge-success", compare.CONFLICT: "badge-danger", compare.CHANGED_HERE: "badge-primary",
	compare.CHANGED_THERE: "badge-info", compare.DIFFERENT: "badge-warning", compare.OTHER_TYPE: "badge-danger",
	compare.ONLY_HERE: "badge-primary", compare.ONLY_THERE: "badge-info", compare.UNKNOWN: "badge-dark",
	compare.NO_ACCESS: "badge-secondary", compare.NOT_COMPARED: "badge-light",
}
QUIET = (compare.SAME, compare.NOT_COMPARED)


def when(stamp):
	return DateTime(stamp).strftime("%Y-%m-%d %H:%M") if stamp else ""


def _string(value):
	return value.strip() if isinstance(value, str) else ""


class ManagementPages:
	security = ClassSecurityInfo()

	security.declarePrivate("_page", "_peer_choices", "_peer_row", "_say", "_acting_account", "_peer_from_form", "_may")

	_compare_page = DTMLFile("www/compare", globals())
	_differences_page = DTMLFile("www/differences", globals())
	_transfer_page = DTMLFile("www/transfer", globals())
	_history_page = DTMLFile("www/history", globals())
	_approvals_page = DTMLFile("www/approvals", globals())
	_approval_page = DTMLFile("www/approval", globals())
	_entry_page = DTMLFile("www/entry", globals())
	_servers_page = DTMLFile("www/servers", globals())
	_server_page = DTMLFile("www/server", globals())
	_settings_page = DTMLFile("www/settings", globals())
	_about_page = DTMLFile("www/about", globals())

	def _page(self, page, REQUEST, tab, **values):
		self._upgrade()
		values.setdefault("page_message", "")
		values.setdefault("page_error", "")
		values["form_token"] = self._form_token()
		values["here_url"] = self.absolute_url()
		REQUEST.RESPONSE.setHeader("Cache-Control", "no-store")
		return getattr(self, page)(self, REQUEST, management_view=tab, zinsync_page=values)

	def _peer_choices(self, chosen=""):
		return [
			{"p_id": p.id, "p_title": p.title, "p_chosen": p.id == chosen, "p_plain": p.address.startswith("http://")}
			for p in self._peers.values() if p.address and p.enabled
		]

	# Compare

	@security.protected(permissions.COMPARE)
	@zpublish
	def manage_compare(self, REQUEST, server="", path="", show="differences", deep=""):
		"""Choose a server and a path, and see what differs. Reads only."""
		server, path = _string(server), _string(path)
		choices = self._peer_choices(server)
		values = {
			"choices": choices, "path": path, "show_all": show == "all", "deep": deep == "1" or not server,
			"rows": [], "counts": [], "compared": False, "crumbs": [], "hidden_rows": 0, "peer_title": "", "plain_http": False,
			"server": server, "may_transfer": self._may(permissions.TRANSFER), "can_select": False,
		}
		if server:
			try:
				peer = self.peer(server)
				values["peer_title"] = peer.title
				values["plain_http"] = peer.address.startswith("http://")
				started = time.monotonic()
				rows = self.compare_with(peer, path, values["deep"])
				values["seconds"] = "%.1f" % (time.monotonic() - started)
				self._fill_compare(values, peer, rows)
			except (client.PeerError, ValueError, compare.NotFound) as exc:
				values["page_error"] = self._say(exc)
		return self._page("_compare_page", REQUEST, "Compare", **values)

	security.declarePrivate("_fill_compare", "_link")

	def _link(self, page, peer, path, values):
		query = {"server": peer.id, "path": path}
		if page == "manage_compare":
			query.update(show="all" if values["show_all"] else "differences", deep="1" if values["deep"] else "0")
		return f"{self.absolute_url()}/{page}?{urlencode(query, errors='surrogatepass')}"

	def _fill_compare(self, values, peer, rows):
		values["path"] = path = "/".join(compare.split_path(values["path"]))
		values["compared"] = True
		values["total"] = len(rows)
		counts = {}
		for row in rows:
			counts[row["status"]] = counts.get(row["status"], 0) + 1
		values["counts"] = [
			{"c_label": compare.STATUS[s][0], "c_help": compare.STATUS[s][1], "c_badge": BADGES[s], "c_number": counts[s]}
			for s in compare.STATUS_ORDER if s in counts
		]
		values["all_same"] = all(row["status"] in QUIET and not row["note"] or row["status"] == compare.NOT_COMPARED for row in rows)
		shown = rows if values["show_all"] else [
			r for r in rows if r["status"] not in QUIET or r["status"] == compare.SAME and r["note"]
		]
		values["hidden_rows"] = max(0, len(shown) - MAX_ROWS)
		for row in shown[:MAX_ROWS]:
			here, there = row["here"] or {}, row["there"] or {}
			folder = here.get("folder") or there.get("folder")
			detail = row["status"] not in (compare.NOT_COMPARED, compare.NO_ACCESS, compare.SAME) or bool(row["note"]) and row["status"] == compare.SAME
			values["rows"].append({
				"r_path": row["path"] or "(this folder)", "r_type": here.get("type") or there.get("type") or "",
				"r_status": compare.STATUS[row["status"]][0], "r_help": compare.STATUS[row["status"]][1],
				"r_badge": BADGES[row["status"]], "r_note": row["note"], "r_inside": row["inside"],
				"r_here": when(here.get("modified")), "r_there": when(there.get("modified")),
				"r_key": row["path"], "r_select": row["status"] not in (compare.NOT_COMPARED, compare.NO_ACCESS),
				"r_open": self._link("manage_compare", peer, row["path"], values) if folder and row["path"] != path else "",
				"r_detail": self._link("manage_differences", peer, row["path"], values) if detail else "",
			})
		values["can_select"] = values["may_transfer"] and any(r["r_select"] for r in values["rows"])
		parts = compare.split_path(path)
		values["crumbs"] = [{"b_label": "Base folder", "b_link": self._link("manage_compare", peer, "", values)}] + [
			{"b_label": part, "b_link": self._link("manage_compare", peer, "/".join(parts[:n + 1]), values)}
			for n, part in enumerate(parts)
		]

	@security.protected(permissions.COMPARE)
	@zpublish
	def manage_differences(self, REQUEST, server="", path=""):
		"""What differs in one object. Reads only."""
		values = {
			"path": _string(path), "peer_title": "", "rows": [], "role_rows": [], "problems": [], "back": self.absolute_url() + "/manage_compare",
			"here_date": "", "there_date": "", "found": False,
		}
		try:
			peer = self.peer(_string(server))
			values["peer_title"] = peer.title
			parts = compare.split_path(values["path"])
			values["path"] = "/".join(parts)
			values["back"] = self._link("manage_compare", peer, "/".join(parts[:-1]), {"show_all": False, "deep": True})
			here, there = self.differences_with(peer, values["path"])
			for side, name in ((here, "here"), (there, f"on {peer.title}")):
				if not side:
					values["problems"].append(f"It doesn't exist {name}.")
				elif side.get("denied"):
					values["problems"].append(f"It may not be read {name}.")
				elif side.get("problem"):
					values["problems"].append(f"Not comparable {name}: {side['problem']}.")
			values["found"] = not any(side.get("denied") or side.get("problem") for side in (here, there))
			if values["found"]:
				for row in source.differences(here, there):
					values["rows"].append({
						"d_label": row["label"], "d_note": row["note"], "d_here": row["here"], "d_there": row["there"],
						"d_lines": [{"l_kind": line["kind"], "l_text": line["text"]} for line in row["lines"]],
					})
				values["role_rows"] = [{"o_user": r["user"], "o_here": r["here"], "o_there": r["there"]} for r in source.role_differences(here, there)] if here and there else []
			values["here_date"], values["there_date"] = when(here.get("modified")), when(there.get("modified"))
		except (client.PeerError, ValueError) as exc:
			values["page_error"] = self._say(exc)
		return self._page("_differences_page", REQUEST, "Compare", **values)

	def _may(self, permission):
		return bool(getSecurityManager().checkPermission(permission, self))

	# Transfers

	@security.protected(permissions.TRANSFER)
	@zpublish(methods="POST")
	def manage_prepare(self, REQUEST, server="", paths=(), direction="", mode=transfer.MERGE, complete=()):
		"""Work out what copying the selected objects would change, and show it. Changes nothing."""
		self._check_form(REQUEST)
		self._upgrade()
		try:
			paths, complete = ([p for p in ([given] if isinstance(given, str) else given) if isinstance(p, str)] for given in (paths, complete))
			job = self.start_transfer(self.peer(_string(server)), _string(direction), paths, _string(mode), complete)
		except (client.PeerError, TransferError, ValueError) as exc:
			return self._page("_transfer_page", REQUEST, "Compare", job=[], page_error=self._say(exc) + " Nothing was changed.")
		return self._to_job(REQUEST, job)

	security.declarePrivate("_to_job", "_job_row", "_action_rows", "_transfer")

	def _to_job(self, REQUEST, job):
		REQUEST.RESPONSE.redirect(f"{self.absolute_url()}/manage_transfer?{urlencode({'job': job.id})}", status=303)
		return ""

	def _action_rows(self, actions):
		words = {transfer.ADD: "Add", transfer.UPDATE: "Update", transfer.SWAP: "Replace", transfer.DELETE: "Delete", "": "Copied"}
		badges = {transfer.ADD: "badge-success", transfer.UPDATE: "badge-primary", transfer.SWAP: "badge-danger", transfer.DELETE: "badge-danger"}
		ordered = sorted(actions, key=lambda a: (a["action"] not in transfer.DANGEROUS, not a.get("conflict")))
		return [{
			"a_path": a["path"] or "(base folder)", "a_type": a.get("type", ""), "a_word": words[a["action"]] + (" completely" if a.get("whole") and a["action"] in (transfer.ADD, transfer.SWAP) else ""), "a_badge": badges.get(a["action"], "badge-secondary"),
			"a_conflict": bool(a.get("conflict")), "a_inside": a.get("inside", 0),
		} for a in ordered[:MAX_ROWS]]

	def _job_row(self, job):
		peer = self._peers.get(job.peer_id)
		title = peer.title if peer is not None else "a removed server"
		number = {k: sum(1 for a in job.actions if a["action"] == k) for k in (transfer.ADD, transfer.UPDATE, transfer.SWAP, transfer.DELETE)}
		words = [f"{number[k]} {w}" for k, w in ((transfer.ADD, "added"), (transfer.UPDATE, "updated"), (transfer.SWAP, "replaced"), (transfer.DELETE, "deleted")) if number[k]]
		percent = 0
		if job.size:
			percent = min(99, int(100 * (job.count * job.part if job.kind == jobs.PUSH else job.received) / job.size))
		stages = {"pack": "Collecting the objects", "send": "Sending", "fetch": "Receiving", "apply": "Making the changes"}
		return {
			"j_id": job.id, "j_title": title, "j_where": title if job.kind == jobs.PUSH else "this server", "j_from": {jobs.PUSH: "this server", jobs.PULL: title}.get(job.kind, "the backup"),
			"j_summary": ", ".join(words), "j_preview": job.state == jobs.PREVIEW, "j_running": job.state == jobs.RUNNING, "j_done": job.state == jobs.DONE,
			"j_failed": job.state == jobs.FAILED, "j_unsure": job.state == jobs.UNSURE, "j_waiting": job.state == jobs.WAITING, "j_approval": job.needs_approval, "j_message": job.message, "j_stage": stages.get(job.stage, ""),
			"j_percent": percent, "j_any": bool(job.actions), "j_rows": self._action_rows(job.actions), "j_more": max(0, len(job.actions) - MAX_ROWS),
			"j_skipped": [{"s_path": s["path"] or "(base folder)", "s_note": s["note"], "s_key": s["path"], "s_whole": bool(s.get("whole")) and job.state == jobs.PREVIEW and job.kind != jobs.RESTORE} for s in job.skipped[:MAX_ROWS]],
			"j_whole": any(a.get("whole") for a in job.actions), "j_offer": job.state == jobs.PREVIEW and job.kind != jobs.RESTORE and any(s.get("whole") for s in job.skipped[:MAX_ROWS]),
			"j_peer": job.peer_id, "j_kind": job.kind, "j_mode": job.mode, "j_roots": [{"o_path": p} for p in job.roots], "j_complete": [{"o_path": p} for p in job.complete],
			"j_need_delete": bool(number[transfer.DELETE] or number[transfer.SWAP]), "j_need_conflict": any(a.get("conflict") for a in job.actions),
			"j_back": f"{self.absolute_url()}/manage_compare" + (f"?{urlencode({'server': job.peer_id, 'deep': '1'})}" if peer is not None and peer.address else ""),
			"j_restore": job.kind == jobs.RESTORE, "j_entry": f"{self.absolute_url()}/manage_historyEntry?{urlencode({'entry': job.entry_id})}",
		}

	def _transfer(self, REQUEST, job, page_error=""):
		return self._page("_transfer_page", REQUEST, "Compare", job=[self._job_row(job)], page_error=page_error)

	@security.protected(permissions.TRANSFER)
	@zpublish
	def manage_transfer(self, REQUEST, job=""):
		"""One transfer: preview, progress or result."""
		self._upgrade()
		try:
			found = self._job(job, jobs.PUSH, jobs.PULL, jobs.RESTORE)
		except TransferError as exc:
			return self._page("_transfer_page", REQUEST, "Compare", job=[], page_error=self._say(exc))
		return self._transfer(REQUEST, found)

	@security.protected(permissions.TRANSFER)
	@zpublish(methods="POST")
	def manage_runTransfer(self, REQUEST, job="", confirm_delete="", confirm_conflict=""):
		"""Start a transfer, or continue it."""
		self._check_form(REQUEST)
		try:
			found = self._job(job, jobs.PUSH, jobs.PULL, jobs.RESTORE)
		except TransferError as exc:
			return self._page("_transfer_page", REQUEST, "Compare", job=[], page_error=self._say(exc))
		try:
			if found.state == jobs.PREVIEW:
				row = self._job_row(found)
				if row["j_need_delete"] and not confirm_delete or row["j_need_conflict"] and not confirm_conflict:
					raise TransferError("tick the box to confirm. Nothing was changed")
				self.begin(found)
			elif found.state in (jobs.UNSURE, jobs.WAITING):
				self.look_again(found)
			if found.state == jobs.RUNNING:
				self.run_step(found)
		except (client.PeerError, TransferError, ValueError) as exc:
			return self._transfer(REQUEST, found, self._say(exc))
		return self._to_job(REQUEST, found)

	@security.protected(permissions.TRANSFER)
	@zpublish(methods="POST")
	def manage_cancelTransfer(self, REQUEST, job=""):
		"""Drop a transfer that has not changed anything yet."""
		self._check_form(REQUEST)
		try:
			found = self._job(job, jobs.PUSH, jobs.PULL, jobs.RESTORE)
			back = self._job_row(found)["j_back"]
			self.cancel(found)
		except (client.PeerError, TransferError, ValueError) as exc:
			return self._page("_transfer_page", REQUEST, "Compare", job=[], page_error=self._say(exc))
		REQUEST.RESPONSE.redirect(back, status=303)
		return ""

	# History

	security.declarePrivate("_entry_row")

	def _entry_row(self, number, entry):
		kinds = {
			jobs.PUSH: f"Copied to {entry.peer_title}", jobs.PULL: f"Copied here from {entry.peer_title}", jobs.RESTORE: "Restored from a backup",
			jobs.RECEIVE: f"Copied here by {entry.peer_title}", jobs.SEND: f"Fetched by {entry.peer_title}",
		}
		here = entry.kind not in (jobs.PUSH, jobs.SEND)
		done = entry.state == jobs.DONE
		return {
			"h_number": number, "h_when": when(entry.time), "h_kind": kinds.get(entry.kind, ""), "h_user": entry.user + (f", decided by {entry.approved_by}" if entry.approved_by else ""), "h_count": len(entry.actions),
			"h_done": done, "h_message": entry.message, "h_link": f"{self.absolute_url()}/manage_historyEntry?{urlencode({'entry': number})}",
			"h_restore": done and here and (entry.backup is not None or all(a["action"] == transfer.ADD for a in entry.actions)),
			"h_expired": done and here and entry.backup is None and any(a["action"] != transfer.ADD for a in entry.actions),
			"h_size": f"{max(1, round(entry.backup_size / 1024))} KB" if entry.backup is not None else "",
		}

	@security.protected(permissions.TRANSFER)
	@zpublish
	def manage_history(self, REQUEST):
		"""What was transferred, when and by whom."""
		self._upgrade()
		entries = [self._entry_row(n, self._history[n]) for n in reversed(list(self._history))]
		waiting = [{
			"w_when": when(j.created), "w_what": self._job_row(j)["j_summary"], "w_where": self._job_row(j)["j_where"], "w_waits": j.state == jobs.WAITING,
			"w_link": f"{self.absolute_url()}/manage_transfer?{urlencode({'job': j.id})}",
		} for j in self._jobs.values() if j.kind == jobs.PUSH and j.state in (jobs.WAITING, jobs.UNSURE)]
		return self._page("_history_page", REQUEST, "History", entries=entries, waiting=waiting)

	# Approval

	@security.protected(permissions.APPROVE)
	@zpublish
	def manage_approvals(self, REQUEST):
		"""Transfers of other servers that wait for someone here."""
		return self._approvals(REQUEST)

	security.declarePrivate("_approvals", "_approval")

	def _approvals(self, REQUEST, page_message="", page_error=""):
		self._upgrade()
		rows = []
		for job in self.waiting_jobs():
			row = self._job_row(job)
			rows.append({"w_when": when(job.touched), "w_from": row["j_title"], "w_what": row["j_summary"], "w_link": f"{self.absolute_url()}/manage_approval?{urlencode({'job': job.id})}"})
		return self._page("_approvals_page", REQUEST, "Approval", waiting=rows, page_message=page_message, page_error=page_error)

	@security.protected(permissions.APPROVE)
	@zpublish
	def manage_approval(self, REQUEST, job=""):
		"""One waiting transfer, with what it would change."""
		self._upgrade()
		try:
			return self._approval(REQUEST, self.waiting_job(job))
		except TransferError as exc:
			return self._approvals(REQUEST, page_error=self._say(exc))

	def _approval(self, REQUEST, job, page_error=""):
		rows = []
		for row in self.incoming(job):
			shown = self._action_rows([row["action"]])[0]
			shown["a_items"] = [{"i_label": i["label"], "i_value": i["value"], "i_lines": [{"l_kind": n["kind"], "l_text": n["text"]} for n in i["lines"]]} for i in row["items"]]
			rows.append(shown)
		return self._page("_approval_page", REQUEST, "Approval", job=[self._job_row(job)], rows=rows, more=max(0, len(job.actions) - len(rows)), page_error=page_error)

	@security.protected(permissions.APPROVE)
	@zpublish(methods="POST")
	def manage_decide(self, REQUEST, job="", decision="", confirm_delete="", confirm_conflict=""):
		"""Approve a waiting transfer, or refuse it."""
		self._check_form(REQUEST)
		self._upgrade()
		try:
			found = self.waiting_job(job)
		except TransferError as exc:
			return self._approvals(REQUEST, page_error=self._say(exc))
		row = self._job_row(found)
		if decision not in ("approve", "refuse"):
			return self._approval(REQUEST, found, page_error="Choose Approve or Refuse.")
		if decision == "approve" and (row["j_need_delete"] and not confirm_delete or row["j_need_conflict"] and not confirm_conflict):
			return self._approval(REQUEST, found, page_error="Tick the box to confirm. Nothing was changed.")
		try:
			self.decide(found, decision == "approve")
		except TransferError as exc:
			return self._approval(REQUEST, found, page_error=self._say(exc))
		if decision == "refuse":
			return self._approvals(REQUEST, page_message="Refused. Nothing was changed.")
		if found.state == jobs.DONE:
			return self._approvals(REQUEST, page_message=f"Approved and done: {row['j_summary']}. It can be undone in the History tab.")
		return self._approvals(REQUEST, page_error="Nothing was changed. " + self._say(found.message))

	@security.protected(permissions.TRANSFER)
	@zpublish
	def manage_historyEntry(self, REQUEST, entry=""):
		"""One entry of the history, with the button to restore."""
		self._upgrade()
		number = int(entry) if isinstance(entry, str) and entry.isdecimal() and len(entry) < 10 else 0
		found = self._history.get(number)
		if found is None:
			return self._page("_entry_page", REQUEST, "History", entry=[], rows=[], page_error="This entry doesn't exist.")
		return self._page("_entry_page", REQUEST, "History", entry=[self._entry_row(number, found)], rows=self._action_rows(found.actions))

	@security.protected(permissions.TRANSFER)
	@zpublish(methods="POST")
	def manage_prepareRestore(self, REQUEST, entry=""):
		"""Show what restoring would change. Changes nothing."""
		self._check_form(REQUEST)
		self._upgrade()
		try:
			job = self.start_restore(int(entry) if isinstance(entry, str) and entry.isdecimal() and len(entry) < 10 else 0)
		except (TransferError, ValueError, compare.NotFound) as exc:
			return self._page("_transfer_page", REQUEST, "History", job=[], page_error=self._say(exc))
		return self._to_job(REQUEST, job)

	def _say(self, exc):
		text = str(exc) or type(exc).__name__
		return text[:1].upper() + text[1:] + ("" if text.endswith((".", "!", "?")) else ".")

	# Servers

	security.declarePrivate("_type_rows", "_copyable_types")

	@handlers.in_context
	def _copyable_types(self):
		return handlers.copyable_types()

	def _type_rows(self, peer):
		chosen = peer.write_types
		known = self._copyable_types()
		titles = [t for _, t in known]
		return [{"y_class": name, "y_title": title if titles.count(title) == 1 else f"{title} ({name})", "y_chosen": chosen is not None and name in chosen}
			for name, title in known]

	def _peer_row(self, peer):
		return {
			"p_id": peer.id, "p_title": peer.title, "p_address": peer.address, "p_enabled": peer.enabled,
			"p_may_read": peer.may_read, "p_may_copy": peer.may_copy, "p_may_write": peer.may_write, "p_may_delete": peer.may_delete, "p_may_whole": peer.may_whole,
			"p_rights": ", ".join(w for r, w in (("read", "compare"), ("copy", "copy from here"), ("write", "change"), ("delete", "delete"), ("whole", "send complete copies")) if getattr(peer, f"may_{r}")),
			"p_paths": "\n".join(peer.write_paths), "p_limited": peer.write_types is not None, "p_types": self._type_rows(peer), "p_user": peer.user_id, "p_allow_http": peer.allow_http, "p_approval": peer.needs_approval,
			"p_plain": peer.address.startswith("http://"), "p_waiting": bool(peer.next_key), "p_seen": when(peer.last_seen),
			"p_link": f"{self.absolute_url()}/manage_server?{urlencode({'server': peer.id})}",
		}

	@security.protected(permissions.MANAGE_PEERS)
	@zpublish
	def manage_servers(self, REQUEST):
		"""The paired servers."""
		return self._servers(REQUEST)

	# The methods below build a page with a message. They are not published, so a link can't make up a message.

	security.declarePrivate("_servers", "_server", "_settings", "_show_code")

	def _servers(self, REQUEST, page_message="", page_error="", form=None):
		form = form or {}
		return self._page(
			"_servers_page", REQUEST, "Servers", page_message=page_message, page_error=page_error,
			peers=[self._peer_row(p) for p in self._peers.values()],
			f_title=form.get("title", ""), f_address=form.get("address", ""), f_http=bool(form.get("allow_http")),
		)

	def _show_code(self, REQUEST, peer, key, message):
		"""The only page that ever shows a code."""
		return self._page(
			"_server_page", REQUEST, "Servers", peer=[self._peer_row(peer)], code=signing.to_code(key), page_message=message,
			me=getSecurityManager().getUser().getUserName(), tested=[],
		)

	def _peer_from_form(self, title, address, allow_http):
		title = _string(title)[:100]
		if not title:
			raise ValueError("enter a name for the server")
		address = _string(address)
		return title, client.check_address(address, allow_http) if address else ""

	@security.protected(permissions.MANAGE_PEERS)
	@zpublish(methods="POST")
	def manage_addServer(self, REQUEST, title="", address="", allow_http="", pairing_code=""):
		"""Add a server: with the code made on the other one, or without one to create it here."""
		self._check_form(REQUEST)
		try:
			title, address = self._peer_from_form(title, address, bool(allow_http))
			code = _string(pairing_code)
			key = signing.from_code(code) if code else signing.new_key()
			if self.peer_by_key(signing.key_id(key))[0] is not None:
				raise ValueError("this pairing code is already in use for another server in the list")
			if any(p.title == title for p in self._peers.values()):
				raise ValueError("there is already a server with this name")
		except ValueError as exc:
			return self._servers(REQUEST, page_error=self._say(exc), form={"title": _string(title), "address": _string(address), "allow_http": allow_http})
		stem = peer_id = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40] or "server"
		number = 2
		while peer_id in self._peers:
			peer_id, number = f"{stem}-{number}", number + 1
		peer = Peer(peer_id, title, address, key)
		peer.allow_http = bool(allow_http)
		self._peers[peer_id] = peer
		if not code:
			return self._show_code(REQUEST, peer, key, "Server added. Enter the pairing code below on the other server.")
		return self._server(REQUEST, peer_id, page_message="Server added. Test the connection, then choose what it may do here.")

	@security.protected(permissions.MANAGE_PEERS)
	@zpublish
	def manage_server(self, REQUEST, server=""):
		"""One server: address, rights, pairing code, test."""
		return self._server(REQUEST, server)

	def _server(self, REQUEST, server, page_message="", page_error="", tested=()):
		try:
			peer = self.peer(server)
		except ValueError as exc:
			return self._servers(REQUEST, page_error=self._say(exc))
		return self._page(
			"_server_page", REQUEST, "Servers", peer=[self._peer_row(peer)], code="",
			page_message=page_message, page_error=page_error,
			me=getSecurityManager().getUser().getUserName(), tested=tested,
		)

	security.declarePrivate("_may_change")

	def _may_change(self, peer):
		"""Whoever can change the key or the rights of a server can act as its account: only for someone with the same roles."""
		if peer.user_id and self.acting_user(peer) is not None:
			self._acting_account(peer.user_id)

	def _acting_account(self, name):
		"""(user folder path, user name) for requests of another server. Never someone with more rights than the person
		choosing: otherwise this form would be a way to get them."""
		folder, user = self.find_user(name)
		if user is None:
			raise ValueError(f"there is no user {name} in the user folders from here up to the root")
		mine = getSecurityManager().getUser()
		roles, my_roles = set(user.getRolesInContext(self)), set(mine.getRolesInContext(self))
		if not roles <= my_roles | {"Anonymous", "Authenticated"} and "Manager" not in my_roles:
			raise ValueError(f"{name} has roles here that you don't have, so you can't choose this account")
		return folder, name

	@security.protected(permissions.MANAGE_PEERS)
	@zpublish(methods="POST")
	def manage_editServer(self, REQUEST, server="", title="", address="", allow_http="", enabled="", may_read="", user="",
			may_copy="", may_write="", may_delete="", write_paths="", limit_types="", types=(), needs_approval="", may_whole=""):
		"""Save the address and the rights of a server."""
		self._check_form(REQUEST)
		try:
			peer = self.peer(server)
			title, address = self._peer_from_form(title, address, bool(allow_http))
			if any(p.title == title and p.id != peer.id for p in self._peers.values()):
				raise ValueError("there is already a server with this name")
			name = _string(user)
			if (may_read or may_copy or may_write) and not name:
				raise ValueError("choose the account that requests of this server use here")
			if (may_copy or may_write) and not may_read or may_delete and not may_write:
				raise ValueError("copying and changing need reading, and deleting needs changing")
			places = tuple("/".join(compare.split_path(line.strip())) for line in _string(write_paths).splitlines() if line.strip())
			chosen = None
			if limit_types:
				given = {types} if isinstance(types, str) else set(types)
				chosen = tuple(sorted(name for name, _ in self._copyable_types() if name in given))
				if not chosen:
					raise ValueError("tick at least one type, or allow all types")
			account = (peer.user_folder, peer.user_id)
			self._may_change(peer)
			if name != peer.user_id or name and self.acting_user(peer) is None:
				account = self._acting_account(name) if name else ("", "")
		except ValueError as exc:
			return self._server(REQUEST, server, page_error=self._say(exc) + " Nothing was saved.")
		peer.title, peer.address, peer.allow_http = title, address, bool(allow_http)
		peer.enabled, peer.may_read = bool(enabled), bool(may_read)
		peer.may_copy, peer.may_write, peer.may_delete, peer.write_paths = bool(may_copy), bool(may_write), bool(may_delete), places
		peer.write_types, peer.needs_approval, peer.may_whole = chosen, bool(needs_approval), bool(may_whole)
		peer.user_folder, peer.user_id = account
		return self._server(REQUEST, server, page_message="Saved.")

	@security.protected(permissions.MANAGE_PEERS)
	@zpublish(methods="POST")
	def manage_testServer(self, REQUEST, server=""):
		"""Ask the other server for its versions."""
		self._check_form(REQUEST)
		try:
			peer = self.peer(server)
			if not peer.address:
				raise ValueError("enter the address of this server first")
			answer = self.test_peer(peer)
		except (client.PeerError, ValueError) as exc:
			return self._server(REQUEST, server, page_error=self._say(exc))
		from Products.ZInSync.rpc import versions
		mine, theirs = versions(), answer.get("versions")
		theirs = theirs if isinstance(theirs, dict) else {}
		names = {"zinsync": "ZInSync", "fingerprint": "Comparison method", "zope": "Zope", "python": "Python"}
		rows = [{"t_label": label, "t_here": str(mine[n]), "t_there": str(theirs.get(n, ""))[:40]} for n, label in names.items()]
		if theirs.get("fingerprint") != mine["fingerprint"]:
			error = "Connected, but the two ZInSync versions compare differently: install the same version on both."
			return self._server(REQUEST, server, page_error=error, tested=rows)
		rights = answer.get("rights") if isinstance(answer.get("rights"), dict) else {}
		words = (("read", "compare"), ("copy", "copy from it"), ("write", "change objects"), ("delete", "delete objects"), ("whole", "send complete copies"))
		allowed = [w for r, w in words if rights.get(r) is True]
		message = "Connected. " + (
			"There this server may " + ", ".join(allowed) + "." + (" Its changes wait there for approval." if answer.get("approval") is True else "") if allowed
			else "It doesn't allow this server anything yet: allow it there, on its page for this server."
		)
		return self._server(REQUEST, server, page_message=message, tested=rows)

	@security.protected(permissions.MANAGE_PEERS)
	@zpublish(methods="POST")
	def manage_newCode(self, REQUEST, server=""):
		"""Make a new pairing code. The present one works until the other server has the new one."""
		self._check_form(REQUEST)
		try:
			peer = self.peer(server)
			self._may_change(peer)
		except ValueError as exc:
			return self._server(REQUEST, server, page_error=self._say(exc))
		key = peer.prepare_key()
		return self._show_code(REQUEST, peer, key, "Enter this new pairing code on the other server. Until then the present one stays in use.")

	@security.protected(permissions.MANAGE_PEERS)
	@zpublish(methods="POST")
	def manage_enterCode(self, REQUEST, server="", pairing_code=""):
		"""Enter a new pairing code made on the other server."""
		self._check_form(REQUEST)
		try:
			peer = self.peer(server)
			self._may_change(peer)
			key = signing.from_code(_string(pairing_code))
			if self.peer_by_key(signing.key_id(key))[0] not in (None, peer):
				raise ValueError("this pairing code is already in use for another server in the list")
			peer.replace_key(key)
		except ValueError as exc:
			return self._server(REQUEST, server, page_error=self._say(exc))
		return self._server(REQUEST, server, page_message="Pairing code replaced. The previous one is accepted for another 24 hours. Test the connection.")

	@security.protected(permissions.MANAGE_PEERS)
	@zpublish(methods="POST")
	def manage_deleteServer(self, REQUEST, server="", confirm=""):
		"""Remove a server and its key."""
		self._check_form(REQUEST)
		peer = self.peer(server)
		if not confirm:
			return self._server(REQUEST, server, page_error="Tick the box to confirm the removal.")
		del self._peers[peer.id]
		if peer.id in self._baselines:
			del self._baselines[peer.id]
		return self._servers(REQUEST, page_message=f"{peer.title} removed.")

	@security.protected(permissions.MANAGE_PEERS)
	@zpublish(methods="POST")
	def manage_newIdentity(self, REQUEST, confirm=""):
		"""For a copy of a ZInSync object: a new identity, and no servers or keys of the original."""
		self._check_form(REQUEST)
		if not confirm:
			return self._servers(REQUEST, page_error="Tick the box to confirm the new identity.")
		self.manage_afterClone(self)
		return self._servers(REQUEST, page_message="New identity made. Pair the servers again.")

	# Settings and About

	@security.protected(permissions.MANAGE_PEERS)
	@zpublish
	def manage_settings(self, REQUEST):
		"""Base folder and limits."""
		return self._settings(REQUEST)

	def _settings(self, REQUEST, page_message="", page_error=""):
		container = "/".join(self.getPhysicalPath()[:-1]) or "/"
		return self._page("_settings_page", REQUEST, "Settings", page_message=page_message, page_error=page_error,
			container=container, s_title=self.title, s_base=self.base_path, s_timeout=self.timeout, s_max=self.max_objects,
			s_part=self.part_kb, s_transfer=self.max_transfer_mb, s_count=self.backup_count, s_backup=self.backup_mb, s_connections=bool(self.connections), s_zinsyncs=bool(self.zinsyncs))

	@security.protected(permissions.MANAGE_PEERS)
	@zpublish(methods="POST")
	def manage_editSettings(self, REQUEST, title="", base_path="", timeout="", max_objects="",
			part_kb="", max_transfer_mb="", backup_count="", backup_mb="", connections="", zinsyncs=""):
		"""Save the settings."""
		self._check_form(REQUEST)
		try:
			parts = compare.split_path(_string(base_path))
			try:
				base = compare.locate(self.aq_inner.aq_parent, parts)
			except compare.NotFound as exc:
				raise ValueError(f"there is no folder {exc} at this path") from None
			if not compare.handlers.is_folder(base):
				raise ValueError("the base must be a folder")
			try:
				seconds, number = int(timeout), int(max_objects)
				part, largest, count, kept = int(part_kb or self.part_kb), int(max_transfer_mb or self.max_transfer_mb), int(backup_count or self.backup_count), int(backup_mb or self.backup_mb)
			except ValueError:
				raise ValueError("enter whole numbers") from None
			if not 5 <= seconds <= 600 or not 1 <= number <= 1000000:
				raise ValueError("the waiting time must be 5 to 600 seconds, the limit 1 to 1000000 objects")
			if not 16 <= part <= 4096 or not 1 <= largest <= 10000 or not 1 <= count <= 1000 or not 1 <= kept <= 100000:
				raise ValueError("a part must have 16 to 4096 KB, a transfer 1 to 10000 MB, backups 1 to 1000 per server and 1 to 100000 MB in all")
		except ValueError as exc:
			return self._settings(REQUEST, page_error=self._say(exc) + " Nothing was saved.")
		path = "/".join(parts)
		if path != self.base_path:
			# their paths were relative to the previous base
			self._upgrade()
			self._baselines.clear()
			self._jobs.clear()
			for entry in self._history.values():
				entry.backup, entry.backup_size, entry.index = None, 0, ()
		self.part_kb, self.max_transfer_mb, self.backup_count, self.backup_mb = part, largest, count, kept
		self.connections, self.zinsyncs = bool(connections), bool(zinsyncs)
		self.title, self.base_path, self.timeout, self.max_objects = _string(title)[:200], path, seconds, number
		return self._settings(REQUEST, page_message="Saved.")

	@security.protected(view_management_screens)
	@zpublish
	def manage_about(self, REQUEST):
		"""Version, author and licence."""
		return self._page("_about_page", REQUEST, "About", version=about.version(), author=about.AUTHOR,
			copyright=about.COPYRIGHT, license_name=about.LICENSE_NAME, license_text=about.license_text())


InitializeClass(ManagementPages)
