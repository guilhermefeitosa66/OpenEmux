"""The application object and the first-boot window it opens.

`app.py` sat at 32% and `ui/first_boot_window.py` at 40%: between them they
own what happens before the library exists -- the icon and theme setup that has
to run before the first window is drawn, the once-per-process housekeeping
sweep, the bootstrap worker and the progress screen it drives, and the
last-line-of-defence that stops a game outliving the app.

Every test here builds a real `OpenEmuxApplication` against a throwaway home,
so the bootstrap never downloads a core and nothing is written to the
developer's own `~/.openemux`.
"""

import unittest
from pathlib import Path
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.isolated_home import IsolatedHome

if HAVE_DISPLAY:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw

    Adw.init()

    from openemux import app as app_module
    from openemux.app import OpenEmuxApplication
    from openemux.ui.first_boot_window import FirstBootWindow


class _ApplicationCase(unittest.TestCase):
    """A real application whose every path is redirected into a temp home."""

    def setUp(self):
        self.home = IsolatedHome()
        self.config = self.home.start()
        self.addCleanup(self.home.stop)
        config_patch = mock.patch.object(
            app_module, "ConfigManager", lambda *a, **kw: self.config
        )
        config_patch.start()
        self.addCleanup(config_patch.stop)
        # The real constructor, on purpose -- it is seven statements of
        # application setup worth executing. It is never registered here, so
        # the shared application id reaches no session bus.
        self.app = OpenEmuxApplication()
        self.addCleanup(self.app.quit)


@needs_display
class FinishingALibraryRestoreTests(_ApplicationCase):
    """A restore made ready last time is swapped in before any window (issue 1461)."""

    def start(self, **kwargs):
        with mock.patch.object(app_module.Adw.Application, "do_startup"), \
             mock.patch.object(app_module.library_restore, "apply_pending", **kwargs) as apply_pending:
            self.app.do_startup()
        return apply_pending

    def test_an_ordinary_start_keeps_its_config(self):
        before = self.app.config_manager
        with mock.patch.object(app_module, "ConfigManager") as config:
            self.start(return_value=None).assert_called_once_with(before)
        config.assert_not_called()

    def test_after_a_swap_every_store_is_read_again(self):
        with mock.patch.object(app_module, "ConfigManager", return_value=self.config) as config:
            self.start(return_value={"action": "restore", "error": None})
        config.assert_called_once_with()
        self.assertEqual(self.app._restore_result["action"], "restore")

    def test_a_note_that_makes_no_sense_never_stops_the_app(self):
        with self.assertLogs("openemux.app", "ERROR"):
            self.start(side_effect=KeyError("action"))
        self.assertIsNone(self.app._restore_result)

    def test_a_game_started_from_steam_leaves_it_waiting(self):
        self.app.play_path = "/roms/SFC/a.sfc"
        self.start().assert_not_called()

    def test_quitting_stops_a_backup_that_is_being_written(self):
        self.app.main_window = mock.Mock()
        with mock.patch.object(app_module.Adw.Application, "do_shutdown"):
            self.app.do_shutdown()
        self.app.main_window.library_backup.stop.assert_called_once_with()
        self.app.main_window = None


