import os
import threading
import unittest
import unittest.mock
from pathlib import Path
from tempfile import TemporaryDirectory

from openemux.core import cartridge_render
from openemux.core.cartridge_render import (
    CartridgeFrame,
    CartridgeFrameError,
    load_frame,
    render_cartridge,
    rsvg_available,
)

FRAME = (
    Path(__file__).resolve().parents[1]
    / "src" / "openemux" / "ui" / "assets" / "images" / "cartridges" / "GB.svg"
)

# A frame whose label object is a rotated rect named only by inkscape:label,
# so both the label lookup and non-axis-aligned shapes are exercised.
FIXTURE_SVG = """<?xml version="1.0"?>
<svg xmlns="http://www.w3.org/2000/svg"
     xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape"
     width="100" height="50" viewBox="0 0 100 50">
  <rect id="marker" inkscape:label="label-clip" x="20" y="10" width="40" height="20"
        transform="rotate(10 40 20)" fill="#00ff00"/>
  <rect id="art" x="0" y="40" width="100" height="10" fill="#112233"/>
</svg>
"""


def _write_cover(path, size=(64, 64), color=(255, 0, 0)):
    """Minimal solid-colour PNG, written with the same stack the app uses."""
    import gi

    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf

    pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, *size)
    r, g, b = color
    pixbuf.fill((r << 24) | (g << 16) | (b << 8) | 0xFF)
    pixbuf.savev(str(path), "png", [], [])
    return path


@unittest.skipUnless(rsvg_available(), "librsvg typelib (gir1.2-rsvg-2.0) not installed")
class CartridgeFrameTests(unittest.TestCase):
    def test_ships_frame_exposes_intrinsic_size_and_clip(self):
        frame = CartridgeFrame(FRAME)
        self.assertEqual((frame.width, frame.height), (177.0, 200.0))
        self.assertEqual(frame.size_for_width(200), (200, 226))

    def test_label_object_found_by_inkscape_label(self):
        with TemporaryDirectory() as tmp:
            svg = Path(tmp) / "X.svg"
            svg.write_text(FIXTURE_SVG)
            frame = CartridgeFrame(svg)
            self.assertEqual(frame.clip_id, "marker")

    def test_label_bbox_scales_with_output_size(self):
        with TemporaryDirectory() as tmp:
            svg = Path(tmp) / "X.svg"
            svg.write_text(FIXTURE_SVG)
            frame = CartridgeFrame(svg)
            x1, y1, w1, h1 = frame._label_bbox(100, 50)
            x2, y2, w2, h2 = frame._label_bbox(200, 100)
            self.assertAlmostEqual(w2, w1 * 2, places=3)
            self.assertAlmostEqual(x2, x1 * 2, places=3)
            # Rotated, so the bbox is wider than the rect's own 40x20.
            self.assertGreater(w1, 40)

    def test_the_marker_is_found_by_id_before_the_inkscape_label(self):
        # Authoring tools set one or the other; the id is the stable one.
        with TemporaryDirectory() as tmp:
            svg = Path(tmp) / "X.svg"
            svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="50">'
                '<rect id="label-clip" x="10" y="10" width="40" height="20"/>'
                "</svg>"
            )
            self.assertEqual(CartridgeFrame(svg).clip_id, "label-clip")

    def test_a_marker_with_no_id_at_all_is_rejected(self):
        # The id is what the second render pass hides the marker by.
        with TemporaryDirectory() as tmp:
            svg = Path(tmp) / "X.svg"
            svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg"'
                ' xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape"'
                ' width="100" height="50">'
                '<rect inkscape:label="label-clip" x="10" y="10" width="40" height="20"/>'
                "</svg>"
            )
            with self.assertRaises(CartridgeFrameError):
                CartridgeFrame(svg)

    def test_a_frame_with_no_size_of_its_own_is_rejected(self):
        # Everything downstream scales from it, so there is nothing to do.
        with TemporaryDirectory() as tmp:
            svg = Path(tmp) / "X.svg"
            svg.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg">'
                '<rect id="label-clip" x="10" y="10" width="40" height="20"/>'
                "</svg>"
            )
            with self.assertRaises(CartridgeFrameError):
                CartridgeFrame(svg)

    def test_missing_marker_is_rejected(self):
        with TemporaryDirectory() as tmp:
            svg = Path(tmp) / "X.svg"
            svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"/>')
            with self.assertRaises(CartridgeFrameError):
                CartridgeFrame(svg)

    def test_cover_lands_inside_the_label_and_never_outside(self):
        with TemporaryDirectory() as tmp:
            cover = _write_cover(Path(tmp) / "c.png", color=(255, 0, 0))
            frame = CartridgeFrame(FRAME)
            surface = frame.render(str(cover), width=177)
            pad = cartridge_render.shadow_pad()
            self.assertEqual(
                (surface.get_width(), surface.get_height()), (177 + 2 * pad, 200 + 2 * pad)
            )

            data = surface.get_data()
            stride = surface.get_stride()

            def pixel(x, y):
                # In cartridge coordinates: the shadow margin is around it.
                offset = (y + pad) * stride + (x + pad) * 4
                b, g, r, a = data[offset:offset + 4]
                return r, g, b, a

            bx, by, bw, bh = frame._label_bbox(177, 200)
            centre = pixel(int(bx + bw / 2), int(by + bh / 2))
            self.assertGreater(centre[0], 200)  # red cover shows through
            self.assertLess(centre[1], 60)
            # A point well outside the label is cartridge art, not cover.
            self.assertLess(pixel(int(bx + bw / 2), 5)[0] - pixel(int(bx + bw / 2), 5)[2], 40)


