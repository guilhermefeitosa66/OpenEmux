"""Big Picture's Home and Collections tabs and their cards (issue 1534)."""

# Builds real windows through tests.window_harness (via BigPictureCase): CI runs this
# module in the windowed process, with the other window tests.

import unittest
from unittest import mock

from tests.bigpicture_harness import BigPictureCase
from tests.gtk_display import HAVE_DISPLAY, needs_display

if HAVE_DISPLAY:
    from gi.repository import GdkPixbuf, Gtk, Pango

    from openemux.ui import navigation
    from openemux.ui.bigpicture import home as home_module
    from openemux.ui.bigpicture import theme
    from openemux.ui.bigpicture.cards import ScopeCard, card_for, focused_card, games_label
    from openemux.ui.scopes import ALL_CONSOLES_ID, FAVORITES_ID, RECENT_ID


@needs_display
class TheHomePage(BigPictureCase):
    def play(self, *roms):
        for rom in roms:
            self.win.play_history.record_launch(rom["path"])
        self.win.refresh_library()
        self.pump()
        self.shell.home.refresh()
        self.pump()

    def test_nothing_played_yet_shows_the_line_and_the_consoles(self):
        home = self.shell.home
        self.show()
        self.assertIs(self.visible_page(), home)
        self.assertTrue(home.played.get_visible())
        self.assertFalse(home.tiles_scroller.get_visible())
        self.assertTrue(home.nothing_played.get_visible())
        self.assertEqual(home.nothing_played.get_label(), self.said("big_picture.home.nothing_played"))
        self.assertIsNone(home.see_all)
        self.assertTrue(home.consoles.get_visible())
        self.assertFalse(home.empty.get_visible())
        # The cards: All games first, then the consoles, never a collection.
        ids = [card.scope_id for card in home.cards]
        self.assertEqual(ids[0], ALL_CONSOLES_ID)
        self.assertIn("SFC", ids)
        self.assertNotIn(FAVORITES_ID, ids)
        self.assertNotIn(RECENT_ID, ids)
        self.assertTrue(all(card.has_css_class("bp-vertical") for card in home.cards))
        sfc = next(card for card in home.cards if card.scope_id == "SFC")
        self.assertTrue(sfc.has_css_class("bp-shelf-sfc"))
        self.assertEqual(sfc.eyebrow_label.get_label(), "SNES")
        self.assertEqual(sfc.count_label.get_label(), self.said("header.subtitle.games", count=2))
        self.assertEqual(home.cards[0].name_label.get_label(), self.said("big_picture.shelf.all_games"))
        # The focus: the first card, with nothing played.
        self.assertTrue(home.focus_default())
        self.assertIs(self.focus_widget(), home.cards[0])
        glyphs = self.win.navigation.glyphs()
        hints = home.hints(dict(glyphs, consoles="LB/RB", search="View"), self.win.t)
        self.assertEqual(hints[1], (glyphs["favorite"], self.said("big_picture.hints.order")))

    def test_the_played_games_newest_first_then_see_all(self):
        home = self.shell.home
        first, second = self.rom("SFC"), self.rom("FC")
        self.play(first, second)
        self.show()
        self.assertTrue(home.tiles_scroller.get_visible())
        self.assertFalse(home.nothing_played.get_visible())
        self.assertEqual([tile.rom["path"] for tile in home.tiles], [second["path"], first["path"]])
        tile = home.tiles[0]
        self.assertEqual(tile.title_label.get_label(), second["name"])
        self.assertTrue(tile.caption.get_label())
        self.assertIs(home.tiles_box.get_last_child(), home.see_all)
        self.assertTrue(home.focus_default())
        self.assertIs(self.focus_widget(), tile)
        self.assertEqual(self.win.navigation.current_context(), navigation.CTX_BP_HOME)
        hints = home.hints(self.win.navigation.glyphs() | {"consoles": "LB/RB", "search": "View"}, self.win.t)
        self.assertEqual(hints[0][1], self.said("big_picture.hints.continue"))
        self.assertEqual(hints[2][1], self.said("big_picture.hints.details"))
        # See all opens the recent list over Home.
        home.see_all.emit("clicked")
        self.pump()
        self.assertIs(self.visible_page(), self.shell._recent)
        self.assertEqual(self.shell.tab, "home")

    def test_eight_tiles_at_most(self):
        home = self.shell.home
        roms = [{"path": f"/games/{index}.sfc", "name": f"Game {index}", "console": "SFC"} for index in range(12)]
        with mock.patch.object(self.win.pages, "recent_entries", return_value=roms):
            home.refresh()
        self.assertEqual(len(home.tiles), home_module.MAX_TILES)
        self.assertEqual(home.tiles[-1].rom["name"], "Game 7")

    def test_back_on_home_the_focus_returns_where_it_was(self):
        home = self.shell.home
        for console in ("SFC", "FC"):
            self.play(self.rom(console))
        self.show()
        second = home.tiles[1]
        path = second.rom.get("path")
        second.grab_focus()
        self.shell.open_details(second.rom)
        self.pump()
        self.assertTrue(self.shell.handle_back())
        self.pump()
        # The tiles were rebuilt: the new one for the same game has the focus.
        self.assertIsNot(home.tiles[1], second)
        self.assertEqual(self.focus_widget().rom.get("path"), path)
        # "See all", and a console card, come back the same way.
        home.see_all.grab_focus()
        self.shell.open_recent()
        self.pump()
        self.assertTrue(self.shell.handle_back())
        self.pump()
        self.assertIs(self.focus_widget(), home.see_all)
        card = home.cards[2]
        scope = card.scope_id
        card.grab_focus()
        home.remember_focus()
        home.refresh()
        self.assertTrue(home.focus_default())
        self.assertEqual(self.focus_widget().scope_id, scope)
        # Nothing of Home focused: nothing to come back to.
        self.shell.tab_bar.focus_current()
        home.remember_focus()
        self.assertIsNone(home._return_to)
        # A game gone meanwhile: the first tile, as on a fresh Home.
        home._return_to = ("tile", "/gone.sfc")
        self.assertTrue(home.focus_default())
        self.assertIs(self.focus_widget(), home.tiles[0])
        # A tab switch starts Home over at its first item.
        home._return_to = ("see_all", None)
        self.shell.switch_tab("home")
        self.assertIsNone(home._return_to)

    def test_a_continues_x_stars_y_shows_the_details(self):
        home = self.shell.home
        rom = self.rom("SFC")
        self.play(rom)
        self.show()
        home.tiles[0].grab_focus()
        with mock.patch.object(self.win, "on_launch_game") as launch:
            home.tiles[0].emit("clicked")
        launch.assert_called_once_with(home.tiles[0].rom)
        self.assertTrue(home.on_pad_action("context"))
        self.pump()
        self.assertIn(rom["path"], [r.get("path") for r in self.win.playlist_manager.load_favorites_playlist()])
        self.assertFalse(home.on_pad_action("search"))
        with mock.patch.object(self.shell, "open_details") as details:
            self.assertTrue(home.on_pad_action("favorite"))
        details.assert_called_once_with(home.tiles[0].rom)
        # On a card, Y is the consoles' order in Settings; X nothing.
        home.cards[0].grab_focus()
        self.assertFalse(home.on_pad_action("context"))
        self.assertTrue(home.on_pad_action("favorite"))
        self.pump()
        self.assertEqual(self.shell.tab, "settings")
        self.assertEqual(self.shell._settings.current, "roms")
        # Off both, nothing.
        self.shell.go_home()
        self.pump()
        self.shell.tab_bar.focus_current()
        self.assertFalse(home.on_pad_action("favorite"))
        self.assertEqual(home.hints(self.win.navigation.glyphs() | {"consoles": "LB/RB", "search": "View"},
                                    self.win.t)[0][1], self.said("big_picture.hints.open"))

    def test_a_card_opens_the_library_on_its_console(self):
        home = self.shell.home
        self.show()
        card = next(card for card in home.cards if card.scope_id == "SFC")
        card.emit("clicked")
        self.pump()
        self.assertEqual(self.shell.tab, "library")
        self.assertIs(self.visible_page(), self.shell.library)
        self.assertEqual(self.win.current_console, "SFC")
        self.assertFalse(self.shell.library.back_button.get_visible())

    def test_the_picture_is_loaded_off_the_main_thread(self):
        home = self.shell.home
        rom = self.rom("SFC")
        pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 4, 4)
        with mock.patch.object(home_module.cover_cache, "submit", side_effect=lambda job: job()), \
                mock.patch("openemux.ui.bigpicture.recent.latest_picture", return_value="/x.png"), \
                mock.patch.object(home_module.cover_cache, "load_cover", return_value=pixbuf):
            self.play(rom)
        self.pump()
        self.assertIsNotNone(home.tiles[0].picture.get_paintable())
        # No picture at all: the tile keeps its plain background.
        with mock.patch.object(home_module.cover_cache, "submit", side_effect=lambda job: job()), \
                mock.patch("openemux.ui.bigpicture.recent.latest_picture", return_value=None):
            home.refresh()
        self.pump()
        self.assertIsNone(home.tiles[0].picture.get_paintable())

    def test_a_rebuild_keeps_the_focus_where_it_was(self):
        # A game ending or a scan rebuilds Home under the pad.
        home = self.shell.home
        self.play(self.rom("SFC"), self.rom("FC"))
        self.show()
        home.tiles[1].grab_focus()
        path = home.tiles[1].rom["path"]
        home.refresh()
        self.pump()
        self.assertEqual(self.focus_widget().rom["path"], path)
        home.see_all.grab_focus()
        home.refresh()
        self.assertIs(self.focus_widget(), home.see_all)
        card = next(card for card in home.cards if card.scope_id == "SFC")
        card.grab_focus()
        home.refresh()
        self.assertEqual(self.focus_widget().scope_id, "SFC")
        # Its card gone: the page's default.
        scopes = [scope for scope in self.shell.library_scopes() if scope != "SFC"]
        home.cards[-1].grab_focus()
        last = home.cards[-1].scope_id
        with mock.patch.object(self.shell, "library_scopes", return_value=[s for s in scopes if s != last]):
            home.refresh()
        self.assertIs(self.focus_widget(), home.tiles[0])
        # Its game gone from the row: the default too.
        home.tiles[0].grab_focus()
        with mock.patch.object(self.win.pages, "recent_entries", return_value=[]):
            home.refresh()
        self.assertIs(self.focus_widget(), home.cards[0])
        # Not on Home's widgets: left alone.
        self.shell.tab_bar.focus_current()
        home.refresh()
        self.assertTrue(self.shell.in_tab_bar(self.focus_widget()))

    def test_an_empty_library_offers_to_import(self):
        home = self.shell.home
        self.show()
        with mock.patch.object(self.shell, "game_count", return_value=0):
            home.refresh()
        self.assertFalse(home.played.get_visible())
        self.assertFalse(home.consoles.get_visible())
        self.assertTrue(home.empty.get_visible())
        self.assertTrue(home.focus_default())
        self.assertIs(self.focus_widget(), home.import_button)
        home.import_button.emit("clicked")
        self.pump()
        self.assertEqual(self.shell.tab, "import")
        with mock.patch.object(self.shell, "library_scopes", return_value=[]):
            home.refresh()
        self.assertTrue(home.empty.get_visible())

    def test_counts_and_a_library_change(self):
        shell = self.shell
        self.assertEqual(shell.game_count("SFC"), 2)
        self.assertEqual(shell.game_count(ALL_CONSOLES_ID), 3)
        self.assertEqual(shell.game_count(FAVORITES_ID), 0)
        self.assertEqual(shell.game_count(RECENT_ID), 0)
        # A console the window has not loaded yet is read from its playlist.
        self.win._initial_roms.pop("FC", None)
        self.assertEqual(shell.game_count("FC"), 1)
        with mock.patch.object(shell.home, "refresh") as refresh:
            shell.on_library_changed()
        refresh.assert_called_once_with()
        self.leave()
        with mock.patch.object(shell.home, "refresh") as refresh:
            shell.on_library_changed()  # inert while the mode is off
        refresh.assert_not_called()
        # The glyphs wait for the navigator.
        with mock.patch.object(self.win, "navigation", None):
            shell.sync_glyphs()

    def test_the_resume_tile_is_the_size_of_the_design(self):
        css = theme.stylesheet(1.0)
        rule = css[css.index(".big-picture .bp-resume-tile {"):]
        rule = rule[:rule.index("}")]
        self.assertIn(f"min-width: {home_module.TILE[0]}px", rule)
        self.assertIn(f"min-height: {home_module.TILE[1]}px", rule)


