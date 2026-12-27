"""Automatic save history (issue 1168).

A copy after a session that changed the save, none after one that did not;
restore takes a copy of what it replaces; a rename carries the history; the
history stays bounded per game and in total, never dropping a game's newest
copy; and a copy is untrusted input on the way back.
"""

import json
import os
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from openemux.core import save_history
from openemux.core.dreamcast_vmu import VmuCardStore
from openemux.core.save_history import (
    COPY_SUFFIX,
    KIND_GAME,
    KIND_SHARED,
    REASON_AFTER_SESSION,
    REASON_BEFORE_IMPORT,
    REASON_BEFORE_LAUNCH,
    REASON_BEFORE_RECEIVE,
    REASON_BEFORE_RESTORE,
    SaveHistory,
    SaveSet,
    game_save_set,
)
from tests.platform_marks import posix_only


class _Clock:
    def __init__(self, start=1_700_000_000.0):
        self.now = start

    def __call__(self):
        self.now += 1.0
        return self.now


class _Fixture:
    def __init__(self, tmp):
        self.tmp = Path(tmp)
        self.roms = self.tmp / "roms" / "SFC"
        self.roms.mkdir(parents=True)
        self.rom = self.roms / "Game.sfc"
        self.rom.write_bytes(b"rom")
        self.srm = self.roms / "Game.srm"
        self.clock = _Clock()
        self.history = SaveHistory(self.tmp / "history", clock=self.clock, device="deck")
        self.set = save_history.game_save_set(self.rom, "SFC")


class SaveSetTests(unittest.TestCase):
    def test_a_game_set_holds_the_saves_beside_the_rom_by_their_suffix(self):
        with TemporaryDirectory() as tmp:
            fx = _Fixture(tmp)
            fx.srm.write_bytes(b"save")
            (fx.roms / "Game.rtc").write_bytes(b"clock")
            (fx.roms / "Game.data.szsnes").write_bytes(b"multi")
            # Neither a ROM, a cover, a sheet, a dotfile, nor another game.
            (fx.roms / "Game.smc").write_bytes(b"rom too")
            (fx.roms / "Game.png").write_bytes(b"art")
            (fx.roms / "Game.m3u").write_text("x")
            (fx.roms / "Game 2.srm").write_bytes(b"other")
            (fx.roms / ".Game.srm").write_bytes(b"hidden")
            self.assertEqual(sorted(fx.set.files()), [".data.szsnes", ".rtc", ".srm"])
            self.assertEqual(fx.set.name, "Game")
            self.assertTrue(fx.set.key.startswith("SFC/Game-"))

    def test_a_longer_stem_beside_the_game_keeps_its_own_saves(self):
        # Game.Two.srm belongs to Game.Two.sfc, never to Game's set: a
        # restore of Game's copy would otherwise write over it.
        with TemporaryDirectory() as tmp:
            fx = _Fixture(tmp)
            fx.srm.write_bytes(b"mine")
            (fx.roms / "Game.Two.sfc").write_bytes(b"rom")
            (fx.roms / "Game.Two.srm").write_bytes(b"theirs")
            self.assertEqual(sorted(fx.set.files()), [".srm"])
            two = save_history.game_save_set(fx.roms / "Game.Two.sfc", "SFC")
            self.assertEqual(sorted(two.files()), [".srm"])

    def test_a_missing_folder_has_no_files(self):
        save_set = SaveSet("SFC", KIND_GAME, Path("/nonexistent/folder"), "Game")
        self.assertEqual(save_set.files(), {})

    def test_the_same_stem_in_two_folders_is_two_sets(self):
        one = save_history.game_save_set("/a/Game.sfc", "SFC")
        two = save_history.game_save_set("/b/Game.sfc", "SFC")
        self.assertNotEqual(one.key, two.key)

    def test_a_game_name_goes_back_beside_the_game_and_nowhere_else(self):
        save_set = save_history.game_save_set("/roms/SFC/Game.sfc", "snes")
        self.assertEqual(save_set.console, "SFC")
        self.assertEqual(save_set.target(".srm"), Path("/roms/SFC/Game.srm"))
        for bad in ("", "/etc/passwd", "../x", ".srm/../../x", "sub/.srm", "srm", ".a\\b"):
            self.assertIsNone(save_set.target(bad), bad)

    def test_gamecube_has_a_shared_memory_card_set(self):
        with TemporaryDirectory() as tmp:
            gc = Path(tmp) / "GC"
            card_dir = gc / "User" / "GC" / "USA" / "Card A"
            card_dir.mkdir(parents=True)
            (card_dir / "01-GAME.gci").write_bytes(b"card")
            (gc / "User" / "GC" / "USA" / "IPL.bin").write_bytes(b"bios")
            for system_file in ("dsp_rom.bin", "dsp_coef.bin", "font_western.bin"):
                (gc / "User" / "GC" / system_file).write_bytes(b"system")
            (gc / "User" / "GC" / ".lock").write_bytes(b"")
            sets = save_history.save_sets_for_rom(gc / "Game.rvz", "GC")
            self.assertEqual([s.kind for s in sets], [KIND_GAME, KIND_SHARED])
            shared = sets[1]
            self.assertEqual(list(shared.files()), ["USA/Card A/01-GAME.gci"])
            self.assertTrue(shared.key.startswith("GC/shared-GC-"))
            self.assertEqual(shared.name, (gc / "User" / "GC").as_posix())
            self.assertEqual(shared.target("USA/x.raw"), gc / "User" / "GC" / "USA" / "x.raw")
            self.assertIsNone(shared.target("../x"))
            # No folder yet: no files.
            self.assertEqual(save_history.shared_save_sets(Path(tmp) / "none" / "G.iso", "GC")[0].files(), {})

    def test_cartridge_consoles_share_nothing(self):
        self.assertEqual(save_history.shared_save_sets("/r/Game.sfc", "SFC"), [])

    def test_a_save_file_finds_its_game_by_the_longest_stem(self):
        with TemporaryDirectory() as tmp:
            fx = _Fixture(tmp)
            (fx.roms / "Game 2.sfc").write_bytes(b"rom")
            save = fx.roms / "Game 2.srm"
            save.write_bytes(b"save")
            found = save_history.save_set_for_file(save, "SFC")
            self.assertEqual(found.stem, "Game 2")
            self.assertEqual(save_history.save_set_for_file(fx.srm, "SFC").stem, "Game")
            self.assertIsNone(save_history.save_set_for_file(fx.roms / "Orphan.srm", "SFC"))
            self.assertIsNone(save_history.save_set_for_file(Path(tmp) / "no" / "x.srm", "SFC"))


