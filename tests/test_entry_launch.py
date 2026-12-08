"""A launch into a save state: launcher flags, override keys and the runtime (issue 1215)."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from openemux.core import retroachievements
from openemux.core.platform import CORE_SUFFIX
from openemux.core.runtime_manager import RuntimeManager
from openemux.core.save_states import AUTO_SLOT
from openemux.core.starting_points import ENTRY_LOADED, SANDBOX_STATES, EntryLaunch, entry_state_path
from tests.test_retroarch_launcher import _close_log, _ResolutionCase
from tests.test_runtime_manager import _DummyConfig, _FakeProcess, _RecordingSleep


class EntryLaunchTests(_ResolutionCase):
    ROM = "/roms/SFC/Super Game.sfc"

    def setUp(self):
        super().setUp()
        (self.base / "retroarch").write_text("#!/bin/sh\n", encoding="utf-8")
        self.core = self.base / f"snes9x_libretro{CORE_SUFFIX}"
        self.core.write_bytes(b"core")
        self.other_core = self.base / f"bsnes_libretro{CORE_SUFFIX}"
        self.other_core.write_bytes(b"core")
        self.states = self.config.get_console_states_dir("SFC")

    def _launch(self, entry, resolve=None):
        resolve = resolve or (lambda name: str(self.base / name) if (self.base / name).exists() else None)
        with patch.object(self.launcher, "_find_core_path", return_value=str(self.core)), \
                patch.object(self.launcher, "_resolve_core_name", side_effect=resolve), \
                patch("openemux.core.retroarch_launcher.subprocess.Popen") as popen:
            popen.return_value = Mock(pid=1)
            proc, error = self.launcher.launch_process(self.ROM, "SFC", state_slot=entry.slot, entry=entry)
        if proc is not None:
            _close_log(popen.return_value)
            return popen.call_args[0][0], error
        return None, error

    def test_a_slot_launch_passes_entryslot_last_before_the_rom(self):
        stale = entry_state_path(self.states, self.ROM, 2)
        self.states.mkdir(parents=True, exist_ok=True)
        stale.write_bytes(b"stale")
        cmd, error = self._launch(EntryLaunch(slot=2))
        self.assertIsNone(error)
        self.assertEqual(cmd[-3:], ["--entryslot", "2", self.ROM])
        self.assertEqual(cmd[cmd.index("-L") + 1], str(self.core))
        # The slot's own state loads, never a leftover entry file.
        self.assertFalse(stale.exists())
        self.assertNotIn("savefile_directory", self.launcher.last_runtime_overrides)

    def test_a_starting_point_is_staged_and_its_saves_sandboxed(self):
        state = self.base / "point.state"
        state.write_bytes(b"the state")
        sandbox = self.base / "sandbox"
        cmd, error = self._launch(EntryLaunch(slot=0, state=state, sandbox=sandbox))
        self.assertIsNone(error)
        self.assertEqual(cmd[-3:], ["--entryslot", "0", self.ROM])
        # Staged in the sandbox's states folder, where the session's states go:
        # a quick save must never land on the user's own slot.
        sandbox_states = sandbox / SANDBOX_STATES
        self.assertEqual(entry_state_path(sandbox_states, self.ROM, 0).read_bytes(), b"the state")
        self.assertFalse(entry_state_path(self.states, self.ROM, 0).exists())
        overrides = self.launcher.last_runtime_overrides
        self.assertEqual(overrides["savestate_directory"], f'"{sandbox_states}"')
        self.assertEqual(overrides["savefile_directory"], f'"{sandbox}"')
        self.assertEqual(overrides["savestate_auto_save"], '"false"')
        self.assertEqual(overrides["savestate_auto_load"], '"false"')
        override = Path(cmd[cmd.index("--appendconfig") + 1])
        self.assertIn(f'savefile_directory = "{sandbox}"', override.read_text(encoding="utf-8"))

    def test_the_automatic_state_loads_without_an_entry_slot(self):
        cmd, error = self._launch(EntryLaunch(slot=AUTO_SLOT))
        self.assertIsNone(error)
        self.assertNotIn("--entryslot", cmd)
        self.assertEqual(self.launcher.last_runtime_overrides["savestate_auto_load"], '"true"')

    def test_hardcore_is_turned_off_for_this_launch_only(self):
        cmd, _error = self._launch(EntryLaunch(slot=1, hardcore_off=True))
        self.assertEqual(self.launcher.last_runtime_overrides[retroachievements.CHEEVOS_HARDCORE_KEY], '"false"')
        self._launch(EntryLaunch(slot=1))
        self.assertNotIn(retroachievements.CHEEVOS_HARDCORE_KEY, self.launcher.last_runtime_overrides)

    def test_the_core_that_made_it_can_play_it(self):
        cmd, error = self._launch(EntryLaunch(slot=0, core_filename=self.other_core.name))
        self.assertIsNone(error)
        self.assertEqual(cmd[cmd.index("-L") + 1], str(self.other_core))

    def test_that_core_gone_is_said(self):
        cmd, error = self._launch(EntryLaunch(slot=0, core_filename="gone_libretro.so"), resolve=lambda _n: None)
        self.assertIsNone(cmd)
        self.assertIn("gone_libretro.so", error)

    def test_a_state_that_cannot_be_staged_comes_back_as_a_message(self):
        cmd, error = self._launch(EntryLaunch(slot=0, state=self.base / "missing.state", sandbox=self.base / "s"))
        self.assertIsNone(cmd)
        self.assertIn("Could not start the game", error)


class RuntimeEntryTests(unittest.TestCase):
    def setUp(self):
        self._dir = TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.base = Path(self._dir.name)
        self.manager = RuntimeManager(self.base, _DummyConfig(self.base), sleep=_RecordingSleep())
        self.calls = []
        self.log = self.base / "launch.log"
        self.log.write_text("", encoding="utf-8")

        def _launch(rom_path, console, **kwargs):
            self.calls.append(kwargs)
            proc = _FakeProcess()
            proc._openemux_log_path = str(self.log)
            return proc, None

        self.manager.retroarch_launcher.launch_process = _launch

    def test_the_entry_reaches_the_launcher_and_is_remembered(self):
        entry = EntryLaunch(slot=3)
        started, _error = self.manager.launch("/roms/SFC/g.sfc", "SFC", state_slot=3, entry=entry)
        self.assertTrue(started)
        self.assertIs(self.calls[0]["entry"], entry)
        self.assertIs(self.manager.active_entry, entry)
        self.assertIs(self.manager._launch_request["entry"], entry)

    def test_an_ordinary_launch_passes_none(self):
        self.manager.launch("/roms/SFC/g.sfc", "SFC")
        self.assertNotIn("entry", self.calls[0])
        self.assertIsNone(self.manager.active_entry)

    def test_retroarchs_verdict_is_read_from_the_running_games_log(self):
        self.assertIsNone(self.manager.entry_state_result())
        self.manager.launch("/roms/SFC/g.sfc", "SFC", entry=EntryLaunch(slot=0))
        self.assertIsNone(self.manager.entry_state_result())
        self.log.write_text('Loading entry state from "x" succeeded.\n', encoding="utf-8")
        self.assertEqual(self.manager.entry_state_result(), ENTRY_LOADED)

    def test_the_unpacked_retry_repeats_the_entry(self):
        entry = EntryLaunch(slot=0)
        self.manager.launch("/roms/SFC/g.sfc", "SFC", entry=entry)
        self.manager.retroarch_launcher.launches_an_appimage = lambda: True
        self.log.write_text("dlopen(): error loading libfuse.so.2\n", encoding="utf-8")
        self.manager.active_process.exit_code = 1
        self.manager.poll_active()
        self.assertEqual(len(self.calls), 2)
        self.assertIs(self.calls[1]["entry"], entry)

    def test_a_starting_points_snapshot_is_looked_for_in_its_sandbox(self):
        sandbox = self.base / "sandbox"
        self.manager.launch("/roms/SFC/g.sfc", "SFC", entry=EntryLaunch(slot=0, sandbox=sandbox))
        self.manager.send_command = lambda _command: True
        marker = self.manager.snapshot_active(slot=101)
        self.assertEqual(marker["states_dir"], sandbox / SANDBOX_STATES)

    def test_a_slot_launchs_snapshot_stays_in_the_real_folder(self):
        self.manager.launch("/roms/SFC/g.sfc", "SFC", entry=EntryLaunch(slot=2))
        self.manager.send_command = lambda _command: True
        marker = self.manager.snapshot_active(slot=101)
        self.assertEqual(marker["states_dir"], self.manager.config_manager.get_console_states_dir("SFC"))

    def test_the_end_of_the_game_forgets_it(self):
        self.manager.launch("/roms/SFC/g.sfc", "SFC", entry=EntryLaunch(slot=0))
        self.manager._clear_active()
        self.assertIsNone(self.manager.active_entry)


if __name__ == "__main__":
    unittest.main()
