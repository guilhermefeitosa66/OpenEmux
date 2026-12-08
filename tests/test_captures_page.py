"""The Save States and Screenshots pages, their menus and their sidebar rows (issue 1133)."""

import os
import unittest
from pathlib import Path
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.platform_marks import pin_not_macos
from tests.window_harness import WindowCase

setUpModule, tearDownModule = pin_not_macos("openemux.ui.window")

if HAVE_DISPLAY:
    from gi.repository import Gdk, GLib, Gtk

    from openemux.core import save_states
    from openemux.core.captures import KIND_SCREENSHOTS, KIND_STATES
    from openemux.ui import captures as captures_module
    from openemux.ui import window as window_module
    from openemux.ui.captures import hotkey_label, show_menu, state_title
    from openemux.ui.scopes import FAVORITES_ID, SAVE_STATES_ID, SCREENSHOTS_ID


def _png(path, mtime=None):
    from gi.repository import GdkPixbuf

    path.parent.mkdir(parents=True, exist_ok=True)
    pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 8, 6)
    pixbuf.fill(0x336699FF)
    pixbuf.savev(str(path), "png", [], [])
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def _labels(entries):
    return [entry[0] for entry in entries if entry is not None]


def _run(entries, label):
    for entry in entries:
        if entry is not None and entry[0] == label:
            entry[1]()
            return
    raise AssertionError(f"no entry {label!r} in {_labels(entries)}")


class _CapturesCase(WindowCase):
    def state(self, console="SFC", stem="Chrono Trigger", slot=1, mtime=100, thumbnail=True):
        directory = self.config.get_console_states_dir(console)
        directory.mkdir(parents=True, exist_ok=True)
        suffix = f".state{slot}" if slot else ".state"
        path = directory / f"{stem}{suffix}"
        path.write_bytes(b"state")
        os.utime(path, (mtime, mtime))
        if thumbnail:
            _png(directory / f"{stem}{suffix}.png")
        return path

    def screenshot(self, console="SFC", stem="Chrono Trigger", stamp="261201-100000", mtime=100):
        return _png(self.config.get_console_screenshots_dir(console) / f"{stem}-{stamp}.png", mtime)

    def page(self, scope):
        return self.win.capture_pages[scope]

    def menu_of(self, tile):
        with mock.patch.object(captures_module, "show_menu") as shown:
            tile.emit("clicked")
        return shown.call_args[0][1]


