import unittest

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gdk

from openemux.ui.navigation import (
    CTX_DIALOG,
    CTX_GRID,
    CTX_GRID_SELECTION,
    CTX_INPUT_CAPTURE,
    CTX_OTHER,
    CTX_POPOVER,
    CTX_SIDEBAR,
    pane_key_command,
    resolve,
)


class ResolveTests(unittest.TestCase):
    """The pure context x action routing matrix behind the gamepad."""

    def test_popover(self):
        self.assertEqual(resolve(CTX_POPOVER, "up"), ("move", "up"))
        self.assertEqual(resolve(CTX_POPOVER, "confirm"), ("activate",))
        self.assertEqual(resolve(CTX_POPOVER, "back"), ("close-popover",))
        # X toggles the menu shut instead of opening a second one.
        self.assertEqual(resolve(CTX_POPOVER, "context"), ("close-popover",))
        self.assertEqual(resolve(CTX_POPOVER, "favorite"), ("noop",))
        self.assertEqual(resolve(CTX_POPOVER, "next_console"), ("noop",))

    def test_dialog(self):
        self.assertEqual(resolve(CTX_DIALOG, "left"), ("move", "left"))
        self.assertEqual(resolve(CTX_DIALOG, "confirm"), ("activate",))
        self.assertEqual(resolve(CTX_DIALOG, "back"), ("close-dialog",))
        # L1/R1 must not switch pages behind a modal.
        self.assertEqual(resolve(CTX_DIALOG, "prev_console"), ("noop",))
        self.assertEqual(resolve(CTX_DIALOG, "context"), ("noop",))

    def test_grid(self):
        self.assertEqual(resolve(CTX_GRID, "up"), ("move", "up"))
        self.assertEqual(resolve(CTX_GRID, "down"), ("move", "down"))
        self.assertEqual(resolve(CTX_GRID, "right"), ("move", "right"))
        # Left keeps moving until the edge, then crosses into the sidebar.
        self.assertEqual(resolve(CTX_GRID, "left"), ("move-or-sidebar",))
        self.assertEqual(resolve(CTX_GRID, "confirm"), ("activate",))
        self.assertEqual(resolve(CTX_GRID, "back"), ("focus-sidebar",))
        # The pad's X opens the game details (issue 913).
        self.assertEqual(resolve(CTX_GRID, "context"), ("details",))
        # Guide and Start work from anywhere in the main window (issue 914).
        self.assertEqual(resolve(CTX_GRID, "big_picture"), ("big-picture",))

    def test_big_picture_contexts(self):
        from openemux.ui.navigation import (
            CTX_BP_GAMES, CTX_BP_GRID, CTX_BP_OSK, CTX_BP_PAGE, CTX_BP_PANE, CTX_BP_TABS, CTX_BP_HOME,
            CTX_BP_TEXT,
        )

        # The pad means the same thing on every page of the couch layout.
        for context in (CTX_BP_HOME, CTX_BP_GAMES, CTX_BP_PANE, CTX_BP_TABS, CTX_BP_PAGE, CTX_BP_GRID,
                        CTX_BP_TEXT, CTX_BP_OSK):
            self.assertEqual(resolve(context, "up"), ("move", "up"))
            self.assertEqual(resolve(context, "big_picture"), ("big-picture",))
        for context in (CTX_BP_HOME, CTX_BP_GAMES, CTX_BP_PANE, CTX_BP_TABS, CTX_BP_PAGE, CTX_BP_GRID):
            self.assertEqual(resolve(context, "back"), ("bp-back",))
            # Android's View button searches (issue 957).
            self.assertEqual(resolve(context, "menu"), ("bp-search",))
            self.assertEqual(resolve(context, "prev_console"), ("bp-console-delta", -1))
            self.assertEqual(resolve(context, "next_console"), ("bp-console-delta", 1))
        for context in (CTX_BP_HOME, CTX_BP_GAMES, CTX_BP_PANE, CTX_BP_TABS, CTX_BP_PAGE):
            self.assertEqual(resolve(context, "confirm"), ("activate",))
            self.assertEqual(resolve(context, "search"), ("bp-search",))
        # On a game: A shows it, X is the favorite, Y its options, Menu selects.
        self.assertEqual(resolve(CTX_BP_GRID, "confirm"), ("bp-details",))
        self.assertEqual(resolve(CTX_BP_GRID, "confirm_hold"), ("selection-enter",))
        self.assertEqual(resolve(CTX_BP_GRID, "context"), ("favorite",))
        self.assertEqual(resolve(CTX_BP_GRID, "favorite"), ("bp-options",))
        # Menu (Start) on the games: the Sort and Filter chips (issue 1534).
        self.assertEqual(resolve(CTX_BP_GRID, "search"), ("bp-sort-filter",))
        self.assertEqual(resolve(CTX_BP_GRID, "range"), ("noop",))
        # A page takes X and Y for itself.
        self.assertEqual(resolve(CTX_BP_PAGE, "context"), ("bp-page-action", "context"))
        self.assertEqual(resolve(CTX_BP_PAGE, "favorite"), ("bp-page-action", "favorite"))
        self.assertEqual(resolve(CTX_BP_HOME, "range"), ("noop",))
        # The triggers' press (issue 1534): the Library's console strip on
        # every page, the keyboards' Shift, nothing in multi-select or on the desktop.
        for context in (CTX_BP_HOME, CTX_BP_GAMES, CTX_BP_PANE, CTX_BP_TABS, CTX_BP_PAGE, CTX_BP_GRID):
            self.assertEqual(resolve(context, "prev_section"), ("bp-strip-delta", -1))
            self.assertEqual(resolve(context, "next_section"), ("bp-strip-delta", 1))
        self.assertEqual(resolve(CTX_BP_OSK, "next_section"), ("bp-osk", "range"))
        self.assertEqual(resolve(CTX_BP_TEXT, "prev_section"), ("bp-page-action", "range"))
        self.assertEqual(resolve("bp-selection", "next_section"), ("noop",))
        self.assertEqual(resolve(CTX_GRID, "next_section"), ("noop",))
        self.assertEqual(resolve(CTX_SIDEBAR, "prev_section"), ("noop",))
        # The search keyboard: X, Y, Start, B and LT are its own.
        for action in ("back", "context", "favorite", "search", "range"):
            self.assertEqual(resolve(CTX_BP_OSK, action), ("bp-osk", action))
        self.assertEqual(resolve(CTX_BP_OSK, "confirm"), ("activate",))
        self.assertEqual(resolve(CTX_BP_OSK, "prev_console"), ("noop",))
        # The text keyboard page: the same shortcuts go to the page, B pops.
        self.assertEqual(resolve(CTX_BP_TEXT, "confirm"), ("activate",))
        self.assertEqual(resolve(CTX_BP_TEXT, "back"), ("bp-back",))
        for action in ("context", "favorite", "search", "range"):
            self.assertEqual(resolve(CTX_BP_TEXT, action), ("bp-page-action", action))
        self.assertEqual(resolve(CTX_BP_TEXT, "prev_console"), ("noop",))
        self.assertEqual(resolve(CTX_SIDEBAR, "search"), ("osk",))
        self.assertEqual(resolve(CTX_GRID, "favorite"), ("favorite",))

    def test_sidebar(self):
        self.assertEqual(resolve(CTX_SIDEBAR, "up"), ("move", "up"))
        self.assertEqual(resolve(CTX_SIDEBAR, "down"), ("move", "down"))
        # Both right and A step into the game list.
        self.assertEqual(resolve(CTX_SIDEBAR, "right"), ("focus-grid",))
        self.assertEqual(resolve(CTX_SIDEBAR, "confirm"), ("focus-grid",))
        self.assertEqual(resolve(CTX_SIDEBAR, "back"), ("close-search",))
        self.assertEqual(resolve(CTX_SIDEBAR, "context"), ("noop",))
        self.assertEqual(resolve(CTX_SIDEBAR, "favorite"), ("noop",))

    def test_console_switch_works_across_the_main_window(self):
        for context in (CTX_GRID, CTX_SIDEBAR, CTX_OTHER):
            self.assertEqual(resolve(context, "prev_console"), ("console-delta", -1))
            self.assertEqual(resolve(context, "next_console"), ("console-delta", 1))

    def test_other(self):
        self.assertEqual(resolve(CTX_OTHER, "down"), ("move", "down"))
        self.assertEqual(resolve(CTX_OTHER, "confirm"), ("activate",))
        self.assertEqual(resolve(CTX_OTHER, "back"), ("focus-sidebar",))
        self.assertEqual(resolve(CTX_OTHER, "context"), ("noop",))
        self.assertEqual(resolve(CTX_OTHER, "favorite"), ("noop",))


