"""Listing the objects below a path with their fingerprints, and deciding the status of each (DESIGN.md, 3.2)."""

import time

from AccessControl import getSecurityManager
from AccessControl.Permissions import view_management_screens
from Acquisition import aq_base

from Products.ZInSync import handlers
from Products.ZInSync.content import CannotCompare
from Products.ZInSync.content import class_name
from Products.ZInSync.content import fingerprint

SAME = "same"
CHANGED_HERE = "changed-here"
CHANGED_THERE = "changed-there"
CONFLICT = "conflict"
DIFFERENT = "different"
ONLY_HERE = "only-here"
ONLY_THERE = "only-there"
OTHER_TYPE = "other-type"
UNKNOWN = "unknown"
NO_ACCESS = "no-access"
NOT_COMPARED = "not-compared"

STATUS = {
	CONFLICT: ("Changed on both sides", "Both sides changed since they were last equal."),
	CHANGED_HERE: ("Changed here", "Only this server's object changed since they were last equal."),
	CHANGED_THERE: ("Changed there", "Only the other server's object changed since they were last equal."),
	DIFFERENT: ("Different", "Not equal. These two have never been seen equal, so it isn't known which side changed."),
	OTHER_TYPE: ("Other type", "The same id, but a different type of object."),
	ONLY_HERE: ("Only here", "Doesn't exist on the other server."),
	ONLY_THERE: ("Only there", "Doesn't exist on this server."),
	UNKNOWN: ("Unknown", "This type can't be compared reliably."),
	NO_ACCESS: ("No access", "One side may not read this object."),
	NOT_COMPARED: ("Not compared", "Belongs to one server."),
	SAME: ("Same", "Equal content."),
}
STATUS_ORDER = tuple(STATUS)


class NotFound(Exception):
	pass


def split_path(path):
	"""Path below the base as a tuple of ids. ValueError for anything that isn't a plain path."""
	if not isinstance(path, str) or len(path) > 4000:
		raise ValueError("not a path")
	parts = tuple(p for p in path.split("/") if p)
	for part in parts:
		if part in (".", "..") or any(ord(c) < 32 for c in part):
			raise ValueError("not a path")
	return parts


def child(obj, name):
	"""A real sub-object, never an acquired one. NotFound otherwise."""
	if not handlers.is_folder(obj):
		raise NotFound(name)
	base = aq_base(obj)
	has = getattr(base, "has_key", None)
	if not (has(name) if has is not None else name in base.objectIds()):
		raise NotFound(name)
	return obj._getOb(name)


def locate(base, parts, connections=False):
	obj = base
	for part in parts:
		if obj is not base and handlers.excluded(obj, connections):
			raise NotFound(part)            # nothing inside a user folder, for example, can be named
		obj = child(obj, part)
	return obj


def may_read(obj):
	return bool(getSecurityManager().checkPermission(view_management_screens, obj))


def modified(obj):
	try:
		return float(aq_base(obj)._p_mtime or 0)
	except (AttributeError, TypeError):
		return 0.0


def entry_of(obj, parts, connections=False):
	"""What the other side needs to know about one object."""
	entry = {"path": "/".join(parts), "type": str(getattr(aq_base(obj), "meta_type", "")).strip(), "modified": modified(obj)}
	if not may_read(obj):
		return {"path": entry["path"], "denied": True}
	reason = handlers.excluded(obj, connections)
	if reason:
		entry["excluded"] = reason
		return entry
	entry["class"] = class_name(obj)
	entry["folder"] = handlers.is_folder(obj)
	try:
		content, exact = handlers.describe(obj)
		entry["fingerprint"] = handlers.object_fingerprint(obj, content)
		entry["exact"] = exact
		handler = handlers.handler_for(obj)
		if not exact and handler.partly(obj):
			entry["why"] = handler.partly(obj)
		missing = handler.left_out(obj)
		if missing:
			entry["left_out"] = ", ".join(missing)
	except CannotCompare as exc:
		entry["problem"] = str(exc)
	if entry["folder"] and handlers.handler_for(obj).ordered(obj):
		entry["order"] = [str(i) for i in obj.objectIds()]
	roles = handlers.local_roles(obj)
	if roles:
		entry["roles"] = fingerprint(roles)
	return entry


