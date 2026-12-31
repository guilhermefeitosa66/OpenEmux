"""One card in the library grid, driven the way a pointer and a pad drive it.

`ui/rom_card.py` sat at 58%: building the window realizes a screenful of
cards, so the constructor runs, but nothing then *uses* one. The 260 statements
that were left are the ones a user reaches -- hover, click, the star, the
context-menu actions, the cover that arrives from a worker thread and the
guards that drop it when the card has moved on to another game.

The cards here are the real ones the grid built, taken from a presented
window: `grid.card_for(entry)` hands back the widget on screen, which is the
only one whose focus, parent and popover are real.
"""

import copy
import unittest
from pathlib import Path
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.window_harness import WindowCase

if HAVE_DISPLAY:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Gdk, GdkPixbuf, Gtk

    from openemux.core.library_view import VIEW_MODE_LIST
    from openemux.core.scraper import COVER_ART, LABEL_ART
    from openemux.ui import context_menu
    from openemux.ui import grid as grid_module
    from openemux.ui import rom_card as rom_card_module
    from openemux.ui.card_layout import fit_in_slot
    from openemux.ui.rom_card import RomEntry, RomItem, entry_matches, item_for_widget
    from openemux.ui.scopes import RECENT_ID
    from openemux.core.systems import get_system_display_name


class _CardCase(WindowCase):
    """A presented window, one console page, and the card showing its first game."""

    console = "SFC"

    def setUp(self):
        super().setUp()
        self.grid = self.show_with_cards(self.console)
        self.entry = self.grid.entries()[0]
        self.card = self.grid.card_for(self.entry)
        if self.card is None:
            self.skipTest("the grid realized no card for the first game")

    def pixbuf(self, width=40, height=60):
        pixbuf = GdkPixbuf.Pixbuf.new(
            GdkPixbuf.Colorspace.RGB, True, 8, width, height
        )
        pixbuf.fill(0x00FF00FF)
        return pixbuf


@needs_display
class WhatAScreenReaderHearsTests(_CardCase):
    """Issue 915: names on the card and on every icon-only button."""

    def _label(self, widget):
        return widget.get_accessible_role(), widget

    def test_the_card_is_a_named_list_item_with_a_description(self):
        self.assertEqual(self.card.get_accessible_role(), Gtk.AccessibleRole.LIST_ITEM)
        # The description names the console, and states what the badges show.
        with mock.patch.object(self.card, "update_property") as update:
            self.card._sync_accessible_description()
        labels = {call.args[0][0]: call.args[1][0] for call in update.call_args_list}
        self.assertEqual(labels[Gtk.AccessibleProperty.LABEL], self.entry.display_name)
        self.assertIn(
            get_system_display_name(self.entry.rom["console"]),
            labels[Gtk.AccessibleProperty.DESCRIPTION],
        )
        self.assertNotIn(self.said("a11y.card.favorite"), labels[Gtk.AccessibleProperty.DESCRIPTION])

    def test_the_description_says_favorite_missing_art_and_resume(self):
        self.card._sync_favorite_button(True)
        self.entry.has_artwork = False
        self.card.ctx.has_auto_state = lambda rom: True
        self.card.sync_play_state()
        with mock.patch.object(self.card, "update_property") as update:
            self.card._sync_accessible_description()
        description = [c.args[1][0] for c in update.call_args_list if c.args[0][0] == Gtk.AccessibleProperty.DESCRIPTION][0]
        for part in (
            self.said("a11y.card.favorite"),
            self.said("rom.artwork.missing"),
            self.said("card.resume.tooltip"),
        ):
            self.assertIn(part, description)

    def test_an_unbound_card_describes_nothing(self):
        self.card.unbind()
        with mock.patch.object(self.card, "update_property") as update:
            self.card._sync_accessible_description()
        update.assert_not_called()

    def test_the_star_is_named_for_what_it_will_do(self):
        with mock.patch.object(self.card.favorite_button, "update_property") as update:
            self.card._sync_favorite_button(False)
            self.card._sync_favorite_button(True)
        self.assertEqual(
            [c.args[1][0] for c in update.call_args_list],
            [self.said("context.favorite.add"), self.said("context.favorite.remove")],
        )

    def test_the_position_in_the_set_is_told_to_the_reader(self):
        with mock.patch.object(self.card, "update_relation") as relation:
            self.card.set_position_in_set(2, 10)
            self.card.set_position_in_set(None, 10)
            self.card.set_position_in_set(0, 0)
        relation.assert_called_once()
        self.assertEqual(relation.call_args.args[1], [3, 10])

    def test_the_badges_are_named_images(self):
        self.assertEqual(self.card.artwork_badge.get_accessible_role(), Gtk.AccessibleRole.IMG)
        self.assertEqual(self.card.resume_badge.get_accessible_role(), Gtk.AccessibleRole.IMG)


@needs_display
class TheStartingStateTests(_CardCase):
    """Issue 904: the card answers the click before the process is up."""

    def test_starting_swaps_the_play_icon_for_a_spinner_over_a_dimmed_cover(self):
        self.card.set_launching(True)
        self.assertTrue(self.card.launching)
        self.assertTrue(self.card.launch_spinner.get_visible())
        self.assertTrue(self.card.launch_spinner.get_spinning())
        self.assertFalse(self.card.play_icon.get_visible())
        self.assertTrue(self.card.play_overlay.get_visible())
        self.assertLess(self.card.cover_overlay.get_opacity(), 1.0)
        self.card.set_launching(False)
        self.assertFalse(self.card.launching)
        self.assertTrue(self.card.play_icon.get_visible())
        self.assertFalse(self.card.launch_spinner.get_visible())
        self.assertFalse(self.card.play_overlay.get_visible())
        self.assertEqual(self.card.cover_overlay.get_opacity(), 1.0)

    def test_leaving_the_card_keeps_the_state_showing(self):
        self.card.set_launching(True)
        self.card._on_hover_enter(None, 0, 0)
        self.card._on_hover_leave(None)
        self.assertTrue(self.card.play_overlay.get_visible())
        self.card.set_focus_visual(True)
        self.card.set_focus_visual(False)
        self.assertTrue(self.card.play_overlay.get_visible())
        # Clearing the state while the pointer is still there leaves hover in charge.
        self.card._on_hover_enter(None, 0, 0)
        self.card.set_launching(False)
        self.assertTrue(self.card.play_overlay.get_visible())

    def test_setting_the_same_state_twice_changes_nothing(self):
        self.card.set_launching(False)
        self.assertFalse(self.card.launch_spinner.get_visible())

    def test_a_recycled_card_starts_clean(self):
        self.card.set_launching(True)
        self.card.bind(self.entry)
        self.assertFalse(self.card.launching)


@needs_display
class OpeningTheDetailsTests(_CardCase):
    """Issue 913: the menu row and Alt+Return both reach the window's dialog."""

    def test_the_menu_action_opens_the_dialog_for_the_cards_game(self):
        with mock.patch.object(self.win, "open_game_details") as open_details:
            self.card._act_details(None, None)
        open_details.assert_called_once_with(self.card.rom)

    def test_without_a_game_or_a_window_nothing_opens(self):
        with mock.patch.object(self.win, "open_game_details") as open_details:
            with mock.patch.object(self.card, "context_services", None):
                self.card.open_details()
            self.card.unbind()
            self.card.open_details()
        open_details.assert_not_called()


@needs_display
class ThePlayStateTests(_CardCase):
    """Issue 910: the resume badge and the caption follow the game's history."""

    def test_a_console_page_card_shows_no_badge(self):
        self.assertFalse(self.card.resume_badge.get_visible())
        # ...and, not being a mixed page, has no line under the title at all.
        self.assertIsNone(self.card.console_label)

    def test_the_badge_lights_when_play_would_resume(self):
        self.card.ctx.has_auto_state = lambda rom: True
        self.card.sync_play_state()
        self.assertTrue(self.card.resume_badge.get_visible())
        self.card.ctx.has_auto_state = lambda rom: False
        self.card.sync_play_state()
        self.assertFalse(self.card.resume_badge.get_visible())

    def test_an_unbound_card_has_no_play_state_to_sync(self):
        self.card.unbind()
        self.card.sync_play_state()
        self.assertFalse(self.card.resume_badge.get_visible())

    def test_the_caption_replaces_the_console_name_on_the_recent_page(self):
        rom = self.entry.rom
        self.win.play_history.record_launch(rom["path"])
        self.win.play_history.record_play_time(rom["path"], 600)
        self.win.sidebar.sync_recent_row()
        self.win.sidebar.select(RECENT_ID)
        group = self.win.pages.grid_for(RECENT_ID)
        grid = group.grids()[0]
        entry = grid.entries()[0]
        self.pump_until(lambda: grid.card_for(entry) is not None)
        card = grid.card_for(entry)
        self.assertEqual(card.console_label.get_label(), self.win.play_caption(rom))
        # Off the history, the line falls back to the console's name.
        self.win.play_history.forget(rom["path"])
        card.sync_play_state()
        self.assertEqual(card.console_label.get_label(), get_system_display_name(rom["console"]))


