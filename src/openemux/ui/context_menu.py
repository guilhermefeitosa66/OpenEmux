"""Context menus with an icon next to each entry.

GTK4 ignores the ``icon`` attribute of a ``Gio.MenuItem`` when it builds a
``Gtk.PopoverMenu``: the ``GtkModelButton`` keeps its image hidden, so a menu
built from a model can only ever be text. These helpers build the rows by hand
instead, as flat buttons holding an icon plus a label.

Entries passed to :func:`build_context_popover` are one of:

* ``SEPARATOR`` (``None``) -- a divider between sections.
* a ``(label, action, icon_name)`` tuple -- a leaf row. ``action`` is either a
  ``Gtk`` action name string (``"rom.rename"``), a plain callable invoked on
  click, or ``None`` for a display-only (insensitive) row -- an empty save
  slot; ``icon_name`` may be ``None`` to leave the icon column blank, which is
  how radio-style rows mark the ones that are not selected.
* a ``(label, action, icon_name, swatch_hex)`` tuple -- the same row with a
  small color square between the icon and the label (the cartridge-color
  menu); ``swatch_hex`` may be ``None`` to keep the column aligned on rows
  without a color, like the Default entry.
* a :class:`Submenu` -- a row that opens a nested popover of its own entries.
"""

import logging

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk

logger = logging.getLogger(__name__)

SEPARATOR = None

_SWATCH_SIZE = 14


class Submenu:
    """A row that expands into a nested popover of ``entries``.

    ``entries`` follows the same grammar as :func:`build_context_popover`, so a
    submenu can hold leaves, separators and further submenus.
    """

    def __init__(self, label, entries, icon_name=None):
        self.label = label
        self.entries = list(entries)
        self.icon_name = icon_name


class _MenuPopover(Gtk.Popover):
    """A menu, or a submenu, that takes its submenus down before itself.

    GTK hides a popover's own surface before it unmaps the popovers inside it,
    so a menu closed with a submenu up released its popups outermost first --
    the reverse of the order Wayland's popup grabs come down in, and the
    suspected way a window was left taking hover but no more clicks (issue
    984). Every close comes through here, whoever asked for it: a row, the
    app, Escape, or GTK's own autohide.
    """

    def do_unmap(self):
        _close_submenus(self)
        Gtk.Popover.do_unmap(self)


def build_context_popover(entries):
    """Build a menu-styled popover from ``entries``."""
    popover = _MenuPopover()
    popover.set_has_arrow(False)
    popover.set_halign(Gtk.Align.START)
    popover.add_css_class("menu")
    popover.set_child(_build_menu_box(entries, popover))
    return popover


#: The one context menu that may be open. Every context popover in the app is a
#: separate widget owned by whatever it hangs off -- a ROM card, a sidebar row,
#: the sidebar's empty area -- and none of them can see the others. Autohide
#: serialises the pointer, but the keyboard (Menu, Shift+F10) and the gamepad
#: open a menu without a click, so two could be up at once. The second one's
#: modal grab then shadows the first: a click outside is consumed by one, and
#: the other stays until a row is activated, which is issue #275.
_open_popover = None

#: The outside-click guard of the open menu, as ``(window, controller)``.
#: Autohide cannot be relied on when the click lands on the app's own toplevel:
#: a click on the empty grid was seen leaving the menu up, and a click on
#: another card closing it *and* falling through to the card, which launched
#: that game (issue #601). So the window gets a capture-phase click gesture for
#: as long as a menu is open, which closes the menu and claims the press so
#: nothing under it acts on it -- GNOME's behaviour for autohide popovers.
_outside_guard = None
#: Set between a menu closing by itself and its guard coming off. The guard is
#: removed from a high-priority idle rather than from "closed": if GTK pops the
#: menu down on the outside press before propagating that press, the guard is
#: still there to claim it, and the idle still runs before the next event --
#: an ordinary idle can wait behind the redraws for a second and eat the next
#: click.
_guard_closing = False
#: Set while submenus are being popped down. Closing one hands the keyboard back
#: to the row that opened it, and that row's focus handler would open it again
#: (issue 984).
_closing_submenus = False


def pointing_rect(x, y, width=1, height=1):
    """The rectangle a popover points at, ``width`` x ``height`` at ``x, y``.

    Built field by field on purpose: PyGObject ignores keyword arguments to a
    boxed type's constructor, so ``Gdk.Rectangle(x=..., y=...)`` is an empty
    rectangle at ``0, 0`` -- every menu then opened at the corner of the widget
    it hangs off, which on a table row of a maximised ultrawide window is
    thousands of pixels from the "more" button that was clicked (issue 1575).
    """
    rect = Gdk.Rectangle()
    rect.x = int(x)
    rect.y = int(y)
    rect.width = int(width)
    rect.height = int(height)
    return rect


