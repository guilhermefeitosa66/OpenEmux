"""Hidden games (issue 1459): listed on the Hidden page and nowhere else."""

import os
import unittest
from unittest import mock

from tests.bigpicture_harness import BigPictureCase
from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.platform_marks import pin_not_macos
from tests.window_harness import WindowCase

setUpModule, tearDownModule = pin_not_macos("openemux.ui.window")

if HAVE_DISPLAY:
    from openemux.ui.context_menu import SEPARATOR
    from openemux.ui.hidden_games import _neighbour as neighbour
    from openemux.ui.scopes import (
        ALL_CONSOLES_ID,
        FAVORITES_ID,
        HIDDEN_ID,
        RECENT_ID,
        SAVE_STATES_ID,
        SCREENSHOTS_ID,
        collection_scope,
    )

CHRONO = "Chrono Trigger"
SUPER = "Super Metroid"
METROID = "Metroid"


class _HiddenCase(WindowCase):
    def setUp(self):
        super().setUp()
        self.undo = []
        # The harness records the titles; undo needs the toast itself.
        patcher = mock.patch.object(self.win, "add_toast", self._caught)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _caught(self, toast):
        self.toasts.append(toast.get_title())
        self.undo.append(toast)

    def named(self, name):
        for console in self.library:
            for rom in self.win.playlist_manager.load_playlist(console):
                if rom["name"] == name:
                    return rom
        raise AssertionError(name)

    def hide(self, *names, hidden=True):
        changed = self.win.hidden_games.set_hidden([self.named(name) for name in names], hidden)
        self.pump()
        return changed

    def rows(self):
        rows = []
        while (row := self.win.console_list.get_row_at_index(len(rows))) is not None:
            rows.append(row.id)
        return rows

    def listed(self, scope):
        """The names a page lists, once shown."""
        self.win.sidebar.select(scope)
        self.pump()
        self.win.pages.ensure_loaded(scope)
        grid = self.win.pages.grid_for(scope)
        return sorted(entry.rom["name"] for entry in grid.entries()) if grid else []

    def play(self, *names):
        """Oldest first."""
        for number, name in enumerate(names):
            with mock.patch.object(self.win.play_history, "_clock", return_value=1000 + number):
                self.win.play_history.record_launch(self.named(name)["path"])

    def state(self, console, stem):
        directory = self.config.get_console_states_dir(console)
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{stem}.state1"
        path.write_bytes(b"state")
        return path


