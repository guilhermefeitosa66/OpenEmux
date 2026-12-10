"""Exporting and restoring saves (issue #293).

Save states live in OpenEmux's own tree; battery saves live next to the ROM,
because RetroArch's savefile_directory is left at its default. Both have to
come along, and an archive is untrusted input on the way back in.
"""

import os
import unittest
import zipfile
import zlib
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from openemux.core import save_backup
from tests.platform_marks import posix_only


class _Library:
    """A throwaway library with one SFC ROM, a state and a battery save."""

    def __init__(self, root):
        self.root = Path(root)
        self.roms = self.root / "roms"
        self.states = self.root / "states"
        (self.roms / "SFC").mkdir(parents=True)
        (self.states / "SFC").mkdir(parents=True)
        (self.roms / "SFC" / "Game.sfc").write_bytes(b"rom")
        (self.roms / "SFC" / "Game.srm").write_bytes(b"battery")
        (self.states / "SFC" / "Game.state").write_bytes(b"state0")


class BatterySaveDetectionTests(unittest.TestCase):
    def test_a_save_beside_the_rom_is_found(self):
        with TemporaryDirectory() as tmp_dir:
            lib = _Library(tmp_dir)
            found = save_backup.collect_battery_saves(lib.roms)
            self.assertEqual([p.name for p in found["SFC"]], ["Game.srm"])

    def test_the_rom_itself_is_not_a_save(self):
        with TemporaryDirectory() as tmp_dir:
            lib = _Library(tmp_dir)
            self.assertFalse(save_backup.is_battery_save(lib.roms / "SFC" / "Game.sfc", "SFC"))

    def test_artwork_is_not_a_save(self):
        with TemporaryDirectory() as tmp_dir:
            lib = _Library(tmp_dir)
            cover = lib.roms / "SFC" / "Game.png"
            cover.write_bytes(b"png")
            self.assertFalse(save_backup.is_battery_save(cover, "SFC"))

    def test_a_multi_dotted_core_file_is_a_save(self):
        with TemporaryDirectory() as tmp_dir:
            lib = _Library(tmp_dir)
            odd = lib.roms / "SFC" / "Game.data.szsnes"
            odd.write_bytes(b"whatever the core invented")
            self.assertTrue(save_backup.is_battery_save(odd, "SFC"))


class ExportTests(unittest.TestCase):
    def test_states_and_battery_saves_both_travel(self):
        with TemporaryDirectory() as tmp_dir:
            lib = _Library(tmp_dir)
            dest = lib.root / "backup.zip"
            summary = save_backup.export_saves(dest, lib.states, lib.roms)
            self.assertEqual((summary["states"], summary["saves"]), (1, 1))
            with zipfile.ZipFile(dest) as archive:
                names = set(archive.namelist())
            self.assertIn("states/SFC/Game.state", names)
            self.assertIn("saves/SFC/Game.srm", names)
            self.assertIn(save_backup.MANIFEST_NAME, names)

    def test_per_core_state_subdirectories_keep_their_shape(self):
        with TemporaryDirectory() as tmp_dir:
            lib = _Library(tmp_dir)
            nested = lib.states / "SFC" / "Snes9x"
            nested.mkdir()
            (nested / "Game.state1").write_bytes(b"slot1")
            dest = lib.root / "backup.zip"
            save_backup.export_saves(dest, lib.states, lib.roms)
            with zipfile.ZipFile(dest) as archive:
                self.assertIn("states/SFC/Snes9x/Game.state1", archive.namelist())

    def test_no_half_written_archive_is_left_behind(self):
        with TemporaryDirectory() as tmp_dir:
            lib = _Library(tmp_dir)
            dest = lib.root / "backup.zip"
            save_backup.export_saves(dest, lib.states, lib.roms)
            leftovers = [p.name for p in dest.parent.iterdir() if p.name.startswith(".")]
            self.assertEqual(leftovers, [])


