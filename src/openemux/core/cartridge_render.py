"""
Pre-rendered cartridge art: the cover baked into a console cartridge frame.

A frame is an SVG holding the cartridge art plus one object that marks where
the label goes, identified by ``id="label-clip"`` or (Inkscape's Object
Properties label) ``inkscape:label="label-clip"``. The compositor reads that
object's bounding box *and* its exact shape from the art itself, so adding a
console means dropping in one SVG - no coordinates are ever typed in code.

Authoring convention: the marker object must sit *below* the cartridge art in
z-order, and the art must be transparent over it. The compositor draws the
cover into the marker's shape and then paints the frame (with the marker
removed) on top, so the art's own window is what reveals the cover.

A see-through shell (a color with an opacity, issue 1236) carries a second
marker, ``shell-silhouette``: the shell's solid outline, which the art's own
alpha no longer is. The shadow is cast from it and cut out under it, so the
plastic shows what is behind the card and not the cartridge's own shadow. It
is removed from the art like the label marker, and a frame without one is
drawn exactly as before. Such shells are generated like the custom colors,
from the console's see-through layers (`apply_see_through`).

Widget-free on purpose: Rsvg/GdkPixbuf/cairo are drawing libraries, not GTK,
so this stays in core/ and is testable without a display.
"""

import base64
import hashlib
import io
import logging
import os
import re
import sys
import threading
import xml.etree.ElementTree as ET
from pathlib import Path

import cairo
import gi

gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gio, GLib, GdkPixbuf

from openemux.core.atomic_write import atomic_write_bytes
from openemux.core.cartridge_colors import (
    color_opacity,
    color_swatch,
    hex_to_rgb,
    is_custom_color,
    normalize_color_id,
    opaque_hex,
    parse_hex,
)
from openemux.core.library_view import renders_cartridge
from openemux.core.paths import store_path
from openemux.core.scraper import COVER_ART, LABEL_ART
from openemux.core.systems import resolve_system_id

try:
    gi.require_version("Rsvg", "2.0")
    from gi.repository import Rsvg
except (ImportError, ValueError):  # typelib missing: SVG frames are unavailable
    Rsvg = None

logger = logging.getLogger(__name__)

# Bump whenever the frame art or the compositing logic changes so every cached
# composite is regenerated.
FRAME_CACHE_VERSION = 5

#: The shadow baked under the cartridge (issue 903): offset down, blur radius
#: and opacity in logical pixels, like the CSS drop-shadow it replaces
#: (``0 3px 6px rgba(0,0,0,0.45)``), and the transparent margin the composite
#: grows by on every side to hold it. All scaled with the composite.
SHADOW_OFFSET_Y = 3
SHADOW_BLUR = 6
SHADOW_ALPHA = 0.45
SHADOW_PAD = 8

# The name the frame author gives the label object, as an id or inkscape:label.
CLIP_MARKER = "label-clip"

#: The solid outline of a see-through shell (issue 1236), named the same way.
SILHOUETTE_MARKER = "shell-silhouette"

# The authored shell: the bare <CONSOLE>.svg, not a -<color> variant.
DEFAULT_FRAME_COLOR = "default"

# Blank-sticker tone used where no cover art is available.
BLANK_LABEL_RGB = (0.87, 0.86, 0.83)

SVG_NS = "http://www.w3.org/2000/svg"
INKSCAPE_NS = "http://www.inkscape.org/namespaces/inkscape"

DEFAULT_CACHE_DIR = store_path("cartridge_cache")

#: Shells generated for a custom color (issue 983): ``<CONSOLE>-<rrggbb>.svg``.
CUSTOM_FRAMES_DIR = store_path("cartridge_frames")

#: Long side, in pixels, of a generated shell. The relief frames are 800 px
#: rasters, so a custom shell is exactly as sharp as a named one.
CUSTOM_FRAME_PX = 800

#: The two shipped shells every custom one is reconstructed from.
MIX_SOURCES = ("black", "white")

#: Bump when the way a custom shell is made changes, so every shell made
#: the old way is made again (it is part of the file name).
CUSTOM_FRAME_VERSION = 1

#: Below this many pixels the mix computes each value directly; above it, a
#: 64 K lookup table per channel is cheaper than one call per value.
_MIX_LUT_MIN_PIXELS = 65536

# The shipped frame assets. They live under ui/ because that is where the app's
# image assets are kept, but this module is their only reader, so the lookup
# belongs here: a console is frame-capable iff its SVG exists, and dropping in
# one file is the whole opt-in. Anything that needs to know (the grid, and the
# post-import label sync) asks here instead of keeping a second list.
CARTRIDGE_ASSETS_DIR = Path(__file__).resolve().parent.parent / "ui" / "assets" / "images" / "cartridges"

#: Each console's see-through layers, ``<dir>/see-through/<CONSOLE>.svg``
#: (made by tools/make_see_through_layers.py from the white shell): three
#: images over the frame's viewBox, by id -- the circuit board seen through
#: the plastic, the ``clearness`` (how much of the shell a fully clear one
#: lets through: the flat faces, not the outline or the ridges) and the
#: solid outline (`SILHOUETTE_MARKER`).
SEE_THROUGH_SUBDIR = "see-through"
BOARD_LAYER = "board"
CLEARNESS_LAYER = "clearness"

#: The named color drawn as a see-through shell rather than read from a
#: ``<CONSOLE>-clear.svg``: the smoke tint at its swatch's opacity.
CLEAR_COLOR_ID = "clear"


class CartridgeFrameError(RuntimeError):
    """The frame SVG cannot be used as a cartridge frame."""


def rsvg_available() -> bool:
    """True when the librsvg introspection typelib is installed."""
    return Rsvg is not None


