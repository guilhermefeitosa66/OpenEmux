"""Image files shown in a Gtk.Picture are decoded by the app (issue 1098)."""

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display

if HAVE_DISPLAY:
    from gi.repository import Gdk, GdkPixbuf, GLib, Gtk

    from openemux.ui import image_files
    from openemux.ui.image_files import load_texture, picture_for_file, set_picture_file


def _pixbuf(width=4, height=6):
    pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, width, height)
    pixbuf.fill(0x336699FF)
    return pixbuf


@needs_display
class ImageFilesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.png = self.tmp / "cover.png"
        _pixbuf().savev(str(self.png), "png", [], [])

    def assertDecoded(self, texture, size=(4, 6)):
        self.assertIsInstance(texture, Gdk.Texture)
        self.assertEqual((texture.get_width(), texture.get_height()), size)

    def test_no_path_is_no_texture(self):
        self.assertIsNone(load_texture(None))
        self.assertIsNone(load_texture(""))

    def test_a_png_decodes_to_a_texture(self):
        self.assertDecoded(load_texture(self.png))
        self.assertDecoded(load_texture(str(self.png)))

    def test_a_file_with_no_extension_decodes_by_its_content(self):
        bare = self.tmp / "cover"
        shutil.copy(self.png, bare)
        self.assertDecoded(load_texture(bare))

    def test_a_webp_decodes_to_a_texture(self):
        webp = self.tmp / "cover.webp"
        try:
            _pixbuf().savev(str(webp), "webp", [], [])
        except GLib.Error:
            self.skipTest("gdk-pixbuf cannot write WebP here")
        self.assertDecoded(load_texture(webp))

    def test_gdk_pixbuf_is_the_fallback(self):
        error = GLib.Error("no loader")
        with mock.patch.object(
            image_files.Gdk.Texture, "new_from_filename", side_effect=error
        ), mock.patch.object(
            image_files.GdkPixbuf.Pixbuf, "new_from_file", return_value=_pixbuf(8, 2)
        ) as load:
            texture = load_texture(self.png)
        load.assert_called_once_with(str(self.png))
        self.assertDecoded(texture, (8, 2))

    def test_a_file_nothing_can_read_is_no_texture(self):
        bad = self.tmp / "bad.webp"
        bad.write_text("not a picture")
        with self.assertLogs(image_files.logger, "WARNING"):
            self.assertIsNone(load_texture(bad))
        # A missing file is the ordinary "no image": nothing to log.
        with self.assertNoLogs(image_files.logger):
            self.assertIsNone(load_texture(self.tmp / "missing.png"))

    def test_set_picture_file_shows_or_clears(self):
        picture = Gtk.Picture()
        self.assertTrue(set_picture_file(picture, self.png))
        self.assertDecoded(picture.get_paintable())
        self.assertFalse(set_picture_file(picture, None))
        self.assertIsNone(picture.get_paintable())
        set_picture_file(picture, self.png)
        bad = self.tmp / "bad.png"
        bad.write_text("not a picture")
        with self.assertLogs(image_files.logger, "WARNING"):
            self.assertFalse(set_picture_file(picture, bad))
        self.assertIsNone(picture.get_paintable())

    def test_picture_for_file_is_a_picture_of_the_decoded_image(self):
        picture = picture_for_file(self.png)
        self.assertIsInstance(picture, Gtk.Picture)
        self.assertDecoded(picture.get_paintable())
        self.assertIsNone(picture_for_file(None).get_paintable())


if __name__ == "__main__":
    unittest.main()
