"""A ready-made theme's picture, drawn live behind the library.

The window puts this widget under its page stack. It draws the scene
``theming.library_scene()`` names from pictures it keeps on the GPU, one
for the sky and one per layer (``core/theme_scene``), each placed for the
area's size on every frame -- so the picture follows a resize as it
happens, with nothing to wait for. A layer is rasterised again, on a worker
thread, only when the area's scale changes by more than
:data:`RESCALE_TOLERANCE` (it is stretched meanwhile) or the area shows a
part of it that was never drawn; a resize that only widens the window moves
the pictures and nothing more.

The theme's dim (and the "Background picture" strength) is a veil of the
area's color laid over the picture, as the processed copies have it. Until
the first pictures are ready, it draws nothing, and the processed PNG the
stylesheet paints under it shows.
"""

import logging
import threading

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Graphene", "1.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, GLib, Graphene, Gtk

from openemux.core import theme_scene
from openemux.ui import theming

logger = logging.getLogger(__name__)

#: How far the area's scale may drift from a layer's before it is redrawn.
RESCALE_TOLERANCE = 0.02
#: How long a size must hold before layers are redrawn for it.
REDRAW_DELAY_MS = 150


def _spawn(target):
    threading.Thread(target=target, daemon=True).start()


def _texture(pixbuf):
    """``pixbuf`` (RGBA, as the SVG loader gives it) as a texture."""
    return Gdk.MemoryTexture.new(
        pixbuf.get_width(), pixbuf.get_height(), Gdk.MemoryFormat.R8G8B8A8,
        pixbuf.read_pixel_bytes(), pixbuf.get_rowstride(),
    )


class Drawn:
    """One layer's picture: ``part`` of it (design units) at ``scale``."""

    def __init__(self, texture, part, scale):
        self.texture = texture
        self.part = part
        self.scale = scale


