"""Playing together: the dialogs, the coordinator, the session's end (issue 1075).

The coordinator is driven against a fake window, so the flows -- host, join,
every refusal, the other player leaving -- run without a network or a
RetroArch; the workers and the idle loop run inline. The window's own wiring
(the menu row, the action, the context-menu row) is checked on the real
window.
"""

import unittest
from unittest import mock

from openemux.core.platform import CORE_SUFFIX
from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.window_harness import WindowCase

if HAVE_DISPLAY:
    from gi.repository import Adw

    from openemux.core import netplay, netplay_check
    from openemux.core.netplay import CLIENT, HOST, NetplayLaunch
    from openemux.ui import netplay_coordinator as coordinator_module
    from openemux.ui import netplay_dialogs
    from openemux.ui.netplay_coordinator import NetplayCoordinator
    from tests.test_game_session import _Runtime, _SessionCase
else:  # pragma: no cover - every test here needs a display
    _Runtime = object
    _SessionCase = unittest.TestCase


def _t(key, **params):
    return key if not params else f"{key}({','.join(f'{k}={params[k]}' for k in sorted(params))})"


class _Clipboard:
    def __init__(self):
        self.text = None

    def set(self, text):
        self.text = text


@needs_display
class HostDialogTests(unittest.TestCase):
    def _dialog(self, addresses=("192.168.1.20",)):
        self.cancelled = []
        self.clipboard = _Clipboard()
        return netplay_dialogs.HostDialog(
            _t, "Super Game", "Super Nintendo", list(addresses), "K7MQ2P",
            on_cancel=lambda: self.cancelled.append(True), clipboard=self.clipboard,
        )

    def test_the_address_and_the_code_with_copy_buttons(self):
        dialog = self._dialog(("192.168.1.20", "10.0.0.5"))
        self.assertEqual([row.get_subtitle() for row in dialog.address_rows], ["192.168.1.20", "10.0.0.5"])
        self.assertEqual(dialog.code_row.get_subtitle(), "K7M-Q2P")
        self.assertEqual(dialog.status.get_label(), "netplay.host.waiting")
        self.assertTrue(dialog.footnote.get_label().startswith("netplay.host.footnote"))
        self.assertFalse(dialog.notice.get_visible())

    def test_copying_the_code_drops_the_dash(self):
        dialog = self._dialog()
        with mock.patch.object(netplay_dialogs.GLib, "timeout_add_seconds", lambda _s, cb: cb()):
            dialog.code_row.copy_button.emit("clicked")
        self.assertEqual(self.clipboard.text, "K7MQ2P")
        self.assertEqual(dialog.code_row.copy_button.get_tooltip_text(), "netplay.host.copy")
        self.assertEqual(dialog.copy("192.168.1.20"), "192.168.1.20")
        self.assertEqual(self.clipboard.text, "192.168.1.20")

    def test_the_default_clipboard(self):
        dialog = netplay_dialogs.HostDialog(_t, "G", "C", ["1.2.3.4"], "K7MQ2P", on_cancel=None)
        self.assertEqual(dialog.copy("1.2.3.4"), "1.2.3.4")

    def test_no_address_says_so(self):
        dialog = self._dialog(())
        self.assertEqual(dialog.address_rows, [])

    def test_a_failed_joiner_then_starting(self):
        dialog = self._dialog()
        dialog.show_joiner_failed("Ana doesn't have it")
        self.assertTrue(dialog.notice.get_visible())
        self.assertEqual(dialog.notice.get_label(), "Ana doesn't have it")
        self.assertTrue(dialog.fields.get_visible())
        dialog.show_starting("Ana")
        self.assertFalse(dialog.fields.get_visible())
        self.assertFalse(dialog.notice.get_visible())
        self.assertEqual(dialog.status.get_label(), "netplay.host.starting(name=Ana)")

    def test_closing_cancels_once_and_finishing_does_not(self):
        dialog = self._dialog()
        dialog.emit("closed")
        dialog.emit("closed")
        self.assertEqual(self.cancelled, [True])
        other = self._dialog()
        with mock.patch.object(other, "close") as close:
            other.finish()
        close.assert_called_once()
        other.emit("closed")
        self.assertEqual(self.cancelled, [])

    def test_the_cancel_button_closes(self):
        dialog = self._dialog()
        with mock.patch.object(dialog, "close") as close:
            dialog.cancel_button.emit("clicked")
        close.assert_called_once()