@needs_display
class WhatThePagesListTests(_HiddenCase):
    def test_every_page_but_hidden_leaves_it_out(self):
        for name in (CHRONO, METROID):
            self.win.playlist_manager.toggle_favorite(self.named(name))
        slug = self.win.collection_manager.create("Mine")
        self.win.collection_manager.add(slug, [self.named(CHRONO)["path"], self.named(METROID)["path"]])
        self.play(CHRONO, METROID)
        self.hide(CHRONO)
        self.assertEqual(self.listed("SFC"), [SUPER])
        self.assertEqual(self.listed(ALL_CONSOLES_ID), [METROID, SUPER])
        self.assertEqual(self.listed(FAVORITES_ID), [METROID])
        self.assertEqual(self.listed(RECENT_ID), [METROID])
        self.assertEqual(self.listed(collection_scope(slug)), [METROID])
        self.assertEqual(self.listed(HIDDEN_ID), [CHRONO])

    def test_what_the_game_had_is_kept_and_comes_back(self):
        rom = self.named(CHRONO)
        self.win.playlist_manager.toggle_favorite(rom)
        slug = self.win.collection_manager.create("Mine")
        self.win.collection_manager.add(slug, [rom["path"]])
        self.hide(CHRONO)
        self.assertTrue(self.win.playlist_manager.is_favorite(rom["path"]))
        self.assertIn(rom["path"], self.win.collection_manager.paths(slug))
        self.assertTrue(os.path.exists(rom["path"]))
        self.hide(CHRONO, hidden=False)
        self.assertEqual(self.listed(FAVORITES_ID), [CHRONO])
        self.assertEqual(self.listed(collection_scope(slug)), [CHRONO])

    def test_a_search_finds_it_on_the_hidden_page_only(self):
        self.hide(CHRONO)
        self.win.sidebar.select(ALL_CONSOLES_ID)
        self.win.search_entry.set_text("chrono")
        self.win.apply_library_filters()
        self.pump()
        self.assertEqual(self.win.pages.grid_for(ALL_CONSOLES_ID).visible_entries(), [])
        self.win.sidebar.select(HIDDEN_ID)
        self.win.apply_library_filters()
        self.pump()
        self.assertEqual(len(self.win.pages.grid_for(HIDDEN_ID).visible_entries()), 1)

    def test_a_smart_playlist_fills_its_limit_with_listed_games(self):
        self.play(METROID, CHRONO)
        slug = self.win.collection_manager.create_smart("Last", {
            "match": "all",
            "rules": [{"field": "console", "op": "any_of", "value": ["SFC", "FC"]}],
            "limit": {"count": 1, "by": "last_played_desc"},
        })
        self.assertEqual(self.listed(collection_scope(slug)), [CHRONO])
        self.hide(CHRONO)
        self.assertEqual(self.listed(collection_scope(slug)), [METROID])

    def test_recently_played_is_full_without_it(self):
        self.play(CHRONO, METROID, SUPER, CHRONO)
        self.hide(CHRONO)
        with mock.patch("openemux.ui.library_pages.RECENT_LIMIT", 2):
            self.assertEqual(self.listed(RECENT_ID), [METROID, SUPER])

    def test_its_captures_leave_with_it(self):
        self.state("SFC", CHRONO)
        page = self.win.capture_pages[SAVE_STATES_ID]
        self.win.sidebar.sync_capture_rows()
        self.assertIn(SAVE_STATES_ID, self.rows())
        self.hide(CHRONO)
        page.refresh(force=True)
        self.assertEqual(page.count(), 0)
        self.assertNotIn(SAVE_STATES_ID, self.rows())
        self.state("FC", METROID)
        self.win.sidebar.sync_capture_rows()
        self.assertIn(SAVE_STATES_ID, self.rows())
        self.assertFalse(self.win.has_captures(SCREENSHOTS_ID))

    def test_the_page_groups_by_console_a_fully_hidden_one_too(self):
        self.hide(METROID, CHRONO)
        self.assertNotIn("FC", self.rows())
        self.assertEqual(self.listed(HIDDEN_ID), [CHRONO, METROID])

    def test_listing_takes_paths_however_they_are_spelled(self):
        self.hide(CHRONO)
        path = self.named(CHRONO)["path"]
        self.assertEqual(self.win.hidden_games.listed_paths([f" {path} ", "/other.sfc"]), ["/other.sfc"])


@needs_display
class TheSidebarRowTests(_HiddenCase):
    def test_the_row_comes_with_the_first_hidden_game_and_goes_with_the_last(self):
        self.assertNotIn(HIDDEN_ID, self.rows())
        self.hide(CHRONO)
        self.assertIn(HIDDEN_ID, self.rows())
        self.assertEqual(self.win.sidebar.label_for(HIDDEN_ID), self.said("sidebar.hidden"))
        self.hide(CHRONO, hidden=False)
        self.assertNotIn(HIDDEN_ID, self.rows())

    def test_it_sits_after_screenshots(self):
        self.state("FC", METROID)
        self.win.sidebar.sync_capture_rows()
        self.hide(CHRONO)
        rows = self.rows()
        self.assertEqual(rows.index(HIDDEN_ID), rows.index(SAVE_STATES_ID) + 1)

    def test_the_page_stays_while_the_user_is_on_it(self):
        self.hide(CHRONO)
        self.win.sidebar.select(HIDDEN_ID)
        self.pump()
        self.hide(CHRONO, hidden=False)
        self.assertEqual(self.win.current_console, HIDDEN_ID)
        self.assertIn(HIDDEN_ID, self.rows())
        page = self.win.pages._empty_page_for(HIDDEN_ID)
        self.assertEqual(page.get_title(), self.said("hidden.empty.title"))
        self.win.sidebar.select("SFC")
        self.pump()
        self.assertTrue(self.pump_until(lambda: HIDDEN_ID not in self.rows()))

    def test_refresh_reads_the_page_again(self):
        self.hide(CHRONO, SUPER)
        self.assertEqual(self.listed(HIDDEN_ID), [CHRONO, SUPER])
        os.remove(self.named(SUPER)["path"])
        self.win._on_refresh_clicked(None)
        self.pump()
        names = [entry.rom["name"] for entry in self.win.pages.grid_for(HIDDEN_ID).entries()]
        self.assertEqual(names, [CHRONO])

    def test_a_hidden_game_whose_file_is_gone_brings_no_row(self):
        path = self.named(CHRONO)["path"]
        os.remove(path)
        self.win.game_metadata.set_hidden([path], True)
        self.win.sidebar.sync_hidden_row()
        self.assertNotIn(HIDDEN_ID, self.rows())

    def test_a_console_leaves_with_its_last_listed_game(self):
        self.win.sidebar.select("FC")
        self.pump()
        self.hide(METROID)
        self.assertNotIn("FC", self.rows())
        self.assertEqual(self.win.current_console, ALL_CONSOLES_ID)
        # Undo brings the console back, and the user with it.
        self.undo[-1].emit("button-clicked")
        self.pump()
        self.assertIn("FC", self.rows())
        self.assertEqual(self.win.current_console, "FC")

    def test_undo_leaves_a_user_who_moved_on_where_they_are(self):
        self.win.sidebar.select("FC")
        self.pump()
        self.hide(METROID)
        self.win.sidebar.select("SFC")
        self.pump()
        self.undo[-1].emit("button-clicked")
        self.pump()
        self.assertIn("FC", self.rows())
        self.assertEqual(self.win.current_console, "SFC")

    def test_favorites_and_recent_leave_when_all_they_have_is_hidden(self):
        self.win.playlist_manager.toggle_favorite(self.named(CHRONO))
        self.win.after_favorites_changed()
        self.play(CHRONO)
        self.win.sidebar.sync_recent_row()
        self.assertIn(FAVORITES_ID, self.rows())
        self.assertIn(RECENT_ID, self.rows())
        self.hide(CHRONO)
        self.assertNotIn(FAVORITES_ID, self.rows())
        self.assertNotIn(RECENT_ID, self.rows())


