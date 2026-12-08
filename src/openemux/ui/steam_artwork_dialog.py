""""Steam artwork…": choose a game's Steam images from SteamGridDB (issue 1164).

First the game: SteamGridDB's results for its title, each with its year, the
title + year match selected, and a search field to try another name. Then one
row per Steam slot, each a strip of SteamGridDB's images; the portrait also
offers the game's own OpenEmux cover. Save keeps the chosen images beside the
game's other artwork and remembers the choice, so later writes reuse it.

Every request runs on a worker; the dialog is plain focusable widgets, so a
pad moves through it the way it moves through any dialog.
"""

import logging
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


def _run_in_worker(target):
    """Run ``target`` on a daemon thread; the one seam the tests replace."""
    threading.Thread(target=target, name="openemux-steamgriddb", daemon=True).start()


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
        box.append(self.results)
        self.slots_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.append(self.slots_box)
        scroller = Gtk.ScrolledWindow(vexpand=True)
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_child(box)
        view.set_content(scroller)
        self.run_search(self.title)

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
            self.results.select_row(self.results.get_row_at_index(results.index(preferred)))
        else:
            self._say("steam.art.pick_game")
        return GLib.SOURCE_REMOVE

    def _on_result_selected(self, _listbox, row):
        if row is None:
            return
        self.pick_game(row.result)

    # ----- choosing the images --------------------------------------------------
    def pick_game(self, result):
        self.game = result
        self.picked = {}
        self.save_button.set_sensitive(False)
        self._generation += 1
        generation = self._generation
        self._say("steam.art.loading")

        def _work():
            slots = {}
            try:
                for slot in SLOT_ORDER:
                    images = self.client.images(slot, result.id)
                    slots[slot] = [(image, self._thumb(image)) for image in images]
            except sgdb.SgdbError as exc:
                GLib.idle_add(self._show_error, generation, exc)
                return
            GLib.idle_add(self._show_slots, generation, slots)

        _run_in_worker(_work)

    def _thumb(self, image):
        try:
            return self.client.fetch(image.thumb)
        except sgdb.SgdbError:
            return None

    def _show_slots(self, generation, slots):
        if generation != self._generation:
            return GLib.SOURCE_REMOVE
        self._say("")
        child = self.slots_box.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self.slots_box.remove(child)
            child = following
        same_game = self.choice.get("game") == self.game.id
        remembered = (self.choice.get("images") or {}) if same_game else {}
        for slot in SLOT_ORDER:
            self.slots_box.append(self._slot_row(slot, slots.get(slot, []), remembered.get(slot)))
        self.save_button.set_sensitive(True)
        return GLib.SOURCE_REMOVE

    def _slot_row(self, slot, images, remembered):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        label = Gtk.Label(label=self.t(SLOT_LABELS[slot]), xalign=0)
        label.add_css_class("heading")
        box.append(label)
        strip = Gtk.Box(spacing=6)
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        scroller.set_child(strip)
        box.append(scroller)
        group = None
        buttons = []
        if slot == "portrait" and self.cover is not None:
            button = Gtk.ToggleButton(label=self.t("steam.art.use_cover"))
            button.choice = COVER
            buttons.append(button)
        for image, data in images:
            button = Gtk.ToggleButton()
            picture = Gtk.Picture()
            picture.set_paintable(_texture(data))
            picture.set_size_request(-1, THUMB_HEIGHT)
            picture.set_can_shrink(True)
            button.set_child(picture)
            button.set_tooltip_text(f"{image.width}×{image.height}" if image.width else None)
            button.choice = image
            buttons.append(button)
        if not buttons:
            empty = Gtk.Label(label=self.t("steam.art.slot_empty"), xalign=0)
            empty.add_css_class("dim-label")
            strip.append(empty)
            return box
        for button in buttons:
            if group is None:
                group = button
            else:
                button.set_group(group)
            button.add_css_class("flat")
            button.add_css_class("steam-art-choice")
            button.connect("toggled", self._on_toggled, slot)
            strip.append(button)
        initial = buttons[0]
        for button in buttons:
            if remembered is not None and getattr(button.choice, "id", None) == remembered:
                initial = button
        initial.set_active(True)
        self.picked[slot] = initial.choice
        return box

    def _on_toggled(self, button, slot):
        if button.get_active():
            self.picked[slot] = button.choice

    # ----- saving -----------------------------------------------------------------
    def _on_save(self, _button):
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
        self.save_button.set_sensitive(True)
        self._say(self._error_key(exc) if isinstance(exc, sgdb.SgdbError) else "steam.art.save_failed")
        return GLib.SOURCE_REMOVE

    def _saved(self, choice):
        self.flow.store.set_art_choice(self.rom["path"], choice)
        self.close()
        self.flow.artwork_saved(self.rom)
        return GLib.SOURCE_REMOVE
