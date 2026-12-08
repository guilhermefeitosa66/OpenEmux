"""A game's cheats (issue 1042): the list, its editor, import and export.

Reached from the Game details' "Cheats" row. "Find codes…" pushes the codes
libretro's cheat database has for the game (issue 1214, ``cheat_codes``). Every change is saved at once
through :class:`openemux.core.cheats.CheatStore`; the launcher hands the
enabled ones to RetroArch the next time the game starts. While
RetroAchievements hardcore is in effect they are left out of the launch, and
the banner at the top says so.
"""

import logging

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk, Pango

from openemux.core import cheats, retroachievements
from openemux.core.systems import get_system_display_name

logger = logging.getLogger(__name__)


def cht_filters(name):
    """The ``Gtk.FileDialog`` filter list for ``.cht`` files, and its default."""
    cht_filter = Gtk.FileFilter()
    cht_filter.set_name(name)
    cht_filter.add_pattern("*.cht")
    cht_filter.add_pattern("*.CHT")
    filters = Gio.ListStore.new(Gtk.FileFilter)
    filters.append(cht_filter)
    return filters, cht_filter


def summary(t, store, rom_path):
    """The Game details row's subtitle: how many cheats, how many on."""
    total, enabled = store.counts(rom_path)
    if not total:
        return t("cheats.summary.none")
    if not enabled:
        return t("cheats.summary.off", count=total)
    return t("cheats.summary.enabled", count=enabled)


