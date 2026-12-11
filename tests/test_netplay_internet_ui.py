"""Playing together over the internet: the dialogs and the coordinator (issue 1283).

The coordinator runs against the fake window of ``test_netplay_ui``, with the
relay, the lobby and the bridges replaced by fakes: nothing reaches the
network, and no RetroArch starts.
"""

import time
import unittest
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display

if HAVE_DISPLAY:
    from gi.repository import Adw, GLib

    from openemux.core import netplay, netplay_check, netplay_relay
    from openemux.ui import netplay_coordinator as coordinator_module
    from openemux.ui import netplay_dialogs
    from openemux.ui.netplay_coordinator import NetplayCoordinator
    from tests.test_netplay_ui import _Clipboard, _Config, _CoordinatorCase, _FakeServer, _t
else:  # pragma: no cover - every test here needs a display
    _CoordinatorCase = unittest.TestCase
    _Config = object

SID = bytes(range(1, 13))


def _invite(code="K7MQ2P", region="madrid"):
    return netplay_relay.encode_invite(region, SID, code)


# -- the dialogs -----------------------------------------------------------------
@needs_display
class HostDialogInternetTests(unittest.TestCase):
    def _dialog(self, on_mode=True):
        self.modes = []
        self.clipboard = _Clipboard()
        return netplay_dialogs.HostDialog(
            _t, "Super Game", "Super Nintendo", ["192.168.1.20"], "K7MQ2P", on_cancel=None,
            clipboard=self.clipboard, on_mode=self.modes.append if on_mode else None,
        )

    def test_the_toggle_starts_on_this_network(self):
        dialog = self._dialog()
        self.assertTrue(dialog.mode_box.get_visible())
        self.assertTrue(dialog.mode_buttons[netplay_dialogs.LAN].get_active())
        self.assertTrue(dialog.fields.get_visible())
        self.assertFalse(dialog.internet_instruction.get_visible())
        self.assertFalse(dialog.invite_group.get_visible())
        self.assertFalse(self._dialog(on_mode=False).mode_box.get_visible())

    def test_over_the_internet_connects_then_shows_the_invite(self):
        dialog = self._dialog()
        dialog.mode_buttons[netplay_dialogs.INTERNET].set_active(True)
        self.assertEqual(self.modes, [netplay_dialogs.INTERNET])
        self.assertEqual(dialog.status.get_label(), "netplay.host.connecting")
        self.assertFalse(dialog.fields.get_visible())
        self.assertFalse(dialog.invite_group.get_visible())
        dialog.show_invite(_invite(), "madrid")
        self.assertTrue(dialog.invite_group.get_visible())
        self.assertTrue(dialog.internet_instruction.get_visible())
        self.assertEqual(dialog.invite_row.get_subtitle(), _invite())
        self.assertEqual(
            dialog.internet_footnote.get_label(),
            "netplay.host.footnote.internet(region=netplay.relay.region.madrid)",
        )
        self.assertEqual(dialog.status.get_label(), "netplay.host.waiting")
        with mock.patch.object(netplay_dialogs.GLib, "timeout_add_seconds", lambda _s, cb: cb()):
            dialog.invite_row.copy_button.emit("clicked")
        self.assertEqual(self.clipboard.text, _invite(), "copied whole, dashes kept")

    def test_back_on_this_network(self):
        dialog = self._dialog()
        dialog.mode_buttons[netplay_dialogs.INTERNET].set_active(True)
        dialog.show_invite(_invite(), "nyc")
        dialog.mode_buttons[netplay_dialogs.LAN].set_active(True)
        self.assertEqual(self.modes, [netplay_dialogs.INTERNET, netplay_dialogs.LAN])
        self.assertTrue(dialog.fields.get_visible())
        self.assertFalse(dialog.invite_group.get_visible())
        # Untoggling alone, or the same mode again, says nothing.
        dialog._mode_toggled(dialog.mode_buttons[netplay_dialogs.LAN], netplay_dialogs.LAN)
        dialog._mode_toggled(dialog.mode_buttons[netplay_dialogs.INTERNET], netplay_dialogs.INTERNET)
        self.assertEqual(len(self.modes), 2)

    def test_no_relay_goes_back_without_telling_the_coordinator(self):
        dialog = self._dialog()
        dialog.mode_buttons[netplay_dialogs.INTERNET].set_active(True)
        dialog.show_relay_failed("Couldn't reach")
        self.assertEqual(self.modes, [netplay_dialogs.INTERNET])
        self.assertTrue(dialog.mode_buttons[netplay_dialogs.LAN].get_active())
        self.assertEqual(dialog.mode, netplay_dialogs.LAN)
        self.assertTrue(dialog.notice.get_visible())
        self.assertTrue(dialog.fields.get_visible())

    def test_a_joiner_failing_and_the_start_over_the_internet(self):
        dialog = self._dialog()
        dialog.mode_buttons[netplay_dialogs.INTERNET].set_active(True)
        dialog.show_invite(_invite(), "madrid")
        dialog.show_joiner_failed("Ana doesn't have it")
        self.assertTrue(dialog.invite_group.get_visible(), "the invite still works")
        self.assertFalse(dialog.internet_instruction.get_visible())
        self.assertFalse(dialog.internet_footnote.get_visible())
        dialog.show_starting("Ana")
        self.assertFalse(dialog.mode_box.get_visible())
        self.assertFalse(dialog.invite_group.get_visible())

    def test_the_region_name(self):
        self.assertEqual(netplay_dialogs.region_name(_t, "saopaulo"), "netplay.relay.region.saopaulo")


