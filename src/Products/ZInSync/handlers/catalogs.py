"""Handlers for ZCatalog and the lexicon of its text indexes (DESIGN.md, section 3.7).

A catalog is copied and compared without its entries: they point to objects of one server.
"""

from importlib import import_module

from AccessControl import getSecurityManager
from Acquisition import aq_base
from Acquisition import aq_inner
from Acquisition import aq_parent

from Products.ZInSync.content import class_name
from Products.ZInSync.content import clean_state
from Products.ZInSync.content import plain
from Products.ZInSync.handlers import TypeHandler
from Products.ZInSync.wire import CannotCopy
from Products.ZInSync.wire import encode

_PLUGINS = "Products.PluginIndexes"
INDEXES = {f"{_PLUGINS}.{name}.{name}.{name}" for name in (
	"FieldIndex", "KeywordIndex", "TopicIndex", "DateIndex", "DateRangeIndex", "PathIndex", "BooleanIndex", "UUIDIndex", "CompositeIndex",
)} | {"Products.ZCTextIndex.ZCTextIndex.ZCTextIndex"}
# what an index makes from the entries; everything else is a setting
ENTRIES = frozenset((
	"id", "_index", "_unindex", "_length", "_counter", "_index_length", "_index_value", "_always", "_since_only", "_until_only", "_since", "_until", "_depth", "index", "_index_factory",
))
FILTERS, COMPONENTS = "filteredSets", "_components"
LISTS = {FILTERS: "filtered sets", COMPONENTS: "components"}          # made of objects: compared and copied as lists of their values
_NONE = object()


def known(index):
	return class_name(index) in INDEXES


def settings(index):
	"""{name: value} of everything that makes up an index except its entries."""
	base = aq_base(index)
	result = {}
	for name, value in clean_state(base.__getstate__()).items():
		if name in ENTRIES or value is None or getattr(type(base), name, _NONE) == value:
			continue
		if name == FILTERS:
			value = [[str(id), str(item.meta_type), str(item.expr)] for id, item in value.items()]
		elif name == COMPONENTS:
			value = [[str(item.id), str(item.meta_type), [str(a) for a in item.attributes]] for _, item in value.items()]
		result[name] = value
	return result


def _strings(value):
	return isinstance(value, list) and all(isinstance(v, str) for v in value)


NOT_SETTINGS = frozenset(("REQUEST", "acl_users", "isAUserFolder", "isPrincipiaFolderish", "manage_options", "meta_type", "security", "zmi_icon"))


def new_index(name, kind, values, catalog):
	"""A new, empty index. The values come from another server: each is checked, and the index is made by its own constructor."""
	if kind not in INDEXES or not isinstance(values, dict) or not name or name != name.strip() or name.startswith("_"):
		raise CannotCopy(f"its index {str(name)[:100]} can't be made")
	module, _, attribute = kind.rpartition(".")
	try:
		cls = getattr(import_module(module), attribute)
	except (ImportError, AttributeError):
		raise CannotCopy(f"its index {name}: the product of this index is not installed on the receiving server") from None
	values = dict(values)
	try:
		if attribute == "DateRangeIndex":
			index = cls(name, values.get("_since_field"), values.get("_until_field"))
		elif attribute == "CompositeIndex":
			parts = values.pop(COMPONENTS, [])
			if not all(isinstance(p, list) and len(p) == 3 and _strings(p[:2]) and _strings(p[2]) for p in parts):
				raise ValueError
			index = cls(name, extra=[{"id": id, "meta_type": meta_type, "attributes": list(attributes)} for id, meta_type, attributes in parts])
		elif attribute == "ZCTextIndex":
			lexicon = values.get("lexicon_id")
			if not isinstance(lexicon, str) or lexicon not in catalog.objectIds():
				raise CannotCopy(f"its index {name} needs the lexicon {str(lexicon)[:100]}, which isn't in the catalog there: copy it too")
			index = cls(name, extra=_Extra(values), caller=catalog)
		else:
			index = cls(name)
			if attribute == "TopicIndex":
				for part in values.pop(FILTERS, []):
					if len(part) != 3 or not _strings(part):
						raise ValueError
					index.addFilteredSet(*part)
		for key, value in values.items():
			if not isinstance(key, str) or key in NOT_SETTINGS or key in ENTRIES or key in LISTS or key.startswith(("__", "_p_", "_v_", "aq_")) or key.endswith(("__", "_Permission")) or callable(getattr(cls, key, None)):
				raise ValueError
			setattr(index, key, value)
	except CannotCopy:
		raise
	except Exception as exc:
		raise CannotCopy(f"its index {name} can't be made from the received settings ({type(exc).__name__})") from None
	return index


class _Extra:
	"""What the constructor of a ZCTextIndex reads."""

	def __init__(self, values):
		self.doc_attr, self.index_type, self.lexicon_id = str(values.get("_fieldname", "")), values.get("_index_type"), values.get("lexicon_id")


