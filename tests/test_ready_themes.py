"""The ready-made themes (issue 1012): ids, values, pictures, contrast."""

import re
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml

from openemux.core import ready_themes, theme_images
from openemux.core.custom_themes import (
    THEME_FILE,
    ThemeStore,
    contrast_problems,
    validate_values,
)
from openemux.core.theme import (
    READY_MADE,
    is_custom_theme_id,
    is_ready_made,
    normalize_theme,
)


#: The issue's values for the project's own theme (issue 1597), exactly.
OPENEMUX_VALUES = {
    "window_bg": "#08060f", "sidebar_bg": "#0e0a1c", "headerbar_bg": "#0e0a1c",
    "library_bg": "#08060f", "row_alt_bg": "#0e0a1c", "card_bg": "#151029",
    "popover_bg": "#151029", "details_bg": "#08060f", "console_list_bg": "#0e0a1c",
    "text_primary": "#f4f1ff", "text_secondary": "#a9a2c4",
    "sidebar_text_primary": "#f4f1ff", "sidebar_text_secondary": "#a9a2c4",
    "accent": "#ffd21e", "selection_bg": "#2a2148", "accent_button_bg": "#7340d6",
    "accent_button_fg": "#ffffff", "border_color": "#2a2148", "corner_radius": 18,
    "shadow_color": "#000000", "shadow_strength": 0.35, "icon_color": "#8b5cf6",
}


def pictured():
    """Every ready-made theme with a background picture: all but OpenEmux."""
    return [theme for theme in ready_themes.all_themes() if theme.id != "openemux"]


