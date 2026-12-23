"""The Statistics page, its sidebar row and Big Picture's version (issue 1458)."""

import os
import unittest
from datetime import datetime
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.platform_marks import pin_not_macos
from tests.window_harness import WindowCase

setUpModule, tearDownModule = pin_not_macos("openemux.ui.window")

if HAVE_DISPLAY:
    from gi.repository import GdkPixbuf, Gtk

    from openemux.core.play_sessions import PlaySessions
    from openemux.core.play_stats import MONTH, WEEK, YEAR
    from openemux.i18n import SUPPORTED_LOCALES
    from openemux.ui import statistics_page
    from openemux.ui.bigpicture.recent import RecentRow
    from openemux.ui.bigpicture.statistics import TimeRow
    from openemux.ui.scopes import (
        ALL_CONSOLES_ID, FAVORITES_ID, HIDDEN_ID, RECENT_ID, STATISTICS_ID, landing_view, sidebar_row_ids,
    )
    from tests.bigpicture_harness import BigPictureCase
else:  # pragma: no cover - every case below is skipped without a display
    BigPictureCase = WindowCase

#: A Wednesday; its week started on Monday the 14th.
NOW = datetime(2026, 12, 16, 20, 0)


def descendants(widget, kind):
    found = []
    child = widget.get_first_child()
    while child is not None:
        if isinstance(child, kind):
            found.append(child)
        found += descendants(child, kind)
        child = child.get_next_sibling()
    return found


class _Log:
    """The clock stopped at ``NOW``, a week that starts on Monday, and a log to fill."""

    def setUp(self):
        region = mock.patch.dict(os.environ, {"LC_ALL": "en_GB.UTF-8"})
        region.start()
        self.addCleanup(region.stop)
        clock = mock.patch.object(statistics_page, "datetime")
        self.clock = clock.start()
        self.clock.now.return_value = NOW
        self.addCleanup(clock.stop)
        super().setUp()

    def play(self, rom, *when, minutes=60):
        """A session of ``rom`` that started ``when``, in the log and the total."""
        path = rom["path"] if isinstance(rom, dict) else rom
        console = rom["console"] if isinstance(rom, dict) else "SFC"
        self.win.play_history.record_play_time(path, minutes * 60)
        self.win.play_sessions.record(path, console, datetime(*when).timestamp(), minutes * 60)

    def play_a_little(self):
        """This week, earlier this month, and earlier this year."""
        self.play(self.rom("SFC", 0), 2026, 12, 14, 21, minutes=90)
        self.play(self.rom("FC"), 2026, 12, 16, 9, minutes=30)
        self.play(self.rom("SFC", 1), 2026, 12, 2, 9, minutes=20)
        self.play(self.rom("FC"), 2026, 3, 5, 9, minutes=100)


def assert_fits_360_px(case, page):
    """The page in every language and period, no wider than a phone's screen."""
    for locale in SUPPORTED_LOCALES:
        case.win.locale = locale
        for period in (WEEK, MONTH, YEAR):
            page.period = period
            page.refresh()
            case.assertLessEqual(page.scroll.measure(Gtk.Orientation.HORIZONTAL, -1)[0], 360, (locale, period))