@needs_display
class ActivatingTheApplicationTests(_ApplicationCase):
    def setUp(self):
        super().setUp()
        for name in ("_present_main_window", "_start_bootstrap_flow"):
            patcher = mock.patch.object(OpenEmuxApplication, name)
            setattr(self, name.lstrip("_"), patcher.start())
            self.addCleanup(patcher.stop)
        housekeeping = mock.patch.object(app_module, "run_startup_housekeeping")
        self.housekeeping = housekeeping.start()
        self.addCleanup(housekeeping.stop)

    def test_a_ready_library_goes_straight_to_the_main_window(self):
        self.app.do_activate()
        self.present_main_window.assert_called_once()
        self.start_bootstrap_flow.assert_not_called()

    def test_the_theme_is_applied_before_the_first_window_is_drawn(self):
        # Setting the scheme afterwards repaints a window the user is already
        # looking at (issue #198).
        with mock.patch("openemux.ui.theming.apply_theme") as apply_theme:
            self.app.do_activate()
        ui = self.config.get_ui_settings()
        apply_theme.assert_called_once_with(
            ui["theme"], store=self.config.themes, slots=(ui["theme_light"], ui["theme_dark"])
        )

    def test_theme_leftovers_are_tidied_once_per_process(self):
        # A second activation must not delete the staging folder of a theme
        # editor that is open right now (issue 1012).
        with mock.patch("openemux.ui.theming.apply_theme"), \
             mock.patch.object(self.config.themes, "purge_leftovers") as purge:
            self.app.do_activate()
            self.app.do_activate()
        purge.assert_called_once()

    def test_a_theme_on_a_now_reserved_id_keeps_being_the_one_in_use(self):
        folder = self.config.themes.root / "neon"
        folder.mkdir(parents=True)
        (folder / "theme.yaml").write_text("version: 1\nname: Neon\nbase: dark\n")
        self.config.set_theme("neon")
        with mock.patch("openemux.ui.theming.apply_theme"):
            self.app.do_activate()
        self.assertEqual(self.config.get_ui_settings()["theme"], "neon-2")

    def test_a_system_slot_on_a_now_reserved_id_follows_its_theme(self):
        folder = self.config.themes.root / "neon"
        folder.mkdir(parents=True)
        (folder / "theme.yaml").write_text("version: 1\nname: Neon\nbase: dark\n")
        self.config.set_theme("system")
        self.config.set_theme_slot("dark", "neon")
        with mock.patch("openemux.ui.theming.apply_theme"):
            self.app.do_activate()
        ui = self.config.get_ui_settings()
        self.assertEqual((ui["theme"], ui["theme_dark"], ui["theme_light"]),
                         ("system", "neon-2", "light"))

    def test_a_user_theme_called_openemux_is_kept_under_a_free_id(self):
        # Issue 1597 reserved "openemux": the person's own theme moves aside,
        # and the choice and the slot that named it follow it.
        folder = self.config.themes.root / "openemux"
        folder.mkdir(parents=True)
        (folder / "theme.yaml").write_text("version: 1\nname: Mine\nbase: dark\n")
        self.config.set_theme("openemux")
        self.config.set_theme_slot("dark", "openemux")
        with mock.patch("openemux.ui.theming.apply_theme"):
            self.app.do_activate()
        ui = self.config.get_ui_settings()
        self.assertEqual((ui["theme"], ui["theme_dark"]), ("openemux-2", "openemux-2"))
        self.assertEqual(self.config.themes.get("openemux-2").name, "Mine")

    def test_the_bundled_icons_are_registered_before_any_window_exists(self):
        with mock.patch("openemux.ui.icons.register_bundled_icons") as register:
            self.app.do_activate()
        register.assert_called_once()

    def test_the_housekeeping_sweep_runs_once_per_process(self):
        # A re-activation must not sweep under a download this same process
        # still has open (issue #221).
        self.app.do_activate()
        self.app.do_activate()
        self.housekeeping.assert_called_once()

    def test_a_library_that_never_finished_setup_opens_the_bootstrap(self):
        with mock.patch.object(
            app_module.FirstBootBootstrapper, "needs_bootstrap", return_value=True
        ):
            self.app.do_activate()
        self.start_bootstrap_flow.assert_called_once_with(
            initial_boot=True, parent=None
        )
        self.present_main_window.assert_not_called()

    def test_a_second_activation_mid_bootstrap_re_presents_that_window(self):
        window = mock.Mock()
        self.app._bootstrap_running = True
        self.app._bootstrap_window = window
        self.app.do_activate()
        window.present.assert_called_once()
        self.present_main_window.assert_not_called()

    def test_a_second_activation_with_no_bootstrap_window_is_harmless(self):
        self.app._bootstrap_running = True
        self.app._bootstrap_window = None
        self.app.do_activate()
        self.present_main_window.assert_not_called()


@needs_display
class TheBigPictureOptionTests(_ApplicationCase):
    def test_the_flag_is_remembered_for_the_window(self):
        # `openemux --big-picture` (issue 914): the window reads the flag.
        from gi.repository import GLib

        self.assertFalse(self.app.start_big_picture)
        empty = GLib.VariantDict.new(GLib.Variant("a{sv}", {}))
        self.assertEqual(self.app.do_handle_local_options(empty), -1)
        self.assertFalse(self.app.start_big_picture)
        given = GLib.VariantDict.new(GLib.Variant("a{sv}", {"big-picture": GLib.Variant("b", True)}))
        self.assertEqual(self.app.do_handle_local_options(given), -1)
        self.assertTrue(self.app.start_big_picture)


