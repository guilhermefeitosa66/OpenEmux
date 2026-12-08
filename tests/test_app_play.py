"""`openemux --play <rom>`: the command a Steam shortcut runs (issue 1164).

A real `OpenEmuxApplication` over a throwaway home, never registered on the
session bus except where a test asks, and then only with a mock.
"""

import os
import unittest
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.isolated_home import IsolatedHome

if HAVE_DISPLAY:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, GLib

    Adw.init()

    from openemux import app as app_module
    from openemux.app import OpenEmuxApplication


def _options(**values):
    return GLib.VariantDict.new(GLib.Variant("a{sv}", values))


@needs_display
class ThePlayOptionTests(unittest.TestCase):
    def setUp(self):
        self.home = IsolatedHome()
        self.config = self.home.start()
        self.addCleanup(self.home.stop)
        patcher = mock.patch.object(app_module, "ConfigManager", lambda *a, **kw: self.config)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.app = OpenEmuxApplication()
        self.addCleanup(self.app.quit)

    def play(self, path="/roms/SFC/Game.sfc"):
        return _options(play=GLib.Variant("ay", path.encode() + b"\0"))

    def test_the_rom_is_remembered_when_this_is_the_only_openemux(self):
        with mock.patch.object(self.app, "register"), \
                mock.patch.object(self.app, "get_is_remote", return_value=False):
            self.assertEqual(self.app.do_handle_local_options(self.play()), -1)
        # Absolute already, so kept as it is (on Windows it gains the drive).
        self.assertEqual(self.app.play_path, os.path.abspath("/roms/SFC/Game.sfc"))

    def test_a_relative_path_is_made_absolute(self):
        with mock.patch.object(self.app, "register"), \
                mock.patch.object(self.app, "get_is_remote", return_value=False):
            self.app.do_handle_local_options(self.play("Game.sfc"))
        self.assertTrue(os.path.isabs(self.app.play_path))
        self.assertEqual(os.path.basename(self.app.play_path), "Game.sfc")

    def test_with_openemux_already_open_the_open_one_says_so_and_this_one_stops(self):
        with mock.patch.object(self.app, "register"), \
                mock.patch.object(self.app, "get_is_remote", return_value=True), \
                mock.patch.object(self.app, "activate_action") as activate, \
                mock.patch("sys.stderr") as stderr:
            self.assertEqual(self.app.do_handle_local_options(self.play()), 1)
        activate.assert_called_once_with("play-blocked", None)
        self.assertTrue(stderr.write.called)

    def test_a_registration_that_fails_carries_on_as_a_plain_start(self):
        error = GLib.Error("no bus")
        with mock.patch.object(self.app, "register", side_effect=error), \
                self.assertLogs("openemux.app", "WARNING"):
            self.assertEqual(self.app.do_handle_local_options(self.play()), -1)

    def test_the_blocked_message_lands_on_the_open_window(self):
        self.app._on_play_blocked(None, None)  # no window yet: nothing to do
        window = mock.Mock()
        window.t.return_value = "already open"
        self.app.main_window = window
        self.app._on_play_blocked(None, None)
        window.present.assert_called_once()
        window._toast.assert_called_once_with("already open", timeout=8)

    def test_the_window_plays_instead_of_showing_itself(self):
        window = mock.Mock()
        self.app.play_path = "/roms/SFC/Game.sfc"
        with mock.patch.object(app_module, "OpenEmuxWindow", return_value=window):
            self.app._present_main_window()
        window.game.play_and_quit.assert_called_once_with("/roms/SFC/Game.sfc")
        window.present.assert_not_called()
        self.assertIsNone(self.app.play_path)
        self.assertTrue(self.app._play_hidden)
        handler = window.connect.call_args[0][1]
        with mock.patch.object(self.app, "_settle_renderer_probe") as settle:
            handler(window)
        window.disconnect_by_func.assert_called_once_with(self.app._settle_probe_on_map)
        settle.assert_called_once_with(window)
        self.assertFalse(self.app._play_hidden)

    def _shutdown(self):
        self.app.main_window = mock.Mock(runtime_manager=None, agents=None)
        with mock.patch.object(Adw.Application, "do_shutdown"), \
                mock.patch.object(app_module, "clear_renderer_probe") as clear:
            self.app.do_shutdown()
        return clear

    def test_a_play_that_never_showed_a_window_drops_the_renderer_probe(self):
        self.app._play_hidden = True
        self._shutdown().assert_called_once_with(None)

    def test_a_normal_session_keeps_the_renderer_probe(self):
        # Its window is unrealized by now too: only the flag tells them apart.
        self._shutdown().assert_not_called()


if __name__ == "__main__":
    unittest.main()
