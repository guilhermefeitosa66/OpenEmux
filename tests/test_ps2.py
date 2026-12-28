"""The PlayStation 2, played with pcsx2 (issue 1415), outside the UI."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from openemux.core import (
    archives,
    bezels,
    big_picture_shelf,
    bios_catalog,
    bios_folder,
    bios_importer,
    bios_manager,
    cartridge_render,
    cheats,
    cheevos_hash,
    core_options,
    hw_driver,
    library_layout,
    netplay,
    save_backup,
    screenscraper,
)
from openemux.core.core_options import CoreOptionsStore
from openemux.core.identity import Identifier
from openemux.core.input_actions import ANALOG_STICK_CONSOLES, RIGHT_STICK_CONSOLES, get_actions_for_console
from openemux.core.input_profiles import ANALOG_NATIVE_CONSOLES
from openemux.core.library_layout import console_for_folder_name
from openemux.core.platform import CORE_SUFFIX, normalize_core_filename
from openemux.core.retroarch_launcher import REWIND_HEAVY_SYSTEMS, RetroArchLauncher
from openemux.core.rom_importer import EXTENSION_TO_SYSTEMS
from openemux.core.scanner import RomScanner
from openemux.core.scraper import COVER_ART, LABEL_ART
from openemux.core.share.manifest import bios_files
from openemux.core.systems import (
    SYSTEM_IDS,
    curated_core_filenames,
    get_runtime_core_candidates,
    get_supported_extensions,
    get_system_display_name,
    get_thumbnail_system,
    resolve_system_id,
)
from tests.test_retroarch_launcher import _close_log, _DummyConfig

PCSX2 = f"pcsx2_libretro{CORE_SUFFIX}"


def _bios(path, at=0x2700):
    """A made-up file with pcsx2's mark of a BIOS, a ROM directory entry
    named RESET, ``at`` bytes in: no real BIOS byte in it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\0" * at + b"RESET\0\0\0\0\0" + b"\0" * 6 + b"\0" * 64)
    return path


def _not_bios(path, data=b"not a bios" * 100):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _echo(key, **kwargs):
    """A stand-in for the UI's ``t``: the key and its arguments."""
    return f"{key}|" + "|".join(f"{name}={value}" for name, value in sorted(kwargs.items()))


class _Config:
    def __init__(self, roms):
        self.roms = Path(roms)

    def get_roms_path(self):
        return self.roms

    def get_console_bios_dir(self, system_id):
        return library_layout.bios_dir(self.roms, resolve_system_id(system_id))


