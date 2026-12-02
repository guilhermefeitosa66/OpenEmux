"""Put a row of a Preferences list in its place: drag, keys or a menu (issue 1048).

Preferences › Library has two arrangements the user owns: the console order and
the artwork providers' priority. Both used to move one step per click on a pair
of small arrows at the end of every row. Each row now carries a drag handle at
its start and a "⋮" menu at its end, and the same move can be made three ways:

* **dragging** the row (handle or anywhere on it) onto another one -- a line on
  the row under the pointer says whether it lands above or below, and a copy of
  the row follows the pointer;
* **Alt+Up / Alt+Down** on a focused row (or on its switch, or its menu button);
* the **row menu**: "Move to Top", "Move Up", "Move Down", "Move to Bottom",
  each offered only where it would move something (the rule RT-308 set for the
  sidebar's menu: an entry that can only do nothing is worse than none).

The look of the drop line and of the dimmed dragged row is the sidebar's
(issue 386), whose drag this follows.

:class:`RowReorderer` knows nothing about consoles or providers: it is given the
current order of the list's keys and a callback that stores a new order and
rebuilds the rows. The order arithmetic is the pure ``move_console`` /
``place_console`` of ``core/console_order.py``, which are plain list operations
on ids.
"""

import logging

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk

from openemux.core.console_order import move_console, place_console

logger = logging.getLogger(__name__)

#: The grip GNOME apps put at the start of a row that can be dragged. Vendored
#: in ``assets/icons/symbolic`` for themes that do not ship it.
DRAG_HANDLE_ICON = "list-drag-handle-symbolic"

#: How close to the top or bottom of the page (px) a drag starts scrolling it.
AUTOSCROLL_BAND = 48

#: The most the page scrolls per frame (px), at the very edge.
AUTOSCROLL_STEP = 14

#: The menu's entries: action name, label key, and whether it can move the row
#: at ``index`` of ``count``.
_MENU_MOVES = (
    ("top", "prefs.reorder.top", lambda index, count: index > 0),
    ("up", "prefs.reorder.up", lambda index, count: index > 0),
    ("down", "prefs.reorder.down", lambda index, count: index < count - 1),
    ("bottom", "prefs.reorder.bottom", lambda index, count: index < count - 1),
)


def reordered(order, key, how):
    """``order`` with ``key`` moved ``how`` ("top", "up", "down", "bottom")."""
    order = list(order)
    if how == "top":
        return place_console(order, key, order[0] if order else None)
    if how == "bottom":
        return place_console(order, key, None)
    return move_console(order, key, -1 if how == "up" else +1)


