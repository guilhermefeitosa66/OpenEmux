import ast
import inspect
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from openemux.core import overlay_bar


class RuntimeOverridesTests(unittest.TestCase):
    def test_points_at_the_shipped_overlay(self):
        overrides = overlay_bar.runtime_overrides()
        self.assertEqual(overrides["input_overlay_enable"], '"true"')
        path = overrides["input_overlay"].strip('"')
        self.assertTrue(Path(path).is_file(), path)

    def test_turbo_fires_on_its_own_after_one_press(self):
        overrides = overlay_bar.runtime_overrides()
        self.assertEqual(overrides["input_turbo_enable"], '"true"')
        # Single Button (Toggle) in RetroArch 1.22's numbering.
        self.assertEqual(overrides["input_turbo_mode"], '"2"')

    def test_no_system_overlay_replaces_the_bar(self):
        # PlayStation and PSP have a "preferred" touch gamepad RetroArch would
        # load in its place.
        self.assertEqual(
            overlay_bar.runtime_overrides()["input_overlay_enable_autopreferred"], '"false"'
        )

    def test_keeps_the_overlay_clickable_in_fullscreen(self):
        overrides = overlay_bar.runtime_overrides()
        self.assertEqual(overrides["video_windowed_fullscreen"], '"true"')
        self.assertEqual(overrides["input_overlay_hide_when_gamepad_connected"], '"false"')


