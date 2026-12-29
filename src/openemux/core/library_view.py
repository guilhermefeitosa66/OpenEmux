"""How the library is presented: the view modes and their layout rules.

Pure logic, no GTK, so the rules the toolbar and the grid both depend on can
be unit tested. The UI layer owns the widgets and the icons; what lives here
is the vocabulary (which modes exist, which one a config means) and the sizing
each mode implies.
"""

import math

from openemux.core import play_status
from openemux.core.game_metadata import TABLE_FIELDS, default_name
from openemux.core.library_search import fold
from openemux.core.systems import console_sort_key

#: Full box art on a card, laid out on a grid.
VIEW_MODE_COVER = "cover"
#: The same grid, with each game drawn inside its console's cartridge.
VIEW_MODE_CARTRIDGE = "cartridge"
#: One game per row: a small thumbnail, the title and the console, then the
#: metadata columns the user picked. Shown as "Table" since issue 1023; the
#: id stays "list", so no config needs migrating.
VIEW_MODE_LIST = "list"

#: Presentation order, which is also the order the toolbar lists them in.
VIEW_MODES = (VIEW_MODE_COVER, VIEW_MODE_CARTRIDGE, VIEW_MODE_LIST)

#: The cartridge shelf is the look OpenEmux ships with.
DEFAULT_VIEW_MODE = VIEW_MODE_CARTRIDGE

#: Modes that lay cards out on a grid rather than in rows.
GRID_VIEW_MODES = (VIEW_MODE_COVER, VIEW_MODE_CARTRIDGE)

#: Thumbnail height of a list row, and the widest one may get: N64 and SFC
#: boxes are much wider than they are tall, and an uncapped thumbnail would
#: push every title on the page over to a different indent.
LIST_ROW_THUMB_HEIGHT = 64
LIST_ROW_MAX_THUMB_WIDTH = 96

#: A list row still needs a minimum width for the flow box to lay it out; the
#: row expands past this to fill the viewport.
LIST_ROW_MIN_WIDTH = 320

#: Thumbnail scales the zoom control steps through, smallest first. Discrete
#: rather than continuous: every step has to land on a size the covers still
#: read at, and stepping is what a keyboard shortcut can do.
ZOOM_LEVELS = (0.5, 0.75, 1.0, 1.25, 1.5, 2.0)

#: 100%: the size the library has always been drawn at.
DEFAULT_ZOOM = 1.0

#: Gaps shrink with the artwork, but never below this -- cards still need to
#: read as separate cards at 50%.
MIN_SCALED_SPACING = 8


#: Sort orders the library offers, in menu order.
SORT_NAME_ASC = "name_asc"
SORT_NAME_DESC = "name_desc"
SORT_RECENTLY_PLAYED = "recently_played"
SORT_RECENTLY_ADDED = "recently_added"
#: Longest play time first, as on Android (issue 1460): not the number of
#: launches, which is what the "Most played" smart playlist counts.
SORT_MOST_PLAYED = "most_played"
#: Five stars first, unrated games last (issue 1460).
SORT_HIGHEST_RATED = "highest_rated"
SORT_FILE_SIZE = "file_size"
SORT_PLATFORM = "platform"
#: Most complete first (issue 1026). Offered only while the library shows
#: achievements; stored, it reads as A-Z when they are off.
SORT_ACHIEVEMENTS = "achievements"
#: By play status (issue 1171): Playing first, Dropped last.
SORT_STATUS = "status"

SORT_ORDERS = (
    SORT_NAME_ASC,
    SORT_NAME_DESC,
    SORT_RECENTLY_PLAYED,
    SORT_RECENTLY_ADDED,
    SORT_MOST_PLAYED,
    SORT_HIGHEST_RATED,
    SORT_FILE_SIZE,
    SORT_PLATFORM,
    SORT_STATUS,
    SORT_ACHIEVEMENTS,
)