class NonUtf8NameTests(unittest.TestCase):
    """Issue 1489: the history of a game whose file name is not valid UTF-8."""

    def test_such_a_name_has_a_folder_of_its_own(self):
        bad, plain = (game_save_set(f"/roms/SFC/{name}.sfc", "SFC").key for name in ("Caf\udce9", "Caf_"))
        self.assertTrue(bad.startswith("SFC/Caf_-"), ascii(bad))
        self.assertNotEqual(bad, plain)

    @posix_only("the path the pinned folder name was made from")
    def test_every_other_folder_keeps_the_name_it_had(self):
        # Taken before the change: a different one would lose the copies.
        self.assertEqual(game_save_set("/roms/SFC/Pokémon.sfc", "SFC").key, "SFC/Pok_mon-8a6b667662")


class SnapshotTests(unittest.TestCase):
    def test_a_copy_holds_the_files_and_a_manifest(self):
        with TemporaryDirectory() as tmp:
            fx = _Fixture(tmp)
            fx.srm.write_bytes(b"save one")
            copy = fx.history.snapshot(fx.set, REASON_AFTER_SESSION, session_seconds=4321)
            self.assertEqual(copy.reason, REASON_AFTER_SESSION)
            self.assertEqual(copy.session_seconds, 4321.0)
            self.assertEqual(copy.device, "deck")
            self.assertEqual(copy.parent, "")
            self.assertEqual(copy.files_size, len(b"save one"))
            self.assertEqual([entry["name"] for entry in copy.files], [".srm"])
            with zipfile.ZipFile(copy.path) as archive:
                self.assertEqual(archive.read("files/.srm"), b"save one")
                manifest = json.loads(archive.read("copy.json"))
            self.assertEqual(manifest["console"], "SFC")
            self.assertEqual(manifest["kind"], KIND_GAME)
            self.assertEqual(manifest["name"], "Game")
            set_file = json.loads((fx.history.set_dir(fx.set) / "set.json").read_text())
            self.assertEqual(set_file["name"], "Game")

    def test_an_unchanged_save_adds_no_copy_and_a_changed_one_does(self):
        with TemporaryDirectory() as tmp:
            fx = _Fixture(tmp)
            fx.srm.write_bytes(b"one")
            first = fx.history.snapshot(fx.set, REASON_BEFORE_LAUNCH)
            self.assertIsNone(fx.history.snapshot(fx.set, REASON_AFTER_SESSION))
            fx.srm.write_bytes(b"two")
            second = fx.history.snapshot(fx.set, REASON_AFTER_SESSION)
            self.assertEqual(second.parent, first.content_hash)
            self.assertEqual([c.id for c in fx.history.copies(fx.set)], [second.id, first.id])
            self.assertEqual(fx.history.newest(fx.set).id, second.id)
            forced = fx.history.snapshot(fx.set, REASON_AFTER_SESSION, force=True)
            self.assertIsNotNone(forced)

    def test_no_save_no_copy(self):
        with TemporaryDirectory() as tmp:
            fx = _Fixture(tmp)
            self.assertIsNone(fx.history.snapshot(fx.set, REASON_AFTER_SESSION))
            self.assertEqual(fx.history.copies(fx.set), [])
            self.assertIsNone(fx.history.newest(fx.set))

    def test_an_unknown_reason_is_a_bug(self):
        with TemporaryDirectory() as tmp:
            fx = _Fixture(tmp)
            with self.assertRaises(ValueError):
                fx.history.snapshot(fx.set, "whenever")

    def test_any_caller_can_label_its_copy(self):
        with TemporaryDirectory() as tmp:
            fx = _Fixture(tmp)
            fx.srm.write_bytes(b"mine")
            copy = fx.history.snapshot(fx.set, REASON_BEFORE_RECEIVE, label="Living room")
            self.assertEqual((copy.reason, copy.label), (REASON_BEFORE_RECEIVE, "Living room"))

    def test_an_unreadable_save_is_left_out(self):
        with TemporaryDirectory() as tmp:
            fx = _Fixture(tmp)
            fx.srm.write_bytes(b"save")
            with mock.patch.object(save_history, "_sha256", side_effect=OSError("denied")):
                self.assertIsNone(fx.history.snapshot(fx.set, REASON_AFTER_SESSION))

    def test_snapshot_rom_copies_the_game_and_its_shared_card(self):
        with TemporaryDirectory() as tmp:
            gc = Path(tmp) / "GC"
            (gc / "User" / "GC").mkdir(parents=True)
            (gc / "User" / "GC" / "MemoryCardA.USA.raw").write_bytes(b"card")
            rom = gc / "Game.iso"
            rom.write_bytes(b"disc")
            history = SaveHistory(Path(tmp) / "h", clock=_Clock(), device="d")
            taken = history.snapshot_rom(rom, "GC", REASON_AFTER_SESSION, session_seconds=60)
            self.assertEqual([c.reason for c in taken], [REASON_AFTER_SESSION])
            self.assertEqual(len(history.copies(save_history.shared_save_sets(rom, "GC")[0])), 1)

    def test_snapshot_rom_survives_a_failing_set(self):
        with TemporaryDirectory() as tmp:
            fx = _Fixture(tmp)
            fx.srm.write_bytes(b"save")
            with mock.patch.object(fx.history, "snapshot", side_effect=OSError("full")):
                self.assertEqual(fx.history.snapshot_rom(fx.rom, "SFC", REASON_AFTER_SESSION), [])

    def test_the_default_device_is_this_host(self):
        with mock.patch.object(save_history.socket, "gethostname", return_value="box"):
            self.assertEqual(SaveHistory("/tmp/unused").device, "box")


