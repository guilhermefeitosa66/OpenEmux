"""tools/make_see_through_layers.py: each console's see-through layers (issue 1236)."""

import base64
import contextlib
import importlib.util
import io
import re
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from openemux.core.cartridge_render import rsvg_available

try:
    from PIL import Image, ImageDraw
except ImportError:  # pragma: no cover - Pillow is a dev dependency, absent on Python 3.10
    Image = None

ASSETS = Path(__file__).resolve().parents[1] / "src" / "openemux" / "ui" / "assets" / "images" / "cartridges"


def _load_tool():
    path = Path(__file__).resolve().parents[1] / "tools" / "make_see_through_layers.py"
    spec = importlib.util.spec_from_file_location("make_see_through_layers", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


tool = _load_tool() if Image is not None and rsvg_available() else None

SIZE = (120, 80)
WINDOW = (40, 10, 80, 40)  # left, top, right, bottom


def white_shell():
    """A light shell with a groove, an outline and a transparent label window."""
    shell = Image.new("RGBA", SIZE, (0, 0, 0, 0))
    draw = ImageDraw.Draw(shell)
    draw.rectangle([10, 5, 109, 74], fill=(200, 200, 200, 255))
    draw.line([15, 60, 104, 60], fill=(150, 150, 150, 255), width=2)  # a groove
    draw.rectangle(WINDOW, fill=(10, 10, 10, 160))  # the lip's shadow over the label
    window = Image.new("L", SIZE, 0)
    ImageDraw.Draw(window).rectangle(WINDOW, fill=255)
    return shell, window


def white_svg(shell, name="X-white.svg"):
    out = io.BytesIO()
    shell.save(out, "PNG")
    payload = base64.b64encode(out.getvalue()).decode("ascii")
    return f"""<?xml version="1.0" encoding="UTF-8" standalone="no"?>
<svg
   width="120"
   height="80"
   viewBox="0 0 120 80"
   sodipodi:docname="{name}"
   xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape"
   xmlns:sodipodi="http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd"
   xmlns:xlink="http://www.w3.org/1999/xlink"
   xmlns="http://www.w3.org/2000/svg"><g
     id="layer1"><rect
       id="rect1"
       inkscape:label="label-clip"
       x="{WINDOW[0]}"
       y="{WINDOW[1]}"
       width="{WINDOW[2] - WINDOW[0] + 1}"
       height="{WINDOW[3] - WINDOW[1] + 1}"
       style="fill:#00ff00" /><image
       inkscape:label="frame"
       width="120"
       height="80"
       preserveAspectRatio="none"
       xlink:href="data:image/png;base64,{payload}"
       id="image1"
       x="0"
       y="0" /></g></svg>
"""


def gold(image, box):
    """How many contact-gold pixels ``image`` has inside ``box``."""
    left, top, right, bottom = box
    return sum(
        1
        for x in range(left, right)
        for y in range(top, bottom)
        if image.getpixel((x, y)) == tool.CONTACT_RGB + (255,)
    )


@unittest.skipUnless(tool is not None, "needs Pillow and librsvg's typelib")
class ClearnessTests(unittest.TestCase):
    def setUp(self):
        self.shell, self.window = white_shell()

    def test_flat_faces_are_clear_and_relief_is_not(self):
        clear = tool.clearness(self.shell, self.window)
        self.assertEqual(clear.getpixel((25, 30)), 255)
        self.assertLess(clear.getpixel((60, 60)), 60)  # the groove
        self.assertLess(clear.getpixel((10, 30)), 60)  # the outline
        self.assertEqual(clear.getpixel((5, 30)), 0)  # outside the shell

    def test_the_label_window_is_never_clear(self):
        self.assertEqual(tool.clearness(self.shell, self.window).getpixel((60, 25)), 0)

    def test_a_shell_with_no_solid_part_is_refused(self):
        faint = Image.new("RGBA", SIZE, (200, 200, 200, 100))
        with self.assertRaises(tool.LayersError):
            tool.clearness(faint, self.window)

    def test_the_stored_mask_is_smaller_and_in_fewer_levels(self):
        mask = Image.linear_gradient("L").resize((100, 60))
        soft = tool.soft_mask(mask)
        self.assertEqual(soft.size, (50, 30))
        self.assertLessEqual(sum(1 for n in soft.histogram() if n), tool.CLEARNESS_LEVELS)
        self.assertEqual(tool.soft_mask(Image.new("L", (4, 4), 255)).getpixel((0, 0)), 255)

    def test_the_insets_scale_with_the_raster(self):
        self.assertEqual(tool._filter_size(15, (800, 600)), 15)
        self.assertEqual(tool._filter_size(9, (400, 300)), 5)
        self.assertEqual(tool._filter_size(9, (40, 30)), 3)


@unittest.skipUnless(tool is not None, "needs Pillow and librsvg's typelib")
class BoardTests(unittest.TestCase):
    def setUp(self):
        self.shell, self.window = white_shell()
        self.body = tool.ImageChops.subtract(self.shell.getchannel("A"), self.window)

    def board(self, spec):
        with mock.patch.dict(tool.BOARDS, {"X": spec}):
            return tool.board_layer("X", SIZE, self.body, self.window)

    def test_a_board_sits_on_the_bottom_with_a_fine_comb_of_contacts(self):
        layer = self.board(tool.Board(0.80, 0.60, 20, 0.90, 0.67, ("rom", "chip", "cell")))
        # Its contacts run along the bottom, nearly edge to edge.
        self.assertGreater(gold(layer, (10, 60, 110, 75)), 40)
        self.assertEqual(gold(layer, (10, 5, 110, 40)), 0)
        bounds = layer.getchannel("A").getbbox()
        self.assertGreater(bounds[2] - bounds[0], 0.7 * 100)
        # Never under the label window, nor outside the shell.
        self.assertEqual(layer.getpixel((60, 25))[3], 0)
        self.assertEqual(layer.getpixel((5, 70))[3], 0)

    def test_a_board_with_no_contacts_on_the_front_has_no_gold(self):
        layer = self.board(tool.Board(0.80, 0.60, 0, 0.0, 0.0, ("blob",), "centre"))
        self.assertIsNotNone(layer.getchannel("A").getbbox())
        self.assertEqual(gold(layer, (0, 0, *SIZE)), 0)

    def test_a_board_can_sit_at_the_top(self):
        top = self.board(tool.Board(0.80, 0.30, 0, 0.0, 0.0, ("small",), "top"))
        bounds = top.getchannel("A").getbbox()
        self.assertLess(bounds[3], 40)

    def test_an_unknown_console_gets_the_default_board(self):
        layer = tool.board_layer("NOPE", SIZE, self.body, self.window)
        self.assertGreater(gold(layer, (0, 0, *SIZE)), 0)

    def test_a_shell_with_no_body_is_refused(self):
        with self.assertRaises(tool.LayersError):
            tool.board_layer("X", SIZE, Image.new("L", SIZE, 0), self.window)

    def test_the_silhouette_is_the_solid_outline_window_included(self):
        _board, _clear, silhouette = tool.layers("X", self.shell, self.window)
        self.assertEqual(silhouette.getpixel((25, 30)), 255)
        self.assertEqual(silhouette.getpixel((60, 25)), 255)
        self.assertEqual(silhouette.getpixel((5, 30)), 0)


@unittest.skipUnless(tool is not None, "needs Pillow and librsvg's typelib")
class SvgTests(unittest.TestCase):
    def test_the_svg_has_the_frames_size_and_the_three_layers(self):
        shell, _window = white_shell()
        text = tool.layers_svg(white_svg(shell), b"b", b"c", b"s")
        self.assertIn('viewBox="0 0 120 80"', text)
        self.assertIn('width="120" height="80"', text)
        ids = re.findall(r'<image id="([^"]+)"', text)
        self.assertEqual(ids, [tool.BOARD_LAYER, tool.CLEARNESS_LAYER, tool.SILHOUETTE_MARKER])

    def test_a_white_shell_with_no_viewbox_is_refused(self):
        with self.assertRaises(tool.LayersError):
            tool.layers_svg('<svg width="1" height="1"></svg>', b"", b"", b"")

    def test_the_alpha_png_is_its_mask(self):
        mask = Image.linear_gradient("L").resize((16, 8))
        decoded = Image.open(io.BytesIO(tool.alpha_png(mask)))
        self.assertEqual(decoded.getchannel("A").tobytes(), mask.tobytes())


@unittest.skipUnless(tool is not None, "needs Pillow and librsvg's typelib")
class MainTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.assets = Path(self._tmp.name)
        shell, _window = white_shell()
        (self.assets / "X-white.svg").write_text(white_svg(shell))
        # A small raster keeps the run fast; the shipped layers use 800 px.
        patcher = mock.patch.object(tool, "CUSTOM_FRAME_PX", 120)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_tool(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = tool.main([*argv, "--assets", str(self.assets)])
        return code, out.getvalue(), err.getvalue()

    def test_every_console_with_a_white_shell_gets_its_layers(self):
        code, out, _err = self.run_tool()
        self.assertEqual(code, 0)
        self.assertIn("1 see-through layers written", out)
        from openemux.core.cartridge_render import SeeThroughLayers

        layers = SeeThroughLayers(self.assets / "see-through" / "X.svg")
        board, clear = layers.rasters(120, 80)
        self.assertEqual((board.get_width(), clear.get_height()), (120, 80))

    def test_a_console_without_a_white_shell_is_an_error(self):
        code, _out, err = self.run_tool("y")
        self.assertEqual(code, 1)
        self.assertIn("Y: no Y-white.svg", err)
        self.assertFalse((self.assets / "see-through" / "Y.svg").exists())


@unittest.skipUnless(tool is not None, "needs Pillow and librsvg's typelib")
class ShippedLayersTests(unittest.TestCase):
    """Every console with a white shell ships layers this tool made, from its own board."""

    def test_every_console_has_its_layers_and_its_board(self):
        consoles = tool.consoles_with_white(ASSETS)
        self.assertEqual(len(consoles), 24)
        self.assertEqual(sorted(tool.BOARDS), consoles)
        for console in consoles:
            text = (ASSETS / "see-through" / f"{console}.svg").read_text()
            with self.subTest(console=console):
                ids = re.findall(r'<image id="([^"]+)"', text)
                self.assertEqual(ids, [tool.BOARD_LAYER, tool.CLEARNESS_LAYER, tool.SILHOUETTE_MARKER])

    def test_no_clear_shell_is_shipped_as_a_file(self):
        self.assertEqual(list(ASSETS.glob("*-clear.svg")), [])


if __name__ == "__main__":
    unittest.main()
