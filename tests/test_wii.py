"""The Nintendo Wii, played with dolphin (issue 1513), outside the UI.

Every disc here is synthetic: a few bytes with the header fields the code
reads, never a real game's header or dump.
"""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from openemux.core import (
    archives,
    bezels,
    big_picture_shelf,
    bios_catalog,
    cartridge_render,
    cheats,
    cheevos_hash,
    core_options,
    disc_header,
    file_types,
    netplay,
    save_history,
    screenscraper,
    wii_controllers,
)
from openemux.core.core_options import CoreOptionsStore
from openemux.core.identity import Identifier
from openemux.core.input_actions import ANALOG_STICK_CONSOLES, RIGHT_STICK_CONSOLES, get_actions_for_console
from openemux.core.input_profiles import (
    ANALOG_NATIVE_CONSOLES,
    controller_default_is_automatic,
    controller_type_text_keys,
    controller_types_for,
    normalize_controller_type,
)
from openemux.core.library_layout import console_for_folder_name
from openemux.core.platform import CORE_SUFFIX, normalize_core_filename
from openemux.core.retroarch_launcher import REWIND_HEAVY_SYSTEMS, RetroArchLauncher
from openemux.core.rom_importer import (
    EXTENSION_TO_SYSTEMS,
    collect_ambiguous_extensions,
    detect_console,
    import_roms,
)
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
from tests.test_retroarch_launcher import _DummyConfig

DOLPHIN = f"dolphin_libretro{CORE_SUFFIX}"


def _u32(value):
    return value.to_bytes(4, "big")


def _plain(game_id=b"ABCE01", wii=True, size=0x60):
    """A made-up plain disc image: a game id and the console's magic."""
    head = bytearray(size)
    head[0:6] = game_id
    if wii:
        head[0x18:0x1C] = _u32(0x5D1C9EA3)
    else:
        head[0x1C:0x20] = _u32(0xC2339F3D)
    return bytes(head)


def _container(magic=b"RVZ\x01", disc_type=2, game_id=b"ABCE01"):
    """A made-up RVZ/WIA file: its disc type, then its copy of the disc header."""
    head = bytearray(0x58 + 0x80)
    head[0:4] = magic
    head[0x48:0x4C] = _u32(disc_type)
    head[0x58:0x58 + 6] = game_id
    return bytes(head)


def _wbfs(game_id=b"ABCE01", shift=9):
    head = bytearray((1 << 9) + 0x20)
    head[0:4] = b"WBFS"
    head[8] = shift
    head[512:518] = game_id
    return bytes(head)


def _ciso(disc):
    head = bytearray(0x8000)
    head[0:4] = b"CISO"
    return bytes(head) + disc


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


class TheEntryTests(unittest.TestCase):
    def test_the_entry(self):
        for name in ("WII", "wii", "nintendowii"):
            self.assertEqual(resolve_system_id(name), "WII", name)
        self.assertEqual(get_system_display_name("WII"), "Nintendo Wii")
        self.assertEqual(get_supported_extensions("WII"), [".wbfs", ".iso", ".rvz", ".wia", ".ciso"])
        self.assertEqual(get_thumbnail_system("WII"), "Nintendo - Wii")
        self.assertEqual(get_runtime_core_candidates("WII"), [normalize_core_filename("dolphin_libretro.so")])

    def test_it_comes_right_after_the_gamecube(self):
        self.assertEqual(SYSTEM_IDS[SYSTEM_IDS.index("GC") + 1], "WII")

    def test_the_gamecube_also_takes_wia(self):
        self.assertIn(".wia", get_supported_extensions("GC"))

    def test_the_usual_folder_names_are_the_wii(self):
        for name in ("Wii", "wii", "Nintendo Wii", "nintendo_wii"):
            self.assertEqual(console_for_folder_name(name), "WII", name)
        self.assertEqual(console_for_folder_name("GameCube"), "GC")

    def test_placeholders_in_the_folder_are_the_wii_whatever_their_header(self):
        with TemporaryDirectory() as tmp:
            games = Path(tmp) / "Wii"
            _write(games / "One.wbfs", b"placeholder")
            _write(games / "Two.rvz", _container(disc_type=1))
            _write(games / "Three.iso", b"placeholder")
            _write(games / "No.wad", b"placeholder")
            found = RomScanner(tmp).scan_console("WII")
            self.assertEqual(sorted(Path(rom["path"]).name for rom in found), ["One.wbfs", "Three.iso", "Two.rvz"])
            self.assertEqual({rom["console"] for rom in found}, {"WII"})

    def test_the_shared_extensions_offer_the_gamecube_first(self):
        self.assertEqual(EXTENSION_TO_SYSTEMS[".iso"][3:5], ["GC", "WII"])
        for ext in (".rvz", ".wia", ".ciso"):
            self.assertEqual(EXTENSION_TO_SYSTEMS[ext], ["GC", "WII"], ext)
        self.assertEqual(EXTENSION_TO_SYSTEMS[".wbfs"], ["WII"])


