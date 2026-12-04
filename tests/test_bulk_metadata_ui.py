"""The bulk metadata editor in the window (issue 1029)."""

import unittest
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.window_harness import WindowCase

if HAVE_DISPLAY:
    from gi.repository import Adw

    from openemux.core import metadata_lookup
    from openemux.ui import bulk_metadata_dialog as dialog_module
    from openemux.ui import library_metadata as library_metadata_module
    from openemux.ui.bulk_metadata_dialog import BulkMetadataDialog
    from openemux.ui.game_details import GameDetailsDialog

ON = {"providers": [{"id": "screenscraper", "enabled": True}],
      "screenscraper_devid": "dev", "screenscraper_devpassword": "pw"}


def inline(target, *args):
    target(*args)


class _BulkCase(WindowCase):
    def setUp(self):
        super().setUp()
        self.meta = self.win.metadata
        self.store = self.win.game_metadata
        self.a = self.rom("SFC", 0)
        self.b = self.rom("SFC", 1)
        self.store.set_fields(self.a["path"], {"developer": "Konami", "region": "USA", "notes": "mine"})
        self.store.set_fields(self.b["path"], {"developer": "Konami", "region": "Japan"})

    def settings(self, values):
        return mock.patch.object(self.win.config_manager, "get_cover_sync_settings", return_value=values)

    def dialog(self, roms=None):
        dialog = BulkMetadataDialog(self.win, roms or [self.a, self.b], lookup_runner=inline)
        self.addCleanup(dialog.force_close)
        self.pump()
        return dialog

    def type_into(self, dialog, field, text):
        dialog.rows[field].set_text(text)
        self.pump()


@needs_display
class EntryTests(_BulkCase):
    def test_edit_games_picks_the_dialog_by_count(self):
        self.assertIsNone(self.meta.edit_games([]))
        single = self.meta.edit_games([self.a])
        self.addCleanup(single.force_close)
        # One game's metadata is its details, on Game Info (issue 1082).
        self.assertIsInstance(single, GameDetailsDialog)
        self.assertEqual(single.visible_tab(), "info")
        bulk = self.meta.edit_games([self.a, self.b])
        self.addCleanup(bulk.force_close)
        self.assertIsInstance(bulk, BulkMetadataDialog)

    def test_the_selection_bar_and_the_card_menu(self):
        self.win._on_selection_changed([self.a, self.b])
        with mock.patch.object(self.meta, "edit_games") as edit:
            self.win.selection_metadata_button.emit("clicked")
            edit.assert_called_once_with([self.a, self.b])
            self.win.edit_metadata_for(self.a)
            self.assertEqual(edit.call_args.args[0], [self.a, self.b])
            # A game outside the selection is edited alone.
            other = dict(self.a, path=self.a["path"] + ".other")
            self.win.edit_metadata_for(other)
            self.assertEqual(edit.call_args.args[0], [other])
        self.assertEqual(self.win.selection_metadata_button.get_label(), self.said("selection.edit_metadata"))


