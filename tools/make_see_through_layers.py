#!/usr/bin/env python3
"""Make each console's see-through layers from its white shell (issue 1236).

A cartridge color with an opacity (``#rrggbbaa``) is drawn as a see-through
shell: the app mixes the shell in that color, like any custom color, then
fades it and puts a circuit board underneath (``apply_see_through`` in
``core/cartridge_render.py``). What it needs per console is written here,
as ``see-through/<CONSOLE>.svg`` next to the frames: three images over the
frame's viewBox, by id.

- ``board`` -- the board seen through the plastic: its size, place, edge
  contacts and parts from `BOARDS`, which follows the real boards (the
  research is in the issue). Inside the shell, never under the label window.
- ``clearness`` -- how much of the shell a fully clear one lets through. The
  flat faces, all of it; ridges, grooves and the outline hardly any, the way
  thick clear plastic does, so the silhouette stays readable over any
  background. How far a pixel's shade is from the shell's median shade is
  how much relief it has. Never the label window.
- ``shell-silhouette`` -- the solid outline, which the shadow is cast from.

Rasters are 800 px on the long side, like the relief frames, as PNG.

    tools/make_see_through_layers.py              # every console with a white shell
    tools/make_see_through_layers.py GB N64       # only these

Needs Pillow (requirements-dev.txt) and librsvg's typelib.
"""

import argparse
import base64
import io
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from openemux.core.cartridge_render import (  # noqa: E402  (after the path)
    BOARD_LAYER,
    CARTRIDGE_ASSETS_DIR,
    CLEARNESS_LAYER,
    CUSTOM_FRAME_PX,
    SEE_THROUGH_SUBDIR,
    SILHOUETTE_MARKER,
    CartridgeFrame,
)

#: How quickly relief turns solid: |shade/median - 1| times this, capped at 1.
RELIEF_GAIN = 4.0
#: The outline's solid rim and the board's inset from it, in pixels of an
#: 800 px raster; scaled with the raster (``_filter_size``).
RIM_PX = 9
BOARD_INSET_PX = 15

#: The clearness is a soft mask: stored at this share of the raster size and
#: in this many levels it is a sixth of the bytes, and looks the same.
CLEARNESS_SCALE = 0.5
CLEARNESS_LEVELS = 32

BOARD_RGB = (28, 92, 52)
BOARD_EDGE_RGB = (20, 70, 40)
TRACE_RGB = (40, 118, 70)
CONTACT_RGB = (196, 160, 72)
CHIP_RGB = (24, 24, 27)
CHIP_EDGE_RGB = (58, 58, 64)
CELL_RGB = (176, 180, 186)
CELL_EDGE_RGB = (120, 124, 130)


@dataclass(frozen=True)
class Board:
    """One console's board, as fractions: of the shell, then of the board.

    ``width``/``height`` are of the shell's outline; ``contacts`` the edge
    fingers on the front (0: none to see -- they are on the back, or there
    are only pads under the label); ``span`` how much of the board's width
    they cover; ``finger`` the finger's share of one pitch (2:1 finger to
    gap is 0.67); ``parts`` what sits on it, left to right (``rom``,
    ``chip``, ``small``, ``cell``, ``blob`` -- a chip on board under
    epoxy); ``placement`` ``bottom`` (flush with the
    shell's bottom edge), ``top`` or ``centre``.
    """

    width: float
    height: float
    contacts: int
    span: float
    finger: float
    parts: tuple
    placement: str = "bottom"


