"""The registry behind the content stack's pages (issue #237).

Four dictionaries keyed by the same scope id -- the page, its grid, whether it
has been loaded, and the signature of what it was last built from -- used to be
updated from a dozen places in `OpenEmuxWindow`. One of them forgot the grid
when deleting a collection, so an orphaned grid went on receiving artwork
refreshes for a page nobody could reach.

Only the registry is tested here: rendering needs a display and a real window.
That is the half where the bug lived.
"""

import unittest
from pathlib import Path
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.window_harness import WindowCase

if HAVE_DISPLAY:
    from openemux.core.library_view import (
        VIEW_MODE_CARTRIDGE,
        VIEW_MODE_COVER,
        VIEW_MODE_LIST,
    )
    from openemux.ui import grid as grid_module
    from openemux.ui.card_layout import cartridge_frame_svg, uniform_slot_size
    from openemux.core.systems import get_system_display_name
    from openemux.ui.scopes import (
        ALL_CONSOLES_ID,
        FAVORITES_ID,
        RECENT_ID,
        collection_scope,
    )


class FakeStack:
    def __init__(self):
        self.children = []

    def add_titled(self, page, name, title):
        self.children.append((name, title, page))


class FakeSidebar:
    def label_for(self, scope):
        return f"label:{scope}"


class FakeWindow:
    def __init__(self):
        self.content_stack = FakeStack()
        self.sidebar = FakeSidebar()
        self.current_console = None

    def t(self, key, **kwargs):
        return key


def _pages():
    from openemux.ui.library_pages import LibraryPages

    win = FakeWindow()
    return LibraryPages(win), win


@needs_display
class TheRegistryMovesAsOneTests(unittest.TestCase):
    def setUp(self):
        self.pages, self.win = _pages()

    def test_a_new_page_is_registered_unloaded_and_put_in_the_stack(self):
        page = self.pages.add("SFC", "Super Nintendo")
        self.assertTrue(self.pages.has("SFC"))
        self.assertIs(self.pages.page_for("SFC"), page)
        self.assertFalse(self.pages.is_loaded("SFC"))
        self.assertEqual(
            self.win.content_stack.children, [("SFC", "Super Nintendo", page)]
        )

    def test_forgetting_a_scope_drops_its_grid_too(self):
        # The collection-delete bug: three dictionaries were popped and
        # _grids was not, so the orphaned grid kept receiving artwork
        # refreshes for a page that had left the stack.
        page = self.pages.add("col:best", "Best")
        self.pages._grids["col:best"] = object()
        self.pages.mark_loaded("col:best")

        self.assertIs(self.pages.forget("col:best"), page)
        self.assertFalse(self.pages.has("col:best"))
        self.assertIsNone(self.pages.grid_for("col:best"))
        self.assertFalse(self.pages.is_loaded("col:best"))
        self.assertEqual(self.pages.grids(), [])

    def test_forgetting_a_scope_that_was_never_added_is_harmless(self):
        self.assertIsNone(self.pages.forget("nope"))

    def test_a_deleted_collections_grid_is_not_refreshed_any_more(self):
        # grids() is what the artwork refreshes walk.
        self.pages.add("SFC", "Super Nintendo")
        self.pages.add("col:best", "Best")
        keep, orphan = object(), object()
        self.pages._grids["SFC"] = keep
        self.pages._grids["col:best"] = orphan

        self.pages.forget("col:best")
        self.assertEqual(self.pages.grids(), [keep])

    def test_reset_empties_everything(self):
        self.pages.add("SFC", "Super Nintendo")
        self.pages._grids["SFC"] = object()
        self.pages.reset()
        self.assertFalse(self.pages.any_page())
        self.assertEqual(self.pages.grids(), [])
        self.assertIsNone(self.pages.page_for("SFC"))

    def test_invalidating_contents_keeps_the_pages(self):
        # A rescan that finds the same consoles has the right pages already;
        # only what is on them may have moved.
        page = self.pages.add("SFC", "Super Nintendo")
        self.pages.mark_loaded("SFC")
        self.pages.invalidate_contents()
        self.assertIs(self.pages.page_for("SFC"), page)
        self.assertFalse(self.pages.is_loaded("SFC"))

    def test_an_unknown_scope_has_no_page_and_no_grid(self):
        self.assertFalse(self.pages.has("GBA"))
        self.assertIsNone(self.pages.page_for("GBA"))
        self.assertIsNone(self.pages.grid_for("GBA"))
        self.assertFalse(self.pages.is_loaded("GBA"))


