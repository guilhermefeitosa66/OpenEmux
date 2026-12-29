import errno
import os
import struct
import unittest
from unittest import mock
from unittest.mock import patch

from openemux.core.gamepad_reader import (
    ABS_HAT0X,
    BTN_GAMEPAD,
    EV_ABS,
    EV_KEY,
    INPUT_EVENT_FORMAT,
)

ABS_HAT0Y = ABS_HAT0X + 1
from openemux.core.ui_gamepad import (
    IDLE_POLL,
    STATEFUL_ACTIONS,
    NAV_TOKEN_ACTIONS,
    GamepadNavigator,
    HoldClock,
    NavTokenTracker,
    OpenPad,
    RepeatClock,
    REPEATABLE_ACTIONS,
    action_for_token,
)
from tests.platform_marks import linux_only


_SANDBOX_PATCHES = []


def setUpModule():
    # Every reader test runs as if outside a sandbox: run from a Flatpak'd
    # IDE terminal, the real /.flatpak-info would turn "no_gamepad" into
    # "sandbox_no_input" under tests that are not about it (issue 1001).
    for target in ("openemux.core.gamepad_reader.sandbox_hides_input",
                   "openemux.core.ui_gamepad.sandbox_hides_input"):
        patcher = mock.patch(target, return_value=False)
        patcher.start()
        _SANDBOX_PATCHES.append(patcher)


def tearDownModule():
    while _SANDBOX_PATCHES:
        _SANDBOX_PATCHES.pop().stop()


# A typical pad: 11 buttons from BTN_GAMEPAD (indices 0..10), left/right
# sticks + triggers (axes 0..5 after hat exclusion) and one hat.
KEY_CODES = list(range(BTN_GAMEPAD, BTN_GAMEPAD + 11))
ABS_CODES = [0, 1, 2, 3, 4, 5, ABS_HAT0X, ABS_HAT0Y]


def make_tracker():
    return NavTokenTracker(KEY_CODES, ABS_CODES)


class ActionMapTests(unittest.TestCase):
    def test_confirm_back_context_favorite(self):
        self.assertEqual(action_for_token("0"), "confirm")
        self.assertEqual(action_for_token("1"), "back")
        self.assertEqual(action_for_token("2"), "context")
        self.assertEqual(action_for_token("3"), "favorite")

    def test_start_confirms_and_shoulders_switch_console(self):
        # Start opens the on-screen keyboard and Guide toggles TV mode (issue 914).
        self.assertEqual(action_for_token("7"), "search")
        self.assertEqual(action_for_token("8"), "big_picture")
        self.assertEqual(action_for_token("4"), "prev_console")
        self.assertEqual(action_for_token("5"), "next_console")

    def test_dpad_and_left_stick_are_directions(self):
        for token, action in (
            ("h0up", "up"), ("h0down", "down"), ("h0left", "left"), ("h0right", "right"),
            ("-1", "up"), ("+1", "down"), ("-0", "left"), ("+0", "right"),
        ):
            self.assertEqual(action_for_token(token), action)

    def test_the_right_stick_steers_like_the_left_one(self):
        for token, action in (
            ("-4", "up"), ("+4", "down"), ("-3", "left"), ("+3", "right"),
        ):
            with self.subTest(token=token):
                self.assertEqual(action_for_token(token), action)

    def test_the_triggers_are_not_directions(self):
        """Axes 2 and 5 are L2/R2: the range modifier when pressed (issue
        #78), and still nothing at rest -- a resting trigger reading as a held
        control was the original hazard."""
        for token in ("+2", "+5"):
            with self.subTest(token=token):
                self.assertEqual(action_for_token(token), "range")
        for token in ("-2", "-5"):
            with self.subTest(token=token):
                self.assertIsNone(action_for_token(token))

    def test_select_opens_the_window_menu(self):
        self.assertEqual(action_for_token("6"), "menu")

    def test_unknown_token_is_none(self):
        self.assertIsNone(action_for_token("9"))
        self.assertIsNone(action_for_token(""))
        self.assertIsNone(action_for_token(None))

    def test_only_directions_repeat(self):
        self.assertEqual(REPEATABLE_ACTIONS, {"up", "down", "left", "right"})
        for token in ("0", "1", "2", "3", "4", "5", "6", "7"):
            self.assertNotIn(NAV_TOKEN_ACTIONS[token], REPEATABLE_ACTIONS)


