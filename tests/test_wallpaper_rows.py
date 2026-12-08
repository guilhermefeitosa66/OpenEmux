"""Settings ▸ System ▸ Interface: the Wallpaper and Transparency rows (issue 1235)."""

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.test_theme_images_store import write_png

if HAVE_DISPLAY:
    from gi.repository import Adw, Gdk, GLib, Gtk

    from openemux.core import wallpapers
    from openemux.core.config import ConfigManager
    from openemux.ui import theming
    from openemux.ui import wallpaper_rows as rows_module
    from openemux.ui.wallpaper_rows import WallpaperRows

WHITE = 0xFFFFFFFF


def _reset_theming():
    if theming._provider is not None:
        Gtk.StyleContext.remove_provider_for_display(Gdk.Display.get_default(), theming._provider)
    theming._provider = None
    theming._suspended = False
    theming._applied = ("system", None, {}, None)
    theming._slots = (None, "light", "dark")
    theming._system_shown = None
    theming._paint = theming.Paint()
    theming._rendering.clear()
    theming._waiting.clear()
    theming._cache_dir = None
    theming._wallpapers = None
    Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.DEFAULT)


def _pump():
    context = GLib.MainContext.default()
    while context.iteration(False):
        pass


class _Fade:
    def __init__(self):
        self.runs = 0

    def run(self, change):
        self.runs += 1
        change()


class _Window:
    def __init__(self):
        self.theme_fade = _Fade()


class _Prefs:
    def __init__(self, config):
        self.win = _Window()
        self.config = config
        self.toasts = []
        self._background_picture_row = Adw.SwitchRow()
        self._background_picture_row.set_active(True)

    def t(self, key, **kwargs):
        return key + ("|" + kwargs["name"] if "name" in kwargs else "")

    def _toast(self, text):
        self.toasts.append(text)

    def _format_strength(self, _scale, value, *_args):
        return f"{int(round(value))}%"

    def _scroll_page_not_strength(self, *_args):
        return True

    def get_root(self):
        return None


@needs_display
class _RowsCase(unittest.TestCase):
    def setUp(self):
        _reset_theming()
        self.addCleanup(_reset_theming)
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.config = ConfigManager(self.tmp / "config.yaml")
        self.addCleanup(self.config.flush)
        self.store = self.config.themes
        theming.set_wallpapers(self.config.wallpaper)
        self.prefs = _Prefs(self.config)
        self.white = write_png(self.tmp / "white.png", color=WHITE)

    def use(self, theme_id):
        self.config.set_theme(theme_id)
        theming.apply_settings(self.config)

    def rows(self):
        rows = WallpaperRows(self.prefs, spawn=lambda work: work())
        self.addCleanup(rows.close)
        return rows

    def choose(self, rows, path=None):
        rows.choose(str(path or self.white))
        _pump()

    def settle(self, rows, value):
        rows.transparency_scale.set_value(value)
        self.assertTrue(rows._transparency_source)
        GLib.source_remove(rows._transparency_source)
        rows._apply_transparency()
        _pump()


