"""Settings -> Library -> Console folders (issue 1147).

Where each console's games are in the ROMs folder, and what can be done to
those folders: rename one (merging it into another folder of the same
console when the name is taken), assign a folder nothing matched, and remove
the console folders that hold no game and no BIOS. The disk work is
``core/folder_ops.py``; this module asks, shows progress, makes the stores
keyed by ROM path follow, and offers Undo.
"""

import logging
from itertools import islice
from pathlib import Path
from threading import Thread

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from openemux.core import folder_ops  # noqa: E402
from openemux.core.archives import ARCHIVE_EXTENSIONS  # noqa: E402
from openemux.core.library_layout import HOW_DETECTED  # noqa: E402
from openemux.core.systems import (  # noqa: E402
    SYSTEM_IDS,
    get_supported_extensions,
    get_system_display_name,
)
from openemux.ui.console_icons import console_icon  # noqa: E402

logger = logging.getLogger(__name__)


def _trash(path):
    """Send ``path`` to the trash; whether it could (no trash on some mounts)."""
    try:
        return bool(Gio.File.new_for_path(str(path)).trash(None))
    except GLib.Error as exc:
        logger.info("trash unavailable, removing in place: path=%s error=%s", path, exc.message)
        return False


#: Games repathed per idle turn after a folder move.
REPATH_BATCH = 25


def _once(callback, *args):
    """Run ``callback`` from an idle source exactly once.

    The dialogs' builders return the dialog, and an idle callback that
    returns something true is run again, and again.
    """
    callback(*args)
    return False


