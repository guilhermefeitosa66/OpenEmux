"""The GTK application object, and the import that brings GTK up with it.

Split out of ``main`` so that importing ``main`` costs nothing: ``from
gi.repository import Gtk`` runs ``Gtk.init()`` and opens the display, and the
module-level work that has to precede it was writing to the developer's real
home directory every time a test imported a helper (issue #244).

Nothing here runs at import time beyond bringing GTK up, which is what a
caller asking for the application object is asking for. Reach it through
``openemux.main.build_application()``, which runs ``prepare_process()`` first.
"""

import logging
import os
import sys
import traceback
from threading import Thread

from openemux.core.startup_logging import append_startup_error
from openemux.main import APP_ID, clear_renderer_probe

try:
    import gi
    gi.require_version('Gtk', '4.0')
    gi.require_version('Adw', '1')
except Exception:  # pragma: no cover - the import has already succeeded here
    # Reachable only on a host without the introspection typelibs, which is
    # to say only in a process where importing this module fails outright --
    # never in one that has the suite running inside it.
    append_startup_error(
        "Failed to import GTK stack (gi/Gtk/Adw). On Debian/Ubuntu/Mint install "
        "the introspection typelibs: sudo apt install gir1.2-gtk-4.0 gir1.2-adw-1 "
        "(or run 'make install-sys-deps').",
        exc_text=traceback.format_exc(),
    )
    raise

# Gtk is not referenced here, and is imported anyway: importing it is what
# runs Gtk.init(), which opens the display. Adw pulls it in too, but leaving
# that implicit would make the app's initialisation depend on an import inside
# libadwaita's overrides.
from gi.repository import Gtk  # noqa: F401
from gi.repository import Adw, GLib
from openemux.ui.window import OpenEmuxWindow
from openemux.ui.first_boot_window import FirstBootWindow
from openemux.ui.grid import cards_built as grid_cards_built
from openemux.core.config import ConfigManager
from openemux.core.first_boot import FirstBootBootstrapper
from openemux.core.housekeeping import run_startup_housekeeping
from openemux.core.portable_import import apply_pending_import, should_offer_on_first_start
from openemux.core.startup_logging import close_startup_log, configure_startup_logging
from openemux.core import cover_cache, library_restore, win32_shell