class TheEntryTests(unittest.TestCase):
    def test_the_entry(self):
        for name in ("PS2", "ps2", "playstation2", "sonyplaystation2"):
            self.assertEqual(resolve_system_id(name), "PS2", name)
        self.assertEqual(resolve_system_id("PS"), "PS")
        self.assertEqual(get_system_display_name("PS2"), "PlayStation 2")
        self.assertEqual(get_supported_extensions("PS2"), [".iso", ".chd", ".cso", ".cue", ".bin", ".m3u"])
        self.assertEqual(get_thumbnail_system("PS2"), "Sony - PlayStation 2")

    def test_it_comes_right_after_the_playstation(self):
        self.assertEqual(SYSTEM_IDS[SYSTEM_IDS.index("PS") + 1], "PS2")

    def test_pcsx2_is_the_only_core_and_comes_with_the_others(self):
        pcsx2 = normalize_core_filename("pcsx2_libretro.so")
        self.assertEqual(get_runtime_core_candidates("PS2"), [pcsx2])
        self.assertIn(pcsx2, curated_core_filenames())

    def test_the_usual_folder_names_are_the_ps2(self):
        for name in ("PS2", "ps2", "PlayStation 2", "Sony PlayStation 2", "sony_playstation_2"):
            self.assertEqual(console_for_folder_name(name), "PS2", name)
        for name in ("PS", "PlayStation", "PSX"):
            self.assertEqual(console_for_folder_name(name), "PS", name)

    def test_placeholders_are_scanned_into_the_ps2_and_a_ps1_game_stays(self):
        for folder in ("PS2", "PlayStation 2"):
            with self.subTest(folder=folder), TemporaryDirectory() as tmp:
                games = Path(tmp) / folder
                games.mkdir()
                for name in ("One.iso", "Two.chd", "Three.cso", "No.elf", "No.img", "No.gz"):
                    (games / name).write_bytes(b"placeholder")
                ps1 = Path(tmp) / "PS"
                ps1.mkdir()
                (ps1 / "Old.chd").write_bytes(b"placeholder")
                found = RomScanner(tmp).scan_console("PS2")
                self.assertEqual(sorted(Path(rom["path"]).name for rom in found), ["One.iso", "Three.cso", "Two.chd"])
                self.assertEqual({rom["console"] for rom in found}, {"PS2"})
                self.assertEqual([Path(rom["path"]).name for rom in RomScanner(tmp).scan_console("PS")], ["Old.chd"])

    def test_a_shared_extension_offers_the_ps1_first_and_a_cso_the_psp(self):
        for ext in (".iso", ".chd", ".cue"):
            candidates = EXTENSION_TO_SYSTEMS[ext]
            self.assertEqual(candidates[:2], ["PS", "PS2"], ext)
        self.assertEqual(EXTENSION_TO_SYSTEMS[".bin"][:3], ["MD", "PS", "PS2"])
        self.assertEqual(EXTENSION_TO_SYSTEMS[".cso"], ["PSP", "PS2"])
        self.assertEqual(EXTENSION_TO_SYSTEMS[".m3u"], ["DC", "PS2"])


class TheRulesOfTheConsoleTests(unittest.TestCase):
    """Every rule the PlayStation has, decided for the PS2."""

    def test_the_rules_it_shares_with_the_ps1(self):
        self.assertIn("PS2", REWIND_HEAVY_SYSTEMS)
        self.assertIn("PS2", bezels.BEZEL_CONSOLES)
        self.assertFalse(archives.loads_archives_natively("PS2"))

    def test_what_is_off(self):
        self.assertFalse(netplay.console_allowed("PS2"))
        self.assertNotIn("PS2", cheevos_hash.RA_CONSOLE_IDS)
        self.assertFalse(cheats.offered("PS2"))
        self.assertFalse(cheats.offered("playstation2"))
        self.assertTrue(cheats.offered("PS"))

    def test_its_games_are_not_read_against_the_dump_list(self):
        # The shipped list has no PS2 dumps: reading gigabytes could only end
        # in "Not recognized".
        self.assertFalse(Identifier.applies_to("PS2"))
        self.assertTrue(Identifier.applies_to("PS"))

    def test_its_place_on_the_shelf_and_in_screenscraper(self):
        self.assertEqual(big_picture_shelf.short_name("PS2"), "PS2")
        self.assertEqual(big_picture_shelf.shelf_color("PS2"), "#2B3046")
        self.assertEqual(screenscraper.SYSTEM_ID_MAP["PS2"], 58)

    def test_the_dualshock_2(self):
        actions = get_actions_for_console("PS2")
        for action in ("up", "a", "b", "x", "y", "l1", "r1", "l2", "r2", "l3", "r3",
                       "start", "select", "l_up", "r_up"):
            self.assertIn(action, actions)
        self.assertNotIn("l3", get_actions_for_console("PS"))
        for consoles in (ANALOG_STICK_CONSOLES, RIGHT_STICK_CONSOLES, ANALOG_NATIVE_CONSOLES):
            self.assertIn("PS2", consoles)

    def test_pcsx2_draws_with_opengl_on_the_core_driver(self):
        self.assertEqual(core_options.fixed_options(PCSX2, "PS2"), {"pcsx2_renderer": "OpenGL"})
        self.assertEqual(core_options.fixed_options(PCSX2, "PS"), {})
        self.assertEqual(hw_driver.KNOWN_DRIVERS["pcsx2"], "glcore")