#: A-Z is what the library has always shown.
DEFAULT_SORT_ORDER = SORT_NAME_ASC

#: Orders that need something the ROM entry does not carry. The UI uses this to
#: know when it has to hand sort_roms() a stat/history lookup.
SORT_ORDERS_NEEDING_FILE_STAT = (SORT_RECENTLY_ADDED, SORT_FILE_SIZE)
SORT_ORDERS_NEEDING_HISTORY = (SORT_RECENTLY_PLAYED, SORT_MOST_PLAYED)


#: A Table column sorts by its field (issue 1023): ``meta_<field>_asc`` or
#: ``meta_<field>_desc``. Not in ``SORT_ORDERS``, which is the "Sort by"
#: menu; the column headers set them. A version that does not know them
#: reads the default instead, so going back to it breaks nothing.
_META_SORT_PREFIX = "meta_"
_META_SORT_SUFFIXES = ("_asc", "_desc")


def metadata_sort_order(field, descending=False):
    """The sort order of a Table column."""
    return f"{_META_SORT_PREFIX}{field}{'_desc' if descending else '_asc'}"


def parse_metadata_sort(order):
    """``(field, descending)`` of a column sort order, or None for any other."""
    candidate = (order or "").strip().lower()
    if not candidate.startswith(_META_SORT_PREFIX):
        return None
    for suffix in _META_SORT_SUFFIXES:
        if candidate.endswith(suffix):
            field = candidate[len(_META_SORT_PREFIX) : -len(suffix)]
            if field in TABLE_COLUMNS:
                return field, suffix == "_desc"
    return None


def normalize_sort_order(value):
    """Coerce a stored/typed value to one of ``SORT_ORDERS`` or a column's."""
    candidate = (value or "").strip().lower()
    if candidate in SORT_ORDERS or parse_metadata_sort(candidate):
        return candidate
    return DEFAULT_SORT_ORDER


#: The Table column of RetroAchievements progress (issue 1026): not a
#: metadata field, its cells come from the achievements cache.
ACHIEVEMENTS_COLUMN = "achievements"

#: The Table column of the play status (issue 1171): a metadata field, sorted
#: in the status's own order rather than by its stored id.
STATUS_COLUMN = "status"

#: The Table column of a game's dump check (issue 1211): "Verified", "Not
#: recognized"... from the No-Intro / Redump identification, not a metadata
#: field. Offered only while there is a dump list to compare with.
DUMP_COLUMN = "dump"

#: Every column the Table can show, in order.
TABLE_COLUMNS = TABLE_FIELDS + (ACHIEVEMENTS_COLUMN, DUMP_COLUMN)

#: How wide each Table column is, in characters (issue 1023). Fixed, so the
#: header and every row line up without measuring each other.
TABLE_COLUMN_CHARS = {
    "rating": 7,
    "status": 12,
    "subtitle": 16,
    "genre": 12,
    "series": 14,
    "players": 6,
    "version": 8,
    "region": 12,
    "languages": 10,
    "developer": 16,
    "publisher": 16,
    "release_date": 12,
    "product_code": 14,
    "base_game": 16,
    "hack_author": 14,
    "hack_version": 8,
    "base_rom_version": 8,
    # The trophy before the text (issue 1545): "32/32 · Mastered" fits.
    ACHIEVEMENTS_COLUMN: 18,
    DUMP_COLUMN: 14,
}


#: The favourite star and the menu button that end a Table row, in pixels:
#: a row with columns keeps them this wide whether the menu button shows (on
#: hover) or not, and the header leaves the same room, so nothing shifts.
TABLE_BADGES_WIDTH = 76


#: The columns a Table shows before the user picks any: the maintainer's own
#: choice (2026-12-03). A config that has the key keeps what it says, even an
#: empty list; only one without it starts here.
DEFAULT_TABLE_COLUMNS = (
    "genre",
    "series",
    "players",
    "version",
    "region",
    "languages",
    "developer",
    "publisher",
    "release_date",
    "product_code",
    ACHIEVEMENTS_COLUMN,
)


