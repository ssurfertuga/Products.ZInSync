"""What a transfer changes, whether it may, and doing it (DESIGN.md, section 4).

The receiving server always runs check() and apply() itself, with the rights of the user who is acting there.
An action is a dictionary: path, action, class, type, source (fingerprint to arrive at), order, dest (what is there now), conflict, note.
"""

import logging
import time

import transaction
from AccessControl import getSecurityManager
from Acquisition import aq_base
from Acquisition import aq_inner
from Acquisition import aq_parent
from OFS.ObjectManager import bad_id
from OFS.SimpleItem import Item
from ZODB.POSException import ConflictError
from zope.event import notify
from zope.lifecycleevent import ObjectModifiedEvent

import Products
from Products.ZInSync import compare
from Products.ZInSync import handlers
from Products.ZInSync import package
from Products.ZInSync import source
from Products.ZInSync import whole
from Products.ZInSync.content import CannotCompare
from Products.ZInSync.content import class_name
from Products.ZInSync.content import fingerprint
from Products.ZInSync.wire import ITSELF
from Products.ZInSync.wire import CannotCopy
from Products.ZInSync.wire import decode
from Products.ZInSync.wire import encode
from Products.ZInSync.wire import loaded_class

LOG = logging.getLogger("Products.ZInSync")
LISTING = 60                   # seconds for a list of local roles
ADD, UPDATE, SWAP, DELETE = "add", "update", "swap", "delete"
ROLES = "roles"                # only local roles are taken away, or given back by undoing that
WHOLE = "whole"
SELF, MERGE, REPLACE = "self", "update", "replace"
MODES = (MERGE, REPLACE, SELF)
DANGEROUS = (DELETE, SWAP)


class TransferError(Exception):
	"""The transfer can't go on. Nothing was changed. The message is for the person at the ZMI."""


class NoBaseFolder(TransferError, ValueError):
	pass


def key(path):
	return compare.split_path(path)


def above(path):
	"""The paths of all folders above path, nearest first, without the base."""
	parts = key(path)
	return ["/".join(parts[:n]) for n in range(len(parts) - 1, 0, -1)]


def top_paths(paths):
	"""Sorted, without those that are inside another one."""
	chosen = {"/".join(key(p)) for p in paths}
	if "" in chosen:
		return [""]
	return sorted((p for p in chosen if not chosen & set(above(p))), key=key)


def build(source, dest, mode, baselines, selected, complete=()):
	"""(actions, skipped) that bring dest to source. source and dest are lists of entries of the selected objects and, except
	for mode SELF, everything below them. complete: paths to copy as they are stored, with everything in them.
	skipped: [{"path", "note", "whole"}]; whole: a complete copy would be possible."""
	s, d = ({e["path"]: e for e in side} for side in (source, dest))
	actions, skipped = [], []
	closed = {}                # path -> why nothing below it is copied ("" = already dealt with)
	swapped = set()
	for path in sorted(set(s) | set(d), key=key):
		up = above(path)
		reason = next((closed[p] for p in up if p in closed), None)
		x, y = s.get(path), d.get(path)
		if any(p in swapped for p in up):
			y = None               # goes away with the folder that is replaced
			if x is None:
				continue
		if reason is not None:
			continue
		if x is None:
			if path in selected or mode == REPLACE:
				closed[path] = ""
				if y.get("denied") or y.get("excluded"):
					if path in selected:
						skipped.append({"path": path, "note": y.get("excluded") or "it may not be read"})
					continue
				changed = path in baselines and y.get("fingerprint") != baselines[path]
				actions.append(_action(DELETE, path, None, y, changed))
			else:
				closed[path] = ""
			continue
		status, note = compare.status_of(x, y, baselines.get(path)) if y else ("", "")
		if path in complete:
			closed[path] = ""
			reason = next((e.get("excluded") or e.get("problem") or "it may not be read" for e in (x, y) if e and (e.get("excluded") or e.get("denied") or e.get("problem"))), "")
			if reason:
				skipped.append({"path": path, "note": reason})
			elif status != compare.SAME or _marks_below(s, path) != _marks_below(d, path):
				conflict = y and any(baselines.get(p, mark) != mark for p, mark in {path: y["fingerprint"], **_marks_below(d, path)}.items())
				complete_one = {**_action(SWAP if y else ADD, path, x, y, conflict), "whole": True}
				complete_one.pop("left_out", None)
				actions.append(complete_one)
			continue
		blocked = x.get("excluded") or x.get("problem") or ("it may not be read" if x.get("denied") else "")
		if not blocked and not x.get("exact"):
			blocked = (x.get("why") or handlers.NO_HANDLER) if status != compare.SAME else ""
		if not blocked and y:
			blocked = y.get("excluded") or ("it may not be read on the receiving server" if y.get("denied") else "")
			if status == compare.UNKNOWN:
				blocked = note
		if blocked:
			# what belongs to one server and exists on both needs no mention, unless someone chose it
			if path in selected or y is None or not (x.get("excluded") and y.get("excluded")):
				skipped.append({"path": path, "note": blocked, "whole": _whole_possible(x, y)})
			inside = y and x.get("folder") and y.get("folder") and not any(e.get("excluded") or e.get("denied") for e in (x, y))
			if not inside or x["class"] != y["class"]:
				closed[path] = blocked
			continue
		if y is None:
			actions.append(_action(ADD, path, x, None, False))
		elif status == compare.OTHER_TYPE:
			swapped.add(path)
			actions.append(_action(SWAP, path, x, y, False))
		elif status != compare.SAME:
			conflict = path in baselines and y["fingerprint"] != baselines[path]
			actions.append(_action(UPDATE, path, x, y, conflict))
	return actions, skipped


