"""A game's details in Big Picture: a page of their own (issues 914, 957, 975).

The desktop keeps everything about one game in ``ui/game_details.py``, an
``Adw.Dialog``. Big Picture gives it the whole screen instead: A on a game
opens ``GameDetailsPage``, the art large on the left and, on the right, the
title, Play, the save states and the per-game settings (``GameDetail``). A
on a row changes the setting or opens a chooser for it; every action calls
the same window method the desktop dialog does, so the two never disagree
about what a change means.

``load(rom)`` rebuilds a detail for another game, which is also what the
shoulders do on the page.
"""

import logging
from datetime import datetime
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, GLib, Graphene, Gtk, Pango

from openemux.ui import steam_flow
from openemux.core import (
    cartridge_colors, cartridge_render, core_options, cover_cache, play_status, save_history, save_states,
)
from openemux.core.big_picture_shelf import css_class
from openemux.core.rom_actions import can_rename
from openemux.core.collections import KIND_SMART
from openemux.core.config import COVER_ART_TYPE_BOXART, COVER_ART_TYPE_CARTRIDGE_LABEL
from openemux.core.game_metadata import display_title
from openemux.core.paths import display_text
from openemux.core.scraper import COVER_ART, LABEL_ART, find_local_art, resolve_local_art
from openemux.core.systems import get_system_display_name
from openemux.ui import graphics_dialog, save_history_ui
from openemux.ui.bigpicture.theme import px
from openemux.ui.bigpicture.widgets import (
    ROW_ACTION,
    ROW_CHOICE,
    BigPage,
    Row,
    button_content,
    icon_button,
    make_badge,
    bp_scroller,
    note,
    once,
)
from openemux.ui.console_icons import ConsolePixelArt, console_texture, console_texture_1x
from openemux.ui.library_achievements import duration_text

logger = logging.getLogger(__name__)

#: Whether the detail line shows the game's median time to beat when it is
#: cached (issue 1172). Big Picture never fetches it itself.
BIG_PICTURE_TIME_TO_BEAT = True

#: The cover, at scale 1.0, in px: the pixbuf is decoded to fit twice this,
#: so it stays sharp on any screen; the ``bp-details-cover`` rule sizes it
#: (``cover_w`` and ``cover_h`` in the theme).
COVER_SIZE = (480, 600)
#: A save state's screenshot on its tile, at scale 1.0.
STATE_THUMBNAIL = 72
#: The chooser id that stands for "the console default".
CONSOLE_DEFAULT = ""
#: The chooser id of "Find the best settings" in the Graphics list (issue 1530).
GRAPHICS_FIND = "__find__"
#: The chooser id of the "New playlist" option.
NEW_PLAYLIST = "__new__"
#: The card's share of the page, across and down (issue 1535); never less
#: than its content needs, never more than the page.
CARD_WIDTH = 0.75
CARD_HEIGHT = 0.88
#: The ids of the artwork chooser's options.
ART_FETCH = "fetch"
ART_CHOOSE = "choose"
ART_REMOVE = "remove"


def stamp(mtime):
    """A save state's date and time, the way the desktop writes it."""
    return datetime.fromtimestamp(mtime).strftime("%d/%m/%Y %H:%M")


def shown_title(win, rom):
    """The name a game is shown under: its title, else its file's (issue 1082)."""
    return display_text(display_title(rom, win.game_metadata))


def console_mark(console_id, size):
    """The console's pixel art at ``size`` px, or the generic pad icon."""
    texture = console_texture(console_id)
    if texture is None:
        icon = Gtk.Image.new_from_icon_name("input-gaming-symbolic")
        icon.set_pixel_size(size)
        return icon
    icon = ConsolePixelArt([texture, console_texture_1x(console_id)], grid=True)
    icon.set_size_request(size, size)
    return icon


def snapshot_of(widget):
    """A still image of ``widget`` as it is drawn now, or None (issue 1535).

    The card's backdrop. A widget not drawn yet (no size, or unmapped)
    gives an image with no size, and then the card stands over the page's
    plain background instead.
    """
    if widget is None or widget.get_width() <= 0 or widget.get_height() <= 0:
        return None
    image = Gtk.WidgetPaintable.new(widget).get_current_image()
    if image is None or image.get_intrinsic_width() <= 0 or image.get_intrinsic_height() <= 0:
        return None
    return image


class CardFrame(Gtk.Widget):
    """Its child centred at a share of its own size: the details card (issue 1535).

    CSS has no percentages in GTK; this gives the card ``CARD_WIDTH`` of the
    page across and ``CARD_HEIGHT`` down, never less than the card's minimum
    (so a short window or a big text size scrolls the card's column instead
    of clipping it) and never more than the page.
    """

    def __init__(self, child, width=CARD_WIDTH, height=CARD_HEIGHT):
        super().__init__()
        self.child = child
        self.fraction = (width, height)
        child.set_parent(self)

    def do_measure(self, orientation, for_size):
        minimum, natural, _bmin, _bnat = self.child.measure(orientation, -1)
        return minimum, natural, -1, -1

    def do_size_allocate(self, width, height, baseline):
        min_w = self.child.measure(Gtk.Orientation.HORIZONTAL, -1)[0]
        card_w = min(width, max(min_w, int(width * self.fraction[0])))
        min_h = self.child.measure(Gtk.Orientation.VERTICAL, card_w)[0]
        card_h = min(height, max(min_h, int(height * self.fraction[1])))
        box = Gdk.Rectangle()
        box.x, box.y = (width - card_w) // 2, (height - card_h) // 2
        box.width, box.height = card_w, card_h
        self.child.size_allocate(box, -1)

    def do_dispose(self):
        if self.child is not None:
            self.child.unparent()
            self.child = None
        Gtk.Widget.do_dispose(self)


def _point(x, y):
    return Graphene.Point().init(x, y)


class CoverFrame(Gtk.Overlay):
    """The cover at the size the theme says, whatever the picture's own size.

    A ``Gtk.Picture`` asks for its paintable's natural size, and the cover
    is decoded at twice the display size to stay sharp; measured on its own
    it would push the whole column out. The spacer underneath is what gets
    measured (its size comes from the ``bp-details-cover`` rule), and the
    picture is drawn over it, fitted inside. A placeholder icon stands in
    while there is nothing on disk.
    """

    def __init__(self):
        super().__init__()
        spacer = Gtk.Box()
        spacer.add_css_class("bp-details-cover")
        self.set_child(spacer)
        self.placeholder = Gtk.Image.new_from_icon_name("image-x-generic-symbolic")
        self.placeholder.add_css_class("bp-cover-placeholder")
        self.placeholder.add_css_class("dim-label")
        self.placeholder.set_halign(Gtk.Align.CENTER)
        self.placeholder.set_valign(Gtk.Align.CENTER)
        self.add_overlay(self.placeholder)
        self.set_measure_overlay(self.placeholder, False)
        self.picture = Gtk.Picture()
        self.picture.set_content_fit(Gtk.ContentFit.CONTAIN)
        self.picture.set_can_shrink(True)
        self.picture.add_css_class("rom-cover")
        self.picture.set_visible(False)
        self.add_overlay(self.picture)
        self.set_measure_overlay(self.picture, False)
        self.set_clip_overlay(self.picture, True)

    def show_paintable(self, paintable):
        self.picture.set_paintable(paintable)
        self.picture.set_visible(paintable is not None)
        self.placeholder.set_visible(paintable is None)


