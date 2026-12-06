"""The Cheats dialog and its row in Game details (issue 1042), on the real window."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.window_harness import WindowCase

if HAVE_DISPLAY:
    from gi.repository import Adw, GLib, Gtk

    from openemux.core import cheats
    from openemux.core.cheats import make_cheat
    from openemux.ui import cheats_dialog as dialog_module
    from openemux.ui.cheats_dialog import CheatEditDialog, CheatsDialog, cht_filters, summary
    from openemux.ui.game_details import GameDetailsDialog


class _CheatsCase(WindowCase):
    def setUp(self):
        super().setUp()
        self.rom = self.rom()
        self.store = self.win.config_manager.cheats
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def dialog(self):
        dialog = CheatsDialog(self.win, self.rom)
        self.addCleanup(dialog.force_close)
        return dialog

    def editor(self, dialog, index=None):
        with mock.patch.object(CheatEditDialog, "present"):
            editor = dialog.open_editor(index)
        self.addCleanup(editor.force_close)
        return editor

    def names(self):
        return [cheat["name"] for cheat in self.store.get(self.rom["path"])]

    def caught_toasts(self, dialog):
        shown = []
        mock.patch.object(dialog.toasts, "add_toast", lambda toast: shown.append(toast.get_title())).start()
        self.addCleanup(mock.patch.stopall)
        return shown


@needs_display
class TheListTests(_CheatsCase):
    def test_a_game_without_cheats_shows_the_empty_page(self):
        dialog = self.dialog()
        self.assertEqual(dialog.stack.get_visible_child_name(), "empty")
        self.assertFalse(dialog.export_action.get_enabled())
        self.assertFalse(dialog.banner.get_revealed())

    def test_cheats_are_listed_in_order_with_their_switch(self):
        self.store.set(self.rom["path"], [make_cheat("A & B", "1+2"), make_cheat("C", "3", False)])
        dialog = self.dialog()
        self.assertEqual(dialog.stack.get_visible_child_name(), "list")
        self.assertEqual(len(dialog.rows), 2)
        self.assertEqual(dialog.rows[0].get_subtitle(), "1 + 2")
        self.assertEqual(dialog.rows[0].get_title(), "A &amp; B")
        self.assertTrue(dialog.rows[0].switch.get_active())
        self.assertFalse(dialog.rows[1].switch.get_active())
        self.assertFalse(dialog.rows[0].actions["up"].get_enabled())
        self.assertFalse(dialog.rows[1].actions["down"].get_enabled())
        self.assertTrue(dialog.export_action.get_enabled())

    def test_the_switch_saves_at_once(self):
        self.store.set(self.rom["path"], [make_cheat("A", "1")])
        dialog = self.dialog()
        dialog.rows[0].switch.set_active(False)
        self.assertEqual(self.store.counts(self.rom["path"]), (1, 0))
        dialog.set_enabled(0, False)  # the same value again: nothing to do
        dialog.set_enabled(5, True)  # a row that is gone
        self.assertEqual(self.store.counts(self.rom["path"]), (1, 0))

    def test_rows_move_and_are_deleted(self):
        self.store.set(self.rom["path"], [make_cheat("A", "1"), make_cheat("B", "2")])
        dialog = self.dialog()
        dialog.rows[0].actions["down"].activate(None)
        self.assertEqual(self.names(), ["B", "A"])
        dialog.rows[1].actions["up"].activate(None)
        self.assertEqual(self.names(), ["A", "B"])
        dialog.move(0, -1)
        dialog.move(9, 1)
        self.assertEqual(self.names(), ["A", "B"])
        dialog.rows[0].actions["delete"].activate(None)
        self.assertEqual(self.names(), ["B"])
        dialog.delete(4)
        dialog.delete(0)
        self.assertEqual(dialog.stack.get_visible_child_name(), "empty")

    def test_hardcore_raises_the_banner(self):
        with mock.patch.object(dialog_module.retroachievements, "hardcore_in_effect", return_value=True):
            dialog = self.dialog()
        self.assertTrue(dialog.banner.get_revealed())

    def test_the_banner_button_opens_the_hardcore_switch(self):
        prefs = Adw.Dialog()
        with mock.patch.object(dialog_module.retroachievements, "hardcore_in_effect", return_value=True):
            dialog = self.dialog()
        self.assertEqual(dialog.banner.get_button_label(), self.said("toast.screenscraper.open_prefs"))
        with mock.patch.object(self.win, "_open_preferences", return_value=prefs) as open_prefs:
            dialog.banner.emit("button-clicked")
        open_prefs.assert_called_once_with(place="hardcore")
        # Turned off there, the banner goes away when Settings closes.
        with mock.patch.object(dialog_module.retroachievements, "hardcore_in_effect", return_value=False):
            prefs.emit("closed")
        self.assertFalse(dialog.banner.get_revealed())
        # In Big Picture there is no dialog to wait for.
        with mock.patch.object(self.win, "_open_preferences", return_value=None):
            dialog.banner.emit("button-clicked")

    def test_the_buttons_and_the_row_open_the_editor(self):
        self.store.set(self.rom["path"], [make_cheat("A", "1")])
        dialog = self.dialog()
        with mock.patch.object(dialog, "open_editor") as opened, mock.patch.object(
            dialog, "choose_import"
        ) as chosen:
            dialog.add_button.emit("clicked")
            dialog.empty_add_button.emit("clicked")
            dialog.empty_import_button.emit("clicked")
            dialog.rows[0].emit("activated")
            dialog.rows[0].actions["edit"].activate(None)
            dialog.import_action.activate(None)
        self.assertEqual(opened.call_args_list, [mock.call(), mock.call(), mock.call(0), mock.call(0)])
        self.assertEqual(chosen.call_count, 2)
        with mock.patch.object(dialog, "choose_export") as export:
            dialog.export_action.activate(None)
        export.assert_called_once()


@needs_display
class TheEditorTests(_CheatsCase):
    def test_adding_a_cheat(self):
        dialog = self.dialog()
        editor = self.editor(dialog)
        self.assertEqual(editor.get_title(), self.said("cheats.add.title"))
        self.assertFalse(editor.save_button.get_sensitive())
        editor.name_row.set_text("Lives")
        editor.codes_view.get_buffer().set_text("AAAA\nBBBB")
        self.assertTrue(editor.save_button.get_sensitive())
        with mock.patch.object(editor, "close") as close:
            editor.save_button.emit("clicked")
        close.assert_called_once()
        self.assertEqual(self.store.get(self.rom["path"]), [make_cheat("Lives", ["AAAA", "BBBB"])])
        self.assertIn("Game Genie", editor.hint.get_label())

    def test_an_unnamed_cheat_gets_a_number(self):
        dialog = self.dialog()
        self.assertTrue(dialog.put(None, "", "X"))
        self.assertEqual(self.names(), [self.said("cheats.default_name", number=1)])
        self.assertTrue(dialog.put(0, " ", "Y"))
        self.assertEqual(self.names(), [self.said("cheats.default_name", number=1)])

    def test_editing_keeps_the_switch(self):
        self.store.set(self.rom["path"], [make_cheat("A", "1", False)])
        dialog = self.dialog()
        editor = self.editor(dialog, 0)
        self.assertEqual(editor.get_title(), self.said("cheats.edit.title"))
        self.assertEqual(editor.name_row.get_text(), "A")
        self.assertEqual(editor.codes_text(), "1")
        editor.codes_view.get_buffer().set_text("2")
        editor.save()
        self.assertEqual(self.store.get(self.rom["path"]), [make_cheat("A", "2", False)])

    def test_no_code_saves_nothing(self):
        dialog = self.dialog()
        editor = self.editor(dialog)
        with mock.patch.object(editor, "close") as close:
            editor.save()
        close.assert_not_called()
        self.assertEqual(self.names(), [])

    def test_a_console_without_known_formats_gets_the_generic_hint(self):
        dialog = self.dialog()
        with mock.patch.object(dialog_module.cheats, "code_formats", return_value=()):
            editor = self.editor(dialog)
        self.assertEqual(editor.hint.get_label(), self.said("cheats.edit.formats_unknown"))

    def test_the_cancel_button_closes(self):
        editor = self.editor(self.dialog())
        with mock.patch.object(editor, "close") as close:
            editor.cancel_button.emit("clicked")
        close.assert_called_once()

    def test_open_editor_presents_over_the_list(self):
        dialog = self.dialog()
        with mock.patch.object(CheatEditDialog, "present") as present:
            editor = dialog.open_editor()
        self.addCleanup(editor.force_close)
        present.assert_called_once_with(dialog)


@needs_display
class ImportExportTests(_CheatsCase):
    def test_import_appends_and_says_how_many(self):
        self.store.set(self.rom["path"], [make_cheat("Old", "0")])
        source = self.tmp / "in.cht"
        source.write_text(
            'cheat0_desc = "A"\ncheat0_code = "1"\ncheat0_enable = true\ncheat1_desc = "search"\n',
            encoding="utf-8",
        )
        dialog = self.dialog()
        shown = self.caught_toasts(dialog)
        self.assertEqual(dialog.import_from(source), 1)
        self.assertEqual(self.names(), ["Old", "A"])
        self.assertEqual(shown, [self.said("cheats.import.done_skipped", count=1, skipped=1)])
        source.write_text('cheat0_desc = "B"\ncheat0_code = "2"\n', encoding="utf-8")
        dialog.import_from(source)
        self.assertEqual(shown[-1], self.said("cheats.import.done", count=1))

    def test_import_of_nothing_or_of_a_bad_file(self):
        dialog = self.dialog()
        shown = self.caught_toasts(dialog)
        empty = self.tmp / "empty.cht"
        empty.write_text("cheats = 0\n", encoding="utf-8")
        self.assertEqual(dialog.import_from(empty), 0)
        self.assertEqual(shown, [self.said("cheats.import.none")])
        self.assertEqual(dialog.import_from(self.tmp / "missing.cht"), 0)
        self.assertTrue(shown[-1].startswith(self.said("cheats.import.failed", error="")))

    def test_import_stops_at_the_cap(self):
        full = [make_cheat(str(i), "1") for i in range(cheats.MAX_CHEATS_PER_GAME)]
        self.store.set(self.rom["path"], full)
        source = self.tmp / "in.cht"
        source.write_text('cheat0_code = "1"\n', encoding="utf-8")
        dialog = self.dialog()
        shown = self.caught_toasts(dialog)
        with mock.patch.object(dialog, "save") as save:
            self.assertEqual(dialog.import_from(source), 0)
        save.assert_not_called()
        self.assertEqual(
            shown,
            [self.said("cheats.import.full", count=0, left=1, limit=cheats.MAX_CHEATS_PER_GAME)],
        )

    def test_import_into_a_nearly_full_list_says_what_was_left_out(self):
        nearly = [make_cheat(str(i), "1") for i in range(cheats.MAX_CHEATS_PER_GAME - 1)]
        self.store.set(self.rom["path"], nearly)
        source = self.tmp / "in.cht"
        source.write_text('cheat0_code = "1"\ncheat1_code = "2"\n', encoding="utf-8")
        dialog = self.dialog()
        shown = self.caught_toasts(dialog)
        self.assertEqual(dialog.import_from(source), 1)
        self.assertEqual(len(self.names()), cheats.MAX_CHEATS_PER_GAME)
        self.assertEqual(
            shown,
            [self.said("cheats.import.full", count=1, left=1, limit=cheats.MAX_CHEATS_PER_GAME)],
        )

    def test_export_writes_the_whole_list(self):
        self.store.set(self.rom["path"], [make_cheat("A", "1"), make_cheat("B", "2", False)])
        dialog = self.dialog()
        shown = self.caught_toasts(dialog)
        target = self.tmp / "out.cht"
        self.assertTrue(dialog.export_to(target))
        self.assertEqual(cheats.read_cht(target)[0], self.store.get(self.rom["path"]))
        self.assertEqual(shown, [self.said("cheats.export.done", path=str(target))])
        with mock.patch.object(dialog_module.cheats, "write_cht", side_effect=cheats.CheatFileError("ro")):
            self.assertFalse(dialog.export_to(target))
        self.assertEqual(shown[-1], self.said("cheats.export.failed", error="ro"))

    def test_the_pickers_hand_the_chosen_file_over(self):
        dialog = self.dialog()
        chosen = mock.Mock()
        chosen.get_path.return_value = str(self.tmp / "x.cht")
        picker = mock.Mock()
        picker.open_finish.return_value = chosen
        picker.save_finish.return_value = chosen
        with mock.patch.object(dialog, "import_from") as imported, mock.patch.object(
            dialog, "export_to"
        ) as exported:
            dialog._on_import_chosen(picker, None)
            dialog._on_export_chosen(picker, None)
            picker.open_finish.side_effect = GLib.Error("dismissed")
            picker.save_finish.side_effect = GLib.Error("dismissed")
            dialog._on_import_chosen(picker, None)
            dialog._on_export_chosen(picker, None)
        imported.assert_called_once_with(str(self.tmp / "x.cht"))
        exported.assert_called_once_with(str(self.tmp / "x.cht"))

    def test_the_pickers_open_with_a_cht_filter(self):
        dialog = self.dialog()
        with mock.patch.object(Gtk.FileDialog, "open") as opened, mock.patch.object(
            Gtk.FileDialog, "save"
        ) as saved:
            picker = dialog.choose_import()
            dialog.choose_export()
        opened.assert_called_once()
        saved.assert_called_once()
        self.assertEqual(picker.get_default_filter().get_name(), self.said("cheats.filter"))
        filters, default = cht_filters("x")
        self.assertEqual(filters.get_n_items(), 1)
        self.assertEqual(default.get_name(), "x")
        self.assertIsNone(dialog._parent_window())


@needs_display
class TheDetailsRowTests(_CheatsCase):
    def details(self):
        dialog = GameDetailsDialog(self.win, self.rom)
        self.addCleanup(dialog.force_close)
        return dialog

    def test_the_subtitle_counts_the_cheats(self):
        path = self.rom["path"]
        self.assertEqual(summary(self.win.t, self.store, path), self.said("cheats.summary.none"))
        self.store.set(path, [make_cheat("A", "1", False), make_cheat("B", "2", False)])
        self.assertEqual(summary(self.win.t, self.store, path), self.said("cheats.summary.off", count=2))
        self.store.set(path, [make_cheat("A", "1"), make_cheat("B", "2", False)])
        self.assertEqual(self.details().cheats_row.get_subtitle(), self.said("cheats.summary.enabled", count=1))

    def test_the_row_opens_the_list_and_refreshes_when_it_closes(self):
        details = self.details()
        with mock.patch.object(CheatsDialog, "present") as present:
            details.cheats_row.emit("activated")
        self.assertEqual(present.call_args.args, (self.win,))
        self.store.set(self.rom["path"], [make_cheat("A", "1")])
        with mock.patch.object(CheatsDialog, "present"):
            dialog = details._on_cheats()
        self.addCleanup(dialog.force_close)
        dialog.emit("closed")
        self.assertEqual(details.cheats_row.get_subtitle(), self.said("cheats.summary.enabled", count=1))


@needs_display
class RenameAndDeleteTests(_CheatsCase):
    def test_cheats_follow_a_rename_and_go_with_a_delete(self):
        self.store.set(self.rom["path"], [make_cheat("A", "1")])
        renamed = dict(self.rom, path=self.rom["path"] + ".renamed", name="Renamed")
        with mock.patch.object(dialog_module, "logger"), mock.patch(
            "openemux.ui.window.rename_rom", return_value=renamed
        ), mock.patch.object(self.win, "_reload_current_page"):
            self.win._apply_rename(self.rom, "Renamed")
        self.assertEqual(self.store.get(self.rom["path"]), [])
        self.assertEqual(len(self.store.get(renamed["path"])), 1)
        with mock.patch("openemux.ui.window.delete_rom"), mock.patch.object(
            self.win, "_reload_current_page"
        ):
            self.win._delete_roms([renamed])
        self.assertEqual(self.store.get(renamed["path"]), [])


if __name__ == "__main__":
    unittest.main()