@needs_display
class EverythingHiddenTests(_HiddenCase):
    def test_all_leads_to_the_hidden_page(self):
        self.hide(CHRONO, SUPER, METROID)
        self.assertEqual(self.rows()[:2], [ALL_CONSOLES_ID, HIDDEN_ID])
        self.assertEqual(self.win.current_console, ALL_CONSOLES_ID)
        page = self.win.pages._empty_page_for(ALL_CONSOLES_ID)
        self.assertEqual(page.get_title(), self.said("hidden.all.title"))
        page.get_child().emit("clicked")
        self.pump()
        self.assertEqual(self.win.current_console, HIDDEN_ID)
        self.assertEqual(self.listed(HIDDEN_ID), sorted([CHRONO, SUPER, METROID]))

    def test_it_survives_a_rescan_and_a_restart_of_the_library(self):
        self.hide(CHRONO, SUPER, METROID)
        self.win.playlist_manager.scan_and_rebuild_all_playlists()
        self.win.refresh_library()
        self.pump()
        self.assertEqual(self.rows()[:2], [ALL_CONSOLES_ID, HIDDEN_ID])
        self.assertEqual(self.win.visible_consoles, [])
        self.assertEqual(sorted(self.win.library_consoles), ["FC", "SFC"])

    def test_covers_and_lookups_still_reach_them(self):
        self.hide(CHRONO, SUPER, METROID)
        self.assertEqual(len(self.win._library_roms()), 3)

    def test_an_emptied_library_is_still_an_empty_one(self):
        self.hide(METROID)
        for name in (CHRONO, SUPER, METROID):
            os.remove(self.named(name)["path"])
        self.win.playlist_manager.scan_and_rebuild_all_playlists()
        self.win.refresh_library()
        self.pump()
        self.assertEqual(self.rows(), [])