def _marks_below(entries, path):
	"""{path: fingerprint} of everything inside an object."""
	return {p: e.get("fingerprint") for p, e in entries.items() if p.startswith(path + "/")}


def _whole_possible(x, y):
	"""Is it only the missing handler that stands in the way?"""
	return bool(x.get("fingerprint")) and not x.get("exact") and not any(e and (e.get("excluded") or e.get("denied") or e.get("problem")) for e in (x, y))


def _action(action, path, x, y, conflict):
	entry = x or y
	result = {"path": path, "action": action, "class": entry.get("class", ""), "type": entry.get("type", ""), "conflict": bool(conflict)}
	if x:
		result["source"] = x["fingerprint"]
		if "order" in x:
			result["order"] = x["order"]
		if x.get("left_out") and action in (ADD, UPDATE, SWAP):
			result["left_out"] = x["left_out"]
	if y and action == UPDATE:
		result["seen"] = y["fingerprint"]
	return result


def clean_action(raw):
	"""An action received from another server, reduced to what is expected."""
	if isinstance(raw, dict) and raw.get("action") == ROLES and isinstance(raw.get("path"), str):
		return {"path": "/".join(key(raw["path"])), "action": ROLES, "conflict": False, "remove": clean_roles(raw.get("remove"))}          # never "give"
	if not isinstance(raw, dict) or raw.get("action") not in (ADD, UPDATE, SWAP, DELETE) or not isinstance(raw.get("path"), str):
		raise TransferError("the received list of changes is not valid")
	result = {"path": "/".join(key(raw["path"])), "action": raw["action"], "conflict": raw.get("conflict") is True}
	if raw.get("whole") is True and raw["action"] in (ADD, SWAP):
		result["whole"] = True
	for name in ("class", "type", "source", "seen"):
		if isinstance(raw.get(name), str):
			result[name] = raw[name][:500]
	if raw["action"] != DELETE and not result.get("source"):
		raise TransferError("the received list of changes is not valid")
	if isinstance(raw.get("order"), list):
		result["order"] = [i for i in raw["order"] if isinstance(i, str)]
	return result


def clean_roles(raw):
	"""{user: [role]} from a form or another server."""
	if not isinstance(raw, dict) or not 0 < len(raw) <= 100000:
		raise TransferError("the list of local roles is not valid")
	for user, names in raw.items():
		if not isinstance(user, str) or not isinstance(names, list) or not 0 < len(names) <= 100 or not all(isinstance(n, str) for n in names):
			raise TransferError("the list of local roles is not valid")
	return {user: sorted(set(names)) for user, names in raw.items()}


def roles_below(base, paths, limit, connections=False):
	"""([{"path", "type", "roles"}] of the objects at paths and in them that have local roles, complete)."""
	rows, until = [], time.monotonic() + LISTING
	for path in top_paths(paths):
		try:
			obj = compare.locate(base, key(path), connections)
		except compare.NotFound:
			continue
		for parts, item in _readable(obj, key(path), connections):
			if time.monotonic() > until:
				return rows, False
			roles = handlers.local_roles(item)
			if roles:
				if len(rows) >= limit:
					return rows, False
				rows.append({"path": "/".join(parts), "type": str(getattr(aq_base(item), "meta_type", "")).strip(), "roles": roles})
	return rows, True


def _readable(obj, parts, connections):
	"""(path, object) of obj and everything in it that may be read and doesn't belong to one server."""
	if parts and handlers.excluded(obj, connections) or not compare.may_read(obj):
		return
	yield parts, obj
	if handlers.is_folder(obj):
		for name in sorted(str(i) for i in obj.objectIds()):
			yield from _readable(obj._getOb(name), (*parts, name), connections)