class ImportTests(unittest.TestCase):
    def _backup(self, lib):
        dest = lib.root / "backup.zip"
        save_backup.export_saves(dest, lib.states, lib.roms)
        return dest

    def test_a_restore_onto_an_empty_machine_brings_everything_back(self):
        with TemporaryDirectory() as tmp_dir:
            lib = _Library(tmp_dir)
            backup = self._backup(lib)
            (lib.states / "SFC" / "Game.state").unlink()
            (lib.roms / "SFC" / "Game.srm").unlink()

            result = save_backup.import_saves(backup, lib.states, lib.roms)

            self.assertEqual(result["restored"], 2)
            self.assertEqual(result["errors"], [])
            self.assertTrue((lib.states / "SFC" / "Game.state").exists())
            self.assertTrue((lib.roms / "SFC" / "Game.srm").exists())

    def test_a_save_about_to_be_replaced_is_offered_to_the_history_first(self):
        # Issue 1168: only battery saves that are there already, never states.
        with TemporaryDirectory() as tmp_dir:
            lib = _Library(tmp_dir)
            backup = self._backup(lib)
            (lib.roms / "SFC" / "Game.srm").write_bytes(b"played since")
            (lib.states / "SFC" / "Game.state").write_bytes(b"played since")
            seen = []

            def hook(path, console):
                seen.append((Path(path).name, console, Path(path).read_bytes()))

            save_backup.import_saves(
                backup, lib.states, lib.roms,
                on_collision=save_backup.ON_COLLISION_OVERWRITE, before_overwrite=hook,
            )
            self.assertEqual(seen, [("Game.srm", "SFC", b"played since")])

    def test_skip_leaves_what_is_already_there(self):
        with TemporaryDirectory() as tmp_dir:
            lib = _Library(tmp_dir)
            backup = self._backup(lib)
            (lib.states / "SFC" / "Game.state").write_bytes(b"played since")

            result = save_backup.import_saves(
                backup, lib.states, lib.roms, on_collision=save_backup.ON_COLLISION_SKIP
            )

            self.assertEqual(result["restored"], 0)
            self.assertEqual(
                (lib.states / "SFC" / "Game.state").read_bytes(), b"played since"
            )

    def test_overwrite_takes_the_archive(self):
        with TemporaryDirectory() as tmp_dir:
            lib = _Library(tmp_dir)
            backup = self._backup(lib)
            (lib.states / "SFC" / "Game.state").write_bytes(b"played since")

            save_backup.import_saves(
                backup, lib.states, lib.roms, on_collision=save_backup.ON_COLLISION_OVERWRITE
            )

            self.assertEqual((lib.states / "SFC" / "Game.state").read_bytes(), b"state0")

    def test_newest_keeps_a_local_file_saved_after_the_backup(self):
        import os
        import time

        with TemporaryDirectory() as tmp_dir:
            lib = _Library(tmp_dir)
            backup = self._backup(lib)
            local = lib.states / "SFC" / "Game.state"
            local.write_bytes(b"played since")
            future = time.time() + 3600
            os.utime(local, (future, future))

            result = save_backup.import_saves(backup, lib.states, lib.roms)

            self.assertEqual(result["restored"], 0)
            self.assertEqual(local.read_bytes(), b"played since")

    def test_something_that_is_not_our_archive_is_refused(self):
        with TemporaryDirectory() as tmp_dir:
            lib = _Library(tmp_dir)
            stranger = lib.root / "stranger.zip"
            with zipfile.ZipFile(stranger, "w") as archive:
                archive.writestr("states/SFC/Game.state", "x")

            result = save_backup.import_saves(stranger, lib.states, lib.roms)

            self.assertEqual(result["restored"], 0)
            self.assertTrue(result["errors"])

    def test_a_member_climbing_out_of_its_directory_is_refused(self):
        with TemporaryDirectory() as tmp_dir:
            lib = _Library(tmp_dir)
            evil = lib.root / "evil.zip"
            with zipfile.ZipFile(evil, "w") as archive:
                archive.writestr("states/SFC/../../../../pwned", "x")
                archive.writestr(save_backup.MANIFEST_NAME, '{"version": 1}')

            result = save_backup.import_saves(evil, lib.states, lib.roms)

            self.assertEqual(result["restored"], 0)
            self.assertFalse((lib.root.parent / "pwned").exists())

    def test_an_unknown_console_is_refused(self):
        with TemporaryDirectory() as tmp_dir:
            lib = _Library(tmp_dir)
            odd = lib.root / "odd.zip"
            with zipfile.ZipFile(odd, "w") as archive:
                archive.writestr("states/NOTACONSOLE/Game.state", "x")
                archive.writestr(save_backup.MANIFEST_NAME, '{"version": 1}')

            result = save_backup.import_saves(odd, lib.states, lib.roms)

            self.assertEqual(result["restored"], 0)
            self.assertEqual(result["skipped"], 1)


if __name__ == "__main__":
    unittest.main()