class NavTokenTrackerTests(unittest.TestCase):
    def test_button_press_and_release(self):
        tracker = make_tracker()
        self.assertEqual(tracker.feed(EV_KEY, BTN_GAMEPAD, 1), [("0", True)])
        self.assertEqual(tracker.feed(EV_KEY, BTN_GAMEPAD, 0), [("0", False)])

    def test_kernel_autorepeat_is_ignored(self):
        tracker = make_tracker()
        tracker.feed(EV_KEY, BTN_GAMEPAD, 1)
        self.assertEqual(tracker.feed(EV_KEY, BTN_GAMEPAD, 2), [])

    def test_release_without_press_is_silent(self):
        tracker = make_tracker()
        self.assertEqual(tracker.feed(EV_KEY, BTN_GAMEPAD, 0), [])

    def test_unknown_keycode_is_silent(self):
        tracker = make_tracker()
        self.assertEqual(tracker.feed(EV_KEY, 0x1234, 1), [])

    def test_hat_press_and_center(self):
        tracker = make_tracker()
        self.assertEqual(tracker.feed(EV_ABS, ABS_HAT0Y, -1), [("h0up", True)])
        self.assertEqual(tracker.feed(EV_ABS, ABS_HAT0Y, 0), [("h0up", False)])

    def test_hat_flip_releases_then_presses(self):
        tracker = make_tracker()
        tracker.feed(EV_ABS, ABS_HAT0X, -1)
        self.assertEqual(
            tracker.feed(EV_ABS, ABS_HAT0X, 1),
            [("h0left", False), ("h0right", True)],
        )

    def test_hat_axes_are_independent(self):
        tracker = make_tracker()
        self.assertEqual(tracker.feed(EV_ABS, ABS_HAT0X, 1), [("h0right", True)])
        self.assertEqual(tracker.feed(EV_ABS, ABS_HAT0Y, -1), [("h0up", True)])
        self.assertEqual(tracker.feed(EV_ABS, ABS_HAT0X, 0), [("h0right", False)])

    def test_axis_press_hysteresis_and_release(self):
        tracker = make_tracker()
        # Inside the deadzone: nothing.
        self.assertEqual(tracker.feed(EV_ABS, 1, 4000), [])
        # Past the threshold: press...
        self.assertEqual(tracker.feed(EV_ABS, 1, 30000), [("+1", True)])
        # ...held past threshold: no repeat from the tracker itself...
        self.assertEqual(tracker.feed(EV_ABS, 1, 32000), [])
        # ...back inside the deadzone: release.
        self.assertEqual(tracker.feed(EV_ABS, 1, 100), [("+1", False)])

    def test_axis_swing_across_zero(self):
        tracker = make_tracker()
        tracker.feed(EV_ABS, 0, 30000)
        self.assertEqual(
            tracker.feed(EV_ABS, 0, -30000),
            [("+0", False), ("-0", True)],
        )

    def test_release_all_forgets_held_state(self):
        tracker = make_tracker()
        tracker.feed(EV_KEY, BTN_GAMEPAD, 1)
        tracker.feed(EV_ABS, ABS_HAT0Y, 1)
        tracker.release_all()
        self.assertEqual(tracker.feed(EV_KEY, BTN_GAMEPAD, 0), [])
        self.assertEqual(tracker.feed(EV_ABS, ABS_HAT0Y, 0), [])


class FakeClock:
    def __init__(self):
        self.value = 100.0

    def advance(self, seconds):
        self.value += seconds

    def __call__(self):
        return self.value


class RepeatClockTests(unittest.TestCase):
    def setUp(self):
        self.time = FakeClock()
        self.clock = RepeatClock(delay=0.4, interval=0.12, now=self.time)

    def test_no_repeat_before_delay(self):
        self.clock.press("down")
        self.time.advance(0.39)
        self.assertEqual(self.clock.due_actions(), [])

    def test_repeats_after_delay_then_interval(self):
        self.clock.press("down")
        self.time.advance(0.4)
        self.assertEqual(self.clock.due_actions(), ["down"])
        self.time.advance(0.12)
        self.assertEqual(self.clock.due_actions(), ["down"])
        self.time.advance(0.05)
        self.assertEqual(self.clock.due_actions(), [])

    def test_release_stops_repeat(self):
        self.clock.press("down")
        self.clock.release("down")
        self.time.advance(10)
        self.assertEqual(self.clock.due_actions(), [])
        self.assertIsNone(self.clock.next_deadline())

    def test_next_deadline_tracks_earliest(self):
        self.clock.press("down")
        self.time.advance(0.1)
        self.clock.press("right")
        deadline = self.clock.next_deadline()
        self.assertAlmostEqual(deadline, 0.3, places=6)

    def test_clear_drops_everything(self):
        self.clock.press("down")
        self.clock.press("right")
        self.clock.clear()
        self.time.advance(10)
        self.assertEqual(self.clock.due_actions(), [])


class HoldClockTests(unittest.TestCase):
    """Tap vs long-press for Ⓐ (issue #78: hold enters selection mode)."""

    def setUp(self):
        self.time = FakeClock()
        self.clock = HoldClock(delay=0.5, now=self.time)

    def test_quick_release_is_a_tap(self):
        self.clock.press("confirm")
        self.time.advance(0.2)
        self.assertEqual(self.clock.due_actions(), [])
        # Released before the delay: the tap should still fire.
        self.assertTrue(self.clock.release("confirm"))

    def test_long_press_fires_the_hold_once_and_swallows_the_tap(self):
        self.clock.press("confirm")
        self.time.advance(0.6)
        self.assertEqual(self.clock.due_actions(), ["confirm"])
        # Only once, however long it stays held.
        self.time.advance(5)
        self.assertEqual(self.clock.due_actions(), [])
        # The release must not fire the tap on top of the hold.
        self.assertFalse(self.clock.release("confirm"))

    def test_a_new_press_after_a_hold_starts_clean(self):
        self.clock.press("confirm")
        self.time.advance(0.6)
        self.clock.due_actions()
        self.clock.release("confirm")
        self.clock.press("confirm")
        self.time.advance(0.1)
        self.assertTrue(self.clock.release("confirm"))

    def test_next_deadline_and_clear(self):
        self.assertIsNone(self.clock.next_deadline())
        self.clock.press("confirm")
        self.assertAlmostEqual(self.clock.next_deadline(), 0.5, places=6)
        self.clock.clear()
        self.assertIsNone(self.clock.next_deadline())
        self.time.advance(10)
        self.assertEqual(self.clock.due_actions(), [])


class SuspendGuardTests(unittest.TestCase):
    """A failing suspend check must not take the reader thread down (#223).

    ``should_suspend`` reaches into the window and the runtime manager, and
    ``_run`` is a bare thread: nothing above it catches. One
    ``AttributeError`` from the game-exit race ended navigation for the rest
    of the session, with only a line in the startup log to show for it.
    """

    def _navigator(self, should_suspend):
        return GamepadNavigator(on_action=lambda action: None,
                                should_suspend=should_suspend)

    def test_a_raising_check_reads_as_suspended(self):
        def _boom():
            raise AttributeError("'NoneType' object has no attribute 'poll'")

        nav = self._navigator(_boom)
        with self.assertLogs("openemux.core.ui_gamepad", level="WARNING"):
            self.assertTrue(nav._suspended())
        # And again: one failure must not latch anything off.
        with self.assertLogs("openemux.core.ui_gamepad", level="WARNING"):
            self.assertTrue(nav._suspended())

    def test_a_recovering_check_resumes_navigation(self):
        calls = []

        def _flaky():
            calls.append(None)
            if len(calls) == 1:
                raise RuntimeError("transient")
            return False

        nav = self._navigator(_flaky)
        with self.assertLogs("openemux.core.ui_gamepad", level="WARNING"):
            self.assertTrue(nav._suspended())
        self.assertFalse(nav._suspended())

    def test_a_normal_check_is_passed_through(self):
        self.assertFalse(self._navigator(lambda: False)._suspended())
        self.assertTrue(self._navigator(lambda: True)._suspended())

    def test_no_callback_means_never_suspended(self):
        nav = GamepadNavigator(on_action=lambda action: None)
        self.assertFalse(nav._suspended())


