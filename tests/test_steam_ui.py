"""Where "Add to Steam" shows up: the menus, Settings, Big Picture, Game details (issue 1164).

Each case gets a Steam folder of its own under the throwaway home; nothing
is ever written to Steam here, the flow's actions are recorded instead.
"""

import unittest
from unittest import mock

from tests import test_bigpicture_details as bp_base
from tests import test_console_sidebar as sidebar_base
from tests import test_game_details as details_base
from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.platform_marks import linux_only
from tests.window_harness import WindowCase

if HAVE_DISPLAY:
    from gi.repository import Gtk

    from openemux.ui import console_sidebar as sidebar_module
    from openemux.ui import preferences as prefs_module
    from openemux.ui.context_menu import SEPARATOR, Submenu
    from openemux.ui.preferences import OpenEmuxPreferences
    from openemux.ui.rom_context import RomContextMenuServices

FAKE_KEY = "test-key-not-real"

steam_linux_only = linux_only(
    "Add to Steam (steam_shortcuts.SUPPORTED): elsewhere there is no Steam to find or close, "
    "so the entries and the group are never built"
)


def make_steam(case, accounts=("42",)):
    """A Steam folder in the case's throwaway home, with these accounts."""
    root = case.home.steam_home / ".local" / "share" / "Steam"
    for account in accounts:
        (root / "userdata" / account / "config").mkdir(parents=True, exist_ok=True)
    return root


def _labels(entries):
    return [e.label if isinstance(e, Submenu) else e[0] for e in entries if e is not SEPARATOR]


@needs_display
class RomMenuTests(WindowCase):
    def submenu(self, rom):
        entries = RomContextMenuServices(self.win).build_submenus(rom)
        found = [e for e in entries if isinstance(e, Submenu) and e.label == self.said("steam.menu")]
        return found[0] if found else None

    def test_no_steam_no_submenu(self):
        self.assertIsNone(self.submenu(self.rom()))
        make_steam(self)
        self.assertIsNone(RomContextMenuServices(self.win)._steam_submenu({"console": "SFC"}))

    @steam_linux_only
    def test_one_game_adds_then_removes_and_opens_the_picker(self):
        make_steam(self)
        rom = self.rom()
        submenu = self.submenu(rom)
        self.assertEqual(_labels(submenu.entries), [self.said("steam.menu.add"), self.said("steam.menu.artwork")])
        with mock.patch.object(self.win.steam, "toggle_roms") as toggle, \
                mock.patch.object(self.win.steam, "open_artwork") as artwork:
            submenu.entries[0][1]()
            submenu.entries[1][1]()
        toggle.assert_called_once_with([rom])
        artwork.assert_called_once_with(rom)
        self.win.steam.store.set_owned({rom["path"]: 1})
        self.assertEqual(self.submenu(rom).entries[0][0], self.said("steam.menu.remove"))

    @steam_linux_only
    def test_a_selection_acts_on_every_game(self):
        make_steam(self)
        roms = [self.rom(), self.rom(index=1)]
        self.win._selected_roms = roms
        submenu = self.submenu(roms[0])
        self.assertEqual(_labels(submenu.entries), [self.said("steam.menu.add_many", count=2)])
        self.win.steam.store.set_owned({r["path"]: i + 1 for i, r in enumerate(roms)})
        self.assertEqual(self.submenu(roms[0]).entries[0][0], self.said("steam.menu.remove_many", count=2))


@needs_display
@steam_linux_only
class SidebarMenuTests(sidebar_base._SidebarCase):
    def entries(self, console="SFC"):
        caught = []
        with mock.patch.object(
            sidebar_module, "build_context_popover", lambda entries: caught.append(entries) or Gtk.Popover()
        ), mock.patch.object(sidebar_module, "present_context_popover"):
            self.sidebar._show_menu(self.sidebar.find_row(console), console, 0, 0)
        return caught[-1]

    def steam_entry(self, entries):
        for entry in entries:
            if entry is not SEPARATOR and not isinstance(entry, Submenu) and "Steam" in entry[0]:
                return entry
        return None

    def test_a_console_adds_all_its_games(self):
        self.assertIsNone(self.steam_entry(self.entries()))
        make_steam(self)
        entry = self.steam_entry(self.entries())
        self.assertEqual(entry[0], self.said("steam.menu.add_many", count=2))
        with mock.patch.object(self.win.steam, "add_roms") as add:
            entry[1]()
        self.assertEqual(len(add.call_args[0][0]), 2)

    def test_a_collection_adds_its_games(self):
        make_steam(self)
        slug = self.win.collection_manager.create("Couch")
        self.win.collection_manager.add(slug, [self.rom()["path"]])
        self.win.sidebar.rebuild(self.win.visible_consoles)
        scope = f"col:{slug}"
        entry = self.steam_entry(self.entries(scope))
        self.assertEqual(entry[0], self.said("steam.menu.add"))
        empty = self.win.collection_manager.create("Empty")
        self.win.sidebar.rebuild(self.win.visible_consoles)
        self.assertIsNone(self.steam_entry(self.entries(f"col:{empty}")))