class StateTile(Gtk.Button):
    """A save state in the pane: its screenshot or an icon, a name, a date.

    A on it launches the game into that state. The automatic one plays the
    game the ordinary way, which resumes it: that is what Play does too.
    """

    def __init__(self, title, caption, thumbnail=None, size=STATE_THUMBNAIL,
                 icon_name="media-floppy-symbolic", on_activate=None):
        super().__init__()
        self.slot = None
        self.on_activate = on_activate
        self.add_css_class("bp-state")
        self.add_css_class("flat")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_valign(Gtk.Align.CENTER)
        # Decoded to the badge's size and shown as an image with that pixel
        # size: a picture measured for the tile's width would ask for the
        # screenshot's height at that width and make this tile taller than
        # its neighbours. A screenshot that will not decode is an icon, not
        # an error.
        pixbuf = cover_cache.load_cover(str(thumbnail), size, size) if thumbnail else None
        if pixbuf is not None:
            from openemux.ui.rom_card import texture_for

            self.badge = Gtk.Image.new_from_paintable(texture_for(pixbuf))
            self.badge.set_pixel_size(size)
            self.badge.add_css_class("bp-badge")
        else:
            self.badge = make_badge(icon_name=icon_name)
        self.badge.set_halign(Gtk.Align.CENTER)
        self.badge.set_valign(Gtk.Align.CENTER)
        box.append(self.badge)
        self.name_label = Gtk.Label(label=title)
        self.name_label.add_css_class("bp-tile-name")
        self.name_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.name_label.set_max_width_chars(14)
        box.append(self.name_label)
        self.caption = Gtk.Label(label=caption or "")
        self.caption.add_css_class("bp-tile-count")
        self.caption.set_ellipsize(Pango.EllipsizeMode.END)
        self.caption.set_max_width_chars(18)
        self.caption.set_visible(bool(caption))
        box.append(self.caption)
        self.set_child(box)
        self.connect("clicked", lambda _b: self.on_activate() if self.on_activate else None)


