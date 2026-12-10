""""Steam artwork…": choose a game's Steam images from SteamGridDB (issue 1164).

First the game: SteamGridDB's results for its title, each with its year, the
title + year match selected, and a search field to try another name. Then one
row per Steam slot, each a strip of SteamGridDB's images; the portrait also
offers the game's own OpenEmux cover. Save keeps the chosen images beside the
game's other artwork and remembers the choice, so later writes reuse it.

Every request runs on a worker; the dialog is plain focusable widgets, so a
pad moves through it the way it moves through any dialog.

A strip shows up as soon as its list arrives, a placeholder per image, and
the thumbnails fill in as a small pool downloads them (issue 1294). Scrolling
a strip to its end loads that slot's next page, with a spinner as its last
item. A slot whose list failed says so with a Retry; the others go on.
"""

import logging
import queue
import threading

import gi

gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, Gdk, GLib, Gtk

from openemux.core import steamgriddb as sgdb
from openemux.core.scraper import find_local_art

logger = logging.getLogger(__name__)

#: The slots in the order the picker shows them, with their titles.
SLOT_LABELS = {
    "portrait": "steam.art.slot.portrait",
    "wide": "steam.art.slot.wide",
    "hero": "steam.art.slot.hero",
    "logo": "steam.art.slot.logo",
    "icon": "steam.art.slot.icon",
}
SLOT_ORDER = tuple(SLOT_LABELS)
#: The portrait's "Use OpenEmux cover" choice.
COVER = "cover"
THUMB_HEIGHT = 96
#: The game list's tallest, about three and a half rows: a name many games
#: share must not push the image rows out of the dialog (issue 1294).
RESULTS_MAX_HEIGHT = 200
#: Thumbnails downloading at once, across every open picker.
THUMB_WORKERS = 4
#: How close to a strip's end (in pixels) its next page starts loading.
LOAD_MORE_MARGIN = THUMB_HEIGHT


def _run_in_worker(target):
    """Run ``target`` on a daemon thread; a seam the tests replace."""
    threading.Thread(target=target, name="openemux-steamgriddb", daemon=True).start()


class _Pool:
    """A few daemon threads taking jobs in order: the thumbnails' downloads.

    Daemon threads, so a download in flight never holds up quitting the app.
    """

    def __init__(self, workers):
        self.workers = workers
        self._jobs = queue.SimpleQueue()
        self._started = 0
        self._lock = threading.Lock()

    def submit(self, target):
        self._jobs.put(target)
        with self._lock:
            if self._started < self.workers:
                self._started += 1
                threading.Thread(target=self._loop, name="openemux-steamgriddb-thumb",
                                 daemon=True).start()

    def _loop(self):
        while True:
            job = self._jobs.get()
            # One job that breaks must not take its thread, and with it a
            # share of every later thumbnail, down for the app's life.
            try:
                job()
            except Exception:
                logger.exception("A Steam artwork thumbnail job failed")


_THUMBS = _Pool(THUMB_WORKERS)


def _run_in_pool(target):
    """Queue ``target`` for the thumbnail pool; the other seam the tests replace."""
    _THUMBS.submit(target)


def _texture(data):
    """A texture for downloaded image bytes; None when they are not an image."""
    if not data:
        return None
    try:
        return Gdk.Texture.new_from_bytes(GLib.Bytes.new(data))
    except GLib.Error:
        return None


