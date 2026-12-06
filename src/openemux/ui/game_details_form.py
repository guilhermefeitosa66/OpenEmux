"""The editable tabs of Game details: Game Info, ROM Hack, Notes and File.

What the user knows about a game (issue 1023) used to be a dialog of its own,
then a page pushed over the details (issue 1072). Since issue 1082 it is part
of the details window, one tab per kind of fact, the way iTunes edited a
song: Game Info (the title, the rating and the fields of the game and the
release), ROM Hack, Notes, and File (what the app knows about the file,
read-only, with Rename, Show in folder and Delete).

Every field is optional. The title is stored apart from the file name and
never renames the file; left equal to the file name, nothing is stored.

ScreenScraper fills the form in (issue 1024). It asks before it replaces a
value the user typed, and fills the empty fields without asking. Nothing is
written until Save: the dialog keeps one pending edit for every tab.
"""

import logging
import threading
from datetime import datetime
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk

from openemux.core import hasher, metadata_lookup
from openemux.core.game_metadata import (
    FIELD_GROUPS,
    GROUP_GAME,
    GROUP_HACK,
    GROUP_RELEASE,
    LOOKUP_BY_NAME,
    LOOKUP_FOUND,
    LOOKUP_NOT_FOUND,
    RATINGS,
    clean_value,
)
from openemux.core.paths import display_text
from openemux.core.systems import get_supported_extensions, get_system_display_name
from openemux.ui.library_metadata import UNAVAILABLE_KEYS, open_unavailable_place

logger = logging.getLogger(__name__)

#: Group order and title key, as the Game Info tab and the bulk editor show
#: them. The ROM hack group has a tab of its own in the details.
GROUPS = (
    (GROUP_GAME, "metadata.group.game"),
    (GROUP_RELEASE, "metadata.group.release"),
    (GROUP_HACK, "metadata.group.hack"),
)


