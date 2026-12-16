"""One throwaway Zope: python serve.py DIRECTORY PORT SIDE. Everything lives in DIRECTORY."""

import os
import sys

directory, port, side = sys.argv[1], int(sys.argv[2]), sys.argv[3]
os.makedirs(os.path.join(directory, "var"))
conf = os.path.join(directory, "zope.conf")
with open(conf, "w") as stream:
	stream.write(f"""instancehome {directory}
clienthome {directory}/var
<zodb_db main>
	<blobstorage>
		blob-dir {directory}/var/blobs
		<filestorage>
			path {directory}/var/Data.fs
		</filestorage>
	</blobstorage>
	mount-point /
</zodb_db>
""")

import Zope2  # noqa: E402
import transaction  # noqa: E402
from Zope2.Startup.run import make_wsgi_app  # noqa: E402

wsgi = make_wsgi_app({}, conf)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sample  # noqa: E402

app = Zope2.app()
app.acl_users._doAddUser("admin", "admin-password", ["Manager"], [])
app.acl_users._doAddUser("limited", "limited-password", [], [])
if side == "one":
	app.manage_addFolder("area")
	base = app.area
else:
	# other depth and other names above the base, on purpose
	app.manage_addFolder("deep")
	app.deep.manage_addFolder("er")
	base = app.deep.er
sample.fill(base)
if "others" in sys.argv[4:]:                  # the product of someone else is installed on both; only the first has objects of it
	import otherproduct
	otherproduct.install()
	base.manage_addFolder("other")
	if side == "one":
		otherproduct.fill(base.other)
		for item in base.other.objectValues():
			item.manage_setLocalRoles("admin", ["Owner"])          # as if admin had added them
if "products" in sys.argv[4:] and side == "one":
	base.manage_addFolder("tools")
	base.tools.manage_addProduct["SiteReport"].manage_addSiteReport("report", "Report")
	base.tools.manage_addProduct["SocialPublisher"].manage_addSocialPublisher("social", "Social")
	for item in (base.tools, *base.tools.objectValues()):
		item.manage_setLocalRoles("admin", ["Owner"])
base.manage_addProduct["ZInSync"].manage_addZInSync("zinsync", side)
transaction.commit()
app._p_jar.close()

from waitress import serve  # noqa: E402

from ZPublisher.httpexceptions import HTTPExceptionHandler  # noqa: E402

print("ready", flush=True)
serve(HTTPExceptionHandler(wsgi), host="127.0.0.1", port=port, threads=3, _quiet=True)