@needs_display
class TheStatesPageTests(_CapturesCase):
    def test_an_empty_page_says_how_to_make_one(self):
        page = self.page(SAVE_STATES_ID)
        page.refresh()
        self.assertEqual(page.stack.get_visible_child_name(), "empty")
        self.assertEqual(page.empty.get_title(), self.said("captures.states.empty.title"))
        self.assertIn("F2", page.empty.get_description())
        self.assertEqual(page.count(), 0)

    def test_states_are_grouped_by_game_the_newest_first(self):
        self.state(stem="Chrono Trigger", slot=1, mtime=100)
        self.state(stem="Chrono Trigger", slot=0, mtime=150, thumbnail=False)
        self.state(console="FC", stem="Metroid", slot=2, mtime=300)
        self.state(console="FC", stem="Gone", slot=1, mtime=50)
        page = self.page(SAVE_STATES_ID)
        page.refresh()
        self.assertEqual(page.stack.get_visible_child_name(), "list")
        self.assertEqual([g.title for g in page.shown], ["Metroid", "Chrono Trigger", "Gone"])
        self.assertEqual(page.count(), 4)
        self.assertEqual(len(page.tiles), 4)
        self.assertEqual(page.tiles[1].title, self.said("details.states.slot", slot=0))

    def test_the_search_narrows_by_title_and_says_when_nothing_matches(self):
        self.state()
        page = self.page(SAVE_STATES_ID)
        page.refresh()
        page.set_filter("chrono")
        self.assertEqual(page.count(), 1)
        page.set_filter("zelda")
        self.assertEqual(page.stack.get_visible_child_name(), "no-match")
        self.assertEqual(page.no_match.get_title(), self.said("search.empty.title", query="zelda"))

    def test_a_click_opens_the_menu_and_play_starts_the_game_in_that_slot(self):
        self.state(slot=3)
        page = self.page(SAVE_STATES_ID)
        page.refresh()
        entries = self.menu_of(page.tiles[0])
        self.assertEqual(
            _labels(entries),
            [self.said(k) for k in (
                "captures.play_from_here", "captures.details", "starting_points.make", "captures.reveal", "captures.delete",
            )],
        )
        # "Make starting point…" asks for a name (issue 1215).
        with mock.patch.object(self.win.starting_point_actions, "ask_create") as ask:
            _run(entries, self.said("starting_points.make"))
        ask.assert_called_once()
        self.assertEqual(ask.call_args.args[:2], (page.shown[0].rom, page.shown[0].items[0]))
        with mock.patch.object(self.win, "launch_rom_at_state") as launch:
            _run(entries, self.said("captures.play_from_here"))
        launch.assert_called_once_with(page.shown[0].rom, 3)
        with mock.patch.object(self.win, "open_game_details") as details:
            _run(entries, self.said("captures.details"))
        details.assert_called_once_with(page.shown[0].rom)
        with mock.patch.object(self.win, "_reveal_in_file_manager") as reveal:
            _run(entries, self.said("captures.reveal"))
        reveal.assert_called_once_with([page.shown[0].items[0].path])

    def test_a_game_not_in_the_library_cannot_be_played(self):
        self.state(stem="Gone")
        page = self.page(SAVE_STATES_ID)
        page.refresh()
        self.assertEqual(
            _labels(page.entries_for(page.shown[0], page.shown[0].items[0])),
            [self.said("captures.reveal"), self.said("captures.delete")],
        )

    def test_the_automatic_state_shows_while_play_would_resume_it(self):
        directory = self.config.get_console_states_dir("SFC")
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "Chrono Trigger.state.auto").write_bytes(b"auto")
        page = self.page(SAVE_STATES_ID)
        page.refresh()
        self.assertEqual(page.groups, [])
        self.config.set_auto_resume(True)
        page.refresh()
        state = page.shown[0].items[0]
        self.assertEqual(page.tiles[0].title, self.said("details.states.auto"))
        with mock.patch.object(self.win.game, "launch") as launch:
            self.win.capture_actions.play_state(page.shown[0].rom, state)
        launch.assert_called_once_with(page.shown[0].rom)


@needs_display
class TheScreenshotsPageTests(_CapturesCase):
    def test_an_empty_page_names_the_screenshot_key(self):
        page = self.page(SCREENSHOTS_ID)
        page.refresh()
        self.assertEqual(page.empty.get_title(), self.said("captures.screenshots.empty.title"))
        self.assertIn("F8", page.empty.get_description())

    def test_screenshots_and_their_menu(self):
        shot = self.screenshot()
        page = self.page(SCREENSHOTS_ID)
        page.refresh()
        self.assertEqual(page.count(), 1)
        entries = self.menu_of(page.tiles[0])
        self.assertEqual(
            _labels(entries),
            [self.said(k) for k in ("captures.open", "captures.copy", "captures.details", "captures.reveal", "captures.delete")],
        )
        with mock.patch.object(self.win, "open_file") as open_file:
            _run(entries, self.said("captures.open"))
        open_file.assert_called_once_with(shot)
        _run(entries, self.said("captures.copy"))
        self.assertIn(self.said("captures.copied"), self.toasts)

    def test_a_tile_image_fits_the_tile(self):
        texture = captures_module.thumbnail_texture(_png(self.tmp / "big.png"))
        self.assertLessEqual(texture.get_width(), captures_module.TILE_WIDTH)
        self.assertIsNone(captures_module.thumbnail_texture(None))

    def test_a_tile_that_will_not_decode_has_no_image(self):
        broken = self.tmp / "broken.png"
        broken.write_bytes(b"not a png")
        self.assertIsNone(captures_module.thumbnail_texture(broken))

    def test_a_thumbnail_is_decoded_once_and_the_cache_has_a_ceiling(self):
        first = _png(self.tmp / "one.png")
        second = _png(self.tmp / "two.png")
        texture = captures_module.thumbnail_texture(first)
        self.assertIs(captures_module.thumbnail_texture(first), texture)
        with mock.patch.object(captures_module, "TEXTURE_CACHE_SIZE", 1):
            captures_module.thumbnail_texture(second)
            self.assertNotIn((str(first), first.stat().st_mtime), captures_module._TEXTURES)
        self.assertIsNone(captures_module.thumbnail_texture(self.tmp / "gone.png"))

    def test_a_refresh_with_nothing_new_keeps_the_page_as_it_is(self):
        self.screenshot()
        page = self.page(SCREENSHOTS_ID)
        self.assertTrue(page.refresh())
        tile = page.tiles[0]
        self.assertFalse(page.refresh())
        page.set_filter("")
        self.assertIs(page.tiles[0], tile)
        self.assertTrue(page.refresh(force=True))
        self.assertIsNot(page.tiles[0], tile)
        self.screenshot(stamp="261202-100000", mtime=200)
        self.assertTrue(page.refresh())
        self.assertEqual(page.count(), 2)

    def test_opening_the_page_clears_its_search(self):
        self.screenshot()
        page = self.page(SCREENSHOTS_ID)
        page.refresh()
        page.set_filter("nothing like it")
        self.assertEqual(page.stack.get_visible_child_name(), "no-match")
        page.show()
        self.assertEqual(page.query, "")
        self.assertEqual(page.stack.get_visible_child_name(), "list")

    def test_an_image_that_will_not_read_is_not_copied(self):
        self.assertFalse(self.win.capture_actions.copy_image(self.tmp / "missing.png"))
        self.assertIn(self.said("captures.copy_failed"), self.toasts)