@needs_display
class JoinDialogTests(unittest.TestCase):
    def _dialog(self, address="", game=""):
        self.joins = []
        self.cancelled = []
        return netplay_dialogs.JoinDialog(
            _t, lambda a, c: self.joins.append((a, c)), on_cancel=lambda: self.cancelled.append(True),
            address=address, game=game, console="Super Nintendo" if game else "",
        )

    def test_it_names_the_game_it_was_opened_on(self):
        dialog = self._dialog(game="Super Game")
        self.assertTrue(dialog.subtitle.get_visible())
        self.assertEqual(dialog.subtitle.get_label(), "netplay.host.subtitle(console=Super Nintendo,game=Super Game)")
        self.assertFalse(self._dialog().subtitle.get_visible())

    def test_a_remembered_address_puts_the_cursor_in_the_code(self):
        with mock.patch.object(netplay_dialogs.JoinDialog, "set_focus") as focus:
            dialog = self._dialog("192.168.1.20")
        focus.assert_called_once_with(dialog.code_row)
        self.assertEqual(dialog.address_row.get_text(), "192.168.1.20")
        with mock.patch.object(netplay_dialogs.JoinDialog, "set_focus") as focus:
            dialog = self._dialog()
        focus.assert_called_once_with(dialog.address_row)

    def test_the_code_field_types_the_codes_way(self):
        dialog = self._dialog("192.168.1.20")
        with mock.patch.object(netplay_dialogs.GLib, "idle_add", lambda cb: cb()):
            dialog.code_row.set_text("k7p4")
        self.assertEqual(dialog.code_row.get_text(), "K7P-4")
        self.assertEqual(dialog.code_row.get_position(), len("K7P-4"))
        dialog.code_row.set_text("K7P-4QX0OIL#z")
        self.assertEqual(dialog.code_row.get_text(), "K7P-4QX")
        self.assertTrue(dialog.join_button.get_sensitive())
        dialog.code_row.set_text("k7p 4qx")  # pasted
        self.assertEqual(dialog.code_row.get_text(), "K7P-4QX")
        dialog.code_row.set_text("K7P-")  # the character after the dash deleted
        self.assertEqual(dialog.code_row.get_text(), "K7P")
        dialog.code_row.set_text("")
        self.assertEqual(dialog.code_row.get_text(), "")

    def test_typing_key_by_key_keeps_the_cursor_at_the_end(self):
        # Key presses go through GtkText's enter_text, which puts the cursor
        # back after the typed character once "changed" returns: with the
        # dash added, that would be before the last one ("K7P-QX4").
        from gi.repository import GLib as RealGLib

        dialog = self._dialog("192.168.1.20")
        text = dialog.code_row.get_delegate()
        context = RealGLib.MainContext.default()
        for key in "k7p4qx":
            text.emit("insert-at-cursor", key)
            while context.pending():
                context.iteration(False)
        self.assertEqual(dialog.code_row.get_text(), "K7P-4QX")
        self.assertEqual(dialog.values()[1], "K7P4QX")

    def test_the_mask_does_not_run_inside_itself(self):
        dialog = self._dialog()
        dialog._masking = True
        dialog.code_row.set_text("k7p4")
        self.assertEqual(dialog.code_row.get_text(), "k7p4")

    def test_join_waits_for_an_address_and_a_whole_code(self):
        dialog = self._dialog()
        self.assertFalse(dialog.join_button.get_sensitive())
        self.assertFalse(dialog.join())
        dialog.address_row.set_text(" 192.168.1.20 ")
        dialog.code_row.set_text("k7m-q2")
        self.assertFalse(dialog.join_button.get_sensitive())
        dialog.code_row.set_text("k7m q2p")
        self.assertTrue(dialog.join_button.get_sensitive())
        dialog.join_button.emit("clicked")
        self.assertEqual(self.joins, [("192.168.1.20", "K7MQ2P")])
        self.assertEqual(dialog.code_row.get_text(), "K7M-Q2P")
        dialog.code_row.emit("entry-activated")
        self.assertEqual(len(self.joins), 2)

    def test_checking_then_an_error_keeps_the_form(self):
        dialog = self._dialog("192.168.1.20")
        dialog.code_row.set_text("K7MQ2P")
        dialog.show_checking()
        self.assertTrue(dialog.busy)
        self.assertFalse(dialog.address_row.get_sensitive())
        self.assertFalse(dialog.join_button.get_visible())
        self.assertEqual(dialog.status.get_label(), "netplay.join.checking")
        self.assertFalse(dialog.join())
        dialog.show_checking("Starting")
        self.assertEqual(dialog.status.get_label(), "Starting")
        dialog.show_error("That code doesn't match")
        self.assertFalse(dialog.busy)
        self.assertTrue(dialog.notice.get_visible())
        self.assertTrue(dialog.join_button.get_sensitive())
        self.assertEqual(dialog.address_row.get_text(), "192.168.1.20")

    def test_closing_cancels_once_and_finishing_does_not(self):
        dialog = self._dialog()
        dialog.emit("closed")
        dialog.emit("closed")
        self.assertEqual(self.cancelled, [True])
        other = self._dialog()
        with mock.patch.object(other, "close") as close:
            other.finish()
        close.assert_called_once()
        other.emit("closed")
        self.assertEqual(self.cancelled, [])

    def test_the_cancel_button_closes(self):
        dialog = self._dialog()
        with mock.patch.object(dialog, "close") as close:
            dialog.cancel_button.emit("clicked")
        close.assert_called_once()


@needs_display
class AlertTests(unittest.TestCase):
    def test_one_ok_button(self):
        with mock.patch.object(Adw.AlertDialog, "present") as present:
            dialog = netplay_dialogs.alert(None, _t, "Heading", "Body")
        present.assert_called_once()
        self.assertEqual(dialog.get_heading(), "Heading")
        self.assertEqual(dialog.get_body(), "Body")
        self.assertEqual(dialog.get_close_response(), "ok")
        self.assertFalse(dialog.has_response("log"))

    def test_show_log_comes_before_ok_and_calls_back(self):
        calls = []
        with mock.patch.object(Adw.AlertDialog, "present"):
            dialog = netplay_dialogs.alert(None, _t, "Heading", "Body", show_log=lambda: calls.append(1))
        self.assertTrue(dialog.has_response("log"))
        self.assertEqual(dialog.get_close_response(), "ok")
        dialog.emit("response", "ok")
        self.assertEqual(calls, [])
        dialog.emit("response", "log")
        self.assertEqual(calls, [1])