class RestoreTests(unittest.TestCase):
    def test_restore_puts_the_old_save_back_and_keeps_the_current_one(self):
        with TemporaryDirectory() as tmp:
            fx = _Fixture(tmp)
            fx.srm.write_bytes(b"good")
            good = fx.history.snapshot(fx.set, REASON_AFTER_SESSION)
            fx.srm.write_bytes(b"ruined")
            outcome = fx.history.restore(fx.set, good.id)
            self.assertEqual(fx.srm.read_bytes(), b"good")
            self.assertEqual(outcome["restored"].id, good.id)
            backup = outcome["backup"]
            self.assertEqual(backup.reason, REASON_BEFORE_RESTORE)
            # Undo is restoring the backup.
            fx.history.restore(fx.set, backup.id)
            self.assertEqual(fx.srm.read_bytes(), b"ruined")

    def test_restoring_the_oldest_of_a_full_set_keeps_it(self):
        # The backup the restore takes prunes the set back to keep; the copy
        # being put back is not the one that goes.
        with TemporaryDirectory() as tmp:
            fx = _Fixture(tmp)
            fx.history.keep = 3
            for index in range(3):
                fx.srm.write_bytes(f"v{index}".encode())
                fx.history.snapshot(fx.set, REASON_AFTER_SESSION)
            oldest = fx.history.copies(fx.set)[-1]
            fx.srm.write_bytes(b"current")
            outcome = fx.history.restore(fx.set, oldest.id)
            self.assertEqual(fx.srm.read_bytes(), b"v0")
            ids = [copy.id for copy in fx.history.copies(fx.set)]
            self.assertEqual(len(ids), 3)
            self.assertIn(oldest.id, ids)
            self.assertIn(outcome["backup"].id, ids)

    def test_the_cap_skips_a_protected_copy(self):
        with TemporaryDirectory() as tmp:
            fx = _Fixture(tmp)
            for index in range(3):
                fx.srm.write_bytes(os.urandom(2048) + bytes([index]))
                fx.history.snapshot(fx.set, REASON_AFTER_SESSION)
            oldest = fx.history.copies(fx.set)[-1]
            fx.history.total_cap = 1
            self.assertEqual(fx.history.prune(protect=(oldest.path,)), 1)
            self.assertIn(oldest.id, [copy.id for copy in fx.history.copies(fx.set)])

    def test_restoring_over_an_unchanged_save_needs_no_backup(self):
        with TemporaryDirectory() as tmp:
            fx = _Fixture(tmp)
            fx.srm.write_bytes(b"same")
            copy = fx.history.snapshot(fx.set, REASON_AFTER_SESSION)
            self.assertIsNone(fx.history.restore(fx.set, copy.id)["backup"])

    def test_restore_brings_back_a_deleted_save_and_leaves_other_files(self):
        with TemporaryDirectory() as tmp:
            fx = _Fixture(tmp)
            fx.srm.write_bytes(b"good")
            copy = fx.history.snapshot(fx.set, REASON_AFTER_SESSION)
            fx.srm.unlink()
            notes = fx.roms / "Game.txt"
            notes.write_text("mine")
            fx.history.restore(fx.set, copy.id)
            self.assertEqual(fx.srm.read_bytes(), b"good")
            self.assertEqual(notes.read_text(), "mine")

    def test_a_shared_copy_restores_into_its_subfolders(self):
        with TemporaryDirectory() as tmp:
            shared = SaveSet("GC", KIND_SHARED, Path(tmp) / "User" / "GC")
            card = shared.directory / "USA" / "Card A" / "a.gci"
            card.parent.mkdir(parents=True)
            card.write_bytes(b"v1")
            history = SaveHistory(Path(tmp) / "h", clock=_Clock(), device="d")
            copy = history.snapshot(shared, REASON_AFTER_SESSION)
            os.remove(card)
            os.rmdir(card.parent)
            history.restore(shared, copy.id)
            self.assertEqual(card.read_bytes(), b"v1")

    def test_an_unknown_copy_raises_key_error(self):
        with TemporaryDirectory() as tmp:
            fx = _Fixture(tmp)
            with self.assertRaises(KeyError):
                fx.history.restore(fx.set, "nope")

    def test_a_tampered_copy_is_refused_and_nothing_is_written(self):
        with TemporaryDirectory() as tmp:
            fx = _Fixture(tmp)
            fx.srm.write_bytes(b"save")
            copy = fx.history.snapshot(fx.set, REASON_AFTER_SESSION)
            with zipfile.ZipFile(copy.path, "a") as archive:
                archive.writestr("files/../../evil", b"x")
            fx.srm.write_bytes(b"current")
            with self.assertRaises(ValueError):
                fx.history.restore(fx.set, copy.id)
            self.assertEqual(fx.srm.read_bytes(), b"current")
            self.assertFalse((Path(tmp) / "evil").exists())

    def test_a_copy_with_no_files_is_refused(self):
        with TemporaryDirectory() as tmp:
            fx = _Fixture(tmp)
            fx.srm.write_bytes(b"save")
            copy = fx.history.snapshot(fx.set, REASON_AFTER_SESSION)
            manifest = zipfile.ZipFile(copy.path).read("copy.json")
            with zipfile.ZipFile(copy.path, "w") as archive:
                archive.writestr("copy.json", manifest)
            with self.assertRaises(ValueError):
                fx.history.restore(fx.set, copy.id)


