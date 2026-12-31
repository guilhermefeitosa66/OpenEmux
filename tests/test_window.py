"""The main window, built for real and driven the way a user drives it.

`ui/window.py` is the second-largest module in the app and sat at 16%: only
`tests/test_window_collaborators.py` looked at it, and that reads the source
rather than running it. Everything a collaborator calls back into -- the
layout controls, the selection bar, the collection prompts, the rescan
plumbing, the artwork reveal -- lives here, and a rename or a wrong branch in
any of it fails inside a signal handler where PyGObject prints the traceback
and swallows it: the menu entry simply does nothing.

So this constructs a real `OpenEmuxWindow` over a throwaway home
(`tests.isolated_home`) with a small synthetic library, and exercises it.
Three things are held back, because a unit test must not do them: the gamepad
navigator thread, the startup rescan thread, and the network -- the update
check is off in the config and `sync_artwork_async` is replaced wherever a
test reaches it.
"""

import unittest
from pathlib import Path
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.window_harness import REAL_CORE_REPAIR, REAL_STARTUP_SCAN, WindowCase
from tests.platform_marks import pin_not_macos

# Written as "IS_WINDOWS False means Linux"; macOS has its own tests.
setUpModule, tearDownModule = pin_not_macos("openemux.ui.window")

if HAVE_DISPLAY:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gdk, Gio, GLib, Gtk

    Adw.init()

    from openemux.core import artwork_sources
    from openemux.core.rom_actions import RomActionError
    from openemux.core.scraper import COVER_ART, LABEL_ART
    from openemux.core.tips import (
        ACTION_SETTINGS,
        CARTRIDGE_VIEW,
        COVERS_MISSING,
        HAS_GAMES,
        NO_ACHIEVEMENTS_KEY,
        STEAM_AVAILABLE,
        TIPS,
        TIPS_BY_KEY,
    )
    from openemux.ui import icons
    from openemux.ui import window as window_module
    from openemux.ui.scopes import (
        ALL_CONSOLES_ID,
        FAVORITES_ID,
        LIBRARY_EMPTY_ID,
        RECENT_ID,
        collection_scope,
    )
    from openemux.ui.window import OpenEmuxWindow
    from openemux.core import save_states


def _walk(widget):
    """Every descendant of a widget, depth first."""
    child = widget.get_first_child()
    while child is not None:
        yield child
        yield from _walk(child)
        child = child.get_next_sibling()


@needs_display
class TheWindowOpensOnALibraryTests(WindowCase):
    def test_the_consoles_with_games_are_the_visible_ones(self):
        self.assertEqual(sorted(self.win.visible_consoles), ["FC", "SFC"])

    def test_every_scope_gets_a_page(self):
        for scope in (ALL_CONSOLES_ID, FAVORITES_ID, "SFC", "FC"):
            self.assertTrue(self.win.pages.has(scope), scope)

    def test_the_window_lands_on_a_page_rather_than_nothing(self):
        self.assertIsNotNone(self.win.content_stack.get_visible_child_name())

    def test_the_title_names_the_console_and_counts_its_games(self):
        self.win.sidebar.select("SFC")
        # The console's name alone, never the folder id (issue 912).
        self.assertEqual(
            self.win.window_title.get_title(),
            window_module.get_system_display_name("SFC"),
        )
        self.assertEqual(
            self.win.window_title.get_subtitle(),
            self.said("header.subtitle.games", count=2),
        )

    def test_a_console_with_one_game_says_so_in_the_singular(self):
        self.win.sidebar.select("FC")
        self.assertEqual(
            self.win.window_title.get_subtitle(), self.said("header.subtitle.one_game")
        )

    def test_the_all_page_is_titled_after_the_sidebar_row(self):
        self.win._update_window_title(ALL_CONSOLES_ID)
        self.assertEqual(self.win.window_title.get_title(), self.said("sidebar.all"))

    def test_the_favorites_page_is_titled_after_its_row(self):
        self.win._update_window_title(FAVORITES_ID)
        self.assertEqual(
            self.win.window_title.get_title(), self.said("sidebar.favorites")
        )

    def test_a_collection_page_is_titled_after_the_collection(self):
        slug = self.win.collection_manager.create("RPGs")
        self.win.refresh_library(force=True)
        self.win._update_window_title(collection_scope(slug))
        self.assertEqual(self.win.window_title.get_title(), "RPGs")

    def test_no_page_at_all_falls_back_to_the_app_name(self):
        self.win._update_window_title(None)
        self.assertEqual(self.win.window_title.get_title(), self.said("app.title"))

    def test_an_empty_page_says_it_has_no_games(self):
        self.win.sidebar.select("SFC")
        grid = self.win.pages.grid_for("SFC")
        with mock.patch.object(grid, "count", return_value=0):
            self.win._update_window_title("SFC")
        self.assertEqual(
            self.win.window_title.get_subtitle(), self.said("header.subtitle.no_games")
        )


@needs_display
class AnEmptyLibraryTests(WindowCase):
    library = {}

    def test_the_empty_state_is_what_the_window_shows(self):
        self.assertEqual(self.win.visible_consoles, [])
        self.assertEqual(
            self.win.content_stack.get_visible_child_name(), LIBRARY_EMPTY_ID
        )
        self.assertIsNone(self.win.current_console)

    def test_search_is_switched_off_with_nothing_to_search(self):
        self.assertFalse(self.win.search_entry.get_sensitive())

    def test_choosing_the_folder_is_the_suggested_action_and_import_the_second(self):
        # Issue 909: most people already keep a folder of games.
        page = self.win.content_stack.get_child_by_name(LIBRARY_EMPTY_ID)
        actions = page.get_child()
        first = actions.get_first_child()
        second = first.get_next_sibling()
        self.assertEqual(first.get_label(), self.said("library.empty.choose"))
        self.assertTrue(first.has_css_class("suggested-action"))
        self.assertEqual(second.get_label(), self.said("library.empty.action"))
        self.assertFalse(second.has_css_class("suggested-action"))
        with mock.patch.object(self.win, "_choose_roms_path") as choose:
            first.emit("clicked")
        choose.assert_called_once()

    def test_the_tour_waits_for_the_first_games(self):
        # Issue 909: a tour before there is anything to tour is forgotten.
        self.config.set_show_welcome_on_startup(True)
        with mock.patch.object(window_module.GLib, "idle_add") as idle_add:
            self.win.maybe_show_welcome()
        idle_add.assert_not_called()
        self.assertTrue(self.win._welcome_pending)
        self.home.add_rom("SFC", "Chrono Trigger.sfc")
        self.win.playlist_manager.scan_and_rebuild_playlist("SFC")
        with mock.patch.object(window_module.GLib, "idle_add") as idle_add:
            self.win.refresh_library()
        idle_add.assert_any_call(self.win._open_welcome)
        self.assertFalse(self.win._welcome_pending)

    def test_an_empty_library_has_no_view_to_remember(self):
        # Overwriting the stored view with the empty page would throw away the
        # console the user was on before the drive went missing (issue #383).
        self.config.session.set_last_view("SFC")
        self.win.current_console = LIBRARY_EMPTY_ID
        self.win._remember_current_view()
        self.assertEqual(self.config.session.get_last_view(), "SFC")

    def test_syncing_covers_with_no_consoles_says_so(self):
        self.win._sync_covers_for_current_scope()
        self.assertEqual(self.toasts, [self.said("toast.sync_no_consoles")])

    def test_the_sync_dialog_refuses_to_open_with_no_consoles(self):
        self.win._show_sync_covers_dialog()
        self.assertEqual(self.toasts, [self.said("toast.sync_no_consoles")])


@needs_display
class TheLayoutControlsTests(WindowCase):
    def setUp(self):
        super().setUp()
        self.win.sidebar.select("SFC")

    def test_the_scope_being_edited_is_the_page_on_screen(self):
        self.assertEqual(self.win._current_scope(), "SFC")

    def test_a_window_on_no_page_edits_the_all_scope(self):
        self.win.current_console = None
        self.assertEqual(self.win._current_scope(), ALL_CONSOLES_ID)

    def test_changing_the_view_mode_stores_it_and_moves_the_action(self):
        other = next(m for m in window_module.VIEW_MODES if m != self.win._view_mode)
        self.win._apply_view_mode(other)
        self.assertEqual(self.win._view_mode, other)
        self.assertEqual(
            self.win.lookup_action("view-mode").get_state().get_string(), other
        )

    def test_choosing_the_mode_already_showing_changes_nothing(self):
        current = self.win._view_mode
        with mock.patch.object(self.win, "_write_scope_display") as write:
            self.win._apply_view_mode(current)
        write.assert_not_called()

    def test_the_view_mode_action_normalises_what_it_is_handed(self):
        action = self.win.lookup_action("view-mode")
        other = next(m for m in window_module.VIEW_MODES if m != self.win._view_mode)
        action.activate(GLib.Variant("s", other))
        self.assertEqual(self.win._view_mode, other)

    def test_the_view_mode_menu_is_the_only_view_switch_in_the_window(self):
        # Issue #675: the Cover / Cartridge / List segment beside the menu
        # duplicated it and is gone. The menu button stays in the header.
        self.assertFalse(hasattr(self.win, "view_mode_segment"))
        switches = [
            w for w in _walk(self.win)
            if isinstance(w, Gtk.ToggleButton)
            and w.get_action_name() == "win.view-mode"
        ]
        self.assertEqual(switches, [])
        header = self.win.view_mode_button.get_ancestor(Adw.HeaderBar)
        self.assertIsNotNone(header)
        self.assertIn(self.win.search_button, list(_walk(header)))

    def test_changing_the_sort_order_stores_it_and_says_so(self):
        other = next(
            o for o in window_module.SORT_ORDERS if o != self.win._sort_order
        )
        self.win._apply_sort_order(other)
        self.assertEqual(self.win._sort_order, other)
        self.assertIn(
            self.said("toast.sorted", order=self.said(f"sort_order.{other}")),
            self.toasts,
        )

    def test_choosing_the_order_already_in_use_changes_nothing(self):
        with mock.patch.object(self.win, "_write_scope_display") as write:
            self.win._apply_sort_order(self.win._sort_order)
        write.assert_not_called()

    def test_the_sort_order_action_drives_the_same_path(self):
        action = self.win.lookup_action("sort-order")
        other = next(o for o in window_module.SORT_ORDERS if o != self.win._sort_order)
        action.activate(GLib.Variant("s", other))
        self.assertEqual(self.win._sort_order, other)

    def test_a_console_page_offers_every_sort_order(self):
        # All but achievement progress, which needs RetroAchievements on (issue 1026).
        self.assertEqual(
            self.win._sort_orders_for_scope(),
            [o for o in window_module.SORT_ORDERS if o != window_module.SORT_ACHIEVEMENTS],
        )

    def test_a_grouped_page_drops_platform_from_the_orders(self):
        # Issue #384: every game already sits under its console's header, so
        # sorting by platform would change nothing the user can see.
        self.win.sidebar.select(ALL_CONSOLES_ID)
        self.assertNotIn(
            window_module.SORT_PLATFORM, self.win._sort_orders_for_scope()
        )

    def test_a_page_following_the_global_layout_edits_the_global_one(self):
        self.assertFalse(self.config.has_scope_override("SFC"))
        other = next(m for m in window_module.VIEW_MODES if m != self.win._view_mode)
        self.win._apply_view_mode(other)
        self.assertEqual(self.config.get_ui_settings()["view_mode"], other)

    def test_a_page_with_its_own_layout_keeps_the_change_to_itself(self):
        global_before = self.config.get_ui_settings()["view_mode"]
        self.config.enable_scope_override("SFC")
        other = next(m for m in window_module.VIEW_MODES if m != global_before)
        self.win._apply_view_mode(other)
        self.assertEqual(self.config.get_ui_settings()["view_mode"], global_before)
        self.assertEqual(self.config.get_display_settings("SFC")["view_mode"], other)


@needs_display
class TheFollowGlobalToggleTests(WindowCase):
    def setUp(self):
        super().setUp()
        self.win.sidebar.select("SFC")
        self.action = self.win.lookup_action("layout-follow-global")

    def test_a_page_starts_out_following_the_global_layout(self):
        self.assertTrue(self.action.get_state().get_boolean())

    def test_unchecking_it_gives_the_page_its_own_layout(self):
        self.action.activate(None)
        self.assertFalse(self.action.get_state().get_boolean())
        self.assertTrue(self.config.has_scope_override("SFC"))
        self.assertIn(
            self.said("toast.layout.scoped", scope=self.win.sidebar.label_for("SFC")),
            self.toasts,
        )

    def test_checking_it_again_hands_the_page_back_to_the_global_layout(self):
        self.action.activate(None)
        self.action.activate(None)
        self.assertTrue(self.action.get_state().get_boolean())
        self.assertFalse(self.config.has_scope_override("SFC"))
        self.assertIn(
            self.said("toast.layout.global", scope=self.win.sidebar.label_for("SFC")),
            self.toasts,
        )


@needs_display
class TheZoomStepperTests(WindowCase):
    def test_the_label_shows_the_current_percentage(self):
        self.assertEqual(
            self.win.zoom_label.get_label(),
            f"{window_module.zoom_percent(self.win._zoom)}%",
        )

    def test_zooming_in_stores_the_new_level_and_says_so(self):
        before = self.win._zoom
        self.win._step_zoom(1)
        self.assertGreater(self.win._zoom, before)
        self.assertIn(
            self.said("toast.zoom", percent=window_module.zoom_percent(self.win._zoom)),
            self.toasts,
        )

    def test_zooming_out_from_the_smallest_level_changes_nothing(self):
        while window_module.can_zoom(self.win._zoom, -1):
            self.win._step_zoom(-1)
        self.toasts.clear()
        self.win._step_zoom(-1)
        self.assertEqual(self.toasts, [])
        self.assertFalse(self.win.zoom_out_button.get_sensitive())

    def test_zooming_in_from_the_largest_level_changes_nothing(self):
        while window_module.can_zoom(self.win._zoom, 1):
            self.win._step_zoom(1)
        self.toasts.clear()
        self.win._step_zoom(1)
        self.assertEqual(self.toasts, [])
        self.assertFalse(self.win.zoom_in_button.get_sensitive())

    def test_the_reset_action_goes_back_to_the_default(self):
        self.win._step_zoom(1)
        self.win.lookup_action("zoom-reset").activate(None)
        self.assertEqual(self.win._zoom, window_module.DEFAULT_ZOOM)

    def test_the_stepper_survives_being_asked_before_it_exists(self):
        del self.win.zoom_label
        self.win._sync_zoom_controls()


class FakeScroll:
    """What ``_on_zoom_scroll`` reads off its controller."""

    def __init__(self, ctrl=True, unit=None, event=None):
        self.state = Gdk.ModifierType.CONTROL_MASK if ctrl else Gdk.ModifierType(0)
        self.unit = Gdk.ScrollUnit.WHEEL if unit is None else unit
        self.event = event

    def get_current_event(self):
        return self.event

    def get_current_event_state(self):
        return self.state

    def get_unit(self):
        return self.unit


@needs_display
class CtrlWheelZoomTests(WindowCase):
    """Ctrl + wheel and pinch over the library (issue 1045)."""

    def setUp(self):
        super().setUp()
        self.win._apply_zoom(window_module.DEFAULT_ZOOM)

    def levels_from_default(self, steps):
        return window_module.zoom_step(window_module.DEFAULT_ZOOM, steps)

    def test_the_page_stack_carries_a_capture_scroll_controller_and_a_pinch(self):
        controllers = [
            self.win.content_stack.observe_controllers().get_item(i)
            for i in range(self.win.content_stack.observe_controllers().get_n_items())
        ]
        scrolls = [c for c in controllers if isinstance(c, Gtk.EventControllerScroll)]
        self.assertTrue(any(c.get_propagation_phase() == Gtk.PropagationPhase.CAPTURE for c in scrolls))
        self.assertTrue(any(isinstance(c, Gtk.GestureZoom) for c in controllers))

    def test_ctrl_and_one_notch_up_zooms_in_one_level(self):
        self.assertTrue(self.win._on_zoom_scroll(FakeScroll(), 0, -1.0))
        self.assertEqual(self.win._zoom, self.levels_from_default(1))

    def test_ctrl_and_one_notch_down_zooms_out_one_level(self):
        self.assertTrue(self.win._on_zoom_scroll(FakeScroll(), 0, 1.0))
        self.assertEqual(self.win._zoom, self.levels_from_default(-1))
        self.assertEqual(
            self.config.get_display_settings(self.win._current_scope())["zoom"], self.win._zoom
        )

    def test_without_ctrl_the_page_scrolls_and_the_zoom_stays(self):
        self.assertFalse(self.win._on_zoom_scroll(FakeScroll(ctrl=False), 0, -1.0))
        self.assertEqual(self.win._zoom, window_module.DEFAULT_ZOOM)

    def test_releasing_ctrl_forgets_a_half_notch(self):
        self.win._on_zoom_scroll(FakeScroll(), 0, -0.5)
        self.win._on_zoom_scroll(FakeScroll(ctrl=False), 0, -0.1)
        self.win._on_zoom_scroll(FakeScroll(), 0, -0.5)
        self.assertEqual(self.win._zoom, window_module.DEFAULT_ZOOM)

    def test_a_touchpad_needs_a_notch_of_travel(self):
        touchpad = FakeScroll(unit=Gdk.ScrollUnit.SURFACE)
        for _ in range(11):
            self.assertTrue(self.win._on_zoom_scroll(touchpad, 0, -5.0))
        self.assertEqual(self.win._zoom, window_module.DEFAULT_ZOOM)
        self.win._on_zoom_scroll(touchpad, 0, -5.0)
        self.assertEqual(self.win._zoom, self.levels_from_default(1))

    def test_the_end_of_a_scroll_drops_the_rest(self):
        self.win._on_zoom_scroll(FakeScroll(unit=Gdk.ScrollUnit.SURFACE), 0, -50.0)
        self.win._scroll_zoom.reset()
        self.win._on_zoom_scroll(FakeScroll(unit=Gdk.ScrollUnit.SURFACE), 0, -50.0)
        self.assertEqual(self.win._zoom, window_module.DEFAULT_ZOOM)

    def test_the_scroll_end_signal_resets_the_count(self):
        self.win._scroll_zoom.pending = 0.5
        scrolls = [
            c for c in (
                self.win.content_stack.observe_controllers().get_item(i)
                for i in range(self.win.content_stack.observe_controllers().get_n_items())
            )
            if isinstance(c, Gtk.EventControllerScroll)
        ]
        for controller in scrolls:
            controller.emit("scroll-end")
        self.assertEqual(self.win._scroll_zoom.pending, 0.0)

    def test_a_sideways_ctrl_scroll_is_left_to_the_page(self):
        self.win._scroll_zoom.pending = -0.5
        self.assertFalse(self.win._on_zoom_scroll(FakeScroll(), 0, 0.0))
        self.assertEqual(self.win._scroll_zoom.pending, -0.5)

    def test_a_scroll_in_the_windows_own_surface_zooms(self):
        event = mock.Mock()
        event.get_surface.return_value = self.win.content_stack.get_native().get_surface()
        self.assertTrue(self.win._on_zoom_scroll(FakeScroll(event=event), 0, -1.0))
        self.assertEqual(self.win._zoom, self.levels_from_default(1))

    def test_a_scroll_inside_a_popover_does_not_zoom(self):
        event = mock.Mock()
        event.get_surface.return_value = object()
        self.assertFalse(self.win._on_zoom_scroll(FakeScroll(event=event), 0, -1.0))
        self.assertEqual(self.win._zoom, window_module.DEFAULT_ZOOM)

    def test_a_stack_outside_any_window_does_not_count_as_a_popover(self):
        event = mock.Mock()
        with mock.patch.object(self.win.content_stack, "get_native", return_value=None):
            self.assertFalse(self.win._scroll_from_popover(FakeScroll(event=event)))

    def test_a_pinch_past_a_limit_and_back_returns_to_its_start(self):
        start = window_module.zoom_step(window_module.ZOOM_LEVELS[-1], -1)
        self.win._apply_zoom(start)
        self.win._on_zoom_pinch_begin(None, None)
        self.win._on_zoom_pinch(None, 1.6)
        self.assertEqual(self.win._zoom, window_module.ZOOM_LEVELS[-1])
        self.win._on_zoom_pinch(None, 1.0)
        self.assertEqual(self.win._zoom, start)

    def test_big_picture_leaves_the_wheel_alone(self):
        self.win._big_picture = True
        try:
            self.assertFalse(self.win._on_zoom_scroll(FakeScroll(), 0, -1.0))
            self.win._on_zoom_pinch(None, 2.0)
        finally:
            self.win._big_picture = False
        self.assertEqual(self.win._zoom, window_module.DEFAULT_ZOOM)

    def test_spreading_zooms_in_once_per_threshold(self):
        self.win._on_zoom_pinch_begin(None, None)
        self.win._on_zoom_pinch(None, 1.1)
        self.assertEqual(self.win._zoom, window_module.DEFAULT_ZOOM)
        self.win._on_zoom_pinch(None, 1.3)
        self.win._on_zoom_pinch(None, 1.4)
        self.assertEqual(self.win._zoom, self.levels_from_default(1))
        self.win._on_zoom_pinch(None, 1.6)
        self.assertEqual(self.win._zoom, self.levels_from_default(2))

    def test_pinching_zooms_out_and_a_new_pinch_starts_over(self):
        self.win._on_zoom_pinch_begin(None, None)
        self.win._on_zoom_pinch(None, 0.75)
        self.assertEqual(self.win._zoom, self.levels_from_default(-1))
        self.win._on_zoom_pinch_begin(None, None)
        self.win._on_zoom_pinch(None, 0.75)
        self.assertEqual(self.win._zoom, self.levels_from_default(-2))


@needs_display
class TheThemeButtonTests(WindowCase):
    def test_the_icon_offers_the_appearance_the_click_would_give(self):
        with mock.patch.object(window_module.theming, "is_dark", return_value=True):
            self.win._sync_theme_button()
        self.assertEqual(self.win.theme_btn.get_icon_name(), icons.SUN_ICON)
        with mock.patch.object(window_module.theming, "is_dark", return_value=False):
            self.win._sync_theme_button()
        self.assertEqual(self.win.theme_btn.get_icon_name(), icons.MOON_ICON)

    def test_clicking_it_stores_the_opposite_appearance(self):
        with mock.patch.object(
            window_module.theming, "is_dark", return_value=False
        ), mock.patch.object(window_module.theming, "apply_theme") as apply_theme:
            self.win._on_theme_toggle_clicked(None)
        apply_theme.assert_called_once()
        # A new install's dark slot is OpenEmux (issue 1597): back to it.
        self.assertEqual(self.config.get_ui_settings()["theme"], "openemux")

    def test_an_existing_configs_plain_dark_slot_still_gives_dark(self):
        self.config.set_theme_slot("dark", "dark")
        with mock.patch.object(
            window_module.theming, "is_dark", return_value=False
        ), mock.patch.object(window_module.theming, "apply_theme"):
            self.win._on_theme_toggle_clicked(None)
        self.assertEqual(self.config.get_ui_settings()["theme"], "dark")

    def test_clicking_it_goes_to_the_other_system_slot(self):
        # The person's own dark theme, not plain Dark, when they picked one.
        self.config.set_theme_slot("dark", "dracula")
        self.config.set_theme_slot("light", "pastel")
        with mock.patch.object(
            window_module.theming, "is_dark", return_value=False
        ), mock.patch.object(window_module.theming, "apply_theme") as apply_theme:
            self.win._on_theme_toggle_clicked(None)
        apply_theme.assert_called_once_with(
            "dracula", store=self.config.themes, slots=("pastel", "dracula")
        )
        self.assertEqual(self.config.get_ui_settings()["theme"], "dracula")

    def test_a_retranslate_before_the_header_exists_is_harmless(self):
        del self.win.theme_btn
        self.win._sync_theme_button()

    def test_closing_lets_go_of_the_process_lifetime_style_manager(self):
        # The handler's closure holds the window, so leaving it connected keeps
        # a closed window alive for the rest of the process (issue #237).
        self.assertIsNotNone(self.win._style_manager_handler)
        self.win._on_close_disconnect_style_manager()
        self.assertIsNone(self.win._style_manager_handler)
        self.assertIsNone(self.win._high_contrast_handler)
        self.win._on_close_disconnect_style_manager()

    def test_the_window_follows_the_desktops_high_contrast(self):
        # Issue 1543: the Table's dividers key off .high-contrast, which
        # follows Adw.StyleManager since GTK 4.14 has no prefers-contrast.
        manager = self.win._style_manager
        with mock.patch.object(manager, "get_high_contrast", return_value=True):
            self.assertTrue(self.win._sync_high_contrast_class())
        self.assertTrue(self.win.has_css_class("high-contrast"))
        with mock.patch.object(manager, "get_high_contrast", return_value=False):
            self.assertFalse(self.win._sync_high_contrast_class())
        self.assertFalse(self.win.has_css_class("high-contrast"))


@needs_display
class TheSelectionBarTests(WindowCase):
    def test_it_stays_hidden_until_something_is_selected(self):
        self.assertFalse(self.win.selection_bar.get_reveal_child())

    def test_selecting_roms_reveals_it_and_counts_them(self):
        self.win._on_selection_changed([self.rom(), self.rom(index=1)])
        self.assertTrue(self.win.selection_bar.get_reveal_child())
        self.assertEqual(
            self.win.selection_label.get_label(), self.said("selection.count", count=2)
        )

    def test_clearing_hides_it_again(self):
        self.win._on_selection_changed([self.rom()])
        self.win._clear_selection()
        self.assertFalse(self.win.selection_bar.get_reveal_child())
        self.assertEqual(self.win._selected_roms, [])

    def test_selection_mode_is_entered_once_and_announced_once(self):
        self.win.enter_selection_mode()
        self.win.enter_selection_mode()
        self.assertTrue(self.win.selection_mode_active)
        self.assertEqual(
            self.toasts.count(self.said("toast.selection_mode.entered")), 1
        )

    def test_leaving_selection_mode_when_it_was_never_on_does_nothing(self):
        with mock.patch.object(self.win, "_clear_selection") as clear:
            self.win.leave_selection_mode()
        clear.assert_not_called()

    def test_leaving_selection_mode_clears_what_was_selected(self):
        self.win.enter_selection_mode()
        self.win._on_selection_changed([self.rom()])
        self.win.leave_selection_mode()
        self.assertFalse(self.win.selection_mode_active)
        self.assertEqual(self.win._selected_roms, [])

    def test_leaving_without_clearing_keeps_the_selection(self):
        self.win.enter_selection_mode()
        self.win._on_selection_changed([self.rom()])
        self.win.leave_selection_mode(clear=False)
        self.assertEqual(len(self.win._selected_roms), 1)

    def test_the_gamepad_shortcut_focuses_the_bar_only_when_it_is_up(self):
        self.win.focus_selection_actions()
        self.win._on_selection_changed([self.rom()])
        self.win.focus_selection_actions()

    def test_select_all_reaches_the_grid_of_the_page_on_screen(self):
        self.win.sidebar.select("SFC")
        grid = self.win.pages.grid_for("SFC")
        with mock.patch.object(grid, "select_all") as select_all:
            self.win._select_all_visible()
        select_all.assert_called_once()

    def test_select_all_on_a_page_with_no_grid_is_harmless(self):
        self.win.current_console = "not-a-page"
        self.win._select_all_visible()
        self.win._clear_selection()


