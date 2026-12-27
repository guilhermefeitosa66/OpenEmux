"""Smart playlists in the window (issue 1170): their games, their editor, and
keeping their page current.

The rules and their matching live in :mod:`openemux.core.smart_collections`,
the storage in :class:`openemux.core.collections.CollectionManager`. This
module gathers what the rules read from the running window -- the library,
the play history, the metadata, the favorites, the achievements -- and owns
the editor dialog, "Convert to regular playlist" and the refresh of a smart
page when the data under it changes.

A smart playlist is a collection in every other respect: its scope is
``col:<slug>``, so the sidebar, the page cache, Big Picture and the MCP
server reach it through the paths every playlist takes.
"""

import logging
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk

from openemux.core import smart_collections as smart
from openemux.core.collections import KIND_LIST
from openemux.core.scraper import COVER_ART
from openemux.core.systems import get_system_display_name
from openemux.ui.scopes import collection_scope, collection_slug, is_collection_scope

logger = logging.getLogger(__name__)

#: The editor's widest content, as the other editing dialogs.
DIALOG_WIDTH = 620
DIALOG_HEIGHT = 640

#: The spin buttons' range: play counts, minutes, years, percent all fit.
NUMBER_MAX = 100000


class SmartPlaylists:
    """The window's side of smart playlists: one per window."""

    def __init__(self, win):
        self.win = win
        self._refresh_pending = False

    # ----- what the rules read ------------------------------------------------
    def library_roms(self):
        """Every game the library lists, console by console: a hidden one
        (issue 1459) matches no rules and takes no place in a limit."""
        roms = []
        for console in self.win.visible_consoles:
            roms.extend(self.win.roms_for_console(console))
        return self.win.hidden_games.listed(roms)

    def achievements_on(self):
        achievements = getattr(self.win, "achievements", None)
        return achievements is not None and achievements.enabled()

    def facts(self):
        """A snapshot of what the rules read, for one evaluation."""
        win = self.win
        manager = win.collection_manager
        collections = {slug: manager.paths(slug) for slug in manager.list_slugs(KIND_LIST)}
        return smart.SmartFacts(
            favorites=win.playlist_manager.list_favorite_paths(),
            states_dir_for=win.config_manager.get_console_states_dir,
            has_artwork=lambda rom: win._has_local_cover(rom, COVER_ART),
            history=win.play_history,
            metadata=win.game_metadata,
            achievement_progress=win.achievements.progress_for if self.achievements_on() else None,
            core_for=lambda path: win.config_manager.get_rom_core_override(path) or "",
            collections=collections,
            dump_status=win.identity.dump_status,
        )

    def resolve(self, slug, definition, roms=None, facts=None):
        """The games a smart playlist holds now: the manager's resolver."""
        roms = self.library_roms() if roms is None else roms
        facts = self.facts() if facts is None else facts
        return smart.evaluate(roms, definition, facts, seed=slug)

    # ----- the choices of the editor --------------------------------------------
    def console_choices(self):
        return [(console, get_system_display_name(console)) for console in self.win.visible_consoles]

    def collection_choices(self):
        manager = self.win.collection_manager
        return [
            (entry["slug"], entry["name"])
            for entry in manager.list_collections()
            if entry["kind"] == KIND_LIST
        ]

    def core_choices(self, roms):
        """The console's own core, then every core a game was set to use."""
        config = self.win.config_manager
        cores = sorted({config.get_rom_core_override(rom.get("path", "")) or "" for rom in roms} - {""})
        catalog = self.win.core_catalog
        # Named as every other core picker names them (issue 1405).
        return [("", self.win.t("smart.core.default"))] + [
            (core, catalog.label_for(Path(core).name)) for core in cores
        ]

    def dump_choices(self):
        """The dump check's answers (issue 1272), as the Table's Dump cell says them."""
        return [(value, self.win.t(f"identity.cell.{value}")) for value in smart.DUMP_VALUES]

    def genres(self, roms):
        return smart.genres(roms, self.win.game_metadata)

    # ----- changing them -----------------------------------------------------------
    def open_editor(self, slug=None):
        """The rule editor: a new smart playlist, or ``slug``'s rules."""
        dialog = SmartPlaylistDialog(self, slug)
        dialog.present(self.win)
        return dialog

    def create(self, name, definition, select=True):
        """Make a smart playlist, and go to it when ``select``.

        Raises ``ValueError`` for the name. An agent's (issue 1031) does not
        move the user, as its other collection tools do not.
        """
        win = self.win
        slug = win.collection_manager.create_smart(name, definition)
        win.sidebar.rebuild(win.visible_consoles)
        win.pages.ensure_collection_page(slug)
        win._toast(win.t("smart.toast.created", name=name))
        if select:
            win.sidebar.select(collection_scope(slug))
        else:
            win.sidebar.reselect_current()
        return slug

    def update(self, slug, name, definition):
        """New rules (and maybe a new name) for ``slug``. ``ValueError`` for the name."""
        win = self.win
        if name != (win.collection_manager.get_name(slug) or ""):
            win.rename_collection(slug, name)
        win.collection_manager.set_rules(slug, definition)
        self.reload(slug)

    def reload(self, slug):
        """Re-read ``slug``'s page when it is the one on screen."""
        win = self.win
        if win.current_console == collection_scope(slug):
            win.pages.ensure_collection_loaded(slug)
        win._notify_big_picture_library()

    def confirm_convert(self, slug):
        """Ask before freezing ``slug`` into a regular playlist: it cannot be undone."""
        win = self.win
        name = win.collection_manager.get_name(slug) or ""
        dialog = Adw.AlertDialog(
            heading=win.t("smart.convert.heading", name=name),
            body=win.t("smart.convert.body"),
        )
        dialog.add_response("cancel", win.t("dialog.cancel"))
        dialog.add_response("convert", win.t("smart.convert.confirm"))
        dialog.set_response_appearance("convert", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.connect("response", lambda _d, response: response == "convert" and self.convert(slug))
        dialog.present(win)
        return dialog

    def convert(self, slug):
        """Keep today's games as a regular playlist; the rules are gone."""
        win = self.win
        name = win.collection_manager.get_name(slug) or ""
        count = win.collection_manager.convert_to_list(slug)
        win.sidebar.rebuild(win.visible_consoles)
        win.sidebar.reselect_current()
        self.reload(slug)
        key = "smart.toast.converted.one" if count == 1 else "smart.toast.converted"
        win._toast(win.t(key, name=name, count=count))
        return count

    # ----- keeping the page current ------------------------------------------------
    def refresh(self):
        """The data under the smart playlists changed: the one on screen follows.

        Coalesced into one idle callback, so a bulk edit or a burst of
        changes re-evaluates once. Other smart pages are evaluated again when
        they are next opened, which every navigation does.
        """
        scope = self.win.current_console
        if not is_collection_scope(scope) or not self.win.collection_manager.is_smart(collection_slug(scope)):
            return False
        if not self._refresh_pending:
            self._refresh_pending = True
            GLib.idle_add(self._run_refresh)
        return True

    def _run_refresh(self):
        self._refresh_pending = False
        scope = self.win.current_console
        if is_collection_scope(scope) and self.win.collection_manager.is_smart(collection_slug(scope)):
            self.win.pages.ensure_collection_loaded(collection_slug(scope))
        return False


def _string_dropdown(labels, selected=0):
    dropdown = Gtk.DropDown.new_from_strings(list(labels))
    dropdown.set_valign(Gtk.Align.CENTER)
    if labels:
        dropdown.set_selected(max(0, min(selected, len(labels) - 1)))
    return dropdown


def _spin(value, low=0, high=NUMBER_MAX):
    spin = Gtk.SpinButton.new_with_range(low, high, 1)
    spin.set_valign(Gtk.Align.CENTER)
    spin.set_numeric(True)
    spin.set_value(value)
    return spin


class RuleRow(Adw.PreferencesRow):
    """One rule: field, operator, value, and a button to remove it."""

    def __init__(self, dialog, rule):
        super().__init__()
        self.dialog = dialog
        self.t = dialog.t
        self.rule = dict(rule)
        self.set_activatable(False)
        self.fields = dialog.fields
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        for side in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{side}")(8)
        self.set_child(box)

        field_id, op = self.rule.get("field"), self.rule.get("op")
        self.unknown = field_id not in [field.id for field in self.fields] or (
            op is not None and op not in smart.field_ops(field_id)
        )
        if self.unknown:
            # A rule from a newer OpenEmux, or on achievements while they are
            # off: shown, kept, never edited here.
            label = Gtk.Label(label=self.t("smart.rule.unknown"), xalign=0.0, hexpand=True)
            label.add_css_class("dim-label")
            box.append(label)
            self.field_dropdown = self.op_dropdown = None
        else:
            ids = [field.id for field in self.fields]
            self.field_dropdown = _string_dropdown(
                [self.t(f"smart.field.{field_id}") for field_id in ids],
                ids.index(self.rule["field"]) if self.rule.get("field") in ids else 0,
            )
            self.field_dropdown.connect("notify::selected", self._on_field_changed)
            box.append(self.field_dropdown)
            self.op_dropdown = _string_dropdown([])
            self.op_dropdown.connect("notify::selected", self._on_op_changed)
            box.append(self.op_dropdown)
        self.value_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, hexpand=True)
        box.append(self.value_box)

        self.remove_button = Gtk.Button.new_from_icon_name("list-remove-symbolic")
        self.remove_button.set_valign(Gtk.Align.CENTER)
        self.remove_button.add_css_class("flat")
        self.remove_button.set_tooltip_text(self.t("smart.rule.remove"))
        self.remove_button.connect("clicked", lambda _b: dialog.remove_rule(self))
        box.append(self.remove_button)
        self._syncing = False
        if not self.unknown:
            self.rule["field"] = ids[self.field_dropdown.get_selected()]
            self._sync_ops()

    # ----- the parts ------------------------------------------------------------
    def field_id(self):
        return self.rule.get("field")

    def ops(self):
        return smart.field_ops(self.field_id())

    def _sync_ops(self):
        """The operators of the field, keeping the current one when it still applies."""
        self._syncing = True
        ops = self.ops()
        current = self.rule.get("op")
        self.op_dropdown.set_model(Gtk.StringList.new([self.t(f"smart.op.{op}") for op in ops]))
        index = ops.index(current) if current in ops else 0
        self.op_dropdown.set_selected(index)
        self.rule["op"] = ops[index]
        self._syncing = False
        self._build_value()

    def _on_field_changed(self, dropdown, _pspec):
        field = self.fields[dropdown.get_selected()]
        if field.id == self.rule.get("field"):
            return
        self.rule = {"field": field.id}
        self._sync_ops()
        self.dialog.rules_changed()

    def _on_op_changed(self, dropdown, _pspec):
        if self._syncing:
            return
        op = self.ops()[dropdown.get_selected()]
        if op == self.rule.get("op"):
            return
        old_op = self.rule.get("op")
        self.rule["op"] = op
        kind = smart.FIELDS_BY_ID[self.field_id()].kind
        same_shape = kind in (smart.TEXT, smart.CHOICE) or {old_op, op} <= {smart.BEFORE, smart.AFTER}
        if not same_shape:
            # A count of days is no date, nor one number a range: start over.
            # Text, a list of choices and a date carry over ("contains" to
            # "is" keeps what was typed, "any of" to "none of" what was ticked).
            self.rule.pop("value", None)
            self.rule.pop("unit", None)
        self._build_value()
        self.dialog.rules_changed()

    def _set(self, key, value):
        self.rule[key] = value
        self.dialog.rules_changed()

    def _build_value(self):
        """The value widget the field and operator need."""
        while child := self.value_box.get_first_child():
            self.value_box.remove(child)
        self.value_widgets = []
        field = smart.FIELDS_BY_ID[self.field_id()]
        op = self.rule["op"]
        if op in smart.VALUELESS_OPS:
            self.rule.pop("value", None)
            self.rule.pop("unit", None)
            return
        if field.kind == smart.TEXT:
            entry = Gtk.Entry(hexpand=True, valign=Gtk.Align.CENTER)
            entry.set_text(str(self.rule.get("value") or ""))
            entry.connect("changed", lambda e: self._set("value", e.get_text()))
            self._add(entry)
        elif field.kind == smart.NUMBER:
            self._build_number(op)
        elif field.kind == smart.DATE:
            self._build_date(op)
        else:
            self._build_choice(field)

    def _add(self, widget):
        self.value_box.append(widget)
        self.value_widgets.append(widget)

    def _build_number(self, op):
        value = self.rule.get("value")
        if op == smart.BETWEEN:
            low, high = value if isinstance(value, list) and len(value) == 2 else (0, 0)
            low_spin, high_spin = _spin(low), _spin(high)

            def changed(_spin_button):
                self._set("value", [int(low_spin.get_value()), int(high_spin.get_value())])

            low_spin.connect("value-changed", changed)
            high_spin.connect("value-changed", changed)
            self._add(low_spin)
            self._add(Gtk.Label(label="–"))
            self._add(high_spin)
            self.rule["value"] = [int(low_spin.get_value()), int(high_spin.get_value())]
            return
        spin = _spin(value if isinstance(value, (int, float)) else 0)
        spin.connect("value-changed", lambda s: self._set("value", int(s.get_value())))
        self._add(spin)
        self.rule["value"] = int(spin.get_value())

    def _build_date(self, op):
        if op in (smart.IN_LAST, smart.NOT_IN_LAST):
            value = self.rule.get("value")
            spin = _spin(value if isinstance(value, (int, float)) else 30)
            unit = self.rule.get("unit") if self.rule.get("unit") in smart.UNITS else "days"
            units = _string_dropdown(
                [self.t(f"smart.unit.{name}") for name in smart.UNITS], smart.UNITS.index(unit)
            )
            spin.connect("value-changed", lambda s: self._set("value", int(s.get_value())))
            units.connect("notify::selected", lambda d, _p: self._set("unit", smart.UNITS[d.get_selected()]))
            self._add(spin)
            self._add(units)
            self.rule["value"] = int(spin.get_value())
            self.rule["unit"] = unit
            return
        entry = Gtk.Entry(hexpand=True, valign=Gtk.Align.CENTER)
        entry.set_placeholder_text(self.t("smart.date.placeholder"))
        entry.set_text(str(self.rule.get("value") or ""))
        entry.connect("changed", lambda e: self._set("value", e.get_text().strip()))
        self._add(entry)

    def _build_choice(self, field):
        choices = list(self.dialog.choices(field.id))
        chosen = set(self.rule.get("value") or ())
        # A saved value the library does not offer right now (a console with
        # no games today, a deleted playlist) stays ticked, so opening the
        # editor to rename never drops it from the rules.
        offered = {value for value, _label in choices}
        choices += [
            (value, self._choice_label(field.id, value))
            for value in self.rule.get("value") or ()
            if value not in offered
        ]
        button = Gtk.MenuButton(hexpand=True, valign=Gtk.Align.CENTER)
        popover = Gtk.Popover()
        list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        for side in ("top", "bottom", "start", "end"):
            getattr(list_box, f"set_margin_{side}")(6)
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_propagate_natural_height(True)
        scroller.set_max_content_height(320)
        scroller.set_child(list_box)
        popover.set_child(scroller)
        button.set_popover(popover)
        self.checks = {}
        for value, label in choices:
            check = Gtk.CheckButton(label=label, active=value in chosen)
            check.connect("toggled", lambda _c: self._on_choice_toggled(button))
            list_box.append(check)
            self.checks[value] = check
        if not choices:
            empty = Gtk.Label(label=self.t("smart.choice.none"))
            empty.add_css_class("dim-label")
            list_box.append(empty)
        self._add(button)
        self._sync_choice_label(button)

    @staticmethod
    def _choice_label(field_id, value):
        """The label of a saved choice the editor does not offer any more."""
        if field_id == "console":
            return get_system_display_name(value)
        if field_id == "core":
            return Path(value).stem
        return str(value)

    def _chosen(self):
        return [value for value, check in self.checks.items() if check.get_active()]

    def _on_choice_toggled(self, button):
        self._sync_choice_label(button)
        self._set("value", self._chosen())

    def _sync_choice_label(self, button):
        chosen = self._chosen()
        labels = [check.get_label() for check in self.checks.values() if check.get_active()]
        if not chosen:
            button.set_label(self.t("smart.choice.pick"))
        elif len(chosen) <= 2:
            button.set_label(", ".join(labels))
        else:
            button.set_label(self.t("smart.choice.many", count=len(chosen)))
        self.rule["value"] = chosen