class TheCaseFrameTests(unittest.TestCase):
    """A DVD case whose window shows the box art (the Android CartFrame.cover)."""

    def test_the_case_shows_the_cover(self):
        self.assertTrue(cartridge_render.shows_cover("PS2"))
        self.assertTrue(cartridge_render.shows_cover("ps2"))
        self.assertFalse(cartridge_render.shows_cover("SFC"))
        self.assertEqual(cartridge_render.window_art_kind("PS2"), COVER_ART)
        self.assertEqual(cartridge_render.window_art_kind("SFC"), LABEL_ART)

    def test_no_label_is_fetched_for_it(self):
        self.assertIn("PS2", cartridge_render.consoles_with_frames())
        labels = cartridge_render.label_consoles()
        self.assertNotIn("PS2", labels)
        self.assertIn("SFC", labels)
        self.assertEqual(
            labels,
            [c for c in cartridge_render.consoles_with_frames() if c not in cartridge_render.COVER_FRAME_CONSOLES],
        )

    def test_the_frame_comes_in_every_color_and_see_through(self):
        colors = cartridge_render.frame_colors_for("PS2")
        self.assertEqual(len(colors), len(cartridge_render.frame_colors_for("N3DS")))
        self.assertIn(cartridge_render.CLEAR_COLOR_ID, colors)


class ThePS2BiosCheckTests(unittest.TestCase):
    def setUp(self):
        self._dir = TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.base = Path(self._dir.name)

    def test_a_file_with_the_reset_entry_is_a_bios(self):
        self.assertTrue(bios_folder.looks_like_ps2_bios(_bios(self.base / "any name.bin")))
        self.assertTrue(bios_folder.looks_like_ps2_bios(_bios(self.base / "late.bin", at=200_000 * 16)))

    def test_anything_else_is_not(self):
        self.assertFalse(bios_folder.looks_like_ps2_bios(_not_bios(self.base / "text.bin")))
        # RESET off the 16-byte grid is no directory entry.
        self.assertFalse(bios_folder.looks_like_ps2_bios(_bios(self.base / "odd.bin", at=3)))
        self.assertFalse(bios_folder.looks_like_ps2_bios(self.base / "missing.bin"))
        self.assertFalse(bios_folder.looks_like_ps2_bios(self.base))

    def test_only_the_first_8_mib_are_read(self):
        far = _bios(self.base / "far.bin", at=bios_folder.ROMDIR_SCAN_BYTES)
        self.assertFalse(bios_folder.looks_like_ps2_bios(far))

    def test_a_file_too_large_to_be_one_is_not_opened(self):
        big = _bios(self.base / "big.iso")
        with open(big, "ab") as handle:
            handle.truncate(bios_folder.MAX_BYTES + 1)
        self.assertFalse(bios_folder.looks_like_ps2_bios(big))

    def test_a_file_that_cannot_be_read_is_not_one(self):
        path = _bios(self.base / "locked.bin")
        with patch("builtins.open", side_effect=PermissionError("denied")):
            self.assertFalse(bios_folder.looks_like_ps2_bios(path))

    def test_the_files_of_a_folder(self):
        entry = bios_catalog.folder_entry("PS2")
        _bios(self.base / "b.bin")
        _bios(self.base / "a.bin")
        _bios(self.base / ".hidden.bin")
        _not_bios(self.base / "readme.txt")
        self.assertEqual(bios_folder.bios_files_in(self.base, entry), ["a.bin", "b.bin"])
        self.assertEqual(bios_folder.bios_files_in(self.base / "nowhere", entry), [])