class TheDiscHeaderTests(unittest.TestCase):
    def test_a_plain_image(self):
        self.assertEqual(disc_header.nintendo_console(_plain(wii=True)), "WII")
        self.assertEqual(disc_header.nintendo_console(_plain(wii=False)), "GC")
        self.assertIsNone(disc_header.nintendo_console(b"\0" * 0x60))
        self.assertIsNone(disc_header.nintendo_console(b"short"))

    def test_rvz_and_wia_say_it_in_their_disc_type(self):
        for magic in (b"RVZ\x01", b"WIA\x01"):
            self.assertEqual(disc_header.nintendo_console(_container(magic, 1)), "GC")
            self.assertEqual(disc_header.nintendo_console(_container(magic, 2)), "WII")
            self.assertIsNone(disc_header.nintendo_console(_container(magic, 7)))
            self.assertIsNone(disc_header.nintendo_console(magic + b"\0" * 8))

    def test_a_ciso_says_it_past_its_block_map(self):
        self.assertEqual(disc_header.nintendo_console(_ciso(_plain(wii=True))), "WII")
        self.assertEqual(disc_header.nintendo_console(_ciso(_plain(wii=False))), "GC")
        self.assertIsNone(disc_header.nintendo_console(b"CISO" + b"\0" * 0x60))
        with TemporaryDirectory() as tmp:
            path = _write(Path(tmp) / "Disc.ciso", _ciso(_plain(wii=True)))
            self.assertEqual(disc_header.read_console(path), "WII")

    def test_a_wbfs_is_always_the_wii(self):
        self.assertEqual(disc_header.nintendo_console(b"WBFS"), "WII")

    def test_a_file_is_read_by_its_first_bytes(self):
        with TemporaryDirectory() as tmp:
            path = _write(Path(tmp) / "Disc.iso", _plain(wii=False) + b"\0" * 4096)
            self.assertEqual(disc_header.read_console(path), "GC")

    def test_an_unreadable_file_is_unknown(self):
        with TemporaryDirectory() as tmp:
            self.assertIsNone(disc_header.read_console(Path(tmp) / "missing.iso"))
            self.assertIsNone(disc_header.read_wii_game_id(Path(tmp) / "missing.iso"))

    def test_the_game_id_of_every_container(self):
        self.assertEqual(disc_header.wii_game_id(_plain(b"SMNE01")), "SMNE01")
        self.assertEqual(disc_header.wii_game_id(_container(b"RVZ\x01", 2, b"SUKP01")), "SUKP01")
        self.assertEqual(disc_header.wii_game_id(_container(b"WIA\x01", 2, b"RMCJ01")), "RMCJ01")
        self.assertEqual(disc_header.wii_game_id(_wbfs(b"SF8E01")), "SF8E01")
        self.assertEqual(disc_header.wii_game_id(_ciso(_plain(b"R8PE01"))), "R8PE01")

    def test_no_game_id_where_there_is_no_wii_disc(self):
        self.assertIsNone(disc_header.wii_game_id(_plain(wii=False)))
        self.assertIsNone(disc_header.wii_game_id(_container(b"RVZ\x01", 1)))
        self.assertIsNone(disc_header.wii_game_id(_ciso(_plain(wii=False))))
        self.assertIsNone(disc_header.wii_game_id(b"\0" * 0x60))

    def test_a_wbfs_with_an_odd_sector_size_or_cut_short(self):
        self.assertIsNone(disc_header.wii_game_id(_wbfs(shift=8)))
        self.assertIsNone(disc_header.wii_game_id(_wbfs(shift=13)))
        self.assertIsNone(disc_header.wii_game_id(b"WBFS"))
        self.assertIsNone(disc_header.wii_game_id(_wbfs()[:515]))

    def test_an_id_that_is_not_letters_and_digits_is_none(self):
        self.assertIsNone(disc_header.wii_game_id(_plain(b"AB\0E01")))
        self.assertIsNone(disc_header.wii_game_id(_plain(b"abce01")))

    def test_the_game_id_read_from_a_file(self):
        with TemporaryDirectory() as tmp:
            path = _write(Path(tmp) / "Disc.wbfs", _wbfs(b"SMNE01") + b"\0" * 64)
            self.assertEqual(disc_header.read_wii_game_id(path), "SMNE01")