class FakeHiddenGrid:
    """A console page's grid as the off-screen budget sees it (issue 1050)."""

    def __init__(self, cards, mapped=False):
        self.cards = cards
        self.mapped = mapped
        self.dormant = False

    def get_mapped(self):
        return self.mapped

    def is_dormant(self):
        return self.dormant

    def bound_cards(self):
        return [] if self.dormant else [None] * self.cards

    def set_dormant(self, dormant):
        self.dormant = dormant


@needs_display
class ConsolePagesOffScreenTests(unittest.TestCase):
    """A console page keeps its cards off screen, within a budget (issue 1050)."""

    def setUp(self):
        self.pages, self.win = _pages()
        patcher = mock.patch("openemux.ui.library_pages.HIDDEN_CARD_BUDGET", 100)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_page_within_the_budget_keeps_its_cards(self):
        grid = FakeHiddenGrid(40)
        self.pages._on_grid_hidden(grid)
        self.assertFalse(grid.dormant)
        self.assertEqual(self.pages._hidden_awake, [grid])

    def test_past_the_budget_the_page_left_longest_ago_sleeps(self):
        first, second, third = FakeHiddenGrid(40), FakeHiddenGrid(40), FakeHiddenGrid(40)
        for grid in (first, second, third):
            self.pages._on_grid_hidden(grid)
        self.assertTrue(first.dormant)
        self.assertFalse(second.dormant)
        self.assertFalse(third.dormant)
        self.assertEqual(self.pages._hidden_awake, [second, third])

    def test_a_page_hidden_again_counts_as_the_latest(self):
        first, second = FakeHiddenGrid(40), FakeHiddenGrid(40)
        self.pages._on_grid_hidden(first)
        self.pages._on_grid_hidden(second)
        self.pages._on_grid_hidden(first)
        self.assertEqual(self.pages._hidden_awake, [second, first])

    def test_pages_back_on_screen_or_asleep_hold_nothing(self):
        shown, asleep = FakeHiddenGrid(90), FakeHiddenGrid(90)
        self.pages._on_grid_hidden(shown)
        shown.mapped = True
        self.pages._on_grid_hidden(asleep)
        asleep.dormant = True
        late = FakeHiddenGrid(90)
        self.pages._on_grid_hidden(late)
        self.assertEqual(self.pages._hidden_awake, [late])
        self.assertFalse(shown.dormant)
        self.assertFalse(late.dormant)

    def test_the_page_being_hidden_counts_even_while_it_still_reads_as_mapped(self):
        # From inside its own unmap, GTK still reports the grid as mapped.
        grid = FakeHiddenGrid(10, mapped=True)
        self.pages._on_grid_hidden(grid)
        self.assertEqual(self.pages._hidden_awake, [grid])

    def test_forgetting_and_resetting_let_go_of_the_list(self):
        grid = FakeHiddenGrid(10)
        self.pages.add("SFC", "Super Nintendo")
        self.pages._grids["SFC"] = grid
        self.pages._on_grid_hidden(grid)
        self.pages.forget("SFC")
        self.assertEqual(self.pages._hidden_awake, [])
        self.pages._on_grid_hidden(grid)
        self.pages.reset()
        self.assertEqual(self.pages._hidden_awake, [])


@needs_display
class ReturningTheFreedHeapTests(unittest.TestCase):
    def test_off_linux_the_heap_is_left_alone(self):
        from gi.repository import GLib

        from openemux.ui import library_pages

        with mock.patch.object(library_pages.sys, "platform", "win32"), mock.patch.object(
            library_pages.ctypes, "CDLL", side_effect=AssertionError("no libc off Linux")
        ):
            self.assertEqual(library_pages._return_freed_heap(), GLib.SOURCE_REMOVE)


@needs_display
class CollectionPagesTests(unittest.TestCase):
    def setUp(self):
        self.pages, self.win = _pages()

    def test_a_collection_page_is_titled_from_the_sidebar_label(self):
        self.pages.ensure_collection_page("best")
        name, title, _page = self.win.content_stack.children[0]
        self.assertEqual(name, "col:best")
        self.assertEqual(title, "label:col:best")

    def test_asking_twice_adds_it_once(self):
        self.pages.ensure_collection_page("best")
        self.pages.ensure_collection_page("best")
        self.assertEqual(len(self.win.content_stack.children), 1)


