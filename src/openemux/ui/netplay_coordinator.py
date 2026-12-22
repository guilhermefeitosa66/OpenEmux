"""Playing together, from the click to the end of the session (issue 1075).

The host: "Play together" on a game prepares its core, refuses a console or
core outside the allowlist, hashes the file, opens the check channel and
shows the address and the code. A joiner who passes the check gets the
host's game started, and is told to connect once RetroArch listens.

The joiner: "Join someone's game" on the same game takes the address (the
last one reached comes filled in) and the code, runs the check against its
own library and cores, and starts its game, connecting. RetroArch itself is
given no password: the check is what lets a player in (issue 1105).

During the session the launch log says when the other player joined or left:
leaving stops this side's game too, with a plain message instead of the
usual "played for" toast.

Over the internet (issue 1283) the host picks "Over the internet" in its
dialog: after a one-time warning, OpenEmux opens a session on the fastest of
libretro's relays and shows an invite. A relay link before the check passes
is handed to the check (``CheckServer.serve_connection``); the first one after
is the game, bridged to the host's own RetroArch on loopback; any later one
is closed, so the invite works once. The joiner pastes the invite instead of
an address: the check runs over the relay, then its RetroArch connects to a
loopback port forwarded into the session (``LocalBridge``). RetroArch's own
settings are the same as on a local network.

The network and the hashing run on worker threads; everything that touches
a widget comes back through ``GLib.idle_add``.
"""

import logging
import os
import signal
import socket
import threading
from pathlib import Path

from openemux.core import netplay, netplay_check, netplay_relay
from openemux.core.systems import get_system_display_name, resolve_system_id
from openemux.ui import netplay_dialogs

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib

logger = logging.getLogger(__name__)

#: How long the host's check thread waits for its own game to come up: a
#: first launch can include the shader cache and an unpacked AppImage.
HOST_START_TIMEOUT = 120.0

#: How long the host's game waits for the joiner's to connect once "go" is
#: sent (issue 1344). The Android host gives 30 s; a computer joining may
#: start RetroArch cold (an AppImage retried unpacked, a first shader cache),
#: so the desktop allows twice that before it gives up on the joiner.
JOIN_TIMEOUT = 60

#: How a session ended on the other side, for the message.
LEFT = "left"
FAILED = "failed"

#: The joiner's errors over the internet, as ``netplay.error.<code>`` names them.
RELAY_UNREACHABLE = "relay_unreachable"
INVITE_USED = "invite_used"
INVITE_INVALID = "invite_invalid"
INVITE_VERSION = "invite_version"

#: The host's RetroArch listens before the joiner is told to connect, but the
#: relay's link is given a few tries all the same.
GAME_CONNECT_ATTEMPTS = 5
GAME_CONNECT_TIMEOUT = 1.0

#: The relay whose link the current thread is checking, if any: the check
#: calls ``_start_host`` on that same thread, which is how the host knows the
#: game it starts was won through the relay (issue 1344).
_relay_check = threading.local()