class WhatCountsAsABatterySaveTests(unittest.TestCase):
    def test_a_directory_is_never_a_save(self):
        with TemporaryDirectory() as tmp_dir:
            lib = _Library(tmp_dir)
            sub = lib.roms / "SFC" / "sub"
            sub.mkdir()
            self.assertFalse(save_backup.is_battery_save(sub, "SFC"))

    def test_a_dotfile_is_somebody_elses_bookkeeping(self):
        with TemporaryDirectory() as tmp_dir:
            lib = _Library(tmp_dir)
            hidden = lib.roms / "SFC" / ".DS_Store"
            hidden.write_bytes(b"x")
            self.assertFalse(save_backup.is_battery_save(hidden, "SFC"))

    def test_a_file_with_no_extension_at_all_is_not_a_save(self):
        with TemporaryDirectory() as tmp_dir:
            lib = _Library(tmp_dir)
            bare = lib.roms / "SFC" / "README"
            bare.write_bytes(b"x")
            self.assertFalse(save_backup.is_battery_save(bare, "SFC"))


class WhichConsolesAreScannedTests(unittest.TestCase):
    def test_no_list_at_all_means_every_console(self):
        with TemporaryDirectory() as tmp_dir:
            lib = _Library(tmp_dir)
            self.assertIn("SFC", save_backup.collect_battery_saves(lib.roms))

    def test_a_named_console_is_resolved_to_its_canonical_id(self):
        with TemporaryDirectory() as tmp_dir:
            lib = _Library(tmp_dir)
            found = save_backup.collect_battery_saves(lib.roms, consoles=["SNES"])
            self.assertIn("SFC", found)

    def test_a_console_the_app_does_not_know_is_dropped(self):
        with TemporaryDirectory() as tmp_dir:
            lib = _Library(tmp_dir)
            self.assertEqual(
                save_backup.collect_battery_saves(lib.roms, consoles=["NOPE"]), {}
            )

    def test_a_console_named_twice_is_scanned_once(self):
        with TemporaryDirectory() as tmp_dir:
            lib = _Library(tmp_dir)
            found = save_backup.collect_battery_saves(
                lib.roms, consoles=["SFC", "SNES"]
            )
            self.assertEqual(list(found), ["SFC"])

    def test_a_console_with_no_directory_is_skipped(self):
        with TemporaryDirectory() as tmp_dir:
            lib = _Library(tmp_dir)
            self.assertNotIn("GB", save_backup.collect_battery_saves(lib.roms))
            self.assertNotIn("GB", save_backup.collect_save_states(lib.states))


class TheProgressReportTests(unittest.TestCase):
    def test_every_file_written_is_reported(self):
        with TemporaryDirectory() as tmp_dir:
            lib = _Library(tmp_dir)
            events = []
            save_backup.export_saves(
                lib.root / "backup.zip", lib.states, lib.roms,
                on_progress=events.append,
            )
        self.assertEqual([event["current"] for event in events], [1, 2])
        self.assertEqual(events[-1]["total"], 2)

    def test_every_file_restored_is_reported(self):
        with TemporaryDirectory() as tmp_dir:
            lib = _Library(tmp_dir)
            archive = lib.root / "backup.zip"
            save_backup.export_saves(archive, lib.states, lib.roms)
            events = []
            save_backup.import_saves(
                archive, lib.root / "fresh-states", lib.root / "fresh-roms",
                on_progress=events.append,
            )
        self.assertTrue(events)
        self.assertIn("name", events[0])

    def test_a_caller_that_wants_no_progress_gets_none(self):
        save_backup._emit(None, 1, 2, "/tmp/a")


class WhereAnArchiveMemberLandsTests(unittest.TestCase):
    """An archive is untrusted input, whoever it came from."""

    def _target(self, name):
        return save_backup._target_for(name, Path("/states"), Path("/roms"))

    def test_a_state_lands_in_the_states_tree(self):
        target = self._target("states/SFC/Game.state")
        self.assertEqual(target, Path("/states/SFC/Game.state").resolve())

    def test_a_battery_save_lands_beside_the_rom(self):
        target = self._target("saves/SFC/Game.srm")
        self.assertEqual(target, Path("/roms/SFC/Game.srm").resolve())

    def test_a_name_too_short_to_place_is_refused(self):
        self.assertIsNone(self._target("states/SFC"))

    def test_a_prefix_the_format_does_not_define_is_refused(self):
        self.assertIsNone(self._target("elsewhere/SFC/Game.srm"))

    @posix_only("symlinks are how a member escapes without a '..' in its name")
    def test_a_member_resolving_outside_its_directory_is_refused(self):
        # A ".." in the name is caught above; a symlink is the other way out,
        # and an archive is untrusted input.
        with TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            base = root / "states" / "SFC"
            base.mkdir(parents=True)
            (root / "elsewhere").mkdir()
            (base / "link").symlink_to(root / "elsewhere")
            target = save_backup._target_for(
                "states/SFC/link/Game.state", root / "states", root / "roms"
            )
        self.assertIsNone(target)


