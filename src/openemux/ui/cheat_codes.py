"""The codes libretro's cheat database has for a game (issue 1214).

Pushed over the Cheats dialog by its "Find codes…" button. The page names
the database file it found for the game; a game with several files (raw
codes, Game Genie, Action Replay…) offers each. A code is added with its +
button and becomes an ordinary cheat, switched on. "Search all games…" finds
the game by title when the match is wrong, and the pick is remembered.

The database is downloaded only when the user presses Download. Reading and
downloading run on a worker thread; their answers come back on the main loop.
"""

import logging
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, GObject, Gtk, Pango

from openemux.core import cheat_database, cheats, retroachievements
from openemux.core.systems import get_system_display_name

logger = logging.getLogger(__name__)

#: Where the page's source line links.
SOURCE_URL = "https://github.com/libretro/libretro-database"


def _thread(target):
    threading.Thread(target=target, name="cheat-database", daemon=True).start()


def _main_loop(func):
    def run():
        func()
        return False

    GLib.idle_add(run, priority=GLib.PRIORITY_DEFAULT)


class CodeItem(GObject.Object):
    """One entry of a database file, as the list shows it."""

    def __init__(self, entry):
        super().__init__()
        self.name = entry["name"]
        self.codes = entry["codes"]
        self.heading = entry["heading"]
        self.fits = entry["fits"]
        self.search_text = self.name.casefold()

    def key(self):
        """What makes two cheats the same codes."""
        return tuple(cheats.split_codes(self.codes))


def _status_page(icon, title, button_label=None, on_click=None):
    page = Adw.StatusPage(icon_name=icon, title=title)
    button = None
    if button_label:
        button = Gtk.Button(label=button_label, halign=Gtk.Align.CENTER)
        button.add_css_class("pill")
        button.add_css_class("suggested-action")
        button.connect("clicked", lambda _b: on_click())
        page.set_child(button)
    return page, button


