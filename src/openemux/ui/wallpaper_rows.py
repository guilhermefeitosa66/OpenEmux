"""Settings ▸ System ▸ Interface: the Wallpaper row (issue 1235).

Two rows above "Background picture":

* **Wallpaper**: a thumbnail of the picture the theme on screen shows, a
  "Choose…" button and, once a picture of the person's is set, a reset
  button. The subtitle names the theme it applies to: under System, the
  slot's theme on screen right now.
* **Transparency**, only while a wallpaper of the person's is set: how much
  of the library's color lies over it (0-90%, ``core.wallpapers``). It is
  drawn again once the slider rests, like "Picture strength", and says so
  when the theme's text may be hard to read over the picture.

A built-in or ready-made theme keeps its wallpaper apart
(``ConfigManager.wallpaper``); the person's own theme takes the picture in
(``wallpapers.into_theme``). Which one applies is decided by the id of the
theme on screen (``theming.shown_theme_id``), and the rows follow every
repaint through ``theming.add_listener``.
"""

import logging
import threading

from gi.repository import Adw, Gdk, GdkPixbuf, GLib, Gtk

from openemux.core import theme_images, wallpapers
from openemux.core.theme import THEME_DARK, THEME_LIGHT, THEME_SYSTEM, is_ready_made
from openemux.ui import theming
from openemux.ui.file_dialogs import image_filters
from openemux.ui.theme_picker import theme_label

logger = logging.getLogger(__name__)

#: How long the Transparency slider must rest before the picture is drawn
#: again (the same as "Picture strength": each step is a fresh render).
TRANSPARENCY_DELAY_MS = 250
#: The thumbnail's box, in pixels.
THUMBNAIL_WIDTH, THUMBNAIL_HEIGHT = 64, 40


def _spawn(target):
    threading.Thread(target=target, daemon=True).start()