@needs_display
class JoinDialogInviteTests(unittest.TestCase):
    def _dialog(self):
        self.joins = []
        return netplay_dialogs.JoinDialog(_t, lambda a, c: self.joins.append((a, c)))

    def test_an_invite_fills_the_code(self):
        dialog = self._dialog()
        self.assertEqual(dialog.address_row.get_title(), "netplay.join.address_or_invite")
        self.assertFalse(dialog.relay_line.get_visible())
        dialog.address_row.set_text(_invite())
        self.assertEqual(dialog.invite_region, "madrid")
        self.assertEqual(dialog.code_row.get_text(), "K7M-Q2P")
        self.assertFalse(dialog.code_row.get_sensitive())
        self.assertTrue(dialog.address_row.get_sensitive())
        self.assertTrue(dialog.relay_line.get_visible())
        self.assertEqual(dialog.relay_line.get_label(), "netplay.join.via_relay(region=netplay.relay.region.madrid)")
        self.assertTrue(dialog.join())
        self.assertEqual(self.joins, [(_invite(), "K7MQ2P")])

    def test_clearing_the_invite_frees_the_code(self):
        dialog = self._dialog()
        dialog.address_row.set_text(_invite())
        dialog.address_row.set_text("192.168.1.20")
        self.assertIsNone(dialog.invite_region)
        self.assertEqual(dialog.code_row.get_text(), "")
        self.assertTrue(dialog.code_row.get_sensitive())
        self.assertFalse(dialog.relay_line.get_visible())
        dialog.address_row.set_text("10.0.0.2")
        self.assertEqual(dialog.code_row.get_text(), "")

    def test_an_invite_pasted_in_the_code_moves_up(self):
        dialog = self._dialog()
        dialog.code_row.set_text("  " + _invite("ABCDEF") + " ")
        self.assertEqual(dialog.address_row.get_text(), _invite("ABCDEF"))
        self.assertEqual(dialog.code_row.get_text(), "ABC-DEF")
        self.assertEqual(dialog.invite_region, "madrid")

    def test_a_broken_invite_in_the_code_leaves_the_address_alone(self):
        dialog = netplay_dialogs.JoinDialog(_t, lambda a, c: None, address="192.168.1.20")
        dialog.code_row.set_text(_invite()[:-2])
        self.assertEqual(dialog.address_row.get_text(), "192.168.1.20")
        self.assertIsNone(dialog.invite_region)
        self.assertLessEqual(len(dialog.code_row.get_text()), 7)

    def test_checking_keeps_the_code_insensitive(self):
        dialog = self._dialog()
        dialog.address_row.set_text(_invite())
        dialog.show_checking()
        self.assertFalse(dialog.address_row.get_sensitive())
        dialog.show_error("used")
        self.assertTrue(dialog.address_row.get_sensitive())
        self.assertFalse(dialog.code_row.get_sensitive())


def _english(key, **params):
    from openemux.i18n import tr

    return tr("en", key, **params)


def _settle(measure=lambda: None, timeout=5.0):
    """Run the main loop until ``measure()`` gives the same answer for a while.

    The dialog lays out on frame-clock ticks, which a busy machine slows
    down: waiting a fixed time would read a height still on its way.
    """
    context = GLib.MainContext.default()
    end = time.monotonic() + timeout
    last, steady = object(), 0
    while time.monotonic() < end and steady < 10:
        while context.iteration(False):
            pass
        time.sleep(0.02)
        value = measure()
        steady = steady + 1 if value == last else 0
        last = value
    return last


