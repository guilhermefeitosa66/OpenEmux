"""Issue 1012 on screen: backgrounds, listeners, sizes, Big Picture, preview."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import cairo

from tests.bigpicture_harness import BigPictureCase
from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.window_harness import WindowCase

if HAVE_DISPLAY:
    import gi

    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import Adw, Gdk, GdkPixbuf, Gtk

    from openemux.core import ready_themes
    from openemux.core.custom_themes import THEME_KEYS, ThemeStore
    from openemux.ui import theming
    from openemux.ui.theme_preview import ThemePreview, draw_preview


def write_png(path, width=40, height=20):
    pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, width, height)
    pixbuf.fill(0x3366CCFF)
    pixbuf.savev(str(path), "png", [], [])
    return Path(path)


def _reset():
    if theming._provider is not None:
        Gtk.StyleContext.remove_provider_for_display(Gdk.Display.get_default(), theming._provider)
    theming._provider = None
    theming._suspended = False
    theming._applied = ("system", None, {}, None)
    theming._paint = theming.Paint()
    theming._rendering.clear()
    theming._waiting.clear()
    theming._cache_dir = None
    theming._picture_shown = True
    theming._picture_strength = 100
    Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.DEFAULT)


def _now(target):
    target()


@needs_display
class _Case(unittest.TestCase):
    def setUp(self):
        _reset()
        self.addCleanup(_reset)
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        # The folder image values are relative to: they read images/<name>.
        self.images = self.tmp / "theme"
        (self.images / "images").mkdir(parents=True)
        write_png(self.images / "images" / "library.png")
        self.cache = self.tmp / "cache"
        theming.set_cache_dir(self.cache)
        spawn = mock.patch.object(theming, "_spawn", _now)
        spawn.start()
        self.addCleanup(spawn.stop)
        self.idle = []
        idle = mock.patch.object(theming.GLib, "idle_add",
                                 lambda fn, *args: self.idle.append((fn, args)))
        idle.start()
        self.addCleanup(idle.stop)

    def run_idle(self):
        while self.idle:
            fn, args = self.idle.pop(0)
            fn(*args)

    def css(self):
        # GTK prints a url() back as "none /* FIXME */": what was loaded is
        # read from the text theming loads, while its provider holds any.
        loaded = theming._provider is not None and theming._provider.to_string()
        return theming._stylesheet() if loaded else ""


@needs_display
class LibrarySceneTests(_Case):
    """What the window draws live behind the library (``ui/scene_background``)."""

    def setUp(self):
        super().setUp()
        self.kitty = ready_themes.get("kitty")

    def paint_kitty(self, **changes):
        theming.paint(self.kitty.base, {**self.kitty.values, **changes}, self.kitty.folder)

    def test_only_a_shipped_themes_own_picture_is_drawn(self):
        folder = self.kitty.folder
        self.assertEqual(theming.drawing_for(folder, "library", "images/library.png"),
                         folder / "library.svg")
        self.assertIsNone(theming.drawing_for(None, "library", "images/library.png"))
        self.assertIsNone(theming.drawing_for(folder, "library", "images/mine.png"))
        self.assertIsNone(theming.drawing_for(folder, "sidebar", "images/sidebar.png"))
        # A copy elsewhere (a duplicate, an import) is painted as it is.
        (self.images / "library.svg").write_text("<svg/>")
        self.assertIsNone(theming.drawing_for(self.images, "library", "images/library.png"))

    def test_a_ready_made_theme_names_its_scene_dim_and_color(self):
        self.paint_kitty()
        scene = theming.library_scene()
        self.assertEqual(scene.drawing, self.kitty.folder / "library.svg")
        self.assertEqual(scene.dim, int(round(self.kitty.effective("library_image_dim") * 100)))
        self.assertEqual(scene.surface, self.kitty.effective("library_bg"))
        # The PNG's processed copy is still painted under it, by CSS.
        self.run_idle()
        self.assertEqual(theming.current_paint().backgrounds["library"]["fit"], "cover")

    def test_the_strength_fades_the_scene(self):
        self.paint_kitty()
        theming.set_background_picture(True, 50)
        dim = int(round(self.kitty.effective("library_image_dim") * 100))
        self.assertEqual(theming.library_scene().dim, theming.faded_dim(dim, 50))

    def test_no_scene_without_a_drawing_a_picture_or_the_desktop(self):
        self.assertIsNone(theming.library_scene())  # a built-in theme
        theming.paint("dark", {"library_image": "images/library.png"}, self.images)
        self.assertIsNone(theming.library_scene())  # the person's own picture
        self.paint_kitty(library_image_blur=4)
        self.assertIsNone(theming.library_scene())  # blurred: only the copy shows that
        self.paint_kitty()
        theming.set_background_picture(False)
        self.assertIsNone(theming.library_scene())
        theming.set_background_picture(True)
        theming.set_suspended(True)
        self.assertIsNone(theming.library_scene())  # Big Picture paints its own
        theming.set_suspended(False)
        self.assertIsNotNone(theming.library_scene())

    def test_big_picture_coming_and_going_is_heard(self):
        self.paint_kitty()
        heard = []
        theming.add_listener(lambda: heard.append(theming.library_scene()))
        self.addCleanup(theming._listeners.clear)
        theming.set_suspended(True)
        theming.set_suspended(False)
        self.assertIsNone(heard[0])
        self.assertIsNotNone(heard[1])


@needs_display
class BackgroundPictureSettingTests(_Case):
    """The person's "Background picture" switch and strength, over every theme."""

    VALUES = {"library_image": "images/library.png", "library_image_dim": 0.4}

    def paint(self):
        theming.paint("dark", self.VALUES, self.images)
        self.run_idle()

    def test_faded_dim(self):
        self.assertEqual(theming.faded_dim(40, 100), 40)
        self.assertEqual(theming.faded_dim(40, 50), 70)
        self.assertEqual(theming.faded_dim(40, 0), 100)
        self.assertEqual(theming.faded_dim(0, 25), 75)

    def test_off_or_nothing_left_paints_no_picture(self):
        self.paint()
        self.assertIn("background-image", self.css())
        theming.set_background_picture(False, 100)
        self.assertNotIn("background-image", self.css())
        self.assertEqual(theming.current_paint().backgrounds, {})
        theming.set_background_picture(True, 0)
        self.assertNotIn("background-image", self.css())
        self.assertFalse(theming.picture_shown())
        theming.set_background_picture(True, 100)
        self.assertIn("background-image", self.css())

    def test_a_weaker_strength_renders_a_fainter_copy_keyed_by_it(self):
        self.paint()
        full = theming.current_paint().backgrounds["library"]["path"]
        theming.set_background_picture(True, 50)
        # Until the fainter copy lands, the picture on screen stays.
        self.assertEqual(theming.current_paint().backgrounds["library"]["path"], full)
        self.run_idle()
        half = theming.current_paint().backgrounds["library"]["path"]
        self.assertNotEqual(half, full)
        source = self.images / "images" / "library.png"
        self.assertEqual(half, theming.theme_images.processed_path(
            source, 70, 0, theming.background_settings("dark", self.VALUES, "library")[2],
            self.cache))
        self.assertNotEqual(theming.theme_images.average_color(half),
                            theming.theme_images.average_color(full))

    def test_the_same_setting_again_or_a_built_in_theme_repaints_nothing(self):
        with mock.patch.object(theming, "_repaint_backgrounds") as repaint:
            theming.set_background_picture(True, 100)
            theming.set_background_picture(False, 30)  # a built-in on screen
        repaint.assert_not_called()
        self.assertEqual((theming._picture_shown, theming._picture_strength), (False, 30))
        theming.set_background_picture(True, 250)
        self.assertEqual(theming._picture_strength, 100)

    def test_the_theme_editor_still_sees_the_theme_as_it_is(self):
        theming.set_background_picture(True, 50)
        theming.prepare_backgrounds("dark", self.VALUES, self.images)
        self.run_idle()
        ready = theming.prepare_backgrounds("dark", self.VALUES, self.images)
        source = self.images / "images" / "library.png"
        surface = theming.background_settings("dark", self.VALUES, "library")[2]
        self.assertEqual(ready["library"]["path"],
                         theming.theme_images.processed_path(source, 40, 0, surface, self.cache))
        theming.set_background_picture(False, 50)
        self.assertIn("library", theming.prepare_backgrounds("dark", self.VALUES, self.images))

    def test_big_picture_hears_the_change_while_it_is_up(self):
        self.paint()
        heard = []
        theming.add_listener(lambda: heard.append(dict(theming.current_paint().backgrounds)))
        self.addCleanup(theming._listeners.clear)
        theming.set_suspended(True)
        theming.set_background_picture(False)
        self.assertEqual(heard[-1], {})
        self.assertEqual(self.css(), "")  # the desktop's provider stays empty meanwhile


