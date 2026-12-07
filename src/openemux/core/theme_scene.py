"""A ready-made theme's scene, taken apart so the window can draw it live.

The ready-made pictures (``tools/theme_backgrounds.py``) are a sky that
stretches plus *layers*: nested ``<svg>`` elements, each the 1600x1000
design box scaled to fit the area (``meet``) and pinned to an edge or a
corner by its ``preserveAspectRatio``. Everything in a layer moves and
scales together, so a layer is rasterised once, as one picture, at the
scale the area gives it -- and when only the area's width changes, the
scale does not, and the window just places the same pictures again
(``ui/scene_background``). That is what makes resizing real-time.

This module is the part without widgets: reading the layers out of the
SVG (:func:`load`), where a layer's box sits in an area (:func:`placement`)
and which part of it shows (:func:`visible_rect`), the part of a layer that
has anything drawn in it (:func:`content_bounds`), and rasterising a sky or
a piece of a layer with GdkPixbuf's SVG loader (librsvg). Rectangles are
``(x, y, width, height)`` in the layer's design units unless said otherwise.
"""

import logging
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

import gi

gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, GLib

logger = logging.getLogger(__name__)

#: The sky is a gradient: drawn this small and stretched, it looks the same.
SKY_SIZE = (64, 512)
#: Where :func:`content_bounds` looks for a layer's drawing, in design
#: units: far past the design box on every side.
PROBE_RECT = (-4000.0, -3000.0, 9600.0, 5000.0)
#: The scale of that look: 1 px for 10 design units.
PROBE_SCALE = 0.1
#: Added around what the look found: a star a pixel wide there may be wider.
PROBE_PAD = 40.0
#: How far past the visible part a layer is drawn on each side, as a share of
#: the visible width: a window widened by up to this much needs no redraw.
MARGIN = 0.25
#: The most pixels one layer is rasterised at.
MAX_LAYER_PIXELS = 16_000_000

_DEFS = re.compile(r"<defs>(.*?)</defs>", re.DOTALL)
_SKY = re.compile(r'<rect width="100%" height="100%"[^>]*/>')
_LAYER = re.compile(
    r'<svg width="100%" height="100%" viewBox="0 0 (\d+(?:\.\d+)?) (\d+(?:\.\d+)?)" '
    r'preserveAspectRatio="x(Min|Mid|Max)Y(Min|Mid|Max) meet" overflow="visible">(.*?)</svg>',
    re.DOTALL,
)
_ALIGN = {"Min": 0.0, "Mid": 0.5, "Max": 1.0}


@dataclass
class Layer:
    """One anchored piece of a scene."""

    #: Where the box is pinned, 0 (left/top) to 1 (right/bottom), per axis.
    align_x: float
    align_y: float
    #: The SVG drawn in the box, in its design units.
    body: str
    box_width: float = 1600.0
    box_height: float = 1000.0
    #: What has anything drawn in it (:func:`content_bounds`); None for nothing.
    bounds: tuple = None


@dataclass
class Scene:
    defs: str
    sky: str
    layers: list = field(default_factory=list)


def parse(text):
    """The :class:`Scene` in SVG ``text``, or None when it is not laid out in layers."""
    sky = _SKY.search(text)
    layers = [
        Layer(_ALIGN[ax], _ALIGN[ay], body, float(width), float(height))
        for width, height, ax, ay, body in _LAYER.findall(text)
    ]
    if sky is None or not layers:
        return None
    defs = _DEFS.search(text)
    return Scene(defs.group(1) if defs else "", sky.group(0), layers)


