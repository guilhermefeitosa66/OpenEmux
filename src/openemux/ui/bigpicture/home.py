"""Home: Big Picture's first page (issue 1534, direction B of issue 1528).

The task banners, then "Jump back in": the games played last, newest first,
eight at most, as wide tiles -- the newest save state's screenshot (else the
cover), the title, and when and how long it was played. A continues the game
(what Play does on its details page: the automatic state when it has one), X
stars it, Y opens its details. A last tile, "See all", opens the recent list
with its Statistics row. With nothing played yet, one line says where the
games will show.

Under it, "Consoles": a carousel of tall cards, All games first, then every
console that has games, in the console's color with its pixel art. A opens
the Library on that scope; Y opens the order of the consoles. An empty
library shows the empty state with an "Import ROMs" button instead.
"""

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk, Pango

from openemux.core import cover_cache
from openemux.ui.bigpicture.banners import TaskBanners
from openemux.ui.bigpicture.cards import CONSOLE_KINDS, card_for, focused_card
from openemux.ui.bigpicture.widgets import BigPage, bp_scroller, button_content, empty_state

#: How many games "Jump back in" shows; "See all" has the rest.
MAX_TILES = 8
#: A tile's picture, at scale 1.0 (the size the stylesheet gives the tile).
TILE = (400, 250)


class ResumeTile(Gtk.Button):
    """A played game: its picture, its title and when it was played."""

    def __init__(self, rom, title, caption, on_activate):
        super().__init__()
        self.rom = rom
        self.add_css_class("bp-resume-tile")
        overlay = Gtk.Overlay()
        self.picture = Gtk.Picture()
        self.picture.set_content_fit(Gtk.ContentFit.COVER)
        self.picture.set_can_shrink(True)
        self.picture.add_css_class("bp-resume-picture")
        overlay.set_child(self.picture)
        shade = Gtk.Box()
        shade.add_css_class("bp-resume-shade")
        shade.set_can_target(False)
        overlay.add_overlay(shade)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text.add_css_class("bp-resume-text")
        text.set_valign(Gtk.Align.END)
        text.set_can_target(False)
        self.title_label = Gtk.Label(label=title, xalign=0.0)
        self.title_label.add_css_class("bp-resume-title")
        self.title_label.set_ellipsize(Pango.EllipsizeMode.END)
        text.append(self.title_label)
        self.caption = Gtk.Label(label=caption, xalign=0.0)
        self.caption.add_css_class("bp-resume-caption")
        self.caption.set_ellipsize(Pango.EllipsizeMode.END)
        text.append(self.caption)
        overlay.add_overlay(text)
        # The play badge; the stylesheet shows it on the focused tile only.
        self.badge = Gtk.Image.new_from_icon_name("media-playback-start-symbolic")
        self.badge.add_css_class("bp-resume-badge")
        self.badge.set_halign(Gtk.Align.END)
        self.badge.set_valign(Gtk.Align.START)
        self.badge.set_can_target(False)
        overlay.add_overlay(self.badge)
        self.set_child(overlay)
        self.connect("clicked", lambda _b: on_activate(self.rom))

    def show_pixbuf(self, pixbuf):
        if pixbuf is not None:
            from openemux.ui.rom_card import texture_for

            self.picture.set_paintable(texture_for(pixbuf))


class SeeAllTile(Gtk.Button):
    """The row's last tile: the whole recent list."""

    def __init__(self, label, on_activate):
        super().__init__()
        self.rom = None
        self.add_css_class("bp-resume-tile")
        self.add_css_class("bp-see-all")
        content = button_content("go-next-symbolic", label)
        content.set_halign(Gtk.Align.CENTER)
        content.set_valign(Gtk.Align.CENTER)
        self.set_child(content)
        self.connect("clicked", lambda _b: on_activate())


def section_title(text):
    label = Gtk.Label(label=text, xalign=0.0)
    label.add_css_class("bp-section-title")
    return label


def clear(box):
    child = box.get_first_child()
    while child is not None:
        following = child.get_next_sibling()
        box.remove(child)
        child = following


