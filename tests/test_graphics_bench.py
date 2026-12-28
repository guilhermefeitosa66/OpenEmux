""""Find the best settings" (issue 1530): what is measured, and what is left."""

import math
import subprocess
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from openemux.core import core_options, graphics_bench
from openemux.core.graphics_bench import BenchFailed, BenchLaunch, GraphicsBench

DOLPHIN = "dolphin_libretro.so"


def resolution(core=DOLPHIN, console="GC"):
    return core_options.resolution_option(core, console)


class TheCandidatesTests(unittest.TestCase):
    def test_up_to_the_widest_that_fits_the_screen(self):
        self.assertEqual(graphics_bench.candidates(resolution(), 1920), ["1", "2", "3"])

    def test_a_wide_screen_is_spread_over_six(self):
        tried = graphics_bench.candidates(resolution(), 7680)
        self.assertEqual(len(tried), graphics_bench.MAX_CANDIDATES)
        self.assertEqual(tried[0], "1")
        self.assertEqual(tried[-1], "8")

    def test_a_tiny_screen_still_measures_the_original(self):
        self.assertEqual(graphics_bench.candidates(resolution(), 100), ["1"])


class TheMeasureTests(unittest.TestCase):
    def test_the_speed_is_the_frames_between_the_two_runs(self):
        self.assertEqual(graphics_bench.speed(2.0, 12.0, frames=600), 60.0)
        self.assertEqual(graphics_bench.speed(5.0, 5.0), math.inf)

    def test_full_speed_needs_room_to_spare(self):
        self.assertTrue(graphics_bench.holds(75.0))
        self.assertFalse(graphics_bench.holds(70.0))


class TheRecommendationTests(unittest.TestCase):
    def test_the_highest_that_held_and_the_one_that_did_not(self):
        answer = graphics_bench.recommend(resolution(), {"1": 300, "2": 200, "3": 50}, ["1", "2", "3"], "1")
        self.assertEqual(answer.value, "2")
        self.assertEqual(answer.reason, graphics_bench.REASON_LIMIT)
        self.assertEqual(answer.reason_values, {"value": "2", "missed": "3"})

    def test_all_held_is_the_screens_limit(self):
        answer = graphics_bench.recommend(resolution(), {"1": 300, "2": 200}, ["1", "2"], "2", from_state=True)
        self.assertEqual((answer.value, answer.reason, answer.from_state), ("2", graphics_bench.REASON_SCREEN, True))

    def test_none_held_recommends_the_original(self):
        answer = graphics_bench.recommend(resolution(), {"1": 40}, ["1", "2"], "2")
        self.assertEqual((answer.value, answer.reason), ("1", graphics_bench.REASON_NONE))


class TheNewestStateTests(unittest.TestCase):
    def test_the_newest_of_the_slots_and_the_automatic_one(self):
        with TemporaryDirectory() as tmp:
            states = Path(tmp)
            slot = states / "Game.state1"
            auto = states / "Game.state.auto"
            slot.write_bytes(b"s")
            auto.write_bytes(b"a")
            import os

            os.utime(slot, (100, 100))
            os.utime(auto, (200, 200))
            self.assertEqual(graphics_bench.newest_state(states, "/roms/Game.iso"), auto)
            os.utime(slot, (300, 300))
            self.assertEqual(graphics_bench.newest_state(states, "/roms/Game.iso"), slot)
            self.assertIsNone(graphics_bench.newest_state(states, "/roms/Other.iso"))

    def test_a_state_that_vanishes_is_skipped(self):
        with TemporaryDirectory() as tmp:
            states = Path(tmp)
            (states / "Game.state.auto").write_bytes(b"a")
            with mock.patch.object(Path, "stat", side_effect=OSError("gone")):
                self.assertIsNone(graphics_bench.newest_state(states, "/roms/Game.iso"))