def _never_close_the_fake_descriptor(case):
    """Keep the loop's closes away from the process's real descriptors.

    These tests hand the reader a made-up descriptor number (7) for a pad
    that does not exist, and the loop closes its pads when it ends. With the
    real ``os.close`` that closed whatever the process had open as 7, behind
    its owner's back: the next file opened took the number while the owner
    still used it, and in a single long run every window test after this file
    read playlists and sources with their head missing (issue 1092). Tests
    that check the close patch it again.
    """
    patcher = patch("openemux.core.ui_gamepad.os.close")
    case.closed = patcher.start()
    case.addCleanup(patcher.stop)


class _FakeDevice:
    def __init__(self, name, event_path):
        self.name = name
        self.event_path = event_path
        self.js_path = None
        self.key_codes = KEY_CODES
        self.abs_codes = ABS_CODES


@linux_only("it opens /dev/input nodes and select()s on them")
class HotplugScanTests(unittest.TestCase):
    """A second pad plugged in next to a working one has to be picked up.

    ``_open_pads`` used to run only while nothing was open, so the rescan never
    happened once a pad was connected: the second controller was invisible to
    UI navigation until the first was unplugged (#223).
    """

    def setUp(self):
        self.opened = []
        self.devices = [_FakeDevice("Pad One", "/dev/input/event20")]

        # Captured before the patch: patching os.open on the module patches
        # the shared os module, so calling it again would recurse.
        real_open = os.open

        def _fake_open(path, flags):
            self.opened.append(path)
            # A real fd, so _close_all has something valid to close.
            return real_open(os.devnull, os.O_RDONLY)

        self._patches = [
            patch("openemux.core.ui_gamepad.list_gamepads", lambda: list(self.devices)),
            patch("openemux.core.ui_gamepad.os.open", _fake_open),
            patch("openemux.core.ui_gamepad._read_axis_ranges", lambda fd, codes: {}),
        ]
        for entry in self._patches:
            entry.start()
        self.addCleanup(lambda: [entry.stop() for entry in self._patches])
        self.nav = GamepadNavigator(on_action=lambda action: None)

    def test_a_rescan_adds_a_new_pad_without_reopening_the_old_one(self):
        pads = self.nav._open_pads()
        self.assertEqual(self.opened, ["/dev/input/event20"])
        self.assertEqual([pad.name for pad in pads.values()], ["Pad One"])

        self.devices.append(_FakeDevice("Pad Two", "/dev/input/event21"))
        held = {pad.path for pad in pads.values()}
        added = self.nav._open_pads(held)

        self.assertEqual([pad.name for pad in added.values()], ["Pad Two"])
        self.assertEqual(self.opened, ["/dev/input/event20", "/dev/input/event21"])
        self.nav._close_all(pads)
        self.nav._close_all(added)

    def test_a_rescan_with_nothing_new_opens_nothing(self):
        pads = self.nav._open_pads()
        again = self.nav._open_pads({pad.path for pad in pads.values()})

        self.assertEqual(again, {})
        self.assertEqual(self.opened, ["/dev/input/event20"])
        self.nav._close_all(pads)


class ReadErrorTests(unittest.TestCase):
    """An unexpected errno drops the descriptor instead of spinning (#223).

    Returning True left the fd in the select set: select reports it readable,
    the read raises, and around again at full speed on one core.
    """

    def setUp(self):
        self.nav = GamepadNavigator(on_action=lambda action: None)
        self.pads = {7: OpenPad(make_tracker(), "Pad One", "/dev/input/event20")}

    def _read_raising(self, errno_value):
        with patch("openemux.core.ui_gamepad.os.read",
                   side_effect=OSError(errno_value, "boom")):
            return self.nav._read_fd(7, self.pads, RepeatClock(), HoldClock(), False)

    def test_a_device_that_went_away_is_dropped(self):
        self.assertFalse(self._read_raising(errno.ENODEV))

    def test_an_unexpected_errno_is_dropped_too(self):
        with self.assertLogs("openemux.core.ui_gamepad", level="WARNING"):
            self.assertFalse(self._read_raising(errno.EINVAL))

    def test_try_again_keeps_the_descriptor(self):
        with patch("openemux.core.ui_gamepad.os.read", side_effect=BlockingIOError):
            self.assertTrue(
                self.nav._read_fd(7, self.pads, RepeatClock(), HoldClock(), False)
            )


