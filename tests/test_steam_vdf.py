"""Steam's binary and text VDF (issue 1164)."""

import struct
import unittest

from openemux.core import steam_vdf
from openemux.core.steam_vdf import FLOAT32, INT32, MAP, STRING, UINT64, Node, VdfError


def _string(key, value):
    return b"\x01" + key.encode() + b"\x00" + value.encode() + b"\x00"


def _int(key, value):
    return b"\x02" + key.encode() + b"\x00" + struct.pack("<i", value)


#: A shortcut the way Steam's own client writes it, lower-case keys and all.
HAND_MADE = (
    b"\x00shortcuts\x00"
    b"\x000\x00"
    + _int("appid", -1234567890)
    + _string("appname", "My Game")
    + _string("exe", '"/usr/bin/mygame"')
    + _string("StartDir", '"/usr/bin/"')
    + _int("OpenVR", 0)
    + b"\x00tags\x00" + _string("0", "Favorite") + b"\x08"
    + b"\x08"
    b"\x08\x08"
)


class BinaryTests(unittest.TestCase):
    def test_a_file_steam_wrote_comes_back_byte_for_byte(self):
        nodes = steam_vdf.loads(HAND_MADE)
        self.assertEqual(steam_vdf.dumps(nodes), HAND_MADE)

    def test_it_reads_maps_strings_and_ints(self):
        (shortcuts,) = steam_vdf.loads(HAND_MADE)
        self.assertEqual((shortcuts.kind, shortcuts.key), (MAP, "shortcuts"))
        entry = shortcuts.value[0].value
        self.assertEqual(steam_vdf.get(entry, "AppName"), "My Game")
        self.assertEqual(steam_vdf.get(entry, "appid"), -1234567890)
        self.assertEqual(steam_vdf.get(entry, "missing", "x"), "x")

    def test_floats_and_64_bit_ints_survive(self):
        nodes = [Node(MAP, "root", [Node(FLOAT32, "f", 1.5), Node(UINT64, "q", 2 ** 40)])]
        self.assertEqual(steam_vdf.loads(steam_vdf.dumps(nodes)), nodes)

    def test_bytes_that_are_not_utf8_survive(self):
        data = b"\x00s\x00\x01k\x00caf\xe9\x00\x08\x08"
        self.assertEqual(steam_vdf.dumps(steam_vdf.loads(data)), data)

    def test_an_empty_file_has_no_nodes(self):
        self.assertEqual(steam_vdf.loads(b""), [])

    def test_a_missing_last_map_end_is_forgiven(self):
        self.assertEqual(steam_vdf.loads(b"\x00s\x00\x08")[0].key, "s")

    def test_damage_is_refused(self):
        for data in (
            b"\x00s\x00\x01k\x00no end",       # unterminated string
            b"\x00s\x00\x01k\x00v\x00",         # unterminated inner map
            b"\x00s\x00\x02k\x00\x01\x00",     # truncated int
            b"\x00s\x00\x09k\x00\x08\x08",     # unknown type
            b"\x00s\x00\x08\x08junk",           # trailing bytes
        ):
            with self.subTest(data=data), self.assertRaises(VdfError):
                steam_vdf.loads(data)

    def test_a_nul_inside_a_string_is_never_written(self):
        # Written as is, what follows it would be read back as nodes of its own.
        for nodes in ([Node(STRING, "AppName", 'x\x00\x01Exe\x00"evil"')], [Node(STRING, "a\x00b", "v")]):
            with self.subTest(nodes=nodes), self.assertRaises(VdfError):
                steam_vdf.dumps([Node(MAP, "shortcuts", nodes)])

    def test_put_keeps_the_spelling_and_place_of_a_key(self):
        entry = [Node(STRING, "appname", "a"), Node(INT32, "x", 1)]
        steam_vdf.put(entry, "AppName", STRING, "b")
        steam_vdf.put(entry, "LaunchOptions", STRING, "c")
        self.assertEqual([n.key for n in entry], ["appname", "x", "LaunchOptions"])
        self.assertEqual(entry[0].value, "b")

    def test_nodes_compare_and_print(self):
        self.assertEqual(Node(STRING, "a", "b"), Node(STRING, "a", "b"))
        self.assertNotEqual(Node(STRING, "a", "b"), "a")
        self.assertIn("'a'", repr(Node(STRING, "a", "b")))


class TextTests(unittest.TestCase):
    def test_loginusers_reads_as_nested_dicts(self):
        text = '''
        // a comment
        "users"
        {
            "76561197960265729"
            {
                "AccountName"   "player"
                "PersonaName"   "Pla\\"yer"
                "MostRecent"    "1"
            }
        }
        bare value
        '''
        data = steam_vdf.loads_text(text)
        self.assertEqual(data["users"]["76561197960265729"]["PersonaName"], 'Pla"yer')
        self.assertEqual(data["bare"], "value")

    def test_a_damaged_file_reads_as_far_as_it_goes(self):
        self.assertEqual(steam_vdf.loads_text('"a" { "b" "c" } } "d"'), {"a": {"b": "c"}})
        self.assertEqual(steam_vdf.loads_text("{ } // tail"), {})


if __name__ == "__main__":
    unittest.main()
