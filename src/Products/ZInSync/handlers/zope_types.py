"""Handlers for the object types that come with Zope and its usual add-ons."""

from Products.ZInSync.content import CHUNK
from Products.ZInSync.content import Digest
from Products.ZInSync.content import digest_bytes
from Products.ZInSync.content import plain
from Products.ZInSync.handlers import TypeHandler
from Products.ZInSync.wire import CannotCopy


class FolderHandler(TypeHandler):
	classes = ("OFS.Folder.Folder",)
	labels = {"title": "title"}
	folder = True


class OrderedFolderHandler(FolderHandler):
	classes = ("OFS.OrderedFolder.OrderedFolder",)

	def ordered(self, obj):
		return True


class BTreeFolderHandler(FolderHandler):
	classes = ("Products.BTreeFolder2.BTreeFolder2.BTreeFolder2",)
	ignored = ("_tree", "_count", "_mt_index")


class DTMLHandler(TypeHandler):
	classes = ("OFS.DTMLMethod.DTMLMethod",)
	labels = {"title": "title", "raw": "source", "_vars": "default variables"}
	ignored = ("globals", "encoding")
	text = ("source",)
	change_permission = "Change DTML Methods"

	def create(self, cls, id):
		return cls("", __name__=id)

	def extra(self, obj, state):
		if not state.get("_vars"):
			state.pop("_vars", None)
		return {}


class DTMLDocumentHandler(DTMLHandler):
	classes = ("OFS.DTMLDocument.DTMLDocument",)
	change_permission = "Change DTML Documents"


class PythonScriptHandler(TypeHandler):
	classes = ("Products.PythonScripts.PythonScript.PythonScript",)
	labels = {"title": "title", "_body": "source", "_params": "parameters"}
	ignored = (
		"_code", "__code__", "__defaults__", "Python_magic", "Script_magic", "errors", "warnings", "_bind_names",
	)
	text = ("source",)
	change_permission = "Change Python Scripts"

	def pack_extra(self, obj):
		return dict(obj.getBindingAssignments().getAssignedNames())

	def rebuild(self, obj, extra, data):
		"""Compiled here from its source, with Zope's restrictions. Compiled code is never accepted from elsewhere."""
		if not all(isinstance(v, str) for v in extra.values()):
			raise CannotCopy("its bindings are damaged")
		obj.ZBindings_edit(extra)
		obj._makeFunction()

	def extra(self, obj, state):
		return {"bindings": plain(dict(obj.getBindingAssignments().getAssignedNames()))}


class PageTemplateHandler(TypeHandler):
	classes = ("Products.PageTemplates.ZopePageTemplate.ZopePageTemplate",)
	labels = {"title": "title", "_text": "source", "content_type": "content type", "expand": "expand macros"}
	ignored = ("_bind_names", "output_encoding")
	text = ("source",)
	change_permission = "Change Page Templates"


class FileHandler(TypeHandler):
	classes = ("OFS.Image.File", "OFS.Image.Image")
	labels = {
		"title": "title", "content_type": "content type", "precondition": "precondition", "alt": "alternative text",
		"width": "width", "height": "height",
	}
	ignored = ("size", "data")
	change_permission = "Change Images and Files"

	def create(self, cls, id):
		return cls(id, "", b"")

	def data(self, obj):
		data = obj.data
		if isinstance(data, str):
			data = data.encode("utf-8", "surrogateescape")
		if isinstance(data, bytes):
			return len(data), (data,)
		return Digest.of_chunks(self._chunks(data)).size, self._chunks(data)

	def rebuild(self, obj, extra, data):
		obj.data, obj.size = obj._read_data(data)

	def extra(self, obj, state):
		data = obj.data
		if isinstance(data, str):
			data = data.encode("utf-8", "surrogateescape")
		if isinstance(data, bytes):
			return {"data": digest_bytes(data)}
		return {"data": Digest.of_chunks(self._chunks(data))}

	def _chunks(self, data):
		"""A large file is a chain of pieces. Pieces are released again, so it never sits in memory as a whole."""
		while data is not None:
			following = data.next
			piece = data.data
			for start in range(0, len(piece), CHUNK):
				yield piece[start:start + CHUNK]
			if data._p_changed is False:
				data._p_deactivate()
			data = following