class SmartPlaylistDialog(Adw.Dialog):
    """The rule editor (issue 1170): name, match, rules, limit, a live count."""

    def __init__(self, controller, slug=None):
        super().__init__()
        self.controller = controller
        self.win = controller.win
        self.t = self.win.t
        self.slug = slug
        manager = self.win.collection_manager
        definition = manager.rules(slug) if slug is not None else None
        self.editing = definition is not None
        definition = definition or {"match": smart.MATCH_ALL, "rules": []}

        # One snapshot of the library for every count while the dialog is up.
        self.roms = controller.library_roms()
        self.facts = controller.facts()
        achievements = controller.achievements_on()
        self.fields = smart.available_fields(achievements)
        self.templates = smart.available_templates(achievements)
        self._choices = {}
        self._auto_name = ""
        self.rule_rows = []

        title = self.t("smart.edit.title" if self.editing else "smart.new.title")
        self.set_title(title)
        self.set_content_width(DIALOG_WIDTH)
        self.set_content_height(DIALOG_HEIGHT)

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        header.set_show_end_title_buttons(False)
        header.set_show_start_title_buttons(False)
        self.cancel_button = Gtk.Button(label=self.t("dialog.cancel"))
        self.cancel_button.connect("clicked", lambda _b: self.close())
        header.pack_start(self.cancel_button)
        self.save_button = Gtk.Button(label=self.t("smart.save"))
        self.save_button.add_css_class("suggested-action")
        self.save_button.connect("clicked", lambda _b: self.save())
        header.pack_end(self.save_button)
        toolbar.add_top_bar(header)

        page = Adw.PreferencesPage()
        toolbar.set_content(page)
        self.set_child(toolbar)

        top = Adw.PreferencesGroup(description=self.t("smart.description"))
        page.add(top)
        self.template_row = None
        self.genre_row = None
        if not self.editing:
            labels = [self.t("smart.template.blank")] + [
                self.t(f"smart.template.{template.id}") for template in self.templates
            ]
            self.template_row = Adw.ComboRow(title=self.t("smart.start_from"), model=Gtk.StringList.new(labels))
            self.template_row.connect("notify::selected", self._on_template_changed)
            top.add(self.template_row)
            self.genre_list = controller.genres(self.roms)
            self.genre_row = Adw.ComboRow(
                title=self.t("smart.field.genre"),
                model=Gtk.StringList.new(
                    [self.t("smart.genre.option", genre=name, count=count) for name, count in self.genre_list]
                    or [self.t("smart.genre.none")]
                ),
            )
            self.genre_row.set_visible(False)
            self.genre_row.connect("notify::selected", self._on_genre_changed)
            top.add(self.genre_row)
        self.name_row = Adw.EntryRow(title=self.t("smart.name"))
        self.name_row.set_text(manager.get_name(slug) or "" if self.editing else "")
        self.name_row.connect("changed", lambda _r: self._sync_state())
        top.add(self.name_row)

        self.rules_group = Adw.PreferencesGroup(title=self.t("smart.rules"))
        self.add_button = Gtk.Button.new_from_icon_name("list-add-symbolic")
        self.add_button.add_css_class("flat")
        self.add_button.set_tooltip_text(self.t("smart.rule.add"))
        self.add_button.connect("clicked", lambda _b: self.add_rule())
        self.rules_group.set_header_suffix(self.add_button)
        page.add(self.rules_group)
        self.match_row = Adw.ComboRow(
            title=self.t("smart.match"),
            model=Gtk.StringList.new([self.t(f"smart.match.{match}") for match in smart.MATCHES]),
        )
        self.match_row.connect("notify::selected", lambda *_a: self.rules_changed())
        self.rules_group.add(self.match_row)

        limit_group = Adw.PreferencesGroup()
        page.add(limit_group)
        self.limit_row = Adw.ExpanderRow(title=self.t("smart.limit"), show_enable_switch=True)
        self.limit_row.set_subtitle(self.t("smart.limit.subtitle"))
        self.limit_row.connect("notify::enable-expansion", lambda *_a: self.rules_changed())
        self.limit_count_row = Adw.SpinRow.new_with_range(1, smart.MAX_LIMIT, 1)
        self.limit_count_row.set_title(self.t("smart.limit.count"))
        self.limit_count_row.set_value(25)
        self.limit_count_row.connect("notify::value", lambda *_a: self.rules_changed())
        self.limit_row.add_row(self.limit_count_row)
        self.limit_by_row = Adw.ComboRow(
            title=self.t("smart.limit.by"),
            model=Gtk.StringList.new([self.t(f"smart.limit.{by}") for by in smart.LIMIT_ORDERS]),
        )
        self.limit_by_row.connect("notify::selected", lambda *_a: self.rules_changed())
        self.limit_row.add_row(self.limit_by_row)
        limit_group.add(self.limit_row)

        self.count_label = Gtk.Label(xalign=0.0)
        self.count_label.add_css_class("dim-label")
        self.count_label.set_margin_start(12)
        count_group = Adw.PreferencesGroup()
        count_group.add(self.count_label)
        page.add(count_group)

        self.load_definition(definition)

    # ----- the definition ------------------------------------------------------------
    def load_definition(self, definition):
        """Show ``definition``: the match, a row per rule, the limit."""
        self._loading = True
        self.match_row.set_selected(smart.MATCHES.index(definition.get("match", smart.MATCH_ALL)))
        for row in list(self.rule_rows):
            self.rules_group.remove(row)
        self.rule_rows = []
        for rule in definition.get("rules") or []:
            self._append_rule_row(rule)
        if not self.rule_rows:
            self._append_rule_row({"field": self.fields[0].id})
        limit = definition.get("limit")
        self.limit_row.set_enable_expansion(limit is not None)
        if limit is not None:
            self.limit_count_row.set_value(limit["count"])
            self.limit_by_row.set_selected(smart.LIMIT_ORDERS.index(limit["by"]))
        self._loading = False
        self.rules_changed()

    def definition(self):
        """What the editor shows, as a definition."""
        definition = {
            "match": smart.MATCHES[self.match_row.get_selected()],
            "rules": [dict(row.rule) for row in self.rule_rows],
        }
        if self.limit_row.get_enable_expansion():
            definition["limit"] = {
                "count": int(self.limit_count_row.get_value()),
                "by": smart.LIMIT_ORDERS[self.limit_by_row.get_selected()],
            }
        return definition

    def choices(self, field_id):
        """``[(value, label)]`` a choice field offers."""
        if field_id not in self._choices:
            if field_id == "console":
                self._choices[field_id] = self.controller.console_choices()
            elif field_id == "collection":
                self._choices[field_id] = self.controller.collection_choices()
            elif field_id == "dump":
                self._choices[field_id] = self.controller.dump_choices()
            else:
                self._choices[field_id] = self.controller.core_choices(self.roms)
        return self._choices[field_id]

    # ----- rules ----------------------------------------------------------------------
    def _append_rule_row(self, rule):
        row = RuleRow(self, rule)
        self.rules_group.add(row)
        self.rule_rows.append(row)
        return row

    def add_rule(self):
        row = self._append_rule_row({"field": self.fields[0].id})
        self.rules_changed()
        return row

    def remove_rule(self, row):
        self.rules_group.remove(row)
        self.rule_rows.remove(row)
        self.rules_changed()

    def rules_changed(self):
        """Any edit: the count and the Save button follow."""
        if getattr(self, "_loading", False):
            return
        definition = self.definition()
        if smart.is_savable(definition):
            count = len(smart.evaluate(self.roms, definition, self.facts, seed=self.slug or ""))
            self.count_label.set_label(self.t("smart.count.one" if count == 1 else "smart.count", count=count))
        else:
            self.count_label.set_label(self.t("smart.count.incomplete"))
        for row in self.rule_rows:
            row.remove_button.set_sensitive(len(self.rule_rows) > 1)
        self._sync_state()

    def _sync_state(self):
        name = self.name_row.get_text().strip()
        self.save_button.set_sensitive(bool(name) and smart.is_savable(self.definition()))

    # ----- templates ------------------------------------------------------------------
    def _on_template_changed(self, row, _pspec):
        index = row.get_selected()
        template = self.templates[index - 1] if index > 0 else None
        is_genre = template is not None and template.id == smart.TEMPLATE_GENRE
        self.genre_row.set_visible(is_genre)
        if template is None:
            self.load_definition({"match": smart.MATCH_ALL, "rules": []})
            self._set_auto_name("")
            return
        if is_genre:
            self._apply_genre()
            return
        self.load_definition(smart.template_definition(template.id))
        self._set_auto_name(self.t(f"smart.template.{template.id}"))

    def _on_genre_changed(self, _row, _pspec):
        if self.genre_row.get_visible():
            self._apply_genre()

    def _apply_genre(self):
        genre = ""
        if self.genre_list:
            genre = self.genre_list[self.genre_row.get_selected()][0]
        self.load_definition(smart.template_definition(smart.TEMPLATE_GENRE, genre))
        self._set_auto_name(genre)

    def _set_auto_name(self, name):
        """Name it after the template, unless the user typed a name of their own."""
        current = self.name_row.get_text().strip()
        if not current or current == self._auto_name:
            self.name_row.set_text(name)
        self._auto_name = name

    # ----- saving -----------------------------------------------------------------------
    def save(self):
        name = self.name_row.get_text().strip()
        definition = smart.parse_definition(self.definition())
        if not name or not smart.is_savable(definition):
            return False
        try:
            if self.editing:
                self.controller.update(self.slug, name, definition)
            else:
                self.slug = self.controller.create(name, definition)
        except ValueError:
            self.name_row.add_css_class("error")
            self.win._toast(self.t("collections.toast.invalid"), timeout=4)
            return False
        self.close()
        return True
