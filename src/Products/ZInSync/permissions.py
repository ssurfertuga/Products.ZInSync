"""Permissions of Products.ZInSync.

The names are stored in the ZODB with every site that changes their role settings: they never change once released.
"""

from AccessControl.Permission import addPermission

ADD = "Add ZInSync objects"
COMPARE = "ZInSync: Compare"
TRANSFER = "ZInSync: Transfer"
MANAGE_PEERS = "ZInSync: Manage peers"
APPROVE = "ZInSync: Approve"
MANAGE_HANDLERS = "ZInSync: Manage handlers"

for _name in (ADD, COMPARE, TRANSFER, MANAGE_PEERS, APPROVE, MANAGE_HANDLERS):
	addPermission(_name, ("Manager",))
