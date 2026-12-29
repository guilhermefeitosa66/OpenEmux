"""RetroAchievements in the library window (issue 1026). No network: the
client is faked and the worker threads run inline."""

import threading
import unittest
from pathlib import Path
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.window_harness import WindowCase

if HAVE_DISPLAY:
    from gi.repository import GLib, Gtk

    from openemux.core import achievements_sync, cheevos_hash
    from openemux.core.achievements_cache import Progress
    from openemux.core.library_view import SORT_ACHIEVEMENTS, VIEW_MODE_LIST
    from openemux.core.retroachievements_web import WebApiError
    from openemux.ui import achievements_section as section_module
    from openemux.ui import library_achievements as module
    from openemux.ui.achievements_section import AchievementsSection, AchievementsSetupHint
    from openemux.ui.game_details import GameDetailsDialog
    from openemux.ui.grid import _cell_value


class FakeClient:
    def __init__(self, case):
        self.case = case
        self.error = None
        self.detail = None
        self.versions = []
        self.times = {}
        self.calls = []

    def game_list(self, console_id):
        self.calls.append(("list", console_id))
        if self.error:
            raise self.error
        hashes, totals = self.case.index.get(console_id, ({}, {}))
        return hashes, totals, self.case.titles.get(console_id, {})

    def game_hashes(self, game_id):
        self.calls.append(("versions", game_id))
        if self.error:
            raise self.error
        return self.versions

    def game_progression(self, game_id):
        self.calls.append(("times", game_id))
        if self.error:
            raise self.error
        return self.times

    def completion_progress(self):
        self.calls.append(("progress",))
        return self.case.progress

    def game_progress(self, game_id):
        self.calls.append(("game", game_id))
        if self.error:
            raise self.error
        return self.detail


DETAIL = {
    "title": "Chrono",
    "total": 3,
    "awarded": 2,
    "awarded_hardcore": 1,
    "achievements": [
        {"id": 1, "title": "First", "description": "Start", "points": 5, "badge": "111", "order": 1,
         "earned": "2026-11-28 10:00:00", "earned_hardcore": "2026-11-28 10:00:00"},
        {"id": 2, "title": "Second", "description": "Go on", "points": 10, "badge": "222", "order": 2,
         "earned": "2026-11-29 11:00:00", "earned_hardcore": ""},
        {"id": 3, "title": "Third", "description": "", "points": 25, "badge": "333", "order": 3,
         "earned": "", "earned_hardcore": ""},
    ],
}


#: DETAIL with how many players have each achievement (issue 1380).
RATED = dict(
    DETAIL,
    players=1000,
    players_hardcore=100,
    achievements=[
        dict(DETAIL["achievements"][0], awarded_by=800, awarded_by_hardcore=50),
        dict(DETAIL["achievements"][1], awarded_by=300, awarded_by_hardcore=20),
        dict(DETAIL["achievements"][2], awarded_by=5, awarded_by_hardcore=1),
    ],
)


#: RATED with rare achievements (issue 1480): "First" unlocked by 4% (5% of
#: hardcore players), "Second" by 9.6%, which shows as "10%" and is not rare
#: (5% of hardcore players), "Third" locked, by 0.5%.
RARE = dict(
    RATED,
    achievements=[
        dict(DETAIL["achievements"][0], awarded_by=40, awarded_by_hardcore=5),
        dict(DETAIL["achievements"][1], awarded_by=96, awarded_by_hardcore=5),
        dict(DETAIL["achievements"][2], awarded_by=5, awarded_by_hardcore=1),
    ],
)


class _Case(WindowCase):
    def setUp(self):
        super().setUp()
        cheevos_hash.forget()
        self.ach = self.win.achievements
        self.ach._start_thread = lambda target: target()
        self.client = FakeClient(self)
        self.ach._client = lambda: self.client
        self.sfc = self.rom("SFC", 0)
        self.sfc2 = self.rom("SFC", 1)
        # The throwaway ROMs are all alike: tell them apart by content.
        Path(self.sfc["path"]).write_bytes(b"chrono" * 100)
        Path(self.sfc2["path"]).write_bytes(b"metroid" * 100)
        sfc_hash = cheevos_hash.game_hash(self.sfc["path"], "SFC")
        other_hash = cheevos_hash.game_hash(self.sfc2["path"], "SFC")
        self.index = {3: ({sfc_hash: 100, other_hash: 101}, {100: 3, 101: 4})}
        self.titles = {3: {100: "Chrono", 101: "Metroid"}}
        self.progress = {100: {"total": 3, "awarded": 1, "awarded_hardcore": 0}}
        self.store = self.config.achievements

    def sign_in(self, key="key"):
        self.store.set_account("player", "token")
        self.store.set_web_api_key(key)
        self.ach.account_changed()
        self.pump()


@needs_display
class AccountTests(_Case):
    def test_off_until_signed_in_with_a_key(self):
        self.assertFalse(self.ach.enabled())
        self.assertIsNone(self.ach.progress_for(self.sfc["path"]))
        self.assertEqual(self.ach.details(self.sfc["path"]), (None, None))
        self.assertFalse(self.ach.start_refresh())
        self.store.set_account("player", "token")
        self.assertFalse(self.ach.account_changed())
        self.assertEqual(self.client.calls, [])

    def test_signing_in_refreshes_and_signing_out_forgets(self):
        self.sign_in()
        self.assertTrue(self.ach.enabled())
        self.assertEqual(self.client.calls, [("list", 3), ("list", 7), ("progress",)])
        self.assertEqual(self.ach.progress_for(self.sfc["path"]), Progress(100, 3, 1, 0))
        self.store.sign_out()
        self.ach.account_changed()
        self.assertFalse(self.ach.enabled())
        self.store.set_account("player", "token")
        self.store.set_web_api_key("key")
        self.ach._enabled = True
        # Signed out, the progress went with the account; the index stayed.
        self.assertEqual(self.ach.progress_for(self.sfc["path"]), Progress(100, 3, 0, 0))

    def test_the_client_is_the_accounts(self):
        self.store.set_account("player", "token")
        self.store.set_web_api_key("key")
        client = module.LibraryAchievements._client(self.ach)
        self.assertEqual((client.username, client.api_key), ("player", "key"))

    def test_a_running_refresh_is_cancelled_by_an_account_change(self):
        self.sign_in()
        cancel = threading.Event()
        self.ach._cancel = cancel
        self.ach._again = True
        self.store.sign_out()
        self.ach.account_changed()
        self.assertTrue(cancel.is_set())
        self.assertIsNone(self.ach._cancel)
        self.assertIsNone(self.ach._again)

    def test_a_game_answer_for_the_old_account_is_dropped(self):
        self.sign_in()
        self.client.detail = DETAIL
        real = self.client.game_progress

        def answer_after_sign_out(game_id):
            self.store.sign_out()
            self.ach.account_changed()
            return real(game_id)

        self.client.game_progress = answer_after_sign_out
        done = []
        self.ach.refresh_game(self.sfc["path"], on_done=done.append)
        self.pump()
        self.assertEqual(done, [False])
        self.assertIsNone(self.ach.cache.details(100))