class TheLaunchTests(unittest.TestCase):
    def test_a_run_is_uncapped_silent_and_touches_nothing_of_the_players(self):
        launch = BenchLaunch({"dolphin_efb_scale": "2"}, 120)
        overrides = launch.overrides()
        for key in ("video_vsync", "audio_sync", "audio_enable", "cheevos_enable",
                    "history_list_enable", "config_save_on_exit", "savestate_auto_save"):
            self.assertEqual(overrides[key], '"false"', key)
        self.assertEqual(launch.cli_args(), ["--max-frames=120"])

    def test_cleanup_removes_its_files_and_says_which_would_not_go(self):
        with TemporaryDirectory() as tmp:
            kept = Path(tmp) / "a.cfg"
            kept.write_text("x")
            launch = BenchLaunch({}, 1)
            launch.files = [kept, Path(tmp) / "missing.cfg"]
            launch.cleanup()
            self.assertFalse(kept.exists())
            self.assertEqual(launch.files, [])
            launch.files = [kept]
            with mock.patch.object(Path, "unlink", side_effect=OSError("busy")), \
                    self.assertLogs("openemux.core.graphics_bench", "WARNING"):
                launch.cleanup()


class _Process:
    def __init__(self, code=0, hang=False):
        self.code = code
        self.hang = hang
        self.terminated = False
        self.killed = False
        self._openemux_log_handle = mock.Mock()

    def wait(self, timeout=None):
        if self.hang and not (self.terminated or self.killed):
            raise subprocess.TimeoutExpired("retroarch", timeout)
        return self.code

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.killed = True


