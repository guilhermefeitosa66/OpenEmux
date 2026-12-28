"""The Pokémon Mini, played with PokeMini (issue 1513), outside the UI.

Game files here are placeholders: a made-up name and a few bytes.
"""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from openemux.core import (
    big_picture_shelf,
    bios_catalog,
    cartridge_render,
    cheats,
    cheevos_hash,
    file_types,
    netplay,
    screenscraper,
    shaders,
)
from openemux.core.identity import Identifier
from openemux.core.input_actions import ANALOG_STICK_CONSOLES, RIGHT_STICK_CONSOLES, get_actions_for_console
from openemux.core.input_profiles import controller_types_for
from openemux.core.library_layout import console_for_folder_name
from openemux.core.platform import normalize_core_filename
from openemux.core.retroarch_launcher import REWIND_HEAVY_SYSTEMS
from openemux.core.rom_importer import EXTENSION_TO_SYSTEMS
from openemux.core.scanner import RomScanner
from openemux.core.systems import (
    SYSTEM_IDS,
    get_runtime_core_candidates,
    get_supported_extensions,
    get_system_display_name,
    get_thumbnail_system,
    resolve_system_id,
)
from openemux.ui.card_layout import CONSOLE_COVER_ASPECTS


class TheEntryTests(unittest.TestCase):
    def test_the_entry(self):
        for name in ("POKEMINI", "pokemini", "pokemonmini"):
            self.assertEqual(resolve_system_id(name), "POKEMINI", name)
        self.assertEqual(get_system_display_name("POKEMINI"), "Pokémon Mini")
        self.assertEqual(get_supported_extensions("POKEMINI"), [".min"])
        self.assertEqual(get_thumbnail_system("POKEMINI"), "Nintendo - Pokemon Mini")
        self.assertEqual(get_runtime_core_candidates("POKEMINI"), [normalize_core_filename("pokemini_libretro.so")])
        self.assertEqual(EXTENSION_TO_SYSTEMS[".min"], ["POKEMINI"])

    def test_it_comes_after_the_game_boy_advance(self):
        index = SYSTEM_IDS.index("POKEMINI")
        self.assertEqual(SYSTEM_IDS[index - 1], "GBA")
        self.assertEqual(SYSTEM_IDS[index + 1], "NDS")

    def test_the_usual_folder_names(self):
        for name in ("Pokemon Mini", "pokemini", "Nintendo Pokemon Mini", "pokemon_mini"):
            self.assertEqual(console_for_folder_name(name), "POKEMINI", name)

    def test_placeholders_are_scanned(self):
        with TemporaryDirectory() as tmp:
            games = Path(tmp) / "Pokemon Mini"
            games.mkdir()
            for name in ("Pinball.min", "Puzzle.min", "notes.txt"):
                (games / name).write_bytes(b"placeholder")
            found = RomScanner(tmp).scan_console("POKEMINI")
            self.assertEqual(sorted(Path(rom["path"]).name for rom in found), ["Pinball.min", "Puzzle.min"])
            self.assertEqual({rom["console"] for rom in found}, {"POKEMINI"})


class TheRulesOfTheConsoleTests(unittest.TestCase):
    """Every rule the Game Boy has, decided for the Pokémon Mini."""

    def test_the_bios_is_optional(self):
        entry = bios_catalog.CONSOLE_BIOS_REQUIREMENTS["POKEMINI"]
        self.assertEqual(entry["required"], [])
        self.assertEqual([item["file"] for item in entry["optional"]], ["bios.min"])

    def test_the_rules_it_shares_with_the_game_boy(self):
        self.assertIn("POKEMINI", shaders.HANDHELD_SHADER_CONSOLES)
        self.assertNotIn("POKEMINI", REWIND_HEAVY_SYSTEMS)
        # Not in the shipped dump list yet: every game would be "Not recognized".
        self.assertFalse(Identifier.applies_to("POKEMINI"))
        self.assertEqual(CONSOLE_COVER_ASPECTS["POKEMINI"], 0.98)

    def test_achievements_by_the_whole_file(self):
        self.assertEqual(cheevos_hash.RA_CONSOLE_IDS["POKEMINI"], 24)
        self.assertIn("POKEMINI", cheevos_hash.PLAIN_SYSTEMS)

    def test_what_is_off(self):
        self.assertFalse(cheats.offered("POKEMINI"))
        self.assertFalse(netplay.console_allowed("POKEMINI"))
        self.assertEqual(controller_types_for("POKEMINI"), ())
        self.assertNotIn(".min", file_types.REGISTERED)
        self.assertIn(".min", file_types.EXCLUDED)

    def test_its_place_on_the_shelf_and_in_screenscraper(self):
        self.assertEqual(big_picture_shelf.short_name("POKEMINI"), "MINI")
        self.assertEqual(big_picture_shelf.shelf_color("POKEMINI"), "#2F4F86")
        self.assertEqual(screenscraper.SYSTEM_ID_MAP["POKEMINI"], 211)

    def test_its_buttons(self):
        actions = get_actions_for_console("POKEMINI")
        self.assertEqual(
            actions[:8], ["up", "down", "left", "right", "a", "b", "l1", "r1"]
        )
        self.assertIn("select", actions)
        self.assertNotIn("x", actions)
        self.assertNotIn("POKEMINI", ANALOG_STICK_CONSOLES | RIGHT_STICK_CONSOLES)

    def test_a_cartridge_with_a_label(self):
        self.assertFalse(cartridge_render.shows_cover("POKEMINI"))
        self.assertIn("POKEMINI", cartridge_render.label_consoles())


if __name__ == "__main__":
    unittest.main()
