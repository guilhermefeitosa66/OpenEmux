import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from openemux.core import game_relink, rom_files
from openemux.core.game_relink import (
    QUICK_CHUNK,
    Fingerprint,
    FingerprintStore,
    content_file,
    find_moves,
    fingerprint,
    is_gone,
    plan_relink,
    quick_hash,
)
from openemux.core.rom_files import RomFileStore


class _Folder(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, relative, data=b"game"):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path


class WhatIdentifiesAFileTests(_Folder):
    def test_a_cartridge_is_its_own_content(self):
        rom = self.write("SFC/Game.sfc")
        self.assertEqual(content_file(rom), rom)

    def test_a_cue_sheet_is_identified_by_its_first_track(self):
        track = self.write("PS/Game (Track 1).bin", b"x" * 10)
        self.write("PS/Game (Track 2).bin", b"y" * 10)
        cue = self.write(
            "PS/Game.cue",
            b'FILE "Game (Track 1).bin" BINARY\nFILE "Game (Track 2).bin" BINARY\n',
        )
        self.assertEqual(content_file(cue), track)

    def test_a_playlist_of_sheets_goes_down_to_the_track(self):
        track = self.write("PS/Disc 1.bin", b"x")
        self.write("PS/Disc 1.cue", b'FILE "Disc 1.bin" BINARY\n')
        m3u = self.write("PS/Game.m3u", b"Missing.cue\nDisc 1.cue\n")
        self.assertEqual(content_file(m3u), track)

    def test_a_sheet_naming_nothing_on_disk_is_its_own_content(self):
        cue = self.write("PS/Game.cue", b'FILE "Gone.bin" BINARY\n')
        self.assertEqual(content_file(cue), cue)

    def test_the_depth_stops_a_sheet_listing_itself(self):
        m3u = self.write("PS/Loop.m3u", b"Loop.m3u\n")
        self.assertEqual(content_file(m3u), m3u)


class TheQuickHashTests(_Folder):
    def test_a_small_file_is_read_whole(self):
        small = self.write("a.bin", b"abc")
        self.assertEqual(quick_hash(small, 3), quick_hash(self.write("b.bin", b"abc"), 3))
        self.assertNotEqual(quick_hash(small, 3), quick_hash(self.write("c.bin", b"abd"), 3))

    def test_a_large_file_is_known_by_its_ends(self):
        middle_a = b"a" * QUICK_CHUNK + b"MIDDLE-ONE" + b"z" * QUICK_CHUNK
        middle_b = b"a" * QUICK_CHUNK + b"MIDDLE-TWO" + b"z" * QUICK_CHUNK
        end_c = b"a" * QUICK_CHUNK + b"MIDDLE-ONE" + b"y" * QUICK_CHUNK
        size = len(middle_a)
        first = quick_hash(self.write("1.bin", middle_a), size)
        self.assertEqual(first, quick_hash(self.write("2.bin", middle_b), size))
        self.assertNotEqual(first, quick_hash(self.write("3.bin", end_c), size))


class FingerprintTests(_Folder):
    def test_a_file_is_fingerprinted_with_its_identity_and_names(self):
        rom = self.write("SFC/Game.sfc", b"data")
        print_ = fingerprint(rom, "SFC", "Game")
        stat = rom.stat()
        self.assertEqual((print_.dev, print_.ino, print_.size), (stat.st_dev, stat.st_ino, 4))
        self.assertEqual((print_.console, print_.name), ("SFC", "Game"))
        self.assertEqual(print_.quick, quick_hash(rom, 4))

    def test_an_unchanged_file_is_not_read_again(self):
        rom = self.write("SFC/Game.sfc")
        first = fingerprint(rom)
        with mock.patch.object(game_relink, "quick_hash") as reread:
            again = fingerprint(rom, "SFC", "New name", previous=first)
        reread.assert_not_called()
        self.assertEqual(again.quick, first.quick)
        self.assertEqual(again.name, "New name")

    def test_a_changed_file_is_read_again(self):
        rom = self.write("SFC/Game.sfc", b"one")
        first = fingerprint(rom)
        rom.write_bytes(b"other bytes")
        os.utime(rom, ns=(1, 1))
        self.assertNotEqual(fingerprint(rom, previous=first).quick, first.quick)

    def test_a_sheet_carries_its_track_in_the_stamp(self):
        self.write("PS/T.bin", b"track")
        cue = self.write("PS/Game.cue", b'FILE "T.bin" BINARY\n')
        print_ = fingerprint(cue)
        self.assertEqual(print_.size, 5)
        self.assertEqual(len(print_.stamp.split(":")), 4)

    def test_an_unreadable_file_has_no_fingerprint(self):
        with self.assertLogs("openemux.core.game_relink", "INFO"):
            self.assertIsNone(fingerprint(self.root / "missing.sfc"))


