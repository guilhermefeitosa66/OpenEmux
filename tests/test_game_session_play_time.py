"""Every second of a session reaches the play time, once (issue 1463).

The game's end used to be recorded by the one-second poll alone, so a session
that ended any other way added nothing: the app closed during it, a remap
relaunched it, or something else happened before the poll ran. These tests
drive the real ``RuntimeManager`` and ``PlayHistory`` with a stand-in process
and a clock set by hand, because the losses were in how the three meet.

Every test also ends by checking that the session log holds the same time as
the total (issue 1457), whichever way the game ended.
"""

import unittest
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.test_game_session import _SessionCase

from openemux.core import netplay
from openemux.core.play_status import PLAYING
from openemux.core.retroarch_log import ARCADE_MISSING, ArcadeSetProblem
from openemux.core.runtime_manager import RuntimeManager

if HAVE_DISPLAY:
    from openemux.ui.game_session import RELAUNCH_MAX_POLLS

HOUR = 3600.0
TEN_MINUTES = 600.0

#: What the wall clock says when the monotonic one says 0.
EPOCH = 1798000000


class _Process:
    """RetroArch, reduced to an exit code; ``deaf`` ignores every signal."""

    def __init__(self, deaf=False):
        self.exit_code = None
        self.deaf = deaf

    def poll(self):
        return self.exit_code

    def end(self, code=0):
        if not self.deaf:
            self.exit_code = code

    terminate = kill = end


class _Launcher:
    """Starts a :class:`_Process` for every launch, or fails with ``error``."""

    def __init__(self):
        self.error = None
        self.started = []

    def launch_process(self, *_args, **_kwargs):
        if self.error is not None:
            return None, self.error
        self.started.append(_Process())
        return self.started[-1], None

    def terminate_process(self, process):
        process.terminate()

    def kill_process(self, process):
        process.kill()

    def launches_an_appimage(self):
        return True


class _PlayTimeCase(_SessionCase):
    def setUp(self):
        super().setUp()
        self.now = 1000.0
        self.launcher = _Launcher()
        self.runtime = RuntimeManager(
            str(self.tmp), self.config, sleep=self._sleep, clock=lambda: self.now,
            wall_clock=lambda: EPOCH + self.now,
        )
        self.runtime.retroarch_launcher = self.launcher
        self.runtime.send_command = self._command
        self.win.runtime_manager = self.runtime
        self.game = self.rom()

    def tearDown(self):
        history, log = self.win.play_history, self.win.play_sessions
        for path in {*history.paths(), *log.paths()}:
            self.assertEqual(
                sum(seconds for _start, seconds in log.sessions(path)), history.play_seconds(path)
            )
        super().tearDown()

    def _sleep(self, seconds):
        self.now += seconds

    def _command(self, command):
        if command == "QUIT":
            self.process.end()
        return True

    @property
    def process(self):
        return self.launcher.started[-1]

    def play(self, seconds, rom=None):
        """Launch the game and let ``seconds`` go by."""
        self.session.launch(rom or self.game)
        self.now += seconds

    def quit_game(self):
        """The player quits RetroArch and the poll notices."""
        self.process.end()
        self.session.poll()

    def seconds(self, rom=None):
        return self.win.play_history.play_seconds((rom or self.game)["path"])

    def sessions(self, rom=None):
        """The logged sessions, their starts on the test's own clock."""
        logged = self.win.play_sessions.sessions((rom or self.game)["path"])
        return [(start - EPOCH, seconds) for start, seconds in logged]

    def count(self):
        return self.win.play_history.play_count(self.game["path"])

    def banner(self):
        """How many background tasks the banner still shows."""
        return len(self.win.tasks)


