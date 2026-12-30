"""The running game: launching it, relaunching it, and noticing when it is
over.

Everything about a game between the click and the exit toast. It was several
responsibilities' worth of methods on `OpenEmuxWindow` -- launch, the relaunch
dance, the input hot-apply and the runtime poll -- held together by state
nothing else in the window touched (issue #237). The game itself plays in
RetroArch's own window, with the controls RetroArch draws (issue #469).

The relaunch is the reason they belong together: applying a remap to a running
game (issue #129) means snapshotting to a scratch slot, waiting for the file
to land, relaunching with the regenerated override and loading the snapshot
back -- four steps across three timers, each of which has to know what the
others are doing.
"""

import logging
import os
import threading
from pathlib import Path

from openemux.core import (
    core_options,
    dreamcast_vmu,
    retroachievements,
    save_history,
    save_states,
    starting_points,
    video_mode,
)
from openemux.core.extra_cores import is_extra_core
from openemux.core.game_metadata import default_name
from openemux.core.play_history import format_play_time
from openemux.core.retroarch_log import (
    ARCADE_MISMATCH,
    ARCADE_MISSING,
    ARCADE_NOT_WORKING,
    ARCADE_UNKNOWN,
)
from openemux.core.systems import (
    get_opt_in_core_candidates,
    get_system_display_name,
    opt_in_core_name,
)

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib

logger = logging.getLogger(__name__)

#: What the toast says for each way FinalBurn Neo can refuse a set (issue 1142).
_ARCADE_PROBLEM_KEYS = {
    ARCADE_UNKNOWN: "toast.arcade_set.unknown",
    ARCADE_MISSING: "toast.arcade_set.missing",
    ARCADE_MISMATCH: "toast.arcade_set.mismatch",
    ARCADE_NOT_WORKING: "toast.arcade_set.not_working",
}

#: Relaunch polls for the old process to exit rather than blocking the main
#: loop on wait(). The budget has to outlast the stop escalation it is
#: waiting on -- QUIT, then SIGTERM, then SIGKILL, two seconds apart -- or a
#: RetroArch that ignores QUIT is declared un-relaunchable while it is still
#: being killed. 200 ms x 40 gives it 8 s, comfortably past the ~6 s walk
#: (issues #129, #267).
RELAUNCH_POLL_INTERVAL_MS = 200
RELAUNCH_MAX_POLLS = 40
#: The same for a game that saves its automatic state on exit (issue 1530),
#: whose QUIT is given ``AUTO_SAVE_QUIT_GRACE_SECONDS``: 200 ms x 110 is 22 s,
#: past its 19 s walk.
AUTO_SAVE_RELAUNCH_MAX_POLLS = 110

#: Applying a remap to a running game waits for the scratch save state to hit
#: the disk before relaunching (issue #129). 200 ms x 25 gives a slow core
#: ~5 s to write it; a core without save-state support never does, and the
#: timeout is what keeps that from becoming a relaunch that loses the game.
SNAPSHOT_POLL_INTERVAL_MS = 200
SNAPSHOT_MAX_POLLS = 25

#: How long after a relaunch the scratch state is loaded back, mirroring
#: launch_at_state's boot allowance; the scratch file is deleted a few
#: seconds after that, once RetroArch can no longer need it.
RESUME_LOAD_DELAY_S = 4
RESUME_DISCARD_DELAY_S = 10

#: How long a launch into a save state waits for RetroArch's verdict on it
#: before falling back to a LOAD_STATE command: ``--entryslot`` loads the
#: state before the first frame, but a RetroArch older than 1.10 ignores the
#: flag and never says anything (issue 1215).
STATE_LOAD_DELAY_S = 4

#: A starting point's verdict is looked for once a second, this many times:
#: a game that boots slowly still gets its "couldn't be loaded" toast.
ENTRY_CHECK_INTERVAL_S = 1
ENTRY_CHECK_MAX = 15


def _vmu_cards(config):
    """The Dreamcast card store, or ``None`` (a stand-in config in tests),
    the same guard as :meth:`RuntimeManager._vmu_cards`."""
    cards = getattr(config, "vmu_cards", None)
    return cards if isinstance(cards, dreamcast_vmu.VmuCardStore) else None


def _run_in_worker(target):
    """Run ``target`` on a daemon thread; the one seam the tests replace."""
    threading.Thread(target=target, name="openemux-launch", daemon=True).start()


