"""RuntimeManager's live control of a running game (issues #69, #125)."""

import inspect
import os
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from openemux.core import retroarch_command
from openemux.core.dreamcast_vmu import VmuCardStore
from openemux.core.hw_driver import HwDriverMemory
from openemux.core.retroarch_command import StdinCommandClient
from openemux.core.runtime_manager import (
    AUTO_SAVE_QUIT_GRACE_SECONDS,
    HOT_APPLY_STATE_SLOT,
    QUIT_GRACE_SECONDS,
    STARTUP_FAILURE_SECONDS,
    RuntimeManager,
)
from tests.platform_marks import posix_only


class _DummyConfig:
    """The smallest config surface RuntimeManager touches."""

    def __init__(self, base_dir, port=55355):
        self.base_dir = Path(base_dir)
        self.port = port

    def get_network_cmd_port(self):
        return self.port

    def get_runtime_mode_for_console(self, _console):
        return "retroarch_wrapper"

    def get_runtime_dir(self):
        return self.base_dir / "runtime"

    def get_console_states_dir(self, console):
        return self.base_dir / "states" / str(console)

    def get_console_screenshots_dir(self, console):
        return self.base_dir / "screenshots" / str(console)


class _FakeProcess:
    """A process that is alive until told otherwise.

    ``ignores`` names the steps it survives ("terminate"), which is how a
    game that has to be escalated on is written down.
    """

    def __init__(self, ignores=()):
        self.terminated = False
        self.killed = False
        self.exit_code = None
        self._ignores = set(ignores)

    def poll(self):
        return self.exit_code

    def terminate(self):
        self.terminated = True
        if "terminate" not in self._ignores:
            self.exit_code = 0

    def kill(self):
        self.killed = True
        self.exit_code = -9


class _FakeClient:
    """Records every datagram; can be told to start failing."""

    def __init__(self, fail_after=None, port=55355):
        self.port = port
        self.sent = []
        self.fail_after = fail_after

    def send(self, command):
        if self.fail_after is not None and len(self.sent) >= self.fail_after:
            return False
        self.sent.append(command)
        return True

    def close(self):
        pass


class _QuittingClient(_FakeClient):
    """A client whose QUIT the game actually honours."""

    def __init__(self, process, **kwargs):
        super().__init__(**kwargs)
        self.process = process

    def send(self, command):
        sent = super().send(command)
        if sent and command == "QUIT":
            self.process.exit_code = 0
        return sent


class _RecordingSleep:
    def __init__(self):
        self.calls = []

    def __call__(self, seconds):
        self.calls.append(seconds)


def _manager(tmp_dir, sleep=None, **config_kwargs):
    config = _DummyConfig(tmp_dir, **config_kwargs)
    return RuntimeManager(tmp_dir, config, sleep=sleep or _RecordingSleep()), config


class CommandDispatchTests(unittest.TestCase):
    def test_commands_are_refused_with_no_game_running(self):
        with TemporaryDirectory() as tmp_dir:
            manager, _config = _manager(tmp_dir)
            client = _FakeClient()
            manager._command_client_cache = client
            self.assertFalse(manager.send_command("RESET"))
            self.assertEqual(client.sent, [])

    def test_commands_reach_a_running_game(self):
        with TemporaryDirectory() as tmp_dir:
            manager, _config = _manager(tmp_dir)
            client = _FakeClient()
            manager._command_client_cache = client
            manager.active_process = _FakeProcess()
            self.assertTrue(manager.send_command("LOAD_STATE"))
            self.assertEqual(client.sent, ["LOAD_STATE"])

    def test_relaunch_stops_the_game_and_hands_back_the_rom(self):
        # Issue #129: bindings reach RetroArch only through the
        # --appendconfig file written at spawn, so only a fresh process
        # picks up a remap. RESET (#130) keeps the process and cannot.
        with TemporaryDirectory() as tmp_dir:
            manager, _config = _manager(tmp_dir)
            process = _FakeProcess()
            client = _QuittingClient(process)
            manager._command_client_cache = client
            manager.active_process = process
            manager.active_rom = {"path": "/roms/x.sfc", "console": "SFC"}

            rom, error = manager.relaunch_active()
            self.assertIsNone(error)
            # The clean shutdown first: it flushes battery saves, and a game
            # that honours it never reaches the signals.
            self.assertEqual(client.sent, ["QUIT"])
            self.assertIsNotNone(process.poll())
            self.assertFalse(process.terminated)
            # Captured before the teardown: _clear_active wipes active_rom.
            self.assertEqual(rom, {"path": "/roms/x.sfc", "console": "SFC"})

    def test_relaunch_is_a_no_op_with_no_game_running(self):
        with TemporaryDirectory() as tmp_dir:
            manager, _config = _manager(tmp_dir)
            rom, error = manager.relaunch_active()
            self.assertIsNone(rom)
            self.assertTrue(error)

    def _relaunch_recording_the_port(self, tmp_dir):
        manager, _config = _manager(tmp_dir)
        launched = {}

        def _fake_launch(rom_path, console, state_slot=None, network_cmd_port=None,
                         force_extract=False, resume=True,
                         check_bios=True):
            launched["args"] = (rom_path, console)
            launched["port"] = network_cmd_port
            launched["resume"] = resume
            launched["check_bios"] = check_bios
            return _FakeProcess(), None

        manager.retroarch_launcher.launch_process = _fake_launch
        success, error = manager.relaunch_rom({"path": "/roms/x.sfc", "console": "SFC"})
        self.assertTrue(success, error)
        self.assertEqual(launched["args"], ("/roms/x.sfc", "SFC"))
        return manager, launched

    def test_launch_anyway_skips_the_bios_check_at_the_launcher(self):
        # Issue 904: the window already named the missing files; the user
        # chose to let RetroArch try.
        with TemporaryDirectory() as tmp_dir:
            manager, launched = self._relaunch_recording_the_port(tmp_dir)
            self.assertTrue(launched["check_bios"])
            manager._clear_active()
            manager.launch("/roms/x.sfc", "SFC", check_bios=False)
            self.assertFalse(launched["check_bios"])

    def test_start_fresh_reaches_the_launcher(self):
        # "Start fresh" (issue 910) is a launch that skips the automatic
        # state once; a plain launch resumes it.
        with TemporaryDirectory() as tmp_dir:
            manager, launched = self._relaunch_recording_the_port(tmp_dir)
            self.assertTrue(launched["resume"])
            manager._clear_active()
            manager.launch("/roms/x.sfc", "SFC", resume=False)
            self.assertFalse(launched["resume"])

    def test_relaunch_rom_launches_the_same_rom_again(self):
        with TemporaryDirectory() as tmp_dir, mock.patch.object(
            retroarch_command, "IS_WINDOWS", True
        ):
            _, launched = self._relaunch_recording_the_port(tmp_dir)
            # The launch owns the port; RetroArch and the client must agree.
            self.assertTrue(launched["port"] > 0)

    def test_a_stdin_launch_asks_for_no_port_at_all(self):
        # The game is spoken to through its stdin, so a port would be one more
        # thing for RetroArch and the client to disagree on, for nothing.
        with TemporaryDirectory() as tmp_dir, mock.patch.object(
            retroarch_command, "IS_WINDOWS", False
        ):
            manager, launched = self._relaunch_recording_the_port(tmp_dir)
            self.assertIsNone(launched["port"])
            self.assertIsNone(manager._network_cmd_port)

    def test_relaunch_rom_refuses_without_a_rom(self):
        with TemporaryDirectory() as tmp_dir:
            manager, _config = _manager(tmp_dir)
            success, error = manager.relaunch_rom(None)
            self.assertFalse(success)
            self.assertTrue(error)

    def test_load_state_slot_targets_the_given_slot(self):
        with TemporaryDirectory() as tmp_dir:
            manager, _config = _manager(tmp_dir)
            client = _FakeClient()
            manager._command_client_cache = client
            manager.active_process = _FakeProcess()
            self.assertTrue(manager.load_state_slot(HOT_APPLY_STATE_SLOT))
            self.assertEqual(client.sent, ["LOAD_STATE_SLOT 100"])

    def test_the_client_is_reused_across_commands(self):
        with TemporaryDirectory() as tmp_dir:
            manager, _config = _manager(tmp_dir)
            self.assertIs(manager._command_client(), manager._command_client())

    def test_a_port_change_replaces_the_client(self):
        with TemporaryDirectory() as tmp_dir:
            manager, config = _manager(tmp_dir)
            first = manager._command_client()
            config.port = 55400
            second = manager._command_client()
            self.assertIsNot(first, second)