class TranslucentBarTests(unittest.TestCase):
    """The semi-transparent bar is drawn over the game (issue #477)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.runtime = Path(self._tmp.name) / "runtime"

    def tearDown(self):
        self._tmp.cleanup()

    def test_the_opaque_bar_is_the_default(self):
        overrides = overlay_bar.runtime_overrides()
        self.assertEqual(Path(overrides["input_overlay"].strip('"')).name, "openemux-bar.cfg")
        self.assertEqual(overrides["input_overlay_opacity"], '"1.000000"')

    def test_translucent_loads_its_own_pages_at_the_lower_opacity(self):
        overrides = overlay_bar.runtime_overrides(translucent=True)
        path = Path(overrides["input_overlay"].strip('"'))
        self.assertEqual(path, overlay_bar.TRANSLUCENT_CFG)
        self.assertTrue(path.is_file())
        self.assertEqual(overrides["input_overlay_opacity"],
                         f'"{overlay_bar.TRANSLUCENT_OPACITY:.6f}"')

    def test_only_the_show_button_differs_between_the_two_bars(self):
        # The show button compensates for the global opacity in its own
        # image, so it stays as easy to spot as on the opaque bar.
        opaque = overlay_bar.OVERLAY_CFG.read_text(encoding="utf-8").splitlines()
        translucent = overlay_bar.TRANSLUCENT_CFG.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(opaque), len(translucent))
        changed = [(a, b) for a, b in zip(opaque, translucent) if a != b]
        self.assertEqual(len(changed), 32)  # one per hidden page
        for a, b in changed:
            self.assertTrue(a.endswith("= btn_show.png"), a)
            self.assertTrue(b.endswith("= btn_show_translucent.png"), b)
        self.assertTrue((overlay_bar.OVERLAY_DIR / "btn_show_translucent.png").is_file())

    def test_the_opacity_agrees_with_the_generator(self):
        script = (Path(__file__).resolve().parent.parent / "scripts" / "build_overlay.py").read_text()
        value = re.search(r"^TRANSLUCENT_OPACITY = ([0-9.]+)$", script, re.M).group(1)
        self.assertEqual(float(value), overlay_bar.TRANSLUCENT_OPACITY)

    def test_the_hide_and_show_buttons_draw_the_android_eye(self):
        # Issue 938: a down chevron read as "more" or "minimize". The eye-slash
        # hides the bar and the plain eye shows it, as in the Android app.
        script = (Path(__file__).resolve().parent.parent / "scripts" / "build_overlay.py").read_text()
        eye = "M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12zM12 9a3 3 0 1 0 0 6a3 3 0 1 0 0-6"
        hide = re.search(r'^    "hide": \'<path d="([^"]+)"', script, re.M).group(1)
        show = re.search(r'^    "show": \'<path d="([^"]+)"', script, re.M).group(1)
        self.assertEqual(hide, eye + "M4 4l16 16")
        self.assertEqual(show, eye)

    def test_the_bar_draws_the_unified_action_glyphs(self):
        # Issue 944: the desktop bar takes the glyphs the Android app draws
        # (issue 940), with the redrawn floppy for save and load.
        script = (Path(__file__).resolve().parent.parent / "scripts" / "build_overlay.py").read_text()
        tree = ast.parse(script)
        icon = next(ast.literal_eval(node.value) for node in tree.body
                    if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "ICON")
        floppy = ("M16 13V5.5L12.5 2H3.5A1.5 1.5 0 0 0 2 3.5V15a1.5 1.5 0 0 0 1.5 1.5H12.8"
                  "M6 2v4h6V2M5.5 16.5V12h7v4.5")
        expected = {
            "close": "M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9",
            "play": "M7 4.5v15l13-7.5z",
            "reset": "M20 12a8 8 0 1 1-2.3-5.6M20 4v5h-5",
            "ff": "M3 6v12l9-6zM12 6v12l9-6z",
            "turbo": "M13 2L4 14h7l-1 8 9-12h-7z",
            "save": floppy + "M18.5 15v6.5M15.5 18.5l3 3 3-3",
            "load": floppy + "M18.5 21.5V15M15.5 18l3-3 3 3",
            "sound": "M4 9v6h4l5 4V5L8 9zM16.5 8.5a5 5 0 0 1 0 7",
            "muted": "M4 9v6h4l5 4V5L8 9zM17 9l4 6M21 9l-4 6",
        }
        for name, path in expected.items():
            self.assertEqual(re.findall(r'd="([^"]+)"', icon[name]), [path], name)
        slow = re.findall(r'd="([^"]+)"', icon["slow"])
        self.assertEqual(len(slow), 1)
        self.assertEqual(slow[0].count("A9 9 0 0 1"), 8)  # the dashed ring
        self.assertTrue(slow[0].endswith("M10 8.5v7l5.5-3.5z"))
        # The filled glyphs draw no outline; the floppies need no background disc.
        for name in ("play", "ff"):
            self.assertIn('fill="currentColor" stroke="none"', icon[name])
        for name in ("save", "load"):
            self.assertNotIn("<circle", icon[name])
            self.assertIn('stroke-width="1.8"', icon[name])
        # tile_png() no longer fills in a "{bg}" placeholder, so no glyph may
        # carry one: librsvg would read it as an invalid colour.
        for name, body in icon.items():
            self.assertNotIn("{bg}", body, name)

    def test_the_strip_is_kept_for_either_bar_style(self):
        # Issue 1546: the semi-transparent bar is drawn above the game too, so
        # the pair is the margin pair whatever the bar looks like; the style
        # is no longer an argument of the shaders at all.
        self.assertNotIn("translucent",
                         inspect.signature(overlay_bar.prepare_shaders).parameters)
        _, shader_dir = overlay_bar.prepare_shaders(None, "gl", self.runtime)
        folder = Path(shader_dir)
        hidden = (folder / f"{overlay_bar.HIDDEN_PRESET}.glslp").read_text()
        shown = (folder / f"{overlay_bar.SHOWN_PRESET}.glslp").read_text()
        self.assertNotEqual(shown, hidden)
        self.assertNotIn('MARGIN = "0.0"', shown)

        # A multi-pass console preset (a CRT one, as in the report) keeps its
        # passes and gets the margin pass after the last of them.
        preset = Path(self._tmp.name) / "crt" / "a.glslp"
        preset.parent.mkdir(parents=True)
        preset.write_text('shaders = 2\nshader0 = "a.glsl"\nshader1 = "b.glsl"\n',
                          encoding="utf-8")
        _, shader_dir = overlay_bar.prepare_shaders(str(preset), "gl", self.runtime)
        shown = (Path(shader_dir) / f"{overlay_bar.SHOWN_PRESET}.glslp").read_text()
        hidden = (Path(shader_dir) / f"{overlay_bar.HIDDEN_PRESET}.glslp").read_text()
        self.assertIn('shaders = "3"', shown)
        self.assertIn("shader2 = ", shown)
        self.assertIn("margin", shown)
        self.assertIn('shaders = "2"', hidden)
        self.assertNotIn("margin", hidden)


class ShippedAssetsTests(unittest.TestCase):
    def test_every_image_the_overlay_names_exists(self):
        text = overlay_bar.OVERLAY_CFG.read_text(encoding="utf-8")
        images = {line.split("=", 1)[1].strip()
                  for line in text.splitlines() if "_overlay = " in line}
        self.assertTrue(images)
        for image in images:
            self.assertTrue((overlay_bar.OVERLAY_DIR / image).is_file(), image)

    def test_every_toggle_target_is_a_page(self):
        text = overlay_bar.OVERLAY_CFG.read_text(encoding="utf-8")
        names = {line.split("=", 1)[1].strip().strip('"')
                 for line in text.splitlines() if line.split("=", 1)[0].strip().endswith("_name")}
        targets = {line.split("=", 1)[1].strip().strip('"')
                   for line in text.splitlines() if "_next_target" in line}
        self.assertEqual(len(names), 64)
        self.assertTrue(targets <= names, targets - names)

    def test_margin_shaders_exist_for_both_backends(self):
        for backend in ("glsl", "slang"):
            self.assertTrue(overlay_bar.MARGIN_SHADER[backend].is_file())

    def test_hide_and_show_also_swap_the_shader(self):
        text = overlay_bar.OVERLAY_CFG.read_text(encoding="utf-8")
        swaps = [line for line in text.splitlines() if "overlay_next|shader_next" in line]
        # One hide button per shown page, one show button per hidden page.
        self.assertEqual(len(swaps), 64)

    def test_the_margin_agrees_everywhere(self):
        # Three places say how tall the bar is: the overlay's background
        # strip, MARGIN here (the console shader's last pass is scaled by it)
        # and the margin shaders' own default. Any two disagreeing either
        # cuts the game or leaves a seam -- or resamples the image again.
        text = overlay_bar.OVERLAY_CFG.read_text(encoding="utf-8")
        strip = re.search(r'^overlay0_desc0 = "nul,[^,]+,([^,]+),rect,[^,]+,([^"]+)"', text, re.M)
        center, half_height = float(strip.group(1)), float(strip.group(2))
        self.assertAlmostEqual(2 * half_height, overlay_bar.MARGIN, places=4)
        self.assertAlmostEqual(1 - center, overlay_bar.MARGIN / 2, places=4)
        for shader in overlay_bar.MARGIN_SHADER.values():
            defaults = re.findall(r'#pragma parameter MARGIN "[^"]*" ([0-9.]+)', shader.read_text())
            self.assertEqual(len(defaults), 1, shader)
            self.assertAlmostEqual(float(defaults[0]), overlay_bar.MARGIN, places=5, msg=shader)
        glsl = overlay_bar.MARGIN_SHADER["glsl"].read_text()
        self.assertAlmostEqual(float(re.search(r"#define MARGIN ([0-9.]+)", glsl).group(1)),
                               overlay_bar.MARGIN, places=5)

    def test_turbo_is_a_toggle_on_every_page(self):
        text = overlay_bar.OVERLAY_CFG.read_text(encoding="utf-8")
        self.assertEqual(text.count('"turbo|overlay_next,'), 32)


class StageAssetsTests(unittest.TestCase):
    """RetroArch reads the bar from a copy in the runtime folder (issue #482).

    In the Flatpak the package sits under OpenEmux's own /app, which the
    RetroArch Flatpak cannot see: handed those paths, it drew no bar at all.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.runtime = Path(self._tmp.name) / "runtime"

    def tearDown(self):
        self._tmp.cleanup()

    def test_copies_every_file_into_the_runtime_folder(self):
        staged = overlay_bar.stage_assets(self.runtime)
        self.assertEqual(staged, self.runtime / overlay_bar.STAGED_DIR_NAME)
        shipped = sorted(p.name for p in overlay_bar.OVERLAY_DIR.iterdir() if p.is_file())
        # Plus the stamp saying which OpenEmux staged them (issue 904).
        self.assertEqual(
            sorted(p.name for p in staged.iterdir() if not p.name.startswith(".")), shipped
        )
        self.assertEqual(
            (staged / overlay_bar.STAGED_VERSION_FILE).read_text(encoding="utf-8"),
            overlay_bar.__version__,
        )
        for name in shipped:
            self.assertEqual((staged / name).read_bytes(),
                             (overlay_bar.OVERLAY_DIR / name).read_bytes(), name)

    def test_the_overrides_and_the_margin_point_at_the_copy(self):
        staged = overlay_bar.stage_assets(self.runtime)
        overlay = overlay_bar.runtime_overrides(staged)["input_overlay"].strip('"')
        self.assertEqual(Path(overlay), staged / "openemux-bar.cfg")
        _, shader_dir = overlay_bar.prepare_shaders(None, "gl", self.runtime, staged)
        shown = (Path(shader_dir) / f"{overlay_bar.SHOWN_PRESET}.glslp").read_text()
        self.assertIn(f'shader0 = "{staged / "margin.glsl"}"', shown)
        self.assertNotIn(str(overlay_bar.OVERLAY_DIR), shown)

    def test_an_identical_copy_is_left_alone_and_a_stale_one_refreshed(self):
        staged = overlay_bar.stage_assets(self.runtime)
        same, stale = staged / "openemux-bar.cfg", staged / "margin.glsl"
        stale.write_text("old", encoding="utf-8")
        with patch("openemux.core.overlay_bar.shutil.copyfile") as copy:
            overlay_bar.stage_assets(self.runtime)
        # By name: MSYS2 joins the package path with a backslash, and the
        # same file then compares unequal as a Path.
        self.assertEqual([(Path(src).name, Path(dst)) for (src, dst), _ in copy.call_args_list],
                         [("margin.glsl", stale)])
        self.assertTrue(same.is_file())

    def test_a_copy_from_another_version_is_made_again_whatever_its_size(self):
        # Issue 904: the staleness check is size and mtime, which a new
        # release's files can share with the old; the version stamp is what
        # catches that.
        staged = overlay_bar.stage_assets(self.runtime)
        (staged / overlay_bar.STAGED_VERSION_FILE).write_text("0.0.1", encoding="utf-8")
        with patch("openemux.core.overlay_bar.shutil.copyfile") as copy:
            overlay_bar.stage_assets(self.runtime)
        shipped = sorted(p.name for p in overlay_bar.OVERLAY_DIR.iterdir() if p.is_file())
        self.assertEqual(sorted(Path(dst).name for (_src, dst), _ in copy.call_args_list), shipped)
        self.assertEqual(
            (staged / overlay_bar.STAGED_VERSION_FILE).read_text(encoding="utf-8"),
            overlay_bar.__version__,
        )

    def test_a_copy_older_than_its_source_is_refreshed_even_at_the_same_size(self):
        staged = overlay_bar.stage_assets(self.runtime)
        copy_path = staged / "margin.glsl"
        os.utime(copy_path, (1, 1))
        with patch("openemux.core.overlay_bar.shutil.copyfile") as copy:
            overlay_bar.stage_assets(self.runtime)
        self.assertEqual([Path(dst) for (_src, dst), _ in copy.call_args_list], [copy_path])

    def test_a_copy_that_cannot_be_stated_is_made_again(self):
        self.assertFalse(
            overlay_bar._copy_is_current(self.runtime / "nope", overlay_bar.OVERLAY_DIR / "margin.glsl")
        )
        self.assertIsNone(overlay_bar._read_stamp(self.runtime / "nope"))

    def test_only_files_are_copied(self):
        shipped = Path(self._tmp.name) / "shipped"
        (shipped / "sub").mkdir(parents=True)
        (shipped / "bar.cfg").write_text("x", encoding="utf-8")
        with patch.object(overlay_bar, "OVERLAY_DIR", shipped):
            staged = overlay_bar.stage_assets(self.runtime)
        self.assertEqual([p.name for p in staged.iterdir() if not p.name.startswith(".")], ["bar.cfg"])

    def test_falls_back_to_the_package_when_the_copy_fails(self):
        self.runtime.parent.mkdir(parents=True, exist_ok=True)
        self.runtime.write_text("a file, not a folder", encoding="utf-8")
        with self.assertLogs("openemux.core.overlay_bar", "WARNING"):
            self.assertEqual(overlay_bar.stage_assets(self.runtime), overlay_bar.OVERLAY_DIR)


class PrepareShadersTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.runtime = self.tmp / "runtime"

    def tearDown(self):
        self._tmp.cleanup()

    def _preset(self, name, text):
        folder = self.tmp / "shaders" / "crt"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / name
        path.write_text(text, encoding="utf-8")
        return path

    def _pair(self, shader_dir, suffix=".glslp"):
        folder = Path(shader_dir)
        hidden = (folder / f"{overlay_bar.HIDDEN_PRESET}{suffix}").read_text()
        shown = (folder / f"{overlay_bar.SHOWN_PRESET}{suffix}").read_text()
        return hidden, shown

    def test_the_hidden_preset_sorts_first(self):
        # "Next shader" starts from the folder's first entry; the launch loads
        # "shown", so the first hide has to land on "hidden".
        self.assertLess(overlay_bar.HIDDEN_PRESET, overlay_bar.SHOWN_PRESET)

    def test_no_console_shader_gets_a_plain_pair(self):
        preset, shader_dir = overlay_bar.prepare_shaders(None, "gl", self.runtime)
        self.assertEqual(Path(preset).name, f"{overlay_bar.SHOWN_PRESET}.glslp")
        hidden, shown = self._pair(shader_dir)
        self.assertIn('MARGIN = "0.0"', hidden)
        self.assertNotIn("MARGIN", shown)
        self.assertIn(str(overlay_bar.MARGIN_SHADER["glsl"]), shown)

    def test_slang_drivers_get_slang_presets(self):
        preset, shader_dir = overlay_bar.prepare_shaders(None, "vulkan", self.runtime)
        self.assertTrue(preset.endswith(".slangp"))
        _, shown = self._pair(shader_dir, ".slangp")
        self.assertIn(str(overlay_bar.MARGIN_SHADER["slang"]), shown)

    def test_the_folder_holds_only_the_pair(self):
        folder = self.runtime / "in_game_bar"
        folder.mkdir(parents=True)
        (folder / "old.glslp").write_text("shaders = 1\n")
        _, shader_dir = overlay_bar.prepare_shaders(None, "gl", self.runtime)
        self.assertEqual(len(list(Path(shader_dir).iterdir())), 2)

    def test_a_driver_without_shaders_keeps_what_it_had(self):
        self.assertEqual(overlay_bar.prepare_shaders(None, "sdl2", self.runtime), (None, None))
        self.assertEqual(overlay_bar.prepare_shaders("x.glslp", "sdl2", self.runtime),
                         ("x.glslp", None))

    def test_a_console_shader_is_kept_in_both_with_absolute_paths(self):
        preset = self._preset("easy.glslp", (
            "shaders = 1\n"
            "shader0 = shaders/crt-easymode.glsl\n"
            "filter_linear0 = false\n"
            'textures = "LUT"\n'
            'LUT = "../luts/lut.png"\n'
            "# a comment stays\n"
        ))
        _, shader_dir = overlay_bar.prepare_shaders(str(preset), "gl", self.runtime)
        hidden, shown = self._pair(shader_dir)
        pass0 = f'shader0 = "{(preset.parent / "shaders/crt-easymode.glsl").resolve()}"'
        lut = f'LUT = "{(preset.parent / "../luts/lut.png").resolve()}"'
        for text in (hidden, shown):
            self.assertIn(pass0, text)
            self.assertIn(lut, text)
            self.assertIn("# a comment stays", text)
        self.assertIn('shaders = "1"', hidden)
        self.assertNotIn("shader1", hidden)
        self.assertIn('shaders = "2"', shown)
        self.assertIn(f'shader1 = "{overlay_bar.MARGIN_SHADER["glsl"]}"', shown)
        self.assertIn('scale_type1 = "viewport"', shown)
        # The console shader's last pass stops being the last one: it is told
        # to render at the shrunk viewport size, and the margin only places it.
        self.assertIn('scale_type0 = "viewport"', shown)
        self.assertIn(f'scale0 = "{1 - overlay_bar.MARGIN:.6f}"', shown)
        self.assertIn('filter_linear1 = "false"', shown)
        self.assertNotIn("scale_type0", hidden)

    def test_the_last_pass_own_scale_is_replaced_not_duplicated(self):
        preset = self._preset("two.glslp", (
            "shaders = 2\n"
            "shader0 = a.glsl\nscale_type0 = source\nscale0 = 2.0\n"
            "shader1 = b.glsl\nscale_type1 = source\nscale_x1 = 3.0\nscale1 = 1.0\n"
        ))
        _, shader_dir = overlay_bar.prepare_shaders(str(preset), "gl", self.runtime)
        hidden, shown = self._pair(shader_dir)
        # The first pass keeps its own scale; the last one gets the viewport.
        self.assertIn('scale_type0 = "source"', shown)
        self.assertIn('scale0 = "2.0"', shown)
        self.assertNotIn('scale_type1 = "source"', shown)
        self.assertNotIn("scale_x1", shown)
        self.assertEqual(shown.count("scale_type1 ="), 1)
        self.assertEqual(shown.count("scale1 ="), 1)
        self.assertIn('scale_type1 = "source"', hidden)

    def test_leaves_absolute_paths_alone(self):
        # Absolute on this platform: "/opt/s.glsl" is not, on Windows -- it
        # has no drive -- so it is (rightly) resolved like a relative path.
        absolute = (self.tmp / "elsewhere" / "s.glsl").as_posix()
        preset = self._preset("abs.glslp", f"shaders = 1\nshader0 = {absolute}\n")
        _, shader_dir = overlay_bar.prepare_shaders(str(preset), "gl", self.runtime)
        self.assertIn(f'shader0 = "{absolute}"', self._pair(shader_dir)[1])

    def test_presets_it_cannot_extend_are_returned_as_is(self):
        cases = {
            "other backend": self._preset("easy.slangp", "shaders = 1\n"),
            "missing": self.tmp / "missing.glslp",
            "reference": self._preset("ref.glslp", '#reference "base.glslp"\n'),
            "no pass count": self._preset("odd.glslp", "shader0 = a.glsl\n"),
        }
        for label, preset in cases.items():
            with self.subTest(label):
                self.assertEqual(overlay_bar.prepare_shaders(str(preset), "gl", self.runtime),
                                 (str(preset), None))


#: The DS picture, top and bottom, in the 1280x720 game window: the core's
#: 2:3 aspect makes RetroArch's viewport 480x720 in the middle.
_DS_VIEWPORT = (400, 0, 480, 720)


def _where_a_click_touches(shown_preset, click, viewport=_DS_VIEWPORT):
    """Where, in the window, the picture shows the point a click reports.

    RetroArch reports a click as a fraction of its viewport
    (``video_driver_translate_coord_viewport``), whatever the last shader
    pass draws. The margin pass draws the viewport shrunk by ``1 - MARGIN``,
    anchored at its top and centered across: the core touches the picture at
    the reported fraction, which the shrunk picture shows somewhere else.
    """
    margin = 0.0
    if str(overlay_bar.MARGIN_SHADER["glsl"]) in shown_preset and 'MARGIN = "0.0"' not in shown_preset:
        margin = overlay_bar.MARGIN
    scale = 1.0 - margin
    vx, vy, vw, vh = viewport
    u, v = (click[0] - vx) / vw, (click[1] - vy) / vh
    return (vx + vw * margin / 2 + u * scale * vw, vy + v * scale * vh)


class NintendoDsTouchscreenTests(unittest.TestCase):
    """Issue 1306: with the bar shown, a DS click touches under the pointer."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.runtime = Path(self._tmp.name) / "runtime"

    def tearDown(self):
        self._tmp.cleanup()

    def _shown(self, console):
        preset, _folder = overlay_bar.prepare_shaders(
            None, "gl", self.runtime, keep_strip=overlay_bar.keeps_strip(console))
        return Path(preset).read_text(encoding="utf-8")

    def test_only_the_ds_draws_its_bar_over_the_game(self):
        self.assertFalse(overlay_bar.keeps_strip("NDS"))
        self.assertFalse(overlay_bar.keeps_strip("nds"))
        for console in ("GBA", "SFC", "PS", "DC"):
            self.assertTrue(overlay_bar.keeps_strip(console), console)

    def test_the_margin_pass_put_the_touch_where_the_issue_measured_it(self):
        # The model against the issue's measurements with the margin pass: a
        # console that keeps the strip still has the offset. Its marks also
        # landed 1.5 px below and 2.5 px right of a click with the bar hidden,
        # which is the measuring itself.
        shown = self._shown("GBA")
        below, right = 1.5, 2.5
        for click_y, higher in ((372, 30), (430, 34), (495, 39), (560, 44), (619, 50), (655, 53)):
            _x, y = _where_a_click_touches(shown, (640, click_y))
            self.assertAlmostEqual(click_y - y - below, higher, delta=1.5)
        for click_x, to_the_right in ((430, 19.5), (530, 11), (750, -6.5), (850, -15)):
            x, _y = _where_a_click_touches(shown, (click_x, 495))
            self.assertAlmostEqual(x - click_x + right, to_the_right, delta=1.5)

    def test_a_ds_click_touches_under_the_pointer_with_the_bar_shown(self):
        shown = self._shown("NDS")
        hidden = (Path(self.runtime) / "in_game_bar" / f"{overlay_bar.HIDDEN_PRESET}.glslp").read_text()
        self.assertEqual(shown, hidden)
        for click in ((640, 361), (430, 495), (850, 655), (405, 715), (875, 380)):
            x, y = _where_a_click_touches(shown, click)
            self.assertAlmostEqual(x, click[0], places=6)
            self.assertAlmostEqual(y, click[1], places=6)

    def test_a_console_shader_on_the_ds_is_not_shrunk_either(self):
        preset = Path(self._tmp.name) / "crt.glslp"
        preset.write_text("shaders = 1\nshader0 = crt.glsl\n", encoding="utf-8")
        shown, folder = overlay_bar.prepare_shaders(
            str(preset), "gl", self.runtime, keep_strip=False)
        text = Path(shown).read_text(encoding="utf-8")
        self.assertNotIn(str(overlay_bar.MARGIN_SHADER["glsl"]), text)
        self.assertEqual(text, (Path(folder) / f"{overlay_bar.HIDDEN_PRESET}.glslp").read_text())


def _page_keys(path):
    """{page name: {key suffix: value}} for every page of a bar cfg."""
    names, keys = {}, {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        match = re.match(r'^overlay(\d+)_([a-z_]+) = "?([^"]*)"?$', line)
        if match:
            page, key, value = match.groups()
            if key == "name":
                names[page] = value
            keys.setdefault(page, {})[key] = value
    return {names[page]: values for page, values in keys.items()}


def _bar_bottom(aspect, desc_y, half_h, overlay_aspect=4.0 / 3.0, y_separation=True):
    """Where RetroArch 1.22.2 draws a descriptor's bottom edge, as a share of
    the window's height, under ``input_overlay_auto_scale``.

    ``input_overlay_parse_layout``: a window narrower than the overlay scales
    it to the width (``y_scale``) and, with auto y separation, sets
    ``y_separation``; ``input_overlay_scale`` then centres the box and moves
    every descriptor below the middle down by that much.
    """
    y_scale, separation = 1.0, 0.0
    if aspect <= overlay_aspect:
        y_scale = aspect / overlay_aspect
        if y_separation:
            separation = ((1.0 / y_scale) - 1.0) * 0.5
    mod_y = 0.5 + (0.0 - 0.5) * y_scale
    shift = separation if desc_y > 0.5 + 0.0001 else -separation if desc_y < 0.5 - 0.0001 else 0.0
    return mod_y + (desc_y + shift) * y_scale + half_h * y_scale


class ViewportReserveTests(unittest.TestCase):
    """Issue 1557: the pages tell our RetroArch how much to keep clear."""

    CFGS = (overlay_bar.OVERLAY_CFG, overlay_bar.TRANSLUCENT_CFG)

    def test_every_shown_page_reserves_the_strip_and_every_hidden_one_nothing(self):
        for cfg in self.CFGS:
            pages = _page_keys(cfg)
            self.assertEqual(len(pages), 64)
            for name, keys in pages.items():
                with self.subTest(cfg=cfg.name, page=name):
                    expected = overlay_bar.MARGIN if name.startswith("b") else 0.0
                    self.assertAlmostEqual(float(keys["viewport_reserve_bottom"]), expected, places=6)

    def test_the_key_fits_retroarchs_page_key_buffer(self):
        # The fork's fix widened task_overlay.c's conf_key to 64 bytes; the
        # longest page index the bar uses has to fit with its terminator.
        longest = max(f"overlay{page}_viewport_reserve_bottom" for page in range(64))
        self.assertLess(len(longest), 64)

    def test_every_page_anchors_the_bar_to_the_bottom_edge(self):
        for cfg in self.CFGS:
            for name, keys in _page_keys(cfg).items():
                with self.subTest(cfg=cfg.name, page=name):
                    self.assertEqual(keys["auto_y_separation"], "true")

    def test_a_narrow_window_keeps_the_bar_on_the_bottom_edge(self):
        # The study's 900x820 window, and narrower: the bar used to float up
        # over the picture. Landscape windows were already right.
        text = overlay_bar.OVERLAY_CFG.read_text(encoding="utf-8")
        strip = re.search(r'^overlay0_desc0 = "nul,[^,]+,([^,]+),rect,[^,]+,([^"]+)"', text, re.M)
        center, half_h = float(strip.group(1)), float(strip.group(2))
        for aspect in (900 / 820, 1.0, 9 / 16, 4 / 3, 16 / 9, 21 / 9):
            with self.subTest(aspect=round(aspect, 3)):
                self.assertAlmostEqual(_bar_bottom(aspect, center, half_h), 1.0, places=4)
        # What it was without the separation, in the study's window.
        self.assertLess(_bar_bottom(900 / 820, center, half_h, y_separation=False), 0.95)

    def test_the_bezel_pages_keep_the_reserve(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        staged = overlay_bar.stage_assets(Path(tmp.name) / "runtime")
        image = Path(tmp.name) / "frame.png"
        image.write_bytes(b"\x89PNG fake bezel")
        for translucent in (False, True):
            with self.subTest(translucent=translucent):
                source = staged / (overlay_bar.TRANSLUCENT_CFG if translucent else overlay_bar.OVERLAY_CFG).name
                bezel = overlay_bar.write_bezel_overlay(staged, image, translucent=translucent)
                for name, keys in _page_keys(bezel).items():
                    original = _page_keys(source)[name]
                    self.assertEqual(keys["viewport_reserve_bottom"], original["viewport_reserve_bottom"])
                    self.assertEqual(keys["auto_y_separation"], "true")

    def test_the_netplay_pages_keep_the_reserve(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        copy = Path(tmp.name) / "openemux-bar.cfg"
        copy.write_text(overlay_bar.OVERLAY_CFG.read_text(encoding="utf-8"), encoding="utf-8")
        for client in (False, True):
            with self.subTest(client=client):
                session = _page_keys(overlay_bar.write_netplay_overlay(copy, client=client))
                for name, keys in _page_keys(overlay_bar.OVERLAY_CFG).items():
                    self.assertEqual(session[name]["viewport_reserve_bottom"], keys["viewport_reserve_bottom"])


if __name__ == "__main__":
    unittest.main()


class BezelOverlayTests(unittest.TestCase):
    """The bezel drawn under every page of the bar (issue #507)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.staged = overlay_bar.stage_assets(Path(self._tmp.name) / "runtime")
        self.image = Path(self._tmp.name) / "frame.png"
        self.image.write_bytes(b"\x89PNG fake bezel")

    @staticmethod
    def values(path):
        out = {}
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.startswith("#"):
                key, value = (part.strip() for part in line.split("=", 1))
                out[key] = value.strip('"')
        return out

    def write(self, **kwargs):
        path = overlay_bar.write_bezel_overlay(self.staged, self.image, **kwargs)
        self.assertIsNotNone(path)
        return path

    def test_every_page_draws_the_bezel_first_and_keeps_its_own_descs(self):
        plain = self.values(self.staged / "openemux-bar.cfg")
        path = self.write()
        self.assertEqual(path, self.staged / overlay_bar.BEZEL_CFG_NAME)
        bezel = self.values(path)
        self.assertEqual((self.staged / "bezel.png").read_bytes(), self.image.read_bytes())
        for page in range(int(plain["overlays"])):
            descs = int(plain[f"overlay{page}_descs"])
            self.assertEqual(int(bezel[f"overlay{page}_descs"]), descs + 1)
            self.assertEqual(bezel[f"overlay{page}_desc0_overlay"], "bezel.png")
            self.assertTrue(bezel[f"overlay{page}_desc0"].startswith("nul,"))
            # No hitbox: the game keeps the mouse and the lightgun under it.
            self.assertEqual(bezel[f"overlay{page}_desc0_reach_x"], "0")
            self.assertEqual(bezel[f"overlay{page}_desc0_reach_y"], "0")
            for index in range(descs):
                for suffix in ("", "_overlay", "_next_target"):
                    old = plain.get(f"overlay{page}_desc{index}{suffix}")
                    self.assertEqual(bezel.get(f"overlay{page}_desc{index + 1}{suffix}"), old)
        self.assertEqual(bezel["overlays"], plain["overlays"])

    def geometry(self, values, page_name):
        page = next(key[len("overlay"):-len("_name")] for key, value in values.items()
                    if key.endswith("_name") and value == page_name)
        fields = values[f"overlay{page}_desc0"].split(",")
        return tuple(float(v) for v in (fields[1], fields[2], fields[4], fields[5]))

    def assertGeometry(self, actual, expected):
        for a, e in zip(actual, expected):
            self.assertAlmostEqual(a, e, places=4)

    def test_the_shown_pages_shrink_with_the_game_and_the_hidden_ones_do_not(self):
        values = self.values(self.write(margin_active=True))
        full = (0.5, 0.5, 2.0 / 3.0, 0.5)
        s = 1.0 - overlay_bar.MARGIN
        self.assertGeometry(self.geometry(values, "bpmfst"), (0.5, 0.5 * s, 2.0 / 3.0 * s, 0.5 * s))
        self.assertGeometry(self.geometry(values, "hpmfst"), full)

    def test_with_no_margin_every_page_frames_the_full_game(self):
        values = self.values(self.write(margin_active=False))
        self.assertGeometry(self.geometry(values, "bpmfst"), (0.5, 0.5, 2.0 / 3.0, 0.5))

    def test_the_translucent_bar_is_extended_and_shrinks_like_the_opaque_one(self):
        # Issue 1546: shown, the semi-transparent bar keeps the game above it,
        # so the bezel hugs the shrunk game there too; hidden, the full one.
        values = self.values(self.write(translucent=True, margin_active=True))
        s = 1.0 - overlay_bar.MARGIN
        self.assertGeometry(self.geometry(values, "bpmfst"), (0.5, 0.5 * s, 2.0 / 3.0 * s, 0.5 * s))
        self.assertGeometry(self.geometry(values, "hpmfst"), (0.5, 0.5, 2.0 / 3.0, 0.5))
        unshrunk = self.values(self.write(translucent=True, margin_active=False))
        self.assertGeometry(self.geometry(unshrunk, "bpmfst"), (0.5, 0.5, 2.0 / 3.0, 0.5))
        # Its own pages, with their own "show" button, one place further on.
        translucent = self.values(self.staged / "openemux-bar-translucent.cfg")
        key = next(k for k, v in translucent.items() if v == "btn_show_translucent.png")
        page, index = re.match(r"overlay(\d+)_desc(\d+)_overlay", key).groups()
        self.assertEqual(values[f"overlay{page}_desc{int(index) + 1}_overlay"],
                         "btn_show_translucent.png")

    def test_an_identical_image_is_not_copied_again(self):
        self.write()
        with patch.object(overlay_bar, "atomic_write_bytes") as write_bytes:
            self.write()
        write_bytes.assert_not_called()

    def test_a_bezel_that_cannot_be_read_falls_back_to_the_plain_bar(self):
        with self.assertLogs("openemux.core.overlay_bar", level="WARNING"):
            self.assertIsNone(
                overlay_bar.write_bezel_overlay(self.staged, Path(self._tmp.name) / "nope.png"))

    def test_the_launch_loads_the_bezel_pages_when_given(self):
        path = self.write()
        overrides = overlay_bar.runtime_overrides(self.staged, overlay_cfg=path)
        self.assertEqual(Path(overrides["input_overlay"].strip('"')), path)


class StaticEyeTests(unittest.TestCase):
    """The eye that only swaps pages, where the shader swap is no use (issue 1573)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.staged = overlay_bar.stage_assets(Path(self._tmp.name) / "runtime")

    def test_the_swap_is_kept_only_for_the_margin_pass(self):
        self.assertTrue(overlay_bar.swaps_shader("/pair", True))
        self.assertFalse(overlay_bar.swaps_shader("/pair", False))
        self.assertFalse(overlay_bar.swaps_shader(None, True))
        self.assertFalse(overlay_bar.swaps_shader(None, False))

    def test_every_bar_loses_only_the_shader_swap(self):
        for cfg in (overlay_bar.OVERLAY_CFG, overlay_bar.TRANSLUCENT_CFG):
            with self.subTest(cfg=cfg.name):
                source = self.staged / cfg.name
                out = overlay_bar.write_without_shader_swap(source)
                self.assertEqual(out, self.staged / overlay_bar.STATIC_CFG_NAME)
                text = out.read_text(encoding="utf-8")
                original = source.read_text(encoding="utf-8")
                self.assertIn("shader_next", original)
                self.assertNotIn("shader_next", text)
                # The eye still swaps pages, and nothing else moved: page
                # names, targets, images and the reserve are the same.
                self.assertEqual(text, original.replace("overlay_next|shader_next", "overlay_next"))
                self.assertEqual(_page_keys(out).keys(), _page_keys(source).keys())

    def test_the_bezel_and_netplay_bars_lose_it_too(self):
        image = Path(self._tmp.name) / "frame.png"
        image.write_bytes(b"\x89PNG fake bezel")
        bezel = overlay_bar.write_bezel_overlay(self.staged, image)
        netplay = overlay_bar.write_netplay_overlay(bezel, client=True)
        for source in (bezel, netplay):
            with self.subTest(source=source.name):
                text = overlay_bar.write_without_shader_swap(source).read_text(encoding="utf-8")
                self.assertNotIn("shader_next", text)
                self.assertIn("bezel.png", text)

    def test_a_shader_swap_alone_becomes_an_inert_button(self):
        source = Path(self._tmp.name) / "bar.cfg"
        source.write_text('overlay0_desc0 = "shader_next,0.5,0.5,rect,0.1,0.1"\n'
                          'overlay0_desc1 = "reset|shader_next,0.5,0.5,rect,0.1,0.1"\n',
                          encoding="utf-8")
        lines = overlay_bar.write_without_shader_swap(source).read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines, ['overlay0_desc0 = "nul,0.5,0.5,rect,0.1,0.1"',
                                 'overlay0_desc1 = "reset,0.5,0.5,rect,0.1,0.1"'])

    def test_an_unreadable_bar_is_left_as_it_was(self):
        with self.assertLogs("openemux.core.overlay_bar", level="WARNING"):
            self.assertIsNone(overlay_bar.write_without_shader_swap(Path(self._tmp.name) / "none.cfg"))


class ScreenLayoutBarTests(unittest.TestCase):
    """Issue 1574: the DS and 3DS bar, with the "Screen layout" button."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.staged = overlay_bar.stage_assets(Path(self._tmp.name) / "runtime")

    values = staticmethod(BezelOverlayTests.values)

    def test_the_dual_bar_is_the_plain_one_with_the_layout_button_on_every_shown_page(self):
        for plain_cfg, dual_cfg in ((overlay_bar.OVERLAY_CFG, overlay_bar.DUAL_CFG),
                                    (overlay_bar.TRANSLUCENT_CFG, overlay_bar.DUAL_TRANSLUCENT_CFG)):
            with self.subTest(cfg=dual_cfg.name):
                plain, dual = self.values(plain_cfg), self.values(dual_cfg)
                self.assertEqual(dual["overlays"], plain["overlays"])
                for page in range(int(plain["overlays"])):
                    actions = [value.split(",")[0] for key, value in dual.items()
                               if re.fullmatch(rf"overlay{page}_desc\d+", key)]
                    shown = dual[f"overlay{page}_name"].startswith("b")
                    self.assertEqual(actions.count("screen_layout_next"), 1 if shown else 0)
                    self.assertEqual(len(actions), int(plain[f"overlay{page}_descs"]) + (1 if shown else 0))
        self.assertNotIn("screen_layout_next", overlay_bar.OVERLAY_CFG.read_text(encoding="utf-8"))
        self.assertTrue((overlay_bar.OVERLAY_DIR / "btn_layout.png").is_file())

    def test_it_is_staged_with_the_rest(self):
        self.assertEqual(overlay_bar.dual_cfg(self.staged), self.staged / "openemux-bar-dual.cfg")
        self.assertTrue(overlay_bar.dual_cfg(self.staged).is_file())
        self.assertEqual(overlay_bar.dual_cfg(self.staged, translucent=True),
                         self.staged / "openemux-bar-dual-translucent.cfg")

    def test_the_layouts_are_listed_in_the_cores_own_options(self):
        listed = overlay_bar.screen_layouts_override("desmume_libretro.so", "NDS")["openemux_screen_layouts"]
        self.assertEqual(listed.strip('"').split("|"), [
            "desmume_screens_layout=top/bottom",
            "desmume_screens_layout=left/right",
            "desmume_screens_layout=top only",
            "desmume_screens_layout=bottom only",
            "desmume_screens_layout=hybrid/top;desmume_hybrid_showboth_screens=disabled",
            "desmume_screens_layout=hybrid/bottom;desmume_hybrid_showboth_screens=disabled",
        ])
        azahar = overlay_bar.screen_layouts_override("azahar_libretro.so", "N3DS")["openemux_screen_layouts"]
        self.assertIn("|citra_layout_option=large_screen;citra_swap_screen=Bottom", azahar)
        self.assertTrue(azahar.startswith('"citra_layout_option=default;citra_swap_screen=Top|'))
        # Citra's own spellings (issue 1574), with spaces and a comma.
        citra = overlay_bar.screen_layouts_override("citra_libretro.so", "N3DS")["openemux_screen_layouts"]
        self.assertEqual(citra.strip('"').split("|"), [
            "citra_layout_option=Default Top-Bottom Screen;citra_swap_screen=Top",
            "citra_layout_option=Side by Side;citra_swap_screen=Top",
            "citra_layout_option=Single Screen Only;citra_swap_screen=Top",
            "citra_layout_option=Single Screen Only;citra_swap_screen=Bottom",
            "citra_layout_option=Large Screen, Small Screen;citra_swap_screen=Top",
            "citra_layout_option=Large Screen, Small Screen;citra_swap_screen=Bottom",
        ])

    def test_no_list_for_a_core_without_a_layout(self):
        self.assertEqual(overlay_bar.screen_layouts_override("mgba_libretro.so", "GBA"), {})
        # A core with no layout on purpose (issue 1587).
        self.assertEqual(overlay_bar.screen_layouts_override("panda3ds_libretro.so", "N3DS"), {})

    def test_a_bezel_goes_under_the_dual_bar_too(self):
        image = Path(self._tmp.name) / "frame.png"
        image.write_bytes(b"\x89PNG fake bezel")
        path = overlay_bar.write_bezel_overlay(self.staged, image, source=overlay_bar.dual_cfg(self.staged))
        text = path.read_text(encoding="utf-8")
        self.assertIn("screen_layout_next", text)
        self.assertIn("bezel.png", text)