class _Clock:
    """Each run takes ``seconds[frames]`` of a candidate's ``per_run`` list."""

    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class TheTestRunTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.clock = _Clock()
        self.launched = []
        self.done = []
        self.progress = []
        #: Frames a second of each candidate.
        self.fps = {"1": 500.0, "2": 200.0, "3": 40.0}

    def launch(self, bench, entry):
        self.launched.append((dict(bench.options), bench.max_frames, entry))
        made = self.tmp / f"run{len(self.launched)}.cfg"
        made.write_text("x")
        bench.files.append(made)
        value = bench.options["dolphin_efb_scale"]
        # A boot of 3 s, then the frames at the candidate's speed.
        self.clock.now += 3.0 + bench.max_frames / self.fps[value]
        return _Process(), None

    def bench(self, launch=None, tried=("1", "2", "3"), state=None, **kwargs):
        return GraphicsBench(
            launch or self.launch, resolution(), list(tried), "1", self.tmp / "sandbox", "/roms/Game.iso", "GC",
            state=state, on_progress=lambda *args: self.progress.append(args),
            on_done=lambda *args: self.done.append(args), clock=self.clock, **kwargs,
        )

    def test_it_stops_at_the_first_that_misses_and_recommends_the_last_that_held(self):
        self.bench().run()
        [(answer, error)] = self.done
        self.assertIsNone(error)
        self.assertEqual(answer.value, "2")
        self.assertEqual(answer.reason, graphics_bench.REASON_LIMIT)
        self.assertAlmostEqual(answer.measured["2"], 200.0)
        self.assertFalse(answer.from_state)
        self.assertEqual([args[0] for args in self.progress], [0, 1, 2])
        self.assertEqual([frames for _o, frames, _e in self.launched], [120, 720] * 3)
        # Nothing left: neither the runs' files nor the sandbox.
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_it_starts_from_the_state_in_a_sandbox(self):
        state = self.tmp / "Game.state3"
        state.write_bytes(b"s")
        self.bench(tried=["1"], state=state).run()
        entry = self.launched[0][2]
        self.assertEqual(entry.state, state)
        self.assertEqual(entry.sandbox, self.tmp / "sandbox")
        self.assertTrue(self.done[0][0].from_state)
        self.assertFalse((self.tmp / "sandbox").exists())

    def test_the_resolution_writes_what_the_core_needs(self):
        option = core_options.resolution_option("melonds_libretro.so", "NDS")
        seen = []

        def _launch(bench, entry):
            seen.append(dict(bench.options))
            return _Process(), None

        GraphicsBench(_launch, option, option.values[1:2], option.values[0], self.tmp / "s", "/r/g.nds", "NDS",
                      clock=self.clock).run()
        self.assertEqual(seen[0]["melonds_opengl_renderer"], "enabled")

    def test_a_game_that_will_not_start_fails_the_test(self):
        self.bench(launch=lambda bench, entry: (None, "no core")).run()
        self.assertEqual(self.done, [(None, "graphics.find.error.launch")])

    def test_a_run_that_ends_badly_fails_the_test(self):
        self.bench(launch=lambda bench, entry: (_Process(code=1), None)).run()
        self.assertEqual(self.done, [(None, "graphics.find.error.exit")])

    def test_an_unexpected_error_still_answers(self):
        # Code review of PR 1537: the window waits for on_done to free launches.
        def _launch(bench, entry):
            raise OSError("disk full")

        with self.assertLogs("openemux.core.graphics_bench", "ERROR"):
            self.bench(launch=_launch).run()
        self.assertEqual(self.done, [(None, graphics_bench.ERROR_OTHER)])
        self.assertFalse((self.tmp / "sandbox").exists())

    def test_an_unexpected_error_after_a_cancel_reports_nothing(self):
        holder = {}

        def _launch(bench, entry):
            holder["bench"].cancel()
            raise OSError("gone")

        holder["bench"] = bench = self.bench(launch=_launch)
        with self.assertLogs("openemux.core.graphics_bench", "ERROR"):
            bench.run()
        self.assertEqual(self.done, [(None, None)])

    def test_a_run_that_never_ends_is_stopped(self):
        hung = _Process(hang=True)
        self.bench(launch=lambda bench, entry: (hung, None), timeout=0.01).run()
        self.assertEqual(self.done, [(None, "graphics.find.error.timeout")])
        self.assertTrue(hung.terminated)

    def test_a_process_that_will_not_terminate_is_killed(self):
        process = mock.Mock()
        process.wait.side_effect = [subprocess.TimeoutExpired("ra", 5), 0]
        graphics_bench._stop(process)
        process.kill.assert_called_once()

    def test_a_process_already_gone_is_fine(self):
        process = mock.Mock()
        process.terminate.side_effect = OSError("no such process")
        graphics_bench._stop(process)

    def test_a_log_that_will_not_close_is_fine(self):
        process = mock.Mock()
        process._openemux_log_handle.close.side_effect = OSError("bad fd")
        graphics_bench._close_log(process)
        graphics_bench._close_log(object())

    def test_cancelling_before_a_run_reports_nothing(self):
        bench = self.bench()
        bench.cancel()
        bench.run()
        self.assertEqual(self.done, [(None, None)])
        self.assertEqual(self.launched, [])

    def test_cancelling_during_a_run_kills_the_game_and_reports_nothing(self):
        holder = {}

        def _launch(bench, entry):
            process = _Process(hang=True)
            holder["process"] = process
            holder["bench"].cancel()
            return process, None

        holder["bench"] = bench = self.bench(launch=_launch)
        bench.run()
        self.assertEqual(self.done, [(None, None)])
        self.assertTrue(holder["process"].terminated)

    def test_a_cancel_landing_after_the_run_ended_reports_nothing(self):
        holder = {}

        class _Ending(_Process):
            def wait(inner, timeout=None):
                if not holder["bench"].cancelled:
                    holder["bench"].cancel()
                return 0

        holder["bench"] = bench = self.bench(launch=lambda bench, entry: (_Ending(), None))
        bench.run()
        self.assertEqual(self.done, [(None, None)])

    def test_it_runs_on_a_thread_of_its_own(self):
        finished = threading.Event()
        bench = GraphicsBench(
            self.launch, resolution(), ["1"], "1", self.tmp / "sandbox", "/roms/Game.iso", "GC",
            on_done=lambda *args: finished.set(), clock=self.clock,
        )
        thread = bench.start()
        self.assertTrue(finished.wait(10))
        thread.join(10)
        self.assertFalse(bench.cancelled)

    def test_a_failure_is_an_exception_with_its_key(self):
        error = BenchFailed("graphics.find.error.exit", "exit code 3")
        self.assertEqual((error.key, error.detail, str(error)), ("graphics.find.error.exit", "exit code 3", "exit code 3"))
        self.assertEqual(str(BenchFailed("k")), "k")
