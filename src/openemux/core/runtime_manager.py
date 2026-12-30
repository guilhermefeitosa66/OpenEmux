import logging
import threading
import time

from openemux.core import dreamcast_vmu, hw_driver, netplay, retroarch_log, rom_patches, save_states, starting_points, window_title
from openemux.core.arcade import is_arcade
from openemux.core.retroarch_command import (
    RetroArchCommandClient,
    StdinCommandClient,
    pick_free_udp_port,
    uses_stdin_channel,
)
from openemux.core.retroarch_launcher import RetroArchLauncher
from openemux.core.systems import resolve_system_id

#: The scratch slot that carries gameplay across an input-change relaunch
#: (issue #129). Far outside the 0-9 range the states UI manages, so the
#: snapshot never clobbers a state the user saved on purpose.
HOT_APPLY_STATE_SLOT = 100

#: The escalation a stop walks, and how long each step gets before the next
#: one. QUIT is the clean shutdown -- RetroArch flushes battery saves and
#: exits on its own -- so it is worth waiting for; SIGTERM is the polite
#: signal; SIGKILL is what a hung emulator gets. A game must never survive
#: the window that launched it, whichever step it takes.
QUIT_GRACE_SECONDS = 2.0
TERM_GRACE_SECONDS = 2.0
#: QUIT's grace for a game that saves its automatic state on exit (issue
#: 1530): RetroArch writes it before it goes, and a 3D console's is large --
#: a Wii state is some 240 MB -- so the signals must not cut it short.
#: RetroArch leaves as soon as it is written; this is only the ceiling.
AUTO_SAVE_QUIT_GRACE_SECONDS = 15.0
STOP_POLL_INTERVAL = 0.05

#: Under this many seconds, a nonzero exit is a launch that never got off the
#: ground rather than a game the user quit (issue #226).
STARTUP_FAILURE_SECONDS = 3.0
# A shell reports a child killed by signal N as 128 + N.
SHELL_SIGNAL_BASE = 128

logger = logging.getLogger(__name__)


