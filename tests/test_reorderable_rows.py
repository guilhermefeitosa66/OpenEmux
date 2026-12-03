"""Putting a row of a Preferences list in its place (issue 1048).

The handle, the "Move" menu, Alt+Up/Down and the drag are driven through the
same handlers GTK calls, on real rows: the drag itself cannot be simulated
without a pointer, so the tests call ``prepare``/``drag-begin``/``motion``/
``drop`` the way the controllers would.
"""

import unittest
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display

if HAVE_DISPLAY:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gdk, GLib, Gtk

    Adw.init()

    from openemux.ui import reorderable_rows
    from openemux.ui.reorderable_rows import (
        DRAG_HANDLE_ICON,
        EdgeAutoscroll,
        RowReorderer,
        find_scrolled_window,
        install_autoscroll,
        reordered,
    )


def _t(key, **kwargs):
    if kwargs:
        return key + "|" + ",".join(f"{k}={v}" for k, v in sorted(kwargs.items()))
    return key


class ReorderedTests(unittest.TestCase):
    """The order arithmetic: no display needed."""

    def setUp(self):
        if not HAVE_DISPLAY:
            self.skipTest("needs the GTK module")

    def test_each_move(self):
        order = ["a", "b", "c", "d"]
        self.assertEqual(reordered(order, "c", "top"), ["c", "a", "b", "d"])
        self.assertEqual(reordered(order, "c", "up"), ["a", "c", "b", "d"])
        self.assertEqual(reordered(order, "b", "down"), ["a", "c", "b", "d"])
        self.assertEqual(reordered(order, "b", "bottom"), ["a", "c", "d", "b"])

    def test_the_ends_do_not_move(self):
        order = ["a", "b"]
        self.assertEqual(reordered(order, "a", "top"), order)
        self.assertEqual(reordered(order, "a", "up"), order)
        self.assertEqual(reordered(order, "b", "down"), order)
        self.assertEqual(reordered(order, "b", "bottom"), order)

    def test_an_empty_order_stays_empty(self):
        self.assertEqual(reordered([], "a", "top"), [])


class _List:
    """A boxed list of rows the reorderer rebuilds through ``apply``."""

    def __init__(self, keys, icon=False, kind="item"):
        self.order = list(keys)
        self.applied = []
        self.icon = icon
        self.box = Gtk.ListBox()
        self.rows = []
        self.reorderer = RowReorderer(_t, kind, lambda: list(self.order), self.apply)
        self.window = Gtk.Window()
        self.window.set_child(self.box)
        self.rebuild()

    def apply(self, order, moved):
        self.applied.append((list(order), moved))
        self.order = list(order)
        self.rebuild()

    def rebuild(self):
        for row in self.rows:
            self.box.remove(row)
        self.rows = []
        self.reorderer.reset()
        for index, key in enumerate(self.order):
            row = Adw.ActionRow(title=f"Row {key}", subtitle=f"sub {key}")
            icon = (lambda k=key: Gtk.Image.new_from_icon_name("folder-symbolic")) if self.icon else None
            self.reorderer.install(row, key, index, len(self.order), icon=icon)
            self.box.append(row)
            self.rows.append(row)

    def row(self, key):
        return self.reorderer.row_for(key)


def _drain(done, limit=200):
    """Run pending main-loop work until ``done()``, a bounded number of times.

    Never "until nothing is pending": a frame clock or an animation on the
    test display can keep a source alive forever, and the run would hang.
    """
    context = GLib.MainContext.default()
    for _ in range(limit):
        if done():
            return
        context.iteration(False)


def _children(box):
    child = box.get_first_child()
    while child is not None:
        yield child
        child = child.get_next_sibling()


def _descendants(widget):
    for child in _children(widget):
        yield child
        yield from _descendants(child)


def _menu_button(row):
    return next(w for w in _descendants(row) if isinstance(w, Gtk.MenuButton))


def _menu_actions(row):
    model = _menu_button(row).get_menu_model()
    return [
        model.get_item_attribute_value(i, "action", GLib.VariantType.new("s")).get_string()
        for i in range(model.get_n_items())
    ]


def _handles(row):
    return [
        w for w in _descendants(row)
        if isinstance(w, Gtk.Image) and w.get_icon_name() == DRAG_HANDLE_ICON
    ]