@needs_display
class TheCollectionsPage(BigPictureCase):
    def open(self):
        self.show()
        self.shell.switch_tab("collections")
        self.pump()
        return self.shell._collections

    def test_none_yet_says_what_shows_up_here(self):
        page = self.open()
        self.assertEqual(page.cards, [])
        self.assertFalse(page.grid.get_visible())
        self.assertTrue(page.empty.get_visible())
        # With nothing to focus, the tab bar has it.
        self.assertTrue(page.focus_default())
        self.assertTrue(self.shell.in_tab_bar(self.focus_widget()))
        self.assertEqual(page.hints(self.win.navigation.glyphs() | {"consoles": "LB/RB", "search": "View"},
                                    self.win.t)[1][1], self.said("big_picture.hints.home"))

    def test_a_card_per_collection_three_to_a_row(self):
        self.win._toggle_favorite_from_ui(self.rom("SFC"))
        self.pump()
        for name in ("Couch", "Party", "Later"):
            slug = self.win.collection_manager.create(name)
            self.win.collection_manager.add(slug, [self.rom("SFC")["path"]])
        self.win.refresh_library(force=True)
        self.pump()
        page = self.open()
        kinds = [card.style_kind for card in page.cards]
        self.assertEqual(kinds[0], "favorites")
        self.assertEqual(kinds.count("collection"), 3)
        self.assertNotIn("console", kinds)
        self.assertNotIn("all", kinds)
        playlist = next(card for card in page.cards if card.style_kind == "collection")
        self.assertEqual(playlist.eyebrow_label.get_label(), self.said("big_picture.shelf.playlist"))
        self.assertFalse(playlist.has_css_class("bp-vertical"))
        self.assertIs(page.grid.get_child_at(0, 0), page.cards[0])
        self.assertIs(page.grid.get_child_at(0, 1), page.cards[3])
        self.assertTrue(page.focus_default())
        self.assertIs(self.focus_widget(), page.cards[0])
        # A opens its games, pushed over Collections.
        page.cards[0].emit("clicked")
        self.pump()
        self.assertIs(self.visible_page(), self.shell.library)
        self.assertEqual(self.win.current_console, FAVORITES_ID)
        self.assertTrue(self.shell.library.from_collections)
        # B comes back to the card.
        self.press("back")
        self.assertIs(self.visible_page(), page)
        self.assertFalse(self.shell.library.from_collections)

    def test_a_rebuild_keeps_the_focus_on_its_card(self):
        self.win._toggle_favorite_from_ui(self.rom("SFC"))
        slug = self.win.collection_manager.create("Couch")
        self.win.collection_manager.add(slug, [self.rom("SFC")["path"]])
        self.win.refresh_library(force=True)
        self.pump()
        page = self.open()
        page.cards[1].grab_focus()
        scope = page.cards[1].scope_id
        page.refresh()
        self.assertEqual(self.focus_widget().scope_id, scope)
        # Its collection gone: the first card.
        scopes = [s for s in self.shell.library_scopes() if s != scope]
        with mock.patch.object(self.shell, "library_scopes", return_value=scopes):
            page.refresh()
        self.assertIs(self.focus_widget(), page.cards[0])