class ConsoleFolderActions:
    """The window's side of the console-folder operations."""

    def __init__(self, win):
        self.win = win
        self.busy = False
        #: Called after anything changed the folders (the Settings group).
        self.listeners = []

    def t(self, key, **kwargs):
        return self.win.t(key, **kwargs)

    @property
    def config(self):
        return self.win.config_manager

    @property
    def journal_dir(self):
        return self.config.store_path("folder_ops")

    def blocker(self):
        """Why a folder cannot be changed right now (an i18n key), or ``None``."""
        win = self.win
        if self.busy:
            return "folders.blocked.busy"
        if win.library_backup.busy:
            return "folders.blocked.backup"
        if win.runtime_manager.is_running():
            return "folders.blocked.game"
        coordinator = getattr(win, "_share_coordinator", None)
        if coordinator is not None and coordinator.busy:
            return "folders.blocked.share"
        if win.imports.running:
            return "folders.blocked.import"
        if win._cover_sync_running:
            return "folders.blocked.sync"
        if win._scan_running:
            return "folders.blocked.scan"
        return None

    def _refuse_if_blocked(self):
        reason = self.blocker()
        if reason is not None:
            self.win._toast(self.t(reason), timeout=4)
            return True
        return False

    def _changed(self):
        for listener in list(self.listeners):
            listener()

    # -- start-up -------------------------------------------------------------

    def recover(self):
        """Finish what a crash interrupted, and drop journals past 30 days.

        The files move on a thread of their own (a big merge takes a while);
        returns how many operations are being finished.
        """
        folder_ops.prune_journals(self.journal_dir)
        pending = folder_ops.pending_journals(self.journal_dir)
        if not pending:
            return 0
        self.busy = True

        def _worker():
            results = []
            for journal in pending:
                try:
                    results.append(folder_ops.finish_folder_move(self.journal_dir, journal))
                except (folder_ops.FolderOpError, OSError):
                    logger.exception("folder op could not be finished: id=%s", journal.get("id"))
            GLib.idle_add(self._recovered, results)

        Thread(target=_worker, daemon=True).start()
        return len(pending)

    def _recovered(self, results):
        if not results:
            self.busy = False
            self._changed()
            return False

        def _next():
            if results:
                self._follow(results.pop(0), False, _next)
                return
            self.busy = False
            self.win._toast(self.t("folders.recovered"), timeout=6)
            self._changed()

        _next()
        return False

    # -- rename / merge -------------------------------------------------------

    def rename_dialog(self, console, src_name, parent):
        """Ask for the new name of folder ``src_name``, then confirm and move."""
        if self._refuse_if_blocked():
            return None
        dialog = Adw.AlertDialog(
            heading=self.t("folders.rename.heading"),
            body=self.t("folders.rename.body", console=get_system_display_name(console)),
        )
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        entry = Gtk.Entry(text=src_name, activates_default=True)
        status = Gtk.Label(xalign=0, wrap=True)
        status.add_css_class("dim-label")
        box.append(entry)
        box.append(status)
        dialog.set_extra_child(box)
        dialog.add_response("cancel", self.t("dialog.cancel"))
        dialog.add_response("continue", self.t("folders.rename.continue"))
        dialog.set_response_appearance("continue", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("continue")
        dialog.set_close_response("cancel")
        layout = self.config.library_layout()

        def _validate(*_args):
            name = entry.get_text().strip()
            error, merge = folder_ops.validate_folder_name(layout, console, src_name, name)
            if error is not None:
                status.set_text(self.t(f"folders.invalid.{error}"))
            elif merge:
                status.set_text(self.t("folders.rename.will_merge", new=name))
            else:
                status.set_text(self.t("folders.rename.will_rename", old=src_name, new=name))
            dialog.set_response_enabled("continue", error is None)

        entry.connect("changed", _validate)
        _validate()

        def _on_response(_dialog, response):
            if response == "continue":
                self.plan_and_confirm(console, src_name, entry.get_text().strip(), parent)

        dialog.connect("response", _on_response)
        dialog.present(parent)
        return dialog

    def plan_and_confirm(self, console, src_name, dst_name, parent):
        """Plan the move off the main thread (hashing clashes), then ask."""
        if self._refuse_if_blocked():
            return
        roms_dir = self.config.get_roms_path()

        def _worker():
            try:
                plan = folder_ops.plan_folder_move(roms_dir, console, src_name, dst_name)
            except (folder_ops.FolderOpError, OSError) as exc:
                GLib.idle_add(self._failed, exc)
                return
            GLib.idle_add(_once, self.confirm, plan, parent)

        Thread(target=_worker, daemon=True).start()

    def confirm(self, plan, parent):
        """The dialog that says what will move, and moves it on "Rename"/"Merge"."""
        old, new = plan.src.name, plan.dst.name
        heading_key = "folders.confirm.merge_heading" if plan.merge else "folders.confirm.rename_heading"
        lines = [self.t("folders.confirm.summary", **plan.counts)]
        if plan.conflicts:
            lines.append(self.t("folders.confirm.conflicts", count=len(plan.conflicts), old=old, new=new))
        dialog = Adw.AlertDialog(heading=self.t(heading_key, old=old, new=new), body="\n\n".join(lines))
        dialog.add_response("cancel", self.t("dialog.cancel"))
        go = "merge" if plan.merge else "rename"
        dialog.add_response(go, self.t(f"folders.confirm.{go}"))
        dialog.set_response_appearance(go, Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response(go)
        dialog.set_close_response("cancel")

        def _on_response(_dialog, response):
            if response == go:
                self.apply(plan)

        dialog.connect("response", _on_response)
        dialog.present(parent)
        return dialog

    def apply(self, plan):
        if self._refuse_if_blocked():
            return
        self.busy = True
        task = self.win.tasks.begin("folders", self.t("folders.task", old=plan.src.name, new=plan.dst.name))

        def _worker():
            try:
                result = folder_ops.apply_folder_move(plan, self.journal_dir)
            except (folder_ops.FolderOpError, OSError) as exc:
                logger.exception("folder op failed")
                GLib.idle_add(self._done, task, None, exc)
                return
            GLib.idle_add(self._done, task, result, None)

        Thread(target=_worker, daemon=True).start()

    def undo(self, journal):
        if self._refuse_if_blocked():
            return
        self.busy = True
        task = self.win.tasks.begin("folders", self.t("folders.undoing"))

        def _worker():
            try:
                result = folder_ops.undo_folder_move(self.journal_dir, journal)
            except (folder_ops.FolderOpError, OSError) as exc:
                logger.exception("folder op undo failed")
                GLib.idle_add(self._done, task, None, exc, True)
                return
            GLib.idle_add(self._done, task, result, None, True)

        Thread(target=_worker, daemon=True).start()

    def _done(self, task, result, error, undone=False):
        if error is not None:
            self.busy = False
            self.win.tasks.finish(task)
            self._failed(error)
            self._changed()
            return False
        self._follow(result, undone, lambda: self._finished(task, result, undone))
        return False

    def _finished(self, task, result, undone):
        self.busy = False
        self.win.tasks.finish(task)
        journal = result.journal
        if undone:
            self.win._toast(self.t("folders.undone"))
        else:
            old, new = Path(journal["src"]).name, Path(journal["dst"]).name
            if result.left:
                text = self.t("folders.done_left", name=new, old=old, count=len(result.left))
            else:
                text = self.t("folders.done", name=new)
            toast = Adw.Toast(title=text)
            toast.set_timeout(10)
            toast.set_button_label(self.t("folders.undo"))
            toast.connect("button-clicked", lambda _toast: self.undo(journal))
            self.win.add_toast(toast)
        self._changed()

    def _follow(self, result, undone, then):
        """The stores, the folder settings and the library, after a move.

        Every store saves on each repath, so a folder of thousands of games
        is followed a batch per idle turn: the window keeps drawing. ``then``
        runs when it is all done.
        """
        journal = result.journal
        console = journal["console"]
        suffixes = {ext.lower() for ext in get_supported_extensions(console)} | set(ARCHIVE_EXTENSIONS)
        pairs = iter([pair for pair in result.pairs if Path(pair[0]).suffix.lower() in suffixes])

        def _step():
            batch = list(islice(pairs, REPATH_BATCH))
            for old, new in batch:
                self.win.repath_rom_everywhere(console, old, new)
            if len(batch) == REPATH_BATCH:
                return True
            if undone:
                folder_ops.follow_undo(self.config, journal)
            else:
                folder_ops.follow_done(self.config, journal)
            self.win._rescan_all_consoles(show_toast=False)
            then()
            return False

        if _step():
            GLib.idle_add(_step)

    def _failed(self, error):
        self.win._toast(self.t("folders.failed", error=str(error)), timeout=8)
        return False

    # -- assign ---------------------------------------------------------------

    def assign(self, name, console):
        """Folder ``name`` holds ``console`` now (``None``: not a console folder)."""
        self.config.assign_console_folder(name, console)
        self.win._rescan_all_consoles(show_toast=False)
        self._changed()

    # -- remove empty folders -------------------------------------------------

    def remove_empty_dialog(self, parent):
        if self._refuse_if_blocked():
            return
        layout = self.config.library_layout()

        def _worker():
            report = folder_ops.plan_empty_folders(layout)
            GLib.idle_add(_once, self.confirm_remove, report, parent)

        Thread(target=_worker, daemon=True).start()

    def confirm_remove(self, report, parent):
        if not report.remove:
            self.win._toast(self.t("folders.remove_empty.none"))
            return None
        lines = [self.t("folders.remove_empty.body")]
        lines += [f"• {entry.name}" for entry in report.remove]
        if report.keep:
            lines.append("")
            lines.append(self.t("folders.remove_empty.kept"))
            for entry, reason, images in report.keep:
                lines.append("• " + self.t(f"folders.keep.{reason}", name=entry.name, count=images))
        dialog = Adw.AlertDialog(
            heading=self.t("folders.remove_empty.heading", count=len(report.remove)),
            body="\n".join(lines),
        )
        dialog.add_response("cancel", self.t("dialog.cancel"))
        dialog.add_response("remove", self.t("folders.remove_empty.confirm"))
        dialog.set_response_appearance("remove", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")

        def _on_response(_dialog, response):
            if response == "remove":
                self.remove(report.remove)

        dialog.connect("response", _on_response)
        dialog.present(parent)
        return dialog

    def remove(self, entries):
        removed = 0
        for entry in entries:
            try:
                if folder_ops.remove_empty_folder(entry, trash=_trash):
                    removed += 1
            except OSError as exc:
                logger.warning("empty folder not removed: path=%s error=%s", entry.path, exc)
        self.config.refresh_library_layout()
        self.win._toast(self.t("folders.removed", count=removed))
        self._changed()
        return removed


class ConsoleFoldersGroup:
    """The "Console folders" list, on its own subpage of Library (issue 1544).

    The subpage's header names it, so the group carries only the
    description. ``on_change`` runs after every rebuild: the Library page's
    row that opens the subpage says what it holds (``summary``).
    """

    def __init__(self, prefs, actions, on_change=None):
        self.prefs = prefs
        self.actions = actions
        self.t = prefs.t
        self.on_change = on_change
        self.group = Adw.PreferencesGroup(
            description=self.t("prefs.console_folders.description"),
        )
        self._rows = []
        self._pending = None
        self._unassigned = 0
        actions.listeners.append(self.queue_rebuild)
        self.group.connect("destroy", lambda _group: self.detach())
        self.rebuild()

    def detach(self):
        """Stop following the folders.

        The subpage is unparented whenever it is not shown, so the group is
        never destroyed with the dialog: the dialog calls this when it closes.
        """
        if self.queue_rebuild in self.actions.listeners:
            self.actions.listeners.remove(self.queue_rebuild)
        if self._pending is not None:
            GLib.source_remove(self._pending)
            self._pending = None

    def summary(self):
        """The subtitle of the row that opens the list."""
        text = self.t("prefs.console_folders.summary")
        if self._unassigned == 1:
            return f"{text} · {self.t('prefs.console_folders.summary_unassigned.one')}"
        if self._unassigned:
            many = self.t("prefs.console_folders.summary_unassigned.many", count=self._unassigned)
            return f"{text} · {many}"
        return text

    def queue_rebuild(self):
        """Rebuild on the next idle turn: never from inside a row's own signal."""
        if self._pending is None:
            self._pending = GLib.idle_add(self._rebuild_idle)

    def _rebuild_idle(self):
        self._pending = None
        self.rebuild()
        return False

    def _add(self, row):
        self.group.add(row)
        self._rows.append(row)

    def rebuild(self):
        for row in self._rows:
            self.group.remove(row)
        self._rows = []
        layout = self.actions.config.library_layout()
        self._unassigned = len(layout.unassigned)
        blocked = self.actions.blocker()
        for console in layout.consoles():
            self._add(self._console_row(console, layout.entries_for(console), blocked))
        if layout.unassigned or layout.ignored:
            self._add(self._unassigned_row(layout))
        remove_row = Adw.ActionRow(
            title=self.t("folders.remove_empty.title"),
            subtitle=self.t("folders.remove_empty.subtitle"),
            activatable=True,
        )
        remove_row.add_prefix(Gtk.Image.new_from_icon_name("user-trash-symbolic"))
        remove_row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        remove_row.connect("activated", lambda _row: self.actions.remove_empty_dialog(self.prefs))
        self._set_blocked(remove_row, blocked)
        self._add(remove_row)
        if self.on_change is not None:
            self.on_change()

    def _set_blocked(self, widget, blocked):
        widget.set_sensitive(blocked is None)
        widget.set_tooltip_text(self.t(blocked) if blocked else None)

    def _console_row(self, console, entries, blocked):
        names = [entry.name for entry in entries]
        subtitle = ", ".join(names)
        if any(entry.how == HOW_DETECTED for entry in entries):
            subtitle = f"{subtitle} · {self.t('folders.detected')}"
        row = Adw.ActionRow(title=get_system_display_name(console), subtitle=subtitle)
        row.set_subtitle_selectable(True)
        # The sidebar's icon, so the long list scans by picture (issue 1544).
        row.add_prefix(console_icon(console))
        group = Gio.SimpleActionGroup()

        def _add_action(name, callback):
            action = Gio.SimpleAction.new(name, GLib.VariantType.new("s"))
            action.connect("activate", lambda _action, param: callback(param.get_string()))
            group.add_action(action)

        _add_action("rename", lambda name: self.actions.rename_dialog(console, name, self.prefs))
        _add_action(
            "merge",
            lambda name: self.actions.plan_and_confirm(console, name, names[0], self.prefs),
        )
        _add_action("open", lambda name: self.actions.win._open_path_in_file_manager(
            self.actions.config.get_roms_path() / name
        ))
        row.insert_action_group("folder", group)
        menu = Gio.Menu()
        edit = Gio.Menu()
        for name in names:
            label = (
                self.t("folders.rename")
                if len(names) == 1
                else self.t("folders.rename_named", name=name)
            )
            edit.append(label, f"folder.rename({GLib.Variant.new_string(name).print_(False)})")
        for name in names[1:]:
            edit.append(
                self.t("folders.merge_into", name=name, target=names[0]),
                f"folder.merge({GLib.Variant.new_string(name).print_(False)})",
            )
        menu.append_section(None, edit)
        menu.append(
            self.t("folders.open"), f"folder.open({GLib.Variant.new_string(names[0]).print_(False)})"
        )
        button = Gtk.MenuButton(icon_name="view-more-symbolic", menu_model=menu)
        button.set_valign(Gtk.Align.CENTER)
        button.add_css_class("flat")
        self._set_blocked(button, blocked)
        if blocked is None:
            button.set_tooltip_text(self.t("folders.menu"))
        row.add_suffix(button)
        return row

    def _unassigned_row(self, layout):
        expander = Adw.ExpanderRow(
            title=self.t("folders.unassigned.title"),
            subtitle=self.t("folders.unassigned.subtitle"),
        )
        for entry in layout.unassigned:
            expander.add_row(self._assign_row(entry, ignored=False))
        for entry in layout.ignored:
            expander.add_row(self._assign_row(entry, ignored=True))
        expander.set_expanded(bool(layout.unassigned))
        return expander

    def _assign_row(self, entry, ignored):
        """A folder and a console dropdown: the likely consoles first."""
        consoles = list(entry.candidates) + [c for c in SYSTEM_IDS if c not in entry.candidates]
        labels = [self.t("folders.assign.choose")]
        labels += [get_system_display_name(console) for console in consoles]
        labels.append(self.t("folders.assign.none"))
        row = Adw.ComboRow(title=entry.name, model=Gtk.StringList.new(labels))
        row.set_selected(len(labels) - 1 if ignored else 0)
        current = row.get_selected()

        def _on_selected(combo, _pspec):
            nonlocal current
            selected = combo.get_selected()
            if selected == current or selected == 0:
                return
            current = selected
            console = None if selected == len(labels) - 1 else consoles[selected - 1]
            # Settings and rescan now; the group rebuilds on the next idle
            # turn, never from inside this handler (a ComboRow rebuilt in its
            # own notify::selected looped and crashed on GTK 4.22).
            self.actions.assign(entry.name, console)

        row.connect("notify::selected", _on_selected)
        return row