def normalize_table_columns(value):
    """The Table's visible columns: known fields, no repeats, field order.

    Title is not among them: it is always shown and cannot be hidden.
    """
    if not isinstance(value, (list, tuple)):
        return []
    wanted = {str(item) for item in value}
    return [field for field in TABLE_COLUMNS if field in wanted]


#: What the Table's art column shows (issue 1039): the game's cover, its
#: cartridge (each game's own console shell, the cover where none is drawn),
#: or nothing at all.
TABLE_ART_COVER = "cover"
TABLE_ART_CARTRIDGE = "cartridge"
TABLE_ART_NONE = "none"
TABLE_ART_MODES = (TABLE_ART_COVER, TABLE_ART_CARTRIDGE, TABLE_ART_NONE)
#: What a config from before issue 1039 showed: the cover.
DEFAULT_TABLE_ART = TABLE_ART_COVER


def normalize_table_art(value):
    """The Table's art choice: one of ``TABLE_ART_MODES``, the cover otherwise."""
    candidate = str(value or "").strip().lower()
    return candidate if candidate in TABLE_ART_MODES else DEFAULT_TABLE_ART


#: The Table's title column, in characters (issue 1039). It is as wide as the
#: page's longest title, between the floor and the ceiling, so the columns
#: chosen sit right after the names instead of at the far edge of the row; a
#: narrow window takes it down to the minimum, ellipsized, before anything
#: else gives.
TABLE_TITLE_MIN_CHARS = 10
TABLE_TITLE_FLOOR_CHARS = 16
TABLE_TITLE_MAX_CHARS = 40


def table_title_chars(names):
    """How many characters wide a page's title column is drawn."""
    longest = max((len(str(name or "")) for name in names), default=0)
    return max(TABLE_TITLE_FLOOR_CHARS, min(TABLE_TITLE_MAX_CHARS, longest))


#: The Table's resizable columns (issue 1039): Title and every metadata
#: column. The art column follows the zoom instead.
TABLE_TITLE_COLUMN = "title"
TABLE_RESIZABLE_COLUMNS = (TABLE_TITLE_COLUMN,) + TABLE_COLUMNS
#: A resized column is never narrower or wider than this, in pixels.
TABLE_COLUMN_MIN_WIDTH = 48
TABLE_COLUMN_MAX_WIDTH = 800


def clamp_table_width(width):
    """A dragged width, kept between the minimum and the maximum."""
    return max(TABLE_COLUMN_MIN_WIDTH, min(TABLE_COLUMN_MAX_WIDTH, int(round(width))))


def normalize_table_widths(value):
    """The widths the user gave columns: ``{column: px}``, known columns only.

    A column left out is drawn at its default width.
    """
    if not isinstance(value, dict):
        return {}
    widths = {}
    for column in TABLE_RESIZABLE_COLUMNS:
        width = value.get(column)
        if isinstance(width, (int, float)) and not isinstance(width, bool):
            widths[column] = clamp_table_width(width)
    return widths


def _title(rom, metadata=None):
    """A game's sort key by name: its display title (issue 1082), else its
    default name (an arcade set's title, issue 1142)."""
    title = metadata(rom.get("path", ""), "title") if metadata is not None else ""
    return (title or default_name(rom) or "").casefold()