class _PipedProcess(_FakeProcess):
    """A live game launched with a real stdin pipe, as every Linux launch is."""

    def __init__(self, case):
        super().__init__()
        read_fd, write_fd = os.pipe()
        self.reader = os.fdopen(read_fd, "rb", buffering=0)
        self.stdin = os.fdopen(write_fd, "wb")
        case.addCleanup(self.reader.close)
        case.addCleanup(self.stdin.close)

    def received(self):
        os.set_blocking(self.reader.fileno(), False)
        try:
            return self.reader.read(65536) or b""
        except BlockingIOError:
            return b""


@posix_only("the stdin channel is a POSIX pipe; the Windows build has no stdin interface")
class StdinChannelTests(unittest.TestCase):
    """A game with a stdin pipe is spoken to through it, never over UDP."""

    def test_commands_go_down_the_games_own_pipe(self):
        with TemporaryDirectory() as tmp_dir:
            manager, _config = _manager(tmp_dir)
            game = _PipedProcess(self)
            manager.active_process = game
            with mock.patch.object(manager, "_resolve_network_cmd_port") as resolve:
                self.assertTrue(manager.send_command("PAUSE_TOGGLE"))
                self.assertTrue(manager.load_state_slot(3))
            resolve.assert_not_called()
            self.assertIsInstance(manager._command_client_cache, StdinCommandClient)
            self.assertEqual(game.received(), b"PAUSE_TOGGLE\nLOAD_STATE_SLOT 3\n")

    def test_the_same_game_keeps_its_client(self):
        with TemporaryDirectory() as tmp_dir:
            manager, _config = _manager(tmp_dir)
            manager.active_process = _PipedProcess(self)
            self.assertIs(manager._command_client(), manager._command_client())

    def test_a_new_game_gets_a_new_client_and_the_old_pipe_is_closed(self):
        # launch() only refuses while a game is alive, so a game that ended
        # without a poll clearing it is replaced under a cached client. That
        # client must not keep writing into a dead game's pipe.
        with TemporaryDirectory() as tmp_dir:
            manager, _config = _manager(tmp_dir)
            first_game = _PipedProcess(self)
            manager.active_process = first_game
            first = manager._command_client()

            second_game = _PipedProcess(self)
            manager.active_process = second_game
            second = manager._command_client()

            self.assertIsNot(first, second)
            self.assertIs(second.stream, second_game.stdin)
            self.assertTrue(first_game.stdin.closed)

    def test_a_game_that_ends_gets_eof_on_its_stdin(self):
        with TemporaryDirectory() as tmp_dir:
            manager, _config = _manager(tmp_dir)
            game = _PipedProcess(self)
            manager.active_process = game
            manager.send_command("QUIT")
            manager._clear_active()
            self.assertTrue(game.stdin.closed)
            self.assertIsNone(manager._command_client_cache)
            self.assertEqual(game.reader.read(), b"QUIT\n")


class StopActiveTests(unittest.TestCase):
    """A stop has to end the game, whatever the emulator does about it.

    The reported failure: closing the game window sent QUIT (which RetroArch
    ignored, having answered the first quit with "press again") and then a
    SIGTERM that never crossed the Flatpak sandbox boundary. The window went
    away, the game played on, and only a process manager could end it. Every
    step below therefore has to escalate to the next one.
    """

    def _running(self, tmp_dir, process, client=None):
        manager, _config = _manager(tmp_dir)
        manager.active_process = process
        manager.active_rom = {"path": "/roms/x.sfc", "console": "SFC"}
        manager._command_client_cache = client or _FakeClient()
        return manager

    def test_a_game_that_honours_quit_is_never_signalled(self):
        with TemporaryDirectory() as tmp_dir:
            process = _FakeProcess()
            client = _QuittingClient(process)
            manager = self._running(tmp_dir, process, client)

            success, error = manager.stop_active(block=True)

            self.assertTrue(success, error)
            self.assertEqual(client.sent, ["QUIT"])
            self.assertFalse(process.terminated)
            self.assertFalse(process.killed)

    def test_a_game_that_ignores_quit_is_terminated(self):
        with TemporaryDirectory() as tmp_dir:
            process = _FakeProcess()
            client = _FakeClient()
            manager = self._running(tmp_dir, process, client)

            manager.stop_active(block=True)

            self.assertEqual(client.sent, ["QUIT"])
            self.assertTrue(process.terminated)
            self.assertFalse(process.killed)
            self.assertIsNotNone(process.poll())

    def test_a_game_that_ignores_the_signal_too_is_killed(self):
        with TemporaryDirectory() as tmp_dir:
            process = _FakeProcess(ignores=("terminate",))
            manager = self._running(tmp_dir, process)

            manager.stop_active(block=True)

            self.assertTrue(process.terminated)
            self.assertTrue(process.killed)
            self.assertIsNotNone(process.poll())

    def test_a_stop_runs_on_its_own_thread_unless_asked_to_block(self):
        # The window that asks for the stop must not freeze while an
        # unresponsive game is escalated on.
        with TemporaryDirectory() as tmp_dir:
            process = _FakeProcess(ignores=("terminate",))
            manager = self._running(tmp_dir, process)
            started = threading.Event()
            original = manager._escalate_stop

            def _watched(proc, *args):
                started.set()
                return original(proc, *args)

            manager._escalate_stop = _watched
            success, error = manager.stop_active()

            self.assertTrue(success, error)
            self.assertTrue(started.wait(5))
            for _ in range(100):
                if process.killed:
                    break
                time.sleep(0.01)
            self.assertTrue(process.killed)

    def test_stopping_with_no_game_running_reports_it(self):
        with TemporaryDirectory() as tmp_dir:
            manager, _config = _manager(tmp_dir)
            success, error = manager.stop_active()
            self.assertFalse(success)
            self.assertTrue(error)

    def test_a_process_that_already_exited_is_left_for_the_poll(self):
        # Issue 1463: the poll's result is what records the play time.
        with TemporaryDirectory() as tmp_dir:
            process = _FakeProcess()
            process.exit_code = 0
            manager = self._running(tmp_dir, process)

            success, _error = manager.stop_active()

            self.assertFalse(success)
            self.assertIs(manager.active_process, process)
            self.assertEqual(manager.poll_active()["exit_code"], 0)
            self.assertIsNone(manager.active_process)