class TheImportTests(unittest.TestCase):
    def setUp(self):
        self._dir = TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.src = Path(self._dir.name) / "downloads"
        self.roms = Path(self._dir.name) / "roms"

    def test_the_header_decides_between_the_gamecube_and_the_wii(self):
        wii = _write(self.src / "A.iso", _plain(wii=True))
        cube = _write(self.src / "B.iso", _plain(wii=False))
        rvz = _write(self.src / "C.rvz", _container(disc_type=2))
        ciso = _write(self.src / "F.ciso", _ciso(_plain(wii=False)))
        self.assertEqual(detect_console(wii), ["WII"])
        self.assertEqual(detect_console(cube), ["GC"])
        self.assertEqual(detect_console(rvz), ["WII"])
        self.assertEqual(detect_console(ciso), ["GC"])

    def test_a_disc_the_header_cannot_tell_keeps_the_extension_order(self):
        other = _write(self.src / "Other.iso", b"\0" * 0x60)
        ciso = _write(self.src / "D.ciso", b"CISO" + b"\0" * 0x60)
        self.assertEqual(detect_console(other), EXTENSION_TO_SYSTEMS[".iso"])
        self.assertEqual(detect_console(ciso), ["GC", "WII"])
        # An extension only the GameCube has is never opened.
        cube_only = _write(self.src / "E.gcm", _plain(wii=True))
        self.assertEqual(detect_console(cube_only), ["GC"])

    def test_only_the_discs_the_header_cannot_tell_are_asked_about(self):
        _write(self.src / "Wii.iso", _plain(wii=True))
        _write(self.src / "Cube.iso", _plain(wii=False))
        self.assertEqual(collect_ambiguous_extensions([self.src]), {})
        _write(self.src / "Ps2.iso", b"\0" * 0x60)
        self.assertIn(".iso", collect_ambiguous_extensions([self.src]))

    def test_the_header_wins_over_the_answer_for_the_extension(self):
        _write(self.src / "Wii.iso", _plain(wii=True))
        _write(self.src / "Cube.iso", _plain(wii=False))
        _write(self.src / "Ps2.iso", b"\0" * 0x60)
        result = import_roms([str(self.src)], self.roms, console_overrides={".iso": "PS2"})
        self.assertEqual(len(result["imported"]), 3)
        placed = {path.name: path.parent.name for path in self.roms.rglob("*.iso")}
        self.assertEqual(placed["Wii.iso"], "WII")
        self.assertEqual(placed["Cube.iso"], "GC")
        self.assertEqual(placed["Ps2.iso"], "PS2")


