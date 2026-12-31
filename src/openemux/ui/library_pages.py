"""The content stack's pages, and the one place that knows what is on each.

A page per scope -- "All", "Favorites", each collection, each console -- with
its grid, whether it has been loaded yet, and the signature of what it was
last built from. A page switch that finds the same signature keeps the cards
it has, which is what keeps the scroll position (issue #230).

Four dictionaries keyed by the same scope id, updated from a dozen places in
`OpenEmuxWindow`. One of those places forgot `_grids` when deleting a
collection, so an orphaned grid went on receiving artwork refreshes for a
page nobody could reach -- exactly the class of bug that having one owner
removes rather than fixes (issue #237).
"""

import ctypes
import logging
from pathlib import Path
import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, GObject, Gtk, Pango

from openemux.core.library_groups import group_roms_by_console
from openemux.core.library_view import (
    SORT_RECENTLY_PLAYED,
    TABLE_ART_NONE,
    TABLE_BADGES_WIDTH,
    list_thumb_column_width,
    normalize_zoom,
    table_title_chars,
)
from openemux.core.paths import display_text
from openemux.core.play_history import RECENT_LIMIT
from openemux.core.systems import get_system_display_name
from openemux.core.game_metadata import display_title
from openemux.core import play_status
from openemux.ui.icons import TROPHY_ICON
from openemux.ui.console_icons import HIDDEN_ICON, PLAYLIST_ICON, SMART_PLAYLIST_ICON, console_icon
from openemux.ui.card_layout import FixedWidthCell
from openemux.ui.grid import GRID_MARGIN, LIST_MARGIN, RomGrid
from openemux.ui.grid_group import GridGroup, GridSection
from openemux.ui.grid_selection import BandLayer
from openemux.ui.rom_card import TITLE_GROUP
from openemux.ui.grouped_scroll import GroupedScroll
from openemux.ui.scopes import (
    ALL_CONSOLES_ID,
    FAVORITES_ID,
    HIDDEN_ID,
    RECENT_ID,
    TROPHIES_ID,
    collection_scope,
    collection_slug,
    is_collection_scope,
)


def is_mixed_scope(scope):
    """Whether ``scope`` is a page that draws games from several consoles.

    "All", "Favorites", "Hidden" and every collection. They are the pages grouped by
    console (issue #384); a console page has one group by definition and is
    left exactly as it was.
    """
    return scope in (ALL_CONSOLES_ID, FAVORITES_ID, RECENT_ID, HIDDEN_ID, TROPHIES_ID) or is_collection_scope(scope)

logger = logging.getLogger(__name__)

#: How many cards the console pages off screen may keep between them (issue
#: 1050). A page the user comes back to with its cards is shown in a frame;
#: one that slept builds every card again. Past this, the page shown longest
#: ago sleeps -- what bounds a big library's memory (issue 900).
HIDDEN_CARD_BUDGET = 1000


def _follow_sideways(header_row, spacer, header, rows):
    """Keep the Table header lined up with the rows sideways (issue 1596).

    ``header`` and ``rows`` are the two scrollers' horizontal adjustments.
    Both ways: the rows' scrollbar moves the header, and the header moving on
    its own -- a wheel over it, the keyboard focus on a sort button out of
    view -- moves the rows.

    The two ranges are made the same: the rows' view is narrower than the
    header's by the grid's margins, so a header only as wide as its columns
    would stop short of the rows' end, its columns no longer over theirs.
    While the rows overflow, the difference goes to ``spacer``, the room after
    the header's last column, and not to the row's width: a wider row would
    hand it to Title, which the rows have at its narrowest.
    """
    leading = [False]
    base_width = spacer.get_size_request()[0]

    def rows_moved(_adjustment):
        leading[0] = True
        header.set_value(rows.get_value())
        leading[0] = False

    def header_moved(_adjustment):
        if leading[0]:
            return
        value = header.get_value()
        # A header whose range has not caught up with the rows' yet is
        # clamped at its end: that is not the user moving it, and must not
        # pull the rows back. Its ``changed`` lines it up again.
        if value < rows.get_value() and value >= header.get_upper() - header.get_page_size():
            return
        rows.set_value(value)

    def rows_resized(_adjustment):
        overflow = rows.get_upper() - rows.get_page_size()
        width = base_width
        if overflow > 0 and header.get_page_size() > 0:
            needed = int(round(overflow + header.get_page_size()))
            # The row's own minimum, without the room added last time.
            added = spacer.get_size_request()[0] - base_width
            bare = header_row.measure(Gtk.Orientation.HORIZONTAL, -1)[0] - added
            width = base_width + max(0, needed - bare)
        if spacer.get_size_request()[0] != width:
            spacer.set_size_request(width, -1)
        rows_moved(rows)

    rows.connect("value-changed", rows_moved)
    rows.connect("changed", rows_resized)
    header.connect("value-changed", header_moved)
    # The header's range settles a layout pass after the rows' -- or first
    # gets a page size when a hidden header is shown: size and line it up then.
    header.connect("changed", lambda _adjustment: rows_resized(rows))


