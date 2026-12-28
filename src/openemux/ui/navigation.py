"""Routes gamepad actions into GTK focus movement and window commands.

The decision half is pure (``resolve``: context x action -> command) so it can
be unit tested without a display; ``NavigationController`` executes the
commands against the live widget tree and keeps the bottom-bar hints in step
with where the user is and what device they last touched.

Keyboard navigation itself is GTK's native keynav (arrows/Tab/Enter work once
the cards are focusable); the controller only listens to key presses to switch
the hints to their keyboard variant.
"""

import logging

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw, Gdk, GLib

from openemux.core import controller_glyphs

logger = logging.getLogger(__name__)

# Focus contexts, from the innermost scope out.
CTX_INPUT_CAPTURE = "input-capture"
CTX_POPOVER = "popover"
CTX_DIALOG = "dialog"
CTX_GRID = "grid"
# The grid while gamepad selection mode is on (issue #78): entered by holding
# Ⓐ on a card, left with Ⓑ; the pad's buttons change roles inside it.
CTX_GRID_SELECTION = "grid-selection"
CTX_SIDEBAR = "sidebar"
CTX_OTHER = "other"
# Big Picture, the couch layout, Android's gamepad layout (issue 957): the
# focus is on the Shelf, the games page's chips, a game's details page, the
# tab rail, a page of rows, the search keyboard, the library grid (which
# keeps the grid's own behaviours, with the mode's buttons), the pad file
# browser or the in-game pause menu.
CTX_BP_HOME = "bp-home"
CTX_BP_GAMES = "bp-games"
CTX_BP_PANE = "bp-pane"
CTX_BP_TABS = "bp-tabs"
CTX_BP_PAGE = "bp-page"
CTX_BP_OSK = "bp-osk"
CTX_BP_GRID = "bp-grid"
CTX_BP_BROWSER = "bp-browser"
CTX_BP_PAUSE = "bp-pause"
# The grid in multi-select (the Menu button, as on Android).
CTX_BP_SELECTION = "bp-selection"
# The text keyboard page (a settings value): its keyboard takes X, Y,
# Start and LT, which on any other page go to the page.
CTX_BP_TEXT = "bp-text"
BP_CONTEXTS = {
    CTX_BP_HOME, CTX_BP_GAMES, CTX_BP_PANE, CTX_BP_TABS, CTX_BP_PAGE, CTX_BP_OSK, CTX_BP_GRID,
    CTX_BP_BROWSER, CTX_BP_PAUSE, CTX_BP_SELECTION, CTX_BP_TEXT,
}

#: What the keyboard presses for each pad action, for the hints of Big
#: Picture when a keyboard is driving it.
BP_KEYBOARD_GLYPHS = {
    "confirm": "Enter",
    "confirm_hold": "Enter⏳",
    "back": "Esc",
    # The pad's X and Y, as keys (issue 957): Ctrl+D is the favorite, as on
    # the desktop, and X is the favorite in Big Picture's games.
    "context": "Ctrl+D",
    "favorite": "Alt+Enter",
    "consoles": "Tab",
    # The triggers' press (issue 1534): the Library's console strip.
    "triggers": "PgUp/PgDn",
    # Menu's Sort / filter has no key: Up from the games reaches the chips.
    "sort": None,
    "menu": "Menu",
    "start": "Ctrl+F",
    "guide": "F11",
    "directions": "✚",
    "range": "Shift+✚",
    # Android's View (search) and Menu (multi-select) buttons, as keys.
    "search": "Ctrl+F",
    "select": "Menu",
}

#: The keys the tab bar names at its ends: Shift+Tab steps back, Tab forward.
BP_BAR_KEYS = {"consoles": "Shift+Tab/Tab"}

# Input sources for the hint bar.
SOURCE_GAMEPAD = "gamepad"
SOURCE_KEYBOARD = "keyboard"
SOURCE_MOUSE = "mouse"

_DIRECTIONS = {"up", "down", "left", "right"}

_GTK_DIRECTIONS = {
    "up": Gtk.DirectionType.UP,
    "down": Gtk.DirectionType.DOWN,
    "left": Gtk.DirectionType.LEFT,
    "right": Gtk.DirectionType.RIGHT,
}

#: Keys that mean the user is steering with the keyboard (for hint switching).
_KEYNAV_KEYVALS = {
    Gdk.KEY_Up, Gdk.KEY_Down, Gdk.KEY_Left, Gdk.KEY_Right,
    Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab, Gdk.KEY_Return, Gdk.KEY_KP_Enter,
    Gdk.KEY_Escape, Gdk.KEY_space, Gdk.KEY_Menu, Gdk.KEY_F6,
}


