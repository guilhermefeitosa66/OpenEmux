"""Big Picture's game detail (issues 914, 957): the art, Play, the rows, the choosers.

Built against the real window with the mode on, like the desktop dialog's
tests: every row calls the window method the dialog calls, so what is
checked here is the page's own half -- which rows show, what they say, and
what each one asks the window for. The choosers and the keyboard page are
captured at the shell, which keeps the tests about this page alone.
"""

# Builds real windows through tests.window_harness (via BigPictureCase): CI runs this
# module in the windowed process, with the other window tests.

import unittest
from unittest import mock

from tests.bigpicture_harness import BigPictureCase
from tests.gtk_display import HAVE_DISPLAY, needs_display

if HAVE_DISPLAY:
    from gi.repository import GdkPixbuf, Gtk

    from openemux.core import save_states
    from openemux.core.config import COVER_ART_TYPE_BOXART, COVER_ART_TYPE_CARTRIDGE_LABEL
    from openemux.core.scraper import COVER_ART, LABEL_ART
    from openemux.ui.bigpicture import details as details_module
    from openemux.ui.bigpicture.details import (
        ART_CHOOSE,
        ART_FETCH,
        ART_REMOVE,
        CONSOLE_DEFAULT,
        NEW_PLAYLIST,
        GameDetail,
        GameDetailsPage,
        StateTile,
    )


class _Core:
    def __init__(self, filename, display_name, version=""):
        self.filename = filename
        self.display_name = display_name
        self.version = version
        self.installed = True


class _DetailsCase(BigPictureCase):
    def setUp(self):
        super().setUp()
        self.game = self.rom("SFC")
        self.cores = [_Core("snes9x_libretro.so", "Snes9x"), _Core("bsnes_libretro.so", "bsnes")]
        catalog = self.win.core_catalog
        for name, value in (
            ("cores_for_console", lambda _console: list(self.cores)),
            ("display_name_for", lambda filename: {c.filename: c.display_name for c in self.cores}.get(filename, filename)),
        ):
            patcher = mock.patch.object(catalog, name, side_effect=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        # The shell's pages for a pick and for typing are other pages' tests;
        # here what matters is what the page asks them for and does with the answer.
        self.choosers = []
        chooser = mock.patch.object(self.shell, "open_chooser", side_effect=self._capture_chooser)
        chooser.start()
        self.addCleanup(chooser.stop)
        self.entries = []
        entry = mock.patch.object(self.shell, "open_text_entry", side_effect=self._capture_entry)
        entry.start()
        self.addCleanup(entry.stop)
        # Covers decode on the calling thread: a worker finishing inside the
        # next test, against a home that is gone, is a crash and not a test.
        submit = mock.patch.object(details_module.cover_cache, "submit", side_effect=lambda fn, *a, **k: fn())
        submit.start()
        self.addCleanup(submit.stop)
        # Big Picture's cover view: the page shows the cover (issue 1275 has
        # its own tests for the cartridge view).
        self.config.set_big_picture_view_mode("cover")

    def _capture_chooser(self, title, options, current, on_pick, crumbs=None, lead=None, back=None):
        self.choosers.append(
            {"title": title, "options": options, "current": current, "on_pick": on_pick,
             "crumbs": crumbs, "lead": lead, "back": back}
        )

    def _capture_entry(self, title, initial, on_done, **kwargs):
        self.entries.append({"title": title, "initial": initial, "on_done": on_done, **kwargs})

    def open(self, rom=None):
        """The game's details page; returns its detail, the page is ``self.page``."""
        self.page = self.shell.open_details(rom or self.game)
        self.pump()
        return self.page.detail

    def ids(self):
        return [option["id"] for option in self.choosers[-1]["options"]]

    def pick(self, option_id):
        self.choosers[-1]["on_pick"](option_id)
        self.pump()

    def state(self, slot, thumbnail=False, rom=None):
        rom = rom or self.game
        states_dir = self.config.get_console_states_dir(rom["console"])
        states_dir.mkdir(parents=True, exist_ok=True)
        stem = save_states.rom_state_stem(rom["path"])
        suffix = f".state{slot}" if slot else ".state"
        (states_dir / f"{stem}{suffix}").write_bytes(b"state")
        if thumbnail:
            pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 4, 4)
            pixbuf.savev(str(states_dir / f"{stem}{suffix}.png"), "png", [], [])
        return states_dir / f"{stem}{suffix}"

    def cover(self, rom):
        covers = self.home.console_dir(rom["console"]) / "covers"
        covers.mkdir(parents=True, exist_ok=True)
        pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 4, 4)
        path = covers / f"{rom['name']}.png"
        pixbuf.savev(str(path), "png", [], [])
        return path