@needs_display
class ThePageTests(_Log, WindowCase):
    @property
    def page(self):
        return self.win.statistics

    def open(self):
        self.win.sidebar.sync_statistics_row()
        self.assertTrue(self.win.sidebar.select(STATISTICS_ID))
        self.pump()
        return self.page

    def bars(self):
        """Every row with a bar, as ``(name, time)``."""
        return [(row.name, row.time) for row in descendants(self.page.lists, Gtk.ListBoxRow) if hasattr(row, "share")]

    def games(self):
        return [row.get_title() for row in self.page.game_rows]

    def test_the_week_shows_its_total_its_days_its_games_and_its_consoles(self):
        self.play_a_little()
        page = self.open()
        self.assertEqual(page.widget.get_visible_child_name(), "list")
        self.assertEqual(page.total.get_label(), "2 h 0 min")
        self.assertEqual(page.played.get_label(), self.said("stats.played.week"))
        self.assertEqual(self.bars(), [
            ("Monday", "1 h 30 min"), ("Tuesday", "0 min"), ("Wednesday", "30 min"),
            (self.win.sidebar.label_for("SFC"), "1 h 30 min"), (self.win.sidebar.label_for("FC"), "30 min"),
        ])
        self.assertEqual(self.games(), ["Chrono Trigger", "Metroid"])
        self.assertFalse(page.nothing.get_visible())

    def test_the_month_and_the_year(self):
        self.play_a_little()
        page = self.open()
        page.toggles[MONTH].set_active(True)
        self.assertEqual(page.total.get_label(), "2 h 20 min")
        self.assertEqual(self.bars()[:3], [
            ("1–6 December", "20 min"), ("7–13 December", "0 min"), ("14–16 December", "2 h 0 min"),
        ])
        self.assertEqual(len(self.games()), 3)
        page.toggles[YEAR].set_active(True)
        self.assertEqual(page.total.get_label(), "4 h 0 min")
        # From March, when it started counting.
        self.assertEqual(self.bars()[0], ("March", "1 h 40 min"))
        self.assertEqual(len(self.bars()), 10 + 2)
        self.assertEqual(self.games()[0], "Metroid")

    def test_one_period_is_always_on(self):
        self.play_a_little()
        page = self.open()
        page.toggles[WEEK].emit("clicked")
        self.assertTrue(page.toggles[WEEK].get_active())
        page.toggles[MONTH].set_active(True)
        self.assertEqual([period for period, toggle in page.toggles.items() if toggle.get_active()], [MONTH])

    def test_the_longest_line_fills_its_bar_and_the_bar_is_only_for_the_eye(self):
        self.play_a_little()
        self.open()
        bars = descendants(self.page.lists, Gtk.ProgressBar)
        self.assertEqual([round(bar.get_fraction(), 2) for bar in bars], [1.0, 0.0, 0.33, 1.0, 0.33])
        self.assertTrue(all(bar.get_accessible_role() == Gtk.AccessibleRole.PRESENTATION for bar in bars))

    def test_it_says_since_when_it_counts_and_what_it_leaves_out(self):
        self.play_a_little()
        page = self.open()
        self.assertEqual(page.since.get_label(), self.said("stats.since", date="5 March 2026"))
        self.assertIn("imported play time", page.since.get_label())
        self.assertIn("other devices", page.since.get_label())

    def test_a_period_without_play_says_so_instead_of_empty_lists(self):
        self.play(self.rom(), 2026, 12, 2, 9)
        page = self.open()
        self.assertTrue(page.nothing.get_visible())
        self.assertEqual(page.nothing.get_title(), self.said("stats.nothing.week"))
        self.assertFalse(page.lists.get_visible())
        self.assertFalse(page.heading.get_visible())
        self.assertEqual(self.bars(), [])
        self.assertTrue(page.since.get_visible())
        page.toggles[MONTH].set_active(True)
        self.assertFalse(page.nothing.get_visible())
        self.assertTrue(page.lists.get_visible())

    def test_a_game_opens_its_details_and_a_missing_one_opens_nothing(self):
        self.play(self.rom("FC"), 2026, 12, 16, 9, minutes=30)
        self.play(str(self.tmp / "Gone Game.sfc"), 2026, 12, 16, 10, minutes=90)
        self.open()
        gone, metroid = self.page.game_rows
        self.assertEqual(gone.get_title(), "Gone Game.sfc")
        self.assertFalse(gone.get_activatable())
        self.assertTrue(metroid.get_activatable())
        with mock.patch.object(self.win, "open_game_details") as details:
            metroid.emit("activated")
        self.assertEqual(details.call_args.args[0]["path"], self.rom("FC")["path"])

    def test_a_game_shows_its_cover_when_there_is_one(self):
        rom = self.rom()
        self.play(rom, 2026, 12, 16, 9)
        cover = self.tmp / "cover.png"
        pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 8, 6)
        pixbuf.fill(0x336699FF)
        pixbuf.savev(str(cover), "png", [], [])
        with mock.patch.object(statistics_page, "resolve_local_art", return_value=cover):
            self.open()
            image = descendants(self.page.game_rows[0], Gtk.Image)[0]
            self.assertTrue(self.pump_until(lambda: image.get_paintable() is not None))
        self.assertEqual(image.get_pixel_size(), statistics_page.COVER_SIZE)

    def test_it_is_redrawn_only_when_something_changed(self):
        self.play_a_little()
        page = self.open()
        self.assertFalse(page.refresh())
        self.play(self.rom(), 2026, 12, 16, 12)
        self.assertTrue(page.refresh())
        # A new day adds a line of its own.
        self.clock.now.return_value = datetime(2026, 12, 17, 8)
        with mock.patch.object(self.win, "is_active", return_value=True):
            self.win._on_active_changed()
        self.assertEqual(self.bars()[3][0], "Thursday")

    def test_it_fits_a_360_px_screen_in_every_language(self):
        self.play_a_little()
        assert_fits_360_px(self, self.open())

    def test_a_long_word_does_not_widen_the_page(self):
        self.play_a_little()
        page = self.open()
        for label in (page.total, page.played, page.since, page.clear_button.get_child()):
            text = label.get_label()
            label.set_label("W" * 100)
            self.assertLessEqual(page.scroll.measure(Gtk.Orientation.HORIZONTAL, -1)[0], 360, text)

    def test_a_time_asks_for_one_line_in_a_tall_row(self):
        label = statistics_page.time_label("1 h 30 min")
        minimum, natural = label.measure(Gtk.Orientation.HORIZONTAL, -1)[:2]
        self.assertLess(minimum, natural)
        self.assertEqual(label.measure(Gtk.Orientation.HORIZONTAL, 200)[1], natural)

    def test_the_language_changes_every_word(self):
        self.play_a_little()
        page = self.open()
        self.win._apply_language_change("de")
        self.pump()
        self.assertEqual(self.win.current_console, STATISTICS_ID)
        self.assertEqual(page.toggles[WEEK].get_label(), "Woche")
        self.assertEqual(self.bars()[0], ("Montag", "1 Std. 30 Min."))