def load(path):
    """The scene in the SVG at ``path``, or None (unreadable, or not in layers)."""
    try:
        return parse(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        logger.warning("Could not read the scene %s: %s", path, exc)
        return None


def placement(layer, width, height):
    """(scale, x, y): the layer's box in a ``width`` x ``height`` area, in pixels.

    The box fits the area (SVG's ``meet``) and sits where the layer is pinned.
    """
    scale = min(width / layer.box_width, height / layer.box_height)
    x = (width - layer.box_width * scale) * layer.align_x
    y = (height - layer.box_height * scale) * layer.align_y
    return scale, x, y


def visible_rect(layer, width, height):
    """The part of the layer's design space a ``width`` x ``height`` area shows."""
    scale, x, y = placement(layer, width, height)
    return (-x / scale, -y / scale, width / scale, height / scale)


def intersect(first, second):
    """The overlap of two rectangles, or None."""
    x = max(first[0], second[0])
    y = max(first[1], second[1])
    right = min(first[0] + first[2], second[0] + second[2])
    bottom = min(first[1] + first[3], second[1] + second[3])
    if right <= x or bottom <= y:
        return None
    return (x, y, right - x, bottom - y)


def contains(outer, inner):
    """Whether ``inner`` lies inside ``outer`` (a hair of rounding allowed)."""
    slack = 0.5
    return (
        inner[0] >= outer[0] - slack
        and inner[1] >= outer[1] - slack
        and inner[0] + inner[2] <= outer[0] + outer[2] + slack
        and inner[1] + inner[3] <= outer[1] + outer[3] + slack
    )


def shown_part(layer, width, height):
    """What of the layer's drawing an area of this size shows, or None."""
    if layer.bounds is None:
        return None
    return intersect(layer.bounds, visible_rect(layer, width, height))


def wanted_part(layer, width, height):
    """What of the layer to rasterise for this size: the shown part and a margin.

    The margin (:data:`MARGIN` of the visible width each side) lets the
    window grow a little without a redraw.
    """
    if layer.bounds is None:
        return None
    x, y, w, h = visible_rect(layer, width, height)
    wider = (x - w * MARGIN, y, w * (1 + 2 * MARGIN), h)
    return intersect(layer.bounds, wider)


def pixel_size(rect, scale):
    """The pixel size of ``rect`` at ``scale``, and the scale it can have.

    Kept under :data:`MAX_LAYER_PIXELS`: a larger one is drawn at a lower
    scale (and stretched on screen).
    """
    width, height = rect[2] * scale, rect[3] * scale
    if width * height > MAX_LAYER_PIXELS:
        scale *= math.sqrt(MAX_LAYER_PIXELS / (width * height))
        width, height = rect[2] * scale, rect[3] * scale
    return max(1, math.ceil(width)), max(1, math.ceil(height)), scale


def _document(defs, body, viewbox, width, height):
    x, y, w, h = viewbox
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="{x:.3f} {y:.3f} {w:.3f} {h:.3f}" preserveAspectRatio="none">'
        f"<defs>{defs}</defs>{body}</svg>"
    ).encode("utf-8")


def sky_svg(scene, width, height):
    """The scene's sky alone, as an SVG document of this pixel size."""
    return _document(scene.defs, scene.sky, (0, 0, width, height), width, height)


def layer_svg(scene, layer, rect, width, height):
    """``rect`` of the layer, as an SVG document of ``width`` x ``height`` pixels."""
    return _document(scene.defs, layer.body, rect, width, height)


def rasterise(data, width, height):
    """SVG ``data`` (bytes) drawn at ``width`` x ``height``, as a pixbuf.

    Raises GLib.Error when the SVG loader cannot draw it.
    """
    loader = GdkPixbuf.PixbufLoader.new_with_type("svg")
    try:
        loader.set_size(int(width), int(height))
        loader.write(data)
    finally:
        loader.close()
    return loader.get_pixbuf()


def alpha_bounds(pixbuf):
    """(left, top, right, bottom) of what is not transparent, in pixels; or None."""
    pixels = pixbuf.get_pixels()
    stride, channels = pixbuf.get_rowstride(), pixbuf.get_n_channels()
    width, height = pixbuf.get_width(), pixbuf.get_height()
    left, right, top, bottom = width, -1, None, None
    for row in range(height):
        start = row * stride
        alphas = pixels[start + channels - 1:start + width * channels:channels]
        inked = alphas.strip(b"\x00")
        if not inked:
            continue
        if top is None:
            top = row
        bottom = row
        left = min(left, len(alphas) - len(alphas.lstrip(b"\x00")))
        right = max(right, len(alphas.rstrip(b"\x00")) - 1)
    if top is None:
        return None
    return left, top, right + 1, bottom + 1


def content_bounds(scene, layer):
    """The part of the layer's design space that has anything drawn, or None.

    Found by drawing the layer small (:data:`PROBE_SCALE`) over
    :data:`PROBE_RECT` and looking at where it is not transparent.
    """
    x, y, w, h = PROBE_RECT
    width, height = round(w * PROBE_SCALE), round(h * PROBE_SCALE)
    try:
        pixbuf = rasterise(layer_svg(scene, layer, PROBE_RECT, width, height), width, height)
    except GLib.Error as exc:
        logger.warning("Could not measure a scene layer: %s", exc)
        return None
    found = alpha_bounds(pixbuf)
    if found is None:
        return None
    left, top, right, bottom = found
    return (
        x + left / PROBE_SCALE - PROBE_PAD,
        y + top / PROBE_SCALE - PROBE_PAD,
        (right - left) / PROBE_SCALE + 2 * PROBE_PAD,
        (bottom - top) / PROBE_SCALE + 2 * PROBE_PAD,
    )


def measured(path):
    """The scene at ``path`` with every layer's bounds found; None if there is none.

    The slow part of a theme switch (a fraction of a second): for a worker.
    """
    scene = load(path)
    if scene is None:
        return None
    for layer in scene.layers:
        layer.bounds = content_bounds(scene, layer)
    return scene