class ReadyThemeTests(unittest.TestCase):
    def test_the_ids_in_their_order(self):
        # The same ids on Android; OpenEmux, the project's own, first.
        self.assertEqual(READY_MADE, ("openemux", "pastel", "dracula", "kitty", "neon", "tokyo-night",
                                      "rose-pine", "rose-pine-dawn", "nord", "nord-light",
                                      "gruvbox", "gruvbox-light",
                                      "solarized", "solarized-light",
                                      "everforest", "everforest-light"))
        self.assertEqual([theme.id for theme in ready_themes.all_themes()], list(READY_MADE))

    def test_openemux_is_the_issues_values_with_no_picture(self):
        theme = ready_themes.get("openemux")
        self.assertEqual((theme.name, theme.base), ("OpenEmux", "dark"))
        self.assertEqual(theme.values, OPENEMUX_VALUES)
        self.assertIsNone(theme.image_path("library"))
        self.assertFalse((theme.folder / "images").exists())

    def test_openemux_passes_the_contrast_check(self):
        self.assertEqual(contrast_problems(ready_themes.get("openemux")), [])

    def test_each_has_its_picture_and_a_valid_base(self):
        for theme in pictured():
            self.assertIn(theme.base, ("light", "dark"))
            self.assertEqual(theme.folder, ready_themes.ASSETS_DIR / theme.id)
            # The value as Android writes it, with the desktop's PNG.
            self.assertEqual(theme.values["library_image"], "images/library.png")
            path = theme.image_path("library")
            self.assertIsNotNone(path, theme.id)
            self.assertEqual(path, theme.folder / "images" / "library.png")
            self.assertEqual(theme_images.sniff(path), "png")
            self.assertTrue((theme.folder / "library.svg").is_file())
            # Lightweight: the package should barely grow.
            self.assertLess(path.stat().st_size, 200_000)

    def test_loaded_from_the_shipped_yaml_with_nothing_dropped(self):
        for theme_id in READY_MADE:
            raw = yaml.safe_load(
                (ready_themes.ASSETS_DIR / theme_id / THEME_FILE).read_text(encoding="utf-8")
            )
            settings = {k: v for k, v in raw.items() if k not in ("version", "name", "base")}
            theme = ready_themes.get(theme_id)
            # Every key is one the desktop knows, every value in range.
            self.assertEqual(theme.values, validate_values(raw), theme_id)
            self.assertEqual(theme.values, settings, theme_id)
            self.assertEqual((theme.id, theme.name, theme.base),
                             (theme_id, raw["name"], raw["base"]))

    def test_the_names_shared_with_android(self):
        names = {theme.id: (theme.name, theme.base) for theme in ready_themes.all_themes()}
        self.assertEqual(names, {
            "openemux": ("OpenEmux", "dark"),
            "pastel": ("Pastel", "light"), "dracula": ("Dracula", "dark"),
            "kitty": ("Kitty", "dark"), "neon": ("Neon", "dark"),
            "tokyo-night": ("Tokyo Night", "dark"), "rose-pine": ("Rosé Pine", "dark"),
            "rose-pine-dawn": ("Rosé Pine Dawn", "light"), "nord": ("Nord", "dark"),
            "nord-light": ("Nord Light", "light"), "gruvbox": ("Gruvbox", "dark"),
            "gruvbox-light": ("Gruvbox Light", "light"),
            "solarized": ("Solarized", "dark"), "solarized-light": ("Solarized Light", "light"),
            "everforest": ("Everforest", "dark"), "everforest-light": ("Everforest Light", "light"),
        })

    def test_dracula_sidebar_text_is_the_foreground_not_pink(self):
        # Pink (#ff79c6) on every console name pulled the eye to the sidebar;
        # Dracula keeps its accents for small spots, the text is its foreground.
        values = ready_themes.get("dracula").values
        self.assertEqual(values["sidebar_text_primary"], values["text_primary"])
        self.assertEqual(values["sidebar_text_primary"], "#f8f8f2")
    def test_gruvbox_sidebar_text_is_the_body_foreground_not_an_accent(self):
        # Bright colors go on the accent, icons, accent buttons and selection only.
        for theme_id, foreground in (("gruvbox", "#ebdbb2"), ("gruvbox-light", "#3c3836")):
            values = ready_themes.get(theme_id).values
            self.assertEqual(values["sidebar_text_primary"], values["text_primary"], theme_id)
            self.assertEqual(values["text_primary"], foreground, theme_id)
            self.assertNotIn(values["sidebar_text_primary"],
                             (values["accent"], values["icon_color"], values["accent_button_bg"]))

    def test_sidebar_text_is_never_brighter_than_the_body_text(self):
        # The sidebar must not pull the eye away from the library: its text
        # takes the palette's foreground, and only the accent, the icons and
        # the selection carry the bright colors.
        for theme_id in ("rose-pine", "rose-pine-dawn"):
            theme = ready_themes.get(theme_id)
            self.assertEqual(theme.values["sidebar_text_primary"], theme.values["text_primary"])
            self.assertEqual(theme.values["sidebar_text_secondary"],
                             theme.values["text_secondary"])

    def test_contrast_passes_with_the_picture_at_its_default_dim(self):
        with TemporaryDirectory() as cache:
            for theme in pictured():
                # A fraction in the theme, a percentage for the renderer.
                dim = int(round(theme.effective("library_image_dim") * 100))
                blur = theme.effective("library_image_blur")
                out = theme_images.render(theme.image_path("library"), dim, blur,
                                          theme.effective("library_bg"), cache)
                average = theme_images.average_color(out)
                self.assertEqual(contrast_problems(theme, {"library": average}), [], theme.id)

    #: The window shapes the pictures are drawn for, at a fraction of their
    #: pixels (the shape decides the layout; the count only the sharpness):
    #: 16:10, 16:9, 21:9, 32:9, and a narrow window in the adaptive layout.
    SHAPES = ((640, 400), (768, 432), (1008, 432), (1280, 360), (260, 450))

    def test_contrast_passes_with_the_drawing_at_every_window_shape(self):
        with TemporaryDirectory() as cache:
            for theme in pictured():
                dim = int(round(theme.effective("library_image_dim") * 100))
                blur = theme.effective("library_image_blur")
                for size in self.SHAPES:
                    out = theme_images.render(
                        theme.folder / "library.svg", dim, blur, theme.effective("library_bg"),
                        cache, size=size, fallback=theme.image_path("library"),
                    )
                    self.assertEqual(theme_images.image_size(out), size)
                    average = theme_images.average_color(out)
                    self.assertEqual(contrast_problems(theme, {"library": average}), [],
                                     (theme.id, size))

    def test_each_drawing_adapts_to_the_window_shape(self):
        for theme in pictured():
            text = (theme.folder / "library.svg").read_text(encoding="utf-8")
            root = re.search(r"<svg\b[^>]*>", text).group(0)
            # A size to write over, and no viewBox fixing one shape.
            self.assertIn('width="1600" height="1000"', root, theme.id)
            self.assertNotIn("viewBox", root, theme.id)
            layers = re.findall(r"<svg\b[^>]*>", text)[1:]
            self.assertTrue(layers, theme.id)
            for layer in layers:
                self.assertIn('overflow="visible"', layer, theme.id)
                self.assertRegex(layer, r'preserveAspectRatio="x(Min|Mid|Max)Y(Min|Max) meet"')

    def test_the_scene_reaches_both_sides_of_an_ultrawide_window(self):
        width, height = 1280, 360
        with TemporaryDirectory() as tmp:
            for theme in pictured():
                drawing = theme.folder / "library.svg"
                text = drawing.read_text(encoding="utf-8")
                # The same picture with only its sky: what is not the scene.
                sky_only = Path(tmp) / f"{theme.id}.svg"
                sky_only.write_text(re.sub(r'<svg width="100%".*?</svg>', "", text, flags=re.S))
                scene = theme_images.rasterise_svg(drawing, width, height)
                sky = theme_images.rasterise_svg(sky_only, width, height)
                stride, channels = scene.get_rowstride(), scene.get_n_channels()
                scene_px, sky_px = scene.get_pixels(), sky.get_pixels()

                def drawn(columns, stride=stride, channels=channels,
                          scene_px=scene_px, sky_px=sky_px):
                    for y in range(int(height * 0.7), height):
                        for x in columns:
                            at = y * stride + x * channels
                            if scene_px[at:at + 3] != sky_px[at:at + 3]:
                                return True
                    return False

                # Something of the scene in the bottom of both outer sixths,
                # not only in the middle of the window.
                self.assertTrue(drawn(range(0, width // 6, 4)), (theme.id, "left"))
                self.assertTrue(drawn(range(width - width // 6, width, 4)), (theme.id, "right"))

    def test_the_fallback_is_the_drawing_at_its_design_size(self):
        for theme in pictured():
            self.assertEqual(theme_images.image_size(theme.image_path("library")), (1600, 1000))

    def test_a_fresh_copy_every_time(self):
        first = ready_themes.get("neon")
        first.values["card_bg"] = "#000000"
        self.assertNotEqual(ready_themes.get("neon").values["card_bg"], "#000000")

    def test_any_other_id_is_none(self):
        for theme_id in ("nope", "dark", "system", "../neon", ""):
            self.assertIsNone(ready_themes.get(theme_id), theme_id)


class ReservedIdTests(unittest.TestCase):
    def test_ready_ids_are_not_custom_but_are_valid_settings(self):
        for theme_id in READY_MADE:
            self.assertTrue(is_ready_made(theme_id))
            self.assertFalse(is_custom_theme_id(theme_id))
            self.assertEqual(normalize_theme(theme_id), theme_id)
        self.assertFalse(is_ready_made("midnight"))

    def test_the_store_serves_them_and_never_gives_their_ids_away(self):
        with TemporaryDirectory() as tmp:
            store = ThemeStore(Path(tmp))
            self.assertEqual(store.get("dracula").name, "Dracula")
            self.assertEqual(store.new_id("Dracula"), "dracula-2")
            self.assertEqual(store.new_id("Tokyo Night"), "tokyo-night-2")
            self.assertEqual(store.new_id("Rose Pine"), "rose-pine-2")
            self.assertEqual(store.new_id("Nord"), "nord-2")
            self.assertEqual(store.new_id("Gruvbox"), "gruvbox-2")
            self.assertEqual(store.new_id("Gruvbox Light"), "gruvbox-light-2")
            self.assertEqual(store.new_id("Solarized"), "solarized-2")
            self.assertEqual(store.new_id("Everforest"), "everforest-2")
            self.assertEqual(store.list(), [])

    def test_duplicating_one_gives_an_editable_copy_with_its_picture(self):
        with TemporaryDirectory() as tmp:
            store = ThemeStore(Path(tmp))
            copy = store.duplicate("kitty", "Kitty (copy)")
            self.assertTrue(is_custom_theme_id(copy.id))
            loaded = store.get(copy.id)
            self.assertEqual(loaded.values, ready_themes.get("kitty").values)
            self.assertTrue(loaded.image_path("library").is_file())


if __name__ == "__main__":
    unittest.main()