def frame_asset_for(console, assets_dir=None, color=None) -> Path | None:
    """The shipped frame SVG for a console, or None when none was authored.

    ``color`` picks a shell variant (``<CONSOLE>-<color>.svg``); the authored
    default is the bare ``<CONSOLE>.svg``. A color with no file falls back to
    the default shell, so a stale stored color never breaks rendering. A
    custom color (``#rrggbb``, issue 983) is a shell generated on first use;
    see `custom_frame_for`.

    Existence of the file is the whole test, deliberately: librsvg availability
    is a separate, recoverable concern (a user can install the typelib later),
    so callers that only need to know whether a console *has* a frame -- such as
    deciding whether a cartridge label is worth scraping -- are not gated on it.
    Rendering paths use `cartridge_frame(...)`, which does check.
    """
    directory = Path(assets_dir) if assets_dir is not None else CARTRIDGE_ASSETS_DIR
    stored = color
    color = _as_custom(color)
    if color and is_custom_color(color):
        # Never made here: this runs on the main thread when a card binds,
        # and a shell takes a good part of a second. A missing or stale one
        # is made in the background and the default stands in until then.
        custom = custom_frame_for(console, color, assets_dir=directory, generate=False)
        if custom is not None:
            return custom
        # Asked for under the id the cards store ("clear", not its hex), so
        # the ready shell is reported under the id they match on.
        request_custom_frame(console, stored, assets_dir=directory)
    elif color and color != DEFAULT_FRAME_COLOR:
        variant = directory / f"{console}-{color}.svg"
        if variant.is_file():
            return variant
    candidate = directory / f"{console}.svg"
    return candidate if candidate.is_file() else None


#: Consoles whose frame is a game case (issue 1415): the window shows the box
#: art, slid behind the case's sleeve, not a cartridge label. The Android
#: app's ``CartFrame.cover``. Their games have no labels to fetch or choose.
COVER_FRAME_CONSOLES = frozenset({"PS2", "WII"})


def shows_cover(console) -> bool:
    """Whether ``console``'s frame shows the box art in its window."""
    return resolve_system_id(console) in COVER_FRAME_CONSOLES


def window_art_kind(console) -> str:
    """The artwork kind drawn in ``console``'s frame window: cover or label."""
    return COVER_ART if shows_cover(console) else LABEL_ART


def label_consoles(assets_dir=None) -> list[str]:
    """The consoles with a frame whose window takes a label: the ones a
    label pass fetches for."""
    return [console for console in consoles_with_frames(assets_dir) if not shows_cover(console)]


def has_frame(console, assets_dir=None) -> bool:
    """True when a cartridge frame was authored for this console."""
    return frame_asset_for(console, assets_dir) is not None


def consoles_with_frames(assets_dir=None) -> list[str]:
    """Console ids that have a frame, sorted, derived from the shipped assets.

    Only base frames count: a ``-<color>`` variant is a shell for a console
    already in the list, not a console of its own.
    """
    directory = Path(assets_dir) if assets_dir is not None else CARTRIDGE_ASSETS_DIR
    if not directory.is_dir():
        return []
    return sorted(
        path.stem
        for path in directory.glob("*.svg")
        if path.is_file() and "-" not in path.stem
    )


def frame_colors_for(console, assets_dir=None) -> list[str]:
    """Shell color ids available for a console, from the files on disk.

    Always starts with the default shell when the console has a frame at all;
    empty when it has none. Order is left to the caller (the menu sorts by the
    palette table), so this is plain sorted ids.
    """
    directory = Path(assets_dir) if assets_dir is not None else CARTRIDGE_ASSETS_DIR
    if not (directory / f"{console}.svg").is_file():
        return []
    prefix = f"{console}-"
    variants = {
        path.stem[len(prefix):]
        for path in directory.glob(f"{prefix}*.svg")
        if path.is_file() and path.stem[len(prefix):]
    }
    if _has_see_through_sources(console, directory):
        variants.add(CLEAR_COLOR_ID)
    return [DEFAULT_FRAME_COLOR] + sorted(variants)


def _as_custom(color):
    """The named "clear" as the see-through color it is drawn in; others as they are."""
    if color and normalize_color_id(color) == CLEAR_COLOR_ID:
        return parse_hex(color_swatch(CLEAR_COLOR_ID), opacity=True)
    return color


def cartridge_frame(console, assets_dir=None, color=None) -> Path | None:
    """The frame SVG for a console when it exists *and* can actually be used."""
    candidate = frame_asset_for(console, assets_dir, color=color)
    if candidate is None or not rsvg_available():
        return None
    return candidate if load_frame(candidate) else None


# ---------------------------------------------------------------- custom colors
#
# Every shipped shell color is one linear "colorize" of the same render: each
# pixel is the flood color times a shade of its own, and the label window's
# shadow and any metal contacts are kept as rendered (the Android generator,
# render-cartridge-frames.py, and tools/gen_cartridge_colors.py for the
# filter frames). Linear in the flood color, so any other color follows,
# exactly, from two of the shipped ones: per channel,
#
#     C = A + k * (B - A),   k = (f - f_A) / (f_B - f_A)
#
# with A and B the black and white shells and f the flood channel. Kept
# pixels are equal in A and B, so they come through untouched. The same holds
# for whole composites (cover, shell and shadow), which is what the custom
# color dialog previews with.


def mix_shell(dark, light, color_hex, byteorder=None):
    """``dark`` (the black shell) and ``light`` (the white one), repainted in ``color_hex``.

    Both are ARGB32 surfaces of the same size: two shells, or two composites
    of the same game. Works on premultiplied values -- the formula is linear,
    so it holds there too -- and clamps each channel to the pixel's alpha, so
    the result stays a valid premultiplied surface for colors outside the
    black-white span (a channel's ``k`` below 0 or above 1).
    """
    width, height = dark.get_width(), dark.get_height()
    if (light.get_width(), light.get_height()) != (width, height):
        raise ValueError("the two shells differ in size")
    dark.flush()
    light.flush()
    stride = dark.get_stride()
    a = bytes(dark.get_data())
    b = bytes(light.get_data())
    target = hex_to_rgb(color_hex)
    floor = hex_to_rgb(color_swatch(MIX_SOURCES[0]))
    ceiling = hex_to_rgb(color_swatch(MIX_SOURCES[1]))
    if (byteorder or sys.byteorder) == "little":
        rgb_bytes, alpha_byte = (2, 1, 0), 3
    else:
        rgb_bytes, alpha_byte = (1, 2, 3), 0
    alpha = a[alpha_byte::4]
    use_lut = width * height >= _MIX_LUT_MIN_PIXELS
    out = bytearray(a)
    for channel, offset in enumerate(rgb_bytes):
        k = (target[channel] - floor[channel]) / (ceiling[channel] - floor[channel])
        plane_a, plane_b = a[offset::4], b[offset::4]
        if use_lut:
            lut = bytes(
                min(255, max(0, round(x + k * (y - x)))) for x in range(256) for y in range(256)
            )
            plane = bytes(map(lut.__getitem__, map(int.__or__, map((256).__mul__, plane_a), plane_b)))
        else:
            plane = bytes(
                min(255, max(0, round(x + k * (y - x)))) for x, y in zip(plane_a, plane_b)
            )
        out[offset::4] = bytes(map(min, plane, alpha))
    return cairo.ImageSurface.create_for_data(out, cairo.FORMAT_ARGB32, width, height, stride)