class GameDetail(Gtk.Box):
    """One game, as a card over the page it came from (issues 957, 975, 1535).

    Along the top, a stripe in the console's colour. Below it, two columns:
    the art with "Search artwork…" under it, which stays put; and, in a
    scroller of its own, the console's icon and name, the title with its
    pencil, "Console · Core · played", one row of Continue (Play when the
    game left no automatic state), Restart, the favorite star and the
    options, then the save states, the starting points and every per-game
    row, the file's path last.
    """

    def __init__(self, shell):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.shell = shell
        self.win = shell.win
        t = self.t = shell.win.t
        self.rom = None
        #: The graphics test this page started (issue 1530), or None.
        self._test = None
        #: ``(path, index)`` of a game hidden from this page (issue 1459).
        self._step_anchor = None
        #: The stripe's console class now, so the next console's replaces it.
        self._stripe_class = None
        #: ``(console, size)`` the eyebrow's icon was drawn for.
        self._icon_key = None
        self._states = []
        self._cover_job = 0
        self.state_tiles = []
        self.starting_point_tiles = []
        self.add_css_class("bp-detail")
        self.add_css_class("bp-details-card")
        self.set_overflow(Gtk.Overflow.HIDDEN)

        # The console's colour along the card's top edge (issue 1535).
        self.stripe = Gtk.Box()
        self.stripe.add_css_class("bp-details-stripe")
        self.append(self.stripe)

        columns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=48)
        columns.add_css_class("bp-details-columns")
        columns.set_vexpand(True)
        self.append(columns)
        art = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        art.add_css_class("bp-details-side")
        columns.append(art)
        info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        info.add_css_class("bp-details-info")
        info.set_hexpand(True)
        # The right column scrolls; the art beside it does not.
        self.info_scroller = bp_scroller(info)
        self.info_scroller.set_hexpand(True)
        columns.append(self.info_scroller)

        self.cover = CoverFrame()
        self.cover.set_halign(Gtk.Align.CENTER)
        art.append(self.cover)
        self.artwork_button = Gtk.Button()
        self.artwork_button.add_css_class("bp-pill-button")
        self.artwork_button.set_halign(Gtk.Align.CENTER)
        self.artwork_button.set_child(
            button_content("system-search-symbolic", t("big_picture.pane.search_artwork"))
        )
        self.artwork_button.connect("clicked", lambda _b: self._open_artwork_chooser())
        art.append(self.artwork_button)

        # The console's pixel icon and its name in small caps.
        self.console_line = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.console_line.add_css_class("bp-details-console-line")
        self.console_icon_host = Gtk.Box()
        self.console_icon_host.set_valign(Gtk.Align.CENTER)
        self.console_line.append(self.console_icon_host)
        self.console_label = Gtk.Label(xalign=0.0)
        self.console_label.add_css_class("bp-details-console")
        self.console_label.set_hexpand(True)
        self.console_label.set_wrap(True)
        self.console_label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.console_line.append(self.console_label)
        info.append(self.console_line)

        title_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        title_row.set_halign(Gtk.Align.START)
        self.title_label = Gtk.Label(xalign=0.0)
        self.title_label.add_css_class("bp-pane-title")
        self.title_label.set_wrap(True)
        self.title_label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.title_label.set_lines(2)
        self.title_label.set_ellipsize(Pango.EllipsizeMode.END)
        title_row.append(self.title_label)
        self.rename_button = icon_button("document-edit-symbolic", t("context.rename"), self._on_rename)
        self.rename_button.set_valign(Gtk.Align.CENTER)
        title_row.append(self.rename_button)
        info.append(title_row)
        self.meta_label = Gtk.Label(xalign=0.0)
        self.meta_label.add_css_class("bp-pane-meta")
        self.meta_label.set_ellipsize(Pango.EllipsizeMode.END)
        info.append(self.meta_label)

        # Continue · Restart · ★ · ⋯ (issue 1535); Left and Right walk them.
        self.play_button = Gtk.Button()
        self.play_button.add_css_class("bp-play")
        self.play_label = Gtk.Label(label=t("details.play"))
        play_box = button_content("media-playback-start-symbolic", self.play_label)
        play_box.set_halign(Gtk.Align.CENTER)
        self.play_button.set_child(play_box)
        self.play_button.connect("clicked", lambda _b: self._on_play())
        self.restart_button = Gtk.Button()
        self.restart_button.add_css_class("bp-plain-button")
        self.restart_button.set_child(button_content("view-refresh-symbolic", t("big_picture.details.restart")))
        self.restart_button.connect("clicked", lambda _b: self._on_start_fresh())
        self.favorite_button = icon_button("non-starred-symbolic", t("hints.favorite"), self._toggle_favorite)
        self.options_button = icon_button("view-more-symbolic", t("hints.options"), lambda: self.open_options())
        # Settings changed inside RetroArch for this game (issue 1567).
        self.discard_changes_button = Gtk.Button()
        self.discard_changes_button.add_css_class("bp-plain-button")
        self.discard_changes_button.set_child(
            button_content("edit-undo-symbolic", t("details.retroarch_changes.discard"))
        )
        self.discard_changes_button.connect("clicked", lambda _b: self.ask_discard_changes())
        self.changes_badge = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.changes_badge.add_css_class("bp-changes-badge")
        self.changes_badge.set_halign(Gtk.Align.START)
        self.changes_badge.set_margin_top(8)
        self.changes_badge.append(Gtk.Image.new_from_icon_name("dialog-warning-symbolic"))
        self.changes_badge.append(Gtk.Label(label=t("details.retroarch_changes")))
        info.append(self.changes_badge)
        self.actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        self.actions.add_css_class("bp-details-actions")
        self.actions.set_margin_top(8)
        self.actions.set_halign(Gtk.Align.START)
        for button in (
            self.play_button, self.restart_button, self.favorite_button, self.options_button,
            self.discard_changes_button,
        ):
            button.set_valign(Gtk.Align.CENTER)
            self.actions.append(button)
        info.append(self.actions)
        # A says what it does on the focused control: the hint bar follows
        # every move inside the card, which stays one navigator context.
        self.win.connect("notify::focus-widget", self._on_focus_moved)

        states_title = Gtk.Label(label=t("big_picture.pane.states"), xalign=0.0)
        states_title.add_css_class("bp-section-title")
        states_title.set_margin_top(14)
        info.append(states_title)
        self.states_empty = Gtk.Label(label=t("big_picture.pane.states.empty"), xalign=0.0)
        self.states_empty.add_css_class("bp-pane-meta")
        self.states_empty.set_wrap(True)
        info.append(self.states_empty)
        self.states_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        states_scroller = bp_scroller(self.states_box, horizontal=True)
        self.states_scroller = states_scroller
        info.append(states_scroller)

        # The game's starting points (issue 1215), only when it has some.
        self.points_title = Gtk.Label(label=t("details.group.starting_points"), xalign=0.0)
        self.points_title.add_css_class("bp-section-title")
        self.points_title.set_margin_top(14)
        info.append(self.points_title)
        self.points_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.points_scroller = bp_scroller(self.points_box, horizontal=True)
        info.append(self.points_scroller)

        rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        rows.set_margin_top(12)
        # Playing together from here as on Android (issue 1258): a chooser
        # with the context menu's Host and Join, on the games it offers them.
        self.play_together_row = Row(
            t("netplay.menu.play_together"), kind=ROW_ACTION, on_activate=self._open_play_together
        )
        # The play status (issue 1171), chosen with the pad like the core.
        self.status_row = Row(t("context.status"), kind=ROW_CHOICE, on_activate=self._open_status_chooser)
        self.core_row = Row(t("context.core"), kind=ROW_CHOICE, on_activate=self._open_core_chooser)
        self.shader_row = Row(t("context.shader"), kind=ROW_CHOICE, on_activate=self._open_shader_chooser)
        # The game's Graphics settings (issue 1530): a list of them, then each one's values.
        self.graphics_row = Row(t("graphics.title"), kind=ROW_CHOICE, on_activate=self._open_graphics)
        self.color_row = Row(
            t("context.cartridge_color"), kind=ROW_CHOICE, on_activate=self._open_color_chooser
        )
        self.playlists_row = Row(
            t("details.group.collections"), kind=ROW_ACTION, on_activate=self._open_playlists_chooser
        )
        # The in-game save's history (issue 1168): the copies in a list, A on
        # one asks, then restores it.
        self.save_history_row = Row(
            t("details.save_history.row"), kind=ROW_ACTION, on_activate=self._open_save_history
        )
        # Steam (issue 1164): add the game to Steam's library, or take it out.
        self.steam_row = Row(t("steam.menu.add"), kind=ROW_ACTION, on_activate=self._toggle_steam)
        self.steam_art_row = Row(
            t("steam.menu.artwork"), kind=ROW_ACTION, on_activate=self._open_steam_artwork
        )
        # Out of the library, or back in it (issue 1459).
        self.hide_row = Row(
            t("context.hide"), t("big_picture.details.hide.subtitle"), kind=ROW_ACTION, on_activate=self._toggle_hidden
        )
        for row in (self.play_together_row, self.status_row, self.core_row, self.shader_row,
                    self.graphics_row, self.color_row, self.playlists_row, self.save_history_row,
                    self.steam_row, self.steam_art_row, self.hide_row):
            rows.append(row)
        steam = steam_flow.flow_for(self.win)
        if steam is not None:
            steam.listeners.append(self._on_steam_changed)
        info.append(rows)
        self.path_note = note("")
        self.path_note.set_margin_top(8)
        info.append(self.path_note)

    # -- loading a game -----------------------------------------------------------
    def load(self, rom):
        """Show ``rom``: every row re-read, the cover fetched in the background."""
        self.rom = rom
        self.title_label.set_label(shown_title(self.win, rom))
        # An arcade set keeps its set name (issue 1142).
        self.rename_button.set_visible(can_rename(rom))
        self.path_note.set_label(str(rom.get("path", "")))
        self._read_states()
        self._sync_meta()
        self._sync_play_rows()
        self._sync_settings()
        self._sync_playlists()
        self._sync_steam()
        self.sync_save_history()
        self._build_states()
        self.build_starting_points()
        self._load_cover()

    def refresh(self):
        """Re-read the game shown, its art kept: a game just ended (issue 957).

        Playing it leaves new save states, an automatic one (Play becomes
        Continue) and a "played" line; the page must not keep the old ones.
        A state tile that held the focus is rebuilt, so the focus goes to Play.
        """
        if self.rom is None:
            return False
        focus = self.win.get_focus()
        in_states = focus is not None and (
            focus.is_ancestor(self.states_box) or focus.is_ancestor(self.points_box)
        )
        self._read_states()
        self._sync_meta()
        self._sync_play_rows()
        self.sync_save_history()
        self._build_states()
        self.build_starting_points()
        if in_states:
            self.play_button.grab_focus()
        return True

    def _read_states(self):
        rom = self.rom
        states_dir = self.win.config_manager.get_console_states_dir(rom["console"])
        self._states = save_states.list_states(states_dir, rom["path"])

    def _sync_meta(self):
        """``Nintendo (NES) · Nestopia · never played``, Android's line."""
        win, rom, t = self.win, self.rom, self.t
        parts = [
            win.sidebar.label_for(rom.get("console", "")),
            self._effective_core_label(),
            win.play_caption(rom) or t("details.never_played"),
        ]
        status = self._status()
        if status:
            parts.append(t(play_status.label_key(status)))
        self.status_row.set_value(t(play_status.label_key(status)))
        # RetroAchievements (issue 1026): "15/40 achievements" when it has a set.
        achievements = getattr(win, "achievements", None)
        progress = achievements.progress_for(str(rom.get("path", ""))) if achievements is not None else None
        if progress is not None and progress.total:
            parts.append(t("big_picture.details.achievements", unlocked=progress.awarded, total=progress.total))
        # Its median time to beat when the details already fetched it (issue
        # 1172): read from the cache, never asked for from here.
        if achievements is not None and BIG_PICTURE_TIME_TO_BEAT:
            beat = duration_text(t, achievements.time_to_beat(str(rom.get("path", ""))))
            if beat:
                parts.append(t("big_picture.details.time_to_beat", time=beat))
        self.meta_label.set_label(" · ".join(part for part in parts if part))
        self._sync_console()
        favorite = win._is_favorite_rom(rom)
        self.favorite_button.set_icon_name("starred-symbolic" if favorite else "non-starred-symbolic")
        if favorite:
            self.favorite_button.add_css_class("bp-on")
        else:
            self.favorite_button.remove_css_class("bp-on")

        hidden = win.hidden_games.is_hidden(rom)
        self.hide_row.title_label.set_label(t("context.unhide") if hidden else t("context.hide"))
        self.hide_row.set_subtitle(
            t("big_picture.details.unhide.subtitle") if hidden else t("big_picture.details.hide.subtitle")
        )

    def _sync_console(self):
        """The eyebrow (icon and name) and the stripe's colour, for the game's console."""
        console = str(self.rom.get("console", ""))
        self.console_label.set_label(self.win.sidebar.label_for(console).upper())
        stripe = css_class(console)
        if stripe != self._stripe_class:
            if self._stripe_class is not None:
                self.stripe.remove_css_class(self._stripe_class)
            self.stripe.add_css_class(stripe)
            self._stripe_class = stripe
        # Drawn again for another console or another scale (the page is kept
        # for the session, and the screen can change under it).
        key = (console, px("details_console_icon", self.shell.scale()))
        if key != self._icon_key:
            self._icon_key = key
            child = self.console_icon_host.get_first_child()
            if child is not None:
                self.console_icon_host.remove(child)
            self.console_icon_host.append(console_mark(*key))

    def is_favorite(self):
        return self.favorite_button.has_css_class("bp-on")

    def _effective_core_label(self):
        core = self.win.config_manager.get_rom_core_override(self.rom["path"])
        if core:
            return self.win.core_catalog.label_for(core)
        return self._auto_core_label()

    def _sync_play_rows(self):
        t = self.t
        resuming = self.win.has_auto_state(self.rom)
        self.play_label.set_label(t("big_picture.details.continue") if resuming else t("details.play"))
        together = self.win.can_play_together(self.rom)
        focus = self.win.get_focus()
        if (not resuming and focus is self.restart_button) or (not together and focus is self.play_together_row):
            # LB/RB onto a game without it: the focus would vanish with the control.
            self.play_button.grab_focus()
        # Without an automatic state, Play already starts fresh.
        self.restart_button.set_visible(resuming)
        self.play_together_row.set_visible(together)
        self._sync_retroarch_changes()

    # ----- what the user changed inside RetroArch (issue 1567) ---------------
    def _retroarch_layer(self):
        return getattr(self.win.config_manager, "retroarch_user", None)

    def _sync_retroarch_changes(self):
        layer = self._retroarch_layer()
        changed = layer is not None and self.rom is not None and layer.has_changes(self.rom["path"])
        if not changed and self.win.get_focus() is self.discard_changes_button:
            self.play_button.grab_focus()
        self.changes_badge.set_visible(changed)
        self.discard_changes_button.set_visible(changed)

    def ask_discard_changes(self):
        """Confirm, then throw the game's RetroArch changes away. Returns the dialog."""
        t = self.t
        return self.shell.confirm(
            t("details.retroarch_changes.heading"),
            t("details.retroarch_changes.body"),
            t("details.retroarch_changes.confirm"),
            self._discard_changes,
        )

    def _discard_changes(self):
        layer = self._retroarch_layer()
        if layer is None or self.rom is None:
            return
        try:
            layer.discard(self.rom["path"])
        except OSError as exc:
            logger.warning("big picture: cannot discard the RetroArch changes of %s: %s", self.rom["path"], exc)
            self.win._toast(self.t("details.retroarch_changes.failed"), timeout=5)
            return
        self._sync_retroarch_changes()
        # The question's own focus comes back to the button that is gone
        # now: Play takes it once the dialog has closed.
        GLib.idle_add(self._focus_play_after_discard)
        self.win._toast(self.t("details.retroarch_changes.discarded"), timeout=4)

    def _focus_play_after_discard(self):
        focus = self.win.get_focus()
        if focus is None or focus is self.discard_changes_button or not focus.get_mapped():
            self.play_button.grab_focus()
        return GLib.SOURCE_REMOVE

    def sync_core_row(self):
        """Name the core again after a rescan (issue 1405)."""
        self._sync_settings()

    def _sync_settings(self):
        """The three per-game settings, each saying where its value comes from."""
        rom, config = self.rom, self.win.config_manager
        console, path = rom["console"], rom["path"]
        catalog = self.win.core_catalog
        core = config.get_rom_core_override(path)
        self._show_choice(
            self.core_row,
            catalog.label_for(core) if core else None,
            self._auto_core_label(),
        )
        shaders = self.win.shader_catalog
        shader = config.get_rom_shader_override(path)
        self._show_choice(
            self.shader_row,
            shaders.label_for_shader(shader) if shader else None,
            shaders.label_for_shader(config.get_shader_for_console(console)),
        )
        self._sync_graphics()
        has_shells = len(cartridge_render.frame_colors_for(console)) >= 2
        self.color_row.set_visible(has_shells)
        if has_shells:
            color = config.get_rom_cartridge_color_override(path)
            self._show_choice(
                self.color_row,
                self._color_label(color) if color else None,
                self._color_label(config.get_cartridge_color_for_console(console)),
            )

    def _show_choice(self, row, own_label, console_label):
        """A choice row's value, with Android's DEFAULT tag when the console's applies."""
        if own_label is not None:
            row.set_value(own_label)
            row.set_tag(None)
        else:
            row.set_value(console_label)
            row.set_tag(self.t("big_picture.pane.default"))

    def _auto_core_label(self):
        """What the console level would run: its override, else the first core."""
        console = self.rom["console"]
        catalog = self.win.core_catalog
        console_core = self.win.config_manager.get_console_core_override(console)
        if console_core:
            return catalog.label_for(console_core)
        cores = catalog.cores_for_console(console)
        if cores:
            return catalog.label(cores[0])
        return self.t("context.core.none")

    def _color_label(self, color_id):
        key = cartridge_colors.color_name_key(color_id)
        return self.t(key) if key else str(color_id).replace("-", " ").title()

    def _sync_steam(self):
        flow = steam_flow.flow_for(self.win)
        available = flow is not None and flow.available()
        self.steam_row.set_visible(available)
        self.steam_art_row.set_visible(available)
        if available:
            added = flow.is_added(self.rom)
            self.steam_row.title_label.set_label(self.t("steam.menu.remove" if added else "steam.menu.add"))

    def _on_steam_changed(self):
        if self.rom is not None:
            self._sync_steam()

    def _toggle_steam(self):
        flow = self.win.steam
        if flow.is_added(self.rom):
            flow.remove_roms([self.rom])
        else:
            flow.add_roms([self.rom])

    def _open_steam_artwork(self):
        self.win.steam.open_artwork(self.rom)

    def _sync_playlists(self):
        manager = self.win.collection_manager
        names = [
            collection["name"]
            for collection in manager.list_collections()
            if collection.get("kind") != KIND_SMART
            and manager.contains(collection["slug"], self.rom["path"])
        ]
        self.playlists_row.set_value(", ".join(names))

    # -- the save history (issue 1168) -------------------------------------------------
    def sync_save_history(self):
        """The row's value: when the newest copy was taken, or that there is none."""
        if self.rom is None:
            return
        newest = self.win.save_history_actions.newest(self.rom)
        self.save_history_row.set_value(
            save_history_ui.stamp(newest.created) if newest is not None
            else self.t("big_picture.details.save_history.none")
        )

    def _open_save_history(self):
        """Every copy of the game's saves, newest first, in one list."""
        t, actions = self.t, self.win.save_history_actions
        if not actions.can_restore():
            self.win._toast(t("save_history.running"), timeout=4)
            return False
        self._history_choices = {}
        options = []
        for save_set, copies in actions.sets(self.rom):
            for copy in copies:
                option_id = f"{save_set.key}/{copy.id}"
                self._history_choices[option_id] = (save_set, copy)
                subtitle = save_history_ui.describe(t, copy)
                if save_set.kind == save_history.KIND_SHARED:
                    subtitle = f"{save_history_ui.set_title(t, save_set)} · {subtitle}"
                options.append({
                    "id": option_id,
                    "label": save_history_ui.stamp(copy.created),
                    "subtitle": subtitle,
                })
        if not options:
            self.win._toast(t("details.save_history.none"), timeout=4)
            return False
        title = t("save_history.page.title")
        self.shell.open_chooser(
            title, options, None, self._pick_save_copy, crumbs=self._crumbs(title),
            lead=t("big_picture.details.save_history.lead"),
        )
        return True

    def _pick_save_copy(self, option_id):
        """Ask before a restore: a pad has no undo for a slip."""
        save_set, copy = self._history_choices[option_id]
        if save_set.kind == save_history.KIND_SHARED:
            body = self.t(
                "save_history.confirm.body_shared",
                date=save_history_ui.stamp(copy.created),
                console=get_system_display_name(save_set.console),
            )
        else:
            body = self.t("save_history.confirm.body", date=save_history_ui.stamp(copy.created))
        return self.shell.confirm(
            self.t("save_history.confirm.heading"), body, self.t("save_history.restore"),
            lambda: self._restore_copy(save_set, copy), destructive=False,
        )

    def _restore_copy(self, save_set, copy):
        outcome = self.win.save_history_actions.restore(self.rom, save_set, copy.id)
        if "error" in outcome:
            self.win._toast(self.t("toast.save_history.failed", error=outcome["error"]), timeout=6)
            return False
        self.win._toast(
            self.t("toast.save_history.restored", date=save_history_ui.stamp(copy.created)), timeout=5
        )
        return True

    # -- the cover --------------------------------------------------------------------
    def _load_cover(self):
        rom = self.rom
        self._cover_job += 1
        job = self._cover_job
        roms_dir = self.win.roms_path
        scale = self.shell.scale()
        width, height = (int(side * 2 * scale) for side in COVER_SIZE)
        # From the cartridge view, the cartridge as the shelf draws it, in the
        # game's own color (issue 1275); the cover from the cover view.
        cartridge = cartridge_render.details_shows_cartridge(self.win._view_mode, rom["console"])
        color = (
            self.win.config_manager.get_cartridge_color_for_rom(rom["path"], rom["console"])
            if cartridge else None
        )
        # The previous game's cover must not stand in for this one's.
        self.cover.show_paintable(None)

        def _worker():
            pixbuf = None
            # A label alone is no cover: where a cartridge was due, only the
            # box art stands in for it (issue 457), as on the desktop.
            kinds = (COVER_ART, LABEL_ART)
            if cartridge:
                kinds = (COVER_ART,)
                try:
                    composite = self._render_cartridge(rom, roms_dir, color, max(1, round(2 * scale)))
                except Exception:  # noqa: BLE001 - the cover still shows, never an empty frame
                    logger.exception("cartridge for the details failed: rom=%s", rom.get("name"))
                    composite = None
                pixbuf = cover_cache.load_cover(str(composite)) if composite else None
            if pixbuf is None:
                # No shell, or a render that failed: the cover, never an empty frame.
                path = resolve_local_art(rom, roms_dir, kinds=kinds)
                pixbuf = cover_cache.load_cover(str(path), width, height) if path else None
            GLib.idle_add(self._apply_cover, job, pixbuf)

        cover_cache.submit(_worker)

    @staticmethod
    def _render_cartridge(rom, roms_dir, color, scale):
        """``rom``'s cartridge composite at the cover's width: its label, or
        the blank shell when it has none, as on the shelf. Runs off the UI
        thread, so it is handed the game rather than reading ``self.rom``."""
        kind = cartridge_render.window_art_kind(rom["console"])  # a game case's is its cover (issue 1415)
        label = find_local_art(Path(roms_dir), rom["console"], rom["name"], kind)
        return cartridge_render.render_game_cartridge(
            label, rom["console"], rom["name"], color=color, width=COVER_SIZE[0], scale=scale
        )

    def _apply_cover(self, job, pixbuf):
        # A later load (the shoulders moved on) owns the frame now.
        if job == self._cover_job:
            if pixbuf is None:
                self.cover.show_paintable(None)
            else:
                from openemux.ui.rom_card import texture_for

                self.cover.show_paintable(texture_for(pixbuf))
        return GLib.SOURCE_REMOVE

    # -- the save states ----------------------------------------------------------------
    def _build_states(self):
        """The save states in a row: the automatic one first, then the slots.

        A on a state starts the game from it. With none, Android's note.
        """
        t = self.t
        child = self.states_box.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self.states_box.remove(child)
            child = following
        self.state_tiles = []
        size = int(STATE_THUMBNAIL * self.shell.scale())
        if self.win.has_auto_state(self.rom):
            tile = StateTile(
                t("big_picture.details.continue"), t("big_picture.details.states.auto_short"),
                icon_name="media-playback-start-symbolic", on_activate=self._on_play,
            )
            self.states_box.append(tile)
            self.state_tiles.append(tile)
        for state in self._states:
            tile = StateTile(
                t("details.states.slot", slot=state.slot), stamp(state.mtime),
                thumbnail=state.thumbnail, size=size,
                on_activate=lambda slot=state.slot: self.win.launch_rom_at_state(self.rom, slot),
            )
            tile.slot = state.slot
            self.states_box.append(tile)
            self.state_tiles.append(tile)
        self.states_scroller.set_visible(bool(self.state_tiles))
        self.states_empty.set_visible(not self.state_tiles)

    def build_starting_points(self):
        """The game's starting points in a row (issue 1215); A plays one."""
        child = self.points_box.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self.points_box.remove(child)
            child = following
        self.starting_point_tiles = []
        size = int(STATE_THUMBNAIL * self.shell.scale())
        for point in self.win.starting_point_actions.list_for(self.rom):
            tile = StateTile(
                point.name, stamp(point.created), thumbnail=point.thumbnail, size=size,
                icon_name="starred-symbolic",
                on_activate=lambda p=point: self.win.starting_point_actions.play(self.rom, p),
            )
            tile.point = point
            self.points_box.append(tile)
            self.starting_point_tiles.append(tile)
        shown = bool(self.starting_point_tiles)
        self.points_title.set_visible(shown)
        self.points_scroller.set_visible(shown)

    # -- playing ---------------------------------------------------------------------------
    def _on_play(self):
        self.win.on_launch_game(self.rom)

    def _on_start_fresh(self):
        self.win.game.launch(self.rom, resume=False)

    def _open_play_together(self):
        t = self.t
        options = [
            {"id": "host", "label": t("netplay.menu.host"), "subtitle": t("netplay.choose.host.subtitle")},
            {"id": "join", "label": t("netplay.menu.join_game"), "subtitle": t("netplay.choose.join.subtitle")},
        ]
        self.shell.open_chooser(
            t("netplay.menu.play_together"), options, None, self._pick_play_together,
            crumbs=self._crumbs(t("netplay.menu.play_together")), lead=t("netplay.choose.lead"),
            back=t("big_picture.back_to_details"),
        )

    def _pick_play_together(self, option):
        """Host or join through the window, as the context menu does.

        The chooser pops itself first; the host's or the joiner's page opens
        over the details, not under the closing chooser.
        """
        start = self.win.play_together if option == "host" else self.win.join_game
        GLib.idle_add(once(start, self.rom))

    # -- favourite ------------------------------------------------------------------------
    def _toggle_favorite(self):
        self.win._toggle_favorite_from_ui(self.rom)
        # The window is the one that knows; the star follows it, never leads.
        self._sync_meta()

    def _toggle_hidden(self):
        hidden = self.win.hidden_games
        hide = not hidden.is_hidden(self.rom)
        # The page stays on the game, which leaves the grid: remember where it
        # sat, so LB/RB still step to its neighbours (issue 1459).
        self._step_anchor = self._grid_position() if hide else None
        hidden.set_hidden([self.rom], hide)
        self._sync_meta()

    def _grid_position(self):
        """``(path, index)`` of this game on the page the grid shows, or None."""
        grid = self.win._visible_grid()
        if grid is None:
            return None
        paths = [entry.rom.get("path") for entry in grid.visible_entries()]
        current = self.rom.get("path")
        return (current, paths.index(current)) if current in paths else None

    def on_pad_action(self, action):
        """X toggles the favorite, Y opens the options (issue 1535)."""
        if action == "context":
            self._toggle_favorite()
            return True
        if action == "favorite":
            self.open_options()
            return True
        return False

    # -- the three settings ------------------------------------------------------------------
    def _crumbs(self, title):
        return [shown_title(self.win, self.rom), title]

    def open_options(self):
        """The Y sheet's entries, Android's options plus the desktop's per-game ones."""
        t = self.t
        options = [
            {"id": "share", "label": t("big_picture.options.share")},
            {"id": "share_saves", "label": t("big_picture.options.share_saves")},
            *([{"id": "rename", "label": t("context.rename")}] if can_rename(self.rom) else []),
            {"id": "artwork", "label": t("details.group.artwork")},
            {"id": "core", "label": t("context.core")},
            {"id": "playlists", "label": t("details.group.collections")},
            {"id": "remove", "label": t("big_picture.options.remove")},
        ]
        self.shell.open_chooser(
            shown_title(self.win, self.rom), options, None, self._pick_option,
            crumbs=[self.win.sidebar.label_for(self.rom.get("console", "")), shown_title(self.win, self.rom)],
            lead=t("big_picture.options.lead"),
        )

    def _pick_option(self, option):
        handlers = {
            "share": self._on_share,
            "share_saves": self._on_share_saves,
            "rename": self._on_rename,
            "artwork": self._open_artwork_chooser,
            "core": self._open_core_chooser,
            "playlists": self._open_playlists_chooser,
            "remove": self._on_delete,
        }
        # The chooser pops itself first; the next page (or dialog) opens over
        # what was there, not under the closing chooser.
        GLib.idle_add(once(handlers[option]))

    def _status(self):
        return self.win.game_metadata.value(str(self.rom.get("path", "")), "status")

    def _open_status_chooser(self):
        t = self.t
        options = [{"id": "", "label": t("play_status.none")}]
        options += [{"id": s, "label": t(play_status.label_key(s))} for s in play_status.STATUSES]
        self.shell.open_chooser(
            t("context.status"), options, self._status(), self._pick_status,
            crumbs=self._crumbs(t("context.status")),
        )

    def _pick_status(self, status):
        if status != self._status():
            self.win.metadata.set_status([self.rom], status)
        self._sync_meta()

    def _open_core_chooser(self):
        t = self.t
        cores = self.win.core_catalog.cores_for_console(self.rom["console"])
        options = [{"id": CONSOLE_DEFAULT, "label": t("details.console_default", value=self._auto_core_label())}]
        # Optional cores not downloaded yet go last (issue 1025).
        downloadable = self.win.core_catalog.downloadable_for_console(self.rom["console"]) if cores else []
        options += [{"id": core.filename, "label": self.win.core_catalog.label(core)} for core in cores + downloadable]
        current = self.win.config_manager.get_rom_core_override(self.rom["path"]) or CONSOLE_DEFAULT
        self.shell.open_chooser(
            t("context.core"), options, current, self._pick_core, crumbs=self._crumbs(t("context.core"))
        )

    def _pick_core(self, core_id):
        chosen = core_id or None
        # The chooser hands back the current option too; a write on it would
        # toast "core set" for a change that did not happen.
        if chosen != self.win.config_manager.get_rom_core_override(self.rom["path"]):
            # An optional core is downloaded first; the row follows once it
            # is saved (issue 1025).
            pending = self.win.core_needs_download(chosen)
            self.win.set_rom_core(
                self.rom, chosen, on_done=(lambda _applied: self._sync_settings()) if pending else None
            )
        self._sync_settings()

    def _open_shader_chooser(self):
        t = self.t
        config = self.win.config_manager
        shaders = self.win.shader_catalog
        show_all = bool(config.get_shader_settings().get("show_all_shaders", False))
        console_label = shaders.label_for_shader(config.get_shader_for_console(self.rom["console"]))
        options = [{"id": CONSOLE_DEFAULT, "label": t("details.console_default", value=console_label)}]
        options += [{"id": shader_id, "label": label} for shader_id, label in shaders.get_options(show_all=show_all)]
        current = config.get_rom_shader_override(self.rom["path"]) or CONSOLE_DEFAULT
        self.shell.open_chooser(
            t("context.shader"), options, current, self._pick_shader,
            crumbs=self._crumbs(t("context.shader")),
        )

    def _pick_shader(self, shader_id):
        chosen = shader_id or None
        if chosen != self.win.config_manager.get_rom_shader_override(self.rom["path"]):
            self.win.set_rom_shader(self.rom, chosen)
        self._sync_settings()

    # -- Graphics (issue 1530) -------------------------------------------------------
    def _sync_graphics(self):
        offered = graphics_dialog.offered(self.win, self.rom)
        self.graphics_row.set_visible(offered)
        if not offered:
            return
        own = graphics_dialog.summary(self.t, self.win, self.rom)
        self._show_choice(
            self.graphics_row,
            None if own == self.t("graphics.summary.console") else own,
            self.t("graphics.summary.console"),
        )

    def _graphics_state(self):
        rom, console = self.rom, self.rom["console"]
        core = graphics_dialog.game_core(self.win, rom)
        store = self.win.config_manager.core_options
        return (
            core,
            core_options.graphics_options(core, console),
            store.get_for_console(console, core),
            store.get_for_rom(rom["path"], console, core),
        )

    def _open_graphics(self):
        """Find the best settings, then every setting with its value now."""
        t, rom = self.t, self.rom
        console = rom["console"]
        core, options, console_values, own = self._graphics_state()
        if not options:
            return self._offer_other_core(core)
        entries = []
        if graphics_dialog.BenchController.running(self.win):
            progress = self.win.graphics_bench.progress
            subtitle = self._test_progress(progress) if progress else t("graphics.find.starting")
            entries.append({"id": GRAPHICS_FIND, "label": t("graphics.find.stop"), "subtitle": subtitle})
        elif core_options.resolution_option(core, console) is not None:
            entries.append({"id": GRAPHICS_FIND, "label": t("graphics.find.title"),
                            "subtitle": t("graphics.find.description")})
        for option in options:
            if option.key in own:
                value = core_options.value_label(own[option.key], option, t)
            else:
                value = t("details.console_default", value=core_options.value_label(
                    console_values.get(option.key, option.default), option, t))
            entries.append({"id": option.key, "label": t(option.label_key), "subtitle": value})
        title = t("graphics.title")
        self.shell.open_chooser(
            title, entries, None, self._pick_graphics, crumbs=self._crumbs(title),
            lead=t("graphics.scope.game", console=get_system_display_name(console)),
        )
        return True

    def _test_progress(self, progress):
        index, total, value = progress
        option = self.win.graphics_bench.option
        label = core_options.value_label(value, option, self.t)
        return self.t("graphics.find.testing", value=label, index=index + 1, total=total)

    def _pick_graphics(self, choice):
        if choice == GRAPHICS_FIND:
            if graphics_dialog.BenchController.running(self.win):
                self.win.graphics_bench.cancel()
            else:
                self._start_test()
            return
        # The values open once the list's page has gone: the two share one page.
        GLib.idle_add(once(lambda: self._open_graphics_values(choice)))

    def _open_graphics_values(self, key):
        t = self.t
        core, options, console_values, own = self._graphics_state()
        option = next((option for option in options if option.key == key), None)
        if option is None:
            return False
        console_label = core_options.value_label(console_values.get(key, option.default), option, t)
        entries = [{"id": CONSOLE_DEFAULT, "label": t("details.console_default", value=console_label)}]
        entries += [{"id": value, "label": core_options.value_label(value, option, t)} for value in option.values]
        title = t(option.label_key)
        self.shell.open_chooser(
            title, entries, own.get(key, CONSOLE_DEFAULT),
            lambda value: self._set_graphics(core, option, value),
            crumbs=self._crumbs(title), lead=t(core_options.description_key(option)),
        )
        return True

    def _set_graphics(self, core, option, value):
        store = self.win.config_manager.core_options
        chosen = value or None
        if chosen != store.get_for_rom(self.rom["path"], self.rom["console"], core).get(option.key):
            store.set_for_rom(self.rom["path"], self.rom["console"], core, option.key, chosen)
        self._sync_graphics()

    def _offer_other_core(self, core):
        """A game whose core has no Graphics settings: another core that has, for this game."""
        other = graphics_dialog.other_core(self.win, self.rom["console"], core)
        if other is None:
            return False
        catalog = self.win.core_catalog
        current = catalog.display_name_for(core) if core else self.t("context.core.none")
        return self.shell.confirm(
            self.t("graphics.other_core.title", core=catalog.display_name_for(other)),
            self.t("graphics.other_core.subtitle", current=current),
            self.t("graphics.other_core.use"),
            lambda: self._pick_core(other),
            destructive=False,
        )

    def _start_test(self):
        t = self.t
        controller = graphics_dialog.BenchController(self.win, self.rom, on_done=self._test_done)
        reason = controller.available()
        if reason is not None:
            self.win._toast(t(reason), timeout=4)
            return False
        controller.start(graphics_dialog.screen_width(self))
        self.win._toast(t("graphics.find.started"), timeout=6)
        self._test = controller
        return True

    def _test_done(self, recommendation, error):
        t = self.t
        controller = self._test
        if recommendation is None:
            self.win._toast(t(error) if error else t("graphics.find.cancelled"), timeout=6)
            return
        headline, reason = controller.describe(recommendation)
        console = get_system_display_name(controller.console)
        options = [
            {"id": "game", "label": t("graphics.find.apply_game")},
            {"id": "console", "label": t("graphics.find.apply_console", console=console)},
            {"id": "cancel", "label": t("graphics.find.cancel")},
        ]
        self.shell.open_chooser(
            headline, options, "game", lambda choice: self._apply_test(controller, recommendation, choice),
            crumbs=self._crumbs(t("graphics.find.title")), lead=reason,
        )

    def _apply_test(self, controller, recommendation, choice):
        t = self.t
        if choice == "game":
            controller.apply_to_game(recommendation)
            self.win._toast(t("graphics.find.applied_game"), timeout=4)
        elif choice == "console":
            controller.apply_to_console(recommendation)
            self.win._toast(
                t("graphics.find.applied_console", console=get_system_display_name(controller.console)), timeout=4
            )
        if self.rom is not None and self.rom["path"] == controller.rom["path"]:
            self._sync_graphics()

    def _open_color_chooser(self):
        t = self.t
        config = self.win.config_manager
        console = self.rom["console"]
        ordered = [
            color_id
            for color_id in cartridge_colors.order_color_ids(cartridge_render.frame_colors_for(console))
            if color_id != cartridge_colors.DEFAULT_COLOR_ID
        ]
        override = config.get_rom_cartridge_color_override(self.rom["path"])
        if cartridge_colors.is_custom_color(override):
            # A custom color (issue 983) is picked on the desktop; here it
            # is only kept, or replaced by a named one.
            ordered.append(override)
        console_label = self._color_label(config.get_cartridge_color_for_console(console))
        options = [{"id": CONSOLE_DEFAULT, "label": t("details.console_default", value=console_label)}]
        options += [{"id": color_id, "label": self._color_label(color_id)} for color_id in ordered]
        current = config.get_rom_cartridge_color_override(self.rom["path"]) or CONSOLE_DEFAULT
        self.shell.open_chooser(
            t("context.cartridge_color"), options, current, self._pick_color,
            crumbs=self._crumbs(t("context.cartridge_color")),
        )

    def _pick_color(self, color_id):
        chosen = color_id or None
        if chosen != self.win.config_manager.get_rom_cartridge_color_override(self.rom["path"]):
            self.win.set_rom_cartridge_color(self.rom, chosen)
            # The cartridge on the page wears the new color (issue 1275).
            self._load_cover()
        self._sync_settings()

    # -- playlists ---------------------------------------------------------------------------
    def _open_playlists_chooser(self):
        """Every playlist, saying whether the game is in it; A flips that."""
        t = self.t
        manager = self.win.collection_manager
        options = []
        for collection in manager.list_collections():
            if collection.get("kind") == KIND_SMART:
                # Its games follow its rules (issue 1170).
                continue
            in_it = manager.contains(collection["slug"], self.rom["path"])
            options.append({
                "id": collection["slug"],
                "label": collection["name"],
                "subtitle": t("big_picture.details.playlist.in" if in_it else "big_picture.details.playlist.out"),
            })
        options.append({"id": NEW_PLAYLIST, "label": t("collections.new")})
        self.shell.open_chooser(
            t("details.group.collections"), options, None, self._pick_playlist,
            crumbs=self._crumbs(t("details.group.collections")),
            lead=t("big_picture.details.playlists.lead"),
        )

    def _pick_playlist(self, slug):
        if slug == NEW_PLAYLIST:
            # The window's own prompt; the game is added once the name is in,
            # and the row here learns about it then, not before.
            self.win._prompt_new_collection(on_created=self._on_playlist_created)
            return
        self.win.toggle_rom_in_collection(self.rom, slug)
        self._sync_playlists()
        # The chooser pops itself after a pick; back in with the marks redrawn,
        # so several playlists can be ticked in a row.
        GLib.idle_add(once(self._open_playlists_chooser))

    def _on_playlist_created(self, slug):
        self.win.collection_manager.add(slug, [self.rom["path"]])
        self.win._after_collection_changed(slug)
        self._sync_playlists()

    # -- artwork -------------------------------------------------------------------------------
    def _open_artwork_chooser(self):
        t = self.t
        options = [
            {
                "id": ART_FETCH,
                "label": t("details.artwork.fetch"),
                "subtitle": t("big_picture.details.artwork.fetch.subtitle"),
            },
            {
                "id": ART_CHOOSE,
                "label": t("context.cover.choose"),
                "subtitle": t("big_picture.details.artwork.choose.subtitle"),
            },
        ]
        if self.win._has_local_cover(self.rom, COVER_ART):
            options.append({"id": ART_REMOVE, "label": t("context.cover.remove")})
        self.shell.open_chooser(
            t("details.group.artwork"), options, None, self._pick_artwork,
            crumbs=self._crumbs(t("details.group.artwork")),
        )

    def _pick_artwork(self, action):
        rom = self.rom
        if action == ART_FETCH:
            self._fetch_artwork()
        elif action == ART_CHOOSE:
            self.win._choose_cover_for_rom(rom, lambda: self._on_artwork_changed(rom), COVER_ART)
        elif action == ART_REMOVE:
            # The desktop removes on the click; a pad has no undo for a slip.
            self.shell.confirm(
                self.t("context.cover.remove"),
                self.t("big_picture.details.artwork.remove.body", name=shown_title(self.win, rom)),
                self.t("context.cover.remove"),
                lambda: self.win._remove_cover_for_rom(rom, lambda: self._on_artwork_changed(rom), COVER_ART),
            )

    def _fetch_artwork(self):
        """Box art, and the cartridge label where there is a frame, in one task.

        The desktop asks the window twice, once per kind, and the second ask
        meets the first one already running. One sync with both passes is
        what a single-game fetch means.
        """
        rom, win = self.rom, self.win
        if win._cover_sync_running:
            win._toast(self.t("toast.sync_running"), timeout=3)
            return False
        kinds = [COVER_ART_TYPE_BOXART]
        if rom["console"] in cartridge_render.label_consoles():
            kinds.append(COVER_ART_TYPE_CARTRIDGE_LABEL)
        passes = [(kind, {rom["console"]: [rom]}) for kind in kinds]
        win._start_artwork_sync(
            passes, replace_existing=True, on_finished=lambda: self._on_artwork_changed(rom)
        )
        return True

    def _on_artwork_changed(self, rom):
        """A cover came or went: the cards everywhere, and this page if it is still that game."""
        self.win.refresh_rom_artwork(rom)
        if self.rom is not None and self.rom.get("path") == rom.get("path"):
            self._load_cover()

    # -- the file -------------------------------------------------------------------------------
    def _on_rename(self):
        t = self.t
        self.shell.open_text_entry(
            t("dialog.rename.heading"), display_text(self.rom.get("name", "")), self._apply_rename,
            subtitle=t("dialog.rename.body"), max_length=120,
            crumbs=self._crumbs(t("context.rename")),
        )

    def _apply_rename(self, new_name):
        """Rename through the window, then follow the game to its new path.

        The window reports nothing back; the playlist does. The one entry
        that was not there before the rename is the renamed game; none means
        the rename did not happen (a refused name has had its toast) or the
        game is gone, and then the page has nothing left to show.
        """
        rom, win = self.rom, self.win
        console = rom["console"]
        before = {entry["path"] for entry in win.playlist_manager.load_playlist(console)}
        win._apply_rename(rom, new_name)
        after = win.playlist_manager.load_playlist(console)
        fresh = [entry for entry in after if entry["path"] not in before]
        if fresh:
            self.load(fresh[0])
        elif not any(entry["path"] == rom["path"] for entry in after):
            self.shell.forget_games({rom["path"]})

    def _on_share(self):
        self.win.share_roms([self.rom])

    def _on_share_saves(self):
        self.win.share_roms([self.rom], saves_only=True)

    def _on_delete(self):
        # The window asks first; the grid and this page's game go together.
        self.win._confirm_delete_roms([self.rom])

    # -- the pad -----------------------------------------------------------------------------------
    def step_game(self, delta):
        """The game before or after this one on the page the grid shows."""
        grid = self.win._visible_grid()
        if grid is None or self.rom is None:
            return False
        entries = grid.visible_entries()
        paths = [entry.rom.get("path") for entry in entries]
        current = self.rom.get("path")
        if current in paths:
            if len(paths) < 2:
                return False
            target = paths.index(current) + delta
        else:
            # A game hidden from this page is no longer in the grid: its old
            # place holds the next game (issue 1459).
            anchor = self._step_anchor
            if not paths or anchor is None or anchor[0] != current:
                return False
            target = anchor[1] if delta > 0 else anchor[1] - 1
        self.load(entries[target % len(paths)].rom)
        return True

    def focus_default(self):
        return self.play_button.grab_focus()

    def _refresh_hints(self, *_args):
        self.win.navigation.refresh_hints(force=True)

    def _on_focus_moved(self, *_args):
        focus = self.win.get_focus()
        if self.rom is not None and focus is not None and focus.is_ancestor(self):
            self._refresh_hints()

    def hints(self, g, t):
        """A Continue, B Close, X Favorite, Y Options (issue 1535).

        A reads Continue (or Play) on that button, or with nothing focused
        yet; on any other control it confirms.
        """
        focus = self.win.get_focus()
        if focus is not None and focus is not self.play_button and focus.is_ancestor(self):
            confirm = t("hints.confirm")
        elif self.win.has_auto_state(self.rom):
            confirm = t("big_picture.details.continue")
        else:
            confirm = t("details.play")
        return [
            (g["confirm"], confirm),
            (g["back"], t("hints.close")),
            (g["context"], t("hints.favorite")),
            (g["favorite"], t("hints.options")),
        ]