@needs_display
class DialogSizeTests(unittest.TestCase):
    """Lines that show after a dialog opened grow it (issue 1350).

    The dialogs are presented in a real window, with the English strings, and
    the buttons' bottom edge is measured against the dialog's sheet: before
    the fix the sheet kept its first height and cut the buttons in half.
    """

    def _present(self, dialog, width=1600, height=1000):
        window = Adw.Window(default_width=width, default_height=height)
        window.present()
        dialog.present(window)
        self.addCleanup(window.destroy)
        self.addCleanup(dialog.force_close)
        self._settle(dialog)
        return dialog

    def _settle(self, dialog):
        def geometry():
            sheet = dialog.get_child()
            bounds = [button.compute_bounds(sheet) for button in self._buttons(dialog)]
            return sheet.get_width(), sheet.get_height(), [
                (b.get_y(), b.get_height()) if ok else None for ok, b in bounds
            ]

        _settle(geometry)

    @staticmethod
    def _buttons(dialog):
        return [b for b in (dialog.cancel_button, getattr(dialog, "join_button", None)) if b is not None]

    def _assert_whole(self, dialog, button):
        sheet = dialog.get_child()
        ok, bounds = button.compute_bounds(sheet)
        self.assertTrue(ok)
        self.assertLessEqual(bounds.get_y() + bounds.get_height(), sheet.get_height())
        return sheet.get_height()

    def _join(self, **kwargs):
        dialog = netplay_dialogs.JoinDialog(_english, lambda *_a: None, game="Super Game", console="Super Nintendo")
        return self._present(dialog, **kwargs)

    def test_the_dialogs_follow_their_content_at_the_designs_width(self):
        join = self._join()
        self.assertTrue(join.get_follows_content_size())
        self.assertEqual(join.get_child().get_width(), netplay_dialogs.DIALOG_WIDTH)
        host = self._present(netplay_dialogs.HostDialog(_english, "", "", ["192.168.1.20"], "K7MQ2P", None))
        self.assertTrue(host.get_follows_content_size())
        # Starting leaves only short lines: the width stays the design's.
        host.show_starting("Ann")
        self._settle(host)
        self.assertEqual(host.get_child().get_width(), netplay_dialogs.DIALOG_WIDTH)
        self._assert_whole(host, host.cancel_button)

    def test_the_design_width_keeps_the_minimum_and_lets_heights_through(self):
        Gtk = netplay_dialogs.Gtk
        label = Gtk.Label(label="Hi")
        holder = netplay_dialogs._DesignWidth(label)
        minimum, natural, _bmin, _bnat = holder.measure(Gtk.Orientation.HORIZONTAL, -1)
        self.assertEqual(minimum, label.measure(Gtk.Orientation.HORIZONTAL, -1)[0])
        self.assertEqual(natural, netplay_dialogs.DIALOG_WIDTH)
        self.assertEqual(holder.measure(Gtk.Orientation.VERTICAL, -1)[:2], label.measure(Gtk.Orientation.VERTICAL, -1)[:2])
        self.assertEqual(holder.get_request_mode(), label.get_request_mode())
        holder.run_dispose()
        self.assertIsNone(label.get_parent())
        holder.run_dispose()  # twice: the child is already gone

    def test_an_invite_the_error_and_back_never_clip_the_buttons(self):
        for width, height in ((1600, 1000), (400, 700)):
            with self.subTest(window=(width, height)):
                dialog = self._join(width=width, height=height)
                opened = self._assert_whole(dialog, dialog.join_button)
                dialog.address_row.set_text(_invite(region="saopaulo"))
                self._settle(dialog)
                self.assertTrue(dialog.relay_line.get_visible())
                with_invite = self._assert_whole(dialog, dialog.join_button)
                self._assert_whole(dialog, dialog.cancel_button)
                self.assertGreater(with_invite, opened)
                dialog.show_checking()
                self._settle(dialog)
                self._assert_whole(dialog, dialog.cancel_button)
                dialog.show_error(_english("netplay.error.wrong_code"))
                self._settle(dialog)
                self.assertGreater(self._assert_whole(dialog, dialog.join_button), with_invite)
                dialog.address_row.set_text("192.168.1.20")
                dialog.notice.set_visible(False)
                self._settle(dialog)
                # Shorter than with the relay line, not pinned to the pixel: the
                # narrow window's bottom sheet settles a pixel or two apart.
                self.assertLess(self._assert_whole(dialog, dialog.join_button), with_invite, "shrinks back")

    def test_a_short_window_scrolls_to_the_buttons(self):
        dialog = self._join(height=380)
        dialog.address_row.set_text(_invite())
        dialog.show_error(_english("netplay.error.wrong_code"))
        self._settle(dialog)
        scroller = dialog.get_child().get_content()
        adjustment = scroller.get_vadjustment()
        self.assertGreater(adjustment.get_upper(), adjustment.get_page_size())
        adjustment.set_value(adjustment.get_upper() - adjustment.get_page_size())
        self._settle(dialog)
        for button in (dialog.cancel_button, dialog.join_button):
            ok, bounds = button.compute_bounds(scroller)
            self.assertTrue(ok)
            self.assertGreaterEqual(bounds.get_y(), 0)
            self.assertLessEqual(bounds.get_y() + bounds.get_height(), scroller.get_height())

    def test_the_hosts_invite_after_opening(self):
        dialog = netplay_dialogs.HostDialog(
            _english, "Super Game", "Super Nintendo", ["192.168.1.20"], "K7MQ2P", None, on_mode=lambda _m: None,
        )
        self._present(dialog)
        dialog.set_mode(netplay_dialogs.INTERNET)
        dialog.show_connecting()
        self._settle(dialog)
        connecting = self._assert_whole(dialog, dialog.cancel_button)
        dialog.show_invite(_invite(), "madrid")
        self._settle(dialog)
        self.assertGreater(self._assert_whole(dialog, dialog.cancel_button), connecting)