class HotApplyTests(unittest.TestCase):
    """Issue #129: a remap reaches a running game via a state-carrying
    relaunch -- snapshot to a scratch slot, confirm the file landed, relaunch,
    load it back. The confirmation is what keeps a core without save-state
    support from turning the apply into a relaunch that loses the game."""

    def _running_manager(self, tmp_dir):
        manager, config = _manager(tmp_dir)
        client = _FakeClient()
        manager._command_client_cache = client
        manager.active_process = _FakeProcess()
        manager.active_rom = {"path": "/roms/Super Game.sfc", "console": "SFC"}
        return manager, config, client

    def _write_scratch(self, config, mtime=None):
        states_dir = config.get_console_states_dir("SFC")
        states_dir.mkdir(parents=True, exist_ok=True)
        state = states_dir / f"Super Game.state{HOT_APPLY_STATE_SLOT}"
        state.write_bytes(b"fake state")
        if mtime is not None:
            import os

            os.utime(state, (mtime, mtime))
        return state

    def test_snapshot_sends_the_scratch_slot_save(self):
        with TemporaryDirectory() as tmp_dir:
            manager, _config, client = self._running_manager(tmp_dir)
            marker = manager.snapshot_active()
            self.assertIsNotNone(marker)
            self.assertEqual(client.sent, ["SAVE_STATE_SLOT 100"])
            self.assertEqual(marker["slot"], HOT_APPLY_STATE_SLOT)
            self.assertEqual(marker["rom"]["console"], "SFC")

    def test_snapshot_refuses_with_no_game_running(self):
        with TemporaryDirectory() as tmp_dir:
            manager, _config = _manager(tmp_dir)
            client = _FakeClient()
            manager._command_client_cache = client
            self.assertIsNone(manager.snapshot_active())
            self.assertEqual(client.sent, [])

    def test_ready_only_once_the_state_file_lands(self):
        with TemporaryDirectory() as tmp_dir:
            manager, config, _client = self._running_manager(tmp_dir)
            marker = manager.snapshot_active()
            # UDP went out but RetroArch has written nothing yet.
            self.assertFalse(manager.snapshot_ready(marker))
            self._write_scratch(config)
            self.assertTrue(manager.snapshot_ready(marker))

    def test_a_leftover_scratch_state_does_not_read_as_saved(self):
        # A previous apply's file sitting on disk must not confirm this one:
        # relaunching on it would resume yesterday's game, losing today's.
        with TemporaryDirectory() as tmp_dir:
            manager, config, _client = self._running_manager(tmp_dir)
            stale = self._write_scratch(config, mtime=1000.0)
            marker = manager.snapshot_active()
            self.assertFalse(manager.snapshot_ready(marker))
            # RetroArch rewrites the slot: newer mtime, now it counts.
            import os

            os.utime(stale, (2000.0, 2000.0))
            self.assertTrue(manager.snapshot_ready(marker))

    def test_discard_removes_the_scratch_state(self):
        with TemporaryDirectory() as tmp_dir:
            manager, config, _client = self._running_manager(tmp_dir)
            marker = manager.snapshot_active()
            state = self._write_scratch(config)
            self.assertTrue(manager.discard_snapshot(marker))
            self.assertFalse(state.exists())
            self.assertFalse(manager.discard_snapshot(marker))

    def test_snapshot_reports_failure_when_the_packet_does_not_leave(self):
        with TemporaryDirectory() as tmp_dir:
            manager, _config, client = self._running_manager(tmp_dir)
            client.fail_after = 0
            self.assertIsNone(manager.snapshot_active())


class CommandPortTests(unittest.TestCase):
    """Each launch owns its command port (issue #227)."""

    def test_a_pinned_port_is_honoured(self):
        with TemporaryDirectory() as tmp_dir:
            manager, config = _manager(tmp_dir)
            config.port = 54321
            self.assertEqual(manager._resolve_network_cmd_port(), 54321)

    def test_zero_means_pick_a_free_one(self):
        with TemporaryDirectory() as tmp_dir:
            manager, config = _manager(tmp_dir)
            config.port = 0
            port = manager._resolve_network_cmd_port()
            self.assertGreater(port, 0)
            self.assertNotEqual(port, 0)

    def test_the_client_talks_to_the_port_the_launch_chose(self):
        # Not to whatever the config says now: the running RetroArch was told
        # one number, and the client has to keep using it.
        with TemporaryDirectory() as tmp_dir:
            manager, config = _manager(tmp_dir)
            config.port = 0
            manager._network_cmd_port = 51234
            self.assertEqual(manager._command_client().port, 51234)