class _HostRelay:
    """The host's session on a relay, from the invite to the end of the game.

    ``on_link`` runs on the relay's thread: before the check passed, a link is
    a joiner to check; the first one after, the game, bridged to RetroArch on
    loopback; anything later, or after ``close``, is closed at once.
    """

    def __init__(self, coordinator):
        self.coordinator = coordinator
        self.session = None
        self.region = None
        self.game = None
        self.closed = False
        #: True once a joiner checked through the relay got the game started.
        self.checked = False
        self._linking = False
        self._lock = threading.Lock()

    def on_link(self, sock):
        coordinator = self.coordinator
        server = coordinator.server
        with self._lock:
            if self.closed or server is None or self.game is not None or self._linking:
                sock.close()
                return
            if not server.started:
                coordinator._worker(lambda: self._check(server, sock))
                return
            # The game's link: claimed now, connected outside the lock, so a
            # Cancel on the main loop never waits on the connect.
            self._linking = True
        local = self._connect_game()
        with self._lock:
            self._linking = False
            if local is None or self.closed:
                sock.close()
                if local is not None:
                    local.close()
                return
            self.game = coordinator._bridge(sock, local)
            self.game.start()
        logger.info("netplay: the other player's game came in through the relay")

    def _check(self, server, sock):
        # Not ``serve_connection``'s answer: it says the game started, which a
        # network joiner checked meanwhile does too.
        _relay_check.relay = self
        try:
            server.serve_connection(sock)
        finally:
            _relay_check.relay = None

    def _connect_game(self):
        """The host's RetroArch on loopback, given a few tries; ``None`` when it never answers."""
        coordinator = self.coordinator
        for attempt in range(GAME_CONNECT_ATTEMPTS):
            try:
                return coordinator._connect_local(("127.0.0.1", netplay.NETPLAY_PORT), timeout=GAME_CONNECT_TIMEOUT)
            except OSError as exc:
                logger.info("netplay: the host's game is not listening for the relay yet: %s", exc)
                if attempt + 1 < GAME_CONNECT_ATTEMPTS and not self.closed:
                    coordinator._sleep(GAME_CONNECT_TIMEOUT)
        logger.warning("netplay: the host's game never took the relay's connection")
        return None

    def on_closed(self, reason):
        """From the relay's thread: the relay dropped the session."""
        self.coordinator._idle(self.coordinator._relay_dropped, self, reason)

    def close(self):
        with self._lock:
            self.closed = True
            session, game = self.session, self.game
        if session is not None:
            session.close()
        if game is not None:
            game.stop()


def _run_in_worker(target):
    """Run ``target`` on a daemon thread; the seam the tests replace."""
    threading.Thread(target=target, name="openemux-netplay", daemon=True).start()