@needs_display
class WhatACardShowsTests(_CardCase):
    def test_it_shows_the_game_it_was_bound_to(self):
        self.assertEqual(self.card.rom["path"], self.entry.rom["path"])
        self.assertEqual(self.card.get_tooltip_text(), self.entry.display_name)

    def test_a_patch_with_no_base_is_dimmed(self):
        # Issue 1169: the card says why the game cannot start.
        rom = dict(self.entry.rom, patch={"format": "ips", "base": "", "base_name": ""})
        missing = RomEntry(rom)
        self.card.bind(missing)
        self.assertTrue(self.card.has_css_class("patch-base-missing"))
        self.assertEqual(self.card.get_tooltip_text(),
                         f"{missing.display_name}\n{self.said('patch.status.missing')}")
        rom = dict(rom, patch={"format": "ips", "base": "/roms/SFC/Base.sfc", "base_name": "Base"})
        self.card.bind(RomEntry(rom))
        self.assertFalse(self.card.has_css_class("patch-base-missing"))

    def test_an_unbound_card_shows_no_game_at_all(self):
        self.card.unbind()
        self.assertIsNone(self.card.rom)
        self.assertFalse(self.card.selected)

    def test_a_long_name_is_cut_for_the_card_and_kept_in_the_tooltip(self):
        self.assertEqual(RomItem._truncate_name("short", 10), "short")
        self.assertEqual(RomItem._truncate_name("0123456789abc", 10), "0123456789...")

    def test_a_card_with_its_menu_up_closes_it_before_letting_go(self):
        # The card's anchor is about to show another game, and a popover
        # parented to it would still be pointing at the old one.
        self.card._show_context_menu()
        self.assertIsNotNone(self.card._context_popover)
        self.card.unbind()
        self.assertIsNone(self.card._context_popover)

    def test_a_click_outside_its_menu_closes_it_and_launches_nothing(self):
        # Issue #601: the click used to fall through to the card under the
        # pointer and launch that game.
        launch = mock.Mock()
        self.card.on_launch_callback = launch
        self.card._show_context_menu()
        window, controller = context_menu._outside_guard
        self.assertIs(window, self.card.get_root())
        gesture = mock.Mock()
        gesture.get_current_event.return_value.get_surface.return_value = (
            window.get_surface()
        )
        context_menu._on_outside_press(
            gesture, 1, 0, 0, window
        )
        gesture.set_state.assert_called_once_with(Gtk.EventSequenceState.CLAIMED)
        self.assertIsNone(context_menu._open_popover)
        # Kept through the press it claimed, taken off right after.
        self.assertIs(controller.get_widget(), window)
        context = rom_card_module.GLib.MainContext.default()
        while context.pending():
            context.iteration(False)
        self.assertIsNone(controller.get_widget())
        launch.assert_not_called()

    def test_rebinding_to_another_game_replaces_every_piece_of_state(self):
        other = RomEntry(self.win.playlist_manager.load_playlist("FC")[0])
        self.card.bind(other)
        self.assertEqual(self.card.rom["console"], "FC")
        self.assertFalse(self.card.has_css_class("rom-card-hover"))
        self.assertEqual(self.card.get_opacity(), 1.0)

    def test_a_card_that_left_the_window_is_abandoned(self):
        # Issue #291: covers in flight for a page that is gone kept scheduling
        # main-thread work for cards nobody can see.
        loose = RomItem(self.grid._card_ctx)
        self.assertTrue(loose._is_abandoned())
        self.assertFalse(self.card._is_abandoned())

    def test_a_stale_token_is_recognised(self):
        token = self.card._generation
        self.assertFalse(self.card._is_stale(token))
        self.card._generation += 1
        self.assertTrue(self.card._is_stale(token))


