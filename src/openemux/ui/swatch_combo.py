"""A combo row whose choices carry a color swatch (issue 1087).

The cartridge color used to be picked from the right-click menu, where every
name came with its color. Game details' combo row (issue 1082) and the bulk
editor list the same colors, and a name alone ("Teal" or "Green"?) is
guesswork. This factory draws the same swatch the menu draws, beside the
label, in the closed row and in its list.

The row's model stays a ``Gtk.StringList``: the swatch is looked up by the
label, which every caller builds unique (named colors, ``#RRGGBB`` customs
and one "Console default (...)" entry).
"""

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk

from openemux.ui.context_menu import _swatch_widget


def _setup(_factory, item):
    box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    box.append(_swatch_widget(None))
    label = Gtk.Label(xalign=0)
    box.append(label)
    item.set_child(box)


def _bind(_factory, item, swatch_for):
    box = item.get_child()
    text = item.get_item().get_string()
    old = box.get_first_child()
    box.remove(old)
    box.prepend(_swatch_widget(swatch_for(text)))
    box.get_last_child().set_label(text)


def swatch_factory(swatch_for):
    """A list item factory showing ``swatch_for(label)`` beside each label.

    ``swatch_for`` returns a ``#rrggbb`` hex, or ``None`` for a blank spacer
    that keeps the labels aligned.
    """
    factory = Gtk.SignalListItemFactory()
    factory.connect("setup", _setup)
    factory.connect("bind", _bind, swatch_for)
    return factory


def use_swatches(row):
    """Give an ``Adw.ComboRow`` swatches, read from ``row.swatches``.

    ``row.swatches`` maps a label to its hex; the caller refills it whenever
    it rebuilds the model.
    """
    row.swatches = {}
    row.set_factory(swatch_factory(lambda text: row.swatches.get(text)))
    return row
