"""The two artwork dialogs of Game details' Artwork tab (issue 1097).

The per-ROM artwork manager (issue #77) was a window of its own with four
tabs; issue 1097 folded it into the Artwork tab, which now starts every
change from a slot (the cover or the cartridge label). What the manager did
lives on in two dialogs:

* **Pick another match…** (:class:`ArtworkMatchDialog`): the search the
  manager's Cover and Label tabs ran -- by name, by hash and, for covers, the
  name-base suggestions (issue #185) -- with every image found, one click to
  pick;
* **Adjust…** (:class:`ArtworkAdjustDialog`): the Import tab's editor (crop,
  flip, rotate, reset) opened on the slot's current image, saved to that
  slot. The source file is never touched: the edits apply to a copy.

Temporary downloads live in a per-dialog folder under the XDG cache dir,
removed when the dialog closes.
"""

import logging
import shutil
import uuid
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Adw, Gdk, GdkPixbuf, GLib, Gtk, Pango

from openemux.core import artwork_search, artwork_sources
from openemux.core.config import COVER_ART_TYPE_BOXART, COVER_ART_TYPE_CARTRIDGE_LABEL
from openemux.core.game_metadata import default_name
from openemux.core import cover_cache
from openemux.core.hasher import rom_identity
from openemux.core.library_view import ZOOM_LEVELS, scale_spacing
from openemux.core.systems import get_supported_extensions
from openemux.core.scraper import COVER_ART, LABEL_ART, save_local_art
from openemux.ui.grid import GRID_SPACING, FixedSizePicture, cover_size_for_console
from threading import Thread

logger = logging.getLogger(__name__)

_KIND_BY_PAGE = {
    "cover": (COVER_ART_TYPE_BOXART, COVER_ART),
    "label": (COVER_ART_TYPE_CARTRIDGE_LABEL, LABEL_ART),
}

#: Results are laid out like the library's own shelf, at the largest zoom the
#: grid offers: this is where a cover is judged, so it is worth the room.
_RESULT_ZOOM = ZOOM_LEVELS[-1]

#: Each art directory's word for the strings and the search page.
_PAGE_BY_DIR = {COVER_ART: "cover", LABEL_ART: "label"}


