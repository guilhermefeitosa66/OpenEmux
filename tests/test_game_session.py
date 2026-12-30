"""Everything about a game between the click and the exit toast.

`ui/game_session.py` sat at 24%: it is several responsibilities that only make
sense together -- launch, the relaunch dance, the input hot-apply and the
runtime poll -- and they run on timers against a live RetroArch, so nothing
here ever ran in the suite. (The wrapper window that used to be one of them
went with issue #469.)

The runtime manager is a recorder, so no process is started. The timers are
driven by hand: `GLib.timeout_add` is replaced with a queue the test steps
through, which is what makes the relaunch dance (issue #129) assertable
instead of a five-second wait.
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.window_harness import WindowCase

from openemux.core.retroarch_log import ARCADE_MISSING, ARCADE_UNKNOWN, ArcadeSetProblem

if HAVE_DISPLAY:
    from openemux.core.systems import get_system_display_name
    from openemux.ui import game_session as session_module
    from openemux.ui.game_session import (
        AUTO_SAVE_RELAUNCH_MAX_POLLS,
        RELAUNCH_MAX_POLLS,
        SNAPSHOT_MAX_POLLS,
    )


class _Runtime:
    """The runtime manager, reduced to what a session asks of it."""

    def __init__(self):
        self.launched = []
        self.launch_result = (True, None)
        self.running = False
        self.launch_notice = None
        self.active_rom = {"name": "Chrono Trigger", "console": "SFC"}
        self.relaunch_result = (self.active_rom, None)
        self.relaunch_rom_result = (True, None)
        self.snapshot = {"slot": 99}
        self.snapshot_is_ready = True
        self.loaded_slots = []
        self.discarded = []
        self.poll_result = None
        self.load_state_calls = 0
        self.relaunched = []

        self.stopped = 0
        self.checked_bios = None
        #: What RetroArch said about the entry state (issue 1215).
        self.entry_result = None
        self.launch_kwargs = []
        #: The carry by the automatic state (issue 1530): off unless a test
        #: turns it on.
        self.carries_auto = False
        self.auto_marker = {"auto": True, "states_dir": "/states/WII", "rom_path": "/roms/WII/Game.iso"}
        self.auto_ready = True
        self.released = []

    def launch(self, path, console, state_slot=None, resume=True, check_bios=True, **kwargs):
        self.launched.append((path, console, state_slot))
        self.launch_kwargs.append(kwargs)
        self.resumed = resume
        self.checked_bios = check_bios
        return self.launch_result

    def entry_state_result(self):
        return self.entry_result

    def stop_active(self, block=False):
        self.stopped += 1
        return True, None

    def is_running(self):
        return self.running

    def relaunch_active(self):
        return self.relaunch_result

    def relaunch_rom(self, rom):
        self.relaunched.append(rom)
        return self.relaunch_rom_result

    def snapshot_active(self):
        return self.snapshot

    def snapshot_ready(self, _marker):
        return self.snapshot_is_ready

    def load_state_slot(self, slot):
        self.loaded_slots.append(slot)

    def load_state(self):
        self.load_state_calls += 1

    def discard_snapshot(self, marker):
        self.discarded.append(marker)

    def carries_by_auto_state(self):
        return self.carries_auto

    def auto_state_snapshot(self):
        return self.auto_marker

    def auto_snapshot_ready(self, _marker):
        return self.auto_ready

    def release_auto_state(self, info):
        self.released.append(info)

    def poll_active(self, retry=True):
        return self.poll_result


class _Timers:
    """Stands in for GLib's timers so a dance can be stepped through."""

    def __init__(self):
        self.pending = []

    def add(self, _interval, callback, *args):
        self.pending.append((callback, args))
        return len(self.pending)

    def step(self, times=1):
        """Fire the queued callbacks; a callback asking to repeat is requeued."""
        for _ in range(times):
            if not self.pending:
                return
            callback, args = self.pending.pop(0)
            if callback(*args):
                self.pending.append((callback, args))

    def drain(self, limit=200):
        while self.pending and limit:
            limit -= 1
            self.step()


class _Worker:
    """Stands in for the launch worker: runs at once, or when the test says.

    Only the session's own seam is replaced -- patching ``threading.Thread``
    itself would also catch the cover pool's workers, which then run their
    loop inline and wait forever on an empty queue.
    """

    deferred = None  # a list while a test wants to step the worker itself

    @classmethod
    def run(cls, target):
        if cls.deferred is not None:
            cls.deferred.append(target)
        else:
            target()


