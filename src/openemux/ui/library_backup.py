"""Back up and restore the library: the questions and the progress (issue 1461).

The work is :mod:`openemux.core.library_backup`'s and
:mod:`openemux.core.library_restore`'s, on a worker thread. This asks, shows
the bytes in the task banner with its Cancel, and says how it ended. Settings
starts it in both layouts through ``win.library_backup``, so there is one flow.
"""

import logging
import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk

from openemux.core import library_backup as backup_core
from openemux.core import library_preview, library_restore
from openemux.core.library_restore import MODE_MERGE, MODE_REPLACE, MODES
from openemux.core.paths import display_text
from openemux.ui.library_restore_dialog import CONFIRM_STYLE, RestorePreviewDialog, count_lines

logger = logging.getLogger(__name__)

TASK_KIND = "library_backup"

#: How many names a dialog lists before it only counts.
NAMES_SHOWN = 5

#: How long quitting waits for a stopped worker to remove its files. The next
#: start removes them if it takes longer.
STOP_TIMEOUT = 5


class LibraryBackupFlow:
    def __init__(self, win):
        self.win = win
        self._cancel = threading.Event()
        self._thread = None
        #: Called when there is something new to undo or cancel: the rows of
        #: the Settings page on screen.
        self.on_change = None

    def t(self, key, **kwargs):
        return self.win.t(key, **kwargs)

    @property
    def config(self):
        return self.win.config_manager

    @property
    def busy(self):
        return self._thread is not None

    def can_undo(self):
        return library_restore.can_undo(self.config)

    def has_pending(self):
        return library_restore.has_pending(self.config)

    # ----- running ---------------------------------------------------------

    def _blocked(self):
        """Another job that moves the library's files goes first."""
        reason = self.win.folder_actions.blocker()
        if reason is None:
            return False
        self.win._toast(self.t(reason), timeout=4)
        return True

    def _bytes_text(self, key, done, total):
        return self.t(key, done=GLib.format_size(done), total=GLib.format_size(total))

    def _run(self, label, job, on_done, error_key, bytes_label=None):
        """``job(progress, cancelled)`` on a worker, then ``on_done(result)``."""
        # The banner is on the window, behind Settings.
        dialog = self.win._open_preferences_dialog()
        if dialog is not None:
            dialog.close()
        cancel = self._cancel = threading.Event()
        tasks = self.win.tasks
        task = tasks.begin(TASK_KIND, label, on_cancel=cancel.set, counted=False)
        shown = [None]
        if self.win.big_picture:
            # Its banner is on the library page, not over Settings.
            self.win._toast(label)

        def update(done, total):
            tasks.update(task, done, total, self._bytes_text(bytes_label, done, total))
            return False

        def progress(done, total):
            percent = done * 100 // total
            if percent != shown[0]:
                shown[0] = percent
                GLib.idle_add(update, done, total)

        def worker():
            result = error = None
            try:
                result = job(progress, cancel.is_set)
            except backup_core.JobCancelled:
                logger.info("%s stopped", label)
            except backup_core.BackupError as exc:
                error = exc
            except Exception as exc:
                logger.exception("library backup job failed")
                error = backup_core.BackupError(backup_core.REASON_FAILED, str(exc))
            GLib.idle_add(finish, result, error)

        def finish(result, error):
            self._thread = None
            tasks.finish(task)
            if error is not None:
                self._show_error(error_key, error)
            elif result is not None:
                on_done(result)
            return False

        self._thread = threading.Thread(target=worker, daemon=True)
        self._thread.start()

    def stop(self):
        """The app is closing: stop the worker and let it remove its files."""
        thread = self._thread
        if thread is not None:
            self._cancel.set()
            thread.join(STOP_TIMEOUT)

    # ----- backup ----------------------------------------------------------

    def back_up(self):
        if self._blocked():
            return
        roms_dir = self.config.get_roms_path()
        self._run(
            self.t("library_backup.task.checking"),
            lambda _progress, cancelled: backup_core.plan_backup(roms_dir, cancelled),
            self._confirm_backup,
            "library_backup.error.backup",
        )

    def _confirm_backup(self, plan):
        body = "\n\n".join([
            self._summary(plan),
            self.t("library_backup.backup.left_out"),
        ])
        self._ask(
            self.t("library_backup.backup.heading"), body, self.t("library_backup.backup.choose"),
            lambda: self._choose_folder(plan), Adw.ResponseAppearance.SUGGESTED,
        )

    def _summary(self, plan):
        return "\n".join([
            self.t("library_backup.count.games", count=plan.count(backup_core.KIND_GAME)),
            self.t("library_backup.count.bios", count=plan.count(backup_core.KIND_BIOS)),
            self.t(
                "library_backup.count.art",
                count=plan.count(backup_core.KIND_COVER) + plan.count(backup_core.KIND_LABEL),
            ),
            self.t("library_backup.count.size", size=GLib.format_size(plan.total_bytes)),
        ])

    def _choose_folder(self, plan):
        if self.win.big_picture:
            self._browse("folder", "library_backup.backup.folder", lambda path: self._write(plan, path))
            return
        dialog = Gtk.FileDialog()
        dialog.set_title(self.t("library_backup.backup.folder"))
        dialog.set_modal(True)
        dialog.select_folder(
            self.win, None,
            lambda dialog, result: self._chosen(dialog.select_folder_finish, result, lambda path: self._write(plan, path)),
        )

    def _browse(self, mode, title_key, on_path):
        """The system's file picker cannot be driven with a pad: Big Picture
        has a browser of its own."""
        shell = self.win.big_picture_shell
        browser = shell.open_browser(
            mode, lambda paths: on_path(str(paths[0])), pick_label=self.t(f"library_backup.browse.{mode}"),
            folder=Path.home(),
        )
        browser.set_crumbs([self.t("big_picture.tab.settings"), self.t(title_key)])

    @staticmethod
    def _chosen(finish, result, on_path):
        try:
            chosen = finish(result)
        except GLib.Error:
            return  # dismissed
        if chosen is not None and chosen.get_path():
            on_path(chosen.get_path())

    def _write(self, plan, path):
        if self._blocked():
            return
        config, playlists = self.config, self.win.playlist_manager
        self._run(
            self._bytes_text("library_backup.task.backup", 0, plan.total_bytes),
            lambda progress, cancelled: backup_core.write_backup(
                plan, path, config, playlists.indexed_roms(), progress, cancelled
            ),
            self._backed_up,
            "library_backup.error.backup",
            bytes_label="library_backup.task.backup",
        )

    def _backed_up(self, summary):
        name = display_text(Path(summary["path"]).name)
        self.win._toast(
            self.t("library_backup.toast.saved", name=name, size=GLib.format_size(summary["bytes"])), timeout=8
        )
        unreadable = summary["unreadable"]
        if unreadable:
            self._tell(
                self.t("library_backup.unreadable.heading", count=len(unreadable)),
                self.t("library_backup.unreadable.body") + "\n\n" + self._names(unreadable),
            )

    @staticmethod
    def _names(paths):
        names = [display_text(Path(path).name) for path in paths[:NAMES_SHOWN]]
        return "\n".join(names + ["…"] * (len(paths) > NAMES_SHOWN))

    # ----- restore ---------------------------------------------------------

    def restore(self):
        if self._blocked():
            return
        if self.win.big_picture:
            self._browse("files", "library_backup.restore.file", self._check)
            return
        dialog = Gtk.FileDialog()
        dialog.set_title(self.t("library_backup.restore.file"))
        dialog.set_modal(True)
        zip_filter = Gtk.FileFilter()
        zip_filter.set_name(self.t("library_backup.restore.filter"))
        zip_filter.add_pattern("*.zip")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(zip_filter)
        dialog.set_filters(filters)
        dialog.set_default_filter(zip_filter)
        dialog.open(
            self.win, None, lambda dialog, result: self._chosen(dialog.open_finish, result, self._check)
        )

    def _check(self, path):
        """Read the backup at ``path`` and say what restoring it would do."""
        if self._blocked():
            return
        config, playlists = self.config, self.win.playlist_manager

        def check(_progress, cancelled):
            backup = library_restore.open_backup(path)
            index = playlists.indexed_roms()
            plan = library_restore.plan_restore(backup, config, index, cancelled)
            return backup, plan, library_preview.build_preview(backup, plan, config, index)

        self._run(
            self.t("library_backup.task.reading"), check, self._confirm_restore, "library_backup.error.restore"
        )

    def _confirm_restore(self, checked):
        """Replace or Merge, with the games, before anything is written."""
        backup, plan, preview = checked
        if self.win.big_picture:
            self._choose_mode(backup, plan, preview)
            return
        dialog = RestorePreviewDialog(
            self.win, backup, plan, preview, lambda mode: self._stage(backup, plan, mode)
        )
        dialog.present(self.win)

    def _made(self, backup):
        return self.t("library_backup.restore.made", date=backup.created[:10])

    def _choose_mode(self, backup, plan, preview):
        """Big Picture asks the choice on a page of its own, then the counts."""
        t = self.t
        options = [
            {"id": mode, "label": t(f"library_backup.mode.{mode}"), "subtitle": t(f"library_backup.mode.{mode}.subtitle")}
            for mode in MODES
        ]
        self.win.big_picture_shell.open_chooser(
            t("library_backup.preview.title"), options, MODE_REPLACE,
            # After the chooser has popped, or the dialog loses the focus.
            lambda mode: GLib.idle_add(self._ask_mode, backup, plan, preview, mode),
            crumbs=[t("big_picture.tab.settings"), t("library_backup.preview.title")],
            lead=self._made(backup),
        )

    def _ask_mode(self, backup, plan, preview, mode):
        t = self.t
        body = "\n\n".join([self._made(backup), "\n".join(count_lines(t, plan, mode)), t(f"library_backup.mode.{mode}.body")])
        dialog = self._dialog(t(f"library_backup.mode.{mode}.heading"), body)
        dialog.add_response("cancel", t("dialog.cancel"))
        dialog.add_response("show", t("library_backup.preview.show_games"))
        dialog.add_response("confirm", t(f"library_backup.mode.{mode}.confirm"))
        dialog.set_response_appearance(
            "confirm",
            Adw.ResponseAppearance.DESTRUCTIVE
            if CONFIRM_STYLE[mode] == "destructive-action" else Adw.ResponseAppearance.SUGGESTED,
        )
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")

        def answered(_dialog, response):
            if response == "confirm":
                self._stage(backup, plan, mode)
            elif response == "show":
                self._show_games(backup, plan, preview, mode)

        dialog.connect("response", answered)
        dialog.present(self.win)
        return GLib.SOURCE_REMOVE

    def _show_games(self, backup, plan, preview, mode):
        from openemux.ui.bigpicture.restore_games import RestoreGamesPage

        t, shell = self.t, self.win.big_picture_shell
        page = RestoreGamesPage(
            shell, preview, mode,
            [t("big_picture.tab.settings"), t("library_backup.preview.title"), t("library_backup.preview.games")],
            t(f"library_backup.mode.{mode}"),
            lambda: GLib.idle_add(self._ask_mode, backup, plan, preview, mode),
        )
        shell.push(page)

    def _stage(self, backup, plan, mode=MODE_REPLACE):
        if self._blocked():
            return
        config = self.config

        def copy(progress, cancelled):
            library_restore.stage_restore(backup, plan, config, progress, cancelled, mode=mode)
            return True

        def ready(_done):
            self.win._toast(self.t("library_backup.toast.restore_ready"), timeout=0)
            self._changed()

        files = plan.for_mode(mode)
        label = (
            self._bytes_text("library_backup.task.restore", 0, files.total_bytes)
            if files.files else self.t("library_backup.task.reading")
        )
        self._run(
            label, copy, ready,
            "library_backup.error.restore",
            bytes_label="library_backup.task.restore",
        )

    # ----- undo and cancel -------------------------------------------------

    def _changed(self):
        if self.on_change is not None:
            self.on_change()

    def undo(self):
        """Ask, then have the next start bring back what the restore replaced."""
        def staged():
            if self._blocked():
                return
            try:
                library_restore.stage_undo(self.config)
            except backup_core.BackupError as exc:
                self._show_error("library_backup.error.restore", exc)
                return
            self.win._toast(self.t("library_backup.toast.undo_ready"), timeout=0)
            self._changed()

        self._ask(
            self.t("library_backup.undo.heading"), self.t("library_backup.undo.body"), self.t("folders.undo"),
            staged, Adw.ResponseAppearance.DESTRUCTIVE,
        )

    def cancel_pending(self):
        """Forget the restore or the undo that waits for the next start."""
        library_restore.discard_pending(self.config)
        self.win._toast(self.t("library_backup.toast.cancelled"))
        self._changed()

    # ----- telling ---------------------------------------------------------

    def report(self, result):
        """How the swap at this start went (``library_restore.apply_pending``)."""
        if result is None:
            return
        if result["error"] is not None:
            self._show_error(
                "library_backup.error.restore",
                backup_core.BackupError(backup_core.REASON_FAILED, result["error"]),
            )
        elif result["action"] == library_restore.ACTION_UNDO:
            self.win._toast(self.t("library_backup.toast.undone"), timeout=8)
        else:
            merged = result.get("mode") == MODE_MERGE
            if result["waiting"]:
                key = "library_backup.toast.merged_waiting" if merged else "library_backup.toast.restored_waiting"
            else:
                key = "library_backup.toast.merged" if merged else "library_backup.toast.restored"
            self.win._toast(self.t(key, count=result["games"], waiting=result["waiting"]), timeout=8)

    def _show_error(self, heading_key, error):
        reason = error.reason
        if reason == backup_core.REASON_NO_SPACE:
            why = self.t(
                "portable_import.error.no_space",
                needed=GLib.format_size(error.needed), free=GLib.format_size(error.free),
            )
        elif reason == backup_core.REASON_FAILED:
            why = display_text(str(error))
        else:
            why = self.t(f"library_backup.reason.{reason}")
        self._tell(self.t(heading_key), why + "\n\n" + self.t("library_backup.error.unchanged"))

    def _tell(self, heading, body):
        dialog = self._dialog(heading, body)
        dialog.add_response("ok", self.t("bios.import.ok"))
        dialog.set_default_response("ok")
        dialog.set_close_response("ok")
        dialog.present(self.win)

    def _ask(self, heading, body, confirm, on_confirm, appearance):
        dialog = self._dialog(heading, body)
        dialog.add_response("cancel", self.t("dialog.cancel"))
        dialog.add_response("confirm", confirm)
        dialog.set_response_appearance("confirm", appearance)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.connect("response", lambda _dialog, response: on_confirm() if response == "confirm" else None)
        dialog.present(self.win)

    def _dialog(self, heading, body):
        dialog = Adw.AlertDialog(heading=heading, body=body)
        if self.win.big_picture:
            dialog.add_css_class("bp-dialog")
        return dialog
