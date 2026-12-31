"""The game details dialog (issues 913 and 1082), built against the real window."""

import os
import unittest
from pathlib import Path
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.window_harness import WindowCase

if HAVE_DISPLAY:
    from gi.repository import Adw, Gdk, Gio, GLib, Gtk

    from openemux.core import artwork_sources, metadata_lookup, save_states
    from openemux.core.config import COVER_ART_TYPE_BOXART, COVER_ART_TYPE_CARTRIDGE_LABEL
    from openemux.core.scraper import COVER_ART, LABEL_ART
    from openemux.ui import captures as captures_module
    from openemux.ui import game_details as game_details_module
    from openemux.ui import game_details_artwork as art_module
    from openemux.ui import game_details_form as form_module
    from openemux.ui.game_details import GameDetailsDialog, release_year
    from openemux.ui import window as window_module
    from openemux.ui.game_details_form import _size_text

#: ScreenScraper the only game info source on (issue 1217), as before there
#: were sources; the offline database has tests of its own.
SS_ONLY = [{"id": "screenscraper", "enabled": True}, {"id": "libretro", "enabled": False},
           {"id": "retroachievements", "enabled": False}]
NO_SOURCE = [{"id": "screenscraper", "enabled": False}, {"id": "libretro", "enabled": False},
             {"id": "retroachievements", "enabled": False}]
ON = {"providers": [{"id": "screenscraper", "enabled": True}], "metadata_sources": SS_ONLY,
      "screenscraper_devid": "dev", "screenscraper_devpassword": "pw"}


def _children_of_type(widget, kind):
    """Every descendant of ``widget`` that is a ``kind``, in order, not
    looking inside one once found."""
    found = []
    child = widget.get_first_child()
    while child is not None:
        if isinstance(child, kind):
            found.append(child)
        else:
            found.extend(_children_of_type(child, kind))
        child = child.get_next_sibling()
    return found


def inline(target, *args):
    target(*args)


def idle(_target, *_args):
    """A runner that never runs: no thread, no render."""


class _Core:
    def __init__(self, filename, display_name, version=""):
        self.filename = filename
        self.display_name = display_name
        self.version = version
        self.installed = True


def _descendants(widget):
    child = widget.get_first_child()
    while child is not None:
        yield child
        yield from _descendants(child)
        child = child.get_next_sibling()


def _webp(path):
    """A small WebP at ``path``, or None when gdk-pixbuf cannot write one here."""
    from gi.repository import GdkPixbuf, GLib

    path.parent.mkdir(parents=True, exist_ok=True)
    pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 4, 6)
    pixbuf.fill(0x336699FF)
    try:
        pixbuf.savev(str(path), "webp", [], [])
    except GLib.Error:
        return None
    return path


def _png(path):
    from gi.repository import GdkPixbuf

    path.parent.mkdir(parents=True, exist_ok=True)
    pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 4, 6)
    pixbuf.fill(0x336699FF)
    pixbuf.savev(str(path), "png", [], [])
    return path


