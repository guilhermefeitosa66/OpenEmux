"""A theme's background images: taken in, and prepared for the screen (issue 1012).

A picture the person picks (or one inside an imported theme file) is never
used where it is. ``import_image`` checks it -- a known picture signature,
a size on disk and in pixels that a background can sensibly have -- decodes
it, scales it down to at most :data:`MAX_SIDE` pixels on its long side and
writes it as a PNG into the theme's own folder. A file that fails any of
that raises :class:`ThemeImageError`, and nothing is written.

What the window paints is not that file but a *processed* copy: flattened
onto the area's own color, blurred, then dimmed into that color, so text over
it stays readable. Rendering it is the slow part, so it happens once per
change, on a worker thread (``render``), into a cache file whose name is a
hash of everything that went into it (``processed_path``). The average color
of the result feeds the editor's contrast check.

A ready-made theme also ships the SVG its PNG was drawn from, laid out to
adapt to any shape (``tools/theme_backgrounds.py``). The window draws that
one live (``core/theme_scene``, ``ui/scene_background``); here it can be
processed *at a given pixel size* (``render(..., size=(w, h), fallback=png)``,
rasterised by GdkPixbuf's SVG loader, librsvg), which is how the contrast
check looks at the picture at every window shape. :func:`render_size` steps
a size, so a caller rendering per size makes a handful, not one per pixel.

Widget-free, like ``cover_cache``: GdkPixbuf only, so it runs off the main
thread and in the host test run.
"""

import hashlib
import logging
import math
import os
import re
import tempfile
from pathlib import Path

import gi

gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, GLib

from openemux.core.cartridge_colors import hex_to_rgb, parse_hex

logger = logging.getLogger(__name__)

#: The largest picture file taken in (bytes on disk).
MAX_FILE_BYTES = 40 * 1024 * 1024
#: The largest picture taken in, in pixels on either side, checked from the
#: file's header before anything is decoded.
MAX_PIXELS_SIDE = 8192
#: The long side of the stored copy (the shared format's 2048 px): wider
#: only costs memory.
MAX_SIDE = 2048
#: Processed backgrounds kept in the cache; older ones are removed.
CACHE_KEEP = 24
#: An SVG background is rendered at the area's size rounded up to this many
#: pixels on each side, and painted stretched to fit: a step changes the
#: picture's shape by a few percent at most, which nobody sees, and dragging a
#: window's edge across a whole screen renders a few dozen sizes, not
#: thousands.
SIZE_STEP = 128
#: The most pixels an SVG background is rendered at (a 5120x2880 screen at
#: scale 1, or 5K at 2x scaled down a little): each copy in the pipeline is
#: four bytes a pixel.
MAX_RENDER_PIXELS = 16_000_000

#: File signatures of the formats a theme may carry.
_SIGNATURES = (
    ("png", lambda head: head.startswith(b"\x89PNG\r\n\x1a\n")),
    ("jpeg", lambda head: head.startswith(b"\xff\xd8\xff")),
    ("webp", lambda head: head[:4] == b"RIFF" and head[8:12] == b"WEBP"),
)


class ThemeImageError(ValueError):
    """A picture that cannot become a theme background."""


def sniff(path):
    """``png``, ``jpeg`` or ``webp`` from the file's first bytes, else None."""
    try:
        with open(path, "rb") as handle:
            head = handle.read(16)
    except OSError:
        return None
    for name, test in _SIGNATURES:
        if test(head):
            return name
    return None


def _check(path):
    path = Path(path)
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise ThemeImageError(f"unreadable: {exc}") from exc
    if not path.is_file():
        raise ThemeImageError("not a file")
    if size > MAX_FILE_BYTES:
        raise ThemeImageError(f"too large: {size} bytes")
    if sniff(path) is None:
        raise ThemeImageError("not a PNG, JPEG or WebP picture")
    info = GdkPixbuf.Pixbuf.get_file_info(str(path))
    if info is None or info[0] is None:
        raise ThemeImageError("no loader for this picture")
    _format, width, height = info
    if width <= 0 or height <= 0 or max(width, height) > MAX_PIXELS_SIDE:
        raise ThemeImageError(f"bad size {width}x{height}")
    return width, height


