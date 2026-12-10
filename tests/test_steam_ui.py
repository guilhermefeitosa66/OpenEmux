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

    from openemux.core import steamgriddb as sgdb
    from openemux.ui import console_sidebar as sidebar_module
    from openemux.ui import game_details_artwork as art_module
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


def _image(path, width=40, height=20, alpha=False, colour=0x3584E4FF):
    """A flat block of colour, written where a kept Steam image goes."""
    from gi.repository import GdkPixbuf

    path.parent.mkdir(parents=True, exist_ok=True)
    pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, alpha, 8, width, height)
    pixbuf.fill(colour)
    pixbuf.savev(str(path), "png", [], [])
    return path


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


@needs_display
@steam_linux_only
class SteamPreviewTests(details_base._DetailsCase):
    """The Artwork tab shows what the game keeps for Steam, read-only (issue 1298)."""

    def setUp(self):
        super().setUp()
        make_steam(self)
        self.folder = sgdb.cache_dir(self.win.roms_path, self.rom["console"])

    def keep(self, *slots, **kwargs):
        return {slot: _image(self.folder / f"{self.rom['name']}_{slot}.png", **kwargs) for slot in slots}

    def shown(self, dialog):
        """The Steam images on show, by slot (the banner's place by what it shows)."""
        slots = {slot for slot, picture in dialog.steam_thumbs.items() if picture.get_visible()}
        if dialog.steam_banner.get_visible():
            slots.add(dialog.steam_banner_slot)
        return slots

    def loaded(self, dialog, *slots):
        pictures = [dialog.steam_thumbs.get(s, dialog.steam_banner) for s in slots]
        self.pump_until(lambda: all(p.get_paintable() is not None for p in pictures))

    def test_nothing_kept_shows_the_row_alone_under_the_title(self):
        dialog = self.dialog(tab="artwork")
        self.assertFalse(dialog.steam_preview_group.get_visible())
        self.assertEqual(dialog.steam_group.get_title(), self.said("steam.menu"))
        self.assertEqual(self.shown(dialog), set())

    def test_the_banner_carries_the_logo_then_the_wide_capsule_and_the_icon(self):
        self.keep("hero", "logo", "wide", "icon")
        dialog = self.dialog(tab="artwork")
        self.assertTrue(dialog.steam_preview_group.get_visible())
        self.assertEqual(dialog.steam_preview_group.get_title(), self.said("steam.menu"))
        # The title moves to the preview: the row's group goes without.
        self.assertFalse(dialog.steam_group.get_title())
        # The logo is on the banner, not beside it.
        self.assertEqual(self.shown(dialog), {"hero", "wide", "icon"})
        self.loaded(dialog, "hero", "wide", "icon")
        self.assertEqual(self.shown(dialog), {"hero", "wide", "icon"})
        self.assertNotIn("logo", dialog.steam_thumbs)
        self.assertEqual(dialog.steam_banner.get_tooltip_text(), self.said("steam.art.slot.hero"))
        self.assertEqual(dialog.steam_thumbs["icon"].get_tooltip_text(), self.said("steam.art.slot.icon"))

    def test_a_kept_portrait_shows_and_a_logo_with_no_banner_takes_its_place(self):
        self.keep("portrait", "logo")
        dialog = self.dialog(tab="artwork")
        self.loaded(dialog, "portrait", "logo")
        self.assertEqual(self.shown(dialog), {"portrait", "logo"})
        self.assertEqual(dialog.steam_banner.get_tooltip_text(), self.said("steam.art.slot.logo"))
        # A banner kept later puts its name back, and the logo alone is not
        # left on show under it while the new banner decodes.
        self.keep("hero")
        self.win.steam.artwork_saved(self.rom)
        self.assertEqual(dialog.steam_banner.get_tooltip_text(), self.said("steam.art.slot.hero"))
        self.assertIsNone(dialog.steam_banner.get_paintable())
        self.assertIsNone(dialog.steam_thumbs["portrait"].get_paintable())
        self.loaded(dialog, "hero", "portrait")

    def test_the_row_under_the_banner_fits_its_width(self):
        widths = sum(width for width, _height in art_module.STEAM_THUMB_SIZES.values())
        spacing = 12 * (len(art_module.STEAM_THUMB_SIZES) - 1)
        self.assertLessEqual(widths + spacing, art_module.STEAM_BANNER_SIZE[0])

    def test_a_banner_that_cannot_be_read_leaves_the_logo_alone_in_its_place(self):
        self.keep("hero", "logo")
        (self.folder / f"{self.rom['name']}_hero.png").write_bytes(b"not an image")
        dialog = self.dialog(tab="artwork")
        self.pump_until(lambda: dialog.steam_banner_slot == "logo")
        self.loaded(dialog, "logo")
        self.assertEqual(self.shown(dialog), {"logo"})

    def test_saving_in_the_picker_shows_the_new_images_at_once(self):
        dialog = self.dialog(tab="artwork")
        self.assertIn(dialog._on_steam_art_saved, self.win.steam.art_listeners)
        self.keep("wide")
        # Another game's save leaves this one as it was.
        self.win.steam.artwork_saved({**self.rom, "path": "/elsewhere/other.sfc"})
        self.assertFalse(dialog.steam_preview_group.get_visible())
        self.win.steam.artwork_saved(self.rom)
        self.assertEqual(self.shown(dialog), {"wide"})
        self.loaded(dialog, "wide")
        dialog._closed = True
        with mock.patch.object(dialog, "_sync_steam_preview") as sync:
            dialog._on_steam_art_saved(self.rom)
        sync.assert_not_called()

    def test_closing_stops_listening(self):
        dialog = self.dialog(tab="artwork")
        dialog.emit("closed")
        self.assertNotIn(dialog._on_steam_art_saved, self.win.steam.art_listeners)
        # Gone already: nothing to take out a second time.
        dialog._forget_steam_flow()

    def test_an_image_that_cannot_be_read_shows_nothing(self):
        self.keep("hero", "wide")
        (self.folder / f"{self.rom['name']}_wide.png").write_bytes(b"not an image")
        (self.folder / f"{self.rom['name']}_hero.png").write_bytes(b"not an image")
        dialog = self.dialog(tab="artwork")
        self.pump_until(lambda: not dialog.steam_preview_group.get_visible())
        self.assertEqual(self.shown(dialog), set())
        self.assertEqual(dialog.steam_group.get_title(), self.said("steam.menu"))

    def test_a_late_or_stale_decode_paints_nothing(self):
        dialog = self.dialog(tab="artwork")
        texture = mock.Mock()
        self.assertFalse(dialog._show_steam_preview(dialog._steam_generation - 1, texture, "hero", {}))
        dialog._closed = True
        self.assertFalse(dialog._show_steam_preview(dialog._steam_generation, texture, "hero", {}))
        self.assertIsNone(dialog.steam_banner.get_paintable())