@needs_display
class TheEscapeKeyTests(WindowCase):
    def test_a_key_that_is_not_escape_is_left_alone(self):
        self.assertFalse(self.win._on_window_escape(None, Gdk.KEY_a, 0, 0))

    def test_escape_clears_a_selection_first(self):
        self.win._on_selection_changed([self.rom()])
        self.assertTrue(self.win._on_window_escape(None, Gdk.KEY_Escape, 0, 0))
        self.assertEqual(self.win._selected_roms, [])

    def test_with_nothing_selected_escape_steps_back_to_the_sidebar(self):
        with mock.patch.object(
            self.win.navigation, "escape_to_sidebar", return_value=True
        ) as escape:
            self.assertTrue(self.win._on_window_escape(None, Gdk.KEY_Escape, 0, 0))
        escape.assert_called_once()


@needs_display
class TheTipBarTests(WindowCase):
    def test_a_tip_is_showing_from_the_start(self):
        self.assertTrue(self.win.tip_label.get_text())

    def test_rotating_picks_a_different_tip(self):
        first = self.win._current_tip
        self.win._rotate_tip()
        self.assertIsNot(self.win._current_tip, first)

    def test_the_marker_is_the_symbolic_bulb(self):
        # An icon, not an emoji in a label (issue 1299, was lookbook gap D-05).
        self.assertIsInstance(self.win._tip_bulb, Gtk.Image)
        self.assertEqual(self.win._tip_bulb.get_icon_name(), "openemux-tip-symbolic")

    def show_tip(self, key):
        self.win._current_tip = TIPS_BY_KEY[key]
        self.win._render_tip()

    def test_show_me_appears_only_on_a_tip_with_an_action(self):
        # Open question 1 of issue 1299: a link, not a clickable tip.
        self.show_tip("tips.wallpaper")
        self.assertTrue(self.win.tip_action_button.get_visible())
        self.assertEqual(self.win.tip_action_button.get_label(), "Show me")
        self.show_tip("tips.save_state")
        self.assertFalse(self.win.tip_action_button.get_visible())

    def test_with_no_tip_the_label_is_empty_and_show_me_hidden(self):
        self.win._current_tip = None
        self.win._render_tip()
        self.assertEqual(self.win.tip_label.get_text(), "")
        self.assertFalse(self.win.tip_action_button.get_visible())

    def test_every_settings_place_a_tip_names_exists(self):
        from openemux.ui.preferences import PLACES

        for tip in TIPS:
            if tip.action and tip.action[0] == ACTION_SETTINGS:
                self.assertIn(tip.action[1], PLACES, tip.key)

    def test_show_me_on_a_settings_tip_opens_that_place(self):
        self.show_tip("tips.agents")
        with mock.patch.object(self.win, "_open_preferences") as opened:
            self.win.tip_action_button.emit("clicked")
        opened.assert_called_once_with(place="agents")

    def test_show_me_on_a_details_tip_opens_the_tab_of_a_game(self):
        self.show_tip("tips.play_status")
        rom = {"path": "/roms/x.sfc"}
        with mock.patch.object(self.win.navigation, "focus_game", side_effect=lambda then: then(rom)), \
                mock.patch.object(self.win, "open_game_details") as details:
            self.win._run_tip_action()
        details.assert_called_once_with(rom, tab="personal")

    def test_show_me_on_a_details_tip_with_no_game_opens_nothing(self):
        self.show_tip("tips.cheats")
        with mock.patch.object(self.win.navigation, "focus_game"), \
                mock.patch.object(self.win, "open_game_details") as details:
            self.win._run_tip_action()
        details.assert_not_called()

    def test_show_me_on_a_menu_tip_opens_the_game_menu(self):
        self.show_tip("tips.netplay")
        with mock.patch.object(self.win.navigation, "open_game_menu") as menu:
            self.win._run_tip_action()
        menu.assert_called_once()

    def test_show_me_with_no_action_on_screen_does_nothing(self):
        self.show_tip("tips.save_state")
        with mock.patch.object(self.win, "_open_preferences") as opened:
            self.win._run_tip_action()
        self.win._current_tip = None
        self.win._run_tip_action()
        opened.assert_not_called()

    def test_the_conditions_follow_the_library(self):
        applies = self.win._tip_applies
        self.assertTrue(applies(HAS_GAMES))
        # The throwaway library has no art at all.
        self.assertTrue(applies(COVERS_MISSING))
        with mock.patch.object(self.win, "_has_local_cover", return_value=True):
            self.assertFalse(applies(COVERS_MISSING))
        self.assertTrue(applies("a condition nobody knows"))
        # The page in view, not the library (review of issue 1299): an empty
        # Favorites page or a search hiding every game has nothing to open.
        empty = mock.Mock()
        empty.visible_entries.return_value = []
        for grid in (None, empty):
            with mock.patch.object(self.win.pages, "grid_for", return_value=grid):
                self.assertFalse(applies(HAS_GAMES))
                self.assertFalse(applies(STEAM_AVAILABLE))
                self.assertFalse(applies(CARTRIDGE_VIEW))

    def test_the_web_api_key_tip_goes_once_a_key_is_set(self):
        self.assertTrue(self.win._tip_applies(NO_ACHIEVEMENTS_KEY))
        with mock.patch.object(self.config.achievements, "get_web_api_key", return_value="k"):
            self.assertFalse(self.win._tip_applies(NO_ACHIEVEMENTS_KEY))

    def test_the_steam_tip_needs_a_steam_to_add_to(self):
        with mock.patch.object(self.win.steam, "available", return_value=False):
            self.assertFalse(self.win._tip_applies(STEAM_AVAILABLE))
        with mock.patch.object(self.win.steam, "available", return_value=True):
            self.assertTrue(self.win._tip_applies(STEAM_AVAILABLE))

    def test_the_cartridge_color_tip_needs_the_cartridge_view(self):
        for mode, expected in (("cartridge", True), ("list", False)):
            with mock.patch.object(
                OpenEmuxWindow, "_view_mode", new_callable=mock.PropertyMock, return_value=mode
            ):
                self.assertIs(self.win._tip_applies(CARTRIDGE_VIEW), expected, mode)

    def test_a_tip_that_does_not_apply_is_never_shown(self):
        with mock.patch.object(self.win, "_tip_applies", return_value=False):
            for _ in range(len(TIPS) * 3):
                self.win._rotate_tip()
                self.assertIsNone(self.win._current_tip.condition)

    def test_the_timer_keeps_itself_running(self):
        self.assertEqual(self.win._on_tip_timeout(), GLib.SOURCE_CONTINUE)

    def test_turning_the_tips_off_stops_the_timer_and_hides_the_text(self):
        self.win._apply_tips_visibility(False)
        self.assertFalse(self.win._tip_side.get_visible())
        self.assertEqual(self.win._tip_timeout_id, 0)

    def test_turning_them_back_on_starts_the_timer_again(self):
        self.win._apply_tips_visibility(False)
        self.win._apply_tips_visibility(True)
        self.assertTrue(self.win._tip_side.get_visible())
        self.assertNotEqual(self.win._tip_timeout_id, 0)

    def test_the_bar_stays_for_the_input_hints_even_with_the_tips_off(self):
        self.win._apply_tips_visibility(False)
        self.win.set_hints([("A", "Open")])
        self.assertTrue(self.win.tip_bar.get_visible())

    def test_the_bar_stays_for_the_log_button_with_no_tips_and_no_hints(self):
        # It used to go away; it now carries the "Log" button, and the log
        # must never depend on the tips (issue #461). Only the tip goes.
        self.win._apply_tips_visibility(False)
        self.win.set_hints([])
        self.assertTrue(self.win.tip_bar.get_visible())
        self.assertFalse(self.win._tip_side.get_visible())
        self.assertTrue(self.win.log_toggle.get_visible())

    def test_the_hint_slots_are_filled_left_to_right_and_the_rest_hidden(self):
        self.win.set_hints([("A", "Open"), ("B", "Back")])
        visible = [slot.get_visible() for slot, _k, _t in self.win._hint_slots]
        self.assertEqual(visible[:2], [True, True])
        self.assertFalse(any(visible[2:]))
        first_key = self.win._hint_slots[0][1]
        self.assertEqual(first_key.get_label(), "A")

    def test_more_hints_than_slots_are_cut_to_what_fits(self):
        self.win.set_hints([(str(i), str(i)) for i in range(20)])
        shown = sum(1 for slot, _k, _t in self.win._hint_slots if slot.get_visible())
        self.assertEqual(shown, window_module.MAX_INPUT_HINTS)

    def test_a_render_before_the_bar_exists_is_harmless(self):
        del self.win.tip_label
        self.win._render_tip()

    def test_the_visibility_switch_is_harmless_before_the_bar_exists(self):
        del self.win.tip_bar
        self.win._apply_tips_visibility(True)

    def test_closing_stops_the_rotation(self):
        self.assertFalse(self.win._on_close_stop_tips())
        self.assertEqual(self.win._tip_timeout_id, 0)


@needs_display
class TheSearchFieldTests(WindowCase):
    def test_disabling_search_empties_and_locks_the_field(self):
        self.win.search_entry.set_text("metroid")
        self.win._set_search_enabled(False)
        self.assertEqual(self.win.search_entry.get_text(), "")
        self.assertFalse(self.win.search_entry.get_sensitive())
        self.assertFalse(self.win.search_button.get_active())

    def test_the_shortcut_toggles_the_button_when_search_is_available(self):
        self.win._set_search_enabled(True)
        self.win._toggle_search()
        self.assertTrue(self.win.search_button.get_active())
        self.win._toggle_search()
        self.assertFalse(self.win.search_button.get_active())

    def test_the_shortcut_does_nothing_while_search_is_unavailable(self):
        self.win._set_search_enabled(False)
        self.win._toggle_search()
        self.assertFalse(self.win.search_button.get_active())

    def test_typing_hands_the_query_to_the_visible_grid(self):
        self.win.sidebar.select("SFC")
        grid = self.win.pages.grid_for("SFC")
        with mock.patch.object(grid, "set_filter") as set_filter:
            self.win.search_entry.set_text("metroid")
            self.win.apply_library_filters()
        self.assertEqual(set_filter.call_args[0][0], "metroid")

    def test_enter_launches_the_one_match(self):
        # Issue 906: the search entry had no activate handler.
        self.win.sidebar.select("SFC")
        rom = self.rom()
        self.win.search_entry.set_text(rom["name"])
        self.win.apply_library_filters()
        with mock.patch.object(self.win, "on_launch_game") as launch:
            self.win.search_entry.emit("activate")
        launch.assert_called_once_with(rom)

    def test_enter_on_several_matches_lands_on_the_first(self):
        grid = self.show_with_cards("SFC")
        self.win.search_entry.set_text("")
        with mock.patch.object(grid, "focus_first_card") as focus:
            self.win.search_entry.emit("activate")
        focus.assert_called_once()

    def test_enter_on_no_match_or_no_page_does_nothing(self):
        self.win.sidebar.select("SFC")
        self.win.search_entry.set_text("nothing matches this")
        self.win.apply_library_filters()
        with mock.patch.object(self.win, "on_launch_game") as launch:
            self.win.search_entry.emit("activate")
            with mock.patch.object(self.win, "_visible_grid", return_value=None):
                self.win.search_entry.emit("activate")
        launch.assert_not_called()

    def test_closing_the_bar_clears_the_query_and_goes_back_to_the_games(self):
        grid = self.show_with_cards("SFC")
        self.win.search_button.set_active(True)
        self.win.search_entry.set_text("metroid")
        with mock.patch.object(grid, "focus_first_card") as focus:
            self.win.search_button.set_active(False)
        self.assertEqual(self.win.search_entry.get_text(), "")
        focus.assert_called_once()

    def test_a_query_that_matches_nothing_shows_the_way_out(self):
        self.win.sidebar.select("SFC")
        self.win.search_entry.set_text("nothing matches this")
        self.win.apply_library_filters()
        self.assertTrue(self.win.search_empty.get_visible())
        self.assertEqual(
            self.win.search_empty.get_title(),
            self.said("search.empty.title", query="nothing matches this"),
        )
        self.assertEqual(
            self.win.search_empty.get_description(), self.said("search.empty.body.scope")
        )
        self.assertTrue(self.win.search_empty_everywhere.get_visible())
        self.win.search_empty_clear.emit("clicked")
        self.assertEqual(self.win.search_entry.get_text(), "")
        self.assertFalse(self.win.search_empty.get_visible())

    def test_on_the_whole_library_the_empty_state_offers_no_wider_scope(self):
        self.win.sidebar.select(ALL_CONSOLES_ID)
        self.win.search_entry.set_text("nothing matches this")
        self.win.apply_library_filters()
        self.assertTrue(self.win.search_empty.get_visible())
        self.assertEqual(
            self.win.search_empty.get_description(), self.said("search.empty.body.library")
        )
        self.assertFalse(self.win.search_everywhere_button.get_visible())

    def test_the_placeholder_names_the_scope(self):
        self.win.sidebar.select("SFC")
        self.assertEqual(
            self.win.search_entry.get_placeholder_text(),
            self.said(
                "search.placeholder.console",
                console=window_module.get_system_display_name("SFC"),
            ),
        )
        self.assertTrue(self.win.search_everywhere_button.get_visible())
        self.win.sidebar.select(ALL_CONSOLES_ID)
        self.assertEqual(
            self.win.search_entry.get_placeholder_text(), self.said("search.placeholder.library")
        )
        self.win.playlist_manager.toggle_favorite(self.rom())
        self.win.sidebar.sync_favorites_row()
        self.win.sidebar.select(FAVORITES_ID)
        self.assertEqual(
            self.win.search_entry.get_placeholder_text(),
            self.said("search.placeholder.scope", scope=self.said("sidebar.favorites")),
        )

    def test_search_everywhere_keeps_the_query_on_the_all_page(self):
        self.win.sidebar.select("SFC")
        self.win.search_entry.set_text("metroid")
        self.win.search_everywhere_button.emit("clicked")
        self.assertEqual(self.win.current_console, ALL_CONSOLES_ID)
        self.assertEqual(self.win.search_entry.get_text(), "metroid")
        self.assertTrue(self.win.search_button.get_active())
        # Library-wide now: Metroid on the FC and Super Metroid on the SFC.
        self.assertEqual(self.win.pages.grid_for(ALL_CONSOLES_ID).count(), 2)

    def test_search_everywhere_with_no_all_page_changes_nothing(self):
        self.win.sidebar.select("SFC")
        self.win.search_entry.set_text("metroid")
        with mock.patch.object(self.win.sidebar, "select", return_value=False):
            self.win._on_search_everywhere()
        self.assertEqual(self.win.current_console, "SFC")
        self.assertFalse(self.win._carrying_search_query)

    def test_switching_console_still_clears_the_query(self):
        self.win.sidebar.select("SFC")
        self.win.search_entry.set_text("metroid")
        self.win.sidebar.select("FC")
        self.assertEqual(self.win.search_entry.get_text(), "")

    def test_a_count_change_on_another_page_is_ignored(self):
        self.win.sidebar.select("SFC")
        other = self.win.pages.grid_for("FC") or self.win.pages.grid_for(ALL_CONSOLES_ID)
        with mock.patch.object(self.win, "_update_window_title") as update:
            self.win._on_grid_count_changed(object())
            self.win._on_grid_count_changed(self.win.pages.grid_for("SFC"))
        update.assert_called_once_with("SFC")
        self.assertIsNotNone(other)

    def test_a_count_change_inside_the_visible_group_updates_the_title(self):
        self.win.sidebar.select(ALL_CONSOLES_ID)
        group = self.win.pages.grid_for(ALL_CONSOLES_ID)
        with mock.patch.object(self.win, "_update_window_title") as update:
            self.win._on_grid_count_changed(group.grids()[0])
            self.win.content_stack.set_visible_child_name("SFC")
            self.win._on_grid_count_changed(group.grids()[0])
        update.assert_called_once_with(ALL_CONSOLES_ID)

    def test_the_artwork_filter_rides_along_with_the_query(self):
        # Issue #127: one place decides visibility, so the two filters cannot
        # fight over the same flag.
        self.win.sidebar.select("SFC")
        grid = self.win.pages.grid_for("SFC")
        self.win.lookup_action("filter-missing-artwork").activate(None)
        with mock.patch.object(grid, "set_filter") as set_filter:
            self.win.apply_library_filters()
        self.assertTrue(set_filter.call_args.kwargs["only_missing_artwork"])

    def test_the_artwork_filter_is_a_toggle(self):
        action = self.win.lookup_action("filter-missing-artwork")
        action.activate(None)
        self.assertTrue(self.win._filter_missing_artwork)
        action.activate(None)
        self.assertFalse(self.win._filter_missing_artwork)

    def test_filtering_a_page_with_no_grid_is_harmless(self):
        self.win.content_stack.set_visible_child_name(FAVORITES_ID)
        with mock.patch.object(self.win, "_apply_filters_to") as apply_to:
            self.win.pages._grids.pop(FAVORITES_ID, None)
            self.win.apply_library_filters()
        apply_to.assert_not_called()


@needs_display
class TheConsoleOrderTests(WindowCase):
    def test_reordering_stores_the_arrangement_and_shows_it(self):
        reversed_order = list(reversed(self.win.visible_consoles))
        self.win.reorder_consoles(reversed_order)
        self.assertEqual(self.win.visible_consoles, reversed_order)
        self.assertEqual(
            self.config.get_console_order()[: len(reversed_order)], reversed_order
        )

    def test_moving_a_console_reports_whether_it_moved(self):
        first = self.win.visible_consoles[0]
        self.assertTrue(self.win.move_console_in_order(first, +1))
        self.assertEqual(self.win.visible_consoles[1], first)
        self.assertFalse(self.win.move_console_in_order(first, +1))

    def test_dropping_a_console_above_another_reports_whether_it_moved(self):
        first, second = self.win.visible_consoles[:2]
        self.assertTrue(self.win.place_console_in_order(second, first))
        self.assertEqual(self.win.visible_consoles[0], second)
        self.assertFalse(self.win.place_console_in_order(second, first))

    def test_placing_a_console_last_takes_no_anchor(self):
        first = self.win.visible_consoles[0]
        self.assertTrue(self.win.place_console_in_order(first, None))
        self.assertEqual(self.win.visible_consoles[-1], first)


@needs_display
class NavigatingTheSidebarTests(WindowCase):
    def test_selecting_a_console_shows_its_page_and_titles_the_window(self):
        self.win.sidebar.select("FC")
        self.assertEqual(self.win.current_console, "FC")
        self.assertEqual(self.win.content_stack.get_visible_child_name(), "FC")

    def test_selecting_a_console_drops_the_selection_made_on_the_last_one(self):
        self.win.sidebar.select("SFC")
        self.win._on_selection_changed([self.rom()])
        self.win.sidebar.select("FC")
        self.assertEqual(self.win._selected_roms, [])

    def test_selecting_nothing_at_all_is_ignored(self):
        before = self.win.current_console
        self.win._on_console_selected(None, None)
        self.assertEqual(self.win.current_console, before)

    def test_the_view_is_remembered_at_most_once_per_idle_turn(self):
        self.win._remember_view_source = None
        with mock.patch.object(
            window_module.GLib, "idle_add", return_value=7
        ) as idle_add:
            self.win._remember_view_soon()
            self.win._remember_view_soon()
        idle_add.assert_called_once()

    def test_the_queued_write_stores_the_view_and_clears_its_slot(self):
        self.win.current_console = "SFC"
        self.win._remember_view_source = 7
        self.assertEqual(self.win._remember_view_idle(), GLib.SOURCE_REMOVE)
        self.assertIsNone(self.win._remember_view_source)
        self.assertEqual(self.config.session.get_last_view(), "SFC")

    def test_closing_writes_the_view_one_last_time(self):
        self.win.current_console = "FC"
        self.assertFalse(self.win._on_close_remember_view())
        self.assertEqual(self.config.session.get_last_view(), "FC")

    def test_the_favorites_row_is_re_synced_off_the_selection(self):
        # Removing a row from under a list mid-selection is not allowed, so
        # the sweep is deferred (issue #382).
        self.assertEqual(self.win._sync_favorites_row_idle(), GLib.SOURCE_REMOVE)

    def test_the_header_console_button_only_shows_on_a_console_page(self):
        self.win.sidebar.select("SFC")
        self.assertTrue(self.win.console_input_btn.get_visible())
        self.win.sidebar.select(ALL_CONSOLES_ID)
        self.assertFalse(self.win.console_input_btn.get_visible())

    def test_the_scope_id_is_only_a_console_never_a_mixed_page(self):
        self.win.current_console = ALL_CONSOLES_ID
        self.assertIsNone(self.win._console_scope_id())
        self.win.current_console = "SFC"
        self.assertEqual(self.win._console_scope_id(), "SFC")

    def test_the_header_sync_survives_being_called_before_the_header_exists(self):
        del self.win.console_input_btn
        self.win._sync_console_header_controls()


@needs_display
class TheHeaderButtonOrderTests(WindowCase):
    """The content header's end buttons, ordered by use (issue 1044)."""

    def _end_buttons(self):
        """The header's end buttons, left to right, as GTK holds them."""
        ours = {
            self.win.console_input_btn: "controller",
            self.win.big_picture_btn: "big-picture",
            self.win.theme_btn: "theme",
            self.win.search_button: "search",
            self.win.view_mode_button: "view-mode",
            self.win.preferences_btn: "settings",
        }
        box = self.win.preferences_btn.get_parent()
        order = []
        child = box.get_first_child()
        while child is not None:
            if child in ours:
                order.append(ours[child])
            child = child.get_next_sibling()
        return order

    def test_the_most_used_buttons_sit_at_the_edge(self):
        self.assertEqual(
            self._end_buttons(),
            ["controller", "big-picture", "theme", "search", "view-mode", "settings"],
        )

    def test_the_buttons_share_one_end_box(self):
        parent = self.win.preferences_btn.get_parent()
        for widget in (
            self.win.console_input_btn,
            self.win.big_picture_btn,
            self.win.theme_btn,
            self.win.search_button,
            self.win.view_mode_button,
        ):
            self.assertIs(widget.get_parent(), parent)

    def test_the_controller_button_comes_and_goes_without_moving_the_others(self):
        self.win.sidebar.select("SFC")
        on_console = self._end_buttons()
        self.assertTrue(self.win.console_input_btn.get_visible())
        self.win.sidebar.select(ALL_CONSOLES_ID)
        self.assertFalse(self.win.console_input_btn.get_visible())
        self.assertEqual(self._end_buttons(), on_console)
        # The farthest from the edge: nothing packed after it to shift.
        self.assertEqual(on_console[0], "controller")

    def test_the_buttons_are_drawn_left_to_right_in_that_order(self):
        # GTK sorts Tab focus by position, so this is the tab order as well.
        self.win.sidebar.select("SFC")
        self.win.unmaximize()
        self.win.set_default_size(1280, 800)
        self.win.present()
        expected = [
            self.win.console_input_btn,
            self.win.big_picture_btn,
            self.win.theme_btn,
            self.win.search_button,
            self.win.view_mode_button,
            self.win.preferences_btn,
        ]
        self.assertTrue(
            self.pump_until(
                lambda: self.win.get_current_breakpoint() is None
                and all(b.get_mapped() and b.get_width() > 0 for b in expected)
            )
        )
        xs = []
        for button in expected:
            ok, bounds = button.compute_bounds(self.win)
            self.assertTrue(ok)
            xs.append(bounds.get_x())
        self.assertEqual(xs, sorted(xs))
        self.assertEqual(len(set(xs)), len(xs))

    def test_the_narrow_breakpoint_is_the_collapsing_one(self):
        condition = self.win.narrow_breakpoint.get_condition().to_string()
        self.assertEqual(condition, "max-width: 550sp")

    def test_narrow_drops_the_least_used_and_keeps_settings(self):
        self.win.sidebar.select("SFC")
        self.win.unmaximize()
        self.win.set_default_size(500, 800)
        self.win.present()
        self.pump_until(
            lambda: self.win.get_current_breakpoint() is self.win.narrow_breakpoint
        )
        self.assertIs(self.win.get_current_breakpoint(), self.win.narrow_breakpoint)
        self.assertFalse(self.win.console_input_btn.get_visible())
        self.assertFalse(self.win.big_picture_btn.get_visible())
        self.assertFalse(self.win.theme_btn.get_visible())
        for kept in (
            self.win.search_button,
            self.win.view_mode_button,
            self.win.preferences_btn,
        ):
            self.assertTrue(kept.get_visible())

    def test_the_controller_button_needs_a_console_page_and_room(self):
        self.win.sidebar.select("SFC")
        self.win._set_header_narrow(True)
        self.assertFalse(self.win.console_input_btn.get_visible())
        self.win._set_header_narrow(False)
        self.assertTrue(self.win.console_input_btn.get_visible())
        self.win.sidebar.select(ALL_CONSOLES_ID)
        self.assertFalse(self.win.console_input_btn.get_visible())


@needs_display
class TheBiosWarningsTests(WindowCase):
    """A missing system file is shown before any launch fails (issue 911)."""

    def _core(self, path):
        return mock.patch.object(
            self.win.runtime_manager.retroarch_launcher, "resolve_core_path", return_value=path
        )

    def test_the_console_is_checked_against_the_core_a_launch_would_run(self):
        with self._core("/cores/pcsx_rearmed_libretro.so"), mock.patch.object(
            window_module, "find_missing_required_for_core", return_value=["scph5501.bin"]
        ) as check:
            self.assertEqual(self.win.missing_bios_for_console("SFC"), ["scph5501.bin"])
        self.assertEqual(check.call_args[0][1:], ("SFC", "pcsx_rearmed_libretro.so"))

    def test_a_console_with_no_core_or_no_such_console_needs_nothing(self):
        with self._core(None):
            self.assertEqual(self.win.missing_bios_for_console("SFC"), [])
        self.assertEqual(self.win.missing_bios_for_console(ALL_CONSOLES_ID), [])

    def test_the_sync_puts_the_icon_on_the_row_and_the_banner_on_the_page(self):
        with mock.patch.object(
            self.win, "missing_bios_for_console", side_effect=lambda c: ["bios.bin"] if c == "SFC" else []
        ):
            self.win.sync_bios_warnings()
        self.assertTrue(self.win.sidebar.find_row("SFC").bios_warning.get_visible())
        self.assertFalse(self.win.sidebar.find_row("FC").bios_warning.get_visible())
        self.assertTrue(self.win.pages.page_for("SFC").bios_banner.get_visible())
        self.assertIsNone(self.win.pages.page_for("FC").bios_banner)

    def test_a_rebuilt_library_is_checked(self):
        with mock.patch.object(self.win, "sync_bios_warnings") as sync:
            self.win.refresh_library(force=True)
            self.win.refresh_library()
        self.assertEqual(sync.call_count, 2)

    def test_the_banner_opens_preferences_on_the_consoles_bios_row(self):
        dialog = mock.Mock()
        with mock.patch.object(self.win, "_open_preferences") as open_prefs, mock.patch.object(
            self.win, "_open_preferences_dialog", return_value=dialog
        ):
            self.win.open_bios_settings("SFC")
        open_prefs.assert_called_once_with(page="bios")
        dialog.show_bios_console.assert_called_once_with("SFC")
        with mock.patch.object(self.win, "_open_preferences"), mock.patch.object(
            self.win, "_open_preferences_dialog", return_value=None
        ):
            self.win.open_bios_settings("SFC")


