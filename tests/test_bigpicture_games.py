"""Big Picture's pages: the games, a game's details, Recent, Import (issues 957, 975)."""

# Builds real windows through tests.window_harness (via BigPictureCase): CI runs this
# module in the windowed process, with the other window tests.

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.bigpicture_harness import BigPictureCase
from tests.gtk_display import HAVE_DISPLAY, needs_display

if HAVE_DISPLAY:
    from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango

    from openemux.core import library_facets
    from openemux.core.play_history import RECENT_LIMIT
    from openemux.ui.bigpicture import file_browser as browser_module
    from openemux.ui.bigpicture import recent as recent_module
    from openemux.ui.scopes import ALL_CONSOLES_ID, FAVORITES_ID, RECENT_ID


@needs_display
class TheGamesPage(BigPictureCase):
    def open(self, scope="SFC"):
        self.show()
        self.shell.open_library(scope)
        self.pump()
        return self.shell.library

    def test_the_heading_the_strip_and_the_view(self):
        games = self.open("SFC")
        self.assertEqual(games.title_label.get_label(), self.win.sidebar.label_for("SFC"))
        self.assertEqual(games.count_label.get_label(), self.said("header.subtitle.games", count=2))
        # The strip: All, then the consoles; never Recent nor a collection.
        self.assertEqual(games.strip_scopes()[0], ALL_CONSOLES_ID)
        self.assertNotIn(RECENT_ID, games.strip_tiles)
        self.assertEqual(games.strip_tiles[ALL_CONSOLES_ID].label.get_label(),
                         self.said("big_picture.games.all").upper())
        self.assertEqual(games.strip_tiles["SFC"].label.get_label(), "SNES")
        self.assertTrue(games.strip_tiles["SFC"].has_css_class("bp-current"))
        self.assertFalse(games.strip_tiles["FC"].has_css_class("bp-current"))
        self.assertTrue(games.segments.buttons["cartridge"].has_css_class("bp-current"))
        games.select_scope(ALL_CONSOLES_ID)
        self.pump()
        self.assertEqual(games.title_label.get_label(), self.said("big_picture.shelf.all_games"))
        self.assertTrue(games.strip_tiles[ALL_CONSOLES_ID].has_css_class("bp-current"))
        games.strip_tiles["FC"].emit("clicked")
        self.pump()
        self.assertEqual(self.win.current_console, "FC")
        self.assertEqual(games.count_label.get_label(), self.said("header.subtitle.one_game"))
        self.assertTrue(games.select_scope("FC"))  # already there

    def test_one_header_row_then_the_strip_then_the_games(self):
        # Issue 1527's single header row, issue 1534's strip under it: back
        # (from Collections only), title, count, Sort, Filter, the view
        # switch, the tasks; then the strip between the triggers' names.
        games = self.open("SFC")
        header = games.header
        for widget in (games.back_button, games.title_label, games.count_label, games.search_label,
                       games.sort_chip, games.filter_chip, games.segments, games.banners):
            self.assertIs(widget.get_parent(), header)
        self.assertTrue(header.has_css_class("bp-games-header"))
        self.assertTrue(games.title_label.has_css_class("bp-title"))
        self.assertFalse(hasattr(games, "facet_chips"))
        self.assertFalse(hasattr(games, "console_chips"))
        self.assertTrue(games.banners.compact)
        self.assertEqual(games.banners.get_orientation(), Gtk.Orientation.HORIZONTAL)
        self.assertIs(games.prev_glyph.get_parent(), games.strip)
        self.assertIs(games.next_glyph.get_parent(), games.strip)
        self.wait_for_layout(games.strip, header)
        ok, header_bounds = header.compute_bounds(games.body)
        ok2, strip_bounds = games.strip.compute_bounds(games.body)
        ok3, games_bounds = games.content_host.compute_bounds(games.body)
        self.assertTrue(ok and ok2 and ok3)
        self.assertGreaterEqual(strip_bounds.get_y(), header_bounds.get_y() + header_bounds.get_height())
        self.assertGreaterEqual(games_bounds.get_y(), strip_bounds.get_y() + strip_bounds.get_height())
        # Not pushed from Collections: no way back but B.
        self.assertFalse(games.back_button.get_visible())

    def test_every_strip_tile_shows_its_art(self):
        from openemux.ui.bigpicture.widgets import PixelIcon

        games = self.open("SFC")
        art = games.strip_tiles["SFC"].get_child().get_first_child()
        self.assertIsInstance(art, PixelIcon)
        glyph = games.strip_tiles[ALL_CONSOLES_ID].get_child().get_first_child()
        self.assertIsInstance(glyph, Gtk.Image)
        self.assertEqual(glyph.get_icon_name(), "view-grid-symbolic")
        self.assertTrue(glyph.has_css_class("bp-chip-glyph"))

    def test_a_console_with_no_art_takes_its_symbolic_icon(self):
        from openemux.core.systems import get_icon_name
        from openemux.ui.bigpicture import games as games_module

        games = self.open("SFC")
        games._strip_ids = None  # the strip is rebuilt, this time with no art
        with mock.patch.object(games_module, "console_art_textures", return_value=[]):
            games.sync()
        icon = games.strip_tiles["SFC"].get_child().get_first_child()
        self.assertIsInstance(icon, Gtk.Image)
        self.assertEqual(icon.get_icon_name(), get_icon_name("SFC"))

    def test_a_collection_has_its_own_heading_and_a_way_back(self):
        self.win._toggle_favorite_from_ui(self.rom("SFC"))
        self.pump()
        slug = self.win.collection_manager.create("Couch")
        self.win.collection_manager.add(slug, [self.rom("SFC")["path"]])
        self.win.refresh_library(force=True)
        self.pump()
        self.show()
        shell = self.shell
        shell.switch_tab("collections")
        self.pump()
        shell.open_collection(FAVORITES_ID)
        self.pump()
        games = shell.library
        self.assertIs(self.visible_page(), games)
        self.assertEqual(shell.tab, "collections")
        self.assertEqual(games.title_label.get_label(), self.win.sidebar.label_for(FAVORITES_ID))
        self.assertTrue(games.back_button.get_visible())
        self.assertEqual(games.back_button.get_label(), self.said("big_picture.games.back_collections"))
        # A collection is not on the strip: no tile is current.
        self.assertFalse(any(tile.has_css_class("bp-current") for tile in games.strip_tiles.values()))
        g = dict(self.win.navigation.glyphs(), sort="Menu", select="A", triggers="LT/RT")
        self.assertEqual(games.grid_hints(g, self.win.t)[-1][1], self.said("big_picture.hints.collections"))
        playlist = next(scope for scope in shell.library_scopes() if scope.startswith("col:"))
        games.select_scope(playlist)
        self.pump()
        self.assertEqual(games.title_label.get_label(), "Couch")
        # The back link pops to Collections; the page forgets where it came from.
        games.back_button.emit("clicked")
        self.pump()
        self.assertIs(self.visible_page(), shell._collections)
        self.assertFalse(games.back_button.get_visible())
        # From a collection, RT goes to the first console, LT to the last.
        shell.open_collection(FAVORITES_ID)
        self.pump()
        self.assertTrue(games.step_strip(-1))
        self.assertEqual(self.win.current_console, games.strip_scopes()[-1])
        games.select_scope(FAVORITES_ID)
        self.assertTrue(games.step_strip(1))
        self.assertEqual(self.win.current_console, ALL_CONSOLES_ID)

    def test_the_triggers_walk_the_strip_and_the_focus_stays_in_the_grid(self):
        games = self.open("SFC")
        ids = games.strip_scopes()
        index = ids.index("SFC")
        grid = self.win.pages.grid_for("SFC")
        self.pump_until(lambda: grid.card_for(grid.entries()[0]) is not None)
        grid.focus_first_card()
        self.pump()
        with mock.patch.object(self.win.navigation, "_cmd_focus_grid") as focus_grid:
            self.assertTrue(self.shell.step_strip(1))
            self.pump()
        focus_grid.assert_called()
        self.assertEqual(self.win.current_console, ids[(index + 1) % len(ids)])
        self.assertTrue(games.strip_tiles[self.win.current_console].has_css_class("bp-current"))
        self.assertTrue(self.shell.step_strip(-1))
        self.pump()
        self.assertEqual(self.win.current_console, "SFC")
        # The press reaches the strip through the navigator, from the grid.
        self.press("next_section")
        self.assertEqual(self.win.current_console, ids[(index + 1) % len(ids)])
        self.press("prev_section")
        self.assertEqual(self.win.current_console, "SFC")
        # Off the grid the focus is left where it is.
        games.sort_chip.grab_focus()
        with mock.patch.object(self.win.navigation, "_cmd_focus_grid") as focus_grid:
            self.assertTrue(games.step_strip(1))
            self.pump()
        focus_grid.assert_not_called()
        with mock.patch.object(games, "strip_scopes", return_value=[self.win.current_console]):
            self.assertFalse(games.step_strip(1))
        with mock.patch.object(games, "strip_scopes", return_value=[]):
            self.assertFalse(games.step_strip(1))
        unallocated = mock.Mock()
        unallocated.get_allocation.return_value = mock.Mock(width=0)
        self.assertIsNone(games._scroll_tile_into_view(unallocated))
        # The shoulders still walk the tabs from the Library.
        self.assertTrue(self.shell.step_console(1))
        self.pump()
        self.assertEqual(self.shell.tab, "collections")
        # And the triggers do nothing off the Library.
        self.assertFalse(self.shell.step_strip(1))

    def test_the_sort_chip_opens_the_desktops_orders(self):
        games = self.open("SFC")
        self.assertEqual(
            games.sort_chip.get_label(),
            self.said("big_picture.games.sort", name=self.win.metadata.sort_label(self.win._sort_order)),
        )
        games.sort_chip.emit("clicked")
        self.pump()
        chooser = self.shell._chooser
        self.assertIs(self.visible_page(), chooser)
        ids = [row.option_id for row in chooser.rows]
        self.assertEqual(ids, list(self.win._sort_orders_for_scope()))
        other = next(order for order in ids if order != self.win._sort_order)
        next(row for row in chooser.rows if row.option_id == other).emit("clicked")
        self.pump()
        self.assertEqual(self.win._sort_order, other)
        # The desktop's Sort menu checks the same order.
        self.assertEqual(self.win.lookup_action("sort-order").get_state().get_string(), other)
        self.assertIs(self.visible_page(), games)
        self.assertEqual(
            games.sort_chip.get_label(),
            self.said("big_picture.games.sort", name=self.win.metadata.sort_label(other)),
        )
        # Menu (Start) on the games lands on the chip.
        self.assertTrue(games.focus_header())
        self.assertIs(self.focus_widget(), games.sort_chip)

    def test_the_filter_chooser_counts_and_filters(self):
        games = self.open("SFC")
        rom = self.rom("SFC")
        self.win._toggle_favorite_from_ui(rom)
        self.pump()
        games.sync()
        self.assertEqual(games.filter_chip.get_label(),
                         self.said("big_picture.games.filter", name=self.said("big_picture.games.all")))
        self.assertFalse(games.filter_chip.is_on())
        self.assertIsNone(games.facet_filter())
        games.filter_chip.emit("clicked")
        self.pump()
        chooser = self.shell._chooser
        self.assertIs(self.visible_page(), chooser)
        rows = {row.option_id: row for row in chooser.rows}
        self.assertEqual(list(rows)[0], "all")
        self.assertNotIn(library_facets.HAS_ACHIEVEMENTS, rows)
        self.assertEqual(
            rows[library_facets.FAVORITES].title_label.get_label(),
            self.said("big_picture.facet.count", name=self.said("big_picture.facet.favorites"), count=1),
        )
        self.assertTrue(rows["all"].has_css_class("bp-current"))
        # A row toggles its facet and the chooser stays open.
        rows[library_facets.FAVORITES].emit("clicked")
        self.pump()
        self.assertIs(self.visible_page(), chooser)
        self.assertTrue(rows[library_facets.FAVORITES].has_css_class("bp-current"))
        self.assertFalse(rows["all"].has_css_class("bp-current"))
        self.assertEqual(games.filter_chip.get_label(),
                         self.said("big_picture.games.filter", name=self.said("big_picture.facet.favorites")))
        self.assertTrue(games.filter_chip.is_on())
        grid = self.win.pages.grid_for("SFC")
        self.assertTrue(self.pump_until(lambda: grid.count() == 1))
        key, predicate = games.facet_filter()
        self.assertTrue(predicate(rom))
        self.assertFalse(predicate(self.rom("SFC", 1)))
        self.assertEqual(self.shell.facet_filter()[0], key)
        self.assertFalse(games.set_facets({library_facets.FAVORITES}))  # no change
        rows[library_facets.NEVER_PLAYED].emit("clicked")
        self.pump()
        self.assertEqual(games.filter_chip.get_label(), self.said("big_picture.games.filter_count", count=2))
        # All turns every facet off.
        rows["all"].emit("clicked")
        self.pump()
        self.assertEqual(games.active_facets, frozenset())
        self.assertTrue(rows["all"].has_css_class("bp-current"))
        self.assertTrue(self.pump_until(lambda: grid.count() == 2))
        # B closes it.
        self.press("back")
        self.assertIs(self.visible_page(), games)
        # A star given with a facet on reaches the games, not only the count.
        games.set_facets({library_facets.FAVORITES})
        other = self.rom("SFC", 1)
        self.win._toggle_favorite_from_ui(other)
        self.pump()
        self.assertTrue(self.pump_until(lambda: grid.count() == 2))
        self.win._toggle_favorite_from_ui(other)
        self.pump()
        self.assertTrue(self.pump_until(lambda: grid.count() == 1))
        # Leaving the mode drops the filter.
        games.toggle_facet(library_facets.NEVER_PLAYED)
        self.leave()
        self.assertEqual(games.active_facets, frozenset())
        self.assertIsNone(self.shell.facet_filter())

    def test_the_playing_facet(self):
        # Issue 1171: the games whose status is Playing.
        games = self.open("SFC")
        rom = self.rom("SFC")
        self.win.set_play_status([rom], "playing")
        self.pump()
        games.sync()
        self.assertEqual(games.facet_counts()[library_facets.PLAYING], 1)
        games.toggle_facet(library_facets.PLAYING)
        _key, predicate = games.facet_filter()
        self.assertTrue(predicate(rom))
        self.assertFalse(predicate(self.rom("SFC", 1)))

    def test_the_facts_without_a_grid(self):
        games = self.open("SFC")
        with mock.patch.object(self.win.pages, "grid_for", return_value=None):
            self.assertEqual(games._scope_roms(), [])

    def test_the_view_switch_is_big_pictures_own(self):
        games = self.open("SFC")
        desktop_view = self.config.get_display_settings("SFC")["view_mode"]
        self.assertFalse(games.set_view("cartridge"))
        games.segments.buttons["list"].emit("clicked")
        self.pump()
        self.assertEqual(self.config.get_big_picture_settings()["view_mode"], "list")
        self.assertEqual(self.win.display_settings_for("SFC")["view_mode"], "list")
        self.assertTrue(games.segments.buttons["list"].has_css_class("bp-current"))
        self.assertEqual(self.config.get_display_settings("SFC")["view_mode"], desktop_view)
        games.set_view("cover")
        self.assertEqual(games._art_kind({"console": "SFC"}), "covers")
        games.set_view("cartridge")
        self.assertEqual(games._art_kind({"console": "SFC"}), "labels")
        # A game case's window holds the cover (issue 1415).
        self.assertEqual(games._art_kind({"console": "PS2"}), "covers")
        games.set_view("cover")
        self.leave()
        self.assertEqual(self.win.display_settings_for("SFC")["view_mode"], desktop_view)

    def focused_path(self):
        item = self.win._focused_rom_item()
        return item.rom.get("path") if item is not None else None

    def test_the_games_take_the_whole_width(self):
        # Issue 975: no detail pane beside the games, the grid at 200%.
        games = self.open("SFC")
        self.assertFalse(hasattr(games, "pane"))
        column = games.content_host.get_parent()
        self.assertIs(column.get_parent(), games.body)
        self.assertIsNone(column.get_next_sibling())
        self.assertTrue(column.get_hexpand())
        self.assertEqual(self.win.pages.grid_for("SFC").zoom, 2.0)

    def test_a_opens_the_details_page_and_b_comes_back_to_the_game(self):
        games = self.open("SFC")
        grid = self.win.pages.grid_for("SFC")
        self.pump_until(lambda: grid.card_for(grid.entries()[1]) is not None)
        second = grid.visible_entries()[1].rom
        grid.remember_path(second["path"])
        grid.focus_restore()
        self.pump()
        self.assertEqual(self.focused_path(), second["path"])
        self.press("confirm")
        details = self.shell._details
        self.assertIs(self.visible_page(), details)
        self.assertEqual(details.rom["path"], second["path"])
        self.assertEqual(self.shell.context_for(self.focus_widget()), "bp-pane")
        self.press("back")
        self.assertIs(self.visible_page(), games)
        self.assertEqual(self.focused_path(), second["path"])
        # LB/RB walked the page to another game: B lands on that one.
        self.press("confirm")
        self.assertTrue(details.step_section(1))
        other = details.rom["path"]
        self.assertNotEqual(other, second["path"])
        self.press("back")
        self.assertIs(self.visible_page(), games)
        self.assertEqual(self.focused_path(), other)
        # Escape, the keyboard's B, does the same (issue 1535: no back link on the card).
        self.press("confirm")
        self.assertIs(self.visible_page(), details)
        self.shell.handle_back()
        self.pump()
        self.assertIs(self.visible_page(), games)
        self.assertEqual(self.focused_path(), other)

    def test_the_returned_game_survives_every_focus_pass(self):
        # The idle after the pop and the page's ``shown`` both put the focus
        # back: both must land on the game the details page showed.
        games = self.open("SFC")
        grid = self.win.pages.grid_for("SFC")
        self.pump_until(lambda: grid.card_for(grid.entries()[1]) is not None)
        first, second = (entry.rom["path"] for entry in grid.visible_entries()[:2])
        grid.remember_path(first)
        self.assertTrue(games.return_to(second))
        for _ in range(2):
            self.assertTrue(games.focus_default())
            self.pump()
            self.assertEqual(self.focused_path(), second)
        # A game the grid does not show leaves its memory alone.
        self.assertFalse(games.return_to("/not/in/the/grid"))
        self.assertTrue(games.focus_default())
        self.pump()
        self.assertEqual(self.focused_path(), second)
        with mock.patch.object(self.win, "_visible_grid", return_value=None):
            self.assertFalse(games.return_to(first))

    def test_all_games_returns_to_the_group_showing_the_game(self):
        games = self.open(ALL_CONSOLES_ID)
        group = self.win.pages.grid_for(ALL_CONSOLES_ID)
        grids = group.grids()
        self.assertGreater(len(grids), 1)
        grids[0].focus_first_card()
        self.pump()
        last = grids[-1].visible_entries()[0].rom["path"]
        self.assertTrue(games.return_to(last))
        self.assertFalse(grids[0].has_focus_memory())
        self.assertTrue(grids[-1].has_focus_memory())

    def test_a_removed_game_closes_its_details_page(self):
        self.open("SFC")
        rom = self.rom("SFC")
        self.shell.show_game(rom)
        self.pump()
        self.assertIs(self.visible_page(), self.shell._details)
        self.shell.forget_games({"/somewhere/else"})
        self.assertIs(self.visible_page(), self.shell._details)
        with mock.patch("openemux.ui.window.delete_rom"):
            self.win._delete_roms([rom])
        self.pump()
        self.assertIsNot(self.visible_page(), self.shell._details)
        # Elsewhere than the games page, a game opens its page all the same.
        self.shell.go_home()
        self.pump()
        self.shell.show_game(self.rom("SFC"))
        self.pump()
        self.assertIs(self.visible_page(), self.shell._details)

    def test_y_opens_the_options_sheet(self):
        games = self.open("SFC")
        rom = self.rom("SFC")
        games.open_options(rom)
        self.pump()
        chooser = self.shell._chooser
        self.assertIs(self.visible_page(), chooser)
        self.assertEqual([row.option_id for row in chooser.rows],
                         ["share", "share_saves", "rename", "artwork", "core", "playlists", "remove"])
        with mock.patch.object(self.win, "share_roms") as share:
            next(row for row in chooser.rows if row.option_id == "share").emit("clicked")
            self.pump()
        share.assert_called_once()
        games.open_options(rom)
        self.pump()
        with mock.patch.object(self.win, "_confirm_delete_roms") as delete:
            next(row for row in self.shell._chooser.rows if row.option_id == "remove").emit("clicked")
            self.pump()
        delete.assert_called_once()

    def _grid_focus_that_misses(self, games, misses):
        """``_cmd_focus_grid`` as on a grid whose cards are not built yet."""
        real = self.win.navigation._cmd_focus_grid
        calls = []

        def focus_grid():
            calls.append(1)
            if misses is None or len(calls) <= misses:
                return None
            return real()

        return mock.patch.object(self.win.navigation, "_cmd_focus_grid", side_effect=focus_grid), calls

    def test_the_games_take_the_focus_once_their_cards_exist(self):
        games = self.open("SFC")
        games.FOCUS_RETRY_MS = 5
        patch, calls = self._grid_focus_that_misses(games, 3)
        with patch:
            games.sort_chip.grab_focus()
            self.assertTrue(games._focus_games())
            self.assertTrue(games._focus_retry)
            # Asked again meanwhile: the retry already running goes on alone.
            games._retry_games_focus()
            self.assertTrue(self.pump_until(lambda: games._focus_retry == 0))
        self.assertTrue(games._games_have_focus())
        self.assertEqual(len(calls), 4)

    def test_the_focus_retry_never_takes_the_focus_back(self):
        games = self.open("SFC")
        games.FOCUS_RETRY_MS = 5
        patch, _calls = self._grid_focus_that_misses(games, None)
        with patch:
            games.sort_chip.grab_focus()
            games._focus_games()
            games.filter_chip.grab_focus()
            self.assertTrue(self.pump_until(lambda: games._focus_retry == 0))
        self.assertIs(self.focus_widget(), games.filter_chip)

    def test_the_focus_retry_gives_up(self):
        games = self.open("SFC")
        games.FOCUS_RETRY_MS = 5
        games.FOCUS_RETRIES = 3
        patch, calls = self._grid_focus_that_misses(games, None)
        with patch:
            games.sort_chip.grab_focus()
            games._focus_games()
            self.assertTrue(self.pump_until(lambda: games._focus_retry == 0))
        self.assertEqual(len(calls), 4)
        self.assertIs(self.focus_widget(), games.sort_chip)

    def test_the_focus_lands_on_the_strip_when_there_are_no_games(self):
        games = self.open("SFC")
        with mock.patch.object(self.win.pages, "grid_for", return_value=None):
            self.assertTrue(games.focus_default())
            self.assertIs(self.focus_widget(), games.strip_tiles["SFC"])
            # Down from the strip, with no games: it stays.
            self.assertTrue(games._strip_move("down", self.focus_widget()))
            self.assertIs(self.focus_widget(), games.strip_tiles["SFC"])
        with mock.patch.object(self.win.pages, "grid_for", return_value=None), mock.patch.object(
            games, "strip_tiles", {}
        ):
            self.assertTrue(games.focus_default())
            self.assertIs(self.focus_widget(), games.sort_chip)
            self.assertTrue(games.focus_above_grid())
            self.assertIs(self.focus_widget(), games.sort_chip)
        # A scope off the strip: Up from the games takes the strip's first tile.
        with mock.patch.object(self.win, "current_console", FAVORITES_ID):
            self.assertTrue(games.focus_above_grid())
        self.assertIs(self.focus_widget(), games.strip_tiles[ALL_CONSOLES_ID])
        # Left and right are GTK's on the header and the strip.
        self.assertFalse(games._header_move("left", None))
        self.assertFalse(games._strip_move("right", None))

    def test_attaching_twice_and_detaching_twice_are_harmless(self):
        games = self.shell.library
        games.attach_content()
        self.assertIs(self.win.content_overlay.get_parent(), games.content_host)
        self.leave()
        games.detach_content()
        self.assertIs(self.win.content_toolbar.get_content(), self.win.content_overlay)

    def test_the_hints(self):
        games = self.open("SFC")
        g = dict(self.win.navigation.glyphs(), search="View", select="A (hold)", sort="Menu", triggers="LT/RT")
        hints = games.hints(g, self.win.t)
        self.assertEqual(hints[1][1], self.said("big_picture.hints.home"))
        self.assertEqual(hints[2], ("LT/RT", self.said("big_picture.hints.console")))
        grid = games.grid_hints(g, self.win.t)
        self.assertEqual(grid[0][1], self.said("big_picture.hints.details"))
        self.assertEqual(grid[2][1], self.said("big_picture.hints.options"))
        self.assertEqual(grid[3], ("LT/RT", self.said("big_picture.hints.console")))
        self.assertEqual(grid[4], ("Menu", self.said("big_picture.hints.sort_filter")))
        self.assertEqual(grid[5], ("A (hold)", self.said("big_picture.hints.select")))
        self.assertEqual(grid[6][1], self.said("big_picture.hints.home"))
        # The keyboard has no Sort key: that hint is left out.
        keys = [label for _glyph, label in games.grid_hints(dict(g, sort=None), self.win.t)]
        self.assertNotIn(self.said("big_picture.hints.sort_filter"), keys)

    def test_the_achievements_facet(self):
        # Issue 1026: offered only while the library shows achievements.
        games = self.open("SFC")
        self.assertNotIn(library_facets.HAS_ACHIEVEMENTS, games.shown_facets())
        from openemux.core.achievements_cache import Progress

        achievements = self.win.achievements
        achievements._enabled = True
        patcher = mock.patch.object(
            achievements, "progress_for",
            side_effect=lambda path: Progress(1, 40, 15, 0) if path == self.rom("SFC")["path"] else None,
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        games.sync_facets()
        self.assertIn(library_facets.HAS_ACHIEVEMENTS, games.shown_facets())
        self.assertEqual(games.facet_counts()[library_facets.HAS_ACHIEVEMENTS], 1)
        # On while achievements go off: the facet nobody could pick lets go.
        games.toggle_facet(library_facets.HAS_ACHIEVEMENTS)
        self.assertIn(library_facets.HAS_ACHIEVEMENTS, games.active_facets)
        achievements._enabled = False
        games.sync_facets()
        self.assertNotIn(library_facets.HAS_ACHIEVEMENTS, games.active_facets)
        achievements._enabled = True


@needs_display
class TheSearch(BigPictureCase):
    def test_the_keyboard_types_into_the_search_box(self):
        self.show()
        self.shell.open_library("SFC")
        self.pump()
        games = self.shell.library
        self.assertTrue(self.shell.open_search())
        self.pump()
        self.assertTrue(self.shell.search_open)
        self.win.search_button.set_active(False)
        self.shell.osk.type_char("C")
        self.assertEqual(self.win.search_entry.get_text(), "c")
        self.assertTrue(self.win.search_button.get_active())
        self.assertTrue(games.search_label.get_visible())
        self.assertEqual(games.search_label.get_label(), self.said("big_picture.games.searching", query="c"))
        # A real keyboard types too, while the keyboard shows.
        self.assertTrue(self.shell._on_sheet_key(None, Gdk.KEY_h, 0, 0))
        self.assertEqual(self.win.search_entry.get_text(), "ch")
        self.assertTrue(self.shell._on_sheet_key(None, Gdk.KEY_BackSpace, 0, 0))
        self.assertEqual(self.win.search_entry.get_text(), "c")
        self.assertFalse(self.shell._on_sheet_key(None, Gdk.KEY_h, 0, Gdk.ModifierType.CONTROL_MASK))
        self.assertFalse(self.shell._on_sheet_key(None, Gdk.KEY_Up, 0, 0))
        self.shell.osk.handle_action("search")  # Start: done
        self.pump()
        self.assertFalse(self.shell.search_open)
        # Asked again while open, it closes.
        self.shell.show_search()
        self.assertFalse(self.shell.open_search())
        self.assertFalse(self.shell.search_open)
        # From the Shelf: All games first, then the keyboard.
        self.shell.go_home()
        self.pump()
        self.assertTrue(self.shell.open_search())
        self.pump()
        self.assertIs(self.visible_page(), games)
        self.assertEqual(self.win.current_console, ALL_CONSOLES_ID)
        self.assertTrue(self.shell.search_open)
        self.assertTrue(self.shell.handle_back())
        self.assertFalse(self.shell.search_open)
        # An empty search lets the search button go.
        self.shell.show_search()
        self.shell.osk.clear()
        self.shell.hide_search()
        self.assertFalse(self.win.search_button.get_active())
        self.shell.hide_search()  # already hidden

    def test_a_disabled_search_opens_nothing(self):
        self.win.search_entry.set_sensitive(False)
        try:
            self.assertFalse(self.shell.open_search())
        finally:
            self.win.search_entry.set_sensitive(True)


@needs_display
class TheGameGridOnlyScrollsDown(BigPictureCase):
    """Sideways is the chips', never the games' (issue 954)."""

    LONG = "Zelda no Densetsu - Kamigami no Triforce, a very long title (Japan) (Rev 1)"
    # Short titles first, so the grid measures its columns off a short card
    # and only meets the long one further down -- the order that overflowed.
    library = {
        "SFC": [f"A{i:02d}.sfc" for i in range(30)] + [f"{LONG}.sfc"],
        "GBA": ["Short.gba"],
    }

    def test_a_long_title_never_widens_the_columns_past_the_screen(self):
        self.show()
        self.shell.open_library("SFC")
        grid = self.win.pages.grid_for("SFC")

        def long_card():
            for card in grid._bound.values():
                if card.name_label.get_label().startswith("Zelda"):
                    return card
            return None

        self.assertTrue(self.pump_until(lambda: long_card() is not None and grid.get_width() > 0))
        self.pump()
        card = long_card()
        self.assertLessEqual(
            card.measure(Gtk.Orientation.HORIZONTAL, -1)[0], grid._card_allocation_width()
        )
        adjustment = grid.get_hadjustment()
        self.assertLessEqual(adjustment.get_upper(), adjustment.get_page_size() + 0.5)
        self.assertEqual(adjustment.get_value(), 0)
        self.assertEqual(card.name_label.get_ellipsize(), Pango.EllipsizeMode.END)

    def test_the_desktop_keeps_its_titles_whole(self):
        self.leave()
        self.assertNotIn("big_picture", self.win.display_settings_for("SFC"))
        grid = self.show_with_cards("SFC")
        card = next(iter(grid._bound.values()))
        self.assertEqual(card.name_label.get_ellipsize(), Pango.EllipsizeMode.NONE)


def launch_all(history, *paths):
    """Launch the games at ``paths`` one after the other: the last one is the newest."""
    with mock.patch.object(history, "_clock", side_effect=range(1, len(paths) + 1)):
        for path in paths:
            history.record_launch(path)


@needs_display
class TheRecentTab(BigPictureCase):
    def test_nothing_played_shows_the_empty_state(self):
        self.show()
        page = self.shell.open_recent()
        self.pump()
        self.assertEqual(page.rows, [])
        self.assertTrue(page.empty.get_visible())
        self.assertTrue(page.focus_default())
        self.assertEqual(page.hints(self.win.navigation.glyphs(), self.win.t)[0][1],
                         self.said("big_picture.hints.details"))

    def listed(self):
        """The paths on the page, top to bottom."""
        page = self.shell.open_recent()
        self.pump()
        return [row.rom["path"] for row in page.rows]

    def desktop_listed(self):
        self.win.pages.ensure_recent_loaded()
        return [entry.rom["path"] for entry in self.win.pages.grid_for(RECENT_ID).entries()]

    def test_the_played_games_newest_first_and_a_opens_one(self):
        chrono, metroid, nes = self.rom("SFC"), self.rom("SFC", 1), self.rom("FC")
        # Neither the names' order nor its reverse.
        launch_all(self.win.play_history, metroid["path"], chrono["path"], nes["path"])
        self.show()
        page = self.shell.open_recent()
        self.pump()
        newest_first = [nes["path"], chrono["path"], metroid["path"]]
        self.assertEqual([row.rom["path"] for row in page.rows], newest_first)
        self.assertEqual(self.desktop_listed(), newest_first)
        self.assertFalse(page.empty.get_visible())
        self.assertTrue(page.focus_default())
        self.assertIs(self.focus_widget(), page.rows[0])
        page.refresh()  # rebuilt over the rows it had
        self.assertEqual([row.rom["path"] for row in page.rows], newest_first)
        page.rows[0].emit("clicked")
        self.pump()
        self.assertIs(self.visible_page(), self.shell._details)
        with mock.patch.object(page, "refresh") as refresh:
            self.shell.on_library_changed()
        refresh.assert_called_once()

    def test_older_games_take_the_places_of_the_ones_whose_file_is_gone(self):
        # Issue 1487: the twelve newest are gone, and the page was empty.
        gone = [f"{self.rom('SFC')['path']}.gone{index}" for index in range(RECENT_LIMIT)]
        launch_all(self.win.play_history, self.rom("SFC", 1)["path"], self.rom("SFC")["path"], *gone)
        self.show()
        left = [self.rom("SFC")["path"], self.rom("SFC", 1)["path"]]
        self.assertEqual(self.listed(), left)
        self.assertEqual(self.desktop_listed(), left)
        self.assertFalse(self.shell._recent.empty.get_visible())

    def test_a_hidden_game_stays_out(self):
        chrono, metroid, nes = self.rom("SFC"), self.rom("SFC", 1), self.rom("FC")
        launch_all(self.win.play_history, metroid["path"], chrono["path"], nes["path"])
        self.show()
        self.win.hidden_games.set_hidden([chrono], True)
        self.pump()
        self.assertEqual(self.listed(), [nes["path"], metroid["path"]])
        self.assertEqual(self.desktop_listed(), [nes["path"], metroid["path"]])

    def test_the_heading_over_recently_played(self):
        # Hiding a console's last game leaves the games page on Recently
        # played. Its heading counted the games whose file is gone too.
        gone = [f"{self.rom('SFC')['path']}.gone{index}" for index in range(3)]
        launch_all(self.win.play_history, self.rom("SFC")["path"], *gone)
        self.win.refresh_library()
        self.show()
        self.shell.open_library("FC")
        self.pump()
        self.win.hidden_games.set_hidden([self.rom("FC")], True)
        self.pump()
        self.assertEqual(self.win.current_console, RECENT_ID)
        self.assertIs(self.visible_page(), self.shell.library)
        games = self.shell.library
        self.assertEqual(games.count_label.get_label(), self.said("header.subtitle.one_game"))
        # The library's own pages carry their name; this one said "__RECENT__".
        self.assertEqual(games.title_label.get_label(), self.said("sidebar.recent"))

    def test_the_picture_is_the_latest_state_or_the_art(self):
        rom = self.rom("SFC")
        states = Path(self.config.get_console_states_dir("SFC"))
        states.mkdir(parents=True, exist_ok=True)
        self.assertIsNone(recent_module.latest_picture(self.win, rom))
        stem = Path(rom["path"]).stem
        (states / f"{stem}.state1").write_text("x")
        png = states / f"{stem}.state1.png"
        pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, 8, 8)
        pixbuf.savev(str(png), "png", [], [])
        self.assertEqual(recent_module.latest_picture(self.win, rom), png)
        row = recent_module.RecentRow(rom, "x", lambda r: None)
        row.show_pixbuf(None)
        self.assertIsNone(row.picture.get_paintable())
        row.show_pixbuf(pixbuf)
        self.assertIsNotNone(row.picture.get_paintable())
        self.assertEqual(recent_module.RecentPage._apply(row, None), GLib.SOURCE_REMOVE)