def present_context_popover(popover):
    """Pop ``popover`` up as *the* context menu, closing whatever was open."""
    global _open_popover
    current = _open_popover
    # Cleared before popdown: closing emits "closed", and the handler must not
    # find a stale entry -- nor clear the one we are about to install.
    _open_popover = None
    if current is not None and current is not popover:
        logger.info("context menu replaced while open")
        current.popdown()
    _open_popover = popover
    popover.connect("closed", _forget_context_popover)
    _install_outside_guard(popover)
    popover.popup()


def dismiss_context_popover():
    """Close the open context menu, if any. Returns whether there was one.

    Called when the widget a menu hangs off is about to go away: the grid is
    rebuilt on every playlist switch, and a popover outliving its parent leaves
    the queued unparent running against a disposed widget.
    """
    global _open_popover
    current = _open_popover
    _open_popover = None
    _remove_outside_guard()
    if current is None:
        return False
    current.popdown()
    return True


def _forget_context_popover(popover):
    global _open_popover
    if _open_popover is popover:
        _open_popover = None
        _retire_guard_soon()


def _retire_guard_soon():
    """Take the guard off from a high-priority idle, once the event is over.

    Never from inside the event being handled: removing a gesture from its
    window resets it, and a reset gesture drops the sequence it has just
    claimed -- the press would then propagate to the card after all.
    """
    global _guard_closing
    if _outside_guard is None or _guard_closing:
        return
    _guard_closing = True
    GLib.idle_add(_remove_closed_guard, _outside_guard, priority=GLib.PRIORITY_HIGH)


def _remove_closed_guard(guard):
    # A menu presented since then has installed a guard of its own.
    if _outside_guard is guard:
        _remove_outside_guard()
    return False


def _install_outside_guard(popover):
    """Watch the menu's window for a press outside the menu (issue #601)."""
    global _outside_guard
    _remove_outside_guard()
    anchor = popover.get_parent()
    window = anchor.get_root() if anchor is not None else None
    if not isinstance(window, Gtk.Window):
        logger.debug("context menu has no window to guard: anchor=%s", anchor)
        return
    controller = Gtk.GestureClick()
    controller.set_button(0)
    controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
    controller.connect("pressed", _on_outside_press, window)
    window.add_controller(controller)
    _outside_guard = (window, controller)


def _remove_outside_guard():
    global _outside_guard, _guard_closing
    guard = _outside_guard
    _outside_guard = None
    _guard_closing = False
    if guard is None:
        return
    window, controller = guard
    # The window may already have dropped it (destroyed with the controllers).
    if controller.get_widget() is window:
        window.remove_controller(controller)


def _on_outside_press(gesture, _n_press, _x, _y, window):
    global _open_popover
    # The menu and its submenus are surfaces of their own, yet their events
    # still propagate through the card's ancestry up to this window. Only a
    # press on the window's own surface is outside the menu.
    event = gesture.get_current_event()
    if event is None or event.get_surface() is not window.get_surface():
        return
    if _open_popover is None and not _guard_closing:
        # Stale: the menu went away without telling us. Never eat a click then.
        _remove_outside_guard()
        return
    # Either the menu is still up, or GTK has just popped it down on this very
    # press: claimed both ways, so the card under the pointer never sees it.
    gesture.set_state(Gtk.EventSequenceState.CLAIMED)
    logger.info("context menu dismissed by a click outside")
    current = _open_popover
    _open_popover = None
    # The guard stays on until the idle: it still holds the claimed sequence.
    _retire_guard_soon()
    if current is not None:
        current.popdown()


def unparent_when_idle(popover):
    """Drop ``popover`` from its parent once GTK is done closing it.

    Unparenting from inside "closed" tears the surface down mid-teardown, so it
    waits for an idle -- by which time the parent may itself be gone (a grid
    rebuild), and unparenting a widget that has no parent is a GTK critical.
    """

    def _unparent():
        if popover.get_parent() is not None:
            popover.unparent()
        return False

    GLib.idle_add(_unparent)


def _nested_popovers(widget):
    """Every popover under ``widget``, each one before the ones inside it."""
    child = widget.get_first_child()
    while child is not None:
        if isinstance(child, Gtk.Popover):
            yield child
        yield from _nested_popovers(child)
        child = child.get_next_sibling()


def _close_submenus(popover):
    """Pop down the open submenus of ``popover``, innermost first (issue 984).

    Called as a menu unmaps (see :class:`_MenuPopover`). Stand-ins for a
    popover (the headless tests) have no widget tree to walk.
    """
    if not isinstance(popover, Gtk.Widget):
        return
    open_ones = [sub for sub in _nested_popovers(popover) if sub.get_visible()]
    if not open_ones:
        return
    logger.info("context menu closing %d open submenu(s) first", len(open_ones))
    # Pre-order lists a submenu before the ones it holds: reversed is innermost first.
    _pop_down_quietly(reversed(open_ones))