class TheRulesOfTheConsoleTests(unittest.TestCase):
    """Every rule the GameCube has, decided for the Wii."""

    def test_the_rules_it_shares_with_the_gamecube(self):
        self.assertIn("WII", REWIND_HEAVY_SYSTEMS)
        self.assertIn("WII", archives.EXTRACT_ON_IMPORT_SYSTEMS)
        self.assertEqual(save_history.SHARED_SAVE_DIRS["WII"], ("User/Wii/title/00010000",))
        self.assertEqual(CONSOLE_COVER_ASPECTS["WII"], 0.71)
        for consoles in (ANALOG_STICK_CONSOLES, RIGHT_STICK_CONSOLES, ANALOG_NATIVE_CONSOLES):
            self.assertIn("WII", consoles)

    def test_what_is_off(self):
        self.assertNotIn("WII", bezels.BEZEL_CONSOLES)
        self.assertFalse(netplay.console_allowed("WII"))
        self.assertNotIn("WII", cheevos_hash.RA_CONSOLE_IDS)
        self.assertFalse(cheats.offered("WII"))
        self.assertFalse(Identifier.applies_to("WII"))
        self.assertNotIn("WII", bios_catalog.CONSOLE_BIOS_REQUIREMENTS)

    def test_its_place_on_the_shelf_and_in_screenscraper(self):
        self.assertEqual(big_picture_shelf.short_name("WII"), "Wii")
        self.assertEqual(big_picture_shelf.shelf_color("WII"), "#3E6F8C")
        self.assertEqual(screenscraper.SYSTEM_ID_MAP["WII"], 16)

    def test_a_wbfs_opens_with_the_app(self):
        self.assertEqual(file_types.REGISTERED[".wbfs"], "application/x-wii-rom")
        self.assertIn(".wbfs", file_types.OWN_GLOBS)

    def test_its_buttons(self):
        actions = get_actions_for_console("WII")
        for action in ("up", "a", "b", "x", "y", "l1", "r1", "l2", "r2", "r3", "start", "select", "l_up", "r_up"):
            self.assertIn(action, actions)
        self.assertNotIn("l3", actions)

    def test_the_case_shows_the_cover(self):
        self.assertTrue(cartridge_render.shows_cover("WII"))
        self.assertIn("WII", cartridge_render.consoles_with_frames())
        self.assertNotIn("WII", cartridge_render.label_consoles())

    def test_the_pointer_option_is_the_wiis_only(self):
        option = core_options.option_for_key(DOLPHIN, "dolphin_ir_mode", "WII")
        self.assertEqual(option.values, ["1", "2"])
        self.assertEqual(option.default, "1")
        self.assertEqual([o.key for o in core_options.advanced_options(DOLPHIN, "WII")], ["dolphin_ir_mode"])
        self.assertEqual(core_options.advanced_options(DOLPHIN, "GC"), [])