@needs_display
@steam_linux_only
class PreferencesTests(WindowCase):
    def prefs(self):
        dialog = OpenEmuxPreferences(self.win)
        dialog.ensure_all_pages()
        self.shown = []
        dialog._toast = lambda text, timeout=3: self.shown.append(text)
        return dialog

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(prefs_module, "_steam_worker", lambda target: target())
        patcher.start()
        self.addCleanup(patcher.stop)
        idle = mock.patch.object(prefs_module.GLib, "idle_add", lambda cb, *args: cb(*args))
        idle.start()
        self.addCleanup(idle.stop)

    def test_without_steam_the_group_says_so(self):
        prefs = self.prefs()
        self.assertEqual(len(prefs._steam_rows), 1)
        self.assertEqual(prefs._steam_rows[0].get_title(), self.said("settings.steam.not_found"))

    def test_with_two_accounts_a_dropdown_picks_one(self):
        make_steam(self, ("42", "77"))
        prefs = self.prefs()
        prefs._steam_account_row.set_selected(1)
        self.assertEqual(self.win.steam.target().account.id, "77")
        # Each account has its own shortcuts: the app row says what is true there.
        self.win.steam.store.set_owned({"openemux": 1})
        prefs._steam_account_row.set_selected(0)
        self.assertEqual(prefs._steam_app_row.get_title(), self.said("settings.steam.app.add"))
        prefs._steam_account_row.set_selected(1)
        self.assertEqual(prefs._steam_app_row.get_title(), self.said("settings.steam.app.remove"))

    def test_openemux_itself_and_the_update_are_buttons(self):
        make_steam(self)
        prefs = self.prefs()
        with mock.patch.object(self.win.steam, "add_app") as add_app, \
                mock.patch.object(self.win.steam, "update") as update:
            self._click_suffix(prefs._steam_app_row)
            self._click_suffix(prefs._steam_update_row)
        add_app.assert_called_once()
        update.assert_called_once()
        self.win.steam.store.set_owned({"openemux": 1})
        for listener in list(self.win.steam.listeners):
            listener()
        self.assertEqual(prefs._steam_app_row.get_title(), self.said("settings.steam.app.remove"))
        with mock.patch.object(self.win.steam, "remove_app") as remove_app:
            self._click_suffix(prefs._steam_app_row)
        remove_app.assert_called_once()
        self.assertIs(self.win.steam.toaster.__self__, prefs)
        prefs.emit("closed")
        self.assertNotIn(prefs._refresh_steam, self.win.steam.listeners)
        self.assertIsNone(self.win.steam.toaster)
        prefs._forget_steam_listener()

    def _click_suffix(self, row):
        for widget in _descendants(row):
            if isinstance(widget, Gtk.Button) and widget.get_label():
                widget.emit("clicked")
                return
        raise AssertionError("no button")

    def test_a_good_key_is_saved_a_wrong_one_refused(self):
        prefs = self.prefs()
        client = mock.Mock()
        with mock.patch.object(prefs_module.steamgriddb, "Client", return_value=client):
            prefs._sgdb_key_row.set_text(FAKE_KEY)
            prefs._on_sgdb_key_applied(prefs._sgdb_key_row)
            self.assertEqual(self.win.steam.keys.get(), FAKE_KEY)
            client.check_key.side_effect = prefs_module.steamgriddb.AuthError("no")
            prefs._sgdb_key_row.set_text("other")
            prefs._on_sgdb_key_applied(prefs._sgdb_key_row)
            client.check_key.side_effect = prefs_module.steamgriddb.Unavailable("no")
            prefs._on_sgdb_key_applied(prefs._sgdb_key_row)
        self.assertEqual(self.win.steam.keys.get(), FAKE_KEY)
        self.assertEqual(self.shown, [self.said("toast.steamgriddb.key_saved"),
                                      self.said("toast.steamgriddb.key_refused"),
                                      self.said("toast.steamgriddb.unreachable")])
        prefs._sgdb_key_row.set_text("")
        prefs._on_sgdb_key_applied(prefs._sgdb_key_row)
        self.assertEqual(self.win.steam.keys.get(), "")




@needs_display
class PreferencesWorkerTests(unittest.TestCase):
    def test_the_real_worker_runs_on_a_thread(self):
        with mock.patch.object(prefs_module, "Thread") as thread:
            prefs_module._steam_worker(lambda: None)
        thread.return_value.start.assert_called_once()


def _descendants(widget):
    child = widget.get_first_child()
    while child is not None:
        yield child
        yield from _descendants(child)
        child = child.get_next_sibling()


@needs_display
@steam_linux_only
class BigPictureTests(bp_base._DetailsCase):
    def test_the_row_adds_and_removes(self):
        detail = self.open()
        self.assertFalse(detail.steam_row.get_visible())
        make_steam(self)
        detail.load(self.game)
        self.assertTrue(detail.steam_row.get_visible())
        self.assertEqual(detail.steam_row.title_label.get_label(), self.said("steam.menu.add"))
        with mock.patch.object(self.win.steam, "add_roms") as add:
            detail._toggle_steam()
        add.assert_called_once_with([self.game])
        self.win.steam.store.set_owned({self.game["path"]: 1})
        for listener in list(self.win.steam.listeners):
            listener()
        self.assertEqual(detail.steam_row.title_label.get_label(), self.said("steam.menu.remove"))
        with mock.patch.object(self.win.steam, "remove_roms") as remove, \
                mock.patch.object(self.win.steam, "open_artwork") as artwork:
            detail._toggle_steam()
            detail._open_steam_artwork()
        remove.assert_called_once_with([self.game])
        artwork.assert_called_once_with(self.game)
        detail.rom = None
        detail._on_steam_changed()


@needs_display
@steam_linux_only
class GameDetailsTests(details_base._DetailsCase):
    def test_the_artwork_tab_opens_the_picker(self):
        self.assertFalse(hasattr(self.dialog(tab="artwork"), "steam_art_row"))
        make_steam(self)
        dialog = self.dialog(tab="artwork")
        with mock.patch.object(self.win.steam, "open_artwork") as artwork:
            dialog.steam_art_row.emit("activated")
        artwork.assert_called_once_with(self.rom)


if __name__ == "__main__":
    unittest.main()