@needs_display
class RefreshTests(_Case):
    def test_progress_goes_through_the_banner(self):
        self.store.set_account("player", "token")
        self.store.set_web_api_key("key")
        self.ach._enabled = True
        with mock.patch.object(self.win.tasks, "begin", return_value="t") as begin, \
                mock.patch.object(self.win.tasks, "update") as update, \
                mock.patch.object(self.win.tasks, "finish") as finish:
            self.assertTrue(self.ach.start_refresh())
            self.pump()
        begin.assert_called_once()
        self.assertTrue(update.called)
        finish.assert_called_once_with("t")
        self.assertFalse(self.ach.running)

    def test_asked_twice_runs_once_more(self):
        self.sign_in()
        self.client.calls.clear()
        self.ach._cancel = threading.Event()
        self.assertFalse(self.ach.start_refresh(force=True))
        self.assertTrue(self.ach._again)
        self.ach._on_refresh_done("x", self.ach._cancel, achievements_sync.DONE, None, False)
        self.pump()
        self.assertEqual(self.client.calls, [("progress",)])
        self.assertIsNone(self.ach._again)

    def test_a_cancelled_run_does_not_run_again(self):
        self.sign_in()
        self.ach._again = False
        with mock.patch.object(self.ach, "start_refresh") as again:
            self.ach._on_refresh_done("x", object(), achievements_sync.CANCELLED, None, False)
        again.assert_not_called()

    def test_a_forced_failure_says_so_and_a_quiet_one_does_not(self):
        self.sign_in()
        self.client.error = WebApiError("down")
        self.ach.cache._index.clear()
        with self.assertLogs("openemux.core.achievements_sync", "INFO"):
            self.ach.start_refresh(force=False)
            self.pump()
        self.assertNotIn(self.said("achievements.toast.failed"), self.toasts)
        # Old copies are asked for again only when forced.
        self.ach.cache._index.clear()
        with self.assertLogs("openemux.core.achievements_sync", "INFO"):
            self.ach.start_refresh(force=True)
            self.pump()
        self.assertIn(self.said("achievements.toast.failed"), self.toasts)

    def test_a_crash_in_the_worker_still_ends_the_banner(self):
        self.sign_in()
        with mock.patch.object(achievements_sync, "run_refresh", side_effect=RuntimeError("bug")), \
                self.assertLogs(module.logger, "ERROR"):
            self.ach.start_refresh(force=True)
            self.pump()
        self.assertFalse(self.ach.running)
        self.assertIn(self.said("achievements.toast.failed"), self.toasts)

    def test_the_page_is_reordered_when_sorted_by_progress(self):
        self.sign_in()
        self.win.sidebar.select("SFC")
        self.win._apply_sort_order(SORT_ACHIEVEMENTS)
        with mock.patch.object(self.win, "_reload_current_page") as reload:
            self.ach._redraw()
        reload.assert_called_once()
        self.win._apply_sort_order("meta_achievements_desc")
        with mock.patch.object(self.win, "_reload_current_page") as reload:
            self.ach._redraw()
        reload.assert_called_once()

    def test_a_refresh_re_filters_only_for_the_achievements_filter(self):
        # Issue 1050: re-filtering the page on every refresh was work done in
        # the middle of whatever the user was clicking.
        self.sign_in()
        self.win._filter_has_achievements = False
        with mock.patch.object(self.win, "apply_library_filters") as refilter:
            self.ach._on_refresh_done("x", object(), achievements_sync.DONE, None, False)
            self.ach._on_game_done(self.sfc["path"], True, None)
        refilter.assert_not_called()
        self.win._filter_has_achievements = True
        with mock.patch.object(self.win, "apply_library_filters") as refilter:
            self.ach._on_refresh_done("x", object(), achievements_sync.DONE, None, False)
            self.ach._on_game_done(self.sfc["path"], True, None)
        self.assertEqual(refilter.call_count, 2)

    def test_scans_and_game_sessions_refresh(self):
        with mock.patch.object(self.ach, "start_refresh") as refresh:
            self.win._lookup_new_games()
        refresh.assert_called_once_with()
        self.sign_in()
        self.client.detail = DETAIL
        self.win.on_game_ended(self.sfc)
        self.pump()
        self.assertIn(("game", 100), self.client.calls)
        self.assertEqual(self.ach.progress_for(self.sfc["path"]), Progress(100, 3, 2, 1))
        self.store.sign_out()
        self.ach.account_changed()
        self.client.calls.clear()
        self.ach.on_game_ended(self.sfc)
        self.assertEqual(self.client.calls, [])


@needs_display
class GameTests(_Case):
    def test_one_game(self):
        self.sign_in()
        self.client.detail = DETAIL
        done = []
        self.assertTrue(self.ach.refresh_game(self.sfc["path"], on_done=done.append))
        self.pump()
        self.assertEqual(done, [True])
        game_id, detail = self.ach.details(self.sfc["path"])
        self.assertEqual((game_id, detail["title"]), (100, "Chrono"))

    def test_a_game_without_a_set(self):
        self.sign_in()
        self.assertFalse(self.ach.refresh_game("/not/in/library.sfc"))

    def test_a_failed_or_crashed_game(self):
        self.sign_in()
        self.client.error = WebApiError("down")
        done = []
        with self.assertLogs("openemux.core.achievements_sync", "INFO"):
            self.ach.refresh_game(self.sfc["path"], on_done=done.append)
            self.pump()
        with mock.patch.object(achievements_sync, "refresh_game", side_effect=RuntimeError("bug")), \
                self.assertLogs(module.logger, "ERROR"):
            self.ach.refresh_game(self.sfc["path"], on_done=done.append)
            self.pump()
        self.assertEqual(done, [False, False])

    def test_badges_arrive_one_by_one(self):
        got = []
        badge = Path(self.tmp) / "b.png"
        with mock.patch.object(module, "fetch_badge", side_effect=[badge, None, badge]) as fetch:
            self.ach.load_badges(DETAIL["achievements"], lambda i, p: got.append((i, p)))
            self.pump()
        self.assertEqual(got, [(0, badge), (2, badge)])
        self.assertEqual([c.args[2] for c in fetch.call_args_list], [False, False, True])

    def test_renames_and_deletions_follow(self):
        self.sign_in()
        self.ach.repath(self.sfc["path"], "/moved.sfc")
        self.assertIsNotNone(self.ach.progress_for("/moved.sfc"))
        self.ach.forget("/moved.sfc")
        self.assertIsNone(self.ach.progress_for("/moved.sfc"))

    def test_format_date(self):
        self.assertEqual(module.format_date("2026-11-28 10:00:00"), "2026-11-28")
        self.assertEqual(module.format_date("2026-11-28T10:00:00Z"), "2026-11-28")
        self.assertEqual(module.format_date(None), "")


