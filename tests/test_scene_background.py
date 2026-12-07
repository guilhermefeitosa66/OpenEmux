"""The live scene behind the library: placed every frame, redrawn only when it must be."""

import unittest
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.test_theme_layout_ui import _reset
from tests.window_harness import WindowCase

if HAVE_DISPLAY:
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import GLib, Gsk, Gtk

    from openemux.core import ready_themes, theme_scene
    from openemux.ui import scene_background, theming
    from openemux.ui.scene_background import SceneBackground


def _now(target):
    target()


def node_types(node):
    """Every render node type under ``node``, depth first."""
    found = [node.get_node_type()]
    if isinstance(node, Gsk.ContainerNode):
        for index in range(node.get_n_children()):
            found.extend(node_types(node.get_child(index)))
    return found


@needs_display
class SceneBackgroundTests(unittest.TestCase):
    def setUp(self):
        _reset()
        self.addCleanup(_reset)
        self.addCleanup(theming._listeners.clear)
        for target, patch in ((theming, "_spawn"), (scene_background, "_spawn")):
            patcher = mock.patch.object(target, patch, _now)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.idle = []
        self.timeouts = []
        self.removed = []
        for name, fake in (
            ("idle_add", lambda fn, *args: self.idle.append((fn, args))),
            ("timeout_add", lambda delay, fn: self.timeouts.append((delay, fn)) or len(self.timeouts)),
            ("source_remove", self.removed.append),
        ):
            patcher = mock.patch.object(scene_background.GLib, name, fake)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.kitty = ready_themes.get("kitty")
        theming._listeners.clear()
        self.widget = SceneBackground()

    def run_idle(self):
        while self.idle:
            fn, args = self.idle.pop(0)
            fn(*args)

    def run_timeouts(self):
        while self.timeouts:
            _delay, fn = self.timeouts.pop(0)
            fn()

    def sized(self, width, height):
        self.widget.get_width = lambda: width
        self.widget.get_height = lambda: height

    def paint_kitty(self, **changes):
        theming.paint(self.kitty.base, {**self.kitty.values, **changes}, self.kitty.folder)

    def drawn_nodes(self):
        snapshot = Gtk.Snapshot()
        self.widget.do_snapshot(snapshot)
        node = snapshot.to_node()
        return [] if node is None else node_types(node)

    def test_nothing_to_draw_under_a_built_in_theme(self):
        self.assertIsNone(self.widget.wanted)
        self.sized(800, 500)
        self.assertEqual(self.drawn_nodes(), [])
        self.assertEqual(self.widget.measure(Gtk.Orientation.HORIZONTAL, -1)[:2], (0, 0))
        self.assertFalse(self.widget.get_can_target())

    def test_a_ready_made_theme_is_read_and_drawn_off_the_main_loop(self):
        self.paint_kitty()
        self.assertIsNone(self.widget.sky)  # until it lands: the CSS picture shows
        self.run_idle()
        self.assertEqual(len(self.widget.scene.layers), 4)
        self.assertIsNotNone(self.widget.sky)
        self.assertEqual(sorted(self.widget.layers), [0, 1, 2, 3])
        self.sized(1600, 1000)
        types = self.drawn_nodes()
        self.assertEqual(types.count(Gsk.RenderNodeType.TEXTURE_NODE), 5)
        self.assertIn(Gsk.RenderNodeType.COLOR_NODE, types)  # the dim's veil

    def test_widening_moves_the_pictures_and_redraws_nothing(self):
        self.paint_kitty()
        self.run_idle()
        self.assertEqual(self.widget.stale_layers(1600, 1000), [])
        # A quarter wider: inside the margin drawn around what showed.
        self.assertEqual(self.widget.stale_layers(2000, 1000), [])
        self.sized(2000, 1000)
        self.widget.do_size_allocate(2000, 1000, -1)
        self.assertEqual(self.timeouts, [])

    def test_a_new_scale_or_an_undrawn_part_is_redrawn_once_the_size_holds(self):
        self.paint_kitty()
        self.run_idle()
        before = dict(self.widget.layers)
        # Twice as wide: the sparkles' wide layer shows a part never drawn.
        self.assertEqual(self.widget.stale_layers(3200, 1000), [0])
        # Half the height: every layer's scale halves.
        self.assertEqual(self.widget.stale_layers(1600, 500), [0, 1, 2, 3])
        self.sized(1600, 500)
        self.widget.do_size_allocate(1600, 500, -1)
        self.widget.do_size_allocate(1600, 500, -1)  # still moving: one redraw at the end
        self.assertEqual(len(self.removed), 1)
        self.assertEqual(self.timeouts[-1][0], scene_background.REDRAW_DELAY_MS)
        self.timeouts[:-1] = []
        self.run_timeouts()
        self.run_idle()
        self.assertEqual(self.widget.stale_layers(1600, 500), [])
        self.assertTrue(all(self.widget.layers[i] is not before[i] for i in range(4)))
        self.assertAlmostEqual(self.widget.layers[0].scale, 0.5)

    def test_a_size_while_a_job_runs_waits_for_it_to_land(self):
        self.paint_kitty()  # not laid out yet: drawn for the design size
        self.sized(1600, 500)
        self.widget.do_size_allocate(1600, 500, -1)  # no scene yet: nothing to redraw
        self.assertEqual(self.timeouts, [])
        self.run_idle()  # it lands, for a size the area no longer has
        self.assertEqual(len(self.timeouts), 1)
        self.timeouts.clear()
        self.widget._busy = True
        self.widget.do_size_allocate(1600, 1000, -1)
        self.assertEqual(self.timeouts, [])
        self.widget._redraw()  # a redraw due meanwhile waits too
        self.assertEqual(self.idle, [])

    def test_a_job_overtaken_by_a_newer_one_is_dropped(self):
        spawned = []
        with mock.patch.object(scene_background, "_spawn", spawned.append):
            self.paint_kitty()
            theming.paint("dark", {"library_image": "images/library.png"}, None)
            self.paint_kitty()
        self.assertEqual(len(spawned), 2)
        spawned[0]()
        self.run_idle()
        self.assertIsNone(self.widget.scene)
        spawned[1]()
        self.run_idle()
        self.assertIsNotNone(self.widget.scene)

    def test_a_new_dim_repaints_without_drawing_again(self):
        self.paint_kitty()
        self.run_idle()
        scene = self.widget.scene
        theming.set_background_picture(True, 50)
        self.assertIs(self.widget.scene, scene)
        self.assertEqual(self.idle, [])
        self.assertEqual(self.widget.wanted.dim,
                         theming.faded_dim(int(round(self.kitty.effective("library_image_dim") * 100)), 50))
        theming.set_background_picture(False)
        self.assertIsNone(self.widget.scene)
        self.sized(800, 500)
        self.assertEqual(self.drawn_nodes(), [])

    def test_no_veil_at_no_dim_and_black_for_a_color_it_cannot_read(self):
        self.paint_kitty()
        self.run_idle()
        self.sized(800, 500)
        wanted = self.widget.wanted
        self.widget.wanted = theming.LibraryScene(wanted.drawing, 0, wanted.surface)
        self.assertNotIn(Gsk.RenderNodeType.COLOR_NODE, self.drawn_nodes())
        self.widget.wanted = theming.LibraryScene(wanted.drawing, 50, "bogus")
        self.assertIn(Gsk.RenderNodeType.COLOR_NODE, self.drawn_nodes())
        self.widget.layers.pop(0)  # a layer with nothing to show is left out
        self.assertEqual(self.drawn_nodes().count(Gsk.RenderNodeType.TEXTURE_NODE), 4)

    def test_a_scene_that_cannot_be_read_or_drawn_leaves_the_css_picture(self):
        with mock.patch.object(theme_scene, "measured", return_value=None):
            self.paint_kitty()
            self.run_idle()
        self.assertIsNone(self.widget.scene)
        theming.apply_theme("dark")
        with mock.patch.object(theme_scene, "rasterise", side_effect=GLib.Error("broken")), \
             self.assertLogs(scene_background.logger, "WARNING"):
            self.paint_kitty()
            self.run_idle()
        self.assertIsNone(self.widget.sky)
        self.assertEqual(self.widget.stale_layers(800, 500), [])

    def test_a_layer_with_nothing_drawn_is_never_asked_for(self):
        scene = theme_scene.measured(self.kitty.folder / "library.svg")
        scene.layers[0].bounds = None
        self.widget.scene = scene
        self.assertNotIn(0, self.widget.stale_layers(1600, 1000))
        result = SceneBackground._draw(None, scene, [0], 1600, 1000, 1)
        self.assertEqual(result[2], {})

    def test_a_redraw_after_the_scene_went_away_does_nothing(self):
        self.widget._redraw()
        self.assertEqual(self.idle, [])

    def test_the_device_scale_outside_a_window(self):
        self.assertEqual(self.widget.device_scale(), 1)


@needs_display
class WindowSceneTests(WindowCase):
    def test_the_scene_sits_under_the_pages_and_takes_the_library_class(self):
        overlay = self.win.content_overlay
        self.assertIs(overlay.get_child(), self.win.scene_background)
        self.assertIs(self.win.content_stack.get_parent(), overlay)
        self.assertTrue(overlay.get_measure_overlay(self.win.content_stack))
        self.assertTrue(overlay.has_css_class("library-area"))
        self.assertFalse(self.win.content_stack.has_css_class("library-area"))
        # The overlay expands as the pages did when they were its child.
        self.assertTrue(overlay.compute_expand(Gtk.Orientation.VERTICAL))
        self.show()
        self.assertGreaterEqual(self.win.scene_background.device_scale(), 1)

    def test_a_closed_window_stops_listening(self):
        scene = self.win.scene_background
        listening = lambda: any(ref() == scene._on_theme_painted for ref in theming._listeners)
        self.assertTrue(listening())
        self.show()  # realized: still listening, and up to date
        self.assertTrue(listening())
        self.win.emit("close-request")
        self.win.destroy()
        self.assertFalse(listening())


if __name__ == "__main__":
    unittest.main()
