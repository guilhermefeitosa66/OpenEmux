"""RetroAchievements in the library window (issue 1026). No network: the
client is faked and the worker threads run inline."""

import threading
import unittest
from pathlib import Path
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.window_harness import WindowCase

if HAVE_DISPLAY:
    from gi.repository import Gtk

    from openemux.core import achievements_sync, cheevos_hash
    from openemux.core.achievements_cache import Progress
    from openemux.core.library_view import SORT_ACHIEVEMENTS, VIEW_MODE_LIST
    from openemux.core.retroachievements_web import WebApiError
    from openemux.ui import achievements_section as section_module
    from openemux.ui import library_achievements as module
    from openemux.ui.achievements_section import AchievementsSection
    from openemux.ui.game_details import GameDetailsDialog
    from openemux.ui.grid import _cell_value


class FakeClient:
    def __init__(self, case):
        self.case = case
        self.error = None
        self.detail = None
        self.calls = []

    def game_list(self, console_id):
        self.calls.append(("list", console_id))
        if self.error:
            raise self.error
        return self.case.index.get(console_id, ({}, {}))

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


@needs_display
class DetailsTests(_Case):
    def setUp(self):
        super().setUp()
        self.sign_in()
        self.client.detail = DETAIL

    def test_no_section_while_off(self):
        self.store.sign_out()
        self.ach.account_changed()
        dialog = GameDetailsDialog(self.win, self.sfc)
        self.assertIsNone(dialog.achievements_group)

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
        self.assertIsInstance(group.badges[0].get_first_child(), Gtk.Picture)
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

    def test_see_all_pushes_the_whole_list(self):
        badge = Path(self.tmp) / "b.png"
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
        # The bar, then one row per achievement, in the set's order.
        self.assertEqual(len(page._rows), 4)
        self.assertAlmostEqual(page.bar.get_fraction(), 2 / 3)
        self.assertEqual(page._rows[1].get_title(), "First")
        self.assertTrue(page._rows[3].has_css_class("achievement-locked"))
        self.assertFalse(page._rows[2].has_css_class("achievement-locked"))
        self.assertIsInstance(page.badges[0].get_first_child(), Gtk.Picture)
        # Back to the details.
        dialog.navigation.pop()
        self.pump()
        self.assertEqual(dialog.navigation.get_visible_page().get_tag(), "details")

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
        self.client.calls.clear()
        with mock.patch.object(module, "fetch_badge", return_value=None):
            AchievementsSection(self.win, self.sfc)
        self.assertEqual(self.client.calls, [])

    def test_a_game_without_a_set(self):
        section = AchievementsSection(self.win, {"path": "/none.sfc"})
        self.assertFalse(section.refresh_button.get_visible())
        self.assertFalse(section.refresh())
        self.assertEqual(section._rows[0].get_title(), self.said("achievements.details.none"))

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
        self.assertEqual(self.client.calls, [("game", 100)])


if __name__ == "__main__":
    unittest.main()