if __name__ == "__main__":
    unittest.main()


@needs_display
class TheMasterCheckboxTests(WindowCase):
    """The list layout's "select everything visible" box (issue #78)."""

    library = {"SFC": [f"Game {index}.sfc" for index in range(4)]}

    def setUp(self):
        super().setUp()
        self.win._apply_view_mode(VIEW_MODE_LIST)
        self.win.sidebar.select("SFC")
        self.show()
        self.pages = self.win.pages
        self.page = self.pages.page_for("SFC")
        self.grid = self.pages.grid_for("SFC")
        if not hasattr(self.page, "master_check"):
            self.skipTest("this page is not drawn as a list")

    def test_ticking_it_selects_every_visible_rom(self):
        self.page.master_check.set_active(True)
        self.assertEqual(len(self.grid.selected_roms()), len(self.grid.entries()))

    def test_unticking_it_clears_the_selection(self):
        self.page.master_check.set_active(True)
        self.page.master_check.set_active(False)
        self.assertEqual(self.grid.selected_roms(), [])

    def test_the_guard_stops_it_re_entering_its_own_handler(self):
        self.page.master_guard[0] = True
        self.pages._on_master_check_toggled(self.page)
        self.page.master_guard[0] = False
        self.assertEqual(self.grid.selected_roms(), [])

    def test_a_page_with_no_grid_is_left_alone(self):
        self.win.current_console = "not-a-page"
        self.pages._on_master_check_toggled(self.page)

    def test_selecting_some_of_them_leaves_the_box_indeterminate(self):
        self.grid.select_item(self.grid.entries()[0])
        self.pages.update_master_check()
        self.assertTrue(self.page.master_check.get_inconsistent())

    def test_selecting_all_of_them_ticks_it(self):
        self.grid.select_all()
        self.pages.update_master_check()
        self.assertTrue(self.page.master_check.get_active())
        self.assertFalse(self.page.master_check.get_inconsistent())

    def test_selecting_none_of_them_unticks_it(self):
        self.grid.clear_selection()
        self.pages.update_master_check()
        self.assertFalse(self.page.master_check.get_active())

    def test_a_scope_with_no_page_at_all_is_left_alone(self):
        self.win.current_console = "not-a-page"
        self.pages.update_master_check()


@needs_display
class TheBiosBannerTests(WindowCase):
    """The console page says what system file it lacks (issue 911)."""

    def setUp(self):
        super().setUp()
        self.pages = self.win.pages
        self.page = self.pages.page_for("SFC")

    def test_the_banner_names_the_console_and_the_files_and_opens_the_bios_page(self):
        self.assertTrue(self.pages.set_bios_banner("SFC", ["scph5501.bin", "scph5502.bin"]))
        banner = self.page.bios_banner
        self.assertTrue(banner.get_visible())
        self.assertEqual(
            banner.label.get_label(),
            self.said(
                "bios.banner.title",
                console=self.win.sidebar.label_for("SFC"),
                names="scph5501.bin, scph5502.bin",
            ),
        )
        with mock.patch.object(self.win, "open_bios_settings") as opened:
            banner.import_button.emit("clicked")
        opened.assert_called_once_with("SFC")

    def test_the_banner_goes_when_the_files_arrive(self):
        self.pages.set_bios_banner("SFC", ["scph5501.bin"])
        self.assertFalse(self.pages.set_bios_banner("SFC", []))
        self.assertFalse(self.page.bios_banner.get_visible())

    def test_a_dismissed_banner_stays_down_for_the_session(self):
        self.pages.set_bios_banner("SFC", ["scph5501.bin"])
        self.page.bios_banner.dismiss_button.emit("clicked")
        self.assertFalse(self.page.bios_banner.get_visible())
        self.assertFalse(self.pages.set_bios_banner("SFC", ["scph5501.bin"]))
        self.assertFalse(self.page.bios_banner.get_visible())

    def test_a_page_that_never_needed_a_banner_has_none(self):
        self.assertFalse(self.pages.set_bios_banner("SFC", []))
        self.assertIsNone(self.page.bios_banner)
        self.assertFalse(self.pages.set_bios_banner("N64", ["x"]))