@needs_display
class ThePathOutTests(_ApplicationCase):
    def test_quitting_takes_a_running_game_with_it(self):
        # Closing the library window already stops it; this covers Ctrl+Q, a
        # quit action and the session going away.
        runtime = mock.Mock()
        runtime.is_running.return_value = True
        self.app.main_window = mock.Mock(runtime_manager=runtime, game=None)
        with mock.patch.object(Adw.Application, "do_shutdown"):
            self.app.do_shutdown()
        runtime.stop_active.assert_called_once_with(block=True)

    def test_quitting_goes_through_the_session_to_keep_its_save_copy(self):
        # The game session stops it and takes the save history copy (issue 1168).
        game = mock.Mock()
        self.app.main_window = mock.Mock(runtime_manager=mock.Mock(), game=game)
        with mock.patch.object(Adw.Application, "do_shutdown"):
            self.app.do_shutdown()
        game.stop_for_exit.assert_called_once_with()

    def test_quitting_with_no_game_running_stops_nothing(self):
        runtime = mock.Mock()
        runtime.is_running.return_value = False
        self.app.main_window = mock.Mock(runtime_manager=runtime, game=None)
        with mock.patch.object(Adw.Application, "do_shutdown"):
            self.app.do_shutdown()
        runtime.stop_active.assert_not_called()

    def test_quitting_before_a_window_exists_is_harmless(self):
        with mock.patch.object(Adw.Application, "do_shutdown"):
            self.app.do_shutdown()

    def test_quitting_flushes_a_setting_still_waiting_for_its_write(self):
        self.config.set_zoom(1.5)
        with mock.patch.object(Adw.Application, "do_shutdown"):
            self.app.do_shutdown()
        self.assertFalse(self.config.has_pending_save())

    def test_quitting_lets_the_cover_decode_workers_go(self):
        # Idle for the rest of the process otherwise (issue 1092).
        with mock.patch.object(Adw.Application, "do_shutdown"), mock.patch.object(
            app_module.cover_cache, "shutdown_pool"
        ) as shutdown_pool:
            self.app.do_shutdown()
        shutdown_pool.assert_called_once_with()

    def test_quitting_logs_how_many_cards_the_session_built(self):
        # The performance bench reads this line (issue 899); Ctrl+Q never
        # emits the window's close-request, so it is logged here.
        with mock.patch.object(Adw.Application, "do_shutdown"), self.assertLogs(
            "openemux.app", level="INFO"
        ) as logs:
            self.app.do_shutdown()
        self.assertTrue(any("cards built this session=" in line for line in logs.output))


@needs_display
class PresentingTheMainWindowTests(_ApplicationCase):
    def test_the_first_present_builds_the_window_and_its_two_notices(self):
        window = mock.Mock()
        with mock.patch.object(app_module, "OpenEmuxWindow", return_value=window):
            self.app._present_main_window()
        self.assertIs(self.app.main_window, window)
        window.present.assert_called_once()
        window.maybe_show_welcome.assert_called_once()
        window.maybe_report_recovered_state.assert_called_once()

    def test_a_second_present_re_presents_the_window_that_is_there(self):
        window = mock.Mock()
        self.app.main_window = window
        with mock.patch.object(app_module, "OpenEmuxWindow") as build:
            self.app._present_main_window()
        build.assert_not_called()
        window.present.assert_called_once()

    def test_the_first_window_settles_the_renderer_probe_a_moment_later(self):
        # Issue 903: the AppImage tries the GPU renderer behind a marker
        # file; a window alive a second after presenting is the proof it works.
        window = mock.Mock()
        with mock.patch.object(app_module, "OpenEmuxWindow", return_value=window), mock.patch.object(
            app_module.GLib, "timeout_add"
        ) as timeout_add, mock.patch.object(app_module, "clear_renderer_probe") as clear:
            self.app._present_main_window()
            delay, callback = timeout_add.call_args[0]
            self.assertEqual(delay, OpenEmuxApplication.RENDERER_PROBE_GRACE_MS)
            self.assertFalse(callback())
        clear.assert_called_once_with(window)