@needs_display
class TheMenuGesturesTests(_CapturesCase):
    def _tile(self):
        self.screenshot()
        page = self.page(SCREENSHOTS_ID)
        page.refresh()
        return page.tiles[0]

    def _controller(self, tile, kind):
        controllers = tile.observe_controllers()
        for index in range(controllers.get_n_items()):
            controller = controllers.get_item(index)
            if isinstance(controller, kind) and not (
                kind is Gtk.GestureClick and controller.get_button() != Gdk.BUTTON_SECONDARY
            ):
                return controller
        raise AssertionError(f"no {kind.__name__} on the tile")

    def test_right_click_long_press_and_the_menu_key_open_the_menu(self):
        tile = self._tile()
        with mock.patch.object(captures_module, "show_menu") as shown:
            self._controller(tile, Gtk.GestureClick).emit("released", 1, 3.0, 4.0)
            self._controller(tile, Gtk.GestureLongPress).emit("pressed", 5.0, 6.0)
            keys = self._controller(tile, Gtk.EventControllerKey)
            self.assertTrue(keys.emit("key-pressed", Gdk.KEY_Menu, 0, 0))
            self.assertTrue(keys.emit("key-pressed", Gdk.KEY_F10, 0, Gdk.ModifierType.SHIFT_MASK))
            self.assertFalse(keys.emit("key-pressed", Gdk.KEY_F10, 0, 0))
        self.assertEqual(shown.call_count, 4)
        self.assertEqual(shown.call_args_list[0][0][2:], (3.0, 4.0))

    def test_show_menu_points_under_the_widget_or_at_the_pointer(self):
        tile = self._tile()
        with mock.patch.object(captures_module, "present_context_popover") as present:
            popover = show_menu(tile, [("Open", lambda: None, None)])
            at_pointer = show_menu(tile, [("Open", lambda: None, None)], 2, 3)
        self.assertEqual(present.call_count, 2)
        self.assertIs(popover.get_parent(), tile)
        _ok, rect = at_pointer.get_pointing_to()
        self.assertEqual((rect.x, rect.y, rect.width, rect.height), (2, 3, 1, 1))
        popover.unparent()
        at_pointer.unparent()