class _SessionCase(WindowCase):
    def setUp(self):
        super().setUp()
        self.runtime = _Runtime()
        self.win.runtime_manager = self.runtime
        self.session = self.win.game
        self.timers = _Timers()
        for name in ("timeout_add", "timeout_add_seconds"):
            patcher = mock.patch.object(
                session_module.GLib, name, self.timers.add
            )
            patcher.start()
            self.addCleanup(patcher.stop)
        # The launch runs on a worker and reports back on the idle loop
        # (issue 904); both are stepped by hand here.
        _Worker.deferred = None
        for patcher in (
            mock.patch.object(session_module, "_run_in_worker", _Worker.run),
            # On the session module only: GLib is one object for the whole
            # process, and the library's own idles (a page filling in
            # slices, issue 1474) run on the real loop.
            mock.patch.object(
                session_module, "GLib", _SessionGLib(session_module.GLib, lambda cb, *args: cb(*args))
            ),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        # The BIOS check reads the real launcher, which the fake runtime lacks.
        self.missing_bios = []
        bios_patch = mock.patch.object(
            self.win, "missing_bios_for_console", side_effect=lambda _console: list(self.missing_bios)
        )
        bios_patch.start()
        self.addCleanup(bios_patch.stop)
        # So does the core check (issue 909): "ready" unless a test says otherwise.
        self.core_state = "ready"
        self.core_calls = []

        def _prepare(console, on_progress=None, cancel_event=None, rom_path=None):
            self.core_calls.append((console, on_progress, cancel_event))
            return self.core_state

        core_patch = mock.patch.object(self.win, "prepare_console_core", side_effect=_prepare)
        core_patch.start()
        self.addCleanup(core_patch.stop)

    def defer_worker(self):
        """Hold the launch worker until :meth:`run_worker`."""
        _Worker.deferred = []
        self.addCleanup(setattr, _Worker, "deferred", None)

    def run_worker(self):
        pending, _Worker.deferred = _Worker.deferred, []
        for target in pending:
            target()


class _SessionGLib:
    """GLib as the session module sees it, with its idles run on the spot."""

    def __init__(self, real, idle_add):
        self._real = real
        self.idle_add = idle_add

    def __getattr__(self, name):
        return getattr(self._real, name)


@needs_display
class LaunchingTests(_SessionCase):
    def test_a_launch_records_the_play_and_says_it_is_running(self):
        rom = self.rom()
        self.session.launch(rom)
        self.assertEqual(self.runtime.launched[0][:2], (rom["path"], rom["console"]))
        self.assertEqual(self.win.play_history.play_count(rom["path"]), 1)
        self.assertIn(
            self.said(
                "toast.running",
                name=rom["name"],
                console=get_system_display_name(rom["console"]),
            ),
            self.toasts,
        )

    def test_a_launch_resumes_unless_told_to_start_fresh(self):
        # Issue 910: "Start fresh" is the one launch that skips the auto state.
        rom = self.rom()
        self.session.launch(rom)
        self.assertTrue(self.runtime.resumed)
        self.session.launch(rom, resume=False)
        self.assertFalse(self.runtime.resumed)

    def test_a_launch_flushes_a_setting_still_waiting_for_its_write(self):
        # Issue 905: a session that ends with the app would lose the last
        # half second of settings otherwise.
        self.config.set_zoom(1.5)
        self.assertTrue(self.config.has_pending_save())
        self.session.launch(self.rom())
        self.assertFalse(self.config.has_pending_save())

    def test_a_refused_launch_says_why_and_records_nothing(self):
        self.runtime.launch_result = (False, "toast.launch_busy")
        rom = self.rom()
        self.session.launch(rom)
        self.assertEqual(self.win.play_history.play_count(rom["path"]), 0)
        self.assertEqual(self.toasts, [self.said("toast.launch_busy")])

    def test_a_refused_launch_is_logged_as_well_as_toasted(self):
        # The toast is gone in five seconds; a bug report is built from the
        # log, and it must show what the user saw (issue #461).
        self.runtime.launch_result = (False, "toast.launch_busy")
        rom = self.rom()
        with self.assertLogs("openemux.ui.game_session", "ERROR") as logs:
            self.session.launch(rom)
        self.assertIn("toast.launch_busy", logs.output[-1])
        self.assertIn(rom["name"], logs.output[-1])

    def test_a_launch_that_raises_is_reported_rather_than_swallowed(self):
        # Issue #226: a click handler is where an exception goes to die
        # quietly -- PyGObject prints the traceback and the button does
        # nothing.
        self.runtime.launch = mock.Mock(side_effect=RuntimeError("no core"))
        self.session.launch(self.rom())
        self.assertEqual(
            self.toasts, [self.said("toast.launch_failed", error="no core")]
        )

    def test_a_launch_that_worked_but_lost_a_shader_says_so_too(self):
        # Issue #366: the game runs and nothing looks wrong on screen.
        self.runtime.launch_notice = ("toast.shader.unavailable", {"shader": "crt"})
        self.session.launch(self.rom())
        self.assertIn(
            self.said("toast.shader.unavailable", shader="crt"), self.toasts
        )

    def test_a_launch_with_nothing_to_report_says_only_that_it_is_running(self):
        self.session.launch(self.rom())
        self.assertEqual(len(self.toasts), 1)


@needs_display
class TheWorkerSeamTests(unittest.TestCase):
    def test_the_real_seam_runs_the_target_on_another_thread(self):
        import threading

        done = threading.Event()
        names = []

        def _target():
            names.append(threading.current_thread().name)
            done.set()

        with mock.patch.object(session_module, "_run_in_worker", wraps=session_module._run_in_worker):
            session_module._run_in_worker(_target)
        self.assertTrue(done.wait(5))
        self.assertEqual(names, ["openemux-launch"])


@needs_display
class TheStartingStateTests(_SessionCase):
    """Issue 904: the click answers at once; the process comes up on a worker."""

    def test_the_card_starts_and_the_banner_offers_stop_until_the_process_is_up(self):
        rom = self.rom()
        self.defer_worker()
        with mock.patch.object(self.win, "set_rom_launching") as launching:
            self.session.launch(rom)
            self.assertEqual(launching.call_args_list, [mock.call(rom, True)])
            self.assertEqual(self.runtime.launched, [])
            self.assertEqual(len(self.win.tasks), 1)
            self.assertEqual(
                self.win.tasks.banner.get_title(), self.said("banner.starting", name=rom["name"])
            )
            self.assertEqual(self.win.tasks.banner.get_button_label(), self.said("banner.stop"))
            self.run_worker()
            self.assertEqual(launching.call_args_list[-1], mock.call(rom, False))
        self.assertEqual(self.runtime.launched[0][:2], (rom["path"], rom["console"]))
        self.assertEqual(
            self.win.tasks.banner.get_title(), self.said("banner.playing", name=rom["name"])
        )

    def test_a_second_click_while_one_is_starting_is_ignored(self):
        rom = self.rom()
        self.defer_worker()
        self.session.launch(rom)
        self.session.launch(rom)
        self.session.launch_at_state(rom, 2)
        self.run_worker()
        self.assertEqual(len(self.runtime.launched), 1)

    def test_stop_pressed_while_starting_stops_the_game_once_it_is_up(self):
        self.defer_worker()
        self.session.launch(self.rom())
        self.win.tasks.banner.emit("button-clicked")
        self.assertEqual(self.runtime.stopped, 0)
        self.run_worker()
        self.assertEqual(self.runtime.stopped, 1)

    def test_stop_on_a_running_game_quits_it(self):
        self.session.launch(self.rom())
        self.runtime.running = True
        self.session.stop()
        self.assertEqual(self.runtime.stopped, 1)

    def test_a_failed_launch_clears_the_card_and_the_banner(self):
        self.runtime.launch_result = (False, "toast.launch_busy")
        rom = self.rom()
        with mock.patch.object(self.win, "set_rom_launching") as launching:
            self.session.launch(rom)
        self.assertEqual(launching.call_args_list[-1], mock.call(rom, False))
        self.assertEqual(len(self.win.tasks), 0)

    def test_the_banner_goes_when_the_game_ends(self):
        rom = self.rom()
        self.session.launch(rom)
        self.assertEqual(len(self.win.tasks), 1)
        self.runtime.poll_result = {"rom": rom, "exit_code": 0, "ran_for": 70.0}
        self.session.poll()
        self.assertEqual(len(self.win.tasks), 0)

    def test_a_real_session_makes_the_game_playing(self):
        # Issue 1171: the first session of a minute or more, not a launch that died.
        rom = self.rom()
        self.session.launch(rom)
        self.runtime.poll_result = {"rom": rom, "exit_code": 0, "ran_for": 70.0}
        self.session.poll()
        self.assertEqual(self.win.game_metadata.value(rom["path"], "status"), "playing")
        other = self.rom(index=1)
        self.session.launch(other)
        self.runtime.poll_result = {"rom": other, "exit_code": 0, "ran_for": 20.0}
        self.session.poll()
        self.assertEqual(self.win.game_metadata.value(other["path"], "status"), "")

    def test_the_real_card_shows_the_state(self):
        grid = self.show_with_cards("SFC")
        entry = grid.entries()[0]
        card = grid.card_for(entry)
        self.defer_worker()
        self.session.launch(entry.rom)
        self.assertTrue(card.launching)
        self.run_worker()
        self.assertFalse(card.launching)
        self.assertFalse(grid.set_rom_launching({"path": "/nowhere.sfc"}, True))


@needs_display
class ACoreFetchedOnLaunchTests(_SessionCase):
    """Issue 909: a console whose core never arrived gets it when a game is launched."""

    def test_the_core_is_prepared_before_the_launch(self):
        rom = self.rom()
        self.session.launch(rom)
        self.assertEqual(self.core_calls[0][0], rom["console"])
        self.assertEqual(self.runtime.launched[0][:2], (rom["path"], rom["console"]))

    def test_the_download_progress_shows_on_the_banner(self):
        rom = self.rom()
        self.defer_worker()
        self.session.launch(rom)
        self.run_worker()
        _console, on_progress, _event = self.core_calls[0]
        on_progress({"current": 1, "total": 3})
        self.assertEqual(
            self.win.tasks.banner.get_title(),
            self.said("banner.preparing", console=get_system_display_name(rom["console"])) + " (1/3)",
        )

    def test_a_failed_download_says_so_and_launches_nothing(self):
        self.core_state = "failed"
        rom = self.rom()
        self.session.launch(rom)
        self.assertEqual(self.runtime.launched, [])
        self.assertIn(
            self.said("toast.core_download_failed", console=get_system_display_name(rom["console"])),
            self.toasts,
        )
        self.assertEqual(len(self.win.tasks), 0)

    def test_an_optional_core_that_fails_says_which_core(self):
        # Issue 1025: the game's chosen PokeDaisy core could not be fetched,
        # or failed its checksum; the game does not start on another core.
        rom = self.rom()
        core = "pokedaisy_gba_libretro.so"
        self.win.config_manager.set_rom_core(rom["path"], core)
        name = self.win.core_catalog.display_name_for(core)
        for state, key in (("failed", "toast.extra_core.failed"), ("mismatch", "toast.extra_core.mismatch")):
            self.toasts.clear()
            self.core_state = state
            self.session.launch(rom)
            self.assertEqual(self.runtime.launched, [])
            self.assertIn(self.said(key, core=name), self.toasts)

    def test_stop_while_the_core_downloads_cancels_quietly(self):
        rom = self.rom()
        self.defer_worker()
        self.session.launch(rom)
        self.win.tasks.banner.emit("button-clicked")
        self.assertTrue(self.session._cancel_event.is_set())
        self.core_state = "cancelled"
        self.run_worker()
        self.assertEqual(self.runtime.launched, [])
        self.assertEqual(self.toasts, [])
        self.assertEqual(len(self.win.tasks), 0)
        self.assertIsNone(self.session._launching)


@needs_display
class TheBiosDialogTests(_SessionCase):
    """Issue 904: the missing files by name, and the page that takes them."""

    def _ask(self, rom):
        self.missing_bios = ["scph5501.bin", "scph5502.bin"]
        with self.caught_dialog() as caught:
            self.session.launch(rom)
        self.assertEqual(self.runtime.launched, [])
        self.assertEqual(len(caught), 1)
        return caught[0]

    def test_the_dialog_names_the_files_and_the_console(self):
        rom = self.rom()
        dialog = self._ask(rom)
        self.assertEqual(
            dialog.get_heading(),
            self.said("bios.dialog.heading", console=get_system_display_name(rom["console"])),
        )
        self.assertIn("scph5501.bin, scph5502.bin", dialog.get_body())

    def test_open_takes_the_user_to_the_console_on_the_bios_page(self):
        rom = self.rom()
        dialog = self._ask(rom)
        with mock.patch.object(self.win, "open_bios_settings") as open_bios:
            dialog.emit("response", "open")
        open_bios.assert_called_once_with(rom["console"])
        self.assertEqual(self.runtime.launched, [])

    def test_launch_anyway_skips_the_check_at_the_launcher(self):
        rom = self.rom()
        dialog = self._ask(rom)
        dialog.emit("response", "launch")
        self.assertEqual(self.runtime.launched[0][:2], (rom["path"], rom["console"]))
        self.assertFalse(self.runtime.checked_bios)

    def test_cancel_launches_nothing(self):
        dialog = self._ask(self.rom())
        dialog.emit("response", "cancel")
        self.assertEqual(self.runtime.launched, [])

    def test_a_console_with_its_files_gets_no_dialog(self):
        with self.caught_dialog() as caught:
            self.session.launch(self.rom())
        self.assertEqual(caught, [])
        self.assertTrue(self.runtime.checked_bios)


@needs_display
class TheOptInCoreDialogTests(_SessionCase):
    """Issue 1142: FinalBurn Neo is never fetched unasked; the launch says where it is."""

    def _ask(self):
        self.core_state = "opt_in"
        rom = dict(self.rom(), console="ARCADE")
        with self.caught_dialog() as caught:
            self.session.launch(rom)
        self.assertEqual(self.runtime.launched, [])
        self.assertEqual(self.toasts, [])
        self.assertEqual(len(caught), 1)
        return caught[0]

    def test_the_dialog_names_the_core_and_its_license(self):
        dialog = self._ask()
        self.assertEqual(dialog.get_heading(), self.said("opt_in_core.dialog.heading", core="FinalBurn Neo"))
        self.assertEqual(
            dialog.get_body(),
            self.said("opt_in_core.dialog.body", console="Arcade", core="FinalBurn Neo"),
        )

    def test_open_takes_the_user_to_the_cores_page(self):
        dialog = self._ask()
        with mock.patch.object(self.win, "open_cores_settings") as open_cores:
            dialog.emit("response", "open")
        open_cores.assert_called_once_with()

    def test_cancel_does_nothing(self):
        dialog = self._ask()
        with mock.patch.object(self.win, "open_cores_settings") as open_cores:
            dialog.emit("response", "cancel")
        open_cores.assert_not_called()
        self.assertEqual(self.runtime.launched, [])


@needs_display
class LaunchingAtASaveStateTests(_SessionCase):
    def test_the_slot_is_seeded_and_the_state_loaded_once_the_game_is_up(self):
        rom = self.rom()
        self.session.launch_at_state(rom, 3)
        self.assertEqual(self.runtime.launched[0][2], 3)
        self.assertIn(
            self.said("states.toast.launching", name=rom["name"], slot=3), self.toasts
        )
        self.runtime.running = True
        self.timers.drain()
        self.assertEqual(self.runtime.loaded_slots, [3])

    def test_a_game_that_never_came_up_is_sent_no_state(self):
        self.session.launch_at_state(self.rom(), 3)
        self.runtime.running = False
        self.timers.drain()
        self.assertEqual(self.runtime.loaded_slots, [])

    def test_a_refused_launch_says_why_and_loads_nothing(self):
        self.runtime.launch_result = (False, "toast.launch_busy")
        self.session.launch_at_state(self.rom(), 3)
        self.assertEqual(self.toasts, [self.said("toast.launch_busy")])

    def test_a_refused_launch_with_no_reason_says_nothing(self):
        self.runtime.launch_result = (False, None)
        self.session.launch_at_state(self.rom(), 3)
        self.assertEqual(self.toasts, [])


@needs_display
class TheRelaunchDanceTests(_SessionCase):
    """Issue #129: only a fresh process re-reads the runtime override."""

    def test_a_relaunch_waits_for_the_old_process_then_starts_the_new_one(self):
        self.runtime.running = True
        self.assertTrue(self.session.relaunch())
        self.assertIn(self.said("toast.relaunching"), self.toasts)
        self.assertTrue(self.session._relaunch_in_flight)
        self.timers.step()
        self.assertTrue(self.session._relaunch_in_flight)
        self.runtime.running = False
        self.timers.step()
        self.assertFalse(self.session._relaunch_in_flight)
        self.assertEqual(self.runtime.relaunched, [self.runtime.active_rom])

    def test_a_relaunch_the_runtime_refuses_is_reported(self):
        self.runtime.relaunch_result = (None, "nothing is running")
        self.assertFalse(self.session.relaunch())
        self.assertEqual(self.toasts, ["nothing is running"])

    def test_a_refusal_with_no_reason_says_nothing(self):
        self.runtime.relaunch_result = (None, None)
        self.assertFalse(self.session.relaunch())
        self.assertEqual(self.toasts, [])

    def test_a_game_that_will_not_stop_gives_up_and_says_so(self):
        # The budget has to outlast the stop escalation -- QUIT, SIGTERM,
        # SIGKILL -- or a RetroArch ignoring QUIT is declared un-relaunchable
        # while it is still being killed.
        self.runtime.running = True
        self.session.relaunch()
        self.timers.step(RELAUNCH_MAX_POLLS)
        self.assertIn(self.said("toast.relaunch_failed"), self.toasts)
        self.assertFalse(self.session._relaunch_in_flight)

    def test_a_relaunch_that_will_not_start_reports_the_error(self):
        self.runtime.relaunch_rom_result = (False, "core is gone")
        self.session.relaunch()
        self.timers.step()
        self.assertIn("core is gone", self.toasts)

    def test_a_carried_snapshot_is_loaded_back_and_then_thrown_away(self):
        marker = {"slot": 99}
        self.session.relaunch(resume_marker=marker)
        self.timers.step()
        self.runtime.running = True
        self.timers.step()
        self.assertEqual(self.runtime.loaded_slots, [99])
        self.timers.step()
        self.assertEqual(self.runtime.discarded, [marker])

    def test_a_snapshot_is_not_loaded_into_a_game_that_never_came_up(self):
        self.session.relaunch(resume_marker={"slot": 99})
        self.timers.step()
        self.runtime.running = False
        self.timers.drain()
        self.assertEqual(self.runtime.loaded_slots, [])


@needs_display
class ApplyingARemapMidGameTests(_SessionCase):
    def test_nothing_is_applied_while_no_game_is_running(self):
        self.runtime.running = False
        self.assertFalse(self.session.apply_input_changes())

    def test_a_core_that_cannot_save_states_is_not_relaunched(self):
        # Losing the game to apply a binding is worse than the binding
        # waiting for the next launch.
        self.runtime.running = True
        self.runtime.snapshot_active = lambda: None
        self.assertFalse(self.session.apply_input_changes())
        self.assertEqual(self.toasts, [self.said("toast.input_apply.no_state")])

    def test_the_snapshot_is_waited_for_and_then_carried_across(self):
        self.runtime.running = True
        self.runtime.snapshot_is_ready = False
        self.assertTrue(self.session.apply_input_changes())
        self.assertIn(self.said("toast.input_apply.saving"), self.toasts)
        self.timers.step()
        self.runtime.snapshot_is_ready = True
        with mock.patch.object(self.session, "relaunch") as relaunch:
            self.timers.step()
        relaunch.assert_called_once_with(resume_marker=self.runtime.snapshot, fullscreen=None)

    def test_a_game_that_quits_mid_apply_is_left_alone(self):
        self.runtime.running = True
        self.runtime.snapshot_is_ready = False
        self.session.apply_input_changes()
        self.runtime.running = False
        with mock.patch.object(self.session, "relaunch") as relaunch:
            self.timers.drain()
        relaunch.assert_not_called()

    def test_a_snapshot_that_never_lands_times_out_rather_than_relaunching(self):
        self.runtime.running = True
        self.runtime.snapshot_is_ready = False
        self.session.apply_input_changes()
        with mock.patch.object(self.session, "relaunch") as relaunch:
            self.timers.step(SNAPSHOT_MAX_POLLS)
        relaunch.assert_not_called()
        self.assertIn(self.said("toast.input_apply.no_state"), self.toasts)


class _Launcher:
    """The launcher, reduced to the window mode of the next launch."""

    def __init__(self):
        self.next_fullscreen = None
        self.next_auto_load = False


class _GraphicsStore:
    """The core options store, reduced to what a launch of the game writes."""

    def __init__(self, chosen):
        self.chosen = chosen
        self.asked = []

    def effective(self, rom_path, console, core_filename):
        self.asked.append((rom_path, console, core_filename))
        return dict(self.chosen)


@needs_display
class AFullscreenToggleTests(_SessionCase):
    """Issue 1530: the toggle rebuilds the context, and Dolphin loses its graphics."""

    def setUp(self):
        super().setUp()
        handle, path = tempfile.mkstemp(suffix=".log")
        os.close(handle)
        self.log = Path(path)
        self.addCleanup(self.log.unlink)
        self.proc = mock.Mock(_openemux_log_path=str(self.log), _openemux_core_path="/cores/dolphin_libretro.so")
        self.runtime.active_process = self.proc
        self.runtime.active_rom = {"path": "/roms/WII/Game.iso", "console": "WII"}
        self.runtime.running = True
        self.runtime.retroarch_launcher = _Launcher()
        self.store = _GraphicsStore({"dolphin_efb_scale": "5"})
        patcher = mock.patch.object(self.win.config_manager, "core_options", self.store, create=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        hardcore = mock.patch.object(session_module.retroachievements, "hardcore_in_effect", return_value=False)
        self.hardcore = hardcore.start()
        self.addCleanup(hardcore.stop)
        self.write("[INFO] [Environ] SET_HW_RENDER, context type: glcore.", "[INFO] [Video] Set video size to: 1280x720.")

    def write(self, *lines):
        with open(self.log, "a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")

    def toggle(self):
        self.write("[INFO] [Video] Set video size to: fullscreen.")

    def poll_with_apply(self, result=True):
        with mock.patch.object(self.session, "apply_input_changes", return_value=result) as apply:
            self.session.poll()
        return apply

    def test_the_start_of_the_game_relaunches_nothing(self):
        apply = self.poll_with_apply()
        apply.assert_not_called()

    def applied(self, apply):
        apply.assert_called_once()
        kwargs = apply.call_args.kwargs
        self.assertEqual(kwargs["saving_key"], "graphics.fullscreen_restart")
        return kwargs

    def test_a_toggle_relaunches_the_game_in_the_new_mode(self):
        self.poll_with_apply()
        self.toggle()
        kwargs = self.applied(self.poll_with_apply())
        self.assertIs(kwargs["fullscreen"](), True)
        self.assertEqual(self.store.asked, [("/roms/WII/Game.iso", "WII", "dolphin_libretro.so")])
        # Asked once while the relaunch is on its way...
        self.write("[INFO] [Video] Set video size to: 1280x720.")
        self.poll_with_apply().assert_not_called()
        # ...but the mode it comes back in is the last one the player chose.
        self.assertIs(kwargs["fullscreen"](), False)

    def test_the_last_lines_of_the_old_log_still_count(self):
        self.poll_with_apply()
        self.toggle()
        kwargs = self.applied(self.poll_with_apply())
        self.write("[INFO] [Video] Set video size to: 1280x720.")
        # Not polled before the process went: read when the mode is asked.
        self.assertIs(kwargs["fullscreen"](), False)

    def test_the_relaunched_process_is_watched_on_its_own(self):
        self.poll_with_apply()
        self.toggle()
        self.poll_with_apply()
        # The new process has a log of its own, started fullscreen.
        self.log.write_text("[INFO] [Environ] SET_HW_RENDER, context type: glcore.\n")
        self.toggle()
        self.proc = mock.Mock(_openemux_log_path=str(self.log), _openemux_core_path="/cores/dolphin_libretro.so")
        self.runtime.active_process = self.proc
        self.poll_with_apply().assert_not_called()
        self.write("[INFO] [Video] Set video size to: 1280x720.")
        self.assertIs(self.applied(self.poll_with_apply())["fullscreen"](), False)

    def test_a_relaunch_given_up_leaves_the_next_toggle_to_try(self):
        self.poll_with_apply()
        self.toggle()
        self.applied(self.poll_with_apply())["on_abandoned"]()
        self.write("[INFO] [Video] Set video size to: 1280x720.")
        self.poll_with_apply().assert_called_once()

    def test_nothing_is_relaunched_where_there_is_nothing_to_lose_or_no_way_back(self):
        cases = {
            "the core's defaults": lambda: setattr(self.store, "chosen", {"dolphin_efb_scale": "1"}),
            "a software core": lambda: self.log.write_text("[INFO] [Video] Set video size to: 1280x720.\n"),
            "no store": lambda: setattr(self.win.config_manager, "core_options", None),
            "no core": lambda: setattr(self.proc, "_openemux_core_path", None),
            "a session": lambda: setattr(self.runtime, "active_netplay", object()),
            "a starting point": lambda: setattr(self.session, "_starting_point", object()),
            "hardcore": lambda: setattr(self.hardcore, "return_value", True),
        }
        for name, arrange in cases.items():
            with self.subTest(name):
                self.session._video_watch = None
                self.session._starting_point = None
                self.runtime.active_netplay = None
                self.store.chosen = {"dolphin_efb_scale": "5"}
                self.win.config_manager.core_options = self.store
                self.proc._openemux_core_path = "/cores/dolphin_libretro.so"
                self.hardcore.return_value = False
                self.log.write_text(
                    "[INFO] [Environ] SET_HW_RENDER, context type: glcore.\n"
                    "[INFO] [Video] Set video size to: 1280x720.\n"
                )
                arrange()
                self.poll_with_apply()
                self.toggle()
                self.poll_with_apply().assert_not_called()

    def test_nothing_is_watched_mid_relaunch_or_with_no_game(self):
        self.poll_with_apply()
        self.toggle()
        self.session._relaunch_in_flight = True
        self.poll_with_apply().assert_not_called()
        self.runtime.active_process = None
        self.poll_with_apply()
        self.assertIsNone(self.session._video_watch)

    def test_the_relaunch_comes_back_in_that_mode_and_then_forgets_it(self):
        launcher = self.runtime.retroarch_launcher
        seen = []
        real = self.runtime.relaunch_rom

        def _relaunch_rom(rom):
            seen.append(launcher.next_fullscreen)
            return real(rom)

        self.runtime.relaunch_rom = _relaunch_rom
        self.runtime.running = False
        self.session.relaunch(fullscreen=True)
        self.timers.step()
        self.assertEqual(seen, [True])
        self.assertIsNone(launcher.next_fullscreen)

    def test_the_mode_is_forgotten_even_when_the_launch_raises(self):
        launcher = self.runtime.retroarch_launcher
        self.runtime.relaunch_rom = mock.Mock(side_effect=RuntimeError("boom"))
        self.runtime.running = False
        self.session.relaunch(fullscreen=False)
        with self.assertRaises(RuntimeError):
            self.timers.step()
        self.assertIsNone(launcher.next_fullscreen)

    def test_the_relaunch_asks_a_callable_for_the_mode_once_the_game_is_gone(self):
        launcher = self.runtime.retroarch_launcher
        seen = []
        real = self.runtime.relaunch_rom
        self.runtime.relaunch_rom = lambda rom: (seen.append(launcher.next_fullscreen), real(rom))[1]
        self.runtime.running = False
        self.session.relaunch(fullscreen=lambda: False)
        self.timers.step()
        self.assertEqual(seen, [False])

    def test_a_given_up_apply_says_nothing_about_changes(self):
        # The player changed nothing: the game just goes on as it is.
        abandoned = []
        self.runtime.snapshot_active = lambda: None
        self.assertFalse(self.session.apply_input_changes(on_abandoned=lambda: abandoned.append("none")))
        self.runtime.snapshot_active = lambda: self.runtime.snapshot
        self.runtime.snapshot_is_ready = False
        self.session.apply_input_changes(on_abandoned=lambda: abandoned.append("late"))
        self.timers.step(SNAPSHOT_MAX_POLLS)
        self.runtime.snapshot_is_ready = True
        with mock.patch.object(self.session, "relaunch", return_value=False):
            self.session.apply_input_changes(on_abandoned=lambda: abandoned.append("refused"))
            self.timers.step()
        self.assertEqual(abandoned, ["none", "late", "refused"])
        self.assertNotIn(self.said("toast.input_apply.no_state"), self.toasts)

    def test_a_refused_relaunch_without_a_callback_is_left_as_it_was(self):
        with mock.patch.object(self.session, "relaunch", return_value=False) as relaunch:
            self.session.apply_input_changes()
            self.timers.step()
        relaunch.assert_called_once()
        self.assertNotIn(self.said("toast.input_apply.no_state"), self.toasts)

    def test_the_apply_carries_the_mode_to_the_relaunch(self):
        with mock.patch.object(self.session, "relaunch") as relaunch:
            self.assertTrue(self.session.apply_input_changes(saving_key="graphics.fullscreen_restart", fullscreen=True))
            self.timers.step()
        relaunch.assert_called_once_with(resume_marker=self.runtime.snapshot, fullscreen=True)
        self.assertIn(self.said("graphics.fullscreen_restart"), self.toasts)


@needs_display
class CarryingTheGameByItsAutomaticStateTests(_SessionCase):
    """Issue 1530: RetroArch 1.22.2 rejects SAVE_STATE_SLOT, so a launch that
    saves its automatic state on exit is carried across by that instead."""

    def setUp(self):
        super().setUp()
        self.runtime.running = True
        self.runtime.carries_auto = True
        self.runtime.retroarch_launcher = _Launcher()
        self.loads = []
        real = self.runtime.relaunch_rom

        def _relaunch_rom(rom):
            self.loads.append(self.runtime.retroarch_launcher.next_auto_load)
            return real(rom)

        self.runtime.relaunch_rom = _relaunch_rom

    def test_the_stop_saves_it_and_the_relaunch_loads_it_on_start(self):
        self.runtime.snapshot_active = mock.Mock(side_effect=AssertionError("no slot command"))
        self.assertTrue(self.session.apply_input_changes(saving_key="graphics.fullscreen_restart", fullscreen=True))
        self.assertIn(self.said("graphics.fullscreen_restart"), self.toasts)
        self.runtime.running = False
        self.timers.drain()
        self.assertEqual(self.loads, [True])
        self.assertFalse(self.runtime.retroarch_launcher.next_auto_load)
        # Loaded by RetroArch on start: no slot command after the relaunch.
        self.assertEqual(self.runtime.loaded_slots, [])

    def test_the_wait_for_the_old_game_outlasts_a_long_save(self):
        self.session.apply_input_changes()
        self.timers.step(RELAUNCH_MAX_POLLS)
        self.assertTrue(self.session._relaunch_in_flight)
        self.timers.step(AUTO_SAVE_RELAUNCH_MAX_POLLS - RELAUNCH_MAX_POLLS)
        self.assertIn(self.said("toast.relaunch_failed"), self.toasts)

    def test_a_state_that_never_landed_starts_the_game_without_it_and_says_so(self):
        self.runtime.auto_ready = False
        self.session.apply_input_changes()
        self.runtime.running = False
        self.timers.drain()
        self.assertEqual(self.loads, [False])
        self.assertIn(self.said("toast.relaunch_state_lost"), self.toasts)

    def test_no_marker_or_a_refused_relaunch_is_given_up(self):
        abandoned = []
        self.runtime.auto_marker = None
        self.assertFalse(self.session.apply_input_changes(on_abandoned=lambda: abandoned.append("none")))
        self.runtime.auto_marker = {"auto": True}
        self.runtime.relaunch_result = (None, None)
        self.assertFalse(self.session.apply_input_changes(on_abandoned=lambda: abandoned.append("refused")))
        self.assertFalse(self.session.apply_input_changes())
        self.assertEqual(abandoned, ["none", "refused"])

    def test_the_relaunch_hands_the_old_launchs_hold_to_the_new_one(self):
        info = {"held": True}
        self.runtime.auto_marker = {"auto": True, "info": info}
        self.session.apply_input_changes()
        self.runtime.running = False
        self.timers.drain()
        self.assertEqual(self.loads, [info])

    def test_hardcore_is_never_carried_by_a_state_it_would_not_load(self):
        with mock.patch.object(self.session, "hardcore_in_effect", return_value=True):
            self.runtime.snapshot_active = lambda: None
            self.assertFalse(self.session.apply_input_changes())
        self.assertEqual(self.runtime.relaunched, [])
        self.assertIn(self.said("toast.input_apply.no_state"), self.toasts)

    def test_the_end_of_the_session_puts_the_users_state_back(self):
        info = {"states_dir": "/states/WII", "rom_path": "/roms/WII/Game.iso", "held": True}
        self.session._end_session({"rom": {}, "auto_state": info}, lambda *_args: None)
        self.assertEqual(self.runtime.released, [info])


@needs_display
class NoticingTheGameEndedTests(_SessionCase):
    def test_a_running_game_reports_nothing(self):
        self.assertTrue(self.session.poll())
        self.assertEqual(self.toasts, [])

    def test_a_finished_game_says_what_was_played_and_for_how_long(self):
        # Issue 904: the game's title and the time, not the file and the code.
        self.runtime.poll_result = {
            "rom": {"path": "/roms/SFC/Chrono Trigger.sfc"},
            "exit_code": 0,
            "ran_for": 80 * 60,
        }
        self.session.poll()
        self.assertIn(
            self.said(
                "toast.played",
                name="Chrono Trigger",
                time=self.said("duration.hours", hours=1, minutes=20),
            ),
            self.toasts,
        )

    def test_the_title_comes_from_the_index_when_the_game_is_in_it(self):
        rom = self.rom()
        self.runtime.poll_result = {"rom": rom, "exit_code": 0, "ran_for": 12 * 60}
        self.session.poll()
        self.assertIn(
            self.said(
                "toast.played", name=rom["name"], time=self.said("duration.minutes", minutes=12)
            ),
            self.toasts,
        )

    def test_a_nonzero_exit_code_is_named_with_the_log_one_click_away(self):
        shown = []
        self.runtime.poll_result = {
            "rom": {"path": "/roms/SFC/x.sfc"}, "exit_code": 139, "ran_for": 5.0
        }
        with mock.patch.object(self.win.toast_overlay, "add_toast", shown.append):
            self.session.poll()
        toast = shown[-1]
        self.assertEqual(
            toast.get_title(),
            self.said(
                "toast.played.code", name="x", time=self.said("duration.under_minute"), code=139
            ),
        )
        self.assertEqual(toast.get_button_label(), self.said("toast.show_log"))
        with mock.patch.object(self.win, "set_log_panel_visible") as show_log:
            toast.emit("button-clicked")
        show_log.assert_called_once_with(True)

    def test_a_launch_that_died_offers_the_log_too(self):
        shown = []
        self.runtime.poll_result = {
            "rom": {"path": "/roms/SFC/x.sfc"}, "exit_code": 1, "failure_reason": "core not found"
        }
        with mock.patch.object(self.win.toast_overlay, "add_toast", shown.append):
            self.session.poll()
        self.assertEqual(shown[-1].get_button_label(), self.said("toast.show_log"))

    def test_the_duration_is_worded_by_its_size(self):
        self.assertEqual(self.session._duration_text(None), self.said("duration.under_minute"))
        self.assertEqual(
            self.session._duration_text(12 * 60), self.said("duration.minutes", minutes=12)
        )
        self.assertEqual(
            self.session._duration_text(80 * 60), self.said("duration.hours", hours=1, minutes=20)
        )

    def test_a_finished_game_adds_its_time_and_tells_the_window(self):
        # Issue 910: the session's length goes on the play time, and the
        # library re-reads what it shows about the game.
        rom = self.rom()
        self.runtime.poll_result = {"rom": rom, "exit_code": 0, "ran_for": 125.0}
        with mock.patch.object(self.win, "on_game_ended") as ended:
            self.session.poll()
        self.assertEqual(self.win.play_history.play_seconds(rom["path"]), 125.0)
        ended.assert_called_once_with(rom)

    def test_a_game_that_never_started_adds_no_time(self):
        rom = self.rom()
        self.runtime.poll_result = {
            "rom": rom, "exit_code": 1, "failure_reason": "core not found", "ran_for": 0.5
        }
        with mock.patch.object(self.win, "on_game_ended"):
            self.session.poll()
        self.assertEqual(self.win.play_history.play_seconds(rom["path"]), 0.0)

    def test_a_game_that_never_started_says_what_the_log_said(self):
        # Issue #226: the exit code alone reads exactly like a clean quit.
        self.runtime.poll_result = {
            "rom": {"path": "/roms/SFC/x.sfc"},
            "exit_code": 1,
            "failure_reason": "core not found",
        }
        self.session.poll()
        # The game's title, not the file (issue 904): the stem when the index
        # has no name for it.
        self.assertIn(
            self.said("toast.launch_died", name="x", reason="core not found"),
            self.toasts,
        )

    def test_a_core_this_system_cannot_run_says_so_in_words(self):
        # Issue 1304: the sentence for the key, not the loader's line.
        self.runtime.poll_result = {
            "rom": {"path": "/roms/NDS/x.nds"},
            "exit_code": 1,
            "failure_reason": "Error(s): melonds_libretro.so: cannot enable executable stack",
            "failure_key": "launch_failure.core_cannot_run",
        }
        self.session.poll()
        self.assertIn(
            self.said(
                "toast.launch_died", name="x", reason=self.said("launch_failure.core_cannot_run")
            ),
            self.toasts,
        )

    def test_a_3ds_file_the_core_could_not_open_says_what_it_needs(self):
        # Issue 1392: also when RetroArch ended with a clean code, which adds
        # no play time either.
        self.runtime.poll_result = {
            "rom": {"path": "/roms/N3DS/x.3ds", "console": "N3DS"},
            "exit_code": 0,
            "ran_for": 0.5,
            "failure_key": "launch_failure.needs_decrypted_dump",
        }
        self.session.poll()
        self.assertIn(
            self.said(
                "toast.launch_died", name="x", reason=self.said("launch_failure.needs_decrypted_dump")
            ),
            self.toasts,
        )

    def test_an_arcade_set_finalburn_neo_could_not_run_says_what_is_missing(self):
        # Issue 1142: FinalBurn Neo keeps running with its own error screen,
        # so the end of the game names the set files it found nowhere, and the
        # session adds no play time.
        rom = {"path": "/roms/ARCADE/mslug.zip", "console": "ARCADE"}
        self.runtime.poll_result = {
            "rom": rom,
            "exit_code": 0,
            "ran_for": 30.0,
            "arcade_problem": ArcadeSetProblem(ARCADE_MISSING, ("mslug.zip", "neogeo.zip")),
        }
        with mock.patch.object(self.win, "on_game_ended"):
            self.session.poll()
        self.assertIn(
            self.said(
                "toast.arcade_set.missing",
                name="Metal Slug - Super Vehicle-001",
                sets="mslug.zip, neogeo.zip",
            ),
            self.toasts,
        )
        self.assertEqual(self.win.play_history.play_seconds(rom["path"]), 0.0)

    def test_an_arcade_set_finalburn_neo_does_not_know_says_so(self):
        self.runtime.poll_result = {
            "rom": {"path": "/roms/ARCADE/mygame.zip", "console": "ARCADE"},
            "exit_code": 0,
            "arcade_problem": ArcadeSetProblem(ARCADE_UNKNOWN, ()),
        }
        self.session.poll()
        self.assertIn(self.said("toast.arcade_set.unknown", name="mygame"), self.toasts)

    def test_a_relaunch_stopping_the_game_is_not_announced_as_finished(self):
        # Issue #267: a relaunch stops the game on purpose.
        self.session._relaunch_in_flight = True
        self.runtime.poll_result = {"rom": {}, "exit_code": 0}
        self.assertTrue(self.session.poll())
        self.assertEqual(self.toasts, [])

    def test_a_result_with_no_rom_on_record_still_reports(self):
        self.runtime.poll_result = {"exit_code": 0}
        self.session.poll()
        self.assertIn(
            self.said("toast.played", name="Game", time=self.said("duration.under_minute")),
            self.toasts,
        )


if __name__ == "__main__":
    unittest.main()


@needs_display
class SaveHistoryTests(_SessionCase):
    """Issue 1168: a copy of the save before a launch, after a session, at exit."""

    def setUp(self):
        super().setUp()
        self.game = self.rom()
        self.save = Path(self.game["path"]).with_suffix(".srm")

    def copies(self):
        from openemux.core.save_history import game_save_set

        return self.win.save_history.copies(game_save_set(self.game["path"], "SFC"))

    def ended(self, ran_for=90.0):
        self.runtime.poll_result = {"rom": self.game, "exit_code": 0, "ran_for": ran_for}
        self.session.poll()

    def test_a_launch_keeps_the_save_as_it_was_before(self):
        self.save.write_bytes(b"before")
        self.session.launch(self.game)
        self.assertEqual([c.reason for c in self.copies()], ["before_launch"])
        self.assertEqual(len(self.runtime.launched), 1)

    def test_a_session_that_changed_the_save_adds_a_copy_with_its_length(self):
        self.save.write_bytes(b"before")
        self.session.launch(self.game)
        self.save.write_bytes(b"after")
        with mock.patch.object(self.win, "on_save_history_changed") as changed:
            self.ended(ran_for=4321)
        newest = self.copies()[0]
        self.assertEqual((newest.reason, newest.session_seconds), ("after_session", 4321.0))
        # Once for the copy, once for the window's end-of-game refresh.
        self.assertEqual(changed.call_count, 2)

    def test_a_session_that_changed_nothing_adds_nothing(self):
        self.save.write_bytes(b"same")
        self.session.launch(self.game)
        with mock.patch.object(self.win, "on_save_history_changed") as changed:
            self.ended()
        self.assertEqual(len(self.copies()), 1)
        # The window's own end-of-game refresh, and the copy's end, which
        # offers restore again whether or not a copy was taken.
        self.assertEqual(changed.call_count, 2)
        self.assertFalse(self.session.saves_busy())

    def test_a_failing_copy_never_stops_the_launch(self):
        self.save.write_bytes(b"before")
        with mock.patch.object(self.session, "copy_saves", side_effect=MemoryError()), \
                self.assertLogs("openemux.ui.game_session", "ERROR"):
            self.session.launch(self.game)
        self.assertEqual(len(self.runtime.launched), 1)

    def test_the_saves_are_busy_while_the_after_session_copy_runs(self):
        seen = []
        real = self.session.copy_saves

        def _copy(*args, **kwargs):
            seen.append(self.session.saves_busy())
            return real(*args, **kwargs)

        self.save.write_bytes(b"before")
        self.session.launch(self.game)
        with mock.patch.object(self.session, "copy_saves", side_effect=_copy):
            self.ended()
        self.assertEqual(seen, [True])
        self.assertFalse(self.session.saves_busy())

    def test_a_netplay_session_says_so(self):
        self.session.launch_netplay(self.game, {"mode": "host"}, lambda *_a: None)
        self.save.write_bytes(b"after netplay")
        self.ended()
        self.assertEqual(self.copies()[0].reason, "after_netplay")

    def test_history_off_keeps_nothing(self):
        self.config.set_save_history_enabled(False)
        self.save.write_bytes(b"before")
        self.session.launch(self.game)
        self.ended()
        self.assertEqual(self.copies(), [])

    def test_a_rom_without_a_console_is_not_copied(self):
        self.assertEqual(self.session.copy_saves({"path": self.game["path"]}, "after_session"), [])

    def test_the_app_closing_stops_the_game_and_keeps_its_copy(self):
        self.save.write_bytes(b"played")
        self.runtime.running = True

        def _stop(block=False):
            self.runtime.running = False
            self.runtime.poll_result = {"rom": self.game, "exit_code": 0, "ran_for": 60.0}
            return True, None

        self.runtime.stop_active = _stop
        self.assertTrue(self.session.stop_for_exit())
        newest = self.copies()[0]
        self.assertEqual((newest.reason, newest.session_seconds), ("after_session", 60.0))

    def test_a_netplay_game_closed_with_the_app_says_so(self):
        self.save.write_bytes(b"played")
        self.session._session_netplay = True
        self.runtime.running = True

        def _stop(block=False):
            self.runtime.running = False
            self.runtime.poll_result = {"rom": self.game, "exit_code": 0, "ran_for": 5.0}
            return True, None

        self.runtime.stop_active = _stop
        self.session.stop_for_exit()
        self.assertEqual(self.copies()[0].reason, "after_netplay")

    def test_a_game_that_would_not_stop_is_not_copied(self):
        self.save.write_bytes(b"played")
        self.runtime.running = True
        self.assertTrue(self.session.stop_for_exit())
        self.assertEqual(self.runtime.stopped, 1)
        self.assertEqual(self.copies(), [])

    def test_nothing_running_nothing_to_stop(self):
        self.assertFalse(self.session.stop_for_exit())
        self.assertEqual(self.runtime.stopped, 0)


@needs_display
class LaunchingIntoAStateTests(_SessionCase):
    """``--entryslot`` and its fallback (issue 1215)."""

    def test_the_launch_asks_retroarch_to_load_the_slot_itself(self):
        self.session.launch_at_state(self.rom(), 3)
        entry = self.runtime.launch_kwargs[0]["entry"]
        self.assertEqual((entry.slot, entry.state, entry.sandbox, entry.hardcore_off), (3, None, None, False))

    def test_no_load_state_once_retroarch_has_loaded_it(self):
        self.session.launch_at_state(self.rom(), 3)
        self.runtime.running = True
        self.runtime.entry_result = session_module.starting_points.ENTRY_LOADED
        self.timers.drain()
        self.assertEqual(self.runtime.loaded_slots, [])

    def test_the_automatic_state_is_loaded_even_with_resume_off(self):
        self.session.launch_at_state(self.rom(), -1)
        self.assertEqual(self.runtime.launched[0][2], None)
        entry = self.runtime.launch_kwargs[0]["entry"]
        self.assertEqual(entry.slot, -1)
        self.assertFalse(entry.uses_entry_slot)
        self.assertTrue(self.runtime.resumed)
        # No slot to name in a LOAD_STATE fallback.
        self.runtime.running = True
        self.timers.drain()
        self.assertEqual(self.runtime.loaded_slots, [])

    def test_the_automatic_state_asks_about_hardcore_too(self):
        with mock.patch.object(self.session, "confirm_hardcore_off") as ask:
            self.session.launch_at_state(self.rom(), -1)
        ask.assert_called_once()

    def test_a_launch_started_while_hardcore_was_asked_wins(self):
        self.session._launching = self.rom()
        self.session._launch_at_state(self.rom(), 3, True)
        self.assertEqual(self.runtime.launched, [])

    def test_an_answer_given_up_front_asks_nothing(self):
        with mock.patch.object(self.session, "confirm_hardcore_off") as ask:
            self.session.launch_at_state(self.rom(), 2, hardcore_off=True)
        ask.assert_not_called()
        self.assertTrue(self.runtime.launch_kwargs[0]["entry"].hardcore_off)

    def test_nothing_while_another_launch_is_starting(self):
        self.session._launching = self.rom()
        self.session.launch_at_state(self.rom(), 3)
        self.assertEqual(self.runtime.launched, [])


@needs_display
class HardcoreConfirmTests(_SessionCase):
    def _hardcore(self, on=True):
        patcher = mock.patch.object(session_module.retroachievements, "hardcore_in_effect", return_value=on)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_without_hardcore_it_goes_ahead_at_once(self):
        self._hardcore(False)
        answers = []
        self.assertIsNone(self.session.confirm_hardcore_off(answers.append))
        self.assertEqual(answers, [False])

    def test_with_hardcore_it_asks_and_softcore_is_the_answer(self):
        self._hardcore()
        with self.caught_dialog() as caught:
            self.session.launch_at_state(self.rom(), 3)
        self.assertEqual(self.runtime.launched, [])
        dialog = caught[0]
        self.assertEqual(dialog.get_heading(), self.said("starting_points.hardcore.heading"))
        dialog.emit("response", "play")
        self.assertTrue(self.runtime.launch_kwargs[0]["entry"].hardcore_off)

    def test_cancel_launches_nothing(self):
        self._hardcore()
        with self.caught_dialog() as caught:
            self.session.launch_at_state(self.rom(), 3)
        caught[0].emit("response", "cancel")
        self.assertEqual(self.runtime.launched, [])


@needs_display
class StartingPointLaunchTests(_SessionCase):
    def setUp(self):
        super().setUp()
        self.game = self.rom()
        rom_path = Path(self.game["path"])
        self.save = rom_path.with_suffix(".srm")
        self.save.write_bytes(b"real save")
        state = self.tmp / "made.state"
        state.write_bytes(b"the state")
        self.point = self.win.starting_points.create(self.game["path"], "SFC", state, "Final level")
        # The entry file is staged in the sandbox's own states folder.
        self.states = (
            Path(self.config.get_runtime_dir()) / "starting-point-saves"
            / session_module.starting_points.SANDBOX_STATES
        )
        self.entry_file = session_module.starting_points.entry_state_path(self.states, self.game["path"], 0)

    def _play(self, **kwargs):
        with mock.patch.object(self.session, "copy_saves") as copies:
            self.assertTrue(self.session.launch_starting_point(self.game, self.point, **kwargs))
        copies.assert_not_called()
        return self.runtime.launch_kwargs[-1]

    def _end(self, ran_for=60.0):
        self.runtime.running = False
        self.runtime.poll_result = {"rom": self.game, "exit_code": 0, "ran_for": ran_for}
        with mock.patch.object(self.session, "_copy_saves_after") as after:
            self.session.poll()
        return after

    def test_it_launches_in_the_state_with_the_saves_in_a_sandbox(self):
        kwargs = self._play(core_filename="bsnes_libretro.so", hardcore_off=True)
        entry = kwargs["entry"]
        self.assertFalse(self.runtime.resumed)
        self.assertEqual(entry.state, self.point.state_path)
        self.assertEqual(entry.core_filename, "bsnes_libretro.so")
        self.assertTrue(entry.hardcore_off)
        self.assertEqual((entry.sandbox / self.save.name).read_bytes(), b"real save")
        self.assertNotIn("sandbox", kwargs)
        self.assertIn(self.said("starting_points.toast.launching", name="Final level"), self.toasts)
        self.assertIsNotNone(self.session._starting_point)

    def test_the_sandbox_is_given_the_dreamcast_card_store(self):
        # Issue 1307: the game's card goes into the sandbox; a stand-in
        # config has no store to give.
        with mock.patch.object(session_module.starting_points.SaveSandbox, "prepare",
                               autospec=True, return_value=[]) as prepare:
            self._play()
        self.assertIs(prepare.call_args.args[3], self.win.config_manager.vmu_cards)
        self.assertIsNone(session_module._vmu_cards(mock.Mock()))

    def test_a_load_that_failed_is_said_and_the_entry_file_goes(self):
        self._play()
        self.entry_file.parent.mkdir(parents=True, exist_ok=True)
        self.entry_file.write_bytes(b"staged")
        self.runtime.running = True
        self.timers.step()  # no verdict yet
        self.runtime.entry_result = session_module.starting_points.ENTRY_FAILED
        self.timers.drain()
        self.assertIn(self.said("starting_points.toast.load_failed"), self.toasts)
        self.assertFalse(self.entry_file.exists())

    def test_a_rom_patchs_starting_point_plays_the_patched_game(self):
        # Issue 1315: the patch goes along, as on a normal launch.
        hack = Path(self.game["path"]).with_name("Fan Hack.bps")
        hack.write_bytes(b"patch")
        hack.with_name("Fan Hack.bps.srm").write_bytes(b"hack save")
        info = {"format": "bps", "base": self.game["path"], "base_name": "Base"}
        self.game = dict(self.game, path=str(hack), name="Fan Hack", patch=info)
        kwargs = self._play()
        self.assertEqual(self.runtime.launched[-1][0], str(hack))
        self.assertEqual(kwargs["patch"], info)
        self.assertEqual((kwargs["entry"].sandbox / "Fan Hack.bps.srm").read_bytes(), b"hack save")

    def test_a_load_that_worked_says_nothing_more(self):
        self._play()
        self.runtime.running = True
        self.runtime.entry_result = session_module.starting_points.ENTRY_LOADED
        before = list(self.toasts)
        self.timers.drain()
        self.assertEqual(self.toasts, before)

    def test_no_verdict_at_all_stops_looking(self):
        self._play()
        self.runtime.running = True
        self.timers.drain()
        self.assertEqual(self.timers.pending, [])

    def test_a_game_already_gone_stops_looking(self):
        self._play()
        self.runtime.running = False
        self.timers.drain()
        self.assertEqual(self.timers.pending, [])

    def test_the_end_drops_the_sandbox_and_says_a_save_was_not_kept(self):
        entry = self._play()["entry"]
        (entry.sandbox / self.save.name).write_bytes(b"session save")
        after = self._end()
        after.assert_not_called()
        self.assertFalse(entry.sandbox.exists())
        self.assertEqual(self.save.read_bytes(), b"real save")
        self.assertIn(self.said("starting_points.toast.save_discarded"), self.toasts)
        self.assertIsNone(self.session._starting_point)
        self.assertEqual(self.win.play_history.play_seconds(self.game["path"]), 60.0)

    def test_an_end_with_no_save_says_nothing_about_it(self):
        self._play()
        self._end()
        self.assertNotIn(self.said("starting_points.toast.save_discarded"), self.toasts)

    def test_an_ordinary_game_still_gets_its_copy(self):
        after = self._end()
        after.assert_called_once()

    def test_a_launch_that_failed_drops_the_sandbox(self):
        self.runtime.launch_result = (False, "toast.launch_busy")
        entry = self._play()["entry"]
        self.assertFalse(entry.sandbox.exists())
        self.assertIn(self.said("toast.launch_busy"), self.toasts)
        self.assertIsNone(self.session._starting_point)

    def test_a_launch_cancelled_says_nothing(self):
        self.runtime.launch_result = (False, None)
        self._play()
        self.assertEqual(self.toasts, [])

    def test_nothing_while_another_launch_is_starting(self):
        self.session._launching = self.game
        self.assertFalse(self.session.launch_starting_point(self.game, self.point))

    def test_no_relaunch_or_input_apply_during_a_starting_point(self):
        self._play()
        self.runtime.running = True
        self.assertFalse(self.session.relaunch())
        self.assertFalse(self.session.apply_input_changes())

    def test_closing_the_app_drops_the_sandbox_and_copies_nothing(self):
        entry = self._play()["entry"]
        self.runtime.running = True
        self.runtime.active_rom = self.game
        with mock.patch.object(self.session, "copy_saves") as copies:
            self.assertTrue(self.session.stop_for_exit())
        copies.assert_not_called()
        self.assertFalse(entry.sandbox.exists())

    def test_an_entry_file_that_will_not_go_is_logged(self):
        self._play()
        with mock.patch.object(Path, "unlink", side_effect=OSError("busy")), \
                self.assertLogs("openemux.ui.game_session", "WARNING"):
            self.session._clear_entry_file(self.session._starting_point)
