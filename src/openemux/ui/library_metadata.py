"""The library's side of game metadata (issues 1023 and 1024).

One owner for what the window does with metadata, so ``window.py`` only
delegates: the store, the Table's columns and their header, sorting by a
column, the dialog, and the lookup (ScreenScraper and the offline database,
issue 1217) in the task banner.
"""

import logging
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Graphene", "1.0")
from gi.repository import Adw, Gio, GLib, Graphene, Gtk, Pango

from openemux.core import bulk_metadata, bulk_settings, metadata_lookup, metadata_sources, play_status
from openemux.core.game_metadata import (
    LOOKUP_BY_NAME,
    LOOKUP_ERROR,
    LOOKUP_FOUND,
    LOOKUP_NOT_FOUND,
    TABLE_FIELDS,
    MetadataStore,
)
from openemux.core.library_view import (
    ACHIEVEMENTS_COLUMN,
    DUMP_COLUMN,
    SORT_HIGHEST_RATED,
    SORT_NAME_ASC,
    SORT_NAME_DESC,
    SORT_STATUS,
    TABLE_ART_CARTRIDGE,
    TABLE_ART_COVER,
    TABLE_ART_NONE,
    TABLE_COLUMN_CHARS,
    TABLE_TITLE_COLUMN,
    TABLE_TITLE_FLOOR_CHARS,
    TABLE_TITLE_MIN_CHARS,
    VIEW_MODE_LIST,
    metadata_sort_order,
    normalize_view_mode,
    parse_metadata_sort,
)

from openemux.ui.card_layout import ColumnWidths, TableCell
from openemux.ui.rom_card import TITLE_GROUP

logger = logging.getLogger(__name__)

#: The banner task kind of a lookup.
TASK_KIND = "metadata"

#: How long the toast with "Undo" after a bulk edit stays up, in seconds.
UNDO_TIMEOUT = 10

#: What to tell the user when a lookup cannot run, by reason.
UNAVAILABLE_KEYS = {
    metadata_lookup.UNAVAILABLE_OFF: "metadata.lookup.off",
    metadata_lookup.UNAVAILABLE_NO_ACCOUNT: "metadata.lookup.no_account",
    metadata_lookup.UNAVAILABLE_NO_DATA: "metadata.lookup.no_data",
    metadata_lookup.UNAVAILABLE_SIGNED_OUT: "metadata.lookup.signed_out",
}

#: Where Settings opens to fix each reason (``preferences.PLACES``): the
#: game info sources' switches, or the account.
UNAVAILABLE_PLACES = {
    metadata_lookup.UNAVAILABLE_OFF: "game_info",
    metadata_lookup.UNAVAILABLE_NO_ACCOUNT: "screenscraper",
    metadata_lookup.UNAVAILABLE_NO_DATA: "game_info",
    metadata_lookup.UNAVAILABLE_SIGNED_OUT: "achievements",
}


#: The Title group's line for one source's last lookup, by its status (and,
#: when found, how it matched).
_OUTCOME_KEYS = {
    LOOKUP_NOT_FOUND: "metadata.lookup.source.not_found",
    LOOKUP_ERROR: "metadata.lookup.source.error",
}


def lookup_outcome(t, records, settings):
    """What the last lookup of a game found, source by source, in the order
    of Settings (issue 1217): "ScreenScraper: found by checksum. Offline
    database (libretro): not found." "" for a game never looked up."""
    # Only the sources on now: an old answer from one turned off since would
    # read as if it had just been asked.
    parts = []
    for source_id in metadata_sources.enabled_ids(settings):
        record = (records or {}).get(source_id)
        if not record:
            continue
        status = record.get("status")
        if status == LOOKUP_FOUND:
            key = "metadata.lookup.source.by_name" if record.get("by") == LOOKUP_BY_NAME else "metadata.lookup.source.found"
        else:
            key = _OUTCOME_KEYS.get(status, "metadata.lookup.source.error")
        parts.append(t(key, source=t(f"metadata.source.{source_id}")))
    return " ".join(parts)


