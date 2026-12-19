"""The details of one object for the Differences page (DESIGN.md, section 3.5)."""

import difflib
import hashlib
import re
import time
from collections import Counter

from Products.ZInSync import compare
from Products.ZInSync import signing
from Products.ZInSync import handlers
from Products.ZInSync.content import CannotCompare
from Products.ZInSync.content import Digest
from Products.ZInSync.content import feed

MAX_TEXT = 1024 * 1024
MAX_VALUE = 2000
MAX_DIFF_LINES = 5000
MAX_PAIRS = 5000000            # equal pairs of lines in two texts; more make the search for differences very slow
SECONDS = 3.0                  # for that search
INVISIBLE = re.compile("[\u200b\u200e\u200f\u202a-\u202e\u2060\u2066-\u2069\ufeff]")          # hidden, or turning the writing direction: code could look like something else


def readable(value):
	if isinstance(value, Digest):
		return f"{value.size} bytes, SHA-256 {value.sha256[:16]}…"
	if value is None:
		return "none"
	if isinstance(value, str):
		return value
	if isinstance(value, bytes):
		return f"{len(value)} bytes"
	if isinstance(value, list):
		if len(value) == 3 and value[0] == "DateTime":
			from DateTime import DateTime
			return f"{DateTime(value[1] / 1_000_000.0, value[2] or 'UTC').ISO8601()}"
		return ", ".join(readable(v) for v in value)
	if isinstance(value, dict):
		return ", ".join(f"{k}: {readable(value[k])}" for k in sorted(value))
	return str(value)


def kind_of(value):
	"""A word for the type of a plain value."""
	for types, word in (((type(None),), "nothing"), ((bool,), "yes or no"), ((int,), "number"), ((float,), "decimal number"), ((str,), "text"), ((bytes, Digest), "bytes"), ((list, dict), "list of values")):
		if isinstance(value, types):
			return word
	return ""


def _digest(key, value):
	sha = hashlib.sha256()
	feed(sha, value)
	return signing.hide(key, sha.digest())


def details(base, path, key, connections=False):
	"""{"items": {label: {"digest", and "text" or "value" where it may be shown}}, "type", "problem"}."""
	obj = compare.locate(base, compare.split_path(path), connections)
	if not compare.may_read(obj):
		return {"denied": True}
	result = {"type": str(getattr(obj, "meta_type", "")).strip(), "items": {}, "modified": compare.modified(obj)}
	reason = handlers.excluded(obj, connections)
	if reason:
		result["problem"] = reason
		return result
	try:
		content, exact = handlers.describe(obj)
	except CannotCompare as exc:
		result["problem"] = str(exc)
		return result
	handler = handlers.handler_for(obj)
	texts = handler.text
	for label, value in content.items():
		item = result["items"][label] = {"digest": _digest(key, value)}
		if not exact:
			item["hidden"] = "this type has no handler, so its values are not shown. Make one in the Handlers tab"
		elif handler.secret(label):
			item["hidden"] = "the name suggests a secret, so the value is not shown"
		elif label in texts and isinstance(value, str):
			if len(value) <= MAX_TEXT:
				item["text"] = value
			else:
				item["hidden"] = "too long to show"
		else:
			item["kind"] = kind_of(value)
			if label.startswith("property ") and isinstance(value, list) and len(value) == 3:
				item["kind"] = kind_of(value[1])
				value = f"{readable(value[1])} ({value[0]})"
			text = readable(value)
			item["value"] = text if len(text) <= MAX_VALUE else text[:MAX_VALUE] + "…"
	if handlers.is_folder(obj) and handlers.handler_for(obj).ordered(obj):
		ids = [str(i) for i in obj.objectIds()]
		result["order"] = ids[:MAX_DIFF_LINES]
	result["roles"] = {user: ", ".join(names) for user, names in handlers.local_roles(obj).items()}
	return result


def visible(text):
	return INVISIBLE.sub(lambda found: f"[U+{ord(found.group()):04X}]", text)


class _TooSlow(Exception):
	pass


class _Matcher(difflib.SequenceMatcher):
	"""Gives up after some seconds: texts can be made so that the search takes hours."""

	def __init__(self, a, b):
		often = len(b) // 100 + 1 if len(b) >= 200 else len(b)          # more frequent lines are left out of the search
		in_a = Counter(a)
		if sum(in_a[line] * n for line, n in Counter(b).items() if n <= often) > MAX_PAIRS:
			raise _TooSlow
		self.until = time.monotonic() + SECONDS
		super().__init__(None, a, b)

	def find_longest_match(self, *args):
		if time.monotonic() > self.until:
			raise _TooSlow
		return super().find_longest_match(*args)