class BuiltInTests(_RowsCase):
    def test_light_starts_with_no_wallpaper(self):
        self.use("light")
        rows = self.rows()
        self.assertTrue(rows.row.get_sensitive())
        self.assertEqual(rows.row.get_subtitle(), "settings.system.wallpaper.for|theme.light")
        self.assertFalse(rows.reset_button.get_visible())
        self.assertFalse(rows.transparency_row.get_visible())
        self.assertIsNone(rows.thumbnail.get_paintable())

    def test_choosing_paints_it_at_its_readable_dim_and_turns_pictures_on(self):
        self.use("light")
        self.prefs._background_picture_row.set_active(False)
        rows = self.rows()
        self.choose(rows)
        path, dim = self.config.wallpaper("light")
        self.assertEqual(dim, wallpapers.readable_dim("light", {}, "#ffffff"))
        paint = theming.current_paint()
        self.assertTrue(paint.stock)
        self.assertEqual(paint.values["library_image"], str(path))
        self.assertTrue(self.prefs._background_picture_row.get_active())
        self.assertEqual(self.prefs.win.theme_fade.runs, 1)
        self.assertTrue(rows.reset_button.get_visible())
        self.assertEqual(rows.reset_button.get_tooltip_text(), "settings.system.wallpaper.reset")
        self.assertTrue(rows.transparency_row.get_visible())
        self.assertEqual(rows.transparency_scale.get_value(), dim)
        self.assertIsNotNone(rows.thumbnail.get_paintable())
        # Measured once while it was taken in: the warning needs no second look.
        self.assertFalse(rows.warning_icon.get_visible())
        self.assertEqual(rows.transparency_row.get_subtitle(),
                         "settings.system.wallpaper.transparency.subtitle")

    def test_a_refused_picture_gets_a_toast_and_changes_nothing(self):
        self.use("dark")
        rows = self.rows()
        bad = self.tmp / "bad.png"
        bad.write_text("nope")
        with self.assertLogs("openemux.ui.wallpaper_rows", level="INFO"):
            self.choose(rows, bad)
        self.assertEqual(self.prefs.toasts, ["settings.system.wallpaper.refused"])
        self.assertIsNone(self.config.wallpaper("dark"))
        self.assertIsNone(theming.current_paint().base)

    def test_transparency_is_kept_per_theme_and_painted_live(self):
        self.use("dark")
        rows = self.rows()
        self.choose(rows)  # white on a dark theme: needs a lot of dim
        readable = self.config.wallpaper("dark")[1]
        self.assertGreater(readable, 0)
        self.settle(rows, 0)
        self.assertEqual(self.config.wallpaper("dark")[1], 0)
        self.assertEqual(theming.current_paint().values["library_image_dim"], 0)
        # Below the readable dim: a warning, not a block.
        self.assertTrue(rows.warning_icon.get_visible())
        self.assertEqual(rows.transparency_row.get_subtitle(),
                         "settings.system.wallpaper.transparency.warning")
        self.settle(rows, wallpapers.DIM_MAX)
        self.assertFalse(rows.warning_icon.get_visible())
        # Light has none of its own.
        self.use("light")
        self.assertFalse(rows.transparency_row.get_visible())
        self.use("dark")
        self.assertEqual(rows.transparency_scale.get_value(), wallpapers.DIM_MAX)

    def test_a_drag_renders_once_it_rests(self):
        self.use("light")
        rows = self.rows()
        self.choose(rows)
        rows.transparency_scale.set_value(10)
        first = rows._transparency_source
        rows.transparency_scale.set_value(15)
        self.assertNotEqual(rows._transparency_source, first)
        # A repaint meanwhile leaves the slider where the hand is.
        rows.sync()
        self.assertEqual(rows.transparency_scale.get_value(), 15)
        # Closing Settings keeps the last move.
        rows.close()
        self.assertEqual(self.config.wallpaper("light")[1], 15)
        self.assertFalse(rows._transparency_source)

    def test_a_waiting_move_stays_with_its_theme_when_the_screen_changes(self):
        self.use("light")
        rows = self.rows()
        self.choose(rows)
        self.use("dark")
        self.choose(rows)
        dark_dim = self.config.wallpaper("dark")[1]
        self.use("light")
        rows.transparency_scale.set_value(10)
        # The theme on screen changes before the slider rests.
        self.use("dark")
        rows.close()
        self.assertEqual(self.config.wallpaper("light")[1], 10)
        self.assertEqual(self.config.wallpaper("dark")[1], dark_dim)

    def test_reset_brings_back_the_built_in(self):
        self.use("light")
        rows = self.rows()
        self.choose(rows)
        path = self.config.wallpaper("light")[0]
        rows.reset()
        self.assertFalse(path.exists())
        self.assertIsNone(self.config.wallpaper("light"))
        self.assertIsNone(theming.current_paint().base)
        self.assertFalse(rows.transparency_row.get_visible())
        # A new one starts at its own readable dim again.
        self.choose(rows)
        self.assertEqual(self.config.wallpaper("light")[1],
                         wallpapers.readable_dim("light", {}, "#ffffff"))

    def test_a_cleared_wallpaper_ignores_a_late_slider_move(self):
        self.use("light")
        rows = self.rows()
        self.choose(rows)
        self.config.clear_wallpaper("light")
        rows.transparency_scale.set_value(10)
        GLib.source_remove(rows._transparency_source)
        rows._apply_transparency()
        self.assertIsNone(self.config.wallpaper("light"))


