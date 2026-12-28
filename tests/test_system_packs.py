"""The system files of PPSSPP (issue 1359) and Dolphin (issue 1513), placed where the core reads them."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from openemux.core import system_packs
from openemux.core.system_packs import DOLPHIN, PPSSPP

STAMP = "a" * 64


class _Config:
    def __init__(self, runtime_dir, enabled=True):
        self.runtime_dir = Path(runtime_dir)
        self.enabled = enabled

    def get_runtime_dir(self):
        return self.runtime_dir

    def get_retroarch_updater_settings(self):
        return {"enabled": self.enabled}


DOLPHIN_FILES = {
    "Sys/codehandler.bin": b"new handler",
    "Sys/GC/font_western.bin": b"new font",
    "Sys/wiitdb-en.txt": b"new titles",
}


def _download(runtime_dir, stamp=STAMP, files=None, pack=PPSSPP):
    """A downloaded pack, as the updater leaves it."""
    root = system_packs.pack_dir(runtime_dir, pack)
    files = files or {
        "compat.ini": b"new compat",
        "ppge_atlas.zim": b"new atlas",
        "flash0/font/ltn0.pgf": b"new font",
    }
    for name, payload in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(payload)
    if stamp:
        system_packs.write_stamp(root, stamp)
    return root


def _tree(root):
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(Path(root).rglob("*"))
        if path.is_file()
    }


class WhichPackALaunchNeedsTests(unittest.TestCase):
    def test_the_ppsspp_core_on_psp(self):
        self.assertIs(system_packs.pack_for("PSP", "ppsspp_libretro.so"), PPSSPP)
        self.assertIs(system_packs.pack_for("psp", "/cores/ppsspp_libretro.dll"), PPSSPP)

    def test_the_dolphin_core_on_gamecube_and_wii(self):
        self.assertIs(system_packs.pack_for("GC", "dolphin_libretro.so"), DOLPHIN)
        self.assertIs(system_packs.pack_for("WII", "dolphin_libretro.so"), DOLPHIN)
        self.assertEqual(DOLPHIN.top, "dolphin-emu")
        self.assertEqual(PPSSPP.top, "PPSSPP")

    def test_the_packs_of_updated_cores(self):
        self.assertEqual(
            system_packs.packs_of_cores(["dolphin_libretro.so", "mgba_libretro.so", "ppsspp_libretro.so"]),
            [PPSSPP, DOLPHIN],
        )
        self.assertEqual(system_packs.packs_of_cores(["mgba_libretro.so"]), [])

    def test_any_other_core_or_console_needs_none(self):
        self.assertIsNone(system_packs.pack_for("PSP", "other_libretro.so"))
        self.assertIsNone(system_packs.pack_for("GBA", "ppsspp_libretro.so"))
        self.assertIsNone(system_packs.pack_for(None, "ppsspp_libretro.so"))
        self.assertIsNone(system_packs.pack_for("PSP", None))



class ALaunchThatFailedWaitsTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(system_packs._launch_failures.clear)

    def test_a_failure_holds_launches_back_for_ten_minutes(self):
        self.assertTrue(system_packs.launch_fetch_due(PPSSPP, now=100.0))
        system_packs.note_launch_fetch(PPSSPP, failed=True, now=100.0)
        self.assertFalse(system_packs.launch_fetch_due(PPSSPP, now=100.0 + 599))
        self.assertTrue(system_packs.launch_fetch_due(PPSSPP, now=100.0 + 600))

    def test_a_success_clears_it(self):
        system_packs.note_launch_fetch(PPSSPP, failed=True)
        self.assertFalse(system_packs.launch_fetch_due(PPSSPP))
        system_packs.note_launch_fetch(PPSSPP, failed=False)
        self.assertTrue(system_packs.launch_fetch_due(PPSSPP))


class WhatIsOwedTests(unittest.TestCase):
    def test_owed_until_whole_and_marked(self):
        with TemporaryDirectory() as tmp_dir:
            config = _Config(tmp_dir)
            self.assertEqual(system_packs.owed_packs(config), [PPSSPP, DOLPHIN])
            _download(tmp_dir, stamp=None)
            self.assertEqual(system_packs.owed_packs(config), [PPSSPP, DOLPHIN])
            system_packs.write_stamp(system_packs.pack_dir(tmp_dir, PPSSPP), STAMP)
            self.assertEqual(system_packs.owed_packs(config), [DOLPHIN])
            _download(tmp_dir, pack=DOLPHIN, files=DOLPHIN_FILES)
            self.assertEqual(system_packs.owed_packs(config), [])

    def test_owed_inside_flatpak_too_but_not_with_the_updater_off(self):
        # The RetroArch Flatpak brings no system files (issue 1513).
        with TemporaryDirectory() as tmp_dir, patch(
            "openemux.core.paths.is_running_in_flatpak", return_value=True
        ):
            self.assertEqual(system_packs.owed_packs(_Config(tmp_dir)), [PPSSPP, DOLPHIN])
            self.assertEqual(system_packs.owed_packs(_Config(tmp_dir, enabled=False)), [])


class TheStampTests(unittest.TestCase):
    def test_a_missing_empty_or_unreadable_marker_is_no_stamp(self):
        with TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            self.assertIsNone(system_packs.read_stamp(root))
            (root / system_packs.MARKER).write_text("\n", encoding="utf-8")
            self.assertIsNone(system_packs.read_stamp(root))
            (root / system_packs.MARKER).write_bytes(b"\xff\xfe")
            self.assertIsNone(system_packs.read_stamp(root))
            system_packs.write_stamp(root, STAMP)
            self.assertEqual(system_packs.read_stamp(root), STAMP)

    def test_the_stamp_is_the_files_sha256(self):
        with TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / "PPSSPP.zip"
            path.write_bytes(b"abc")
            self.assertEqual(
                system_packs.file_sha256(path),
                "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
            )


class PlacingThePackTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.runtime = Path(self._tmp.name) / "runtime"
        self.system = Path(self._tmp.name) / "system"
        self.target = self.system / "PPSSPP"

    def _place(self):
        return system_packs.place(PPSSPP, self.runtime, self.system)

    def test_nothing_downloaded_places_nothing(self):
        self.assertEqual(self._place(), system_packs.ABSENT)
        _download(self.runtime, stamp=None)
        self.assertEqual(self._place(), system_packs.ABSENT)
        self.assertFalse(self.system.exists())

    def test_no_folder_there_gets_ours_whole_and_marked(self):
        _download(self.runtime)
        self.assertEqual(self._place(), system_packs.INSTALLED)
        self.assertEqual(
            _tree(self.target),
            {
                ".openemux-pack": f"{STAMP}\n".encode(),
                "compat.ini": b"new compat",
                "flash0/font/ltn0.pgf": b"new font",
                "ppge_atlas.zim": b"new atlas",
            },
        )
        self.assertEqual(sorted(p.name for p in self.system.iterdir()), ["PPSSPP"])

    def test_a_copy_cut_half_way_leaves_no_folder(self):
        _download(self.runtime)
        with patch.object(system_packs.shutil, "copyfile", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self._place()
        self.assertEqual(list(self.system.iterdir()), [])

    def test_our_same_copy_is_left_as_it_is(self):
        _download(self.runtime)
        self._place()
        with patch.object(system_packs.shutil, "copyfile", side_effect=AssertionError("no copy")):
            self.assertEqual(self._place(), system_packs.CURRENT)

    def test_our_older_copy_is_replaced_whole(self):
        _download(self.runtime)
        self._place()
        (self.target / "compat.ini").write_bytes(b"old compat")
        (self.target / "dropped.ini").write_bytes(b"no longer in the pack")
        system_packs.write_stamp(self.target, "b" * 64)
        self.assertEqual(self._place(), system_packs.UPDATED)
        tree = _tree(self.target)
        self.assertEqual(tree["compat.ini"], b"new compat")
        self.assertNotIn("dropped.ini", tree)
        self.assertEqual(system_packs.read_stamp(self.target), STAMP)
        self.assertEqual(sorted(p.name for p in self.system.iterdir()), ["PPSSPP"])

    def test_an_update_cut_half_way_keeps_the_old_copy(self):
        _download(self.runtime)
        self._place()
        system_packs.write_stamp(self.target, "b" * 64)
        with patch.object(system_packs.shutil, "copyfile", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self._place()
        self.assertEqual(system_packs.read_stamp(self.target), "b" * 64)
        self.assertEqual(sorted(p.name for p in self.system.iterdir()), ["PPSSPP"])

    def test_the_users_own_folder_is_left_alone(self):
        _download(self.runtime)
        self.target.mkdir(parents=True)
        (self.target / "compat.ini").write_bytes(b"theirs")
        self.assertEqual(self._place(), system_packs.USER)
        self.assertEqual(_tree(self.target), {"compat.ini": b"theirs"})

    def test_a_file_where_the_folder_goes_is_left_alone(self):
        _download(self.runtime)
        self.system.mkdir(parents=True)
        self.target.write_bytes(b"not a folder")
        self.assertEqual(self._place(), system_packs.USER)
        self.assertEqual(self.target.read_bytes(), b"not a folder")

    def test_a_partial_folder_only_gets_what_it_lacks(self):
        _download(self.runtime)
        (self.target / "flash0" / "font").mkdir(parents=True)
        (self.target / "flash0" / "font" / "ltn0.pgf").write_bytes(b"their font")
        (self.target / "ppge_atlas.zim").write_bytes(b"their atlas")
        self.assertEqual(self._place(), system_packs.FILLED)
        self.assertEqual(
            _tree(self.target),
            {
                "compat.ini": b"new compat",
                "flash0/font/ltn0.pgf": b"their font",
                "ppge_atlas.zim": b"their atlas",
            },
        )
        # Still not ours: compat.ini is there now, so the next launch leaves it.
        self.assertEqual(self._place(), system_packs.USER)

    def test_a_marker_in_a_subfolder_is_an_ordinary_file(self):
        _download(
            self.runtime,
            files={
                "compat.ini": b"c",
                "ppge_atlas.zim": b"a",
                "lang/.openemux-pack": b"not the marker",
            },
        )
        self._place()
        self.assertEqual((self.target / "lang" / ".openemux-pack").read_bytes(), b"not the marker")


class PlacingDolphinsPackTests(unittest.TestCase):
    """Dolphin's ``dolphin-emu/`` also holds the IPL copies and the user's files."""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.runtime = Path(self._tmp.name) / "runtime"
        self.system = Path(self._tmp.name) / "system"
        self.target = self.system / "dolphin-emu"
        _download(self.runtime, pack=DOLPHIN, files=DOLPHIN_FILES)

    def _place(self):
        return system_packs.place(DOLPHIN, self.runtime, self.system)

    def test_it_goes_into_dolphin_emu(self):
        self.assertEqual(self._place(), system_packs.INSTALLED)
        self.assertEqual(sorted(p.name for p in self.system.iterdir()), ["dolphin-emu"])
        self.assertEqual((self.target / "Sys" / "codehandler.bin").read_bytes(), b"new handler")

    def test_a_newer_pack_keeps_the_files_that_are_not_its(self):
        self._place()
        ipl = self.target / "Sys" / "GC" / "USA" / "IPL.bin"
        ipl.parent.mkdir(parents=True)
        ipl.write_bytes(b"the user's IPL")
        (self.target / "Sys" / "codehandler.bin").write_bytes(b"old handler")
        system_packs.write_stamp(self.target, "b" * 64)
        self.assertEqual(self._place(), system_packs.UPDATED)
        self.assertEqual(ipl.read_bytes(), b"the user's IPL")
        self.assertEqual((self.target / "Sys" / "codehandler.bin").read_bytes(), b"new handler")
        self.assertEqual(system_packs.read_stamp(self.target), STAMP)

    def test_a_folder_the_ipl_started_is_filled_and_taken_over(self):
        ipl = self.target / "Sys" / "GC" / "USA" / "IPL.bin"
        ipl.parent.mkdir(parents=True)
        ipl.write_bytes(b"copied by gc_ipl")
        (ipl.parent.parent / ".openemux-ipl").write_bytes(b"USA/IPL.bin\n")
        self.assertEqual(self._place(), system_packs.FILLED)
        self.assertEqual(ipl.read_bytes(), b"copied by gc_ipl")
        self.assertEqual((self.target / "Sys" / "wiitdb-en.txt").read_bytes(), b"new titles")
        self.assertEqual(system_packs.read_stamp(self.target), STAMP)
        self.assertEqual(self._place(), system_packs.CURRENT)

    def test_a_folder_started_by_hand_is_filled_but_stays_the_users(self):
        # Their edited settings must survive the next, newer pack.
        ini = self.target / "Sys" / "GameSettings" / "SMNE01.ini"
        ini.parent.mkdir(parents=True)
        ini.write_bytes(b"their settings")
        self.assertEqual(self._place(), system_packs.FILLED)
        self.assertIsNone(system_packs.read_stamp(self.target))
        self.assertEqual(ini.read_bytes(), b"their settings")
        self.assertEqual(self._place(), system_packs.USER)

    def test_a_whole_folder_of_the_users_is_left_alone(self):
        (self.target / "Sys").mkdir(parents=True)
        (self.target / "Sys" / "codehandler.bin").write_bytes(b"theirs")
        self.assertEqual(self._place(), system_packs.USER)
        self.assertEqual(_tree(self.target), {"Sys/codehandler.bin": b"theirs"})


if __name__ == "__main__":
    unittest.main()
