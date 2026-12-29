"""One ROM card: the widget, its async artwork pipeline, and its model row.

`RomItem` is the card the grid recycles -- cover or cartridge or list row --
and everything that happens to it between binding a ROM and having artwork on
screen: the placeholder, the cover fetch on a worker, the cartridge composite,
the reveal animation, the favourite star, hover, focus and selection.

It was the first eight hundred lines of `ui/grid.py`, ahead of the grid that
recycles it (issue #238). The menu it opens is assembled in
`ui/rom_context.py`; the sizes it is drawn at come from `ui/card_layout.py`.
"""

import logging

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, GObject, Gio, Gtk, Pango

from openemux.core import cartridge_render, cover_cache, play_status, rom_patches
from openemux.core.library_view import (
    ACHIEVEMENTS_COLUMN,
    TABLE_ART_NONE,
    TABLE_BADGES_WIDTH,
    TABLE_COLUMN_CHARS,
    TABLE_TITLE_COLUMN,
    TABLE_TITLE_MIN_CHARS,
    cover_fills_box,
    list_thumb_column_width,
    normalize_table_art,
    normalize_zoom,
    scale_length,
)
from openemux.core.library_search import fold, matches
from openemux.core.game_metadata import default_name, rating_stars
from openemux.core.paths import display_text
from openemux.core.scraper import COVER_ART, LABEL_ART, is_label_art, resolve_local_art
from openemux.core.cartridge_render import shows_cover
from openemux.core.systems import get_system_display_name
from openemux.ui.card_layout import (
    CARTRIDGE_RENDER_SCALE,
    FixedSizePicture,
    TableCell,
    cartridge_frame_svg,
    cartridge_width_in_slot,
    fit_in_slot,
)

#: The key of the title's size group in ``CardContext.column_groups``.
TITLE_GROUP = "title"

#: Gdk.Texture objects are immutable and GTK keeps their upload, so one is
#: made per decoded pixbuf and kept on it: a recycled card scrolling back to
#: a cached cover re-attaches the same texture instead of uploading it again
#: (issue 902). The attribute lives as long as the cover cache holds the
#: pixbuf, and goes with it.
_TEXTURE_ATTR = "_openemux_texture"


def _set_margins(widget, margin):
    """The same margin on all four sides of ``widget``."""
    widget.set_margin_top(margin)
    widget.set_margin_bottom(margin)
    widget.set_margin_start(margin)
    widget.set_margin_end(margin)


def texture_for(pixbuf):
    """The one Gdk.Texture for ``pixbuf``, made on the first ask."""
    texture = getattr(pixbuf, _TEXTURE_ATTR, None)
    if texture is None:
        texture = Gdk.Texture.new_for_pixbuf(pixbuf)
        try:
            setattr(pixbuf, _TEXTURE_ATTR, texture)
        except AttributeError:  # pragma: no cover - a pixbuf stand-in with slots
            pass
    return texture
from openemux.ui.icons import TROPHY_ICON
from openemux.ui.context_menu import (
    build_context_popover,
    present_context_popover,
    unparent_when_idle,
)
from openemux.ui.rom_context import card_menu_entries

logger = logging.getLogger(__name__)

#: The artwork of an entry nobody has looked for yet. Distinct from None,
#: which is the resolved answer "this game has no artwork".
ART_UNRESOLVED = object()


def search_name_for(display_name, rom, metadata_text=""):
    """What a search matches a game against: the name shown, the file's own
    name when a title replaces it (issue 1082), and its metadata."""
    parts = [fold(display_name)]
    file_name = fold(display_text(rom.get("name", "")))
    if file_name != parts[0]:
        parts.append(file_name)
    if metadata_text:
        parts.append(metadata_text)
    return " ".join(parts)


class RomEntry(GObject.Object):
    """One library row, as the grid's model sees it.

    Everything that has to outlive a *card* lives here. A virtualized grid
    keeps only a screenful of widgets and re-binds them to other games as the
    view scrolls, so state parked on the widget -- whether this game is
    selected, whether its artwork resolved -- would follow the widget to a
    different game (issue #219).

    The lowercased name is precomputed because it is what the search filter
    compares against, once per keystroke per ROM.

    The resolved artwork is remembered here too (issue 907): the path the
    lookup found, the cache key its decode was filed under, and the cartridge
    composite rendered for it. A card scrolling back to this game is then a
    few dictionary lookups, where it used to repeat the directory probes, the
    cache stat and the composite's own stat on every bind.
    """

    __gtype_name__ = "OpenEmuxRomEntry"

    def __init__(self, rom, metadata_text="", title=""):
        super().__init__()
        self.rom = rom
        self.path = str(rom.get("path", ""))
        # Escaped where GTK can see it: rom["name"] keeps the filesystem's own
        # bytes for the lookups that need them (issue #214). A title the user
        # typed (issue 1082) is shown instead, else an arcade set's title
        # (issue 1142); the name stays the key.
        self.display_name = display_text(title or default_name(rom))
        # Folded once here, so a keystroke compares against it directly
        # (issue 906): lowercase, accents stripped.
        # The game's metadata joins it (issue 1023), so "Nintendo" or "Rev 1"
        # finds games whose names say neither.
        self.search_name = search_name_for(self.display_name, rom, metadata_text)
        self.selected = False
        # None until the cover fetch resolves; the "without artwork" filter
        # and the badge only act on False (issue #127).
        self.has_artwork = None
        self.forget_artwork()

    def forget_artwork(self):
        """Drop what was remembered about the artwork, so the next bind looks again.

        Every path that changes a game's art through the app ends here: the
        picker, the manager, a sync, a shell colour change.
        """
        self.has_artwork = None
        #: ART_UNRESOLVED, None (no art) or the path of the first kind found.
        self.art_path = ART_UNRESOLVED
        #: The cover cache key of the cover decoded at the card's size.
        self.cover_key = None
        #: ``(frame_path, width, scale)`` the composite below was rendered for.
        self.composite_key = None
        #: The composite's path (None when the render failed), and the cover
        #: cache key its decode was filed under.
        self.composite_path = None
        self.composite_pixbuf_key = None


def entry_matches(entry, query=(), only_missing_artwork=False, facet_predicate=None):
    """Whether a ROM survives the search box and the "no artwork" filter.

    ``query`` is the parsed query (``library_search.parse_query``): words in
    any order, each a substring of the entry's folded name (issue 906).
    ``facet_predicate`` is one more predicate over the ROM dict: Big
    Picture's filter chips (issue 957).
    """
    if query and not matches(query, entry.search_name):
        return False
    if facet_predicate is not None and not facet_predicate(entry.rom):
        return False
    if only_missing_artwork and entry.has_artwork is not False:
        # `None` means the fetch has not resolved yet: hide it rather than
        # flash it in and out as state arrives.
        return False
    return True


def item_for_widget(widget):
    """The :class:`RomItem` for ``widget``, whether it is inside one or wraps one.

    Keyboard/gamepad focus sits on the list-item wrapper, whose RomItem is its
    *child*; a pointer press lands on a widget *inside* the RomItem. Both have
    to resolve, so the walk checks downwards at every step and upwards until it
    runs out of parents.

    A module function because the grid, the window, the navigation controller
    and the grid *group* (issue #384) all ask, and only one of them owns a
    grid. ``RomGrid.item_for_widget`` stays as the name the callers already
    use.
    """
    node = widget
    while node is not None:
        if isinstance(node, RomItem):
            return node
        if isinstance(node.get_first_child(), RomItem):
            return node.get_first_child()
        node = node.get_parent()
    return None


