"""Preferences ▸ Interface: the theme picker and the user's themes (issue 1011).

The "Theme" row lists System, Light and Dark, then the user's own themes by
name. While one of the user's themes is picked, an Edit button and a menu
(Duplicate, Rename, Delete) sit beside it; the built-ins have neither. A
"New Theme…" row under it asks for a name and a base, then opens the editor.

Issue 1012: a theme travels as one ``.openemux-theme`` file
(``core.theme_archive``). "Export…" sits in the theme's menu; "Import
Theme…" under "New Theme…" adds the file's theme and selects it. A file the
app cannot use is refused whole, with a toast, and nothing is written.

Issue 1300: a card under "Your Themes" opens the same actions as the menu
(Duplicate, Rename…, Export…, Delete…) for its own theme, with a right click,
a long press, the Menu key or Shift+F10, so a theme can be removed without
switching the app to it first. A ready-made card offers Duplicate and
Export…; System, Light and Dark have no menu.

While "System" is picked, a "Light theme" and a "Dark theme" row sit under
it: the theme shown while the desktop asks for light, and for dark. Each
lists the built-in, ready-made and user themes of its own base only.
"""

import logging

import threading

from gi.repository import Adw, GdkPixbuf, Gio, GLib, Gtk, Pango

from openemux.core import ready_themes, theme_archive, theme_images, wallpapers
from openemux.core.custom_themes import MAX_NAME_LENGTH, Theme
from openemux.core.theme import READY_MADE, SLOTS, THEME_DARK, THEME_LIGHT, THEME_SYSTEM, THEMES
from openemux.ui import theming
from openemux.ui.captures import attach_menu
from openemux.ui.context_menu import SEPARATOR
from openemux.ui.theme_editor import open_theme_editor
from openemux.ui.theme_preview import ThemeCard

logger = logging.getLogger(__name__)


def theme_choices(t, store):
    """Every theme a person can pick, as (id, label).

    Built-ins, then the ready-made ones (issue 1012), then the person's own.
    """
    return (
        [(name, t(f"theme.{name}")) for name in THEMES]
        + [(theme_id, t(f"theme.ready.{theme_id}")) for theme_id in READY_MADE]
        + [(theme.id, theme.name) for theme in store.list()]
    )


def slot_choices(t, store, slot):
    """What System's ``light`` or ``dark`` slot can hold, as (id, label).

    Only themes of the slot's own base: the desktop sets the color scheme,
    and the slot's colors have to be the ones made for it.
    """
    return (
        [(slot, t(f"theme.{slot}"))]
        + [(theme.id, t(f"theme.ready.{theme.id}"))
           for theme in ready_themes.all_themes() if theme.base == slot]
        + [(theme.id, theme.name) for theme in store.list() if theme.base == slot]
    )


def theme_label(t, store, theme_id):
    """What a stored ``ui.theme`` is called; a missing custom one is System."""
    if theme_id in THEMES:
        return t(f"theme.{theme_id}")
    if theme_id in READY_MADE:
        return t(f"theme.ready.{theme_id}")
    theme = store.get(theme_id)
    return theme.name if theme is not None else t(f"theme.{THEME_SYSTEM}")


#: The theme cards: each theme's picture, framed by its colors.
CARD_WIDTH, CARD_HEIGHT = 140, 88
CARD_IMAGE = 320


def _spawn(target):
    threading.Thread(target=target, daemon=True).start()


def export_name(name):
    """The file name an export suggests: the theme's name, made file-safe."""
    safe = "".join(c for c in name if c not in '/\\:*?"<>|').strip(" .") or "theme"
    return safe + theme_archive.EXTENSION


def copy_name(t, name):
    """"<name> (copy)", the name shortened so the suffix always fits."""
    wanted = t("theme.custom.copy_name", name=name)
    overflow = len(wanted) - MAX_NAME_LENGTH
    if overflow > 0:
        wanted = t("theme.custom.copy_name", name=name[:len(name) - overflow].rstrip())
    return wanted