class _SearchTab(Gtk.Box):
    """Name/hash fields, search buttons, and the results grid for one kind."""

    def __init__(self, manager, page_id):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.manager = manager
        self.page_id = page_id
        self.art_kind, self.art_dir = _KIND_BY_PAGE[page_id]
        self._search_seq = 0
        self._candidates = {}
        self._running = False
        t = manager.t

        self.set_margin_top(12)
        self.set_margin_bottom(12)
        self.set_margin_start(12)
        self.set_margin_end(12)

        fields = Gtk.Grid(column_spacing=8, row_spacing=8)
        fields.attach(Gtk.Label(label=t("artwork.search.name"), xalign=0), 0, 0, 1, 1)
        # An arcade game is searched for by its set's title (issue 1142).
        self.name_entry = Gtk.Entry(hexpand=True, text=default_name(manager.rom))
        fields.attach(self.name_entry, 1, 0, 1, 1)
        fields.attach(Gtk.Label(label=t("artwork.search.hash"), xalign=0), 0, 1, 1, 1)
        self.hash_entry = Gtk.Entry(hexpand=True, editable=False)
        self.hash_entry.set_placeholder_text(t("artwork.search.hash.computing"))
        fields.attach(self.hash_entry, 1, 1, 1, 1)
        self.append(fields)

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.by_name_btn = Gtk.Button(label=t("artwork.search.by_name"))
        self.by_name_btn.connect("clicked", lambda _b: self._start_search(by_hash=False))
        buttons.append(self.by_name_btn)
        self.by_hash_btn = Gtk.Button(label=t("artwork.search.by_hash"))
        self.by_hash_btn.set_sensitive(False)
        self.by_hash_btn.connect("clicked", lambda _b: self._start_search(by_hash=True))
        buttons.append(self.by_hash_btn)
        # Name-base suggestions (issue #185): box art only -- the mirror
        # behind the previews carries no cartridge labels.
        self.suggest_btn = None
        if self.art_kind == COVER_ART_TYPE_BOXART:
            self.suggest_btn = Gtk.Button(label=t("artwork.search.suggestions"))
            self.suggest_btn.connect("clicked", lambda _b: self._start_suggestions())
            buttons.append(self.suggest_btn)
        # Only up while a search runs: a provider chain can take a while, and
        # the only way out used to be closing the window.
        self.cancel_btn = Gtk.Button(label=t("artwork.search.cancel"))
        self.cancel_btn.add_css_class("destructive-action")
        self.cancel_btn.set_visible(False)
        self.cancel_btn.connect("clicked", lambda _b: self._cancel_search())
        buttons.append(self.cancel_btn)
        self.spinner = Gtk.Spinner()
        buttons.append(self.spinner)
        self.status = Gtk.Label(xalign=0, hexpand=True)
        self.status.add_css_class("dim-label")
        buttons.append(self.status)
        self.append(buttons)

        self.results = Gtk.FlowBox()
        self.results.set_valign(Gtk.Align.START)
        self.results.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.results.set_homogeneous(False)
        # Same lattice as the library grid, so a result reads exactly like the
        # card it is going to become.
        self.results.add_css_class("rom-grid")
        spacing = scale_spacing(GRID_SPACING, _RESULT_ZOOM)
        self.results.set_column_spacing(spacing)
        self.results.set_row_spacing(spacing)
        self.results.connect("selected-children-changed", self._sync_selection_marks)
        scroller = Gtk.ScrolledWindow(vexpand=True)
        scroller.set_child(self.results)
        self.append(scroller)

        self._prefill_hash()

    # -- hash prefill ------------------------------------------------------
    def _prefill_hash(self):
        rom_path = self.manager.rom.get("path")
        if not rom_path:
            self.hash_entry.set_placeholder_text("")
            return

        extensions = get_supported_extensions(self.manager.rom.get("console"))

        def _worker():
            # The CRC the lookup sends: for a zipped ROM, the entry inside the
            # archive, not the archive itself (issue #506). Never raises.
            digest = rom_identity(rom_path, extensions).crc32 or ""
            GLib.idle_add(self._set_hash, digest)

        Thread(target=_worker, daemon=True).start()

    def _set_hash(self, digest):
        if digest:
            self.hash_entry.set_text(digest)
            # A hash that lands mid-search must not re-arm the button the
            # running search just disabled.
            self.by_hash_btn.set_sensitive(not self._running)
        else:
            self.hash_entry.set_placeholder_text("")
        return False

    # -- searching ---------------------------------------------------------
    def search_if_idle(self):
        """Search by name unless results are shown or a search is running."""
        if not self._candidates and not self._running:
            self._start_search(by_hash=False)

    def _start_search(self, by_hash):
        self._search_seq += 1
        seq = self._search_seq
        self._candidates.clear()
        while (child := self.results.get_child_at_index(0)) is not None:
            self.results.remove(child)
        self._set_running(True)
        self.status.set_text(self.manager.t("artwork.search.running"))

        dest = self.manager.temp_dir / f"{self.page_id}-{seq}"
        rom = self.manager.rom

        artwork_search.search_artwork_async(
            console=rom["console"],
            rom_name=self.name_entry.get_text().strip() or default_name(rom),
            sync_settings=self.manager.sync_settings,
            art_kind=self.art_kind,
            dest_dir=dest,
            rom_path=rom.get("path") if by_hash else None,
            on_result=lambda cand, s=seq: self._decode_result(s, cand),
            should_cancel=lambda s=seq: s != self._search_seq or self.manager.closed,
            on_done=lambda results, s=seq: GLib.idle_add(self._search_done, s, len(results)),
        )

    def _decode_result(self, seq, candidate):
        """Decode on the search thread, then hand the pixbuf to the UI.

        ``on_result`` already runs on a worker, and a burst of full-size box
        art decoded back-to-back inside an idle callback is exactly the load
        the library grid was moved off the main thread to avoid (issue #231).
        The shared cover cache does the decode and the scaling, so a result
        the grid has already shown costs nothing.
        """
        if seq != self._search_seq or self.manager.closed:
            return
        width, height = cover_size_for_console(self.manager.rom.get("console"), _RESULT_ZOOM)
        pixbuf = cover_cache.load_cover(candidate.path, width, height)
        if pixbuf is None:
            return
        GLib.idle_add(self._add_result, seq, candidate, pixbuf, width, height)

    def _add_result(self, seq, candidate, pixbuf, width, height):
        if seq != self._search_seq:
            return False
        try:
            texture = Gdk.Texture.new_for_pixbuf(pixbuf)
        except GLib.Error:
            return False

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        card.add_css_class("rom-card")

        # The check sits on top of the artwork so the picked image says so
        # itself, instead of leaving the selection to a thin outline.
        overlay = Gtk.Overlay()
        picture = FixedSizePicture(width, height)
        picture.set_content_fit(Gtk.ContentFit.CONTAIN)
        picture.add_css_class("rom-cover")
        picture.set_paintable(texture)
        overlay.set_child(picture)
        check = Gtk.Image.new_from_icon_name("object-select-symbolic")
        check.set_pixel_size(48)
        check.set_halign(Gtk.Align.CENTER)
        check.set_valign(Gtk.Align.CENTER)
        check.add_css_class("artwork-check")
        check.set_visible(False)
        overlay.add_overlay(check)
        card.append(overlay)

        if getattr(candidate, "title", None):
            # A name-base suggestion: the canonical stem is the whole point
            # of the candidate, so it is named on the card (issue #185).
            title = Gtk.Label(label=candidate.title)
            title.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
            title.set_max_width_chars(28)
            title.add_css_class("caption")
            card.append(title)
        provider = Gtk.Label(label=self.manager.t(f"artwork.provider.{candidate.provider}"))
        provider.add_css_class("dim-label")
        provider.add_css_class("caption")
        card.append(provider)

        child = Gtk.FlowBoxChild()
        child.set_child(card)
        child.candidate = candidate
        child.check = check
        child.card = card
        self.results.append(child)
        if len(self._candidates) == 0:
            self.results.select_child(child)
        self._candidates[id(child)] = candidate
        self._sync_selection_marks()
        return False

    def _sync_selection_marks(self, *_args):
        """Show the check on the selected result, and only on that one."""
        selected = {id(child) for child in self.results.get_selected_children()}
        index = 0
        while (child := self.results.get_child_at_index(index)) is not None:
            index += 1
            chosen = id(child) in selected
            check = getattr(child, "check", None)
            card = getattr(child, "card", None)
            if check is not None:
                check.set_visible(chosen)
            if card is None:
                continue
            if chosen:
                card.add_css_class("rom-card-selected")
            else:
                card.remove_css_class("rom-card-selected")

    def _cancel_search(self):
        """Drop the running search: the sequence bump is what stops it.

        Every callback the search holds is bound to the sequence it started
        with, so bumping it makes the worker's ``should_cancel`` true and
        discards whatever is already in flight toward the UI.
        """
        self._search_seq += 1
        logger.info("artwork search cancelled: page=%s", self.page_id)
        self._set_running(False)
        self.status.set_text(self.manager.t("artwork.search.cancelled"))

    def _set_running(self, running):
        self._running = running
        self.cancel_btn.set_visible(running)
        self.by_name_btn.set_sensitive(not running)
        self.by_hash_btn.set_sensitive(not running and bool(self.hash_entry.get_text()))
        if self.suggest_btn is not None:
            self.suggest_btn.set_sensitive(not running)
        if running:
            self.spinner.start()
        else:
            self.spinner.stop()

    def _search_done(self, seq, count):
        if seq != self._search_seq:
            return False
        self._set_running(False)
        if count == 0 and self.suggest_btn is not None:
            # The provider chain came up empty: exactly the case the
            # name-base suggestions exist for (issue #185).
            self._start_suggestions()
            return False
        key = "artwork.search.none" if count == 0 else "artwork.search.found"
        self.status.set_text(self.manager.t(key, count=count))
        return False

    # -- name-base suggestions (issue #185) --------------------------------
    def _start_suggestions(self):
        self._search_seq += 1
        seq = self._search_seq
        self._candidates.clear()
        while (child := self.results.get_child_at_index(0)) is not None:
            self.results.remove(child)
        self._set_running(True)
        self.status.set_text(self.manager.t("artwork.search.running"))

        dest = self.manager.temp_dir / f"{self.page_id}-suggest-{seq}"
        rom = self.manager.rom
        artwork_search.suggest_artwork_async(
            console=rom["console"],
            query=self.name_entry.get_text().strip() or default_name(rom),
            dest_dir=dest,
            on_result=lambda cand, s=seq: self._decode_result(s, cand),
            should_cancel=lambda s=seq: s != self._search_seq or self.manager.closed,
            on_done=lambda mode, results, s=seq: GLib.idle_add(
                self._suggestions_done, s, mode, len(results)
            ),
        )

    def _suggestions_done(self, seq, mode, count):
        if seq != self._search_seq:
            return False
        self._set_running(False)
        if count == 0:
            self.status.set_text(self.manager.t("artwork.search.none"))
        elif mode == artwork_search.SUGGESTION_MODE_FUZZY:
            # Approximate matches must say so: similarity-ranked candidates
            # are for a human to judge, never to silently trust.
            self.status.set_text(
                self.manager.t("artwork.search.suggestions_fuzzy", count=count)
            )
        else:
            self.status.set_text(
                self.manager.t("artwork.search.suggestions_found", count=count)
            )
        return False

    def selected_candidate(self):
        selected = self.results.get_selected_children()
        if not selected:
            return None
        return getattr(selected[0], "candidate", None)