class ReadyMadeTests(_RowsCase):
    def test_the_thumbnail_shows_the_themes_own_picture_until_one_is_chosen(self):
        self.use("dracula")
        rows = self.rows()
        self.assertIsNotNone(rows.thumbnail.get_paintable())
        self.assertFalse(rows.reset_button.get_visible())
        self.choose(rows)
        self.assertEqual(theming.current_paint().values["library_image"],
                         str(self.config.wallpaper("dracula")[0]))
        # The shipped theme is not touched.
        self.assertEqual(self.store.get("dracula").values["library_image"], "images/library.png")
        rows.reset()
        self.assertEqual(theming.current_paint().values["library_image"], "images/library.png")

    def test_system_names_the_slot_on_screen(self):
        self.config.set_theme_slot("light", "nord-light")
        self.use("system")
        rows = self.rows()
        self.assertIn(theming.shown_theme_id(), ("nord-light", "dark"))
        with mock.patch.object(theming, "is_dark", return_value=False):
            rows.sync()
            self.assertTrue(rows.row.get_subtitle().startswith("settings.system.wallpaper.for_light|"))
        with mock.patch.object(theming, "is_dark", return_value=True):
            rows.sync()
            self.assertTrue(rows.row.get_subtitle().startswith("settings.system.wallpaper.for_dark|"))

    def test_the_readable_dim_is_measured_off_the_main_thread_once(self):
        self.use("nord")
        rows = self.rows()
        folder = self.config.store_path("wallpapers")
        folder.mkdir(parents=True)
        write_png(folder / "nord.png", color=WHITE)
        self.config.set_wallpaper_dim("nord", 0)
        with mock.patch.object(wallpapers, "picture_readable_dim", return_value=40) as measure:
            rows.sync()
            _pump()
            rows.sync()
        measure.assert_called_once()
        self.assertTrue(rows.warning_icon.get_visible())

    def test_a_measure_already_running_is_not_started_twice(self):
        self.use("nord")
        started = []
        rows = WallpaperRows(self.prefs, spawn=started.append)
        self.addCleanup(rows.close)
        path = write_png(self.tmp / "p.png")
        key = rows._readable_key("nord", path)
        rows._measure(key, "nord", path)
        rows._measure(key, "nord", path)
        self.assertEqual(len(started), 1)
        # A theme that vanished is not measured; a missing file has no key.
        rows._measure(("x", 1, "gone"), "gone-theme", path)
        self.assertEqual(len(started), 1)
        self.assertIsNone(rows._readable_key("nord", self.tmp / "missing.png"))