@needs_display
class BackgroundTests(_Case):
    def test_a_background_lands_after_its_render_and_then_shows(self):
        theming.paint("dark", {"library_image": "images/library.png"}, self.images)
        self.assertNotIn("background-image", self.css())
        self.run_idle()
        self.assertIn(".library-area { background-image: url(\"file://", self.css())
        self.assertIn("library", theming.current_paint().backgrounds)

    def test_a_cached_background_shows_at_once(self):
        theming.paint("dark", {"library_image": "images/library.png"}, self.images)
        self.run_idle()
        theming.paint("light", {"library_image": "images/library.png"}, self.images)
        self.run_idle()
        theming.paint("light", {"library_image": "images/library.png"}, self.images)
        self.assertIn("background-image", self.css())
        self.assertEqual(self.idle, [])

    def test_a_late_background_does_not_paint_over_a_newer_theme(self):
        theming.paint("dark", {"library_image": "images/library.png"}, self.images)
        theming.paint("dark", {"card_bg": "#101010"})
        self.run_idle()
        self.assertNotIn("background-image", self.css())

    def test_failed_render_calls_nobody_back(self):
        called = []
        with mock.patch.object(theming.theme_images, "render", return_value=None):
            theming.prepare_backgrounds("dark", {"library_image": "images/library.png"},
                                        self.images, on_ready=lambda: called.append(1))
        self.run_idle()
        self.assertEqual(called, [])
        self.assertEqual(theming._rendering, set())

    def test_one_render_per_picture_and_every_waiter_hears(self):
        called = []
        renders = []
        spawned = []
        with mock.patch.object(theming, "_spawn", spawned.append), \
             mock.patch.object(theming.theme_images, "render",
                               side_effect=lambda *a: renders.append(a) or a[0]):
            for _ in range(3):
                theming.prepare_backgrounds("dark", {"library_image": "images/library.png"},
                                            self.images, on_ready=lambda: called.append(1))
            self.assertEqual(len(spawned), 1)
            spawned[0]()
        self.run_idle()
        self.assertEqual(len(renders), 1)
        self.assertEqual(called, [1, 1, 1])

    def test_the_backgrounds_on_screen_are_protected_from_pruning(self):
        theming._paint.backgrounds = {"library": {"path": Path("/kept.png")}}
        with mock.patch.object(theming.theme_images, "render", return_value=None) as render:
            theming.prepare_backgrounds("dark", {"library_image": "images/library.png"},
                                        self.images)
        self.assertEqual(render.call_args[0][5], [Path("/kept.png")])

    def test_no_cache_dir_no_image_dir_or_missing_file_no_background(self):
        self.assertEqual(theming.prepare_backgrounds("dark", {"library_image": "images/library.png"}, None), {})
        self.assertEqual(theming.prepare_backgrounds("dark", {"sidebar_image": "images/sidebar.png"},
                                                     self.images), {})
        theming.set_cache_dir(None)
        self.assertEqual(theming.prepare_backgrounds("dark", {"library_image": "images/library.png"},
                                                     self.images), {})

    def test_without_on_ready_the_render_still_happens(self):
        theming.prepare_backgrounds("dark", {"library_image": "images/library.png"}, self.images)
        self.run_idle()  # the render lands, with nobody to call back
        self.assertEqual(theming._rendering, set())
        ready = theming.prepare_backgrounds("dark", {"library_image": "images/library.png"}, self.images)
        self.assertEqual(ready["library"]["fit"], "cover")

    def test_background_settings_take_the_bases_defaults(self):
        self.assertEqual(theming.background_settings("dark", {}, "library"),
                         (0.4, 0, "#1e1e1e", "cover"))
        self.assertEqual(
            theming.background_settings("light", {"sidebar_image_fit": "tile",
                                                  "sidebar_image_dim": 0}, "sidebar"),
            (0, 0, "#ebebeb", "tile"),
        )

    def test_restore_brings_back_the_images(self):
        store = ThemeStore(self.tmp / "themes")
        theme = store.create("Pics", "dark", {"library_image": "images/library.png"},
                             images_from=self.images)
        theming.apply_theme(theme.id, store=store)
        self.run_idle()
        theming.paint("dark", {})
        theming.restore()
        self.assertIn("background-image", self.css())

    def test_suspension_keeps_backgrounds_for_after(self):
        theming.paint("dark", {"library_image": "images/library.png"}, self.images)
        self.run_idle()
        theming.set_suspended(True)
        self.assertEqual(self.css(), "")
        theming.set_suspended(False)
        self.assertIn("background-image", self.css())

    def test_paint_effective(self):
        paint = theming.Paint("light", {"grid_gap": 8})
        self.assertEqual(paint.effective("grid_gap"), 8)
        self.assertEqual(paint.effective("window_bg"), "#fafafa")
        self.assertEqual(theming.Paint().effective("window_bg"), "#242424")


