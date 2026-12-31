"""The seven concerns that make up a launch's ``--appendconfig`` file.

`_write_runtime_override` assembled all of them inline: bindings for five
device slots, stock-hotkey conflicts, analog modes, controller types, tuning,
turbo, notifications, the BIOS directory, shaders, the command channel, the audio
driver, save states and the window overrides -- 170 lines, each block carrying
its own comment saying which concern it was, which is structure standing in
for a name (issue #238).

They are helpers returning dicts now, and each can be asked its own question.
The existing tests in `test_retroarch_launcher.py` go through the writer and
read the file back; these go at the pieces directly, which is how the window
block -- the one that heals what the old game window leaked into users'
`retroarch.cfg` -- gets a test of its own rather than being read out of an
assembled file.
"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from openemux.core import retroarch_command, retroarch_launcher, system_packs, video_driver
from openemux.core.retroarch_launcher import RetroArchLauncher
from openemux.core.platform import cfg_path
from tests.test_retroarch_launcher import _DummyConfig
from tests.test_gc_ipl import NTSC_1_0, forged_dump

from tests.platform_marks import pin_not_macos

# Written as "IS_WINDOWS False means Linux"; macOS has its own tests.
setUpModule, tearDownModule = pin_not_macos("openemux.core.video_driver", "openemux.core.retroarch_launcher", "openemux.core.platform")


def _launcher(tmp="/tmp/openemux-test", **config_attrs):
    config = _DummyConfig(Path(tmp), "/usr/bin/retroarch", "/cores/core.so")
    for key, value in config_attrs.items():
        setattr(config, key, value)
    return RetroArchLauncher("/project", config), config


class TheShaderPieceTests(unittest.TestCase):
    def test_a_chosen_shader_is_named_and_switched_on(self):
        overrides = RetroArchLauncher._shader_overrides("/shaders/crt.slangp", True)
        self.assertEqual(overrides["video_shader_enable"], '"true"')
        self.assertIn("crt.slangp", overrides["video_shader"])

    def test_no_shader_says_so_rather_than_staying_quiet(self):
        # Silence would leave whatever the user's retroarch.cfg had turned on.
        overrides = RetroArchLauncher._shader_overrides(None, False)
        self.assertEqual(overrides, {"video_shader_enable": '"false"'})

    def test_a_path_with_the_switch_off_is_still_off(self):
        overrides = RetroArchLauncher._shader_overrides("/shaders/crt.slangp", False)
        self.assertEqual(overrides, {"video_shader_enable": '"false"'})
        self.assertNotIn("video_shader", overrides)


class TheSaveStatePieceTests(unittest.TestCase):
    def test_states_land_in_the_directory_they_are_given(self):
        overrides = RetroArchLauncher._savestate_overrides(Path("/states/SFC"), None)
        self.assertIn("/states/SFC", overrides["savestate_directory"])
        self.assertEqual(overrides["savestate_thumbnail_enable"], '"true"')

    def test_a_launch_with_no_slot_starts_on_zero(self):
        overrides = RetroArchLauncher._savestate_overrides(Path("/states/SFC"), None)
        self.assertEqual(overrides["state_slot"], '"0"')

    def test_a_play_from_this_state_launch_names_its_slot(self):
        overrides = RetroArchLauncher._savestate_overrides(Path("/states/SFC"), 3)
        self.assertEqual(overrides["state_slot"], '"3"')


class TheScreenshotPieceTests(unittest.TestCase):
    """Screenshots in OpenEmux's own tree, named after the game (issue 1133)."""

    def test_screenshots_land_in_the_directory_they_are_given(self):
        overrides = RetroArchLauncher._screenshot_overrides(Path("/screenshots/SFC"))
        self.assertIn("/screenshots/SFC", overrides["screenshot_directory"])

    def test_the_users_own_sorting_and_naming_are_overridden(self):
        overrides = RetroArchLauncher._screenshot_overrides(Path("/screenshots/SFC"))
        self.assertEqual(overrides["sort_screenshots_by_content_enable"], '"false"')
        self.assertEqual(overrides["screenshots_in_content_dir"], '"false"')
        self.assertEqual(overrides["auto_screenshot_filename"], '"true"')