class OwnThemeTests(_RowsCase):
    def setUp(self):
        super().setUp()
        self.mine = self.store.create("Mine", "dark", {"card_bg": "#101010"})
        self.use(self.mine.id)

    def test_the_picture_goes_into_the_theme(self):
        rows = self.rows()
        self.assertFalse(rows.transparency_row.get_visible())
        self.choose(rows)
        theme = self.store.get("mine")
        self.assertEqual(theme.values["library_image"], wallpapers.THEME_PICTURE)
        self.assertFalse(self.config.store_path("wallpapers").exists())
        self.assertTrue(rows.transparency_row.get_visible())
        self.assertEqual(rows.reset_button.get_tooltip_text(), "settings.system.wallpaper.remove")
        self.settle(rows, 25)
        self.assertEqual(wallpapers.theme_dim(self.store.get("mine")), 25)
        rows.reset()
        self.assertNotIn("library_image", self.store.get("mine").values)
        self.assertFalse(rows.transparency_row.get_visible())

    def test_a_failing_disk_gets_a_toast(self):
        rows = self.rows()
        self.choose(rows)
        rows.transparency_scale.set_value(30)
        GLib.source_remove(rows._transparency_source)
        with mock.patch.object(wallpapers, "set_theme_dim", side_effect=OSError("full")), \
                self.assertLogs("openemux.ui.wallpaper_rows", level="WARNING"):
            rows._apply_transparency()
        with mock.patch.object(wallpapers, "without_picture", side_effect=OSError("full")), \
                self.assertLogs("openemux.ui.wallpaper_rows", level="WARNING"):
            rows.reset()
        self.assertEqual(self.prefs.toasts, ["theme.custom.failed", "theme.custom.failed"])

    def test_a_theme_that_vanished_or_lost_its_picture(self):
        rows = self.rows()
        rows.transparency_scale.set_value(30)
        GLib.source_remove(rows._transparency_source)
        rows._apply_transparency()  # no picture: nothing saved
        self.assertNotIn("library_image_dim", self.store.get("mine").values)
        self.store.delete("mine")
        self.assertIsNone(rows.wallpaper("mine"))
        rows.reset()
        rows.transparency_scale.set_value(35)
        GLib.source_remove(rows._transparency_source)
        rows._apply_transparency()
        rows.choose(str(self.white), theme_id="mine")
        self.assertEqual(self.prefs.toasts, [])


class EdgeTests(_RowsCase):
    def test_no_theme_to_put_a_picture_on(self):
        self.use("light")
        rows = self.rows()
        with mock.patch.object(theming, "shown_theme_id", return_value="system"):
            rows.sync()
            self.assertFalse(rows.row.get_sensitive())
            self.assertEqual(rows.row.get_subtitle(), "")
            rows.choose(str(self.white))
            rows.reset()
            rows.transparency_scale.set_value(10)
            GLib.source_remove(rows._transparency_source)
            rows._apply_transparency()
        self.assertIsNone(self.config.wallpaper("light"))

    def test_a_slider_move_while_syncing_is_not_a_change(self):
        self.use("light")
        rows = self.rows()
        rows._syncing = True
        rows.transparency_scale.set_value(55)
        rows._syncing = False
        self.assertFalse(rows._transparency_source)

    def test_a_broken_thumbnail_shows_nothing(self):
        self.use("light")
        rows = self.rows()
        broken = self.tmp / "broken.png"
        broken.write_text("nope")
        rows._show_thumbnail(broken)
        self.assertIsNone(rows.thumbnail.get_paintable())

    def test_the_file_dialog(self):
        self.use("light")
        rows = self.rows()
        with mock.patch.object(Gtk.FileDialog, "open") as opened:
            dialog = rows.ask_choose()
        opened.assert_called_once()
        self.assertEqual(dialog.get_title(), "settings.system.wallpaper.dialog_title")

        class _Dismissed:
            def open_finish(self, _result):
                raise GLib.Error("dismissed")

        class _Picked:
            def __init__(self, path):
                self.path = path

            def open_finish(self, _result):
                return None if self.path is None else mock.Mock(get_path=lambda: self.path)

        with mock.patch.object(rows, "choose") as choose:
            rows._on_chosen(_Dismissed(), None)
            rows._on_chosen(_Picked(None), None)
            rows._on_chosen(_Picked(""), None)
            choose.assert_not_called()
            rows._on_chosen(_Picked("/pics/a.png"), None)
            choose.assert_called_once_with("/pics/a.png")

    def test_the_default_spawn_runs_on_a_thread(self):
        with mock.patch.object(rows_module.threading, "Thread") as thread:
            rows_module._spawn(lambda: None)
        thread.return_value.start.assert_called_once()


if __name__ == "__main__":
    unittest.main()