def _size_text(size):
    """Bytes as a person reads them: "16.0 MB"."""
    value = float(size or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return ""  # pragma: no cover - the loop always returns at "GB"


def _start_thread(target, *args):
    threading.Thread(target=target, args=args, daemon=True).start()


class RatingRow(Adw.ActionRow):
    """Five stars and a clear button: the game's rating (issue 1082).

    Each star is a button a keyboard reaches; the one pressed sets the rating
    to its number, and the clear button takes it back to unrated.
    """

    def __init__(self, t, rating="", on_changed=None):
        super().__init__(title=t("metadata.field.rating"))
        self.t = t
        self._on_changed = on_changed
        self.rating = rating if rating in RATINGS else ""
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        box.set_valign(Gtk.Align.CENTER)
        box.add_css_class("rating-stars")
        self.star_buttons = []
        for value in RATINGS:
            button = Gtk.Button()
            button.add_css_class("flat")
            button.add_css_class("circular")
            button.set_tooltip_text(t("details.rating.value", value=value))
            button.update_property(
                [Gtk.AccessibleProperty.LABEL], [t("details.rating.value", value=value)]
            )
            button.connect("clicked", lambda _b, v=value: self.set_rating(v))
            box.append(button)
            self.star_buttons.append(button)
        self.clear_button = Gtk.Button.new_from_icon_name("edit-clear-symbolic")
        self.clear_button.add_css_class("flat")
        self.clear_button.set_valign(Gtk.Align.CENTER)
        self.clear_button.set_tooltip_text(t("details.rating.clear"))
        self.clear_button.update_property(
            [Gtk.AccessibleProperty.LABEL], [t("details.rating.clear")]
        )
        self.clear_button.connect("clicked", lambda _b: self.set_rating(""))
        self.add_suffix(box)
        self.add_suffix(self.clear_button)
        self._sync()

    def set_rating(self, rating):
        rating = rating if rating in RATINGS else ""
        if rating == self.rating:
            return
        self.rating = rating
        self._sync()
        if self._on_changed is not None:
            self._on_changed()

    def _sync(self):
        filled = int(self.rating) if self.rating else 0
        for index, button in enumerate(self.star_buttons, start=1):
            button.set_icon_name("starred-symbolic" if index <= filled else "non-starred-symbolic")
            if index <= filled:
                button.add_css_class("rating-star-on")
            else:
                button.remove_css_class("rating-star-on")
        self.clear_button.set_sensitive(bool(self.rating))
        self.set_subtitle(
            self.t("details.rating.value", value=self.rating)
            if self.rating
            else self.t("details.rating.none")
        )


class GameDetailsForm:
    """The form behind the editable tabs. Mixed into the details dialog."""

    def _init_form(self, lookup_runner=None):
        self.store = self.win.game_metadata
        self.path = str(self.rom["path"])
        #: ``lookup_runner(target, *args)`` starts a thread; tests run inline.
        self._run = lookup_runner or _start_thread
        self._hashes_started = False
        self._closed = False
        self.rows = {}
        #: The lookup's "replace what you typed?" question while it is open.
        self.lookup_question = None

    # ----- building ---------------------------------------------------------
    def _build_info_page(self):
        current = self.store.get(self.path)
        page = Adw.PreferencesPage()
        page.add(self._build_lookup())
        page.add(self._build_title(current))
        for group_id, title_key in GROUPS:
            if group_id != GROUP_HACK:
                page.add(self._build_group(group_id, title_key, current))
        return page

    def _build_hack_page(self):
        page = Adw.PreferencesPage()
        page.add(self._build_group(GROUP_HACK, "metadata.group.hack", self.store.get(self.path)))
        return page

    def _build_notes_page(self):
        page = Adw.PreferencesPage()
        page.add(self._build_notes(self.store.value(self.path, "notes")))
        return page

    def _build_file_page(self):
        page = Adw.PreferencesPage()
        page.add(self._build_file())
        page.add(self._build_file_actions())
        return page

    def _build_lookup(self):
        group = Adw.PreferencesGroup()
        self.lookup_row = Adw.ActionRow(title=self.t("metadata.lookup.title"))
        self.lookup_button = Gtk.Button(label=self.t("metadata.lookup.again"))
        self.lookup_button.set_valign(Gtk.Align.CENTER)
        self.lookup_button.connect("clicked", lambda _b: self._on_lookup_clicked())
        self.lookup_row.add_suffix(self.lookup_button)
        group.add(self.lookup_row)
        self._sync_lookup_status()
        return group

    def _file_name(self):
        return display_text(self.rom.get("name", ""))

    def _build_title(self, current):
        group = Adw.PreferencesGroup(title=self.t("details.group.title"))
        row = Adw.EntryRow(title=self.t("metadata.field.title"))
        # The file's name until the user types another (issue 1082).
        row.set_text(current.get("title") or self._file_name())
        row.connect("changed", lambda _r: self._form_changed())
        group.add(row)
        self.rows["title"] = row
        self.file_name_row = Adw.ActionRow(
            title=self.t("details.title.file_name"), subtitle=self._file_name()
        )
        self.file_name_row.add_css_class("property")
        self.use_file_name_button = Gtk.Button(label=self.t("details.title.use_file_name"))
        self.use_file_name_button.set_valign(Gtk.Align.CENTER)
        self.use_file_name_button.add_css_class("flat")
        self.use_file_name_button.connect("clicked", lambda _b: self.use_file_name())
        self.file_name_row.add_suffix(self.use_file_name_button)
        group.add(self.file_name_row)
        self.rating_row = RatingRow(self.t, current.get("rating", ""), self._form_changed)
        group.add(self.rating_row)
        return group

    def use_file_name(self):
        """Show the game under its file's name again."""
        self.rows["title"].set_text(self._file_name())

    def _build_group(self, group_id, title_key, current):
        fields = [name for name, group in FIELD_GROUPS if group == group_id]
        group = Adw.PreferencesGroup(title=self.t(title_key))
        for field in fields:
            row = Adw.EntryRow(title=self.t(f"metadata.field.{field}"))
            row.set_text(current.get(field, ""))
            row.connect("changed", lambda _r: self._form_changed())
            group.add(row)
            self.rows[field] = row
        return group

    def _build_notes(self, text):
        group = Adw.PreferencesGroup(title=self.t("metadata.field.notes"))
        self.notes_view = Gtk.TextView()
        self.notes_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.notes_view.set_top_margin(10)
        self.notes_view.set_bottom_margin(10)
        self.notes_view.set_left_margin(12)
        self.notes_view.set_right_margin(12)
        self.notes_view.set_size_request(-1, 240)
        self.notes_view.get_buffer().set_text(text)
        self.notes_view.get_buffer().connect("changed", lambda _b: self._form_changed())
        self.notes_view.update_property(
            [Gtk.AccessibleProperty.LABEL], [self.t("metadata.field.notes")]
        )
        frame = Gtk.Frame()
        frame.add_css_class("card")
        frame.set_child(self.notes_view)
        group.add(frame)
        return group

    def _fact_row(self, group, title_key, value):
        row = Adw.ActionRow(title=self.t(title_key), subtitle=value)
        row.add_css_class("property")
        row.set_subtitle_selectable(True)
        group.add(row)
        return row

    def _build_file(self):
        group = Adw.PreferencesGroup(title=self.t("metadata.group.file"))
        rom = self.rom
        self._fact_row(group, "metadata.fact.console", get_system_display_name(rom["console"]))
        self._fact_row(group, "metadata.fact.file", self._file_name())
        self.path_row = self._fact_row(group, "details.fact.path", display_text(self.path))
        try:
            size = Path(self.path).stat().st_size
        except OSError:
            size = None
        self._fact_row(
            group,
            "metadata.fact.size",
            _size_text(size) if size is not None else self.t("metadata.fact.unknown"),
        )
        self.crc_row = self._fact_row(group, "metadata.fact.crc32", self.t("metadata.fact.calculating"))
        self.md5_row = self._fact_row(group, "metadata.fact.md5", self.t("metadata.fact.calculating"))
        played = self.win.play_history.last_played(self.path)
        self._fact_row(
            group,
            "metadata.fact.last_played",
            datetime.fromtimestamp(played).strftime("%Y-%m-%d %H:%M")
            if played
            else self.t("metadata.fact.never"),
        )
        return group

    def _build_file_actions(self):
        group = Adw.PreferencesGroup()
        self.reveal_row = self._action_row(
            group, "context.reveal", "folder-open-symbolic",
            lambda: self.win._reveal_rom_in_files(self.rom),
        )
        self.rename_row = self._action_row(
            group, "context.rename", "document-edit-symbolic",
            lambda: self.leave(lambda: self.win._rename_rom_from_ui(self.rom)),
        )
        self.delete_row = self._action_row(
            group, "context.delete", "user-trash-symbolic",
            lambda: self.leave(lambda: self.win._confirm_delete_roms([self.rom])),
        )
        self.delete_row.add_css_class("error")
        return group

    # ----- the file's checksums ---------------------------------------------
    def start_hashes(self):
        """Read the file's CRC32 and MD5, once: a multi-GB disc image takes a
        while, so only when the File tab is first shown."""
        if self._hashes_started:
            return False
        self._hashes_started = True
        self._run(self._hash_worker)
        return True

    def _hash_worker(self):
        identity = hasher.rom_identity(self.path, get_supported_extensions(self.rom["console"]))
        GLib.idle_add(self._show_hashes, identity.crc32, identity.md5)

    def _show_hashes(self, crc32, md5):
        if self._closed:
            return False
        unknown = self.t("metadata.fact.unknown")
        self.crc_row.set_subtitle(crc32 or unknown)
        self.md5_row.set_subtitle(md5 or unknown)
        return False

    # ----- the lookup -------------------------------------------------------
    def _lookup_settings(self):
        return self.win.config_manager.get_cover_sync_settings()

    def _sync_lookup_status(self):
        reason = metadata_lookup.unavailable_reason(self._lookup_settings())
        # Clickable either way: when the lookup cannot run, the click opens
        # Settings where it is fixed, and the subtitle says what is missing.
        self.lookup_button.set_sensitive(True)
        if reason is not None:
            self.lookup_row.set_subtitle(self.t(UNAVAILABLE_KEYS[reason]))
            return
        record = self.store.lookup(self.path) or {}
        status = record.get("status")
        if status == LOOKUP_FOUND:
            key = "metadata.lookup.by_name" if record.get("by") == LOOKUP_BY_NAME else "metadata.lookup.by_checksum"
        elif status == LOOKUP_NOT_FOUND:
            key = "metadata.lookup.not_found"
        elif status:
            key = "metadata.lookup.error"
        else:
            key = "metadata.lookup.hint"
        self.lookup_row.set_subtitle(self.t(key))

    def _on_lookup_clicked(self):
        """Look the game up, or, when it cannot be, go to where that is fixed."""
        reason = metadata_lookup.unavailable_reason(self._lookup_settings())
        if reason is None:
            self.start_lookup()
            return
        prefs = open_unavailable_place(self.win, reason)
        if prefs is not None:
            # Back from Settings, the row says whether it can run now.
            prefs.connect("closed", self._on_settings_closed)

    def _on_settings_closed(self, _prefs):
        if not self._closed:
            self._sync_lookup_status()

    def start_lookup(self):
        """Look this game up again, off the UI thread.

        The answer goes into the form and is only kept when the user saves.
        """
        self.lookup_button.set_sensitive(False)
        self.lookup_row.set_subtitle(self.t("metadata.lookup.running"))
        self._run(self._lookup_worker, self._lookup_settings())

    def _lookup_worker(self, settings):
        try:
            fields, record = metadata_lookup.fetch_fields(self.rom, settings)
        except Exception:  # noqa: BLE001 - a lookup never takes the dialog down
            logger.exception("metadata lookup failed: rom=%s", self.rom.get("name"))
            fields, record = {}, None
        GLib.idle_add(self._on_lookup_done, fields, record)

    def _form_value(self, field):
        if field == "notes":
            buffer = self.notes_view.get_buffer()
            return buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False)
        return self.rows[field].get_text()

    def _set_form_value(self, field, value):
        if field == "notes":
            self.notes_view.get_buffer().set_text(value)
        else:
            self.rows[field].set_text(value)

    def _put_value(self, field, value):
        """Show a stored value in its row (the title falls back to the file name)."""
        if field == "title":
            self.rows["title"].set_text(value or self._file_name())
        elif field == "rating":
            self.rating_row.set_rating(value)
        else:
            self._set_form_value(field, value)

    def _on_lookup_done(self, fields, record):
        if record is not None:
            # The outcome is the app's own record, not the user's data.
            self.store.merge_lookup(self.path, {}, lookup=record)
        if self._closed:
            return False
        self._sync_lookup_status()
        incoming = {
            field: clean_value(field, value)
            for field, value in fields.items()
            if field == "notes" or (field in self.rows and field != "title")
        }
        typed = [
            field
            for field, value in incoming.items()
            if value and self._form_value(field).strip() not in ("", value)
        ]
        if not typed:
            self._fill_from_lookup(incoming, replace=False)
            return False
        # A value the user typed is theirs: replacing it is asked (issue 1082).
        self.lookup_question = dialog = Adw.AlertDialog(
            heading=self.t("metadata.lookup.confirm.typed"),
            body=self.t("metadata.lookup.confirm.fields", count=len(typed)),
        )
        dialog.add_response("keep", self.t("metadata.lookup.confirm.keep"))
        dialog.add_response("replace", self.t("metadata.lookup.confirm.replace"))
        dialog.set_response_appearance("replace", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("keep")
        dialog.set_close_response("keep")
        dialog.connect(
            "response",
            lambda _d, response: self._on_lookup_question(incoming, response),
        )
        dialog.present(self)
        return False

    def _on_lookup_question(self, incoming, response):
        self.lookup_question = None
        self._fill_from_lookup(incoming, replace=response == "replace")

    def _fill_from_lookup(self, incoming, replace):
        """Put a lookup's answer in the form: every field, or the empty ones."""
        for field, value in incoming.items():
            if value and (replace or not self._form_value(field).strip()):
                self._set_form_value(field, value)

    # ----- the values -------------------------------------------------------
    def metadata_values(self):
        """What the form holds now, by field key, as the store keeps it."""
        values = {field: row.get_text() for field, row in self.rows.items()}
        if values["title"].strip() == self._file_name().strip():
            # The file's own name is the default, not a title.
            values["title"] = ""
        values["rating"] = self.rating_row.rating
        values["notes"] = self._form_value("notes")
        return values

    def _on_closed(self, *_args):
        self._closed = True