class TheWindowPieceTests(unittest.TestCase):
    """RetroArch's own window, healed of what the game window leaked (#469)."""

    def _overrides(self, display):
        env = {"DISPLAY": display} if display else {}
        with patch.dict(retroarch_launcher.os.environ, env, clear=True), patch.object(
            retroarch_launcher, "IS_WINDOWS", False
        ):
            return RetroArchLauncher._window_overrides()

    def test_it_writes_retroarchs_defaults_back(self):
        # Stated rather than left alone: it heals a config an earlier version
        # already polluted -- borderless, and never pausing on focus loss.
        overrides = self._overrides(":0")
        self.assertEqual(overrides["video_window_show_decorations"], '"true"')
        self.assertEqual(overrides["pause_nonactive"], '"true"')

    def test_the_fullscreen_hotkey_is_left_to_the_profile(self):
        # The game window unbound it while it wrapped the game; the input
        # profile's own binding is what wins now.
        self.assertNotIn("input_toggle_fullscreen", self._overrides(":0"))

    def test_on_x11_the_context_is_probed_and_the_mouse_comes_from_x(self):
        overrides = self._overrides(":0")
        # Empty means "probe". Naming a context the build lacks would leave
        # the game with no video at all.
        self.assertEqual(overrides["video_context_driver"], '""')
        self.assertEqual(overrides["input_driver"], '"x"')

    def test_without_x_nothing_about_the_backend_is_imposed(self):
        overrides = self._overrides(None)
        self.assertNotIn("video_context_driver", overrides)
        self.assertNotIn("input_driver", overrides)
        self.assertEqual(overrides["log_to_file"], '"false"')


class TheSessionPieceTests(unittest.TestCase):
    def test_outside_windows_the_channel_is_stdin_and_udp_is_off(self):
        # Off rather than unset: a user's retroarch.cfg may have it on, and
        # RetroArch binds that socket on every interface.
        launcher, _config = _launcher()
        with patch.object(retroarch_command, "IS_WINDOWS", False):
            overrides = launcher._session_overrides(54321)
        self.assertEqual(overrides["stdin_cmd_enable"], '"true"')
        self.assertEqual(overrides["network_cmd_enable"], '"false"')
        self.assertNotIn("network_cmd_port", overrides)

    def test_on_windows_the_command_channel_is_on_and_on_the_given_port(self):
        launcher, _config = _launcher()
        with patch.object(retroarch_command, "IS_WINDOWS", True):
            overrides = launcher._session_overrides(54321)
        self.assertEqual(overrides["network_cmd_enable"], '"true"')
        self.assertEqual(overrides["network_cmd_port"], '"54321"')
        self.assertNotIn("stdin_cmd_enable", overrides)

    def test_no_port_falls_back_to_the_configured_one(self):
        launcher, _config = _launcher()
        with patch.object(retroarch_command, "IS_WINDOWS", True):
            overrides = launcher._session_overrides(None)
        self.assertEqual(overrides["network_cmd_port"], '"55355"')

    def test_nothing_this_launch_imposes_is_written_back(self):
        # The whole reason the embed overrides used to escape into the user's
        # own retroarch.cfg.
        launcher, _config = _launcher()
        self.assertEqual(launcher._session_overrides(None)["config_save_on_exit"], '"false"')

    def test_a_single_quit_datagram_is_enough(self):
        launcher, _config = _launcher()
        self.assertEqual(launcher._session_overrides(None)["quit_press_twice"], '"false"')


