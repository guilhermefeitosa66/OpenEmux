"""How big a ROM card is, and the shell it is drawn in.

Pure geometry plus one widget: the aspect ratio of every console's box art,
the card size those imply, how many of them fit a viewport, and the cartridge
SVG a card is framed with. `ui/grid.py` was 2,200 lines with all of this at
the top of it (issue #238); it is what both the card and the grid measure
themselves against, and what the Artwork tab sizes its cover preview with.
"""

import weakref

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, Pango

from openemux.core import cartridge_render
from openemux.core.library_view import (
    DEFAULT_ZOOM,
    LIST_ROW_MIN_WIDTH,
    clamp_table_width,
    renders_cartridge,
    scale_length,
)

# The composite used to be rendered at twice the logical card size on every
# monitor, so it stayed sharp on HiDPI -- and held four times the pixels the
# card draws everywhere else (issue 902). The scale now follows the display:
# this is the fallback for a widget that cannot say.
CARTRIDGE_RENDER_SCALE = 1


def cartridge_render_scale(widget):
    """The composite scale for ``widget``: 1 on a 1x display, 2 on a 2x one.

    An unrealized widget answers with the display's largest monitor scale,
    which is the right guess for a grid built before its window shows.
    """
    try:
        scale = int(widget.get_scale_factor())
    except Exception:  # noqa: BLE001 - a widget with no display to ask
        return CARTRIDGE_RENDER_SCALE
    return max(1, scale)

DEFAULT_ITEM_SIZE = (200, 200)
FIXED_ITEM_WIDTH = 200

#: The one slot every card of a grid mixing consoles is fitted into
#: ("Recently played", issue 996), at zoom 1. Wide shells fill its width,
#: tall ones its height, so the cell no longer depends on which consoles the
#: page happens to mix.
UNIFORM_SLOT_SIZE = (200, 175)

#: The transparent margin a cartridge composite carries on every side for
#: its baked shadow (issue 903), in logical pixels. The card's picture slot
#: grows by it, and the grid gives the same back on the gaps and the edges,
#: so the cartridges sit where they always did.
CARTRIDGE_SHADOW_PAD = cartridge_render.SHADOW_PAD

#: Gap between cards, and the grid's padding inside the viewport.
#: How long after a launch the same card's activation is treated as the
#: second half of a double-click rather than a new launch (issue #236).
ACTIVATION_DEBOUNCE_US = 500_000

GRID_SPACING = 24
GRID_MARGIN = 28

#: The same, for the compact list: rows sit close together and closer to the
#: edges, like a file manager's list view.
LIST_ROW_SPACING = 4
LIST_MARGIN = 12

# Box art proportions (width / height) per console, so a card matches the shape
# of the artwork it holds instead of forcing every console into a square.
# Measured as the median of libretro Named_Boxarts samples per system (~30
# scans each), which is where synced covers come from.
DEFAULT_COVER_ASPECT = 1.0
CONSOLE_COVER_ASPECTS = {
    "A2600": 0.73,
    "A5200": 0.73,
    "A7800": 0.73,
    # Arcade box art is the flyer (issue 1142): 0.72, the median of 30
    # libretro FBNeo Named_Boxarts.
    "ARCADE": 0.72,
    "CV": 0.73,
    "FC": 0.73,
    "FDS": 0.98,
    "GB": 1.00,
    "POKEMINI": 0.98,
    "GBA": 1.00,
    "GBC": 1.00,
    "GC": 0.71,
    # Measured on the Android side (issue 1511): the keep case's insert.
    "WII": 0.71,
    "GG": 0.71,
    "INTV": 0.72,
    "LYNX": 1.12,
    "MCD": 0.71,
    "MD": 0.70,
    "N64": 1.37,
    "NDS": 1.11,
    # Measured for the Android app on 60 covers (issue 1391).
    "N3DS": 1.13,
    "NGP": 0.88,
    "O2": 0.74,
    "PCE": 1.03,
    "PCECD": 1.00,
    "PS": 1.00,
    # The DVD keep case's front insert, measured for the Android app on 60
    # covers (issue 1414).
    "PS2": 0.71,
    "PSP": 0.58,
    "S32X": 0.73,
    "SATURN": 1.00,
    "DC": 1.00,
    "SFC": 1.41,
    "SG1000": 0.73,
    "SMS": 0.71,
    "VB": 1.00,
    "VECTREX": 0.74,
    "WS": 0.81,
}