@needs_display
class LargerTextTests(_Log, WindowCase):
    """The page at 160 % text size, about as wide as Windows draws Tamil."""

    page = ThePageTests.page
    open = ThePageTests.open

    def setUp(self):
        # Before the window is built: one that is not on screen keeps its fonts.
        settings = Gtk.Settings.get_default()
        self.addCleanup(settings.set_property, "gtk-xft-dpi", settings.get_property("gtk-xft-dpi"))
        settings.set_property("gtk-xft-dpi", int(96 * 1024 * 1.6))
        super().setUp()

    def test_it_still_fits_a_360_px_screen(self):
        self.play_a_little()
        assert_fits_360_px(self, self.open())


@needs_display
class ClearingTests(_Log, WindowCase):
    def ask(self):
        self.win.sidebar.sync_statistics_row()
        self.win.sidebar.select(STATISTICS_ID)
        with self.caught_dialog() as dialogs:
            self.win.statistics.clear_button.emit("clicked")
        return dialogs[0]

    def test_it_asks_first_and_says_what_stays(self):
        self.play_a_little()
        dialog = self.ask()
        self.assertEqual(dialog.get_default_response(), "cancel")
        self.assertEqual(dialog.get_close_response(), "cancel")
        self.assertIn("total play time stays", dialog.get_body())
        self.assertIn("cannot be undone", dialog.get_body())
        dialog.emit("response", "cancel")
        self.assertEqual(self.win.statistics.total.get_label(), "2 h 0 min")

    def test_it_empties_the_page_and_the_file_and_keeps_every_total(self):
        self.play_a_little()
        paths = self.win.play_history.paths()
        before = [self.win.play_history.play_seconds(path) for path in paths]
        self.ask().emit("response", "clear")
        self.pump()
        page = self.win.statistics
        self.assertEqual(page.widget.get_visible_child_name(), "empty")
        self.assertEqual(page.empty.get_title(), self.said("stats.empty.title"))
        self.assertIn("still in each game's details", page.empty.get_description())
        self.assertEqual(PlaySessions(self.config.get_play_sessions_file()).paths(), [])
        self.assertEqual([self.win.play_history.play_seconds(path) for path in paths], before)
        self.assertEqual(self.toasts, [self.said("stats.cleared")])
        # The row stays while the user is on the page, and goes with them.
        self.assertIsNotNone(self.win.sidebar.find_row(STATISTICS_ID))
        self.win.sidebar.select("SFC")
        self.pump()
        self.assertIsNone(self.win.sidebar.find_row(STATISTICS_ID))