@needs_display
class TheCards(BigPictureCase):
    def test_console_art_is_drawn_at_a_whole_multiple(self):
        # Issue 964: nearest-neighbour at a whole multiple, never stretched.
        from gi.repository import Gsk

        from openemux.ui.bigpicture.widgets import PixelIcon

        sfc = card_for(self.shell, "SFC", vertical=True)
        self.assertIsInstance(sfc.art, PixelIcon)
        self.assertTrue(sfc.art.has_css_class("bp-shelf-art"))
        self.assertFalse(sfc.art.has_css_class("bp-chip-art"))
        size = sfc.art.textures[0].get_width()
        snapshot = Gtk.Snapshot()
        with mock.patch.object(sfc.art, "get_width", return_value=size * 2 + 8), \
                mock.patch.object(sfc.art, "get_height", return_value=size * 2 + 8):
            sfc.art.do_snapshot(snapshot)
        node = snapshot.to_node()
        self.assertIsInstance(node, Gsk.TextureNode)
        self.assertEqual(node.get_texture().get_width(), size * 2)
        # All games keeps a symbolic icon, centred in the art box.
        first = card_for(self.shell, ALL_CONSOLES_ID)
        self.assertIsInstance(first.art, Gtk.CenterBox)
        self.assertIsInstance(first.art.get_center_widget(), Gtk.Image)
        # A console with no art at all: the generic pad glyph.
        bare = ScopeCard("XX", "XX", "Unknown", "", textures=(None, None))
        self.assertEqual(bare.art.get_center_widget().get_icon_name(), "input-gaming-symbolic")

    def test_every_console_name_fits_the_tall_card(self):
        # A console name wraps to two lines at most in the card's width.
        from openemux.core.systems import SYSTEMS, get_system_display_name

        card = card_for(self.shell, "SFC", vertical=True)
        label = card.name_label
        font = label.get_pango_context().get_font_description().copy()
        font.set_weight(Pango.Weight.BOLD)
        names = [get_system_display_name(system["id"]) for system in SYSTEMS]
        for height in (720, 1080, 1440):
            scale = theme.scale_for(height)
            s = lambda name, scale=scale: theme.px(name, scale)  # noqa: E731
            width = s("console_card_w") - 2 * s("gap")
            font.set_absolute_size(s("shelf_name") * Pango.SCALE)
            for name in names:
                layout = label.create_pango_layout(name)
                layout.set_font_description(font)
                layout.set_width(width * Pango.SCALE)
                layout.set_wrap(Pango.WrapMode.WORD)
                self.assertLessEqual(layout.get_line_count(), 2, f"{name} at {height}p")

    def test_recently_played_has_no_card_and_the_kinds(self):
        self.assertIsNone(card_for(self.shell, RECENT_ID))
        self.assertEqual(card_for(self.shell, FAVORITES_ID).style_kind, "favorites")
        self.assertEqual(games_label(self.win.t, 1), self.said("header.subtitle.one_game"))
        self.assertIsNone(focused_card(mock.Mock(get_focus=lambda: None), []))


if __name__ == "__main__":
    unittest.main()
