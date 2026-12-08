"""The Artwork tab of Game details (issue 1082): the cover and the cartridge.

Everything that changes how a game looks on the shelf, in one place. Since
issue 1097 the cover and the cartridge share one layout: a large preview with
a drop shadow, then the rows (Choose image…, Sync, Pick another match…,
Adjust…, Remove; Cartridge color under the cartridge). An image dropped on a
preview sets that slot. The artwork manager window it used to open is gone:
its search and its editor are the two dialogs of ``ui/artwork_dialogs``.

The shell color is part of the dialog's pending edit, kept by Save like the
metadata; the art files change at once, as they always did. A sync asks
before it replaces art the user chose (``win.confirm_sync_rom_artwork``).
"""

import logging
import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
from gi.repository import Adw, Gdk, GLib, Gtk

from openemux.ui import steam_flow
from openemux.core import artwork_sources, cartridge_colors, cartridge_render, cover_cache
from openemux.core.config import COVER_ART_TYPE_BOXART, COVER_ART_TYPE_CARTRIDGE_LABEL
from openemux.core.scraper import COVER_ART, LABEL_ART, find_local_art
from openemux.core.game_metadata import default_name
from openemux.ui.image_files import set_picture_file
from openemux.ui.card_layout import cover_size_for_console
from openemux.ui.grid import FixedSizePicture
from openemux.ui.swatch_combo import use_swatches

logger = logging.getLogger(__name__)

#: The cartridge preview's width, in logical pixels: the cover's at 100% zoom,
#: so the two sections look the same.
CARTRIDGE_PREVIEW_WIDTH = 200

#: Each slot: the art directory, the sync kind, the word in the strings.
SLOTS = {
    "cover": (COVER_ART, COVER_ART_TYPE_BOXART),
    "label": (LABEL_ART, COVER_ART_TYPE_CARTRIDGE_LABEL),
}

#: Each slot's rows, by action: the string key and the icon.
ROW_KEYS = {
    "cover": {
        "choose": ("details.artwork.choose", "image-x-generic-symbolic"),
        "sync": ("details.artwork.sync", "folder-download-symbolic"),
        "pick": ("details.artwork.pick", "system-search-symbolic"),
        "adjust": ("details.artwork.adjust", "document-edit-symbolic"),
        "remove": ("details.artwork.remove", "user-trash-symbolic"),
    },
    "label": {
        "choose": ("details.artwork.label.choose", "image-x-generic-symbolic"),
        "sync": ("details.artwork.label.sync", "folder-download-symbolic"),
        "pick": ("details.artwork.label.pick", "system-search-symbolic"),
        "adjust": ("details.artwork.label.adjust", "document-edit-symbolic"),
        "remove": ("details.artwork.label.remove", "user-trash-symbolic"),
    },
}

#: What Sync would replace, said on its row only then (issue 1097): where the
#: art came from matters when syncing, and nowhere else.
SYNC_REPLACES = {
    artwork_sources.SOURCE_MANUAL: "details.artwork.{slot}.replaces_manual",
    artwork_sources.SOURCE_LOCAL: "details.artwork.{slot}.replaces_local",
}

#: The CSS class a preview wears while a file is dragged over it.
DROP_HOVER = "artwork-drop-hover"


def _start_thread(target, *args):
    threading.Thread(target=target, args=args, daemon=True).start()


