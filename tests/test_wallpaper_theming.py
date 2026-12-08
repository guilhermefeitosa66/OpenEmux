"""A wallpaper laid over the theme as it is painted (issue 1235)."""

import unittest
from pathlib import Path
from unittest.mock import patch

from openemux.core.theme import THEME_DARK, THEME_LIGHT, THEME_SYSTEM
from tests.gtk_display import needs_display
from tests.test_theming import _DesktopStyleManager, _StyleManagerStub


class _Theme:
    def __init__(self, theme_id, base, folder=None, **values):
        self.id, self.base, self.folder = theme_id, base, folder
        self.values = dict(values)


class _Store:
    def __init__(self, *themes):
        self.themes = {theme.id: theme for theme in themes}

    def get(self, theme_id):
        return self.themes.get(theme_id)


@needs_display
class WallpaperPaintTests(unittest.TestCase):
    def setUp(self):
        from openemux.ui import theming

        self.theming = theming
        self.manager = _DesktopStyleManager()
        patcher = patch.object(theming.Adw, "StyleManager", _StyleManagerStub(self.manager))
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ("_dark_handler", "_suspended", "_applied", "_slots", "_system_shown",
                     "_wallpapers", "_cache_dir"):
            self.addCleanup(setattr, theming, name, getattr(theming, name))
        theming._dark_handler = None
        theming._suspended = False
        theming._cache_dir = None  # nothing is rendered: these tests look at the paint
        self.addCleanup(theming.apply_theme, THEME_SYSTEM)
        self.addCleanup(theming.set_wallpapers, None)
        self.pictures = {
            THEME_LIGHT: (Path("/w/light.png"), 20),
            THEME_DARK: (Path("/w/dark.png"), 30),
            "dracula": (Path("/w/dracula.png"), 50),
            # A user theme never has one kept apart; the lookup is not asked.
            "mine": (Path("/w/mine.png"), 10),
        }
        self.asked = []
        theming.set_wallpapers(self.lookup)
        self.store = _Store(
            _Theme("dracula", THEME_DARK, Path("/assets/dracula"),
                   window_bg="#282a36", library_image="images/library.png",
                   sidebar_image="images/sidebar.png"),
            _Theme("mine", THEME_DARK, Path("/themes/mine"), window_bg="#101010",
                   library_image="images/library.png"),
            _Theme("nord-light", THEME_LIGHT, Path("/assets/nord-light"), window_bg="#eceff4"),
        )

    def lookup(self, theme_id):
        self.asked.append(theme_id)
        return self.pictures.get(theme_id)

    def paint(self):
        return self.theming.current_paint()

    def test_with_wallpaper_swaps_the_library_picture_only(self):
        values = self.theming.with_wallpaper(
            {"library_image": "images/library.png", "sidebar_image": "images/sidebar.png",
             "library_image_fit": "tile"},
            (Path("/w/x.png"), 35),
        )
        self.assertEqual(values["library_image"], "/w/x.png")
        self.assertEqual(values["library_image_dim"], 0.35)
        self.assertEqual(values["library_image_fit"], "cover")
        self.assertEqual(values["sidebar_image"], "images/sidebar.png")
        # Joined onto the theme's folder, the absolute name is itself...
        self.assertEqual(Path("/assets/dracula") / values["library_image"], Path("/w/x.png"))
        # ...and the live scene steps aside for it.
        self.assertIsNone(self.theming.drawing_for(Path("/assets/dracula"), "library",
                                                   values["library_image"]))

    def test_no_source_no_wallpaper(self):
        self.theming.set_wallpapers(None)
        self.assertIsNone(self.theming.wallpaper_for(THEME_LIGHT))
        self.theming.apply_theme(THEME_LIGHT)
        self.assertIsNone(self.paint().base)

    def test_light_with_a_wallpaper_is_light_with_a_picture(self):
        self.theming.apply_theme(THEME_LIGHT)
        paint = self.paint()
        self.assertEqual(paint.base, THEME_LIGHT)
        self.assertTrue(paint.stock)
        self.assertEqual(paint.values["library_image"], "/w/light.png")
        self.assertEqual(paint.values["library_image_dim"], 0.2)
        self.assertEqual(paint.folder, Path("/w"))
        self.assertEqual(self.manager.scheme, self.manager.Adw.ColorScheme.FORCE_LIGHT)

    def test_dark_without_one_stays_stock(self):
        del self.pictures[THEME_DARK]
        self.theming.apply_theme(THEME_DARK)
        self.assertIsNone(self.paint().base)
        self.assertEqual(self.manager.scheme, self.manager.Adw.ColorScheme.FORCE_DARK)

    def test_a_ready_made_theme_keeps_its_colors_and_sidebar(self):
        self.theming.apply_theme("dracula", store=self.store)
        paint = self.paint()
        self.assertFalse(paint.stock)
        self.assertEqual(paint.values["window_bg"], "#282a36")
        self.assertEqual(paint.values["library_image"], "/w/dracula.png")
        self.assertEqual(paint.values["sidebar_image"], "images/sidebar.png")
        self.assertEqual(paint.folder, Path("/assets/dracula"))
        # Restore after a live preview puts the wallpaper back too.
        self.theming.paint(THEME_DARK, {"window_bg": "#ff0000"})
        self.theming.restore()
        self.assertEqual(self.paint().values["library_image"], "/w/dracula.png")

    def test_the_persons_own_theme_is_painted_as_it_is(self):
        self.theming.apply_theme("mine", store=self.store)
        self.assertEqual(self.paint().values["library_image"], "images/library.png")
        self.assertNotIn("mine", self.asked)

    def test_system_lays_each_slots_own_wallpaper(self):
        self.theming.apply_theme(THEME_SYSTEM, store=self.store,
                                 slots=(THEME_LIGHT, "dracula"))
        self.assertEqual(self.theming.shown_theme_id(), THEME_LIGHT)
        paint = self.paint()
        self.assertTrue(paint.stock)
        self.assertEqual(paint.values["library_image"], "/w/light.png")
        self.assertEqual(self.manager.scheme, self.manager.Adw.ColorScheme.DEFAULT)
        self.manager.flip(True)
        self.assertEqual(self.theming.shown_theme_id(), "dracula")
        self.assertEqual(self.paint().values["library_image"], "/w/dracula.png")
        self.assertEqual(self.manager.scheme, self.manager.Adw.ColorScheme.DEFAULT)

    def test_system_with_a_built_in_slot_and_no_wallpaper(self):
        self.pictures.clear()
        self.theming.apply_theme(THEME_SYSTEM, store=self.store, slots=(THEME_LIGHT, THEME_DARK))
        self.assertIsNone(self.paint().base)

    def test_shown_theme_id_outside_system(self):
        self.theming.apply_theme("nord-light", store=self.store)
        self.assertEqual(self.theming.shown_theme_id(), "nord-light")
        self.assertIsNone(self.paint().values.get("library_image"))


if __name__ == "__main__":
    unittest.main()