def cover_size_for_width(console, width, mixed_consoles=False):
    """The box-art size for an artwork ``width``, at the console's proportions.

    A page mixing consoles has no single shape to follow, so it gets the
    uniform slot's proportions (issue 996). Big Picture asks for widths the
    zoom levels never give (issue 1000); the desktop goes through
    ``cover_size_for_console`` and ``uniform_slot_size``.
    """
    width = max(1, int(width))
    if mixed_consoles:
        slot_w, slot_h = UNIFORM_SLOT_SIZE
        return width, max(1, int(round(width * slot_h / slot_w)))
    aspect = CONSOLE_COVER_ASPECTS.get(console, DEFAULT_COVER_ASPECT)
    height = int(round(width / aspect)) if aspect > 0 else width
    return width, max(1, height)


def cover_size_for_console(console, zoom=DEFAULT_ZOOM):
    """Card size for a console when no cartridge frame is drawn."""
    return cover_size_for_width(console, scale_length(FIXED_ITEM_WIDTH, zoom))


def default_item_size(zoom=DEFAULT_ZOOM):
    """The uniform square box pages that mix consoles lay their covers in."""
    return scale_length(DEFAULT_ITEM_SIZE[0], zoom), scale_length(DEFAULT_ITEM_SIZE[1], zoom)


def card_size_for(cover_size, mixed_consoles=False, compact=False):
    """Full card size for a cover: the artwork plus the caption below it.

    The grid needs this to lay out its columns and the card needs it to pin its
    own size, so it is computed in one place. Pages that mix consoles carry a
    second caption line for the console name.

    A compact row puts the caption *beside* the thumbnail instead, so its
    height is the thumbnail's and its width is only a minimum -- the row
    stretches to the viewport.
    """
    if compact:
        return LIST_ROW_MIN_WIDTH, cover_size[1]
    caption_height = 44 + (18 if mixed_consoles else 0)
    return cover_size[0], cover_size[1] + caption_height


