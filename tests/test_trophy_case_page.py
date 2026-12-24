"""The Trophy Case page (issue 1476): the games mastered, then completed."""

import time
import unittest
from unittest import mock

from tests.bigpicture_harness import BigPictureCase
from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.platform_marks import pin_not_macos
from tests.window_harness import WindowCase

setUpModule, tearDownModule = pin_not_macos("openemux.ui.window")

if HAVE_DISPLAY:
    from gi.repository import Adw, Gtk

    from openemux.ui.scopes import ALL_CONSOLES_ID, FAVORITES_ID, TROPHIES_ID, landing_view, sidebar_row_ids

CHRONO = "Chrono Trigger"
SUPER = "Super Metroid"
METROID = "Metroid"

#: 2026-12-03 and 2026-12-10, at noon.
EARLY = time.mktime((2026, 12, 3, 12, 0, 0, 0, 0, -1))
LATE = time.mktime((2026, 12, 10, 12, 0, 0, 0, 0, -1))


class _TrophyCase(WindowCase):
    def named(self, name):
        for console in self.library:
            for rom in self.win.playlist_manager.load_playlist(console):
                if rom["name"] == name:
                    return rom
        raise AssertionError(name)

    def status(self, name, status, when=EARLY):
        with mock.patch.object(self.win.game_metadata, "_clock", return_value=when):
            self.win.metadata.set_status([self.named(name)], status)
        self.pump()

    def rows(self):
        rows = []
        while (row := self.win.console_list.get_row_at_index(len(rows))) is not None:
            rows.append(row.id)
        return rows

    def show(self):
        self.win.sidebar.select(TROPHIES_ID)
        self.pump()
        return self.win.pages.grid_for(TROPHIES_ID)

    def sections(self):
        group = self.show()
        if group is None:
            return []
        return [
            (section.console, [entry.rom["name"] for entry in section.grid.entries()]) for section in group.sections
        ]

    def award(self, name, kind, date, game_id=10, md5="aa"):
        """The cache holds ``kind`` for the game ``name`` is, as a refresh leaves it."""
        cache = self.win.achievements.cache
        cache.remember_hash(self.named(name)["path"], 3, (1, 2), md5)
        self._index[md5] = game_id
        self._games[game_id] = {"total": 10, "awarded": 10, "award": kind, "award_date": date}
        cache.set_index(3, dict(self._index), {gid: 10 for gid in self._index.values()}, now=1)
        cache.set_progress(dict(self._games), now=2)
        self.win.refresh_trophies()
        self.pump()

    def signed_in(self):
        self._index, self._games = {}, {}
        patcher = mock.patch.object(self.win.achievements, "enabled", return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)


class ThePlaceInTheSidebarTests(unittest.TestCase):
    @needs_display
    def test_it_comes_after_favorites(self):
        self.assertEqual(
            sidebar_row_ids(["SFC"], has_favorites=True, has_trophies=True),
            [ALL_CONSOLES_ID, FAVORITES_ID, TROPHIES_ID, "SFC"],
        )

    @needs_display
    def test_it_is_a_destination_only_while_its_row_exists(self):
        self.assertEqual(landing_view(["FC"], TROPHIES_ID, has_trophies=True), TROPHIES_ID)
        self.assertEqual(landing_view(["FC"], TROPHIES_ID), ALL_CONSOLES_ID)


@needs_display
class RowTests(_TrophyCase):
    def test_no_row_until_a_game_is_finished(self):
        self.assertNotIn(TROPHIES_ID, self.rows())
        self.assertFalse(self.win.trophy_case.has_trophies())
        self.status(CHRONO, "playing")
        self.assertNotIn(TROPHIES_ID, self.rows())
        self.status(CHRONO, "mastered")
        self.assertIn(TROPHIES_ID, self.rows())
        self.assertEqual(self.win.sidebar.label_for(TROPHIES_ID), self.said("sidebar.trophies"))

    def test_the_row_sits_after_favorites(self):
        self.win.playlist_manager.toggle_favorite(self.named(METROID))
        self.win.refresh_library()
        self.pump()
        self.status(CHRONO, "completed")
        rows = self.rows()
        self.assertEqual(rows.index(TROPHIES_ID), rows.index(FAVORITES_ID) + 1)
        # A rebuild of the whole sidebar puts it there too.
        self.win.refresh_library()
        self.pump()
        rows = self.rows()
        self.assertEqual(rows.index(TROPHIES_ID), rows.index(FAVORITES_ID) + 1)

    def test_a_rebuilt_library_lands_back_on_it(self):
        self.status(CHRONO, "completed")
        self.show()
        self.win.refresh_library()
        self.pump()
        self.assertEqual(self.win.current_console, TROPHIES_ID)

    def test_the_last_trophy_gone_while_on_the_page(self):
        self.status(CHRONO, "mastered")
        self.show()
        self.status(CHRONO, "")
        # The row stays under the user, the page explains.
        self.assertIn(TROPHIES_ID, self.rows())
        page = self.win.pages.scroll_for(TROPHIES_ID).get_child()
        if isinstance(page, Gtk.Viewport):
            page = page.get_child()
        self.assertIsInstance(page, Adw.StatusPage)
        self.assertEqual(page.get_title(), self.said("trophies.empty.title"))
        self.win.sidebar.select(ALL_CONSOLES_ID)
        self.pump()
        self.win.sidebar.sync_trophies_row()
        self.assertNotIn(TROPHIES_ID, self.rows())

    def test_a_game_whose_file_is_gone_brings_no_row(self):
        self.win.game_metadata.set_fields("/nowhere/Gone.sfc", {"status": "mastered"})
        self.assertFalse(self.win.trophy_case.has_trophies())
        with mock.patch.object(self.win, "library_consoles", []):
            self.status(CHRONO, "mastered")
            self.assertFalse(self.win.trophy_case.has_trophies())


