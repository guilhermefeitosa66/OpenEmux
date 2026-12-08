"""Import from your old setup: the dialog and its Settings group (issue 1173).

Three pages: the setups found (and "Choose a folder…"), a preview that writes
nothing, and the result with "Undo import". The reading, matching and
writing are ``core.setup_import``'s; the preview is built on a worker thread
because it reads every log and may hash ROMs, and written on the main loop,
where the stores live.
"""

import logging
import time
from pathlib import Path
from threading import Thread

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk

from openemux.core import scraper
from openemux.core.paths import display_text
from openemux.core.systems import get_system
from openemux.core.setup_import import plan as import_plan
from openemux.core.setup_import import sources
from openemux.core.setup_import.model import SOURCE_ESDE
from openemux.ui.share_pages import page

logger = logging.getLogger(__name__)

KIND_KEYS = {
    import_plan.KIND_PLAY: "setup_import.kind.play",
    import_plan.KIND_FAVORITES: "setup_import.kind.favorites",
    import_plan.KIND_INFO: "setup_import.kind.info",
    import_plan.KIND_COVERS: "setup_import.kind.covers",
}


def journal_path(config):
    """Where the last import's undo journal is kept: beside play history."""
    return Path(config.get_play_history_file()).parent / import_plan.JOURNAL_FILENAME


def setup_title(t, setup):
    key = "setup_import.source.esde" if setup.kind == SOURCE_ESDE else "setup_import.source.retroarch"
    return t(key)


def run_in_thread(work, done):
    """``done(work())`` on the main loop, ``work`` on a worker thread."""

    def worker():
        try:
            result = work()
        except Exception as exc:  # shown to the user as a toast, not lost
            logger.exception("setup import preview failed")
            result = exc
        GLib.idle_add(done, result, priority=GLib.PRIORITY_DEFAULT)

    thread = Thread(target=worker, daemon=True)
    thread.start()
    return thread


def entry_where(entry):
    """The console an entry belongs to, by the name the library shows."""
    ids = list(entry.consoles) or ([entry.system] if entry.system else [])
    names = [get_system(value)["display_name"] for value in ids if get_system(value)]
    return ", ".join(dict.fromkeys(names)) or entry.system or ", ".join(ids)


def games_text(t, count):
    """"1 game" or "N games"."""
    if count == 1:
        return t("setup_import.preview.games.one")
    return t("setup_import.preview.games", count=count)


def unmatched_report(t, plan):
    """The "not imported" list as text, one game per line."""
    lines = []
    for entry, reason in plan.unmatched:
        lines.append(
            "\t".join(
                (entry.label, entry_where(entry), t(f"setup_import.reason.{reason}"))
            )
        )
    return "\n".join(lines) + "\n"