@needs_display
class ANormalEndTests(_PlayTimeCase):
    def test_a_game_the_player_quits_adds_its_time(self):
        self.play(HOUR)
        self.quit_game()
        self.assertEqual(self.seconds(), HOUR)
        self.assertEqual(self.count(), 1)
        self.assertEqual(self.sessions(), [(1000, HOUR)])
        self.assertEqual(self.win.play_sessions.console(self.game["path"]), "SFC")

    def test_each_session_is_an_entry_of_its_own(self):
        self.play(HOUR)
        self.quit_game()
        self.now += 5 * HOUR
        self.play(TEN_MINUTES)
        self.quit_game()
        self.assertEqual(self.sessions(), [(1000, HOUR), (1000 + 6 * HOUR, TEN_MINUTES)])

    def test_part_of_a_second_is_dropped_from_both(self):
        for _ in range(3):
            self.play(TEN_MINUTES + 0.75)
            self.quit_game()
        self.assertEqual(self.seconds(), 3 * TEN_MINUTES)

    def test_a_session_under_a_second_adds_nothing(self):
        self.play(0.9)
        self.quit_game()
        self.assertEqual((self.seconds(), self.sessions()), (0.0, []))

    def test_a_launch_that_fails_adds_no_session(self):
        self.launcher.error = "core is gone"
        self.play(HOUR)
        self.session.poll()
        self.assertEqual(self.sessions(), [])

    def test_a_log_that_cannot_be_written_does_not_stop_the_total(self):
        with mock.patch(
            "openemux.core.play_sessions.atomic_write_text", side_effect=OSError("read-only")
        ):
            self.play(HOUR)
            self.quit_game()
        self.assertEqual(self.seconds(), HOUR)
        self.assertIn(
            self.said("toast.played", name=self.game["name"],
                      time=self.said("duration.hours", hours=1, minutes=0)),
            self.toasts,
        )

    def test_a_clock_changed_during_the_game_leaves_the_length_right(self):
        self.play(HOUR)
        self.runtime._wall_clock = lambda: 0
        self.quit_game()
        self.assertEqual(self.sessions(), [(1000, HOUR)])

    def test_stop_adds_the_time_once(self):
        self.play(HOUR)
        self.session.stop()
        self.session.poll()
        self.session.poll()
        self.assertEqual(self.seconds(), HOUR)

    def test_a_launch_refused_because_a_game_runs_leaves_that_game_alone(self):
        self.play(HOUR)
        self.play(TEN_MINUTES, self.rom(index=1))
        self.assertIn(self.said("toast.launch.already_running"), self.toasts)
        self.assertEqual(self.seconds(), 0.0)
        self.quit_game()
        self.assertEqual(self.seconds(), HOUR + TEN_MINUTES)


@needs_display
class ClosingTheAppTests(_PlayTimeCase):
    def test_closing_during_a_game_adds_its_time(self):
        self.play(HOUR)
        self.assertTrue(self.session.stop_for_exit())
        self.assertEqual(self.seconds(), HOUR)
        self.assertEqual(self.sessions(), [(1000, HOUR)])

    def test_the_window_and_the_app_both_stopping_it_count_it_once(self):
        # The window's close-request, then the app's own shutdown.
        self.play(HOUR)
        self.assertTrue(self.session.stop_for_exit())
        self.assertEqual(self.seconds(), HOUR)
        self.assertFalse(self.session.stop_for_exit())
        self.session.poll()
        self.assertEqual(self.seconds(), HOUR)

    def test_a_game_with_no_status_becomes_playing(self):
        self.play(HOUR)
        self.session.stop_for_exit()
        self.assertEqual(self.win.game_metadata.value(self.game["path"], "status"), PLAYING)

    def test_a_starting_point_counts_as_it_does_on_a_normal_end(self):
        state = self.tmp / "made.state"
        state.write_bytes(b"the state")
        point = self.win.starting_points.create(self.game["path"], "SFC", state, "Final level")
        self.session.launch_starting_point(self.game, point)
        self.now += HOUR
        with mock.patch.object(self.session, "copy_saves") as copies:
            self.session.stop_for_exit()
        copies.assert_not_called()
        self.assertEqual(self.seconds(), HOUR)

    def test_a_set_the_core_could_not_run_adds_nothing(self):
        self.play(HOUR)
        problem = ArcadeSetProblem(ARCADE_MISSING, ("neogeo.zip",))
        with mock.patch.object(
            RuntimeManager, "_read_arcade_problem",
            staticmethod(lambda result: result.update(arcade_problem=problem)),
        ):
            self.session.stop_for_exit()
        self.assertEqual(self.seconds(), 0.0)

    def test_a_game_that_ends_just_as_the_app_closes_still_counts(self):
        # It exits between the check that it runs and the stop.
        self.play(HOUR)
        self.process.end()
        with mock.patch.object(self.runtime, "is_running", return_value=True):
            self.assertTrue(self.session.stop_for_exit())
        self.assertEqual(self.seconds(), HOUR)

    def test_a_game_that_will_not_stop_is_not_recorded_as_over(self):
        self.play(HOUR)
        self.process.deaf = True
        self.assertTrue(self.session.stop_for_exit())
        self.assertEqual(self.seconds(), 0.0)

    def test_a_launch_that_just_died_is_not_retried_by_a_closing_app(self):
        # The unpacked retry would leave a game behind the closed app.
        self.play(0.5)
        self.process.end(1)
        with mock.patch(
            "openemux.core.runtime_manager.retroarch_log.read_is_fuse_failure", return_value=True
        ):
            self.session.stop_for_exit()
        self.assertEqual(len(self.launcher.started), 1)
        self.assertEqual(self.seconds(), 0.0)