class _Clock:
    """A monotonic clock the test moves by hand."""

    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class StartupFailureTests(unittest.TestCase):
    """A game that never came up must not read as a game the user quit (#226)."""

    def _running(self, tmp_dir, clock, log_path=None):
        config = _DummyConfig(tmp_dir)
        manager = RuntimeManager(tmp_dir, config, sleep=_RecordingSleep(), clock=clock)
        proc = _FakeProcess()
        if log_path is not None:
            proc._openemux_log_path = str(log_path)
        manager.active_process = proc
        manager.active_rom = {"path": "/roms/PS/game.chd", "console": "PS"}
        manager._launched_at = clock()
        return manager, proc

    def test_a_game_still_running_reports_nothing(self):
        with TemporaryDirectory() as tmp_dir:
            clock = _Clock()
            manager, _ = self._running(tmp_dir, clock)
            self.assertIsNone(manager.poll_active())

    def test_an_instant_nonzero_exit_carries_the_reason_from_the_log(self):
        with TemporaryDirectory() as tmp_dir:
            log_path = Path(tmp_dir) / "launch.log"
            log_path.write_text(
                "[INFO] starting\ndlopen(): error loading libfuse.so.2\n", encoding="utf-8"
            )
            clock = _Clock()
            manager, proc = self._running(tmp_dir, clock, log_path=log_path)

            clock.advance(0.4)
            proc.exit_code = 1
            result = manager.poll_active()

        self.assertEqual(result["exit_code"], 1)
        self.assertIn("libfuse2", result["failure_reason"])
        self.assertNotIn("failure_key", result)

    def test_a_core_the_loader_refuses_carries_the_key_that_explains_it(self):
        # Issue 1304: glibc 2.41+ refuses a core built with an executable
        # stack. The toast says so in words; the log keeps the loader's line.
        with TemporaryDirectory() as tmp_dir:
            log_path = Path(tmp_dir) / "launch.log"
            log_path.write_text(
                "[ERROR] [Core] Failed to open libretro core: \"/cores/melonds_libretro.so\"\n"
                "Error(s): /cores/melonds_libretro.so: cannot enable executable stack "
                "as shared object requires: Invalid argument\n",
                encoding="utf-8",
            )
            clock = _Clock()
            manager, proc = self._running(tmp_dir, clock, log_path=log_path)

            clock.advance(0.1)
            proc.exit_code = 1
            with self.assertLogs("openemux.core.runtime_manager", "WARNING"):
                result = manager.poll_active()

        self.assertEqual(result["failure_key"], "launch_failure.core_cannot_run")
        self.assertIn("executable stack", result["failure_reason"])

    def test_a_3ds_file_azahar_could_not_open_says_what_it_needs(self):
        # Issue 1392: whatever the exit code, and only for a 3DS game.
        for console, code, key in (
            ("N3DS", 1, "launch_failure.needs_decrypted_dump"),
            ("N3DS", 0, "launch_failure.needs_decrypted_dump"),
            ("PS", 1, None),
        ):
            with self.subTest(console=console, code=code), TemporaryDirectory() as tmp_dir:
                log_path = Path(tmp_dir) / "launch.log"
                log_path.write_text(
                    "[INFO] [Environ] SET_MESSAGE: Failed to load ROM metadata.\n"
                    "[ERROR] [Content] Failed to load content.\n",
                    encoding="utf-8",
                )
                clock = _Clock()
                manager, proc = self._running(tmp_dir, clock, log_path=log_path)
                manager.active_rom = {"path": "/roms/game", "console": console}
                clock.advance(0.4)
                proc.exit_code = code
                with self.assertLogs("openemux.core.runtime_manager", "WARNING"):
                    result = manager.poll_active()
                self.assertEqual(result.get("failure_key"), key)

    def test_a_3ds_game_that_was_played_never_failed_to_open(self):
        # Whatever its log says, the session keeps its play time and saves.
        with TemporaryDirectory() as tmp_dir:
            log_path = Path(tmp_dir) / "launch.log"
            log_path.write_text("Failed to load ROM metadata.\n", encoding="utf-8")
            clock = _Clock()
            manager, proc = self._running(tmp_dir, clock, log_path=log_path)
            manager.active_rom = {"path": "/roms/game.3ds", "console": "N3DS"}
            clock.advance(2400)
            proc.exit_code = 0
            self.assertNotIn("failure_key", manager.poll_active())

    def test_a_3ds_game_that_ran_has_no_failure(self):
        with TemporaryDirectory() as tmp_dir:
            log_path = Path(tmp_dir) / "launch.log"
            log_path.write_text("[INFO] running\n", encoding="utf-8")
            clock = _Clock()
            manager, proc = self._running(tmp_dir, clock, log_path=log_path)
            manager.active_rom = {"path": "/roms/game.3ds", "console": "N3DS"}
            clock.advance(60)
            proc.exit_code = 0
            self.assertNotIn("failure_key", manager.poll_active())

    def test_an_arcade_set_finalburn_neo_could_not_run_comes_back_with_the_result(self):
        # Issue 1142: the core keeps running over its own error screen, so
        # the game ends like any other; the log tells the two apart.
        with TemporaryDirectory() as tmp_dir:
            log_path = Path(tmp_dir) / "launch.log"
            log_path.write_text("[libretro INFO] [FBNeo] Running v1.0.0.03\n", encoding="utf-8")
            clock = _Clock()
            manager, proc = self._running(tmp_dir, clock, log_path=log_path)
            manager.active_rom = {"path": "/roms/ARCADE/mygame.zip", "console": "ARCADE"}
            clock.advance(20.0)
            proc.exit_code = 0
            with self.assertLogs("openemux.core.runtime_manager", "WARNING"):
                result = manager.poll_active()
        self.assertEqual(result["arcade_problem"].kind, "unknown")

    def test_an_arcade_set_that_ended_retroarch_at_once_says_why_not_the_generic_line(self):
        # A set the core refused can also end RetroArch straight away; what
        # FinalBurn Neo logged wins over the last error line of the tail.
        with TemporaryDirectory() as tmp_dir:
            log_path = Path(tmp_dir) / "launch.log"
            log_path.write_text(
                "[libretro INFO] [FBNeo] Running v1.0.0.03\n"
                "[ERROR] [Content] Failed to load content.\n",
                encoding="utf-8",
            )
            clock = _Clock()
            manager, proc = self._running(tmp_dir, clock, log_path=log_path)
            manager.active_rom = {"path": "/roms/ARCADE/mygame.zip", "console": "ARCADE"}
            clock.advance(0.4)
            proc.exit_code = 1
            with self.assertLogs("openemux.core.runtime_manager", "WARNING"):
                result = manager.poll_active()
        self.assertEqual(result["arcade_problem"].kind, "unknown")
        self.assertNotIn("failure_reason", result)

    def test_an_arcade_game_that_ran_and_a_console_game_carry_no_arcade_problem(self):
        with TemporaryDirectory() as tmp_dir:
            log_path = Path(tmp_dir) / "launch.log"
            log_path.write_text(
                "[libretro INFO] [FBNeo] Running v1.0.0.03\n[libretro INFO] [FBNeo] Romset name: sf2\n",
                encoding="utf-8",
            )
            clock = _Clock()
            manager, proc = self._running(tmp_dir, clock, log_path=log_path)
            manager.active_rom = {"path": "/roms/ARCADE/sf2.zip", "console": "ARCADE"}
            clock.advance(20.0)
            proc.exit_code = 0
            arcade = manager.poll_active()
            manager, proc = self._running(tmp_dir, clock, log_path=log_path)
            clock.advance(20.0)
            proc.exit_code = 0
            console = manager.poll_active()
        self.assertNotIn("arcade_problem", arcade)
        self.assertNotIn("arcade_problem", console)

    def test_the_driver_a_core_switched_to_is_remembered_for_its_next_launch(self):
        # Issue #471: the next launch starts RetroArch on it, so presets in
        # the matching format load and nothing switches mid-launch.
        with TemporaryDirectory() as tmp_dir:
            log_path = Path(tmp_dir) / "launch.log"
            log_path.write_text(
                "[INFO] [Video] Using HW render, glcore driver forced.\n", encoding="utf-8"
            )
            clock = _Clock()
            manager, proc = self._running(tmp_dir, clock, log_path=log_path)
            proc._openemux_core_path = "/cores/parallel_n64_libretro.so"
            clock.advance(600.0)
            proc.exit_code = 0
            manager.poll_active()
            memory = HwDriverMemory(manager.config_manager.get_runtime_dir())
            self.assertEqual(memory.get("/cores/parallel_n64_libretro.so"), "glcore")

    def test_the_volume_a_game_ended_at_is_remembered(self):
        # Issue 939: RetroArch never writes its config back, so the volume
        # turned down in this game is carried to the next by OpenEmux.
        with TemporaryDirectory() as tmp_dir:
            log_path = Path(tmp_dir) / "launch.log"
            log_path.write_text(
                "[INFO] [Audio] Audio volume: -0.5 dB.\n"
                "[INFO] [Audio] Audio volume: -2.0 dB.\n",
                encoding="utf-8",
            )
            clock = _Clock()
            manager, proc = self._running(tmp_dir, clock, log_path=log_path)
            stored = []
            manager.config_manager.set_game_volume_db = stored.append
            clock.advance(600.0)
            proc.exit_code = 0
            manager.poll_active()
        self.assertEqual(stored, [-2.0])

    def test_the_core_options_changed_in_game_are_kept(self):
        # Issue 1434: RetroArch saved them to the launch's options file.
        with TemporaryDirectory() as tmp_dir:
            clock = _Clock()
            manager, proc = self._running(tmp_dir, clock)
            proc._openemux_core_options = mock.Mock()
            clock.advance(600.0)
            proc.exit_code = 0
            manager.poll_active()
        proc._openemux_core_options.write_back.assert_called_once_with()

    def test_the_settings_changed_in_retroarch_are_kept_for_the_game(self):
        # Issue 1567: the config copy and the game's own core options.
        with TemporaryDirectory() as tmp_dir:
            clock = _Clock()
            manager, proc = self._running(tmp_dir, clock)
            layer = mock.Mock()
            manager.config_manager.retroarch_user = layer
            proc._openemux_core_options = mock.Mock()
            proc._openemux_config_capture = mock.Mock()
            clock.advance(600.0)
            proc.exit_code = 0
            manager.poll_active()
        proc._openemux_core_options.keep_user_changes.assert_called_once_with(layer)
        proc._openemux_config_capture.collect.assert_called_once_with(layer)

    def test_a_game_that_left_the_volume_alone_changes_nothing(self):
        with TemporaryDirectory() as tmp_dir:
            log_path = Path(tmp_dir) / "launch.log"
            log_path.write_text("[INFO] quit\n", encoding="utf-8")
            clock = _Clock()
            manager, proc = self._running(tmp_dir, clock, log_path=log_path)
            stored = []
            manager.config_manager.set_game_volume_db = stored.append
            clock.advance(600.0)
            proc.exit_code = 0
            manager.poll_active()
        self.assertEqual(stored, [])

    def _ended_at_minus_two(self, tmp_dir, clock):
        log_path = Path(tmp_dir) / "launch.log"
        log_path.write_text("[INFO] [Audio] Audio volume: -2.0 dB.\n", encoding="utf-8")
        manager, proc = self._running(tmp_dir, clock, log_path=log_path)
        stored = []
        manager.config_manager.set_game_volume_db = stored.append
        return manager, proc, stored

    def test_a_launch_that_beats_the_poll_still_carries_the_volume(self):
        # Issue 939: a relaunch starts as soon as the process is gone, before
        # the one-second poll has read the log of the game that just ended.
        with TemporaryDirectory() as tmp_dir:
            manager, proc, stored = self._ended_at_minus_two(tmp_dir, _Clock())
            proc.exit_code = 0
            manager.retroarch_launcher.launch_process = lambda *a, **k: (None, "no")
            manager.launch("/roms/PS/game.chd", "PS")
            manager.poll_active()
        self.assertEqual(stored, [-2.0])

    def test_the_apps_own_blocking_stop_carries_the_volume(self):
        # Closing OpenEmux with a game up: no poll ever comes after this.
        with TemporaryDirectory() as tmp_dir:
            manager, proc, stored = self._ended_at_minus_two(tmp_dir, _Clock())
            manager._command_client_cache = _QuittingClient(proc)
            manager.stop_active(block=True)
        self.assertEqual(stored, [-2.0])

    def test_a_stop_that_finds_the_game_over_carries_the_volume(self):
        with TemporaryDirectory() as tmp_dir:
            manager, proc, stored = self._ended_at_minus_two(tmp_dir, _Clock())
            proc.exit_code = 0
            manager.stop_active()
        self.assertEqual(stored, [-2.0])

    def test_a_game_that_outlives_the_blocking_stop_is_not_read_yet(self):
        with TemporaryDirectory() as tmp_dir:
            manager, proc, stored = self._ended_at_minus_two(tmp_dir, _Clock())
            proc._ignores = {"terminate"}
            proc.kill = lambda: None
            manager.stop_active(block=True)
        self.assertEqual(stored, [])

    def test_a_long_session_that_ends_badly_is_not_a_startup_failure(self):
        # A game the user played for an hour and that crashed on the way out
        # is not a launch that failed; the finished toast is the right one.
        with TemporaryDirectory() as tmp_dir:
            log_path = Path(tmp_dir) / "launch.log"
            log_path.write_text("[ERROR] something late\n", encoding="utf-8")
            clock = _Clock()
            manager, proc = self._running(tmp_dir, clock, log_path=log_path)

            clock.advance(3600.0)
            proc.exit_code = 1
            result = manager.poll_active()

        self.assertIsNone(result.get("failure_reason"))

    def test_a_clean_instant_exit_is_not_a_failure(self):
        with TemporaryDirectory() as tmp_dir:
            clock = _Clock()
            manager, proc = self._running(tmp_dir, clock)
            clock.advance(0.2)
            proc.exit_code = 0
            result = manager.poll_active()

        self.assertIsNone(result.get("failure_reason"))

    def test_a_startup_failure_with_an_unreadable_log_still_reports_the_exit(self):
        with TemporaryDirectory() as tmp_dir:
            clock = _Clock()
            manager, proc = self._running(tmp_dir, clock, log_path=Path(tmp_dir) / "gone.log")
            clock.advance(0.1)
            proc.exit_code = 127
            result = manager.poll_active()

        self.assertEqual(result["exit_code"], 127)
        self.assertIsNone(result["failure_reason"])

    def test_the_threshold_is_what_separates_the_two(self):
        self.assertTrue(RuntimeManager._died_on_startup(1, 0.5))
        self.assertFalse(RuntimeManager._died_on_startup(0, 0.5))
        self.assertFalse(RuntimeManager._died_on_startup(1, STARTUP_FAILURE_SECONDS + 0.1))