class GameDetailsArtwork:
    """The Artwork tab. Mixed into the details dialog."""

    def _init_artwork(self, render_runner=None):
        #: ``render_runner(target, *args)`` renders off the UI thread; tests run inline.
        self._render = render_runner or _start_thread
        self.color_row = None
        self.cartridge_preview = None
        self.label_group = None
        #: Each slot's preview stack, rows and state, by slot ("cover", "label").
        self.previews = {}
        self.slot_rows = {}
        #: Whether the cover preview has an image to show.
        self.cover_has_art = False
        #: Bumped per preview request, so a slow render never paints over a newer one.
        self._preview_generation = 0
        self._cover_generation = 0

    def _roms_dir(self):
        return Path(self.win.roms_path)

    def _build_artwork_page(self):
        page = Adw.PreferencesPage()
        for group in self._build_cover_group():
            page.add(group)
        if cartridge_render.has_frame(self.rom["console"]):
            for group in self._build_cartridge_group():
                page.add(group)
        steam = self._build_steam_group()
        if steam is not None:
            page.add(steam)
        self._sync_artwork()
        return page

    def _build_steam_group(self):
        """"Steam artwork…": the images Steam shows for the game (issue 1164)."""
        flow = steam_flow.flow_for(self.win)
        if flow is None or not flow.available():
            return None
        group = Adw.PreferencesGroup(title=self.t("steam.menu"))
        self.steam_art_row = self._action_row(
            group, "steam.menu.artwork", "applications-games-symbolic",
            lambda: flow.open_artwork(self.rom),
        )
        return group

    # ----- one slot: the preview and its rows -------------------------------
    def _slot_group(self, slot, title_key, picture, size):
        """The slot's preview under its title, then a group with its rows.

        Two groups: a widget added to a group with rows goes under them.
        """
        group = Adw.PreferencesGroup(title=self.t(title_key))
        stack = Gtk.Stack()
        stack.set_halign(Gtk.Align.CENTER)
        stack.set_margin_top(6)
        stack.set_margin_bottom(18)
        stack.add_named(picture, "picture")
        stack.add_named(self._placeholder(size), "empty")
        hint = Gtk.Label(label=self.t(f"details.artwork.drop_{slot}"), wrap=True, justify=Gtk.Justification.CENTER)
        hint.set_size_request(*size)
        hint.add_css_class(DROP_HOVER)
        stack.add_named(hint, "drop")
        target = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        target.connect("enter", lambda *_a: self._on_drop_enter(slot))
        target.connect("leave", lambda *_a: self._on_drop_leave(slot))
        target.connect("drop", lambda _t, value, _x, _y: self._on_drop(slot, value))
        stack.add_controller(target)
        stack.drop_target = target
        self.previews[slot] = stack
        group.add(stack)
        rows = Adw.PreferencesGroup()
        self._slot_rows(rows, slot)
        return group, rows

    def _placeholder(self, size):
        """The library's empty box, saying a drop is welcome."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.add_css_class("rom-cover-placeholder")
        box.set_size_request(*size)
        icon = Gtk.Image.new_from_icon_name("image-x-generic-symbolic")
        icon.set_pixel_size(48)
        icon.add_css_class("placeholder-icon")
        icon.set_vexpand(True)
        icon.set_valign(Gtk.Align.END)
        box.append(icon)
        label = Gtk.Label(label=self.t("details.artwork.drop_hint"), wrap=True)
        label.add_css_class("dim-label")
        label.set_vexpand(True)
        label.set_valign(Gtk.Align.START)
        box.append(label)
        return box

    def _slot_rows(self, group, slot):
        art_dir, art_type = SLOTS[slot]
        actions = {
            "choose": lambda: self.win._choose_cover_for_rom(self.rom, self._on_artwork_changed, art_dir),
            "sync": lambda: self.win.confirm_sync_rom_artwork(
                self.rom, art_type, parent=self, on_finished=lambda: self._after_sync(slot)
            ),
            "pick": lambda: self.win.open_artwork_match(
                self.rom, art_dir, parent=self, on_saved=self._on_artwork_changed, notify=self.toast
            ),
            "adjust": lambda: self.win.open_artwork_adjust(
                self.rom, art_dir, parent=self, on_saved=self._on_artwork_changed, notify=self.toast
            ),
            "remove": lambda: self.win._remove_cover_for_rom(self.rom, self._on_artwork_changed, art_dir),
        }
        rows = {}
        for action, (key, icon) in ROW_KEYS[slot].items():
            rows[action] = self._action_row(group, key, icon, actions[action])
        self.slot_rows[slot] = rows

    # ----- dropping an image on a preview (issue 1097) ---------------------------
    def _on_drop_enter(self, slot):
        self.previews[slot].set_visible_child_name("drop")
        return Gdk.DragAction.COPY

    def _on_drop_leave(self, slot):
        self._show_slot(slot)

    def _on_drop(self, slot, value):
        """Set the slot from the first file dropped; a bad file says so."""
        self._show_slot(slot)
        files = value.get_files() if isinstance(value, Gdk.FileList) else []
        paths = [gfile.get_path() for gfile in files if gfile.get_path()]
        if not paths:
            return False
        art_dir, _art_type = SLOTS[slot]
        logger.info("artwork drop: rom=%s slot=%s", self.rom.get("name"), slot)
        return self.win.set_rom_art_from_file(
            self.rom, paths[0], art_dir, on_done=self._on_artwork_changed, origin="drop",
            notify=self.toast,
        )

    def _after_sync(self, slot):
        """A sync that found nothing leaves the art as it was: say so."""
        self._on_artwork_changed()
        art_dir, _art_type = SLOTS[slot]
        state = artwork_sources.describe(self._roms_dir(), self.rom["console"], self.rom["name"], art_dir)
        if state is None or state.source != artwork_sources.SOURCE_SYNCED:
            self.toast(self.t("artwork.toast.reset_not_found", name=default_name(self.rom)))

    # ----- the cover ----------------------------------------------------------
    def _build_cover_group(self):
        size = cover_size_for_console(self.rom["console"])
        self._cover_size = size
        self.cover_picture = FixedSizePicture(*size)
        self.cover_picture.set_content_fit(Gtk.ContentFit.CONTAIN)
        self.cover_picture.add_css_class("rom-cover")
        self.cover_picture.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [self.t("details.artwork.cover_a11y", name=default_name(self.rom))],
        )
        return self._slot_group("cover", "details.artwork.cover", self.cover_picture, size)

    def _load_cover(self, path):
        """Decode on the shared cover pool: WebP included, off the UI thread."""
        self._cover_generation += 1
        generation = self._cover_generation
        width, height = self._cover_size

        def _worker():
            pixbuf = cover_cache.load_cover(path, width, height)
            GLib.idle_add(self._show_cover, generation, pixbuf)

        cover_cache.submit(_worker)

    def _show_cover(self, generation, pixbuf):
        if self._closed or generation != self._cover_generation:
            return False
        texture = None
        if pixbuf is not None:
            try:
                texture = Gdk.Texture.new_for_pixbuf(pixbuf)
            except GLib.Error:
                texture = None
        self.cover_picture.set_paintable(texture)
        self.cover_has_art = texture is not None
        self._show_slot("cover")
        return False

    def _show_slot(self, slot):
        """The picture, or the empty box when the slot shows nothing."""
        # A cartridge is drawn with or without a label: only the cover empties.
        shown = self.cover_has_art if slot == "cover" else True
        self.previews[slot].set_visible_child_name("picture" if shown else "empty")

    # ----- the cartridge ----------------------------------------------------
    def _build_cartridge_group(self):
        console = self.rom["console"]
        self.cartridge_preview = Gtk.Picture()
        self.cartridge_preview.set_size_request(CARTRIDGE_PREVIEW_WIDTH, CARTRIDGE_PREVIEW_WIDTH)
        self.cartridge_preview.set_content_fit(Gtk.ContentFit.CONTAIN)
        self.cartridge_preview.update_property(
            [Gtk.AccessibleProperty.LABEL], [self.t("details.artwork.preview")]
        )
        size = (CARTRIDGE_PREVIEW_WIDTH, CARTRIDGE_PREVIEW_WIDTH)
        preview_group, group = self._slot_group(
            "label", "details.artwork.cartridge", self.cartridge_preview, size
        )
        self.label_group = group
        if len(cartridge_render.frame_colors_for(console)) >= 2:
            self.color_row = self._combo_row(
                group, "context.cartridge_color", self._on_color_selected
            )
            # Each color with its swatch, as the right-click menu shows it
            # (issue 1087): a name alone does not say which green.
            use_swatches(self.color_row)
            if cartridge_render.supports_custom_color(console):
                # Any color (issue 983), beside the reset arrow.
                pick = Gtk.Button.new_from_icon_name("color-select-symbolic")
                pick.add_css_class("flat")
                pick.set_valign(Gtk.Align.CENTER)
                pick.set_tooltip_text(self.t("cartridge_color.dialog.tooltip"))
                pick.connect("clicked", self._on_pick_color)
                self.color_row.add_suffix(pick)
                self.color_row.pick_button = pick
            self._fill_color_row()
        return preview_group, group

    def _fill_color_row(self, override=None, keep_pending=False):
        console, path = self.rom["console"], self.rom["path"]
        available = cartridge_render.frame_colors_for(console)
        ordered = [
            color_id
            for color_id in cartridge_colors.order_color_ids(available)
            if color_id != cartridge_colors.DEFAULT_COLOR_ID
        ]
        stored = self.config.get_rom_cartridge_color_override(path)
        if not keep_pending:
            override = stored
        # The game's own custom color and the saved ones (issue 983);
        # saved ones only where a custom shell can be made.
        saved = (
            self.config.cartridge_colors.saved_colors()
            if cartridge_render.supports_custom_color(console)
            else ()
        )
        ordered.extend(cartridge_colors.custom_color_choices(saved, override or stored))
        console_color = self.config.get_cartridge_color_for_console(console)
        console_label = self.t("details.console_default", value=self._color_label(console_color))
        self.color_row.swatches = {
            self._color_label(color_id): cartridge_colors.color_swatch(color_id) for color_id in ordered
        }
        self.color_row.swatches[console_label] = cartridge_colors.color_swatch(console_color)
        self._fill_row(
            self.color_row,
            self._color_label(console_color),
            [(color_id, self._color_label(color_id)) for color_id in ordered],
            override,
        )

    def _color_label(self, color_id):
        if cartridge_colors.is_custom_color(color_id):
            return self.t("cartridge_color.custom_hex", hex=str(color_id).upper())
        key = cartridge_colors.color_name_key(color_id)
        return self.t(key) if key else str(color_id).replace("-", " ").title()

    def pending_color(self):
        """The shell color the form holds: a per-game override, or None."""
        if self.color_row is None:
            return self.config.get_rom_cartridge_color_override(self.rom["path"])
        return self._chosen(self.color_row)

    def _on_color_selected(self, row, _pspec):
        # Staged: the preview shows it, Save keeps it (issue 1082). Never a
        # rebuild of the row from here (see _combo_row's handlers).
        if self._building:
            return
        self._mark_scope(row, self._chosen(row) is not None)
        self._schedule_preview()
        self._form_changed()

    def _on_pick_color(self, _button):
        before = self.config.get_rom_cartridge_color_override(self.rom["path"])
        staged = self.pending_color()
        dialog = self.win.open_cartridge_color_dialog(self.rom)
        # The custom dialog keeps its color itself: the row lists it once
        # the dialog is done (never from the row's own notify::selected).
        dialog.connect("closed", lambda _d: self._after_custom_color(before, staged))
        return dialog

    def _after_custom_color(self, before, staged):
        stored = self.config.get_rom_cartridge_color_override(self.rom["path"])
        if stored != before:
            self._fill_color_row()
            # Already kept by that dialog: not an edit for Save to keep again.
            self._loaded = (self._loaded[0], stored)
        else:
            # Cancelled: the color picked before it stays staged.
            self._fill_color_row(override=staged, keep_pending=True)
        self._schedule_preview()
        self._form_changed()

    def _schedule_preview(self):
        """Render the cartridge as it would look with the color in the form."""
        if self.cartridge_preview is None:
            return
        console = self.rom["console"]
        color = self.pending_color() or self.config.get_cartridge_color_for_console(console)
        label = find_local_art(self._roms_dir(), console, self.rom["name"], LABEL_ART)
        self._preview_generation += 1
        self._render(self._preview_worker, self._preview_generation, label, color)

    def _preview_worker(self, generation, label, color):
        console = self.rom["console"]
        frame = cartridge_render.cartridge_frame(console, color=color) or cartridge_render.cartridge_frame(console)
        path = None
        if frame is not None:
            try:
                path = cartridge_render.render_cartridge(
                    label, frame, console, self.rom["name"], width=CARTRIDGE_PREVIEW_WIDTH, scale=2
                )
            except Exception:  # noqa: BLE001 - a preview never takes the dialog down
                logger.exception("cartridge preview failed: rom=%s", self.rom.get("name"))
        GLib.idle_add(self._show_preview, generation, path)

    def _show_preview(self, generation, path):
        if self._closed or generation != self._preview_generation:
            return False
        set_picture_file(self.cartridge_preview, path)
        return False

    # ----- what is on disk ----------------------------------------------------
    def _sync_slot(self, slot):
        """Read one slot again: which rows apply, and what Sync would replace."""
        art_dir, _art_type = SLOTS[slot]
        state = artwork_sources.describe(self._roms_dir(), self.rom["console"], self.rom["name"], art_dir)
        rows = self.slot_rows[slot]
        rows["adjust"].set_visible(state is not None)
        rows["remove"].set_visible(state is not None)
        key = SYNC_REPLACES.get(state.source) if state is not None else None
        rows["sync"].set_subtitle(self.t(key.format(slot=slot)) if key else "")
        return state

    def _sync_artwork(self):
        """Read the art again: the rows, the cover, the cartridge."""
        state = self._sync_slot("cover")
        if state is not None:
            self._load_cover(state.path)
        else:
            self._cover_generation += 1
            self.cover_picture.set_paintable(None)
            self.cover_has_art = False
            self._show_slot("cover")
        if self.label_group is not None:
            self._sync_slot("label")
            self._show_slot("label")
            self._schedule_preview()

    def refresh_artwork(self):
        """The art changed on disk: read it again, the Summary's box too."""
        if self._closed:
            return
        self._sync_artwork()
        self.refresh_box()

    def _on_artwork_changed(self, *_args):
        if self._closed:
            return
        self.refresh_artwork()
        for grid in self.win.pages.grids():
            grid.refresh_rom_artwork(self.rom)