@needs_display
class FormTests(_BulkCase):
    def test_shared_and_multiple_values(self):
        dialog = self.dialog()
        developer, region, genre = (dialog.rows[f] for f in ("developer", "region", "genre"))
        self.assertEqual(developer.get_text(), "Konami")
        self.assertFalse(developer.note.get_visible())
        self.assertFalse(developer.clear_all.get_visible())
        self.assertEqual(region.get_text(), "")
        self.assertEqual(region.note.get_label(), self.said("bulk_metadata.multiple"))
        self.assertTrue(region.clear_all.get_visible())
        self.assertFalse(region.revert.get_visible())
        self.assertFalse(genre.note.get_visible())
        self.assertNotIn("notes", dialog.rows)
        self.assertFalse(dialog.hack_expander.get_expanded())
        self.assertFalse(dialog.apply_button.get_sensitive())
        self.assertEqual(dialog.game_rows[self.a["path"]].get_subtitle(), self.said("bulk_metadata.no_changes"))

    def test_a_hack_value_opens_the_expander(self):
        self.store.set_fields(self.b["path"], {"hack_author": "Me"})
        self.assertTrue(self.dialog().hack_expander.get_expanded())

    def test_typing_sets_and_deleting_a_shared_value_clears(self):
        dialog = self.dialog()
        self.type_into(dialog, "publisher", "Konami")
        self.assertEqual(dialog.edit.field_state("publisher"), "set")
        self.assertTrue(dialog.rows["publisher"].revert.get_visible())
        self.assertTrue(dialog.rows["publisher"].has_css_class("accent"))
        self.type_into(dialog, "developer", "")
        self.assertEqual(dialog.edit.field_state("developer"), "cleared")
        self.assertEqual(dialog.rows["developer"].note.get_label(), self.said("bulk_metadata.cleared"))
        subtitle = dialog.game_rows[self.a["path"]].get_subtitle()
        self.assertIn(
            self.said("bulk_metadata.change", field=self.said("metadata.field.developer"),
                      old="Konami", new=self.said("bulk_metadata.empty_value")),
            subtitle,
        )
        self.assertTrue(dialog.apply_button.get_sensitive())
        # Typing the shared value back, or emptying a mixed field, is no edit.
        self.type_into(dialog, "developer", "Konami")
        self.assertEqual(dialog.edit.field_state("developer"), "untouched")
        self.type_into(dialog, "region", "Europe")
        self.type_into(dialog, "region", "")
        self.assertEqual(dialog.edit.field_state("region"), "untouched")
        self.assertEqual(dialog.rows["region"].note.get_label(), self.said("bulk_metadata.multiple"))

    def test_the_rating_is_a_choice_of_stars(self):
        # Issue 1082: the bulk editor sets one rating on every game.
        self.store.set_fields(self.a["path"], {"rating": "2"})
        self.store.set_fields(self.b["path"], {"rating": "2"})
        dialog = self.dialog()
        row = dialog.rows["rating"]
        self.assertIsInstance(row, dialog_module.RatingComboRow)
        self.assertEqual(row.get_text(), "2")
        self.assertEqual(row.get_model().get_string(5), "★★★★★")
        row.set_selected(5)
        self.pump()
        self.assertEqual(dialog.edit.field_state("rating"), "set")
        row.set_text("nonsense")
        self.assertEqual(row.get_text(), "")
        self.assertEqual(row.get_selected(), 0)

    def test_clear_for_all_and_keep_each(self):
        dialog = self.dialog()
        dialog.rows["region"].clear_all.emit("clicked")
        self.pump()
        self.assertEqual(dialog.edit.field_state("region"), "cleared")
        self.assertFalse(dialog.rows["region"].clear_all.get_visible())
        dialog.rows["region"].revert.emit("clicked")
        self.pump()
        self.assertEqual(dialog.edit.field_state("region"), "untouched")
        self.assertFalse(dialog.rows["region"].has_css_class("accent"))
        self.type_into(dialog, "developer", "Capcom")
        dialog.reset_field("developer")
        self.assertEqual(dialog.rows["developer"].get_text(), "Konami")

    def test_cancel_writes_nothing(self):
        dialog = self.dialog()
        self.type_into(dialog, "developer", "Capcom")
        dialog.cancel_button.emit("clicked")
        self.pump()
        self.assertEqual(self.store.value(self.a["path"], "developer"), "Konami")
        # A preview queued before the dialog closed draws nothing.
        dialog.present(self.win)
        self.pump()
        dialog.close()
        self.pump()
        self.assertTrue(dialog._closed)
        self.assertFalse(dialog.refresh_preview())