@needs_display
class SteamBannerTests(unittest.TestCase):
    """The banner with the logo over it (issue 1298), drawn on a worker."""

    def setUp(self):
        import tempfile
        from pathlib import Path

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)

    def test_the_logo_lands_on_the_banners_lower_left(self):
        hero = _image(self.dir / "hero.png", 1920, 620, colour=0x000000FF)
        logo = _image(self.dir / "logo.png", 400, 100, alpha=True, colour=0xFFFFFFFF)
        banner = art_module.compose_steam_banner(hero, logo)
        width, height = banner.get_width(), banner.get_height()
        # Decoded above the preview's size, for a HiDPI screen.
        self.assertGreater(width, art_module.STEAM_BANNER_SIZE[0])
        pixels, stride, channels = banner.get_pixels(), banner.get_rowstride(), banner.get_n_channels()

        def at(x, y):
            return pixels[y * stride + x * channels]

        # White inside the logo's box, black in the top right corner.
        self.assertEqual(at(int(width * 0.1), int(height * 0.8)), 255)
        self.assertEqual(at(width - 2, 1), 0)

    def test_the_decode_cache_keeps_its_own_banner(self):
        hero = _image(self.dir / "hero.png", 1920, 620, colour=0x000000FF)
        logo = _image(self.dir / "logo.png", 400, 100, alpha=True, colour=0xFFFFFFFF)
        first = art_module.compose_steam_banner(hero, None)
        art_module.compose_steam_banner(hero, logo)
        self.assertEqual(art_module.compose_steam_banner(hero, None).get_pixels(), first.get_pixels())

    def test_no_banner_or_an_unreadable_one_gives_none_and_a_bad_logo_a_bare_banner(self):
        self.assertIsNone(art_module.compose_steam_banner(None, None))
        bad = self.dir / "bad.png"
        bad.write_bytes(b"not an image")
        self.assertIsNone(art_module.compose_steam_banner(bad, None))
        hero = _image(self.dir / "hero.png", 1920, 620, colour=0x000000FF)
        self.assertIsNotNone(art_module.compose_steam_banner(hero, bad))

    def test_a_texture_or_none(self):
        self.assertIsNone(art_module._texture(None))
        with mock.patch.object(art_module.Gdk.Texture, "new_for_pixbuf", side_effect=art_module.GLib.Error("bad")):
            self.assertIsNone(art_module._texture(mock.Mock()))


if __name__ == "__main__":
    unittest.main()