class SteamArtworkDialog(Adw.Dialog):
    """The picker for one game."""

    def __init__(self, window, flow, rom):
        super().__init__()
        self.win = window
        self.flow = flow
        self.rom = rom
        self.t = window.t
        self.title, self.year, self.directory, self.stem = flow.art_target(rom)
        self.client = sgdb.Client(flow.keys.get())
        self.choice = flow.store.art_choice(rom["path"])
        self.cover = find_local_art(window.roms_path, rom["console"], rom["name"])
        #: The SteamGridDB game shown, and the image picked per slot (an
        #: :class:`sgdb.Image`, or :data:`COVER`).
        self.game = None
        self.picked = {}
        #: Bumped on every search and every game picked: answers that arrive
        #: for an older one are dropped.
        self._generation = 0
        self._results = []
        #: ``{slot: _Strip}`` for the game shown.
        self.strips = {}
        self._closed = False
        #: A save in flight: Save stays off whatever page arrives meanwhile.
        self._saving = False

        self.set_title(self.t("steam.art.title", name=rom["name"]))
        self.set_content_width(760)
        self.set_content_height(640)
        view = Adw.ToolbarView()
        header = Adw.HeaderBar()
        self.save_button = Gtk.Button(label=self.t("details.save"))
        self.save_button.add_css_class("suggested-action")
        self.save_button.set_sensitive(False)
        self.save_button.connect("clicked", self._on_save)
        header.pack_end(self.save_button)
        view.add_top_bar(header)
        self.set_child(view)

        if not flow.has_key():
            # Nothing to save until there is a key.
            self.save_button.set_visible(False)
            view.set_content(self._no_key_page())
            return

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_margin_top(12)
        box.set_margin_bottom(12)
        box.set_margin_start(12)
        box.set_margin_end(12)
        self.search = Gtk.SearchEntry()
        self.search.set_text(self.title)
        self.search.connect("activate", lambda _e: self.run_search(self.search.get_text()))
        # The entry takes Escape for itself; here it closes the picker, as
        # Escape does everywhere else in the dialog.
        self.search.connect("stop-search", lambda _e: self.close())
        box.append(self.search)
        self.status = Gtk.Label(xalign=0, wrap=True)
        self.status.add_css_class("dim-label")
        box.append(self.status)
        self.results = Gtk.ListBox()
        self.results.add_css_class("boxed-list")
        self.results.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.results.connect("row-selected", self._on_result_selected)
        self.results_scroller = Gtk.ScrolledWindow()
        self.results_scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.results_scroller.set_propagate_natural_height(True)
        self.results_scroller.set_max_content_height(RESULTS_MAX_HEIGHT)
        self.results_scroller.set_child(self.results)
        # The row to bring into view once the list is laid out.
        self._reveal = None
        self.results_scroller.get_vadjustment().connect("changed", self._on_results_laid_out)
        box.append(self.results_scroller)
        self.hint = Gtk.Label(label=self.t("steam.art.hint"), xalign=0, wrap=True)
        self.hint.add_css_class("dim-label")
        self.hint.set_visible(False)
        box.append(self.hint)
        self.slots_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.append(self.slots_box)
        scroller = Gtk.ScrolledWindow(vexpand=True)
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_child(box)
        # Its children at their natural height: with the default (minimum),
        # the game list would shrink to one row whenever the page scrolls.
        scroller.get_child().set_vscroll_policy(Gtk.ScrollablePolicy.NATURAL)
        view.set_content(scroller)
        # Closed: whatever is still queued for this picker is skipped.
        self.connect("closed", self._on_closed)
        self.run_search(self.title)

    def _on_closed(self, _dialog):
        self._closed = True
        self._generation += 1

    def _no_key_page(self):
        page = Adw.StatusPage(
            title=self.t("steam.art.no_key.title"),
            description=self.t("steam.art.no_key.body"),
            icon_name="image-x-generic-symbolic",
        )
        button = Gtk.Button(label=self.t("steam.art.no_key.open"))
        button.add_css_class("pill")
        button.set_halign(Gtk.Align.CENTER)
        button.connect("clicked", self._on_open_settings)
        page.set_child(button)
        return page

    def _on_open_settings(self, _button):
        self.close()
        self.win._open_preferences(page="accounts")

    # ----- choosing the game ----------------------------------------------------
    def _say(self, key, **kwargs):
        self.status.set_text(self.t(key, **kwargs) if key else "")
        # An empty line would still take its row and leave a gap.
        self.status.set_visible(bool(key))

    def _error_key(self, exc):
        return "steam.art.key_refused" if isinstance(exc, sgdb.AuthError) else "steam.art.unreachable"

    def run_search(self, term):
        self._generation += 1
        generation = self._generation
        # The strips shown belong to the game of the last search: they would
        # never finish loading now, so they go.
        self._clear_slots()
        self._say("steam.art.searching")

        def _work():
            try:
                results = self.client.search(term)
            except sgdb.SgdbError as exc:
                GLib.idle_add(self._show_error, generation, exc)
                return
            GLib.idle_add(self._show_results, generation, term, results)

        _run_in_worker(_work)

    def _show_error(self, generation, exc):
        if generation == self._generation:
            self._say(self._error_key(exc))
        return GLib.SOURCE_REMOVE

    def _show_results(self, generation, term, results):
        if generation != self._generation:
            return GLib.SOURCE_REMOVE
        self._reveal = None
        self._results = results
        self.results.remove_all()
        for result in results:
            row = Adw.ActionRow(title=GLib.markup_escape_text(result.name))
            if result.year:
                row.set_subtitle(str(result.year))
            row.result = result
            self.results.append(row)
        if not results:
            self._say("steam.art.no_results")
            return GLib.SOURCE_REMOVE
        self._say("")
        preferred = None
        if self.choice.get("game"):
            preferred = next((r for r in results if r.id == self.choice["game"]), None)
        if preferred is None:
            preferred = sgdb.match(results, term, self.year)
        if preferred is not None:
            row = self.results.get_row_at_index(results.index(preferred))
            self.results.select_row(row)
            # The chosen game in view, even far down the list; once laid out.
            self._reveal = row
            self._on_results_laid_out(self.results_scroller.get_vadjustment())
        else:
            self._say("steam.art.pick_game")
        return GLib.SOURCE_REMOVE

    def _on_results_laid_out(self, adjustment):
        # The rows are all one height, so the row's place follows from the
        # list's: no need to wait for the row's own allocation.
        # Wait for a list taller than its window: before that, it is not laid out
        # yet, or every row is already in view.
        if self._reveal is None or not self._results or adjustment.get_upper() <= adjustment.get_page_size():
            return
        row_height = adjustment.get_upper() / len(self._results)
        top = self._reveal.get_index() * row_height
        self._reveal = None
        # After this layout pass: it sets the value once "changed" is out.
        GLib.idle_add(self._clamp, adjustment, top, top + row_height)

    def _clamp(self, adjustment, top, bottom):
        adjustment.clamp_page(top, bottom)
        return GLib.SOURCE_REMOVE

    def _on_result_selected(self, _listbox, row):
        if row is None:
            return
        self.pick_game(row.result)

    # ----- choosing the images --------------------------------------------------
    def pick_game(self, result):
        self.game = result
        self._generation += 1
        generation = self._generation
        self._say("")
        self._clear_slots()
        same_game = self.choice.get("game") == result.id
        remembered = (self.choice.get("images") or {}) if same_game else {}
        self.strips = {}
        for slot in SLOT_ORDER:
            strip = _Strip(self, slot, generation, remembered.get(slot))
            self.strips[slot] = strip
            self.slots_box.append(strip.box)
        self.hint.set_visible(True)
        for strip in self.strips.values():
            strip.load_next()

    def _clear_slots(self):
        self.picked = {}
        self.strips = {}
        self.save_button.set_sensitive(False)
        self.hint.set_visible(False)
        child = self.slots_box.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self.slots_box.remove(child)
            child = following

    def _update_save(self):
        """Save once every slot's list is in: a choice needs only the image's id."""
        ready = (not self._saving and bool(self.strips)
                 and all(s.listed for s in self.strips.values()))
        self.save_button.set_sensitive(ready)

    def _on_toggled(self, button, slot):
        if button.get_active():
            self.picked[slot] = button.choice

    # ----- saving -----------------------------------------------------------------
    def _on_save(self, _button):
        self._saving = True
        self.save_button.set_sensitive(False)
        self._say("steam.art.saving")
        game, picked = self.game, dict(self.picked)

        def _work():
            images = {}
            try:
                # A slot the game shown has nothing for: the previous game's
                # image must not stay behind and go to Steam.
                sgdb.clear_cached(self.directory, self.stem, [s for s in SLOT_ORDER if s not in picked])
                for slot, choice in picked.items():
                    if choice == COVER:
                        sgdb.clear_cached(self.directory, self.stem, (slot,))
                        continue
                    sgdb.store_image(self.client, choice, self.directory, self.stem, slot)
                    images[slot] = choice.id
            except (sgdb.SgdbError, OSError) as exc:
                GLib.idle_add(self._save_failed, exc)
                return
            GLib.idle_add(self._saved, {"game": game.id, "name": game.name, "images": images})

        _run_in_worker(_work)

    def _save_failed(self, exc):
        self._saving = False
        self.save_button.set_sensitive(True)
        self._say(self._error_key(exc) if isinstance(exc, sgdb.SgdbError) else "steam.art.save_failed")
        # The save may have removed or replaced some images before it failed.
        self.flow.artwork_changed(self.rom)
        return GLib.SOURCE_REMOVE

    def _saved(self, choice):
        self._saving = False
        self.flow.store.set_art_choice(self.rom["path"], choice)
        # Closed while it saved: the save still counts, there is just nothing to close.
        if not self._closed:
            self.close()
        self.flow.artwork_saved(self.rom)
        return GLib.SOURCE_REMOVE