def _shell_raster(path, width, height):
    """A frame SVG drawn at ``width`` x ``height``, label marker left out."""
    _register_namespaces()
    # frames are SVG assets shipped with the app, not user input
    root = ET.fromstring(Path(path).read_bytes())  # nosec B314
    parent, clip = _find_clip_element(root)
    if clip is not None:
        parent.remove(clip)
    handle = _handle_from_bytes(ET.tostring(root, encoding="utf-8"))
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    handle.render_document(cairo.Context(surface), CartridgeFrame._viewport(width, height))
    surface.flush()
    return surface


def _png_bytes(surface):
    out = io.BytesIO()
    surface.write_to_png(out)
    return out.getvalue()


def _custom_frame_svg(source_path, png_bytes, silhouette_png=None):
    """The source frame's document with its art swapped for ``png_bytes``.

    Only the label marker is kept, with every group on the way to it (their
    transforms place it); the raster goes on top of it, over the whole
    viewBox, as the authoring convention wants (marker below the art). A
    see-through shell's ``silhouette_png`` goes in as its `SILHOUETTE_MARKER`,
    under the art too.
    """
    _register_namespaces()
    root = ET.fromstring(Path(source_path).read_bytes())  # nosec B314
    parent, clip = _find_clip_element(root)
    if clip is None:
        raise CartridgeFrameError(f"{Path(source_path).name} has no object named '{CLIP_MARKER}'")
    parents = {child: node for node in root.iter() for child in node}
    path = [clip]
    while path[-1] is not root:
        path.append(parents[path[-1]])
    keep = set(map(id, path))
    for node in path[1:]:
        for child in list(node):
            if id(child) not in keep:
                node.remove(child)
    box = (root.get("viewBox") or "").replace(",", " ").split()
    if len(box) != 4:
        box = ["0", "0", _svg_length(root.get("width")), _svg_length(root.get("height"))]

    def add_image(data, marker=None):
        image = ET.SubElement(root, f"{{{SVG_NS}}}image")
        if marker is not None:
            image.set("id", marker)
            image.set(f"{{{INKSCAPE_NS}}}label", marker)
        image.set("x", box[0])
        image.set("y", box[1])
        image.set("width", box[2])
        image.set("height", box[3])
        image.set("preserveAspectRatio", "none")
        image.set(
            "{http://www.w3.org/1999/xlink}href",
            "data:image/png;base64," + base64.b64encode(data).decode("ascii"),
        )

    if silhouette_png is not None:
        add_image(silhouette_png, SILHOUETTE_MARKER)
    add_image(png_bytes)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _svg_length(value):
    """A root width/height as a bare number (``"177px"`` -> ``"177"``)."""
    match = re.match(r"\s*([\d.]+)", value or "")
    return match.group(1) if match else "0"


_CUSTOM_LOCKS = {}
_CUSTOM_LOCKS_GUARD = threading.Lock()


def _custom_lock(target):
    # Grid cards resolve their frames from several threads: one generation
    # per file, the others wait for it and then find it on disk.
    with _CUSTOM_LOCKS_GUARD:
        return _CUSTOM_LOCKS.setdefault(str(target), threading.Lock())


def custom_frame_path(console, color_hex, frames_dir=None) -> Path:
    """Where the generated shell for a console and a custom color lives."""
    directory = Path(frames_dir) if frames_dir is not None else CUSTOM_FRAMES_DIR
    name = f"{console}-{normalize_color_id(color_hex)[1:]}.v{CUSTOM_FRAME_VERSION}.svg"
    return directory / name


def custom_frame_sources(console, assets_dir=None):
    """The shipped black and white shells of a console, or None without both."""
    directory = Path(assets_dir) if assets_dir is not None else CARTRIDGE_ASSETS_DIR
    sources = [directory / f"{console}-{color}.svg" for color in MIX_SOURCES]
    return sources if all(source.is_file() for source in sources) else None


def supports_custom_color(console, assets_dir=None) -> bool:
    """Whether a custom shell color can be made for this console."""
    return rsvg_available() and custom_frame_sources(console, assets_dir) is not None


def see_through_layers_path(console, assets_dir=None) -> Path:
    """Where a console's see-through layers live (they may not exist)."""
    directory = Path(assets_dir) if assets_dir is not None else CARTRIDGE_ASSETS_DIR
    return directory / SEE_THROUGH_SUBDIR / f"{console}.svg"


def _has_see_through_sources(console, directory):
    return (
        custom_frame_sources(console, directory) is not None
        and see_through_layers_path(console, directory).is_file()
    )


def supports_see_through(console, assets_dir=None) -> bool:
    """Whether a see-through shell (a color with an opacity) can be made here."""
    directory = Path(assets_dir) if assets_dir is not None else CARTRIDGE_ASSETS_DIR
    return rsvg_available() and _has_see_through_sources(console, directory)


def can_wear(console, color_id, assets_dir=None) -> bool:
    """Whether a game on ``console`` can wear ``color_id`` (issue 1087).

    ``None`` (back to the console's shell) always can. A named color needs
    its shell on disk for that console, a custom one a console custom shells
    can be made for. A bulk change of many consoles' games skips the rest.
    """
    if color_id is None:
        return True
    if is_custom_color(color_id):
        if color_opacity(color_id) < 1:
            return supports_see_through(console, assets_dir)
        return supports_custom_color(console, assets_dir)
    if normalize_color_id(color_id) == CLEAR_COLOR_ID:
        # Drawn, not shipped: without librsvg it can never be made.
        return supports_see_through(console, assets_dir)
    return normalize_color_id(color_id) in frame_colors_for(console, assets_dir)