class SQLHandler(TypeHandler):
	classes = ("Products.ZSQLMethods.SQL.SQL",)
	labels = {
		"title": "title", "src": "source", "arguments_src": "arguments", "connection_id": "connection id",
		"max_rows_": "maximum rows", "max_cache_": "maximum results to cache", "cache_time_": "maximum time to cache",
		"class_name_": "class name", "class_file_": "class file", "connection_hook": "connection hook",
		"allow_simple_one_argument_traversal": "direct traversal",
	}
	ignored = ("template", "_arg", "_col", "_zclass")
	text = ("source",)
	change_permission = "Change Database Methods"

	def create(self, cls, id):
		return cls(id, "", "", "", "")

	def rebuild(self, obj, extra, data):
		obj.manage_edit(obj.title, obj.connection_id, obj.arguments_src, obj.src)


class ExternalMethodHandler(TypeHandler):
	classes = ("Products.ExternalMethod.ExternalMethod.ExternalMethod",)
	labels = {"title": "title", "_module": "module", "_function": "function"}
	change_permission = "Change External Methods"

	def create(self, cls, id):
		obj = cls.__new__(cls)        # its constructor would load the module, which may not be there yet
		obj.id = id
		return obj


class ConnectionHandler(TypeHandler):
	"""Database connections. The label keeps the connection string out of every page: it usually has a password."""

	classes = ("Products.ZMySQLDA.DA.Connection", "Products.ZPsycopgDA.DA.Connection", "Products.ZSQLiteDA.DA.Connection")
	labels = {"title": "title", "connection_string": "connection string and password", "connect_on_load": "connect when loaded"}
	connection = True
	change_permission = "Change Database Connections"

	def create(self, cls, id):
		obj = cls.__new__(cls)        # its constructor would connect to the database
		obj.id = id
		return obj


class SQLAlchemyHandler(ConnectionHandler):
	classes = ("Products.SQLAlchemyDA.da.SAWrapper",)
	labels = {"title": "title", "dsn": "connection string and password", "encoding": "encoding", "transactional": "transactional"}
	ignored = ("util_id",)
	change_permission = "Manage properties"

	def rebuild(self, obj, extra, data):
		obj._new_utilid()              # otherwise the engine of the previous connection string stays in use


class MailHostHandler(TypeHandler):
	classes = ("Products.MailHost.MailHost.MailHost",)
	labels = {
		"title": "title", "smtp_host": "SMTP host", "smtp_port": "SMTP port", "smtp_uid": "user", "smtp_pwd": "password",
		"force_tls": "force TLS", "implicit_tls": "implicit TLS", "smtp_queue": "use a queue", "smtp_queue_directory": "queue directory",
	}
	connection = True
	change_permission = "Change configuration"


class ZInSyncHandler(TypeHandler):
	"""Only if the administrator allows it, and never the object at work. A copy starts without servers."""

	classes = ("Products.ZInSync.zinsync.ZInSync",)
	labels = {"title": "title", "timeout": "waiting time", "max_objects": "largest comparison"}
	own = (
		"_server_id", "_form_key", "_peers", "_baselines", "_baseline_version", "_jobs", "_history", "_own_handlers", "_offers", "_schema_version",
		"base_path", "connections", "zinsyncs",          # they decide what other servers can reach
	)
	change_permission = "ZInSync: Manage peers"


HANDLERS = (
	FolderHandler, OrderedFolderHandler, BTreeFolderHandler, DTMLHandler, DTMLDocumentHandler, PythonScriptHandler,
	PageTemplateHandler, FileHandler, SQLHandler, ExternalMethodHandler,
	ConnectionHandler, SQLAlchemyHandler, MailHostHandler, ZInSyncHandler,
)