class _PreviewArea(Gtk.DrawingArea):
    """Pixbuf preview that owns its geometry, so crop coordinates map 1:1.

    Draws the working pixbuf scaled to fit and, in crop mode, a draggable
    rectangle with corner handles. Everything is in widget coordinates and
    converted to pixbuf pixels only when the crop is applied.
    """

    HANDLE = 12
    MIN_SIZE = 24

    def __init__(self):
        super().__init__()
        self.pixbuf = None
        self.crop_mode = False
        self.crop_rect = None  # (x, y, w, h) in widget coords
        self._drag = None
        self.set_hexpand(True)
        self.set_vexpand(True)
        self.set_draw_func(self._draw)

        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._on_drag_begin)
        drag.connect("drag-update", self._on_drag_update)
        drag.connect("drag-end", lambda *_a: setattr(self, "_drag", None))
        self.add_controller(drag)

    # -- geometry ----------------------------------------------------------
    def _image_box(self, width=None, height=None):
        """Where the scaled pixbuf sits inside the widget: (x, y, w, h, scale)."""
        if self.pixbuf is None:
            return None
        w = width if width is not None else self.get_width()
        h = height if height is not None else self.get_height()
        if w <= 0 or h <= 0:
            return None
        pw, ph = self.pixbuf.get_width(), self.pixbuf.get_height()
        scale = min(w / pw, h / ph, 1.0)
        iw, ih = pw * scale, ph * scale
        return ((w - iw) / 2, (h - ih) / 2, iw, ih, scale)

    def set_pixbuf(self, pixbuf):
        self.pixbuf = pixbuf
        self.crop_rect = None
        self.queue_draw()

    def set_crop_mode(self, enabled):
        self.crop_mode = enabled
        box = self._image_box()
        if enabled and box:
            x, y, w, h, _ = box
            inset_w, inset_h = w * 0.1, h * 0.1
            self.crop_rect = [x + inset_w, y + inset_h, w - 2 * inset_w, h - 2 * inset_h]
        else:
            self.crop_rect = None
        self.queue_draw()

    def crop_in_pixbuf_coords(self):
        box = self._image_box()
        if not (box and self.crop_rect and self.pixbuf):
            return None
        bx, by, bw, bh, scale = box
        x, y, w, h = self.crop_rect
        px = max(0, int((x - bx) / scale))
        py = max(0, int((y - by) / scale))
        pw = min(self.pixbuf.get_width() - px, int(w / scale))
        ph = min(self.pixbuf.get_height() - py, int(h / scale))
        if pw <= 0 or ph <= 0:
            return None
        return px, py, pw, ph

    # -- drawing -----------------------------------------------------------
    def _draw(self, _area, cr, width, height):
        box = self._image_box(width, height)
        if not box:
            return
        x, y, w, h, scale = box
        cr.save()
        cr.translate(x, y)
        cr.scale(scale, scale)
        Gdk.cairo_set_source_pixbuf(cr, self.pixbuf, 0, 0)
        cr.paint()
        cr.restore()

        if not (self.crop_mode and self.crop_rect):
            return
        rx, ry, rw, rh = self.crop_rect
        # Dim everything outside the crop rectangle.
        cr.set_source_rgba(0, 0, 0, 0.45)
        cr.rectangle(x, y, w, h)
        cr.rectangle(rx, ry + rh, rw, -rh)  # negative height punches the hole
        cr.set_fill_rule(1)  # EVEN_ODD
        cr.fill()
        cr.set_source_rgba(1, 1, 1, 0.9)
        cr.set_line_width(2)
        cr.rectangle(rx, ry, rw, rh)
        cr.stroke()
        half = self.HANDLE / 2
        for cx, cy in self._corners():
            cr.rectangle(cx - half, cy - half, self.HANDLE, self.HANDLE)
        cr.fill()

    def _corners(self):
        x, y, w, h = self.crop_rect
        return [(x, y), (x + w, y), (x, y + h), (x + w, y + h)]

    # -- interaction ---------------------------------------------------------
    def _on_drag_begin(self, _gesture, start_x, start_y):
        if not (self.crop_mode and self.crop_rect):
            return
        for index, (cx, cy) in enumerate(self._corners()):
            if abs(start_x - cx) <= self.HANDLE and abs(start_y - cy) <= self.HANDLE:
                self._drag = ("corner", index, list(self.crop_rect))
                return
        x, y, w, h = self.crop_rect
        if x <= start_x <= x + w and y <= start_y <= y + h:
            self._drag = ("move", None, list(self.crop_rect))

    def _on_drag_update(self, _gesture, offset_x, offset_y):
        if not (self._drag and self.crop_rect):
            return
        mode, index, origin = self._drag
        box = self._image_box()
        if not box:
            return
        bx, by, bw, bh, _ = box
        x, y, w, h = origin
        if mode == "move":
            x = min(max(x + offset_x, bx), bx + bw - w)
            y = min(max(y + offset_y, by), by + bh - h)
        else:
            # Corners: 0=TL 1=TR 2=BL 3=BR. Opposite corner stays anchored.
            x2, y2 = x + w, y + h
            if index in (0, 2):
                x = min(max(x + offset_x, bx), x2 - self.MIN_SIZE)
            else:
                x2 = max(min(x2 + offset_x, bx + bw), x + self.MIN_SIZE)
            if index in (0, 1):
                y = min(max(y + offset_y, by), y2 - self.MIN_SIZE)
            else:
                y2 = max(min(y2 + offset_y, by + bh), y + self.MIN_SIZE)
            w, h = x2 - x, y2 - y
        self.crop_rect = [x, y, w, h]
        self.queue_draw()