@unittest.skipUnless(rsvg_available(), "librsvg typelib (gir1.2-rsvg-2.0) not installed")
class CartridgeCacheTests(unittest.TestCase):
    def test_cold_render_then_cache_hit(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            cover = _write_cover(base / "c.png")
            first = render_cartridge(str(cover), FRAME, "GB", "Game", 100, cache_dir=base / "cache")
            self.assertIsNotNone(first)
            self.assertTrue(first.exists())
            stamp = first.stat().st_mtime_ns
            second = render_cartridge(str(cover), FRAME, "GB", "Game", 100, cache_dir=base / "cache")
            self.assertEqual(first, second)
            self.assertEqual(stamp, second.stat().st_mtime_ns)

    def test_replacing_the_cover_invalidates_the_composite(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            cover = _write_cover(base / "c.png", color=(255, 0, 0))
            first = render_cartridge(str(cover), FRAME, "GB", "Game", 100, cache_dir=base / "cache")
            _write_cover(cover, size=(32, 32), color=(0, 0, 255))
            second = render_cartridge(str(cover), FRAME, "GB", "Game", 100, cache_dir=base / "cache")
            self.assertNotEqual(first, second)
            self.assertTrue(second.exists())

    def test_a_zoom_round_trip_renders_nothing_twice(self):
        # Issue 902: the composite of the previous width used to be deleted
        # after every write, so stepping the zoom back re-rendered the shelf.
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            cover = _write_cover(base / "c.png")
            cache = base / "cache"
            small = render_cartridge(str(cover), FRAME, "GB", "Game", 100, cache_dir=cache)
            large = render_cartridge(str(cover), FRAME, "GB", "Game", 150, cache_dir=cache)
            self.assertNotEqual(small, large)
            self.assertTrue(small.exists())
            self.assertTrue(large.exists())
            stamp = small.stat().st_mtime_ns
            self.assertEqual(
                render_cartridge(str(cover), FRAME, "GB", "Game", 100, cache_dir=cache), small
            )
            self.assertEqual(small.stat().st_mtime_ns, stamp)

    def test_the_display_scale_sets_the_pixel_size_and_its_own_file(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            frame = load_frame(FRAME)
            at_1x = frame.render(None, width=100, scale=1)
            at_2x = frame.render(None, width=100, scale=2)
            self.assertEqual(at_1x.get_width(), 100 + 2 * cartridge_render.shadow_pad(1))
            self.assertEqual(at_2x.get_width(), 200 + 2 * cartridge_render.shadow_pad(2))
            self.assertEqual((at_2x.get_width(), at_2x.get_height()), frame.composite_size(100, 2))
            one = render_cartridge(None, FRAME, "GB", "Game", 100, scale=1, cache_dir=base)
            two = render_cartridge(None, FRAME, "GB", "Game", 100, scale=2, cache_dir=base)
            self.assertNotEqual(one, two)
            self.assertTrue(one.exists() and two.exists())

    def test_blank_cartridge_without_cover(self):
        with TemporaryDirectory() as tmp:
            out = render_cartridge(None, FRAME, "GB", "Game", 100, cache_dir=Path(tmp))
            self.assertIsNotNone(out)
            self.assertTrue(out.exists())

    def test_parallel_renders_do_not_collide(self):
        """The grid fills cards from several threads at once.

        Two failures used to show up here: sharing one Rsvg handle across
        threads aborts the process with a Rust BorrowMutError panic, and every
        cover-less ROM raced on the same temporary file.
        """
        from concurrent.futures import ThreadPoolExecutor

        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            cover = _write_cover(base / "c.png")
            cache = base / "cache"
            cartridge_render._FRAMES.clear()

            def render(index):
                path = str(cover) if index % 2 else None
                return render_cartridge(path, FRAME, "GB", f"Game {index}", 120, cache_dir=cache)

            with ThreadPoolExecutor(max_workers=8) as pool:
                results = list(pool.map(render, range(24)))

            self.assertTrue(all(r is not None and r.exists() for r in results))
            self.assertFalse(list(cache.glob("**/*.tmp")))

    def test_unusable_frame_degrades_to_none(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            svg = base / "Broken.svg"
            svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"/>')
            self.assertIsNone(load_frame(svg))
            self.assertIsNone(load_frame(base / "does-not-exist.svg"))
            self.assertIsNone(render_cartridge(None, svg, "GB", "Game", cache_dir=base / "cache"))


class TwoThreadsReplacingTheSameFileTests(unittest.TestCase):
    """Windows refuses a replace that races another one onto the same target."""

    def _refused(self, *_args):
        raise PermissionError(5, "Access is denied")

    def test_a_refused_replace_onto_a_written_target_keeps_that_target(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            target = base / "a.png"
            target.write_bytes(b"theirs")
            mine = base / "a.png.1.2.tmp"
            mine.write_bytes(b"mine")
            with unittest.mock.patch.object(Path, "replace", self._refused):
                cartridge_render._move_into_place(mine, target)
            self.assertEqual(target.read_bytes(), b"theirs")
            self.assertFalse(mine.exists())

    def test_a_temporary_file_that_will_not_go_is_left_behind(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            target = base / "a.png"
            target.write_bytes(b"theirs")
            with unittest.mock.patch.object(Path, "replace", self._refused), \
                    unittest.mock.patch.object(Path, "unlink", self._refused):
                cartridge_render._move_into_place(base / "a.png.1.2.tmp", target)
            self.assertEqual(target.read_bytes(), b"theirs")

    def test_a_refused_replace_with_no_target_is_a_failed_render(self):
        cartridge_render._FRAMES.clear()
        with TemporaryDirectory() as tmp:
            with unittest.mock.patch.object(Path, "replace", self._refused), \
                    self.assertLogs("openemux.core.cartridge_render", "WARNING"):
                result = render_cartridge(None, FRAME, "GB", "Game", 120,
                                          cache_dir=Path(tmp) / "cache")
            self.assertIsNone(result)


class RsvgUnavailableTests(unittest.TestCase):
    def test_frame_creation_reports_missing_typelib(self):
        original = cartridge_render.Rsvg
        cartridge_render.Rsvg = None
        cartridge_render._FRAMES.clear()
        try:
            self.assertFalse(cartridge_render.rsvg_available())
            with self.assertRaises(CartridgeFrameError):
                CartridgeFrame(FRAME)
            self.assertIsNone(load_frame(FRAME))
        finally:
            cartridge_render.Rsvg = original
            cartridge_render._FRAMES.clear()


class DroppingAGamesCompositesTests(unittest.TestCase):
    """A renamed or deleted ROM would otherwise leave its cartridge behind."""

    def test_a_console_with_no_cache_directory_has_nothing_to_drop(self):
        with TemporaryDirectory() as tmp_dir:
            self.assertEqual(
                cartridge_render.drop_cached("GB", "Kirby", cache_dir=Path(tmp_dir)), 0
            )

    def test_the_games_own_composites_go_and_the_rest_stay(self):
        with TemporaryDirectory() as tmp_dir:
            directory = Path(tmp_dir) / "GB"
            directory.mkdir(parents=True)
            mine = directory / "Kirby.0123456789ab.png"
            another = directory / "Zelda.0123456789ab.png"
            not_a_composite = directory / "Kirby.txt"
            for path in (mine, another, not_a_composite):
                path.write_bytes(b"png")

            dropped = cartridge_render.drop_cached(
                "GB", "Kirby", cache_dir=Path(tmp_dir)
            )

            self.assertEqual(dropped, 1)
            self.assertFalse(mine.exists())
            self.assertTrue(another.exists())
            self.assertTrue(not_a_composite.exists())

    def test_a_cover_that_left_the_disk_renders_nothing(self):
        # The key is content-addressed, so a cover that is gone has no key.
        with TemporaryDirectory() as tmp_dir:
            self.assertIsNone(
                render_cartridge(
                    Path(tmp_dir) / "gone.png",
                    FRAME,
                    "GB",
                    "Game",
                    cache_dir=Path(tmp_dir),
                )
            )

    def test_a_composite_that_will_not_delete_is_not_counted(self):
        with TemporaryDirectory() as tmp_dir:
            directory = Path(tmp_dir) / "GB"
            directory.mkdir(parents=True)
            (directory / "Kirby.0123456789ab.png").write_bytes(b"png")

            with unittest.mock.patch.object(
                Path, "unlink", side_effect=OSError("read-only")
            ):
                dropped = cartridge_render.drop_cached(
                    "GB", "Kirby", cache_dir=Path(tmp_dir)
                )

        self.assertEqual(dropped, 0)


@unittest.skipUnless(rsvg_available(), "librsvg typelib (gir1.2-rsvg-2.0) not installed")
class ARenderThatGoesWrongTests(unittest.TestCase):
    """It runs on the cover-fetch worker; an escape empties the card (#232)."""

    def test_a_frame_that_raises_mid_render_falls_back_to_no_cartridge(self):
        with TemporaryDirectory() as tmp_dir:
            frame = load_frame(FRAME)
            with unittest.mock.patch.object(
                cartridge_render, "load_frame", return_value=frame
            ), unittest.mock.patch.object(
                frame, "render", side_effect=RuntimeError("no cairo bridge")
            ):
                with self.assertLogs("openemux.core.cartridge_render", level="WARNING"):
                    self.assertIsNone(
                        render_cartridge(
                            None, FRAME, "GB", "Game", 100, cache_dir=Path(tmp_dir)
                        )
                    )


@unittest.skipUnless(rsvg_available(), "librsvg typelib (gir1.2-rsvg-2.0) not installed")
class TheFramesOwnGeometryTests(unittest.TestCase):
    def test_the_aspect_is_the_silhouettes_own(self):
        frame = CartridgeFrame(FRAME)
        self.assertAlmostEqual(frame.aspect, frame.width / frame.height)

    def test_a_label_that_cannot_be_measured_is_reported(self):
        frame = CartridgeFrame(FRAME)
        with unittest.mock.patch.object(
            frame._full, "get_geometry_for_layer", return_value=(False, None, None)
        ):
            with self.assertRaises(CartridgeFrameError):
                frame._label_bbox(200, 200)


@unittest.skipUnless(rsvg_available(), "librsvg typelib (gir1.2-rsvg-2.0) not installed")
class ACoverThatCannotBeScaledTests(unittest.TestCase):
    def test_a_file_that_is_not_an_image_is_not_drawn(self):
        with TemporaryDirectory() as tmp_dir:
            not_an_image = Path(tmp_dir) / "cover.png"
            not_an_image.write_bytes(b"not a png at all")
            with self.assertLogs("openemux.core.cartridge_render", level="WARNING"):
                self.assertIsNone(
                    CartridgeFrame._scaled_cover(not_an_image, 100, 100)
                )

    def test_an_image_with_no_pixels_is_not_drawn(self):
        with unittest.mock.patch.object(
            cartridge_render, "_image_size", return_value=(0, 0)
        ):
            self.assertIsNone(CartridgeFrame._scaled_cover(Path("cover.png"), 100, 100))

    def test_an_image_whose_header_reads_but_whose_pixels_do_not_is_not_drawn(self):
        with TemporaryDirectory() as tmp_dir:
            cover = _write_cover(Path(tmp_dir) / "c.png")
            with unittest.mock.patch.object(
                cartridge_render.GdkPixbuf.Pixbuf,
                "new_from_file_at_scale",
                side_effect=cartridge_render.GLib.Error("truncated"),
            ):
                with self.assertLogs("openemux.core.cartridge_render", level="WARNING"):
                    self.assertIsNone(CartridgeFrame._scaled_cover(cover, 100, 100))


class PixbufToSurfaceTests(unittest.TestCase):
    """The label reaches cairo straight from its pixels, with no PNG in between (issue 902)."""

    def _pixbuf(self, width, height, alpha=False, fill=0xFF000000):
        import gi

        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import GdkPixbuf

        pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, alpha, 8, width, height)
        pixbuf.fill(fill)
        return pixbuf

    def _pixel(self, surface, x=0, y=0):
        data = surface.get_data()
        offset = y * surface.get_stride() + x * 4
        return bytes(data[offset:offset + 4])

    def test_an_rgb_pixbuf_becomes_a_native_rgb24_surface(self):
        surface = cartridge_render._pixbuf_to_surface(self._pixbuf(3, 2, fill=0x1122_33FF))
        self.assertEqual((surface.get_width(), surface.get_height()), (3, 2))
        self.assertEqual(surface.get_format(), cartridge_render.cairo.FORMAT_RGB24)
        # Little-endian memory order is B, G, R, x.
        self.assertEqual(self._pixel(surface, 2, 1)[:3], bytes([0x33, 0x22, 0x11]))

    def test_a_pixbuf_with_alpha_is_flattened_onto_the_blank_sticker_tone(self):
        clear = self._pixbuf(2, 2, alpha=True, fill=0xFF000000)  # red, fully transparent
        surface = cartridge_render._pixbuf_to_surface(clear)
        expected = cartridge_render._rgb_pixel(cartridge_render.BLANK_LABEL_RGB)
        blue, green, red = expected >> 8 & 0xFF, expected >> 16 & 0xFF, expected >> 24 & 0xFF
        self.assertEqual(self._pixel(surface)[:3], bytes([blue, green, red]))

    def test_a_padded_rowstride_is_packed_row_by_row(self):
        import gi

        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import GdkPixbuf, GLib

        # Three bytes of pixel per row plus one byte of padding.
        rows = bytes([10, 20, 30, 0, 40, 50, 60, 0])
        padded = GdkPixbuf.Pixbuf.new_from_bytes(
            GLib.Bytes.new(rows), GdkPixbuf.Colorspace.RGB, False, 8, 1, 2, 4
        )
        surface = cartridge_render._pixbuf_to_surface(padded)
        self.assertEqual(self._pixel(surface, 0, 0)[:3], bytes([30, 20, 10]))
        self.assertEqual(self._pixel(surface, 0, 1)[:3], bytes([60, 50, 40]))

    def test_a_big_endian_host_packs_the_other_way_round(self):
        surface = cartridge_render._pixbuf_to_surface(
            self._pixbuf(1, 1, fill=0x1122_33FF), byteorder="big"
        )
        self.assertEqual(self._pixel(surface)[1:], bytes([0x11, 0x22, 0x33]))

    def test_the_fill_value_is_the_pixbuf_layout(self):
        self.assertEqual(cartridge_render._rgb_pixel((1.0, 0.0, 0.5)), 0xFF0080FF)


@unittest.skipUnless(rsvg_available(), "librsvg typelib (gir1.2-rsvg-2.0) not installed")
class TheFrameIsRasterizedOnceTests(unittest.TestCase):
    """librsvg draws the frame and the stencil once per size; the rest is cairo (issue 902)."""

    def test_a_second_cartridge_of_the_same_size_calls_librsvg_no_more(self):
        frame = load_frame(FRAME)
        frame._label_cache = {}
        with TemporaryDirectory() as tmp:
            cover = _write_cover(Path(tmp) / "c.png")
            frame.render(str(cover), width=100)
            with unittest.mock.patch.object(
                frame._frame, "render_document", side_effect=AssertionError("rasterized again")
            ), unittest.mock.patch.object(
                frame._full, "render_layer", side_effect=AssertionError("rasterized again")
            ):
                surface = frame.render(str(cover), width=100)
        self.assertEqual(surface.get_width(), 100 + 2 * cartridge_render.shadow_pad())

    def test_a_new_size_replaces_the_cached_one(self):
        frame = load_frame(FRAME)
        frame.render(None, width=100)
        frame.render(None, width=150)
        self.assertEqual(list(frame._label_cache), [frame.size_for_width(150)])
        self.assertEqual(list(frame._shadow_cache), [(*frame.size_for_width(150), 1)])

    def test_the_same_pixel_size_at_another_scale_gets_its_own_shadow(self):
        # 200 px at scale 2 and 400 px at scale 1 are the same pixel size, but
        # the shadow's padding is not: reusing one for the other misplaced it.
        frame = load_frame(FRAME)
        out_w, out_h = frame.size_for_width(400)
        frame.render(None, width=200, scale=2)
        frame.render(None, width=400, scale=1)
        (shadow,) = frame._shadow_cache.values()
        self.assertEqual(list(frame._shadow_cache), [(out_w, out_h, 1)])
        self.assertEqual(shadow.get_width(), out_w + 2 * cartridge_render.shadow_pad(1))


@unittest.skipUnless(rsvg_available(), "librsvg typelib (gir1.2-rsvg-2.0) not installed")
class TheBakedShadowTests(unittest.TestCase):
    """The shadow under the cartridge is in the composite, not in CSS (issue 903)."""

    def _alpha(self, surface, x, y):
        return surface.get_data()[y * surface.get_stride() + x * 4 + 3]

    def test_the_composite_carries_a_transparent_margin_with_the_shadow_below(self):
        frame = load_frame(FRAME)
        surface = frame.render(None, width=100)
        pad = cartridge_render.shadow_pad()
        w, h = frame.size_for_width(100)
        # Above the cartridge the margin is clear; below it the shadow lands.
        self.assertEqual(self._alpha(surface, pad + w // 2, 0), 0)
        below = self._alpha(surface, pad + w // 2, pad + h + cartridge_render.SHADOW_OFFSET_Y)
        self.assertGreater(below, 0)
        self.assertLess(below, 255)
        # The corners of the margin stay clear: the blur does not reach them.
        self.assertEqual(self._alpha(surface, 0, 0), 0)

    def test_the_shadow_is_rendered_once_per_size(self):
        frame = load_frame(FRAME)
        frame._shadow_cache = {}
        frame.render(None, width=100)
        with unittest.mock.patch.object(
            cartridge_render, "_scaled_copy", side_effect=AssertionError("blurred again")
        ):
            frame.render(None, width=100)

    def test_the_shadow_scales_with_the_composite(self):
        self.assertEqual(cartridge_render.shadow_pad(1), cartridge_render.SHADOW_PAD)
        self.assertEqual(cartridge_render.shadow_pad(2), 2 * cartridge_render.SHADOW_PAD)
        self.assertEqual(cartridge_render.shadow_pad(0), cartridge_render.SHADOW_PAD)

    def test_a_scaled_copy_is_never_smaller_than_a_pixel(self):
        tiny = cartridge_render.cairo.ImageSurface(cartridge_render.cairo.FORMAT_ARGB32, 3, 3)
        copy = cartridge_render._scaled_copy(tiny, 0.1, cartridge_render.cairo.FILTER_GOOD)
        self.assertEqual((copy.get_width(), copy.get_height()), (1, 1))

    def test_two_threads_asking_at_once_rasterize_once(self):
        from concurrent.futures import ThreadPoolExecutor

        frame = load_frame(FRAME)
        frame._label_cache = {}
        calls = []
        real = frame._frame.render_document

        def counted(*args, **kwargs):
            calls.append(1)
            return real(*args, **kwargs)

        with unittest.mock.patch.object(frame._frame, "render_document", counted):
            with ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(lambda _i: frame.render(None, width=120), range(8)))
        self.assertEqual(len(calls), 1)

    def test_a_size_replaced_mid_render_does_not_deadlock(self):
        # Another worker caching a different size between render()'s own
        # _rasterized() and _shadow() sends _shadow() back to rasterize under
        # the lock render() already holds: a plain Lock hung every decode
        # worker there, and the pool's shutdown with them.
        import threading

        frame = load_frame(FRAME)
        frame._label_cache = {}
        frame._shadow_cache = {}

        def another_size_was_cached(*_args):
            frame._label_cache = {}
            return None

        done = []
        with unittest.mock.patch.object(CartridgeFrame, "_scaled_cover",
                                        side_effect=another_size_was_cached):
            worker = threading.Thread(
                target=lambda: done.append(frame.render("cover.png", width=110)), daemon=True
            )
            worker.start()
            worker.join(timeout=10)
        self.assertFalse(worker.is_alive(), "render() deadlocked on its own lock")
        self.assertEqual(len(done), 1)

    def test_the_cover_is_decoded_at_the_sticker_size_not_in_full(self):
        with TemporaryDirectory() as tmp:
            cover = _write_cover(Path(tmp) / "c.png", size=(400, 400))
            surface, dx, dy = CartridgeFrame._scaled_cover(cover, 50, 20)
            self.assertEqual((surface.get_width(), surface.get_height()), (50, 50))
            self.assertEqual((dx, dy), (0, -15))


class WithoutLibrsvgTests(unittest.TestCase):
    """The typelib is optional; SVG frames simply stop being available."""

    def test_the_module_still_imports_and_says_so(self):
        import importlib

        import gi

        real_require = gi.require_version

        def _refuse(namespace, version):
            if namespace == "Rsvg":
                raise ValueError("no typelib")
            return real_require(namespace, version)

        self.addCleanup(importlib.reload, cartridge_render)
        with unittest.mock.patch.object(gi, "require_version", _refuse):
            importlib.reload(cartridge_render)
            self.assertIsNone(cartridge_render.Rsvg)
            self.assertFalse(cartridge_render.rsvg_available())


if __name__ == "__main__":
    unittest.main()


# Every console a cartridge frame was authored for.
CARTRIDGE_CONSOLES = (
    "FC", "SFC", "GBA", "GB", "GBC", "MD", "N64", "NDS", "N3DS", "PS2", "SMS",
    "A2600", "A5200", "A7800", "CV", "GG", "INTV", "LYNX", "NGP", "O2",
    "PCE", "S32X", "SG1000", "VB", "VECTREX", "WS",
)


@unittest.skipUnless(rsvg_available(), "librsvg typelib (gir1.2-rsvg-2.0) not installed")
class EveryShippedFrameTests(unittest.TestCase):
    """A frame that fails to load silently degrades its console to covers."""

    def test_every_shell_of_every_console_loads(self):
        for console in CARTRIDGE_CONSOLES:
            for color in _shipped_colors(console):
                path = cartridge_render.frame_asset_for(console, color=color)
                with self.subTest(frame=path.name):
                    frame = CartridgeFrame(path)
                    bx, by, bw, bh = frame._label_bbox(frame.width, frame.height)
                    self.assertGreater(bw, 0)
                    self.assertGreater(bh, 0)
                    self.assertGreaterEqual(bx, -1)
                    self.assertGreaterEqual(by, -1)
                    self.assertLessEqual(bx + bw, frame.width + 1)
                    self.assertLessEqual(by + bh, frame.height + 1)

    def test_the_cover_shows_through_every_label_window(self):
        with TemporaryDirectory() as tmp:
            cover = _write_cover(Path(tmp) / "c.png", color=(255, 0, 0))
            for console in CARTRIDGE_CONSOLES:
                with self.subTest(console=console):
                    frame = CartridgeFrame(cartridge_render.frame_asset_for(console))
                    surface = frame.render(str(cover), width=200)
                    pad = cartridge_render.shadow_pad()
                    bx, by, bw, bh = frame._label_bbox(*frame.size_for_width(200))
                    offset = (
                        (int(by + bh / 2) + pad) * surface.get_stride()
                        + (int(bx + bw / 2) + pad) * 4
                    )
                    b, g, r, _a = surface.get_data()[offset:offset + 4]
                    self.assertGreater(r, 200)
                    self.assertLess(g, 60)


#: A see-through shell (issue 1236): translucent art over nothing, a solid
#: silhouette marker found by its Inkscape label, and the label window.
SEE_THROUGH_SVG = """<?xml version="1.0"?>
<svg xmlns="http://www.w3.org/2000/svg"
     xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape"
     width="100" height="60" viewBox="0 0 100 60">
  <rect id="clip" inkscape:label="label-clip" x="30" y="10" width="40" height="20" fill="#00ff00"/>
  <rect id="solid" inkscape:label="shell-silhouette" x="10" y="5" width="80" height="45" fill="#000"/>
  <path id="art" fill="#b9c0c7" fill-opacity="0.4" fill-rule="evenodd"
        d="M10 5 H90 V50 H10 Z M30 10 V30 H70 V10 Z"/>
</svg>
"""


def _pixel(surface, x, y):
    offset = y * surface.get_stride() + x * 4
    return tuple(surface.get_data()[offset:offset + 4])


@unittest.skipUnless(rsvg_available(), "librsvg typelib (gir1.2-rsvg-2.0) not installed")
class SeeThroughShellTests(unittest.TestCase):
    """A clear shell shows what is behind the card, never its own shadow (issue 1236)."""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.svg = Path(self._tmp.name) / "X-clear.svg"
        self.svg.write_text(SEE_THROUGH_SVG)

    def test_the_silhouette_marker_is_found_and_kept_out_of_the_art(self):
        frame = CartridgeFrame(self.svg)
        self.assertEqual(frame.silhouette_id, "solid")
        _box, _mask, art = frame._rasterized(100, 60)
        # Between the art's window and its edge the art is 40% plastic, not
        # the black of the marker.
        self.assertLess(_pixel(art, 20, 40)[3], 120)

    def test_a_frame_without_the_marker_has_no_silhouette(self):
        frame = CartridgeFrame(FRAME)
        self.assertIsNone(frame.silhouette_id)
        self.assertIsNone(frame._silhouette(*frame.size_for_width(100)))

    def test_a_silhouette_with_no_id_is_rejected(self):
        self.svg.write_text(SEE_THROUGH_SVG.replace('id="solid" ', ""))
        with self.assertRaises(CartridgeFrameError):
            CartridgeFrame(self.svg)

    def test_no_shadow_shows_through_the_plastic(self):
        frame = CartridgeFrame(self.svg)
        with_shadow = frame.render(None, width=100)
        frame._shadow_cache = {}
        with unittest.mock.patch.object(cartridge_render, "SHADOW_ALPHA", 0.0):
            without = frame.render(None, width=100)
        pad = cartridge_render.shadow_pad()
        # The plastic below the label window, where the offset shadow would land.
        for x, y in ((20, 40), (50, 45), (85, 20)):
            with self.subTest(x=x, y=y):
                self.assertEqual(_pixel(with_shadow, pad + x, pad + y), _pixel(without, pad + x, pad + y))

    def test_the_shadow_still_falls_below_the_outline(self):
        frame = CartridgeFrame(self.svg)
        surface = frame.render(None, width=100)
        pad = cartridge_render.shadow_pad()
        below = _pixel(surface, pad + 50, pad + 50 + cartridge_render.SHADOW_OFFSET_Y)[3]
        self.assertGreater(below, 0)
        # The silhouette, not the faint plastic, casts it: as dark as a solid shell's.
        solid = Path(self._tmp.name) / "X.svg"
        solid.write_text(SEE_THROUGH_SVG.replace('fill-opacity="0.4"', 'fill-opacity="1"')
                         .replace('inkscape:label="shell-silhouette"', 'inkscape:label="unused"'))
        reference = CartridgeFrame(solid).render(None, width=100)
        self.assertAlmostEqual(
            below, _pixel(reference, pad + 50, pad + 50 + cartridge_render.SHADOW_OFFSET_Y)[3], delta=2
        )

    def test_the_silhouette_is_rendered_once_per_size(self):
        frame = CartridgeFrame(self.svg)
        first = frame._silhouette(100, 60)
        with unittest.mock.patch.object(
            frame._full, "render_layer", side_effect=AssertionError("rasterized again")
        ):
            self.assertIs(frame._silhouette(100, 60), first)
        frame._silhouette(50, 30)
        self.assertEqual(list(frame._silhouette_cache), [(50, 30)])

    def test_two_threads_asking_at_once_render_it_once(self):
        frame = CartridgeFrame(self.svg)
        real = frame._full.render_layer
        calls = []

        def render_layer(*args):
            calls.append(args[1])
            return real(*args)

        # The second caller finds the size cached once it gets the lock. The
        # cache is filled only once the worker is at the lock, not after a
        # timed wait: on a slow runner the worker could start after the fill
        # and return at the first check, leaving the in-lock one unrun.
        real_lock = frame._lock
        at_the_lock = threading.Event()

        class SignallingLock:
            def __enter__(self):
                at_the_lock.set()
                return real_lock.__enter__()

            def __exit__(self, *exc):
                return real_lock.__exit__(*exc)

        with unittest.mock.patch.object(frame._full, "render_layer", side_effect=render_layer):
            with real_lock:
                cached = {}
                frame._silhouette_cache = cached
                frame._lock = SignallingLock()
                worker = threading.Thread(target=frame._silhouette, args=(100, 60))
                worker.start()
                self.assertTrue(at_the_lock.wait(10))
                cached[(100, 60)] = "made by the other thread"
            worker.join()
        self.assertNotIn("#solid", calls)

    def test_no_shipped_frame_is_see_through(self):
        # See-through shells are generated (a color with an opacity); every
        # shipped frame draws as it always has.
        for console in CARTRIDGE_CONSOLES:
            for color in _shipped_colors(console):
                path = cartridge_render.frame_asset_for(console, color=color)
                with self.subTest(frame=path.name):
                    self.assertIsNone(CartridgeFrame(path).silhouette_id)

    def test_a_see_through_color_makes_a_see_through_shell(self):
        with TemporaryDirectory() as tmp:
            for console in ("GBA", "SFC", "N64"):
                with self.subTest(console=console):
                    path = cartridge_render.custom_frame_for(console, "#b9c0c76b", frames_dir=tmp)
                    frame = CartridgeFrame(path)
                    self.assertEqual(frame.silhouette_id, cartridge_render.SILHOUETTE_MARKER)
                    w, h = frame.size_for_width(200)
                    box, _mask, art = frame._rasterized(w, h)
                    outline = frame._silhouette(w, h)
                    bx, by, bw, bh = box
                    body = [
                        (_pixel(art, x, y)[3], _pixel(outline, x, y)[3])
                        for y in range(0, h, 3)
                        for x in range(0, w, 3)
                        if not (bx - 2 <= x < bx + bw + 2 and by - 2 <= y < by + bh + 2)
                    ]
                    solid = [a for a, s in body if s >= 250]
                    # Inside the outline much of the plastic is see-through ...
                    clear = sum(1 for a in solid if a < 200)
                    self.assertGreater(clear / len(solid), 0.2)
                    # ... and none of it is missing.
                    self.assertGreater(min(solid), 0.4 * 255 * 0.42)


def _shipped_colors(console):
    """A console's shell colors that are files (clear is generated)."""
    return [c for c in cartridge_render.frame_colors_for(console) if c != cartridge_render.CLEAR_COLOR_ID]


#: The frames redone with relief by the Android generator and imported by
#: tools/import_cartridge_frames.py (issues #703 and #724). SFC stays hand-drawn.
RELIEF_CONSOLES = (
    "FC", "GB", "GBC", "SMS", "GG", "SG1000", "S32X", "PCE", "A2600", "A5200",
    "A7800", "CV", "INTV", "LYNX", "NGP", "O2", "VB", "VECTREX", "WS", "N64",
    "GBA", "MD", "NDS", "N3DS", "PS2",
)


class ReliefFrameTests(unittest.TestCase):
    """The relief frames embed WebP, which only an image-rs librsvg decodes."""

    def test_relief_frames_embed_webp_and_the_others_png(self):
        for console in CARTRIDGE_CONSOLES:
            for color in _shipped_colors(console):
                expected = "webp" if console in RELIEF_CONSOLES else "png"
                path = cartridge_render.frame_asset_for(console, color=color)
                with self.subTest(frame=path.name):
                    self.assertIn(f'xlink:href="data:image/{expected};base64,', path.read_text())

    @unittest.skipUnless(rsvg_available(), "librsvg typelib (gir1.2-rsvg-2.0) not installed")
    def test_every_relief_shell_is_drawn(self):
        # A librsvg that cannot decode the WebP draws nothing where the shell
        # is: the cartridge would be a bare sticker. Outside the label window
        # only the shell can be opaque, so count there.
        for console in RELIEF_CONSOLES:
            for color in _shipped_colors(console):
                with self.subTest(console=console, color=color):
                    frame = CartridgeFrame(cartridge_render.frame_asset_for(console, color=color))
                    surface = frame.render(None, width=200)
                    data, stride = surface.get_data(), surface.get_stride()
                    pad = cartridge_render.shadow_pad()
                    w, h = frame.size_for_width(200)
                    bx, by, bw, bh = frame._label_bbox(w, h)
                    # The cartridge's own pixels: the shadow margin around it
                    # is translucent by design.
                    outside = [
                        data[(y + pad) * stride + (x + pad) * 4 + 3]
                        for y in range(0, h, 4)
                        for x in range(0, w, 4)
                        if not (bx <= x < bx + bw and by <= y < by + bh)
                    ]
                    opaque = sum(1 for a in outside if a >= 255)
                    self.assertGreater(opaque / len(outside), 0.3)


class FrameAssetLookupTests(unittest.TestCase):
    """Which consoles have a cartridge frame: the SVG assets are the list."""

    def test_shipped_assets_are_discovered(self):
        consoles = cartridge_render.consoles_with_frames()
        # The frames actually authored so far. A new SVG opts a console in with
        # no code change, so this asserts membership rather than an exact set.
        for console in CARTRIDGE_CONSOLES:
            self.assertIn(console, consoles)
        # Disc-based consoles have no cartridge to frame.
        for console in ("PS", "MCD", "PCECD"):
            self.assertNotIn(console, consoles)

    def test_which_colors_a_console_can_wear(self):
        # A bulk color skips the games that cannot take it (issue 1087).
        from unittest import mock

        self.assertTrue(cartridge_render.can_wear("PS", None))
        self.assertTrue(cartridge_render.can_wear("SFC", "black"))
        self.assertFalse(cartridge_render.can_wear("PS", "black"))
        with mock.patch.object(cartridge_render, "supports_custom_color", return_value=True):
            self.assertTrue(cartridge_render.can_wear("SFC", "#123456"))
        with mock.patch.object(cartridge_render, "supports_custom_color", return_value=False):
            self.assertFalse(cartridge_render.can_wear("SFC", "#123456"))

    def test_has_frame_matches_the_asset_on_disk(self):
        self.assertTrue(cartridge_render.has_frame("SFC"))
        self.assertFalse(cartridge_render.has_frame("PS"))
        self.assertFalse(cartridge_render.has_frame("definitely-not-a-console"))

    def test_lookup_is_driven_by_the_given_directory(self):
        with TemporaryDirectory() as tmp_dir:
            directory = Path(tmp_dir)
            (directory / "XYZ.svg").write_text("<svg/>")
            (directory / "notes.txt").write_text("ignored")
            self.assertEqual(cartridge_render.consoles_with_frames(directory), ["XYZ"])
            self.assertTrue(cartridge_render.has_frame("XYZ", directory))
            self.assertFalse(cartridge_render.has_frame("SFC", directory))
            self.assertEqual(
                cartridge_render.frame_asset_for("XYZ", directory),
                directory / "XYZ.svg",
            )

    def test_cache_key_tells_shell_variants_apart(self):
        # A different shell file is a different composite: nothing to
        # invalidate by hand when the user picks a color.
        with TemporaryDirectory() as tmp_dir:
            directory = Path(tmp_dir)
            (directory / "XYZ.svg").write_text("<svg/>")
            (directory / "XYZ-red.svg").write_text("<svg/>")
            base = cartridge_render._cache_key(None, directory / "XYZ.svg", 200, 1)
            red = cartridge_render._cache_key(None, directory / "XYZ-red.svg", 200, 1)
            self.assertNotEqual(base, red)

    def test_color_variants_are_not_consoles(self):
        # SFC-red.svg is a shell for SFC, not a console called "SFC-red".
        with TemporaryDirectory() as tmp_dir:
            directory = Path(tmp_dir)
            (directory / "XYZ.svg").write_text("<svg/>")
            (directory / "XYZ-red.svg").write_text("<svg/>")
            (directory / "XYZ-gold.svg").write_text("<svg/>")
            self.assertEqual(cartridge_render.consoles_with_frames(directory), ["XYZ"])

    def test_frame_asset_resolution_by_color(self):
        with TemporaryDirectory() as tmp_dir:
            directory = Path(tmp_dir)
            (directory / "XYZ.svg").write_text("<svg/>")
            (directory / "XYZ-red.svg").write_text("<svg/>")
            # A set color resolves to its variant file.
            self.assertEqual(
                cartridge_render.frame_asset_for("XYZ", directory, color="red"),
                directory / "XYZ-red.svg",
            )
            # A color with no file falls back to the authored shell...
            self.assertEqual(
                cartridge_render.frame_asset_for("XYZ", directory, color="blue"),
                directory / "XYZ.svg",
            )
            # ...and so do "default"/None.
            self.assertEqual(
                cartridge_render.frame_asset_for("XYZ", directory, color="default"),
                directory / "XYZ.svg",
            )
            self.assertEqual(
                cartridge_render.frame_asset_for("XYZ", directory),
                directory / "XYZ.svg",
            )

    def test_frame_colors_come_from_the_files_on_disk(self):
        with TemporaryDirectory() as tmp_dir:
            directory = Path(tmp_dir)
            (directory / "XYZ.svg").write_text("<svg/>")
            (directory / "XYZ-red.svg").write_text("<svg/>")
            (directory / "XYZ-gold.svg").write_text("<svg/>")
            self.assertEqual(
                cartridge_render.frame_colors_for("XYZ", directory),
                ["default", "gold", "red"],
            )
            # No base frame, no colors -- variants alone do not opt a console in.
            (directory / "ABC-red.svg").write_text("<svg/>")
            self.assertEqual(cartridge_render.frame_colors_for("ABC", directory), [])

    def test_shipped_variants_resolve_for_every_console(self):
        # Every console with a frame got the full first batch of shells.
        for console in CARTRIDGE_CONSOLES:
            colors = cartridge_render.frame_colors_for(console)
            self.assertIn("red", colors, console)
            self.assertIn("white", colors, console)
            self.assertEqual(
                cartridge_render.frame_asset_for(console, color="red"),
                cartridge_render.CARTRIDGE_ASSETS_DIR / f"{console}-red.svg",
            )

    def test_missing_directory_yields_no_frames(self):
        with TemporaryDirectory() as tmp_dir:
            missing = Path(tmp_dir) / "nope"
            self.assertEqual(cartridge_render.consoles_with_frames(missing), [])
            self.assertFalse(cartridge_render.has_frame("SFC", missing))

    def test_frame_asset_lookup_does_not_require_librsvg(self):
        # Deciding whether a label is worth scraping must not depend on the
        # rendering stack being installed: the typelib can be added later.
        with unittest.mock.patch.object(cartridge_render, "Rsvg", None):
            self.assertFalse(cartridge_render.rsvg_available())
            self.assertTrue(cartridge_render.has_frame("SFC"))
            self.assertIsNone(cartridge_render.cartridge_frame("SFC"))


class WhatRenderReturnsTests(unittest.TestCase):
    def test_a_rendered_cartridge_still_exists_when_the_call_returns(self):
        # The user-visible invariant: a returned path that is not on disk shows
        # up as a missing cartridge, not as an error.
        with TemporaryDirectory() as tmp_dir:
            frame = cartridge_render.cartridge_frame("MD")
            if frame is None or not rsvg_available():
                self.skipTest("librsvg or the MD frame is unavailable")
            out = render_cartridge(None, frame, "MD", "Any", cache_dir=Path(tmp_dir))
            self.assertIsNotNone(out)
            self.assertTrue(out.exists(), f"render_cartridge returned a missing file: {out}")
            self.assertGreater(out.stat().st_size, 0)


#: Layers over a 100x60 frame: a blue board on the left half, the right half
#: fully clear, an outline over everything.
LAYERS_SVG = """<?xml version="1.0"?>
<svg xmlns="http://www.w3.org/2000/svg" width="100" height="60" viewBox="0 0 100 60">
  <rect id="board" x="0" y="0" width="50" height="60" fill="#0000ff"/>
  <rect id="clearness" x="50" y="0" width="50" height="60" fill="#000000"/>
  <rect id="shell-silhouette" x="0" y="0" width="100" height="60" fill="#000000"/>
</svg>
"""


def _solid(width, height, rgb):
    import cairo

    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    cr = cairo.Context(surface)
    cr.set_source_rgb(*rgb)
    cr.paint()
    surface.flush()
    return surface


@unittest.skipUnless(rsvg_available(), "librsvg typelib (gir1.2-rsvg-2.0) not installed")
class SeeThroughColorTests(unittest.TestCase):
    """A color with an opacity draws a see-through shell (issue 1236)."""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)
        self.layers_path = self.dir / "layers.svg"
        self.layers_path.write_text(LAYERS_SVG)

    def test_the_layers_are_read_once_per_size(self):
        layers = cartridge_render.SeeThroughLayers(self.layers_path)
        board, clear = layers.rasters(100, 60)
        self.assertIs(layers.rasters(100, 60)[0], board)
        self.assertEqual(_pixel(board, 10, 10)[3], 255)
        self.assertEqual(_pixel(board, 75, 10)[3], 0)
        self.assertEqual(_pixel(clear, 75, 30)[3], 255)
        self.assertEqual(_pixel(clear, 25, 30)[3], 0)
        # Another size replaces the cached one.
        self.assertIsNot(layers.rasters(50, 30)[0], board)
        self.assertEqual(layers.silhouette(100, 60).get_width(), 100)

    def test_layers_missing_one_are_refused(self):
        bad = self.dir / "bad.svg"
        bad.write_text(LAYERS_SVG.replace('id="clearness"', 'id="other"'))
        with self.assertRaises(CartridgeFrameError):
            cartridge_render.SeeThroughLayers(bad)
        with unittest.mock.patch.object(cartridge_render, "Rsvg", None):
            with self.assertRaises(CartridgeFrameError):
                cartridge_render.SeeThroughLayers(self.layers_path)

    def test_loading_keeps_the_layers_and_remembers_a_bad_file(self):
        first = cartridge_render.load_see_through_layers(self.layers_path)
        self.assertIs(cartridge_render.load_see_through_layers(self.layers_path), first)
        self.assertIsNone(cartridge_render.load_see_through_layers(self.dir / "missing.svg"))
        bad = self.dir / "bad.svg"
        bad.write_text(LAYERS_SVG.replace('id="board"', 'id="other"'))
        with self.assertLogs(cartridge_render.logger, "WARNING"):
            self.assertIsNone(cartridge_render.load_see_through_layers(bad))
        self.assertIsNone(cartridge_render.load_see_through_layers(bad))

    def test_the_shell_fades_where_it_is_clear_and_the_board_shows(self):
        layers = cartridge_render.SeeThroughLayers(self.layers_path)
        shell = _solid(100, 60, (1, 0, 0))
        out = cartridge_render.apply_see_through(shell, layers.rasters(100, 60), 0.4)
        # Left: not clear, so the shell as it was, over the board.
        b, g, r, a = _pixel(out, 25, 30)
        self.assertEqual((r, a), (255, 255))
        # Right: clear, so 40% of the shell and nothing under it.
        b, g, r, a = _pixel(out, 75, 30)
        self.assertAlmostEqual(a, 0.4 * 255, delta=2)
        self.assertEqual(b, 0)

    def test_a_board_shows_through_a_clear_shell(self):
        clear_board = self.dir / "clear-board.svg"
        clear_board.write_text(LAYERS_SVG.replace('x="50" y="0" width="50"', 'x="0" y="0" width="100"'))
        layers = cartridge_render.SeeThroughLayers(clear_board)
        out = cartridge_render.apply_see_through(_solid(100, 60, (1, 0, 0)), layers.rasters(100, 60), 0.5)
        b, g, r, a = _pixel(out, 25, 30)
        self.assertEqual(a, 255)
        self.assertGreater(b, 100)
        self.assertGreater(r, 100)

    def _assets(self):
        """GB's default, black and white shells and its see-through layers."""
        assets = self.dir / "assets"
        (assets / cartridge_render.SEE_THROUGH_SUBDIR).mkdir(parents=True)
        for name in ("GB.svg", "GB-black.svg", "GB-white.svg"):
            (assets / name).write_bytes((FRAME.parent / name).read_bytes())
        (assets / cartridge_render.SEE_THROUGH_SUBDIR / "GB.svg").write_bytes(
            (FRAME.parent / cartridge_render.SEE_THROUGH_SUBDIR / "GB.svg").read_bytes()
        )
        return assets

    def test_clear_is_offered_only_where_a_see_through_shell_can_be_made(self):
        self.assertIn("clear", cartridge_render.frame_colors_for("GB", self._assets()))
        no_layers = self.dir / "no-layers"
        no_layers.mkdir()
        (no_layers / "GB.svg").write_bytes(FRAME.read_bytes())
        self.assertNotIn("clear", cartridge_render.frame_colors_for("GB", no_layers))
        self.assertFalse(cartridge_render.supports_see_through("GB", no_layers))

    def test_a_see_through_color_is_worn_only_where_it_can_be_made(self):
        assets = self._assets()
        self.assertTrue(cartridge_render.can_wear("GB", "#3167b080", assets))
        self.assertTrue(cartridge_render.can_wear("GB", "clear", assets))
        bare = self.dir / "bare"
        bare.mkdir()
        for name in ("GB.svg", "GB-black.svg", "GB-white.svg"):
            (bare / name).write_bytes((FRAME.parent / name).read_bytes())
        self.assertTrue(cartridge_render.can_wear("GB", "#3167b0", bare))
        self.assertFalse(cartridge_render.can_wear("GB", "#3167b080", bare))
        self.assertIsNone(cartridge_render.custom_frame_for("GB", "#3167b080", bare, frames_dir=self.dir))

    def test_clear_stands_for_its_see_through_color(self):
        assets = self._assets()
        with unittest.mock.patch.object(cartridge_render, "request_custom_frame") as request:
            path = cartridge_render.frame_asset_for("GB", assets, color="clear")
        # Not made yet: asked for, and the console's own shell meanwhile.
        self.assertEqual(path, assets / "GB.svg")
        # Asked for under the stored id, the one the cards match on.
        self.assertEqual(request.call_args.args[1], "clear")

    def test_a_clear_shell_made_in_the_background_is_reported_as_clear(self):
        # The grid matches the cards on the id they store: reported only as
        # its hex, a "clear" card kept the default shell until a restart.
        assets = self._assets()
        heard = []
        listener = lambda console, color: heard.append((console, color))  # noqa: E731
        cartridge_render.add_custom_frame_listener(listener)
        self.addCleanup(cartridge_render.remove_custom_frame_listener, listener)
        made = []
        with unittest.mock.patch.object(
            cartridge_render, "custom_frame_for", side_effect=lambda c, h, **_k: made.append(h) or assets / "GB.svg"
        ):
            self.assertTrue(cartridge_render.request_custom_frame("GB", "clear", assets, spawn=lambda w: w()))
        self.assertEqual(made, ["#b9c0c76b"])
        self.assertEqual(heard, [("GB", "clear"), ("GB", "#b9c0c76b")])

    def test_clear_cannot_be_worn_without_librsvg(self):
        assets = self._assets()
        with unittest.mock.patch.object(cartridge_render, "rsvg_available", return_value=False):
            self.assertFalse(cartridge_render.can_wear("GB", "clear", assets))

    def test_only_the_latest_consoles_layers_stay_loaded(self):
        other = self.dir / "other.svg"
        other.write_text(LAYERS_SVG)
        with unittest.mock.patch.object(cartridge_render, "_LAYERS", {}), \
                unittest.mock.patch.object(cartridge_render, "_LAYERS_KEPT", 1):
            cartridge_render.load_see_through_layers(self.layers_path)
            cartridge_render.load_see_through_layers(other)
            self.assertEqual(list(cartridge_render._LAYERS), [str(other)])

    def test_a_see_through_shell_carries_its_outline_and_is_remade_for_new_layers(self):
        assets = self._assets()
        frames = self.dir / "frames"
        path = cartridge_render.custom_frame_for("GB", "#3167b080", assets, frames_dir=frames)
        self.assertTrue(path.name.startswith("GB-3167b080."))
        frame = CartridgeFrame(path)
        self.assertEqual(frame.silhouette_id, cartridge_render.SILHOUETTE_MARKER)
        # Newer layers make the shell stale; the main thread's ask then gets nothing.
        layers = assets / cartridge_render.SEE_THROUGH_SUBDIR / "GB.svg"
        stamp = path.stat().st_mtime_ns + 10_000_000_000
        os.utime(layers, ns=(stamp, stamp))
        self.assertIsNone(
            cartridge_render.custom_frame_for("GB", "#3167b080", assets, frames_dir=frames, generate=False)
        )

    def test_unusable_layers_fail_the_shell(self):
        assets = self._assets()
        (assets / cartridge_render.SEE_THROUGH_SUBDIR / "GB.svg").write_text(
            LAYERS_SVG.replace('id="board"', 'id="other"')
        )
        with self.assertLogs(cartridge_render.logger, "WARNING"):
            self.assertIsNone(
                cartridge_render.custom_frame_for("GB", "#3167b080", assets, frames_dir=self.dir / "f")
            )

    def test_the_preview_is_made_see_through_like_the_shell(self):
        composite = _solid(*CartridgeFrame(FRAME).composite_size(80), (1, 0, 0))
        same = cartridge_render.see_through_preview(composite, "GB", "#3167b0", 80)
        self.assertIs(same, composite)
        self.assertIs(cartridge_render.see_through_preview(composite, "NOPE", "#3167b080", 80), composite)
        out = cartridge_render.see_through_preview(composite, "GB", "#3167b040", 80)
        self.assertIsNot(out, composite)
        self.assertEqual(out.get_width(), composite.get_width())
        with unittest.mock.patch.object(cartridge_render, "load_see_through_layers", return_value=None):
            self.assertIs(cartridge_render.see_through_preview(composite, "GB", "#3167b040", 80), composite)


class OneGamesCartridgeTests(unittest.TestCase):
    """``render_game_cartridge`` and ``details_shows_cartridge`` (issue 1275)."""

    def test_the_shell_in_the_color_renders_with_the_label(self):
        with unittest.mock.patch.object(
            cartridge_render, "cartridge_frame", return_value="red.svg"
        ) as frame, unittest.mock.patch.object(
            cartridge_render, "render_cartridge", return_value="out.png"
        ) as render:
            path = cartridge_render.render_game_cartridge("label.png", "SFC", "Game", color="red", width=90, scale=2)
        self.assertEqual(path, "out.png")
        frame.assert_called_once_with("SFC", color="red")
        render.assert_called_once_with("label.png", "red.svg", "SFC", "Game", width=90, scale=2)

    def test_a_color_with_no_shell_falls_back_to_the_base_shell(self):
        with unittest.mock.patch.object(
            cartridge_render, "cartridge_frame", side_effect=[None, "base.svg"]
        ), unittest.mock.patch.object(cartridge_render, "render_cartridge", return_value="out.png") as render:
            cartridge_render.render_game_cartridge(None, "SFC", "Game", color="teal")
        self.assertEqual(render.call_args.args[:2], (None, "base.svg"))

    def test_no_shell_renders_nothing(self):
        with unittest.mock.patch.object(
            cartridge_render, "cartridge_frame", return_value=None
        ), unittest.mock.patch.object(cartridge_render, "render_cartridge") as render:
            self.assertIsNone(cartridge_render.render_game_cartridge(None, "PS", "Game"))
        render.assert_not_called()

    def test_details_show_the_cartridge_only_from_the_cartridge_view_of_a_shell(self):
        with unittest.mock.patch.object(cartridge_render, "has_frame", side_effect=lambda c: c == "SFC"):
            self.assertTrue(cartridge_render.details_shows_cartridge("cartridge", "SFC"))
            self.assertFalse(cartridge_render.details_shows_cartridge("cover", "SFC"))
            self.assertFalse(cartridge_render.details_shows_cartridge("list", "SFC"))
            self.assertFalse(cartridge_render.details_shows_cartridge("cartridge", "PS"))
