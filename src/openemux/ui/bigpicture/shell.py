"""The Big Picture shell: the tab bar, the pages, the hint bar, the way in and out.

One widget the window swaps in for its desktop layout while the mode is on.
The tab bar runs across the top (issue 1534, direction B of issue 1528):
Home, Library, Collections, Import, Settings, which LB and RB walk, with
Search and "Back to desktop" at its right. Under it a navigation stack whose
root is the tab's first page -- Home, the games, the collections, Import,
Settings -- with the recent list, a collection's games, a game's details,
the choosers and the keyboard pushed over it. The hint bar runs under the
pages; the search keyboard slides up over them.

The desktop layout is never torn down: the window's page stack is borrowed
by the games page for the duration and handed back on the way out, so
leaving the mode lands on exactly the desktop that was there.
"""

import logging
import os
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from openemux.core.custom_themes import KEYS_BY_NAME
from openemux.core.theme import THEME_DARK, THEME_LIGHT
from openemux.ui import theming
from openemux.ui.bigpicture import theme
from openemux.ui.bigpicture.osk import MODE_SEARCH, OnScreenKeyboard
from openemux.ui.bigpicture.tab_bar import (
    DESKTOP,
    TAB_COLLECTIONS,
    TAB_HOME,
    TAB_IDS,
    TAB_IMPORT,
    TAB_LIBRARY,
    TAB_SETTINGS,
    TabBar,
)
from openemux.ui.bigpicture.widgets import HintBar, once, reveal_whole
from openemux.ui.scopes import ALL_CONSOLES_ID, FAVORITES_ID, HIDDEN_ID, RECENT_ID, TROPHIES_ID, collection_slug, is_collection_scope, is_games_scope

logger = logging.getLogger(__name__)

#: Navigation contexts the shell reports to the navigator, by where the
#: focus is. The grid and the dialogs are the navigator's own contexts.
CTX_HOME = "bp-home"
CTX_GAMES = "bp-games"
CTX_PANE = "bp-pane"
CTX_TABS = "bp-tabs"
CTX_OSK = "bp-osk"
CTX_PAGE = "bp-page"


def scope_kind(scope_id):
    """What a library scope is: all, favorites, recent, hidden, trophies, a playlist, a console.

    A smart playlist (issue 1170) is a "collection" here too: everything a
    playlist card does, it does.
    """
    if scope_id == ALL_CONSOLES_ID:
        return "all"
    if scope_id == FAVORITES_ID:
        return "favorites"
    if scope_id == RECENT_ID:
        return "recent"
    if scope_id == HIDDEN_ID:
        return "hidden"
    if scope_id == TROPHIES_ID:
        return "trophies"
    if is_collection_scope(scope_id):
        return "collection"
    return "console"


def is_library_scope(scope_id):
    """Whether a scope belongs on the Library's strip: All games or a console."""
    return scope_id is not None and scope_kind(scope_id) in ("all", "console")


CLOCK_SCHEMA = "org.gnome.desktop.interface"
CLOCK_KEY = "clock-format"
#: Cinnamon keeps its own switch (Linux Mint): a boolean, true for 24 hours.
CINNAMON_CLOCK_SCHEMA = "org.cinnamon.desktop.interface"
CINNAMON_CLOCK_KEY = "clock-use-24h"


def clock_settings(desktop=None):
    """The desktop's clock setting as ``(Gio.Settings, key)``, or None for 24 h.

    Cinnamon's own key comes first on a Cinnamon session (GNOME's stays at
    its default there); everywhere else, GNOME's ``clock-format``. Built
    once per shell: a ``Gio.Settings`` follows the desktop on its own, so
    reading it at every tick sees a change within the next one.
    """
    if desktop is None:
        desktop = os.environ.get("XDG_CURRENT_DESKTOP", "")
    candidates = [(CLOCK_SCHEMA, CLOCK_KEY)]
    if "cinnamon" in desktop.lower():
        candidates.insert(0, (CINNAMON_CLOCK_SCHEMA, CINNAMON_CLOCK_KEY))
    source = Gio.SettingsSchemaSource.get_default()
    if source is None:
        return None
    for schema_id, key in candidates:
        schema = source.lookup(schema_id, True)
        if schema is not None and schema.has_key(key):
            return Gio.Settings.new(schema_id), key
    return None


def twelve_hour_clock(found):
    """Whether the desktop shows a 12-hour clock. Nothing found: 24 h."""
    if found is None:
        return False
    settings, key = found
    if key == CINNAMON_CLOCK_KEY:
        return not settings.get_boolean(key)
    return settings.get_string(key) == "12h"