def _pop_down_quietly(popovers):
    """Pop ``popovers`` down with the rows' hover and focus handlers held off."""
    global _closing_submenus
    outer = _closing_submenus
    _closing_submenus = True
    try:
        for popover in popovers:
            popover.popdown()
    finally:
        _closing_submenus = outer


def _build_menu_box(entries, root_popover):
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
    box.add_css_class("context-menu-box")
    # One open submenu at a time, shared by every row of this box: pointing at
    # another row closes whatever the previous one opened.
    hover = {"open": None}
    for entry in entries:
        if entry is SEPARATOR:
            box.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        elif isinstance(entry, Submenu):
            box.append(_submenu_row(root_popover, entry, hover))
        else:
            box.append(_menu_row(root_popover, *entry, hover=hover))
    return box


def _reveal_on_hover(button, hover, child=None):
    """Open ``child`` when the row is pointed at or focused.

    A submenu that waits for a click reads as a button rather than as a menu,
    so it opens on hover like every other menu people use. Focus counts too,
    so keyboard and gamepad navigation behave the same as the pointer.

    Rows *without* a submenu take part as well: pointing at one closes the
    open submenu, which is what keeps a single branch showing at a time.

    Deliberately no close-on-leave: reaching a submenu means leaving the row
    that opened it, and closing there would make it unreachable.

    Focus counts only when it *moves* to this row. A popover that opens takes
    the keyboard focus, and the menu under it gets it back right away: GTK
    then emits the focus ``enter`` again on the row that already had it --
    usually the first one, "Game details…", which has no submenu and so
    closed the submenu that had just opened. The pointer, still on the
    submenu's row, crossed into it again when the popup went away, reopened
    it, and the submenu flickered open and shut for as long as the pointer
    stayed there (issue 985). A refocus of the row that already held the
    focus is therefore ignored; ``hover["focused"]`` remembers which one that
    is. The same rule keeps a submenu closed with Escape closed, as focus
    returns to its own row.

    Closing a submenu can also move focus into this menu while ``_reveal`` is
    still running, and the focus path would then reopen what was just closed;
    a nested call is ignored. Such a focus still counts as the row that holds
    the focus, on purpose: if it did not, the next refocus of that row would
    read as a move and reopen the submenu the pointer had just closed. The
    keyboard reopens it by moving away and back.

    Nothing opens on a row that is no longer mapped: crossing events still
    arrive while a closing menu unmaps, and a submenu popped up then would
    take a popup grab on top of a menu that is going away (issue 984). The
    branch a row closes comes down with the handlers held off, so its own row
    regaining the keyboard does not open it again.
    """

    def _reveal(*_args):
        if hover.get("busy") or _closing_submenus:
            return
        hover["busy"] = True
        try:
            current = hover.get("open")
            if current is not None and current is not child:
                # Forgotten first: closing it hands the keyboard back to its
                # own row, which must not find it still recorded as the open
                # one; the handlers stay held off while it comes down.
                hover["open"] = None
                _pop_down_quietly([current])
            if child is not None and not child.get_visible() and button.get_mapped():
                child.popup()
                hover["open"] = child
        finally:
            hover["busy"] = False

    def _focus_entered(*_args):
        if hover.get("focused") is button:
            return
        hover["focused"] = button
        _reveal()

    motion = Gtk.EventControllerMotion()
    motion.connect("enter", _reveal)
    button.add_controller(motion)

    focus = Gtk.EventControllerFocus()
    focus.connect("enter", _focus_entered)
    button.add_controller(focus)


def _icon_image(icon_name):
    # An explicit size keeps the icon column aligned even for the blank cells a
    # radio row leaves when it is not the selected one.
    image = Gtk.Image.new_from_icon_name(icon_name) if icon_name else Gtk.Image()
    image.set_size_request(16, 16)
    return image