#: From the cartridges themselves: the measured ones (GB, GBC, GBA, FC, MD,
#: partly SFC) from board drawings and reproductions, the rest estimated from
#: photos. The sources are in the issue's research notes.
BOARDS = {
    "A2600": Board(0.56, 0.50, 12, 0.68, 0.67, ("rom",)),
    "A5200": Board(0.68, 0.35, 18, 0.60, 0.67, ("rom", "rom")),
    "A7800": Board(0.69, 0.50, 16, 0.74, 0.67, ("rom", "chip")),
    "CV": Board(0.65, 0.53, 15, 0.70, 0.67, ("rom", "rom")),
    "FC": Board(0.83, 0.67, 30, 0.84, 0.63, ("rom", "rom", "chip")),
    "GB": Board(0.90, 0.94, 32, 0.93, 0.67, ("rom", "chip", "small", "cell")),
    "GBC": Board(0.90, 0.70, 32, 0.93, 0.67, ("rom", "chip", "small", "cell")),
    "GBA": Board(0.89, 0.88, 32, 0.94, 0.67, ("rom", "small")),
    "GG": Board(0.88, 0.75, 23, 0.97, 0.71, ("rom", "chip", "cell")),
    "INTV": Board(0.90, 0.40, 22, 0.98, 0.67, ("rom", "rom")),
    "LYNX": Board(0.85, 0.80, 0, 0.0, 0.0, ("blob", "small"), "centre"),
    "MD": Board(0.76, 0.60, 32, 0.97, 0.71, ("rom", "rom", "chip")),
    "N64": Board(0.75, 0.76, 25, 0.72, 0.75, ("rom", "chip", "small")),
    "NDS": Board(0.90, 0.85, 0, 0.0, 0.0, ("rom", "small"), "centre"),
    # A 3DS card is a DS card inside: the chip, and pads on the back.
    "N3DS": Board(0.88, 0.85, 0, 0.0, 0.0, ("rom", "small"), "centre"),
    "NGP": Board(0.90, 0.60, 40, 0.90, 0.67, ("rom",)),
    "O2": Board(0.82, 0.36, 15, 0.85, 0.67, ("rom",)),
    # The HuCard's pads are in the card art, along its top edge.
    "PCE": Board(0.93, 0.35, 0, 0.0, 0.0, ("blob",), "top"),
    # A DVD case holds a disc, not a board, and the cover hides all of it: an
    # empty "board" inside the window leaves only the clear plastic around it.
    "PS2": Board(0.85, 0.85, 0, 0.0, 0.0, (), "centre"),
    # The Pokémon Mini's tiny board: one chip, its pads along the top edge
    # inside the console (issue 1513).
    "POKEMINI": Board(0.78, 0.60, 0, 0.0, 0.0, ("blob",), "top"),
    "S32X": Board(0.76, 0.68, 32, 0.97, 0.71, ("rom", "rom")),
    "SFC": Board(0.75, 0.62, 23, 0.58, 0.75, ("rom", "chip", "small", "cell")),
    "SG1000": Board(0.93, 0.47, 25, 0.97, 0.71, ("rom", "rom")),
    "SMS": Board(0.95, 0.48, 25, 0.96, 0.71, ("rom", "chip")),
    "VB": Board(0.80, 0.65, 30, 0.80, 0.67, ("rom", "small", "cell")),
    "VECTREX": Board(0.70, 0.50, 18, 0.84, 0.67, ("rom",)),
    "WS": Board(0.90, 0.64, 48, 0.90, 0.67, ("rom", "chip", "small")),
    # The Wii keep case, the PS2's case: the cover hides the disc (issue 1513).
    "WII": Board(0.85, 0.85, 0, 0.0, 0.0, (), "centre"),
}

#: A console with a white shell but no entry above (a new one) gets this.
DEFAULT_BOARD = Board(0.80, 0.60, 30, 0.85, 0.67, ("rom", "chip"))

#: Each part's size, as a fraction of the board's (width, height).
PART_SIZES = {
    "rom": (0.30, 0.42), "chip": (0.16, 0.24), "small": (0.10, 0.14), "cell": (0.20, 0.0), "blob": (0.20, 0.0),
}
#: Parts drawn as circles, as wide as they are tall.
ROUND_PARTS = {"cell": (CELL_RGB, CELL_EDGE_RGB), "blob": (CHIP_RGB, CHIP_EDGE_RGB)}


class LayersError(Exception):
    """Layers that cannot be made; the message says which and why."""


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