@needs_display
class PatternTests(_BulkCase):
    def test_preview_errors_and_clear(self):
        dialog = self.dialog()
        dialog.pattern_row.set_text("%foo%")
        self.assertFalse(dialog.preview_pattern())
        self.assertTrue(dialog.pattern_row.has_css_class("error"))
        self.assertEqual(dialog.pattern_status.get_subtitle(),
                         self.said("bulk_metadata.pattern.unknown", token="%foo%"))
        dialog.pattern_row.set_text("plain")
        dialog.pattern_row.emit("apply")
        self.assertEqual(dialog.pattern_status.get_subtitle(), self.said("bulk_metadata.pattern.empty"))
        dialog.pattern_row.set_text("%genre%")
        dialog.pattern_row.emit("apply")
        self.pump()
        self.assertFalse(dialog.pattern_row.has_css_class("error"))
        self.assertEqual(dialog.pattern_status.get_subtitle(),
                         self.said("bulk_metadata.pattern.matches", matched=2, total=2))
        self.assertIn(self.said("metadata.field.genre"), dialog.game_rows[self.a["path"]].get_subtitle())
        self.assertTrue(dialog.pattern_clear.get_visible())
        dialog.pattern_clear.emit("clicked")
        self.pump()
        self.assertFalse(dialog.edit.has_pattern)
        self.assertEqual(dialog.pattern_status.get_subtitle(), self.said("bulk_metadata.pattern.hint"))

    def test_a_name_that_does_not_match_says_so(self):
        dialog = self.dialog()
        dialog.pattern_row.set_text("%title% (%region%) [%version%]")
        dialog.preview_pattern()
        self.pump()
        self.assertIn(self.said("bulk_metadata.pattern.no_match"), dialog.game_rows[self.a["path"]].get_subtitle())


@needs_display
class LookupTests(_BulkCase):
    def test_unavailable(self):
        with self.settings({"providers": []}):
            dialog = self.dialog()
        self.assertFalse(dialog.lookup_button.get_sensitive())
        self.assertEqual(dialog.lookup_row.get_subtitle(), self.said("metadata.lookup.off"))

    def test_lookup_fills_empty_fields_in_the_preview_only(self):
        answers = {self.a["name"]: ({"developer": "Other", "genre": "Shooter"}, "checksum", "ok")}

        def answer(_creds, _console, name, **_kwargs):
            return answers.get(name, ({}, None, "not_found"))

        with self.settings(ON):
            dialog = self.dialog()
            self.assertEqual(dialog.lookup_row.get_subtitle(), self.said("bulk_metadata.lookup.hint"))
            with mock.patch.object(metadata_lookup.screenscraper, "lookup_game_metadata", side_effect=answer), \
                    mock.patch.object(self.win, "_toast_screenscraper_problem") as problem:
                self.assertTrue(dialog.toggle_lookup())
                self.pump()
        problem.assert_called_once_with(None)
        self.assertFalse(self.meta.running)
        self.assertEqual(dialog.lookup_button.get_label(), self.said("bulk_metadata.lookup.run"))
        self.assertEqual(dialog.lookup_row.get_subtitle(), self.said("bulk_metadata.lookup.done", found=1, total=2))
        self.assertEqual(dialog.edit.changes(self.a["path"]), [("genre", "", "Shooter")])
        # Nothing written, not even the lookup records, until Apply.
        self.assertEqual(self.store.value(self.a["path"], "genre"), "")
        self.assertIsNone(self.store.lookup(self.b["path"]))
        self.meta.apply_bulk(dialog.edit)
        self.assertEqual(self.store.value(self.a["path"], "genre"), "Shooter")
        self.assertEqual(self.store.lookup(self.b["path"])["status"], "not_found")

    def test_one_lookup_at_a_time_and_stop(self):
        with self.settings(ON):
            dialog = BulkMetadataDialog(self.win, [self.a, self.b], lookup_runner=lambda *a: None)
            self.addCleanup(dialog.force_close)
            self.meta._lookup_cancel = object()
            self.assertFalse(dialog.start_lookup())
            self.assertIn(self.said("toast.metadata.busy"), self.toasts)
            self.meta._lookup_cancel = None
            self.assertTrue(dialog.start_lookup())
            self.assertTrue(self.meta.running)
            self.assertEqual(dialog.lookup_button.get_label(), self.said("bulk_metadata.lookup.stop"))
            cancel = dialog._lookup_cancel
            self.assertFalse(dialog.toggle_lookup())
            self.assertTrue(cancel.is_set())
            dialog._show_progress(1, 2)
            self.assertEqual(dialog.lookup_row.get_subtitle(),
                             self.said("bulk_metadata.lookup.progress", done=1, total=2))
            dialog._on_lookup_done({}, {"cancelled": True})
        self.assertFalse(self.meta.running)

    def test_a_crash_or_a_closed_dialog_still_finishes(self):
        with self.settings(ON):
            dialog = self.dialog()
            with mock.patch.object(metadata_lookup, "fetch_many", side_effect=RuntimeError("bug")), \
                    mock.patch.object(self.win.tasks, "finish") as finish:
                with self.assertLogs(dialog_module.logger, "ERROR"):
                    dialog.start_lookup()
                self.pump()
            finish.assert_called_once()
            dialog.present(self.win)
            self.pump()
            dialog.close()
            self.pump()
        self.assertTrue(dialog._closed)
        dialog._lookup_task = self.win.tasks.begin("metadata", "x")
        self.assertFalse(dialog._on_lookup_done({self.a["path"]: {"genre": "x"}}, {"cancelled": False}))
        self.assertFalse(dialog._show_progress(1, 1))
        dialog.stop_lookup()

    def test_the_default_runner_uses_a_thread(self):
        with mock.patch.object(dialog_module.threading, "Thread") as thread:
            dialog = BulkMetadataDialog(self.win, [self.a, self.b])
            self.addCleanup(dialog.force_close)
            dialog._run(lambda: None)
        thread.return_value.start.assert_called_once()