class PrimaryMenuTests(unittest.TestCase):
    """Select opens the window menu, so no workflow needs a mouse."""

    def test_the_menu_opens_from_anywhere_in_the_window(self):
        for context in (CTX_GRID, CTX_SIDEBAR, CTX_OTHER):
            with self.subTest(context=context):
                self.assertEqual(resolve(context, "menu"), ("open-menu",))

    def test_the_same_button_closes_the_menu_it_opened(self):
        """Pressing it twice must not stack a second menu on the first."""
        self.assertEqual(resolve(CTX_POPOVER, "menu"), ("close-popover",))

    def test_a_modal_dialog_keeps_the_menu_out(self):
        self.assertEqual(resolve(CTX_DIALOG, "menu"), ("noop",))

    def test_the_menu_is_inert_while_a_binding_is_captured(self):
        self.assertEqual(resolve(CTX_INPUT_CAPTURE, "menu"), ("noop",))


class InputCaptureTests(unittest.TestCase):
    """Remapping owns the pad: nothing it presses may steer the interface."""

    def test_every_action_is_inert_while_a_binding_is_captured(self):
        for action in (
            "up", "down", "left", "right",
            "confirm", "back", "context", "favorite",
            "prev_console", "next_console",
        ):
            with self.subTest(action=action):
                self.assertEqual(resolve(CTX_INPUT_CAPTURE, action), ("noop",))

    def test_back_does_not_close_the_dialog(self):
        """The regression: B on an Xbox pad closed preferences mid-capture."""
        self.assertEqual(resolve(CTX_DIALOG, "back"), ("close-dialog",))
        self.assertEqual(resolve(CTX_INPUT_CAPTURE, "back"), ("noop",))

    def test_no_key_is_claimed_for_pane_navigation(self):
        """Tab and the arrows are bindable too, so the capture keeps them."""
        for keyval in (Gdk.KEY_Right, Gdk.KEY_Tab, Gdk.KEY_BackSpace, Gdk.KEY_Up):
            with self.subTest(keyval=keyval):
                self.assertIsNone(pane_key_command(CTX_INPUT_CAPTURE, keyval))