@needs_display
class LoadingAPageTests(WindowCase):
    def setUp(self):
        super().setUp()
        self.pages = self.win.pages

    def test_a_console_page_that_does_not_exist_loads_nothing(self):
        with mock.patch.object(self.pages, "render") as render:
            self.pages.ensure_loaded("N64")
        render.assert_not_called()

    def test_the_all_page_is_reached_through_the_same_call(self):
        with mock.patch.object(self.pages, "ensure_all_loaded") as load:
            self.pages.ensure_loaded(ALL_CONSOLES_ID)
        load.assert_called_once_with(force_rescan=False)

    def test_the_favorites_page_is_reached_through_it_too(self):
        with mock.patch.object(self.pages, "ensure_favorites_loaded") as load:
            self.pages.ensure_loaded(FAVORITES_ID)
        load.assert_called_once()

    def test_the_recent_page_is_reached_through_it_too(self):
        with mock.patch.object(self.pages, "ensure_recent_loaded") as load:
            self.pages.ensure_loaded(RECENT_ID)
        load.assert_called_once()

    def test_a_recent_page_that_does_not_exist_loads_nothing(self):
        self.pages.forget(RECENT_ID)
        with mock.patch.object(self.pages, "render") as render:
            self.pages.ensure_recent_loaded()
        render.assert_not_called()

    def test_the_recent_page_lists_the_last_game_first_in_one_group(self):
        # Issue 910: one group in play order, however many consoles are in it.
        first, second = self.rom("SFC", 0), self.rom("FC", 0)
        self.win.play_history.record_launch(first["path"])
        self.win.play_history.record_launch(second["path"])
        self.pages.ensure_recent_loaded()
        self.assertTrue(self.pages.is_loaded(RECENT_ID))
        group = self.pages.grid_for(RECENT_ID)
        self.assertEqual(group.consoles(), [RECENT_ID])
        self.assertEqual(
            [entry.rom["path"] for entry in group.entries()], [second["path"], first["path"]]
        )

    def test_a_collection_page_is_reached_by_its_scope(self):
        slug = self.win.collection_manager.create("RPGs")
        with mock.patch.object(self.pages, "ensure_collection_loaded") as load:
            self.pages.ensure_loaded(collection_scope(slug))
        load.assert_called_once_with(slug)

    def test_a_collection_page_is_rendered_from_its_own_entries(self):
        slug = self.win.collection_manager.create("RPGs")
        rom = self.win.playlist_manager.load_playlist("SFC")[0]
        self.win.collection_manager.add(slug, [rom["path"]])
        self.pages.ensure_collection_loaded(slug)
        scope = collection_scope(slug)
        self.assertTrue(self.pages.is_loaded(scope))
        self.assertEqual(self.pages.grid_for(scope).count(), 1)

    def test_a_collection_page_is_only_added_once(self):
        slug = self.win.collection_manager.create("RPGs")
        self.pages.ensure_collection_page(slug)
        page = self.pages.page_for(collection_scope(slug))
        self.pages.ensure_collection_page(slug)
        self.assertIs(self.pages.page_for(collection_scope(slug)), page)

    def test_a_rebuilt_page_tears_the_previous_grid_down(self):
        # Issue 900: the old grid, its cards and their textures were left for
        # the garbage collector to find the cycle.
        self.win.sidebar.select("SFC")
        grid = self.pages.grid_for("SFC")
        self.win._apply_view_mode(VIEW_MODE_LIST)
        self.assertIsNot(self.pages.grid_for("SFC"), grid)
        self.assertTrue(grid.is_dormant())
        self.assertEqual(grid.entries(), [])

    def test_a_console_page_left_for_another_keeps_its_cards(self):
        # Issue 1050: it used to sleep on unmap, and coming back built every
        # card again.
        self.win.sidebar.select("SFC")
        grid = self.pages.grid_for("SFC")
        self.assertEqual(grid.on_hidden, self.pages._on_grid_hidden)
        self.win.sidebar.select("FC")
        self.assertFalse(grid.is_dormant())
        self.win.sidebar.select("SFC")
        self.assertIs(self.pages.grid_for("SFC"), grid)

    def test_a_rebuilt_page_leaves_the_off_screen_list(self):
        self.win.sidebar.select("SFC")
        grid = self.pages.grid_for("SFC")
        self.pages._on_grid_hidden(grid)
        self.win._apply_view_mode(VIEW_MODE_LIST)
        self.assertNotIn(grid, self.pages._hidden_awake)

    def test_a_metadata_edit_that_moves_nothing_keeps_the_page(self):
        # Issue 1050: the revision was in the signature while the page was
        # sorted by a column, so editing one game rebuilt every such page.
        self.win._write_scope_display("sort_order", "meta_developer_asc")
        self.win.sidebar.select("SFC")
        self.pages.ensure_loaded("SFC")
        grid = self.pages.grid_for("SFC")
        self.win.game_metadata.revision += 1
        self.pages.ensure_loaded("SFC")
        self.assertIs(self.pages.grid_for("SFC"), grid)

    def test_a_page_that_empties_tears_its_grid_down_too(self):
        self.win.sidebar.select("SFC")
        grid = self.pages.grid_for("SFC")
        self.pages.render("SFC", [])
        self.assertIsNone(self.pages.grid_for("SFC"))
        self.assertTrue(grid.is_dormant())

    def test_forgetting_and_resetting_tear_the_grids_down(self):
        self.win.sidebar.select("SFC")
        grid = self.pages.grid_for("SFC")
        self.pages.forget("SFC")
        self.assertTrue(grid.is_dormant())
        self.win.refresh_library(force=True)
        self.win.sidebar.select("SFC")
        grid = self.pages.grid_for("SFC")
        self.pages.reset()
        self.assertTrue(grid.is_dormant())

    def test_the_groups_of_a_mixed_page_start_asleep(self):
        # Issue 899: a group built awake realizes up to thirty rows of cards
        # in its first allocation, on screen or not.
        self.pages._signatures.clear()  # the landing page is already built
        with mock.patch.object(self.win.pages, "_build_grid", wraps=self.win.pages._build_grid) as build:
            self.pages.ensure_all_loaded()
        self.assertTrue(build.call_args_list)
        self.assertTrue(all(call.kwargs.get("dormant") for call in build.call_args_list))

    def test_a_forced_rescan_rebuilds_the_playlist_and_fetches_the_artwork(self):
        # A playlist built for the first time is exactly when the library has
        # ROMs with no covers.
        with mock.patch.object(self.win, "_start_cover_sync") as sync:
            self.pages.ensure_loaded("SFC", force_rescan=True)
        sync.assert_called_once_with(scope="console", selected_console="SFC")

    def test_a_page_visited_again_re_reads_its_playlist(self):
        self.pages.ensure_loaded("SFC")
        self.win._initial_roms.pop("SFC", None)
        with mock.patch.object(
            self.win.playlist_manager, "load_playlist", return_value=[]
        ) as load:
            self.pages.ensure_loaded("SFC")
        load.assert_called_once_with("SFC")

    def test_a_console_with_no_playlist_yet_is_scanned_on_first_open(self):
        self.win._initial_roms.pop("SFC", None)
        self.pages.mark_loaded("SFC", False)
        with mock.patch.object(
            self.win.playlist_manager, "playlist_exists", return_value=False
        ), mock.patch.object(
            self.win.playlist_manager, "scan_and_rebuild_playlist", return_value=[]
        ) as scan:
            self.pages.ensure_loaded("SFC")
        scan.assert_called_once_with("SFC")

    def test_a_user_who_turned_the_first_open_scan_off_gets_an_empty_page(self):
        self.win._initial_roms.pop("SFC", None)
        self.pages.mark_loaded("SFC", False)
        with mock.patch.object(
            self.win.playlist_manager, "playlist_exists", return_value=False
        ), mock.patch.object(
            self.config, "auto_scan_on_first_open", return_value=False
        ), mock.patch.object(
            self.win.playlist_manager, "scan_and_rebuild_playlist"
        ) as scan:
            self.pages.ensure_loaded("SFC")
        scan.assert_not_called()

    def test_a_favorites_page_that_does_not_exist_loads_nothing(self):
        self.pages.forget(FAVORITES_ID)
        with mock.patch.object(self.pages, "render") as render:
            self.pages.ensure_favorites_loaded()
        render.assert_not_called()

    def test_opening_favorites_never_prunes_them(self):
        # A favorite renamed in the file manager looks deleted until the next
        # scan finds it again: the prune runs after that scan (issue 1209).
        with mock.patch.object(
            self.win.playlist_manager, "remove_missing_favorites"
        ) as prune:
            self.pages.ensure_favorites_loaded()
        prune.assert_not_called()

    def test_an_all_page_that_does_not_exist_loads_nothing(self):
        self.pages.forget(ALL_CONSOLES_ID)
        with mock.patch.object(self.pages, "render") as render:
            self.pages.ensure_all_loaded()
        render.assert_not_called()

    def test_the_all_page_re_reads_a_console_it_has_already_shown(self):
        self.pages.ensure_all_loaded()
        self.win._initial_roms.clear()
        with mock.patch.object(
            self.win.playlist_manager, "load_playlist", return_value=[]
        ) as load:
            self.pages.ensure_all_loaded()
        self.assertEqual(load.call_count, len(self.win.visible_consoles))

    def test_a_forced_rescan_of_the_all_page_rebuilds_every_console(self):
        with mock.patch.object(
            self.win.playlist_manager, "scan_and_rebuild_playlist", return_value=[]
        ) as scan:
            self.pages.ensure_all_loaded(force_rescan=True)
        self.assertEqual(scan.call_count, len(self.win.visible_consoles))


