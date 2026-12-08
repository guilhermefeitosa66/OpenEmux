"""The Arcade system's rules: the zip is the game, BIOS sets are no games (issue 1142)."""

import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from openemux.core import arcade

_TOOL = Path(__file__).resolve().parent.parent / "tools" / "build_arcade_sets.py"


def _load_tool():
    spec = importlib.util.spec_from_file_location("build_arcade_sets", _TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TheSetNameTests(unittest.TestCase):
    def test_the_set_is_the_file_name_without_its_extension(self):
        self.assertEqual(arcade.set_name("/roms/ARCADE/sf2.zip"), "sf2")
        self.assertEqual(arcade.set_name(Path("mslug.7z")), "mslug")

    def test_it_is_case_sensitive(self):
        self.assertEqual(arcade.set_name("SF2.zip"), "SF2")
        self.assertFalse(arcade.is_bios_set("NEOGEO.zip"))

    def test_only_arcade_is_arcade(self):
        self.assertTrue(arcade.is_arcade("ARCADE"))
        self.assertFalse(arcade.is_arcade("MD"))
        self.assertFalse(arcade.is_arcade(None))


class TheBiosSetTests(unittest.TestCase):
    def test_the_twenty_bios_sets_of_finalburn_neo(self):
        self.assertEqual(len(arcade.BIOS_SETS), 20)
        for name in ("neogeo", "pgm", "decocass", "skns"):
            with self.subTest(name=name):
                self.assertTrue(arcade.is_bios_set(f"/roms/ARCADE/{name}.zip"))

    def test_a_game_is_not_a_bios_set(self):
        self.assertFalse(arcade.is_bios_set("sf2.zip"))
        self.assertFalse(arcade.is_bios_set("mslug.zip"))


class TheShippedSetListTests(unittest.TestCase):
    def setUp(self):
        arcade.known_sets.cache_clear()
        self.addCleanup(arcade.known_sets.cache_clear)

    def test_it_names_the_sets_and_their_titles(self):
        sets = arcade.known_sets()
        self.assertGreater(len(sets), 7000)
        self.assertEqual(sets["sf2"], "Street Fighter II: The World Warrior (World 910522)")
        self.assertTrue(arcade.is_known_set("/roms/ARCADE/sf2.zip"))
        self.assertFalse(arcade.is_known_set("/roms/ARCADE/not-a-set.zip"))

    def test_its_header_credits_libretro_database_and_its_license(self):
        header = arcade.SETS_FILE.read_text(encoding="utf-8").splitlines()[:7]
        text = "\n".join(header)
        self.assertIn("libretro-database", text)
        self.assertIn("CC BY-SA 4.0", text)

    def test_an_unreadable_list_knows_no_set(self):
        with patch.object(arcade, "SETS_FILE", Path("/nonexistent/arcade_sets.tsv")):
            arcade.known_sets.cache_clear()
            with self.assertLogs("openemux.core.arcade", "WARNING"):
                self.assertEqual(arcade.known_sets(), {})
            self.assertFalse(arcade.is_known_set("sf2.zip"))

    def test_malformed_lines_are_skipped(self):
        text = "# a comment\n\nsf2\tStreet Fighter II\nnotab\n\tno name\nblank\t   \n"
        self.assertEqual(arcade.parse_sets(text), {"sf2": "Street Fighter II"})


class TheSetTitleTests(unittest.TestCase):
    """The title the library shows for a set; the name stays the key (part 2)."""

    def test_an_arcade_game_is_titled_from_the_list(self):
        rom = {"name": "sf2", "path": "/roms/ARCADE/sf2.zip", "console": "ARCADE"}
        self.assertEqual(arcade.set_title(rom), "Street Fighter II: The World Warrior (World 910522)")

    def test_the_name_serves_when_there_is_no_path(self):
        self.assertEqual(arcade.set_title({"name": "mslug", "console": "ARCADE"}), "Metal Slug - Super Vehicle-001")

    def test_no_title_for_an_unknown_set_a_console_game_or_no_rom(self):
        self.assertEqual(arcade.set_title({"name": "mine", "path": "/r/mine.zip", "console": "ARCADE"}), "")
        self.assertEqual(arcade.set_title({"name": "sf2", "path": "/r/sf2.zip", "console": "SFC"}), "")
        self.assertEqual(arcade.set_title(None), "")
        self.assertEqual(arcade.set_title({"console": "ARCADE"}), "")


class TheBuildToolTests(unittest.TestCase):
    """``tools/build_arcade_sets.py`` turns the libretro DAT into the shipped list."""

    DAT = """clrmamepro (
\tname "FBNeo - Arcade Games"
\tversion 1.0.0.03
)

game (
\tname "Street Fighter II: The World Warrior (World 910522)"
\treleaseyear "1991"
\trom ( name sf2.zip size 1 crc 00000000 )
)

game (
\tname "'88  Games"
\trom ( name 88games.zip size 1 crc 00000000 )
)

game (
\tname "Two archives"
\trom ( name a.zip size 1 crc 00000000 )
\trom ( name b.zip size 1 crc 00000000 )
)

game (
\tname "Not a zip"
\trom ( name thing.bin size 1 crc 00000000 )
)
"""

    def test_it_keeps_one_zip_per_game_with_its_title(self):
        tool = _load_tool()
        version, sets = tool.parse_dat(self.DAT)
        self.assertEqual(version, "1.0.0.03")
        self.assertEqual(
            sets,
            {"sf2": "Street Fighter II: The World Warrior (World 910522)", "88games": "'88 Games"},
        )

    def test_the_output_reads_back_through_the_app(self):
        tool = _load_tool()
        with tempfile.TemporaryDirectory() as tmp:
            dat = Path(tmp) / "fbneo.dat"
            out = Path(tmp) / "sets.tsv"
            dat.write_text(self.DAT, encoding="utf-8")
            with self.assertLogs("build_arcade_sets", "INFO"):
                self.assertEqual(tool.main(["--dat", str(dat), "--output", str(out)]), 0)
            text = out.read_text(encoding="utf-8")
        self.assertIn("version 1.0.0.03", text)
        self.assertEqual(list(arcade.parse_sets(text)), ["88games", "sf2"])


if __name__ == "__main__":
    unittest.main()