class PaneKeyTests(unittest.TestCase):
    """Keys that cross between the console list and the game grid."""

    def test_right_from_the_sidebar_enters_the_games(self):
        """Not the header bar: GTK's own keynav would land on those buttons."""
        self.assertEqual(pane_key_command(CTX_SIDEBAR, Gdk.KEY_Right), ("focus-grid",))
        self.assertEqual(pane_key_command(CTX_SIDEBAR, Gdk.KEY_KP_Right), ("focus-grid",))

    def test_tab_toggles_between_the_two_panes(self):
        self.assertEqual(pane_key_command(CTX_SIDEBAR, Gdk.KEY_Tab), ("focus-grid",))
        self.assertEqual(pane_key_command(CTX_GRID, Gdk.KEY_Tab), ("focus-sidebar",))

    def test_backspace_returns_to_the_console_list(self):
        self.assertEqual(pane_key_command(CTX_GRID, Gdk.KEY_BackSpace), ("focus-sidebar",))

    def test_arrows_in_the_grid_move_the_focus(self):
        """The arrows are routed here rather than left to the view.

        This is the regression that made the ROM list unnavigable: the keys
        reached the card and bubbled back out without anything acting on them.
        Routing them keeps the keyboard and the gamepad on one table, and
        keeps Shift/Ctrl+arrow meaning *selection* inside the grid.
        """
        for keyval, action in (
            (Gdk.KEY_Up, "up"),
            (Gdk.KEY_Down, "down"),
            (Gdk.KEY_Right, "right"),
            (Gdk.KEY_KP_Down, "down"),
        ):
            with self.subTest(keyval=keyval):
                self.assertEqual(pane_key_command(CTX_GRID, keyval), ("move", action))

    def test_left_in_the_grid_crosses_to_the_sidebar_only_at_the_edge(self):
        self.assertEqual(pane_key_command(CTX_GRID, Gdk.KEY_Left), ("move-or-sidebar",))

    def test_grid_arrows_match_the_gamepad_routing(self):
        """Keyboard and gamepad share one table, so they cannot drift apart."""
        for keyval, action in ((Gdk.KEY_Up, "up"), (Gdk.KEY_Left, "left")):
            with self.subTest(keyval=keyval):
                self.assertEqual(
                    pane_key_command(CTX_GRID, keyval), resolve(CTX_GRID, action)
                )

    def test_shift_tab_is_left_as_the_way_out_to_the_rest_of_the_window(self):
        """Otherwise the header bar and menu stop being keyboard-reachable."""
        self.assertIsNone(pane_key_command(CTX_SIDEBAR, Gdk.KEY_Tab, shift=True))
        self.assertIsNone(pane_key_command(CTX_GRID, Gdk.KEY_Tab, shift=True))

    def test_sidebar_arrows_are_left_to_the_list_box(self):
        """It moves *and* selects, which is what makes the page follow along."""
        for keyval in (Gdk.KEY_Up, Gdk.KEY_Down, Gdk.KEY_Left):
            with self.subTest(keyval=keyval):
                self.assertIsNone(pane_key_command(CTX_SIDEBAR, keyval))

    def test_backspace_in_the_sidebar_is_not_claimed(self):
        self.assertIsNone(pane_key_command(CTX_SIDEBAR, Gdk.KEY_BackSpace))

    def test_nothing_is_claimed_outside_the_two_panes(self):
        """Dialogs, menus and the search field keep every key."""
        for context in (CTX_DIALOG, CTX_POPOVER, CTX_OTHER):
            for keyval in (Gdk.KEY_Right, Gdk.KEY_Tab, Gdk.KEY_BackSpace):
                with self.subTest(context=context, keyval=keyval):
                    self.assertIsNone(pane_key_command(context, keyval))