@needs_display
class ThePage(_DetailsCase):
    def test_a_display_title_names_the_game_and_its_crumbs(self):
        # Issue 1082: the title the user gave, the file name otherwise.
        self.win.game_metadata.set_fields(self.game["path"], {"title": "Chrono"})
        page = self.open()
        self.assertEqual(page.title_label.get_label(), "Chrono")
        self.assertEqual(details_module.shown_title(self.win, self.game), "Chrono")

    def test_one_page_shows_the_games_facts_and_is_reused(self):
        page = self.open()
        self.assertIsInstance(self.page, GameDetailsPage)
        self.assertIsInstance(page, GameDetail)
        self.assertIs(self.visible_page(), self.page)
        self.assertIs(self.page.rom, self.game)
        self.assertEqual(self.page.get_tag(), "bp-details")
        self.assertEqual(page.title_label.get_label(), self.game["name"])
        meta = page.meta_label.get_label()
        self.assertIn(self.win.sidebar.label_for("SFC"), meta)
        self.assertIn("Snes9x", meta)
        self.assertIn(self.said("details.never_played"), meta)
        self.assertEqual(page.path_note.get_label(), self.game["path"])
        self.assertTrue(page.path_note.get_visible())
        self.assertEqual(page.play_label.get_label(), self.said("details.play"))
        self.assertFalse(page.restart_button.get_visible())
        self.assertFalse(page.states_scroller.get_visible())
        self.assertTrue(page.states_empty.get_visible())
        # Played: the caption takes the place of "never played".
        other = self.rom("FC")
        self.win.play_history.record_launch(other["path"])
        self.win.play_history.record_play_time(other["path"], 600)
        again = self.shell.open_details(other)
        self.pump()
        self.assertIs(again, self.page)
        self.assertEqual(page.title_label.get_label(), other["name"])
        self.assertIn(self.win.play_caption(other), page.meta_label.get_label())
        # A core of the game's own names that core.
        self.config.set_rom_core(other["path"], "bsnes_libretro.so")
        self.assertEqual(page._effective_core_label(), "bsnes")

    def test_play_continue_and_restart_follow_the_automatic_state(self):
        with mock.patch.object(self.win, "has_auto_state", return_value=True):
            page = self.open()
            hints = page.hints(self.win.navigation.glyphs(), self.win.t)
        self.assertEqual(hints[0][1], self.said("big_picture.details.continue"))
        self.assertEqual(page.play_label.get_label(), self.said("big_picture.details.continue"))
        self.assertTrue(page.restart_button.get_visible())
        self.assertEqual(
            page.restart_button.get_child().get_last_child().get_label(), self.said("big_picture.details.restart")
        )
        self.assertTrue(page.states_scroller.get_visible())
        self.assertEqual(len(page.state_tiles), 1)
        self.assertIsNone(page.state_tiles[0].slot)
        with mock.patch.object(self.win, "on_launch_game") as launch:
            page.play_button.emit("clicked")
            page.state_tiles[0].emit("clicked")
        self.assertEqual(launch.call_count, 2)
        launch.assert_called_with(self.game)
        with mock.patch.object(self.win.game, "launch") as launch:
            page.restart_button.emit("clicked")
        launch.assert_called_once_with(self.game, resume=False)

    def test_the_button_row_is_continue_restart_star_and_options(self):
        """Issue 1535: one line, Continue first and primary, Left and Right walk it."""
        self.show()
        with mock.patch.object(self.win, "has_auto_state", return_value=True):
            page = self.open()
        buttons = []
        child = page.actions.get_first_child()
        while child is not None:
            buttons.append(child)
            child = child.get_next_sibling()
        # Discard changes last, shown only for a game changed in RetroArch (issue 1567).
        self.assertEqual(buttons, [
            page.play_button, page.restart_button, page.favorite_button, page.options_button,
            page.discard_changes_button,
        ])
        self.assertFalse(page.discard_changes_button.get_visible())
        self.assertTrue(page.actions.has_css_class("bp-details-actions"))
        self.assertTrue(page.play_button.has_css_class("bp-play"))
        self.assertTrue(page.restart_button.has_css_class("bp-plain-button"))
        self.assertEqual(page.options_button.get_icon_name(), "view-more-symbolic")
        self.assertEqual(page.options_button.get_tooltip_text(), self.said("hints.options"))
        self.assertEqual(page.favorite_button.get_tooltip_text(), self.said("hints.favorite"))
        with mock.patch.object(page, "open_options") as options:
            page.options_button.emit("clicked")
        options.assert_called_once_with()
        self.wait_for_layout(page.play_button, page.restart_button)
        page.play_button.grab_focus()
        self.pump()
        # Through the navigator, as the pad does.
        self.press("right")
        self.assertIs(self.focus_widget(), page.restart_button)
        self.press("left")
        self.assertIs(self.focus_widget(), page.play_button)

    def test_a_hidden_control_hands_the_focus_back_to_continue(self):
        """LB/RB onto a game without an automatic state, or that cannot play
        together: the focus does not vanish with Restart or the row."""
        self.show()
        with mock.patch.object(self.win, "has_auto_state", return_value=True):
            page = self.open()
            self.pump()
            page.restart_button.grab_focus()
            self.pump()
        page.load(self.game)
        self.pump()
        self.assertFalse(page.restart_button.get_visible())
        self.assertIs(self.focus_widget(), page.play_button)
        page.play_together_row.grab_focus()
        self.pump()
        with mock.patch.object(self.win, "can_play_together", return_value=False):
            page.load(self.game)
        self.pump()
        self.assertIs(self.focus_widget(), page.play_button)

    def test_play_together_follows_the_context_menus_rule(self):
        """Issues 1258, 1535: a row where the context menu offers it, hidden elsewhere."""
        page = self.open()
        self.assertTrue(page.play_together_row.get_visible())
        self.assertEqual(page.play_together_row.title_label.get_label(), self.said("netplay.menu.play_together"))
        with mock.patch.object(self.win, "can_play_together", return_value=False):
            page.load(self.game)
        self.assertFalse(page.play_together_row.get_visible())

    def test_the_hints_follow_the_focus(self):
        """Issue 1535: A reads Play on Play, Confirm on any other control."""
        self.show()
        page = self.open()
        g = self.win.navigation.glyphs()
        self.pump()
        page.play_button.grab_focus()
        self.pump()
        self.assertEqual(page.hints(g, self.win.t)[0], (g["confirm"], self.said("details.play")))
        with mock.patch.object(self.win.navigation, "refresh_hints") as refresh:
            page.favorite_button.grab_focus()
            self.pump()
        refresh.assert_any_call(force=True)
        self.assertEqual(page.hints(g, self.win.t)[0], (g["confirm"], self.said("hints.confirm")))
        page.core_row.grab_focus()
        self.pump()
        self.assertEqual(page.hints(g, self.win.t)[0], (g["confirm"], self.said("hints.confirm")))
        # The focus outside the card (nothing of the page focused yet): Play.
        with mock.patch.object(self.win, "get_focus", return_value=Gtk.Button()):
            self.assertEqual(page.hints(g, self.win.t)[0], (g["confirm"], self.said("details.play")))

    def test_play_together_chooses_host_or_join(self):
        page = self.open()
        page.play_together_row.emit("clicked")
        chooser = self.choosers[-1]
        self.assertEqual(chooser["title"], self.said("netplay.menu.play_together"))
        self.assertEqual(chooser["back"], self.said("big_picture.back_to_details"))
        self.assertEqual(chooser["lead"], self.said("netplay.choose.lead"))
        self.assertEqual(chooser["crumbs"][-1], self.said("netplay.menu.play_together"))
        self.assertIsNone(chooser["current"])
        self.assertEqual(self.ids(), ["host", "join"])
        self.assertEqual(
            [option["subtitle"] for option in chooser["options"]],
            [self.said("netplay.choose.host.subtitle"), self.said("netplay.choose.join.subtitle")],
        )
        with mock.patch.object(self.win, "play_together") as host, \
                mock.patch.object(self.win, "join_game") as join:
            self.pick("host")
            host.assert_called_once_with(self.game)
            join.assert_not_called()
            self.pick("join")
            join.assert_called_once_with(self.game)

    def test_the_cover_loads_in_the_background_or_a_placeholder_stands_in(self):
        page = self.open(self.rom("FC"))
        self.assertTrue(page.cover.placeholder.get_visible())
        self.assertFalse(page.cover.picture.get_visible())
        self.assertIsNone(page.cover.picture.get_paintable())
        self.cover(self.game)
        page.load(self.game)
        self.pump()
        self.assertTrue(page.cover.picture.get_visible())
        self.assertIsNotNone(page.cover.picture.get_paintable())
        self.assertFalse(page.cover.placeholder.get_visible())
        # A load the shoulders have already moved past changes nothing.
        page._apply_cover(page._cover_job - 1, None)
        self.assertTrue(page.cover.picture.get_visible())

    def test_every_save_state_is_a_tile(self):
        for slot, thumbnail in ((0, False), (3, True), (5, False), (7, False)):
            self.state(slot, thumbnail=thumbnail)
        page = self.open()
        self.assertEqual([tile.slot for tile in page.state_tiles], [0, 3, 5, 7])
        self.assertFalse(page.states_empty.get_visible())
        with mock.patch.object(self.win, "launch_rom_at_state") as launch:
            page.state_tiles[1].emit("clicked")
        launch.assert_called_once_with(self.game, 3)
        # Nothing saved: Android's note.
        page.load(self.rom("FC"))
        self.pump()
        self.assertEqual(page.state_tiles, [])
        self.assertTrue(page.states_empty.get_visible())

    def test_a_tile_screenshot_that_will_not_decode_is_an_icon(self):
        path = self.state(2)
        broken = path.with_name(path.name + ".png")
        broken.write_bytes(b"not a png")
        tile = StateTile("Slot 2", "today", thumbnail=broken)
        self.assertEqual(tile.badge.get_icon_name(), "media-floppy-symbolic")
        good = self.state(3, thumbnail=True)
        tile = StateTile("Slot 3", None, thumbnail=good.with_name(good.name + ".png"), size=40)
        self.assertIsNone(tile.badge.get_icon_name())
        self.assertIsNotNone(tile.badge.get_paintable())
        self.assertEqual(tile.badge.get_pixel_size(), 40)
        self.assertFalse(tile.caption.get_visible())
        tile.emit("clicked")  # no handler: nothing happens

    def test_the_star_x_and_y(self):
        page = self.open()
        self.assertFalse(page.is_favorite())
        page.favorite_button.emit("clicked")
        self.assertTrue(self.win.playlist_manager.is_favorite(self.game["path"]))
        self.assertTrue(page.is_favorite())
        self.assertEqual(page.favorite_button.get_icon_name(), "starred-symbolic")
        self.assertTrue(self.page.on_pad_action("context"))
        self.assertFalse(self.win.playlist_manager.is_favorite(self.game["path"]))
        self.assertFalse(page.is_favorite())
        # Y opens the options sheet (issue 1535); Share is its first entry.
        self.assertTrue(page.on_pad_action("favorite"))
        self.assertEqual(self.ids()[0], "share")
        self.assertFalse(page.on_pad_action("range"))

    def test_the_card_names_its_console_and_wears_its_colour(self):
        """Issue 1535: the console's icon and name over the title, its stripe on top."""
        page = self.open()
        self.assertTrue(page.has_css_class("bp-details-card"))
        self.assertIs(page.get_first_child(), page.stripe)
        self.assertTrue(page.stripe.has_css_class("bp-details-stripe"))
        self.assertTrue(page.stripe.has_css_class("bp-shelf-sfc"))
        self.assertEqual(page.console_label.get_label(), self.win.sidebar.label_for("SFC").upper())
        icon = page.console_icon_host.get_first_child()
        self.assertIsNotNone(icon)
        # Another game of the same console keeps the icon it has.
        page.load(self.rom("SFC", 1))
        self.assertIs(page.console_icon_host.get_first_child(), icon)
        # Another console swaps both.
        page.load(self.rom("FC"))
        self.assertTrue(page.stripe.has_css_class("bp-shelf-fc"))
        self.assertFalse(page.stripe.has_css_class("bp-shelf-sfc"))
        self.assertIsNot(page.console_icon_host.get_first_child(), icon)
        self.assertEqual(page.console_label.get_label(), self.win.sidebar.label_for("FC").upper())

    def test_a_console_without_pixel_art_gets_the_pad_icon(self):
        with mock.patch.object(details_module, "console_texture", return_value=None):
            mark = details_module.console_mark("SFC", 24)
        self.assertIsInstance(mark, Gtk.Image)
        self.assertEqual(mark.get_icon_name(), "input-gaming-symbolic")
        self.assertEqual(mark.get_pixel_size(), 24)
        mark = details_module.console_mark("SFC", 24)
        self.assertIsInstance(mark, details_module.ConsolePixelArt)
        self.assertEqual(mark.get_size_request(), (24, 24))

    def test_the_art_and_the_facts_sit_side_by_side(self):
        # Issues 975, 1535: the art in a column of its own on the left, the
        # title, the buttons and the rows on the right, in a scroller.
        page = self.open()
        columns = page.cover.get_parent().get_parent()
        self.assertTrue(columns.has_css_class("bp-details-columns"))
        self.assertEqual(columns.get_orientation(), Gtk.Orientation.HORIZONTAL)
        art, scroller = columns.get_first_child(), columns.get_last_child()
        self.assertTrue(art.has_css_class("bp-details-side"))
        self.assertIs(page.artwork_button.get_parent(), art)
        self.assertIs(scroller, page.info_scroller)
        self.assertIsInstance(scroller, Gtk.ScrolledWindow)
        self.assertFalse(page.cover.is_ancestor(scroller))
        info = page.meta_label.get_parent()
        self.assertTrue(info.has_css_class("bp-details-info"))
        self.assertTrue(info.is_ancestor(scroller))
        for widget in (page.actions, page.path_note):
            self.assertIs(widget.get_parent(), info)
        self.assertTrue(page.title_label.is_ancestor(info))
        self.assertTrue(page.core_row.is_ancestor(info))
        rows = page.core_row.get_parent()
        order = []
        child = rows.get_first_child()
        while child is not None:
            order.append(child)
            child = child.get_next_sibling()
        self.assertEqual(order, [
            page.play_together_row, page.status_row, page.core_row, page.shader_row, page.graphics_row,
            page.color_row, page.playlists_row, page.save_history_row, page.steam_row, page.steam_art_row,
            page.hide_row,
        ])

    def test_the_achievements_line(self):
        # Issue 1026: "15/40 achievements" at the end of the game's line.
        page = self.open()
        self.assertNotIn(self.said("big_picture.details.achievements", unlocked=15, total=40),
                         page.meta_label.get_label())
        from openemux.core.achievements_cache import Progress

        achievements = self.win.achievements
        achievements._enabled = True
        patcher = mock.patch.object(
            achievements, "progress_for",
            side_effect=lambda path: Progress(1, 40, 15, 0) if path == self.game["path"] else None,
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        page._sync_meta()
        self.assertTrue(page.meta_label.get_label().endswith(
            self.said("big_picture.details.achievements", unlocked=15, total=40)))

    def test_the_time_to_beat_from_the_cache(self):
        # Issue 1172: "~5 h to beat" when the details fetched it; never fetched here.
        page = self.open()
        achievements = self.win.achievements
        time_line = self.said("big_picture.details.time_to_beat", time=self.said("achievements.time.hours", hours=5))
        with mock.patch.object(achievements, "time_to_beat", return_value=17878):
            page._sync_meta()
            self.assertTrue(page.meta_label.get_label().endswith(time_line))
            from openemux.ui.bigpicture import details as details_module

            with mock.patch.object(details_module, "BIG_PICTURE_TIME_TO_BEAT", False):
                page._sync_meta()
            self.assertNotIn(time_line, page.meta_label.get_label())
        with mock.patch.object(achievements, "time_to_beat", return_value=None):
            page._sync_meta()
        self.assertNotIn(time_line, page.meta_label.get_label())

@needs_display
class TheCartridgeView(_DetailsCase):
    """From Big Picture's cartridge view, the page shows the cartridge (issue 1275)."""

    def setUp(self):
        super().setUp()
        self.config.set_big_picture_view_mode("cartridge")
        has_frame = mock.patch.object(details_module.cartridge_render, "has_frame", side_effect=lambda c: c == "SFC")
        has_frame.start()
        self.addCleanup(has_frame.stop)

    def png(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 4, 6).savev(str(path), "png", [], [])
        return path

    def label(self, rom):
        return self.png(self.home.console_dir(rom["console"]) / LABEL_ART / f"{rom['name']}.png")

    def rendering(self, result):
        return mock.patch.object(details_module.cartridge_render, "render_game_cartridge", return_value=result)

    def test_the_cartridge_wears_the_games_color_and_label(self):
        self.config.set_rom_cartridge_color(self.game["path"], "SFC", "black")
        label = self.label(self.game)
        with self.rendering(self.png(self.tmp / "cart.png")) as render:
            page = self.open()
        args, kwargs = render.call_args
        self.assertEqual(args, (label, "SFC", self.game["name"]))
        self.assertEqual(kwargs["color"], "black")
        self.assertEqual(kwargs["width"], details_module.COVER_SIZE[0])
        self.assertGreaterEqual(kwargs["scale"], 1)
        self.assertTrue(page.cover.picture.get_visible())
        self.assertEqual(page.cover.picture.get_paintable().get_height(), 6)

    def test_with_no_label_the_shell_is_blank_and_the_console_color_applies(self):
        self.config.set_cartridge_color_for_console("SFC", "red")
        self.cover(self.game)
        with self.rendering(self.png(self.tmp / "cart.png")) as render:
            self.open()
        self.assertIsNone(render.call_args.args[0])
        self.assertEqual(render.call_args.kwargs["color"], "red")

    def test_a_render_that_fails_falls_back_to_the_cover(self):
        self.cover(self.game)
        with self.rendering(None) as render:
            page = self.open()
        render.assert_called_once()
        self.assertTrue(page.cover.picture.get_visible())
        # The cover fixture is square: the cover, not a cartridge render.
        self.assertEqual(page.cover.picture.get_paintable().get_height(),
                         page.cover.picture.get_paintable().get_width())

    def test_a_render_that_raises_still_shows_the_cover(self):
        self.cover(self.game)
        with mock.patch.object(
            details_module.cartridge_render, "render_game_cartridge", side_effect=RuntimeError("bad shell")
        ), self.assertLogs(details_module.logger, "ERROR"):
            page = self.open()
        self.assertTrue(page.cover.picture.get_visible())

    def test_a_failed_cartridge_never_falls_back_to_the_label_alone(self):
        self.label(self.game)
        with self.rendering(None):
            page = self.open()
        self.assertTrue(page.cover.placeholder.get_visible())
        self.assertFalse(page.cover.picture.get_visible())

    def test_a_console_with_no_shell_shows_its_cover(self):
        rom = self.rom("FC")
        self.cover(rom)
        with self.rendering(self.png(self.tmp / "cart.png")) as render:
            page = self.open(rom)
        render.assert_not_called()
        self.assertTrue(page.cover.picture.get_visible())

    def test_the_cover_view_shows_the_cover(self):
        self.config.set_big_picture_view_mode("cover")
        with self.rendering(self.png(self.tmp / "cart.png")) as render:
            page = self.open()
        render.assert_not_called()
        self.assertTrue(page.cover.placeholder.get_visible())

    def test_picking_a_color_redraws_the_cartridge(self):
        with self.rendering(self.png(self.tmp / "cart.png")):
            page = self.open()
            with mock.patch.object(page, "_load_cover") as reload:
                page._pick_color("black")
                reload.assert_called_once_with()
                # The color it already wears: nothing to redraw.
                page._pick_color("black")
                reload.assert_called_once_with()


@needs_display
class TheStatusRow(_DetailsCase):
    """The play status, chosen with the pad (issue 1171)."""

    def test_the_chooser_sets_the_status_and_the_line_says_it(self):
        page = self.open()
        self.assertEqual(page.status_row.value_label.get_label(), self.said("play_status.none"))
        page.status_row.emit("clicked")
        self.assertEqual(self.ids(), ["", "want_to_play", "playing", "beaten", "completed", "mastered", "dropped"])
        self.assertEqual(self.choosers[-1]["current"], "")
        self.assertEqual(self.choosers[-1]["crumbs"], [self.game["name"], self.said("context.status")])
        self.pick("beaten")
        self.assertEqual(self.win.game_metadata.value(self.game["path"], "status"), "beaten")
        self.assertEqual(page.status_row.value_label.get_label(), self.said("play_status.beaten"))
        self.assertIn(self.said("play_status.beaten"), page.meta_label.get_label())
        # The current option handed back is not a change.
        with mock.patch.object(self.win.metadata, "set_status") as set_status:
            self.pick("beaten")
        set_status.assert_not_called()


@needs_display
class TheSettingsRows(_DetailsCase):
    def test_the_core_row_and_chooser_carry_the_version(self):
        # Issue 1405.
        self.cores[:] = [_Core("snes9x_libretro.so", "Snes9x", "1.61"), _Core("bsnes_libretro.so", "bsnes", "v115")]
        page = self.open()
        self.assertEqual(page.core_row.value_label.get_label(), "Snes9x v1.61")
        page.core_row.emit("clicked")
        labels = [option["label"] for option in self.choosers[-1]["options"]]
        self.assertEqual(labels[1:], ["Snes9x v1.61", "bsnes v115"])
        self.assertEqual(labels[0], self.said("details.console_default", value="Snes9x v1.61"))

    def test_a_rescan_relabels_the_core_row(self):
        # Code review of PR 1409.
        self.cores[:] = [_Core("snes9x_libretro.so", "Snes9x", "1.61")]
        page = self.open()
        self.cores[:] = [_Core("snes9x_libretro.so", "Snes9x", "1.62")]
        self.shell.cores_changed()
        self.assertEqual(page.core_row.value_label.get_label(), "Snes9x v1.62")

    def test_the_core_chooser_writes_the_per_game_core(self):
        page = self.open()
        self.assertEqual(page.core_row.value_label.get_label(), "Snes9x")
        self.assertTrue(page.core_row.tag_label.get_visible())
        self.assertEqual(page.core_row.tag_label.get_label(), self.said("big_picture.pane.default"))
        page.core_row.emit("clicked")
        self.assertEqual(self.ids(), [CONSOLE_DEFAULT, "snes9x_libretro.so", "bsnes_libretro.so"])
        self.assertEqual(self.choosers[-1]["current"], CONSOLE_DEFAULT)
        self.assertEqual(self.choosers[-1]["crumbs"], [self.game["name"], self.said("context.core")])
        self.pick("bsnes_libretro.so")
        self.assertEqual(self.config.get_rom_core_override(self.game["path"]), "bsnes_libretro.so")
        self.assertEqual(page.core_row.value_label.get_label(), "bsnes")
        self.assertFalse(page.core_row.tag_label.get_visible())
        # The current option handed back is not a change.
        with mock.patch.object(self.win, "set_rom_core") as set_core:
            self.pick("bsnes_libretro.so")
        set_core.assert_not_called()
        page.core_row.emit("clicked")
        self.assertEqual(self.choosers[-1]["current"], "bsnes_libretro.so")
        self.pick(CONSOLE_DEFAULT)
        self.assertIsNone(self.config.get_rom_core_override(self.game["path"]))
        # The console's own override is the default the row names; none installed names none.
        self.config.set_console_core_override("SFC", "bsnes_libretro.so")
        page.load(self.game)
        self.assertEqual(page.core_row.value_label.get_label(), "bsnes")
        self.config.set_console_core_override("SFC", None)
        self.cores.clear()
        page.load(self.game)
        self.assertEqual(page.core_row.value_label.get_label(), self.said("context.core.none"))

    def test_an_optional_core_is_offered_and_saved_once_downloaded(self):
        # Issue 1025.
        offered = [mock.Mock(filename="pokedaisy_libretro.so", display_name="PokeDaisy · download", installed=False)]
        page = self.open()
        with mock.patch.object(self.win.core_catalog, "downloadable_for_console", return_value=offered):
            page.core_row.emit("clicked")
        self.assertEqual(self.ids()[-1], "pokedaisy_libretro.so")
        with mock.patch.object(self.win, "core_needs_download", return_value=True), mock.patch.object(
            self.win, "set_rom_core"
        ) as set_core, mock.patch.object(page, "_sync_settings") as sync:
            self.pick("pokedaisy_libretro.so")
            sync.reset_mock()
            set_core.call_args.kwargs["on_done"](True)
        sync.assert_called_once()

    def test_the_shader_chooser_writes_the_per_game_shader(self):
        page = self.open()
        shaders = self.win.shader_catalog
        console_label = shaders.label_for_shader(self.config.get_shader_for_console("SFC"))
        self.assertEqual(page.shader_row.value_label.get_label(), console_label)
        page.shader_row.emit("clicked")
        options = shaders.get_options(show_all=False)
        self.assertEqual(self.ids(), [CONSOLE_DEFAULT] + [shader_id for shader_id, _label in options])
        self.pick(options[0][0])
        self.assertEqual(self.config.get_rom_shader_override(self.game["path"]), options[0][0])
        self.assertEqual(page.shader_row.value_label.get_label(), options[0][1])
        with mock.patch.object(self.win, "set_rom_shader") as set_shader:
            self.pick(options[0][0])
        set_shader.assert_not_called()
        self.pick(CONSOLE_DEFAULT)
        self.assertIsNone(self.config.get_rom_shader_override(self.game["path"]))

    def test_the_color_row_exists_only_where_the_console_has_shells(self):
        with mock.patch.object(details_module.cartridge_render, "frame_colors_for", return_value=["default"]):
            page = self.open()
        self.assertFalse(page.color_row.get_visible())
        with mock.patch.object(
            details_module.cartridge_render, "frame_colors_for", return_value=["default", "black"]
        ), mock.patch.object(details_module.cartridge_colors, "order_color_ids", side_effect=lambda ids: list(ids)):
            page.load(self.game)
            self.assertTrue(page.color_row.get_visible())
            page.color_row.emit("clicked")
            self.assertEqual(self.ids(), [CONSOLE_DEFAULT, "black"])
            self.pick("black")
            self.assertEqual(self.config.get_rom_cartridge_color_override(self.game["path"]), "black")
            self.assertEqual(page.color_row.value_label.get_label(), page._color_label("black"))
            with mock.patch.object(self.win, "set_rom_cartridge_color") as set_color:
                self.pick("black")
            set_color.assert_not_called()
            self.pick(CONSOLE_DEFAULT)
            self.assertIsNone(self.config.get_rom_cartridge_color_override(self.game["path"]))
        self.assertEqual(page._color_label("deep-blue"), "Deep Blue")

    def test_a_custom_color_is_kept_or_replaced_here(self):
        """Issue 983: picked on the desktop, listed in Big Picture."""
        self.config.set_rom_cartridge_color(self.game["path"], "SFC", "#d23c2a")
        page = self.open()
        self.assertEqual(page.color_row.value_label.get_label(), self.said("cartridge_color.custom"))
        page.color_row.emit("clicked")
        self.assertEqual(self.ids()[-1], "#d23c2a")
        self.pick("red")
        self.assertEqual(self.config.get_rom_cartridge_color_override(self.game["path"]), "red")


@needs_display
class ThePlaylistsArtworkAndFileRows(_DetailsCase):
    def test_a_smart_playlist_is_not_offered(self):
        # Its games follow its rules (issue 1170): no row, no mark.
        manager = self.win.collection_manager
        manager.create_smart("All SNES", {"match": "all", "rules": [{"field": "console", "op": "any_of", "value": ["SFC"]}]})
        slug = manager.create("RPGs")
        page = self.open()
        self.assertEqual(page.playlists_row.value_label.get_label(), "")
        page.playlists_row.emit("clicked")
        self.assertEqual(self.ids(), [slug, NEW_PLAYLIST])

    def test_the_playlists_chooser_toggles_membership_and_comes_back(self):
        manager = self.win.collection_manager
        slug = manager.create("RPGs")
        page = self.open()
        self.assertEqual(page.playlists_row.value_label.get_label(), "")
        page.playlists_row.emit("clicked")
        self.assertEqual(self.ids(), [slug, NEW_PLAYLIST])
        self.assertEqual(self.choosers[-1]["options"][0]["subtitle"], self.said("big_picture.details.playlist.out"))
        self.pick(slug)
        self.assertTrue(manager.contains(slug, self.game["path"]))
        self.assertEqual(page.playlists_row.value_label.get_label(), "RPGs")
        # Back in the chooser, the mark redrawn, for the next playlist.
        self.assertEqual(len(self.choosers), 2)
        self.assertEqual(self.choosers[-1]["options"][0]["subtitle"], self.said("big_picture.details.playlist.in"))
        self.pick(slug)
        self.assertFalse(manager.contains(slug, self.game["path"]))
        self.assertEqual(page.playlists_row.value_label.get_label(), "")
        # A new playlist: the window's prompt, then the game goes in.
        with mock.patch.object(self.win, "_prompt_new_collection") as prompt:
            self.pick(NEW_PLAYLIST)
        on_created = prompt.call_args.kwargs["on_created"]
        other = manager.create("Shmups")
        on_created(other)
        self.assertTrue(manager.contains(other, self.game["path"]))
        self.assertEqual(page.playlists_row.value_label.get_label(), "Shmups")

    def test_the_artwork_chooser_fetches_chooses_and_removes(self):
        page = self.open()
        page.artwork_button.emit("clicked")
        self.assertEqual(self.ids(), [ART_FETCH, ART_CHOOSE])
        # Fetch: one task with both kinds where there is a frame, one without.
        with mock.patch.object(self.win, "_start_artwork_sync") as start, mock.patch.object(
            details_module.cartridge_render, "label_consoles", return_value=["SFC"]
        ):
            self.pick(ART_FETCH)
        passes = start.call_args.args[0]
        self.assertEqual([kind for kind, _library in passes], [COVER_ART_TYPE_BOXART, COVER_ART_TYPE_CARTRIDGE_LABEL])
        self.assertEqual(passes[0][1], {"SFC": [self.game]})
        self.assertTrue(start.call_args.kwargs["replace_existing"])
        with mock.patch.object(page, "_load_cover") as reload, mock.patch.object(self.win, "refresh_rom_artwork") as refresh:
            start.call_args.kwargs["on_finished"]()
        reload.assert_called_once()
        refresh.assert_called_once_with(self.game)
        with mock.patch.object(self.win, "_start_artwork_sync") as start, mock.patch.object(
            details_module.cartridge_render, "label_consoles", return_value=["PS2"]
        ):
            self.assertTrue(page._fetch_artwork())
        self.assertEqual(len(start.call_args.args[0]), 1)
        self.win._cover_sync_running = True
        try:
            self.assertFalse(page._fetch_artwork())
        finally:
            self.win._cover_sync_running = False
        self.assertIn(self.said("toast.sync_running"), self.toasts)
        # Choose: the window's picker, with a callback that reloads this page.
        page.artwork_button.emit("clicked")
        with mock.patch.object(self.win, "_choose_cover_for_rom") as choose:
            self.pick(ART_CHOOSE)
        rom, on_done, kind = choose.call_args.args
        self.assertEqual((rom, kind), (self.game, COVER_ART))
        # Another game's artwork changing does not touch this page's cover.
        with mock.patch.object(page, "_load_cover") as reload:
            page._on_artwork_changed(self.rom("FC"))
        reload.assert_not_called()
        # Remove: offered only with a cover on disk, and asked about first.
        self.cover(self.game)
        page.artwork_button.emit("clicked")
        self.assertEqual(self.ids(), [ART_FETCH, ART_CHOOSE, ART_REMOVE])
        with self.caught_dialog() as caught:
            self.pick(ART_REMOVE)
        self.assertEqual(len(caught), 1)
        self.assertEqual(caught[0].get_heading(), self.said("context.cover.remove"))
        caught[0].emit("response", "cancel")
        self.assertTrue(self.win._has_local_cover(self.game, COVER_ART))
        caught[0].emit("response", "confirm")
        self.pump()
        self.assertFalse(self.win._has_local_cover(self.game, COVER_ART))
        self.assertIn(self.said("toast.cover.removed", name=self.game["name"]), self.toasts)
        self.assertTrue(page.cover.placeholder.get_visible())

    def test_rename_goes_through_the_keyboard_and_follows_the_game(self):
        page = self.open()
        page.rename_button.emit("clicked")
        self.assertEqual(self.entries[-1]["initial"], self.game["name"])
        self.assertEqual(self.entries[-1]["title"], self.said("dialog.rename.heading"))
        self.entries[-1]["on_done"]("Chrono Trigger DX")
        self.pump()
        self.assertEqual(page.rom["name"], "Chrono Trigger DX")
        self.assertEqual(page.title_label.get_label(), "Chrono Trigger DX")
        self.assertTrue(page.rom["path"].endswith("Chrono Trigger DX.sfc"))
        self.assertIs(self.visible_page(), self.page)
        # A refused name: the window toasts, the page keeps the game.
        page.rename_button.emit("clicked")
        self.entries[-1]["on_done"]("Super Metroid")
        self.assertIn(self.said("toast.rom.rename_failed", error="Super Metroid.sfc already exists"), self.toasts)
        self.assertEqual(page.rom["name"], "Chrono Trigger DX")
        self.assertIs(self.visible_page(), self.page)
        # The game gone from the playlist altogether: nothing left to show.
        self.assertIsNotNone(page.rom)

        def _vanish(rom, _name):
            self.win.playlist_manager.forget_rom(rom["console"], rom["path"])

        with mock.patch.object(self.win, "_apply_rename", side_effect=_vanish):
            page._apply_rename("whatever")
        self.pump()
        self.assertIsNot(self.visible_page(), self.page)
        self.assertIsNone(page.rom)  # gone, so nothing for the games to return to

    def test_options_delete_focus_and_the_hints(self):
        page = self.open()
        page.open_options()
        self.assertEqual(self.ids(), ["share", "share_saves", "rename", "artwork", "core", "playlists", "remove"])
        with mock.patch.object(self.win, "share_roms") as share:
            page._pick_option("share_saves")
            self.pump()
        share.assert_called_once_with([self.game], saves_only=True)
        page.open_options()
        with mock.patch.object(self.win, "_confirm_delete_roms") as delete:
            self.pick("remove")
        delete.assert_called_once_with([self.game])
        for option, method in (("rename", "_on_rename"), ("artwork", "_open_artwork_chooser"),
                               ("core", "_open_core_chooser"), ("playlists", "_open_playlists_chooser")):
            with mock.patch.object(page, method) as handler:
                page._pick_option(option)
                self.pump()
            handler.assert_called_once()
        glyphs = self.win.navigation.glyphs()
        hints = self.page.hints(glyphs, self.win.t)
        self.assertEqual([label for _glyph, label in hints], [
            self.said("details.play"), self.said("hints.close"), self.said("hints.favorite"),
            self.said("hints.options"), self.said("big_picture.details.prev_next"),
        ])
        self.show()
        self.assertTrue(self.page.focus_default())
        self.assertIs(self.focus_widget(), page.play_button)

    def test_the_first_showing_lands_on_play_and_a_return_does_not(self):
        self.state(0)
        page = self.open()
        self.show()
        self.page.load(self.game)
        page.state_tiles[0].grab_focus()
        self.assertIs(self.focus_widget(), page.state_tiles[0])
        self.page.emit("shown")
        self.assertTrue(self.pump_until(lambda: self.focus_widget() is page.play_button))
        # Back from a chooser: the row that was left is the row that is found.
        page.core_row.grab_focus()
        self.page.emit("shown")
        self.assertTrue(self.pump_until(lambda: self.focus_widget() is page.core_row))


@needs_display
class AfterAGame(_DetailsCase):
    """A game that just ended: the details page re-reads it (issue 957)."""

    def test_the_library_changing_refreshes_a_detail_showing_the_game(self):
        self.show()
        detail = self.open()
        self.assertTrue(detail.states_empty.get_visible())
        self.state(2)
        self.win.play_history.record_launch(self.game["path"])
        # Nothing yet: the tiles were built when the game was loaded.
        self.assertEqual(detail.state_tiles, [])
        self.shell.on_library_changed()
        self.pump()
        self.assertEqual([tile.slot for tile in detail.state_tiles], [2])
        self.assertFalse(detail.states_empty.get_visible())
        self.assertNotIn(self.said("details.never_played"), detail.meta_label.get_label())

    def test_a_focused_state_tile_hands_the_focus_to_play(self):
        self.show()
        self.state(1)
        detail = self.open()
        detail.state_tiles[0].grab_focus()
        self.pump()
        self.assertTrue(detail.refresh())
        self.pump()
        self.assertIs(self.focus_widget(), detail.play_button)
        # Nothing loaded: nothing to re-read.
        detail.rom = None
        self.assertFalse(detail.refresh())


@needs_display
class TheShoulders(_DetailsCase):
    def test_the_shoulders_walk_the_games_of_the_page(self):
        self.shell.open_library("SFC")
        self.pump()
        grid = self.win.pages.grid_for("SFC")
        roms = [entry.rom for entry in grid.visible_entries()]
        self.assertEqual(len(roms), 2)
        page = self.open(roms[0])
        self.assertTrue(self.shell.step_console(1))
        self.assertEqual(page.rom["path"], roms[1]["path"])
        self.assertTrue(self.page.step_section(1))
        self.assertEqual(page.rom["path"], roms[0]["path"])
        self.assertTrue(self.page.step_section(-1))
        self.assertEqual(page.rom["path"], roms[1]["path"])
        # A game that is not on the page, a page of one, no page at all.
        page.load(self.rom("FC"))
        self.assertFalse(self.page.step_section(1))
        self.win.sidebar.select("FC")
        self.pump()
        self.assertFalse(self.page.step_section(1))
        with mock.patch.object(self.win, "_visible_grid", return_value=None):
            self.assertFalse(self.page.step_section(1))
        page.rom = None
        self.assertFalse(self.page.step_section(1))


@needs_display
class TheCard(_DetailsCase):
    """Issue 1535: a card over a still, dimmed image of the page it came from."""

    def test_the_card_stands_over_a_still_of_the_games(self):
        self.show()
        self.shell.open_library("SFC")
        self.pump()
        games = self.visible_page()
        self.wait_for_layout(games)
        page = self.open()
        backdrop = self.page.backdrop
        self.assertTrue(backdrop.get_visible())
        self.assertTrue(backdrop.has_css_class("bp-details-backdrop"))
        self.assertFalse(backdrop.get_can_target())
        image = backdrop.get_paintable()
        self.assertGreater(image.get_intrinsic_width(), 0)
        # The page draws the image under the card, the card in the safe frame.
        self.assertIs(self.page.get_child(), self.page.stack)
        self.assertIs(self.page.stack.get_child(), backdrop)
        self.assertIs(self.page.frame.get_parent(), self.page.stack)
        self.assertIs(page.get_parent(), self.page.card)
        self.assertFalse(self.page.top_bar.get_visible())
        # LB/RB and a second open on the card keep the image.
        self.shell.open_details(self.rom("SFC", 1))
        self.pump()
        self.assertIs(backdrop.get_paintable(), image)
        self.assertTrue(self.page.step_section(1))
        self.assertIs(backdrop.get_paintable(), image)

    def test_reopened_under_a_chooser_it_keeps_its_still(self):
        """Review: a still is taken only when the card is not already in the stack."""
        self.show()
        self.shell.open_library("SFC")
        self.pump()
        self.wait_for_layout(self.visible_page())
        self.open()
        image = self.page.backdrop.get_paintable()
        with mock.patch.object(details_module, "snapshot_of") as snap:
            self.shell.open_details(self.rom("SFC", 1))
        snap.assert_not_called()
        self.assertIs(self.page.backdrop.get_paintable(), image)

    def test_a_click_outside_the_card_closes_it(self):
        page = self.open()
        self.page.card.size_allocate(_rect(1000, 800), -1)
        with mock.patch.object(self.shell, "pop") as pop:
            self.assertFalse(self.page._on_click(None, 1, 500, 400))
            pop.assert_not_called()
            self.assertTrue(self.page._on_click(None, 1, 5, 5))
        pop.assert_called_once_with()
        self.assertIs(page.get_parent(), self.page.card)

    def test_the_hints_follow_every_move_inside_the_card(self):
        self.show()
        page = self.open()
        self.pump()
        with mock.patch.object(self.win.navigation, "refresh_hints") as refresh:
            page.core_row.grab_focus()
            self.pump()
        refresh.assert_any_call(force=True)
        # Elsewhere, or with no game, the card leaves the hints alone.
        with mock.patch.object(self.win.navigation, "refresh_hints") as refresh:
            with mock.patch.object(self.win, "get_focus", return_value=Gtk.Button()):
                page._on_focus_moved()
            with mock.patch.object(self.win, "get_focus", return_value=None):
                page._on_focus_moved()
            page.rom = None
            page._on_focus_moved()
        refresh.assert_not_called()

    def test_the_console_icon_follows_the_scale(self):
        page = self.open()
        icon = page.console_icon_host.get_first_child()
        with mock.patch.object(self.shell, "scale", return_value=2.0):
            page.load(self.game)
        bigger = page.console_icon_host.get_first_child()
        self.assertIsNot(bigger, icon)
        self.assertEqual(bigger.get_size_request()[0], 64)

    def test_a_page_not_drawn_yet_leaves_the_plain_background(self):
        self.page = self.shell.details_page()
        self.page.set_backdrop(Gtk.Picture().get_paintable())
        self.assertFalse(self.page.backdrop.get_visible())
        self.assertIsNone(details_module.snapshot_of(None))
        self.assertIsNone(details_module.snapshot_of(Gtk.Box()))
        drawn = mock.Mock(**{"get_width.return_value": 10, "get_height.return_value": 10})
        for image in (None, mock.Mock(**{"get_intrinsic_width.return_value": 0})):
            with mock.patch.object(details_module.Gtk.WidgetPaintable, "new") as new:
                new.return_value.get_current_image.return_value = image
                self.assertIsNone(details_module.snapshot_of(drawn))
        self.open()
        self.assertIsNone(self.page.backdrop.get_paintable())
        self.assertFalse(self.page.backdrop.get_visible())

    def test_the_card_takes_its_share_of_the_page(self):
        child = Gtk.Box()
        child.set_size_request(200, 100)
        frame = details_module.CardFrame(child, width=0.5, height=0.5)
        self.assertEqual(frame.measure(Gtk.Orientation.HORIZONTAL, -1)[:2], (200, 200))
        self.assertEqual(frame.measure(Gtk.Orientation.VERTICAL, -1)[:2], (100, 100))
        window = Gtk.Window()
        self.addCleanup(window.destroy)
        window.set_child(frame)
        for (width, height), expected in (
            ((1000, 800), (250, 200, 500, 400)),   # half of each side, centred
            ((300, 150), (50, 25, 200, 100)),      # never less than the card's minimum
        ):
            frame.size_allocate(_rect(width, height), -1)
            ok, bounds = child.compute_bounds(frame)
            self.assertTrue(ok)
            got = tuple(round(v) for v in (bounds.get_x(), bounds.get_y(), bounds.get_width(), bounds.get_height()))
            self.assertEqual(got, expected)
        # Gone with the frame.
        frame.run_dispose()
        self.assertIsNone(frame.child)
        self.assertIsNone(child.get_parent())
        details_module.CardFrame.do_dispose(frame)


def _rect(width, height):
    from gi.repository import Gdk

    box = Gdk.Rectangle()
    box.x, box.y, box.width, box.height = 0, 0, width, height
    return box


@needs_display
class TheSaveHistoryRow(_DetailsCase):
    """Issue 1168: the game's save versions in a list, A asks, then restores."""

    def setUp(self):
        super().setUp()
        from pathlib import Path

        from openemux.core import save_history

        self.save_history = save_history
        self.save = Path(self.game["path"]).with_suffix(".srm")
        self.set = save_history.game_save_set(self.game["path"], "SFC")

    def keep(self, data):
        self.save.write_bytes(data)
        return self.win.save_history.snapshot(self.set, "after_session", session_seconds=60)

    def test_the_row_says_when_the_newest_copy_was_taken(self):
        detail = self.open()
        self.assertEqual(
            detail.save_history_row.value_label.get_label(),
            self.said("big_picture.details.save_history.none"),
        )
        copy = self.keep(b"one")
        self.win.on_save_history_changed(self.game)
        self.assertEqual(
            detail.save_history_row.value_label.get_label(),
            details_module.save_history_ui.stamp(copy.created),
        )

    def test_a_refresh_before_any_game_is_shown_is_harmless(self):
        GameDetail(self.shell).sync_save_history()

    def test_no_copy_no_list(self):
        detail = self.open()
        self.assertFalse(detail._open_save_history())
        self.assertEqual(self.choosers, [])
        self.assertIn(self.said("details.save_history.none"), self.toasts)

    def test_no_list_while_a_game_runs(self):
        self.keep(b"one")
        detail = self.open()
        with mock.patch.object(self.win.runtime_manager, "is_running", return_value=True):
            self.assertFalse(detail._open_save_history())
        self.assertIn(self.said("save_history.running"), self.toasts)

    def test_a_picked_copy_is_restored_after_the_question(self):
        good = self.keep(b"good")
        self.save.write_bytes(b"ruined")
        detail = self.open()
        detail.save_history_row.emit("clicked")
        chooser = self.choosers[-1]
        self.assertEqual(chooser["title"], self.said("save_history.page.title"))
        self.assertEqual(chooser["lead"], self.said("big_picture.details.save_history.lead"))
        self.assertEqual(len(chooser["options"]), 1)
        with mock.patch.object(self.shell, "confirm") as confirm:
            self.pick(self.ids()[0])
        heading, body, label, on_confirm = confirm.call_args.args
        self.assertEqual(heading, self.said("save_history.confirm.heading"))
        self.assertEqual(label, self.said("save_history.restore"))
        self.assertFalse(confirm.call_args.kwargs["destructive"])
        on_confirm()
        self.assertEqual(self.save.read_bytes(), b"good")
        self.assertIn(
            self.said("toast.save_history.restored", date=details_module.save_history_ui.stamp(good.created)),
            self.toasts,
        )

    def test_a_shared_card_is_named_and_warned_about(self):
        detail = self.open()
        shared = self.save_history.SaveSet("GC", "shared", self.save.parent / "User" / "GC")
        copy = self.save_history.SaveCopy(
            id="c", path=self.save.parent / "c.zip", created=0.0, reason="after_session"
        )
        with mock.patch.object(self.win.save_history_actions, "sets", return_value=[(shared, [copy])]):
            self.assertTrue(detail._open_save_history())
        self.assertIn("GameCube", self.choosers[-1]["options"][0]["subtitle"])
        with mock.patch.object(self.shell, "confirm") as confirm:
            self.pick(self.ids()[0])
        self.assertIn("GameCube", confirm.call_args.args[1])

    def test_a_failed_restore_is_said(self):
        copy = self.keep(b"one")
        detail = self.open()
        with mock.patch.object(self.win.runtime_manager, "is_running", return_value=True):
            self.assertFalse(detail._restore_copy(self.set, copy))
        self.assertIn(
            self.said("toast.save_history.failed", error=self.said("save_history.running")), self.toasts
        )

    def test_the_shell_passes_a_change_on_only_once_the_page_exists(self):
        self.shell._details = None
        self.shell.refresh_save_history(self.game)
        detail = self.open()
        with mock.patch.object(detail, "sync_save_history") as sync:
            self.shell.refresh_save_history(self.game)
        sync.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()


@needs_display
class StartingPointTilesTests(_DetailsCase):
    """A game's starting points, a row of tiles above its states (issue 1215)."""

    def _point(self, name="Final level"):
        state = self.state(3, thumbnail=True)
        return self.win.starting_points.create(
            self.game["path"], "SFC", state, name, thumbnail=state.with_name(state.name + ".png")
        )

    def test_none_no_row(self):
        detail = self.open()
        self.assertEqual(detail.starting_point_tiles, [])
        self.assertFalse(detail.points_scroller.get_visible())
        self.assertFalse(detail.points_title.get_visible())

    def test_a_tile_per_point_and_a_plays_it(self):
        point = self._point()
        detail = self.open()
        self.assertTrue(detail.points_scroller.get_visible())
        self.assertEqual([tile.point.id for tile in detail.starting_point_tiles], [point.id])
        self.assertEqual(detail.starting_point_tiles[0].name_label.get_label(), "Final level")
        with mock.patch.object(self.win.starting_point_actions, "play") as play:
            detail.starting_point_tiles[0].emit("clicked")
        play.assert_called_once()
        self.assertEqual(play.call_args.args[1].id, point.id)

    def test_a_point_made_later_shows_once_the_window_says_so(self):
        detail = self.open()
        self._point()
        self.win.on_starting_points_changed(self.game)
        self.assertEqual(len(detail.starting_point_tiles), 1)

    def test_a_focused_point_tile_hands_the_focus_to_play_after_a_game(self):
        self.show()
        self._point()
        detail = self.open()
        detail.starting_point_tiles[0].grab_focus()
        self.pump()
        detail.refresh()
        self.pump()
        self.assertIs(self.focus_widget(), detail.play_button)

    def test_the_shell_with_no_game_shown_does_nothing(self):
        self.shell.refresh_starting_points()
        self.open()
        self.page.detail.rom = None
        self.shell.refresh_starting_points()


@needs_display
class TheGraphicsRowTests(_DetailsCase):
    """Issue 1530: the game's Graphics settings, and "Find the best settings"."""

    def setUp(self):
        super().setUp()
        from openemux.core import graphics_bench
        from openemux.ui import graphics_dialog

        self.gd = graphics_dialog
        self.gb = graphics_bench
        self.core = "dolphin_libretro.so"
        patcher = mock.patch.object(graphics_dialog, "game_core", lambda win, rom: self.core)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.store = self.config.core_options
        self.toasts = []
        toast = mock.patch.object(self.win, "_toast", lambda text, timeout=3: self.toasts.append(text))
        toast.start()
        self.addCleanup(toast.stop)
        self.benches = []
        test = self

        class _Bench:
            def __init__(self, *args, **kwargs):
                self.kwargs = kwargs
                self.cancelled = False
                test.benches.append(self)

            def start(self):
                pass

            def cancel(self):
                self.cancelled = True

        bench = mock.patch.object(graphics_bench, "GraphicsBench", _Bench)
        bench.start()
        self.addCleanup(bench.stop)

    def test_the_list_has_the_test_then_every_setting(self):
        page = self.open()
        self.assertTrue(page.graphics_row.get_visible())
        page.graphics_row.emit("clicked")
        self.assertEqual(
            self.ids(), [details_module.GRAPHICS_FIND, "dolphin_efb_scale", "dolphin_max_anisotropy",
                         "dolphin_widescreen_hack", "dolphin_shader_compilation_mode"],
        )

    def test_a_value_is_the_games_own_and_console_default_gives_it_back(self):
        page = self.open()
        page.graphics_row.emit("clicked")
        self.pick("dolphin_efb_scale")
        self.pump()
        self.assertEqual(self.choosers[-1]["current"], details_module.CONSOLE_DEFAULT)
        self.pick("3")
        self.assertEqual(self.store.game_values(self.game["path"]), {"dolphin_efb_scale": "3"})
        self.assertNotEqual(page.graphics_row.value_label.get_label(), page.t("graphics.summary.console"))
        page.graphics_row.emit("clicked")
        # The game's own value is listed by its name.
        self.assertIn("3x", self.choosers[-1]["options"][1]["subtitle"])
        self.pick("dolphin_efb_scale")
        self.pump()
        self.assertEqual(self.choosers[-1]["current"], "3")
        self.pick(details_module.CONSOLE_DEFAULT)
        self.assertEqual(self.store.game_values(self.game["path"]), {})
        self.choosers[-1]["on_pick"](details_module.CONSOLE_DEFAULT)  # the same again: nothing to do
        self.assertEqual(self.store.game_values(self.game["path"]), {})

    def test_an_unknown_setting_opens_nothing(self):
        page = self.open()
        self.assertFalse(page._open_graphics_values("gone"))

    def test_the_test_starts_stops_and_offers_its_answer(self):
        page = self.open()
        page.graphics_row.emit("clicked")
        self.pick(details_module.GRAPHICS_FIND)
        self.assertEqual(self.toasts, [page.t("graphics.find.started")])
        [bench] = self.benches
        # While it runs, the list offers to stop it, with its progress.
        page.graphics_row.emit("clicked")
        self.assertEqual(self.choosers[-1]["options"][0]["subtitle"], page.t("graphics.find.starting"))
        bench.kwargs["on_progress"](0, 3, "1")
        self.pump()
        page.graphics_row.emit("clicked")
        self.assertIn("3", self.choosers[-1]["options"][0]["subtitle"])
        self.pick(details_module.GRAPHICS_FIND)
        self.assertTrue(bench.cancelled)

        recommendation = self.gb.Recommendation("dolphin_efb_scale", "2", "1", self.gb.REASON_SCREEN, {}, {}, True)
        bench.kwargs["on_done"](recommendation, None)
        self.pump()
        self.assertEqual(self.ids(), ["game", "console", "cancel"])
        self.pick("game")
        self.assertEqual(self.store.game_values(self.game["path"]), {"dolphin_efb_scale": "2"})

    def test_the_answer_can_go_to_the_console_or_nowhere(self):
        page = self.open()
        recommendation = self.gb.Recommendation("dolphin_efb_scale", "2", "1", self.gb.REASON_SCREEN, {}, {}, True)
        for choice in ("console", "cancel"):
            page._start_test()
            self.benches[-1].kwargs["on_done"](recommendation, None)
            self.pump()
            self.pick(choice)
        self.assertEqual(self.store.get_for_console("SFC", self.core), {"dolphin_efb_scale": "2"})

    def test_a_failed_or_stopped_test_says_so(self):
        page = self.open()
        page._start_test()
        self.benches[-1].kwargs["on_done"](None, "graphics.find.error.exit")
        self.pump()
        page._start_test()
        self.benches[-1].kwargs["on_done"](None, None)
        self.pump()
        self.assertEqual(self.toasts[1::2], [page.t("graphics.find.error.exit"), page.t("graphics.find.cancelled")])

    def test_a_running_game_keeps_the_test_off(self):
        page = self.open()
        with mock.patch.object(self.win.runtime_manager, "is_running", return_value=True):
            self.assertFalse(page._start_test())
        self.assertEqual(self.toasts, [page.t("graphics.find.busy")])
        self.assertEqual(self.benches, [])

    def test_a_core_without_resolution_lists_no_test(self):
        self.core = "bsnes_libretro.so"
        page = self.open()
        page.graphics_row.emit("clicked")
        self.assertEqual(self.ids(), ["bsnes_mode7_scale"])

    def test_a_core_without_settings_offers_another(self):
        self.core = "nestopia_libretro.so"
        with mock.patch.object(self.gd, "other_core", return_value="bsnes_libretro.so"):
            page = self.open()
            self.assertTrue(page.graphics_row.get_visible())
            with mock.patch.object(self.shell, "confirm") as confirm, \
                    mock.patch.object(page, "_pick_core") as pick_core:
                page.graphics_row.emit("clicked")
                confirm.call_args[0][3]()
            pick_core.assert_called_once_with("bsnes_libretro.so")
        with mock.patch.object(self.gd, "other_core", return_value=None):
            self.assertFalse(page._open_graphics())
            page._sync_graphics()
            self.assertFalse(page.graphics_row.get_visible())
        self.core = None
        with mock.patch.object(self.gd, "other_core", return_value="bsnes_libretro.so"), \
                mock.patch.object(self.shell, "confirm") as confirm:
            page._open_graphics()
        self.assertIn(page.t("context.core.none"), confirm.call_args[0][1])


@needs_display
class TheRetroArchChanges(_DetailsCase):
    """The badge and Discard changes, with the pad (issue 1567)."""

    def layer(self):
        return self.win.config_manager.retroarch_user

    def changed(self):
        self.layer().merge(self.game["path"], self.game["console"], "config", {"rewind_granularity": "4"})

    def test_nothing_shown_without_changes(self):
        page = self.open()
        self.assertFalse(page.changes_badge.get_visible())
        self.assertFalse(page.discard_changes_button.get_visible())

    def test_discard_asks_then_throws_them_away(self):
        self.changed()
        page = self.open()
        self.assertTrue(page.changes_badge.get_visible())
        page.discard_changes_button.grab_focus()
        with mock.patch.object(self.shell, "confirm") as confirm:
            page.discard_changes_button.emit("clicked")
        heading, body, label, on_confirm = confirm.call_args[0]
        self.assertEqual(heading, self.said("details.retroarch_changes.heading"))
        self.assertEqual(label, self.said("details.retroarch_changes.confirm"))
        with mock.patch.object(self.win, "_toast") as toast:
            on_confirm()
            self.pump()
        self.assertFalse(self.layer().has_changes(self.game["path"]))
        self.assertFalse(page.discard_changes_button.get_visible())
        # The focus does not vanish with the button.
        self.assertIs(self.win.get_focus(), page.play_button)
        # A focus somewhere else on the page stays where it is.
        elsewhere = mock.Mock()
        elsewhere.get_mapped.return_value = True
        with mock.patch.object(self.win, "get_focus", return_value=elsewhere), \
                mock.patch.object(page.play_button, "grab_focus") as grab:
            page._focus_play_after_discard()
        grab.assert_not_called()
        toast.assert_called_once_with(self.said("details.retroarch_changes.discarded"), timeout=4)

    def test_the_question_is_the_shells(self):
        self.changed()
        page = self.open()
        dialog = page.ask_discard_changes()
        self.addCleanup(dialog.force_close)
        self.assertEqual(dialog.get_default_response(), "cancel")

    def test_a_layer_that_cannot_be_written_says_so(self):
        self.changed()
        page = self.open()
        with mock.patch.object(self.layer(), "discard", side_effect=OSError("read-only")), \
                mock.patch.object(self.win, "_toast") as toast, \
                self.assertLogs("openemux.ui.bigpicture.details", level="WARNING"):
            page._discard_changes()
        toast.assert_called_once_with(self.said("details.retroarch_changes.failed"), timeout=5)

    def test_no_store_nothing_to_show_or_discard(self):
        page = self.open()
        with mock.patch.object(self.win.config_manager, "retroarch_user", None):
            page._sync_retroarch_changes()
            self.assertFalse(page.changes_badge.get_visible())
            with mock.patch.object(self.win, "_toast") as toast:
                page._discard_changes()
        toast.assert_not_called()