@needs_display
class WarningTests(unittest.TestCase):
    def test_accept_and_cancel(self):
        answers = []
        with mock.patch.object(Adw.AlertDialog, "present") as present:
            dialog = netplay_dialogs.internet_warning(None, _t, answers.append)
        present.assert_called_once()
        self.assertEqual(dialog.get_heading(), "netplay.warning.heading")
        self.assertEqual(dialog.get_body(), "netplay.warning.body")
        self.assertEqual(dialog.get_close_response(), "cancel")
        self.assertEqual(dialog.get_response_label("accept"), "netplay.warning.accept")
        dialog.emit("response", "accept")
        dialog.emit("response", "cancel")
        self.assertEqual(answers, [True, False])


# -- the coordinator ---------------------------------------------------------------
class _InternetConfig(_Config):
    def __init__(self):
        super().__init__()
        self.internet_ok = False

    def get_netplay_internet_ok(self):
        return self.internet_ok

    def set_netplay_internet_ok(self, accepted=True):
        self.internet_ok = accepted


class _Session:
    """A ``RelaySession`` the test drives: its id, and closed or not."""

    def __init__(self):
        self.session_id = SID
        self.closed = 0

    def close(self):
        self.closed += 1


class _Bridge:
    instances = []

    def __init__(self, a, b, on_end=None):
        self.a, self.b = a, b
        self.started = False
        self.stopped = False
        _Bridge.instances.append(self)

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True


class _LocalBridge:
    instances = []
    fail = False

    def __init__(self, address, session_id, on_end=None):
        self.address = address
        self.session_id = session_id
        self.on_end = on_end
        self.stopped = 0
        _LocalBridge.instances.append(self)

    def start(self):
        if _LocalBridge.fail:
            raise OSError("no loopback")
        return 40123

    def stop(self):
        self.stopped += 1


class _Sock:
    def __init__(self, name="sock"):
        self.name = name
        self.closed = False

    def close(self):
        self.closed = True


class _InternetCase(_CoordinatorCase):
    def setUp(self):
        super().setUp()
        self.win.config_manager = _InternetConfig()
        _Bridge.instances = []
        _LocalBridge.instances = []
        _LocalBridge.fail = False
        self.warnings = []
        self.answer = True
        self.ranked = [("madrid", ("madrid.relay", 1))]
        self.session = _Session()
        self.relay_error = None
        self.opened = []
        self.lookups = []
        self.lookup_error = None
        self.join_error = None
        self.over_result = None
        self.local_connects = []
        self.local_error = None
        self.sleeps = []

        def rank():
            if self.relay_error:
                raise self.relay_error
            return self.ranked

        def open_relay(ranked, on_link, on_closed):
            self.opened.append((ranked, on_link, on_closed))
            if not ranked:
                raise netplay_relay.RelayError("none")
            return ranked[0][0], self.session

        def warn(parent, t, on_answer):
            self.warnings.append(parent)
            on_answer(self.answer)

        def lookup(region):
            self.lookups.append(region)
            if self.lookup_error:
                raise self.lookup_error
            return ("madrid.relay", 1)

        def relay_join(address, session_id):
            if self.join_error:
                raise self.join_error
            self.joined_relay = (address, session_id)
            return _Sock("joiner")

        def connect_local(address, timeout):
            self.local_connects.append(address)
            if self.local_error:
                raise self.local_error
            return _Sock("retroarch")

        self.coordinator = NetplayCoordinator(
            self.win,
            worker=lambda target: target(),
            idle=lambda callback, *args: callback(*args),
            server_factory=_FakeServer,
            check=self._check,
            wait_listening=lambda port, stopped=None: self.listening and not stopped(),
            addresses=lambda: ["192.168.1.20"],
            nick=lambda: "pc",
            new_code=lambda: "K7MQ2P",
            rank_relays=rank,
            open_relay=open_relay,
            lookup_relay=lookup,
            relay_join=relay_join,
            check_over=self._check_over,
            local_bridge=_LocalBridge,
            connect_local=connect_local,
            bridge=_Bridge,
            warn=warn,
            sleep=self.sleeps.append,
            timeout_add=self._timeout_add,
        )

    def _check_over(self, sock, code, judge, nick="", closed=None):
        self.checked_over = (sock.name, code, nick, closed)
        if isinstance(self.over_result, Exception):
            raise self.over_result
        offer = self.over_result
        status = judge(offer)
        if status != netplay_check.READY:
            raise netplay_check.CheckError(status)
        return offer, 55435

    def _host(self):
        self.assertTrue(self.coordinator.host(self.rom))
        return self.hosts[-1]

    def _internet(self, dialog):
        dialog.kwargs["on_mode"](netplay_dialogs.INTERNET)

    def _on_link(self):
        return self.opened[-1][1]


