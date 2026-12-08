"""What the starting-point menus and buttons do (issue 1215).

A starting point is a save state pinned under its game with a name
(``core.starting_points``). This is the window's side: the dialogs that make,
rename and delete one, and Play, which asks first when the game now uses a
different core than the one that made it, or when RetroAchievements hardcore
would refuse the state.
"""

import logging

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk

from openemux.core import file_trash, save_states
from openemux.ui.captures import stamp
from openemux.ui.context_menu import SEPARATOR

logger = logging.getLogger(__name__)

#: The scratch slot "Save as starting point" saves the running game to before
#: copying it (issue 1215). Beside the input hot-apply's 100, outside the
#: 0-9 the states UI manages.
SCRATCH_SLOT = 101
#: How often, and how many times, the scratch state is looked for: a core
#: without save states never writes one, and then the menu says so.
SCRATCH_POLL_MS = 200
SCRATCH_MAX_POLLS = 25


class StartingPointActions:
    """The window's starting-point actions; ``win.starting_points`` is the store."""

    def __init__(self, win):
        self.win = win

    def t(self, key, **kwargs):
        return self.win.t(key, **kwargs)

    @property
    def store(self):
        return self.win.starting_points

    def list_for(self, rom):
        if not rom or not rom.get("path") or not rom.get("console"):
            return []
        return self.store.list_for(rom["path"], rom["console"])

    # ----- menus ----------------------------------------------------------------
    def entries(self, rom, point, with_play=True, parent=None):
        """A starting point's menu: Play, Rename, Show in Files, Delete."""
        entries = []
        if with_play:
            entries.append((self.t("starting_points.play"), lambda: self.play(rom, point, parent), "media-playback-start-symbolic"))
        entries.append((self.t("starting_points.rename"), lambda: self.ask_rename(rom, point, parent), "document-edit-symbolic"))
        entries.append((self.t("captures.reveal"), lambda: self.win._reveal_in_file_manager([point.state_path]), "folder-open-symbolic"))
        entries.append(SEPARATOR)
        entries.append((self.t("starting_points.delete"), lambda: self.confirm_delete(rom, point, parent), "user-trash-symbolic"))
        return entries

    def play_from_entries(self, rom):
        """The right-click "Play from" submenu's rows, one per starting point."""
        return [
            (point.name, (lambda p=point: self.play(rom, p)), None)
            for point in self.list_for(rom)
        ]

    # ----- making one -----------------------------------------------------------
    def default_name(self, rom, state):
        if state.slot == save_states.AUTO_SLOT:
            return self.t("starting_points.default_name.auto", stamp=stamp(state.mtime))
        return self.t("starting_points.default_name", slot=state.slot, stamp=stamp(state.mtime))

    def ask_create(self, rom, state, parent=None):
        """Ask for a name, then pin ``state`` under ``rom``. Returns the dialog."""
        return self._name_dialog(
            heading=self.t("starting_points.create.heading"),
            body=self.t("starting_points.create.body"),
            name=self.default_name(rom, state),
            confirm=self.t("starting_points.create.confirm"),
            on_name=lambda name: self.create(rom, state, name),
            parent=parent,
        )

    def create(self, rom, state, name):
        """Pin ``state`` as a starting point named ``name``; the point, or None."""
        core = self._effective_core(rom)
        _core_name, version = self.win.core_catalog.identity_for(core)
        try:
            point = self.store.create(
                rom["path"], rom["console"], state.path, name,
                thumbnail=state.thumbnail, core=core or "", core_version=version,
            )
        except OSError as exc:
            logger.warning("starting point not created: %s", exc)
            self.win._toast(self.t("starting_points.toast.create_failed", error=str(exc)), timeout=6)
            return None
        self.win._toast(self.t("starting_points.toast.created", name=point.name))
        self.win.on_starting_points_changed(rom)
        return point

    def save_running(self, rom, on_done):
        """Pin the running game's current moment; ``on_done(point or None)``.

        The game is saved to a scratch slot, copied as a starting point named
        after the time, and the scratch state deleted. Renamed later from
        Game details: the pause menu is driven with a gamepad.
        """
        runtime = self.win.runtime_manager
        marker = runtime.snapshot_active(slot=SCRATCH_SLOT)
        if marker is None:
            on_done(None)
            return False
        left = [SCRATCH_MAX_POLLS]
        seen = [False]

        def _poll():
            if runtime.snapshot_ready(marker):
                if not seen[0]:
                    # One more tick: RetroArch writes the picture after the state.
                    seen[0] = True
                    return True
                state = next(
                    (item for item in save_states.list_states(marker["states_dir"], rom["path"])
                     if item.slot == SCRATCH_SLOT),
                    None,
                )
                point = None
                if state is not None:
                    name = self.t("starting_points.default_name.now", stamp=stamp(state.mtime))
                    point = self.create(rom, state, name)
                runtime.discard_snapshot(marker)
                on_done(point)
                return False
            left[0] -= 1
            if left[0] > 0:
                return True
            # Gave up: a scratch state written by now goes all the same.
            runtime.discard_snapshot(marker)
            on_done(None)
            return False

        GLib.timeout_add(SCRATCH_POLL_MS, _poll)
        return True

    def _effective_core(self, rom):
        """The core file a launch of ``rom`` runs now, or ``None``."""
        launcher = self.win.runtime_manager.retroarch_launcher
        path = launcher.resolve_core_path(rom["console"], rom["path"])
        return path.replace("\\", "/").rsplit("/", 1)[-1] if path else None

    # ----- renaming and deleting --------------------------------------------------
    def ask_rename(self, rom, point, parent=None):
        return self._name_dialog(
            heading=self.t("starting_points.rename.heading"),
            body=None,
            name=point.name,
            confirm=self.t("dialog.rename.confirm"),
            on_name=lambda name: self.rename(rom, point, name),
            parent=parent,
        )

    def rename(self, rom, point, name):
        try:
            renamed = self.store.rename(point, name)
        except OSError as exc:
            logger.warning("starting point not renamed: %s", exc)
            renamed = None
        if renamed is None:
            return None
        self.win.on_starting_points_changed(rom)
        return renamed

    def confirm_delete(self, rom, point, parent=None):
        dialog = Adw.AlertDialog(
            heading=self.t("starting_points.delete.heading", name=point.name),
            body=self.t("starting_points.delete.body"),
        )
        dialog.add_response("cancel", self.t("dialog.cancel"))
        dialog.add_response("delete", self.t("dialog.delete.confirm"))
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")

        def _on_response(_dialog, response):
            if response == "delete":
                self.delete(rom, point)

        dialog.connect("response", _on_response)
        dialog.present(parent or self.win)
        return dialog

    def delete(self, rom, point):
        """To the trash; True when it went."""
        if not self.store.delete(point, remove=file_trash.move_to_trash):
            self.win._toast(self.t("captures.delete_failed", name=point.name), timeout=6)
            return False
        self.win.on_starting_points_changed(rom)
        return True

    # ----- playing ----------------------------------------------------------------
    def play(self, rom, point, parent=None):
        """Play ``point``, asking first about a different core and hardcore."""
        current = self._effective_core(rom)
        if point.core and current and point.core != current:
            return self._ask_core(rom, point, current, parent)
        self._play_with(rom, point, None)
        return None

    def _play_with(self, rom, point, core_filename):
        self.win.game.confirm_hardcore_off(
            lambda hardcore_off: self.win.game.launch_starting_point(
                rom, point, core_filename=core_filename, hardcore_off=hardcore_off
            )
        )

    def _ask_core(self, rom, point, current, parent=None):
        """The starting point was made with another core: which one plays it?"""
        catalog = self.win.core_catalog
        made_with = catalog.display_name_for(point.core)
        dialog = Adw.AlertDialog(
            heading=self.t("starting_points.core.heading"),
            body=self.t("starting_points.core.body", made_with=made_with, current=catalog.display_name_for(current)),
        )
        dialog.add_response("cancel", self.t("dialog.cancel"))
        dialog.add_response("anyway", self.t("starting_points.core.anyway"))
        installed = bool(self.win.runtime_manager.retroarch_launcher.resolve_core_file(point.core))
        if installed:
            dialog.add_response("use", self.t("starting_points.core.use", core=made_with))
            dialog.set_response_appearance("use", Adw.ResponseAppearance.SUGGESTED)
            dialog.set_default_response("use")
        else:
            dialog.set_default_response("anyway")
        dialog.set_close_response("cancel")

        def _on_response(_dialog, response):
            if response == "use":
                self._play_with(rom, point, point.core)
            elif response == "anyway":
                self._play_with(rom, point, None)

        dialog.connect("response", _on_response)
        dialog.present(parent or self.win)
        return dialog

    # ----- the name dialog ----------------------------------------------------------
    def _name_dialog(self, heading, body, name, confirm, on_name, parent=None):
        entry = Gtk.Entry()
        entry.set_text(name)
        entry.set_activates_default(True)
        entry.set_max_length(80)
        dialog = Adw.AlertDialog(heading=heading, body=body or "")
        dialog.set_extra_child(entry)
        dialog.add_response("cancel", self.t("dialog.cancel"))
        dialog.add_response("ok", confirm)
        dialog.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("ok")
        dialog.set_close_response("cancel")
        dialog.entry = entry

        def _on_response(_dialog, response):
            if response == "ok" and entry.get_text().strip():
                on_name(entry.get_text())

        dialog.connect("response", _on_response)
        dialog.present(parent or self.win)

        def _focus_entry():
            # After present(): AdwAlertDialog picks its own focus while mapping.
            dialog.set_focus(entry)
            entry.select_region(0, -1)
            return False

        GLib.idle_add(_focus_entry)
        return dialog
