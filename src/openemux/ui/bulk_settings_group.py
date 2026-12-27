"""The bulk editor's "Game settings" (issue 1087): shell color, shader, core
and favorite for every selected game at once.

Each row works like the metadata rows beside it: it shows the value the
games share, or "Multiple values" when they do not, and picking one stages
it -- nothing is written until the dialog's Apply. The model is
:class:`openemux.core.bulk_settings.BulkSettings`; :class:`GameSettingsAccess`
is where each setting is read from and written to.
"""

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk

from openemux.core import cartridge_colors, cartridge_render
from openemux.core.bulk_metadata import MIXED
from openemux.core.bulk_settings import CARTRIDGE_COLOR, CORE, FAVORITE, SHADER, BulkSettings
from openemux.ui.swatch_combo import use_swatches

#: The entry of a row whose games disagree: each keeps its own value.
KEEP = object()

TITLE_KEYS = {
    CARTRIDGE_COLOR: "context.cartridge_color",
    SHADER: "context.shader",
    CORE: "context.core",
    FAVORITE: "bulk_settings.favorite",
}


class GameSettingsAccess:
    """Where each per-game setting lives, for :class:`BulkSettings`."""

    def __init__(self, win):
        self.win = win
        self.config = win.config_manager

    def read(self, key, rom):
        path = rom["path"]
        if key == CARTRIDGE_COLOR:
            return self.config.get_rom_cartridge_color_override(path)
        if key == SHADER:
            return self.config.get_rom_shader_override(path)
        if key == CORE:
            return self.config.get_rom_core_override(path)
        return self.win.playlist_manager.is_favorite(path)

    def can_apply(self, key, rom, value):
        console = rom["console"]
        if key == CARTRIDGE_COLOR:
            if value is None:
                # Back to the console's shell: every game can, shells or not.
                return True
            return len(cartridge_render.frame_colors_for(console)) >= 2 and cartridge_render.can_wear(
                console, value
            )
        if key == CORE:
            installed = {core.filename for core in self.win.core_catalog.cores_for_console(console)}
            return value is None or value in installed
        return True

    def write(self, key, rom, value):
        if key == CARTRIDGE_COLOR:
            self.win.set_rom_cartridge_color(rom, value)
        elif key == SHADER:
            self.config.set_rom_shader(rom["path"], rom["console"], value)
        elif key == CORE:
            self.config.set_rom_core(rom["path"], value)
        else:
            self.win.playlist_manager.set_favorites([rom["path"]], value)

    def finish(self, snapshot):
        """After a batch, or its undo, wrote ``snapshot``'s settings."""
        if any(key == FAVORITE for changes in snapshot.values() for key, _o, _n in changes):
            self.win.after_favorites_changed()