@needs_display
class TheRowsTests(unittest.TestCase):
    def test_every_row_gets_a_handle_and_a_menu(self):
        items = _List(["a", "b", "c"])
        for key in "abc":
            row = items.row(key)
            self.assertEqual(len(_handles(row)), 1)
            self.assertEqual(_handles(row)[0].get_tooltip_text(), "prefs.reorder.handle")
            self.assertEqual(_menu_button(row).get_tooltip_text(), "prefs.reorder.menu")

    def test_no_arrow_buttons_anywhere(self):
        items = _List(["a", "b"])
        icons = [
            w.get_icon_name() for w in _descendants(items.box) if isinstance(w, Gtk.Button)
        ]
        self.assertNotIn("go-up-symbolic", icons)
        self.assertNotIn("go-down-symbolic", icons)

    def test_a_single_row_has_nothing_to_reorder(self):
        items = _List(["a"], icon=True)
        row = items.row("a")
        self.assertEqual(_handles(row), [])
        self.assertFalse(any(isinstance(w, Gtk.MenuButton) for w in _descendants(row)))
        # The row's own icon is still there.
        self.assertTrue(
            any(isinstance(w, Gtk.Image) and w.get_icon_name() == "folder-symbolic"
                for w in _descendants(row))
        )

    def test_the_menu_offers_only_the_moves_that_move(self):
        items = _List(["a", "b", "c"])
        self.assertEqual(_menu_actions(items.row("a")), ["reorder.down", "reorder.bottom"])
        self.assertEqual(
            _menu_actions(items.row("b")),
            ["reorder.top", "reorder.up", "reorder.down", "reorder.bottom"],
        )
        self.assertEqual(_menu_actions(items.row("c")), ["reorder.top", "reorder.up"])

    def test_the_handle_starts_the_row_before_its_icon(self):
        items = _List(["a", "b"], icon=True)
        images = [
            w.get_icon_name() for w in _descendants(items.row("a")) if isinstance(w, Gtk.Image)
        ]
        self.assertEqual(images[:2], [DRAG_HANDLE_ICON, "folder-symbolic"])

    def test_a_single_row_without_an_icon_gets_no_prefix(self):
        items = _List(["a"])
        self.assertEqual(_handles(items.row("a")), [])

    def test_a_menu_action_moves_the_row(self):
        items = _List(["a", "b", "c"])
        self.assertTrue(items.row("c").activate_action("reorder.top", None))
        # Only once the popover has had its turn to close.
        self.assertEqual(items.order, ["a", "b", "c"])
        _drain(lambda: items.applied)
        self.assertEqual(items.order, ["c", "a", "b"])
        self.assertEqual(items.applied[-1][1], "c")

    def test_unknown_key_does_not_move(self):
        items = _List(["a", "b"])
        self.assertFalse(items.reorderer.move("zz", "up"))
        self.assertEqual(items.applied, [])


@needs_display
class TheKeysTests(unittest.TestCase):
    def test_alt_up_and_down_move_the_row_and_keep_the_focus(self):
        items = _List(["a", "b", "c"])
        with mock.patch.object(Adw.ActionRow, "grab_focus") as focus:
            self.assertTrue(items.reorderer._on_shortcut("b", "up"))
        self.assertEqual(items.order, ["b", "a", "c"])
        focus.assert_called()
        self.assertTrue(items.reorderer._on_shortcut("b", "down"))
        self.assertEqual(items.order, ["a", "b", "c"])

    def test_alt_up_on_the_first_row_is_swallowed_and_does_nothing(self):
        items = _List(["a", "b"])
        self.assertTrue(items.reorderer._on_shortcut("a", "up"))
        self.assertEqual(items.applied, [])

    def test_the_shortcuts_are_installed_on_the_row(self):
        items = _List(["a", "b"])
        controllers = items.row("a").observe_controllers()
        shortcuts = [
            controllers.get_item(i) for i in range(controllers.get_n_items())
            if isinstance(controllers.get_item(i), Gtk.ShortcutController)
        ]
        self.assertEqual(len(shortcuts), 1)
        triggers = [
            shortcuts[0].get_item(i).get_trigger().to_string()
            for i in range(shortcuts[0].get_n_items())
        ]
        self.assertEqual(triggers, ["<Alt>Up", "<Alt>Down"])
        # Activating through the controller's own action runs the move.
        action = shortcuts[0].get_item(1).get_action()
        self.assertTrue(action.activate(Gtk.ShortcutActionFlags.EXCLUSIVE, items.row("a"), None))
        self.assertEqual(items.order, ["b", "a"])

    def test_the_moved_row_announces_its_position(self):
        items = _List(["a", "b", "c"])
        with mock.patch.object(Adw.ActionRow, "announce") as announce:
            items.reorderer.move("a", "bottom")
        message = announce.call_args[0][0]
        self.assertEqual(message, "prefs.reorder.announce|count=3,name=Row a,position=3")

    def test_an_apply_that_does_not_rebuild_the_row_still_counts(self):
        reorderer = RowReorderer(_t, "item", lambda: ["a", "b"], lambda order, moved: None)
        self.assertTrue(reorderer.move("a", "down"))


