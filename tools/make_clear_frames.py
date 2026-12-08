#!/usr/bin/env python3
"""Make the see-through "Clear" cartridge frames from the white ones (issue 1236).

Every console's ``<CONSOLE>-clear.svg`` is derived from its ``-white.svg``:

- **The plastic.** The white shell's shading, tinted smoke grey. Flat faces are
  ``BODY_ALPHA`` opaque; ridges, grooves and the outline get denser, the way
  thick clear plastic does, so the silhouette stays readable over any
  background. How far a pixel is from the shell's median shade is how much
  relief it has.
- **The board.** A plain circuit board, with gold contacts on the bottom edge,
  drawn under the plastic: what makes clear plastic read as clear rather than
  faded. It is narrower than the label, so the shell's sides stay clear, and
  runs from just above the label to the bottom of the shell, never into the
  label window.
- **The label window** keeps the white shell's pixels (the lip's shadow), so the
  cover sits in it exactly as in every other colour.
- **The ``shell-silhouette`` marker**: the shell's solid outline, which the
  compositor casts the shadow from and cuts the shadow out under
  (``core/cartridge_render.py``).

Rasters are 800 px on the long side, like the relief frames, embedded as WebP
with alpha. The SVG is the white one with its art swapped
(``import_cartridge_frames.import_frame``) and the marker added, so the
``label-clip`` marker and the frame units stay as they are.

The relief frames themselves come from the Android generator
(``render-cartridge-frames.py`` in openemux-android); until it renders a
see-through clear shell, the clear frames are made here, and
``import_cartridge_frames.py`` leaves them alone. ``gen_cartridge_colors.py``
calls this for the frames it colours (SFC).

    tools/make_clear_frames.py              # every console with a white shell
    tools/make_clear_frames.py GB N64       # only these

Needs Pillow (requirements-dev.txt) and librsvg's typelib.
"""

import argparse
import base64
import importlib.util
import io
import re
import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from openemux.core.cartridge_render import (  # noqa: E402  (after the path)
    CARTRIDGE_ASSETS_DIR,
    CUSTOM_FRAME_PX,
    SILHOUETTE_MARKER,
    CartridgeFrame,
)

_spec = importlib.util.spec_from_file_location(
    "import_cartridge_frames", Path(__file__).resolve().parent / "import_cartridge_frames.py"
)
import_cartridge_frames = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(import_cartridge_frames)

#: The smoke tint: the "Clear" swatch in core/cartridge_colors.py.
TINT = "#B9C0C7"
#: How opaque the flat faces are. Lower lets a busy theme background through
#: too loudly (measured in the issue); higher reads as faded plastic.
BODY_ALPHA = 0.42
#: How quickly relief turns dense: |shade/median - 1| times this, capped at 1.
RELIEF_GAIN = 4.0
#: A little extra light on faces brighter than the median, as glossy plastic.
GLOSS = 0.10
#: The outline's dense rim and the board's inset from it, in pixels of an
#: 800 px raster; scaled with the raster (``_filter_size``).
RIM_PX = 9
BOARD_INSET_PX = 15

#: How much of the label's width the board leaves clear on each side.
BOARD_SIDE = 0.15

BOARD_RGB = (28, 92, 52)
CONTACT_RGB = (196, 160, 72)

WEBP_QUALITY = 90
IMAGE_OPEN_RE = re.compile(r"<image\b")


class ClearFrameError(Exception):
    """A frame that cannot be made; the message says which and why."""


def raster_size(frame):
    """The frame's pixel size at CUSTOM_FRAME_PX on the long side, rounded like the generator."""
    k = CUSTOM_FRAME_PX / max(frame.width, frame.height)
    return round(frame.width * k), round(frame.height * k)


def surface_to_image(surface):
    """A cairo ARGB32 surface (premultiplied, native BGRA) as a straight-alpha RGBA image."""
    surface.flush()
    return Image.frombuffer(
        "RGBA",
        (surface.get_width(), surface.get_height()),
        bytes(surface.get_data()),
        "raw",
        "BGRa",
        surface.get_stride(),
        1,
    )


def rasterize(svg_path):
    """(shell RGBA, label mask L, label box) of a frame, at raster size."""
    frame = CartridgeFrame(svg_path)
    width, height = raster_size(frame)
    box, mask, art = frame._rasterized(width, height)
    return surface_to_image(art), surface_to_image(mask).getchannel("A"), box


def _filter_size(px, image_size):
    """``px`` (at CUSTOM_FRAME_PX) at this raster's size, as an odd rank-filter size."""
    scaled = max(3, round(px * max(image_size) / CUSTOM_FRAME_PX))
    return scaled | 1


def _hex(color):
    return tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))


def median_shade(luma, solid):
    """The median luminance over the solid shell (``solid`` > 0), 1..255."""
    hist = luma.histogram(mask=solid)
    total, seen = sum(hist), 0
    if not total:
        raise ClearFrameError("no solid shell to measure")
    for value, count in enumerate(hist):
        seen += count
        if seen * 2 >= total:
            return max(1, value)
    return 255  # pragma: no cover - the loop always reaches half of the total


def plastic(shell, window, tint=TINT, body_alpha=BODY_ALPHA):
    """The tinted, see-through plastic, outside the label window."""
    alpha = ImageChops.subtract(shell.getchannel("A"), window)
    luma = shell.convert("RGB").convert("L")
    solid = alpha.point(lambda a: 255 if a >= 250 else 0)
    med = median_shade(luma, solid)

    def channel(level):
        return luma.point(
            lambda v: min(255, round(level * v / med + 255 * GLOSS * max(0.0, v / med - 1)))
        )

    rgb = [channel(level) for level in _hex(tint)]
    relief = luma.point(lambda v: min(255, round(abs(v / med - 1) * RELIEF_GAIN * 255)))
    rim = ImageChops.subtract(alpha, alpha.filter(ImageFilter.MinFilter(_filter_size(RIM_PX, alpha.size))))
    dense = ImageChops.lighter(relief, rim)
    base = round(body_alpha * 255)
    density = dense.point(lambda d: base + round((255 - base) * d / 255))
    return Image.merge("RGBA", (*rgb, ImageChops.multiply(alpha, density)))