class RuntimeManager:
    """
    Runtime strategy entrypoint.
    - retroarch_wrapper: launches RetroArch with libretro core + ROM.
    - integrated_core: reserved for future embedded core runtime.
    """

    def __init__(
        self, project_root, config_manager, sleep=time.sleep, clock=time.monotonic,
        core_catalog=None, shader_catalog=None, wall_clock=time.time,
    ):
        self.config_manager = config_manager
        # Injectable so the stop escalation is assertable without real time.
        self._sleep = sleep
        self._clock = clock
        self._wall_clock = wall_clock
        # When the running game started, so a poll can tell "the user quit"
        # from "it never came up" (issue #226).
        self._launched_at = None
        # The same moment as a date, for the log of sessions (issue 1457).
        # Never used for a length: the user can change this clock.
        self._started_at = None
        self.retroarch_launcher = RetroArchLauncher(
            project_root, config_manager, core_catalog=core_catalog, shader_catalog=shader_catalog
        )
        self.active_process = None
        self.active_rom = None
        # Something the last successful launch has to tell the user -- today
        # only "this console's shader has no preset your video driver can
        # load" (issue #366). A (key, kwargs) pair for tr(), or None.
        self.launch_notice = None
        self._command_client_cache = None
        # The port this launch's channel runs on, on Windows -- elsewhere the
        # channel is the game's stdin and there is no port (None). Resolved at
        # launch so the config's "0" (pick a free one) and the override
        # RetroArch reads can never disagree.
        self._network_cmd_port = None
        # The last launch as it would have to be repeated, and whether the
        # unpacked retry has already been spent on it (issue #248). It holds
        # launch()'s arguments exactly as given, not normalized: "console"
        # may be an alias ("SNES", not "SFC"), so resolve it before comparing.
        self._launch_request = None
        self._launch_auto_load = False
        self._fuse_retry_done = False
        #: The running game's side of a two-player session, and what reads
        #: its log for the other player joining and leaving (issue 1075).
        self.active_netplay = None
        self._netplay_watcher = None
        #: How the running game was started in a save state, or None: a
        #: starting point's session keeps its saves in a sandbox (issue 1215).
        self.active_entry = None
        #: A Dreamcast game's memory card as the launch found it, settled
        #: when the game ends (issue 1213).
        self._vmu_session = None

    def launch(
        self, rom_path, console, state_slot=None, force_extract=False, resume=True,
        check_bios=True, netplay_launch=None, patch=None, entry=None,
    ):
        """Start a game. ``force_extract`` is the FUSE retry, not a user option.

        ``patch`` is a ROM patch's ``rom["patch"]`` (issue 1169).

        Runs on whatever thread calls it and touches no GTK: the window's
        session calls it from a worker, so the click handler returns at once
        (issue 904).

        See :meth:`_retry_unpacked`: when the AppImage runtime cannot mount
        itself the same launch is repeated unpacked, and that repeat comes
        back through here (issue #248).
        """
        # Every argument exactly as given, taken before any other local
        # exists: the retry replays this whole, so an argument added to the
        # signature later cannot be left out of it the way ``resume`` once
        # was ("Start fresh" came back resumed, issue 1316).
        request = {name: value for name, value in locals().items() if name != "self"}
        system_id = resolve_system_id(console)
        if self.is_running():
            # A translation key, not a sentence. Core has no locale and no
            # business having one; the UI runs whatever comes back through
            # tr(), which is the identity for anything that is not a key --
            # so the launcher's own free-text failures still pass through
            # unchanged (issue #232).
            return False, "toast.launch.already_running"
        # A game that ended without the one-second poll noticing yet -- a
        # relaunch waits only for the process to go -- still has a log the
        # next launch should learn from (issue 939).
        self._remember_finished(self.active_process)

        mode = self.config_manager.get_runtime_mode_for_console(system_id)

        if mode == "retroarch_wrapper":
            # A port only where the channel is UDP; a stdin launch has none.
            port = None if uses_stdin_channel() else self._resolve_network_cmd_port()
            # Only a session passes ``netplay``, so an ordinary launch calls
            # the launcher exactly as before (issue 1075).
            session = {"netplay": netplay_launch} if netplay_launch is not None else {}
            if entry is not None:
                # Only a launch into a save state passes it (issue 1215).
                session["entry"] = entry
            vmu_session = self._prepare_vmu(rom_path, system_id)
            if patch is not None:
                session["patch"] = patch
            proc, error_msg = self.retroarch_launcher.launch_process(
                rom_path, system_id, state_slot=state_slot, network_cmd_port=port,
                force_extract=force_extract, resume=resume,
                check_bios=check_bios, **session,
            )
            if not proc:
                if vmu_session is not None:
                    self._vmu_cards().abandon(vmu_session)
                if not getattr(self.retroarch_launcher, "next_auto_load", False):
                    # Set aside for a game that never started (issue 1530).
                    # A relaunch's is put back when its session ends.
                    self.release_auto_state(getattr(self.retroarch_launcher, "last_auto_state", None))
                return False, error_msg
            self._vmu_session = vmu_session
            # A launch that started but has something to say. Not an error --
            # the game is up -- so it cannot travel in the error slot; the UI
            # reads it after a successful launch (issue #366).
            self.launch_notice = getattr(
                self.retroarch_launcher, "last_shader_notice", None
            )
            self.active_process = proc
            self.active_rom = {"path": rom_path, "console": system_id}
            if patch is not None:
                self.active_rom["patch"] = patch
            # RetroArch's own window is what the user sees: name the game in
            # its title instead of the core's version hash (issue #469).
            window_title.start(
                proc, rom_path, getattr(self.retroarch_launcher, "last_core_path", None)
            )
            # What a retry has to repeat, and whether one is still owed. A
            # fresh launch re-arms it; the retry itself does not, so a game
            # that cannot start gets exactly one second attempt.
            self._launch_request = request
            # A relaunch's carried state, which the retry must load too (issue 1530).
            self._launch_auto_load = getattr(self.retroarch_launcher, "next_auto_load", False)
            self._fuse_retry_done = force_extract
            self._launched_at = self._clock()
            self._started_at = self._wall_clock()
            self._network_cmd_port = port
            self.active_netplay = netplay_launch
            self.active_entry = entry
            self._netplay_watcher = (
                netplay.NetplayLogWatcher(
                    getattr(proc, "_openemux_log_path", None), netplay_launch.role, netplay_launch.peer_nick
                )
                if netplay_launch is not None
                else None
            )
            return True, None

        if mode == "integrated_core":
            return False, (
                "Integrated core runtime is not implemented yet. "
                "Use runtime.mode=retroarch_wrapper in config.yaml."
            )

        return False, f"Unsupported runtime mode: {mode}"

    def is_running(self):
        """Is a game up right now?

        The attribute is read **once**. It used to be read twice, and the
        gamepad reader thread calls this several times a second while the main
        thread's one-second poll clears it at game exit: a clear landing
        between the two reads raised ``AttributeError: 'NoneType' object has
        no attribute 'poll'`` on the reader thread, which ended it -- gamepad
        navigation silently stopped working for the rest of the session, every
        time the race hit (issue #223). Same shape in ``poll_active`` and
        ``stop_active`` below, for the same reason.
        """
        proc = self.active_process
        return bool(proc and proc.poll() is None)

    def stop_active(self, block=False):
        """Quit the running game, escalating until the process is really gone.

        Three steps, each given a grace period: the network QUIT (RetroArch
        shuts itself down and flushes battery saves), SIGTERM, then SIGKILL.
        Anything less left games running behind a closed window -- a QUIT that
        RetroArch answers only on the second press, or a SIGTERM that stops at
        a sandbox boundary, is a stop button that does nothing, and the user
        is left hearing a game they cannot see.

        ``block=True`` runs the escalation on the calling thread, which is
        what the app's own shutdown needs: a daemon thread dies with the
        process and would leave the game behind on the way out. Everywhere
        else it walks on its own thread so a closing window is not held up.
        """
        proc = self.active_process
        if not proc:
            return False, "No active game process."

        if proc.poll() is not None:
            # It ended by itself: left for poll_active to report, which is
            # what records its play time; clearing it here lost the session
            # when it ended just as the app closed (issue 1463).
            self._remember_finished(proc)
            return False, "No active game process."

        # Ours, whatever it ends with: the escalation below can leave a
        # SIGTERM or SIGKILL code that must not read as a crash (issue 1343).
        proc._openemux_stop_requested = True
        # Sent from here rather than the worker: it is a single command, and
        # a game that honours it is gone before the first grace period is up.
        self.send_command("QUIT")
        quit_grace = self._quit_grace(proc)
        if block:
            # The app's own shutdown: no poll comes after this one, so the
            # finished game's log is read here or never (issue 939).
            if self._escalate_stop(proc, quit_grace):
                self._remember_finished(proc)
        else:
            threading.Thread(
                target=self._escalate_stop,
                args=(proc, quit_grace),
                name="openemux-stop-game",
                daemon=True,
            ).start()
        return True, None

    @staticmethod
    def _quit_grace(proc):
        """How long QUIT gets before SIGTERM: longer while a state is saved on exit."""
        if getattr(proc, "_openemux_auto_state", None):
            return AUTO_SAVE_QUIT_GRACE_SECONDS
        return QUIT_GRACE_SECONDS

    def _escalate_stop(self, proc, quit_grace=QUIT_GRACE_SECONDS):
        """SIGTERM then SIGKILL, each only if the game is still there."""
        if self._wait_for_exit(proc, quit_grace):
            return True
        logger.info("game ignored QUIT; terminating the process")
        self.retroarch_launcher.terminate_process(proc)
        if self._wait_for_exit(proc, TERM_GRACE_SECONDS):
            return True
        logger.warning("game ignored SIGTERM; killing the process")
        self.retroarch_launcher.kill_process(proc)
        return self._wait_for_exit(proc, TERM_GRACE_SECONDS)

    def _wait_for_exit(self, proc, timeout):
        """Poll until the process is gone or ``timeout`` seconds have passed.

        Polling rather than ``proc.wait()`` so the manager keeps working with
        anything that answers ``poll()``, and so the wait is injectable.
        """
        waited = 0.0
        while waited < timeout:
            if proc.poll() is not None:
                return True
            self._sleep(STOP_POLL_INTERVAL)
            waited += STOP_POLL_INTERVAL
        return proc.poll() is not None

    # -- live control (issue #69) ------------------------------------------
    def _resolve_network_cmd_port(self):
        """The port this launch will use: the pinned one, or a free one.

        RetroArch binds its command socket with the reuse flags set, so a
        standalone RetroArch on the default 55355 binds it too and the kernel
        picks which of the two hears each datagram. A port of our own is the
        only way our commands are guaranteed to reach our own game (#227).
        """
        configured = int(self.config_manager.get_network_cmd_port())
        if configured > 0:
            return configured
        return pick_free_udp_port()

    def _command_client(self):
        """The running game's command client, reused while the game runs.

        The process decides the channel: a game launched with a stdin pipe --
        every launch outside Windows -- is spoken to through that pipe, and
        only one without falls back to a UDP port. A cached client for some
        other game's pipe, or another port, is replaced.
        """
        client = self._command_client_cache
        stream = getattr(self.active_process, "stdin", None)
        if stream is not None:
            if client is not None and getattr(client, "stream", None) is stream:
                return client
            replacement = StdinCommandClient(stream)
        else:
            port = self._network_cmd_port
            if port is None:
                port = self._resolve_network_cmd_port()
            if client is not None and getattr(client, "port", None) == port:
                return client
            replacement = RetroArchCommandClient(port)
        if client is not None:
            client.close()
        self._command_client_cache = replacement
        return replacement

    def send_command(self, command):
        """One command to the running game; False when none runs."""
        if not self.is_running():
            return False
        return self._command_client().send(command)

    # -- live input apply (issue #129) -------------------------------------
    # The command interface has no config-write or remap-reload verb, so
    # "apply while running" is a relaunch that carries the gameplay across.
    # Two ways, by what the running launch can do:
    #
    # * the automatic state (issue 1530): a launch that saves one on exit
    #   (``_openemux_auto_state``) is stopped, RetroArch writes the state as
    #   it goes, and the relaunch loads it on start. Works on every
    #   RetroArch -- RetroArch 1.22.2, the one we ship with or without our
    #   patches, has LOAD_STATE_SLOT but no SAVE_STATE_SLOT, and rejects it
    #   as an unrecognized command;
    # * a scratch slot: SAVE_STATE_SLOT, restart, LOAD_STATE_SLOT -- for any
    #   other launch, on a RetroArch new enough to have the command.

    def carries_by_auto_state(self):
        """Whether the running game is carried across by its automatic state."""
        proc = self.active_process
        return bool(proc is not None and getattr(proc, "_openemux_auto_state", None))

    def auto_state_snapshot(self):
        """The marker of a carry by the automatic state, or ``None``.

        Taken before the stop: the state is the one newer than what is on
        disk now, which is how ``auto_snapshot_ready`` tells the state this
        exit wrote from one an earlier session left.
        """
        if not self.is_running():
            return None
        info = getattr(self.active_process, "_openemux_auto_state", None)
        if not info:
            return None
        existing = save_states.auto_state_path(info["states_dir"], info["rom_path"])
        return {
            "auto": True,
            "info": info,
            "states_dir": info["states_dir"],
            "rom_path": info["rom_path"],
            "baseline_mtime": self._mtime(existing),
        }

    @staticmethod
    def _mtime(path):
        if path is None:
            return None
        try:
            return path.stat().st_mtime_ns
        except OSError:
            return None

    def auto_snapshot_ready(self, marker):
        """True once the stopped game's automatic state is on disk."""
        if not marker:
            return False
        mtime = self._mtime(save_states.auto_state_path(marker["states_dir"], marker["rom_path"]))
        if mtime is None:
            return False
        baseline = marker.get("baseline_mtime")
        return baseline is None or mtime > baseline

    @staticmethod
    def release_auto_state(info):
        """Put back the automatic state a session set aside (issue 1530).

        ``info`` is the launch's ``_openemux_auto_state`` (a result's
        ``auto_state``); nothing to do unless it held one.
        """
        if not info or not info.get("held"):
            return False
        return save_states.release_auto_state(info["states_dir"], info["rom_path"])

    def snapshot_active(self, slot=HOT_APPLY_STATE_SLOT):
        """Ask the running game to save a scratch state; a marker or ``None``.

        The command is fire-and-forget, so the caller must poll
        ``snapshot_ready(marker)`` to learn whether RetroArch actually wrote
        the file -- a core without save-state support never will, and that
        must not turn into a relaunch that silently loses the game.
        """
        if not self.is_running():
            return None
        rom = dict(self.active_rom or {})
        states_dir = self.config_manager.get_console_states_dir(rom.get("console"))
        if self.active_entry is not None:
            # A starting point saves into its sandbox (issue 1215).
            states_dir = self.active_entry.states_dir(states_dir)
        existing = self._scratch_state(states_dir, rom.get("path"), slot)
        if not self.send_command(f"SAVE_STATE_SLOT {int(slot)}"):
            return None
        return {
            "rom": rom,
            "states_dir": states_dir,
            "slot": int(slot),
            # A leftover scratch file from an earlier apply must not read as
            # "saved": ready means newer than whatever was there beforehand.
            "baseline_mtime": existing.mtime if existing else None,
        }

    @staticmethod
    def _scratch_state(states_dir, rom_path, slot):
        for state in save_states.list_states(states_dir, rom_path):
            if state.slot == int(slot):
                return state
        return None

    def snapshot_ready(self, marker):
        """True once the scratch state from ``snapshot_active`` is on disk."""
        if not marker:
            return False
        state = self._scratch_state(
            marker["states_dir"], marker["rom"].get("path"), marker["slot"]
        )
        if state is None:
            return False
        baseline = marker.get("baseline_mtime")
        return baseline is None or state.mtime > baseline

    def discard_snapshot(self, marker):
        """Delete the scratch state once it has been loaded back."""
        if not marker:
            return False
        state = self._scratch_state(
            marker["states_dir"], marker["rom"].get("path"), marker["slot"]
        )
        if state is None:
            return False
        return save_states.delete_state(state)

    def load_state_slot(self, slot):
        """Load a specific slot's state into the running game.

        Unlike seeding ``state_slot`` at launch, this leaves the save/load
        hotkeys on the configured slot -- a quick-save right after an apply
        must not land on the scratch slot.
        """
        return self.send_command(f"LOAD_STATE_SLOT {int(slot)}")

    def relaunch_rom(self, rom):
        """Launch ``rom`` again -- the second half of a relaunch.

        Split out because ``launch()`` refuses while a process is alive, so
        the caller has to wait for the exit before this can run and the UI
        must not block the main loop doing it (issue #129).
        """
        if not rom:
            return False, "No game to relaunch."
        if rom.get("patch"):
            return self.launch(rom.get("path"), rom.get("console"), patch=rom["patch"])
        return self.launch(rom.get("path"), rom.get("console"))

    def relaunch_active(self):
        """Stop the running game and start the same ROM again.

        Deliberately distinct from the ``reset_game`` hotkey, which is a soft
        reset that keeps the same process: bindings reach RetroArch only
        through the --appendconfig file written at spawn, the
        process never re-reads it, and the command interface has no
        config-write or remap-reload verb. Terminating and launching again regenerates
        that override, which is the only thing that applies a remap (#129).

        Returns ``(rom, error)``: the ROM to relaunch once the process is
        gone, so the caller can poll for the exit rather than blocking.
        """
        if not self.is_running():
            return None, "No active game process."
        # Captured first: _clear_active wipes it as soon as the process goes.
        rom = dict(self.active_rom or {})
        success, error = self.stop_active()
        if not success:
            return None, error
        return rom, None

    # -- save states (issue #73) -------------------------------------------
    def entry_state_result(self):
        """What RetroArch said about the running game's entry state (issue 1215).

        ``starting_points.ENTRY_LOADED`` / ``ENTRY_FAILED``, or ``None``
        while its log has no verdict -- or never will, on a RetroArch too old
        to know ``--entryslot``.
        """
        proc = self.active_process
        if proc is None:
            return None
        return starting_points.read_entry_state_result(getattr(proc, "_openemux_log_path", None))

    def load_state(self):
        """Load the active slot's state -- used right after a launch seeded
        with state_slot ("load this save" from the context menu). In-game
        save/load lives on RetroArch's own hotkeys, not in this UI."""
        return self.send_command("LOAD_STATE")

    def poll_netplay(self):
        """What RetroArch said about the session since the last call (issue 1075).

        A list of ``netplay`` events, ``[]`` outside a session.
        """
        watcher = self._netplay_watcher
        if watcher is None:
            return []
        return watcher.poll()

    def poll_active(self, retry=True):
        """Has the game ended? ``None`` while it runs, a result once it has.

        A game that exits within a couple of seconds with a nonzero code never
        got as far as running -- a missing library, a core that would not load.
        The only account of it is the launch log, and the app used to answer
        "finished (exit code 1)", which is what a clean quit looks like too
        (issue #226). When it looks like that, the reason comes back with the
        result so the caller can show it instead.

        ``retry=False`` reports a launch that could not mount itself as
        failed instead of trying it unpacked: the app is closing, or another
        game is about to start (issue 1463).
        """
        proc = self.active_process
        if not proc:
            return None

        exit_code = proc.poll()
        if exit_code is None:
            return None

        rom = self.active_rom
        log_path = getattr(proc, "_openemux_log_path", None)
        ran_for = self._clock() - (self._launched_at or self._clock())
        self._clear_active()
        self._remember_finished(proc)

        result = {
            "exit_code": exit_code,
            "rom": rom,
            "ran_for": ran_for,
            "started_at": self._started_at,
            "log_path": log_path,
            # Whose automatic state is set aside until the session ends (issue 1530).
            "auto_state": getattr(proc, "_openemux_auto_state", None),
        }
        if self._died_on_startup(exit_code, ran_for):
            # An AppImage that could not mount itself never reached
            # RetroArch, so this is not a game that failed -- it is a launch
            # that has not happened yet. Unpacking needs no FUSE at all, so
            # try that once before telling the user anything (issue #248).
            if retry and self._retry_unpacked(log_path):
                return None
            reason = retroarch_log.read_failure_reason(log_path)
            result["failure_reason"] = reason
            key = retroarch_log.read_failure_key(log_path)
            if key:
                # A failure only another core gets past: the toast says that
                # in words, the loader's line stays in the log (issue 1304).
                result["failure_key"] = key
            logger.warning(
                "game died on startup: exit_code=%s ran_for=%.2fs reason=%s log=%s",
                exit_code,
                ran_for,
                reason,
                log_path,
            )
        elif not getattr(proc, "_openemux_stop_requested", False) and self._crash_signal(exit_code):
            # It ran, and a signal nobody asked for ended it: a segfault, a
            # kill, an out-of-memory. A game together says so on its own
            # (issue 1343); every one of them goes in the log. A plain nonzero
            # code is left alone: a wrapper may answer a normal quit with 1.
            result["crashed"] = True
            result["crash_signal"] = self._crash_signal(exit_code)
            logger.warning(
                "game crashed: exit_code=%s ran_for=%.2fs log=%s",
                exit_code,
                ran_for,
                log_path,
            )
        # Read even for a launch that died at once: a set the core refused
        # can end RetroArch straight away too, and FinalBurn Neo's own account
        # says more than the last generic error line does.
        self._read_arcade_problem(result)
        self._read_dump_problem(result)
        return result

    @staticmethod
    def _read_dump_problem(result):
        """Whether Azahar could not open a 3DS file (issue 1392).

        An encrypted dump, usually. RetroArch ends with an error code, or a
        clean one when the core asks to shut down, so the log decides and not
        the code. The toast then says what the file has to be. Only for a
        launch that ended at once: a game that was played opened its file.
        """
        rom = result.get("rom") or {}
        if result.get("ran_for", 0) >= STARTUP_FAILURE_SECONDS:
            return
        if resolve_system_id(rom.get("console")) != "N3DS":
            return
        key = retroarch_log.read_dump_problem_key(result.get("log_path"))
        if key is not None:
            logger.warning("the core could not open the 3DS file: path=%s", rom.get("path"))
            result["failure_key"] = key

    @staticmethod
    def _read_arcade_problem(result):
        """What FinalBurn Neo said was wrong with an arcade set (issue 1142).

        The core shows its own error screen and keeps running, so a set it
        cannot run ends like any game the user quit; only the log tells them
        apart. Found, the problem goes back with the result as
        ``arcade_problem`` for the caller to explain.
        """
        rom = result.get("rom") or {}
        if not is_arcade(resolve_system_id(rom.get("console"))):
            return
        problem = retroarch_log.read_arcade_set_problem(result.get("log_path"))
        if problem is not None:
            logger.warning(
                "arcade set did not start: kind=%s sets=%s path=%s",
                problem.kind,
                ",".join(problem.sets),
                rom.get("path"),
            )
            result["arcade_problem"] = problem
            # The core's reason wins over the generic line read from the tail.
            result.pop("failure_reason", None)
            result.pop("failure_key", None)

    def _vmu_cards(self):
        """The Dreamcast card store, or ``None`` (a stand-in config in tests)."""
        cards = getattr(self.config_manager, "vmu_cards", None)
        return cards if isinstance(cards, dreamcast_vmu.VmuCardStore) else None

    def _prepare_vmu(self, rom_path, system_id):
        """Before a Dreamcast launch: note its cards, copy the shared one in
        if the game is owed it (issue 1213). ``None`` for any other console."""
        cards = self._vmu_cards()
        if system_id != dreamcast_vmu.CONSOLE or cards is None or not rom_path:
            return None
        return cards.prepare(rom_path, self.config_manager.get_console_bios_dir(system_id))

    def _settle_vmu(self):
        """The game ended: learn which card was its own (issue 1213)."""
        session, self._vmu_session = self._vmu_session, None
        cards = self._vmu_cards()
        if session is not None and cards is not None:
            cards.settle(session)

    def _remember_finished(self, proc):
        """Carry what a finished launch's log says to the next launch, once.

        The hw driver a core switched to (issue #471), the volume the game
        ended at (issue 939) and the core options the user changed in
        RetroArch's menu (issue 1434). Called from every path that sees the game gone
        -- the poll, a launch or a stop that finds it already over, the app's
        own blocking stop -- since only the first of them may ever run. And
        the settings the user changed in RetroArch for the game (issue 1567).
        """
        if proc is None or getattr(proc, "_openemux_finished_remembered", False):
            return
        proc._openemux_finished_remembered = True
        self._settle_vmu()
        log_path = getattr(proc, "_openemux_log_path", None)
        hw_driver.HwDriverMemory(self.config_manager.get_runtime_dir()).remember_from_log(
            getattr(proc, "_openemux_core_path", None), log_path
        )
        self._remember_volume(log_path)
        launch_options = getattr(proc, "_openemux_core_options", None)
        if launch_options is not None:
            launch_options.write_back()
        # What the user changed in RetroArch for this game (issue 1567).
        layer = getattr(self.config_manager, "retroarch_user", None)
        if launch_options is not None:
            launch_options.keep_user_changes(layer)
        capture = getattr(proc, "_openemux_config_capture", None)
        if capture is not None:
            capture.collect(layer)

    def _remember_volume(self, log_path):
        """Keep the volume the game ended at for the next launch (issue 939).

        RetroArch never writes its config back (config_save_on_exit is off,
        so the user's retroarch.cfg stays theirs), which is why the change
        has to be read from the log and carried by OpenEmux instead.
        """
        remember = getattr(self.config_manager, "set_game_volume_db", None)
        if remember is None:
            return
        volume = retroarch_log.read_last_volume_db(log_path)
        if volume is not None:
            remember(volume)

    def _retry_unpacked(self, log_path):
        """Relaunch the game that just died, unpacked instead of FUSE-mounted.

        True when a retry actually started, and then the caller must report
        nothing: from the user's side the game is simply still coming up.
        False for everything else -- a non-AppImage RetroArch, a death the
        log does not blame on FUSE, or a retry already spent (issue #248).
        """
        if self._fuse_retry_done:
            return False
        request = self._launch_request
        if not request:
            return False
        if not self.retroarch_launcher.launches_an_appimage():
            return False
        if not retroarch_log.read_is_fuse_failure(log_path):
            return False
        logger.warning(
            "the RetroArch AppImage could not mount itself; retrying unpacked: log=%s",
            log_path,
        )
        launcher = self.retroarch_launcher
        launcher.next_auto_load = self._launch_auto_load
        try:
            started, error = self.launch(**{**request, "force_extract": True})
        finally:
            launcher.next_auto_load = False
        if not started:
            logger.warning("unpacked retry did not start: %s", error)
        return bool(started)

    @staticmethod
    def _crash_signal(exit_code):
        """The signal that ended the game, or 0.

        Negative from ``Popen`` itself; 128 + N when a shell in between (an
        AppRun, a wrapper) reported it the shell's way.
        """
        if exit_code < 0:
            return -exit_code
        if SHELL_SIGNAL_BASE < exit_code <= SHELL_SIGNAL_BASE + 64:
            return exit_code - SHELL_SIGNAL_BASE
        return 0

    @staticmethod
    def _died_on_startup(exit_code, ran_for):
        """A nonzero exit this soon is a launch that never started."""
        return bool(exit_code) and ran_for < STARTUP_FAILURE_SECONDS

    def _clear_active(self):
        proc = self.active_process
        if proc is not None and hasattr(proc, "_openemux_log_handle"):
            try:
                proc._openemux_log_handle.close()
            except Exception:
                pass
        # The command channel talked to the game that just ended, and the next
        # launch brings a pipe or a port of its own (issue #227), so the cached
        # client is already destined for replacement. Closing it here means
        # neither our end of the pipe nor the UDP socket outlives the game it
        # was for -- the socket is what made the suite report an unclosed
        # socket after its summary, from the QUIT that stop_active sends
        # (issue #244).
        client = self._command_client_cache
        if client is not None:
            try:
                client.close()
            except Exception:
                pass
            self._command_client_cache = None
        if (self.active_rom or {}).get("patch"):
            # The patched copy or link of the game that ended (issue 1169).
            rom_patches.clear_launch_dir(self.config_manager.get_runtime_dir())
        self.active_process = None
        self.active_rom = None
        self.active_netplay = None
        self.active_entry = None
        self._netplay_watcher = None
