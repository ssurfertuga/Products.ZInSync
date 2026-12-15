"""The same content, built from nothing: one object of every supported type."""

import io

from OFS.DTMLDocument import addDTMLDocument
from OFS.OrderedFolder import manage_addOrderedFolder
from Products.ExternalMethod.ExternalMethod import ExternalMethod

PNG = bytes.fromhex(
	"89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de0000000c4944415408d763f8cfc000000301010018dd8db00000000049454e44ae426082"
)
BIG = bytes(range(256)) * 4 * 1024             # 1 MB: stored as a chain of pieces


def fill(folder):
	folder.manage_addFolder("news", "News")
	news = folder.news
	news.manage_addProperty("contact", "someone", "string")
	news.manage_addProperty("api_key", "sample-value", "string")
	news.manage_addDTMLMethod("page", "A page", "<p>one</p>\n<p>two</p>\n<p>three</p>\n")
	addDTMLDocument(news, "document", "A document", "<p>Olá</p>\n")
	news.manage_addProduct["PythonScripts"].manage_addPythonScript("adds")
	news["adds"].ZPythonScript_edit("a, b=2", "##title=Adds\nreturn a + b\n")
	news.manage_addProduct["PageTemplates"].manage_addPageTemplate("template", "T", "<p>text</p>")
	news.manage_addFile("file", io.BytesIO(b"some data"), "A file")
	news.manage_addFile("big", io.BytesIO(BIG), "Big")
	news.manage_addImage("image", io.BytesIO(PNG), "An image")
	news.manage_addProduct["ZSQLMethods"].manage_addZSQLMethod("sql", "Query", "db", "id:int", "select * from t")
	manage_addOrderedFolder(news, "ordered", "Ordered")
	for name in ("c", "a", "b"):
		news.ordered.manage_addDTMLMethod(name, "", name)
	news.manage_addProduct["BTreeFolder2"].manage_addBTreeFolder("tree", "Tree")
	news.tree.manage_addDTMLMethod("leaf", "", "leaf")
	external = ExternalMethod.__new__(ExternalMethod)
	external.id, external.title, external._module, external._function = "external", "X", "module", "function"
	news._setObject("external", external)
	news.manage_permission("View", ["Manager", "Authenticated"], acquire=0)
	news.manage_addProduct["MailHost"].manage_addMailHost("mail", "Mail", "localhost", 25)
	news.manage_addProduct["OFSP"].manage_addUserFolder()


CHILDREN = (
	"acl_users", "big", "document", "external", "file", "image", "mail", "ordered", "page", "adds", "sql", "template", "tree",
)
