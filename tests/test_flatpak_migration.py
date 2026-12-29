"""The Flatpak's one-time copy from Flathub's RetroArch (issue 1558).

Copied, never moved: the old folder is read only, a file already at the
destination is kept, a full disk leaves no half file and a later run finishes.
"""

import errno
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from openemux.core import flatpak_migration as fm


class _Case(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.source = fm.legacy_dir(base / "home")
        self.dest = base / "sandbox" / "config" / "retroarch"

    def put(self, relative, data=b"x"):
        path = self.source / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path


class CopyingTests(_Case):
    def test_the_old_folder_is_under_the_real_home(self):
        self.assertEqual(
            fm.legacy_dir("/home/u"), Path("/home/u/.var/app/org.libretro.RetroArch/config/retroarch")
        )

    def test_the_four_folders_come_over_and_the_old_ones_stay(self):
        self.put("system/scph5501.bin", b"bios")
        self.put("system/dolphin-emu/Sys/codehandler.bin", b"gecko")
        self.put("saves/Game.srm", b"save")
        self.put("states/Game.state1", b"state")
        self.put("config/Snes9x/Snes9x.opt", b"opt")
        result = fm.migrate(self.source, self.dest)
        self.assertEqual(result.status, fm.COPIED)
        self.assertEqual(result.copied, {"system": 2, "saves": 1, "states": 1, "config": 1})
        self.assertEqual(result.total, 5)
        self.assertEqual((self.dest / "system/dolphin-emu/Sys/codehandler.bin").read_bytes(), b"gecko")
        self.assertEqual((self.dest / "config/Snes9x/Snes9x.opt").read_bytes(), b"opt")
        # Never moved.
        self.assertTrue((self.source / "system/scph5501.bin").exists())
        self.assertEqual(
            result.to_state(),
            {"status": fm.COPIED, "copied": result.copied, "kept": 0, "skipped": 0, "error": ""},
        )

    def test_what_is_not_the_users_is_left_behind(self):
        self.put("retroarch.cfg", b"video_driver = \"vulkan\"")
        self.put("cores/snes9x_libretro.so", b"elf")
        self.put("shaders/crt.glslp", b"shader")
        self.put("system/bios.bin")
        result = fm.migrate(self.source, self.dest)
        self.assertEqual(result.copied, {"system": 1})
        for name in ("retroarch.cfg", "cores", "shaders"):
            with self.subTest(name=name):
                self.assertFalse((self.dest / name).exists())

    def test_overrides_lose_the_folders_of_the_old_sandbox(self):
        # A core override pointing at the old, now read-only, folder would
        # send the bundled RetroArch back there (review of issue 1558).
        old = b'system_directory = "/home/u/.var/app/org.libretro.RetroArch/config/retroarch/system"\n'
        self.put("config/dolphin-emu/dolphin-emu.cfg",
                 b'video_driver = "gl"\n' + old + b'  savefile_directory="x"\n' + b"input_x = 1")
        self.put("config/dolphin-emu/dolphin-emu.opt", old)
        fm.migrate(self.source, self.dest)
        self.assertEqual(
            (self.dest / "config/dolphin-emu/dolphin-emu.cfg").read_bytes(),
            b'video_driver = "gl"\ninput_x = 1',
        )
        # Only the .cfg overrides: core options are copied as they are.
        self.assertEqual((self.dest / "config/dolphin-emu/dolphin-emu.opt").read_bytes(), old)

    def test_a_long_name_fits_its_temporary_file(self):
        long_name = "s" * 250 + ".srm"
        self.put(f"saves/{long_name}", b"save")
        result = fm.migrate(self.source, self.dest)
        self.assertEqual(result.status, fm.COPIED)
        self.assertEqual((self.dest / "saves" / long_name).read_bytes(), b"save")
        self.assertEqual([p.name for p in (self.dest / "saves").iterdir()], [long_name])

    def test_a_file_already_there_is_kept(self):
        self.put("system/bios.bin", b"old")
        (self.dest / "system").mkdir(parents=True)
        (self.dest / "system/bios.bin").write_bytes(b"mine")
        result = fm.migrate(self.source, self.dest)
        self.assertEqual(result.status, fm.COPIED)
        self.assertEqual(result.copied, {})
        self.assertEqual(result.kept, 1)
        self.assertEqual((self.dest / "system/bios.bin").read_bytes(), b"mine")

    def test_a_second_run_copies_nothing_again(self):
        self.put("system/bios.bin")
        fm.migrate(self.source, self.dest)
        again = fm.migrate(self.source, self.dest)
        self.assertEqual((again.status, again.total, again.kept), (fm.COPIED, 0, 1))

    def test_links_are_skipped_not_followed(self):
        outside = Path(self.tmp.name) / "secret"
        outside.mkdir()
        (outside / "key").write_bytes(b"secret")
        self.put("system/bios.bin")
        os.symlink(outside / "key", self.source / "system" / "key-link")
        os.symlink(outside, self.source / "system" / "dir-link")
        os.symlink(outside, self.source / "saves")
        with self.assertLogs("openemux.core.flatpak_migration", level="INFO"):
            result = fm.migrate(self.source, self.dest)
        self.assertEqual(result.copied, {"system": 1})
        self.assertEqual(sorted(p.name for p in (self.dest / "system").iterdir()), ["bios.bin"])
        self.assertFalse((self.dest / "saves").exists())


class NothingToCopyTests(_Case):
    def test_no_old_folder(self):
        self.assertEqual(fm.migrate(self.source, self.dest).status, fm.NOTHING)
        self.assertFalse(self.dest.exists())

    def test_an_old_folder_with_none_of_the_four(self):
        self.put("retroarch.cfg")
        (self.source / "system").mkdir()
        self.assertEqual(fm.migrate(self.source, self.dest).status, fm.NOTHING)


class UnreadableTests(_Case):
    def test_an_old_folder_that_cannot_be_listed(self):
        self.put("system/bios.bin")
        with mock.patch("openemux.core.flatpak_migration.os.listdir", side_effect=PermissionError("denied")), \
                self.assertLogs("openemux.core.flatpak_migration", level="WARNING"):
            result = fm.migrate(self.source, self.dest)
        self.assertEqual(result.status, fm.UNREADABLE)
        self.assertIn("denied", result.error)
        self.assertIn(fm.UNREADABLE, fm.FINAL_STATUSES)

    def test_a_folder_that_cannot_be_listed_is_skipped_and_the_rest_comes(self):
        # Review of issue 1558: one odd folder must not cost the others.
        self.put("system/bios.bin")
        self.put("saves/Game.srm")
        self.put("states/odd/Game.state")
        self.put("states/Game.state1")
        self.put("config/Snes9x/Snes9x.opt")
        real = os.scandir

        def _scandir(path):
            if Path(path).name in ("saves", "odd"):
                raise PermissionError("denied")
            return real(path)

        with mock.patch("openemux.core.flatpak_migration.os.scandir", side_effect=_scandir), \
                self.assertLogs("openemux.core.flatpak_migration", level="WARNING"):
            result = fm.migrate(self.source, self.dest)
        self.assertEqual(result.status, fm.COPIED)
        self.assertEqual(result.copied, {"system": 1, "states": 1, "config": 1})
        self.assertEqual(result.skipped, 2)

    def test_one_file_the_sandbox_may_not_read_is_skipped(self):
        self.put("system/a.bin")
        self.put("system/b.bin")
        real = fm._copy_one

        def _copy(source, target, strip_directories=False):
            if source.name == "a.bin":
                raise PermissionError(errno.EACCES, "denied")
            return real(source, target, strip_directories)

        with mock.patch("openemux.core.flatpak_migration._copy_one", side_effect=_copy), \
                mock.patch("openemux.core.flatpak_migration.os.access", return_value=False), \
                self.assertLogs("openemux.core.flatpak_migration", level="WARNING"):
            result = fm.migrate(self.source, self.dest)
        self.assertEqual(result.status, fm.COPIED)
        self.assertEqual(result.copied, {"system": 1})


class GivingUpTests(unittest.TestCase):
    def test_only_a_state_left_owed_too_many_times_is_given_up(self):
        self.assertFalse(fm.gave_up(None))
        self.assertFalse(fm.gave_up({"status": fm.FAILED}))
        self.assertFalse(fm.gave_up({"status": fm.FAILED, "attempts": fm.MAX_ATTEMPTS - 1}))
        self.assertTrue(fm.gave_up({"status": fm.NO_SPACE, "attempts": fm.MAX_ATTEMPTS}))
        self.assertFalse(fm.gave_up({"status": fm.COPIED, "attempts": fm.MAX_ATTEMPTS}))


class WriteErrorTests(_Case):
    def test_a_full_disk_stops_and_leaves_no_half_file(self):
        self.put("system/a.bin", b"a")
        self.put("system/b.bin", b"b" * 1024)
        real_copy2 = fm.shutil.copy2

        def _copy2(source, target):
            if Path(source).name == "b.bin":
                Path(target).write_bytes(b"half")
                raise OSError(errno.ENOSPC, "No space left on device")
            return real_copy2(source, target)

        with mock.patch("openemux.core.flatpak_migration.shutil.copy2", side_effect=_copy2), \
                self.assertLogs("openemux.core.flatpak_migration", level="WARNING"):
            result = fm.migrate(self.source, self.dest)
        self.assertEqual(result.status, fm.NO_SPACE)
        self.assertNotIn(fm.NO_SPACE, fm.FINAL_STATUSES)
        self.assertEqual(result.copied, {"system": 1})
        self.assertEqual(sorted(p.name for p in (self.dest / "system").iterdir()), ["a.bin"])
        # The next start finishes, and keeps what the first one copied.
        again = fm.migrate(self.source, self.dest)
        self.assertEqual((again.status, again.copied, again.kept), (fm.COPIED, {"system": 1}, 1))
        self.assertEqual((self.dest / "system/b.bin").read_bytes(), b"b" * 1024)

    def test_a_partial_file_that_cannot_be_removed_is_not_an_error(self):
        self.put("system/a.bin")
        with mock.patch("openemux.core.flatpak_migration.shutil.copy2",
                        side_effect=OSError(errno.ENOSPC, "full")), \
                mock.patch.object(Path, "unlink", side_effect=OSError("busy")), \
                self.assertLogs("openemux.core.flatpak_migration", level="WARNING"):
            result = fm.migrate(self.source, self.dest)
        self.assertEqual(result.status, fm.NO_SPACE)

    def test_any_other_write_error_is_reported_and_retried_later(self):
        self.put("system/a.bin")
        with mock.patch("openemux.core.flatpak_migration.shutil.copy2",
                        side_effect=OSError(errno.EROFS, "read-only file system")), \
                self.assertLogs("openemux.core.flatpak_migration", level="WARNING"):
            result = fm.migrate(self.source, self.dest)
        self.assertEqual(result.status, fm.FAILED)
        self.assertIn("read-only", result.error)
        self.assertNotIn(fm.FAILED, fm.FINAL_STATUSES)

    def test_one_file_that_cannot_be_written_does_not_stop_the_others(self):
        self.put("system/a.bin")
        self.put("system/b.bin")
        self.put("saves/Game.srm")
        real = fm._copy_one

        def _copy(source, target, strip_directories=False):
            if source.name == "a.bin":
                raise OSError(errno.ENAMETOOLONG, "File name too long")
            return real(source, target, strip_directories)

        with mock.patch("openemux.core.flatpak_migration._copy_one", side_effect=_copy), \
                self.assertLogs("openemux.core.flatpak_migration", level="WARNING"):
            result = fm.migrate(self.source, self.dest)
        self.assertEqual(result.status, fm.FAILED)
        self.assertEqual((result.copied, result.skipped), ({"system": 1, "saves": 1}, 1))
        self.assertIn("too long", result.error)

    def test_a_destination_we_may_not_write_is_a_failure_not_a_skip(self):
        # EACCES on a file we *can* read means the destination refused it.
        self.put("system/a.bin")
        with mock.patch("openemux.core.flatpak_migration.shutil.copy2",
                        side_effect=PermissionError(errno.EACCES, "denied")), \
                self.assertLogs("openemux.core.flatpak_migration", level="WARNING"):
            result = fm.migrate(self.source, self.dest)
        self.assertEqual(result.status, fm.FAILED)


if __name__ == "__main__":
    unittest.main()
