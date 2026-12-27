"""A library page whose window was wider before (issue 1495).

A console with few games leaves most of a wide window empty. That space used to
be the grid's end margin, and the margin stayed when the window got narrower
than it: the grid's width came out negative, its games were not drawn, and on a
grouped page it had one height with its cards loaded and another without them.
Resting the mouse on a game then made the page flip between the two.
"""

import unittest

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.platform_marks import IS_WINDOWS
from tests.window_harness import WindowCase

if HAVE_DISPLAY:
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    from openemux.ui.scopes import ALL_CONSOLES_ID

#: Wide enough for the space beside eight games to be wider than the narrow page.
WIDE, NARROW = 3800, 1100


@needs_display
@unittest.skipIf(IS_WINDOWS, "the Windows runner does not re-allocate a mapped window")
class NarrowedPageTests(WindowCase):
    library = {
        "FC": [f"Game {index:02d}.nes" for index in range(2)],
        "GB": [f"Game {index:02d}.gb" for index in range(3)],
        "GBC": [f"Game {index:02d}.gbc" for index in range(8)],
        "GBA": [f"Game {index:02d}.gba" for index in range(15)],
        "SFC": [f"Game {index:02d}.sfc" for index in range(10)],
    }

    def open_wide_then_narrow(self, scope):
        # Asked for as a minimum: the screen the suite runs on is narrower.
        self.win.set_size_request(WIDE, 600)
        self.win.sidebar.select(scope)
        self.show()
        page = self.win.pages.grid_for(scope)
        grids = page.grids() if page.is_group else [page]
        self.settle(grids, lambda: self.win.get_width() > WIDE - 100)
        self.win.set_size_request(-1, -1)
        self.win.set_default_size(NARROW, 600)
        self.settle(grids, lambda: self.win.get_width() <= NARROW)
        return grids

    def settle(self, grids, resized):
        """Wait for the window's new size, then for the page to come to rest."""
        page = grids[0].get_parent()
        self.assertTrue(self.pump_until(
            lambda: resized() and not any(grid.is_filling() for grid in grids)
        ))
        seen = []

        def _resting():
            seen.append((page.get_width(), [
                (grid.get_width(), grid.get_max_columns(), grid.measure(Gtk.Orientation.VERTICAL, -1))
                for grid in grids
            ]))
            return len(seen) > 5 and all(state == seen[-1] for state in seen[-5:])

        self.assertTrue(self.pump_until(_resting))

    def test_every_group_is_as_wide_as_the_page(self):
        grids = self.open_wide_then_narrow(ALL_CONSOLES_ID)
        page = grids[0].get_parent()
        for grid in grids:
            with self.subTest(console=grid.console):
                margins = grid.get_margin_start() + grid.get_margin_end()
                self.assertEqual(grid.get_width(), page.get_width() - margins)

    def test_a_group_is_as_tall_with_its_cards_loaded_as_without(self):
        grids = self.open_wide_then_narrow(ALL_CONSOLES_ID)
        width = grids[0].get_parent().get_width()
        for grid in grids:
            with self.subTest(console=grid.console):
                heights = []
                for dormant in (False, True):
                    grid.set_dormant(dormant)
                    heights.append(grid.measure(Gtk.Orientation.VERTICAL, width)[1])
                self.assertEqual(heights[0], heights[1])

    def test_resting_the_mouse_on_a_game_moves_nothing(self):
        grids = self.open_wide_then_narrow(ALL_CONSOLES_ID)
        page = grids[0].get_parent()
        vadj = page.get_vadjustment()
        at_rest = [page._layout[grid] for grid in grids]
        for value in range(0, int(vadj.get_upper() - vadj.get_page_size()), 90):
            vadj.set_value(value)
            self.pump()
            shown = [card for grid in grids for card in grid.visible_cards()]
            self.assertTrue(shown, f"no games on the screen at {value}")
            card = shown[0]
            for hover, args in ((card._on_hover_enter, (None, 1, 1)), (card._on_hover_leave, (None,))):
                hover(*args)
                page.queue_resize()  # the buttons that appear do this
                self.pump_until(lambda: False, timeout=0.02)
                self.assertEqual([page._layout[grid] for grid in grids], at_rest)

    def test_a_page_of_one_console_fits_the_window_too(self):
        # It left the same margin behind: with two games the page went blank,
        # with eight the last ones were past its edge.
        for console in ("FC", "GBC"):
            with self.subTest(console=console):
                (grid,) = self.open_wide_then_narrow(console)
                page = grid.get_parent()
                margins = grid.get_margin_start() + grid.get_margin_end()
                self.assertEqual(grid.get_width(), page.get_width() - margins)
                # A card scrolled out of view keeps its old place, unmapped.
                shown = [card for card in grid.visible_cards() if card.get_mapped()]
                self.assertGreaterEqual(len(shown), 2)
                for card in shown:
                    _ok, bounds = card.compute_bounds(page)
                    self.assertLessEqual(bounds.get_x() + bounds.get_width(), page.get_width())


if __name__ == "__main__":
    unittest.main()