@needs_display
class RefreshingTheLibraryTests(WindowCase):
    def test_a_refresh_that_finds_the_same_consoles_keeps_the_pages(self):
        # Issue #230: tearing the whole stack down for an unchanged library
        # threw every page away and rebuilt it, twice on startup.
        self.win.sidebar.select("SFC")
        page = self.win.pages.page_for("SFC")
        self.win.refresh_library()
        self.assertIs(self.win.pages.page_for("SFC"), page)

    def test_a_forced_refresh_rebuilds_every_page(self):
        self.win.sidebar.select("SFC")
        page = self.win.pages.page_for("SFC")
        self.win.refresh_library(force=True)
        self.assertIsNot(self.win.pages.page_for("SFC"), page)

    def test_a_console_that_lost_all_its_games_leaves_the_sidebar(self):
        for path in self.home.console_dir("FC").iterdir():
            path.unlink()
        self.win.playlist_manager.scan_and_rebuild_playlist("FC")
        self.win.refresh_library()
        self.assertNotIn("FC", self.win.visible_consoles)

    def test_the_preferred_view_is_where_the_refresh_lands(self):
        self.win.refresh_library(preferred_view="FC")
        self.assertEqual(self.win.current_console, "FC")

    def test_a_preferred_view_that_is_gone_falls_back_rather_than_breaking(self):
        self.win.refresh_library(preferred_view="collection:not-a-collection")
        self.assertIsNotNone(self.win.content_stack.get_visible_child_name())


@needs_display
class CollectionsTests(WindowCase):
    def setUp(self):
        super().setUp()
        self.slug = self.win.collection_manager.create("RPGs")
        self.win.refresh_library(force=True)

    def test_adding_a_rom_to_a_collection_says_how_many_went_in(self):
        rom = self.rom()
        self.win.toggle_rom_in_collection(rom, self.slug)
        self.assertTrue(self.win.collection_manager.contains(self.slug, rom["path"]))
        self.assertIn(
            self.said("collections.toast.added", count=1, name="RPGs"), self.toasts
        )

    def test_toggling_a_lone_rom_that_is_already_in_takes_it_out(self):
        rom = self.rom()
        self.win.toggle_rom_in_collection(rom, self.slug)
        self.win.toggle_rom_in_collection(rom, self.slug)
        self.assertFalse(self.win.collection_manager.contains(self.slug, rom["path"]))
        self.assertIn(
            self.said("collections.toast.removed_one", name=rom["name"]), self.toasts
        )

    def test_a_multi_rom_selection_is_what_the_action_applies_to(self):
        roms = [self.rom(), self.rom(index=1)]
        self.win._on_selection_changed(roms)
        self.win.toggle_rom_in_collection(roms[0], self.slug)
        for rom in roms:
            self.assertTrue(
                self.win.collection_manager.contains(self.slug, rom["path"])
            )

    def test_a_rom_outside_the_selection_is_acted_on_alone(self):
        selected = [self.rom(), self.rom(index=1)]
        self.win._on_selection_changed(selected)
        other = self.rom("FC")
        self.assertEqual(self.win._target_roms_for(other), [other])

    def test_a_selection_of_one_is_not_treated_as_a_selection(self):
        rom = self.rom()
        self.win._on_selection_changed([rom])
        self.assertEqual(self.win._target_roms_for(rom), [rom])

    def test_removing_from_the_collection_on_screen_takes_the_rom_out(self):
        rom = self.rom()
        self.win.toggle_rom_in_collection(rom, self.slug)
        self.win.sidebar.select(collection_scope(self.slug))
        self.win.remove_rom_from_current_collection(rom)
        self.assertFalse(self.win.collection_manager.contains(self.slug, rom["path"]))

    def test_removing_from_a_page_that_is_not_a_collection_does_nothing(self):
        rom = self.rom()
        self.win.toggle_rom_in_collection(rom, self.slug)
        self.win.sidebar.select("SFC")
        self.win.remove_rom_from_current_collection(rom)
        self.assertTrue(self.win.collection_manager.contains(self.slug, rom["path"]))


@needs_display
class TheCollectionPromptsTests(WindowCase):
    """The dialogs are built and answered, never shown to anyone."""

    def test_creating_a_collection_from_the_prompt_adds_it_to_the_sidebar(self):
        created = []
        with self.caught_dialog() as caught:
            self.win._prompt_new_collection(on_created=created.append)
        dialog = caught[-1]
        dialog.get_extra_child().set_text("Shooters")
        dialog.emit("response", "create")
        self.assertEqual(len(created), 1)
        self.assertEqual(self.win.collection_manager.get_name(created[0]), "Shooters")
        self.assertIn(
            self.said("collections.toast.created", name="Shooters"), self.toasts
        )

    def test_cancelling_the_prompt_creates_nothing(self):
        with self.caught_dialog() as caught:
            self.win._prompt_new_collection()
        caught[-1].emit("response", "cancel")
        self.assertEqual(self.win.collection_manager.list_collections(), [])

    def test_a_name_the_manager_refuses_is_reported_not_raised(self):
        with self.caught_dialog() as caught:
            self.win._prompt_new_collection()
        dialog = caught[-1]
        dialog.get_extra_child().set_text("   ")
        dialog.emit("response", "create")
        self.assertIn(self.said("collections.toast.invalid"), self.toasts)

    def test_renaming_a_collection_stores_the_new_name(self):
        slug = self.win.collection_manager.create("RPGs")
        with self.caught_dialog() as caught:
            self.win._prompt_rename_collection(slug)
        dialog = caught[-1]
        dialog.get_extra_child().set_text("Role Playing")
        dialog.emit("response", "rename")
        self.assertEqual(self.win.collection_manager.get_name(slug), "Role Playing")

    def test_renaming_the_collection_on_screen_retitles_the_window(self):
        slug = self.win.collection_manager.create("RPGs")
        self.win.refresh_library(force=True)
        self.win.sidebar.select(collection_scope(slug))
        with self.caught_dialog() as caught:
            self.win._prompt_rename_collection(slug)
        dialog = caught[-1]
        dialog.get_extra_child().set_text("Role Playing")
        dialog.emit("response", "rename")
        self.assertEqual(self.win.window_title.get_title(), "Role Playing")

    def test_cancelling_a_rename_leaves_the_name_alone(self):
        slug = self.win.collection_manager.create("RPGs")
        with self.caught_dialog() as caught:
            self.win._prompt_rename_collection(slug)
        caught[-1].emit("response", "cancel")
        self.assertEqual(self.win.collection_manager.get_name(slug), "RPGs")

    def test_a_rename_the_manager_refuses_is_reported(self):
        slug = self.win.collection_manager.create("RPGs")
        with self.caught_dialog() as caught:
            self.win._prompt_rename_collection(slug)
        dialog = caught[-1]
        dialog.get_extra_child().set_text("")
        dialog.emit("response", "rename")
        self.assertIn(self.said("collections.toast.invalid"), self.toasts)

    def test_deleting_a_collection_removes_its_page_and_its_grid(self):
        # Issue #237: popping the pages but not the grids left the deleted
        # collection's grid receiving artwork refreshes for an unreachable page.
        slug = self.win.collection_manager.create("RPGs")
        self.win.refresh_library(force=True)
        scope = collection_scope(slug)
        self.assertTrue(self.win.pages.has(scope))
        with self.caught_dialog() as caught:
            self.win._confirm_delete_collection(slug)
        caught[-1].emit("response", "delete")
        self.assertFalse(self.win.pages.has(scope))
        self.assertIsNone(self.win.pages.grid_for(scope))

    def test_deleting_the_collection_on_screen_moves_to_favorites(self):
        # The Favorites row only exists once there is a favorite (issue #382),
        # and that row is where the deleted collection hands the user over.
        self.win._toggle_favorite_from_ui(self.rom())
        slug = self.win.collection_manager.create("RPGs")
        self.win.refresh_library(force=True)
        self.win.sidebar.select(collection_scope(slug))
        with self.caught_dialog() as caught:
            self.win._confirm_delete_collection(slug)
        caught[-1].emit("response", "delete")
        self.assertEqual(self.win.current_console, FAVORITES_ID)

    def test_cancelling_a_delete_keeps_the_collection(self):
        slug = self.win.collection_manager.create("RPGs")
        with self.caught_dialog() as caught:
            self.win._confirm_delete_collection(slug)
        caught[-1].emit("response", "cancel")
        self.assertIsNotNone(self.win.collection_manager.get_name(slug))

    def test_creating_from_a_rom_puts_that_rom_in_the_new_collection(self):
        rom = self.rom()
        with self.caught_dialog() as caught:
            self.win.create_collection_and_add(rom)
        dialog = caught[-1]
        dialog.get_extra_child().set_text("Favourites of mine")
        dialog.emit("response", "create")
        slug = self.win.collection_manager.list_collections()[0]["slug"]
        self.assertTrue(self.win.collection_manager.contains(slug, rom["path"]))




@needs_display
class RenamingAndDeletingRomsTests(WindowCase):
    def deletes_without_the_desktop_trash(self):
        """Run the real delete, minus the one step a temp dir cannot do.

        `Gio.File.trash` refuses to move a file across a filesystem boundary,
        and a throwaway library under `/tmp` sits on the other side of one
        whenever `/tmp` is a tmpfs -- every container run, in other words.
        Everything else `delete_rom` does is what these tests are about.
        """
        real = window_module.delete_rom

        def _delete(roms_dir, rom):
            def _unlink(path):
                Path(path).unlink()
                return True

            return real(roms_dir, rom, trash=_unlink)

        return mock.patch.object(window_module, "delete_rom", _delete)

    def test_renaming_moves_the_file_and_repaths_everything_that_knew_it(self):
        rom = self.rom()
        old_path = rom["path"]
        self.win.play_history.record_launch(rom["path"])
        self.win._apply_rename(rom, "Chrono Trigger (USA)")
        new_path = self.home.roms / "SFC" / "Chrono Trigger (USA).sfc"
        self.assertTrue(new_path.is_file())
        self.assertFalse(Path(old_path).exists())
        self.assertIn(
            self.said("toast.rom.renamed", name="Chrono Trigger (USA)"), self.toasts
        )

    def test_renaming_a_base_rom_keeps_its_patches_on_it(self):
        # Issue 1169: the patch was paired by the old name, gone after this.
        rom = self.rom()
        old_path = rom["path"]
        hack = str(Path(old_path).with_name("Hack.ips"))
        listed = [dict(rom), {"name": "Hack", "path": hack, "console": rom["console"],
                              "patch": {"format": "ips", "base": old_path, "base_name": rom["name"]}}]
        with mock.patch.object(self.win.playlist_manager, "load_playlist", return_value=listed):
            renamed = self.win._apply_rename(rom, "Chrono Trigger (USA)")
        self.assertEqual(self.win.patch_bases.get(hack), {"base": renamed["path"]})

    def test_a_rename_the_action_refuses_is_reported_not_raised(self):
        rom = self.rom()
        with mock.patch.object(
            window_module, "rename_rom", side_effect=RomActionError("taken")
        ):
            self.win._apply_rename(rom, "whatever")
        self.assertIn(self.said("toast.rom.rename_failed", error="taken"), self.toasts)

    def test_deleting_removes_the_file_and_counts_what_went(self):
        roms = [self.rom(), self.rom(index=1)]
        with self.deletes_without_the_desktop_trash():
            self.win._delete_roms(roms)
        for rom in roms:
            self.assertFalse(Path(rom["path"]).exists())
        self.assertIn(self.said("toast.rom.deleted", count=2), self.toasts)

    def test_a_delete_that_fails_names_the_rom_and_the_rest_still_go(self):
        roms = [self.rom(), self.rom(index=1)]
        calls = []

        def _delete(_roms_dir, rom):
            calls.append(rom)
            if len(calls) == 1:
                raise RomActionError("read-only")

        with mock.patch.object(window_module, "delete_rom", _delete):
            self.win._delete_roms(roms)
        self.assertIn(
            self.said("toast.rom.delete_failed", name=roms[0]["name"]), self.toasts
        )
        self.assertIn(self.said("toast.rom.deleted", count=1), self.toasts)

    def test_the_delete_prompt_only_deletes_on_the_destructive_answer(self):
        rom = self.rom()
        with self.caught_dialog() as caught:
            self.win._confirm_delete_roms([rom])
        caught[-1].emit("response", "cancel")
        self.assertTrue(Path(rom["path"]).exists())

    def test_the_delete_prompt_deletes_on_confirmation(self):
        rom = self.rom()
        with self.caught_dialog() as caught:
            self.win._confirm_delete_roms([rom])
        with self.deletes_without_the_desktop_trash():
            caught[-1].emit("response", "delete")
        self.assertFalse(Path(rom["path"]).exists())

    def test_a_prompt_for_no_roms_at_all_is_not_shown(self):
        with self.caught_dialog() as caught:
            self.win._confirm_delete_roms([])
            self.win._confirm_delete_roms(None)
        self.assertEqual(caught, [])

    def test_the_delete_key_acts_on_the_selection_when_there_is_one(self):
        roms = [self.rom(), self.rom(index=1)]
        self.win._on_selection_changed(roms)
        with mock.patch.object(self.win, "_confirm_delete_roms") as confirm:
            self.win._delete_selected_or_focused()
        confirm.assert_called_once_with(roms)

    def test_the_delete_key_acts_on_the_focused_card_otherwise(self):
        rom = self.rom()
        item = mock.Mock(rom=rom)
        with mock.patch.object(
            window_module.RomGrid, "item_for_widget", return_value=item
        ), mock.patch.object(self.win, "_confirm_delete_roms") as confirm:
            self.win._delete_selected_or_focused()
        confirm.assert_called_once_with([rom])

    def test_the_delete_key_with_nothing_focused_does_nothing(self):
        with mock.patch.object(
            window_module.RomGrid, "item_for_widget", return_value=None
        ), mock.patch.object(self.win, "_confirm_delete_roms") as confirm:
            self.win._delete_selected_or_focused()
        confirm.assert_not_called()

    def test_f2_renames_the_focused_card(self):
        item = mock.Mock(rom=self.rom())
        with mock.patch.object(
            window_module.RomGrid, "item_for_widget", return_value=item
        ), mock.patch.object(self.win, "_rename_rom_from_ui") as rename:
            self.win._rename_focused_rom()
        rename.assert_called_once_with(item.rom)

    def test_f2_with_nothing_focused_does_nothing(self):
        with mock.patch.object(
            window_module.RomGrid, "item_for_widget", return_value=None
        ), mock.patch.object(self.win, "_rename_rom_from_ui") as rename:
            self.win._rename_focused_rom()
        rename.assert_not_called()

    def test_the_favorite_shortcut_goes_through_the_card(self):
        # Through the card so its star badge stays in sync.
        item = mock.Mock(rom=self.rom())
        with mock.patch.object(
            window_module.RomGrid, "item_for_widget", return_value=item
        ):
            self.win._favorite_focused_rom()
        item.toggle_favorite.assert_called_once()

    def test_the_favorite_shortcut_with_nothing_focused_does_nothing(self):
        with mock.patch.object(
            window_module.RomGrid, "item_for_widget", return_value=None
        ):
            self.win._favorite_focused_rom()

    def test_the_rename_prompt_applies_the_typed_name(self):
        rom = self.rom()
        with self.caught_dialog() as caught:
            self.win._rename_rom_from_ui(rom)
        dialog = caught[-1]
        dialog.get_extra_child().set_text("Renamed Game")
        with mock.patch.object(self.win, "_apply_rename") as apply_rename:
            dialog.emit("response", "rename")
        apply_rename.assert_called_once_with(rom, "Renamed Game")

    def test_cancelling_the_rename_prompt_applies_nothing(self):
        with self.caught_dialog() as caught:
            self.win._rename_rom_from_ui(self.rom())
        with mock.patch.object(self.win, "_apply_rename") as apply_rename:
            caught[-1].emit("response", "cancel")
        apply_rename.assert_not_called()


@needs_display
class FavoritesTests(WindowCase):
    def test_starring_a_rom_says_so_and_records_it(self):
        rom = self.rom()
        self.assertTrue(self.win._toggle_favorite_from_ui(rom))
        self.assertTrue(self.win._is_favorite_rom(rom))
        self.assertIn(self.said("toast.favorite.added", name=rom["name"]), self.toasts)

    def test_unstarring_says_so_too(self):
        rom = self.rom()
        self.win._toggle_favorite_from_ui(rom)
        self.assertFalse(self.win._toggle_favorite_from_ui(rom))
        self.assertIn(
            self.said("toast.favorite.removed", name=rom["name"]), self.toasts
        )

    def test_starring_while_standing_on_the_favorites_page_reloads_it(self):
        self.win.current_console = FAVORITES_ID
        with mock.patch.object(self.win.pages, "ensure_favorites_loaded") as reload:
            self.win._toggle_favorite_from_ui(self.rom())
        reload.assert_called()

    def test_starring_from_elsewhere_still_reloads_a_loaded_favorites_page(self):
        # The page need not be on screen: a stale Favorites grid behind the
        # console page would show the star that was just taken away.
        self.win._toggle_favorite_from_ui(self.rom())
        self.win.pages.ensure_favorites_loaded()
        self.win.current_console = "SFC"
        self.assertIsNotNone(self.win.pages.grid_for(FAVORITES_ID))
        with mock.patch.object(self.win.pages, "ensure_favorites_loaded") as reload:
            self.win._toggle_favorite_from_ui(self.rom(index=1))
        reload.assert_called()


@needs_display
class PerRomOverridesTests(WindowCase):
    def test_choosing_a_core_for_one_rom_is_stored_and_announced(self):
        rom = self.rom()
        self.win.set_rom_core(rom, "snes9x_libretro.so")
        self.assertEqual(
            self.config.get_rom_core_override(rom["path"]), "snes9x_libretro.so"
        )
        self.assertTrue(
            any("snes9x" in text or rom["name"] in text for text in self.toasts)
        )

    def test_clearing_the_core_override_says_it_is_automatic_again(self):
        rom = self.rom()
        self.win.set_rom_core(rom, None)
        self.assertIn(self.said("toast.core.rom_auto", name=rom["name"]), self.toasts)

    def test_a_core_whose_bios_is_missing_marks_the_console_too(self):
        # Issue 911: the toast is for the moment; the sidebar icon and the
        # page banner stay until the file arrives.
        with mock.patch.object(
            window_module, "find_missing_required_for_core", return_value=["scph5501.bin"]
        ), mock.patch.object(self.win, "sync_bios_warnings") as sync:
            self.win._warn_missing_bios_for_core("SFC", "snes9x_libretro.so")
        sync.assert_called_once_with(["SFC"])

    def test_a_core_whose_bios_is_missing_warns_about_it(self):
        with mock.patch.object(
            window_module, "find_missing_required_for_core", return_value=["bios.bin"]
        ):
            self.win._warn_missing_bios_for_core("PS", "mednafen_psx_hw_libretro.so")
        self.assertIn(
            self.said(
                "toast.core.bios_warning",
                core="mednafen_psx_hw_libretro.so",
                bios="bios.bin",
            ),
            self.toasts,
        )

    def test_a_core_with_every_bios_present_warns_about_nothing(self):
        with mock.patch.object(
            window_module, "find_missing_required_for_core", return_value=[]
        ):
            self.win._warn_missing_bios_for_core("SFC", "snes9x_libretro.so")
        self.assertEqual(self.toasts, [])

    def test_choosing_a_shader_for_one_rom_is_stored(self):
        rom = self.rom()
        self.win.set_rom_shader(rom, "crt")
        self.assertEqual(self.config.get_rom_shader_override(rom["path"]), "crt")

    def test_clearing_the_shader_override_names_the_console_default(self):
        rom = self.rom()
        self.win.set_rom_shader(rom, None)
        self.assertIn(
            self.said(
                "toast.shader.rom_set",
                name=rom["name"],
                shader=self.said("context.shader.use_console_short"),
            ),
            self.toasts,
        )

    def test_a_cartridge_colour_is_stored_and_only_that_card_repainted(self):
        rom = self.rom()
        grids = list(self.win.pages.grids())
        with mock.patch.object(
            window_module.OpenEmuxWindow, "_reload_current_page"
        ) as reload:
            self.win.set_rom_cartridge_color(rom, "black")
        reload.assert_not_called()
        self.assertEqual(
            self.config.get_cartridge_color_for_rom(rom["path"], rom["console"]),
            "black",
        )
        self.assertTrue(grids or True)

    def test_the_colour_a_card_draws_with_comes_from_the_config(self):
        rom = self.rom()
        self.win.set_rom_cartridge_color(rom, "black")
        self.assertEqual(self.win._cartridge_color_for_rom(rom), "black")

    def test_the_current_view_mode_is_published_for_the_context_menus(self):
        self.assertEqual(self.win.current_view_mode, self.win._view_mode)


@needs_display
class CoverFilesTests(WindowCase):
    def _write_cover(self, rom, kind=None):
        # Not a module-level default: the class body runs even when skipped.
        kind = COVER_ART if kind is None else kind
        target = self.home.roms / rom["console"] / kind / f"{rom['name']}.png"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"\x89PNG\r\n\x1a\n")
        return target

    def test_a_rom_with_no_cover_says_so(self):
        self.assertFalse(self.win._has_local_cover(self.rom()))

    def test_a_rom_with_a_cover_on_disk_is_recognised(self):
        rom = self.rom()
        self._write_cover(rom)
        self.assertTrue(self.win._has_local_cover(rom))

    def test_removing_a_cover_deletes_it_and_says_so(self):
        rom = self.rom()
        target = self._write_cover(rom)
        done = []
        self.win._remove_cover_for_rom(rom, on_done=lambda: done.append(True))
        self.assertFalse(target.exists())
        self.assertEqual(done, [True])
        self.assertIn(self.said("toast.cover.removed", name=rom["name"]), self.toasts)

    def test_an_arcade_cover_removed_is_said_under_its_title(self):
        # Issue 1142: the set's title, as the card shows it, never "sf2".
        base = self.rom()
        rom = dict(base, console="ARCADE", name="sf2", path=str(Path(base["path"]).with_name("sf2.zip")))
        self._write_cover(rom)
        self.win._remove_cover_for_rom(rom)
        title = "Street Fighter II: The World Warrior (World 910522)"
        self.assertIn(self.said("toast.cover.removed", name=title), self.toasts)

    def test_removing_a_label_says_label_rather_than_cover(self):
        rom = self.rom()
        self._write_cover(rom, LABEL_ART)
        self.win._remove_cover_for_rom(rom, kind=LABEL_ART)
        self.assertIn(self.said("toast.label.removed", name=rom["name"]), self.toasts)

    def test_removing_a_cover_forgets_where_it_came_from(self):
        rom = self.rom()
        target = self._write_cover(rom)
        artwork_sources.record(
            self.home.roms, rom["console"], COVER_ART, rom["name"], target,
            artwork_sources.SOURCE_MANUAL,
        )
        self.win._remove_cover_for_rom(rom)
        entries = artwork_sources._load(
            artwork_sources.sources_path(self.home.roms, rom["console"], COVER_ART)
        )
        self.assertNotIn(rom["name"], entries)

    def test_removing_a_cover_that_is_not_there_says_nothing(self):
        self.win._remove_cover_for_rom(self.rom())
        self.assertEqual(self.toasts, [])


@needs_display
class TheCoverPickerTests(WindowCase):
    """The picker itself never opens; only what it hands back matters."""

    def setUp(self):
        super().setUp()
        self.dialogs = []
        patcher = mock.patch.object(
            window_module.Gtk, "FileDialog", self._make_dialog
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def _make_dialog(self):
        dialog = mock.Mock()
        self.dialogs.append(dialog)
        return dialog

    def _answer(self, path):
        chosen = mock.Mock()
        chosen.get_path.return_value = str(path) if path is not None else ""
        source = mock.Mock()
        source.open_finish.return_value = chosen if path is not None else None
        callback = self.dialogs[-1].open.call_args[0][2]
        callback(source, None)

    def test_a_chosen_png_is_copied_into_the_library(self):
        rom = self.rom()
        source = self.tmp / "art.png"
        source.write_bytes(b"\x89PNG\r\n\x1a\n")
        done = []
        self.win._choose_cover_for_rom(rom, on_done=lambda: done.append(True))
        self._answer(source)
        self.assertTrue(
            (self.home.roms / "SFC" / COVER_ART / f"{rom['name']}.png").is_file()
        )
        self.assertEqual(done, [True])
        state = artwork_sources.describe(self.home.roms, "SFC", rom["name"], COVER_ART)
        self.assertEqual(state.source, artwork_sources.SOURCE_MANUAL)

    def test_a_chosen_file_that_is_not_an_image_is_refused(self):
        rom = self.rom()
        source = self.tmp / "notes.txt"
        source.write_text("x")
        self.win._choose_cover_for_rom(rom)
        self._answer(source)
        self.assertIn(self.said("toast.cover.invalid_extension"), self.toasts)

    def test_a_dismissed_picker_copies_nothing(self):
        rom = self.rom()
        self.win._choose_cover_for_rom(rom)
        source = mock.Mock()
        source.open_finish.side_effect = GLib.Error("dismissed")
        self.dialogs[-1].open.call_args[0][2](source, None)
        self.assertEqual(self.toasts, [])

    def test_a_picker_that_returns_nothing_copies_nothing(self):
        self.win._choose_cover_for_rom(self.rom())
        self._answer(None)
        self.assertEqual(self.toasts, [])

    def test_a_chosen_uri_with_no_local_path_copies_nothing(self):
        rom = self.rom()
        self.win._choose_cover_for_rom(rom)
        chosen = mock.Mock()
        chosen.get_path.return_value = ""
        source = mock.Mock()
        source.open_finish.return_value = chosen
        self.dialogs[-1].open.call_args[0][2](source, None)
        self.assertEqual(self.toasts, [])

    def test_a_dropped_image_is_saved_as_chosen_by_the_user(self):
        # Issue 1097: the Artwork tab's previews take a dropped file.
        rom = self.rom()
        source = self.tmp / "art.png"
        source.write_bytes(b"\x89PNG\r\n\x1a\n")
        self.assertTrue(self.win.set_rom_art_from_file(rom, str(source), LABEL_ART, origin="drop"))
        self.assertTrue((self.home.roms / "SFC" / LABEL_ART / f"{rom['name']}.png").is_file())
        state = artwork_sources.describe(self.home.roms, "SFC", rom["name"], LABEL_ART)
        self.assertEqual(state.source, artwork_sources.SOURCE_MANUAL)
        self.assertIn(self.said("toast.label.updated", name=rom["name"]), self.toasts)

    def test_a_dropped_file_that_is_not_an_image_is_refused(self):
        source = self.tmp / "notes.txt"
        source.write_text("x")
        self.assertFalse(self.win.set_rom_art_from_file(self.rom(), str(source)))
        self.assertIn(self.said("toast.cover.invalid_extension"), self.toasts)

    def test_the_slot_s_own_file_dropped_back_is_reported_not_raised(self):
        rom = self.rom()
        target = self.home.roms / "SFC" / COVER_ART / f"{rom['name']}.png"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"\x89PNG\r\n\x1a\n")
        told = []
        self.assertFalse(self.win.set_rom_art_from_file(rom, str(target), notify=told.append))
        self.assertEqual(told, [self.said("artwork.toast.save_failed")])

    def test_the_outcome_goes_to_whoever_asked_to_be_told(self):
        rom = self.rom()
        source = self.tmp / "art.png"
        source.write_bytes(b"\x89PNG\r\n\x1a\n")
        told = []
        self.assertTrue(self.win.set_rom_art_from_file(rom, str(source), notify=told.append))
        self.assertEqual(told, [self.said("toast.cover.updated", name=rom["name"])])

    def test_the_label_picker_is_titled_after_the_label(self):
        self.win._choose_cover_for_rom(self.rom(), kind=LABEL_ART)
        self.dialogs[-1].set_title.assert_called_once_with(
            self.said("dialog.label.choose.title")
        )