@needs_display
class TheDeleteTests(_CapturesCase):
    def test_delete_asks_then_trashes_the_state_and_refreshes(self):
        path = self.state()
        rom = self.rom()
        state = save_states.list_states(self.config.get_console_states_dir("SFC"), rom["path"])[0]
        done = mock.Mock()
        with self.caught_dialog() as caught:
            self.win.capture_actions.confirm_delete(KIND_STATES, state, rom, done)
        dialog = caught[0]
        self.assertEqual(dialog.get_heading(), self.said("captures.delete.state.heading"))
        dialog.emit("response", "cancel")
        self.assertTrue(path.exists())
        trashed = []
        with mock.patch.object(captures_module.file_trash, "move_to_trash", side_effect=lambda p: trashed.append(p.name) or p.unlink() or True), \
                mock.patch.object(self.win, "on_captures_changed") as changed:
            dialog.emit("response", "delete")
        self.assertEqual(trashed, ["Chrono Trigger.state1", "Chrono Trigger.state1.png"])
        changed.assert_called_once_with(rom)
        done.assert_called_once()

    def test_a_screenshot_that_will_not_go_says_so(self):
        shot_path = self.screenshot()
        page = self.page(SCREENSHOTS_ID)
        page.refresh()
        group = page.shown[0]
        with self.caught_dialog() as caught:
            _run(page.entries_for(group, group.items[0]), self.said("captures.delete"))
        self.assertEqual(caught[0].get_heading(), self.said("captures.delete.screenshot.heading"))
        with mock.patch.object(captures_module.file_trash, "move_to_trash", return_value=False):
            self.assertFalse(self.win.capture_actions.delete(KIND_SCREENSHOTS, group.items[0], group.rom))
        self.assertIn(self.said("captures.delete_failed", name=shot_path.name), self.toasts)

    def test_a_deleted_screenshot_leaves_the_page(self):
        self.screenshot()
        self.win.sidebar.sync_capture_rows()
        self.win.sidebar.select(SCREENSHOTS_ID)
        page = self.page(SCREENSHOTS_ID)
        group = page.shown[0]
        with mock.patch.object(captures_module.file_trash, "move_to_trash", side_effect=lambda p: p.unlink() or True):
            self.assertTrue(self.win.capture_actions.delete(KIND_SCREENSHOTS, group.items[0], group.rom))
        self.assertEqual(page.stack.get_visible_child_name(), "empty")


@needs_display
class TheHotkeyTests(_CapturesCase):
    def test_the_default_key_and_the_consoles_own(self):
        self.assertEqual(hotkey_label(self.config, KIND_STATES), "F2")
        profile = self.config.get_input_profile("SFC")
        bindings = profile["devices"]["keyboard"]["bindings"]
        bindings["screenshot"] = "f12"
        bindings["enable_hotkey"] = "rshift"
        self.config.save_input_profile("SFC", profile)
        self.assertEqual(hotkey_label(self.config, KIND_SCREENSHOTS, "SFC"), "Right Shift + F12")

    def test_a_profile_that_cannot_be_read_falls_back_to_the_default(self):
        config = mock.Mock()
        config.get_input_profile.return_value = {"devices": {}}
        self.assertEqual(hotkey_label(config, KIND_SCREENSHOTS, "SFC"), "F8")

    def test_state_titles(self):
        t = self.win.t
        self.assertEqual(state_title(t, save_states.SaveState("/x", 4, 0)), t("details.states.slot", slot=4))
        self.assertEqual(state_title(t, save_states.SaveState("/x", save_states.AUTO_SLOT, 0)), t("details.states.auto"))


