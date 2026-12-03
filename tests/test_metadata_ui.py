"""Game metadata in the window: the Table, the dialog, the lookup (issues 1023/1024)."""

import unittest
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.window_harness import WindowCase

if HAVE_DISPLAY:
    from gi.repository import GLib, Gtk

    from openemux.core import metadata_lookup
    from openemux.core.library_view import (
        TABLE_BADGES_WIDTH,
        TABLE_TITLE_FLOOR_CHARS,
        TABLE_TITLE_MIN_CHARS,
        VIEW_MODE_COVER,
        VIEW_MODE_LIST,
    )
    from openemux.ui.card_layout import ColumnWidths, FixedWidthCell, TableCell
    from openemux.ui import library_metadata as library_metadata_module
    from openemux.ui import metadata_dialog as dialog_module
    from openemux.ui.metadata_dialog import MetadataDialog, _size_text
    from openemux.ui.rom_context import card_menu_entries

ON = {"providers": [{"id": "screenscraper", "enabled": True}],
      "screenscraper_devid": "dev", "screenscraper_devpassword": "pw"}


def inline(target, *args):
    target(*args)


def _children(widget):
    child = widget.get_first_child()
    while child is not None:
        yield child
        child = child.get_next_sibling()


def header_buttons(page):
    """The header's sort buttons, Title first, out of its title cell."""
    buttons = []
    child = page.columns.get_first_child()
    while child is not None:
        buttons.append(child.button)
        child = child.get_next_sibling()
    return buttons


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
        labels = [button.label.get_label() for button in header_buttons(page)]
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
        title = header_buttons(page)[0]
        self.assertIsNotNone(title.arrow)
        title.emit("clicked")
        self.assertEqual(self.win._sort_order, "name_asc")
        self.assertEqual(self.meta.sort_label("name_asc"), self.said("sort_order.name_asc"))

    def test_a_column_sort_marks_its_header(self):
        self.table(sort="meta_region_desc")
        page = self.win.pages._pages["SFC"]
        buttons = header_buttons(page)
        self.assertIsNone(buttons[0].arrow)
        self.assertEqual(buttons[1].arrow.get_icon_name(), "go-down-symbolic")
        self.assertIsNone(buttons[2].arrow)

    def test_the_chooser_lists_the_columns_in_display_order(self):
        self.table(columns=("region",))
        box = self.meta.build_column_chooser().get_child()
        if not isinstance(box, Gtk.Box):  # GTK wraps a non-scrollable child in a viewport
            box = box.get_child()
        labels = []
        child = box.get_first_child()
        while child is not None:
            labels.append(child.get_label())
            child = child.get_next_sibling()
        self.assertEqual(labels[:4], [self.said("table.art.cover"), self.said("table.art.cartridge"),
                                      self.said("metadata.field.title"), self.said("metadata.field.subtitle")])
        self.assertEqual(len(labels), 3 + len(self.meta.column_choices()))
        # Title: always on, cannot be turned off.
        self.assertTrue(self.meta.title_check.get_active())
        self.assertFalse(self.meta.title_check.get_sensitive())
        self.assertTrue(self.meta.art_checks["cover"].get_active())
        self.assertFalse(self.meta.art_checks["cartridge"].get_active())
        self.assertTrue(self.meta.column_checks["region"].get_active())
        self.assertFalse(self.meta.column_checks["genre"].get_active())

    def test_toggling_columns_applies_at_once_and_keeps_the_menu(self):
        self.table(columns=())
        self.meta.build_column_chooser()
        with mock.patch.object(self.win, "_populate_view_mode_menu") as rebuild:
            self.meta.column_checks["release_date"].set_active(True)
            self.meta.column_checks["developer"].set_active(True)
        # The menu is not rebuilt (it would close); the page follows each tick.
        rebuild.assert_not_called()
        self.assertEqual(self.win.config_manager.get_table_columns(), ["developer", "release_date"])
        self.assertEqual(self.meta.columns_for({"view_mode": VIEW_MODE_LIST}), ["developer", "release_date"])
        self.meta.column_checks["developer"].set_active(False)
        self.assertEqual(self.win.config_manager.get_table_columns(), ["release_date"])
        # Asking for what already holds changes nothing.
        with mock.patch.object(self.win, "_reload_current_page") as reload:
            self.assertEqual(self.meta.set_column("release_date", True), ["release_date"])
        reload.assert_not_called()
        self.assertEqual(self.meta.toggle_column("release_date"), [])

    def test_cover_and_cartridge_exclude_each_other(self):
        self.table(columns=())
        self.meta.build_column_chooser()
        cover, cartridge = self.meta.art_checks["cover"], self.meta.art_checks["cartridge"]
        with mock.patch.object(self.win, "_reload_current_page") as reload:
            cartridge.set_active(True)
        reload.assert_called_once()
        self.assertFalse(cover.get_active())
        self.assertEqual(self.win.config_manager.get_table_art(), "cartridge")
        cover.set_active(True)
        self.assertFalse(cartridge.get_active())
        self.assertEqual(self.win.config_manager.get_table_art(), "cover")
        # Both off: no art.
        cover.set_active(False)
        self.assertEqual(self.win.config_manager.get_table_art(), "none")
        self.assertEqual(self.meta.art_for({"view_mode": VIEW_MODE_LIST}), "none")
        self.assertIsNone(self.meta.art_for({"view_mode": VIEW_MODE_COVER}))
        # Unticking the one that does not hold the art leaves it alone.
        self.assertEqual(self.meta._on_art_toggled("cartridge", False), "none")

    def test_the_view_menu_registers_the_chooser_in_table_view(self):
        self.win._apply_view_mode(VIEW_MODE_LIST)
        self.win._view_mode_menu_key = None
        with mock.patch.object(self.meta, "build_column_chooser", wraps=self.meta.build_column_chooser) as build:
            self.win._populate_view_mode_menu()
        build.assert_called_once()
        self.win._apply_view_mode(VIEW_MODE_COVER)
        self.win._view_mode_menu_key = None
        with mock.patch.object(self.meta, "build_column_chooser") as build:
            self.win._populate_view_mode_menu()
        build.assert_not_called()

    def test_the_view_menu_is_rebuilt_only_when_what_it_shows_changes(self):
        # Issue 1050: every console click rebuilt the popover, stepper and all.
        self.win._apply_view_mode(VIEW_MODE_COVER)
        self.win._populate_view_mode_menu()
        with mock.patch.object(self.win.view_mode_button, "set_menu_model") as rebuild:
            self.win._populate_view_mode_menu()
        rebuild.assert_not_called()
        self.win._apply_view_mode(VIEW_MODE_LIST)
        with mock.patch.object(self.win.view_mode_button, "set_menu_model") as rebuild:
            self.win._view_mode_menu_key = ("stale",)
            self.win._populate_view_mode_menu()
        rebuild.assert_called_once()

    def test_the_title_column_sits_next_to_the_columns(self):
        grid = self.table(columns=("region",))
        card = next(iter(grid._bound.values()))
        self.assertIsInstance(card.title_cell, TableCell)
        self.assertFalse(card.title_cell.get_hexpand())
        # The spare room goes after the columns, before the badges.
        spacer = card.column_labels[-1][1].get_parent().get_next_sibling()
        self.assertTrue(spacer.get_hexpand())
        minimum, natural, _b, _n = card.title_cell.measure(Gtk.Orientation.HORIZONTAL, -1)
        char = card.title_cell.char_width()
        self.assertGreaterEqual(minimum, round(TABLE_TITLE_MIN_CHARS * char))
        self.assertGreaterEqual(natural, round(TABLE_TITLE_FLOOR_CHARS * char))
        self.assertLess(minimum, natural)
        page = self.win.pages._pages["SFC"]
        cell = page.columns.get_first_child()
        self.assertIsInstance(cell, TableCell)
        self.assertFalse(cell.get_hexpand())
        self.assertTrue(page.art_cell.get_visible())
        self.assertTrue(cell.handle.get_visible())
        # With no column, the title takes the row again, and has no edge to
        # drag: its whole-row width would be saved as its own.
        grid = self.table(columns=())
        card = next(iter(grid._bound.values()))
        self.assertTrue(card.title_cell.get_hexpand())
        self.assertTrue(page.columns.get_first_child().get_hexpand())
        self.assertFalse(page.columns.get_first_child().handle.get_visible())

    def test_header_cells_start_where_the_row_cells_do(self):
        def starts(widgets):
            out = []
            for widget in widgets:
                ok, bounds = widget.compute_bounds(self.win)
                self.assertTrue(ok)
                out.append((round(bounds.origin.x), round(bounds.size.width)))
            return out

        # Wide enough that no row has to shrink its title: with classic
        # scrollbars (CI) the rows have a scrollbar's width less than the
        # header, and a squeezed title gives way differently in each.
        self.win.set_default_size(1800, 900)
        for zoom in (0.5, 1.0, 2.0):
            with self.subTest(zoom=zoom):
                self.win._apply_zoom(zoom)
                grid = self.table(columns=("region", "genre"))
                page = self.win.pages._pages["SFC"]

                def laid_out(grid=grid, page=page):
                    cards = [c for c in grid._bound.values() if c.title_cell.get_width() > 0]
                    return bool(cards) and page.art_cell.get_width() > 0

                self.assertTrue(self.pump_until(laid_out))
                card = next(c for c in grid._bound.values() if c.title_cell.get_width() > 0)
                title, *columns = list(_children(page.columns))
                header = [page.master_check, page.art_cell, title] + columns
                row = [card.select_check, card.cover_overlay, card.title_cell] + [
                    label.get_parent() for _f, label in card.column_labels
                ]
                self.assertEqual(starts(header), starts(row))

    def _laid_out_table(self, columns=("region",)):
        grid = self.table(columns=columns)
        page = self.win.pages._pages["SFC"]

        def ready():
            return any(c.title_cell.get_width() > 0 for c in grid._bound.values())

        self.assertTrue(self.pump_until(ready))
        card = next(c for c in grid._bound.values() if c.title_cell.get_width() > 0)
        return grid, page, card

    def test_dragging_a_header_edge_resizes_header_and_cells(self):
        _grid, page, card = self._laid_out_table()
        title, region = list(_children(page.columns))
        region_cell = card.column_labels[0][1].get_parent()
        start = region.get_width()
        self.meta.begin_resize(region)
        self.assertIsNone(self.meta.resize(region, 0))  # not moved yet
        self.assertEqual(self.meta.resize(region, 60), start + 60)
        self.assertTrue(self.pump_until(lambda: region_cell.get_width() == start + 60))
        self.assertEqual(region.get_width(), start + 60)
        # Nothing saved until the drag ends.
        self.assertEqual(self.win.config_manager.get_table_widths(), {})
        self.meta.resize(region, 60, save=True)
        self.assertEqual(self.win.config_manager.get_table_widths(), {"region": start + 60})
        self.assertIsNone(region.drag_start)
        # A drag that ended is not resumed by a stray update.
        self.assertIsNone(self.meta.resize(region, 30))
        # A drag that comes back to where it started ends at its start width.
        width = region.get_width()
        self.meta.begin_resize(region, 100)
        self.assertEqual(self.meta.resize(region, 130), width + 30)
        self.assertEqual(self.meta.resize(region, 100, save=True), width)
        self.assertEqual(self.win.config_manager.get_table_widths()["region"], width)
        # Never narrower than the minimum.
        self.meta.begin_resize(title)
        self.assertEqual(self.meta.resize(title, -5000, save=True), 48)
        self.assertEqual(self.win.config_manager.get_table_widths()["title"], 48)

    def test_double_click_resets_a_column_and_widths_outlive_the_page(self):
        _grid, page, card = self._laid_out_table()
        _title, region = list(_children(page.columns))
        self.meta.begin_resize(region)
        self.meta.resize(region, 80, save=True)
        saved = self.win.config_manager.get_table_widths()["region"]
        # A rebuilt page (and a restart: the widths come from the config).
        widths = ColumnWidths(self.win.config_manager.get_table_widths())
        self.assertEqual(widths.get("region"), saved)
        _grid, page, card = self._laid_out_table(columns=("region", "genre"))
        cell = dict(card.column_labels)["region"].get_parent()
        self.assertTrue(self.pump_until(lambda: cell.get_width() == saved))
        _title, _genre, region = list(_children(page.columns))
        self.assertEqual(region.column, "region")
        default = self.meta.reset_width(region)
        self.assertEqual(self.win.config_manager.get_table_widths(), {})
        self.assertTrue(self.pump_until(lambda: cell.get_width() == default))
        # The handle's gestures drive the same three steps.
        self.assertIn("col-resize", region.handle.get_cursor().get_name())
        # The pointer is followed in the window's coordinates: the handle
        # moves with the edge it drags.
        from openemux.ui.library_metadata import _drag_x, _window_x

        origin = _window_x(region.handle, 0)
        self.assertGreater(origin, 0)
        gesture = mock.Mock()
        gesture.get_start_point.return_value = (True, 2.0, 1.0)
        self.assertEqual(_drag_x(gesture, region.handle, 10), origin + 12)
        loose = Gtk.Box()
        self.assertEqual(_window_x(loose, 5), 5)
        self.assertEqual(region.handle.get_tooltip_text(), self.said("table.resize"))

    def test_a_resized_title_still_gives_way_in_a_narrow_window(self):
        _grid, _page, card = self._laid_out_table()
        self.meta.widths.set("title", 400)
        minimum, natural = card.title_cell.widths()
        self.assertEqual(natural, 400)
        self.assertEqual(minimum, round(TABLE_TITLE_MIN_CHARS * card.title_cell.char_width()))
        # Agents replace them all at once; the cells follow.
        self.meta.widths.replace({"region": 200})
        self.assertIsNone(self.meta.widths.get("title"))
        self.assertEqual(self.meta.widths.as_dict(), {"region": 200})
        self.assertEqual(card.column_labels[0][1].get_parent().widths(), (200, 200))

    def test_a_cell_lets_go_of_its_child_when_disposed(self):
        label = Gtk.Label()
        cell = TableCell(label, "title", 10, 16)
        self.assertIs(label.get_parent(), cell)
        cell.run_dispose()
        self.assertIsNone(label.get_parent())
        cell.run_dispose()  # twice: nothing left to let go of
        caption = Gtk.Label(label="Select all")
        fixed = FixedWidthCell(caption, 10)
        self.assertEqual(fixed.measure(Gtk.Orientation.HORIZONTAL, -1)[:2], (10, 10))
        fixed.set_width(10)  # unchanged: nothing to redo
        fixed.set_width(4)
        self.assertEqual(fixed.measure(Gtk.Orientation.HORIZONTAL, -1)[:2], (4, 4))
        fixed.run_dispose()
        self.assertIsNone(caption.get_parent())
        fixed.run_dispose()

    def test_no_art_hides_the_column_and_skips_the_decode(self):
        self.win.config_manager.set_table_art("none")
        grid = self.table(columns=("region",))
        page = self.win.pages._pages["SFC"]
        self.assertFalse(page.art_cell.get_visible())
        card = next(iter(grid._bound.values()))
        self.assertFalse(card.art_shown)
        self.assertFalse(card.cover_overlay.get_visible())
        entry = card.entry
        with mock.patch.object(GLib, "idle_add") as idle:
            card._on_cover_fetched(entry, card._generation, entry.rom, "/covers/x.png")
        # The artwork state is still reported; nothing is decoded or applied.
        self.assertEqual(idle.call_count, 1)
        self.assertTrue(entry.has_artwork)

    def test_cartridge_rows_draw_each_games_shell(self):
        self.win.config_manager.set_table_art("cartridge")
        grid = self.table(columns=())
        self.assertTrue(grid._mixed_cartridges)
        self.assertEqual(grid._shadow_pad, 0)
        card = next(iter(grid._bound.values()))
        self.assertTrue(card.art_shown)
        self.assertTrue(card.ctx.cartridge)
        frame = grid._frame_path_for_rom(card.rom)
        self.assertIsNotNone(frame)
        with mock.patch("openemux.ui.rom_card.cartridge_render.render_cartridge", return_value=None) as render:
            card.cartridge_frame_path = frame
            card.entry.composite_key = None
            self.assertIsNone(card._cartridge_pixbuf(card.entry, card.rom, None))
        width = render.call_args.kwargs["width"]
        slot_w, _slot_h = card._cover_target_size()
        self.assertLessEqual(width, slot_w)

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
        with mock.patch.object(self.win, "edit_metadata_for") as opened:
            card._act_metadata(None, None)
        opened.assert_called_once_with(card.rom)
        card.entry = None
        card._act_metadata(None, None)
        self.assertEqual(opened.call_count, 1)

    def test_details_has_a_metadata_row(self):
        from openemux.ui.game_details import GameDetailsDialog

        details = GameDetailsDialog(self.win, self.sfc)
        self.addCleanup(details.force_close)
        with mock.patch.object(details, "open_metadata") as opened, \
                mock.patch.object(self.win, "open_metadata_dialog") as dialog:
            row = self._find_row(details, self.said("context.metadata"))
            row.emit("activated")
        # A page of the details, not a dialog that closes them (issue 1072).
        opened.assert_called_once_with()
        dialog.assert_not_called()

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
        self.assertFalse(dialog.is_dirty())
        dialog.rows["region"].set_text("Japan")
        self.assertTrue(dialog.is_dirty())
        with mock.patch.object(dialog, "close", wraps=dialog.close) as close:
            dialog.cancel_button.emit("clicked")
        close.assert_called_once_with()
        self.assertEqual(self.store.get(self.sfc["path"]), {})

    def test_save_closes_the_dialog(self):
        dialog = self.dialog()
        dialog.rows["region"].set_text("Japan")
        with mock.patch.object(dialog, "close") as close:
            dialog.save_button.emit("clicked")
        close.assert_called_once_with()
        self.assertFalse(dialog.is_dirty())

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