@needs_display
class CardTests(_Case):
    def cards(self, grid):
        return {card.rom["path"]: card for card in grid._bound.values()}

    def test_the_pill_and_the_bar(self):
        self.sign_in()
        self.win._reload_current_page()
        grid = self.show_with_cards("SFC")
        cards = self.cards(grid)
        card = cards[self.sfc["path"]]
        self.assertTrue(card.achievements_pill.get_visible())
        self.assertEqual(card.achievements_label.get_label(), "1/3")
        self.assertTrue(card.achievements_bar.get_visible())
        self.assertAlmostEqual(card.achievements_bar.get_fraction(), 1 / 3)
        other = cards[self.sfc2["path"]]
        self.assertEqual(other.achievements_label.get_label(), "0/4")
        self.assertFalse(other.achievements_bar.get_visible())
        # Mastered: the pill takes the accent.
        self.ach.cache.set_details(100, {"total": 3, "awarded": 3, "achievements": []}, now=1)
        self.assertTrue(grid.refresh_rom_achievements(self.sfc["path"]))
        self.assertTrue(card.achievements_pill.has_css_class("mastered"))
        self.ach.cache.set_details(100, {"total": 3, "awarded": 2, "achievements": []}, now=1)
        grid.refresh_achievements()
        self.assertFalse(card.achievements_pill.has_css_class("mastered"))
        self.assertFalse(grid.refresh_rom_achievements("/nowhere.sfc"))
        card._sync_accessible_description()

    def test_a_refresh_redraws_only_the_cards_that_changed(self):
        # Issue 1050: in place, card by card.
        self.sign_in()
        self.win._reload_current_page()
        grid = self.show_with_cards("SFC")
        cards = self.cards(grid)
        changed, same = cards[self.sfc["path"]], cards[self.sfc2["path"]]
        self.assertFalse(changed.achievements_stale())
        self.ach.cache.set_details(100, {"total": 3, "awarded": 3, "achievements": []}, now=1)
        self.assertTrue(changed.achievements_stale())
        self.assertFalse(same.achievements_stale())
        with mock.patch.object(same, "sync_achievements") as untouched:
            grid.refresh_achievements()
        untouched.assert_not_called()
        self.assertEqual(changed.achievements_label.get_label(), "3/3")
        self.assertFalse(changed.achievements_stale())

    def test_signing_out_takes_the_pills_off_every_page(self):
        # Issue 1050: console pages off screen keep their cards now.
        self.sign_in()
        self.win._reload_current_page()
        grid = self.show_with_cards("SFC")
        self.win.sidebar.select("FC")
        self.pump()
        card = self.cards(grid)[self.sfc["path"]]
        self.assertTrue(card.achievements_pill.get_visible())
        self.store.sign_out()
        self.ach.account_changed()
        self.assertFalse(card.achievements_pill.get_visible())

    def test_an_empty_set_shows_no_pill(self):
        self.sign_in()
        grid = self.show_with_cards("SFC")
        card = next(iter(grid._bound.values()))
        with mock.patch.object(card.ctx, "achievements", lambda _path: Progress(1, 0, 0, 0)):
            card.sync_achievements()
        self.assertFalse(card.achievements_pill.get_visible())

    def test_signed_out_no_pill(self):
        grid = self.show_with_cards("SFC")
        for card in grid._bound.values():
            self.assertFalse(card.achievements_pill.get_visible())
            card.entry = None
            self.assertIsNone(card._achievements_progress())

    def test_the_table_column(self):
        self.sign_in()
        self.config.set_table_columns(["achievements"])
        self.win._apply_view_mode(VIEW_MODE_LIST)
        self.win._reload_current_page()
        grid = self.show_with_cards("SFC")
        card = self.cards(grid)[self.sfc["path"]]
        self.assertIsNone(card.achievements_pill)
        card.sync_achievements()
        self.assertEqual(card.column_labels[0][1].get_label(), self.said(
            "achievements.cell.progress", unlocked=1, total=3, percent=33))
        self.assertEqual(self.ach.cell_text(self.sfc2["path"]), "0/4")
        self.assertEqual(self.ach.cell_text("/none.sfc"), "")
        self.ach.cache.set_details(100, {"total": 3, "awarded": 3}, now=1)
        self.assertEqual(self.ach.cell_text(self.sfc["path"]), self.said(
            "achievements.cell.mastered", unlocked=3, total=3))
        self.assertIn("achievements", self.win.metadata.columns_for({"view_mode": VIEW_MODE_LIST}))
        choices = self.win.metadata.column_choices()
        self.assertEqual(choices[-1], "achievements")
        self.store.sign_out()
        self.ach.account_changed()
        self.assertNotIn("achievements", self.win.metadata.columns_for({"view_mode": VIEW_MODE_LIST}))
        self.assertEqual(len(self.win.metadata.column_choices()), len(choices) - 1)

    def table_rows(self):
        self.sign_in()
        self.config.set_table_columns(["genre", "achievements"])
        self.win._apply_view_mode(VIEW_MODE_LIST)
        self.win._reload_current_page()
        grid = self.show_with_cards("SFC")
        return grid, self.cards(grid)

    def test_the_table_cell_has_the_trophy_and_the_bar(self):
        # Issue 1545: the card's trophy and bar, in the row's column.
        grid, rows = self.table_rows()
        row = rows[self.sfc["path"]]
        cell = row.achievements_cell
        self.assertIs(cell.label, row.column_labels[1][1])
        self.assertTrue(cell.icon.get_visible())
        self.assertEqual(cell.bar.get_opacity(), 1)
        self.assertTrue(cell.bar.has_css_class("achievements-bar"))
        self.assertAlmostEqual(cell.bar.get_fraction(), 1 / 3)
        self.assertFalse(cell.has_css_class("mastered"))
        # Nothing at 0, as the card hides its bar.
        other = rows[self.sfc2["path"]].achievements_cell
        self.assertTrue(other.icon.get_visible())
        self.assertEqual(other.bar.get_opacity(), 0)
        # Mastered: the accent trophy and a full bar, redrawn in place.
        self.ach.cache.set_details(100, {"total": 3, "awarded": 3, "achievements": []}, now=1)
        self.assertTrue(grid.refresh_rom_achievements(self.sfc["path"]))
        self.assertTrue(cell.has_css_class("mastered"))
        self.assertEqual(cell.bar.get_fraction(), 1.0)
        self.ach.cache.set_details(100, {"total": 3, "awarded": 2, "achievements": []}, now=1)
        grid.refresh_achievements()
        self.assertFalse(cell.has_css_class("mastered"))
        self.assertAlmostEqual(cell.bar.get_fraction(), 2 / 3)

    def test_a_game_without_a_set_leaves_the_cell_empty(self):
        _grid, rows = self.table_rows()
        row = rows[self.sfc["path"]]
        cell = row.achievements_cell
        self.ach.cache.set_details(100, {"total": 3, "awarded": 3, "achievements": []}, now=1)
        row.sync_columns()
        self.assertTrue(cell.has_css_class("mastered"))
        # A recycled row lands on a game with no set: nothing of the last one stays.
        with mock.patch.object(row.ctx, "achievements", lambda _path: None):
            row.sync_columns()
        self.assertFalse(cell.icon.get_visible())
        self.assertEqual(cell.bar.get_opacity(), 0)
        self.assertFalse(cell.has_css_class("mastered"))
        # An empty set is no set, on the card and here.
        with mock.patch.object(row.ctx, "achievements", lambda _path: Progress(1, 0, 0, 0)):
            row.sync_columns()
        self.assertFalse(cell.icon.get_visible())

    def test_the_table_cell_says_the_progress(self):
        _grid, rows = self.table_rows()
        cell = rows[self.sfc["path"]].achievements_cell
        said = self.said("achievements.card.a11y", unlocked=1, total=3)
        with mock.patch.object(cell.label, "update_property") as update:
            cell.show(Progress(100, 3, 1, 0), self.win.t)
            update.assert_called_once_with([Gtk.AccessibleProperty.LABEL], [said])
            update.reset_mock()
            cell.show(None, None)
            update.assert_called_once_with([Gtk.AccessibleProperty.LABEL], [""])

    def test_the_cell_is_as_tall_whatever_the_progress(self):
        # Code review: hiding the bar made in-progress rows taller.
        _grid, rows = self.table_rows()
        cell = rows[self.sfc["path"]].achievements_cell
        heights = []
        for progress in (Progress(100, 3, 1, 0), Progress(100, 3, 0, 0), None):
            cell.show(progress, self.win.t)
            heights.append(cell.measure(Gtk.Orientation.VERTICAL, 200)[1])
        self.assertEqual(len(set(heights)), 1)
        self.assertTrue(cell.bar.get_visible())

    def test_a_narrow_column_keeps_the_trophy_and_the_bar(self):
        # The bar asks no width of its own: the column shrinks to the trophy
        # and an ellipsis, not to Adwaita's 150 px trough.
        _grid, rows = self.table_rows()
        cell = rows[self.sfc["path"]].achievements_cell
        minimum, natural, _b, _bn = cell.measure(Gtk.Orientation.HORIZONTAL, -1)
        self.assertLess(minimum, 60)
        self.assertGreaterEqual(natural, minimum)

    def test_rows_without_the_column_build_no_cell(self):
        self.sign_in()
        self.config.set_table_columns(["genre"])
        self.win._apply_view_mode(VIEW_MODE_LIST)
        self.win._reload_current_page()
        grid = self.show_with_cards("SFC")
        for row in grid._bound.values():
            self.assertIsNone(row.achievements_cell)
            row.sync_columns()

    def test_cell_values(self):
        store = mock.Mock()
        store.value.return_value = "Square"
        self.assertIs(_cell_value(None, None), None)
        self.assertEqual(_cell_value(store, None), store.value)
        value = _cell_value(store, self.ach)
        self.assertEqual(value("/x", "developer"), "Square")
        self.assertEqual(value("/x", "achievements"), "")
        self.assertEqual(_cell_value(None, self.ach)("/x", "developer"), "")


@needs_display
class MenuTests(_Case):
    def test_filter_and_sort_only_while_on(self):
        self.assertNotIn(SORT_ACHIEVEMENTS, self.win._sort_orders_for_scope())
        self.sign_in()
        self.assertIn(SORT_ACHIEVEMENTS, self.win._sort_orders_for_scope())

    def test_the_filter(self):
        self.sign_in()
        grid = self.show_with_cards("SFC")
        self.assertIsNone(self.win._with_achievements_filter(None))
        self.win.lookup_action("filter-has-achievements").activate(None)
        self.assertTrue(self.win._filter_has_achievements)
        key, predicate = self.win._with_achievements_filter(None)
        self.assertTrue(predicate(self.sfc))
        # A refresh that changed the cache makes a new key: the grid filters again.
        self.ach.cache.set_progress({}, now=1)
        self.assertNotEqual(self.win._with_achievements_filter(None)[0], key)
        self.assertFalse(predicate({"path": "/none.sfc"}))
        key, predicate = self.win._with_achievements_filter((("chips",), lambda rom: False))
        self.assertEqual((key[0], key[-1]), ("achievements", ("chips",)))
        self.assertFalse(predicate(self.sfc))
        self.assertTrue(grid.count() >= 1)
        self.win.lookup_action("filter-has-achievements").activate(None)
        self.assertFalse(self.win._filter_has_achievements)


class _FakePreferences:
    """The Settings dialog the hint opens, closed by hand."""

    def __init__(self):
        self.handlers = []

    def connect(self, signal, handler):
        self.handlers.append((signal, handler))

    def close(self):
        for signal, handler in self.handlers:
            if signal == "closed":
                handler(self)