@needs_display
class HidingTests(_HiddenCase):
    def entry(self, rom):
        labels = {self.said("context.hide"), self.said("context.unhide")}
        for entry in self.win._rom_context_services.build_submenus(rom):
            if entry is not SEPARATOR and isinstance(entry, tuple) and entry[0] in labels:
                return entry
        raise AssertionError("no hide entry")

    def test_the_menu_hides_and_shows_again(self):
        rom = self.named(CHRONO)
        entry = self.entry(rom)
        self.assertEqual(entry[0], self.said("context.hide"))
        entry[1]()
        self.pump()
        self.assertTrue(self.win.hidden_games.is_hidden(rom))
        self.assertEqual(self.toasts[-1], self.said("toast.hidden.one", name=CHRONO))
        entry = self.entry(rom)
        self.assertEqual(entry[0], self.said("context.unhide"))
        entry[1]()
        self.pump()
        self.assertFalse(self.win.hidden_games.is_hidden(rom))
        self.assertEqual(self.toasts[-1], self.said("toast.unhidden.one", name=CHRONO))

    def test_a_selection_is_one_toast_and_one_undo(self):
        self.hide(METROID)
        self.assertEqual(len(self.hide(CHRONO, SUPER, METROID)), 2)
        self.assertEqual(self.toasts[-1], self.said("toast.hidden.many", count=2))
        self.undo[-1].emit("button-clicked")
        self.pump()
        # Only what that change hid comes back.
        self.assertEqual(self.win.hidden_games.paths(), {self.named(METROID)["path"]})
        self.hide(CHRONO, SUPER)
        self.hide(CHRONO, SUPER, hidden=False)
        self.assertEqual(self.toasts[-1], self.said("toast.unhidden.many", count=2))

    def test_nothing_to_change_says_nothing(self):
        self.assertEqual(self.hide(CHRONO, hidden=False), [])
        self.assertEqual(self.toasts, [])

    def test_the_search_still_filters_the_page_after_hiding(self):
        self.win.sidebar.select("SFC")
        self.win.search_entry.set_text("super")
        self.win.apply_library_filters()
        self.hide(METROID)
        names = [entry.rom["name"] for entry in self.win.pages.grid_for("SFC").visible_entries()]
        self.assertEqual(names, [SUPER])
        self.assertEqual(self.win.search_entry.get_text(), "super")

    def test_a_whole_console_shares_only_its_listed_games(self):
        self.hide(CHRONO)
        with mock.patch.object(self.win, "share_roms") as share:
            self.win.sidebar._menu_console = "SFC"
            self.win.sidebar._act_share(None, None)
            self.win.sidebar._act_share_saves(None, None)
        for call in share.call_args_list:
            self.assertEqual([rom["name"] for rom in call.args[0]], [SUPER])

    def test_deleting_the_last_hidden_game_takes_the_row(self):
        self.hide(CHRONO)
        self.win.game_metadata.forget(self.named(CHRONO)["path"])
        self.win._sync_favorites_row_idle()
        self.assertNotIn(HIDDEN_ID, self.rows())


@needs_display
class KeepingThePlaceTests(_HiddenCase):
    """Hiding game after game must not send the user back to the top."""

    library = {
        "FC": [f"Alpha {number:02}.nes" for number in range(24)],
        "SFC": [f"Beta {number:02}.sfc" for number in range(24)],
    }

    def focused(self):
        focus = self.win.get_focus()
        grid = self.win.pages.grid_for(self.win.current_console)
        for one in grid.grids() if getattr(grid, "is_group", False) else [grid]:
            for entry in one.visible_entries():
                card = one.card_for(entry)
                if card is not None and focus is not None and card.get_parent() is focus:
                    return entry.rom["name"]
        return None

    def on(self, scope, name):
        """Put the focus on a game well down the page; the scroll it took."""
        self.win.sidebar.select(scope)
        self.show()
        grid = self.win.pages.grid_for(scope)
        self.pump_until(lambda: self.win.pages.scroll_for(scope).get_vadjustment().get_upper() > 1000)
        grid.remember_path(self.named(name)["path"])
        grid.focus_restore()
        adjustment = self.win.pages.scroll_for(scope).get_vadjustment()
        self.assertTrue(self.pump_until(lambda: self.focused() == name and adjustment.get_value() > 0))
        return adjustment.get_value()

    def test_a_console_page_keeps_its_scroll_and_focuses_the_next_game(self):
        offset = self.on("SFC", "Beta 12")
        self.hide("Beta 12")
        self.assertTrue(self.pump_until(lambda: self.focused() == "Beta 13"), self.focused())
        # And it stays there once the last frame has had its say.
        self.pump_until(lambda: False, timeout=0.2)
        self.assertEqual(self.focused(), "Beta 13")
        self.assertEqual(self.win.pages.scroll_for("SFC").get_vadjustment().get_value(), offset)

    def test_so_does_a_grouped_page(self):
        offset = self.on(ALL_CONSOLES_ID, "Beta 08")
        self.hide("Beta 08")
        self.assertTrue(self.pump_until(lambda: self.focused() == "Beta 09"), self.focused())
        self.assertEqual(
            self.win.pages.scroll_for(ALL_CONSOLES_ID).get_vadjustment().get_value(), offset
        )

    def test_after_the_last_game_comes_the_one_before(self):
        self.on("SFC", "Beta 23")
        self.hide("Beta 23")
        self.assertTrue(self.pump_until(lambda: self.focused() == "Beta 22"), self.focused())

    def test_a_page_rebuilt_again_meanwhile_is_left_alone(self):
        self.on("SFC", "Beta 12")
        # The first change's frames find the second one's page.
        self.win.hidden_games.set_hidden([self.named("Beta 12")], True)
        self.hide("Beta 13")
        self.assertTrue(self.pump_until(lambda: self.focused() is not None))
        self.assertEqual(len(self.win.pages.grid_for("SFC").entries()), 22)

    def test_the_neighbour(self):
        self.assertEqual(neighbour(["a", "b", "c"], {"b"}), "c")
        self.assertEqual(neighbour(["a", "b", "c"], {"b", "c"}), "a")
        self.assertIsNone(neighbour(["a"], {"a"}))
        self.assertIsNone(neighbour(["a"], {"x"}))