@needs_display
class HostOverTheInternetTests(_InternetCase):
    def test_the_desktop_dialog_offers_the_mode(self):
        dialog = self._host()
        self.assertIn("on_mode", dialog.kwargs)

    def test_big_picture_does_not(self):
        shell = mock.Mock()
        self.win.big_picture = True
        self.win.big_picture_shell = shell
        self.coordinator.host(self.rom)
        _args, kwargs = shell.netplay_host_page.call_args
        self.assertNotIn("on_mode", kwargs)

    def test_the_first_time_warns_then_shows_the_invite(self):
        dialog = self._host()
        self._internet(dialog)
        self.assertEqual(len(self.warnings), 1)
        self.assertTrue(self.win.config_manager.internet_ok)
        self.assertEqual(dialog.calls[-1], ("show_invite", (_invite(), "madrid")))
        self.assertIsNotNone(self.coordinator.relay)
        # Accepted once: never asked again.
        dialog.kwargs["on_mode"](netplay_dialogs.LAN)
        self.assertEqual(self.session.closed, 1, "back on the network closes the session")
        self.assertIsNone(self.coordinator.relay)
        self._internet(dialog)
        self.assertEqual(len(self.warnings), 1)

    def test_declining_goes_back_and_contacts_nothing(self):
        self.answer = False
        dialog = self._host()
        dialog.set_mode = mock.Mock()
        self._internet(dialog)
        dialog.set_mode.assert_called_once_with(netplay_dialogs.LAN)
        self.assertEqual(dialog.calls[-1], ("show_waiting", ()))
        self.assertEqual(self.opened, [])
        self.assertFalse(self.win.config_manager.internet_ok)

    def test_declining_after_the_dialog_closed(self):
        self.answer = False
        dialog = self._host()
        self.coordinator.host_dialog = None
        self._internet(dialog)
        self.assertEqual(self.opened, [])

    def test_no_relay_reachable(self):
        self.relay_error = netplay_relay.RelayError("all down")
        dialog = self._host()
        self._internet(dialog)
        self.assertEqual(dialog.calls[-1], ("show_relay_failed", ("netplay.error.relay_unreachable",)))
        self.assertIsNone(self.coordinator.relay)

    def test_a_relay_failure_after_the_mode_changed_is_ignored(self):
        dialog = self._host()
        self.coordinator.win.config_manager.internet_ok = True
        self.coordinator._close_relay()
        relay = coordinator_module._HostRelay(self.coordinator)
        self.coordinator._relay_failed(relay)
        self.assertNotIn("show_relay_failed", [name for name, _ in dialog.calls])

    def test_the_dialog_closed_while_the_relay_opened(self):
        dialog = self._host()
        self.coordinator.win.config_manager.internet_ok = True
        relay = coordinator_module._HostRelay(self.coordinator)
        self.coordinator.relay = relay
        self.coordinator.host_dialog = None
        self.coordinator._relay_opened(relay, "madrid", self.session)
        self.assertEqual(self.session.closed, 1)
        self.assertNotIn("show_invite", [name for name, _ in dialog.calls])

    def test_internet_needs_an_open_dialog(self):
        self.coordinator._open_host_relay()
        self.assertEqual(self.opened, [])

    def test_cancel_ends_the_relay_session(self):
        dialog = self._host()
        self._internet(dialog)
        dialog.cancel()
        self.assertEqual(self.session.closed, 1)
        self.assertIsNone(self.coordinator.relay)
        # A joiner arriving after that is closed.
        sock = _Sock()
        self._on_link()(sock)
        self.assertTrue(sock.closed)

    def test_links_go_to_the_check_then_the_game_then_nowhere(self):
        dialog = self._host()
        self._internet(dialog)
        server = _FakeServer.instances[-1]
        served = []
        server.started = False
        server.serve_connection = lambda sock: served.append(sock)
        check = _Sock("check")
        self._on_link()(check)
        self.assertEqual(served, [check])
        self.assertFalse(check.closed)
        server.started = True
        game = _Sock("game")
        self._on_link()(game)
        self.assertEqual(self.local_connects, [("127.0.0.1", netplay.NETPLAY_PORT)])
        bridge = _Bridge.instances[-1]
        self.assertIs(bridge.a, game)
        self.assertTrue(bridge.started)
        late = _Sock("late")
        self._on_link()(late)
        self.assertTrue(late.closed, "the invite works once")
        self.assertEqual(len(_Bridge.instances), 1)

    def test_the_hosts_game_not_listening(self):
        dialog = self._host()
        self._internet(dialog)
        server = _FakeServer.instances[-1]
        server.started = True
        self.local_error = OSError("refused")
        game = _Sock("game")
        self._on_link()(game)
        self.assertTrue(game.closed)
        self.assertEqual(_Bridge.instances, [])
        self.assertEqual(len(self.local_connects), coordinator_module.GAME_CONNECT_ATTEMPTS)
        self.assertEqual(len(self.sleeps), coordinator_module.GAME_CONNECT_ATTEMPTS - 1)

    def test_the_hosts_game_answering_on_a_second_try(self):
        dialog = self._host()
        self._internet(dialog)
        _FakeServer.instances[-1].started = True
        tries = []

        def connect(address, timeout):
            tries.append(address)
            if len(tries) == 1:
                raise OSError("not yet")
            return _Sock("retroarch")

        self.coordinator._connect_local = connect
        self._on_link()(_Sock("game"))
        self.assertEqual(len(tries), 2)
        self.assertTrue(_Bridge.instances[-1].started)

    def test_cancel_while_the_game_link_connects(self):
        dialog = self._host()
        self._internet(dialog)
        _FakeServer.instances[-1].started = True
        relay = self.coordinator.relay
        local = _Sock("retroarch")
        others = []

        def connect(address, timeout):
            # Another link and a Cancel arrive while this one connects.
            other = _Sock("other")
            self._on_link()(other)
            others.append(other)
            relay.close()
            return local

        self.coordinator._connect_local = connect
        game = _Sock("game")
        self._on_link()(game)
        self.assertTrue(others[0].closed, "one game link at a time")
        self.assertTrue(game.closed)
        self.assertTrue(local.closed)
        self.assertEqual(_Bridge.instances, [])

    def test_cancel_while_the_game_link_never_answers(self):
        dialog = self._host()
        self._internet(dialog)
        _FakeServer.instances[-1].started = True
        relay = self.coordinator.relay

        def connect(address, timeout):
            relay.close()
            raise OSError("refused")

        self.coordinator._connect_local = connect
        game = _Sock("game")
        self._on_link()(game)
        self.assertTrue(game.closed)
        self.assertEqual(self.sleeps, [], "no retry once closed")

    def test_a_session_over_the_internet_and_its_end(self):
        dialog = self._host()
        self._internet(dialog)
        server = _FakeServer.instances[-1]
        server.started = True
        self._on_link()(_Sock("game"))
        self.assertEqual(server.start_host("Ana"), netplay.NETPLAY_PORT)
        session = self.coordinator.session
        self.assertFalse(session["internet"], "known once the player is in")
        _rom, launch = self.win.game.launches[-1]
        self.assertEqual(launch.runtime_overrides()["netplay_use_mitm_server"], '"false"')
        self.assertEqual(launch.runtime_overrides()["netplay_public_announce"], '"false"')
        self.assertEqual(launch.runtime_overrides()["netplay_nat_traversal"], '"false"')
        self.assertEqual(launch.runtime_overrides()["netplay_max_connections"], '"1"')
        self.win.runtime_manager.events = [netplay.JOINED]
        self.coordinator.poll_session()
        self.assertTrue(session["internet"])
        self.assertTrue(dialog.finished)
        self.assertEqual(self.session.closed, 0, "the relay carries the game")
        self.assertFalse(_Bridge.instances[-1].stopped)
        self.assertFalse(self.coordinator.on_game_ended(None))
        self.assertEqual(self.session.closed, 1)
        self.assertTrue(_Bridge.instances[-1].stopped)

    def test_the_relay_dropping_mid_game(self):
        dialog = self._host()
        self._internet(dialog)
        server = _FakeServer.instances[-1]
        server.started = True
        self._on_link()(_Sock("game"))
        server.start_host("Ana")
        self.win.runtime_manager.events = [netplay.JOINED]
        self.coordinator.poll_session()
        self.opened[-1][2]("the relay closed the session")
        self.assertEqual(self.win.game.stopped, 1)
        self.assertTrue(self.coordinator.on_game_ended(None))
        self.assertEqual(self.alerts[-1], ("netplay.failed.heading", "netplay.failed.body.internet"))

    def test_the_relay_dropping_while_waiting(self):
        dialog = self._host()
        self._internet(dialog)
        self.opened[-1][2]("gone")
        self.assertEqual(dialog.calls[-1], ("show_relay_failed", ("netplay.error.relay_unreachable",)))
        self.assertIsNone(self.coordinator.relay)
        self.assertEqual(self.session.closed, 1)
        # A drop from a session already replaced is ignored.
        calls = len(dialog.calls)
        self.coordinator._relay_dropped(coordinator_module._HostRelay(self.coordinator), "old")
        self.assertEqual(len(dialog.calls), calls)

    def test_the_relay_dropping_after_the_dialog_closed(self):
        dialog = self._host()
        self._internet(dialog)
        relay = self.coordinator.relay
        self.coordinator.host_dialog = None
        self.coordinator._relay_dropped(relay, "gone")
        self.assertIsNone(self.coordinator.relay)
        self.assertNotIn("show_relay_failed", [name for name, _ in dialog.calls])

    def test_a_player_from_the_network_while_the_invite_is_up(self):
        dialog = self._host()
        self._internet(dialog)
        server = _FakeServer.instances[-1]
        server.started = True
        server.start_host("Ana")
        # The relay drops before the player is in: the game is not its.
        relay = self.coordinator.relay
        self.coordinator._relay_dropped(relay, "idle")
        self.assertEqual(self.win.game.stopped, 0)
        self.assertIsNone(self.coordinator.relay)
        # Another round: in through the network, the relay is closed.
        self.coordinator.relay = coordinator_module._HostRelay(self.coordinator)
        self.coordinator.relay.session = _Session()
        closing = self.coordinator.relay.session
        self.win.runtime_manager.events = [netplay.JOINED]
        self.coordinator.poll_session()
        self.assertEqual(closing.closed, 1)
        self.assertIsNone(self.coordinator.relay)
        self.assertFalse(self.coordinator.session["internet"])

    def test_a_joiner_checked_through_the_relay_who_never_connects(self):
        # Issue 1344: the check came over the relay, the game never did.
        dialog = self._host()
        self._internet(dialog)
        server = _FakeServer.instances[-1]

        def _serve(sock):
            server.start_host("Ana")
            server.started = True
            return True

        server.started = False
        server.serve_connection = _serve
        self._on_link()(_Sock("check"))
        self.assertTrue(self.coordinator.relay.checked)
        self._deadline()
        self.assertEqual(self.win.game.stopped, 1)
        self.assertTrue(self.coordinator.on_game_ended(None))
        self.assertEqual(self.alerts[-1], ("netplay.failed.heading", "netplay.failed.body.internet"))
        self.assertEqual(self.session.closed, 1)

    def test_a_relay_check_that_did_not_start_the_game_is_not_marked(self):
        dialog = self._host()
        self._internet(dialog)
        server = _FakeServer.instances[-1]
        server.started = False
        server.serve_connection = lambda sock: False
        self._on_link()(_Sock("check"))
        self.assertFalse(self.coordinator.relay.checked)
        # Nor one that only found the game already started by a network joiner.
        server.serve_connection = lambda sock: True
        self._on_link()(_Sock("late check"))
        self.assertFalse(self.coordinator.relay.checked)
        server.start_host("Ana")
        self.assertFalse(self.coordinator.relay.checked)
        self.assertIsNone(coordinator_module._relay_check.relay)

    def test_a_network_joiner_while_the_invite_is_up_gets_the_network_text(self):
        dialog = self._host()
        self._internet(dialog)
        _FakeServer.instances[-1].start_host("Ana")
        self.assertIsNotNone(self.coordinator.relay)
        self._deadline()
        self.assertTrue(self.coordinator.on_game_ended(None))
        self.assertEqual(self.alerts[-1][1], "netplay.failed.body(check_port=55436,port=55435)")

    def test_a_lan_session_ends_with_the_lan_text(self):
        self._host()
        server = _FakeServer.instances[-1]
        server.start_host("Ana")
        self.assertFalse(self.coordinator.session["internet"])
        self.coordinator._fail_session()
        self.coordinator.on_game_ended(None)
        self.assertEqual(self.alerts[-1][1], "netplay.failed.body(check_port=55436,port=55435)")


