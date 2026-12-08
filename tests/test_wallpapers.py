"""The person's own wallpaper on any theme: files, transparency, config (issue 1235)."""

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

from openemux.core import theme_images, wallpapers
from openemux.core.config import ConfigManager
from openemux.core.contrast import WCAG_AA, contrast_ratio
from openemux.core.custom_themes import KEYS_BY_NAME, ThemeStore, mix
from tests.test_theme_images_store import write_png

WHITE = 0xFFFFFFFF
BLACK = 0x000000FF


class _TmpCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)


class IdTests(unittest.TestCase):
    def test_which_themes_keep_their_wallpaper_apart(self):
        for theme_id in ("light", "dark", "dracula", "nord-light"):
            with self.subTest(theme_id=theme_id):
                self.assertTrue(wallpapers.holds_override(theme_id))
                self.assertFalse(wallpapers.is_own(theme_id))
        for theme_id in ("system", "my-theme", "../x", None, 3):
            with self.subTest(theme_id=theme_id):
                self.assertFalse(wallpapers.holds_override(theme_id))
        self.assertTrue(wallpapers.is_own("my-theme"))

    def test_only_a_known_id_becomes_a_file_name(self):
        self.assertEqual(wallpapers.picture_path("/w", "dracula"), Path("/w/dracula.png"))
        for theme_id in ("../etc/passwd", "my-theme", "system"):
            with self.subTest(theme_id=theme_id), self.assertRaises(ValueError):
                wallpapers.picture_path("/w", theme_id)


class DimTests(unittest.TestCase):
    def test_snap_dim_rounds_to_the_slider_steps_and_clamps(self):
        self.assertEqual(wallpapers.snap_dim(37), 35)
        self.assertEqual(wallpapers.snap_dim("38"), 40)
        self.assertEqual(wallpapers.snap_dim(-10), 0)
        self.assertEqual(wallpapers.snap_dim(99), wallpapers.DIM_MAX)
        self.assertIsNone(wallpapers.snap_dim("much"))
        self.assertIsNone(wallpapers.snap_dim(None))
        self.assertEqual(wallpapers.snap_dim(float("nan"), 40), 40)

    def test_base_dim_is_the_formats_default(self):
        self.assertEqual(wallpapers.base_dim("dark"),
                         round(KEYS_BY_NAME["library_image_dim"].default("dark") * 100))

    def _reads(self, base, values, average, dim):
        surface = values.get("library_bg", KEYS_BY_NAME["library_bg"].default(base))
        shown = mix(average, surface, dim / 100)
        return all(
            contrast_ratio(values.get(key, KEYS_BY_NAME[key].default(base)), shown) >= WCAG_AA
            for key in wallpapers.TEXT_KEYS
        )

    def test_readable_dim_is_the_lowest_step_where_the_text_reads(self):
        for base, average in (("dark", "#ffffff"), ("light", "#202020"), ("dark", "#808080")):
            with self.subTest(base=base, average=average):
                dim = wallpapers.readable_dim(base, {}, average)
                self.assertLess(dim, wallpapers.DIM_MAX)
                self.assertTrue(self._reads(base, {}, average, dim))
                if dim:
                    self.assertFalse(self._reads(base, {}, average, dim - wallpapers.DIM_STEP))

    def test_a_dark_picture_on_a_dark_theme_needs_no_dim(self):
        self.assertEqual(wallpapers.readable_dim("dark", {}, "#000000"), 0)

    def test_a_bright_picture_on_a_dark_theme_needs_a_lot(self):
        self.assertGreater(wallpapers.readable_dim("dark", {}, "#ffffff"), 50)

    def test_text_nothing_can_make_readable_gets_the_top(self):
        values = {"library_bg": "#777777", "text_primary": "#787878"}
        self.assertEqual(wallpapers.readable_dim("dark", values, "#ffffff"), wallpapers.DIM_MAX)

    def test_an_unreadable_average_gives_the_bases_dim(self):
        self.assertEqual(wallpapers.readable_dim("light", {}, None), wallpapers.base_dim("light"))
        self.assertEqual(wallpapers.readable_dim("light", {}, "nope"), wallpapers.base_dim("light"))


class FileTests(_TmpCase):
    def test_store_picture_copies_and_measures(self):
        source = write_png(self.tmp / "mine.jpg.png", color=WHITE)
        folder = self.tmp / "wallpapers"
        dim = wallpapers.store_picture(source, folder, "dark", "dark", {})
        stored = folder / "dark.png"
        self.assertTrue(stored.is_file())
        self.assertEqual(dim, wallpapers.readable_dim("dark", {}, "#ffffff"))
        # The original can go: the copy is what is painted.
        source.unlink()
        self.assertTrue(stored.is_file())
        wallpapers.remove_picture(folder, "dark")
        self.assertFalse(stored.exists())
        wallpapers.remove_picture(folder, "dark")  # nothing there: no error

    def test_a_wallpaper_keeps_more_pixels_than_a_theme(self):
        source = write_png(self.tmp / "big.png", width=80, height=40)
        with mock.patch.object(wallpapers, "MAX_SIDE", 60), \
                mock.patch.object(theme_images, "MAX_SIDE", 20):
            wallpapers.store_picture(source, self.tmp / "w", "light", "light", {})
        self.assertEqual(theme_images.image_size(self.tmp / "w" / "light.png"), (60, 30))

    def test_a_file_that_is_not_a_picture_is_refused_and_nothing_written(self):
        source = self.tmp / "notes.png"
        source.write_text("not a picture")
        with self.assertRaises(theme_images.ThemeImageError):
            wallpapers.store_picture(source, self.tmp / "w", "dracula", "dark", {})
        self.assertFalse((self.tmp / "w" / "dracula.png").exists())


