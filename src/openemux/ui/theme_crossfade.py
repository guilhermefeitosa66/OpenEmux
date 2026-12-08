"""A theme change that fades from the old look to the new one.

A theme swaps the whole stylesheet in one frame, which GTK's CSS transitions
(made for a widget's states) cannot animate. So the window is captured as it
looks, that still is laid over it, the theme changes underneath, and the
still fades out (:data:`FADE_MS`). It holds, fully opaque, while the new
theme's background picture is still being drawn (up to :data:`MAX_WAIT_MS`),
so the fade lands on the picture rather than on its plain color with the
picture popping in after.

The overlay paints the window's background color behind its child
(``.theme-fade-host`` in ``style.css``). It changes nothing on screen, but
it puts that color into the captured still: the built-in themes leave the
library area and the header bar see-through, showing the window's own
background, which is drawn under the overlay and so is not captured. A
still with holes there let the new theme show through on the first frame
instead of fading (issue 1234).

Dialogs (Settings, where the theme cards are) sit above the window's
content and change at once; the library fades behind them. With the
desktop's animations off, or a window that is not on screen, the theme just
changes.
"""

import time

import gi

gi.require_version("Adw", "1")
gi.require_version("Graphene", "1.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Adw, GLib, Graphene, Gtk

from openemux.ui import theming

#: How long the old look takes to fade out.
FADE_MS = 280
#: The longest the old look holds while the new background is drawn.
MAX_WAIT_MS = 500
#: How often that wait checks.
POLL_MS = 16
#: Frames drawn under the still before it starts to fade (the first is the slow one).
FRAMES_BEFORE_FADE = 2


def animations_enabled(widget):
    return widget.get_settings().get_property("gtk-enable-animations")


class ThemeCrossfade:
    """Owns the overlay the old look is laid on (the window's content)."""

    def __init__(self, overlay, background_ready=lambda: True):
        self.overlay = overlay
        overlay.add_css_class("theme-fade-host")
        #: Whether the new theme's background is drawn (the live scene).
        self.background_ready = background_ready
        self.still = None
        self._animation = None
        self._wait_source = None
        self._tick = None

    def run(self, change):
        """Call ``change()`` (which applies a theme), fading over it if it can."""
        image = self._capture()
        if image is None:
            self._finish()
            change()
            return
        # Captured with any fade still running in it, so a quick second
        # change goes on from what was on screen.
        self._finish()
        self.still = Gtk.Picture(paintable=image, can_target=False, can_focus=False,
                                 content_fit=Gtk.ContentFit.FILL)
        self.still.add_css_class("theme-crossfade")
        self.overlay.add_overlay(self.still)
        change()
        self._since = time.monotonic()
        self._wait_source = GLib.timeout_add(POLL_MS, self._wait)

    def _capture(self):
        overlay = self.overlay
        if not overlay.get_mapped() or overlay.get_width() < 1 or overlay.get_height() < 1:
            return None
        if not animations_enabled(overlay):
            return None
        width, height = overlay.get_width(), overlay.get_height()
        image = Gtk.WidgetPaintable.new(overlay).get_current_image()
        # Flattened to one texture: the paintable replays the old window's
        # whole drawing every frame, which a software renderer cannot do
        # twice per frame at a fade's pace.
        # At the screen's own scale, so it is as sharp as the window it covers.
        native = overlay.get_native()
        scale = native.get_surface().get_scale() if hasattr(native.get_surface(), "get_scale") \
            else overlay.get_scale_factor()  # pragma: no cover - GTK older than 4.12
        snapshot = Gtk.Snapshot()
        snapshot.scale(scale, scale)
        image.snapshot(snapshot, width, height)
        node = snapshot.to_node()
        renderer = native.get_renderer()
        if node is None or renderer is None:
            return image
        return renderer.render_texture(
            node, Graphene.Rect().init(0, 0, width * scale, height * scale))

    def _ready(self):
        return not theming.rendering() and self.background_ready()

    def _wait(self):
        # By the clock, not by ticks: a busy main loop ticks less often.
        waited = (time.monotonic() - self._since) * 1000
        if self._ready() or waited >= MAX_WAIT_MS:
            self._wait_source = None
            self._frames = 0
            self._tick = self.still.add_tick_callback(self._after_first_draw)
            return GLib.SOURCE_REMOVE
        return GLib.SOURCE_CONTINUE

    def _after_first_draw(self, _widget, _clock):
        """Start fading once the new look has been drawn under the still.

        Its first frame is the expensive one (every widget restyled, the new
        background uploaded): a fade started before it would spend most of
        its time in that frame and seem to jump.
        """
        self._frames += 1
        if self._frames < FRAMES_BEFORE_FADE:
            return GLib.SOURCE_CONTINUE
        self._tick = None
        self._fade()
        return GLib.SOURCE_REMOVE

    def _fade(self):
        still = self.still
        target = Adw.CallbackAnimationTarget.new(still.set_opacity)
        self._animation = Adw.TimedAnimation.new(still, 1.0, 0.0, FADE_MS, target)
        self._animation.set_easing(Adw.Easing.EASE_OUT_CUBIC)
        self._animation.connect("done", lambda _animation: self._finish())
        self._animation.play()

    def _finish(self):
        """Take the still away now, whatever it was doing."""
        if self._wait_source is not None:
            GLib.source_remove(self._wait_source)
            self._wait_source = None
        if self._tick is not None:
            self.still.remove_tick_callback(self._tick)
            self._tick = None
        animation, self._animation = self._animation, None
        if animation is not None:
            animation.reset()
        if self.still is not None:
            self.overlay.remove_overlay(self.still)
            self.still = None