def median_shade(luma, solid):
    """The median luminance over the solid shell (``solid`` > 0), 1..255."""
    hist = luma.histogram(mask=solid)
    total, seen = sum(hist), 0
    if not total:
        raise LayersError("no solid shell to measure")
    for value, count in enumerate(hist):
        seen += count
        if seen * 2 >= total:
            return max(1, value)
    return 255  # pragma: no cover - the loop always reaches half of the total


def clearness(shell, window):
    """How much of each shell pixel a fully clear shell lets through (L)."""
    body = ImageChops.subtract(shell.getchannel("A"), window)
    luma = shell.convert("RGB").convert("L")
    solid = body.point(lambda a: 255 if a >= 250 else 0)
    med = median_shade(luma, solid)
    relief = luma.point(lambda v: min(255, round(abs(v / med - 1) * RELIEF_GAIN * 255)))
    rim = ImageChops.subtract(body, body.filter(ImageFilter.MinFilter(_filter_size(RIM_PX, body.size))))
    dense = ImageChops.lighter(relief, rim)
    return ImageChops.multiply(body, ImageChops.invert(dense))


def _parts(draw, board, x0, y0, bw, bh, top, bottom):
    """The parts on the board, left to right, between ``top`` and ``bottom``."""
    sizes = [PART_SIZES[kind] for kind in board.parts]
    widths = [w * bw if kind not in ROUND_PARTS else min(w * bw, 0.8 * (bottom - top))
              for kind, (w, _h) in zip(board.parts, sizes)]
    gap = 0.05 * bw
    total = sum(widths) + gap * (len(widths) - 1)
    scale = min(1.0, 0.86 * bw / total) if total else 1.0
    x = x0 + (bw - total * scale) / 2
    for kind, (_w, h), width in zip(board.parts, sizes, widths):
        width *= scale
        middle = (top + bottom) / 2
        if kind in ROUND_PARTS:
            r = width / 2
            fill, edge = ROUND_PARTS[kind]
            draw.ellipse([x, middle - r, x + width, middle + r], fill=fill, outline=edge,
                         width=max(1, round(0.006 * bw)))
        else:
            height = min(h * bh, bottom - top) * (1 if kind == "rom" else 0.9)
            draw.rectangle([x, middle - height / 2, x + width, middle + height / 2],
                           fill=CHIP_RGB, outline=CHIP_EDGE_RGB, width=max(1, round(0.004 * bw)))
        x += width + gap * scale


def board_layer(console, size, alpha, window):
    """The board under the plastic, for ``console``, inside the shell and out of the window."""
    board = BOARDS.get(console, DEFAULT_BOARD)
    inside = alpha.filter(ImageFilter.MinFilter(_filter_size(BOARD_INSET_PX, size)))
    outline = alpha.point(lambda a: 255 if a >= 128 else 0).getbbox()
    room = inside.point(lambda a: 255 if a >= 128 else 0).getbbox()
    if outline is None or room is None:
        raise LayersError(f"{console}: the shell has no body")
    left, top, right, bottom = outline
    bw = board.width * (right - left)
    bh = board.height * (bottom - top)
    x0 = (left + right) / 2 - bw / 2
    if board.placement == "centre":
        y0 = (top + bottom) / 2 - bh / 2
    elif board.placement == "top":
        y0 = room[1]
    else:
        y0 = room[3] - bh
    x1, y1 = x0 + bw, y0 + bh
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    draw.rounded_rectangle([x0, y0, x1, y1], radius=0.02 * bw, fill=BOARD_RGB, outline=BOARD_EDGE_RGB,
                           width=max(1, round(0.006 * bw)))
    contact_h = min(0.085 * bh, 0.06 * (bottom - top)) if board.contacts else 0
    # A few traces, from the contacts up towards the parts.
    for i in range(1, 6):
        tx = x0 + bw * i / 6
        draw.line([tx, y1 - contact_h, tx, y0 + 0.35 * bh], fill=TRACE_RGB, width=max(1, round(0.004 * bw)))
    if board.contacts:
        span = board.span * bw
        pitch = span / board.contacts
        start = x0 + (bw - span) / 2
        finger = pitch * board.finger
        for i in range(board.contacts):
            fx = start + i * pitch + (pitch - finger) / 2
            draw.rectangle([fx, y1 - contact_h, fx + finger, y1 - 0.004 * bh], fill=CONTACT_RGB)
    _parts(draw, board, x0, y0, bw, bh, y0 + 0.12 * bh, y1 - contact_h - 0.10 * bh)
    keep = ImageChops.subtract(inside, window)
    layer.putalpha(ImageChops.multiply(layer.getchannel("A"), keep))
    return layer