def resolve(context, action):
    """Map a (focus context, nav action) pair to an executable command.

    Commands are plain tuples so this stays testable without GTK:
      ("move", direction)        directional focus within the current scope
      ("move-or-sidebar",)       move left; at the grid's edge go to sidebar
      ("activate",)              activate the focused widget
      ("close-popover",)         dismiss the open popover
      ("close-dialog",)          close the open dialog (fires close response)
      ("focus-sidebar",)         move focus to the console list
      ("focus-grid",)            move focus into the game grid
      ("context-menu",)          open the focused card's context menu
      ("details",)               open the focused card's game details dialog
      ("big-picture",)           Big Picture on and off (the couch layout)
      ("osk",)                   open the on-screen keyboard over the search box
      ("bp-back",)               Big Picture: close the keyboard, else pop the page
      ("bp-console-delta", n)    Big Picture: the previous/next tab (or the details' game)
      ("bp-strip-delta", n)      Big Picture: the previous/next console on the Library's strip
      ("bp-sort-filter",)        Big Picture: the Library's Sort and Filter chips
      ("bp-search",)             Big Picture: the search keyboard over the games
      ("bp-details",)            Big Picture: the focused game's details page
      ("bp-options",)            Big Picture: the focused game's options sheet
      ("bp-remove-selected",)    Big Picture: remove the selected games (asks first)
      ("bp-share-selected",)     Big Picture: share the selected games
      ("bp-pause-back",)         Big Picture: the pause menu's B
      ("bp-pause-close",)        Big Picture: back to the game
      ("bp-pause-slot", n)       Big Picture: the pause menu's save slot
      ("bp-osk", action)         Big Picture: a pad shortcut on the keyboard
      ("bp-page-action", action) Big Picture: X or Y, for the page to take
      ("open-menu",)             open the window's primary (hamburger) menu
      ("favorite",)              toggle favourite on the focused card
      ("console-delta", n)       select previous/next console (wraps)
      ("move-console", n)        move the focused console up/down the sidebar
      ("close-search",)          leave search mode if it is open
      ("noop",)                  nothing sensible in this context
    """
    # Remapping owns the pad exclusively: while the preferences dialog waits
    # for a button, every action is inert. Otherwise B (the "back" token on an
    # Xbox pad) would close the dialog instead of being stored as a binding.
    if context == CTX_INPUT_CAPTURE:
        return ("noop",)

    if context == CTX_POPOVER:
        if action in _DIRECTIONS:
            return ("move", action)
        if action == "confirm":
            return ("activate",)
        # A menu button toggles the menu it opened, rather than stacking a
        # second one on top of it.
        if action in ("back", "context", "menu"):
            return ("close-popover",)
        return ("noop",)

    if context == CTX_DIALOG:
        if action in _DIRECTIONS:
            return ("move", action)
        if action == "confirm":
            return ("activate",)
        if action == "back":
            return ("close-dialog",)
        return ("noop",)

    if context in BP_CONTEXTS:
        return _resolve_big_picture(context, action)

    # Main window: the primary menu is reachable from anywhere, which is what
    # makes Preferences, Shortcuts and About available without a mouse.
    if action == "menu":
        return ("open-menu",)
    # The Guide button and Start, from anywhere in the main window (issue 914).
    if action == "big_picture":
        return ("big-picture",)
    if action == "search":
        return ("osk",)

    # Main window: console switching works from anywhere.
    if action == "prev_console":
        return ("console-delta", -1)
    if action == "next_console":
        return ("console-delta", 1)

    if context == CTX_GRID:
        if action == "left":
            return ("move-or-sidebar",)
        if action in _DIRECTIONS:
            return ("move", action)
        if action == "confirm":
            return ("activate",)
        if action == "confirm_hold":
            # Holding Ⓐ on a card enters selection mode (issue #78); a tap
            # still launches, so nothing existing is taken away.
            return ("selection-enter",)
        if action == "back":
            return ("focus-sidebar",)
        if action == "context":
            # The pad's X opens the game details (issue 913): everything the
            # popover offers, without the nested submenus a D-pad has to walk.
            return ("details",)
        if action == "favorite":
            return ("favorite",)
        return ("noop",)

    if context == CTX_GRID_SELECTION:
        if action in _DIRECTIONS:
            # The controller extends the range while a trigger is held (the
            # pad's Shift), otherwise just moves the cursor.
            return ("selection-move", action)
        if action == "confirm":
            return ("toggle-select",)
        if action == "confirm_hold":
            return ("noop",)
        if action == "favorite":
            # No single card to favorite inside the mode; Ⓨ becomes the
            # select-all / clear-all toggle.
            return ("selection-select-all",)
        if action == "context":
            return ("selection-actions",)
        if action == "back":
            return ("selection-exit",)
        return ("noop",)

    if context == CTX_SIDEBAR:
        if action in ("right", "confirm"):
            return ("focus-grid",)
        if action in _DIRECTIONS:
            return ("move", action)
        if action == "back":
            return ("close-search",)
        return ("noop",)

    # Focus is elsewhere (header buttons, search entry, nothing).
    if action in _DIRECTIONS:
        return ("move", action)
    if action == "confirm":
        return ("activate",)
    if action == "back":
        return ("focus-sidebar",)
    return ("noop",)


#: Arrow keys as navigation actions, so the keyboard reuses the gamepad routing.
_ARROW_ACTIONS = {
    Gdk.KEY_Up: "up", Gdk.KEY_KP_Up: "up",
    Gdk.KEY_Down: "down", Gdk.KEY_KP_Down: "down",
    Gdk.KEY_Left: "left", Gdk.KEY_KP_Left: "left",
    Gdk.KEY_Right: "right", Gdk.KEY_KP_Right: "right",
}


#: The triggers' press (issue 1534), apart from their held "range" state.
_SECTION_ACTIONS = ("prev_section", "next_section")


def _resolve_big_picture(context, action):
    """The couch layout's half of :func:`resolve`, Android's buttons (issue 957).

    A opens, B goes back one level and never leaves the mode, the shoulders
    walk the tabs (issue 1534), the triggers' press the Library's console
    strip, View is search and Guide is the way out. On the games: A opens the
    details page, X is the favorite, Y the options sheet, holding A
    multi-select and Menu the Sort and Filter chips. The pad's "menu" action
    is View; its "search" action is Menu (Start).

    The triggers keep their held state for range selection: in multi-select
    their press means nothing, and on a keyboard it is the Shift.
    """
    if context == CTX_BP_PAUSE:
        if action in _DIRECTIONS:
            return ("move", action)
        if action == "confirm":
            return ("activate",)
        if action == "back":
            return ("bp-pause-back",)
        if action in ("big_picture", "search"):
            return ("bp-pause-close",)
        if action in ("prev_console", "next_console"):
            return ("bp-pause-slot", -1 if action == "prev_console" else 1)
        return ("noop",)
    if action == "big_picture":
        return ("big-picture",)
    if context == CTX_BP_OSK:
        if action in _DIRECTIONS:
            return ("move", action)
        if action == "confirm":
            return ("activate",)
        if action in ("back", "context", "favorite", "search", "range"):
            return ("bp-osk", action)
        if action in _SECTION_ACTIONS:
            return ("bp-osk", "range")
        return ("noop",)
    if context == CTX_BP_TEXT:
        if action in _DIRECTIONS:
            return ("move", action)
        if action == "confirm":
            return ("activate",)
        if action == "back":
            return ("bp-back",)
        if action in ("context", "favorite", "search", "range"):
            return ("bp-page-action", action)
        if action in _SECTION_ACTIONS:
            return ("bp-page-action", "range")
        return ("noop",)
    if context == CTX_BP_SELECTION:
        if action in _DIRECTIONS:
            return ("selection-move", action)
        if action == "confirm":
            return ("toggle-select",)
        if action == "context":
            return ("selection-select-all",)
        if action == "favorite":
            return ("bp-remove-selected",)
        if action == "menu":
            return ("bp-share-selected",)
        if action in ("back", "search"):
            return ("selection-exit",)
        return ("noop",)
    if action in _DIRECTIONS:
        return ("move", action)
    if action == "back":
        return ("bp-back",)
    if action == "menu":
        return ("bp-search",)
    if action == "prev_console":
        return ("bp-console-delta", -1)
    if action == "next_console":
        return ("bp-console-delta", 1)
    if action in _SECTION_ACTIONS:
        return ("bp-strip-delta", -1 if action == "prev_section" else 1)
    if context == CTX_BP_GRID:
        if action == "confirm":
            return ("bp-details",)
        if action == "confirm_hold":
            return ("selection-enter",)
        if action == "context":
            return ("favorite",)
        if action == "favorite":
            return ("bp-options",)
        if action == "search":
            return ("bp-sort-filter",)
        return ("noop",)
    if action == "confirm":
        return ("activate",)
    if action == "search":
        return ("bp-search",)
    if action in ("context", "favorite"):
        return ("bp-page-action", action)
    return ("noop",)


