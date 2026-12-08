import unittest
from unittest import mock
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

from openemux.core import scanner as scanner_module
from openemux.core.scanner import RomScanner
from tests.platform_marks import posix_only


def _make_zip(path, entries):
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in entries:
            archive.writestr(name, data)


class ArcadeScanTests(unittest.TestCase):
    """An arcade set is listed as the file it is; a BIOS set is not (issue 1142)."""

    def test_sets_are_listed_by_name_and_bios_sets_are_not(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            (base / "ARCADE").mkdir()
            _make_zip(base / "ARCADE" / "sf2.zip", [("sf2_09.bin", b"a"), ("sf2_18.11c", b"b")])
            _make_zip(base / "ARCADE" / "neogeo.zip", [("sp-s2.sp1", b"bios")])
            (base / "ARCADE" / "mslug.7z").write_bytes(b"7z")
            (base / "ARCADE" / "readme.txt").write_text("x")
            roms = RomScanner(base).scan_console("ARCADE")
        self.assertEqual([(rom["name"], Path(rom["path"]).name) for rom in roms],
                         [("mslug", "mslug.7z"), ("sf2", "sf2.zip")])


class ScannerTests(unittest.TestCase):
    def test_scan_console_ignores_covers_and_bios_subfolders(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            (base / "FC").mkdir(parents=True, exist_ok=True)
            (base / "FC" / "Super Mario Bros.nes").write_bytes(b"rom-data")
            (base / "FC" / "covers").mkdir(parents=True, exist_ok=True)
            (base / "FC" / "covers" / "Super Mario Bros.nes").write_bytes(b"not-a-rom")
            (base / "FC" / "bios").mkdir(parents=True, exist_ok=True)
            (base / "FC" / "bios" / "bios.nes").write_bytes(b"not-a-rom")

            scanner = RomScanner(base)
            roms = scanner.scan_console("FC")

        self.assertEqual(len(roms), 1)
        self.assertEqual(roms[0]["console"], "FC")
        self.assertEqual(roms[0]["name"], "Super Mario Bros")

    def test_the_artwork_sources_record_is_not_a_game(self):
        # Issue #510 keeps a hidden JSON beside the art of every console.
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            (base / "FC" / "covers").mkdir(parents=True)
            (base / "FC" / "Super Mario Bros.nes").write_bytes(b"rom-data")
            (base / "FC" / "covers" / ".openemux-sources.json").write_text("{}")

            roms = RomScanner(base).scan_console("FC")

        self.assertEqual([rom["name"] for rom in roms], ["Super Mario Bros"])

    def test_scan_console_resolves_legacy_alias(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            (base / "SFC").mkdir(parents=True, exist_ok=True)
            (base / "SFC" / "Chrono Trigger.sfc").write_bytes(b"rom-data")

            scanner = RomScanner(base)
            roms = scanner.scan_console("snes")

        self.assertEqual(len(roms), 1)
        self.assertEqual(roms[0]["console"], "SFC")
        self.assertEqual(roms[0]["name"], "Chrono Trigger")

    def test_scan_console_hides_bin_referenced_by_cue(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            ps_dir = base / "PS"
            ps_dir.mkdir(parents=True, exist_ok=True)
            (ps_dir / "Metal Gear.cue").write_text(
                'FILE "Metal Gear (Track 1).bin" BINARY\n'
                '  TRACK 01 MODE2/2352\n',
                encoding="utf-8",
            )
            (ps_dir / "Metal Gear (Track 1).bin").write_bytes(b"track")

            scanner = RomScanner(base)
            roms = scanner.scan_console("PS")

        self.assertEqual([rom["path"] for rom in roms], [str(ps_dir / "Metal Gear.cue")])

    def test_an_m3u_is_one_game_and_hides_its_discs(self):
        # Issue 1141: the Dreamcast is the first console that takes .m3u.
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            dc = base / "DC"
            dc.mkdir()
            (dc / "Game.m3u").write_text("Game (Disc 1).chd\nGame (Disc 2).gdi\n", encoding="utf-8")
            (dc / "Game (Disc 1).chd").write_bytes(b"disc")
            (dc / "Game (Disc 2).gdi").write_text("1\n1 0 4 2352 t.bin 0\n", encoding="utf-8")
            (dc / "Other.cdi").write_bytes(b"disc")
            roms = RomScanner(base).scan_console("DC")
        self.assertEqual([rom["name"] for rom in roms], ["Game", "Other"])

    def test_a_sheet_the_console_does_not_take_hides_nothing(self):
        # PlayStation does not take .m3u, so a stray one must not hide a game.
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            ps = base / "PS"
            ps.mkdir()
            (ps / "Game.m3u").write_text("Game.chd\n", encoding="utf-8")
            (ps / "Game.chd").write_bytes(b"disc")
            roms = RomScanner(base).scan_console("PS")
        self.assertEqual([rom["name"] for rom in roms], ["Game"])

    def test_scan_console_keeps_unreferenced_bin(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            ps_dir = base / "PS"
            ps_dir.mkdir(parents=True, exist_ok=True)
            (ps_dir / "Game.cue").write_text('FILE "Track.bin" BINARY\n', encoding="utf-8")
            (ps_dir / "Track.bin").write_bytes(b"track")
            (ps_dir / "Standalone.bin").write_bytes(b"standalone")

            scanner = RomScanner(base)
            roms = scanner.scan_console("PS")

        paths = {rom["path"] for rom in roms}
        self.assertIn(str(ps_dir / "Game.cue"), paths)
        self.assertIn(str(ps_dir / "Standalone.bin"), paths)
        self.assertNotIn(str(ps_dir / "Track.bin"), paths)


class OneWalkOneStatTests(unittest.TestCase):
    """The scan walks a console once and stats each file once (issue 901)."""

    def _library(self, base):
        console = base / "roms" / "PS"
        console.mkdir(parents=True)
        (console / "Game.cue").write_text('FILE "Game.bin" BINARY\n', encoding="utf-8")
        (console / "Game.bin").write_bytes(b"0" * 10)
        (console / "Loose.bin").write_bytes(b"0" * 20)
        return base / "roms"

    def test_the_tree_is_walked_once_and_the_cue_still_hides_its_bin(self):
        with TemporaryDirectory() as tmp:
            roms = self._library(Path(tmp))
            with mock.patch("openemux.core.scanner.walk_entries", wraps=scanner_module.walk_entries) as walk:
                found = RomScanner(roms).scan_console("PS")
        self.assertEqual(walk.call_count, 1)
        self.assertEqual(sorted(rom["name"] for rom in found), ["Game", "Loose"])

    def test_no_file_is_stat_ed_twice(self):
        with TemporaryDirectory() as tmp:
            roms = self._library(Path(tmp))
            real_stat = Path.stat

            def files_only_once(self, *args, **kwargs):
                if self.suffix in (".bin", ".cue"):
                    raise AssertionError(f"stat-ed again: {self}")
                return real_stat(self, *args, **kwargs)

            with mock.patch.object(Path, "is_file", side_effect=AssertionError("is_file")), mock.patch.object(
                Path, "stat", files_only_once
            ):
                found = RomScanner(roms).scan_console("PS")
        self.assertEqual(len(found), 2)

    def test_each_rom_carries_its_size_and_arrival_time(self):
        with TemporaryDirectory() as tmp:
            roms = self._library(Path(tmp))
            found = {rom["name"]: rom for rom in RomScanner(roms).scan_console("PS")}
        self.assertEqual(found["Loose"]["size"], 20)
        self.assertGreater(found["Loose"]["added"], 0)

    def test_the_fingerprint_is_the_consoles_directory_stamps(self):
        with TemporaryDirectory() as tmp:
            roms = self._library(Path(tmp))
            scanner = RomScanner(roms)
            stamps = scanner.fingerprint("PS")
            self.assertIn(".", stamps)
            self.assertEqual(scanner.fingerprint("GBA"), {})


class ArchiveScannerTests(unittest.TestCase):
    def test_zip_with_single_matching_rom_uses_inner_name(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            fc_dir = base / "FC"
            fc_dir.mkdir(parents=True, exist_ok=True)
            archive = fc_dir / "smb-usa.zip"
            _make_zip(archive, [("Super Mario Bros.nes", b"rom-data")])

            roms = RomScanner(base).scan_console("FC")

        self.assertEqual(len(roms), 1)
        self.assertEqual(roms[0]["name"], "Super Mario Bros")
        self.assertEqual(roms[0]["path"], str(archive))
        self.assertEqual(roms[0]["console"], "FC")
        # No rom_id: nothing ever read it, and producing it meant a full-file
        # CRC32 of every ROM on every scan and every playlist load (issue #216).
        self.assertNotIn("rom_id", roms[0])

    def test_zip_without_matching_rom_is_skipped(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            fc_dir = base / "FC"
            fc_dir.mkdir(parents=True, exist_ok=True)
            _make_zip(fc_dir / "manual.zip", [("readme.txt", b"hello"), ("scan.png", b"img")])

            roms = RomScanner(base).scan_console("FC")

        self.assertEqual(roms, [])

    def test_corrupt_zip_is_skipped_without_raising(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            fc_dir = base / "FC"
            fc_dir.mkdir(parents=True, exist_ok=True)
            (fc_dir / "broken.zip").write_bytes(b"definitely not a zip file")
            (fc_dir / "Metroid.nes").write_bytes(b"rom-data")

            roms = RomScanner(base).scan_console("FC")

        self.assertEqual([rom["name"] for rom in roms], ["Metroid"])

    def test_zip_with_multiple_roms_falls_back_to_archive_name(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            fc_dir = base / "FC"
            fc_dir.mkdir(parents=True, exist_ok=True)
            archive = fc_dir / "Multicart Collection.zip"
            _make_zip(archive, [("Game A.nes", b"a"), ("Game B.nes", b"b"), ("notes.txt", b"c")])

            roms = RomScanner(base).scan_console("FC")

        self.assertEqual(len(roms), 1)
        self.assertEqual(roms[0]["name"], "Multicart Collection")
        self.assertEqual(roms[0]["path"], str(archive))

    def test_zip_ignores_macos_resource_fork_entries(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            fc_dir = base / "FC"
            fc_dir.mkdir(parents=True, exist_ok=True)
            _make_zip(
                fc_dir / "kirby.zip",
                [("Kirby's Adventure.nes", b"rom"), ("__MACOSX/._Kirby's Adventure.nes", b"junk")],
            )

            roms = RomScanner(base).scan_console("FC")

        self.assertEqual([rom["name"] for rom in roms], ["Kirby's Adventure"])

    def test_zip_is_ignored_for_disc_based_systems(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            ps_dir = base / "PS"
            ps_dir.mkdir(parents=True, exist_ok=True)
            _make_zip(ps_dir / "Final Fantasy VII.zip", [("Final Fantasy VII.cue", b"cue")])

            roms = RomScanner(base).scan_console("PS")

        self.assertEqual(roms, [])


class SymlinkedDirectoryTests(unittest.TestCase):
    """ROMs behind a symlinked directory have to be found (issue #228).

    The standard "big files live on another disk, symlink them in" layout was
    invisible: ``Path.rglob`` yields the link itself, ``is_file()`` is false
    for it, and everything inside is skipped -- no error, nothing in the log.
    """

    def test_a_symlinked_subdirectory_is_descended_into(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir) / "roms"
            elsewhere = Path(tmp_dir) / "storage" / "ps1"
            elsewhere.mkdir(parents=True)
            (elsewhere / "Final Fantasy VII.cue").write_bytes(b"cue")
            (base / "PS").mkdir(parents=True)
            (base / "PS" / "discs").symlink_to(elsewhere, target_is_directory=True)

            roms = RomScanner(base).scan_console("PS")

        self.assertEqual([rom["name"] for rom in roms], ["Final Fantasy VII"])

    def test_a_symlinked_console_directory_still_works(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir) / "roms"
            base.mkdir(parents=True)
            elsewhere = Path(tmp_dir) / "storage" / "snes"
            elsewhere.mkdir(parents=True)
            (elsewhere / "Super Metroid.sfc").write_bytes(b"rom")
            (base / "SFC").symlink_to(elsewhere, target_is_directory=True)

            roms = RomScanner(base).scan_console("SFC")

        self.assertEqual([rom["name"] for rom in roms], ["Super Metroid"])

    def test_a_symlink_loop_does_not_hang_the_scan(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir) / "roms"
            console = base / "FC"
            console.mkdir(parents=True)
            (console / "Contra.nes").write_bytes(b"rom")
            nested = console / "sub"
            nested.mkdir()
            # Points back at its own parent: rglob would not follow it, and a
            # naive followlinks walk would descend forever.
            (nested / "loop").symlink_to(console, target_is_directory=True)

            roms = RomScanner(base).scan_console("FC")

        self.assertEqual([rom["name"] for rom in roms], ["Contra"])

    def test_a_cue_behind_a_symlink_still_hides_its_bin(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir) / "roms"
            elsewhere = Path(tmp_dir) / "storage" / "ps1"
            elsewhere.mkdir(parents=True)
            (elsewhere / "Tekken 3.cue").write_text(
                'FILE "Tekken 3.bin" BINARY\n', encoding="utf-8"
            )
            (elsewhere / "Tekken 3.bin").write_bytes(b"track")
            (base / "PS").mkdir(parents=True)
            (base / "PS" / "discs").symlink_to(elsewhere, target_is_directory=True)

            roms = RomScanner(base).scan_console("PS")

        self.assertEqual([rom["name"] for rom in roms], ["Tekken 3"])

    def test_an_unreadable_subdirectory_does_not_stop_the_scan(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir) / "roms"
            console = base / "FC"
            console.mkdir(parents=True)
            (console / "Contra.nes").write_bytes(b"rom")
            locked = console / "locked"
            locked.mkdir()
            locked.chmod(0o000)
            try:
                roms = RomScanner(base).scan_console("FC")
            finally:
                locked.chmod(0o755)

        self.assertEqual([rom["name"] for rom in roms], ["Contra"])


@posix_only("dangling symlinks and file permissions")
class WhatTheWalkSkipsTests(unittest.TestCase):
    """A library is a user's directory tree; every oddity in it is normal."""

    def test_a_link_pointing_nowhere_is_not_a_game(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            console = base / "FC"
            console.mkdir()
            (console / "Contra.nes").write_bytes(b"rom")
            (console / "Gone.nes").symlink_to(base / "not-there.nes")

            roms = RomScanner(base).scan_console("FC")

        self.assertEqual([rom["name"] for rom in roms], ["Contra"])

    def test_a_cue_that_cannot_be_read_claims_no_bin(self):
        # Unreadable, so nothing is known about what it references -- and the
        # .bin beside it stays a game rather than disappearing.
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            console = base / "PS"
            console.mkdir()
            cue = console / "Game.cue"
            cue.write_text('FILE "Game.bin" BINARY\n', encoding="utf-8")
            (console / "Game.bin").write_bytes(b"track")
            cue.chmod(0o000)
            try:
                names = [rom["name"] for rom in RomScanner(base).scan_console("PS")]
            finally:
                cue.chmod(0o644)

        self.assertIn("Game", names)

    def test_a_cue_inside_the_covers_folder_claims_nothing(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            console = base / "PS"
            (console / "covers").mkdir(parents=True)
            (console / "covers" / "Game.cue").write_text(
                'FILE "Game.bin" BINARY\n', encoding="utf-8"
            )
            (console / "Game.bin").write_bytes(b"track")

            names = [rom["name"] for rom in RomScanner(base).scan_console("PS")]

        self.assertEqual(names, ["Game"])

    def test_a_cue_line_whose_filename_is_blank_is_skipped(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            console = base / "PS"
            console.mkdir(parents=True)
            (console / "Game.cue").write_text(
                'FILE "   " BINARY\nFILE "Game.bin" BINARY\n', encoding="utf-8"
            )
            (console / "Game.bin").write_bytes(b"track")

            paths = [rom["path"] for rom in RomScanner(base).scan_console("PS")]

        self.assertEqual(paths, [str(console / "Game.cue")])


if __name__ == "__main__":
    unittest.main()


class RomPatchEntriesTests(unittest.TestCase):
    """A patch file is a game of its own, paired with its base ROM (issue 1169)."""

    def test_a_patch_is_an_entry_with_its_base(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            folder = base / "SFC"
            folder.mkdir()
            (folder / "Chrono Trigger (USA).sfc").write_bytes(b"rom")
            (folder / "Chrono Trigger (Retranslation).bps").write_bytes(b"not read")
            (folder / "Lonely Hack.ips").write_bytes(b"PATCHEOF")
            roms = RomScanner(base).scan_console("SFC")
        by_name = {rom["name"]: rom for rom in roms}
        self.assertEqual(sorted(by_name), ["Chrono Trigger (Retranslation)", "Chrono Trigger (USA)", "Lonely Hack"])
        self.assertNotIn("patch", by_name["Chrono Trigger (USA)"])
        self.assertEqual(
            by_name["Chrono Trigger (Retranslation)"]["patch"],
            {"format": "bps", "base": str(folder / "Chrono Trigger (USA).sfc"), "base_name": "Chrono Trigger (USA)"},
        )
        self.assertEqual(by_name["Lonely Hack"]["patch"]["base"], "")

    def test_the_users_pick_wins(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            folder = base / "SFC"
            folder.mkdir()
            (folder / "Game.sfc").write_bytes(b"rom")
            (folder / "Other.sfc").write_bytes(b"rom2")
            (folder / "Game.ips").write_bytes(b"PATCHEOF")
            picks = mock.Mock()
            picks.get.return_value = {"base": str(folder / "Other.sfc")}
            roms = RomScanner(base, patch_bases=picks).scan_console("SFC")
        hack = next(rom for rom in roms if rom.get("patch"))
        self.assertEqual(hack["name"], "Game (IPS)")
        self.assertEqual(hack["patch"]["base"], str(folder / "Other.sfc"))
        picks.get.assert_called_once_with(str(folder / "Game.ips"))