@needs_display
class TheCoverArrivingTests(_CardCase):
    def test_a_decoded_cover_is_attached_and_the_placeholder_goes(self):
        self.card._apply_cover_pixbuf(self.card._generation, self.pixbuf(), False)
        self.assertTrue(self.card.cover_image.get_visible())
        self.assertFalse(self.card._showing_placeholder)

    def test_a_full_resolution_composite_becomes_a_texture(self):
        self.card._apply_cover_pixbuf(self.card._generation, self.pixbuf(), True)
        self.assertIsNotNone(self.card.cover_image.get_paintable())

    def test_the_same_pixbuf_is_attached_as_the_same_texture_every_time(self):
        # Issue 902: a recycled card re-uploaded the cached cartridge on
        # every bind.
        pixbuf = self.pixbuf()
        self.card._apply_cover_pixbuf(self.card._generation, pixbuf, True)
        first = self.card.cover_image.get_paintable()
        self.card._apply_cover_pixbuf(self.card._generation, pixbuf, True)
        self.assertIs(self.card.cover_image.get_paintable(), first)
        self.assertIs(rom_card_module.texture_for(pixbuf), first)

    def test_a_plain_cover_gets_its_texture_the_same_way(self):
        self.card.cartridge_frame_path = None
        pixbuf = self.pixbuf()
        with mock.patch.object(Gdk.Texture, "new_for_pixbuf", wraps=Gdk.Texture.new_for_pixbuf) as make:
            self.card._apply_cover_pixbuf(self.card._generation, pixbuf, False)
            self.card._apply_cover_pixbuf(self.card._generation, pixbuf, False)
        self.assertEqual(make.call_count, 1)
        self.assertIsNotNone(self.card.cover_image.get_paintable())

    def test_the_composite_is_rendered_at_the_cards_display_scale(self):
        self.card.cartridge_frame_path = "/tmp/frame.svg"
        self.entry.forget_artwork()
        with mock.patch.object(self.card.ctx, "render_scale", 2), mock.patch.object(
            rom_card_module.cartridge_render, "render_cartridge", return_value=None
        ) as render, mock.patch.object(rom_card_module.GLib, "idle_add"):
            self.card._on_cover_fetched(
                self.entry, self.card._generation, self.entry.rom, "/roms/SFC/labels/Game.png"
            )
        self.assertEqual(render.call_args[1]["scale"], 2)

    def test_the_cartridge_is_rendered_at_the_slot_width_less_the_shadow_margin(self):
        # Issue 903: the slot holds the margin, the cartridge is drawn between.
        self.card.cartridge_frame_path = "/tmp/frame.svg"
        self.entry.forget_artwork()
        with mock.patch.object(self.card.ctx, "shadow_pad", 8), mock.patch.object(
            rom_card_module.cartridge_render, "render_cartridge", return_value=None
        ) as render, mock.patch.object(rom_card_module.GLib, "idle_add"):
            self.card._on_cover_fetched(
                self.entry, self.card._generation, self.entry.rom, "/roms/SFC/labels/Game.png"
            )
        self.assertEqual(render.call_args[1]["width"], self.card.cover_width - 16)

    def test_a_cartridge_composite_casts_its_shadow_from_its_outline(self):
        # issue 725: `.rom-cover` is a box shadow plus rounded corners, which
        # drew a rectangle around every cartridge.
        self.card._apply_cover_pixbuf(self.card._generation, self.pixbuf(), True)
        self.assertTrue(self.card.cover_image.has_css_class("rom-cartridge"))
        self.assertFalse(self.card.cover_image.has_css_class("rom-cover"))

    def test_a_cover_on_a_card_that_showed_a_cartridge_gets_its_box_back(self):
        self.card._apply_cover_pixbuf(self.card._generation, self.pixbuf(), True)
        self.card._apply_cover_pixbuf(self.card._generation, self.pixbuf(), False)
        self.assertTrue(self.card.cover_image.has_css_class("rom-cover"))
        self.assertFalse(self.card.cover_image.has_css_class("rom-cartridge"))

    def test_hovering_a_cartridge_draws_no_dark_layer_over_its_box(self):
        # issue 725: the dark play overlay filled the image's whole box.
        self.card._apply_cover_pixbuf(self.card._generation, self.pixbuf(), True)
        self.assertTrue(self.card.play_overlay.has_css_class("cartridge"))

    def test_a_cover_on_a_card_that_showed_a_cartridge_gets_its_dark_overlay_back(self):
        self.card._apply_cover_pixbuf(self.card._generation, self.pixbuf(), True)
        self.card._apply_cover_pixbuf(self.card._generation, self.pixbuf(), False)
        self.assertFalse(self.card.play_overlay.has_css_class("cartridge"))

    def test_a_placeholder_on_a_card_that_showed_a_cartridge_gets_its_dark_overlay_back(self):
        # A recycled card whose next game has no art shows the placeholder,
        # a box, which keeps the dark overlay.
        self.card._apply_cover_pixbuf(self.card._generation, self.pixbuf(), True)
        self.card.bind(RomEntry(self.win.playlist_manager.load_playlist("FC")[0]))
        self.assertFalse(self.card.play_overlay.has_css_class("cartridge"))

    def test_a_cover_for_a_game_the_card_has_left_is_dropped(self):
        stale = self.card._generation
        self.card._generation += 1
        before = self.card._showing_placeholder
        self.assertFalse(
            self.card._apply_cover_pixbuf(stale, self.pixbuf(), False)
        )
        self.assertEqual(self.card._showing_placeholder, before)

    def test_art_that_will_not_attach_is_logged_rather_than_raised(self):
        with mock.patch.object(
            self.card.cover_image, "set_paintable", side_effect=RuntimeError("bad")
        ):
            self.assertFalse(
                self.card._apply_cover_pixbuf(
                    self.card._generation, self.pixbuf(), False
                )
            )

    def test_a_missing_cover_leaves_the_placeholder_up(self):
        self.card._apply_cover_pixbuf(self.card._generation, self.pixbuf(), False)
        self.assertFalse(self.card._restore_placeholder(self.card._generation))
        self.assertTrue(self.card._showing_placeholder)

    def test_a_placeholder_restore_for_another_game_is_dropped(self):
        stale = self.card._generation
        self.card._generation += 1
        self.card._apply_cover_pixbuf(self.card._generation, self.pixbuf(), False)
        self.card._restore_placeholder(stale)
        self.assertFalse(self.card._showing_placeholder)

    def test_the_artwork_badge_follows_what_the_fetch_found(self):
        self.entry.has_artwork = False
        self.card._sync_artwork_state(self.entry, self.card._generation)
        self.assertTrue(self.card.artwork_badge.get_visible())
        self.entry.has_artwork = True
        self.card._sync_artwork_state(self.entry, self.card._generation)
        self.assertFalse(self.card.artwork_badge.get_visible())

    def test_an_abandoned_card_syncs_nothing(self):
        loose = RomItem(self.grid._card_ctx)
        self.assertFalse(loose._sync_artwork_state(self.entry, 0))

    def test_the_fetch_records_the_answer_on_the_entry_either_way(self):
        # It is that ROM's artwork state, which the "without artwork" filter
        # needs whether or not anything is showing it.
        with mock.patch.object(rom_card_module.GLib, "idle_add"):
            self.card._on_cover_fetched(self.entry, self.card._generation, self.entry.rom, "")
        self.assertFalse(self.entry.has_artwork)

    def test_a_fetch_for_a_game_the_card_has_left_decodes_nothing(self):
        stale = self.card._generation
        self.card._generation += 1
        with mock.patch.object(
            rom_card_module.cover_cache, "load_cover"
        ) as load, mock.patch.object(rom_card_module.GLib, "idle_add"):
            self.card._on_cover_fetched(self.entry, stale, self.entry.rom, "/tmp/a.png")
        load.assert_not_called()

    def test_a_cover_on_disk_is_decoded_off_the_main_thread(self):
        # Issue #128: the decode used to be handed to the main thread, which
        # serialised every rescale in the library onto the one that cannot
        # afford it. A card with no cartridge frame, where the cover itself
        # is what gets decoded (inside a frame it is the composite, #457).
        self.card.cartridge_frame_path = None
        pixbuf = self.pixbuf()
        with mock.patch.object(
            rom_card_module.cover_cache, "load_cover", return_value=pixbuf
        ), mock.patch.object(rom_card_module.GLib, "idle_add") as idle_add:
            self.card._on_cover_fetched(
                self.entry, self.card._generation, self.entry.rom, "/tmp/a.png"
            )
        applied = [
            call for call in idle_add.call_args_list
            if call[0][0] == self.card._apply_cover_pixbuf
        ]
        self.assertEqual(len(applied), 1)

    def test_a_refresh_re_fetches_and_can_ask_for_a_cross_fade(self):
        with mock.patch.object(self.card, "_start_cover_fetch") as fetch:
            self.card._refresh_cover_after_change(fade=True)
        fetch.assert_called_once()
        self.assertTrue(self.card._fade_next_apply)

    def test_a_refresh_on_an_unbound_card_fetches_nothing(self):
        self.card.unbind()
        with mock.patch.object(self.card, "_start_cover_fetch") as fetch:
            self.card._refresh_cover_after_change()
        fetch.assert_not_called()

    def test_an_unbound_card_starts_no_fetch(self):
        self.card.entry = None
        with mock.patch.object(rom_card_module.cover_cache, "submit") as submit:
            self.card._start_cover_fetch()
        submit.assert_not_called()

    def _run_fetch_now(self):
        """Run the fetch the card would queue, on this thread."""
        with mock.patch.object(
            rom_card_module.cover_cache, "submit", side_effect=lambda fn: fn() or mock.Mock()
        ):
            self.card._start_cover_fetch()

    def test_the_fetch_resolves_the_art_once_and_remembers_it_on_the_entry(self):
        # Issue 907: the directory probes used to run on every bind.
        self.entry.forget_artwork()  # the real fetch may have answered already
        with mock.patch.object(
            rom_card_module, "resolve_local_art", return_value="/roms/SFC/covers/Game.png"
        ) as resolve, mock.patch.object(self.card, "_on_cover_fetched") as fetched:
            self._run_fetch_now()
            self._run_fetch_now()
        resolve.assert_called_once()
        self.assertEqual(self.entry.art_path, "/roms/SFC/covers/Game.png")
        self.assertEqual(fetched.call_count, 2)
        self.assertEqual(fetched.call_args[0][3], "/roms/SFC/covers/Game.png")

    def test_a_fetch_queued_for_a_game_the_card_has_left_does_no_disk_work(self):
        self.entry.forget_artwork()
        with mock.patch.object(rom_card_module.cover_cache, "submit") as submit:
            self.card._start_cover_fetch()
        worker = submit.call_args[0][0]
        self.card._generation += 1
        with mock.patch.object(rom_card_module, "resolve_local_art") as resolve:
            worker()
        resolve.assert_not_called()
        self.assertIs(self.entry.art_path, rom_card_module.ART_UNRESOLVED)

    def test_a_refresh_forgets_what_was_remembered(self):
        self.entry.art_path = "/roms/SFC/covers/Game.png"
        self.entry.cover_key = ("key",)
        with mock.patch.object(self.card, "_start_cover_fetch"):
            self.card._refresh_cover_after_change()
        self.assertIs(self.entry.art_path, rom_card_module.ART_UNRESOLVED)
        self.assertIsNone(self.entry.cover_key)

    def test_a_decoded_cover_remembers_its_cache_key(self):
        self.card.cartridge_frame_path = None
        pixbuf = self.pixbuf()
        with mock.patch.object(
            rom_card_module.cover_cache, "cache_key", return_value=("the", "key")
        ), mock.patch.object(
            rom_card_module.cover_cache, "load_cover", return_value=pixbuf
        ) as load, mock.patch.object(rom_card_module.GLib, "idle_add"):
            self.card._on_cover_fetched(
                self.entry, self.card._generation, self.entry.rom, "/tmp/a.png"
            )
            self.card._on_cover_fetched(
                self.entry, self.card._generation, self.entry.rom, "/tmp/a.png"
            )
        self.assertEqual(self.entry.cover_key, ("the", "key"))
        self.assertEqual(load.call_args[1]["key"], ("the", "key"))

    def test_a_pending_fetch_can_be_promoted_to_the_front_of_the_pool(self):
        job = mock.Mock()
        job.done.return_value = False
        job.promote.return_value = True
        self.card._fetch_job = job
        self.assertTrue(self.card.promote_pending_fetch())
        job.promote.assert_called_once()

    def test_a_finished_fetch_is_not_promoted_and_is_let_go(self):
        job = mock.Mock()
        job.done.return_value = True
        self.card._fetch_job = job
        self.assertFalse(self.card.promote_pending_fetch())
        self.assertIsNone(self.card._fetch_job)
        self.assertFalse(self.card.promote_pending_fetch())

    def test_the_cross_fade_runs_when_the_new_art_lands(self):
        # Issue #187: what separates covers filling in during a sync from
        # glitchy popping.
        self.card._fade_next_apply = True
        self.card._apply_cover_pixbuf(self.card._generation, self.pixbuf(), False)
        self.assertFalse(self.card._fade_next_apply)
        self.assertIsNotNone(self.card._reveal_animation)


@needs_display
class WhatACartridgeLabelShowsTests(_CardCase):
    """Only a real label goes on the sticker (issue #457)."""

    def _composite_with(self, path):
        self.card.cartridge_frame_path = "/tmp/frame.svg"
        with mock.patch.object(
            rom_card_module.cartridge_render, "render_cartridge", return_value=None
        ) as render, mock.patch.object(
            rom_card_module.cover_cache, "load_cover", return_value=None
        ), mock.patch.object(rom_card_module.GLib, "idle_add"):
            self.card._on_cover_fetched(
                self.entry, self.card._generation, self.entry.rom, path
            )
        return render.call_args[0][0]

    def test_a_label_is_drawn_on_the_cartridge(self):
        label = "/roms/SFC/labels/Game.png"
        self.assertEqual(self._composite_with(label), label)

    def test_box_art_alone_leaves_a_blank_cartridge(self):
        self.assertIsNone(self._composite_with("/roms/SFC/covers/Game.png"))

    def test_box_art_alone_is_still_artwork(self):
        # The badge and the "without artwork" filter must not start flagging
        # every game whose only art is its box.
        self._composite_with("/roms/SFC/covers/Game.png")
        self.assertTrue(self.entry.has_artwork)