@needs_display
class TheBootstrapFlowTests(_ApplicationCase):
    def setUp(self):
        super().setUp()
        self.windows = []
        window_patch = mock.patch.object(
            app_module, "FirstBootWindow", self._build_window
        )
        window_patch.start()
        self.addCleanup(window_patch.stop)
        thread_patch = mock.patch.object(app_module, "Thread")
        self.thread = thread_patch.start()
        self.addCleanup(thread_patch.stop)

    def _build_window(self, **kwargs):
        window = mock.Mock()
        window.kwargs = kwargs
        self.windows.append(window)
        return window

    def test_starting_the_flow_shows_the_progress_screen_off_the_main_thread(self):
        self.app._start_bootstrap_flow(initial_boot=True)
        self.assertTrue(self.app._bootstrap_running)
        self.windows[0].present.assert_called_once()
        self.thread.assert_called_once()

    def test_the_first_boot_window_settles_the_renderer_probe_too(self):
        # On a fresh install it is the first window drawn, so it is the one
        # that proves the renderer works (issue 903).
        with mock.patch.object(app_module.GLib, "timeout_add") as timeout_add:
            self.app._start_bootstrap_flow(initial_boot=True)
        self.assertEqual(timeout_add.call_args[0][0], OpenEmuxApplication.RENDERER_PROBE_GRACE_MS)

    def test_the_worker_runs_the_bootstrap_and_reports_back_on_the_main_loop(self):
        with mock.patch.object(
            app_module.FirstBootBootstrapper, "run", return_value={"success": True}
        ), mock.patch.object(app_module.GLib, "idle_add") as idle_add:
            self.app._start_bootstrap_flow(initial_boot=True)
            self.thread.call_args.kwargs["target"]()
        self.assertEqual(
            idle_add.call_args[0][:2],
            (self.app._finish_bootstrap_flow, {"success": True}),
        )

    def test_every_worker_event_is_handed_to_the_main_loop_too(self):
        events = []

        def _run(_bootstrapper, on_event=None):
            on_event({"type": "step_started"})
            return {"success": True}

        with mock.patch.object(
            app_module.FirstBootBootstrapper, "run", _run
        ), mock.patch.object(
            app_module.GLib, "idle_add", lambda fn, *a: events.append((fn, a))
        ):
            self.app._start_bootstrap_flow(initial_boot=True)
            self.thread.call_args.kwargs["target"]()
        self.assertEqual(events[0][0], self.app._deliver_bootstrap_event)

    def test_opening_into_big_picture_dresses_the_progress_screen(self):
        # Neither the flag nor the setting: the desktop's screen, untouched.
        self.app._start_bootstrap_flow(initial_boot=True)
        self.windows[0].add_css_class.assert_not_called()
        self.windows[0].fullscreen.assert_not_called()
        self.assertIsNone(self.app._bootstrap_css)
        # The flag: the mode's class, full screen, the mode's stylesheet.
        self.app.start_big_picture = True
        self.app._start_bootstrap_flow(initial_boot=True)
        self.windows[1].add_css_class.assert_called_once_with("big-picture")
        self.windows[1].fullscreen.assert_called_once()
        self.assertIsNotNone(self.app._bootstrap_css)
        # The flow ending drops the stylesheet: the main window installs its own.
        self.app._finish_bootstrap_flow({"success": True}, initial_boot=False)
        self.assertIsNone(self.app._bootstrap_css)
        self.windows[1].finish.assert_called_once()
        # The setting alone is enough too.
        self.app.start_big_picture = False
        self.assertFalse(self.app._wants_big_picture())
        self.config.set_big_picture_start(True)
        self.assertTrue(self.app._wants_big_picture())
        self.app._start_bootstrap_flow(initial_boot=True)
        self.windows[2].add_css_class.assert_called_once_with("big-picture")
        self.app._release_big_picture_dress()
        self.assertIsNone(self.app._bootstrap_css)
        self.app._release_big_picture_dress()  # nothing to release twice

    def test_a_retry_from_the_ui_starts_the_flow_and_records_the_request(self):
        self.assertTrue(self.app.request_bootstrap_retry_from_ui(None))
        self.assertTrue(self.config.get_bootstrap_state()["retry_requested"])

    def test_a_retry_while_one_runs_is_refused(self):
        self.app._bootstrap_running = True
        self.assertFalse(self.app.request_bootstrap_retry_from_ui(None))

    def test_an_event_reaches_the_window_it_belongs_to(self):
        window = mock.Mock()
        self.app._bootstrap_window = window
        self.assertFalse(
            self.app._deliver_bootstrap_event(window, {"type": "step_started"})
        )
        window.handle_event.assert_called_once()

    def test_an_event_for_a_window_that_is_gone_is_dropped(self):
        # The worker outlives a closed window by design; reaching through the
        # attribute afterwards took the thread down with it.
        self.app._bootstrap_window = None
        stale = mock.Mock()
        self.app._deliver_bootstrap_event(stale, {"type": "step_started"})
        stale.handle_event.assert_not_called()

    def test_finishing_closes_the_progress_screen_without_asking(self):
        window = mock.Mock()
        self.app._bootstrap_window = window
        self.app._bootstrap_running = True
        with mock.patch.object(OpenEmuxApplication, "_present_main_window"):
            self.assertFalse(
                self.app._finish_bootstrap_flow({"success": True}, initial_boot=True)
            )
        window.finish.assert_called_once()
        window.close.assert_called_once()
        self.assertIsNone(self.app._bootstrap_window)
        self.assertFalse(self.app._bootstrap_running)

    def test_an_initial_boot_opens_the_library_once_setup_is_over(self):
        with mock.patch.object(OpenEmuxApplication, "_present_main_window") as present:
            self.app._finish_bootstrap_flow({"success": True}, initial_boot=True)
        present.assert_called_once()

    def test_a_retry_reports_back_to_the_library_that_asked_for_it(self):
        window = mock.Mock()
        self.app.main_window = window
        result = {"success": False, "failed_step": "cores_download"}
        self.app._finish_bootstrap_flow(result, initial_boot=False)
        window.on_bootstrap_finished.assert_called_once_with(result)

    def test_a_rom_opened_during_a_retry_is_handed_over_when_it_ends(self):
        # do_activate returns early while the retry runs, so the file waits;
        # the retry ending must deliver it rather than leave it queued.
        window = mock.Mock()
        self.app.main_window = window
        self.app._opened_paths = ["/tmp/a.sfc"]
        self.app._finish_bootstrap_flow({"success": True}, initial_boot=False)
        window.open_files.open.assert_called_once_with(["/tmp/a.sfc"], 0)
        self.assertEqual(self.app._opened_paths, [])