def custom_frame_for(
    console, color_hex, assets_dir=None, frames_dir=None, generate=True
) -> Path | None:
    """The shell SVG for ``console`` in a custom color, generated on first use.

    None when the color is not a custom one, the console has no black and
    white shells to make it from, librsvg is missing, or generation fails --
    callers then fall back to the default shell, like a stale named color.
    Regenerated when a shipped source is newer than the file, so new art
    reaches custom shells too. With ``generate=False`` only a shell already
    made and current is returned: the main thread's way of asking.
    """
    if not is_custom_color(color_hex) or not rsvg_available():
        return None
    sources = custom_frame_sources(console, assets_dir)
    if sources is None:
        return None
    opacity = color_opacity(color_hex)
    layers_path = None
    if opacity < 1:
        layers_path = see_through_layers_path(console, assets_dir)
        if not layers_path.is_file():
            return None
    target = custom_frame_path(console, color_hex, frames_dir)
    with _custom_lock(target):
        try:
            inputs = sources + ([layers_path] if layers_path is not None else [])
            newest = max(source.stat().st_mtime_ns for source in inputs)
            if target.is_file() and target.stat().st_mtime_ns >= newest:
                return target
            if not generate:
                return None
            ok, width, height = Rsvg.Handle.new_from_file(
                str(sources[0])
            ).get_intrinsic_size_in_pixels()
            if not ok or width <= 0 or height <= 0:
                raise CartridgeFrameError(f"{sources[0].name} has no intrinsic size")
            factor = CUSTOM_FRAME_PX / max(width, height)
            out_w = max(1, round(width * factor))
            out_h = max(1, round(height * factor))
            mixed = mix_shell(
                _shell_raster(sources[0], out_w, out_h),
                _shell_raster(sources[1], out_w, out_h),
                opaque_hex(color_hex),
            )
            silhouette_png = None
            if layers_path is not None:
                layers = load_see_through_layers(layers_path)
                if layers is None:
                    raise CartridgeFrameError(f"{layers_path.name}: unusable see-through layers")
                mixed = apply_see_through(mixed, layers.rasters(out_w, out_h), opacity)
                silhouette_png = _png_bytes(layers.silhouette(out_w, out_h))
            atomic_write_bytes(
                target, _custom_frame_svg(sources[0], _png_bytes(mixed), silhouette_png)
            )
        except (CartridgeFrameError, GLib.Error, ET.ParseError, OSError, ValueError) as exc:
            logger.warning("cartridge: custom shell %s %s failed: %s", console, color_hex, exc)
            return None
    return target


#: Called as ``listener(console, color_hex)``, from a worker thread, when a
#: shell asked for by `request_custom_frame` is ready. The window turns that
#: into a redraw of the cards wearing it.
_CUSTOM_FRAME_LISTENERS = []
_REQUESTED = set()
_REQUESTED_LOCK = threading.Lock()


def add_custom_frame_listener(listener):
    _CUSTOM_FRAME_LISTENERS.append(listener)


def remove_custom_frame_listener(listener):
    if listener in _CUSTOM_FRAME_LISTENERS:
        _CUSTOM_FRAME_LISTENERS.remove(listener)


def _spawn_worker(target):
    threading.Thread(target=target, daemon=True).start()


def request_custom_frame(console, color_hex, assets_dir=None, spawn=None):
    """Make a custom shell in the background, then tell the listeners.

    One request per console and color at a time: every card wearing the
    color asks while it waits, and they all get the one shell.
    """
    key = (console, normalize_color_id(color_hex), str(assets_dir))
    with _REQUESTED_LOCK:
        if key in _REQUESTED:
            return False
        _REQUESTED.add(key)

    def work():
        resolved = _as_custom(color_hex)
        try:
            made = custom_frame_for(console, resolved, assets_dir=assets_dir)
        finally:
            with _REQUESTED_LOCK:
                _REQUESTED.discard(key)
        if made is not None:
            # "clear" is drawn as its see-through hex: cards may store either.
            colors = dict.fromkeys((normalize_color_id(color_hex), normalize_color_id(resolved)))
            for listener in list(_CUSTOM_FRAME_LISTENERS):
                for color in colors:
                    listener(console, color)

    (spawn or _spawn_worker)(work)
    return True


def custom_preview_sources(cover_path, console, rom_name, width, scale=1, cache_dir=None):
    """A game's composites in the black and white shells, as surfaces.

    What the custom color dialog mixes on every change (`mix_shell`): the
    composites carry the cover and the shadow, which come through the mix
    untouched. None when either cannot be rendered.
    """
    sources = custom_frame_sources(console)
    if sources is None or not rsvg_available():
        return None
    surfaces = []
    for source in sources:
        path = render_cartridge(
            cover_path, source, console, rom_name, width=width, scale=scale,
            cache_dir=cache_dir or DEFAULT_CACHE_DIR,
        )
        if path is None:
            return None
        surfaces.append(cairo.ImageSurface.create_from_png(str(path)))
    return tuple(surfaces)


# ------------------------------------------------------------ see-through
#
# A color with an opacity (issue 1236) is the same shell, mixed like any
# custom color, then made see-through with the console's layers: the board
# goes underneath, and the shell is faded where its ``clearness`` says --
# the flat faces down to the color's opacity, the outline and the ridges
# hardly at all, which is what keeps a clear shell readable. The label window
# is never in the clearness, so the cover's window and its lip stay as they
# are.


class SeeThroughLayers:
    """One console's see-through layers, rasterized once per size."""

    def __init__(self, path):
        if Rsvg is None:
            raise CartridgeFrameError("librsvg typelib (gir1.2-rsvg-2.0) is not installed")
        self.path = Path(path)
        self._handle = Rsvg.Handle.new_from_data(self.path.read_bytes())
        for layer in (BOARD_LAYER, CLEARNESS_LAYER, SILHOUETTE_MARKER):
            if not self._handle.has_sub(f"#{layer}"):
                raise CartridgeFrameError(f"{self.path.name} has no '{layer}' layer")
        # librsvg handles are not thread-safe (see CartridgeFrame).
        self._lock = threading.Lock()
        self._cache = {}

    def _layer(self, layer, width, height):
        key = (layer, width, height)
        with self._lock:
            cached = self._cache.get(key)
            if cached is not None:
                return cached
            surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
            self._handle.render_layer(
                cairo.Context(surface), f"#{layer}", CartridgeFrame._viewport(width, height)
            )
            surface.flush()
            # The latest size of each layer is enough: a shell is made at one
            # size, a preview at another.
            self._cache = {k: v for k, v in self._cache.items() if k[0] != layer}
            self._cache[key] = surface
            return surface

    def rasters(self, width, height):
        """(board, clearness) at this size, for `apply_see_through`."""
        return self._layer(BOARD_LAYER, width, height), self._layer(CLEARNESS_LAYER, width, height)

    def silhouette(self, width, height):
        return self._layer(SILHOUETTE_MARKER, width, height)