@linux_only("it drives the evdev reader through select() on a file")
class StaleSuspendFlagTests(unittest.TestCase):
    """The suspend flag is re-read after select(), not before it (#223).

    ``select()`` blocks for up to 200 ms and the events it reports arrived
    *during* that wait. Deciding with the value snapshotted beforehand meant a
    button pressed within that window of an input capture starting was both
    bound by the capture and acted on by the UI -- the double-handling
    exclusive capture exists to prevent.

    The fakes put the flip exactly inside ``select()``, which is the interleave
    that a real capture starting mid-wait produces.
    """

    #: Token "4" -> prev_console: not repeatable, not stateful, not holdable,
    #: so a press emits its action immediately and nothing else can mask it.
    PRESS_CODE = BTN_GAMEPAD + 4

    def _drive_one_pass(self, flip_during_select, before_run=None):
        actions = []
        suspended = [False]
        real_open = os.open

        press = struct.pack(INPUT_EVENT_FORMAT, 0, 0, EV_KEY, self.PRESS_CODE, 1)
        delivered = []

        nav = GamepadNavigator(
            on_action=actions.append,
            should_suspend=lambda: suspended[0],
        )

        selects = []

        def _fake_select(rlist, wlist, xlist, timeout):
            selects.append(timeout)
            if len(selects) > 1:
                # One pass with a press in it is all this needs. Cancelling
                # here rather than in the read keeps _emit alive for the
                # iteration under test -- it drops callbacks once cancelled.
                nav._cancel.set()
                return ([], [], [])
            if flip_during_select:
                suspended[0] = True
            return (list(rlist), [], [])

        def _fake_read(fd, size):
            if delivered:
                raise BlockingIOError
            delivered.append(fd)
            return press

        with patch("openemux.core.ui_gamepad.list_gamepads",
                   lambda: [_FakeDevice("Pad One", "/dev/input/event20")]), \
             patch("openemux.core.ui_gamepad.os.open",
                   lambda path, flags: real_open(os.devnull, os.O_RDONLY)), \
             patch("openemux.core.ui_gamepad._read_axis_ranges", lambda fd, codes: {}), \
             patch("openemux.core.ui_gamepad.select.select", _fake_select), \
             patch("openemux.core.ui_gamepad.os.read", _fake_read):
            if before_run is not None:
                before_run(nav)
            nav._run()

        self.assertEqual(len(delivered), 1, "the press was never read")
        return actions

    def test_a_press_arriving_during_the_wait_is_dropped_once_suspended(self):
        self.assertEqual(self._drive_one_pass(flip_during_select=True), [])

    def test_the_same_press_is_acted_on_while_not_suspended(self):
        self.assertEqual(self._drive_one_pass(flip_during_select=False),
                         ["prev_console"])

    def test_a_suspension_starting_forgets_the_pause_gesture(self):
        # The chord that opened the pause menu is let go while the menu shows,
        # unseen by the trigger; back in the game, half of it must not fire
        # again (issue 957).
        from openemux.core.pause_trigger import START, SELECT, START_SELECT

        navs = []

        def _open_the_menu_with_the_chord(nav):
            nav._watch_game = lambda: True  # a game runs in Big Picture
            nav.pause_trigger.set_mode(START_SELECT)
            nav.pause_trigger.feed(START, True, 0.0)
            self.assertTrue(nav.pause_trigger.feed(SELECT, True, 0.0))
            navs.append(nav)

        self._drive_one_pass(flip_during_select=True, before_run=_open_the_menu_with_the_chord)
        trigger = navs[0].pause_trigger
        self.assertFalse(trigger.feed(START, True, 1.0))
        self.assertFalse(trigger.feed(START, False, 1.1))
        self.assertFalse(trigger.feed(START, True, 1.2))


class TheNavigatorLifecycleTests(unittest.TestCase):
    def test_starting_runs_the_reader_on_a_thread_of_its_own(self):
        nav = GamepadNavigator(on_action=lambda action: None)
        with patch.object(GamepadNavigator, "_run"):
            nav.start()
            nav.stop()

    def test_a_second_start_does_not_add_a_second_thread(self):
        nav = GamepadNavigator(on_action=lambda action: None)
        with patch("openemux.core.ui_gamepad.threading.Thread") as thread:
            nav.start()
            nav.start()
            nav.stop()
        thread.assert_called_once()


class TheConfirmCancelSwapTests(unittest.TestCase):
    """Issue 914: Nintendo-style confirm on the east button, when asked for."""

    def setUp(self):
        self.actions = []
        self.nav = GamepadNavigator(on_action=self.actions.append)

    def test_off_by_default_the_south_button_confirms(self):
        self.assertEqual(self.nav.action_for("0"), "confirm")
        self.assertEqual(self.nav.action_for("1"), "back")

    def test_on_the_two_trade_places_and_nothing_else_moves(self):
        self.nav.swap_confirm_cancel = True
        self.assertEqual(self.nav.action_for("0"), "back")
        self.assertEqual(self.nav.action_for("1"), "confirm")
        self.assertEqual(self.nav.action_for("2"), "context")
        self.assertIsNone(self.nav.action_for("nope"))

    def test_the_dispatch_goes_through_the_swap(self):
        self.nav.swap_confirm_cancel = True
        self.nav._dispatch("1", True, RepeatClock(), HoldClock(), False)
        self.nav._dispatch("1", False, RepeatClock(), HoldClock(), False)
        self.assertIn("confirm", self.actions)


class TheTriggerEdgesTests(unittest.TestCase):
    """The triggers are the pad's Shift: both edges matter (issue #78)."""

    def setUp(self):
        self.actions = []
        self.nav = GamepadNavigator(on_action=self.actions.append)

    def _dispatch(self, token, pressed, suspended=False):
        self.nav._dispatch(token, pressed, RepeatClock(), HoldClock(), suspended)

    def test_a_token_no_action_maps_to_is_dropped(self):
        self._dispatch("not-a-token", True)
        self.assertEqual(self.actions, [])

    def test_a_held_trigger_reports_both_edges(self):
        stateful = next(iter(STATEFUL_ACTIONS))
        token = next(
            token for token, action in NAV_TOKEN_ACTIONS.items() if action == stateful
        )
        self._dispatch(token, True)
        self._dispatch(token, False)
        self.assertEqual(self.actions[0], f"{stateful}_on")
        self.assertEqual(self.actions[-1], f"{stateful}_off")

    def test_each_trigger_also_reports_its_press(self):
        # Issue 1534: the left trigger steps back, the right one forward,
        # on the press only; the held state is reported as before.
        self._dispatch("+2", True)
        self._dispatch("+2", False)
        self._dispatch("+5", True)
        self._dispatch("+5", False)
        self.assertEqual(
            self.actions,
            ["range_on", "prev_section", "range_off", "range_on", "next_section", "range_off"],
        )

    def test_a_trigger_is_not_reported_while_suspended(self):
        stateful = next(iter(STATEFUL_ACTIONS))
        token = next(
            token for token, action in NAV_TOKEN_ACTIONS.items() if action == stateful
        )
        self._dispatch(token, True, suspended=True)
        self.assertEqual(self.actions, [])