class WhenAnExportCannotFinishTests(unittest.TestCase):
    def test_the_half_written_archive_is_removed_and_the_error_raised(self):
        # A half-written backup that looks like a whole one is worse than no
        # backup at all.
        with TemporaryDirectory() as tmp_dir:
            lib = _Library(tmp_dir)
            dest = lib.root / "backup.zip"
            with mock.patch.object(
                zipfile.ZipFile, "writestr", side_effect=OSError("disk full")
            ):
                with self.assertRaises(OSError):
                    save_backup.export_saves(dest, lib.states, lib.roms)
            self.assertFalse(dest.exists())
            self.assertEqual(list(lib.root.glob(".*.part")), [])


class ChoosingWhichCopyWinsTests(unittest.TestCase):
    class _Info:
        def __init__(self, date_time):
            self.date_time = date_time

    def _info(self, year=2026):
        return self._Info((year, 1, 1, 0, 0, 0))

    def test_overwrite_always_takes_the_archive(self):
        self.assertTrue(
            save_backup._should_replace(
                Path("/nowhere"), self._info(), save_backup.ON_COLLISION_OVERWRITE
            )
        )

    def test_skip_always_keeps_what_is_there(self):
        self.assertFalse(
            save_backup._should_replace(
                Path("/nowhere"), self._info(), save_backup.ON_COLLISION_SKIP
            )
        )

    def test_a_file_that_cannot_be_read_lets_the_archive_win(self):
        # Nothing to compare against; restoring is the safer answer.
        self.assertTrue(
            save_backup._should_replace(
                Path("/nowhere/at/all"), self._info(), save_backup.ON_COLLISION_NEWEST
            )
        )

    def test_a_collision_policy_the_app_does_not_know_falls_back_to_newest(self):
        with TemporaryDirectory() as tmp_dir:
            lib = _Library(tmp_dir)
            archive = lib.root / "backup.zip"
            save_backup.export_saves(archive, lib.states, lib.roms)
            result = save_backup.import_saves(
                archive, lib.states, lib.roms, on_collision="nonsense"
            )
        self.assertEqual(result["errors"], [])


@posix_only("an unwritable directory is what makes the write fail")
class WhenARestoreCannotWriteTests(unittest.TestCase):
    def test_the_file_that_failed_is_named_and_the_rest_go_on(self):
        with TemporaryDirectory() as tmp_dir:
            lib = _Library(tmp_dir)
            archive = lib.root / "backup.zip"
            save_backup.export_saves(archive, lib.states, lib.roms)
            with mock.patch.object(
                save_backup.atomic_write, "stage_stream", side_effect=OSError("read-only")
            ):
                result = save_backup.import_saves(
                    archive, lib.root / "fresh-states", lib.root / "fresh-roms"
                )
        self.assertEqual(result["restored"], 0)
        self.assertTrue(result["errors"])