class TheBiosTests(unittest.TestCase):
    """A BIOS of the player's own, any name, in pcsx2/bios/."""

    def setUp(self):
        self._dir = TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.roms = Path(self._dir.name)
        (self.roms / "PS2").mkdir()
        self.config = _Config(self.roms)
        self.folder = self.roms / "PS2" / "bios" / "pcsx2" / "bios"

    def test_the_catalog_entry(self):
        entry = bios_catalog.folder_entry("PS2")
        self.assertEqual(entry["folder"], "pcsx2/bios")
        self.assertEqual(entry["folder"], bios_catalog.bios_system_subdir("PS2"))
        self.assertEqual(entry["shown"], list(bios_catalog.PS2_BIOS_NAMES))
        self.assertTrue(bios_catalog.is_folder_entry(entry))
        self.assertIsNone(bios_catalog.folder_entry("PS"))
        self.assertIsNone(bios_catalog.folder_entry("FC"))
        self.assertEqual(bios_catalog.get_required_for_core("PS2", PCSX2), [entry])
        self.assertTrue(bios_catalog.core_reads_bios_folder("PS2", PCSX2))
        self.assertEqual(bios_catalog.get_console_bios_union("PS2")["required"], [entry])
        self.assertEqual(bios_manager.get_console_bios_dir(self.config, "PS2"), self.folder)

    def test_missing_until_a_bios_is_in_the_folder(self):
        missing = bios_manager.find_missing_required_for_core(self.config, "PS2", PCSX2)
        self.assertEqual(missing, [" | ".join([*bios_catalog.PS2_BIOS_NAMES, "pcsx2/bios/*"])])
        self.assertFalse(self.folder.exists(), "a check never creates the folder")
        _not_bios(self.folder / "notes.txt")
        _bios(self.folder / ".hidden.bin")
        self.assertEqual(len(bios_manager.find_missing_required_for_core(self.config, "PS2", PCSX2)), 1)
        _bios(self.folder / "my own dump.bin")
        self.assertEqual(bios_manager.find_missing_required_for_core(self.config, "PS2", PCSX2), [])

    def test_the_screens_name_the_files_and_the_folder(self):
        missing = bios_manager.find_missing_required_for_core(self.config, "PS2", PCSX2, t=_echo)
        self.assertEqual(missing, [_echo(
            "bios.named_or_any_in", names=" / ".join(bios_catalog.PS2_BIOS_NAMES), folder="pcsx2/bios/")])

    def test_the_status_row(self):
        _bios(self.folder / "mine.bin")
        status = bios_manager.scan_console_bios_status(self.config, "PS2")
        [row] = status["required"]
        self.assertTrue(row["present"])
        self.assertEqual(row["present_files"], ["mine.bin"])
        self.assertEqual(row["missing_files"], [])
        self.assertEqual(row["kind"], "folder")
        self.assertEqual(row["names"], list(bios_catalog.PS2_BIOS_NAMES))
        self.assertIn("PS2", bios_manager.scan_all_bios_status(self.config))
        self.assertEqual(bios_manager.describe_entry(row, _echo).split("|")[0], "bios.named_or_any_in")
        other = {"kind": "any_of", "label": "a | b"}
        self.assertEqual(bios_manager.describe_entry(other, _echo), "a | b")

    def test_an_import_keeps_the_files_own_name(self):
        source = _bios(self.roms / "picked" / "SCPH-39001.BIN")
        summary = bios_importer.import_bios_files([source], self.config, "PS2")
        self.assertEqual(summary["imported"], [{"source": str(source), "name": "SCPH-39001.BIN", "replaced": False}])
        self.assertTrue((self.folder / "SCPH-39001.BIN").is_file())

    def test_a_file_that_is_no_bios_is_not_imported(self):
        source = _not_bios(self.roms / "picked" / "game.iso")
        summary = bios_importer.import_bios_files([source, self.roms / "picked"], self.config, "PS2")
        self.assertEqual(summary["imported"], [])
        self.assertEqual([r["reason"] for r in summary["rejected"]], [bios_importer.REASON_NOT_BIOS] * 2)
        self.assertFalse(self.folder.exists())

    def test_another_consoles_import_still_goes_by_name(self):
        source = _bios(self.roms / "picked" / "SCPH-39001.BIN")
        summary = bios_importer.import_bios_files([source], self.config, "PS")
        self.assertEqual(summary["rejected"][0]["reason"], bios_importer.REASON_UNKNOWN)

    def test_the_import_summary_says_any_name_works(self):
        self.assertEqual(
            bios_importer.bios_import_body(_echo, "PS2"), _echo("bios.import.body_folder", console="PlayStation 2"))
        body = bios_importer.bios_import_body(_echo, "PS")
        self.assertTrue(body.startswith("bios.import.body|"))
        self.assertIn("scph5501.bin", body)

    def test_the_names_are_suggestions_only(self):
        # Never offered over Share nearby, never matched on import, never a
        # name another console's file could be taken for.
        self.assertEqual(bios_importer.console_bios_names("PS2"), [])
        _bios(self.folder / "ps2-0230a-20080220.bin")
        self.assertEqual(bios_files(self.roms, "PS2"), [])
        self.assertEqual(bios_importer.consoles_expecting("ps2-0230a-20080220.bin"), [])

    def test_a_save_backup_leaves_the_bios_dumps_out(self):
        _bios(self.folder / "mine.bin")
        self.assertEqual(save_backup._core_system_files(self.roms, "PS2"), [])