class TheControllerTableTests(unittest.TestCase):
    def test_the_types_are_the_cores_with_automatic_first(self):
        self.assertEqual([ident for ident, _label in controller_types_for("WII")], [769, 513, 1, 1025, 1537])
        self.assertTrue(controller_default_is_automatic("wii"))
        self.assertFalse(controller_default_is_automatic("PS"))
        self.assertEqual(
            controller_type_text_keys("WII"),
            ("input.controller_type.automatic", "input.controller_type.subtitle.wii"),
        )
        self.assertEqual(normalize_controller_type("1537", "WII"), 1537)
        self.assertIsNone(normalize_controller_type(517, "WII"))

    def test_the_shipped_table_reads_and_names_known_games(self):
        table = wii_controllers.table()
        self.assertGreater(len(table), 50)
        self.assertEqual(table["SMN"][0], wii_controllers.SIDEWAYS)
        self.assertEqual(table["RMC"][0], wii_controllers.CLASSIC)

    def test_a_table_that_cannot_be_read_is_empty(self):
        wii_controllers.table.cache_clear()
        self.addCleanup(wii_controllers.table.cache_clear)
        with patch.object(wii_controllers, "TABLE_PATH", Path("/nonexistent/controllers.txt")):
            with self.assertLogs("openemux.core.wii_controllers", level="WARNING"):
                self.assertEqual(wii_controllers.table(), {})

    def test_parsing_leaves_out_every_doubtful_line(self):
        games = wii_controllers.parse(
            "# a comment\n"
            "ABC classic nunchuk classic   # duplicate kept once\n"
            "AB sideways\n"
            "abc sideways\n"
            "XYZ sideways lightgun\n"
            "QRS\n"
            "\n"
            "R2D remote\n"
        )
        self.assertEqual(games, {"ABC": (wii_controllers.CLASSIC, wii_controllers.NUNCHUK), "R2D": (wii_controllers.REMOTE,)})

    def test_automatic(self):
        games = {"SMN": (513, 769), "RMC": (1025, 1537)}
        self.assertEqual(wii_controllers.automatic("SMNE01", games), 513)
        self.assertEqual(wii_controllers.automatic("RMCP01", games), 1025)
        self.assertEqual(wii_controllers.automatic("ZZZE01", games), wii_controllers.NUNCHUK)
        self.assertEqual(wii_controllers.automatic(None, games), wii_controllers.NUNCHUK)
        self.assertEqual(wii_controllers.automatic("SM", games), wii_controllers.NUNCHUK)

    def test_a_choice_wins_over_automatic(self):
        games = {"SMN": (513,)}
        self.assertEqual(wii_controllers.device(1025, "SMNE01", games), 1025)
        self.assertEqual(wii_controllers.device("1", "SMNE01", games), 1)
        self.assertEqual(wii_controllers.device(None, "SMNE01", games), 513)
        self.assertEqual(wii_controllers.device(517, "SMNE01", games), 513)
        self.assertEqual(wii_controllers.device("junk", None, games), wii_controllers.NUNCHUK)

    def test_how_a_game_holds_the_remote(self):
        games = {"SUK": (513,), "SUP": (1,), "RHA": (1, 769), "MIX": (513, 1), "RSB": (1025,)}
        self.assertEqual(wii_controllers.held("SUKE01", games), 513)
        self.assertEqual(wii_controllers.held("SUPE01", games), 1)
        self.assertEqual(wii_controllers.held("RHAE01", games), 1)
        self.assertIsNone(wii_controllers.held("MIXE01", games))
        self.assertIsNone(wii_controllers.held("RSBE01", games))
        self.assertIsNone(wii_controllers.held("ZZZE01", games))

    def test_the_dpad_turns_only_for_a_remote_held_the_other_way(self):
        games = {"SUK": (513,), "SUP": (1,)}
        self.assertEqual(wii_controllers.dpad_turn(1, "SUKE01", games), 1)
        self.assertEqual(wii_controllers.dpad_turn(513, "SUPE01", games), 3)
        self.assertEqual(wii_controllers.dpad_turn(513, "SUKE01", games), 0)
        self.assertEqual(wii_controllers.dpad_turn(1, "SUPE01", games), 0)
        self.assertEqual(wii_controllers.dpad_turn(769, "SUKE01", games), 0)
        self.assertEqual(wii_controllers.dpad_turn(1, None, games), 0)

    def test_turning_the_dpad_binds(self):
        binds = {
            "input_player1_up": '"up"', "input_player1_right": '"right"',
            "input_player1_down": '"down"', "input_player1_left": '"left"',
            "input_player1_up_btn": '"h0up"', "input_player1_a": '"x"',
        }
        turned = wii_controllers.turned_dpad(binds, 1)
        # What is pressed as Up reaches the core as Right, and so on round.
        self.assertEqual(turned["input_player1_right"], '"up"')
        self.assertEqual(turned["input_player1_down"], '"right"')
        self.assertEqual(turned["input_player1_left"], '"down"')
        self.assertEqual(turned["input_player1_up"], '"left"')
        self.assertEqual(turned["input_player1_right_btn"], '"h0up"')
        self.assertNotIn("input_player1_a", turned)
        back = wii_controllers.turned_dpad(binds, 3)
        self.assertEqual(back["input_player1_left"], '"up"')
        self.assertEqual(wii_controllers.turned_dpad(binds, 0), {})
        self.assertEqual(wii_controllers.turned_dpad(binds, 4), {})

    def test_an_unbound_direction_turns_into_an_unbound_one(self):
        # Up unbound: Right must not keep the right arrow while Down gets it.
        binds = {"input_player1_right": '"right"', "input_player1_down": '"down"', "input_player1_left": '"left"'}
        turned = wii_controllers.turned_dpad(binds, 1)
        self.assertEqual(turned["input_player1_right"], '"nul"')
        self.assertEqual(turned["input_player1_down"], '"right"')
        self.assertEqual(sorted(turned.values()).count('"right"'), 1)
        # A kind of bind with none of the four is left alone.
        self.assertNotIn("input_player1_up_btn", turned)
        self.assertEqual(
            wii_controllers.turned_dpad({"input_player2_up_btn": '"h0up"'}, 1, player=2),
            {"input_player2_right_btn": '"h0up"', "input_player2_down_btn": '"nul"',
             "input_player2_left_btn": '"nul"', "input_player2_up_btn": '"nul"'},
        )