class CheatsDialog(Adw.Dialog):
    def __init__(self, win, rom):
        super().__init__()
        self.win = win
        self.rom = rom
        self.t = win.t
        self.store = win.config_manager.cheats
        self.set_title(self.t("cheats.title"))
        self.set_content_width(480)
        self.set_content_height(560)

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        header.set_title_widget(Adw.WindowTitle.new(self.t("cheats.title"), rom.get("name", "")))
        self.add_button = Gtk.Button.new_from_icon_name("list-add-symbolic")
        self.add_button.set_tooltip_text(self.t("cheats.add"))
        self.add_button.connect("clicked", lambda _b: self.open_editor())
        header.pack_start(self.add_button)
        self.find_button = Gtk.Button.new_from_icon_name("system-search-symbolic")
        self.find_button.set_tooltip_text(self.t("cheats.find"))
        self.find_button.connect("clicked", lambda _b: self.open_codes())
        header.pack_start(self.find_button)
        self.menu_button = Gtk.MenuButton(icon_name="view-more-symbolic")
        self.menu_button.set_tooltip_text(self.t("cheats.menu"))
        menu = Gio.Menu()
        menu.append(self.t("cheats.import"), "cheats.import")
        menu.append(self.t("cheats.export"), "cheats.export")
        self.menu_button.set_menu_model(menu)
        header.pack_end(self.menu_button)
        toolbar.add_top_bar(header)

        actions = Gio.SimpleActionGroup()
        self.import_action = Gio.SimpleAction.new("import", None)
        self.import_action.connect("activate", lambda *_a: self.choose_import())
        actions.add_action(self.import_action)
        self.export_action = Gio.SimpleAction.new("export", None)
        self.export_action.connect("activate", lambda *_a: self.choose_export())
        actions.add_action(self.export_action)
        self.insert_action_group("cheats", actions)

        # Hardcore and cheats cannot be on together: say why nothing applies.
        self.banner = Adw.Banner(title=self.t("cheats.hardcore"))
        # Its button opens Settings where hardcore mode is turned off.
        self.banner.set_button_label(self.t("toast.screenscraper.open_prefs"))
        self.banner.connect("button-clicked", lambda _b: self._open_hardcore_setting())
        self._sync_banner()
        toolbar.add_top_bar(self.banner)

        self.stack = Gtk.Stack()
        toolbar.set_content(self.stack)
        # The list, and the codes pages pushed over it; the toasts show over
        # whichever is on top.
        self.nav = Adw.NavigationView()
        self.nav.add(Adw.NavigationPage(child=toolbar, title=self.t("cheats.title"), tag="cheats"))
        self.toasts = Adw.ToastOverlay()
        self.toasts.set_child(self.nav)
        self.set_child(self.toasts)

        self.empty_page = self._build_empty()
        self.stack.add_named(self.empty_page, "empty")
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_vexpand(True)
        clamp = Adw.Clamp()
        clamp.set_maximum_size(560)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for side in ("top", "bottom", "start", "end"):
            getattr(body, f"set_margin_{side}")(18)
        description = Gtk.Label(label=self.t("cheats.description"))
        description.set_wrap(True)
        description.set_xalign(0.0)
        description.add_css_class("dim-label")
        body.append(description)
        self.list_box = Gtk.ListBox()
        self.list_box.set_selection_mode(Gtk.SelectionMode.NONE)
        self.list_box.add_css_class("boxed-list")
        body.append(self.list_box)
        clamp.set_child(body)
        scroller.set_child(clamp)
        self.stack.add_named(scroller, "list")
        self.rows = []
        self.refresh()

    # ----- the pages --------------------------------------------------------
    def _sync_banner(self, *_args):
        store = getattr(self.win.config_manager, "achievements", None)
        self.banner.set_revealed(retroachievements.hardcore_in_effect(store))

    def _open_hardcore_setting(self):
        prefs = self.win._open_preferences(place="hardcore")
        if prefs is not None:
            # Back from Settings, the banner says whether it still applies.
            prefs.connect("closed", self._sync_banner)

    def _build_empty(self):
        page = Adw.StatusPage(
            icon_name="applications-games-symbolic",
            title=self.t("cheats.empty.title"),
            description=self.t("cheats.empty.description"),
        )
        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        buttons.set_halign(Gtk.Align.CENTER)
        self.empty_add_button = Gtk.Button(label=self.t("cheats.add"))
        self.empty_add_button.add_css_class("pill")
        self.empty_add_button.add_css_class("suggested-action")
        self.empty_add_button.connect("clicked", lambda _b: self.open_editor())
        buttons.append(self.empty_add_button)
        self.empty_import_button = Gtk.Button(label=self.t("cheats.import.short"))
        self.empty_import_button.add_css_class("pill")
        self.empty_import_button.connect("clicked", lambda _b: self.choose_import())
        buttons.append(self.empty_import_button)
        self.empty_find_button = Gtk.Button(label=self.t("cheats.find"))
        self.empty_find_button.add_css_class("pill")
        self.empty_find_button.connect("clicked", lambda _b: self.open_codes())
        buttons.append(self.empty_find_button)
        page.set_child(buttons)
        return page

    def cheats(self):
        return self.store.get(self.rom["path"])

    def save(self, cheat_list):
        self.store.set(self.rom["path"], cheat_list)
        self.refresh()

    def refresh(self):
        """Rebuild the rows from the store (never from a row's own signal)."""
        for row in self.rows:
            self.list_box.remove(row)
        self.rows = []
        cheat_list = self.cheats()
        for index, cheat in enumerate(cheat_list):
            row = self._build_row(index, cheat, len(cheat_list))
            self.list_box.append(row)
            self.rows.append(row)
        self.stack.set_visible_child_name("list" if cheat_list else "empty")
        self.export_action.set_enabled(bool(cheat_list))

    def _build_row(self, index, cheat, count):
        row = Adw.ActionRow(title=GLib.markup_escape_text(cheat["name"]), activatable=True)
        row.set_subtitle(GLib.markup_escape_text(" + ".join(cheat["codes"])))
        row.set_subtitle_lines(1)
        row.add_css_class("cheat-row")
        row.index = index
        switch = Gtk.Switch(active=cheat["enabled"], valign=Gtk.Align.CENTER)
        switch.update_property([Gtk.AccessibleProperty.LABEL], [cheat["name"]])
        switch.connect("notify::active", lambda s, _p, i=index: self.set_enabled(i, s.get_active()))
        row.add_suffix(switch)
        row.switch = switch

        menu = Gio.Menu()
        menu.append(self.t("cheats.row.edit"), "row.edit")
        menu.append(self.t("cheats.row.up"), "row.up")
        menu.append(self.t("cheats.row.down"), "row.down")
        menu.append(self.t("cheats.row.delete"), "row.delete")
        group = Gio.SimpleActionGroup()
        row.actions = {}
        for name, handler, enabled in (
            ("edit", lambda *_a, i=index: self.open_editor(i), True),
            ("up", lambda *_a, i=index: self.move(i, -1), index > 0),
            ("down", lambda *_a, i=index: self.move(i, 1), index < count - 1),
            ("delete", lambda *_a, i=index: self.delete(i), True),
        ):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", handler)
            action.set_enabled(enabled)
            group.add_action(action)
            row.actions[name] = action
        row.insert_action_group("row", group)
        more = Gtk.MenuButton(icon_name="view-more-symbolic", valign=Gtk.Align.CENTER)
        more.add_css_class("flat")
        more.set_tooltip_text(self.t("cheats.row.menu"))
        more.set_menu_model(menu)
        row.add_suffix(more)
        row.connect("activated", lambda _r, i=index: self.open_editor(i))
        return row

    # ----- changes ----------------------------------------------------------
    def set_enabled(self, index, enabled):
        cheat_list = self.cheats()
        if not 0 <= index < len(cheat_list) or cheat_list[index]["enabled"] == enabled:
            return
        cheat_list[index]["enabled"] = enabled
        # Only the store changes: the row already shows it.
        self.store.set(self.rom["path"], cheat_list)

    def move(self, index, step):
        cheat_list = self.cheats()
        target = index + step
        if not (0 <= index < len(cheat_list) and 0 <= target < len(cheat_list)):
            return
        cheat_list[index], cheat_list[target] = cheat_list[target], cheat_list[index]
        self.save(cheat_list)

    def delete(self, index):
        cheat_list = self.cheats()
        if not 0 <= index < len(cheat_list):
            return
        del cheat_list[index]
        self.save(cheat_list)

    def put(self, index, name, codes_text):
        """Save the editor's answer: a new cheat (``index`` None) or a change."""
        cheat_list = self.cheats()
        enabled = True if index is None else cheat_list[index]["enabled"]
        cheat = cheats.make_cheat(name, codes_text, enabled)
        if not cheat["codes"]:
            return False
        if not cheat["name"]:
            position = len(cheat_list) + 1 if index is None else index + 1
            cheat["name"] = self.t("cheats.default_name", number=position)
        if index is None:
            cheat_list.append(cheat)
        else:
            cheat_list[index] = cheat
        self.save(cheat_list)
        return True

    def open_editor(self, index=None):
        cheat = self.cheats()[index] if index is not None else None
        editor = CheatEditDialog(self, index, cheat)
        editor.present(self)
        return editor

    def open_codes(self, **kwargs):
        """Push the codes libretro's cheat database has for this game."""
        from openemux.ui.cheat_codes import CheatCodesPage

        page = CheatCodesPage(self, **kwargs)
        self.nav.push(page)
        return page

    # ----- import / export --------------------------------------------------
    def toast(self, text):
        toast = Adw.Toast(title=text)
        toast.set_timeout(4)
        self.toasts.add_toast(toast)

    def _file_dialog(self, title_key):
        dialog = Gtk.FileDialog()
        dialog.set_title(self.t(title_key))
        dialog.set_modal(True)
        filters, default = cht_filters(self.t("cheats.filter"))
        dialog.set_filters(filters)
        dialog.set_default_filter(default)
        return dialog

    def _parent_window(self):
        root = self.get_root()
        return root if isinstance(root, Gtk.Window) else None

    def choose_import(self):
        dialog = self._file_dialog("cheats.import.title")
        dialog.open(self._parent_window(), None, self._on_import_chosen)
        return dialog

    def _on_import_chosen(self, dialog, result):
        try:
            chosen = dialog.open_finish(result)
        except GLib.Error:
            return  # dismissed
        if chosen is not None and chosen.get_path():
            self.import_from(chosen.get_path())

    def import_from(self, path):
        """Append the cheats of a ``.cht`` file; a toast says how it went."""
        try:
            imported, skipped = cheats.read_cht(path)
        except cheats.CheatFileError as exc:
            self.toast(self.t("cheats.import.failed", error=str(exc)))
            return 0
        if not imported:
            self.toast(self.t("cheats.import.none"))
            return 0
        current = self.cheats()
        room = max(0, cheats.MAX_CHEATS_PER_GAME - len(current))
        added = imported[:room]
        if added:
            self.save(current + added)
        if len(added) < len(imported):
            # The list is full: say what was left out rather than a bare count.
            self.toast(
                self.t(
                    "cheats.import.full",
                    count=len(added),
                    left=len(imported) - len(added),
                    limit=cheats.MAX_CHEATS_PER_GAME,
                )
            )
        elif skipped:
            self.toast(self.t("cheats.import.done_skipped", count=len(added), skipped=skipped))
        else:
            self.toast(self.t("cheats.import.done", count=len(added)))
        return len(added)

    def choose_export(self):
        dialog = self._file_dialog("cheats.export.title")
        dialog.set_initial_name(f"{self.rom.get('name') or 'cheats'}.cht")
        dialog.save(self._parent_window(), None, self._on_export_chosen)
        return dialog

    def _on_export_chosen(self, dialog, result):
        try:
            chosen = dialog.save_finish(result)
        except GLib.Error:
            return  # dismissed
        if chosen is not None and chosen.get_path():
            self.export_to(chosen.get_path())

    def export_to(self, path):
        try:
            cheats.write_cht(path, self.cheats())
        except cheats.CheatFileError as exc:
            self.toast(self.t("cheats.export.failed", error=str(exc)))
            return False
        self.toast(self.t("cheats.export.done", path=str(path)))
        return True