@needs_display
class TheDragTests(unittest.TestCase):
    def test_the_payload_names_the_list(self):
        items = _List(["a", "b"], kind="console")
        provider = items.reorderer._on_prepare("a", 3, 4)
        self.assertIsInstance(provider, Gdk.ContentProvider)
        self.assertEqual(items.reorderer.payload("a"), "console:a")
        self.assertEqual(items.reorderer._grab, (3, 4))

    def test_a_payload_from_elsewhere_is_not_a_row_here(self):
        items = _List(["a", "b"], kind="console")
        self.assertEqual(items.reorderer.key_from_payload("console:b"), "b")
        self.assertIsNone(items.reorderer.key_from_payload("provider:b"))
        self.assertIsNone(items.reorderer.key_from_payload("b"))
        self.assertIsNone(items.reorderer.key_from_payload("console:zz"))
        self.assertIsNone(items.reorderer.key_from_payload(None))

    def test_motion_paints_the_line_above_or_below(self):
        items = _List(["a", "b", "c", "d"])
        row_b, row_c = items.row("b"), items.row("c")
        motion = items.reorderer._on_motion
        with mock.patch.object(Adw.ActionRow, "get_height", return_value=50):
            self.assertEqual(motion(row_b, "b", 10, "item:d"), Gdk.DragAction.MOVE)
            self.assertTrue(row_b.has_css_class("reorder-drop-above"))
            motion(row_b, "b", 40, "item:d")
            self.assertTrue(row_b.has_css_class("reorder-drop-below"))
            self.assertFalse(row_b.has_css_class("reorder-drop-above"))
            motion(row_c, "c", 10, "item:a")
        self.assertFalse(row_b.has_css_class("reorder-drop-below"))
        self.assertTrue(row_c.has_css_class("reorder-drop-above"))
        items.reorderer._on_leave(row_b)  # not the hinted row: nothing
        self.assertTrue(row_c.has_css_class("reorder-drop-above"))
        items.reorderer._on_leave(row_c)
        self.assertFalse(row_c.has_css_class("reorder-drop-above"))

    def test_no_line_where_the_drag_cannot_land(self):
        items = _List(["a", "b", "c"])
        row = items.row("a")
        with mock.patch.object(Adw.ActionRow, "get_height", return_value=50):
            items.reorderer._on_motion(row, "a", 40, "item:c")
            self.assertTrue(row.has_css_class("reorder-drop-below"))
            for value in ("other:b", "plain text", None):
                self.assertEqual(
                    items.reorderer._on_motion(row, "a", 10, value), Gdk.DragAction(0)
                )
                self.assertFalse(row.has_css_class("reorder-drop-above"))
            self.assertFalse(row.has_css_class("reorder-drop-below"))
            self.assertEqual(
                items.reorderer._on_motion(row, "gone", 10, "item:b"), Gdk.DragAction(0)
            )

    def test_no_line_where_the_drop_would_change_nothing(self):
        items = _List(["a", "b", "c"])
        with mock.patch.object(Adw.ActionRow, "get_height", return_value=50):
            # Over the dragged row itself, and just below the row above it.
            for row, target, y in ((items.row("b"), "b", 10), (items.row("a"), "a", 40)):
                self.assertEqual(
                    items.reorderer._on_motion(row, target, y, "item:b"), Gdk.DragAction.MOVE
                )
                self.assertFalse(row.has_css_class("reorder-drop-above"))
                self.assertFalse(row.has_css_class("reorder-drop-below"))

    def test_the_end_of_a_drag_stops_the_autoscroll(self):
        items = _List(["a", "b"])
        items.reorderer.autoscroll = mock.Mock()
        items.reorderer._clear_hint()
        items.reorderer.autoscroll.stop.assert_called_once()

    def test_drag_begin_dims_the_row_and_sets_a_copy_as_the_icon(self):
        items = _List(["a", "b"], icon=True)
        row = items.row("a")
        drag = mock.Mock()
        icon = mock.Mock()
        items.reorderer._on_prepare("a", 5.6, 7.2)
        with mock.patch.object(reorderable_rows.Gtk.DragIcon, "get_for_drag", return_value=icon):
            items.reorderer._on_drag_begin(row, "a", drag)
        self.assertTrue(row.has_css_class("reorder-dragging"))
        drag.set_hotspot.assert_called_once_with(5, 7)
        copy_box = icon.set_child.call_args[0][0]
        self.assertTrue(copy_box.has_css_class("boxed-list"))
        copy = copy_box.get_row_at_index(0)
        self.assertEqual(copy.get_title(), "Row a")
        self.assertEqual(len(_handles(copy)), 1)
        # drag-end clears it all.
        items.reorderer._clear_hint()
        self.assertFalse(row.has_css_class("reorder-dragging"))

    def test_the_copy_of_a_row_with_no_icon(self):
        items = _List(["a", "b"])
        copy = items.reorderer._drag_copy(items.row("a"), "a").get_row_at_index(0)
        self.assertEqual(copy.get_subtitle(), "sub a")

    def test_dropping_on_the_upper_half_lands_above(self):
        items = _List(["a", "b", "c"])
        with mock.patch.object(Adw.ActionRow, "get_height", return_value=50):
            self.assertTrue(items.reorderer._on_drop("item:c", items.row("a"), "a", 5))
        self.assertEqual(items.order, ["c", "a", "b"])

    def test_dropping_on_the_lower_half_lands_below(self):
        items = _List(["a", "b", "c"])
        with mock.patch.object(Adw.ActionRow, "get_height", return_value=50):
            items.reorderer._on_drop("item:a", items.row("b"), "b", 40)
            self.assertEqual(items.order, ["b", "a", "c"])
            items.reorderer._on_drop("item:b", items.row("c"), "c", 40)
        self.assertEqual(items.order, ["a", "c", "b"])

    def test_dropping_a_row_onto_itself_changes_nothing(self):
        items = _List(["a", "b"])
        with mock.patch.object(Adw.ActionRow, "get_height", return_value=50):
            self.assertTrue(items.reorderer._on_drop("item:a", items.row("a"), "a", 5))
        self.assertEqual(items.applied, [])

    def test_a_foreign_drop_is_refused(self):
        items = _List(["a", "b"])
        row = items.row("a")
        self.assertFalse(items.reorderer._on_drop("other:a", row, "a", 5))
        self.assertFalse(items.reorderer._on_drop("item:a", row, "gone", 5))
        self.assertEqual(items.applied, [])

    def test_the_drag_controllers_are_installed(self):
        items = _List(["a", "b"])
        controllers = items.row("a").observe_controllers()
        kinds = {type(controllers.get_item(i)) for i in range(controllers.get_n_items())}
        self.assertIn(Gtk.DragSource, kinds)
        self.assertIn(Gtk.DropTarget, kinds)

    def test_the_controller_signals_reach_the_handlers(self):
        items = _List(["a", "b"])
        row = items.row("a")
        controllers = row.observe_controllers()
        found = [controllers.get_item(i) for i in range(controllers.get_n_items())]
        source = next(c for c in found if isinstance(c, Gtk.DragSource))
        target = next(c for c in found if isinstance(c, Gtk.DropTarget))
        self.assertIsNotNone(source.emit("prepare", 1.0, 2.0))
        with mock.patch.object(items.reorderer, "_on_drag_begin") as begin:
            source.emit("drag-begin", None)
        begin.assert_called_once()
        row.add_css_class("reorder-dragging")
        items.reorderer._dragging_row = row
        source.emit("drag-end", None, False)
        self.assertFalse(row.has_css_class("reorder-dragging"))
        items.reorderer._dragging_row = row
        row.add_css_class("reorder-dragging")
        source.emit("drag-cancel", None, Gdk.DragCancelReason.USER_CANCELLED)
        self.assertFalse(row.has_css_class("reorder-dragging"))
        with mock.patch.object(items.reorderer, "_on_motion", return_value=Gdk.DragAction.MOVE) as motion:
            target.emit("motion", 1.0, 2.0)
        motion.assert_called_once_with(row, "a", 2.0, None)
        self.assertTrue(target.get_preload())
        with mock.patch.object(items.reorderer, "_on_leave") as leave:
            target.emit("leave")
        leave.assert_called_once_with(row)
        with mock.patch.object(items.reorderer, "_on_drop", return_value=True) as drop:
            target.emit("drop", "item:b", 1.0, 2.0)
        drop.assert_called_once_with("item:b", row, "a", 2.0)