class RowReorderer:
    """The drag, the keys and the menu for one list of rows.

    ``kind`` names the list in the drag payload (``"console:FC"``), so a row of
    one list can never be dropped into another -- or onto the sidebar, whose
    rows take bare console ids. ``keys()`` returns the list's current order;
    ``apply(new_order, moved_key)`` stores it and rebuilds the rows, which
    calls :meth:`reset` and then :meth:`install` once per row again.
    """

    def __init__(self, t, kind, keys, apply):
        self.t = t
        self.kind = kind
        self._keys = keys
        self._apply = apply
        self._rows = {}
        self._icons = {}
        self._hint_row = None
        self._dragging_row = None
        self._grab = (0, 0)
        #: The page's :class:`EdgeAutoscroll`, stopped when a drag ends: GTK
        #: does not always send it a "leave" after a drop.
        self.autoscroll = None

    def reset(self):
        """Forget the rows: the list is about to be rebuilt."""
        self._rows = {}
        self._icons = {}
        self._hint_row = None
        self._dragging_row = None

    def row_for(self, key):
        return self._rows.get(key)

    # ----- building a row -------------------------------------------------
    def install(self, row, key, index, count, icon=None):
        """Give ``row`` its handle, menu, keys and drag.

        ``icon`` makes the row's own icon (the console's picture): it goes
        right after the handle, and a fresh one goes on the drag's copy of the
        row. Call this after adding the row's other suffixes (the provider's
        switch), so the menu button ends the row. A list of one row has
        nothing to reorder, so it gets neither handle nor menu.
        """
        self._rows[key] = row
        self._icons[key] = icon
        movable = count > 1
        prefix = self._make_prefix(icon, handle=movable)
        if prefix is not None:
            row.add_prefix(prefix)
        if not movable:
            return
        row.add_suffix(self._make_menu(row, key, index, count))
        row.add_controller(self._make_shortcuts(key))
        self._install_drag(row, key)

    def _make_prefix(self, icon, handle=True):
        """Handle, then the row's icon, as one prefix.

        One widget rather than two ``add_prefix`` calls: libadwaita releases
        disagree on whether a later prefix goes after or before the first,
        and the handle has to start the row either way.
        """
        parts = []
        if handle:
            parts.append(self._make_handle())
        if icon is not None:
            parts.append(icon())
        if not parts:
            return None
        box = Gtk.Box(spacing=12, valign=Gtk.Align.CENTER)
        for part in parts:
            box.append(part)
        return box

    def _make_handle(self):
        handle = Gtk.Image.new_from_icon_name(DRAG_HANDLE_ICON)
        handle.add_css_class("dim-label")
        handle.set_tooltip_text(self.t("prefs.reorder.handle"))
        return handle

    def _make_menu(self, row, key, index, count):
        group = Gio.SimpleActionGroup()
        menu = Gio.Menu()
        for name, label_key, possible in _MENU_MOVES:
            if not possible(index, count):
                continue
            action = Gio.SimpleAction.new(name, None)
            action.connect(
                "activate", lambda _a, _p, k=key, how=name: self._move_later(k, how)
            )
            group.add_action(action)
            menu.append(self.t(label_key), f"reorder.{name}")
        row.insert_action_group("reorder", group)
        button = Gtk.MenuButton(icon_name="view-more-symbolic", menu_model=menu)
        button.set_valign(Gtk.Align.CENTER)
        button.add_css_class("flat")
        button.set_tooltip_text(self.t("prefs.reorder.menu"))
        button.update_property([Gtk.AccessibleProperty.LABEL], [self.t("prefs.reorder.menu")])
        return button

    def _make_shortcuts(self, key):
        controller = Gtk.ShortcutController()
        for trigger, how in (("<Alt>Up", "up"), ("<Alt>Down", "down")):
            controller.add_shortcut(Gtk.Shortcut.new(
                Gtk.ShortcutTrigger.parse_string(trigger),
                Gtk.CallbackAction.new(
                    lambda _w, _args, k=key, h=how: self._on_shortcut(k, h)
                ),
            ))
        return controller

    def _on_shortcut(self, key, how):
        """Alt+Up on the first row is still this list's key: swallow it."""
        self.move(key, how)
        return True

    # ----- moving -----------------------------------------------------------
    def _move_later(self, key, how):
        """A menu move, once the popover has closed.

        Moving rebuilds the rows, the menu button with them; done while the
        popover is still closing, GTK hands the focus back to the destroyed
        button afterwards and it lands at the top of the dialog instead of on
        the moved row.
        """
        GLib.idle_add(lambda: self.move(key, how) and False)

    def move(self, key, how):
        """Move ``key`` from the keyboard or the menu; True when it moved."""
        order = list(self._keys())
        if key not in order:
            return False
        return self._commit(order, reordered(order, key, how), key, focus=True)

    def _commit(self, order, new_order, key, focus):
        if new_order == order:
            return False
        self._apply(new_order, key)
        row = self._rows.get(key)
        if row is None:
            return True
        if focus:
            # The rows were rebuilt: without this the focus would fall back to
            # the top of the page after every Alt+Down.
            row.grab_focus()
        row.announce(
            self.t(
                "prefs.reorder.announce",
                name=row.get_title(),
                position=new_order.index(key) + 1,
                count=len(new_order),
            ),
            Gtk.AccessibleAnnouncementPriority.MEDIUM,
        )
        return True

    # ----- dragging ---------------------------------------------------------
    def payload(self, key):
        return f"{self.kind}:{key}"

    def key_from_payload(self, value):
        """The key a dropped value names, if it is a row of this list."""
        prefix = f"{self.kind}:"
        if not isinstance(value, str) or not value.startswith(prefix):
            return None
        key = value[len(prefix):]
        return key if key in self._keys() else None

    def _install_drag(self, row, key):
        source = Gtk.DragSource()
        source.set_actions(Gdk.DragAction.MOVE)
        # The switch and the menu button keep their own clicks: a drag only
        # starts past GTK's threshold, and set_exclusive(False) leaves the
        # press to them, as on the sidebar's rows.
        source.set_exclusive(False)
        source.connect("prepare", lambda _s, x, y, k=key: self._on_prepare(k, x, y))
        source.connect(
            "drag-begin", lambda _s, drag, r=row, k=key: self._on_drag_begin(r, k, drag)
        )
        source.connect("drag-end", lambda _s, _drag, _delete: self._clear_hint())
        source.connect("drag-cancel", lambda *_a: self._clear_hint() or False)
        row.add_controller(source)

        target = Gtk.DropTarget.new(GObject.TYPE_STRING, Gdk.DragAction.MOVE)
        # Read the payload while hovering, so a drag that cannot land here (a
        # row of the other list, text from another app) shows no line.
        target.set_preload(True)
        target.connect(
            "motion",
            lambda t, _x, y, r=row, k=key: self._on_motion(r, k, y, t.get_value()),
        )
        target.connect("leave", lambda _t, r=row: self._on_leave(r))
        target.connect(
            "drop", lambda _t, value, _x, y, r=row, k=key: self._on_drop(value, r, k, y)
        )
        row.add_controller(target)

    def _on_prepare(self, key, x, y):
        self._grab = (x, y)
        return Gdk.ContentProvider.new_for_value(self.payload(key))

    def _on_drag_begin(self, row, key, drag):
        self._dragging_row = row
        row.add_css_class("reorder-dragging")
        Gtk.DragIcon.get_for_drag(drag).set_child(self._drag_copy(row, key))
        drag.set_hotspot(int(self._grab[0]), int(self._grab[1]))

    def _drag_copy(self, row, key):
        """The row as it follows the pointer: a one-row boxed list, undimmed."""
        copy = Adw.ActionRow(title=row.get_title(), subtitle=row.get_subtitle())
        copy.add_prefix(self._make_prefix(self._icons.get(key)))
        box = Gtk.ListBox()
        box.add_css_class("boxed-list")
        box.add_css_class("reorder-drag-icon")
        box.set_size_request(row.get_width(), -1)
        box.append(copy)
        return box

    def _landing(self, order, target, row, y):
        """The key the dragged row would sit before: None means last."""
        if y < row.get_height() / 2:
            return target
        index = order.index(target) + 1
        return order[index] if index < len(order) else None

    def _on_motion(self, row, target, y, value):
        """Paint the line the row would land on, above or below this one.

        No line where the drop could not land, or would change nothing (over
        the dragged row itself, or just below the row above it).
        """
        key = self.key_from_payload(value)
        order = list(self._keys())
        if key is None or target not in order:
            self._clear_hint_line()
            return Gdk.DragAction(0)
        if place_console(order, key, self._landing(order, target, row, y)) == order:
            self._clear_hint_line()
            return Gdk.DragAction.MOVE
        above = y < row.get_height() / 2
        if self._hint_row is not row:
            self._clear_hint_line()
        self._hint_row = row
        row.remove_css_class("reorder-drop-below" if above else "reorder-drop-above")
        row.add_css_class("reorder-drop-above" if above else "reorder-drop-below")
        return Gdk.DragAction.MOVE

    def _on_leave(self, row):
        if self._hint_row is row:
            self._clear_hint_line()

    def _clear_hint_line(self):
        row = self._hint_row
        self._hint_row = None
        if row is not None:
            row.remove_css_class("reorder-drop-above")
            row.remove_css_class("reorder-drop-below")

    def _clear_hint(self):
        self._clear_hint_line()
        dragging = self._dragging_row
        self._dragging_row = None
        if dragging is not None:
            dragging.remove_css_class("reorder-dragging")
        if self.autoscroll is not None:
            self.autoscroll.stop()

    def _on_drop(self, value, row, target, y):
        """One write per drop, never one per motion event."""
        self._clear_hint()
        key = self.key_from_payload(value)
        order = list(self._keys())
        if key is None or target not in order:
            return False
        before = self._landing(order, target, row, y)
        logger.info("preferences reorder: %s=%s before=%s", self.kind, key, before)
        self._commit(order, place_console(order, key, before), key, focus=False)
        return True