def _check_roles(base, action, parts, rules):
	obj = _locate(base, parts, rules.connections)
	reason = handlers.excluded(obj, rules.connections) if parts else ""
	if reason:
		raise CannotCopy(reason)
	action["class"], action["type"] = class_name(obj), str(getattr(aq_base(obj), "meta_type", "")).strip()
	rules.check_type(action["class"], action["type"])
	if not compare.may_read(obj) or not allowed("Change permissions", obj):
		raise CannotCopy("the account used there may not change local roles")
	if callable(getattr(aq_base(obj), "__ac_local_roles__", None)):
		raise CannotCopy("its product computes the local roles, so they can't be changed")
	present = handlers.local_roles(obj)
	if "give" not in action:
		action["remove"] = {user: left for user, names in action["remove"].items() if (left := sorted(set(names) & set(present.get(user, ()))))}
		if not action["remove"]:
			raise CannotCopy("it doesn't have these local roles")
	action["dest"] = fingerprint(present)


def _change_roles(obj, action):
	roles = {user: set(names) for user, names in handlers.local_roles(obj).items()}
	for user, names in action.get("remove", {}).items():
		roles[user] = roles.get(user, set()) - set(names)
	for user, names in action.get("give", {}).items():
		roles[user] = roles.get(user, set()) | set(names)
	base = aq_base(obj)
	roles = {user: sorted(names) for user, names in roles.items() if names}
	if roles:
		base.__ac_local_roles__ = roles
	elif "__ac_local_roles__" in base.__dict__:
		del base.__ac_local_roles__


def mark_of(obj):
	"""The present state of one object: class and fingerprint."""
	content, _ = handlers.describe(obj)
	return handlers.object_fingerprint(obj, content)


def subtree(obj, parts, connections=False):
	"""(path, object) of obj and everything in it, sorted. CannotCopy when it holds something that can't be backed up."""
	reason = handlers.excluded(obj, connections)
	if not reason and not compare.may_read(obj):
		reason = "it may not be read"
	if reason:
		raise CannotCopy(f"{'/'.join(parts)}: {reason}")
	yield "/".join(parts), obj
	if handlers.is_folder(obj):
		for name in sorted(str(i) for i in obj.objectIds()):
			yield from subtree(obj._getOb(name), (*parts, name), connections)


def units(obj, parts, connections=False):
	"""(path, object, complete) of what a backup of obj consists of. A complete copy contains everything in the object."""
	complete = False
	try:
		handler, _ = handlers.copy_handler(class_name(obj))
		complete = handler.needs_whole(obj) or not all(_valid_name(type(aq_base(obj)), name) for name in handler.pack(obj, adding=True))
	except CannotCopy:
		complete = True
	yield "/".join(parts), obj, complete
	if not complete and handlers.is_folder(obj):
		for name in sorted(str(i) for i in obj.objectIds()):
			yield from units(obj._getOb(name), (*parts, name), connections)


def tree_mark(obj, parts, connections=False):
	return fingerprint([[path, mark_of(o)] for path, o in subtree(obj, parts, connections)])


def allowed(permission, obj):
	return bool(getSecurityManager().checkPermission(permission, obj))


def may_add(cls, place):
	"""Like in the ZMI. Types that can't be added there by hand need a Manager."""
	for info in getattr(Products, "meta_types", ()):
		if str(info.get("name", "")).strip() == cls.meta_type.strip() and info.get("permission"):
			return allowed(info["permission"], place)
	return is_manager(place)


def is_manager(place):
	return "Manager" in getSecurityManager().getUser().getRolesInContext(place)


def whole_class(name):
	"""The class of an object that arrives as a complete copy."""
	cls = loaded_class(name)
	if not issubclass(cls, Item) or getattr(cls, "isAUserFolder", 0) or not getattr(cls, "meta_type", None):
		raise CannotCopy("this type can't be copied")
	return cls


class Rules:
	"""What the receiving server allows. For a person working on it only Zope's permissions count, and the setting for connections."""

	def __init__(self, peer=None, connections=False, whole=False):
		self.connections = bool(connections)
		self.whole = peer.may_whole if peer is not None else whole
		self.types = set(peer.write_types) if peer is not None and peer.write_types is not None else None
		self.delete = peer is None or peer.may_delete
		self.paths = [key(p) for p in peer.write_paths] if peer is not None else []

	def covers(self, parts):
		return not self.paths or any(parts[:len(p)] == p for p in self.paths)

	def check_type(self, name, title):
		if self.types is not None and name not in self.types:
			raise CannotCopy(f"the receiving server doesn't allow changes to objects of the type {title}")


def check(base, actions, rules):
	"""(actions that may be done, skipped). Adds to each what is there now, so that apply() notices later edits."""
	kept, skipped, refused, added, removed = [], [], set(), {}, set()
	for action in sorted(actions, key=lambda a: key(a["path"])):
		path = action["path"]
		parts = key(path)
		up = above(path)
		if any(p in refused for p in up):
			skipped.append({"path": path, "note": "the folder it is in is not copied"})
			refused.add(path)
			continue
		try:
			_check_one(base, action, parts, rules, added, removed)
		except (CannotCopy, CannotCompare) as exc:
			skipped.append({"path": path, "note": str(exc)})
			if action["action"] not in (UPDATE, ROLES):
				refused.add(path)            # a folder that isn't updated still exists: what is in it can be copied
			continue
		kept.append(action)
	return kept, skipped