@needs_display
class ARevisitTests(WindowCase):
    """Going back to a console already visited (issue 1282): the same page,
    no card built again and the playlist not read from disk again."""

    def setUp(self):
        super().setUp()
        self.pages = self.win.pages
        import os
        import time

        old = time.time() - 60
        manager = self.win.playlist_manager
        for console in ("SFC", "FC"):
            for path in (manager.get_playlist_path(console), manager.get_meta_path(console)):
                os.utime(path, (old, old))

    def _revisit_keeps_the_page(self, mode):
        from openemux.core import playlist_manager as module

        self.win._apply_view_mode(mode)
        # Twice round: the first visit is built from the start-up scan, the
        # second reads the playlist once; from then on nothing is read.
        for console in ("SFC", "FC", "SFC", "FC"):
            self.win.sidebar.select(console)
            self.pump()
        grid = self.pages.grid_for("SFC")
        built = grid_module.cards_built()
        with mock.patch.object(
            module, "read_path_lines", wraps=module.read_path_lines
        ) as reads, mock.patch.object(self.pages, "_build_grid") as build:
            self.win.sidebar.select("SFC")
            self.pump()
        self.assertIs(self.pages.grid_for("SFC"), grid)
        self.assertFalse(grid.is_dormant())
        build.assert_not_called()
        reads.assert_not_called()
        self.assertEqual(grid_module.cards_built(), built)

    def test_in_the_cartridge_view(self):
        self._revisit_keeps_the_page(VIEW_MODE_CARTRIDGE)

    def test_in_the_cover_view(self):
        self._revisit_keeps_the_page(VIEW_MODE_COVER)

    def test_in_the_table_view(self):
        self._revisit_keeps_the_page(VIEW_MODE_LIST)

    def test_each_switch_logs_its_time_once_the_page_is_painted(self):
        # What the maintainer's log tells about a slow switch on a machine
        # nobody can profile: the handler, and the frame that shows the page.
        class Clock:
            def __init__(self):
                self.handlers = {}

            def connect(self, signal, callback):
                self.handlers[len(self.handlers) + 1] = (signal, callback)
                return len(self.handlers)

            def disconnect(self, handler):
                del self.handlers[handler]

            def paint(self):
                for signal, callback in list(self.handlers.values()):
                    callback(self)

        clock = Clock()
        with mock.patch.object(self.win, "get_frame_clock", return_value=clock), self.assertLogs(
            "openemux.ui.window", level="INFO"
        ) as logs:
            # Two switches before any frame: only the last one is measured,
            # or both would log the time nothing was painted.
            self.win.sidebar.select("SFC")
            self.win.sidebar.select("FC")
            self.assertEqual([signal for signal, _ in clock.handlers.values()], ["after-paint"])
            self.assertFalse(any("ui console switch:" in line for line in logs.output))
            clock.paint()
            clock.paint()
        self.assertEqual(clock.handlers, {})
        self.assertIsNone(self.win._switch_paint_handler)
        lines = [line for line in logs.output if "ui console switch:" in line]
        self.assertEqual(len(lines), 1)
        self.assertIn("console=FC handler_ms=", lines[0])
        self.assertIn("painted_ms=", lines[0])

    def test_a_switch_before_any_frame_logs_the_handler_alone(self):
        with mock.patch.object(self.win, "get_frame_clock", return_value=None), self.assertLogs(
            "openemux.ui.window", level="INFO"
        ) as logs:
            self.win.sidebar.select("FC")
        lines = [line for line in logs.output if "ui console switch:" in line]
        self.assertEqual(len(lines), 1)
        self.assertNotIn("painted_ms", lines[0])