def _teardown(grid):
    """Release a grid or a group the pages no longer show, if it is one."""
    release = getattr(grid, "teardown", None)
    if callable(release):
        release()
        GLib.idle_add(_return_freed_heap)


_libc = None


def _return_freed_heap():
    """Hand the heap a torn-down page freed back to the OS (issue 900).

    Thousands of small objects -- cards, their widgets, the entries -- are
    freed at once when a page is rebuilt, and glibc keeps the arenas they
    sat in: RSS stayed where the biggest page had put it, however little was
    live. ``malloc_trim`` is the one call that returns those arenas, and it
    costs a few milliseconds on an idle. Linux glibc only; elsewhere this is
    a no-op.
    """
    global _libc
    if not sys.platform.startswith("linux"):
        return GLib.SOURCE_REMOVE
    try:
        if _libc is None:
            _libc = ctypes.CDLL("libc.so.6")
        _libc.malloc_trim(0)
    except (OSError, AttributeError) as exc:  # pragma: no cover - a libc without it
        logger.debug("malloc_trim unavailable: %s", exc)
        _libc = False
    return GLib.SOURCE_REMOVE



def _achievements_for(win):
    """The window's achievements for the cards (issue 1026), None when off."""
    achievements = getattr(win, "achievements", None)
    return achievements if achievements is not None and achievements.enabled() else None


def _identity_for(win):
    """The window's dump check for the Dump column (issue 1211), None when
    there is no dump list."""
    identity = getattr(win, "identity", None)
    return identity if identity is not None and identity.available() else None


