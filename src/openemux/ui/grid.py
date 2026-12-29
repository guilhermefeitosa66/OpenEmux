"""The cover grid: what it shows, how it is laid out, and what is selected.

`RomGrid` is a `Gtk.GridView` over a filtered list model, so a library of
several thousand ROMs costs a screenful of widgets rather than one per game
(issue #219). It owns the model and the filter, the column packing GTK's own
does not do, the keyboard and gamepad focus plumbing, and the selection --
including the rubber band drawn over it.

The card it recycles is `ui/rom_card.py`; the sizes both measure themselves
against are in `ui/card_layout.py` (issue #238). The names those two used to
live under here are re-exported, since the window, the artwork dialogs and the
tests already import them from this module.
"""

import logging
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gdk, GLib, Gio, Gtk

from openemux.core import cartridge_render
from openemux.core.library_search import parse_query, refinement
from openemux.core.game_metadata import default_name
from openemux.core.paths import display_text
from openemux.core.library_view import (
    ACHIEVEMENTS_COLUMN,
    DUMP_COLUMN,
    DEFAULT_ZOOM,
    TABLE_ART_CARTRIDGE,
    VIEW_MODE_CARTRIDGE,
    is_grid_view,
    list_thumb_size,
    normalize_table_art,
    normalize_view_mode,
    normalize_zoom,
    scale_length,
    scale_spacing,
)
from openemux.ui.card_layout import (  # noqa: F401  (re-exported)
    ACTIVATION_DEBOUNCE_US,
    CARTRIDGE_RENDER_SCALE,
    CARTRIDGE_SHADOW_PAD,
    cartridge_render_scale,
    CONSOLE_COVER_ASPECTS,
    DEFAULT_COVER_ASPECT,
    DEFAULT_ITEM_SIZE,
    FIXED_ITEM_WIDTH,
    GRID_MARGIN,
    GRID_SPACING,
    LIST_MARGIN,
    LIST_ROW_SPACING,
    FixedSizePicture,
    any_cartridge_frame,
    card_size_for,
    cartridge_frame_for,
    cartridge_frame_svg,
    columns_and_slack,
    cover_size_for_console,
    cover_size_for_width,
    FIT_WIDTH_STEP,
    fit_card_width,
    uniform_slot_size,
)
from openemux.ui import theme_css, theming
from openemux.ui.context_menu import dismiss_context_popover
from openemux.ui.grid_selection import GridSelection
from openemux.ui.grouped_scroll import GroupedScroll
from openemux.ui.rom_card import (  # noqa: F401  (re-exported)
    ART_UNRESOLVED,
    CardContext,
    RomEntry,
    FitRomItem,
    RomItem,
    entry_matches,
    item_for_widget,
    search_name_for,
)

logger = logging.getLogger(__name__)

#: Pages with more games than this filter incrementally (issue 906): the
#: predicate is Python, and 3000 of them in one keystroke is a visible stall.
INCREMENTAL_FILTER_THRESHOLD = 300

#: A page filled in slices (issue 1474) takes a row of entries at a time, as
#: many rows per idle callback as fit in this many milliseconds (one at
#: least), so input and frames get through in between. GTK builds a card for
#: every entry it lays out near the view -- a hundred on a console page -- the
#: moment the entry reaches the model, and that is what used to hold the
#: console switch for 300-500 ms.
FILL_SLICE_BUDGET_MS = 10

#: How a parsed query's change maps to what GTK has to re-check.
FILTER_CHANGES = {
    "same": Gtk.FilterChange.DIFFERENT,
    "stricter": Gtk.FilterChange.MORE_STRICT,
    "looser": Gtk.FilterChange.LESS_STRICT,
    "different": Gtk.FilterChange.DIFFERENT,
}

#: How many cards every grid in this process has built, for the probes and
#: the test book: a grouped page on a big library used to build one card per
#: ROM of every console within thirty rows of each group's anchor (issue 899).
_cards_built = 0


def _cell_value(game_info, achievements, identity=None):
    """A Table cell's text: the achievements column from the achievements
    (issue 1026), the Dump column from the dump check (issue 1211), every
    other column from the game's metadata."""
    if achievements is None and identity is None:
        return game_info.value if game_info is not None else None

    def value(path, field):
        if field == ACHIEVEMENTS_COLUMN and achievements is not None:
            return achievements.cell_text(path)
        if field == DUMP_COLUMN and identity is not None:
            return identity.cell_text(path)
        return game_info.value(path, field) if game_info is not None else ""

    return value


def cards_built():
    """The running count of cards built since the process started."""
    return _cards_built


#: How long a Big Picture grid waits for its width to settle before it
#: rebuilds its cards at a new size (issue 1000): a window drag allocates
#: every frame, and the cards are rebuilt once, at the end of it.
REFIT_DELAY_MS = 150

#: How many rows of games Big Picture keeps on screen at least: its cards
#: grow to fill the width, but never so tall that fewer show (issue 1527).
BIG_PICTURE_ROWS = 2


#: GTK's own default, for a display that does not say (issue 1040).
DEFAULT_DOUBLE_CLICK_MS = 400


def double_click_time_ms():
    """How long a click waits to see whether it is half of a double-click."""
    settings = Gtk.Settings.get_default()
    value = settings.get_property("gtk-double-click-time") if settings else 0
    return value if value and value > 0 else DEFAULT_DOUBLE_CLICK_MS