class EdgeAutoscroll:
    """Scroll the page while a drag hovers near its top or bottom edge.

    GTK does not scroll a ``Gtk.ScrolledWindow`` during a drag-and-drop, and
    the console list can run past what the Library page shows: without this, a
    console could only be dragged as far as the visible rows.
    """

    def __init__(self, scrolled):
        self.scrolled = scrolled
        self.speed = 0.0
        self._tick = None
        motion = Gtk.DropControllerMotion()
        motion.connect("enter", lambda _c, _x, y: self.on_motion(y))
        motion.connect("motion", lambda _c, _x, y: self.on_motion(y))
        motion.connect("leave", lambda _c: self.stop())
        scrolled.add_controller(motion)

    def speed_at(self, y):
        """Pixels per frame: negative near the top, positive near the bottom."""
        height = self.scrolled.get_height()
        if y < AUTOSCROLL_BAND:
            return -AUTOSCROLL_STEP * (AUTOSCROLL_BAND - max(y, 0)) / AUTOSCROLL_BAND
        if y > height - AUTOSCROLL_BAND:
            return AUTOSCROLL_STEP * (y - (height - AUTOSCROLL_BAND)) / AUTOSCROLL_BAND
        return 0.0

    def on_motion(self, y):
        self.speed = self.speed_at(y)
        if self.speed and self._tick is None:
            self._tick = self.scrolled.add_tick_callback(self._on_tick)

    def stop(self):
        self.speed = 0.0
        if self._tick is not None:
            self.scrolled.remove_tick_callback(self._tick)
            self._tick = None

    def _on_tick(self, *_args):
        if not self.speed:
            self._tick = None
            return GLib.SOURCE_REMOVE
        adjustment = self.scrolled.get_vadjustment()
        top = adjustment.get_upper() - adjustment.get_page_size()
        value = min(max(adjustment.get_value() + self.speed, adjustment.get_lower()), top)
        adjustment.set_value(value)
        return GLib.SOURCE_CONTINUE


def find_scrolled_window(widget):
    """The first ``Gtk.ScrolledWindow`` inside ``widget`` (itself included)."""
    if isinstance(widget, Gtk.ScrolledWindow):
        return widget
    child = widget.get_first_child()
    while child is not None:
        found = find_scrolled_window(child)
        if found is not None:
            return found
        child = child.get_next_sibling()
    return None


def install_autoscroll(page):
    """Edge auto-scroll on ``page``'s scrolled window; None when it has none."""
    scrolled = find_scrolled_window(page)
    if scrolled is None:
        return None
    return EdgeAutoscroll(scrolled)
