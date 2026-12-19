"""The entry point for paired servers (DESIGN.md, section 6). Anonymous by design: the signature decides.

Only the operations in OPERATIONS exist. Nothing received names a method, and nothing is unpickled.
"""

import json
import logging
import sys
import threading
import time

from AccessControl.SecurityManagement import getSecurityManager
from AccessControl.SecurityManagement import newSecurityManager
from AccessControl.SecurityManagement import setSecurityManager
import transaction
from zExceptions import Unauthorized
from ZODB.POSException import ConflictError

from Products.ZInSync import about
from Products.ZInSync import compare
from Products.ZInSync import handlers
from Products.ZInSync import jobs
from Products.ZInSync import signing
from Products.ZInSync import source
from Products.ZInSync.content import ENCODING_VERSION

LOG = logging.getLogger("Products.ZInSync")
MAX_REQUEST = 8 * 1024 * 1024
_seen = {}                     # nonce -> when it can be forgotten
_seen_lock = threading.Lock()


def _first_time(request, nonce):
	"""False for a copy of a request that was already received by this process. Between processes that share a database,
	a copy can still get through within the allowed clock difference; transfers are protected by their own state."""
	if request.environ.get("zinsync.nonce") == nonce:
		return True                  # Zope repeats this very request after a conflict
	now = time.time()
	with _seen_lock:
		if nonce in _seen:
			return False
		if len(_seen) >= 1000 and min(_seen.values()) < now or len(_seen) >= 100000:
			for old in [n for n, until in _seen.items() if until < now]:
				del _seen[old]
		_seen[nonce] = now + 2 * signing.MAX_SKEW + 10
	request.environ["zinsync.nonce"] = nonce
	return True


class Refused(Exception):
	def __init__(self, message, status=400):
		super().__init__(message)
		self.status = status


def versions():
	from App.version_txt import getZopeVersion
	zope = getZopeVersion()
	return {
		"protocol": signing.PROTOCOL, "fingerprint": ENCODING_VERSION, "zinsync": about.version(),
		"zope": ".".join(str(n) for n in zope[:2] if n >= 0), "python": "%d.%d.%d" % sys.version_info[:3],
	}


def op_hello(zinsync, peer, data):
	return {"server": zinsync.server_id(), "title": str(zinsync.title)[:200], "versions": versions(), "rights": {r: bool(getattr(peer, f"may_{r}")) for r in ("read", "copy", "write", "delete", "whole")}, "approval": peer.needs_approval}


def op_compare(zinsync, peer, data):
	if data.get("fingerprint") != ENCODING_VERSION:
		raise Refused("the two servers have ZInSync versions that compare differently: install the same version on both")
	path, after = data.get("path", ""), data.get("after")
	return compare.listing(zinsync.base(), path, bool(data.get("recursive")), after, connections=bool(zinsync.connections))


def op_source(zinsync, peer, data):
	return source.details(zinsync.base(), data.get("path", ""), peer.key, bool(zinsync.connections))


def op_handlers(zinsync, peer, data):
	return {"handlers": zinsync.handler_descriptions()}


def op_offer(zinsync, peer, data):
	return zinsync.receive_handlers(peer, data.get("handlers"))


# operation -> (function, the right the peer needs)
OPERATIONS = {
	"hello": (op_hello, None),
	"compare": (op_compare, "may_read"), "source": (op_source, "may_read"), "roles": (jobs.op_roles, "may_read"),
	"export": (jobs.op_export, "may_copy"), "fetch": (jobs.op_fetch, "may_copy"),
	"handlers": (op_handlers, "may_read"), "offer": (op_offer, "may_read"),
	"plan": (jobs.op_plan, "may_write"), "part": (jobs.op_part, "may_write"), "apply": (jobs.op_apply, "may_write"),
	"state": (jobs.op_state, None), "cancel": (jobs.op_cancel, None),
}
REFUSALS = {
	"may_read": "the other server doesn't allow reading yet: allow it there, in the tab Servers, on its page for this server",
	"may_copy": "the other server doesn't allow copying objects from it yet: allow it there, in the tab Servers, on its page for this server",
	"may_write": "the other server doesn't allow changes by this server yet: allow them there, in the tab Servers, on its page for this server",
}


