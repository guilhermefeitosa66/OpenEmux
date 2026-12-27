"""The "Most played" and "Highest rated" orders in the window (issue 1460)."""

from tests.bigpicture_harness import BigPictureCase
from tests.gtk_display import needs_display
from tests.window_harness import WindowCase

ORDERS = ("most_played", "highest_rated")
LIBRARY = {"FC": ["Alpha.nes", "Bravo.nes"], "SFC": ["Alpha.sfc", "Bravo.sfc", "Charlie.sfc"]}


class _Orders:
    library = LIBRARY

    def shown(self, scope="SFC"):
        """The games of a page, in the order it draws them."""
        page = self.win.pages.grid_for(scope)
        return [(entry.rom["console"], entry.rom["name"]) for entry in page.entries()]

    def names(self, scope="SFC"):
        return [name for _console, name in self.shown(scope)]

    def play(self, console, index, seconds):
        self.win.play_history.record_play_time(self.rom(console, index)["path"], seconds)

    def rate(self, console, index, rating):
        rom = self.rom(console, index)
        self.win.game_metadata.set_fields(rom["path"], {"rating": rating})
        self.win.metadata.refresh_rom(rom)


@needs_display
class SortMenuTests(_Orders, WindowCase):
    def test_the_menu_and_preferences_offer_both(self):
        from openemux.ui.preferences import OpenEmuxPreferences

        self.win.sidebar.select("SFC")
        menu = self.win._sort_orders_for_scope()
        self.win.sidebar.select("__all__")
        grouped = self.win._sort_orders_for_scope()
        prefs = OpenEmuxPreferences(self.win)
        self.addCleanup(prefs.force_close)
        for order in ORDERS:
            with self.subTest(order=order):
                self.assertIn(order, menu)
                self.assertIn(order, grouped)
                prefs._sort_combo.set_selected(prefs._sort_orders.index(order))
                self.assertEqual(self.config.get_sort_order(), order)

    def test_the_choice_is_said_and_saved(self):
        for order, label in zip(ORDERS, ("Most played", "Highest rated")):
            with self.subTest(order=order):
                self.win._apply_sort_order(order)
                self.assertIn(label, self.toasts[-1])
                self.config.flush()
                self.assertEqual(type(self.config)(self.config.config_file).get_sort_order(), order)


@needs_display
class PageOrderTests(_Orders, WindowCase):
    def test_most_played_is_by_time_and_not_by_launches(self):
        self.win.sidebar.select("SFC")
        for _ in range(3):
            self.win.play_history.record_launch(self.rom("SFC", 0)["path"])
        self.play("SFC", 1, 60)
        self.play("SFC", 2, 3600)
        self.win._apply_sort_order("most_played")
        self.assertEqual(self.names(), ["Charlie", "Bravo", "Alpha"])

    def test_more_play_time_moves_the_game_when_the_page_is_opened_again(self):
        self.win._apply_sort_order("most_played")
        self.play("SFC", 1, 60)
        self.win.sidebar.select("FC")
        self.win.sidebar.select("SFC")
        self.assertEqual(self.names(), ["Bravo", "Alpha", "Charlie"])

    def test_a_new_rating_sorts_the_page_again(self):
        self.win.sidebar.select("SFC")
        self.win._apply_sort_order("highest_rated")
        self.assertEqual(self.names(), ["Alpha", "Bravo", "Charlie"])
        self.rate("SFC", 2, "4")
        self.assertEqual(self.names(), ["Charlie", "Alpha", "Bravo"])
        self.rate("SFC", 1, "5")
        self.assertEqual(self.names(), ["Bravo", "Charlie", "Alpha"])
        self.rate("SFC", 1, "")
        self.assertEqual(self.names(), ["Charlie", "Alpha", "Bravo"])

    def test_a_grouped_page_sorts_inside_each_console(self):
        self.play("FC", 1, 60)
        self.play("SFC", 2, 3600)
        self.win.sidebar.select("__all__")
        self.win._apply_sort_order("most_played")
        self.assertEqual(
            self.shown("__all__"),
            [("FC", "Bravo"), ("FC", "Alpha"), ("SFC", "Charlie"), ("SFC", "Alpha"), ("SFC", "Bravo")],
        )


@needs_display
class BigPictureOrderTests(_Orders, BigPictureCase):
    def test_a_page_follows_its_saved_order(self):
        self.play("SFC", 2, 3600)
        self.rate("SFC", 1, "5")
        for order, expected in (
            ("most_played", ["Charlie", "Alpha", "Bravo"]),
            ("highest_rated", ["Bravo", "Alpha", "Charlie"]),
        ):
            with self.subTest(order=order):
                self.config.set_sort_order(order)
                self.show()
                self.shell.open_library("SFC")
                self.pump()
                self.win.pages.ensure_loaded("SFC")
                self.assertEqual(self.names(), expected)