@needs_display
class ListenerTests(_Case):
    def test_listeners_hear_every_paint_and_can_leave(self):
        heard = []

        def listener():
            heard.append(theming.current_paint().base)

        theming.add_listener(listener)
        theming.add_listener(listener)  # once only
        theming.paint("dark", {})
        theming.apply_theme("light")
        theming.restore()
        self.assertEqual(heard, ["dark", None, None])
        theming.remove_listener(listener)
        theming.paint("dark", {})
        self.assertEqual(len(heard), 3)

    def test_a_methods_owner_going_away_drops_it(self):
        class Owner:
            def __init__(self):
                self.calls = 0

            def heard(self):
                self.calls += 1

        owner = Owner()
        theming.add_listener(owner.heard)
        theming.paint("dark", {})
        self.assertEqual(owner.calls, 1)
        del owner
        theming.paint("dark", {})  # nothing to call, nothing raised
        theming.remove_listener(lambda: None)

    def test_a_failing_listener_is_logged_and_the_rest_run(self):
        heard = []

        def broken():
            raise RuntimeError("boom")

        theming.add_listener(broken)
        theming.add_listener(lambda: heard.append(1))
        with self.assertLogs("openemux.ui.theming", level="ERROR"):
            theming.paint("dark", {})
        self.assertEqual(heard, [1])
        theming.remove_listener(broken)