class CardContext:
    """What every card on a page shares, resolved once instead of per card.

    A card can no longer be built around one ROM: the factory makes a handful
    of them and re-binds them as the user scrolls. So the constructor takes
    what is true for the whole page -- sizes, callbacks, the view mode -- and
    the ROM arrives later, in ``RomItem.bind``.
    """

    def __init__(
        self,
        *,
        t,
        roms_dir,
        cover_size,
        card_size,
        mixed_consoles,
        compact,
        zoom,
        cartridge,
        frame_for_rom,
        context_services,
        render_scale=CARTRIDGE_RENDER_SCALE,
        shadow_pad=0,
        play_caption=None,
        has_auto_state=None,
        fit_titles=False,
        accessible_caption=None,
        table_columns=(),
        column_groups=None,
        table_art=None,
        title_chars=None,
        column_widths=None,
        metadata_value=None,
        achievements=None,
        on_launch,
        on_toggle_favorite,
        on_reveal_in_files,
        on_choose_cover,
        on_remove_cover,
        is_favorite,
        has_local_cover,
        on_rename_rom,
        on_delete_rom,
        on_toggle_selection,
        on_artwork_state,
        on_open=None,
        on_cancel_open=None,
        click_opens_details=None,
    ):
        self.t = t
        self.roms_dir = roms_dir
        self.cover_size = cover_size
        self.card_size = card_size
        self.mixed_consoles = mixed_consoles
        self.compact = compact
        self.zoom = zoom
        # Whether this page draws cards as cartridges at all. The shell of an
        # individual ROM (its color variant) comes from frame_for_rom.
        self.cartridge = cartridge
        # The composite's pixel scale: the display's, so a 1x monitor holds
        # 1x composites (issue 902).
        self.render_scale = max(1, int(render_scale))
        # The transparent margin the composite carries for its shadow (issue
        # 903): the picture slot includes it, the cartridge width does not.
        self.shadow_pad = max(0, int(shadow_pad))
        # ``play_caption(rom)``: the line under the title on the Recently
        # played page; ``has_auto_state(rom)``: whether the card shows the
        # resume badge (issue 910). Both optional.
        self.play_caption = play_caption
        # The caption as a screen reader says it, when it differs from the
        # one drawn (the Trophy Case's "RA", issue 1476). Optional.
        self.accessible_caption = accessible_caption
        self.has_auto_state = has_auto_state
        # Big Picture's titles are drawn in a much larger font: there a title
        # is ellipsized to the card instead of widening it (issue 954).
        self.fit_titles = bool(fit_titles)
        # The Table view's metadata columns (issue 1023), and
        # ``metadata_value(path, field)`` to fill them; rows only.
        self.table_columns = tuple(table_columns or ()) if compact else ()
        self.metadata_value = metadata_value
        # ``achievements(path)``: the game's RetroAchievements progress
        # (issue 1026), or None; not given when the library does not show them.
        self.achievements = achievements
        #: ``{field: Gtk.SizeGroup}`` shared with the page's header; the
        #: title's under ``TITLE_GROUP``.
        self.column_groups = column_groups or {}
        # What a Table row's art column shows (issue 1039): ``cover``,
        # ``cartridge`` or ``none``; and how many characters its title column
        # asks for. Rows only.
        self.table_art = normalize_table_art(table_art) if compact else None
        self.title_chars = title_chars if compact else None
        #: The widths the user dragged the columns to, shared with the header.
        self.column_widths = column_widths
        self.frame_for_rom = frame_for_rom
        self.context_services = context_services
        self.on_launch = on_launch
        self.on_toggle_favorite = on_toggle_favorite
        self.on_reveal_in_files = on_reveal_in_files
        self.on_choose_cover = on_choose_cover
        self.on_remove_cover = on_remove_cover
        self.is_favorite = is_favorite
        self.has_local_cover = has_local_cover
        self.on_rename_rom = on_rename_rom
        self.on_delete_rom = on_delete_rom
        self.on_toggle_selection = on_toggle_selection
        self.on_artwork_state = on_artwork_state
        # ``on_open(rom)``: what a plain click does (issue 1040), the game's
        # details on the desktop. Without it a click launches, as before.
        self.on_open = on_open
        # ``on_cancel_open()``: drop a click still waiting to open them.
        self.on_cancel_open = on_cancel_open
        # ``click_opens_details()``: the user's choice (issue 1072), read at
        # every click; without it a click with ``on_open`` opens the details.
        self.click_opens_details = click_opens_details


#: What a card that never drew its achievements has shown: not even "none".
_NOT_SHOWN = object()


class AchievementsCell(Gtk.Box):
    """The Table's achievements cell (issue 1545): the card's language in a row.

    The trophy and the column's text on one line, the card's progress bar
    (the same widget and ``.achievements-bar`` class) under them. In a narrow
    column the text ellipsizes from its end, the percent first, and the
    trophy and the bar stay. The states are the card's: nothing for a game
    with no set (or not checked yet), no bar at 0, the accent when mastered.
    """

    def __init__(self, label):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        self.add_css_class("achievements-cell")
        self.set_valign(Gtk.Align.CENTER)
        self.label = label
        line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self.icon = Gtk.Image.new_from_icon_name(TROPHY_ICON)
        self.icon.set_accessible_role(Gtk.AccessibleRole.PRESENTATION)
        line.append(self.icon)
        line.append(label)
        self.append(line)
        self.bar = Gtk.ProgressBar()
        self.bar.add_css_class("achievements-bar")
        self.bar.set_hexpand(True)
        self.bar.set_can_target(False)
        self.append(self.bar)
        self.show(None, None)

    def show(self, progress, t):
        """Draw ``progress`` (``achievements_cache.Progress`` or None)."""
        if progress is None:
            self.icon.set_visible(False)
            self.bar.set_opacity(0)
            self.remove_css_class("mastered")
            self.label.update_property([Gtk.AccessibleProperty.LABEL], [""])
            return
        self.icon.set_visible(True)
        # Transparent, never hidden: its room stays, so a row is as tall at
        # 0 or with no set as in progress.
        self.bar.set_opacity(1 if progress.awarded else 0)
        self.bar.set_fraction(min(1.0, progress.awarded / progress.total))
        if progress.awarded >= progress.total:
            self.add_css_class("mastered")
        else:
            self.remove_css_class("mastered")
        self.label.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [t("achievements.card.a11y", unlocked=progress.awarded, total=progress.total)],
        )


