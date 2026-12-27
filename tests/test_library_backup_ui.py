"""Backing up and restoring from Settings, in both layouts (issue 1461)."""

import unittest
import zipfile
from pathlib import Path
from unittest import mock

from tests.bigpicture_harness import BigPictureCase
from tests.gtk_display import needs_display
from tests.window_harness import WindowCase

try:
    from gi.repository import Adw, GLib

    from openemux.core import library_backup as core
    from openemux.core import library_restore
    from openemux.ui import library_backup as flow_module
    from openemux.ui.library_restore_dialog import RestorePreviewDialog
    from openemux.ui.preferences import OpenEmuxPreferences
except ImportError:  # pragma: no cover - only without the GTK stack
    pass


class FlowCase:
    """The dialogs answered by the test, the pickers replaced by a mock."""

    def set_up_flow(self):
        self.flow = self.win.library_backup
        self.addCleanup(self.flow.stop)
        self.asked = []
        present = mock.patch.object(Adw.AlertDialog, "present", lambda dialog, _parent: self.asked.append(dialog))
        present.start()
        self.addCleanup(present.stop)
        self.previews = []
        real = RestorePreviewDialog.present

        def preview(dialog, parent):
            self.previews.append(dialog)
            real(dialog, parent)

        shown = mock.patch.object(RestorePreviewDialog, "present", preview)
        shown.start()
        self.addCleanup(shown.stop)
        picker = mock.patch.object(flow_module.Gtk, "FileDialog")
        self.picker = picker.start().return_value
        self.addCleanup(picker.stop)

    def wait(self):
        self.assertTrue(self.pump_until(lambda: not self.flow.busy))
        self.pump()

    def answer(self, response="confirm"):
        dialog = self.asked.pop()
        dialog.emit("response", response)
        self.pump()
        return dialog

    @staticmethod
    def picked(path):
        chosen = mock.Mock()
        chosen.get_path.return_value = path
        dialog = mock.Mock()
        dialog.select_folder_finish.return_value = dialog.open_finish.return_value = chosen
        return dialog

    @staticmethod
    def dismissed():
        dialog = mock.Mock()
        dialog.select_folder_finish.side_effect = dialog.open_finish.side_effect = GLib.Error("dismissed")
        return dialog

    def back_up(self):
        self.flow.back_up()
        self.wait()
        self.answer()
        on_chosen = self.picker.select_folder.call_args.args[2]
        usb = self.tmp / "usb"
        usb.mkdir(exist_ok=True)
        on_chosen(self.picked(str(usb)), None)
        self.wait()
        return max(usb.iterdir())

    def choose_backup(self, path):
        self.flow.restore()
        self.picker.open.call_args.args[2](self.picked(str(path)), None)
        self.wait()

    def restart(self):
        return library_restore.apply_pending(self.config)


