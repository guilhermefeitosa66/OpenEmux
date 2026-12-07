"""A ROM double-clicked in the file manager (ui/open_files.py).

Opening a file adds it to the library and offers "Play"; nothing starts on
its own. The import itself never runs here: `import_roms_async` is replaced,
and the summary it would have produced is handed to the import flow directly,
as tests/test_import_flow.py does.
"""

import unittest
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.window_harness import WindowCase

if HAVE_DISPLAY:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")

    from openemux.ui import import_flow as import_module
    from openemux.ui.open_files import PLAY_TOAST_TIMEOUT


def _summary(imported=(), skipped=()):
    return {"imported": list(imported), "skipped": list(skipped),
            "unknown": [], "errors": [], "extracted": []}


class _OpenCase(WindowCase):
    def setUp(self):
        super().setUp()
        self.flow = self.win.open_files
        # The harness keeps only toast titles; "Play" is on the toast itself.
        self.toast_objects = []

        def _keep(toast):
            self.toast_objects.append(toast)
            self.toasts.append(toast.get_title())

        patcher = mock.patch.object(self.win.toast_overlay, "add_toast", _keep)
        patcher.start()
        self.addCleanup(patcher.stop)
        import_patch = mock.patch.object(import_module, "import_roms_async")
        self.import_async = import_patch.start()
        self.addCleanup(import_patch.stop)
        rescan_patch = mock.patch.object(self.win, "_rescan_all_consoles")
        self.rescan = rescan_patch.start()
        self.addCleanup(rescan_patch.stop)
        sync_patch = mock.patch.object(self.win, "_start_post_import_artwork_sync")
        sync_patch.start()
        self.addCleanup(sync_patch.stop)
        launch_patch = mock.patch.object(self.win.game, "launch")
        self.launch = launch_patch.start()
        self.addCleanup(launch_patch.stop)
        # Start somewhere else, so showing the game is a visible move.
        self.win.sidebar.select("FC")

    def outside(self, name="Earthbound.sfc"):
        path = self.tmp / "Downloads" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"rom")
        return path

    def finish_import(self, summary):
        task_id = self.win.tasks.begin("import", "importing")
        return self.win.imports._on_done_ui(task_id, summary)

    def play_toast(self):
        return self.toast_objects[-1]


@needs_display
class OpeningARomTheLibraryHasTests(_OpenCase):
    def test_it_is_not_copied_and_play_is_offered(self):
        path = self.home.console_dir("SFC") / "Chrono Trigger.sfc"
        self.flow.open([str(path)])
        self.import_async.assert_not_called()
        toast = self.play_toast()
        self.assertEqual(toast.get_title(), self.said("open.in_library", name="Chrono Trigger"))
        self.assertEqual(toast.get_button_label(), self.said("open.play"))
        self.assertEqual(toast.get_timeout(), PLAY_TOAST_TIMEOUT)
        self.launch.assert_not_called()

    def test_play_launches_it(self):
        path = self.home.console_dir("SFC") / "Chrono Trigger.sfc"
        self.flow.open([str(path)])
        self.play_toast().emit("button-clicked")
        self.launch.assert_called_once()
        self.assertEqual(self.launch.call_args.args[0]["path"], str(path))

    def test_the_library_opens_on_its_console(self):
        path = self.home.console_dir("SFC") / "Chrono Trigger.sfc"
        self.flow.open([str(path)])
        self.assertEqual(self.win.current_console, "SFC")

    def test_a_file_in_the_rom_folder_the_index_does_not_know_is_imported(self):
        path = self.home.console_dir("SFC") / "Chrono Trigger.sfc"
        with mock.patch.object(self.win.playlist_manager, "entries_for_paths", return_value=[]):
            self.flow.open([str(path)])
        self.import_async.assert_called_once()