@needs_display
class BigPictureTests(BigPictureCase):
    def hide(self, rom, hidden=True):
        self.win.hidden_games.set_hidden([rom], hidden)
        self.pump()

    def cards(self):
        return {card.scope_id: card for card in self.shell.shelf.cards}

    def test_the_shelf_card_and_the_counts(self):
        self.assertNotIn(HIDDEN_ID, self.cards())
        self.win.playlist_manager.toggle_favorite(self.rom("SFC"))
        self.win.play_history.record_launch(self.rom("SFC")["path"])
        slug = self.win.collection_manager.create("Mine")
        self.win.collection_manager.add(slug, [self.rom("SFC")["path"]])
        counts = [self.shell.game_count(s) for s in
                  (ALL_CONSOLES_ID, "SFC", FAVORITES_ID, RECENT_ID, collection_scope(slug), HIDDEN_ID)]
        self.assertEqual(counts, [3, 2, 1, 1, 1, 0])
        self.hide(self.rom("SFC"))
        self.assertIn(HIDDEN_ID, self.cards())
        counts = [self.shell.game_count(s) for s in
                  (ALL_CONSOLES_ID, "SFC", FAVORITES_ID, RECENT_ID, collection_scope(slug), HIDDEN_ID)]
        self.assertEqual(counts, [2, 1, 0, 0, 0, 1])

    def test_the_hidden_page_names_itself(self):
        self.hide(self.rom("SFC"))
        self.shell.open_library(HIDDEN_ID)
        self.pump()
        self.assertEqual(self.win.current_console, HIDDEN_ID)
        labels = [self.said("sidebar.hidden"), self.said("big_picture.shelf.library").upper()]
        self.assertEqual(
            [self.visible_page().title_label.get_label(), self.visible_page().eyebrow_label.get_label()], labels
        )

    def test_the_details_row_hides_and_shows_again_in_place(self):
        rom = self.rom("SFC")
        detail = self.shell.open_details(rom).detail
        self.pump()
        self.assertEqual(detail.hide_row.title_label.get_label(), self.said("context.hide"))
        detail.hide_row.emit("clicked")
        self.pump()
        self.assertTrue(self.win.hidden_games.is_hidden(rom))
        self.assertEqual(detail.hide_row.title_label.get_label(), self.said("context.unhide"))
        self.assertIs(detail.rom["path"], rom["path"])
        detail.hide_row.emit("clicked")
        self.pump()
        self.assertFalse(self.win.hidden_games.is_hidden(rom))

    def test_the_shoulders_still_step_from_a_game_just_hidden(self):
        self.shell.open_library("SFC")
        self.pump()
        grid = self.win.pages.grid_for("SFC")
        first, second = [entry.rom for entry in grid.visible_entries()]
        detail = self.shell.open_details(first).detail
        self.pump()
        detail.hide_row.emit("clicked")
        self.pump()
        shown = self.win._visible_grid().visible_entries()
        self.assertEqual([entry.rom["path"] for entry in shown], [second["path"]])
        # Its old place holds the next game; LB goes to the one before it.
        self.assertTrue(detail.step_game(1))
        self.assertEqual(detail.rom["path"], second["path"])
        detail.load(first)
        self.assertTrue(detail.step_game(-1))
        self.assertEqual(detail.rom["path"], second["path"])
        # Another game off the page has no place to step from.
        detail.load(self.rom("FC"))
        self.assertFalse(detail.step_game(1))
        # Unhiding forgets the place: the game is back in the grid.
        detail.load(first)
        detail.hide_row.emit("clicked")
        self.pump()
        self.assertIsNone(detail._step_anchor)
        self.assertTrue(detail.step_game(1))
        self.assertEqual(detail.rom["path"], second["path"])

    def test_hiding_a_game_off_the_page_or_with_no_grid_keeps_no_place(self):
        self.shell.open_library("FC")
        self.pump()
        detail = self.shell.open_details(self.rom("SFC")).detail
        self.pump()
        detail.hide_row.emit("clicked")
        self.pump()
        self.assertIsNone(detail._step_anchor)
        self.assertFalse(detail.step_game(1))
        detail.load(self.rom("SFC", 1))
        with mock.patch.object(self.win, "_visible_grid", return_value=None):
            detail.hide_row.emit("clicked")
        self.pump()
        self.assertIsNone(detail._step_anchor)


if __name__ == "__main__":
    unittest.main()