class CrashTests(unittest.TestCase):
    """A game that ran and then died on its own says so (issue 1343)."""

    def _running(self, tmp_dir, clock):
        manager, proc = StartupFailureTests._running(self, tmp_dir, clock)
        proc._openemux_log_path = str(Path(tmp_dir) / "launch.log")
        manager._command_client_cache = _FakeClient()
        return manager, proc

    def _ended(self, exit_code, crashes, stop=False):
        with TemporaryDirectory() as tmp_dir:
            clock = _Clock()
            manager, proc = self._running(tmp_dir, clock)
            if stop:
                # The escalation itself is covered above; only the mark matters here.
                manager._escalate_stop = lambda _proc, *_grace: True
                manager.stop_active()
            clock.advance(30.0)
            proc.exit_code = exit_code
            check = self.assertLogs if crashes else self.assertNoLogs
            with check("openemux.core.runtime_manager", "WARNING"):
                return manager.poll_active()

    def test_a_signal_after_startup_is_a_crash_and_goes_in_the_log(self):
        with TemporaryDirectory() as tmp_dir:
            clock = _Clock()
            manager, proc = self._running(tmp_dir, clock)
            clock.advance(42.5)
            proc.exit_code = -11
            with self.assertLogs("openemux.core.runtime_manager", "WARNING") as logs:
                result = manager.poll_active()
        self.assertTrue(result["crashed"])
        self.assertEqual(result["crash_signal"], 11)
        self.assertEqual(result["exit_code"], -11)
        self.assertNotIn("failure_reason", result)
        self.assertIn("game crashed: exit_code=-11 ran_for=42.50s", logs.output[0])

    def test_a_shell_reporting_a_signal_is_a_crash_too(self):
        # A wrapper shell reports a segfault as 128 + 11.
        self.assertEqual(self._ended(139, crashes=True)["crash_signal"], 11)

    def test_a_plain_nonzero_code_is_not_a_crash(self):
        # A wrapper may answer a normal quit with 1; and 255 is no signal.
        for code in (1, 128, 255):
            with self.subTest(code=code):
                self.assertNotIn("crashed", self._ended(code, crashes=False))

    def test_a_clean_exit_is_not_a_crash(self):
        self.assertNotIn("crashed", self._ended(0, crashes=False))

    def test_a_startup_death_keeps_its_own_path(self):
        with TemporaryDirectory() as tmp_dir:
            clock = _Clock()
            manager, proc = self._running(tmp_dir, clock)
            clock.advance(0.5)
            proc.exit_code = -11
            with self.assertLogs("openemux.core.runtime_manager", "WARNING") as logs:
                result = manager.poll_active()
        self.assertNotIn("crashed", result)
        self.assertIn("game died on startup", logs.output[0])

    def test_a_game_the_app_stopped_is_not_a_crash_whatever_it_ended_with(self):
        # The escalation can end in SIGTERM or SIGKILL; that was ours.
        for code in (-15, -9, 1):
            with self.subTest(code=code):
                result = self._ended(code, crashes=False, stop=True)
                self.assertNotIn("crashed", result)

    def test_the_blocking_stop_marks_the_game_too(self):
        with TemporaryDirectory() as tmp_dir:
            clock = _Clock()
            manager, proc = self._running(tmp_dir, clock)
            proc._ignores = {"terminate"}
            manager.stop_active(block=True)
        self.assertTrue(proc._openemux_stop_requested)
        self.assertEqual(proc.exit_code, -9)