class OpenEmuxApplication(Adw.Application):
    def __init__(self):
        # HANDLES_OPEN: a ROM double-clicked in the file manager, or named on
        # the command line, arrives in do_open -- in this process, or in the
        # one already running, which GApplication forwards it to.
        super().__init__(application_id=APP_ID,
                         flags=gi.repository.Gio.ApplicationFlags.HANDLES_OPEN)
        # `openemux --big-picture`: open straight into the couch layout, for
        # a launcher entry or a Steam shortcut. The window reads the flag.
        self.add_main_option(
            "big-picture", 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE,
            "Open in Big Picture, the couch layout for a TV and a controller", None,
        )
        # `openemux --play <rom>`: start one library game and quit when it
        # ends, the command a Steam shortcut runs (issue 1164).
        self.add_main_option(
            "play", 0, GLib.OptionFlags.NONE, GLib.OptionArg.FILENAME,
            "Start a game of the library, and quit when it ends", "ROM",
        )
        self.start_big_picture = False
        #: The ROM ``--play`` named, until the main window takes it.
        self.play_path = None
        #: A ``--play`` window not shown yet: its renderer probe proves nothing.
        self._play_hidden = False
        play_blocked = gi.repository.Gio.SimpleAction.new("play-blocked", None)
        play_blocked.connect("activate", self._on_play_blocked)
        self.add_action(play_blocked)
        self.config_manager = ConfigManager()
        self._bootstrap_running = False
        self._bootstrap_window = None
        # The Big Picture stylesheet the first-boot screen carries while the
        # app opens straight into the mode; None the rest of the time.
        self._bootstrap_css = None
        self._housekeeping_done = False
        #: How the library restore this start finished went (issue 1461).
        self._restore_result = None
        self.main_window = None
        # Files opened before the main window exists (a cold start, the
        # first-boot setup, the portable-import offer): handed over once it
        # does, by _deliver_opened_files.
        self._opened_paths = []
        self._opened_unreadable = 0
        # Window handles the Windows shell was told are OpenEmux, by window
        # (issue #509). Only the packaged Windows bundle has a launcher to
        # point a pinned button at; everywhere else this stays empty.
        self._shell_windows = {}
        self._launcher = win32_shell.launcher_path()
        if self._launcher is not None:
            self.connect("window-added", self._on_window_added)

    def do_handle_local_options(self, options):
        # -1 carries on to activation; the option is remembered for the window.
        if options.contains("big-picture"):
            self.start_big_picture = True
        if options.contains("play"):
            raw = options.lookup_value("play", GLib.VariantType.new("ay")).get_bytestring()
            self.play_path = os.path.abspath(os.fsdecode(raw))
            return self._claim_play()
        return -1

    #: What ``--play`` prints when another OpenEmux already runs.
    PLAY_BLOCKED_MESSAGE = "OpenEmux is already open. Close it to play from Steam."

    def _claim_play(self):
        """``--play`` needs this process to be the one OpenEmux (issue 1164).

        A second ``openemux`` hands its arguments to the running one and exits
        at once, and Steam would take that exit for the game's end. So with
        OpenEmux already open, the open one says so and this one stops.
        """
        try:
            self.register(None)
        except GLib.Error as exc:
            logging.getLogger(__name__).warning("--play: could not register: %s", exc)
            return -1
        if not self.get_is_remote():
            return -1
        self.activate_action("play-blocked", None)
        print(self.PLAY_BLOCKED_MESSAGE, file=sys.stderr)
        return 1

    def _on_play_blocked(self, _action, _param):
        """A ``--play`` that could not run: say why, on the open window."""
        if self.main_window is None:
            return
        self.main_window.present()
        self.main_window._toast(self.main_window.t("play.already_open"), timeout=8)

    def do_startup(self):
        """Only in the process that is the app, before any window or store.

        A second ``openemux`` hands over to the first and must not swap the
        library under it. ``--play`` starts one game and leaves a waiting
        restore to a start that can say how it went.
        """
        Adw.Application.do_startup(self)
        if self.play_path is None:
            self._finish_library_restore()

    def _finish_library_restore(self):
        try:
            self._restore_result = library_restore.apply_pending(self.config_manager)
        except Exception:
            # Whatever is wrong with the note, the app must start.
            logging.getLogger(__name__).exception("library restore could not be read")
            return
        if self._restore_result is not None:
            # The stores were written under this one.
            self.config_manager = ConfigManager()

    def do_activate(self):
        # Register the vendored symbolic icons before any window exists, so
        # every lookup can fall back to them when the host theme lacks a name.
        from openemux.ui.icons import register_bundled_icons
        register_bundled_icons()

        # Before the first window is drawn: setting the scheme afterwards
        # repaints a window the user is already looking at (issue #198).
        self._apply_theme_at_start()

        if self._bootstrap_running:
            if self._bootstrap_window:
                self._bootstrap_window.present()
            return

        # Retention for everything the app writes and never reads back: the
        # per-launch runtime files, the buildbot download cache and the
        # artwork-manager temp directories (issue #221). Cheap -- a couple of
        # directory listings -- and best-effort, so it cannot delay or block
        # the first window. Before the bootstrap check on purpose: a first boot
        # is exactly when a previous failed one may have left a cache behind.
        # Once per process: a re-activation must not sweep under a download or
        # an artwork window this same process still has open.
        if not self._housekeeping_done:
            self._housekeeping_done = True
            run_startup_housekeeping(self.config_manager)

        # A portable folder starting for the first time, with an installed
        # OpenEmux's data in the profile: offer to bring it (issue #768).
        if should_offer_on_first_start(self.config_manager):
            self._offer_portable_import()
            return

        self._continue_startup()

    def _continue_startup(self):
        bootstrapper = FirstBootBootstrapper(self.config_manager)
        if bootstrapper.needs_bootstrap():
            self._start_bootstrap_flow(initial_boot=True, parent=None)
            return

        self._present_main_window()

    def _offer_portable_import(self):
        from openemux.ui.portable_import_dialog import run_first_start_offer

        # The first-boot window carries the question and then the copy's
        # progress; it counts as the bootstrap's, so activating again only
        # brings it forward.
        window = FirstBootWindow(application=self, locale=self.config_manager.get_locale())
        self._bootstrap_running = True
        self._bootstrap_window = window
        window.present()
        self._settle_renderer_probe(window)
        run_first_start_offer(
            window,
            self.config_manager.get_locale(),
            lambda outcome: self._finish_portable_import_offer(outcome, window),
        )

    def _finish_portable_import_offer(self, outcome, window):
        if outcome == "declined":
            self.config_manager.set_portable_import_dismissed(True)
        elif outcome == "imported":
            self._swap_portable_import_in()
        self._bootstrap_running = False
        self._bootstrap_window = None
        # The next window first, so the app never runs out of windows.
        self._continue_startup()
        window.finish()
        window.destroy()

    def _swap_portable_import_in(self):
        """Swap the staged import in now, as the next start would.

        Nothing in the folder is open yet but the start-up log, and Windows
        refuses to rename a folder with an open file in it: the log is closed
        around the swap and opened again in the new folder. A refused swap is
        left staged, and the next start applies it.
        """
        close_startup_log()
        try:
            result = apply_pending_import()
        except Exception:
            result = "error"
            append_startup_error(
                "Could not apply the portable import", exc_text=traceback.format_exc()
            )
        configure_startup_logging()
        logging.info("portable import on first start: %s", result)
        self.config_manager = ConfigManager()
        # The profile's own settings: its theme, and no second offer even if
        # its first boot never finished.
        self._apply_theme_at_start()
        self.config_manager.set_portable_import_dismissed(True)

    def _apply_theme_at_start(self):
        """The stored theme, with its backgrounds' cache (issue 1012)."""
        from openemux.ui import theming
        themes = self.config_manager.themes
        # Once per process: an editor or an import that a crash cut short
        # leaves a hidden folder behind, but on a second activation the
        # editor open right now owns one.
        if not getattr(self, "_themes_tidied", False):
            self._themes_tidied = True
            themes.purge_leftovers()
            moved = themes.move_reserved_ids()
            ui = self.config_manager.get_ui_settings()
            if ui["theme"] in moved:
                self.config_manager.set_theme(moved[ui["theme"]])
            for slot in ("light", "dark"):
                if ui[f"theme_{slot}"] in moved:
                    self.config_manager.set_theme_slot(slot, moved[ui[f"theme_{slot}"]])
        theming.set_cache_dir(self.config_manager.store_path("theme_backgrounds"))
        ui = self.config_manager.get_ui_settings()
        theming.set_background_picture(ui["background_picture"], ui["background_strength"])
        theming.set_wallpapers(self.config_manager.wallpaper)
        theming.apply_settings(self.config_manager)

    def do_shutdown(self):
        # Last line of defence against a game outliving the app. Closing the
        # library window already stops it; this covers every other way the
        # app can end (Ctrl+Q, a quit action, the session going away), where
        # nothing else is left running to notice the process.
        game = getattr(self.main_window, "game", None)
        runtime = getattr(self.main_window, "runtime_manager", None)
        if game is not None:
            # With the session's save history copy (issue 1168).
            game.stop_for_exit()
        elif runtime is not None and runtime.is_running():
            runtime.stop_active(block=True)
        # So does the AI agents' bridge (issue 1031): Ctrl+Q never emits the
        # window's close-request, which is where it stops otherwise.
        backup = getattr(self.main_window, "library_backup", None)
        if backup is not None:
            # A backup or a restore being copied removes its files (issue 1461).
            backup.stop()
        agents = getattr(self.main_window, "agents", None)
        if agents is not None:
            agents.stop()
        # Share nearby stops listening with the app, not 30 s later (#589).
        share = getattr(self.main_window, "_share_coordinator", None)
        if share is not None:
            share.shutdown()
        # The cover decode workers, idle for the rest of the process
        # otherwise (issue 1092); a decode still running is not waited on.
        cover_cache.shutdown_pool()
        # A debounced setting save still waiting (issue 905).
        self.config_manager.flush()
        # A `--play` that never showed a window never tried the renderer
        # either: its probe proves nothing, and left behind it would put the
        # next start on Cairo for good (issue 1164).
        # A flag rather than get_realized(): every closed window is unrealized
        # by now, and a normal session must keep the probe.
        if self._play_hidden:
            clear_renderer_probe(None)
        # One line for the performance checks: a grouped page on a big
        # library used to build a card per game of every console within
        # thirty rows of its anchor (issue 899). Here rather than on the
        # window's close-request, which Ctrl+Q never emits; the bench in
        # tools/perf reads it from the log.
        logging.getLogger(__name__).info(
            "library grid: cards built this session=%d", grid_cards_built()
        )
        Adw.Application.do_shutdown(self)

    def _on_window_added(self, _application, window):
        # Every toplevel -- the first-boot screen, the library, any window a
        # later feature opens -- without each class having to know.
        window.connect("map", self._on_window_mapped)
        window.connect("unrealize", self._on_window_unrealized)

    def _on_window_mapped(self, window):
        # Deferred: the shell lists a window only once it is visible, and the
        # surface reaches the screen as the map finishes, not as it starts.
        GLib.idle_add(self._claim_window, window)

    def _claim_window(self, window):
        if window in self._shell_windows or not window.get_mapped():
            return False
        known = set(self._shell_windows.values())
        fresh = [
            hwnd for hwnd in win32_shell.find_toplevel_hwnds(os.getpid())
            if hwnd not in known
        ]
        if fresh:
            self._shell_windows[window] = fresh[0]
            win32_shell.apply_window_identity(fresh[0], APP_ID, self._launcher)
        return False

    def _on_window_unrealized(self, window):
        # Before the handle is destroyed: the shell keeps stale relaunch
        # entries for a window that goes away still carrying them.
        hwnd = self._shell_windows.pop(window, None)
        if hwnd is not None:
            win32_shell.clear_window_identity(hwnd)

    def do_open(self, files, _n_files, _hint):
        """Files from the file manager or the command line (``%U``).

        Collected, then activation runs as for a plain start -- the first-boot
        setup and the portable-import offer included -- and the main window
        takes them once it is up.
        """
        for gfile in files:
            path = gfile.get_path()
            if path:
                self._opened_paths.append(path)
            else:
                self._opened_unreadable += 1
        self.activate()

    def _deliver_opened_files(self):
        if not self._opened_paths and not self._opened_unreadable:
            return
        paths, self._opened_paths = self._opened_paths, []
        unreadable, self._opened_unreadable = self._opened_unreadable, 0
        self.main_window.open_files.open(paths, unreadable)

    def _game_running(self):
        runtime = getattr(self.main_window, "runtime_manager", None)
        return bool(runtime is not None and runtime.is_running())

    def _present_main_window(self):
        if self.main_window:
            # A ROM opened while a game runs is added behind the game: the
            # library does not jump in front of it (issue 1131).
            opened = bool(self._opened_paths or self._opened_unreadable)
            if not (opened and self._game_running()):
                self.main_window.present()
            self._deliver_opened_files()
            return
        self.config_manager.ensure_rom_directories()
        self.main_window = OpenEmuxWindow(application=self)
        if self.play_path is not None:
            # The game takes the screen; the library shows only when there is
            # something to say (issue 1164).
            path, self.play_path = self.play_path, None
            self._play_hidden = True
            self.main_window.connect("map", self._settle_probe_on_map)
            self.main_window.game.play_and_quit(path)
            return
        self.main_window.present()
        self._settle_renderer_probe(self.main_window)
        self.main_window.maybe_show_welcome()
        self.main_window.maybe_report_recovered_state()
        self.main_window.library_backup.report(self._restore_result)
        self._deliver_opened_files()

    def _settle_probe_on_map(self, window):
        """A ``--play`` window shown after all: the renderer probe settles as usual."""
        window.disconnect_by_func(self._settle_probe_on_map)
        self._play_hidden = False
        self._settle_renderer_probe(window)

    #: How long after a window is presented the renderer counts as working.
    #: A renderer that crashes does so at realization or on the first frame,
    #: well inside this.
    RENDERER_PROBE_GRACE_MS = 1000

    def _settle_renderer_probe(self, window):
        """Drop the AppImage's renderer probe once ``window`` has been drawing.

        The marker main.py wrote before GTK came up (issue 903) is what tells
        the next start whether the GPU renderer crashed this one; a window
        alive a second after being presented is the proof that it did not.
        """
        GLib.timeout_add(
            self.RENDERER_PROBE_GRACE_MS,
            lambda: clear_renderer_probe(window) and False,
        )

    def request_bootstrap_retry_from_ui(self, parent_window):
        if self._bootstrap_running:
            return False
        self.config_manager.request_bootstrap_retry()
        self._start_bootstrap_flow(initial_boot=False, parent=parent_window)
        return True

    def _start_bootstrap_flow(self, initial_boot, parent=None):
        self._bootstrap_running = True
        locale = self.config_manager.get_locale()
        self._bootstrap_window = FirstBootWindow(
            application=self,
            locale=locale,
            parent=parent,
        )
        if self._wants_big_picture():
            self._dress_for_big_picture(self._bootstrap_window)
        self._bootstrap_window.present()
        self._settle_renderer_probe(self._bootstrap_window)
        bootstrapper = FirstBootBootstrapper(self.config_manager)
        window = self._bootstrap_window

        def _emit(evt):
            GLib.idle_add(self._deliver_bootstrap_event, window, evt)

        def _worker():
            result = self._run_bootstrap_guarded(bootstrapper, _emit)
            GLib.idle_add(self._finish_bootstrap_flow, result, initial_boot)

        Thread(target=_worker, daemon=True).start()

    def _wants_big_picture(self):
        """Whether the app is opening into the couch layout: the flag, or the setting."""
        if self.start_big_picture:
            return True
        return bool(self.config_manager.get_big_picture_settings()["start"])

    def _dress_for_big_picture(self, window):
        """The first-boot screen as Big Picture draws it: full screen, the mode's sizes.

        On a first start there is no main window yet to install the mode's
        stylesheet, so the screen gets a copy of its own, sized for the
        monitor and the text-size setting, and lets go of it when the flow
        ends (issue 914). The window's labels already carry the classes.
        """
        from gi.repository import Gdk

        from openemux.ui.bigpicture import theme

        window.add_css_class("big-picture")
        window.fullscreen()
        display = Gdk.Display.get_default()
        monitors = display.get_monitors()
        height = theme.DESIGN_HEIGHT
        if monitors.get_n_items():
            height = monitors.get_item(0).get_geometry().height
        text_size = self.config_manager.get_big_picture_settings()["text_size"]
        provider = Gtk.CssProvider()
        # Always dark, as Big Picture is (issue 957).
        provider.load_from_string(theme.stylesheet(theme.scale_for(height, text_size)))
        Gtk.StyleContext.add_provider_for_display(
            display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1
        )
        self._bootstrap_css = provider

    def _release_big_picture_dress(self):
        if self._bootstrap_css is not None:
            from gi.repository import Gdk

            Gtk.StyleContext.remove_provider_for_display(Gdk.Display.get_default(), self._bootstrap_css)
            self._bootstrap_css = None

    @staticmethod
    def _run_bootstrap_guarded(bootstrapper, on_event):
        """Run the bootstrap and always come back with a result.

        ``FirstBootBootstrapper.run`` guards each step handler, but not the
        config reads and writes around the loop -- and those touch the disk, so
        a full disk or an unwritable ``~/.openemux`` raises right past them. The
        worker thread then died silently: ``_finish_bootstrap_flow`` was never
        queued, ``_bootstrap_running`` stayed True, and the first-boot window
        sat there forever with no error and no way out. Relaunching just
        re-presented the same frozen window (issue #215).

        A crash here is still a failed bootstrap, and a failed bootstrap has a
        screen. It has to arrive shaped like one.
        """
        try:
            return bootstrapper.run(on_event=on_event)
        except Exception as exc:
            logging.getLogger(__name__).exception("bootstrap worker crashed")
            return {"success": False, "failed_step": None, "error": str(exc)}

    def _deliver_bootstrap_event(self, window, event):
        """Hand a worker event to the window, if that window is still ours.

        The worker outlives a closed window by design (it is a daemon thread),
        and reaching through ``self._bootstrap_window`` after the flow ended
        raised inside the worker -- taking the thread, and the flow, with it.
        """
        if window is not None and window is self._bootstrap_window:
            window.handle_event(event)
        return False

    def _finish_bootstrap_flow(self, result, initial_boot):
        self._bootstrap_running = False
        # The main window's shell installs the mode's own stylesheet next;
        # two copies would be matched against every widget for nothing.
        self._release_big_picture_dress()
        if self._bootstrap_window:
            # The window asks for confirmation before closing mid-run; this
            # close is the run being over, so it must not ask.
            self._bootstrap_window.finish()
            self._bootstrap_window.close()
            self._bootstrap_window = None

        if initial_boot:
            self._present_main_window()
        elif self.main_window:
            # A ROM opened during a retry started from Preferences waited for
            # it (do_activate returns early while it runs): hand it over now.
            self._deliver_opened_files()

        if self.main_window and hasattr(self.main_window, "on_bootstrap_finished"):
            self.main_window.on_bootstrap_finished(result)
        return False