def sort_roms(
    roms, order, file_stat=None, last_played=None, metadata=None, achievements=None, play_seconds=None
):
    """Order a page's ROM entries.

    ``file_stat(path)`` returns ``(size_bytes, added_epoch)``,
    ``last_played(path)`` epoch seconds and ``play_seconds(path)`` the time
    played; all are injected so this stays pure and testable, and so the caller
    decides whether hitting the filesystem is worth it for the order in use. A
    missing lookup sorts as 0, which puts unknown entries last in the descending
    orders where they belong.
    ``achievements(path)`` returns a game's RetroAchievements progress
    (``.total``, ``.awarded``) or None.

    Every order falls back to the title, so games that tie (same size, never
    played, same platform) still come out in a stable, readable sequence rather
    than in whatever order the playlist happened to be read in.
    """
    order = normalize_sort_order(order)
    entries = list(roms)

    def title(rom):
        return _title(rom, metadata)

    column = parse_metadata_sort(order)
    if column and column[0] == ACHIEVEMENTS_COLUMN:
        return _sort_by_achievements(entries, column[1], achievements, title=title)
    if column and column[0] == STATUS_COLUMN:
        return _sort_by_status(entries, column[1], metadata, title=title)
    if column:
        return _sort_by_metadata(entries, *column, metadata=metadata)

    if order == SORT_ACHIEVEMENTS:
        return _sort_by_achievements(entries, True, achievements, title=title)

    if order == SORT_STATUS:
        return _sort_by_status(entries, False, metadata, title=title)

    if order == SORT_NAME_DESC:
        return sorted(entries, key=title, reverse=True)

    if order == SORT_PLATFORM:
        # The canonical console order (issue 1420): Nintendo, Sega, Sony...,
        # not the ids' spelling, which never matched the names shown.
        return sorted(entries, key=lambda rom: (console_sort_key(rom.get("console")), title(rom)))

    if order == SORT_HIGHEST_RATED:
        return _sort_by_metadata(entries, "rating", True, metadata=metadata)

    if order in SORT_ORDERS_NEEDING_HISTORY:
        played = (last_played if order == SORT_RECENTLY_PLAYED else play_seconds) or (lambda _path: 0.0)
        return sorted(
            entries,
            key=lambda rom: (-played(rom.get("path", "")), title(rom)),
        )

    if order in SORT_ORDERS_NEEDING_FILE_STAT:
        stat = file_stat or (lambda _path: (0, 0.0))
        index = 0 if order == SORT_FILE_SIZE else 1
        return sorted(
            entries,
            key=lambda rom: (-_stat_value(stat, rom.get("path", ""), index), title(rom)),
        )

    return sorted(entries, key=title)


def _sort_by_metadata(entries, field, descending, metadata=None):
    """A Table column's order: by the field, games without a value last in
    both directions, then by title (``metadata(path, field)`` -> str)."""
    value = metadata or (lambda _path, _field: "")
    keyed = sorted(
        ((fold(value(rom.get("path", ""), field) or ""), rom) for rom in entries),
        key=lambda item: _title(item[1], metadata),
    )
    # Stable: games with the same value stay A to Z by title either way.
    filled = sorted((item for item in keyed if item[0]), key=lambda item: item[0], reverse=descending)
    empty = [rom for key, rom in keyed if not key]
    return [rom for _key, rom in filled] + empty


def _sort_by_status(entries, descending, metadata=None, title=_title):
    """By play status in :data:`play_status.SORT_ORDER` (reversed when
    ``descending``), games with no status in their place; ties A to Z."""
    value = metadata or (lambda _path, _field: "")
    keyed = sorted(entries, key=title)
    return sorted(
        keyed,
        key=lambda rom: play_status.sort_key(value(rom.get("path", ""), STATUS_COLUMN)),
        reverse=descending,
    )


def _sort_by_achievements(entries, descending, achievements=None, title=_title):
    """By completion, games without achievements last in both directions.

    A game with a set and nothing unlocked counts as 0%, ahead of the games
    that have no set at all; ties go A to Z by title.
    """
    progress_of = achievements or (lambda _path: None)
    keyed = sorted(((progress_of(rom.get("path", "")), rom) for rom in entries), key=lambda item: title(item[1]))
    with_set = [item for item in keyed if item[0] is not None and item[0].total]
    without = [rom for progress, rom in keyed if progress is None or not progress.total]
    with_set.sort(key=lambda item: item[0].awarded / item[0].total, reverse=descending)
    return [rom for _progress, rom in with_set] + without


