"""The save history in the interface (issue 1168).

What Game details, Big Picture and the AI agents' actions share about a
game's save history: the copies of each set a game writes, how a copy is
described ("After playing 1 h 12 min · 32 KB"), whether a restore may run
now, and the restore itself with its undo.

:class:`SaveHistorySection` is the desktop dialog's part: one row on the
Summary tab ("Save history", with the last copy's date) that pushes a page
listing every copy, each with Restore. A restore asks first, keeps the
current save as a copy, puts the old one back and offers Undo.
"""

from datetime import datetime

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk

from openemux.core import save_history
from openemux.core.play_history import format_play_time
from openemux.core.systems import get_system_display_name


def stamp(created):
    """A copy's date and time, the way the details write a save state's."""
    return datetime.fromtimestamp(created).strftime("%d/%m/%Y %H:%M")


def duration_text(t, seconds):
    hours, minutes = format_play_time(seconds)
    if hours:
        return t("duration.hours", hours=hours, minutes=minutes)
    if minutes:
        return t("duration.minutes", minutes=minutes)
    return t("duration.under_minute")


#: Each reason's string: (with the session's length, without it).
REASON_KEYS = {
    save_history.REASON_AFTER_SESSION: (
        "save_history.reason.after_session", "save_history.reason.after_session.untimed"
    ),
    save_history.REASON_AFTER_NETPLAY: (
        "save_history.reason.after_netplay", "save_history.reason.after_netplay.untimed"
    ),
    save_history.REASON_BEFORE_LAUNCH: (None, "save_history.reason.before_launch"),
    save_history.REASON_BEFORE_RESTORE: (None, "save_history.reason.before_restore"),
    save_history.REASON_BEFORE_IMPORT: (None, "save_history.reason.before_import"),
    save_history.REASON_BEFORE_RECEIVE: (None, "save_history.reason.before_receive"),
    save_history.REASON_RECEIVED_UNUSED: (None, "save_history.reason.received_unused"),
}


def reason_text(t, copy):
    """Why a copy was taken, in the user's words."""
    timed, untimed = REASON_KEYS.get(copy.reason, (None, "save_history.reason.unknown"))
    if timed is not None and copy.session_seconds is not None:
        return t(timed, time=duration_text(t, copy.session_seconds))
    # The device's name, for a save about to be replaced by one received.
    return t(untimed, device=copy.label or "?")


def describe(t, copy):
    """A copy's line under its date: why, and how big."""
    return f"{reason_text(t, copy)} · {GLib.format_size(copy.files_size)}"


def set_title(t, save_set):
    if save_set.kind == save_history.KIND_SHARED:
        return t("save_history.group.shared", console=get_system_display_name(save_set.console))
    return t("save_history.group.game")


class SaveHistoryActions:
    """The window's way into the save history, for every view of it."""

    def __init__(self, win):
        self.win = win

    @property
    def history(self):
        return self.win.save_history

    def sets(self, rom):
        """``[(save_set, copies)]`` for every set ``rom`` writes, newest first."""
        return [
            (save_set, self.history.copies(save_set))
            for save_set in self.history.sets_for_rom(rom["path"], rom["console"])
        ]

    def newest(self, rom):
        """The newest copy of any of the game's sets, or ``None``."""
        newest = None
        for _save_set, copies in self.sets(rom):
            if copies and (newest is None or copies[0].created > newest.created):
                newest = copies[0]
        return newest

    def can_restore(self):
        """No restore while a game runs: RetroArch would write over it on exit.

        Any game, not only this one: a memory card is shared by every game
        of its console. Nor while a launch or the after-session copy is
        reading the saves: the restored files would be copied as theirs.
        """
        if self.win.runtime_manager.is_running():
            return False
        return not self.win.game.saves_busy()

    def restore(self, rom, save_set, copy_id):
        """Put a copy back; the outcome, or ``{"error": message}``.

        Raises nothing: a copy that cannot go back, a game that started in
        the meantime or a disk error all come back as the message to show.
        """
        if not self.can_restore():
            return {"error": self.win.t("save_history.running")}
        try:
            outcome = self.history.restore(save_set, copy_id)
        except KeyError:
            return {"error": self.win.t("save_history.missing")}
        except (OSError, ValueError) as exc:
            return {"error": str(exc)}
        self.win.on_save_history_changed(rom)
        return outcome