@needs_display
class SetupHintTests(_Case):
    """Issue 1227: without a Web API key, Game details says what is missing."""

    def _children(self, box):
        children, child = [], box.get_first_child()
        while child is not None:
            children.append(child)
            child = child.get_next_sibling()
        return children

    def test_signed_out_it_asks_for_the_account_and_the_key(self):
        dialog = GameDetailsDialog(self.win, self.sfc)
        hint = dialog.achievements_setup
        self.assertIsNone(dialog.achievements_group)
        self.assertEqual(hint.get_title(), self.said("achievements.details.title"))
        self.assertEqual(hint.row.get_title(), self.said("achievements.details.setup.sign_in"))
        self.assertEqual(hint.button.get_label(), self.said("achievements.details.setup.open"))
        # Where the section goes: after the screenshots, before the settings.
        children = self._children(dialog.body)
        self.assertIs(children[children.index(dialog.screenshots_group) + 1], hint)
        self.assertEqual(self.client.calls, [])

    def test_signed_in_without_a_key_it_asks_for_the_key(self):
        self.sign_in(key="")
        self.assertFalse(self.ach.enabled())
        dialog = GameDetailsDialog(self.win, self.sfc)
        self.assertIsNone(dialog.achievements_group)
        self.assertEqual(
            dialog.achievements_setup.row.get_title(), self.said("achievements.details.setup.key")
        )

    def test_signed_in_with_a_key_the_section_as_before(self):
        self.sign_in()
        self.client.detail = DETAIL
        dialog = GameDetailsDialog(self.win, self.sfc)
        self.assertIsNone(dialog.achievements_setup)
        self.assertIsInstance(dialog.achievements_group, AchievementsSection)

    def test_the_button_opens_settings_at_the_key(self):
        dialog = GameDetailsDialog(self.win, self.sfc)
        prefs = _FakePreferences()
        with mock.patch.object(self.win, "_open_preferences", return_value=prefs) as opened:
            dialog.achievements_setup.button.emit("clicked")
        opened.assert_called_once_with(place="achievements")
        # Back from Settings signed in, still without a key: the line follows.
        self.store.set_account("player", "token")
        self.ach.account_changed()
        hint = dialog.achievements_setup
        prefs.close()
        self.assertIs(dialog.achievements_setup, hint)
        self.assertEqual(hint.row.get_title(), self.said("achievements.details.setup.key"))

    def test_back_with_a_key_the_section_takes_its_place(self):
        dialog = GameDetailsDialog(self.win, self.sfc)
        hint = dialog.achievements_setup
        prefs = _FakePreferences()
        with mock.patch.object(self.win, "_open_preferences", return_value=prefs):
            hint.open_settings()
        self.client.detail = DETAIL
        self.sign_in()
        prefs.close()
        self.assertIsNone(dialog.achievements_setup)
        self.assertIsInstance(dialog.achievements_group, AchievementsSection)
        children = self._children(dialog.body)
        self.assertNotIn(hint, children)
        self.assertIs(children[children.index(dialog.screenshots_group) + 1], dialog.achievements_group)
        # A second close (another Settings it opened) changes nothing.
        dialog._on_achievements_settings_closed()
        self.assertIsInstance(dialog.achievements_group, AchievementsSection)

    def test_details_closed_before_settings_are_left_alone(self):
        # Settings outlives the details it was opened from: nothing to swap.
        dialog = GameDetailsDialog(self.win, self.sfc)
        hint = dialog.achievements_setup
        prefs = _FakePreferences()
        with mock.patch.object(self.win, "_open_preferences", return_value=prefs):
            hint.open_settings()
        dialog._on_closed()
        self.client.detail = DETAIL
        self.sign_in()
        prefs.close()
        self.assertIs(dialog.achievements_setup, hint)
        self.assertIsNone(dialog.achievements_group)

    def test_big_picture_settings_or_no_listener_connect_nothing(self):
        hint = AchievementsSetupHint(self.win)
        prefs = _FakePreferences()
        with mock.patch.object(self.win, "_open_preferences", return_value=prefs):
            self.assertIs(hint.open_settings(), prefs)
        self.assertEqual(prefs.handlers, [])
        # Big Picture opens its own Settings and returns no dialog.
        hint.on_settings_closed = mock.Mock()
        with mock.patch.object(self.win, "_open_preferences", return_value=None):
            self.assertIsNone(hint.open_settings())
        hint.on_settings_closed.assert_not_called()


