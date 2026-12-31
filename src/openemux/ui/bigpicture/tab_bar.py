"""Big Picture's top bar: the tabs across the top of every page (issue 1534).

The app's logo, then the shoulder that steps back (LB), the five tabs --
Home, Library, Collections, Import, Settings -- each a label on a pill, the
one on screen on the accent's, and the shoulder that steps forward (RB). At
the right, Search and "Back to desktop": round buttons, actions rather than
tabs, so LB and RB never land on them (issue 978) and they never take the
pill. Down from the bar goes into the page; Up from a page's top row comes
back here.
"""

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk

from openemux.ui.bigpicture.widgets import icon_button

TAB_HOME = "home"
TAB_LIBRARY = "library"
TAB_COLLECTIONS = "collections"
TAB_IMPORT = "import"
TAB_SETTINGS = "settings"

#: The tabs, left to right: id, label key.
TABS = (
    (TAB_HOME, "big_picture.tab.home"),
    (TAB_LIBRARY, "big_picture.tab.library"),
    (TAB_COLLECTIONS, "big_picture.tab.collections"),
    (TAB_IMPORT, "big_picture.tab.import"),
    (TAB_SETTINGS, "big_picture.tab.settings"),
)
TAB_IDS = tuple(tab_id for tab_id, _key in TABS)

#: The way out, at the right end: id, label key, icon (the header button's screen).
DESKTOP = ("desktop", "big_picture.tab.desktop", "video-display-symbolic")
#: Search, beside it: its label key and icon.
SEARCH = ("hints.search", "system-search-symbolic")

#: The app's icon, the bar's logo.
LOGO_ICON = "io.github.guilhermefeitosa66.OpenEmux"


class TabButton(Gtk.Button):
    """One tab: its label on a pill, the accent's while it is on screen."""

    def __init__(self, tab_id, label):
        super().__init__()
        self.tab_id = tab_id
        self.add_css_class("bp-tab")
        pill = Gtk.Box()
        pill.add_css_class("bp-tab-pill")
        self.label = Gtk.Label(label=label)
        self.label.add_css_class("bp-tab-label")
        pill.append(self.label)
        self.set_child(pill)

    def set_current(self, current):
        if current:
            self.add_css_class("bp-current")
        else:
            self.remove_css_class("bp-current")


def glyph_label(text=""):
    """A controller button's name on a small key cap (LB, RB, LT, RT)."""
    label = Gtk.Label(label=text)
    label.add_css_class("bp-glyph")
    label.set_valign(Gtk.Align.CENTER)
    return label


def shoulder_glyphs(pair):
    """``"LB/RB"`` as ``("LB", "RB")``; one name for both when it has no slash."""
    left, _slash, right = (pair or "").partition("/")
    return left, right or left


class TabBar(Gtk.Box):
    """The bar. ``on_select(tab_id)`` runs when a tab is activated,
    ``on_search()`` and ``on_leave()`` when the round buttons are."""

    def __init__(self, t, on_select, on_search=None, on_leave=None):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self.add_css_class("bp-topbar")
        self.on_select = on_select
        self.current = TAB_HOME
        logo = Gtk.Image.new_from_icon_name(LOGO_ICON)
        logo.add_css_class("bp-topbar-logo")
        logo.set_valign(Gtk.Align.CENTER)
        self.append(logo)
        self.prev_glyph = glyph_label()
        self.append(self.prev_glyph)
        self.buttons = {}
        for tab_id, key in TABS:
            button = TabButton(tab_id, t(key))
            button.set_valign(Gtk.Align.CENTER)
            button.connect("clicked", lambda _b, tab_id=tab_id: self.on_select(tab_id))
            self.append(button)
            self.buttons[tab_id] = button
        self.next_glyph = glyph_label()
        self.append(self.next_glyph)
        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        self.append(spacer)
        self.search_button = icon_button(SEARCH[1], t(SEARCH[0]), on_search)
        self.search_button.set_valign(Gtk.Align.CENTER)
        self.append(self.search_button)
        self.desktop_button = icon_button(DESKTOP[2], t(DESKTOP[1]), on_leave)
        self.desktop_button.add_css_class("bp-topbar-desktop")
        self.desktop_button.set_valign(Gtk.Align.CENTER)
        self._sync_accessible(t)
        self.append(self.desktop_button)
        self.mark(TAB_HOME)
        #: Down from the bar: the page's own first place (the shell sets it).
        self.on_down = None

    def pad_move(self, direction, _focus):
        """Down leaves the bar for the page; Up stays (nothing is above it)."""
        if direction == "down" and self.on_down is not None:
            self.on_down()
            return True
        return direction == "up"

    def _sync_accessible(self, t):
        for widget, key in ((self.search_button, SEARCH[0]), (self.desktop_button, DESKTOP[1])):
            widget.update_property([Gtk.AccessibleProperty.LABEL], [t(key)])

    def mark(self, tab_id):
        """Put the pill on ``tab_id`` without selecting it."""
        self.current = tab_id
        for button_id, button in self.buttons.items():
            button.set_current(button_id == tab_id)

    def neighbour(self, delta):
        """The tab ``delta`` steps from the current one, wrapping around."""
        index = TAB_IDS.index(self.current) if self.current in TAB_IDS else 0
        return TAB_IDS[(index + delta) % len(TAB_IDS)]

    def focus_current(self):
        return self.buttons[self.current].grab_focus()

    def set_glyphs(self, pair):
        """The shoulders' names, for the pad in hand or the keys standing in."""
        left, right = shoulder_glyphs(pair)
        self.prev_glyph.set_label(left)
        self.next_glyph.set_label(right)

    def retranslate(self, t):
        for tab_id, key in TABS:
            self.buttons[tab_id].label.set_label(t(key))
        self.search_button.set_tooltip_text(t(SEARCH[0]))
        self.desktop_button.set_tooltip_text(t(DESKTOP[1]))
        self._sync_accessible(t)


__all__ = [
    "TabBar", "TabButton", "TABS", "TAB_IDS", "DESKTOP", "SEARCH", "glyph_label", "shoulder_glyphs",
    "TAB_HOME", "TAB_LIBRARY", "TAB_COLLECTIONS", "TAB_IMPORT", "TAB_SETTINGS",
]