class LibraryPages:
    """Owns the page, the grid and the load state of every scope.

    The four dictionaries are private and only move together: :meth:`add`,
    :meth:`forget` and :meth:`reset` are the only ways in, so a scope can
    never be half-removed.

    Reads from the window: ``content_stack``, ``config_manager``,
    ``playlist_manager``, ``collection_manager``, ``visible_consoles``,
    ``current_console``, ``locale``, ``roms_path``, ``t``, and the ROM-card
    callbacks a grid is built with.
    """

    def __init__(self, window):
        self.win = window
        #: scope id -> the Gtk.Box page in the content stack
        self._pages = {}
        #: scope id -> whether its ROMs have been read at least once
        self._loaded = {}
        #: scope id -> the RomGrid on it, when it has one (an empty scope
        #: shows a status page instead)
        self._grids = {}
        #: scope id -> what its cards were last built from; see _signature
        self._signatures = {}
        #: Consoles whose BIOS banner was dismissed this session (issue 911).
        self._dismissed_bios = set()
        #: Console pages off screen still holding their cards, the one left
        #: longest ago first (issue 1050).
        self._hidden_awake = []

    # ----- the registry ---------------------------------------------------
    def reset(self):
        """Forget every page. The caller empties the content stack itself."""
        for grid in self._grids.values():
            _teardown(grid)
        self._hidden_awake = []
        self._pages = {}
        self._loaded = {}
        self._grids = {}
        self._signatures = {}

    def invalidate_contents(self):
        """Keep the pages, forget what is on them.

        A rescan that finds the same consoles has the right pages already;
        only their contents may have moved. Dropping the signatures is what
        makes the next visit re-read and re-render.
        """
        self._loaded = {}
        self._signatures = {}

    def forget(self, scope):
        """Drop everything about ``scope`` and return its page, if any.

        All four dictionaries, always. Popping three of them and leaving the
        grid behind is how a deleted collection's grid kept receiving artwork
        refreshes for a page that was no longer in the stack.
        """
        self._loaded.pop(scope, None)
        grid = self._grids.pop(scope, None)
        self._drop_hidden(grid)
        _teardown(grid)
        self._signatures.pop(scope, None)
        return self._pages.pop(scope, None)

    def add(self, scope, title):
        """Build ``scope``'s page, register it and put it in the stack."""
        page = self.make_page()
        self._pages[scope] = page
        self._loaded[scope] = False
        self.win.content_stack.add_titled(page, scope, title)
        return page

    def has(self, scope):
        return scope in self._pages

    def page_for(self, scope):
        return self._pages.get(scope)

    def scroll_for(self, scope):
        """The page's scroller, or None for a scope without a page."""
        page = self._pages.get(scope)
        return page.scroll if page is not None else None

    def grid_for(self, scope):
        return self._grids.get(scope)

    def grids(self):
        """Every real ``RomGrid`` on every page, groups flattened.

        The window's per-ROM refreshes (artwork, cartridge shells) walk this,
        and a grouped page is several grids behind one façade (issue #384).
        """
        grids = []
        for grid in self._grids.values():
            grids.extend(grid.grids() if getattr(grid, "is_group", False) else [grid])
        return grids

    # ----- console pages off screen (issue 1050) --------------------------
    def _on_grid_hidden(self, grid):
        """A console page left the screen: it keeps its cards, within budget."""
        self._drop_hidden(grid)
        self._hidden_awake.append(grid)
        self._enforce_hidden_budget(leaving=grid)

    def _drop_hidden(self, grid):
        if grid in self._hidden_awake:
            self._hidden_awake.remove(grid)

    def _enforce_hidden_budget(self, leaving=None):
        # Back on screen, asleep or gone: nothing to hold for those. The grid
        # being hidden right now still reads as mapped from inside its own
        # unmap, so it is taken at its word.
        self._hidden_awake = [
            grid
            for grid in self._hidden_awake
            if (grid is leaving or not grid.get_mapped()) and not grid.is_dormant()
        ]
        total = sum(len(grid.bound_cards()) for grid in self._hidden_awake)
        while self._hidden_awake and total > HIDDEN_CARD_BUDGET:
            grid = self._hidden_awake.pop(0)
            total -= len(grid.bound_cards())
            grid.set_dormant(True)

    def is_loaded(self, scope):
        return bool(self._loaded.get(scope))

    def mark_loaded(self, scope, loaded=True):
        self._loaded[scope] = loaded

    def any_page(self):
        return bool(self._pages)

    # ----- one page -------------------------------------------------------
    def make_page(self):
        """One content-stack page: a pinned list header above the scroll area.

        The header carries the master checkbox of list view (issue #78); it
        sits outside the ScrolledWindow so it never scrolls away, and stays
        hidden in the grid view modes.
        """
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

        check = Gtk.CheckButton()
        check.set_tooltip_text(self.win.t("selection.master_checkbox"))
        label = Gtk.Label(label=self.win.t("selection.select_all"))
        label.add_css_class("dim-label")
        label.add_css_class("caption")
        label.set_xalign(0.0)
        label.set_ellipsize(Pango.EllipsizeMode.END)
        # Laid out like a row (issue 1039): the same spacing and inset, and
        # "Select all" in a cell over the rows' art column, so Title and the
        # columns start where their cells do.
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        header.add_css_class("table-header-row")
        header.set_margin_start(LIST_MARGIN)
        header.set_margin_end(LIST_MARGIN)
        header.append(check)
        art_cell = FixedWidthCell(label)
        header.append(art_cell)
        # The Table's column headers (issue 1023): Title, then the metadata
        # columns the user picked, each a sort button. Filled by render().
        columns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        columns.set_hexpand(True)
        columns.add_css_class("table-columns")
        header.append(columns)
        # Over the favourite star and the menu button at the end of a row.
        badges_spacer = Gtk.Box()
        badges_spacer.set_size_request(TABLE_BADGES_WIDTH, -1)
        header.append(badges_spacer)
        header.set_visible(False)
        # The header scrolls sideways with the rows (issue 1596). Outside a
        # scroller, the sum of its columns was the page's minimum width: the
        # content grew wider than the window, which clipped it -- the header
        # bar's buttons first -- and the last columns could not be reached.
        # No scrollbar of its own, and no width asked of the page: it follows
        # the rows' scroller, which shows the one scrollbar.
        header_scroll = Gtk.ScrolledWindow()
        header_scroll.set_policy(Gtk.PolicyType.EXTERNAL, Gtk.PolicyType.NEVER)
        header_scroll.set_kinetic_scrolling(False)
        header_scroll.set_child(header)
        header.bind_property(
            "visible", header_scroll, "visible", GObject.BindingFlags.SYNC_CREATE
        )

        scroll = Gtk.ScrolledWindow()
        scroll.set_vexpand(True)
        _follow_sideways(
            header, badges_spacer, header_scroll.get_hadjustment(), scroll.get_hadjustment()
        )
        # Empty-space clicks and the rubber band are handled by the grid's
        # band gesture, which attaches itself to this scroller on map so it
        # covers the whole page, not just the card rows. The band is drawn on
        # a layer laid over the same area -- drawn in the grid, it was clipped
        # to the cards, short of where the pointer was (issue #473).
        band_layer = BandLayer()
        scroll._openemux_band_layer = band_layer
        stack = Gtk.Overlay()
        stack.set_vexpand(True)
        stack.set_child(scroll)
        stack.add_overlay(band_layer)
        page.append(header_scroll)
        page.append(stack)

        # Stashed for render(); the guard breaks the feedback loop between
        # the master checkbox and the selection it reflects.
        page.scroll = scroll
        page.header = header
        page.header_scroll = header_scroll
        page.columns = columns
        page.art_cell = art_cell
        page.master_check = check
        page.master_guard = [False]
        page.bios_banner = None
        check.connect("toggled", lambda _c, p=page: self._on_master_check_toggled(p))
        return page

    # ----- the BIOS banner (issue 911) -------------------------------------
    def set_bios_banner(self, console, missing):
        """Show the console page's "needs system files" banner, or take it down.

        Above the grid, in plain language with the real file names, and one
        step from the fix: "Import BIOS" opens Preferences on this console's
        row. Dismissed, it stays down for the session; the next import or
        core change brings it back if the files are still missing.
        """
        page = self.page_for(console)
        if page is None:
            return False
        if not missing or console in self._dismissed_bios:
            if page.bios_banner is not None:
                page.bios_banner.set_visible(False)
            return False
        if page.bios_banner is None:
            page.bios_banner = self._build_bios_banner(console)
            page.prepend(page.bios_banner)
        page.bios_banner.label.set_label(
            self.win.t(
                "bios.banner.title",
                console=get_system_display_name(console),
                names=", ".join(missing),
            )
        )
        page.bios_banner.set_visible(True)
        return True

    def _build_bios_banner(self, console):
        banner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        banner.add_css_class("bios-banner")
        icon = Gtk.Image.new_from_icon_name("dialog-warning-symbolic")
        icon.add_css_class("warning")
        banner.append(icon)
        label = Gtk.Label(xalign=0)
        label.set_wrap(True)
        label.set_hexpand(True)
        banner.append(label)
        banner.label = label
        import_button = Gtk.Button(label=self.win.t("bios.banner.import"))
        import_button.add_css_class("suggested-action")
        import_button.set_valign(Gtk.Align.CENTER)
        import_button.connect("clicked", lambda _b, c=console: self.win.open_bios_settings(c))
        banner.append(import_button)
        banner.import_button = import_button
        dismiss = Gtk.Button.new_from_icon_name("window-close-symbolic")
        dismiss.add_css_class("flat")
        dismiss.set_valign(Gtk.Align.CENTER)
        dismiss.set_tooltip_text(self.win.t("bios.banner.dismiss"))
        dismiss.connect("clicked", lambda _b, c=console: self.dismiss_bios_banner(c))
        banner.append(dismiss)
        banner.dismiss_button = dismiss
        return banner

    def dismiss_bios_banner(self, console):
        self._dismissed_bios.add(console)
        self.set_bios_banner(console, [])

    def _on_master_check_toggled(self, page):
        if page.master_guard[0]:
            return
        grid = self.grid_for(self.win.current_console)
        if grid is None:
            return
        if page.master_check.get_active():
            grid.select_all()
        else:
            grid.clear_selection()

    def update_master_check(self):
        """Tri-state: none / some (indeterminate) / all visible selected."""
        scope = self.win.current_console
        page = self.page_for(scope)
        grid = self.grid_for(scope)
        if page is None or grid is None or not hasattr(page, "master_check"):
            return
        visible = grid.visible_entries()
        selected = sum(1 for entry in visible if entry.selected)
        page.master_guard[0] = True
        page.master_check.set_inconsistent(0 < selected < len(visible))
        page.master_check.set_active(bool(visible) and selected == len(visible))
        page.master_guard[0] = False

    # ----- loading --------------------------------------------------------
    def ensure_collection_page(self, slug):
        """Add the content-stack page for a collection if it has none yet."""
        scope = collection_scope(slug)
        if self.has(scope):
            return
        self.add(scope, self.win.sidebar.label_for(scope))

    def ensure_collection_loaded(self, slug):
        scope = collection_scope(slug)
        self.ensure_collection_page(slug)
        entries = self.win.collection_manager.load_entries(slug)
        self.render(scope, entries)
        self.mark_loaded(scope)

    def ensure_loaded(self, console, force_rescan=False):
        if console == ALL_CONSOLES_ID:
            self.ensure_all_loaded(force_rescan=force_rescan)
            return
        if console == FAVORITES_ID:
            self.ensure_favorites_loaded()
            return
        if console == RECENT_ID:
            self.ensure_recent_loaded()
            return
        if console == HIDDEN_ID:
            self.ensure_hidden_loaded()
            return
        if console == TROPHIES_ID:
            self.ensure_trophies_loaded()
            return
        if is_collection_scope(console):
            self.ensure_collection_loaded(collection_slug(console))
            return
        if not self.has(console):
            return

        playlists = self.win.playlist_manager
        created_playlist = False
        if force_rescan:
            roms = playlists.scan_and_rebuild_playlist(console)
            created_playlist = True
        elif not self.is_loaded(console) and console in self.win._initial_roms:
            roms = self.win._initial_roms[console]
        else:
            if not playlists.playlist_exists(console):
                if self.win.config_manager.auto_scan_on_first_open():
                    created_playlist = True
                    roms = playlists.scan_and_rebuild_playlist(console)
                else:
                    roms = []
            else:
                roms = playlists.load_playlist(console)

        self.render(console, roms)
        self.mark_loaded(console)

        if created_playlist and roms and not self.win._cover_sync_running:
            self.win._start_cover_sync(scope="console", selected_console=console)

    def ensure_favorites_loaded(self):
        if not self.has(FAVORITES_ID):
            return
        playlists = self.win.playlist_manager
        # Deleted favorites are pruned after each scan, once the games moved
        # in the file manager are found again (issue 1209), not here: a
        # renamed favorite looks deleted until then. A missing one is simply
        # not listed.
        self.render(FAVORITES_ID, playlists.load_favorites_playlist())
        self.mark_loaded(FAVORITES_ID)

    def recent_entries(self):
        """The last games played, most recent first (issue 910): what the page
        lists, here and in Big Picture (issue 1487).

        At most ``RECENT_LIMIT`` of them, counted among the games that still
        resolve to a library entry (issue 942).
        """
        # Hidden games first out, so the page is still full (issue 1459).
        paths = self.win.hidden_games.listed_paths(self.win.play_history.recent())
        resolve = self.win.playlist_manager.entries_for_paths
        entries = []
        # Two history keys can spell the same file (a stray space, a doubled
        # slash): the page lists the game once, at its latest launch.
        listed = set()
        # A chunk at a time: resolving checks every file on disk, and a long
        # history only needs as many as it takes to fill the page.
        for start in range(0, len(paths), RECENT_LIMIT):
            chunk = paths[start : start + RECENT_LIMIT]
            # Resolved in name order; put back in play order before cutting,
            # or the cut drops by name rather than by age.
            # Keyed as the entry spells its path, which is normalised.
            found = {entry["path"]: entry for entry in resolve(chunk)}
            for path in chunk:
                key = str(Path(str(path).strip()))
                entry = found.get(key)
                if entry is not None and key not in listed:
                    listed.add(key)
                    entries.append(entry)
            if len(entries) >= RECENT_LIMIT:
                break
        return entries[:RECENT_LIMIT]

    def ensure_recent_loaded(self):
        if not self.has(RECENT_ID):
            return
        self.render(RECENT_ID, self.recent_entries())
        self.mark_loaded(RECENT_ID)

    def ensure_hidden_loaded(self):
        """The games the user hid (issue 1459), grouped by console like All."""
        self.render(HIDDEN_ID, self.win.hidden_games.entries())
        self.mark_loaded(HIDDEN_ID)

    def ensure_trophies_loaded(self):
        """The games mastered, then completed, newest first (issue 1476)."""
        if not self.has(TROPHIES_ID):
            return
        self.render(TROPHIES_ID, self.win.trophy_case.entries())
        self.mark_loaded(TROPHIES_ID)

    def ensure_all_loaded(self, force_rescan=False):
        if not self.has(ALL_CONSOLES_ID):
            return

        playlists = self.win.playlist_manager
        all_roms = []
        for console in self.win.visible_consoles:
            if force_rescan:
                roms = playlists.scan_and_rebuild_playlist(console)
                self.mark_loaded(console)
            elif not self.is_loaded(console) and console in self.win._initial_roms:
                roms = self.win._initial_roms[console]
            else:
                roms = playlists.load_playlist(console)
            all_roms.extend(roms)

        # Ordering is render()'s job now: it applies whichever sort order the
        # user picked, to every page alike.
        self.render(ALL_CONSOLES_ID, all_roms)
        self.mark_loaded(ALL_CONSOLES_ID)

    # ----- rendering ------------------------------------------------------
    def _signature(self, roms, display_settings):
        """Everything a rebuilt page would be built from.

        Two renders with the same signature produce the same widgets, so the
        second one is pure cost: a page switch used to tear down every card
        and build it again, losing the scroll position on the way (#230).
        Artwork, favourite stars and cartridge colours are refreshed on the
        card itself and are deliberately not in here.
        """
        return (
            tuple(rom.get("path", "") for rom in roms),
            tuple(rom.get("name", "") for rom in roms),
            display_settings["sort_order"],
            display_settings["view_mode"],
            display_settings.get("zoom"),
            self.win.locale,
            # The Table's columns (issue 1023). Not the metadata's revision:
            # an edit that moves a game changes the order above, and one that
            # does not is redrawn on its card. With it, editing one game
            # rebuilt every page sorted by a column (issue 1050).
            tuple(self.win.metadata.columns_for(display_settings)),
            self.win.metadata.art_for(display_settings),
        )

    def render(self, console, roms):
        win = self.win
        if console != HIDDEN_ID:
            # The one rule of issue 1459, for every page at once.
            roms = win.hidden_games.listed(roms)
        page = self._pages[console]
        scroll = page.scroll
        # Each page follows its own scope's layout, not the one on screen now
        # -- at Big Picture's zoom while the mode is on (issue 953).
        display_settings = win.display_settings_for(console)
        if console == RECENT_ID:
            # The page's whole point is the order: the last game first.
            display_settings = dict(display_settings, sort_order=SORT_RECENTLY_PLAYED)
        if console != TROPHIES_ID:
            # The Trophy Case comes in its own order, newest first (issue 1476).
            roms = win._sorted_roms(roms, order=display_settings["sort_order"])
        signature = self._signature(roms, display_settings)
        if console == TROPHIES_ID:
            # Its dates and marks are on the cards' lines.
            signature = (signature, win.trophy_case.signature())
        if (
            self._signatures.get(console) == signature
            and scroll.get_child() is not None
        ):
            # Nothing about this page changed, so the cards it already has are
            # the cards it would be given. Keeping them keeps the scroll
            # position too -- the rebuild used to send every page switch back
            # to the top.
            grid = self.grid_for(console)
            if grid is not None:
                win._apply_filters_to(grid)
            if console == win.current_console:
                win._update_window_title(console)
            return
        self._signatures[console] = signature
        page.header.set_visible(False)
        # One size group per Table column, shared by the header's button and
        # every row's cell (issue 1023): a bold header and a dim cell are
        # never the same width at the same character count otherwise.
        columns = win.metadata.columns_for(display_settings)
        self._column_groups = {
            field: Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)
            for field in list(columns) + [TITLE_GROUP]
        }
        # The title column is as wide as the page's longest title, bounded
        # (issue 1039), so the columns sit right after the names.
        # Measured on the text the rows show, not the raw names.
        self._title_chars = table_title_chars(
            display_text(display_title(rom, win.game_metadata)) for rom in roms
        )
        # Whatever the page showed before is let go of explicitly, textures
        # and entries included, rather than left for the garbage collector
        # to find the cycle (issue 900).
        old = self._grids.pop(console, None)
        self._drop_hidden(old)
        _teardown(old)
        if not roms:
            scroll.set_child(self._empty_page_for(console))
            if console == win.current_console:
                win._update_window_title(console)
            return

        if is_mixed_scope(console):
            grid, child = self._build_grouped(console, roms, display_settings)
        else:
            # A console page not on screen yet -- the one a click is about to
            # show -- goes up empty and takes its cards on the idle loop, so
            # the click is not what pays for them (issue 1474). Not a page
            # rebuilt in place: that one keeps the user's scroll and focus,
            # which need its cards. A grouped page's groups are built asleep
            # and wake one by one as the page lays them out (issue 899), so
            # nothing of theirs is built in the click either.
            grid = self._build_grid(
                console, roms, display_settings, fill_in_slices=not page.get_mapped()
            )
            child = grid
        self._grids[console] = grid
        # The page was rebuilt, so whatever was selected on it is gone; the
        # gamepad selection mode goes with it.
        win._on_selection_changed([])
        win.leave_selection_mode(clear=False)
        # The pinned master-checkbox header belongs to list view only.
        page.header.set_visible(grid.compact)
        if grid.compact:
            win.metadata.fill_header(
                page.columns,
                columns,
                display_settings["sort_order"],
                self._column_groups,
                title_chars=self._title_chars,
            )
            # Over the rows' art column, the same width; hidden with it.
            art_shown = win.metadata.art_for(display_settings) != TABLE_ART_NONE
            page.art_cell.set_visible(art_shown)
            page.art_cell.set_width(
                list_thumb_column_width(normalize_zoom(display_settings.get("zoom")))
            )
        scroll.set_child(child)
        if console == win.current_console:
            win._update_window_title(console)

    def _build_grid(
        self,
        console,
        roms,
        display_settings,
        mixed_consoles=False,
        on_selection_changed=None,
        band_host_is_self=False,
        dormant=False,
        play_caption=None,
        mixed_cartridges=False,
        fill_in_slices=False,
        accessible_caption=None,
    ):
        win = self.win
        grid = RomGrid(
            console,
            roms,
            win.on_grid_activate,
            win._toggle_favorite_from_ui,
            win._reveal_rom_in_files,
            win._choose_cover_for_rom,
            win._remove_cover_for_rom,
            win._is_favorite_rom,
            win._has_local_cover,
            win.t,
            win.roms_path,
            ui_settings=display_settings,
            mixed_consoles=mixed_consoles,
            on_rename_rom=win._rename_rom_from_ui,
            on_delete_rom=win._confirm_delete_roms,
            on_selection_changed=on_selection_changed or win._on_selection_changed,
            context_services=win._rom_context_services,
            frame_color_for_rom=win._cartridge_color_for_rom,
            dormant=dormant,
            play_caption=play_caption,
            accessible_caption=accessible_caption,
            has_auto_state=win.has_auto_state,
            mixed_cartridges=mixed_cartridges,
            table_columns=win.metadata.columns_for(display_settings),
            column_groups=getattr(self, "_column_groups", None),
            table_art=win.metadata.art_for(display_settings),
            title_chars=getattr(self, "_title_chars", None),
            column_widths=win.metadata.widths,
            game_info=win.game_metadata,
            achievements=_achievements_for(win),
            identity=_identity_for(win),
            # A click opens the game's details on the desktop (issue 1040);
            # Big Picture keeps its own, which the window routes. Not decided
            # here: a page survives a switch between the two layouts.
            on_open_callback=win.on_grid_open,
            # Whether that click opens them or plays (issue 1072), asked at
            # every click: the setting needs no rebuild.
            click_opens_details=win.config_manager.get_click_opens_details,
            fill_in_slices=fill_in_slices,
        )
        # An incremental filter settles over frames; the title's count and
        # the empty state follow it (issue 906).
        grid.connect_count_changed(win._on_grid_count_changed)
        # A console page decides here whether it sleeps off screen; a grouped
        # page's grids sleep on their own, group by group (issue 899).
        grid.on_hidden = self._on_grid_hidden
        if band_host_is_self:
            grid.band_host = grid
        return grid

    def _build_grouped(self, scope, roms, display_settings):
        """One grid per console, stacked, in the sidebar's order (issue #384).

        The page's sort order was already applied to the whole list, so
        grouping never moves a game past another game of the same console --
        it only gathers them.

        Each grid is bound to a single console, which is what lets it follow
        that console's box-art proportions, draw that console's cartridge
        shell (issue #385) and drop the console caption the flat page had to
        print on every card.

        The groups go straight into a ``GroupedScroll``, never a box: a box
        is wrapped in a viewport no grid can follow, and a big group's cards
        stopped a few dozen rows down (issue #511).
        """
        win = self.win
        body = GroupedScroll()
        group = GridGroup(on_selection_changed=win._on_selection_changed)
        if scope == RECENT_ID:
            # One group, in play order: grouping by console would hide which
            # game was last (issue 910). The caption under each card says
            # when and for how long.
            return self._build_recent(scope, roms, display_settings, body, group)
        if scope == TROPHIES_ID:
            return self._build_trophies(display_settings, body, group)
        for console, group_roms in group_roms_by_console(roms, win.library_consoles):
            # Asleep until the page lays it out near the viewport (issue
            # 899): a group built awake would realize up to thirty rows of
            # cards in the first allocation, whether on screen or not.
            grid = self._build_grid(
                console,
                group_roms,
                display_settings,
                on_selection_changed=group.on_child_selection_changed,
                band_host_is_self=True,
                dormant=True,
            )
            header, set_count = self._group_header(console, len(group_roms), grid.compact)
            body.add_section(header, grid)
            group.add_section(GridSection(console, grid, header, set_count=set_count))
        # Every group follows the scope's own layout, so the first one answers
        # for the page: list view pins the master checkbox above the scroller.
        group.compact = bool(group.sections) and group.sections[0].grid.compact
        return group, body

    def _build_recent(self, scope, roms, display_settings, body, group):
        win = self.win
        grid = self._build_grid(
            scope,
            roms,
            display_settings,
            mixed_consoles=True,
            on_selection_changed=group.on_child_selection_changed,
            band_host_is_self=True,
            play_caption=win.play_caption,
            # One grid in play order still draws cartridges, each in its own
            # console's shell (issue 942), every card fitted into the same
            # slot so a row lines up whatever consoles it mixes (issue 996).
            mixed_cartridges=True,
        )
        header, set_count = self._group_header(scope, len(roms), grid.compact)
        body.add_section(header, grid)
        group.add_section(GridSection(scope, grid, header, set_count=set_count))
        group.compact = grid.compact
        return group, body

    def _build_trophies(self, display_settings, body, group):
        """Mastered, then Completed (issue 1476): one grid each, mixing
        consoles like Recently played, the date and the mark under each card."""
        win = self.win
        # ``roms`` are these groups' games, in their order (``ensure_trophies_loaded``).
        for tier, trophies in win.trophy_case.groups():
            tier_roms = [trophy.rom for trophy in trophies]
            grid = self._build_grid(
                TROPHIES_ID,
                tier_roms,
                display_settings,
                mixed_consoles=True,
                on_selection_changed=group.on_child_selection_changed,
                band_host_is_self=True,
                play_caption=win.trophy_case.caption,
                accessible_caption=win.trophy_case.accessible_caption,
                mixed_cartridges=True,
            )
            header, set_count = self._group_header(
                tier,
                len(tier_roms),
                grid.compact,
                icon=Gtk.Image.new_from_icon_name(play_status.ICONS[tier]),
                title=win.t(play_status.label_key(tier)),
            )
            body.add_section(header, grid)
            group.add_section(GridSection(tier, grid, header, set_count=set_count))
        group.compact = bool(group.sections) and group.sections[0].grid.compact
        return group, body

    def _group_header(self, console, count, compact, icon=None, title=None):
        """A group's heading: the console's icon, its name and its game count.

        Returns the row and a setter for the count, which the search moves --
        a header that says "9 games" over the two the query left is worse than
        no count at all.

        The header's own margins are what set the rhythm between groups, and
        they are the same whatever the group is: each console's cartridge has
        its own aspect (issue #385), so the *cards* above a header are taller
        in one group than in the next, and a spacing derived from them would
        make the page breathe unevenly. The gap below the last row is the
        grid's own margin, which is uniform per view mode and scales with the
        zoom like everything else.
        """
        t = self.win.t
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        row.add_css_class("console-group-header")
        margin = LIST_MARGIN if compact else GRID_MARGIN
        row.set_margin_start(margin)
        row.set_margin_end(margin)
        row.set_margin_top(12)
        row.set_margin_bottom(2)

        row.append(icon or console_icon(console))

        name = Gtk.Label(label=title or self._group_title(console))
        name.set_halign(Gtk.Align.START)
        name.add_css_class("heading")
        row.append(name)

        games = Gtk.Label()
        games.set_halign(Gtk.Align.START)
        games.set_hexpand(True)
        games.add_css_class("dim-label")
        games.add_css_class("caption")
        row.append(games)

        def set_count(value):
            games.set_label(
                t("header.subtitle.one_game")
                if value == 1
                else t("header.subtitle.games", count=value)
            )

        set_count(count)
        return row, set_count

    def _group_title(self, console):
        if not console:
            return "?"
        if console == RECENT_ID:
            return self.win.t("sidebar.recent")
        # The console's name alone (issue 912); the id is the folder's.
        return get_system_display_name(console)

    def _empty_page_for(self, console):
        t = self.win.t
        if console == FAVORITES_ID:
            return Adw.StatusPage(
                icon_name="starred-symbolic",
                title=t("favorites.empty.title"),
                description=t("favorites.empty.body"),
            )
        if console == RECENT_ID:
            return Adw.StatusPage(
                icon_name="document-open-recent-symbolic",
                title=t("recent.empty.title"),
                description=t("recent.empty.body"),
            )
        if console == HIDDEN_ID:
            return Adw.StatusPage(
                icon_name=HIDDEN_ICON,
                title=t("hidden.empty.title"),
                description=t("hidden.empty.body"),
            )
        if console == TROPHIES_ID:
            return Adw.StatusPage(
                icon_name=TROPHY_ICON,
                title=t("trophies.empty.title"),
                description=t("trophies.empty.body"),
            )
        if console == ALL_CONSOLES_ID and self.win.hidden_games.wants_row():
            # Every game is hidden (issue 1459): the way back is their page.
            status = Adw.StatusPage(
                icon_name=HIDDEN_ICON,
                title=t("hidden.all.title"),
                description=t("hidden.all.body"),
            )
            button = Gtk.Button(label=t("hidden.all.action"))
            button.add_css_class("pill")
            button.add_css_class("suggested-action")
            button.set_halign(Gtk.Align.CENTER)
            button.connect("clicked", lambda _b: self.win.sidebar.select(HIDDEN_ID))
            status.set_child(button)
            return status
        if console == ALL_CONSOLES_ID:
            return Adw.StatusPage(
                icon_name="folder-open-symbolic",
                title=t("console.empty.title"),
                description=t("empty.all_indexed"),
            )
        if is_collection_scope(console):
            slug = collection_slug(console)
            if self.win.collection_manager.is_smart(slug):
                # Nothing matches the rules (issue 1170): the way out is them.
                status = Adw.StatusPage(
                    icon_name=SMART_PLAYLIST_ICON,
                    title=t("smart.empty.title"),
                    description=t("smart.empty.body"),
                )
                button = Gtk.Button(label=t("smart.empty.edit"))
                button.add_css_class("pill")
                button.add_css_class("suggested-action")
                button.set_halign(Gtk.Align.CENTER)
                button.connect("clicked", lambda _b: self.win.smart_playlists.open_editor(slug))
                status.set_child(button)
                return status
            return Adw.StatusPage(
                icon_name=PLAYLIST_ICON,
                title=t("collections.empty.title"),
                description=t("collections.empty.body"),
            )
        return Adw.StatusPage(
            icon_name="applications-games-symbolic",
            title=t("console.empty.title"),
            description=str(self.win.playlist_manager.get_playlist_path(console)),
        )
