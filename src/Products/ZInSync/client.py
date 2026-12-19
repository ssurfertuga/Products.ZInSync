"""Requests to a paired server."""

import http.client
import json
import ssl
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from Products.ZInSync import signing

MAX_ANSWER = 64 * 1024 * 1024


class PeerError(Exception):
	"""A message for the person at the ZMI."""


class PeerRefused(PeerError):
	"""A genuine answer saying no: the operation did not happen."""


class PeerNotFound(PeerRefused):
	"""The path doesn't exist there."""


def _read(answer, until):
	"""All of an answer. The waiting time of a connection counts from the last byte, so this needs its own end."""
	parts, size = [], 0
	while size <= MAX_ANSWER:
		if time.monotonic() > until:
			raise TimeoutError
		part = answer.read1(1 << 16)
		if not part:
			break
		parts.append(part)
		size += len(part)
	return b"".join(parts)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
	def redirect_request(self, *args, **kw):
		return None


def check_address(address, allow_http):
	"""The address without a trailing slash. ValueError with the reason when it can't be used."""
	address = str(address).strip().rstrip("/")
	parts = urlsplit(address)
	try:
		parts.port
	except ValueError:
		raise ValueError("the address has an invalid port") from None
	if parts.scheme not in ("https", "http") or not parts.hostname:
		raise ValueError("the address must start with https:// and name the ZInSync object on the other server")
	if parts.username is not None or parts.password is not None:
		raise ValueError("the address must not contain a user name or password")
	if parts.query or parts.fragment or any(c.isspace() or ord(c) < 33 for c in address):
		raise ValueError("the address must not contain spaces, ? or #")
	if parts.scheme == "http" and not allow_http:
		raise ValueError("the address uses plain HTTP: use https, or allow HTTP for this server")
	return address


def call(address, key, sender, operation, data, timeout=30, allow_http=False):
	"""Ask the other server; returns its answer as a dictionary."""
	address = check_address(address, allow_http)
	body = json.dumps(data).encode()
	headers = signing.sign_request(key, sender, operation, body, time.time())
	nonce = headers["X-ZInSync-Nonce"]
	headers["Content-Type"] = "application/json"
	headers["User-Agent"] = "ZInSync"
	request = urllib.request.Request(f"{address}/rpc", data=body, headers=headers, method="POST")
	opener = urllib.request.build_opener(_NoRedirect(), urllib.request.HTTPSHandler(context=ssl.create_default_context()))
	until = time.monotonic() + 3 * timeout
	try:
		with opener.open(request, timeout=timeout) as answer:
			status, received, raw = answer.status, answer.headers, _read(answer, until)
	except urllib.error.HTTPError as exc:
		with exc:
			status, received, raw = exc.code, exc.headers, _read(exc, until)
	except urllib.error.URLError as exc:
		reason = exc.reason
		if isinstance(reason, ssl.SSLCertVerificationError):
			raise PeerError(f"the other server's certificate is not valid: {reason.verify_message}") from None
		if isinstance(reason, TimeoutError):
			raise PeerError(f"no answer within {timeout} seconds") from None
		raise PeerError(f"can't connect: {reason}") from None
	except TimeoutError:
		raise PeerError(f"no answer within {timeout} seconds") from None
	except (OSError, ValueError, http.client.HTTPException) as exc:
		raise PeerError(f"the connection failed: {str(exc)[:200] or type(exc).__name__}") from None
	if len(raw) > MAX_ANSWER:
		raise PeerError("the answer is too large")
	if not signing.answer_is_genuine(key, nonce, status, raw, received.get("X-ZInSync-Signature")):
		raise PeerError(_unsigned(status))
	try:
		result = json.loads(raw)
	except (ValueError, RecursionError):
		raise PeerError("the answer can't be read") from None
	if not isinstance(result, dict):
		raise PeerError("the answer can't be read")
	if status == 404 and result.get("error") == "not-found":
		raise PeerNotFound("it doesn't exist on the other server")
	if status != 200:
		raise PeerRefused(str(result.get("error", f"refused with HTTP {status}"))[:500])
	return result


def _unsigned(status):
	if status in (301, 302, 303, 307, 308):
		return f"the address redirects (HTTP {status}): enter the final address"
	if status == 401:
		return "something in front of the other server asks for a login (HTTP 401): let requests to .../rpc through"
	if status == 404:
		return "there is no ZInSync object at this address (HTTP 404)"
	if status == 403:
		return "refused (HTTP 403): the pairing code isn't known there, the server is switched off there, or something in front of it blocks the request"
	return f"the answer (HTTP {status}) doesn't come from the paired ZInSync: check the address and the pairing code"
