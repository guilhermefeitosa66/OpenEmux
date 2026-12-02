"""The library's side of game metadata (issues 1023 and 1024).

One owner for what the window does with metadata, so ``window.py`` only
delegates: the store, the Table's columns and their header, sorting by a
column, the dialog, and the ScreenScraper lookup in the task banner.
"""

import logging
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk, Pango

from openemux.core import bulk_metadata, metadata_lookup
from openemux.core.game_metadata import TABLE_FIELDS, MetadataStore
from openemux.core.library_view import (
    ACHIEVEMENTS_COLUMN,
    SORT_NAME_ASC,
    SORT_NAME_DESC,
    VIEW_MODE_LIST,
    metadata_sort_order,
    normalize_view_mode,
    parse_metadata_sort,
)

logger = logging.getLogger(__name__)

#: The banner task kind of a lookup.
TASK_KIND = "metadata"

#: How long the toast with "Undo" after a bulk edit stays up, in seconds.
UNDO_TIMEOUT = 10

#: What to tell the user when a lookup cannot run, by reason.
UNAVAILABLE_KEYS = {
    metadata_lookup.UNAVAILABLE_OFF: "metadata.lookup.off",
    metadata_lookup.UNAVAILABLE_NO_ACCOUNT: "metadata.lookup.no_account",
}


def _column_action_name(field):
    return f"table-column-{field.replace('_', '-')}"