_LAYERS = {}
_LAYERS_LOCK = threading.Lock()
#: How many consoles' layers stay loaded. Each keeps its rasters at shell
#: size (some 9 MB): a bulk "Clear" across the library must not keep them all.
_LAYERS_KEPT = 2


def load_see_through_layers(path) -> SeeThroughLayers | None:
    """A console's layers, parsed once and kept; None when they cannot be used."""
    path = Path(path)
    try:
        key = (str(path), path.stat().st_mtime_ns)
    except OSError:
        return None
    with _LAYERS_LOCK:
        cached = _LAYERS.get(str(path))
        if cached is not None and cached[0] == key:
            return cached[1]
        try:
            layers = SeeThroughLayers(path)
        except (CartridgeFrameError, GLib.Error) as exc:
            logger.warning("cartridge: unusable see-through layers %s: %s", path, exc)
            layers = None
        _LAYERS.pop(str(path), None)
        _LAYERS[str(path)] = (key, layers)
        while len(_LAYERS) > _LAYERS_KEPT:
            del _LAYERS[next(iter(_LAYERS))]
        return layers


def apply_see_through(shell, rasters, opacity, x=0, y=0):
    """``shell`` made see-through at ``opacity``, the board underneath.

    ``rasters`` are the layers (`SeeThroughLayers.rasters`) at the size of
    the shell, drawn at ``x``, ``y`` on it: a composite has the shell inside
    its shadow margin. Every pixel the clearness leaves out (the window, the
    outline, the shadow) keeps the shell's own. A new surface.
    """
    board, clearness = rasters
    width, height = shell.get_width(), shell.get_height()
    # How much of each pixel stays: 1 - (1 - opacity) * clearness.
    keep = cairo.ImageSurface(cairo.FORMAT_A8, width, height)
    cr = cairo.Context(keep)
    cr.set_source_rgba(0, 0, 0, 1)
    cr.paint()
    cr.set_operator(cairo.OPERATOR_DEST_OUT)
    cr.set_source_surface(clearness, x, y)
    cr.paint_with_alpha(1 - min(1.0, max(0.0, opacity)))
    keep.flush()
    out = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    cr = cairo.Context(out)
    cr.set_source_surface(board, x, y)
    cr.paint()
    cr.set_source_surface(shell, 0, 0)
    cr.mask_surface(keep, 0, 0)
    out.flush()
    return out


def see_through_preview(composite, console, color_id, width, scale=1, assets_dir=None):
    """A composite of `custom_preview_sources` made see-through like ``color_id``.

    What the Custom Color dialog shows while the opacity is below full: the
    mixed composite with the layers laid over its cartridge, so a drag of the
    slider costs a few cairo operations, not a shell. The composite as it was
    for an opaque color or a console with no layers.
    """
    opacity = color_opacity(color_id)
    if opacity >= 1 or not supports_see_through(console, assets_dir):
        return composite
    layers = load_see_through_layers(see_through_layers_path(console, assets_dir))
    sources = custom_frame_sources(console, assets_dir)
    frame = load_frame(sources[0])
    if layers is None or frame is None:
        return composite
    out_w, out_h = frame.size_for_width(int(round(width * scale)))
    pad = shadow_pad(scale)
    return apply_see_through(composite, layers.rasters(out_w, out_h), opacity, pad, pad)


def _register_namespaces():
    ET.register_namespace("", SVG_NS)
    ET.register_namespace("svg", SVG_NS)
    ET.register_namespace("inkscape", INKSCAPE_NS)
    ET.register_namespace("sodipodi", "http://sodipodi.sourceforge.net/DTD/sodipodi-0.dtd")
    ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")


def _find_clip_element(root):
    """Locate the label marker by id first, then by Inkscape label."""
    return _find_marker(root, CLIP_MARKER)


def _find_marker(root, name):
    """(parent, element) of the object called ``name``: by id first, then by Inkscape label."""
    inkscape_label = f"{{{INKSCAPE_NS}}}label"
    by_label = None
    for parent in root.iter():
        for child in parent:
            if child.get("id") == name:
                return parent, child
            if by_label is None and child.get(inkscape_label) == name:
                by_label = (parent, child)
    if by_label:
        return by_label
    return None, None


def _handle_from_bytes(data: bytes):
    stream = Gio.MemoryInputStream.new_from_bytes(GLib.Bytes.new(data))
    return Rsvg.Handle.new_from_stream_sync(stream, None, Rsvg.HandleFlags.FLAGS_NONE, None)


def _rgb_pixel(rgb):
    """A GdkPixbuf fill value (0xRRGGBBAA) for a 0..1 RGB triple."""
    red, green, blue = (max(0, min(255, int(round(c * 255)))) for c in rgb)
    return (red << 24) | (green << 16) | (blue << 8) | 0xFF


def _pixbuf_to_surface(pixbuf, byteorder=None) -> cairo.ImageSurface:
    """GdkPixbuf -> cairo surface, straight from the pixels.

    Without Gdk (GTK) helpers, and -- since issue 902 -- without the PNG
    round trip that used to stand in for them: encoding the scaled label to
    PNG in memory and decoding it again was two of the three PNG passes on
    every first render of a cartridge. The pixel rows are repacked from the
    pixbuf's RGB into cairo's native-endian 32-bit RGB24 with slice
    assignments, which run at C speed. A cover with an alpha channel is
    flattened onto the blank-sticker tone first, which is what backs the
    label window anyway.
    """
    width, height = pixbuf.get_width(), pixbuf.get_height()
    if pixbuf.get_has_alpha():
        flat = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, width, height)
        flat.fill(_rgb_pixel(BLANK_LABEL_RGB))
        pixbuf.composite(
            flat, 0, 0, width, height, 0, 0, 1.0, 1.0, GdkPixbuf.InterpType.NEAREST, 255
        )
        pixbuf = flat
    rowstride = pixbuf.get_rowstride()
    pixels = pixbuf.get_pixels()
    row_bytes = width * 3
    if rowstride != row_bytes:
        pixels = b"".join(
            pixels[row * rowstride:row * rowstride + row_bytes] for row in range(height)
        )
    out = bytearray(width * height * 4)
    if (byteorder or sys.byteorder) == "little":
        out[0::4] = pixels[2::3]
        out[1::4] = pixels[1::3]
        out[2::4] = pixels[0::3]
    else:
        out[1::4] = pixels[0::3]
        out[2::4] = pixels[1::3]
        out[3::4] = pixels[2::3]
    return cairo.ImageSurface.create_for_data(out, cairo.FORMAT_RGB24, width, height, width * 4)