def walk(obj, parts, recursive, after=None, top=True, connections=False):
	"""Entries of obj and what is below it, sorted by path. after: continue behind this path (a tuple)."""
	depth = len(parts)
	passed = after is not None and after >= parts
	if not passed:
		yield entry_of(obj, parts, connections)
	if not (top or recursive):
		return
	if handlers.excluded(obj, connections) or not may_read(obj) or not handlers.is_folder(obj):
		return
	inside = after is not None and after[:depth] == parts and len(after) > depth
	for name in sorted(str(i) for i in obj.objectIds()):
		if inside and name < after[depth]:
			continue
		below = parts + (name,)
		yield from walk(obj._getOb(name), below, recursive, after if inside and name == after[depth] else None, False, connections)
		# release what was loaded only for this comparison
	if aq_base(obj)._p_changed is False and not top:
		aq_base(obj)._p_deactivate()


def listing(base, path, recursive, after=None, limit=500, seconds=8.0, connections=False):
	"""One page of entries: {"entries": [...], "next": path to continue after, or None}."""
	parts = split_path(path)
	obj = locate(base, parts, connections)
	start = time.monotonic()
	entries = []
	for entry in walk(obj, parts, recursive, split_path(after) if after is not None else None, connections=connections):
		entries.append(entry)
		if len(entries) >= limit or time.monotonic() - start > seconds:
			return {"entries": entries, "next": entry["path"]}
	return {"entries": entries, "next": None}


def _order_differs(here, there):
	"""Compare only what both sides have: an added object is reported on its own."""
	a, b = here.get("order"), there.get("order")
	if a is None or b is None:
		return False
	common = set(a) & set(b)
	return [i for i in a if i in common] != [i for i in b if i in common]


def status_of(here, there, baseline=None):
	"""(status, note) of one path. here and there are entries or None; baseline is the fingerprint when last equal."""
	if here is None or there is None:
		entry = there if here is None else here
		if entry.get("denied"):
			return NO_ACCESS, "here" if here else "on the other server"
		if entry.get("excluded"):
			return NOT_COMPARED, entry["excluded"]
		note = "existed on both sides before" if baseline else ""
		return (ONLY_THERE if here is None else ONLY_HERE), note
	if here.get("denied") or there.get("denied"):
		return NO_ACCESS, "here" if here.get("denied") else "on the other server"
	if here.get("excluded") or there.get("excluded"):
		return NOT_COMPARED, here.get("excluded") or there.get("excluded")
	if here["class"] != there["class"]:
		return OTHER_TYPE, f"{here['type']} here, {there['type']} there"
	for entry, side in ((here, "here"), (there, "on the other server")):
		if entry.get("problem"):
			return UNKNOWN, f"{side}: {entry['problem']}"
	notes = []
	if here.get("roles") != there.get("roles"):
		notes.append("local roles differ")
	if not handlers.same_method(here["fingerprint"], there["fingerprint"]):
		return UNKNOWN, "the two servers have different handlers for this type: send yours in the Handlers tab, or install the same version of its product on both"
	if baseline is not None and not handlers.same_method(baseline, here["fingerprint"]):
		baseline = None             # seen equal before the handler was changed
	missing = sorted({*filter(None, here.get("left_out", "").split(", ")), *filter(None, there.get("left_out", "").split(", "))})
	if missing:
		notes.append(f"not compared, because it can't be copied: {', '.join(missing)}")
	equal = here["fingerprint"] == there["fingerprint"]
	reordered = _order_differs(here, there)
	if reordered:
		notes.insert(0, "order of the contents differs")
	note = "; ".join(notes)
	if equal:
		return (DIFFERENT if reordered else SAME), note
	if not (here.get("exact") and there.get("exact")):
		return UNKNOWN, "not equal. " + (here.get("why") or there.get("why") or "There is no handler for this type: make one in the Handlers tab")
	if baseline is None:
		return DIFFERENT, note
	if here["fingerprint"] == baseline:
		return CHANGED_THERE, note
	if there["fingerprint"] == baseline:
		return CHANGED_HERE, note
	return CONFLICT, note


def compare(here, there, baselines):
	"""Rows for two lists of entries, sorted by path. Below an object that exists on one side only, nothing is repeated."""
	a = {e["path"]: e for e in here}
	b = {e["path"]: e for e in there}
	rows = []
	covered = None
	for path in sorted(set(a) | set(b), key=lambda p: tuple(p.split("/")) if p else ()):
		if covered is not None and path.startswith(covered + "/"):
			rows[-1]["inside"] += 1
			continue
		covered = None
		x, y = a.get(path), b.get(path)
		status, note = status_of(x, y, baselines.get(path))
		rows.append({"path": path, "here": x, "there": y, "status": status, "note": note, "inside": 0})
		if status in (ONLY_HERE, ONLY_THERE, OTHER_TYPE) and path:
			covered = path
	return rows