@needs_display
class TheWindowsShellIdentityTests(_ApplicationCase):
    """Issue #509: every toplevel tells the Windows shell it is OpenEmux.

    ``win32_shell`` is replaced whole: what is under test is when the app
    calls it, for which window, and that it does not at all off the packaged
    Windows bundle.
    """

    launcher = Path("C:/OpenEmux/OpenEmux.exe")

    def setUp(self):
        shell = mock.patch.object(app_module, "win32_shell")
        self.shell = shell.start()
        self.addCleanup(shell.stop)
        self.shell.launcher_path.return_value = self.launcher
        self.shell.find_toplevel_hwnds.return_value = [0x10]
        super().setUp()

    def _window(self, mapped=True):
        window = mock.Mock()
        window.get_mapped.return_value = mapped
        return window

    def _connections(self, launcher):
        # Not by emitting window-added: GtkApplication's own handler for it
        # refuses a window before startup, and this application never starts.
        self.shell.launcher_path.return_value = launcher
        with mock.patch.object(OpenEmuxApplication, "connect") as connect:
            app = OpenEmuxApplication()
        return app, connect

    def test_the_packaged_bundle_watches_every_window_added(self):
        app, connect = self._connections(self.launcher)
        connect.assert_called_once_with("window-added", app._on_window_added)

    def test_without_a_launcher_no_window_is_watched(self):
        _app, connect = self._connections(None)
        connect.assert_not_called()

    def test_a_window_is_claimed_when_mapped_and_released_when_unrealized(self):
        window = mock.Mock()
        self.app._on_window_added(self.app, window)
        window.connect.assert_has_calls([
            mock.call("map", self.app._on_window_mapped),
            mock.call("unrealize", self.app._on_window_unrealized),
        ])

    def test_the_claim_waits_for_the_map_to_finish(self):
        window = self._window()
        with mock.patch.object(app_module.GLib, "idle_add") as idle_add:
            self.app._on_window_mapped(window)
        idle_add.assert_called_once_with(self.app._claim_window, window)

    def test_a_mapped_window_takes_the_new_handle(self):
        window = self._window()
        self.assertFalse(self.app._claim_window(window))
        self.shell.apply_window_identity.assert_called_once_with(
            0x10, app_module.APP_ID, self.launcher
        )

    def test_a_second_window_takes_the_handle_the_first_does_not_have(self):
        self.app._claim_window(self._window())
        self.shell.find_toplevel_hwnds.return_value = [0x10, 0x20]
        self.app._claim_window(self._window())
        self.shell.apply_window_identity.assert_called_with(
            0x20, app_module.APP_ID, self.launcher
        )

    def test_a_window_mapped_again_is_not_claimed_twice(self):
        window = self._window()
        self.app._claim_window(window)
        self.app._claim_window(window)
        self.shell.apply_window_identity.assert_called_once()

    def test_a_window_hidden_before_the_claim_ran_is_left_alone(self):
        self.app._claim_window(self._window(mapped=False))
        self.shell.find_toplevel_hwnds.assert_not_called()

    def test_no_new_handle_means_nothing_to_claim(self):
        self.shell.find_toplevel_hwnds.return_value = []
        self.app._claim_window(self._window())
        self.shell.apply_window_identity.assert_not_called()

    def test_unrealizing_a_claimed_window_clears_it(self):
        window = self._window()
        self.app._claim_window(window)
        self.app._on_window_unrealized(window)
        self.shell.clear_window_identity.assert_called_once_with(0x10)
        # And its handle is free for the next window to take.
        self.app._claim_window(self._window())
        self.assertEqual(self.shell.apply_window_identity.call_count, 2)

    def test_unrealizing_a_window_never_claimed_clears_nothing(self):
        self.app._on_window_unrealized(self._window())
        self.shell.clear_window_identity.assert_not_called()