def _swatch_widget(swatch_hex):
    """A small rounded color square, or a blank spacer to keep rows aligned."""
    area = Gtk.DrawingArea()
    area.set_content_width(_SWATCH_SIZE)
    area.set_content_height(_SWATCH_SIZE)
    area.set_valign(Gtk.Align.CENTER)
    if not swatch_hex:
        return area

    rgba = Gdk.RGBA()
    if not rgba.parse(swatch_hex):
        rgba.parse("#9A9996")

    def _draw(_area, cr, width, height):
        radius = 3
        # Rounded rectangle path, inset one device pixel so the hairline
        # border is not clipped by the widget bounds.
        x0, y0, x1, y1 = 0.5, 0.5, width - 0.5, height - 0.5
        cr.new_sub_path()
        cr.arc(x1 - radius, y0 + radius, radius, -1.5708, 0)
        cr.arc(x1 - radius, y1 - radius, radius, 0, 1.5708)
        cr.arc(x0 + radius, y1 - radius, radius, 1.5708, 3.1416)
        cr.arc(x0 + radius, y0 + radius, radius, 3.1416, 4.7124)
        cr.close_path()
        cr.set_source_rgba(rgba.red, rgba.green, rgba.blue, rgba.alpha)
        cr.fill_preserve()
        # A translucent outline keeps the light swatches (white, clear)
        # visible against a light menu background.
        cr.set_source_rgba(0, 0, 0, 0.25)
        cr.set_line_width(1)
        cr.stroke()

    area.set_draw_func(_draw)
    return area


def _run_after_close(root_popover, callback):
    """Close the whole menu, then run ``callback`` once GTK is done with it.

    Closing a popover tears its surface down and repoints the pointer focus,
    and the grid drops the popover altogether right after. Anything that opens
    a window or relayouts the main window from inside the click runs in the
    middle of that teardown, which is where GTK 4.14 crashes: the pointer focus
    still points into the popover whose surface is already gone, and
    ``gtk_window_native_layout`` asks that surface for a motion event. An idle
    callback runs after the teardown, so the two never overlap.

    The callback is also the last place a context-menu action can raise, so an
    exception is logged here instead of escaping into the main loop.
    """
    root_popover.popdown()

    def _run():
        try:
            callback()
        except Exception:
            logger.exception("context menu action failed")
        return False

    GLib.idle_add(_run)


def _activate_action_row(root_popover, action_name):
    """Fire a named action after the menu is gone.

    The action group lives on the widget the popover hangs off (the ROM card),
    which is looked up now: by the time the idle runs the popover has been
    unparented and can no longer resolve anything.
    """
    anchor = root_popover.get_parent()
    if anchor is None:
        logger.warning("context menu row has no anchor: action=%s", action_name)
        return
    _run_after_close(root_popover, lambda: anchor.activate_action(action_name, None))


def _menu_row(root_popover, label, action, icon_name, swatch_hex=None, hover=None):
    content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
    content.append(_icon_image(icon_name))
    # "" is a deliberate blank: a spacer that keeps a swatch menu's labels
    # aligned on rows that have no color of their own (the Default entry).
    if swatch_hex is not None:
        content.append(_swatch_widget(swatch_hex))
    text = Gtk.Label(label=label)
    text.set_halign(Gtk.Align.START)
    text.set_hexpand(True)
    content.append(text)

    button = Gtk.Button()
    button.set_child(content)
    button.add_css_class("flat")
    button.add_css_class("context-menu-item")
    if action is None:
        # A display-only row (an empty save slot): visible, not clickable.
        button.set_sensitive(False)
    elif callable(action):
        # Close the whole chain first so the callback's dialog is not covered
        # by a lingering popover, then run it.
        button.connect("clicked", lambda _b, cb=action: _run_after_close(root_popover, cb))
    else:
        # Deliberately not set_action_name: GTK would fire the action from
        # inside the click, while the menu is still coming down. The action is
        # activated by hand once that is over -- see _run_after_close.
        button.connect(
            "clicked", lambda _b, name=action: _activate_action_row(root_popover, name)
        )
    if hover is not None:
        # No submenu of its own, but pointing at it still closes the open one.
        _reveal_on_hover(button, hover)
    return button


def _submenu_row(root_popover, submenu, hover):
    content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
    content.append(_icon_image(submenu.icon_name))
    text = Gtk.Label(label=submenu.label)
    text.set_halign(Gtk.Align.START)
    text.set_hexpand(True)
    content.append(text)
    content.append(Gtk.Image.new_from_icon_name("go-next-symbolic"))

    button = Gtk.Button()
    button.set_child(content)
    button.add_css_class("flat")
    button.add_css_class("context-menu-item")

    child = _MenuPopover()
    child.set_has_arrow(False)
    child.add_css_class("menu")
    child.set_position(Gtk.PositionType.RIGHT)
    child.set_child(_build_menu_box(submenu.entries, root_popover))
    child.set_parent(button)

    # Hover is the way in; the click stays for anyone who reaches for it.
    button.connect("clicked", lambda _b: child.popup())
    _reveal_on_hover(button, hover, child)
    # The nested popover is parented to this row; drop it when the row goes so
    # it is not left orphaned when the whole menu is torn down.
    button.connect("destroy", lambda _b: child.unparent())
    return button