@needs_display
class PageTests(_TrophyCase):
    def test_two_groups_newest_first(self):
        self.status(CHRONO, "completed", when=EARLY)
        self.status(METROID, "completed", when=LATE)
        self.status(SUPER, "mastered", when=EARLY)
        self.assertEqual(self.sections(), [("mastered", [SUPER]), ("completed", [METROID, CHRONO])])
        headers = [section.header for section in self.win.pages.grid_for(TROPHIES_ID).sections]
        names = [header.get_first_child().get_next_sibling().get_label() for header in headers]
        self.assertEqual(names, [self.said("play_status.mastered"), self.said("play_status.completed")])
        self.assertEqual(self.win.trophy_case.entries(), [self.named(n) for n in (SUPER, METROID, CHRONO)])

    def test_only_one_group_when_the_other_is_empty(self):
        self.status(METROID, "completed")
        self.assertEqual(self.sections(), [("completed", [METROID])])

    def test_the_line_under_each_card(self):
        self.status(CHRONO, "mastered", when=EARLY)
        self.show()
        rom = self.named(CHRONO)
        date = self.said("date.full", day=3, month=self.said("date.month.12"), year=2026)
        line = self.said("trophies.caption", console="Super Nintendo Entertainment System", date=date)
        caption = self.win.trophy_case.caption(rom)
        self.assertIn(date, caption)
        self.assertEqual(caption, self.win.trophy_case.accessible_caption(rom))
        self.assertTrue(caption.endswith(line.rsplit(" · ", 1)[1]))
        self.assertIsNone(self.win.trophy_case.caption(self.named(METROID)))
        self.assertIsNone(self.win.trophy_case.accessible_caption(self.named(METROID)))

    def test_a_status_with_no_date_shows_the_console_alone(self):
        self.status(CHRONO, "mastered")
        with mock.patch.object(self.win.game_metadata, "status_record", return_value=None):
            self.show()
            self.win.pages.ensure_trophies_loaded()
            rom = self.named(CHRONO)
            self.assertEqual(self.win.trophy_case.caption(rom), self.win.sidebar.label_for("SFC"))

    def test_the_page_changes_no_status(self):
        self.status(CHRONO, "mastered")
        before = self.win.game_metadata.metadata_file.read_text()
        self.show()
        self.win.pages.ensure_trophies_loaded()
        self.assertEqual(self.win.game_metadata.metadata_file.read_text(), before)

    def test_a_status_change_moves_the_game_on_an_open_page(self):
        self.status(CHRONO, "completed")
        self.assertEqual(self.sections(), [("completed", [CHRONO])])
        self.status(CHRONO, "mastered")
        group = self.win.pages.grid_for(TROPHIES_ID)
        self.assertEqual([s.console for s in group.sections], ["mastered"])

    def test_a_date_change_alone_redraws_the_page(self):
        self.status(CHRONO, "completed", when=EARLY)
        self.show()
        grid = self.win.pages.grid_for(TROPHIES_ID)
        with mock.patch.object(self.win.game_metadata, "status_record", return_value={"by": "user", "at": "2026-12-20"}):
            self.win.pages.ensure_trophies_loaded()
        self.assertIsNot(self.win.pages.grid_for(TROPHIES_ID), grid)

    def test_hidden_games_leave_and_come_back(self):
        self.status(CHRONO, "mastered")
        self.status(METROID, "mastered")
        self.show()
        self.win.hidden_games.set_hidden([self.named(CHRONO)], True)
        self.pump()
        self.assertEqual(self.sections(), [("mastered", [METROID])])
        self.win.hidden_games.set_hidden([self.named(CHRONO)], False)
        self.pump()
        self.assertEqual(sorted(self.sections()[0][1]), [CHRONO, METROID])

    def test_the_title_the_search_and_the_other_reloads(self):
        self.status(CHRONO, "mastered")
        self.show()
        self.assertEqual(self.win.window_title.get_title(), self.said("sidebar.trophies"))
        self.assertIn(self.said("sidebar.trophies"), self.win.search_entry.get_placeholder_text())
        with mock.patch.object(self.win.pages, "ensure_trophies_loaded") as loaded:
            self.win._reload_current_page()
            self.win._on_refresh_clicked(None)
            self.win._on_cover_sync_done_ui("task", {"downloaded": 0, "skipped": 0, "errors": 0})
        self.assertEqual(loaded.call_count, 3)
        with mock.patch.object(self.win, "refresh_rom_artwork") as artwork:
            self.win._reveal_pending = [self.named(CHRONO)]
            self.win._flush_cover_reveal()
        artwork.assert_called_once()

    def test_a_refresh_off_the_page_leaves_it_unbuilt(self):
        with mock.patch.object(self.win, "_notify_big_picture_library") as told:
            self.win.refresh_trophies()
        # Big Picture's shelf hears of it, whatever changed it (a sign-out too).
        told.assert_called_once_with()
        self.assertIsNone(self.win.pages.grid_for(TROPHIES_ID))
        self.win.pages.forget(TROPHIES_ID)
        # No page any more: loading it is a no-op.
        self.win.pages.ensure_trophies_loaded()
        self.assertFalse(self.win.pages.has(TROPHIES_ID))