class _InlineThread:
    def __init__(self, target, args=(), daemon=None):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


@needs_display
class DetailsPageTests(_MetadataCase):
    """Issue 1072: from Game details, Metadata is a page of theirs."""

    def setUp(self):
        super().setUp()
        from openemux.ui.game_details import GameDetailsDialog

        patcher = mock.patch.object(dialog_module.threading, "Thread", _InlineThread)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.details = GameDetailsDialog(self.win, self.sfc)
        self.addCleanup(self.details.force_close)
        self.page = self.details.open_metadata()
        self.pump()

    def visible(self):
        return self.details.navigation.get_visible_page()

    def alert(self):
        dialog = self.page.request_back()
        self.addCleanup(dialog.force_close)
        return dialog

    def test_it_is_pushed_over_the_details_with_a_back_button(self):
        self.assertIsInstance(self.page, dialog_module.MetadataPage)
        self.assertIs(self.visible(), self.page)
        self.assertEqual(self.page.get_tag(), "metadata")
        # libadwaita's own ways back would drop the edits without asking.
        self.assertFalse(self.page.get_can_pop())
        self.assertEqual(self.page.back_button.get_tooltip_text(), self.said("metadata.back"))
        self.assertEqual(len(self.page.crc_row.get_subtitle()), 8)

    def test_back_with_nothing_changed_returns_at_once(self):
        self.page.back_button.emit("clicked")
        self.pump()
        self.assertEqual(self.visible().get_tag(), "details")
        self.assertTrue(self.page._closed)

    def test_back_with_edits_asks_and_keep_editing_stays(self):
        self.page.rows["region"].set_text("Japan")
        dialog = self.alert()
        self.assertIsInstance(dialog, dialog_module.Adw.AlertDialog)
        self.assertEqual(dialog.get_heading(), self.said("metadata.discard.heading"))
        self.assertEqual(dialog.get_default_response(), "keep")
        self.assertEqual(dialog.get_close_response(), "keep")
        dialog.emit("response", "keep")
        self.pump()
        self.assertIs(self.visible(), self.page)
        self.assertEqual(self.page.rows["region"].get_text(), "Japan")

    def test_a_second_escape_answers_the_question_instead_of_asking_again(self):
        # Found in the devbox: each Escape stacked another alert.
        self.page.rows["region"].set_text("Japan")
        self.assertTrue(self.page._on_back_key())
        dialog = self.page._asking
        self.addCleanup(dialog.force_close)
        self.assertIsNotNone(dialog)
        self.assertFalse(self.page._on_back_key())
        self.assertIs(self.page.request_back(), dialog)
        dialog.emit("response", "keep")
        self.assertIsNone(self.page._asking)

    def test_escape_in_a_fields_popover_is_the_popovers(self):
        # Code review: the page's capture-phase Escape must not leave the
        # page while a field's menu or emoji chooser is open.
        popover = Gtk.Popover()
        inner = Gtk.Button()
        popover.set_child(inner)
        root = mock.Mock()
        root.get_focus.return_value = inner
        with mock.patch.object(self.page, "get_root", return_value=root), \
                mock.patch.object(self.page, "request_back") as back:
            self.assertFalse(self.page._on_back_key())
            root.get_focus.return_value = None
            self.assertTrue(self.page._on_back_key())
        back.assert_called_once_with()
        with mock.patch.object(self.page, "get_root", return_value=None):
            self.assertFalse(self.page._focus_in_popover())

    def test_discard_returns_without_saving(self):
        self.page.rows["region"].set_text("Japan")
        self.alert().emit("response", "discard")
        self.pump()
        self.assertEqual(self.visible().get_tag(), "details")
        self.assertEqual(self.store.get(self.sfc["path"]), {})

    def test_save_returns_to_the_details_refreshed(self):
        self.page.rows["region"].set_text("Japan")
        with mock.patch.object(self.details, "refresh_hero", wraps=self.details.refresh_hero) as refresh, \
                mock.patch.object(self.meta, "refresh_rom") as cards:
            self.page.save_button.emit("clicked")
            self.pump()
        refresh.assert_called_once_with()
        cards.assert_called_once_with(self.sfc)
        self.assertEqual(self.visible().get_tag(), "details")
        self.assertEqual(self.store.get(self.sfc["path"]), {"region": "Japan"})
        self.assertEqual(self.details.name_label.get_label(), self.sfc["name"])

    def test_escape_and_alt_left_go_through_the_question(self):
        keys = self.page.back_keys
        self.assertEqual(keys.get_propagation_phase(), Gtk.PropagationPhase.CAPTURE)
        triggers = [keys.get_item(i).get_trigger().to_string() for i in range(keys.get_n_items())]
        self.assertEqual(triggers, ["Escape", "<Alt>Left"])
        with mock.patch.object(self.page, "_on_back_key", return_value=True) as back:
            action = keys.get_item(0).get_action()
            self.assertTrue(action.activate(Gtk.ShortcutActionFlags(0), self.page, None))
        back.assert_called_once_with()

    def test_rename_closes_the_details_and_renames(self):
        with mock.patch.object(self.details, "close") as close, \
                mock.patch.object(self.win, "_rename_rom_from_ui") as rename:
            self.page._rename()
        close.assert_called_once_with()
        rename.assert_called_once_with(self.sfc)

    def test_the_pads_back_asks_the_page(self):
        with mock.patch.object(self.win.navigation, "_scope_for", return_value=self.details), \
                mock.patch.object(self.page, "request_back") as back, \
                mock.patch.object(self.details, "close") as close:
            self.win.navigation._cmd_close_dialog()
        back.assert_called_once_with()
        close.assert_not_called()


if __name__ == "__main__":
    unittest.main()