class WhenABackupMemberIsDamagedTests(unittest.TestCase):
    """Issue 1309: a member that cannot be read never empties the file it would replace."""

    def _damaged_backup(self, lib, payload):
        archive = lib.root / "backup.zip"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_STORED) as handle:
            handle.writestr("saves/SFC/Game.srm", payload)
            handle.writestr("states/SFC/Game.state", b"state from the backup")
            handle.writestr(save_backup.MANIFEST_NAME, "{\"version\": 1}")
        raw = bytearray(archive.read_bytes())
        raw[raw.find(payload) + len(payload) - 5] ^= 0xFF  # caught by the CRC at the end
        archive.write_bytes(bytes(raw))
        return archive

    def test_the_save_is_kept_whole_and_the_rest_is_restored(self):
        with TemporaryDirectory() as tmp_dir:
            lib = _Library(tmp_dir)
            save = lib.roms / "SFC" / "Game.srm"
            save.write_bytes(b"my progress" * 100)
            archive = self._damaged_backup(lib, b"other save" * 300)

            result = save_backup.import_saves(
                archive, lib.states, lib.roms, on_collision=save_backup.ON_COLLISION_OVERWRITE
            )

            self.assertEqual(save.read_bytes(), b"my progress" * 100)
            self.assertEqual([p.name for p in save.parent.iterdir() if p.name.endswith(".tmp")], [])
            self.assertEqual([e["path"] for e in result["errors"]], [str(save)])
            self.assertIn("CRC", result["errors"][0]["error"])
            self.assertEqual(result["restored"], 1)
            self.assertEqual((lib.states / "SFC" / "Game.state").read_bytes(), b"state from the backup")

    def test_a_write_that_fails_halfway_keeps_the_save(self):
        with TemporaryDirectory() as tmp_dir:
            lib = _Library(tmp_dir)
            archive = lib.root / "backup.zip"
            save_backup.export_saves(archive, lib.states, lib.roms)
            save = lib.roms / "SFC" / "Game.srm"
            save.write_bytes(b"played since")

            def disk_full(handle_fd, *_args, **_kwargs):
                raise OSError(28, "No space left on device")

            with mock.patch.object(save_backup.atomic_write, "_fsync", side_effect=disk_full):
                result = save_backup.import_saves(
                    archive, lib.states, lib.roms, on_collision=save_backup.ON_COLLISION_OVERWRITE
                )

            self.assertEqual(save.read_bytes(), b"played since")
            self.assertEqual(result["restored"], 0)
            self.assertEqual(len(result["errors"]), 2)

    def test_a_damaged_member_leaves_no_copy_in_the_history(self):
        # The member is read before the history keeps its copy: a save the
        # import never replaced gets no "Before an import" entry.
        with TemporaryDirectory() as tmp_dir:
            lib = _Library(tmp_dir)
            (lib.roms / "SFC" / "Game.srm").write_bytes(b"my progress")
            archive = self._damaged_backup(lib, b"other save" * 300)
            hook = mock.Mock()

            save_backup.import_saves(
                archive, lib.states, lib.roms,
                on_collision=save_backup.ON_COLLISION_OVERWRITE, before_overwrite=hook,
            )

            hook.assert_not_called()

    def test_a_failing_history_hook_leaves_no_temporary_file(self):
        with TemporaryDirectory() as tmp_dir:
            lib = _Library(tmp_dir)
            archive = lib.root / "backup.zip"
            save_backup.export_saves(archive, lib.states, lib.roms)
            save = lib.roms / "SFC" / "Game.srm"
            save.write_bytes(b"played since")
            hook = mock.Mock(side_effect=OSError("history full"))

            result = save_backup.import_saves(
                archive, lib.states, lib.roms,
                on_collision=save_backup.ON_COLLISION_OVERWRITE, before_overwrite=hook,
            )

            self.assertEqual(save.read_bytes(), b"played since")
            self.assertEqual([p.name for p in save.parent.iterdir() if p.name.endswith(".tmp")], [])
            self.assertEqual([e["path"] for e in result["errors"]], [str(save)])

    def test_a_damaged_compressed_member_fails_alone(self):
        # Backups are exported compressed, and a damaged deflate stream often
        # fails in zlib or ends early rather than on its CRC.
        for error in (zlib.error("Error -3 while decompressing data"), EOFError("truncated")):
            with self.subTest(error=type(error).__name__), TemporaryDirectory() as tmp_dir:
                lib = _Library(tmp_dir)
                archive = lib.root / "backup.zip"
                save_backup.export_saves(archive, lib.states, lib.roms)
                save = lib.roms / "SFC" / "Game.srm"
                save.write_bytes(b"played since")
                real_stage = save_backup.atomic_write.stage_stream

                def stage(path, source, *args, _error=error, _real=real_stage, **kwargs):
                    if Path(path).name == "Game.srm":
                        raise _error
                    return _real(path, source, *args, **kwargs)

                with mock.patch.object(save_backup.atomic_write, "stage_stream", side_effect=stage):
                    result = save_backup.import_saves(
                        archive, lib.states, lib.roms, on_collision=save_backup.ON_COLLISION_OVERWRITE
                    )

                self.assertEqual(save.read_bytes(), b"played since")
                self.assertEqual([e["path"] for e in result["errors"]], [str(save)])
                self.assertEqual(result["restored"], 1)

    def test_a_real_damaged_compressed_backup_keeps_the_save(self):
        with TemporaryDirectory() as tmp_dir:
            lib = _Library(tmp_dir)
            save = lib.roms / "SFC" / "Game.srm"
            save.write_bytes(b"my progress" * 100)
            archive = lib.root / "backup.zip"
            payload = bytes(range(256)) * 200
            with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as handle:
                handle.writestr("saves/SFC/Game.srm", payload)
                handle.writestr(save_backup.MANIFEST_NAME, "{\"version\": 1}")
            raw = bytearray(archive.read_bytes())
            header = 30 + len("saves/SFC/Game.srm")
            raw[header + 4] ^= 0xFF  # early in the deflate stream
            archive.write_bytes(bytes(raw))

            result = save_backup.import_saves(
                archive, lib.states, lib.roms, on_collision=save_backup.ON_COLLISION_OVERWRITE
            )

            self.assertEqual(save.read_bytes(), b"my progress" * 100)
            self.assertEqual([e["path"] for e in result["errors"]], [str(save)])


