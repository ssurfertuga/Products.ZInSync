"""Signed requests and answers between two paired servers (DESIGN.md, section 5.1).

Both sides hold one random key. It is never sent: each message carries an HMAC-SHA256 over its own content.
"""

import base64
import binascii
import hashlib
import hmac
import secrets

PROTOCOL = 2
MAX_SKEW = 300                 # seconds the two clocks may differ
CODE_PREFIX = "zinsync1-"
HEADERS = ("Protocol", "Key", "From", "Time", "Nonce", "Operation", "Signature")


def new_key():
	return secrets.token_bytes(32)


def to_code(key):
	"""The key as text to copy to the other server, with a check against copying errors."""
	check = hashlib.sha256(b"zinsync code" + key).digest()[:3]
	return CODE_PREFIX + base64.urlsafe_b64encode(key + check).decode().rstrip("=")


def from_code(code):
	code = "".join(str(code).split())
	if not code.startswith(CODE_PREFIX):
		raise ValueError("this is not a ZInSync pairing code")
	text = code[len(CODE_PREFIX):]
	try:
		raw = base64.b64decode(text + "=" * (-len(text) % 4), altchars=b"-_", validate=True)
	except (binascii.Error, ValueError):
		raise ValueError("the pairing code is damaged: copy it again") from None
	if len(raw) != 35 or hashlib.sha256(b"zinsync code" + raw[:32]).digest()[:3] != raw[32:]:
		raise ValueError("the pairing code is incomplete or mistyped: copy it again")
	return raw[:32]


def key_id(key):
	return hashlib.sha256(b"zinsync key id" + key).hexdigest()[:16]


def _mac(key, parts):
	message = b"".join(len(p).to_bytes(8, "big") + p for p in (str(part).encode() for part in parts))
	return hmac.new(key, message, hashlib.sha256).hexdigest()


def sign_request(key, sender, operation, body, now):
	nonce = secrets.token_hex(16)
	stamp = str(int(now))
	mac = _mac(key, ("request", PROTOCOL, key_id(key), sender, operation, stamp, nonce, hashlib.sha256(body).hexdigest()))
	return {
		"X-ZInSync-Protocol": str(PROTOCOL), "X-ZInSync-Key": key_id(key), "X-ZInSync-From": sender,
		"X-ZInSync-Time": stamp, "X-ZInSync-Nonce": nonce, "X-ZInSync-Operation": operation, "X-ZInSync-Signature": mac,
	}


def request_is_genuine(key, headers, body):
	"""headers: the values of HEADERS by name."""
	mac = _mac(key, ("request", headers["Protocol"], key_id(key), headers["From"], headers["Operation"], headers["Time"],
		headers["Nonce"], hashlib.sha256(body).hexdigest()))
	return hmac.compare_digest(mac.encode(), headers["Signature"].encode("utf-8", "replace"))


def sign_answer(key, nonce, status, body):
	"""Bound to the request by its nonce: an old answer can't be passed off as the answer to another request."""
	return _mac(key, ("answer", nonce, status, hashlib.sha256(body).hexdigest()))


def answer_is_genuine(key, nonce, status, body, signature):
	return hmac.compare_digest(sign_answer(key, nonce, status, body).encode(), str(signature or "").encode("utf-8", "replace"))


def hide(key, value):
	"""Stands for a value that must not be shown: equal values give equal text, only for holders of the key."""
	return hmac.new(key, b"zinsync hidden" + value, hashlib.sha256).hexdigest()[:24]