OFFER = {
    "game": {"title": "Super Game", "console": "SFC", "sha256": "", "size": 4},
    "core": {"filename": "snes9x_libretro.so", "name": "Snes9x", "version": "1.62"},
    "nick": "living-room-pc",
}


@needs_display
class JoinOverTheInternetTests(_InternetCase):
    def setUp(self):
        super().setUp()
        self.offer = {**OFFER, "game": {**OFFER["game"], "sha256": netplay.file_sha256(self.rom["path"])}}
        self.win.playlist_manager.roms = [self.rom]
        self.over_result = self.offer

    def _join(self, text=None, code="K7MQ2P"):
        self.assertTrue(self.coordinator.join(self.rom))
        dialog = self.joins[-1]
        dialog.args[1](text or _invite(), code)
        return dialog

    def test_the_whole_way_in(self):
        dialog = self._join()
        self.assertEqual(len(self.warnings), 1)
        self.assertEqual(self.lookups, ["madrid"])
        self.assertEqual(self.joined_relay, (("madrid.relay", 1), SID))
        self.assertEqual(self.checked_over, ("joiner", "K7MQ2P", "pc", netplay_check.UNREACHABLE))
        bridge = _LocalBridge.instances[-1]
        self.assertEqual((bridge.address, bridge.session_id), (("madrid.relay", 1), SID))
        _rom, launch = self.win.game.launches[-1]
        self.assertEqual((launch.address, launch.port), ("127.0.0.1", 40123))
        self.assertTrue(self.coordinator.session["internet"])
        self.assertEqual(self.coordinator.session["peer"], "living-room-pc")
        self.assertTrue(dialog.finished)
        self.assertEqual(self.win.config_manager.last_address, "", "an invite is not remembered")
        self.coordinator.on_game_ended(None)
        self.assertEqual(bridge.stopped, 1)
        self.assertIsNone(self.coordinator.join_bridge)

    def test_no_nickname_from_the_host(self):
        self.over_result = {**self.offer, "nick": ""}
        self._join()
        self.assertEqual(self.coordinator.session["peer"], "?")

    def test_declining_the_warning_does_nothing(self):
        self.answer = False
        dialog = self._join()
        self.assertEqual(self.lookups, [])
        self.assertEqual(dialog.calls, [])

    def test_the_dialog_closed_during_the_warning(self):
        self.answer = True

        def warn(parent, t, on_answer):
            self.coordinator.join_dialog = None
            on_answer(True)

        self.coordinator._warn = warn
        self._join()
        self.assertEqual(self.lookups, [])

    def test_a_broken_and_a_newer_invite(self):
        dialog = self._join(_invite()[:-3])
        self.assertEqual(dialog.calls[-1], ("show_error", ("netplay.error.invite_invalid",)))
        dialog.args[1]("2" + _invite()[1:], "K7MQ2P")
        self.assertEqual(dialog.calls[-1], ("show_error", ("netplay.error.invite_version",)))
        self.assertEqual(self.warnings, [], "nothing contacted")

    def test_something_unexpected_on_the_way_to_the_relay(self):
        self.lookup_error = RuntimeError("bad status line")
        dialog = self._join()
        self.assertEqual(dialog.calls[-1], ("show_error", ("netplay.error.relay_unreachable",)))

    def test_the_game_link_lost_before_the_game_began(self):
        self._join()
        self.assertFalse(self.coordinator.session["joined"])
        _LocalBridge.instances[-1].on_end()
        self.assertEqual(self.coordinator.session["end"], coordinator_module.FAILED)
        self.assertEqual(self.win.game.stopped, 1)
        self.coordinator.on_game_ended(None)
        self.assertEqual(self.alerts[-1], ("netplay.failed.heading", "netplay.failed.body.internet"))

    def test_the_game_link_ending_once_in_is_retroarchs_to_tell(self):
        self._join()
        self.coordinator.session["joined"] = True
        _LocalBridge.instances[-1].on_end()
        self.assertIsNone(self.coordinator.session["end"])
        self.coordinator.session = None
        self.coordinator._join_link_lost()
        self.assertEqual(self.win.game.stopped, 0)

    def test_the_relay_cannot_be_reached(self):
        self.lookup_error = netplay_relay.RelayError("lobby down")
        dialog = self._join()
        self.assertEqual(dialog.calls[-1], ("show_error", ("netplay.error.relay_unreachable",)))
        self.lookup_error = None
        self.join_error = netplay_relay.RelayError("relay down")
        dialog.args[1](_invite(), "K7MQ2P")
        self.assertEqual(dialog.calls[-1], ("show_error", ("netplay.error.relay_unreachable",)))

    def test_a_used_or_cancelled_invite(self):
        self.over_result = netplay_check.CheckError(netplay_check.UNREACHABLE)
        dialog = self._join()
        self.assertEqual(dialog.calls[-1], ("show_error", ("netplay.error.invite_used",)))
        self.assertEqual(self.win.game.launches, [])

    def test_a_wrong_code_and_a_different_game_as_on_a_network(self):
        self.over_result = netplay_check.CheckError(netplay_check.WRONG_CODE)
        dialog = self._join()
        self.assertEqual(dialog.calls[-1][0], "show_error")
        self.assertTrue(dialog.calls[-1][1][0].startswith("netplay.error.wrong_code"))
        self.over_result = {**self.offer, "game": {**self.offer["game"], "sha256": "ab" * 32}}
        dialog.args[1](_invite(), "K7MQ2P")
        self.assertTrue(dialog.calls[-1][1][0].startswith("netplay.error.different_game"))
        self.assertEqual(self.win.game.launches, [])

    def test_something_unexpected_in_the_check(self):
        self.over_result = RuntimeError("boom")
        dialog = self._join()
        self.assertEqual(dialog.calls[-1], ("show_error", ("netplay.error.protocol_error",)))

    def test_no_loopback_port(self):
        _LocalBridge.fail = True
        dialog = self._join()
        self.assertTrue(dialog.calls[-1][1][0].startswith("netplay.error.launch_failed"))
        self.assertIsNone(self.coordinator.join_bridge)
        self.assertEqual(self.win.game.launches, [])

    def test_the_game_not_starting_stops_the_bridge(self):
        self.win.game.result = (False, "no core")
        self._join()
        self.assertEqual(_LocalBridge.instances[-1].stopped, 1)
        self.assertIsNone(self.coordinator.join_bridge)

    def test_an_address_still_joins_on_the_network(self):
        self.check_result = self.offer
        self._join("192.168.1.20")
        self.assertEqual(self.checked, ("192.168.1.20", "K7MQ2P", "pc"))
        self.assertEqual(self.warnings, [])
        self.assertFalse(self.coordinator.session["internet"])


if __name__ == "__main__":
    unittest.main()