class NetplayCoordinator:
    """Owns the dialogs, the check channel and the running session."""

    def __init__(
        self,
        window,
        worker=_run_in_worker,
        idle=GLib.idle_add,
        server_factory=netplay_check.CheckServer,
        check=netplay_check.check_host,
        wait_listening=netplay_check.wait_listening,
        addresses=netplay.local_addresses,
        nick=netplay.default_nick,
        new_code=netplay.new_code,
        rank_relays=netplay_relay.rank_regions,
        open_relay=netplay_relay.open_session,
        lookup_relay=netplay_relay.lookup_relay,
        relay_join=netplay_relay.relay_join,
        check_over=netplay_check.check_over,
        local_bridge=netplay_relay.LocalBridge,
        connect_local=socket.create_connection,
        bridge=netplay_relay.Bridge,
        warn=netplay_dialogs.internet_warning,
        sleep=None,
        timeout_add=GLib.timeout_add_seconds,
    ):
        self.win = window
        self.t = window.t
        self._worker = worker
        self._idle = idle
        self._server_factory = server_factory
        self._check = check
        self._wait_listening = wait_listening
        self._addresses = addresses
        self._nick = nick
        self._new_code = new_code
        self._rank_relays = rank_relays
        self._open_relay = open_relay
        self._lookup_relay = lookup_relay
        self._relay_join = relay_join
        self._check_over = check_over
        self._local_bridge = local_bridge
        self._connect_local = connect_local
        self._bridge = bridge
        self._warn = warn
        self._sleep = sleep or __import__("time").sleep
        self._timeout_add = timeout_add
        #: The host's relay session (issue 1283), from the invite to the game's end.
        self.relay = None
        #: The joiner's loopback port into the relay, while its game runs.
        self.join_bridge = None
        #: The host's side while its dialog is open: the check channel, the
        #: dialog, and the game, core and code it offers.
        self.server = None
        self.host_dialog = None
        self.hosting = None
        #: True between "Play together" and the dialog (core, hash).
        self.preparing = False
        #: The joiner's dialog, and the check running for it.
        self.join_dialog = None
        self._attempt = None
        self._judged = {}
        #: The game "Join someone's game" was picked on.
        self._join_rom = None
        #: The running session: ``role``, ``peer``, ``joined``, ``end``.
        self.session = None

    # -- shared ----------------------------------------------------------------
    def can_play_together(self, rom):
        """Is "Play together" offered on this game?"""
        return bool(rom.get("path")) and netplay.console_allowed(rom.get("console"))

    def busy(self):
        """A game, a session or one of the dialogs is already up: say so."""
        if self.host_dialog is not None:
            self.host_dialog.present(self.win)
            return True
        if self.join_dialog is not None:
            self.join_dialog.present(self.win)
            return True
        if self.preparing or self.session is not None or self.win.runtime_manager.is_running():
            self._error(self.t("netplay.error.busy"))
            return True
        return False

    def _big_picture_shell(self):
        """The Big Picture shell while the mode is on, else ``None`` (issue 1258)."""
        if not getattr(self.win, "big_picture", False):
            return None
        return getattr(self.win, "big_picture_shell", None)

    def _host_view(self, *args, **kwargs):
        """The host's dialog, or its page in Big Picture, where a pad cannot use a dialog."""
        shell = self._big_picture_shell()
        if shell is not None:
            return shell.netplay_host_page(*args, **kwargs)
        return netplay_dialogs.HostDialog(*args, **kwargs)

    def _join_view(self, *args, **kwargs):
        """The joiner's dialog, or its page in Big Picture: the pad types on the keyboard there."""
        shell = self._big_picture_shell()
        if shell is not None:
            return shell.netplay_join_page(*args, **kwargs)
        return netplay_dialogs.JoinDialog(*args, **kwargs)

    def _error(self, body):
        return netplay_dialogs.alert(self.win, self.t, self.t("netplay.error.heading"), body)

    def _core_name(self, filename):
        return self.win.core_catalog.display_name_for(filename)

    # -- hosting ---------------------------------------------------------------
    def host(self, rom):
        """"Play together" on ``rom``: prepare, check, then show the code."""
        if not self.can_play_together(rom) or self.busy():
            return False
        console = resolve_system_id(rom["console"])
        self.preparing = True

        def _work():
            try:
                state = self.win.prepare_console_core(console, rom_path=rom["path"])
                if state == "opt_in":
                    # Never fetched unasked (issue 1142): the same dialog as a
                    # launch, saying where to get the core.
                    self._idle(self._opt_in, rom)
                    return
                if state != "ready":
                    self._idle(self._prepare_failed, self.t(
                        "netplay.error.prepare_failed", console=get_system_display_name(console)
                    ))
                    return
                launcher = self.win.runtime_manager.retroarch_launcher
                core_path = launcher.resolve_core_path(console, rom["path"])
                filename = Path(core_path).name if core_path else ""
                if not netplay.core_allowed(console, filename):
                    self._idle(self._disallowed, console)
                    return
                sha256 = netplay.file_sha256(rom["path"])
                size = os.path.getsize(rom["path"])
            except Exception as exc:
                logger.exception("netplay: cannot prepare %s", rom.get("path"))
                self._idle(self._prepare_failed, self.t("netplay.error.launch_failed", error=str(exc)))
                return
            self._idle(self._open_host, rom, console, filename, sha256, size)

        self._worker(_work)
        return True

    def _opt_in(self, rom):
        self.preparing = False
        self.win.game._ask_for_opt_in_core(rom)

    def _prepare_failed(self, body):
        self.preparing = False
        self._error(body)
        return GLib.SOURCE_REMOVE

    def _disallowed(self, console):
        self.preparing = False
        names = netplay.allowed_core_names(console, self._core_name)
        netplay_dialogs.alert(
            self.win, self.t, self.t("netplay.disallowed.heading"),
            self.t("netplay.disallowed.body", console=get_system_display_name(console), cores=", ".join(names)),
        )
        return GLib.SOURCE_REMOVE

    def _open_host(self, rom, console, filename, sha256, size):
        self.preparing = False
        name, version = self.win.core_catalog.identity_for(filename)
        title = rom.get("name") or Path(rom["path"]).stem
        code = self._new_code()
        offer = {
            "game": {"title": title, "console": console, "sha256": sha256, "size": size},
            "core": {"filename": filename, "name": name or "", "version": version or ""},
            "nick": self._nick(),
        }
        server = self._server_factory(offer, code, self._on_joiner, self._start_host)
        try:
            server.start()
        except OSError as exc:
            logger.warning("netplay: the check port is taken: %s", exc)
            self._error(self.t("netplay.error.port_busy", port=netplay.CHECK_PORT))
            return GLib.SOURCE_REMOVE
        self.server = server
        self.hosting = {"rom": rom, "filename": filename, "code": code, "offer": offer}
        extra = {}
        if self._big_picture_shell() is None:
            # Over the internet is the desktop's: the invite is copied into a
            # message, which a television and a pad do not do (issue 1283).
            extra["on_mode"] = self._host_mode
        self.host_dialog = self._host_view(
            self.t, title, get_system_display_name(console), self._addresses(), code,
            on_cancel=self._host_closed, **extra,
        )
        self.host_dialog.present(self.win)
        logger.info("netplay: hosting %s on %s", title, filename)
        return GLib.SOURCE_REMOVE

    # -- hosting over the internet (issue 1283) --------------------------------
    def _consent(self, on_yes, on_no):
        """The warning, the first time on this computer; then ``on_yes()`` or ``on_no()``."""
        config = self.win.config_manager
        if config.get_netplay_internet_ok():
            on_yes()
            return

        def _answer(accepted):
            if accepted:
                config.set_netplay_internet_ok(True)
                on_yes()
            else:
                on_no()

        self._warn(self.win, self.t, _answer)

    def _host_mode(self, mode):
        """The host's dialog switched between "On this network" and "Over the internet"."""
        self._close_relay()
        if mode != netplay_dialogs.INTERNET:
            return
        self._consent(self._open_host_relay, self._declined_internet)

    def _declined_internet(self):
        dialog = self.host_dialog
        if dialog is not None:
            dialog.set_mode(netplay_dialogs.LAN)
            dialog.show_waiting()

    def _open_host_relay(self):
        if self.host_dialog is None or self.hosting is None:
            return
        relay = _HostRelay(self)
        self.relay = relay

        def _work():
            try:
                ranked = self._rank_relays()
                region, session = self._open_relay(ranked, relay.on_link, relay.on_closed)
            except netplay_relay.RelayError as exc:
                logger.info("netplay: no relay: %s", exc)
                self._idle(self._relay_failed, relay)
                return
            self._idle(self._relay_opened, relay, region, session)

        self._worker(_work)

    def _relay_opened(self, relay, region, session):
        relay.session = session
        relay.region = region
        if relay is not self.relay or self.host_dialog is None or self.hosting is None:
            # Back to "On this network", or the dialog closed, while it opened.
            relay.close()
            return GLib.SOURCE_REMOVE
        invite = netplay_relay.encode_invite(region, session.session_id, self.hosting["code"])
        self.host_dialog.show_invite(invite, region)
        return GLib.SOURCE_REMOVE

    def _relay_failed(self, relay):
        if relay is self.relay:
            self.relay = None
            if self.host_dialog is not None:
                self.host_dialog.show_relay_failed(self.t(f"netplay.error.{RELAY_UNREACHABLE}"))
        return GLib.SOURCE_REMOVE

    def _relay_dropped(self, relay, reason):
        """The relay ended the session: no more invite, or the game is cut off."""
        if relay is not self.relay:
            return GLib.SOURCE_REMOVE
        logger.info("netplay: the relay dropped the session: %s", reason)
        session = self.session
        if session is not None and session["role"] == netplay.HOST and relay.game is not None:
            session["internet"] = True
            self._fail_session()
            return GLib.SOURCE_REMOVE
        self._close_relay()
        if self.host_dialog is not None:
            self.host_dialog.show_relay_failed(self.t(f"netplay.error.{RELAY_UNREACHABLE}"))
        return GLib.SOURCE_REMOVE

    def _close_relay(self):
        relay, self.relay = self.relay, None
        if relay is not None:
            relay.close()

    def _joiner_text(self, status, nick):
        core = self._core_name(self.hosting["filename"]) if self.hosting else ""
        return self.t(f"netplay.host.joiner.{status}", name=nick or "?", core=core)

    def _on_joiner(self, status, nick):
        """From the check thread: a joiner got past the code, or (once) one of another version."""
        if status != netplay_check.READY:
            logger.info("netplay: a joiner failed the check: %s", status)
            self._idle(self._show_joiner_failed, status, nick)

    def _show_joiner_failed(self, status, nick):
        if self.host_dialog is not None:
            self.host_dialog.show_joiner_failed(self._joiner_text(status, nick))
        return GLib.SOURCE_REMOVE

    def _start_host(self, nick):
        """From the check thread: start the host's game, then wait until it listens.

        The port for the joiner, or ``None`` when the game did not start.
        """
        done = threading.Event()
        outcome = {}

        def _finished(ok):
            outcome["ok"] = ok
            done.set()

        self._idle(self._launch_host, nick, _finished)
        if not done.wait(HOST_START_TIMEOUT) or not outcome.get("ok"):
            return None
        if not self._wait_listening(netplay.NETPLAY_PORT, stopped=lambda: self.server is None):
            if self.server is None:
                # The host cancelled while the game started: its dialog's
                # close already stops the game, and nothing failed (issue 1438).
                logger.info("netplay: the host cancelled while its game started")
                return None
            logger.warning("netplay: the host's game never listened on %s", netplay.NETPLAY_PORT)
            self._idle(self._fail_session)
            return None
        relay = getattr(_relay_check, "relay", None)
        if relay is not None:
            relay.checked = True
        self._idle(self._arm_join_deadline)
        return netplay.NETPLAY_PORT

    def _arm_join_deadline(self):
        """The joiner is told to connect now: give it ``JOIN_TIMEOUT`` (issue 1344)."""
        session = self.session
        if session is not None and session["role"] == netplay.HOST and not session["joined"]:
            self._timeout_add(JOIN_TIMEOUT, self._join_deadline, session)
        return GLib.SOURCE_REMOVE

    def _join_deadline(self, session):
        """The joiner passed the check but its game never connected: end the session."""
        self.poll_session()
        if session is not self.session or session["joined"] or session["end"] is not None:
            return GLib.SOURCE_REMOVE
        logger.info("netplay: the other player's game never connected; stopping")
        relay = self.relay
        if relay is not None and relay.checked:
            session["internet"] = True
        self._fail_session()
        return GLib.SOURCE_REMOVE

    def _launch_host(self, nick, finished):
        hosting = self.hosting
        if hosting is None:
            # Cancelled between the check and here.
            finished(False)
            return GLib.SOURCE_REMOVE
        if self.host_dialog is not None:
            self.host_dialog.show_starting(nick or "?")
        self.session = {
            "role": netplay.HOST, "peer": nick, "joined": False, "end": None, "internet": False,
        }
        launch = netplay.NetplayLaunch(
            role=netplay.HOST, code=hosting["code"], nick=self._nick(), core_filename=hosting["filename"],
            peer_nick=nick or "",
        )

        def _done(ok, error):
            if not ok:
                self.session = None
                if self.host_dialog is not None and error is None:
                    # Stop pressed while it started: that is the host's cancel.
                    dialog = self.host_dialog
                    self.host_dialog = None
                    self._stop_server()
                    dialog.finish()
                elif self.host_dialog is not None:
                    self.host_dialog.show_joiner_failed(self.t("netplay.error.launch_failed", error=error))
            finished(ok)

        self.win.game.launch_netplay(hosting["rom"], launch, _done)
        return GLib.SOURCE_REMOVE

    def _host_closed(self):
        """The host dialog closed: Cancel, Escape, or the session's end."""
        self.host_dialog = None
        self._stop_server()
        self._close_relay()
        session = self.session
        if session is not None and session["role"] == netplay.HOST and not session["joined"]:
            # Cancelled after a joiner passed but before it connected: the
            # host's game is not left running alone.
            self._stop_game()

    def _stop_server(self):
        server, self.server = self.server, None
        self.hosting = None
        if server is not None:
            server.stop()

    def _fail_session(self):
        """The session cannot go on: stop the game, and say so when it ends."""
        if self.session is not None and self.session["end"] is None:
            self.session["end"] = FAILED
        return self._stop_game()

    def _stop_game(self):
        self.win.game.stop()
        return GLib.SOURCE_REMOVE

    # -- joining ---------------------------------------------------------------
    def join(self, rom):
        """"Join someone's game" on ``rom``: ask for the host's address and code."""
        if not self.can_play_together(rom) or self.busy():
            return False
        self._join_rom = rom
        self.join_dialog = self._join_view(
            self.t, self._join, on_cancel=self._join_closed,
            address=self.win.config_manager.get_netplay_last_address(),
            game=self._title(rom), console=get_system_display_name(resolve_system_id(rom["console"])),
        )
        self.join_dialog.present(self.win)
        return True

    @staticmethod
    def _title(rom):
        return rom.get("name") or Path(rom.get("path") or "").stem

    def _remember_address(self, address):
        """The host answered: the next join starts from this address."""
        self.win.config_manager.set_netplay_last_address(address)

    def _join(self, address, code):
        dialog = self.join_dialog
        if dialog is None:
            return
        if netplay_relay.looks_like_invite(address):
            self._join_invite(address)
            return
        dialog.show_checking()
        attempt = object()
        self._attempt = attempt
        self._judged = {}
        nick = self._nick()

        def _work():
            try:
                offer, port = self._check(address, code, self._judge, nick=nick)
            except netplay_check.CheckError as exc:
                if exc.code not in (netplay_check.UNREACHABLE, netplay_check.PROTOCOL_ERROR):
                    self._idle(self._remember_address, address)
                self._idle(self._join_failed, attempt, exc.code, address)
                return
            except Exception:
                logger.exception("netplay: the check failed")
                self._idle(self._join_failed, attempt, netplay_check.PROTOCOL_ERROR, address)
                return
            self._idle(self._remember_address, address)
            self._idle(self._launch_client, attempt, address, code, offer, port)

        self._worker(_work)

    # -- joining over the internet (issue 1283) --------------------------------
    def _join_invite(self, invite):
        try:
            region, session_id, code = netplay_relay.read_invite(invite)
        except netplay_relay.InviteError as exc:
            error = INVITE_VERSION if exc.reason == "version" else INVITE_INVALID
            self.join_dialog.show_error(self.error_text(error, invite))
            return
        self._consent(lambda: self._join_relay(invite, region, session_id, code), lambda: None)

    def _join_relay(self, invite, region, session_id, code):
        dialog = self.join_dialog
        if dialog is None:
            return
        dialog.show_checking()
        attempt = object()
        self._attempt = attempt
        self._judged = {}
        nick = self._nick()

        def _work():
            try:
                address = self._lookup_relay(region)
                sock = self._relay_join(address, session_id)
            except Exception as exc:  # RelayError, and whatever else the lookup raises
                logger.info("netplay: the relay can't be reached: %s", exc)
                self._idle(self._join_failed, attempt, RELAY_UNREACHABLE, invite)
                return
            try:
                offer, _port = self._check_over(sock, code, self._judge, nick=nick, closed=netplay_check.UNREACHABLE)
            except netplay_check.CheckError as exc:
                # Over a relay, a hang-up is a session that is gone: the host
                # cancelled, or someone already used the invite.
                error = INVITE_USED if exc.code == netplay_check.UNREACHABLE else exc.code
                self._idle(self._join_failed, attempt, error, invite)
                return
            except Exception:
                logger.exception("netplay: the check over the relay failed")
                self._idle(self._join_failed, attempt, netplay_check.PROTOCOL_ERROR, invite)
                return
            relay = {"address": address, "session_id": session_id}
            self._idle(self._launch_client, attempt, invite, code, offer, 0, relay)

        self._worker(_work)

    def _judge(self, offer):
        """From the check thread: the joiner's verdict on the host's game."""
        console = resolve_system_id(offer["game"]["console"])
        roms = self.win.playlist_manager.load_playlist(console) if netplay.console_allowed(console) else []
        status, rom = netplay_check.judge_offer(offer, roms, self.win.core_catalog, picked=self._join_rom)
        self._judged = {"offer": offer, "rom": rom}
        return status

    def error_text(self, code, address):
        """The joiner's message for a check that failed with ``code``."""
        offer = self._judged.get("offer") or {}
        game = offer.get("game") or {}
        core = offer.get("core") or {}
        if code in (netplay.MISSING_GAME, netplay.DIFFERENT_GAME):
            return self.t(f"netplay.error.{code}", game=game.get("title") or "?")
        if code == netplay_check.OTHER_GAME:
            return self.t(
                "netplay.error.other_game", game=game.get("title") or "?",
                console=get_system_display_name(game.get("console") or ""),
                picked=self._title(self._join_rom or {}) or "?",
            )
        if code in (netplay_check.CORE_MISSING, netplay_check.CORE_VERSION):
            return self.t(
                f"netplay.error.{code}",
                # An Android host names the file its own way: name this computer's.
                core=self._core_name(netplay.local_core_filename(core["filename"])) if core.get("filename") else "",
                console=get_system_display_name(game.get("console") or ""),
            )
        if code in (netplay_check.UNREACHABLE, netplay_check.WRONG_CODE, netplay_check.HOST_FAILED):
            return self.t(f"netplay.error.{code}", address=address)
        if code in (RELAY_UNREACHABLE, INVITE_USED, INVITE_INVALID, INVITE_VERSION):
            return self.t(f"netplay.error.{code}")
        return self.t("netplay.error.protocol_error")

    def _join_failed(self, attempt, code, address):
        if attempt is self._attempt and self.join_dialog is not None:
            logger.info("netplay: the check failed: %s", code)
            self.join_dialog.show_error(self.error_text(code, address))
        return GLib.SOURCE_REMOVE

    def _launch_client(self, attempt, address, code, offer, port, relay=None):
        if attempt is not self._attempt or self.join_dialog is None:
            # The dialog was closed during the check: the host's game is up
            # and waits, so its own dialog's Cancel ends it there.
            return GLib.SOURCE_REMOVE
        rom = self._judged.get("rom")
        peer = netplay.clean_nick(offer.get("nick")) or ("?" if relay else address)
        connect_to = address
        if relay is not None:
            bridge = self._local_bridge(relay["address"], relay["session_id"], on_end=self._join_bridge_ended)
            try:
                port = bridge.start()
            except OSError as exc:
                self.join_dialog.show_error(self.t("netplay.error.launch_failed", error=str(exc)))
                return GLib.SOURCE_REMOVE
            self.join_bridge = bridge
            connect_to = "127.0.0.1"
        self.join_dialog.show_checking(self.t("netplay.join.starting"))
        self.session = {
            "role": netplay.CLIENT, "peer": peer, "joined": False, "end": None, "internet": relay is not None,
        }
        launch = netplay.NetplayLaunch(
            role=netplay.CLIENT, code=code, nick=self._nick(),
            core_filename=netplay.local_core_filename(offer["core"]["filename"]), address=connect_to, port=port,
        )
        self.win.game.launch_netplay(rom, launch, self._client_started)
        return GLib.SOURCE_REMOVE

    def _client_started(self, ok, error):
        dialog = self.join_dialog
        if ok:
            self.join_dialog = None
            self._attempt = None
            if dialog is not None:
                dialog.finish()
            return
        self.session = None
        self._stop_join_bridge()
        if dialog is None:
            return
        if error is None:
            # Stop pressed while it started: nothing to explain.
            self.join_dialog = None
            self._attempt = None
            dialog.finish()
            return
        dialog.show_error(self.t("netplay.error.launch_failed", error=error))

    def _join_closed(self):
        self.join_dialog = None
        self._attempt = None
        self._join_rom = None

    def _join_bridge_ended(self):
        """From the bridge's thread: the game's link through the relay ended or never came up."""
        self._idle(self._join_link_lost)

    def _join_link_lost(self):
        session = self.session
        if session is not None and session["role"] == netplay.CLIENT and not session["joined"]:
            # Never in: the invite was taken, or the relay went away. Once in,
            # RetroArch's own log says whether the other player left.
            logger.info("netplay: the game's link through the relay ended before the game began")
            self._fail_session()
        return GLib.SOURCE_REMOVE

    def _stop_join_bridge(self):
        bridge, self.join_bridge = self.join_bridge, None
        if bridge is not None:
            bridge.stop()

    # -- the session -----------------------------------------------------------
    def poll_session(self):
        """Called by the game's poll each second: act on what RetroArch said."""
        session = self.session
        if session is None:
            return
        for event in self.win.runtime_manager.poll_netplay():
            if event == netplay.JOINED:
                session["joined"] = True
                logger.info("netplay: the other player joined")
                relay = self.relay
                if relay is not None and session["role"] == netplay.HOST:
                    if relay.game is not None:
                        session["internet"] = True
                    else:
                        # In through the local network while the invite was up:
                        # the relay has nothing to carry.
                        self._close_relay()
                if self.host_dialog is not None:
                    dialog = self.host_dialog
                    self.host_dialog = None
                    self._stop_server()
                    dialog.finish()
            elif session["end"] is None and event in (
                netplay.PEER_LEFT, netplay.WRONG_PASSWORD, netplay.CONNECT_FAILED, netplay.INTRUDER
            ):
                if event == netplay.INTRUDER:
                    logger.warning("netplay: someone other than %r joined; stopping", session["peer"])
                session["end"] = LEFT if event == netplay.PEER_LEFT else FAILED
                logger.info("netplay: the session ended: %s", event)
                self._stop_game()

    def on_game_ended(self, result):
        """The game closed. ``True`` when the session's own message was shown."""
        session, self.session = self.session, None
        if session is None:
            return False
        if self.host_dialog is not None:
            dialog = self.host_dialog
            self.host_dialog = None
            self._stop_server()
            dialog.finish()
        self._close_relay()
        self._stop_join_bridge()
        end = session["end"]
        if end == LEFT:
            netplay_dialogs.alert(
                self.win, self.t, self.t("netplay.left.heading"),
                self.t("netplay.left.body", name=session["peer"] or "?"),
            )
            return True
        if end == FAILED:
            if session.get("internet"):
                body = self.t("netplay.failed.body.internet")
            else:
                body = self.t("netplay.failed.body", port=netplay.NETPLAY_PORT, check_port=netplay.CHECK_PORT)
            netplay_dialogs.alert(self.win, self.t, self.t("netplay.failed.heading"), body)
            return True
        result = result or {}
        if result.get("crashed"):
            # RetroArch died with nobody asking: the other side only sees a
            # disconnect, and this side used to see nothing (issue 1343).
            logger.warning("netplay: the game crashed during the session")
            # The log panel is the desktop window's: behind Big Picture it
            # would open where nobody can see it, so no button there.
            show_log = self._open_log if self._big_picture_shell() is None else None
            netplay_dialogs.alert(
                self.win, self.t, self.t("netplay.crashed.heading"),
                self.t("netplay.crashed.body.signal", signal=self._signal_name(result["crash_signal"])),
                show_log=show_log,
            )
            return True
        return False

    def _open_log(self):
        self.win.set_log_panel_visible(True)

    @staticmethod
    def _signal_name(number):
        """``SIGSEGV`` for 11; the number itself when no signal has it."""
        try:
            return signal.Signals(number).name
        except ValueError:
            return str(number)