def _check_one(base, action, parts, rules, added, removed):
	kind, path = action["action"], action["path"]
	if not rules.covers(parts):
		raise CannotCopy("the receiving server doesn't allow changes at this path")
	if kind == ROLES:
		_check_roles(base, action, parts, rules)
		return
	if kind in DANGEROUS and not rules.delete:
		raise CannotCopy("the receiving server doesn't allow deleting or replacing by another type")
	if not parts and kind != UPDATE:
		raise CannotCopy("the base folder itself can only be updated")
	parent = "/".join(parts[:-1])
	fresh = parent in added
	container = None if fresh or not parts else _locate(base, parts[:-1], rules.connections)
	if container is not None and handlers.excluded(container, rules.connections) and len(parts) > 1:
		raise CannotCopy(handlers.excluded(container, rules.connections))
	place = container if container is not None else added.get(parent)
	if kind in (ADD, SWAP, UPDATE):
		if action.get("whole"):
			if not rules.whole:
				raise CannotCopy("the receiving server doesn't accept complete copies: allow them there, in the Servers tab, on the page of the sending server")
			handler, cls = None, whole_class(action.get("class", ""))
			if place is None or not is_manager(place):
				raise CannotCopy("the account used on the receiving server must be a Manager for a complete copy")
		else:
			handler, cls = handlers.copy_handler(action.get("class", ""))
		action["type"] = str(cls.meta_type).strip()           # never as the other server calls it
		rules.check_type(action["class"], action["type"])
		if cls.meta_type == "ZInSync" and not handlers.zinsyncs_allowed():
			raise CannotCopy("ZInSync objects are not allowed in the settings of the receiving server")
		if handler is not None and handler.connection and not rules.connections:
			raise CannotCopy("database connections and mail hosts are not allowed in the settings of the receiving server")
	if kind in (ADD, SWAP):
		name = parts[-1]
		if bad_id(name) or name.startswith("_") or name.startswith("aq_") or name.endswith("__") or name in ("REQUEST", "acl_users"):
			raise CannotCopy("this id is not allowed")
		if not handlers.is_folder(place) and not fresh:
			raise CannotCopy("it would be inside something that is not a folder")
		if not may_add(cls, place) or handler is not None and handler.add_permission and not allowed(handler.add_permission, place):
			raise CannotCopy(f"the account used on the receiving server may not add objects of the type {cls.meta_type} there")
	if kind == ADD:
		if path in added:
			raise CannotCopy("it is named twice")
		if not fresh:
			try:
				compare.child(container, parts[-1])
			except compare.NotFound:
				pass
			else:
				raise CannotCopy("it exists there by now: compare again")
			_check_id(container, parts[-1])
	else:
		if fresh:
			raise CannotCopy("it doesn't exist there any more: compare again")
		obj = _locate(base, parts, rules.connections)
		reason = handlers.excluded(obj, rules.connections) if parts else ""
		if reason:
			raise CannotCopy(reason)
		if not compare.may_read(obj):
			raise CannotCopy("the account used on the receiving server may not manage it")
		if kind == UPDATE:
			if class_name(obj) != action["class"]:
				raise CannotCopy("it has another type there by now: compare again")
			if not allowed(handler.change_permission, obj):
				raise CannotCopy("the account used on the receiving server may not change it")
			_check_lock(obj)
			action["dest"] = mark_of(obj)
			if action.pop("seen", action["dest"]) != action["dest"]:
				raise CannotCopy("it was changed there since the comparison: compare again")
		else:
			if not allowed("Delete objects", container):
				raise CannotCopy("the account used on the receiving server may not delete there")
			count = 0
			for _, below in subtree(obj, parts, rules.connections):
				_check_lock(below)
				rules.check_type(class_name(below), str(below.meta_type).strip())
				count += 1
			action["dest"] = tree_mark(obj, parts, rules.connections)
			if kind == DELETE:
				action["type"] = str(obj.meta_type).strip()
			if count > 1:
				action["inside"] = count - 1
	if kind in (ADD, SWAP):
		added[path] = place          # permissions for what comes inside are asked where it will be


def _locate(base, parts, connections):
	try:
		return compare.locate(base, parts, connections)
	except compare.NotFound:
		raise CannotCopy("it, or the folder it belongs in, doesn't exist on the receiving server") from None


def _check_id(container, name):
	try:
		container._checkId(name)
	except Exception:
		raise CannotCopy("the receiving folder doesn't accept this id") from None


def _check_lock(obj):
	locked = getattr(aq_base(obj), "wl_isLocked", None)
	if locked is not None and locked():
		raise CannotCopy(f"{obj.getId()} is locked on the receiving server by someone editing it over WebDAV")


# Packing