@needs_display
class HiddenGamesTests(_Log, WindowCase):
    """A hidden game is in no number, list or row (issue 1459)."""

    def hide(self, *roms, hidden=True):
        self.win.hidden_games.set_hidden(list(roms), hidden)
        self.pump()

    def open(self):
        self.win.sidebar.sync_statistics_row()
        self.assertTrue(self.win.sidebar.select(STATISTICS_ID))
        self.pump()
        return self.win.statistics

    def lines(self):
        """Every line of the page on screen, as ``(name, time)``."""
        page = self.win.statistics
        return [(row.name, row.time) for row in descendants(page.lists, Gtk.ListBoxRow) if hasattr(row, "share")]

    def test_hiding_and_unhiding_change_the_open_page(self):
        self.play_a_little()
        page = self.open()
        page.toggles[YEAR].set_active(True)
        before = self.lines()
        self.hide(self.rom("FC"))
        self.assertEqual(self.win.current_console, STATISTICS_ID)
        self.assertEqual(self.win.content_stack.get_visible_child_name(), STATISTICS_ID)
        self.assertEqual(page.total.get_label(), "1 h 50 min")
        self.assertEqual([row.get_title() for row in page.game_rows], ["Chrono Trigger", "Super Metroid"])
        # Nor does the page say that something was played before December.
        self.assertEqual(self.lines(), [
            ("December", "1 h 50 min"), (self.win.sidebar.label_for("SFC"), "1 h 50 min"),
        ])
        self.assertEqual(page.since.get_label(), self.said("stats.since", date="2 December 2026"))
        self.hide(self.rom("FC"), hidden=False)
        self.assertEqual(self.lines(), before)
        self.assertEqual(page.total.get_label(), "4 h 0 min")

    def test_only_hidden_sessions_is_the_same_as_none(self):
        self.play(self.rom("FC"), 2026, 12, 16, 9)
        page = self.open()
        # The console's last game: the library is rebuilt around the page.
        self.hide(*self.win.playlist_manager.load_playlist("FC"))
        self.assertNotIn("FC", self.win.visible_consoles)
        self.assertEqual(self.win.current_console, STATISTICS_ID)
        self.assertEqual(page.widget.get_visible_child_name(), "empty")
        self.assertEqual(page.empty.get_title(), self.said("stats.empty.title"))
        # The row goes with the user, and comes back with the game.
        self.assertIsNotNone(self.win.sidebar.find_row(STATISTICS_ID))
        self.win.sidebar.select("SFC")
        self.pump()
        self.assertIsNone(self.win.sidebar.find_row(STATISTICS_ID))
        self.hide(self.rom("FC"), hidden=False)
        self.assertIsNotNone(self.win.sidebar.find_row(STATISTICS_ID))

    def test_a_hidden_game_whose_file_is_gone_stays_out(self):
        self.play(self.rom("SFC", 0), 2026, 12, 14, 21)
        rom = self.rom("FC")
        self.play(rom, 2026, 12, 16, 9)
        self.hide(rom)
        os.remove(rom["path"])
        self.assertEqual([row.get_title() for row in self.open().game_rows], ["Chrono Trigger"])

    def test_clearing_deletes_the_hidden_ones_too(self):
        self.play_a_little()
        self.hide(self.rom("FC"))
        self.open()
        with self.caught_dialog() as dialogs:
            self.win.statistics.clear_button.emit("clicked")
        # What it says it does.
        self.assertIn("every session", dialogs[0].get_body())
        dialogs[0].emit("response", "clear")
        self.hide(self.rom("FC"), hidden=False)
        self.assertEqual(self.win.play_sessions.paths(), [])
        self.assertEqual(self.win.statistics.widget.get_visible_child_name(), "empty")

    def test_the_hidden_row_stays_last(self):
        self.play_a_little()
        self.hide(self.rom("FC"))
        self.win.sidebar.sync_statistics_row()
        row, ids = self.win.console_list.get_first_child(), []
        while row is not None:
            ids.append(row.id)
            row = row.get_next_sibling()
        self.assertEqual(ids[:3], [ALL_CONSOLES_ID, STATISTICS_ID, HIDDEN_ID])