class TheGuardedBootstrapWorkerTests(unittest.TestCase):
    """Issue #215: a crash outside the step loop left the window frozen."""

    def test_a_normal_run_passes_its_result_through(self):
        bootstrapper = mock.Mock()
        bootstrapper.run.return_value = {"success": True}
        if not HAVE_DISPLAY:
            self.skipTest("the application module needs the GTK stack")
        self.assertEqual(
            OpenEmuxApplication._run_bootstrap_guarded(bootstrapper, None),
            {"success": True},
        )

    def test_a_crash_around_the_loop_still_comes_back_shaped_like_a_failure(self):
        if not HAVE_DISPLAY:
            self.skipTest("the application module needs the GTK stack")
        bootstrapper = mock.Mock()
        bootstrapper.run.side_effect = OSError("No space left on device")
        result = OpenEmuxApplication._run_bootstrap_guarded(bootstrapper, None)
        self.assertFalse(result["success"])
        self.assertIsNone(result["failed_step"])
        self.assertIn("No space left on device", result["error"])


@needs_display
class TheFirstBootWindowTests(_ApplicationCase):
    def setUp(self):
        super().setUp()
        self.window = FirstBootWindow(application=self.app, locale="en")
        self.addCleanup(self.window.destroy)

    def test_it_opens_at_zero_percent_with_the_initial_subtitle(self):
        self.assertEqual(self.window.progress.get_text(), "0%")
        self.assertEqual(self.window.progress.get_fraction(), 0.0)
        self.assertTrue(self.window.subtitle_label.get_text())

    def test_its_labels_carry_the_big_picture_classes(self):
        # Inert on the desktop; the mode's stylesheet sizes them under the
        # "big-picture" class the application adds (issue 914).
        self.assertTrue(self.window.subtitle_label.has_css_class("bp-body"))
        self.assertTrue(self.window.status_label.has_css_class("bp-note"))
        self.assertTrue(self.window.subtitle_label.get_parent().has_css_class("bp-first-boot"))
        self.assertFalse(self.window.has_css_class("big-picture"))

    def test_a_retry_is_modal_over_the_window_that_asked_for_it(self):
        parent = Adw.ApplicationWindow(application=self.app)
        self.addCleanup(parent.destroy)
        window = FirstBootWindow(application=self.app, parent=parent)
        self.addCleanup(window.destroy)
        self.assertTrue(window.get_modal())
        self.assertIs(window.get_transient_for(), parent)

    def test_a_step_moves_the_bar_and_names_what_is_running(self):
        self.window.handle_event(
            {
                "type": "step_started",
                "label_key": "bootstrap.title",
                "index": 1,
                "total_steps": 4,
            }
        )
        self.assertEqual(self.window.progress.get_text(), "25%")

    def test_a_step_with_no_label_leaves_the_subtitle_alone(self):
        before = self.window.subtitle_label.get_text()
        self.window.handle_event(
            {"type": "step_completed", "index": 2, "total_steps": 4}
        )
        self.assertEqual(self.window.subtitle_label.get_text(), before)

    def test_a_step_reporting_its_own_progress_says_how_far_it_is(self):
        self.window.handle_event(
            {"type": "step_progress", "current": 3, "total": 9, "message": "seeding"}
        )
        self.assertEqual(self.window.status_label.get_text(), "seeding (3/9)")

    def test_a_core_download_names_the_core_and_the_tally(self):
        self.window.handle_event(
            {
                "type": "download_progress",
                "current": 2,
                "total": 30,
                "core_name": "snes9x",
            }
        )
        self.assertIn("snes9x", self.window.status_label.get_text())

    def test_a_completed_bootstrap_fills_the_bar_and_clears_the_status(self):
        self.window.handle_event({"type": "bootstrap_completed"})
        self.assertEqual(self.window.progress.get_fraction(), 1.0)
        self.assertEqual(self.window.progress.get_text(), "100%")
        self.assertEqual(self.window.status_label.get_text(), "")
        self.assertTrue(self.window._setup_finished)

    def test_a_failed_bootstrap_shows_the_error_it_ended_with(self):
        self.window.handle_event(
            {"type": "bootstrap_failed", "error": "no network"}
        )
        self.assertEqual(self.window.status_label.get_text(), "no network")
        self.assertTrue(self.window._setup_finished)

    def test_an_event_it_does_not_know_changes_nothing(self):
        before = self.window.progress.get_fraction()
        self.window.handle_event({"type": "something else"})
        self.assertEqual(self.window.progress.get_fraction(), before)


