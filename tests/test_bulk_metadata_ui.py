"""The bulk metadata editor in the window (issue 1029)."""

import unittest
from pathlib import Path
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.window_harness import WindowCase

if HAVE_DISPLAY:
    from gi.repository import Adw

    from openemux.core import metadata_lookup
    from openemux.ui import bulk_metadata_dialog as dialog_module
    from openemux.ui import library_metadata as library_metadata_module
    from openemux.ui import bulk_settings_group as group_module
    from openemux.ui.bulk_metadata_dialog import BulkMetadataDialog
    from openemux.ui.bulk_settings_group import KEEP, GameSettingsAccess
    from openemux.ui.game_details import GameDetailsDialog

#: ScreenScraper the only game info source on (issue 1217), as before there
#: were sources; the offline database has tests of its own.
SS_ONLY = [{"id": "screenscraper", "enabled": True}, {"id": "libretro", "enabled": False},
           {"id": "retroachievements", "enabled": False}]
NO_SOURCE = [{"id": "screenscraper", "enabled": False}, {"id": "libretro", "enabled": False},
             {"id": "retroachievements", "enabled": False}]
ON = {"providers": [{"id": "screenscraper", "enabled": True}], "metadata_sources": SS_ONLY,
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
        self.assertEqual(
            self.win.selection_metadata_button.get_child().get_label(), self.said("selection.edit_metadata")
        )
        # "Edit", not "Edit Metadata" (issue 1087): the editor does more now.
        self.assertEqual(self.said("selection.edit_metadata"), "Edit")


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
        with self.settings({"metadata_sources": NO_SOURCE}):
            dialog = self.dialog()
        self.assertTrue(dialog.lookup_button.get_sensitive())
        self.assertEqual(dialog.lookup_row.get_subtitle(), self.said("metadata.lookup.off"))

    def test_an_unavailable_lookup_opens_settings(self):
        prefs = Adw.Dialog()
        with self.settings({"metadata_sources": NO_SOURCE}):
            dialog = self.dialog()
            with mock.patch.object(self.win, "_open_preferences", return_value=prefs) as open_prefs, \
                    mock.patch.object(dialog, "start_lookup") as start:
                self.assertFalse(dialog.toggle_lookup())
        open_prefs.assert_called_once_with(place="game_info")
        start.assert_not_called()
        with self.settings(ON):
            prefs.emit("closed")
        self.assertEqual(dialog.lookup_row.get_subtitle(), self.said("bulk_metadata.lookup.hint"))
        dialog._closed = True
        with self.settings({"metadata_sources": NO_SOURCE}):
            prefs.emit("closed")
        self.assertEqual(dialog.lookup_row.get_subtitle(), self.said("bulk_metadata.lookup.hint"))
        # In Big Picture there is no dialog to wait for.
        dialog._closed = False
        with self.settings({"metadata_sources": NO_SOURCE}), mock.patch.object(
            self.win, "_open_preferences", return_value=None
        ):
            self.assertFalse(dialog.toggle_lookup())

    def test_lookup_fills_empty_fields_in_the_preview_only(self):
        answers = {self.a["name"]: ({"developer": "Other", "genre": "Shooter"}, "checksum", "ok", "")}

        def answer(_creds, _console, name, **_kwargs):
            return answers.get(name, ({}, None, "not_found", ""))

        with self.settings(ON):
            dialog = self.dialog()
            self.assertEqual(dialog.lookup_row.get_subtitle(), self.said("bulk_metadata.lookup.hint"))
            with mock.patch("openemux.core.screenscraper.lookup_game", side_effect=answer), \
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
        self.assertEqual(self.store.lookup(self.b["path"])["screenscraper"]["status"], "not_found")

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


class _Core:
    def __init__(self, filename, display_name, version=""):
        self.filename = filename
        self.display_name = display_name
        self.version = version
        self.installed = True


@needs_display
class GameSettingsTests(_BulkCase):
    """Shell color, shader, core and favorite in the bulk editor (issue 1087)."""

    def setUp(self):
        super().setUp()
        self.config = self.win.config_manager
        self.cores = [_Core("snes9x_libretro.so", "Snes9x"), _Core("bsnes_libretro.so", "bsnes")]
        patcher = mock.patch.object(
            self.win.core_catalog, "cores_for_console", side_effect=lambda _c: list(self.cores)
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def pick(self, dialog, key, value):
        row = dialog.settings_group.rows[key]
        index = next(i for i, (v, _l) in enumerate(row.entries) if v is not KEEP and v == value)
        row.set_selected(index)
        self.pump()

    def subtitle(self, dialog, rom):
        return dialog.game_rows[str(rom["path"])].get_subtitle()

    def test_an_arcade_game_is_listed_under_its_title(self):
        # Issue 1142: the row reads like the card, never the set name.
        sf2 = dict(self.a, console="ARCADE", name="sf2", path=str(Path(self.a["path"]).with_name("sf2.zip")))
        dialog = self.dialog([sf2, self.b])
        self.assertEqual(
            dialog.game_rows[str(sf2["path"])].get_title(),
            "Street Fighter II: The World Warrior (World 910522)",
        )

    def test_the_rows_and_what_they_start_on(self):
        self.config.set_rom_cartridge_color(self.a["path"], "SFC", "black")
        dialog = self.dialog()
        rows = dialog.settings_group.rows
        self.assertEqual(set(rows), {"cartridge_color", "shader", "core", "favorite"})
        color = rows["cartridge_color"]
        # The games disagree: "Multiple values", each keeps its own.
        self.assertIs(color.entries[0][0], KEEP)
        self.assertEqual(color.get_selected(), 0)
        self.assertEqual(color.get_subtitle(), self.said("bulk_metadata.multiple"))
        self.assertEqual(color.swatches[self.said("cartridge_color.black")], "#26262A")
        self.assertIsNone(color.swatches[self.said("bulk_settings.console_default")])
        # They agree: the shared value is selected, no "Multiple values" entry.
        self.assertEqual(rows["favorite"].entries[rows["favorite"].get_selected()][0], False)
        self.assertEqual(rows["core"].entries[rows["core"].get_selected()][0], None)
        self.assertEqual(self.subtitle(dialog, self.a), self.said("bulk_metadata.no_changes"))

    def test_the_core_row_needs_one_console_with_cores(self):
        fc = self.rom("FC")
        dialog = self.dialog([self.a, fc])
        self.assertNotIn("core", dialog.settings_group.rows)
        self.cores = []
        dialog = self.dialog()
        self.assertNotIn("core", dialog.settings_group.rows)

    def test_the_core_row_names_each_core_with_its_version(self):
        # Issue 1405.
        self.cores = [_Core("snes9x_libretro.so", "Snes9x", "1.61")]
        dialog = self.dialog()
        labels = [entry[1] for entry in dialog.settings_group.rows["core"].entries]
        self.assertIn("Snes9x v1.61", labels)

    def test_no_color_row_where_no_console_has_shells(self):
        ps = {"console": "PS", "path": "/roms/PS/x.chd", "name": "x"}
        dialog = self.dialog([ps, dict(ps, path="/roms/PS/y.chd", name="y")])
        self.assertNotIn("cartridge_color", dialog.settings_group.rows)

    def test_a_color_for_all_previewed_applied_and_undone(self):
        self.config.set_rom_cartridge_color(self.a["path"], "SFC", "black")
        dialog = self.dialog()
        self.pick(dialog, "cartridge_color", "red")
        row = dialog.settings_group.rows["cartridge_color"]
        self.assertTrue(row.revert.get_visible())
        self.assertEqual(row.get_subtitle(), "")
        self.assertIn(self.said("cartridge_color.red"), self.subtitle(dialog, self.a))
        self.assertIn(self.said("cartridge_color.black"), self.subtitle(dialog, self.a))
        self.assertIn(self.said("bulk_settings.console_default"), self.subtitle(dialog, self.b))
        self.assertTrue(dialog.apply_button.get_sensitive())
        self.assertEqual(dialog.summary(), (2, 2))
        added = []
        with mock.patch.object(self.win.toast_overlay, "add_toast", added.append):
            dialog._on_confirm_response(None, "apply")
        self.assertEqual(self.config.get_rom_cartridge_color_override(self.a["path"]), "red")
        self.assertEqual(self.config.get_rom_cartridge_color_override(self.b["path"]), "red")
        toast = added[0]
        self.assertEqual(toast.get_title(), self.said("toast.bulk_metadata.applied", count=2))
        toast.emit("button-clicked")
        self.assertEqual(self.config.get_rom_cartridge_color_override(self.a["path"]), "black")
        self.assertIsNone(self.config.get_rom_cartridge_color_override(self.b["path"]))
        self.assertIn(self.said("toast.bulk_metadata.undone"), self.toasts)

    def test_keep_and_revert_leave_each_game_alone(self):
        self.config.set_rom_cartridge_color(self.a["path"], "SFC", "black")
        dialog = self.dialog()
        self.pick(dialog, "cartridge_color", "red")
        row = dialog.settings_group.rows["cartridge_color"]
        row.set_selected(0)  # "Multiple values"
        self.pump()
        self.assertFalse(dialog.settings.is_set("cartridge_color"))
        self.pick(dialog, "cartridge_color", "red")
        row.revert.emit("clicked")
        self.pump()
        self.assertEqual(row.get_selected(), 0)
        self.assertFalse(row.revert.get_visible())
        self.assertFalse(dialog.apply_button.get_sensitive())

    def test_shader_core_and_favorite_together(self):
        dialog = self.dialog()
        self.pick(dialog, "core", "bsnes_libretro.so")
        self.pick(dialog, "favorite", True)
        shader_row = dialog.settings_group.rows["shader"]
        shader_value = shader_row.entries[-1][0]
        self.pick(dialog, "shader", shader_value)
        self.assertIn("bsnes", self.subtitle(dialog, self.a))
        with mock.patch.object(self.win, "after_favorites_changed") as refreshed, \
                mock.patch.object(self.win.toast_overlay, "add_toast") as add:
            dialog._on_confirm_response(None, "apply")
        refreshed.assert_called_once_with()
        for rom in (self.a, self.b):
            self.assertEqual(self.config.get_rom_core_override(rom["path"]), "bsnes_libretro.so")
            self.assertEqual(self.config.get_rom_shader_override(rom["path"]), shader_value)
            self.assertTrue(self.win.playlist_manager.is_favorite(rom["path"]))
        toast = add.call_args.args[0]
        with mock.patch.object(self.win, "after_favorites_changed") as refreshed:
            toast.emit("button-clicked")
        refreshed.assert_called_once_with()
        for rom in (self.a, self.b):
            self.assertIsNone(self.config.get_rom_core_override(rom["path"]))
            self.assertIsNone(self.config.get_rom_shader_override(rom["path"]))
            self.assertFalse(self.win.playlist_manager.is_favorite(rom["path"]))

    def test_a_game_that_cannot_take_it_says_so(self):
        ps = {"console": "PS", "path": "/roms/PS/x.chd", "name": "x"}
        dialog = self.dialog([self.a, ps])
        self.pick(dialog, "cartridge_color", "red")
        self.assertEqual(
            self.subtitle(dialog, ps),
            self.said("bulk_settings.skipped", field=self.said("context.cartridge_color")),
        )
        self.assertEqual(dialog.summary(), (1, 1))

    def test_metadata_and_settings_count_together(self):
        dialog = self.dialog()
        self.type_into(dialog, "publisher", "Konami")
        self.pick(dialog, "favorite", True)
        self.assertEqual(dialog.summary(), (2, 4))
        with self.caught_dialog() as caught:
            confirm = dialog.confirm_apply()
        self.assertEqual(caught, [confirm])
        self.assertEqual(confirm.get_body(), self.said("bulk_metadata.confirm.body", fields=4))

    def test_a_value_no_longer_offered_is_still_shown(self):
        for rom in (self.a, self.b):
            self.config.set_rom_core(rom["path"], "gone_libretro.so")
        dialog = self.dialog()
        row = dialog.settings_group.rows["core"]
        self.assertEqual(row.entries[row.get_selected()], ("gone_libretro.so", "gone_libretro.so"))

    def test_labels_for_values_outside_the_rows(self):
        group = self.dialog().settings_group
        self.assertEqual(
            group.label_for("cartridge_color", "#d23c2a"),
            self.said("cartridge_color.custom_hex", hex="#D23C2A"),
        )
        self.assertEqual(group.label_for("cartridge_color", "deep-sea"), "Deep Sea")
        self.assertEqual(group.label_for("core", None), self.said("bulk_settings.console_default"))
        self.assertEqual(group.label_for("core", "x.so"), "x.so")
        del group.rows["core"]
        self.assertEqual(group.label_for("core", None), self.said("bulk_settings.console_default"))

    def test_saved_custom_colors_are_offered_where_shells_can_be_made(self):
        self.config.cartridge_colors.remember_color("#123456")
        with mock.patch.object(group_module.cartridge_render, "supports_custom_color", return_value=True):
            dialog = self.dialog()
        values = [v for v, _l in dialog.settings_group.rows["cartridge_color"].entries]
        self.assertIn("#123456", values)

    def test_the_access_reads_checks_and_writes(self):
        access = GameSettingsAccess(self.win)
        self.assertTrue(access.can_apply("core", self.a, None))
        self.assertTrue(access.can_apply("core", self.a, "snes9x_libretro.so"))
        self.assertFalse(access.can_apply("core", self.a, "nope.so"))
        self.assertTrue(access.can_apply("favorite", self.a, True))
        self.assertTrue(access.can_apply("cartridge_color", self.a, "red"))
        self.assertFalse(access.can_apply("cartridge_color", {"console": "PS"}, "red"))
        # Back to the console's shell: any game can, shells or not.
        self.assertTrue(access.can_apply("cartridge_color", {"console": "PS"}, None))
        access.finish({self.a["path"]: [("shader", None, "crt")]})  # no favorite: no refresh


@needs_display
class BulkColorFromTheWindowTests(_BulkCase):
    def test_games_whose_console_cannot_wear_it_are_skipped(self):
        ps = {"console": "PS", "path": "/roms/PS/x.chd", "name": "x"}
        with mock.patch.object(self.win, "set_rom_cartridge_color") as set_color:
            self.assertEqual(self.win.set_rom_cartridge_colors([self.a, ps, self.b], "red"), 2)
        self.assertEqual(
            set_color.call_args_list, [mock.call(self.a, "red"), mock.call(self.b, "red")]
        )

    def test_after_favorites_changed_refreshes_the_sidebar(self):
        with mock.patch.object(self.win.sidebar, "sync_favorites_row") as sync:
            self.win.after_favorites_changed()
        sync.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