class ThePlaceInTheSidebarTests(unittest.TestCase):
    @needs_display
    def test_it_comes_after_recently_played(self):
        self.assertEqual(
            sidebar_row_ids(["SFC"], has_favorites=True, has_recent=True, has_statistics=True),
            [ALL_CONSOLES_ID, RECENT_ID, STATISTICS_ID, FAVORITES_ID, "SFC"],
        )
        self.assertEqual(sidebar_row_ids([], has_statistics=True), [])

    @needs_display
    def test_it_is_a_destination_only_while_its_row_exists(self):
        self.assertEqual(landing_view(["FC"], STATISTICS_ID, has_statistics=True), STATISTICS_ID)
        self.assertEqual(landing_view(["FC"], STATISTICS_ID), ALL_CONSOLES_ID)


@needs_display
class TheRowAndTheWindowTests(_Log, WindowCase):
    def rows(self):
        return self.win.sidebar

    def ids(self):
        row, ids = self.win.console_list.get_first_child(), []
        while row is not None:
            ids.append(row.id)
            row = row.get_next_sibling()
        return ids

    def test_no_row_before_the_first_session_and_one_after_it(self):
        self.assertNotIn(STATISTICS_ID, self.ids())
        rom = self.rom()
        self.win.play_history.record_launch(rom["path"])
        self.play(rom, 2026, 12, 16, 9)
        self.win.playlist_manager.toggle_favorite(rom)
        self.win.sidebar.sync_favorites_row()
        self.win.on_game_ended(rom)
        self.assertEqual(self.ids()[:4], [ALL_CONSOLES_ID, RECENT_ID, STATISTICS_ID, FAVORITES_ID])
        row = self.win.sidebar.find_row(STATISTICS_ID)
        self.assertFalse(hasattr(row, "menu_button"))
        self.assertIsNone(row.get_tooltip_text())

    def test_no_row_for_sessions_that_cannot_be_counted(self):
        # A session with no real start, and one after now (a clock set back):
        # the page would have nothing to show, so there is no row for it.
        rom = self.rom()
        self.win.play_sessions.record(rom["path"], rom["console"], 0, 300)
        self.play(rom, 2026, 12, 17, 9)
        self.win.sidebar.sync_statistics_row()
        self.assertFalse(self.win.statistics.has_sessions())
        self.assertNotIn(STATISTICS_ID, self.ids())
        self.play(rom, 2026, 12, 16, 9)
        self.assertTrue(self.win.statistics.has_sessions())

    def test_deleting_the_last_game_played_takes_the_row_away(self):
        rom = self.rom()
        self.play(rom, 2026, 12, 16, 9)
        self.win.sidebar.sync_statistics_row()
        self.assertIn(STATISTICS_ID, self.ids())
        with mock.patch("openemux.ui.window.delete_rom"):
            self.win._delete_roms([rom])
        self.assertNotIn(STATISTICS_ID, self.ids())

    def test_a_game_that_fails_to_delete_leaves_the_row(self):
        from openemux.core.rom_actions import RomActionError

        rom = self.rom()
        self.play(rom, 2026, 12, 16, 9)
        self.win.sidebar.sync_statistics_row()
        with mock.patch("openemux.ui.window.delete_rom", side_effect=RomActionError("busy")), mock.patch.object(
            self.win, "on_statistics_changed"
        ) as changed:
            self.win._delete_roms([rom])
        changed.assert_not_called()
        self.assertIn(STATISTICS_ID, self.ids())

    def test_a_game_that_ends_updates_the_page_on_screen(self):
        self.play(self.rom(), 2026, 12, 16, 9)
        self.win.refresh_library()
        self.win.sidebar.select(STATISTICS_ID)
        self.play(self.rom(), 2026, 12, 16, 12)
        self.win.on_game_ended(self.rom())
        self.assertEqual(self.win.statistics.total.get_label(), "2 h 0 min")

    def test_the_header_names_the_page_and_drops_the_layout_menu(self):
        self.play(self.rom(), 2026, 12, 16, 9)
        self.win.refresh_library()
        self.win.sidebar.select(STATISTICS_ID)
        self.assertEqual(self.win.window_title.get_title(), self.said("sidebar.statistics"))
        self.assertEqual(self.win.window_title.get_subtitle(), "")
        self.assertFalse(self.win.view_mode_button.get_visible())
        self.win.sidebar.select("SFC")
        self.assertTrue(self.win.view_mode_button.get_visible())

    def test_the_page_is_where_it_was_left_after_a_rebuild(self):
        self.play(self.rom(), 2026, 12, 16, 9)
        self.win.refresh_library()
        self.win.sidebar.select(STATISTICS_ID)
        self.win.refresh_library(force=True)
        self.assertEqual(self.win.current_console, STATISTICS_ID)
        self.assertEqual(self.win.content_stack.get_visible_child_name(), STATISTICS_ID)

    def test_typing_searches_the_whole_library(self):
        self.play(self.rom(), 2026, 12, 16, 9)
        self.win.refresh_library()
        self.win.sidebar.select(STATISTICS_ID)
        self.assertEqual(self.win.search_entry.get_placeholder_text(), self.said("search.placeholder.library"))
        self.assertFalse(self.win.search_everywhere_button.get_visible())
        self.win.apply_library_filters()
        self.assertEqual(self.win.current_console, STATISTICS_ID)
        self.win.search_entry.set_text("metr")
        self.win.apply_library_filters()
        self.assertEqual(self.win.current_console, ALL_CONSOLES_ID)
        self.assertEqual(self.win.search_entry.get_text(), "metr")
        self.assertEqual(self.win.search_entry.get_position(), 4)

    def test_the_pad_goes_from_the_sidebar_into_the_page_and_opens_a_game(self):
        self.play(self.rom(), 2026, 12, 16, 9)
        self.win.refresh_library()
        self.win.sidebar.select(STATISTICS_ID)
        self.show()
        page, navigation = self.win.statistics, self.win.navigation
        self.assertTrue(self.pump_until(lambda: page.lists.get_width() > 0))
        self.win.sidebar.find_row(STATISTICS_ID).grab_focus()
        navigation.on_gamepad_action("right")
        self.assertIs(self.win.get_focus(), page.toggles[WEEK])
        with mock.patch.object(self.win, "open_game_details") as details:
            for _step in range(1 + 1):
                navigation.on_gamepad_action("down")
            self.assertIs(self.win.get_focus(), page.game_rows[0])
            navigation.on_gamepad_action("confirm")
        details.assert_called_once()
        navigation.on_gamepad_action("back")
        self.assertIs(self.win.get_focus(), self.win.sidebar.find_row(STATISTICS_ID))

    def test_nothing_to_focus_is_not_an_error(self):
        with mock.patch.object(self.win.content_stack, "get_visible_child", return_value=None), \
                mock.patch.object(self.win.navigation, "_current_grid", return_value=None):
            self.win.navigation._cmd_focus_grid()