def pane_key_command(context, keyval, shift=False, ctrl=False):
    """Command for a key inside the library, or None to leave it to GTK.

    Three things are claimed here.

    The pane crossings: Right out of the sidebar would otherwise walk into the
    header-bar buttons rather than into the games.

    The arrows *inside the grid*: they are routed through the same table the
    gamepad uses, so the pad and the keyboard cannot drift apart -- and so a
    Shift or Ctrl held with them means selection here rather than whatever the
    view would do with it.

    And the selection modifiers (issue #78): Shift+arrows range from the
    anchor, Ctrl+arrows move without selecting, Ctrl+Shift+arrows add the
    range, Ctrl+Space toggles the focused card.
    """
    # While a binding is being captured the keys belong to the capture, not to
    # pane navigation: Tab and the arrows are bindable like anything else.
    if context == CTX_INPUT_CAPTURE:
        return None

    # Shift+Tab is deliberately not claimed: it stays the way out to the rest
    # of the window, so the header bar and menu remain keyboard-reachable.
    forward_tab = keyval in (Gdk.KEY_Tab, Gdk.KEY_KP_Tab) and not shift

    if context == CTX_SIDEBAR:
        if keyval in (Gdk.KEY_Right, Gdk.KEY_KP_Right) or forward_tab:
            return ("focus-grid",)
        # Ctrl+Up/Ctrl+Down move the console itself (issue #386). The sidebar
        # is driven by the keyboard and the gamepad as much as by the pointer,
        # and drag-and-drop is unusable from either -- so the arrangement has
        # to be reachable without one.
        if ctrl and keyval in (Gdk.KEY_Up, Gdk.KEY_KP_Up):
            return ("move-console", -1)
        if ctrl and keyval in (Gdk.KEY_Down, Gdk.KEY_KP_Down):
            return ("move-console", 1)
        # Plain Up/Down are left alone: the list box moves *and* selects, which
        # is what makes the page follow the highlighted console.
        return None

    if context in (CTX_GRID, CTX_GRID_SELECTION):
        if keyval == Gdk.KEY_BackSpace or forward_tab:
            return ("focus-sidebar",)
        if keyval in (Gdk.KEY_space, Gdk.KEY_KP_Space) and ctrl:
            return ("toggle-select",)
        action = _ARROW_ACTIONS.get(keyval)
        if action is not None:
            if ctrl and shift:
                return ("move-select", action, True)
            if shift:
                return ("move-select", action, False)
            if ctrl:
                return ("move-keep", action)
            return resolve(context, action)
        return None

    return None