@needs_display
class ClosingTheFirstBootWindowTests(_ApplicationCase):
    """Issue #215: closing mid-download ends the app and kills the worker."""

    def setUp(self):
        super().setUp()
        self.window = FirstBootWindow(application=self.app, locale="en")
        self.addCleanup(self.window.destroy)

    def test_closing_mid_setup_asks_first_and_refuses_this_close(self):
        with mock.patch.object(Adw.AlertDialog, "present"):
            self.assertTrue(self.window._on_close_request())

    def test_closing_after_the_run_is_over_just_closes(self):
        self.window.finish()
        self.assertFalse(self.window._on_close_request())

    def test_a_confirmed_quit_is_not_asked_about_twice(self):
        self.window._close_confirmed = True
        self.assertFalse(self.window._on_close_request())

    def test_keeping_the_setup_going_leaves_the_window_up(self):
        self.window._on_close_response(None, "keep")
        self.assertFalse(self.window._close_confirmed)

    def test_quitting_anyway_closes_the_window_for_good(self):
        with mock.patch.object(self.window, "close") as close:
            self.window._on_close_response(None, "quit")
        self.assertTrue(self.window._close_confirmed)
        close.assert_called_once()



@needs_display
class ThePortableImportOfferTests(_ApplicationCase):
    """The first start of a portable folder with a profile to import (issue #768)."""

    def setUp(self):
        super().setUp()
        housekeeping = mock.patch.object(app_module, "run_startup_housekeeping")
        housekeeping.start()
        self.addCleanup(housekeeping.stop)

    def test_the_offer_comes_before_the_first_boot(self):
        with mock.patch.object(app_module, "should_offer_on_first_start", return_value=True), \
                mock.patch.object(OpenEmuxApplication, "_offer_portable_import") as offer, \
                mock.patch.object(OpenEmuxApplication, "_continue_startup") as cont:
            self.app.do_activate()
        offer.assert_called_once()
        cont.assert_not_called()

    def test_the_offer_window_counts_as_the_bootstrap_one(self):
        with mock.patch("openemux.ui.portable_import_dialog.run_first_start_offer") as run:
            self.app._offer_portable_import()
        window = self.app._bootstrap_window
        self.addCleanup(window.destroy)
        self.assertIsInstance(window, FirstBootWindow)
        self.assertTrue(self.app._bootstrap_running)
        on_finished = run.call_args.args[2]
        with mock.patch.object(OpenEmuxApplication, "_finish_portable_import_offer") as finish:
            on_finished("declined")
        finish.assert_called_once_with("declined", window)

    def finish(self, outcome):
        window = mock.Mock()
        with mock.patch.object(OpenEmuxApplication, "_continue_startup") as cont, \
                mock.patch.object(OpenEmuxApplication, "_swap_portable_import_in") as swap:
            self.app._bootstrap_running = True
            self.app._finish_portable_import_offer(outcome, window)
        cont.assert_called_once()
        window.finish.assert_called_once()
        window.destroy.assert_called_once()
        self.assertFalse(self.app._bootstrap_running)
        self.assertIsNone(self.app._bootstrap_window)
        return swap

    def test_declining_is_remembered(self):
        swap = self.finish("declined")
        swap.assert_not_called()
        self.assertTrue(self.config.get_portable_import_dismissed())

    def test_an_import_is_swapped_in(self):
        self.finish("imported").assert_called_once()
        self.assertFalse(self.config.get_portable_import_dismissed())

    def test_a_failure_goes_on_and_asks_again_next_time(self):
        self.finish("failed").assert_not_called()
        self.assertFalse(self.config.get_portable_import_dismissed())

    def swap(self, **apply):
        order = []
        with mock.patch.object(app_module, "apply_pending_import", **apply) as swap_in, \
                mock.patch.object(app_module, "close_startup_log") as close, \
                mock.patch.object(app_module, "configure_startup_logging") as configure, \
                mock.patch.object(app_module, "append_startup_error") as record, \
                mock.patch("openemux.ui.theming.apply_theme") as theme:
            close.side_effect = lambda: order.append("close")
            configure.side_effect = lambda: order.append("configure")
            effect = swap_in.side_effect

            def apply_once():
                order.append("apply")
                if effect is not None:
                    raise effect
                return swap_in.return_value

            swap_in.side_effect = apply_once
            self.app._swap_portable_import_in()
        # The log lets go of the folder before the swap, and comes back after.
        self.assertEqual(order, ["close", "apply", "configure"])
        theme.assert_called_once()
        self.assertTrue(self.config.get_portable_import_dismissed())
        return record

    def test_the_swap_closes_the_log_around_it_and_reloads_the_config(self):
        self.swap(return_value="applied").assert_not_called()

    def test_a_swap_that_raises_is_recorded_and_not_fatal(self):
        self.swap(side_effect=RuntimeError("boom")).assert_called_once()