@linux_only("it opens /dev/input nodes")
class OpeningThePadsTests(unittest.TestCase):
    def test_a_pad_with_no_event_node_is_skipped(self):
        nav = GamepadNavigator(on_action=lambda action: None)
        device = _FakeDevice("Pad", None)
        with patch("openemux.core.ui_gamepad.list_gamepads", lambda: [device]):
            self.assertEqual(nav._open_pads(set()), {})

    def test_a_pad_already_open_is_not_opened_twice(self):
        nav = GamepadNavigator(on_action=lambda action: None)
        device = _FakeDevice("Pad", "/dev/input/event20")
        with patch("openemux.core.ui_gamepad.list_gamepads", lambda: [device]):
            self.assertEqual(nav._open_pads({"/dev/input/event20"}), {})

    def test_a_node_that_cannot_be_opened_is_skipped(self):
        nav = GamepadNavigator(on_action=lambda action: None)
        device = _FakeDevice("Pad", "/dev/input/event20")
        with patch("openemux.core.ui_gamepad.list_gamepads", lambda: [device]), patch(
            "openemux.core.ui_gamepad.os.open", side_effect=PermissionError()
        ):
            self.assertEqual(nav._open_pads(set()), {})

    def test_a_descriptor_that_will_not_close_is_dropped_anyway(self):
        nav = GamepadNavigator(on_action=lambda action: None)
        pads = {7: OpenPad(make_tracker(), "Pad", "/dev/input/event20")}
        with patch("openemux.core.ui_gamepad.os.close", side_effect=OSError("EBADF")):
            nav._close_all(pads)
        self.assertEqual(pads, {})