class _Editor(Gtk.Box):
    """The crop area and the edits that apply to a working copy of an image."""

    def __init__(self, t):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self._original = None
        self.pixbuf = None
        self.set_margin_top(12)
        self.set_margin_bottom(12)
        self.set_margin_start(12)
        self.set_margin_end(12)
        self.preview = _PreviewArea()
        self.append(self.preview)
        self.append(self._build_actions(t))

    def _build_actions(self, t):
        """Everything that acts on the image, on a single row."""
        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        actions.set_halign(Gtk.Align.CENTER)

        self.crop_toggle = Gtk.ToggleButton()
        self.crop_toggle.set_child(
            Adw.ButtonContent(icon_name="edit-cut-symbolic", label=t("artwork.import.crop"))
        )
        self.crop_toggle.connect("toggled", self._on_crop_toggled)
        actions.append(self.crop_toggle)
        self.crop_apply = Gtk.Button(label=t("artwork.import.crop_apply"))
        self.crop_apply.add_css_class("suggested-action")
        self.crop_apply.set_visible(False)
        self.crop_apply.connect("clicked", lambda _b: self._apply_crop())
        actions.append(self.crop_apply)

        # The four transforms read as one control, so they are linked.
        transforms = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        transforms.add_css_class("linked")
        for icon, tooltip, handler in (
            ("object-flip-horizontal-symbolic", t("artwork.import.flip_h"),
             lambda: self._transform(lambda p: p.flip(True))),
            ("object-flip-vertical-symbolic", t("artwork.import.flip_v"),
             lambda: self._transform(lambda p: p.flip(False))),
            ("object-rotate-left-symbolic", t("artwork.import.rotate_left"),
             lambda: self._transform(
                 lambda p: p.rotate_simple(GdkPixbuf.PixbufRotation.COUNTERCLOCKWISE))),
            ("object-rotate-right-symbolic", t("artwork.import.rotate_right"),
             lambda: self._transform(
                 lambda p: p.rotate_simple(GdkPixbuf.PixbufRotation.CLOCKWISE))),
        ):
            btn = Gtk.Button(icon_name=icon)
            btn.set_tooltip_text(tooltip)
            btn.connect("clicked", lambda _b, fn=handler: fn())
            transforms.append(btn)
        actions.append(transforms)

        reset = Gtk.Button()
        reset.set_child(
            Adw.ButtonContent(icon_name="edit-undo-symbolic", label=t("artwork.import.reset"))
        )
        reset.connect("clicked", lambda _b: self._reset())
        actions.append(reset)
        return actions

    def set_image(self, pixbuf):
        self._original = pixbuf
        self.pixbuf = pixbuf
        self.preview.set_pixbuf(pixbuf)
        self.crop_toggle.set_active(False)

    def _transform(self, operation):
        result = operation(self.pixbuf)
        if result is not None:
            self.pixbuf = result
            self.preview.set_pixbuf(result)
            self.crop_toggle.set_active(False)

    def _reset(self):
        self.pixbuf = self._original
        self.preview.set_pixbuf(self._original)
        self.crop_toggle.set_active(False)

    def _on_crop_toggled(self, toggle):
        self.preview.set_crop_mode(toggle.get_active())
        self.crop_apply.set_visible(toggle.get_active())

    def _apply_crop(self):
        rect = self.preview.crop_in_pixbuf_coords()
        if rect is None:
            return
        x, y, w, h = rect
        self._transform(lambda p: p.new_subpixbuf(x, y, w, h).copy())