class UnpackedRetryTests(unittest.TestCase):
    """A launch that died mounting gets one unpacked second chance (#248).

    The AppImage runtime failing to mount itself is not a game that failed --
    it is a launch that never happened. Unpacking needs no FUSE at all, so
    the same launch is repeated that way before the user is told anything.
    """

    def _manager(self, tmp_dir, clock, appimage=True):
        config = _DummyConfig(tmp_dir)
        manager = RuntimeManager(tmp_dir, config, sleep=_RecordingSleep(), clock=clock)
        manager.retroarch_launcher.launches_an_appimage = lambda: appimage
        return manager

    def _stub_launcher(self, manager, log_path):
        """Record every launch and hand back a process with that log."""
        calls = []

        def _launch(rom_path, console, state_slot=None, network_cmd_port=None,
                    force_extract=False, resume=True,
                    check_bios=True):
            calls.append(
                {
                    "rom": rom_path,
                    "console": console,
                    "state_slot": state_slot,
                    "force_extract": force_extract,
                    "resume": resume,
                    "check_bios": check_bios,
                }
            )
            proc = _FakeProcess()
            proc._openemux_log_path = str(log_path)
            return proc, None

        manager.retroarch_launcher.launch_process = _launch
        return calls

    @staticmethod
    def _log(tmp_dir, text):
        log_path = Path(tmp_dir) / "launch.log"
        log_path.write_text(text, encoding="utf-8")
        return log_path

    def test_a_mount_failure_is_retried_unpacked(self):
        with TemporaryDirectory() as tmp_dir:
            clock = _Clock()
            manager = self._manager(tmp_dir, clock)
            log_path = self._log(tmp_dir, "dlopen(): error loading libfuse.so.2\n")
            calls = self._stub_launcher(manager, log_path)

            manager.launch("/roms/PS/game.chd", "PS", state_slot=3)
            clock.advance(0.4)
            manager.active_process.exit_code = 1
            # Nothing is reported: as far as the user can tell the game is
            # still coming up.
            self.assertIsNone(manager.poll_active())

            self.assertEqual(len(calls), 2)
            self.assertFalse(calls[0]["force_extract"])
            self.assertTrue(calls[1]["force_extract"])
            # ...and it is the same launch, slot included.
            self.assertEqual(calls[1]["rom"], "/roms/PS/game.chd")
            self.assertEqual(calls[1]["console"], "PS")
            self.assertEqual(calls[1]["state_slot"], 3)
            self.assertTrue(manager.is_running())

    def test_start_fresh_is_still_fresh_on_the_retry(self):
        # "Start fresh" passes resume=False. The retry used to drop it and
        # fall back to the default, so the game opened in the very auto-save
        # the user had just chosen to skip (issue 1316).
        with TemporaryDirectory() as tmp_dir:
            clock = _Clock()
            manager = self._manager(tmp_dir, clock)
            log_path = self._log(tmp_dir, "dlopen(): error loading libfuse.so.2\n")
            calls = self._stub_launcher(manager, log_path)

            manager.launch("/roms/GBA/game.gba", "GBA", resume=False)
            clock.advance(0.4)
            manager.active_process.exit_code = 1
            manager.poll_active()

            self.assertEqual(len(calls), 2)
            self.assertTrue(calls[1]["force_extract"])
            self.assertFalse(calls[1]["resume"])

    def test_the_retry_replays_every_argument_the_launch_was_given(self):
        # Kept as given rather than picked by hand, so an argument added to
        # launch() later reaches the retry without anyone remembering it.
        with TemporaryDirectory() as tmp_dir:
            clock = _Clock()
            manager = self._manager(tmp_dir, clock)
            log_path = self._log(tmp_dir, "dlopen(): error loading libfuse.so.2\n")
            self._stub_launcher(manager, log_path)

            manager.launch("/roms/GBA/game.gba", "GBA", state_slot=2, resume=False, check_bios=False)
            request = dict(manager._launch_request)
            self.assertEqual(
                set(request), set(inspect.signature(manager.launch).parameters)
            )
            replayed = []
            manager.launch = lambda **kwargs: (replayed.append(kwargs), (True, None))[1]
            clock.advance(0.4)
            manager.active_process.exit_code = 1
            manager.poll_active()

            self.assertEqual(replayed, [{**request, "force_extract": True}])

    def test_the_second_chance_is_spent_only_once(self):
        with TemporaryDirectory() as tmp_dir:
            clock = _Clock()
            manager = self._manager(tmp_dir, clock)
            log_path = self._log(tmp_dir, "dlopen(): error loading libfuse.so.2\n")
            calls = self._stub_launcher(manager, log_path)

            manager.launch("/roms/PS/game.chd", "PS")
            clock.advance(0.4)
            manager.active_process.exit_code = 1
            manager.poll_active()

            clock.advance(0.4)
            manager.active_process.exit_code = 1
            result = manager.poll_active()

        self.assertEqual(len(calls), 2, "the retry looped instead of giving up")
        self.assertIn("libfuse2", result["failure_reason"])

    def test_a_fresh_launch_re_arms_the_retry(self):
        with TemporaryDirectory() as tmp_dir:
            clock = _Clock()
            manager = self._manager(tmp_dir, clock)
            log_path = self._log(tmp_dir, "dlopen(): error loading libfuse.so.2\n")
            calls = self._stub_launcher(manager, log_path)

            for _ in range(2):
                manager.launch("/roms/PS/game.chd", "PS")
                clock.advance(0.4)
                manager.active_process.exit_code = 1
                manager.poll_active()
                manager.stop_active()
                manager._clear_active()

        # Two user launches, each with its own retry.
        self.assertEqual([call["force_extract"] for call in calls],
                         [False, True, False, True])

    def test_a_native_retroarch_is_never_retried(self):
        # The log of a wrapper script can say anything; there is no AppImage
        # to unpack, so a second launch would only fail the same way.
        with TemporaryDirectory() as tmp_dir:
            clock = _Clock()
            manager = self._manager(tmp_dir, clock, appimage=False)
            log_path = self._log(tmp_dir, "dlopen(): error loading libfuse.so.2\n")
            calls = self._stub_launcher(manager, log_path)

            manager.launch("/roms/PS/game.chd", "PS")
            clock.advance(0.4)
            manager.active_process.exit_code = 1
            result = manager.poll_active()

        self.assertEqual(len(calls), 1)
        self.assertIn("libfuse2", result["failure_reason"])

    def test_a_death_the_log_does_not_blame_on_fuse_is_reported_at_once(self):
        with TemporaryDirectory() as tmp_dir:
            clock = _Clock()
            manager = self._manager(tmp_dir, clock)
            log_path = self._log(tmp_dir, "[ERROR] Failed to open libretro core\n")
            calls = self._stub_launcher(manager, log_path)

            manager.launch("/roms/PS/game.chd", "PS")
            clock.advance(0.4)
            manager.active_process.exit_code = 1
            result = manager.poll_active()

        self.assertEqual(len(calls), 1)
        self.assertIn("libretro core", result["failure_reason"])

    def test_a_game_the_user_played_and_quit_is_never_relaunched(self):
        with TemporaryDirectory() as tmp_dir:
            clock = _Clock()
            manager = self._manager(tmp_dir, clock)
            log_path = self._log(tmp_dir, "dlopen(): error loading libfuse.so.2\n")
            calls = self._stub_launcher(manager, log_path)

            manager.launch("/roms/PS/game.chd", "PS")
            clock.advance(3600.0)
            manager.active_process.exit_code = 1
            result = manager.poll_active()

        self.assertEqual(len(calls), 1)
        self.assertIsNone(result.get("failure_reason"))


class ClearedMidReadTests(unittest.TestCase):
    """Reading ``active_process`` twice is what the race needs (#223).

    The reader thread calls ``is_running`` several times a second; the main
    thread's one-second poll clears ``active_process`` at game exit. The old
    ``bool(self.active_process and self.active_process.poll() is None)`` reads
    the attribute once for the truth test and again for the call -- a clear
    landing between the two raised ``AttributeError: 'NoneType' object has no
    attribute 'poll'`` on the reader thread, which ended it. Gamepad and
    keyboard-hint navigation then silently stopped for the rest of the session.

    ``_ClearsWhenTested`` puts the clear exactly there: its ``__bool__`` is the
    truth test, and it drops the manager's reference as it answers. Snapshot
    the attribute once and this is a non-event; read it twice and every one of
    these raises.
    """

    class _ClearsWhenTested:
        def __init__(self, manager):
            self.manager = manager
            self.terminated = False
            self.killed = False

        def __bool__(self):
            self.manager.active_process = None
            return True

        def poll(self):
            return None

        def terminate(self):
            self.terminated = True

        def kill(self):
            self.killed = True

    def _armed(self, tmp_dir):
        manager, _config = _manager(tmp_dir)
        manager.active_process = self._ClearsWhenTested(manager)
        return manager

    def test_is_running_survives_a_clear_between_reads(self):
        with TemporaryDirectory() as tmp_dir:
            self.assertTrue(self._armed(tmp_dir).is_running())

    def test_poll_active_survives_the_same_clear(self):
        with TemporaryDirectory() as tmp_dir:
            self.assertIsNone(self._armed(tmp_dir).poll_active())

    def test_stop_active_survives_the_same_clear(self):
        with TemporaryDirectory() as tmp_dir:
            manager = self._armed(tmp_dir)
            manager._command_client_cache = _FakeClient()

            stopped, error = manager.stop_active(block=True)

        self.assertTrue(stopped, error)


class WhichRuntimeAGameGoesToTests(unittest.TestCase):
    """One backend today; the config already names others (issue #240)."""

    def _manager_for(self, tmp_dir, mode):
        manager, config = _manager(tmp_dir)
        config.get_runtime_mode_for_console = lambda _console: mode
        return manager

    def test_the_integrated_core_is_named_as_not_written_yet(self):
        with TemporaryDirectory() as tmp_dir:
            started, error = self._manager_for(tmp_dir, "integrated_core").launch(
                "/roms/SFC/Game.sfc", "SFC"
            )
        self.assertFalse(started)
        self.assertIn("not implemented", error)

    def test_a_mode_nothing_knows_says_which_one(self):
        with TemporaryDirectory() as tmp_dir:
            started, error = self._manager_for(tmp_dir, "dolphin").launch(
                "/roms/GC/Game.iso", "GC"
            )
        self.assertFalse(started)
        self.assertIn("dolphin", error)

    def test_a_launcher_that_never_started_a_process_carries_its_reason(self):
        with TemporaryDirectory() as tmp_dir:
            manager, _config = _manager(tmp_dir)
            manager.retroarch_launcher.launch_process = (
                lambda *a, **k: (None, "RetroArch was not found.")
            )

            started, error = manager.launch("/roms/SFC/Game.sfc", "SFC")

        self.assertFalse(started)
        self.assertEqual(error, "RetroArch was not found.")


class TearingDownAFinishedGameTests(unittest.TestCase):
    """Nothing the process left behind may outlive it (issue #244)."""

    def test_a_log_handle_that_will_not_close_is_dropped_anyway(self):
        with TemporaryDirectory() as tmp_dir:
            manager, _config = _manager(tmp_dir)
            proc = _FakeProcess()
            handle = mock.Mock()
            handle.close.side_effect = OSError("already gone")
            proc._openemux_log_handle = handle
            manager.active_process = proc

            manager._clear_active()

            handle.close.assert_called_once()
            self.assertIsNone(manager.active_process)

    def test_a_command_client_that_will_not_close_is_dropped_anyway(self):
        with TemporaryDirectory() as tmp_dir:
            manager, _config = _manager(tmp_dir)
            client = mock.Mock()
            client.close.side_effect = OSError("already gone")
            manager._command_client_cache = client
            manager.active_process = _FakeProcess()

            manager._clear_active()

            self.assertIsNone(manager._command_client_cache)