class RunningInTheBackgroundTests(unittest.TestCase):
    """Both entry points the preferences dialog actually calls."""

    def setUp(self):
        # The threads save_backup starts, and only those: joining every
        # daemon thread in the process waited 5 s on each idle cover-decode
        # worker an earlier test left behind (issue 1092).
        self.started = []
        started = self.started
        real_thread = save_backup.Thread

        class _Recorded(real_thread):
            def start(self):
                started.append(self)
                super().start()

        patch = mock.patch.object(save_backup, "Thread", _Recorded)
        patch.start()
        self.addCleanup(patch.stop)

    def _join_workers(self, timeout=5.0):
        """Wait for the background threads save_backup started."""
        self.assertTrue(self.started)
        for thread in self.started:
            thread.join(timeout=timeout)
            self.assertFalse(thread.is_alive())

    def test_an_export_reports_its_summary_back(self):
        with TemporaryDirectory() as tmp_dir:
            lib = _Library(tmp_dir)
            done = []
            save_backup.export_saves_async(
                lib.root / "backup.zip", lib.states, lib.roms, on_done=done.append
            )
            self._join_workers()
        self.assertEqual(done[0]["states"], 1)

    def test_an_export_that_fails_reports_the_error_rather_than_raising(self):
        done = []
        with mock.patch.object(
            save_backup, "export_saves", side_effect=OSError("disk full")
        ):
            save_backup.export_saves_async(
                "/nowhere/backup.zip", "/states", "/roms", on_done=done.append
            )
            self._join_workers()
        self.assertEqual(done[0]["error"], "disk full")

    def test_the_async_import_passes_the_history_hook_on(self):
        with mock.patch.object(save_backup, "import_saves", return_value={}) as run:
            hook = object()
            save_backup.import_saves_async("/a.zip", "/s", "/r", on_done=None, before_overwrite=hook)
            self._join_workers()
        self.assertIs(run.call_args.kwargs["before_overwrite"], hook)

    def test_an_import_reports_its_result_back(self):
        with TemporaryDirectory() as tmp_dir:
            lib = _Library(tmp_dir)
            archive = lib.root / "backup.zip"
            save_backup.export_saves(archive, lib.states, lib.roms)
            done = []
            save_backup.import_saves_async(
                archive, lib.root / "fresh-states", lib.root / "fresh-roms",
                on_done=done.append,
            )
            self._join_workers()
        self.assertEqual(done[0]["restored"], 2)

    def test_an_archive_that_is_not_a_zip_reports_the_error(self):
        done = []
        with mock.patch.object(
            save_backup, "import_saves", side_effect=zipfile.BadZipFile("not a zip")
        ):
            save_backup.import_saves_async(
                "/nowhere/backup.zip", "/states", "/roms", on_done=done.append
            )
            self._join_workers()
        self.assertTrue(done[0]["errors"])

    def test_a_caller_that_wants_no_callback_gets_none(self):
        with TemporaryDirectory() as tmp_dir:
            lib = _Library(tmp_dir)
            save_backup.export_saves_async(
                lib.root / "backup.zip", lib.states, lib.roms, on_done=None
            )
            self._join_workers()
            save_backup.import_saves_async(
                lib.root / "backup.zip", lib.states, lib.roms, on_done=None
            )
            self._join_workers()



class TheDefaultBackupNameTests(unittest.TestCase):
    def test_it_carries_the_date_so_two_backups_never_collide(self):
        name = save_backup.default_backup_name(now=datetime(2026, 9, 10, 14, 30))
        self.assertIn("2026", name)
        self.assertTrue(name.endswith(".zip"))

    def test_it_defaults_to_right_now(self):
        self.assertTrue(save_backup.default_backup_name().endswith(".zip"))