@needs_display
class TheRecentPageTests(WindowCase):
    """Issue 942: the 12 latest games, in the library's own view mode."""

    library = {
        "SFC": [f"Game {index}.sfc" for index in range(6)],
        "FC": [f"Game {index}.nes" for index in range(5)],
        "PS": [f"Game {index}.chd" for index in range(3)],
    }

    def setUp(self):
        super().setUp()
        self.pages = self.win.pages
        ticks = iter(range(1, 1000))
        self.win.play_history._clock = lambda: float(next(ticks))
        # Played in this order: SFC first, PS last.
        self.played = [
            self.rom(console, index)
            for console, names in self.library.items()
            for index in range(len(names))
        ]
        for rom in self.played:
            self.win.play_history.record_launch(rom["path"])

    def listed(self):
        self.pages.ensure_recent_loaded()
        return [entry.rom["path"] for entry in self.pages.grid_for(RECENT_ID).entries()]

    def grid(self):
        self.pages.ensure_recent_loaded()
        return self.pages.grid_for(RECENT_ID).sections[0].grid

    def test_the_page_holds_the_twelve_latest_newest_first(self):
        latest = [rom["path"] for rom in reversed(self.played)][:12]
        self.assertEqual(self.listed(), latest)

    def test_a_game_whose_file_is_gone_does_not_leave_the_page_short(self):
        gone = self.played[-1]["path"]
        Path(gone).unlink()
        listed = self.listed()
        self.assertEqual(len(listed), 12)
        self.assertNotIn(gone, listed)
        self.assertEqual(listed[-1], self.played[1]["path"])

    def test_a_game_already_listed_moves_to_the_front_once(self):
        again = self.played[5]["path"]
        self.win.play_history.record_launch(again)
        listed = self.listed()
        self.assertEqual(listed[0], again)
        self.assertEqual(listed.count(again), 1)
        self.assertEqual(len(listed), 12)

    def test_a_game_recorded_under_two_spellings_is_listed_once(self):
        latest = self.played[-1]["path"]
        self.win.play_history.record_launch(latest + " ")
        listed = self.listed()
        self.assertEqual(listed[0], latest)
        self.assertEqual(listed.count(latest), 1)
        self.assertEqual(len(listed), 12)

    def test_cartridge_view_draws_each_game_in_its_own_shell(self):
        if cartridge_frame_svg("SFC") is None or cartridge_frame_svg("FC") is None:
            self.skipTest("no cartridge art shipped (or no rsvg)")
        self.win.config_manager.set_view_mode(VIEW_MODE_CARTRIDGE)
        grid = self.grid()
        self.assertTrue(grid._card_ctx.cartridge)
        by_console = {rom["console"]: rom for rom in self.played}
        self.assertEqual(grid._frame_path_for_rom(by_console["FC"]), cartridge_frame_svg("FC"))
        self.assertEqual(grid._frame_path_for_rom(by_console["SFC"]), cartridge_frame_svg("SFC"))

    def test_every_card_gets_the_same_slot_whatever_the_mix(self):
        # Issue 996: the cell no longer grows to the tallest shell on the page.
        for mode in (VIEW_MODE_CARTRIDGE, VIEW_MODE_COVER):
            self.win.config_manager.set_view_mode(mode)
            self.pages.invalidate_contents()
            grid = self.grid()
            pad = grid._shadow_pad
            slot = uniform_slot_size(grid.zoom)
            self.assertEqual(
                (grid._card_ctx.cover_size[0] - 2 * pad, grid._card_ctx.cover_size[1] - 2 * pad),
                slot,
                mode,
            )

    def test_a_console_with_no_shell_shows_its_cover_there(self):
        self.win.config_manager.set_view_mode(VIEW_MODE_CARTRIDGE)
        grid = self.grid()
        ps = next(rom for rom in self.played if rom["console"] == "PS")
        with mock.patch.object(grid, "_base_frame_path", "/tmp/tallest.svg"):
            with mock.patch.object(grid_module, "cartridge_frame_svg", return_value=None):
                self.assertIsNone(grid._frame_path_for_rom(ps))

    def test_a_shell_colour_is_resolved_once_per_console_and_colour(self):
        self.win.config_manager.set_view_mode(VIEW_MODE_CARTRIDGE)
        grid = self.grid()
        fc = next(rom for rom in self.played if rom["console"] == "FC")
        with mock.patch.object(grid, "_base_frame_path", "/tmp/tallest.svg"), mock.patch.object(
            grid, "_frame_color_for_rom", return_value="red"
        ), mock.patch.object(
            grid_module, "cartridge_frame_svg", side_effect=lambda console, color=None: (
                f"/tmp/{console}-{color}.svg" if color else f"/tmp/{console}.svg"
            )
        ) as resolve:
            self.assertEqual(grid._frame_path_for_rom(fc), "/tmp/FC-red.svg")
            self.assertEqual(grid._frame_path_for_rom(fc), "/tmp/FC-red.svg")
        resolve.assert_called_once_with("FC", "red")

    def test_a_colour_with_no_variant_falls_back_to_the_console_shell(self):
        self.win.config_manager.set_view_mode(VIEW_MODE_CARTRIDGE)
        grid = self.grid()
        fc = next(rom for rom in self.played if rom["console"] == "FC")
        with mock.patch.object(grid, "_base_frame_path", "/tmp/tallest.svg"), mock.patch.object(
            grid, "_frame_color_for_rom", return_value="red"
        ), mock.patch.object(
            grid_module, "cartridge_frame_svg", side_effect=lambda console, color=None: (
                None if color else f"/tmp/{console}.svg"
            )
        ):
            self.assertEqual(grid._frame_path_for_rom(fc), "/tmp/FC.svg")

    def test_with_no_colour_lookup_the_console_shell_is_used(self):
        self.win.config_manager.set_view_mode(VIEW_MODE_CARTRIDGE)
        grid = self.grid()
        fc = next(rom for rom in self.played if rom["console"] == "FC")
        with mock.patch.object(grid, "_base_frame_path", "/tmp/tallest.svg"), mock.patch.object(
            grid, "_frame_color_for_rom", None
        ), mock.patch.object(grid_module, "cartridge_frame_svg", return_value="/tmp/FC.svg"):
            self.assertEqual(grid._frame_path_for_rom(fc), "/tmp/FC.svg")

    def test_changing_the_view_mode_rebuilds_the_page(self):
        self.win.config_manager.set_view_mode(VIEW_MODE_CARTRIDGE)
        self.assertFalse(self.grid().compact)
        self.win.config_manager.set_view_mode(VIEW_MODE_LIST)
        self.assertTrue(self.grid().compact)
        self.assertFalse(self.grid()._card_ctx.cartridge)

    def test_cover_view_draws_covers(self):
        self.win.config_manager.set_view_mode(VIEW_MODE_COVER)
        self.assertFalse(self.grid()._card_ctx.cartridge)