class GameSession:
    """Owns the running game.

    Holds the window for the things a session has to reach -- the runtime
    manager, toasts, the play history -- and owns the one piece of state that
    is nobody else's: whether a relaunch is walking the stop/start dance right
    now.
    """

    def __init__(self, window):
        self.win = window
        #: True while a relaunch is walking the stop/start dance, so the
        #: runtime poll does not announce the game as finished mid-relaunch.
        self._relaunch_in_flight = False
        #: The result of the game a relaunch stopped, when the poll saw it
        #: end first; and the seconds played before the session's relaunches,
        #: added when the game really ends (issue 1463), with when they began.
        self._relaunch_ended = None
        self._carried_seconds = 0.0
        self._carried_since = None
        #: The ROM whose launch is on the worker right now, or None (issue
        #: 904); the banner task that says "Starting…" and then "Playing";
        #: and whether Stop was pressed before the process was even up.
        self._launching = None
        self._launch_task = None
        self._stop_requested = False
        #: Set by Stop while a core is still downloading for the launch.
        self._cancel_event = None
        #: Whether the running game is one side of a netplay session: its
        #: save history copy says so (issue 1168).
        self._session_netplay = False
        #: Set while the after-session copy is being taken on its worker: a
        #: restore then would be copied as the session's save (issue 1168).
        self._copying_after = False
        #: ``--play`` (issue 1164): the app quits when this game ends, so the
        #: Steam shortcut that started it sees the game end.
        self._quit_when_over = False
        #: The running starting point's session (issue 1215): its save
        #: sandbox and the entry file staged for it, or None.
        self._starting_point = None
        #: ``(process, VideoModeWatcher)`` for the running game's log: its
        #: fullscreen toggles relaunch a game with graphics settings (issue
        #: 1530). While a relaunch it asked for is on its way, it goes on
        #: reading (a second toggle changes the mode the game comes back in)
        #: but asks nothing more.
        self._video_watch = None
        self._video_restart_pending = False

    # ----- `openemux --play` ------------------------------------------------
    def play_and_quit(self, path):
        """Start the library game at ``path``, and quit the app when it ends.

        The launch a click makes -- core, input, shader, resume, BIOS check,
        play history, achievements -- with the library window kept out of
        sight. It shows only when there is something to say: the file is not
        in the library, a BIOS is missing, the launch failed. Then the app
        stays open, and quitting is the user's call.
        """
        entries = self.win.playlist_manager.entries_for_paths([str(path)])
        if not entries:
            logger.info("--play: not in the library: %s", path)
            self._show_library()
            self.win._toast(self.win.t("play.not_in_library", name=Path(path).name), timeout=8)
            return False
        rom = entries[0]
        # A game that ended since the last poll is reported first: with the
        # flag set, its end would quit the app (issue 1463).
        self._settle_ended_game()
        self._quit_when_over = True
        self.win.config_manager.flush()
        missing = self.win.missing_bios_for_console(rom["console"])
        if missing:
            self._show_library()
            self._ask_about_bios(rom, missing, True)
            return True
        self._start(rom, {"resume": True, "check_bios": True}, on_failed=self._play_failed)
        return True

    def _show_library(self):
        """The window ``--play`` kept hidden, now that it has something to say."""
        self._quit_when_over = False
        self.win.present()

    def _play_failed(self, message):
        """A ``--play`` launch that did not start: Stop quits, an error is shown.

        No message is Stop, unless the launch asked the user something (a
        core downloaded only on purpose): that question already showed the
        library, and the app stays open for the answer.
        """
        if message is None:
            if self._quit_when_over:
                self.win.get_application().quit()
            return
        self._show_library()
        self._toast_now(message, 8)

    # ----- launching ------------------------------------------------------
    def _error_text(self, message):
        """What core said, in the user's language.

        ``RuntimeManager`` has no locale and no business having one, so a
        failure it can name returns a translation key ("a game is already
        running") rather than an English sentence (issue #232). ``tr`` falls
        back to its argument for anything it does not know, so the launcher's
        free-text failures -- a core that will not start, a path that is not
        there -- still pass through untouched, and so does text this class
        already translated itself.
        """
        return self.win.t(message)

    def launch(self, rom, resume=True, check_bios=True):
        """Start ``rom``; ``resume=False`` is "Start fresh" (issue 910).

        With "Resume where I left off" on, a launch picks up the automatic
        state RetroArch saved on the last exit; "Start fresh" skips it once.
        ``check_bios=False`` is "Launch anyway" from the BIOS dialog.

        The launch itself runs on a worker (issue 904): the card shows
        "Starting…" in the same frame as the click, and the cfg parsing,
        the globs and the process start never block the window.
        """
        if self._launching is not None:
            logger.info("launch ignored while another starts: rom=%s", rom.get("name"))
            return
        # Whatever the user just changed reaches the disk before the game
        # does: a session that ends with the app is the one that would lose
        # the last half second of settings (issue 905).
        self.win.config_manager.flush()
        if check_bios:
            missing = self.win.missing_bios_for_console(rom["console"])
            if missing:
                self._ask_about_bios(rom, missing, resume)
                return
        self._start(rom, {"resume": resume, "check_bios": check_bios})

    def _ask_about_bios(self, rom, missing, resume):
        """Name the system files the core lacks, and offer the BIOS page (issue 904).

        A 5-second toast with an absolute path used to be all the user got.
        "Launch anyway" lets RetroArch try without them, which some cores
        survive.
        """
        t = self.win.t
        dialog = Adw.AlertDialog(
            heading=t("bios.dialog.heading", console=get_system_display_name(rom["console"])),
            body=t("bios.dialog.body", names=", ".join(missing)),
        )
        dialog.add_response("cancel", t("bios.dialog.cancel"))
        dialog.add_response("launch", t("bios.dialog.launch"))
        dialog.add_response("open", t("bios.dialog.open"))
        dialog.set_response_appearance("open", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("open")
        dialog.set_close_response("cancel")

        def _on_response(_dialog, response):
            if response == "open":
                self.win.open_bios_settings(rom["console"])
            elif response == "launch":
                self._start(rom, {"resume": resume, "check_bios": False})

        dialog.connect("response", _on_response)
        dialog.present(self.win)

    def _ask_for_opt_in_core(self, rom):
        """The console's core is one the user downloads on purpose (issue 1142).

        Arcade plays on FinalBurn Neo, whose license is non-commercial:
        OpenEmux never fetches it by itself, so a launch without it points at
        "Cores per Console", where choosing it downloads it.
        """
        if self._quit_when_over:
            # `--play` kept the window hidden: the question needs it.
            self._show_library()
        t = self.win.t
        cores = get_opt_in_core_candidates(rom["console"])
        dialog = Adw.AlertDialog(
            heading=t("opt_in_core.dialog.heading", core=opt_in_core_name(cores[0])),
            body=t(
                "opt_in_core.dialog.body",
                console=get_system_display_name(rom["console"]),
                core=opt_in_core_name(cores[0]),
            ),
        )
        dialog.add_response("cancel", t("opt_in_core.dialog.cancel"))
        dialog.add_response("open", t("opt_in_core.dialog.open"))
        dialog.set_response_appearance("open", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("open")
        dialog.set_close_response("cancel")

        def _on_response(_dialog, response):
            if response == "open":
                self.win.open_cores_settings()

        dialog.connect("response", _on_response)
        dialog.present(self.win)
        return GLib.SOURCE_REMOVE

    def launch_netplay(self, rom, netplay_launch, on_done):
        """Start ``rom`` as one side of a two-player session (issue 1075).

        ``on_done(ok, error)`` runs on the main loop once the process is up
        (``True, None``) or could not start (``False`` and the message, or
        ``None`` when Stop was pressed). The core is the session's, checked
        installed by the coordinator, so nothing is downloaded here; the
        automatic state is never resumed and no BIOS dialog stands between
        the other player and the game.
        """
        if self._launching is not None or self.win.runtime_manager.is_running():
            on_done(False, self.win.t("netplay.error.busy"))
            return
        self.win.config_manager.flush()
        self._start(
            rom,
            {"resume": False, "check_bios": False, "netplay_launch": netplay_launch},
            on_started=lambda: on_done(True, None),
            on_failed=lambda message: on_done(False, message),
            prepare=False,
        )

    def _start(self, rom, kwargs, on_started=None, announce=True, on_failed=None, prepare=True):
        """Run the launch on a worker; ``_finish_start`` picks up on the main loop.

        ``on_failed(message)`` takes over from the toast when the launch does
        not start; ``prepare=False`` skips fetching the console's core.
        """
        if getattr(self.win, "graphics_bench", None) is not None:
            # A graphics test is running its own game (issue 1530). A caller
            # waiting for the answer (Play together) gets it.
            message = self.win.t("graphics.find.wait")
            if on_failed is not None:
                on_failed(message)
            else:
                self.win._toast(message, timeout=4)
            return
        self._settle_ended_game(starting_netplay=bool(kwargs.get("netplay_launch")))
        self._launching = rom
        self._stop_requested = False
        self._session_netplay = bool(kwargs.get("netplay_launch"))
        kwargs = dict(kwargs)
        sandbox = kwargs.pop("sandbox", None)
        splash = self._splash()
        if splash is not None:
            if announce:
                # Big Picture: the game's art until its window takes the
                # screen (issue 957).
                splash.show_starting(rom)
            else:
                # No splash for this launch: a quick death must not be told
                # on the last one's, with that game's art.
                splash.rom = None
        self.win.set_rom_launching(rom, True)
        self._launch_task = self.win.tasks.begin(
            "launch",
            self.win.t("banner.starting", name=rom["name"]),
            on_cancel=self.stop,
            cancel_label=self.win.t("banner.stop"),
        )
        runtime = self.win.runtime_manager
        cancel_event = threading.Event()
        self._cancel_event = cancel_event
        task_id = self._launch_task
        # A ROM patch plays its base ROM (issue 1169), a starting point's
        # session included (issue 1315): added here for every launch path.
        patch = {"patch": rom["patch"]} if rom.get("patch") else {}

        def _progress(evt):
            # "Preparing Super Nintendo… (2/3)": the core coming down for
            # this launch, on the same banner (issue 909).
            GLib.idle_add(
                self.win.tasks.update,
                task_id,
                evt.get("current", 0),
                evt.get("total", 0),
                self.win.t(
                    "banner.preparing", console=get_system_display_name(rom["console"])
                ),
            )

        def _work():
            try:
                state = "ready"
                if prepare:
                    state = self.win.prepare_console_core(
                        rom["console"],
                        on_progress=_progress,
                        cancel_event=cancel_event,
                        rom_path=rom["path"],
                    )
                if state == "cancelled":
                    result = (False, None)
                elif state == "opt_in":
                    # Never fetched unasked (issue 1142): say where to get it.
                    result = (False, None)
                    GLib.idle_add(self._ask_for_opt_in_core, rom)
                elif state == "mismatch":
                    # An optional core that failed its checksum (issue 1025).
                    result = (False, self.win.t("toast.extra_core.mismatch", core=self._core_name(rom)))
                elif state == "failed" and is_extra_core(self.win._chosen_core(rom["console"], rom["path"])):
                    result = (False, self.win.t("toast.extra_core.failed", core=self._core_name(rom)))
                elif state == "failed":
                    result = (
                        False,
                        self.win.t(
                            "toast.core_download_failed",
                            console=get_system_display_name(rom["console"]),
                        ),
                    )
                elif sandbox is not None:
                    # A starting point (issue 1215): the real saves are only
                    # read, copied into the session's sandbox, so there is
                    # nothing for the history to protect.
                    sandbox.prepare(rom["path"], rom["console"], _vmu_cards(self.win.config_manager))
                    result = runtime.launch(rom["path"], rom["console"], **kwargs, **patch)
                else:
                    # The save as it is before this session: if the session
                    # ruins it, this is the copy to go back to (issue 1168).
                    # Optional: a copy that fails never stops the launch.
                    try:
                        self.copy_saves(rom, save_history.REASON_BEFORE_LAUNCH)
                    except Exception:
                        logger.exception("save history copy before launch failed")
                    result = runtime.launch(rom["path"], rom["console"], **kwargs, **patch)
            except Exception as exc:
                # The worker is where an exception would go to die quietly;
                # it comes back as the message the user sees (issue #226).
                logger.exception("launch failed")
                result = (False, self.win.t("toast.launch_failed", error=str(exc)))
            GLib.idle_add(self._finish_start, rom, result, on_started, announce, on_failed)

        _run_in_worker(_work)

    def _finish_start(self, rom, result, on_started, announce, on_failed=None):
        success, error_msg = result
        self._launching = None
        self.win.set_rom_launching(rom, False)
        if success:
            # Stamped here rather than on exit: a game that fails to close
            # cleanly was still played, and this is the only point that knows
            # which ROM was asked for.
            self.win.play_history.record_launch(rom["path"])
            self.win.tasks.update(
                self._launch_task, label=self.win.t("banner.playing", name=rom["name"])
            )
            if self._stop_requested:
                # Stop was pressed while the process was still coming up.
                self.win.runtime_manager.stop_active()
            splash = self._splash()
            if splash is not None:
                if self._stop_requested:
                    # Stopped before it came up: no window will take over.
                    splash.close()
                else:
                    splash.wait_for_game()
            if announce:
                self._toast_now(
                    self.win.t(
                        "toast.running",
                        name=rom["name"],
                        console=get_system_display_name(rom["console"]),
                    ),
                    3,
                )
                self._announce_launch_notice()
            if on_started is not None:
                on_started()
        else:
            self.win.tasks.finish(self._launch_task)
            self._launch_task = None
            splash = self._splash()
            if on_failed is not None:
                # The caller says it where the user is looking (issue 1075).
                if splash is not None:
                    splash.close()
                if error_msg:
                    logger.error("launch failed: console=%s rom=%s error=%s", rom["console"], rom["name"], error_msg)
                on_failed(self._error_text(error_msg) if error_msg else None)
                return GLib.SOURCE_REMOVE
            if self._stop_requested and not error_msg:
                # Cancelled by the user: nothing to report.
                if splash is not None:
                    splash.close()
                return GLib.SOURCE_REMOVE
            if error_msg:
                # Logged as well as toasted: the toast is gone in five
                # seconds, and a bug report built from the log must show
                # what the user saw. The untranslated message, so the report
                # reads the same whatever language the reporter runs in.
                logger.error(
                    "launch failed: console=%s rom=%s error=%s",
                    rom["console"], rom["name"], error_msg,
                )
                if splash is not None and splash.shown:
                    # Big Picture says it on the splash, not in a toast (issue 957).
                    splash.show_error(self._error_text(error_msg))
                else:
                    self._toast_now(self._error_text(error_msg), 5)
            elif splash is not None:
                splash.close()
        return GLib.SOURCE_REMOVE

    def stop(self):
        """The banner's Stop button: quit the game, or the one about to start.

        While a core is still downloading for the launch, Stop cancels the
        download and the launch with it (issue 909).
        """
        if self._launching is not None:
            self._stop_requested = True
            if self._cancel_event is not None:
                self._cancel_event.set()
            return
        if not self.win.runtime_manager.is_running():
            # It ended by itself and the poll has not said so yet.
            self._settle_ended_game()
            return
        self.win.runtime_manager.stop_active()

    def _announce_launch_notice(self):
        """Say what a launch that *worked* still could not do.

        A console configured with a CRT shader that comes up without one is
        invisible otherwise -- the game runs, nothing is wrong on screen, and
        the only trace used to be an INFO line in a log file (issue #366).
        Queued behind the "Running" toast, which Adwaita handles.
        """
        notice = getattr(self.win.runtime_manager, "launch_notice", None)
        if not notice:
            return
        key, kwargs = notice
        self._toast_now(self.win.t(key, **kwargs), 6)

    def launch_at_state(self, rom, slot, hardcore_off=None):
        """Launch a ROM straight into the state parked on ``slot``.

        ``--entryslot`` makes RetroArch load it before the first frame (issue
        1215). A RetroArch too old to know the flag says nothing about it, and
        then the old way still works: LOAD_STATE once the game had a moment
        to boot, on the slot the launch already selected.

        RetroArch refuses every state in RetroAchievements hardcore, so the
        user is asked first whether to play this once without it, unless
        ``hardcore_off`` says (an agent, which can't answer a dialog). The
        automatic state is loaded by RetroArch's own auto-load, turned on for
        this launch whatever "Resume where I left off" says.
        """
        if self._launching is not None:
            return
        if hardcore_off is not None:
            self._launch_at_state(rom, slot, hardcore_off)
        else:
            self.confirm_hardcore_off(lambda choice: self._launch_at_state(rom, slot, choice))

    def _launch_at_state(self, rom, slot, hardcore_off):
        if self._launching is not None:
            # Another launch started while the hardcore question was open.
            return
        self.win.config_manager.flush()
        entry = starting_points.EntryLaunch(slot=slot, hardcore_off=hardcore_off)
        if slot == save_states.AUTO_SLOT:
            # The automatic state: RetroArch loads it itself, resume on or
            # off; there is no slot to name in a fallback.
            self._start(rom, {"resume": True, "entry": entry})
            return

        def _load_when_up():
            runtime = self.win.runtime_manager
            # RetroArch 1.22 ignores a seeded state_slot, so the fallback
            # names the slot rather than loading "the current" one.
            if runtime.is_running() and runtime.entry_state_result() is None:
                runtime.load_state_slot(slot)
            return False

        def _started():
            self.win._toast(self.win.t("states.toast.launching", name=rom["name"], slot=slot))
            GLib.timeout_add_seconds(STATE_LOAD_DELAY_S, _load_when_up)

        self._start(rom, {"state_slot": slot, "entry": entry}, on_started=_started, announce=False)

    def hardcore_in_effect(self):
        """Will the next launch run in RetroAchievements hardcore?"""
        store = getattr(self.win.config_manager, "achievements", None)
        return retroachievements.hardcore_in_effect(store)

    def confirm_hardcore_off(self, proceed):
        """``proceed(hardcore_off)`` now, or after asking to drop hardcore once.

        Hardcore refuses save states, so a launch into one would silently
        start from the beginning (issue 1215). Returns the dialog, or None
        when nothing needed asking.
        """
        if not self.hardcore_in_effect():
            proceed(False)
            return None
        t = self.win.t
        dialog = Adw.AlertDialog(
            heading=t("starting_points.hardcore.heading"),
            body=t("starting_points.hardcore.body"),
        )
        dialog.add_response("cancel", t("dialog.cancel"))
        dialog.add_response("play", t("starting_points.hardcore.play"))
        dialog.set_response_appearance("play", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("play")
        dialog.set_close_response("cancel")

        def _on_response(_dialog, response):
            if response == "play":
                proceed(True)

        dialog.connect("response", _on_response)
        dialog.present(self.win)
        return dialog

    def launch_starting_point(self, rom, point, core_filename=None, hardcore_off=False):
        """Play ``point``: in its state, with the game's saves in a sandbox (issue 1215).

        The caller has asked what needed asking (a different core, hardcore).
        Nothing of this session reaches the game's real progress: the battery
        save is a copy RetroArch writes to a throwaway folder, the automatic
        state is neither loaded nor saved, and the save history takes no copy.
        """
        if self._launching is not None:
            return False
        self.win.config_manager.flush()
        runtime_dir = Path(self.win.config_manager.get_runtime_dir())
        sandbox = starting_points.SaveSandbox(runtime_dir / "starting-point-saves")
        entry = starting_points.EntryLaunch(
            slot=0,
            state=point.state_path,
            sandbox=sandbox.directory,
            hardcore_off=hardcore_off,
            core_filename=core_filename,
        )
        session = {"rom": dict(rom), "point": point, "sandbox": sandbox, "entry": entry}

        def _started():
            self._starting_point = session
            self.win._toast(self.win.t("starting_points.toast.launching", name=point.name))
            self._watch_entry(session, ENTRY_CHECK_MAX)

        def _failed(message):
            sandbox.discard()
            self._clear_entry_file(session)
            if message:
                self._toast_now(message, 5)

        self._start(
            rom,
            {"resume": False, "entry": entry, "sandbox": sandbox},
            on_started=_started,
            on_failed=_failed,
            announce=False,
        )
        return True

    def _watch_entry(self, session, remaining):
        """Say so when RetroArch could not load the starting point."""

        def _check():
            runtime = self.win.runtime_manager
            if self._starting_point is not session or not runtime.is_running():
                return False
            result = runtime.entry_state_result()
            if result is None:
                left[0] -= 1
                return left[0] > 0
            # Loaded or not, the staged copy has done its job.
            self._clear_entry_file(session)
            if result == starting_points.ENTRY_FAILED:
                self._toast_now(self.win.t("starting_points.toast.load_failed"), 8, show_log=True)
            return False

        left = [remaining]
        GLib.timeout_add_seconds(ENTRY_CHECK_INTERVAL_S, _check)

    def _clear_entry_file(self, session):
        rom = session["rom"]
        entry = session["entry"]
        states_dir = entry.states_dir(self.win.config_manager.get_console_states_dir(rom["console"]))
        path = starting_points.entry_state_path(states_dir, rom["path"], entry.slot)
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("starting point: entry file not removed: %s: %s", path, exc)

    def _end_starting_point(self):
        """The starting point's game is over: drop its sandbox. Returns the session or None."""
        session = self._starting_point
        if session is None:
            return None
        self._starting_point = None
        session["changed"] = session["sandbox"].changed()
        session["sandbox"].discard()
        self._clear_entry_file(session)
        return session

    def relaunch(self, resume_marker=None, fullscreen=None):
        """Stop the running game and start the same ROM again.

        Not the same thing as Restart (#130): only a fresh process re-reads
        the runtime override, so this is the only way an input remap takes
        effect (#129). The wait for the old process is polled rather than
        blocking -- wait() on the main loop would freeze the UI.

        With ``resume_marker`` (a confirmed snapshot from
        ``RuntimeManager.snapshot_active``), the scratch state is loaded back
        once the new process has had time to boot, so the relaunch carries
        the gameplay across instead of starting the game over. A marker from
        ``auto_state_snapshot`` is the automatic state the stop itself saves
        (issue 1530): once the old process is gone and the state is on disk,
        the new one loads it on start; if it never landed, the game starts
        without it and the player is told.

        ``fullscreen`` (``True``/``False``) is the window mode the game comes
        back in, over the app's setting; ``None`` keeps the setting. A
        callable is asked once the old process is gone, for the mode it was
        last in.
        """
        runtime = self.win.runtime_manager
        if getattr(runtime, "active_netplay", None) is not None:
            # A relaunch would come back without the session, alone (issue
            # 1075): the change waits for the next game instead.
            logger.info("relaunch skipped: a session is running")
            return False
        if self._starting_point is not None:
            # A relaunch would come back on the real saves (issue 1215).
            logger.info("relaunch skipped: a starting point is running")
            return False
        # Read before the stop, which may clear the process.
        auto_save = runtime.carries_by_auto_state()
        rom, error_msg = runtime.relaunch_active()
        if rom is None:
            if error_msg:
                self.win._toast(error_msg, timeout=4)
            return False

        # Held across the whole dance: the process is about to exit on
        # purpose, and the runtime poll must not report that as the game
        # finishing.
        self._relaunch_in_flight = True
        self.win._toast(self.win.t("toast.relaunching"))
        remaining = [AUTO_SAVE_RELAUNCH_MAX_POLLS if auto_save else RELAUNCH_MAX_POLLS]
        by_auto_state = bool(resume_marker and resume_marker.get("auto"))

        def _discard_scratch():
            runtime.discard_snapshot(resume_marker)
            return False

        def _resume_when_up():
            if runtime.is_running():
                runtime.load_state_slot(resume_marker["slot"])
                GLib.timeout_add_seconds(RESUME_DISCARD_DELAY_S, _discard_scratch)
            return False

        def _launch_when_free():
            if not self._relaunch_in_flight:
                # The app is closing, or another game took over (issue 1463).
                return False
            if runtime.is_running():
                remaining[0] -= 1
                if remaining[0] > 0:
                    return True
                self._relaunch_in_flight = False
                self.win._toast(self.win.t("toast.relaunch_failed"), timeout=5)
                return False
            # Taken before the launch, which starts the clock again.
            ended = self._take_ended()
            launcher = getattr(runtime, "retroarch_launcher", None)
            carried = by_auto_state and runtime.auto_snapshot_ready(resume_marker)
            if by_auto_state and not carried:
                logger.warning("relaunch: the automatic state was not saved, starting without it")
                self.win._toast(self.win.t("toast.relaunch_state_lost"), timeout=6)
            if launcher is not None:
                launcher.next_fullscreen = fullscreen() if callable(fullscreen) else fullscreen
                # The old launch's hold, which the new one takes over.
                launcher.next_auto_load = (resume_marker.get("info") or True) if carried else False
            try:
                success, launch_error = runtime.relaunch_rom(rom)
            finally:
                if launcher is not None:
                    launcher.next_fullscreen = None
                    launcher.next_auto_load = False
            if not success and launch_error:
                self.win._toast(launch_error, timeout=5)
            if ended is not None:
                if success:
                    seconds = self._seconds_ran(ended)
                    if seconds and not self._carried_seconds:
                        self._carried_since = ended.get("started_at")
                    self._carried_seconds += seconds
                else:
                    # Nothing came back: the game ended when it was stopped.
                    self._game_ended(ended)
            if success and resume_marker is not None and not by_auto_state:
                GLib.timeout_add_seconds(RESUME_LOAD_DELAY_S, _resume_when_up)
            return False

        GLib.timeout_add(RELAUNCH_POLL_INTERVAL_MS, _launch_when_free)
        return True

    def apply_input_changes(self, saving_key="toast.input_apply.saving", fullscreen=None, on_abandoned=None):
        """Make a saved remap reach the running game, keeping its progress.

        The whole of issue #129: the process only reads bindings at spawn and
        the command interface has no config or remap verb, so the change is
        carried across a relaunch -- snapshot to a scratch slot, wait for the
        file to actually land, relaunch with the regenerated override, load
        the snapshot back. If the core cannot save states the timeout fires
        and nothing is relaunched: losing the game to apply a binding is
        worse than the binding waiting for the next launch.

        The pause menu's Graphics restart (issue 1530) is the same relaunch,
        toasted with its own ``saving_key``; so is the one after a fullscreen
        toggle, which comes back in that ``fullscreen`` mode (``relaunch``).
        That one passes ``on_abandoned``: called, instead of the toast about
        changes, when no snapshot can be taken, the snapshot never lands or
        the relaunch is refused -- the player changed nothing, the game just
        goes on as it is.
        """
        def _abandon():
            if on_abandoned is not None:
                on_abandoned()
            else:
                self.win._toast(self.win.t("toast.input_apply.no_state"), timeout=5)

        runtime = self.win.runtime_manager
        if not runtime.is_running() or getattr(runtime, "active_netplay", None) is not None:
            # Applied by a relaunch, which a session cannot survive (issue 1075).
            return False
        if self._starting_point is not None:
            # Nor a starting point's sandbox (issue 1215).
            return False
        if runtime.carries_by_auto_state() and not self.hardcore_in_effect():
            # Saved by the stop itself, on any RetroArch (issue 1530). Not
            # in hardcore, where RetroArch loads no state: the game would
            # come back from its start.
            marker = runtime.auto_state_snapshot()
            if marker is None:
                _abandon()
                return False
            self.win._toast(self.win.t(saving_key))
            if not self.relaunch(resume_marker=marker, fullscreen=fullscreen):
                if on_abandoned is not None:
                    on_abandoned()
                return False
            return True
        marker = runtime.snapshot_active()
        if marker is None:
            _abandon()
            return False
        self.win._toast(self.win.t(saving_key))
        remaining = [SNAPSHOT_MAX_POLLS]

        def _relaunch_when_saved():
            if runtime.snapshot_ready(marker):
                if not self.relaunch(resume_marker=marker, fullscreen=fullscreen) and on_abandoned is not None:
                    on_abandoned()
                return False
            if not runtime.is_running():
                # The game quit on its own mid-apply; the change simply
                # applies to the next launch, nothing to report.
                return False
            remaining[0] -= 1
            if remaining[0] > 0:
                return True
            _abandon()
            return False

        GLib.timeout_add(SNAPSHOT_POLL_INTERVAL_MS, _relaunch_when_saved)
        return True

    # ----- noticing the end -----------------------------------------------
    def poll(self):
        # Always polled, even mid-relaunch: this is what closes the log
        # handle and clears the finished process. Only the announcement is
        # held back, because a relaunch stops the game on purpose and
        # "Game finished" would be a lie (issue #267).
        netplay = getattr(self.win, "_netplay_coordinator", None)
        if netplay is not None:
            # The other player joining or leaving is only in RetroArch's log,
            # read before the exit so its last lines count (issue 1075).
            netplay.poll_session()
        self._watch_video_mode()
        result = self.win.runtime_manager.poll_active()
        if result is not None and self._relaunch_in_flight:
            self._relaunch_ended = result
            return True
        if result is not None:
            self._game_ended(result, netplay)
        return True

    def _watch_video_mode(self):
        """Relaunch the game in the new mode when RetroArch toggled fullscreen.

        The toggle rebuilds a hardware-rendered core's graphics context, and
        some cores (Dolphin) come back from that on their default resolution
        and filters (issue 1530). Only a game that has Graphics settings of its
        own or its console's is relaunched -- on the core's defaults there is
        nothing to lose -- and never where the relaunch cannot carry the game
        across: a session, a starting point, hardcore (no state loading).
        """
        runtime = self.win.runtime_manager
        proc = getattr(runtime, "active_process", None)
        if proc is None or self._relaunch_in_flight:
            if proc is None:
                self._video_watch = None
            return
        if self._video_watch is None or self._video_watch[0] is not proc:
            log_path = getattr(proc, "_openemux_log_path", None)
            self._video_watch = (proc, video_mode.VideoModeWatcher(log_path))
            self._video_restart_pending = False
        watcher = self._video_watch[1]
        fullscreen = watcher.poll()
        if fullscreen is None or not watcher.hw_render or self._video_restart_pending:
            return
        if not self._graphics_in_effect(runtime, proc):
            return
        if getattr(runtime, "active_netplay", None) is not None or self._starting_point is not None:
            return
        if self.hardcore_in_effect():
            logger.info("fullscreen toggle: hardcore cannot load the state back, not relaunched")
            return
        logger.info("fullscreen toggle: relaunching to keep the graphics settings (fullscreen=%s)", fullscreen)

        def _last_mode():
            # The old process's last lines, read once it is gone.
            watcher.poll()
            return watcher.fullscreen

        def _abandoned():
            # The game goes on in this process; the next toggle tries again.
            logger.info("fullscreen toggle: no state to carry the game across, not relaunched")
            self._video_restart_pending = False

        self._video_restart_pending = True
        self.apply_input_changes(
            saving_key="graphics.fullscreen_restart", fullscreen=_last_mode, on_abandoned=_abandoned
        )

    def _graphics_in_effect(self, runtime, proc):
        """Whether the running game has a Graphics setting off its core's default."""
        store = getattr(self.win.config_manager, "core_options", None)
        rom = getattr(runtime, "active_rom", None) or {}
        core_path = getattr(proc, "_openemux_core_path", None)
        if store is None or not core_path or not rom.get("console"):
            return False
        core_filename = os.path.basename(core_path)
        chosen = store.effective(rom.get("path"), rom["console"], core_filename)
        return core_options.changes_graphics(core_filename, chosen, rom["console"])

    def _take_ended(self):
        """The result of a game that is over and not reported yet, or None.

        Taking it also ends a relaunch still waiting to start the game again.
        """
        self._relaunch_in_flight = False
        ended, self._relaunch_ended = self._relaunch_ended, None
        return ended or self.win.runtime_manager.poll_active(retry=False)

    def _settle_ended_game(self, starting_netplay=False):
        """Report a game that ended since the last poll, before what comes next.

        A launch replaces the finished process, and with it the only record
        of how long it ran (issue 1463). ``starting_netplay``: the coordinator
        already holds the session about to start, which is not the ended game's.
        """
        if self.win.runtime_manager.is_running():
            return
        netplay = None if starting_netplay else getattr(self.win, "_netplay_coordinator", None)
        if netplay is not None:
            netplay.poll_session()
        ended = self._take_ended()
        if ended is not None:
            self._game_ended(ended, netplay)

    @staticmethod
    def _never_ran(result):
        """Whether the launch died, or the core could not run the game."""
        return bool(
            result.get("failure_reason")
            or result.get("failure_key")
            or result.get("arcade_problem") is not None
        )

    def _seconds_ran(self, result):
        """How long the process ran; 0 for a launch that never ran the game."""
        return 0.0 if self._never_ran(result) else float(result.get("ran_for") or 0.0)

    def _end_session(self, result, copy_saves):
        """Put a finished session on record: play time, saves and status.

        The one place that does, for the poll and for the app closing, so no
        way a game can end skips a part (issue 1463). ``copy_saves(rom,
        seconds)`` takes the after-session copy. Returns the whole seconds
        played, with the part before a relaunch.
        """
        rom = result.get("rom") or {}
        # The user's automatic state comes back, before the saves are copied
        # (issue 1530).
        self.win.runtime_manager.release_auto_state(result.get("auto_state"))
        carried, self._carried_seconds = self._carried_seconds, 0.0
        started = self._carried_since if carried else result.get("started_at")
        # Whole seconds, the unit of the session log, so a game's sessions
        # add up to exactly what the total gained (issue 1457).
        seconds = int(carried + self._seconds_ran(result))
        point_session = self._end_starting_point()
        if rom.get("path") and (carried or not self._never_ran(result)):
            # The session's length goes on the game's play time (issue
            # 910); a launch that died never ran, so it adds nothing.
            self.win.play_history.record_play_time(rom["path"], seconds)
            # A relaunch is still one session, from the first launch on.
            self.win.play_sessions.record(rom["path"], rom.get("console"), started or 0, seconds)
            if point_session is None:
                copy_saves(rom, seconds)
            elif point_session["changed"]:
                # Saved in game during a starting point: not kept (issue 1215).
                self._toast_now(self.win.t("starting_points.toast.save_discarded"), 8)
            # The first real session makes a game with no status Playing (issue 1171).
            self.win.metadata.suggest_playing(rom, seconds)
        return seconds

    def _game_ended(self, result, netplay=None):
        """The game is over: record the session and tell the player."""
        rom = result.get("rom") or {}
        name = self._game_name(rom)
        reason = result.get("failure_reason")
        if result.get("failure_key"):
            # A failure the log names, in the user's words (issue 1304).
            reason = self.win.t(result["failure_key"])
        arcade_problem = result.get("arcade_problem")
        if self._launch_task is not None:
            self.win.tasks.finish(self._launch_task)
            self._launch_task = None
        seconds = self._end_session(result, self._copy_saves_after)
        if netplay is not None and netplay.on_game_ended(result):
            # A session that ended on the other side: its own message,
            # over the library, instead of "played for" (issue 1075).
            pass
        elif reason or arcade_problem is not None:
            # It never started. Say so, and say what the log said -- the
            # exit code alone reads exactly like a clean quit (#226).
            if reason:
                title = self.win.t("toast.launch_died", name=name, reason=reason)
            else:
                title = self._arcade_problem_text(name, arcade_problem)
            splash = self._splash()
            if splash is not None and splash.rom is not None:
                # Big Picture: on the splash, with the log a button away (issue 957).
                splash.show_error(title)
            else:
                self._toast_now(title, 10, show_log=True)
        else:
            splash = self._splash()
            if splash is not None and splash.shown:
                # Over before its window ever took the screen: the splash
                # must not wait out its ceiling over the library (issue 957).
                splash.close()
            # What the player did, in their words (issue 904): the game's
            # title and the time; the exit code only when it is not zero,
            # with the log one click away.
            played = self._duration_text(seconds)
            code = result.get("exit_code") or 0
            if code:
                title = self.win.t("toast.played.code", name=name, time=played, code=code)
                self._toast_now(title, 8, show_log=True)
            else:
                self._toast_now(self.win.t("toast.played", name=name, time=played), 4)
        if rom.get("path"):
            self.win.on_game_ended(rom)
        if self._quit_when_over:
            self._quit_when_over = False
            if reason:
                # It never ran: the user is told on the library instead.
                self.win.present()
            else:
                self.win.get_application().quit()

    # ----- save history (issue 1168) ------------------------------------------
    def copy_saves(self, rom, reason, session_seconds=None):
        """Copy the game's saves into its history now, if history is on.

        On the calling thread: the launch worker, the after-session worker,
        or the app's own exit, where no worker would survive. The copies
        taken, possibly none (nothing changed, or no save yet).
        """
        if not rom.get("path") or not rom.get("console"):
            return []
        if not self.win.config_manager.get_save_history_enabled():
            return []
        return self.win.save_history.snapshot_rom(
            rom["path"], rom["console"], reason, session_seconds=session_seconds
        )

    def _copy_saves_after(self, rom, ran_for):
        """The copy after a session, on a worker; Game details follows it."""
        reason = (
            save_history.REASON_AFTER_NETPLAY if self._session_netplay
            else save_history.REASON_AFTER_SESSION
        )
        self._session_netplay = False
        self._copying_after = True

        def _work():
            try:
                self.copy_saves(rom, reason, session_seconds=ran_for)
            finally:
                self._copying_after = False
                # Restore is offered again, with the copy just taken listed.
                GLib.idle_add(self.win.on_save_history_changed, rom)

        _run_in_worker(_work)

    def saves_busy(self):
        """Whether a launch or the after-session copy is reading the saves now."""
        return self._launching is not None or self._copying_after

    def stop_for_exit(self):
        """The app is closing: stop the game and put its session on record.

        No poll follows the app's own blocking stop, so what the poll would
        have recorded is recorded here, on this thread, before the process
        goes. It runs twice, for the window and then for the app: the first
        call takes the ended game, so the second finds nothing. Returns
        whether there was a game to end.
        """
        runtime = self.win.runtime_manager
        running = runtime.is_running()
        if running:
            runtime.stop_active(block=True)
        ended = self._take_ended()
        if ended is not None:
            self._end_session(ended, self._copy_saves_now)
        elif running:
            # It would not stop: nothing is over, but its sandbox goes.
            self._end_starting_point()
        return running or ended is not None

    def _copy_saves_now(self, rom, seconds):
        """The copy after a session, on this thread: no worker outlives the app."""
        reason = (
            save_history.REASON_AFTER_NETPLAY if self._session_netplay
            else save_history.REASON_AFTER_SESSION
        )
        self.copy_saves(rom, reason, session_seconds=seconds)

    def _core_name(self, rom):
        """The name of the core the user chose for ``rom``, for a message."""
        return self.win.core_catalog.display_name_for(
            self.win._chosen_core(rom["console"], rom["path"])
        )

    def _splash(self):
        """Big Picture's launch splash, while the mode is on; else None."""
        win = self.win
        if getattr(win, "_big_picture", False) and getattr(win, "big_picture_shell", None) is not None:
            return win.big_picture_shell.splash
        return None

    def _arcade_problem_text(self, name, problem):
        """Why FinalBurn Neo could not run an arcade set, in words (issue 1142).

        It names the set files it found nowhere -- the set, its parent or its
        BIOS -- and never where to get them.
        """
        key = _ARCADE_PROBLEM_KEYS[problem.kind]
        return self.win.t(key, name=name, sets=", ".join(problem.sets))

    def _game_name(self, rom):
        """The game's title for a message: the index's name, else the file's stem."""
        path = rom.get("path")
        if not path:
            return "Game"
        name = None
        if rom.get("console"):
            name = self.win.playlist_manager.name_for_path(rom["console"], path)
        # An arcade set's title, not "mslug" (issue 1142); a console game's
        # name as before.
        return default_name({"name": name or Path(path).stem, "path": path, "console": rom.get("console")})

    def _duration_text(self, seconds):
        hours, minutes = format_play_time(seconds)
        if hours:
            return self.win.t("duration.hours", hours=hours, minutes=minutes)
        if minutes:
            return self.win.t("duration.minutes", minutes=minutes)
        return self.win.t("duration.under_minute")

    def _toast_now(self, title, timeout, show_log=False):
        toast = Adw.Toast(title=title)
        toast.set_timeout(timeout)
        if show_log:
            # The log panel holds what RetroArch said (issue 904).
            toast.set_button_label(self.win.t("toast.show_log"))
            toast.connect("button-clicked", lambda _toast: self.win.set_log_panel_visible(True))
        self.win.toast_overlay.add_toast(toast)