class ThemePicker:
    def __init__(self, prefs, spawn=None):
        self.prefs = prefs
        self.spawn = spawn or _spawn
        self.win = prefs.win
        self.config = prefs.config
        self.store = self.config.themes
        self.t = prefs.t
        self._syncing = False
        self.ids = []
        t = self.t

        self.combo = Adw.ComboRow(
            title=t("settings.system.theme.title"),
            subtitle=t("settings.system.theme.subtitle"),
        )
        self.edit_button = Gtk.Button(icon_name="document-edit-symbolic")
        self.edit_button.set_valign(Gtk.Align.CENTER)
        self.edit_button.add_css_class("flat")
        self.edit_button.set_tooltip_text(t("theme.custom.edit"))
        self.edit_button.update_property(
            [Gtk.AccessibleProperty.LABEL], [t("theme.custom.edit")]
        )
        self.edit_button.connect("clicked", lambda _b: self.edit())
        self.combo.add_suffix(self.edit_button)

        self.actions = actions = Gio.SimpleActionGroup()
        for name, handler in (("duplicate", self.duplicate), ("rename", self.ask_rename),
                              ("export", self.ask_export), ("delete", self.ask_delete)):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda _a, _p, h=handler: h())
            actions.add_action(action)
        self.combo.insert_action_group("theme", actions)
        menu = Gio.Menu()
        menu.append(t("theme.custom.duplicate"), "theme.duplicate")
        menu.append(t("theme.custom.rename"), "theme.rename")
        menu.append(t("theme.custom.export"), "theme.export")
        menu.append(t("theme.custom.delete"), "theme.delete")
        self.menu_button = Gtk.MenuButton(icon_name="view-more-symbolic")
        self.menu_button.set_valign(Gtk.Align.CENTER)
        self.menu_button.add_css_class("flat")
        self.menu_button.set_menu_model(menu)
        self.menu_button.set_tooltip_text(t("theme.custom.more"))
        self.menu_button.update_property(
            [Gtk.AccessibleProperty.LABEL], [t("theme.custom.more")]
        )
        self.combo.add_suffix(self.menu_button)

        # System's two slots, shown only while "System" is picked.
        self.slot_rows, self.slot_ids = {}, {slot: [] for slot in SLOTS}
        for slot, title, subtitle in (
            (THEME_LIGHT, "settings.system.theme.light.title",
             "settings.system.theme.light.subtitle"),
            (THEME_DARK, "settings.system.theme.dark.title",
             "settings.system.theme.dark.subtitle"),
        ):
            self.slot_rows[slot] = Adw.ComboRow(title=t(title), subtitle=t(subtitle))

        self.new_row = Adw.ActionRow(title=t("theme.custom.new"))
        self.new_row.add_prefix(Gtk.Image(icon_name="list-add-symbolic"))
        self.new_row.set_activatable(True)
        self.new_row.connect("activated", lambda _r: self.ask_new())

        self.cards = self._build_cards()

        self.import_row = Adw.ActionRow(title=t("theme.custom.import"))
        self.import_row.add_prefix(Gtk.Image(icon_name="document-open-symbolic"))
        self.import_row.set_activatable(True)
        self.import_row.connect("activated", lambda _r: self.ask_import())

        self.reload()
        self.combo.connect("notify::selected", self.on_selected)
        for slot, row in self.slot_rows.items():
            row.connect("notify::selected", self.on_slot_selected, slot)

    # -- the theme cards (issue 1012) ------------------------------------------

    def _build_cards(self):
        """A card per theme: its drawn preview and its name.

        The app's own themes (System, Light, Dark and the ready-made ones)
        come first; the person's themes, made here or imported, sit under a
        separator, and that part is hidden while there are none.
        """
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.add_css_class("ready-theme-cards")
        heading = Gtk.Label(label=self.t("theme.cards.heading"), xalign=0)
        heading.add_css_class("heading")
        box.append(heading)
        self.card_buttons = {}
        self.card_flow = self._flow()
        for theme_id in THEMES:
            self.card_flow.append(self._builtin_card(theme_id))
        for theme in ready_themes.all_themes():
            self.card_flow.append(self._card(theme))
        box.append(self.card_flow)

        self.mine_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.mine_box.append(Gtk.Separator(margin_top=4, margin_bottom=4))
        mine_heading = Gtk.Label(label=self.t("theme.cards.mine"), xalign=0)
        mine_heading.add_css_class("heading")
        self.mine_box.append(mine_heading)
        self.mine_flow = self._flow()
        self.mine_box.append(self.mine_flow)
        box.append(self.mine_box)
        for side in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{side}")(12)
        # A row of its own, so the cards sit in the list right under "Theme".
        row = Adw.PreferencesRow(title=self.t("theme.cards.heading"))
        row.set_activatable(False)
        row.set_child(box)
        return row

    @staticmethod
    def _flow():
        flow = Gtk.FlowBox()
        flow.set_selection_mode(Gtk.SelectionMode.NONE)
        flow.set_homogeneous(True)
        flow.set_min_children_per_line(3)
        flow.set_max_children_per_line(5)
        flow.set_column_spacing(8)
        flow.set_row_spacing(8)
        return flow

    def _fill_mine(self):
        """The person's own themes' cards, rebuilt from the store."""
        for theme_id in [i for i in self.card_buttons if i not in THEMES and i not in READY_MADE]:
            del self.card_buttons[theme_id]
        self.mine_flow.remove_all()
        themes = self.store.list()
        for theme in themes:
            self.mine_flow.append(self._card(theme))
        self.mine_box.set_visible(bool(themes))

    def _builtin_card(self, theme_id):
        """System, Light or Dark. System shows both looks, split corner to corner."""
        if theme_id == THEME_SYSTEM:
            colors = Theme("", "", THEME_LIGHT).effective_values()
            second = Theme("", "", THEME_DARK).effective_values()
        else:
            colors, second = Theme("", "", theme_id).effective_values(), None
        art = ThemeCard(colors, None, CARD_WIDTH, CARD_HEIGHT, second=second)
        return self._card_button(theme_id, art)

    def _card(self, theme):
        image = None
        path = theme.image_path("library")
        if path is not None:
            try:
                pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), CARD_IMAGE, CARD_IMAGE, True)
                image = (pixbuf, theme.effective("library_image_fit"))
            except GLib.Error as exc:  # a picture of the person's that will not load
                logger.info("Theme card picture unreadable (%s): %s", path, exc)
        art = ThemeCard(theme.effective_values(), image, CARD_WIDTH, CARD_HEIGHT)
        return self._card_button(theme.id, art)

    def _card_button(self, theme_id, art):
        label = theme_label(self.t, self.store, theme_id)
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        column.append(art)
        name = Gtk.Label(label=label, ellipsize=Pango.EllipsizeMode.END, max_width_chars=16)
        column.append(name)
        button = Gtk.Button()
        button.set_child(column)
        button.add_css_class("flat")
        button.add_css_class("ready-theme-card")
        button.set_tooltip_text(label)
        button.update_property([Gtk.AccessibleProperty.LABEL], [label])
        button.connect("clicked", lambda _b, theme_id=theme_id: self._select_and_apply(theme_id))
        if theme_id not in THEMES:
            attach_menu(button, lambda theme_id=theme_id: self._card_entries(theme_id))
        self.card_buttons[theme_id] = button
        return button

    def _card_entries(self, theme_id):
        """A card's menu: what the Theme row's menu offers, for this card's theme.

        Built when the menu opens. A ready-made theme is read-only, so it
        is only duplicated or exported (issue 1300).
        """
        t = self.t
        entries = [
            (t("theme.custom.duplicate"), lambda: self.duplicate(theme_id), "edit-copy-symbolic"),
        ]
        if theme_id not in READY_MADE:
            entries.append(
                (t("theme.custom.rename"), lambda: self.ask_rename(theme_id), "document-edit-symbolic")
            )
        entries.append(
            (t("theme.custom.export"), lambda: self.ask_export(theme_id), "document-save-as-symbolic")
        )
        if theme_id not in READY_MADE:
            entries.append(SEPARATOR)
            entries.append(
                (t("theme.custom.delete"), lambda: self.ask_delete(theme_id), "user-trash-symbolic")
            )
        return entries

    def sync_cards(self):
        current = self.selected_id()
        for theme_id, button in self.card_buttons.items():
            if theme_id == current:
                button.add_css_class("ready-theme-current")
            else:
                button.remove_css_class("ready-theme-current")

    # -- the list --------------------------------------------------------

    def reload(self):
        """Rebuild the list from disk and select the stored theme.

        Never runs from inside the combo's own ``notify::selected``: setting
        a model from there re-entered the handler (and crashed GTK 4.22 on
        another combo).
        """
        choices = theme_choices(self.t, self.store)
        self.ids = [theme_id for theme_id, _label in choices]
        labels = [label for _theme_id, label in choices]
        ui = self.config.get_ui_settings()
        current = ui["theme"]
        index = self.ids.index(current) if current in self.ids else self.ids.index(THEME_SYSTEM)
        self._syncing = True
        try:
            self.combo.set_model(Gtk.StringList.new(labels))
            self.combo.set_selected(index)
            for slot, row in self.slot_rows.items():
                slot_list = slot_choices(self.t, self.store, slot)
                self.slot_ids[slot] = [theme_id for theme_id, _label in slot_list]
                row.set_model(Gtk.StringList.new([label for _id, label in slot_list]))
                stored = ui[f"theme_{slot}"]
                # A theme that is gone, or of the other base, shows as the default.
                row.set_selected(
                    self.slot_ids[slot].index(stored) if stored in self.slot_ids[slot] else 0
                )
        finally:
            self._syncing = False
        self._fill_mine()
        self._sync_actions()

    def selected_id(self):
        index = self.combo.get_selected()
        return self.ids[index] if 0 <= index < len(self.ids) else None

    def _sync_actions(self):
        selected = self.selected_id()
        ready = selected in READY_MADE
        custom = selected not in THEMES and not ready
        # A ready-made theme is read-only: it can be duplicated (the way to
        # change one) and exported, never edited, renamed or deleted.
        self.edit_button.set_visible(custom)
        self.menu_button.set_visible(custom or ready)
        for name in ("rename", "delete"):
            self.actions.lookup_action(name).set_enabled(custom)
        for row in self.slot_rows.values():
            row.set_visible(selected == THEME_SYSTEM)
        self.sync_cards()

    def on_selected(self, row, *_args):
        if self._syncing:
            return
        index = row.get_selected()
        if not (0 <= index < len(self.ids)):
            return
        self._use(self.ids[index])

    def on_slot_selected(self, row, _pspec, slot):
        if self._syncing:
            return
        index = row.get_selected()
        if not (0 <= index < len(self.slot_ids[slot])):
            return
        self.config.set_theme_slot(slot, self.slot_ids[slot][index])
        if self.config.get_ui_settings()["theme"] == THEME_SYSTEM:
            self.win.theme_fade.run(lambda: theming.apply_settings(self.config))
            self.win._sync_theme_button()

    def _use(self, theme_id):
        self.config.set_theme(theme_id)
        self.win.theme_fade.run(lambda: theming.apply_settings(self.config))
        self._sync_actions()
        # "System" that lands on the same appearance emits no notify::dark,
        # so the header icon is refreshed here rather than left to that.
        self.win._sync_theme_button()

    def _select_and_apply(self, theme_id):
        self.config.set_theme(theme_id)
        self.reload()
        self.win.theme_fade.run(lambda: theming.apply_settings(self.config))
        self.win._sync_theme_button()

    def _failed(self, exc):
        logger.warning("Theme action failed: %s", exc)
        self.prefs._toast(self.t("theme.custom.failed"))

    # -- New Theme -------------------------------------------------------

    def ask_new(self):
        t = self.t
        dialog = Adw.AlertDialog(heading=t("theme.custom.new_dialog.title"))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        entry = Gtk.Entry()
        entry.set_activates_default(True)
        entry.set_placeholder_text(t("theme.custom.name"))
        entry.update_property([Gtk.AccessibleProperty.LABEL], [t("theme.custom.name")])
        box.append(entry)
        base_label = Gtk.Label(label=t("theme.custom.start_from"), xalign=0)
        base_label.add_css_class("dim-label")
        box.append(base_label)
        bases = Gtk.Box(spacing=12, homogeneous=True)
        light = Gtk.ToggleButton(label=t("theme.light"))
        dark = Gtk.ToggleButton(label=t("theme.dark"))
        dark.set_group(light)
        (dark if theming.is_dark() else light).set_active(True)
        bases.append(light)
        bases.append(dark)
        box.append(bases)
        dialog.set_extra_child(box)
        dialog.add_response("cancel", t("dialog.cancel"))
        dialog.add_response("create", t("theme.custom.create"))
        dialog.set_response_appearance("create", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("create")
        dialog.set_close_response("cancel")
        dialog.set_response_enabled("create", False)
        entry.connect(
            "changed",
            lambda e: dialog.set_response_enabled("create", bool(e.get_text().strip())),
        )
        dialog.entry, dialog.light, dialog.dark = entry, light, dark
        dialog.connect("response", self._on_new_response)
        dialog.present(self.prefs)
        return dialog

    def _on_new_response(self, dialog, response):
        if response != "create":
            return
        name = dialog.entry.get_text().strip()
        if not name:
            return
        base = "dark" if dialog.dark.get_active() else "light"
        self.open_editor(Theme("", name, base), is_new=True)

    # -- Edit ------------------------------------------------------------

    def edit(self):
        theme = self.store.get(self.selected_id())
        if theme is None:
            self._failed(KeyError(self.selected_id()))
            self.reload()
            return None
        return self.open_editor(theme, is_new=False)

    def open_editor(self, theme, is_new):
        return open_theme_editor(
            self.win, self.prefs, self.store, theme, is_new,
            on_saved=lambda saved: self._on_saved(saved, is_new),
        )

    def _on_saved(self, theme, is_new):
        # A new theme is made to be used: it becomes the app's theme. An
        # edited one keeps the pick as it was, and the pick is painted again:
        # the edited theme if it is the one in use, or what was in use if the
        # editor painted the draft over it.
        if is_new:
            self._select_and_apply(theme.id)
            return
        self._select_and_apply(self.config.get_ui_settings()["theme"])

    # -- Export / Import (issue 1012) -------------------------------------

    def _file_filters(self):
        file_filter = Gtk.FileFilter()
        file_filter.set_name(self.t("theme.custom.file_filter"))
        file_filter.add_pattern("*" + theme_archive.EXTENSION)
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(file_filter)
        return filters, file_filter

    def _parent_window(self):
        root = self.prefs.get_root()
        return root if isinstance(root, Gtk.Window) else None

    def ask_export(self, theme_id=None):
        theme = self.store.get(theme_id or self.selected_id())
        if theme is None:
            self.reload()
            return None
        dialog = Gtk.FileDialog()
        dialog.set_title(self.t("theme.custom.export_dialog.title"))
        dialog.set_modal(True)
        dialog.set_initial_name(export_name(theme.name))
        filters, default = self._file_filters()
        dialog.set_filters(filters)
        dialog.set_default_filter(default)
        dialog.save(self._parent_window(), None, self._on_export_chosen, theme.id)
        return dialog

    def _on_export_chosen(self, dialog, result, theme_id):
        try:
            target = dialog.save_finish(result)
        except GLib.Error:
            return  # dismissed
        if target is None or not target.get_path():
            return
        self.export_to(theme_id, target.get_path())

    def export_to(self, theme_id, path):
        try:
            theme_archive.export_theme(self.store, theme_id, path)
        except (OSError, KeyError) as exc:
            self._failed(exc)
            return False
        self.prefs._toast(self.t("theme.custom.exported"))
        return True

    def ask_import(self):
        dialog = Gtk.FileDialog()
        dialog.set_title(self.t("theme.custom.import_dialog.title"))
        dialog.set_modal(True)
        filters, default = self._file_filters()
        dialog.set_filters(filters)
        dialog.set_default_filter(default)
        dialog.open(self._parent_window(), None, self._on_import_chosen)
        return dialog

    def _on_import_chosen(self, dialog, result):
        try:
            source = dialog.open_finish(result)
        except GLib.Error:
            return  # dismissed
        if source is None or not source.get_path():
            return
        self.import_from(source.get_path())

    def import_from(self, path):
        """Import ``path`` off the main thread (images are re-encoded)."""
        def work():
            try:
                theme = theme_archive.import_theme(self.store, path)
            except Exception as exc:  # noqa: BLE001 - a hostile file must still get its toast
                logger.info("Theme import refused (%s): %s", path, exc)
                GLib.idle_add(self._imported, None)
                return
            GLib.idle_add(self._imported, theme)

        self.spawn(work)

    def _imported(self, theme):
        if theme is None:
            self.prefs._toast(self.t("theme.custom.import_failed"))
        else:
            self._select_and_apply(theme.id)
            self.prefs._toast(self.t("theme.custom.imported", name=theme.name))
        return GLib.SOURCE_REMOVE

    # -- Duplicate / Rename / Delete -------------------------------------

    def duplicate(self, theme_id=None):
        source = self.store.get(theme_id or self.selected_id())
        if source is None:
            self.reload()
            return None
        try:
            name = theme_label(self.t, self.store, source.id)
            copy = self.store.duplicate(source.id, copy_name(self.t, name))
        except OSError as exc:
            self._failed(exc)
            return None
        # A ready-made theme's wallpaper becomes the copy's own picture
        # (issue 1235): the copy is the way to edit and share it.
        wallpaper = self.config.wallpaper(source.id) if wallpapers.holds_override(source.id) else None
        if wallpaper is not None:
            try:
                copy = wallpapers.copy_into(self.store, copy, *wallpaper)
            except (OSError, theme_images.ThemeImageError) as exc:
                # The toast says Duplicate failed: no half-made copy stays.
                try:
                    self.store.delete(copy.id)
                except OSError:
                    logger.warning("Could not remove the failed copy %s", copy.id)
                self._failed(exc)
                return None
        self._select_and_apply(copy.id)
        return copy

    def ask_rename(self, theme_id=None):
        theme = self.store.get(theme_id or self.selected_id())
        if theme is None:
            self.reload()
            return None
        t = self.t
        dialog = Adw.AlertDialog(heading=t("theme.custom.rename_dialog.title"))
        entry = Gtk.Entry(text=theme.name)
        entry.set_activates_default(True)
        entry.update_property([Gtk.AccessibleProperty.LABEL], [t("theme.custom.name")])
        dialog.set_extra_child(entry)
        dialog.add_response("cancel", t("dialog.cancel"))
        dialog.add_response("rename", t("theme.custom.rename_dialog.confirm"))
        dialog.set_response_appearance("rename", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("rename")
        dialog.set_close_response("cancel")
        entry.connect(
            "changed",
            lambda e: dialog.set_response_enabled("rename", bool(e.get_text().strip())),
        )
        dialog.entry = entry
        dialog.theme_id = theme.id
        dialog.connect("response", self._on_rename_response)
        dialog.present(self.prefs)
        return dialog

    def _on_rename_response(self, dialog, response):
        if response != "rename":
            return
        try:
            self.store.rename(dialog.theme_id, dialog.entry.get_text())
        except (OSError, KeyError, ValueError) as exc:
            self._failed(exc)
        self.reload()

    def ask_delete(self, theme_id=None):
        """Ask before deleting ``theme_id`` (the selected theme by default)."""
        theme = self.store.get(theme_id or self.selected_id())
        if theme is None:
            self.reload()
            return None
        t = self.t
        dialog = Adw.AlertDialog(
            heading=t("theme.custom.delete_dialog.title", name=theme.name),
            body=t("theme.custom.delete_dialog.body"),
        )
        dialog.add_response("cancel", t("dialog.cancel"))
        dialog.add_response("delete", t("theme.custom.delete_dialog.confirm"))
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.theme_id = theme.id
        dialog.connect("response", self._on_delete_response)
        dialog.present(self.prefs)
        return dialog

    def _on_delete_response(self, dialog, response):
        if response != "delete":
            return
        try:
            self.store.delete(dialog.theme_id)
        except OSError as exc:
            self._failed(exc)
            return
        ui = self.config.get_ui_settings()
        # A slot that held it goes back to its own default.
        emptied = [slot for slot in SLOTS if ui[f"theme_{slot}"] == dialog.theme_id]
        for slot in emptied:
            self.config.set_theme_slot(slot, slot)
        if ui["theme"] == dialog.theme_id:
            self._select_and_apply(THEME_SYSTEM)
        elif emptied and ui["theme"] == THEME_SYSTEM:
            self._select_and_apply(THEME_SYSTEM)
        else:
            self.reload()