def pack_object(writer, obj, path, keep=False, adding=False, complete=False):
	"""Add one object, without what is inside it, to a package. keep: with owner and local roles, for backups.
	adding: for a new object. complete: as it is stored, with what is inside it."""
	if complete:
		size, stream = whole.dump(obj, writer.limit, keep)
		if keep:
			whole.load(stream, type(aq_base(obj)), backup=True)          # a backup that can't be read again is none
			stream.seek(0)
		record, chunks = {"path": path, "class": class_name(obj), "state": {}, "extra": encode({}), "whole": True}, iter(lambda: stream.read(1 << 20), b"")
	else:
		handler, _ = handlers.copy_handler(class_name(obj))
		record = {"path": path, "class": class_name(obj), "state": handler.pack(obj, adding), "extra": encode(handler.pack_extra(obj))}
		size, chunks = handler.data(aq_base(obj))
	record["owner_role"] = any("Owner" in roles for roles in handlers.local_roles(obj).values())
	if keep:
		record["kept"] = {}
		for name in KEPT:
			if name in aq_base(obj).__dict__:
				try:
					record["kept"][name] = encode(aq_base(obj).__dict__[name])
				except CannotCopy:
					pass
	writer.add(record, size, chunks)


def pack(base, wanted, stream, limit, connections=False):
	"""Write the objects of wanted ([(path, fingerprint, action or "whole")]) to a package. Each must still be what was compared."""
	writer = package.Writer(stream, limit)
	for path, expected, how in wanted:
		try:
			obj = compare.locate(base, key(path), connections)
			if not compare.may_read(obj) or handlers.excluded(obj, connections):
				raise CannotCopy("it may not be read")
			if mark_of(obj) != expected:
				raise CannotCopy("it was changed since the comparison: compare again")
			if how == WHOLE:
				if not is_manager(obj):
					raise CannotCopy("only a Manager can make a complete copy")
				for _ in subtree(obj, key(path), connections):
					pass                     # refuses what may not be read or belongs to this server
			pack_object(writer, obj, path, adding=how != UPDATE, complete=how == WHOLE)
		except compare.NotFound:
			raise TransferError(f"{path}: it doesn't exist any more: compare again") from None
		except (CannotCopy, CannotCompare) as exc:
			raise TransferError(f"{path or 'base folder'}: {exc}") from None
	writer.close()


# Applying

def apply(base, actions, stream, backup, limit, restoring=False, rules=None):
	"""Do the actions with the package in stream. The previous state goes to the package backup (a writable file).
	Returns the index of the backup. All or nothing: on any error the transaction is as before, and TransferError is raised."""
	point = transaction.savepoint(optimistic=True)
	try:
		return _apply(base, actions, stream, backup, limit, restoring, rules or Rules())
	except ConflictError:
		raise                          # Zope undoes everything and repeats the request
	except Exception as exc:
		try:
			point.rollback()
		except Exception:
			LOG.exception("undoing a failed transfer: the whole request is undone instead")
			transaction.abort()
		if isinstance(exc, TransferError):
			raise
		LOG.exception("a transfer failed and was undone")
		raise TransferError(f"it failed and was undone ({type(exc).__name__}): see the event log of the receiving server") from None


def _apply(base, actions, stream, backup, limit, restoring, rules):
	index = _prepare(base, actions, backup, limit, rules.connections)
	positions, before = {}, {}
	for action in reversed(actions):
		if action["action"] in DANGEROUS:
			parts = key(action["path"])
			container = compare.locate(base, parts[:-1])
			if action["action"] == SWAP and hasattr(aq_base(container), "getObjectPosition"):
				positions[action["path"]] = container.getObjectPosition(parts[-1])
			if action.get("whole") and not restoring:
				present = aq_base(container._getOb(parts[-1]))
				before[action["path"]] = {name: present.__dict__[name] for name in KEPT if name in present.__dict__}
			container._delObject(parts[-1])
	waiting = {a["path"]: a for a in actions if a["action"] not in (DELETE, ROLES)}
	unfinished = []
	for record, data in package.read(stream):
		action = waiting.pop(record["path"], None)
		if action is None:
			continue
		try:
			if action.get("whole"):
				_place_whole(base, action, record, data, restoring, rules)
			else:
				unfinished.append((action["path"], *_place(base, action, record, data, restoring)))
		except (CannotCopy, CannotCompare) as exc:
			raise TransferError(f"{action['path'] or 'base folder'}: {exc}") from None
	if waiting:
		raise TransferError(f"the package doesn't contain {sorted(waiting)[0]}")
	for path, handler, extra in unfinished:
		try:
			handler.finish(compare.locate(base, key(path)), extra)
		except (CannotCopy, CannotCompare) as exc:
			raise TransferError(f"{path or 'base folder'}: {exc}") from None
	for action in actions:
		if action["action"] == DELETE:
			continue
		obj = compare.locate(base, key(action["path"]))
		if action["action"] == ROLES:
			_change_roles(obj, action)
			continue
		for name, value in before.get(action["path"], {}).items():
			setattr(aq_base(obj), name, value)          # owner and local roles belong to this server
		if action["path"] in positions:
			aq_parent(aq_inner(obj)).moveObjectToPosition(obj.getId(), positions[action["path"]])
		if action.get("order"):
			_set_order(obj, action["order"])
		if mark_of(obj) != action["source"]:
			raise TransferError(f"{action['path'] or 'base folder'}: the copy is not equal to the original")
	return index


