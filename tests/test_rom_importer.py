import os
import tempfile
from unittest import mock
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

from openemux.core.rom_importer import (
    collect_ambiguous_extensions,
    import_roms_async,
    detect_console,
    import_roms,
)
from openemux.core.scanner import RomScanner


class DetectConsoleTests(unittest.TestCase):
    def test_unambiguous_extensions_return_single_candidate(self):
        self.assertEqual(detect_console("Zelda.sfc"), ["SFC"])
        self.assertEqual(detect_console("Mario.nes"), ["FC"])
        self.assertEqual(detect_console("Metroid.gba"), ["GBA"])

    def test_extension_matching_is_case_insensitive(self):
        self.assertEqual(detect_console("Zelda.SFC"), ["SFC"])

    def test_ambiguous_extension_returns_ordered_candidates(self):
        candidates = detect_console("Game.bin")
        self.assertGreater(len(candidates), 1)
        self.assertEqual(candidates[0], "MD")
        self.assertIn("PS", candidates)

        iso = detect_console("Game.iso")
        self.assertEqual(iso[0], "PS")
        self.assertIn("GC", iso)

    def test_unknown_extension_returns_empty(self):
        self.assertEqual(detect_console("notes.txt"), [])
        self.assertEqual(detect_console("no_extension"), [])


class ImportRomsTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.src = self.root / "src"
        self.src.mkdir()
        self.roms = self.root / "roms"

    def tearDown(self):
        self._tmp.cleanup()

    def _write(self, relative, data=b"rom-data"):
        path = self.src / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_copies_file_into_console_folder(self):
        rom = self._write("Zelda.sfc")
        result = import_roms([rom], self.roms)

        dest = self.roms / "SFC" / "Zelda.sfc"
        self.assertTrue(dest.exists())
        self.assertEqual(result["imported"], [str(dest)])
        self.assertEqual(result["skipped"], [])
        self.assertEqual(result["unknown"], [])
        self.assertEqual(result["errors"], [])
        # Copy by default: the source stays put.
        self.assertTrue(rom.exists())

    def test_move_removes_source(self):
        rom = self._write("Zelda.sfc")
        import_roms([rom], self.roms, move=True)
        self.assertFalse(rom.exists())
        self.assertTrue((self.roms / "SFC" / "Zelda.sfc").exists())

    def test_directory_is_walked_recursively(self):
        self._write("a/Zelda.sfc")
        self._write("a/b/Mario.nes")
        self._write("a/b/readme.txt")

        result = import_roms([self.src], self.roms)

        self.assertTrue((self.roms / "SFC" / "Zelda.sfc").exists())
        self.assertTrue((self.roms / "FC" / "Mario.nes").exists())
        self.assertEqual(len(result["imported"]), 2)
        # Non-ROM files inside a directory are filtered out, not reported.
        self.assertEqual(result["unknown"], [])

    def test_a_symlinked_subdirectory_is_walked_too(self):
        """Dropping a folder whose contents live elsewhere imported nothing.

        ``rglob`` yields the link and stops there, so the ROMs behind it were
        never seen (issue #228).
        """
        elsewhere = self.root / "storage"
        elsewhere.mkdir()
        (elsewhere / "Metroid.sfc").write_bytes(b"rom-data")
        self._write("a/Zelda.sfc")
        (self.src / "a" / "linked").symlink_to(elsewhere, target_is_directory=True)

        result = import_roms([self.src], self.roms)

        self.assertTrue((self.roms / "SFC" / "Zelda.sfc").exists())
        self.assertTrue((self.roms / "SFC" / "Metroid.sfc").exists())
        self.assertEqual(len(result["imported"]), 2)

    def test_identical_duplicate_is_skipped(self):
        rom = self._write("Zelda.sfc", b"same")
        import_roms([rom], self.roms)
        result = import_roms([rom], self.roms)

        self.assertEqual(result["imported"], [])
        self.assertEqual(result["skipped"], [str(self.roms / "SFC" / "Zelda.sfc")])
        self.assertFalse((self.roms / "SFC" / "Zelda (2).sfc").exists())

    def test_different_duplicate_is_renamed(self):
        first = self._write("Zelda.sfc", b"version-one")
        import_roms([first], self.roms)

        other_dir = self.root / "other"
        other_dir.mkdir()
        second = other_dir / "Zelda.sfc"
        second.write_bytes(b"version-two")

        result = import_roms([second], self.roms)

        renamed = self.roms / "SFC" / "Zelda (2).sfc"
        self.assertTrue(renamed.exists())
        self.assertEqual(renamed.read_bytes(), b"version-two")
        self.assertEqual(result["imported"], [str(renamed)])

    def test_unknown_file_is_reported(self):
        note = self._write("notes.txt")
        result = import_roms([note], self.roms)

        self.assertEqual(result["imported"], [])
        self.assertEqual(result["unknown"], [str(note)])

    def test_zip_is_imported_as_is_routed_by_inner_content(self):
        archive = self.src / "Zelda.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("Zelda.sfc", "rom-data")

        result = import_roms([archive], self.roms)

        dest = self.roms / "SFC" / "Zelda.zip"
        self.assertTrue(dest.exists())
        self.assertEqual(result["imported"], [str(dest)])
        # Imported as-is: still a valid zip, not extracted.
        self.assertTrue(zipfile.is_zipfile(dest))
        self.assertFalse((self.roms / "SFC" / "Zelda.sfc").exists())

    def test_zip_without_roms_is_unknown(self):
        archive = self.src / "docs.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("readme.txt", "hello")

        result = import_roms([archive], self.roms)

        self.assertEqual(result["imported"], [])
        self.assertEqual(result["unknown"], [str(archive)])

    def test_console_override_wins_over_detection(self):
        rom = self._write("Sonic.bin")
        result = import_roms([rom], self.roms, console_overrides={".bin": "PS"})

        self.assertTrue((self.roms / "PS" / "Sonic.bin").exists())
        self.assertEqual(len(result["imported"]), 1)

    def test_progress_callback_reports_every_file(self):
        self._write("Zelda.sfc")
        self._write("Mario.nes")
        events = []

        import_roms([self.src], self.roms, on_progress=events.append)

        self.assertEqual(len(events), 2)
        self.assertEqual(events[-1]["current"], 2)
        self.assertEqual(events[-1]["total"], 2)
        self.assertEqual({e["status"] for e in events}, {"imported"})

    def test_collect_ambiguous_extensions(self):
        self._write("Sonic.bin")
        self._write("Zelda.sfc")

        ambiguous = collect_ambiguous_extensions([self.src])

        self.assertIn(".bin", ambiguous)
        self.assertNotIn(".sfc", ambiguous)
        self.assertGreater(len(ambiguous[".bin"]), 1)