@needs_display
class OpeningANewRomTests(_OpenCase):
    def test_it_is_imported_by_detection_with_the_users_mode(self):
        path = self.outside()
        self.flow.open([str(path)])
        kwargs = self.import_async.call_args.kwargs
        self.assertEqual(kwargs["paths"], [str(path)])
        self.assertEqual(kwargs["mode"], self.config.get_import_mode())
        # Detection: no "which console?" question, though FC's page is showing.
        self.assertIsNone(kwargs["forced_console"])

    def test_once_added_play_is_offered_instead_of_the_import_toast(self):
        self.flow.open([str(self.outside())])
        landed = self.home.add_rom("SFC", "Earthbound.sfc")
        self.assertFalse(self.finish_import(_summary(imported=[str(landed)])))
        self.assertEqual(self.toasts, [self.said("open.added", name="Earthbound")])
        self.assertEqual(self.play_toast().get_button_label(), self.said("open.play"))
        self.rescan.assert_called_once_with(show_toast=False)
        self.assertEqual(self.win.current_console, "SFC")
        self.launch.assert_not_called()

    def test_a_copy_the_library_already_had_is_offered_as_in_the_library(self):
        self.flow.open([str(self.outside("Chrono Trigger.sfc"))])
        landed = self.home.console_dir("SFC") / "Chrono Trigger.sfc"
        self.finish_import(_summary(skipped=[str(landed)]))
        self.assertEqual(self.toasts, [self.said("open.in_library", name="Chrono Trigger")])

    def test_an_archive_that_became_several_files_gets_the_import_toast(self):
        self.flow.open([str(self.outside())])
        first = self.home.add_rom("SFC", "Disc 1.sfc")
        second = self.home.add_rom("SFC", "Disc 2.sfc")
        self.finish_import(_summary(imported=[str(first), str(second)]))
        self.assertEqual(self.toasts, [self.said("import.done", imported=2, skipped=0)])

    def test_an_import_whose_file_is_not_a_game_gets_the_import_toast(self):
        self.flow.open([str(self.outside())])
        self.finish_import(_summary(imported=[str(self.tmp / "gone.sfc")]))
        self.assertEqual(self.toasts, [self.said("import.done", imported=1, skipped=0)])

    def test_the_game_is_shown_only_after_the_rescan_refreshed_the_library(self):
        self.win._scan_running = True
        self.flow.open([str(self.outside())])
        landed = self.home.add_rom("SFC", "Earthbound.sfc")
        self.finish_import(_summary(imported=[str(landed)]))
        self.assertEqual(self.win.current_console, "FC")
        self.win._scan_running = False
        self.win._drain_after_rescan()
        self.assertEqual(self.win.current_console, "SFC")


@needs_display
class OpeningSeveralFilesTests(_OpenCase):
    def test_they_are_imported_together_without_a_play_offer(self):
        first, second = self.outside("a.sfc"), self.outside("b.nes")
        self.flow.open([str(first), str(second)])
        self.assertEqual(self.import_async.call_args.kwargs["paths"], [str(first), str(second)])
        self.assertIsNone(self.win.imports._finish_hook)

    def test_the_files_no_console_plays_are_left_out(self):
        rom, note = self.outside("a.sfc"), self.outside("notes.txt")
        self.flow.open([str(rom), str(note)])
        self.assertEqual(self.import_async.call_args.kwargs["paths"], [str(rom)])

    def test_a_folder_is_an_ordinary_import(self):
        folder = self.outside().parent
        self.flow.open([str(folder)])
        self.assertEqual(self.import_async.call_args.kwargs["paths"], [str(folder)])
        self.assertIsNone(self.win.imports._finish_hook)