@needs_display
class DetailsTests(_Case):
    def setUp(self):
        super().setUp()
        self.sign_in()
        self.client.detail = DETAIL

    def test_no_section_while_off(self):
        # Signed out, the hint stands in for it (issue 1227).
        self.store.sign_out()
        self.ach.account_changed()
        dialog = GameDetailsDialog(self.win, self.sfc)
        self.assertIsNone(dialog.achievements_group)
        self.assertIsInstance(dialog.achievements_setup, AchievementsSetupHint)

    def test_the_section_is_compact(self):
        badge = Path(self.tmp) / "b.png"
        from gi.repository import GdkPixbuf

        pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 4, 4)
        pixbuf.fill(0x336699FF)
        pixbuf.savev(str(badge), "png", [], [])
        with mock.patch.object(module, "fetch_badge", return_value=badge):
            dialog = GameDetailsDialog(self.win, self.sfc)
            self.pump()
        group = dialog.achievements_group
        self.assertIsInstance(group, AchievementsSection)
        # The progress, one row of badges, then "See All" (issue 1040), in
        # one box, in that order, a group's gap apart (issue 1072).
        self.assertEqual(group._rows, [group.content])
        parts = []
        child = group.content.get_first_child()
        while child is not None:
            parts.append(child)
            child = child.get_next_sibling()
        self.assertEqual(parts[:2], [group.progress, group.strip])
        self.assertIs(parts[2].get_first_child(), group.see_all_row)
        self.assertTrue(parts[2].has_css_class("boxed-list"))
        self.assertEqual(group.content.get_spacing(), section_module.SECTION_SPACING)
        self.assertAlmostEqual(group.bar.get_fraction(), 2 / 3)
        self.assertEqual(group.summary_label.get_label(), self.said(
            "achievements.details.summary", unlocked=2, total=3, earned=15, points=40))
        self.assertEqual(group.strip.badges, group.badges)
        self.assertEqual(group.see_all_row.get_title(), self.said("achievements.details.see_all", total=3))
        # The latest unlock first, the locked one last, dimmed.
        self.assertEqual(
            [holder.get_tooltip_text() for holder in group.badges],
            [
                self.said("achievements.details.badge_unlocked", title="Second", date="2026-11-29"),
                self.said("achievements.details.badge_unlocked", title="First", date="2026-11-28"),
                self.said("achievements.details.badge_locked", title="Third"),
            ],
        )
        self.assertTrue(group.badges[2].has_css_class("achievement-badge-locked"))
        self.assertFalse(group.badges[0].has_css_class("achievement-badge-locked"))
        self.assertIsInstance(group.badges[0].get_first_child(), Gtk.Image)
        from gi.repository import Gdk
        self.assertIsInstance(group.badges[0].get_first_child().get_paintable(), Gdk.Texture)
        self.assertFalse(group._on_badge(99, badge))
        # A badge for an older drawing is dropped.
        first = group.badges[1].get_first_child()
        self.assertFalse(group._on_badge(1, badge, drawing=group._drawing - 1))
        self.assertIs(group.badges[1].get_first_child(), first)

    def test_the_badge_row_shows_as_many_as_fit_its_width(self):
        # Issue 1072: whole badges, edge to edge, following the width.
        many = dict(DETAIL, total=14, achievements=[
            dict(DETAIL["achievements"][2], id=n, title=f"A{n}") for n in range(14)
        ])
        self.client.detail = many
        with mock.patch.object(module, "fetch_badge", return_value=None):
            section = AchievementsSection(self.win, self.sfc)
            self.pump()
        self.assertEqual(len(section.badges), section_module.MAX_BADGES)
        self.assertEqual(section.see_all_row.get_title(), self.said("achievements.details.see_all", total=14))
        strip = section.strip
        size = section_module.BADGE_SIZE
        self.assertEqual(strip.measure(Gtk.Orientation.HORIZONTAL, -1)[:2], (size, size))
        self.assertEqual(strip.measure(Gtk.Orientation.VERTICAL, -1)[:2], (size, size))
        # The details' widest (524 px inside the clamp): all ten.
        strip.allocate(524, size, -1, None)
        self.assertEqual(len(strip.shown()), 10)
        last = strip.shown()[-1]
        ok, bounds = last.compute_bounds(strip)
        self.assertTrue(ok)
        self.assertEqual(bounds.get_x() + bounds.get_width(), 524)
        # Narrower: fewer, still flush with the right edge.
        strip.allocate(300, size, -1, None)
        self.assertEqual(len(strip.shown()), 6)
        ok, bounds = strip.shown()[-1].compute_bounds(strip)
        self.assertEqual(bounds.get_x() + bounds.get_width(), 300)
        self.assertFalse(section.badges[6].get_child_visible())
        # A redraw (a refresh) moves the progress into the new box.
        first = section.content
        section.show(many)
        self.assertIsNot(section.content, first)
        self.assertIs(section.progress.get_parent(), section.content)

    def test_an_empty_strip_takes_no_room(self):
        strip = section_module.BadgeStrip()
        self.assertEqual(strip.measure(Gtk.Orientation.HORIZONTAL, -1)[:2], (0, 0))
        strip.run_dispose()

    def test_the_strip_lets_go_of_its_badges_when_disposed(self):
        strip = section_module.BadgeStrip()
        badge = Gtk.Box()
        strip.append(badge)
        self.assertIs(badge.get_parent(), strip)
        strip.run_dispose()
        self.assertIsNone(badge.get_parent())
        self.assertEqual(strip.badges, [])

    def _badge_file(self, size=64):
        """A plain square PNG the size of a RetroAchievements badge."""
        from gi.repository import GdkPixbuf

        badge = Path(self.tmp) / f"badge-{size}.png"
        pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, size, size)
        pixbuf.fill(0x336699FF)
        pixbuf.savev(str(badge), "png", [], [])
        return badge

    def test_see_all_pushes_the_whole_list(self):
        badge = self._badge_file()
        with mock.patch.object(module, "fetch_badge", return_value=badge):
            dialog = GameDetailsDialog(self.win, self.sfc)
            self.pump()
            dialog.achievements_group.see_all_row.emit("activated")
            self.pump()
        page = dialog.navigation.get_visible_page()
        self.assertIsInstance(page, section_module.AchievementsListPage)
        self.assertIs(page, dialog.achievements_group.list_page)
        self.assertEqual(page.group.get_description(), self.said(
            "achievements.details.summary", unlocked=2, total=3, earned=15, points=40))
        # The bar (above the group, issue 1381), then one row per
        # achievement: the newest unlock first, then the locked ones (issue 1380).
        self.assertAlmostEqual(page.bar.get_fraction(), 2 / 3)
        self.assertEqual(len(page._rows), 3)
        self.assertEqual([row.get_title() for row in page._rows], ["Second", "First", "Third"])
        self.assertTrue(page._rows[2].has_css_class("achievement-locked"))
        self.assertFalse(page._rows[1].has_css_class("achievement-locked"))
        self.assertIsInstance(page.badges[0].get_first_child(), Gtk.Image)
        # Back to the details.
        dialog.navigation.pop()
        self.pump()
        self.assertEqual(dialog.navigation.get_visible_page().get_tag(), "details")

    def test_the_list_page_puts_the_bar_above_the_rows(self):
        # Issue 1381: inside the group the bar sat under the last row, since
        # the group puts anything that is not a row after its list.
        with mock.patch.object(module, "fetch_badge", return_value=None):
            section = AchievementsSection(self.win, self.sfc)
            self.pump()
            page = section.open_list()
        self.assertTrue(page.bar.get_visible())
        self.assertFalse(page.bar.is_ancestor(page.group))
        self.assertIs(page.bar.get_next_sibling(), page.group)

    def test_list_badges_keep_their_size_in_every_row(self):
        # Issue 1379: a 64 px badge stays 44 px, clipped to its rounded
        # corners, whether the row's description is short or wraps.
        long_text = "Clear every stage of the second world without losing a life " * 4
        self.client.detail = dict(DETAIL, achievements=[
            dict(DETAIL["achievements"][0], description="Start"),
            dict(DETAIL["achievements"][1], description=long_text),
            DETAIL["achievements"][2],
        ])
        badge = self._badge_file()
        with mock.patch.object(module, "fetch_badge", return_value=badge):
            section = AchievementsSection(self.win, self.sfc)
            self.pump()
            page = section.open_list()
            self.pump()
        size = section_module.BADGE_SIZE
        self.assertEqual(len(page.badges), 3)
        for holder in page.badges + section.badges:
            child = holder.get_first_child()
            self.assertIsInstance(child, Gtk.Image)
            self.assertEqual(child.get_pixel_size(), size)
            self.assertEqual(holder.get_overflow(), Gtk.Overflow.HIDDEN)
            self.assertEqual(holder.measure(Gtk.Orientation.HORIZONTAL, -1)[:2], (size, size))
            self.assertEqual(holder.measure(Gtk.Orientation.VERTICAL, -1)[:2], (size, size))
            # A wide row asks no more of it.
            self.assertEqual(holder.measure(Gtk.Orientation.VERTICAL, 400)[:2], (size, size))

    def test_an_unreadable_badge_keeps_the_trophy(self):
        broken = Path(self.tmp) / "broken.png"
        broken.write_bytes(b"not an image")
        with mock.patch.object(module, "fetch_badge", return_value=broken):
            section = AchievementsSection(self.win, self.sfc)
            self.pump()
        trophy = section.badges[0].get_first_child()
        self.assertIsInstance(trophy, Gtk.Image)
        self.assertEqual(trophy.get_icon_name(), section_module.TROPHY_ICON)
        self.assertFalse(section._on_badge(0, Path(self.tmp) / "missing.png"))
        self.assertIs(section.badges[0].get_first_child(), trophy)

    def _list_page(self, detail):
        self.client.detail = detail
        with mock.patch.object(module, "fetch_badge", return_value=None):
            section = AchievementsSection(self.win, self.sfc)
            self.pump()
            return section.open_list()

    @staticmethod
    def _facts(row):
        """The labels under a row's points: date or "Locked", then the rate."""
        labels = []
        stack = [row]
        while stack:
            child = stack.pop()
            if isinstance(child, Gtk.Label) and child.has_css_class("caption"):
                labels.append(child.get_label())
            item = child.get_last_child()
            while item is not None:
                stack.append(item)
                item = item.get_prev_sibling()
        return labels

    def test_the_sort_menu_reorders_and_is_remembered(self):
        """Recently Unlocked, Set Order and Rarest First (issue 1380)."""
        page = self._list_page(RATED)
        self.assertEqual(page.order_button.get_tooltip_text(), self.said("achievements.details.order"))
        menu = page.order_button.get_menu_model()
        self.assertEqual(
            [menu.get_item_attribute_value(i, "label").get_string() for i in range(menu.get_n_items())],
            [self.said(key) for _order, key in section_module.ORDER_KEYS],
        )
        titles = lambda: [row.get_title() for row in page._rows]  # noqa: E731
        self.assertEqual(titles(), ["Second", "First", "Third"])
        page.activate_action("achievements.order", GLib.Variant.new_string("set"))
        self.assertEqual(titles(), ["First", "Second", "Third"])
        self.assertEqual(self.config.get_achievements_order(), "set")
        page.activate_action("achievements.order", GLib.Variant.new_string("rarest"))
        self.assertEqual(titles(), ["Third", "Second", "First"])
        # The next list opens in the order last picked.
        again = self._list_page(RATED)
        self.assertEqual(again.order, "rarest")
        self.assertEqual(again.order_action.get_state().get_string(), "rarest")
        self.assertEqual([row.get_title() for row in again._rows], ["Third", "Second", "First"])

    def test_a_pick_before_the_list_arrived_only_remembers(self):
        page = section_module.AchievementsListPage(AchievementsSection(self.win, self.sfc))
        page.activate_action("achievements.order", GLib.Variant.new_string("set"))
        self.assertEqual(page._rows, [])
        self.assertEqual(self.config.get_achievements_order(), "set")

    def test_each_row_says_how_many_players_have_it(self):
        page = self._list_page(RATED)
        rows = {row.get_title(): row for row in page._rows}
        self.assertIn(self.said("achievements.details.rate", percent="80"), self._facts(rows["First"]))
        self.assertIn(self.said("achievements.details.rate_rare", percent="0.5"), self._facts(rows["Third"]))

    def test_a_rare_unlock_has_the_word_and_the_ring(self):
        """Under 10% (issue 1480): "Rare" always, the ring only once earned."""
        page = self._list_page(RARE)
        rows = {row.get_title(): row for row in page._rows}
        holders = {row.get_title(): holder for row, holder in zip(page._rows, page.badges)}
        self.assertIn(self.said("achievements.details.rate_rare", percent="4"), self._facts(rows["First"]))
        self.assertTrue(holders["First"].has_css_class("achievement-badge-rare"))
        # Locked: the word, no ring.
        self.assertIn(self.said("achievements.details.rate_rare", percent="0.5"), self._facts(rows["Third"]))
        self.assertFalse(holders["Third"].has_css_class("achievement-badge-rare"))
        # A row that shows 10% is not rare.
        self.assertIn(self.said("achievements.details.rate", percent="10"), self._facts(rows["Second"]))
        self.assertFalse(holders["Second"].has_css_class("achievement-badge-rare"))

    def test_in_hardcore_rare_counts_hardcore_players(self):
        self.store.set_enabled(True)
        self.store.set_hardcore(True)
        page = self._list_page(RARE)
        rows = {row.get_title(): row for row in page._rows}
        holders = {row.get_title(): holder for row, holder in zip(page._rows, page.badges)}
        self.assertIn(self.said("achievements.details.rate_rare_hardcore", percent="5"), self._facts(rows["Second"]))
        self.assertTrue(holders["Second"].has_css_class("achievement-badge-rare"))

    def test_the_strip_marks_rare_badges(self):
        """The badge strip in Game details: the same ring and word (issue 1480)."""
        self.client.detail = RARE
        with mock.patch.object(module, "fetch_badge", return_value=None):
            section = AchievementsSection(self.win, self.sfc)
            self.pump()
        self.assertEqual(
            [holder.get_tooltip_text() for holder in section.badges],
            [
                self.said("achievements.details.badge_unlocked", title="Second", date="2026-11-29"),
                self.said("achievements.details.badge_unlocked_rare", title="First", date="2026-11-28"),
                self.said("achievements.details.badge_locked_rare", title="Third"),
            ],
        )
        self.assertEqual(
            [holder.has_css_class("achievement-badge-rare") for holder in section.badges],
            [False, True, False],
        )

    def test_in_hardcore_the_strip_counts_hardcore_players(self):
        self.store.set_enabled(True)
        self.store.set_hardcore(True)
        self.client.detail = RARE
        with mock.patch.object(module, "fetch_badge", return_value=None):
            section = AchievementsSection(self.win, self.sfc)
            self.pump()
        self.assertEqual(section.badges[0].get_tooltip_text(), self.said(
            "achievements.details.badge_unlocked_rare", title="Second", date="2026-11-29"))
        self.assertTrue(section.badges[0].has_css_class("achievement-badge-rare"))

    def test_in_hardcore_the_rate_counts_hardcore_players(self):
        self.store.set_enabled(True)
        self.store.set_hardcore(True)
        page = self._list_page(RATED)
        rows = {row.get_title(): row for row in page._rows}
        self.assertIn(self.said("achievements.details.rate_hardcore", percent="50"), self._facts(rows["First"]))

    def test_an_older_list_has_no_rate(self):
        page = self._list_page(DETAIL)
        for row in page._rows:
            self.assertEqual(len(self._facts(row)), 1)
        # ...and nothing is marked rare (issue 1480).
        self.assertFalse(any(holder.has_css_class("achievement-badge-rare") for holder in page.badges))

    def test_see_all_before_anything_arrived_opens_nothing(self):
        with mock.patch.object(self.ach, "refresh_game", return_value=True):
            section = AchievementsSection(self.win, self.sfc)
        self.assertIsNone(section.open_list())

    def test_the_list_page_refreshes_and_redraws(self):
        with mock.patch.object(module, "fetch_badge", return_value=None):
            section = AchievementsSection(self.win, self.sfc)
            self.pump()
            pushed = []
            section.on_see_all = pushed.append
            page = section.open_list()
            self.assertEqual(pushed, [page])
            self.assertTrue(page.refresh_button.get_sensitive())
            self.client.calls.clear()
            self.client.detail = dict(DETAIL, awarded=3)
            with mock.patch.object(self.ach, "refresh_game", return_value=True) as refresh:
                page.refresh_button.emit("clicked")
            refresh.assert_called_once()
            self.assertFalse(page.refresh_button.get_sensitive())
            self.assertTrue(page.spinner.get_spinning())
            self.ach.cache.set_details(100, dict(DETAIL, awarded=3), now=1)
            section._on_refreshed(True)
        self.assertTrue(page.refresh_button.get_sensitive())
        self.assertFalse(page.spinner.get_spinning())
        self.assertAlmostEqual(page.bar.get_fraction(), 1.0)
        self.assertAlmostEqual(section.bar.get_fraction(), 1.0)

    def test_see_all_counts_the_sets_total(self):
        self.client.detail = dict(DETAIL, total=12)
        with mock.patch.object(module, "fetch_badge", return_value=None):
            section = AchievementsSection(self.win, self.sfc)
            self.pump()
        self.assertEqual(section.see_all_row.get_title(), self.said("achievements.details.see_all", total=12))

    def test_a_refresh_that_empties_the_set_says_so_on_the_page(self):
        with mock.patch.object(module, "fetch_badge", return_value=None):
            section = AchievementsSection(self.win, self.sfc)
            self.pump()
            page = section.open_list()
        page.show({"total": 0, "awarded": 0, "achievements": []})
        self.assertEqual(len(page._rows), 1)
        self.assertEqual(page._rows[0].get_title(), self.said("achievements.details.none"))
        # No bar over a set with nothing in it (issue 1381).
        self.assertFalse(page.bar.get_visible())

    def test_a_page_opened_mid_refresh_shows_it_busy(self):
        self.ach.cache.set_details(100, DETAIL, now=1)
        with mock.patch.object(self.ach, "refresh_game", return_value=True), \
                mock.patch.object(module, "fetch_badge", return_value=None):
            section = AchievementsSection(self.win, self.sfc)
            page = section.open_list()
        self.assertFalse(page.refresh_button.get_sensitive())
        self.assertTrue(page.spinner.get_spinning())

    def test_a_fresh_copy_is_not_asked_for_again(self):
        self.ach.cache.set_details(100, DETAIL, now=section_module.time.time())
        self.ach.cache.set_times(100, {}, now=section_module.time.time())
        self.client.calls.clear()
        with mock.patch.object(module, "fetch_badge", return_value=None):
            AchievementsSection(self.win, self.sfc)
        self.assertEqual(self.client.calls, [])

    def test_a_console_retroachievements_does_not_support(self):
        # Issue 1172: said as such, not "no achievements for this game".
        section = AchievementsSection(self.win, {"path": "/none.sfc"})
        self.assertFalse(section.refresh_button.get_visible())
        self.assertFalse(section.refresh())
        self.assertEqual(section._rows[0].get_title(), self.said("achievements.details.unsupported"))

    def test_an_empty_set(self):
        self.client.detail = {"total": 0, "awarded": 0, "achievements": []}
        section = AchievementsSection(self.win, self.sfc)
        self.pump()
        self.assertEqual(section._rows[0].get_title(), self.said("achievements.details.none"))

    def test_loading_then_failing_with_nothing_cached(self):
        self.client.error = WebApiError("down")
        with mock.patch.object(self.ach, "refresh_game", return_value=True) as refresh:
            section = AchievementsSection(self.win, self.sfc)
        self.assertEqual(section._rows[0].get_title(), self.said("achievements.details.loading"))
        self.assertTrue(section.spinner.get_spinning())
        refresh.assert_called_once()
        section._on_refreshed(False)
        self.assertEqual(section._rows[0].get_title(), self.said("achievements.details.failed"))
        self.assertTrue(section.refresh_button.get_sensitive())

    def test_failing_with_a_cached_copy_keeps_it_and_says_so(self):
        self.ach.cache.set_details(100, DETAIL, now=1)
        with mock.patch.object(self.ach, "refresh_game", return_value=False), \
                mock.patch.object(module, "fetch_badge", return_value=None):
            section = AchievementsSection(self.win, self.sfc)
            self.pump()
            section._on_refreshed(False)
        self.assertEqual(section._rows, [section.content])
        self.assertIs(section.progress.get_parent(), section.content)
        self.assertIn(self.said("achievements.toast.failed"), self.toasts)

    def test_the_refresh_button(self):
        with mock.patch.object(module, "fetch_badge", return_value=None):
            section = AchievementsSection(self.win, self.sfc)
            self.pump()
            self.client.calls.clear()
            section.refresh_button.emit("clicked")
            self.pump()
        # The times come with the list (issue 1172).
        self.assertEqual(self.client.calls, [("game", 100), ("times", 100)])