@needs_display
class TheRecentTabOfALongHistory(BigPictureCase):
    library = {"SFC": [f"Game {index:02d}.sfc" for index in range(RECENT_LIMIT + 3)] if HAVE_DISPLAY else []}

    def test_twelve_games_even_when_a_newer_one_is_gone(self):
        roms = [self.rom("SFC", index)["path"] for index in range(RECENT_LIMIT + 3)]
        launch_all(self.win.play_history, *roms)
        Path(roms[-1]).unlink()
        self.show()
        page = self.shell.open_recent()
        self.pump()
        self.assertEqual([row.rom["path"] for row in page.rows], roms[-2:-2 - RECENT_LIMIT:-1])


@needs_display
class TheImportTab(BigPictureCase):
    def test_the_buttons_and_the_formats(self):
        self.show()
        page = self.shell.open_import()
        self.pump()
        self.assertTrue(page.focus_default())
        self.assertIs(self.focus_widget(), page.files_button)
        labels = [row.extensions_label.get_label() for row in page.format_rows]
        self.assertTrue(all(".zip" in label for label in labels))
        with mock.patch.object(self.win, "receive_games") as receive:
            page.receive_button.emit("clicked")
        receive.assert_called_once()
        with mock.patch.object(self.shell, "open_browser") as open_browser:
            page.files_button.emit("clicked")
            page.folder_button.emit("clicked")
        self.assertEqual([c.args[0] for c in open_browser.call_args_list], ["files", "folder"])
        with mock.patch.object(self.win.imports, "begin") as begin:
            self.assertFalse(page.import_paths([]))
            self.assertTrue(page.import_paths([Path("/x/a.sfc")]))
        begin.assert_called_once_with(["/x/a.sfc"], detect=True)
        self.assertEqual(page.hints(self.win.navigation.glyphs(), self.win.t)[2][1],
                         self.said("big_picture.hints.tabs"))

    def test_a_console_s_icon_prefers_the_soft_grid(self):
        from openemux.ui.bigpicture import import_page
        from openemux.ui.console_icons import ConsolePixelArt

        row = import_page.FormatRow({"id": "SFC", "display_name": "Super Nintendo", "extensions": ["sfc"]})
        icon = row.get_first_child()
        self.assertIsInstance(icon, ConsolePixelArt)
        self.assertTrue(icon.grid)  # issue 1257

    def test_a_console_without_an_icon_gets_the_generic_one(self):
        from openemux.ui.bigpicture import import_page

        with mock.patch.object(import_page, "console_texture", return_value=None):
            row = import_page.FormatRow({"id": "SFC", "display_name": "Super Nintendo", "extensions": ["sfc"]})
        self.assertIsInstance(row.get_first_child(), Gtk.Image)