@linux_only("it drives the evdev reader loop")
class TheReaderLoopTests(unittest.TestCase):
    """The loop, run for exactly one turn rather than on its own thread."""

    def setUp(self):
        _never_close_the_fake_descriptor(self)
        self.actions = []
        self.connected = []
        self.disconnected = []
        self.active = []
        self.suspended = [False]
        self.nav = GamepadNavigator(
            on_action=self.actions.append,
            on_connected=self.connected.append,
            on_disconnected=lambda: self.disconnected.append(1),
            on_active=self.active.append,
            should_suspend=lambda: self.suspended[0],
        )

    def _stop_after_one_turn(self):
        def _wait(_timeout):
            self.nav._cancel.set()
            return True

        return patch.object(self.nav._cancel, "wait", _wait)

    def _select_once(self, readable):
        """Answer select() once, and end the loop with the same call.

        A turn that has a pad open blocks in select() rather than in wait(),
        so that is where the run has to be stopped.
        """

        def _select(_r, _w, _x, _timeout):
            self.nav._cancel.set()
            return (readable, [], [])

        return patch("openemux.core.ui_gamepad.select.select", _select)

    def _pads_once(self, pads):
        """Report ``pads`` the first time the loop scans, nothing after."""
        found = [pads]

        def _open(_navigator, _already_open):
            return found.pop(0) if found else {}

        return patch.object(GamepadNavigator, "_open_pads", _open)

    def test_with_no_pad_at_all_the_loop_waits_for_one(self):
        with patch.object(GamepadNavigator, "_open_pads", return_value={}):
            with self._stop_after_one_turn():
                self.nav._run()
        self.assertEqual(self.actions, [])

    def test_a_flatpak_without_the_input_devices_says_so_once_in_the_log(self):
        # Issue 1001: nothing on screen can say it, so the log does, with the
        # command that gives the access back -- once per run of the app, not
        # once per navigator (Big Picture builds its own).
        from openemux.core import ui_gamepad

        warned = patch.object(ui_gamepad, "_sandbox_warned", False)
        warned.start()
        self.addCleanup(warned.stop)
        with patch(
            "openemux.core.ui_gamepad.sandbox_hides_input", return_value=True
        ), patch.object(GamepadNavigator, "_open_pads", return_value={}):
            with self.assertLogs("openemux.core.ui_gamepad", level="WARNING") as logs:
                with self._stop_after_one_turn():
                    self.nav._run()
                self.nav._cancel.clear()
                with self._stop_after_one_turn():
                    self.nav._run()
                ui_gamepad.logger.warning("sentinel")
        self.assertEqual(len(logs.records), 2)
        self.assertIn("--device=all", logs.output[0])
        self.assertIn("sentinel", logs.output[1])

    def test_the_first_pad_found_is_announced_by_name(self):
        pads = {7: OpenPad(make_tracker(), "Pad One", "/dev/input/event20")}
        with self._pads_once(pads), self._select_once([]):
            self.nav._run()
        self.assertEqual(self.connected, ["Pad One"])

    def test_every_pad_the_scan_finds_is_announced_by_name(self):
        # Two pads on one machine: announcing only the first in /proc order
        # showed the wrong name in the toast and never named the other one.
        pads = {
            7: OpenPad(make_tracker(), "Pad One", "/dev/input/event20"),
            8: OpenPad(make_tracker(), "Pad Two", "/dev/input/event21"),
        }
        with self._pads_once(pads), self._select_once([]):
            self.nav._run()
        self.assertEqual(self.connected, ["Pad One", "Pad Two"])

    def test_a_pad_plugged_in_next_to_a_working_one_is_announced(self):
        # The hotplug the rescan exists for (#223): the first pad is already
        # open and announced when the second one appears.
        found = [
            {7: OpenPad(make_tracker(), "Pad One", "/dev/input/event20")},
            {8: OpenPad(make_tracker(), "Pad Two", "/dev/input/event21")},
        ]

        def _open(_navigator, _already_open):
            return found.pop(0) if found else {}

        selects = []

        def _select(_r, _w, _x, _timeout):
            selects.append(1)
            if len(selects) >= 2:
                self.nav._cancel.set()
            return ([], [], [])

        with patch.object(GamepadNavigator, "_open_pads", _open), patch(
            "openemux.core.ui_gamepad.select.select", _select
        ), patch("openemux.core.ui_gamepad.RESCAN_INTERVAL", 0):
            self.nav._run()
        self.assertEqual(self.connected, ["Pad One", "Pad Two"])

    def _run_turns(self, scans, turns):
        """Run the loop with a rescan every turn: ``scans`` feeds the scans,
        ``turns`` what each select() does (an exception, or the ready fds)."""
        scans, turns = list(scans), list(turns)

        def _open(_navigator, _already_open):
            return scans.pop(0) if scans else {}

        def _select(_r, _w, _x, _timeout):
            answer = turns.pop(0)
            if not turns:
                self.nav._cancel.set()
            if isinstance(answer, Exception):
                raise answer
            return (answer, [], [])

        with patch.object(GamepadNavigator, "_open_pads", _open), patch(
            "openemux.core.ui_gamepad.select.select", _select
        ), patch("openemux.core.ui_gamepad.RESCAN_INTERVAL", 0), patch(
            "openemux.core.ui_gamepad.os.close"
        ):
            self.nav._run()

    def test_a_pad_reopened_after_a_failed_read_is_not_announced_again(self):
        # Still plugged in: the scan lists it, so it never left.
        self.nav._listed = {("/dev/input/event20", "Pad One")}
        self._run_turns(
            [
                {7: OpenPad(make_tracker(), "Pad One", "/dev/input/event20")},
                {8: OpenPad(make_tracker(), "Pad One", "/dev/input/event20")},
            ],
            [OSError("EBADF"), []],
        )
        self.assertEqual(self.connected, ["Pad One"])

    def test_a_pad_that_left_and_came_back_is_announced_again(self):
        self._run_turns(
            [
                {7: OpenPad(make_tracker(), "Pad One", "/dev/input/event20")},
                {8: OpenPad(make_tracker(), "Pad One", "/dev/input/event20")},
            ],
            [OSError("EBADF"), []],
        )
        self.assertEqual(self.connected, ["Pad One", "Pad One"])

    def test_the_first_pad_found_is_the_one_in_hand(self):
        pads = {
            7: OpenPad(make_tracker(), "Pad One", "/dev/input/event20"),
            8: OpenPad(make_tracker(), "Pad Two", "/dev/input/event21"),
        }
        self._run_turns([pads], [[]])
        self.assertEqual(self.active, ["Pad One"])

    def test_the_pad_in_hand_going_away_hands_over_to_the_one_left(self):
        pads = {
            7: OpenPad(make_tracker(), "Pad One", "/dev/input/event20"),
            8: OpenPad(make_tracker(), "Pad Two", "/dev/input/event21"),
        }
        with patch.object(GamepadNavigator, "_read_fd", return_value=False):
            self._run_turns([pads], [[7], []])
        self.assertEqual(self.active, ["Pad One", "Pad Two"])
        self.assertEqual(self.disconnected, [])

    def test_a_press_puts_its_pad_in_hand(self):
        pads = {
            7: OpenPad(make_tracker(), "Pad One", "/dev/input/event20"),
            8: OpenPad(make_tracker(), "Pad Two", "/dev/input/event21"),
        }
        press = struct.pack(INPUT_EVENT_FORMAT, 0, 0, EV_KEY, KEY_CODES[0], 1)
        with patch("openemux.core.ui_gamepad.os.read", return_value=press):
            self.nav._read_fd(8, pads, RepeatClock(), HoldClock(), True)
            self.assertEqual(self.active, [], "a press during a game is the game's")
            pads[8].tracker.release_all()
            self.nav._read_fd(8, pads, RepeatClock(), HoldClock(), False)
        self.assertEqual(self.active, ["Pad Two"])

    def test_a_select_that_fails_drops_every_descriptor(self):
        pads = {7: OpenPad(make_tracker(), "Pad One", "/dev/input/event20")}

        def _select(_r, _w, _x, _timeout):
            self.nav._cancel.set()
            raise OSError("EBADF")

        with self._pads_once(pads), patch(
            "openemux.core.ui_gamepad.select.select", _select
        ), patch("openemux.core.ui_gamepad.os.close") as close:
            self.nav._run()
        self.assertEqual(self.connected, ["Pad One"])
        close.assert_called_once_with(7)

    def test_a_pad_that_goes_away_mid_read_is_closed_and_dropped(self):
        pads = {7: OpenPad(make_tracker(), "Pad One", "/dev/input/event20")}
        with self._pads_once(pads), self._select_once([7]), patch.object(
            GamepadNavigator, "_read_fd", return_value=False
        ), patch("openemux.core.ui_gamepad.os.close") as close:
            self.nav._run()
        close.assert_called_once_with(7)