class ArchiveExtractionTests(unittest.TestCase):
    """Cores flagged needs_fullpath cannot read a ROM out of a zip, so importing
    an archive for one of those systems must unpack it rather than copy it."""

    def test_zip_is_kept_intact_for_memory_loading_cores(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            src = base / "Aladdin.zip"
            with zipfile.ZipFile(src, "w") as archive:
                archive.writestr("Aladdin (USA).sfc", b"rom-data")

            result = import_roms([str(src)], base / "roms")

            self.assertEqual([Path(p).name for p in result["imported"]], ["Aladdin.zip"])
            self.assertTrue((base / "roms" / "SFC" / "Aladdin.zip").exists())

    def test_zip_is_extracted_for_fullpath_cores(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            src = base / "Disc.zip"
            with zipfile.ZipFile(src, "w") as archive:
                archive.writestr("Disc.cue", b'FILE "Disc.bin" BINARY\n')
                archive.writestr("Disc.bin", b"track-data")

            result = import_roms([str(src)], base / "roms", console_overrides={".zip": "PS"})

            target = base / "roms" / "PS"
            self.assertFalse((target / "Disc.zip").exists())
            self.assertTrue((target / "Disc.cue").exists())
            self.assertTrue((target / "Disc.bin").exists())
            self.assertEqual(len(result["imported"]), 2)

    def test_zip_with_nothing_playable_is_reported_unknown(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            src = base / "Docs.zip"
            with zipfile.ZipFile(src, "w") as archive:
                archive.writestr("readme.txt", b"x")

            result = import_roms([str(src)], base / "roms")
            self.assertEqual(result["imported"], [])
            self.assertEqual([Path(p).name for p in result["unknown"]], ["Docs.zip"])


class ForcedConsoleTests(unittest.TestCase):
    """The UI offers an explicit console picker when there is no console context
    (the All / Favorites views), and that choice must win over detection."""

    def test_forced_console_overrides_extension_detection(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            src = base / "hack.sfc"
            src.write_bytes(b"rom-data")

            result = import_roms([str(src)], base / "roms", forced_console="FC")

            self.assertTrue((base / "roms" / "FC" / "hack.sfc").exists())
            self.assertFalse((base / "roms" / "SFC").exists())
            self.assertEqual(len(result["imported"]), 1)

    def test_forced_console_still_extracts_for_fullpath_cores(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            src = base / "Disc.zip"
            with zipfile.ZipFile(src, "w") as archive:
                archive.writestr("Disc.cue", b'FILE "Disc.bin" BINARY\n')
                archive.writestr("Disc.bin", b"track")

            import_roms([str(src)], base / "roms", forced_console="SATURN")

            self.assertTrue((base / "roms" / "SATURN" / "Disc.cue").exists())
            self.assertFalse((base / "roms" / "SATURN" / "Disc.zip").exists())


class WhatTheImporterMakesOfOddInputTests(unittest.TestCase):
    """A drop is whatever the file manager handed over: anything at all."""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        base = Path(self._tmp.name)
        self.roms = base / "roms"
        self.source_dir = base / "elsewhere"
        self.source_dir.mkdir(parents=True)
        self.addCleanup(self._tmp.cleanup)

    def test_a_file_that_only_looks_like_an_archive_belongs_to_no_console(self):
        broken = self.source_dir / "Game.zip"
        broken.write_bytes(b"not a zip at all")

        with self.assertLogs("openemux.core.rom_importer", level="WARNING"):
            self.assertEqual(detect_console(broken), [])

    def test_an_archive_with_nothing_extractable_is_reported_as_unknown(self):
        # A macOS-zipped folder whose only entries are the resource forks.
        empty = self.source_dir / "Game.zip"
        with zipfile.ZipFile(empty, "w") as archive:
            archive.writestr("__MACOSX/._Game.cue", b"resource fork")
            archive.writestr(".DS_Store", b"finder junk")

        seen = []
        result = import_roms(
            [empty],
            self.roms,
            forced_console="PS",
            on_progress=lambda event: seen.append(event["status"]),
        )

        self.assertEqual(result["unknown"], [str(empty)])
        self.assertEqual(seen, ["unknown"])

    def test_a_move_of_an_archive_takes_the_archive_with_it(self):
        source = self.source_dir / "Game.zip"
        with zipfile.ZipFile(source, "w") as archive:
            archive.writestr("Game.cue", b"FILE \"Game.bin\" BINARY\n")
            archive.writestr("Game.bin", b"track")

        result = import_roms([source], self.roms, forced_console="PS", mode="move")

        self.assertEqual(result["extracted"], [str(source)])
        self.assertFalse(source.exists())

    def test_a_rom_already_in_the_library_is_skipped_rather_than_reimported(self):
        target = self.roms / "SFC"
        target.mkdir(parents=True)
        rom = target / "Game.sfc"
        rom.write_bytes(b"rom-data")

        result = import_roms([rom], self.roms)

        self.assertEqual(result["skipped"], [str(rom)])
        self.assertEqual(result["imported"], [])

    def test_a_name_taken_twice_over_gets_a_third_target(self):
        target = self.roms / "SFC"
        target.mkdir(parents=True)
        (target / "Game.sfc").write_bytes(b"someone else's")
        (target / "Game (2).sfc").write_bytes(b"and another")
        source = self.source_dir / "Game.sfc"
        source.write_bytes(b"mine")

        result = import_roms([source], self.roms)

        self.assertEqual(
            [Path(path).name for path in result["imported"]], ["Game (3).sfc"]
        )

    def test_a_second_file_with_the_same_extension_is_only_asked_about_once(self):
        for name in ("A.bin", "B.bin"):
            (self.source_dir / name).write_bytes(b"rom")

        ambiguous = collect_ambiguous_extensions(
            [self.source_dir / "A.bin", self.source_dir / "B.bin"]
        )

        self.assertEqual(list(ambiguous), [".bin"])


class AnImportThatCannotFinishTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        base = Path(self._tmp.name)
        self.roms = base / "roms"
        self.source_dir = base / "elsewhere"
        self.source_dir.mkdir(parents=True)
        self.addCleanup(self._tmp.cleanup)

    def test_a_file_that_cannot_be_copied_is_named_in_the_summary(self):
        # A full disk, a read-only library: the batch carries on and the
        # dialog says which file did not make it.
        source = self.source_dir / "Game.sfc"
        source.write_bytes(b"rom-data")
        other = self.source_dir / "Other.sfc"
        other.write_bytes(b"rom-data-2")
        seen = []

        with mock.patch(
            "openemux.core.rom_importer.shutil.copy2", side_effect=OSError("disk full")
        ):
            result = import_roms(
                [source, other],
                self.roms,
                on_progress=lambda event: seen.append(event["status"]),
            )

        self.assertEqual(
            [entry["path"] for entry in result["errors"]], [str(source), str(other)]
        )
        self.assertEqual(seen, ["error", "error"])


class TheBackgroundImportTests(unittest.TestCase):
    """The dialog stays responsive while a large drop is copied."""

    def test_the_summary_reaches_the_callback_from_the_worker(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            source = base / "Game.sfc"
            source.write_bytes(b"rom-data")
            told = []

            class _Thread:
                def __init__(self, target=None, daemon=None):
                    self._target = target
                    self.daemon = daemon

                def start(self):
                    self._target()

            with mock.patch("openemux.core.rom_importer.Thread", _Thread):
                import_roms_async([source], base / "roms", on_done=told.append)

        self.assertEqual([Path(p).name for p in told[0]["imported"]], ["Game.sfc"])


class LinkImportTests(unittest.TestCase):
    """Importing as a link, for a collection that must not be duplicated (#298)."""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        base = Path(self._tmp.name)
        self.roms = base / "roms"
        self.source_dir = base / "elsewhere"
        self.source_dir.mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def _rom(self, name="Game.sfc", payload=b"rom-data"):
        path = self.source_dir / name
        path.write_bytes(payload)
        return path

    def test_the_library_entry_is_a_link_to_the_original(self):
        rom = self._rom()
        result = import_roms([rom], self.roms, mode="link")
        dest = Path(result["imported"][0])
        self.assertTrue(dest.is_symlink())
        self.assertEqual(dest.resolve(), rom.resolve())
        self.assertTrue(rom.exists(), "the original must stay where it was")

    def test_the_scanner_finds_a_linked_rom(self):
        # A symlinked *file* is an ordinary file to the scanner; a symlinked
        # directory is a different question, and #228's.
        rom = self._rom()
        import_roms([rom], self.roms, mode="link")
        found = RomScanner(self.roms).scan_console("SFC")
        self.assertEqual([entry["name"] for entry in found], ["Game"])

    def test_the_link_is_absolute(self):
        # A relative link would break the moment either side moved.
        rom = self._rom()
        result = import_roms([rom], self.roms, mode="link")
        self.assertTrue(Path(os.readlink(result["imported"][0])).is_absolute())

    def test_copy_is_still_the_default(self):
        rom = self._rom()
        result = import_roms([rom], self.roms)
        self.assertFalse(Path(result["imported"][0]).is_symlink())

    def test_an_unknown_mode_falls_back_to_copying(self):
        rom = self._rom()
        result = import_roms([rom], self.roms, mode="teleport")
        self.assertFalse(Path(result["imported"][0]).is_symlink())

    def test_an_archive_a_core_reads_natively_is_linked_whole(self):
        # For those consoles the zip *is* the content, so the link points at
        # it exactly as it would at a bare ROM.
        archive = self.source_dir / "game.zip"
        with zipfile.ZipFile(archive, "w") as handle:
            handle.writestr("Game.nes", b"rom-data")
        result = import_roms([archive], self.roms, mode="link")
        dest = Path(result["imported"][0])
        self.assertTrue(dest.is_symlink())
        self.assertEqual(dest.resolve(), archive.resolve())

    def test_an_archive_a_core_cannot_read_is_still_extracted(self):
        # There is nothing for a link to point at once the core needs real
        # files, so link mode extracts like copy mode does.
        archive = self.source_dir / "disc.zip"
        with zipfile.ZipFile(archive, "w") as handle:
            handle.writestr("Disc.iso", b"disc-data")
        result = import_roms([archive], self.roms, mode="link", forced_console="PS")
        dest = Path(result["imported"][0])
        self.assertTrue(dest.exists())
        self.assertFalse(dest.is_symlink())
        self.assertEqual(result["extracted"], [str(archive)])


class LinkFallbackTests(unittest.TestCase):
    """What link mode does where a symlink cannot be created.

    Windows refuses ``CreateSymbolicLinkW`` to an unprivileged process unless
    Developer Mode is on, so most Windows users hit this path -- and before
    issue #118 it surfaced as a bare OSError and a failed import. The failures
    are simulated rather than provoked, so this runs on every platform,
    including the Linux machine where symlinks always work and the fallback
    would otherwise never be executed.
    """

    def setUp(self):
        self._tmp = TemporaryDirectory()
        base = Path(self._tmp.name)
        self.source = base / "Game.sfc"
        self.source.write_bytes(b"rom-data")
        self.roms = base / "roms"

    def tearDown(self):
        self._tmp.cleanup()

    def _import(self):
        result = import_roms([self.source], self.roms, mode="link", forced_console="SFC")
        self.assertEqual(result["errors"], [])
        return Path(result["imported"][0])

    def test_falls_back_to_a_hard_link(self):
        with mock.patch.object(Path, "symlink_to", side_effect=OSError("no privilege")):
            dest = self._import()

        self.assertTrue(dest.exists())
        self.assertFalse(dest.is_symlink())
        self.assertEqual(dest.read_bytes(), b"rom-data")
        # A hard link is the same inode, which is what makes it "not a copy".
        self.assertEqual(dest.stat().st_ino, self.source.stat().st_ino)

    def test_falls_back_to_a_copy_across_volumes(self):
        # os.link fails with EXDEV when the library is on another drive, which
        # is exactly where someone puts a ROM collection too big to duplicate.
        with mock.patch.object(Path, "symlink_to", side_effect=OSError("no privilege")):
            with mock.patch("openemux.core.rom_importer.os.link", side_effect=OSError("EXDEV")):
                dest = self._import()

        self.assertTrue(dest.exists())
        self.assertFalse(dest.is_symlink())
        self.assertEqual(dest.read_bytes(), b"rom-data")
        self.assertNotEqual(dest.stat().st_ino, self.source.stat().st_ino)

    def test_the_import_still_succeeds_rather_than_erroring(self):
        # The regression this guards: an unprivileged Windows user choosing
        # "link" used to get an import that failed outright.
        with mock.patch.object(Path, "symlink_to", side_effect=OSError("no privilege")):
            with mock.patch("openemux.core.rom_importer.os.link", side_effect=OSError("EXDEV")):
                result = import_roms(
                    [self.source], self.roms, mode="link", forced_console="SFC"
                )
        self.assertEqual(result["errors"], [])
        self.assertEqual(len(result["imported"]), 1)


class DiscSheetImportTests(unittest.TestCase):
    """A sheet and the tracks it lists are one game, in one console (issue #1155)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.src = self.root / "src"
        self.src.mkdir()
        self.roms = self.root / "roms"

    def tearDown(self):
        self._tmp.cleanup()

    def _write(self, relative, data=b"track"):
        path = self.src / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, str):
            path.write_text(data, encoding="utf-8")
        else:
            path.write_bytes(data)
        return path

    def _game(self, tracks=("Game (Track 1).bin",), name="Game.cue"):
        sheet = "".join(f'FILE "{track}" BINARY\n  TRACK 01 MODE2/2352\n' for track in tracks)
        for track in tracks:
            self._write(track, track.encode())
        return self._write(name, sheet)

    def _names(self, console):
        folder = self.roms / console
        return sorted(str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file())

    def test_the_tracks_follow_the_sheet_without_overrides(self):
        self._game()
        result = import_roms([self.src], self.roms)
        self.assertEqual(self._names("PS"), ["Game (Track 1).bin", "Game.cue"])
        self.assertFalse((self.roms / "MD").exists())
        self.assertEqual(result["missing_tracks"], [])

    def test_only_the_sheet_is_asked_about(self):
        self._game()
        self.assertEqual(list(collect_ambiguous_extensions([self.src])), [".cue"])

    def test_a_bin_override_does_not_move_the_tracks(self):
        self._game()
        import_roms([self.src], self.roms, console_overrides={".cue": "SATURN", ".bin": "MD"})
        self.assertEqual(self._names("SATURN"), ["Game (Track 1).bin", "Game.cue"])
        self.assertFalse((self.roms / "MD").exists())

    def test_a_multi_track_game_stays_together(self):
        tracks = [f"Game (Track {n}).bin" for n in range(1, 5)]
        self._game(tracks)
        import_roms([self.src], self.roms, console_overrides={".cue": "MCD"})
        self.assertEqual(self._names("MCD"), sorted(tracks + ["Game.cue"]))

    def test_a_lone_bin_is_still_a_game_of_its_own(self):
        self._game()
        self._write("Sonic.bin")
        ambiguous = collect_ambiguous_extensions([self.src])
        self.assertEqual(set(ambiguous), {".cue", ".bin"})
        import_roms([self.src], self.roms)
        self.assertEqual(self._names("MD"), ["Sonic.bin"])

    def test_a_listed_track_missing_from_the_import_is_reported(self):
        self._write("Game.cue", 'FILE "Game (Track 1).bin" BINARY\nFILE "Game (Track 2).bin" BINARY\n')
        self._write("Game (Track 1).bin")
        result = import_roms([self.src], self.roms)
        self.assertEqual(
            result["missing_tracks"],
            [{"sheet": str(self.src / "Game.cue"), "track": str(self.src / "Game (Track 2).bin")}],
        )
        self.assertEqual(self._names("PS"), ["Game (Track 1).bin", "Game.cue"])

    def test_choosing_only_the_sheet_brings_the_tracks_beside_it(self):
        cue = self._game(["Game (Track 1).bin", "tracks/Game (Track 2).bin"])
        result = import_roms([cue], self.roms)
        self.assertEqual(result["missing_tracks"], [])
        self.assertEqual(self._names("PS"), ["Game (Track 1).bin", "Game.cue", "tracks/Game (Track 2).bin"])

    def test_choosing_only_the_sheet_still_reports_a_track_not_on_disk(self):
        cue = self._write("Game.cue", 'FILE "Game (Track 1).bin" BINARY\n')
        result = import_roms([cue], self.roms)
        self.assertEqual([m["track"] for m in result["missing_tracks"]], [str(self.src / "Game (Track 1).bin")])
        self.assertEqual(self._names("PS"), ["Game.cue"])

    def test_a_missing_track_two_sheets_list_is_counted_once(self):
        listing = 'FILE "Game (Track 2).bin" BINARY\n'
        self._write("Game.cue", listing)
        self._write("Game (alt).cue", listing)
        result = import_roms([self.src], self.roms)
        self.assertEqual([Path(m["track"]).name for m in result["missing_tracks"]], ["Game (Track 2).bin"])

    def test_tracks_in_a_subfolder_keep_their_place(self):
        self._game(["tracks/Game (Track 1).bin"])
        import_roms([self.src], self.roms)
        self.assertEqual(self._names("PS"), ["Game.cue", "tracks/Game (Track 1).bin"])

    def test_a_track_outside_the_sheet_folder_is_reported_not_brought_in(self):
        # The library's copy of the sheet would still say "../" (issue 1318).
        cue = self._write("disc/Game.cue", 'FILE "../Other (Track 1).bin" BINARY\n')
        other = self._write("Other (Track 1).bin")
        result = import_roms([cue], self.roms, mode="move")
        self.assertEqual(self._names("PS"), ["Game.cue"])
        self.assertTrue(other.is_file())
        self.assertEqual(
            result["missing_tracks"],
            [{"sheet": str(cue), "track": str(cue.parent / "../Other (Track 1).bin")}],
        )

    def test_a_walked_track_outside_the_sheet_folder_stays_put(self):
        # Dropping the whole folder: the track is not a game of its own.
        self._write("disc/Game.cue", 'FILE "../Game (Track 1).bin" BINARY\n')
        track = self._write("Game (Track 1).bin")
        result = import_roms([self.src], self.roms, mode="move")
        self.assertEqual(self._names("PS"), ["Game.cue"])
        self.assertFalse((self.roms / "MD").exists())
        self.assertTrue(track.is_file())
        self.assertEqual([Path(m["track"]).name for m in result["missing_tracks"]], ["Game (Track 1).bin"])

    def test_a_track_another_sheet_ties_in_is_not_reported(self):
        self._game(("Track.bin",))
        self._write("alt/Alt.cue", 'FILE "../Track.bin" BINARY\n')
        result = import_roms([self.src], self.roms)
        self.assertEqual(self._names("PS"), ["Alt.cue", "Game.cue", "Track.bin"])
        self.assertEqual(result["missing_tracks"], [])

    def test_a_walked_sheet_an_m3u_lists_from_outside_is_still_a_game(self):
        self._write("m3u/Game.m3u", "../Game.cue\n")
        self._game()
        result = import_roms([self.src], self.roms)
        self.assertEqual(result["missing_tracks"], [])
        imported = sorted(p.name for p in self.roms.rglob("*") if p.is_file())
        self.assertEqual(imported, ["Game (Track 1).bin", "Game.cue", "Game.m3u"])

    def test_an_absolute_track_path_is_reported_once(self):
        elsewhere = self.root / "elsewhere" / "Other.bin"
        elsewhere.parent.mkdir()
        elsewhere.write_bytes(b"other")
        listing = f'FILE "{elsewhere}" BINARY\n'
        self._write("Game.cue", listing)
        self._write("Game (alt).cue", listing)
        result = import_roms([self.src], self.roms, mode="move")
        self.assertEqual([m["track"] for m in result["missing_tracks"]], [str(elsewhere)])
        self.assertTrue(elsewhere.is_file())

    def test_a_sheet_with_a_byte_order_mark_keeps_its_track(self):
        self._write("Disc.cue", b'\xef\xbb\xbfFILE "Sample Track.bin" BINARY\n  TRACK 01 MODE2/2352\n')
        self._write("Sample Track.bin")
        self.assertEqual(list(collect_ambiguous_extensions([self.src])), [".cue"])
        import_roms([self.src], self.roms)
        self.assertEqual(self._names("PS"), ["Disc.cue", "Sample Track.bin"])
        self.assertFalse((self.roms / "MD").exists())
        roms = RomScanner(self.roms).scan_console("PS")
        self.assertEqual([rom["name"] for rom in roms], ["Disc"])

    def test_a_track_on_another_drive_lands_beside_the_sheet(self):
        self._game()
        with mock.patch("openemux.core.rom_importer.os.path.relpath", side_effect=ValueError("drive")):
            import_roms([self.src], self.roms)
        self.assertEqual(self._names("PS"), ["Game (Track 1).bin", "Game.cue"])

    def test_a_listed_file_no_console_claims_travels_with_the_sheet(self):
        self._write("Game.cue", 'FILE "Game (Track 1).bin" BINARY\nFILE "Game (Track 2).wav" WAVE\n')
        self._write("Game (Track 1).bin")
        self._write("Game (Track 2).wav")
        self._write("notes.txt")
        result = import_roms([self.src], self.roms)
        self.assertEqual(self._names("PS"), ["Game (Track 1).bin", "Game (Track 2).wav", "Game.cue"])
        self.assertEqual(result["missing_tracks"], [])

    def test_a_dangling_link_in_the_folder_is_ignored(self):
        self._game()
        (self.src / "gone.bin").symlink_to(self.src / "nowhere.bin")
        result = import_roms([self.src], self.roms)
        self.assertEqual(self._names("PS"), ["Game (Track 1).bin", "Game.cue"])
        self.assertEqual(result["unknown"] + result["errors"], [])

    def test_a_sheet_naming_itself_or_a_loop_does_not_hang(self):
        self._write("A.cue", 'FILE "A.cue" BINARY\nFILE "B.cue" BINARY\n')
        self._write("B.cue", 'FILE "A.cue" BINARY\n')
        result = import_roms([self.src], self.roms)
        self.assertEqual(self._names("PS"), ["A.cue", "B.cue"])
        self.assertEqual(result["missing_tracks"], [])

    def test_move_mode_moves_the_whole_game(self):
        self._game()
        import_roms([self.src], self.roms, mode="move")
        self.assertEqual(self._names("PS"), ["Game (Track 1).bin", "Game.cue"])
        self.assertEqual(list(self.src.iterdir()), [])

    def test_link_mode_links_the_whole_game(self):
        self._game()
        import_roms([self.src], self.roms, mode="link")
        self.assertEqual(self._names("PS"), ["Game (Track 1).bin", "Game.cue"])
        self.assertTrue((self.roms / "PS" / "Game (Track 1).bin").is_symlink())

    def test_an_unknown_sheet_takes_its_tracks_with_it(self):
        self._game()
        with mock.patch("openemux.core.rom_importer.detect_console", return_value=[]):
            result = import_roms([self.src], self.roms)
        self.assertEqual(len(result["unknown"]), 2)

    def test_a_track_clashing_with_a_different_file_is_an_error_not_a_rename(self):
        self._game()
        clash = self.roms / "PS" / "Game (Track 1).bin"
        clash.parent.mkdir(parents=True)
        clash.write_bytes(b"another game")
        result = import_roms([self.src], self.roms)
        self.assertEqual(
            sorted(e["path"] for e in result["errors"]),
            [str(self.src / "Game (Track 1).bin"), str(self.src / "Game.cue")],
        )
        self.assertIn("Game (Track 1).bin", result["errors"][0]["error"])
        self.assertEqual(clash.read_bytes(), b"another game")
        self.assertFalse((self.roms / "PS" / "Game (Track 1) (2).bin").exists())

    def test_a_clash_on_one_track_imports_nothing_of_that_game(self):
        # The sheet and its other tracks stay out too: half a disc that boots
        # the wrong track is worse than an error.
        self._game(["Game (Track 1).bin", "tracks/Game (Track 2).bin"])
        self._write("Other.cue", 'FILE "Other.bin" BINARY\n')
        self._write("Other.bin")
        clash = self.roms / "PS" / "tracks" / "Game (Track 2).bin"
        clash.parent.mkdir(parents=True)
        clash.write_bytes(b"another game")
        result = import_roms([self.src], self.roms)
        self.assertEqual(len(result["errors"]), 3)
        self.assertEqual(sorted(Path(p).name for p in result["imported"]), ["Other.bin", "Other.cue"])
        self.assertEqual(self._names("PS"), ["Other.bin", "Other.cue", "tracks/Game (Track 2).bin"])

    def test_an_unreadable_existing_file_counts_as_a_clash(self):
        self._game()
        existing = self.roms / "PS" / "Game (Track 1).bin"
        existing.parent.mkdir(parents=True)
        existing.write_bytes(b"Game (Track 1).bin")
        with mock.patch("openemux.core.rom_importer._same_contents", side_effect=OSError("io")):
            result = import_roms([self.src], self.roms)
        self.assertEqual(len(result["errors"]), 2)
        self.assertEqual(result["imported"], [])

    def test_a_skipped_track_leaves_no_empty_folder_behind(self):
        self._game(["Game (Track 1).bin", "tracks/Game (Track 2).bin"])
        clash = self.roms / "PS" / "Game (Track 1).bin"
        clash.parent.mkdir(parents=True)
        clash.write_bytes(b"another game")
        import_roms([self.src], self.roms)
        self.assertFalse((self.roms / "PS" / "tracks").exists())

    def test_a_reimported_game_is_skipped_whole(self):
        self._game()
        import_roms([self.src], self.roms)
        result = import_roms([self.src], self.roms)
        self.assertEqual(len(result["skipped"]), 2)

    def test_a_zip_with_a_sheet_goes_to_the_sheet_console(self):
        src = self.root / "Disc.zip"
        with zipfile.ZipFile(src, "w") as archive:
            archive.writestr("Disc (Track 1).bin", b"track-data")
            archive.writestr("Disc.cue", b'FILE "Disc (Track 1).bin" BINARY\n')
        self.assertEqual(detect_console(src), ["PS", "PS2", "SATURN", "MCD", "PCECD", "DC"])
        import_roms([str(src)], self.roms)
        self.assertEqual(self._names("PS"), ["Disc (Track 1).bin", "Disc.cue"])
        self.assertFalse((self.roms / "MD").exists())

    def test_an_iso_track_is_not_a_second_game(self):
        self._write("Game.cue", 'FILE "Game.iso" BINARY\nFILE "Game (Track 2).wav" WAVE\n')
        self._write("Game.iso")
        self._write("Game (Track 2).wav")
        import_roms([self.src], self.roms, console_overrides={".cue": "MCD"})
        self.assertEqual(self._names("MCD"), ["Game (Track 2).wav", "Game.cue", "Game.iso"])
        roms = RomScanner(self.roms).scan_console("MCD")
        self.assertEqual([rom["path"] for rom in roms], [str(self.roms / "MCD" / "Game.cue")])

    def test_the_scanner_shows_one_game(self):
        self._game(["Game (Track 1).bin", "Game (Track 2).bin"])
        import_roms([self.src], self.roms)
        roms = RomScanner(self.roms).scan_console("PS")
        self.assertEqual([rom["name"] for rom in roms], ["Game"])


class ArcadeImportTests(unittest.TestCase):
    """An arcade set is imported whole, under its own name (issue 1142)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.src = self.root / "src"
        self.src.mkdir()
        self.roms = self.root / "roms"

    def tearDown(self):
        self._tmp.cleanup()

    def _zip(self, name, entries, folder=None):
        path = (folder or self.src) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(path, "w") as archive:
            for entry, data in entries.items():
                archive.writestr(entry, data)
        return path

    def test_a_known_set_is_arcade_though_its_chips_look_like_console_roms(self):
        sf2 = self._zip("sf2.zip", {"sf2_09.bin": b"a", "sf2_18.11c": b"b", "s92_01.bin": b"c"})
        self.assertEqual(detect_console(sf2), ["ARCADE"])

    def test_a_bios_set_is_arcade_too(self):
        # konamigx is a BIOS set the libretro list does not carry.
        self.assertEqual(detect_console(self._zip("konamigx.zip", {"a.bin": b"a", "b.bin": b"b"})), ["ARCADE"])

    def test_one_console_rom_inside_wins_over_a_set_name(self):
        # "tetris" is an arcade set, and what a zipped Game Boy Tetris is called.
        self.assertEqual(detect_console(self._zip("tetris.zip", {"tetris.gb": b"gb"})), ["GB"])

    def test_a_zip_of_an_unknown_name_keeps_the_console_rules(self):
        self.assertEqual(detect_console(self._zip("Zelda.zip", {"Zelda.sfc": b"x"})), ["SFC"])
        self.assertNotIn("ARCADE", detect_console(self._zip("mystery.zip", {"a.bin": b"x"})))

    def test_a_7z_is_arcade(self):
        self.assertEqual(detect_console("mslug.7z"), ["ARCADE"])
        self.assertEqual(detect_console("neogeo.7z"), ["ARCADE"])

    def test_a_7z_of_no_known_set_stays_unknown(self):
        self.assertEqual(detect_console("Super Mario World (USA).7z"), [])

    def test_a_console_rom_zipped_with_a_readme_or_two_regions_is_that_consoles(self):
        # "tetris" and "contra" are arcade sets too.
        self.assertEqual(detect_console(self._zip("tetris.zip", {"Tetris.gb": b"gb", "Tetris.nfo": b"i", ".DS_Store": b"mac"})), ["GB"])
        self.assertEqual(
            detect_console(self._zip("contra.zip", {"Contra (USA).nes": b"u", "Contra (Japan).nes": b"j"})),
            ["FC"],
        )

    def test_a_set_whose_chip_wears_a_console_extension_stays_arcade(self):
        # Unclaimed chips beside it: a set, not a Game Boy game with notes.
        self.assertEqual(
            detect_console(self._zip("tetris.zip", {"t.p1": b"p", "t.m1": b"m", "t.gb": b"gb", "readme.txt": b"r"})),
            ["ARCADE"],
        )

    def test_finder_leftovers_beside_the_rom_do_not_count(self):
        self.assertEqual(
            detect_console(self._zip("tetris.zip", {"Tetris.gb": b"gb", "__MACOSX/._Tetris.gb": b"mac"})),
            ["GB"],
        )

    def test_roms_of_two_consoles_in_a_set_name_stay_arcade(self):
        self.assertEqual(detect_console(self._zip("tetris.zip", {"t.gb": b"gb", "t.nes": b"nes"})), ["ARCADE"])

    def test_it_is_copied_as_it_is_never_extracted(self):
        sf2 = self._zip("sf2.zip", {"sf2_09.bin": b"a", "sf2_18.11c": b"b"})
        summary = import_roms([sf2], self.roms)
        dest = self.roms / "ARCADE" / "sf2.zip"
        self.assertEqual(summary["imported"], [str(dest)])
        self.assertEqual(summary["extracted"], [])
        self.assertEqual(dest.read_bytes(), sf2.read_bytes())

    def test_an_answer_for_other_zips_does_not_carry_it_off(self):
        # The "which console?" answer is per extension: it is for the zip
        # holding a .bin, not for the arcade set imported with it.
        sf2 = self._zip("sf2.zip", {"sf2_09.bin": b"a", "sf2_18.11c": b"b"})
        game = self._zip("Sonic.zip", {"Sonic.bin": b"md"})
        summary = import_roms([sf2, game], self.roms, console_overrides={".zip": "MD"})
        self.assertIn(str(self.roms / "ARCADE" / "sf2.zip"), summary["imported"])
        self.assertIn(str(self.roms / "MD" / "Sonic.zip"), summary["imported"])

    def test_a_name_already_taken_is_kept_out_not_renamed(self):
        existing = self._zip("sf2.zip", {"old.bin": b"old"}, folder=self.roms / "ARCADE")
        incoming = self._zip("sf2.zip", {"sf2_09.bin": b"new", "other.bin": b"x"})
        summary = import_roms([incoming], self.roms)
        self.assertEqual(summary["kept"], [str(incoming)])
        self.assertEqual(summary["imported"], [])
        self.assertEqual(sorted(p.name for p in existing.parent.iterdir()), ["sf2.zip"])

    def test_the_same_set_again_is_simply_skipped(self):
        sf2 = self._zip("sf2.zip", {"sf2_09.bin": b"a", "b.bin": b"b"})
        import_roms([sf2], self.roms)
        summary = import_roms([sf2], self.roms)
        self.assertEqual(summary["skipped"], [str(self.roms / "ARCADE" / "sf2.zip")])
        self.assertEqual(summary["kept"], [])

    def test_a_forced_console_still_wins(self):
        sf2 = self._zip("sf2.zip", {"sf2_09.bin": b"a", "b.bin": b"b"})
        summary = import_roms([sf2], self.roms, forced_console="MD")
        self.assertEqual(summary["imported"], [str(self.roms / "MD" / "sf2.zip")])


if __name__ == "__main__":
    unittest.main()


class RomPatchImportTests(unittest.TestCase):
    """A ROM patch goes to its base ROM's console (issue 1169)."""

    ROM = b"tiny-made-up-rom"

    def setUp(self):
        from tests.test_rom_patches import bps, ips

        self.bps, self.ips = bps, ips
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.src = self.root / "src"
        self.src.mkdir()
        self.roms = self.root / "roms"
        self.addCleanup(self._tmp.cleanup)

    def _write(self, relative, data):
        path = self.src / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def _library_rom(self, console, name, data=None):
        path = self.roms / console / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.ROM if data is None else data)
        return path

    def _bps(self):
        return self.bps(self.ROM, b"TINY-made-up-rom", [("tr", b"TINY"), ("sr", 12)])

    def _ips(self):
        return self.ips([(0, b"T")])

    def test_a_patch_follows_the_rom_it_was_imported_with(self):
        rom = self._write("Zelda.sfc", self.ROM)
        patch = self._write("Zelda (Translation).ips", self._ips())
        # Moved: the ROM is gone from where it was when the patch is placed.
        result = import_roms([rom, patch], self.roms, mode="move")
        self.assertEqual(result["unknown"], [])
        self.assertTrue((self.roms / "SFC" / "Zelda (Translation).ips").exists())

    def test_a_patch_alone_finds_its_console_in_the_library(self):
        self._library_rom("SFC", "Some Game.sfc")
        self._library_rom("FC", "Other.nes", b"other")
        patch = self._write("Renamed Hack.bps", self._bps())
        self.assertEqual(collect_ambiguous_extensions([patch], roms_dir=self.roms), {})
        result = import_roms([patch], self.roms)
        self.assertEqual(result["unknown"], [])
        self.assertTrue((self.roms / "SFC" / "Renamed Hack.bps").exists())

    def test_by_name_when_only_one_console_has_the_game(self):
        library = {"GBA": [{"name": "Zelda", "path": "/r/GBA/Zelda.gba", "console": "GBA"}]}
        patch = self._write("Zelda (Hack).ips", self._ips())
        self.assertEqual(
            collect_ambiguous_extensions([patch], library=lambda console: library.get(console, [])), {},
        )
        library["SFC"] = [{"name": "Zelda", "path": "/r/SFC/Zelda.sfc", "console": "SFC"}]
        ambiguous = collect_ambiguous_extensions([patch], library=lambda console: library.get(console, []))
        self.assertIn("SFC", ambiguous[".ips"])

    def test_a_patch_with_no_base_asks_for_the_console(self):
        patch = self._write("Mystery.ips", self._ips())
        ambiguous = collect_ambiguous_extensions([patch])
        self.assertIn("SFC", ambiguous[".ips"])
        self.assertIn("GBA", ambiguous[".ips"])
        result = import_roms([patch], self.roms)
        self.assertEqual(result["unknown"], [str(patch)])
        # The console the user picked, as an override or as the target.
        result = import_roms([patch], self.roms, console_overrides={".ips": "GBA"})
        self.assertTrue((self.roms / "GBA" / "Mystery.ips").exists())
        import_roms([patch], self.roms, forced_console="MD")
        self.assertTrue((self.roms / "MD" / "Mystery.ips").exists())

    def test_a_zip_with_a_rom_and_its_patch(self):
        archive = self.src / "Zelda.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("Zelda.sfc", self.ROM)
            zf.writestr("Zelda (Translation).ips", self._ips())
            zf.writestr("docs/", "")
            zf.writestr(".hidden.ips", self._ips())
            zf.writestr("readme.txt", "hi")
        result = import_roms([archive], self.roms, mode="move")
        self.assertEqual(result["unknown"], [])
        self.assertTrue((self.roms / "SFC" / "Zelda.zip").exists())
        # Copied out of the zip, which is gone with the move.
        self.assertTrue((self.roms / "SFC" / "Zelda (Translation).ips").exists())
        self.assertFalse((self.roms / "SFC" / ".hidden.ips").exists())

    def test_a_zip_holding_only_a_patch_is_not_a_game(self):
        self._library_rom("SFC", "Zelda.sfc")
        archive = self.src / "Zelda Hack.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("Zelda Hack.bps", self._bps())
        result = import_roms([archive], self.roms)
        self.assertEqual(result["unknown"], [])
        self.assertEqual(sorted(p.name for p in (self.roms / "SFC").iterdir()),
                         ["Zelda Hack.bps", "Zelda.sfc"])

    def test_a_patch_entry_that_would_leave_the_staging_folder_is_refused(self):
        # A backslash or a drive is a path on Windows: zip-slip there.
        from openemux.core import rom_importer

        archive = self.src / "Evil.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("a\\..\\..\\Evil.ips", self._ips())
            zf.writestr("C:Evil.ips", self._ips())
            zf.writestr("Fine.ips", self._ips())
        staging = self.root / "staging"
        staging.mkdir()
        written = rom_importer._archive_patches(archive, staging)
        # zipfile on Windows (MSYS2 included) reads a backslash as a
        # separator, so there that entry is only its base name, written
        # inside the staging folder: asked of zipfile, not of the platform.
        with zipfile.ZipFile(archive) as zf:
            backslash_kept = any("\\" in name for name in zf.namelist())
        expected = ["Fine.ips"] if backslash_kept else ["Evil.ips", "Fine.ips"]
        self.assertEqual(sorted(path.name for path in written), expected)
        self.assertTrue(all(path.parent == staging for path in written))
        self.assertEqual(sorted(path.name for path in staging.iterdir()), expected)

    def test_an_unreadable_zip_has_no_patches(self):
        from openemux.core import rom_importer

        broken = self._write("Broken.zip", b"not a zip")
        self.assertEqual(rom_importer._archive_patches(broken, self.root), [])
        self.assertIsNone(rom_importer._size(self.root / "nothing"))