class CartridgeFrame:
    """One parsed frame SVG, reusable across every ROM of a console."""

    def __init__(self, path):
        if Rsvg is None:
            raise CartridgeFrameError("librsvg typelib (gir1.2-rsvg-2.0) is not installed")
        self.path = Path(path)
        data = self.path.read_bytes()

        _register_namespaces()
        # frames are SVG assets shipped with the app, not user input
        root = ET.fromstring(data)  # nosec B314
        parent, clip = _find_clip_element(root)
        if clip is None:
            raise CartridgeFrameError(
                f"{self.path.name} has no object named '{CLIP_MARKER}'"
            )
        self.clip_id = clip.get("id")
        if not self.clip_id:
            raise CartridgeFrameError(f"{self.path.name}: '{CLIP_MARKER}' object has no id")

        # Two handles off the same source: the original (used only to measure
        # and stencil the label object) and a copy with the marker removed,
        # which is the cartridge art that gets painted over the cover.
        self._full = _handle_from_bytes(data)
        parent.remove(clip)
        silhouette_parent, silhouette = _find_marker(root, SILHOUETTE_MARKER)
        self.silhouette_id = None
        if silhouette is not None:
            self.silhouette_id = silhouette.get("id")
            if not self.silhouette_id:
                raise CartridgeFrameError(
                    f"{self.path.name}: '{SILHOUETTE_MARKER}' object has no id"
                )
            silhouette_parent.remove(silhouette)
        self._frame = _handle_from_bytes(ET.tostring(root, encoding="utf-8"))

        # librsvg handles are not thread-safe: rendering the same handle from
        # two grid worker threads aborts the process with a Rust BorrowMutError
        # panic, so every use of them is serialised here. Since issue 902 the
        # handles are only used to rasterize the frame and the label stencil
        # once per size; the per-ROM composition reads those surfaces.
        # Reentrant: render() holds it around _shadow(), which goes back to
        # _rasterized() when another thread has just cached a different size,
        # and a plain Lock deadlocked every decode worker there.
        self._lock = threading.RLock()
        # Label geometry, stencil and the rasterized frame per output size,
        # computed once instead of once per ROM (they only depend on the
        # frame and the size); the baked shadow likewise.
        self._label_cache = {}
        self._shadow_cache = {}
        self._silhouette_cache = {}

        ok, width, height = self._full.get_intrinsic_size_in_pixels()
        if not ok or width <= 0 or height <= 0:
            raise CartridgeFrameError(f"{self.path.name} has no intrinsic size")
        self.width = width
        self.height = height

    @property
    def aspect(self) -> float:
        """width / height of the cartridge silhouette."""
        return self.width / self.height

    def size_for_width(self, width: int) -> tuple[int, int]:
        return int(width), max(1, int(round(width * self.height / self.width)))

    def composite_size(self, width: int, scale=1) -> tuple[int, int]:
        """The pixel size :meth:`render` produces: the cartridge plus the shadow margin."""
        out_w, out_h = self.size_for_width(int(round(width * scale)))
        pad = shadow_pad(scale)
        return out_w + 2 * pad, out_h + 2 * pad

    def _label_bbox(self, out_w, out_h):
        """Label box in output pixels.

        Measured against the *intrinsic* viewport and scaled here: librsvg
        reports this geometry in user units regardless of the viewport passed
        in, so doing the scaling ourselves keeps it correct at any size.
        """
        ok, ink, _logical = self._full.get_geometry_for_layer(
            f"#{self.clip_id}", self._viewport(self.width, self.height)
        )
        if not ok:
            raise CartridgeFrameError(f"{self.path.name}: cannot measure '#{self.clip_id}'")
        sx = out_w / self.width
        sy = out_h / self.height
        return ink.x * sx, ink.y * sy, ink.width * sx, ink.height * sy

    @staticmethod
    def _viewport(width, height):
        viewport = Rsvg.Rectangle()
        viewport.x = 0
        viewport.y = 0
        viewport.width = width
        viewport.height = height
        return viewport

    def _rasterized(self, out_w, out_h):
        """Label box, label stencil and the frame itself, as surfaces.

        Rendered through librsvg once per size and kept; the per-ROM render
        only composites them. Only the latest size is kept: a grid shows one
        size at a time, and holding a full-size surface per size ever
        rendered would be a leak on every zoom step.
        """
        cached = self._label_cache.get((out_w, out_h))
        if cached is not None:
            return cached
        with self._lock:
            cached = self._label_cache.get((out_w, out_h))
            if cached is not None:
                return cached
            mask = cairo.ImageSurface(cairo.FORMAT_ARGB32, out_w, out_h)
            cr = cairo.Context(mask)
            self._full.render_layer(cr, f"#{self.clip_id}", self._viewport(out_w, out_h))
            mask.flush()
            frame = cairo.ImageSurface(cairo.FORMAT_ARGB32, out_w, out_h)
            cr = cairo.Context(frame)
            self._frame.render_document(cr, self._viewport(out_w, out_h))
            frame.flush()
            entry = (self._label_bbox(out_w, out_h), mask, frame)
            self._label_cache = {(out_w, out_h): entry}
            return entry

    def _silhouette(self, out_w, out_h):
        """The see-through shell's solid outline at this size, or None.

        None for every frame without a ``shell-silhouette`` marker: their own
        alpha is the outline. Rendered once per size, the latest kept, like
        :meth:`_rasterized`.
        """
        if self.silhouette_id is None:
            return None
        cached = self._silhouette_cache.get((out_w, out_h))
        if cached is not None:
            return cached
        with self._lock:
            cached = self._silhouette_cache.get((out_w, out_h))
            if cached is not None:
                return cached
            surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, out_w, out_h)
            cr = cairo.Context(surface)
            self._full.render_layer(cr, f"#{self.silhouette_id}", self._viewport(out_w, out_h))
            surface.flush()
            self._silhouette_cache = {(out_w, out_h): surface}
            return surface

    def _shadow(self, out_w, out_h, scale):
        """The cartridge's shadow, as a surface the composite's size.

        The silhouette (the frame's alpha plus the label window) is drawn in
        black, blurred by drawing it a quarter size and back up with bilinear
        filtering -- twice, which is close enough to a gaussian for a six
        pixel radius -- and faded to SHADOW_ALPHA. Rendered once per size
        with the frame and reused for every ROM (issue 903): the CSS
        drop-shadow it replaces was a software blur of every card on every
        scroll frame under the cairo renderer.

        A see-through shell casts its shadow from its ``shell-silhouette``,
        and the shadow is then cut out under the shell (issue 1236): it is
        drawn offset below the cartridge, so seen through the plastic it
        would darken the whole body.
        """
        # Keyed on the scale too: the padding and the see-through cut-out
        # both depend on it, not only on the pixel size.
        key = (out_w, out_h, scale)
        cached = self._shadow_cache.get(key)
        if cached is not None:
            return cached
        (_bbox, mask, frame) = self._rasterized(out_w, out_h)
        outline = self._silhouette(out_w, out_h)
        pad = shadow_pad(scale)
        width, height = out_w + 2 * pad, out_h + 2 * pad
        silhouette = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
        cr = cairo.Context(silhouette)
        cr.set_source_rgb(0, 0, 0)
        cr.mask_surface(mask, pad, pad)
        cr.mask_surface(frame if outline is None else outline, pad, pad)
        silhouette.flush()
        # Down twice, up twice: each pass is a cheap box blur in cairo.
        blurred = silhouette
        for factor in (0.5, 0.5):
            blurred = _scaled_copy(blurred, factor, cairo.FILTER_GOOD)
        for _ in range(2):
            blurred = _scaled_copy(blurred, 2.0, cairo.FILTER_BILINEAR)
        shadow = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
        cr = cairo.Context(shadow)
        cr.set_source_surface(blurred, 0, 0)
        cr.get_source().set_filter(cairo.FILTER_BILINEAR)
        cr.paint_with_alpha(SHADOW_ALPHA)
        if outline is not None:
            # render() paints the shadow SHADOW_OFFSET_Y lower, so the shell
            # sits that much higher on the shadow's own surface.
            cr.set_operator(cairo.OPERATOR_DEST_OUT)
            cr.set_source_rgb(0, 0, 0)
            cr.mask_surface(outline, pad, pad - SHADOW_OFFSET_Y * scale)
        shadow.flush()
        self._shadow_cache = {key: shadow}
        return shadow

    def render(self, cover_path=None, width=200, scale=1) -> cairo.ImageSurface:
        """Compose `cover_path` into the frame and return the finished surface.

        With no cover the frame renders as a blank cartridge, which keeps a
        shelf of un-scraped ROMs looking like cartridges instead of icons.

        The cover's decode and rescale -- the expensive part -- run outside
        the frame lock, so the pool composes several cartridges at once; only
        the few cairo operations that read the shared stencil and frame
        surfaces are serialised (issue 902).
        """
        out_w, out_h = self.size_for_width(int(round(width * scale)))
        (bx, by, bw, bh), mask, frame = self._rasterized(out_w, out_h)
        cover = self._scaled_cover(cover_path, bw, bh) if cover_path else None
        with self._lock:
            shadow = self._shadow(out_w, out_h, scale)
        pad = shadow_pad(scale)

        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, out_w + 2 * pad, out_h + 2 * pad)
        cr = cairo.Context(surface)
        with self._lock:
            # The shadow first, under everything, offset downwards.
            cr.set_source_surface(shadow, 0, SHADOW_OFFSET_Y * scale)
            cr.paint()
            cr.translate(pad, pad)
            # The label shape is filled with a blank-sticker tone first: it is
            # what a cover-less cartridge shows, and it backs any anti-aliased
            # edge so the window never lets the page background through.
            cr.set_source_rgb(*BLANK_LABEL_RGB)
            cr.mask_surface(mask, 0, 0)
            if cover is not None:
                cover_surface, dx, dy = cover
                cr.set_source_surface(cover_surface, bx + dx, by + dy)
                cr.get_source().set_filter(cairo.FILTER_GOOD)
                cr.mask_surface(mask, 0, 0)
            cr.set_source_surface(frame, 0, 0)
            cr.paint()
        surface.flush()
        return surface

    @staticmethod
    def _scaled_cover(cover_path, box_w, box_h):
        """Scale the cover to *cover* the label box (crop-to-fill, centred).

        Decoded straight at the size it is drawn, rather than in full and
        then rescaled: a 512x720 cover going into a 100-pixel sticker is
        read at a tenth of the pixels (issue 902).
        """
        try:
            full_w, full_h = _image_size(cover_path)
        except (GLib.Error, OSError):
            logger.warning("cartridge: unreadable cover %s", cover_path)
            return None
        if full_w <= 0 or full_h <= 0:
            return None
        factor = max(box_w / full_w, box_h / full_h)
        dst_w = max(1, int(round(full_w * factor)))
        dst_h = max(1, int(round(full_h * factor)))
        try:
            pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(
                str(cover_path), dst_w, dst_h, False
            )
        except GLib.Error:
            logger.warning("cartridge: unreadable cover %s", cover_path)
            return None
        return _pixbuf_to_surface(pixbuf), (box_w - dst_w) / 2, (box_h - dst_h) / 2


