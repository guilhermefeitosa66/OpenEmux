"""The bulk metadata editor: many games at once (issue 1029).

The old music tag editors, turned toward a ROM library. The form on one side
holds the fields of the one-game dialog (minus the notes, which are each
game's own text): a value every selected game shares shows as itself, one
they disagree on shows "Multiple values" and is left alone unless the user
types in it or clears it. The list on the other side is the preview, game by
game, of what Apply will write. Two helpers fill fields per game: a
ScreenScraper lookup (empty fields only) and a pattern read out of the file
names.

Nothing is written until Apply, after a confirmation; the toast that follows
undoes the whole batch. The model is :class:`openemux.core.bulk_metadata.BulkEdit`.
"""

import logging
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk

from openemux.core import metadata_lookup, play_status
from openemux.core.bulk_metadata import (
    MIXED,
    STATE_CLEARED,
    STATE_UNTOUCHED,
    BulkEdit,
)
from openemux.core.filename_pattern import ERROR_UNKNOWN, PatternError, compile_pattern
from openemux.core.game_metadata import (
    display_title,
    BULK_FIELDS,
    FIELD_GROUPS,
    GROUP_GAME,
    GROUP_HACK,
    GROUP_TITLE,
    RATINGS,
    clean_value,
    rating_stars,
)
from openemux.core.paths import display_text
from openemux.ui.bulk_settings_group import BulkSettingsGroup
from openemux.ui.library_metadata import TASK_KIND, UNAVAILABLE_KEYS, open_unavailable_place
from openemux.ui.game_details_form import GROUPS

logger = logging.getLogger(__name__)

#: Below this width the form and the list stack instead of sitting side by side.
NARROW_BREAKPOINT = "max-width: 720sp"

FORM_WIDTH = 440


class RatingComboRow(Adw.ComboRow):
    """The bulk editor's rating (issue 1082): "No rating" or one to five
    stars, read and written as the text the other rows hold."""

    def __init__(self, t):
        super().__init__(title=t("metadata.field.rating"))
        model = Gtk.StringList()
        model.append(t("details.rating.none"))
        for value in RATINGS:
            model.append(rating_stars(value))
        self.set_model(model)

    def get_text(self):
        index = self.get_selected()
        return RATINGS[index - 1] if 0 < index <= len(RATINGS) else ""

    def set_text(self, text):
        self.set_selected(RATINGS.index(text) + 1 if text in RATINGS else 0)


class StatusComboRow(Adw.ComboRow):
    """The bulk editor's play status (issue 1171): "No status" or one of the
    statuses, read and written as the id the store keeps."""

    def __init__(self, t):
        super().__init__(title=t("metadata.field.status"))
        self.choices = ("",) + play_status.STATUSES
        self.set_model(Gtk.StringList.new([t(play_status.label_key(s)) for s in self.choices]))

    def get_text(self):
        return self.choices[self.get_selected()] if 0 <= self.get_selected() < len(self.choices) else ""

    def set_text(self, text):
        self.set_selected(self.choices.index(play_status.clean(text)))


#: The fields the form offers as a choice rather than text.
CHOICE_ROWS = {"rating": RatingComboRow, "status": StatusComboRow}