class ARelaunchThatCannotStartTests(unittest.TestCase):
    def test_a_game_that_could_not_be_stopped_is_not_relaunched(self):
        # The process went away between the check and the stop: there is
        # nothing to wait for an exit from, so there is nothing to relaunch.
        with TemporaryDirectory() as tmp_dir:
            manager, _config = _manager(tmp_dir)
            manager.active_process = _FakeProcess()
            manager.active_rom = {"path": "/roms/SFC/Game.sfc", "console": "SFC"}

            with mock.patch.object(
                manager, "stop_active", return_value=(False, "No active game process.")
            ):
                rom, error = manager.relaunch_active()

        self.assertIsNone(rom)
        self.assertEqual(error, "No active game process.")

    def test_the_unpacked_retry_says_so_when_it_does_not_start_either(self):
        # The AppImage could not mount itself, and the retry found no
        # RetroArch at all: two warnings and no game.
        with TemporaryDirectory() as tmp_dir:
            log_path = Path(tmp_dir) / "launch.log"
            log_path.write_text(
                "dlopen(): error loading libfuse.so.2\n", encoding="utf-8"
            )
            manager, _config = _manager(tmp_dir)
            manager._launch_request = {"rom_path": "/roms/SFC/Game.sfc", "console": "SFC"}
            manager.retroarch_launcher.launches_an_appimage = lambda: True
            manager.retroarch_launcher.launch_process = (
                lambda *a, **k: (None, "RetroArch was not found.")
            )

            with self.assertLogs("openemux.core.runtime_manager", level="WARNING"):
                self.assertFalse(manager._retry_unpacked(log_path))


class AutoStateCarryTests(unittest.TestCase):
    """Issue 1530: a game is carried across a relaunch by the automatic state
    its stop saves, on a RetroArch with no SAVE_STATE_SLOT (1.22.2)."""

    ROM = "/roms/WII/Game.iso"

    def _running(self, tmp_dir, held=True):
        manager, config = _manager(tmp_dir)
        process = _FakeProcess()
        states = config.get_console_states_dir("WII")
        states.mkdir(parents=True)
        process._openemux_auto_state = {"states_dir": str(states), "rom_path": self.ROM, "held": held}
        manager.active_process = process
        manager.active_rom = {"path": self.ROM, "console": "WII"}
        manager._command_client_cache = _FakeClient()
        return manager, process, states

    def test_the_marker_is_the_state_newer_than_what_is_on_disk_now(self):
        with TemporaryDirectory() as tmp_dir:
            manager, _process, states = self._running(tmp_dir)
            self.assertTrue(manager.carries_by_auto_state())
            auto = states / "Game.state.auto"
            auto.write_bytes(b"earlier session")
            os.utime(auto, ns=(1_000_000_000, 1_000_000_000))
            marker = manager.auto_state_snapshot()
            self.assertTrue(marker["auto"])
            self.assertEqual(marker["baseline_mtime"], 1_000_000_000)
            self.assertFalse(manager.auto_snapshot_ready(marker))
            # The stop wrote it.
            os.utime(auto, ns=(2_000_000_000, 2_000_000_000))
            self.assertTrue(manager.auto_snapshot_ready(marker))

    def test_with_none_before_any_state_written_is_the_one(self):
        with TemporaryDirectory() as tmp_dir:
            manager, _process, states = self._running(tmp_dir)
            marker = manager.auto_state_snapshot()
            self.assertIsNone(marker["baseline_mtime"])
            self.assertFalse(manager.auto_snapshot_ready(marker))
            (states / "Game.state.auto").write_bytes(b"session")
            self.assertTrue(manager.auto_snapshot_ready(marker))
            self.assertFalse(manager.auto_snapshot_ready(None))

    def test_a_state_that_cannot_be_read_counts_as_none(self):
        self.assertIsNone(RuntimeManager._mtime(None))
        missing = mock.Mock()
        missing.stat.side_effect = OSError("gone")
        self.assertIsNone(RuntimeManager._mtime(missing))

    def test_no_marker_without_a_game_or_without_the_save_on_exit(self):
        with TemporaryDirectory() as tmp_dir:
            manager, _config = _manager(tmp_dir)
            self.assertFalse(manager.carries_by_auto_state())
            self.assertIsNone(manager.auto_state_snapshot())
            manager.active_process = _FakeProcess()
            self.assertFalse(manager.carries_by_auto_state())
            self.assertIsNone(manager.auto_state_snapshot())

    def test_quit_waits_longer_for_a_game_that_saves_on_exit(self):
        with TemporaryDirectory() as tmp_dir:
            manager, process, _states = self._running(tmp_dir)
            self.assertEqual(manager._quit_grace(process), AUTO_SAVE_QUIT_GRACE_SECONDS)
            self.assertEqual(manager._quit_grace(_FakeProcess()), QUIT_GRACE_SECONDS)
            waits = []
            with mock.patch.object(manager, "_wait_for_exit", side_effect=lambda proc, timeout: waits.append(timeout) or True):
                manager.stop_active(block=True)
            self.assertEqual(waits, [AUTO_SAVE_QUIT_GRACE_SECONDS])

    def test_the_result_says_whose_state_is_held_and_release_puts_it_back(self):
        with TemporaryDirectory() as tmp_dir:
            manager, process, states = self._running(tmp_dir)
            (states / "Game.state.auto.held").write_bytes(b"mine")
            (states / "Game.state.auto").write_bytes(b"session")
            process.exit_code = 0
            manager._launched_at = 0
            result = manager.poll_active()
            self.assertEqual(result["auto_state"], process._openemux_auto_state)
            self.assertTrue(manager.release_auto_state(result["auto_state"]))
            self.assertEqual((states / "Game.state.auto").read_bytes(), b"mine")
            self.assertFalse(manager.release_auto_state(None))
            self.assertFalse(manager.release_auto_state({"held": False}))

    def test_a_launch_that_never_started_puts_the_users_state_back(self):
        with TemporaryDirectory() as tmp_dir:
            manager, config = _manager(tmp_dir)
            states = config.get_console_states_dir("WII")
            states.mkdir(parents=True)
            (states / "Game.state.auto.held").write_bytes(b"mine")
            launcher = manager.retroarch_launcher

            def _fails(*_args, **_kwargs):
                launcher.last_auto_state = {"states_dir": str(states), "rom_path": self.ROM, "held": True}
                return None, "RetroArch was not found."

            launcher.launch_process = _fails
            self.assertEqual(manager.launch(self.ROM, "WII"), (False, "RetroArch was not found."))
            self.assertEqual((states / "Game.state.auto").read_bytes(), b"mine")

            # A relaunch that fails leaves it to the end of its session.
            launcher.last_auto_state = None
            (states / "Game.state.auto").rename(states / "Game.state.auto.held")
            launcher.next_auto_load = True
            manager.launch(self.ROM, "WII")
            self.assertTrue((states / "Game.state.auto.held").exists())


class AnUnpackedRetryOfARelaunchTests(unittest.TestCase):
    def test_the_retry_loads_the_carried_state_too(self):
        # Issue 1530: the relaunch's flag is gone by the time the poll retries.
        with TemporaryDirectory() as tmp_dir:
            log_path = Path(tmp_dir) / "launch.log"
            log_path.write_text("dlopen(): error loading libfuse.so.2\n", encoding="utf-8")
            manager, _config = _manager(tmp_dir)
            launcher = manager.retroarch_launcher
            launcher.launches_an_appimage = lambda: True
            carried = {"held": True}
            seen = []

            def _launch(*_args, **_kwargs):
                seen.append(launcher.next_auto_load)
                return _FakeProcess(), None

            launcher.launch_process = _launch
            launcher.next_auto_load = carried
            self.assertEqual(manager.launch("/roms/WII/Game.iso", "WII"), (True, None))
            launcher.next_auto_load = False
            manager.active_process = None
            self.assertTrue(manager._retry_unpacked(log_path))
        self.assertEqual(seen, [carried, carried])
        self.assertFalse(launcher.next_auto_load)