class ShouldReplaceTests(unittest.TestCase):
    """The timestamp form of the collision rule Share nearby reuses (issue #588)."""

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.target = Path(tmp.name) / "Game.srm"
        self.target.write_bytes(b"local")
        os.utime(self.target, (1000, 1000))

    def test_newest_needs_a_strictly_later_file(self):
        self.assertTrue(save_backup.should_replace(self.target, 1001, save_backup.ON_COLLISION_NEWEST))
        self.assertFalse(save_backup.should_replace(self.target, 1000, save_backup.ON_COLLISION_NEWEST))
        self.assertFalse(save_backup.should_replace(self.target, 999, save_backup.ON_COLLISION_NEWEST))

    def test_a_missing_target_is_replaced(self):
        self.target.unlink()
        self.assertTrue(save_backup.should_replace(self.target, 0, save_backup.ON_COLLISION_NEWEST))

    def test_the_other_policies(self):
        self.assertTrue(save_backup.should_replace(self.target, 0, save_backup.ON_COLLISION_OVERWRITE))
        self.assertFalse(save_backup.should_replace(self.target, 9999, save_backup.ON_COLLISION_SKIP))
        self.assertFalse(save_backup.should_replace(self.target, 9999, save_backup.ON_COLLISION_KEEP_BOTH))

    def test_the_import_policies_are_unchanged(self):
        self.assertNotIn(save_backup.ON_COLLISION_KEEP_BOTH, save_backup.COLLISION_POLICIES)
        self.assertEqual(
            save_backup.SHARE_COLLISION_POLICIES,
            save_backup.COLLISION_POLICIES + (save_backup.ON_COLLISION_KEEP_BOTH,),
        )


class DreamcastTests(unittest.TestCase):
    """Issue 1141: a .gdi's tracks are content, and Flycast's memory cards
    live beside its BIOS, in ``DC/bios/dc/``."""

    def _library(self, root):
        roms = Path(root) / "roms"
        dc = roms / "DC"
        (dc / "bios" / "dc").mkdir(parents=True)
        (dc / "Game.gdi").write_text("2\n1 0 4 2352 track01.bin 0\n2 756 0 2352 track02.raw 0\n")
        (dc / "track01.bin").write_bytes(b"track")
        (dc / "track02.raw").write_bytes(b"audio")
        (dc / "Game.srm").write_bytes(b"battery")
        system = dc / "bios" / "dc"
        (system / "dc_boot.bin").write_bytes(b"bios")
        (system / "vmu_save_A1.bin").write_bytes(b"card")
        (system / "dc_nvmem.bin").write_bytes(b"clock")
        (system / ".hidden").write_bytes(b"not ours")
        (system / "subfolder").mkdir()
        return roms

    def test_track_files_are_not_saves(self):
        with TemporaryDirectory() as tmp_dir:
            roms = self._library(tmp_dir)
            self.assertFalse(save_backup.is_battery_save(roms / "DC" / "track01.bin", "DC"))
            self.assertFalse(save_backup.is_battery_save(roms / "DC" / "track02.raw", "DC"))

    def test_a_track_extension_no_sheet_names_is_a_save(self):
        # A game's memory card beside it, named after the disc's product id
        # (issue 1213), or after the ROM for a disc that has none.
        with TemporaryDirectory() as tmp_dir:
            roms = self._library(tmp_dir)
            cards = [roms / "DC" / "Game.A1.bin", roms / "DC" / "MK-51035.A1.bin"]
            for card in cards:
                card.write_bytes(b"card")
                self.assertTrue(save_backup.is_battery_save(card, "DC"))
            found = save_backup.collect_battery_saves(roms, ["DC"])
            # By name: on MSYS2 a joined path and a listed one differ in their
            # separators and do not compare equal.
            for card in cards:
                self.assertIn(card.name, [path.name for path in found["DC"]])

    def test_a_large_track_no_sheet_names_is_no_save(self):
        # A track a delete left behind before issue 1141: hundreds of MB that
        # must never go into a saves archive; and one that cannot be read.
        with TemporaryDirectory() as tmp_dir:
            roms = self._library(tmp_dir)
            track = roms / "DC" / "track03.bin"
            with track.open("wb") as handle:
                handle.truncate(save_backup._MEMORY_CARD_MAX + 1)
            self.assertFalse(save_backup.is_battery_save(track, "DC"))
            card = roms / "DC" / "Game.A1.bin"
            card.write_bytes(b"card")
            with mock.patch.object(Path, "stat", side_effect=OSError("gone")), \
                    mock.patch.object(Path, "is_file", return_value=True):
                self.assertFalse(save_backup.is_battery_save(card, "DC", listed=set()))

    def test_a_backup_cannot_write_bios_files_or_other_bios_folders(self):
        with TemporaryDirectory() as tmp_dir:
            roms = self._library(tmp_dir)
            states = Path(tmp_dir) / "states"
            for member in (
                "saves/DC/bios/dc/dc_boot.bin",
                "saves/DC/bios/other/x.bin",
                "saves/PS/bios/x/scph5501.bin",
            ):
                with self.subTest(member=member):
                    self.assertIsNone(save_backup._target_for(member, states, roms))
            self.assertEqual(
                save_backup._target_for("saves/DC/bios/dc/vmu_save_A2.bin", states, roms),
                (roms / "DC" / "bios" / "dc" / "vmu_save_A2.bin").resolve(),
            )

    def test_the_memory_cards_and_the_clock_are_saves_and_the_bios_is_not(self):
        with TemporaryDirectory() as tmp_dir:
            roms = self._library(tmp_dir)
            found = save_backup.collect_battery_saves(roms, ["DC"])
            names = [p.relative_to(roms / "DC").as_posix() for p in found["DC"]]
            self.assertEqual(names, ["Game.srm", "bios/dc/dc_nvmem.bin", "bios/dc/vmu_save_A1.bin"])

    def test_no_bios_folder_means_only_the_saves_beside_the_roms(self):
        with TemporaryDirectory() as tmp_dir:
            dc = Path(tmp_dir) / "roms" / "DC"
            dc.mkdir(parents=True)
            (dc / "Game.srm").write_bytes(b"battery")
            found = save_backup.collect_battery_saves(dc.parent, ["DC"])
            self.assertEqual([p.name for p in found["DC"]], ["Game.srm"])

    def test_a_memory_card_comes_back_to_where_it_was(self):
        with TemporaryDirectory() as tmp_dir:
            roms = self._library(tmp_dir)
            states = Path(tmp_dir) / "states"
            dest = Path(tmp_dir) / "backup.zip"
            save_backup.export_saves(dest, states, roms, consoles=["DC"])
            with zipfile.ZipFile(dest) as archive:
                self.assertIn("saves/DC/bios/dc/vmu_save_A1.bin", archive.namelist())
                self.assertNotIn("saves/DC/bios/dc/dc_boot.bin", archive.namelist())
            card = roms / "DC" / "bios" / "dc" / "vmu_save_A1.bin"
            card.unlink()

            save_backup.import_saves(dest, states, roms)

            self.assertEqual(card.read_bytes(), b"card")