class GameDetailsPage(BigPage):
    """A game's details: a card over a still of the page it came from (issue 1535).

    It stays a page of the navigation stack, so every chooser, the text
    entry and the dialogs it opens work as on any page. Under the card, the
    image ``set_backdrop`` is handed, dimmed by the stylesheet. A on a game
    opens it, B closes it.
    """

    context = "bp-pane"

    def __init__(self, shell):
        t = shell.win.t
        super().__init__(shell, t("details.title"), crumbs=[], tag="bp-details")
        self.detail = GameDetail(shell)
        self.card = CardFrame(self.detail)
        self.card.set_vexpand(True)
        self.card.set_hexpand(True)
        # A click or a tap on the dimmed page around the card closes it, as
        # B does: the way out for a mouse or a touchscreen.
        outside = Gtk.GestureClick()
        outside.connect("released", self._on_click)
        self.card.add_controller(outside)
        self.body.append(self.card)
        # The frame goes over the backdrop; the overlay is measured by the frame.
        self.set_child(None)
        self.backdrop = Gtk.Picture()
        self.backdrop.add_css_class("bp-details-backdrop")
        self.backdrop.set_content_fit(Gtk.ContentFit.COVER)
        self.backdrop.set_can_shrink(True)
        self.backdrop.set_can_target(False)
        self.backdrop.set_visible(False)
        self.stack = Gtk.Overlay()
        self.stack.set_child(self.backdrop)
        self.stack.add_overlay(self.frame)
        self.stack.set_measure_overlay(self.frame, True)
        self.set_child(self.stack)
        self._focus_play_on_show = False

    @property
    def rom(self):
        return self.detail.rom

    def _on_click(self, _gesture, _n_press, x, y):
        """Close the card when the click landed outside it."""
        ok, bounds = self.detail.compute_bounds(self.card)
        if ok and bounds.contains_point(_point(x, y)):
            return False
        self.shell.pop()
        return True

    def set_backdrop(self, paintable):
        """The still under the card; None leaves the page's plain background."""
        self.backdrop.set_paintable(paintable)
        self.backdrop.set_visible(paintable is not None)

    def load(self, rom):
        self.detail.load(rom)
        self._focus_play_on_show = True

    def on_pad_action(self, action):
        return self.detail.on_pad_action(action)

    def step_section(self, delta):
        """LB and RB: the game before or after this one, the backdrop kept."""
        return self.detail.step_game(delta)

    def on_shown(self):
        if self._focus_play_on_show:
            self._focus_play_on_show = False
            GLib.idle_add(once(self.detail.play_button.grab_focus))
            return True
        return False

    def focus_default(self):
        return self.detail.focus_default()

    def hints(self, g, t):
        return self.detail.hints(g, t) + [(g["consoles"], t("big_picture.details.prev_next"))]


__all__ = [
    "GameDetail", "GameDetailsPage", "StateTile", "CoverFrame", "CardFrame", "stamp", "snapshot_of",
    "CONSOLE_DEFAULT", "NEW_PLAYLIST", "ART_FETCH", "ART_CHOOSE", "ART_REMOVE",
]