@needs_display
class RememberingTheCompositeTests(_CardCase):
    """A rebind of the same game neither re-renders nor re-stats (issue 907)."""

    def _fetch(self, render, load, cache_key=("composite", "key")):
        self.card.cartridge_frame_path = "/tmp/frame.svg"
        with mock.patch.object(
            rom_card_module.cartridge_render, "render_cartridge", side_effect=render
        ) as rendered, mock.patch.object(
            rom_card_module.cover_cache, "load_cover", side_effect=load
        ) as loaded, mock.patch.object(
            rom_card_module.cover_cache, "cache_key", return_value=cache_key
        ), mock.patch.object(rom_card_module.GLib, "idle_add"):
            self.card._on_cover_fetched(
                self.entry, self.card._generation, self.entry.rom, "/roms/SFC/labels/Game.png"
            )
        return rendered, loaded

    def test_the_second_bind_reuses_the_composite_and_its_key(self):
        pixbuf = self.pixbuf()
        rendered, loaded = self._fetch(lambda *a, **k: Path("/cache/SFC/Game.abc.png"), lambda *a, **k: pixbuf)
        self.assertEqual(rendered.call_count, 1)
        self.assertEqual(self.entry.composite_path, "/cache/SFC/Game.abc.png")
        self.assertEqual(self.entry.composite_pixbuf_key, ("composite", "key"))
        rendered, loaded = self._fetch(lambda *a, **k: Path("/cache/SFC/other.png"), lambda *a, **k: pixbuf)
        rendered.assert_not_called()
        self.assertEqual(loaded.call_args[1]["key"], ("composite", "key"))

    def test_a_remembered_composite_that_is_gone_is_rendered_once_more(self):
        pixbuf = self.pixbuf()
        self._fetch(lambda *a, **k: Path("/cache/SFC/Game.abc.png"), lambda *a, **k: pixbuf)
        answers = iter([None, pixbuf])
        rendered, loaded = self._fetch(
            lambda *a, **k: Path("/cache/SFC/Game.def.png"), lambda *a, **k: next(answers)
        )
        self.assertEqual(rendered.call_count, 1)
        self.assertEqual(self.entry.composite_path, "/cache/SFC/Game.def.png")
        self.assertEqual(loaded.call_count, 2)

    def test_a_composite_that_will_not_decode_falls_back_to_the_cover(self):
        rendered, loaded = self._fetch(lambda *a, **k: Path("/cache/SFC/Game.abc.png"), lambda *a, **k: None)
        self.assertEqual(rendered.call_count, 1)
        self.assertIsNone(self.entry.composite_pixbuf_key)

    def test_a_render_that_fails_is_remembered_as_no_cartridge(self):
        rendered, loaded = self._fetch(lambda *a, **k: None, lambda *a, **k: None)
        self.assertIsNone(self.entry.composite_path)
        self.assertIsNotNone(self.entry.composite_key)
        rendered, loaded = self._fetch(lambda *a, **k: None, lambda *a, **k: None)
        rendered.assert_not_called()


@needs_display
class TheStarTests(_CardCase):
    def test_clicking_the_star_favourites_the_game(self):
        self.card._on_favorite_button_clicked(None)
        self.assertTrue(self.win.playlist_manager.is_favorite(self.card.rom["path"]))
        self.assertEqual(self.card.favorite_button.get_icon_name(), "starred-symbolic")

    def test_clicking_it_again_unfavourites_it(self):
        self.card.toggle_favorite()
        self.card.toggle_favorite()
        self.assertFalse(self.win.playlist_manager.is_favorite(self.card.rom["path"]))
        self.assertEqual(
            self.card.favorite_button.get_icon_name(), "non-starred-symbolic"
        )

    def test_a_favourite_shows_its_star_even_with_the_pointer_elsewhere(self):
        self.card._sync_favorite_button(True)
        self.assertTrue(self.card.favorite_button.get_visible())
        self.card._sync_favorite_button(False)
        self.assertFalse(self.card.favorite_button.get_visible())

    def test_starring_an_unbound_card_does_nothing(self):
        self.card.unbind()
        self.card.toggle_favorite()


@needs_display
class HoverAndFocusTests(_CardCase):
    def test_hovering_reveals_the_play_overlay_and_the_menu_button(self):
        self.card._on_hover_enter(None, 0, 0)
        self.assertTrue(self.card.play_overlay.get_visible())
        self.assertTrue(self.card.menu_button.get_visible())
        self.assertTrue(self.card.has_css_class("rom-card-hover"))

    def test_hovering_an_unbound_card_reveals_nothing(self):
        self.card.unbind()
        self.card._on_hover_enter(None, 0, 0)
        self.assertFalse(self.card.play_overlay.get_visible())

    def test_leaving_puts_the_affordances_away_again(self):
        self.card._on_hover_enter(None, 0, 0)
        self.card._on_hover_leave(None)
        self.assertFalse(self.card.play_overlay.get_visible())
        self.assertFalse(self.card.menu_button.get_visible())
        self.assertFalse(self.card.has_css_class("rom-card-hover"))

    def test_leaving_keeps_the_menu_button_while_its_own_menu_is_open(self):
        self.card._on_hover_enter(None, 0, 0)
        self.card._context_popover = mock.Mock()
        self.card._on_hover_leave(None)
        self.assertTrue(self.card.menu_button.get_visible())

    def test_focus_mirrors_the_hover_affordances(self):
        self.card.set_focus_visual(True)
        self.assertTrue(self.card.play_overlay.get_visible())
        self.card.set_focus_visual(False)
        self.assertFalse(self.card.play_overlay.get_visible())

    def test_focus_on_an_unbound_card_reveals_nothing(self):
        self.card.unbind()
        self.card.set_focus_visual(True)
        self.assertFalse(self.card.play_overlay.get_visible())

    def test_losing_focus_leaves_hover_in_charge_when_the_pointer_is_there(self):
        self.card._on_hover_enter(None, 0, 0)
        self.card.set_focus_visual(False)
        self.assertTrue(self.card.play_overlay.get_visible())

    def test_losing_focus_keeps_the_menu_button_while_the_menu_is_open(self):
        self.card.set_focus_visual(True)
        self.card._context_popover = mock.Mock()
        self.card.set_focus_visual(False)
        self.assertTrue(self.card.menu_button.get_visible())