class CheatEditDialog(Adw.Dialog):
    """Add a cheat, or change one: a name and its codes, one per line."""

    def __init__(self, owner, index=None, cheat=None):
        super().__init__()
        self.owner = owner
        self.index = index
        t = owner.t
        self.set_title(t("cheats.edit.title") if cheat else t("cheats.add.title"))
        self.set_content_width(420)

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        header.set_show_end_title_buttons(False)
        header.set_show_start_title_buttons(False)
        self.cancel_button = Gtk.Button(label=t("dialog.cancel"))
        self.cancel_button.connect("clicked", lambda _b: self.close())
        header.pack_start(self.cancel_button)
        self.save_button = Gtk.Button(label=t("cheats.edit.save"))
        self.save_button.add_css_class("suggested-action")
        self.save_button.connect("clicked", lambda _b: self.save())
        header.pack_end(self.save_button)
        toolbar.add_top_bar(header)

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for side in ("top", "bottom", "start", "end"):
            getattr(body, f"set_margin_{side}")(18)
        names = Gtk.ListBox()
        names.set_selection_mode(Gtk.SelectionMode.NONE)
        names.add_css_class("boxed-list")
        self.name_row = Adw.EntryRow(title=t("cheats.edit.name"))
        self.name_row.set_text(cheat["name"] if cheat else "")
        names.append(self.name_row)
        body.append(names)

        codes_label = Gtk.Label(label=t("cheats.edit.codes"), xalign=0.0)
        codes_label.add_css_class("heading")
        body.append(codes_label)
        self.codes_view = Gtk.TextView()
        self.codes_view.set_monospace(True)
        self.codes_view.set_wrap_mode(Gtk.WrapMode.CHAR)
        self.codes_view.set_top_margin(8)
        self.codes_view.set_bottom_margin(8)
        self.codes_view.set_left_margin(8)
        self.codes_view.set_right_margin(8)
        self.codes_view.update_property([Gtk.AccessibleProperty.LABEL], [t("cheats.edit.codes")])
        self.codes_view.get_buffer().set_text("\n".join(cheat["codes"]) if cheat else "")
        self.codes_view.get_buffer().connect("changed", lambda _b: self._sync_save())
        frame = Gtk.ScrolledWindow()
        frame.set_min_content_height(120)
        frame.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        frame.add_css_class("card")
        frame.set_child(self.codes_view)
        body.append(frame)

        formats = cheats.code_formats(owner.rom["console"])
        console = get_system_display_name(owner.rom["console"])
        hint_text = (
            t("cheats.edit.formats", console=console, formats=", ".join(formats))
            if formats
            else t("cheats.edit.formats_unknown")
        )
        self.hint = Gtk.Label(label=hint_text, xalign=0.0, wrap=True)
        self.hint.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.hint.add_css_class("caption")
        self.hint.add_css_class("dim-label")
        body.append(self.hint)

        toolbar.set_content(body)
        self.set_child(toolbar)
        self._sync_save()

    def codes_text(self):
        buffer = self.codes_view.get_buffer()
        return buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False)

    def _sync_save(self):
        self.save_button.set_sensitive(bool(cheats.split_codes(self.codes_text())))

    def save(self):
        if self.owner.put(self.index, self.name_row.get_text(), self.codes_text()):
            self.close()