class _DetailsCase(WindowCase):
    def setUp(self):
        super().setUp()
        self.rom = self.rom()
        self.store = self.win.game_metadata
        self.cores = [_Core("snes9x_libretro.so", "Snes9x"), _Core("bsnes_libretro.so", "bsnes")]
        catalog = self.win.core_catalog
        for name, value in (
            ("cores_for_console", lambda _console: list(self.cores)),
            ("display_name_for", lambda filename: {c.filename: c.display_name for c in self.cores}.get(filename, filename)),
        ):
            patcher = mock.patch.object(catalog, name, side_effect=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        # Saving renames the file after the metadata by default (issue 1086);
        # the tests of that turn it back on.
        self.win.config_manager.set_rename_on_save(False)

    def dialog(self, tab="summary", lookup_runner=idle, render_runner=idle, rom=None, view_mode="cover"):
        # Opened from the cover view unless a test says otherwise: the hero
        # then shows the box (issue 1275 has its own tests for the cartridge).
        dialog = GameDetailsDialog(
            self.win, rom or self.rom, tab=tab, lookup_runner=lookup_runner, render_runner=render_runner,
            view_mode=view_mode,
        )
        self.addCleanup(dialog.force_close)
        return dialog

    def shells(self, colors=("default", "black"), custom=False):
        """A console with a cartridge drawn in ``colors``."""
        return mock.patch.multiple(
            art_module.cartridge_render,
            has_frame=mock.Mock(return_value=True),
            frame_colors_for=mock.Mock(return_value=list(colors)),
            supports_custom_color=mock.Mock(return_value=custom),
        )

    def covers_dir(self, kind=None):
        kind = kind or COVER_ART
        return self.home.console_dir(self.rom["console"]) / kind


@needs_display
class TheHeroFollowsTheViewTests(_DetailsCase):
    """The Summary's image is the art of the view the game was opened from (issue 1275)."""

    def rendering(self, result):
        """The shell drawn and the render returning ``result``."""
        return mock.patch.multiple(
            art_module.cartridge_render,
            cartridge_frame=mock.Mock(return_value="frame.svg"),
            render_cartridge=mock.Mock(return_value=result),
        )

    def test_from_the_cartridge_view_the_hero_is_the_cartridge(self):
        label = _png(self.covers_dir(LABEL_ART) / f"{self.rom['name']}.png")
        _png(self.covers_dir() / f"{self.rom['name']}.png")
        rendered = _png(self.tmp / "cartridge.png")
        with self.shells(), self.rendering(rendered):
            dialog = self.dialog(render_runner=inline, view_mode="cartridge")
            self.pump()
            render = art_module.cartridge_render.render_cartridge
            self.assertEqual(render.call_args.args[0], label)
        self.assertTrue(dialog.hero_cartridge)
        self.assertEqual(dialog.box_stack.get_visible_child_name(), "cartridge")
        self.assertIsInstance(dialog.box_cartridge.get_paintable(), Gdk.Texture)
        # The box is never what shows, even with a cover on disk.
        dialog.refresh_box()
        self.assertEqual(dialog.box_stack.get_visible_child_name(), "cartridge")

    def test_until_the_render_lands_the_cartridge_slot_waits_empty(self):
        _png(self.covers_dir() / f"{self.rom['name']}.png")
        with self.shells():
            dialog = self.dialog(view_mode="cartridge")
        self.assertEqual(dialog.box_stack.get_visible_child_name(), "cartridge")
        self.assertIsNone(dialog.box_cartridge.get_paintable())

    def test_a_color_staged_in_the_artwork_tab_redraws_the_hero(self):
        first, second = _png(self.tmp / "one.png"), _png(self.tmp / "two.png")
        with self.shells(), self.rendering(first):
            dialog = self.dialog(render_runner=inline, view_mode="cartridge")
            self.pump()
            art_module.cartridge_render.render_cartridge.return_value = second
            with mock.patch.object(dialog, "show_hero_cartridge", wraps=dialog.show_hero_cartridge) as hero:
                dialog.color_row.set_selected(1)
                self.pump()
        hero.assert_called_once_with(second)
        self.assertEqual(dialog.box_stack.get_visible_child_name(), "cartridge")

    def test_a_render_that_fails_shows_the_box_or_the_placeholder(self):
        with self.shells(), self.rendering(None):
            dialog = self.dialog(render_runner=inline, view_mode="cartridge")
            self.pump()
        self.assertTrue(dialog.hero_cartridge_failed)
        self.assertEqual(dialog.box_stack.get_visible_child_name(), "placeholder")
        _png(self.covers_dir() / f"{self.rom['name']}.png")
        dialog.refresh_box()
        self.assertEqual(dialog.box_stack.get_visible_child_name(), "box")

    def test_from_the_cover_and_table_views_the_hero_is_the_box(self):
        _png(self.covers_dir() / f"{self.rom['name']}.png")
        rendered = _png(self.tmp / "cartridge.png")
        for mode in ("cover", "list"):
            with self.subTest(mode=mode), self.shells(), self.rendering(rendered):
                dialog = self.dialog(render_runner=inline, view_mode=mode)
                self.pump()
                self.assertFalse(dialog.hero_cartridge)
                self.assertEqual(dialog.box_stack.get_visible_child_name(), "box")
                # The Artwork tab's preview still renders; the hero ignores it.
                self.assertIsInstance(dialog.cartridge_preview.get_paintable(), Gdk.Texture)
                self.assertIsNone(dialog.box_cartridge.get_paintable())

    def test_a_console_with_no_shell_shows_the_cover_from_the_cartridge_view(self):
        with mock.patch.object(art_module.cartridge_render, "has_frame", return_value=False):
            dialog = self.dialog(view_mode="cartridge")
        self.assertFalse(dialog.hero_cartridge)
        self.assertEqual(dialog.box_stack.get_visible_child_name(), "placeholder")

    def test_without_a_view_mode_it_is_the_windows(self):
        with self.shells(), mock.patch.object(
            type(self.win), "_view_mode", new_callable=mock.PropertyMock, return_value="cartridge"
        ):
            self.assertTrue(self.dialog(view_mode=None).hero_cartridge)

    def test_the_window_opens_it_with_the_view_in_sight(self):
        for mode, expected in (("cartridge", True), ("cover", False), ("list", False)):
            with self.subTest(mode=mode), self.shells(), mock.patch.object(
                type(self.win), "_view_mode", new_callable=mock.PropertyMock, return_value=mode
            ):
                dialog = self.win.open_game_details(self.rom)
                self.addCleanup(dialog.force_close)
                self.assertIs(dialog.hero_cartridge, expected)
                dialog.force_close()
                self.pump()


@needs_display
class TheTabsTests(_DetailsCase):
    def test_five_tabs_in_order_and_summary_first(self):
        dialog = self.dialog()
        pages = dialog.stack.get_pages()
        names = [pages.get_item(i).get_name() for i in range(pages.get_n_items())]
        self.assertEqual(names, ["summary", "info", "artwork", "file", "personal"])
        self.assertEqual(
            [pages.get_item(i).get_title() for i in range(pages.get_n_items())],
            [self.said(f"details.tab.{name}") for name in names],
        )
        self.assertEqual(dialog.visible_tab(), "summary")
        self.assertIs(dialog.switcher.get_stack(), dialog.stack)
        self.assertIs(dialog.switcher_bar.get_stack(), dialog.stack)

    def test_it_opens_on_the_tab_asked_for(self):
        self.assertEqual(self.dialog(tab="artwork").visible_tab(), "artwork")
        dialog = self.dialog(tab="nonsense")
        self.assertEqual(dialog.visible_tab(), "summary")
        self.assertEqual(dialog.show_tab("personal"), "personal")
        self.assertEqual(dialog.visible_tab(), "personal")
        # The names from before issue 1086 still lead somewhere.
        self.assertEqual(dialog.show_tab("notes"), "personal")
        self.assertEqual(dialog.show_tab("hack"), "info")

    def test_the_tabs_move_down_below_the_width_they_need(self):
        dialog = self.dialog()
        width = dialog.tabs_width()
        self.assertGreater(width, 2 * game_details_module.HEADER_SIDE_ROOM)
        with mock.patch.object(dialog.switcher, "get_root", return_value=self.win):
            self.assertEqual(dialog.fit_tabs(), f"max-width: {width}px")
            self.assertEqual(dialog.narrow.get_condition().to_string(), f"max-width: {width}px")
            with mock.patch.object(dialog.switcher, "measure", return_value=(0, 0, -1, -1)):
                self.assertEqual(dialog.tabs_width(), 0)
                self.assertIsNone(dialog.fit_tabs())
        with mock.patch.object(dialog, "fit_tabs") as fit:
            dialog._on_map(dialog)
        fit.assert_called_once_with()
        # Out of the header (opened narrow): not measured until it is back.
        with mock.patch.object(dialog.switcher, "get_root", return_value=None):
            self.assertIsNone(dialog.fit_tabs())

    def test_the_tabs_are_the_navigations_root_page(self):
        dialog = self.dialog()
        self.assertIs(dialog.get_child(), dialog.toast_overlay)
        self.assertIs(dialog.toast_overlay.get_child(), dialog.navigation)
        self.assertEqual(dialog.navigation.get_visible_page().get_tag(), "details")
        page = Adw.NavigationPage(title="x", child=Adw.Bin())
        dialog.navigation_push(page)
        self.assertIs(dialog.navigation.get_visible_page(), page)


@needs_display
class TheSummaryTests(_DetailsCase):
    def test_the_hero_names_the_game_and_its_release(self):
        self.store.set_fields(self.rom["path"], {
            "release_date": "1994-03-11", "region": "Japan", "version": "Rev 1",
            "developer": "Square", "publisher": "Nintendo", "rating": "4",
        })
        dialog = self.dialog()
        self.assertEqual(dialog.name_label.get_label(), self.rom["name"])
        console = dialog.release_label.get_label().split(" · ")[0]
        self.assertEqual(dialog.release_label.get_label(), f"{console} · 1994 · Japan · Rev 1")
        self.assertEqual(dialog.credits_label.get_label(), "Square · Nintendo")
        self.assertEqual(dialog.summary_stars.rating, "4")
        self.assertEqual(dialog.played_label.get_label(), self.said("details.never_played"))

    def test_what_is_unknown_is_left_out(self):
        dialog = self.dialog()
        self.assertNotIn(" · ", dialog.release_label.get_label())
        self.assertFalse(dialog.credits_label.get_visible())
        self.assertEqual(dialog.summary_stars.rating, "")

    def test_the_summarys_stars_rate_at_once(self):
        # Issue 1086: like Favorite, no Save needed; Personal follows.
        dialog = self.dialog()
        with mock.patch.object(self.win.metadata, "refresh_rom") as refresh:
            dialog.summary_stars.star_buttons[3].emit("clicked")
        refresh.assert_called_once_with(self.rom)
        self.assertEqual(self.store.value(self.rom["path"], "rating"), "4")
        self.assertEqual(dialog.rating_row.rating, "4")
        self.assertFalse(dialog.is_dirty())
        icons = [button.get_icon_name() for button in dialog.summary_stars.star_buttons]
        self.assertEqual(icons, ["starred-symbolic"] * 4 + ["non-starred-symbolic"])
        # The star of the rating in place takes it away.
        dialog.summary_stars.star_buttons[3].emit("clicked")
        self.assertEqual(self.store.value(self.rom["path"], "rating"), "")
        self.assertEqual(dialog.rating_row.rating, "")

    def test_rating_from_the_summary_keeps_a_pending_edit(self):
        dialog = self.dialog()
        dialog.rows["region"].set_text("Japan")
        dialog.rate("2")
        self.assertTrue(dialog.is_dirty())
        dialog.save()
        self.assertEqual(self.store.get(self.rom["path"]), {"region": "Japan", "rating": "2"})

    def test_release_year(self):
        self.assertEqual(release_year("2004-09-07"), "2004")
        self.assertEqual(release_year(" 1991 "), "1991")
        self.assertEqual(release_year("Sept 2004"), "")
        self.assertEqual(release_year(None), "")

    def test_a_display_title_names_the_game(self):
        self.store.set_fields(self.rom["path"], {"title": "Chrono"})
        dialog = self.dialog()
        self.assertEqual(dialog.name_label.get_label(), "Chrono")
        self.assertEqual(dialog.narrow_title.get_title(), "Chrono")

    def test_a_played_game_says_when_and_for_how_long(self):
        self.win.play_history.record_launch(self.rom["path"])
        self.win.play_history.record_play_time(self.rom["path"], 600)
        dialog = self.dialog()
        self.assertEqual(dialog.played_label.get_label(), self.win.play_caption(self.rom))

    def test_without_a_cover_a_placeholder_stands_in(self):
        dialog = self.dialog()
        self.assertEqual(dialog.box_stack.get_visible_child_name(), "placeholder")
        self.assertIsNone(dialog.box_art.texture)

    def test_with_a_cover_the_box_shows_it(self):
        _png(self.covers_dir() / f"{self.rom['name']}.png")
        dialog = self.dialog()
        self.assertEqual(dialog.box_stack.get_visible_child_name(), "box")
        self.assertIsNotNone(dialog.box_art.texture)

    def test_play_closes_then_launches(self):
        dialog = self.dialog()
        with mock.patch.object(self.win, "on_launch_game") as launch, \
                mock.patch.object(dialog, "force_close") as close:
            dialog.play_button.emit("clicked")
        launch.assert_called_once_with(self.rom)
        close.assert_called_once()

    def test_play_together_is_shown_where_the_context_menu_offers_it(self):
        """Issue 1258: the pill follows the context menu's own rule."""
        dialog = self.dialog()
        self.assertTrue(self.win.can_play_together(self.rom))
        self.assertTrue(dialog.play_together_button.get_visible())
        content = dialog.play_together_button.get_child()
        self.assertEqual(content.get_label(), self.said("netplay.menu.play_together"))
        self.assertEqual(content.get_icon_name(), "system-users-symbolic")
        with mock.patch.object(self.win, "can_play_together", return_value=False):
            dialog.refresh_hero()
        self.assertFalse(dialog.play_together_button.get_visible())

    def test_play_together_opens_host_and_join(self):
        dialog = self.dialog()
        with mock.patch.object(game_details_module, "show_menu") as shown:
            dialog.play_together_button.emit("clicked")
        button, entries = shown.call_args.args
        self.assertIs(button, dialog.play_together_button)
        self.assertEqual(
            [entry[0] for entry in entries], [self.said("netplay.menu.host"), self.said("netplay.menu.join_game")]
        )
        with mock.patch.object(self.win, "play_together") as host, \
                mock.patch.object(self.win, "join_game") as join, \
                mock.patch.object(dialog, "force_close") as close:
            entries[0][1]()
            host.assert_called_once_with(self.rom)
            entries[1][1]()
            join.assert_called_once_with(self.rom)
        self.assertEqual(close.call_count, 2)

    def test_play_together_asks_first_about_an_unsaved_edit(self):
        dialog = self.dialog()
        with mock.patch.object(dialog, "is_dirty", return_value=True), \
                mock.patch.object(self.win, "play_together") as host, \
                mock.patch.object(Adw.AlertDialog, "present"):
            dialog.play_together_entries()[0][1]()
            host.assert_not_called()
            self.assertIsNotNone(dialog.leave_question)
            with mock.patch.object(dialog, "force_close"):
                dialog.leave_question.emit("response", "discard")
        host.assert_called_once_with(self.rom)

    def test_the_favorite_button_toggles_and_relabels(self):
        dialog = self.dialog()
        content = dialog.favorite_content
        self.assertIs(dialog.favorite_button.get_child(), content)
        self.assertEqual(content.get_label(), self.said("context.favorite.add"))
        self.assertEqual(content.get_icon_name(), "non-starred-symbolic")
        dialog.favorite_button.emit("clicked")
        self.assertTrue(self.win.playlist_manager.is_favorite(self.rom["path"]))
        self.assertEqual(content.get_label(), self.said("context.favorite.remove"))
        self.assertEqual(content.get_icon_name(), "starred-symbolic")


def _children(box):
    child, found = box.get_first_child(), []
    while child is not None:
        found.append(child)
        child = child.get_next_sibling()
    return found


@needs_display
class TheSectionOrderTests(_DetailsCase):
    """Issue 1072: the save states right under Play, above the achievements."""

    def test_the_save_states_follow_the_hero(self):
        dialog = self.dialog()
        children = _children(dialog.body)
        # The starting points above the states (issue 1215), hidden with none.
        self.assertIs(children[1], dialog.starting_points_group)
        self.assertFalse(dialog.starting_points_group.get_visible())
        self.assertIs(children[2], dialog.states_group)
        # The in-game save's history under the states (issue 1168), then
        # the screenshots (issue 1133).
        self.assertIs(children[3], dialog.save_history_group)
        self.assertIs(children[4], dialog.screenshots_group)
        # Signed out: the line asking for an account (issue 1227).
        self.assertIsNone(dialog.achievements_group)
        self.assertIs(children[5], dialog.achievements_setup)
        self.assertIs(children[6], dialog.settings_group)
        self.assertIs(children[-1], dialog.collections_group)

    def test_the_achievements_come_after_the_save_states(self):
        with mock.patch.object(self.win.achievements, "enabled", return_value=True), \
                mock.patch.object(self.win.achievements, "details", return_value=(None, None)):
            dialog = self.dialog()
        children = _children(dialog.body)
        self.assertEqual(
            children[2:7],
            [dialog.states_group, dialog.save_history_group, dialog.screenshots_group,
             dialog.achievements_group, dialog.settings_group],
        )


@needs_display
class ThePerGameSettingsTests(_DetailsCase):
    def test_the_rows_show_the_console_default_and_its_source(self):
        dialog = self.dialog()
        self.assertEqual(dialog.core_row.get_selected(), 0)
        # No subtitle (issue 1097): the selection already says it.
        self.assertFalse(dialog.core_row.get_subtitle())
        self.assertFalse(dialog.core_row.reset_button.get_visible())
        self.assertEqual(dialog.core_row.get_model().get_string(0), self.said("details.console_default", value="Snes9x"))
        self.assertEqual(dialog.core_row.get_model().get_string(2), "bsnes")

    def test_each_core_and_the_default_carry_the_version(self):
        # Issue 1405: "Snes9x v1.61"; "Git" is no version.
        self.cores[:] = [_Core("snes9x_libretro.so", "Snes9x", "1.61"), _Core("bsnes_libretro.so", "bsnes", "Git")]
        model = self.dialog().core_row.get_model()
        self.assertEqual(model.get_string(0), self.said("details.console_default", value="Snes9x v1.61"))
        self.assertEqual([model.get_string(1), model.get_string(2)], ["Snes9x v1.61", "bsnes"])

    def test_a_rescan_relabels_the_core_row(self):
        # Code review of PR 1409: "Update cores" ends with the dialog open.
        self.cores[:] = [_Core("snes9x_libretro.so", "Snes9x", "1.61")]
        dialog = self.dialog()
        self.cores[:] = [_Core("snes9x_libretro.so", "Snes9x", "1.62")]
        dialog.sync_core_row()
        self.assertEqual(dialog.core_row.get_model().get_string(1), "Snes9x v1.62")

    def test_a_console_override_is_the_default_the_row_names(self):
        self.config.set_console_core_override("SFC", "bsnes_libretro.so")
        dialog = self.dialog()
        self.assertEqual(
            dialog.core_row.get_model().get_string(0), self.said("details.console_default", value="bsnes")
        )

    def test_picking_a_core_sets_the_override_and_reset_clears_it(self):
        dialog = self.dialog()
        dialog.core_row.set_selected(2)
        self.assertEqual(self.config.get_rom_core_override(self.rom["path"]), "bsnes_libretro.so")
        self.assertFalse(dialog.core_row.get_subtitle())
        self.assertTrue(dialog.core_row.reset_button.get_visible())
        dialog.core_row.reset_button.emit("clicked")
        self.assertIsNone(self.config.get_rom_core_override(self.rom["path"]))
        self.assertEqual(dialog.core_row.get_selected(), 0)
        self.assertFalse(dialog.core_row.reset_button.get_visible())
        # Acting at once, a core is never part of the pending edit.
        self.assertFalse(dialog.is_dirty())

    def test_an_optional_core_is_offered_and_the_row_rebuilt_once_it_is_settled(self):
        # Issue 1025: PokeDaisy is listed before it is downloaded; picking it
        # waits for the download, and the row then shows what was kept.
        offered = [mock.Mock(filename="pokedaisy_libretro.so", display_name="PokeDaisy · download", installed=False)]
        with mock.patch.object(self.win.core_catalog, "downloadable_for_console", return_value=offered):
            dialog = self.dialog()
            last = dialog.core_row.get_model().get_n_items() - 1
            self.assertEqual(dialog.core_row.get_model().get_string(last), "PokeDaisy · download")
            with mock.patch.object(self.win, "core_needs_download", return_value=True), mock.patch.object(
                self.win, "set_rom_core"
            ) as set_core, mock.patch.object(dialog, "_sync_settings") as sync:
                dialog.core_row.set_selected(last)
                set_core.call_args.kwargs["on_done"](False)
        sync.assert_called_once()

    def test_a_notification_that_changes_nothing_writes_nothing(self):
        # GTK may echo notify::selected after the row was rebuilt; the
        # handlers compare with what is stored before writing.
        self.config.set_rom_core(self.rom["path"], "bsnes_libretro.so")
        self.config.set_rom_shader(self.rom["path"], "SFC", "disabled")
        dialog = self.dialog()
        with mock.patch.object(self.win, "set_rom_core") as core, mock.patch.object(
            self.win, "set_rom_shader"
        ) as shader:
            dialog._on_core_selected(dialog.core_row, None)
            dialog._on_shader_selected(dialog.shader_row, None)
        core.assert_not_called()
        shader.assert_not_called()

    def test_an_existing_override_opens_selected(self):
        self.config.set_rom_core(self.rom["path"], "bsnes_libretro.so")
        dialog = self.dialog()
        self.assertEqual(dialog.core_row.get_selected(), 2)
        self.assertTrue(dialog.core_row.reset_button.get_visible())

    def test_the_shader_row_writes_the_per_game_shader(self):
        dialog = self.dialog()
        options = dialog.shader_row.options
        self.assertTrue(options)
        dialog.shader_row.set_selected(1)
        self.assertEqual(self.config.get_rom_shader_override(self.rom["path"]), options[0])
        dialog.shader_row.reset_button.emit("clicked")
        self.assertIsNone(self.config.get_rom_shader_override(self.rom["path"]))

    def test_a_selection_outside_the_options_means_the_default(self):
        dialog = self.dialog()
        dialog.core_row.options = []
        self.assertIsNone(dialog._chosen(dialog.core_row))

    def test_no_core_installed_names_none(self):
        self.cores.clear()
        dialog = self.dialog()
        self.assertEqual(
            dialog.core_row.get_model().get_string(0),
            self.said("details.console_default", value=self.said("context.core.none")),
        )

    def test_the_cheats_row_is_hidden_where_the_core_takes_none(self):
        # Issue 1392: Azahar has no cheats.
        self.assertTrue(self.dialog().cheats_row.get_visible())
        rom = {**self.rom, "console": "N3DS"}
        self.assertFalse(self.dialog(rom=rom).cheats_row.get_visible())

    def test_no_sign_in_hint_where_retroachievements_has_no_sets(self):
        # Issue 1392: signing in would show nothing for a 3DS game.
        self.assertTrue(self.dialog().achievements_setup.get_visible())
        rom = {**self.rom, "console": "N3DS"}
        self.assertFalse(self.dialog(rom=rom).achievements_setup.get_visible())

    def test_the_cheats_row_opens_the_cheats_and_reads_them_again(self):
        dialog = self.dialog()
        cheats = mock.Mock()
        with mock.patch.object(self.win, "open_cheats_dialog", return_value=cheats) as open_it:
            dialog.cheats_row.emit("activated")
        open_it.assert_called_once_with(self.rom)
        self.assertEqual(cheats.connect.call_args.args[0], "closed")
        with mock.patch.object(dialog, "_sync_cheats") as sync:
            cheats.connect.call_args.args[1](cheats)
        sync.assert_called_once_with()


@needs_display
class TheSaveStatesTests(_DetailsCase):
    def _state(self, slot, thumbnail=False):
        states_dir = self.config.get_console_states_dir(self.rom["console"])
        states_dir.mkdir(parents=True, exist_ok=True)
        stem = save_states.rom_state_stem(self.rom["path"])
        suffix = f".state{slot}" if slot else ".state"
        (states_dir / f"{stem}{suffix}").write_bytes(b"state")
        if thumbnail:
            _png(states_dir / f"{stem}{suffix}.png")

    def test_no_state_says_so(self):
        dialog = self.dialog()
        self.assertEqual(dialog.state_rows, [])
        self.assertIsNotNone(dialog.states_group.get_first_child())

    def test_each_state_gets_a_row_and_load_launches_into_it(self):
        self._state(3, thumbnail=True)
        self._state(0)
        dialog = self.dialog()
        self.assertEqual([row.slot for row in dialog.state_rows], [0, 3])
        shots = [p for p in _descendants(dialog.state_rows[1]) if isinstance(p, Gtk.Picture)]
        self.assertEqual(len(shots), 1)
        self.assertIsInstance(shots[0].get_paintable(), Gdk.Texture)
        self.assertFalse(
            [p for p in _descendants(dialog.state_rows[0]) if isinstance(p, Gtk.Picture)]
        )
        with mock.patch.object(self.win, "launch_rom_at_state") as launch, \
                mock.patch.object(dialog, "force_close") as close:
            dialog.state_rows[1].get_activatable_widget().emit("clicked")
        launch.assert_called_once_with(self.rom, 3)
        close.assert_called_once()

    def test_the_automatic_state_is_listed_when_play_would_resume_it(self):
        with mock.patch.object(self.win, "has_auto_state", return_value=True):
            dialog = self.dialog()
        self.assertIsNotNone(dialog.states_group.get_first_child())
        self.assertEqual(dialog.state_rows, [])


@needs_display
class StartingPointsGroupTests(_DetailsCase):
    """Issue 1215: the game's starting points, above its save states."""

    def _point(self, name="Final level", thumbnail=True):
        source = self.tmp / f"{len(name)}.state"
        source.write_bytes(b"state")
        picture = None
        if thumbnail:
            picture = _png(self.tmp / f"{len(name)}.png")
        return self.win.starting_points.create(self.rom["path"], self.rom["console"], source, name, thumbnail=picture)

    def test_none_hides_the_group(self):
        dialog = self.dialog()
        self.assertFalse(dialog.starting_points_group.get_visible())
        self.assertEqual(dialog.starting_point_rows, [])

    def test_a_row_per_point_and_play_leaves_then_plays(self):
        first = self._point("<b>Final</b> level")
        self._point("Boss rush", thumbnail=False)
        dialog = self.dialog()
        self.assertTrue(dialog.starting_points_group.get_visible())
        rows = dialog.starting_point_rows
        self.assertEqual([row.point.name for row in rows], ["<b>Final</b> level", "Boss rush"])
        self.assertEqual(rows[0].get_title(), "&lt;b&gt;Final&lt;/b&gt; level")
        self.assertEqual(len([p for p in _descendants(rows[0]) if isinstance(p, Gtk.Picture)]), 1)
        self.assertFalse([p for p in _descendants(rows[1]) if isinstance(p, Gtk.Picture)])
        with mock.patch.object(self.win.starting_point_actions, "play") as play, \
                mock.patch.object(dialog, "force_close") as close:
            rows[0].play.emit("clicked")
        play.assert_called_once()
        # By id: on Windows the folder read back is spelled with other separators.
        rom, point = play.call_args.args
        self.assertEqual((rom, point.id), (self.rom, first.id))
        close.assert_called_once()

    def test_the_more_button_opens_the_menu_without_play(self):
        self._point()
        dialog = self.dialog()
        with mock.patch.object(game_details_module, "show_menu") as shown:
            dialog.starting_point_rows[0].more.emit("clicked")
        labels = [entry[0] for entry in shown.call_args.args[1] if entry is not None]
        self.assertNotIn(self.said("starting_points.play"), labels)
        self.assertIn(self.said("starting_points.rename"), labels)

    def test_refresh_reads_them_again_in_place(self):
        dialog = self.dialog()
        old = dialog.starting_points_group
        self._point()
        dialog.refresh_starting_points()
        self.assertIsNot(dialog.starting_points_group, old)
        self.assertIs(dialog.starting_points_group.get_parent(), dialog.body)
        self.assertIs(dialog.starting_points_group.get_next_sibling(), dialog.states_group)
        self.assertEqual(len(dialog.starting_point_rows), 1)


@needs_display
class TheCaptureActionsTests(_DetailsCase):
    """Issue 1133: a state's menu, the folder buttons and the screenshots."""

    def _state(self, slot=1, mtime=100):
        states_dir = self.config.get_console_states_dir(self.rom["console"])
        states_dir.mkdir(parents=True, exist_ok=True)
        path = states_dir / f"{save_states.rom_state_stem(self.rom['path'])}.state{slot}"
        path.write_bytes(b"state")
        os.utime(path, (mtime, mtime))
        return path

    def _shot(self, stamp="261201-100000", mtime=100):
        shots_dir = self.config.get_console_screenshots_dir(self.rom["console"])
        path = _png(shots_dir / f"{save_states.rom_state_stem(self.rom['path'])}-{stamp}.png")
        os.utime(path, (mtime, mtime))
        return path

    def _menu(self, button):
        with mock.patch.object(captures_module, "show_menu") as shown, \
                mock.patch.object(game_details_module, "show_menu", shown):
            button.emit("clicked")
        return shown.call_args[0][1]

    def test_no_files_no_folder_buttons(self):
        dialog = self.dialog()
        self.assertFalse(dialog.states_reveal.get_visible())
        self.assertFalse(dialog.screenshots_reveal.get_visible())
        self.assertEqual(dialog.screenshot_tiles, [])
        self.assertIsNone(dialog.see_all_screenshots)

    def test_the_states_button_selects_every_state_newest_first(self):
        old, new = self._state(1, 100), self._state(2, 200)
        dialog = self.dialog()
        self.assertTrue(dialog.states_reveal.get_visible())
        with mock.patch.object(self.win, "_reveal_in_file_manager") as reveal:
            dialog.states_reveal.emit("clicked")
        reveal.assert_called_once_with([new, old])

    def test_a_state_rows_menu_offers_the_folder_and_delete(self):
        self._state(1)
        dialog = self.dialog()
        entries = self._menu(dialog.state_rows[0].more)
        labels = [entry[0] for entry in entries if entry is not None]
        self.assertEqual(
            labels,
            [self.win.t("starting_points.make"), self.win.t("captures.reveal"), self.win.t("captures.delete")],
        )

    def test_screenshots_show_the_newest_and_see_all_lists_them_all(self):
        for index in range(4):
            self._shot(stamp=f"26120{index}-100000", mtime=100 + index)
        dialog = self.dialog()
        self.assertEqual(len(dialog.screenshot_tiles), 3)
        self.assertEqual(dialog.see_all_screenshots.get_title(), self.win.t("details.screenshots.see_all", count=4))
        with mock.patch.object(dialog, "navigation_push") as push:
            dialog.see_all_screenshots.emit("activated")
        page = push.call_args[0][0]
        self.assertEqual(page.get_tag(), "screenshots")
        self.assertEqual(len(dialog.all_screenshot_tiles), 4)
        entries = self._menu(dialog.screenshot_tiles[0])
        self.assertNotIn(self.win.t("captures.details"), [e[0] for e in entries if e is not None])

    def test_no_screenshot_says_how_to_take_one(self):
        dialog = self.dialog()
        row = dialog.screenshots_group.get_first_child()
        self.assertIsNotNone(row)
        texts = [w.get_title() for w in _descendants(dialog.screenshots_group) if isinstance(w, Adw.ActionRow)]
        self.assertIn(self.win.t("details.screenshots.empty", hotkey="F8"), texts)

    def test_a_delete_rebuilds_both_groups_and_leaves_the_full_list(self):
        path = self._shot()
        dialog = self.dialog()
        dialog.see_all_screenshots.emit("activated")
        self.assertEqual(dialog.navigation.get_visible_page().get_tag(), "screenshots")
        old_states, old_shots = dialog.states_group, dialog.screenshots_group
        path.unlink()
        dialog.refresh_captures()
        self.assertIsNot(dialog.states_group, old_states)
        self.assertIsNot(dialog.screenshots_group, old_shots)
        self.assertEqual(dialog.screenshot_tiles, [])
        self.assertEqual(dialog.navigation.get_visible_page().get_tag(), "details")
        dialog.refresh_captures()
        self.assertEqual(dialog.navigation.get_visible_page().get_tag(), "details")


@needs_display
class TheCollectionsTests(_DetailsCase):
    def test_the_playlist_switches_follow_membership(self):
        slug = self.win.collection_manager.create("RPGs")
        dialog = self.dialog()
        row = dialog.collection_rows[0]
        self.assertFalse(row.get_active())
        row.set_active(True)
        self.assertTrue(self.win.collection_manager.contains(slug, self.rom["path"]))
        row.set_active(False)
        self.assertFalse(self.win.collection_manager.contains(slug, self.rom["path"]))

    def test_a_switch_notified_while_building_is_ignored(self):
        self.win.collection_manager.create("RPGs")
        dialog = self.dialog()
        dialog._building = True
        with mock.patch.object(self.win, "toggle_rom_in_collection") as toggle:
            dialog.collection_rows[0].set_active(True)
        toggle.assert_not_called()
        dialog._building = False

    def test_a_switch_already_in_step_changes_nothing(self):
        slug = self.win.collection_manager.create("RPGs")
        self.win.collection_manager.add(slug, [self.rom["path"]])
        dialog = self.dialog()
        with mock.patch.object(self.win, "toggle_rom_in_collection") as toggle:
            dialog._on_collection_toggled(dialog.collection_rows[0], None)
        toggle.assert_not_called()

    def test_a_new_playlist_takes_the_game_and_closes(self):
        dialog = self.dialog()
        with mock.patch.object(self.win, "create_collection_and_add") as create, \
                mock.patch.object(dialog, "force_close") as close:
            dialog.new_collection_row.emit("activated")
        create.assert_called_once_with(self.rom)
        close.assert_called_once()


@needs_display
class TheGameInfoTests(_DetailsCase):
    def test_the_fields_open_with_what_is_stored(self):
        self.store.set_fields(self.rom["path"], {
            "developer": "Square", "hack_author": "Me", "notes": "Hi", "rating": "3",
        })
        dialog = self.dialog()
        self.assertEqual(dialog.rows["developer"].get_text(), "Square")
        self.assertEqual(dialog.rows["hack_author"].get_text(), "Me")
        self.assertEqual(dialog._form_value("notes"), "Hi")
        self.assertEqual(dialog.rating_row.rating, "3")
        # No title stored: the file's name, which is not a title.
        self.assertEqual(dialog.rows["title"].get_text(), self.rom["name"])
        self.assertEqual(dialog.metadata_values()["title"], "")
        self.assertFalse(dialog.is_dirty())
        self.assertFalse(dialog.save_bar.get_revealed())
        self.assertTrue(dialog.get_can_close())

    def test_an_edit_shows_the_save_bar_and_save_keeps_it(self):
        dialog = self.dialog()
        dialog.rows["region"].set_text("Japan")
        dialog.rows["title"].set_text("Chrono")
        dialog.notes_view.get_buffer().set_text("Beat it")
        dialog.rating_row.star_buttons[4].emit("clicked")
        self.assertTrue(dialog.is_dirty())
        self.assertTrue(dialog.save_bar.get_revealed())
        self.assertFalse(dialog.get_can_close())
        with mock.patch.object(self.win.metadata, "refresh_rom") as refresh:
            dialog.save_button.emit("clicked")
        refresh.assert_called_once_with(self.rom, retitled=True)
        self.assertEqual(
            self.store.get(self.rom["path"]),
            {"region": "Japan", "title": "Chrono", "notes": "Beat it", "rating": "5"},
        )
        self.assertFalse(dialog.is_dirty())
        self.assertFalse(dialog.save_bar.get_revealed())
        self.assertEqual(dialog.name_label.get_label(), "Chrono")
        self.assertEqual(dialog.summary_stars.rating, "5")

    def test_save_writes_only_what_was_edited_over_what_is_stored_now(self):
        # Code review: a lookup or an agent may change the game meanwhile.
        dialog = self.dialog()
        dialog.rows["region"].set_text("Japan")
        self.store.set_fields(self.rom["path"], {"genre": "RPG", "developer": "Square"})
        with self.shells(), mock.patch.object(self.win, "set_rom_cartridge_color") as color:
            self.config.set_rom_cartridge_color(self.rom["path"], "SFC", "black")
            dialog.save()
        color.assert_not_called()
        self.assertEqual(
            self.store.get(self.rom["path"]),
            {"genre": "RPG", "developer": "Square", "region": "Japan"},
        )
        with mock.patch.object(self.win.metadata, "refresh_rom") as refresh:
            dialog.save()  # nothing edited since: nothing written
        refresh.assert_called_once_with(self.rom, retitled=False)

    def test_an_arcade_set_shows_its_title_and_keeping_it_stores_none(self):
        # Issue 1142: the set's title is the default, not a title of the user's.
        rom = {"name": "sf2", "path": str(self.home.roms / "ARCADE" / "sf2.zip"), "console": "ARCADE"}
        dialog = self.dialog(rom=rom)
        title = "Street Fighter II: The World Warrior (World 910522)"
        self.assertEqual(dialog.rows["title"].get_text(), title)
        self.assertEqual(dialog.metadata_values()["title"], "")
        dialog.rows["title"].set_text("SF2")
        self.assertEqual(dialog.metadata_values()["title"], "SF2")

    def test_a_save_that_keeps_the_title_is_no_retitle(self):
        dialog = self.dialog()
        dialog.rows["region"].set_text("Japan")
        with mock.patch.object(self.win.metadata, "refresh_rom") as refresh:
            dialog.save()
        refresh.assert_called_once_with(self.rom, retitled=False)

    def test_revert_puts_the_stored_values_back(self):
        self.store.set_fields(self.rom["path"], {"title": "Chrono", "rating": "2"})
        dialog = self.dialog()
        dialog.rows["title"].set_text("Other")
        dialog.rows["developer"].set_text("X")
        dialog.rating_row.set_rating("")
        dialog.notes_view.get_buffer().set_text("note")
        dialog.revert_button.emit("clicked")
        self.assertEqual(dialog.rows["title"].get_text(), "Chrono")
        self.assertEqual(dialog.rows["developer"].get_text(), "")
        self.assertEqual(dialog.rating_row.rating, "2")
        self.assertEqual(dialog._form_value("notes"), "")
        self.assertFalse(dialog.is_dirty())

    def test_the_title_group_holds_the_title_and_subtitle(self):
        # Issue 1086: no File name row, no "Use file name"; clearing the
        # title falls back to the file name.
        self.store.set_fields(self.rom["path"], {"title": "Chrono"})
        dialog = self.dialog()
        self.assertFalse(hasattr(dialog, "file_name_row"))
        self.assertTrue(dialog.rows["subtitle"].is_ancestor(dialog.title_group))
        self.assertTrue(dialog.rows["title"].is_ancestor(dialog.title_group))
        dialog.rows["title"].set_text("")
        self.assertEqual(dialog.metadata_values()["title"], "")
        dialog.save()
        self.assertEqual(self.store.title(self.rom["path"]), "")

    def test_the_groups_of_game_info(self):
        dialog = self.dialog()
        info = dialog.pages["info"]

        def fields_of(group):
            return [f for f, row in dialog.rows.items() if row.is_ancestor(group)]

        groups = [child for child in _children_of_type(info, Adw.PreferencesGroup)]
        self.assertEqual(fields_of(groups[0]), ["title", "subtitle"])
        self.assertEqual(fields_of(groups[1]), ["genre", "series", "players", "developer", "publisher"])
        self.assertEqual(
            fields_of(groups[2]), ["version", "region", "languages", "release_date", "product_code"]
        )
        self.assertEqual(
            fields_of(groups[3]), ["hack_author", "hack_version", "base_game", "base_rom_version"]
        )
        self.assertTrue(dialog.hack_row.is_ancestor(groups[3]))

    def test_the_rating_row(self):
        dialog = self.dialog()
        row = dialog.rating_row
        self.assertEqual(row.get_subtitle(), self.said("details.rating.none"))
        self.assertFalse(row.clear_button.get_sensitive())
        row.star_buttons[2].emit("clicked")
        self.assertEqual(row.rating, "3")
        self.assertEqual(row.get_subtitle(), self.said("details.rating.value", value="3"))
        icons = [button.get_icon_name() for button in row.star_buttons]
        self.assertEqual(icons, ["starred-symbolic"] * 3 + ["non-starred-symbolic"] * 2)
        self.assertTrue(row.star_buttons[0].has_css_class("rating-star-on"))
        self.assertFalse(row.star_buttons[3].has_css_class("rating-star-on"))
        with mock.patch.object(row, "_on_changed") as changed:
            row.set_rating("3")
            changed.assert_not_called()
            row.set_rating("9")
        changed.assert_called_once_with()
        self.assertEqual(row.rating, "")
        row.set_rating("4")
        row.clear_button.emit("clicked")
        self.assertEqual(row.rating, "")
        standalone = form_module.RatingRow(self.win.t, "bogus")
        standalone.set_rating("2")
        self.assertEqual(standalone.rating, "2")

    def test_the_personal_tab_holds_the_rating_and_the_notes(self):
        dialog = self.dialog()
        personal = dialog.pages["personal"]
        self.assertTrue(dialog.rating_row.is_ancestor(personal))
        self.assertTrue(dialog.notes_view.is_ancestor(personal))
        self.assertTrue(dialog.rows["base_game"].is_ancestor(dialog.pages["info"]))


@needs_display
class TheRomHackTests(_DetailsCase):
    """The ROM hack row with its switch (issue 1086)."""

    def hack_rom(self, name="monomyth_v1_2"):
        path = Path(self.rom["path"]).with_name(f"{name}.gba")
        path.write_bytes(b"hack")
        return dict(self.rom, path=str(path), name=name)

    def test_off_and_collapsed_for_most_games(self):
        dialog = self.dialog()
        self.assertFalse(dialog.is_hack())
        self.assertFalse(dialog.hack_row.get_expanded())
        self.assertTrue(dialog.hack_row.get_show_enable_switch())
        self.assertEqual(dialog.metadata_values()["rom_hack"], "")

    def test_on_for_a_flagged_game_or_one_with_hack_fields(self):
        self.store.set_fields(self.rom["path"], {"rom_hack": "1"})
        self.assertTrue(self.dialog().is_hack())
        self.store.set_fields(self.rom["path"], {"base_game": "FireRed"})
        dialog = self.dialog()
        self.assertTrue(dialog.is_hack())
        self.assertTrue(dialog.hack_row.get_expanded())

    def test_turning_it_on_takes_the_file_names_version(self):
        rom = self.hack_rom()
        dialog = self.dialog(rom=rom)
        dialog.hack_row.set_enable_expansion(True)
        self.assertTrue(dialog.hack_row.get_expanded())
        self.assertEqual(dialog.rows["hack_version"].get_text(), "1.2")
        self.assertEqual(dialog.rows["version"].get_text(), "")
        self.assertTrue(dialog.is_dirty())
        dialog.save()
        self.assertEqual(self.store.get(rom["path"]), {"rom_hack": "1", "hack_version": "1.2"})
        again = self.dialog(rom=rom)
        self.assertTrue(again.is_hack())
        self.assertEqual(again.rows["hack_version"].get_text(), "1.2")

    def test_a_release_version_that_is_the_hacks_moves(self):
        rom = self.hack_rom("Pokemon - Monomyth v1.2")
        self.store.set_fields(rom["path"], {"version": "v1.2"})
        dialog = self.dialog(rom=rom)
        dialog.set_hack(True)
        dialog._on_hack_toggled()
        self.assertEqual(dialog.rows["hack_version"].get_text(), "1.2")
        self.assertEqual(dialog.rows["version"].get_text(), "")

    def test_a_revision_in_the_name_is_not_the_hacks(self):
        rom = self.hack_rom("SMW (USA) (Rev 1) [h1]")
        self.store.set_fields(rom["path"], {"version": "Rev 1"})
        dialog = self.dialog(rom=rom)
        dialog.hack_row.set_enable_expansion(True)
        self.assertEqual(dialog.rows["hack_version"].get_text(), "")
        self.assertEqual(dialog.rows["version"].get_text(), "Rev 1")

    def test_what_was_typed_is_kept(self):
        rom = self.hack_rom()
        self.store.set_fields(rom["path"], {"version": "Rev 1"})
        dialog = self.dialog(rom=rom)
        dialog.rows["hack_version"].set_text("2.0")
        dialog.hack_row.set_enable_expansion(True)
        self.assertEqual(dialog.rows["hack_version"].get_text(), "2.0")
        self.assertEqual(dialog.rows["version"].get_text(), "Rev 1")

    def test_a_name_without_a_version(self):
        dialog = self.dialog()
        dialog.hack_row.set_enable_expansion(True)
        self.assertEqual(dialog.rows["hack_version"].get_text(), "")

    def test_off_on_save_clears_the_hack_fields(self):
        self.store.set_fields(self.rom["path"], {"rom_hack": "1", "base_game": "FireRed", "region": "USA"})
        dialog = self.dialog()
        dialog.hack_row.set_enable_expansion(False)
        self.assertTrue(dialog.is_dirty())
        # Back on while the window is open: the values are still there.
        dialog.hack_row.set_enable_expansion(True)
        self.assertEqual(dialog.rows["base_game"].get_text(), "FireRed")
        self.assertFalse(dialog.is_dirty())
        dialog.hack_row.set_enable_expansion(False)
        dialog.save()
        self.assertEqual(self.store.get(self.rom["path"]), {"region": "USA"})

    def test_revert_and_an_outside_edit_set_the_switch(self):
        dialog = self.dialog()
        dialog.hack_row.set_enable_expansion(True)
        dialog.revert()
        self.assertFalse(dialog.is_hack())
        self.store.set_fields(self.rom["path"], {"rom_hack": "1"})
        dialog.reload()
        self.assertTrue(dialog.is_hack())
        dialog.rows["region"].set_text("USA")
        self.store.set_fields(self.rom["path"], {})
        dialog.reload()
        self.assertFalse(dialog.is_hack())
        self.assertEqual(dialog.rows["region"].get_text(), "USA")


@needs_display
class TheLookupTests(_DetailsCase):
    def settings(self, values):
        return mock.patch.object(self.win.config_manager, "get_cover_sync_settings", return_value=values)

    def test_lookup_status_lines(self):
        # Issue 1086: a compact button in the Title group's header, "Look Up"
        # until the game was looked up; the outcome is the group's line.
        # Issue 1217: one sentence per source, in the order of Settings.
        ss = self.said("metadata.source.screenscraper")
        cases = [
            (None, "", "metadata.lookup.run"),
            ({"screenscraper": {"status": "found", "by": "checksum"}},
             self.said("metadata.lookup.source.found", source=ss), "metadata.lookup.again"),
            ({"screenscraper": {"status": "found", "by": "name"}},
             self.said("metadata.lookup.source.by_name", source=ss), "metadata.lookup.again"),
            # The offline database is off in these settings: its old answer
            # is not shown (review of issue 1217).
            ({"screenscraper": {"status": "not_found"}, "libretro": {"status": "found", "by": "checksum"}},
             self.said("metadata.lookup.source.not_found", source=ss), "metadata.lookup.again"),
            ({"screenscraper": {"status": "error"}, "other": {"status": "found"}},
             self.said("metadata.lookup.source.error", source=ss), "metadata.lookup.again"),
        ]
        with self.settings(ON):
            for record, text, label in cases:
                with mock.patch.object(self.store, "lookup", return_value=record):
                    dialog = self.dialog()
                description = dialog.title_group.get_description()
                self.assertEqual(description or "", text, record)
                self.assertEqual(dialog.lookup_button.get_label(), self.said(label), record)
                self.assertEqual(dialog.lookup_button.get_tooltip_text(), self.said("metadata.lookup.hint"))
                self.assertTrue(dialog.lookup_button.get_sensitive())
                self.assertTrue(dialog.lookup_button.is_ancestor(dialog.title_group))
        with self.settings({"metadata_sources": NO_SOURCE}):
            dialog = self.dialog()
        self.assertEqual((dialog.title_group.get_description() or ""), self.said("metadata.lookup.off"))
        # Still clickable: the click goes to where it is fixed.
        self.assertTrue(dialog.lookup_button.get_sensitive())

    def test_an_unavailable_lookup_opens_settings(self):
        prefs = Adw.Dialog()
        with self.settings({"metadata_sources": NO_SOURCE}):
            dialog = self.dialog()
            with mock.patch.object(self.win, "_open_preferences", return_value=prefs) as open_prefs, \
                    mock.patch.object(dialog, "start_lookup") as start:
                dialog.lookup_button.emit("clicked")
        open_prefs.assert_called_once_with(place="game_info")
        start.assert_not_called()
        # Back from Settings, the row follows what changed there.
        with self.settings(ON):
            prefs.emit("closed")
        self.assertEqual((dialog.title_group.get_description() or ""), "")
        # Closed in the meantime: nothing to update.
        dialog._closed = True
        with self.settings({"metadata_sources": NO_SOURCE}):
            prefs.emit("closed")
        self.assertEqual((dialog.title_group.get_description() or ""), "")

    def test_with_no_account_the_click_opens_the_account_and_big_picture_returns_nothing(self):
        with self.settings({"metadata_sources": SS_ONLY}), mock.patch(
            "openemux.core.cover_sync.embedded_credentials.get_embedded_dev_credentials",
            return_value=("", ""),
        ):
            dialog = self.dialog()
            self.assertEqual((dialog.title_group.get_description() or ""), self.said("metadata.lookup.no_account"))
            with mock.patch.object(self.win, "_open_preferences", return_value=None) as open_prefs:
                dialog.lookup_button.emit("clicked")
        open_prefs.assert_called_once_with(place="screenscraper")

    def answer(self, fields):
        return mock.patch(
            "openemux.core.screenscraper.lookup_game",
            return_value=(fields, "checksum", "ok", ""),
        )

    def test_a_lookup_fills_empty_fields_without_asking(self):
        with self.settings(ON):
            dialog = self.dialog(lookup_runner=inline)
            dialog.rows["region"].set_text("Japan")
            with self.answer({"developer": "Square", "region": "Japan", "notes": "From SS", "title": "X"}):
                dialog.lookup_button.emit("clicked")
                self.pump()
        self.assertIsNone(dialog.lookup_question)
        self.assertEqual(dialog.rows["developer"].get_text(), "Square")
        self.assertEqual(dialog._form_value("notes"), "From SS")
        # The lookup never names the game: the title is the user's alone.
        self.assertEqual(dialog.rows["title"].get_text(), self.rom["name"])
        # Nothing is kept until Save; the lookup's own record is.
        self.assertEqual(self.store.get(self.rom["path"]), {})
        self.assertEqual(self.store.lookup(self.rom["path"])["screenscraper"]["status"], "found")

    def test_a_lookup_of_a_hack_fills_hack_version(self):
        # Issue 1086: with the switch on, the version found is the hack's.
        with self.settings(ON):
            dialog = self.dialog(lookup_runner=inline)
            dialog.hack_row.set_enable_expansion(True)
            with self.answer({"version": "v1.2", "region": "USA"}):
                dialog.start_lookup()
                self.pump()
        self.assertEqual(dialog.rows["hack_version"].get_text(), "v1.2")
        self.assertEqual(dialog.rows["version"].get_text(), "")

    def test_a_lookup_that_finds_a_hack_turns_the_switch_on(self):
        with self.settings(ON):
            dialog = self.dialog(lookup_runner=inline)
            with self.answer({"version": "v1.2", "rom_hack": "1"}):
                dialog.start_lookup()
                self.pump()
        self.assertTrue(dialog.is_hack())
        self.assertEqual(dialog.rows["hack_version"].get_text(), "v1.2")
        self.assertEqual(dialog.rows["version"].get_text(), "")
        self.assertTrue(dialog.is_dirty())

    def test_a_lookup_asks_before_replacing_what_was_typed(self):
        with self.settings(ON):
            dialog = self.dialog(lookup_runner=inline)
            dialog.rows["developer"].set_text("Mine")
            dialog.rows["region"].set_text("Typed")
            answer = {"developer": "Square", "region": "USA", "genre": "RPG"}
            with self.answer(answer):
                dialog.start_lookup()
                self.pump()
            question = dialog.lookup_question
            self.assertIsNotNone(question)
            self.addCleanup(question.force_close)
            self.assertEqual(question.get_body(), self.said("metadata.lookup.confirm.fields", count=2))
            self.assertEqual(question.get_default_response(), "keep")
            question.emit("response", "keep")
            self.assertIsNone(dialog.lookup_question)
            self.assertEqual(dialog.rows["developer"].get_text(), "Mine")
            self.assertEqual(dialog.rows["genre"].get_text(), "RPG")
            with self.answer(answer):
                dialog.start_lookup()
                self.pump()
            dialog.lookup_question.emit("response", "replace")
        self.assertEqual(dialog.rows["developer"].get_text(), "Square")
        self.assertEqual(dialog.rows["region"].get_text(), "USA")

    def test_offline_only_lookup_fills_the_form(self):
        # Issue 1217: ScreenScraper off, the offline database alone.
        import tempfile
        import zlib

        from openemux.core import metadata_sources
        from openemux.core.metadata_sources.libretro import LibretroSource

        rom_file = Path(self.rom["path"])
        rom_file.parent.mkdir(parents=True, exist_ok=True)
        rom_file.write_bytes(b"homebrew")
        crc = format(zlib.crc32(b"homebrew") & 0xFFFFFFFF, "08X")
        with tempfile.TemporaryDirectory() as tmp:
            facts = Path(tmp) / "game_facts.tsv"
            facts.write_text(f"{self.rom['console']}\t{crc}\tHome\tBrew\tPuzzle\t\t2020\t\t1\n", encoding="utf-8")
            offline = [{"id": "libretro", "enabled": True}, {"id": "screenscraper", "enabled": False},
                       {"id": "retroachievements", "enabled": False}]
            with self.settings({"metadata_sources": offline}), mock.patch.dict(
                metadata_sources._instances, {"libretro": LibretroSource(facts)}
            ), mock.patch("openemux.core.screenscraper.lookup_game") as online:
                dialog = self.dialog(lookup_runner=inline)
                dialog.start_lookup()
                self.pump()
        online.assert_not_called()
        self.assertEqual(dialog.rows["developer"].get_text(), "Home")
        self.assertEqual(dialog.rows["genre"].get_text(), "Puzzle")
        self.assertEqual(dialog.rows["release_date"].get_text(), "2020")
        self.assertEqual(
            dialog.title_group.get_description(),
            self.said("metadata.lookup.source.found", source=self.said("metadata.source.libretro")),
        )

    def test_a_field_a_source_filled_says_which_in_its_tooltip(self):
        # Issue 1217: "Genre: Puzzle · from the offline database".
        path = self.rom["path"]
        self.store.merge_lookup(
            path, {"genre": "Puzzle", "developer": "Home"},
            lookup={"sources": {"libretro": {"status": "found"}},
                    "fields": {"genre": "libretro", "developer": "libretro"}},
        )
        fields = self.store.get(path)
        fields["publisher"] = "Mine"
        self.store.set_fields(path, fields)
        self.store.mark_sources(path, {"genre": "libretro", "developer": "es-de"})
        dialog = self.dialog(lookup_runner=inline)
        tip = self.said(
            "metadata.field.from_source", field=self.said("metadata.field.genre"), value="Puzzle",
            source=self.said("metadata.from.libretro"),
        )
        self.assertEqual(dialog.rows["genre"].get_tooltip_text(), tip)
        # Typed by the user, empty, or from a source this version has no name for: none.
        self.assertIsNone(dialog.rows["publisher"].get_tooltip_text())
        self.assertIsNone(dialog.rows["series"].get_tooltip_text())
        self.assertIsNone(dialog.rows["developer"].get_tooltip_text())
        self.assertIsNone(dialog.rows["title"].get_tooltip_text())
        # Changed in the form, it is the user's.
        dialog.rows["genre"].set_text("Puzzle game")
        self.assertIsNone(dialog.rows["genre"].get_tooltip_text())
        # A lookup's value, not saved yet, already says where it came from.
        with self.settings(ON):
            with self.answer({"region": "USA"}):
                dialog.start_lookup()
                self.pump()
        self.assertEqual(
            dialog.rows["region"].get_tooltip_text(),
            self.said("metadata.field.from_source", field=self.said("metadata.field.region"), value="USA",
                      source=self.said("metadata.from.screenscraper")),
        )

    def test_a_source_value_is_updated_without_asking(self):
        # Issue 1217: "Genre" holds what a source gave, "Developer" what the
        # user typed: only the typed one is asked about.
        path = self.rom["path"]
        self.store.merge_lookup(
            path, {"genre": "Puzzle"},
            lookup={"sources": {"libretro": {"status": "found"}}, "fields": {"genre": "libretro"}},
        )
        fields = self.store.get(path)
        fields["developer"] = "Mine"
        self.store.set_fields(path, fields)
        with self.settings(ON):
            dialog = self.dialog(lookup_runner=inline)
            with self.answer({"developer": "Square", "genre": "Action", "region": "USA"}):
                dialog.start_lookup()
                self.pump()
            question = dialog.lookup_question
            self.addCleanup(question.force_close)
            self.assertEqual(question.get_body(), self.said("metadata.lookup.confirm.fields", count=1))
            question.emit("response", "keep")
            self.assertEqual(dialog.rows["developer"].get_text(), "Mine")
            self.assertEqual(dialog.rows["genre"].get_text(), "Action")
            dialog.save()
        # What the lookup put in is ScreenScraper's; "Developer" stays the user's.
        self.assertEqual(self.store.sources(path), {"genre": "screenscraper", "region": "screenscraper"})
        self.assertEqual(self.store.value(path, "genre"), "Action")
        # Edited and saved by hand, "Genre" is the user's from then on.
        dialog.rows["genre"].set_text("Mine too")
        dialog.save()
        self.assertEqual(self.store.sources(path), {"region": "screenscraper"})

    def test_a_lookup_that_crashes_or_ends_after_closing(self):
        with self.settings(ON):
            dialog = self.dialog(lookup_runner=inline)
            with mock.patch.object(metadata_lookup, "fetch_fields", side_effect=RuntimeError("bug")):
                with self.assertLogs(form_module.logger, "ERROR"):
                    dialog.start_lookup()
                self.pump()
            dialog._closed = True
            self.assertFalse(dialog._on_lookup_done({"developer": "x"}, None))
        self.assertEqual(dialog.rows["developer"].get_text(), "")

    def test_the_default_runners_use_threads(self):
        with mock.patch.object(form_module.threading, "Thread") as thread:
            dialog = GameDetailsDialog(self.win, self.rom, tab="file", render_runner=idle)
            self.addCleanup(dialog.force_close)
        thread.return_value.start.assert_called()
        with mock.patch.object(art_module.threading, "Thread") as thread, self.shells():
            dialog = GameDetailsDialog(self.win, self.rom, lookup_runner=idle)
            self.addCleanup(dialog.force_close)
        thread.return_value.start.assert_called()


@needs_display
class TheFileTabTests(_DetailsCase):
    def test_the_checksums_wait_for_the_file_tab(self):
        # Code review: they read the whole file, a multi-GB image included.
        dialog = self.dialog(lookup_runner=inline)
        self.pump()
        self.assertEqual(dialog.crc_row.get_subtitle(), self.said("metadata.fact.calculating"))
        dialog.show_tab("file")
        self.pump()
        self.assertEqual(len(dialog.crc_row.get_subtitle()), 8)
        self.assertFalse(dialog.start_hashes())
        self.assertTrue(self.dialog(tab="file", lookup_runner=idle)._hashes_started)

    def test_the_file_facts(self):
        dialog = self.dialog(tab="file", lookup_runner=inline)
        self.pump()
        self.assertEqual(len(dialog.crc_row.get_subtitle()), 8)
        self.assertEqual(len(dialog.md5_row.get_subtitle()), 32)
        self.assertEqual(dialog.path_row.get_subtitle(), self.rom["path"])
        dialog._show_hashes(None, None)
        self.assertEqual(dialog.crc_row.get_subtitle(), self.said("metadata.fact.unknown"))
        dialog._closed = True
        self.assertFalse(dialog._show_hashes("X", "Y"))
        self.assertEqual(_size_text(0), "0 B")
        self.assertEqual(_size_text(2048), "2.0 KB")
        self.assertEqual(_size_text(3 * 1024 ** 3), "3.0 GB")

    def test_facts_of_a_missing_file_and_a_played_game(self):
        gone = dict(self.rom, path=self.rom["path"] + ".gone")
        self.win.play_history.record_launch(gone["path"])
        dialog = self.dialog(tab="file", lookup_runner=inline, rom=gone)
        self.pump()
        self.assertEqual(dialog.crc_row.get_subtitle(), self.said("metadata.fact.unknown"))

    def test_the_file_rows_reach_the_windows_actions(self):
        dialog = self.dialog()
        with mock.patch.object(self.win, "_reveal_rom_in_files") as reveal, \
                mock.patch.object(self.win, "_rename_rom_from_ui") as rename, \
                mock.patch.object(self.win, "_confirm_delete_roms") as delete, \
                mock.patch.object(dialog, "force_close") as close:
            dialog.reveal_row.emit("activated")
            dialog.rename_row.emit("activated")
            dialog.delete_row.emit("activated")
        reveal.assert_called_once_with(self.rom)
        rename.assert_called_once_with(self.rom)
        delete.assert_called_once_with([self.rom])
        self.assertEqual(close.call_count, 2)
        self.assertTrue(dialog.delete_row.has_css_class("error"))


@needs_display
class TheRomPatchTests(_DetailsCase):
    """A ROM patch's details (issue 1169)."""

    def patch_rom(self, name="Hack.ips", data=b"PATCH\x00\x00\x00\x00\x01TEOF", base=""):
        path = Path(self.rom["path"]).with_name(name)
        path.write_bytes(data)
        return {"name": Path(name).stem, "path": str(path), "console": "SFC",
                "patch": {"format": Path(name).suffix[1:], "base": base, "base_name": ""}}

    def test_a_patch_is_a_hack_of_its_base_game(self):
        rom = self.patch_rom(base=self.rom["path"])
        dialog = self.dialog(rom=rom)
        self.assertTrue(dialog.is_hack())
        self.assertEqual(dialog.rows["base_game"].get_text(), "Chrono Trigger")
        self.assertFalse(dialog.is_dirty())
        # The base game's stored title wins over its file name.
        self.store.set_fields(self.rom["path"], {"title": "Chrono"})
        dialog.revert()
        self.assertEqual(dialog.rows["base_game"].get_text(), "Chrono")
        # What the user saved is kept as it is.
        self.store.set_fields(rom["path"], {"rom_hack": "1", "base_game": "Mine"})
        dialog.reload()
        self.assertEqual(dialog.rows["base_game"].get_text(), "Mine")
        dialog.rows["title"].set_text("edited")
        dialog._merge_outside_edit()
        self.assertEqual(dialog.rows["base_game"].get_text(), "Mine")
        # With no base ROM there is no base game to suggest.
        self.assertEqual(self.dialog(rom=self.patch_rom("Other.ips")).rows["base_game"].get_text(), "")

    def test_the_patch_status_names_what_it_needs(self):
        import zlib

        from tests.test_rom_patches import bps

        dialog = self.dialog(tab="file", rom=self.patch_rom())
        self.assertEqual(dialog.patch_status_row.get_subtitle(), self.said("patch.status.missing"))
        made_for = bps(b"0123456789", b"9123456789", [("tr", b"9"), ("sr", 9)])
        dialog = self.dialog(tab="file", rom=self.patch_rom("Other.bps", made_for))
        crc = "{:08X}".format(zlib.crc32(b"0123456789"))
        self.assertEqual(dialog.patch_status_row.get_subtitle(),
                         self.said("patch.status.missing_crc", crc=crc, size=_size_text(10)))
        ready = self.dialog(tab="file", rom=self.patch_rom(base=self.rom["path"]))
        self.assertEqual(ready.patch_status_row.get_subtitle(),
                         self.said("patch.status.ready", name="Chrono Trigger"))
        # Picked by hand, and not the ROM the .bps was made for.
        wrong = self.dialog(tab="file", rom=self.patch_rom("Other.bps", made_for, base=self.rom["path"]))
        self.assertEqual(wrong.patch_status_row.get_subtitle(),
                         self.said("patch.status.wrong_base", crc=crc, size=_size_text(10)))
        # A base ROM with a copier header: the status says it is removed.
        headered = Path(self.rom["path"]).with_name("Headered.smc")
        headered.write_bytes(bytes(512) + b"G" * 1024)
        stripped = self.dialog(tab="file", rom=self.patch_rom(base=str(headered)))
        self.assertEqual(stripped.patch_status_row.get_subtitle(),
                         self.said("patch.status.ready", name="Headered")
                         + "\n" + self.said("patch.status.header"))
        # A ROM has no such group.
        self.assertFalse(hasattr(self.dialog(tab="file"), "base_row"))

    def test_the_base_rom_row_picks_and_rescans(self):
        rom = self.patch_rom()
        dialog = self.dialog(tab="file", rom=rom)
        names = [dialog.base_row.get_model().get_string(i) for i in range(dialog.base_row.get_model().get_n_items())]
        self.assertEqual(names, [self.said("patch.base.automatic"), "Chrono Trigger", "Super Metroid"])
        self.assertEqual(dialog.base_row.get_selected(), 0)
        self.assertEqual(dialog.base_row.get_search_match_mode(), Gtk.StringFilterMatchMode.SUBSTRING)
        with mock.patch.object(self.win, "_rescan_single_console") as rescan:
            dialog.base_row.set_selected(2)
            self.assertEqual(rom["patch"]["base"], self.win.playlist_manager.load_playlist("SFC")[1]["path"])
            self.assertEqual(dialog.patch_status_row.get_subtitle(),
                             self.said("patch.status.ready", name="Super Metroid"))
            rescan.assert_called_with("SFC")
            self.assertEqual(self.dialog(tab="file", rom=self.patch_rom()).base_row.get_selected(), 2)
            dialog.base_row.set_selected(0)
        self.assertEqual(rom["patch"]["base"], "")
        self.assertIsNone(self.win.patch_bases.get(rom["path"]))


@needs_display
class TheFileNameFromMetadataTests(_DetailsCase):
    """Rename from Metadata and Rename the file when saving (issue 1086)."""

    def test_rename_from_metadata_previews_the_name(self):
        dialog = self.dialog(tab="file")
        stem = Path(self.rom["path"]).stem
        # No metadata yet: nothing to build a name from.
        self.assertEqual(dialog.name_from_form(), "")
        self.assertEqual(dialog.rename_metadata_row.get_subtitle(), self.said("details.rename_metadata.none"))
        self.assertFalse(dialog.rename_metadata_row.get_sensitive())
        dialog.rows["region"].set_text("Japan")
        self.assertEqual(dialog.rename_metadata_row.get_subtitle(), f"{stem} (Japan)")
        self.assertTrue(dialog.rename_metadata_row.get_sensitive())
        # The name the file has already: nothing to rename to.
        with mock.patch.object(form_module.rom_naming, "name_from_metadata", return_value=stem):
            dialog._sync_rename_preview()
        self.assertFalse(dialog.rename_metadata_row.get_sensitive())

    def test_rename_from_metadata_opens_the_rename_dialog_prefilled(self):
        self.store.set_fields(self.rom["path"], {"title": "Chrono", "region": "Japan"})
        dialog = self.dialog(tab="file")
        with mock.patch.object(self.win, "_rename_rom_from_ui") as rename, \
                mock.patch.object(dialog, "force_close") as close:
            self.assertIsNone(dialog.rename_metadata_row.emit("activated"))
        close.assert_called_once_with()
        rename.assert_called_once_with(
            self.rom, name="Chrono (Japan)", heading_key="details.rename_metadata.heading"
        )

    def test_rename_from_metadata_after_a_save_that_renamed(self):
        # Saving on the way out renamed the file already: no second dialog.
        self.store.set_fields(self.rom["path"], {"title": Path(self.rom["path"]).stem, "region": "Japan"})
        dialog = self.dialog(tab="file")
        with mock.patch.object(form_module.rom_naming, "name_from_metadata",
                               return_value=Path(self.rom["path"]).stem), \
                mock.patch.object(self.win, "_rename_rom_from_ui") as rename, \
                mock.patch.object(dialog, "force_close"):
            dialog.rename_from_metadata()
        rename.assert_not_called()

    def test_rename_from_metadata_asks_about_unsaved_edits_first(self):
        dialog = self.dialog(tab="file")
        dialog.rows["title"].set_text("Chrono")
        with mock.patch.object(self.win, "_rename_rom_from_ui") as rename:
            question = dialog.rename_from_metadata()
            self.addCleanup(question.force_close)
            question.emit("response", "save")
        rename.assert_called_once_with(
            self.rom, name="Chrono", heading_key="details.rename_metadata.heading"
        )

    def test_the_window_rename_dialog_takes_a_name(self):
        dialogs = []
        with mock.patch.object(window_module.Adw.AlertDialog, "present", lambda d, _p: dialogs.append(d)):
            self.win._rename_rom_from_ui(self.rom, name="Chrono (Japan)", heading_key="details.rename_metadata.heading")
        dialog = dialogs[0]
        self.assertEqual(dialog.get_heading(), self.said("details.rename_metadata.heading"))
        self.assertEqual(dialog.get_extra_child().get_text(), "Chrono (Japan)")

    def test_an_arcade_game_gets_no_rename_dialog(self):
        # Issue 1142: F2 reaches the dialog past the menus that hide Rename.
        dialogs = []
        rom = dict(self.rom, console="ARCADE", name="sf2")
        with mock.patch.object(window_module.Adw.AlertDialog, "present", lambda d, _p: dialogs.append(d)):
            self.win._rename_rom_from_ui(rom)
        self.assertEqual(dialogs, [])

    def test_the_setting_row(self):
        dialog = self.dialog(tab="file")
        row = dialog.rename_on_save_row
        self.assertFalse(row.get_active())
        row.set_active(True)
        self.assertTrue(self.win.config_manager.get_rename_on_save())
        self.assertTrue(self.dialog(tab="file").rename_on_save_row.get_active())

    def test_save_renames_the_file_after_the_metadata(self):
        self.win.config_manager.set_rename_on_save(True)
        dialog = self.dialog(tab="file")
        old = Path(self.rom["path"])
        dialog.rows["title"].set_text("Chrono")
        dialog.rows["region"].set_text("Japan")
        dialog.save()
        new = old.with_name(f"Chrono (Japan){old.suffix}")
        self.assertTrue(new.exists())
        self.assertFalse(old.exists())
        # The window follows the file, and a second save writes there.
        self.assertEqual(dialog.path, str(new))
        self.assertEqual(dialog.rom["name"], "Chrono (Japan)")
        self.assertEqual(dialog.path_row.get_subtitle(), str(new))
        self.assertEqual(dialog.file_row.get_subtitle(), "Chrono (Japan)")
        self.assertEqual(self.store.get(str(new)), {"title": "Chrono", "region": "Japan"})
        self.assertFalse(dialog.is_dirty())
        dialog.rows["developer"].set_text("Square")
        dialog.save()
        self.assertEqual(self.store.value(str(new), "developer"), "Square")
        self.assertTrue(new.exists())

    def test_save_leaves_the_file_alone_when_it_should(self):
        self.win.config_manager.set_rename_on_save(True)
        dialog = self.dialog()
        old = Path(self.rom["path"])
        with mock.patch.object(self.win, "_apply_rename") as rename:
            # No title of its own: the file name is the title.
            dialog.rows["region"].set_text("Japan")
            dialog.save()
            # Only fields the name is not built from.
            self.store.set_fields(self.rom["path"], {"title": old.stem, "region": "Japan"})
            dialog.reload()
            dialog.rows["developer"].set_text("Square")
            dialog.save()
            # A name that is the file's own already.
            self.store.set_fields(self.rom["path"], {"title": old.stem})
            dialog.reload()
            dialog.rows["region"].set_text("")
            self.assertIsNone(dialog._rename_after_save())
        rename.assert_not_called()
        self.win.config_manager.set_rename_on_save(False)
        dialog.rows["subtitle"].set_text("Two")
        with mock.patch.object(self.win, "_apply_rename") as rename:
            dialog.save()
        rename.assert_not_called()

    def test_an_arcade_set_is_never_renamed_on_save(self):
        # Issue 1142: FinalBurn Neo opens the set by its file name.
        self.win.config_manager.set_rename_on_save(True)
        dialog = self.dialog()
        self.store.set_fields(self.rom["path"], {"title": "Street Fighter II"})
        dialog.reload()
        dialog.rom = dict(dialog.rom, console="ARCADE")
        self.assertIsNone(dialog._rename_after_save())

    def test_no_rename_while_the_game_runs(self):
        self.win.config_manager.set_rename_on_save(True)
        dialog = self.dialog()
        dialog.rows["title"].set_text("Chrono")
        runtime = self.win.runtime_manager
        with mock.patch.object(runtime, "is_running", return_value=True), \
                mock.patch.object(runtime, "active_rom", {"path": self.rom["path"]}), \
                mock.patch.object(self.win, "_apply_rename") as rename:
            dialog.save()
        rename.assert_not_called()
        dialog.rows["region"].set_text("Japan")
        with mock.patch.object(runtime, "is_running", return_value=True), \
                mock.patch.object(runtime, "active_rom", {"path": "/other.sfc"}), \
                mock.patch.object(self.win, "_apply_rename", return_value=None) as rename:
            dialog.save()
        rename.assert_called_once()

    def test_a_rename_the_file_system_refuses_says_so(self):
        with mock.patch.object(window_module, "rename_rom", side_effect=PermissionError("read-only")), \
                mock.patch.object(self.win, "_toast") as toast:
            self.assertIsNone(self.win._apply_rename(self.rom, "Chrono"))
        toast.assert_called_once()

    def test_a_failed_rename_keeps_the_metadata(self):
        self.win.config_manager.set_rename_on_save(True)
        dialog = self.dialog()
        dialog.rows["title"].set_text("Chrono")
        with mock.patch.object(self.win, "_apply_rename", return_value=None) as rename:
            dialog.save()
        rename.assert_called_once_with(self.rom, "Chrono")
        self.assertEqual(dialog.path, self.rom["path"])
        self.assertEqual(self.store.title(self.rom["path"]), "Chrono")
        self.assertFalse(dialog.is_dirty())


@needs_display
class TheWayOutTests(_DetailsCase):
    """Every way out asks before the pending edit is lost (issue 1082)."""

    def edited(self):
        dialog = self.dialog()
        dialog.rows["region"].set_text("Japan")
        return dialog

    def test_nothing_changed_leaves_at_once(self):
        dialog = self.dialog()
        then = mock.Mock()
        with mock.patch.object(dialog, "force_close") as close:
            self.assertIsNone(dialog.leave(then))
        close.assert_called_once_with()
        then.assert_called_once_with()

    def test_an_edit_asks_and_cancel_stays(self):
        dialog = self.edited()
        then = mock.Mock()
        question = dialog.leave(then)
        self.addCleanup(question.force_close)
        self.assertEqual(question.get_heading(), self.said("details.discard.heading"))
        self.assertEqual(question.get_close_response(), "cancel")
        # Asked once: a second Escape answers nothing new.
        self.assertIs(dialog.leave(), question)
        with mock.patch.object(dialog, "force_close") as close:
            question.emit("response", "cancel")
        close.assert_not_called()
        then.assert_not_called()
        self.assertIsNone(dialog.leave_question)
        self.assertEqual(dialog.rows["region"].get_text(), "Japan")

    def test_discard_leaves_without_saving(self):
        dialog = self.edited()
        then = mock.Mock()
        question = dialog.leave(then)
        with mock.patch.object(dialog, "force_close") as close:
            question.emit("response", "discard")
        close.assert_called_once_with()
        then.assert_called_once_with()
        self.assertEqual(self.store.get(self.rom["path"]), {})

    def test_save_keeps_the_edit_then_leaves(self):
        dialog = self.edited()
        question = dialog.leave()
        with mock.patch.object(dialog, "force_close") as close:
            question.emit("response", "save")
        close.assert_called_once_with()
        self.assertEqual(self.store.get(self.rom["path"]), {"region": "Japan"})

    def test_closing_asks_through_close_attempt(self):
        dialog = self.edited()
        dialog.present(self.win)
        self.pump()
        dialog.close()
        self.pump()
        self.assertIsNotNone(dialog.leave_question)
        self.addCleanup(dialog.leave_question.force_close)
        self.assertFalse(dialog._closed)

    def test_the_pads_back_closes_through_the_same_question(self):
        dialog = self.edited()
        with mock.patch.object(self.win.navigation, "_scope_for", return_value=dialog), \
                mock.patch.object(dialog, "close") as close:
            self.win.navigation._cmd_close_dialog()
        close.assert_called_once_with()

    def test_reload_reads_an_outside_edit_unless_the_user_is_editing(self):
        dialog = self.dialog()
        self.store.set_fields(self.rom["path"], {"title": "Agent"})
        dialog.reload()
        self.assertEqual(dialog.rows["title"].get_text(), "Agent")
        self.assertEqual(dialog.name_label.get_label(), "Agent")
        dialog.rows["region"].set_text("Mine")
        self.store.set_fields(self.rom["path"], {"title": "Again", "region": "USA", "rating": "4"})
        dialog.reload()
        # The user's own edit stays; the fields they left take the change.
        self.assertEqual(dialog.rows["region"].get_text(), "Mine")
        self.assertEqual(dialog.rows["title"].get_text(), "Again")
        self.assertEqual(dialog.rating_row.rating, "4")
        self.assertEqual(dialog.name_label.get_label(), "Again")
        self.assertTrue(dialog.is_dirty())
        dialog.save()
        self.assertEqual(
            self.store.get(self.rom["path"]), {"title": "Again", "region": "Mine", "rating": "4"}
        )

    def test_an_outside_color_change_reaches_an_untouched_color_row(self):
        with self.shells(), mock.patch.object(
            art_module.cartridge_colors, "order_color_ids", side_effect=lambda ids: list(ids)
        ):
            dialog = self.dialog()
            dialog.rows["region"].set_text("Mine")
            self.config.set_rom_cartridge_color(self.rom["path"], "SFC", "black")
            dialog.reload()
            self.assertEqual(dialog.pending_color(), "black")
            dialog.color_row.set_selected(0)
            self.config.set_rom_cartridge_color(self.rom["path"], "SFC", "#123456")
            dialog.reload()
        # Picked by the user: theirs stays.
        self.assertIsNone(dialog.pending_color())
        with self.shells(colors=("default",)):
            plain = self.dialog()
            plain.rows["region"].set_text("x")
            plain.reload()
        self.assertIsNone(plain.color_row)


@needs_display
class TheArtworkTabTests(_DetailsCase):
    def test_the_cover_section_is_a_preview_and_its_rows(self):
        # Issue 1097: no "Cover" row, no source line, no "Manage…".
        dialog = self.dialog()
        self.assertEqual(list(dialog.slot_rows["cover"]), ["choose", "sync", "pick", "adjust", "remove"])
        self.assertEqual(dialog.previews["cover"].get_visible_child_name(), "empty")
        self.assertFalse(dialog.slot_rows["cover"]["adjust"].get_visible())
        self.assertFalse(dialog.slot_rows["cover"]["remove"].get_visible())
        self.assertFalse(dialog.slot_rows["cover"]["sync"].get_subtitle())
        art = _png(self.covers_dir() / f"{self.rom['name']}.png")
        artwork_sources.record(
            self.win.roms_path, self.rom["console"], COVER_ART, self.rom["name"], art,
            artwork_sources.SOURCE_MANUAL,
        )
        grid = mock.Mock()
        with mock.patch.object(self.win.pages, "grids", return_value=[grid]):
            dialog._on_artwork_changed()
            self.pump_until(lambda: dialog.cover_has_art)
        grid.refresh_rom_artwork.assert_called_once_with(self.rom)
        self.assertEqual(dialog.previews["cover"].get_visible_child_name(), "picture")
        self.assertIsNotNone(dialog.cover_picture.get_paintable())
        self.assertEqual(
            dialog.slot_rows["cover"]["sync"].get_subtitle(),
            self.said("details.artwork.cover.replaces_manual"),
        )
        self.assertTrue(dialog.slot_rows["cover"]["adjust"].get_visible())
        self.assertTrue(dialog.slot_rows["cover"]["remove"].get_visible())
        self.assertEqual(dialog.box_stack.get_visible_child_name(), "box")
        dialog._closed = True
        with mock.patch.object(dialog, "_sync_artwork") as sync:
            dialog._on_artwork_changed()
        sync.assert_not_called()

    def test_a_webp_cover_shows_as_a_decoded_texture(self):
        # Issue 1098: GTK 4.24's set_filename gave WebP an empty SVG.
        if _webp(self.covers_dir() / f"{self.rom['name']}.webp") is None:
            self.skipTest("gdk-pixbuf cannot write WebP here")
        dialog = self.dialog()
        self.pump_until(lambda: dialog.cover_has_art)
        self.assertIsInstance(dialog.cover_picture.get_paintable(), Gdk.Texture)

    def test_refresh_artwork_reads_the_art_again_unless_closed(self):
        dialog = self.dialog()
        with mock.patch.object(dialog, "_sync_artwork") as sync, \
                mock.patch.object(dialog, "refresh_box") as box:
            dialog.refresh_artwork()
            sync.assert_called_once_with()
            box.assert_called_once_with()
            dialog._closed = True
            dialog.refresh_artwork()
        sync.assert_called_once_with()

    def test_a_cover_from_the_folder_says_so_on_sync_and_a_synced_one_says_nothing(self):
        _png(self.covers_dir() / f"{self.rom['name']}.png")
        dialog = self.dialog()
        self.assertEqual(
            dialog.slot_rows["cover"]["sync"].get_subtitle(),
            self.said("details.artwork.cover.replaces_local"),
        )
        artwork_sources.record(
            self.win.roms_path, self.rom["console"], COVER_ART, self.rom["name"],
            self.covers_dir() / f"{self.rom['name']}.png", artwork_sources.SOURCE_SYNCED,
        )
        dialog._sync_artwork()
        self.assertFalse(dialog.slot_rows["cover"]["sync"].get_subtitle())

    def test_a_cover_that_cannot_be_decoded_shows_the_empty_box(self):
        dialog = self.dialog()
        self.assertFalse(dialog._show_cover(dialog._cover_generation, None))
        self.assertEqual(dialog.previews["cover"].get_visible_child_name(), "empty")
        bad = mock.patch.object(art_module.Gdk.Texture, "new_for_pixbuf", side_effect=GLib.Error("bad"))
        with bad:
            dialog._show_cover(dialog._cover_generation, mock.Mock())
        self.assertFalse(dialog.cover_has_art)
        # A stale decode, or one landing after the dialog closed, paints nothing.
        dialog.cover_picture.set_paintable(None)
        self.assertFalse(dialog._show_cover(dialog._cover_generation - 1, None))
        dialog._closed = True
        self.assertFalse(dialog._show_cover(dialog._cover_generation, None))

    def test_the_cover_rows_go_through_the_window(self):
        dialog = self.dialog()
        rows = dialog.slot_rows["cover"]
        with mock.patch.object(self.win, "_choose_cover_for_rom") as choose, \
                mock.patch.object(self.win, "confirm_sync_rom_artwork") as sync, \
                mock.patch.object(self.win, "open_artwork_match") as pick, \
                mock.patch.object(self.win, "open_artwork_adjust") as adjust, \
                mock.patch.object(self.win, "_remove_cover_for_rom") as remove:
            for name in ("choose", "sync", "pick", "adjust", "remove"):
                rows[name].emit("activated")
        self.assertEqual(choose.call_args.args[2], COVER_ART)
        self.assertEqual(sync.call_args.args[:2], (self.rom, COVER_ART_TYPE_BOXART))
        self.assertIs(sync.call_args.kwargs["parent"], dialog)
        self.assertEqual(pick.call_args.args, (self.rom, COVER_ART))
        self.assertIs(pick.call_args.kwargs["parent"], dialog)
        self.assertEqual(adjust.call_args.args, (self.rom, COVER_ART))
        self.assertEqual(adjust.call_args.kwargs["on_saved"], dialog._on_artwork_changed)
        self.assertEqual(adjust.call_args.kwargs["notify"], dialog.toast)
        self.assertEqual(pick.call_args.kwargs["notify"], dialog.toast)
        self.assertEqual(remove.call_args.args[2], COVER_ART)

    def test_a_sync_that_found_nothing_says_the_art_stays(self):
        dialog = self.dialog()
        with mock.patch.object(self.win, "confirm_sync_rom_artwork") as sync:
            dialog.slot_rows["cover"]["sync"].emit("activated")
        on_finished = sync.call_args.kwargs["on_finished"]
        # Said over Game details, not under it on the window (issue 510).
        with mock.patch.object(dialog, "toast") as toast:
            on_finished()
        toast.assert_called_once_with(self.said("artwork.toast.reset_not_found", name=self.rom["name"]))
        art = _png(self.covers_dir() / f"{self.rom['name']}.png")
        artwork_sources.record(
            self.win.roms_path, self.rom["console"], COVER_ART, self.rom["name"], art,
            artwork_sources.SOURCE_SYNCED,
        )
        with mock.patch.object(dialog, "toast") as toast:
            on_finished()
        toast.assert_not_called()

    def test_its_toasts_show_over_the_dialog(self):
        dialog = self.dialog()
        shown = []
        with mock.patch.object(dialog.toast_overlay, "add_toast", side_effect=shown.append):
            dialog.toast("hello", timeout=5)
        self.assertEqual(shown[0].get_title(), "hello")
        self.assertEqual(shown[0].get_timeout(), 5)
        self.assertIs(dialog.get_child(), dialog.toast_overlay)

    def test_no_cartridge_group_where_no_cartridge_is_drawn(self):
        with mock.patch.object(art_module.cartridge_render, "has_frame", return_value=False):
            dialog = self.dialog()
        self.assertIsNone(dialog.label_group)
        self.assertIsNone(dialog.color_row)
        self.assertNotIn("label", dialog.previews)
        dialog._schedule_preview()  # nothing to preview: no error

    def test_a_game_case_shows_the_cover_and_has_no_label_slot(self):
        # Issue 1415: the PS2's case shows the box art; there is no label to choose.
        dialog = self.dialog(rom={**self.rom, "console": "PS2"})
        self.assertIsNotNone(dialog.color_row)
        self.assertNotIn("label", dialog.previews)
        self.assertNotIn("label", dialog.slot_rows)
        self.assertEqual(dialog.cartridge_preview.get_halign(), Gtk.Align.CENTER)
        dialog._sync_artwork()  # no label slot to sync: no error

    def test_the_label_rows_go_through_the_window(self):
        with self.shells():
            dialog = self.dialog()
        rows = dialog.slot_rows["label"]
        # The preview sits above the label's rows, not under them.
        self.assertFalse(dialog.cartridge_preview.is_ancestor(dialog.label_group))
        # A cartridge is drawn with or without a label.
        self.assertEqual(dialog.previews["label"].get_visible_child_name(), "picture")
        with mock.patch.object(self.win, "confirm_sync_rom_artwork") as sync, \
                mock.patch.object(self.win, "open_artwork_match") as pick:
            rows["sync"].emit("activated")
            rows["pick"].emit("activated")
        self.assertEqual(sync.call_args.args[1], COVER_ART_TYPE_CARTRIDGE_LABEL)
        self.assertEqual(pick.call_args.args, (self.rom, LABEL_ART))
        self.assertFalse(rows["remove"].get_visible())
        self.assertFalse(dialog.color_row.get_subtitle())

    # ----- dropping an image on a preview (issue 1097) --------------------------
    def _files(self, *paths):
        return Gdk.FileList.new_from_list([Gio.File.new_for_path(str(path)) for path in paths])

    def test_dropping_an_image_on_the_cover_sets_the_cover(self):
        dialog = self.dialog()
        source = _png(self.tmp / "dropped.png")
        self.assertEqual(dialog._on_drop_enter("cover"), Gdk.DragAction.COPY)
        self.assertEqual(dialog.previews["cover"].get_visible_child_name(), "drop")
        with mock.patch.object(self.win, "set_rom_art_from_file", return_value=True) as set_art:
            self.assertTrue(dialog._on_drop("cover", self._files(source)))
        rom, path, art_dir = set_art.call_args.args
        # GIO gives the path in the platform's own spelling (backslashes on Windows).
        self.assertEqual((rom, Path(path), art_dir), (self.rom, Path(source), COVER_ART))
        self.assertEqual(set_art.call_args.kwargs["origin"], "drop")
        self.assertEqual(set_art.call_args.kwargs["on_done"], dialog._on_artwork_changed)
        self.assertEqual(set_art.call_args.kwargs["notify"], dialog.toast)
        self.assertEqual(dialog.previews["cover"].get_visible_child_name(), "empty")

    def test_a_dropped_image_lands_in_the_library(self):
        with self.shells():
            dialog = self.dialog()
        source = _png(self.tmp / "dropped.png")
        self.assertTrue(dialog._on_drop("label", self._files(source)))
        self.assertTrue((self.covers_dir(LABEL_ART) / f"{self.rom['name']}.png").is_file())
        self.assertTrue(dialog.slot_rows["label"]["remove"].get_visible())

    def test_leaving_without_dropping_puts_the_preview_back(self):
        with self.shells():
            dialog = self.dialog()
        dialog._on_drop_enter("label")
        dialog._on_drop_leave("label")
        self.assertEqual(dialog.previews["label"].get_visible_child_name(), "picture")

    def test_a_drop_with_no_local_file_sets_nothing(self):
        dialog = self.dialog()
        with mock.patch.object(self.win, "set_rom_art_from_file") as set_art:
            self.assertFalse(dialog._on_drop("cover", "not a file list"))
            remote = Gdk.FileList.new_from_list([Gio.File.new_for_uri("https://example.invalid/a.png")])
            self.assertFalse(dialog._on_drop("cover", remote))
        set_art.assert_not_called()

    def test_a_drop_anywhere_else_in_the_dialog_is_refused(self):
        # Never the ROM import the main window starts on a drop.
        dialog = self.dialog()
        self.assertFalse(dialog._refuse_drop(dialog.drop_guard, self._files(self.tmp), 0, 0))
        self.assertIsNotNone(dialog.previews["cover"].drop_target)

    def test_the_color_is_staged_previewed_and_kept_by_save(self):
        with self.shells(), mock.patch.object(
            art_module.cartridge_colors, "order_color_ids", side_effect=lambda ids: list(ids)
        ):
            dialog = self.dialog()
        self.assertEqual(dialog.color_row.options, ["black"])
        with mock.patch.object(dialog, "_schedule_preview") as preview, \
                mock.patch.object(self.win, "set_rom_cartridge_color") as set_color:
            dialog.color_row.set_selected(1)
            preview.assert_called_once_with()
            set_color.assert_not_called()
            self.assertTrue(dialog.is_dirty())
            self.assertFalse(dialog.color_row.get_subtitle())
            self.assertTrue(dialog.color_row.reset_button.get_visible())
            dialog.save()
        set_color.assert_called_once_with(self.rom, "black")

    def test_every_color_carries_its_swatch(self):
        # Issue 1087: the names alone did not say which color.
        self.config.set_cartridge_color_for_console("SFC", "red")
        with self.shells(), mock.patch.object(
            art_module.cartridge_colors, "order_color_ids", side_effect=lambda ids: list(ids)
        ):
            dialog = self.dialog()
        label = self.said("details.console_default", value=self.said("cartridge_color.red"))
        self.assertEqual(
            dialog.color_row.swatches,
            {self.said("cartridge_color.black"): "#26262A", label: "#B23A34"},
        )
        self.assertIsNotNone(dialog.color_row.get_factory())

    def test_revert_puts_the_stored_color_back(self):
        with self.shells(), mock.patch.object(
            art_module.cartridge_colors, "order_color_ids", side_effect=lambda ids: list(ids)
        ):
            dialog = self.dialog()
            dialog.color_row.set_selected(1)
            dialog.revert()
        self.assertEqual(dialog.color_row.get_selected(), 0)
        self.assertFalse(dialog.is_dirty())

    def test_a_custom_color_is_listed_and_the_picker_keeps_its_own(self):
        """Issue 983: the game's own color in the list, the picker beside it."""
        self.config.set_rom_cartridge_color(self.rom["path"], "SFC", "#d23c2a")
        with self.shells(custom=True):
            dialog = self.dialog()
        self.assertEqual(dialog.color_row.options[-1], "#d23c2a")
        self.assertEqual(dialog.pending_color(), "#d23c2a")
        self.assertEqual(
            dialog._color_label("#d23c2a"), self.said("cartridge_color.custom_hex", hex="#D23C2A")
        )
        self.assertEqual(dialog._color_label("deep-blue"), "Deep Blue")
        picker = mock.Mock()
        with mock.patch.object(self.win, "open_cartridge_color_dialog", return_value=picker) as open_it:
            dialog.color_row.pick_button.emit("clicked")
        open_it.assert_called_once_with(self.rom)
        self.assertEqual(picker.connect.call_args.args[0], "closed")
        self.config.set_rom_cartridge_color(self.rom["path"], "SFC", "#00ff00")
        with self.shells(custom=True):
            picker.connect.call_args.args[1](picker)
        self.assertEqual(dialog.color_row.options[-1], "#00ff00")
        # Kept by the picker itself: nothing for Save to do.
        self.assertFalse(dialog.is_dirty())

    def test_a_cancelled_custom_color_keeps_the_color_picked_before(self):
        # Code review: cancelling the picker dropped the staged color.
        with self.shells(custom=True), mock.patch.object(
            art_module.cartridge_colors, "order_color_ids", side_effect=lambda ids: list(ids)
        ):
            dialog = self.dialog()
            dialog.color_row.set_selected(1)
            picker = mock.Mock()
            with mock.patch.object(self.win, "open_cartridge_color_dialog", return_value=picker):
                dialog.color_row.pick_button.emit("clicked")
            picker.connect.call_args.args[1](picker)
        self.assertEqual(dialog.pending_color(), "black")
        self.assertTrue(dialog.is_dirty())

    def test_saved_colours_are_listed_but_not_where_none_can_be_made(self):
        self.config.cartridge_colors.remember_color("#222222")
        with self.shells(custom=True):
            dialog = self.dialog()
        self.assertIn("#222222", dialog.color_row.options)
        with self.shells(custom=False):
            dialog = self.dialog()
        self.assertFalse(hasattr(dialog.color_row, "pick_button"))
        self.assertNotIn("#222222", dialog.color_row.options)

    def test_one_shell_color_means_no_color_row(self):
        with self.shells(colors=("default",)):
            dialog = self.dialog()
        self.assertIsNone(dialog.color_row)
        self.config.set_rom_cartridge_color(self.rom["path"], "SFC", "black")
        self.assertEqual(dialog.pending_color(), "black")

    def test_the_preview_renders_the_staged_color(self):
        label = _png(self.covers_dir(LABEL_ART) / f"{self.rom['name']}.png")
        rendered = _png(self.tmp / "preview.png")
        with self.shells(), mock.patch.object(
            art_module.cartridge_render, "cartridge_frame", return_value="frame.svg"
        ) as frame, mock.patch.object(
            art_module.cartridge_render, "render_cartridge", return_value=rendered
        ) as render:
            dialog = self.dialog(render_runner=inline)
            self.pump()
            self.assertEqual(render.call_args.args[0], label)
            self.assertIsInstance(dialog.cartridge_preview.get_paintable(), Gdk.Texture)
            dialog.color_row.set_selected(1)
            self.pump()
        self.assertEqual(frame.call_args_list[-1].kwargs["color"], dialog.color_row.options[0])

    def test_a_preview_that_fails_or_comes_late_paints_nothing(self):
        with self.shells(), mock.patch.object(
            art_module.cartridge_render, "cartridge_frame", return_value="frame.svg"
        ), mock.patch.object(
            art_module.cartridge_render, "render_cartridge", side_effect=RuntimeError("bad svg")
        ):
            dialog = self.dialog(render_runner=inline)
            with self.assertLogs(art_module.logger, "ERROR"):
                dialog._schedule_preview()
            self.pump()
        self.assertIsNone(dialog.cartridge_preview.get_paintable())
        with self.shells(), mock.patch.object(art_module.cartridge_render, "cartridge_frame", return_value=None):
            dialog._preview_worker(dialog._preview_generation, None, "black")
            self.pump()
        self.assertFalse(dialog._show_preview(dialog._preview_generation - 1, "x.png"))
        dialog._closed = True
        self.assertFalse(dialog._show_preview(dialog._preview_generation, "x.png"))


@needs_display
class TheWindowsWaysInTests(_DetailsCase):
    def test_open_game_details_tracks_the_dialog_on_screen(self):
        dialog = self.win.open_game_details(self.rom, tab="file")
        self.addCleanup(dialog.force_close)
        self.assertIs(self.win.game_details, dialog)
        self.assertEqual(dialog.visible_tab(), "file")
        with mock.patch.object(dialog, "reload") as reload:
            self.assertTrue(self.win.refresh_game_details(self.rom["path"]))
            self.assertFalse(self.win.refresh_game_details("/elsewhere"))
        reload.assert_called_once_with()
        # Asked again for the same game: the same window, on the new tab.
        self.assertIs(self.win.open_game_details(self.rom, tab="notes"), dialog)
        self.assertEqual(dialog.visible_tab(), "personal")
        dialog.force_close()
        self.pump()
        self.assertIsNone(self.win.game_details)
        self.assertFalse(self.win.refresh_game_details(self.rom["path"]))
        other = mock.Mock()
        self.win.game_details = other
        self.win._on_game_details_closed(dialog)
        self.assertIs(self.win.game_details, other)
        self.win.game_details = None

    def test_big_picture_has_its_own_page(self):
        self.win._big_picture = True
        self.addCleanup(setattr, self.win, "_big_picture", False)
        with mock.patch.object(self.win, "big_picture_shell", create=True) as shell:
            self.assertIsNone(self.win.open_game_details(self.rom))
        shell.open_details.assert_called_once_with(self.rom)

    def test_metadata_opens_the_details_on_game_info_or_the_bulk_editor(self):
        with mock.patch.object(self.win, "open_game_details") as details:
            self.win.open_metadata_dialog(self.rom)
        details.assert_called_once_with(self.rom, tab="info")
        other = self.win.playlist_manager.load_playlist("SFC")[1]
        with mock.patch.object(self.win, "_target_roms_for", return_value=[self.rom, other]), \
                mock.patch.object(self.win.metadata, "open_bulk_dialog") as bulk:
            self.win.edit_metadata_for(self.rom)
        bulk.assert_called_once_with([self.rom, other])


@needs_display
class TheSyncQuestionTests(_DetailsCase):
    """A sync asks before it replaces art the user chose (issue 1082)."""

    def test_synced_or_missing_art_syncs_at_once(self):
        with mock.patch.object(self.win, "sync_rom_artwork") as sync:
            self.assertIsNone(self.win.confirm_sync_rom_artwork(self.rom, COVER_ART_TYPE_BOXART))
        sync.assert_called_once_with(self.rom, COVER_ART_TYPE_BOXART, on_finished=None)

    def test_chosen_art_asks_first(self):
        for kind, art_type, key in (
            (COVER_ART, COVER_ART_TYPE_BOXART, "details.sync.replace.cover.heading"),
            (LABEL_ART, COVER_ART_TYPE_CARTRIDGE_LABEL, "details.sync.replace.label.heading"),
        ):
            _png(self.covers_dir(kind) / f"{self.rom['name']}.png")
            done = mock.Mock()
            with mock.patch.object(self.win, "sync_rom_artwork") as sync:
                question = self.win.confirm_sync_rom_artwork(self.rom, art_type, on_finished=done)
                self.addCleanup(question.force_close)
                self.assertEqual(question.get_heading(), self.said(key))
                self.assertEqual(question.get_close_response(), "cancel")
                question.emit("response", "cancel")
                sync.assert_not_called()
                question.emit("response", "replace")
            sync.assert_called_once_with(self.rom, art_type, on_finished=done)


if __name__ == "__main__":
    unittest.main()


@needs_display
class TheRetroArchChangesTests(_DetailsCase):
    """The badge and Discard changes, for settings changed in RetroArch (issue 1567)."""

    def layer(self):
        return self.win.config_manager.retroarch_user

    def changed(self):
        self.layer().merge(self.rom["path"], self.rom["console"], "config", {"rewind_granularity": "4"})

    def test_a_game_with_no_changes_shows_nothing(self):
        dialog = self.dialog()
        self.assertFalse(dialog.retroarch_changes_row.get_visible())

    def test_a_game_with_changes_shows_the_badge(self):
        self.changed()
        dialog = self.dialog()
        self.assertTrue(dialog.retroarch_changes_row.get_visible())
        self.assertEqual(dialog.discard_changes_button.get_label(), self.said("details.retroarch_changes.discard"))

    def test_discard_asks_and_cancel_keeps_them(self):
        self.changed()
        dialog = self.dialog()
        dialog.discard_changes_button.emit("clicked")
        question = dialog.ask_discard_changes()
        self.addCleanup(question.force_close)
        self.assertEqual(question.get_heading(), self.said("details.retroarch_changes.heading"))
        self.assertEqual(question.get_close_response(), "cancel")
        question.emit("response", "cancel")
        self.assertTrue(self.layer().has_changes(self.rom["path"]))
        self.assertTrue(dialog.retroarch_changes_row.get_visible())

    def test_discard_throws_them_away(self):
        self.changed()
        dialog = self.dialog()
        question = dialog.ask_discard_changes()
        self.addCleanup(question.force_close)
        with mock.patch.object(dialog, "toast") as toast:
            question.emit("response", "discard")
        self.assertFalse(self.layer().has_changes(self.rom["path"]))
        self.assertFalse(dialog.retroarch_changes_row.get_visible())
        toast.assert_called_once_with(self.said("details.retroarch_changes.discarded"))

    def test_a_layer_that_cannot_be_written_says_so(self):
        self.changed()
        dialog = self.dialog()
        with mock.patch.object(self.layer(), "discard", side_effect=OSError("read-only")), \
                mock.patch.object(dialog, "toast") as toast, \
                self.assertLogs("openemux.ui.game_details", level="WARNING"):
            dialog._on_discard_changes("discard")
        toast.assert_called_once_with(self.said("details.retroarch_changes.failed"))
        self.assertTrue(dialog.retroarch_changes_row.get_visible())

    def test_no_store_nothing_to_show_or_discard(self):
        dialog = self.dialog()
        with mock.patch.object(self.win.config_manager, "retroarch_user", None):
            dialog._sync_retroarch_changes()
            self.assertFalse(dialog.retroarch_changes_row.get_visible())
            with mock.patch.object(dialog, "toast") as toast:
                dialog._on_discard_changes("discard")
        toast.assert_not_called()
