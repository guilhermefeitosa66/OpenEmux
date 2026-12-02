"""Game metadata in the window: the Table, the dialog, the lookup (issues 1023/1024)."""

import unittest
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.window_harness import WindowCase

if HAVE_DISPLAY:
    from gi.repository import GLib

    from openemux.core import metadata_lookup
    from openemux.core.library_view import TABLE_BADGES_WIDTH, VIEW_MODE_COVER, VIEW_MODE_LIST
    from openemux.ui import library_metadata as library_metadata_module
    from openemux.ui import metadata_dialog as dialog_module
    from openemux.ui.metadata_dialog import MetadataDialog, _size_text
    from openemux.ui.rom_context import card_menu_entries

ON = {"providers": [{"id": "screenscraper", "enabled": True}],
      "screenscraper_devid": "dev", "screenscraper_devpassword": "pw"}


def inline(target, *args):
    target(*args)


class _MetadataCase(WindowCase):
    def setUp(self):
        super().setUp()
        self.meta = self.win.metadata
        self.store = self.win.game_metadata
        self.sfc = self.rom("SFC", 0)
        # Threads run inline and the idle loop is drained by hand.
        self.meta._start_thread = lambda target: target()

    def table(self, columns=("developer", "region"), sort=None):
        self.win.config_manager.set_table_columns(list(columns))
        self.win._apply_view_mode(VIEW_MODE_LIST)
        self.win._reload_current_page()
        if sort:
            self.win._apply_sort_order(sort)
        return self.show_with_cards("SFC")

    def settings(self, values):
        return mock.patch.object(self.win.config_manager, "get_cover_sync_settings", return_value=values)


