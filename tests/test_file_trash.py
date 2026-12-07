"""Sending a capture to the trash (issue 1133)."""

import unittest
from unittest import mock

from gi.repository import GLib

from openemux.core import file_trash


class MoveToTrashTests(unittest.TestCase):
    def test_a_trashed_file_says_so(self):
        gfile = mock.Mock()
        gfile.trash.return_value = True
        with mock.patch.object(file_trash.Gio.File, "new_for_path", return_value=gfile) as new:
            self.assertTrue(file_trash.move_to_trash("/x/shot.png"))
        new.assert_called_once_with("/x/shot.png")

    def test_a_volume_with_no_trash_is_false_and_logged(self):
        gfile = mock.Mock()
        gfile.trash.side_effect = GLib.Error("no trash")
        with mock.patch.object(file_trash.Gio.File, "new_for_path", return_value=gfile), \
                self.assertLogs("openemux.core.file_trash", "WARNING"):
            self.assertFalse(file_trash.move_to_trash("/x/shot.png"))


if __name__ == "__main__":
    unittest.main()