class BulkMetadataDialog(Adw.Dialog):
    def __init__(self, win, roms, lookup_runner=None):
        super().__init__()
        self.win = win
        self.t = win.t
        self.store = win.game_metadata
        self.roms = list(roms)
        self.edit = BulkEdit(self.store, self.roms)
        #: ``lookup_runner(target, *args)`` starts a thread; tests run inline.
        self._run = lookup_runner or (
            lambda target, *args: threading.Thread(target=target, args=args, daemon=True).start()
        )
        self._closed = False
        self._lookup_cancel = None
        self._lookup_task = None
        #: Set while the dialog itself writes into a row, so only typing counts.
        self._filling = False
        self._preview_queued = False
        self.rows = {}
        self.game_rows = {}
        #: Shell color, shader, core and favorite (issue 1087).
        self.settings_group = BulkSettingsGroup(win, self.roms, self.queue_preview)
        self.settings = self.settings_group.settings
        self.set_title(self.t("bulk_metadata.title"))
        self.set_content_width(920)
        self.set_content_height(720)
        self.connect("closed", self._on_closed)

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        header.set_show_end_title_buttons(False)
        header.set_show_start_title_buttons(False)
        header.set_title_widget(
            Adw.WindowTitle.new(
                self.t("bulk_metadata.title"), self.t("bulk_metadata.subtitle", count=len(self.roms))
            )
        )
        self.cancel_button = Gtk.Button(label=self.t("dialog.cancel"))
        self.cancel_button.connect("clicked", lambda _b: self.close())
        header.pack_start(self.cancel_button)
        self.apply_button = Gtk.Button(label=self.t("bulk_metadata.apply"))
        self.apply_button.add_css_class("suggested-action")
        self.apply_button.connect("clicked", lambda _b: self.confirm_apply())
        header.pack_end(self.apply_button)
        toolbar.add_top_bar(header)

        self.body = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self.body.append(self._scrolled(self._build_form(), FORM_WIDTH))
        self.body.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        self.body.append(self._scrolled(self._build_list(), -1, hexpand=True))
        toolbar.set_content(self.body)
        self.set_child(toolbar)

        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse(NARROW_BREAKPOINT))
        narrow.add_setter(self.body, "orientation", Gtk.Orientation.VERTICAL)
        self.add_breakpoint(narrow)

        for field in BULK_FIELDS:
            self._sync_row(field)
        self._sync_lookup_status()
        self.refresh_preview()

    # ----- building ---------------------------------------------------------
    @staticmethod
    def _scrolled(child, width, hexpand=False):
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_vexpand(True)
        scroller.set_hexpand(hexpand)
        if width > 0:
            scroller.set_size_request(width, -1)
        scroller.set_child(child)
        return scroller

    def _build_form(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)
        for side in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{side}")(18)
        box.append(self.settings_group.group)
        box.append(self._build_helpers())
        # The rating (issue 1082) and the play status (issue 1171): choices, not text.
        rating = Adw.PreferencesGroup()
        rating.add(self._field_row("rating"))
        rating.add(self._field_row("status"))
        box.append(rating)
        for group_id, title_key in GROUPS:
            box.append(self._build_group(group_id, title_key))
        return box

    def _build_helpers(self):
        group = Adw.PreferencesGroup(title=self.t("bulk_metadata.fill.title"))
        self.lookup_row = Adw.ActionRow(title=self.t("metadata.lookup.title"))
        self.lookup_row.set_use_markup(False)
        self.lookup_button = Gtk.Button(label=self.t("bulk_metadata.lookup.run"))
        self.lookup_button.set_valign(Gtk.Align.CENTER)
        self.lookup_button.connect("clicked", lambda _b: self.toggle_lookup())
        self.lookup_row.add_suffix(self.lookup_button)
        group.add(self.lookup_row)

        self.pattern_row = Adw.EntryRow(title=self.t("bulk_metadata.pattern.title"))
        self.pattern_row.set_show_apply_button(True)
        self.pattern_row.connect("apply", lambda _r: self.preview_pattern())
        self.pattern_clear = Gtk.Button.new_from_icon_name("window-close-symbolic")
        self.pattern_clear.add_css_class("flat")
        self.pattern_clear.set_valign(Gtk.Align.CENTER)
        self.pattern_clear.set_tooltip_text(self.t("bulk_metadata.pattern.clear"))
        self.pattern_clear.connect("clicked", lambda _b: self.clear_pattern())
        self.pattern_clear.set_visible(False)
        self.pattern_row.add_suffix(self.pattern_clear)
        group.add(self.pattern_row)

        self.pattern_status = Adw.ActionRow(subtitle=self.t("bulk_metadata.pattern.hint"))
        self.pattern_status.set_use_markup(False)
        self.pattern_status.add_css_class("property")
        group.add(self.pattern_status)
        return group

    def _build_group(self, group_id, title_key):
        groups = (GROUP_TITLE, GROUP_GAME) if group_id == GROUP_GAME else (group_id,)
        # The subtitle sits with the title in the details (issue 1086); here,
        # with no title to edit, it opens the Game group as before.
        fields = [name for name, group in FIELD_GROUPS if group in groups and name in BULK_FIELDS]
        group = Adw.PreferencesGroup(title=self.t(title_key))
        parent = group
        if group_id == GROUP_HACK:
            self.hack_expander = Adw.ExpanderRow(title=self.t("metadata.group.hack.row"))
            self.hack_expander.set_subtitle(self.t("metadata.group.hack.subtitle"))
            self.hack_expander.set_expanded(
                any(values.get(f) for values in self.edit.before.values() for f in fields)
            )
            group.add(self.hack_expander)
            parent = self.hack_expander
        for field in fields:
            row = self._field_row(field)
            (parent.add_row if parent is not group else parent.add)(row)
        return group

    def _field_row(self, field):
        if field in CHOICE_ROWS:
            row = CHOICE_ROWS[field](self.t)
        else:
            row = Adw.EntryRow(title=self.t(f"metadata.field.{field}"))
        shared = self.edit.shared(field)
        row.set_text("" if shared is MIXED else shared)
        row.note = Gtk.Label()
        row.note.add_css_class("dim-label")
        row.note.add_css_class("caption")
        row.add_suffix(row.note)
        row.clear_all = Gtk.Button.new_from_icon_name("list-remove-symbolic")
        row.clear_all.add_css_class("flat")
        row.clear_all.set_valign(Gtk.Align.CENTER)
        row.clear_all.set_tooltip_text(self.t("bulk_metadata.clear_all"))
        row.clear_all.connect("clicked", lambda _b, f=field: self.clear_field(f))
        row.add_suffix(row.clear_all)
        row.revert = Gtk.Button.new_from_icon_name("edit-undo-symbolic")
        row.revert.add_css_class("flat")
        row.revert.set_valign(Gtk.Align.CENTER)
        row.revert.set_tooltip_text(self.t("bulk_metadata.keep_each"))
        row.revert.connect("clicked", lambda _b, f=field: self.reset_field(f))
        row.add_suffix(row.revert)
        signal = "notify::selected" if field in CHOICE_ROWS else "changed"
        row.connect(signal, lambda r, *_a, f=field: self._on_field_changed(f, r))
        self.rows[field] = row
        return row

    def _build_list(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for side in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{side}")(18)
        heading = Gtk.Label(label=self.t("bulk_metadata.games"), xalign=0)
        heading.add_css_class("heading")
        box.append(heading)
        self.game_list = Gtk.ListBox()
        self.game_list.add_css_class("boxed-list")
        self.game_list.set_selection_mode(Gtk.SelectionMode.NONE)
        for rom in self.roms:
            row = Adw.ActionRow(title=display_text(display_title(rom, self.store)))
            row.set_use_markup(False)
            row.set_subtitle_lines(3)
            self.game_list.append(row)
            self.game_rows[str(rom["path"])] = row
        box.append(self.game_list)
        return box

    # ----- the form -----------------------------------------------------------
    def _set_row_text(self, field, text):
        self._filling = True
        try:
            self.rows[field].set_text(text)
        finally:
            self._filling = False

    def _on_field_changed(self, field, row):
        if self._filling:
            return
        text = clean_value(field, row.get_text())
        shared = self.edit.shared(field)
        if (shared is MIXED and not text) or text == shared:
            # Back where it started: each game keeps its own value.
            self.edit.reset_field(field)
        else:
            self.edit.set_field(field, text)
        self._sync_row(field)
        self.queue_preview()

    def clear_field(self, field):
        """Empty ``field`` in every game ("Clear for all games")."""
        self.edit.clear_field(field)
        self._set_row_text(field, "")
        self._sync_row(field)
        self.queue_preview()

    def reset_field(self, field):
        """Leave ``field`` as each game has it ("Keep each game's value")."""
        self.edit.reset_field(field)
        shared = self.edit.shared(field)
        self._set_row_text(field, "" if shared is MIXED else shared)
        self._sync_row(field)
        self.queue_preview()

    def _sync_row(self, field):
        row = self.rows[field]
        state = self.edit.field_state(field)
        mixed = self.edit.shared(field) is MIXED
        if state == STATE_CLEARED:
            note = self.t("bulk_metadata.cleared")
        elif state == STATE_UNTOUCHED and mixed:
            note = self.t("bulk_metadata.multiple")
        else:
            note = ""
        row.note.set_label(note)
        row.note.set_visible(bool(note))
        row.clear_all.set_visible(state == STATE_UNTOUCHED and mixed)
        row.revert.set_visible(state != STATE_UNTOUCHED)
        if state == STATE_UNTOUCHED:
            row.remove_css_class("accent")
        else:
            row.add_css_class("accent")

    # ----- from file name -------------------------------------------------------
    def preview_pattern(self):
        """Read every file name with the pattern typed; say how it went."""
        try:
            pattern = compile_pattern(self.pattern_row.get_text())
        except PatternError as exc:
            if exc.kind == ERROR_UNKNOWN:
                message = self.t("bulk_metadata.pattern.unknown", token=exc.token)
            else:
                message = self.t("bulk_metadata.pattern.empty")
            self.pattern_row.add_css_class("error")
            self.pattern_status.set_subtitle(message)
            self.edit.set_pattern(None)
            self.pattern_clear.set_visible(bool(self.pattern_row.get_text()))
            self.queue_preview()
            return False
        matched = self.edit.set_pattern(pattern)
        self.pattern_row.remove_css_class("error")
        self.pattern_status.set_subtitle(
            self.t("bulk_metadata.pattern.matches", matched=matched, total=len(self.roms))
        )
        self.pattern_clear.set_visible(True)
        self.queue_preview()
        return True

    def clear_pattern(self):
        self.pattern_row.set_text("")
        self.pattern_row.remove_css_class("error")
        self.pattern_status.set_subtitle(self.t("bulk_metadata.pattern.hint"))
        self.pattern_clear.set_visible(False)
        self.edit.set_pattern(None)
        self.queue_preview()

    # ----- the lookup -------------------------------------------------------------
    def _lookup_settings(self):
        return self.win.config_manager.get_cover_sync_settings()

    def _sync_lookup_status(self):
        reason = metadata_lookup.unavailable_reason(self._lookup_settings())
        # Clickable either way: when the lookup cannot run, the click opens
        # Settings where it is fixed, and the subtitle says what is missing.
        self.lookup_button.set_sensitive(True)
        self.lookup_row.set_subtitle(
            self.t(UNAVAILABLE_KEYS[reason]) if reason is not None else self.t("bulk_metadata.lookup.hint")
        )

    def toggle_lookup(self):
        if self._lookup_cancel is not None:
            self.stop_lookup()
            return False
        reason = metadata_lookup.unavailable_reason(self._lookup_settings())
        if reason is not None:
            prefs = open_unavailable_place(self.win, reason)
            if prefs is not None:
                # Back from Settings, the row says whether it can run now.
                prefs.connect("closed", self._on_settings_closed)
            return False
        return self.start_lookup()

    def _on_settings_closed(self, _prefs):
        if not self._closed:
            self._sync_lookup_status()

    def start_lookup(self):
        """Ask the game info sources about every selected game, off the UI thread.

        The answers fill each game's empty fields in the preview; they are
        written with the rest on Apply. The window's lookup and this one
        share the banner and the quota, so only one runs at a time.
        """
        controller = self.win.metadata
        if controller.running:
            self.win._toast(self.t("toast.metadata.busy"), timeout=4)
            return False
        cancel = threading.Event()
        self._lookup_cancel = cancel
        controller._lookup_cancel = cancel
        self._lookup_task = self.win.tasks.begin(
            TASK_KIND, self.t("status.metadata.progress"), on_cancel=cancel.set
        )
        self.lookup_button.set_label(self.t("bulk_metadata.lookup.stop"))
        self._show_progress(0, len(self.roms))
        logger.info("bulk metadata lookup start: games=%d", len(self.roms))
        self._run(self._lookup_worker, self._lookup_settings(), cancel)
        return True

    def stop_lookup(self):
        if self._lookup_cancel is not None:
            self._lookup_cancel.set()

    def _show_progress(self, done, total):
        if self._lookup_task is not None:
            self.win.tasks.update(self._lookup_task, done, total, self.t("status.metadata.progress"))
        if not self._closed:
            self.lookup_row.set_subtitle(self.t("bulk_metadata.lookup.progress", done=done, total=total))
        return False

    def _lookup_worker(self, settings, cancel):
        try:
            found, records, summary = metadata_lookup.fetch_many(
                self.roms,
                settings,
                store=self.edit.store,
                should_cancel=cancel.is_set,
                progress=lambda done, total: GLib.idle_add(self._show_progress, done, total),
            )
        except Exception:  # noqa: BLE001 - the banner must always finish
            logger.exception("bulk metadata lookup failed")
            found, records = {}, {}
            summary = {"found": 0, "total": len(self.roms), "cancelled": False, "problem": None}
        GLib.idle_add(self._on_lookup_done, found, summary, records)

    def _on_lookup_done(self, found, summary, records=None):
        self.win.tasks.finish(self._lookup_task)
        self._lookup_task = None
        self._lookup_cancel = None
        self.win.metadata._lookup_cancel = None
        if not summary.get("cancelled"):
            self.win._toast_screenscraper_problem(summary.get("problem"))
        if self._closed:
            return False
        self.lookup_button.set_label(self.t("bulk_metadata.lookup.run"))
        self.edit.set_lookup(found, records)
        self.lookup_row.set_subtitle(
            self.t("bulk_metadata.lookup.done", found=summary.get("found", 0), total=summary.get("total", 0))
        )
        self.queue_preview()
        return False

    # ----- the preview ----------------------------------------------------------
    def queue_preview(self):
        """Redraw the preview once, after the edits of this turn."""
        if not self._preview_queued:
            self._preview_queued = True
            GLib.idle_add(self.refresh_preview)

    def _change_text(self, field, old, new):
        empty = self.t("bulk_metadata.empty_value")
        if field == "status":
            # The id is stored; the user reads the status's name.
            old = self.t(play_status.label_key(old)) if old else ""
            new = self.t(play_status.label_key(new)) if new else ""
        return self.t(
            "bulk_metadata.change",
            field=self.t(f"metadata.field.{field}"),
            old=old or empty,
            new=new or empty,
        )

    def refresh_preview(self):
        self._preview_queued = False
        if self._closed:
            return False
        for path, row in self.game_rows.items():
            lines = [self._change_text(*change) for change in self.edit.changes(path)]
            lines.extend(self.settings_group.change_lines(path))
            if self.edit.pattern_missed(path):
                lines.append(self.t("bulk_metadata.pattern.no_match"))
            row.set_subtitle(" · ".join(lines) if lines else self.t("bulk_metadata.no_changes"))
        games, _fields = self.summary()
        self.apply_button.set_sensitive(games > 0)
        return False

    def summary(self):
        """``(games, changes)`` over the metadata and the game settings."""
        changed = 0
        total = 0
        for path in self.edit.paths:
            count = len(self.edit.changes(path)) + len(self.settings.changes(path))
            changed += 1 if count else 0
            total += count
        return changed, total

    # ----- applying -------------------------------------------------------------
    def confirm_apply(self):
        games, fields = self.summary()
        if not games:
            return None
        dialog = Adw.AlertDialog(
            heading=self.t("bulk_metadata.confirm.heading", games=games),
            body=self.t("bulk_metadata.confirm.body", fields=fields),
        )
        dialog.add_response("cancel", self.t("dialog.cancel"))
        dialog.add_response("apply", self.t("bulk_metadata.apply"))
        dialog.set_response_appearance("apply", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("apply")
        dialog.set_close_response("cancel")
        dialog.connect("response", self._on_confirm_response)
        dialog.present(self)
        return dialog

    def _on_confirm_response(self, _dialog, response):
        if response != "apply":
            return
        self.win.metadata.apply_bulk(
            self.edit, settings=self.settings, access=self.settings_group.access
        )
        self.close()

    def _on_closed(self, _dialog):
        self._closed = True
        self.stop_lookup()