@needs_display
class RetroAchievementsTests(_TrophyCase):
    def setUp(self):
        super().setUp()
        self.signed_in()

    def test_an_award_lists_the_game_and_keeps_its_status(self):
        self.status(CHRONO, "playing")
        self.award(CHRONO, "mastered", "2026-12-05T10:00:00+00:00")
        self.win.achievements._redraw()
        self.pump()
        self.assertIn(TROPHIES_ID, self.rows())
        self.assertEqual(self.sections(), [("mastered", [CHRONO])])
        self.assertEqual(self.win.game_metadata.value(self.named(CHRONO)["path"], "status"), "playing")
        rom = self.named(CHRONO)
        caption = self.win.trophy_case.caption(rom)
        self.assertEqual(caption, self.said("trophies.caption.ra", caption=caption.rsplit(" · ", 1)[0]))
        spoken = self.win.trophy_case.accessible_caption(rom)
        self.assertEqual(spoken, self.said("trophies.a11y.ra", caption=caption.rsplit(" · ", 1)[0]))
        card = self.win.pages.grid_for(TROPHIES_ID).sections[0].grid.entries()[0]
        self.assertIsNotNone(card)

    def test_two_files_of_one_game_show_once(self):
        self.award(CHRONO, "completed", "2026-12-05", game_id=10, md5="aa")
        self.award(SUPER, "completed", "2026-12-05", game_id=10, md5="bb")
        self.assertEqual(self.sections(), [("completed", [CHRONO])])

    def test_one_game_refreshed_brings_its_award(self):
        self.award(CHRONO, "completed", "2026-12-05")
        self.show()
        with mock.patch.object(self.win.achievements, "_apply_awards"):
            self.win.achievements._on_game_done(self.named(CHRONO)["path"], True, None)
        self.assertEqual(self.sections(), [("completed", [CHRONO])])

    def test_signed_out_the_awards_leave(self):
        self.award(CHRONO, "mastered", "2026-12-05")
        self.assertTrue(self.win.trophy_case.has_trophies())
        with mock.patch.object(self.win.achievements, "enabled", return_value=False):
            self.assertFalse(self.win.trophy_case.has_trophies())
            self.win.achievements.account_changed()
            self.pump()
            self.assertNotIn(TROPHIES_ID, self.rows())


@needs_display
class BigPictureTests(BigPictureCase):
    def cards(self):
        return {card.scope_id: card for card in self.shell.shelf.cards}

    def test_the_shelf_card_comes_with_the_first_trophy(self):
        self.assertNotIn(TROPHIES_ID, self.cards())
        with mock.patch.object(self.win.game_metadata, "_clock", return_value=EARLY):
            self.win.metadata.set_status([self.rom("SFC")], "mastered")
        self.pump()
        self.shell.shelf.refresh()
        self.assertIn(TROPHIES_ID, self.cards())
        self.assertEqual(self.shell.game_count(TROPHIES_ID), 1)
        self.shell.open_library(TROPHIES_ID)
        self.pump()
        self.assertEqual(self.win.current_console, TROPHIES_ID)
        page = self.visible_page()
        self.assertEqual(page.title_label.get_label(), self.said("sidebar.trophies"))
        self.assertEqual(page.eyebrow_label.get_label(), self.said("big_picture.shelf.library").upper())


if __name__ == "__main__":
    unittest.main()