def _stat_value(stat, path, index):
    try:
        return stat(path)[index] or 0
    except (OSError, TypeError, IndexError):
        return 0


def normalize_zoom(value):
    """Snap a stored/typed zoom to the nearest level we actually render."""
    try:
        candidate = float(value)
    except (TypeError, ValueError):
        return DEFAULT_ZOOM
    if candidate <= 0:
        return DEFAULT_ZOOM
    return min(ZOOM_LEVELS, key=lambda level: (abs(level - candidate), level))


def zoom_step(value, delta):
    """The zoom ``delta`` steps away from ``value``, clamped to the ends."""
    current = normalize_zoom(value)
    index = ZOOM_LEVELS.index(current) + int(delta)
    index = max(0, min(index, len(ZOOM_LEVELS) - 1))
    return ZOOM_LEVELS[index]


def can_zoom(value, delta):
    """False when a step would fall off the end (used to dim the buttons)."""
    return zoom_step(value, delta) != normalize_zoom(value)


#: How much scroll makes one zoom step with Ctrl held (issue 1045): a wheel
#: reports 1.0 per notch, a touchpad reports pixels of finger travel.
WHEEL_NOTCH = 1.0
SURFACE_NOTCH = 60.0

#: How far a pinch has to spread (or close) for one zoom step: about the gap
#: between two neighbouring ``ZOOM_LEVELS``.
PINCH_STEP_RATIO = 1.25


class ScrollZoomAccumulator:
    """Turn Ctrl+scroll deltas into whole zoom steps (issue 1045).

    A wheel notch is one step; a touchpad sends many small deltas, which add
    up here until they are worth a notch, so a swipe does not race through
    every level. Scrolling up (negative ``dy``) zooms in.
    """

    def __init__(self):
        self.pending = 0.0

    def reset(self):
        self.pending = 0.0

    def feed(self, dy, notch):
        """The signed number of steps ``dy`` completes, the rest kept."""
        if self.pending * dy < 0:
            # Turning back starts the count afresh.
            self.pending = 0.0
        self.pending += dy
        steps = _whole(self.pending / notch)
        self.pending -= steps * notch
        return -steps


def pinch_steps(scale, ratio=PINCH_STEP_RATIO):
    """The signed whole zoom steps a pinch's cumulative ``scale`` is worth."""
    if scale <= 0:
        return 0
    return _whole(math.log(scale) / math.log(ratio))


def _whole(value):
    """``value`` truncated toward zero, forgiving float dust (ten 0.1s are 1)."""
    return int(value + math.copysign(1e-9, value))


def zoom_percent(value):
    """The zoom as a whole percentage, for the label between the buttons."""
    return int(round(normalize_zoom(value) * 100))


def scale_length(length, zoom):
    """Scale one pixel length, never down to nothing."""
    return max(1, int(round(length * normalize_zoom(zoom))))


def scale_spacing(spacing, zoom):
    """Scale a gap between items, keeping them visibly apart."""
    return max(MIN_SCALED_SPACING, int(round(spacing * normalize_zoom(zoom))))


def normalize_view_mode(value):
    """Coerce a stored/typed value to one of ``VIEW_MODES``."""
    candidate = (value or "").strip().lower()
    if candidate in VIEW_MODES:
        return candidate
    return DEFAULT_VIEW_MODE


#: How much of a cover may be trimmed to fill its card edge to edge, as a
#: fraction of the art (split between the two edges that lose it). Below this
#: the trim is a few pixels and a full card looks better than a hairline band
#: of backdrop; above it logos and rating bands start to go (issue #508).
COVER_FILL_TOLERANCE = 0.06

# Absorbs float error, so a cover exactly at the tolerance still fills.
_COVER_FILL_EPSILON = 1e-9