def import_image(source, destination, max_side=None):
    """Check ``source`` and write it to ``destination`` as a PNG.

    ``max_side`` is the stored copy's long side at most: by default a
    theme's :data:`MAX_SIDE`, more for a picture that never leaves the
    machine (a wallpaper, issue 1235).

    Raises :class:`ThemeImageError` (nothing written) when it is not a
    picture a theme can use.
    """
    width, height = _check(source)
    max_side = MAX_SIDE if max_side is None else max_side
    destination = Path(destination)
    temp = destination.with_name(f".{destination.name}.tmp")
    try:
        if max(width, height) > max_side:
            pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(source), max_side, max_side, True)
        else:
            pixbuf = GdkPixbuf.Pixbuf.new_from_file(str(source))
        pixbuf = pixbuf.apply_embedded_orientation() or pixbuf
        pixbuf.savev(str(temp), "png", [], [])
        os.replace(temp, destination)
    except GLib.Error as exc:
        temp.unlink(missing_ok=True)
        raise ThemeImageError(f"cannot decode: {exc.message}") from exc
    except OSError:
        temp.unlink(missing_ok=True)
        raise
    return destination


def image_size(path):
    """(width, height) of a stored image, or None."""
    info = GdkPixbuf.Pixbuf.get_file_info(str(path))
    if info is None or info[0] is None:
        return None
    return info[1], info[2]


def _solid(color, width, height):
    r, g, b = hex_to_rgb(color)
    pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, width, height)
    pixbuf.fill((r << 24) | (g << 16) | (b << 8) | 0xFF)
    return pixbuf


def _blur(pixbuf, radius):
    """A soft blur: down to a fraction of the size and back up, twice.

    Not a true Gaussian, but smooth at background scale and a fraction of
    the cost, with no dependency beyond GdkPixbuf.
    """
    width, height = pixbuf.get_width(), pixbuf.get_height()
    for factor in (1 + radius / 2, 1 + radius / 4):
        small = pixbuf.scale_simple(
            max(1, int(width / factor)), max(1, int(height / factor)),
            GdkPixbuf.InterpType.BILINEAR,
        )
        pixbuf = small.scale_simple(width, height, GdkPixbuf.InterpType.BILINEAR)
    return pixbuf


def render_size(width, height, scale=1):
    """The pixel size to render an SVG background at for an area of this size.

    ``width`` x ``height`` logical pixels at ``scale``, each side rounded up
    to :data:`SIZE_STEP` and kept under :data:`MAX_RENDER_PIXELS`. None for an
    area with no size yet.
    """
    width, height = width * scale, height * scale
    if width < 1 or height < 1:
        return None
    width = math.ceil(width / SIZE_STEP) * SIZE_STEP
    height = math.ceil(height / SIZE_STEP) * SIZE_STEP
    if width * height > MAX_RENDER_PIXELS:
        shrink = math.sqrt(MAX_RENDER_PIXELS / (width * height))
        width, height = int(width * shrink), int(height * shrink)
    return width, height


_ROOT = re.compile(rb"<svg\b[^>]*>", re.DOTALL)
_SIZE_ATTRIBUTES = re.compile(rb'\s(?:width|height|preserveAspectRatio)\s*=\s*("[^"]*"|\'[^\']*\')')


def sized_svg(data, width, height):
    """The SVG ``data`` (bytes) with its root set to ``width`` x ``height``.

    The ready-made scenes have no ``viewBox`` on their root: their pieces are
    laid out in percentages and anchored to the edges, so writing the size in
    is all it takes to lay them out for it. An SVG with a ``viewBox`` (drawn
    for one shape) is scaled to cover the size instead, cropped as CSS's
    ``cover`` would, but sharp. Raises ValueError when there is no root.
    """
    match = _ROOT.search(data)
    if match is None:
        raise ValueError("no <svg> element")
    tag = _SIZE_ATTRIBUTES.sub(b"", match.group(0))
    extra = f' width="{int(width)}" height="{int(height)}"'
    if b"viewBox" in tag:
        extra += ' preserveAspectRatio="xMidYMid slice"'
    tag = tag[:4] + extra.encode() + tag[4:]
    return data[:match.start()] + tag + data[match.end():]


def rasterise_svg(path, width, height):
    """``path`` rendered at ``width`` x ``height`` as a pixbuf.

    Raises GLib.Error (no SVG loader, a broken file), OSError or ValueError.
    """
    data = sized_svg(Path(path).read_bytes(), width, height)
    loader = GdkPixbuf.PixbufLoader.new_with_type("svg")
    try:
        loader.set_size(int(width), int(height))
        loader.write(data)
    finally:
        loader.close()
    pixbuf = loader.get_pixbuf()
    if pixbuf is None:  # pragma: no cover - close() raises first for a bad file
        raise ValueError("the SVG loader gave no picture")
    return pixbuf