@needs_display
class TheSidebarRowsTests(_CapturesCase):
    def _ids(self):
        ids = []
        row = self.win.console_list.get_first_child()
        while row is not None:
            ids.append(getattr(row, "id", None))
            row = row.get_next_sibling()
        return ids

    def test_no_row_until_there_is_something(self):
        self.assertNotIn(SAVE_STATES_ID, self._ids())
        self.assertNotIn(SCREENSHOTS_ID, self._ids())

    def test_the_rows_come_after_favorites_in_order(self):
        self.win.playlist_manager.set_favorites([self.rom()["path"]], True)
        self.win.sidebar.sync_favorites_row()
        self.screenshot()
        self.win.sidebar.sync_capture_rows()
        self.state()
        self.win.sidebar.sync_capture_rows()
        ids = self._ids()
        at = ids.index(FAVORITES_ID)
        self.assertEqual(ids[at + 1:at + 3], [SAVE_STATES_ID, SCREENSHOTS_ID])
        self.assertEqual(self.win.sidebar.label_for(SAVE_STATES_ID), self.said("sidebar.states"))
        self.assertEqual(self.win.sidebar.label_for(SCREENSHOTS_ID), self.said("sidebar.screenshots"))
        self.assertIsNone(self.win.sidebar.tooltip_for(SAVE_STATES_ID))

    def test_a_row_stays_while_the_user_is_on_its_page(self):
        path = self.state()
        self.win.sidebar.sync_capture_rows()
        self.win.sidebar.select(SAVE_STATES_ID)
        path.unlink()
        self.win.sidebar.sync_capture_rows()
        self.assertIn(SAVE_STATES_ID, self._ids())
        self.win.sidebar.select("SFC")
        self.pump()
        self.assertNotIn(SAVE_STATES_ID, self._ids())

    def test_the_rows_menu_opens_the_folder(self):
        self.screenshot()
        self.win.sidebar.sync_capture_rows()
        row = self.win.sidebar.find_row(SCREENSHOTS_ID)
        with mock.patch.object(self.win.sidebar, "_present") as present:
            self.win.sidebar._on_menu_button(row.menu_button, row, SCREENSHOTS_ID)
        popover = present.call_args[0][0]
        self.assertIsNotNone(popover)
        with mock.patch.object(self.win.sidebar, "_present"), \
                mock.patch("openemux.ui.console_sidebar.build_context_popover") as build:
            self.win.sidebar._show_menu(row, SCREENSHOTS_ID, 0, 0)
        (label, action, _icon), = build.call_args[0][0]
        self.assertEqual(label, self.said("context.open_folder"))
        with mock.patch.object(self.win, "_open_path_in_file_manager") as open_path:
            action()
        open_path.assert_called_once_with(self.config.get_screenshots_dir())

    def test_an_empty_library_gets_no_capture_row(self):
        self.screenshot()
        while child := self.win.console_list.get_first_child():
            self.win.console_list.remove(child)
        self.win.sidebar.sync_capture_rows()
        self.assertEqual(self._ids(), [])

    def test_big_picture_lists_games_only(self):
        self.screenshot()
        self.win.sidebar.sync_capture_rows()
        from openemux.ui.bigpicture.shell import BigPictureShell

        scopes = BigPictureShell.library_scopes(mock.Mock(win=self.win))
        self.assertNotIn(SCREENSHOTS_ID, scopes)
        self.assertIn("SFC", scopes)


@needs_display
class TheWindowTests(_CapturesCase):
    def test_selecting_a_page_shows_it_with_its_count_and_hides_the_layout_menu(self):
        self.state(slot=1)
        self.state(slot=2)
        self.win.sidebar.sync_capture_rows()
        self.win.sidebar.select(SAVE_STATES_ID)
        self.assertEqual(self.win.content_stack.get_visible_child_name(), SAVE_STATES_ID)
        self.assertEqual(self.win.window_title.get_title(), self.said("sidebar.states"))
        self.assertEqual(self.win.window_title.get_subtitle(), self.said("header.subtitle.states", count=2))
        self.assertFalse(self.win.view_mode_button.get_visible())
        self.assertEqual(
            self.win.search_entry.get_placeholder_text(),
            self.said("search.placeholder.scope", scope=self.said("sidebar.states")),
        )
        self.win.sidebar.select("SFC")
        self.assertTrue(self.win.view_mode_button.get_visible())

    def test_one_screenshot_and_the_search(self):
        self.screenshot()
        self.win.sidebar.sync_capture_rows()
        self.win.sidebar.select(SCREENSHOTS_ID)
        self.assertEqual(self.win.window_title.get_subtitle(), self.said("header.subtitle.screenshots.one"))
        self.win.search_entry.set_text("metroid")
        self.pump_until(lambda: self.page(SCREENSHOTS_ID).count() == 0)
        self.assertEqual(self.page(SCREENSHOTS_ID).count(), 0)
        self.assertEqual(self.win.window_title.get_subtitle(), "")

    def test_a_rescan_keeps_the_page(self):
        self.screenshot()
        self.win.sidebar.sync_capture_rows()
        self.win.sidebar.select(SCREENSHOTS_ID)
        self.win.refresh_library()
        self.assertEqual(self.win.content_stack.get_visible_child_name(), SCREENSHOTS_ID)
        self.win.refresh_library(force=True)
        self.assertEqual(self.win.current_console, SCREENSHOTS_ID)
        self.assertIs(self.win.content_stack.get_child_by_name(SCREENSHOTS_ID), self.page(SCREENSHOTS_ID).widget)

    def test_a_game_that_ends_or_the_window_coming_back_refreshes_the_page(self):
        self.win.sidebar.select("SFC")
        self.screenshot()
        self.win.on_game_ended(self.rom())
        self.assertIsNotNone(self.win.sidebar.find_row(SCREENSHOTS_ID))
        self.win.sidebar.select(SCREENSHOTS_ID)
        self.screenshot(stamp="261202-100000", mtime=200)
        with mock.patch.object(self.win, "is_active", return_value=True):
            self.win._on_active_changed()
        self.assertEqual(self.page(SCREENSHOTS_ID).count(), 2)
        with mock.patch.object(self.win, "is_active", return_value=False), \
                mock.patch.object(self.win, "_refresh_captures") as refresh:
            self.win._on_active_changed()
        refresh.assert_not_called()

    def test_a_change_reaches_the_cards_and_the_open_details(self):
        rom = self.rom()
        grid = mock.Mock()
        details = mock.Mock()
        self.win.game_details = details
        with mock.patch.object(self.win.pages, "grids", return_value=[grid]):
            self.win.on_captures_changed(rom)
        grid.refresh_rom_play_state.assert_called_once_with(rom)
        details.refresh_captures.assert_called_once()
        self.win.game_details = None
        self.win.on_captures_changed()

    def test_roms_for_a_console(self):
        self.assertEqual(len(self.win.roms_for_console("SFC")), 2)
        self.win._initial_roms.pop("FC", None)
        self.assertEqual(len(self.win.roms_for_console("FC")), 1)
        self.assertEqual(self.win.roms_for_console("GBA"), [])


