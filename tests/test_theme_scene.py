"""A ready-made scene taken apart into a sky and anchored layers."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from openemux.core import ready_themes, theme_scene

SCENE = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="1600" height="1000">'
    '<defs><linearGradient id="g"><stop offset="0" stop-color="#123456"/></linearGradient></defs>'
    '<rect width="100%" height="100%" fill="url(#g)"/>'
    '<svg width="100%" height="100%" viewBox="0 0 1600 1000" '
    'preserveAspectRatio="xMaxYMin meet" overflow="visible">'
    '<rect x="1400" y="100" width="100" height="100" fill="#ff0000"/></svg>'
    '<svg width="100%" height="100%" viewBox="0 0 1600 1000" '
    'preserveAspectRatio="xMidYMax meet" overflow="visible"><g/></svg>'
    '</svg>'
)


class ParseTests(unittest.TestCase):
    def test_sky_defs_and_layers_with_their_anchors(self):
        scene = theme_scene.parse(SCENE)
        self.assertIn("linearGradient", scene.defs)
        self.assertTrue(scene.sky.startswith('<rect width="100%" height="100%"'))
        self.assertEqual([(layer.align_x, layer.align_y) for layer in scene.layers],
                         [(1.0, 0.0), (0.5, 1.0)])
        self.assertIn("#ff0000", scene.layers[0].body)

    def test_not_in_layers_is_none(self):
        self.assertIsNone(theme_scene.parse('<svg viewBox="0 0 10 10"><rect/></svg>'))
        self.assertIsNone(theme_scene.parse('<svg><rect width="100%" height="100%"/></svg>'))

    def test_no_defs_is_empty_defs(self):
        scene = theme_scene.parse(SCENE.replace(SCENE[SCENE.index("<defs>"):
                                                      SCENE.index("</defs>") + 7], ""))
        self.assertEqual(scene.defs, "")

    def test_load_reads_a_file_and_survives_a_missing_one(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "s.svg"
            path.write_text(SCENE)
            self.assertEqual(len(theme_scene.load(path).layers), 2)
            with self.assertLogs(theme_scene.logger, "WARNING"):
                self.assertIsNone(theme_scene.load(Path(tmp) / "missing.svg"))


class GeometryTests(unittest.TestCase):
    def setUp(self):
        self.top_right, self.bottom = theme_scene.parse(SCENE).layers

    def test_placement_fits_the_box_and_pins_it(self):
        self.assertEqual(theme_scene.placement(self.top_right, 1600, 1000), (1.0, 0.0, 0.0))
        # Twice as wide: the height decides the scale, the box goes right.
        self.assertEqual(theme_scene.placement(self.top_right, 3200, 1000), (1.0, 1600.0, 0.0))
        self.assertEqual(theme_scene.placement(self.bottom, 3200, 1000), (1.0, 800.0, 0.0))
        # Narrow: the width decides, the box goes to the bottom.
        self.assertEqual(theme_scene.placement(self.bottom, 800, 1000), (0.5, 0.0, 500.0))

    def test_visible_rect_in_design_units(self):
        self.assertEqual(theme_scene.visible_rect(self.bottom, 3200, 1000),
                         (-800.0, 0.0, 3200.0, 1000.0))
        self.assertEqual(theme_scene.visible_rect(self.bottom, 800, 1000),
                         (0.0, -1000.0, 1600.0, 2000.0))

    def test_intersect_and_contains(self):
        self.assertEqual(theme_scene.intersect((0, 0, 10, 10), (5, 5, 10, 10)), (5, 5, 5, 5))
        self.assertIsNone(theme_scene.intersect((0, 0, 10, 10), (10, 0, 5, 5)))
        self.assertTrue(theme_scene.contains((0, 0, 10, 10), (0.2, 0, 10, 10)))
        self.assertFalse(theme_scene.contains((0, 0, 10, 10), (2, 0, 10, 10)))
        self.assertFalse(theme_scene.contains((0, 0, 10, 10), (0, -2, 5, 5)))

    def test_shown_and_wanted_parts(self):
        self.assertIsNone(theme_scene.shown_part(self.bottom, 1600, 1000))  # bounds unknown
        self.assertIsNone(theme_scene.wanted_part(self.bottom, 1600, 1000))
        self.bottom.bounds = (-3000, 600, 7600, 400)
        self.assertEqual(theme_scene.shown_part(self.bottom, 1600, 1000), (0, 600, 1600, 400))
        # The shown part and a quarter of the visible width on each side.
        self.assertEqual(theme_scene.wanted_part(self.bottom, 1600, 1000),
                         (-400.0, 600, 2400.0, 400))

    def test_pixel_size_is_capped(self):
        self.assertEqual(theme_scene.pixel_size((0, 0, 100.2, 50), 2), (201, 100, 2))
        width, height, scale = theme_scene.pixel_size((0, 0, 8000, 4000), 2)
        self.assertLessEqual(width * height, theme_scene.MAX_LAYER_PIXELS * 1.01)
        self.assertLess(scale, 2)
        self.assertEqual(theme_scene.pixel_size((0, 0, 0, 0), 1)[:2], (1, 1))


class DrawingTests(unittest.TestCase):
    def test_sky_and_layer_rasterise_at_their_size(self):
        scene = theme_scene.parse(SCENE)
        sky = theme_scene.rasterise(theme_scene.sky_svg(scene, 8, 32), 8, 32)
        self.assertEqual((sky.get_width(), sky.get_height()), (8, 32))
        self.assertEqual(sky.get_pixels()[:3], bytes((0x12, 0x34, 0x56)))
        layer = theme_scene.rasterise(
            theme_scene.layer_svg(scene, scene.layers[0], (1400, 100, 100, 100), 20, 20), 20, 20)
        self.assertEqual(layer.get_pixels()[:4], bytes((255, 0, 0, 255)))

    def test_alpha_bounds(self):
        scene = theme_scene.parse(SCENE)
        layer = theme_scene.rasterise(
            theme_scene.layer_svg(scene, scene.layers[0], (1300, 0, 300, 300), 30, 30), 30, 30)
        self.assertEqual(theme_scene.alpha_bounds(layer), (10, 10, 20, 20))
        empty = theme_scene.rasterise(
            theme_scene.layer_svg(scene, scene.layers[1], (0, 0, 100, 100), 10, 10), 10, 10)
        self.assertIsNone(theme_scene.alpha_bounds(empty))

    def test_content_bounds_hold_the_drawing(self):
        scene = theme_scene.parse(SCENE)
        x, y, w, h = theme_scene.content_bounds(scene, scene.layers[0])
        self.assertTrue(theme_scene.contains((x, y, w, h), (1400, 100, 100, 100)))
        self.assertLess(w, 100 + 4 * theme_scene.PROBE_PAD)
        self.assertIsNone(theme_scene.content_bounds(scene, scene.layers[1]))

    def test_a_layer_that_cannot_be_drawn_has_no_bounds(self):
        scene = theme_scene.parse(SCENE)
        error = theme_scene.GLib.Error("broken")
        with mock.patch.object(theme_scene, "rasterise", side_effect=error), \
             self.assertLogs(theme_scene.logger, "WARNING"):
            self.assertIsNone(theme_scene.content_bounds(scene, scene.layers[0]))

    def test_measured(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "s.svg"
            path.write_text(SCENE)
            scene = theme_scene.measured(path)
            self.assertIsNotNone(scene.layers[0].bounds)
            self.assertIsNone(scene.layers[1].bounds)
            path.write_text("<svg/>")
            self.assertIsNone(theme_scene.measured(path))

    def test_every_ready_made_scene_comes_apart(self):
        # OpenEmux (issue 1597) is colors alone, with no picture to draw.
        for theme in ready_themes.all_themes():
            if theme.id == "openemux":
                self.assertFalse((theme.folder / "library.svg").exists())
                continue
            scene = theme_scene.measured(theme.folder / "library.svg")
            self.assertIsNotNone(scene, theme.id)
            self.assertTrue(all(layer.bounds for layer in scene.layers), theme.id)


if __name__ == "__main__":
    unittest.main()