@needs_display
class BigPictureTests(_Log, BigPictureCase):
    def rows(self, page, kind):
        return descendants(page.rows, kind)

    def open(self):
        self.shell.open_recent()
        self.pump()
        self.shell._recent.statistics_row.emit("clicked")
        self.pump()
        return self.visible_page()

    def test_the_row_is_there_once_there_is_a_session(self):
        recent = self.shell.open_recent()
        self.pump()
        self.assertFalse(recent.statistics_row.get_visible())
        self.play(self.rom(), 2026, 12, 16, 9)
        self.win.on_game_ended(self.rom())
        self.assertTrue(recent.statistics_row.get_visible())
        # Nothing in Recent to rest on: the row takes the focus.
        self.assertTrue(recent.focus_default())
        self.assertIs(self.focus_widget(), recent.statistics_row)
        self.assertEqual(recent.hints(self.win.navigation.glyphs(), self.said)[0][1], self.said("big_picture.hints.open"))
        # The shelf stays games only.
        self.assertNotIn(STATISTICS_ID, self.shell.library_scopes())

    def test_the_same_lists_as_the_desktop(self):
        self.play_a_little()
        page = self.open()
        self.assertEqual(page.heading.title_label.get_label(), "2 h 0 min")
        self.assertEqual(
            [(row.name, row.time) for row in self.rows(page, TimeRow)][:3],
            [("Monday", "1 h 30 min"), ("Tuesday", "0 min"), ("Wednesday", "30 min")],
        )
        self.assertEqual(
            [row.title_label.get_label() for row in self.rows(page, RecentRow)], ["Chrono Trigger", "Metroid"]
        )
        self.assertEqual(page.since.get_label(), self.said("stats.since", date="5 March 2026"))

    def test_coming_back_keeps_the_row_when_nothing_changed(self):
        self.play_a_little()
        self.show()
        page = self.open()
        self.wait_for_layout(page.rows)
        row = self.rows(page, TimeRow)[1]
        row.grab_focus()
        self.win.on_statistics_changed()
        self.assertIs(self.focus_widget(), row)
        self.play(self.rom(), 2026, 12, 16, 12)
        self.win.on_statistics_changed()
        self.assertEqual(self.rows(page, TimeRow)[2].time, "1 h 30 min")

    def test_the_shoulders_and_the_chips_change_the_period(self):
        self.play_a_little()
        page = self.open()
        self.assertIs(self.focus_widget(), page.chips[WEEK])
        self.press("next_console")
        self.assertEqual(page.period, MONTH)
        self.assertIs(self.focus_widget(), page.chips[MONTH])
        self.assertTrue(page.chips[MONTH].has_css_class("bp-current"))
        self.assertFalse(page.chips[WEEK].has_css_class("bp-current"))
        self.press("prev_console")
        self.press("prev_console")
        self.assertEqual(page.period, YEAR)
        page.chips[WEEK].emit("clicked")
        self.assertEqual(page.period, WEEK)

    def test_a_opens_a_game_and_b_comes_back_to_it_then_to_the_row(self):
        self.play_a_little()
        self.show()
        page = self.open()
        self.wait_for_layout(page.rows)
        row = self.rows(page, RecentRow)[1]
        row.grab_focus()
        self.press("confirm")
        self.assertTrue(self.pump_until(lambda: self.visible_page() is not page))
        self.assertEqual(self.visible_page().rom["path"], self.rom("FC")["path"])
        self.press("back")
        self.assertIs(self.focus_widget(), row)
        self.press("back")
        self.assertIs(self.focus_widget(), self.shell._recent.statistics_row)

    def test_opening_a_game_from_recent_comes_back_to_the_games(self):
        self.play_a_little()
        self.win.play_history.record_launch(self.rom()["path"])
        self.open()
        self.press("back")
        recent = self.visible_page()
        recent.rows[0].emit("clicked")
        self.pump()
        self.press("back")
        self.assertIs(self.focus_widget(), recent.rows[0])

    def test_a_missing_game_is_a_line_that_opens_nothing(self):
        self.play(str(self.tmp / "Gone Game.sfc"), 2026, 12, 16, 10)
        page = self.open()
        self.assertEqual(self.rows(page, RecentRow), [])
        self.assertIn(("Gone Game.sfc", None), [(row.name, row.share) for row in self.rows(page, TimeRow)])

    def test_a_period_without_play_says_so(self):
        self.play(self.rom(), 2026, 3, 5, 9)
        page = self.open()
        self.assertTrue(page.nothing.get_visible())
        self.assertEqual(page.nothing.label.get_label(), self.said("stats.nothing.week"))
        self.assertEqual(self.rows(page, TimeRow), [])

    def test_clearing_on_the_desktop_empties_it(self):
        self.play_a_little()
        page = self.open()
        self.win.play_sessions.clear()
        self.win.on_statistics_changed()
        self.assertTrue(page.nothing.get_visible())
        self.assertFalse(page.since.get_visible())
        self.assertFalse(self.shell._recent.statistics_row.get_visible())

    def test_hiding_a_game_opened_from_here_takes_it_out_of_the_page_behind(self):
        self.play_a_little()
        self.show()
        page = self.open()
        self.wait_for_layout(page.rows)
        self.rows(page, RecentRow)[1].grab_focus()
        self.press("confirm")
        self.assertTrue(self.pump_until(lambda: self.visible_page() is not page))
        self.visible_page().detail.hide_row.emit("clicked")
        self.press("back")
        self.assertIs(self.visible_page(), page)
        self.assertEqual(page.heading.title_label.get_label(), "1 h 30 min")
        self.assertEqual([row.title_label.get_label() for row in self.rows(page, RecentRow)], ["Chrono Trigger"])
        # Its row is gone: the focus is on the period.
        self.assertIs(self.focus_widget(), page.chips[WEEK])

    def test_only_hidden_sessions_is_the_same_as_none(self):
        rom = self.rom("FC")
        self.play(rom, 2026, 12, 16, 9)
        page = self.open()
        self.win.hidden_games.set_hidden([rom], True)
        self.assertTrue(page.nothing.get_visible())
        self.assertFalse(page.since.get_visible())
        self.assertFalse(self.shell._recent.statistics_row.get_visible())
        self.win.hidden_games.set_hidden([rom], False)
        self.assertFalse(page.nothing.get_visible())
        self.assertTrue(self.shell._recent.statistics_row.get_visible())

    def test_the_hints_name_what_a_does(self):
        self.play_a_little()
        self.show()
        page = self.open()
        self.wait_for_layout(page.rows)
        glyphs = self.win.navigation.glyphs()
        self.assertEqual(page.hints(glyphs, self.said)[0][1], self.said("big_picture.hints.pick"))
        self.rows(page, RecentRow)[0].grab_focus()
        self.assertEqual(page.hints(glyphs, self.said)[0][1], self.said("big_picture.hints.details"))
        self.rows(page, TimeRow)[0].grab_focus()
        self.assertEqual([text for _glyph, text in page.hints(glyphs, self.said)], [
            self.said("stats.period"), self.said("hints.back"),
        ])


if __name__ == "__main__":
    unittest.main()