class _ArtworkDialog(Adw.Dialog):
    """What both dialogs share: the header, the toasts, the temp dir, saving."""

    #: The suggested button's string key, per art directory's word.
    ACCEPT_KEY = ""
    TITLE_KEY = ""

    def __init__(self, win, rom, art_dir, on_saved=None, notify=None):
        super().__init__()
        self.win = win
        self.rom = rom
        self.art_dir = art_dir
        self.noun = _PAGE_BY_DIR[art_dir]
        self.t = win.t
        self.closed = False
        self.on_saved = on_saved
        #: Where the outcome is said once the dialog closes: Game details'
        #: own toasts when it opened the dialog, the window's otherwise.
        self.notify = notify or win._toast
        self.sync_settings = win.config_manager.get_cover_sync_settings()
        self.temp_dir = artwork_search.artwork_temp_root() / uuid.uuid4().hex
        self.temp_dir.mkdir(parents=True, exist_ok=True)
        self.set_title(self.t(self.TITLE_KEY.format(noun=self.noun)))
        # A phone's width at the least, as the details dialog allows.
        self.set_size_request(360, 400)

        header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)
        header.set_title_widget(Adw.WindowTitle(title=self.get_title(), subtitle=rom.get("name", "")))
        self.cancel_btn = Gtk.Button(label=self.t("dialog.cancel"))
        self.cancel_btn.connect("clicked", lambda _b: self.close())
        header.pack_start(self.cancel_btn)
        self.accept_btn = Gtk.Button(label=self.t(self.ACCEPT_KEY.format(noun=self.noun)))
        self.accept_btn.add_css_class("suggested-action")
        self.accept_btn.connect("clicked", lambda _b: self.save())
        header.pack_end(self.accept_btn)

        self.view = Adw.ToolbarView()
        self.view.add_top_bar(header)
        self.toast_overlay = Adw.ToastOverlay()
        self.view.set_content(self.toast_overlay)
        self.set_child(self.view)
        self.connect("closed", self._on_closed)

    def set_body(self, widget):
        self.toast_overlay.set_child(widget)

    def toast(self, text):
        """Say ``text`` inside the dialog: the window under it hides a toast."""
        self.toast_overlay.add_toast(Adw.Toast(title=text))

    def _write(self):  # pragma: no cover - each dialog overrides it
        raise NotImplementedError

    def save(self):
        """Write the art to the slot, refresh what shows it, and close."""
        try:
            saved = self._write()
        except (ValueError, GLib.Error, OSError) as exc:
            logger.warning("artwork save failed: rom=%s error=%s", self.rom.get("name"), exc)
            self.toast(self.t("artwork.toast.save_failed"))
            return False
        if not saved:
            self.toast(self.t("artwork.toast.nothing_selected"))
            return False
        key = "toast.label.updated" if self.art_dir == LABEL_ART else "toast.cover.updated"
        self.notify(self.t(key, name=self.rom.get("name", "")))
        # Whoever asked for the dialog refreshes what it shows; the library
        # cards otherwise (once, not twice).
        if callable(self.on_saved):
            self.on_saved()
        else:
            self.win.refresh_rom_artwork(self.rom)
        self.close()
        return True

    def _save_file(self, path, **meta):
        roms_dir = Path(self.win.roms_path)
        saved = save_local_art(roms_dir, self.rom["console"], self.rom["name"], path, self.art_dir)
        artwork_sources.record(
            roms_dir, self.rom["console"], self.art_dir, self.rom["name"], saved,
            artwork_sources.SOURCE_MANUAL, **meta,
        )
        return saved

    def _on_closed(self, *_args):
        self.closed = True
        shutil.rmtree(self.temp_dir, ignore_errors=True)