def board(size, box, alpha, window):
    """The board under the plastic: inside the label's width, from above it to the bottom edge."""
    width, height = size
    bounds = alpha.point(lambda a: 255 if a >= 128 else 0).getbbox()
    if bounds is None:
        raise ClearFrameError("the shell has no body")
    left, top, right, bottom = bounds
    bx, by, bw, bh = box
    x0 = max(left + 0.06 * width, bx + BOARD_SIDE * bw)
    x1 = min(right - 0.06 * width, bx + bw - BOARD_SIDE * bw)
    y0 = max(top + 0.04 * height, by - 0.04 * height)
    y1 = bottom - 0.03 * height
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    if x1 - x0 < 8 or y1 - y0 < 8:
        return layer
    draw = ImageDraw.Draw(layer)
    draw.rounded_rectangle([x0, y0, x1, y1], radius=0.015 * width, fill=(*BOARD_RGB, 255))
    contact_h = min(0.06 * height, (y1 - y0) / 4)
    pitch = 0.05 * width
    count = max(1, int((x1 - x0) / pitch) - 1)
    margin = ((x1 - x0) - count * pitch) / 2
    for i in range(count):
        x = x0 + margin + i * pitch + pitch * 0.2
        draw.rectangle([x, y1 - contact_h, x + pitch * 0.6, y1 - 0.004 * height], fill=(*CONTACT_RGB, 255))
    # Inside the shell, never under the label window (where the cover goes).
    inside = alpha.filter(ImageFilter.MinFilter(_filter_size(BOARD_INSET_PX, size)))
    keep = ImageChops.subtract(inside, window)
    layer.putalpha(ImageChops.multiply(layer.getchannel("A"), keep))
    return layer


def clear_raster(shell, window, box):
    """(clear frame RGBA, solid silhouette L) from a white shell raster."""
    alpha = shell.getchannel("A")
    body = ImageChops.subtract(alpha, window)
    frame = Image.alpha_composite(board(shell.size, box, body, window), plastic(shell, window))
    # The label window keeps the white shell's own pixels: the lip's shadow.
    frame.paste(shell, (0, 0), window)
    silhouette = ImageChops.lighter(alpha, window)
    return frame, silhouette


def encode_webp(image):
    out = io.BytesIO()
    image.save(out, "WEBP", quality=WEBP_QUALITY, method=6, alpha_quality=100, exact=False)
    return out.getvalue()


def encode_silhouette(silhouette):
    """The outline as a black PNG whose alpha is the shell: all librsvg needs to draw it."""
    image = Image.new("LA", silhouette.size, 0)
    image.putalpha(silhouette)
    out = io.BytesIO()
    image.save(out, "PNG", optimize=True)
    return out.getvalue()


def clear_svg(white_svg, frame_webp, silhouette_png, name):
    """The white SVG with the clear art in it and the silhouette marker under the art."""
    text = import_cartridge_frames.import_frame(white_svg, frame_webp, name)
    vb = re.search(r'viewBox="\s*([-\d.]+)\s+([-\d.]+)\s+([\d.]+)\s+([\d.]+)\s*"', text)
    x, y, w, h = vb.groups()  # import_frame has already refused a frame without one
    payload = base64.b64encode(silhouette_png).decode("ascii")
    marker = (
        f'<image\n       id="{SILHOUETTE_MARKER}"\n       inkscape:label="{SILHOUETTE_MARKER}"\n'
        f'       x="{x}"\n       y="{y}"\n       width="{w}"\n       height="{h}"\n'
        f'       preserveAspectRatio="none"\n'
        f'       xlink:href="data:image/png;base64,{payload}" />'
    )
    text, n = IMAGE_OPEN_RE.subn(lambda m: marker + m.group(0), text, count=1)
    if n != 1:  # pragma: no cover - import_frame has found exactly one image
        raise ClearFrameError(f"{name}: no frame image")
    return re.sub(r'sodipodi:docname="[^"]*"', f'sodipodi:docname="{name}"', text, count=1)


def make_clear_frame(console, assets=CARTRIDGE_ASSETS_DIR):
    """Write ``<console>-clear.svg`` from ``<console>-white.svg``; returns its path."""
    white = Path(assets) / f"{console}-white.svg"
    if not white.is_file():
        raise ClearFrameError(f"{console}: no {white.name}")
    shell, window, box = rasterize(white)
    frame, silhouette = clear_raster(shell, window, box)
    target = Path(assets) / f"{console}-clear.svg"
    target.write_text(
        clear_svg(white.read_text(), encode_webp(frame), encode_silhouette(silhouette), target.name)
    )
    return target


def consoles_with_white(assets):
    return sorted(p.name.removesuffix("-white.svg") for p in Path(assets).glob("*-white.svg"))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("consoles", nargs="*", metavar="CONSOLE")
    ap.add_argument("--assets", type=Path, default=CARTRIDGE_ASSETS_DIR, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    consoles = [c.upper() for c in args.consoles] or consoles_with_white(args.assets)
    try:
        written = [make_clear_frame(console, args.assets) for console in consoles]
    except ClearFrameError as exc:
        print(f"make_clear_frames: {exc}", file=sys.stderr)
        return 1
    print(f"{len(written)} clear frames written to {args.assets}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