@needs_display
class DesktopFlowTests(FlowCase, WindowCase):
    def setUp(self):
        super().setUp()
        self.set_up_flow()

    def test_a_backup_says_what_it_holds_then_asks_where(self):
        cover = self.home.console_dir("SFC") / "covers" / "Chrono Trigger.png"
        cover.parent.mkdir(exist_ok=True)
        cover.write_bytes(b"cover")
        self.flow.back_up()
        self.assertTrue(self.flow.busy)
        self.wait()
        self.picker.select_folder.assert_not_called()
        body = self.asked[-1].get_body()
        self.assertIn(self.said("library_backup.count.games", count=3), body)
        self.assertIn(self.said("library_backup.count.art", count=1), body)
        self.assertIn(self.said("library_backup.backup.left_out"), body)
        self.answer("cancel")
        self.picker.select_folder.assert_not_called()
        archive = self.back_up()
        with zipfile.ZipFile(archive) as opened:
            self.assertIn("roms/SFC/covers/Chrono Trigger.png", opened.namelist())
        self.assertIn(archive.name, self.toasts[-1])
        self.assertEqual(len(self.win.tasks), 0)

    def test_a_dismissed_picker_starts_nothing(self):
        self.flow._choose_folder(None)
        self.flow.restore()
        for call in (self.picker.select_folder, self.picker.open):
            on_chosen = call.call_args.args[2]
            on_chosen(self.dismissed(), None)
            on_chosen(self.picked(""), None)
        self.assertFalse(self.flow.busy)

    def test_a_restore_shows_what_it_does_and_waits_for_the_restart(self):
        rom = self.rom("SFC", 0)
        self.win.playlist_manager.toggle_favorite(rom)
        archive = self.back_up()
        Path(rom["path"]).unlink()
        self.win.playlist_manager.toggle_favorite(rom)
        kept = Path(self.rom("FC", 0)["path"])
        kept.write_bytes(b"another dump of another size")
        added = Path(rom["path"]).with_name("Added since.sfc")
        added.write_bytes(b"added since")
        self.win.play_history.record_play_time(str(added), 60)
        self.choose_backup(archive)
        preview = self.previews.pop()
        body = preview.counts_label.get_label()
        # One game here is not in the backup: that is said before "Replace".
        for line in ("kept", "left_out", "cleared"):
            self.assertIn(self.said(f"library_backup.count.{line}", count=1), body)
        self.assertNotIn("{", body)
        preview.confirm_button.emit("clicked")
        self.wait()
        self.assertIn(self.said("library_backup.toast.restore_ready"), self.toasts)
        self.assertTrue(self.flow.has_pending())
        self.assertFalse(Path(rom["path"]).exists())
        result = self.restart()
        self.assertIsNone(result["error"])
        self.assertTrue(Path(rom["path"]).exists())
        self.assertEqual(kept.read_bytes(), b"another dump of another size")

    def test_refusing_the_question_changes_nothing(self):
        archive = self.back_up()
        self.choose_backup(archive)
        self.previews.pop().close()
        self.pump()
        self.assertFalse(self.flow.busy or self.flow.has_pending())

    def test_a_file_that_is_no_backup_is_refused_in_words(self):
        odd = self.tmp / "odd.zip"
        with zipfile.ZipFile(odd, "w") as archive:
            archive.writestr("readme.txt", "x")
        self.choose_backup(odd)
        self.assertIn(self.said("library_backup.reason.not_a_backup"), self.asked[-1].get_body())
        self.assertIn(self.said("library_backup.error.unchanged"), self.asked[-1].get_body())

    def test_every_reason_has_words_of_its_own(self):
        reasons = [value for name, value in vars(core).items() if name.startswith("REASON_")]
        for reason in reasons:
            self.flow._show_error("library_backup.error.backup", core.BackupError(reason, "disk on fire", 10**9, 10**6))
            body = self.asked.pop().get_body()
            self.assertNotIn("library_backup.", body)
            if reason == core.REASON_FAILED:
                self.assertIn("disk on fire", body)

    def test_the_banner_counts_bytes_and_stops(self):
        plan = core.plan_backup(self.config.get_roms_path())
        going = []

        def slow(_plan, _folder, _config, _index, progress, cancelled):
            progress(1_000_000, 4_000_000)
            progress(1_000_001, 4_000_000)
            going.append(True)
            while not cancelled():
                GLib.usleep(1000)
            raise core.JobCancelled()

        with mock.patch.object(core, "write_backup", slow):
            self.flow._write(plan, str(self.tmp))
            wanted = self.said("library_backup.task.backup", done=GLib.format_size(10**6), total=GLib.format_size(4 * 10**6))
            self.assertTrue(self.pump_until(lambda: self.win.banner.get_title() == wanted))
            self.flow.back_up()
            self.assertIn(self.said("folders.blocked.backup"), self.toasts)
            self.win.tasks.cancel(self.win.tasks.current_task()["id"])
            self.wait()
        self.assertEqual((self.asked, len(self.win.tasks)), ([], 0))

    def test_nothing_starts_while_another_job_moves_files(self):
        with mock.patch.object(self.win.folder_actions, "blocker", return_value="folders.blocked.import"):
            self.flow.back_up()
            self.flow.restore()
            self.flow._write(None, "/x")
            self.flow._check("/x")
            self.flow._stage(None, None)
            self.flow.undo()
            self.answer()
        self.assertFalse(self.flow.busy)
        self.picker.open.assert_not_called()
        self.assertEqual(self.toasts, [self.said("folders.blocked.import")] * 6)

    def test_an_unexpected_error_still_ends_the_task(self):
        with mock.patch.object(core, "plan_backup", side_effect=RuntimeError("odd")):
            self.flow.back_up()
            self.wait()
        self.assertIn("odd", self.asked[-1].get_body())
        self.assertEqual(len(self.win.tasks), 0)

    def test_files_that_could_not_be_read_are_named(self):
        paths = [f"/roms/SFC/{number}.sfc" for number in range(7)]
        self.flow._backed_up({"path": "/usb/a.zip", "games": 1, "bytes": 5, "unreadable": paths})
        body = self.asked[-1].get_body()
        self.assertIn("4.sfc\n…", body)
        self.assertNotIn("5.sfc", body)

    def test_how_the_start_went(self):
        base = {"action": "restore", "error": None, "games": 3, "waiting": 0}
        self.flow.report(None)
        self.flow.report(base)
        self.flow.report({**base, "waiting": 2})
        self.flow.report({"action": "undo", "error": None})
        self.flow.report({**base, "mode": "merge"})
        self.flow.report({**base, "mode": "merge", "waiting": 2})
        self.assertEqual(self.toasts, [
            self.said("library_backup.toast.restored", count=3),
            self.said("library_backup.toast.restored_waiting", count=3, waiting=2),
            self.said("library_backup.toast.undone"),
            self.said("library_backup.toast.merged", count=3),
            self.said("library_backup.toast.merged_waiting", count=3, waiting=2),
        ])
        self.flow.report({**base, "error": "read-only disk"})
        self.assertIn("read-only disk", self.asked[-1].get_body())

    def test_closing_the_app_stops_the_worker(self):
        with mock.patch.object(core, "plan_backup") as plan:
            def wait_for_stop(_roms, cancelled):
                while not cancelled():
                    GLib.usleep(1000)
                raise core.JobCancelled()

            plan.side_effect = wait_for_stop
            self.flow.back_up()
            thread = self.flow._thread
            self.flow.stop()
            self.assertFalse(thread.is_alive())
            self.wait()
        self.flow.stop()

    def test_the_rows_in_settings(self):
        prefs = self.win._open_preferences(page="system")
        rows = prefs._library_backup_rows
        shown = lambda: [name for name, row in rows.items() if row.get_visible()]  # noqa: E731
        self.assertIsInstance(prefs, OpenEmuxPreferences)
        self.assertEqual(shown(), ["backup", "restore"])
        rows["restore"].emit("activated")
        self.picker.open.assert_called_once()
        with mock.patch.object(prefs, "close") as close:
            archive = self.back_up()
            close.assert_called()
        self.choose_backup(archive)
        self.previews.pop().confirm_button.emit("clicked")
        self.wait()
        self.assertEqual(shown(), ["backup", "restore", "cancel"])
        rows["cancel"].emit("activated")
        self.assertEqual(shown(), ["backup", "restore"])
        self.assertIn(self.said("library_backup.toast.cancelled"), self.toasts)

        self.choose_backup(archive)
        self.previews.pop().confirm_button.emit("clicked")
        self.wait()
        self.restart()
        prefs._sync_library_backup_rows()
        self.assertEqual(shown(), ["backup", "restore", "undo"])
        with mock.patch.object(flow_module.library_restore, "stage_undo", side_effect=core.BackupError(core.REASON_FAILED, "full")):
            rows["undo"].emit("activated")
            self.answer()
        self.assertIn("full", self.asked.pop().get_body())
        rows["undo"].emit("activated")
        self.assertEqual(self.asked[-1].get_heading(), self.said("library_backup.undo.heading"))
        self.answer()
        self.assertIn(self.said("library_backup.toast.undo_ready"), self.toasts)
        self.assertEqual(shown(), ["backup", "restore", "cancel"])
        self.flow.undo()
        self.answer()
        self.assertTrue(self.flow.has_pending())
        self.flow.cancel_pending()
        self.assertFalse(self.flow.has_pending())
        self.assertTrue(self.flow.can_undo())