class BulkSettingsGroup:
    """The "Game settings" group; ``on_changed()`` runs after every pick."""

    def __init__(self, win, roms, on_changed, access=None):
        self.win = win
        self.t = win.t
        self.access = access or GameSettingsAccess(win)
        self.settings = BulkSettings(roms, self.access.read, self.access.can_apply)
        self.on_changed = on_changed
        self.rows = {}
        self._filling = False
        consoles = sorted({rom["console"] for rom in roms})

        self.group = Adw.PreferencesGroup(title=self.t("bulk_settings.title"))
        self.group.set_description(self.t("bulk_settings.description"))
        colors = self._color_options(consoles)
        if colors is not None:
            row = self._row(CARTRIDGE_COLOR, colors)
            use_swatches(row)
            row.swatches = {
                label: (cartridge_colors.color_swatch(value) if value is not None else None)
                for value, label in row.entries
                if value is not KEEP
            }
            self._select_initial(row)
        shaders = win.shader_catalog
        show_all = bool(win.config_manager.get_shader_settings().get("show_all_shaders", False))
        self._select_initial(self._row(SHADER, shaders.get_options(show_all=show_all)))
        cores = self._core_options(consoles)
        if cores is not None:
            self._select_initial(self._row(CORE, cores))
        self._select_initial(
            self._row(
                FAVORITE,
                [(True, self.t("bulk_settings.favorite.yes")), (False, self.t("bulk_settings.favorite.no"))],
                with_default=False,
            )
        )

    # ----- the choices -------------------------------------------------------
    def _color_label(self, color_id):
        if cartridge_colors.is_custom_color(color_id):
            return self.t("cartridge_color.custom_hex", hex=str(color_id).upper())
        key = cartridge_colors.color_name_key(color_id)
        return self.t(key) if key else str(color_id).replace("-", " ").title()

    def _color_options(self, consoles):
        """Every shell color any selected console has; None where none has two."""
        available = set()
        for console in consoles:
            colors = cartridge_render.frame_colors_for(console)
            if len(colors) >= 2:
                available.update(colors)
        if not available:
            return None
        ordered = [
            color for color in cartridge_colors.order_color_ids(available)
            if color != cartridge_colors.DEFAULT_COLOR_ID
        ]
        can_pick = any(cartridge_render.supports_custom_color(console) for console in consoles)
        saved = self.win.config_manager.cartridge_colors.saved_colors() if can_pick else ()
        shared = self.settings.shared(CARTRIDGE_COLOR)
        in_use = shared if shared is not MIXED else None
        ordered.extend(cartridge_colors.custom_color_choices(saved, in_use))
        return [(color, self._color_label(color)) for color in ordered]

    def _core_options(self, consoles):
        """The installed cores, while every game is on one console."""
        if len(consoles) != 1:
            return None
        cores = self.win.core_catalog.cores_for_console(consoles[0])
        if not cores:
            return None
        return [(core.filename, self.win.core_catalog.label(core)) for core in cores]

    # ----- the rows ------------------------------------------------------------
    def _row(self, key, options, with_default=True):
        row = Adw.ComboRow(title=self.t(TITLE_KEYS[key]))
        entries = []
        if self.settings.shared(key) is MIXED:
            entries.append((KEEP, self.t("bulk_metadata.multiple")))
        if with_default:
            entries.append((None, self.t("bulk_settings.console_default")))
        entries.extend(options)
        shared = self.settings.shared(key)
        if shared is not MIXED and all(value != shared for value, _label in entries):
            # A value no longer offered (a core removed since): still shown.
            entries.append((shared, str(shared)))
        row.entries = entries
        row.key = key
        model = Gtk.StringList()
        for _value, label in entries:
            model.append(label)
        row.set_model(model)
        row.revert = Gtk.Button.new_from_icon_name("edit-undo-symbolic")
        row.revert.add_css_class("flat")
        row.revert.set_valign(Gtk.Align.CENTER)
        row.revert.set_tooltip_text(self.t("bulk_metadata.keep_each"))
        row.revert.set_visible(False)
        row.revert.connect("clicked", lambda _b, k=key: self.reset(k))
        row.add_suffix(row.revert)
        row.connect("notify::selected", self._on_selected)
        self.group.add(row)
        self.rows[key] = row
        return row

    def _initial_index(self, row):
        shared = self.settings.shared(row.key)
        if shared is MIXED:
            return 0
        return next(i for i, (value, _label) in enumerate(row.entries) if value == shared)

    def _select_initial(self, row):
        self._filling = True
        try:
            row.set_selected(self._initial_index(row))
        finally:
            self._filling = False
        self._sync(row)

    def _on_selected(self, row, _pspec):
        # Never a rebuild of the row from here: set_model inside its own
        # notify::selected corrupts an Adw.ComboRow (GTK 4.22).
        if self._filling:
            return
        value = row.entries[row.get_selected()][0]
        if value is KEEP:
            self.settings.reset(row.key)
        else:
            self.settings.set(row.key, value)
        self._sync(row)
        self.on_changed()

    def _sync(self, row):
        staged = self.settings.is_set(row.key)
        row.revert.set_visible(staged)
        if staged:
            row.add_css_class("accent")
        else:
            row.remove_css_class("accent")
        mixed = self.settings.shared(row.key) is MIXED
        row.set_subtitle(self.t("bulk_metadata.multiple") if mixed and not staged else "")

    def reset(self, key):
        """Leave ``key`` as each game has it."""
        self.settings.reset(key)
        self._select_initial(self.rows[key])
        self.on_changed()

    # ----- the preview ------------------------------------------------------------
    def label_for(self, key, value):
        row = self.rows.get(key)
        if row is not None:
            for entry_value, label in row.entries:
                if entry_value is not KEEP and entry_value == value:
                    return label
        if key == CARTRIDGE_COLOR and value is not None:
            return self._color_label(value)
        if value is None:
            return self.t("bulk_settings.console_default")
        return str(value)

    def change_lines(self, path):
        lines = []
        for key, old, new in self.settings.changes(path):
            lines.append(
                self.t(
                    "bulk_metadata.change",
                    field=self.t(TITLE_KEYS[key]),
                    old=self.label_for(key, old),
                    new=self.label_for(key, new),
                )
            )
        for key in self.settings.skipped(path):
            lines.append(self.t("bulk_settings.skipped", field=self.t(TITLE_KEYS[key])))
        return lines