def _prepare(base, actions, backup, limit, connections):
	"""Nothing may have changed since check(); then save what will be replaced."""
	writer = package.Writer(backup, limit)
	index = []
	for action in actions:
		path, kind = action["path"], action["action"]
		parts = key(path)
		try:
			if kind == ADD:
				continue
			obj = compare.locate(base, parts, connections)
			if kind == ROLES:
				if fingerprint(handlers.local_roles(obj)) != action["dest"]:
					raise TransferError(f"the local roles of {path or 'base folder'} were changed meanwhile: compare again")
				continue
			present = mark_of(obj) if kind == UPDATE else tree_mark(obj, parts, connections)
			if present != action["dest"]:
				raise TransferError(f"{path or 'base folder'} was changed on the receiving server meanwhile: compare again")
			_check_lock(obj)
			for below, o, complete in ([(path, obj, False)] if kind == UPDATE else units(obj, parts, connections)):
				entry = {"path": below, "class": class_name(o), "type": str(o.meta_type).strip(), "source": mark_of(o)}
				if complete:
					entry["whole"] = True
				elif handlers.is_folder(o) and handlers.handler_for(o).ordered(o):
					entry["order"] = [str(i) for i in o.objectIds()]
				pack_object(writer, o, below, keep=True, adding=kind != UPDATE, complete=complete)
				index.append(entry)
		except compare.NotFound:
			raise TransferError(f"{path} was deleted on the receiving server meanwhile: compare again") from None
		except (CannotCopy, CannotCompare) as exc:
			raise TransferError(f"no backup of {path or 'base folder'} can be made: {exc}") from None
	writer.close()
	return index


# Attributes that tell Zope what an object is or who may use it: never taken from elsewhere.
RESERVED = frozenset((
	"REQUEST", "acl_users", "meta_type", "manage_options", "security", "zmi_icon", "isPrincipiaFolderish", "isAUserFolder", "_isAnSQLConnection",
))


def _valid_name(cls, name):
	if name in ("__ac_roles__", "__ac_local_roles_block__"):
		return True
	# a name ending in __roles__ would open a protected method to everyone
	return bool(name) and not name.startswith(("_p_", "_v_", "__", "aq_")) and not name.endswith("__") and name not in RESERVED and not callable(getattr(cls, name, None))


KEPT = ("_owner", "__ac_local_roles__")


def _drop_new_owner(obj, record):
	"""Zope gives whoever adds an object the local role Owner. That role goes, if the original has no Owner. Servers with older versions don't say whether it has."""
	if record.get("owner_role") is False:
		aq_base(obj).__dict__.pop("__ac_local_roles__", None)
		aq_base(obj)._p_changed = True


def _inside(obj):
	"""Every object in a folder that isn't in its place yet, at any depth."""
	if handlers.is_folder(obj):
		for name in obj.objectIds():
			item = aq_base(obj._getOb(name))
			yield item
			yield from _inside(item)


def _place_whole(base, action, record, data, restoring, rules):
	if record.get("class") != action["class"] or record.get("whole") is not True:
		raise CannotCopy("the package contains another type")
	parts = key(action["path"])
	obj = whole.load(data, whole_class(action["class"]), backup=restoring)
	if obj.getId() != parts[-1]:
		raise CannotCopy("the package contains an object with another id")
	owners = []
	if restoring:
		owners = [(item, item.__dict__["_owner"]) for item in _inside(obj) if "_owner" in item.__dict__]
	else:
		for item in (obj, *_inside(obj)):
			for name in KEPT:
				item.__dict__.pop(name, None)          # they name users of the other server
	container = compare.locate(base, parts[:-1])
	_check_id(container, parts[-1])
	container._setObject(parts[-1], obj)
	if restoring:
		_check_kept(container, record.get("kept"))
		_set_kept(container._getOb(parts[-1]), record.get("kept"))
		for item, owner in owners:          # adding it made them all acquire the owner
			item._owner = owner
		return
	_drop_new_owner(container._getOb(parts[-1]), record)
	for path, item in subtree(container._getOb(parts[-1]), parts, rules.connections):          # refuses users and what belongs to one server, whatever the sender says
		rules.check_type(class_name(item), str(getattr(item, "meta_type", "")).strip())