class _Strip:
    """One slot's row: its title and a strip of images that grows page by page."""

    def __init__(self, dialog, slot, generation, remembered):
        self.dialog = dialog
        self.slot = slot
        self.generation = generation
        self.remembered = remembered
        #: The next page to ask for, whether there is one, and whether the
        #: first page is in (Save waits for every slot's).
        self.page = 0
        self.more = True
        self.listed = False
        self.loading = False
        #: The list failed: no load starts by itself until Retry.
        self.failed = False
        self.buttons = []
        #: The spinner or the error at the strip's end, while there is one.
        self.tail = None
        t = dialog.t
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        label = Gtk.Label(label=t(SLOT_LABELS[slot]), xalign=0)
        label.add_css_class("heading")
        self.box.append(label)
        self.strip = Gtk.Box(spacing=6)
        self.scroller = Gtk.ScrolledWindow()
        self.scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        self.scroller.set_child(self.strip)
        adjustment = self.scroller.get_hadjustment()
        adjustment.connect("value-changed", self._on_scrolled)
        adjustment.connect("changed", self._on_scrolled)
        self.box.append(self.scroller)
        if slot == "portrait" and dialog.cover is not None:
            button = Gtk.ToggleButton(label=t("steam.art.use_cover"))
            button.choice = COVER
            self._add_button(button)

    def _current(self):
        return self.generation == self.dialog._generation

    # ----- pages ----------------------------------------------------------------
    def _on_scrolled(self, adjustment):
        # Only once the strip is laid out, and near its end: the next page.
        if adjustment.get_page_size() <= 0:
            return
        end = adjustment.get_upper() - adjustment.get_page_size()
        if adjustment.get_value() >= end - LOAD_MORE_MARGIN:
            self.load_next()

    def load_next(self):
        if self.loading or self.failed or not self.more or not self._current():
            return
        self.loading = True
        self._set_tail(self._spinner())
        client, game_id, page = self.dialog.client, self.dialog.game.id, self.page

        def _work():
            try:
                images, more = client.image_page(self.slot, game_id, page)
            except sgdb.SgdbError as exc:
                GLib.idle_add(self._failed, exc)
                return
            GLib.idle_add(self._arrived, images, more)

        _run_in_worker(_work)

    def _arrived(self, images, more):
        if not self._current():
            return GLib.SOURCE_REMOVE
        self.loading = False
        self.page += 1
        self.more = bool(more)
        self._set_tail(None)
        for image in images:
            self._add_image(image)
        if not self.listed:
            if self._settled():
                self.listed = True
                self._first_page_in()
            else:
                # The remembered image, or the first image at all, is on a
                # later page: fetch it before the row counts as listed, or a
                # save would quietly swap the choice for the first image.
                self.load_next()
        self.dialog._update_save()
        return GLib.SOURCE_REMOVE

    def _remembered_button(self):
        if self.remembered is None:
            return None
        return next((b for b in self.buttons if getattr(b.choice, "id", None) == self.remembered), None)

    def _settled(self):
        """Whether the pages in are enough to make the row's first choice."""
        if not self.more:
            return True
        if self.remembered is not None:
            return self._remembered_button() is not None
        return bool(self.buttons)

    def _first_page_in(self):
        if not self.buttons:
            empty = Gtk.Label(label=self.dialog.t("steam.art.slot_empty"), xalign=0)
            empty.add_css_class("dim-label")
            self.strip.append(empty)
            return
        initial = self._remembered_button() or self.buttons[0]
        initial.set_active(True)
        self.dialog.picked[self.slot] = initial.choice

    def _failed(self, exc):
        if not self._current():
            return GLib.SOURCE_REMOVE
        self.loading = False
        self.failed = True
        self._set_tail(self._error(exc))
        return GLib.SOURCE_REMOVE

    def retry(self, _button=None):
        self.failed = False
        self.load_next()

    def _set_tail(self, widget):
        if self.tail is not None:
            self.strip.remove(self.tail)
        self.tail = widget
        if widget is not None:
            self.strip.append(widget)

    def _spinner(self):
        spinner = Gtk.Spinner(spinning=True, valign=Gtk.Align.CENTER)
        spinner.set_size_request(32, 32)
        spinner.set_margin_start(12)
        spinner.set_margin_end(12)
        spinner.set_tooltip_text(self.dialog.t("steam.art.loading"))
        spinner.update_property([Gtk.AccessibleProperty.LABEL], [self.dialog.t("steam.art.loading")])
        return spinner

    def _error(self, exc):
        """The lookbook's "Error with retry", inline at the strip's end."""
        box = Gtk.Box(spacing=12, valign=Gtk.Align.CENTER)
        box.set_margin_start(6)
        box.set_margin_end(6)
        icon = Gtk.Image.new_from_icon_name("network-wireless-no-route-symbolic")
        icon.add_css_class("dim-label")
        box.append(icon)
        message = Gtk.Label(label=self.dialog.t(self.dialog._error_key(exc)), xalign=0)
        message.add_css_class("dim-label")
        box.append(message)
        button = Gtk.Button(label=self.dialog.t("banner.assets.retry"))
        button.connect("clicked", self.retry)
        box.append(button)
        box.retry_button = button
        return box

    # ----- images ---------------------------------------------------------------
    def _add_button(self, button):
        if self.buttons:
            button.set_group(self.buttons[0])
        button.add_css_class("flat")
        button.add_css_class("steam-art-choice")
        button.connect("toggled", self.dialog._on_toggled, self.slot)
        self.buttons.append(button)
        self.strip.append(button)

    def _add_image(self, image):
        button = Gtk.ToggleButton()
        size = f"{image.width}×{image.height}" if image.width and image.height else None
        button.set_tooltip_text(size)
        # A picture has no text of its own: a screen reader hears the slot,
        # and the size when there is one, even with no tooltip.
        slot_name = self.dialog.t(SLOT_LABELS[self.slot])
        button.update_property([Gtk.AccessibleProperty.LABEL],
                               [f"{slot_name}, {size}" if size else slot_name])
        button.choice = image
        width = THUMB_HEIGHT
        if image.width and image.height:
            width = max(THUMB_HEIGHT // 2, min(THUMB_HEIGHT * 4, THUMB_HEIGHT * image.width // image.height))
        stack = Gtk.Stack()
        stack.set_size_request(width, THUMB_HEIGHT)
        # The lookbook's "Skeleton or placeholder": the card's placeholder box.
        placeholder = Gtk.Box()
        placeholder.add_css_class("rom-cover-placeholder")
        stack.add_named(placeholder, "placeholder")
        picture = Gtk.Picture()
        picture.set_can_shrink(True)
        stack.add_named(picture, "image")
        # A distinct "no preview", never the placeholder forever; still a choice.
        missing = Gtk.Image.new_from_icon_name("image-missing-symbolic")
        missing.set_pixel_size(32)
        missing.add_css_class("dim-label")
        stack.add_named(missing, "missing")
        stack.set_visible_child_name("placeholder")
        button.set_child(stack)
        button.picture = picture
        button.size = size
        self._add_button(button)
        _run_in_pool(lambda: self._fetch_thumb(button))

    def _fetch_thumb(self, button):
        # Queued for a game no longer shown, or a closed picker: skip it.
        if not self._current():
            return
        try:
            data = self.dialog.client.thumbnail(button.choice)
        except sgdb.SgdbError:
            data = None
        GLib.idle_add(self._show_thumb, button, data)

    def _show_thumb(self, button, data):
        if not self._current():
            return GLib.SOURCE_REMOVE
        texture = _texture(data)
        stack = button.get_child()
        if texture is not None:
            button.picture.set_paintable(texture)
            stack.set_visible_child_name("image")
            return GLib.SOURCE_REMOVE
        stack.set_visible_child_name("missing")
        t = self.dialog.t
        button.set_tooltip_text(t("steam.art.no_preview_size", size=button.size) if button.size
                                else t("steam.art.no_preview"))
        return GLib.SOURCE_REMOVE