@needs_display
class WaitingGamesAreFoundByAScanTests(WindowCase):
    def scan(self):
        relink = self.win.relink
        known = relink.known_paths()
        self.win.playlist_manager.scan_and_rebuild_all_playlists()
        return relink.apply(relink.plan(known))

    def test_the_data_goes_to_the_game_that_arrives(self):
        missing = str(self.home.console_dir("SFC") / "Later.sfc")
        new = self.home.console_dir("SFC") / "Renamed.sfc"
        new.write_bytes(b"the late game")
        from openemux.core import game_relink

        contents = game_relink.fingerprint(new)
        new.unlink()
        self.config.waiting_games.replace(
            {missing: {"console": "SFC", "size": contents.size, "quick": contents.quick}}
        )
        self.win.play_history.record_play_time(missing, 60)
        self.win.playlist_manager.toggle_favorite({"path": missing, "name": "Later", "console": "SFC"})
        self.scan()
        self.assertTrue(self.win.playlist_manager.is_favorite(missing))
        new.write_bytes(b"the late game")
        self.assertEqual(self.scan(), 1)
        self.assertEqual(self.win.play_history.play_seconds(new), 60)
        self.assertTrue(self.win.playlist_manager.is_favorite(str(new)))
        self.assertEqual(self.config.waiting_games.paths(), [])

    def test_another_game_at_the_expected_path_gets_nothing(self):
        path = self.home.console_dir("SFC") / "Later.sfc"
        path.write_bytes(b"another game")
        self.config.waiting_games.replace({str(path): {"console": "SFC", "size": 5, "quick": "x"}})
        self.win.play_history.record_play_time(str(path), 60)
        self.win.playlist_manager.toggle_favorite({"path": str(path), "name": "Later", "console": "SFC"})
        self.assertEqual(self.scan(), 0)
        free = str(path.with_name("Later (2).sfc"))
        self.assertEqual(self.config.waiting_games.paths(), [free])
        for game, seconds in ((str(path), 0), (free, 60)):
            self.assertEqual(self.win.play_history.play_seconds(game), seconds)
            self.assertEqual(self.win.playlist_manager.is_favorite(game), bool(seconds))

    def test_deleting_a_waiting_game_forgets_it(self):
        missing = str(self.home.console_dir("SFC") / "Later.sfc")
        self.config.waiting_games.replace({missing: {"console": "SFC", "size": 1, "quick": "x"}})
        self.win.game_data.forget("SFC", missing)
        self.assertEqual(self.config.waiting_games.paths(), [])


