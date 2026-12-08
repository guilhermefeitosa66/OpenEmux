"""tools/make_clear_frames.py: the see-through "Clear" shells (issue 1236)."""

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
    path = Path(__file__).resolve().parents[1] / "tools" / "make_clear_frames.py"
    spec = importlib.util.spec_from_file_location("make_clear_frames", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


tool = _load_tool() if Image is not None and rsvg_available() else None

SIZE = (120, 80)
WINDOW = (40, 10, 80, 40)  # left, top, right, bottom


def white_shell():
    """A light shell with a ridge, an outline and a transparent label window."""
    shell = Image.new("RGBA", SIZE, (0, 0, 0, 0))
    draw = ImageDraw.Draw(shell)
    draw.rectangle([10, 5, 109, 74], fill=(200, 200, 200, 255))
    draw.line([15, 60, 104, 60], fill=(150, 150, 150, 255), width=2)  # a groove
    draw.rectangle(WINDOW, fill=(10, 10, 10, 160))  # the lip's shadow over the label
    window = Image.new("L", SIZE, 0)
    ImageDraw.Draw(window).rectangle(WINDOW, fill=255)
    box = (WINDOW[0], WINDOW[1], WINDOW[2] - WINDOW[0] + 1, WINDOW[3] - WINDOW[1] + 1)
    return shell, window, box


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
   xmlns="http://www.w3.org/2000/svg"><defs
     id="defs1" /><g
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


@unittest.skipUnless(tool is not None, "needs Pillow and librsvg's typelib")
class ThePlasticTests(unittest.TestCase):
    def setUp(self):
        self.shell, self.window, self.box = white_shell()

    def test_flat_faces_are_see_through_and_relief_is_dense(self):
        plastic = tool.plastic(self.shell, self.window)
        flat = plastic.getpixel((25, 30))[3]
        self.assertAlmostEqual(flat, round(tool.BODY_ALPHA * 255), delta=3)
        self.assertGreater(plastic.getpixel((60, 60))[3], 200)  # the groove
        self.assertGreater(plastic.getpixel((10, 30))[3], 200)  # the outline
        self.assertEqual(plastic.getpixel((5, 30))[3], 0)  # outside the shell

    def test_the_plastic_takes_the_tint(self):
        r, g, b, _a = tool.plastic(self.shell, self.window, tint="#FF0000").getpixel((25, 30))
        self.assertGreater(r, 200)
        self.assertLess(g, 30)
        self.assertLess(b, 30)

    def test_the_label_window_is_not_plastic(self):
        self.assertEqual(tool.plastic(self.shell, self.window).getpixel((60, 25))[3], 0)

    def test_a_shell_with_no_solid_part_is_refused(self):
        faint = Image.new("RGBA", SIZE, (200, 200, 200, 100))
        with self.assertRaises(tool.ClearFrameError):
            tool.plastic(faint, self.window)


@unittest.skipUnless(tool is not None, "needs Pillow and librsvg's typelib")
class TheBoardTests(unittest.TestCase):
    def setUp(self):
        self.shell, self.window, self.box = white_shell()
        self.alpha = self.shell.getchannel("A")

    def test_the_board_runs_under_the_label_to_the_bottom_with_contacts(self):
        board = tool.board(SIZE, self.box, self.alpha, self.window)
        self.assertEqual(board.getpixel((60, 50))[:3], tool.BOARD_RGB)
        # The gold contacts sit on the bottom edge.
        bottom = [board.getpixel((x, 68)) for x in range(40, 80)]
        self.assertIn(tool.CONTACT_RGB + (255,), bottom)
        # Never under the label window, and the shell's sides stay clear.
        self.assertEqual(board.getpixel((60, 25))[3], 0)
        self.assertEqual(board.getpixel((20, 50))[3], 0)

    def test_no_room_means_no_board(self):
        box = (10, 5, 100, 70)  # a label window as big as the shell
        window = Image.new("L", SIZE, 0)
        ImageDraw.Draw(window).rectangle([10, 5, 109, 74], fill=255)
        board = tool.board(SIZE, box, self.alpha, window)
        self.assertIsNone(board.getchannel("A").getbbox())

    def test_a_shell_with_no_body_is_refused(self):
        with self.assertRaises(tool.ClearFrameError):
            tool.board(SIZE, self.box, Image.new("L", SIZE, 0), self.window)

    def test_the_insets_scale_with_the_raster(self):
        self.assertEqual(tool._filter_size(15, (800, 600)), 15)
        self.assertEqual(tool._filter_size(9, (400, 300)), 5)
        self.assertEqual(tool._filter_size(9, (40, 30)), 3)


@unittest.skipUnless(tool is not None, "needs Pillow and librsvg's typelib")
class TheClearFrameTests(unittest.TestCase):
    def setUp(self):
        self.shell, self.window, self.box = white_shell()

    def test_the_window_keeps_the_white_shells_pixels(self):
        frame, _silhouette = tool.clear_raster(self.shell, self.window, self.box)
        self.assertEqual(frame.getpixel((60, 25)), self.shell.getpixel((60, 25)))

    def test_the_silhouette_is_the_solid_outline_window_included(self):
        _frame, silhouette = tool.clear_raster(self.shell, self.window, self.box)
        self.assertEqual(silhouette.getpixel((25, 30)), 255)
        self.assertEqual(silhouette.getpixel((60, 25)), 255)
        self.assertEqual(silhouette.getpixel((5, 30)), 0)

    def test_the_svg_carries_the_clear_art_and_the_marker(self):
        frame, silhouette = tool.clear_raster(self.shell, self.window, self.box)
        text = tool.clear_svg(
            white_svg(self.shell), tool.encode_webp(frame), tool.encode_silhouette(silhouette), "X-clear.svg"
        )
        self.assertIn('sodipodi:docname="X-clear.svg"', text)
        self.assertIn('inkscape:label="label-clip"', text)
        self.assertIn('id="shell-silhouette"', text)
        self.assertEqual(len(re.findall(r"<image\b", text)), 2)
        self.assertIn("data:image/webp;base64,", text)
        # The marker sits under the art.
        self.assertLess(text.index("shell-silhouette"), text.index("data:image/webp"))

    def test_the_encoded_silhouette_is_its_alpha(self):
        _frame, silhouette = tool.clear_raster(self.shell, self.window, self.box)
        decoded = Image.open(io.BytesIO(tool.encode_silhouette(silhouette)))
        self.assertEqual(decoded.getchannel("A").tobytes(), silhouette.tobytes())


@unittest.skipUnless(tool is not None, "needs Pillow and librsvg's typelib")
class MainTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.assets = Path(self._tmp.name)
        shell, _window, _box = white_shell()
        (self.assets / "X-white.svg").write_text(white_svg(shell))
        # A small raster keeps the run fast; the shipped frames use 800 px.
        patcher = mock.patch.object(tool, "CUSTOM_FRAME_PX", 120)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_tool(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = tool.main([*argv, "--assets", str(self.assets)])
        return code, out.getvalue(), err.getvalue()

    def test_every_console_with_a_white_shell_gets_a_clear_one(self):
        code, out, _err = self.run_tool()
        self.assertEqual(code, 0)
        self.assertIn("1 clear frames written", out)
        from openemux.core.cartridge_render import CartridgeFrame

        frame = CartridgeFrame(self.assets / "X-clear.svg")
        self.assertEqual(frame.silhouette_id, "shell-silhouette")

    def test_a_console_without_a_white_shell_is_an_error(self):
        code, _out, err = self.run_tool("y")
        self.assertEqual(code, 1)
        self.assertIn("Y: no Y-white.svg", err)
        self.assertFalse((self.assets / "Y-clear.svg").exists())


@unittest.skipUnless(tool is not None, "needs Pillow and librsvg's typelib")
class ShippedClearFramesTests(unittest.TestCase):
    """Every shipped clear shell is one this tool made from its white shell."""

    def test_every_clear_frame_is_made_from_its_white_one(self):
        consoles = tool.consoles_with_white(ASSETS)
        self.assertEqual(len(consoles), 24)
        for console in consoles:
            text = (ASSETS / f"{console}-clear.svg").read_text()
            with self.subTest(console=console):
                self.assertIn('id="shell-silhouette"', text)
                self.assertIn('inkscape:label="label-clip"', text)
                self.assertIn("data:image/webp;base64,", text)
                self.assertNotIn("colorize", text)
                self.assertIn(f'sodipodi:docname="{console}-clear.svg"', text)


if __name__ == "__main__":
    unittest.main()