@needs_display
class ApplyTests(_BulkCase):
    def test_confirm_apply_and_undo(self):
        dialog = self.dialog()
        self.assertIsNone(dialog.confirm_apply())
        self.type_into(dialog, "publisher", "Konami")
        dialog.rows["region"].clear_all.emit("clicked")
        self.pump()
        with self.caught_dialog() as caught:
            confirm = dialog.confirm_apply()
        self.assertEqual(caught, [confirm])
        self.assertEqual(confirm.get_heading(), self.said("bulk_metadata.confirm.heading", games=2))
        self.assertEqual(confirm.get_body(), self.said("bulk_metadata.confirm.body", fields=4))
        dialog._on_confirm_response(confirm, "cancel")
        self.assertEqual(self.store.value(self.a["path"], "publisher"), "")

        added = []
        with mock.patch.object(self.win.toast_overlay, "add_toast", added.append), \
                mock.patch.object(self.meta, "refresh_paths") as refresh:
            dialog._on_confirm_response(confirm, "apply")
        refresh.assert_called_once()
        self.assertEqual(self.store.get(self.a["path"]), {"developer": "Konami", "publisher": "Konami", "notes": "mine"})
        self.assertEqual(self.store.get(self.b["path"]), {"developer": "Konami", "publisher": "Konami"})
        toast = added[0]
        self.assertEqual(toast.get_title(), self.said("toast.bulk_metadata.applied", count=2))
        self.assertEqual(toast.get_button_label(), self.said("toast.bulk_metadata.undo"))
        toast.emit("button-clicked")
        self.assertEqual(self.store.get(self.a["path"]), {"developer": "Konami", "region": "USA", "notes": "mine"})
        self.assertEqual(self.store.value(self.b["path"], "region"), "Japan")
        self.assertIn(self.said("toast.bulk_metadata.undone"), self.toasts)

    def test_applying_refreshes_the_table(self):
        self.win.config_manager.set_table_columns(["publisher"])
        self.win._apply_view_mode(library_metadata_module.VIEW_MODE_LIST)
        self.win._reload_current_page()
        self.win._apply_sort_order("meta_publisher_asc")
        self.show_with_cards("SFC")
        dialog = self.dialog()
        self.type_into(dialog, "publisher", "Konami")
        with mock.patch.object(self.win, "_reload_current_page") as reload:
            self.meta.apply_bulk(dialog.edit)
        reload.assert_called_once()

    def test_nothing_left_to_write_says_so(self):
        dialog = self.dialog()
        self.type_into(dialog, "publisher", "Konami")
        self.store.forget(self.a["path"])
        self.store.forget(self.b["path"])
        self.assertEqual(self.meta.apply_bulk(dialog.edit), {})
        self.assertIn(self.said("toast.bulk_metadata.none"), self.toasts)

    def test_the_open_helper_presents_it(self):
        dialog = self.meta.open_bulk_dialog([self.a, self.b])
        self.addCleanup(dialog.force_close)
        self.assertIsInstance(dialog, Adw.Dialog)


if __name__ == "__main__":
    unittest.main()