@needs_display
class OpeningFilesTests(_ApplicationCase):
    """``do_open``: a ROM from the file manager or the command line."""

    def test_files_are_kept_and_activation_runs_as_for_a_start(self):
        from gi.repository import Gio

        files = [Gio.File.new_for_path("/tmp/a.sfc"),
                 Gio.File.new_for_uri("https://example.invalid/b.sfc")]
        with mock.patch.object(self.app, "activate") as activate:
            self.app.do_open(files, len(files), "")
        activate.assert_called_once()
        self.assertEqual(self.app._opened_paths, [Gio.File.new_for_path("/tmp/a.sfc").get_path()])
        self.assertEqual(self.app._opened_unreadable, 1)

    def test_the_first_window_takes_the_files_once_it_is_up(self):
        self.app._opened_paths = ["/tmp/a.sfc"]
        self.app._opened_unreadable = 1
        window = mock.Mock()
        with mock.patch.object(app_module, "OpenEmuxWindow", return_value=window):
            self.app._present_main_window()
        window.open_files.open.assert_called_once_with(["/tmp/a.sfc"], 1)
        self.assertEqual((self.app._opened_paths, self.app._opened_unreadable), ([], 0))

    def test_a_window_already_up_takes_them_too(self):
        window = mock.Mock()
        self.app.main_window = window
        self.app._opened_paths = ["/tmp/a.sfc"]
        self.app._present_main_window()
        window.open_files.open.assert_called_once_with(["/tmp/a.sfc"], 0)

    def test_a_file_opened_while_a_game_runs_does_not_raise_the_library(self):
        window = mock.Mock()
        window.runtime_manager.is_running.return_value = True
        self.app.main_window = window
        self.app._opened_paths = ["/tmp/a.sfc"]
        self.app._present_main_window()
        window.present.assert_not_called()
        window.open_files.open.assert_called_once_with(["/tmp/a.sfc"], 0)

    def test_a_plain_activation_while_a_game_runs_still_raises_it(self):
        window = mock.Mock()
        window.runtime_manager.is_running.return_value = True
        self.app.main_window = window
        self.app._present_main_window()
        window.present.assert_called_once()

    def test_a_plain_start_hands_over_nothing(self):
        window = mock.Mock()
        self.app.main_window = window
        self.app._present_main_window()
        window.open_files.open.assert_not_called()


if __name__ == "__main__":
    unittest.main()