class _Adjustment:
    def __init__(self, value=100, lower=0, upper=1000, page=200):
        self.value, self.lower, self.upper, self.page = value, lower, upper, page

    def get_value(self):
        return self.value

    def get_lower(self):
        return self.lower

    def get_upper(self):
        return self.upper

    def get_page_size(self):
        return self.page

    def set_value(self, value):
        self.value = value


@needs_display
class TheAutoscrollTests(unittest.TestCase):
    def setUp(self):
        self.scrolled = Gtk.ScrolledWindow()
        self.auto = EdgeAutoscroll(self.scrolled)
        patcher = mock.patch.object(Gtk.ScrolledWindow, "get_height", return_value=400)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_speed_grows_towards_the_edges(self):
        self.assertLess(self.auto.speed_at(0), self.auto.speed_at(30))
        self.assertLess(self.auto.speed_at(30), 0)
        self.assertEqual(self.auto.speed_at(200), 0)
        self.assertGreater(self.auto.speed_at(390), self.auto.speed_at(370))
        self.assertGreater(self.auto.speed_at(370), 0)
        self.assertEqual(self.auto.speed_at(-20), self.auto.speed_at(0))

    def test_hovering_an_edge_starts_one_tick_and_leaving_stops_it(self):
        with mock.patch.object(Gtk.ScrolledWindow, "add_tick_callback", return_value=7) as add, \
                mock.patch.object(Gtk.ScrolledWindow, "remove_tick_callback") as remove:
            self.auto.on_motion(10)
            self.auto.on_motion(5)
            add.assert_called_once()
            self.auto.on_motion(200)
            self.assertEqual(self.auto.speed, 0)
            self.auto.stop()
            remove.assert_called_once_with(7)
            self.auto.stop()
            remove.assert_called_once()

    def test_a_tick_scrolls_within_the_bounds(self):
        adjustment = _Adjustment(value=5)
        with mock.patch.object(Gtk.ScrolledWindow, "get_vadjustment", return_value=adjustment):
            self.auto.speed = -14
            self.assertEqual(self.auto._on_tick(), GLib.SOURCE_CONTINUE)
            self.assertEqual(adjustment.value, 0)
            adjustment.value = 795
            self.auto.speed = 14
            self.auto._on_tick()
            self.assertEqual(adjustment.value, 800)
            self.auto._tick = 3
            self.auto.speed = 0
            self.assertEqual(self.auto._on_tick(), GLib.SOURCE_REMOVE)
            self.assertIsNone(self.auto._tick)

    def test_the_drop_motion_controller_drives_it(self):
        controllers = self.scrolled.observe_controllers()
        motion = next(
            controllers.get_item(i) for i in range(controllers.get_n_items())
            if isinstance(controllers.get_item(i), Gtk.DropControllerMotion)
        )
        with mock.patch.object(self.auto, "on_motion") as on_motion, \
                mock.patch.object(self.auto, "stop") as stop:
            motion.emit("enter", 1.0, 2.0)
            motion.emit("motion", 1.0, 3.0)
            motion.emit("leave")
        self.assertEqual([c.args for c in on_motion.call_args_list], [(2.0,), (3.0,)])
        stop.assert_called_once()

    def test_a_preferences_page_has_a_scrolled_window(self):
        page = Adw.PreferencesPage()
        self.assertIsInstance(find_scrolled_window(page), Gtk.ScrolledWindow)
        self.assertIsInstance(install_autoscroll(page), EdgeAutoscroll)

    def test_a_widget_with_none_gets_none(self):
        box = Gtk.Box()
        box.append(Gtk.Label())
        self.assertIsNone(install_autoscroll(box))


if __name__ == "__main__":
    unittest.main()
