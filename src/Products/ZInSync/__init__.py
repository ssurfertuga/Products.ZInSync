"""Products.ZInSync: compare objects between Zope servers by content."""

from Products.ZInSync import permissions


def initialize(context):
	from Products.ZInSync import zinsync

	context.registerClass(
		zinsync.ZInSync,
		permission=permissions.ADD,
		constructors=(
			zinsync.manage_addZInSyncForm,
			zinsync.manage_addZInSync,
		),
	)