def layers(console, shell, window):
    """(board RGBA, clearness L, silhouette L) of a white shell raster."""
    alpha = shell.getchannel("A")
    body = ImageChops.subtract(alpha, window)
    return board_layer(console, shell.size, body, window), clearness(shell, window), ImageChops.lighter(alpha, window)


def png(image):
    out = io.BytesIO()
    image.save(out, "PNG", optimize=True)
    return out.getvalue()


def alpha_png(mask):
    """A mask as a black PNG whose alpha is the mask: all librsvg needs to draw it."""
    image = Image.new("LA", mask.size, 0)
    image.putalpha(mask)
    return png(image)


_ROOT_ATTR = r'\s{name}="([^"]*)"'


def soft_mask(mask):
    """The clearness as it is stored: smaller and in fewer levels (`CLEARNESS_SCALE`)."""
    small = mask.resize(
        (max(1, round(mask.width * CLEARNESS_SCALE)), max(1, round(mask.height * CLEARNESS_SCALE))),
        Image.LANCZOS,
    )
    step = CLEARNESS_LEVELS - 1
    return small.point(lambda v: round(round(v * step / 255) * 255 / step))


def layers_svg(white_svg, board_png, clearness_png, silhouette_png):
    """An SVG with the frame's size and viewBox holding the three layers by id."""
    attrs = {}
    for name in ("width", "height", "viewBox"):
        match = re.search(_ROOT_ATTR.format(name=name), white_svg)
        if match is None:
            raise LayersError(f"the white shell has no {name}")
        attrs[name] = match.group(1)
    x, y, w, h = attrs["viewBox"].replace(",", " ").split()

    def image(layer, data):
        payload = base64.b64encode(data).decode("ascii")
        return (
            f'  <image id="{layer}" x="{x}" y="{y}" width="{w}" height="{h}" '
            f'preserveAspectRatio="none" xlink:href="data:image/png;base64,{payload}" />\n'
        )

    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="no"?>\n'
        f'<svg width="{attrs["width"]}" height="{attrs["height"]}" viewBox="{attrs["viewBox"]}" '
        'xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">\n'
        "  <!-- tools/make_see_through_layers.py (issue 1236) -->\n"
        + image(BOARD_LAYER, board_png)
        + image(CLEARNESS_LAYER, clearness_png)
        + image(SILHOUETTE_MARKER, silhouette_png)
        + "</svg>\n"
    )


def make_layers(console, assets=CARTRIDGE_ASSETS_DIR):
    """Write ``see-through/<console>.svg`` from ``<console>-white.svg``; returns its path."""
    white = Path(assets) / f"{console}-white.svg"
    if not white.is_file():
        raise LayersError(f"{console}: no {white.name}")
    shell, window, _box = rasterize(white)
    board, clear, silhouette = layers(console, shell, window)
    target = Path(assets) / SEE_THROUGH_SUBDIR / f"{console}.svg"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(layers_svg(white.read_text(), png(board), alpha_png(soft_mask(clear)), alpha_png(silhouette)))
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
        written = [make_layers(console, args.assets) for console in consoles]
    except LayersError as exc:
        print(f"make_see_through_layers: {exc}", file=sys.stderr)
        return 1
    print(f"{len(written)} see-through layers written to {args.assets / SEE_THROUGH_SUBDIR}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
