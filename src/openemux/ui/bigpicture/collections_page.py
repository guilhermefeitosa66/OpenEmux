"""Collections: the scopes that are not consoles, a tab of their own (issue 1534).

"Collections" in big letters, then a card per collection: Favorites, the
Trophy Case and Hidden while they hold a game, then every playlist, regular
and smart, with its glyph and how many games it holds. A on a card opens its
games, pushed over this page with a "‹ Collections" link back. With none of
them, one line says what shows up here.
"""

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk

from openemux.ui.bigpicture.cards import COLLECTION_KINDS, card_for, focused_card
from openemux.ui.bigpicture.widgets import BigPage, empty_state, page_heading

#: Cards in a row, as the Shelf had them.
COLUMNS = 3
#: The space between the cards, both ways (unscaled).
GRID_SPACING = 24


class CollectionsPage(BigPage):
    context = "bp-page"

    def __init__(self, shell):
        t = shell.win.t
        super().__init__(shell, t("big_picture.tab.collections"), crumbs=[], tag="bp-collections")
        self.cards = []
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20)
        self.heading = page_heading(t("big_picture.collections.title"))
        column.append(self.heading)
        self.grid = Gtk.Grid()
        self.grid.set_column_spacing(GRID_SPACING)
        self.grid.set_row_spacing(GRID_SPACING)
        self.grid.set_column_homogeneous(True)
        self.grid.set_margin_bottom(24)
        column.append(self.grid)
        self.empty = empty_state("view-list-symbolic", t("big_picture.collections.empty"))
        column.append(self.empty)
        self.scroller = self.scrolled(column)
        self.body.append(self.scroller)

    def scopes(self):
        from openemux.ui.bigpicture.shell import scope_kind

        return [scope for scope in self.shell.library_scopes() if scope_kind(scope) in COLLECTION_KINDS]

    def refresh(self):
        """Rebuild the cards; the one the focus was on comes back focused."""
        card = focused_card(self.win, self.cards)
        focused = card.scope_id if card is not None else None
        child = self.grid.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self.grid.remove(child)
            child = following
        self.cards = []
        for scope_id in self.scopes():
            card = card_for(self.shell, scope_id)
            card.connect("clicked", lambda _b, scope_id=scope_id: self.shell.open_collection(scope_id))
            index = len(self.cards)
            self.grid.attach(card, index % COLUMNS, index // COLUMNS, 1, 1)
            self.cards.append(card)
        self.grid.set_visible(bool(self.cards))
        self.empty.set_visible(not self.cards)
        if focused is not None:
            card = next((card for card in self.cards if card.scope_id == focused), None)
            if card is not None:
                card.grab_focus()
            else:
                self.focus_default()

    def focus_default(self):
        if self.cards:
            return self.cards[0].grab_focus()
        return self.shell.focus_tabs()

    def hints(self, g, t):
        return [
            (g["confirm"], t("big_picture.hints.open")),
            (g["back"], t("big_picture.hints.home")),
            (g["consoles"], t("big_picture.hints.tabs")),
            (g["search"], t("hints.search")),
        ]


__all__ = ["CollectionsPage", "COLUMNS", "GRID_SPACING"]
