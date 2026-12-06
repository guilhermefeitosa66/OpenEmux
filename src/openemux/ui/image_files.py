"""Show an image file in a ``Gtk.Picture`` (issue 1098).

``Gtk.Picture.set_filename()`` and ``Gtk.Picture.new_for_filename()`` stopped
decoding WebP on GTK 4.24: anything outside GTK's own PNG, JPEG and TIFF
loaders (WebP, GIF, a file with no extension) goes to the SVG loader and
comes back as an empty picture, with nothing logged. The artwork mirror
serves WebP, so covers went blank.

So the UI never hands GTK a file name to show: it decodes the file here and
gives the picture the texture. ``Gdk.Texture.new_from_filename`` comes
first -- it reads the built-in formats natively and the rest through
gdk-pixbuf -- and a plain GdkPixbuf decode is the fallback, for a GTK that
would not reach the pixbuf loaders. It stays out of the grid's cover cache:
these are not covers, and full-size images there would push the grid's out.
"""

import logging
from pathlib import Path

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk

logger = logging.getLogger(__name__)


def load_texture(path):
    """The image at ``path`` as a ``Gdk.Texture``; ``None`` when there is none.

    No path, a missing file or one no decoder can read all give ``None``;
    a file that exists and still cannot be read is logged.
    """
    if not path or not Path(path).is_file():
        return None
    try:
        return Gdk.Texture.new_from_filename(str(path))
    except GLib.Error as exc:
        first = exc
    try:
        pixbuf = GdkPixbuf.Pixbuf.new_from_file(str(path))
    except GLib.Error as exc:
        logger.warning("image: not decoded: path=%s texture=%s pixbuf=%s", path, first, exc)
        return None
    return Gdk.Texture.new_for_pixbuf(pixbuf)


def set_picture_file(picture, path):
    """Show the image at ``path`` in ``picture``; nothing for no path or a bad file.

    Returns whether an image is now shown.
    """
    texture = load_texture(path)
    picture.set_paintable(texture)
    return texture is not None


def picture_for_file(path):
    """A new ``Gtk.Picture`` showing the image at ``path`` (empty if it cannot be read)."""
    picture = Gtk.Picture()
    set_picture_file(picture, path)
    return picture