def _place(base, action, record, data, restoring):
	if record.get("class") != action["class"]:
		raise CannotCopy("the package contains another type")
	parts = key(action["path"])
	handler, cls = handlers.copy_handler(action["class"])
	state = {name: handler.unpack(value) for name, value in record["state"].items()}
	extra = handler.unpack(record.get("extra"))
	if not isinstance(extra, dict):
		raise CannotCopy("the package is damaged")
	if action["action"] == UPDATE:
		obj = compare.locate(base, parts)
	else:
		container = compare.locate(base, parts[:-1])
		_check_id(container, parts[-1])
		container._setObject(parts[-1], handler.create(cls, parts[-1]))
		obj = container._getOb(parts[-1])
	_check_security(obj, state)
	set_state(handler, cls, obj, state, adding=action["action"] != UPDATE)
	handler.rebuild(obj, extra, data)
	if restoring and action["action"] != UPDATE:          # an update didn't touch them: later changes stay
		_check_kept(container, record.get("kept"))
		_set_kept(obj, record.get("kept"))
	elif action["action"] != UPDATE:
		_drop_new_owner(obj, record)
	if hasattr(aq_base(obj), "ZCacheable_invalidate"):
		obj.ZCacheable_invalidate()
	if action["action"] == UPDATE:
		notify(ObjectModifiedEvent(obj))
	return handler, extra


def _check_kept(container, kept):
	"""Undoing gives local roles back, also one that was taken from the person who undoes. So it needs the same right as giving them by hand. Owner comes with every new object."""
	roles = decode(kept["__ac_local_roles__"]) if isinstance(kept, dict) and kept.get("__ac_local_roles__") else {}
	if isinstance(roles, dict) and any(set(names) - {"Owner"} for names in roles.values()) and not allowed("Change permissions", container):
		raise CannotCopy("undoing this gives local roles back, and your account may not change local roles there")


def _check_security(obj, state):
	"""Permission settings and proxy roles can be changed only by someone who could do so by hand."""
	present = aq_base(obj).__dict__
	names = {n for n in (*state, *present) if n.startswith("_") and n.endswith("_Permission") or n in ("__ac_roles__", "__ac_local_roles_block__")}
	if any(state.get(n) != present.get(n) for n in names) and not allowed("Change permissions", obj):
		raise CannotCopy("the account used on the receiving server may not change permission settings")
	before, after = (tuple(side.get("_proxy_roles") or ()) for side in (present, state))
	if before != after and not allowed("Change proxy roles", obj):
		raise CannotCopy("the account used on the receiving server may not change proxy roles")
	if before or after:
		# also when they stay the same: new code would run with them
		mine = getSecurityManager().getUser().getRolesInContext(obj)
		if "Manager" not in mine and not {*before, *after} <= {*mine, "Anonymous"}:
			raise CannotCopy("the account used on the receiving server doesn't have the proxy roles itself")


def set_state(handler, cls, obj, state, adding=False):
	base = aq_base(obj)
	kept = handler.kept(base, adding)
	for name in state:
		if not _valid_name(cls, name) or name in kept:
			raise CannotCopy(f"its attribute {name[:100]} is not allowed or collides with an object inside it")
	own = {p.get("id") for p in getattr(cls, "_properties", ())}
	for prop in state.get("_properties", ()):
		if not isinstance(prop, dict) or not isinstance(prop.get("id"), str) or not _valid_name(cls, prop["id"]) or prop["id"].startswith("_") and prop["id"] not in own:
			# a permission or proxy roles defined as a property could be changed by anyone who may change properties
			raise CannotCopy("its list of properties is not valid")
	base._p_activate()
	for name in list(base.__dict__):
		if name.startswith("_v_") or name not in kept and name not in state:
			if not adding and not name.startswith("_v_") and not _valid_name(cls, name):
				raise CannotCopy(f"its attribute {name[:100]} exists only on the receiving server, and may protect it: remove it there by hand if it isn't needed")
			delattr(base, name)
	for name, value in state.items():
		setattr(base, name, base if value is ITSELF else value)


def _set_kept(obj, kept):
	base = aq_base(obj)
	for name in KEPT:
		if isinstance(kept, dict) and name in kept:
			setattr(base, name, decode(kept[name]))
		elif isinstance(kept, dict) and name == "__ac_local_roles__" and name in base.__dict__:
			delattr(base, name)          # it had none; Zope has just added one


def _set_order(obj, wanted):
	"""Ids that both sides have in the order of the source; the others stay behind them."""
	present = {str(i): None for i in obj.objectIds()}
	known = list(dict.fromkeys(i for i in wanted if i in present))
	if known != [i for i in present if i in set(known)]:
		obj.moveObjectsToTop(known)


# Showing what arrived

MAX_SHOWN = 300                # objects
MAX_LINES = 3000               # lines of text in all


