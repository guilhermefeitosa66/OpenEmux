"""The Metadata dialog: what the user knows about one game (issue 1023).

Every field optional, grouped the way people think about a release (the game,
the release, the ROM hack it may be, free notes), and the facts the app
already knows about the file beside them, read-only. ScreenScraper can fill
the empty fields (issue 1024); "Look up again" may replace the others, once
the user confirms.

The title is the game's display name, which is its file name: it is shown
here, and changed only through the existing Rename, never from metadata.

Opened from a game's menu it is a dialog, Cancel and Save closing it. Opened
from Game details it is a page of the details (issue 1072): a back button
returns to them, asking first when there are unsaved edits, and Save returns
to them refreshed.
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
)
from openemux.core.paths import display_text
from openemux.ui.library_metadata import UNAVAILABLE_KEYS
from openemux.core.systems import get_supported_extensions, get_system_display_name

logger = logging.getLogger(__name__)

#: Group order and title key; the ROM hack group is an expander.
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


class _MetadataForm:
    """The form both the dialog and the details' page show."""

    def _build_form(self, win, rom, lookup_runner):
        """Set the form's state up and return its page of groups."""
        self.win = win
        self.rom = rom
        self.t = win.t
        self.store = win.game_metadata
        self.path = str(rom["path"])
        #: ``lookup_runner(target, *args)`` starts a thread; tests run inline.
        self._run = lookup_runner or (
            lambda target, *args: threading.Thread(target=target, args=args, daemon=True).start()
        )
        self._closed = False
        self.rows = {}
        page = Adw.PreferencesPage()
        page.add(self._build_lookup())
        page.add(self._build_title())
        current = self.store.get(self.path)
        for group_id, title_key in GROUPS:
            page.add(self._build_group(group_id, title_key, current))
        page.add(self._build_notes(current.get("notes", "")))
        page.add(self._build_file())
        self._sync_lookup_status()
        #: What the form held when it opened: anything else is an unsaved edit.
        self._loaded = self.values()
        return page

    def _header(self):
        header = Adw.HeaderBar()
        header.set_show_end_title_buttons(False)
        header.set_show_start_title_buttons(False)
        header.set_title_widget(
            Adw.WindowTitle.new(self.t("metadata.title"), display_text(self.rom.get("name", "")))
        )
        self.save_button = Gtk.Button(label=self.t("metadata.save"))
        self.save_button.add_css_class("suggested-action")
        self.save_button.connect("clicked", lambda _b: self.save())
        header.pack_end(self.save_button)
        return header

    # ----- building ---------------------------------------------------------
    def _build_lookup(self):
        group = Adw.PreferencesGroup()
        self.lookup_row = Adw.ActionRow(title=self.t("metadata.lookup.title"))
        self.lookup_button = Gtk.Button(label=self.t("metadata.lookup.again"))
        self.lookup_button.set_valign(Gtk.Align.CENTER)
        self.lookup_button.connect("clicked", lambda _b: self.confirm_lookup())
        self.lookup_row.add_suffix(self.lookup_button)
        group.add(self.lookup_row)
        return group

    def _build_title(self):
        group = Adw.PreferencesGroup()
        row = Adw.ActionRow(
            title=self.t("metadata.field.title"),
            subtitle=display_text(self.rom.get("name", "")),
        )
        row.add_css_class("property")
        rename = Gtk.Button(label=self.t("metadata.rename"))
        rename.set_valign(Gtk.Align.CENTER)
        rename.add_css_class("flat")
        rename.connect("clicked", lambda _b: self._rename())
        row.add_suffix(rename)
        group.add(row)
        return group

    def _build_group(self, group_id, title_key, current):
        fields = [name for name, group in FIELD_GROUPS if group == group_id]
        group = Adw.PreferencesGroup(title=self.t(title_key))
        parent = group
        if group_id == GROUP_HACK:
            # A ROM hack is the exception: folded away unless it has values.
            self.hack_expander = Adw.ExpanderRow(title=self.t("metadata.group.hack.row"))
            self.hack_expander.set_subtitle(self.t("metadata.group.hack.subtitle"))
            self.hack_expander.set_expanded(any(current.get(f) for f in fields))
            group.add(self.hack_expander)
            parent = self.hack_expander
        for field in fields:
            row = Adw.EntryRow(title=self.t(f"metadata.field.{field}"))
            row.set_text(current.get(field, ""))
            (parent.add_row if parent is not group else parent.add)(row)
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
        self.notes_view.set_size_request(-1, 96)
        self.notes_view.get_buffer().set_text(text)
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
        self._fact_row(group, "metadata.fact.file", display_text(Path(self.path).name))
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
        self._run(self._hash_worker)
        return group

    # ----- the file's checksums ---------------------------------------------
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
        self.lookup_button.set_sensitive(reason is None)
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

    def confirm_lookup(self):
        """Ask before a lookup that may replace what the user typed."""
        dialog = Adw.AlertDialog(
            heading=self.t("metadata.lookup.confirm.heading"),
            body=self.t("metadata.lookup.confirm.body"),
        )
        dialog.add_response("cancel", self.t("dialog.cancel"))
        dialog.add_response("replace", self.t("metadata.lookup.confirm.replace"))
        dialog.set_response_appearance("replace", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.connect("response", self._on_confirm_response)
        dialog.present(self)
        return dialog

    def _on_confirm_response(self, _dialog, response):
        if response == "replace":
            self.start_lookup()

    def start_lookup(self):
        """Look this game up again, off the UI thread.

        The answer goes into the form, over what it holds, and is only kept
        when the user saves: Cancel still throws everything away.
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

    def _on_lookup_done(self, fields, record):
        if record is not None:
            # The outcome is the app's own record, not the user's data.
            self.store.merge_lookup(self.path, {}, lookup=record)
        if self._closed:
            return False
        for field, value in fields.items():
            if field == "notes":
                self.notes_view.get_buffer().set_text(value)
            elif field in self.rows:
                self.rows[field].set_text(value)
        self._sync_lookup_status()
        return False

    # ----- saving -------------------------------------------------------------
    def values(self):
        """What the form holds now, by field key."""
        values = {field: row.get_text() for field, row in self.rows.items()}
        buffer = self.notes_view.get_buffer()
        values["notes"] = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False)
        return values

    def is_dirty(self):
        """Whether the form holds edits Save has not kept (a lookup's included)."""
        return self.values() != self._loaded

    def save(self):
        self.store.set_fields(self.path, self.values())
        logger.info("metadata saved: rom=%s", self.rom.get("name"))
        self.win.metadata.refresh_rom(self.rom)
        self._loaded = self.values()
        self._saved()

    def _on_closed(self, *_args):
        self._closed = True


class MetadataDialog(_MetadataForm, Adw.Dialog):
    """From a game's menu: Cancel and Save both close it."""

    def __init__(self, win, rom, lookup_runner=None):
        super().__init__()
        page = self._build_form(win, rom, lookup_runner)
        self.set_title(self.t("metadata.title"))
        self.set_content_width(560)
        self.set_content_height(720)
        self.connect("closed", self._on_closed)

        toolbar = Adw.ToolbarView()
        header = self._header()
        self.cancel_button = Gtk.Button(label=self.t("dialog.cancel"))
        self.cancel_button.connect("clicked", lambda _b: self.close())
        header.pack_start(self.cancel_button)
        toolbar.add_top_bar(header)
        toolbar.set_content(page)
        self.set_child(toolbar)

    def _saved(self):
        self.close()

    def _rename(self):
        self.close()
        self.win._rename_rom_from_ui(self.rom)


class MetadataPage(_MetadataForm, Adw.NavigationPage):
    """From Game details: a page of theirs, with a way back (issue 1072).

    libadwaita's own ways back (Escape, Alt+Left, the swipe) would drop the
    edits without a word, so the page cannot be popped by them; its back
    button, Escape and Alt+Left, and the pad's Ⓑ (through ``request_back``)
    ask first when something changed.
    """

    def __init__(self, details, rom, lookup_runner=None):
        super().__init__()
        self.details = details
        #: The "Discard changes?" question while it is open.
        self._asking = None
        page = self._build_form(details.win, rom, lookup_runner)
        self.set_title(self.t("metadata.title"))
        self.set_tag("metadata")
        self.set_can_pop(False)
        # Nothing is pushed over this page: hidden means it was left.
        self.connect("hidden", self._on_closed)

        toolbar = Adw.ToolbarView()
        # A custom theme paints this page like the details (issue 1011).
        toolbar.add_css_class("game-details-view")
        header = self._header()
        header.set_show_back_button(False)
        self.back_button = Gtk.Button.new_from_icon_name("go-previous-symbolic")
        self.back_button.set_tooltip_text(self.t("metadata.back"))
        self.back_button.update_property(
            [Gtk.AccessibleProperty.LABEL], [self.t("metadata.back")]
        )
        self.back_button.connect("clicked", lambda _b: self.request_back())
        header.pack_start(self.back_button)
        toolbar.add_top_bar(header)
        toolbar.set_content(page)
        self.set_child(toolbar)

        self.back_keys = keys = Gtk.ShortcutController()
        # Before the dialog's own Escape, which would close the details.
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        back = Gtk.CallbackAction.new(lambda *_a: self._on_back_key())
        for trigger in ("Escape", "<Alt>Left"):
            keys.add_shortcut(Gtk.Shortcut.new(Gtk.ShortcutTrigger.parse_string(trigger), back))
        self.add_controller(keys)

    def _on_back_key(self):
        """Escape or Alt+Left; while the question is open, its own to answer,
        and while a field's popover is open (its menu, the emoji chooser),
        the popover's to close."""
        if self._asking is not None or self._focus_in_popover():
            return False
        self.request_back()
        return True

    def _focus_in_popover(self):
        root = self.get_root()
        widget = root.get_focus() if root is not None else None
        while widget is not None:
            if isinstance(widget, Gtk.Popover):
                return True
            widget = widget.get_parent()
        return False

    def request_back(self):
        """Back to the details, asking first when the edits would be lost."""
        if self._asking is not None:
            return self._asking
        if not self.is_dirty():
            self._go_back()
            return None
        self._asking = dialog = Adw.AlertDialog(
            heading=self.t("metadata.discard.heading"),
            body=self.t("metadata.discard.body"),
        )
        dialog.add_response("keep", self.t("metadata.discard.keep"))
        dialog.add_response("discard", self.t("metadata.discard.discard"))
        dialog.set_response_appearance("discard", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("keep")
        dialog.set_close_response("keep")
        dialog.connect("response", self._on_discard_response)
        dialog.present(self)
        return dialog

    def _on_discard_response(self, _dialog, response):
        self._asking = None
        if response == "discard":
            self._go_back()

    def _go_back(self):
        self.details.navigation.pop()

    def _saved(self):
        self._go_back()
        self.details.refresh_hero()

    def _rename(self):
        # As the details' own Rename row does: they close, the rename opens.
        self.details.close()
        self.win._rename_rom_from_ui(self.rom)