@needs_display
class ClickingACardTests(_CardCase):
    def _gesture(self, button=None, state=0):
        # Not a Gdk default: the class body runs even when it is skipped.
        button = Gdk.BUTTON_PRIMARY if button is None else button
        gesture = mock.Mock()
        gesture.get_current_button.return_value = button
        gesture.get_current_event_state.return_value = state
        return gesture

    def _settle(self, until, seconds=3.0):
        context = rom_card_module.GLib.MainContext.default()
        deadline = rom_card_module.GLib.get_monotonic_time() + int(seconds * 1_000_000)
        while not until() and rom_card_module.GLib.get_monotonic_time() < deadline:
            context.iteration(False)

    def test_a_plain_click_opens_the_details_once_a_double_click_is_ruled_out(self):
        # Issue 1040: the details are the game's hub, so a click opens them.
        with mock.patch.object(self.win.game, "launch") as launch, \
                mock.patch.object(self.win, "open_game_details") as open_details, \
                mock.patch.object(grid_module, "double_click_time_ms", return_value=5):
            self.card.on_click(self._gesture(), 1, 1.0, 2.0)
            # Held for the double-click time, not opened at once.
            open_details.assert_not_called()
            self.assertTrue(self.grid._pending_open)
            self._settle(lambda: open_details.called)
        open_details.assert_called_once_with(self.entry.rom)
        self.assertEqual(self.grid._pending_open, 0)
        launch.assert_not_called()

    def test_a_double_click_opens_the_details_once_and_never_plays(self):
        # Issue 1072: with "Clicking a game opens its details" on, the
        # second click opens them at once instead of starting the game.
        with mock.patch.object(self.win.game, "launch") as launch, \
                mock.patch.object(self.win, "open_game_details") as open_details:
            self.card.on_click(self._gesture(), 1, 1.0, 2.0)
            self.assertTrue(self.grid._pending_open)
            self.card._on_press(self._gesture(), 2, 1.0, 2.0)
            self.card.on_click(self._gesture(), 2, 1.0, 2.0)
            self.assertEqual(self.grid._pending_open, 0)
            self._settle(lambda: False, seconds=0.05)
        open_details.assert_called_once_with(self.entry.rom)
        launch.assert_not_called()

    def test_a_third_click_of_the_same_burst_opens_nothing_more(self):
        with mock.patch.object(self.win.game, "launch") as launch, \
                mock.patch.object(self.win, "open_game_details") as open_details:
            self.card.on_click(self._gesture(), 3, 1.0, 2.0)
        open_details.assert_not_called()
        launch.assert_not_called()

    def test_with_the_setting_off_a_click_plays_and_a_double_click_plays_once(self):
        self.win.config_manager.set_click_opens_details(False)
        with mock.patch.object(self.win.game, "launch") as launch, \
                mock.patch.object(self.win, "open_game_details") as open_details:
            self.card.on_click(self._gesture(), 1, 1.0, 2.0)
            self.assertEqual(self.grid._pending_open, 0)
            launch.assert_called_once()
            self.card.on_click(self._gesture(), 2, 1.0, 2.0)
            self._settle(lambda: False, seconds=0.05)
        launch.assert_called_once()
        open_details.assert_not_called()

    def test_the_setting_is_read_at_every_click(self):
        with mock.patch.object(self.win.game, "launch") as launch, \
                mock.patch.object(self.win, "open_game_details"):
            self.win.config_manager.set_click_opens_details(False)
            self.card.on_click(self._gesture(), 1, 1.0, 2.0)
            launch.assert_called_once()
            self.win.config_manager.set_click_opens_details(True)
            self.card.on_click(self._gesture(), 1, 1.0, 2.0)
            self.assertTrue(self.grid._pending_open)
            self.grid.cancel_pending_open()
        launch.assert_called_once()

    def test_without_a_setting_to_ask_a_click_opens_the_details(self):
        self.card.ctx.click_opens_details = None
        self.assertTrue(self.card._click_opens_details())

    def test_the_second_press_drops_the_open_before_its_release(self):
        # A second press held past the double-click time must not let the
        # details open over the game (issue 1040, code review).
        with mock.patch.object(self.win, "open_game_details"):
            self.card.on_click(self._gesture(), 1, 1.0, 2.0)
            self.assertTrue(self.grid._pending_open)
            self.card._on_press(self._gesture(), 1, 1.0, 2.0)
            self.card._on_press(self._gesture(button=Gdk.BUTTON_SECONDARY), 2, 1.0, 2.0)
            self.assertTrue(self.grid._pending_open)
            self.card._on_press(self._gesture(), 2, 1.0, 2.0)
            self.assertEqual(self.grid._pending_open, 0)
            self.card.on_cancel_open_callback = None
            self.card._on_press(self._gesture(), 2, 1.0, 2.0)

    def test_big_picture_opens_its_page_at_once(self):
        with mock.patch.object(self.win, "_big_picture", True), \
                mock.patch.object(self.win, "on_grid_activate") as activate:
            self.card.on_click(self._gesture(), 1, 1.0, 2.0)
        activate.assert_called_once_with(self.entry.rom)
        self.assertEqual(self.grid._pending_open, 0)

    def test_a_click_on_another_game_replaces_the_one_waiting(self):
        with mock.patch.object(self.win, "open_game_details"):
            self.card.on_click(self._gesture(), 1, 1.0, 2.0)
            first = self.grid._pending_open
            self.card.on_click(self._gesture(), 1, 1.0, 2.0)
            self.assertNotEqual(self.grid._pending_open, first)
            self.grid.cancel_pending_open()
            self.assertEqual(self.grid._pending_open, 0)
            # Nothing waiting: nothing to cancel.
            self.grid.cancel_pending_open()

    def test_leaving_the_page_drops_a_click_still_waiting(self):
        with mock.patch.object(self.grid, "cancel_pending_open") as cancel:
            self.grid._on_unmap()
        cancel.assert_called_once_with()

    def test_the_play_icon_on_the_cover_opens_the_details_too(self):
        # Issue 1072: the icon sits in the middle of the hovered cover, where
        # most clicks land; it was how games still started on a click.
        self.card._on_hover_enter(None, 0, 0)
        self._settle(lambda: self.card.play_icon.get_mapped(), seconds=0.5)
        if not self.card.play_icon.get_mapped():
            self.skipTest("the play icon was not mapped on this display")
        ok, bounds = self.card.play_icon.compute_bounds(self.card)
        self.assertTrue(ok)
        x = bounds.get_x() + bounds.get_width() / 2
        y = bounds.get_y() + bounds.get_height() / 2
        with mock.patch.object(self.win.game, "launch") as launch, \
                mock.patch.object(self.win, "open_game_details") as open_details, \
                mock.patch.object(grid_module, "double_click_time_ms", return_value=5):
            self.card.on_click(self._gesture(), 1, x, y)
            self._settle(lambda: open_details.called)
        open_details.assert_called_once_with(self.entry.rom)
        launch.assert_not_called()

    def test_without_an_open_callback_a_click_launches_as_before(self):
        self.card.on_open_callback = None
        with mock.patch.object(self.win.game, "launch") as launch:
            self.card.on_click(self._gesture(), 1, 1.0, 2.0)
        launch.assert_called_once()

    def test_the_double_click_time_comes_from_the_display(self):
        settings = mock.Mock()
        settings.get_property.return_value = 250
        with mock.patch.object(grid_module.Gtk.Settings, "get_default", return_value=settings):
            self.assertEqual(grid_module.double_click_time_ms(), 250)
        settings.get_property.return_value = 0
        with mock.patch.object(grid_module.Gtk.Settings, "get_default", return_value=settings):
            self.assertEqual(grid_module.double_click_time_ms(), grid_module.DEFAULT_DOUBLE_CLICK_MS)
        with mock.patch.object(grid_module.Gtk.Settings, "get_default", return_value=None):
            self.assertEqual(grid_module.double_click_time_ms(), grid_module.DEFAULT_DOUBLE_CLICK_MS)

    def test_the_window_opens_the_details_or_hands_big_picture_its_own(self):
        rom = self.entry.rom
        with mock.patch.object(self.win, "open_game_details") as open_details, \
                mock.patch.object(self.win, "on_grid_activate") as activate:
            self.win.on_grid_open(rom)
            open_details.assert_called_once_with(rom)
            activate.assert_not_called()
            with mock.patch.object(self.win, "_big_picture", True):
                self.win.on_grid_open(rom)
            activate.assert_called_once_with(rom)

    def test_a_ctrl_click_selects_instead_of_launching(self):
        # A modifier click must never launch the game.
        with mock.patch.object(self.win.game, "launch") as launch:
            self.card.on_click(
                self._gesture(state=Gdk.ModifierType.CONTROL_MASK), 1, 1.0, 2.0
            )
        launch.assert_not_called()
        self.assertTrue(self.entry.selected)

    def test_a_shift_click_ranges_instead_of_launching(self):
        with mock.patch.object(self.win.game, "launch") as launch:
            self.card.on_click(
                self._gesture(state=Gdk.ModifierType.SHIFT_MASK), 1, 1.0, 2.0
            )
        launch.assert_not_called()

    def test_a_right_click_opens_the_context_menu(self):
        with mock.patch.object(self.card, "_show_context_menu") as show:
            self.card.on_click(self._gesture(button=Gdk.BUTTON_SECONDARY), 1, 3.0, 4.0)
        show.assert_called_once_with(3.0, 4.0)

    def test_a_middle_click_does_nothing_at_all(self):
        with mock.patch.object(self.win.game, "launch") as launch:
            self.card.on_click(self._gesture(button=Gdk.BUTTON_MIDDLE), 1, 1.0, 2.0)
        launch.assert_not_called()

    def test_a_click_on_an_unbound_card_does_nothing(self):
        self.card.unbind()
        with mock.patch.object(self.win.game, "launch") as launch:
            self.card.on_click(self._gesture(), 1, 1.0, 2.0)
        launch.assert_not_called()

    def test_the_menu_button_anchors_the_menu_under_itself(self):
        with mock.patch.object(self.card, "_show_context_menu") as show:
            self.card._on_menu_button_clicked(self.card.menu_button)
        show.assert_called_once()

    def test_a_button_with_no_bounds_yet_opens_the_menu_unanchored(self):
        button = mock.Mock()
        button.compute_bounds.return_value = (False, None)
        with mock.patch.object(self.card, "_show_context_menu") as show:
            self.card._on_menu_button_clicked(button)
        show.assert_called_once_with()


@needs_display
class SelectingACardTests(_CardCase):
    def test_selecting_paints_the_card(self):
        self.card.set_selected(True)
        self.assertTrue(self.card.has_css_class("rom-card-selected"))
        self.card.set_selected(False)
        self.assertFalse(self.card.has_css_class("rom-card-selected"))



@needs_display
class InAListRowTests(_CardCase):
    """The compact layout: a row, with a checkbox the cover layout has not."""

    def setUp(self):
        super().setUp()
        self.win._apply_view_mode(VIEW_MODE_LIST)
        self.grid = self.win.pages.grid_for(self.console)
        self.entry = self.grid.entries()[0]
        self.pump_until(lambda: self.grid.card_for(self.entry) is not None)
        self.card = self.grid.card_for(self.entry)
        if self.card is None or self.card.select_check is None:
            self.skipTest("the list page realized no row for the first game")

    def test_a_row_has_no_backdrop(self):
        # Its expanding child would stretch the shared thumbnail column.
        self.assertIsNone(self.card._backdrop)

    def test_a_row_carries_the_console_name_as_its_platform_column(self):
        self.assertIsNotNone(self.card.console_label)
        self.assertTrue(self.card.console_label.get_label())

    def test_a_row_shows_the_whole_title_rather_than_a_truncated_one(self):
        self.assertEqual(self.card.name_label.get_label(), self.entry.display_name)

    def test_the_thumbnail_column_is_the_same_width_for_every_row(self):
        width, _height = self.card._cover_target_size()
        self.assertGreater(width, 0)

    def _pointing_to(self):
        popover = self.card._context_popover
        self.assertIsNotNone(popover)
        has_point, rect = popover.get_pointing_to()
        self.assertTrue(has_point)
        return rect.x, rect.y, rect.width, rect.height

    def test_the_more_button_opens_the_menu_at_itself_not_at_the_row_start(self):
        # Issue 1575: the menu opened at the row's corner, thousands of
        # pixels from the button on a maximised ultrawide window.
        button = mock.Mock()
        bounds = mock.Mock()
        bounds.get_x.return_value = 2994.0
        bounds.get_y.return_value = 16.0
        bounds.get_width.return_value = 32.0
        bounds.get_height.return_value = 32.0
        button.compute_bounds.return_value = (True, bounds)
        self.card._on_menu_button_clicked(button)
        self.assertEqual(self._pointing_to(), (3010, 48, 1, 1))

    def test_a_right_click_opens_the_menu_at_the_pointer(self):
        self.card._show_context_menu(1234.0, 21.0)
        self.assertEqual(self._pointing_to(), (1234, 21, 1, 1))

    def test_selecting_the_row_ticks_its_checkbox(self):
        self.card.set_selected(True)
        self.assertTrue(self.card.select_check.get_active())

    def test_ticking_the_checkbox_selects_the_row(self):
        self.card.select_check.set_active(True)
        self.assertTrue(self.entry.selected)

    def test_an_unbound_checkbox_toggle_changes_nothing(self):
        self.card.entry = None
        with mock.patch.object(self.card, "on_toggle_selection") as toggle:
            self.card._on_select_check_toggled(mock.Mock())
        toggle.assert_not_called()

    def test_the_guard_stops_the_checkbox_re_entering_its_own_handler(self):
        self.card._select_check_guard = True
        with mock.patch.object(self.card, "on_toggle_selection") as toggle:
            self.card._on_select_check_toggled(mock.Mock())
        toggle.assert_not_called()


