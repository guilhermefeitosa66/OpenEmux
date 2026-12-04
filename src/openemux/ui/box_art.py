"""The game's box in 3D, built from its cover (issue 1082).

The Summary tab of Game details shows the cover the way a box sits on a
shelf: turned a little, with its spine showing. It is drawn with GTK's own 3D
snapshot transforms (a perspective, a turn around the vertical axis), from
the cover alone: no model, no extra art. The spine is the cover's left edge,
shaded.

The cairo renderer has no 3D: there, and whenever the snapshot cannot do
it, the cover is drawn flat.
"""

import logging

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gsk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Gdk, GLib, Graphene, Gsk, Gtk

logger = logging.getLogger(__name__)

#: The box's largest front face, in logical pixels.
BOX_WIDTH, BOX_HEIGHT = 140, 196
#: How far the box is turned, in degrees, and how deep it is.
TURN_DEGREES = 24.0
SPINE_DEPTH = 16.0
#: The distance the viewer stands from the box; smaller is more dramatic.
PERSPECTIVE = 700.0
#: Room around the box for its turn and its shadow.
MARGIN = 14


def fit(width, height, max_width=BOX_WIDTH, max_height=BOX_HEIGHT):
    """The front face's size: the cover scaled to fit, keeping its shape."""
    if width <= 0 or height <= 0:
        return float(max_width), float(max_height)
    scale = min(max_width / width, max_height / height)
    return width * scale, height * scale


def renders_3d(renderer):
    """Whether a renderer draws 3D transforms: every one but cairo."""
    return renderer is not None and not isinstance(renderer, Gsk.CairoRenderer)


class BoxArt(Gtk.Widget):
    """A cover drawn as a box. ``set_cover(path)`` changes it."""

    __gtype_name__ = "OpenEmuxBoxArt"

    def __init__(self, path=None):
        super().__init__()
        self.texture = None
        self.set_size_request(BOX_WIDTH + 2 * MARGIN, BOX_HEIGHT + 2 * MARGIN)
        self.set_valign(Gtk.Align.CENTER)
        self.add_css_class("box-art")
        self.set_cover(path)

    def set_cover(self, path):
        """Draw the cover at ``path``; None (or an unreadable file) draws nothing."""
        texture = None
        if path is not None:
            try:
                texture = Gdk.Texture.new_from_filename(str(path))
            except GLib.Error as exc:
                logger.info("box art: cover not loaded: %s", exc)
        self.texture = texture
        self.queue_draw()
        return texture is not None

    def three_d(self):
        native = self.get_native()
        return renders_3d(native.get_renderer() if native is not None else None)

    def do_snapshot(self, snapshot):
        texture = self.texture
        if texture is None:
            return
        width, height = fit(texture.get_width(), texture.get_height())
        center = Graphene.Point().init(self.get_width() / 2, self.get_height() / 2)
        snapshot.save()
        snapshot.translate(center)
        if self.three_d():
            snapshot.perspective(PERSPECTIVE)
            snapshot.rotate_3d(TURN_DEGREES, Graphene.Vec3.y_axis())
            self._spine(snapshot, texture, width, height)
        front = Graphene.Rect().init(-width / 2, -height / 2, width, height)
        outline = Gsk.RoundedRect()
        outline.init_from_rect(front, 2)
        snapshot.append_outset_shadow(outline, _rgba(0, 0, 0, 0.35), 4, 8, 0, 14)
        snapshot.append_texture(texture, front)
        snapshot.restore()

    @staticmethod
    def _spine(snapshot, texture, width, height):
        """The box's side: the cover's left edge turned away and shaded."""
        snapshot.save()
        snapshot.translate(Graphene.Point().init(-width / 2, 0))
        snapshot.rotate_3d(90.0, Graphene.Vec3.y_axis())
        side = Graphene.Rect().init(0, -height / 2, SPINE_DEPTH, height)
        snapshot.push_clip(side)
        snapshot.append_texture(texture, Graphene.Rect().init(0, -height / 2, width, height))
        snapshot.append_color(_rgba(0, 0, 0, 0.45), side)
        snapshot.pop()
        snapshot.restore()


def _rgba(red, green, blue, alpha):
    color = Gdk.RGBA()
    color.red, color.green, color.blue, color.alpha = red, green, blue, alpha
    return color
