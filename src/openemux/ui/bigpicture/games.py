"""The Library: the games of a scope, across the whole width (issues 957, 975, 1527, 1534).

A root page of its own since issue 1534. Two rows over the games, so they
start high on the screen. The header row: the scope's title and how many
games it has, the "Sort · Name" and "Filter · All" chips, the Cartridges /
Covers / List switch and the task banners as chips. The console strip
under it: the trigger that steps back (LT), All and one tile per console --
its pixel art over its short code, the one on screen marked -- and the
trigger that steps forward (RT); the triggers walk it, wrapping. Then the
games themselves -- the window's own page for the scope, borrowed while the
mode is on, so its grids, its per-console sections in "All" and its empty
states are the desktop's -- at 200%, grown so the columns fill the width
(issue 1000) but never so tall that two rows do not fit.

A collection (Favorites, a playlist) opens the same page pushed over the
Collections tab, with "‹ Collections" to go back; the strip marks no tile
then, and the triggers go to the consoles.

A game's details are a page of their own (``details.GameDetailsPage``),
which A opens; B comes back here, to the same game, the scroll kept.
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import GLib, Gtk, Pango

from openemux.core import library_facets
from openemux.core.big_picture_shelf import short_name
from openemux.core.library_view import (
    VIEW_MODE_CARTRIDGE as CARTRIDGE,
    VIEW_MODE_COVER as COVER,
    VIEW_MODE_LIST as LIST,
)
from openemux.core import cartridge_render
from openemux.core.scraper import COVER_ART
from openemux.core.systems import get_icon_name
from openemux.ui.bigpicture.banners import TaskBanners
from openemux.ui.bigpicture.tab_bar import glyph_label
from openemux.ui.bigpicture.widgets import (
    BigPage,
    Chip,
    PixelIcon,
    Segments,
    bp_scroller,
    once,
)
from openemux.ui.console_icons import console_art_textures
from openemux.ui.scopes import ALL_CONSOLES_ID, FAVORITES_ID

#: The view switch: id, icon, the key of its tooltip and heading.
VIEWS = (
    (CARTRIDGE, "media-floppy-symbolic", "big_picture.view.cartridge"),
    (COVER, "view-grid-symbolic", "big_picture.view.cover"),
    (LIST, "view-list-symbolic", "big_picture.view.list"),
)
VIEW_KEYS = {view_id: key for view_id, _icon, key in VIEWS}

#: The filter chips' labels.
FACET_KEYS = {
    library_facets.FAVORITES: "big_picture.facet.favorites",
    library_facets.HAS_STATE: "big_picture.facet.has_state",
    library_facets.MISSING_ARTWORK: "big_picture.facet.missing_artwork",
    library_facets.NEVER_PLAYED: "big_picture.facet.never_played",
    library_facets.PLAYING: "big_picture.facet.playing",
    library_facets.HAS_ACHIEVEMENTS: "big_picture.facet.has_achievements",
}


#: The Filter chooser's first row: every facet off.
FILTER_ALL = "all"


class StripTile(Gtk.Button):
    """A console on the strip: its pixel art over its short code."""

    def __init__(self, scope_id, label, art, on_activate):
        super().__init__()
        self.scope_id = scope_id
        self.add_css_class("bp-strip-tile")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        box.add_css_class("bp-strip-content")
        box.set_halign(Gtk.Align.CENTER)
        box.set_valign(Gtk.Align.CENTER)
        art.set_halign(Gtk.Align.CENTER)
        box.append(art)
        self.label = Gtk.Label(label=label)
        self.label.add_css_class("bp-strip-label")
        box.append(self.label)
        self.set_child(box)
        self.connect("clicked", lambda _b: on_activate(self.scope_id))

    def set_current(self, current):
        if current:
            self.add_css_class("bp-current")
        else:
            self.remove_css_class("bp-current")


class GamesPage(BigPage):
    context = "bp-games"

    def __init__(self, shell):
        t = shell.win.t
        super().__init__(shell, t("big_picture.tab.library"), crumbs=[], tag="bp-games")
        self.active_facets = frozenset()
        self._facts = None
        self._facts_scope = None
        self._facts_achievements = None
        self._facet_serial = 0
        self._strip_ids = None
        self._attached = False
        #: Pushed over the Collections tab (a collection's games), not the Library tab.
        self.from_collections = False
        self.strip_tiles = {}

        self.body.set_spacing(0)
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        left.set_hexpand(True)

        # One row over the strip (issue 1527): back (from Collections only),
        # the title and its count, Sort and Filter, the view switch, the tasks.
        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        top.add_css_class("bp-games-header")
        # Up and Down between the bar, the header, the strip and the games
        # are this page's, not the geometry's: Up from a strip tile under
        # the tab bar's middle would land on a tab (issue 1534).
        top.pad_move = self._header_move
        self.header = top
        self.back_button = Gtk.Button(label=t("big_picture.games.back_collections"))
        self.back_button.add_css_class("bp-back-link")
        self.back_button.set_valign(Gtk.Align.CENTER)
        self.back_button.set_visible(False)
        self.back_button.connect("clicked", lambda _b: self.shell.pop())
        top.append(self.back_button)
        self.title_label = Gtk.Label(xalign=0.0)
        self.title_label.add_css_class("bp-title")
        self.title_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.title_label.set_valign(Gtk.Align.CENTER)
        top.append(self.title_label)
        self.count_label = Gtk.Label(xalign=0.0)
        self.count_label.add_css_class("bp-page-subtitle")
        self.count_label.set_valign(Gtk.Align.CENTER)
        top.append(self.count_label)
        self.search_label = Gtk.Label(xalign=0.0)
        self.search_label.add_css_class("bp-pane-meta")
        self.search_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.search_label.set_valign(Gtk.Align.CENTER)
        self.search_label.set_visible(False)
        top.append(self.search_label)
        self.sort_chip = Chip("", on_activate=self.open_sort)
        self.sort_chip.set_valign(Gtk.Align.CENTER)
        top.append(self.sort_chip)
        self.filter_chip = Chip("", on_activate=self.open_filter)
        self.filter_chip.set_valign(Gtk.Align.CENTER)
        top.append(self.filter_chip)
        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        top.append(spacer)
        self.segments = Segments(
            [(view_id, icon, t(key)) for view_id, icon, key in VIEWS], self.set_view
        )
        top.append(self.segments)
        self.banners = TaskBanners(shell, compact=True)
        self.banners.set_valign(Gtk.Align.CENTER)
        top.append(self.banners)
        left.append(top)

        # The console strip, between the triggers' names.
        strip = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        strip.add_css_class("bp-strip")
        strip.pad_move = self._strip_move
        self.strip = strip
        self.prev_glyph = glyph_label()
        strip.append(self.prev_glyph)
        self.strip_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.strip_scroller = bp_scroller(self.strip_box, horizontal=True)
        self.strip_scroller.set_hexpand(True)
        self.strip_scroller.set_valign(Gtk.Align.CENTER)
        strip.append(self.strip_scroller)
        self.next_glyph = glyph_label()
        strip.append(self.next_glyph)
        left.append(strip)

        self._focus_retry = 0
        self.content_host = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.content_host.set_vexpand(True)
        left.append(self.content_host)
        self.body.append(left)
        self.sync_view()
        self.sync_sort()

    # -- the desktop's content, borrowed ------------------------------------
    def attach_content(self):
        """Move the window's page stack under the strip."""
        if self._attached:
            return
        win = self.win
        win.content_toolbar.set_content(None)
        self.content_host.append(win.content_overlay)
        self._attached = True

    def detach_content(self):
        """Give the page stack back to the desktop layout."""
        if not self._attached:
            return
        win = self.win
        self.content_host.remove(win.content_overlay)
        win.content_toolbar.set_content(win.content_overlay)
        self._attached = False
        self.set_facets(frozenset())

    def set_from_collections(self, pushed):
        """Over the Collections tab (a collection's games) or the Library's root."""
        self.from_collections = bool(pushed)
        self.back_button.set_visible(self.from_collections)

    # -- the scope -------------------------------------------------------------------
    def strip_scopes(self):
        """The strip's tiles, in the sidebar's order: All and the consoles."""
        from openemux.ui.bigpicture.shell import scope_kind

        return [scope for scope in self.shell.library_scopes() if scope_kind(scope) in ("all", "console")]

    def sync(self):
        """Rebuild the strip when the scopes changed; mark the current one; recount."""
        win = self.win
        ids = self.strip_scopes()
        if ids != self._strip_ids:
            child = self.strip_box.get_first_child()
            while child is not None:
                following = child.get_next_sibling()
                self.strip_box.remove(child)
                child = following
            self.strip_tiles = {}
            for scope_id in ids:
                tile = StripTile(scope_id, self._strip_label(scope_id), self._strip_art(scope_id),
                                 self.select_scope)
                self.strip_box.append(tile)
                self.strip_tiles[scope_id] = tile
            self._strip_ids = ids
        self._mark_strip(win.current_console)
        self._sync_heading()
        self._facts = None
        self.sync_facets()
        if self.active_facets and self._attached:
            # The grid's predicate holds the facts it was given: a star or a
            # state that changed since must reach the games, not only the counts.
            self.win.apply_library_filters()
        self.sync_search()
        self.sync_sort()
        self.sync_banners()

    def _mark_strip(self, scope):
        for scope_id, tile in self.strip_tiles.items():
            tile.set_current(scope_id == scope)

    def _strip_label(self, scope_id):
        from openemux.ui.bigpicture.shell import scope_kind

        if scope_kind(scope_id) == "all":
            return self.win.t("big_picture.games.all").upper()
        return short_name(scope_id)

    def _strip_art(self, scope_id):
        """The tile's art: the console's pixel art (issue 962), else its glyph."""
        from openemux.ui.bigpicture.shell import scope_kind

        if scope_kind(scope_id) == "all":
            image = Gtk.Image.new_from_icon_name("view-grid-symbolic")
        else:
            textures = console_art_textures(scope_id)
            if textures:
                return PixelIcon(textures)
            image = Gtk.Image.new_from_icon_name(get_icon_name(scope_id))
        image.add_css_class("bp-chip-glyph")
        return image

    def _sync_heading(self):
        from openemux.ui.bigpicture.shell import scope_kind

        win, t = self.win, self.win.t
        scope = win.current_console
        kind = scope_kind(scope)
        if kind == "all":
            title = t("big_picture.shelf.all_games")
        else:
            title = win.sidebar.label_for(scope)
        self.title_label.set_label(title)
        count = self.shell.game_count(scope)
        self.count_label.set_label(
            t("header.subtitle.one_game") if count == 1 else t("header.subtitle.games", count=count)
        )
        self.set_title(title)

    def on_scope_changed(self, scope_id):
        """The window moved to another scope: the strip and the heading follow."""
        self._mark_strip(scope_id)
        tile = self.strip_tiles.get(scope_id)
        if tile is not None:
            GLib.idle_add(once(self._scroll_tile_into_view, tile))
        self._sync_heading()
        self._facts = None
        self.sync_facets()
        self.sync_sort()

    def _scroll_tile_into_view(self, tile):
        adjustment = self.strip_scroller.get_hadjustment()
        allocation = tile.get_allocation()
        if allocation.width <= 0:
            return
        page = adjustment.get_page_size()
        target = allocation.x + allocation.width / 2 - page / 2
        adjustment.set_value(max(0.0, min(target, adjustment.get_upper() - page)))

    def select_scope(self, scope_id):
        win = self.win
        if win.current_console != scope_id:
            win.sidebar.select(scope_id)
        return True

    def step_strip(self, delta):
        """LT and RT: the console before or after the current one, wrapping, the focus kept.

        Off the strip (a collection's games), the first console forward or
        the last one back.
        """
        ids = self.strip_scopes()
        if not ids:
            return False
        win = self.win
        if win.current_console in ids:
            target = ids[(ids.index(win.current_console) + delta) % len(ids)]
        else:
            target = ids[0] if delta > 0 else ids[-1]
        if target == win.current_console:
            return False
        focus = win.get_focus()
        in_grid = focus is not None and focus.is_ancestor(self.content_host)
        self.select_scope(target)
        if in_grid:
            GLib.idle_add(once(self.win.navigation._cmd_focus_grid))
        return True

    def _header_move(self, direction, _focus):
        """Up from the header: the tab bar. Down: the strip."""
        if direction == "up":
            return self.shell.focus_tabs()
        if direction == "down":
            return self.focus_above_grid()
        return False

    def _strip_move(self, direction, _focus):
        """Up from the strip: the Sort chip. Down: the games."""
        if direction == "up":
            return self.sort_chip.grab_focus()
        if direction == "down":
            self._focus_games()
            return True  # no games: the focus stays on the strip
        return False

    #: How often, and how many times, the games are asked again for the focus
    #: while their cards are still being built (issue 1534).
    FOCUS_RETRY_MS = 50
    FOCUS_RETRIES = 20

    def _focus_games(self):
        grid = self.win.pages.grid_for(self.win.current_console)
        if grid is not None and grid.count() > 0:
            self.win.navigation._cmd_focus_grid()
            if not self._games_have_focus():
                self._retry_games_focus()
            return True
        return False

    def _games_have_focus(self):
        focus = self.win.get_focus()
        return focus is not None and focus.is_ancestor(self.content_host)

    def _retry_games_focus(self):
        """Ask the games again until a card takes the focus.

        A virtualized grid has no card to focus until it is laid out, and
        the tab just switched to has not been yet: the grid's one retry
        missed, and the navigation view left the focus on the page's first
        control, the Sort chip. The retries stop as soon as the focus moves
        anywhere else, so they never take it back from the player.
        """
        if self._focus_retry:
            return
        held = self.win.get_focus()
        attempts = [0]

        def retry():
            attempts[0] += 1
            if (self.win.get_focus() is not held or not self.shell.active
                    or self.shell.visible_page() is not self):
                self._focus_retry = 0
                return GLib.SOURCE_REMOVE
            self.win.navigation._cmd_focus_grid()
            if self._games_have_focus() or attempts[0] >= self.FOCUS_RETRIES:
                self._focus_retry = 0
                return GLib.SOURCE_REMOVE
            return GLib.SOURCE_CONTINUE

        self._focus_retry = GLib.timeout_add(self.FOCUS_RETRY_MS, retry)

    def set_glyphs(self, pair):
        """The triggers' names at either end of the strip."""
        from openemux.ui.bigpicture.tab_bar import shoulder_glyphs

        left, right = shoulder_glyphs(pair)
        self.prev_glyph.set_label(left)
        self.next_glyph.set_label(right)

    # -- the filter chips -------------------------------------------------------------
    def _scope_roms(self):
        grid = self.win.pages.grid_for(self.win.current_console)
        if grid is None:
            return []
        return [entry.rom for entry in grid.entries()]

    def _art_kind(self, rom):
        """What "has artwork" means for ``rom``: its frame window's art in the
        cartridge view (a game case's is the cover, issue 1415), else the cover."""
        if self.view_mode() != CARTRIDGE:
            return COVER_ART
        return cartridge_render.window_art_kind(rom["console"])

    def facts(self):
        """What the chips know about the scope's games, read once per scope."""
        win = self.win
        # Achievements turning on or off changes what the chip knows (issue 1026).
        achievements_on = self._has_achievements() is not None
        if (
            self._facts is None
            or self._facts_scope != win.current_console
            or self._facts_achievements != achievements_on
        ):
            favorites = [rom.get("path") for rom in win.playlist_manager.load_favorites_playlist()]
            self._facts = library_facets.RomFacts(
                favorites,
                win.config_manager.get_console_states_dir,
                lambda rom: win._has_local_cover(rom, self._art_kind(rom)),
                win.play_history.last_played,
                has_achievements=self._has_achievements(),
                status=lambda path: win.game_metadata.value(path, "status"),
            )
            self._facts_scope = win.current_console
            self._facts_achievements = achievements_on
        return self._facts

    def _has_achievements(self):
        """The achievements chip's fact (issue 1026), None while they are off."""
        achievements = getattr(self.win, "achievements", None)
        if achievements is None or not achievements.enabled():
            return None
        return achievements.has_achievements

    def shown_facets(self):
        """The facets the Filter chooser offers: achievements only while they are on."""
        shows_achievements = self._has_achievements() is not None
        return [
            facet for facet in library_facets.FACETS
            if facet != library_facets.HAS_ACHIEVEMENTS or shows_achievements
        ]

    def facet_counts(self):
        return library_facets.facet_counts(self._scope_roms(), self.facts())

    def sync_facets(self):
        """The Filter chip's label, for the scope on screen."""
        if self._has_achievements() is None and library_facets.HAS_ACHIEVEMENTS in self.active_facets:
            # A facet the chooser no longer offers must not keep filtering:
            # nobody could turn it off.
            self.set_facets(self.active_facets - {library_facets.HAS_ACHIEVEMENTS})
        self.sync_filter_chip()

    def sync_filter_chip(self):
        t = self.win.t
        active = [facet for facet in library_facets.FACETS if facet in self.active_facets]
        if not active:
            label = t("big_picture.games.filter", name=t("big_picture.games.all"))
        elif len(active) == 1:
            label = t("big_picture.games.filter", name=t(FACET_KEYS[active[0]]))
        else:
            label = t("big_picture.games.filter_count", count=len(active))
        self.filter_chip.set_label(label)
        self.filter_chip.set_on(bool(active))

    def toggle_facet(self, facet):
        self.set_facets(library_facets.toggle(self.active_facets, facet))

    def set_facets(self, active):
        active = library_facets.normalize(active)
        if active == self.active_facets:
            return False
        self.active_facets = active
        self._facet_serial += 1
        self.sync_filter_chip()
        if self._attached:
            self.win.apply_library_filters()
        return True

    def facet_filter(self):
        """``(key, predicate)`` for the grid, or None with no facet on."""
        if not self.active_facets:
            return None
        active = self.active_facets
        facts = self.facts()
        key = (self.win.current_console, active, self._facet_serial, id(facts))
        return (key, lambda rom: library_facets.matches(rom, active, facts))

    def open_filter(self):
        """The Filter chip: every facet with its count, any number of them on; All clears."""
        t = self.win.t
        title = t("big_picture.games.filter_title")
        self.shell.open_chooser(
            title, self._filter_options(), None, self._pick_filter,
            crumbs=[self.title_label.get_label(), title], multi=True, is_on=self._filter_is_on,
        )
        return True

    def _filter_options(self):
        t = self.win.t
        counts = self.facet_counts()
        options = [{"id": FILTER_ALL, "label": t("big_picture.games.all")}]
        for facet in self.shown_facets():
            options.append({
                "id": facet,
                "label": t("big_picture.facet.count", name=t(FACET_KEYS[facet]), count=counts[facet]),
            })
        return options

    def _filter_is_on(self, option_id):
        if option_id == FILTER_ALL:
            return not self.active_facets
        return option_id in self.active_facets

    def _pick_filter(self, option_id):
        if option_id == FILTER_ALL:
            self.set_facets(frozenset())
        else:
            self.toggle_facet(option_id)

    # -- the order ----------------------------------------------------------------------
    def sort_order(self):
        return self.win._sort_order

    def sync_sort(self):
        win = self.win
        self.sort_chip.set_label(
            win.t("big_picture.games.sort", name=win.metadata.sort_label(self.sort_order()))
        )

    def open_sort(self):
        """The Sort chip: the desktop's orders for the page on screen (``_sort_orders_for_scope``)."""
        win = self.win
        title = win.t("big_picture.games.sort_title")
        options = [{"id": order, "label": win.metadata.sort_label(order)} for order in win._sort_orders_for_scope()]
        self.shell.open_chooser(
            title, options, self.sort_order(), self._pick_sort,
            crumbs=[self.title_label.get_label(), title],
        )
        return True

    def _pick_sort(self, order):
        # Through the action, so the desktop's Sort menu checks the same order.
        self.win.activate_action("win.sort-order", GLib.Variant("s", order))
        self.sync_sort()
        self._facts = None
        self.sync_facets()

    # -- search --------------------------------------------------------------------------
    def sync_search(self):
        text = self.win.search_entry.get_text()
        if text:
            self.search_label.set_label(self.win.t("big_picture.games.searching", query=text))
        self.search_label.set_visible(bool(text))

    # -- the view ------------------------------------------------------------------------
    def view_mode(self):
        return self.win.config_manager.get_big_picture_settings()["view_mode"]

    def sync_view(self):
        self.segments.set_current(self.view_mode())

    def set_view(self, mode):
        """The switch: Big Picture's own view, the desktop's left as it was."""
        if mode == self.view_mode():
            return False
        self.win.config_manager.set_big_picture_view_mode(mode)
        self.sync_view()
        self._facts = None
        self.win._reload_current_page()
        self.sync_facets()
        return True

    # -- a game's details ------------------------------------------------------------
    def open_options(self, rom):
        """Y on a game: Android's options sheet, run by the details page's detail.

        The page is not pushed: the sheet opens over the games, and what an
        option opens next (a chooser, the rename dialog) opens over it too.
        """
        detail = self.shell.details_page().detail
        detail.load(rom)
        detail.open_options()
        return True

    def return_to(self, path):
        """The details page closed on ``path``: the grid's focus goes back to it.

        LB and RB may have walked the page to another game than the one A
        opened; the grid remembers that one, so B lands on the game last on
        screen and the grid's own ``focus_restore`` does the rest.
        """
        grid = self.win._visible_grid()
        return grid is not None and grid.remember_path(path)

    # -- the shell's view of it -----------------------------------------------------------
    def sync_banners(self):
        self.banners.sync()

    def focus_above_grid(self):
        """Up from the games' top row: the strip's current tile, the nearest control above.

        A grid view keeps the focus on its own top row, so without this the
        strip and the header above the games were out of the D-pad's reach
        (issue 957, QA round 1). Up from the strip reaches the header, and Up
        from the header the tab bar.
        """
        tile = self.strip_tiles.get(self.win.current_console)
        if tile is None:
            tile = next(iter(self.strip_tiles.values()), None)
        if tile is not None:
            return tile.grab_focus()
        return self.sort_chip.grab_focus()

    def focus_header(self):
        """Menu (Start) on the games: the Sort chip, Filter beside it."""
        return self.sort_chip.grab_focus()

    def focus_default(self):
        if self._focus_games():
            return True
        tile = self.strip_tiles.get(self.win.current_console)
        if tile is not None:
            return tile.grab_focus()
        return self.sort_chip.grab_focus()

    def _back_hint(self, t):
        return t("big_picture.hints.collections" if self.from_collections else "big_picture.hints.home")

    def hints(self, g, t):
        return [
            (g["confirm"], t("big_picture.hints.open")),
            (g["back"], self._back_hint(t)),
            (g["triggers"], t("big_picture.hints.console")),
            (g["consoles"], t("big_picture.hints.tabs")),
            (g["search"], t("hints.search")),
        ]

    def grid_hints(self, g, t):
        """The grid's: Details, Favorite, Options, Console, Sort / filter, Select, Back.

        The keyboard has no key standing in for Menu's Sort / filter (its
        Menu key is multi-select, with no hold on Enter): Up reaches the chips.
        """
        pairs = [
            (g["confirm"], t("big_picture.hints.details")),
            (g["context"], t("hints.favorite")),
            (g["favorite"], t("big_picture.hints.options")),
            (g["triggers"], t("big_picture.hints.console")),
            (g["sort"], t("big_picture.hints.sort_filter")),
            (g["select"], t("big_picture.hints.select")),
            (g["back"], self._back_hint(t)),
        ]
        return [pair for pair in pairs if pair[0]]


__all__ = ["GamesPage", "StripTile", "VIEWS", "FACET_KEYS", "FILTER_ALL", "ALL_CONSOLES_ID", "FAVORITES_ID"]