def lookup_summary(t, summary):
    """The toast at the end of a lookup: how many games got info, and how
    many of those from the offline database alone (issue 1217)."""
    filled, total = summary.get("filled", 0), summary.get("total", 0)
    if summary.get("cancelled"):
        return t("toast.metadata.cancelled", filled=filled, total=total)
    if summary.get("offline"):
        return t("toast.metadata.done_offline", filled=filled, total=total, offline=summary["offline"])
    return t("toast.metadata.done", filled=filled, total=total)


def open_unavailable_place(win, reason):
    """Open Settings where ``reason`` is fixed; the desktop dialog, or None."""
    return win._open_preferences(place=UNAVAILABLE_PLACES[reason])

#: The chooser's list of columns scrolls past this height, in pixels.
CHOOSER_MAX_HEIGHT = 360


def _window_x(widget, x):
    """``x`` in ``widget``'s coordinates, in its window's."""
    root = widget.get_root()
    if root is None:
        return x
    # A widget always has a point in its own root.
    _ok, point = widget.compute_point(root, Graphene.Point().init(x, 0))
    return point.x


def _drag_x(gesture, widget, dx):
    """Where a drag on ``widget`` is now, in the window's coordinates."""
    _ok, start_x, _start_y = gesture.get_start_point()
    return _window_x(widget, start_x + dx)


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
        #: The widths the user dragged the Table's columns to (issue 1039),
        #: shared by every page's header and rows; saved when a drag ends.
        self.widths = ColumnWidths(
            win.config_manager.get_table_widths(), on_saved=win.config_manager.set_table_width
        )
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
        if not self._dump_check_on():
            columns = [c for c in columns if c != DUMP_COLUMN]
        return columns

    def _achievements_on(self):
        """Whether the achievements column may show (issue 1026)."""
        achievements = getattr(self.win, "achievements", None)
        return bool(achievements is not None and achievements.enabled())

    def _dump_check_on(self):
        """Whether the Dump column may show: there is a dump list (issue 1211)."""
        identity = getattr(self.win, "identity", None)
        return bool(identity is not None and identity.available())

    def register_actions(self):
        """The lookup of the page in view."""
        lookup = Gio.SimpleAction.new("lookup-metadata", None)
        lookup.connect("activate", lambda *_: self.lookup_scope())
        self.win.add_action(lookup)

    def column_choices(self):
        """The columns the chooser offers, in the Table's order."""
        choices = list(TABLE_FIELDS)
        if self._achievements_on():
            choices.append(ACHIEVEMENTS_COLUMN)
        if self._dump_check_on():
            choices.append(DUMP_COLUMN)
        return choices

    def build_column_chooser(self):
        """The "Columns" page of the view menu (issue 1039).

        A custom item of the popover menu: check buttons inside it do not
        close the menu, so the user ticks as many columns as they want and
        each one applies at once. The list follows the row, left to right:
        Cover and Cartridge (the art column; turning one on turns the other
        off, both off hides the art), Title -- always shown, so checked and
        insensitive -- and the metadata columns.
        """
        art = self.win.config_manager.get_table_art()
        rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        rows.add_css_class("table-chooser")
        self.art_checks = {}
        for mode in (TABLE_ART_COVER, TABLE_ART_CARTRIDGE):
            check = Gtk.CheckButton(label=self.t(f"table.art.{mode}"))
            check.set_active(mode == art)
            check.connect("toggled", lambda c, m=mode: self._on_art_toggled(m, c.get_active()))
            rows.append(check)
            self.art_checks[mode] = check
        title = Gtk.CheckButton(label=self.t("metadata.field.title"))
        title.set_active(True)
        title.set_sensitive(False)
        rows.append(title)
        self.title_check = title
        shown = set(self.win.config_manager.get_table_columns())
        self.column_checks = {}
        for field in self.column_choices():
            check = Gtk.CheckButton(label=self.t(f"metadata.field.{field}"))
            check.set_active(field in shown)
            check.connect("toggled", lambda c, f=field: self.set_column(f, c.get_active()))
            rows.append(check)
            self.column_checks[field] = check
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_propagate_natural_height(True)
        scroll.set_max_content_height(CHOOSER_MAX_HEIGHT)
        scroll.set_child(rows)
        return scroll

    def _on_art_toggled(self, mode, active):
        """Cover or Cartridge ticked or unticked in the chooser.

        On, it takes the art column and the other one goes off; off, the art
        is hidden.
        """
        if active:
            # Saved first, so the other one going off finds it no longer
            # holds the art and leaves it alone: one reload, not two.
            art = self.set_art(mode)
            other = TABLE_ART_CARTRIDGE if mode == TABLE_ART_COVER else TABLE_ART_COVER
            self.art_checks[other].set_active(False)
            return art
        if self.win.config_manager.get_table_art() == mode:
            return self.set_art(TABLE_ART_NONE)
        return self.win.config_manager.get_table_art()

    def set_column(self, field, shown):
        """Show or hide one column, at once; the chooser stays open."""
        columns = self.win.config_manager.get_table_columns()
        if (field in columns) == shown:
            return columns
        columns = columns + [field] if shown else [c for c in columns if c != field]
        self.win.config_manager.set_table_columns(columns)
        self.win._reload_current_page()
        return self.win.config_manager.get_table_columns()

    def toggle_column(self, field):
        return self.set_column(field, field not in self.win.config_manager.get_table_columns())

    def set_art(self, art):
        """What the art column shows: cover, cartridge or none."""
        self.win.config_manager.set_table_art(art)
        self.win._reload_current_page()
        return self.win.config_manager.get_table_art()

    def art_for(self, display_settings):
        """The art column of a page in Table view (None outside it)."""
        if normalize_view_mode(display_settings.get("view_mode")) != VIEW_MODE_LIST:
            return None
        return self.win.config_manager.get_table_art()

    def fill_header(self, box, columns, sort_order, size_groups=None, title_chars=TABLE_TITLE_FLOOR_CHARS):
        """The Table's header cells: Title, then one button per column.

        Each cell is as wide as its column's cells in the rows (issue 1039):
        Title ``title_chars`` characters, a column its own characters, or the
        width the user dragged it to -- and it ends in the handle that drags
        it. The room left over stays after the last column. ``size_groups``
        (``{field: Gtk.SizeGroup}``, the title's under ``TITLE_GROUP``) ties
        each cell to its column's cells in the rows, whatever their fonts.

        ``box`` is emptied first.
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
        cell = self._header_cell(
            title, TABLE_TITLE_COLUMN, TABLE_TITLE_MIN_CHARS, title_chars, shrink=True, expand=not columns
        )
        if size_groups and TITLE_GROUP in size_groups:
            size_groups[TITLE_GROUP].add_widget(cell)
        box.append(cell)
        for field in columns:
            arrow = column[1] if column and column[0] == field else None
            button = self._header_button(self.t(f"metadata.field.{field}"), arrow, field)
            chars = TABLE_COLUMN_CHARS[field]
            cell = self._header_cell(button, field, chars, chars)
            if size_groups and field in size_groups:
                size_groups[field].add_widget(cell)
            box.append(cell)
        if columns:
            # No divider after the last column (issue 1543): its edge is still
            # dragged, so the handle stays and only lights up on hover.
            cell.handle.add_css_class("table-last-handle")
        return box

    def _header_cell(self, button, column, min_chars, natural_chars, shrink=False, expand=False):
        """A header button in its column's cell, the resize handle at its end."""
        content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        button.set_hexpand(True)
        content.append(button)
        handle = Gtk.Box()
        # A Title that takes the whole row (no column after it) has no width
        # of its own to drag: its allocation would be saved as one.
        handle.set_visible(not expand)
        handle.add_css_class("table-resize-handle")
        handle.set_cursor_from_name("col-resize")
        handle.set_tooltip_text(self.t("table.resize"))
        content.append(handle)
        cell = TableCell(
            content, column, min_chars, natural_chars, widths=self.widths, shrink=shrink, expand=expand
        )
        cell.button = button
        cell.handle = handle
        # The handle moves with the edge it drags, so the gesture's offset
        # (in the handle's own coordinates) is turned into the window's.
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", lambda _g, x, _y: self.begin_resize(cell, _window_x(handle, x)))
        drag.connect("drag-update", lambda g, dx, _dy: self.resize(cell, _drag_x(g, handle, dx)))
        drag.connect(
            "drag-end", lambda g, dx, _dy: self.resize(cell, _drag_x(g, handle, dx), save=True)
        )
        handle.add_controller(drag)
        click = Gtk.GestureClick()
        click.connect("pressed", lambda _g, presses, _x, _y: presses == 2 and self.reset_width(cell))
        handle.add_controller(click)
        return cell

    # ----- resizing a column (issue 1039) ---------------------------------
    def begin_resize(self, cell, x=0.0):
        """A drag on a column's edge starts from the width it is drawn at.

        ``x`` is where the pointer is, in the window's coordinates.
        """
        cell.drag_start = (cell.get_width() or cell.widths()[1], x)
        cell.drag_moved = False

    def resize(self, cell, x, save=False):
        """Header and cells of the column follow the drag; its end saves it.

        ``x`` is the pointer, in the window's coordinates. A press that never
        moved (the second click of a double-click) leaves the width alone, or
        it would undo the reset it is part of; a drag that comes back to where
        it started is still a drag, and ends at the width it started from.
        """
        start = getattr(cell, "drag_start", None)
        if start is None:
            return None
        if x == start[1] and not cell.drag_moved:
            return None
        cell.drag_moved = True
        width = self.widths.set(cell.column, start[0] + x - start[1], save=save)
        if save:
            cell.drag_start = None
        return width

    def reset_width(self, cell):
        """Double-click on the edge: the column's default width again."""
        cell.drag_start = None
        self.widths.set(cell.column, None, save=True)
        return cell.widths()[1]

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
        """One game's metadata: its details, on Game Info (issue 1082)."""
        return self.win.open_game_details(rom, tab="info")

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

    def apply_bulk(self, edit, settings=None, access=None):
        """Write a bulk edit, refresh what shows it and offer to undo it.

        ``settings`` (a :class:`BulkSettings`, issue 1087) is written with it
        through ``access``, and the one toast undoes both."""
        snapshot = edit.apply() if edit.summary()[0] else {}
        settings_snapshot = (
            settings.apply(access.write, skip=self.store.is_gone) if settings is not None else {}
        )
        if settings_snapshot:
            access.finish(settings_snapshot)
        games = set(snapshot) | set(settings_snapshot)
        logger.info("bulk edit applied: games=%d settings=%d", len(games), len(settings_snapshot))
        if not games:
            # Every game went (renamed or deleted) while the editor was open.
            self.win._toast(self.t("toast.bulk_metadata.none"), timeout=5)
            return snapshot
        if snapshot:
            self.refresh_paths(snapshot)
        roms = settings.roms if settings is not None else []
        toast = Adw.Toast(title=self.t("toast.bulk_metadata.applied", count=len(games)))
        toast.set_timeout(UNDO_TIMEOUT)
        toast.set_button_label(self.t("toast.bulk_metadata.undo"))
        toast.connect(
            "button-clicked",
            lambda _t: self.undo_bulk(snapshot, settings_snapshot, roms, access),
        )
        self.win.toast_overlay.add_toast(toast)
        return snapshot

    def undo_bulk(self, snapshot, settings_snapshot=None, roms=(), access=None):
        """Put the games of a bulk edit back as they were before it."""
        restored = bulk_metadata.undo(self.store, snapshot)
        settings_restored = []
        if settings_snapshot:
            settings_restored = bulk_settings.undo(settings_snapshot, roms, access.read, access.write)
            access.finish(settings_snapshot)
        logger.info(
            "bulk edit undone: games=%d settings=%d", len(restored), len(settings_restored)
        )
        self.refresh_paths(restored)
        self.win._toast(self.t("toast.bulk_metadata.undone"), timeout=4)
        return restored

    def refresh_rom(self, rom, retitled=False):
        """A game's metadata changed: its search text and Table cells follow."""
        self.refresh_paths([str(rom.get("path", ""))], retitled=retitled)

    def refresh_paths(self, paths, retitled=False):
        """Games whose metadata changed: their search text, name and Table
        cells follow, and a page sorted by one of them is sorted again.

        ``retitled``: a display title changed (issue 1082), which moves the
        game in every order that falls back to the title, so the page is
        sorted again whatever its order."""
        grids = list(self.win.pages.grids())
        for path in paths:
            text = self.store.search_text(path)
            title = self.store.title(path)
            for grid in grids:
                grid.refresh_rom_metadata(str(path), text, title)
        order = self.win._sort_order
        if retitled or order in (SORT_STATUS, SORT_HIGHEST_RATED) or parse_metadata_sort(order):
            self.win._reload_current_page()
        else:
            # Genre, players, rating... are what smart playlists ask (issue 1170).
            self.win.smart_playlists.refresh()

    # ----- the play status (issue 1171) ------------------------------------
    def set_status(self, roms, status):
        """The status chosen from a menu, for one game or many; returns the
        paths changed. "" clears it. One write, like the bulk editor."""
        status = play_status.clean(status)
        changed = self.store.update_many(
            {str(rom.get("path", "")): {"status": status} for rom in roms}
        )
        if changed:
            self.status_changed(changed)
        return changed

    def suggestions_on(self):
        return self.win.config_manager.get_play_status_suggestions()

    def suggest_playing(self, rom, seconds):
        """A session ended: a game with no status that ran long enough is Playing."""
        path = str(rom.get("path", ""))
        if not path or not self.suggestions_on() or not play_status.session_counts(seconds):
            return False
        if not self.store.suggest_status(path, play_status.PLAYING, play_status.BY_PLAY):
            return False
        self.status_changed([path])
        return True

    def apply_awards(self, paths, award_for):
        """RetroAchievements answered: each game's award may set its status.

        ``award_for(path)`` is ``(kind, date)`` or None. Returns the paths changed.
        """
        if not self.suggestions_on():
            return []
        suggestions = {}
        for path in paths:
            award = award_for(path)
            status = play_status.award_status(award[0]) if award else ""
            if status:
                suggestions[str(path)] = (status, play_status.BY_ACHIEVEMENTS, award[1])
        # One write for the whole library, not one per game.
        changed = self.store.suggest_statuses(suggestions) if suggestions else []
        if changed:
            self.status_changed(changed)
        return changed

    def status_changed(self, paths):
        """Statuses changed: the cards, the Table, the sort and Big Picture follow."""
        self.refresh_paths(paths)
        # A Mastered or Completed game comes and goes (issue 1476); this
        # also tells Big Picture.
        self.win.refresh_trophies()
        # An open Game details window on one of them shows the new status.
        for path in paths:
            self.win.refresh_game_details(path)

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
            toast = Adw.Toast(title=self.t(UNAVAILABLE_KEYS[reason]))
            toast.set_timeout(6)
            toast.set_button_label(self.t("toast.screenscraper.open_prefs"))
            toast.connect("button-clicked", lambda _t: open_unavailable_place(self.win, reason))
            self.win.add_toast(toast)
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
                           "offline": 0, "cancelled": False, "problem": None}
            GLib.idle_add(self._on_lookup_done, task_id, summary, automatic, roms)

        self._start_thread(worker)
        return True

    def _on_lookup_done(self, task_id, summary, automatic, roms):
        self._lookup_cancel = None
        self.win.tasks.finish(task_id)
        self.refresh_paths([rom["path"] for rom in roms])
        if not automatic or summary.get("filled"):
            self.win._toast(lookup_summary(self.t, summary), timeout=5)
        if not summary.get("cancelled"):
            self.win._toast_screenscraper_problem(summary.get("problem"))
        return False
