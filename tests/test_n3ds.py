"""The Nintendo 3DS, played with Azahar (issue 1392), outside the UI."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from openemux.core import (
    archives,
    bezels,
    big_picture_shelf,
    bios_catalog,
    cartridge_render,
    cheats,
    cheevos_hash,
    core_options,
    file_types,
    netplay,
    overlay_bar,
    retroarch_log,
    save_history,
    screenscraper,
    shaders,
)
from openemux.core.core_options import CoreOptionsStore
from openemux.core.input_actions import ANALOG_STICK_CONSOLES, RIGHT_STICK_CONSOLES, get_actions_for_console
from openemux.core.input_profiles import ANALOG_NATIVE_CONSOLES
from openemux.core.library_layout import console_for_folder_name
from openemux.core.platform import CORE_SUFFIX, normalize_core_filename
from openemux.core.retroarch_launcher import REWIND_HEAVY_SYSTEMS, RetroArchLauncher
from openemux.core.scanner import RomScanner
from openemux.core.systems import (
    curated_core_filenames,
    get_runtime_core_candidates,
    get_supported_extensions,
    get_system_display_name,
    get_thumbnail_system,
    resolve_system_id,
)
from tests.test_retroarch_launcher import _close_log, _DummyConfig

AZAHAR = f"azahar_libretro{CORE_SUFFIX}"
LAYOUT = "citra_layout_option"


class TheEntryTests(unittest.TestCase):
    def test_the_entry(self):
        for name in ("N3DS", "n3ds", "3ds", "3DS", "nintendo3ds"):
            self.assertEqual(resolve_system_id(name), "N3DS", name)
        self.assertEqual(get_system_display_name("N3DS"), "Nintendo 3DS")
        self.assertEqual(
            get_supported_extensions("N3DS"),
            [".3ds", ".cci", ".cxi", ".3dsx", ".zcci", ".zcxi", ".z3dsx"],
        )
        self.assertEqual(get_thumbnail_system("N3DS"), "Nintendo - Nintendo 3DS")

    def test_azahar_is_the_only_core_and_comes_with_the_others(self):
        azahar = normalize_core_filename("azahar_libretro.so")
        self.assertEqual(get_runtime_core_candidates("N3DS"), [azahar])
        self.assertIn(azahar, curated_core_filenames())

    def test_the_usual_folder_names_are_the_3ds(self):
        for name in ("3DS", "N3DS", "n3ds", "Nintendo 3DS", "nintendo_3ds", "Nintendo 3DS Family"):
            self.assertEqual(console_for_folder_name(name), "N3DS", name)
        self.assertEqual(console_for_folder_name("Nintendo DS"), "NDS")

    def test_placeholders_are_scanned_and_installers_and_parts_are_not(self):
        for folder in ("3DS", "Nintendo 3DS"):
            with self.subTest(folder=folder), TemporaryDirectory() as tmp:
                games = Path(tmp) / folder
                games.mkdir()
                for name in ("One.3ds", "Two.cci", "No.cia", "No.app", "No.elf", "No.axf", "No.bcci"):
                    (games / name).write_bytes(b"placeholder")
                found = RomScanner(tmp).scan_console("N3DS")
                self.assertEqual(sorted(Path(rom["path"]).name for rom in found), ["One.3ds", "Two.cci"])
                self.assertEqual({rom["console"] for rom in found}, {"N3DS"})


class TheRulesOfTheConsoleTests(unittest.TestCase):
    """Every rule the DS has, decided for the 3DS."""

    def test_the_rules_it_shares_with_the_ds(self):
        self.assertFalse(overlay_bar.keeps_strip("N3DS"))
        self.assertIn("N3DS", REWIND_HEAVY_SYSTEMS)
        self.assertNotIn("N3DS", bezels.BEZEL_CONSOLES)
        # Not the DS's dot grid: the 3DS starts with no shader (issue 1549).
        self.assertEqual(shaders.resolve_default_shader_id("N3DS"), shaders.DISABLED_SHADER_ID)

    def test_what_is_off(self):
        self.assertFalse(netplay.console_allowed("N3DS"))
        self.assertNotIn("N3DS", cheevos_hash.RA_CONSOLE_IDS)
        self.assertFalse(cheats.offered("N3DS"))
        self.assertFalse(cheats.offered("3ds"))
        self.assertTrue(cheats.offered("NDS"))
        # Not a file of it is asked for, named or looked for.
        self.assertEqual(bios_catalog.get_required_for_core("N3DS", AZAHAR), [])
        self.assertEqual(bios_catalog.get_optional_for_core("N3DS", AZAHAR), [])

    def test_its_place_on_the_shelf_and_in_screenscraper(self):
        self.assertEqual(big_picture_shelf.short_name("N3DS"), "3DS")
        self.assertEqual(big_picture_shelf.shelf_color("N3DS"), "#3A5A8A")
        self.assertEqual(screenscraper.SYSTEM_ID_MAP["N3DS"], 17)

    def test_a_zip_is_extracted_on_import(self):
        self.assertFalse(archives.loads_archives_natively("N3DS"))

    def test_the_controls(self):
        actions = get_actions_for_console("N3DS")
        for action in ("up", "a", "b", "x", "y", "l1", "r1", "l2", "r2", "r3", "start", "select", "l_up", "r_up"):
            self.assertIn(action, actions)
        # Azahar's Home / swap screens.
        self.assertNotIn("l3", actions)
        for consoles in (ANALOG_STICK_CONSOLES, RIGHT_STICK_CONSOLES, ANALOG_NATIVE_CONSOLES):
            self.assertIn("N3DS", consoles)

    def test_the_file_types(self):
        for ext in get_supported_extensions("N3DS"):
            self.assertTrue(file_types.REGISTERED[ext].startswith("application/x-nintendo-3ds-"), ext)
        self.assertNotIn("image/x-3ds", file_types.mime_types())

    def test_the_frame_comes_in_every_color_and_see_through(self):
        self.assertEqual(
            cartridge_render.frame_colors_for("N3DS"), cartridge_render.frame_colors_for("NDS"))
        self.assertTrue(cartridge_render.supports_see_through("N3DS"))


class TheCoreOptionsTests(unittest.TestCase):
    def test_the_layouts_are_the_dss_six(self):
        option = core_options.screen_layout_option(AZAHAR, "N3DS")
        desmume = core_options.screen_layout_option("desmume_libretro.so", "NDS")
        self.assertEqual(option.key, LAYOUT)
        self.assertEqual(option.label_key, desmume.label_key)
        self.assertEqual(
            [core_options.value_label(v, option, str) for v in option.values],
            [core_options.value_label(v, desmume, str) for v in desmume.values],
        )

    def test_one_screen_is_two_of_the_cores_options(self):
        self.assertEqual(
            core_options.expand(AZAHAR, {LAYOUT: "top_only"}, "N3DS"),
            {LAYOUT: "single_screen", "citra_swap_screen": "Top"},
        )
        self.assertEqual(
            core_options.expand(AZAHAR, {LAYOUT: "bottom_only"}, "N3DS"),
            {LAYOUT: "single_screen", "citra_swap_screen": "Bottom"},
        )

    def test_a_large_screen_is_two_of_the_cores_options(self):
        self.assertEqual(
            core_options.expand(AZAHAR, {LAYOUT: "large_top"}, "N3DS"),
            {LAYOUT: "large_screen", "citra_swap_screen": "Top"},
        )
        self.assertEqual(
            core_options.expand(AZAHAR, {LAYOUT: "large_bottom"}, "N3DS"),
            {LAYOUT: "large_screen", "citra_swap_screen": "Bottom"},
        )

    def test_collapse_reads_the_layout_back(self):
        option = core_options.screen_layout_option(AZAHAR, "N3DS")
        self.assertEqual(core_options.collapse(option, {LAYOUT: "single_screen", "citra_swap_screen": "Top"}), "top_only")
        self.assertEqual(
            core_options.collapse(option, {LAYOUT: "large_screen", "citra_swap_screen": "Bottom"}), "large_bottom")
        # Azahar swaps the stacked layout too: bottom over top is none of ours.
        self.assertEqual(core_options.collapse(option, {LAYOUT: "default", "citra_swap_screen": "Top"}), "default")
        self.assertIsNone(core_options.collapse(option, {LAYOUT: "default", "citra_swap_screen": "Bottom"}))

    def test_every_other_choice_is_written_as_it_is(self):
        chosen = {"citra_graphics_api": "OpenGL"}
        self.assertEqual(core_options.expand(AZAHAR, chosen, "N3DS"), chosen)
        # Every layout puts the swap back, side by side included.
        self.assertEqual(core_options.expand(AZAHAR, {LAYOUT: "side_by_side"}, "N3DS"),
                         {LAYOUT: "side_by_side", "citra_swap_screen": "Top"})
        chosen = {"desmume_screens_layout": "top only"}
        self.assertEqual(core_options.expand("desmume_libretro.so", chosen, "NDS"), chosen)

    def test_it_draws_with_opengl_and_is_found_by_its_folder(self):
        self.assertEqual(core_options.fixed_options(AZAHAR, "N3DS"), {"citra_graphics_api": "OpenGL"})
        self.assertEqual(core_options.options_folder(AZAHAR), "Azahar")


class TheLaunchTests(unittest.TestCase):
    def setUp(self):
        self._dir = TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.base = Path(self._dir.name)
        for patcher in (
            patch("openemux.core.retroarch_launcher.IS_WINDOWS", False),
            patch("openemux.core.retroarch_launcher.IS_MACOS", False),
            patch.dict("openemux.core.retroarch_launcher.os.environ", {}, clear=True),
            patch.object(Path, "home", classmethod(lambda _cls: self.base)),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _launcher(self, layout=None):
        cfg = _DummyConfig(self.base, self.base / "retroarch", self.base / AZAHAR)
        cfg.core_options = CoreOptionsStore(self.base / "core_options.config")
        if layout is not None:
            cfg.core_options.set_for_console("N3DS", AZAHAR, LAYOUT, layout)
        return RetroArchLauncher(self.base, cfg)

    def _user_opt(self, name, text):
        opt = self.base / ".config" / "retroarch" / "config" / name / f"{name}.opt"
        opt.parent.mkdir(parents=True)
        opt.write_text(text, encoding="utf-8")

    def _options(self, layout=None):
        path = self._launcher(layout)._write_core_options("N3DS", AZAHAR, self._runtime(), "stamp")
        return core_options.read_options_file(path)

    def _runtime(self):
        runtime = self.base / "runtime"
        runtime.mkdir(exist_ok=True)
        return runtime

    def test_every_launch_says_opengl_and_mouse_touch(self):
        self.assertEqual(
            self._options(), {"citra_enable_mouse_touchscreen": "enabled", "citra_graphics_api": "OpenGL"})

    def test_the_bottom_screen_alone_reaches_the_core(self):
        written = self._options("bottom_only")
        self.assertEqual(written[LAYOUT], "single_screen")
        self.assertEqual(written["citra_swap_screen"], "Bottom")

    def test_what_the_user_set_in_retroarch_stays_under_ours(self):
        self._user_opt("Azahar", f'{LAYOUT} = "default"\ncitra_resolution_factor = "3"\n'
                                 'citra_graphics_api = "Vulkan"\ncitra_enable_mouse_touchscreen = "disabled"\n')
        # A Citra fork with the same keys, whose folder sorts first.
        self._user_opt("Aaa", f'{LAYOUT} = "default"\ncitra_resolution_factor = "9"\n')
        written = self._options("side_by_side")
        self.assertEqual(written["citra_resolution_factor"], "3")
        self.assertEqual(written[LAYOUT], "side_by_side")
        self.assertEqual(written["citra_graphics_api"], "OpenGL")
        self.assertEqual(written["citra_enable_mouse_touchscreen"], "disabled")

    def test_the_command_runs_azahar_on_the_opengl_core_driver(self):
        launcher = self._launcher()
        for name in ("retroarch", AZAHAR):
            (self.base / name).write_text("", encoding="utf-8")
        # What the buildbot's .info for the core says.
        (self.base / AZAHAR).with_suffix(".info").write_text(
            'required_hw_api = "OpenGL Core >= 3.3"\n', encoding="utf-8")
        with patch("openemux.core.retroarch_launcher.subprocess.Popen") as popen:
            popen.return_value = Mock()
            proc, error = launcher.launch_process("/tmp/Game.3ds", "N3DS")
            _close_log(proc)
            cmd = popen.call_args[0][0]
        self.assertIsNone(error)
        self.assertIn(str(self.base / AZAHAR), cmd)
        self.assertIn("/tmp/Game.3ds", cmd)
        override = Path(cmd[cmd.index("--appendconfig") + 1]).read_text(encoding="utf-8")
        self.assertIn('video_driver = "glcore"', override)
        self.assertIn("core_options_path", override)


class TheSavesTests(unittest.TestCase):
    """Azahar saves on an emulated SD card beside the games."""

    def test_the_sd_card_is_a_shared_set_without_what_is_installed_on_it(self):
        with TemporaryDirectory() as tmp:
            games = Path(tmp) / "N3DS"
            ids = "0" * 32 + "/" + "0" * 32
            title = f"{ids}/title/00040000/00000100"
            wanted = [
                f"{ids}/extdata/00000000/00000100/user/more.bin",
                # A game may name a folder of its own save "content".
                f"{title}/data/00000001/content/slot",
                f"{title}/data/00000001/save.bin",
            ]
            card = games / "Azahar" / "sdmc" / "Nintendo 3DS"
            for name in wanted + [f"{title}/content/00000000.app"]:
                (card / name).parent.mkdir(parents=True, exist_ok=True)
                (card / name).write_bytes(b"x")
            nand = games / "Azahar" / "nand" / "data"
            nand.mkdir(parents=True)
            (nand / "system.dat").write_bytes(b"x")
            game, shared = save_history.save_sets_for_rom(games / "Game.3ds", "N3DS")
            self.assertEqual(shared.kind, save_history.KIND_SHARED)
            self.assertEqual(sorted(shared.files()), sorted(wanted))
            self.assertEqual(game.files(), {})


class TheFileItCannotOpenTests(unittest.TestCase):
    """What Azahar logs about an encrypted dump or a file that is no game."""

    def _key(self, text):
        with TemporaryDirectory() as tmp:
            log = Path(tmp) / "launch.log"
            log.write_text(text, encoding="utf-8")
            return retroarch_log.read_dump_problem_key(log)

    def test_the_cores_wordings(self):
        for said in (
            "Failed to load ROM metadata.",
            "This ROM is encrypted and must be decrypted before use with Azahar.",
            "The game that you are trying to load must be decrypted before being used with Azahar.",
            "Error while loading ROM: The ROM format is not supported.",
            "Failed to obtain loader for the specified ROM.",
        ):
            with self.subTest(said=said):
                self.assertEqual(
                    self._key(f"[INFO] [Environ] SET_MESSAGE: {said}\n"), "launch_failure.needs_decrypted_dump")

    def test_another_failure_is_not_blamed_on_the_file(self):
        for said in ("Failed to load ROM!", "Failed to determine system mode!"):
            self.assertIsNone(self._key(f"[libretro ERROR] {said}\n[ERROR] [Content] Failed to load content.\n"))

    def test_no_log_says_nothing(self):
        self.assertIsNone(retroarch_log.read_dump_problem_key(None))
        self.assertIsNone(retroarch_log.read_dump_problem_key("/nowhere/launch.log"))


if __name__ == "__main__":
    unittest.main()