@linux_only("it maps evdev tokens to UI actions")
class WhatOneButtonTransitionDoesTests(unittest.TestCase):
    """The same decisions the device tests make with a real pad.

    `tests/test_ui_gamepad_device.py` drives these through uinput, which needs
    a writable /dev/uinput -- a CI runner has none, and the branches would go
    unexercised exactly where nobody is watching. Here they are reached by
    handing the dispatcher one transition at a time.
    """

    def setUp(self):
        self.actions = []
        self.nav = GamepadNavigator(on_action=self.actions.append)
        self.repeat = RepeatClock()
        self.hold = HoldClock()

    def _dispatch(self, token, pressed, suspended=False):
        self.nav._dispatch(token, pressed, self.repeat, self.hold, suspended)

    def test_a_direction_held_starts_repeating_and_fires_at_once(self):
        self._dispatch("h0down", True)
        self.assertEqual(self.actions, ["down"])
        self.assertIsNotNone(self.repeat.next_deadline())

    def test_letting_the_direction_go_stops_the_repeat(self):
        self._dispatch("h0down", True)
        self._dispatch("h0down", False)
        self.assertIsNone(self.repeat.next_deadline())

    def test_a_holdable_button_waits_for_the_release_before_it_fires(self):
        # Ⓐ can mean "launch" or, held, "enter selection mode" -- so the tap
        # cannot fire until the button comes back up (issue #78).
        self._dispatch("0", True)
        self.assertEqual(self.actions, [])
        self.assertIsNotNone(self.hold.next_deadline())

        self._dispatch("0", False)
        self.assertEqual(self.actions, ["confirm"])

    def test_a_button_released_while_suspended_fires_nothing(self):
        self._dispatch("0", True)
        self._dispatch("0", False, suspended=True)
        self.assertEqual(self.actions, [])

    def test_a_button_pressed_while_suspended_is_dropped(self):
        self._dispatch("1", True, suspended=True)
        self.assertEqual(self.actions, [])

    def test_a_plain_button_fires_on_the_press_and_does_not_repeat(self):
        self._dispatch("1", True)
        self._dispatch("1", False)
        self.assertEqual(self.actions, ["back"])
        self.assertIsNone(self.repeat.next_deadline())


@linux_only("it reads /dev/input event bytes")
class WhatTheReaderMakesOfATurnTests(unittest.TestCase):
    """The turn a real pad produces: kernel bytes in, actions and timing out."""

    def setUp(self):
        _never_close_the_fake_descriptor(self)
        self.actions = []
        self.suspended = [False]
        self.nav = GamepadNavigator(
            on_action=self.actions.append,
            should_suspend=lambda: self.suspended[0],
        )
        self.pads = {7: OpenPad(make_tracker(), "Pad One", "/dev/input/event20")}

    def _event(self, ev_type, code, value):
        """One evdev event, packed the way the kernel writes it."""
        return struct.pack(INPUT_EVENT_FORMAT, 0, 0, ev_type, code, value)

    def _read(self, data, repeat, hold, suspended=False):
        with patch("openemux.core.ui_gamepad.os.read", return_value=data):
            return self.nav._read_fd(7, self.pads, repeat, hold, suspended)

    def test_the_kernels_own_autorepeat_is_ignored(self):
        # value 2 is the kernel repeating a held key. The repeat clock here
        # paces its own, and honouring both would double every step.
        repeat, hold = RepeatClock(), HoldClock()
        self._read(self._event(EV_KEY, KEY_CODES[1], 1), repeat, hold)
        self._read(self._event(EV_KEY, KEY_CODES[1], 2), repeat, hold)
        self.assertEqual(self.actions, ["back"])

    def test_a_held_direction_gives_the_loop_a_deadline_to_wait_for(self):
        # The loop waits in select() until the repeat is due; without a
        # deadline it would sleep out the whole idle poll and the direction
        # would step at whatever rate that happens to be.
        repeat = RepeatClock()
        self._read(self._event(EV_ABS, ABS_HAT0Y, 1), repeat, HoldClock())
        self.assertEqual(self.actions, ["down"])
        self.assertIsNotNone(repeat.next_deadline())
        self.assertLess(repeat.next_deadline(), IDLE_POLL * 4)

    def test_letting_it_go_stops_the_repeat(self):
        repeat = RepeatClock()
        self._read(self._event(EV_ABS, ABS_HAT0Y, 1), repeat, HoldClock())
        self._read(self._event(EV_ABS, ABS_HAT0Y, 0), repeat, HoldClock())
        self.assertIsNone(repeat.next_deadline())

    def test_an_event_type_nothing_maps_is_dropped(self):
        # EV_SYN separates event packets; it carries no input of its own.
        self.assertTrue(
            self._read(self._event(0, 0, 0), RepeatClock(), HoldClock())
        )
        self.assertEqual(self.actions, [])

    def test_a_game_starting_mid_wait_releases_everything_held(self):
        # The suspend flag is read again after select() returns: a press that
        # arrived *during* the wait would otherwise reach both the game and
        # the library (issue #223).
        repeat, hold = RepeatClock(), HoldClock()
        self._read(self._event(EV_ABS, ABS_HAT0Y, 1), repeat, hold)
        self.suspended[0] = True
        found = [dict(self.pads)]

        def _open(_navigator, _already_open):
            return found.pop(0) if found else {}

        def _select(_r, _w, _x, _timeout):
            self.nav._cancel.set()
            return ([7], [], [])

        with patch.object(GamepadNavigator, "_open_pads", _open), patch(
            "openemux.core.ui_gamepad.select.select", _select
        ), patch.object(GamepadNavigator, "_read_fd", return_value=True):
            self.nav._run()

        self.assertEqual(self.actions, ["down"])


@linux_only("it drives the evdev reader loop")
class WhenTheLastPadIsUnpluggedTests(unittest.TestCase):
    """The disconnect is announced once, and the repeats stop with it."""

    def setUp(self):
        self.connected = []
        self.disconnected = []
        self.nav = GamepadNavigator(
            on_action=lambda action: None,
            on_connected=self.connected.append,
            on_disconnected=lambda: self.disconnected.append(1),
        )

    def test_the_pad_going_away_is_announced_once(self):
        # Turn one has the pad and announces it; select() then fails, which
        # drops every descriptor, so turn two is the one with nothing open.
        found = [{7: OpenPad(make_tracker(), "Pad One", "/dev/input/event20")}]

        def _open(_navigator, _already_open):
            return found.pop(0) if found else {}

        def _select(_r, _w, _x, _timeout):
            raise OSError("EBADF")

        def _wait(_timeout):
            # The loop parks here once there is nothing left to read.
            self.nav._cancel.set()
            return True

        with patch.object(GamepadNavigator, "_open_pads", _open), patch(
            "openemux.core.ui_gamepad.select.select", _select
        ), patch("openemux.core.ui_gamepad.os.close"), patch.object(
            self.nav._cancel, "wait", _wait
        ):
            self.nav._run()
        self.assertEqual(self.connected, ["Pad One"])
        self.assertEqual(self.disconnected, [1])