@needs_display
class WindowSizeTests(WindowCase):
    def setUp(self):
        super().setUp()
        _reset()
        self.addCleanup(_reset)

    def test_the_sidebar_follows_a_themes_width_and_back(self):
        theming.paint("dark", {"sidebar_width": 400})
        split = self.win.split_view
        self.assertEqual(split.get_max_sidebar_width(), 400)
        self.assertEqual(split.get_min_sidebar_width(), 200)
        theming.paint("dark", {"sidebar_width": 150})  # clamped to 200
        self.assertEqual(split.get_max_sidebar_width(), 200)
        self.assertEqual(split.get_min_sidebar_width(), 200)
        theming.apply_theme("dark")
        self.assertEqual(split.get_max_sidebar_width(), 360)
        self.assertEqual(split.get_min_sidebar_width(), 260)

    def test_the_grid_rebuilds_only_when_its_sizes_change(self):
        with mock.patch.object(self.win, "_reload_current_page") as reload:
            theming.paint("dark", {"card_bg": "#101010"})
            reload.assert_not_called()
            theming.paint("dark", {"grid_gap": 8, "card_scale": 1.5})
            reload.assert_called_once()
            theming.paint("dark", {"grid_gap": 8, "card_scale": 1.5, "window_bg": "#000000"})
            reload.assert_called_once()

    def test_the_grid_reads_the_themes_sizes(self):
        theming.paint("dark", {"grid_gap": 8, "card_scale": 1.5})
        self.win.pages.ensure_loaded("SFC")
        self.pump()
        grid = self.win.pages.grid_for("SFC")
        self.assertEqual(grid._card_scale, 1.5)
        theming.paint("dark", {})
        self.win.pages.ensure_loaded("SFC")
        self.pump()
        self.assertEqual(self.win.pages.grid_for("SFC")._card_scale, 1.0)

    def test_a_mixed_page_scales_its_slot(self):
        from openemux.ui.grid import RomGrid
        theming.paint("dark", {"card_scale": 1.5})
        grid = RomGrid(
            "SFC", [], None, None, None, None, None, None, None, lambda k, **kw: k, "/tmp",
            ui_settings=self.win.display_settings_for("SFC"), mixed_consoles=True,
        )
        self.addCleanup(grid.teardown)
        width, _height = grid._cover_size_for(None, grid._base_artwork_width)
        self.assertGreater(width, 200)
        # A width Big Picture asks for is sized by the width alone.
        wider, _height = grid._cover_size_for(None, grid._base_artwork_width + 40)
        self.assertGreater(wider, 0)

    def test_closing_the_window_stops_listening(self):
        self.win._on_close_disconnect_style_manager()
        with mock.patch.object(self.win, "_reload_current_page") as reload:
            theming.paint("dark", {"grid_gap": 8})
        reload.assert_not_called()


