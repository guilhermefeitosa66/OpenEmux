"""A theme change fades from the old look instead of snapping."""

import unittest
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.window_harness import WindowCase

if HAVE_DISPLAY:
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gdk, Gtk

    from openemux.ui import theme_crossfade, theming
    from openemux.ui.theme_crossfade import ThemeCrossfade


@needs_display
class CrossfadeTests(WindowCase):
    def setUp(self):
        super().setUp()
        self.timeouts = []
        self.removed = []
        for name, fake in (
            ("timeout_add", lambda delay, fn: self.timeouts.append((delay, fn)) or len(self.timeouts)),
            ("source_remove", self.removed.append),
        ):
            patcher = mock.patch.object(theme_crossfade.GLib, name, fake)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.fade = self.win.theme_fade
        self.overlay = self.fade.overlay
        self.changes = []

    def change(self):
        self.changes.append(1)

    def overlays(self):
        return [child for child in self.children(self.overlay) if child is not self.overlay.get_child()]

    @staticmethod
    def children(widget):
        child, found = widget.get_first_child(), []
        while child is not None:
            found.append(child)
            child = child.get_next_sibling()
        return found

    def tick(self):
        """One wait tick; True while the wait goes on."""
        _delay, fn = self.timeouts[-1]
        return fn()

    def test_the_window_lays_the_fade_over_everything(self):
        self.assertIs(self.win.get_content(), self.overlay)
        self.assertIs(self.overlay.get_child(), self.win.toast_overlay)

    def test_a_window_not_on_screen_just_changes(self):
        self.fade.run(self.change)
        self.assertEqual(self.changes, [1])
        self.assertIsNone(self.fade.still)
        self.assertEqual(self.timeouts, [])

    def test_the_old_look_holds_while_the_background_draws_then_fades(self):
        self.show()
        self.pump_until(lambda: self.overlay.get_width() > 0)
        with mock.patch.object(theming, "rendering", return_value=True):
            self.fade.run(self.change)
            self.assertEqual(self.changes, [1])
            still = self.fade.still
            self.assertIn(still, self.overlays())
            self.assertFalse(still.get_can_target())
            self.assertEqual(self.timeouts[-1][0], theme_crossfade.POLL_MS)
            self.assertTrue(self.tick())  # still rendering: it holds
            self.assertIsNone(self.fade._animation)
        self.assertFalse(self.tick())  # drawn: it waits for the new look's first frames
        self.assertIsNotNone(self.fade._tick)
        self.assertIsNone(self.fade._animation)
        self.assertTrue(self.fade._after_first_draw(None, None))  # the slow first frame
        self.assertIsNone(self.fade._animation)
        self.assertFalse(self.fade._after_first_draw(None, None))
        self.assertIsNone(self.fade._tick)
        self.assertIsNotNone(self.fade._animation)
        self.fade._animation.skip()  # to its end
        self.assertIsNone(self.fade.still)
        self.assertEqual(self.overlays(), [])

    def test_the_wait_gives_up_after_a_while(self):
        self.show()
        self.pump_until(lambda: self.overlay.get_width() > 0)
        self.fade.background_ready = lambda: False
        clock = [100.0]
        with mock.patch.object(theme_crossfade.time, "monotonic", lambda: clock[0]):
            self.fade.run(self.change)
            clock[0] += 0.3
            self.assertTrue(self.tick())
            clock[0] += 0.25  # past the longest wait, however few ticks it took
            self.assertFalse(self.tick())
        self.assertIsNotNone(self.fade._tick)

    def test_a_second_change_during_a_fade_starts_over_from_the_screen(self):
        self.show()
        self.pump_until(lambda: self.overlay.get_width() > 0)
        self.fade.run(self.change)
        first = self.fade.still
        self.fade.run(self.change)  # still waiting: that wait is dropped
        self.assertEqual(self.removed, [1])
        self.assertIsNot(self.fade.still, first)
        self.assertNotIn(first, self.overlays())
        self.tick()
        self.fade.run(self.change)  # waiting for frames: that wait is dropped
        self.assertIsNone(self.fade._tick)
        self.tick()
        self.fade._after_first_draw(None, None)
        self.fade._after_first_draw(None, None)
        self.fade.run(self.change)  # mid-fade: that fade is dropped
        self.assertIsNone(self.fade._animation)
        self.assertEqual(len(self.overlays()), 1)
        self.assertEqual(self.changes, [1, 1, 1, 1])

    def test_the_still_is_one_texture_at_the_screens_scale(self):
        self.show()
        self.pump_until(lambda: self.overlay.get_width() > 0)
        self.pump_until(lambda: False, 0.5)  # its first frames drawn
        image = self.fade._capture()
        self.assertIsInstance(image, Gdk.Texture)
        scale = self.overlay.get_native().get_surface().get_scale()
        self.assertEqual(image.get_width(), round(self.overlay.get_width() * scale))
        # Nothing to flatten (a window with nothing drawn yet): the paintable as it is.
        with mock.patch.object(theme_crossfade.Gtk.Snapshot, "to_node", return_value=None):
            self.assertNotIsInstance(self.fade._capture(), Gdk.Texture)

    def test_the_still_is_opaque_under_the_built_in_themes(self):
        # Light and Dark leave the library area and the header bar
        # see-through; the overlay's background fills them (issue 1234).
        self.assertTrue(self.overlay.has_css_class("theme-fade-host"))
        self.addCleanup(theming.apply_theme, theming.applied_theme())
        self.show()
        self.pump_until(lambda: self.overlay.get_width() > 0)
        for theme in ("light", "dark", "system"):
            with self.subTest(theme=theme):
                theming.apply_theme(theme)
                self.pump_until(lambda: False, 0.3)  # drawn in the new theme
                image = self.fade._capture()
                downloader = Gdk.TextureDownloader.new(image)
                downloader.set_format(Gdk.MemoryFormat.R8G8B8A8)
                data, stride = downloader.download_bytes()
                data = data.get_data()
                width = image.get_width()
                alpha = [data[row * stride + 3:row * stride + width * 4:4]
                         for row in range(image.get_height())]
                self.assertEqual(min(min(row) for row in alpha), 255)

    def test_animations_off_just_changes(self):
        self.show()
        self.pump_until(lambda: self.overlay.get_width() > 0)
        with mock.patch.object(theme_crossfade, "animations_enabled", return_value=False):
            self.fade.run(self.change)
        self.assertIsNone(self.fade.still)
        self.assertEqual(self.changes, [1])

    def test_animations_enabled_reads_the_desktop_setting(self):
        settings = self.overlay.get_settings()
        self.assertEqual(theme_crossfade.animations_enabled(self.overlay),
                         settings.get_property("gtk-enable-animations"))

    def test_the_header_toggle_fades(self):
        with mock.patch.object(self.fade, "run") as run:
            self.win._on_theme_toggle_clicked(None)
        run.assert_called_once()

    def test_ready_means_the_scene_is_drawn_and_nothing_renders(self):
        fade = ThemeCrossfade(Gtk.Overlay())
        self.assertTrue(fade._ready())
        with mock.patch.object(theming, "rendering", return_value=True):
            self.assertFalse(fade._ready())
        scene = self.win.scene_background
        self.assertTrue(scene.ready())  # nothing wanted
        scene.wanted = object()
        self.assertFalse(scene.ready())
        scene.wanted = None


@needs_display
class RenderingTests(unittest.TestCase):
    def test_rendering_follows_the_renders_in_flight(self):
        self.assertFalse(theming.rendering())
        theming._rendering.add("x")
        self.addCleanup(theming._rendering.discard, "x")
        self.assertTrue(theming.rendering())


if __name__ == "__main__":
    unittest.main()
