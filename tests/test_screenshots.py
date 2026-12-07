"""Screenshots taken in game, matched back to their game (issue 1133)."""

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from openemux.core import screenshots

ROM = "/roms/SFC/Mega Man X.sfc"


def _shot(directory, name, mtime=None):
    path = Path(directory) / name
    path.write_bytes(b"png")
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


class StemTests(unittest.TestCase):
    def test_the_stem_is_the_name_before_the_date(self):
        self.assertEqual(screenshots.stem_of("Mega Man X-261207-125700.png"), "Mega Man X")

    def test_a_stem_with_dashes_keeps_them(self):
        self.assertEqual(screenshots.stem_of("Spider-Man - Web-261207-125700.PNG"), "Spider-Man - Web")

    def test_other_files_have_no_stem(self):
        for name in ("Mega Man X.png", "Mega Man X-2612-1257.png", "notes.txt", "x-261207-125700.jpg"):
            self.assertIsNone(screenshots.stem_of(name), name)


class ListTests(unittest.TestCase):
    def test_a_games_screenshots_newest_first(self):
        with TemporaryDirectory() as tmp:
            _shot(tmp, "Mega Man X-261201-100000.png", 100)
            _shot(tmp, "Mega Man X-261202-100000.png", 300)
            _shot(tmp, "Mega Man X2-261203-100000.png", 200)
            _shot(tmp, "readme.txt")
            shots = screenshots.list_screenshots(tmp, ROM)
        self.assertEqual([s.path.name for s in shots], ["Mega Man X-261202-100000.png", "Mega Man X-261201-100000.png"])
        self.assertEqual(shots[0].stem, "Mega Man X")
        self.assertEqual(shots[0].mtime, 300)

    def test_a_console_folder_grouped_by_game(self):
        with TemporaryDirectory() as tmp:
            _shot(tmp, "Mega Man X-261201-100000.png", 100)
            _shot(tmp, "Mega Man X2-261203-100000.png", 200)
            (Path(tmp) / "sub-261203-100000.png").mkdir()  # a folder, not a file
            grouped = screenshots.list_console(tmp)
        self.assertEqual(sorted(grouped), ["Mega Man X", "Mega Man X2"])

    def test_a_missing_folder_lists_nothing(self):
        self.assertEqual(screenshots.list_console("/no/such/folder"), {})
        self.assertEqual(screenshots.list_screenshots("/no/such/folder", ROM), [])

    def test_a_file_that_vanishes_mid_listing_is_skipped(self):
        with TemporaryDirectory() as tmp:
            _shot(tmp, "Mega Man X-261201-100000.png")
            with mock.patch.object(Path, "stat", side_effect=OSError("gone")):
                self.assertEqual(screenshots.list_console(tmp), {})


class RenameTests(unittest.TestCase):
    def test_every_screenshot_of_the_game_follows_the_rename(self):
        with TemporaryDirectory() as tmp:
            _shot(tmp, "Mega Man X-261201-100000.png")
            _shot(tmp, "Mega Man X2-261201-100000.png")
            moved = screenshots.rename_screenshots(tmp, "Mega Man X", "Rockman X")
            names = sorted(p.name for p in Path(tmp).iterdir())
        self.assertEqual(moved, 1)
        self.assertEqual(names, ["Mega Man X2-261201-100000.png", "Rockman X-261201-100000.png"])

    def test_the_same_name_moves_nothing(self):
        self.assertEqual(screenshots.rename_screenshots("/anywhere", "A", "A"), 0)

    def test_an_existing_target_is_never_overwritten(self):
        with TemporaryDirectory() as tmp:
            _shot(tmp, "Mega Man X-261201-100000.png")
            target = _shot(tmp, "Rockman X-261201-100000.png")
            target.write_bytes(b"mine")
            with self.assertLogs("openemux.core.screenshots", "WARNING"):
                moved = screenshots.rename_screenshots(tmp, "Mega Man X", "Rockman X")
            self.assertEqual(moved, 0)
            self.assertEqual(target.read_bytes(), b"mine")

    def test_a_rename_the_file_system_refuses_is_logged(self):
        with TemporaryDirectory() as tmp:
            _shot(tmp, "Mega Man X-261201-100000.png")
            with mock.patch.object(Path, "rename", side_effect=OSError("read-only")), \
                    self.assertLogs("openemux.core.screenshots", "WARNING"):
                self.assertEqual(screenshots.rename_screenshots(tmp, "Mega Man X", "Rockman X"), 0)


class DeleteTests(unittest.TestCase):
    def test_delete_hands_the_file_to_the_remover(self):
        shot = screenshots.Screenshot("/s/Mega Man X-261201-100000.png", "Mega Man X", 1)
        remove = mock.Mock(return_value=True)
        self.assertTrue(screenshots.delete_screenshot(shot, remove))
        remove.assert_called_once_with(shot.path)
        self.assertFalse(screenshots.delete_screenshot(shot, mock.Mock(return_value=False)))


if __name__ == "__main__":
    unittest.main()
