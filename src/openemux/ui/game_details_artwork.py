"""The Artwork tab of Game details (issue 1082): the cover and the cartridge.

Everything that changes how a game looks on the shelf, in one place: the
cover (choose, sync, manage, remove) and, on a console with a cartridge
drawn, the label and the shell color with a live preview of the cartridge,
so the result is seen before it is saved.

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
from gi.repository import Adw, GLib, Gtk

from openemux.core import artwork_sources, cartridge_colors, cartridge_render
from openemux.core.config import COVER_ART_TYPE_BOXART, COVER_ART_TYPE_CARTRIDGE_LABEL
from openemux.core.scraper import COVER_ART, LABEL_ART, find_local_art
from openemux.ui.image_files import set_picture_file
from openemux.ui.swatch_combo import use_swatches

logger = logging.getLogger(__name__)

#: The cover thumbnail beside the Cover group's source line.
ART_THUMB_WIDTH, ART_THUMB_HEIGHT = 84, 116
#: The cartridge preview's width, in logical pixels.
CARTRIDGE_PREVIEW_WIDTH = 160

#: Each kind of art's rows, by action.
ART_KEYS = {
    "cover": {
        "choose": "context.cover.choose",
        "sync": "details.artwork.cover.sync",
        "manage": "details.artwork.cover.manage",
        "remove": "context.cover.remove",
    },
    "label": {
        "choose": "context.label.choose",
        "sync": "details.artwork.label.sync",
        "manage": "details.artwork.label.manage",
        "remove": "context.label.remove",
    },
}

#: Where a piece of art came from, as the tab says it.
SOURCE_KEYS = {
    artwork_sources.SOURCE_SYNCED: "details.artwork.source.synced",
    artwork_sources.SOURCE_MANUAL: "details.artwork.source.manual",
    artwork_sources.SOURCE_LOCAL: "details.artwork.source.local",
}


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
        #: Bumped per preview request, so a slow render never paints over a newer one.
        self._preview_generation = 0

    def _roms_dir(self):
        return Path(self.win.roms_path)

    def _build_artwork_page(self):
        page = Adw.PreferencesPage()
        page.add(self._build_cover_group())
        if cartridge_render.has_frame(self.rom["console"]):
            # The preview in a group of its own, above the rows: a widget
            # added to a group with rows goes under them, out of sight.
            preview_group, group = self._build_cartridge_group()
            page.add(preview_group)
            page.add(group)
        self._sync_artwork()
        return page

    # ----- the cover ----------------------------------------------------------
    def _build_cover_group(self):
        group = Adw.PreferencesGroup(title=self.t("details.artwork.cover"))
        self.cover_row = Adw.ActionRow(title=self.t("details.artwork.cover"))
        self.cover_thumb = Gtk.Picture()
        self.cover_thumb.set_size_request(ART_THUMB_WIDTH, ART_THUMB_HEIGHT)
        self.cover_thumb.set_content_fit(Gtk.ContentFit.CONTAIN)
        self.cover_thumb.set_margin_top(8)
        self.cover_thumb.set_margin_bottom(8)
        self.cover_row.add_prefix(self.cover_thumb)
        group.add(self.cover_row)
        self._art_actions(group, COVER_ART, COVER_ART_TYPE_BOXART, "cover")
        return group

    def _art_actions(self, group, kind, art_type, name):
        rows = {}
        rows["choose"] = self._action_row(
            group,
            ART_KEYS[name]["choose"],
            "image-x-generic-symbolic",
            lambda: self.win._choose_cover_for_rom(self.rom, self._on_artwork_changed, kind),
        )
        rows["sync"] = self._action_row(
            group,
            ART_KEYS[name]["sync"],
            "folder-download-symbolic",
            lambda: self.win.confirm_sync_rom_artwork(
                self.rom, art_type, parent=self, on_finished=self._on_artwork_changed
            ),
        )
        rows["manage"] = self._action_row(
            group,
            ART_KEYS[name]["manage"],
            "document-properties-symbolic",
            lambda: self.win.open_artwork_manager(self.rom, kind),
        )
        rows["remove"] = self._action_row(
            group,
            ART_KEYS[name]["remove"],
            "user-trash-symbolic",
            lambda: self.win._remove_cover_for_rom(self.rom, self._on_artwork_changed, kind),
        )
        setattr(self, f"{name}_rows", rows)

    # ----- the cartridge ----------------------------------------------------
    def _build_cartridge_group(self):
        console = self.rom["console"]
        preview_group = Adw.PreferencesGroup(title=self.t("details.artwork.cartridge"))
        group = Adw.PreferencesGroup()
        self.label_group = group
        self.cartridge_preview = Gtk.Picture()
        self.cartridge_preview.set_size_request(CARTRIDGE_PREVIEW_WIDTH, CARTRIDGE_PREVIEW_WIDTH)
        self.cartridge_preview.set_content_fit(Gtk.ContentFit.CONTAIN)
        self.cartridge_preview.set_halign(Gtk.Align.CENTER)
        self.cartridge_preview.set_margin_top(6)
        self.cartridge_preview.set_margin_bottom(12)
        self.cartridge_preview.update_property(
            [Gtk.AccessibleProperty.LABEL], [self.t("details.artwork.preview")]
        )
        preview_group.add(self.cartridge_preview)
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
        self.label_row = Adw.ActionRow(title=self.t("details.artwork.label"))
        group.add(self.label_row)
        self._art_actions(group, LABEL_ART, COVER_ART_TYPE_CARTRIDGE_LABEL, "label")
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
    def _source_text(self, kind):
        state = artwork_sources.describe(self._roms_dir(), self.rom["console"], self.rom["name"], kind)
        if state is None:
            return self.t("details.artwork.none"), None
        return self.t(SOURCE_KEYS[state.source]), state.path

    def _sync_artwork(self):
        """Read the art again: the source lines, the thumbnail, the remove rows."""
        text, path = self._source_text(COVER_ART)
        self.cover_row.set_subtitle(text)
        set_picture_file(self.cover_thumb, path)
        # No cover, no empty frame beside the row.
        self.cover_thumb.set_visible(path is not None)
        self.cover_rows["remove"].set_visible(path is not None)
        if self.label_group is not None:
            text, path = self._source_text(LABEL_ART)
            self.label_row.set_subtitle(text)
            self.label_rows["remove"].set_visible(path is not None)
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