@needs_display
class RemappingDuringAGameTests(_PlayTimeCase):
    def relaunch(self, poll_in_the_gap=False):
        """The relaunch a remap makes, with or without the poll seeing the gap."""
        self.assertTrue(self.session.relaunch())
        if poll_in_the_gap:
            self.session.poll()
        self.timers.drain()

    def test_the_time_before_the_relaunch_is_kept(self):
        for poll_in_the_gap in (False, True):
            with self.subTest(poll_in_the_gap=poll_in_the_gap):
                before = self.seconds()
                count = self.count()
                began = self.now
                self.play(HOUR)
                self.relaunch(poll_in_the_gap)
                self.now += TEN_MINUTES
                self.quit_game()
                self.assertEqual(self.seconds() - before, HOUR + TEN_MINUTES)
                self.assertEqual(self.count() - count, 1)
                # One session to the player, so one entry, from its real start.
                self.assertEqual(self.sessions()[-1], (began, HOUR + TEN_MINUTES))
                self.assertEqual(len(self.sessions()), self.count())
                self.assertIn(
                    self.said(
                        "toast.played", name=self.game["name"],
                        time=self.said("duration.hours", hours=1, minutes=10),
                    ),
                    self.toasts,
                )

    def test_two_remaps_keep_both_parts(self):
        self.play(HOUR)
        self.relaunch()
        self.now += HOUR
        self.relaunch(poll_in_the_gap=True)
        self.now += TEN_MINUTES
        self.quit_game()
        self.assertEqual(self.seconds(), 2 * HOUR + TEN_MINUTES)
        self.assertEqual(self.sessions(), [(1000, 2 * HOUR + TEN_MINUTES)])

    def test_the_next_game_does_not_inherit_the_time(self):
        self.play(HOUR)
        self.relaunch()
        self.quit_game()
        other = self.rom(index=1)
        began = self.now
        self.play(TEN_MINUTES, other)
        self.quit_game()
        self.assertEqual(self.seconds(other), TEN_MINUTES)
        self.assertEqual(self.sessions(other), [(began, TEN_MINUTES)])

    def test_two_short_parts_make_the_game_playing(self):
        # "Playing" needs a minute, and neither part is one.
        self.play(40)
        self.relaunch()
        self.now += 40
        self.quit_game()
        self.assertEqual(self.win.game_metadata.value(self.game["path"], "status"), PLAYING)

    def test_a_relaunch_that_does_not_start_ends_the_session(self):
        for poll_in_the_gap in (False, True):
            with self.subTest(poll_in_the_gap=poll_in_the_gap):
                self.launcher.error = None
                before = self.seconds()
                self.play(HOUR)
                self.launcher.error = "core is gone"
                with mock.patch.object(self.win, "on_game_ended") as ended:
                    self.relaunch(poll_in_the_gap)
                    self.session.poll()
                self.assertEqual(self.seconds() - before, HOUR)
                self.assertIn("core is gone", self.toasts)
                # The banner said "Playing" for good when the poll saw the gap.
                self.assertEqual(self.banner(), 0)
                ended.assert_called_once()

    def test_a_relaunch_that_dies_at_once_keeps_the_time_before_it(self):
        self.play(HOUR)
        self.relaunch()
        self.now += 0.5
        self.process.end(1)
        with mock.patch(
            "openemux.core.runtime_manager.retroarch_log.read_failure_reason", return_value="no core"
        ):
            self.session.poll()
        self.assertEqual(self.seconds(), HOUR)
        self.assertEqual(self.sessions(), [(1000, HOUR)])

    def test_a_game_that_would_not_stop_is_counted_once(self):
        self.play(HOUR)
        self.process.deaf = True
        with mock.patch.object(self.runtime, "_escalate_stop"):
            self.assertTrue(self.session.relaunch())
            self.timers.step(RELAUNCH_MAX_POLLS)
        self.assertFalse(self.session._relaunch_in_flight)
        self.now += TEN_MINUTES
        self.process.deaf = False
        self.quit_game()
        self.assertEqual(self.seconds(), HOUR + TEN_MINUTES)

    def test_closing_the_app_after_a_remap_adds_both_parts(self):
        self.play(HOUR)
        self.relaunch()
        self.now += TEN_MINUTES
        self.session.stop_for_exit()
        self.assertEqual(self.seconds(), HOUR + TEN_MINUTES)

    def test_closing_the_app_during_the_relaunch_adds_the_time_and_starts_nothing(self):
        for poll_in_the_gap in (False, True):
            with self.subTest(poll_in_the_gap=poll_in_the_gap):
                before = self.seconds()
                self.play(HOUR)
                started = len(self.launcher.started)
                self.assertTrue(self.session.relaunch())
                if poll_in_the_gap:
                    self.session.poll()
                self.session.stop_for_exit()
                self.timers.drain()
                self.assertEqual(self.seconds() - before, HOUR)
                self.assertEqual(len(self.launcher.started), started)


