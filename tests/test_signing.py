"""Pairing codes and signatures."""

import unittest

from Products.ZInSync import client
from Products.ZInSync import signing


class Signing(unittest.TestCase):
	def setUp(self):
		self.key = signing.new_key()

	def test_codes(self):
		code = signing.to_code(self.key)
		self.assertEqual(signing.from_code(code), self.key)
		self.assertEqual(signing.from_code(f"  {code[:20]}\n{code[20:]} "), self.key)
		other = "A" if code[-3] != "A" else "B"
		for wrong in ("", "x", code[:-1], code + "A", code[:-3] + other + code[-2:], code.upper(), "zinsync1-é", code.replace("zinsync1", "zinsync2")):
			with self.assertRaises(ValueError, msg=wrong):
				signing.from_code(wrong)

	def test_request(self):
		headers = signing.sign_request(self.key, "me", "compare", b"body", 1000)
		plain = {name: headers[f"X-ZInSync-{name}"] for name in signing.HEADERS}
		self.assertTrue(signing.request_is_genuine(self.key, plain, b"body"))
		self.assertFalse(signing.request_is_genuine(self.key, plain, b"other"))
		self.assertFalse(signing.request_is_genuine(signing.new_key(), plain, b"body"))
		for name in signing.HEADERS:
			if name != "Key":
				self.assertFalse(signing.request_is_genuine(self.key, {**plain, name: plain[name] + "1"}, b"body"), name)
		self.assertNotIn(self.key.hex(), repr(headers))

	def test_answer_belongs_to_request(self):
		signature = signing.sign_answer(self.key, "n1", 200, b"a")
		self.assertTrue(signing.answer_is_genuine(self.key, "n1", 200, b"a", signature))
		for args in (("n2", 200, b"a"), ("n1", 500, b"a"), ("n1", 200, b"b")):
			self.assertFalse(signing.answer_is_genuine(self.key, *args, signature))
		self.assertFalse(signing.answer_is_genuine(self.key, "n1", 200, b"a", None))

	def test_addresses(self):
		self.assertEqual(client.check_address(" https://example.org/a/ ", False), "https://example.org/a")
		client.check_address("http://example.org/a", True)
		for wrong in ("", "example.org", "ftp://example.org", "file:///etc/passwd", "https://", "https://u:p@example.org/", "https://example.org/?x=1",
				"https://example.org/#x", "https://example.org/a b", "https://example.org:x/", "http://example.org/"):
			with self.assertRaises(ValueError, msg=wrong):
				client.check_address(wrong, False)


if __name__ == "__main__":
	unittest.main()