class TheAudioPieceTests(unittest.TestCase):
    def setUp(self):
        # The same method names the video driver, which on Windows it always
        # does (issue #366); these are about the audio half alone.
        patcher = patch.object(video_driver, "IS_WINDOWS", False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_inheriting_writes_nothing(self):
        launcher, _config = _launcher(audio_driver="inherit")
        self.assertEqual(launcher._av_overrides(), {})

    def test_a_chosen_driver_is_named(self):
        launcher, _config = _launcher(audio_driver="pulse")
        self.assertEqual(launcher._av_overrides(), {"audio_driver": '"pulse"'})


class TheBiosPieceTests(unittest.TestCase):
    def test_a_core_that_needs_no_bios_gets_no_system_directory(self):
        launcher, _config = _launcher()
        self.assertEqual(launcher._bios_overrides("SFC", "snes9x_libretro.so"), {})

    def test_a_launch_with_no_core_chosen_gets_none_either(self):
        launcher, _config = _launcher()
        self.assertEqual(launcher._bios_overrides("PS", None), {})

    def _bios_launcher(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return _launcher(tmp.name)

    def _expected(self, config, console):
        return {"system_directory": f'"{cfg_path(config.get_console_bios_dir(console))}"'}

    def test_a_core_with_a_required_bios_gets_the_console_folder(self):
        launcher, config = self._bios_launcher()
        self.assertEqual(
            launcher._bios_overrides("PS", "mednafen_psx_libretro.so"), self._expected(config, "PS")
        )

    def test_a_core_with_only_optional_bios_gets_the_console_folder_too(self):
        # Issue 1156: the DS firmware and the Master System and Game Gear
        # boot ROMs are optional, and the core only finds them there.
        launcher, config = self._bios_launcher()
        for console, core in (
            ("NDS", "desmume_libretro.so"),
            ("NDS", "melonds_libretro.so"),
            ("SMS", "gearsystem_libretro.so"),
            ("GG", "gearsystem_libretro.so"),
        ):
            with self.subTest(console=console, core=core):
                self.assertEqual(launcher._bios_overrides(console, core), self._expected(config, console))

    def test_the_folder_is_made_when_the_console_has_none_yet(self):
        # RetroArch drops a system_directory that does not exist.
        launcher, config = self._bios_launcher()
        self.assertFalse(config.get_console_bios_dir("NDS").exists())
        launcher._bios_overrides("NDS", "melonds_libretro.so")
        self.assertTrue(config.get_console_bios_dir("NDS").is_dir())

    def test_a_folder_that_cannot_be_made_is_still_passed(self):
        launcher, config = self._bios_launcher()
        with patch.object(Path, "mkdir", side_effect=PermissionError("read-only")):
            with self.assertLogs("openemux.core.retroarch_launcher", "WARNING"):
                overrides = launcher._bios_overrides("NDS", "melonds_libretro.so")
        self.assertEqual(overrides, self._expected(config, "NDS"))

    def test_a_core_the_optional_file_is_not_for_gets_none(self):
        launcher, _config = _launcher()
        self.assertEqual(launcher._bios_overrides("SMS", "genesis_plus_gx_libretro.so"), {})

    def test_dolphin_keeps_its_own_system_folder(self):
        # It reads IPL.bin from dolphin-emu/Sys/GC/<region>/, not from the
        # top of the folder, and keeps its Sys data there (issue 1156).
        launcher, _config = _launcher()
        self.assertEqual(launcher._bios_overrides("GC", "dolphin_libretro.so"), {})


class TheGameCubeIplPieceTests(unittest.TestCase):
    """An imported IPL.bin reaches Dolphin (issue 1163)."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.launcher, self.config = _launcher(tmp.name)
        self.user_cfg = Path(tmp.name) / "retroarch" / "retroarch.cfg"
        patcher = patch.object(RetroArchLauncher, "_user_retroarch_cfg", return_value=self.user_cfg)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.sys_gc = self.user_cfg.parent / "system" / "dolphin-emu" / "Sys" / "GC"
        bios = self.config.get_console_bios_dir("GC")
        bios.mkdir(parents=True)
        (bios / "IPL.bin").write_bytes(forged_dump(NTSC_1_0))

    def options(self, console="GC", core="dolphin_libretro.so", netplay=None):
        return self.launcher._gc_ipl_options(console, core, ["/usr/bin/retroarch"], netplay)

    def test_dolphin_gets_the_ipl_in_its_sys_folder_and_the_skip_off(self):
        with self.assertLogs("openemux.core.gc_ipl", "INFO"):
            self.assertEqual(self.options(), {"dolphin_skip_gc_bios": "disabled"})
        self.assertTrue((self.sys_gc / "USA" / "IPL.bin").is_file())
        self.assertTrue((self.sys_gc / "JAP" / "IPL.bin").is_file())

    def test_nothing_for_another_console_core_or_netplay(self):
        for kwargs in ({"console": "WII"}, {"core": "other_libretro.so"}, {"netplay": object()}):
            with self.subTest(**{key: str(value) for key, value in kwargs.items()}):
                self.assertEqual(self.options(**kwargs), {})
        self.assertFalse(self.sys_gc.exists())

    def test_the_skip_reaches_the_core_options_file(self):
        with self.assertLogs("openemux.core.gc_ipl", "INFO"):
            path = self.launcher._write_runtime_override(
                "GC", core_filename="dolphin_libretro.so", rom_path="/games/GC/Game (USA).rvz",
            )
        text = Path(path).read_text(encoding="utf-8")
        options = Path(self.launcher.last_runtime_overrides["core_options_path"].strip('"'))
        self.assertIn('dolphin_skip_gc_bios = "disabled"', options.read_text(encoding="utf-8"))
        # Dolphin's system folder is still RetroArch's own.
        self.assertNotIn("system_directory", text)

    def test_with_no_ipl_the_skip_stays_the_cores(self):
        (self.config.get_console_bios_dir("GC") / "IPL.bin").unlink()
        with self.assertLogs("openemux.core.gc_ipl", "INFO"):
            self.launcher._write_runtime_override("GC", core_filename="dolphin_libretro.so")
        # The options file is still written, for dolphin's single thread
        # (issue 1513), but it says nothing about the IPL.
        options = Path(self.launcher.last_runtime_overrides["core_options_path"].strip('"'))
        text = options.read_text(encoding="utf-8")
        self.assertNotIn("dolphin_skip_gc_bios", text)
        self.assertIn('dolphin_main_cpu_thread = "disabled"', text)
        self.assertFalse(self.sys_gc.exists())


class TheRetroArchSystemFolderTests(unittest.TestCase):
    """Where the launched RetroArch's system folder is (issue 1163)."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.launcher, self.config = _launcher(tmp.name)
        self.user_cfg = Path(tmp.name) / "support" / "config" / "retroarch.cfg"
        self.user_cfg.parent.mkdir(parents=True)
        patcher = patch.object(RetroArchLauncher, "_user_retroarch_cfg", return_value=self.user_cfg)
        patcher.start()
        self.addCleanup(patcher.stop)

    def system_dir(self, value=None, prefix=("/opt/ra/retroarch",)):
        if value is not None:
            self.user_cfg.write_text(f'system_directory = "{value}"\n', encoding="utf-8")
        return self.launcher._retroarch_system_dir(list(prefix))

    def test_no_setting_is_the_folder_beside_the_config(self):
        self.assertEqual(self.system_dir(), self.user_cfg.parent / "system")

    def test_default_is_the_same(self):
        self.assertEqual(self.system_dir("default"), self.user_cfg.parent / "system")

    def test_on_macos_system_sits_beside_config(self):
        with patch.object(retroarch_launcher, "IS_MACOS", True):
            self.assertEqual(self.system_dir(), self.user_cfg.parent.parent / "system")

    def test_a_set_folder_is_used(self):
        self.assertEqual(self.system_dir("/data/bios"), Path("/data/bios"))

    def test_the_home_folder_is_expanded(self):
        self.assertEqual(self.system_dir("~/ra/system"), Path.home() / "ra" / "system")

    def test_a_folder_relative_to_the_executable(self):
        self.assertEqual(self.system_dir(":/system"), Path("/opt/ra/system"))

    def test_with_no_executable_a_relative_folder_is_taken_as_written(self):
        self.assertEqual(self.system_dir(":/system", prefix=()), Path(":/system"))


class ThePPSSPPSystemFilesPieceTests(unittest.TestCase):
    """PPSSPP's system files reach the folder the core reads (issue 1359)."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.launcher, self.config = _launcher(tmp.name)
        self.user_cfg = Path(tmp.name) / "retroarch" / "retroarch.cfg"
        patcher = patch.object(RetroArchLauncher, "_user_retroarch_cfg", return_value=self.user_cfg)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.target = self.user_cfg.parent / "system" / "PPSSPP"
        pack = system_packs.pack_dir(self.config.get_runtime_dir(), system_packs.PPSSPP)
        pack.mkdir(parents=True)
        for name in system_packs.PPSSPP.required:
            (pack / name).write_bytes(b"x")
        system_packs.write_stamp(pack, "a" * 64)

    def place(self, console="PSP", core="ppsspp_libretro.so"):
        return self.launcher._place_system_pack(console, core, ["/usr/bin/retroarch"])

    def test_the_pack_lands_in_retroarchs_system_folder(self):
        with self.assertLogs("openemux.core.retroarch_launcher", "INFO"):
            self.assertEqual(self.place(), system_packs.INSTALLED)
        self.assertTrue((self.target / "compat.ini").is_file())
        self.assertTrue((self.target / "ppge_atlas.zim").is_file())

    def test_dolphins_files_land_in_dolphin_emu_for_the_wii_and_the_gamecube(self):
        # "codehandler.bin missing!" when they do not (issue 1513).
        pack = system_packs.pack_dir(self.config.get_runtime_dir(), system_packs.DOLPHIN)
        for name in system_packs.DOLPHIN.required:
            (pack / name).parent.mkdir(parents=True, exist_ok=True)
            (pack / name).write_bytes(b"x")
        system_packs.write_stamp(pack, "a" * 64)
        target = self.user_cfg.parent / "system" / "dolphin-emu"
        with self.assertLogs("openemux.core.retroarch_launcher", "INFO"):
            self.assertEqual(self.place("WII", "dolphin_libretro.so"), system_packs.INSTALLED)
            self.assertEqual(self.place("GC", "dolphin_libretro.so"), system_packs.CURRENT)
        self.assertTrue((target / "Sys" / "codehandler.bin").is_file())

    def test_nothing_for_another_console_or_core(self):
        self.assertIsNone(self.place(console="GBA"))
        self.assertIsNone(self.place(core="other_libretro.so"))
        self.assertFalse(self.target.exists())

    def test_a_core_pointed_at_the_bios_folder_gets_it_there(self):
        with patch.object(retroarch_launcher, "core_reads_bios_folder", return_value=True), \
                self.assertLogs("openemux.core.retroarch_launcher", "INFO"):
            self.place()
        bios = self.config.get_console_bios_dir("PSP")
        self.assertTrue((bios / "PPSSPP" / "compat.ini").is_file())
        self.assertFalse(self.target.exists())

    def test_a_copy_that_fails_leaves_the_launch_as_it_was(self):
        with patch.object(system_packs, "place", side_effect=OSError("read-only")), \
                self.assertLogs("openemux.core.retroarch_launcher", "WARNING") as logs:
            self.assertIsNone(self.place())
        self.assertIn("read-only", "\n".join(logs.output))

    def test_a_psp_launch_places_it(self):
        with self.assertLogs("openemux.core.retroarch_launcher", "INFO"):
            self.launcher._write_runtime_override("PSP", core_filename="ppsspp_libretro.so")
        self.assertTrue((self.target / "compat.ini").is_file())


class TheInputPieceTests(unittest.TestCase):
    def test_the_keyboard_profile_reaches_player_one(self):
        launcher, _config = _launcher()
        overrides = launcher._input_overrides("GBA")
        self.assertEqual(overrides["input_player1_a"], '"z"')
        self.assertEqual(overrides["input_player1_b"], '"x"')

    def test_turbo_timing_is_always_stated(self):
        launcher, _config = _launcher()
        overrides = launcher._input_overrides("GBA")
        for key in ("input_turbo_period", "input_turbo_duty_cycle", "input_turbo_mode"):
            self.assertIn(key, overrides)

    def test_select_as_a_modifier_gets_its_block_delay(self):
        launcher, _config = _launcher()
        self.assertEqual(launcher._input_overrides("GBA")["input_hotkey_block_delay"], '"5"')

    def test_a_disabled_extra_port_contributes_nothing(self):
        launcher, config = _launcher()
        config.input_profile = {
            "active_device": "keyboard",
            "devices": {
                "keyboard": {"type": "keyboard", "bindings": {"a": "z"}},
                "gamepad_p2": {"type": "gamepad", "enabled": False, "bindings": {"a": "0"}},
            },
        }
        overrides = launcher._input_overrides("GBA")
        self.assertFalse([key for key in overrides if "player2" in key])

    def test_an_enabled_extra_port_gets_its_own_analog_mode(self):
        launcher, config = _launcher()
        config.input_profile = {
            "active_device": "keyboard",
            "devices": {
                "keyboard": {"type": "keyboard", "bindings": {"a": "z"}},
                "gamepad_p2": {"type": "gamepad", "enabled": True, "bindings": {"a": "0"}},
            },
        }
        overrides = launcher._input_overrides("GBA")
        self.assertIn("input_player2_analog_dpad_mode", overrides)


if __name__ == "__main__":
    unittest.main()