@needs_display
class BigPictureThemeTests(BigPictureCase):
    def setUp(self):
        super().setUp()
        self.addCleanup(_reset)

    def test_built_ins_leave_big_picture_as_it_was(self):
        theming.apply_theme("dark")
        self.assertEqual(self.shell.theme_args(), {})

    def test_a_custom_theme_gives_its_palette_font_background_and_size(self):
        base_scale = self.shell.scale()
        theming.paint("light", {"font_family": "Sans", "font_scale": 1.3,
                                "library_bg": "#fafafa"})
        picture = self.tmp / "x.png"
        picture.write_bytes(b"png")
        theming._paint.backgrounds = {"library": {"uri": "file:///x.png", "fit": "tile",
                                                  "path": picture}}
        args = self.shell.theme_args()
        self.assertNotIn("console_list", args)
        theming._paint.values["console_list_bg"] = "#123456"
        self.assertEqual(self.shell.theme_args()["console_list"], "#123456")
        self.assertEqual(args["font_family"], "Sans")
        self.assertEqual(args["background"], {"uri": "file:///x.png", "fit": "tile"})
        self.assertEqual(args["palette"]["bg"].lower(), "#fafafa")
        self.assertGreater(self.shell.scale(), base_scale)
        self.shell.apply_scale()
        self.assertIn("file:///x.png", self.shell._sheet_key[1])
        # Pruned from the cache since: left out rather than shown broken.
        picture.unlink()
        self.assertNotIn("background", self.shell.theme_args())

    def test_a_built_in_with_a_wallpaper_gives_only_the_picture(self):
        # Issue 1235: Dark with a wallpaper is still Dark to Big Picture.
        base_scale = self.shell.scale()
        theming.paint("dark", {"font_scale": 1.3}, stock=True)
        self.assertEqual(self.shell.theme_args(), {})
        picture = self.tmp / "w.png"
        picture.write_bytes(b"png")
        theming._paint.backgrounds = {"library": {"uri": "file:///w.png", "fit": "cover",
                                                  "path": picture}}
        self.assertEqual(self.shell.theme_args(),
                         {"background": {"uri": "file:///w.png", "fit": "cover"}})
        self.assertEqual(self.shell.scale(), base_scale)

    def test_light_with_a_wallpaper_leaves_the_picture_out_of_big_picture(self):
        # Light's wallpaper is faded toward a near-white surface for dark
        # text; Big Picture stays dark with light text, so it shows none.
        base_scale = self.shell.scale()
        theming.paint("light", {"font_scale": 1.3}, stock=True)
        picture = self.tmp / "w.png"
        picture.write_bytes(b"png")
        theming._paint.backgrounds = {"library": {"uri": "file:///w.png", "fit": "cover",
                                                  "path": picture}}
        self.assertEqual(self.shell.theme_args(), {})
        self.assertEqual(self.shell.scale(), base_scale)

    def test_entering_with_a_built_in_wallpaper_stays_dark(self):
        self.win.toggle_big_picture()
        theming.paint("light", {}, stock=True)
        manager = Adw.StyleManager.get_default()
        self.win.toggle_big_picture()
        self.assertEqual(manager.get_color_scheme(), Adw.ColorScheme.FORCE_DARK)
        self.win.toggle_big_picture()

    def test_entering_with_a_light_theme_is_light_and_leaving_gives_back(self):
        self.win.toggle_big_picture()
        theming.paint("light", {"card_bg": "#ffffff"})
        manager = Adw.StyleManager.get_default()
        before = manager.get_color_scheme()
        self.win.toggle_big_picture()
        self.assertEqual(manager.get_color_scheme(), Adw.ColorScheme.FORCE_LIGHT)
        self.win.toggle_big_picture()
        self.assertEqual(manager.get_color_scheme(), before)

    def test_a_theme_change_while_open_regenerates(self):
        with mock.patch.object(self.shell, "apply_scale") as apply:
            theming.paint("dark", {"card_bg": "#123456"})
        apply.assert_called()
        self.win.toggle_big_picture()
        with mock.patch.object(self.shell, "apply_scale") as apply:
            theming.paint("dark", {"card_bg": "#654321"})
        apply.assert_not_called()


