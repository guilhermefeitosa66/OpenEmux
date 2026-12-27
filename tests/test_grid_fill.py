"""A console page shown for the first time fills on the idle loop (issue 1474).

GTK builds a card for every entry it lays out near the view the moment the
entry reaches the model, and a page used to get all of its entries inside the
click that opened it: 300 to 500 ms of cards before the sidebar could paint
the new selection. The page now goes on screen with its grid empty and takes
its entries a row at a time, on an idle below GTK's redraw, so the frames and
the keys get in between. Everything that asks how big the page is -- the
title's count, the empty state, a selection, the focus -- answers for the
whole page from the start.
"""

import unittest
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.window_harness import WindowCase

if HAVE_DISPLAY:
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    from openemux.ui import grid as grid_module

GAMES = 120


@needs_display
class _FillCase(WindowCase):
    library = {
        "SFC": [f"Game {index:03d}.sfc" for index in range(GAMES)],
        "FC": [f"Other {index:02d}.nes" for index in range(4)],
    }

    def setUp(self):
        super().setUp()
        # On screen, on another page: the one under test is built by the click.
        self.win.sidebar.select("FC")
        self.show()
        self.pump()

    def open(self, console="SFC"):
        """Select ``console`` and return its grid, before the loop runs again."""
        self.win.sidebar.select(console)
        return self.win.pages.grid_for(console)

    def settle(self, grid):
        self.assertTrue(self.pump_until(lambda: not grid.is_filling()))


class TheFirstVisitTests(_FillCase):
    def test_the_click_puts_the_page_up_empty(self):
        grid = self.open()
        self.assertTrue(grid.is_filling())
        self.assertEqual(grid._store.get_n_items(), 0)
        self.assertEqual(grid.bound_cards(), [])

    def test_the_page_answers_for_every_game_from_the_start(self):
        grid = self.open()
        self.assertEqual(grid.count(), GAMES)
        self.assertEqual(len(grid.visible_entries()), GAMES)
        self.assertEqual(len(grid.entries()), GAMES)
        self.assertEqual(len(grid.roms()), GAMES)
        self.assertEqual(self.win.window_title.get_subtitle(), self.said("header.subtitle.games", count=GAMES))

    def test_it_fills_in_order_and_ends_with_every_game(self):
        grid = self.open()
        order = [entry.path for entry in grid.visible_entries()]
        self.settle(grid)
        self.assertEqual(grid._store.get_n_items(), GAMES)
        self.assertEqual([entry.path for entry in grid.visible_entries()], order)
        self.assertIsNone(grid._fill_source)
        self.assertIsNotNone(grid.card_for(grid.entries()[0]))

    def test_each_slice_is_a_row_while_the_budget_allows(self):
        grid = self.open()
        self.pump_until(lambda: grid.get_mapped())
        grid._stop_fill()
        before = grid._filled
        with mock.patch.object(grid_module, "FILL_SLICE_BUDGET_MS", 0):
            grid._fill_step()
        self.assertGreater(grid._filled, before)
        self.assertLessEqual(grid._filled - before, max(1, grid._columns_for(None)))

    def off_screen(self, console="SFC"):
        """``console``'s page built while another one is on screen."""
        self.win.pages.ensure_loaded(console)
        grid = self.win.pages.grid_for(console)
        self.assertFalse(grid.get_mapped())
        return grid

    def test_a_page_built_off_screen_waits_to_be_shown(self):
        grid = self.off_screen()
        self.pump()
        self.assertTrue(grid.is_filling())
        self.assertIsNone(grid._fill_source)
        self.open()
        self.settle(grid)

    def test_a_row_that_builds_no_card_brings_the_rest_at_once(self):
        # Past GTK's range around the view nothing is built for what
        # arrives, so the rest costs no card either.
        class NothingBuilt(dict):
            def __len__(self):
                return 0

        grid = self.off_screen()
        with mock.patch.object(grid, "_bound", NothingBuilt()):
            grid._fill_step()
        self.assertFalse(grid.is_filling())

    def test_a_sleeping_grid_takes_the_rest_at_once(self):
        grid = self.open()
        grid._stop_fill()
        grid._awake = False
        try:
            grid._fill_step()
        finally:
            grid._awake = True
        self.assertFalse(grid.is_filling())

    def test_a_revisit_rebuilds_nothing(self):
        grid = self.open()
        self.settle(grid)
        self.open("FC")
        self.pump()
        again = self.open()
        self.assertIs(again, grid)
        self.assertFalse(again.is_filling())

    def test_a_page_rebuilt_on_screen_is_not_filled(self):
        # Hiding a game, a new sort: the user's scroll and focus need the cards.
        grid = self.open()
        self.settle(grid)
        self.win.pages.render("SFC", self.win.playlist_manager.load_playlist("SFC")[1:])
        rebuilt = self.win.pages.grid_for("SFC")
        self.assertIsNot(rebuilt, grid)
        self.assertFalse(rebuilt.is_filling())

    def test_it_measures_as_tall_as_the_whole_page_while_filling(self):
        grid = self.off_screen()
        grid._fill_to(8)
        self.assertTrue(grid.is_filling())
        width = grid.get_width() or 800
        natural = grid.measure(Gtk.Orientation.VERTICAL, width)[1]
        self.assertGreaterEqual(natural, grid._dormant_height(width))
        self.assertGreater(natural, 0)