def columns_and_slack(available, card_width, item_count, spacing=GRID_SPACING):
    """How many cards fit on a line, and the width left over after them.

    ``available`` is the viewport width minus the grid's margins. GtkGridView
    splits its own width evenly between its columns, so the way to get an even
    lattice is to hand it a width that divides evenly: one **cell** is a card
    plus one gap, and a card centred in a cell sits exactly ``spacing`` from
    its neighbour. The leftover is what the caller keeps from the grid --
    see RomGrid._retune_columns.

    A page with fewer cards than fit on a line is sized for the cards it
    actually has, otherwise those few get spread across the full width.
    """
    cell = card_width + spacing
    columns = max(1, available // cell)
    filled = max(1, min(columns, item_count))
    return columns, max(0, available - filled * cell)


#: Big Picture grows its cards in steps of this many pixels (issue 1000).
#: Cartridge composites are cached on disk per width, so a card that took
#: every width a window drag passes through would write a set of files per
#: pixel; what a step leaves over is a few pixels per column, which
#: GtkGridView spreads evenly over the gaps.
FIT_WIDTH_STEP = 4


def fit_card_width(available, min_card_width, spacing=GRID_SPACING, step=FIT_WIDTH_STEP,
                   max_card_width=None):
    """Big Picture's columns: as many large cards as fit, grown to fill the row.

    ``min_card_width`` is the card at Big Picture's own size, CSS padding
    included -- the floor, so the cards are never smaller than that. As many
    cells of it (card plus gap) as fit in ``available`` make the columns, and
    the width the last one left over is shared between the cards, in whole
    steps of ``step`` pixels. Returns ``(columns, growth)``: the column count, and how many
    pixels wider than ``min_card_width`` every card is drawn.

    ``max_card_width`` is the widest card the page's height has room for
    (issue 1527: two rows of games on screen). The cards never grow past it,
    and when even the floor is wider they are drawn narrower than the floor,
    by whole steps -- the growth is negative then -- which leaves room for
    more columns.

    The growth depends on the width only, never on how many games there are:
    a console with two games draws them at the size forty would get.
    """
    step = max(1, int(step))
    floor = min_card_width
    if max_card_width is not None and max_card_width < min_card_width:
        floor -= -(-(min_card_width - max_card_width) // step) * step
    cell = max(1, floor + spacing)
    columns = max(1, available // cell)
    spare = available // columns - cell
    growth = max(0, spare) // step * step
    if max_card_width is not None:
        growth = min(growth, max(0, max_card_width - floor) // step * step)
    return columns, floor - min_card_width + growth


def cartridge_frame_svg(console, color=None):
    """The pre-render frame for a console, when one was authored as SVG.

    ``color`` picks a shell variant when one exists on disk; the default (and
    any color with no file) is the authored ``<CONSOLE>.svg``.
    """
    return cartridge_render.cartridge_frame(console, color=color)


def cartridge_frame_for(console, view_mode, mixed_consoles=False, compact=False):
    """The shell a grid of ``console`` draws in, or ``None`` for plain covers.

    The rule the card shape comes from, in one place so it can be stated
    without a display:

    * only in a cartridge view mode -- a cover grid draws box art;
    * never in list view: a frame at thumbnail size is an unreadable smudge;
    * never on a grid that mixes consoles, because the card shape comes from
      the frame art and a ``GtkGridView`` lays out on a single lattice. Since
      issue #384 the mixed pages are one grid *per console*, which is what
      makes the shelf reachable there at all (issue #385);
    * and only for a console someone actually drew a cartridge for. The rest
      fall back to covers, on a mixed page exactly as on their own.
    """
    if mixed_consoles or compact or not renders_cartridge(view_mode):
        return None
    return cartridge_frame_svg(console)


def any_cartridge_frame(consoles, view_mode, compact=False):
    """A shell drawn on a grid mixing consoles in cartridge view, or None.

    "Recently played" is one grid in play order (issue 910), so it cannot be
    split per console the way "All" is; each card draws its own console's
    shell (issue 942). The cell is the uniform slot (issue 996), so this only
    answers whether the page draws cartridges at all: ``None`` when it is
    not the cartridge view, in list view, or when no console on it has a
    shell drawn.
    """
    if compact or not renders_cartridge(view_mode):
        return None
    for console in dict.fromkeys(consoles):
        path = cartridge_frame_svg(console)
        if path is not None:
            return path
    return None


def uniform_slot_size(zoom=DEFAULT_ZOOM):
    """The slot every card of a grid mixing consoles is fitted into (issue 996)."""
    return scale_length(UNIFORM_SLOT_SIZE[0], zoom), scale_length(UNIFORM_SLOT_SIZE[1], zoom)


def fit_in_slot(art_size, slot_size):
    """``art_size`` scaled to fit ``slot_size`` whole, keeping its proportions.

    Wide art fills the slot's width, tall art its height. Never below one
    pixel on either side; art with no size takes the whole slot.
    """
    art_w, art_h = art_size
    slot_w, slot_h = slot_size
    if art_w <= 0 or art_h <= 0:
        return max(1, slot_w), max(1, slot_h)
    scale = min(slot_w / art_w, slot_h / art_h)
    return max(1, int(round(art_w * scale))), max(1, int(round(art_h * scale)))


def cartridge_width_in_slot(frame_path, slot_size):
    """The width a shell is drawn at so it fits ``slot_size`` whole (issue 996).

    A wide shell gets the slot's width; a tall one is narrowed until its
    height fits. The slot's width when the frame cannot be read.
    """
    frame = cartridge_render.load_frame(frame_path) if frame_path else None
    if frame is None:
        return slot_size[0]
    width = fit_in_slot(frame.size_for_width(slot_size[0]), slot_size)[0]
    # The fit rounds, and the height is worked out again from the width: a
    # width rounded up can make a shell a pixel taller than the slot, which
    # would put that card off the row's line.
    while width > 1 and frame.size_for_width(width)[1] > slot_size[1]:
        width -= 1
    return width


class FixedSizePicture(Gtk.Picture):
    """A Picture that measures as the slot it sits in, not as its image.

    Gtk.Picture reports its paintable's pixel size as the natural size, and
    set_size_request only raises the minimum. Two places need the slot to win
    instead:

    * the cartridge composite is rendered at the display's scale for HiDPI,
      and would blow the card up by that factor;
    * a list thumbnail asked to fit a fixed height reports the width its aspect
      implies, so each console would indent its titles differently.

    Reporting the slot directly fixes both, and GTK still draws from the
    full-resolution image.
    """

    __gtype_name__ = "OpenEmuxFixedSizePicture"

    def __init__(self, width, height):
        super().__init__()
        self._slot_size = (width, height)

    def set_slot_size(self, width, height):
        """Measure as a different slot from now on.

        A card on a page mixing consoles in cartridge view (issue 942) holds a
        cartridge of its own height, or a cover kept at its own proportions,
        and is recycled between the two.
        """
        if self._slot_size != (width, height):
            self._slot_size = (width, height)
            self.queue_resize()

    def do_measure(self, orientation, for_size):
        size = (
            self._slot_size[0]
            if orientation == Gtk.Orientation.HORIZONTAL
            else self._slot_size[1]
        )
        return size, size, -1, -1





class ColumnWidths:
    """The widths the user dragged the Table's columns to (issue 1039).

    One per window, shared by every page's header and rows: a column's cells
    all ask it for their width, so a drag only has to change the number here
    and have the live cells measure again. ``on_saved(column, width)`` is
    called when a drag ends or a reset happens (``None``: the default).
    """

    def __init__(self, widths=None, on_saved=None):
        self._widths = dict(widths or {})
        self._cells = {}
        self.on_saved = on_saved

    def get(self, column):
        return self._widths.get(column)

    def as_dict(self):
        return dict(self._widths)

    def register(self, column, cell):
        self._cells.setdefault(column, weakref.WeakSet()).add(cell)

    def cells(self, column):
        return list(self._cells.get(column, ()))

    def set(self, column, width, save=False):
        """Draw ``column`` ``width`` pixels wide (``None``: the default)."""
        if width is None:
            self._widths.pop(column, None)
        else:
            self._widths[column] = clamp_table_width(width)
        for cell in self.cells(column):
            cell.queue_resize()
        if save and self.on_saved is not None:
            self.on_saved(column, self._widths.get(column))
        return self._widths.get(column)

    def replace(self, widths):
        """Every width at once (an agent's change): the cells follow."""
        changed = set(self._widths) | set(widths)
        self._widths = dict(widths)
        for column in changed:
            for cell in self.cells(column):
                cell.queue_resize()


class FixedWidthCell(Gtk.Widget):
    """A cell exactly ``width`` pixels wide, whatever its child would ask.

    The Table header's cell over the rows' art column (issue 1039): its
    "Select all" caption must never widen it, or every header cell after it
    shifts off its column (GTK 4.14 measured the caption 2 px wider than a
    50% zoom's art column).
    """

    __gtype_name__ = "OpenEmuxFixedWidthCell"

    def __init__(self, child, width=0):
        super().__init__()
        self._child = child
        self._width = width
        self.set_overflow(Gtk.Overflow.HIDDEN)
        child.set_parent(self)

    def set_width(self, width):
        if width != self._width:
            self._width = width
            self.queue_resize()

    def do_measure(self, orientation, for_size):
        if orientation == Gtk.Orientation.HORIZONTAL:
            return self._width, self._width, -1, -1
        child_min, child_nat, _b, _bn = self._child.measure(orientation, -1)
        return child_min, child_nat, -1, -1

    def do_size_allocate(self, width, height, baseline):
        child_min = self._child.measure(Gtk.Orientation.HORIZONTAL, -1)[0]
        self._child.allocate(max(width, child_min), height, baseline, None)

    def do_dispose(self):
        if self._child is not None:
            self._child.unparent()
            self._child = None
        Gtk.Widget.do_dispose(self)


class TableCell(Gtk.Widget):
    """One cell of a Table column: its width comes from the column, not its text.

    Issue 1039: the title used to expand, which pushed every column chosen to
    the far edge of the row; and a column's width is the user's to drag. A
    cell asks ``natural_chars`` characters (or the width the user saved in
    ``widths``) and, when ``shrink``, gives way down to ``min_chars`` in a
    narrow window, its labels ellipsizing. A ``Gtk.Box`` cannot do this: its
    layout manager measures it, so its own ``do_measure`` is never asked; a
    plain widget with one child is.

    ``expand`` puts the old behaviour back -- for a Title with no column
    after it, where there is nothing to keep it next to.
    """

    __gtype_name__ = "OpenEmuxTableCell"

    def __init__(self, child, column, min_chars, natural_chars, widths=None, shrink=False, expand=False):
        super().__init__()
        self._child = child
        self.column = column
        self._chars = (min_chars, max(min_chars, natural_chars))
        self._widths = widths
        self._shrink = bool(shrink)
        child.set_parent(self)
        self.set_hexpand(bool(expand))
        if widths is not None:
            widths.register(column, self)

    def char_width(self):
        """One character of this widget's font, in pixels, as GtkLabel counts it."""
        metrics = self.get_pango_context().get_metrics(None, None)
        width = max(metrics.get_approximate_char_width(), metrics.get_approximate_digit_width())
        return width / Pango.SCALE

    def default_width(self):
        """The column's width when the user never resized it."""
        return round(self._chars[1] * self.char_width())

    def widths(self):
        """``(minimum, natural)`` in pixels, before the child's own minimum."""
        saved = self._widths.get(self.column) if self._widths is not None else None
        natural = saved if saved is not None else self.default_width()
        if not self._shrink:
            return natural, natural
        return min(natural, round(self._chars[0] * self.char_width())), natural

    def do_measure(self, orientation, for_size):
        child_min, child_nat, _b, _bn = self._child.measure(orientation, for_size)
        if orientation == Gtk.Orientation.HORIZONTAL:
            minimum, natural = self.widths()
            minimum = max(child_min, minimum)
            return minimum, max(minimum, natural), -1, -1
        return child_min, child_nat, -1, -1

    def do_size_allocate(self, width, height, baseline):
        self._child.allocate(width, height, baseline, None)

    def do_dispose(self):
        if self._child is not None:
            self._child.unparent()
            self._child = None
        Gtk.Widget.do_dispose(self)
