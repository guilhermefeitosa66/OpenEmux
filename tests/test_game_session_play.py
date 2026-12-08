"""`--play`: one game started from outside, and the app gone when it ends (issue 1164).

Built on the game-session harness: the runtime is a recorder and the worker
runs inline, so nothing starts and nothing waits.
"""

import unittest
from unittest import mock

from tests import test_game_session as base
from tests.gtk_display import needs_display


@needs_display
class PlayAndQuitTests(base._SessionCase):
    def setUp(self):
        super().setUp()
        self.quit = mock.patch.object(self.app, "quit").start()
        self.addCleanup(mock.patch.stopall)
        self.present = mock.patch.object(self.win, "present").start()

    def test_a_library_game_starts_out_of_sight(self):
        rom = self.rom()
        self.assertTrue(self.session.play_and_quit(rom["path"]))
        self.assertEqual(self.runtime.launched[0][:2], (rom["path"], rom["console"]))
        self.present.assert_not_called()

    def test_the_app_quits_when_the_game_ends(self):
        rom = self.rom()
        self.session.play_and_quit(rom["path"])
        self.runtime.poll_result = {"rom": rom, "exit_code": 0, "ran_for": 60.0}
        self.session.poll()
        self.quit.assert_called_once()
        self.assertGreater(self.win.play_history.play_seconds(rom["path"]), 0)

    def test_a_game_that_never_ran_shows_the_library_instead(self):
        rom = self.rom()
        self.session.play_and_quit(rom["path"])
        self.runtime.poll_result = {"rom": rom, "exit_code": 1, "failure_reason": "no core"}
        self.session.poll()
        self.quit.assert_not_called()
        self.present.assert_called_once()

    def test_a_plain_game_end_does_not_quit(self):
        rom = self.rom()
        self.session.launch(rom)
        self.runtime.poll_result = {"rom": rom, "exit_code": 0, "ran_for": 60.0}
        self.session.poll()
        self.quit.assert_not_called()

    def test_a_file_not_in_the_library_is_said_on_the_library(self):
        self.assertFalse(self.session.play_and_quit("/nowhere/Other.sfc"))
        self.present.assert_called_once()
        self.assertEqual(self.toasts, [self.said("play.not_in_library", name="Other.sfc")])
        self.assertEqual(self.runtime.launched, [])

    def test_a_missing_bios_asks_on_the_library_and_stays_open(self):
        self.missing_bios = ["bios.bin"]
        rom = self.rom()
        with self.caught_dialog() as dialogs:
            self.session.play_and_quit(rom["path"])
        self.assertEqual(len(dialogs), 1)
        self.present.assert_called_once()
        self.assertFalse(self.session._quit_when_over)

    def test_a_launch_that_fails_shows_why_on_the_library(self):
        self.runtime.launch_result = (False, "toast.launch_busy")
        self.session.play_and_quit(self.rom()["path"])
        self.present.assert_called_once()
        self.assertIn(self.said("toast.launch_busy"), self.toasts)
        self.quit.assert_not_called()

    def test_a_core_downloaded_only_on_purpose_asks_on_the_library_and_stays_open(self):
        self.core_state = "opt_in"
        with mock.patch("openemux.ui.game_session.get_opt_in_core_candidates", return_value=["fbneo"]), \
                mock.patch("openemux.ui.game_session.opt_in_core_name", return_value="FinalBurn Neo"), \
                self.caught_dialog() as dialogs:
            self.session.play_and_quit(self.rom()["path"])
        self.assertEqual(len(dialogs), 1)
        self.present.assert_called_once()
        self.quit.assert_not_called()

    def test_stop_before_the_game_is_up_quits(self):
        self.core_state = "cancelled"
        self.session.play_and_quit(self.rom()["path"])
        self.quit.assert_called_once()


if __name__ == "__main__":
    unittest.main()
