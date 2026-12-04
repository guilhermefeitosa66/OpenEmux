"""The 3D box in Game details' Summary (issue 1082)."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display

if HAVE_DISPLAY:
    from gi.repository import GdkPixbuf, Gsk, Gtk

    from openemux.ui import box_art
    from openemux.ui.box_art import BoxArt, fit, renders_3d


@needs_display
class FitTests(unittest.TestCase):
    def test_a_cover_keeps_its_shape_inside_the_box(self):
        from openemux.ui.box_art import BOX_HEIGHT, BOX_WIDTH

        self.assertEqual(fit(100, 140), (BOX_WIDTH, BOX_WIDTH * 1.4))
        width, height = fit(400, 200)
        self.assertEqual(width, BOX_WIDTH)
        self.assertEqual(height, BOX_WIDTH / 2)
        self.assertEqual(fit(0, 10), (float(BOX_WIDTH), float(BOX_HEIGHT)))


@needs_display
class BoxArtTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.cover = self.tmp / "cover.png"
        pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 10, 14)
        pixbuf.fill(0xAA3311FF)
        pixbuf.savev(str(self.cover), "png", [], [])

    def test_renders_3d_is_every_renderer_but_cairo(self):
        self.assertFalse(renders_3d(None))
        self.assertFalse(renders_3d(Gsk.CairoRenderer()))
        self.assertTrue(renders_3d(mock.Mock()))

    def test_a_cover_loads_and_a_bad_one_draws_nothing(self):
        box = BoxArt(self.cover)
        self.assertIsNotNone(box.texture)
        broken = self.tmp / "broken.png"
        broken.write_bytes(b"not a png")
        with self.assertLogs(box_art.logger, "INFO"):
            self.assertFalse(box.set_cover(broken))
        self.assertIsNone(box.texture)
        self.assertFalse(box.set_cover(None))

    def test_an_unrealized_box_draws_flat(self):
        self.assertFalse(BoxArt().three_d())
        box = BoxArt()
        native = mock.Mock()
        native.get_renderer.return_value = mock.Mock()
        with mock.patch.object(box, "get_native", return_value=native):
            self.assertTrue(box.three_d())

    def _draw(self, box, three_d):
        snapshot = Gtk.Snapshot()
        with mock.patch.object(box, "three_d", return_value=three_d):
            box.do_snapshot(snapshot)
        return snapshot.to_node()

    def test_it_draws_in_3d_flat_or_not_at_all(self):
        box = BoxArt(self.cover)
        self.assertIsNotNone(self._draw(box, True))
        self.assertIsNotNone(self._draw(box, False))
        self.assertIsNone(self._draw(BoxArt(), True))


if __name__ == "__main__":
    unittest.main()