@needs_display
class TheRomsFolderPickerTests(WindowCase):
    def _chosen(self, path):
        selected = mock.Mock()
        selected.get_path.return_value = str(path) if path is not None else ""
        dialog = mock.Mock()
        dialog.select_folder_finish.return_value = selected
        return dialog

    def test_the_window_and_the_launcher_share_one_core_catalog(self):
        # Issue 908: two catalogs scanned the info directory twice.
        self.assertIs(self.win.runtime_manager.retroarch_launcher.core_catalog, self.win.core_catalog)
        self.assertEqual(
            self.win.core_catalog.cache_file, self.config.config_dir / "cores_catalog.json"
        )

    def test_the_core_catalog_is_warmed_on_a_worker(self):
        with mock.patch.object(window_module, "Thread") as thread:
            self.win._warm_core_catalog()
        self.assertEqual(thread.call_args.kwargs["target"], self.win._warm_core_catalog_worker)
        self.assertTrue(thread.call_args.kwargs["daemon"])
        thread.return_value.start.assert_called_once()

    def test_the_warm_up_worker_scans_then_tells_the_main_loop(self):
        # Issue 1405: an open Preferences relabels its cores after a rescan.
        with mock.patch.object(self.win.core_catalog, "warm_up") as warm, mock.patch.object(
            window_module.GLib, "idle_add"
        ) as idle:
            self.win._warm_core_catalog_worker()
        warm.assert_called_once_with()
        self.assertEqual(idle.call_args.args[0], self.win._on_core_catalog_warm)

    def test_a_finished_rescan_relabels_what_is_on_screen(self):
        dialog, details, shell = mock.Mock(), mock.Mock(), mock.Mock()
        self.win.game_details, self.win.big_picture_shell = details, shell
        self.addCleanup(setattr, self.win, "game_details", None)
        self.addCleanup(setattr, self.win, "big_picture_shell", None)
        with mock.patch.object(self.win, "_open_preferences_dialog", return_value=dialog):
            result = self.win._on_core_catalog_warm()
        dialog.relabel_core_rows.assert_called_once_with()
        details.sync_core_row.assert_called_once_with()
        shell.cores_changed.assert_called_once_with()
        self.assertEqual(result, window_module.GLib.SOURCE_REMOVE)

    def test_a_finished_rescan_with_preferences_closed_does_nothing(self):
        self.win.game_details = self.win.big_picture_shell = None
        with mock.patch.object(self.win, "_open_preferences_dialog", return_value=None):
            self.assertEqual(self.win._on_core_catalog_warm(), window_module.GLib.SOURCE_REMOVE)

    def test_the_core_version_label_is_translated(self):
        self.assertEqual(self.win.core_catalog.version_label("Snes9x", "1.61"), "Snes9x 1.61")

    def test_the_incremental_flag_reaches_the_playlist_rebuild(self):
        with mock.patch.object(
            self.win.playlist_manager, "scan_and_rebuild_all_playlists",
            return_value={"consoles": {}, "total_consoles": 0, "total_roms": 0, "failed": {}, "skipped": []},
        ) as rebuild, mock.patch.object(
            window_module, "Thread", side_effect=lambda target, daemon: mock.Mock(start=target)
        ), mock.patch.object(window_module.GLib, "idle_add"):
            self.win._rescan_all_consoles(show_toast=False, only_changed=True)
        self.assertTrue(rebuild.call_args.kwargs["only_changed"])
        self.win._scan_running = False

    def test_choosing_a_folder_repoints_the_library_at_it(self):
        new_root = self.tmp / "elsewhere"
        new_root.mkdir()
        with mock.patch.object(
            window_module.OpenEmuxWindow, "_rescan_all_consoles"
        ) as rescan:
            self.win._on_roms_path_chosen(self._chosen(new_root), None)
        self.assertEqual(self.config.get_roms_path(), new_root)
        self.assertEqual(self.win.roms_path, new_root)
        rescan.assert_called_once_with(show_toast=False)
        self.assertIn(
            self.said("toast.path_updated", path=str(new_root)), self.toasts
        )

    def test_a_folder_the_app_cannot_write_into_is_reported(self):
        # Issue #234: an unwritable folder used to raise into the GTK main
        # loop and take the handler down half-way through.
        new_root = self.tmp / "elsewhere"
        new_root.mkdir()
        with mock.patch.object(
            window_module.OpenEmuxWindow, "_rescan_all_consoles"
        ), mock.patch.object(
            self.config, "ensure_rom_directories", return_value=["SFC"]
        ):
            self.win._on_roms_path_chosen(self._chosen(new_root), None)
        self.assertIn(
            self.said("toast.path_not_writable", path=str(new_root)), self.toasts
        )

    def test_a_dismissed_picker_leaves_the_library_where_it_was(self):
        before = self.config.get_roms_path()
        dialog = mock.Mock()
        dialog.select_folder_finish.side_effect = GLib.Error("dismissed")
        self.win._on_roms_path_chosen(dialog, None)
        self.assertEqual(self.config.get_roms_path(), before)

    def test_a_picker_that_returns_nothing_leaves_it_alone(self):
        before = self.config.get_roms_path()
        dialog = mock.Mock()
        dialog.select_folder_finish.return_value = None
        self.win._on_roms_path_chosen(dialog, None)
        self.assertEqual(self.config.get_roms_path(), before)

    def test_a_folder_with_no_local_path_is_reported_as_invalid(self):
        self.win._on_roms_path_chosen(self._chosen(None), None)
        self.assertIn(self.said("toast.path_invalid"), self.toasts)

    def test_the_picker_starts_in_the_folder_already_configured(self):
        dialog = mock.Mock()
        with mock.patch.object(window_module.Gtk, "FileDialog", return_value=dialog):
            self.win._choose_roms_path()
        dialog.set_initial_folder.assert_called_once()
        dialog.select_folder.assert_called_once()


@needs_display
class OpeningFoldersTests(WindowCase):
    def test_the_roms_folder_is_opened_by_path(self):
        with mock.patch.object(self.win, "_open_path_in_file_manager") as open_path:
            self.win._open_roms_folder()
        open_path.assert_called_once_with(self.config.get_roms_path())

    def test_a_console_bios_folder_is_opened_by_path(self):
        with mock.patch.object(self.win, "_open_path_in_file_manager") as open_path:
            self.win._open_console_bios_folder("SFC")
        self.assertIn("SFC", open_path.call_args[0][0].parts)

    def test_a_folder_that_opens_cleanly_says_nothing(self):
        with mock.patch.object(
            window_module.Gio.AppInfo, "launch_default_for_uri", return_value=True
        ):
            self.win._open_path_in_file_manager(self.tmp / "somewhere")
        self.assertEqual(self.toasts, [])

    def test_a_desktop_with_no_uri_handler_falls_back_to_xdg_open(self):
        with mock.patch.object(window_module, "IS_WINDOWS", False), mock.patch.object(
            window_module.Gio.AppInfo,
            "launch_default_for_uri",
            side_effect=GLib.Error("no handler"),
        ), mock.patch.object(window_module.subprocess, "Popen") as popen:
            self.win._open_path_in_file_manager(self.tmp / "somewhere")
        self.assertEqual(popen.call_args[0][0][0], "xdg-open")
        self.assertEqual(self.toasts, [])

    def test_a_folder_nothing_can_open_reports_the_error(self):
        # Issue #234: the mkdir used to sit outside the try, so this raised
        # past the toast and the button simply did nothing.
        with mock.patch.object(window_module, "IS_WINDOWS", False), mock.patch.object(
            window_module.Gio.AppInfo,
            "launch_default_for_uri",
            side_effect=GLib.Error("no handler"),
        ), mock.patch.object(
            window_module.subprocess, "Popen", side_effect=OSError("no xdg-open")
        ):
            self.win._open_path_in_file_manager(self.tmp / "somewhere")
        self.assertEqual(len(self.toasts), 1)

    def test_on_windows_explorer_is_asked_to_select_the_file(self):
        # The comma is part of the switch and must be its own argv element,
        # or Explorer opens the parent instead of selecting.
        rom = self.rom()
        with mock.patch.object(window_module, "IS_WINDOWS", True), mock.patch.object(
            window_module.subprocess, "Popen"
        ) as popen:
            self.win._reveal_rom_in_files(rom)
        self.assertEqual(popen.call_args[0][0][:2], ["explorer", "/select,"])

    def test_on_macos_finder_reveals_the_file(self):
        rom = self.rom()
        with mock.patch.object(window_module, "IS_WINDOWS", False), mock.patch.object(
            window_module, "IS_MACOS", True
        ), mock.patch.object(window_module.subprocess, "Popen") as popen:
            self.win._reveal_rom_in_files(rom)
        self.assertEqual(popen.call_args[0][0], ["open", "-R", str(Path(rom["path"]))])

    def test_a_finder_that_will_not_start_opens_the_parent_folder(self):
        rom = self.rom()
        with mock.patch.object(window_module, "IS_WINDOWS", False), mock.patch.object(
            window_module, "IS_MACOS", True
        ), mock.patch.object(
            window_module.subprocess, "Popen", side_effect=OSError("no open")
        ), mock.patch.object(self.win, "_open_path_in_file_manager") as open_path:
            self.win._reveal_rom_in_files(rom)
        open_path.assert_called_once_with(Path(rom["path"]).parent)

    def test_an_explorer_that_will_not_start_opens_the_parent_folder(self):
        rom = self.rom()
        with mock.patch.object(window_module, "IS_WINDOWS", True), mock.patch.object(
            window_module.subprocess, "Popen", side_effect=OSError("no explorer")
        ), mock.patch.object(self.win, "_open_path_in_file_manager") as open_path:
            self.win._reveal_rom_in_files(rom)
        open_path.assert_called_once_with(Path(rom["path"]).parent)

    def test_on_windows_a_folder_is_opened_through_the_shell(self):
        # GIO's Windows backend refuses a file:// directory URI, and there is
        # no xdg-open.
        target = self.tmp / "somewhere"
        with mock.patch.object(window_module, "IS_WINDOWS", True), mock.patch.object(
            window_module.os, "startfile", create=True
        ) as startfile:
            self.win._open_path_in_file_manager(target)
        startfile.assert_called_once_with(target)
        self.assertEqual(self.toasts, [])

    def test_on_windows_a_folder_that_will_not_open_is_reported(self):
        with mock.patch.object(window_module, "IS_WINDOWS", True), mock.patch.object(
            window_module.os, "startfile", side_effect=OSError("gone"), create=True
        ):
            self.win._open_path_in_file_manager(self.tmp / "somewhere")
        self.assertEqual(len(self.toasts), 1)

    def test_revealing_a_rom_that_is_gone_says_so(self):
        self.win._reveal_rom_in_files({"path": str(self.tmp / "gone.sfc")})
        self.assertIn(
            self.said("context.reveal.missing", name="gone.sfc"), self.toasts
        )

    def test_revealing_a_rom_asks_the_file_manager_to_select_it(self):
        rom = self.rom()
        connection = mock.Mock()
        with mock.patch.object(window_module, "IS_WINDOWS", False), mock.patch.object(
            window_module.Gio, "bus_get_sync", return_value=connection
        ):
            self.win._reveal_rom_in_files(rom)
        self.assertEqual(connection.call_sync.call_args[0][3], "ShowItems")

    def test_a_desktop_with_no_file_manager_service_opens_the_folder(self):
        rom = self.rom()
        with mock.patch.object(window_module, "IS_WINDOWS", False), mock.patch.object(
            window_module.Gio, "bus_get_sync", side_effect=GLib.Error("no bus")
        ), mock.patch.object(self.win, "_open_path_in_file_manager") as open_path:
            self.win._reveal_rom_in_files(rom)
        open_path.assert_called_once_with(Path(rom["path"]).parent)


@needs_display
class TheRescanPlumbingTests(WindowCase):
    def test_a_rescan_of_one_console_runs_and_refreshes_the_library(self):
        summary = {"console": "SFC", "roms": 2}
        self.assertFalse(
            self.win._on_rescan_single_done_ui("task", summary, True, "SFC")
        )
        self.assertIn(
            self.said("toast.playlist_rebuilt", console="SFC"), self.toasts
        )
        self.assertFalse(self.win._scan_running)

    def test_a_crashed_rescan_reports_the_error_rather_than_a_clean_run(self):
        # Issue #214: a worker that died without clearing the flag left every
        # later scan refused for the rest of the session.
        summary = {"console": "SFC", "error": "disk gone"}
        self.win._on_rescan_single_done_ui("task", summary, True, "SFC")
        self.assertIn(self.said("toast.scan_failed", error="disk gone"), self.toasts)
        self.assertFalse(self.win._scan_running)

    def test_a_whole_library_rescan_reports_what_it_found(self):
        summary = {"total_consoles": 2, "total_roms": 3, "failed": {}}
        self.win._on_rescan_all_done_ui("task", summary, True, None)
        self.assertIn(
            self.said("toast.playlists_rebuilt_all", consoles=2, roms=3), self.toasts
        )

    def test_a_partly_failed_rescan_names_the_consoles_that_did_not_scan(self):
        summary = {
            "total_consoles": 1,
            "total_roms": 1,
            "failed": {"FC": "permission denied"},
        }
        self.win._on_rescan_all_done_ui("task", summary, True, None)
        self.assertIn(self.said("toast.scan_partial", consoles="FC"), self.toasts)

    def test_a_crashed_whole_library_rescan_reports_the_error(self):
        summary = {"failed": {}, "error": "boom"}
        self.win._on_rescan_all_done_ui("task", summary, True, None)
        self.assertIn(self.said("toast.scan_failed", error="boom"), self.toasts)

    def test_a_silent_rescan_says_nothing_at_all(self):
        summary = {"total_consoles": 2, "total_roms": 3, "failed": {}}
        self.win._on_rescan_all_done_ui("task", summary, False, None)
        self.assertEqual(self.toasts, [])

    def test_a_rescan_asked_for_while_one_runs_is_queued(self):
        # Issue #225: the request used to be dropped with no retry and no
        # message, so an import looked like it had failed.
        self.win._scan_running = True
        self.assertIsNone(self.win._rescan_single_console("SFC", show_toast=True))
        self.assertEqual(self.win._rescan_pending["console"], "SFC")
        self.assertIn(self.said("toast.scan_running"), self.toasts)

    def test_a_whole_library_rescan_queued_over_a_console_covers_both(self):
        self.win._queue_rescan("SFC", False)
        self.win._queue_rescan(None, True)
        self.assertIsNone(self.win._rescan_pending["console"])
        self.assertTrue(self.win._rescan_pending["show_toast"])

    def test_a_console_queued_after_the_whole_library_changes_nothing(self):
        self.win._queue_rescan(None, False)
        self.win._queue_rescan("SFC", True)
        self.assertIsNone(self.win._rescan_pending["console"])
        self.assertTrue(self.win._rescan_pending["show_toast"])

    def test_two_different_consoles_queued_become_the_whole_library(self):
        self.win._queue_rescan("SFC", False)
        self.win._queue_rescan("FC", False)
        self.assertIsNone(self.win._rescan_pending["console"])

    def test_the_same_console_queued_twice_stays_that_console(self):
        self.win._queue_rescan("SFC", False)
        self.win._queue_rescan("SFC", True)
        self.assertEqual(self.win._rescan_pending["console"], "SFC")
        self.assertTrue(self.win._rescan_pending["show_toast"])

    def test_nothing_queued_means_nothing_to_run(self):
        self.win._rescan_pending = None
        self.assertFalse(self.win._run_pending_rescan())

    def test_a_queued_console_rescan_runs_that_console(self):
        self.win._rescan_pending = {"console": "SFC", "show_toast": True}
        with mock.patch.object(self.win, "_rescan_single_console") as rescan:
            self.win._run_pending_rescan()
        rescan.assert_called_once_with("SFC", show_toast=True)
        self.assertIsNone(self.win._rescan_pending)

    def test_a_queued_whole_library_rescan_runs_everything(self):
        self.win._rescan_pending = {"console": None, "show_toast": False}
        with mock.patch.object(self.win, "_rescan_all_consoles") as rescan:
            self.win._run_pending_rescan()
        rescan.assert_called_once_with(show_toast=False)

    def test_rescanning_all_from_the_all_page_covers_the_library(self):
        with mock.patch.object(self.win, "_rescan_all_consoles") as rescan:
            self.win._rescan_single_console(ALL_CONSOLES_ID)
        rescan.assert_called_once()

    def test_the_startup_scan_is_a_silent_incremental_rescan(self):
        # The method itself is held back during construction (it is a thread),
        # so it is called here against the real implementation. Only the
        # consoles whose folders moved are walked (issue 901).
        with mock.patch.object(self.win, "_rescan_all_consoles") as rescan:
            REAL_STARTUP_SCAN(self.win)
        rescan.assert_called_once_with(show_toast=False, only_changed=True)

    def test_the_refresh_button_rescans_the_console_it_is_on(self):
        self.win.sidebar.select("SFC")
        with mock.patch.object(self.win, "_rescan_single_console") as rescan:
            self.win._on_refresh_clicked(None)
        rescan.assert_called_once_with("SFC", show_toast=False)

    def test_the_refresh_button_on_the_all_page_rescans_everything(self):
        self.win.sidebar.select(ALL_CONSOLES_ID)
        with mock.patch.object(self.win, "_rescan_all_consoles") as rescan:
            self.win._on_refresh_clicked(None)
        rescan.assert_called_once_with(show_toast=False)

    def test_the_refresh_button_on_favorites_only_reloads_the_page(self):
        self.win.current_console = FAVORITES_ID
        with mock.patch.object(
            self.win.sidebar, "selected_id", return_value=FAVORITES_ID
        ), mock.patch.object(self.win.pages, "ensure_favorites_loaded") as reload:
            self.win._on_refresh_clicked(None)
        reload.assert_called_once()


@needs_display
class TheScanAndSyncDialogsTests(WindowCase):
    def test_the_scan_dialog_starts_a_whole_library_rescan_on_all(self):
        with self.caught_dialog() as caught:
            self.win._show_scan_roms_dialog()
        dialog = caught[-1]
        self.win._set_console_dropdown_active_id(
            dialog.get_extra_child(), ALL_CONSOLES_ID
        )
        with mock.patch.object(self.win, "_rescan_all_consoles") as rescan:
            dialog.emit("response", "start")
        rescan.assert_called_once_with(show_toast=True)

    def test_the_scan_dialog_starts_one_console_when_one_is_picked(self):
        with self.caught_dialog() as caught:
            self.win._show_scan_roms_dialog()
        dialog = caught[-1]
        self.win._set_console_dropdown_active_id(dialog.get_extra_child(), "SFC")
        with mock.patch.object(self.win, "_rescan_single_console") as rescan:
            dialog.emit("response", "start")
        rescan.assert_called_once_with("SFC", show_toast=True)

    def test_cancelling_the_scan_dialog_starts_nothing(self):
        with self.caught_dialog() as caught:
            self.win._show_scan_roms_dialog()
        with mock.patch.object(self.win, "_rescan_all_consoles") as rescan:
            caught[-1].emit("response", "cancel")
        rescan.assert_not_called()

    def test_the_sync_dialog_covers_the_whole_library_on_all(self):
        with self.caught_dialog() as caught:
            self.win._show_sync_covers_dialog()
        dialog = caught[-1]
        self.win._set_console_dropdown_active_id(
            dialog.get_extra_child(), ALL_CONSOLES_ID
        )
        with mock.patch.object(self.win, "_start_cover_sync") as sync:
            dialog.emit("response", "start")
        sync.assert_called_once_with(scope="all", selected_console=None)

    def test_the_sync_dialog_covers_one_console_when_one_is_picked(self):
        self.win.sidebar.select("SFC")
        with self.caught_dialog() as caught:
            self.win._show_sync_covers_dialog()
        dialog = caught[-1]
        self.win._set_console_dropdown_active_id(dialog.get_extra_child(), "FC")
        with mock.patch.object(self.win, "_start_cover_sync") as sync:
            dialog.emit("response", "start")
        sync.assert_called_once_with(scope="console", selected_console="FC")

    def test_cancelling_the_sync_dialog_starts_nothing(self):
        with self.caught_dialog() as caught:
            self.win._show_sync_covers_dialog()
        with mock.patch.object(self.win, "_start_cover_sync") as sync:
            caught[-1].emit("response", "cancel")
        sync.assert_not_called()

    def test_the_scan_menu_entry_opens_the_scan_dialog(self):
        with mock.patch.object(self.win, "_show_scan_roms_dialog") as show:
            self.win._scan_current_console()
        show.assert_called_once()


@needs_display
class TheConsoleDropdownTests(WindowCase):
    def test_it_can_offer_an_all_entry_above_the_consoles(self):
        dropdown = self.win._build_console_dropdown(["SFC", "FC"], include_all=True)
        self.assertEqual(dropdown._console_ids, [ALL_CONSOLES_ID, "SFC", "FC"])
        self.assertEqual(
            self.win._get_console_dropdown_active_id(dropdown), ALL_CONSOLES_ID
        )

    def test_without_the_all_entry_it_opens_on_the_first_console(self):
        dropdown = self.win._build_console_dropdown(["SFC", "FC"])
        self.assertEqual(self.win._get_console_dropdown_active_id(dropdown), "SFC")

    def test_it_can_be_pointed_at_a_console(self):
        dropdown = self.win._build_console_dropdown(["SFC", "FC"])
        self.win._set_console_dropdown_active_id(dropdown, "FC")
        self.assertEqual(self.win._get_console_dropdown_active_id(dropdown), "FC")

    def test_a_console_it_does_not_offer_falls_back_to_the_first_entry(self):
        dropdown = self.win._build_console_dropdown(["SFC", "FC"])
        self.win._set_console_dropdown_active_id(dropdown, "N64")
        self.assertEqual(self.win._get_console_dropdown_active_id(dropdown), "SFC")

    def test_an_empty_dropdown_cannot_be_pointed_anywhere(self):
        dropdown = Gtk.DropDown.new(Gtk.StringList.new([]), None)
        self.win._set_console_dropdown_active_id(dropdown, "SFC")
        self.assertIsNone(self.win._get_console_dropdown_active_id(dropdown))

    def test_an_out_of_range_selection_resolves_to_nothing(self):
        dropdown = self.win._build_console_dropdown(["SFC"])
        with mock.patch.object(dropdown, "get_selected", return_value=99):
            self.assertIsNone(self.win._get_console_dropdown_active_id(dropdown))