@needs_display
class TheEmptyStatesTests(WindowCase):
    def _title_of(self, scope):
        page = self.win.pages._empty_page_for(scope)
        return page.get_title()

    def test_an_empty_favorites_page_says_how_to_star_a_game(self):
        self.assertEqual(self._title_of(FAVORITES_ID), self.said("favorites.empty.title"))

    def test_an_empty_recent_page_says_nothing_was_played(self):
        self.assertEqual(self._title_of(RECENT_ID), self.said("recent.empty.title"))

    def test_an_empty_all_page_says_the_library_is_indexed(self):
        self.assertEqual(self._title_of(ALL_CONSOLES_ID), self.said("console.empty.title"))

    def test_an_empty_collection_says_what_a_collection_is_for(self):
        self.assertEqual(
            self._title_of(collection_scope("rpgs")),
            self.said("collections.empty.title"),
        )

    def test_an_empty_console_page_names_the_playlist_it_read(self):
        page = self.win.pages._empty_page_for("SFC")
        self.assertIn("SFC", page.get_description())


@needs_display
class TheGroupHeadingsTests(WindowCase):
    def test_a_group_header_names_the_console(self):
        self.assertEqual(self.win.pages._group_title("SFC"), get_system_display_name("SFC"))

    def test_a_group_with_no_console_at_all_is_headed_with_a_question_mark(self):
        self.assertEqual(self.win.pages._group_title(""), "?")

    def test_the_recent_group_is_headed_after_its_row(self):
        self.assertEqual(self.win.pages._group_title(RECENT_ID), self.said("sidebar.recent"))