class RomPatchIsNotASaveTests(unittest.TestCase):
    def test_a_patch_beside_the_roms_is_a_game(self):
        # Issue 1169: a .bps is content; its own save is a save.
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "Hack.bps").write_bytes(b"p")
            (folder / "Hack.bps.srm").write_bytes(b"s")
            self.assertFalse(save_backup.is_battery_save(folder / "Hack.bps", "SFC"))
            self.assertTrue(save_backup.is_battery_save(folder / "Hack.bps.srm", "SFC"))


class WhoseSaveANameIsTests(unittest.TestCase):
    """``save_name_matcher``: a save is the game's with the longest stem it starts with (issue 1308)."""

    def _siblings(self, tmp, *names):
        folder = Path(tmp)
        for name in names:
            (folder / name).write_bytes(b"x")
        return sorted(folder.iterdir())

    def test_the_game_s_own_saves_match(self):
        with TemporaryDirectory() as tmp:
            siblings = self._siblings(tmp, "Game.sfc", "Game.srm")
            matches = save_backup.save_name_matcher("Game", siblings, "SFC")
            self.assertTrue(matches("Game.srm"))
            self.assertTrue(matches("Game.data.szsnes"))
            self.assertFalse(matches("Game 2.srm"))
            self.assertFalse(matches("Other.srm"))

    def test_a_longer_named_rom_or_patch_keeps_its_saves(self):
        with TemporaryDirectory() as tmp:
            siblings = self._siblings(tmp, "Game.sfc", "Game. 3.sfc", "Game. Two.ips")
            matches = save_backup.save_name_matcher("Game", siblings, "SFC")
            self.assertTrue(matches("Game.srm"))
            self.assertFalse(matches("Game. 3.srm"))
            self.assertFalse(matches("Game. Two.ips.srm"))

    def test_only_games_claim_saves(self):
        # Art, a save or a sheet named longer is no game of its own.
        with TemporaryDirectory() as tmp:
            siblings = self._siblings(tmp, "Game.sfc", "Game. 3.png", "Game. 3.srm")
            matches = save_backup.save_name_matcher("Game", siblings, "SFC")
            self.assertTrue(matches("Game. 3.srm"))

    def test_a_longer_named_archived_game_keeps_its_saves(self):
        # A zipped ROM is a game where the cores load the zip as it is.
        with TemporaryDirectory() as tmp:
            siblings = self._siblings(tmp, "Game.nes", "Game. 3.zip")
            self.assertFalse(save_backup.save_name_matcher("Game", siblings, "FC")("Game. 3.srm"))
            # A disc console's cores never get the zip: it is no game there.
            self.assertTrue(save_backup.save_name_matcher("Game", siblings, "PS")("Game. 3.srm"))