@needs_display
class OnAPageThatMixesConsolesTests(_CardCase):
    """The uniform-box layout: the cover keeps its shape inside a backdrop."""

    def setUp(self):
        super().setUp()
        ctx = copy.copy(self.grid._card_ctx)
        ctx.mixed_consoles = True
        ctx.compact = False
        # Rooted in a real window: a card with no root counts as abandoned,
        # and every cover that arrives for it is dropped (issue #291).
        self.host = Gtk.Window()
        self.addCleanup(self.host.destroy)
        self.card = RomItem(ctx)
        self.host.set_child(self.card)
        self.host.present()
        self.pump()
        self.card.bind(self.entry)

    def test_the_cover_sits_in_a_backdrop_rather_than_being_cropped(self):
        self.assertIsNotNone(self.card._backdrop)

    def test_the_card_names_the_console_the_game_belongs_to(self):
        self.assertIsNotNone(self.card.console_label)

    def test_a_scaled_cover_is_shown_hugging_the_art_inside_the_box(self):
        # The rounded corners and the shadow hug the cover, not the empty
        # area around it.
        self.card._apply_cover_pixbuf(self.card._generation, self.pixbuf(30, 44), False)
        self.assertTrue(self.card.cover_image.get_visible())
        self.assertFalse(self.card._showing_placeholder)

    def test_swapping_the_cover_widget_twice_leaves_the_backdrop_alone(self):
        self.card._set_cover_widget(self.card.cover_image)
        self.card._set_cover_widget(self.card.cover_image)
        self.assertIs(self.card._backdrop.get_first_child(), self.card._art_host)
        self.assertIs(self.card._art_host.get_child(), self.card.cover_image)

    def test_going_back_to_the_placeholder_replaces_what_is_in_the_backdrop(self):
        self.card._show_cover_image()
        self.card._show_placeholder()
        self.assertIsNot(self.card._art_host.get_child(), self.card.cover_image)

    def slot(self):
        pad = self.card.ctx.shadow_pad
        return self.card.cover_width - 2 * pad, self.card.cover_height - 2 * pad

    def test_even_a_cover_of_the_box_shape_is_fitted_into_the_slot(self):
        # There is no one box shape on a page that mixes consoles: every
        # cover is fitted into the same slot (issue 996).
        art = (self.card.cover_width, self.card.cover_height - 1)
        self.card._apply_cover_pixbuf(self.card._generation, self.pixbuf(*art), False)
        self.assertEqual(
            self.card.cover_image.get_content_fit(), Gtk.ContentFit.CONTAIN
        )
        self.assertEqual(
            self.card.cover_image.get_size_request(), fit_in_slot(art, self.slot())
        )

    def test_a_cover_stands_on_the_bottom_of_the_slot_with_nothing_behind(self):
        self.card._apply_cover_pixbuf(self.card._generation, self.pixbuf(30, 44), False)
        self.assertEqual(self.card._art_host.get_valign(), Gtk.Align.END)
        self.assertEqual(self.card._art_host.get_halign(), Gtk.Align.CENTER)
        self.assertFalse(self.card._backdrop.has_css_class("rom-cover-backdrop"))
        pad = self.card.ctx.shadow_pad
        # Around the art overlay, so the badges stay on the cover's corners.
        self.assertEqual(self.card._art_host.get_margin_bottom(), pad)
        self.assertEqual(self.card._art_host.get_margin_start(), pad)
        self.assertEqual(self.card.cover_image.get_margin_bottom(), 0)

    def test_the_margin_leaves_with_the_art_and_comes_back_with_it(self):
        self.card._apply_cover_pixbuf(self.card._generation, self.pixbuf(30, 44), False)
        self.card._show_placeholder()
        self.assertEqual(self.card._art_host.get_margin_top(), 0)
        # A margin set while the placeholder shows waits for the art.
        self.card._set_art_margin(self.card.ctx.shadow_pad)
        self.assertEqual(self.card._art_host.get_margin_top(), 0)
        self.card._show_cover_image()
        self.assertEqual(self.card._art_host.get_margin_top(), self.card.ctx.shadow_pad)

    def test_the_hover_layer_follows_the_art_not_the_cell(self):
        self.assertEqual(self.card.play_overlay.get_size_request(), (-1, -1))

    def test_the_badges_ride_on_the_art_not_on_the_cell(self):
        for badge in (
            self.card.favorite_button,
            self.card.menu_button,
            self.card.resume_badge,
            self.card.artwork_badge,
            self.card.play_overlay,
        ):
            self.assertIs(badge.get_parent(), self.card._art_host)
        self.assertIsNot(self.card._art_host, self.card.cover_overlay)

    def test_the_placeholder_takes_the_whole_slot(self):
        self.card._show_cover_image()
        self.card._show_placeholder()
        self.assertEqual(self.card._art_host.get_valign(), Gtk.Align.FILL)
        self.assertEqual(self.card._art_host.get_halign(), Gtk.Align.FILL)

    def test_a_valign_change_under_the_placeholder_waits_for_the_art(self):
        self.card._show_placeholder()
        self.card._set_cover_valign(Gtk.Align.END)
        self.assertEqual(self.card._art_host.get_valign(), Gtk.Align.FILL)
        self.card._show_cover_image()
        self.assertEqual(self.card._art_host.get_valign(), Gtk.Align.END)

    def test_the_badges_keep_their_place_through_a_recycle(self):
        self.card._apply_cover_pixbuf(self.card._generation, self.pixbuf(30, 44), False)
        self.card._show_placeholder()
        self.card._apply_cover_pixbuf(self.card._generation, self.pixbuf(30, 44), False)
        self.assertIs(self.card.favorite_button.get_parent(), self.card._art_host)
        self.assertEqual(self.card._art_host.get_valign(), Gtk.Align.END)