@needs_display
class TheFileManagerTests(_CapturesCase):
    def test_several_files_are_selected_at_once(self):
        first, second = self.screenshot(), self.screenshot(stamp="261202-100000")
        connection = mock.Mock()
        with mock.patch.object(window_module, "IS_WINDOWS", False), \
                mock.patch.object(window_module.Gio, "bus_get_sync", return_value=connection):
            self.win._reveal_in_file_manager([first, self.tmp / "gone.png", second])
        uris = connection.call_sync.call_args[0][4].unpack()[0]
        self.assertEqual(uris, [first.as_uri(), second.as_uri()])

    def test_nothing_left_to_show_says_so(self):
        self.win._reveal_in_file_manager([self.tmp / "gone.png"])
        self.assertIn(self.said("context.reveal.missing", name="gone.png"), self.toasts)
        self.win._reveal_in_file_manager([])
        self.assertIn(self.said("context.reveal.missing", name=""), self.toasts)

    def test_open_file_on_linux(self):
        shot = self.screenshot()
        with mock.patch.object(window_module, "IS_WINDOWS", False), \
                mock.patch.object(window_module.Gio.AppInfo, "launch_default_for_uri") as launch:
            self.assertTrue(self.win.open_file(shot))
        launch.assert_called_once_with(shot.as_uri(), None)
        with mock.patch.object(window_module, "IS_WINDOWS", False), \
                mock.patch.object(window_module.Gio.AppInfo, "launch_default_for_uri", side_effect=GLib.Error("none")), \
                mock.patch.object(window_module.subprocess, "Popen") as popen:
            self.assertTrue(self.win.open_file(shot))
        self.assertEqual(popen.call_args[0][0], ["xdg-open", str(shot)])
        with mock.patch.object(window_module, "IS_WINDOWS", False), \
                mock.patch.object(window_module.Gio.AppInfo, "launch_default_for_uri", side_effect=GLib.Error("none")), \
                mock.patch.object(window_module.subprocess, "Popen", side_effect=OSError("no xdg-open")):
            self.assertFalse(self.win.open_file(shot))
        self.assertTrue(self.toasts)

    def test_open_file_on_windows_and_macos(self):
        shot = self.screenshot()
        with mock.patch.object(window_module, "IS_WINDOWS", True), \
                mock.patch.object(window_module.os, "startfile", create=True) as startfile:
            self.assertTrue(self.win.open_file(shot))
        startfile.assert_called_once_with(Path(shot))
        with mock.patch.object(window_module, "IS_WINDOWS", False), \
                mock.patch.object(window_module, "IS_MACOS", True), \
                mock.patch.object(window_module.subprocess, "Popen") as popen:
            self.assertTrue(self.win.open_file(shot))
        self.assertEqual(popen.call_args[0][0], ["open", str(shot)])


if __name__ == "__main__":
    unittest.main()