class TheLaunchTests(unittest.TestCase):
    def setUp(self):
        self._dir = TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.base = Path(self._dir.name)
        self.config = _DummyConfig(self.base, self.base / "retroarch", self.base / DOLPHIN)
        self.launcher = RetroArchLauncher(self.base, self.config)
        self.config.input_profile = {
            "active_device": "keyboard",
            "devices": {
                "keyboard": {"type": "keyboard", "bindings": {"up": "up", "right": "right", "down": "down", "left": "left"}},
                "gamepad_p2": {"type": "gamepad", "bindings": {"up": "h0up"}, "enabled": True},
            },
        }

    def _override(self, console="WII", rom=None, data=None):
        rom_path = None
        if rom is not None:
            rom_path = _write(self.base / rom, data)
        path = self.launcher._write_runtime_override(console, rom_path=str(rom_path) if rom_path else None)
        return Path(path).read_text(encoding="utf-8")

    def test_automatic_gives_a_sideways_game_the_sideways_remote(self):
        text = self._override(rom="Mario.wbfs", data=_wbfs(b"SMNE01"))
        self.assertIn('input_libretro_device_p1 = "513"', text)
        self.assertIn('input_libretro_device_p2 = "513"', text)
        self.assertIn('input_player1_up = "up"', text)

    def test_the_devices_go_where_retroarch_reads_them(self):
        # RetroArch reads a port's device from a remap file only: from the
        # appended config alone dolphin kept the upright remote, and the
        # D-pad of New Super Mario Bros. Wii went Up = Left (Human QA).
        text = self._override(rom="Mario.wbfs", data=_wbfs(b"SMNE01"))
        folder = self.base / "runtime" / "remaps"
        self.assertIn(f'input_remapping_directory = "{folder}"', text)
        self.assertIn('auto_remaps_enable = "true"', text)
        self.assertIn('input_remap_sort_by_controller_enable = "false"', text)
        rmp = folder / "dolphin-emu" / "dolphin-emu.rmp"
        self.assertEqual(
            rmp.read_text(encoding="utf-8"),
            'input_libretro_device_p1 = "513"\ninput_libretro_device_p2 = "513"\n',
        )

    def test_another_consoles_launch_keeps_retroarchs_remaps(self):
        text = self._override(console="GC")
        self.assertNotIn("input_remapping_directory", text)

    def test_an_unlisted_or_unreadable_game_gets_the_nunchuk(self):
        self.assertIn('input_libretro_device_p1 = "769"', self._override(rom="Other.iso", data=_plain(b"ZZZE01")))
        self.assertIn('input_libretro_device_p1 = "769"', self._override())

    def test_the_upright_remote_in_a_sideways_game_turns_the_dpad(self):
        self.config.input_profile["controller_type"] = 1
        text = self._override(rom="Kirby.iso", data=_plain(b"SUKE01"))
        self.assertIn('input_libretro_device_p1 = "1"', text)
        self.assertIn('input_player1_right = "up"', text)
        self.assertIn('input_player1_up = "left"', text)
        # Player 2 holds the same remote, so the D-pad turns there too.
        self.assertIn('input_libretro_device_p2 = "1"', text)
        self.assertIn('input_player2_right_btn = "h0up"', text)

    def test_the_sideways_remote_in_an_upright_game_turns_it_back(self):
        self.config.input_profile["controller_type"] = 513
        text = self._override(rom="Party.iso", data=_plain(b"SUPE01"))
        self.assertIn('input_libretro_device_p1 = "513"', text)
        self.assertIn('input_player1_left = "up"', text)

    def test_other_consoles_get_nothing_of_it(self):
        self.assertEqual(self.launcher._wii_controller_overrides("GC", "/tmp/x.iso", {}), {})