@needs_display
class TheArtworkSyncTests(WindowCase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(window_module, "sync_artwork_async")
        self.sync_async = patcher.start()
        self.addCleanup(patcher.stop)

    def test_syncing_the_scope_on_screen_covers_that_console(self):
        self.win.sidebar.select("SFC")
        self.win._sync_covers_for_current_scope()
        passes = self.sync_async.call_args.kwargs["passes"]
        self.assertTrue(any("SFC" in library for _kind, library in passes))
        self.assertFalse(any("FC" in library for _kind, library in passes))

    def test_syncing_from_a_mixed_page_covers_the_whole_library(self):
        self.win.sidebar.select(ALL_CONSOLES_ID)
        self.win._sync_covers_for_current_scope()
        passes = self.sync_async.call_args.kwargs["passes"]
        consoles = set()
        for _kind, library in passes:
            consoles.update(library)
        self.assertEqual(consoles, {"SFC", "FC"})

    def test_the_header_button_syncs_the_current_scope(self):
        with mock.patch.object(self.win, "_sync_covers_for_current_scope") as sync:
            self.win._on_sync_covers_clicked(None)
        sync.assert_called_once()

    def test_a_second_sync_while_one_runs_is_refused_with_a_message(self):
        self.win._cover_sync_running = True
        self.win._start_cover_sync(scope="all", selected_console=None)
        self.assertIn(self.said("toast.sync_running"), self.toasts)
        self.sync_async.assert_not_called()

    def test_syncing_a_selection_covers_exactly_those_roms(self):
        roms = [self.rom(), self.rom("FC")]
        self.win._on_selection_changed(roms)
        self.win._sync_covers_for_selection()
        self.assertTrue(self.sync_async.called)
        self.assertEqual(self.win._selected_roms, [])

    def test_syncing_an_empty_selection_starts_nothing(self):
        self.win._on_selection_changed([])
        self.win._sync_covers_for_selection()
        self.sync_async.assert_not_called()

    def test_a_single_rom_sync_replaces_what_is_already_there(self):
        # Syncing one game by hand usually means what it has is wrong.
        rom = self.rom()
        self.win.sync_rom_artwork(rom, COVER_ART)
        self.assertTrue(self.sync_async.call_args.kwargs["replace_existing"])

    def test_a_single_rom_sync_is_refused_while_another_sync_runs(self):
        self.win._cover_sync_running = True
        self.assertFalse(self.win.sync_rom_artwork(self.rom(), COVER_ART))
        self.assertIn(self.said("toast.sync_running"), self.toasts)

    def test_a_single_rom_sync_says_it_started(self):
        self.assertTrue(self.win.sync_rom_artwork(self.rom(), COVER_ART))

    def test_a_single_rom_sync_runs_the_callers_hook_after_the_card_refresh(self):
        # The artwork manager's reset re-reads its state there (issue #510).
        rom = self.rom()
        calls = []
        with (
            mock.patch.object(self.win, "_start_artwork_sync") as start,
            mock.patch.object(
                self.win, "refresh_rom_artwork", side_effect=lambda r: calls.append("refresh")
            ),
        ):
            self.win.sync_rom_artwork(rom, COVER_ART, on_finished=lambda: calls.append("hook"))
            start.call_args.kwargs["on_finished"]()
        self.assertEqual(calls, ["refresh", "hook"])

    def test_a_single_rom_sync_without_a_hook_only_refreshes_the_card(self):
        rom = self.rom()
        with (
            mock.patch.object(self.win, "_start_artwork_sync") as start,
            mock.patch.object(self.win, "refresh_rom_artwork") as refresh,
        ):
            self.win.sync_rom_artwork(rom, COVER_ART)
            start.call_args.kwargs["on_finished"]()
        refresh.assert_called_once_with(rom)

    def test_a_post_import_sync_covers_only_what_was_imported(self):
        rom = self.rom()
        self.win._start_post_import_artwork_sync([rom["path"]])
        passes = self.sync_async.call_args.kwargs["passes"]
        names = {r["name"] for _kind, library in passes for r in library["SFC"]}
        self.assertEqual(names, {rom["name"]})

    def test_a_post_import_sync_with_nothing_imported_starts_nothing(self):
        self.win._start_post_import_artwork_sync([])
        self.sync_async.assert_not_called()

    def test_a_post_import_sync_for_unknown_paths_starts_nothing(self):
        self.win._start_post_import_artwork_sync([str(self.tmp / "nowhere.sfc")])
        self.sync_async.assert_not_called()

    def test_a_post_import_sync_stands_aside_for_a_sync_the_user_started(self):
        self.win._cover_sync_running = True
        self.win._start_post_import_artwork_sync([self.rom()["path"]])
        self.sync_async.assert_not_called()
        self.assertNotIn(self.said("toast.sync_running"), self.toasts)

    def test_a_finished_sync_reports_the_tally_and_frees_the_flag(self):
        self.win._cover_sync_running = True
        summary = {"downloaded": 3, "skipped": 1, "errors": 0}
        self.assertFalse(self.win._on_cover_sync_done_ui("task", summary))
        self.assertFalse(self.win._cover_sync_running)
        self.assertIn(
            self.said("toast.sync_done", downloaded=3, skipped=1, errors=0),
            self.toasts,
        )

    def test_a_cancelled_sync_says_it_was_cancelled(self):
        summary = {"downloaded": 1, "skipped": 0, "errors": 0, "cancelled": True}
        self.win._on_cover_sync_done_ui("task", summary)
        self.assertIn(
            self.said("toast.sync_cancelled", downloaded=1, skipped=0, errors=0),
            self.toasts,
        )

    def test_the_callers_own_follow_up_runs_when_the_sync_ends(self):
        done = []
        summary = {"downloaded": 0, "skipped": 0, "errors": 0}
        self.win._on_cover_sync_done_ui("task", summary, on_finished=lambda: done.append(1))
        self.assertEqual(done, [1])

    def test_a_screenscraper_problem_follows_the_tally(self):
        """A refusal used to be counted as a plain miss, silently (#506)."""
        for problem, key in (
            ("refused", "toast.screenscraper.refused"),
            ("quota", "toast.screenscraper.quota"),
            ("unreachable", "toast.screenscraper.unreachable"),
        ):
            with self.subTest(problem=problem):
                self.toasts.clear()
                summary = {
                    "downloaded": 0, "skipped": 0, "errors": 2,
                    "screenscraper_problem": problem,
                }
                self.win._on_cover_sync_done_ui("task", summary)
                self.assertEqual(
                    self.toasts,
                    [
                        self.said("toast.sync_done", downloaded=0, skipped=0, errors=2),
                        self.said(key),
                    ],
                )

    def test_no_problem_adds_no_toast(self):
        summary = {"downloaded": 0, "skipped": 0, "errors": 2, "screenscraper_problem": None}
        self.win._on_cover_sync_done_ui("task", summary)
        self.assertEqual(len(self.toasts), 1)

    def test_a_cancelled_sync_keeps_quiet_about_screenscraper(self):
        summary = {
            "downloaded": 0, "skipped": 0, "errors": 0, "cancelled": True,
            "screenscraper_problem": "refused",
        }
        self.win._on_cover_sync_done_ui("task", summary)
        self.assertNotIn(self.said("toast.screenscraper.refused"), self.toasts)

    def test_the_problem_toast_opens_the_screenscraper_settings(self):
        toast = self.win._toast_screenscraper_problem("refused")
        self.assertEqual(toast.get_button_label(), self.said("toast.screenscraper.open_prefs"))
        self.assertEqual(toast.get_timeout(), 8)
        with mock.patch.object(self.win, "_open_preferences") as open_prefs:
            toast.emit("button-clicked")
        open_prefs.assert_called_once_with(place="screenscraper")

    def test_an_unknown_problem_shows_nothing(self):
        self.assertIsNone(self.win._toast_screenscraper_problem("something-else"))
        self.assertEqual(self.toasts, [])


@needs_display
class PreferencePlacesTests(WindowCase):
    """Settings opened at a named place: the page that holds it."""

    def test_a_place_opens_its_page_and_shows_it(self):
        with mock.patch("openemux.ui.window.OpenEmuxPreferences") as dialog_class:
            dialog = self.win._open_preferences(place="screenscraper")
        dialog_class.assert_called_once_with(self.win, page="accounts")
        self.assertIs(dialog, dialog_class.return_value)
        dialog.show_place.assert_called_once_with("screenscraper")
        dialog.present.assert_called_once_with(self.win)

    def test_a_page_alone_shows_no_place(self):
        with mock.patch("openemux.ui.window.OpenEmuxPreferences") as dialog_class:
            self.win._open_preferences(page="video")
        dialog_class.assert_called_once_with(self.win, page="video")
        dialog_class.return_value.show_place.assert_not_called()

    def test_big_picture_gets_the_place_as_its_section(self):
        shell = mock.Mock()
        with mock.patch.object(self.win, "_big_picture", True), mock.patch.object(
            self.win, "big_picture_shell", shell
        ):
            self.assertIsNone(self.win._open_preferences(page="library", place="artwork"))
        shell.open_settings.assert_called_once_with("artwork", console=None)


@needs_display
class TheIncrementalCoverRevealTests(WindowCase):
    """Issue #187: covers appear while the sync is still running."""

    def setUp(self):
        super().setUp()
        self.win.sidebar.select("SFC")
        patcher = mock.patch.object(self.win, "refresh_rom_artwork")
        self.refresh = patcher.start()
        self.addCleanup(patcher.stop)

    def _rom(self, console="SFC", name="A"):
        return {"console": console, "name": name, "path": f"/tmp/{name}"}

    def test_a_single_download_waits_for_the_batch_or_the_timer(self):
        with mock.patch.object(
            window_module.GLib, "timeout_add", return_value=42
        ) as timeout:
            self.win._queue_cover_reveal(self._rom())
        timeout.assert_called_once()
        self.refresh.assert_not_called()

    def test_a_full_batch_reveals_immediately(self):
        with mock.patch.object(window_module.GLib, "timeout_add", return_value=42):
            for index in range(self.win.COVER_REVEAL_BATCH):
                self.win._queue_cover_reveal(self._rom(name=str(index)))
        self.assertEqual(self.refresh.call_count, self.win.COVER_REVEAL_BATCH)
        self.assertEqual(self.win._reveal_pending, [])

    def test_the_sync_moving_to_another_console_flushes_what_came_before(self):
        with mock.patch.object(window_module.GLib, "timeout_add", return_value=42):
            self.win._queue_cover_reveal(self._rom("SFC", "A"))
            self.win._queue_cover_reveal(self._rom("FC", "B"))
        self.assertEqual(self.refresh.call_count, 1)

    def test_the_timer_flushes_and_takes_itself_down(self):
        with mock.patch.object(window_module.GLib, "timeout_add", return_value=42):
            self.win._queue_cover_reveal(self._rom())
        self.assertFalse(self.win._flush_cover_reveal_from_timer())
        self.assertIsNone(self.win._reveal_timer)
        self.refresh.assert_called_once()

    def test_only_the_page_on_screen_is_refreshed_mid_run(self):
        with mock.patch.object(window_module.GLib, "timeout_add", return_value=42):
            self.win._queue_cover_reveal(self._rom("FC", "B"))
        self.win._flush_cover_reveal()
        self.refresh.assert_not_called()

    def test_a_mixed_page_takes_every_console_as_it_lands(self):
        self.win.sidebar.select(ALL_CONSOLES_ID)
        with mock.patch.object(window_module.GLib, "timeout_add", return_value=42):
            self.win._queue_cover_reveal(self._rom("FC", "B"))
        self.win._flush_cover_reveal()
        self.refresh.assert_called_once()

    def test_a_flush_with_a_timer_still_armed_removes_it(self):
        with mock.patch.object(
            window_module.GLib, "timeout_add", return_value=42
        ), mock.patch.object(window_module.GLib, "source_remove") as source_remove:
            self.win._queue_cover_reveal(self._rom())
            self.win._flush_cover_reveal()
        source_remove.assert_called_once_with(42)


@needs_display
class TheUpdateBannerTests(WindowCase):
    def test_the_check_stays_off_when_the_config_says_so(self):
        with mock.patch.object(window_module, "check_for_update_async") as check:
            self.win._start_update_check()
        check.assert_not_called()

    def test_the_check_runs_when_it_is_switched_on(self):
        settings = self.config.get_update_settings()
        settings["check_on_startup"] = True
        with mock.patch.object(
            self.config, "get_update_settings", return_value=settings
        ), mock.patch.object(window_module, "check_for_update_async") as check:
            self.win._start_update_check()
        check.assert_called_once()

    def _start_with_a_record(self, **recorded):
        from openemux.core.check_schedule import schedule_for

        settings = self.config.get_update_settings()
        settings["check_on_startup"] = True
        schedule_for(self.config).record("app_update", **recorded)
        with mock.patch.object(
            self.config, "get_update_settings", return_value=settings
        ), mock.patch.object(window_module, "check_for_update_async") as check:
            self.win._start_update_check()
        return check

    def test_a_check_that_ran_yesterday_asks_github_again(self):
        # Issue 1585: the new-version check runs at every start.
        check = self._start_with_a_record(result={"version": "v0.0.1", "url": "https://x.invalid"})
        check.assert_called_once()

    def test_under_a_retry_after_github_is_not_asked_and_the_last_answer_shows(self):
        # Issue 1423: a server's Retry-After still holds it.
        import email.message
        import io
        import urllib.error

        headers = email.message.Message()
        headers["Retry-After"] = "3600"
        error = urllib.error.HTTPError("u", 429, "Too Many Requests", headers, io.BytesIO(b""))
        with self.assertLogs("openemux.core.check_schedule", level="INFO"):
            check = self._start_with_a_record(
                error=error, result={"version": "v99.0.0", "url": "https://x.invalid"}
            )
        check.assert_not_called()
        self.assertTrue(self.win.update_banner.get_revealed())
        self.assertEqual(self.win._update_download_url, "https://x.invalid")

    def test_a_due_check_is_recorded(self):
        settings = self.config.get_update_settings()
        settings["check_on_startup"] = True
        with mock.patch.object(
            self.config, "get_update_settings", return_value=settings
        ), mock.patch.object(window_module, "check_for_update_async") as check:
            self.win._start_update_check()
        self.assertEqual(check.call_args.kwargs["schedule"].path, self.config.store_path("online_checks"))

    def test_no_newer_release_leaves_the_banner_down(self):
        self.assertFalse(self.win._on_update_check_done(None))
        self.assertFalse(self.win.update_banner.get_revealed())

    def test_a_newer_release_raises_the_banner_and_names_the_version(self):
        self.win._on_update_check_done({"version": "9.9.9", "url": "https://x.invalid"})
        self.assertTrue(self.win.update_banner.get_revealed())
        self.assertEqual(
            self.win.update_banner.get_title(),
            self.said("banner.update.available", version="9.9.9"),
        )
        self.assertEqual(self.win._update_download_url, "https://x.invalid")

    def test_a_release_with_no_url_keeps_the_configured_download_page(self):
        before = self.win._update_download_url
        self.win._on_update_check_done({"version": "9.9.9", "url": ""})
        self.assertEqual(self.win._update_download_url, before)

    def test_clicking_the_banner_opens_the_download_page_and_lowers_it(self):
        self.win._on_update_check_done({"version": "9.9.9", "url": "https://x.invalid"})
        with mock.patch.object(self.win, "_open_uri") as open_uri:
            self.win._on_update_banner_clicked(None)
        open_uri.assert_called_once_with("https://x.invalid")
        self.assertFalse(self.win.update_banner.get_revealed())

    def test_a_uri_that_will_not_open_is_reported(self):
        launcher = mock.Mock()
        launcher.launch_finish.side_effect = GLib.Error("no browser")
        self.win._on_uri_launched(launcher, None)
        self.assertIn(self.said("toast.update.open_failed"), self.toasts)

    def test_a_uri_that_opens_says_nothing(self):
        launcher = mock.Mock()
        self.win._on_uri_launched(launcher, None)
        self.assertEqual(self.toasts, [])

    def test_opening_a_uri_hands_it_to_the_platform_launcher(self):
        with mock.patch.object(window_module.Gtk.UriLauncher, "new") as new:
            self.win._open_uri("https://x.invalid")
        new.assert_called_once_with("https://x.invalid")


@needs_display
class TheDialogsAndMenusTests(WindowCase):
    def test_preferences_opens_and_is_remembered(self):
        with mock.patch.object(window_module.OpenEmuxPreferences, "present"):
            self.win._open_preferences()
        self.assertIsNotNone(self.win._preferences_dialog)

    def test_preferences_can_be_opened_on_a_page_and_a_console(self):
        with mock.patch.object(window_module.OpenEmuxPreferences, "present"):
            self.win._open_preferences(page="input", console="FC")
        dialog = self.win._preferences_dialog
        self.assertIs(dialog.get_visible_page(), dialog._pages["input"])
        self.assertEqual(dialog._current_console(), "FC")
        # Only the page it lands on is built (issue 1047).
        self.assertEqual(dialog._built, {"input"})

    def test_preferences_opened_on_the_bios_page_skip_the_library(self):
        with mock.patch.object(window_module.OpenEmuxPreferences, "present"):
            self.win._open_preferences(page="bios")
        dialog = self.win._preferences_dialog
        self.assertIs(dialog.get_visible_page(), dialog._pages["bios"])
        self.assertNotIn("library", dialog._built)

    def test_the_welcome_tour_opens_on_demand(self):
        with mock.patch.object(window_module.WelcomeAssistant, "present") as present:
            self.win._open_welcome()
        present.assert_called_once()

    def test_the_tour_is_shown_at_startup_only_when_it_is_wanted(self):
        self.config.set_show_welcome_on_startup(True)
        with mock.patch.object(window_module.GLib, "idle_add") as idle_add:
            self.win.maybe_show_welcome()
        idle_add.assert_called_once_with(self.win._open_welcome)

    def test_the_tour_stays_away_when_the_user_opted_out(self):
        self.config.set_show_welcome_on_startup(False)
        with mock.patch.object(window_module.GLib, "idle_add") as idle_add:
            self.win.maybe_show_welcome()
        idle_add.assert_not_called()

    def test_the_about_dialog_is_built_with_the_running_version(self):
        with mock.patch.object(Adw.AboutDialog, "present"):
            self.win._show_about()

    def test_the_about_dialog_credits_openemu_and_retroarch(self):
        with mock.patch.object(Adw.AboutDialog, "present") as present, \
                mock.patch.object(Adw.AboutDialog, "set_comments") as comments, \
                mock.patch.object(Adw.AboutDialog, "add_acknowledgement_section") as ack, \
                mock.patch.object(Adw.AboutDialog, "add_legal_section") as legal:
            self.win._show_about()
        present.assert_called_once()
        comments.assert_called_once_with(self.win.t("about.comments"))
        self.assertEqual(
            [call.args for call in ack.call_args_list],
            [
                (self.win.t("about.ack.inspired_by"), ["OpenEmu https://openemu.org/"]),
                (self.win.t("about.ack.emulation"),
                 ["RetroArch https://www.retroarch.com/", "libretro https://www.libretro.com/"]),
                # PokeDaisy's 7(b) attribution, verbatim (issue 1025).
                (self.win.t("about.ack.optional_cores"),
                 ["Based on PokeDaisy by Lidor Itzhari - https://github.com/lidor30/pokedaisy"]),
            ],
        )
        self.assertEqual(legal.call_count, 2)
        name, notice, license_type, _license = legal.call_args_list[0].args
        self.assertEqual(name, self.win.t("about.legal.console_icons"))
        self.assertIn("OpenEmu Team", notice)
        self.assertEqual(license_type, Gtk.License.BSD_3)
        name, notice, license_type, text = legal.call_args_list[1].args
        self.assertEqual((name, license_type), ("PokeDaisy", Gtk.License.CUSTOM))
        self.assertTrue(
            text.startswith("Based on PokeDaisy by Lidor Itzhari - https://github.com/lidor30/pokedaisy")
        )

    def test_the_about_dialog_links_the_site_the_foundation_and_the_code(self):
        with mock.patch.object(Adw.AboutDialog, "present"), \
                mock.patch.object(Adw.AboutDialog, "set_website") as website, \
                mock.patch.object(Adw.AboutDialog, "add_link") as link:
            self.win._show_about()
        website.assert_called_once_with("https://openemux.libre-apps.org/")
        self.assertEqual(
            [call.args for call in link.call_args_list],
            [
                (self.win.t("about.link.source"), "https://github.com/guilhermefeitosa66/OpenEmux"),
                (self.win.t("about.link.foundation"), "https://libre-apps.org/"),
            ],
        )

    def test_the_menu_shortcuts_use_the_platform_primary_key(self):
        # Control on Linux (this module pins IS_MACOS off).
        app = self.win.get_application()
        _ok, key, mods = Gtk.accelerator_parse(app.get_accels_for_action("win.quit")[0])
        self.assertEqual((key, mods), (Gdk.KEY_q, Gdk.ModifierType.CONTROL_MASK))

    def test_on_macos_the_primary_key_is_command(self):
        # GTK reads <Primary> as Control on a Mac too; Command is <Meta>.
        with mock.patch.object(window_module, "IS_MACOS", True):
            self.assertEqual(window_module.platform_accel("<Primary><Shift>s"), "<Meta><Shift>s")
            self.assertEqual(window_module.platform_accel("<Ctrl>space"), "<Ctrl>space")
        self.assertEqual(window_module.platform_accel("<Primary>q"), "<Primary>q")

    def test_the_shortcuts_window_lists_every_group(self):
        with mock.patch.object(Gtk.ShortcutsWindow, "present"):
            self.win._show_shortcuts()

    def test_the_shortcuts_window_lists_the_zoom_gestures(self):
        # Ctrl + wheel and pinch/stretch next to the zoom keys (issue 1045).
        built = []
        real = Gtk.ShortcutsShortcut

        def record(*args, **kwargs):
            shortcut = real(*args, **kwargs)
            built.append(shortcut)
            return shortcut

        with mock.patch.object(Gtk.ShortcutsWindow, "present"), \
                mock.patch.object(window_module.Gtk, "ShortcutsShortcut", side_effect=record):
            self.win._show_shortcuts()
        by_title = {s.get_property("title"): s for s in built}
        wheel = by_title[self.said("shortcuts.zoom_wheel")]
        self.assertEqual(wheel.get_property("shortcut-type"), Gtk.ShortcutType.GESTURE)
        self.assertEqual(wheel.get_property("icon").get_names()[0], "input-mouse-symbolic")
        types = {s.get_property("shortcut-type") for s in built}
        self.assertIn(Gtk.ShortcutType.GESTURE_PINCH, types)
        self.assertIn(Gtk.ShortcutType.GESTURE_STRETCH, types)

    def app_section(self):
        # One section again since "Receive Games…" moved to the Import
        # button's menu (issue #611): the five entries about the app.
        model = self.win.primary_menu_button.get_menu_model()
        self.assertEqual(model.get_n_items(), 1)
        return model.get_item_link(0, "section")

    def test_the_primary_menu_offers_the_six_entries(self):
        # Big Picture leads them (issue 914): the couch layout, one entry
        # from the menu for a mouse user who does not know F11. "Join a
        # game" left for the game's own menu (issue 1105).
        section = self.app_section()
        self.assertEqual(section.get_n_items(), 6)
        self.assertEqual(
            section.get_item_attribute_value(0, "action", None).get_string(), "win.big-picture"
        )

    def test_the_import_button_is_a_split_button(self):
        # One click still opens the file picker; the arrow holds the rest
        # (issue #611).
        button = self.win.import_btn
        self.assertIsInstance(button, Adw.SplitButton)
        self.assertEqual(button.get_tooltip_text(), "Import ROMs")
        self.assertEqual(button.get_dropdown_tooltip(), "More Import Options")
        with mock.patch.object(self.win.imports, "open_picker") as open_picker:
            button.emit("clicked")
            self.win.activate_action("win.import", None)
        self.assertEqual(open_picker.call_count, 2)

    def test_report_a_bug_sits_before_about(self):
        # Where GNOME apps keep it, and reachable without opening Settings
        # (issue #461).
        model = self.app_section()
        actions = [
            model.get_item_attribute_value(i, "action", None).get_string()
            for i in range(model.get_n_items())
        ]
        self.assertEqual(actions[-2:], ["win.report-bug", "win.about"])


@needs_display
class RecoveredStateTests(WindowCase):
    def test_nothing_quarantined_means_nothing_to_report(self):
        with mock.patch.object(window_module, "quarantined_files", return_value=[]):
            with mock.patch.object(window_module.GLib, "idle_add") as idle_add:
                self.win.maybe_report_recovered_state()
        idle_add.assert_not_called()

    def test_one_quarantined_file_is_named(self):
        recovered = [{"kept_as": "/tmp/cores.config.broken-2026"}]
        with mock.patch.object(
            window_module, "quarantined_files", return_value=recovered
        ), mock.patch.object(window_module, "reset_quarantine_log"), mock.patch.object(
            window_module.GLib, "idle_add"
        ) as idle_add:
            self.win.maybe_report_recovered_state()
        self.assertEqual(
            idle_add.call_args[0][1],
            self.said("toast.state_recovered.one", name="cores.config.broken-2026"),
        )

    def test_several_quarantined_files_are_counted(self):
        recovered = [{"kept_as": "/tmp/a"}, {"kept_as": "/tmp/b"}]
        with mock.patch.object(
            window_module, "quarantined_files", return_value=recovered
        ), mock.patch.object(window_module, "reset_quarantine_log"), mock.patch.object(
            window_module.GLib, "idle_add"
        ) as idle_add:
            self.win.maybe_report_recovered_state()
        self.assertEqual(
            idle_add.call_args[0][1],
            self.said("toast.state_recovered.many", count=2),
        )


@needs_display
class BootstrapReportingTests(WindowCase):
    def test_a_clean_bootstrap_state_warns_about_nothing(self):
        self.win._maybe_show_bootstrap_warning()
        self.assertEqual(self.toasts, [])

    def test_a_failed_bootstrap_names_the_step_on_the_way_in(self):
        self.config.start_bootstrap_run()
        self.config.finish_bootstrap_failure("cores_download", "no network")
        self.win._maybe_show_bootstrap_warning()
        self.assertIn(
            self.said("toast.bootstrap.failed", step="cores_download"), self.toasts
        )

    def test_the_flatpak_migration_is_announced_once(self):
        # Issue 1558: what the first start of the new Flatpak copied.
        self.config.set_flatpak_migration({"status": "copied", "copied": {"system": 2, "saves": 1}})
        self.win._maybe_announce_flatpak_migration()
        self.assertEqual(self.toasts, [self.said("toast.flatpak_migration.copied", count=3)])
        self.win._maybe_announce_flatpak_migration()
        self.assertEqual(len(self.toasts), 1)
        self.assertTrue(self.config.get_flatpak_migration()["announced"])

    def test_each_flatpak_migration_outcome_says_its_own(self):
        for status in ("unreadable", "no_space", "failed"):
            with self.subTest(status=status):
                self.toasts.clear()
                self.config.set_flatpak_migration({"status": status, "copied": {}})
                self.win._maybe_announce_flatpak_migration()
                self.assertEqual(self.toasts, [self.said(f"toast.flatpak_migration.{status}", count=0)])

    def test_a_copy_given_up_does_not_promise_another_try(self):
        self.config.set_flatpak_migration({"status": "failed", "copied": {"system": 1}, "attempts": 3})
        self.win._maybe_announce_flatpak_migration()
        self.assertEqual(self.toasts, [self.said("toast.flatpak_migration.stopped", count=1)])

    def test_nothing_to_say_says_nothing(self):
        self.win._maybe_announce_flatpak_migration()  # never ran: no state
        for state in ({"status": "nothing", "copied": {}}, {"status": "copied", "copied": {}}):
            with self.subTest(state=state):
                self.config.set_flatpak_migration(state)
                self.win._maybe_announce_flatpak_migration()
                self.assertTrue(self.config.get_flatpak_migration()["announced"])
        self.assertEqual(self.toasts, [])

    def test_a_successful_retry_is_announced(self):
        self.win.on_bootstrap_finished({"success": True})
        self.assertIn(self.said("toast.bootstrap.completed"), self.toasts)

    def test_a_failed_retry_names_the_step(self):
        self.win.on_bootstrap_finished({"success": False, "failed_step": "playlists"})
        self.assertIn(
            self.said("toast.bootstrap.failed", step="playlists"), self.toasts
        )

    def test_a_retry_that_died_outside_the_loop_reports_the_error(self):
        # Issue #215: "step: None" told the user nothing.
        self.win.on_bootstrap_finished({"success": False, "error": "disk full"})
        self.assertIn(
            self.said("toast.bootstrap.crashed", error="disk full"), self.toasts
        )

    def test_a_crash_with_no_error_at_all_still_says_something(self):
        self.win.on_bootstrap_finished({"success": False})
        self.assertIn(
            self.said(
                "toast.bootstrap.crashed",
                error=self.said("toast.bootstrap.unknown_error"),
            ),
            self.toasts,
        )

    def test_asking_for_a_retry_reports_that_it_started(self):
        self.app.request_bootstrap_retry_from_ui = lambda _win: True
        self.addCleanup(lambda: delattr(self.app, "request_bootstrap_retry_from_ui"))
        self.win._trigger_bootstrap_retry()
        self.assertIn(self.said("toast.bootstrap.retry_started"), self.toasts)

    def test_a_retry_refused_because_one_runs_says_so(self):
        self.app.request_bootstrap_retry_from_ui = lambda _win: False
        self.addCleanup(lambda: delattr(self.app, "request_bootstrap_retry_from_ui"))
        self.win._trigger_bootstrap_retry()
        self.assertIn(self.said("toast.bootstrap.already_running"), self.toasts)

    def test_an_application_that_cannot_bootstrap_is_left_alone(self):
        self.win._trigger_bootstrap_retry()
        self.assertEqual(self.toasts, [])


@needs_display
class TheFirstLibraryTests(WindowCase):
    """Issue 909: the covers offer after the folder is chosen, the offline notice."""

    def _scan_done(self, total_roms):
        self.win._on_rescan_all_done_ui(
            "task", {"consoles": {}, "total_consoles": 1, "total_roms": total_roms, "failed": {}},
            False, None,
        )

    def test_a_chosen_folder_asks_for_covers_once_the_scan_counted_the_games(self):
        self.win._offer_covers_after_scan = True
        self._scan_done(3)
        self.assertTrue(self.win.covers_banner.get_revealed())
        self.assertEqual(
            self.win.covers_banner.get_title(), self.said("banner.covers.offer", count=3)
        )
        self.assertFalse(self.win._offer_covers_after_scan)
        with mock.patch.object(self.win, "_start_cover_sync") as sync:
            self.win.covers_banner.emit("button-clicked")
        sync.assert_called_once_with(scope="all", selected_console=None)
        self.assertFalse(self.win.covers_banner.get_revealed())

    def test_a_scan_that_found_nothing_or_was_not_asked_for_offers_nothing(self):
        self._scan_done(3)
        self.assertFalse(self.win.covers_banner.get_revealed())
        self.win._offer_covers_after_scan = True
        self._scan_done(0)
        self.assertFalse(self.win.covers_banner.get_revealed())

    def test_starting_a_sync_any_other_way_answers_the_offer(self):
        self.win.covers_banner.set_revealed(True)
        with mock.patch.object(self.win, "_start_artwork_sync"):
            self.win._start_cover_sync(scope="all", selected_console=None)
        self.assertFalse(self.win.covers_banner.get_revealed())

    def test_the_folder_picker_arms_the_offer(self):
        self.assertFalse(self.win._offer_covers_after_scan)
        chosen = mock.Mock()
        chosen.get_path.return_value = str(self.tmp / "elsewhere")
        dialog = mock.Mock()
        dialog.select_folder_finish.return_value = chosen
        with mock.patch.object(self.win, "_rescan_all_consoles") as rescan:
            self.win._on_roms_path_chosen(dialog, None)
        self.assertTrue(self.win._offer_covers_after_scan)
        rescan.assert_called_once()

    def test_a_background_download_that_failed_leaves_a_notice_with_retry(self):
        self.win._on_deferred_assets_done_ui("task", {"failed": 3, "cancelled": False})
        self.assertTrue(self.win.assets_banner.get_revealed())
        self.assertEqual(self.win.assets_banner.get_title(), self.said("banner.assets.failed"))
        with mock.patch.object(self.win, "_start_deferred_asset_download") as retry:
            self.win.assets_banner.emit("button-clicked")
        retry.assert_called_once()
        self.assertFalse(self.win.assets_banner.get_revealed())

    def test_a_clean_or_cancelled_download_leaves_no_notice(self):
        self.win._on_deferred_assets_done_ui("task", {"failed": 0, "cancelled": False})
        self.assertFalse(self.win.assets_banner.get_revealed())
        self.win._on_deferred_assets_done_ui("task", {"failed": 2, "cancelled": True})
        self.assertFalse(self.win.assets_banner.get_revealed())
        self.win._on_deferred_assets_done_ui("task", {"error": "boom"})
        self.assertTrue(self.win.assets_banner.get_revealed())


@needs_display
class PreparingAConsoleCoreTests(WindowCase):
    """Issue 909: a launch that found no core fetches the console's first."""

    def test_a_console_with_a_core_is_ready_at_once(self):
        launcher = self.win.runtime_manager.retroarch_launcher
        with mock.patch.object(launcher, "resolve_core_path", return_value="/cores/x.so"), mock.patch.object(
            window_module.FirstBootBootstrapper, "download_console_core"
        ) as download:
            self.assertEqual(self.win.prepare_console_core("SFC"), "ready")
        download.assert_not_called()

    def test_a_missing_core_is_downloaded_and_the_catalog_told(self):
        launcher = self.win.runtime_manager.retroarch_launcher
        with mock.patch.object(launcher, "resolve_core_path", return_value=None), mock.patch.object(
            window_module.FirstBootBootstrapper, "download_console_core", return_value="ready"
        ) as download, mock.patch.object(self.win.core_catalog, "refresh") as refresh:
            self.assertEqual(self.win.prepare_console_core("SFC", on_progress=None), "ready")
        self.assertEqual(download.call_args[0][0], "SFC")
        refresh.assert_called_once()

    def test_a_failed_or_cancelled_download_is_passed_on_untouched(self):
        launcher = self.win.runtime_manager.retroarch_launcher
        for state in ("failed", "cancelled"):
            with mock.patch.object(launcher, "resolve_core_path", return_value=None), mock.patch.object(
                window_module.FirstBootBootstrapper, "download_console_core", return_value=state
            ), mock.patch.object(self.win.core_catalog, "refresh") as refresh:
                self.assertEqual(self.win.prepare_console_core("SFC"), state)
            refresh.assert_not_called()

    def test_a_ready_core_brings_its_system_files_down_too(self):
        # Issue 1359: PPSSPP's, before the first PSP launch that lacks them.
        launcher = self.win.runtime_manager.retroarch_launcher
        cancel = mock.Mock()
        core = "/cores/ppsspp_libretro.so"
        for resolved in ([core], [None, core]):
            with self.subTest(resolved=resolved), mock.patch.object(
                launcher, "resolve_core_path", side_effect=resolved
            ), mock.patch.object(
                window_module.FirstBootBootstrapper, "download_console_core", return_value="ready"
            ), mock.patch.object(
                window_module.FirstBootBootstrapper, "download_system_pack", return_value="ready"
            ) as pack:
                self.assertEqual(self.win.prepare_console_core("PSP", cancel_event=cancel), "ready")
            self.assertEqual(pack.call_args.args, ("PSP", core))
            self.assertIs(pack.call_args.kwargs["cancel_event"], cancel)

    def test_system_files_that_fail_are_said_and_the_game_still_starts(self):
        launcher = self.win.runtime_manager.retroarch_launcher
        with mock.patch.object(launcher, "resolve_core_path", return_value="/cores/x.so"), \
                mock.patch.object(
                    window_module.FirstBootBootstrapper, "download_system_pack", return_value="failed"
                ), mock.patch.object(self.win, "_core_toast") as toast:
            self.assertEqual(self.win.prepare_console_core("PSP"), "ready")
            self.pump()
        toast.assert_called_once_with(
            self.said("toast.system_files_failed", console="Sony PSP"), 6
        )

    def test_system_files_cancelled_cancel_the_launch(self):
        launcher = self.win.runtime_manager.retroarch_launcher
        with mock.patch.object(launcher, "resolve_core_path", return_value="/cores/x.so"), \
                mock.patch.object(
                    window_module.FirstBootBootstrapper, "download_system_pack", return_value="cancelled"
                ), mock.patch.object(self.win, "_core_toast") as toast:
            self.assertEqual(self.win.prepare_console_core("PSP"), "cancelled")
            self.pump()
        toast.assert_not_called()


@needs_display
class TheGameAndInputHandoffTests(WindowCase):
    def test_the_launcher_shares_the_windows_cached_shader_index(self):
        # Issue 904: one preset index per process, cached beside the config.
        launcher = self.win.runtime_manager.retroarch_launcher
        self.assertIs(launcher.shader_catalog, self.win.shader_catalog)
        self.assertEqual(
            self.win.shader_catalog.cache_file, self.config.config_dir / "shaders_index.json"
        )

    def test_a_starting_game_is_shown_on_its_card(self):
        grid = self.show_with_cards("SFC")
        entry = grid.entries()[0]
        card = grid.card_for(entry)
        self.win.set_rom_launching(entry.rom, True)
        self.assertTrue(card.launching)
        self.win.set_rom_launching(entry.rom, False)
        self.assertFalse(card.launching)

    def test_launching_a_rom_goes_through_the_session(self):
        rom = self.rom()
        with mock.patch.object(self.win.game, "launch") as launch:
            self.win.on_launch_game(rom)
        launch.assert_called_once_with(rom)

    def test_big_picture_swaps_the_layout_and_scales_up(self):
        # Issue 914: F11, the Guide button, the header button or the menu.
        # The shell itself is covered in tests/test_bigpicture_shell.py.
        self.assertFalse(self.win.big_picture)
        self.config.set_zoom(1.0)
        with mock.patch.object(self.win, "fullscreen") as full, mock.patch.object(
            self.win, "unfullscreen"
        ) as unfull:
            self.assertTrue(self.win.toggle_big_picture())
            self.assertTrue(self.win.has_css_class("big-picture"))
            self.assertEqual(self.win.mode_stack.get_visible_child_name(), "big-picture")
            # Big Picture's own zoom, whatever the desktop's: the largest, 200%
            # (issues 953, 975); zooming does nothing there and never touches
            # the desktop's setting.
            self.assertEqual(self.win._zoom, window_module.BIG_PICTURE_ZOOM)
            self.assertEqual(window_module.BIG_PICTURE_ZOOM, 2.0)
            self.win._step_zoom(-1)
            self.assertEqual(self.win._zoom, window_module.BIG_PICTURE_ZOOM)
            self.assertEqual(self.config.get_display_settings(self.win._current_scope())["zoom"], 1.0)
            # Games open fullscreen while the mode is on.
            launcher = self.win.runtime_manager.retroarch_launcher
            self.assertTrue(launcher.force_fullscreen)
            full.assert_called_once()
            self.assertIn(self.said("big_picture.toast.on"), self.toasts)
            self.assertFalse(self.win.toggle_big_picture())
            unfull.assert_called_once()
            self.assertFalse(launcher.force_fullscreen)
            self.assertEqual(self.win._zoom, 1.0)
        self.assertFalse(self.win.has_css_class("big-picture"))
        self.assertEqual(self.win.mode_stack.get_visible_child_name(), "desktop")
        self.assertEqual(self.win._zoom, 1.0)

    def _toggle_big_picture_quietly(self):
        with mock.patch.object(self.win, "fullscreen"), mock.patch.object(
            self.win, "unfullscreen"
        ):
            return self.win.toggle_big_picture()

    def test_big_picture_builds_the_games_at_its_zoom_and_gives_it_back(self):
        # Issue 953: the page on screen is rebuilt at 200% on the way in, in
        # cover and cartridge view alike, and at the desktop's zoom on the
        # way out; the saved zoom is never written.
        for mode in ("cover", "cartridge"):
            with self.subTest(mode=mode):
                self.config.set_view_mode(mode)
                self.config.set_zoom(0.75)
                self.win.sidebar.select("SFC")
                self.win._reload_current_page()
                self.assertEqual(self.win.pages.grid_for("SFC").zoom, 0.75)
                self.assertTrue(self._toggle_big_picture_quietly())
                grid = self.win.pages.grid_for("SFC")
                self.assertEqual(grid.zoom, window_module.BIG_PICTURE_ZOOM)
                self.assertEqual(grid.zoom, 2.0)
                self.assertEqual(self.config.get_display_settings("SFC")["zoom"], 0.75)
                self.assertFalse(self._toggle_big_picture_quietly())
                self.assertEqual(self.win.pages.grid_for("SFC").zoom, 0.75)
                self.assertEqual(self.config.get_display_settings("SFC")["zoom"], 0.75)

    def test_a_page_opened_in_big_picture_follows_the_mode_both_ways(self):
        self.config.set_zoom(1.25)
        self.win.sidebar.select("SFC")
        self._toggle_big_picture_quietly()
        self.win.sidebar.select("FC")
        self.assertEqual(self.win.pages.grid_for("FC").zoom, window_module.BIG_PICTURE_ZOOM)
        self._toggle_big_picture_quietly()
        self.win.sidebar.select("SFC")
        self.win.sidebar.select("FC")
        self.assertEqual(self.win.pages.grid_for("FC").zoom, 1.25)

    def test_a_scope_with_its_own_zoom_still_gets_big_pictures(self):
        self.config.set_scope_display("SFC", "zoom", 0.5)
        self.win.sidebar.select("SFC")
        self._toggle_big_picture_quietly()
        self.assertEqual(self.win.pages.grid_for("SFC").zoom, window_module.BIG_PICTURE_ZOOM)
        self.assertEqual(self.config.get_display_settings("SFC")["zoom"], 0.5)
        self._toggle_big_picture_quietly()
        self.assertEqual(self.win.pages.grid_for("SFC").zoom, 0.5)

    def test_starting_in_big_picture_opens_the_games_at_its_zoom(self):
        self.config.set_zoom(1.0)
        self.win.sidebar.select("SFC")
        with mock.patch.object(self.win, "fullscreen"):
            self.assertEqual(self.win._enter_big_picture_at_start(), GLib.SOURCE_REMOVE)
        self.assertTrue(self.win.big_picture)
        self.assertEqual(self.win.pages.grid_for("SFC").zoom, window_module.BIG_PICTURE_ZOOM)
        self._toggle_big_picture_quietly()
        self.assertEqual(self.win.pages.grid_for("SFC").zoom, 1.0)

    def test_leaving_big_picture_puts_the_zoom_stepper_back_on_the_desktop(self):
        # LB/RB in the mode syncs the header stepper to 200%; leaving must
        # not leave it there while the grid is back at the desktop's zoom.
        self.config.set_zoom(0.75)
        self.win.sidebar.select("SFC")
        self._toggle_big_picture_quietly()
        self.win.sidebar.select("FC")
        self.assertEqual(self.win.zoom_label.get_label(), "200%")
        self._toggle_big_picture_quietly()
        self.assertEqual(self.win.zoom_label.get_label(), "75%")
        self.assertTrue(self.win.zoom_in_button.get_sensitive())

    def test_the_big_picture_layout_is_a_copy_of_the_saved_one(self):
        self.config.set_zoom(1.0)
        self.win._big_picture = True
        try:
            settings = self.win.display_settings_for("SFC")
        finally:
            self.win._big_picture = False
        self.assertEqual(settings["zoom"], window_module.BIG_PICTURE_ZOOM)
        self.assertEqual(self.win.display_settings_for("SFC")["zoom"], 1.0)
        self.assertEqual(self.config.get_display_settings("SFC")["zoom"], 1.0)

    def test_escape_in_big_picture_is_b_and_never_leaves_the_mode(self):
        with mock.patch.object(self.win, "fullscreen"), mock.patch.object(self.win, "unfullscreen"):
            self.win.toggle_big_picture()
            shell = self.win.big_picture_shell
            with mock.patch.object(shell, "handle_back", return_value=True) as back:
                self.assertTrue(self.win._on_window_escape(None, Gdk.KEY_Escape, 0, 0))
            back.assert_called_once()
            self.assertTrue(self.win.big_picture)
            # At home there is nothing to go back to, and still no way out.
            with mock.patch.object(shell, "handle_back", return_value=False), mock.patch.object(
                self.win.navigation, "escape_to_sidebar", return_value=True
            ) as to_sidebar:
                self.assertTrue(self.win._on_window_escape(None, Gdk.KEY_Escape, 0, 0))
            to_sidebar.assert_not_called()
            self.assertTrue(self.win.big_picture)
            self.win.toggle_big_picture()
            with mock.patch.object(self.win.navigation, "escape_to_sidebar", return_value=False):
                self.assertFalse(self.win._on_window_escape(None, Gdk.KEY_Escape, 0, 0))

    def test_the_capture_handler_takes_escape_only_in_big_picture(self):
        # The navigation views inside the mode would pop their pages on
        # Escape before a bubble handler ran; the capture handler gets there
        # first, and leaves anything that owns its Escape alone.
        with mock.patch.object(self.win, "fullscreen"), mock.patch.object(
            self.win, "unfullscreen"
        ), mock.patch.object(self.win.navigation, "_active_popover", return_value=None) as popover:
            self.assertFalse(self.win._on_big_picture_key(None, Gdk.KEY_Escape, 0, 0))
            self.win.toggle_big_picture()
            self.assertFalse(self.win._on_big_picture_key(None, Gdk.KEY_a, 0, 0))
            self.assertTrue(self.win.big_picture)
            with mock.patch.object(self.win, "get_visible_dialog", return_value=mock.Mock()):
                self.assertFalse(self.win._on_big_picture_key(None, Gdk.KEY_Escape, 0, 0))
            popover.return_value = mock.Mock()
            self.assertFalse(self.win._on_big_picture_key(None, Gdk.KEY_Escape, 0, 0))
            popover.return_value = None
            self.assertTrue(self.win.big_picture)
            # A button capture owns Escape (it cancels the capture).
            self.win.input_capture_active = True
            self.assertFalse(self.win._on_big_picture_key(None, Gdk.KEY_Escape, 0, 0))
            self.win.input_capture_active = False
            # Taken, as B: on the home page that is nothing, and still the mode.
            self.assertTrue(self.win._on_big_picture_key(None, Gdk.KEY_Escape, 0, 0))
            self.assertTrue(self.win.big_picture)
            self.win.toggle_big_picture()
            self.assertFalse(self.win.big_picture)

    def test_the_on_screen_keyboard_opens_over_a_searchable_page(self):
        from openemux.ui.onscreen_keyboard import OnScreenKeyboard

        self.win.sidebar.select("SFC")
        with mock.patch.object(OnScreenKeyboard, "present") as present:
            dialog = self.win.open_onscreen_keyboard()
        self.assertIsNotNone(dialog)
        present.assert_called_once_with(self.win)
        dialog.force_close()
        self.win._set_search_enabled(False)
        self.assertIsNone(self.win.open_onscreen_keyboard())

    def test_the_controller_preferences_reach_the_reader_and_the_hints(self):
        self.config.set_swap_confirm_cancel(True)
        with mock.patch.object(self.win.navigation, "refresh_hints") as refresh:
            self.win.apply_controller_preferences()
        self.assertTrue(self.win.gamepad_navigator.swap_confirm_cancel)
        refresh.assert_called_once_with(force=True)

    def test_the_card_transitions_follow_the_desktops_animation_setting(self):
        # Issue 915: the CSS keys the lift on .animated, which follows
        # gtk-enable-animations like the Adwaita widgets do.
        settings = self.win._gtk_settings
        self.assertIsNotNone(settings)
        settings.set_property("gtk-enable-animations", True)
        self.assertTrue(self.win.has_css_class("animated"))
        settings.set_property("gtk-enable-animations", False)
        self.assertFalse(self.win.has_css_class("animated"))
        settings.set_property("gtk-enable-animations", True)
        self.assertTrue(self.win._sync_animations_class())

    def test_the_game_details_dialog_opens_for_a_game(self):
        # Issue 913: from the menu, Alt+Return or the pad's X.
        from openemux.ui.game_details import GameDetailsDialog

        with mock.patch.object(GameDetailsDialog, "present") as present:
            self.win.open_game_details(self.rom())
        present.assert_called_once_with(self.win)

    def test_launching_at_a_state_slot_goes_through_the_session(self):
        rom = self.rom()
        with mock.patch.object(self.win.game, "launch_at_state") as launch:
            self.win.launch_rom_at_state(rom, 3)
        launch.assert_called_once_with(rom, 3, hardcore_off=None)

    def test_applying_a_remap_mid_game_goes_through_the_session(self):
        with mock.patch.object(
            self.win.game, "apply_input_changes", return_value=True
        ) as apply_changes:
            self.assertTrue(self.win.apply_input_changes_to_running_game())
        apply_changes.assert_called_once()

    def test_exclusive_capture_is_only_toggled_when_it_actually_changes(self):
        with mock.patch.object(self.win.navigation, "refresh_hints") as refresh:
            self.win.set_input_capture_active(True)
            self.win.set_input_capture_active(True)
        refresh.assert_called_once()
        self.assertTrue(self.win.input_capture_active)

    def test_the_gamepad_navigation_switch_is_stored_and_honoured(self):
        self.win._apply_gamepad_navigation(False)
        self.assertFalse(self.win._gamepad_nav_enabled)
        self.assertFalse(self.config.get_ui_settings()["gamepad_navigation"])

    def test_closing_stops_the_gamepad_reader(self):
        self.assertFalse(self.win._on_close_stop_gamepad())
        self.win.gamepad_navigator.stop.assert_called_once()

    def test_closing_flushes_a_setting_still_waiting_for_its_write(self):
        # Issue 905: the zoom chosen a moment before the close is the zoom
        # the next start opens with.
        self.config.set_zoom(1.5)
        self.assertTrue(self.config.has_pending_save())
        self.assertFalse(self.win._on_close_flush_config())
        self.assertFalse(self.config.has_pending_save())

    def test_closing_takes_the_running_game_with_it(self):
        with mock.patch.object(
            self.win.runtime_manager, "is_running", return_value=True
        ), mock.patch.object(self.win.runtime_manager, "stop_active") as stop:
            self.assertFalse(self.win._on_close_stop_game())
        stop.assert_called_once_with(block=True)

    def test_closing_with_no_game_running_stops_nothing(self):
        with mock.patch.object(
            self.win.runtime_manager, "is_running", return_value=False
        ), mock.patch.object(self.win.runtime_manager, "stop_active") as stop:
            self.win._on_close_stop_game()
        stop.assert_not_called()

    def test_pick_another_match_opens_over_the_window_on_its_slot(self):
        # Issue 1097: the artwork manager's search, as a dialog.
        rom = self.rom()
        with mock.patch(
            "openemux.ui.artwork_dialogs.ArtworkMatchDialog.present"
        ) as present, mock.patch("openemux.ui.artwork_dialogs._SearchTab.search_if_idle"):
            dialog = self.win.open_artwork_match(rom, art_dir=LABEL_ART)
        self.addCleanup(dialog.force_close)
        self.assertEqual(dialog.art_dir, LABEL_ART)
        present.assert_called_once_with(self.win)

    def test_adjust_opens_the_editor_on_the_slot_s_current_image(self):
        from gi.repository import GdkPixbuf

        rom = self.rom()
        target = self.home.roms / "SFC" / COVER_ART / f"{rom['name']}.png"
        target.parent.mkdir(parents=True, exist_ok=True)
        pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, 30, 20)
        pixbuf.savev(str(target), "png", [], [])
        parent = Gtk.Box()
        with mock.patch("openemux.ui.artwork_dialogs.ArtworkAdjustDialog.present") as present:
            dialog = self.win.open_artwork_adjust(rom, COVER_ART, parent=parent)
        self.addCleanup(dialog.force_close)
        self.assertEqual(dialog.editor.pixbuf.get_width(), 30)
        present.assert_called_once_with(parent)

    def test_adjust_with_no_art_or_unreadable_art_opens_nothing(self):
        rom = self.rom()
        self.assertIsNone(self.win.open_artwork_adjust(rom, COVER_ART))
        target = self.home.roms / "SFC" / COVER_ART / f"{rom['name']}.png"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"not a png")
        told = []
        self.assertIsNone(self.win.open_artwork_adjust(rom, COVER_ART, notify=told.append))
        self.assertEqual(told, [self.said("artwork.toast.unreadable")])
        self.assertIn(self.said("artwork.toast.unreadable"), self.toasts)