class SetupImportDialog(Adw.Dialog):
    """Bring over play history, favorites, ratings and covers."""

    def __init__(self, win, setups=None, runner=run_in_thread, on_finished=None):
        super().__init__()
        self.win = win
        self.t = win.t
        self._runner = runner
        self._on_finished = on_finished
        self.plan = None
        self.journal = None
        self.setups = list(sources.find_setups() if setups is None else setups)
        self.setup_rows = []
        self.kind_rows = {}

        self.set_title(self.t("setup_import.title"))
        self.set_content_width(520)
        self.set_content_height(620)
        self.nav = Adw.NavigationView()
        self.toasts = Adw.ToastOverlay(child=self.nav)
        self.set_child(self.toasts)
        self.nav.add(self._build_sources_page())

    def _toast(self, text):
        self.toasts.add_toast(Adw.Toast(title=text))

    # -- page 1: the setups ----------------------------------------------
    def _build_sources_page(self):
        t = self.t
        prefs = Adw.PreferencesPage()
        intro = Adw.PreferencesGroup(description=t("setup_import.sources.description"))
        prefs.add(intro)
        self.sources_group = Adw.PreferencesGroup(title=t("setup_import.sources.found"))
        self.nothing_row = Adw.ActionRow(title=t("setup_import.sources.none"))
        self.sources_group.add(self.nothing_row)
        for setup in self.setups:
            self._add_setup_row(setup)
        # An activatable row, not Adw.ButtonRow: that one is libadwaita 1.6,
        # and the floor is 1.5 (docs/DEVELOPMENT.md).
        choose = Adw.ActionRow(title=t("setup_import.sources.choose"), activatable=True)
        choose.add_prefix(Gtk.Image.new_from_icon_name("folder-open-symbolic"))
        choose.connect("activated", lambda _row: self._choose_folder())
        self.choose_row = choose
        self.sources_group.add(choose)
        prefs.add(self.sources_group)

        self.look_button = Gtk.Button(label=t("setup_import.sources.look"))
        self.look_button.add_css_class("suggested-action")
        self.look_button.add_css_class("pill")
        self.look_button.set_halign(Gtk.Align.CENTER)
        self.look_button.connect("clicked", lambda _b: self.start_preview())
        bar = Gtk.Box(margin_top=12, margin_bottom=12, halign=Gtk.Align.CENTER)
        bar.append(self.look_button)
        self._sync_sources()
        return page(t("setup_import.title"), prefs, "sources", bottom=bar)

    def _add_setup_row(self, setup):
        row = Adw.SwitchRow(
            title=setup_title(self.t, setup), subtitle=display_text(setup.root), active=True
        )
        row.setup = setup
        row.connect("notify::active", lambda *_a: self._sync_sources())
        self.sources_group.add(row)
        self.setup_rows.append(row)
        return row

    def _sync_sources(self):
        self.nothing_row.set_visible(not self.setup_rows)
        self.look_button.set_sensitive(bool(self.chosen_setups()))

    def chosen_setups(self):
        return [row.setup for row in self.setup_rows if row.get_active()]

    def _choose_folder(self):
        dialog = Gtk.FileDialog()
        dialog.set_title(self.t("setup_import.sources.choose"))
        dialog.set_modal(True)
        dialog.select_folder(self.win, None, self._on_folder_chosen)

    def _on_folder_chosen(self, dialog, result):
        try:
            chosen = dialog.select_folder_finish(result)
        except GLib.Error:
            return
        path = chosen.get_path() if chosen is not None else None
        if path:
            self.add_folder(path)

    def add_folder(self, path):
        """Add the setup in ``path``; a toast when there is none."""
        setup = sources.setup_from_folder(path)
        if setup is None:
            self._toast(self.t("setup_import.sources.not_a_setup"))
            return None
        known = {str(row.setup.root) for row in self.setup_rows}
        if str(setup.root) in known:
            return None
        row = self._add_setup_row(setup)
        self.sources_group.remove(self.choose_row)
        self.sources_group.add(self.choose_row)
        self._sync_sources()
        return row

    # -- page 2: the preview ----------------------------------------------
    def start_preview(self):
        chosen = self.chosen_setups()
        if not chosen:
            return
        self.look_button.set_sensitive(False)
        self.nav.push(self._build_working_page())
        win = self.win
        roms = Path(win.config_manager.get_roms_path())
        favorites = set(win.playlist_manager.list_favorite_paths())
        games = import_plan.library_games(win.playlist_manager)

        def work():
            entries = import_plan.collect_entries(chosen)
            return import_plan.build_plan(
                entries, games, roms, win.play_history, win.game_metadata, favorites,
                self._has_cover,
            )

        self._runner(work, self._on_plan)

    def _has_cover(self, game):
        roms = Path(self.win.config_manager.get_roms_path())
        return scraper.find_local_art(roms, game["console"], game["name"]) is not None

    def _build_working_page(self):
        status = Adw.StatusPage(title=self.t("setup_import.working"))
        status.set_child(Gtk.Spinner(spinning=True, halign=Gtk.Align.CENTER))
        return page(self.t("setup_import.preview.title"), status, "working")

    def _on_plan(self, result):
        self.look_button.set_sensitive(True)
        if isinstance(result, Exception):
            self.nav.pop()
            self._toast(self.t("setup_import.failed", error=str(result)))
            return False
        self.plan = result
        self.nav.replace([self.nav.find_page("sources"), self._build_preview_page(result)])
        return False

    def _build_preview_page(self, plan):
        t = self.t
        prefs = Adw.PreferencesPage()
        summary = Adw.PreferencesGroup(
            title=t("setup_import.preview.summary", found=plan.found, matched=plan.matched),
            description=t("setup_import.preview.nothing_written"),
        )
        prefs.add(summary)
        kinds = Adw.PreferencesGroup(title=t("setup_import.preview.kinds"))
        self.kind_rows = {}
        for kind in import_plan.KINDS:
            count = plan.count(kind)
            row = Adw.SwitchRow(
                title=t(KIND_KEYS[kind]),
                subtitle=games_text(t, count),
                active=kind in import_plan.DEFAULT_KINDS and count > 0,
            )
            row.set_sensitive(count > 0)
            row.connect("notify::active", lambda *_a: self._sync_import_button())
            kinds.add(row)
            self.kind_rows[kind] = row
        prefs.add(kinds)
        if plan.unmatched:
            group = Adw.PreferencesGroup()
            row = Adw.ActionRow(
                title=t("setup_import.preview.unmatched", count=len(plan.unmatched)),
                subtitle=t("setup_import.preview.unmatched.subtitle"),
            )
            row.set_activatable(True)
            row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
            row.connect("activated", lambda _r: self.nav.push(self._build_unmatched_page(plan)))
            self.unmatched_row = row
            group.add(row)
            prefs.add(group)
        self.import_button = Gtk.Button(label=t("setup_import.preview.import"))
        self.import_button.add_css_class("suggested-action")
        self.import_button.add_css_class("pill")
        self.import_button.connect("clicked", lambda _b: self.apply())
        bar = Gtk.Box(margin_top=12, margin_bottom=12, halign=Gtk.Align.CENTER)
        bar.append(self.import_button)
        self._sync_import_button()
        return page(t("setup_import.preview.title"), prefs, "preview", bottom=bar)

    def selected_kinds(self):
        return [kind for kind, row in self.kind_rows.items() if row.get_active()]

    def _sync_import_button(self):
        self.import_button.set_sensitive(
            self.plan is not None and self.plan.has_changes(self.selected_kinds())
        )

    def _build_unmatched_page(self, plan):
        t = self.t
        prefs = Adw.PreferencesPage()
        group = Adw.PreferencesGroup(description=t("setup_import.unmatched.description"))
        save = Gtk.Button(label=t("setup_import.unmatched.save"))
        save.add_css_class("flat")
        save.connect("clicked", lambda _b: self._choose_report_file())
        group.set_header_suffix(save)
        for entry, reason in plan.unmatched:
            where = entry_where(entry)
            subtitle = t(f"setup_import.reason.{reason}")
            row = Adw.ActionRow(
                title=display_text(entry.label),
                subtitle=f"{display_text(where)} · {subtitle}" if where else subtitle,
            )
            row.set_title_lines(1)
            row.set_use_markup(False)
            group.add(row)
        prefs.add(group)
        return page(t("setup_import.unmatched.title"), prefs, "unmatched")

    def _choose_report_file(self):
        dialog = Gtk.FileDialog()
        dialog.set_title(self.t("setup_import.unmatched.save"))
        dialog.set_initial_name("openemux-not-imported.txt")
        dialog.save(self.win, None, self._on_report_file)

    def _on_report_file(self, dialog, result):
        try:
            chosen = dialog.save_finish(result)
        except GLib.Error:
            return
        if chosen is not None and chosen.get_path():
            self.save_report(chosen.get_path())

    def save_report(self, path):
        try:
            Path(path).write_text(unmatched_report(self.t, self.plan), encoding="utf-8")
        except OSError as exc:
            self._toast(self.t("setup_import.unmatched.save_failed", error=str(exc)))
            return False
        self._toast(self.t("setup_import.unmatched.saved"))
        return True

    # -- page 3: the result -------------------------------------------------
    def apply(self):
        if self.plan is None:
            return None
        win = self.win
        self.journal = import_plan.apply_plan(
            self.plan,
            self.selected_kinds(),
            win.play_history,
            win.game_metadata,
            win.playlist_manager,
            Path(win.config_manager.get_roms_path()),
            has_cover=self._has_cover,
        )
        import_plan.save_journal(journal_path(win.config_manager), self.journal)
        win.refresh_library()
        refresh_covers(win, self.journal["covers"])
        self.nav.replace([self._build_result_page(self.journal)])
        if self._on_finished is not None:
            self._on_finished()
        return self.journal

    def _build_result_page(self, journal):
        t = self.t
        prefs = Adw.PreferencesPage()
        group = Adw.PreferencesGroup(title=t("setup_import.result.heading"))
        for kind, count in import_plan.journal_counts(journal).items():
            row = Adw.ActionRow(
                title=t(KIND_KEYS[kind]), subtitle=games_text(t, count)
            )
            group.add(row)
        prefs.add(group)
        self.undo_button = Gtk.Button(label=t("setup_import.result.undo"))
        self.undo_button.add_css_class("pill")
        self.undo_button.connect("clicked", lambda _b: self.undo())
        done = Gtk.Button(label=t("setup_import.result.done"))
        done.add_css_class("suggested-action")
        done.add_css_class("pill")
        done.connect("clicked", lambda _b: self.close())
        bar = Gtk.Box(spacing=12, margin_top=12, margin_bottom=12, halign=Gtk.Align.CENTER)
        bar.append(self.undo_button)
        bar.append(done)
        return page(t("setup_import.result.title"), prefs, "result", bottom=bar)

    def undo(self):
        if self.journal is None:
            return
        # The journal in memory too: when its file could not be saved, the
        # undo still has what the import wrote.
        undo_last_import(self.win, fallback=self.journal)
        self.journal = None
        self.undo_button.set_sensitive(False)
        self._toast(self.t("setup_import.result.undone"))
        if self._on_finished is not None:
            self._on_finished()