@needs_display
class RefusingWhatCannotBeOpenedTests(_OpenCase):
    def test_a_file_no_console_plays_is_refused_by_name(self):
        self.flow.open([str(self.outside("report.pdf"))])
        self.assertEqual(self.toasts, [self.said("open.unsupported", name="report.pdf")])
        self.import_async.assert_not_called()

    def test_several_such_files_are_refused_together(self):
        self.flow.open([str(self.outside("a.pdf")), str(self.outside("b.txt"))])
        self.assertEqual(self.toasts, [self.said("open.unsupported_many", count=2)])

    def test_a_file_with_no_local_path_is_refused(self):
        self.flow.open([], unreadable=1)
        self.assertEqual(self.toasts, [self.said("open.not_local")])


@needs_display
class ShowingTheGameTests(_OpenCase):
    def rom(self, console="SFC", index=0):
        return self.win.playlist_manager.load_playlist(console)[index]

    def test_the_card_takes_the_focus(self):
        rom = self.rom()
        grid = mock.Mock()
        grid.remember_path.return_value = True
        with mock.patch.object(self.win.pages, "grid_for", return_value=grid):
            self.assertFalse(self.flow._focus(rom))
        grid.remember_path.assert_called_once_with(rom["path"])
        grid.focus_restore.assert_called_once()

    def test_a_card_the_page_does_not_show_is_left_alone(self):
        grid = mock.Mock()
        grid.remember_path.return_value = False
        with mock.patch.object(self.win.pages, "grid_for", return_value=grid):
            self.flow._focus(self.rom())
        grid.focus_restore.assert_not_called()

    def test_a_page_with_no_grid_is_left_alone(self):
        with mock.patch.object(self.win.pages, "grid_for", return_value=None):
            self.assertFalse(self.flow._focus(self.rom()))

    def test_a_console_with_no_sidebar_row_shows_nothing(self):
        with mock.patch.object(self.win.sidebar, "select", return_value=False), \
                mock.patch.object(self.win.pages, "ensure_loaded") as ensure:
            self.flow._show(self.rom())
        ensure.assert_not_called()

    def test_big_picture_opens_its_own_library_page(self):
        shell = mock.Mock()
        with mock.patch.object(self.win, "_big_picture", True), \
                mock.patch.object(self.win, "big_picture_shell", shell), \
                mock.patch.object(self.win.pages, "ensure_loaded"):
            self.flow._show(self.rom())
        shell.open_library.assert_called_once_with("SFC")


@needs_display
class RunningAfterTheRescanTests(WindowCase):
    def test_with_no_scan_the_step_runs_at_once(self):
        step = mock.Mock()
        self.win.run_after_rescan(step)
        step.assert_called_once()

    def test_a_running_scan_holds_the_step_until_its_refresh(self):
        step = mock.Mock()
        self.win._scan_running = True
        self.win.run_after_rescan(step)
        step.assert_not_called()
        self.win._on_rescan_all_done_ui(
            "task", {"total_consoles": 2, "total_roms": 3, "failed": {}}, False, None
        )
        step.assert_called_once()

    def test_a_single_console_scan_releases_it_too(self):
        step = mock.Mock()
        self.win._scan_running = True
        self.win.run_after_rescan(step)
        self.win._on_rescan_single_done_ui("task", {"console": "SFC", "roms": 2}, False, "SFC")
        step.assert_called_once()

    def test_a_queued_scan_holds_it_for_the_refresh_after_that(self):
        step = mock.Mock()
        self.win._rescan_pending = {"console": None, "show_toast": False}
        self.win.run_after_rescan(step)
        self.win._drain_after_rescan()
        step.assert_not_called()
        self.win._rescan_pending = None
        self.win._drain_after_rescan()
        step.assert_called_once()

    def test_a_failing_step_does_not_drop_the_ones_after_it(self):
        broken = mock.Mock(side_effect=RuntimeError("boom"))
        after = mock.Mock()
        self.win._after_rescan = [broken, after]
        with self.assertLogs("openemux.ui.window", level="ERROR"):
            self.win._drain_after_rescan()
        after.assert_called_once()
        self.assertEqual(self.win._after_rescan, [])


if __name__ == "__main__":
    unittest.main()