def shadow_pad(scale=1):
    """The transparent margin around a composite, in pixels at ``scale``."""
    return int(round(SHADOW_PAD * max(1, scale)))


def _scaled_copy(surface, factor, filter_mode):
    """``surface`` drawn at ``factor`` of its size, with cairo's ``filter_mode``."""
    width = max(1, int(round(surface.get_width() * factor)))
    height = max(1, int(round(surface.get_height() * factor)))
    copy = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    cr = cairo.Context(copy)
    cr.scale(width / surface.get_width(), height / surface.get_height())
    cr.set_source_surface(surface, 0, 0)
    cr.get_source().set_filter(filter_mode)
    cr.paint()
    copy.flush()
    return copy


def _image_size(path):
    """The pixel size of an image file, from its header alone."""
    fmt, width, height = GdkPixbuf.Pixbuf.get_file_info(str(path))
    if fmt is None:
        raise GLib.Error("not an image")
    return width, height


# ---------------------------------------------------------------------------
# Frame lookup + on-disk cache
# ---------------------------------------------------------------------------

_FRAMES = {}
_FRAMES_LOCK = threading.Lock()


def load_frame(frame_path) -> CartridgeFrame | None:
    """Parse a frame once and keep it; returns None when it cannot be used.

    Grid cards are filled from several worker threads, so the parse is done
    under a lock: one frame, one set of Rsvg handles, shared by every card.
    """
    path = Path(frame_path)
    try:
        key = (str(path), path.stat().st_mtime_ns)
    except OSError:
        return None
    with _FRAMES_LOCK:
        cached = _FRAMES.get(str(path))
        if cached is not None and cached[0] == key:
            return cached[1]
        try:
            frame = CartridgeFrame(path)
        except (CartridgeFrameError, GLib.Error, ET.ParseError) as exc:
            logger.warning("cartridge: unusable frame %s: %s", path, exc)
            _FRAMES[str(path)] = (key, None)
            return None
        _FRAMES[str(path)] = (key, frame)
        return frame


