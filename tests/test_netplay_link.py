"""The join link a host shows as a QR code (issue 1354)."""

import json
import unittest
from pathlib import Path

from openemux.core import netplay_link
from openemux.core.netplay_link import LinkError, host_link, invite_link, lan_link, read_link
from openemux.core.netplay_relay import InviteError, encode_invite

VECTORS = Path(__file__).parent / "fixtures" / "netplay" / "link_vectors.json"
INVITE = encode_invite("madrid", bytes(range(1, 13)), "K7P4QX")


class LinkVectorTests(unittest.TestCase):
    """The file the Android app copies pins the format both apps read."""

    @classmethod
    def setUpClass(cls):
        cls.vectors = json.loads(VECTORS.read_text(encoding="utf-8"))

    def test_encode(self):
        for case in self.vectors["encode"]:
            with self.subTest(case=case):
                if "invite" in case:
                    self.assertEqual(invite_link(case["invite"]), case["link"])
                else:
                    self.assertEqual(lan_link(case["address"], case["code"]), case["link"])

    def test_valid(self):
        for case in self.vectors["valid"]:
            with self.subTest(link=case["link"]):
                expected = {k: case[k] for k in ("address", "code", "invite") if k in case}
                self.assertEqual(read_link(case["link"]), expected)

    def test_invalid(self):
        for case in self.vectors["invalid"]:
            with self.subTest(link=case["link"]):
                with self.assertRaises(LinkError) as caught:
                    read_link(case["link"])
                self.assertEqual(caught.exception.reason, case["reason"])


class LinkTests(unittest.TestCase):
    def test_round_trip_lan(self):
        link = lan_link(" 192.168.1.20 ", "k7p-4qx")
        self.assertTrue(link.startswith("openemux://play?v=1&"))
        self.assertEqual(read_link(link), {"address": "192.168.1.20", "code": "K7P4QX"})

    def test_round_trip_invite(self):
        self.assertEqual(read_link(invite_link(INVITE)), {"invite": INVITE})

    def test_lan_link_refuses_a_bad_address_or_code(self):
        for address in ("", "   ", None, "a b", "x" * (netplay_link.ADDRESS_MAX + 1)):
            with self.subTest(address=address), self.assertRaises(ValueError):
                lan_link(address, "K7P4QX")
        with self.assertRaises(ValueError):
            lan_link("192.168.1.20", "K7P")

    def test_invite_link_refuses_a_bad_invite(self):
        with self.assertRaises(InviteError):
            invite_link("not an invite")

    def test_a_link_that_does_not_parse_is_invalid(self):
        with self.assertRaises(LinkError) as caught:
            read_link("openemux://[play?v=1")
        self.assertEqual(caught.exception.reason, "invalid")

    def test_link_error_is_a_value_error(self):
        self.assertIsInstance(LinkError("version"), ValueError)


class HostLinkTests(unittest.TestCase):
    def test_same_network_carries_the_first_address(self):
        self.assertEqual(
            host_link(False, ["192.168.1.20", "10.0.0.5"], "K7P4QX"),
            "openemux://play?v=1&address=192.168.1.20&code=K7P4QX",
        )

    def test_an_unusable_address_is_skipped(self):
        self.assertEqual(
            host_link(False, ["", "10.0.0.5"], "K7P4QX"),
            "openemux://play?v=1&address=10.0.0.5&code=K7P4QX",
        )

    def test_no_address_no_link(self):
        self.assertIsNone(host_link(False, [], "K7P4QX"))
        self.assertIsNone(host_link(False, None, "K7P4QX"))

    def test_internet_carries_the_invite_once_ready(self):
        self.assertIsNone(host_link(True, ["192.168.1.20"], "K7P4QX"))
        self.assertEqual(host_link(True, ["192.168.1.20"], "K7P4QX", INVITE), invite_link(INVITE))


if __name__ == "__main__":
    unittest.main()