@needs_display
class TheFileBrowser(BigPictureCase):
    def setUp(self):
        super().setUp()
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        root = self.root = Path(self.dir.name)
        (root / "Sub").mkdir()
        (root / "Sub" / "Inner.gba").write_text("x")
        (root / "One.sfc").write_text("x")
        (root / "Two.sfc").write_text("x")
        (root / "notes.txt").write_text("x")

    def open(self, mode):
        self.show()
        picked = []
        page = self.shell.open_browser(mode, picked.append)
        page.open(mode, picked.append, folder=str(self.root))
        self.pump()
        return page, picked

    def test_files_are_marked_and_imported(self):
        page, picked = self.open("files")
        self.assertEqual([row.entry.name for row in page.rows], ["Sub", "One.sfc", "Two.sfc"])
        self.assertEqual(page.path_label.get_label(), str(self.root))
        one, two = page.rows[1], page.rows[2]
        one.emit("clicked")  # A on a file marks it
        self.assertTrue(one.mark.get_visible())
        one.grab_focus()
        self.press("context")  # X unmarks the focused one
        self.assertFalse(one.mark.get_visible())
        self.assertFalse(page.toggle_mark(page.rows[0]))  # a folder is not marked
        self.assertFalse(page.toggle_mark(None))
        two.emit("clicked")
        self.press("favorite")  # Y imports what is marked
        self.assertEqual(picked, [[two.entry.path]])
        self.assertIsNot(self.visible_page(), page)

    def test_y_with_nothing_marked_imports_the_focused_file(self):
        page, picked = self.open("files")
        page.rows[0].grab_focus()
        self.assertFalse(page.confirm())  # a folder
        with mock.patch.object(self.win, "get_focus", return_value=None):
            self.assertFalse(page.confirm())
        page.rows[1].grab_focus()
        self.assertTrue(page.confirm())
        self.assertEqual(picked, [[page.rows[1].entry.path]])

    def test_folders_are_entered_and_b_goes_up_then_closes(self):
        page, picked = self.open("folder")
        self.assertEqual([row.entry.name for row in page.rows], ["Sub"])  # no files when picking a folder
        page.rows[0].emit("clicked")
        self.pump()
        self.assertEqual(page.folder, self.root / "Sub")
        self.assertEqual(page.rows, [])
        self.assertTrue(page.empty.get_visible())
        self.assertFalse(page.focus_default())
        self.press("back")
        self.assertEqual(page.folder, self.root)
        self.assertTrue(self.pump_until(lambda: self.focus_widget() is page.rows[0]))
        # Past where it opened: a download folder is outside the library.
        self.assertTrue(page.handle_back())
        self.assertEqual(page.folder, self.root.parent)
        page.load(self.root)
        hints = page.hints(self.win.navigation.glyphs(), self.win.t)
        self.assertEqual(hints[1][1], self.said("big_picture.browser.import_folder"))
        self.assertTrue(page.on_pad_action("favorite"))
        self.assertEqual(picked, [[self.root]])
        self.assertFalse(page.on_pad_action("range"))

    def test_the_root_has_no_parent_and_the_start_folder(self):
        page, _picked = self.open("files")
        self.assertEqual(page.hints(self.win.navigation.glyphs(), self.win.t)[1][1],
                         self.said("big_picture.browser.mark"))
        page.folder = self.root / "Sub"
        with mock.patch.object(browser_module.pad_browser, "parent", return_value=None):
            self.assertFalse(page.handle_back())
        page.folder = None
        self.assertFalse(page.handle_back())
        page.open("files", None)
        self.assertEqual(page.start, browser_module.pad_browser.start_folder(self.config.get_roms_path()))
        page.mode = "folder"
        self.assertTrue(page.confirm())


if __name__ == "__main__":
    unittest.main()
