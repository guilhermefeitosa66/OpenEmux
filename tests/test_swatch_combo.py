"""A combo row whose choices carry a color swatch (issue 1087)."""

import unittest

from tests.gtk_display import HAVE_DISPLAY, needs_display

if HAVE_DISPLAY:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gtk

    from openemux.ui import swatch_combo


class _Item:
    """The two halves of a Gtk.ListItem the factory uses."""

    def __init__(self, text):
        self._string = Gtk.StringObject.new(text)
        self.child = None

    def set_child(self, child):
        self.child = child

    def get_child(self):
        return self.child

    def get_item(self):
        return self._string


@needs_display
class SwatchComboTests(unittest.TestCase):
    def test_bind_puts_the_label_s_swatch_beside_it(self):
        asked = []
        factory = swatch_combo.swatch_factory(lambda text: asked.append(text) or "#112233")
        item = _Item("Black")
        swatch_combo._setup(factory, item)
        swatch_combo._bind(factory, item, lambda text: asked.append(text) or "#112233")
        box = item.get_child()
        self.assertIsInstance(box.get_first_child(), Gtk.DrawingArea)
        self.assertEqual(box.get_last_child().get_label(), "Black")
        self.assertEqual(asked, ["Black"])
        # A rebind (the list recycles rows) swaps the swatch, not the box.
        first = box.get_first_child()
        swatch_combo._bind(factory, item, lambda _text: None)
        self.assertIsNot(box.get_first_child(), first)
        self.assertIs(item.get_child(), box)

    def test_use_swatches_reads_the_row_s_map(self):
        row = Adw.ComboRow()
        swatch_combo.use_swatches(row)
        self.assertEqual(row.swatches, {})
        self.assertIsInstance(row.get_factory(), Gtk.SignalListItemFactory)
        model = Gtk.StringList()
        model.append("Red")
        row.swatches["Red"] = "#B23A34"
        row.set_model(model)


if __name__ == "__main__":
    unittest.main()