@needs_display
class TableTests(_MetadataCase):
    def test_columns_only_in_table_view(self):
        self.win.config_manager.set_table_columns(["region"])
        self.assertEqual(self.meta.columns_for({"view_mode": VIEW_MODE_COVER}), [])
        self.assertEqual(self.meta.columns_for({"view_mode": VIEW_MODE_LIST}), ["region"])

    def test_rows_show_the_metadata_and_the_header_names_the_columns(self):
        self.store.set_fields(self.sfc["path"], {"developer": "Square", "region": "USA"})
        grid = self.table()
        page = self.win.pages._pages["SFC"]
        self.assertTrue(page.header.get_visible())
        labels = []
        child = page.columns.get_first_child()
        while child is not None:
            labels.append(child.label.get_label())
            child = child.get_next_sibling()
        self.assertEqual(labels, [self.said("metadata.field.title"), self.said("metadata.field.region"),
                                  self.said("metadata.field.developer")])
        cards = {card.rom["path"]: card for card in grid._bound.values()}
        card = cards[self.sfc["path"]]
        self.assertEqual([label.get_label() for _f, label in card.column_labels], ["USA", "Square"])
        self.assertEqual(card.column_labels[0][1].get_tooltip_text(), "USA")
        other = next(c for p, c in cards.items() if p != self.sfc["path"])
        self.assertEqual([label.get_label() for _f, label in other.column_labels], ["", ""])

    def test_a_row_without_columns_keeps_its_badges_loose(self):
        grid = self.table(columns=())
        card = next(iter(grid._bound.values()))
        self.assertEqual(card.column_labels, [])
        card.sync_columns()  # nothing to fill
        grid = self.table(columns=("version",))
        card = next(iter(grid._bound.values()))
        self.assertEqual(card.menu_button.get_parent().get_size_request()[0], TABLE_BADGES_WIDTH)

    def test_clicking_headers_sorts(self):
        self.store.set_fields(self.sfc["path"], {"developer": "Zeta"})
        self.table()
        self.assertEqual(self.meta.sort_by("developer"), "meta_developer_asc")
        self.assertEqual(self.win._sort_order, "meta_developer_asc")
        self.assertIn(self.said("toast.sorted", order=self.said("metadata.field.developer")), self.toasts)
        self.assertEqual(self.meta.sort_by("developer"), "meta_developer_desc")
        self.assertEqual(self.meta.sort_by("developer"), "meta_developer_asc")
        self.assertEqual(self.meta.sort_by("region"), "meta_region_asc")
        self.assertEqual(self.meta.sort_by(None), "name_asc")
        self.assertEqual(self.meta.sort_by(None), "name_desc")
        self.pump()
        page = self.win.pages._pages["SFC"]
        title = page.columns.get_first_child()
        self.assertIsNotNone(title.arrow)
        title.emit("clicked")
        self.assertEqual(self.win._sort_order, "name_asc")
        self.assertEqual(self.meta.sort_label("name_asc"), self.said("sort_order.name_asc"))

    def test_a_column_sort_marks_its_header(self):
        self.table(sort="meta_region_desc")
        page = self.win.pages._pages["SFC"]
        buttons = []
        child = page.columns.get_first_child()
        while child is not None:
            buttons.append(child)
            child = child.get_next_sibling()
        self.assertIsNone(buttons[0].arrow)
        self.assertEqual(buttons[1].arrow.get_icon_name(), "go-down-symbolic")
        self.assertIsNone(buttons[2].arrow)

    def test_the_column_actions_and_menu(self):
        self.table(columns=())
        action = self.win.lookup_action("table-column-release-date")
        self.assertFalse(action.get_state().get_boolean())
        action.activate(None)
        self.assertEqual(self.win.config_manager.get_table_columns(), ["release_date"])
        self.assertTrue(action.get_state().get_boolean())
        self.meta.toggle_column("release_date")
        self.assertEqual(self.win.config_manager.get_table_columns(), [])
        menu = self.meta.columns_menu()
        self.assertEqual(menu.get_n_items(), 15)
        self.assertEqual(
            menu.get_item_attribute_value(0, "action", GLib.VariantType.new("s")).get_string(),
            "win.table-column-subtitle",
        )

    def test_the_view_menu_has_columns_in_table_view_only(self):
        def labels():
            model = self.win.view_mode_button.get_menu_model()
            found = []

            def walk(menu):
                for index in range(menu.get_n_items()):
                    label = menu.get_item_attribute_value(index, "label", GLib.VariantType.new("s"))
                    if label is not None:
                        found.append(label.get_string())
                    for link in ("section", "submenu"):
                        child = menu.get_item_link(index, link)
                        if child is not None:
                            walk(child)

            walk(model)
            return found

        self.win._apply_view_mode(VIEW_MODE_COVER)
        self.assertNotIn(self.said("header.columns"), labels())
        self.assertIn(self.said("header.lookup_metadata"), labels())
        self.win._apply_view_mode(VIEW_MODE_LIST)
        self.assertIn(self.said("header.columns"), labels())

    def test_search_finds_metadata(self):
        self.store.set_fields(self.sfc["path"], {"developer": "Squaresoft"})
        grid = self.table()
        grid.set_filter("squaresoft")
        self.pump()
        self.assertEqual([e.rom["path"] for e in grid._filtered], [self.sfc["path"]])
        # An edit reaches the search without a rebuild.
        self.store.set_fields(self.sfc["path"], {"developer": "Enix"})
        self.meta.refresh_rom(self.sfc)
        self.pump()
        self.assertEqual(len(grid._filtered), 0)
        self.assertFalse(grid.refresh_rom_metadata("/not/here", ""))
        grid.set_filter("")
        self.assertTrue(grid.refresh_rom_metadata(self.sfc["path"], ""))

    def test_an_edit_under_a_column_sort_reloads(self):
        self.table(sort="meta_developer_asc")
        with mock.patch.object(self.win, "_reload_current_page") as reload:
            self.meta.refresh_rom(self.sfc)
        reload.assert_called_once()

    def test_scope_and_library_roms(self):
        self.table()
        self.assertEqual({r["path"] for r in self.win.scope_roms()},
                         {r["path"] for r in self.win.playlist_manager.load_playlist("SFC")})
        self.assertEqual(len(self.win._library_roms()), 3)
        self.win.sidebar.select("__all__")
        self.pump()
        self.assertEqual(len(self.win.scope_roms()), 3)
        with mock.patch.object(self.win.pages, "grid_for", return_value=None):
            self.assertEqual(self.win.scope_roms(), [])


@needs_display
class PathTests(_MetadataCase):
    def test_rename_keeps_and_delete_drops_the_metadata(self):
        self.store.set_fields(self.sfc["path"], {"developer": "Square"})
        self.win._apply_rename(self.sfc, "Renamed")
        renamed = [r for r in self.win.playlist_manager.load_playlist("SFC") if r["name"] == "Renamed"][0]
        self.assertEqual(self.store.get(renamed["path"]), {"developer": "Square"})
        self.assertNotIn(self.sfc["path"], self.store)
        with mock.patch.object(library_metadata_module.MetadataStore, "forget") as forget, mock.patch(
            "openemux.ui.window.delete_rom"
        ):
            self.win._delete_roms([renamed])
        forget.assert_called_once_with(renamed["path"])


