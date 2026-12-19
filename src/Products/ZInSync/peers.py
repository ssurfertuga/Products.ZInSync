"""A paired server: address, keys and what it may do here."""

import time

from persistent import Persistent

from Products.ZInSync import signing

KEY_OVERLAP = 24 * 3600        # seconds the replaced key is still accepted


class Peer(Persistent):
	"""key: the current one. next_key: created here, waiting until the other server knows it.
	old_key: replaced by a code entered here, still accepted until old_key_until."""

	next_key = None
	old_key = None
	old_key_until = 0
	enabled = True
	may_read = False             # compare with objects here and see their content
	may_copy = False             # copy objects from here
	may_write = False            # add and update objects here
	may_delete = False           # also delete them, or replace them by another type
	may_whole = False            # send complete copies: objects of types without a handler, as they are stored
	write_paths = ()             # where it may write; empty: everywhere in the base folder
	write_types = None           # full class names it may add, change and delete; None: every type
	needs_approval = False       # its changes wait until someone here approves them
	allow_http = False
	user_folder = ""
	user_id = ""
	last_seen = 0
	last_comparison = None       # (time, path, ((status, number of objects), ...)) of the last one started here

	def __init__(self, id, title, address, key):
		self.id = id
		self.title = title
		self.address = address
		self.key = key

	def accepted_keys(self):
		keys = [self.key]
		if self.next_key:
			keys.append(self.next_key)
		if self.old_key and time.time() < self.old_key_until:
			keys.append(self.old_key)
		return keys

	def key_used(self, key):
		"""A message made with this key was genuine: if it is the next key, the other server has it by now."""
		if self.next_key and key == self.next_key:
			self.key, self.next_key = self.next_key, None
			self.old_key, self.old_key_until = None, 0

	def prepare_key(self):
		self.next_key = signing.new_key()
		return self.next_key

	def replace_key(self, key):
		if key == self.key:
			raise ValueError("this pairing code is already in use")
		self.old_key, self.old_key_until = self.key, time.time() + KEY_OVERLAP
		self.key, self.next_key = key, None