def clock_text(now, twelve_hour):
    """``14:05``, or ``2:05 PM`` on a 12-hour desktop."""
    if twelve_hour:
        return now.format("%l:%M %p").strip()
    return now.format("%H:%M")


class BigPictureShell(Gtk.Box):
    def __init__(self, win):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.win = win
        self.t = win.t
        self.add_css_class("bp-shell")
        self.set_vexpand(True)
        self._provider = None
        self._clock_source = 0
        self._scale = None
        self._sheet_key = None
        self._active = False
        self._pushed = set()
        self._color_scheme = None
        self.tab = TAB_HOME
        #: The scope the Library tab last showed, for the next time it opens.
        self._library_scope = None
        # A theme picked or edited while Big Picture is open shows at once.
        theming.add_listener(self._on_theme_painted)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        content.add_css_class("bp-content")
        content.set_hexpand(True)
        content.set_vexpand(True)
        self.tab_bar = TabBar(self.t, self.switch_tab, self.open_search, lambda: self.win.toggle_big_picture())
        # The bar's hints say what A does on the round buttons, so moving onto
        # or off one redraws them (issue 978).
        for button in (self.tab_bar.desktop_button, self.tab_bar.search_button):
            button.connect("notify::has-focus", lambda *_a: self.win.navigation.refresh_hints(force=True))
        self.tab_bar.on_down = self.focus_page
        content.append(self.tab_bar)
        self.nav = Adw.NavigationView()
        self.nav.set_vexpand(True)
        self.nav.connect("popped", self._on_popped)
        # The slide between pages follows the desktop's animation setting,
        # as the card transitions do (issue 915).
        settings = Gtk.Settings.get_default()
        if settings is not None:
            settings.connect("notify::gtk-enable-animations", self._sync_animations)
        self._sync_animations()

        # The search keyboard, over whichever page is showing.
        self.overlay = Gtk.Overlay()
        self.overlay.set_vexpand(True)
        self.overlay.set_child(self.nav)
        self.osk_revealer = Gtk.Revealer()
        self.osk_revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_UP)
        self.osk_revealer.set_valign(Gtk.Align.END)
        self.osk_revealer.set_reveal_child(False)
        self.osk = OnScreenKeyboard(
            self.t, MODE_SEARCH, on_change=self._on_search_typed, on_done=self._on_search_done
        )
        sheet = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        sheet.add_css_class("bp-sheet")
        sheet.append(self.osk)
        typing = Gtk.EventControllerKey()
        typing.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        typing.connect("key-pressed", self._on_sheet_key)
        sheet.add_controller(typing)
        self.osk_revealer.set_child(sheet)
        self.overlay.add_overlay(self.osk_revealer)
        content.append(self.overlay)
        self.hint_bar = HintBar()
        self._clock_settings = clock_settings()
        self.sync_clock()
        content.append(self.hint_bar)
        self.append(content)

        from openemux.ui.bigpicture.games import GamesPage
        from openemux.ui.bigpicture.home import HomePage
        from openemux.ui.bigpicture.splash import LaunchSplash

        self.home = HomePage(self)
        self.library = GamesPage(self)
        #: The launch splash; the window puts it in its mode stack.
        self.splash = LaunchSplash(self)
        self.nav.add(self.home)
        self._watch_page(self.home)
        self._watch_page(self.library)
        self._roots = {TAB_HOME: self.home, TAB_LIBRARY: self.library}
        self._details = None
        self._settings = None
        self._import = None
        self._collections = None
        self._recent = None
        self._statistics = None
        self._covers = None
        self._chooser = None
        self._text_entry = None
        self._browser = None

        banner = win.banner
        banner.connect("notify::title", lambda *_: self.sync_status())
        banner.connect("notify::revealed", lambda *_: self.sync_status())
        win.connect("notify::default-height", lambda *_: self.apply_scale())
        win.connect("notify::fullscreened", lambda *_: GLib.idle_add(self._apply_scale_idle))
        win.connect("notify::focus-widget", self._on_focus_moved)

    def _sync_animations(self, *_args):
        settings = Gtk.Settings.get_default()
        animate = bool(settings.get_property("gtk-enable-animations")) if settings is not None else True
        self.nav.set_animate_transitions(animate)

    def _on_focus_moved(self, win, _pspec):
        """After the scroller followed the focus, show the lifted item whole too."""
        widget = win.get_focus()
        if self._active and widget is not None:
            GLib.idle_add(once(self._reveal_focus, widget))

    def _reveal_focus(self, widget):
        if self._active and self.win.get_focus() is widget:
            reveal_whole(widget, theme.px("focus_room", self._scale or self.scale()))

    # -- in and out --------------------------------------------------------------
    @property
    def active(self):
        return self._active

    def enter(self):
        """The mode just turned on: dark, sized up, the games borrowed, Home."""
        self._active = True
        self._force_dark(True)
        self.apply_scale()
        self.library.attach_content()
        self.library.sync()
        self.sync_status()
        self._start_clock()
        self.switch_tab(TAB_HOME, focus=False)
        GLib.idle_add(self._focus_visible)

    def leave(self):
        """The mode is ending: give the pages back, the theme back, stop the clock."""
        self._active = False
        self._stop_clock()
        self.splash.close()
        self.hide_search()
        self.switch_tab(TAB_HOME, focus=False)
        self._library_scope = None
        self.library.detach_content()
        self.hint_bar.set_hints([])
        self._force_dark(False)

    def adopt_color_scheme(self):
        """The desktop theme just changed from inside Big Picture.

        The new scheme is the one to give back on the way out, and Big
        Picture stays dark meanwhile.
        """
        self._color_scheme = None
        self._force_dark(True)

    def _force_dark(self, on):
        """Big Picture is always dark, as Android's gamepad layout is (issue 957).

        The desktop's own choice is put back on the way out.
        """
        style = Adw.StyleManager.get_default()
        if on:
            if self._color_scheme is None:
                self._color_scheme = style.get_color_scheme()
            # The desktop's custom stylesheet is off while Big Picture paints
            # itself -- from the same theme (issue 1012), in its base.
            theming.set_suspended(True)
            paint = theming.current_paint()
            # Built-in Light or Dark with a wallpaper (issue 1235) is still
            # the built-in: Big Picture keeps its own dark look for it.
            base = None if paint.stock else paint.base
            style.set_color_scheme(
                Adw.ColorScheme.FORCE_LIGHT if base == THEME_LIGHT else Adw.ColorScheme.FORCE_DARK
            )
        elif self._color_scheme is not None:
            style.set_color_scheme(self._color_scheme)
            self._color_scheme = None
            theming.set_suspended(False)

    # -- scale --------------------------------------------------------------------
    def scale(self):
        height = self.win.get_height() or 0
        if height <= 0:
            surface = self.win.get_surface()
            monitor = self.win.get_display().get_monitor_at_surface(surface) if surface else None
            if monitor is not None:
                height = monitor.get_geometry().height
        text_size = self.win.config_manager.get_big_picture_settings()["text_size"]
        scale = theme.scale_for(height, text_size)
        paint = theming.current_paint()
        if paint.base is None or paint.stock:
            return scale
        # A custom theme's text size only ever makes Big Picture bigger.
        factor = theme.font_scale_factor(paint.effective("font_scale"))
        return round(min(theme.MAX_SCALE, scale * factor), 3)

    def theme_args(self):
        """Big Picture's palette, font and background from the theme on screen.

        Empty under System, Light and Dark: Big Picture stays as it was,
        but for the person's wallpaper over one of them (issue 1235).
        """
        paint = theming.current_paint()
        if paint.base is None:
            return {}
        if paint.stock:
            # A built-in theme with a wallpaper: only the picture follows,
            # and only over Dark. Big Picture is always dark for a built-in,
            # and Light's picture is faded toward a near-white surface for
            # dark text: under Big Picture's light text it would not read.
            if paint.base != THEME_DARK:
                return {}
            background = self._background_args(paint)
            return {"background": background} if background is not None else {}
        values = {key: paint.effective(key) for key in KEYS_BY_NAME}
        args = {
            "palette": theme.palette_for(values, paint.base),
            "font_family": values["font_family"] or None,
        }
        if "console_list_bg" in paint.values:
            args["console_list"] = paint.values["console_list_bg"]
        background = self._background_args(paint)
        if background is not None:
            args["background"] = background
        return args

    @staticmethod
    def _background_args(paint):
        library = paint.backgrounds.get("library")
        # A cache file pruned since it was painted is left out, not shown broken.
        if library is not None and Path(library["path"]).is_file():
            return {"uri": library["uri"], "fit": library["fit"]}
        return None

    def _on_theme_painted(self):
        if self._active:
            self.apply_scale()

    def apply_scale(self):
        """Regenerate the stylesheet for the window's height, text size and theme."""
        scale = self.scale()
        args = self.theme_args()
        key = (scale, repr(sorted(args.items(), key=lambda item: item[0])))
        if key == self._sheet_key:
            return scale
        self._sheet_key = key
        self._scale = scale
        display = Gdk.Display.get_default()
        provider = Gtk.CssProvider()
        provider.load_from_string(theme.stylesheet(scale, **args))
        if self._provider is not None and display is not None:
            Gtk.StyleContext.remove_provider_for_display(display, self._provider)
        if display is not None:
            Gtk.StyleContext.add_provider_for_display(
                display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1
            )
        self._provider = provider
        logger.info("big picture scale: %.3f", scale)
        return scale

    def _apply_scale_idle(self):
        self.apply_scale()
        return GLib.SOURCE_REMOVE

    def release(self):
        """Drop the stylesheet from the display (the window is going away)."""
        display = Gdk.Display.get_default()
        if self._provider is not None and display is not None:
            Gtk.StyleContext.remove_provider_for_display(display, self._provider)
        self._provider = None
        self._scale = None
        self._sheet_key = None
        self._stop_clock()
        theming.remove_listener(self._on_theme_painted)

    # -- the clock -------------------------------------------------------------------
    def sync_clock(self):
        """The time at the right of the hint bar (issue 977), as the desktop shows it."""
        self.hint_bar.clock.set_label(clock_text(GLib.DateTime.new_now_local(), twelve_hour_clock(self._clock_settings)))

    def sync_status(self):
        """The clock, and the task banners the library pages show (issue 957)."""
        self.sync_clock()
        for page in (self.home, self.library):
            page.sync_banners()
        self.sync_glyphs()

    def sync_glyphs(self):
        """The shoulders' and triggers' names on the bar and the strip, for the pad in hand."""
        navigation = getattr(self.win, "navigation", None)
        if navigation is None:
            return
        glyphs = navigation.bar_glyphs()
        self.tab_bar.set_glyphs(glyphs["consoles"])
        self.library.set_glyphs(glyphs["triggers"])

    def _start_clock(self):
        if not self._clock_source:
            self._clock_source = GLib.timeout_add_seconds(30, self._on_clock)

    def _stop_clock(self):
        if self._clock_source:
            GLib.source_remove(self._clock_source)
            self._clock_source = 0

    def _on_clock(self):
        self.sync_status()
        return GLib.SOURCE_CONTINUE

    # -- the library ----------------------------------------------------------------
    def library_scopes(self):
        """The game scopes the sidebar lists, in its order."""
        ids = []
        row = self.win.console_list.get_first_child()
        while row is not None:
            scope_id = getattr(row, "id", None)
            # The capture pages are the desktop's (issue 1133) and Statistics
            # opens from Recent (issue 1458): Home and Collections are games only.
            if scope_id is not None and is_games_scope(scope_id):
                ids.append(scope_id)
            row = row.get_next_sibling()
        return ids

    def game_count(self, scope_id):
        """How many games a scope lists; the hidden ones count on their own
        page only (issue 1459)."""
        win = self.win
        hidden = win.hidden_games
        kind = scope_kind(scope_id)
        if kind == "console":
            roms = win._initial_roms.get(scope_id)
            if roms is None:
                roms = win.playlist_manager.load_playlist(scope_id)
            return len(hidden.listed(roms))
        if kind == "hidden":
            return len(hidden.entries())
        if kind == "trophies":
            return len(win.trophy_case.entries())
        if kind == "all":
            return sum(self.game_count(console) for console in win.visible_consoles)
        if kind == "recent":
            return len(win.pages.recent_entries())
        if kind == "favorites":
            return len(hidden.listed(win.playlist_manager.load_favorites_playlist()))
        return len(hidden.listed_paths(win.collection_manager.paths(collection_slug(scope_id))))

    def on_library_changed(self):
        """The window rebuilt its library: Home, the strip and the recent list follow."""
        if not self._active:
            return
        self.library.sync()
        self.home.refresh()
        if self._collections is not None:
            self._collections.refresh()
        if self._recent is not None:
            self._recent.refresh()
        if self._statistics is not None:
            self._statistics.refresh()
        # A game that just ended has new states and a new "played" line.
        if self._details is not None:
            self._details.detail.refresh()

    def on_scope_changed(self, scope_id):
        """The window moved to another page (the sidebar, a shoulder)."""
        if self._active:
            self.library.on_scope_changed(scope_id)

    def open_library(self, scope_id=None):
        """A console card: the Library tab on ``scope_id`` (or on the scope it last showed)."""
        return self.switch_tab(TAB_LIBRARY, scope=scope_id)

    def open_collection(self, scope_id):
        """A Collections card: its games, pushed over Collections with a way back."""
        win = self.win
        if win.current_console != scope_id:
            win.sidebar.select(scope_id)
        self.library.set_from_collections(True)
        self.library.sync()
        self.push(self.library)
        return True

    def facet_filter(self):
        """The games page's filter chips, as the window's grid filter wants them."""
        if not self._active:
            return None
        return self.library.facet_filter()

    def show_game(self, rom):
        """A game activated in the grid: its details page (issue 975)."""
        logger.info("big picture: show %s", rom.get("name", ""))
        return self.open_details(rom)

    def forget_games(self, paths):
        """Games just removed: the details page showing one of them closes."""
        if self._details is not None and (self._details.rom or {}).get("path") in paths:
            if self.visible_page() is self._details:
                # Nothing to come back to: the grid keeps its own memory.
                self._details.detail.rom = None
                self.pop()

    # -- tabs ----------------------------------------------------------------------------
    def _root_for(self, tab):
        if tab not in self._roots:
            if tab == TAB_COLLECTIONS:
                from openemux.ui.bigpicture.collections_page import CollectionsPage

                self._collections = CollectionsPage(self)
                self._roots[tab] = self._collections
            elif tab == TAB_IMPORT:
                from openemux.ui.bigpicture.import_page import ImportPage

                self._import = ImportPage(self)
                self._roots[tab] = self._import
            else:
                from openemux.ui.bigpicture.settings import SettingsPage

                self._settings = SettingsPage(self)
                self._roots[tab] = self._settings
            self._watch_page(self._roots[tab])
            self.nav.add(self._roots[tab])
        return self._roots[tab]

    def collections_page(self):
        """The Collections tab's page, built the first time it is asked for."""
        return self._root_for(TAB_COLLECTIONS)

    def switch_tab(self, tab, focus=True, scope=None):
        """Show a tab's first page; the pages pushed over the last one go.

        ``scope`` is the Library's console to open on, instead of the one
        it last showed.
        """
        if tab not in TAB_IDS:
            return False
        win = self.win
        # A tab opens on its first item, not where Home was left.
        self.home.forget_focus()
        if self.tab == TAB_LIBRARY and self.is_root() and self._active:
            self._library_scope = win.current_console
        if scope is not None:
            self._library_scope = scope
        root = self._root_for(tab)
        self.tab = tab
        self.tab_bar.mark(tab)
        self.hide_search()
        if root is self.library:
            # The Library opens on the scope it last showed in Big Picture
            # (All games the first time), as a root: no way back to anything.
            scope = self._library_scope if is_library_scope(self._library_scope) else ALL_CONSOLES_ID
            self._library_scope = scope
            self.library.set_from_collections(False)
            if win.current_console != scope:
                win.sidebar.select(scope)
            self.library.sync()
        refresh = getattr(root, "refresh", None)
        if refresh is not None:
            refresh()
        if self.nav.get_navigation_stack().get_n_items() != 1 or self.visible_page() is not root:
            self.nav.replace([root])
        self._pushed.clear()
        if focus:
            GLib.idle_add(self._focus_visible)
        return True

    def step_tab(self, delta):
        """LB and RB: the tab before or after the one on screen."""
        return self.switch_tab(self.tab_bar.neighbour(delta))

    def is_root(self, page=None):
        page = page or self.visible_page()
        return page is not None and page is self._roots.get(self.tab)

    # -- the stack ---------------------------------------------------------------------
    def visible_page(self):
        return self.nav.get_visible_page()

    def push(self, page):
        if self.visible_page() is page:
            GLib.idle_add(self._focus_visible)
            return
        if self.visible_page() is self.home:
            self.home.remember_focus()
        self._watch_page(page)
        if page in self._pushed or self.is_root(page):
            self.nav.pop_to_page(page)
        else:
            self._pushed.add(page)
            self.nav.push(page)
        GLib.idle_add(self._focus_visible)

    def _watch_page(self, page):
        """Land the focus again once a page's transition ends.

        The navigation view moves the focus to the page's first focusable
        when the slide is over, after the idle that put it where the page
        wanted. The page's own ``on_shown`` is the last word.
        """
        if getattr(page, "_bp_watched", False):
            return
        page._bp_watched = True
        page.connect("shown", self._on_page_shown)

    def _on_page_shown(self, page):
        if self._active and self.visible_page() is page:
            if self.search_open:
                # Search opened on the way here (View on the Shelf): the
                # keyboard keeps the focus, or the page's own default takes
                # it back from under the keyboard (issue 957, QA round 1).
                self.osk.focus_first_key()
            else:
                page.on_shown()
            self.win.navigation.refresh_hints(force=True)

    def pop(self):
        if self.is_root():
            return False
        return bool(self.nav.pop())

    def _on_popped(self, _nav, page):
        self._pushed.discard(page)
        if page is self._details and self.visible_page() is self.library and page.rom is not None:
            # Back on the games: the focus goes to the game the page showed
            # (none when the game was removed: forget_games let it go).
            self.library.return_to(page.rom.get("path"))
        if page is self.library and self.visible_page() is not self.library:
            self.library.set_from_collections(False)
        if self.visible_page() is self.home:
            self.home.refresh()
        GLib.idle_add(self._focus_visible)

    def _focus_visible(self):
        page = self.visible_page()
        if self.search_open:
            self.osk.focus_first_key()
        elif page is not None and self._active:
            # Mid-transition a page cannot take the focus yet: the page's
            # ``shown`` (_on_page_shown) is the last word, so a miss here is
            # not retried -- a timed retry stole the focus from the user.
            page.focus_default()
        self.win.navigation.refresh_hints(force=True)
        return GLib.SOURCE_REMOVE

    def go_home(self):
        self.switch_tab(TAB_HOME)

    def focus_tabs(self):
        """Up from a page's top row: the tab on screen, in the bar."""
        return self.tab_bar.focus_current()

    def focus_page(self):
        """Down from the bar: the page's own first place."""
        page = self.visible_page()
        return page.focus_default() if page is not None else False

    def in_tab_bar(self, widget):
        return widget is not None and (widget is self.tab_bar or widget.is_ancestor(self.tab_bar))

    def handle_back(self):
        """B, or Escape: the splash, the keyboard, the page's own back, the page, Home."""
        if self.splash.shown:
            self.splash.close()
            return True
        if self.search_open:
            self.hide_search()
            return True
        page = self.visible_page()
        back = getattr(page, "handle_back", None)
        if back is not None and back():
            return True
        if self.pop():
            return True
        if self.tab != TAB_HOME:
            # B on another tab's first page goes Home; on Home it does nothing.
            return self.switch_tab(TAB_HOME)
        return False

    def step_console(self, delta):
        """LB and RB: the page's own sections, else the tabs.

        A game's details page walks the games beside it
        (``step_section(delta)``); everywhere else they walk the tabs, the
        bar's round buttons never among them.
        """
        page = self.visible_page()
        step = getattr(page, "step_section", None)
        if step is not None:
            return bool(step(delta))
        return self.step_tab(delta)

    def step_strip(self, delta):
        """LT and RT (Page Up and Page Down): the Library's console strip."""
        page = self.visible_page()
        step = getattr(page, "step_strip", None)
        if step is not None:
            return bool(step(delta))
        return False

    # -- search ------------------------------------------------------------------------
    @property
    def search_open(self):
        return self.osk_revealer.get_reveal_child()

    def open_search(self):
        """View (or Ctrl+F), or the bar's Search: the keyboard, over the games.

        From anywhere but a games page, "Search all consoles": the Library
        opens on All games, and the keyboard over it.
        """
        win = self.win
        if not win.search_entry.get_sensitive():
            return False
        if self.search_open:
            self.hide_search()
            return False
        if self.visible_page() is not self.library:
            self.open_library(ALL_CONSOLES_ID)
            GLib.idle_add(once(self.show_search))
            return True
        return self.show_search()

    def show_search(self):
        win = self.win
        if not win.search_button.get_active():
            win.search_button.set_active(True)
        self.osk.set_text(win.search_entry.get_text())
        self.osk_revealer.set_reveal_child(True)
        GLib.idle_add(once(self.osk.focus_first_key))
        self.win.navigation.refresh_hints(force=True)
        return True

    def hide_search(self):
        if not self.search_open:
            return
        self.osk_revealer.set_reveal_child(False)
        win = self.win
        if not win.search_entry.get_text():
            win.search_button.set_active(False)
        GLib.idle_add(once(self._focus_visible))

    def _on_search_typed(self, text):
        win = self.win
        if not win.search_button.get_active():
            win.search_button.set_active(True)
        win.search_entry.set_text(text)
        self.library.sync_search()

    def _on_search_done(self, _text):
        self.hide_search()

    def _on_sheet_key(self, _controller, keyval, _keycode, state):
        """A real keyboard types into the search too, while the keyboard shows."""
        if state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK):
            return False
        if keyval == Gdk.KEY_BackSpace:
            self.osk.backspace()
            return True
        code = Gdk.keyval_to_unicode(keyval)
        char = chr(code) if code else ""
        if not char.isprintable() or not char:
            return False
        self.osk.type_char(char.upper())
        return True

    # -- contexts and hints -----------------------------------------------------------------
    def context_for(self, focus):
        """Where the focus is, for the navigator: the keyboard, the tab bar, the page."""
        if self.splash.shown:
            return CTX_PAGE
        if focus is not None:
            if focus.is_ancestor(self.osk):
                return CTX_OSK
            if self.in_tab_bar(focus):
                return CTX_TABS
        return getattr(self.visible_page(), "context", CTX_PAGE)

    def set_hints(self, pairs):
        glyphs = self.win.navigation.glyphs()
        self.hint_bar.set_hints(pairs, confirm_glyph=glyphs.get("confirm"))
        # The pause window covers this bar: its sheet shows the same hints (issue 1536).
        pause = getattr(self.win, "pause_menu", None)
        if pause is not None and getattr(self.win, "pause_menu_open", False):
            pause.set_hints(pairs, confirm_glyph=glyphs.get("confirm"))

    def hints_for(self, context, glyphs):
        """The hint pairs for a shell context, by the page that owns it."""
        t = self.t
        if self.splash.shown:
            return self.splash.hints(glyphs, t)
        if context == CTX_OSK:
            return [
                (glyphs["confirm"], t("big_picture.hints.type")),
                (glyphs["context"], t("big_picture.hints.backspace")),
                (glyphs["favorite"], t("big_picture.hints.space")),
                (glyphs["start"], t("big_picture.hints.done")),
                (glyphs["back"], t("big_picture.hints.close_search")),
            ]
        if context == CTX_TABS:
            # The window's focus, not has_focus(): that one also needs the
            # window to be the active one, and the bar is redrawn when it is not.
            focus = self.win.get_focus()
            if focus is self.tab_bar.desktop_button:
                label = t(DESKTOP[1])
            elif focus is self.tab_bar.search_button:
                label = t("hints.search")
            else:
                label = t("big_picture.hints.open")
            return [
                (glyphs["confirm"], label),
                (glyphs["consoles"], t("big_picture.hints.tabs")),
                (glyphs["back"], t("big_picture.hints.home")),
            ]
        page = self.visible_page()
        if page is not None:
            return page.hints(glyphs, t)
        return []

    # -- the pages ------------------------------------------------------------------------
    def refresh_starting_points(self, _rom=None):
        """A starting point was made, renamed or deleted (issue 1215)."""
        if self._details is not None and self._details.detail.rom is not None:
            self._details.detail.build_starting_points()

    def cores_changed(self):
        """The core catalog was rescanned: rows naming a core read it again (issue 1405)."""
        if self._settings is not None:
            self._settings.cores_changed()
        if self._details is not None and self._details.detail.rom is not None:
            self._details.detail.sync_core_row()

    def refresh_save_history(self, _rom=None):
        """A save history copy was taken or restored (issue 1168)."""
        if self._details is not None:
            self._details.detail.sync_save_history()

    def details_page(self):
        """The one details page, made the first time a game needs it."""
        from openemux.ui.bigpicture.details import GameDetailsPage

        if self._details is None:
            self._details = GameDetailsPage(self)
        return self._details

    def open_details(self, rom):
        from openemux.ui.bigpicture.details import snapshot_of

        page = self.details_page()
        if page not in self._pushed:
            # The card stands over a still of the page it opens from (issue
            # 1535). Already in the stack (LB/RB, or reopened from a chooser
            # over it), it keeps the still it has: what shows now is popped.
            page.set_backdrop(snapshot_of(self.visible_page()))
        page.load(rom)
        self.push(page)
        return page

    def open_settings(self, section=None, console=None):
        settings = self._root_for(TAB_SETTINGS)
        self.switch_tab(TAB_SETTINGS, focus=section is None)
        if section is not None:
            settings.show_section(section, console=console)
        return settings

    def open_import(self):
        self.switch_tab(TAB_IMPORT)
        return self._root_for(TAB_IMPORT)

    def recent_page(self):
        """The recent list, made the first time "See all" needs it."""
        from openemux.ui.bigpicture.recent import RecentPage

        if self._recent is None:
            self._recent = RecentPage(self)
        return self._recent

    def open_recent(self):
        """Home's "See all": every game played, pushed over Home."""
        if self.tab != TAB_HOME or not self.is_root():
            self.switch_tab(TAB_HOME, focus=False)
        page = self.recent_page()
        page.refresh()
        self.push(page)
        return page

    def open_statistics(self):
        """Play time by week, month and year (issue 1458), over the recent list."""
        from openemux.ui.bigpicture.statistics import StatisticsPage

        if self._statistics is None:
            self._statistics = StatisticsPage(self)
        self._statistics.refresh()
        self.push(self._statistics)
        return self._statistics

    def open_covers(self):
        from openemux.ui.bigpicture.tasks import CoversPage

        if self._covers is None:
            self._covers = CoversPage(self)
        self._covers.refresh()
        self.push(self._covers)
        return self._covers

    def open_browser(self, mode, on_pick, pick_label=None, folder=None):
        """The pad file browser: ``mode`` is "files" or "folder". It starts in
        ``folder``, or in the ROM folder."""
        from openemux.ui.bigpicture.file_browser import FileBrowserPage

        if self._browser is None:
            self._browser = FileBrowserPage(self)
        self._browser.open(mode, on_pick, folder=folder, pick_label=pick_label)
        self.push(self._browser)
        return self._browser

    def run_task_action(self):
        """A task banner's A: stop what runs (the quick menu's Stop, moved here)."""
        task = self.win.tasks.current_task()
        if task is None:
            return False
        self.confirm(
            task.get("label") or "",
            None,
            self.t("big_picture.banner.stop"),
            lambda: self.win.tasks.cancel(task["id"]),
        )
        return True

    # -- the pieces every page borrows ---------------------------------------
    def open_chooser(self, title, options, current, on_pick, crumbs=None, lead=None, back=None,
                     multi=False, is_on=None):
        """A full-page list to pick one option from.

        ``options`` are ``{"id", "label", "subtitle"?}`` dicts; A on one
        calls ``on_pick(id)`` and pops the page, B keeps ``current``. With
        ``back``, a back link so labelled does what B does. With ``multi``,
        A toggles the option and the page stays, ``is_on(id)`` marking each.
        """
        from openemux.ui.bigpicture.chooser import ChooserPage

        if self._chooser is None:
            self._chooser = ChooserPage(self)
        self._chooser.open(title, options, current, on_pick, crumbs=crumbs, lead=lead, back=back,
                           multi=multi, is_on=is_on)
        self.push(self._chooser)
        return self._chooser

    def open_text_entry(self, title, initial, on_done, subtitle=None, password=False,
                        max_length=64, crumbs=None):
        """The on-screen keyboard over a settings value; Done hands it to ``on_done``."""
        from openemux.ui.bigpicture.chooser import TextEntryPage

        if self._text_entry is None:
            self._text_entry = TextEntryPage(self)
        self._text_entry.open(
            title, initial, on_done, subtitle=subtitle, password=password,
            max_length=max_length, crumbs=crumbs,
        )
        self.push(self._text_entry)
        return self._text_entry

    def netplay_host_page(self, *args, **kwargs):
        """The host's page of playing together (issue 1258): a new one per session."""
        from openemux.ui.bigpicture.netplay_pages import NetplayHostPage

        return NetplayHostPage(self, *args, **kwargs)

    def netplay_join_page(self, *args, **kwargs):
        """The joiner's page of playing together (issue 1258): a new one per try."""
        from openemux.ui.bigpicture.netplay_pages import NetplayJoinPage

        return NetplayJoinPage(self, *args, **kwargs)

    def confirm(self, heading, body, confirm_label, on_confirm, destructive=True,
                cancel_label=None):
        """A yes/no question, the safe answer focused, B as Cancel."""
        t = self.t
        dialog = Adw.AlertDialog(heading=heading, body=body or "")
        dialog.add_css_class("bp-dialog")
        dialog.add_response("cancel", cancel_label or t("dialog.cancel"))
        dialog.add_response("confirm", confirm_label)
        dialog.set_response_appearance(
            "confirm",
            Adw.ResponseAppearance.DESTRUCTIVE if destructive else Adw.ResponseAppearance.SUGGESTED,
        )
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.connect("response", lambda _d, response: on_confirm() if response == "confirm" else None)
        dialog.present(self.win)
        return dialog

    def open_share(self, roms=None):
        """Share ``roms``, or what is selected; with nothing, receive."""
        win = self.win
        roms = list(roms or getattr(win, "_selected_roms", []) or [])
        if not roms:
            win.receive_games()
            return True
        win.share_roms(roms)
        return True


__all__ = [
    "BigPictureShell", "CTX_HOME", "CTX_GAMES", "CTX_PANE", "CTX_TABS", "CTX_OSK", "CTX_PAGE",
    "TAB_HOME", "TAB_LIBRARY", "TAB_COLLECTIONS", "TAB_IMPORT", "TAB_SETTINGS", "scope_kind",
    "is_library_scope",
]