def _refuse(response):
	"""The same answer whatever is wrong, so nothing can be learned from it."""
	response.setStatus(403, lock=1)
	response.setHeader("Content-Type", "text/plain; charset=utf-8")
	response.setHeader("Cache-Control", "no-store")
	return "refused\n"


def _read(request):
	try:
		length = int(request.environ.get("CONTENT_LENGTH") or 0)
	except ValueError:
		return None
	if not 0 < length <= MAX_REQUEST:
		return None
	if request.environ.get("CONTENT_TYPE", "").split(";")[0].strip() != "application/json":
		return None
	stream = request.get("BODYFILE")
	if stream is None:
		return None
	stream.seek(0)
	return stream.read(MAX_REQUEST + 1)


def handle(zinsync, request):
	response = request.response
	headers = {name: request.environ.get("HTTP_X_ZINSYNC_" + name.upper(), "") for name in signing.HEADERS}
	peer, key = zinsync.peer_by_key(headers["Key"]) if all(headers.values()) else (None, None)
	if peer is None or not peer.enabled:
		return _refuse(response)
	zinsync._upgrade()
	body = _read(request)
	if body is None or not signing.request_is_genuine(key, headers, body):
		LOG.warning("%s: a request with the key of %s has a wrong signature", zinsync.absolute_url_path(), peer.id)
		return _refuse(response)
	# From here on the other side is known: it gets readable, signed answers.
	try:
		status, result = 200, _answer(zinsync, peer, key, headers, body, request)
	except ConflictError:
		raise
	except Refused as exc:
		status, result = exc.status, {"error": str(exc)}
	except jobs.TransferError as exc:
		status, result = 409, {"error": str(exc)}
	except compare.NotFound:
		transaction.abort()
		status, result = 404, {"error": "not-found"}
	except Unauthorized:
		transaction.abort()
		status, result = 403, {"error": "the account used for this server may not read that object"}
	except ValueError as exc:
		transaction.abort()
		status, result = 400, {"error": f"the request is not valid: {exc}"}
	except Exception as exc:
		LOG.exception("request of %s failed", peer.id)
		transaction.abort()          # this is an answer, not an error, to Zope: it would store what was half done
		status, result = 500, {"error": f"the other server had an internal error ({type(exc).__name__}): see its event log"}
	raw = json.dumps(result).encode()
	response.setStatus(status, lock=1)
	response.setHeader("Content-Type", "application/json")
	response.setHeader("Cache-Control", "no-store")
	response.setHeader("X-ZInSync-Signature", signing.sign_answer(key, headers["Nonce"], status, raw))
	return raw


def _answer(zinsync, peer, key, headers, body, request):
	if headers["Protocol"] != str(signing.PROTOCOL):
		raise Refused("the two servers have ZInSync versions that can't talk to each other: install the same version on both")
	if headers["From"] == zinsync.server_id():
		raise Refused("both ZInSync objects have the same identity, because one is a copy of the other: "
			"choose New identity in the Servers tab of one of them, then pair them again")
	try:
		skew = abs(time.time() - int(headers["Time"]))
	except ValueError:
		raise Refused("the request has no valid time") from None
	if skew > signing.MAX_SKEW:
		raise Refused(f"the clocks of the two servers differ by {int(skew)} seconds: correct the wrong one")
	if not _first_time(request, headers["Nonce"]):
		raise Refused("this request was already received once", 409)
	peer.key_used(key)
	operation, right = OPERATIONS.get(headers["Operation"], (None, None))
	if operation is None:
		raise Refused("the other server doesn't know this operation: install the same ZInSync version on both")
	if right is not None and not getattr(peer, right):
		raise Refused(REFUSALS[right], 403)
	data = json.loads(body)
	if not isinstance(data, dict):
		raise Refused("the request is not valid")
	if headers["Operation"] == "hello":
		return operation(zinsync, peer, data)
	user = zinsync.acting_user(peer)
	if user is None:
		raise Refused("the account chosen there for requests of this server doesn't exist any more", 403)
	previous = getSecurityManager()
	newSecurityManager(None, user)
	try:
		with handlers.working_for(zinsync):
			return operation(zinsync, peer, data)
	finally:
		setSecurityManager(previous)