@needs_display
class LookupTests(_MetadataCase):
    def test_unavailable_lookups_say_why(self):
        with self.settings({"providers": [{"id": "screenscraper", "enabled": False}]}):
            self.assertFalse(self.meta.lookup_scope())
            self.assertFalse(self.meta.lookup_new_games([self.sfc]))
        self.assertIn(self.said("metadata.lookup.off"), self.toasts)
        with self.settings({"providers": ON["providers"]}), mock.patch(
            "openemux.core.cover_sync.embedded_credentials.get_embedded_dev_credentials",
            return_value=("", ""),
        ):
            self.assertFalse(self.meta.lookup_scope())
        self.assertIn(self.said("metadata.lookup.no_account"), self.toasts)

    def test_the_page_is_looked_up_in_the_banner(self):
        self.table()
        answer = ({"developer": "Square"}, "checksum", "ok")
        with self.settings(ON), mock.patch.object(
            metadata_lookup.screenscraper, "lookup_game_metadata", return_value=answer
        ), mock.patch.object(self.win.tasks, "begin", return_value="t") as begin, mock.patch.object(
            self.win.tasks, "finish"
        ) as finish:
            self.win.lookup_action("lookup-metadata").activate(None)
            self.pump()
        begin.assert_called_once()
        finish.assert_called_once_with("t")
        self.assertEqual(self.store.value(self.sfc["path"], "developer"), "Square")
        self.assertIn(self.said("toast.metadata.done", filled=2, total=2), self.toasts)
        self.assertFalse(self.meta.running)

    def test_an_empty_page_asks_nothing(self):
        with self.settings(ON), mock.patch.object(self.win, "scope_roms", return_value=[]):
            self.assertFalse(self.meta.lookup_scope())

    def test_without_a_library_to_compare_nothing_is_new(self):
        self.meta._known = None
        with self.settings(ON):
            self.assertFalse(self.meta.lookup_new_games([self.sfc]))
        self.assertEqual(self.meta._known, {self.sfc["path"]})

    def test_the_startup_scan_remembers_the_library_first(self):
        from tests.window_harness import REAL_STARTUP_SCAN

        with mock.patch.object(self.win, "_rescan_all_consoles") as rescan:
            REAL_STARTUP_SCAN(self.win)
        rescan.assert_called_once()
        self.assertEqual(self.meta._known, {r["path"] for r in self.win._library_roms()})
        self.meta.repath(self.sfc["path"], "/new/path.sfc")
        self.assertIn("/new/path.sfc", self.meta._known)

    def test_a_second_lookup_waits_its_turn(self):
        self.table()
        self.meta._lookup_cancel = object()
        with self.settings(ON):
            self.assertFalse(self.meta.lookup_scope())
        self.assertIn(self.said("toast.metadata.busy"), self.toasts)

    def test_new_games_only_and_quietly(self):
        self.meta.lookup_since = 1.0
        self.meta._known = set()
        new = dict(self.sfc, added=5.0)
        old = dict(self.rom("SFC", 1), added=0.5)
        with self.settings(ON), mock.patch.object(
            metadata_lookup.screenscraper, "lookup_game_metadata", return_value=({}, None, "not_found")
        ) as call:
            self.assertTrue(self.meta.lookup_new_games([new, old]))
            self.pump()
            self.assertEqual(call.call_count, 1)
            # Nothing filled on an automatic pass: no toast.
            self.assertNotIn(self.said("toast.metadata.done", filled=0, total=1), self.toasts)
            # Already looked up: not asked again.
            self.assertFalse(self.meta.lookup_new_games([new, old]))

    def test_the_window_looks_up_new_games_after_a_scan(self):
        with mock.patch.object(self.meta, "lookup_new_games") as lookup:
            self.assertFalse(self.win._lookup_new_games())
        lookup.assert_called_once()

    def test_one_run_at_a_time(self):
        self.meta._lookup_cancel = object()
        self.assertFalse(self.meta.start_lookup([self.sfc]))

    def test_a_crashing_run_still_finishes_the_banner(self):
        with self.settings(ON), mock.patch.object(
            metadata_lookup, "run_lookup", side_effect=RuntimeError("bug")
        ), mock.patch.object(self.win.tasks, "finish") as finish:
            with self.assertLogs(library_metadata_module.logger, "ERROR"):
                self.meta.start_lookup([self.sfc])
            self.pump()
        finish.assert_called_once()
        self.assertFalse(self.meta.running)

    def test_a_cancelled_run_says_so_and_reports_problems(self):
        with mock.patch.object(self.win, "_toast_screenscraper_problem") as problem:
            self.meta._on_lookup_done(
                self.win.tasks.begin("metadata", "x"),
                {"filled": 1, "total": 2, "cancelled": True, "problem": None},
                False,
                [self.sfc],
            )
            problem.assert_not_called()
            self.meta._on_lookup_done(
                self.win.tasks.begin("metadata", "x"),
                {"filled": 0, "total": 2, "cancelled": False, "problem": "quota"},
                False,
                [],
            )
            problem.assert_called_once_with("quota")
        self.assertIn(self.said("toast.metadata.cancelled", filled=1, total=2), self.toasts)

    def test_a_finished_run_under_a_column_sort_reloads(self):
        self.table(sort="meta_developer_asc")
        with mock.patch.object(self.win, "_reload_current_page") as reload:
            self.meta._on_lookup_done(
                self.win.tasks.begin("metadata", "x"),
                {"filled": 0, "total": 0, "cancelled": False, "problem": None},
                True,
                [],
            )
        reload.assert_called_once()