class TheSaveStateTests(unittest.TestCase):
    """Saving a state froze a Wii game for good (issue 1513, Human QA)."""

    def setUp(self):
        self._dir = TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.base = Path(self._dir.name)
        for patcher in (
            patch("openemux.core.retroarch_launcher.IS_WINDOWS", False),
            patch("openemux.core.retroarch_launcher.IS_MACOS", False),
            patch.dict("openemux.core.retroarch_launcher.os.environ", {}, clear=True),
            patch.object(Path, "home", classmethod(lambda _cls: self.base)),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _options(self, console, opt_text=None):
        if opt_text is not None:
            opt = self.base / ".config" / "retroarch" / "config" / "dolphin-emu" / "dolphin-emu.opt"
            opt.parent.mkdir(parents=True)
            opt.write_text(opt_text, encoding="utf-8")
        cfg = _DummyConfig(self.base, self.base / "retroarch", self.base / DOLPHIN)
        cfg.core_options = CoreOptionsStore(self.base / "core_options.config")
        runtime = self.base / "runtime"
        runtime.mkdir(exist_ok=True)
        path = RetroArchLauncher(self.base, cfg)._write_core_options(console, DOLPHIN, runtime, "stamp")
        return core_options.read_options_file(path)

    def test_dolphin_runs_on_one_thread_for_both_consoles(self):
        # Dual core deadlocks in the core's retro_serialize_size: the state
        # is only safe when the frontend's thread is dolphin's CPU thread.
        for console in ("WII", "GC", "wii"):
            self.assertEqual(
                core_options.fixed_options(DOLPHIN, console), {"dolphin_main_cpu_thread": "disabled"})

    def test_every_launch_says_so_with_nothing_chosen(self):
        self.assertEqual(self._options("WII")["dolphin_main_cpu_thread"], "disabled")
        self.assertEqual(self._options("GC")["dolphin_main_cpu_thread"], "disabled")

    def test_dual_core_picked_in_retroarch_is_overruled(self):
        written = self._options(
            "WII", 'dolphin_ir_mode = "1"\ndolphin_main_cpu_thread = "enabled"\ndolphin_fastmem = "disabled"\n')
        self.assertEqual(written["dolphin_main_cpu_thread"], "disabled")
        self.assertEqual(written["dolphin_fastmem"], "disabled")

    def test_a_file_without_the_pointer_option_is_still_dolphins(self):
        # An older dolphin wrote no dolphin_ir_mode: its settings still carry
        # over, since every launch now replaces the file RetroArch reads.
        written = self._options("WII", 'dolphin_efb_scale = "x3"\n')
        self.assertEqual(written["dolphin_efb_scale"], "x3")
        self.assertEqual(written["dolphin_main_cpu_thread"], "disabled")
        self.assertEqual(core_options.options_folder(DOLPHIN), "dolphin-emu")


if __name__ == "__main__":
    unittest.main()