class ArtworkMatchDialog(_ArtworkDialog):
    """Pick another match… : the search for one slot, every image found."""

    TITLE_KEY = "artwork.match.title.{noun}"
    ACCEPT_KEY = "artwork.match.use.{noun}"

    def __init__(self, win, rom, art_dir=COVER_ART, on_saved=None, notify=None):
        super().__init__(win, rom, art_dir, on_saved=on_saved, notify=notify)
        # Wide enough for two result cards side by side at the grid's top zoom.
        self.set_content_width(820)
        self.set_content_height(620)
        self.search = _SearchTab(self, self.noun)
        self.search.results.connect("selected-children-changed", self._sync_accept)
        self.set_body(self.search)
        self._sync_accept()
        # It opens searching, as the manager's "Pick Another Match" did.
        self.search.search_if_idle()

    def _sync_accept(self, *_args):
        self.accept_btn.set_sensitive(self.search.selected_candidate() is not None)

    def _write(self):
        candidate = self.search.selected_candidate()
        if candidate is None:
            return None
        return self._save_file(candidate.path, origin="search", provider=candidate.provider)


class ArtworkAdjustDialog(_ArtworkDialog):
    """Adjust… : the editor on the slot's current image, saved back to it."""

    TITLE_KEY = "artwork.adjust.title.{noun}"
    ACCEPT_KEY = "artwork.action.save"

    def __init__(self, win, rom, art_dir, pixbuf, on_saved=None, notify=None):
        super().__init__(win, rom, art_dir, on_saved=on_saved, notify=notify)
        self.set_content_width(780)
        self.set_content_height(620)
        self.editor = _Editor(self.t)
        self.editor.set_image(pixbuf)
        self.set_body(self.editor)

    @staticmethod
    def load(path):
        """The image at ``path``, or None when it cannot be decoded."""
        try:
            return GdkPixbuf.Pixbuf.new_from_file(str(path))
        except GLib.Error:
            return None

    def save(self):
        """Nothing edited: close, and leave the art (and where it came from)
        as it was, instead of re-saving it as chosen by the user."""
        if self.editor.pixbuf is self.editor._original:
            self.close()
            return False
        return super().save()

    def _write(self):
        working = self.temp_dir / "adjusted.png"
        self.editor.pixbuf.savev(str(working), "png", [], [])
        return self._save_file(working, origin="adjusted")
