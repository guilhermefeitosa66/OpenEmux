"""A two-player session at launch: launcher, bar, runtime and pause (issue 1075)."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from openemux.core import netplay, overlay_bar
from openemux.core import pause_session as ps
from openemux.core.netplay import CLIENT, HOST, INTRUDER, JOINED, PEER_LEFT, NetplayLaunch
from openemux.core.platform import CORE_SUFFIX
from openemux.core.runtime_manager import RuntimeManager
from tests.test_retroarch_launcher import _close_log, _ResolutionCase
from tests.test_runtime_manager import _Clock, _DummyConfig, _FakeProcess, _RecordingSleep

HOST_SIDE = NetplayLaunch(HOST, "K7MQ2P", "pc", f"snes9x_libretro{CORE_SUFFIX}")
CLIENT_SIDE = NetplayLaunch(CLIENT, "K7MQ2P", "pc", f"snes9x_libretro{CORE_SUFFIX}", address="10.0.0.2")

BAR = """\
overlays = "2"
overlay0_desc9 = "pause_toggle|overlay_next,0.26,0.95,rect,0.02,0.03"
overlay0_desc9_overlay = "pause.png"
overlay0_desc9_next_target = "paused"
overlay0_desc11 = "toggle_slowmotion,0.36,0.95,rect,0.02,0.03"
overlay0_desc11_overlay = "slow.png"
overlay0_desc15 = "load_state,0.59,0.95,rect,0.02,0.03"
overlay0_desc15_overlay = "load.png"
overlay0_desc16 = "save_state,0.62,0.95,rect,0.02,0.03"
overlay0_desc16_overlay = "save.png"
"""


class TheSessionsBarTests(unittest.TestCase):
    def setUp(self):
        self._dir = TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.source = Path(self._dir.name) / "openemux-bar.cfg"
        self.source.write_text(BAR, encoding="utf-8")

    def test_the_host_loses_pause_and_speed_but_keeps_load(self):
        target = overlay_bar.write_netplay_overlay(self.source, client=False)
        self.assertEqual(target.name, overlay_bar.NETPLAY_CFG_NAME)
        text = target.read_text(encoding="utf-8")
        self.assertIn('overlay0_desc9 = "nul,0.26', text)
        self.assertNotIn("pause.png", text)
        self.assertNotIn("paused", text)
        self.assertIn('overlay0_desc11 = "nul,', text)
        self.assertNotIn("slow.png", text)
        self.assertIn("load.png", text)
        self.assertIn("save.png", text)

    def test_the_client_loses_load_too(self):
        text = overlay_bar.write_netplay_overlay(self.source, client=True).read_text(encoding="utf-8")
        self.assertIn('overlay0_desc15 = "nul,', text)
        self.assertNotIn("load.png", text)
        self.assertIn("save.png", text)

    def test_the_shipped_bar_has_the_buttons_to_hide(self):
        copy = Path(self._dir.name) / "shipped.cfg"
        copy.write_text(overlay_bar.OVERLAY_CFG.read_text(encoding="utf-8"), encoding="utf-8")
        text = overlay_bar.write_netplay_overlay(copy, client=True).read_text(encoding="utf-8")
        for action in ("pause_toggle", "toggle_fast_forward", "toggle_slowmotion", "load_state,"):
            self.assertNotIn(f'"{action}', text, action)

    def test_an_unreadable_bar_is_none(self):
        self.assertIsNone(overlay_bar.write_netplay_overlay(self.source.with_name("missing.cfg"), client=False))


class LaunchingASessionTests(_ResolutionCase):
    ROM = "/roms/SFC/Super Game.sfc"

    def setUp(self):
        super().setUp()
        (self.base / "retroarch").write_text("#!/bin/sh\n", encoding="utf-8")
        self.core = self.base / f"snes9x_libretro{CORE_SUFFIX}"
        self.core.write_bytes(b"core")

    def _launch(self, side):
        with patch.object(self.launcher, "_resolve_core_name", return_value=str(self.core)):
            with patch("openemux.core.retroarch_launcher.subprocess.Popen") as popen:
                popen.return_value = Mock(pid=1)
                proc, error = self.launcher._launch_process(self.ROM, "SFC", netplay=side)
        _close_log(popen.return_value)
        return popen.call_args[0][0], error

    def test_the_host_runs_the_sessions_core_settings_and_flags(self):
        cmd, error = self._launch(HOST_SIDE)
        self.assertIsNone(error)
        self.assertEqual(cmd[cmd.index("-L") + 1], str(self.core))
        self.assertEqual(cmd[-6:], ["--host", "--port", "55435", "--nick", "pc", self.ROM])
        overrides = self.launcher.last_runtime_overrides
        self.assertEqual(overrides["netplay_public_announce"], '"false"')
        self.assertEqual(overrides["netplay_max_connections"], '"1"')
        self.assertNotIn("cheat_database_path", overrides)

    def test_the_settings_reach_the_written_file(self):
        cmd, _error = self._launch(CLIENT_SIDE)
        override = Path(cmd[cmd.index("--appendconfig") + 1])
        text = override.read_text(encoding="utf-8")
        self.assertIn('netplay_public_announce = "false"', text)
        self.assertIn('netplay_max_connections = "1"', text)
        self.assertIn('input_load_state = "nul"', text)
        self.assertIn("--connect", cmd)

    def test_the_sessions_core_not_installed(self):
        with patch.object(self.launcher, "_resolve_core_name", return_value=None):
            proc, error = self.launcher._launch_process(self.ROM, "SFC", netplay=HOST_SIDE)
        self.assertIsNone(proc)
        self.assertIn("snes9x", error)

    def test_launch_process_passes_it_on(self):
        with patch.object(self.launcher, "_launch_process", return_value=("p", None)) as inner:
            self.launcher.launch_process(self.ROM, "SFC", netplay=CLIENT_SIDE)
        self.assertIs(inner.call_args.kwargs["netplay"], CLIENT_SIDE)

    def test_the_bar_beside_the_staged_copy(self):
        staged = self.base / "staged"
        staged.mkdir()
        (staged / overlay_bar.OVERLAY_CFG.name).write_text(BAR, encoding="utf-8")
        (staged / overlay_bar.TRANSLUCENT_CFG.name).write_text(BAR, encoding="utf-8")
        target = self.launcher._netplay_overlay(staged, None, CLIENT_SIDE)
        self.assertEqual(target, staged / overlay_bar.NETPLAY_CFG_NAME)
        with patch.object(self.launcher, "_translucent_bar", return_value=True):
            self.assertIsNotNone(self.launcher._netplay_overlay(staged, None, HOST_SIDE))
        bezel = staged / "bezel.cfg"
        bezel.write_text(BAR, encoding="utf-8")
        self.assertEqual(self.launcher._netplay_overlay(staged, bezel, HOST_SIDE), target)

    def test_the_packages_own_folder_is_never_written(self):
        self.assertIsNone(self.launcher._netplay_overlay(overlay_bar.OVERLAY_DIR, None, HOST_SIDE))


class TheRuntimeDuringASessionTests(unittest.TestCase):
    def setUp(self):
        self._dir = TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.log = Path(self._dir.name) / "launch.log"
        self.log.write_text("", encoding="utf-8")
        self.manager = RuntimeManager(
            self._dir.name, _DummyConfig(self._dir.name), sleep=_RecordingSleep(), clock=_Clock()
        )
        self.calls = []

        def _launch(rom_path, console, **kwargs):
            self.calls.append(kwargs)
            proc = _FakeProcess()
            proc._openemux_log_path = str(self.log)
            return proc, None

        self.manager.retroarch_launcher.launch_process = _launch

    def test_an_ordinary_launch_passes_no_session(self):
        self.manager.launch("/roms/SFC/a.sfc", "SFC")
        self.assertNotIn("netplay", self.calls[0])
        self.assertIsNone(self.manager.active_netplay)
        self.assertEqual(self.manager.poll_netplay(), [])

    def test_a_session_is_watched_until_the_game_ends(self):
        self.manager.launch("/roms/SFC/a.sfc", "SFC", netplay_launch=HOST_SIDE)
        self.assertIs(self.calls[0]["netplay"], HOST_SIDE)
        self.assertIs(self.manager.active_netplay, HOST_SIDE)
        self.log.write_text("[Netplay] Ana has joined as player 2\n[Netplay] Ana has disconnected\n")
        self.assertEqual(self.manager.poll_netplay(), [JOINED, PEER_LEFT])
        self.manager.active_process.exit_code = 0
        self.manager._clock.advance(60)
        self.assertIsNotNone(self.manager.poll_active())
        self.assertIsNone(self.manager.active_netplay)
        self.assertEqual(self.manager.poll_netplay(), [])

    def test_the_host_watches_for_the_player_the_check_let_in(self):
        from dataclasses import replace

        self.manager.launch("/roms/SFC/a.sfc", "SFC", netplay_launch=replace(HOST_SIDE, peer_nick="Ana"))
        self.log.write_text("[Netplay] Bob has joined as player 2\n")
        self.assertEqual(self.manager.poll_netplay(), [INTRUDER])

    def test_the_unpacked_retry_keeps_the_session(self):
        self.manager.retroarch_launcher.launches_an_appimage = lambda: True
        self.log.write_text("dlopen(): error loading libfuse.so.2\n", encoding="utf-8")
        self.manager.launch("/roms/SFC/a.sfc", "SFC", netplay_launch=CLIENT_SIDE)
        self.manager._clock.advance(0.4)
        self.manager.active_process.exit_code = 1
        self.manager.poll_active()
        self.assertEqual(len(self.calls), 2)
        self.assertIs(self.calls[1]["netplay"], CLIENT_SIDE)


class PausingASessionTests(unittest.TestCase):
    def _session(self, role):
        self.sent = []
        return ps.PauseSession(lambda command: self.sent.append(command) or True, netplay_role=role)

    def test_no_pause_or_speed_on_either_side(self):
        for role in (netplay.HOST, netplay.CLIENT):
            session = self._session(role)
            self.assertFalse(session.pause_allowed)
            self.assertFalse(session.speed_allowed)
            self.assertTrue(session.pause())
            self.assertEqual(self.sent, [])

    def test_only_the_client_cannot_load(self):
        host = self._session(netplay.HOST)
        self.assertTrue(host.load_allowed)
        client = self._session(netplay.CLIENT)
        self.assertFalse(client.load_allowed)
        self.assertFalse(client.load())
        self.assertEqual(self.sent, [])

    def test_retroarchs_own_menu_is_off_in_a_session(self):
        session = self._session(netplay.CLIENT)
        self.assertFalse(session.menu_allowed)
        self.assertFalse(session.retroarch_menu())
        self.assertEqual(self.sent, [])
        plain = self._session(None)
        self.assertTrue(plain.menu_allowed)
        self.assertTrue(plain.retroarch_menu())

    def test_outside_a_session_nothing_changes(self):
        session = self._session(None)
        self.assertTrue(session.pause_allowed)
        self.assertTrue(session.load_allowed)


if __name__ == "__main__":
    unittest.main()
