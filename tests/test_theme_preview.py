"""The theme editor's drawn preview (issue 1011)."""

import unittest

import cairo

from tests.gtk_display import HAVE_DISPLAY, needs_display

if HAVE_DISPLAY:
    from openemux.core.custom_themes import Theme
    from openemux.ui.theme_preview import (
        LAYOUT_TABLE,
        NARROW_PREVIEW_HEIGHT,
        PREVIEW_HEIGHT,
        ThemePreview,
        draw_preview,
    )

LABELS = {
    "title": "Super Nintendo",
    "consoles": ["Super Nintendo", "Game Boy Advance", "Mega Drive"],
    "favorites": "Favorites",
    "games": ["Star Pilot", "Cave Run", "Puzzle Tower"],
    "console": "SNES",
    "played": "Last played yesterday",
    "play": "Play",
    "achievements": "12/20 · 60%",
    "achievements_share": 0.6,
    "columns": ["Title", "Release date"],
    "dates": ["1991", "1994", "1996"],
}


def _pixel(surface, x, y):
    surface.flush()
    data = surface.get_data()
    offset = y * surface.get_stride() + x * 4
    b, g, r = data[offset], data[offset + 1], data[offset + 2]
    return f"#{r:02x}{g:02x}{b:02x}"


@needs_display
class DrawPreviewTests(unittest.TestCase):
    def colors(self, **changes):
        return Theme("t", "T", "dark", changes).effective_values()

    def draw(self, width, height, colors, **kw):
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
        draw_preview(cairo.Context(surface), width, height, colors, LABELS, **kw)
        return surface

    def test_wide_shows_sidebar_library_and_details(self):
        surface = self.draw(
            640, 300, self.colors(sidebar_bg="#ff0000", library_bg="#00ff00",
                                  details_bg="#0000ff", headerbar_bg="#123456"),
        )
        self.assertEqual(_pixel(surface, 5, 250), "#ff0000")
        self.assertEqual(_pixel(surface, 300, 290), "#00ff00")
        # The details are a dialog over the library (issue 1060): the
        # library shows below and beside it.
        self.assertEqual(_pixel(surface, 620, 285), "#0000ff")
        self.assertEqual(_pixel(surface, 600, 296), "#00ff00")
        self.assertEqual(_pixel(surface, 636, 150), "#00ff00")
        self.assertEqual(_pixel(surface, 300, 3), "#123456")

    def test_table_rows_under_the_cards_stripe_the_middle_one(self):
        # Issue 1059: three Table rows, the second on the alternate color.
        surface = self.draw(640, 300, self.colors(library_bg="#00ff00", row_alt_bg="#ff00ff"))
        self.assertEqual(_pixel(surface, 300, 184), "#ff00ff")
        self.assertEqual(_pixel(surface, 300, 166), "#00ff00")
        self.assertEqual(_pixel(surface, 300, 202), "#00ff00")

    def test_over_a_library_picture_the_stripe_is_half_transparent(self):
        # As the app paints it (theme_css): the picture shows through.
        from gi.repository import GdkPixbuf
        pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 40, 40)
        pixbuf.fill(0x000000FF)
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 640, 300)
        draw_preview(cairo.Context(surface), 640, 300,
                     self.colors(row_alt_bg="#ffffff"), LABELS,
                     {"library": (pixbuf, "cover")})
        self.assertIn(_pixel(surface, 300, 184), ("#7f7f7f", "#808080"))

    def test_colors_without_the_stripe_derive_it(self):
        colors = self.colors(library_bg="#000000")
        del colors["row_alt_bg"]
        surface = self.draw(640, 300, colors)
        self.assertEqual(_pixel(surface, 300, 184), "#0d0d0d")

    def test_a_short_drawing_leaves_the_rows_out(self):
        surface = self.draw(640, 170, self.colors(library_bg="#00ff00", row_alt_bg="#ff00ff"))
        self.assertEqual(_pixel(surface, 300, 165), "#00ff00")

    def test_the_details_dialog_has_an_achievements_bar(self):
        colors = self.colors(details_bg="#0000ff", accent_button_bg="#ff0000",
                             text_primary="#ffffff", shadow_strength=0, corner_radius=0)
        surface = self.draw(640, 300, colors)
        # The dialog starts at 640 - 130 - 8; the bar 152px below its top.
        left, bar = 502 + 10, 30 + 10 + 153
        inner = 130 - 20
        self.assertEqual(_pixel(surface, left + 5, bar), "#ff0000")
        filled_end = left + int(inner * LABELS["achievements_share"])
        # The trough: white at 15% on the dialog's blue.
        self.assertEqual(_pixel(surface, filled_end + 10, bar), "#2626ff")
        self.assertEqual(_pixel(surface, left + 5, bar + 10), "#0000ff")

    def test_the_details_dialog_is_cut_when_the_preview_is_short(self):
        colors = self.colors(details_bg="#0000ff", library_bg="#00ff00", shadow_strength=0)
        surface = self.draw(640, 120, colors)
        self.assertEqual(_pixel(surface, 620, 110), "#00ff00")
        self.assertEqual(_pixel(surface, 628, 60), "#0000ff")

    def test_the_table_layout(self):
        colors = self.colors(library_bg="#000000", accent_button_bg="#ff0000",
                             selection_bg="#00ff00", corner_radius=0)
        surface = self.draw(400, 300, colors, layout=LAYOUT_TABLE)
        sidebar = 400 // 3  # the 300px sidebar, capped at a third
        # The first row is selected: the accent at 30% over the library.
        first_row = 30 + 18 + 4
        self.assertEqual(_pixel(surface, sidebar + 9, first_row + 2), "#4c0000")
        # Each row has a small cover in the selection color.
        self.assertEqual(_pixel(surface, sidebar + 8 + 9, first_row + 8), "#00ff00")
        second_row = first_row + 24 + 2
        # The second row is on the alternate row color (issue 1059), here
        # derived from the black library.
        self.assertEqual(_pixel(surface, sidebar + 9, second_row + 2), "#0d0d0d")
        self.assertEqual(_pixel(surface, sidebar + 8 + 9, second_row + 8), "#00ff00")
        # No card grid: nothing where the grid's first card would be.
        grid = self.draw(400, 300, colors)
        self.assertNotEqual(_pixel(grid, sidebar + 30, 100), _pixel(surface, sidebar + 30, 100))

    def test_narrow_drops_the_details_pane(self):
        surface = self.draw(380, 170, self.colors(details_bg="#0000ff", library_bg="#00ff00"))
        self.assertEqual(_pixel(surface, 370, 160), "#00ff00")