def _range(start, stop):
	count = stop - start
	return f"{start + (1 if count else 0)}" + ("" if count == 1 else f",{count}")


def _diff_rows(a, b):
	try:
		groups = list(_Matcher(a, b).get_grouped_opcodes(3))
	except _TooSlow:
		yield "place", "too different to be shown side by side: first the whole text here, then the whole text there"
		yield from (("here", line) for line in b)
		yield from (("there", line) for line in a)
		return
	for group in groups:
		yield "place", f"@@ -{_range(group[0][1], group[-1][2])} +{_range(group[0][3], group[-1][4])} @@"
		for tag, i, j, k, l in group:
			if tag == "equal":
				yield from (("both", line) for line in a[i:j])
			else:
				yield from (("there", line) for line in a[i:j])
				yield from (("here", line) for line in b[k:l])


def line_diff(here, there):
	"""Rows {"kind", "text"}: lines only there, only here, around them ("both"), and where they are ("place")."""
	rows = []
	for kind, text in _diff_rows(there.splitlines(), here.splitlines()):
		if len(rows) >= MAX_DIFF_LINES:
			rows.append({"kind": "place", "text": "… more differences are not shown"})
			break
		rows.append({"kind": kind, "text": visible(text)})
	return rows


def differences(here, there):
	"""Rows for the Differences page: one per label that isn't equal on both sides."""
	rows = []
	mine, theirs = here.get("items", {}), there.get("items", {})
	for label in sorted(set(mine) | set(theirs)):
		a, b = mine.get(label), theirs.get(label)
		if a and b and a["digest"] == b["digest"]:
			continue
		row = {"label": label, "lines": [], "note": "", "here": _shown(a), "there": _shown(b)}
		if (a and "text" in a or not a) and (b and "text" in b or not b) and (a or b):
			row["lines"] = line_diff((a or {}).get("text", ""), (b or {}).get("text", ""))
			row["here"] = row["there"] = ""
			if not row["lines"]:
				row["note"] = "only the line endings or the end of the text differ"
		elif (a or {}).get("hidden") or (b or {}).get("hidden"):
			row["note"] = (a or {}).get("hidden") or (b or {}).get("hidden")
		elif a and b and row["here"] == row["there"]:
			row["note"] = _look_alike(a, b)
		rows.append(row)
	if "order" in here and "order" in there:
		common = set(here["order"]) & set(there["order"])
		a, b = ([i for i in side["order"] if i in common] for side in (here, there))
		if a != b:
			rows.append({"label": "order of the contents", "lines": [], "note": "", "here": ", ".join(a), "there": ", ".join(b)})
	return rows


def _look_alike(a, b):
	"""Why two values that differ look the same on the page."""
	mine, theirs = a.get("kind"), b.get("kind")
	if mine and theirs and mine != theirs:
		return f"the same value, but stored as another type: {mine} here, {theirs} there"
	if a.get("value", "").endswith("…") and len(a["value"]) > MAX_VALUE:
		return "the difference is in a part that is too long to show"
	return "both look the same, but they are stored differently"


def _shown(item):
	if item is None:
		return "(not set)"
	if "hidden" in item:
		return "(not shown)"
	return visible(item.get("value", ""))


def role_differences(here, there):
	a, b = here.get("roles", {}), there.get("roles", {})
	return [{"user": user, "here": a.get(user, "(none)"), "there": b.get(user, "(none)")}
		for user in sorted(set(a) | set(b)) if a.get(user) != b.get(user)]


def clean(raw):
	"""Details received from another server, reduced to the fields and types expected."""
	result = {"items": {}, "type": str(raw.get("type", ""))[:200], "denied": raw.get("denied") is True}
	if raw.get("problem"):
		result["problem"] = str(raw["problem"])[:500]
	items = raw.get("items")
	for label, item in (items.items() if isinstance(items, dict) else ()):
		if isinstance(item, dict):
			kept = {name: item[name] for name in ("digest", "text", "value", "hidden", "kind") if isinstance(item.get(name), str)}
			result["items"][label] = {"digest": "", **kept}
	if isinstance(raw.get("order"), list):
		result["order"] = [i for i in raw["order"] if isinstance(i, str)]
	roles = raw.get("roles")
	result["roles"] = {str(k): str(v) for k, v in roles.items()} if isinstance(roles, dict) else {}
	stamp = raw.get("modified")
	result["modified"] = float(stamp) if isinstance(stamp, (int, float)) and 0 <= stamp < 1e11 else 0.0
	return result