class RomItem(Gtk.Box):
    """One card. Built empty, then bound to a ROM -- and re-bound to another.

    Everything below the ``-- binding --`` line is what changes when the same
    widget is handed a different game; everything above it is built once and
    survives every rebind.
    """

    NAME_PREVIEW_LIMIT = 30

    def __init__(self, ctx):
        compact = ctx.compact
        super().__init__(
            orientation=(
                Gtk.Orientation.HORIZONTAL if compact else Gtk.Orientation.VERTICAL
            ),
            spacing=(12 if compact else 8),
        )
        self.ctx = ctx
        self.entry = None
        # One named item per game for a screen reader (issue 915); GTK's list
        # item wrapper around it is what carries the position in the set.
        self.set_accessible_role(Gtk.AccessibleRole.LIST_ITEM)
        # Bumped on every bind and every manual refresh: a cover fetch that
        # was in flight when the card moved to another game answers with a
        # stale token and is dropped.
        self._generation = 0
        self.on_launch_callback = ctx.on_launch
        self.on_open_callback = ctx.on_open
        self.on_cancel_open_callback = ctx.on_cancel_open
        self.on_toggle_favorite = ctx.on_toggle_favorite
        self.on_reveal_in_files = ctx.on_reveal_in_files
        self.on_choose_cover = ctx.on_choose_cover
        self.on_remove_cover = ctx.on_remove_cover
        self.on_rename_rom = ctx.on_rename_rom
        self.on_delete_rom = ctx.on_delete_rom
        # Builds the data-driven submenus (shader, and later core/collection).
        self.context_services = ctx.context_services
        # Selection lives in the grid (it spans cards); the card only reports
        # the ctrl-click that toggles it.
        self.on_toggle_selection = ctx.on_toggle_selection
        self.is_favorite = ctx.is_favorite
        self.has_local_cover = ctx.has_local_cover
        self.t = ctx.t
        self.roms_dir = ctx.roms_dir
        # A compact row is the same card laid out sideways: a thumbnail, the
        # title beside it, and the badges at the far end instead of stacked on
        # the artwork, where they would swallow a 64px thumbnail.
        self.compact = compact
        self.zoom = normalize_zoom(ctx.zoom)
        self.cover_width, self.cover_height = ctx.cover_size
        # When set, the card shows a single pre-rendered image: the cover is
        # already composited into the cartridge, so there is no overlay to
        # stack and no geometry to compute here. Resolved per ROM at bind
        # time, because the shell color is a per-ROM setting (issue #79).
        self.cartridge_frame_path = None
        # Pages that mix consoles cannot size the card to one box art shape, so
        # the cover is centred at its own proportions over a uniform backdrop.
        # On a single-console page the card has that console's box shape, and
        # a cover of another shape gets the same treatment, cover by cover
        # (issue #508).
        self.mixed_consoles = ctx.mixed_consoles
        self._backdrop = None
        # Where the art sits in the backdrop: centred, except on a page mixing
        # consoles, where every cartridge and cover stands on the bottom of
        # the slot so the art of one row lines up over its titles (issues 942
        # and 996).
        self._cover_valign = Gtk.Align.CENTER
        self.add_css_class("rom-card")
        if compact:
            self.add_css_class("rom-row")
        # Fixed card size, so the grid lays out on an even lattice: a cell is
        # this plus one gap, and the card is centred in it.
        self.card_size = ctx.card_size
        self.set_size_request(*self.card_size)
        # Centred rather than START-aligned: the card sits centred inside its
        # cell, which is exactly one gap wider than it. A row is the exception:
        # it spans the viewport, so it fills horizontally.
        self.set_halign(Gtk.Align.FILL if compact else Gtk.Align.CENTER)
        self.set_valign(Gtk.Align.CENTER)
        self.set_hexpand(bool(compact))
        self.set_vexpand(False)

        # Click gesture
        gesture = Gtk.GestureClick()
        # Listen to all mouse buttons (primary + secondary for context menu).
        gesture.set_button(0)
        gesture.connect("pressed", self._on_press)
        gesture.connect("released", self.on_click)
        self.add_controller(gesture)

        # Hover effects
        motion = Gtk.EventControllerMotion()
        motion.connect("enter", self._on_hover_enter)
        motion.connect("leave", self._on_hover_leave)
        self.add_controller(motion)

        # Cover art overlay (image + play button on hover)
        self.cover_overlay = Gtk.Overlay()
        self.cover_overlay.add_css_class("rom-art")
        self.cover_overlay.set_size_request(self.cover_width, self.cover_height)
        if compact:
            # Pin the thumbnail column: GTK propagates a child's hexpand up, so
            # without this the artwork column absorbs the row's spare width.
            # The width is the column's, not this cover's, so every title in the
            # list starts at the same indent.
            self.cover_overlay.set_size_request(
                list_thumb_column_width(self.zoom), self.cover_height
            )
            self.cover_overlay.set_hexpand(False)
            self.cover_overlay.set_halign(Gtk.Align.START)

        # Cover image (placeholder initially)
        self.cover_image = (
            FixedSizePicture(*self._cover_target_size())
            if (ctx.cartridge or compact)
            else Gtk.Picture()
        )
        self.cover_image.set_size_request(*self._cover_target_size())
        self.cover_image.set_content_fit(
            Gtk.ContentFit.CONTAIN
            if (self.mixed_consoles or ctx.cartridge or compact)
            else Gtk.ContentFit.COVER
        )
        self.cover_image.set_can_shrink(True)
        self.cover_image.add_css_class("rom-cover")
        # Built once and swapped in and out, rather than rebuilt per bind: on
        # a virtualized grid every scroll step would otherwise throw away a
        # small widget tree and build another one just like it.
        self._placeholder = self._build_placeholder()
        self._showing_placeholder = False
        # What the star, the badges, the menu button and the play icon sit on.
        # The cell itself, except on a page mixing consoles, where the art is
        # smaller than the cell and they follow the art (issue 996).
        self._art_host = self.cover_overlay
        self._art_margin = 0
        self._setup_cover_host()
        self._show_placeholder()

        # Play button overlay (hidden by default)
        self.play_overlay = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.play_overlay.set_valign(Gtk.Align.FILL)
        self.play_overlay.set_halign(Gtk.Align.FILL)
        self.play_overlay.set_hexpand(True)
        self.play_overlay.set_vexpand(True)
        self.play_overlay.set_size_request(self.cover_width, self.cover_height)
        self.play_overlay.add_css_class("play-overlay")
        self.play_overlay.set_visible(False)

        self.play_icon = Gtk.Image.new_from_icon_name("media-playback-start-symbolic")
        self.play_icon.set_pixel_size(scale_length(40, self.zoom))
        self.play_icon.set_halign(Gtk.Align.CENTER)
        self.play_icon.set_valign(Gtk.Align.CENTER)
        self.play_icon.add_css_class("play-icon")
        play_center = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        play_center.set_hexpand(True)
        play_center.set_vexpand(True)
        play_center.set_halign(Gtk.Align.CENTER)
        play_center.set_valign(Gtk.Align.CENTER)
        play_center.append(self.play_icon)
        # "Starting…": the spinner takes the icon's place from the click to
        # the process, over a dimmed cover (issue 904).
        self.launch_spinner = Gtk.Spinner()
        spinner_size = scale_length(36, self.zoom)
        self.launch_spinner.set_size_request(spinner_size, spinner_size)
        self.launch_spinner.set_halign(Gtk.Align.CENTER)
        self.launch_spinner.set_valign(Gtk.Align.CENTER)
        self.launch_spinner.add_css_class("play-icon")
        self.launch_spinner.set_visible(False)
        play_center.append(self.launch_spinner)
        self._launching = False
        self.play_overlay.append(play_center)

        if self._art_host is not self.cover_overlay:
            # It follows the art there, so it must not ask for the cell's size:
            # an overlay child is never given less than it asks for, and the
            # dark layer would spill past the art (issue 996).
            self.play_overlay.set_size_request(-1, -1)
        self._art_host.add_overlay(self.play_overlay)

        # Favouriting is one click away, on the card itself. The star stays
        # visible on a favourite (it is the badge that marks it) and otherwise
        # appears on hover, like the menu button on the other corner.
        self.favorite_button = Gtk.Button.new_from_icon_name("starred-symbolic")
        # Pointer-only: a focusable button here would be a focus stop *inside*
        # the card, so an arrow key would step through the badges instead of
        # moving to the next game. Ctrl+D does the same thing from the keyboard.
        self.favorite_button.set_focusable(False)
        self.favorite_button.set_can_focus(False)
        self.favorite_button.add_css_class("rom-menu-button")
        self.favorite_button.add_css_class("circular")
        self.favorite_button.add_css_class("favorite-badge")
        self.favorite_button.set_halign(Gtk.Align.START)
        self.favorite_button.set_valign(Gtk.Align.CENTER if compact else Gtk.Align.START)
        if not compact:
            self.favorite_button.set_margin_top(6)
            self.favorite_button.set_margin_start(6)
        self.favorite_button.connect("clicked", self._on_favorite_button_clicked)
        self._is_favorite_now = False
        # A tooltip is not an accessible name (issue 915): Orca read these
        # buttons as unnamed. The star's name follows its state in
        # _sync_favorite_button.
        self.favorite_button.update_property(
            [Gtk.AccessibleProperty.LABEL], [self.t("context.favorite.add")]
        )
        if not compact:
            self._art_host.add_overlay(self.favorite_button)

        # "This ROM has no artwork" must be visible in *every* view mode. In
        # the default cartridge shelf a cover-less ROM renders as a blank
        # cartridge rather than the generic placeholder, so nothing
        # distinguished it from one whose art simply had not loaded (#127).
        self.artwork_badge = Gtk.Image.new_from_icon_name("image-missing-symbolic")
        self.artwork_badge.add_css_class("artwork-missing-badge")
        self.artwork_badge.set_tooltip_text(self.t("rom.artwork.missing"))
        # Named, so the state the icon conveys is not conveyed by the icon alone.
        self.artwork_badge.set_accessible_role(Gtk.AccessibleRole.IMG)
        self.artwork_badge.update_property(
            [Gtk.AccessibleProperty.LABEL], [self.t("rom.artwork.missing")]
        )
        self.artwork_badge.set_visible(False)
        self.artwork_badge.set_halign(Gtk.Align.END)
        self.artwork_badge.set_valign(Gtk.Align.END)
        if not compact:
            self.artwork_badge.set_margin_bottom(6)
            self.artwork_badge.set_margin_end(6)
            self._art_host.add_overlay(self.artwork_badge)

        # Right-click is not obvious to everyone, so the same menu is one click
        # away from a button that appears on hover.
        self.menu_button = Gtk.Button.new_from_icon_name("view-more-symbolic")
        # Pointer-only, same as the star: the Menu key opens this menu from the
        # keyboard without turning the button into a focus stop inside the card.
        self.menu_button.set_focusable(False)
        self.menu_button.set_can_focus(False)
        self.menu_button.add_css_class("rom-menu-button")
        self.menu_button.add_css_class("circular")
        self.menu_button.set_halign(Gtk.Align.END)
        self.menu_button.set_valign(Gtk.Align.CENTER if compact else Gtk.Align.START)
        if not compact:
            self.menu_button.set_margin_top(6)
            self.menu_button.set_margin_end(6)
        self.menu_button.set_tooltip_text(self.t("context.more_options"))
        self.menu_button.update_property(
            [Gtk.AccessibleProperty.LABEL], [self.t("context.more_options")]
        )
        self.menu_button.set_visible(False)
        self.menu_button.connect("clicked", self._on_menu_button_clicked)
        if not compact:
            self._art_host.add_overlay(self.menu_button)

        # A game with an automatic save state says Play will pick it up
        # where it was left (issue 910). Bottom-left, where nothing else sits.
        self.resume_badge = Gtk.Image.new_from_icon_name("media-playback-start-symbolic")
        self.resume_badge.add_css_class("resume-badge")
        self.resume_badge.set_tooltip_text(self.t("card.resume.tooltip"))
        self.resume_badge.set_accessible_role(Gtk.AccessibleRole.IMG)
        self.resume_badge.update_property(
            [Gtk.AccessibleProperty.LABEL], [self.t("card.resume.tooltip")]
        )
        self.resume_badge.set_visible(False)
        self.resume_badge.set_halign(Gtk.Align.START)
        self.resume_badge.set_valign(Gtk.Align.END)
        if not compact:
            self.resume_badge.set_margin_bottom(6)
            self.resume_badge.set_margin_start(6)
            self._art_host.add_overlay(self.resume_badge)

        # The play status (issue 1171): bottom-left, beside the resume badge
        # when that one shows. Grid cards only; the Table has a column.
        self.status_badge = Gtk.Image()
        self.status_badge.add_css_class("status-badge")
        self.status_badge.set_accessible_role(Gtk.AccessibleRole.IMG)
        self.status_badge.set_visible(False)
        self.status_badge.set_halign(Gtk.Align.START)
        self.status_badge.set_valign(Gtk.Align.END)
        self.status_badge.set_can_target(False)
        self._shown_status = ""
        if not compact:
            self.status_badge.set_margin_bottom(6)
            self.status_badge.set_margin_start(6)
            self._art_host.add_overlay(self.status_badge)

        # RetroAchievements (issue 1026): unlocked/total top-right, where the
        # menu button only shows on hover (style.css hides the pill then),
        # and a thin bar of the progress along the art's bottom edge.
        self.achievements_pill = None
        self.achievements_bar = None
        if not compact:
            self.achievements_pill = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            self.achievements_pill.add_css_class("achievements-pill")
            self.achievements_pill.append(Gtk.Image.new_from_icon_name(TROPHY_ICON))
            self.achievements_label = Gtk.Label()
            self.achievements_pill.append(self.achievements_label)
            self.achievements_pill.set_halign(Gtk.Align.END)
            self.achievements_pill.set_valign(Gtk.Align.START)
            self.achievements_pill.set_margin_top(6)
            self.achievements_pill.set_margin_end(6)
            self.achievements_pill.set_can_target(False)
            self.achievements_pill.set_visible(False)
            self._art_host.add_overlay(self.achievements_pill)
            self.achievements_bar = Gtk.ProgressBar()
            self.achievements_bar.add_css_class("achievements-bar")
            self.achievements_bar.set_valign(Gtk.Align.END)
            self.achievements_bar.set_can_target(False)
            self.achievements_bar.set_visible(False)
            self._art_host.add_overlay(self.achievements_bar)

        # List rows carry the inbox idiom: a checkbox at the start of the row,
        # always visible, reflecting and driving this ROM's selection
        # (issue #78). Clicking it must never launch the game.
        self.select_check = None
        if compact:
            self.select_check = Gtk.CheckButton()
            self.select_check.set_valign(Gtk.Align.CENTER)
            self.select_check.set_tooltip_text(self.t("selection.row_checkbox"))
            self._select_check_guard = False
            self.select_check.connect("toggled", self._on_select_check_toggled)
            self.append(self.select_check)

        self.append(self.cover_overlay)
        # A Table with its art column off (issue 1039): the title starts
        # right after the checkbox.
        self.art_shown = ctx.table_art != TABLE_ART_NONE
        self.cover_overlay.set_visible(self.art_shown)

        # A card only has its own width for the title, so the caption is cut to
        # what fits -- which is a function of the zoom, or a zoomed-out card
        # would be stretched wider by its own label. A row has the whole
        # viewport to run the title along and is ellipsized instead.
        self._preview_limit = max(8, int(round(self.NAME_PREVIEW_LIMIT * self.zoom)))

        # ROM name, plus the console it belongs to when the page mixes consoles
        # -- always in a row, where it reads as the platform column.
        text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text_box.set_valign(Gtk.Align.CENTER)
        text_box.set_hexpand(bool(compact))
        label_align = Gtk.Align.START if compact else Gtk.Align.CENTER
        self.name_label = Gtk.Label()
        self.name_label.set_halign(label_align)
        self.name_label.set_xalign(0.0 if compact else 0.5)
        if compact or ctx.fit_titles:
            # In Big Picture too: GtkGridView sizes every column to the widest
            # card it has built, so one long title in the couch layout's big
            # font made the columns overflow the screen and the games scroll
            # sideways (issue 954). Ellipsized, a title never widens its card.
            self.name_label.set_ellipsize(Pango.EllipsizeMode.END)
        else:
            self.name_label.set_ellipsize(Pango.EllipsizeMode.NONE)
        if not compact:
            self.name_label.set_max_width_chars(self._preview_limit + 3)
        self.name_label.add_css_class("rom-title")
        text_box.append(self.name_label)

        self.console_label = None
        if self.mixed_consoles or compact or ctx.play_caption is not None:
            self.console_label = Gtk.Label()
            self.console_label.set_halign(label_align)
            self.console_label.set_xalign(0.0 if compact else 0.5)
            if not compact:
                self.console_label.set_max_width_chars(self._preview_limit + 3)
            self.console_label.set_ellipsize(Pango.EllipsizeMode.END)
            self.console_label.add_css_class("caption")
            self.console_label.add_css_class("dim-label")
            self.console_label.add_css_class("rom-console")
            text_box.append(self.console_label)

        # A Table row's title is a column of its own width (issue 1039),
        # shared with the header's Title; it only takes the row's spare room
        # when no column follows it.
        self.title_cell = None
        if compact and ctx.title_chars:
            self.title_cell = TableCell(
                text_box,
                TABLE_TITLE_COLUMN,
                TABLE_TITLE_MIN_CHARS,
                ctx.title_chars,
                widths=ctx.column_widths,
                shrink=True,
                expand=not ctx.table_columns,
            )
            group = ctx.column_groups.get(TITLE_GROUP)
            if group is not None:
                group.add_widget(self.title_cell)
            if ctx.table_columns:
                # A hairline on the edge of every column a column follows
                # (issue 1543), where the header's resize handle is.
                self.title_cell.add_css_class("table-divider")
            self.append(self.title_cell)
        else:
            self.append(text_box)

        # One fixed-width cell per Table column (issue 1023), the same width
        # the page's header gives it, so they line up without measuring.
        self.column_labels = []
        #: The achievements column's trophy and bar (issue 1545), when shown.
        self.achievements_cell = None
        # Each sits in a cell as wide as its column (issue 1039): the
        # default width in characters, or the one the user dragged it to.
        last = len(ctx.table_columns) - 1
        for index, field in enumerate(ctx.table_columns):
            label = Gtk.Label()
            label.set_xalign(0.0)
            label.set_valign(Gtk.Align.CENTER)
            label.set_ellipsize(Pango.EllipsizeMode.END)
            label.add_css_class("dim-label")
            label.add_css_class("rom-column")
            content = label
            if field == ACHIEVEMENTS_COLUMN:
                self.achievements_cell = AchievementsCell(label)
                content = self.achievements_cell
            cell = TableCell(
                content,
                field,
                TABLE_COLUMN_CHARS[field],
                TABLE_COLUMN_CHARS[field],
                widths=ctx.column_widths,
            )
            group = ctx.column_groups.get(field)
            if group is not None:
                group.add_widget(cell)
            if index < last and self.title_cell is not None:
                cell.add_css_class("table-divider")
            self.append(cell)
            self.column_labels.append((field, label))

        if self.column_labels and self.title_cell is not None:
            # The row's spare room goes after the columns, never between the
            # title and its data (issue 1039).
            spacer = Gtk.Box()
            spacer.set_hexpand(True)
            self.append(spacer)

        if compact:
            # Badges at the end of the row: the star stays put (it marks a
            # favourite) and the menu button appears on hover, as on a card.
            badges = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            badges.set_valign(Gtk.Align.CENTER)
            badges.append(self.favorite_button)
            badges.append(self.menu_button)
            if self.column_labels:
                # The menu button only shows on hover: with columns after
                # the title, the row must not change width when it does.
                badges.set_size_request(TABLE_BADGES_WIDTH, -1)
                badges.set_halign(Gtk.Align.END)
            self.append(badges)

        self._context_popover = None
        self._action_group = None
        self._fade_next_apply = False
        # The pool job fetching this card's art, while one is pending: the
        # grid promotes it when the card is on screen (issue 899).
        self._fetch_job = None

    # -- binding -----------------------------------------------------------

    @property
    def rom(self):
        """The ROM this card is showing, or None while it is unbound."""
        return self.entry.rom if self.entry is not None else None

    @property
    def selected(self):
        return bool(self.entry is not None and self.entry.selected)

    def bind(self, entry):
        """Show ``entry``'s game on this card.

        Every piece of per-ROM state is re-established here, because the card
        may be arriving from a completely different game: whatever the last
        bind left behind is wrong now.
        """
        self.entry = entry
        self._generation += 1
        rom = entry.rom
        # A recycled card may have been mid-launch for another game.
        self.set_launching(False)
        self.cartridge_frame_path = self.ctx.frame_for_rom(rom)

        self.sync_name()
        self.sync_play_state()
        self.sync_columns()
        self.sync_achievements()

        self._sync_favorite_button(self.is_favorite(rom))
        self.artwork_badge.set_visible(entry.has_artwork is False)
        self._sync_patch_state(rom)
        self._sync_accessible_description()
        self.set_selected(entry.selected)
        # Any hover/focus affordance belongs to the card that just left.
        self.remove_css_class("rom-card-hover")
        self.play_overlay.set_visible(False)
        # Until a cartridge arrives, the card shows the placeholder, a box:
        # a recycled card whose next game has no art keeps the dark overlay.
        self.play_overlay.remove_css_class("cartridge")
        self.menu_button.set_visible(False)
        self.set_opacity(1.0)
        self._fade_next_apply = False
        # Drops the previous game's texture: on a page of thousands this is
        # what keeps memory bounded by the screenful rather than the library.
        self._show_placeholder()
        self._start_cover_fetch()

    def _sync_patch_state(self, rom):
        """A ROM patch whose base ROM is not in the library is dimmed, and
        says why (issue 1169)."""
        if rom_patches.patch_status(rom) == rom_patches.STATUS_BASE_MISSING:
            self.add_css_class("patch-base-missing")
        else:
            self.remove_css_class("patch-base-missing")

    def unbind(self):
        """Release the game this card was showing, texture included."""
        if self._context_popover is not None:
            # Its anchor is about to show another game. Closing it emits
            # "closed", which clears the reference and unparents it.
            self._context_popover.popdown()
        self._generation += 1
        self.entry = None
        self.set_selected(False)
        self.remove_css_class("rom-card-hover")
        self.set_striped(False)
        self.play_overlay.set_visible(False)
        # Until a cartridge arrives, the card shows the placeholder, a box:
        # a recycled card whose next game has no art keeps the dark overlay.
        self.play_overlay.remove_css_class("cartridge")
        self.menu_button.set_visible(False)
        self._show_placeholder()

    def _start_cover_fetch(self):
        entry = self.entry
        if entry is None:
            return
        token = self._generation
        rom = entry.rom
        roms_dir = self.roms_dir
        # Inside a cartridge frame the label sticker is what belongs there.
        # The box art is still looked for after it, but only to know whether
        # the ROM has artwork at all: it is never drawn as a label (#457).
        # Asked of the card's own shell, not the page: a page mixing consoles
        # in cartridge view has games with no shell drawn (issue 942).
        # A game case's window takes the box art itself (issue 1415).
        kinds = (LABEL_ART, COVER_ART) if self.cartridge_frame_path and not shows_cover(rom["console"]) else (COVER_ART,)

        def _worker():
            # First thing, before any disk work: a job queued for a card that
            # has since moved on (a zoom replaces every card on the page)
            # costs a token compare and nothing else (issue 899).
            if self._is_stale(token):
                return
            path = entry.art_path
            if path is ART_UNRESOLVED:
                path = resolve_local_art(rom, roms_dir, kinds)
                entry.art_path = path
            self._on_cover_fetched(entry, token, rom, path)

        self._fetch_job = cover_cache.submit(_worker)

    def promote_pending_fetch(self):
        """Move this card's fetch, if still queued, to the front of the pool.

        Called by the grid for the cards that are actually on screen after a
        layout pass, so they get their art before the rows GTK keeps around
        them (issue 899). Returns whether a job was promoted.
        """
        job = self._fetch_job
        if job is None or job.done():
            self._fetch_job = None
            return False
        return job.promote()

    def _is_stale(self, token):
        return token != self._generation

    @classmethod
    def _truncate_name(cls, name, limit=None):
        limit = cls.NAME_PREVIEW_LIMIT if limit is None else limit
        if len(name) <= limit:
            return name
        return f"{name[:limit]}..."

    def _build_placeholder(self):
        """The styled "no artwork yet" box shown before (and instead of) a cover."""
        placeholder = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        placeholder.set_valign(Gtk.Align.CENTER)
        placeholder.set_halign(Gtk.Align.CENTER)
        placeholder.set_hexpand(True)
        placeholder.set_vexpand(True)
        placeholder.set_size_request(*self._cover_target_size())
        placeholder.add_css_class("rom-cover-placeholder")

        icon = Gtk.Image.new_from_icon_name("applications-games-symbolic")
        icon.set_pixel_size(scale_length(48, self.zoom))
        icon.set_halign(Gtk.Align.CENTER)
        icon.set_valign(Gtk.Align.CENTER)
        icon.add_css_class("placeholder-icon")
        placeholder_center = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        placeholder_center.set_hexpand(True)
        placeholder_center.set_vexpand(True)
        placeholder_center.set_halign(Gtk.Align.CENTER)
        placeholder_center.set_valign(Gtk.Align.CENTER)
        placeholder_center.append(icon)

        # The empty cover is exactly where someone notices art is missing, so
        # the fix starts there rather than through the context menu. Reuses
        # the artwork search (issue 1097: Pick another match…) with its name and CRC32
        # searches -- no editing filenames by hand (#127).
        if not self.compact and self.context_services is not None:
            search_btn = Gtk.Button(label=self.t("rom.artwork.search"))
            search_btn.add_css_class("flat")
            search_btn.add_css_class("artwork-search-button")
            # Pointer-only, like the other in-card buttons: a focus stop here
            # would make an arrow key step through the card's insides.
            search_btn.set_focusable(False)
            search_btn.set_can_focus(False)
            search_btn.set_halign(Gtk.Align.CENTER)
            search_btn.update_property(
                [Gtk.AccessibleProperty.LABEL], [self.t("rom.artwork.search")]
            )
            search_btn.connect("clicked", self._on_search_artwork_clicked)
            placeholder_center.append(search_btn)

        placeholder.append(placeholder_center)
        return placeholder

    def _show_placeholder(self):
        self.cover_image.set_visible(False)
        # Explicitly dropped rather than left for the next bind to overwrite:
        # the paintable is the card's share of the library's memory, and an
        # unbound card must not keep it.
        self.cover_image.set_paintable(None)
        self._size_cover_image(*self._cover_target_size())
        if self._backdrop is not None:
            # A recycled card may have last shown a cartridge, which takes
            # the backdrop's fill away (issue 942).
            self._backdrop.add_css_class("rom-cover-backdrop")
        if not self._showing_placeholder:
            self._set_cover_widget(self._placeholder)
            self._showing_placeholder = True

    def _show_cover_image(self):
        if self._showing_placeholder:
            self._set_cover_widget(self.cover_image)
            self._showing_placeholder = False
        self.cover_image.set_visible(True)

    def _on_cover_fetched(self, entry, token, rom, cover_path):
        """Called on a worker thread once the cover path is resolved.

        The decode happens *here*, not in the idle callback. It used to be
        handed to the main thread, which serialised every JPEG/PNG decode and
        rescale in the library onto the one thread that cannot afford it
        (issue #128). Only assigning the result to a widget has to be on the
        main loop, and that is all the idle callback does now.

        The answer is recorded on the *entry* even when the card has already
        moved on to another game: it is that ROM's artwork state, which the
        "without artwork" filter needs whether or not anything is showing it.
        """
        # Recorded before the composite branch, so it is right in cartridge
        # mode too -- where a cover-less ROM still takes the normal image
        # path and would otherwise look identical to one with art (#127).
        entry.has_artwork = bool(cover_path)
        GLib.idle_add(self._sync_artwork_state, entry, token)
        if self._is_stale(token):
            # The card is showing a different game now. The decode below would
            # be thrown away, so it is not started at all.
            return
        if not self.art_shown:
            # The path was still looked for: the "without artwork" filter
            # needs the answer. The art itself is never drawn here.
            return
        if self.cartridge_frame_path:
            pixbuf = self._cartridge_pixbuf(entry, rom, cover_path)
            if pixbuf is not None:
                GLib.idle_add(self._apply_cover_pixbuf, token, pixbuf, True)
                return
        if cover_path:
            width, height = self._cover_target_size()
            key = entry.cover_key or cover_cache.cache_key(cover_path, width, height)
            pixbuf = cover_cache.load_cover(cover_path, width, height, key=key)
            if pixbuf is not None:
                entry.cover_key = key
                GLib.idle_add(self._apply_cover_pixbuf, token, pixbuf, False)
                return
        # No cover, or one that would not decode -- cover_cache logs the
        # latter, so a corrupt file is no longer indistinguishable from a
        # missing one.
        GLib.idle_add(self._restore_placeholder, token)

    def _cartridge_pixbuf(self, entry, rom, cover_path):
        """The decoded cartridge composite for this game, or None.

        Compose the label into the cartridge (cached on disk, so this only
        costs anything the first time). A ROM with no label renders as a
        blank cartridge instead of the generic icon, keeping the shelf
        consistent -- and that includes a ROM that has box art: cropped into
        the sticker, a box cover is not a label, it is a broken-looking
        cartridge (issue #457).

        The composite's path and its decode key are kept on the entry, so a
        rebind of the same game neither re-checks the disk cache nor stats
        the composite (issue 907). A remembered composite that will not
        decode any more -- pruned from the disk cache -- is rendered again
        once before the card gives up on the cartridge.
        """
        label_path = cover_path if is_label_art(cover_path) or shows_cover(rom["console"]) else None
        scale = self.ctx.render_scale
        # The slot holds the shadow margin; the cartridge is drawn between.
        width = self.cover_width - 2 * self.ctx.shadow_pad
        if self.mixed_consoles:
            # Fitted into the page's uniform slot: a tall shell is drawn
            # narrower so its height fits too (issue 996).
            width = cartridge_width_in_slot(
                self.cartridge_frame_path,
                (width, self.cover_height - 2 * self.ctx.shadow_pad),
            )
        elif self.compact:
            # A Table row's thumbnail column (issue 1039), the same way.
            width = cartridge_width_in_slot(self.cartridge_frame_path, self._cover_target_size())
        wanted = (str(self.cartridge_frame_path), width, scale)
        for attempt in (0, 1):
            if entry.composite_key != wanted:
                composite = cartridge_render.render_cartridge(
                    label_path,
                    self.cartridge_frame_path,
                    rom["console"],
                    rom["name"],
                    width=width,
                    scale=scale,
                )
                entry.composite_key = wanted
                entry.composite_path = str(composite) if composite else None
                entry.composite_pixbuf_key = None
            composite = entry.composite_path
            if not composite:
                return None
            # Full resolution: the composite is already the card's shape, and
            # the full-size art is what keeps it sharp on HiDPI.
            key = entry.composite_pixbuf_key or cover_cache.cache_key(composite)
            pixbuf = cover_cache.load_cover(composite, key=key)
            if pixbuf is not None:
                entry.composite_pixbuf_key = key
                return pixbuf
            if attempt == 0 and entry.composite_pixbuf_key is not None:
                # Remembered from before and gone from the disk since.
                entry.composite_key = None
                continue
            return None
        return None  # pragma: no cover - the loop returns on both attempts

    def _restore_placeholder(self, token):
        if self._is_stale(token) or self._is_abandoned():
            return False
        self._show_placeholder()
        return False

    def _on_search_artwork_clicked(self, _button):
        rom = self.rom
        if self.context_services is None or rom is None:
            return
        logger.info("rom artwork: search from empty cover rom=%s", rom.get("name"))
        self.context_services.win.open_artwork_match(rom, COVER_ART)

    def _sync_artwork_state(self, entry, token):
        """Reflect the resolved artwork state (main thread only)."""
        if self._is_abandoned():
            return False
        if not self._is_stale(token):
            self.artwork_badge.set_visible(entry.has_artwork is False)
        if self.ctx.on_artwork_state:
            self.ctx.on_artwork_state(entry)
        return False

    def _is_abandoned(self):
        """Has this card left the window while its cover was being fetched?

        Switching playlist replaces the whole grid, and the covers already in
        flight for the page just left keep finishing and keep scheduling main
        thread work for cards nobody can see. A few quick switches between
        large playlists queued hundreds of those, all competing with the page
        actually on screen (issue #291). The decode itself is not wasted: it
        lands in the shared cover cache, so coming back is faster.
        """
        return self.get_root() is None

    def _apply_cover_pixbuf(self, token, pixbuf, full_resolution):
        """Hand an already-decoded cover to the widget (main thread only)."""
        if self._is_stale(token) or self._is_abandoned():
            return False
        try:
            if self._backdrop is not None:
                if full_resolution:
                    self._fit_cartridge_to(pixbuf)
                else:
                    self._fit_cover_to(pixbuf)
            # One texture per cached pixbuf, cover or composite: a rebind to
            # art the cache still holds re-attaches it rather than uploading
            # it again (issue 902).
            self.cover_image.set_paintable(texture_for(pixbuf))
            # Set on every apply, either way: the grid recycles cards, and one
            # that last showed a cartridge must not hand its look to a cover.
            # Only once the art is attached, so a failed attach leaves the
            # previous art with its own look.
            self._set_cartridge_look(full_resolution)
            self._show_cover_image()
            if self._fade_next_apply:
                self._fade_next_apply = False
                self._animate_cover_reveal()
        except Exception:
            logger.exception("cover: could not attach art to the card")
        return False  # Don't repeat idle callback

    def _set_cartridge_look(self, cartridge):
        """Shadow the cartridge's outline, or the cover's box.

        Only a cartridge composite arrives at full resolution. Its picture
        drops ``rom-cover`` (a box shadow and rounded corners, which drew a
        rectangle around the cartridge) for ``rom-cartridge``, whose shadow
        follows the composite's alpha (issue 725). The play overlay drops its
        dark layer over a cartridge for the same reason: it fills the image's
        whole box.
        """
        add, drop = (
            ("rom-cartridge", "rom-cover") if cartridge else ("rom-cover", "rom-cartridge")
        )
        self.cover_image.remove_css_class(drop)
        self.cover_image.add_css_class(add)
        if cartridge:
            self.play_overlay.add_css_class("cartridge")
        else:
            self.play_overlay.remove_css_class("cartridge")

    def _fit_cover_to(self, pixbuf):
        """Fill the card with this cover, or show it whole on the backdrop.

        Both the fit and the size are set every time, whichever way it goes:
        the grid recycles cards, and one that last showed a cover whole must
        not hand its fit and size to a filling cover bound after it.
        """
        art_size = (pixbuf.get_width(), pixbuf.get_height())
        card_size = (self.cover_width, self.cover_height)
        if self.mixed_consoles:
            self._fit_cover_to_slot(art_size)
            return
        self._backdrop.add_css_class("rom-cover-backdrop")
        self._set_cover_valign(Gtk.Align.CENTER)
        self._set_art_margin(0)
        if cover_fills_box(art_size, card_size):
            self.cover_image.set_content_fit(Gtk.ContentFit.COVER)
            self._size_cover_image(*card_size)
            return
        # Shrink the widget to the scaled art so the rounded corners and
        # shadow hug the cover, not the empty area around it. Never in a row
        # (it has no backdrop): there the thumbnail box is a column shared with
        # every other row, and resizing it per cover would stagger the titles.
        # Never past the box: art decoded for a larger card (one the grid has
        # since shrunk, issue 1527) would grow the card and its whole row.
        if art_size[0] > card_size[0] or art_size[1] > card_size[1]:
            art_size = fit_in_slot(art_size, card_size)
        self.cover_image.set_content_fit(Gtk.ContentFit.CONTAIN)
        self._size_cover_image(*art_size)

    def _fit_cover_to_slot(self, art_size):
        """Stand a cover on the bottom of the page's uniform slot (issue 996).

        A page mixing consoles fits every cover into the same slot, the way
        its cartridges are, and drops the backdrop: around art that stands on
        the slot's bottom edge it would draw a box. In cartridge view the slot
        carries the shadow margin of the composites on every side, and the
        cover keeps the same margin, so a cover and a cartridge of one row
        stand on the same line.
        """
        pad = self.ctx.shadow_pad
        slot = (max(1, self.cover_width - 2 * pad), max(1, self.cover_height - 2 * pad))
        self._backdrop.remove_css_class("rom-cover-backdrop")
        self._set_cover_valign(Gtk.Align.END)
        # Around the art overlay, not the picture: the badges on the overlay
        # then sit on the cover's own corners.
        self._set_art_margin(pad)
        self.cover_image.set_content_fit(Gtk.ContentFit.CONTAIN)
        self._size_cover_image(*fit_in_slot(art_size, slot))

    def _set_art_margin(self, margin):
        """The transparent margin around the art inside its slot.

        On a page mixing consoles it goes around the art overlay, so the
        badges riding on it stay on the art; the placeholder, which takes the
        whole slot, gets it back when the art returns.
        """
        self._art_margin = margin
        if self._art_host is self.cover_overlay:
            target = self.cover_image
        elif self._art_host.get_child() is self.cover_image:
            target = self._art_host
        else:
            return
        _set_margins(target, margin)

    def _fit_cartridge_to(self, pixbuf):
        """Stand a cartridge on the bottom of the card's slot, with nothing behind it.

        Only a page mixing consoles in cartridge view gets here (issue 942):
        every card has the same slot (issue 996), and each draws its own
        console's shell, already rendered at the size that fits it. The composite is rendered at the display's scale, so
        its slot is its pixel size divided by that scale. The backdrop that
        fills the cell around a cover would draw a box around the cartridge.
        """
        scale = self.ctx.render_scale
        self._backdrop.remove_css_class("rom-cover-backdrop")
        self._set_cover_valign(Gtk.Align.END)
        # The composite carries its shadow margin in its own pixels.
        self._set_art_margin(0)
        self.cover_image.set_content_fit(Gtk.ContentFit.CONTAIN)
        self._size_cover_image(pixbuf.get_width() // scale, pixbuf.get_height() // scale)

    def _set_cover_valign(self, align):
        self._cover_valign = align
        if self._art_host is not self.cover_overlay:
            # The picture fills the art overlay; the overlay is what stands
            # in the slot, so the badges on it go wherever the art goes.
            if self._art_host.get_child() is self.cover_image:
                self._art_host.set_valign(align)
            return
        self.cover_image.set_valign(align)

    def _size_cover_image(self, width, height):
        """Size the picture inside the backdrop, a fixed slot included."""
        self.cover_image.set_size_request(width, height)
        set_slot_size = getattr(self.cover_image, "set_slot_size", None)
        if set_slot_size is not None:
            set_slot_size(width, height)

    def _cover_target_size(self):
        if self.compact:
            # The shared column, so a wide cover can use all of it and a narrow
            # one is centred in it rather than shrinking the slot.
            return list_thumb_column_width(self.zoom), self.cover_height
        return self.cover_width, self.cover_height

    def _setup_cover_host(self):
        # A row never gets the backdrop: it exists to fill a uniform *card* box,
        # and inside a horizontal row its expanding child makes the whole
        # thumbnail column stretch, shoving every title to a different indent.
        # Nor does a cartridge: the composite is already the card's shape.
        if not self.compact and (self.mixed_consoles or not self.ctx.cartridge):
            # Uniform box: a cover that does not match it keeps its own shape
            # and the leftover area is filled by a subtle backdrop instead of
            # cropping the art.
            self._backdrop = Gtk.Box()
            self._backdrop.set_size_request(self.cover_width, self.cover_height)
            self._backdrop.add_css_class("rom-cover-backdrop")
            self.cover_overlay.set_child(self._backdrop)
            if self.mixed_consoles:
                # The art is smaller than the cell on this page: the corner
                # badges ride on an overlay that is exactly the art (issue 996).
                self._art_host = Gtk.Overlay()
                self._art_host.add_css_class("rom-art-host")
                self._art_host.set_hexpand(True)
                self._art_host.set_vexpand(True)
                self._backdrop.append(self._art_host)
            self._set_cover_widget(self.cover_image)
            return

        self.cover_overlay.set_child(self.cover_image)

    def _set_cover_widget(self, widget):
        if self._art_host is not self.cover_overlay:
            self._set_art_host_child(widget)
            return
        if self._backdrop is not None:
            child = self._backdrop.get_first_child()
            if child is widget:
                return
            if child:
                self._backdrop.remove(child)
            # The expands hand the child the whole box; the aligns then centre it
            # inside that space. Without the expands a Gtk.Box packs it left.
            widget.set_hexpand(True)
            widget.set_vexpand(True)
            widget.set_halign(Gtk.Align.CENTER)
            widget.set_valign(
                self._cover_valign if widget is self.cover_image else Gtk.Align.CENTER
            )
            self._backdrop.append(widget)
            return
        self.cover_overlay.set_child(widget)

    def _set_art_host_child(self, widget):
        """Show the picture or the placeholder in the art overlay (issue 996).

        The picture fills the overlay and the overlay hugs it, standing on
        the slot's bottom edge; the placeholder takes the whole slot, as on
        every other page. Both set on every swap: the grid recycles cards.
        """
        host = self._art_host
        if host.get_child() is not widget:
            host.set_child(widget)
        widget.set_hexpand(False)
        widget.set_vexpand(False)
        widget.set_halign(Gtk.Align.FILL)
        widget.set_valign(Gtk.Align.FILL)
        if widget is self.cover_image:
            host.set_halign(Gtk.Align.CENTER)
            host.set_valign(self._cover_valign)
            _set_margins(host, self._art_margin)
        else:
            host.set_halign(Gtk.Align.FILL)
            host.set_valign(Gtk.Align.FILL)
            _set_margins(host, 0)

    def _sync_favorite_button(self, is_favorite):
        self._is_favorite_now = bool(is_favorite)
        self.favorite_button.set_icon_name(
            "starred-symbolic" if is_favorite else "non-starred-symbolic"
        )
        self.favorite_button.set_tooltip_text(
            self.t("context.favorite.remove") if is_favorite else self.t("context.favorite.add")
        )
        if is_favorite:
            self.favorite_button.add_css_class("favorite-on")
        else:
            self.favorite_button.remove_css_class("favorite-on")
        # A favourite says so even when the pointer is elsewhere.
        self.favorite_button.set_visible(
            self._is_favorite_now or self.has_css_class("rom-card-hover")
        )
        self.favorite_button.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [self.t("context.favorite.remove" if is_favorite else "context.favorite.add")],
        )

    def _on_favorite_button_clicked(self, _button):
        self.toggle_favorite()

    def set_selected(self, selected):
        """Paint the selection. The flag itself lives on the entry."""
        selected = bool(selected)
        if selected:
            self.add_css_class("rom-card-selected")
        else:
            self.remove_css_class("rom-card-selected")
        # Keep the list-row checkbox honest without re-entering the toggle
        # handler (the guard breaks the feedback loop).
        if self.select_check is not None and self.select_check.get_active() != selected:
            self._select_check_guard = True
            self.select_check.set_active(selected)
            self._select_check_guard = False

    def _on_select_check_toggled(self, check):
        if self._select_check_guard or self.entry is None:
            return
        if self.on_toggle_selection:
            # A checkbox is a plain toggle: no range semantics.
            self.on_toggle_selection(self.entry, True, False)

    def _on_hover_enter(self, controller, x, y):
        if self.entry is None:
            return
        self.play_overlay.set_visible(True)
        self.menu_button.set_visible(True)
        self.favorite_button.set_visible(True)
        self.add_css_class("rom-card-hover")

    def _on_hover_leave(self, controller):
        if not self._launching:
            self.play_overlay.set_visible(False)
        # Keep the button around while its own menu is open, otherwise it
        # vanishes from under the pointer the moment the popover takes over.
        if self._context_popover is None:
            self.menu_button.set_visible(False)
        self.favorite_button.set_visible(self._is_favorite_now)
        self.remove_css_class("rom-card-hover")

    def set_focus_visual(self, focused):
        """Mirror the hover affordances for keyboard/gamepad focus.

        Driven by the grid: focus lands on the list-item wrapper, which is
        this card's *parent*, so a focus controller on the card itself would
        never see it.
        """
        if focused:
            if self.entry is None:
                return
            self.play_overlay.set_visible(True)
            self.menu_button.set_visible(True)
            self.favorite_button.set_visible(True)
            return
        if self.has_css_class("rom-card-hover"):
            return  # the pointer is still on the card; leave hover in charge
        if not self._launching:
            self.play_overlay.set_visible(False)
        if self._context_popover is None:
            self.menu_button.set_visible(False)
        self.favorite_button.set_visible(self._is_favorite_now)

    def set_launching(self, launching):
        """Show or clear the "Starting…" state (issue 904).

        Set on the click, cleared when the process is up or the launch
        failed: the spinner over a dimmed cover is the one-frame answer to
        the click, where nothing used to change until RetroArch's window.
        """
        launching = bool(launching)
        if launching == self._launching:
            return
        self._launching = launching
        self.play_icon.set_visible(not launching)
        self.launch_spinner.set_visible(launching)
        self.launch_spinner.set_spinning(launching)
        self.cover_overlay.set_opacity(0.55 if launching else 1.0)
        if launching:
            self.play_overlay.set_visible(True)
        elif not self.has_css_class("rom-card-hover"):
            self.play_overlay.set_visible(False)

    @property
    def launching(self):
        return self._launching

    def _on_menu_button_clicked(self, button):
        # Anchor the menu under the button. Coordinates are relative to the
        # card, which is what the popover is parented to.
        ok, bounds = button.compute_bounds(self)
        if ok:
            self._show_context_menu(
                bounds.get_x() + bounds.get_width() / 2,
                bounds.get_y() + bounds.get_height(),
            )
        else:
            self._show_context_menu()

    def _on_press(self, gesture, n_press, _x, _y):
        """The second press of a double-click drops the details it was about
        to open (issue 1040), before its release: a press held past the
        double-click time would otherwise let them open over the game."""
        if n_press >= 2 and gesture.get_current_button() == Gdk.BUTTON_PRIMARY:
            if self.on_cancel_open_callback:
                self.on_cancel_open_callback()

    def on_click(self, gesture, n_press, x, y):
        rom = self.rom
        if rom is None:
            return
        button = gesture.get_current_button()
        logger.info(
            "rom card click: button=%s presses=%s rom=%s console=%s path=%s x=%.1f y=%.1f",
            button,
            n_press,
            rom.get("name"),
            rom.get("console"),
            rom.get("path"),
            x,
            y,
        )
        if button == Gdk.BUTTON_SECONDARY:
            self._show_context_menu(x, y)
            return
        if button != Gdk.BUTTON_PRIMARY:
            return
        # Modifier clicks build the selection (issue #78): Ctrl toggles this
        # card, Shift ranges from the anchor, Ctrl+Shift adds the range. A
        # modifier click must never launch the game.
        state = gesture.get_current_event_state()
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        shift = bool(state & Gdk.ModifierType.SHIFT_MASK)
        if self.on_toggle_selection:
            self.on_toggle_selection(self.entry, ctrl, shift)
        if ctrl or shift:
            return
        # "Clicking a game opens its details" (issues 1040, 1072): every
        # plain click opens them, the play icon on the hovered cover and a
        # double-click included, so a click never starts a game by accident;
        # Play is in the details. The grid holds a single click for the
        # double-click time, so the dialog never appears under the second
        # click, and opens at once on that second click. Off, a click plays,
        # and the grid's debounce keeps a double-click from starting the game
        # twice (issue #236).
        if self.on_open_callback and self._click_opens_details():
            # A third click of the same burst opens nothing more.
            if n_press <= 2:
                self.on_open_callback(rom, at_once=n_press == 2)
        elif self.on_launch_callback:
            self.on_launch_callback(rom)

    def _click_opens_details(self):
        check = self.ctx.click_opens_details
        return True if check is None else bool(check())

    def _sync_accessible_description(self):
        """What a screen reader says for this card (issue 915).

        The name is the game's title; the description carries the console,
        the favorite and artwork states and the play time, so nothing the
        badges show is conveyed by an icon alone.
        """
        entry = self.entry
        if entry is None:
            return
        rom = entry.rom
        self.update_property([Gtk.AccessibleProperty.LABEL], [entry.display_name])
        parts = [get_system_display_name(rom["console"])]
        if self._is_favorite_now:
            parts.append(self.t("a11y.card.favorite"))
        if entry.has_artwork is False:
            parts.append(self.t("rom.artwork.missing"))
        if self.resume_badge.get_visible():
            parts.append(self.t("card.resume.tooltip"))
        if self._shown_status:
            parts.append(self.t(play_status.label_key(self._shown_status)))
        describe = self.ctx.accessible_caption or self.ctx.play_caption
        caption = describe(rom) if describe else None
        if caption:
            parts.append(caption)
        progress = self._achievements_progress()
        if progress is not None:
            parts.append(
                self.t("achievements.card.a11y", unlocked=progress.awarded, total=progress.total)
            )
        self.update_property([Gtk.AccessibleProperty.DESCRIPTION], [", ".join(parts)])

    def set_striped(self, striped):
        """The Table's alternate row background (issue 1059); rows only."""
        if striped and self.compact:
            self.add_css_class("rom-row-alt")
        else:
            self.remove_css_class("rom-row-alt")

    def set_position_in_set(self, position, total):
        """Tell the screen reader "item n of m" (issue 915); the grid knows the order."""
        if position is None or total <= 0:
            return
        self.update_relation(
            [Gtk.AccessibleRelation.POS_IN_SET, Gtk.AccessibleRelation.SET_SIZE],
            [int(position) + 1, int(total)],
        )

    def sync_name(self):
        """The name under the art: the game's display title (issue 1082)."""
        entry = self.entry
        if entry is None:
            return
        full_name = entry.display_name
        if rom_patches.patch_status(entry.rom) == rom_patches.STATUS_BASE_MISSING:
            # Why the card is dimmed (issue 1169).
            self.set_tooltip_text(f"{full_name}\n{self.t('patch.status.missing')}")
        else:
            self.set_tooltip_text(full_name)
        self.name_label.set_label(
            full_name if self.compact else self._truncate_name(full_name, self._preview_limit)
        )
        self.name_label.set_tooltip_text(full_name)

    def sync_columns(self):
        """Fill the Table cells from the game's metadata (issue 1023), and
        the play status badge (issue 1171)."""
        rom = self.rom
        if rom is None:
            return
        self.sync_status()
        if not self.column_labels:
            return
        lookup = self.ctx.metadata_value
        for field, label in self.column_labels:
            value = lookup(str(rom.get("path", "")), field) if lookup else ""
            if field == "status":
                # The status's name, not the id the store keeps.
                value = self.t(play_status.label_key(value)) if value else ""
            if field == "rating":
                # Stars on screen, words for the screen reader (issue 1082).
                spoken = self.t("details.rating.value", value=value) if value else ""
                label.set_label(rating_stars(value))
                label.set_tooltip_text(spoken or None)
                label.update_property([Gtk.AccessibleProperty.LABEL], [spoken])
                continue
            label.set_label(value)
            label.set_tooltip_text(value or None)
        if self.achievements_cell is not None:
            self.achievements_cell.show(self._achievements_progress(), self.t)

    def _status_now(self):
        lookup = self.ctx.metadata_value
        rom = self.rom
        if lookup is None or rom is None:
            return ""
        return play_status.clean(lookup(str(rom.get("path", "")), "status"))

    def sync_status(self):
        """The play status badge (issue 1171): only for the statuses in
        :data:`play_status.BADGED`, and never on a Table row."""
        status = self._status_now()
        before, self._shown_status = self._shown_status, status
        shown = not self.compact and status in play_status.BADGED
        self.status_badge.set_visible(shown)
        for name in play_status.STATUSES:
            self.status_badge.remove_css_class(f"status-{name}")
        if shown:
            name = self.t(play_status.label_key(status))
            self.status_badge.set_from_icon_name(play_status.ICONS[status])
            self.status_badge.add_css_class(f"status-{status}")
            self.status_badge.set_tooltip_text(name)
            self.status_badge.update_property([Gtk.AccessibleProperty.LABEL], [name])
        self._place_status_badge()
        if status != before:
            # The screen reader says the status too: keep it current.
            self._sync_accessible_description()

    def _place_status_badge(self):
        """Beside the resume badge when it shows, in the corner otherwise."""
        if self.compact:
            return
        self.status_badge.set_margin_start(34 if self.resume_badge.get_visible() else 6)

    def _achievements_progress(self):
        rom = self.rom
        if rom is None or self.ctx.achievements is None:
            return None
        progress = self.ctx.achievements(str(rom.get("path", "")))
        if progress is None or not progress.total:
            return None
        return progress

    def achievements_stale(self):
        """Whether the progress shown is not the cache's any more (issue 1050)."""
        return self._achievements_progress() != getattr(self, "_shown_progress", _NOT_SHOWN)

    def sync_achievements(self):
        """The trophy pill and the progress bar (issue 1026)."""
        progress = self._achievements_progress()
        self._shown_progress = progress
        if self.achievements_pill is None:
            return
        self.achievements_pill.set_visible(progress is not None)
        self.achievements_bar.set_visible(bool(progress and progress.awarded))
        if progress is None:
            self._sync_accessible_description()
            return
        self.achievements_label.set_label(f"{progress.awarded}/{progress.total}")
        if progress.awarded >= progress.total:
            self.achievements_pill.add_css_class("mastered")
        else:
            self.achievements_pill.remove_css_class("mastered")
        self.achievements_bar.set_fraction(min(1.0, progress.awarded / progress.total))
        self._sync_accessible_description()

    def sync_play_state(self):
        """The caption under the title and the resume badge, from the game's history (issue 910)."""
        rom = self.rom
        if rom is None:
            return
        if self.console_label is not None:
            caption = self.ctx.play_caption(rom) if self.ctx.play_caption else None
            self.console_label.set_label(caption or get_system_display_name(rom["console"]))
        self.resume_badge.set_visible(
            bool(self.ctx.has_auto_state and self.ctx.has_auto_state(rom))
        )
        self._place_status_badge()

    def supports_label(self):
        """Whether this ROM's console has a cartridge to put a sticker on.

        Meaningful whether or not the cartridge look is switched on now, so it
        is asked of the console rather than of the card. A game case shows
        the box art instead (issue 1415): nothing to stick on it.
        """
        rom = self.rom
        return (
            rom is not None
            and cartridge_frame_svg(rom["console"]) is not None
            and not shows_cover(rom["console"])
        )

    def _ensure_action_group(self):
        if self._action_group is not None:
            return
        group = Gio.SimpleActionGroup()
        for name, handler in (
            ("toggle-favorite", self._act_toggle_favorite),
            ("reveal-in-files", self._act_reveal_in_files),
            ("choose-cover", self._act_choose_cover),
            ("remove-cover", self._act_remove_cover),
            ("choose-label", self._act_choose_label),
            ("remove-label", self._act_remove_label),
            ("rename", self._act_rename),
            ("delete", self._act_delete),
            ("details", self._act_details),
            ("metadata", self._act_metadata),
        ):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", handler)
            group.add_action(action)
        self.insert_action_group("rom", group)
        self._action_group = group

    def show_context_menu(self, x=None, y=None):
        """Open this card's context menu.

        Public because the gamepad controller and the grid's own key handler
        both open it from outside the card; they used to call the underscored
        name across a module boundary (issue #237).
        """
        self._show_context_menu(x, y)

    @property
    def context_popover(self):
        """The open context popover, or None. Read by the controller, which
        moves focus into it once it is up."""
        return self._context_popover

    def toggle_favorite(self):
        """Star or unstar this card's ROM, as the context entry would.

        Public because the star badge, the grid's ``Ctrl+D`` and the gamepad's
        Ⓨ all come through here rather than through the menu action.

        It called *itself* from the split in issue #238 -- so every one of
        those three paths died with a RecursionError instead of favoriting
        anything, and only the context-menu entry still worked (issue #382).
        """
        self._act_toggle_favorite(None, None)

    def _show_context_menu(self, x=None, y=None):
        rom = self.rom
        if rom is None:
            return
        logger.info(
            "rom context menu open: rom=%s console=%s path=%s",
            rom.get("name"),
            rom.get("console"),
            rom.get("path"),
        )
        self._ensure_action_group()

        popover = build_context_popover(card_menu_entries(self))
        popover.set_parent(self)
        if x is not None and y is not None:
            popover.set_pointing_to(Gdk.Rectangle(x=int(x), y=int(y), width=1, height=1))
        popover.connect("closed", self._on_context_popover_closed)
        self._context_popover = popover
        # Through the shared owner, so the keyboard and gamepad paths cannot
        # stack a second menu on top of one that is already up (issue #275).
        present_context_popover(popover)

    def _on_context_popover_closed(self, popover):
        if self._context_popover is popover:
            self._context_popover = None
        # The pointer may have left the card while the menu was up.
        if not self.has_css_class("rom-card-hover"):
            self.menu_button.set_visible(False)
        unparent_when_idle(popover)

    def _act_details(self, _action, _param):
        self.open_details()

    def open_details(self):
        """The game details dialog (issue 913), through the window that owns it."""
        rom = self.rom
        if rom is None or self.context_services is None:
            return
        logger.info("rom context action: details rom=%s", rom.get("name"))
        self.context_services.win.open_game_details(rom)

    def _act_metadata(self, _action, _param):
        rom = self.rom
        if rom is None or self.context_services is None:
            return
        logger.info("rom context action: metadata rom=%s", rom.get("name"))
        self.context_services.win.edit_metadata_for(rom)

    def _act_toggle_favorite(self, _action, _param):
        rom = self.rom
        if rom is None:
            return
        logger.info("rom context action: toggle_favorite rom=%s", rom.get("name"))
        self._sync_favorite_button(self.on_toggle_favorite(rom))

    def _act_rename(self, _action, _param):
        rom = self.rom
        if rom is None:
            return
        logger.info("rom context action: rename rom=%s", rom.get("name"))
        if self.on_rename_rom:
            self.on_rename_rom(rom)

    def _act_delete(self, _action, _param):
        rom = self.rom
        if rom is None:
            return
        logger.info("rom context action: delete rom=%s", rom.get("name"))
        if self.on_delete_rom:
            self.on_delete_rom([rom])

    def _act_reveal_in_files(self, _action, _param):
        rom = self.rom
        if rom is None:
            return
        logger.info("rom context action: reveal_in_files rom=%s", rom.get("name"))
        self.on_reveal_in_files(rom)

    def _act_choose_cover(self, _action, _param):
        rom = self.rom
        if rom is None:
            return
        logger.info("rom context action: choose_cover rom=%s", rom.get("name"))
        self.on_choose_cover(rom, self._refresh_cover_after_change, COVER_ART)

    def _act_remove_cover(self, _action, _param):
        rom = self.rom
        if rom is None:
            return
        logger.info("rom context action: remove_cover rom=%s", rom.get("name"))
        self.on_remove_cover(rom, self._refresh_cover_after_change, COVER_ART)

    def _act_choose_label(self, _action, _param):
        rom = self.rom
        if rom is None:
            return
        logger.info("rom context action: choose_label rom=%s", rom.get("name"))
        self.on_choose_cover(rom, self._refresh_cover_after_change, LABEL_ART)

    def _act_remove_label(self, _action, _param):
        rom = self.rom
        if rom is None:
            return
        logger.info("rom context action: remove_label rom=%s", rom.get("name"))
        self.on_remove_cover(rom, self._refresh_cover_after_change, LABEL_ART)

    def _refresh_cover_after_change(self, fade=False):
        # ``fade`` cross-fades the card when the new art lands (issue #187):
        # what separates covers "filling in" during a sync from glitchy
        # popping. Off for every other refresh path.
        if self.entry is None:
            return
        # Whatever was remembered about the art is what just changed.
        self.entry.forget_artwork()
        self._fade_next_apply = bool(fade)
        self._generation += 1
        self._start_cover_fetch()

    def _animate_cover_reveal(self):
        self.set_opacity(0.0)
        target = Adw.PropertyAnimationTarget.new(self, "opacity")
        animation = Adw.TimedAnimation.new(self, 0.0, 1.0, 280, target)
        # Held on the card: the animation object must outlive this frame.
        self._reveal_animation = animation
        animation.play()

    def set_cartridge_frame(self, frame_path):
        """Swap the shell SVG and re-compose the card (per-ROM color change).

        Only meaningful on a card already drawn as a cartridge; the geometry is
        identical across a console's shell variants, so the card size holds.
        """
        if not self.cartridge_frame_path or not frame_path:
            return
        if str(frame_path) == str(self.cartridge_frame_path):
            return
        self.cartridge_frame_path = frame_path
        self._refresh_cover_after_change()


class _PinnedWidthLayout(Gtk.BoxLayout):
    """A box layout whose natural width is its minimum (issue 1534)."""

    def do_measure(self, widget, orientation, for_size):
        minimum, natural, min_baseline, nat_baseline = Gtk.BoxLayout.do_measure(
            self, widget, orientation, for_size
        )
        if orientation == Gtk.Orientation.HORIZONTAL:
            natural = minimum
        return minimum, natural, min_baseline, nat_baseline


class FitRomItem(RomItem):
    """Big Picture's card: as wide as its pinned size, never wider (issue 1534).

    A card is centred in its cell at its natural width, and a picture's
    natural width is its texture's: a full-resolution cover, or a long
    title, made a card wider than its cover, so the cover's backdrop and the
    focus reached into the next game's gap (seen on GBA). The cell's spare
    width belongs to the gap, so the card's layout reports its minimum --
    the pinned size -- as its natural width too.
    """

    def __init__(self, ctx):
        super().__init__(ctx)
        old = self.get_layout_manager()
        layout = _PinnedWidthLayout()
        layout.set_orientation(old.get_orientation())
        layout.set_spacing(old.get_spacing())
        self.set_layout_manager(layout)