def undo_last_import(win, fallback=None):
    """Undo the import the journal beside play history describes, or
    ``fallback`` when that file is missing."""
    path = journal_path(win.config_manager)
    journal = import_plan.load_journal(path) or fallback
    if journal is None:
        return False
    import_plan.undo(journal, win.play_history, win.game_metadata, win.playlist_manager)
    import_plan.clear_journal(path)
    win.refresh_library()
    refresh_covers(win, journal.get("covers") or [])
    return True


def refresh_covers(win, covers):
    """Show on their cards the covers an import copied, or its undo removed.

    A card keeps the art it resolved, so a library refresh alone leaves the
    placeholder up. A cover is named after its game.
    """
    names = {Path(cover).stem for cover in covers}
    if not names:
        return
    for game in import_plan.library_games(win.playlist_manager):
        if game.get("name") in names:
            win.refresh_rom_artwork(game)


class SetupImportGroup(Adw.PreferencesGroup):
    """Settings → Library: "Import from another app", and its undo."""

    def __init__(self, win, toast):
        super().__init__(title=win.t("setup_import.group"))
        self.win = win
        self.t = win.t
        self._toast = toast
        self.import_row = Adw.ActionRow(
            title=self.t("setup_import.row.title"), subtitle=self.t("setup_import.row.subtitle")
        )
        self.import_row.add_prefix(Gtk.Image.new_from_icon_name("folder-download-symbolic"))
        button = Gtk.Button(label=self.t("setup_import.row.button"), valign=Gtk.Align.CENTER)
        button.add_css_class("flat")
        button.connect("clicked", lambda _b: self.open_dialog())
        self.import_row.add_suffix(button)
        self.import_row.set_activatable_widget(button)
        self.add(self.import_row)
        self.undo_row = Adw.ActionRow(title=self.t("setup_import.row.undo.title"))
        undo = Gtk.Button(label=self.t("setup_import.row.undo.button"), valign=Gtk.Align.CENTER)
        undo.add_css_class("flat")
        undo.connect("clicked", lambda _b: self.undo())
        self.undo_row.add_suffix(undo)
        self.add(self.undo_row)
        self.refresh()

    def refresh(self):
        journal = import_plan.load_journal(journal_path(self.win.config_manager))
        self.undo_row.set_visible(journal is not None)
        if journal is not None:
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(float(journal.get("at") or 0)))
            self.undo_row.set_subtitle(self.t("setup_import.row.undo.subtitle", when=when))

    def open_dialog(self, setups=None):
        dialog = SetupImportDialog(self.win, setups=setups, on_finished=self.refresh)
        dialog.present(self.get_root() or self.win)
        return dialog

    def undo(self):
        if undo_last_import(self.win):
            self._toast(self.t("setup_import.result.undone"))
        self.refresh()