class WallpaperRows:
    def __init__(self, prefs, spawn=None):
        self.prefs = prefs
        self.spawn = spawn or _spawn
        self.win = prefs.win
        self.config = prefs.config
        self.store = self.config.themes
        self.t = t = prefs.t
        self._syncing = False
        self._transparency_source = 0
        #: The theme a waiting slider move belongs to: the one on screen when
        #: the slider moved, even if another is shown by the time it applies.
        self._transparency_theme = None
        #: (picture path, change time, theme id) -> readable dim, measured
        #: off the main thread once per picture and theme.
        self._readable = {}
        self._measuring = set()

        self.row = Adw.ActionRow(title=t("settings.system.wallpaper.title"))
        self.thumbnail = Gtk.Picture()
        self.thumbnail.set_content_fit(Gtk.ContentFit.COVER)
        self.thumbnail.set_size_request(THUMBNAIL_WIDTH, THUMBNAIL_HEIGHT)
        self.thumbnail.set_valign(Gtk.Align.CENTER)
        self.thumbnail.add_css_class("theme-image-thumbnail")
        self.thumbnail.update_property(
            [Gtk.AccessibleProperty.LABEL], [t("settings.system.wallpaper.thumbnail")]
        )
        self.row.add_prefix(self.thumbnail)
        self.choose_button = Gtk.Button(label=t("settings.system.wallpaper.choose"))
        self.choose_button.set_valign(Gtk.Align.CENTER)
        self.choose_button.connect("clicked", lambda _b: self.ask_choose())
        self.row.add_suffix(self.choose_button)
        self.reset_button = Gtk.Button(icon_name="edit-undo-symbolic")
        self.reset_button.set_valign(Gtk.Align.CENTER)
        self.reset_button.add_css_class("flat")
        self.reset_button.connect("clicked", lambda _b: self.reset())
        self.row.add_suffix(self.reset_button)

        self.transparency_scale = Gtk.Scale.new_with_range(
            Gtk.Orientation.HORIZONTAL, 0, wallpapers.DIM_MAX, wallpapers.DIM_STEP
        )
        self.transparency_scale.set_draw_value(True)
        self.transparency_scale.set_value_pos(Gtk.PositionType.LEFT)
        self.transparency_scale.set_format_value_func(prefs._format_strength)
        self.transparency_scale.set_hexpand(True)
        self.transparency_scale.set_size_request(220, -1)
        self.transparency_scale.set_valign(Gtk.Align.CENTER)
        self.transparency_scale.update_property(
            [Gtk.AccessibleProperty.LABEL], [t("settings.system.wallpaper.transparency.title")]
        )
        # As on "Picture strength": the wheel scrolls the page, never the slider.
        wheel = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.VERTICAL)
        wheel.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        wheel.connect("scroll", prefs._scroll_page_not_strength)
        self.transparency_scale.add_controller(wheel)
        self.transparency_scale.connect("value-changed", self._on_transparency_changed)
        self.warning_icon = Gtk.Image(icon_name="dialog-warning-symbolic")
        self.warning_icon.add_css_class("warning")
        self.transparency_row = Adw.ActionRow(
            title=t("settings.system.wallpaper.transparency.title"),
        )
        self.transparency_row.add_prefix(self.warning_icon)
        self.transparency_row.add_suffix(self.transparency_scale)

        theming.add_listener(self.sync)
        self.sync()

    # -- what the rows are about ------------------------------------------

    def theme_id(self):
        return theming.shown_theme_id()

    def _theme(self, theme_id):
        """(base, values, theme or None) of a theme, built-ins included."""
        if theme_id in (THEME_LIGHT, THEME_DARK):
            return theme_id, {}, None
        theme = self.store.get(theme_id)
        if theme is None:
            return None
        return theme.base, theme.values, theme

    def wallpaper(self, theme_id=None):
        """(picture, dim percent) of the person's picture on a theme, or None."""
        theme_id = theme_id or self.theme_id()
        if wallpapers.holds_override(theme_id):
            return self.config.wallpaper(theme_id)
        if wallpapers.is_own(theme_id):
            theme = self.store.get(theme_id)
            path = theme.image_path("library") if theme is not None else None
            if path is not None:
                return path, wallpapers.theme_dim(theme)
        return None

    def _theme_picture(self, theme_id):
        """The theme's own library picture (no wallpaper), or None."""
        if not is_ready_made(theme_id):
            return None
        theme = self.store.get(theme_id)
        return theme.image_path("library") if theme is not None else None

    def _subtitle(self, theme_id):
        name = theme_label(self.t, self.store, theme_id)
        if self.config.get_ui_settings()["theme"] == THEME_SYSTEM:
            key = ("settings.system.wallpaper.for_dark" if theming.is_dark()
                   else "settings.system.wallpaper.for_light")
            return self.t(key, name=name)
        return self.t("settings.system.wallpaper.for", name=name)

    # -- following the screen ---------------------------------------------

    def sync(self):
        """Show what the theme on screen has, after every repaint."""
        theme_id = self.theme_id()
        usable = wallpapers.holds_override(theme_id) or wallpapers.is_own(theme_id)
        self.row.set_sensitive(usable)
        self.row.set_subtitle(self._subtitle(theme_id) if usable else "")
        wallpaper = self.wallpaper(theme_id) if usable else None
        shown = wallpaper[0] if wallpaper is not None else self._theme_picture(theme_id)
        self._show_thumbnail(shown)
        self.reset_button.set_visible(wallpaper is not None)
        reset_text = self.t(
            "settings.system.wallpaper.remove" if wallpapers.is_own(theme_id)
            else "settings.system.wallpaper.reset"
        )
        self.reset_button.set_tooltip_text(reset_text)
        self.reset_button.update_property([Gtk.AccessibleProperty.LABEL], [reset_text])
        self.transparency_row.set_visible(wallpaper is not None)
        if wallpaper is None:
            return
        if not self._transparency_source:
            self._syncing = True
            self.transparency_scale.set_value(wallpaper[1])
            self._syncing = False
        self._sync_warning(theme_id, wallpaper)

    def _show_thumbnail(self, path):
        texture = None
        if path is not None:
            try:
                pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(
                    str(path), THUMBNAIL_WIDTH * 2, THUMBNAIL_HEIGHT * 2, True
                )
                texture = Gdk.Texture.new_for_pixbuf(pixbuf)
            except GLib.Error:
                texture = None
        self.thumbnail.set_paintable(texture)

    def _readable_key(self, theme_id, path):
        try:
            changed = path.stat().st_mtime_ns
        except OSError:
            return None
        return str(path), changed, theme_id

    def _sync_warning(self, theme_id, wallpaper):
        path, _dim = wallpaper
        dim = int(round(self.transparency_scale.get_value()))
        key = self._readable_key(theme_id, path)
        readable = self._readable.get(key)
        if readable is None and key is not None:
            self._measure(key, theme_id, path)
        low = readable is not None and dim < readable
        self.warning_icon.set_visible(low)
        self.transparency_row.set_subtitle(self.t(
            "settings.system.wallpaper.transparency.warning" if low
            else "settings.system.wallpaper.transparency.subtitle"
        ))

    def _measure(self, key, theme_id, path):
        if key in self._measuring:
            return
        theme = self._theme(theme_id)
        if theme is None:
            return
        base, values, _theme = theme
        self._measuring.add(key)

        def work():
            readable = wallpapers.picture_readable_dim(path, base, values)
            GLib.idle_add(self._measured, key, readable)

        self.spawn(work)

    def _measured(self, key, readable):
        self._measuring.discard(key)
        self._readable[key] = readable
        self.sync()
        return GLib.SOURCE_REMOVE

    # -- Choose ------------------------------------------------------------

    def ask_choose(self):
        dialog = Gtk.FileDialog()
        dialog.set_title(self.t("settings.system.wallpaper.dialog_title"))
        dialog.set_modal(True)
        filters, default = image_filters(self.t("settings.system.wallpaper.filter"))
        dialog.set_filters(filters)
        dialog.set_default_filter(default)
        root = self.prefs.get_root()
        dialog.open(root if isinstance(root, Gtk.Window) else None, None, self._on_chosen)
        return dialog

    def _on_chosen(self, dialog, result):
        try:
            source = dialog.open_finish(result)
        except GLib.Error:
            return  # dismissed
        if source is None or not source.get_path():
            return
        self.choose(source.get_path())

    def choose(self, path, theme_id=None):
        """Take ``path`` in as the wallpaper of the theme on screen, off the main thread."""
        theme_id = theme_id or self.theme_id()
        theme = self._theme(theme_id)
        if theme is None or not (wallpapers.holds_override(theme_id) or wallpapers.is_own(theme_id)):
            return
        base, values, own = theme
        folder = self.config.store_path("wallpapers")

        def work():
            try:
                if wallpapers.holds_override(theme_id):
                    dim = wallpapers.store_picture(path, folder, theme_id, base, values)
                else:
                    # Read the theme again: a save made since Choose… was
                    # pressed (a Transparency move) must not be lost.
                    theme = self.store.get(theme_id) or own
                    dim = wallpapers.theme_dim(wallpapers.into_theme(self.store, theme, path))
            except (theme_images.ThemeImageError, OSError) as exc:
                logger.info("Wallpaper refused (%s): %s", path, exc)
                GLib.idle_add(self._chosen, theme_id, None)
                return
            GLib.idle_add(self._chosen, theme_id, dim)

        self.spawn(work)

    def _chosen(self, theme_id, dim):
        if dim is None:
            self.prefs._toast(self.t("settings.system.wallpaper.refused"))
            return GLib.SOURCE_REMOVE
        if wallpapers.holds_override(theme_id):
            self.config.set_wallpaper_dim(theme_id, dim)
        wallpaper = self.wallpaper(theme_id)
        if wallpaper is not None:
            # The picture's starting dim is its readable one: no need to
            # measure it again for the warning.
            key = self._readable_key(theme_id, wallpaper[0])
            if key is not None:
                self._readable[key] = dim
        # A picture chosen while pictures are off would seem to do nothing.
        switch = self.prefs._background_picture_row
        if not switch.get_active():
            switch.set_active(True)
        self._repaint(fade=True)
        return GLib.SOURCE_REMOVE

    # -- Reset -------------------------------------------------------------

    def reset(self):
        """Back to the theme's own picture (the person's own theme: none)."""
        theme_id = self.theme_id()
        if wallpapers.holds_override(theme_id):
            self.config.clear_wallpaper(theme_id)
        elif wallpapers.is_own(theme_id):
            theme = self.store.get(theme_id)
            if theme is None:
                return
            try:
                wallpapers.without_picture(self.store, theme)
            except OSError as exc:
                logger.warning("Could not remove the picture of %s: %s", theme_id, exc)
                self.prefs._toast(self.t("theme.custom.failed"))
                return
        else:
            return
        self._repaint(fade=True)

    # -- Transparency ------------------------------------------------------

    def _on_transparency_changed(self, _scale):
        if self._syncing:
            return
        # A drag moves the slider many times a second; each value is a new
        # render of the picture, so it is drawn once the slider rests.
        if self._transparency_source:
            GLib.source_remove(self._transparency_source)
        self._transparency_theme = self.theme_id()
        self._transparency_source = GLib.timeout_add(
            TRANSPARENCY_DELAY_MS, self._apply_transparency
        )
        wallpaper = self.wallpaper()
        if wallpaper is not None:
            self._sync_warning(self.theme_id(), wallpaper)

    def _apply_transparency(self):
        self._transparency_source = 0
        theme_id = self._transparency_theme or self.theme_id()
        self._transparency_theme = None
        dim = wallpapers.snap_dim(self.transparency_scale.get_value(), 0)
        if wallpapers.holds_override(theme_id):
            if self.config.wallpaper(theme_id) is None:
                return GLib.SOURCE_REMOVE
            self.config.set_wallpaper_dim(theme_id, dim)
        elif wallpapers.is_own(theme_id):
            theme = self.store.get(theme_id)
            if theme is None or theme.image_path("library") is None:
                return GLib.SOURCE_REMOVE
            try:
                wallpapers.set_theme_dim(self.store, theme, dim)
            except OSError as exc:
                logger.warning("Could not save the transparency of %s: %s", theme_id, exc)
                self.prefs._toast(self.t("theme.custom.failed"))
                return GLib.SOURCE_REMOVE
        else:
            return GLib.SOURCE_REMOVE
        self._repaint(fade=False)
        return GLib.SOURCE_REMOVE

    def _repaint(self, fade):
        if fade:
            self.win.theme_fade.run(lambda: theming.apply_settings(self.config))
        else:
            theming.apply_settings(self.config)

    def close(self):
        """The dialog closed: keep a slider move still waiting, stop listening."""
        if self._transparency_source:
            GLib.source_remove(self._transparency_source)
            self._apply_transparency()
        theming.remove_listener(self.sync)