@needs_display
class BeforeThePollNoticesTests(_PlayTimeCase):
    """The game ended by itself, and something happens within the second."""

    def setUp(self):
        super().setUp()
        self.play(HOUR)
        self.process.end()

    def test_closing_the_app_still_adds_the_time(self):
        self.assertTrue(self.session.stop_for_exit())
        self.assertEqual(self.seconds(), HOUR)

    def test_starting_another_game_still_adds_the_time(self):
        other = self.rom(index=1)
        self.play(TEN_MINUTES, other)
        self.assertEqual(self.seconds(), HOUR)
        self.quit_game()
        self.assertEqual(self.seconds(other), TEN_MINUTES)
        self.assertEqual(self.seconds(), HOUR)
        # One banner task per game, and both are over.
        self.assertEqual(self.banner(), 0)

    def test_stop_still_adds_the_time(self):
        self.session.stop()
        self.session.poll()
        self.assertEqual(self.seconds(), HOUR)
        self.assertEqual(self.banner(), 0)

    def test_stop_as_the_game_ends_still_adds_the_time(self):
        with mock.patch.object(self.runtime, "is_running", return_value=True):
            self.session.stop()
        self.session.poll()
        self.assertEqual(self.seconds(), HOUR)

    def test_a_play_from_outside_does_not_quit_on_the_game_that_ended(self):
        other = self.rom(index=1)
        with mock.patch.object(self.app, "quit") as quit_app, \
                mock.patch.object(self.win, "present"):
            self.assertTrue(self.session.play_and_quit(other["path"]))
            quit_app.assert_not_called()
            self.assertEqual(self.seconds(), HOUR)
            self.now += TEN_MINUTES
            self.quit_game()
            quit_app.assert_called_once()
        self.assertEqual(self.seconds(other), TEN_MINUTES)

    def test_a_session_starting_next_is_not_ended_with_the_old_game(self):
        # The coordinator opens its session just before the launch.
        coordinator = self.win.netplay
        coordinator.session = {"role": netplay.HOST, "peer": "A", "joined": False, "end": None}
        self.addCleanup(setattr, coordinator, "session", None)
        started = []
        self.session.launch_netplay(
            self.rom(index=1),
            netplay.NetplayLaunch(role=netplay.HOST, code="1", nick="B", core_filename="c", peer_nick="A"),
            lambda ok, error: started.append((ok, error)),
        )
        self.assertEqual(started, [(True, None)])
        self.assertIsNotNone(coordinator.session)
        self.assertEqual(self.seconds(), HOUR)

    def test_a_session_that_just_ended_is_closed_before_the_next_game(self):
        coordinator = self.win.netplay
        coordinator.session = {"role": netplay.HOST, "peer": "A", "joined": True, "end": None}
        with mock.patch.object(coordinator, "poll_session") as poll_session:
            self.play(TEN_MINUTES, self.rom(index=1))
        # Its last log lines are read first, as the poll does.
        poll_session.assert_called_once_with()
        self.assertIsNone(coordinator.session)
        self.assertEqual(self.seconds(), HOUR)


if __name__ == "__main__":
    unittest.main()