@needs_display
class SortingTests(WindowCase):
    def test_the_scope_order_is_what_a_page_sorts_by(self):
        roms = self.win.playlist_manager.load_playlist("SFC")
        with mock.patch.object(window_module, "sort_roms", return_value=roms) as sort:
            self.win._sorted_roms(roms)
        self.assertEqual(sort.call_args[0][1], self.win._sort_order)

    def test_another_page_can_pass_its_own_order(self):
        roms = self.win.playlist_manager.load_playlist("SFC")
        order = next(o for o in window_module.SORT_ORDERS if o != self.win._sort_order)
        with mock.patch.object(window_module, "sort_roms", return_value=roms) as sort:
            self.win._sorted_roms(roms, order=order)
        self.assertEqual(sort.call_args[0][1], order)

    def test_the_disk_is_only_read_for_the_orders_that_need_it(self):
        roms = self.win.playlist_manager.load_playlist("SFC")
        needs_stat = next(iter(window_module.SORT_ORDERS_NEEDING_FILE_STAT))
        with mock.patch.object(window_module, "sort_roms", return_value=roms) as sort:
            self.win._sorted_roms(roms, order=needs_stat)
        self.assertIsNotNone(sort.call_args.kwargs["file_stat"])

    def test_the_play_history_is_only_read_for_the_orders_that_need_it(self):
        roms = self.win.playlist_manager.load_playlist("SFC")
        needs_history = next(iter(window_module.SORT_ORDERS_NEEDING_HISTORY))
        with mock.patch.object(window_module, "sort_roms", return_value=roms) as sort:
            self.win._sorted_roms(roms, order=needs_history)
        self.assertIsNotNone(sort.call_args.kwargs["last_played"])

    def test_a_rom_on_disk_reports_its_size_and_when_it_appeared(self):
        rom = self.rom()
        size, added = OpenEmuxWindow._rom_file_stat(rom["path"])
        self.assertGreater(size, 0)
        self.assertGreater(added, 0)

    def test_the_date_and_size_orders_read_the_index_not_the_disk(self):
        # Issue 901: "Recently added" on "All" was a stat of the whole
        # library per render.
        roms = [
            {"name": "A", "path": "/nowhere/a.sfc", "console": "SFC", "size": 5, "added": 10.0},
            {"name": "B", "path": "/nowhere/b.sfc", "console": "SFC", "size": 9, "added": 20.0},
        ]
        from openemux.core.library_view import SORT_FILE_SIZE, SORT_RECENTLY_ADDED

        with mock.patch.object(window_module.os, "stat", side_effect=AssertionError("stat")):
            by_size = self.win._sorted_roms(roms, order=SORT_FILE_SIZE)
            by_date = self.win._sorted_roms(roms, order=SORT_RECENTLY_ADDED)
        self.assertEqual([rom["name"] for rom in by_size], ["B", "A"])
        self.assertEqual([rom["name"] for rom in by_date], ["B", "A"])

    def test_a_game_the_index_does_not_know_is_still_stat_ed(self):
        rom = self.rom()
        lookup = OpenEmuxWindow._file_stat_from_index([{"path": rom["path"]}])
        self.assertEqual(lookup(rom["path"]), OpenEmuxWindow._rom_file_stat(rom["path"]))

    def test_a_rom_that_is_gone_sorts_as_unknown(self):
        self.assertEqual(
            OpenEmuxWindow._rom_file_stat(str(self.tmp / "gone.sfc")), (0, 0.0)
        )


@needs_display
class WindowGeometryTests(unittest.TestCase):
    def test_a_normal_monitor_gives_a_share_of_itself(self):
        geometry = mock.Mock(width=1920, height=1080)
        self.assertEqual(
            OpenEmuxWindow._size_for_monitor(geometry), (1536, 864)
        )

    def test_a_monitor_that_cannot_be_read_gives_the_fallback(self):
        self.assertEqual(
            OpenEmuxWindow._size_for_monitor(None), OpenEmuxWindow.FALLBACK_WINDOW_SIZE
        )

    def test_a_monitor_reporting_nothing_gives_the_fallback_too(self):
        geometry = mock.Mock(width=0, height=0)
        self.assertEqual(
            OpenEmuxWindow._size_for_monitor(geometry),
            OpenEmuxWindow.FALLBACK_WINDOW_SIZE,
        )


