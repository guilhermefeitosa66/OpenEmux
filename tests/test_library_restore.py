"""Restoring the whole library from one file (issue 1461)."""

import errno
import json
import os
import shutil
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from openemux.core import game_relink, library_layout, library_stores, rom_files
from openemux.core import library_backup as lb
from openemux.core import library_restore as lr
from openemux.core.game_metadata import MetadataStore
from openemux.core.share import save_sync
from openemux.core.state_recovery import reset_quarantine_log
from tests.library_backup_case import BIG, LibraryCase, relocated, stop_after
from tests.platform_marks import posix_only


def rewrite(source, target, change=None, members=None, compress=False):
    """A copy of an archive with its document changed by ``change(document)``."""
    with zipfile.ZipFile(source) as old, zipfile.ZipFile(target, "w") as new:
        for info in old.infolist():
            data = old.read(info)
            if info.filename == lb.DOCUMENT:
                document = json.loads(data)
                if change is not None:
                    document = change(document) or document
                data = json.dumps(document)
            copy = zipfile.ZipInfo(info.filename)
            copy.compress_type = zipfile.ZIP_DEFLATED if compress else zipfile.ZIP_STORED
            if members is not None:
                members(copy)
            new.writestr(copy, data)
    return target


class RoundTripTests(LibraryCase):
    def test_everything_arrives_in_another_rom_folder(self):
        old = self.filled()
        archive = old.back_up()
        new = self.computer("new", roms="games/my roms")
        result = new.restore(archive)
        self.assertEqual(result, {"action": "restore", "error": None, "mode": "replace", "games": 3, "waiting": 0, "kept": 0, "skipped": 0})
        self.assertEqual(new.files(), old.files())
        self.assertEqual(new.stores(), relocated(old.stores(), old.roms, new.roms))
        self.assertEqual(new.config.waiting_games.paths(), [])
        self.assertFalse(lr.has_pending(new.config))
        self.assertTrue(lr.can_undo(new.config))
        times = {path: (root / path).stat().st_mtime_ns // 10**9 for root in (old.roms, new.roms) for path in old.files()}
        for path, seconds in times.items():
            self.assertEqual((old.roms / path).stat().st_mtime_ns // 10**9, seconds)
        # The scan lists the same games, and the data is theirs.
        self.assertEqual(len(new.scan()), 3)
        new.playlists.remove_missing_favorites()
        self.assertEqual(new.playlists.load_favorites_playlist()[0]["name"], "Alpha")

    def test_the_same_computer_only_gets_its_data_back(self):
        old = self.filled()
        archive = old.back_up()
        before = old.stores()
        old.set_stores(play_history={}, cheats={self.disc: [{"name": "New", "codes": ["1"], "enabled": True}]})
        plan = old.stage(archive)
        self.assertEqual((plan.files, plan.kept, plan.waiting), ([], [], {}))
        self.assertIsNone(old.restart()["error"])
        self.assertEqual(old.stores(), before)

    def test_settings_accounts_and_saves_here_are_untouched(self):
        archive = self.filled().back_up()
        new = self.computer("new")
        new.config.config["ui"]["theme"] = "dark"
        new.config.save_config()
        new.config.store_path("achievements").write_text("token: mine\n", encoding="utf-8")
        save = Path(new.add("SFC/Alpha.srm", b"my save"))
        settings = new.config.store_path("config").read_bytes()
        new.restore(archive)
        self.assertEqual(new.config.store_path("config").read_bytes(), settings)
        self.assertEqual(new.config.store_path("achievements").read_text(), "token: mine\n")
        self.assertEqual(save.read_bytes(), b"my save")

    def test_a_restored_library_can_be_backed_up_again(self):
        old = self.filled()
        new = self.computer("new")
        new.restore(old.back_up())
        third = self.computer("third")
        third.restore(new.back_up())
        self.assertEqual(third.files(), old.files())
        self.assertEqual(third.stores(), relocated(old.stores(), old.roms, third.roms))


class FilesAlreadyHereTests(LibraryCase):
    def setUp(self):
        super().setUp()
        self.archive = self.filled().back_up()
        self.new = self.computer("new")

    def test_a_different_rom_or_bios_of_the_same_name_is_kept(self):
        rom = self.new.add("SFC/Alpha.sfc", b"my own dump")
        same_size = self.new.add("PS/Disc (Track 1).bin", b"ONE" * 100)
        bios = self.new.add("PS/bios/scph5501.bin", b"BIOS")
        plan = self.new.stage(self.archive)
        self.assertEqual(sorted(plan.kept), sorted([rom, bios]))
        self.new.restart()
        self.assertEqual(Path(rom).read_bytes(), b"my own dump")
        self.assertEqual(Path(same_size).read_bytes(), b"ONE" * 100)
        self.assertEqual(Path(bios).read_bytes(), b"BIOS")

    def test_another_game_here_gets_nothing_of_the_one_in_the_backup(self):
        rom = self.new.add("SFC/Alpha.sfc", b"my own game")
        cover = self.new.add("SFC/covers/Alpha.png", b"my cover")
        mine = self.new.add("GBA/Mine.gba", b"mine")
        self.new.set_stores(play_history={rom: {"play_count": 9}, mine: {"play_count": 1}})
        plan = self.new.stage(self.archive)
        self.assertEqual((plan.left_out, plan.kept, plan.cleared), ([rom], [rom], sorted([mine, rom])))
        self.assertEqual(plan.count("label"), 0)
        result = self.new.restart()
        self.assertEqual(result["waiting"], 0)
        self.assertEqual(Path(cover).read_bytes(), b"my cover")
        self.assertFalse((self.new.roms / "SFC" / "labels").exists())
        self.assertNotIn(rom, library_stores.stored_games(self.new.stores()))
        # Once the file here has another name, the same backup brings the game.
        Path(rom).rename(self.new.roms / "SFC" / "My own.sfc")
        library_layout.forget(self.new.roms)
        self.new.restore(self.archive)
        self.assertEqual(Path(rom).read_bytes(), b"alpha" * 10)
        self.assertEqual(self.new.stores()["play_history"][rom]["play_count"], 3)

    def test_another_disc_here_gets_no_tracks_of_the_one_in_the_backup(self):
        self.new.add("PS/Disc.cue", b'FILE "Disc (Track 1).bin" BINARY\n')
        self.new.add("PS/Disc (Track 1).bin", b"another disc")
        plan = self.new.plan(self.archive)[1]
        self.assertEqual(plan.left_out, [str(self.new.roms / "PS" / "Disc.cue")])
        self.assertEqual([file.member for file in plan.files if "/PS/Disc" in file.member], [])

    def test_a_disc_here_without_its_tracks_is_completed(self):
        self.new.add("PS/Disc.cue", (self.tmp / "old" / "roms" / "PS" / "Disc.cue").read_bytes())
        plan = self.new.plan(self.archive)[1]
        self.assertEqual((plan.left_out, plan.kept), ([], []))
        self.assertEqual(len([file for file in plan.files if "/PS/Disc" in file.member]), 2)

    def test_only_the_data_the_backup_replaces_is_counted(self):
        mine = self.new.add("GBA/Mine.gba", b"mine")
        self.new.set_stores(play_history={mine: {"play_count": 1}})
        self.new.config.store_path("cheats").write_text("{", encoding="utf-8")
        self.assertEqual(self.new.plan(self.archive)[1].cleared, [mine])
        without = rewrite(self.archive, self.tmp / "older.zip", lambda document: document["stores"].pop("play_history") and None)
        self.assertEqual(self.new.plan(without)[1].cleared, [])

    def test_stopping_while_the_games_here_are_read(self):
        self.new.add("SFC/Alpha.sfc", b"ALPHA" * 10)
        backup = lr.open_backup(self.archive)
        with self.assertRaises(lb.JobCancelled):
            lr.plan_restore(backup, self.new.config, self.new.scan(), cancelled=lambda: True)

    def test_a_disk_that_cannot_hold_a_game_is_seen_before_copying(self):
        with (
            mock.patch.object(lb.os, "lseek", side_effect=OSError(errno.EINVAL, "no")),
            self.assertRaises(lb.BackupError) as caught,
        ):
            self.new.stage(self.archive)
        self.assertEqual(caught.exception.reason, lb.REASON_FILE_TOO_LARGE)
        self.assertEqual(self.new.files(), {})

    def test_what_waits_for_the_restart_is_no_game(self):
        self.new.stage(self.archive)
        self.assertTrue((self.new.roms / lb.STAGING_NAME).is_dir())
        self.assertEqual(self.new.scan(), {})
        self.assertEqual(lb.plan_backup(self.new.roms).files, [])

    def test_a_different_dump_of_the_same_size_is_seen_by_its_fingerprint(self):
        rom = self.new.add("SFC/Alpha.sfc", b"ALPHA" * 10)
        self.assertEqual(self.new.plan(self.archive)[1].kept, [rom])

    def test_a_renamed_game_is_not_copied_again(self):
        renamed = self.new.add("SFC/Renamed.sfc", b"alpha" * 10)
        plan = self.new.stage(self.archive)
        self.assertNotIn("roms/SFC/Alpha.sfc", [file.member for file in plan.files])
        self.new.restart()
        self.assertFalse((self.new.roms / "SFC" / "Alpha.sfc").exists())
        stores = self.new.stores()
        self.assertEqual(stores["play_history"][renamed]["play_count"], 3)
        self.assertEqual(stores["playlists"]["favorites"], [renamed])
        # Its cover is found under the name it has here.
        self.assertEqual((self.new.roms / "SFC" / "covers" / "Renamed.png").read_bytes(), b"cover")
        self.assertFalse((self.new.roms / "SFC" / "covers" / "Alpha.png").exists())

    def test_a_disc_here_under_another_name_brings_no_tracks(self):
        self.new.add("PS/Other.cue", b'FILE "Other 1.bin" BINARY\nFILE "Other 2.bin" BINARY\n')
        self.new.add("PS/Other 1.bin", b"one" * 100)
        self.new.add("PS/Other 2.bin", b"two" * 100)
        plan = self.new.plan(self.archive)[1]
        self.assertEqual([file.member for file in plan.files if "/PS/Disc" in file.member], [])

    def test_a_cover_of_the_backup_takes_the_place_of_the_one_here(self):
        self.new.add("SFC/Alpha.sfc", b"alpha" * 10)
        self.new.add("SFC/covers/Alpha.jpg", b"my jpg")
        self.new.add("SFC/covers/Alpha.png", b"my png")
        self.new.add("SFC/labels/Alpha.png", b"label")
        plan = self.new.stage(self.archive)
        self.assertEqual((plan.count("cover"), plan.count("label"), plan.kept), (1, 0, []))
        self.new.restart()
        covers = {path.name: path.read_bytes() for path in (self.new.roms / "SFC" / "covers").iterdir()}
        self.assertEqual(covers, {"Alpha.png": b"cover"})

    def test_a_game_added_between_the_copy_and_the_start_is_kept(self):
        self.new.stage(self.archive)
        rom = self.new.add("SFC/Alpha.sfc", b"added meanwhile")
        self.assertIsNone(self.new.restart()["error"])
        self.assertEqual(Path(rom).read_bytes(), b"added meanwhile")
        # Another game: the data is only there until the scan has looked.
        self.assertEqual(self.new.config.waiting_games.paths(), [rom])
        self.assertEqual(self.new.config.waiting_games.find({rom}, self.new.scan()), [])
        free = str(Path(rom).with_name("Alpha (2).sfc"))
        self.assertEqual(self.new.config.waiting_games.displaced(()), [("SFC", rom, free)])
        self.assertFalse((self.new.roms / lb.STAGING_NAME).exists())


class FoldersTests(LibraryCase):
    def test_a_console_folder_with_another_name_here(self):
        archive = self.filled().back_up()
        new = self.computer("new")
        new.add("SNES/Mine.sfc", b"mine")
        new.restore(archive)
        self.assertEqual((new.roms / "SNES" / "Alpha.sfc").read_bytes(), b"alpha" * 10)
        self.assertEqual((new.roms / "SNES" / "covers" / "Alpha.png").read_bytes(), b"cover")
        self.assertFalse((new.roms / "SFC").exists())
        self.assertEqual(list(new.stores()["play_history"]), [str(new.roms / "SNES" / "Alpha.sfc")])

    def two_folders(self):
        old = self.computer("old")
        old.add("SFC/Game.sfc", b"one")
        hack = old.add("SNES/Game.sfc", b"two")
        old.add("SNES/covers/Game.png", b"picture")
        old.add("SNES/bios/nothing.txt")
        old.set_stores(cheat_picks={hack: "Hack"})
        return old.back_up()

    def test_a_second_folder_goes_below_the_main_one(self):
        new = self.computer("new")
        new.restore(self.two_folders())
        self.assertEqual((new.roms / "SFC" / "SNES" / "Game.sfc").read_bytes(), b"two")
        self.assertEqual((new.roms / "SFC" / "covers" / "Game.png").read_bytes(), b"picture")
        self.assertEqual(new.stores()["cheat_picks"], {str(new.roms / "SFC" / "SNES" / "Game.sfc"): "Hack"})
        self.assertEqual(len(new.scan()), 2)

    def test_a_second_folder_that_is_here_too_is_used(self):
        new = self.computer("new")
        new.add("SFC/Mine.sfc")
        new.add("SNES/Mine too.sfc")
        new.restore(self.two_folders())
        self.assertEqual((new.roms / "SNES" / "Game.sfc").read_bytes(), b"two")

    def test_a_bios_the_core_reads_in_a_subfolder(self):
        old = self.computer("old")
        old.add("DC/bios/dc/dc_boot.bin", b"boot")
        new = self.computer("new")
        new.restore(old.back_up())
        self.assertEqual(new.files(), {"DC/bios/dc/dc_boot.bin": b"boot"})

    def test_a_console_folder_that_is_a_link_is_filled_where_it_points(self):
        archive = self.filled().back_up()
        new = self.computer("new")
        disk = self.tmp / "disk2"
        disk.mkdir()
        (new.roms / "SFC").symlink_to(disk)
        library_layout.forget(new.roms)
        new.restore(archive)
        self.assertEqual((disk / "Alpha.sfc").read_bytes(), b"alpha" * 10)
        self.assertEqual(list(new.stores()["play_history"]), [str(new.roms / "SFC" / "Alpha.sfc")])

    def test_two_names_that_are_one_here(self):
        """Two folders' covers of one name: the first is taken, the other told."""
        old = self.computer("old")
        old.add("SFC/covers/Game.png", b"first")
        old.add("SNES/covers/Game.png", b"second")
        new = self.computer("new")
        plan = new.stage(old.back_up())
        self.assertEqual(plan.kept, [str(new.roms / "SFC" / "covers" / "Game.png")])
        new.restart()
        self.assertEqual(new.files(), {"SFC/covers/Game.png": b"first"})


    def test_two_games_that_are_one_here(self):
        """The file that is copied keeps its data; the other game is told."""
        old = self.computer("old")
        first, second = old.add("SFC/Game.sfc", b"one"), old.add("SNES/Game.sfc", b"two")
        old.set_stores(cheat_picks={first: "First", second: "Second"})
        new = self.computer("new")
        with mock.patch.object(lr._Places, "game", lambda places, _folder, _console, path: new.roms / "SFC" / path):
            plan = new.stage(old.back_up())
        target = str(new.roms / "SFC" / "Game.sfc")
        self.assertEqual((plan.left_out, plan.kept), ([target], [target]))
        new.restart()
        self.assertEqual(new.stores()["cheat_picks"], {target: "First"})


class WaitingTests(LibraryCase):
    def test_a_game_with_no_file_anywhere_waits(self):
        old = self.computer("old")
        missing = old.add("SFC/Later.sfc", b"later")
        old.set_stores(playlists={"favorites": [missing], "collections": []}, cheat_picks={missing: "Later"})
        old.config.waiting_games.replace({})
        old.scan()
        store = game_relink.FingerprintStore(rom_files.store_for(old.config.store_path("rom_files")))
        store.refresh({missing}, old.playlists.indexed_roms())
        Path(missing).unlink()
        archive = old.back_up()

        new = self.computer("new")
        new.add("SFC/Other.sfc", b"other")
        self.assertEqual(new.restore(archive)["waiting"], 1)
        expected = str(new.roms / "SFC" / "Later.sfc")
        self.assertEqual(new.config.waiting_games.paths(), [expected])
        self.assertEqual(new.stores()["cheat_picks"], {expected: "Later"})

        arrived = new.add("SFC/Under another name.sfc", b"later")
        move, = new.config.waiting_games.find({expected}, new.scan())
        self.assertEqual((move.old_path, move.new_path), (expected, arrived))

    def test_a_file_this_computer_cannot_name_leaves_its_game_waiting(self):
        old = self.computer("old")
        old.set_stores(cheat_picks={old.add("SFC/What.sfc"): "What"})
        name = "What?.sfc"  # written into the archive only: Windows cannot make the file

        def renamed(document):
            for entry in [*document["games"], *document["files"]]:
                entry["path"] = name

        archive = rewrite(old.back_up(), self.tmp / "renamed.zip", renamed)
        new = self.computer("new")
        with mock.patch.object(lr, "IS_WINDOWS", True):
            plan = new.stage(archive)
        self.assertEqual((plan.skipped, list(plan.waiting)), ([name], ["g0"]))

    def test_names_each_system_can_make(self):
        self.assertFalse(lr._can_be_named_here("x" * 252 + ".sfc"))
        with mock.patch.object(lr, "IS_WINDOWS", False):
            self.assertTrue(lr._can_be_named_here("sub/Game: Two?.sfc"))
        with mock.patch.object(lr, "IS_WINDOWS", True):
            for name in ("a?.sfc", "con.sfc", "trailing ", "dot./a.sfc", "tab\t.sfc", "Caf\udce9.sfc"):
                self.assertFalse(lr._can_be_named_here(name), name)
            self.assertTrue(lr._can_be_named_here("Console.sfc"))
        with mock.patch.object(lr, "IS_MACOS", True):
            self.assertFalse(lr._can_be_named_here("Caf\udce9.sfc"))


class UndoTests(LibraryCase):
    def setUp(self):
        super().setUp()
        self.archive = self.filled().back_up()
        self.new = self.computer("new")
        mine = self.new.add("SFC/Mine.sfc", b"mine")
        self.new.add("SFC/covers/Alpha.jpg", b"my jpg")
        self.new.set_stores(play_history={mine: {"last_played": 1.0, "play_count": 1, "play_seconds": 2.0}})
        self.before = self.new.stores()

    def undo(self):
        self.assertTrue(lr.stage_undo(self.new.config))
        return self.new.restart()

    def test_data_and_covers_come_back_and_added_games_stay(self):
        self.new.restore(self.archive)
        self.assertNotEqual(self.new.stores(), self.before)
        result = self.undo()
        self.assertEqual(result, {"action": "undo", "error": None})
        self.assertEqual(self.new.stores(), self.before)
        files = self.new.files()
        self.assertEqual(files["SFC/covers/Alpha.jpg"], b"my jpg")
        self.assertNotIn("SFC/covers/Alpha.png", files)
        self.assertEqual(files["SFC/Alpha.sfc"], b"alpha" * 10)
        self.assertEqual(files["SFC/Mine.sfc"], b"mine")
        self.assertFalse(lr.can_undo(self.new.config) or lr.stage_undo(self.new.config))
        self.assertEqual(list((self.new.config.store_path("library_restore")).iterdir()), [])

    def test_a_hidden_game_is_hidden_after_the_restore_and_as_before_after_the_undo(self):
        def store(computer):
            return MetadataStore(computer.config.get_game_metadata_file())

        def hidden(computer):
            return {Path(path).relative_to(computer.roms).as_posix() for path in store(computer).hidden_paths()}

        old = self.computer("hiding")
        game = old.add("SFC/Alpha.sfc", b"alpha" * 10)
        old.add("SFC/Beta.sfc", b"beta" * 10)
        store(old).set_hidden([game], True)
        archive = old.back_up()
        # Here it is the other way round: Alpha shows, Beta and Mine do not.
        self.new.add("SFC/Alpha.sfc", b"alpha" * 10)
        beta = self.new.add("SFC/Beta.sfc", b"beta" * 10)
        store(self.new).set_hidden([beta, str(self.new.roms / "SFC" / "Mine.sfc")], True)
        self.new.restore(archive)
        self.assertEqual(hidden(self.new), {"SFC/Alpha.sfc"})
        self.undo()
        self.assertEqual(hidden(self.new), {"SFC/Beta.sfc", "SFC/Mine.sfc"})

    def test_only_the_last_restore_can_be_undone(self):
        self.new.restore(self.archive)
        after_first = self.new.stores()
        cover = self.new.roms / "SFC" / "covers" / "Alpha.png"
        cover.write_bytes(b"edited")
        self.new.restore(self.archive)
        self.assertEqual(cover.read_bytes(), b"cover")
        self.undo()
        self.assertEqual(self.new.stores(), after_first)
        self.assertEqual(cover.read_bytes(), b"edited")

    def test_a_kept_cover_that_is_gone_does_not_stop_the_undo(self):
        self.new.restore(self.archive)
        for folder in self.new.config.store_path("library_restore").glob("art-*"):
            shutil.rmtree(folder)
        self.assertIsNone(self.undo()["error"])
        self.assertEqual(self.new.stores(), self.before)

    def test_an_undo_that_fails_can_be_tried_again(self):
        self.new.restore(self.archive)
        restored = self.new.snapshot()
        lr.stage_undo(self.new.config)
        with mock.patch.object(library_stores, "write_stores", side_effect=[OSError("full"), None]):
            self.assertIn("full", self.new.restart()["error"])
        self.assertEqual(self.new.snapshot(), restored)
        self.assertIsNone(self.undo()["error"])
        self.assertEqual(self.new.stores(), self.before)

    def test_an_undo_that_cannot_be_noted(self):
        self.new.restore(self.archive)
        with mock.patch.object(lr, "atomic_write_text", side_effect=OSError(errno.ENOSPC, "full")):
            with self.assertRaises(lb.BackupError):
                lr.stage_undo(self.new.config)


class StoppedTests(LibraryCase):
    """Stopping or failing while the files are copied changes nothing."""

    def setUp(self):
        super().setUp()
        old = self.filled()
        old.add("SFC/Big.sfc", b"x" * BIG)
        self.archive = old.back_up()
        self.new = self.computer("new")
        self.new.add("SFC/covers/Alpha.jpg", b"my jpg")
        self.new.set_stores(cheat_picks={self.new.add("SFC/Mine.sfc"): "Mine"})
        self.backup, self.plan = self.new.plan(self.archive)
        self.before = self.new.snapshot()

    def assert_unchanged(self):
        self.assertEqual(self.new.snapshot(), self.before)
        self.assertFalse(lr.has_pending(self.new.config))
        self.assertFalse(lb.Leftovers(self.new.config).note.exists())
        self.assertIsNone(self.new.restart())
        self.assertEqual(self.new.snapshot(), self.before)

    def test_stopping_at_any_point(self):
        for answers in range(len(self.plan.files) + 1):
            with self.subTest(answers), self.assertRaises(lb.JobCancelled):
                lr.stage_restore(self.backup, self.plan, self.new.config, cancelled=stop_after(answers))
            self.assert_unchanged()
        with self.assertRaises(lb.JobCancelled):
            lr.plan_restore(self.backup, self.new.config, {}, cancelled=lambda: True)

    def test_too_little_space_is_said_first(self):
        with mock.patch("shutil.disk_usage", return_value=mock.Mock(free=5)), self.assertRaises(lb.BackupError) as caught:
            lr.stage_restore(self.backup, self.plan, self.new.config)
        self.assertEqual(caught.exception.reason, lb.REASON_NO_SPACE)
        self.assertEqual(caught.exception.needed, self.plan.total_bytes + lb.SPACE_MARGIN)
        self.assert_unchanged()

    def test_a_disk_that_fills_up(self):
        with mock.patch.object(lr, "_write_pending", side_effect=OSError(errno.ENOSPC, "full")):
            with self.assertRaises(lb.BackupError) as caught:
                lr.stage_restore(self.backup, self.plan, self.new.config)
        self.assertEqual(caught.exception.reason, lb.REASON_FAILED)
        self.assert_unchanged()

    def test_a_flipped_bit_in_a_rom(self):
        data = bytearray(self.archive.read_bytes())
        data[data.index(b"alphaalpha")] ^= 1
        self.archive.write_bytes(data)
        with self.assertRaises(lb.BackupError) as caught:
            lr.stage_restore(self.backup, self.plan, self.new.config)
        self.assertEqual(caught.exception.reason, lb.REASON_DAMAGED)
        self.assert_unchanged()

    def test_a_member_that_ends_early(self):
        self.plan.files[0].size += 1
        with self.assertRaises(lb.BackupError) as caught:
            lr.stage_restore(self.backup, self.plan, self.new.config)
        self.assertEqual(caught.exception.reason, lb.REASON_DAMAGED)
        self.assert_unchanged()

    def test_a_second_restore_replaces_one_that_waits(self):
        lr.stage_restore(self.backup, self.plan, self.new.config)
        lr.stage_restore(self.backup, self.plan, self.new.config)
        lr.discard_pending(self.new.config)
        self.assert_unchanged()

    def test_the_progress_is_in_bytes(self):
        seen = []
        lr.stage_restore(self.backup, self.plan, self.new.config, progress=lambda *step: seen.append(step))
        self.assertEqual(seen[-1], (self.plan.total_bytes, self.plan.total_bytes))

    def test_a_system_without_sync(self):
        with mock.patch.object(lr, "os", mock.Mock(wraps=os, spec=[name for name in dir(os) if name != "sync"])):
            lr.stage_restore(self.backup, self.plan, self.new.config)
        self.assertTrue(lr.has_pending(self.new.config))

    def test_nothing_is_scanned_while_it_waits(self):
        lr.stage_restore(self.backup, self.plan, self.new.config)
        self.assertEqual(len(self.new.scan()), 1)

    def test_folders_on_another_disk_are_staged_there(self):
        """Each disk is asked for the room of its own files, in one sum."""
        real_stat = Path.stat
        other = self.new.roms / "PS"
        (other / "bios").mkdir(parents=True)

        def stat(path, **kwargs):
            info = real_stat(path, **kwargs)
            if path == other or other in path.parents:
                return mock.Mock(wraps=info, st_dev=-1, st_mode=info.st_mode, st_size=info.st_size)
            return info

        asked = []
        with mock.patch.object(Path, "stat", stat), mock.patch.object(lr, "check_space", lambda *a: asked.append(a)):
            self.assertEqual(lr._staging_for(other / "x.bin", self.new.roms), other / lb.STAGING_NAME)
            folders = {}
            for file in self.plan.files:
                folders.setdefault(lr._staging_for(file.target, self.new.roms), []).append(file)
            self.assertEqual(len(folders), 3)
            lr._check_disks(folders)
        self.assertEqual(len(asked), 2)
        self.assertEqual(sum(size for _folder, size in asked), self.plan.total_bytes)


class SwapTests(LibraryCase):
    """The second half: old or new, never a mix, wherever it is interrupted."""

    STEPS = 40

    def setUp(self):
        super().setUp()
        self.addCleanup(reset_quarantine_log)
        self.archive = self.filled().back_up()

    def prepared(self, name):
        new = self.computer(name)
        new.add("SFC/covers/Alpha.jpg", b"my jpg")
        new.set_stores(cheat_picks={new.add("SFC/Mine.sfc"): "Mine"})
        before = new.snapshot()
        new.stage(self.archive)
        return new, before

    def failing(self, at, error):
        """Fail the ``at``-th thing the swap does to the disk."""
        count = [0]

        def wrap(real):
            def step(*args, **kwargs):
                count[0] += 1
                if count[0] == at:
                    raise error
                return real(*args, **kwargs)
            return step

        return (
            mock.patch.object(lr, "_move", wrap(lr._move)),
            mock.patch.object(lr, "atomic_write_text", wrap(lr.atomic_write_text)),
            mock.patch.object(lr.os, "replace", wrap(os.replace)),
            count,
        )

    def run_failing(self, new, at, error):
        move, write, replace, count = self.failing(at, error)
        with move, write, replace:
            try:
                return new.restart(), count[0]
            except KeyboardInterrupt:
                new.reload()
                return "killed", count[0]

    def test_an_error_at_any_step_puts_everything_back(self):
        for at in range(1, self.STEPS):
            new, before = self.prepared(f"error-{at}")
            result, steps = self.run_failing(new, at, OSError(errno.EIO, "broken disk"))
            if steps < at:
                self.assertIsNone(result["error"])
                break
            with self.subTest(at):
                self.assertIn("broken disk", result["error"])
                self.assertEqual(new.snapshot(), before)
                self.assertFalse(lr.has_pending(new.config) or lr.can_undo(new.config))
                self.assertIsNone(new.restart())
        self.assertGreater(at, 10)

    def test_a_crash_at_any_step_is_finished_by_the_next_start(self):
        whole, before = self.prepared("whole")
        whole.restart()
        for at in range(1, self.STEPS):
            new, _before = self.prepared(f"crash-{at}")
            result, steps = self.run_failing(new, at, KeyboardInterrupt())
            if steps < at:
                break
            with self.subTest(at):
                self.assertEqual(result, "killed")
                self.assertIsNone(new.restart()["error"])
                self.assertEqual(new.files(), whole.files())
                self.assertEqual(new.stores(), relocated(whole.stores(), whole.roms, new.roms))
                # And what the undo brings back is the state before all of it.
                lr.stage_undo(new.config)
                new.restart()
                self.assertEqual(new.stores(), relocated(before[1], whole.roms, new.roms))
                self.assertEqual(new.files()["SFC/covers/Alpha.jpg"], b"my jpg")
        self.assertGreater(at, 10)

    def test_a_crash_after_the_last_step_keeps_the_undo(self):
        new, before = self.prepared("late")
        with mock.patch.object(lr._Swap, "_finish", autospec=True, side_effect=self._finish_then_die):
            with self.assertRaises(KeyboardInterrupt):
                lr.apply_pending(new.config)
        new.reload()
        self.assertTrue(lr.has_pending(new.config) and lr.can_undo(new.config))
        self.assertIsNone(new.restart()["error"])
        self.assertFalse(lr.has_pending(new.config))
        lr.stage_undo(new.config)
        new.restart()
        self.assertEqual(new.stores(), before[1])

    @staticmethod
    def _finish_then_die(swap):
        os.replace(swap.before_file, swap.undo)
        raise KeyboardInterrupt

    def test_a_backup_of_another_swap_is_never_used(self):
        new, before = self.prepared("stale")
        stale = new.config.store_path("library_restore") / "before.json"
        stale.write_text(json.dumps({"id": "another", "art": [], "stores": {}, "waiting": {}}), encoding="utf-8")
        new.restart()
        lr.stage_undo(new.config)
        new.restart()
        self.assertEqual(new.stores(), before[1])

    def test_an_incomplete_copy_changes_nothing(self):
        new, before = self.prepared("short")
        staged = sorted((new.roms / lb.STAGING_NAME).iterdir())[0]
        staged.write_bytes(b"")
        self.assertIn("incomplete", new.restart()["error"])
        self.assertEqual(new.snapshot(), before)

    def test_another_rom_folder_since_then_changes_nothing(self):
        new, before = self.prepared("moved")
        new.config.config["roms_path"] = str(self.tmp / "elsewhere")
        self.assertIn("ROM folder", lr.apply_pending(new.config)["error"])
        new.config.config["roms_path"] = str(new.roms)
        self.assertEqual(new.snapshot(), before)
        new.restore(self.archive)
        self.assertTrue(lr.can_undo(new.config))
        new.config.config["roms_path"] = str(self.tmp / "elsewhere")
        self.assertFalse(lr.can_undo(new.config) or lr.stage_undo(new.config))

    def test_when_even_putting_back_fails_the_next_start_goes_forward(self):
        new, _before = self.prepared("twice")
        with mock.patch.object(library_stores, "write_stores", side_effect=OSError("read-only")):
            self.assertIn("read-only", new.restart()["error"])
        self.assertTrue(lr.has_pending(new.config))

    def test_a_time_that_cannot_be_set_is_no_failure(self):
        new, _before = self.prepared("times")
        with mock.patch.object(lr.os, "utime", side_effect=OSError("no")):
            self.assertIsNone(new.restart()["error"])

    def test_a_store_damaged_meanwhile_is_set_aside(self):
        new, _before = self.prepared("damaged")
        new.config.store_path("cheats").write_text("{", encoding="utf-8")
        self.assertIsNone(new.restart()["error"])
        self.assertTrue(list(new.config_dir.glob("cheats.json.broken-*")))

    def test_an_unreadable_note_is_nothing_to_do(self):
        new = self.computer("odd")
        folder = new.config.store_path("library_restore")
        folder.mkdir()
        (folder / "pending.json").write_text("{", encoding="utf-8")
        self.assertIsNone(new.restart())
        lr.discard_pending(new.config)
        self.assertFalse(lr.has_pending(new.config))

    def test_the_copies_of_a_killed_restore_are_removed(self):
        new = self.computer("killed")
        staging = new.roms / lb.STAGING_NAME
        staging.mkdir()
        (staging / "0").write_bytes(b"half")
        lb.Leftovers(new.config).expect([staging])
        self.assertIsNone(new.restart())
        self.assertFalse(staging.exists())


class AgreedPlayTimeTests(LibraryCase):
    """Issue 1485: what Share Nearby last agreed on, after a restore changed
    play time. ``ShareAfterMergeTests`` has the transfers themselves."""

    PEERS = ("one", "two")

    def setUp(self):
        super().setUp()
        old = self.computer("old")
        self.new = self.computer("new")
        for pc, seconds in ((old, 90), (self.new, 60)):
            changed, same = pc.add("SFC/Changed.sfc", b"changed"), pc.add("SFC/Same.sfc", b"same")
            pc.set_stores(play_history={
                changed: {"last_played": 1.0, "play_count": 1, "play_seconds": seconds},
                same: {"last_played": 1.0, "play_count": 1, "play_seconds": 30},
            })
        self.old, self.changed, self.same = old, changed, same
        self.archive = old.back_up()
        self.agree()

    @staticmethod
    def key(path):
        return save_sync.play_key("SFC", save_sync.rom_identity(path, os.stat(path).st_size))

    def record(self):
        return save_sync.SyncStore(self.new.config.store_path("share") / save_sync.FILE_NAME)

    def agree(self):
        """Both games shared with both peers, a save included."""
        for peer in self.PEERS:
            self.record().record_play_time(peer, {self.key(self.changed): 60, self.key(self.same): 30})
            self.record().record(peer, {f"{self.key(self.changed)}|.srm": "a" * 64})

    def agreed(self):
        """The games with an agreed play time; it is the same for every peer."""
        record = self.record()
        found = [
            {game for game in (self.changed, self.same) if record.play_base(peer, self.key(game)) is not None}
            for peer in self.PEERS
        ]
        self.assertEqual(found[0], found[1])
        for peer in self.PEERS:
            self.assertEqual(record.base(peer, f"{self.key(self.changed)}|.srm"), "a" * 64)
        return found[0]

    def seconds(self):
        return self.new.stores()["play_history"][self.changed]["play_seconds"]

    def test_only_the_games_whose_play_time_changes_are_forgotten(self):
        for mode in lr.MODES:
            with self.subTest(mode):
                self.agree()
                self.new.stage(self.archive, mode=mode)
                self.assertIsNone(self.new.restart()["error"])
                self.assertEqual((self.seconds(), self.agreed()), (90, {self.same}))
                self.agree()
                lr.stage_undo(self.new.config)
                self.assertIsNone(self.new.restart()["error"])
                self.assertEqual((self.seconds(), self.agreed()), (60, {self.same}))

    def test_a_restore_that_changes_no_play_time_forgets_none(self):
        self.new.restore(self.new.back_up())
        self.assertEqual(self.agreed(), {self.changed, self.same})

    def test_a_game_with_no_file_here_yet_forgets_them_all(self):
        # A backup whose third game had no file: the record cannot name it.
        gone = self.old.add("SFC/Gone.sfc", b"gone")
        history = self.old.stores()["play_history"]
        self.old.set_stores(play_history={gone: {"last_played": 1.0, "play_count": 1, "play_seconds": 5}, **history})
        Path(gone).unlink()
        self.new.restore(self.old.back_up())
        self.assertEqual(len(self.new.config.waiting_games.paths()), 1)
        self.assertEqual(self.agreed(), set())

    def test_a_game_that_cannot_be_read_forgets_them_all(self):
        self.new.stage(self.archive)
        with mock.patch.object(save_sync, "file_sha256", side_effect=PermissionError("not yours")):
            self.assertIsNone(self.new.restart()["error"])
        self.assertEqual((self.seconds(), self.agreed()), (90, set()))

    def test_no_game_is_read_when_no_play_time_was_ever_shared(self):
        (self.new.config.store_path("share") / save_sync.FILE_NAME).unlink()
        self.new.stage(self.archive)
        with mock.patch.object(save_sync, "file_sha256") as read:
            self.assertIsNone(self.new.restart()["error"])
        read.assert_not_called()

    def test_a_record_that_cannot_be_written_puts_the_library_back(self):
        self.new.scan()
        before = self.new.snapshot()
        self.new.stage(self.archive)
        with mock.patch.object(save_sync, "atomic_write_text", side_effect=OSError("full")):
            self.assertIn("full", self.new.restart()["error"])
        self.assertEqual(self.new.snapshot(), before)
        self.assertEqual(self.agreed(), {self.changed, self.same})

    def test_a_crash_on_either_side_of_forgetting_is_finished_by_the_next_start(self):
        write_stores = library_stores.write_stores

        def write_then_die(*args):
            write_stores(*args)
            raise KeyboardInterrupt

        for owner, name, dies in (
            (save_sync.SyncStore, "forget_play_time", KeyboardInterrupt),
            (library_stores, "write_stores", KeyboardInterrupt),
            (library_stores, "write_stores", write_then_die),
        ):
            for mode in lr.MODES:
                with self.subTest(name, mode=mode):
                    self.agree()
                    self.new.stage(self.archive, mode=mode)
                    with mock.patch.object(owner, name, side_effect=dies), self.assertRaises(KeyboardInterrupt):
                        self.new.restart()
                    self.new.reload()
                    self.assertIsNone(self.new.restart()["error"])
                    self.assertEqual((self.seconds(), self.agreed()), (90, {self.same}))
                    lr.stage_undo(self.new.config)
                    self.new.restart()
                    self.assertEqual(self.seconds(), 60)

    def test_a_play_time_the_restore_clears_is_forgotten(self):
        # A backup with no time for the changed game: Replace clears it here.
        history = self.old.stores()["play_history"]
        self.old.set_stores(play_history={game: entry for game, entry in history.items() if game.endswith("Same.sfc")})
        self.new.restore(self.old.back_up())
        self.assertNotIn(self.changed, self.new.stores().get("play_history", {}))
        self.assertEqual(self.agreed(), {self.same})

    def test_a_rom_too_large_to_hash_forgets_every_agreed_one_of_its_size(self):
        # Received and kept under another name: the record has the sender's.
        (self.new.config.store_path("share") / save_sync.FILE_NAME).unlink()
        with mock.patch.object(save_sync, "IDENTITY_HASH_LIMIT", 5):
            for peer in self.PEERS:
                self.record().record_play_time(peer, {
                    save_sync.play_key("SFC", "name:sender's name:7"): 60,
                    save_sync.play_key("SFC", "name:other size:8"): 60,
                    self.key(self.same): 30,
                })
            self.new.stage(self.archive)
            self.assertIsNone(self.new.restart()["error"])
            self.assertEqual(self.record().play_time_roms(), {"name:other size:8", save_sync.rom_identity(self.same, 4)})

    def test_past_the_budget_every_agreed_play_time_is_forgotten_unread(self):
        self.new.stage(self.archive)
        with mock.patch.object(lr, "FORGET_HASH_BUDGET", 0), mock.patch.object(save_sync, "file_sha256") as read:
            self.assertIsNone(self.new.restart()["error"])
        read.assert_not_called()
        self.assertEqual((self.seconds(), self.agreed()), (90, set()))


class MoveTests(LibraryCase):
    def test_across_disks_the_file_is_copied_whole(self):
        source, target = self.tmp / "a", self.tmp / "sub" / "b"
        source.write_bytes(b"data")
        with mock.patch.object(lr.os, "rename", side_effect=OSError(errno.EXDEV, "other disk")):
            lr._move(source, target)
        self.assertEqual(target.read_bytes(), b"data")
        self.assertFalse(source.exists())

    def test_any_other_error_is_told(self):
        source = self.tmp / "a"
        source.write_bytes(b"data")
        with mock.patch.object(lr.os, "rename", side_effect=OSError(errno.EACCES, "no")), self.assertRaises(OSError):
            lr._move(source, self.tmp / "b")
        self.assertTrue(source.exists())

    def test_a_taken_name_is_never_overwritten(self):
        source, target = self.tmp / "a", self.tmp / "b"
        source.write_bytes(b"new")
        target.write_bytes(b"old")
        with self.assertRaises(FileExistsError):
            lr._move(source, target)
        self.assertEqual((source.read_bytes(), target.read_bytes()), (b"new", b"old"))


class UntrustedArchiveTests(LibraryCase):
    """An archive can come from anyone."""

    def setUp(self):
        super().setUp()
        old = self.computer("old")
        old.set_stores(cheat_picks={old.add("SFC/Game.sfc", b"game" * 100): "Game"})
        self.archive = old.back_up()
        self.new = self.computer("new")
        self.before = self.new.snapshot()

    def refused(self, path):
        with self.assertRaises(lb.BackupError) as caught:
            lr.open_backup(path)
        self.assertEqual(self.new.snapshot(), self.before)
        return caught.exception.reason

    def changed(self, change=None, **kwargs):
        return rewrite(self.archive, self.tmp / "crafted.zip", change, **kwargs)

    def test_an_unchanged_copy_is_accepted(self):
        self.assertEqual(len(lr.open_backup(self.changed()).files), 1)

    def test_a_path_that_leaves_the_folder(self):
        for path in ("../../evil", "/etc/evil", "a/../../evil", "", "a//b", "./a", "nul\0"):
            def change(document, path=path):
                document["files"][0]["path"] = path
            with self.subTest(path):
                self.assertEqual(self.refused(self.changed(change)), lb.REASON_UNSAFE)

            def change_game(document, path=path):
                document["games"][0]["path"] = path
            with self.subTest(game=path):
                self.assertEqual(self.refused(self.changed(change_game)), lb.REASON_UNSAFE)

    def test_a_folder_that_is_no_plain_name(self):
        for name in ("..", "/tmp", "a/b", ".config", "bios"):
            def change(document, name=name):
                document["folders"] = {name: {"console": "SFC", "primary": False}}
                document["files"][0]["folder"] = name
            with self.subTest(name):
                self.assertEqual(self.refused(self.changed(change)), lb.REASON_UNSAFE)

    def test_windows_separators_and_drives(self):
        for path in ("..\\evil", "C:evil", "a.sfc:stream"):
            def change(document, path=path):
                document["files"][0]["path"] = path
            archive = self.changed(change)
            with self.subTest(path), mock.patch.object(lr, "IS_WINDOWS", True):
                self.assertEqual(self.refused(archive), lb.REASON_UNSAFE)

    def test_a_name_that_is_no_file_name(self):
        def change(document):
            document["files"][0]["path"] = "bad\ud800.sfc"
        self.assertEqual(self.refused(self.changed(change)), lb.REASON_UNSAFE)

    def test_a_link(self):
        def link(info):
            if info.filename.startswith("roms/"):
                info.external_attr = 0o120777 << 16
        self.assertEqual(self.refused(self.changed(members=link)), lb.REASON_UNSAFE)

    def test_a_compressed_member(self):
        self.assertEqual(self.refused(self.changed(compress=True)), lb.REASON_UNSAFE)

        def hidden_by_padding(info):
            if info.filename.startswith("roms/"):
                info.compress_type = zipfile.ZIP_DEFLATED
                info.comment = b"x" * 1000
        self.assertEqual(self.refused(self.changed(members=hidden_by_padding)), lb.REASON_UNSAFE)

    def test_sizes_that_do_not_add_up(self):
        def twice(document):
            document["files"] *= 100
        self.assertEqual(self.refused(self.changed(twice)), lb.REASON_UNSAFE)

        def larger(document):
            document["files"][0]["size"] += 1
        self.assertEqual(self.refused(self.changed(larger)), lb.REASON_DAMAGED)

        real = zipfile.ZipFile.infolist

        def claims_more(archive):
            infos = real(archive)
            infos[0].file_size = 10**15
            return infos

        with mock.patch.object(zipfile.ZipFile, "infolist", claims_more):
            self.assertEqual(self.refused(self.archive), lb.REASON_UNSAFE)
        with mock.patch.object(lr, "MAX_DOCUMENT", 10):
            self.assertEqual(self.refused(self.archive), lb.REASON_UNSAFE)

    def test_the_format_version(self):
        for version, reason in ((2, lb.REASON_NEWER), (0, lb.REASON_DAMAGED), ("1", lb.REASON_DAMAGED), (True, lb.REASON_DAMAGED)):
            def change(document, version=version):
                document["version"] = version
            with self.subTest(version):
                self.assertEqual(self.refused(self.changed(change)), reason)

    def test_other_files(self):
        other = self.tmp / "other.zip"
        with zipfile.ZipFile(other, "w") as archive:
            archive.writestr("openemux-saves.json", "{}")
        self.assertEqual(self.refused(other), lb.REASON_NOT_A_BACKUP)
        for content in ("[]", '{"format": "else"}'):
            with zipfile.ZipFile(other, "w") as archive:
                archive.writestr(lb.DOCUMENT, content)
            self.assertEqual(self.refused(other), lb.REASON_NOT_A_BACKUP)
        other.write_bytes(b"no zip at all")
        self.assertEqual(self.refused(other), lb.REASON_DAMAGED)
        self.assertEqual(self.refused(self.tmp / "missing.zip"), lb.REASON_FAILED)

    def test_a_backup_cut_short(self):
        self.archive.write_bytes(self.archive.read_bytes()[:-30])
        self.assertEqual(self.refused(self.archive), lb.REASON_DAMAGED)

    def test_a_document_of_another_shape(self):
        def without(key):
            return lambda document: {name: value for name, value in document.items() if name != key}

        def put(section, key, value):
            def change(document):
                document[section][0][key] = value
            return change

        changes = [
            without("folders"), without("games"), without("files"), without("stores"),
            put("games", "size", -1), put("games", "size", True), put("games", "parts", "x"), put("games", "console", 3),
            put("files", "member", "roms/none"), put("files", "folder", "MD"), put("files", "mtime_ns", "now"),
            lambda document: {**document, "games": {}}, lambda document: {**document, "stores": {"cheats": 1}},
        ]
        for number, change in enumerate(changes):
            with self.subTest(number):
                self.assertEqual(self.refused(self.changed(change)), lb.REASON_DAMAGED)

    def test_what_has_no_place_here_is_skipped(self):
        def change(document):
            document["folders"]["X"] = {"console": "FUTURE", "primary": True}
            document["games"].append({"folder": "X", "path": "a.x", "console": "FUTURE"})
            document["stores"]["cheat_picks"]["g1"] = "Future"
            document["files"].append({**document["files"][0], "folder": "X", "path": "a.x"})
            document["files"] = document["files"][1:]
        plan = self.new.stage(self.changed(change))
        self.assertEqual((plan.skipped, plan.files), (["a.x"], []))
        self.new.restart()
        self.assertEqual(len(self.new.stores()["cheat_picks"]), 1)

        def hidden(document):
            document["files"][0]["path"] = "bios/autorun.sh"
        self.assertEqual(self.new.plan(self.changed(hidden))[1].skipped, ["bios/autorun.sh"])


class SameFileTests(LibraryCase):
    def test_a_file_that_cannot_be_read_is_not_the_same(self):
        self.assertFalse(lr._same_file(self.tmp / "gone", {"size": 1}, lb.KIND_BIOS, None, 0))


@posix_only("a file size limit (RLIMIT_FSIZE)")
class RealWriteErrorTests(LibraryCase):
    """The disk refusing the bytes for real: a file size limit gives EFBIG."""

    def limited(self, size):
        import resource
        soft, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
        resource.setrlimit(resource.RLIMIT_FSIZE, (size, hard))
        self.addCleanup(resource.setrlimit, resource.RLIMIT_FSIZE, (soft, hard))

    def test_neither_half_leaves_anything_behind(self):
        old = self.computer("old")
        old.add("SFC/Big.sfc", b"x" * BIG)
        archive = old.back_up()
        index, plan = old.scan(), lb.plan_backup(old.roms)
        new = self.computer("new")
        backup, restore = new.plan(archive)
        usb = self.tmp / "usb"
        usb.mkdir()
        self.limited(BIG // 2)
        for run in (
            lambda: lb.write_backup(plan, usb, old.config, index),
            lambda: lr.stage_restore(backup, restore, new.config),
        ):
            with self.assertRaises(lb.BackupError) as caught:
                run()
            self.assertEqual(caught.exception.reason, lb.REASON_FILE_TOO_LARGE)
        self.assertEqual(list(usb.iterdir()), [])
        self.assertEqual(new.files(), {})
        self.assertFalse(lr.has_pending(new.config))


if __name__ == "__main__":
    unittest.main()