class TheMemoryCardTests(unittest.TestCase):
    """pcsx2's memory cards are one shared set in the save history."""

    def test_the_memory_cards_are_a_shared_set(self):
        from openemux.core import save_history

        with TemporaryDirectory() as tmp:
            games = Path(tmp) / "PS2"
            cards = games / "pcsx2" / "memcards"
            cards.mkdir(parents=True)
            for name in ("Mcd001.ps2", "Mcd002.ps2", "Game.ps2"):
                (cards / name).write_bytes(b"x")
            game, shared = save_history.save_sets_for_rom(games / "Game.iso", "PS2")
            self.assertEqual(shared.kind, save_history.KIND_SHARED)
            self.assertEqual(sorted(shared.files()), ["Game.ps2", "Mcd001.ps2", "Mcd002.ps2"])
            self.assertEqual(game.files(), {})


class TheLaunchTests(unittest.TestCase):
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

    def test_the_command_runs_pcsx2_on_the_opengl_core_driver(self):
        cfg = _DummyConfig(self.base, self.base / "retroarch", self.base / PCSX2)
        cfg.core_options = CoreOptionsStore(self.base / "core_options.config")
        launcher = RetroArchLauncher(self.base, cfg)
        for name in ("retroarch", PCSX2):
            (self.base / name).write_text("", encoding="utf-8")
        # What the buildbot's .info for the core says: legacy GL listed too.
        (self.base / PCSX2).with_suffix(".info").write_text(
            'required_hw_api = "Direct3D >= 11.0 | OpenGL Core >= 3.3 | OpenGL >= 3.0"\n', encoding="utf-8")
        with patch("openemux.core.retroarch_launcher.subprocess.Popen") as popen:
            popen.return_value = Mock()
            proc, error = launcher.launch_process("/tmp/Game.iso", "PS2", check_bios=False)
            _close_log(proc)
            cmd = popen.call_args[0][0]
        self.assertIsNone(error)
        self.assertIn(str(self.base / PCSX2), cmd)
        override = Path(cmd[cmd.index("--appendconfig") + 1]).read_text(encoding="utf-8")
        self.assertIn('video_driver = "glcore"', override)
        options = core_options.read_options_file(
            Path(override.split('core_options_path = "')[1].split('"')[0]))
        self.assertEqual(options["pcsx2_renderer"], "OpenGL")


if __name__ == "__main__":
    unittest.main()