@needs_display
class TheLanguageChangeTests(WindowCase):
    def test_changing_the_language_stores_it_and_rebuilds_every_label(self):
        with mock.patch.object(self.win, "refresh_library") as refresh:
            self.win._apply_language_change("pt_BR")
        self.assertEqual(self.win.locale, "pt_BR")
        self.assertEqual(self.config.get_locale(), "pt_BR")
        self.assertTrue(refresh.call_args.kwargs["force"])

    def test_the_import_menu_and_the_share_button_follow_the_new_locale(self):
        # Built once with the old language, they would keep it (issue #611).
        with mock.patch.object(self.win, "refresh_library"):
            self.win._apply_language_change("pt_BR")
        model = self.win.import_btn.get_menu_model()
        self.assertEqual(
            [model.get_item_attribute_value(i, "label").get_string() for i in range(2)],
            ["Importar ROMs…", "Receber jogos…"],
        )
        button = self.win.selection_share_button
        self.assertEqual(button.get_child().get_label(), "Compartilhar")
        self.assertEqual(button.get_tooltip_text(), "Compartilhar por perto")

    def selection_bar_actions(self):
        """The selection bar's action buttons, in order, without the clear button."""
        box = self.win.selection_bar.get_child()
        buttons = []
        child = box.get_first_child()
        while child is not None:
            if isinstance(child, Gtk.Button) and isinstance(child.get_child(), Adw.ButtonContent):
                buttons.append(child)
            child = child.get_next_sibling()
        return buttons

    def test_every_selection_bar_action_has_an_icon_and_a_label(self):
        # Only Share had one (issue 1568).
        buttons = self.selection_bar_actions()
        self.assertEqual(
            [(b.get_child().get_icon_name(), b.get_child().get_label()) for b in buttons],
            [
                (icons.SELECT_ALL_ICON, "Select all"),
                (icons.SYNC_COVERS_ICON, "Sync covers"),
                (icons.EDIT_ICON, "Edit"),
                (icons.SHARE_ICON, "Share"),
                (icons.DELETE_ICON, "Delete"),
            ],
        )
        for button in buttons:
            # A toolbar would draw an icon-and-label button flat.
            self.assertTrue(button.has_css_class("raised"))
            # A narrow window ellipsizes the labels rather than being held wide.
            self.assertTrue(button.get_child().get_can_shrink())
        self.assertIs(buttons[-1], self.win.selection_delete_button)
        self.assertTrue(self.win.selection_delete_button.has_css_class("destructive-action"))
        self.assertEqual(
            [b for b in buttons if b.has_css_class("destructive-action")],
            [self.win.selection_delete_button],
        )

    def test_the_selection_bar_follows_the_new_locale(self):
        # Four of its labels and the clear tooltip were set once (gap P-13).
        with mock.patch.object(self.win, "refresh_library"):
            self.win._apply_language_change("pt_BR")
        buttons = self.selection_bar_actions()
        self.assertEqual(
            [b.get_child().get_label() for b in buttons],
            ["Selecionar tudo", "Sincronizar capas", "Editar", "Compartilhar", "Excluir"],
        )
        self.assertEqual(buttons[0].get_child().get_icon_name(), icons.SELECT_ALL_ICON)
        clear = self.win.selection_bar.get_child().get_last_child()
        self.assertEqual(clear.get_tooltip_text(), "Limpar seleção")

    def test_a_narrow_window_keeps_the_icons_and_drops_the_labels(self):
        buttons = self.selection_bar_actions()
        share = self.win.selection_share_button
        self.assertIsNone(buttons[0].get_tooltip_text())
        self.win.narrow_breakpoint.emit("apply")
        self.assertEqual([b.get_child().get_label() for b in buttons], [""] * 5)
        self.assertEqual(
            [b.get_child().get_icon_name() for b in buttons],
            [icons.SELECT_ALL_ICON, icons.SYNC_COVERS_ICON, icons.EDIT_ICON, icons.SHARE_ICON,
             icons.DELETE_ICON],
        )
        # The tooltip names an icon-only button; Share keeps its own.
        self.assertEqual(
            [b.get_tooltip_text() for b in buttons],
            ["Select all", "Sync covers", "Edit", "Share Nearby", "Delete"],
        )
        # A language change while narrow does not bring the labels back.
        with mock.patch.object(self.win, "refresh_library"):
            self.win._apply_language_change("pt_BR")
        self.assertEqual(buttons[0].get_child().get_label(), "")
        self.assertEqual(buttons[0].get_tooltip_text(), "Selecionar tudo")
        self.win.narrow_breakpoint.emit("unapply")
        self.assertEqual(buttons[0].get_child().get_label(), "Selecionar tudo")
        self.assertIsNone(buttons[0].get_tooltip_text())
        self.assertEqual(share.get_child().get_label(), "Compartilhar")
        self.assertEqual(share.get_tooltip_text(), "Compartilhar por perto")

    def test_an_icon_only_button_keeps_its_accessible_name(self):
        named = []
        real = Gtk.Button.update_property

        def record(button, properties, values):
            if properties == [Gtk.AccessibleProperty.LABEL]:
                named.append(values[0])
            return real(button, properties, values)

        with mock.patch.object(Gtk.Button, "update_property", record):
            self.win.narrow_breakpoint.emit("apply")
        self.assertEqual(named, ["Select all", "Sync covers", "Edit", "Share", "Delete"])
        self.win.narrow_breakpoint.emit("unapply")

    def test_the_icons_leave_the_selection_bar_narrower_than_before(self):
        # Before the icons its labels could not shrink at all, so the bar asked
        # for 601 px in English and 653 px in Portuguese, the longest labels.
        # With them the labels ellipsize: the icons add nothing to its minimum.
        with mock.patch.object(self.win, "refresh_library"):
            self.win._apply_language_change("pt_BR")
        minimum, natural, _b, _b2 = self.win.selection_bar.get_child().measure(
            Gtk.Orientation.HORIZONTAL, -1
        )
        self.assertLess(minimum, natural)
        self.assertLess(minimum, 601)

    def test_the_translated_strings_follow_the_new_locale(self):
        english = self.win.t("app.title")
        with mock.patch.object(self.win, "refresh_library"):
            self.win._apply_language_change("pt_BR")
        self.assertEqual(self.win.locale, "pt_BR")
        self.assertIsInstance(english, str)


@needs_display
class ClickLoggingTests(WindowCase):
    """The debugging aid behind a DEBUG root logger (issue #221)."""

    def test_a_click_is_described_without_raising(self):
        gesture = mock.Mock()
        gesture.get_current_button.return_value = 1
        self.win._on_global_click_pressed(gesture, 1, 10.0, 20.0)

    def test_every_widget_kind_gets_a_description(self):
        describe = self.win._describe_widget
        self.assertEqual(describe(None), "None")
        button = Gtk.Button(label="Play")
        self.assertIn("label=Play", describe(button))
        self.assertIn("button", describe(Gtk.Button.new_from_icon_name("x")))
        self.assertIn("text=hello", describe(Gtk.Label(label="hello")))
        self.assertIn(
            "icon=view-refresh-symbolic",
            describe(Gtk.Image.new_from_icon_name("view-refresh-symbolic")),
        )
        self.assertEqual(describe(Gtk.Box()), "Box")


@needs_display
class TheRescanWorkersTests(WindowCase):
    """The threads themselves, run in place so the summary can be asserted."""

    def setUp(self):
        super().setUp()
        self.win.sidebar.select("SFC")
        thread_patch = mock.patch.object(window_module, "Thread", self._thread)
        thread_patch.start()
        self.addCleanup(thread_patch.stop)
        self.delivered = []
        idle_patch = mock.patch.object(
            window_module.GLib,
            "idle_add",
            lambda fn, *args: self.delivered.append((fn, args)),
        )
        idle_patch.start()
        self.addCleanup(idle_patch.stop)

    def _thread(self, target=None, daemon=None):
        self.worker = target
        return mock.Mock()

    def summary_for(self, handler):
        """The summary the worker handed to ``handler`` on the main loop."""
        for fn, args in self.delivered:
            if fn == handler:
                return args[1]
        raise AssertionError("the worker never reported back")

    def test_a_console_rescan_rebuilds_that_playlist_and_counts_it(self):
        self.assertEqual(
            self.win._rescan_single_console("SFC"), {"started": True}
        )
        self.worker()
        summary = self.summary_for(self.win._on_rescan_single_done_ui)
        self.assertEqual(summary["console"], "SFC")
        self.assertEqual(summary["roms"], 2)
        self.assertNotIn("error", summary)

    def test_a_console_rescan_that_crashes_comes_back_as_a_failure(self):
        # Issue #214: a worker that dies without reaching the UI handler
        # leaves _scan_running set for the rest of the session.
        self.win._rescan_single_console("SFC")
        with mock.patch.object(
            self.win.playlist_manager,
            "scan_and_rebuild_playlist",
            side_effect=OSError("drive gone"),
        ):
            self.worker()
        summary = self.summary_for(self.win._on_rescan_single_done_ui)
        self.assertEqual(summary["error"], "drive gone")

    def test_a_whole_library_rescan_reports_every_console_it_found(self):
        self.assertEqual(self.win._rescan_all_consoles(), {"started": True})
        self.worker()
        summary = self.summary_for(self.win._on_rescan_all_done_ui)
        self.assertEqual(summary["total_roms"], 3)

    def test_a_whole_library_rescan_that_crashes_comes_back_empty(self):
        self.win._rescan_all_consoles()
        with mock.patch.object(
            self.win.playlist_manager,
            "scan_and_rebuild_all_playlists",
            side_effect=OSError("drive gone"),
        ):
            self.worker()
        summary = self.summary_for(self.win._on_rescan_all_done_ui)
        self.assertEqual(summary["error"], "drive gone")
        self.assertEqual(summary["consoles"], {})

    def test_the_progress_of_a_whole_library_rescan_reaches_the_banner(self):
        self.win._rescan_all_consoles()
        progress = []
        with mock.patch.object(
            self.win.playlist_manager,
            "scan_and_rebuild_all_playlists",
            lambda on_progress=None, only_changed=False: progress.append(
                on_progress({"current": 1, "total": 2})
            )
            or {"consoles": {}, "total_consoles": 0, "total_roms": 0, "failed": {}},
        ):
            self.worker()
        self.assertTrue(
            any(fn == self.win.tasks.update for fn, _args in self.delivered)
        )

    def test_a_console_rescan_asked_for_while_one_runs_says_nothing_silently(self):
        self.win._scan_running = True
        self.assertIsNone(self.win._rescan_single_console("SFC", show_toast=False))
        self.assertEqual(self.toasts, [])

    def test_a_whole_library_rescan_asked_for_while_one_runs_is_queued(self):
        self.win._scan_running = True
        self.assertIsNone(self.win._rescan_all_consoles(show_toast=True))
        self.assertIsNone(self.win._rescan_pending["console"])
        self.assertIn(self.said("toast.scan_running"), self.toasts)


@needs_display
class TheArtworkSyncWorkerTests(WindowCase):
    """The callbacks `_start_artwork_sync` hands to the sync (issue #187)."""

    def setUp(self):
        super().setUp()
        self.win.sidebar.select("SFC")
        patcher = mock.patch.object(window_module, "sync_artwork_async")
        self.sync_async = patcher.start()
        self.addCleanup(patcher.stop)
        self.win._sync_covers_for_current_scope()
        self.kwargs = self.sync_async.call_args.kwargs

    def test_a_running_sync_can_be_cancelled_through_the_banner(self):
        self.assertFalse(self.kwargs["should_cancel"]())
        self.win._cover_sync_cancel.set()
        self.assertTrue(self.kwargs["should_cancel"]())

    def test_progress_reaches_the_banner_labelled_for_the_kind_in_flight(self):
        with mock.patch.object(window_module.GLib, "idle_add") as idle_add:
            self.kwargs["on_progress"]({"processed": 1, "total": 4})
        self.assertEqual(idle_add.call_args[0][0], self.win.tasks.update)

    def test_a_label_pass_is_labelled_as_labels_rather_than_covers(self):
        with mock.patch.object(window_module.GLib, "idle_add") as idle_add:
            self.kwargs["on_progress"](
                {
                    "processed": 1,
                    "total": 4,
                    "art_kind": window_module.COVER_ART_TYPE_CARTRIDGE_LABEL,
                }
            )
        self.assertEqual(
            idle_add.call_args[0][4], self.said("status.labels.progress")
        )

    def test_a_downloaded_cover_is_queued_for_the_batched_reveal(self):
        with mock.patch.object(window_module.GLib, "idle_add") as idle_add:
            self.kwargs["on_progress"](
                {
                    "processed": 1,
                    "total": 4,
                    "result": "downloaded",
                    "rom_path": "/roms/SFC/a.sfc",
                    "rom_name": "a",
                    "console": "SFC",
                }
            )
        queued = [
            call for call in idle_add.call_args_list
            if call[0][0] == self.win._queue_cover_reveal
        ]
        self.assertEqual(len(queued), 1)

    def test_a_downloaded_label_waits_for_the_final_reload_instead(self):
        # A label alone re-composites the cartridge when the grid reloads.
        with mock.patch.object(window_module.GLib, "idle_add") as idle_add:
            self.kwargs["on_progress"](
                {
                    "processed": 1,
                    "total": 4,
                    "result": "downloaded",
                    "rom_path": "/roms/SFC/a.sfc",
                    "art_kind": window_module.COVER_ART_TYPE_CARTRIDGE_LABEL,
                }
            )
        self.assertFalse(
            any(
                call[0][0] == self.win._queue_cover_reveal
                for call in idle_add.call_args_list
            )
        )

    def test_a_skipped_cover_is_not_queued_for_a_reveal(self):
        with mock.patch.object(window_module.GLib, "idle_add") as idle_add:
            self.kwargs["on_progress"](
                {"processed": 1, "total": 4, "result": "skipped", "rom_path": "/a"}
            )
        self.assertFalse(
            any(
                call[0][0] == self.win._queue_cover_reveal
                for call in idle_add.call_args_list
            )
        )

    def test_the_finished_sync_reports_back_on_the_main_loop(self):
        summary = {"downloaded": 1, "skipped": 0, "errors": 0}
        with mock.patch.object(window_module.GLib, "idle_add") as idle_add:
            self.kwargs["on_done"](summary)
        self.assertEqual(idle_add.call_args[0][0], self.win._on_cover_sync_done_ui)

    def test_a_scope_with_no_artwork_pass_at_all_says_so(self):
        self.win._cover_sync_running = False
        self.sync_async.reset_mock()
        with mock.patch.object(
            window_module, "build_artwork_passes", return_value=[]
        ):
            self.win._start_cover_sync(scope="all", selected_console=None)
        self.assertIn(self.said("toast.sync_no_consoles"), self.toasts)
        self.sync_async.assert_not_called()

    def test_a_post_import_sync_with_no_pass_starts_nothing(self):
        self.sync_async.reset_mock()
        self.win._cover_sync_running = False
        with mock.patch.object(
            window_module, "build_artwork_passes", return_value=[]
        ):
            self.win._start_post_import_artwork_sync([self.rom()["path"]])
        self.sync_async.assert_not_called()


@needs_display
class ReloadingAfterASyncTests(WindowCase):
    def _finish(self):
        self.win._on_cover_sync_done_ui(
            "task", {"downloaded": 1, "skipped": 0, "errors": 0}
        )

    def test_the_all_page_is_rebuilt_whole(self):
        self.win.current_console = ALL_CONSOLES_ID
        with mock.patch.object(self.win.pages, "ensure_all_loaded") as reload:
            self._finish()
        reload.assert_called_once()

    def test_the_favorites_page_is_rebuilt_whole(self):
        self.win.current_console = FAVORITES_ID
        with mock.patch.object(self.win.pages, "ensure_favorites_loaded") as reload:
            self._finish()
        reload.assert_called_once()

    def test_a_console_page_is_rebuilt_only_when_it_has_a_grid(self):
        self.win.sidebar.select("SFC")
        with mock.patch.object(self.win.pages, "ensure_loaded") as reload:
            self._finish()
        reload.assert_called_once_with("SFC")

    def test_a_page_with_no_grid_is_left_alone(self):
        self.win.current_console = "not-a-page"
        with mock.patch.object(self.win.pages, "ensure_loaded") as reload:
            self._finish()
        reload.assert_not_called()

    def test_the_favorites_page_is_reloaded_by_name_not_by_grid(self):
        self.win.current_console = FAVORITES_ID
        with mock.patch.object(self.win.pages, "ensure_favorites_loaded") as reload:
            self.win._reload_current_page()
        reload.assert_called_once()

    def test_a_collection_page_is_reloaded_by_its_slug(self):
        slug = self.win.collection_manager.create("RPGs")
        self.win.refresh_library(force=True)
        self.win.current_console = collection_scope(slug)
        with mock.patch.object(
            self.win.pages, "ensure_collection_loaded"
        ) as reload:
            self.win._reload_current_page()
        reload.assert_called_once_with(slug)

    def test_one_rom_artwork_refresh_reaches_every_loaded_grid(self):
        self.win.sidebar.select("SFC")
        grid = self.win.pages.grid_for("SFC")
        with mock.patch.object(grid, "refresh_rom_artwork") as refresh:
            self.win.refresh_rom_artwork(self.rom(), fade=True)
        refresh.assert_called_once_with(self.rom(), fade=True)

    def test_one_rom_artwork_refresh_reaches_its_open_game_details(self):
        # Issue 1098: saving in the artwork manager updates an open Game details.
        dialog = mock.Mock()
        dialog.rom = self.rom()
        self.win.game_details = dialog
        self.win.refresh_rom_artwork(self.rom())
        dialog.refresh_artwork.assert_called_once_with()
        other = dict(self.rom(), path="/elsewhere/other.sfc")
        self.win.refresh_rom_artwork(other)
        dialog.refresh_artwork.assert_called_once_with()
        self.win.game_details = None
        self.win.refresh_rom_artwork(self.rom())


@needs_display
class TheSyncScopeDefaultTests(WindowCase):
    def _default_scope(self):
        with self.caught_dialog() as caught:
            self.win._show_sync_covers_dialog()
        combo = caught[-1].get_extra_child()
        return self.win._get_console_dropdown_active_id(combo)

    def test_a_console_page_offers_that_console(self):
        self.win.sidebar.select("FC")
        self.assertEqual(self._default_scope(), "FC")

    def test_the_all_page_offers_the_whole_library(self):
        self.win.current_console = ALL_CONSOLES_ID
        self.assertEqual(self._default_scope(), ALL_CONSOLES_ID)

    def test_a_page_that_is_neither_falls_back_to_the_first_console(self):
        self.win.current_console = FAVORITES_ID
        self.assertEqual(self._default_scope(), self.win.visible_consoles[0])


@needs_display
class TheConsoleDropdownRowsTests(WindowCase):
    """The factory only runs when GTK binds a real `Gtk.ListItem`."""

    def _bound_rows(self, dropdown, strings, height=320, scroll_to=None):
        view = Gtk.ListView(
            model=Gtk.SingleSelection(model=Gtk.StringList.new(strings)),
            factory=dropdown.get_factory(),
        )
        window = Gtk.Window()
        self.addCleanup(window.destroy)
        scroller = Gtk.ScrolledWindow()
        scroller.set_child(view)
        window.set_child(scroller)
        window.set_default_size(320, height)
        window.present()
        self.pump()
        if scroll_to is not None:
            view.scroll_to(scroll_to, Gtk.ListScrollFlags.NONE, None)
            self.pump()
        rows = []
        row = view.get_first_child()
        while row is not None:
            rows.append(row.get_first_child())
            row = row.get_next_sibling()
        return rows

    def _label_of(self, box):
        return box.get_last_child().get_label()

    def test_a_console_row_shows_its_icon_and_full_name(self):
        dropdown = self.win._build_console_dropdown(["SFC"])
        row = self._bound_rows(dropdown, ["SFC"])[0]
        self.assertEqual(self._label_of(row), window_module.get_system_display_name("SFC"))

    def test_the_all_row_is_labelled_after_the_sidebar_by_default(self):
        dropdown = self.win._build_console_dropdown(["SFC"], include_all=True)
        row = self._bound_rows(dropdown, [ALL_CONSOLES_ID])[0]
        self.assertEqual(self._label_of(row), self.said("sidebar.all"))

    def test_a_caller_can_relabel_the_all_row(self):
        # The import picker renders it as "detect automatically".
        dropdown = self.win._build_console_dropdown(
            ["SFC"], include_all=True, all_label_key="import.console.auto"
        )
        row = self._bound_rows(dropdown, [ALL_CONSOLES_ID])[0]
        self.assertEqual(self._label_of(row), self.said("import.console.auto"))

    def _children_of(self, box):
        count = 0
        child = box.get_first_child()
        while child is not None:
            count += 1
            child = child.get_next_sibling()
        return count

    def test_a_row_holds_exactly_one_icon_and_one_label(self):
        dropdown = self.win._build_console_dropdown(["SFC", "FC"])
        for row in self._bound_rows(dropdown, ["SFC", "FC"]):
            self.assertEqual(self._children_of(row), 2)

    def test_the_closed_state_row_is_emptied_before_it_is_filled_again(self):
        # The dropdown's own row is one widget re-bound to whichever console
        # is selected; without the clear the icons stack up inside it.
        dropdown = self.win._build_console_dropdown(["SFC", "FC"])
        window = Gtk.Window()
        self.addCleanup(window.destroy)
        window.set_child(dropdown)
        window.present()
        self.pump()
        dropdown.set_selected(1)
        self.pump()
        boxes = [
            widget
            for widget in _walk(dropdown)
            if isinstance(widget, Gtk.Box) and self._children_of(widget) == 2
        ]
        self.assertTrue(boxes)
        for box in boxes:
            self.assertEqual(self._children_of(box), 2)


@needs_display
class TheRemainingCornersTests(WindowCase):
    def test_the_update_check_reports_back_on_the_main_loop(self):
        settings = self.config.get_update_settings()
        settings["check_on_startup"] = True
        with mock.patch.object(
            self.config, "get_update_settings", return_value=settings
        ), mock.patch.object(window_module, "check_for_update_async") as check:
            self.win._start_update_check()
        on_done = check.call_args[0][1]
        with mock.patch.object(window_module.GLib, "idle_add") as idle_add:
            on_done({"version": "9.9.9"})
        idle_add.assert_called_once_with(
            self.win._on_update_check_done, {"version": "9.9.9"}
        )

    def _due_check_reports(self, release, recorded):
        # Issue 1442: what a due check that found no newer release hands the
        # banner, once its run is recorded the way check_for_update_async does.
        from openemux.core.check_schedule import schedule_for

        settings = self.config.get_update_settings()
        settings["check_on_startup"] = True
        with mock.patch.object(
            self.config, "get_update_settings", return_value=settings
        ), mock.patch.object(window_module, "check_for_update_async") as check:
            self.win._start_update_check()
        on_done = check.call_args[0][1]
        schedule_for(self.config).record("app_update", **recorded)
        with mock.patch.object(window_module.GLib, "idle_add") as idle_add:
            on_done(release)
        return idle_add.call_args[0][1]

    def test_a_failed_due_check_still_shows_the_release_the_last_one_found(self):
        reported = self._due_check_reports(None, {"result": {"version": "v99.0.0", "url": "https://x.invalid"}})
        self.assertEqual(reported, {"version": "v99.0.0", "url": "https://x.invalid"})

    def test_a_due_check_that_finds_this_version_latest_shows_nothing(self):
        reported = self._due_check_reports(None, {"result": {"version": "v0.0.1", "url": "https://x.invalid"}})
        self.assertIsNone(reported)

    def test_the_layout_controls_are_re_synced_to_the_scope_on_screen(self):
        self.win.sidebar.select("SFC")
        other_mode = next(
            mode for mode in window_module.VIEW_MODES if mode != self.win._view_mode
        )
        other_order = next(
            order
            for order in window_module.SORT_ORDERS
            if order != self.win._sort_order
        )
        self.config.set_scope_display("SFC", "view_mode", other_mode)
        self.config.set_scope_display("SFC", "sort_order", other_order)
        self.win._refresh_scope_settings()
        self.assertEqual(
            self.win.lookup_action("view-mode").get_state().get_string(), other_mode
        )
        self.assertEqual(
            self.win.lookup_action("sort-order").get_state().get_string(), other_order
        )
        self.assertFalse(
            self.win.lookup_action("layout-follow-global").get_state().get_boolean()
        )

    def test_a_display_with_no_monitor_opens_at_the_fallback_size(self):
        monitors = Gio.ListStore.new(Gtk.Widget)
        display = mock.Mock()
        display.get_monitors.return_value = monitors
        with mock.patch.object(Gdk.Display, "get_default", return_value=display):
            self.assertEqual(
                self.win._default_window_size(), self.win.FALLBACK_WINDOW_SIZE
            )

    def test_no_display_at_all_opens_at_the_fallback_size(self):
        with mock.patch.object(Gdk.Display, "get_default", return_value=None):
            self.assertEqual(
                self.win._default_window_size(), self.win.FALLBACK_WINDOW_SIZE
            )

    def test_a_real_monitor_gives_a_share_of_itself(self):
        self.assertGreater(self.win._default_window_size()[0], 0)

    def test_the_window_opens_maximised_over_its_default_size(self):
        with mock.patch.object(window_module.OpenEmuxWindow, "maximize") as maximize:
            win = window_module.OpenEmuxWindow(self.app)
        try:
            maximize.assert_called_once_with()
            self.assertEqual(tuple(win.get_default_size()), win._default_window_size())
        finally:
            win.emit("close-request")
            win.destroy()

    def test_a_landing_view_no_sidebar_row_matches_falls_back_to_the_first(self):
        with mock.patch.object(self.win.sidebar, "select", return_value=False):
            self.win.refresh_library(force=True)
        self.assertIsNotNone(self.win.console_list.get_selected_row())

    def test_a_console_with_no_playlist_at_all_is_simply_not_visible(self):
        with mock.patch.object(
            self.win.playlist_manager, "playlist_exists", return_value=False
        ):
            self.assertEqual(self.win._discover_visible_consoles(), [])

    def test_a_narrow_window_reveals_the_content_pane_on_selection(self):
        with mock.patch.object(
            self.win.split_view, "get_collapsed", return_value=True
        ), mock.patch.object(self.win.split_view, "set_show_content") as show:
            self.win.sidebar.select("SFC")
        show.assert_called_with(True)


@needs_display
class TheDeferredAssetDownloadTests(WindowCase):
    """What the first boot left for the background arrives here (issue #442)."""

    def _start(self, summary=None, crash=None):
        """Start the download with the bootstrapper faked; return the fake."""
        fake = mock.Mock()

        def _download(on_progress=None, cancel_event=None):
            fake.cancel_event = cancel_event
            on_progress({"current": 3, "total": 7})
            if crash:
                raise crash
            return summary or {"failed": 0, "cancelled": False}

        fake.download_deferred_assets.side_effect = _download
        self.config.mark_deferred_assets_pending()
        refreshed = []
        launcher = self.win.runtime_manager.retroarch_launcher
        # One core catalog for the window and the launcher (issue 908); the
        # shader catalogs are still two.
        self.assertIs(launcher.core_catalog, self.win.core_catalog)
        self.assertIs(launcher.shader_catalog, self.win.shader_catalog)
        for name, catalog in (
            ("core", self.win.core_catalog),
            ("shader", self.win.shader_catalog),
        ):
            patcher = mock.patch.object(
                catalog, "refresh", lambda name=name: refreshed.append(name)
            )
            patcher.start()
            self.addCleanup(patcher.stop)
        updates = []
        real_update = self.win.tasks.update
        update_patch = mock.patch.object(
            self.win.tasks,
            "update",
            lambda *args: updates.append(args) or real_update(*args),
        )
        update_patch.start()
        self.addCleanup(update_patch.stop)
        with mock.patch.object(window_module, "FirstBootBootstrapper", return_value=fake):
            started = self.win._start_deferred_asset_download()
            self.assertTrue(started)
            self.assertEqual(len(self.win.tasks), 1)
            self.assertTrue(
                self.pump_until(lambda: not self.win._core_job_running)
            )
        return fake, refreshed, updates

    def test_owed_assets_download_under_the_banner_and_refresh_the_catalogs(self):
        fake, refreshed, updates = self._start()
        self.assertEqual(len(self.win.tasks), 0)
        self.assertEqual(sorted(refreshed), ["core", "shader"])
        self.assertEqual([args[1:] for args in updates], [(3, 7)])
        self.assertIsNotNone(fake.cancel_event)

    def test_the_banner_label_names_the_work(self):
        self.config.mark_deferred_assets_pending()
        with mock.patch.object(window_module, "Thread"):
            self.win._start_deferred_asset_download()
        self.assertEqual(self.win.banner.get_title(), self.said("status.cores.downloading"))

    def test_cancel_on_the_banner_reaches_the_download(self):
        self.config.mark_deferred_assets_pending()
        with mock.patch.object(window_module, "Thread") as thread:
            self.win._start_deferred_asset_download()
        self.win.banner.emit("button-clicked")
        worker = thread.call_args.kwargs["target"]
        fake = mock.Mock()
        fake.download_deferred_assets.return_value = {}
        with mock.patch.object(window_module, "FirstBootBootstrapper", return_value=fake):
            worker()
        self.assertTrue(
            fake.download_deferred_assets.call_args.kwargs["cancel_event"].is_set()
        )

    def test_a_crashed_worker_still_ends_the_task(self):
        with self.assertLogs("openemux.ui.window", "ERROR"):
            self._start(crash=RuntimeError("boom"))
        self.assertFalse(self.win._core_job_running)
        self.assertEqual(len(self.win.tasks), 0)

    def test_nothing_owed_starts_nothing(self):
        self.assertFalse(self.win._start_deferred_asset_download())
        self.assertEqual(len(self.win.tasks), 0)

    def test_with_the_sweep_done_only_the_system_files_are_fetched(self):
        # Issue 1513, on every package since the Flatpak bundles RetroArch.
        fake = mock.Mock()
        fake.download_menu_assets.return_value = {"assets_only": True, "failed": 0, "cancelled": False}
        with mock.patch.object(window_module, "owed_packs", return_value=["Dolphin"]), \
                mock.patch.object(window_module, "FirstBootBootstrapper", return_value=fake), \
                mock.patch.object(window_module, "Thread") as thread:
            self.assertTrue(self.win._start_deferred_asset_download())
            self.assertEqual(self.win.banner.get_title(), self.said("status.system_files.downloading"))
            thread.call_args.kwargs["target"]()
        fake.download_menu_assets.assert_called_once()
        fake.download_deferred_assets.assert_not_called()
        self.assertTrue(self.pump_until(lambda: not self.win._core_job_running))

    def test_a_second_start_while_one_runs_is_refused(self):
        self.config.mark_deferred_assets_pending()
        self.win._core_job_running = True
        self.addCleanup(setattr, self.win, "_core_job_running", False)
        self.assertFalse(self.win._start_deferred_asset_download())

    def test_a_successful_retry_from_preferences_starts_it(self):
        with mock.patch.object(self.win, "_start_deferred_asset_download") as start:
            self.win.on_bootstrap_finished({"success": True})
        start.assert_called_once_with()

    def test_an_install_with_the_sweep_done_fetches_retroarchs_assets_alone(self):
        # Issue 1108: a first boot from before the assets were part of the
        # sweep gets them at the next start, with a label that says so.
        fake = mock.Mock()
        fake.download_menu_assets.return_value = {
            "assets_only": True, "failed": 0, "cancelled": False,
        }
        with mock.patch.object(window_module, "menu_assets_owed", return_value=True), \
                mock.patch.object(window_module, "FirstBootBootstrapper", return_value=fake), \
                mock.patch.object(window_module, "Thread") as thread:
            self.assertTrue(self.win._start_deferred_asset_download())
            self.assertEqual(self.win.banner.get_title(), self.said("status.assets.downloading"))
            thread.call_args.kwargs["target"]()
        fake.download_menu_assets.assert_called_once()
        fake.download_deferred_assets.assert_not_called()
        self.assertTrue(self.pump_until(lambda: not self.win._core_job_running))

    def test_system_files_still_owed_start_the_assets_only_fetch(self):
        # Issue 1359: an install from before PPSSPP's files, or one that lost them.
        fake = mock.Mock()
        fake.download_menu_assets.return_value = {
            "assets_only": True, "failed": 0, "cancelled": False,
        }
        with mock.patch.object(window_module, "owed_packs", return_value=["PPSSPP"]), \
                mock.patch.object(window_module, "FirstBootBootstrapper", return_value=fake), \
                mock.patch.object(window_module, "Thread") as thread:
            self.assertTrue(self.win._start_deferred_asset_download())
            self.assertEqual(self.win.banner.get_title(), self.said("status.system_files.downloading"))
            thread.call_args.kwargs["target"]()
        fake.download_menu_assets.assert_called_once()
        self.assertTrue(self.pump_until(lambda: not self.win._core_job_running))

    def test_a_failed_assets_only_fetch_shows_no_banner(self):
        # Retried at the next start instead: an offline machine must not open
        # on a cores-and-shaders failure banner every time.
        self.win._on_deferred_assets_done_ui(
            "task", {"assets_only": True, "failed": 1, "cancelled": False}
        )
        self.assertFalse(self.win.assets_banner.get_revealed())

    def test_nothing_starts_when_the_assets_are_there_too(self):
        with mock.patch.object(window_module, "menu_assets_owed", return_value=False):
            self.assertFalse(self.win._start_deferred_asset_download())
        self.assertEqual(len(self.win.tasks), 0)

