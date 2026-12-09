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

The network and the hashing run on worker threads; everything that touches
a widget comes back through ``GLib.idle_add``.
"""

import logging
import os
import threading
from pathlib import Path

from openemux.core import netplay, netplay_check
from openemux.core.systems import get_system_display_name, resolve_system_id
from openemux.ui import netplay_dialogs

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib

logger = logging.getLogger(__name__)

#: How long the host's check thread waits for its own game to come up: a
#: first launch can include the shader cache and an unpacked AppImage.
HOST_START_TIMEOUT = 120.0

#: How a session ended on the other side, for the message.
LEFT = "left"
FAILED = "failed"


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
        self.host_dialog = self._host_view(
            self.t, title, get_system_display_name(console), self._addresses(), code,
            on_cancel=self._host_closed,
        )
        self.host_dialog.present(self.win)
        logger.info("netplay: hosting %s on %s", title, filename)
        return GLib.SOURCE_REMOVE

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
            logger.warning("netplay: the host's game never listened on %s", netplay.NETPLAY_PORT)
            self._idle(self._fail_session)
            return None
        return netplay.NETPLAY_PORT

    def _launch_host(self, nick, finished):
        hosting = self.hosting
        if hosting is None:
            # Cancelled between the check and here.
            finished(False)
            return GLib.SOURCE_REMOVE
        if self.host_dialog is not None:
            self.host_dialog.show_starting(nick or "?")
        self.session = {"role": netplay.HOST, "peer": nick, "joined": False, "end": None}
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
        return self.t("netplay.error.protocol_error")

    def _join_failed(self, attempt, code, address):
        if attempt is self._attempt and self.join_dialog is not None:
            logger.info("netplay: the check failed: %s", code)
            self.join_dialog.show_error(self.error_text(code, address))
        return GLib.SOURCE_REMOVE

    def _launch_client(self, attempt, address, code, offer, port):
        if attempt is not self._attempt or self.join_dialog is None:
            # The dialog was closed during the check: the host's game is up
            # and waits, so its own dialog's Cancel ends it there.
            return GLib.SOURCE_REMOVE
        rom = self._judged.get("rom")
        self.join_dialog.show_checking(self.t("netplay.join.starting"))
        peer = netplay.clean_nick(offer.get("nick")) or address
        self.session = {"role": netplay.CLIENT, "peer": peer, "joined": False, "end": None}
        launch = netplay.NetplayLaunch(
            role=netplay.CLIENT, code=code, nick=self._nick(),
            core_filename=netplay.local_core_filename(offer["core"]["filename"]), address=address, port=port,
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
        end = session["end"]
        if end == LEFT:
            netplay_dialogs.alert(
                self.win, self.t, self.t("netplay.left.heading"),
                self.t("netplay.left.body", name=session["peer"] or "?"),
            )
            return True
        if end == FAILED:
            netplay_dialogs.alert(
                self.win, self.t, self.t("netplay.failed.heading"),
                self.t("netplay.failed.body", port=netplay.NETPLAY_PORT, check_port=netplay.CHECK_PORT),
            )
            return True
        return False