VERSIONS = [
    {"md5": "aa11", "name": "Chrono (Japan).sfc", "labels": ["nointro"], "patch_url": ""},
    {"md5": "bb22", "name": "Chrono (Europe) (Rev 1).sfc", "labels": ["nointro", "rapatches"],
     "patch_url": "https://example.org/patch.zip"},
]


@needs_display
class DumpCheckTests(_Case):
    """Issue 1172: why a game has no achievements, and its time to beat."""

    def setUp(self):
        super().setUp()
        self.sign_in()
        self.client.detail = DETAIL
        self.client.calls.clear()

    def unknown_rom(self, name, md5="ffff", console=3):
        path = Path(self.tmp) / f"{name}.sfc"
        path.write_bytes(name.encode("utf-8"))
        self.ach.cache.remember_hash(str(path), console, (1, 2), md5)
        return {"path": str(path), "console": "SFC", "name": name}

    def test_status_follows_the_cases(self):
        rom = self.unknown_rom("Chrono (Europe) (Rev 1)")
        status = self.ach.status(rom)
        self.assertEqual((status.kind, status.game_id, status.games, status.md5, status.picked),
                         (module.MISMATCH, 100, [(100, "Chrono")], "ffff", False))
        self.assertEqual(self.ach.status(self.sfc).kind, module.RECOGNIZED)
        self.assertEqual(self.ach.status({"path": "/x.bin", "console": "XYZ"}).kind, module.UNSUPPORTED)
        self.assertEqual(self.ach.status({"path": "/new.sfc", "console": "SFC"}).kind, module.CHECKING)
        self.assertEqual(self.ach.status(self.unknown_rom("Zelda")).kind, module.UNRECOGNIZED)
        # A pick wins; a pick of a game no longer listed gives way to the title.
        self.ach.link_game(rom["path"], 101)
        self.assertEqual(self.ach.status(rom).games, [(101, "Metroid")])
        self.assertTrue(self.ach.status(rom).picked)
        self.ach.link_game(rom["path"], 999)
        self.assertEqual(self.ach.status(rom)[:3], (module.MISMATCH, 100, [(100, "Chrono")]))
        self.assertFalse(self.ach.status(rom).picked)
        self.ach.link_game(rom["path"], 0)
        self.assertTrue(self.ach.status(rom).picked)
        self.store.sign_out()
        self.ach.account_changed()
        self.assertIsNone(self.ach.status(rom))
        self.assertEqual(self.ach.search_games(None, "x"), [])

    def test_search_games(self):
        status = self.ach.status(self.unknown_rom("Zelda"))
        self.assertEqual(self.ach.search_games(status, "metr"), [(101, "Metroid")])
        self.assertEqual(self.ach.search_games(module.Status("x", None, [], "", None, False), "a"), [])

    def test_a_version_retroachievements_does_not_support(self):
        self.client.versions = VERSIONS
        rom = self.unknown_rom("Chrono (Europe) (Rev 1)")
        section = AchievementsSection(self.win, rom)
        self.assertIn(self.said("achievements.details.versions_loading"), section.mismatch_label.get_label())
        self.assertTrue(section.spinner.get_spinning())
        self.pump()
        self.assertFalse(section.spinner.get_spinning())
        self.assertEqual(section.mismatch_label.get_label(),
                         self.said("achievements.details.mismatch", title="Chrono"))
        # The closest version first, with its patch.
        self.assertEqual([row.get_title() for row in section.version_rows],
                         ["Chrono (Europe) (Rev 1).sfc", "Chrono (Japan).sfc"])
        first = section.version_rows[0]
        self.assertEqual(first.get_subtitle(), self.said("achievements.details.version_patch"))
        with mock.patch.object(self.win, "_open_uri") as open_uri:
            first.patch_button.emit("clicked")
        open_uri.assert_called_once_with("https://example.org/patch.zip")
        self.assertFalse(hasattr(section.version_rows[1], "patch_button"))
        self.assertEqual(section.hash_label.get_label(), self.said("achievements.details.your_file", hash="ffff"))
        self.assertTrue(section.hash_label.get_selectable())
        self.assertTrue(section.refresh_button.get_visible())
        self.assertIsNotNone(section.not_this_button)
        self.assertEqual(self.client.calls, [("versions", 100)])
        # Fresh: a second opening asks nothing; the refresh button asks again.
        AchievementsSection(self.win, rom)
        self.assertEqual(self.client.calls, [("versions", 100)])
        section.refresh_button.emit("clicked")
        self.pump()
        self.assertEqual(self.client.calls, [("versions", 100), ("versions", 100)])
        self.assertEqual(len(section.version_rows), 2)

    def test_versions_that_cannot_be_loaded(self):
        self.client.error = WebApiError("down")
        rom = self.unknown_rom("Chrono")
        with self.assertLogs("openemux.core.achievements_sync", "INFO"):
            section = AchievementsSection(self.win, rom)
            self.pump()
        self.assertIn(self.said("achievements.details.versions_failed"), section.mismatch_label.get_label())
        self.assertTrue(section.refresh_button.get_sensitive())
        self.assertEqual(section.version_rows, [])
        # An answer for a view that moved on is dropped.
        section.pick(0)
        section._on_versions(False, 100)
        self.assertEqual(section._rows[0].get_title(), self.said("achievements.details.unrecognized"))

    def test_an_answer_for_another_game_is_dropped(self):
        self.client.versions = VERSIONS
        held = []
        self.ach._start_thread = held.append
        section = AchievementsSection(self.win, self.unknown_rom("Chrono"))
        self.assertTrue(section.spinner.get_spinning())
        # An answer for game 101 says nothing of game 100's view.
        section._on_versions(False, 101)
        self.assertTrue(section.spinner.get_spinning())
        self.assertIn(self.said("achievements.details.versions_loading"), section.mismatch_label.get_label())
        # Picking another game leaves no spinner behind.
        section.pick(0)
        self.assertFalse(section.spinner.get_spinning())

    def test_one_fetch_at_a_time_per_game(self):
        held, heard = [], []
        self.ach._start_thread = held.append
        self.assertTrue(self.ach.refresh_public("times", 100, lambda ok: heard.append(("a", ok))))
        self.assertTrue(self.ach.refresh_public("times", 100, lambda ok: heard.append(("b", ok)), force=True))
        self.assertEqual(len(held), 1)
        held[0]()
        self.pump()
        self.assertEqual(heard, [("a", True), ("b", True)])
        self.assertEqual(self.ach._public, {})
        # A late answer for callers no longer registered leaves the new ones alone.
        self.ach._public[("times", 100)] = keep = [print]
        self.ach._public_done(("times", 100), [], True)
        self.assertIs(self.ach._public[("times", 100)], keep)

    def test_a_game_that_could_not_be_checked(self):
        rom = {"path": str(Path(self.tmp) / "gone.sfc"), "console": "SFC", "name": "Chrono"}
        with mock.patch.object(self.win, "_library_roms", return_value=[rom]):
            section = AchievementsSection(self.win, rom)
            self.pump()
        self.assertEqual(section.status.kind, module.CHECK_FAILED)
        self.assertEqual(section._rows[0].get_title(), self.said("achievements.details.check_failed"))
        self.assertTrue(section.refresh_button.get_visible())
        # Opened again, it does not start the library refresh again.
        with mock.patch.object(self.ach, "start_refresh") as start:
            AchievementsSection(self.win, rom)
        start.assert_not_called()
        # The refresh button tries again, and "Checking..." follows.
        with mock.patch.object(self.ach, "start_refresh", return_value=True) as start, \
                mock.patch.object(type(self.ach), "running", new_callable=mock.PropertyMock, return_value=True):
            self.assertTrue(section.refresh())
            self.assertEqual(section.status.kind, module.CHECKING)
        start.assert_called_once_with(force=True)
        # A sign-out forgets what was tried.
        self.store.sign_out()
        self.ach.account_changed()
        self.assertEqual(self.ach._covered, set())

    def test_a_cancelled_refresh_covers_nothing(self):
        cancel = object()
        self.ach._refreshing = (cancel, {"/a.sfc"})
        self.ach._on_refresh_done(self.win.tasks.begin(module.TASK_KIND, "x", 1), cancel,
                                  achievements_sync.CANCELLED, None, False)
        self.assertNotIn("/a.sfc", self.ach._covered)
        # Nor does the end of a refresh that was replaced.
        self.ach._refreshing = (object(), {"/b.sfc"})
        self.ach._on_refresh_done(self.win.tasks.begin(module.TASK_KIND, "x", 1), cancel,
                                  achievements_sync.DONE, None, False)
        self.assertNotIn("/b.sfc", self.ach._covered)

    def test_a_set_with_no_versions_listed(self):
        self.ach.cache.set_versions(100, [], now=section_module.time.time())
        section = AchievementsSection(self.win, self.unknown_rom("Chrono"))
        self.assertEqual(section.version_rows, [])
        self.assertEqual(section.mismatch_label.get_label(),
                         self.said("achievements.details.mismatch_no_versions", title="Chrono"))
        self.assertEqual(self.client.calls, [])

    def test_a_crash_while_fetching_still_answers(self):
        done = []
        with mock.patch.object(achievements_sync, "refresh_times", side_effect=RuntimeError("boom")), \
                self.assertLogs("openemux.ui.library_achievements", "ERROR"):
            self.assertTrue(self.ach.refresh_public("times", 100, done.append))
            self.pump()
        self.assertEqual(done, [False])

    def test_refresh_public_asks_only_when_needed(self):
        self.assertFalse(self.ach.refresh_public("times", None, print))
        self.ach.cache.set_times(100, {}, now=section_module.time.time())
        self.assertFalse(self.ach.refresh_public("times", 100, print))
        self.store.sign_out()
        self.ach.account_changed()
        self.assertFalse(self.ach.refresh_public("times", 100, print, force=True))

    def test_several_games_by_one_name(self):
        self.titles[3] = {100: "Tetris", 101: "Tetris"}
        self.ach.cache.set_index(3, *self.index[3], now=section_module.time.time(), titles=self.titles[3])
        self.client.versions = VERSIONS
        rom = self.unknown_rom("Tetris (World)")
        section = AchievementsSection(self.win, rom)
        self.assertEqual(section.mismatch_label.get_label(), self.said("achievements.details.mismatch_pick"))
        self.assertEqual([row.get_title() for row in section.pick_rows], ["Tetris", "Tetris"])
        self.assertFalse(section.refresh_button.get_visible())
        self.assertFalse(section.refresh())
        section.pick_rows[1].emit("activated")
        self.pump()
        self.assertEqual(self.ach.cache.link_for(rom["path"]), 101)
        self.assertEqual(section.status.game_id, 101)
        self.assertEqual(len(section.version_rows), 2)

    def test_not_this_game_then_find_it(self):
        self.client.versions = VERSIONS
        rom = self.unknown_rom("Chrono")
        section = AchievementsSection(self.win, rom)
        self.pump()
        section.not_this_button.emit("clicked")
        self.assertEqual(self.ach.cache.link_for(rom["path"]), 0)
        self.assertEqual(section._rows[0].get_title(), self.said("achievements.details.unrecognized"))
        self.assertIsNone(section.not_this_button)
        self.assertFalse(section.refresh_button.get_visible())
        with mock.patch.object(section_module.FindGameDialog, "present") as present:
            section.find_button.emit("clicked")
        present.assert_called_once()

    def test_the_find_dialog(self):
        rom = self.unknown_rom("Zzz_Top (USA)")
        section = AchievementsSection(self.win, rom)
        self.assertEqual(section._rows[0].get_title(), self.said("achievements.details.unrecognized"))
        with mock.patch.object(section_module.FindGameDialog, "present"):
            dialog = section.open_find()
        self.assertEqual(dialog.entry.get_text(), "Zzz Top")
        self.assertEqual([row.get_title() for row in dialog.rows], [self.said("achievements.find.none")])
        dialog.entry.set_text("metroid")
        self.assertEqual(dialog.search(), [(101, "Metroid")])
        with mock.patch.object(dialog, "close") as close:
            dialog.rows[0].emit("activated")
        close.assert_called_once()
        self.assertEqual(self.ach.cache.link_for(rom["path"]), 101)
        self.assertEqual(section.status.kind, module.MISMATCH)
        self.assertTrue(section.status.picked)

    def test_the_hash_line_can_be_left_out(self):
        with mock.patch.object(section_module, "SHOW_FILE_HASH", False):
            section = AchievementsSection(self.win, self.unknown_rom("Zelda"))
        self.assertIsNone(section.hash_label)
        section = AchievementsSection(self.win, self.unknown_rom("Zelda2", md5=""))
        self.assertIsNone(section.hash_label)

    def test_checking_asks_the_library_once_and_redraws(self):
        rom = {"path": str(Path(self.tmp) / "new.sfc"), "console": "SFC", "name": "Chrono"}
        with mock.patch.object(self.ach, "start_refresh") as start:
            section = AchievementsSection(self.win, rom)
            self.assertEqual(section._rows[0].get_title(), self.said("achievements.details.checking"))
            section._on_library_refreshed()
        start.assert_called_once()
        self.ach.cache.remember_hash(rom["path"], 3, (1, 2), "ffff")
        self.ach._tell_listeners()
        self.assertEqual(section.status.kind, module.MISMATCH)
        # Once past "Checking...", a library refresh changes nothing here.
        drawn = section.content
        section._on_library_refreshed()
        self.assertIs(section.content, drawn)

    def test_a_closed_section_stops_listening(self):
        class Owner:
            def __init__(self):
                self.heard = 0

            def heard_it(self):
                self.heard += 1

        self.ach._listeners = []
        kept, gone = Owner(), Owner()
        self.ach.add_listener(kept.heard_it)
        self.ach.add_listener(gone.heard_it)
        del gone
        self.ach._tell_listeners()
        self.assertEqual(kept.heard, 1)
        self.assertEqual(len(self.ach._listeners), 1)

    def test_signed_out_while_open(self):
        section = AchievementsSection(self.win, self.sfc)
        self.store.sign_out()
        self.ach.account_changed()
        section.draw_status()
        self.assertEqual(section._rows[0].get_title(), self.said("achievements.details.none"))
        self.assertFalse(section.refresh_button.get_visible())

    def test_time_to_beat(self):
        self.client.detail = DETAIL
        self.client.times = {"beat": 17878, "beat_hardcore": 19224, "complete": None, "master": 2700}
        with mock.patch.object(module, "fetch_badge", return_value=None):
            section = AchievementsSection(self.win, self.sfc)
            self.pump()
        hours = self.said("achievements.time.hours", hours=5)
        text = " · ".join([
            self.said("achievements.time.beat", time=hours),
            self.said("achievements.time.master", time=self.said("achievements.time.minutes", minutes=45)),
        ])
        self.assertTrue(section.times_label.get_visible())
        self.assertEqual(section.times_label.get_label(), text)
        self.assertIn(self.said("achievements.time.tooltip_hardcore", time=hours),
                      section.times_label.get_tooltip_text())
        self.assertIs(section.times_label.get_parent(), section.progress)
        page = section.open_list()
        self.assertIn(text, page.group.get_description())
        self.assertEqual(self.ach.time_to_beat(self.sfc["path"]), 17878)
        # The page follows a later answer too.
        self.ach.cache.set_times(100, {"beat": 3600}, now=1)
        section._sync_times()
        self.assertIn(self.said("achievements.time.beat", time=self.said("achievements.time.hours", hours=1)),
                      page.group.get_description())

    def test_hardcore_time_to_beat(self):
        times = {"beat": 17878, "beat_hardcore": 36000}
        with mock.patch.object(module, "HARDCORE_TIME_TO_BEAT", True):
            text, tooltip = section_module.times_text(self.win.t, times)
        self.assertIn(self.said("achievements.time.hours", hours=10), text)
        self.assertEqual(tooltip, self.said("achievements.time.tooltip"))
        self.assertEqual(section_module.times_text(self.win.t, None), ("", ""))
        self.assertEqual(module.duration_text(self.win.t, 0), "")

    def test_no_times_no_row(self):
        self.client.detail = DETAIL
        self.client.times = {"beat": None}
        with mock.patch.object(module, "fetch_badge", return_value=None):
            section = AchievementsSection(self.win, self.sfc)
            self.pump()
        self.assertFalse(section.times_label.get_visible())
        self.assertIsNone(section.times_label.get_tooltip_text())

    def test_time_to_beat_off_or_unknown(self):
        self.assertIsNone(self.ach.time_to_beat(self.sfc["path"]))
        self.assertIsNone(self.ach.time_to_beat("/none.sfc"))
        self.ach.cache.set_times(100, {"beat": 60}, now=1)
        self.store.sign_out()
        self.ach.account_changed()
        self.assertIsNone(self.ach.time_to_beat(self.sfc["path"]))


if __name__ == "__main__":
    unittest.main()
