"""The scope cards Home and Collections show (issues 957, 1534).

A card is a library scope -- All games, a console, Favorites, the Trophy
Case, Hidden, a playlist -- with its art, a short line over its name, and
how many games it holds. A console's card is in the console's own color
(``core.big_picture_shelf``) with its pixel art; the others take the
sidebar's glyph. Home's carousel stands them up (``vertical``); the
Collections grid lays them flat, the art beside the text.
"""

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, Pango

from openemux.core.big_picture_shelf import css_class, short_name
from openemux.ui.bigpicture.widgets import PixelIcon
from openemux.ui.console_icons import console_texture, console_texture_1x, scope_icon_name
from openemux.ui.scopes import RECENT_ID, collection_slug

#: The kinds of scope that are consoles on Home, and collections on their tab.
CONSOLE_KINDS = ("all", "console")
COLLECTION_KINDS = ("favorites", "trophies", "hidden", "collection")


class ScopeCard(Gtk.Button):
    """A scope's card: its art, its short line, its name, its count."""

    def __init__(self, scope_id, eyebrow, name, count, textures=None, icon_name=None, style=None,
                 vertical=False):
        super().__init__()
        self.scope_id = scope_id
        self.add_css_class("bp-shelf-card")
        if vertical:
            self.add_css_class("bp-vertical")
        if style:
            self.add_css_class(style)
        self.set_hexpand(not vertical)
        # The gap between the art and the text is the stylesheet's
        # (``border-spacing``), so it scales with everything else.
        orientation = Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL
        box = Gtk.Box(orientation=orientation, spacing=0)
        box.set_valign(Gtk.Align.CENTER)
        textures = [texture for texture in (textures or ()) if texture is not None]
        if textures:
            # The console's pixel art at a whole multiple, nearest-neighbour
            # (issue 964), the chips' widget (issue 962) in the card's box.
            # Neither it nor its box expands, so the text gets the rest.
            art = PixelIcon(textures)
            art.remove_css_class("bp-chip-art")
        else:
            # Centred in the box without expanding it (an expanding child
            # would take width from the name).
            art = Gtk.CenterBox()
            art.set_center_widget(Gtk.Image.new_from_icon_name(icon_name or "input-gaming-symbolic"))
        #: The art's box, the one the stylesheet sizes (``.bp-shelf-art``).
        self.art = art
        art.add_css_class("bp-shelf-art")
        art.set_valign(Gtk.Align.CENTER)
        if vertical:
            art.set_halign(Gtk.Align.CENTER)
        box.append(art)
        xalign = 0.5 if vertical else 0.0
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        text.set_valign(Gtk.Align.CENTER)
        text.set_hexpand(True)
        self.eyebrow_label = Gtk.Label(label=eyebrow, xalign=xalign)
        self.eyebrow_label.add_css_class("bp-shelf-eyebrow")
        text.append(self.eyebrow_label)
        self.name_label = Gtk.Label(label=name, xalign=xalign)
        self.name_label.add_css_class("bp-shelf-name")
        self.name_label.set_wrap(True)
        self.name_label.set_wrap_mode(Pango.WrapMode.WORD)
        self.name_label.set_lines(2)
        self.name_label.set_ellipsize(Pango.EllipsizeMode.END)
        if vertical:
            self.name_label.set_justify(Gtk.Justification.CENTER)
            # As wide as the card, so a long name wraps rather than widening it.
            self.name_label.set_max_width_chars(1)
        text.append(self.name_label)
        self.count_label = Gtk.Label(label=count or "", xalign=xalign)
        self.count_label.add_css_class("bp-shelf-count")
        text.append(self.count_label)
        box.append(text)
        self.set_child(box)


def games_label(t, count):
    """``1 game`` / ``12 games``."""
    if count == 1:
        return t("header.subtitle.one_game")
    return t("header.subtitle.games", count=count)


def card_for(shell, scope_id, vertical=False):
    """The card of a scope; Recently played is Home's own row, so none."""
    from openemux.ui.bigpicture.shell import scope_kind

    win, t = shell.win, shell.win.t
    kind = scope_kind(scope_id)
    if kind == "recent" or scope_id == RECENT_ID:
        return None
    count = games_label(t, shell.game_count(scope_id))
    name = win.sidebar.label_for(scope_id)
    if kind == "all":
        card = ScopeCard(scope_id, t("big_picture.shelf.library"), t("big_picture.shelf.all_games"),
                         count, icon_name="view-grid-symbolic", style="bp-shelf-all", vertical=vertical)
    elif kind == "favorites":
        card = ScopeCard(scope_id, t("big_picture.shelf.library"), name, count,
                         icon_name="starred-symbolic", vertical=vertical)
    elif kind in ("hidden", "trophies"):
        card = ScopeCard(scope_id, t("big_picture.shelf.library"), name, count,
                         icon_name=scope_icon_name(scope_id), vertical=vertical)
    elif kind == "collection":
        smart = win.collection_manager.is_smart(collection_slug(scope_id))
        card = ScopeCard(scope_id, t("big_picture.shelf.playlist"), name, count,
                         icon_name=scope_icon_name(scope_id, smart=smart), vertical=vertical)
    else:
        card = ScopeCard(scope_id, short_name(scope_id), name, count,
                         textures=(console_texture(scope_id), console_texture_1x(scope_id)),
                         style=css_class(scope_id), vertical=vertical)
    card.style_kind = kind
    return card


def focused_card(win, cards):
    """The card holding the window's focus, or None."""
    focus = win.get_focus()
    if focus is None:
        return None
    return next((card for card in cards if focus is card or focus.is_ancestor(card)), None)


__all__ = [
    "ScopeCard", "card_for", "games_label", "focused_card", "CONSOLE_KINDS", "COLLECTION_KINDS",
]