class WhileItFillsTests(_FillCase):
    def test_a_search_counts_the_games_still_to_come(self):
        grid = self.open()
        heard = []
        grid.connect_count_changed(heard.append)
        # Through the window, which owns the filter.
        self.win.search_entry.set_text("Game 11")
        self.win.apply_library_filters()
        # 011, 110..119
        self.assertEqual(grid.count(), 11)
        self.assertEqual(len(grid.visible_entries()), 11)
        self.assertTrue(heard)
        self.settle(grid)
        self.assertEqual(grid.count(), 11)

    def test_the_focus_lands_on_the_first_card_at_once(self):
        grid = self.open()
        self.assertTrue(grid.focus_first_card())
        self.assertGreaterEqual(grid._filled, 1)
        self.assertTrue(self.pump_until(lambda: grid.card_for(grid.entries()[0]) is not None))

    def test_the_last_card_can_be_reached_before_the_fill_does(self):
        grid = self.open()
        self.assertTrue(grid.focus_last_card())
        self.assertFalse(grid.is_filling())

    def test_select_all_takes_the_whole_page(self):
        grid = self.open()
        grid.select_all()
        self.assertEqual(len(grid.selected_roms()), GAMES)

    def test_leaving_the_page_pauses_it_and_coming_back_resumes(self):
        grid = self.open()
        self.assertTrue(grid.get_mapped())
        self.assertIsNotNone(grid._fill_source)
        # The stack keeps the page mapped through its transition: the unmap
        # itself, then.
        with mock.patch.object(grid, "on_hidden"):
            grid._on_unmap()
        self.assertIsNone(grid._fill_source)
        self.assertTrue(grid.is_filling())
        grid._on_map()
        self.assertIsNotNone(grid._fill_source)
        self.settle(grid)

    def test_a_rebuilt_page_stops_the_old_fill(self):
        grid = self.open()
        self.pump_until(lambda: grid.get_mapped())
        grid.teardown()
        self.assertIsNone(grid._fill_source)
        self.assertFalse(grid.is_filling())

    def test_a_card_bound_early_announces_the_whole_page(self):
        # "1 of 120" to a screen reader, never "1 of 4" for good.
        grid = self.open()
        with mock.patch.object(grid_module.RomItem, "set_position_in_set") as told:
            grid._stop_fill()
            grid._fill_to(4)
            self.pump_until(lambda: told.called)
        self.assertTrue(told.called)
        for call in told.call_args_list:
            self.assertEqual(call.args[1], GAMES)

    def test_complete_fill_puts_everything_in_at_once(self):
        grid = self.open()
        grid.complete_fill()
        self.assertFalse(grid.is_filling())
        self.assertIsNone(grid._fill_source)
        self.assertEqual(grid._store.get_n_items(), GAMES)
        # Nothing left to do.
        grid._fill_to(GAMES)
        self.assertEqual(grid._store.get_n_items(), GAMES)


@needs_display
class ABigPageTests(_FillCase):
    """Past the incremental filter's threshold (issue 906)."""

    library = {
        "SFC": [f"Game {index:03d}.sfc" for index in range(grid_module.INCREMENTAL_FILTER_THRESHOLD + 20)]
        if HAVE_DISPLAY
        else [],
        "FC": [f"Other {index:02d}.nes" for index in range(4)],
    }

    def test_the_filter_is_not_incremental_until_the_page_is_full(self):
        # A row left pending in the filter would count nowhere and bind no card.
        grid = self.open()
        self.assertFalse(grid._filtered.get_incremental())
        grid._stop_fill()
        grid._fill_to(8)
        self.assertEqual(grid._filtered.get_pending(), 0)
        self.assertEqual(grid.count(), len(grid.entries()))
        grid.complete_fill()
        self.assertTrue(grid._filtered.get_incremental())


if __name__ == "__main__":
    unittest.main()