class SaveHistorySection(Adw.PreferencesGroup):
    """The Summary tab's row, and the page of copies it opens."""

    def __init__(self, details):
        super().__init__(title=details.t("details.group.save_history"))
        self.details = details
        self.win = details.win
        self.t = details.t
        self.actions = self.win.save_history_actions
        self.page = None
        self.page_box = None
        self.restore_buttons = []
        self.confirm = None
        self.row = Adw.ActionRow(title=self.t("details.save_history.row"), activatable=True)
        self.row.add_prefix(Gtk.Image.new_from_icon_name("document-open-recent-symbolic"))
        self.row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        self.row.connect("activated", lambda _r: self.open_page())
        self.add(self.row)
        self.refresh()

    @property
    def rom(self):
        return self.details.rom

    def refresh(self):
        """Read the copies again: the row's line, and the page if it is open."""
        newest = self.actions.newest(self.rom)
        if newest is not None:
            self.row.set_subtitle(self.t("details.save_history.last", date=stamp(newest.created)))
        elif self.win.config_manager.get_save_history_enabled():
            self.row.set_subtitle(self.t("details.save_history.none"))
        else:
            self.row.set_subtitle(self.t("details.save_history.off"))
        if self.page_box is not None:
            self._fill_page()

    # ----- the page -------------------------------------------------------------
    def open_page(self):
        self.page_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        for side in ("top", "bottom", "start", "end"):
            getattr(self.page_box, f"set_margin_{side}")(18)
        self._fill_page()
        clamp = Adw.Clamp(maximum_size=600, child=self.page_box)
        scroller = Gtk.ScrolledWindow(vexpand=True, child=clamp)
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(Adw.HeaderBar())
        toolbar.set_content(scroller)
        self.page = Adw.NavigationPage(title=self.t("save_history.page.title"), child=toolbar)
        self.page.set_tag("save-history")
        self.page.connect("hidden", self._on_page_hidden)
        self.details.navigation_push(self.page)
        return self.page

    def _on_page_hidden(self, *_args):
        self.page = None
        self.page_box = None

    def _fill_page(self):
        child = self.page_box.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self.page_box.remove(child)
            child = following
        self.restore_buttons = []
        allowed = self.actions.can_restore()
        if not allowed:
            notice = Adw.Banner(title=self.t("save_history.running"), revealed=True)
            self.page_box.append(notice)
        any_copy = False
        for save_set, copies in self.actions.sets(self.rom):
            if not copies and save_set.kind == save_history.KIND_SHARED:
                continue
            group = Adw.PreferencesGroup(title=set_title(self.t, save_set))
            for copy in copies:
                any_copy = True
                row = Adw.ActionRow(title=stamp(copy.created), subtitle=describe(self.t, copy))
                button = Gtk.Button(label=self.t("save_history.restore"))
                button.add_css_class("flat")
                button.set_valign(Gtk.Align.CENTER)
                button.set_sensitive(allowed)
                button.connect(
                    "clicked", lambda _b, s=save_set, c=copy: self.ask_restore(s, c)
                )
                row.add_suffix(button)
                row.set_activatable_widget(button)
                group.add(row)
                self.restore_buttons.append(button)
            if not copies:
                group.add(Adw.ActionRow(title=self.t("details.save_history.none")))
            self.page_box.append(group)
        return any_copy

    # ----- restoring --------------------------------------------------------------
    def ask_restore(self, save_set, copy):
        """Ask before putting ``copy`` back; the question."""
        if save_set.kind == save_history.KIND_SHARED:
            body = self.t(
                "save_history.confirm.body_shared",
                date=stamp(copy.created),
                console=get_system_display_name(save_set.console),
            )
        else:
            body = self.t("save_history.confirm.body", date=stamp(copy.created))
        self.confirm = dialog = Adw.AlertDialog(
            heading=self.t("save_history.confirm.heading"), body=body
        )
        dialog.add_response("cancel", self.t("dialog.cancel"))
        dialog.add_response("restore", self.t("save_history.restore"))
        dialog.set_response_appearance("restore", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("restore")
        dialog.set_close_response("cancel")
        dialog.connect(
            "response", lambda _d, response: self._on_confirm(response, save_set, copy)
        )
        dialog.present(self.details)
        return dialog

    def _on_confirm(self, response, save_set, copy):
        self.confirm = None
        if response == "restore":
            self.restore(save_set, copy)

    def restore(self, save_set, copy):
        """Restore ``copy`` now and say so, with Undo when there is one."""
        outcome = self.actions.restore(self.rom, save_set, copy.id)
        if "error" in outcome:
            self.details.toast(self.t("toast.save_history.failed", error=outcome["error"]), 6)
            return None
        toast = Adw.Toast(title=self.t("toast.save_history.restored", date=stamp(copy.created)))
        toast.set_timeout(8)
        backup = outcome.get("backup")
        if backup is not None:
            toast.set_button_label(self.t("toast.save_history.undo"))
            toast.connect("button-clicked", lambda _t: self.undo(save_set, backup))
        self.details.toast_overlay.add_toast(toast)
        return toast

    def undo(self, save_set, backup):
        """Put back the save a restore replaced."""
        outcome = self.actions.restore(self.rom, save_set, backup.id)
        if "error" in outcome:
            self.details.toast(self.t("toast.save_history.failed", error=outcome["error"]), 6)
            return False
        self.details.toast(self.t("toast.save_history.undone"))
        return True