class OwnThemeTests(_TmpCase):
    def setUp(self):
        super().setUp()
        self.store = ThemeStore(self.tmp / "themes")
        self.theme = self.store.create("Mine", "dark", {"card_bg": "#101010"})

    def test_into_theme_takes_the_picture_in_at_its_readable_dim(self):
        source = write_png(self.tmp / "p.png", color=WHITE)
        saved = wallpapers.into_theme(self.store, self.theme, source)
        self.assertEqual(saved.values["library_image"], wallpapers.THEME_PICTURE)
        self.assertEqual(wallpapers.theme_dim(saved),
                         wallpapers.readable_dim("dark", self.theme.values, "#ffffff"))
        self.assertEqual(saved.values["card_bg"], "#101010")
        self.assertIsNotNone(self.store.get("mine").image_path("library"))
        # The staging copy is gone.
        self.assertEqual([p.name for p in (self.tmp / "themes").iterdir()], ["mine"])

    def test_a_refused_picture_leaves_the_theme_as_it_was(self):
        source = self.tmp / "bad.png"
        source.write_text("nope")
        with self.assertRaises(theme_images.ThemeImageError):
            wallpapers.into_theme(self.store, self.theme, source)
        self.assertEqual(self.store.get("mine").values, {"card_bg": "#101010"})
        self.assertEqual([p.name for p in (self.tmp / "themes").iterdir()], ["mine"])

    def test_transparency_and_removal(self):
        saved = wallpapers.into_theme(self.store, self.theme, write_png(self.tmp / "p.png"))
        saved = wallpapers.set_theme_dim(self.store, saved, 15)
        self.assertEqual(wallpapers.theme_dim(self.store.get("mine")), 15)
        cleared = wallpapers.without_picture(self.store, saved)
        self.assertNotIn("library_image", cleared.values)
        self.assertNotIn("library_image_dim", cleared.values)
        self.assertIsNone(self.store.get("mine").image_path("library"))
        self.assertEqual(wallpapers.theme_dim(cleared), wallpapers.base_dim("dark"))

    def test_copy_into_makes_a_wallpaper_the_copys_own(self):
        picture = write_png(self.tmp / "dracula.png", width=80, height=40)
        with mock.patch.object(theme_images, "MAX_SIDE", 20):
            saved = wallpapers.copy_into(self.store, self.theme, picture, 25)
        self.assertEqual(saved.values["library_image_fit"], "cover")
        self.assertEqual(wallpapers.theme_dim(saved), 25)
        self.assertEqual(theme_images.image_size(saved.image_path("library")), (20, 10))


class ConfigTests(_TmpCase):
    def setUp(self):
        super().setUp()
        self.config = ConfigManager(self.tmp / "config.yaml")
        self.addCleanup(self.config.flush)
        self.folder = self.config.store_path("wallpapers")

    def _picture(self, theme_id):
        self.folder.mkdir(parents=True, exist_ok=True)
        return write_png(self.folder / f"{theme_id}.png")

    def test_no_wallpaper_by_default_nor_without_its_file(self):
        self.assertIsNone(self.config.wallpaper("dracula"))
        self.assertEqual(self.config.set_wallpaper_dim("dracula", 37), 35)
        self.assertIsNone(self.config.wallpaper("dracula"))
        picture = self._picture("dracula")
        self.assertEqual(self.config.wallpaper("dracula"), (picture, 35))

    def test_each_theme_keeps_its_own_and_it_survives_a_restart(self):
        self._picture("light")
        self._picture("nord")
        self.config.set_wallpaper_dim("light", 20)
        self.config.set_wallpaper_dim("nord", 60)
        self.config.flush()
        again = ConfigManager(self.tmp / "config.yaml")
        self.assertEqual(again.wallpaper("light")[1], 20)
        self.assertEqual(again.wallpaper("nord")[1], 60)

    def test_an_unreadable_dim_falls_back_and_a_bad_id_is_refused(self):
        self._picture("dark")
        self.assertEqual(self.config.set_wallpaper_dim("dark", "much"), wallpapers.base_dim("dark"))
        with self.assertRaises(ValueError):
            self.config.set_wallpaper_dim("my-theme", 30)

    def test_hand_edited_entries_are_dropped_not_trusted(self):
        self._picture("dracula")
        for raw in ("text", {"dracula": "40"}, {"../x": {"dim": 10}},
                    {"dracula": {"dim": "lots"}}):
            with self.subTest(raw=raw):
                self.config.config.setdefault("ui", {})["wallpapers"] = raw
                self.assertIsNone(self.config.wallpaper("dracula"))
        self.config.config["ui"]["wallpapers"] = {"dracula": {"dim": 41}}
        self.assertEqual(self.config.wallpaper("dracula")[1], 40)

    def test_clearing_forgets_the_entry_and_the_file(self):
        light = self._picture("light")
        dark = self._picture("dark")
        self.config.set_wallpaper_dim("light", 20)
        self.config.set_wallpaper_dim("dark", 30)
        self.config.clear_wallpaper("light")
        self.assertFalse(light.exists())
        self.assertIsNone(self.config.wallpaper("light"))
        self.assertEqual(self.config.wallpaper("dark"), (dark, 30))
        self.config.clear_wallpaper("dark")
        self.assertNotIn("wallpapers", self.config.config["ui"])
        # A theme with no wallpaper kept apart: nothing to delete.
        self.config.clear_wallpaper("my-theme")
        self.config.flush()
        stored = yaml.safe_load((self.tmp / "config.yaml").read_text())
        self.assertNotIn("wallpapers", stored.get("ui", {}))


if __name__ == "__main__":
    unittest.main()