class NavigationController:
    """Executes navigation commands and owns the bottom-bar hint state."""

    def __init__(self, window):
        self.window = window
        self.gamepad_connected = False
        self._source = SOURCE_MOUSE
        self._hint_state = None
        # True while a trigger (the pad's Shift) is held; see on_gamepad_action.
        self.range_held = False
        # Gtk.Popover.popup() animates, so focus has not reached the menu by the
        # time the next button press arrives. Tracking the popover we opened
        # keeps the routing correct in that window.
        self._tracked_popover = None
        # The last widget focused in the window proper (not inside a dialog or
        # a menu). Closing a transient scope can leave the window with no focus
        # at all, which strands a controller-only user: this is what goes back.
        self._focus_before_scope = None
        # Where to go back to when a menu *we* opened closes. Opening a menu
        # moves focus onto its button first, so by the time it closes
        # _focus_before_scope says "the menu button" -- which is not where the
        # user was.
        self._restore_target = None

        # Capture phase: the pane keys have to be claimed before GTK's own
        # keynav sees them, otherwise Right out of the sidebar lands on the
        # header-bar buttons instead of the game grid.
        key_watch = Gtk.EventControllerKey()
        key_watch.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        key_watch.connect("key-pressed", self._on_key_watch)
        window.add_controller(key_watch)

        # A *click*, not pointer motion: moving the focus scrolls the grid under
        # a stationary pointer, and the motion events that produces used to flip
        # the source back to mouse, hiding the hints and resizing the bar — which
        # reflowed the grid and fed the loop again. Clicks are intentional.
        click_watch = Gtk.GestureClick()
        click_watch.set_button(0)
        click_watch.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        click_watch.connect("pressed", self._on_click_watch)
        window.add_controller(click_watch)

        # Context changes without input (page loads, dialogs opening) refresh
        # the hints lazily on the next focus change.
        window.connect("notify::focus-widget", self._on_focus_changed)

    # ----- focus bookkeeping ----------------------------------------------

    def _on_focus_changed(self, *_args):
        focus = self._focus_widget()
        if focus is not None:
            # Remember only the window proper: restoring focus *into* a dialog
            # that has since closed would be worse than leaving it nowhere.
            if self._scope_for(focus) is None:
                self._focus_before_scope = focus
        else:
            self.restore_focus()
        self.refresh_hints()

    def _is_restorable(self, widget):
        """True when ``widget`` is still a live, visible part of this window."""
        if widget is None:
            return False
        return (
            widget.get_root() is self.window
            and widget.get_mapped()
            and widget.get_sensitive()
        )

    def _remember_restore_target(self):
        """Snapshot where the user is, before opening a menu moves them."""
        focus = self._focus_widget()
        self._restore_target = focus if self._scope_for(focus) is None else None

    def restore_focus(self):
        """Put focus back where it was before a dialog or menu took over.

        A closing Adw.Dialog does not always hand focus back, and a window with
        nothing focused is a dead end on a controller: every direction resolves
        against a context of "nowhere". Falls back to the grid, which is where
        the user was looking anyway.
        """
        target = self._restore_target or self._focus_before_scope
        self._restore_target = None
        if self._is_restorable(target):
            target.grab_focus()
            return True
        self._focus_before_scope = None
        self._cmd_focus_grid()
        return self._focus_widget() is not None

    def _restore_focus_idle(self):
        # GLib repeats a callback that returns True, and restore_focus reports
        # whether it succeeded, so the two must not be wired together directly.
        self.restore_focus()
        return False

    # ----- input-source tracking ------------------------------------------

    def _on_key_watch(self, _controller, keyval, _keycode, state):
        if keyval in _KEYNAV_KEYVALS:
            self._set_source(SOURCE_KEYBOARD)
        return self.handle_pane_key(keyval, state)

    def handle_pane_key(self, keyval, state):
        """Move between the sidebar and the grid. True when the key is claimed.

        Only these crossings are intercepted; everything else is left to GTK's
        keynav, which still moves within a pane. Right out of the sidebar would
        otherwise walk into the header-bar buttons rather than the games.
        """
        if self._active_popover() is not None:
            return False
        focus = self._focus_widget()
        # Never steal keys from a text field: Backspace and Tab belong to it.
        if isinstance(focus, (Gtk.Editable, Gtk.Text)):
            return False

        if self._big_picture_on():
            # The keyboard's Menu key is the pad's Menu: multi-select on the
            # games, as on Android (issue 957).
            if keyval == Gdk.KEY_Menu and self._active_popover() is None:
                if self.current_context() == CTX_BP_GRID:
                    self._cmd_selection_enter()
                    self.refresh_hints()
                return True
            # The pad's X and Y, as keys (BP_KEYBOARD_GLYPHS): the page's
            # own meaning, whatever the desktop binds them to.
            ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
            alt = bool(state & Gdk.ModifierType.ALT_MASK)
            if ctrl and keyval in (Gdk.KEY_d, Gdk.KEY_D):
                self.dispatch("context")
                return True
            if alt and keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_ISO_Enter):
                self.dispatch("favorite")
                return True
            # The arrows on the games go through the pad's table, so the
            # keyboard and the pad cannot drift apart: Up from the top row
            # leaves the grid for the controls above it (issue 957).
            action = _ARROW_ACTIONS.get(keyval)
            if action is not None and not state & (
                Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK | Gdk.ModifierType.ALT_MASK
            ):
                if self.current_context() in (CTX_BP_GRID, CTX_BP_SELECTION):
                    self.dispatch(action)
                    return True
                # The on-screen keyboard walks its staggered rows the same
                # way under the arrows as under the D-pad (issue 961).
                if self._pad_mover(focus) is not None:
                    self._cmd_move(action)
                    return True
            # Page Up and Page Down are the keyboard's triggers (issue 1534).
            if keyval in (Gdk.KEY_Page_Up, Gdk.KEY_Page_Down) and not state & (
                Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK | Gdk.ModifierType.ALT_MASK
            ):
                self.dispatch("prev_section" if keyval == Gdk.KEY_Page_Up else "next_section")
                return True
            # Tab and Shift+Tab are the keyboard's shoulders: the tabs, or
            # the game beside on a game's details page.
            if keyval in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab):
                delta = -1 if (keyval == Gdk.KEY_ISO_Left_Tab or state & Gdk.ModifierType.SHIFT_MASK) else 1
                if self.window.big_picture_shell.step_console(delta):
                    self.refresh_hints()
                    return True
            return False
        command = pane_key_command(
            self.current_context(),
            keyval,
            shift=bool(state & Gdk.ModifierType.SHIFT_MASK),
            ctrl=bool(state & Gdk.ModifierType.CONTROL_MASK),
        )
        if command is None:
            return False
        self._execute(command)
        self.refresh_hints()
        return True

    def _on_click_watch(self, _gesture, _n_press, _x, _y):
        self._set_source(SOURCE_MOUSE)

    def _set_source(self, source):
        if self._source != source:
            self._source = source
            self._sync_focus_visibility()
            self.refresh_hints()
            self._sync_bar_glyphs()

    def _sync_bar_glyphs(self):
        shell = getattr(self.window, "big_picture_shell", None)
        if shell is not None and self._big_picture_on():
            shell.sync_glyphs()

    def bar_glyphs(self):
        """The shoulders' and triggers' names Big Picture draws on its bars (issue 1534).

        The pad's while one is in hand, else the keys standing in for them,
        as the hint bar does.
        """
        if self._source == SOURCE_GAMEPAD and self.gamepad_connected:
            glyphs = self.glyphs()
            return {"consoles": glyphs["consoles"], "triggers": glyphs["triggers"]}
        return {"consoles": BP_BAR_KEYS["consoles"], "triggers": BP_KEYBOARD_GLYPHS["triggers"]}

    def _sync_focus_visibility(self):
        """Force focus rings on while steering with a pad.

        GTK only draws focus after it decides the interaction was a keyboard
        one; focus moved programmatically from the reader thread does not
        always qualify, and a controller user with no visible focus has no idea
        where they are. The class turns :focus into a visible ring in CSS.
        """
        if self._source == SOURCE_MOUSE:
            self.window.remove_css_class("keynav-active")
        else:
            self.window.add_css_class("keynav-active")

    # ----- gamepad plumbing (called via GLib.idle_add from the reader) ----

    def on_gamepad_action(self, action):
        self._set_source(SOURCE_GAMEPAD)
        # The triggers are the pad's Shift (issue #78): their held state is
        # tracked here, not dispatched, and read by the selection-move command.
        if action == "range_on":
            self.range_held = True
            return False
        if action == "range_off":
            self.range_held = False
            return False
        if action == "pause_menu":
            # The pause gesture during a game (issue 957): not a navigation
            # action, the window opens its menu over the game.
            self.window.open_pause_menu()
            return False
        self.dispatch(action)
        return False

    def on_gamepad_connected(self, name):
        if not self.gamepad_connected:
            # Which family's letters the hint bar draws (issue 914). A pad
            # joining another leaves it to on_gamepad_active.
            self.gamepad_name = name
        self.gamepad_connected = True
        self.window._toast(self.window.t("toast.gamepad.connected", name=name))
        self.refresh_hints(force=True)
        self._sync_pad_presence()
        return False

    def on_gamepad_active(self, name):
        """Another pad is in hand: the hint bar draws its letters."""
        self.gamepad_name = name
        self.refresh_hints(force=True)
        self._sync_bar_glyphs()
        return False

    def _big_picture_on(self):
        return bool(getattr(self.window, "big_picture", False))

    def _sync_pad_presence(self):
        shell = getattr(self.window, "big_picture_shell", None)
        if shell is not None:
            shell.sync_status()

    def glyphs(self):
        """The hint bar's gamepad labels, for the pad in hand or the preference."""
        config = getattr(self.window, "config_manager", None)
        preference = config.get_controller_glyph_family() if config is not None else controller_glyphs.AUTO
        swap = bool(config.get_swap_confirm_cancel()) if config is not None else False
        family = controller_glyphs.resolve_family(preference, getattr(self, "gamepad_name", ""))
        return controller_glyphs.glyphs(family, swap_confirm_cancel=swap)

    def on_gamepad_disconnected(self):
        self.gamepad_connected = False
        if self._source == SOURCE_GAMEPAD:
            self._source = SOURCE_MOUSE
        self.window._toast(self.window.t("toast.gamepad.disconnected"))
        self.refresh_hints()
        self._sync_pad_presence()
        return False

    # ----- context resolution ---------------------------------------------

    def _focus_widget(self):
        return self._focus_root().get_focus()

    def _focus_root(self):
        """The window the pad steers: Big Picture's pause menu while it shows (issue 957)."""
        pause = getattr(self.window, "pause_menu", None)
        if pause is not None and getattr(self.window, "pause_menu_open", False):
            return pause
        return self.window

    def _scope_for(self, widget):
        """Innermost popover or dialog holding ``widget``, else None."""
        node = widget
        while node is not None and node is not self.window:
            if isinstance(node, Gtk.Popover):
                return node
            if isinstance(node, Adw.Dialog):
                return node
            node = node.get_parent()
        return None

    def _active_popover(self):
        """The popover the user is in, whether or not focus has landed yet."""
        scope = self._scope_for(self._focus_widget())
        if isinstance(scope, Gtk.Popover):
            return scope
        tracked = self._tracked_popover
        if tracked is not None and tracked.get_mapped():
            return tracked
        self._tracked_popover = None
        return None

    def current_context(self):
        # Checked first, and on the main thread: the navigator thread only
        # notices the suspend flag on its next poll, so an action already in
        # flight when the capture started still has to be dropped here.
        if getattr(self.window, "input_capture_active", False):
            return CTX_INPUT_CAPTURE
        focus = self._focus_widget()
        scope = self._scope_for(focus)
        if isinstance(scope, Adw.Dialog):
            return CTX_DIALOG
        if self._active_popover() is not None:
            return CTX_POPOVER
        in_grid = False
        node = focus
        while node is not None and node is not self.window:
            if node is getattr(self.window, "console_list", None):
                return CTX_SIDEBAR
            if self._is_current_grid(node):
                in_grid = True
                break
            node = node.get_parent()
        pause = getattr(self.window, "pause_menu", None)
        if pause is not None and getattr(self.window, "pause_menu_open", False):
            return CTX_BP_PAUSE
        if in_grid and getattr(self.window, "selection_mode_active", False):
            return CTX_BP_SELECTION if self._big_picture_on() else CTX_GRID_SELECTION
        if self._big_picture_on():
            if in_grid:
                return CTX_BP_GRID
            return self.window.big_picture_shell.context_for(focus)
        if in_grid:
            return CTX_GRID
        return CTX_OTHER

    def _current_grid(self):
        # The controller exists before the first refresh_library() builds any
        # page, and a focus notify can arrive in that window.
        pages = getattr(self.window, "pages", None)
        if pages is None:
            return None
        return pages.grid_for(self.window.current_console)

    def _is_current_grid(self, node):
        """Whether ``node`` is the page's grid -- or one of them.

        A grouped page is several grids behind one façade (issue #384), so
        walking up from the focused widget can no longer end in an identity
        check against a single object.
        """
        grid = self._current_grid()
        if grid is None:
            return False
        if getattr(grid, "is_group", False):
            return grid.holds_widget(node)
        return node is grid

    # ----- dispatch --------------------------------------------------------

    def dispatch(self, action):
        context = self.current_context()
        command = resolve(context, action)
        logger.debug("nav dispatch: context=%s action=%s -> %s", context, action, command)
        self._execute(command)
        self.refresh_hints()

    def _execute(self, command):
        handler = getattr(self, "_cmd_" + command[0].replace("-", "_"), None)
        if handler:
            handler(*command[1:])

    def _cmd_noop(self):
        pass

    # -- selection commands (issue #78) --------------------------------------

    def _focused_item_and_grid(self):
        grid = self._current_grid()
        if grid is None:
            return None, None
        root = self.window.get_focus()
        item = grid.item_for_widget(root) if root is not None else None
        return item, grid

    def _cmd_move_keep(self, direction):
        """Ctrl+arrows: the cursor travels, the selection and anchor stay."""
        self._cmd_move(direction)
        item, grid = self._focused_item_and_grid()
        if item is not None:
            grid.note_cursor(item, keep_anchor=True)

    def _cmd_move_select(self, direction, additive=False):
        """Shift(+Ctrl)+arrows: move the cursor and grow the range to it.

        The range roots at the card focused *before* the move -- plain-arrow
        navigation moves focus without touching the selection model, so the
        first Shift+arrow of a sequence must re-anchor at where the user
        actually stands (file-manager behavior); the grid keeps the anchor
        for the follow-up presses of the same sequence.
        """
        item, grid = self._focused_item_and_grid()
        if item is not None:
            grid.begin_range_from(item)
        self._cmd_move(direction)
        item, grid = self._focused_item_and_grid()
        if item is not None:
            grid.extend_selection_to(item, additive=additive)

    def _cmd_toggle_select(self):
        item, grid = self._focused_item_and_grid()
        if item is not None:
            grid.toggle_item(item)

    def _cmd_selection_enter(self):
        item, grid = self._focused_item_and_grid()
        if item is None:
            return
        grid.select_item(item)
        self.window.enter_selection_mode()

    def _cmd_selection_exit(self):
        self.window.leave_selection_mode(clear=True)

    def _cmd_selection_move(self, direction):
        """D-pad in selection mode: with a trigger held it ranges, else moves."""
        if getattr(self, "range_held", False):
            self._cmd_move_select(direction)
        else:
            self._cmd_move_keep(direction)

    def _cmd_selection_select_all(self):
        grid = self._current_grid()
        if grid is not None:
            grid.toggle_select_all()

    def _cmd_selection_actions(self):
        self.window.focus_selection_actions()

    def _cmd_move(self, direction):
        focus = self._focus_widget()
        # Scope the move to the open menu/dialog so it cannot escape into the
        # window behind it.
        scope = self._active_popover() or self._scope_for(focus) or self._focus_root()
        if focus is None and scope is self.window:
            self._cmd_focus_grid()
            return
        # A Big Picture number row spends Left and Right on its value.
        if direction in ("left", "right") and callable(getattr(focus, "step", None)):
            if focus.step(1 if direction == "right" else -1):
                return
        # Big Picture's keyboard walks its own staggered rows (issue 961).
        mover = self._pad_mover(focus)
        if mover is not None and mover(direction, focus):
            return
        if self._leave_tab_bar_down(direction, focus):
            return
        scope.child_focus(_GTK_DIRECTIONS[direction])
        if self._cross_group_if_stuck(direction, focus):
            # The next group may take the focus only in an idle (a card not
            # built yet): the move is not stuck, whatever the focus says now.
            return
        self._leave_grid_up_if_stuck(direction, focus)
        self._leave_grid_down_if_stuck(direction, focus)
        self._reach_tab_bar_if_stuck(direction, focus, scope)

    def _big_picture_page_focus(self, focus, scope):
        """Whether ``focus`` is on a Big Picture page: no menu, no dialog, no pause menu."""
        if not self._big_picture_on() or focus is None or scope is not self.window:
            return False
        shell = self.window.big_picture_shell
        return not shell.search_open and not shell.splash.shown

    def _leave_tab_bar_down(self, direction, focus):
        """Big Picture: Down from the tab bar lands on the page's own first place (issue 1534)."""
        if direction != "down" or not self._big_picture_page_focus(focus, self._focus_root()):
            return False
        shell = self.window.big_picture_shell
        if not shell.in_tab_bar(focus):
            return False
        shell.focus_page()
        return True

    def _reach_tab_bar_if_stuck(self, direction, previous_focus, scope):
        """Big Picture: Up from a page's top row reaches the tab bar (issue 1534).

        Only when the move landed nowhere, and not in multi-select, which
        stays on the games.
        """
        if direction != "up" or not self._big_picture_page_focus(previous_focus, scope):
            return
        if getattr(self.window, "selection_mode_active", False):
            return
        if self._focus_widget() is not previous_focus:
            return
        shell = self.window.big_picture_shell
        if not shell.in_tab_bar(previous_focus):
            shell.focus_tabs()

    @staticmethod
    def _pad_mover(focus):
        """The ``pad_move`` of the nearest ancestor that walks its own focus, else None."""
        node = focus
        while isinstance(node, Gtk.Widget):
            mover = getattr(node, "pad_move", None)
            if callable(mover):
                return mover
            node = node.get_parent()
        return None

    def _leave_grid_up_if_stuck(self, direction, previous_focus):
        """Big Picture: Up from the games' top row reaches the controls above.

        The grid view keeps the focus at its top row, so the D-pad never got
        to the chips or the view switch (issue 957). Only when the move did
        not land anywhere, and not in multi-select, which stays on the games.
        """
        if direction != "up" or not self._big_picture_on():
            return
        if getattr(self.window, "selection_mode_active", False):
            return
        if previous_focus is None or self._focus_widget() is not previous_focus:
            return
        node = previous_focus
        while node is not None and not self._is_current_grid(node):
            node = node.get_parent()
        if node is None:
            return
        self.window.big_picture_shell.library.focus_above_grid()

    def _leave_grid_down_if_stuck(self, direction, previous_focus):
        """Desktop: Down from the games' last row reaches the tip's "Show me".

        GtkGridView keeps the focus at its last row, so the D-pad could never
        get to the tip bar (issue 1299). Only when the move landed nowhere,
        "Show me" is on screen, and not in multi-select. Never out of a menu
        or dialog: a popover's parent is the card it opened from, so the walk
        up from inside one would reach the grid too.
        """
        if direction != "down" or self._big_picture_on():
            return
        if getattr(self.window, "selection_mode_active", False):
            return
        if previous_focus is None or self._focus_widget() is not previous_focus:
            return
        if self._scope_for(previous_focus) is not None or self._active_popover() is not None:
            return
        button = getattr(self.window, "tip_action_button", None)
        if button is None or not button.is_drawable():
            return
        node = previous_focus
        while node is not None and not self._is_current_grid(node):
            node = node.get_parent()
        if node is not None:
            button.grab_focus()

    def _cross_group_if_stuck(self, direction, previous_focus):
        """Arrowing off the bottom of a group enters the next one (issue #384).

        A grouped page is one grid per console, and GtkGridView keeps the
        focus at its own last row rather than handing it on -- so Down at the
        bottom of "FC" stopped there instead of reaching "GB". Only when the
        move really did not land anywhere: a move inside a group must not be
        second-guessed. True when it moved the focus to another group.
        """
        if direction not in ("down", "up"):
            return False
        if self._focus_widget() is not previous_focus:
            return False
        group = self._current_grid()
        if group is None or not getattr(group, "is_group", False):
            return False
        item = group.item_for_widget(previous_focus)
        owner = group.grid_for_item(item) if item is not None else None
        if owner is None:
            return False
        if direction == "down":
            target = group.grid_after(owner)
            return bool(target is not None and target.focus_first_card())
        target = group.grid_before(owner)
        return bool(target is not None and target.focus_last_card())

    def _cmd_move_or_sidebar(self):
        focus = self._focus_widget()
        if focus is None or not self.window.child_focus(Gtk.DirectionType.LEFT):
            self._cmd_focus_sidebar()

    def _cmd_activate(self):
        focus = self._focus_widget()
        if focus is None:
            return
        if focus.activate():
            return
        # The focused widget may not be activatable (a plain box inside a card)
        # while the game it belongs to is: launch that instead of doing nothing.
        item = self.window._focused_rom_item()
        if item is not None and item.on_launch_callback:
            item.on_launch_callback(item.rom)

    def _cmd_close_popover(self):
        popover = self._active_popover()
        if popover is not None:
            popover.popdown()
            self._tracked_popover = None
            # Deferred: the popdown animation still owns the focus right now.
            GLib.idle_add(self._restore_focus_idle)

    def _cmd_close_dialog(self):
        scope = self._scope_for(self._focus_widget())
        if isinstance(scope, Adw.Dialog):
            # A page pushed inside the dialog (the details' "See All", issue
            # 1040) goes back first; only its root page closes the dialog.
            pages = scope.get_child()
            if isinstance(pages, Adw.NavigationView) and pages.pop():
                return
            # The details ask before unsaved edits are lost (issue 1082):
            # close() goes through their close-attempt.
            scope.close()
            GLib.idle_add(self._restore_focus_idle)

    def _cmd_focus_sidebar(self):
        window = self.window
        if window.split_view.get_collapsed():
            window.split_view.set_show_content(False)
        row = window.console_list.get_selected_row() or window.console_list.get_row_at_index(0)
        if row is not None:
            row.grab_focus()

    def _cmd_focus_grid(self):
        window = self.window
        if window.split_view.get_collapsed():
            window.split_view.set_show_content(True)
        grid = self._current_grid()
        if grid is not None:
            grid.focus_restore()
            return
        # Statistics and the capture pages have no grid (issue 1458).
        page = window.content_stack.get_visible_child()
        if page is not None:
            page.child_focus(Gtk.DirectionType.TAB_FORWARD)

    def _cmd_open_menu(self):
        button = getattr(self.window, "primary_menu_button", None)
        if button is None:
            return
        self._remember_restore_target()
        button.popup()
        popover = button.get_popover()
        self._tracked_popover = popover
        if popover is not None:
            # Land on the first entry: without it the menu opens with nothing
            # highlighted and the first D-pad press is spent entering the list.
            popover.child_focus(Gtk.DirectionType.TAB_FORWARD)

    def focus_game(self, then):
        """Put the focus on a game of the page in view, then ``then(rom)``.

        The card the user was last on, else the first one; ``then`` is not
        called on a page with no games. For the tip bar's "Show me" (issue
        1299), whose click has taken the focus off the games. A card scrolled
        off screen has no widget yet: the grid grabs it in an idle once the
        scroll has built it, so ``then`` waits for an idle queued after that.
        """
        item = self.window._focused_rom_item()
        if item is None:
            self._cmd_focus_grid()
            item = self.window._focused_rom_item()
        if item is not None:
            then(item.rom)
            return
        GLib.idle_add(self._then_on_focused_game, then)

    def _then_on_focused_game(self, then):
        item = self.window._focused_rom_item()
        if item is not None:
            then(item.rom)
        return False

    def open_game_menu(self):
        """Open the context menu of the game ``focus_game`` lands on."""
        self.focus_game(lambda _rom: self._cmd_context_menu())

    def _cmd_context_menu(self):
        item = self.window._focused_rom_item()
        if item is None:
            return
        self._remember_restore_target()
        item.show_context_menu()
        popover = item.context_popover
        self._tracked_popover = popover
        if popover is not None:
            # Put focus on the first entry right away: without it the menu opens
            # with nothing highlighted and the first D-pad press is spent just
            # entering the list.
            popover.child_focus(Gtk.DirectionType.TAB_FORWARD)

    def _cmd_favorite(self):
        item = self.window._focused_rom_item()
        if item is not None:
            item.toggle_favorite()

    def _cmd_details(self):
        item = self.window._focused_rom_item()
        if item is not None:
            item.open_details()

    def _cmd_big_picture(self):
        self.window.toggle_big_picture()

    # -- Big Picture (the couch layout) ---------------------------------------
    def _cmd_bp_back(self):
        self.window.big_picture_shell.handle_back()

    def _cmd_bp_console_delta(self, delta):
        self.window.big_picture_shell.step_console(delta)

    def _cmd_bp_strip_delta(self, delta):
        self.window.big_picture_shell.step_strip(delta)

    def _cmd_bp_sort_filter(self):
        self.window.big_picture_shell.library.focus_header()

    def _cmd_bp_search(self):
        self.window.big_picture_shell.open_search()

    def _cmd_bp_details(self):
        item = self.window._focused_rom_item()
        if item is not None:
            self.window.big_picture_shell.show_game(item.rom)

    def _cmd_bp_options(self):
        item = self.window._focused_rom_item()
        if item is not None:
            self.window.big_picture_shell.library.open_options(item.rom)

    def _cmd_bp_remove_selected(self):
        roms = list(getattr(self.window, "_selected_roms", []) or [])
        if roms:
            self.window._confirm_delete_roms(roms)

    def _cmd_bp_share_selected(self):
        roms = list(getattr(self.window, "_selected_roms", []) or [])
        if roms:
            self.window.share_roms(roms)

    def _cmd_bp_pause_back(self):
        self.window.pause_menu.handle_back()

    def _cmd_bp_pause_close(self):
        self.window.pause_menu.resume()

    def _cmd_bp_pause_slot(self, delta):
        self.window.pause_menu.step_slot(delta)

    def _cmd_bp_osk(self, action):
        self.window.big_picture_shell.osk.handle_action(action)

    def _cmd_bp_page_action(self, action):
        page = self.window.big_picture_shell.visible_page()
        handler = getattr(page, "on_pad_action", None)
        if handler is not None:
            handler(action)

    def _cmd_osk(self):
        self.window.open_onscreen_keyboard()

    def _cmd_close_search(self):
        window = self.window
        if window.search_bar.get_search_mode():
            window.search_button.set_active(False)

    def _cmd_console_delta(self, delta):
        window = self.window
        if self.current_context() == CTX_GRID and self._jump_group(delta):
            # On a grouped page ("All") the shoulders walk the groups rather
            # than leave the page (issue 914).
            return
        rows = []
        row = window.console_list.get_first_child()
        while row is not None:
            rows.append(row)
            row = row.get_next_sibling()
        if not rows:
            return
        selected = window.console_list.get_selected_row()
        index = rows.index(selected) if selected in rows else 0
        target = rows[(index + delta) % len(rows)]
        was_in_grid = self.current_context() == CTX_GRID
        window.console_list.select_row(target)
        if was_in_grid:
            # The page was just (re)rendered; focus its grid on the next tick.
            GLib.idle_add(self._cmd_focus_grid)

    def _jump_group(self, delta):
        """Focus the first card of the next (or previous) group of a grouped page."""
        group = self._current_grid()
        if group is None or not getattr(group, "is_group", False):
            return False
        grids = group.visible_grids()
        if len(grids) < 2:
            return False
        item = group.item_for_widget(self._focus_widget())
        owner = group.grid_for_item(item) if item is not None else None
        index = grids.index(owner) if owner in grids else -1
        target = grids[(index + delta) % len(grids)]
        return bool(target.focus_first_card())

    def _cmd_move_console(self, delta):
        """Ctrl+Up / Ctrl+Down: move the focused console row (issue #386).

        The keyboard path is not optional. Drag-and-drop is unusable with a
        keyboard or a gamepad, and both drive this sidebar.
        """
        window = self.window
        row = window.console_list.get_selected_row()
        console = getattr(row, "id", None)
        if console is None or console not in window.visible_consoles:
            # "All", "Favorites" and the collections stay above the consoles
            # and are not part of the arrangement.
            return
        if not window.move_console_in_order(console, delta):
            return
        # The list was rebuilt; keep the user on the console they just moved.
        moved = window.sidebar.find_row(console)
        if moved is not None:
            moved.grab_focus()

    # ----- hint bar --------------------------------------------------------

    def toggle_pane_focus(self):
        """F6: cycle focus between the sidebar and the grid."""
        if self.current_context() == CTX_SIDEBAR:
            self._cmd_focus_grid()
        else:
            self._cmd_focus_sidebar()
        self.refresh_hints()

    def escape_to_sidebar(self):
        """Escape in the grid steps back to the sidebar. True when handled."""
        if self.current_context() != CTX_GRID:
            return False
        self._cmd_focus_sidebar()
        self.refresh_hints()
        return True

    def refresh_hints(self, force=False):
        window = self.window
        if not hasattr(window, "set_hints"):
            return
        if force:
            # The labels changed under the same state (another pad, a
            # preference): redraw whatever the last state was.
            self._hint_state = None
        source = self._source
        if source == SOURCE_GAMEPAD and not self.gamepad_connected:
            source = SOURCE_MOUSE
        if source == SOURCE_MOUSE and self._big_picture_on():
            # The couch layout always says what the buttons do: with no pad
            # in hand yet, the keys that stand in for them.
            source = SOURCE_KEYBOARD
        if source == SOURCE_MOUSE:
            state = ("hidden",)
            if state != self._hint_state:
                self._hint_state = state
                window.set_hints([])
            return

        context = self.current_context()
        state = (source, context)
        if state == self._hint_state:
            return
        self._hint_state = state
        t = window.t

        if context == CTX_INPUT_CAPTURE:
            # No action is available while the dialog waits for a button; the
            # dialog itself explains what to press and how to cancel.
            window.set_hints([])
            return

        if context in BP_CONTEXTS or (
            self._big_picture_on() and context in (CTX_DIALOG, CTX_POPOVER, CTX_GRID_SELECTION)
        ):
            window.set_hints(self._big_picture_hints(source, context))
            return

        if source == SOURCE_GAMEPAD:
            # The letters of the pad in hand, never Ⓐ-style glyphs a font may
            # lack (issue 914).
            g = self.glyphs()
            if context == CTX_GRID_SELECTION:
                hints = [
                    (g["confirm"], t("hints.select_toggle")),
                    (g["range"], t("hints.select_range")),
                    (g["favorite"], t("hints.select_all")),
                    (g["context"], t("hints.select_actions")),
                    (g["back"], t("hints.select_exit")),
                ]
            elif context in (CTX_DIALOG, CTX_POPOVER):
                hints = [(g["confirm"], t("hints.confirm")), (g["back"], t("hints.close"))]
            elif context == CTX_SIDEBAR:
                hints = [
                    (g["confirm"], t("hints.enter_pane")),
                    ("↕", t("hints.navigate")),
                    (g["consoles"], t("hints.console_switch")),
                    (g["start"], t("hints.search")),
                    (g["menu"], t("hints.menu")),
                ]
            else:
                hints = [
                    (g["confirm"], t("hints.open")),
                    (g["confirm_hold"], t("hints.select_enter")),
                    (g["back"], t("hints.back")),
                    (g["context"], t("hints.details")),
                    (g["favorite"], t("hints.favorite")),
                    (g["consoles"], t("hints.console_switch")),
                    (g["start"], t("hints.search")),
                    (g["menu"], t("hints.menu")),
                ]
        else:  # keyboard
            if context in (CTX_DIALOG, CTX_POPOVER):
                hints = [("Enter", t("hints.confirm")), ("Esc", t("hints.close"))]
            elif context == CTX_SIDEBAR:
                hints = [
                    ("↕", t("hints.navigate")),
                    ("→", t("hints.enter_pane")),
                    ("Tab", t("hints.switch_pane")),
                ]
            else:
                hints = [
                    ("Enter", t("hints.open")),
                    ("Esc", t("hints.back")),
                    ("Menu", t("hints.options")),
                    ("Ctrl+D", t("hints.favorite")),
                    ("Tab", t("hints.switch_pane")),
                ]
        window.set_hints(hints)

    def _big_picture_hints(self, source, context):
        """The couch layout's hints: the pad's letters, or the keys that stand in."""
        t = self.window.t
        if source == SOURCE_GAMEPAD:
            g = dict(self.glyphs())
            # Android's View searches and Menu selects (issue 957); the
            # glyph table names them by the desktop's actions.
            g["search"] = g["menu"]
            # Multi-select is holding A, Menu the Sort and Filter chips (issue 1534).
            g["select"] = g["confirm_hold"]
            g["sort"] = g["start"]
        else:
            g = dict(BP_KEYBOARD_GLYPHS)
        if context in (CTX_BP_SELECTION, CTX_GRID_SELECTION):
            return [
                (g["confirm"], t("big_picture.hints.select")),
                (g["context"], t("hints.select_all")),
                (g["favorite"], t("big_picture.hints.remove")),
                (g["search"], t("big_picture.hints.share")),
                (g["back"], t("big_picture.hints.done")),
            ]
        if context in (CTX_DIALOG, CTX_POPOVER):
            return [(g["confirm"], t("hints.confirm")), (g["back"], t("hints.close"))]
        if context == CTX_BP_PAUSE:
            return self.window.pause_menu.hints(g, t)
        if context == CTX_BP_GRID:
            return self.window.big_picture_shell.library.grid_hints(g, t)
        return self.window.big_picture_shell.hints_for(context, g)