def incoming(base, actions, stream, connections=False):
	"""Rows {"action", "items"} for the person who approves: what the package would change. Nothing is changed.
	items: [{"label", "lines" (a diff) or "value"}]. Values that may be secret are only named."""
	records = {}
	wanted = {a["path"] for a in actions[:MAX_SHOWN] if a["action"] not in (DELETE, ROLES)}          # these have no content, whatever the package says
	for record, data in package.read(stream):
		if record["path"] in wanted:
			records[record["path"]] = record, data.seek(0, 2)
	rows, left = [], MAX_LINES
	for action in actions[:MAX_SHOWN]:
		record, size = records.get(action["path"], (None, 0))
		items = [{"label": f"local roles of {user}", "lines": [], "value": ", ".join(names)} for user, names in sorted(action.get("remove", {}).items())]
		if record is not None:
			try:
				items = _incoming_items(base, action, record, size, connections)
			except (CannotCopy, CannotCompare, compare.NotFound) as exc:
				items = [{"label": "problem", "lines": [], "value": str(exc)}]
			except ConflictError:
				raise
			except Exception:
				LOG.exception("what arrived for %s can't be shown", action["path"])
				items = [{"label": "problem", "lines": [], "value": "its content is damaged and can't be shown: refuse this transfer"}]
		for item in items:
			if len(item["lines"]) > left:
				item["lines"] = [*item["lines"][:left], {"kind": "place", "text": "… more lines are not shown"}]
			left = max(0, left - len(item["lines"]))
		rows.append({"action": action, "items": items})
	return rows


def _incoming_items(base, action, record, size, connections):
	if action.get("whole"):
		return [{"label": "complete copy", "lines": [], "value": f"{size} bytes, exactly as stored on the other server. Its content can't be shown here"}]
	handler, _ = handlers.copy_handler(action["class"])
	present, present_extra, present_size = {}, {}, 0
	if action["action"] == UPDATE:
		obj = compare.locate(base, key(action["path"]), connections)
		present, present_extra, present_size = handler.pack(obj), encode(handler.pack_extra(obj)), handler.data(aq_base(obj))[0]
	names = handlers.permission_names()
	items = []
	for name in sorted(set(record["state"]) | set(present)):
		raw, before = record["state"].get(name), present.get(name)
		if raw == before:
			continue
		if name == "_properties":
			items.append({"label": "list of properties", "lines": [], "value": source.visible(", ".join(f"{p.get('id')} ({p.get('type', 'string')})" for p in handler.unpack(raw) or ()))})
			continue
		label = f"permission {names[name]}" if name in names else "proxy roles" if name == "_proxy_roles" else handler.labels.get(name, name)
		value, old = handler.unpack(raw), handler.unpack(before)
		if label in handler.text and isinstance(value, str):
			items.append({"label": label, "lines": source.line_diff(value, old if isinstance(old, str) else ""), "value": ""})
		elif value in (None, "", (), [], {}) and old in (None, "", (), [], {}):
			continue
		else:
			items.append({"label": label, "lines": [], "value": "(not shown)" if handler.secret(label) and name not in names else _brief(value)})
	if record.get("extra") != present_extra and decode(record.get("extra")):
		items.append({"label": handler.extra_label, "lines": [], "value": source.visible(handler.say_extra(decode(record["extra"])))})
	if size or present_size:
		items.append({"label": "data", "lines": [], "value": f"{size} bytes"})
	return items


def _brief(value):
	text = source.visible(", ".join(str(v) for v in value) if isinstance(value, (list, tuple)) else str(value))
	return text if len(text) <= 300 else text[:300] + "…"


# Restoring

def build_restore(base, actions, index):
	"""The actions that undo a transfer, from its own actions and the index of its backup."""
	result = []
	records = {e["path"]: e for e in index}
	gone = set()                 # roots whose whole content is in the backup
	for action in actions:
		path, kind = action["path"], action["action"]
		if any(p in gone for p in above(path)):
			continue
		present = None
		try:
			present = compare.locate(base, key(path))
		except compare.NotFound:
			pass
		if kind == ROLES:
			if present is not None:
				undone = {"give": dict(action["remove"])} if "remove" in action else {"remove": dict(action["give"])}
				result.append({"path": path, "action": ROLES, "conflict": False, **undone})
			continue
		if kind == ADD:
			if present is not None and not any(a["action"] == DELETE and a["path"] in above(path) for a in result):
				result.append({"path": path, "action": DELETE, "conflict": _differs(present, action)})
			continue
		entry = records[path]
		if kind == UPDATE:
			if present is None:
				result.append({**entry, "action": ADD, "conflict": False})
			elif class_name(present) != entry["class"]:
				result.append({**entry, "action": SWAP, "conflict": True})
			elif _mark_or_none(present) != entry["source"] or entry.get("order"):
				result.append({**entry, "action": UPDATE, "conflict": _differs(present, action)})
			continue
		gone.add(path)
		result.append({**entry, "action": ADD if present is None else SWAP, "conflict": present is not None and _differs(present, action)})
		result += [{**e, "action": ADD, "conflict": False} for p, e in records.items() if path in above(p)]
	return sorted(result, key=lambda a: key(a["path"]))


def _mark_or_none(obj):
	try:
		return mark_of(obj)
	except CannotCompare:
		return None


def _differs(obj, action):
	"""Changed since the transfer that is being undone?"""
	return _mark_or_none(obj) != action.get("source")