@needs_display
class DialogTests(_MetadataCase):
    def dialog(self, rom=None):
        dialog = MetadataDialog(self.win, rom or self.sfc, lookup_runner=inline)
        self.addCleanup(dialog.force_close)
        self.pump()
        return dialog

    def test_entry_points(self):
        with mock.patch.object(library_metadata_module.LibraryMetadata, "open_dialog") as open_dialog:
            self.win.open_metadata_dialog(self.sfc)
        open_dialog.assert_called_once_with(self.sfc)
        dialog = self.win.metadata.open_dialog(self.sfc)
        self.addCleanup(dialog.force_close)
        self.assertIsInstance(dialog, MetadataDialog)
        grid = self.show_with_cards("SFC")
        card = next(iter(grid._bound.values()))
        entries = card_menu_entries(card)
        self.assertEqual(entries[1][:2], (self.said("context.metadata"), "rom.metadata"))
        with mock.patch.object(self.win, "open_metadata_dialog") as opened:
            card._act_metadata(None, None)
        opened.assert_called_once_with(card.rom)
        card.entry = None
        card._act_metadata(None, None)
        self.assertEqual(opened.call_count, 1)

    def test_details_has_a_metadata_row(self):
        from openemux.ui.game_details import GameDetailsDialog

        details = GameDetailsDialog(self.win, self.sfc)
        self.addCleanup(details.force_close)
        with mock.patch.object(self.win, "open_metadata_dialog") as opened:
            row = self._find_row(details, self.said("context.metadata"))
            row.emit("activated")
        opened.assert_called_once_with(self.sfc)

    def _find_row(self, root, title):
        stack = [root.get_child()]
        while stack:
            widget = stack.pop()
            if hasattr(widget, "get_title") and widget.get_title() == title and hasattr(widget, "add_suffix"):
                return widget
            child = widget.get_first_child()
            while child is not None:
                stack.append(child)
                child = child.get_next_sibling()
        raise AssertionError(f"no row {title!r}")

    def test_it_shows_and_saves_the_fields(self):
        self.store.set_fields(self.sfc["path"], {"developer": "Square", "hack_author": "Me", "notes": "Hi"})
        dialog = self.dialog()
        self.assertEqual(dialog.rows["developer"].get_text(), "Square")
        self.assertTrue(dialog.hack_expander.get_expanded())
        self.assertEqual(dialog.values()["notes"], "Hi")
        dialog.rows["region"].set_text("Japan")
        dialog.rows["developer"].set_text("")
        with mock.patch.object(self.meta, "refresh_rom") as refresh:
            dialog.save_button.emit("clicked")
        refresh.assert_called_once_with(self.sfc)
        self.assertEqual(self.store.get(self.sfc["path"]), {"region": "Japan", "hack_author": "Me", "notes": "Hi"})

    def test_cancel_keeps_nothing(self):
        dialog = self.dialog()
        self.assertFalse(dialog.hack_expander.get_expanded())
        dialog.rows["region"].set_text("Japan")
        dialog.cancel_button.emit("clicked")
        self.assertEqual(self.store.get(self.sfc["path"]), {})

    def test_rename_goes_through_the_existing_rename(self):
        dialog = self.dialog()
        with mock.patch.object(self.win, "_rename_rom_from_ui") as rename:
            dialog._rename()
        rename.assert_called_once_with(self.sfc)

    def test_the_file_facts(self):
        dialog = self.dialog()
        self.assertEqual(len(dialog.crc_row.get_subtitle()), 8)
        self.assertEqual(len(dialog.md5_row.get_subtitle()), 32)
        dialog._show_hashes(None, None)
        self.assertEqual(dialog.crc_row.get_subtitle(), self.said("metadata.fact.unknown"))
        dialog._closed = True
        self.assertFalse(dialog._show_hashes("X", "Y"))
        self.assertEqual(_size_text(0), "0 B")
        self.assertEqual(_size_text(2048), "2.0 KB")
        self.assertEqual(_size_text(3 * 1024 ** 3), "3.0 GB")

    def test_facts_of_a_missing_file_and_a_played_game(self):
        self.win.play_history.record_launch(self.sfc["path"])
        gone = dict(self.sfc, path=self.sfc["path"] + ".gone")
        self.win.play_history.record_launch(gone["path"])
        dialog = self.dialog(gone)
        self.assertEqual(dialog.crc_row.get_subtitle(), self.said("metadata.fact.unknown"))

    def test_lookup_status_lines(self):
        cases = [
            (None, "metadata.lookup.hint"),
            ({"status": "found", "by": "checksum"}, "metadata.lookup.by_checksum"),
            ({"status": "found", "by": "name"}, "metadata.lookup.by_name"),
            ({"status": "not_found"}, "metadata.lookup.not_found"),
            ({"status": "error"}, "metadata.lookup.error"),
        ]
        with self.settings(ON):
            for record, key in cases:
                with mock.patch.object(self.store, "lookup", return_value=record):
                    dialog = self.dialog()
                self.assertEqual(dialog.lookup_row.get_subtitle(), self.said(key), record)
                self.assertTrue(dialog.lookup_button.get_sensitive())
        with self.settings({"providers": []}):
            dialog = self.dialog()
        self.assertEqual(dialog.lookup_row.get_subtitle(), self.said("metadata.lookup.off"))
        self.assertFalse(dialog.lookup_button.get_sensitive())

    def test_look_up_again_asks_then_replaces(self):
        self.store.set_fields(self.sfc["path"], {"developer": "Mine"})
        with self.settings(ON):
            dialog = self.dialog()
            confirm = dialog.confirm_lookup()
            self.addCleanup(confirm.force_close)
            with mock.patch.object(dialog, "start_lookup") as start:
                dialog._on_confirm_response(confirm, "cancel")
                start.assert_not_called()
                dialog._on_confirm_response(confirm, "replace")
                start.assert_called_once()
            dialog.rows["region"].set_text("Typed")
            answer = ({"developer": "Square", "notes": "From SS"}, "checksum", "ok")
            with mock.patch.object(metadata_lookup.screenscraper, "lookup_game_metadata", return_value=answer):
                dialog.start_lookup()
                self.pump()
        self.assertEqual(dialog.rows["developer"].get_text(), "Square")
        self.assertEqual(dialog.rows["region"].get_text(), "Typed")
        self.assertEqual(dialog.values()["notes"], "From SS")
        # Nothing is kept until Save: Cancel still throws it all away.
        self.assertEqual(self.store.get(self.sfc["path"]), {"developer": "Mine"})
        self.assertEqual(self.store.lookup(self.sfc["path"])["status"], "found")
        dialog.cancel_button.emit("clicked")
        self.assertEqual(self.store.get(self.sfc["path"]), {"developer": "Mine"})

    def test_a_lookup_that_crashes_or_ends_after_closing(self):
        with self.settings(ON):
            dialog = self.dialog()
            with mock.patch.object(metadata_lookup, "fetch_fields", side_effect=RuntimeError("bug")):
                with self.assertLogs(dialog_module.logger, "ERROR"):
                    dialog.start_lookup()
                self.pump()
            dialog.present(self.win)
            self.pump()
            dialog.close()
            self.pump()
            self.assertTrue(dialog._closed)
            self.assertFalse(dialog._on_lookup_done({"developer": "x"}, None))

    def test_the_default_runner_uses_a_thread(self):
        with mock.patch.object(dialog_module.threading, "Thread") as thread:
            dialog = MetadataDialog(self.win, self.sfc)
            self.addCleanup(dialog.force_close)
        thread.return_value.start.assert_called()

    def test_the_controller_default_runner_uses_a_thread(self):
        with mock.patch.object(library_metadata_module.threading, "Thread") as thread:
            controller = library_metadata_module.LibraryMetadata(self.win)
            controller._start_thread(lambda: None)
        thread.return_value.start.assert_called_once()


if __name__ == "__main__":
    unittest.main()
