"""Everything that reads or writes a console folder follows the layout (issue 1147)."""

import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from openemux.core import library_layout, paths
from openemux.core.portable_import import rewrite_rom_paths
from openemux.core.rom_importer import import_roms
from openemux.core.save_backup import _target_for, collect_battery_saves
from openemux.core.scanner import RomScanner
from openemux.core.scraper import (
    COVER_ART,
    art_dirs,
    find_local_art,
    forget_art_index,
    local_art_index,
    save_local_art,
)
from openemux.core.share.manifest import bios_files
from openemux.core.share.placement import _Planner


def _touch(path, data=b"x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


class _Root(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.root = self.base / "roms"
        self.root.mkdir()
        self.addCleanup(library_layout.forget)
        forget_art_index()
        self.addCleanup(forget_art_index)


class TheScannerTests(_Root):
    def test_every_folder_of_a_console_is_scanned(self):
        _touch(self.root / "SFC" / "A.sfc")
        _touch(self.root / "snes" / "B.smc")
        _touch(self.root / "snes" / "covers" / "C.sfc")
        _touch(self.root / "snes" / "labels" / "D.sfc")
        scanner = RomScanner(self.root)
        self.assertEqual([rom["name"] for rom in scanner.scan_console("SFC")], ["A", "B"])
        stamps = scanner.fingerprint("SFC")
        self.assertTrue(all(key.split("/")[0] in ("SFC", "snes") for key in stamps))

    def test_the_old_layout_keeps_its_fingerprint(self):
        (self.root / "SFC").mkdir()
        self.assertIn(".", RomScanner(self.root).fingerprint("SFC"))

    def test_a_console_without_a_folder(self):
        scanner = RomScanner(self.root)
        self.assertEqual(scanner.scan_console("GBA"), [])
        self.assertEqual(scanner.fingerprint("GBA"), {})
        self.assertEqual(scanner.console_path("GBA"), self.root / "GBA")

    def test_a_root_under_a_folder_called_bios_is_scanned(self):
        root = self.base / "Bios" / "covers" / "roms"
        _touch(root / "GB" / "Game.gb")
        self.assertEqual([rom["name"] for rom in RomScanner(root).scan_console("GB")], ["Game"])


class TheArtTests(_Root):
    def test_art_is_found_in_any_folder_and_written_to_the_primary(self):
        _touch(self.root / "SFC" / "covers" / "A.png")
        _touch(self.root / "snes" / "covers" / "B.png")
        _touch(self.root / "snes" / "covers" / "A.jpg")
        self.assertEqual(art_dirs(self.root, "SFC"), [self.root / "SFC" / "covers", self.root / "snes" / "covers"])
        index = local_art_index(self.root, "SFC", COVER_ART)
        self.assertEqual(index["A"], self.root / "SFC" / "covers" / "A.png")
        self.assertEqual(find_local_art(self.root, "SFC", "B"), self.root / "snes" / "covers" / "B.png")
        source = _touch(self.base / "new.png")
        saved = save_local_art(self.root, "GBA", "C", source)
        self.assertEqual(saved, self.root / "GBA" / "covers" / "C.png")

    def test_a_console_with_no_folder_has_no_art(self):
        self.assertEqual(art_dirs(self.root, "GBA"), [self.root / "GBA" / "covers"])
        self.assertEqual(local_art_index(self.root, "GBA"), {})


class TheBackupTests(_Root):
    def test_saves_are_collected_from_every_folder_and_restored_to_the_primary(self):
        _touch(self.root / "SFC" / "A.srm")
        _touch(self.root / "snes" / "B.srm")
        found = collect_battery_saves(self.root, ["SFC"])
        self.assertEqual([p.name for p in found["SFC"]], ["A.srm", "B.srm"])
        target = _target_for("saves/SFC/C.srm", self.base / "states", self.root)
        self.assertEqual(target.parent.resolve(), (self.root / "SFC").resolve())


    def test_saves_from_two_folders_keep_their_folder_in_the_backup(self):
        import zipfile

        from openemux.core.save_backup import export_saves

        _touch(self.root / "SFC" / "Mario.sfc")
        _touch(self.root / "SFC" / "Mario.srm", b"a")
        _touch(self.root / "snes" / "Mario.srm", b"b")
        target = self.base / "backup.zip"
        export_saves(target, self.base / "states", self.root, ["SFC"])
        names = sorted(n for n in zipfile.ZipFile(target).namelist() if n.startswith("saves/"))
        self.assertEqual(names, ["saves/SFC/Mario.srm", "saves/SFC/snes/Mario.srm"])
        states = self.base / "states"
        self.assertEqual(_target_for("saves/SFC/snes/Mario.srm", states, self.root).parent.resolve(),
                         (self.root / "snes").resolve())
        self.assertEqual(_target_for("saves/SFC/gone/Mario.srm", states, self.root).parent.resolve(),
                         (self.root / "SFC").resolve())


class TheImporterTests(_Root):
    def test_a_first_game_makes_the_primary_folder(self):
        (self.root / "snes").mkdir()
        source = _touch(self.base / "in" / "Game.sfc")
        import_roms([source], self.root)
        self.assertTrue((self.root / "snes" / "Game.sfc").is_file())
        self.assertFalse((self.root / "SFC").exists())


class TheShareTests(_Root):
    def test_the_receiver_uses_its_own_primary_folder(self):
        (self.root / "Super Nintendo").mkdir()
        planner = _Planner(self.root, self.base / "states", {}, {}, {}, [])
        self.assertEqual(planner.console_dir("SFC"), self.root / "Super Nintendo")

    def test_the_sender_reads_bios_from_the_primary(self):
        _touch(self.root / "psx" / "bios" / "SCPH5501.BIN")
        self.assertEqual([name for name, _path in bios_files(self.root, "PS")], ["scph5501.bin"])

    def test_bios_in_a_second_folder_is_sent_and_received_there(self):
        (self.root / "PS").mkdir()
        _touch(self.root / "psx" / "bios" / "SCPH5501.BIN")
        self.assertEqual([name for name, _path in bios_files(self.root, "PS")], ["scph5501.bin"])
        self.assertEqual(library_layout.bios_dir(self.root, "PS"), self.root / "psx" / "bios")


class TheStoreRewriteTests(unittest.TestCase):
    def test_every_store_keyed_by_rom_path_follows(self):
        with TemporaryDirectory() as tmp:
            config = Path(tmp)
            # Real absolute paths, in the stored form: "/roms/..." is not
            # absolute on Windows, and remap_path leaves those alone.
            old = paths.to_stored_path(config / "roms" / "SFC" / "A.sfc")
            new = paths.to_stored_path(config / "roms" / "snes" / "A.sfc")
            for name in ("game_metadata.json", "cheats.json", "play_history.json", "play_sessions.json"):
                (config / name).write_text(json.dumps({old: {"x": 1}}), encoding="utf-8")
            (config / "achievements.json").write_text(json.dumps({"roms": {old: 1}}), encoding="utf-8")
            # Each Dreamcast game's memory card (issue 1213).
            (config / "vmu_cards.json").write_text(json.dumps({"version": 1, "games": {old: 1}}), encoding="utf-8")
            (config / "playlists").mkdir()
            (config / "playlists" / "SFC.meta.json").write_text(json.dumps({"roms": {old: 1}}), encoding="utf-8")
            (config / "playlists" / "x.meta.json").write_text(json.dumps({"roms": []}), encoding="utf-8")
            (config / "playlists" / "SFC.list").write_text(old + "\n", encoding="utf-8")
            rewrite_rom_paths(config, [(old, new)])
            for name in ("game_metadata.json", "cheats.json", "play_history.json", "play_sessions.json"):
                self.assertEqual(list(json.loads((config / name).read_text())), [new], name)
            self.assertEqual(list(json.loads((config / "achievements.json").read_text())["roms"]), [new])
            self.assertEqual(list(json.loads((config / "vmu_cards.json").read_text())["games"]), [new])
            meta = json.loads((config / "playlists" / "SFC.meta.json").read_text())
            self.assertEqual(list(meta["roms"]), [new])
            self.assertEqual((config / "playlists" / "SFC.list").read_text().split(), [new])


class TheCommandLineTests(unittest.TestCase):
    def test_main_hands_the_undo_flag_over_without_gtk(self):
        from openemux import main

        with mock.patch.object(sys, "argv", ["openemux", "--undo-folder-op", "abc"]), \
             mock.patch("openemux.core.folder_ops.undo_from_command_line", return_value=0) as undo, \
             mock.patch.object(main, "prepare_process") as prepare:
            self.assertEqual(main.main(), 0)
        undo.assert_called_once_with("abc")
        prepare.assert_not_called()


if __name__ == "__main__":
    unittest.main()