class SceneBackground(Gtk.Widget):
    def __init__(self):
        super().__init__(can_target=False, can_focus=False)
        self.add_css_class("scene-background")
        #: What is asked for (``theming.LibraryScene``), and the scene read from it.
        self.wanted = None
        self.scene = None
        self.sky = None
        #: Layer index -> :class:`Drawn`.
        self.layers = {}
        #: Bumped by every job, so a job overtaken by a newer one is dropped.
        self._job = 0
        self._busy = False
        self._redraw_source = None
        theming.add_listener(self._on_theme_painted)
        self._on_theme_painted()

    def do_realize(self):
        Gtk.Widget.do_realize(self)
        theming.add_listener(self._on_theme_painted)
        self._on_theme_painted()  # what changed while it was not on screen

    def do_unrealize(self):
        # A closed window's scene stops listening at once, not when it is
        # collected: until then every theme change would draw it again.
        theming.remove_listener(self._on_theme_painted)
        Gtk.Widget.do_unrealize(self)

    # -- what to draw ---------------------------------------------------------
    def _on_theme_painted(self):
        wanted = theming.library_scene()
        if wanted == self.wanted:
            return
        drawing_changed = wanted is None or self.wanted is None or wanted.drawing != self.wanted.drawing
        self.wanted = wanted
        if drawing_changed:
            self._forget()
            if wanted is not None:
                self._start(wanted.drawing, None)
        self.queue_draw()

    def _forget(self):
        self._job += 1
        self._busy = False
        self.scene, self.sky, self.layers = None, None, {}
        self._cancel_redraw()

    def _cancel_redraw(self):
        if self._redraw_source is not None:
            GLib.source_remove(self._redraw_source)
            self._redraw_source = None

    def ready(self):
        """Whether what is wanted is drawn (nothing wanted counts as drawn)."""
        return self.wanted is None or (self.sky is not None and not self._busy)

    # -- sizes ----------------------------------------------------------------
    def device_scale(self):
        """The fractional scale where GTK has one (4.12), else the integer one."""
        native = self.get_native()
        surface = native.get_surface() if native is not None else None
        if surface is not None and hasattr(surface, "get_scale"):
            return surface.get_scale()
        return self.get_scale_factor()  # pragma: no cover - GTK older than 4.12

    def stale_layers(self, width, height):
        """The indices of the layers a ``width`` x ``height`` area needs drawn again."""
        if self.scene is None or width < 1 or height < 1:
            return []
        stale = []
        for index, layer in enumerate(self.scene.layers):
            shown = theme_scene.shown_part(layer, width, height)
            if shown is None:
                continue
            drawn = self.layers.get(index)
            scale = theme_scene.placement(layer, width, height)[0]
            if (drawn is None or not theme_scene.contains(drawn.part, shown)
                    or abs(drawn.scale / scale - 1) > RESCALE_TOLERANCE):
                stale.append(index)
        return stale

    def do_measure(self, orientation, for_size):
        return 0, 0, -1, -1

    def do_size_allocate(self, width, height, baseline):
        if self.scene is None or self._busy:
            return
        self._cancel_redraw()
        if self.stale_layers(width, height):
            self._redraw_source = GLib.timeout_add(REDRAW_DELAY_MS, self._redraw)

    def _redraw(self):
        self._redraw_source = None
        if self.scene is not None and not self._busy:
            self._start(None, self.scene)
        return GLib.SOURCE_REMOVE

    # -- drawing off the main loop --------------------------------------------
    def _start(self, drawing, scene):
        """Read ``drawing`` (when there is no ``scene`` yet), then draw what is stale."""
        width, height = self.get_width(), self.get_height()
        if width < 1 or height < 1:
            width, height = 1600, 1000  # not laid out yet: the design size
        device = self.device_scale()
        stale = None if scene is None else self.stale_layers(width, height)
        self._job += 1
        self._busy = True
        job = self._job

        def work():
            result = self._draw(drawing, scene, stale, width, height, device)
            GLib.idle_add(self._landed, job, result)

        _spawn(work)

    @staticmethod
    def _draw(drawing, scene, stale, width, height, device):
        """(scene, sky pixbuf or None, {index: (pixbuf, part, scale)}): on a worker."""
        sky = None
        try:
            if scene is None:
                scene = theme_scene.measured(drawing)
                if scene is None:
                    return None
                sky = theme_scene.rasterise(theme_scene.sky_svg(scene, *theme_scene.SKY_SIZE),
                                            *theme_scene.SKY_SIZE)
                stale = range(len(scene.layers))
            layers = {}
            for index in stale:
                layer = scene.layers[index]
                part = theme_scene.wanted_part(layer, width, height)
                if part is None:
                    continue
                scale = theme_scene.placement(layer, width, height)[0]
                pixel_width, pixel_height, _ = theme_scene.pixel_size(part, scale * device)
                pixbuf = theme_scene.rasterise(
                    theme_scene.layer_svg(scene, layer, part, pixel_width, pixel_height),
                    pixel_width, pixel_height,
                )
                layers[index] = (pixbuf, part, scale)
        except GLib.Error as exc:
            logger.warning("Could not draw the theme's scene: %s", exc)
            return None
        return scene, sky, layers

    def _landed(self, job, result):
        if job != self._job:
            return GLib.SOURCE_REMOVE  # overtaken: a newer job is on its way
        self._busy = False
        if result is None:
            self._forget()
            return GLib.SOURCE_REMOVE
        scene, sky, layers = result
        self.scene = scene
        if sky is not None:
            self.sky = _texture(sky)
        for index, (pixbuf, part, scale) in layers.items():
            self.layers[index] = Drawn(_texture(pixbuf), part, scale)
        self.queue_draw()
        # The area may have changed while this was drawn.
        if self.stale_layers(self.get_width(), self.get_height()):
            self._redraw_source = GLib.timeout_add(REDRAW_DELAY_MS, self._redraw)
        return GLib.SOURCE_REMOVE

    # -- every frame ----------------------------------------------------------
    def do_snapshot(self, snapshot):
        width, height = self.get_width(), self.get_height()
        if self.wanted is None or self.sky is None or width < 1 or height < 1:
            return
        snapshot.append_texture(self.sky, Graphene.Rect().init(0, 0, width, height))
        for index, layer in enumerate(self.scene.layers):
            drawn = self.layers.get(index)
            if drawn is None:
                continue
            scale, x, y = theme_scene.placement(layer, width, height)
            part = drawn.part
            snapshot.append_texture(drawn.texture, Graphene.Rect().init(
                x + part[0] * scale, y + part[1] * scale, part[2] * scale, part[3] * scale))
        if self.wanted.dim > 0:
            veil = Gdk.RGBA()
            if not veil.parse(self.wanted.surface):
                veil.parse("#000000")
            veil.alpha = self.wanted.dim / 100
            snapshot.append_color(veil, Graphene.Rect().init(0, 0, width, height))