class CatalogHandler(TypeHandler):
	classes = ("Products.ZCatalog.ZCatalog.ZCatalog",)
	labels = {"title": "title", "threshold": "subtransaction threshold", "long_query_time": "long query time"}
	own = ("_catalog",)          # so a backup of a deleted catalog is complete, with its entries
	folder = True
	extra_label = "indexes and columns"
	change_permission = add_permission = "Manage ZCatalogIndex Entries"
	advice = (
		"the entries of a catalog are not copied. Fill it there afterwards: a new catalog with the tab Find Objects, one that has entries with Update Catalog in its tab Advanced"
	)

	def partly(self, obj):
		unknown = sorted(name for name, index in aq_base(obj)._catalog.indexes.items() if not known(index))
		return f"its index {unknown[0]} is of a type that ZInSync doesn't know: only a complete copy is possible" if unknown else ""

	def secret(self, label):
		return not label.startswith("index ") and super().secret(label)

	def extra(self, obj, state):
		catalog = obj._catalog
		result = {"columns": sorted(str(n) for n in catalog.names)}
		for name, index in catalog.indexes.items():
			values = settings(index) if known(index) else {"stored values": plain(index, obj)}
			result[f"index {name}"] = [str(index.meta_type), {LISTS.get(k, k): plain(v) for k, v in values.items()}]
		return result

	def pack_extra(self, obj):
		reason = self.partly(obj)
		if reason:
			raise CannotCopy(reason)
		catalog = aq_base(obj)._catalog
		return {"columns": [str(n) for n in catalog.names], "indexes": {str(name): [class_name(index), settings(index)] for name, index in catalog.indexes.items()}}

	def say_extra(self, extra):
		indexes = ", ".join(f"{name} ({kind.rpartition('.')[2]})" for name, (kind, _) in sorted(extra["indexes"].items()))
		filters = "".join(f"; filter {part[0]} of the index {name} (code): {part[2]}" for name, (_, values) in sorted(extra["indexes"].items()) for part in values.get(FILTERS, ()))
		return f"indexes: {indexes or 'none'}; columns: {', '.join(extra['columns']) or 'none'}{filters}"

	def finish(self, obj, extra):
		"""Only what differs is made anew, so that the other indexes keep their entries. Done last: a text index needs its lexicon, which arrives after the catalog."""
		columns, indexes = extra.get("columns"), extra.get("indexes")
		if not _strings(columns) or not isinstance(indexes, dict) or not all(isinstance(v, list) and len(v) == 2 for v in indexes.values()):
			raise CannotCopy("its list of indexes and columns is damaged")
		catalog = obj._catalog
		present = {name: [class_name(index), settings(index)] if known(index) else None for name, index in catalog.indexes.items()}
		for name in present:
			if encode(present[name]) != encode(indexes.get(name)):
				catalog.delIndex(name)
		for name, (kind, values) in indexes.items():
			if name not in catalog.indexes:
				if isinstance(values, dict) and values.get(FILTERS) and "Manager" not in getSecurityManager().getUser().getRolesInContext(obj):
					# Zope runs these expressions without its usual protection
					raise CannotCopy(f"its index {name} has filters, which are code: only a Manager may bring them")
				catalog.addIndex(name, new_index(name, kind, values, obj))
		for name in [n for n in catalog.names if n not in columns]:
			catalog.delColumn(name)
		for name in columns:
			if name not in catalog.names:
				try:
					catalog.addColumn(name)
				except Exception:
					raise CannotCopy(f"its column {name[:100]} can't be made") from None


_ELEMENTS = "Products.ZCTextIndex"


class LexiconHandler(TypeHandler):
	classes = (f"{_ELEMENTS}.ZCTextIndex.PLexicon",)
	labels = {"title": "title", "_pipeline": "steps"}
	own = ("length", "_wid_length_based", "_wids", "_words")          # the words found in the entries
	inner = tuple(f"{_ELEMENTS}.{name}" for name in (
		"Lexicon.Splitter", "Lexicon.CaseNormalizer", "Lexicon.StopWordRemover", "Lexicon.StopWordAndSingleCharRemover", "HTMLSplitter.HTMLWordSplitter",
	))
	change_permission = "Manage Vocabulary"
	advice = "the words of a lexicon are not copied. Afterwards use Update Catalog in the tab Advanced of the catalog it belongs to"

	def finish(self, obj, extra):
		"""A text index holds its lexicon itself. One that held a previous lexicon with this id starts anew with this one."""
		catalog = getattr(aq_base(aq_parent(aq_inner(obj))), "_catalog", None)
		for name, index in getattr(catalog, "indexes", {}).items():
			if getattr(aq_base(index), "lexicon_id", None) == obj.getId() and known(index) and aq_base(index.index._lexicon) is not aq_base(obj):
				index._v_lexicon = aq_base(obj)
				index.index = index._index_factory(aq_base(obj))


HANDLERS = (CatalogHandler, LexiconHandler)