class CheatCodesPage(Adw.NavigationPage):
    def __init__(self, owner, database=None, run_async=_thread, dispatch=_main_loop):
        self.owner = owner
        self.t = t = owner.t
        super().__init__(title=t("cheats.codes.title"), tag="codes")
        self.rom = owner.rom
        self.console = self.rom.get("console")
        self.database = database or cheat_database.database_for(owner.win.config_manager)
        self._run_async = run_async
        self._dispatch = dispatch
        self._cancel = None
        self.game = None
        self.files = []
        self.items = []

        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(Adw.HeaderBar())
        self.banner = Adw.Banner(title=t("cheats.hardcore"))
        self.banner.set_revealed(
            retroachievements.hardcore_in_effect(getattr(owner.win.config_manager, "achievements", None))
        )
        toolbar.add_top_bar(self.banner)
        self.stack = Gtk.Stack()
        toolbar.set_content(self.stack)
        self.set_child(toolbar)

        size = cheat_database.APPROX_SIZE_MB
        page, self.download_button = _status_page(
            "folder-download-symbolic", t("cheats.codes.download.title"),
            t("cheats.codes.download.button"), lambda: self.start_download(),
        )
        page.set_description(t("cheats.codes.download.description", size=size))
        self.stack.add_named(page, "download")
        self.stack.add_named(self._build_progress(), "progress")
        self.failed_page, self.retry_button = _status_page(
            "network-wireless-no-route-symbolic", t("cheats.codes.failed.title"),
            t("cheats.codes.retry"), lambda: self.start_download(),
        )
        self.stack.add_named(self.failed_page, "failed")
        console_name = get_system_display_name(self.console)
        page, _ = _status_page("applications-games-symbolic", t("cheats.codes.none.title"))
        page.set_description(t("cheats.codes.no_console", console=console_name))
        self.stack.add_named(page, "no_console")
        self.none_page, self.none_search_button = _status_page(
            "system-search-symbolic", t("cheats.codes.none.title"),
            t("cheats.codes.search_games"), lambda: self.open_games(),
        )
        self.none_page.set_description(t("cheats.codes.none.description"))
        self.stack.add_named(self.none_page, "none")
        spinner = Gtk.Spinner(spinning=True, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        spinner.set_size_request(32, 32)
        self.stack.add_named(spinner, "loading")
        self.stack.add_named(self._build_codes(), "codes")

        if self.database.available():
            self.load()
        else:
            self.stack.set_visible_child_name("download")

    # ----- building ---------------------------------------------------------
    def _build_progress(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_valign(Gtk.Align.CENTER)
        for side in ("start", "end"):
            getattr(box, f"set_margin_{side}")(36)
        label = Gtk.Label(label=self.t("cheats.codes.downloading"), wrap=True)
        box.append(label)
        self.progress = Gtk.ProgressBar(show_text=True)
        box.append(self.progress)
        self.cancel_button = Gtk.Button(label=self.t("dialog.cancel"), halign=Gtk.Align.CENTER)
        self.cancel_button.add_css_class("pill")
        self.cancel_button.connect("clicked", lambda _b: self.cancel_download())
        box.append(self.cancel_button)
        return box

    def _build_codes(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for side in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{side}")(12)

        rows = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        rows.add_css_class("boxed-list")
        self.file_row = Adw.ComboRow(title=self.t("cheats.codes.file"))
        self.file_model = Gtk.StringList()
        self.file_row.set_model(self.file_model)
        self.file_row.connect("notify::selected", lambda *_a: self._on_file_selected())
        rows.append(self.file_row)
        box.append(rows)

        formats = cheats.code_formats(self.console)
        console = get_system_display_name(self.console)
        hint = (
            self.t("cheats.edit.formats", console=console, formats=", ".join(formats))
            if formats else self.t("cheats.edit.formats_unknown")
        )
        self.hint = Gtk.Label(label=hint, xalign=0.0, wrap=True)
        self.hint.add_css_class("caption")
        self.hint.add_css_class("dim-label")
        box.append(self.hint)

        self.search_entry = Gtk.SearchEntry(placeholder_text=self.t("cheats.codes.search"))
        self.search_entry.connect("search-changed", lambda _e: self.filter.changed(Gtk.FilterChange.DIFFERENT))
        box.append(self.search_entry)

        self.store = Gio.ListStore(item_type=CodeItem)
        self.filter = Gtk.CustomFilter.new(self._visible)
        self.filtered = Gtk.FilterListModel(model=self.store, filter=self.filter)
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._setup_row)
        factory.connect("bind", self._bind_row)
        self.list_view = Gtk.ListView(model=Gtk.NoSelection(model=self.filtered), factory=factory)
        self.list_view.add_css_class("boxed-list")
        scroller = Gtk.ScrolledWindow(vexpand=True)
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_child(self.list_view)
        scroller.add_css_class("card")
        box.append(scroller)

        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.search_games_button = Gtk.Button(label=self.t("cheats.codes.search_games"))
        self.search_games_button.add_css_class("flat")
        self.search_games_button.connect("clicked", lambda _b: self.open_games())
        footer.append(self.search_games_button)
        self.check_button = Gtk.Button(label=self.t("cheats.codes.check"))
        self.check_button.add_css_class("flat")
        self.check_button.connect("clicked", lambda _b: self.check_for_new())
        footer.append(self.check_button)
        box.append(footer)

        source = Gtk.Label(xalign=0.0, wrap=True)
        source.set_markup(
            f'<a href="{SOURCE_URL}">{GLib.markup_escape_text(self.t("cheats.codes.source"))}</a>'
        )
        source.add_css_class("caption")
        self.source_label = source
        box.append(source)
        return box

    def _visible(self, item):
        query = self.search_entry.get_text().strip().casefold()
        if not query:
            return True
        return not item.heading and query in item.search_text

    def _setup_row(self, _factory, list_item):
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        for side in ("top", "bottom", "start", "end"):
            getattr(row, f"set_margin_{side}")(8)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        row.name_label = Gtk.Label(xalign=0.0, wrap=True)
        row.name_label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        texts.append(row.name_label)
        row.codes_label = Gtk.Label(xalign=0.0, ellipsize=Pango.EllipsizeMode.END)
        row.codes_label.add_css_class("caption")
        row.codes_label.add_css_class("dim-label")
        row.codes_label.add_css_class("monospace")
        texts.append(row.codes_label)
        row.append(texts)
        row.note = Gtk.Label(valign=Gtk.Align.CENTER)
        row.note.add_css_class("caption")
        row.note.add_css_class("dim-label")
        row.append(row.note)
        row.button = Gtk.Button(valign=Gtk.Align.CENTER)
        row.button.add_css_class("flat")
        row.button.connect("clicked", lambda _b, r=row: self.add_code(r.item, r))
        row.append(row.button)
        list_item.set_child(row)
        list_item.set_activatable(False)

    def _bind_row(self, _factory, list_item):
        row = list_item.get_child()
        self._show_item(row, list_item.get_item())

    def _show_item(self, row, item):
        row.item = item
        row.name_label.set_label(item.name)
        if item.heading:
            row.name_label.add_css_class("heading")
        else:
            row.name_label.remove_css_class("heading")
        row.codes_label.set_label(item.codes.replace("+", " + "))
        row.codes_label.set_visible(not item.heading)
        row.note.set_visible(not item.heading and not item.fits)
        row.note.set_label(self.t("cheats.codes.too_long"))
        row.button.set_visible(not item.heading and item.fits)
        added = item.key() in self._added_keys()
        row.button.set_icon_name("object-select-symbolic" if added else "list-add-symbolic")
        row.button.set_sensitive(not added)
        row.button.set_tooltip_text(self.t("cheats.codes.added" if added else "cheats.codes.add"))
        row.button.update_property(
            [Gtk.AccessibleProperty.LABEL],
            [f'{self.t("cheats.codes.added" if added else "cheats.codes.add")}: {item.name}'],
        )

    def _added_keys(self):
        return {tuple(cheat["codes"]) for cheat in self.owner.cheats()}

    # ----- loading ----------------------------------------------------------
    def load(self):
        """Find the game's files and show the first; on a worker thread."""
        self.stack.set_visible_child_name("loading")
        self.check_button.set_visible(self.database.stale())
        path = self.rom["path"]
        title = self.rom.get("name")
        picked = self.owner.store.pick(path)
        settings = self.owner.win.config_manager.get_cover_sync_settings()
        priority = settings.get("region_priority") or ()

        def work():
            if not self.database.has_console(self.console):
                return self._dispatch(lambda: self._show_found(False, None, [], None))
            games = self.database.games(self.console)
            if picked in games:
                game = picked
            else:
                found = self.database.match(self.console, path, title, region_priority=priority)
                game = found[0] if found else None
            files = self.database.files(self.console, game) if game else []
            entries = error = None
            if files:
                try:
                    entries = self.database.read(self.console, files[0][0])
                except cheat_database.CheatDatabaseError as exc:
                    error = str(exc)
            self._dispatch(lambda: self._show_found(True, game, files, entries, error))

        self._run_async(work)

    def _file_label(self, stem, device):
        """A file in the "From" list: its device, the game being the row's subtitle."""
        return device or self.t("cheats.codes.raw")

    def _show_found(self, has_console, game, files, entries, error=None):
        if not has_console:
            self.stack.set_visible_child_name("no_console")
            return
        if not files:
            self.stack.set_visible_child_name("none")
            return
        self.game = game
        self.files = files
        self.file_row.set_subtitle(GLib.markup_escape_text(game))
        self._filling = True
        self.file_model.splice(0, self.file_model.get_n_items(), [self._file_label(*f) for f in files])
        self.file_row.set_selected(0)
        self._filling = False
        self._show_entries(entries, error)

    def _show_entries(self, entries, error=None):
        if error is not None:
            self.owner.toast(self.t("cheats.codes.read_failed", error=error))
            entries = []
        self.items = [CodeItem(entry) for entry in entries or ()]
        self.store.splice(0, self.store.get_n_items(), self.items)
        self.stack.set_visible_child_name("codes")

    def _on_file_selected(self):
        if getattr(self, "_filling", False):
            return
        index = self.file_row.get_selected()
        if not 0 <= index < len(self.files):
            return
        stem = self.files[index][0]

        def work():
            try:
                entries, error = self.database.read(self.console, stem), None
            except cheat_database.CheatDatabaseError as exc:
                entries, error = None, str(exc)
            self._dispatch(lambda: self._show_entries(entries, error))

        self._run_async(work)

    # ----- adding -----------------------------------------------------------
    def add_code(self, item, row=None):
        """Add one code to the game's list, switched on; False when it cannot."""
        if item is None or item.heading or not item.fits:
            return False
        current = self.owner.cheats()
        if item.key() in {tuple(cheat["codes"]) for cheat in current}:
            return False
        if len(current) >= cheats.MAX_CHEATS_PER_GAME:
            self.owner.toast(self.t("cheats.codes.full", limit=cheats.MAX_CHEATS_PER_GAME))
            return False
        self.owner.save(current + [cheats.make_cheat(item.name, item.codes, True)])
        if row is not None:
            self._show_item(row, item)
        return True

    # ----- downloading ------------------------------------------------------
    def start_download(self):
        self._cancel = threading.Event()
        cancel = self._cancel
        self.progress.set_fraction(0.0)
        self.progress.set_text(None)
        self.stack.set_visible_child_name("progress")

        def progress(done, total):
            self._dispatch(lambda: self._show_progress(done, total))

        def work():
            try:
                self.database.download(on_progress=progress, cancel_event=cancel)
            except cheat_database.DownloadCancelled:
                return self._dispatch(lambda: self._download_stopped(None))
            except cheat_database.CheatDatabaseError as exc:
                message = str(exc)
                return self._dispatch(lambda: self._download_stopped(message))
            self._dispatch(self.load)

        self._run_async(work)

    def _show_progress(self, done, total):
        megabytes = done / (1024 * 1024)
        if total:
            self.progress.set_fraction(min(1.0, done / total))
            self.progress.set_text(f"{megabytes:.0f} / {total / (1024 * 1024):.0f} MB")
        else:
            self.progress.pulse()
            self.progress.set_text(f"{megabytes:.0f} MB")

    def _download_stopped(self, message):
        """A download that failed (``message``) or was cancelled (None).

        With a copy kept (a "Check for new codes" download), its codes come
        back: they are still good. Without one, the page asks again.
        """
        if self.database.available():
            if message is not None:
                self.owner.toast(self.t("cheats.codes.failed.description", error=message))
            self.load()
        elif message is not None:
            self._show_failed(message)
        else:
            self.stack.set_visible_child_name("download")

    def _show_failed(self, message):
        self.failed_page.set_description(self.t("cheats.codes.failed.description", error=message))
        self.stack.set_visible_child_name("failed")

    def cancel_download(self):
        if self._cancel is not None:
            self._cancel.set()

    def check_for_new(self):
        """Download the database again only when the buildbot has a newer one."""
        self.check_button.set_sensitive(False)

        def work():
            try:
                newer, error = self.database.newer_available(), None
            except cheat_database.CheatDatabaseError as exc:
                newer, error = False, str(exc)
            self._dispatch(lambda: self._checked(newer, error))

        self._run_async(work)

    def _checked(self, newer, error):
        self.check_button.set_sensitive(True)
        if error is not None:
            self.owner.toast(self.t("cheats.codes.check_failed", error=error))
        elif newer:
            self.start_download()
        else:
            self.check_button.set_visible(False)
            self.owner.toast(self.t("cheats.codes.up_to_date"))

    # ----- picking the game -------------------------------------------------
    def open_games(self):
        page = GamePickerPage(self)
        self.owner.nav.push(page)
        return page

    def pick_game(self, game):
        """Remember ``game`` for this ROM and show its codes."""
        self.owner.store.set_pick(self.rom["path"], game)
        self.owner.nav.pop_to_page(self)
        self.load()


class GamePickerPage(Adw.NavigationPage):
    """Every game of the console's folder, searched by title."""

    def __init__(self, codes_page):
        self.codes_page = codes_page
        t = codes_page.t
        super().__init__(title=t("cheats.games.title"), tag="games")
        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(Adw.HeaderBar())
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for side in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{side}")(12)
        self.search_entry = Gtk.SearchEntry(placeholder_text=t("cheats.games.search"))
        self.search_entry.connect("search-changed", lambda _e: self.refresh())
        box.append(self.search_entry)
        self.games = Gtk.StringList()
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._setup_row)
        factory.connect("bind", self._bind_row)
        self.list_view = Gtk.ListView(model=Gtk.NoSelection(model=self.games), factory=factory)
        self.list_view.set_single_click_activate(True)
        self.list_view.connect("activate", lambda _v, position: self.activate(position))
        self.list_view.add_css_class("boxed-list")
        scroller = Gtk.ScrolledWindow(vexpand=True)
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_child(self.list_view)
        scroller.add_css_class("card")
        box.append(scroller)
        toolbar.set_content(box)
        self.set_child(toolbar)
        query = codes_page.rom.get("name") or ""
        self.search_entry.set_text(query)
        self.refresh()

    @staticmethod
    def _setup_row(_factory, list_item):
        label = Gtk.Label(xalign=0.0, wrap=True)
        for side in ("top", "bottom", "start", "end"):
            getattr(label, f"set_margin_{side}")(10)
        list_item.set_child(label)

    @staticmethod
    def _bind_row(_factory, list_item):
        list_item.get_child().set_label(list_item.get_item().get_string())

    def refresh(self):
        page = self.codes_page
        found = page.database.search(page.console, self.search_entry.get_text())
        self.games.splice(0, self.games.get_n_items(), found)

    def activate(self, position):
        if 0 <= position < self.games.get_n_items():
            self.codes_page.pick_game(self.games.get_string(position))