class SelectionKeyTests(unittest.TestCase):
    """The selection modifiers in the grid (issue #78)."""

    def test_shift_arrows_extend_the_range(self):
        self.assertEqual(
            pane_key_command(CTX_GRID, Gdk.KEY_Down, shift=True),
            ("move-select", "down", False),
        )

    def test_ctrl_shift_arrows_extend_additively(self):
        self.assertEqual(
            pane_key_command(CTX_GRID, Gdk.KEY_Up, shift=True, ctrl=True),
            ("move-select", "up", True),
        )

    def test_ctrl_arrows_move_without_selecting(self):
        self.assertEqual(
            pane_key_command(CTX_GRID, Gdk.KEY_Right, ctrl=True),
            ("move-keep", "right"),
        )

    def test_ctrl_space_toggles_the_focused_card(self):
        self.assertEqual(
            pane_key_command(CTX_GRID, Gdk.KEY_space, ctrl=True),
            ("toggle-select",),
        )
        # Plain Space is left to GTK (it activates the focused card).
        self.assertIsNone(pane_key_command(CTX_GRID, Gdk.KEY_space))

    def test_selection_context_routes_like_the_grid(self):
        self.assertEqual(
            pane_key_command(CTX_GRID_SELECTION, Gdk.KEY_Down, shift=True),
            ("move-select", "down", False),
        )


class SelectionModeResolveTests(unittest.TestCase):
    """The gamepad selection mode's button roles (issue #78)."""

    def test_holding_a_enters_the_mode_from_the_grid(self):
        self.assertEqual(resolve(CTX_GRID, "confirm_hold"), ("selection-enter",))
        # A tap still launches: nothing existing is taken away.
        self.assertEqual(resolve(CTX_GRID, "confirm"), ("activate",))

    def test_mode_button_roles(self):
        self.assertEqual(resolve(CTX_GRID_SELECTION, "confirm"), ("toggle-select",))
        self.assertEqual(resolve(CTX_GRID_SELECTION, "back"), ("selection-exit",))
        self.assertEqual(resolve(CTX_GRID_SELECTION, "favorite"), ("selection-select-all",))
        self.assertEqual(resolve(CTX_GRID_SELECTION, "context"), ("selection-actions",))
        for direction in ("up", "down", "left", "right"):
            self.assertEqual(
                resolve(CTX_GRID_SELECTION, direction), ("selection-move", direction)
            )

    def test_console_switching_still_works_inside_the_mode(self):
        self.assertEqual(resolve(CTX_GRID_SELECTION, "prev_console"), ("console-delta", -1))
        self.assertEqual(resolve(CTX_GRID_SELECTION, "next_console"), ("console-delta", 1))

    def test_hold_is_inert_where_it_has_no_meaning(self):
        self.assertEqual(resolve(CTX_GRID_SELECTION, "confirm_hold"), ("noop",))
        self.assertEqual(resolve(CTX_DIALOG, "confirm_hold"), ("noop",))
        self.assertEqual(resolve(CTX_POPOVER, "confirm_hold"), ("noop",))


class AnActionTheContextHasNoUseForTests(unittest.TestCase):
    """The pad sends every action everywhere; most contexts ignore most."""

    def test_the_grid_ignores_what_it_has_no_verb_for(self):
        self.assertEqual(resolve(CTX_GRID, "not-an-action"), ("noop",))

    def test_selection_mode_ignores_the_same_way(self):
        self.assertEqual(resolve(CTX_GRID_SELECTION, "not-an-action"), ("noop",))


class MovingAConsoleFromTheSidebarTests(unittest.TestCase):
    """Issue #386: the order has to be reachable without a pointer."""

    def test_ctrl_up_and_ctrl_down_move_the_console_itself(self):
        self.assertEqual(
            pane_key_command(CTX_SIDEBAR, Gdk.KEY_Up, ctrl=True), ("move-console", -1)
        )
        self.assertEqual(
            pane_key_command(CTX_SIDEBAR, Gdk.KEY_Down, ctrl=True), ("move-console", 1)
        )
        self.assertEqual(
            pane_key_command(CTX_SIDEBAR, Gdk.KEY_KP_Down, ctrl=True),
            ("move-console", 1),
        )

    def test_plain_arrows_are_left_to_the_list_box(self):
        # It moves and selects in one go, which is what makes the page follow.
        self.assertIsNone(pane_key_command(CTX_SIDEBAR, Gdk.KEY_Down, ctrl=False))


if __name__ == "__main__":
    unittest.main()
