"""The Table scrolls sideways instead of widening the window (issue 1596).

The Table's header row used to sit outside the page's scroller, so the sum of
its columns was the page's minimum width: with many columns on, the window's
content became wider than the window, GTK clipped it -- the header bar's
buttons on the right first -- and the last columns could not be reached. The
header now scrolls sideways with the rows, and the rows' scroller shows a
horizontal scrollbar when the columns do not fit.
"""

import unittest

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.window_harness import WindowCase

if HAVE_DISPLAY:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gtk

    from openemux.core.library_view import (
        TABLE_BADGES_WIDTH,
        TABLE_FIELDS,
        VIEW_MODE_CARTRIDGE,
        VIEW_MODE_LIST,
    )
    from openemux.ui.rom_card import TITLE_GROUP
    from openemux.ui.scopes import ALL_CONSOLES_ID


def _min_width(widget):
    return widget.measure(Gtk.Orientation.HORIZONTAL, -1)[0]


@needs_display
class TheWindowKeepsItsWidthTests(WindowCase):
    def table(self, columns, console="SFC"):
        self.win.config_manager.set_table_columns(list(columns))
        self.win._apply_view_mode(VIEW_MODE_LIST)
        self.win._reload_current_page()
        return self.show_with_cards(console)

    def narrow(self, page, width=600):
        """Shrink the window and wait for the rows to scroll sideways."""
        self.win.set_default_size(width, 600)
        self.pump_until(lambda: 0 < self.win.get_width() <= width)
        rows = page.scroll.get_hadjustment()
        self.pump_until(lambda: rows.get_upper() > rows.get_page_size() > 0)
        return rows

    def test_every_column_on_does_not_widen_the_page(self):
        self.table(())
        page = self.win.pages.page_for("SFC")
        few = _min_width(page)
        self.table(TABLE_FIELDS)
        # The columns really are wider than the page is allowed to ask for.
        self.assertGreater(_min_width(page.header), few)
        self.assertEqual(_min_width(page), few)

    def test_the_page_is_as_narrow_as_in_cartridge_mode(self):
        self.win._apply_view_mode(VIEW_MODE_CARTRIDGE)
        self.win._reload_current_page()
        self.show_with_cards("SFC")
        cartridge = _min_width(self.win.pages.page_for("SFC"))
        self.table(TABLE_FIELDS)
        self.assertLessEqual(_min_width(self.win.pages.page_for("SFC")), cartridge)

    def test_the_content_pane_is_as_narrow_as_in_cartridge_mode(self):
        # The header bar shares the content pane with the page: a page wider
        # than the window widened the pane, and the bar's end buttons were cut.
        self.win._apply_view_mode(VIEW_MODE_CARTRIDGE)
        self.win._reload_current_page()
        self.show_with_cards("SFC")
        pane = self.win.window_title.get_ancestor(Adw.NavigationPage)
        cartridge = _min_width(pane)
        self.table(TABLE_FIELDS)
        self.assertEqual(_min_width(pane), cartridge)

    def test_a_narrow_window_scrolls_the_header_with_the_rows(self):
        self.table(TABLE_FIELDS)
        page = self.win.pages.page_for("SFC")
        rows = self.narrow(page)
        header = page.header_scroll.get_hadjustment()
        rows.set_value(rows.get_upper() - rows.get_page_size())
        self.assertGreater(rows.get_value(), 0)
        self.assertEqual(header.get_value(), rows.get_value())
        # The same range: at the rows' end the header is at its own end too.
        self.pump()
        self.assertEqual(
            header.get_upper() - header.get_page_size(),
            rows.get_upper() - rows.get_page_size(),
        )

    def test_a_window_wide_enough_has_no_sideways_scroll(self):
        self.table(("region",))
        page = self.win.pages.page_for("SFC")
        self.win.set_default_size(1400, 800)
        self.pump_until(lambda: self.win.get_width() >= 1400)
        rows = page.scroll.get_hadjustment()
        self.pump_until(lambda: rows.get_page_size() > 0)
        self.assertEqual(rows.get_upper(), rows.get_page_size())
        self.assertEqual(page.header.get_last_child().get_size_request()[0], TABLE_BADGES_WIDTH)

    def test_scrolled_sideways_title_is_as_wide_in_the_header_as_in_the_rows(self):
        self.table(TABLE_FIELDS)
        page = self.win.pages.page_for("SFC")
        rows = self.narrow(page)
        rows.set_value(rows.get_upper() - rows.get_page_size())
        cells = self.win.pages._column_groups[TITLE_GROUP].get_widgets()
        self.pump_until(lambda: len({c.get_width() for c in cells if c.get_mapped()}) == 1)
        mapped = [c for c in cells if c.get_mapped()]
        self.assertGreater(len(mapped), 1)  # the header's and the rows'
        self.assertEqual(len({c.get_width() for c in mapped}), 1)
        # The room the rows have past their last column goes after the header's.
        self.assertGreater(page.header.get_last_child().get_size_request()[0], TABLE_BADGES_WIDTH)

    def test_the_header_moved_on_its_own_moves_the_rows(self):
        self.table(TABLE_FIELDS)
        page = self.win.pages.page_for("SFC")
        rows = self.narrow(page)
        header = page.header_scroll.get_hadjustment()
        header.set_value(40)
        self.assertEqual(rows.get_value(), header.get_value())

    def test_a_column_header_taking_the_focus_brings_the_rows_along(self):
        self.table(TABLE_FIELDS)
        page = self.win.pages.page_for("SFC")
        rows = self.narrow(page)
        page.columns.get_last_child().button.grab_focus()
        self.pump_until(lambda: rows.get_value() > 0)
        self.assertGreater(rows.get_value(), 0)
        self.assertEqual(page.header_scroll.get_hadjustment().get_value(), rows.get_value())

    def test_a_narrower_window_at_the_end_keeps_header_and_rows_together(self):
        self.table(TABLE_FIELDS)
        page = self.win.pages.page_for("SFC")
        rows = self.narrow(page, 700)
        header = page.header_scroll.get_hadjustment()
        rows.set_value(rows.get_upper() - rows.get_page_size())
        end = rows.get_value()
        self.narrow(page, 600)
        self.pump_until(lambda: rows.get_upper() - rows.get_page_size() > end)
        self.pump_until(lambda: header.get_value() == rows.get_value())
        self.assertEqual(header.get_value(), rows.get_value())
        self.assertGreaterEqual(rows.get_value(), end)

    def test_a_header_clamped_by_its_own_range_does_not_pull_the_rows_back(self):
        self.table(TABLE_FIELDS)
        page = self.win.pages.page_for("SFC")
        rows = self.narrow(page)
        header = page.header_scroll.get_hadjustment()
        rows.set_value(rows.get_upper() - rows.get_page_size())
        end = rows.get_value()
        # The header's range shrinks under the rows' value, as it does for a
        # layout pass before its spacer has grown.
        header.configure(
            header.get_value(),
            header.get_lower(),
            header.get_upper() - 40,
            header.get_step_increment(),
            header.get_page_increment(),
            header.get_page_size(),
        )
        self.assertLess(header.get_value(), end)
        self.assertEqual(rows.get_value(), end)

    def test_shown_in_a_narrow_window_the_header_ranges_match(self):
        self.win._apply_view_mode(VIEW_MODE_CARTRIDGE)
        self.win._reload_current_page()
        self.show_with_cards("SFC")
        page = self.win.pages.page_for("SFC")
        self.win.set_default_size(600, 600)
        self.pump_until(lambda: 0 < self.win.get_width() <= 600)
        self.table(TABLE_FIELDS)
        rows = page.scroll.get_hadjustment()
        header = page.header_scroll.get_hadjustment()

        def ranges():
            return (header.get_upper() - header.get_page_size(), rows.get_upper() - rows.get_page_size())

        self.pump_until(lambda: ranges()[1] > 0 and ranges()[0] == ranges()[1])
        self.assertEqual(*ranges())

    def test_moving_the_focus_between_rows_keeps_the_sideways_scroll(self):
        grid = self.table(TABLE_FIELDS)
        page = self.win.pages.page_for("SFC")
        rows = self.narrow(page)
        entries = grid.entries()
        grid.card_for(entries[0]).grab_focus()
        self.pump()
        rows.set_value(rows.get_upper() - rows.get_page_size())
        end = rows.get_value()
        self.pump()
        grid.card_for(entries[1]).grab_focus()
        self.pump()
        self.assertEqual(rows.get_value(), end)

    def test_the_header_follows_only_in_the_table(self):
        self.win._apply_view_mode(VIEW_MODE_CARTRIDGE)
        self.win._reload_current_page()
        self.show_with_cards("SFC")
        page = self.win.pages.page_for("SFC")
        self.assertFalse(page.header_scroll.get_visible())
        self.table(TABLE_FIELDS)
        self.assertTrue(page.header_scroll.get_visible())

    def test_a_grouped_page_scrolls_sideways_too(self):
        self.win.config_manager.set_table_columns(list(TABLE_FIELDS))
        self.win._apply_view_mode(VIEW_MODE_LIST)
        self.win.sidebar.select(ALL_CONSOLES_ID)
        self.show()
        page = self.win.pages.page_for(ALL_CONSOLES_ID)
        rows = self.narrow(page)
        rows.set_value(rows.get_upper() - rows.get_page_size())
        body = page.scroll.get_child()
        grid = body.grids()[0]

        def left():
            return grid.compute_bounds(body)[1].get_x()

        self.pump_until(lambda: left() < 0)
        ok, bounds = grid.compute_bounds(body)
        self.assertTrue(ok)
        # Allocated scrolled sideways, its margins outside its bounds.
        self.assertEqual(bounds.get_x(), grid.get_margin_start() - rows.get_value())
        self.assertEqual(
            bounds.get_x() + bounds.get_width() + grid.get_margin_end(), body.get_width()
        )


if __name__ == "__main__":
    unittest.main()