class ReadCopyTests(unittest.TestCase):
    def test_unreadable_copies_are_skipped(self):
        with TemporaryDirectory() as tmp:
            fx = _Fixture(tmp)
            fx.srm.write_bytes(b"save")
            good = fx.history.snapshot(fx.set, REASON_AFTER_SESSION)
            folder = fx.history.set_dir(fx.set)
            (folder / "00000000T000000000000Z-broken.zip").write_bytes(b"not a zip")
            with zipfile.ZipFile(folder / "00000000T000000000000Z-future.zip", "w") as archive:
                archive.writestr("copy.json", json.dumps({"version": 99, "id": "x", "created_epoch": 1}))
            with zipfile.ZipFile(folder / "00000000T000000000000Z-list.zip", "w") as archive:
                archive.writestr("copy.json", json.dumps([1, 2]))
            self.assertEqual([c.id for c in fx.history.copies(fx.set)], [good.id])
            self.assertIsNone(fx.history.find(fx.set, "missing"))

    def test_a_copy_pruned_before_the_read_is_skipped_quietly(self):
        with TemporaryDirectory() as tmp:
            missing = Path(tmp) / "gone.zip"
            with self.assertNoLogs("openemux.core.save_history", level="WARNING"):
                self.assertIsNone(save_history.read_copy(missing))

    def test_a_copy_without_session_length_reads_as_none(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "c.zip"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("copy.json", json.dumps({
                    "version": 1, "id": "abc", "created_epoch": 5,
                    "files": [{"name": ".srm", "size": 3}, "junk"],
                }))
            copy = save_history.read_copy(path)
            self.assertIsNone(copy.session_seconds)
            self.assertEqual(copy.files_size, 3)
            self.assertEqual(copy.reason, "")


class MoveTests(unittest.TestCase):
    def test_a_renamed_game_keeps_its_history(self):
        with TemporaryDirectory() as tmp:
            fx = _Fixture(tmp)
            fx.srm.write_bytes(b"save")
            copy = fx.history.snapshot(fx.set, REASON_AFTER_SESSION)
            new_rom = fx.roms / "Better Name.sfc"
            self.assertTrue(fx.history.move_rom(fx.rom, new_rom, "SFC"))
            new_set = save_history.game_save_set(new_rom, "SFC")
            self.assertEqual([c.id for c in fx.history.copies(new_set)], [copy.id])
            self.assertEqual(fx.history.copies(fx.set), [])
            set_file = json.loads((fx.history.set_dir(new_set) / "set.json").read_text())
            self.assertEqual(set_file["name"], "Better Name")
            # It restores beside the new name.
            fx.history.restore(new_set, copy.id)
            self.assertEqual((fx.roms / "Better Name.srm").read_bytes(), b"save")

    def test_nothing_to_move(self):
        with TemporaryDirectory() as tmp:
            fx = _Fixture(tmp)
            self.assertFalse(fx.history.move_rom(fx.rom, fx.roms / "Other.sfc", "SFC"))
            self.assertFalse(fx.history.move(fx.set, fx.set))

    def test_a_move_onto_an_existing_history_merges_without_overwriting(self):
        with TemporaryDirectory() as tmp:
            fx = _Fixture(tmp)
            fx.srm.write_bytes(b"a")
            fx.history.snapshot(fx.set, REASON_AFTER_SESSION)
            other_rom = fx.roms / "Other.sfc"
            other_set = save_history.game_save_set(other_rom, "SFC")
            (fx.roms / "Other.srm").write_bytes(b"b")
            fx.history.snapshot(other_set, REASON_AFTER_SESSION)
            # A same-named file on both sides stays where it is.
            clash = next(fx.history.set_dir(other_set).glob("*.zip")).name
            (fx.history.set_dir(fx.set) / clash).write_bytes(b"dup")
            fx.history.move(fx.set, other_set)
            self.assertEqual(len(fx.history.copies(other_set)), 2)


class PruneTests(unittest.TestCase):
    def test_keep_the_newest_n_per_set(self):
        with TemporaryDirectory() as tmp:
            fx = _Fixture(tmp)
            fx.history.keep = 3
            for index in range(5):
                fx.srm.write_bytes(f"v{index}".encode())
                fx.history.snapshot(fx.set, REASON_AFTER_SESSION)
            kept = fx.history.copies(fx.set)
            self.assertEqual(len(kept), 3)
            with zipfile.ZipFile(kept[0].path) as archive:
                self.assertEqual(archive.read("files/.srm"), b"v4")

    def test_the_total_cap_takes_the_oldest_but_never_a_sets_newest(self):
        with TemporaryDirectory() as tmp:
            fx = _Fixture(tmp)
            other_set = save_history.game_save_set(fx.roms / "Other.sfc", "SFC")
            other_srm = fx.roms / "Other.srm"
            for index in range(3):
                fx.srm.write_bytes(os.urandom(2048) + bytes([index]))
                fx.history.snapshot(fx.set, REASON_AFTER_SESSION)
                other_srm.write_bytes(os.urandom(2048) + bytes([index]))
                fx.history.snapshot(other_set, REASON_AFTER_SESSION)
            fx.history.total_cap = 1  # less than any one copy
            removed = fx.history.prune()
            self.assertEqual(removed, 4)
            self.assertEqual(len(fx.history.copies(fx.set)), 1)
            self.assertEqual(len(fx.history.copies(other_set)), 1)
            self.assertGreater(fx.history.total_size(), 0)

    def test_the_cap_stops_once_the_total_fits(self):
        with TemporaryDirectory() as tmp:
            fx = _Fixture(tmp)
            for index in range(3):
                fx.srm.write_bytes(os.urandom(2048) + bytes([index]))
                fx.history.snapshot(fx.set, REASON_AFTER_SESSION)
            fx.history.total_cap = fx.history.total_size() - 1
            self.assertEqual(fx.history.prune(), 1)
            self.assertEqual(len(fx.history.copies(fx.set)), 2)

    def test_a_copy_the_cap_cannot_remove_stays_counted(self):
        with TemporaryDirectory() as tmp:
            fx = _Fixture(tmp)
            for index in range(2):
                fx.srm.write_bytes(bytes([index]))
                fx.history.snapshot(fx.set, REASON_AFTER_SESSION)
            fx.history.total_cap = 1
            with mock.patch.object(save_history, "_remove", return_value=0):
                self.assertEqual(fx.history.prune(), 0)

    def test_under_the_cap_or_no_cap_nothing_goes(self):
        with TemporaryDirectory() as tmp:
            fx = _Fixture(tmp)
            fx.srm.write_bytes(b"a")
            fx.history.snapshot(fx.set, REASON_AFTER_SESSION)
            self.assertEqual(fx.history.prune(), 0)
            fx.history.total_cap = 0
            self.assertEqual(fx.history.prune(), 0)

    def test_an_empty_history_has_no_size(self):
        self.assertEqual(SaveHistory("/nonexistent/history").total_size(), 0)

    def test_a_copy_that_cannot_be_removed_is_reported_and_kept(self):
        with TemporaryDirectory() as tmp:
            fx = _Fixture(tmp)
            fx.history.keep = 1
            fx.srm.write_bytes(b"a")
            fx.history.snapshot(fx.set, REASON_AFTER_SESSION)
            fx.srm.write_bytes(b"b")
            with mock.patch.object(Path, "unlink", side_effect=OSError("busy")):
                fx.history.snapshot(fx.set, REASON_AFTER_SESSION)
            self.assertEqual(len(fx.history.copies(fx.set)), 2)

    def test_a_vanishing_copy_is_not_counted(self):
        with TemporaryDirectory() as tmp:
            fx = _Fixture(tmp)
            fx.srm.write_bytes(b"a")
            fx.history.snapshot(fx.set, REASON_AFTER_SESSION)
            real_stat = Path.stat

            def stat(path, *args, **kwargs):
                # Only the copies vanish: on Python 3.12 Path.is_dir() goes
                # through Path.stat() too, and the root must still be there.
                if path.name.endswith(COPY_SUFFIX):
                    raise OSError("gone")
                return real_stat(path, *args, **kwargs)

            with mock.patch.object(Path, "stat", autospec=True, side_effect=stat):
                self.assertEqual(fx.history._all_copy_files(), [])


class BeforeOverwriteHookTests(unittest.TestCase):
    def test_each_set_is_copied_once_with_the_reason_and_label(self):
        with TemporaryDirectory() as tmp:
            fx = _Fixture(tmp)
            fx.srm.write_bytes(b"mine")
            (fx.roms / "Game.rtc").write_bytes(b"clock")
            hook = save_history.before_overwrite_hook(fx.history, REASON_BEFORE_RECEIVE, label="Deck")
            hook(fx.srm, "SFC")
            hook(fx.roms / "Game.rtc", "SFC")
            hook(fx.roms / "Orphan.srm", "SFC")
            copies = fx.history.copies(fx.set)
            self.assertEqual([(c.reason, c.label) for c in copies], [(REASON_BEFORE_RECEIVE, "Deck")])

    def test_a_failed_copy_does_not_stop_the_writer(self):
        with TemporaryDirectory() as tmp:
            fx = _Fixture(tmp)
            fx.srm.write_bytes(b"mine")
            hook = save_history.before_overwrite_hook(fx.history)
            with mock.patch.object(fx.history, "snapshot", side_effect=OSError("full")):
                hook(fx.srm, "SFC")


class ImportHookTests(unittest.TestCase):
    """Issue 1309: every import asks the same place whether to keep a copy."""

    def test_with_history_on_the_import_copies_before_it_overwrites(self):
        with TemporaryDirectory() as tmp:
            fx = _Fixture(tmp)
            fx.srm.write_bytes(b"mine")
            config = mock.Mock()
            config.get_save_history_enabled.return_value = True
            hook = save_history.import_hook(config, fx.history)
            hook(fx.srm, "SFC")
            self.assertEqual(
                [c.reason for c in fx.history.copies(fx.set)], [save_history.REASON_BEFORE_IMPORT]
            )

    def test_with_history_off_there_is_no_hook(self):
        config = mock.Mock()
        config.get_save_history_enabled.return_value = False
        self.assertIsNone(save_history.import_hook(config, mock.Mock()))


class DreamcastCardTests(unittest.TestCase):
    """Issue 1213: a game's memory card, named after its disc, is in its set."""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        tmp = Path(self._tmp.name)
        self.games = tmp / "roms" / "DC"
        self.games.mkdir(parents=True)
        self.rom = self.games / "Crazy Taxi.chd"
        self.rom.write_bytes(b"disc")
        self.card = self.games / "MK-51035.A1.bin"
        self.card.write_bytes(b"\x01" * 1024)
        self.cards = VmuCardStore(tmp / "vmu_cards.json")
        self.cards.link(self.rom, self.card)
        self.history = SaveHistory(tmp / "history", clock=_Clock(), device="deck", cards=self.cards)

    def test_the_card_is_one_of_the_games_files(self):
        [game_set] = self.history.sets_for_rom(self.rom, "DC")
        self.assertEqual(game_set.cards, ("MK-51035.A1.bin",))
        self.assertEqual(game_set.files(), {"MK-51035.A1.bin": self.card})
        # The key is the game's, card or not.
        self.assertEqual(game_set.key, save_history.game_save_set(self.rom, "DC").key)

    def test_a_card_that_is_gone_or_already_a_stem_save_is_listed_once(self):
        stem = self.games / "Crazy Taxi.A1.bin"
        stem.write_bytes(b"\x02" * 1024)
        game_set = save_history.game_save_set(self.rom, "DC", ("Crazy Taxi.A1.bin", "Gone.A1.bin"))
        files = game_set.files()
        # The same file, not the same string: on MSYS2 a listed path keeps a
        # backslash a joined one does not.
        self.assertEqual(list(files), [".A1.bin"])
        self.assertTrue(files[".A1.bin"].samefile(stem))

    def test_a_copy_of_the_card_restores_only_that_card(self):
        [copy] = self.history.snapshot_rom(self.rom, "DC", REASON_AFTER_SESSION)
        self.card.write_bytes(b"\x09" * 1024)
        [game_set] = self.history.sets_for_rom(self.rom, "DC")
        self.history.restore(game_set, copy.id)
        self.assertEqual(self.card.read_bytes(), b"\x01" * 1024)
        self.assertEqual(game_set.target("MK-51035.A1.bin"), self.card)
        self.assertIsNone(game_set.target("Other.A1.bin"))

    def test_the_games_set_holds_its_linked_card_and_one_about_to_arrive(self):
        # Issue 1307: one place builds the set with the card, so no caller
        # forgets it.
        self.assertEqual(self.history.game_set(self.rom, "DC").cards, ("MK-51035.A1.bin",))
        both = self.history.game_set(self.rom, "DC", ("T-0000X.A1.bin", "MK-51035.A1.bin"))
        self.assertEqual(both.cards, ("MK-51035.A1.bin", "T-0000X.A1.bin"))
        self.assertEqual(both.key, save_history.game_save_set(self.rom, "DC").key)
        plain = SaveHistory(Path(self._tmp.name) / "plain")
        self.assertEqual(plain.game_set(self.rom, "DC").cards, ())

    def test_a_files_name_in_a_copy_is_the_inverse_of_its_target(self):
        game_set = self.history.game_set(self.rom, "DC", ("Crazy Taxi.A1.bin",))
        for path, name in (
            (self.card, "MK-51035.A1.bin"),
            (self.games / "Crazy Taxi.srm", ".srm"),
            # A card under the game's own name is one of its stem saves.
            (self.games / "Crazy Taxi.A1.bin", ".A1.bin"),
            (self.games / "Other.srm", None),
            (self.games / "Crazy Taxi 2.srm", None),
        ):
            with self.subTest(path=path.name):
                self.assertEqual(game_set.copy_name(path), name)
                if name is not None:
                    self.assertEqual(game_set.target(name), path)

    def test_a_shared_files_name_in_a_copy_is_its_path_under_the_folder(self):
        shared = save_history.SaveSet("GC", save_history.KIND_SHARED, self.games / "User")
        self.assertEqual(shared.copy_name(self.games / "User" / "GC" / "card.raw"), "GC/card.raw")
        self.assertIsNone(shared.copy_name(self.card))

    def test_without_a_store_the_set_is_the_stem_saves_alone(self):
        plain = SaveHistory(Path(self._tmp.name) / "plain")
        [game_set] = plain.sets_for_rom(self.rom, "DC")
        self.assertEqual(game_set.files(), {})

    def test_a_card_found_by_path_belongs_to_the_game_that_links_it(self):
        found = save_history.save_set_for_file(self.card, "DC", self.cards)
        self.assertEqual(found.stem, "Crazy Taxi")
        self.assertEqual(found.cards, ("MK-51035.A1.bin",))
        self.assertIsNone(save_history.save_set_for_file(self.card, "DC"))
        self.assertIsNone(save_history.save_set_for_file(self.games / "T-1.A1.bin", "DC", self.cards))

    def test_an_import_copies_the_cards_game_first(self):
        hook = save_history.before_overwrite_hook(self.history, REASON_BEFORE_IMPORT)
        hook(self.card, "DC")
        [game_set] = self.history.sets_for_rom(self.rom, "DC")
        self.assertEqual([c.reason for c in self.history.copies(game_set)], [REASON_BEFORE_IMPORT])


class ReasonTests(unittest.TestCase):
    def test_every_reason_is_listed(self):
        self.assertIn(REASON_BEFORE_IMPORT, save_history.REASONS)
        self.assertEqual(len(set(save_history.REASONS)), len(save_history.REASONS))


if __name__ == "__main__":
    unittest.main()


class RomPatchSaveSetTests(unittest.TestCase):
    """A ROM patch's saves carry its whole file name (issue 1169)."""

    def test_a_patch_and_its_base_rom_keep_their_saves_apart(self):
        with TemporaryDirectory() as tmp:
            roms = Path(tmp)
            for name in ("Game.sfc", "Game.bps", "Game.srm", "Game.bps.srm", "Game.bps.rtc"):
                (roms / name).write_bytes(b"x")
            base = save_history.game_save_set(roms / "Game.sfc", "SFC")
            patch = save_history.game_save_set(roms / "Game.bps", "SFC")
            self.assertEqual(sorted(base.files()), [".srm"])
            self.assertEqual(patch.stem, "Game.bps")
            self.assertEqual(sorted(patch.files()), [".rtc", ".srm"])
            # A save file found on its own goes to the longest name it starts with.
            self.assertEqual(save_history.save_set_for_file(roms / "Game.bps.srm", "SFC").stem, "Game.bps")
            self.assertEqual(save_history.save_set_for_file(roms / "Game.srm", "SFC").stem, "Game")

    def test_a_patch_s_save_left_behind_by_its_patch_is_not_the_rom_s(self):
        # No patch beside it to claim the name, and still not the ROM's.
        with TemporaryDirectory() as tmp:
            roms = Path(tmp)
            for name in ("Game.sfc", "Game.srm", "Game.bps.srm"):
                (roms / name).write_bytes(b"x")
            base = save_history.game_save_set(roms / "Game.sfc", "SFC")
            self.assertEqual(sorted(base.files()), [".srm"])