@needs_display
class BigPictureFlowTests(FlowCase, BigPictureCase):
    def setUp(self):
        super().setUp()
        self.set_up_flow()

    def test_the_same_rows_and_the_same_flow(self):
        page = self.shell.open_settings("system")
        self.pump()
        rows = page.sections["system"].rows
        shown = lambda: [name for name in rows if name.startswith("library_") and rows[name].get_visible()]  # noqa: E731
        self.assertEqual(shown(), ["library_backup", "library_restore"])
        rows["library_backup"].emit("clicked")
        self.wait()
        self.assertTrue(self.asked[-1].has_css_class("bp-dialog"))
        self.assertIn(self.said("library_backup.task.checking"), self.toasts)
        # The pad's own browser: the system's picker needs a mouse.
        self.answer()
        browser = self.visible_page()
        # Not in the ROM folder, which is no place for a backup.
        self.assertEqual(browser.folder, Path.home())
        usb = self.tmp / "usb"
        usb.mkdir()
        browser.load(usb)
        hints = lambda: [text for _glyph, text in browser.hints(mock.MagicMock(), self.win.t)]  # noqa: E731
        self.assertIn(self.said("library_backup.browse.folder"), hints())
        self.assertTrue(browser.on_pad_action("favorite"))
        self.wait()
        archive, = usb.iterdir()
        rows["library_restore"].emit("clicked")
        browser.load(usb)
        self.assertIn(self.said("library_backup.browse.files"), hints())
        self.assertFalse(browser.on_pad_action("context"))
        browser.rows[0].emit("clicked")
        self.wait()
        self.picker.select_folder.assert_not_called()
        self.picker.open.assert_not_called()
        # Replace or Merge on a page of its own, then the counts.
        chooser = self.visible_page()
        self.assertEqual([row.option_id for row in chooser.rows], ["replace", "merge"])
        chooser.rows[0].emit("clicked")
        self.pump()
        self.answer()
        self.wait()
        rows = page.sections["system"].rows  # built again on the way back
        self.assertEqual(shown(), ["library_backup", "library_restore", "library_cancel"])
        rows["library_cancel"].emit("clicked")
        self.assertEqual(shown(), ["library_backup", "library_restore"])
        rows["library_undo"].emit("clicked")
        self.answer("cancel")

    def test_the_banner_has_a_bar_and_no_raw_bytes(self):
        from openemux.ui.bigpicture.banners import TaskBanners

        task = self.win.tasks.begin("library_backup", "Backing up: 1 GB of 2 GB", counted=False)
        self.addCleanup(self.win.tasks.finish, task)
        self.win.tasks.update(task, 10**9, 2 * 10**9)
        self.assertEqual(self.win.banner.get_title(), "Backing up: 1 GB of 2 GB")
        banners = TaskBanners(self.shell)
        with mock.patch.object(banners.task, "show") as show:
            banners.sync()
        self.assertEqual(show.call_args.args, ("Backing up: 1 GB of 2 GB", None, 0.5))


if __name__ == "__main__":
    unittest.main()