@needs_display
class PreviewDrawingTests(unittest.TestCase):
    LABELS = {
        "title": "Super Nintendo", "consoles": ["A", "B", "C"], "favorites": "Fav",
        "games": ["One", "Two", "Three"], "console": "SNES", "played": "Yesterday",
        "play": "Play", "achievements": "1/2 · 50%", "achievements_share": 0.5, "columns": ["Title", "Date"],
        "dates": ["1991"],
    }

    def colors(self, **changes):
        values = {spec.key: spec.default("dark") for spec in THEME_KEYS}
        values.update(changes)
        return values

    def draw(self, width, colors, images=None):
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, 300)
        draw_preview(cairo.Context(surface), width, 300, colors, self.LABELS, images)
        return surface

    def test_every_shape_setting_draws(self):
        pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, 50, 30)
        pixbuf.fill(0xFF0000FF)
        for fit in ("cover", "contain", "tile"):
            self.draw(640, self.colors(border_width=2, corner_radius=24, shadow_strength=0.8,
                                       font_family="Sans", font_scale=1.3, density="compact",
                                       density_fine=0.8, icon_scale=1.5,
                                       grid_gap=4, card_scale=1.5, sidebar_width=420),
                      {"library": (pixbuf, fit), "sidebar": (pixbuf, fit)})

    def test_no_shadow_and_a_narrow_preview(self):
        self.draw(300, self.colors(shadow_strength=0, card_scale=0.75, sidebar_width=200))

    def test_part_one_callers_give_only_colors(self):
        colors = {spec.key: spec.default("light") for spec in THEME_KEYS if spec.kind == "color"}
        self.draw(500, colors)

    def test_a_ready_made_card_draws_with_and_without_its_picture(self):
        from openemux.ui.theme_preview import ThemeCard, draw_card
        pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, 50, 30)
        pixbuf.fill(0x00FF00FF)
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 140, 88)
        draw_card(cairo.Context(surface), 140, 88, self.colors(), (pixbuf, "cover"))
        draw_card(cairo.Context(surface), 140, 88, {"library_bg": "#000000", "headerbar_bg": "#111111",
                                                     "sidebar_bg": "#222222", "selection_bg": "#333333",
                                                     "sidebar_text_secondary": "#999999",
                                                     "accent": "#ff0000", "card_bg": "#444444",
                                                     "text_primary": "#ffffff"})
        card = ThemeCard(self.colors(), None, 120, 70)
        self.assertEqual(card.get_content_width(), 120)
        card._draw(None, cairo.Context(surface), 120, 70)
        split = ThemeCard(self.colors(), None, 120, 70, second=self.colors(card_bg="#000000"))
        split._draw(None, cairo.Context(surface), 120, 70)

    def test_the_widget_keeps_images_across_a_color_change(self):
        preview = ThemePreview(self.LABELS, self.colors())
        preview.set_theme(self.colors(), {"library": ("x", "cover")})
        preview.set_colors(self.colors(card_bg="#000000"))
        self.assertEqual(preview.images, {"library": ("x", "cover")})


if __name__ == "__main__":
    unittest.main()