def _load(source, size, fallback):
    if size is None:
        return GdkPixbuf.Pixbuf.new_from_file(str(source))
    try:
        return rasterise_svg(source, *size)
    except (GLib.Error, OSError, ValueError) as exc:
        if fallback is None:
            raise GLib.Error(str(exc)) from exc
        logger.warning("Could not draw %s, using %s: %s", source, fallback, exc)
        return GdkPixbuf.Pixbuf.new_from_file(str(fallback))


def processed_path(source, dim, blur, surface, cache_dir, size=None):
    """Where the processed copy of ``source`` with these settings lives.

    The name hashes the source's identity (path, size, change time) and the
    settings, so a changed picture or setting is a new file, never a stale
    one. ``size`` is the pixel size an SVG is rendered at.
    """
    source = Path(source)
    try:
        stat = source.stat()
        identity = f"{source.resolve()}|{stat.st_size}|{stat.st_mtime_ns}"
    except OSError:
        identity = str(source)
    key = f"{identity}|{int(dim)}|{int(blur)}|{parse_hex(surface) or surface}"
    if size is not None:
        key += f"|{int(size[0])}x{int(size[1])}"
    digest = hashlib.sha1(key.encode("utf-8", "surrogateescape"), usedforsecurity=False).hexdigest()[:20]
    return Path(cache_dir) / f"{digest}.png"


def render(source, dim, blur, surface, cache_dir, protect=(), size=None, fallback=None):
    """Make (or reuse) the processed copy; returns its path, or None on failure.

    ``protect`` are cache files the pruning that follows must keep (the
    backgrounds on screen). Each render writes its own temporary file, so two
    renders of the same picture never trip over each other.

    With ``size`` (width, height), ``source`` is an SVG rendered at that
    size; when it cannot be, the picture ``fallback`` is used in its place.
    """
    target = processed_path(source, dim, blur, surface, cache_dir, size)
    if target.is_file():
        return target
    surface = parse_hex(surface) or "#000000"
    try:
        image = _load(source, size, fallback)
        width, height = image.get_width(), image.get_height()
        # Flattened onto the area's color: a transparent picture shows the
        # theme's surface through it, as it would on screen.
        flat = _solid(surface, width, height)
        image.composite(flat, 0, 0, width, height, 0, 0, 1, 1,
                        GdkPixbuf.InterpType.NEAREST, 255)
        if blur > 0:
            flat = _blur(flat, blur)
        if dim > 0:
            veil = _solid(surface, width, height)
            veil.composite(flat, 0, 0, width, height, 0, 0, 1, 1,
                           GdkPixbuf.InterpType.NEAREST, int(round(255 * dim / 100)))
        target.parent.mkdir(parents=True, exist_ok=True)
        handle, temp = tempfile.mkstemp(prefix=f".{target.stem}.", suffix=".tmp",
                                        dir=target.parent)
        os.close(handle)
        try:
            flat.savev(temp, "png", [], [])
            os.replace(temp, target)
        finally:
            Path(temp).unlink(missing_ok=True)
    except (GLib.Error, OSError) as exc:
        logger.warning("Could not prepare background %s: %s", source, exc)
        return None
    _prune(target.parent, keep={target, *map(Path, protect)})
    return target


def _prune(cache_dir, keep):
    """Remove the oldest processed files beyond :data:`CACHE_KEEP`, never ``keep``."""
    keep = set(keep or ())
    try:
        files = sorted(
            (entry for entry in Path(cache_dir).glob("*.png") if entry not in keep),
            key=lambda entry: entry.stat().st_mtime,
            reverse=True,
        )
    except OSError:
        return
    for old in files[CACHE_KEEP - 1:]:
        old.unlink(missing_ok=True)


def average_color(path):
    """The mean color of a picture, as ``#rrggbb``; None if it cannot be read."""
    try:
        pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), 16, 16, False)
    except GLib.Error:
        return None
    pixels = pixbuf.get_pixels()
    channels = pixbuf.get_n_channels()
    stride = pixbuf.get_rowstride()
    totals = [0, 0, 0]
    count = 0
    for y in range(pixbuf.get_height()):
        row = y * stride
        for x in range(pixbuf.get_width()):
            offset = row + x * channels
            for index in range(3):
                totals[index] += pixels[offset + index]
            count += 1
    return "#" + "".join(f"{round(total / count):02x}" for total in totals)