def _cache_key(cover_path, frame_path, width, scale) -> str:
    parts = [str(FRAME_CACHE_VERSION), str(width), str(scale)]
    for path in (frame_path, cover_path):
        if path is None:
            parts.append("-")
            continue
        stat = Path(path).stat()
        parts.append(f"{path}:{stat.st_mtime_ns}:{stat.st_size}")
    # Cache-file naming only: a fast digest of paths/mtimes, never a security check.
    digest = hashlib.sha1("|".join(parts).encode("utf-8"), usedforsecurity=False)
    return digest.hexdigest()[:12]


#: What a composite's name carries after the ROM name: the 12-hex cache key
#: and the extension. Matching the ROM name as a bare prefix was enough for a
#: ROM called "Dr" to match -- and delete -- "Dr. Mario.<key>.png"
#: (issue #234). Self-healing, since the composite is re-rendered, but it made
#: one ROM's rename quietly re-render another's art.
_CACHE_SUFFIX_RE = re.compile(r"^\.[0-9a-f]{12}\.png$")


def _is_composite_of(entry: Path, stem: str):
    """Whether ``entry`` is a cached composite for exactly ``stem``."""
    name = entry.name
    if not name.startswith(stem):
        return False
    return bool(_CACHE_SUFFIX_RE.match(name[len(stem):]))


def _move_into_place(tmp: Path, target: Path):
    # On Windows, replacing a file that another thread is replacing at the same
    # moment fails with "Access is denied" (WinError 5) instead of one of them
    # winning, as rename(2) does. The two composites are the same bytes, so a
    # target that exists after the failure is the one to use.
    try:
        tmp.replace(target)
    except OSError:
        if not target.exists():
            raise
        try:
            tmp.unlink()
        except OSError:
            pass


def drop_cached(console, rom_name, cache_dir=None):
    """Delete a ROM's composites, for when the ROM is renamed or removed.

    Not needed for correctness -- the cache key covers content changes -- but a
    deleted or renamed ROM would otherwise leave its composite behind forever.
    """
    directory = Path(cache_dir or DEFAULT_CACHE_DIR) / console
    if not directory.is_dir():
        return 0
    dropped = 0
    for entry in directory.iterdir():
        if not _is_composite_of(entry, rom_name):
            continue
        try:
            entry.unlink()
            dropped += 1
        except OSError:
            continue
    return dropped


def render_cartridge(
    cover_path,
    frame_path,
    console,
    rom_name,
    width=200,
    scale=1,
    cache_dir=DEFAULT_CACHE_DIR,
) -> Path | None:
    """Return the path of the composite for a ROM, rendering it if needed.

    The cache is keyed on the cover and frame mtime/size plus the output size
    and `FRAME_CACHE_VERSION`, so a replaced cover or new art invalidates
    itself with no explicit hook. Returns None when the frame is unusable.
    """
    frame = load_frame(frame_path)
    if frame is None:
        return None

    try:
        key = _cache_key(cover_path, frame_path, width, scale)
    except OSError:
        return None

    stem = rom_name if cover_path else "_blank"
    directory = Path(cache_dir) / console
    target = directory / f"{stem}.{key}.png"
    if target.exists():
        return target
    # One PNG write per composite, the one that lands in the disk cache; the
    # in-memory encode the label used to go through is gone (issue 902), and
    # so is the sweep of the directory after every write that threw the
    # other zoom levels' composites away -- the key carries the width and
    # the scale, so each size keeps its own file and a zoom round-trip
    # renders nothing twice. housekeeping prunes the cache by age and size.

    try:
        surface = frame.render(cover_path, width=width, scale=scale)
        directory.mkdir(parents=True, exist_ok=True)
        # Cards render in parallel and two of them can target the same file
        # (every cover-less ROM shares the blank composite), so the temporary
        # name is per-thread: a shared one gets renamed away under the others.
        tmp = target.with_name(f"{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        surface.write_to_png(str(tmp))
        _move_into_place(tmp, target)
    except Exception as exc:
        # Deliberately broad. This runs on the cover-fetch worker thread, and
        # the caller treats None as "no cartridge, fall back to the plain
        # cover". An escaping exception kills that callback instead, so the
        # card is left showing its placeholder -- no cartridge *and* no cover.
        # That is how a missing gi-cairo bridge (KeyError: could not find
        # foreign type Context) emptied the whole grid rather than degrading it.
        logger.warning(
            "cartridge: render failed for %s/%s: %s: %s",
            console, rom_name, type(exc).__name__, exc,
        )
        return None
    return target


def render_game_cartridge(label_path, console, rom_name, color=None, width=200, scale=1):
    """One game's cartridge, as the shelf draws it: the path of the composite, or None.

    The console's shell in ``color``, or its base shell when that color has
    no file; ``label_path`` None draws the blank shell (issue 457: a cover is
    never cropped into the sticker). None when the console has no usable
    shell or the render fails: the caller shows the cover instead.
    """
    frame = cartridge_frame(console, color=color) or cartridge_frame(console)
    if frame is None:
        return None
    return render_cartridge(label_path, frame, console, rom_name, width=width, scale=scale)


def details_shows_cartridge(view_mode, console):
    """Whether Game details opened from ``view_mode`` shows the cartridge (issue 1275).

    The rule of the shelf: in the cartridge view, a console with a shell
    drawn shows the cartridge; the cover and table views, and a console
    with no shell, show the cover.
    """
    return renders_cartridge(view_mode) and has_frame(console)