@needs_display
class ThemePreviewWidgetTests(unittest.TestCase):
    def test_it_repaints_with_new_colors(self):
        colors = Theme("t", "T", "light").effective_values()
        preview = ThemePreview(LABELS, colors)
        self.assertEqual(preview.get_content_height(), PREVIEW_HEIGHT)
        self.assertGreater(PREVIEW_HEIGHT, NARROW_PREVIEW_HEIGHT)
        changed = dict(colors, library_bg="#00ff00")
        preview.set_colors(changed)
        self.assertIs(preview.colors, changed)
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 640, 300)
        preview._draw(None, cairo.Context(surface), 640, 300)
        self.assertEqual(_pixel(surface, 300, 290), "#00ff00")
        # The rounded corner is clipped away.
        self.assertEqual(surface.get_data()[3], 0)

    def test_it_draws_the_layout_it_was_given(self):
        colors = Theme("t", "T", "dark", {"library_bg": "#000000"}).effective_values()
        self.assertEqual(ThemePreview(LABELS, colors).layout, "grid")
        preview = ThemePreview(LABELS, colors, LAYOUT_TABLE)
        self.assertEqual(preview.layout, LAYOUT_TABLE)
        drawn = cairo.ImageSurface(cairo.FORMAT_ARGB32, 400, 300)
        preview._draw(None, cairo.Context(drawn), 400, 300)
        direct = cairo.ImageSurface(cairo.FORMAT_ARGB32, 400, 300)
        draw_preview(cairo.Context(direct), 400, 300, colors, LABELS, layout=LAYOUT_TABLE)
        self.assertEqual(_pixel(drawn, 140, 60), _pixel(direct, 140, 60))


if __name__ == "__main__":
    unittest.main()