@linux_only("it reads /dev/input event bytes")
class WhatTheReaderMakesOfTheBytesTests(unittest.TestCase):
    def setUp(self):
        _never_close_the_fake_descriptor(self)
        self.actions = []
        self.nav = GamepadNavigator(on_action=self.actions.append)
        self.pads = {7: OpenPad(make_tracker(), "Pad One", "/dev/input/event20")}

    def _turns(self, *answers):
        """Answer select() once per turn, and end the run on the last one.

        A turn with a pad open blocks in select(), so that is the only place
        the loop can be stopped -- but stopping it on the *first* call would
        cut the turn short, and everything interesting happens after it.
        """
        remaining = list(answers)

        def _select(_r, _w, _x, _timeout):
            readable = remaining.pop(0)
            if not remaining:
                self.nav._cancel.set()
            return (readable, [], [])

        return _select

    def _found_once(self, pads):
        found = [pads]

        def _open(_navigator, _already_open):
            return found.pop(0) if found else {}

        return _open

    def test_an_empty_read_means_the_device_is_gone(self):
        # A device unplugged mid-read returns nothing rather than raising.
        with patch("openemux.core.ui_gamepad.os.read", return_value=b""):
            self.assertFalse(
                self.nav._read_fd(7, self.pads, RepeatClock(), HoldClock(), False)
            )

    def test_a_descriptor_that_will_not_close_is_dropped_anyway(self):
        # close() failing must not leave a dead pad in the select set.
        pads = {7: OpenPad(make_tracker(), "Pad One", "/dev/input/event20")}

        def _wait(_timeout):
            self.nav._cancel.set()
            return True

        with patch.object(
            GamepadNavigator, "_open_pads", self._found_once(pads)
        ), patch(
            "openemux.core.ui_gamepad.select.select", self._turns([7], [])
        ), patch.object(
            GamepadNavigator, "_read_fd", return_value=False
        ), patch(
            "openemux.core.ui_gamepad.os.close", side_effect=OSError("EBADF")
        ) as close, patch.object(self.nav._cancel, "wait", _wait):
            self.nav._run()
        close.assert_any_call(7)

    def test_a_repeat_that_comes_due_fires_and_paces_the_next_wait(self):
        # A direction held down: the loop wakes when the repeat is due rather
        # than on the idle poll, and fires it on the way round.
        pads = {7: OpenPad(make_tracker(), "Pad One", "/dev/input/event20")}
        fired = [["down"]]
        waits = []
        answer = self._turns([], [])

        def _select(readable, writable, exceptional, timeout):
            waits.append(timeout)
            return answer(readable, writable, exceptional, timeout)

        with patch.object(
            GamepadNavigator, "_open_pads", self._found_once(pads)
        ), patch(
            "openemux.core.ui_gamepad.select.select", _select
        ), patch.object(
            RepeatClock, "next_deadline", lambda _self: 0.01
        ), patch.object(
            RepeatClock, "due_actions", lambda _self: fired.pop(0) if fired else []
        ):
            self.nav._run()

        self.assertEqual(self.actions, ["down"])
        self.assertTrue(all(wait < IDLE_POLL for wait in waits))

    def test_a_long_press_becomes_a_hold_action(self):
        pads = {7: OpenPad(make_tracker(), "Pad One", "/dev/input/event20")}
        fired = [["confirm"]]

        with patch.object(
            GamepadNavigator, "_open_pads", self._found_once(pads)
        ), patch(
            "openemux.core.ui_gamepad.select.select", self._turns([], [])
        ), patch.object(
            HoldClock, "due_actions", lambda _self: fired.pop(0) if fired else []
        ):
            self.nav._run()
        self.assertIn("confirm_hold", self.actions)


if __name__ == "__main__":
    unittest.main()


@linux_only("it maps evdev tokens to UI actions")
class ThePauseGestureDuringAGameTests(unittest.TestCase):
    """Suspended for a game, the navigator still watches for the pause gesture (issue 957)."""

    def setUp(self):
        self.actions = []
        self.watching = [True]
        self.nav = GamepadNavigator(on_action=self.actions.append, watch_game=lambda: self.watching[0])
        self.repeat = RepeatClock()
        self.hold = HoldClock()

    def _dispatch(self, token, pressed, suspended=True):
        self.nav._dispatch(token, pressed, self.repeat, self.hold, suspended)

    def test_guide_while_suspended_opens_the_pause_menu_and_nothing_else(self):
        self._dispatch("0", True)
        self._dispatch("8", True)
        self.assertEqual(self.actions, ["pause_menu"])

    def test_not_watching_resets_and_drops(self):
        self.watching[0] = False
        self._dispatch("8", True)
        self.assertEqual(self.actions, [])

    def test_a_raising_watch_reads_as_not_watching(self):
        def _boom():
            raise RuntimeError("bug")

        nav = GamepadNavigator(on_action=self.actions.append, watch_game=_boom)
        with self.assertLogs("openemux.core.ui_gamepad", level="WARNING"):
            nav._dispatch("8", True, self.repeat, self.hold, True)
        self.assertEqual(self.actions, [])

    def test_the_hold_gesture_fires_from_the_loop_tick(self):
        from openemux.core.pause_trigger import HOLD_START

        self.nav.pause_trigger.set_mode(HOLD_START)
        with patch("openemux.core.ui_gamepad.time.monotonic", return_value=100.0):
            self._dispatch("7", True)
        with patch("openemux.core.ui_gamepad.time.monotonic", return_value=101.0):
            self.nav._watch_tick(True)
            self.nav._watch_tick(False)  # not suspended: nothing to watch
        self.assertEqual(self.actions, ["pause_menu"])

    def test_without_a_watch_callback_nothing_is_watched(self):
        nav = GamepadNavigator(on_action=self.actions.append)
        nav._dispatch("8", True, self.repeat, self.hold, True)
        self.assertEqual(self.actions, [])