def _print(size=4, quick="q", dev=1, ino=1, console="SFC", name="Game"):
    return Fingerprint(dev=dev, ino=ino, size=size, quick=quick, stamp="s", console=console, name=name)


class GoneTests(_Folder):
    def test_a_file_still_there_is_not_gone(self):
        rom = self.write("SFC/Game.sfc")
        self.assertFalse(is_gone(rom, _print(dev=rom.stat().st_dev)))

    def test_a_file_missing_from_a_mounted_disk_is_gone(self):
        folder = self.root / "SFC"
        folder.mkdir()
        recorded = _print(dev=folder.stat().st_dev)
        self.assertTrue(is_gone(folder / "Moved.sfc", recorded))
        # Its whole folder moved too: the nearest folder left answers.
        self.assertTrue(is_gone(folder / "Sub" / "Deep" / "Moved.sfc", recorded))

    def test_a_file_on_an_unplugged_drive_is_only_unreachable(self):
        # The mount point is left behind, on the system disk.
        mount_point = self.root / "media" / "usb"
        mount_point.mkdir(parents=True)
        recorded = _print(dev=mount_point.stat().st_dev + 1)
        self.assertFalse(is_gone(mount_point / "roms" / "SFC" / "Game.sfc", recorded))

    def test_a_path_with_no_folder_left_at_all_is_unreachable(self):
        with mock.patch.object(Path, "is_dir", return_value=False):
            self.assertFalse(is_gone(self.root / "x" / "Game.sfc", _print()))

    def test_a_drive_that_errors_is_unreachable(self):
        with mock.patch.object(game_relink.os.path, "lexists", side_effect=OSError("io")):
            self.assertFalse(is_gone(self.root / "Game.sfc", _print()))


class FindMovesTests(unittest.TestCase):
    def finder(self, prints):
        """A fingerprint function answering from ``prints``, recording each ask."""
        self.asked = []

        def _fingerprint(path, console, name):
            self.asked.append(path)
            found = prints.get(path)
            if found is None:
                return None
            return Fingerprint(found.dev, found.ino, found.size, found.quick, found.stamp, console, name)

        return _fingerprint

    def test_nothing_gone_or_nothing_new_reads_nothing(self):
        fingerprint_of = self.finder({})
        self.assertEqual(find_moves({}, {"/n.sfc": ("SFC", "N", 4)}, fingerprint_of).moves, [])
        self.assertEqual(find_moves({"/o.sfc": _print()}, {}, fingerprint_of).moves, [])
        self.assertEqual(self.asked, [])

    def test_a_renamed_file_is_found(self):
        gone = {"/r/SFC/Old.sfc": _print(name="Old")}
        new = {"/r/SFC/New.sfc": ("SFC", "New", 4), "/r/SFC/Other.sfc": ("SFC", "Other", 99)}
        plan = find_moves(gone, new, self.finder({"/r/SFC/New.sfc": _print()}))
        self.assertEqual(len(plan.moves), 1)
        move = plan.moves[0]
        self.assertEqual((move.old_path, move.new_path), ("/r/SFC/Old.sfc", "/r/SFC/New.sfc"))
        self.assertEqual((move.old_name, move.new_name), ("Old", "New"))
        self.assertEqual((move.old_console, move.new_console), ("SFC", "SFC"))
        # A file of another size is never read.
        self.assertEqual(self.asked, ["/r/SFC/New.sfc"])
        self.assertEqual(plan.ambiguous, set())

    def test_a_game_moved_to_another_console_folder_takes_that_console(self):
        gone = {"/r/GB/Game.gbc": _print(console="GB")}
        plan = find_moves(gone, {"/r/GBC/Game.gbc": ("GBC", "Game", 4)},
                          self.finder({"/r/GBC/Game.gbc": _print()}))
        self.assertEqual((plan.moves[0].old_console, plan.moves[0].new_console), ("GB", "GBC"))

    def test_an_old_fingerprint_without_a_console_takes_the_new_one(self):
        gone = {"/r/Old.sfc": _print(console="")}
        plan = find_moves(gone, {"/r/New.sfc": ("SFC", "New", 4)}, self.finder({"/r/New.sfc": _print()}))
        self.assertEqual(plan.moves[0].old_console, "SFC")

    def test_other_contents_of_the_same_size_do_not_match(self):
        plan = find_moves({"/o.sfc": _print()}, {"/n.sfc": ("SFC", "N", 4)},
                          self.finder({"/n.sfc": _print(quick="other")}))
        self.assertEqual(plan.moves, [])
        self.assertEqual(plan.ambiguous, set())

    def test_an_unreadable_candidate_is_skipped(self):
        plan = find_moves({"/o.sfc": _print()}, {"/n.sfc": ("SFC", "N", 4)}, self.finder({}))
        self.assertEqual(plan.moves, [])

    def test_two_copies_leave_the_game_alone(self):
        prints = {"/a/G.sfc": _print(ino=2), "/b/G.sfc": _print(ino=3)}
        new = {path: ("SFC", "G", 4) for path in prints}
        with self.assertLogs("openemux.core.game_relink", "INFO"):
            plan = find_moves({"/o/G.sfc": _print(ino=1)}, new, self.finder(prints))
        self.assertEqual(plan.moves, [])
        self.assertEqual(plan.ambiguous, {"/o/G.sfc"})

    def test_of_two_copies_the_one_that_kept_the_inode_is_the_moved_one(self):
        prints = {"/a/G.sfc": _print(ino=1), "/b/G.sfc": _print(ino=3)}
        new = {path: ("SFC", "G", 4) for path in prints}
        plan = find_moves({"/o/G.sfc": _print(ino=1)}, new, self.finder(prints))
        self.assertEqual([move.new_path for move in plan.moves], ["/a/G.sfc"])

    def test_two_gone_games_claiming_one_file_are_both_left_alone(self):
        gone = {"/o/A.sfc": _print(ino=1), "/o/B.sfc": _print(ino=2)}
        with self.assertLogs("openemux.core.game_relink", "INFO"):
            plan = find_moves(gone, {"/n/G.sfc": ("SFC", "G", 4)},
                              self.finder({"/n/G.sfc": _print(ino=9)}))
        self.assertEqual(plan.moves, [])
        self.assertEqual(plan.ambiguous, {"/o/A.sfc", "/o/B.sfc"})

    def test_a_sheet_is_read_whatever_its_size_but_only_when_a_sheet_is_gone(self):
        new = {"/n/Game.cue": ("PS", "Game", 80)}
        prints = {"/n/Game.cue": _print(size=700)}
        self.assertEqual(find_moves({"/o/X.sfc": _print()}, new, self.finder(prints)).moves, [])
        self.assertEqual(self.asked, [])
        plan = find_moves({"/o/Game.cue": _print(size=700)}, new, self.finder(prints))
        self.assertEqual([move.new_path for move in plan.moves], ["/n/Game.cue"])