class LibraryMetadata:
    def __init__(self, win, thread_runner=None):
        self.win = win
        self.store = MetadataStore(win.config_manager.get_game_metadata_file())
        #: ``thread_runner(target)`` starts the lookup; tests run it inline.
        self._start_thread = thread_runner or (
            lambda target: threading.Thread(target=target, daemon=True).start()
        )
        self._lookup_cancel = None
        #: The paths the library held before a scan; None until remembered.
        self._known = None
        # Games added from now on are looked up on their own (issue 1024).
        self.lookup_since = win.config_manager.ensure_metadata_lookup_since()

    @property
    def t(self):
        return self.win.t

    # ----- the Table's columns --------------------------------------------
    def columns_for(self, display_settings):
        """The metadata columns a page shows: the user's, in Table view only."""
        if normalize_view_mode(display_settings.get("view_mode")) != VIEW_MODE_LIST:
            return []
        columns = self.win.config_manager.get_table_columns()
        if not self._achievements_on():
            columns = [c for c in columns if c != ACHIEVEMENTS_COLUMN]
        return columns

    def _achievements_on(self):
        """Whether the achievements column may show (issue 1026)."""
        achievements = getattr(self.win, "achievements", None)
        return bool(achievements is not None and achievements.enabled())

    def register_actions(self):
        """One stateful action per column, for the "Columns" submenu's checks,
        and the lookup of the page in view."""
        shown = set(self.win.config_manager.get_table_columns())
        for field in TABLE_FIELDS + (ACHIEVEMENTS_COLUMN,):
            action = Gio.SimpleAction.new_stateful(
                _column_action_name(field), None, GLib.Variant("b", field in shown)
            )
            action.connect("activate", lambda a, _p, f=field: self.toggle_column(f, a))
            self.win.add_action(action)
        lookup = Gio.SimpleAction.new("lookup-metadata", None)
        lookup.connect("activate", lambda *_: self.lookup_scope())
        self.win.add_action(lookup)

    def columns_menu(self):
        menu = Gio.Menu()
        for field in TABLE_FIELDS:
            menu.append(self.t(f"metadata.field.{field}"), f"win.{_column_action_name(field)}")
        if self._achievements_on():
            menu.append(
                self.t(f"metadata.field.{ACHIEVEMENTS_COLUMN}"),
                f"win.{_column_action_name(ACHIEVEMENTS_COLUMN)}",
            )
        return menu

    def toggle_column(self, field, action=None):
        columns = self.win.config_manager.get_table_columns()
        shown = field not in columns
        columns = columns + [field] if shown else [c for c in columns if c != field]
        self.win.config_manager.set_table_columns(columns)
        if action is not None:
            action.set_state(GLib.Variant("b", shown))
        self.win._reload_current_page()

    def fill_header(self, box, columns, sort_order, size_groups=None):
        """The Table's header cells: Title, then one button per column.

        ``box`` is emptied first. A column's button is exactly as wide as its
        cells in the rows (the same characters, no padding: style.css), so
        header and rows line up; ``size_groups`` (``{field: Gtk.SizeGroup}``)
        ties each button to its column's cells, whatever their fonts.
        """
        child = box.get_first_child()
        while child is not None:
            box.remove(child)
            child = box.get_first_child()
        column = parse_metadata_sort(sort_order)
        title_arrow = None
        if sort_order in (SORT_NAME_ASC, SORT_NAME_DESC):
            title_arrow = sort_order == SORT_NAME_DESC
        title = self._header_button(self.t("metadata.field.title"), title_arrow, None)
        title.set_hexpand(True)
        box.append(title)
        for field in columns:
            arrow = column[1] if column and column[0] == field else None
            button = self._header_button(self.t(f"metadata.field.{field}"), arrow, field)
            if size_groups and field in size_groups:
                size_groups[field].add_widget(button)
            box.append(button)
        return box

    def _header_button(self, text, descending, field):
        label = Gtk.Label(label=text)
        label.set_xalign(0.0)
        label.set_ellipsize(Pango.EllipsizeMode.END)
        # The width comes from the column's size group (the cells set it in
        # characters); the arrow follows the text of the sorted column.
        content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        content.set_halign(Gtk.Align.START)
        content.append(label)
        arrow = None
        if descending is not None:
            arrow = Gtk.Image.new_from_icon_name(
                "go-down-symbolic" if descending else "go-up-symbolic"
            )
            content.append(arrow)
        button = Gtk.Button()
        button.set_child(content)
        button.add_css_class("flat")
        button.add_css_class("table-header")
        button.set_tooltip_text(self.t("metadata.sort_by", column=text))
        button.connect("clicked", lambda _b: self.sort_by(field))
        button.label = label
        button.arrow = arrow
        return button

    def sort_by(self, field):
        """A header click: by that column (Title for None), flipping on repeat."""
        current = self.win._sort_order
        if field is None:
            order = SORT_NAME_DESC if current == SORT_NAME_ASC else SORT_NAME_ASC
        else:
            column = parse_metadata_sort(current)
            descending = bool(column and column[0] == field and not column[1])
            order = metadata_sort_order(field, descending)
        action = self.win.lookup_action("sort-order")
        if action is not None:
            action.set_state(GLib.Variant("s", order))
        self.win._apply_sort_order(order)
        return order

    def sort_label(self, order):
        """How a sort order reads in a toast."""
        column = parse_metadata_sort(order)
        if column is None:
            return self.t(f"sort_order.{order}")
        return self.t(f"metadata.field.{column[0]}")

    # ----- editing ----------------------------------------------------------
    def open_dialog(self, rom):
        from openemux.ui.metadata_dialog import MetadataDialog

        dialog = MetadataDialog(self.win, rom)
        dialog.present(self.win)
        return dialog

    def open_bulk_dialog(self, roms):
        from openemux.ui.bulk_metadata_dialog import BulkMetadataDialog

        dialog = BulkMetadataDialog(self.win, roms)
        dialog.present(self.win)
        return dialog

    def edit_games(self, roms):
        """Edit Metadata on a selection: one game gets its own dialog, more
        the bulk editor (issue 1029)."""
        roms = list(roms)
        if not roms:
            return None
        if len(roms) == 1:
            return self.open_dialog(roms[0])
        return self.open_bulk_dialog(roms)

    def apply_bulk(self, edit):
        """Write a bulk edit, refresh what shows it and offer to undo it."""
        snapshot = edit.apply()
        logger.info("bulk metadata applied: games=%d", len(snapshot))
        if not snapshot:
            # Every game went (renamed or deleted) while the editor was open.
            self.win._toast(self.t("toast.bulk_metadata.none"), timeout=5)
            return snapshot
        self.refresh_paths(snapshot)
        toast = Adw.Toast(title=self.t("toast.bulk_metadata.applied", count=len(snapshot)))
        toast.set_timeout(UNDO_TIMEOUT)
        toast.set_button_label(self.t("toast.bulk_metadata.undo"))
        toast.connect("button-clicked", lambda _t: self.undo_bulk(snapshot))
        self.win.toast_overlay.add_toast(toast)
        return snapshot

    def undo_bulk(self, snapshot):
        """Put the games of a bulk edit back as they were before it."""
        restored = bulk_metadata.undo(self.store, snapshot)
        logger.info("bulk metadata undone: games=%d", len(restored))
        self.refresh_paths(restored)
        self.win._toast(self.t("toast.bulk_metadata.undone"), timeout=4)
        return restored

    def refresh_rom(self, rom):
        """A game's metadata changed: its search text and Table cells follow."""
        self.refresh_paths([str(rom.get("path", ""))])

    def refresh_paths(self, paths):
        """Games whose metadata changed: their search text and Table cells
        follow, and a page sorted by a metadata column is sorted again."""
        grids = list(self.win.pages.grids())
        for path in paths:
            text = self.store.search_text(path)
            for grid in grids:
                grid.refresh_rom_metadata(str(path), text)
        if parse_metadata_sort(self.win._sort_order):
            self.win._reload_current_page()

    # ----- path changes -----------------------------------------------------
    def repath(self, old_path, new_path):
        self.store.repath(old_path, new_path)
        if self._known is not None:
            self._known.add(str(new_path))

    def forget(self, rom_path):
        self.store.forget(rom_path)

    # ----- the lookup -------------------------------------------------------
    def _settings(self):
        return self.win.config_manager.get_cover_sync_settings()

    @property
    def running(self):
        return self._lookup_cancel is not None

    def lookup_scope(self):
        """"Look up game info": every game of the page in view."""
        reason = metadata_lookup.unavailable_reason(self._settings())
        if reason is not None:
            self.win._toast(self.t(UNAVAILABLE_KEYS[reason]), timeout=6)
            return False
        roms = self.win.scope_roms()
        if not roms:
            return False
        if self.running:
            self.win._toast(self.t("toast.metadata.busy"), timeout=4)
            return False
        return self.start_lookup(roms)

    def remember_library(self, roms):
        """The games the library holds now, before a scan adds any."""
        self._known = {str(rom["path"]) for rom in roms}

    def lookup_new_games(self, roms):
        """After a scan: the games it found that the library did not hold."""
        known = self._known
        self._known = {str(rom["path"]) for rom in roms}
        if known is None or not metadata_lookup.lookup_available(self._settings()):
            # Nothing remembered from before the scan: no way to tell which
            # games are new, so none are looked up on their own.
            return False
        pending = metadata_lookup.pending_automatic(roms, self.store, self.lookup_since, known)
        if not pending:
            return False
        return self.start_lookup(pending, automatic=True)

    def start_lookup(self, roms, automatic=False):
        if self.running:
            return False
        cancel = threading.Event()
        self._lookup_cancel = cancel
        tasks = self.win.tasks
        task_id = tasks.begin(TASK_KIND, self.t("status.metadata.progress"), on_cancel=cancel.set)
        settings = self._settings()
        roms = list(roms)
        logger.info("metadata lookup start: games=%d automatic=%s", len(roms), automatic)

        def progress(done, total):
            GLib.idle_add(tasks.update, task_id, done, total, self.t("status.metadata.progress"))

        def worker():
            try:
                summary = metadata_lookup.run_lookup(
                    roms, self.store, settings, should_cancel=cancel.is_set, progress=progress
                )
            except Exception:  # noqa: BLE001 - the banner must always finish
                logger.exception("metadata lookup failed")
                summary = {"done": 0, "total": len(roms), "found": 0, "filled": 0,
                           "cancelled": False, "problem": None}
            GLib.idle_add(self._on_lookup_done, task_id, summary, automatic, roms)

        self._start_thread(worker)
        return True

    def _on_lookup_done(self, task_id, summary, automatic, roms):
        self._lookup_cancel = None
        self.win.tasks.finish(task_id)
        self.refresh_paths([rom["path"] for rom in roms])
        if not automatic or summary.get("filled"):
            key = "toast.metadata.cancelled" if summary.get("cancelled") else "toast.metadata.done"
            self.win._toast(
                self.t(key, filled=summary.get("filled", 0), total=summary.get("total", 0)),
                timeout=5,
            )
        if not summary.get("cancelled"):
            self.win._toast_screenscraper_problem(summary.get("problem"))
        return False
