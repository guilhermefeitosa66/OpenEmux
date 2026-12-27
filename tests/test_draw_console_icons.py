"""tools/draw_console_icons.py: the Dreamcast, 3DS, PS2 (and Arcade) icons, the Android app's art."""

import hashlib
import importlib.util
import io
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

try:
    from PIL import Image
except ImportError:  # pragma: no cover - Pillow is a dev dependency; the tool needs it
    Image = None

_REPO = Path(__file__).resolve().parents[1]
_TOOL = _REPO / "tools" / "draw_console_icons.py"
_SYSTEMS = _REPO / "src" / "openemux" / "ui" / "assets" / "icons" / "systems"
_DREAMCAST = "dreamcast__dreamcast_library"
_ARCADE = "arcade__arcade_library"
_N3DS = "nintendo_3ds__n3ds_library"
_PS2 = "playstation_2__ps2_library"


def load_tool():
    spec = importlib.util.spec_from_file_location("draw_console_icons", _TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def pixels(path):
    with Image.open(path) as image:
        return image.size, image.convert("RGBA").tobytes()


def colours(image):
    """Every RGBA colour in image (``getdata`` is deprecated in Pillow 13)."""
    image = image.convert("RGBA")
    return {colour for _, colour in image.getcolors(image.width * image.height)}


def run(tool, out, source=None):
    buffer = io.StringIO()
    kwargs = {} if source is None else {"source": source}
    with redirect_stdout(buffer):
        status = tool.main(["draw_console_icons.py", str(out)], **kwargs)
    return status, buffer.getvalue()


@unittest.skipIf(Image is None, "Pillow is not installed")
class DrawConsoleIconsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tool = load_tool()

    def setUp(self):
        self.out = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.out, ignore_errors=True)

    def test_the_committed_icons_are_what_the_tool_draws(self):
        # The @2x files are the Android app's console_dc.png and console_n3ds.png; if the drawing or
        # the files drift apart, the two apps no longer show the same icon.
        status, _ = run(self.tool, self.out)
        self.assertEqual(status, 0)
        for name in (f"{_DREAMCAST}@2x.png", f"{_DREAMCAST}.png", f"{_N3DS}@2x.png", f"{_N3DS}.png", f"{_PS2}@2x.png", f"{_PS2}.png"):
            with self.subTest(icon=name):
                self.assertEqual(pixels(self.out / name), pixels(_SYSTEMS / name))

    def test_the_sizes_are_32_and_16(self):
        run(self.tool, self.out)
        self.assertEqual(pixels(self.out / f"{_DREAMCAST}@2x.png")[0], (32, 32))
        self.assertEqual(pixels(self.out / f"{_DREAMCAST}.png")[0], (16, 16))

    def test_running_it_twice_writes_the_same_bytes(self):
        run(self.tool, self.out)
        first = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in self.out.iterdir()}
        run(self.tool, self.out)
        second = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in self.out.iterdir()}
        self.assertEqual(first, second)

    def test_a_console_the_ui_does_not_name_is_skipped_and_reported(self):
        source = self.out / "console_icons.py"
        source.write_text('CONSOLE_ICON_FILES = {\n    "GB": "gameboy__gameboy_library@2x.png",\n}\n')
        status, printed = run(self.tool, self.out, source=source)
        self.assertEqual(status, 1)  # nothing written is a failed run
        self.assertEqual(sorted(p.name for p in self.out.glob("*.png")), [])
        self.assertIn("skipped DC", printed)
        self.assertIn("skipped ARCADE", printed)

    def test_the_arcade_is_written_once_the_ui_names_it(self):
        source = self.out / "console_icons.py"
        source.write_text(
            "CONSOLE_ICON_FILES: dict[str, str] = {\n"
            "    # a comment with a } and an old_name@2x.png\n"
            f'    "ARCADE": "{_ARCADE}@2x.png",\n}}\n'
        )
        status, printed = run(self.tool, self.out, source=source)
        self.assertEqual(status, 0)
        self.assertIn("wrote ARCADE", printed)
        self.assertIn("skipped DC", printed)
        self.assertEqual(pixels(self.out / f"{_ARCADE}@2x.png")[0], (32, 32))
        self.assertEqual(pixels(self.out / f"{_ARCADE}.png")[0], (16, 16))

    def test_each_size_has_openemus_soft_outline(self):
        # The art sits inside a translucent black edge (at most 0x99, beside
        # an opaque pixel), the outline every OpenEmu console icon has.
        run(self.tool, self.out)
        for name in (f"{_DREAMCAST}@2x.png", f"{_DREAMCAST}.png"):
            with self.subTest(icon=name), Image.open(self.out / name) as image:
                image = image.convert("RGBA")
                width, height = image.size
                self.assertEqual(image.getpixel((width // 2, height // 2))[3], 255)
                edge = [a for r, g, b, a in colours(image) if (r, g, b) == (0, 0, 0) and 0 < a < 255]
                self.assertTrue(edge)
                self.assertLessEqual(max(edge), self.tool.EDGE)

    def test_the_small_dreamcast_keeps_an_orange_swirl(self):
        # Shrunk from 32 px the swirl blurred into a pale blot; it is placed
        # pixel by pixel instead, in the same orange as the large icon.
        run(self.tool, self.out)
        with Image.open(self.out / f"{_DREAMCAST}.png") as image:
            found = colours(image)
        self.assertIn(self.tool.SWIRL_COLORS["O"], found)

    def test_the_ps2_keeps_its_coloured_detail_pixel_for_pixel(self):
        # Issue 1515: the eight coloured pixels on the slim console's front are placed after the
        # reduction, at 32 px and again (four of them) at 16 px, so they stay sharp at both sizes.
        run(self.tool, self.out)
        for name, pattern, (x0, y0) in (
            (f"{_PS2}@2x.png", self.tool.PS2_MARK, self.tool.PS2_MARK_AT),
            (f"{_PS2}.png", self.tool.PS2_MARK_16, self.tool.PS2_MARK_16_AT),
        ):
            with self.subTest(icon=name), Image.open(self.out / name) as image:
                image = image.convert("RGBA")
                for dy, row in enumerate(pattern):
                    for dx, colour in enumerate(row):
                        if colour:
                            self.assertEqual(image.getpixel((x0 + dx, y0 + dy)), colour + (255,))
        self.assertEqual(sum(c is not None for row in self.tool.PS2_MARK for c in row), 8)

    def test_a_source_without_the_table_is_an_error(self):
        source = self.out / "console_icons.py"
        source.write_text("OTHER = {}\n")
        with self.assertRaises(SystemExit):
            run(self.tool, self.out, source=source)

    def test_it_writes_into_the_assets_by_default(self):
        self.assertEqual(self.tool.SYSTEMS, _SYSTEMS)
        self.assertTrue((self.tool.SYSTEMS / f"{_DREAMCAST}@2x.png").is_file())


if __name__ == "__main__":
    unittest.main()