class FingerprintStoreTests(_Folder):
    def setUp(self):
        super().setUp()
        self.file = self.root / "rom_files.json"
        self.addCleanup(rom_files.forget_stores)

    def test_an_absent_file_is_an_empty_store(self):
        self.assertEqual(FingerprintStore(RomFileStore(self.file)).snapshot(), {})

    def test_the_default_file_is_the_named_store(self):
        with mock.patch.object(rom_files, "store_path", return_value=self.file) as named:
            store = FingerprintStore()
            self.assertEqual(store.store_file, self.file)
            # One store per file, shared with the dump check (issue 1272).
            self.assertIs(FingerprintStore(self.file).files, store.files)
        named.assert_called_once_with("rom_files")

    def test_a_move_without_a_save_waits_for_one(self):
        store = FingerprintStore(RomFileStore(self.file))
        entry = {"dev": 1, "ino": 2, "size": 3, "quick": "q", "stamp": "s", "console": "SFC", "name": "G"}
        store.files.put("/a.sfc", rom_files.FINGERPRINT, entry, save=False)
        store.move("/a.sfc", "/b.sfc", save=False)
        self.assertFalse(self.file.exists())
        store.save()
        self.assertEqual(json.loads(self.file.read_text())["/b.sfc"]["fingerprint"], entry)

    def test_a_broken_file_is_set_aside(self):
        self.file.write_text("{oops", encoding="utf-8")
        with self.assertLogs("openemux.core.state_recovery", "ERROR"):
            self.assertEqual(FingerprintStore(RomFileStore(self.file)).snapshot(), {})
        self.file.write_text("[]", encoding="utf-8")
        with self.assertLogs("openemux.core.state_recovery", "ERROR"):
            self.assertEqual(FingerprintStore(RomFileStore(self.file)).snapshot(), {})

    def test_an_entry_missing_a_field_is_dropped(self):
        self.file.write_text(
            json.dumps({
                "/a.sfc": {"fingerprint": {"dev": 1}},
                "/b.sfc": {"fingerprint": {"dev": 1, "ino": 2, "size": 3, "quick": "q", "stamp": "s"}},
                "/c.sfc": {"fingerprint": "text"},
            }),
            encoding="utf-8",
        )
        store = FingerprintStore(RomFileStore(self.file))
        self.assertIsNone(store.get("/a.sfc"))
        self.assertIsNone(store.get("/c.sfc"))
        self.assertEqual(store.get("/b.sfc"), Fingerprint(1, 2, 3, "q", "s", "", ""))
        self.assertEqual(list(store.snapshot()), ["/b.sfc"])

    def test_known_games_on_disk_are_fingerprinted_and_kept(self):
        rom = self.write("SFC/Game.sfc")
        store = FingerprintStore(RomFileStore(self.file))
        self.assertEqual(store.refresh({str(rom)}, {str(rom): ("SFC", "Game", 4)}), 1)
        again = FingerprintStore(RomFileStore(self.file))
        self.assertEqual(again.get(rom).name, "Game")
        # Nothing changed: nothing read, nothing written.
        with mock.patch.object(rom_files, "atomic_write_text") as write:
            self.assertEqual(again.refresh({str(rom)}, {str(rom): ("SFC", "Game", 4)}), 0)
        write.assert_not_called()

    def test_a_known_game_off_the_index_keeps_its_names(self):
        rom = self.write("SFC/Game.sfc")
        store = FingerprintStore(RomFileStore(self.file))
        store.refresh({str(rom)}, {str(rom): ("SFC", "Game", 4)})
        store.refresh({str(rom)}, {})
        self.assertEqual((store.get(rom).console, store.get(rom).name), ("SFC", "Game"))
        fresh = self.write("SFC/Fresh.sfc")
        store.refresh({str(fresh)}, {})
        self.assertEqual(store.get(fresh).console, "")

    def test_a_gone_game_keeps_its_fingerprint_and_an_unknown_one_is_dropped(self):
        kept = self.write("SFC/Kept.sfc")
        dropped = self.write("SFC/Dropped.sfc")
        store = FingerprintStore(RomFileStore(self.file))
        store.refresh({str(kept), str(dropped)}, {})
        kept.unlink()
        store.refresh({str(kept)}, {})
        self.assertIsNotNone(store.get(kept))
        self.assertIsNone(store.get(dropped))

    def test_an_unreadable_known_game_is_skipped(self):
        rom = self.write("SFC/Game.sfc")
        store = FingerprintStore(RomFileStore(self.file))
        with mock.patch.object(game_relink, "fingerprint", return_value=None):
            self.assertEqual(store.refresh({str(rom)}, {}), 0)
        self.assertIsNone(store.get(rom))

    def test_a_store_that_cannot_be_written_says_so(self):
        rom = self.write("SFC/Game.sfc")
        store = FingerprintStore(RomFileStore(self.file))
        with mock.patch.object(rom_files, "atomic_write_text", side_effect=OSError("full")):
            with self.assertLogs("openemux.core.rom_files", "INFO"):
                store.refresh({str(rom)}, {})

    def test_a_move_carries_the_fingerprint(self):
        rom = self.write("SFC/Game.sfc")
        store = FingerprintStore(RomFileStore(self.file))
        store.refresh({str(rom)}, {str(rom): ("SFC", "Game", 4)})
        store.move(rom, "/r/GBC/New.gbc", "GBC", "New")
        moved = FingerprintStore(RomFileStore(self.file)).get("/r/GBC/New.gbc")
        self.assertEqual((moved.console, moved.name), ("GBC", "New"))
        store.move("/r/GBC/New.gbc", "/r/x.gbc")
        self.assertEqual(store.get("/r/x.gbc").name, "New")
        store.move("/not/known.sfc", "/elsewhere.sfc")
        self.assertIsNone(store.get("/elsewhere.sfc"))


class PlanRelinkTests(_Folder):
    def test_a_game_renamed_on_disk_is_found_and_the_store_kept_up(self):
        old = self.write("SFC/Old.sfc", b"cartridge")
        store = FingerprintStore(self.root / "fp.json")
        store.refresh({str(old)}, {str(old): ("SFC", "Old", 9)})
        new = old.with_name("New.sfc")
        old.rename(new)
        plan = plan_relink(store, {str(old)}, {str(new): ("SFC", "New", 9)})
        self.assertEqual([(m.old_path, m.new_path) for m in plan.moves], [(str(old), str(new))])
        # The gone game keeps its fingerprint until the move is applied.
        self.assertIsNotNone(store.get(old))

    def test_a_known_game_still_indexed_is_not_gone(self):
        rom = self.write("SFC/Game.sfc")
        store = FingerprintStore(self.root / "fp.json")
        store.refresh({str(rom)}, {})
        plan = plan_relink(store, {str(rom)}, {str(rom): ("SFC", "Game", 4)})
        self.assertEqual(plan.moves, [])


if __name__ == "__main__":
    unittest.main()