class RomGrid(Gtk.GridView):
    """The library grid: a GtkGridView over the page's ROMs.

    Virtualized on purpose (issue #219). The previous GtkFlowBox built one
    live widget per ROM -- roughly twenty widgets each -- and mapped every one
    of them, so opening "All consoles" on a few thousand games spent seconds
    building widgets before the first frame and then held a decoded texture
    per card for as long as the page existed. A GridView builds only what is
    on screen and re-binds those few cards as the view scrolls.

    What that costs, and where it is paid:

    * per-ROM state moved to ``RomEntry`` -- selection and the resolved
      artwork state would otherwise follow a recycled widget to another game;
    * filtering is a ``Gtk.FilterListModel`` over that model rather than a
      walk that hides child wrappers;
    * focus memory remembers the *entry*, and restores it through
      ``scroll_to``, because the widget it was on may be showing something
      else by then;
    * the rubber band reads the bounds of the cards that exist, which is
      sound because the band is drawn inside the viewport and everything the
      viewport shows is realized.
    """

    #: The widget a bound item is. GridSelection asks so it can tell a card
    #: from the empty page under the pointer without importing the card.
    card_class = RomItem

    #: One console's grid, not a page of several (see ui/grid_group.py).
    is_group = False

    def __init__(
        self,
        console,
        roms,
        on_launch_callback,
        on_toggle_favorite,
        on_reveal_in_files,
        on_choose_cover,
        on_remove_cover,
        is_favorite,
        has_local_cover,
        t,
        roms_dir,
        ui_settings=None,
        mixed_consoles=False,
        on_rename_rom=None,
        on_delete_rom=None,
        on_selection_changed=None,
        context_services=None,
        frame_color_for_rom=None,
        band_host=None,
        dormant=False,
        play_caption=None,
        has_auto_state=None,
        mixed_cartridges=False,
        accessible_caption=None,
        table_columns=(),
        column_groups=None,
        game_info=None,
        achievements=None,
        identity=None,
        on_open_callback=None,
        click_opens_details=None,
        table_art=None,
        title_chars=None,
        column_widths=None,
        fill_in_slices=False,
    ):
        # Before anything else: the GObject has to exist before this widget
        # can be configured. The model and the factory are attached at the
        # end, once everything they call back into is in place.
        super().__init__()
        self.console = console
        self.context_services = context_services
        self.mixed_consoles = mixed_consoles
        # Resolves a ROM's cartridge shell color (issue #79); None keeps every
        # card on the authored shell.
        self._frame_color_for_rom = frame_color_for_rom
        # Where the rubber band and the click-on-empty-space gesture live.
        # Normally the page's scroller, so a drag anywhere on the page starts
        # a band; a grid that shares its scroller with the other groups of a
        # mixed page (issue #384) hands its own widget instead, or the last
        # group to be mapped would take the gesture from all the others.
        self.band_host = band_host
        self.on_launch_callback = on_launch_callback
        # What a plain click on a card does (issue 1040): the game's details.
        # None keeps a click launching; so does ``click_opens_details()``
        # answering no, the user's choice read at every click (issue 1072).
        self.on_open_callback = on_open_callback
        self.click_opens_details = click_opens_details
        self._pending_open = 0
        self.roms_dir = roms_dir
        self.ui_settings = ui_settings or {}
        self.on_selection_changed = on_selection_changed
        # Whether the view holds its model. A dormant grid has let go of it,
        # so GTK keeps no card for it; it still measures as tall as its rows,
        # so the page around it keeps its height (issue 899). Set by
        # set_dormant; grouped pages start their grids asleep and wake the
        # ones that come near the viewport.
        self._awake = True
        # An unparented card measured for the row height and the card width
        # before any real card exists -- CSS applies to it as to the rest.
        self._probe = None
        self._measured_row_height = None
        # Where the page was scrolled to when the grid went to sleep.
        self._sleep_scroll = None
        self._restore_source = None
        # A grouped grid's sleep after an unmap, run once the unmap is over.
        self._unmap_sleep_source = None
        #: ``on_hidden(grid)``: who decides whether a console page that left
        #: the screen sleeps (issue 1050). None: it sleeps at once, as before.
        self.on_hidden = None
        # Coalesces the per-allocation promotion of the visible cards' fetches.
        self._promotion_pending = False
        # Focus memory: coming back from the sidebar restores this game. The
        # entry, not the widget -- the widget may be showing another game by
        # then (issue #219).
        self._focused_entry = None
        # One selection shared by every input method (issue #78), and the
        # rubber band that is another way of driving it (issue #238).
        self.selection = GridSelection(self, on_changed=on_selection_changed)
        # Coalesces the burst of artwork-state callbacks into one filter pass.
        self._artwork_filter_pending = False
        # Columns are recomputed from the viewport width; see _retune_columns.
        self._column_state = None
        self._measured_card_width = None
        # Big Picture sizes its cards from the width (issue 1000): how many
        # pixels wider than the zoom's card they are drawn, the card's width
        # at zero growth (the floor), and the rebuild waiting for the width
        # to settle.
        self._growth = 0
        self._min_card_width = None
        # ((viewport height, heading), widest card) from the last time the
        # height was asked about (issue 1527); see _max_fit_card_width.
        self._height_cap = None
        # The relayout waiting to measure the cells, and how many were asked.
        self._measure_source = None
        self._measure_attempts = 0
        # The (window height, view) this grid's cells were measured at.
        self._measured_for = None
        # (card size, the probe's height beyond that size).
        self._card_extra_for = None
        self._cap_source = None
        # The page scroller's adjustment whose page size is followed.
        self._watched_adjustment = None
        self._page_height_handler = None
        self._pending_growth = 0
        self._refit_source = None
        self._refitted = False
        # The game that had the focus when the cards were rebuilt, until its
        # new card is bound and takes it back.
        self._refocus_entry = None
        # The sleeping groups' resize after the page's width changed, waiting
        # for the width to settle; and whether the grid was torn down, which
        # the idle callbacks check before touching anything.
        self._siblings_source = None
        self._torn_down = False
        # (path, monotonic microseconds) of the last launch this grid started.
        self._last_activation = (None, 0)
        # The cards that exist right now, by the entry each is showing.
        self._bound = {}
        # Focus is followed from the window; see _watch_root_focus.
        self._focused_card = None
        self._focus_root = None
        self._root_focus_handler = None

        self.view_mode = normalize_view_mode(self.ui_settings.get("view_mode"))
        self.compact = not is_grid_view(self.view_mode)
        # Big Picture's grids fill the width with large cards instead of
        # leaving what the last column did not take as an empty strip
        # (issue 1000). A list row already spans the width.
        self._fit_width = bool(self.ui_settings.get("big_picture")) and not self.compact
        # Zoom scales the artwork and, with it, the gaps: bigger cards further
        # apart, smaller cards packed tighter -- the grid density the user is
        # really asking for when they zoom out.
        self.zoom = normalize_zoom(self.ui_settings.get("zoom", DEFAULT_ZOOM))
        # A custom theme's grid gap and card size (issue 1012), on top of the
        # zoom. Big Picture keeps its own couch sizes.
        metrics = {} if self.ui_settings.get("big_picture") else theme_css.layout_metrics(
            theming.current_paint().values
        )
        self._card_scale = 1.0 if self.compact else metrics.get("card_scale", 1.0)
        self._spacing = scale_spacing(
            LIST_ROW_SPACING if self.compact else metrics.get("grid_gap", GRID_SPACING),
            self.zoom,
        )
        # A cartridge composite carries its shadow in a transparent margin
        # (issue 903): the card grows by it on every side, and the gaps and
        # the edges give the same back, so the cartridges keep their place.
        # A page that mixes consoles in one grid may still draw cartridges
        # when it asks to ("Recently played", issue 942): each card draws its
        # own console's shell, fitted into the page's uniform slot (issue 996).
        self._mixed_cartridges = bool(mixed_consoles and mixed_cartridges)
        # A Table showing cartridges (issue 1039) draws each game's own
        # console shell in its thumbnail column, the way "Recently played"
        # does on its cards; a console with none drawn shows its cover.
        table_cartridges = self.compact and normalize_table_art(table_art) == TABLE_ART_CARTRIDGE
        if table_cartridges:
            self._mixed_cartridges = True
            cartridge_frame_path = any_cartridge_frame(
                (rom.get("console") for rom in roms), VIEW_MODE_CARTRIDGE
            )
        elif self._mixed_cartridges:
            cartridge_frame_path = any_cartridge_frame(
                (rom.get("console") for rom in roms), self.view_mode, compact=self.compact
            )
        else:
            cartridge_frame_path = cartridge_frame_for(
                console, self.view_mode, mixed_consoles=mixed_consoles, compact=self.compact
            )
        # A row keeps its thumbnail column: no shadow margin around it.
        self._shadow_pad = CARTRIDGE_SHADOW_PAD if cartridge_frame_path and not self.compact else 0
        self._spacing = max(0, self._spacing - 2 * self._shadow_pad)
        # GtkGridView has no row/column spacing of its own: the horizontal gap
        # comes from a cell being one gap wider than the card centred in it,
        # and the vertical gap from half of it on each card. The grid's own
        # margin gives back the half-gap that leaves at the four edges.
        self._card_margin = self._spacing // 2
        self._margin = max(
            0,
            (LIST_MARGIN if self.compact else GRID_MARGIN) - self._card_margin - self._shadow_pad,
        )

        # One fixed card size for the whole page, so the grid lays out on an
        # even lattice. The artwork is FIXED_ITEM_WIDTH at the zoom; Big
        # Picture may draw it wider, see _size_cards.
        self._base_artwork_width = scale_length(FIXED_ITEM_WIDTH * self._card_scale, self.zoom)
        cover_size = self._cover_size_for(cartridge_frame_path, self._base_artwork_width)
        self._card_size = card_size_for(cover_size, mixed_consoles, compact=self.compact)
        # The console's authored shell; per-ROM colors swap in a variant of it.
        self._base_frame_path = cartridge_frame_path
        # Shell colour -> frame path. The frames are shipped assets that do
        # not change while the app runs, so resolving each colour once per
        # grid spares every bind the two file probes and the frame stat
        # (issue 907).
        self._frame_by_color = {}

        self._card_ctx = CardContext(
            t=t,
            roms_dir=roms_dir,
            cover_size=cover_size,
            card_size=self._card_size,
            mixed_consoles=mixed_consoles,
            compact=self.compact,
            zoom=self.zoom,
            cartridge=bool(cartridge_frame_path),
            # 1x on a 1x display: the composite used to be 2x everywhere,
            # four times the pixels the card draws (issue 902).
            render_scale=cartridge_render_scale(self),
            shadow_pad=self._shadow_pad,
            # "2 h ago, 1 h 20 min played" under the title on the Recently
            # played page, and the resume badge on a game with an automatic
            # state (issue 910).
            play_caption=play_caption,
            accessible_caption=accessible_caption,
            has_auto_state=has_auto_state,
            fit_titles=bool(self.ui_settings.get("big_picture")),
            table_columns=table_columns,
            column_groups=column_groups,
            table_art=table_art,
            title_chars=title_chars,
            column_widths=column_widths,
            metadata_value=_cell_value(game_info, achievements, identity),
            # RetroAchievements on the cards (issue 1026); None when off.
            achievements=achievements.progress_for if achievements is not None else None,
            frame_for_rom=self._frame_path_for_rom,
            context_services=context_services,
            on_launch=self._launch_rom,
            on_open=self._open_rom if self.on_open_callback else None,
            on_cancel_open=self.cancel_pending_open,
            click_opens_details=click_opens_details,
            on_toggle_favorite=on_toggle_favorite,
            on_reveal_in_files=on_reveal_in_files,
            on_choose_cover=on_choose_cover,
            on_remove_cover=on_remove_cover,
            is_favorite=is_favorite,
            has_local_cover=has_local_cover,
            on_rename_rom=on_rename_rom,
            on_delete_rom=on_delete_rom,
            on_toggle_selection=self.selection.toggle_entry,
            on_artwork_state=self._on_entry_artwork_state,
        )

        # -- the model ------------------------------------------------------
        # Each entry's search text carries its metadata (issue 1023).
        # And its title, when the user gave it one (issue 1082).
        self._entries = [
            RomEntry(
                rom,
                game_info.search_text(rom.get("path", "")) if game_info is not None else "",
                game_info.value(rom.get("path", ""), "title") if game_info is not None else "",
            )
            for rom in roms
        ]
        self._by_path = {entry.path: entry for entry in self._entries}
        self._store = Gio.ListStore.new(RomEntry)
        # A page being switched to starts empty and takes its entries a row
        # at a time on the idle loop once it is on screen (issue 1474): GTK
        # builds the cards of the rows in view as soon as a model meets them,
        # and with every entry there from the start that happened inside the
        # click. The entries not in the store yet already count wherever a
        # page's size is asked (count, visible_entries); only GTK does not
        # see them yet.
        self._fill_source = None
        if fill_in_slices and self._entries:
            self._filled = 0
        else:
            self._filled = len(self._entries)
            self._store.splice(0, 0, self._entries)
        self._query = ()
        self._only_missing_artwork = False
        #: Big Picture's filter chips (issue 957): ``(key, predicate)`` or None.
        #: The key says when the predicate changed; the predicate takes a ROM.
        self._extra = None
        self._filter = Gtk.CustomFilter.new(self._match_entry)
        self._filtered = Gtk.FilterListModel(model=self._store, filter=self._filter)
        # Above a few hundred games the filter runs in slices on the idle
        # loop rather than in one go per keystroke (issue 906); the count
        # and the headers follow it through ``items-changed``.
        # Not while the page fills: a row left pending in the filter would
        # count nowhere, and would bind no card (issue 1474).
        self._sync_incremental_filter()
        self._visible_cache = None
        self._count_listeners = []
        self._filtered.connect("items-changed", self._on_filtered_changed)

        self.set_factory(self._new_factory())
        self._awake = not dormant
        if self._awake:
            self.set_model(Gtk.NoSelection(model=self._filtered))
        # Zeroes the theme's padding on the item wrappers, so a cell is exactly
        # the card and the gaps are exactly _spacing.
        self.add_css_class("rom-grid")
        self.set_margin_top(self._margin)
        self.set_margin_bottom(self._margin)
        self.set_margin_start(self._margin)
        self.set_margin_end(self._margin)
        # One column until the viewport is known. The default is seven, which
        # would lay the page out in a shape it is about to lose -- and bind a
        # screenful of cards for that shape first.
        self.set_max_columns(1)
        self.set_min_columns(1)
        # Big Picture: the cards are built at the size the last width called
        # for, so entering a console does not draw them small and then grow
        # them (issue 1000). A wrong guess is put right by the first layout.
        if self._fit_width and RomGrid._fit_viewport:
            self._size_cards(self._growth_for(RomGrid._fit_viewport - 2 * self._margin)[1])

        # Menu key / Shift+F10 opens the focused card's context menu, and
        # Return launches it: the keyboard counterparts of the pointer. Both
        # used to come free with GtkFlowBox's own child activation. Capture
        # phase: the cell wrapping a card is a GtkListItemWidget, whose own
        # binding takes Enter and Space on the way up and, with the cell not
        # activatable, drops them -- in the bubble phase this controller never
        # saw either key (issue 914).
        key = Gtk.EventControllerKey()
        key.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        key.connect("key-pressed", self._on_grid_key_pressed)
        self.add_controller(key)

        # A page switch replaces the whole grid. A context menu still up is
        # parented to a card that is about to be disposed, so close it while
        # its anchor is still alive (issue #275). "unmap" and not "unroot":
        # GtkWidget's unroot is a vfunc with no signal behind it, and
        # connecting to a name GObject does not know raises -- which is how
        # this took the whole grid down with it (issue #286).
        self.connect("map", self._on_map)
        self.connect("unmap", self._on_unmap)

    def _on_map(self, *_args):
        # Both want an ancestry that only exists once the grid is in a window.
        self._watch_root_focus()
        self.selection.attach()
        self._schedule_fill()
        # A console page coming back on screen gets its cards back; on a
        # grouped page that is the page's call, group by group, as it lays
        # them out.
        if not self._in_grouped_page():
            self.set_dormant(False)

    def _on_unmap(self, *_args):
        # A page the user left takes no more slices; coming back resumes them.
        self._stop_fill()
        self._unwatch_root_focus()
        dismiss_context_popover()
        # A click on a page the user has since left opens nothing.
        self.cancel_pending_open()
        # A page the user left keeps its entries and its scroll position, but
        # not its cards and their textures: ten console visits used to add
        # about 9 MB each and keep it for the life of the window (issue 900).
        if self._in_grouped_page():
            # A group is also unmapped when a search empties it, from inside
            # the filter's own change: dropping the model there aborts GTK
            # 4.22 (gtk_list_item_manager_clear_model). Once it is over, then
            # (issue 957, QA round 1).
            if self._unmap_sleep_source is None:
                self._unmap_sleep_source = GLib.idle_add(self._sleep_if_unmapped)
            return
        if self.on_hidden is not None:
            # The pages keep the cards of the consoles shown last: coming
            # back to one rebuilt every card, and the churn grew the heap on
            # every visit (issue 1050). They put it to sleep past a budget.
            self.on_hidden(self)
            return
        self.set_dormant(True)

    def _sleep_if_unmapped(self):
        self._unmap_sleep_source = None
        if not self.get_mapped():
            self.set_dormant(True)
        return GLib.SOURCE_REMOVE

    def _in_grouped_page(self):
        return isinstance(self.get_parent(), GroupedScroll)

    # -- dormancy ----------------------------------------------------------

    def is_dormant(self):
        return not self._awake

    def set_dormant(self, dormant):
        """Let go of the cards (``True``) or take the model back (``False``).

        GTK keeps up to thirty rows of cards alive around a grid's anchor
        however small the part of it on screen is, and with one grid per
        console on a grouped page that multiplied by the number of groups:
        "All" on a 3000-game library built 1843 cards for a viewport showing
        nine (issue 899). A grid that is nowhere near the viewport holds no
        model instead, so GTK tears its cards down, and it reports the height
        its rows would take so the page and its scrollbar do not move.

        A console page's grid does the same when its page is unmapped
        (issue 900) and takes its scroll position back on waking.
        """
        dormant = bool(dormant)
        if dormant == (not self._awake):
            return
        if dormant:
            # A card that never came back before the grid slept must not take
            # the focus whenever it is bound again.
            self._refocus_entry = None
            vadj = self.get_vadjustment()
            self._sleep_scroll = vadj.get_value() if vadj is not None else None
            self._awake = False
            # Tearing the cards down bumps every card's generation, so the
            # fetches still queued for them return before doing any work.
            self.set_model(None)
            return
        self._fit_while_asleep()
        self._awake = True
        self.set_model(Gtk.NoSelection(model=self._filtered))
        if not self._in_grouped_page() and self._sleep_scroll:
            # Attaching a model puts the view's anchor at the top. The page's
            # own scroll is restored at once, and once more after the layout
            # that the new model queues, in case GTK moved it meanwhile.
            self._restore_sleep_scroll()
            if self._restore_source is None:
                self._restore_source = GLib.idle_add(self._restore_sleep_scroll_idle)

    def _restore_sleep_scroll_idle(self):
        self._restore_source = None
        self._restore_sleep_scroll()
        return GLib.SOURCE_REMOVE

    def _restore_sleep_scroll(self):
        vadj = self.get_vadjustment()
        target = self._sleep_scroll
        if vadj is None or target is None or not self._awake:
            return
        target = max(0.0, min(target, vadj.get_upper() - vadj.get_page_size()))
        if abs(vadj.get_value() - target) >= 1:
            vadj.set_value(target)

    def _card_class(self):
        """Big Picture's cards keep their pinned width (issue 1534)."""
        return FitRomItem if self._fit_width else RomItem

    def _probe_card(self):
        """A card like the ones the factory builds, for measuring only."""
        if self._probe is None:
            self._probe = self._card_class()(self._card_ctx)
            self._probe.set_margin_top(self._card_margin)
            self._probe.set_margin_bottom(self._card_margin)
        return self._probe

    def _row_height(self):
        """How tall one row of cards is, margins included.

        Read off a card on screen when there is one, else off the probe:
        an unparented card measures exactly as a realized one does, CSS
        padding and all, so the height a dormant grid reports is the height
        it will take when it wakes.
        """
        if self._measured_row_height is None:
            card = next(iter(self._bound.values()), None) or self._probe_card()
            self._measured_row_height = card.measure(Gtk.Orientation.VERTICAL, -1)[1]
        return self._measured_row_height

    def _columns_for(self, for_size):
        """The column count a width calls for, as _retune_columns would set."""
        if self.compact:
            return 1
        if for_size is None or for_size < 0:
            if self._column_state:
                return self._column_state[0]
            if self._fit_width and RomGrid._fit_viewport:
                columns = self._growth_for(RomGrid._fit_viewport - 2 * self._margin)[0]
                return max(1, min(columns, len(self._entries) or 1))
            return 1
        if self._fit_width:
            columns = self._growth_for(for_size)[0]
        else:
            columns, _slack = columns_and_slack(
                for_size, self._card_allocation_width(), len(self._entries), spacing=self._spacing
            )
        return max(1, min(columns, len(self._entries) or 1))

    def _dormant_height(self, for_size):
        """The height the rows would take, with no card built to measure."""
        count = self.count()
        if count == 0:
            return 0
        rows = -(-count // self._columns_for(for_size))
        return rows * self._row_height()

    def teardown(self):
        """Let go of everything the page no longer shows (issue 900).

        A re-render used to replace the scroller's child and leave the old
        grid -- its cards, their textures, its entries and the selection --
        for the garbage collector to find the cycle. Dropping the model and
        the entries here returns the memory when the page is rebuilt.
        """
        self.set_dormant(True)
        if self._restore_source is not None:
            GLib.source_remove(self._restore_source)
            self._restore_source = None
        if self._refit_source is not None:
            GLib.source_remove(self._refit_source)
            self._refit_source = None
        if self._siblings_source is not None:
            GLib.source_remove(self._siblings_source)
            self._siblings_source = None
        if self._measure_source is not None:
            GLib.source_remove(self._measure_source)
            self._measure_source = None
        if self._cap_source is not None:
            GLib.source_remove(self._cap_source)
            self._cap_source = None
        self._unwatch_page_height()
        self._refocus_entry = None
        self._stop_fill()
        self._torn_down = True
        self._bound.clear()
        self._store.remove_all()
        self._entries = []
        self._by_path = {}
        self._visible_cache = None
        self._probe = None

    # -- filling in slices (issue 1474) ------------------------------------

    def is_filling(self):
        """Whether some of the page's entries are still on their way in."""
        return self._filled < len(self._entries)

    def _schedule_fill(self):
        if self.is_filling() and self._fill_source is None:
            # Below GTK's redraw and every input event: a frame and a key
            # press always get in between two slices.
            self._fill_source = GLib.idle_add(
                self._on_fill_idle, priority=GLib.PRIORITY_DEFAULT_IDLE
            )

    def _on_fill_idle(self):
        """While the grid is on screen: the next slice."""
        self._fill_step()
        if self.is_filling():
            return GLib.SOURCE_CONTINUE
        self._fill_source = None
        return GLib.SOURCE_REMOVE

    def _fill_step(self):
        if not self._awake:
            # A sleeping grid holds no model, so no card is built: the rest
            # goes in at once.
            self._fill_to(len(self._entries))
            return
        deadline = time.perf_counter() + FILL_SLICE_BUDGET_MS / 1000
        while self.is_filling():
            built = len(self._bound)
            self._fill_to(self._filled + self._columns_for(None))
            if len(self._bound) == built:
                # That row built no card: GTK lays out nothing this far from
                # the view yet, so the rest costs nothing either.
                self._fill_to(len(self._entries))
                return
            if time.perf_counter() >= deadline:
                return

    def _fill_to(self, end):
        """Put the entries up to ``end`` in the store, in one change."""
        end = min(end, len(self._entries))
        start = self._filled
        if end <= start:
            return
        self._filled = end
        self._visible_cache = None
        self._store.splice(start, 0, self._entries[start:end])
        if not self.is_filling():
            self._sync_incremental_filter()

    def _sync_incremental_filter(self):
        self._filtered.set_incremental(
            len(self._entries) > INCREMENTAL_FILTER_THRESHOLD and not self.is_filling()
        )

    def complete_fill(self):
        """Every entry in the store now, for whoever needs the whole page in GTK."""
        self._fill_to(len(self._entries))
        self._stop_fill()

    def _stop_fill(self):
        """No slice until the grid is on screen again (or ever, once full)."""
        if self._fill_source is not None:
            GLib.source_remove(self._fill_source)
            self._fill_source = None

    def _unfilled_matches(self):
        """The entries not in the store yet that the filter would let through."""
        if not self.is_filling():
            return []
        return [entry for entry in self._entries[self._filled :] if self._match_entry(entry)]

    # -- the model ---------------------------------------------------------

    def _match_entry(self, entry):
        """The filter predicate, run by GtkFilterListModel per entry."""
        extra = self._extra[1] if self._extra is not None else None
        return entry_matches(entry, self._query, self._only_missing_artwork, extra)

    def set_filter(self, query="", only_missing_artwork=False, extra=None):
        """Restrict the page to what the search and the artwork filter allow.

        The window decides *what* the filter is; matching happens here, over
        the model, because a virtualized grid has no widget to hide for a ROM
        that is off screen. ``query`` is the box's text; it is parsed into
        words here (issue 906), and a query that only grew tells GTK so, which
        re-checks the entries still showing instead of the whole page.
        """
        tokens = parse_query(query)
        only_missing = bool(only_missing_artwork)
        extra_key = extra[0] if extra is not None else None
        current_key = self._extra[0] if self._extra is not None else None
        if (tokens, only_missing, extra_key) == (self._query, self._only_missing_artwork, current_key):
            # Still re-seed: a card's artwork state may have settled since.
            self.sync_visible_selection()
            return
        change = refinement(self._query, tokens)
        if only_missing != self._only_missing_artwork:
            change = "stricter" if only_missing and change in ("same", "stricter") else "different"
        if extra_key != current_key:
            # The chips are any set: neither a refinement nor a relaxation.
            change = "different"
        self._query = tokens
        self._only_missing_artwork = only_missing
        self._extra = extra
        self._filter.changed(FILTER_CHANGES[change])
        if self.is_filling():
            # The entries still to come matched by the old query, and GTK says
            # nothing about entries it does not hold: the count and the
            # listeners are told here.
            self._on_filtered_changed()
        self.sync_visible_selection()

    def filter_pending(self):
        """How many entries an incremental filter has still to look at; 0 when settled."""
        return self._filtered.get_pending()

    def connect_count_changed(self, callback):
        """Call ``callback(grid)`` whenever the filter lets a different number through."""
        self._count_listeners.append(callback)

    def _on_filtered_changed(self, *_args):
        self._visible_cache = None
        for callback in self._count_listeners:
            callback(self)

    def entries(self):
        """Every ROM on this page, in model order."""
        return list(self._entries)

    def count(self):
        """How many ROMs this grid is showing -- what the filter lets through.

        The entries a page filling in slices has still to take count too: the
        title, the empty state and a grouped page's sections ask this while
        the first rows arrive.
        """
        if self.is_filling():
            # Cached with the visible list: a card asks it at every bind.
            return len(self.visible_entries())
        return self._filtered.get_n_items()

    def visible_entries(self):
        """The ROMs the filter currently lets through, in visual order."""
        if self._visible_cache is None:
            # While the page fills, the entries still to come follow the ones
            # in the store: those are a prefix of the page's order, so a
            # position names the same card before and after the fill.
            self._visible_cache = [
                self._filtered.get_item(index)
                for index in range(self._filtered.get_n_items())
            ] + self._unfilled_matches()
        return self._visible_cache

    def card_for(self, entry):
        """The card showing ``entry`` right now, or None when it is off screen."""
        return self._bound.get(entry)

    def card_at(self, position):
        """The card at ``position`` in the visible order, when it is realized."""
        visible = self.visible_entries()
        if not 0 <= position < len(visible):
            return None
        return self._bound.get(visible[position])

    def _position_of(self, entry):
        if entry is None:
            return None
        try:
            return self.visible_entries().index(entry)
        except ValueError:
            return None

    # -- the factory -------------------------------------------------------

    def _new_factory(self):
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._on_factory_setup)
        factory.connect("bind", self._on_factory_bind)
        factory.connect("unbind", self._on_factory_unbind)
        factory.connect("teardown", self._on_factory_teardown)
        return factory

    def _on_factory_setup(self, _factory, list_item):
        global _cards_built
        _cards_built += 1
        card = self._card_class()(self._card_ctx)
        # GtkGridView has no row spacing of its own, so the vertical gap is
        # half of it on each card. The horizontal gap comes from the cell
        # being one gap wider than the card centred in it.
        card.set_margin_top(self._card_margin)
        card.set_margin_bottom(self._card_margin)
        # Neither: GtkListItemWidget claims a press on the whole cell when it
        # is activatable or selectable, and the cell includes the gap around
        # the card -- which would swallow the press that starts a rubber band,
        # and the card's own click gesture with it. Selection and launching
        # are ours anyway; only focus is left to GTK.
        list_item.set_activatable(False)
        list_item.set_selectable(False)
        list_item.set_child(card)
        # A card stays bound when cards before it are filtered out, so what
        # depends on its place on screen -- the Table's stripe (issue 1059),
        # the screen reader's "item n of m" -- follows the position, not
        # just the bind. A notify on the item object, never a controller on
        # the recycled wrapper.
        list_item.connect("notify::position", self._on_item_position)

    def _on_factory_bind(self, _factory, list_item):
        self._bind_cell(list_item)

    def _bind_cell(self, list_item):
        card = list_item.get_child()
        entry = list_item.get_item()
        if card is None or entry is None:
            return
        card.bind(entry)
        # "item n of m" for a screen reader (issue 915): the position in the
        # filtered model, which is the order on screen.
        card.set_position_in_set(list_item.get_position(), self.count())
        self._stripe(list_item, card)
        self._bound[entry] = card
        if entry is self._refocus_entry:
            # Bound mid-layout: the grab waits for the layout to end.
            GLib.idle_add(self._finish_refocus, entry)
        if self._focused_card is card:
            # It kept the focus through the rebind, so this is where the user
            # stands now.
            self._focused_entry = entry

    def _on_item_position(self, list_item, _param):
        card = list_item.get_child()
        if card is None or card.entry is None:
            return
        if list_item.get_position() == Gtk.INVALID_LIST_POSITION:
            card.set_striped(False)
            return
        card.set_position_in_set(list_item.get_position(), self.count())
        self._stripe(list_item, card)

    @staticmethod
    def _stripe(list_item, card):
        """Rows 2, 4, 6... of the Table, counted in the order on screen."""
        position = list_item.get_position()
        card.set_striped(position != Gtk.INVALID_LIST_POSITION and position % 2 == 1)

    def _on_factory_unbind(self, _factory, list_item):
        card = list_item.get_child()
        if card is None:
            return
        entry = card.entry
        if entry is not None and self._bound.get(entry) is card:
            del self._bound[entry]
        card.unbind()

    def _on_factory_teardown(self, _factory, list_item):
        card = list_item.get_child()
        if card is not None:
            entry = card.entry
            if entry is not None and self._bound.get(entry) is card:
                del self._bound[entry]
            card.unbind()
        list_item.set_child(None)

    def _watch_root_focus(self, *_args):
        """Follow focus from the window, not from the cards.

        Focus lands on the list-item wrapper, which is the card's *parent*, so
        a controller on the card never sees it -- and one on the wrapper is not
        an option: GtkGridView recycles those, and adding a controller to one
        from the factory's bind handler crashes the item manager mid-layout
        (it walks tiles whose widgets it is still moving around). The window
        already publishes where focus is, and one signal on it covers every
        card this grid will ever build.

        Connected on map and dropped on unmap: the window outlives the grid,
        and a handler left on it would keep this grid, its cards and their
        textures alive for good -- the leak #218 was about, on a longer-lived
        object.
        """
        root = self.get_root()
        if root is None or self._root_focus_handler is not None:
            return
        self._focus_root = root
        self._root_focus_handler = root.connect(
            "notify::focus-widget", self._on_root_focus_changed
        )
        self._on_root_focus_changed(root, None)

    def _unwatch_root_focus(self):
        if self._root_focus_handler is not None and self._focus_root is not None:
            self._focus_root.disconnect(self._root_focus_handler)
        self._root_focus_handler = None
        self._focus_root = None
        self._focused_card = None

    def _on_root_focus_changed(self, root, _param):
        card = self.item_for_widget(root.get_focus())
        if card is not None and card.ctx is not self._card_ctx:
            card = None  # another page's grid; not ours to paint
        previous = self._focused_card
        if previous is not None and previous is not card:
            previous.set_focus_visual(False)
        self._focused_card = card
        if card is None:
            return
        if card.entry is not self._refocus_entry:
            # The user moved on before the rebuilt card came back.
            self._refocus_entry = None
        if card.entry is not None:
            self._focused_entry = card.entry
        card.set_focus_visual(True)
        # On a grouped page the scrolling is the page's, not this grid's: a
        # card focused off screen -- crossing into the next group, or walking
        # down a group taller than the window -- is brought in by the page.
        self._reveal_on_page(self._position_of(card.entry))

    def _reveal_on_page(self, position):
        """On a grouped page, scroll the page to card ``position``."""
        parent = self.get_parent()
        if position is not None and isinstance(parent, GroupedScroll):
            parent.reveal_position(self, position)

    # -- cartridge shells ----------------------------------------------------

    def _frame_path_for_rom(self, rom):
        """This ROM's shell: the console frame in the ROM's chosen color."""
        if not self._base_frame_path:
            return None
        if self._mixed_cartridges:
            return self._mixed_frame_path_for_rom(rom)
        if self._frame_color_for_rom is None:
            return self._base_frame_path
        color = self._frame_color_for_rom(rom)
        try:
            return self._frame_by_color[color]
        except KeyError:
            path = cartridge_frame_svg(rom["console"], color) or self._base_frame_path
            self._frame_by_color[color] = path
            return path

    def _mixed_frame_path_for_rom(self, rom):
        """The ROM's own console shell on a grid mixing consoles (issue 942).

        Never the grid's base frame, which is only the first console with a
        shell (issue 996): a console with no shell drawn gets ``None`` and its
        card shows the cover.
        """
        console = rom.get("console")
        color = self._frame_color_for_rom(rom) if self._frame_color_for_rom else None
        key = (console, color)
        try:
            return self._frame_by_color[key]
        except KeyError:
            path = cartridge_frame_svg(console, color) if color else None
            path = path or cartridge_frame_svg(console)
            self._frame_by_color[key] = path
            return path

    def custom_frame_ready(self, console, color):
        """A custom shell made in the background (issue 983) can be drawn now.

        The default shell that stood in for it was cached under its color;
        drop that and re-resolve the bound cards wearing the color.
        """
        self._frame_by_color.pop(color, None)
        self._frame_by_color.pop((console, color), None)
        if not self._base_frame_path or self._frame_color_for_rom is None:
            return 0
        redrawn = 0
        for entry, card in list(self._bound.items()):
            rom = entry.rom
            if rom.get("console") == console and self._frame_color_for_rom(rom) == color:
                card.set_cartridge_frame(self._frame_path_for_rom(rom))
                redrawn += 1
        return redrawn

    def refresh_rom_frame(self, rom):
        """Re-resolve one card's shell after its cartridge color changed.

        A ROM with no card on screen needs nothing done: the colour is read
        from the config when its card is next bound.
        """
        entry = self._by_path.get(str(rom.get("path", "")))
        if entry is None or not self._base_frame_path:
            return False
        card = self._bound.get(entry)
        if card is not None:
            card.set_cartridge_frame(self._frame_path_for_rom(entry.rom))
        return True

    def set_rom_launching(self, rom, launching):
        """Put one card into, or out of, the "Starting…" state (issue 904)."""
        entry = self._by_path.get(str(rom.get("path", "")))
        if entry is None:
            return False
        card = self._bound.get(entry)
        if card is not None:
            card.set_launching(launching)
        return True

    def roms(self):
        """Every game on this grid, in its order, filtered or not."""
        return [entry.rom for entry in self._entries]

    def refresh_rom_metadata(self, path, search_text, title=None):
        """A game's metadata changed (issue 1023): its search text and cells.

        ``title`` is its display title now (issue 1082; empty: its default
        name, the file's or an arcade set's title), or None to leave the name alone. Re-runs the filter only when
        a query is in, since that is the only thing the text decides.
        """
        entry = self._by_path.get(str(path))
        if entry is None:
            return False
        if title is not None:
            entry.display_name = display_text(title or default_name(entry.rom))
        entry.search_name = search_name_for(entry.display_name, entry.rom, search_text)
        card = self._bound.get(entry)
        if card is not None:
            if title is not None:
                card.sync_name()
                card._sync_accessible_description()
            card.sync_columns()
        if self._query:
            self._filter.changed(Gtk.FilterChange.DIFFERENT)
        return True

    def refresh_rom_achievements(self, path):
        """Re-read one card's achievements (issue 1026); off screen, the next bind does."""
        entry = self._by_path.get(str(path))
        if entry is None:
            return False
        card = self._bound.get(entry)
        if card is not None:
            card.sync_achievements()
            card.sync_columns()
        return True

    def refresh_achievements(self):
        """The cards whose progress changed in a refresh draw it again.

        In place, card by card (issue 1050): the others are left alone, and
        cards off screen read the cache when they are next bound.
        """
        for card in list(self._bound.values()):
            if card.achievements_stale():
                card.sync_achievements()
                card.sync_columns()

    def refresh_rom_play_state(self, rom):
        """Re-read one card's play caption and resume badge (issue 910).

        After a game ends: the automatic state it may have left and the time
        it added are what the card shows. Off screen, the next bind reads them.
        """
        entry = self._by_path.get(str(rom.get("path", "")))
        if entry is None:
            return False
        card = self._bound.get(entry)
        if card is not None:
            card.sync_play_state()
        return True

    def refresh_rom_artwork(self, rom, fade=False):
        """Re-fetch one card's artwork after a cover or label file changed."""
        entry = self._by_path.get(str(rom.get("path", "")))
        if entry is None:
            return False
        card = self._bound.get(entry)
        if card is not None:
            card._refresh_cover_after_change(fade=fade)
        else:
            # Off screen: forget what was resolved, so the next bind looks
            # the art up again rather than trusting the remembered path.
            entry.forget_artwork()
        return True

    # -- layout ------------------------------------------------------------

    def do_measure(self, orientation, for_size):
        if orientation == Gtk.Orientation.VERTICAL and not self._awake:
            # No cards to measure: the rows' height, from the row count the
            # width allows and a card measured off screen (issue 899).
            height = self._dormant_height(for_size)
            return height, height, -1, -1
        if orientation == Gtk.Orientation.VERTICAL and self.is_filling():
            # As tall as the whole page from the first slice on, so the
            # scrollbar and the groups below do not move while the rows
            # arrive (issue 1474).
            natural = self._measure_grid(orientation, for_size)[1]
            height = max(natural, self._dormant_height(for_size))
            return height, height, -1, -1
        minimum, natural, min_baseline, nat_baseline = self._measure_grid(orientation, for_size)
        if orientation == Gtk.Orientation.HORIZONTAL:
            # A width has no baseline, and GTK says so out loud when one is
            # reported. Chaining up through PyGObject hands back whatever was
            # in the out parameters, so they are cleared here.
            min_baseline = nat_baseline = -1
        return minimum, natural, min_baseline, nat_baseline

    def _measure_grid(self, orientation, for_size):
        if orientation == Gtk.Orientation.VERTICAL and 0 <= for_size < self._card_size[0]:
            # Asked how tall the page is at a width no card fits in -- which
            # the content stack does for a frame while it swaps pages.
            # GtkGridView divides that width between its columns and measures
            # every card for what is left, so a zero here becomes a screenful
            # of "needs at least 216" warnings and a negative for_size once the
            # card's padding comes off. -1 is the honest answer: the width is
            # not known yet.
            for_size = -1
        return Gtk.GridView.do_measure(self, orientation, for_size)

    def do_size_allocate(self, width, height, baseline):
        if width <= 0 or height <= 0:
            # A degenerate allocation, which the content stack hands out for a
            # frame while it swaps pages. GtkGridView divides its width by its
            # columns, so passing it on gives every card a zero-width cell and
            # a screenful of "needs at least 216" warnings; there is nothing to
            # lay out at this size, and the real allocation follows.
            return
        # Before the chain-up, so the cards are laid out on the column count
        # this width actually calls for. Deciding afterwards means GtkGridView
        # lays the page out twice, and the cards it built for the first shape
        # are allocated an empty cell on the way to the second.
        slack = self._retune_columns(width)
        Gtk.GridView.do_size_allocate(self, width - slack, height, baseline)
        self._queue_fetch_promotion()

    def _queue_fetch_promotion(self):
        """After a layout, move the on-screen cards' fetches to the front.

        GTK binds the rows it keeps around the anchor as well as the ones on
        screen, and the pool takes the fetches in arrival order, so after a
        zoom or a page switch the visible cards used to wait behind the rows
        below them (issue 899). Coalesced onto one idle per layout burst.
        """
        if self._promotion_pending or not self._bound:
            return
        self._promotion_pending = True
        GLib.idle_add(self._promote_visible_fetches)

    def _promote_visible_fetches(self):
        self._promotion_pending = False
        for card in self.visible_cards():
            card.promote_pending_fetch()
        return GLib.SOURCE_REMOVE

    def visible_cards(self):
        """The bound cards whose cell overlaps the grid's own allocation.

        A GtkGridView lays its cells out in viewport coordinates, so a cell
        is on screen when it overlaps ``[0, height)`` -- on a grouped page
        the allocation is the slice the page handed this grid, so the same
        test holds there.
        """
        height = self.get_height()
        if height <= 0:
            return []
        visible = []
        for card in list(self._bound.values()):
            wrapper = card.get_parent()
            if wrapper is None:
                continue
            ok, bounds = wrapper.compute_bounds(self)
            if not ok:
                continue
            top = bounds.get_y()
            if top + bounds.get_height() > 0 and top < height:
                visible.append(card)
        return visible

    def _retune_columns(self, width):
        """Pack the cards left-to-right with fixed gaps, like an icon view.

        GtkGridView splits its width evenly between its columns, so cards
        drift apart as the window widens unless the width divides evenly. The
        fix is to leave it nothing to spread: the number of columns that fit is
        computed here and the leftover returned, for the size-allocate to keep
        from GtkGridView, so the cards are laid out in exactly ``columns``
        cells of one card plus one gap.

        The leftover is worked out from every width anew and never becomes
        part of the grid's size request. As an end margin it outlived the
        width it was made for: in a window that got narrower than the margin
        the grid's own width was negative, and nothing worked it out again
        (issue 1495).
        """
        if self.compact or width <= 0:
            # One row per line, and the row itself absorbs the width.
            return 0
        if self._fit_width:
            columns, slack = self._fit_columns(width)
        else:
            columns, slack = columns_and_slack(
                width,
                self._card_allocation_width(),
                len(self._entries),
                spacing=self._spacing,
            )
        filled = max(1, min(columns, len(self._entries) or 1))
        self._column_state = (filled, slack)
        if filled == self.get_max_columns():
            return slack
        # Order matters: max_columns must never be asked to sit below
        # min_columns, which GTK refuses.
        if filled >= self.get_min_columns():
            self.set_max_columns(filled)
            self.set_min_columns(filled)
        else:
            self.set_min_columns(filled)
            self.set_max_columns(filled)
        # The page measured this grid with the columns it had. Deferred: this
        # runs from size-allocate, and a resize queued there is lost.
        GLib.idle_add(self.queue_resize)
        return slack

    def _card_allocation_width(self):
        """How wide a card really is, CSS padding included.

        ``_card_size`` is the artwork plus caption; the theme then adds the
        card's own padding on top, so laying columns out on the raw value packs
        them tighter than they fit and the grid wraps a column early.
        """
        if self._measured_card_width is None:
            # Off the probe before the first card exists: it measures as the
            # real thing, so the column count never has to change once a
            # card is built (which also keeps a dormant grid's height right).
            card = next(iter(self._bound.values()), None) or self._probe_card()
            self._measured_card_width = max(
                self._card_size[0], card.measure(Gtk.Orientation.HORIZONTAL, -1)[0]
            )
        return self._measured_card_width

    # -- Big Picture: cards sized from the width (issue 1000) ---------------

    #: The viewport width Big Picture's grids were last laid out in, so the
    #: next one is built at the size it will keep.
    _fit_viewport = None

    def _cover_size_for(self, frame_path, artwork_width):
        """The card's artwork slot for an artwork ``artwork_width`` wide.

        Per console it follows that console's box-art proportions; pages
        mixing consoles have no single shape to follow, so every card gets
        the same slot (issue 996). A cartridge's
        shape comes from the frame art itself, plus the shadow margin on
        every side -- since issue #384 a mixed page is one grid per console,
        so this reaches "All", "Favorites" and the collections too (#385).
        """
        if self.mixed_consoles:
            # Every card gets the same slot and its art, cover or cartridge,
            # is fitted into it standing on the slot's bottom edge (issue
            # 996); the cell no longer grows to the tallest shell.
            if artwork_width == self._base_artwork_width:
                slot_w, slot_h = uniform_slot_size(self.zoom)
                cover_size = (
                    max(1, round(slot_w * self._card_scale)),
                    max(1, round(slot_h * self._card_scale)),
                )
            else:
                cover_size = cover_size_for_width(self.console, artwork_width, mixed_consoles=True)
            if frame_path:
                cover_size = (
                    cover_size[0] + 2 * self._shadow_pad,
                    cover_size[1] + 2 * self._shadow_pad,
                )
        elif frame_path:
            frame = cartridge_render.load_frame(frame_path)
            width, height = frame.size_for_width(artwork_width)
            cover_size = (width + 2 * self._shadow_pad, height + 2 * self._shadow_pad)
        else:
            cover_size = cover_size_for_width(self.console, artwork_width)
        if self.compact:
            # Rows show the box art itself, never a cartridge: a frame drawn at
            # thumbnail size is an unreadable smudge.
            cover_size = list_thumb_size(cover_size, self.zoom)
        return cover_size

    def _min_card_allocation_width(self):
        """The card at the zoom's own size, padding included: Big Picture's floor."""
        if self._min_card_width is None:
            self._min_card_width = self._card_allocation_width() - self._growth
        return self._min_card_width

    def _growth_for(self, available):
        """``(columns, growth)`` for ``available`` pixels of cells."""
        return fit_card_width(
            max(0, available), self._min_card_allocation_width(), spacing=self._spacing,
            max_card_width=self._max_fit_card_width(),
        )

    #: ``{(window height, view mode): (inset, row extra)}`` the Big Picture
    #: grids share (issue 1527): what a grid adds around its rows, read off
    #: each awake grid at the top of its page once and used by every grid in
    #: the same view -- the sleeping groups of "All" and a page entered
    #: scrolled included, so they agree on the size -- until the window's
    #: height (and with it the mode's scale) changes. The extra is the most
    #: any grid measured: a cover taller than the zoom's frame makes its row
    #: taller, and every console's page must fit two of those.
    _fit_cell_metrics = None

    #: ``(viewport width, cell measures)`` the sleeping groups were last
    #: sized for; either changing resizes them.
    _fit_siblings_key = None

    def _cell_metrics(self):
        """``(top inset, row extra)``: what the grid adds around its rows.

        The inset is how far below the grid's top the first row starts (its
        margin and CSS padding); the extra, how much taller a row is than its
        card's pinned size (the card's padding, margins and title, the
        cell's own). Measured off the bound cards once per window height and
        view (``_fit_cell_metrics``); until then a gap stands in for the
        inset and the probe card for the extra.
        """
        root = self.get_root()
        key = (root.get_height() if root is not None else 0, self.view_mode)
        shared = RomGrid._fit_cell_metrics or {}
        if self._measured_for != key:
            measured = self._measure_cells()
            if measured is not None:
                self._measured_for = key
                # Only the current window height is kept.
                kept = {k: v for k, v in shared.items() if k[0] == key[0]}
                if key in kept:
                    measured = (min(kept[key][0], measured[0]), max(kept[key][1], measured[1]))
                if kept.get(key) != measured or kept != shared:
                    kept[key] = measured
                    RomGrid._fit_cell_metrics = shared = kept
                    # The page's other groups were sized on the guess.
                    self._schedule_siblings()
        if key not in shared:
            self._schedule_measure()
            return self._margin + self._spacing, self._card_extra()
        inset, extra = shared[key]
        return self._margin + inset, extra

    def _card_extra(self):
        """The probe card's height beyond its pinned size: the guess until cells are measured."""
        if self._card_extra_for is None or self._card_extra_for[0] != self._card_size:
            probe = self._probe_card()
            extra = max(0, probe.measure(Gtk.Orientation.VERTICAL, -1)[1] - self._card_size[1])
            self._card_extra_for = (self._card_size, extra)
        return self._card_extra_for[1]

    #: How many layouts a grid asks for while it waits to measure its cells.
    MEASURE_ATTEMPTS = 5

    def _schedule_measure(self):
        """Lay the grid out again shortly, to measure the cells it binds meanwhile.

        The cards are bound after the layout that wanted their measures, and
        nothing lays the grid out again on its own; a few tries at most, so
        a grid with nothing to measure does not loop.
        """
        if self._measure_source is not None or self._measure_attempts >= self.MEASURE_ATTEMPTS:
            return
        self._measure_attempts += 1
        self._measure_source = GLib.timeout_add(REFIT_DELAY_MS, self._run_measure)

    def _run_measure(self):
        self._measure_source = None
        if not self._torn_down:
            self.queue_resize()
        return GLib.SOURCE_REMOVE

    def _measure_cells(self):
        """``(inset, row extra)`` off the bound cards, or None when they cannot tell.

        Only while the grid shows its top row, where the first row sits right
        under the padding, and only off cards built at the current size: one
        still at an old size reads the old height. The extra is a cell's
        height less its card's pinned height, the most of them: a cell is as
        tall as its row's tallest card, and a cover taller than the zoom's
        frame makes its whole row taller.
        """
        vadjustment = self.get_vadjustment()
        if vadjustment is not None and vadjustment.get_value() > 0:
            return None
        tops, extras = [], []
        for card in self._bound.values():
            wrapper = card.get_parent()
            if (wrapper is None or wrapper.get_height() <= 0 or card.get_height() <= 0
                    or card.card_size != self._card_size):
                continue
            ok, bounds = wrapper.compute_bounds(self)
            if ok:
                tops.append(bounds.get_y())
                extras.append(wrapper.get_height() - self._card_size[1])
        if not tops:
            return None
        return max(0, int(min(tops))), max(0, max(extras))

    def _max_fit_card_width(self):
        """The widest card that leaves ``BIG_PICTURE_ROWS`` rows on screen (issue 1527).

        Grown to fill the width, a card on a wide page was so tall that one
        row filled the screen. The visible height is the scroller's: a whole
        number of rows of this height (CSS padding and the gaps included, and
        in "All" the group's heading too) has to fit in it. None while the
        page has no height yet, which leaves the width alone to decide.
        """
        scroller = self.get_ancestor(Gtk.ScrolledWindow)
        self._watch_page_height(scroller)
        height = scroller.get_height() if scroller is not None else 0
        if height <= 0:
            return None
        heading = 0
        parent = self.get_parent()
        if isinstance(parent, GroupedScroll):
            heading = parent.header_height(self)
        inset, extra = self._cell_metrics()
        key = (height, heading, inset, extra)
        if self._height_cap is not None and self._height_cap[0] == key:
            return self._height_cap[1]
        min_width = self._min_card_allocation_width()
        budget = (height - heading - inset) // BIG_PICTURE_ROWS - extra
        step = FIT_WIDTH_STEP
        base = self._base_artwork_width

        def fits(steps):
            artwork = base + steps * step
            cover = self._cover_size_for(self._base_frame_path, artwork)
            return card_size_for(cover, self.mixed_consoles, compact=self.compact)[1] <= budget

        # The narrowest card considered is a quarter of the zoom's: a window
        # too short even for that keeps it, and scrolls.
        low = -((base - base // 4) // step)
        high = max(0, (height * 4) // step)
        if not fits(low):
            best = low
        else:
            while low < high:
                middle = (low + high + 1) // 2
                if fits(middle):
                    low = middle
                else:
                    high = middle - 1
            best = low
        cap = min_width + best * step
        previous = self._height_cap
        self._height_cap = (key, cap)
        if previous is not None and previous[1] != cap:
            # Asked for from a measure, not only a layout: lay out again so
            # the cards take it, and the page's other groups theirs.
            self._schedule_measure_relayout()
        return cap

    def _watch_page_height(self, scroller):
        """Follow the page's height: the grid's own size does not change with it.

        A taller or shorter page (the header's row reflowing, the window
        resized) reaches the scroller's page size, never this grid's
        allocation, so without this the cap would stay the one for the old
        height.
        """
        adjustment = scroller.get_vadjustment() if scroller is not None else None
        if adjustment is self._watched_adjustment:
            return
        self._unwatch_page_height()
        if adjustment is not None:
            self._watched_adjustment = adjustment
            self._page_height_handler = adjustment.connect(
                "notify::page-size", lambda *_a: self._schedule_measure_relayout()
            )

    def _unwatch_page_height(self):
        if self._watched_adjustment is not None:
            self._watched_adjustment.disconnect(self._page_height_handler)
        self._watched_adjustment = None
        self._page_height_handler = None

    def _schedule_measure_relayout(self):
        """A new height cap: this grid and its page's groups lay out again."""
        if self._cap_source is None:
            self._cap_source = GLib.idle_add(self._run_cap_relayout)

    def _run_cap_relayout(self):
        self._cap_source = None
        if not self._torn_down:
            self.queue_resize()
            self._fit_while_awake()
            self._schedule_siblings()
        return GLib.SOURCE_REMOVE

    def _fit_columns(self, available):
        """Big Picture's ``(columns, slack)``, and the cards resized to match.

        A full row leaves no slack: GtkGridView splits the width evenly
        between its columns, so the few pixels the growth's step leaves over
        go to the gaps, and the last column ends a margin away from the edge,
        like the first starts. A page with fewer games than columns keeps its
        cards at the size a full one would have and leaves the rest empty, as
        the desktop does.
        """
        columns, growth = self._growth_for(available)
        viewport = available + 2 * self._margin
        # The sleeping groups follow the width, and the cells' measures the
        # height cap is worked out from (issue 1527).
        siblings_key = (viewport, RomGrid._fit_cell_metrics)
        if viewport != RomGrid._fit_viewport or siblings_key != RomGrid._fit_siblings_key:
            RomGrid._fit_viewport = viewport
            RomGrid._fit_siblings_key = siblings_key
            self._schedule_siblings()
        if growth != self._growth:
            self._schedule_refit(growth)
        elif self._refit_source is not None:
            # Back to the size the cards already have: nothing to rebuild.
            GLib.source_remove(self._refit_source)
            self._refit_source = None
        # Until the rebuild, the cards are as wide as they are now: a window
        # that shrank lays them out in the columns they still fit in, never
        # in more than the width has room for.
        cell = self._min_card_allocation_width() + max(growth, self._growth) + self._spacing
        columns = max(1, min(columns, available // cell))
        count = len(self._entries) or 1
        if count >= columns:
            return columns, 0
        return columns, max(0, available - count * cell)

    def _fit_while_asleep(self):
        """Size a sleeping grid's cards for the page's width, with none to rebuild.

        The groups of "All" below the window sleep, and are measured with no
        width to go by; they share the page's, though, so they take the size
        the last laid-out grid found, and wake at it.
        """
        if not self._fit_width or self._awake or not RomGrid._fit_viewport:
            return
        growth = self._growth_for(RomGrid._fit_viewport - 2 * self._margin)[1]
        if growth != self._growth:
            self._size_cards(growth)

    def _fit_while_awake(self):
        """Rebuild an awake grid's cards if its height cap moved their size (issue 1527).

        Asked for directly, not through a relayout: a grid whose width did
        not change is not necessarily allocated again, and the new cap
        would wait for the next resize.
        """
        if not self._fit_width or not self._awake or not RomGrid._fit_viewport:
            return
        growth = self._growth_for(RomGrid._fit_viewport - 2 * self._margin)[1]
        if growth != self._growth:
            self._schedule_refit(growth)
        self.queue_resize()

    def _schedule_siblings(self):
        """Resize the page's sleeping groups once the width stops changing.

        Debounced like the rebuild: a window drag changes the width every
        frame, and each pass re-measures and re-lays out the whole page.
        """
        if self._siblings_source is not None:
            GLib.source_remove(self._siblings_source)
        self._siblings_source = GLib.timeout_add(
            REFIT_DELAY_MS if self._refitted else 0, self._fit_sleeping_siblings
        )

    def _fit_sleeping_siblings(self):
        """The page's width changed: its sleeping groups take the new size.

        Here and not while the page measures them: a measure must only read.
        """
        self._siblings_source = None
        if self._torn_down:
            return GLib.SOURCE_REMOVE
        parent = self.get_parent()
        if isinstance(parent, GroupedScroll):
            for grid in parent.grids():
                if grid is not self and isinstance(grid, RomGrid):
                    grid._fit_while_asleep()
                    # An awake one takes its new height cap (issue 1527).
                    grid._fit_while_awake()
            parent.queue_resize()
        return GLib.SOURCE_REMOVE

    def _schedule_refit(self, growth):
        """Rebuild the cards at ``growth`` once the width stops changing.

        Deferred in any case: this runs from size-allocate, and rebuilding
        the cards there re-enters the allocation. The first one runs on the
        next idle -- a grid built at a guessed size should not linger at it
        -- the later ones wait for a window drag to end.
        """
        self._pending_growth = growth
        if self._refit_source is not None:
            GLib.source_remove(self._refit_source)
        self._refit_source = GLib.timeout_add(
            REFIT_DELAY_MS if self._refitted else 0, self._run_refit
        )

    def _run_refit(self):
        self._refit_source = None
        self._refitted = True
        self.refit(self._pending_growth)
        return GLib.SOURCE_REMOVE

    def _size_cards(self, growth):
        """Size every card ``growth`` pixels wider than the zoom's card.

        The context is changed in place: a card tells this grid's cards from
        another page's by it (_on_root_focus_changed).
        """
        min_width = self._min_card_allocation_width()
        self._growth = growth
        cover_size = self._cover_size_for(self._base_frame_path, self._base_artwork_width + growth)
        self._card_size = card_size_for(cover_size, self.mixed_consoles, compact=self.compact)
        self._card_ctx.cover_size = cover_size
        self._card_ctx.card_size = self._card_size
        # Measured again off the new size, the floor kept.
        self._min_card_width = min_width
        self._measured_card_width = None
        self._measured_row_height = None
        self._probe = None

    def refit(self, growth):
        """Rebuild the cards ``growth`` pixels wider, the user kept in place.

        The cards pin their size when they are built, so a new size means
        new cards: a new factory makes GtkGridView build them again. The
        focused game gets the focus back, and a page with nothing focused
        keeps the row at the top of the window.
        """
        if growth == self._growth:
            return False
        had_focus = self._focused_card is not None
        anchor = None if self._in_grouped_page() else self._scroll_anchor()
        self._size_cards(growth)
        self.set_factory(self._new_factory())
        self._column_state = None
        self.queue_resize()
        if had_focus and self._focused_entry is not None:
            self._refocus_entry = self._focused_entry
            GLib.idle_add(self._refocus_after_refit, self._focused_entry)
        elif anchor is not None:
            GLib.idle_add(self._restore_anchor, anchor)
        return True

    def _scroll_anchor(self):
        """``(first visible position, fraction of its row scrolled past)``."""
        vadj = self.get_vadjustment()
        if vadj is None or vadj.get_value() <= 0:
            return None
        row = self._row_height()
        if row <= 0:
            return None
        rows, fraction = divmod(vadj.get_value(), row)
        columns = self._column_state[0] if self._column_state else 1
        return int(rows) * columns, fraction / row

    def _restore_anchor(self, anchor):
        if self._torn_down:
            return GLib.SOURCE_REMOVE
        position, fraction = anchor
        vadj = self.get_vadjustment()
        if vadj is not None:
            # The relayout that sets the columns again may not have run yet:
            # then they are the ones the width calls for, not one.
            columns = (
                self._column_state[0] if self._column_state
                else self._columns_for(self.get_width())
            )
            target = (position // columns + fraction) * self._row_height()
            vadj.set_value(max(0.0, min(target, vadj.get_upper() - vadj.get_page_size())))
        return GLib.SOURCE_REMOVE

    def _refocus_after_refit(self, entry):
        """Give the focus back to ``entry``'s card, once there is one.

        The new factory builds the cards on the next layout, which may come
        after this idle: then the card takes the focus when it is bound.
        """
        position = None if self._torn_down else self._position_of(entry)
        if position is None:
            self._refocus_entry = None
            return GLib.SOURCE_REMOVE
        if self._take_focus_back(entry):
            self._refocus_entry = None
        else:
            self._refocus_entry = entry
            self.scroll_to(position, Gtk.ListScrollFlags.NONE, None)
        return GLib.SOURCE_REMOVE

    def _finish_refocus(self, entry):
        if self._refocus_entry is entry:
            self._refocus_entry = None
            self._take_focus_back(entry)
        return GLib.SOURCE_REMOVE

    def _take_focus_back(self, entry):
        """Focus ``entry``'s card and follow it, as if the user had moved there.

        GTK keeps the focus on the cell when its card is replaced, so the
        window may not announce a change: the card that wears the focus ring
        is looked up again here.
        """
        if not self._grab_focus_on(entry):
            return False
        if self._focus_root is not None:
            self._on_root_focus_changed(self._focus_root, None)
        return True

    # -- keyboard / gamepad focus -----------------------------------------

    def _launch_rom(self, rom):
        """Start a game, once per click.

        Activation is on a single click, so a double-click asks twice. The
        second launch is correctly refused -- but the refusal is an error
        toast, so anyone who habitually double-clicks got "a game is already
        running" on every launch (issue #236).
        """
        if rom is None or not self.on_launch_callback:
            return
        # Enter, the pad, or a click while clicks play (issue 1072): a click
        # still waiting to open the details gives way to the game; the
        # debounce below keeps a double-click from starting it twice.
        self.cancel_pending_open()
        path = rom.get("path")
        now = GLib.get_monotonic_time()
        if self._is_repeat_activation(path, now):
            return
        self._last_activation = (path, now)
        self.on_launch_callback(rom)

    def _open_rom(self, rom, at_once=False):
        """A click: the game's details, once a double-click is ruled out.

        Opening at once would put the modal dialog under the second click of
        a double-click, where it could land on one of its buttons (issues
        1040, 1072). So a single click waits for the system's double-click
        time; a key in between cancels it, a click on another game replaces
        it, and the second click of a double-click (``at_once``) opens them
        straight away. The card only calls this for a game it is showing.
        Big Picture has no double-click to wait for: its click opens its own
        page at once.
        """
        self.cancel_pending_open()
        win = getattr(self.context_services, "win", None)
        if at_once or getattr(win, "_big_picture", False):
            self.on_open_callback(rom)
            return
        self._pending_open = GLib.timeout_add(
            double_click_time_ms(), self._open_pending, rom
        )

    def _open_pending(self, rom):
        self._pending_open = 0
        self.on_open_callback(rom)
        return GLib.SOURCE_REMOVE

    def cancel_pending_open(self):
        """Drop a click still waiting to open the details."""
        if self._pending_open:
            GLib.source_remove(self._pending_open)
            self._pending_open = 0

    def _is_repeat_activation(self, path, now):
        """Whether this activation is the second half of a double-click."""
        last_path, last_at = self._last_activation
        return last_path == path and (now - last_at) < ACTIVATION_DEBOUNCE_US

    def _on_grid_key_pressed(self, _controller, keyval, _keycode, state):
        is_menu_key = keyval == Gdk.KEY_Menu or (
            keyval == Gdk.KEY_F10 and state & Gdk.ModifierType.SHIFT_MASK
        )
        enter = keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_ISO_Enter)
        # Alt+Return opens the game's details (issue 913).
        details = enter and bool(state & Gdk.ModifierType.ALT_MASK)
        launches = (
            enter or keyval in (Gdk.KEY_space, Gdk.KEY_KP_Space)
        ) and not (
            state
            & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK | Gdk.ModifierType.ALT_MASK)
        )
        if not (is_menu_key or launches or details):
            return False
        root = self.get_root()
        card = self.item_for_widget(root.get_focus()) if root else None
        if card is None or card.entry is None:
            return False
        # A click still waiting to open the details gives way to the key.
        self.cancel_pending_open()
        if is_menu_key:
            card.show_context_menu()
        elif details:
            card.open_details()
        else:
            self._launch_rom(card.rom)
        return True

    @staticmethod
    def item_for_widget(widget):
        """The RomItem for ``widget``, whether it is inside one or wraps one."""
        return item_for_widget(widget)

    def has_focus_memory(self):
        """Whether this grid remembers a card the user was last on.

        A grouped page asks each of its grids in turn, so coming back from the
        sidebar lands in the group the user actually left (issue #384).
        """
        return self._focused_entry is not None

    def focus_first_card(self):
        return self._focus_position(0)

    def focus_last_card(self):
        """The last card the filter lets through; for entering from below."""
        return self._focus_position(len(self.visible_entries()) - 1)

    def focus_restore(self):
        """Focus the last card the user was on, else the first one."""
        position = self._position_of(self._focused_entry)
        if position is not None and self._focus_position(position):
            return True
        return self.focus_first_card()

    def remember_path(self, path):
        """Make the ROM at ``path`` the card ``focus_restore`` comes back to.

        Big Picture's details page may have walked to another game with LB
        and RB (issue 975); back on the games, every focus pass -- the idle
        one and the one after the slide -- must land on that game, so it
        goes into the grid's own memory rather than a one-shot request.
        False, and the memory untouched, when the grid does not show it.
        """
        for entry in self.visible_entries():
            if entry.rom.get("path") == path:
                self._focused_entry = entry
                return True
        return False

    def forget_focus(self):
        """Drop the remembered card: another group of the page has it now."""
        self._focused_entry = None

    def _focus_position(self, position):
        """Focus the card at ``position``, scrolling it into view if need be.

        A card that is off screen has no widget to grab -- that is the whole
        point of a virtualized grid -- so the view is asked to bring it in and
        take the focus with it, and the grab is retried once the item exists.
        """
        visible = self.visible_entries()
        if not 0 <= position < len(visible):
            return False
        entry = visible[position]
        if position >= self._filtered.get_n_items():
            # Not in the store yet, and GTK can only scroll to what it has:
            # just far enough, which for the first card is one entry.
            self._fill_to(self._entries.index(entry) + 1)
        if self._grab_focus_on(entry):
            return True
        # A sleeping group has nothing to scroll to; it wakes here and the
        # page reveal below keeps it awake.
        self.set_dormant(False)
        self._reveal_on_page(position)
        self.scroll_to(position, Gtk.ListScrollFlags.FOCUS, None)
        GLib.idle_add(self._grab_focus_when_realized, entry)
        return True

    def _grab_focus_on(self, entry):
        card = self._bound.get(entry)
        wrapper = card.get_parent() if card is not None else None
        if wrapper is None:
            return False
        return wrapper.grab_focus()

    def _grab_focus_when_realized(self, entry):
        """One retry, once the scroll has built the card. Never repeats."""
        self._grab_focus_on(entry)
        return False

    # -- selection ---------------------------------------------------------
    #
    # Mouse, keyboard and gamepad all drive the pure SelectionModel
    # (core/selection.py) through GridSelection, which maps entries to indices
    # over the *visible* ones and paints whichever of them has a card on
    # screen. These stay here because the window and the navigation
    # controller call them on the grid.

    def selected_roms(self):
        return self.selection.selected_roms()

    def clear_selection(self):
        self.selection.clear()

    def select_all(self):
        self.selection.select_all()

    def toggle_select_all(self):
        self.selection.toggle_select_all()

    def sync_visible_selection(self):
        self.selection.sync_visible()

    def extend_selection_to(self, item, additive=False):
        self.selection.extend_to(item, additive=additive)

    def begin_range_from(self, item):
        self.selection.begin_range_from(item)

    def toggle_item(self, item):
        self.selection.toggle_item(item)

    def select_item(self, item):
        self.selection.select_item(item)

    def note_cursor(self, item, keep_anchor=False):
        self.selection.note_cursor(item, keep_anchor=keep_anchor)

    def bound_cards(self):
        """``(entry, card)`` for every card currently on screen.

        The grid recycles cards, so this is a screenful, not the library --
        which is exactly the set the rubber band measures against.
        """
        return list(self._bound.items())

    def _on_entry_artwork_state(self, _entry):
        """A ROM resolved its artwork state; the filter may need re-applying.

        Coalesced onto one idle pass: a page of cards resolves as a burst and
        re-filtering per card would walk the whole page N times (#127).
        """
        if self._artwork_filter_pending:
            return
        self._artwork_filter_pending = True
        GLib.idle_add(self._flush_artwork_filter)

    def _flush_artwork_filter(self):
        self._artwork_filter_pending = False
        if self._only_missing_artwork:
            self._filter.changed(Gtk.FilterChange.DIFFERENT)
            self.sync_visible_selection()
        win = getattr(self.context_services, "win", None)
        if win is not None and hasattr(win, "apply_library_filters"):
            win.apply_library_filters()
        return False

    def do_snapshot(self, snapshot):
        Gtk.GridView.do_snapshot(self, snapshot)
        self.selection.draw(snapshot)