class HomePage(BigPage):
    context = "bp-home"

    def __init__(self, shell):
        t = shell.win.t
        super().__init__(shell, t("big_picture.tab.home"), crumbs=[], tag="bp-home")
        self.tiles = []
        self.see_all = None
        self.cards = []
        # What had the focus when a page was pushed over Home (see remember_focus).
        self._return_to = None

        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20)
        self.banners = TaskBanners(shell, library=True)
        column.append(self.banners)

        self.played = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20)
        self.played.append(section_title(t("big_picture.home.jump_back_in")))
        self.tiles_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=34)
        self.tiles_scroller = bp_scroller(self.tiles_box, horizontal=True, lift=True)
        self.played.append(self.tiles_scroller)
        self.nothing_played = Gtk.Label(label=t("big_picture.home.nothing_played"), xalign=0.0)
        self.nothing_played.add_css_class("bp-body")
        self.played.append(self.nothing_played)
        column.append(self.played)

        self.consoles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20)
        self.consoles.append(section_title(t("big_picture.home.consoles")))
        self.cards_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=30)
        self.cards_scroller = bp_scroller(self.cards_box, horizontal=True)
        self.consoles.append(self.cards_scroller)
        column.append(self.consoles)

        self.empty = empty_state("folder-download-symbolic", t("big_picture.home.empty"))
        self.import_button = Gtk.Button()
        self.import_button.add_css_class("bp-accent-button")
        self.import_button.set_halign(Gtk.Align.CENTER)
        self.import_button.set_child(button_content("folder-download-symbolic", t("big_picture.shelf.import")))
        self.import_button.connect("clicked", lambda _b: self.shell.open_import())
        self.empty.append(self.import_button)
        column.append(self.empty)
        column.set_margin_bottom(24)
        self.scroller = self.scrolled(column)
        self.body.append(self.scroller)

    # -- what it shows ------------------------------------------------------------
    def refresh(self):
        """Rebuild the tiles and the cards from the library as it is now.

        The library can change under the pad (a game ending, a scan): the
        tile or card the focus was on comes back focused.
        """
        win = self.win
        focus = win.get_focus()
        tile = self.focused_tile()
        focused_path = tile.rom.get("path") if tile is not None else None
        on_see_all = self.see_all is not None and focus is self.see_all
        card = focused_card(win, self.cards)
        focused_scope = card.scope_id if card is not None else None
        self._build_tiles()
        self._build_cards()
        has_games = bool(self.cards) and self.shell.game_count(self.cards[0].scope_id) > 0
        self.played.set_visible(has_games)
        self.consoles.set_visible(has_games)
        self.empty.set_visible(not has_games)
        self.sync_banners()
        if focused_path is not None:
            target = next((tile for tile in self.tiles if tile.rom.get("path") == focused_path), None)
            self._refocus(target)
        elif on_see_all:
            self._refocus(self.see_all)
        elif focused_scope is not None:
            self._refocus(next((card for card in self.cards if card.scope_id == focused_scope), None))

    def _refocus(self, widget):
        if widget is not None and widget.get_visible():
            widget.grab_focus()
        else:
            self.focus_default()

    def _build_tiles(self):
        win, t = self.win, self.win.t
        from openemux.ui.bigpicture.details import shown_title

        clear(self.tiles_box)
        self.tiles = []
        self.see_all = None
        entries = list(win.pages.recent_entries())
        for rom in entries[:MAX_TILES]:
            caption = win.play_caption(rom) or t("details.never_played")
            tile = ResumeTile(rom, shown_title(win, rom), caption, self.continue_game)
            self.tiles_box.append(tile)
            self.tiles.append(tile)
            self._load_picture(tile)
        if self.tiles:
            self.see_all = SeeAllTile(t("big_picture.home.see_all"), self.shell.open_recent)
            self.tiles_box.append(self.see_all)
        self.tiles_scroller.set_visible(bool(self.tiles))
        self.nothing_played.set_visible(not self.tiles)

    def _build_cards(self):
        from openemux.ui.bigpicture.shell import scope_kind

        clear(self.cards_box)
        self.cards = []
        for scope_id in self.shell.library_scopes():
            if scope_kind(scope_id) not in CONSOLE_KINDS:
                continue
            card = card_for(self.shell, scope_id, vertical=True)
            card.connect("clicked", lambda _b, scope_id=scope_id: self.shell.open_library(scope_id))
            self.cards_box.append(card)
            self.cards.append(card)

    def _load_picture(self, tile):
        from openemux.ui.bigpicture.recent import latest_picture

        win = self.win
        width, height = TILE

        def _worker():
            path = latest_picture(win, tile.rom)
            pixbuf = cover_cache.load_cover(str(path), width, height) if path else None
            GLib.idle_add(self._apply, tile, pixbuf)

        cover_cache.submit(_worker)

    @staticmethod
    def _apply(tile, pixbuf):
        tile.show_pixbuf(pixbuf)
        return GLib.SOURCE_REMOVE

    def sync_banners(self):
        self.banners.sync()

    # -- the pad --------------------------------------------------------------------
    def continue_game(self, rom):
        """A on a tile: what Play does on the details page (its automatic state, if any)."""
        self.win.on_launch_game(rom)
        return True

    def focused_tile(self):
        focus = self.win.get_focus()
        return next((tile for tile in self.tiles if focus is tile), None)

    def on_pad_action(self, action):
        """X: the focused game's star. Y: its details, or the consoles' order on a card."""
        tile = self.focused_tile()
        if tile is not None:
            if action == "context":
                self.win._toggle_favorite_from_ui(tile.rom)
                return True
            if action == "favorite":
                self.shell.open_details(tile.rom)
                return True
            return False
        if action == "favorite" and focused_card(self.win, self.cards) is not None:
            self.shell.open_settings("library")
            return True
        return False

    def remember_focus(self):
        """A page is pushed over Home: note the tile or card the focus is on.

        The way back rebuilds the tiles (a game may have been played), so
        the widget itself is gone; its game or its scope finds the new one.
        """
        tile = self.focused_tile()
        card = focused_card(self.win, self.cards)
        if tile is not None:
            self._return_to = ("tile", tile.rom.get("path"))
        elif self.see_all is not None and self.win.get_focus() is self.see_all:
            self._return_to = ("see_all", None)
        elif card is not None:
            self._return_to = ("card", card.scope_id)
        else:
            self._return_to = None

    def forget_focus(self):
        self._return_to = None

    def _return_widget(self):
        kind, key = self._return_to
        if kind == "tile":
            return next((tile for tile in self.tiles if tile.rom.get("path") == key), None)
        if kind == "see_all":
            return self.see_all
        return next((card for card in self.cards if card.scope_id == key), None)

    def focus_default(self):
        if self._return_to is not None:
            widget = self._return_widget()
            if widget is not None and widget.get_visible():
                return widget.grab_focus()
        if self.played.get_visible() and self.tiles:
            return self.tiles[0].grab_focus()
        if self.consoles.get_visible() and self.cards:
            return self.cards[0].grab_focus()
        return self.import_button.grab_focus()

    def hints(self, g, t):
        if self.focused_tile() is not None:
            return [
                (g["confirm"], t("big_picture.hints.continue")),
                (g["context"], t("hints.favorite")),
                (g["favorite"], t("big_picture.hints.details")),
                (g["consoles"], t("big_picture.hints.tabs")),
                (g["search"], t("hints.search")),
            ]
        if focused_card(self.win, self.cards) is not None:
            return [
                (g["confirm"], t("big_picture.hints.open")),
                (g["favorite"], t("big_picture.hints.order")),
                (g["consoles"], t("big_picture.hints.tabs")),
                (g["search"], t("hints.search")),
            ]
        return [
            (g["confirm"], t("big_picture.hints.open")),
            (g["consoles"], t("big_picture.hints.tabs")),
            (g["search"], t("hints.search")),
        ]


__all__ = ["HomePage", "ResumeTile", "SeeAllTile", "MAX_TILES", "TILE"]