def cover_crop_fraction(image_size, box_size):
    """Fraction of the art lost when ``image_size`` is scaled to fill ``box_size``.

    Zero when the shapes match; a degenerate size counts as nothing to crop.
    """
    image_width, image_height = image_size
    box_width, box_height = box_size
    if min(image_width, image_height, box_width, box_height) <= 0:
        return 0.0
    ratio = (image_width / image_height) / (box_width / box_height)
    return 1.0 - min(ratio, 1.0 / ratio)


def cover_fills_box(image_size, box_size, tolerance=COVER_FILL_TOLERANCE):
    """Should this cover fill its card, or be shown whole on the backdrop?

    A card has its console's typical box shape, and a cover of another shape
    (a portrait Japanese box on a landscape SFC card) filled into it loses its
    top and bottom. Only a cover close enough to the card's shape fills it.
    """
    return cover_crop_fraction(image_size, box_size) <= tolerance + _COVER_FILL_EPSILON


#: The display settings that can be set globally and overridden per scope.
DISPLAY_KEYS = ("view_mode", "sort_order", "zoom")


def normalize_display_value(key, value):
    """Normalise one display setting by its key."""
    if key == "view_mode":
        return normalize_view_mode(value)
    if key == "sort_order":
        return normalize_sort_order(value)
    if key == "zoom":
        return normalize_zoom(value)
    return value


def resolve_display_settings(global_settings, overrides, scope):
    """Merge a scope's overrides onto the global display defaults.

    ``overrides`` maps a scope (a console id, ``__all__`` or ``__favorites__``)
    to a partial dict holding only the keys it overrides. A scope with no entry
    -- or an entry missing a key -- follows the global default for it, so the
    library stays consistent unless the user deliberately diverges a page.
    """
    resolved = {
        key: normalize_display_value(key, (global_settings or {}).get(key))
        for key in DISPLAY_KEYS
    }
    scope_override = (overrides or {}).get(scope) or {}
    for key in DISPLAY_KEYS:
        if scope_override.get(key) is not None:
            resolved[key] = normalize_display_value(key, scope_override[key])
    return resolved


def view_mode_from_legacy(render_cartridge_overlay):
    """The mode a pre-view-mode config was expressing with its one switch."""
    return VIEW_MODE_CARTRIDGE if render_cartridge_overlay else VIEW_MODE_COVER


def renders_cartridge(view_mode):
    """True when cards are drawn inside a cartridge frame."""
    return normalize_view_mode(view_mode) == VIEW_MODE_CARTRIDGE


def is_grid_view(view_mode):
    """True when the mode lays cards out on a grid (as opposed to rows)."""
    return normalize_view_mode(view_mode) in GRID_VIEW_MODES


def list_thumb_column_width(zoom=DEFAULT_ZOOM):
    """Width of the thumbnail column in a list.

    Every row reserves the same width, whatever shape its box art is, so the
    titles line up. A Gtk.Picture asked to fit a fixed height reports the width
    that aspect implies, which would otherwise give each console its own indent.
    """
    return scale_length(LIST_ROW_MAX_THUMB_WIDTH, zoom)


def list_thumb_size(cover_size, zoom=DEFAULT_ZOOM):
    """Thumbnail size for a list row, keeping the cover's proportions.

    ``cover_size`` is the card-sized artwork the grid modes would use. The row
    height is fixed (scaled by the zoom), so the width follows from the aspect
    -- capped, so a very wide box (SFC, N64) cannot push its title far right of
    everyone else's.
    """
    row_height = scale_length(LIST_ROW_THUMB_HEIGHT, zoom)
    max_width = scale_length(LIST_ROW_MAX_THUMB_WIDTH, zoom)
    width, height = cover_size
    if width <= 0 or height <= 0:
        return max_width, row_height
    scaled_width = int(round(row_height * (width / height)))
    return max(1, min(scaled_width, max_width)), row_height
