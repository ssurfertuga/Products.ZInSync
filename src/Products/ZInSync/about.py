"""Author, licence and credits, shown in the About tab."""

import os
from importlib import metadata

AUTHOR = "Hugo Ramos"
COPYRIGHT = "Copyright (c) 2026 Hugo Ramos. Licensed under the Zope Public License (ZPL) 2.1."
LICENSE_NAME = "Zope Public License (ZPL), Version 2.1"
HERE = os.path.dirname(__file__)


def version():
	try:
		return metadata.version("Products.ZInSync")
	except metadata.PackageNotFoundError:
		return ""


def license_text():
	with open(os.path.join(HERE, "LICENSE.txt"), encoding="utf-8") as stream:
		return stream.read()