# -- the coordinator, against a fake window -----------------------------------
class _FakeDialog:
    def __init__(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs
        self.presented = 0
        self.finished = False
        self.calls = []

    def present(self, _parent):
        self.presented += 1

    def finish(self):
        self.finished = True

    def __getattr__(self, name):
        if not name.startswith("show_"):
            raise AttributeError(name)
        return lambda *args: self.calls.append((name, args))

    def cancel(self):
        """What closing the real dialog does."""
        self.kwargs["on_cancel"]()


class _FakeServer:
    instances = []

    def __init__(self, offer, code, on_joiner, start_host):
        self.offer = offer
        self.code = code
        self.on_joiner = on_joiner
        self.start_host = start_host
        self.stopped = False
        self.fail = False
        _FakeServer.instances.append(self)

    def start(self):
        if self.fail:
            raise OSError("in use")

    def stop(self):
        self.stopped = True


class _Catalog:
    def display_name_for(self, filename):
        return f"<{filename}>"

    def identity_for(self, _filename):
        return ("Snes9x", "1.62")

    def is_installed(self, _filename):
        return True


class _Launcher:
    def __init__(self):
        self.core_path = "/cores/snes9x_libretro.so"

    def resolve_core_path(self, _console, _rom_path):
        return self.core_path


class _FakeRuntime:
    def __init__(self):
        self.running = False
        self.events = []
        self.retroarch_launcher = _Launcher()

    def is_running(self):
        return self.running

    def poll_netplay(self):
        events, self.events = self.events, []
        return events


class _Game:
    def __init__(self):
        self.launches = []
        self.stopped = 0
        self.result = (True, None)

    def launch_netplay(self, rom, launch, on_done):
        self.launches.append((rom, launch))
        on_done(*self.result)

    def stop(self):
        self.stopped += 1


class _Playlists:
    def __init__(self, roms):
        self.roms = roms

    def load_playlist(self, _console):
        return list(self.roms)


class _Config:
    def __init__(self):
        self.last_address = ""

    def get_netplay_last_address(self):
        return self.last_address

    def set_netplay_last_address(self, address):
        self.last_address = address


class _FakeWindow:
    def __init__(self, rom_path):
        self.t = _t
        self.config_manager = _Config()
        self.runtime_manager = _FakeRuntime()
        self.core_catalog = _Catalog()
        self.game = _Game()
        self.prepared = "ready"
        self.playlist_manager = _Playlists([])
        self.log_panel = []

    def prepare_console_core(self, console, rom_path=None):
        return self.prepared

    def set_log_panel_visible(self, visible):
        self.log_panel.append(visible)


@needs_display
class _CoordinatorCase(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path

        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        path = Path(self._dir.name) / "Super Game.sfc"
        path.write_bytes(b"game")
        self.rom = {"name": "Super Game", "console": "SFC", "path": str(path)}
        self.win = _FakeWindow(str(path))
        self.alerts = []
        self.show_logs = []
        self.hosts = []
        self.joins = []
        _FakeServer.instances = []

        def _host_dialog(*args, **kwargs):
            dialog = _FakeDialog(*args, **kwargs)
            self.hosts.append(dialog)
            return dialog

        def _join_dialog(*args, **kwargs):
            dialog = _FakeDialog(*args, **kwargs)
            self.joins.append(dialog)
            return dialog

        for target, value in (
            ("HostDialog", _host_dialog),
            ("JoinDialog", _join_dialog),
            ("alert", self._alert),
        ):
            patcher = mock.patch.object(coordinator_module.netplay_dialogs, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.check_result = None
        self.listening = True
        self.deadlines = []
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
            timeout_add=self._timeout_add,
        )

    def _timeout_add(self, seconds, callback, *args):
        self.deadlines.append((seconds, callback, args))
        return len(self.deadlines)

    def _deadline(self):
        """Fire the last deadline armed, as GLib would once it runs out."""
        seconds, callback, args = self.deadlines[-1]
        self.assertEqual(seconds, coordinator_module.JOIN_TIMEOUT)
        return callback(*args)

    def _alert(self, parent, t, heading, body, show_log=None):
        self.alerts.append((heading, body))
        if show_log is not None:
            self.show_logs.append(show_log)

    def _check(self, address, code, judge, nick=""):
        self.checked = (address, code, nick)
        if isinstance(self.check_result, Exception):
            raise self.check_result
        offer = self.check_result
        status = judge(offer)
        if status != netplay_check.READY:
            raise netplay_check.CheckError(status)
        return offer, 55435


class HostingTests(_CoordinatorCase):
    def test_play_together_is_only_for_the_allowlist(self):
        self.assertTrue(self.coordinator.can_play_together(self.rom))
        self.assertFalse(self.coordinator.can_play_together({"console": "GBA", "path": "/x.gba"}))
        self.assertFalse(self.coordinator.can_play_together({"console": "SFC"}))
        self.assertFalse(self.coordinator.host({"console": "GBA", "path": "/x.gba"}))

    def test_the_dialog_offers_the_game_core_and_code(self):
        self.assertTrue(self.coordinator.host(self.rom))
        server = _FakeServer.instances[0]
        self.assertEqual(server.code, "K7MQ2P")
        self.assertEqual(server.offer["game"]["title"], "Super Game")
        self.assertEqual(server.offer["game"]["size"], 4)
        self.assertEqual(server.offer["core"], {"filename": "snes9x_libretro.so", "name": "Snes9x", "version": "1.62"})
        self.assertEqual(server.offer["nick"], "pc")
        dialog = self.hosts[0]
        self.assertEqual(dialog.args[1:], ("Super Game", "Super Nintendo", ["192.168.1.20"], "K7MQ2P"))
        self.assertEqual(dialog.presented, 1)
        self.assertFalse(self.coordinator.preparing)

    def test_a_joiner_failing_the_check_is_shown_and_the_host_waits(self):
        self.coordinator.host(self.rom)
        server = _FakeServer.instances[0]
        server.on_joiner(netplay.DIFFERENT_GAME, "Ana")
        server.on_joiner(netplay_check.READY, "Ana")
        self.assertEqual(
            self.hosts[0].calls,
            [("show_joiner_failed", ("netplay.host.joiner.different_game(core=<snes9x_libretro.so>,name=Ana)",))],
        )

    def test_a_joiner_on_another_version_is_told_to_update_both(self):
        # Issue 1284: not a wrong code -- the code still works for an updated joiner.
        self.coordinator.host(self.rom)
        _FakeServer.instances[0].on_joiner(netplay_check.PROTOCOL_MISMATCH, "")
        self.assertEqual(
            self.hosts[0].calls,
            [("show_joiner_failed", ("netplay.host.joiner.protocol(core=<snes9x_libretro.so>,name=?)",))],
        )

    def test_a_ready_joiner_starts_the_host_game_and_gets_the_port(self):
        self.coordinator.host(self.rom)
        server = _FakeServer.instances[0]
        self.assertEqual(server.start_host("Ana"), netplay.NETPLAY_PORT)
        rom, launch = self.win.game.launches[0]
        self.assertIs(rom, self.rom)
        self.assertEqual((launch.role, launch.code, launch.nick), (HOST, "K7MQ2P", "pc"))
        # The joiner the check let through, so someone else racing in is caught.
        self.assertEqual(launch.peer_nick, "Ana")
        self.assertEqual(launch.core_filename, "snes9x_libretro.so")
        self.assertIn(("show_starting", ("Ana",)), self.hosts[0].calls)
        self.assertEqual(self.coordinator.session["role"], HOST)

    def test_the_host_game_not_starting(self):
        self.coordinator.host(self.rom)
        self.win.game.result = (False, "boom")
        self.assertIsNone(_FakeServer.instances[0].start_host("Ana"))
        self.assertIsNone(self.coordinator.session)
        self.assertEqual(self.hosts[0].calls[-1], ("show_joiner_failed", ("netplay.error.launch_failed(error=boom)",)))

    def test_stop_pressed_while_the_host_game_starts_closes_the_dialog(self):
        self.coordinator.host(self.rom)
        self.win.game.result = (False, None)
        self.assertIsNone(_FakeServer.instances[0].start_host("Ana"))
        self.assertTrue(self.hosts[0].finished)
        self.assertTrue(_FakeServer.instances[0].stopped)
        self.assertIsNone(self.coordinator.host_dialog)
        self.assertEqual(self.alerts, [])

    def test_the_host_game_never_listening_is_stopped(self):
        self.coordinator.host(self.rom)
        self.listening = False
        self.assertIsNone(_FakeServer.instances[0].start_host("Ana"))
        self.assertEqual(self.win.game.stopped, 1)
        self.assertEqual(self.coordinator.session["end"], coordinator_module.FAILED)
        self.assertTrue(self.coordinator.on_game_ended({}))
        self.assertEqual(self.alerts[0][0], "netplay.failed.heading")
        self.coordinator._fail_session()  # no session any more: only stops
        self.assertEqual(self.win.game.stopped, 2)

    def test_cancel_while_the_host_game_starts_is_not_a_failure(self):
        # Issue 1438: the host's launch skips preparation, so a Stop during
        # its start still reports success; the cancel must not read as a
        # connection failure.
        self.coordinator.host(self.rom)
        game = self.win.game

        def _launch(rom, launch, on_done):
            game.launches.append((rom, launch))
            self.hosts[0].cancel()
            on_done(True, None)

        game.launch_netplay = _launch
        with self.assertLogs(coordinator_module.logger, "INFO") as logs:
            self.assertIsNone(_FakeServer.instances[0].start_host("Ana"))
        self.assertNotIn("never listened", "\n".join(logs.output))
        self.assertEqual(game.stopped, 1)
        self.assertIsNone(self.coordinator.session["end"])
        self.assertFalse(self.coordinator.on_game_ended({}))
        self.assertEqual(self.alerts, [])

    def test_the_host_start_times_out(self):
        self.coordinator.host(self.rom)
        self.coordinator._idle = lambda callback, *args: None
        with mock.patch.object(coordinator_module, "HOST_START_TIMEOUT", 0.01):
            self.assertIsNone(_FakeServer.instances[0].start_host("Ana"))

    def test_cancelled_before_the_game_starts(self):
        self.coordinator.host(self.rom)
        server = _FakeServer.instances[0]
        self.hosts[0].cancel()
        self.assertTrue(server.stopped)
        self.assertIsNone(self.coordinator.host_dialog)
        self.assertIsNone(server.start_host("Ana"))
        self.assertEqual(self.win.game.launches, [])

    def test_cancelled_after_the_game_started_but_before_the_join(self):
        self.coordinator.host(self.rom)
        _FakeServer.instances[0].start_host("Ana")
        self.hosts[0].cancel()
        self.assertEqual(self.win.game.stopped, 1)

    def test_a_core_outside_the_allowlist_names_the_right_ones(self):
        self.win.runtime_manager.retroarch_launcher.core_path = "/cores/bsnes_libretro.so"
        self.coordinator.host(self.rom)
        self.assertEqual(self.hosts, [])
        heading, body = self.alerts[0]
        self.assertEqual(heading, "netplay.disallowed.heading")
        self.assertEqual(body, "netplay.disallowed.body(console=Super Nintendo,cores=<snes9x_libretro.so>)")
        self.assertFalse(self.coordinator.preparing)

    def test_no_core_at_all(self):
        self.win.runtime_manager.retroarch_launcher.core_path = None
        self.coordinator.host(self.rom)
        self.assertEqual(self.alerts[0][0], "netplay.disallowed.heading")

    def test_the_core_could_not_be_fetched(self):
        self.win.prepared = "failed"
        self.coordinator.host(self.rom)
        self.assertEqual(self.alerts, [("netplay.error.heading", "netplay.error.prepare_failed(console=Super Nintendo)")])

    def test_an_opt_in_core_is_pointed_at_not_failed(self):
        # Issue 1142: FinalBurn Neo is never fetched unasked.
        self.win.prepared = "opt_in"
        asked = []
        self.win.game._ask_for_opt_in_core = asked.append
        self.coordinator.host(self.rom)
        self.assertEqual(asked, [self.rom])
        self.assertEqual(self.alerts, [])
        self.assertFalse(self.coordinator.preparing)

    def test_a_file_that_cannot_be_read(self):
        self.rom["path"] = self.rom["path"] + ".gone"
        self.coordinator.host(self.rom)
        self.assertEqual(self.alerts[0][0], "netplay.error.heading")
        self.assertTrue(self.alerts[0][1].startswith("netplay.error.launch_failed"))

    def test_the_check_port_taken(self):
        original = _FakeServer.start

        def _taken(server):
            raise OSError("in use")

        _FakeServer.start = _taken
        self.addCleanup(setattr, _FakeServer, "start", original)
        self.coordinator.host(self.rom)
        self.assertEqual(self.alerts, [("netplay.error.heading", f"netplay.error.port_busy(port={netplay.CHECK_PORT})")])
        self.assertIsNone(self.coordinator.server)

    def test_busy_brings_the_open_dialog_back_or_says_so(self):
        self.coordinator.host(self.rom)
        self.assertFalse(self.coordinator.host(self.rom))
        self.assertFalse(self.coordinator.join(self.rom))
        self.assertEqual(self.hosts[0].presented, 3)
        self.hosts[0].cancel()
        self.win.runtime_manager.running = True
        self.assertFalse(self.coordinator.host(self.rom))
        self.assertEqual(self.alerts, [("netplay.error.heading", "netplay.error.busy")])

    def test_an_open_join_dialog_is_brought_back(self):
        self.coordinator.join(self.rom)
        self.assertFalse(self.coordinator.host(self.rom))
        self.assertEqual(self.joins[0].presented, 2)

    def test_the_real_worker_runs_on_a_thread(self):
        import threading

        ran = threading.Event()
        coordinator_module._run_in_worker(ran.set)
        self.assertTrue(ran.wait(2))

    def test_a_late_failure_after_the_dialog_closed(self):
        self.coordinator._show_joiner_failed(netplay.MISSING_GAME, "Ana")
        self.assertEqual(self.coordinator._joiner_text(netplay.MISSING_GAME, ""),
                         "netplay.host.joiner.missing_game(core=,name=?)")


class JoiningTests(_CoordinatorCase):
    OFFER = {
        "game": {"title": "Super Game", "console": "SFC", "sha256": "", "size": 4},
        "core": {"filename": "snes9x_libretro.so", "name": "Snes9x", "version": "1.62"},
        "nick": "living-room-pc",
    }

    def setUp(self):
        super().setUp()
        self.offer = dict(self.OFFER, game=dict(self.OFFER["game"], sha256=netplay.file_sha256(self.rom["path"])))
        self.win.playlist_manager = _Playlists([self.rom])

    def _join(self, address="192.168.1.20", code="K7MQ2P"):
        self.assertTrue(self.coordinator.join(self.rom))
        self.coordinator._join(address, code)
        return self.joins[-1]

    def test_the_check_then_the_game_connecting(self):
        self.check_result = self.offer
        dialog = self._join()
        self.assertEqual(self.checked, ("192.168.1.20", "K7MQ2P", "pc"))
        self.assertEqual(dialog.calls[0], ("show_checking", ()))
        self.assertEqual(dialog.calls[1], ("show_checking", ("netplay.join.starting",)))
        rom, launch = self.win.game.launches[0]
        self.assertEqual(rom["path"], self.rom["path"])
        self.assertEqual((launch.role, launch.address, launch.port), (CLIENT, "192.168.1.20", 55435))
        self.assertEqual(launch.core_filename, netplay.local_core_filename("snes9x_libretro.so"))
        self.assertTrue(dialog.finished)
        self.assertIsNone(self.coordinator.join_dialog)
        self.assertEqual(self.coordinator.session["peer"], "living-room-pc")
        self.assertEqual(self.win.config_manager.last_address, "192.168.1.20")

    def test_the_dialog_is_for_the_game_with_the_last_address(self):
        self.win.config_manager.last_address = "10.0.0.9"
        self.assertTrue(self.coordinator.join(self.rom))
        kwargs = self.joins[-1].kwargs
        self.assertEqual((kwargs["address"], kwargs["game"], kwargs["console"]),
                         ("10.0.0.9", "Super Game", "Super Nintendo"))
        self.joins[-1].cancel()
        self.assertIsNone(self.coordinator._join_rom)
        self.assertFalse(self.coordinator.join({"console": "GBA", "path": "/x.gba"}))

    def test_an_address_that_answered_is_remembered_and_one_that_did_not_is_not(self):
        for code, kept in (
            (netplay_check.UNREACHABLE, False),
            (netplay_check.PROTOCOL_ERROR, False),
            (netplay_check.WRONG_CODE, True),
            (netplay.DIFFERENT_GAME, True),
        ):
            self.win.config_manager.last_address = ""
            self.check_result = netplay_check.CheckError(code)
            self._join(address="10.0.0.9")
            self.joins[-1].cancel()
            self.assertEqual(self.win.config_manager.last_address, "10.0.0.9" if kept else "", code)

    def test_joining_from_another_game_names_the_hosts(self):
        from pathlib import Path

        other_path = Path(self._dir.name) / "Other Game.sfc"
        other_path.write_bytes(b"other")
        other = {"name": "Other Game", "console": "SFC", "path": str(other_path)}
        self.win.playlist_manager = _Playlists([self.rom, other])
        self.check_result = self.offer
        self.assertTrue(self.coordinator.join(other))
        self.coordinator._join("192.168.1.20", "K7MQ2P")
        self.assertEqual(
            self.joins[-1].calls[-1],
            ("show_error", ("netplay.error.other_game(console=Super Nintendo,game=Super Game,picked=Other Game)",)),
        )
        self.assertEqual(self.win.game.launches, [])

    def test_the_host_hears_the_joiner_started_from_another_game(self):
        self.coordinator.host(self.rom)
        _FakeServer.instances[0].on_joiner(netplay_check.OTHER_GAME, "Ana")
        self.assertEqual(
            self.hosts[0].calls,
            [("show_joiner_failed", ("netplay.host.joiner.other_game(core=<snes9x_libretro.so>,name=Ana)",))],
        )

    def test_a_game_that_does_not_start_keeps_the_dialog(self):
        self.check_result = self.offer
        self.win.game.result = (False, "boom")
        dialog = self._join()
        self.assertEqual(dialog.calls[-1], ("show_error", ("netplay.error.launch_failed(error=boom)",)))
        self.assertIsNone(self.coordinator.session)
        self.assertFalse(dialog.finished)

    def test_stop_pressed_while_the_joiner_game_starts_closes_quietly(self):
        self.check_result = self.offer
        self.win.game.result = (False, None)
        dialog = self._join()
        self.assertTrue(dialog.finished)
        self.assertIsNone(self.coordinator.join_dialog)
        self.assertEqual([c for c in dialog.calls if c[0] == "show_error"], [])

    def test_a_host_on_another_system_names_the_core_file_differently(self):
        other = dict(self.offer, core=dict(self.offer["core"], filename="snes9x_libretro.dll"))
        self.check_result = other
        self._join()
        _rom, launch = self.win.game.launches[0]
        from openemux.core.platform import CORE_SUFFIX

        self.assertEqual(launch.core_filename, f"snes9x_libretro{CORE_SUFFIX}")

    def test_every_refusal_has_its_words(self):
        cases = {
            netplay_check.UNREACHABLE: "netplay.error.unreachable(address=192.168.1.20)",
            netplay_check.WRONG_CODE: "netplay.error.wrong_code(address=192.168.1.20)",
            netplay_check.HOST_FAILED: "netplay.error.host_failed(address=192.168.1.20)",
            netplay_check.PROTOCOL_ERROR: "netplay.error.protocol_error",
        }
        for code, text in cases.items():
            self.check_result = netplay_check.CheckError(code)
            dialog = self._join()
            self.assertEqual(dialog.calls[-1], ("show_error", (text,)), code)
            dialog.cancel()

    def test_the_game_or_core_not_matching(self):
        other = dict(self.offer, game=dict(self.offer["game"], sha256="0" * 64))
        self.check_result = other
        dialog = self._join()
        self.assertEqual(dialog.calls[-1], ("show_error", ("netplay.error.different_game(game=Super Game)",)))
        dialog.cancel()
        self.check_result = dict(self.offer, core=dict(self.offer["core"], version="2.0"))
        dialog = self._join()
        self.assertEqual(
            dialog.calls[-1],
            ("show_error", (f"netplay.error.core_version(console=Super Nintendo,core=<snes9x_libretro{CORE_SUFFIX}>)",)),
        )

    def test_an_android_hosts_core_is_named_as_this_computer_names_it(self):
        # Issue 1284: the Android app's file is the same core as ours.
        core = dict(self.offer["core"], filename="snes9x_libretro_android.so", version="2.0")
        self.check_result = dict(self.offer, core=core)
        dialog = self._join()
        self.assertEqual(
            dialog.calls[-1],
            ("show_error", (f"netplay.error.core_version(console=Super Nintendo,core=<snes9x_libretro{CORE_SUFFIX}>)",)),
        )
        self.coordinator._judged = {}
        self.assertEqual(
            self.coordinator.error_text(netplay_check.CORE_MISSING, "192.168.1.20"),
            "netplay.error.core_missing(console=,core=)",
        )

    def test_a_console_outside_the_allowlist_is_never_searched(self):
        self.check_result = dict(self.offer, game=dict(self.offer["game"], console="GBA"))
        dialog = self._join()
        self.assertEqual(dialog.calls[-1], ("show_error", ("netplay.error.missing_game(game=Super Game)",)))

    def test_an_unexpected_failure_is_a_protocol_error(self):
        self.check_result = RuntimeError("boom")
        dialog = self._join()
        self.assertEqual(dialog.calls[-1], ("show_error", ("netplay.error.protocol_error",)))

    def test_a_check_that_ends_after_the_dialog_closed_is_dropped(self):
        self.coordinator.join(self.rom)
        dialog = self.joins[-1]
        self.coordinator._worker = lambda target: None
        self.coordinator._join("1.2.3.4", "K7MQ2P")
        attempt = self.coordinator._attempt
        dialog.cancel()
        self.coordinator._join_failed(attempt, netplay_check.WRONG_CODE, "1.2.3.4")
        self.coordinator._launch_client(attempt, "1.2.3.4", "K7MQ2P", self.offer, 55435)
        self.assertEqual(dialog.calls, [("show_checking", ())])
        self.assertEqual(self.win.game.launches, [])
        self.coordinator._join("1.2.3.4", "K7MQ2P")  # no dialog: nothing
        self.coordinator._client_started(True, None)
        self.coordinator._client_started(False, "x")


class SessionTests(_CoordinatorCase):
    def _host_session(self):
        self.coordinator.host(self.rom)
        _FakeServer.instances[0].start_host("Ana")
        return self.hosts[0]

    def test_nothing_happens_outside_a_session(self):
        self.win.runtime_manager.events = [netplay.PEER_LEFT]
        self.coordinator.poll_session()
        self.assertEqual(self.win.game.stopped, 0)
        self.assertFalse(self.coordinator.on_game_ended({}))

    def test_the_join_closes_the_host_dialog(self):
        dialog = self._host_session()
        self.win.runtime_manager.events = [netplay.JOINED]
        self.coordinator.poll_session()
        self.assertTrue(dialog.finished)
        self.assertTrue(_FakeServer.instances[0].stopped)
        self.assertTrue(self.coordinator.session["joined"])
        self.win.runtime_manager.events = [netplay.JOINED]
        self.coordinator.poll_session()

    def test_the_other_player_leaving_stops_the_game_with_a_message(self):
        self._host_session()
        self.win.runtime_manager.events = [netplay.JOINED, netplay.PEER_LEFT, netplay.CONNECT_FAILED]
        self.coordinator.poll_session()
        self.assertEqual(self.win.game.stopped, 1)
        self.assertTrue(self.coordinator.on_game_ended({}))
        self.assertEqual(self.alerts, [("netplay.left.heading", "netplay.left.body(name=Ana)")])
        self.assertIsNone(self.coordinator.session)

    def test_a_failed_connection_stops_the_game_with_its_message(self):
        self._host_session()
        self.coordinator.session["peer"] = ""
        self.win.runtime_manager.events = [netplay.WRONG_PASSWORD]
        self.coordinator.poll_session()
        self.assertTrue(self.coordinator.on_game_ended({}))
        self.assertEqual(self.alerts[0][0], "netplay.failed.heading")
        self.assertTrue(self.hosts[0].finished)

    def test_someone_else_joining_the_host_stops_the_game(self):
        self._host_session()
        with self.assertLogs(coordinator_module.logger, "WARNING"):
            self.win.runtime_manager.events = [netplay.INTRUDER]
            self.coordinator.poll_session()
        self.assertEqual(self.win.game.stopped, 1)
        self.assertTrue(self.coordinator.on_game_ended({}))
        self.assertEqual(self.alerts[0][0], "netplay.failed.heading")

    def test_a_game_closed_on_this_side_ends_quietly(self):
        self._host_session()
        self.win.runtime_manager.events = [netplay.JOINED]
        self.coordinator.poll_session()
        self.assertFalse(self.coordinator.on_game_ended({}))
        self.assertEqual(self.alerts, [])

    def test_a_joiner_who_never_connects_ends_the_session(self):
        # Issue 1344: past the check, "go" sent, and nothing ever connects.
        dialog = self._host_session()
        self.assertEqual(len(self.deadlines), 1)
        with self.assertLogs(coordinator_module.logger, "INFO") as logs:
            self.assertFalse(self._deadline())
        self.assertIn("never connected", logs.output[-1])
        self.assertEqual(self.win.game.stopped, 1)
        self.assertEqual(self.coordinator.session["end"], coordinator_module.FAILED)
        self.assertTrue(self.coordinator.on_game_ended({}))
        self.assertEqual(
            self.alerts,
            [("netplay.failed.heading", f"netplay.failed.body(check_port={netplay.CHECK_PORT},port={netplay.NETPLAY_PORT})")],
        )
        self.assertTrue(dialog.finished)

    def test_a_joiner_who_connects_in_time_is_left_alone(self):
        self._host_session()
        self.win.runtime_manager.events = [netplay.JOINED]
        self.coordinator.poll_session()
        self._deadline()
        self.assertEqual(self.win.game.stopped, 0)
        self.assertIsNone(self.coordinator.session["end"])

    def test_a_join_logged_as_the_deadline_runs_out_still_counts(self):
        self._host_session()
        self.win.runtime_manager.events = [netplay.JOINED]
        self._deadline()
        self.assertTrue(self.coordinator.session["joined"])
        self.assertEqual(self.win.game.stopped, 0)

    def test_a_deadline_from_a_session_already_over_does_nothing(self):
        self._host_session()
        self.coordinator.on_game_ended({})
        self._deadline()
        self.assertEqual(self.win.game.stopped, 0)
        # Nor one whose session already failed some other way.
        self._host_session()
        self.win.runtime_manager.events = [netplay.CONNECT_FAILED]
        self.coordinator.poll_session()
        self._deadline()
        self.assertEqual(self.win.game.stopped, 1)

    def test_no_deadline_when_the_host_game_never_listens_or_nobody_waits(self):
        self.coordinator.host(self.rom)
        self.listening = False
        _FakeServer.instances[0].start_host("Ana")
        self.assertEqual(self.deadlines, [])
        # Armed with no session (cancelled meanwhile), or one already joined.
        self.coordinator.session = None
        self.coordinator._arm_join_deadline()
        self.coordinator.session = {"role": HOST, "peer": "Ana", "joined": True, "end": None, "internet": False}
        self.coordinator._arm_join_deadline()
        self.coordinator.session = {"role": netplay.CLIENT, "peer": "Ana", "joined": False, "end": None}
        self.coordinator._arm_join_deadline()
        self.assertEqual(self.deadlines, [])

    def test_a_crash_during_the_session_says_so_with_the_log_a_button_away(self):
        # Issue 1343: RetroArch died on its own; nothing on this side had
        # logged an end, and the library used to come back without a word.
        self._host_session()
        self.win.runtime_manager.events = [netplay.JOINED]
        self.coordinator.poll_session()
        with self.assertLogs(coordinator_module.logger, "WARNING"):
            self.assertTrue(self.coordinator.on_game_ended({"crashed": True, "exit_code": -11, "crash_signal": 11}))
        self.assertEqual(self.alerts, [("netplay.crashed.heading", "netplay.crashed.body.signal(signal=SIGSEGV)")])
        self.assertIsNone(self.coordinator.session)
        self.show_logs[0]()
        self.assertEqual(self.win.log_panel, [True])

    def test_a_crash_by_a_signal_with_no_name_gives_its_number(self):
        self._join_free_session()
        with self.assertLogs(coordinator_module.logger, "WARNING"):
            self.assertTrue(self.coordinator.on_game_ended({"crashed": True, "exit_code": 178, "crash_signal": 50}))
        self.assertEqual(self.alerts, [("netplay.crashed.heading", "netplay.crashed.body.signal(signal=50)")])

    def test_big_picture_gets_the_message_without_the_log_button(self):
        # The log panel is the desktop window's, out of sight behind Big Picture.
        self._join_free_session()
        self.win.big_picture = True
        self.win.big_picture_shell = object()
        with self.assertLogs(coordinator_module.logger, "WARNING"):
            # SIGSEGV: Windows' signal module has no SIGKILL.
            self.assertTrue(self.coordinator.on_game_ended({"crashed": True, "exit_code": -11, "crash_signal": 11}))
        self.assertEqual(self.alerts, [("netplay.crashed.heading", "netplay.crashed.body.signal(signal=SIGSEGV)")])
        self.assertEqual(self.show_logs, [])

    def test_the_other_player_leaving_wins_over_the_crash(self):
        # A game stopped after they left is ours; and their leaving said it first.
        self._host_session()
        self.win.runtime_manager.events = [netplay.JOINED, netplay.PEER_LEFT]
        self.coordinator.poll_session()
        self.assertTrue(self.coordinator.on_game_ended({"crashed": True, "exit_code": -15, "crash_signal": 15}))
        self.assertEqual(self.alerts[0][0], "netplay.left.heading")

    def _join_free_session(self):
        self.coordinator.session = {
            "role": netplay.HOST, "peer": "Ana", "joined": True, "end": None, "internet": False,
        }

    def test_left_with_no_name(self):
        self._host_session()
        self.coordinator.session.update(peer="", end=coordinator_module.LEFT)
        self.coordinator.on_game_ended({})
        self.assertEqual(self.alerts, [("netplay.left.heading", "netplay.left.body(name=?)")])


class _NetplayRuntime(_Runtime):
    def launch(self, path, console, state_slot=None, resume=True, check_bios=True, netplay_launch=None):
        self.netplay_launch = netplay_launch
        return super().launch(path, console, state_slot=state_slot, resume=resume, check_bios=check_bios)


@needs_display
class GameSessionTests(_SessionCase):
    def setUp(self):
        super().setUp()
        self.runtime = _NetplayRuntime()
        self.win.runtime_manager = self.runtime
        self.done = []

    def _launch(self):
        side = NetplayLaunch(CLIENT, "K7MQ2P", "pc", "snes9x_libretro.so", address="1.2.3.4")
        self.session.launch_netplay(self.rom(), side, lambda ok, error: self.done.append((ok, error)))
        return side

    def test_a_session_launch_skips_the_core_download_and_the_bios(self):
        self.missing_bios = ["bios.bin"]
        side = self._launch()
        self.assertIs(self.runtime.netplay_launch, side)
        self.assertFalse(self.runtime.resumed)
        self.assertFalse(self.runtime.checked_bios)
        self.assertEqual(self.core_calls, [])
        self.assertEqual(self.done, [(True, None)])

    def test_busy(self):
        self.runtime.running = True
        self._launch()
        self.assertEqual(self.done, [(False, self.said("netplay.error.busy"))])

    def test_a_refused_launch_goes_to_the_caller_not_a_toast(self):
        self.runtime.launch_result = (False, "toast.launch_busy")
        self.toasts.clear()
        self._launch()
        self.assertEqual(self.done, [(False, self.said("toast.launch_busy"))])
        self.assertEqual([t for t in self.toasts if "launch_busy" in t], [])

    def test_big_pictures_splash_is_closed_on_a_failure(self):
        splash = mock.Mock()
        self.runtime.launch_result = (False, "boom")
        with mock.patch.object(self.session, "_splash", return_value=splash):
            self._launch()
        splash.close.assert_called()
        self.assertEqual(self.done, [(False, "boom")])

    def test_stopped_before_it_came_up(self):
        self.defer_worker()
        self.runtime.launch_result = (False, None)
        self._launch()
        self.session.stop()
        self.run_worker()
        self.assertEqual(self.done, [(False, None)])

    def test_no_relaunch_during_a_session(self):
        self.runtime.running = True
        self.runtime.active_netplay = NetplayLaunch(HOST, "C", "pc", "snes9x_libretro.so")
        self.assertFalse(self.session.relaunch())
        self.assertFalse(self.session.apply_input_changes())
        self.assertEqual(self.runtime.relaunched, [])

    def test_the_poll_hands_the_session_its_events_and_end(self):
        coordinator = mock.Mock()
        coordinator.on_game_ended.return_value = True
        self.win._netplay_coordinator = coordinator
        rom = self.rom()
        self.runtime.poll_result = {"rom": rom, "ran_for": 120, "exit_code": 0}
        self.toasts.clear()
        self.session.poll()
        coordinator.poll_session.assert_called_once()
        coordinator.on_game_ended.assert_called_once()
        self.assertEqual(self.toasts, [])
        coordinator.on_game_ended.return_value = False
        self.session.poll()
        self.assertTrue(self.toasts)


@needs_display
class TheWindowsWiringTests(WindowCase):
    def test_the_primary_menu_has_no_join_a_game(self):
        # Joining starts from the game itself (issue 1105).
        model = self.win.primary_menu_button.get_menu_model()
        section = model.get_item_link(0, "section")
        actions = [
            section.get_item_attribute_value(i, "action", None).get_string()
            for i in range(section.get_n_items())
        ]
        self.assertNotIn("win.join-game", actions)
        self.assertIsNone(self.win.lookup_action("join-game"))

    def test_join_someones_game_on_a_game(self):
        rom = self.rom("SFC")
        with mock.patch.object(NetplayCoordinator, "join") as join:
            self.win.join_game(rom)
        join.assert_called_once_with(rom)
        self.assertIs(self.win.netplay, self.win.netplay)

    def test_play_together_on_a_game(self):
        rom = self.rom("SFC")
        self.assertTrue(self.win.can_play_together(rom))
        self.assertFalse(self.win.can_play_together({"console": "SFC"}))
        with mock.patch.object(NetplayCoordinator, "host") as host:
            self.win.play_together(rom)
        host.assert_called_once_with(rom)

    def test_the_context_menu_asks_host_or_join(self):
        from openemux.ui.context_menu import Submenu
        from openemux.ui.rom_context import RomContextMenuServices

        services = RomContextMenuServices(self.win)
        rom = self.rom("SFC")
        menus = [entry for entry in services.build_submenus(rom) if isinstance(entry, Submenu)]
        labels = [menu.label for menu in menus]
        self.assertIn(self.said("netplay.menu.play_together"), labels)
        menu = menus[labels.index(self.said("netplay.menu.play_together"))]
        self.assertEqual(menu.icon_name, "system-users-symbolic")
        self.assertEqual(
            [entry[0] for entry in menu.entries],
            [self.said("netplay.menu.host"), self.said("netplay.menu.join_game")],
        )
        with mock.patch.object(self.win, "play_together") as play, \
                mock.patch.object(self.win, "join_game") as join:
            menu.entries[0][1]()
            menu.entries[1][1]()
        play.assert_called_once_with(rom)
        join.assert_called_once_with(rom)
        gba = dict(rom, console="GBA")
        labels = [getattr(entry, "label", None) for entry in services.build_submenus(gba)]
        self.assertNotIn(self.said("netplay.menu.play_together"), labels)


if __name__ == "__main__":
    unittest.main()