class _DreamcastConfig(_DummyConfig):
    """A config with the Dreamcast card store (issue 1213)."""

    def __init__(self, base_dir):
        super().__init__(base_dir)
        self.vmu_cards = VmuCardStore(Path(base_dir) / "vmu_cards.json")

    def get_console_bios_dir(self, console):
        return self.base_dir / "roms" / str(console) / "bios"


class ADreamcastGamesOwnCardTests(unittest.TestCase):
    """Issue 1213: the runtime copies the shared card in and learns the game's."""

    def setUp(self):
        self._dir = TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.base = Path(self._dir.name)
        self.config = _DreamcastConfig(self.base)
        self.manager = RuntimeManager(self.base, self.config, sleep=_RecordingSleep())
        self.games = self.base / "roms" / "DC"
        self.games.mkdir(parents=True)
        self.rom = self.games / "Crazy Taxi.chd"
        self.rom.write_bytes(b"disc")
        self.shared = self.games / "bios" / "dc" / "vmu_save_A1.bin"
        self.shared.parent.mkdir(parents=True)
        self.shared.write_bytes(b"\x07" * 1024)

    def _flycast_launch(self, *args, **kwargs):
        # What Flycast does at load: the legacy card becomes the id's.
        legacy = self.games / "Crazy Taxi.A1.bin"
        (self.games / "MK-51035.A1.bin").write_bytes(legacy.read_bytes())
        legacy.unlink()
        return _FakeProcess(), None

    def test_a_session_carries_the_shared_saves_and_learns_the_card(self):
        self.manager.retroarch_launcher.launch_process = self._flycast_launch
        with mock.patch("openemux.core.runtime_manager.window_title.start"):
            ok, error = self.manager.launch(str(self.rom), "DC")
        self.assertTrue(ok, error)
        self.manager.active_process.exit_code = 0
        self.manager.poll_active()
        self.assertEqual(self.config.vmu_cards.card_name(self.rom), "MK-51035.A1.bin")
        self.assertEqual((self.games / "MK-51035.A1.bin").read_bytes(), b"\x07" * 1024)
        self.assertIsNone(self.manager._vmu_session)

    def test_a_launch_that_never_starts_takes_its_copy_back(self):
        self.manager.retroarch_launcher.launch_process = lambda *a, **k: (None, "no core")
        ok, _error = self.manager.launch(str(self.rom), "DC")
        self.assertFalse(ok)
        self.assertFalse((self.games / "Crazy Taxi.A1.bin").exists())
        self.assertFalse(self.config.vmu_cards.seeded(self.rom))

    def test_other_consoles_and_configs_without_the_store_are_left_alone(self):
        self.assertIsNone(self.manager._prepare_vmu(str(self.rom), "PS"))
        self.assertIsNone(self.manager._prepare_vmu("", "DC"))
        plain, _config = _manager(self.base)
        self.assertIsNone(plain._prepare_vmu(str(self.rom), "DC"))
        plain._vmu_session = object()
        plain._settle_vmu()
        self.assertIsNone(plain._vmu_session)


class TheSaveStateHotkeysTests(unittest.TestCase):
    def test_loading_the_active_slot_goes_over_the_command_channel(self):
        with TemporaryDirectory() as tmp_dir:
            manager, _config = _manager(tmp_dir)
            client = _FakeClient()
            manager._command_client_cache = client
            manager.active_process = _FakeProcess()

            manager.load_state()

        self.assertEqual(client.sent, ["LOAD_STATE"])


class WhatTheHotApplySnapshotAnswersTests(unittest.TestCase):
    def test_without_a_marker_there_is_nothing_to_wait_for_or_discard(self):
        with TemporaryDirectory() as tmp_dir:
            manager, _config = _manager(tmp_dir)
            self.assertFalse(manager.snapshot_ready(None))
            self.assertFalse(manager.discard_snapshot(None))

    def test_loading_a_slot_leaves_the_hotkeys_where_they_were(self):
        with TemporaryDirectory() as tmp_dir:
            manager, _config = _manager(tmp_dir)
            client = _FakeClient()
            manager._command_client_cache = client
            manager.active_process = _FakeProcess()

            manager.load_state_slot(9)

        self.assertIn("LOAD_STATE_SLOT 9", client.sent)


if __name__ == "__main__":
    unittest.main()


class ASharedCoreCatalogTests(unittest.TestCase):
    """The window's catalog is the launcher's (issue 908)."""

    def test_the_catalog_handed_in_is_the_launchers(self):
        from openemux.core.cores import CoreCatalog

        with TemporaryDirectory() as tmp_dir:
            catalog = CoreCatalog(core_dirs=[Path(tmp_dir)])
            config = _DummyConfig(tmp_dir)
            manager = RuntimeManager(tmp_dir, config, sleep=_RecordingSleep(), core_catalog=catalog)
        self.assertIs(manager.retroarch_launcher.core_catalog, catalog)

    def test_without_one_the_launcher_makes_its_own(self):
        with TemporaryDirectory() as tmp_dir:
            manager, _config = _manager(tmp_dir)
        self.assertIsNotNone(manager.retroarch_launcher.core_catalog)


class RomPatchSessionTests(unittest.TestCase):
    """A ROM patch's base travels with every launch of it (issue 1169)."""

    PATCH = {"format": "bps", "base": "/roms/SFC/Game.sfc", "base_name": "Game"}

    def _manager(self, tmp_dir, clock):
        manager = RuntimeManager(tmp_dir, _DummyConfig(tmp_dir), sleep=_RecordingSleep(), clock=clock)
        manager.retroarch_launcher.launches_an_appimage = lambda: True
        calls = []

        def _launch(rom_path, console, **kwargs):
            calls.append((rom_path, kwargs.get("patch"), kwargs.get("force_extract")))
            proc = _FakeProcess()
            proc._openemux_log_path = str(Path(tmp_dir) / "launch.log")
            return proc, None

        manager.retroarch_launcher.launch_process = _launch
        return manager, calls

    def test_the_patch_reaches_the_launcher_the_retry_and_a_relaunch(self):
        with TemporaryDirectory() as tmp_dir:
            clock = _Clock()
            manager, calls = self._manager(tmp_dir, clock)
            (Path(tmp_dir) / "launch.log").write_text("dlopen(): error loading libfuse.so.2\n", encoding="utf-8")
            manager.launch("/roms/SFC/Hack.bps", "SFC", patch=self.PATCH)
            self.assertEqual(manager.active_rom["patch"], self.PATCH)
            clock.advance(0.4)
            manager.active_process.exit_code = 1
            manager.poll_active()
            manager.relaunch_rom(dict(manager.active_rom))
        self.assertEqual(calls[0], ("/roms/SFC/Hack.bps", self.PATCH, False))
        self.assertEqual(calls[1], ("/roms/SFC/Hack.bps", self.PATCH, True))

    def test_a_rom_launches_without_one(self):
        with TemporaryDirectory() as tmp_dir:
            manager, calls = self._manager(tmp_dir, _Clock())
            manager.launch("/roms/SFC/Game.sfc", "SFC")
            self.assertNotIn("patch", manager.active_rom)
        self.assertEqual(calls, [("/roms/SFC/Game.sfc", None, False)])

    def test_the_end_of_a_patched_game_clears_its_launch_files(self):
        with TemporaryDirectory() as tmp_dir:
            manager, _calls = self._manager(tmp_dir, _Clock())
            folder = Path(tmp_dir) / "runtime" / "patched"
            folder.mkdir(parents=True)
            (folder / "Hack.bps.sfc").write_bytes(b"x")
            manager.launch("/roms/SFC/Hack.bps", "SFC", patch=self.PATCH)
            manager._clear_active()
            self.assertEqual(list(folder.iterdir()), [])
            (folder / "Other.bps.sfc").write_bytes(b"x")
            manager.launch("/roms/SFC/Game.sfc", "SFC")
            manager._clear_active()
            self.assertEqual([path.name for path in folder.iterdir()], ["Other.bps.sfc"])