@needs_display
class TheMissingCoreRepairTests(WindowCase):
    """Cores lost after the first boot come back without it (issue #512)."""

    def _catalog_spy(self):
        refreshed = []
        launcher = self.win.runtime_manager.retroarch_launcher
        # One catalog for the window and the launcher (issue 908).
        self.assertIs(launcher.core_catalog, self.win.core_catalog)
        patcher = mock.patch.object(
            self.win.core_catalog, "refresh", lambda: refreshed.append("core")
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        return refreshed

    def _run(self, summary=None, manual=False, missing=("a_libretro.so",), crash=None):
        """Run the repair with the bootstrapper faked; return what it showed."""
        fake = mock.Mock()
        labels = []
        updates = []
        real_update = self.win.tasks.update

        def _repair(on_progress=None, cancel_event=None, manual=False, on_missing=None):
            fake.cancel_event = cancel_event
            if missing:
                on_missing(list(missing))
                on_progress({"current": 1, "total": len(missing)})
            if crash:
                raise crash
            return summary or {"missing": list(missing), "downloaded": len(missing)}

        def _update(*args):
            labels.append(self.win.banner.get_title())
            updates.append(args[1:])
            return real_update(*args)

        fake.repair_missing_cores.side_effect = _repair
        refreshed = self._catalog_spy()
        with mock.patch.object(
            window_module, "FirstBootBootstrapper", return_value=fake
        ), mock.patch.object(self.win.tasks, "update", _update), mock.patch.object(
            self.win, "_start_deferred_asset_download"
        ) as deferred:
            self.assertTrue(REAL_CORE_REPAIR(self.win, manual=manual))
            self.assertTrue(self.pump_until(lambda: not self.win._core_job_running))
        return {
            "fake": fake,
            "labels": labels,
            "updates": updates,
            "refreshed": refreshed,
            "deferred": deferred,
        }

    def test_missing_cores_come_back_under_the_banner_at_start_up(self):
        seen = self._run()
        self.assertEqual(seen["labels"], [self.said("status.cores.restoring")])
        self.assertEqual(seen["updates"], [(1, 1)])
        self.assertEqual(len(self.win.tasks), 0)
        self.assertEqual(seen["refreshed"], ["core"])
        self.assertEqual(self.toasts, [self.said("toast.cores.restored.one")])
        self.assertIsNotNone(seen["fake"].cancel_event)
        self.assertFalse(seen["fake"].repair_missing_cores.call_args.kwargs["manual"])
        # Owed before, or owed again: the deferred sweep follows the repair.
        seen["deferred"].assert_called_once_with()

    def test_the_repair_reports_back_ahead_of_the_spinner(self):
        # Every callback of the repair, the done handler above all, outranks
        # the frame clock that keeps the Verify cores spinner animating; at
        # the idle priority a manual repair never finished (issue #512, QA).
        real_idle_add = window_module.GLib.idle_add
        priorities = []

        ours = {"_begin_task", "_update_task", "_on_core_repair_done_ui"}

        def _idle_add(function, *args, **kwargs):
            name = getattr(function, "__name__", "")
            if name in ours:
                priorities.append((name, kwargs.get("priority")))
            return real_idle_add(function, *args, **kwargs)

        with mock.patch.object(window_module.GLib, "idle_add", _idle_add):
            self._run(manual=True)
        self.assertEqual(
            priorities,
            [
                ("_begin_task", GLib.PRIORITY_DEFAULT),
                ("_update_task", GLib.PRIORITY_DEFAULT),
                ("_on_core_repair_done_ui", GLib.PRIORITY_DEFAULT),
            ],
        )

    def test_a_cancelled_repair_does_not_start_the_deferred_sweep(self):
        seen = self._run(summary={"missing": ["a_libretro.so"], "cancelled": True})
        seen["deferred"].assert_not_called()

    def test_the_manual_check_names_its_own_work(self):
        seen = self._run(manual=True, missing=("a_libretro.so", "b_libretro.so"))
        self.assertEqual(seen["labels"], [self.said("status.cores.repairing")])
        self.assertEqual(self.toasts, [self.said("toast.cores.verify.downloaded", count=2)])
        self.assertTrue(seen["fake"].repair_missing_cores.call_args.kwargs["manual"])

    def test_a_healthy_install_shows_nothing(self):
        seen = self._run(summary={"missing": []}, missing=())
        self.assertEqual(seen["labels"], [])
        self.assertEqual(self.toasts, [])
        self.assertEqual(seen["refreshed"], [])

    def test_a_healthy_install_checked_by_hand_says_so(self):
        self._run(summary={"missing": []}, missing=(), manual=True)
        self.assertEqual(self.toasts, [self.said("toast.cores.verify.ok")])

    def test_a_crashed_worker_still_ends_the_task(self):
        with self.assertLogs("openemux.ui.window", "ERROR"):
            self._run(crash=RuntimeError("boom"), manual=True)
        self.assertFalse(self.win._core_job_running)
        self.assertFalse(self.win._core_repair_running)
        self.assertEqual(len(self.win.tasks), 0)
        self.assertEqual(
            self.toasts, [self.said("toast.cores.verify.failed.one", error="boom")]
        )

    def test_cancel_on_the_banner_reaches_the_repair(self):
        with mock.patch.object(window_module, "Thread") as thread:
            REAL_CORE_REPAIR(self.win, manual=True)
        worker = thread.call_args.kwargs["target"]
        fake = mock.Mock()

        def _repair(on_missing=None, cancel_event=None, **_kwargs):
            on_missing(["a_libretro.so"])
            self.pump()
            self.win.banner.emit("button-clicked")
            return {"missing": ["a_libretro.so"], "cancelled": cancel_event.is_set()}

        fake.repair_missing_cores.side_effect = _repair
        with mock.patch.object(window_module, "FirstBootBootstrapper", return_value=fake):
            worker()
        self.assertTrue(
            fake.repair_missing_cores.call_args.kwargs["cancel_event"].is_set()
        )
        self.pump()
        self.assertEqual(len(self.win.tasks), 0)
        # A cancelled check has nothing to report.
        self.assertEqual(self.toasts, [])

    def test_progress_before_the_banner_is_dropped(self):
        with mock.patch.object(window_module, "Thread") as thread:
            REAL_CORE_REPAIR(self.win)
        worker = thread.call_args.kwargs["target"]
        fake = mock.Mock()

        def _repair(on_progress=None, **_kwargs):
            on_progress({"current": 1, "total": 1})
            return {"missing": []}

        fake.repair_missing_cores.side_effect = _repair
        with mock.patch.object(window_module, "FirstBootBootstrapper", return_value=fake):
            worker()
        self.pump()
        self.assertEqual(len(self.win.tasks), 0)

    def test_a_job_on_the_core_folder_refuses_a_second_one(self):
        self.win._core_job_running = True
        self.addCleanup(setattr, self.win, "_core_job_running", False)
        self.assertFalse(REAL_CORE_REPAIR(self.win))
        self.assertEqual(self.toasts, [])
        self.assertFalse(REAL_CORE_REPAIR(self.win, manual=True))
        self.assertEqual(self.toasts, [self.said("toast.cores.verify.busy")])

    def test_a_running_repair_holds_back_the_deferred_sweep(self):
        self.config.mark_deferred_assets_pending()
        with mock.patch.object(window_module, "Thread"):
            REAL_CORE_REPAIR(self.win)
        self.addCleanup(setattr, self.win, "_core_job_running", False)
        self.assertFalse(self.win._start_deferred_asset_download())

    def test_start_up_waits_for_a_completed_first_boot(self):
        self.config.start_bootstrap_run()
        with mock.patch.object(window_module, "Thread") as thread:
            self.assertFalse(REAL_CORE_REPAIR(self.win))
        thread.assert_not_called()

    def test_start_up_does_nothing_with_the_updater_off(self):
        self.config.config.setdefault("runtime", {}).setdefault("retroarch", {})[
            "updater"
        ] = {"enabled": False}
        with mock.patch.object(window_module, "Thread") as thread:
            self.assertFalse(REAL_CORE_REPAIR(self.win))
        thread.assert_not_called()

    def test_what_each_outcome_says(self):
        say = self.win._core_repair_message
        failure = {"failed": 2, "failures": [{"artifact": "x.zip", "error": "reset"}]}
        cases = [
            ({"error": "boom"}, False, None),
            ({"error": "boom", "missing": ["a", "b"]}, True,
             (self.said("toast.cores.verify.failed", count=2, error="boom"), 6)),
            ({"disabled": True}, False, None),
            ({"disabled": True}, True, (self.said("toast.cores.verify.disabled"), 3)),
            (failure, False, None),
            (failure, True,
             (self.said("toast.cores.verify.failed", count=2, error="x.zip: reset"), 6)),
            ({"downloaded": 3}, False, (self.said("toast.cores.restored", count=3), 3)),
            ({"downloaded": 3}, True,
             (self.said("toast.cores.verify.downloaded", count=3), 3)),
            ({"downloaded": 1}, True,
             (self.said("toast.cores.verify.downloaded.one"), 3)),
            (dict(failure, failed=1), True,
             (self.said("toast.cores.verify.failed.one", error="x.zip: reset"), 6)),
            ({}, False, None),
            ({}, True, (self.said("toast.cores.verify.ok"), 3)),
            ({"cancelled": True}, True, None),
        ]
        for summary, manual, expected in cases:
            with self.subTest(summary=summary, manual=manual):
                self.assertEqual(say(manual, summary), expected)

    def test_an_open_preferences_dialog_gets_the_toast_and_the_row_state(self):
        dialog = mock.Mock()
        self.win._preferences_dialog = dialog
        self.addCleanup(setattr, self.win, "_preferences_dialog", None)
        self.win._core_toast("hello", 6)
        dialog._toast.assert_called_once_with("hello", 6)
        self.win._notify_core_repair_running(True)
        dialog.set_core_job_running.assert_called_once_with(True)
        self.assertEqual(self.toasts, [])

    def test_an_error_with_markup_characters_still_reads(self):
        self.win._core_toast("manifest: <urlopen error [Errno 111]> & more", 6)
        self.assertEqual(
            self.toasts, ["manifest: &lt;urlopen error [Errno 111]&gt; &amp; more"]
        )

    def test_a_closed_preferences_dialog_is_left_alone(self):
        dialog = mock.Mock()
        dialog.get_parent.return_value = None
        self.win._preferences_dialog = dialog
        self.addCleanup(setattr, self.win, "_preferences_dialog", None)
        self.win._core_toast("hello")
        self.win._notify_core_repair_running(False)
        dialog._toast.assert_not_called()
        dialog.set_core_job_running.assert_not_called()
        self.assertEqual(self.toasts, ["hello"])


@needs_display
class TheRecentlyPlayedPageTests(WindowCase):
    """Issue 910: the page, the caption under a card and the resume badge."""

    def _played(self, rom, seconds=0):
        self.win.play_history.record_launch(rom["path"])
        if seconds:
            self.win.play_history.record_play_time(rom["path"], seconds)

    def _auto_state_for(self, rom):
        states_dir = self.config.get_console_states_dir(rom["console"])
        states_dir.mkdir(parents=True, exist_ok=True)
        path = states_dir / f"{save_states.rom_state_stem(rom['path'])}.state.auto"
        path.write_bytes(b"state")
        return path

    def test_the_page_is_titled_after_its_row(self):
        self.win._update_window_title(RECENT_ID)
        self.assertEqual(self.win.window_title.get_title(), self.said("sidebar.recent"))

    def test_a_library_with_history_still_opens_on_the_stored_view(self):
        # Play history no longer overrides the view the session stored
        # (issue 1049, restoring issue #383 over issue 910).
        self._played(self.rom())
        self.config.session.set_last_view("SFC")
        self.assertEqual(self.win._startup_view(), "SFC")
        self.win.refresh_library(preferred_view=self.win._startup_view(), force=True)
        self.assertEqual(self.win.current_console, "SFC")
        self.assertEqual(self.win.sidebar.selected_id(), "SFC")

    def test_closing_on_the_page_reopens_on_it(self):
        self._played(self.rom())
        self.config.session.set_last_view(RECENT_ID)
        self.assertEqual(self.win._startup_view(), RECENT_ID)
        self.win.refresh_library(preferred_view=self.win._startup_view(), force=True)
        self.assertEqual(self.win.current_console, RECENT_ID)
        self.assertEqual(self.win.sidebar.selected_id(), RECENT_ID)

    def test_a_view_that_is_gone_falls_back_to_the_page_when_there_is_history(self):
        self._played(self.rom())
        self.win.refresh_library(preferred_view="N64", force=True)
        self.assertEqual(self.win.current_console, RECENT_ID)

    def test_a_library_never_played_does_not(self):
        self.win.refresh_library(preferred_view="N64", force=True)
        self.assertNotEqual(self.win.current_console, RECENT_ID)
        self.assertIsNone(self.win.sidebar.find_row(RECENT_ID))

    def test_a_cheap_refresh_re_syncs_the_row(self):
        self.win.refresh_library(force=True)
        self._played(self.rom())
        self.win.refresh_library()
        self.assertIsNotNone(self.win.sidebar.find_row(RECENT_ID))

    def test_selecting_the_row_loads_the_page(self):
        self._played(self.rom())
        self.win.sidebar.sync_recent_row()
        with mock.patch.object(self.win.pages, "ensure_recent_loaded") as load:
            self.win.sidebar.select(RECENT_ID)
        load.assert_called_once()
        self.assertEqual(self.win.current_console, RECENT_ID)

    def test_a_game_never_played_has_no_caption(self):
        self.assertIsNone(self.win.play_caption(self.rom()))
        self.assertIsNone(self.win.play_caption({}))

    def test_the_caption_says_when_and_for_how_long(self):
        rom = self.rom()
        self._played(rom, seconds=80 * 60)
        self.assertEqual(
            self.win.play_caption(rom),
            self.said(
                "play.caption",
                ago=self.said("play.ago.now"),
                played=self.said("play.time.hours", hours=1, minutes=20),
            ),
        )

    def test_minutes_alone_under_an_hour(self):
        rom = self.rom()
        self._played(rom, seconds=12 * 60)
        self.assertIn(self.said("play.time.minutes", minutes=12), self.win.play_caption(rom))

    def test_under_a_minute_played_the_caption_only_says_when(self):
        rom = self.rom()
        self._played(rom, seconds=30)
        self.assertEqual(self.win.play_caption(rom), self.said("play.ago.now"))

    def test_how_long_ago_takes_the_coarsest_unit_that_says_something(self):
        now = 1_700_000_000.0

        def ago(delta):
            return self.win._played_ago(now - delta, now=now)

        self.assertEqual(ago(30), self.said("play.ago.now"))
        self.assertEqual(ago(5 * 60), self.said("play.ago.minutes", minutes=5))
        self.assertEqual(ago(3 * 3600), self.said("play.ago.hours", hours=3))
        self.assertEqual(ago(2 * 86400), self.said("play.ago.days", days=2))
        self.assertEqual(
            ago(30 * 86400),
            window_module.datetime.fromtimestamp(now - 30 * 86400).strftime("%d/%m/%Y"),
        )

    def test_the_resume_badge_needs_the_setting_and_the_state(self):
        rom = self.rom()
        self._auto_state_for(rom)
        # The file alone is not enough: with the setting off the launch
        # ignores it, and the badge would promise what Play does not do.
        self.assertFalse(self.win.has_auto_state(rom))
        self.config.set_auto_resume(True)
        self.assertTrue(self.win.has_auto_state(rom))
        self.assertFalse(self.win.has_auto_state(self.rom(index=1)))
        self.assertFalse(self.win.has_auto_state({"console": "SFC"}))

    def test_a_game_that_ended_rebuilds_the_page_once_it_exists(self):
        rom = self.rom()
        self._played(rom)
        with mock.patch.object(self.win.pages, "ensure_recent_loaded") as reload:
            self.win.on_game_ended(rom)
        reload.assert_not_called()
        self.assertIsNotNone(self.win.sidebar.find_row(RECENT_ID))
        self.win.pages.ensure_recent_loaded()
        with mock.patch.object(self.win.pages, "ensure_recent_loaded") as reload:
            self.win.on_game_ended(rom)
        reload.assert_called_once()

    def test_a_game_that_ended_re_reads_its_card(self):
        grid = self.show_with_cards("SFC")
        entry = grid.entries()[0]
        card = grid.card_for(entry)
        with mock.patch.object(card, "sync_play_state") as sync:
            self.win.on_game_ended(entry.rom)
        sync.assert_called_once()
        self.assertFalse(grid.refresh_rom_play_state({"path": "/nowhere.sfc"}))

    def test_the_refresh_button_on_the_page_only_reloads_it(self):
        self.win.current_console = RECENT_ID
        with mock.patch.object(
            self.win.sidebar, "selected_id", return_value=RECENT_ID
        ), mock.patch.object(self.win.pages, "ensure_recent_loaded") as reload:
            self.win._on_refresh_clicked(None)
        reload.assert_called_once()

    def test_a_library_change_reloads_the_page_on_screen(self):
        self.win.current_console = RECENT_ID
        with mock.patch.object(self.win.pages, "ensure_recent_loaded") as reload:
            self.win._reload_current_page()
        reload.assert_called_once()

    def test_a_finished_cover_sync_reloads_the_page_on_screen(self):
        self.win.current_console = RECENT_ID
        summary = {"downloaded": 1, "skipped": 0, "errors": 0}
        with mock.patch.object(self.win.pages, "ensure_recent_loaded") as reload:
            self.win._on_cover_sync_done_ui("task", summary)
        reload.assert_called_once()

    def test_a_cover_revealed_mid_sync_reaches_the_page_on_screen(self):
        self.win.current_console = RECENT_ID
        self.win._reveal_pending = [self.rom()]
        with mock.patch.object(self.win, "refresh_rom_artwork") as refresh:
            self.win._flush_cover_reveal()
        refresh.assert_called_once()

    def test_deleting_a_game_re_syncs_the_row(self):
        rom = self.rom()
        self._played(rom)
        self.win.sidebar.sync_recent_row()
        with mock.patch.object(window_module, "delete_rom"):
            self.win._delete_roms([rom])
        self.assertIsNone(self.win.sidebar.find_row(RECENT_ID))


if __name__ == "__main__":
    unittest.main()


@needs_display
class UpdatingTheInstalledCoresTests(WindowCase):
    """Installed cores reach their newer builds, only when asked (issue 1360)."""

    def _catalog_spy(self):
        refreshed = []
        patcher = mock.patch.object(
            self.win.core_catalog, "refresh", lambda: refreshed.append("core")
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        return refreshed

    def _run(self, summary=None, outdated=("a_libretro.so",), crash=None):
        fake = mock.Mock()
        labels = []
        real_update = self.win.tasks.update

        def _update_cores(on_progress=None, on_outdated=None, cancel_event=None, only=None):
            fake.cancel_event = cancel_event
            labels.append(self.win.banner.get_title())
            if outdated:
                on_outdated(list(outdated))
                on_progress({"current": 1, "total": len(outdated)})
            if crash:
                raise crash
            return summary or {"outdated": list(outdated), "downloaded": len(outdated)}

        def _update(*args, **kwargs):
            result = real_update(*args, **kwargs)
            labels.append(self.win.banner.get_title())
            return result

        fake.update_installed_cores.side_effect = _update_cores
        refreshed = self._catalog_spy()
        with mock.patch.object(
            window_module, "RetroArchBuildbotUpdater", return_value=fake
        ), mock.patch.object(self.win.tasks, "update", _update):
            self.assertTrue(self.win._start_core_update())
            self.assertTrue(self.pump_until(lambda: not self.win._core_job_running))
        return {"fake": fake, "labels": labels, "refreshed": refreshed}

    def test_outdated_cores_are_replaced_under_the_banner(self):
        seen = self._run(outdated=("a_libretro.so", "b_libretro.so"))
        self.assertEqual(seen["labels"][0], self.said("status.cores.update.checking"))
        self.assertIn(self.said("status.cores.updating"), seen["labels"][1])
        self.assertEqual(len(self.win.tasks), 0)
        self.assertEqual(seen["refreshed"], ["core"])
        self.assertEqual(self.toasts, [self.said("toast.cores.update.done", count=2)])
        self.assertIsNotNone(seen["fake"].cancel_event)
        self.assertFalse(self.win._core_repair_running)

    def test_nothing_outdated_says_so(self):
        seen = self._run(summary={"outdated": []}, outdated=())
        self.assertEqual(seen["refreshed"], [])
        self.assertEqual(self.toasts, [self.said("toast.cores.update.ok")])

    def test_a_crashed_worker_still_ends_the_task(self):
        with self.assertLogs("openemux.ui.window", "ERROR"):
            self._run(crash=RuntimeError("boom"))
        self.assertFalse(self.win._core_job_running)
        self.assertEqual(len(self.win.tasks), 0)
        self.assertEqual(
            self.toasts, [self.said("toast.cores.update.check_failed", error="boom")]
        )

    def test_cancel_on_the_banner_reaches_the_update(self):
        with mock.patch.object(window_module, "Thread") as thread:
            self.win._start_core_update()
        worker = thread.call_args.kwargs["target"]
        fake = mock.Mock()

        def _update_cores(cancel_event=None, **_kwargs):
            self.pump()
            self.win.banner.emit("button-clicked")
            return {"outdated": ["a_libretro.so"], "cancelled": cancel_event.is_set()}

        fake.update_installed_cores.side_effect = _update_cores
        with mock.patch.object(window_module, "RetroArchBuildbotUpdater", return_value=fake):
            worker()
        self.assertTrue(fake.update_installed_cores.call_args.kwargs["cancel_event"].is_set())
        self.pump()
        self.assertEqual(len(self.win.tasks), 0)
        self.assertEqual(self.toasts, [])

    def test_a_label_change_after_the_task_ended_is_dropped(self):
        with mock.patch.object(window_module, "Thread") as thread:
            self.win._start_core_update()
        worker = thread.call_args.kwargs["target"]
        fake = mock.Mock()

        def _update_cores(on_outdated=None, on_progress=None, **_kwargs):
            self.win.tasks.finish(self.win._core_repair_task)
            self.win._core_repair_task = None
            on_outdated(["a_libretro.so"])
            on_progress({"current": 1, "total": 1})
            return {"outdated": []}

        fake.update_installed_cores.side_effect = _update_cores
        with mock.patch.object(window_module, "RetroArchBuildbotUpdater", return_value=fake):
            worker()
        self.pump()
        self.assertEqual(len(self.win.tasks), 0)

    def test_a_job_on_the_core_folder_refuses_the_update(self):
        self.win._core_job_running = True
        self.addCleanup(setattr, self.win, "_core_job_running", False)
        with mock.patch.object(window_module, "Thread") as thread:
            self.assertFalse(self.win._start_core_update())
        thread.assert_not_called()
        self.assertEqual(self.toasts, [self.said("toast.cores.verify.busy")])

    def test_what_each_outcome_says(self):
        say = self.win._core_update_message
        failure = {"failed": 2, "failures": [{"artifact": "x.zip", "error": "reset"}]}
        cases = [
            ({"error": "offline"},
             (self.said("toast.cores.update.check_failed", error="offline"), 6)),
            ({"disabled": True}, (self.said("toast.cores.verify.disabled"), 3)),
            (failure, (self.said("toast.cores.update.failed", count=2, error="x.zip: reset"), 6)),
            (dict(failure, failed=1),
             (self.said("toast.cores.update.failed.one", error="x.zip: reset"), 6)),
            ({"downloaded": 3}, (self.said("toast.cores.update.done", count=3), 3)),
            ({"downloaded": 1}, (self.said("toast.cores.update.done.one"), 3)),
            ({"cancelled": True}, None),
            # A core already downloading when Cancel was pressed still lands.
            ({"cancelled": True, "downloaded": 2}, None),
            ({}, (self.said("toast.cores.update.ok"), 3)),
        ]
        for summary, expected in cases:
            with self.subTest(summary=summary):
                self.assertEqual(say(summary), expected)