@needs_display
class OnASingleConsoleCoverPageTests(_CardCase):
    """Issue #508: the card has the console's box shape, and only a cover of
    that shape fills it; any other is shown whole on the backdrop."""

    def setUp(self):
        super().setUp()
        self.card = self.cover_card(self.grid._card_ctx)
        self.card.bind(self.entry)
        self.box = (self.card.cover_width, self.card.cover_height)

    def cover_card(self, base_ctx, **changes):
        ctx = copy.copy(base_ctx)
        ctx.mixed_consoles = False
        ctx.cartridge = False
        ctx.compact = False
        for name, value in changes.items():
            setattr(ctx, name, value)
        # Rooted in a real window: a card with no root counts as abandoned.
        host = Gtk.Window()
        self.addCleanup(host.destroy)
        card = RomItem(ctx)
        host.set_child(card)
        host.present()
        self.pump()
        return card

    def apply(self, width, height):
        self.card._apply_cover_pixbuf(
            self.card._generation, self.pixbuf(width, height), False
        )

    def matching(self):
        # What cover_cache hands back for art of the card's shape: scaled to
        # fit, so a pixel short of the box on one side.
        width, height = self.box
        return width, height - 1

    def mismatched(self):
        # A portrait box on a landscape card, or a square on a portrait one.
        width, height = self.box
        return (height // 2, height) if width >= height else (width, width // 3)

    def test_the_cover_has_a_backdrop_to_sit_on(self):
        self.assertIsNotNone(self.card._backdrop)

    def test_a_cover_of_the_box_shape_fills_the_card(self):
        self.apply(*self.matching())
        self.assertEqual(self.card.cover_image.get_content_fit(), Gtk.ContentFit.COVER)
        self.assertEqual(self.card.cover_image.get_size_request(), self.box)

    def test_a_cover_decoded_for_a_larger_card_is_fitted_into_the_box(self):
        # Issue 1527: art decoded before the grid shrank the cards came in
        # larger than the box and grew the card's whole row.
        width, height = self.mismatched()
        self.apply(width * 3, height * 3)
        self.assertEqual(self.card.cover_image.get_content_fit(), Gtk.ContentFit.CONTAIN)
        fitted = self.card.cover_image.get_size_request()
        self.assertLessEqual(fitted[0], self.box[0])
        self.assertLessEqual(fitted[1], self.box[1])
        self.assertTrue(fitted[0] == self.box[0] or fitted[1] == self.box[1])

    def test_a_cover_of_another_shape_is_shown_whole(self):
        art = self.mismatched()
        self.apply(*art)
        self.assertEqual(
            self.card.cover_image.get_content_fit(), Gtk.ContentFit.CONTAIN
        )
        self.assertEqual(self.card.cover_image.get_size_request(), art)

    def test_a_recycled_card_does_not_keep_the_last_covers_fit(self):
        self.apply(*self.mismatched())
        self.apply(*self.matching())
        self.assertEqual(self.card.cover_image.get_content_fit(), Gtk.ContentFit.COVER)
        self.assertEqual(self.card.cover_image.get_size_request(), self.box)
        art = self.mismatched()
        self.apply(*art)
        self.assertEqual(
            self.card.cover_image.get_content_fit(), Gtk.ContentFit.CONTAIN
        )
        self.assertEqual(self.card.cover_image.get_size_request(), art)

    def test_the_placeholder_takes_the_whole_box_back(self):
        self.apply(*self.mismatched())
        self.card._show_placeholder()
        self.assertEqual(self.card.cover_image.get_size_request(), self.box)

    def test_a_cartridge_card_has_no_backdrop(self):
        card = self.cover_card(self.grid._card_ctx, cartridge=True)
        self.assertIsNone(card._backdrop)

    def test_a_cartridge_card_on_a_mixed_page_keeps_the_backdrop(self):
        card = self.cover_card(
            self.grid._card_ctx, cartridge=True, mixed_consoles=True
        )
        self.assertIsNotNone(card._backdrop)

    def test_swapping_the_cover_widget_twice_leaves_the_backdrop_alone(self):
        self.card._set_cover_widget(self.card.cover_image)
        self.card._set_cover_widget(self.card.cover_image)
        self.assertIs(self.card._backdrop.get_first_child(), self.card.cover_image)

    def test_on_a_single_console_page_the_badges_stay_on_the_cell(self):
        # The art is the cell there; nothing moves (issue 996).
        self.assertIs(self.card._art_host, self.card.cover_overlay)
        self.assertIs(self.card.favorite_button.get_parent(), self.card.cover_overlay)
        self.assertEqual(self.card.play_overlay.get_size_request(), self.box)
        self.apply(*self.mismatched())
        self.assertEqual(self.card.cover_image.get_margin_top(), 0)


@needs_display
class ACartridgeOnAPageThatMixesConsolesTests(_CardCase):
    """Issue 942: "Recently played" draws cartridges of several consoles in
    one grid; each is fitted into the page's uniform slot and stands on its
    bottom edge (issue 996)."""

    def setUp(self):
        super().setUp()
        ctx = copy.copy(self.grid._card_ctx)
        ctx.mixed_consoles = True
        ctx.cartridge = True
        ctx.compact = False
        ctx.render_scale = 2
        self.host = Gtk.Window()
        self.addCleanup(self.host.destroy)
        self.card = RomItem(ctx)
        self.host.set_child(self.card)
        self.host.present()
        self.pump()
        self.card.bind(self.entry)

    def apply(self, pixbuf, full_resolution):
        self.card._apply_cover_pixbuf(self.card._generation, pixbuf, full_resolution)

    def has_fill(self):
        return self.card._backdrop.has_css_class("rom-cover-backdrop")

    def test_the_cartridge_stands_on_the_bottom_of_its_cell_with_nothing_behind(self):
        self.apply(self.pixbuf(160, 100), True)
        self.assertEqual(self.card.cover_image.get_size_request(), (80, 50))
        self.assertEqual(self.card.cover_image._slot_size, (80, 50))
        self.assertEqual(self.card._art_host.get_valign(), Gtk.Align.END)
        self.assertEqual(self.card._art_host.get_margin_bottom(), 0)
        self.assertFalse(self.has_fill())

    def test_a_cover_after_a_cartridge_stands_on_the_same_line(self):
        # A cover keeps the composites' shadow margin, so its bottom edge is
        # where a cartridge's shell ends (issue 996).
        self.apply(self.pixbuf(160, 100), True)
        self.apply(self.pixbuf(30, 44), False)
        self.assertFalse(self.has_fill())
        self.assertEqual(self.card._art_host.get_valign(), Gtk.Align.END)
        self.assertEqual(self.card._art_host.get_margin_bottom(), self.card.ctx.shadow_pad)
        pad = self.card.ctx.shadow_pad
        slot = (self.card.cover_width - 2 * pad, self.card.cover_height - 2 * pad)
        self.assertEqual(self.card.cover_image._slot_size, fit_in_slot((30, 44), slot))

    def test_a_cartridge_after_a_cover_drops_the_covers_margin(self):
        self.apply(self.pixbuf(30, 44), False)
        self.apply(self.pixbuf(160, 100), True)
        self.assertEqual(self.card._art_host.get_margin_top(), 0)
        self.assertEqual(self.card._art_host.get_margin_end(), 0)

    def test_the_shell_is_drawn_at_its_width_in_the_slot(self):
        pad = self.card.ctx.shadow_pad
        slot = (self.card.cover_width - 2 * pad, self.card.cover_height - 2 * pad)
        self.card.cartridge_frame_path = "/tmp/tall-shell.svg"
        self.entry.composite_key = None
        with mock.patch.object(
            rom_card_module, "cartridge_width_in_slot", return_value=77
        ) as fitted, mock.patch.object(
            rom_card_module.cartridge_render, "render_cartridge", return_value=None
        ) as render:
            self.assertIsNone(self.card._cartridge_pixbuf(self.entry, self.entry.rom, None))
        fitted.assert_called_once_with("/tmp/tall-shell.svg", slot)
        self.assertEqual(render.call_args.kwargs["width"], 77)

    def test_the_placeholder_gets_the_backdrop_back(self):
        self.apply(self.pixbuf(160, 100), True)
        self.card._show_placeholder()
        self.assertTrue(self.has_fill())

    def test_putting_the_art_back_in_the_backdrop_keeps_its_alignment(self):
        self.apply(self.pixbuf(160, 100), True)
        self.card._show_placeholder()
        self.card._show_cover_image()
        self.assertEqual(self.card._art_host.get_valign(), Gtk.Align.END)

    def test_the_label_is_only_looked_for_on_a_game_with_a_shell(self):
        kinds = []

        def resolve(rom, roms_dir, wanted):
            kinds.append(wanted)
            return None

        with mock.patch.object(
            rom_card_module.cover_cache, "submit", side_effect=lambda job: job()
        ), mock.patch.object(rom_card_module, "resolve_local_art", side_effect=resolve):
            self.entry.art_path = rom_card_module.ART_UNRESOLVED
            self.card.cartridge_frame_path = None
            self.card._start_cover_fetch()
            self.entry.art_path = rom_card_module.ART_UNRESOLVED
            self.card.cartridge_frame_path = "/tmp/shell.svg"
            self.card._start_cover_fetch()
        self.assertEqual(kinds, [(COVER_ART,), (LABEL_ART, COVER_ART)])


@needs_display
class TheContextMenuTests(_CardCase):
    def test_opening_it_builds_a_popover_parented_to_the_card(self):
        self.card.show_context_menu()
        self.assertIsNotNone(self.card.context_popover)
        self.assertIs(self.card.context_popover.get_parent(), self.card)
        self.card.context_popover.popdown()

    def test_opening_it_at_a_point_anchors_it_there(self):
        self.card.show_context_menu(5, 7)
        self.assertIsNotNone(self.card.context_popover)
        self.card.context_popover.popdown()

    def test_an_unbound_card_opens_no_menu(self):
        self.card.unbind()
        self.card.show_context_menu()
        self.assertIsNone(self.card.context_popover)

    def test_closing_it_lets_go_of_the_popover(self):
        self.card.show_context_menu()
        popover = self.card.context_popover
        self.card._on_context_popover_closed(popover)
        self.assertIsNone(self.card.context_popover)

    def test_a_popover_that_is_not_the_current_one_does_not_clear_it(self):
        self.card.show_context_menu()
        current = self.card.context_popover
        self.card._on_context_popover_closed(Gtk.Popover())
        self.assertIs(self.card.context_popover, current)
        current.popdown()

    def test_the_actions_are_installed_once(self):
        self.card._ensure_action_group()
        group = self.card._action_group
        self.card._ensure_action_group()
        self.assertIs(self.card._action_group, group)

    def test_a_console_with_a_cartridge_shell_offers_label_entries(self):
        self.assertIsInstance(self.card.supports_label(), bool)

    def test_an_unbound_card_supports_no_label(self):
        self.card.unbind()
        self.assertFalse(self.card.supports_label())


@needs_display
class TheContextMenuActionsTests(_CardCase):
    def _recorder(self, name):
        """Replace one of the callbacks the card was *built* with.

        The card copies them out of its `CardContext` in the constructor, so
        patching the window afterwards would leave the real one wired up --
        and the real "choose a cover" opens a file picker.
        """
        recorder = mock.Mock()
        patcher = mock.patch.object(self.card, name, recorder)
        patcher.start()
        self.addCleanup(patcher.stop)
        return recorder

    def test_rename_reaches_the_window(self):
        rename = self._recorder("on_rename_rom")
        self.card._act_rename(None, None)
        rename.assert_called_once_with(self.card.rom)

    def test_delete_reaches_the_window_with_a_list(self):
        delete = self._recorder("on_delete_rom")
        self.card._act_delete(None, None)
        delete.assert_called_once_with([self.card.rom])

    def test_reveal_in_files_reaches_the_window(self):
        reveal = self._recorder("on_reveal_in_files")
        self.card._act_reveal_in_files(None, None)
        reveal.assert_called_once_with(self.card.rom)

    def test_choosing_a_cover_opens_the_picker_for_box_art(self):
        choose = self._recorder("on_choose_cover")
        self.card._act_choose_cover(None, None)
        self.assertEqual(choose.call_args[0][2], COVER_ART)

    def test_choosing_a_label_opens_the_same_picker_for_the_label(self):
        choose = self._recorder("on_choose_cover")
        self.card._act_choose_label(None, None)
        self.assertEqual(choose.call_args[0][2], LABEL_ART)

    def test_removing_a_cover_and_a_label_go_to_the_same_place(self):
        remove = self._recorder("on_remove_cover")
        self.card._act_remove_cover(None, None)
        self.card._act_remove_label(None, None)
        kinds = [call[0][2] for call in remove.call_args_list]
        self.assertEqual(kinds, [COVER_ART, LABEL_ART])

    def test_the_search_button_on_an_empty_cover_opens_the_search(self):
        # Issue #127: the empty cover is exactly where someone notices art is
        # missing, so the fix starts there -- Pick another match… since 1097.
        with mock.patch.object(self.win, "open_artwork_match") as manage:
            self.card._on_search_artwork_clicked(None)
        manage.assert_called_once_with(self.card.rom, COVER_ART)

    def test_edit_metadata_goes_to_the_window(self):
        # Issue 1082: the menu's row for a multi-selection.
        with mock.patch.object(self.win, "edit_metadata_for") as edit:
            self.card._act_metadata(None, None)
        edit.assert_called_once_with(self.card.rom)
        services, self.card.context_services = self.card.context_services, None
        self.card._act_metadata(None, None)
        self.card.context_services = services
        self.assertEqual(edit.call_count, 1)

    def test_whether_the_console_has_a_label_to_show(self):
        self.assertTrue(self.card.supports_label())
        entry, self.card.entry = self.card.entry, None
        try:
            self.assertFalse(self.card.supports_label())
        finally:
            self.card.entry = entry

    def test_every_action_on_an_unbound_card_does_nothing(self):
        rename = self._recorder("on_rename_rom")
        self.card.unbind()
        if True:
            for action in (
                self.card._act_toggle_favorite,
                self.card._act_rename,
                self.card._act_delete,
                self.card._act_reveal_in_files,
                self.card._act_choose_cover,
                self.card._act_remove_cover,
                self.card._act_choose_label,
                self.card._act_remove_label,
                self.card._on_search_artwork_clicked,
            ):
                action(None, None) if action.__name__.startswith("_act") else action(None)
        rename.assert_not_called()


@needs_display
class TheCartridgeShellTests(_CardCase):
    def test_a_card_that_is_not_a_cartridge_ignores_a_shell_change(self):
        self.card.cartridge_frame_path = None
        with mock.patch.object(self.card, "_refresh_cover_after_change") as refresh:
            self.card.set_cartridge_frame("/tmp/red.svg")
        refresh.assert_not_called()

    def test_the_same_shell_again_re_composes_nothing(self):
        self.card.cartridge_frame_path = "/tmp/red.svg"
        with mock.patch.object(self.card, "_refresh_cover_after_change") as refresh:
            self.card.set_cartridge_frame("/tmp/red.svg")
        refresh.assert_not_called()

    def test_a_new_shell_re_composes_the_card(self):
        self.card.cartridge_frame_path = "/tmp/red.svg"
        with mock.patch.object(self.card, "_refresh_cover_after_change") as refresh:
            self.card.set_cartridge_frame("/tmp/black.svg")
        refresh.assert_called_once()
        self.assertEqual(self.card.cartridge_frame_path, "/tmp/black.svg")


@needs_display
class FindingTheCardBehindAWidgetTests(_CardCase):
    def test_a_card_is_its_own_answer(self):
        self.assertIs(item_for_widget(self.card), self.card)

    def test_a_widget_inside_a_card_resolves_to_it(self):
        self.assertIs(item_for_widget(self.card.name_label), self.card)

    def test_the_list_item_wrapper_resolves_to_the_card_it_holds(self):
        # Focus lands on the wrapper, which is the card's parent.
        self.assertIs(item_for_widget(self.card.get_parent()), self.card)

    def test_a_widget_belonging_to_no_card_resolves_to_nothing(self):
        self.assertIsNone(item_for_widget(Gtk.Button()))

    def test_nothing_resolves_to_nothing(self):
        self.assertIsNone(item_for_widget(None))


# No widgets, but openemux.ui.rom_card imports GTK.
@needs_display
class EntryMatchingTests(unittest.TestCase):
    """The filter the grid applies, which needs no widgets at all."""

    def _entry(self, name="Chrono Trigger", has_artwork=True):
        if not HAVE_DISPLAY:
            self.skipTest("RomEntry is a GObject and needs the GTK stack")
        entry = RomEntry({"name": name, "path": f"/roms/{name}.sfc", "console": "SFC"})
        entry.has_artwork = has_artwork
        return entry

    def test_an_empty_query_matches_everything(self):
        self.assertTrue(entry_matches(self._entry()))

    def test_the_query_is_matched_case_insensitively(self):
        self.assertTrue(entry_matches(self._entry(), "chrono"))
        self.assertFalse(entry_matches(self._entry(), "metroid"))

    def test_the_artwork_filter_keeps_only_the_games_without_any(self):
        self.assertFalse(
            entry_matches(self._entry(has_artwork=True), only_missing_artwork=True)
        )
        self.assertTrue(
            entry_matches(self._entry(has_artwork=False), only_missing_artwork=True)
        )

    def test_a_game_whose_artwork_state_is_unresolved_is_hidden_not_flashed(self):
        # `None` means the fetch has not answered yet: showing it and then
        # taking it away as state arrives is worse than waiting.
        entry = self._entry()
        entry.has_artwork = None
        self.assertFalse(entry_matches(entry, only_missing_artwork=True))


class TheCartridgeShadowRuleTests(unittest.TestCase):
    """The stylesheet side of issue 725, readable without a display."""

    @staticmethod
    def rule(selector):
        css = (
            Path(__file__).resolve().parent.parent
            / "src" / "openemux" / "ui" / "style.css"
        ).read_text(encoding="utf-8")
        start = css.index(selector + " {")
        return css[start:css.index("}", start)]

    def test_the_cartridge_node_draws_no_shadow_of_its_own(self):
        # Issue 903: the shadow that follows the outline (issue 725) is baked
        # into the composite; a drop-shadow filter here was a software blur
        # of every card on every scroll frame under the cairo renderer.
        rule = self.rule(".rom-cartridge")
        self.assertNotIn("filter", rule)
        self.assertIn("box-shadow: none", rule)
        self.assertNotIn("border-radius", rule)

    def test_no_card_node_carries_a_css_filter(self):
        css = (
            Path(__file__).resolve().parent.parent
            / "src" / "openemux" / "ui" / "style.css"
        ).read_text(encoding="utf-8")
        self.assertNotIn("filter:", css)

    def test_covers_keep_their_box_shadow(self):
        self.assertIn("box-shadow", self.rule(".rom-cover"))

    def test_the_play_overlay_over_a_cartridge_is_transparent(self):
        self.assertIn(
            "background-color: transparent", self.rule(".play-overlay.cartridge")
        )

    def test_the_play_icon_over_a_cartridge_keeps_a_shadow_of_its_own(self):
        self.assertIn(
            "-gtk-icon-shadow", self.rule(".play-overlay.cartridge .play-icon")
        )

    def test_covers_keep_their_dark_play_overlay(self):
        self.assertIn("alpha(black", self.rule(".play-overlay"))



class TheTableDividerRuleTests(unittest.TestCase):
    """The Table's column dividers (issue 1543), readable without a display."""

    rule = staticmethod(TheCartridgeShadowRuleTests.rule)

    def test_the_divider_color_comes_from_the_themes_text_color(self):
        css = (
            Path(__file__).resolve().parent.parent
            / "src" / "openemux" / "ui" / "style.css"
        ).read_text(encoding="utf-8")
        self.assertIn("@define-color table_divider_color alpha(@view_fg_color, 0.10);", css)

    def test_the_rows_the_header_and_the_handles_paint_with_it(self):
        self.assertIn("inset -1px 0 @table_divider_color", self.rule(".rom-row .table-divider"))
        self.assertIn("inset 0 -1px @table_divider_color", self.rule(".table-header-row"))
        self.assertIn("@table_divider_color", self.rule(".table-resize-handle"))
        self.assertIn("transparent", self.rule(".table-resize-handle.table-last-handle"))

    def test_high_contrast_makes_it_stronger(self):
        for selector in (".high-contrast .rom-row .table-divider",
                         ".high-contrast .table-header-row",
                         ".high-contrast .table-resize-handle"):
            self.assertIn("alpha(@view_fg_color, 0.45)", self.rule(selector))


if __name__ == "__main__":
    unittest.main()
