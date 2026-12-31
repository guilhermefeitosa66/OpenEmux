import subprocess
import contextlib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from openemux.core import core_options, overlay_bar, retroarch_command, retroarch_launcher
from openemux.core.input_actions import ANALOG_STICK_BINDINGS
from openemux.core.core_options import CoreOptionsStore
from openemux.core.platform import CORE_SUFFIX, VENDORED_RETROARCH
from openemux.core.starting_points import EntryLaunch
from openemux.core.retroarch_launcher import (
    APPIMAGE_EXTRACT_AND_RUN,
    RetroArchLauncher,
    appimage_flags,
    x11_display_available,
    x11_only_env,
)

from tests.platform_marks import pin_not_macos

# Written as "IS_WINDOWS False means Linux"; macOS has its own tests.
setUpModule, tearDownModule = pin_not_macos("openemux.core.video_driver", "openemux.core.retroarch_launcher", "openemux.core.platform")


def _close_log(proc):
    """Close the launch log the mocked process is holding open.

    In the app ``RuntimeManager._clear_active`` does this when the game ends;
    a Mock never ends, so the tests have to.
    """
    handle = getattr(proc, "_openemux_log_handle", None)
    if handle is not None and not isinstance(handle, Mock):
        handle.close()


class _DummyConfig:
    def __init__(self, base_dir, binary_path, core_path, shader_by_console=None, core_hints=None):
        self.base_dir = Path(base_dir)
        self.binary_path = str(binary_path)
        self.core_path = str(core_path)
        self.input_dir = self.base_dir / "input"
        self.runtime_dir = self.base_dir / "runtime"
        self.shader_by_console = shader_by_console or {}
        self.input_profile = None
        # When set, overrides the default hint of [core_path]; [] falls through
        # to the automatic candidate list.
        self.core_hints = core_hints
        self.rom_core = None
        self.input_tuning = {}
        # "inherit" keeps the override free of audio_driver, so the existing
        # assertions stay about what they were written for; the #176 tests set
        # it explicitly.
        self.audio_driver = "inherit"
        # "auto" is the shipped default; the #366 tests set it explicitly.
        self.video_driver = "auto"
        # Per-console core options (issue #296); None means "no store", which
        # is what every test that predates them expects.
        self.core_options = None

    def get_retroarch_binary(self):
        return self.binary_path

    def get_retroarch_video_driver(self):
        return self.video_driver

    def get_retroarch_core_hints(self, _console):
        return self.core_hints if self.core_hints is not None else [self.core_path]

    def get_rom_core_override(self, _rom_path):
        return self.rom_core

    def get_retroarch_extra_flags(self):
        return []

    def get_retroarch_audio_driver(self):
        return self.audio_driver

    def get_input_profile(self, _console):
        if self.input_profile is not None:
            return self.input_profile
        return {
            "active_device": "keyboard",
            "devices": {
                "keyboard": {
                    "type": "keyboard",
                    "bindings": {"a": "z", "b": "x"},
                }
            },
        }

    def get_runtime_dir(self):
        return self.runtime_dir

    def get_console_bios_dir(self, console):
        return self.base_dir / "roms" / console / "bios"

    def get_shader_for_console(self, console):
        return self.shader_by_console.get(console, "disabled")

    def get_network_cmd_port(self):
        return 55355

    def get_input_tuning(self):
        # Whatever the test does not care about stays at RetroArch's own
        # defaults, which write nothing (issues #154, #155).
        return dict(self.input_tuning)

    def get_console_states_dir(self, console):
        return self.base_dir / "states" / console

    def get_console_screenshots_dir(self, console):
        return self.base_dir / "screenshots" / console



class RetroArchLauncherTests(unittest.TestCase):
    def test_resolve_retroarch_binary_from_project_relative_path(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            binary = base / VENDORED_RETROARCH
            binary.parent.mkdir(parents=True, exist_ok=True)
            binary.write_text("", encoding="utf-8")
            core = base / f"mgba_libretro{CORE_SUFFIX}"
            core.write_text("", encoding="utf-8")
            cfg = _DummyConfig(base, VENDORED_RETROARCH, core)
            launcher = RetroArchLauncher(base, cfg)

            resolved = launcher._resolve_retroarch_binary()

        self.assertEqual(resolved, str(binary))

    def test_the_vendored_retroarch_is_launched_as_a_plain_binary(self):
        # No --appimage-extract-and-run, no libfuse probe, nothing to unpack:
        # what OpenEmux vendors is the portable tree upstream's AppImage wraps,
        # so a host with no FUSE at all launches it the same way (issue #328).
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            binary = base / VENDORED_RETROARCH
            binary.parent.mkdir(parents=True, exist_ok=True)
            binary.write_text("", encoding="utf-8")
            core = base / f"mgba_libretro{CORE_SUFFIX}"
            core.write_text("", encoding="utf-8")
            launcher = RetroArchLauncher(base, _DummyConfig(base, VENDORED_RETROARCH, core))
            with patch.object(
                RetroArchLauncher, "libfuse2_available", staticmethod(lambda: False)
            ):
                prefix, error = launcher._launch_prefix()
            self.assertFalse(launcher.launches_an_appimage())

        self.assertIsNone(error)
        self.assertEqual(prefix, [str(binary)])

    def test_per_rom_core_override_wins_and_stale_falls_back(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            cores_dir = base / "cores"
            cores_dir.mkdir()
            (cores_dir / f"snes9x_libretro{CORE_SUFFIX}").write_text("", encoding="utf-8")
            (cores_dir / f"bsnes_libretro{CORE_SUFFIX}").write_text("", encoding="utf-8")

            cfg = _DummyConfig(base, base / "retroarch", base / "unused.so", core_hints=[])
            launcher = RetroArchLauncher(base, cfg)
            # Resolve bare filenames against our temp core dir, not the system.
            launcher._core_search_dirs = lambda: [str(cores_dir)]

            # A per-ROM override wins over the automatic candidate list.
            cfg.rom_core = f"bsnes_libretro{CORE_SUFFIX}"
            resolved = launcher._find_core_path("SFC", rom_path="/g/x.sfc")
            self.assertTrue(resolved.endswith(f"bsnes_libretro{CORE_SUFFIX}"))

            # A stale override (core uninstalled) falls back to the candidate.
            cfg.rom_core = f"does_not_exist_libretro{CORE_SUFFIX}"
            resolved = launcher._find_core_path("SFC", rom_path="/g/x.sfc")
            self.assertTrue(resolved.endswith(f"snes9x_libretro{CORE_SUFFIX}"))
            # The public name Share nearby uses resolves the same way (#588).
            self.assertEqual(launcher.resolve_core_path("SFC", "/g/x.sfc"), resolved)
            # A bare filename on its own, for the optional cores (issue 1025).
            self.assertEqual(launcher.resolve_core_file(f"snes9x_libretro{CORE_SUFFIX}"), resolved)
            self.assertIsNone(launcher.resolve_core_file(f"does_not_exist_libretro{CORE_SUFFIX}"))

    def test_launch_blocks_when_required_bios_missing(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            binary = base / "retroarch"
            core = base / f"mednafen_psx_libretro{CORE_SUFFIX}"
            binary.write_text("", encoding="utf-8")
            core.write_text("", encoding="utf-8")
            cfg = _DummyConfig(base, binary, core)
            launcher = RetroArchLauncher(base, cfg)

            with patch("openemux.core.retroarch_launcher.subprocess.Popen") as popen_mock:
                proc, error = launcher.launch_process("/tmp/game.cue", "PS")

        self.assertIsNone(proc)
        self.assertIsNotNone(error)
        self.assertIn("Missing required BIOS", error)
        popen_mock.assert_not_called()

    def test_launch_anyway_runs_without_the_bios(self):
        # Issue 904: the window named the missing files and the user chose
        # to let RetroArch try; the launcher's own check steps aside.
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            binary = base / "retroarch"
            core = base / f"mednafen_psx_libretro{CORE_SUFFIX}"
            binary.write_text("", encoding="utf-8")
            core.write_text("", encoding="utf-8")
            cfg = _DummyConfig(base, binary, core)
            launcher = RetroArchLauncher(base, cfg)

            with patch("openemux.core.retroarch_launcher.subprocess.Popen") as popen_mock:
                popen_mock.return_value = Mock()
                proc, error = launcher.launch_process("/tmp/game.cue", "PS", check_bios=False)
                _close_log(proc)

        self.assertIsNotNone(proc)
        self.assertIsNone(error)
        popen_mock.assert_called_once()

    def test_launch_writes_system_directory_and_runs_when_bios_present(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            binary = base / "retroarch"
            core = base / f"mednafen_psx_libretro{CORE_SUFFIX}"
            binary.write_text("", encoding="utf-8")
            core.write_text("", encoding="utf-8")
            cfg = _DummyConfig(base, binary, core)
            bios_dir = cfg.get_console_bios_dir("PS")
            bios_dir.mkdir(parents=True, exist_ok=True)
            (bios_dir / "scph5501.bin").write_bytes(b"bios")
            launcher = RetroArchLauncher(base, cfg)

            with patch("openemux.core.retroarch_launcher.subprocess.Popen") as popen_mock:
                popen_mock.return_value = Mock()
                proc, error = launcher.launch_process("/tmp/game.cue", "PS")
                _close_log(proc)

            runtime_cfgs = list((base / "runtime").glob("runtime_ps_*.cfg"))
            self.assertTrue(runtime_cfgs)
            content = runtime_cfgs[0].read_text(encoding="utf-8")

        self.assertIsNotNone(proc)
        self.assertIsNone(error)
        self.assertIn("system_directory", content)

    def test_the_dreamcast_always_gets_its_bios_folder_as_the_system_directory(self):
        # Issue 1141: Flycast's BIOS is optional, but it reads an imported one
        # from <system>/dc/ and keeps its memory cards there, so it gets the
        # folder by the rule of issue 1156. GameCube does not: Dolphin reads
        # IPL.bin from its own subfolders, not the top (issue 1163).
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            cfg = _DummyConfig(base, base / "retroarch", base / "core")
            launcher = RetroArchLauncher(base, cfg)

            dc = launcher._bios_overrides("DC", f"flycast_libretro{CORE_SUFFIX}")
            gc = launcher._bios_overrides("GC", f"dolphin_libretro{CORE_SUFFIX}")
            no_core = launcher._bios_overrides("DC", None)

        self.assertEqual(set(dc), {"system_directory"})
        self.assertIn(Path(cfg.get_console_bios_dir("DC")).name, dc["system_directory"])
        self.assertNotIn("dc\"", dc["system_directory"])
        self.assertEqual(gc, {})
        self.assertEqual(no_core, {})

    def test_the_dreamcast_never_turns_rewind_on(self):
        # Flycast cannot rewind (issue 1141).
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            launcher = RetroArchLauncher(base, _DummyConfig(base, base / "retroarch", base / "core"))
            self.assertEqual(launcher._rewind_overrides("DC"), {})

    def test_an_arcade_game_may_turn_the_picture_and_keeps_its_shape(self):
        # Issue 1142: a vertical shooter is shown upright and tall, and
        # FinalBurn Neo's load lines stay in the log.
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            cfg = _DummyConfig(base, base / "retroarch", base / "core.so")
            launcher = RetroArchLauncher(base, cfg)
            lines = Path(launcher._write_runtime_override("ARCADE")).read_text(
                encoding="utf-8"
            ).splitlines()
            console = launcher._arcade_overrides("SFC")
        self.assertIn('video_allow_rotate = "true"', lines)
        self.assertIn('aspect_ratio_index = "22"', lines)
        self.assertIn('libretro_log_level = "1"', lines)
        self.assertEqual(console, {})

    def test_launch_applies_shader_when_available(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            binary = base / "retroarch"
            core = base / f"mgba_libretro{CORE_SUFFIX}"
            binary.write_text("", encoding="utf-8")
            core.write_text("", encoding="utf-8")
            shader = base / "runtime" / "shaders_glsl" / "handheld" / "dot.glslp"
            shader.parent.mkdir(parents=True, exist_ok=True)
            shader.write_text("shader preset", encoding="utf-8")
            cfg = _DummyConfig(base, binary, core, shader_by_console={"GBA": "dot"})
            # A .glslp is loadable by `gl` and by nothing else, so this test
            # says which driver it is about rather than inheriting the one the
            # machine running the suite would get (issue #366) -- the Windows
            # job would otherwise be asserting that d3d11 loads GLSL.
            cfg.video_driver = "gl"
            launcher = RetroArchLauncher(base, cfg)

            with patch("openemux.core.retroarch_launcher.subprocess.Popen") as popen_mock:
                popen_mock.return_value = Mock()
                proc, error = launcher.launch_process("/tmp/game.gba", "GBA")
                _close_log(proc)
                args, kwargs = popen_mock.call_args
                cmd = args[0]
            runtime_cfgs = list((base / "runtime").glob("runtime_gba_*.cfg"))
            self.assertTrue(runtime_cfgs)
            runtime_content = runtime_cfgs[0].read_text(encoding="utf-8")

        self.assertIsNotNone(proc)
        self.assertIsNone(error)
        self.assertIn("--set-shader", cmd)
        self.assertIn(str(shader), cmd)
        self.assertIn('video_shader_enable = "true"', runtime_content)
        self.assertIn(f'video_shader = "{shader}"', runtime_content)

    def _launch_with_presets(self, backends, video_driver_windows, shader="dot"):
        """Launch GBA with ``shader`` configured and only ``backends`` on disk.

        Returns ``(cmd, launcher, log_text)``. ``video_driver_windows`` patches
        the platform the driver resolves against, because the whole point of
        issue #366 is that the answer differs between the two.
        """
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            binary = base / "retroarch"
            core = base / f"mgba_libretro{CORE_SUFFIX}"
            binary.write_text("", encoding="utf-8")
            core.write_text("", encoding="utf-8")
            presets = {}
            for backend, suffix in (("glsl", ".glslp"), ("slang", ".slangp")):
                if backend not in backends:
                    continue
                preset = base / "runtime" / f"shaders_{backend}" / "handheld" / f"dot{suffix}"
                preset.parent.mkdir(parents=True, exist_ok=True)
                preset.write_text("preset", encoding="utf-8")
                presets[backend] = preset
            cfg = _DummyConfig(base, binary, core, shader_by_console={"GBA": shader})
            launcher = RetroArchLauncher(base, cfg)
            with patch("openemux.core.video_driver.IS_WINDOWS", video_driver_windows):
                with patch("openemux.core.retroarch_launcher.subprocess.Popen") as popen_mock:
                    popen_mock.return_value = Mock()
                    proc, _error = launcher.launch_process("/tmp/game.gba", "GBA")
                    _close_log(proc)
                    cmd = popen_mock.call_args[0][0]
            override = Path(cmd[cmd.index("--appendconfig") + 1])
            self._last_override = override.read_text(encoding="utf-8").splitlines()
            log_text = "".join(
                path.read_text(encoding="utf-8")
                for path in sorted((base / "runtime").glob("retroarch_gba_*.log"))
            )
            return cmd, launcher, log_text, presets

    def test_a_core_that_switches_to_glcore_starts_there_with_slang(self):
        # The N64 cores make RetroArch switch from gl to glcore, which cannot
        # read a .glslp: handed one, it drew a black screen. The launch starts
        # on the driver the core will ask for, with presets in its format
        # (issue #471).
        with patch(
            "openemux.core.retroarch_launcher.hw_driver.predicted_driver",
            return_value="glcore",
        ):
            cmd, _launcher, log_text, presets = self._launch_with_presets(
                ("glsl", "slang"), video_driver_windows=False
            )
        # These stand-in presets cannot be extended, so the console's own
        # slang one is what loads; what matters is that it is the slang one.
        self.assertEqual(cmd[cmd.index("--set-shader") + 1], str(presets["slang"]))
        self.assertIn('video_driver = "glcore"', self._last_override)
        self.assertIn("video_driver=glcore", log_text)

    def test_a_core_that_stays_on_the_configured_driver_writes_none(self):
        with patch(
            "openemux.core.retroarch_launcher.hw_driver.predicted_driver",
            return_value="gl",
        ):
            cmd, _launcher, _log, _presets = self._launch_with_presets(
                ("glsl", "slang"), video_driver_windows=False
            )
        self.assertTrue(cmd[cmd.index("--set-shader") + 1].endswith(".glslp"))
        self.assertFalse(any(line.startswith("video_driver") for line in self._last_override))

    def test_a_d3d11_host_is_handed_the_slang_preset(self):
        # Issue #366: both packs are installed and the old order took the
        # .glslp every time, which d3d11 cannot load. RetroArch discarded it
        # silently -- the launch log had no shader line at all.
        cmd, launcher, _log, presets = self._launch_with_presets(
            ("glsl", "slang"), video_driver_windows=True
        )
        self.assertIn("--set-shader", cmd)
        self.assertIn(str(presets["slang"]), cmd)
        self.assertNotIn(str(presets["glsl"]), cmd)
        self.assertIsNone(launcher.last_shader_notice)

    def test_a_gl_host_is_still_handed_the_glsl_preset(self):
        # Linux must not move: the vendored build runs gl (RT-115 onward).
        cmd, launcher, _log, presets = self._launch_with_presets(
            ("glsl", "slang"), video_driver_windows=False
        )
        self.assertIn(str(presets["glsl"]), cmd)
        self.assertNotIn(str(presets["slang"]), cmd)
        self.assertIsNone(launcher.last_shader_notice)

    def test_a_missing_preset_for_the_driver_is_said_out_loud(self):
        # Only the glsl pack arrived, and the host runs d3d11. The game still
        # launches -- but without a shader, and that used to leave nothing but
        # an INFO line in the app log.
        cmd, launcher, log_text, _presets = self._launch_with_presets(
            ("glsl",), video_driver_windows=True
        )
        # What is still loaded is the in-game bar's own pair (issue #469),
        # never a console preset the driver cannot read.
        loaded = cmd[cmd.index("--set-shader") + 1]
        self.assertTrue(loaded.endswith("in_game_bar/Controls shown.slangp"), loaded)
        self.assertNotIn(".glslp", " ".join(cmd))
        # RetroArch is pointed at the bar's copy in the runtime folder, never
        # at the package, which a RetroArch Flatpak cannot read (issue #482).
        overlay = next(line for line in self._last_override
                       if line.startswith("input_overlay = "))
        self.assertIn("/runtime/overlay/openemux-bar.cfg", overlay.replace("\\", "/"))
        self.assertIsNotNone(launcher.last_shader_notice)
        key, kwargs = launcher.last_shader_notice
        self.assertEqual(key, "toast.shader.preset_missing")
        self.assertEqual(kwargs["driver"], "d3d11")
        self.assertEqual(kwargs["shader"], "Dot")

    def test_a_driver_with_no_shader_pipeline_says_which_one(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            binary = base / "retroarch"
            core = base / f"mgba_libretro{CORE_SUFFIX}"
            binary.write_text("", encoding="utf-8")
            core.write_text("", encoding="utf-8")
            cfg = _DummyConfig(base, binary, core, shader_by_console={"GBA": "dot"})
            cfg.video_driver = "sdl2"
            launcher = RetroArchLauncher(base, cfg)
            with patch("openemux.core.retroarch_launcher.subprocess.Popen") as popen_mock:
                popen_mock.return_value = Mock()
                proc, _error = launcher.launch_process("/tmp/game.gba", "GBA")
                _close_log(proc)
        key, kwargs = launcher.last_shader_notice
        self.assertEqual(key, "toast.shader.driver_has_no_presets")
        self.assertEqual(kwargs["driver"], "sdl2")

    def test_a_disabled_shader_is_not_a_complaint(self):
        _cmd, launcher, _log, _presets = self._launch_with_presets(
            (), video_driver_windows=True, shader="disabled"
        )
        self.assertIsNone(launcher.last_shader_notice)

    def test_the_launch_log_opens_with_the_driver_and_the_preset(self):
        # Issue #366 was diagnosed from a log with no shader line in it, so
        # "what did OpenEmux ask for" was the one question it could not answer.
        _cmd, _launcher, log_text, presets = self._launch_with_presets(
            ("slang",), video_driver_windows=True
        )
        self.assertIn("[openemux]", log_text)
        self.assertIn("video_driver=d3d11", log_text)
        self.assertIn(str(presets["slang"]), log_text)

    def test_the_launch_log_says_when_there_was_no_preset(self):
        _cmd, _launcher, log_text, _presets = self._launch_with_presets(
            ("glsl",), video_driver_windows=True
        )
        self.assertIn("no preset for this driver", log_text)

    # ----- multi-port -----------------------------------------------------
    def _override_lines(self, profile):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            cfg = _DummyConfig(base, base / "retroarch", base / f"mgba_libretro{CORE_SUFFIX}")
            cfg.input_profile = profile
            launcher = RetroArchLauncher(base, cfg)
            path = launcher._write_runtime_override("GBA")
            return Path(path).read_text(encoding="utf-8").splitlines()

    def test_override_emits_the_analog_dpad_mode_per_port(self):
        # Issue #71: the per-console profile decides whether the stick also
        # drives the D-pad; every enabled port gets the same mode.
        profile = {
            "active_device": "gamepad_p1",
            "analog_dpad_mode": 1,
            "devices": {
                "gamepad_p1": {"type": "gamepad", "bindings": {"a": "0"}},
                "gamepad_p2": {"type": "gamepad", "bindings": {"a": "0"}, "enabled": True},
            },
        }
        lines = self._override_lines(profile)
        self.assertIn('input_player1_analog_dpad_mode = "1"', lines)
        self.assertIn('input_player2_analog_dpad_mode = "1"', lines)

    def test_override_declares_the_analog_stick_axes(self):
        # Issue #126: analog_dpad_mode = "1" folds the left stick onto the
        # D-pad only if RetroArch knows which axes the stick is. Nothing else
        # in a profile says so, and without these keys mode 1 silently does
        # nothing -- the stick simply never steered.
        profile = {
            "active_device": "gamepad_p1",
            "devices": {"gamepad_p1": {"type": "gamepad", "bindings": {"a": "0"}}},
        }
        lines = self._override_lines(profile)
        self.assertIn('input_player1_analog_dpad_mode = "1"', lines)
        for suffix, token in ANALOG_STICK_BINDINGS.items():
            self.assertIn(f'input_player1_{suffix}_axis = "{token}"', lines)

    def test_analog_native_consoles_still_declare_the_axes(self):
        # N64/PS keep analog_dpad_mode off (folding would steal the stick from
        # the game) but the stick has to work natively there, which it cannot
        # do unless the axes are declared.
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            cfg = _DummyConfig(base, base / "retroarch", base / "core.so")
            cfg.input_profile = {
                "active_device": "gamepad_p1",
                "devices": {"gamepad_p1": {"type": "gamepad", "bindings": {"a": "0"}}},
            }
            launcher = RetroArchLauncher(base, cfg)
            lines = Path(launcher._write_runtime_override("N64")).read_text(
                encoding="utf-8"
            ).splitlines()
        self.assertIn('input_player1_analog_dpad_mode = "0"', lines)
        self.assertIn('input_player1_l_x_plus_axis = "+0"', lines)

    def test_port_one_carries_both_the_keyboard_and_the_pad(self):
        # Issue #150: RetroArch keeps keyboard and joypad binds under separate
        # keys, so both can be live at once. Emitting only the "active" device
        # meant a plugged-in pad got none of OpenEmux's configuration -- no
        # hotkeys, no analog axes -- while still appearing to work through
        # RetroArch's own autoconfig.
        profile = {
            "active_device": "keyboard",
            "devices": {
                "keyboard": {"type": "keyboard", "bindings": {"a": "z"}},
                "gamepad_p1": {"type": "gamepad", "bindings": {"a": "0"}},
            },
        }
        lines = self._override_lines(profile)
        self.assertIn('input_player1_a = "z"', lines)
        self.assertIn('input_player1_a_btn = "0"', lines)
        self.assertIn('input_player1_l_x_plus_axis = "+0"', lines)

    def test_the_pad_is_configured_even_when_the_profile_says_keyboard(self):
        profile = {
            "active_device": "keyboard",
            "devices": {
                "keyboard": {"type": "keyboard", "bindings": {"a": "z"}},
                "gamepad_p1": {"type": "gamepad", "bindings": {}},
            },
        }
        lines = self._override_lines(profile)
        # The pad hotkeys from issue #124 reach RetroArch too.
        self.assertIn('input_enable_hotkey_btn = "6"', lines)
        self.assertIn('input_save_state_btn = "2"', lines)

    def test_extra_ports_declare_their_own_axes(self):
        profile = {
            "active_device": "gamepad_p1",
            "devices": {
                "gamepad_p1": {"type": "gamepad", "bindings": {"a": "0"}},
                "gamepad_p2": {"type": "gamepad", "bindings": {"a": "0"}, "enabled": True},
            },
        }
        lines = self._override_lines(profile)
        self.assertIn('input_player2_l_y_minus_axis = "-1"', lines)

    def test_override_gives_the_hotkey_modifier_a_block_delay(self):
        # Issue #124: Select is both a gameplay button and the hotkey
        # modifier, so RetroArch has to wait a few frames before deciding
        # which one a press was -- otherwise a tap never reaches the game.
        lines = self._override_lines(None)
        self.assertIn('input_hotkey_block_delay = "5"', lines)

    def test_override_analog_dpad_mode_defaults_by_console(self):
        # No mode in the profile: GBA (digital-only) folds the left stick in.
        lines = self._override_lines(None)
        self.assertIn('input_player1_analog_dpad_mode = "1"', lines)

    def test_override_owns_the_savestate_directory(self):
        # Issue #73: states land in OpenEmux's per-console tree. A plain
        # launch starts on slot 0 -- the setting that used to pin a slot is
        # gone (issue #198), so the hotkeys move it from there.
        lines = self._override_lines(None)
        self.assertTrue(any(line.startswith('savestate_directory = "') for line in lines))
        self.assertTrue(any("/states/GBA" in line for line in lines))
        self.assertIn('savestate_thumbnail_enable = "true"', lines)
        self.assertIn('state_slot = "0"', lines)

    def test_override_owns_the_screenshot_directory(self):
        # Issue 1133: screenshots land in OpenEmux's per-console tree, which
        # exists before RetroArch reads its config (it drops a missing one).
        lines = self._override_lines(None)
        shot_lines = [line for line in lines if line.startswith('screenshot_directory = "')]
        self.assertEqual(len(shot_lines), 1)
        self.assertIn("/screenshots/GBA", shot_lines[0])
        self.assertIn('auto_screenshot_filename = "true"', lines)
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            cfg = _DummyConfig(base, base / "retroarch", base / f"mgba_libretro{CORE_SUFFIX}")
            RetroArchLauncher(base, cfg)._write_runtime_override("GBA")
            self.assertTrue((base / "screenshots" / "GBA").is_dir())

    def test_the_users_cfg_is_parsed_again_only_when_it_changed(self):
        # Issue 904: the override note used to parse the whole retroarch.cfg
        # on every launch.
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            cfg = _DummyConfig(base, base / "retroarch", base / f"mgba_libretro{CORE_SUFFIX}")
            launcher = RetroArchLauncher(base, cfg)
            user_cfg = base / "retroarch.cfg"
            user_cfg.write_text('input_player1_a = "x"\n', encoding="utf-8")
            with patch.object(
                retroarch_launcher.input_baseline,
                "read_cfg_values",
                wraps=retroarch_launcher.input_baseline.read_cfg_values,
            ) as read:
                first = launcher._user_cfg_values(user_cfg)
                second = launcher._user_cfg_values(user_cfg)
                self.assertEqual(read.call_count, 1)
                self.assertIs(first, second)
                user_cfg.write_text('input_player1_a = "y"\ninput_player1_b = "z"\n', encoding="utf-8")
                self.assertEqual(launcher._user_cfg_values(user_cfg)["input_player1_b"], "z")
                self.assertEqual(read.call_count, 2)
                # A file that is not there reads as empty, and is re-read next time.
                self.assertEqual(launcher._user_cfg_values(base / "missing.cfg"), {})
                self.assertEqual(launcher._user_cfg_values(base / "missing.cfg"), {})
                self.assertEqual(read.call_count, 3)

    def test_override_leaves_the_automatic_state_alone_by_default(self):
        # "Resume where I left off" is opt-in (issue 910): without it the
        # override says nothing about auto save or auto load, so RetroArch's
        # own setting stands.
        lines = self._override_lines(None)
        self.assertFalse(any(line.startswith("savestate_auto_") for line in lines))

    def _resume_override_lines(self, resume=True):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            cfg = _DummyConfig(base, base / "retroarch", base / f"mgba_libretro{CORE_SUFFIX}")
            cfg.get_auto_resume = lambda: True
            launcher = RetroArchLauncher(base, cfg)
            path = launcher._write_runtime_override("GBA", resume=resume)
            return Path(path).read_text(encoding="utf-8").splitlines()

    def test_resume_saves_the_state_on_exit_and_loads_it_on_launch(self):
        lines = self._resume_override_lines()
        self.assertIn('savestate_auto_save = "true"', lines)
        self.assertIn('savestate_auto_load = "true"', lines)

    def test_start_fresh_still_saves_on_exit_but_does_not_load(self):
        lines = self._resume_override_lines(resume=False)
        self.assertIn('savestate_auto_save = "true"', lines)
        self.assertIn('savestate_auto_load = "false"', lines)

    def _window_override_lines(self, display=":0"):
        env = {"DISPLAY": display} if display else {}
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            cfg = _DummyConfig(base, base / "retroarch", base / f"mgba_libretro{CORE_SUFFIX}")
            launcher = RetroArchLauncher(base, cfg)
            with patch.dict(retroarch_launcher.os.environ, env, clear=True), patch.object(
                retroarch_launcher, "IS_WINDOWS", False
            ):
                path = launcher._write_runtime_override("GBA")
            return Path(path).read_text(encoding="utf-8").splitlines()

    def test_override_heals_a_window_older_versions_left_borderless(self):
        # Stated, not merely omitted: the game window OpenEmux used to wrap
        # RetroArch in leaked its overrides into users' own retroarch.cfg, so
        # a game came up borderless and never paused. The defaults are written
        # back so a polluted config heals itself (issue #469).
        lines = self._window_override_lines()
        self.assertIn('video_window_show_decorations = "true"', lines)
        self.assertIn('pause_nonactive = "true"', lines)
        self.assertNotIn('input_toggle_fullscreen = "nul"', lines)

    def test_override_keeps_retroarchs_output_in_our_log(self):
        # The failure reasons are read back from that log; log_to_file sends
        # RetroArch's output somewhere else and leaves ours empty.
        for display in (":0", None):
            with self.subTest(display=display):
                self.assertIn('log_to_file = "false"', self._window_override_lines(display))

    def test_on_x11_retroarch_is_kept_an_x_client_the_bar_can_be_clicked_in(self):
        # Where an X display exists RetroArch runs on it (issue #469): a
        # retroarch.cfg naming the wayland context cannot pull it off, and
        # the X input driver delivers the bar's clicks -- udev reads the
        # mouse from /dev/input, which most users cannot open.
        lines = self._window_override_lines(":0")
        self.assertIn('video_context_driver = ""', lines)
        self.assertIn('input_driver = "x"', lines)

    def test_without_an_x_display_retroarch_picks_its_own_backend(self):
        lines = self._window_override_lines(None)
        self.assertFalse(any(line.startswith("video_context_driver") for line in lines))
        self.assertFalse(any(line.startswith("input_driver") for line in lines))

    def test_the_bar_is_on_every_launch_and_its_shader_folder_is_named(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            cfg = _DummyConfig(base, base / "retroarch", base / f"mgba_libretro{CORE_SUFFIX}")
            launcher = RetroArchLauncher(base, cfg)
            path = launcher._write_runtime_override("GBA", shader_dir=base / "pair")
            lines = Path(path).read_text(encoding="utf-8").splitlines()
            plain = Path(launcher._write_runtime_override("GBA")).read_text(encoding="utf-8")
        self.assertIn('input_overlay_enable = "true"', lines)
        self.assertIn(f'video_shader_dir = "{base / "pair"}"', lines)
        self.assertNotIn("video_shader_dir", plain)

    def test_the_semi_transparent_bar_setting_reaches_the_launch(self):
        # Issue #477: read from the UI settings at each launch.
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            cfg = _DummyConfig(base, base / "retroarch", base / f"mgba_libretro{CORE_SUFFIX}")
            launcher = RetroArchLauncher(base, cfg)
            self.assertFalse(launcher._translucent_bar())
            cfg.get_ui_settings = lambda: {"translucent_game_bar": True}
            self.assertTrue(launcher._translucent_bar())
            path = launcher._write_runtime_override("GBA")
            lines = Path(path).read_text(encoding="utf-8").splitlines()
        overlay = next(line for line in lines if line.startswith("input_overlay = "))
        self.assertIn("openemux-bar-translucent.cfg", overlay)
        self.assertIn('input_overlay_opacity = "0.600000"', lines)

    def test_the_launch_mode_setting_reaches_the_launch_both_ways(self):
        # Issue #505: video_fullscreen is always written, so the app's switch
        # decides it, and the bar's windowed fullscreen stays on either way.
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            cfg = _DummyConfig(base, base / "retroarch", base / f"mgba_libretro{CORE_SUFFIX}")
            launcher = RetroArchLauncher(base, cfg)
            self.assertFalse(launcher._start_fullscreen())
            # Big Picture (issue 914) forces it on over a windowed setting.
            launcher.force_fullscreen = True
            self.assertTrue(launcher._start_fullscreen())
            launcher.force_fullscreen = False
            windowed = Path(launcher._write_runtime_override("GBA")).read_text(encoding="utf-8").splitlines()
            cfg.get_ui_settings = lambda: {"start_games_fullscreen": True}
            self.assertTrue(launcher._start_fullscreen())
            full = Path(launcher._write_runtime_override("GBA")).read_text(encoding="utf-8").splitlines()
        self.assertIn('video_fullscreen = "false"', windowed)
        self.assertIn('video_fullscreen = "true"', full)
        for lines in (windowed, full):
            self.assertIn('video_windowed_fullscreen = "true"', lines)
            self.assertIn('config_save_on_exit = "false"', lines)

    def test_a_game_starts_unmuted_at_the_remembered_volume(self):
        # Issue 939: the volume the last game ended at, and never muted;
        # with nothing remembered, the user's own retroarch.cfg volume stays.
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            cfg = _DummyConfig(base, base / "retroarch", base / f"mgba_libretro{CORE_SUFFIX}")
            launcher = RetroArchLauncher(base, cfg)
            untouched = Path(launcher._write_runtime_override("GBA")).read_text(encoding="utf-8").splitlines()
            cfg.get_game_volume_db = lambda: None
            unset = Path(launcher._write_runtime_override("GBA")).read_text(encoding="utf-8").splitlines()
            cfg.get_game_volume_db = lambda: -4.5
            remembered = Path(launcher._write_runtime_override("GBA")).read_text(encoding="utf-8").splitlines()
        for lines in (untouched, unset, remembered):
            self.assertIn('audio_mute_enable = "false"', lines)
            self.assertIn('config_save_on_exit = "false"', lines)
        self.assertFalse([line for line in untouched + unset if line.startswith("audio_volume ")])
        self.assertIn('audio_volume = "-4.5"', remembered)

    def test_a_console_with_a_bezel_loads_the_bar_with_it_under(self):
        # Issue #507: the bezel is drawn as part of the bar's own overlay.
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            binary = base / "retroarch"
            core = base / f"genesis_plus_gx_libretro{CORE_SUFFIX}"
            binary.write_text("", encoding="utf-8")
            core.write_text("", encoding="utf-8")
            cfg = _DummyConfig(base, binary, core)
            cfg.get_bezel_settings = lambda: {
                "console_overrides": {"MD": "simple"}, "custom_names": {},
                "custom_dir": base / "bezels"}
            launcher = RetroArchLauncher(base, cfg)
            with patch("openemux.core.retroarch_launcher.subprocess.Popen") as popen_mock, \
                    self.assertLogs("openemux.core.retroarch_launcher", level="INFO") as logs:
                popen_mock.return_value = Mock()
                proc, _error = launcher.launch_process("/tmp/game.md", "MD")
                _close_log(proc)
            cmd = popen_mock.call_args[0][0]
            lines = Path(cmd[cmd.index("--appendconfig") + 1]).read_text(
                encoding="utf-8").splitlines()
            bezel_cfg = base / "runtime" / "overlay" / "openemux-bar-bezel.cfg"
            self.assertTrue(bezel_cfg.is_file())
        self.assertIn(f'input_overlay = "{bezel_cfg}"', lines)
        self.assertTrue(any("bezel: console=MD mode=simple image=simple.png margin=True" in line
                            for line in logs.output))

    def _bezel_launcher(self, base, console_overrides):
        cfg = _DummyConfig(base, base / "retroarch", base / f"core{CORE_SUFFIX}")
        cfg.get_bezel_settings = lambda: {
            "console_overrides": console_overrides, "custom_names": {},
            "custom_dir": base / "bezels"}
        return cfg, RetroArchLauncher(base, cfg)

    def test_no_bezel_getter_or_no_bezel_leaves_the_plain_bar(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            plain = RetroArchLauncher(base, _DummyConfig(base, base / "ra", base / "core"))
            self.assertIsNone(plain._bezel_overlay("MD", base, base))
            _cfg, launcher = self._bezel_launcher(base, {"GBA": "simple"})
            self.assertIsNone(launcher._bezel_overlay("GBA", base, base))
            self.assertIsNone(launcher._bezel_overlay("MD", base, base))

    def test_no_bezel_when_the_bar_fell_back_to_the_package_folder(self):
        # stage_assets returns OVERLAY_DIR when it cannot copy: never write there.
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            _cfg, launcher = self._bezel_launcher(base, {"MD": "simple"})
            with patch.object(overlay_bar, "write_bezel_overlay") as write:
                self.assertIsNone(
                    launcher._bezel_overlay("MD", overlay_bar.OVERLAY_DIR, base / "pair"))
            write.assert_not_called()

    def test_the_bezel_only_shrinks_where_the_margin_pass_runs(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            cfg, launcher = self._bezel_launcher(base, {"MD": "simple"})
            with patch.object(overlay_bar, "write_bezel_overlay", return_value="x") as write:
                self.assertEqual(launcher._bezel_overlay("MD", base, base / "pair"), "x")
                self.assertTrue(write.call_args.kwargs["margin_active"])
                launcher._bezel_overlay("MD", base, None)
                self.assertFalse(write.call_args.kwargs["margin_active"])
                cfg.get_ui_settings = lambda: {"translucent_game_bar": True}
                # Issue 1546: the semi-transparent bar keeps the game above
                # it too, so its bezel shrinks with the game as well...
                launcher._bezel_overlay("MD", base, base / "pair")
                self.assertTrue(write.call_args.kwargs["margin_active"])
                self.assertTrue(write.call_args.kwargs["translucent"])
                # ...except where no margin pass runs: DS and 3DS (issue 1306).
                with patch.object(retroarch_launcher.bezels, "resolve_image", return_value=base / "b.png"):
                    for console in ("NDS", "N3DS"):
                        launcher._bezel_overlay(console, base, base / "pair")
                        self.assertFalse(write.call_args.kwargs["margin_active"])

    def test_override_seeds_the_state_slot_when_asked(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            cfg = _DummyConfig(base, base / "retroarch", base / f"mgba_libretro{CORE_SUFFIX}")
            launcher = RetroArchLauncher(base, cfg)
            path = launcher._write_runtime_override("GBA", state_slot=3)
            lines = Path(path).read_text(encoding="utf-8").splitlines()
        self.assertIn('state_slot = "3"', lines)

    def test_override_emits_turbo_timing_and_the_bound_modifier(self):
        # Issue #72: timing knobs always ride along (defaults are RetroArch's
        # own), and a bound turbo modifier lands as the port's turbo button.
        profile = {
            "active_device": "gamepad_p1",
            "turbo": {"period": 10, "duty_cycle": 5, "mode": 1},
            "devices": {
                "gamepad_p1": {"type": "gamepad", "bindings": {"a": "0", "turbo": "9"}},
            },
        }
        lines = self._override_lines(profile)
        self.assertIn('input_turbo_period = "10"', lines)
        self.assertIn('input_turbo_duty_cycle = "5"', lines)
        # The mode is the in-game bar's, not the profile's: its turbo button
        # is one click, which only "Single Button (Toggle)" can act on
        # (issue #469). Written once, so the bar's value is the one read.
        self.assertIn('input_turbo_mode = "2"', lines)
        self.assertEqual(sum(line.startswith("input_turbo_mode") for line in lines), 1)
        self.assertIn('input_player1_turbo_btn = "9"', lines)

    def test_override_has_no_turbo_binding_when_none_is_bound(self):
        lines = self._override_lines(None)
        # Only RetroArch's own unbound defaults from the baseline (issue #759).
        turbo = [line for line in lines if "input_player1_turbo" in line]
        self.assertTrue(turbo)
        self.assertTrue(all(line.endswith('= "nul"') for line in turbo), turbo)
        # ...but the timing keys still restate the defaults.
        self.assertIn('input_turbo_period = "6"', lines)

    def test_override_opens_the_stdin_channel(self):
        # Issue #69: every launch opens a command channel. Outside Windows the
        # channel is stdin, and the UDP one -- which RetroArch binds on every
        # interface -- is switched off. The volume is RetroArch's own: nothing
        # seeds audio_volume since the game window went (issue #469).
        with patch.object(retroarch_command, "IS_WINDOWS", False):
            lines = self._override_lines(None)
        self.assertIn('stdin_cmd_enable = "true"', lines)
        self.assertIn('network_cmd_enable = "false"', lines)
        self.assertFalse(any(line.startswith("network_cmd_port") for line in lines))
        self.assertFalse(any(line.startswith("audio_volume") for line in lines))

    def test_override_opens_the_udp_channel_on_windows(self):
        # Its RetroArch build has no stdin interface.
        with patch.object(retroarch_command, "IS_WINDOWS", True):
            lines = self._override_lines(None)
        self.assertIn('network_cmd_enable = "true"', lines)
        self.assertIn('network_cmd_port = "55355"', lines)
        self.assertFalse(any(line.startswith("stdin_cmd_enable") for line in lines))

    def test_the_launch_decides_the_command_port(self):
        # The port is picked per launch (issue #227) and RetroArch has to be
        # told the same number the client will send to.
        with TemporaryDirectory() as tmp_dir, patch.object(
            retroarch_command, "IS_WINDOWS", True
        ):
            base = Path(tmp_dir)
            cfg = _DummyConfig(base, base / "retroarch", base / f"mgba_libretro{CORE_SUFFIX}")
            launcher = RetroArchLauncher(base, cfg)
            override = launcher._write_runtime_override("GBA", network_cmd_port=54321)
            lines = Path(override).read_text(encoding="utf-8").splitlines()
        self.assertIn('network_cmd_port = "54321"', lines)

    def test_override_never_lets_itself_be_saved_into_the_users_config(self):
        # RetroArch saves its configuration on exit, and by then the
        # --appendconfig values are part of it: without this every launch
        # wrote OpenEmux's launch-scoped settings into the user's
        # retroarch.cfg for good -- borderless windows, an unbound fullscreen
        # hotkey and OpenEmux's save-state directory, all outliving the game.
        lines = self._override_lines(None)
        self.assertIn('config_save_on_exit = "false"', lines)

    def test_override_makes_a_single_quit_command_quit(self):
        # RetroArch's own default (quit_press_twice) answers the first quit
        # with "press again to exit", and the network QUIT goes through that
        # very same path -- so the command the game window sends on close did
        # nothing and the game played on behind a closed window.
        lines = self._override_lines(None)
        self.assertIn('quit_press_twice = "false"', lines)

    def test_override_ends_the_launch_when_the_core_shuts_itself_down(self):
        # FinalBurn Neo asks to be shut down from its error screen (issue
        # 1372): with RetroArch's default the game window turned into its
        # "No Core" menu and the app thought the game was still on.
        lines = self._override_lines(None)
        self.assertIn('load_dummy_on_core_shutdown = "false"', lines)

    def _override_lines_with_audio_driver(self, setting):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            cfg = _DummyConfig(base, base / "retroarch", base / f"mgba_libretro{CORE_SUFFIX}")
            cfg.audio_driver = setting
            launcher = RetroArchLauncher(base, cfg)
            path = launcher._write_runtime_override("GBA")
            return Path(path).read_text(encoding="utf-8").splitlines()

    def test_override_pins_the_audio_driver(self):
        # Issue #176: the global retroarch.cfg may name a driver the RetroArch
        # we launch was not built with ("pipewire" against the vendored
        # build). RetroArch then falls back to alsa, audio never starts, and
        # the emulation -- paced off the audio clock -- runs at the display's
        # refresh rate instead of the core's.
        lines = self._override_lines_with_audio_driver("jack")
        self.assertIn('audio_driver = "jack"', lines)

    def test_override_leaves_the_audio_driver_alone_when_inheriting(self):
        lines = self._override_lines_with_audio_driver("inherit")
        self.assertEqual([l for l in lines if l.startswith("audio_driver")], [])

    def test_override_pins_the_joypad_driver_on_windows(self):
        # Issue #118: a binding token is an index into whatever the joypad
        # driver counts. OpenEmux reads the pad through SDL2 on Windows, and
        # RetroArch's default there is xinput, whose button order is its own --
        # so a button remapped in OpenEmux would bind a different one in the
        # game. Naming the driver is what makes the two ends agree.
        with patch("openemux.core.retroarch_launcher.IS_WINDOWS", True):
            lines = self._override_lines(None)
        self.assertIn('input_joypad_driver = "sdl2"', lines)

    def test_override_leaves_the_joypad_driver_alone_on_linux(self):
        # On Linux both ends already agree: OpenEmux reads evdev with udev's
        # numbering and RetroArch defaults to its udev joypad driver. Naming a
        # driver here would be imposing a choice the user did not make.
        with patch("openemux.core.retroarch_launcher.IS_WINDOWS", False):
            lines = self._override_lines(None)
        self.assertEqual([l for l in lines if l.startswith("input_joypad_driver")], [])

    def test_override_silences_retroarchs_own_desktop_ui_on_windows(self):
        # Issue #367: the win32 UI companion starts with every launch and draws
        # a menu bar across the game's window, and the Qt WIMP menu comes up
        # behind it. Both default to on in the vendored build's own
        # retroarch.default.cfg, so a game opened from the library came up
        # wearing the emulator's interface.
        with patch("openemux.core.retroarch_launcher.IS_WINDOWS", True):
            lines = self._override_lines(None)
        self.assertIn('ui_companion_start_on_boot = "false"', lines)
        self.assertIn('desktop_menu_enable = "false"', lines)

    def test_override_names_the_video_driver_on_windows(self):
        # Issue #366: the shader backend has to follow the driver, so the
        # driver stops being something to discover from a log after the fact.
        # d3d11 is what RetroArch picks there anyway -- naming it is what makes
        # "which presets can this load" answerable before the launch.
        with patch("openemux.core.video_driver.IS_WINDOWS", True):
            lines = self._override_lines(None)
        self.assertIn('video_driver = "d3d11"', lines)

    def test_override_leaves_the_video_driver_alone_on_linux(self):
        # The vendored Linux build already runs gl. Measured: run it with an
        # empty config and the log says "[GL] Found GL context".
        with patch("openemux.core.video_driver.IS_WINDOWS", False):
            lines = self._override_lines(None)
        self.assertEqual([l for l in lines if l.startswith("video_driver")], [])

    def test_override_writes_the_driver_the_user_named(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            cfg = _DummyConfig(base, base / "retroarch", base / f"mgba_libretro{CORE_SUFFIX}")
            cfg.video_driver = "vulkan"
            launcher = RetroArchLauncher(base, cfg)
            path = launcher._write_runtime_override("GBA")
            lines = Path(path).read_text(encoding="utf-8").splitlines()
        self.assertIn('video_driver = "vulkan"', lines)

    def test_override_leaves_the_desktop_ui_alone_on_linux(self):
        # The vendored Linux build has no WIMP UI to start, so writing these
        # there would be two lines that read as load-bearing and are not.
        with patch("openemux.core.retroarch_launcher.IS_WINDOWS", False):
            lines = self._override_lines(None)
        self.assertEqual(
            [
                line
                for line in lines
                if line.startswith(("ui_companion", "desktop_menu"))
            ],
            [],
        )

    def test_override_is_unchanged_when_no_extra_port_is_enabled(self):
        legacy_only = {
            "active_device": "keyboard",
            "devices": {"keyboard": {"type": "keyboard", "bindings": {"a": "z", "b": "x"}}},
        }
        with_disabled_ports = {
            "active_device": "keyboard",
            "devices": {
                "keyboard": {"type": "keyboard", "bindings": {"a": "z", "b": "x"}},
                "gamepad_p2": {"type": "gamepad", "bindings": {"a": "0"}, "enabled": False},
                "gamepad_p3": {"type": "gamepad", "bindings": {"a": "0"}, "enabled": False},
                "gamepad_p4": {"type": "gamepad", "bindings": {"a": "0"}, "enabled": False},
            },
        }
        def _stable(lines):
            # savestate_directory and screenshot_directory embed each run's
            # temp dir; not what this test compares.
            return [
                l for l in lines
                if not l.startswith(("savestate_directory", "screenshot_directory"))
            ]

        self.assertEqual(
            _stable(self._override_lines(legacy_only)),
            _stable(self._override_lines(with_disabled_ports)),
        )
        self.assertIn('input_player1_a = "z"', self._override_lines(legacy_only))

    def test_enabled_extra_ports_emit_their_own_player_keys(self):
        profile = {
            "active_device": "gamepad_p1",
            "devices": {
                "gamepad_p1": {"type": "gamepad", "bindings": {"a": "0"}},
                "gamepad_p2": {"type": "gamepad", "bindings": {"a": "1"}, "enabled": True},
                "gamepad_p3": {"type": "gamepad", "bindings": {"a": "2"}, "enabled": False},
                "gamepad_p4": {"type": "gamepad", "bindings": {"a": "3"}, "enabled": True},
            },
        }
        lines = self._override_lines(profile)
        self.assertIn('input_player1_a_btn = "0"', lines)
        self.assertIn('input_player2_a_btn = "1"', lines)
        self.assertIn('input_player4_a_btn = "3"', lines)
        # Port 3 stayed off: RetroArch's defaults for it, none of its bindings.
        self.assertIn('input_player3_a_btn = "nul"', lines)
        self.assertIn('input_player3_joypad_index = "2"', lines)
        self.assertNotIn('input_player3_a_btn = "2"', lines)
        # Hotkeys are global: exactly one set, written by port 1.
        self.assertEqual(len([l for l in lines if l.startswith("input_enable_hotkey_btn")]), 1)
        self.assertFalse([l for l in lines if "player2_enable_hotkey" in l])


class LaunchFailuresAreVisibleTests(unittest.TestCase):
    """Every launch failure has to come back as a message (issue #226)."""

    def _launcher(self, base):
        binary = base / "retroarch"
        core = base / "mgba_libretro.so"
        binary.write_text("", encoding="utf-8")
        core.write_text("", encoding="utf-8")
        return RetroArchLauncher(base, _DummyConfig(base, binary, core))

    def test_an_io_error_before_the_launch_becomes_an_error_message(self):
        # _write_runtime_override creates directories and writes a file, all
        # of it outside the old try: a read-only home raised straight into the
        # GTK click handler, which prints the traceback and swallows it.
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            launcher = self._launcher(base)
            with patch.object(
                RetroArchLauncher,
                "_write_runtime_override",
                side_effect=OSError("Read-only file system"),
            ):
                proc, error = launcher.launch_process("/tmp/game.gba", "GBA")

        self.assertIsNone(proc)
        self.assertIn("Read-only file system", error)

    def test_a_name_that_is_not_valid_utf8_is_no_failure(self):
        # Issue 1489: writing the command down raised, so the game never started.
        rom = "/tmp/Caf\udce9 Run.gba"
        with TemporaryDirectory() as tmp_dir:
            launcher = self._launcher(Path(tmp_dir))
            with patch("openemux.core.retroarch_launcher.subprocess.Popen") as popen:
                proc, error = launcher.launch_process(rom, "GBA")
            _close_log(proc)
            (command,) = (Path(tmp_dir) / "runtime").glob("*.cmd")
            written = command.read_bytes()

        self.assertIsNone(error)
        self.assertEqual(popen.call_args.args[0][-1], rom)
        self.assertTrue(written.endswith(b"Caf\xe9 Run.gba"), written)

    def test_a_failed_popen_closes_the_log_it_opened(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            launcher = self._launcher(base)
            opened = []
            real_open = open

            def _tracking_open(*args, **kwargs):
                handle = real_open(*args, **kwargs)
                opened.append(handle)
                return handle

            with patch("openemux.core.retroarch_launcher.open", _tracking_open, create=True):
                with patch(
                    "openemux.core.retroarch_launcher.subprocess.Popen",
                    side_effect=OSError("Exec format error"),
                ):
                    proc, error = launcher.launch_process("/tmp/game.gba", "GBA")

        self.assertIsNone(proc)
        self.assertIn("Exec format error", error)
        self.assertTrue(opened, "the launcher never opened its log")
        self.assertTrue(
            all(handle.closed for handle in opened),
            "a failed launch leaked its log file descriptor",
        )


class AppImageFuseFallbackTests(unittest.TestCase):
    """An AppImage on a host with no libfuse2 (issue #226)."""

    def test_a_host_without_libfuse2_runs_the_appimage_extracted(self):
        self.assertEqual(
            appimage_flags("/opt/RetroArch-Linux-x86_64.AppImage", libfuse_available=False),
            [APPIMAGE_EXTRACT_AND_RUN],
        )

    def test_a_host_with_libfuse2_mounts_it_as_usual(self):
        # Extract-and-run unpacks the whole image on every launch; only worth
        # paying for when mounting genuinely cannot work.
        self.assertEqual(
            appimage_flags("/opt/RetroArch-Linux-x86_64.AppImage", libfuse_available=True),
            [],
        )

    def test_a_plain_binary_is_never_given_appimage_flags(self):
        self.assertEqual(appimage_flags("/usr/bin/retroarch", libfuse_available=False), [])

    def test_the_extension_check_is_case_insensitive(self):
        self.assertEqual(
            appimage_flags("/opt/RetroArch.APPIMAGE", libfuse_available=False),
            [APPIMAGE_EXTRACT_AND_RUN],
        )

    def test_libfuse3_does_not_count_as_libfuse2(self):
        # The AppImage runtime dlopens "libfuse.so.2" by that exact name, so
        # that is what gets asked for. A host with only FUSE 3 must still get
        # the fallback.
        def _loader(name):
            if name == "libfuse.so.2":
                raise OSError("cannot open shared object file")
            return object()

        self.assertFalse(RetroArchLauncher.libfuse2_available(loader=_loader))

    def test_a_loadable_libfuse2_is_reported_as_present(self):
        self.assertTrue(RetroArchLauncher.libfuse2_available(loader=lambda name: object()))

    def test_the_flag_goes_in_front_of_the_core_argument(self):
        # It is the AppImage runtime's own switch, so it has to sit right
        # after the binary -- RetroArch never sees it.
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            binary = base / "RetroArch.AppImage"
            core = base / "mgba_libretro.so"
            binary.write_text("", encoding="utf-8")
            core.write_text("", encoding="utf-8")
            launcher = RetroArchLauncher(base, _DummyConfig(base, binary, core))
            with patch.object(RetroArchLauncher, "libfuse2_available", staticmethod(lambda: False)):
                prefix, error = launcher._launch_prefix()

        self.assertIsNone(error)
        self.assertEqual(prefix, [str(binary), APPIMAGE_EXTRACT_AND_RUN])


class LaunchEnvironmentTests(unittest.TestCase):
    """What RetroArch's environment says when we run from an AppImage (#249).

    The vendored RetroArch lives inside our AppDir, and appimage-builder's
    AppRun hooks hand anything under ``$APPDIR`` this bundle's loader path,
    ``LD_PRELOAD`` and toolkit caches. The launcher is the only place that can
    hand it the session's environment instead.
    """

    def _launch_env(self, environ):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            binary = base / "RetroArch.AppImage"
            core = base / f"mgba_libretro{CORE_SUFFIX}"
            binary.write_text("", encoding="utf-8")
            core.write_text("", encoding="utf-8")
            launcher = RetroArchLauncher(base, _DummyConfig(base, binary, core))
            with patch.dict(
                "openemux.core.retroarch_launcher.os.environ", environ, clear=True
            ):
                with patch(
                    "openemux.core.retroarch_launcher.subprocess.Popen"
                ) as popen_mock:
                    popen_mock.return_value = Mock()
                    proc, error = launcher.launch_process("/tmp/game.gba", "GBA")
                    _close_log(proc)
            self.assertIsNone(error)
            return popen_mock.call_args.kwargs["env"]

    def test_the_bundles_loader_never_reaches_retroarch(self):
        env = self._launch_env(
            {
                "HOME": "/home/u",
                "APPDIR": "/tmp/.mount_OpenEmXYZ",
                "LD_LIBRARY_PATH": "/tmp/.mount_OpenEmXYZ/usr/lib",
                "LD_PRELOAD": "libapprun_hooks.so",
                "PYTHONHOME": "/tmp/.mount_OpenEmXYZ/usr",
                "GI_TYPELIB_PATH": "/tmp/.mount_OpenEmXYZ/usr/lib/girepository-1.0",
                "PATH": "/tmp/.mount_OpenEmXYZ/usr/bin:/usr/bin",
                "APPRUN_ORIGINAL_PATH": "/home/u/bin:/usr/bin",
            }
        )
        self.assertNotIn("APPDIR", env)
        self.assertNotIn("LD_LIBRARY_PATH", env)
        self.assertNotIn("LD_PRELOAD", env)
        self.assertNotIn("PYTHONHOME", env)
        self.assertNotIn("GI_TYPELIB_PATH", env)
        self.assertEqual(env["PATH"], "/home/u/bin:/usr/bin")
        self.assertEqual(env["HOME"], "/home/u")

    def test_a_native_run_hands_the_session_through_untouched(self):
        env = self._launch_env(
            {"HOME": "/home/u", "PATH": "/usr/bin", "LD_PRELOAD": "/usr/lib/mangohud.so"}
        )
        self.assertEqual(env["LD_PRELOAD"], "/usr/lib/mangohud.so")
        self.assertEqual(env["PATH"], "/usr/bin")


class ForcedExtractRetryTests(unittest.TestCase):
    """The second attempt after an AppImage failed to mount itself (#248).

    The ``libfuse.so.2`` probe answers "can this library be loaded", which is
    not "can this host mount a FUSE filesystem". A machine with the library
    but no ``/dev/fuse``, or a ``fusermount`` that is not setuid, passes the
    probe and still dies at the mount -- only visible afterwards, in the log.
    """

    def test_forcing_overrides_a_libfuse2_that_loads_fine(self):
        self.assertEqual(
            appimage_flags(
                "/opt/RetroArch-Linux-x86_64.AppImage",
                libfuse_available=True,
                force=True,
            ),
            [APPIMAGE_EXTRACT_AND_RUN],
        )

    def test_forcing_never_invents_a_flag_for_a_plain_binary(self):
        self.assertEqual(appimage_flags("/usr/bin/retroarch", force=True), [])

    def test_the_forced_flag_reaches_the_launch_prefix(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            binary = base / "RetroArch.AppImage"
            core = base / "mgba_libretro.so"
            binary.write_text("", encoding="utf-8")
            core.write_text("", encoding="utf-8")
            launcher = RetroArchLauncher(base, _DummyConfig(base, binary, core))
            with patch.object(RetroArchLauncher, "libfuse2_available", staticmethod(lambda: True)):
                mounted, _ = launcher._launch_prefix()
                unpacked, _ = launcher._launch_prefix(force_extract=True)

        self.assertEqual(mounted, [str(binary)])
        self.assertEqual(unpacked, [str(binary), APPIMAGE_EXTRACT_AND_RUN])

    def test_an_appimage_retroarch_is_recognized_as_retryable(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            binary = base / "RetroArch.AppImage"
            core = base / "mgba_libretro.so"
            binary.write_text("", encoding="utf-8")
            core.write_text("", encoding="utf-8")
            launcher = RetroArchLauncher(base, _DummyConfig(base, binary, core))
            self.assertTrue(launcher.launches_an_appimage())

    def test_a_native_retroarch_has_nothing_to_unpack(self):
        # Nothing to retry: a wrapper script that merely echoes a FUSE line
        # must not buy a second launch.
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            binary = base / "retroarch"
            core = base / "mgba_libretro.so"
            binary.write_text("", encoding="utf-8")
            core.write_text("", encoding="utf-8")
            launcher = RetroArchLauncher(base, _DummyConfig(base, binary, core))
            self.assertFalse(launcher.launches_an_appimage())


class X11DisplayTests(unittest.TestCase):
    """Wherever there is an X display, RetroArch is put on it (issue #469)."""

    def test_an_x_display_counts_xwayland_included(self):
        with patch.object(retroarch_launcher, "IS_WINDOWS", False):
            self.assertTrue(x11_display_available({"DISPLAY": ":0", "WAYLAND_DISPLAY": "w-0"}))

    def test_a_wayland_session_without_xwayland_has_none(self):
        with patch.object(retroarch_launcher, "IS_WINDOWS", False):
            self.assertFalse(x11_display_available({"WAYLAND_DISPLAY": "w-0"}))

    def test_a_mac_never_puts_retroarch_on_x11(self):
        # DISPLAY there means XQuartz; RetroArch.app is a Cocoa app.
        with patch("openemux.core.retroarch_launcher.IS_MACOS", True), patch(
            "openemux.core.retroarch_launcher.IS_WINDOWS", False
        ):
            self.assertFalse(x11_display_available({"DISPLAY": ":0"}))
            self.assertFalse(x11_display_available({"DISPLAY": "  "}))

    def test_windows_never_has_one(self):
        with patch.object(retroarch_launcher, "IS_WINDOWS", True):
            self.assertFalse(x11_display_available({"DISPLAY": ":0"}))

    def test_the_process_environment_is_read_by_default(self):
        with patch.object(retroarch_launcher, "IS_WINDOWS", False), patch.dict(
            retroarch_launcher.os.environ, {"DISPLAY": ":1"}, clear=True
        ):
            self.assertTrue(x11_display_available())


class X11OnlyEnvTests(unittest.TestCase):
    """What RetroArch's environment must not say for it to land on X11."""

    @staticmethod
    def _socket_libwayland_would_open(env):
        """The path ``wl_display_connect(NULL)`` resolves to, its fallback included."""
        return Path(env["XDG_RUNTIME_DIR"]) / env.get("WAYLAND_DISPLAY", "wayland-0")

    def test_no_wayland_socket_is_reachable_whatever_its_name(self):
        # Unset is not enough: libwayland then tries "wayland-0", the real
        # socket on many sessions (issue #1398).
        for name in ("wayland-0", "wayland-1"):
            for declared in ({"WAYLAND_DISPLAY": name}, {}):
                with self.subTest(socket=name, declared=declared), TemporaryDirectory() as run:
                    (Path(run) / name).touch()
                    cleaned = x11_only_env({"DISPLAY": ":0", "XDG_RUNTIME_DIR": run, **declared})
                    self.assertFalse(self._socket_libwayland_would_open(cleaned).exists())
                    self.assertEqual(cleaned["DISPLAY"], ":0")

    def test_an_inherited_wayland_connection_goes(self):
        # WAYLAND_SOCKET is a connected descriptor and outranks the name.
        cleaned = x11_only_env({"DISPLAY": ":0", "WAYLAND_SOCKET": "7"})
        self.assertNotIn("WAYLAND_SOCKET", cleaned)

    def test_an_sdl_driver_pinned_to_wayland_goes(self):
        cleaned = x11_only_env({"DISPLAY": ":0", "SDL_VIDEODRIVER": "wayland"})
        self.assertNotIn("SDL_VIDEODRIVER", cleaned)

    def test_an_sdl_driver_already_on_x11_is_left_alone(self):
        # The user already agrees with us; unsetting it would only make SDL
        # guess again.
        cleaned = x11_only_env({"DISPLAY": ":0", "SDL_VIDEODRIVER": "x11"})
        self.assertEqual(cleaned["SDL_VIDEODRIVER"], "x11")

    def test_the_callers_environment_is_not_mutated(self):
        original = {"DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0"}
        x11_only_env(original)
        self.assertEqual(original, {"DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0"})


class StoppingAGameTests(unittest.TestCase):
    """What a stop signal actually reaches, per launch shape."""

    def _launcher(self, tmp_dir):
        base = Path(tmp_dir)
        return RetroArchLauncher(
            base, _DummyConfig(base, base / "retroarch", base / f"mgba_libretro{CORE_SUFFIX}")
        )

    def test_the_flatpaks_bundled_retroarch_runs_directly(self):
        # The Flatpak links its own build at the vendored path under /app
        # (issue 1558): the prefix is that binary, never flatpak-spawn.
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            real = base / "bin" / "retroarch"
            real.parent.mkdir(parents=True)
            real.write_text("#!/bin/sh\n", encoding="utf-8")
            vendored = base / VENDORED_RETROARCH
            vendored.parent.mkdir(parents=True)
            vendored.symlink_to(real)
            launcher = RetroArchLauncher(
                base, _DummyConfig(base, VENDORED_RETROARCH, base / f"mgba_libretro{CORE_SUFFIX}")
            )
            prefix, error = launcher._launch_prefix()
            self.assertIsNone(error)
            self.assertEqual(prefix, [str(vendored)])
            # ...and it counts as the vendored RetroArch: our fonts and icons.
            self.assertTrue(launcher._launches_vendored_retroarch(prefix))

    def test_terminate_signals_the_process(self):
        with TemporaryDirectory() as tmp_dir:
            launcher = self._launcher(tmp_dir)
            proc = Mock()
            self.assertTrue(launcher.terminate_process(proc))
            proc.terminate.assert_called_once_with()

    def test_terminate_survives_a_process_that_is_already_gone(self):
        with TemporaryDirectory() as tmp_dir:
            launcher = self._launcher(tmp_dir)
            proc = Mock()
            proc.terminate.side_effect = OSError("no such process")
            self.assertFalse(launcher.terminate_process(proc))

    def test_kill_is_just_the_signal(self):
        # RetroArch is our own child everywhere, the Flatpak included.
        with TemporaryDirectory() as tmp_dir:
            launcher = self._launcher(tmp_dir)
            proc = Mock()
            with patch("openemux.core.retroarch_launcher.subprocess.run") as run_mock:
                self.assertTrue(launcher.kill_process(proc))
            proc.kill.assert_called_once_with()
            run_mock.assert_not_called()

    def test_kill_survives_a_process_that_is_already_gone(self):
        with TemporaryDirectory() as tmp_dir:
            launcher = self._launcher(tmp_dir)
            proc = Mock()
            proc.kill.side_effect = OSError("no such process")
            with self.assertLogs("openemux.core.retroarch_launcher", level="WARNING"):
                self.assertFalse(launcher.kill_process(proc))


class CoreOptionsOverrideTests(unittest.TestCase):
    """Core options travel in their own file, named by the override (#296)."""

    def _launcher(self, base, chosen=None):
        cfg = _DummyConfig(base, base / "retroarch", base / f"mednafen_psx_hw_libretro{CORE_SUFFIX}")
        if chosen is not None:
            cfg.core_options = CoreOptionsStore(base / "core_options.config")
            for key, value in chosen.items():
                cfg.core_options.set_for_console("PS", f"mednafen_psx_hw_libretro{CORE_SUFFIX}", key, value)
        return RetroArchLauncher(base, cfg)

    def test_nothing_chosen_writes_no_options_path(self):
        # Naming our file replaces the one RetroArch would have read, so a
        # console nobody configured must not get one.
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            launcher = self._launcher(base)
            override = launcher._write_runtime_override(
                "PS", core_filename=f"mednafen_psx_hw_libretro{CORE_SUFFIX}"
            )
            lines = Path(override).read_text(encoding="utf-8").splitlines()
        self.assertFalse(any(line.startswith("core_options_path") for line in lines))

    def test_a_choice_is_written_to_a_file_the_override_names(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            launcher = self._launcher(base, {"beetle_psx_hw_internal_resolution": "4x"})
            override = launcher._write_runtime_override(
                "PS", core_filename=f"mednafen_psx_hw_libretro{CORE_SUFFIX}"
            )
            lines = Path(override).read_text(encoding="utf-8").splitlines()
            named = [l for l in lines if l.startswith("core_options_path")]
            self.assertEqual(len(named), 1, lines)
            options_path = named[0].split("=", 1)[1].strip().strip('"')
            written = Path(options_path).read_text(encoding="utf-8")
        self.assertIn('beetle_psx_hw_internal_resolution = "4x"', written)
        # Without it RetroArch reads its per-core .opt instead (issue #1134).
        self.assertIn('global_core_options = "true"', lines)

    def test_nothing_chosen_leaves_the_global_options_setting_alone(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            launcher = self._launcher(base)
            override = launcher._write_runtime_override(
                "PS", core_filename=f"mednafen_psx_hw_libretro{CORE_SUFFIX}"
            )
            lines = Path(override).read_text(encoding="utf-8").splitlines()
        self.assertFalse(any(line.startswith("global_core_options") for line in lines))

    def test_a_console_with_a_different_core_gets_nothing(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            launcher = self._launcher(base, {"beetle_psx_hw_filter": "xBR"})
            override = launcher._write_runtime_override(
                "SFC", core_filename=f"snes9x_libretro{CORE_SUFFIX}"
            )
            lines = Path(override).read_text(encoding="utf-8").splitlines()
        self.assertFalse(any(line.startswith("core_options_path") for line in lines))

    def _dreamcast_options(self, base, chosen=None):
        flycast = f"flycast_libretro{CORE_SUFFIX}"
        cfg = _DummyConfig(base, base / "retroarch", base / flycast)
        if chosen is not None:
            cfg.core_options = CoreOptionsStore(base / "core_options.config")
            for key, value in chosen.items():
                cfg.core_options.set_for_console("DC", flycast, key, value)
        launcher = RetroArchLauncher(base, cfg)
        override = launcher._write_runtime_override("DC", core_filename=flycast)
        lines = Path(override).read_text(encoding="utf-8").splitlines()
        named = [line for line in lines if line.startswith("core_options_path")]
        self.assertEqual(len(named), 1, lines)
        self.assertIn('global_core_options = "true"', lines)
        return Path(named[0].split("=", 1)[1].strip().strip('"')).read_text(encoding="utf-8")

    def test_every_dreamcast_launch_asks_for_a_card_per_game(self):
        # Issue 1213: with nothing chosen, and with no options store at all.
        with TemporaryDirectory() as tmp_dir:
            written = self._dreamcast_options(Path(tmp_dir))
        self.assertIn('reicast_per_content_vmus = "VMU A1"', written)

    def test_the_card_per_game_goes_with_the_players_own_choices(self):
        with TemporaryDirectory() as tmp_dir:
            written = self._dreamcast_options(
                Path(tmp_dir), {"reicast_threaded_rendering": "disabled"}
            )
        self.assertIn('reicast_per_content_vmus = "VMU A1"', written)
        self.assertIn('reicast_threaded_rendering = "disabled"', written)


class ViewportReserveLaunchTests(unittest.TestCase):
    """Issue 1557: our RetroArch keeps the bar's strip clear by itself."""

    def setUp(self):
        self._dir = TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.base = Path(self._dir.name)

    def _launch(self, console, rom, core_name, reserve):
        binary = self.base / "retroarch"
        core = self.base / f"{core_name}{CORE_SUFFIX}"
        binary.write_text("", encoding="utf-8")
        core.write_text("", encoding="utf-8")
        cfg = _DummyConfig(self.base, binary, core)
        launcher = RetroArchLauncher(self.base, cfg)
        with patch.object(RetroArchLauncher, "_reserves_viewport", return_value=reserve) as probe, \
                patch.object(overlay_bar, "prepare_shaders", wraps=overlay_bar.prepare_shaders) as shaders, \
                patch.object(RetroArchLauncher, "_bezel_overlay", return_value=None) as bezel, \
                patch("openemux.core.retroarch_launcher.subprocess.Popen") as popen:
            popen.return_value = Mock()
            proc, error = launcher.launch_process(rom, console)
            _close_log(proc)
        self.assertIsNone(error)
        probe.assert_called_once()
        # The probe asks about the binary the launch runs.
        self.assertEqual(probe.call_args.args[0][0], str(binary))
        return shaders.call_args.kwargs["keep_strip"], bezel.call_args.kwargs["reserve"]

    def test_our_build_drops_the_margin_pass_on_every_console(self):
        for console, rom, core in (("GBA", "/tmp/game.gba", "mgba_libretro"),
                                   ("NDS", "/tmp/game.nds", "desmume_libretro")):
            with self.subTest(console=console):
                keep_strip, reserve = self._launch(console, rom, core, reserve=True)
                self.assertFalse(keep_strip)
                self.assertTrue(reserve)

    def test_a_stock_build_keeps_the_margin_pass_but_not_on_the_ds(self):
        keep_strip, reserve = self._launch("GBA", "/tmp/game.gba", "mgba_libretro", reserve=False)
        self.assertTrue(keep_strip)
        self.assertFalse(reserve)
        keep_strip, _reserve = self._launch("NDS", "/tmp/game.nds", "desmume_libretro", reserve=False)
        self.assertFalse(keep_strip)

    def _loaded_bar(self, console, rom, core_name, reserve, shaders=None):
        """The text of the bar file the launch hands RetroArch (issue 1573)."""
        binary = self.base / "retroarch"
        core = self.base / f"{core_name}{CORE_SUFFIX}"
        binary.write_text("", encoding="utf-8")
        core.write_text("", encoding="utf-8")
        launcher = RetroArchLauncher(self.base, _DummyConfig(self.base, binary, core))
        extra = (patch.object(overlay_bar, "prepare_shaders", return_value=shaders)
                 if shaders is not None else contextlib.nullcontext())
        with patch.object(RetroArchLauncher, "_reserves_viewport", return_value=reserve), extra, \
                patch("openemux.core.retroarch_launcher.subprocess.Popen") as popen:
            popen.return_value = Mock()
            proc, error = launcher.launch_process(rom, console)
            _close_log(proc)
        self.assertIsNone(error)
        cmd = popen.call_args.args[0]
        override = Path(cmd[cmd.index("--appendconfig") + 1]).read_text(encoding="utf-8")
        line = next(line for line in override.splitlines() if line.startswith("input_overlay ="))
        bar = Path(line.split("=", 1)[1].strip().strip('"'))
        return bar.name, bar.read_text(encoding="utf-8")

    def test_the_eye_only_swaps_pages_where_the_shader_swap_does_nothing(self):
        for console, rom, core, reserve, shaders in (
                ("GBA", "/tmp/game.gba", "mgba_libretro", True, None),
                ("NDS", "/tmp/game.nds", "desmume_libretro", True, None),
                # A stock build on the DS: the pair is the same preset twice.
                ("NDS", "/tmp/game.nds", "desmume_libretro", False, None),
                # No pair at all: it would step through RetroArch's own folder.
                ("GBA", "/tmp/game.gba", "mgba_libretro", False, (None, None))):
            with self.subTest(console=console, reserve=reserve, shaders=shaders):
                name, text = self._loaded_bar(console, rom, core, reserve, shaders)
                self.assertEqual(name, overlay_bar.STATIC_CFG_NAME)
                self.assertNotIn("shader_next", text)
                self.assertIn("overlay_next", text)

    def test_the_margin_pass_keeps_its_shader_swap(self):
        name, text = self._loaded_bar("GBA", "/tmp/game.gba", "mgba_libretro", False)
        self.assertEqual(name, overlay_bar.OVERLAY_CFG.name)
        self.assertIn("overlay_next|shader_next", text)

    def test_the_package_folder_keeps_the_bar_as_it_is(self):
        launcher = RetroArchLauncher(self.base, _DummyConfig(self.base, self.base / "ra", self.base / "core"))
        with patch.object(overlay_bar, "write_without_shader_swap") as write, \
                self.assertLogs("openemux.core.retroarch_launcher", level="INFO") as logs:
            self.assertIsNone(launcher._static_overlay(overlay_bar.OVERLAY_DIR, None))
        write.assert_not_called()
        self.assertTrue(any("keeps its shader swap" in line for line in logs.output), logs.output)
        # A bar already written for this launch is the one copied.
        with patch.object(overlay_bar, "write_without_shader_swap", return_value="x") as write:
            self.assertEqual(launcher._static_overlay(self.base, self.base / "bezel.cfg"), "x")
        write.assert_called_once_with(self.base / "bezel.cfg")

    def test_the_build_is_told_by_its_version_and_logged(self):
        launcher = RetroArchLauncher(self.base, _DummyConfig(self.base, self.base / "ra", self.base / "core"))
        for version, expected, words in (("1.22.2-openemux.1", True, "viewport reserve"),
                                         ("1.22.2", False, "margin pass"),
                                         (None, False, "version=unknown")):
            with self.subTest(version=version), \
                    patch.object(retroarch_launcher.retroarch_build, "version_of",
                                 return_value=version) as version_of, \
                    self.assertLogs("openemux.core.retroarch_launcher", level="INFO") as logs:
                self.assertIs(launcher._reserves_viewport(["/opt/ra/retroarch"]), expected)
                self.assertEqual(version_of.call_args.args[0], ["/opt/ra/retroarch"])
                self.assertIn("env", version_of.call_args.kwargs)
                self.assertTrue(any(words in line for line in logs.output), logs.output)

    def test_the_ds_and_3ds_get_the_layout_bar_on_our_build_only(self):
        # Issue 1574: only our build has the hotkey the button sends.
        cfg = _DummyConfig(self.base, self.base / "retroarch", self.base / f"core{CORE_SUFFIX}")
        launcher = RetroArchLauncher(self.base, cfg)
        ours = "1.22.2-openemux.3"
        self.assertIsNone(launcher._layout_overlay("NDS", "desmume_libretro.so", self.base))
        self.assertIsNone(launcher._layout_overlay("NDS", "desmume_libretro.so", self.base, version="1.22.2"))
        # Our build before the hotkey: the button would do nothing.
        self.assertIsNone(launcher._layout_overlay("NDS", "desmume_libretro.so", self.base,
                                                   version="1.22.2-openemux.2"))
        self.assertIsNone(launcher._layout_overlay("GBA", "mgba_libretro.so", self.base, version=ours))
        self.assertEqual(launcher._layout_overlay("NDS", "desmume_libretro.so", self.base, version=ours),
                         self.base / "openemux-bar-dual.cfg")
        cfg.get_ui_settings = lambda: {"translucent_game_bar": True}
        self.assertEqual(launcher._layout_overlay("N3DS", "azahar_libretro.so", self.base, version=ours),
                         self.base / "openemux-bar-dual-translucent.cfg")
        # Citra and melonDS DS too, not only the candidates (issue 1574).
        self.assertEqual(launcher._layout_overlay("N3DS", "citra_libretro.so", self.base, version=ours),
                         self.base / "openemux-bar-dual-translucent.cfg")
        self.assertEqual(launcher._layout_overlay("NDS", "melondsds_libretro.so", self.base, version=ours),
                         self.base / "openemux-bar-dual-translucent.cfg")

    def test_a_ds_launch_lists_its_screen_layouts(self):
        cfg = _DummyConfig(self.base, self.base / "retroarch", self.base / f"desmume_libretro{CORE_SUFFIX}")
        launcher = RetroArchLauncher(self.base, cfg)
        text = Path(launcher._write_runtime_override("NDS", core_filename="desmume_libretro.so")).read_text(
            encoding="utf-8")
        self.assertIn('openemux_screen_layouts = "desmume_screens_layout=top/bottom|', text)
        text = Path(launcher._write_runtime_override("GBA", core_filename="mgba_libretro.so")).read_text(
            encoding="utf-8")
        self.assertNotIn("openemux_screen_layouts", text)

    def test_the_launch_loads_the_layout_bar_with_the_bezel_over_it(self):
        binary = self.base / "retroarch"
        core = self.base / f"desmume_libretro{CORE_SUFFIX}"
        binary.write_text("", encoding="utf-8")
        core.write_text("", encoding="utf-8")
        launcher = RetroArchLauncher(self.base, _DummyConfig(self.base, binary, core))
        for bezel_cfg, expected in ((None, "layout.cfg"), ("bezel.cfg", "bezel.cfg")):
            with self.subTest(bezel=bezel_cfg), \
                    patch.object(RetroArchLauncher, "_reserves_viewport", return_value=True), \
                    patch.object(retroarch_launcher.retroarch_build, "version_of",
                                 return_value="1.22.2-openemux.3"), \
                    patch.object(RetroArchLauncher, "_layout_overlay", return_value="layout.cfg") as layout, \
                    patch.object(RetroArchLauncher, "_bezel_overlay", return_value=bezel_cfg) as bezel, \
                    patch.object(RetroArchLauncher, "_write_runtime_override",
                                 wraps=launcher._write_runtime_override) as override, \
                    patch("openemux.core.retroarch_launcher.subprocess.Popen") as popen:
                popen.return_value = Mock()
                proc, error = launcher.launch_process("/tmp/game.nds", "NDS")
                _close_log(proc)
                self.assertIsNone(error)
                self.assertEqual(layout.call_args.args[:2], ("NDS", core.name))
                self.assertEqual(layout.call_args.kwargs["version"], "1.22.2-openemux.3")
                self.assertEqual(bezel.call_args.kwargs["source"], "layout.cfg")
                self.assertEqual(override.call_args.kwargs["overlay_cfg"], expected)

    def test_the_bezel_shrinks_on_every_console_and_bar_with_our_build(self):
        cfg = _DummyConfig(self.base, self.base / "retroarch", self.base / f"core{CORE_SUFFIX}")
        cfg.get_bezel_settings = lambda: {
            "console_overrides": {"NDS": "simple", "MD": "simple"}, "custom_names": {},
            "custom_dir": self.base / "bezels"}
        launcher = RetroArchLauncher(self.base, cfg)
        with patch.object(retroarch_launcher.bezels, "resolve_image", return_value=self.base / "b.png"), \
                patch.object(overlay_bar, "write_bezel_overlay", return_value="x") as write:
            # The DS, and no shader pipeline at all: the reserve needs none.
            launcher._bezel_overlay("NDS", self.base, None, reserve=True)
            self.assertTrue(write.call_args.kwargs["margin_active"])
            cfg.get_ui_settings = lambda: {"translucent_game_bar": True}
            launcher._bezel_overlay("MD", self.base, self.base / "pair", reserve=True)
            self.assertTrue(write.call_args.kwargs["margin_active"])
            self.assertTrue(write.call_args.kwargs["translucent"])
            # A stock build: the margin pass keeps the strip, translucent bar
            # included (issue 1546), but not on the DS, nor without shaders.
            launcher._bezel_overlay("MD", self.base, self.base / "pair")
            self.assertTrue(write.call_args.kwargs["margin_active"])
            launcher._bezel_overlay("NDS", self.base, self.base / "pair")
            self.assertFalse(write.call_args.kwargs["margin_active"])
            launcher._bezel_overlay("MD", self.base, None)
            self.assertFalse(write.call_args.kwargs["margin_active"])


if __name__ == "__main__":
    unittest.main()


class _ResolutionCase(unittest.TestCase):
    """A launcher over a throwaway tree, for the "where is it?" lookups."""

    def setUp(self):
        self._dir = TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.base = Path(self._dir.name)
        self.config = _DummyConfig(
            self.base, self.base / "retroarch", self.base / f"mgba_libretro{CORE_SUFFIX}"
        )
        self.launcher = RetroArchLauncher(self.base, self.config)


class FindingRetroArchTests(_ResolutionCase):
    def test_macos_falls_back_to_an_installed_app(self):
        # A RetroArch.app is never on PATH; it is found where users put it.
        self.config.binary_path = "retroarch"
        app = "/Applications/RetroArch.app/Contents/MacOS/RetroArch"
        with patch("openemux.core.retroarch_launcher.shutil.which", return_value=None), patch(
            "openemux.core.retroarch_launcher.installed_retroarch_apps", return_value=[Path(app)]
        ):
            self.assertEqual(self.launcher._resolve_retroarch_binary(), app)

    def test_nothing_installed_anywhere_resolves_to_none(self):
        self.config.binary_path = "retroarch"
        with patch("openemux.core.retroarch_launcher.shutil.which", return_value=None), patch(
            "openemux.core.retroarch_launcher.installed_retroarch_apps", return_value=[]
        ):
            self.assertIsNone(self.launcher._resolve_retroarch_binary())

    def test_a_configured_path_that_is_there_wins(self):
        binary = self.base / "retroarch"
        binary.write_text("#!/bin/sh\n", encoding="utf-8")
        self.assertEqual(self.launcher._resolve_retroarch_binary(), str(binary))

    def test_a_bare_name_is_looked_up_on_the_path(self):
        self.config.binary_path = "retroarch"
        with patch(
            "openemux.core.retroarch_launcher.shutil.which",
            return_value="/usr/bin/retroarch",
        ):
            self.assertEqual(
                self.launcher._resolve_retroarch_binary(), "/usr/bin/retroarch"
            )

    def test_the_vendored_build_is_the_next_place_looked(self):
        self.config.binary_path = "retroarch"
        vendored = self.base / VENDORED_RETROARCH
        vendored.parent.mkdir(parents=True, exist_ok=True)
        vendored.write_text("#!/bin/sh\n", encoding="utf-8")
        with patch(
            "openemux.core.retroarch_launcher.shutil.which", return_value=None
        ):
            self.assertEqual(
                self.launcher._resolve_retroarch_binary(), str(vendored)
            )

    def test_a_vendored_appimage_is_looked_for_too(self):
        self.config.binary_path = "retroarch"
        appimage = self.base / "vendors" / "retroarch.AppImage"
        appimage.parent.mkdir(parents=True, exist_ok=True)
        appimage.write_text("appimage", encoding="utf-8")
        with patch(
            "openemux.core.retroarch_launcher.shutil.which", return_value=None
        ):
            self.assertEqual(
                self.launcher._resolve_retroarch_binary(), str(appimage)
            )


class FindingACoreTests(_ResolutionCase):
    def test_a_hint_that_is_an_absolute_path_is_used_as_it_is(self):
        core = self.base / f"snes9x_libretro{CORE_SUFFIX}"
        core.write_bytes(b"core")
        self.assertEqual(self.launcher._resolve_core_hint(str(core)), str(core))

    def test_a_hint_that_only_exists_relative_to_the_process_is_used(self):
        # The project-relative candidate is tried first; this is the other one.
        with patch.object(
            Path,
            "exists",
            autospec=True,
            side_effect=lambda self: str(self) == f"cores/snes9x_libretro{CORE_SUFFIX}",
        ):
            self.assertEqual(
                self.launcher._resolve_core_hint(f"cores/snes9x_libretro{CORE_SUFFIX}"),
                f"cores/snes9x_libretro{CORE_SUFFIX}",
            )

    def test_a_relative_hint_is_resolved_against_the_project(self):
        core = self.base / "cores" / f"snes9x_libretro{CORE_SUFFIX}"
        core.parent.mkdir(parents=True)
        core.write_bytes(b"core")
        self.assertEqual(
            self.launcher._resolve_core_hint(f"cores/snes9x_libretro{CORE_SUFFIX}"),
            str(core),
        )

    def test_a_hint_naming_nothing_that_exists_resolves_to_nothing(self):
        self.assertIsNone(self.launcher._resolve_core_hint("cores/gone.so"))

    def test_a_bare_filename_hint_goes_through_the_core_directories(self):
        with patch.object(
            RetroArchLauncher, "_resolve_core_name", return_value="/cores/snes9x.so"
        ) as resolve:
            self.assertEqual(
                self.launcher._resolve_core_hint(f"snes9x_libretro{CORE_SUFFIX}"),
                "/cores/snes9x.so",
            )
        resolve.assert_called_once_with(f"snes9x_libretro{CORE_SUFFIX}")

    def test_an_empty_hint_resolves_to_nothing(self):
        self.assertIsNone(self.launcher._resolve_core_hint(""))

    def test_a_bare_filename_is_looked_up_in_the_core_directories(self):
        core_dir = self.base / "vendors" / "retroarch-assets" / "cores"
        core_dir.mkdir(parents=True)
        core = core_dir / f"snes9x_libretro{CORE_SUFFIX}"
        core.write_bytes(b"core")
        with patch.object(
            RetroArchLauncher, "_core_search_dirs", return_value=[str(core_dir)]
        ):
            self.assertEqual(
                self.launcher._resolve_core_name(f"snes9x_libretro{CORE_SUFFIX}"),
                str(core),
            )

    def test_no_filename_at_all_resolves_to_nothing(self):
        self.assertIsNone(self.launcher._resolve_core_name(""))

    def test_the_search_covers_the_users_own_retroarch_too(self):
        # Searched, never written to.
        dirs = self.launcher._core_search_dirs()
        self.assertTrue(any("retroarch" in entry for entry in dirs))


class TheHostFlatpakFallbackTests(_ResolutionCase):
    def _prefix(self, **kwargs):
        return self.launcher._flatpak_fallback_prefix(**kwargs)

    def test_a_machine_with_no_flatpak_at_all_has_no_fallback(self):
        with patch(
            "openemux.core.retroarch_launcher.shutil.which", return_value=None
        ):
            self.assertIsNone(self._prefix())

    def test_a_machine_that_lists_the_flatpak_uses_it(self):
        with patch(
            "openemux.core.retroarch_launcher.shutil.which", return_value="/bin/flatpak"
        ), patch(
            "openemux.core.retroarch_launcher.subprocess.run",
            return_value=Mock(returncode=0),
        ):
            self.assertEqual(self._prefix()[:2], ["flatpak", "run"])

    def test_a_machine_without_it_installed_has_no_fallback(self):
        with patch(
            "openemux.core.retroarch_launcher.shutil.which", return_value="/bin/flatpak"
        ), patch(
            "openemux.core.retroarch_launcher.subprocess.run",
            return_value=Mock(returncode=1),
        ):
            self.assertIsNone(self._prefix())

    def test_a_flatpak_that_cannot_be_asked_has_no_fallback(self):
        with patch(
            "openemux.core.retroarch_launcher.shutil.which", return_value="/bin/flatpak"
        ), patch(
            "openemux.core.retroarch_launcher.subprocess.run",
            side_effect=OSError("no flatpak"),
        ):
            self.assertIsNone(self._prefix())


class TheInheritedCoreOptionsTests(_ResolutionCase):
    """What the user already configured for a core inside RetroArch itself."""

    def setUp(self):
        super().setUp()
        # The XDG RetroArch on Linux, whatever machine runs the suite.
        for patcher in (
            patch("openemux.core.retroarch_launcher.IS_WINDOWS", False),
            patch("openemux.core.retroarch_launcher.IS_MACOS", False),
            patch.dict("openemux.core.retroarch_launcher.os.environ", {}, clear=True),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_a_core_with_no_option_prefix_inherits_nothing(self):
        self.assertEqual(self.launcher._inherited_core_options(""), {})

    def test_a_machine_with_no_retroarch_config_inherits_nothing(self):
        with patch.object(Path, "home", classmethod(lambda _cls: self.base)):
            self.assertEqual(
                self.launcher._inherited_core_options("mednafen_psx_hw_libretro.so"), {}
            )

    def test_the_file_is_recognised_by_the_options_it_holds(self):
        # The display name is its own lookup; the prefix is not.
        config_root = self.base / ".config" / "retroarch" / "config" / "Beetle PSX HW"
        config_root.mkdir(parents=True)
        (config_root / "Beetle PSX HW.opt").write_text(
            'beetle_psx_hw_internal_resolution = "2x"\n', encoding="utf-8"
        )
        with patch.object(Path, "home", classmethod(lambda _cls: self.base)):
            values = self.launcher._inherited_core_options("mednafen_psx_hw_libretro.so")
        self.assertEqual(values.get("beetle_psx_hw_internal_resolution"), "2x")

    def test_a_file_that_belongs_to_another_core_is_not_inherited(self):
        config_root = self.base / ".config" / "retroarch" / "config" / "Snes9x"
        config_root.mkdir(parents=True)
        (config_root / "Snes9x.opt").write_text(
            'snes9x_overclock = "enabled"\n', encoding="utf-8"
        )
        with patch.object(Path, "home", classmethod(lambda _cls: self.base)):
            self.assertEqual(
                self.launcher._inherited_core_options("mednafen_psx_hw_libretro.so"), {}
            )

    def test_a_per_game_override_is_never_taken_as_the_base(self):
        # Gambatte/Alleyway.opt sorts before Gambatte/Gambatte.opt; with
        # global_core_options on, taking it would give every game its values.
        config_root = self.base / ".config" / "retroarch" / "config" / "Gambatte"
        config_root.mkdir(parents=True)
        (config_root / "Alleyway.opt").write_text(
            'gambatte_gb_colorization = "SGB"\n', encoding="utf-8"
        )
        (config_root / "Gambatte.opt").write_text(
            'gambatte_gb_colorization = "auto"\n', encoding="utf-8"
        )
        with patch.object(Path, "home", classmethod(lambda _cls: self.base)):
            values = self.launcher._inherited_core_options("gambatte_libretro.so")
        self.assertEqual(values.get("gambatte_gb_colorization"), "auto")

    def test_only_overrides_and_no_per_core_file_inherits_nothing(self):
        config_root = self.base / ".config" / "retroarch" / "config" / "Gambatte"
        config_root.mkdir(parents=True)
        (config_root / "Alleyway.opt").write_text(
            'gambatte_gb_colorization = "SGB"\n', encoding="utf-8"
        )
        with patch.object(Path, "home", classmethod(lambda _cls: self.base)):
            self.assertEqual(self.launcher._inherited_core_options("gambatte_libretro.so"), {})

    def test_a_config_directory_that_cannot_be_listed_inherits_nothing(self):
        config_root = self.base / ".config" / "retroarch" / "config"
        config_root.mkdir(parents=True)
        with patch.object(Path, "home", classmethod(lambda _cls: self.base)), patch.object(
            Path, "glob", side_effect=OSError("permission denied")
        ):
            self.assertEqual(
                self.launcher._inherited_core_options("mednafen_psx_hw_libretro.so"), {}
            )


class TheRetroArchOptionsFolderTests(_ResolutionCase):
    """Where the launched RetroArch keeps its per-core options (issue 1317)."""

    FLATPAK = ["flatpak", "run", "--die-with-parent", "org.libretro.RetroArch"]

    def setUp(self):
        super().setUp()
        for patcher in (
            patch("openemux.core.retroarch_launcher.IS_WINDOWS", False),
            patch("openemux.core.retroarch_launcher.IS_MACOS", False),
            patch.dict("openemux.core.retroarch_launcher.os.environ", {}, clear=True),
            patch.object(Path, "home", classmethod(lambda _cls: self.base)),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _flycast_opt(self, folder):
        opt = folder / "Flycast" / "Flycast.opt"
        opt.parent.mkdir(parents=True)
        opt.write_text(
            'reicast_internal_resolution = "1920x1440"\n'
            'reicast_threaded_rendering = "enabled"\n',
            encoding="utf-8",
        )

    def _inherited(self, launch_prefix):
        return self.launcher._inherited_core_options(
            f"flycast_libretro{CORE_SUFFIX}", launch_prefix
        ).get("reicast_internal_resolution")

    def test_the_default_is_config_beside_the_xdg_retroarch_cfg(self):
        self.assertEqual(
            self.launcher._retroarch_options_dir(["retroarch"]),
            self.base / ".config" / "retroarch" / "config",
        )

    def test_the_retroarch_flatpak_reads_its_own(self):
        self._flycast_opt(
            self.base / ".var" / "app" / "org.libretro.RetroArch" / "config" / "retroarch" / "config"
        )
        self.assertEqual(self._inherited(self.FLATPAK), "1920x1440")

    def test_xdg_config_home_is_followed(self):
        with patch.dict(
            "openemux.core.retroarch_launcher.os.environ",
            {"XDG_CONFIG_HOME": str(self.base / "xdg")},
        ):
            self._flycast_opt(self.base / "xdg" / "retroarch" / "config")
            self.assertEqual(self._inherited(["retroarch"]), "1920x1440")

    def test_rgui_config_directory_wins_when_set(self):
        cfg = self.base / ".config" / "retroarch" / "retroarch.cfg"
        cfg.parent.mkdir(parents=True)
        cfg.write_text(f'rgui_config_directory = "{self.base / "mine"}"\n', encoding="utf-8")
        self._flycast_opt(self.base / "mine")
        self.assertEqual(self._inherited(["retroarch"]), "1920x1440")

    def test_rgui_config_directory_set_to_default_is_retroarchs_default(self):
        cfg = self.base / ".config" / "retroarch" / "retroarch.cfg"
        cfg.parent.mkdir(parents=True)
        cfg.write_text('rgui_config_directory = "default"\n', encoding="utf-8")
        self.assertEqual(
            self.launcher._retroarch_options_dir(["retroarch"]),
            self.base / ".config" / "retroarch" / "config",
        )

    def test_a_config_flag_is_read_but_does_not_move_the_default(self):
        # RetroArch derives its default from where it is installed, not from
        # the file --config names; what that file sets still counts.
        other = self.base / "elsewhere" / "ra.cfg"
        other.parent.mkdir(parents=True)
        other.write_text("", encoding="utf-8")
        self.config.get_retroarch_extra_flags = lambda: ["--config", str(other)]
        self.assertEqual(
            self.launcher._retroarch_options_dir(["retroarch"]),
            self.base / ".config" / "retroarch" / "config",
        )
        other.write_text(f'rgui_config_directory = "{self.base / "mine"}"\n', encoding="utf-8")
        self.assertEqual(self.launcher._retroarch_options_dir(["retroarch"]), self.base / "mine")

    def test_windows_portable_reads_config_beside_the_executable(self):
        with patch("openemux.core.retroarch_launcher.IS_WINDOWS", True):
            self.assertEqual(
                self.launcher._retroarch_options_dir([str(self.base / "ra" / "retroarch.exe")]),
                self.base / "ra" / "config",
            )

    def test_a_portable_relative_folder_is_beside_the_executable(self):
        exe = self.base / "ra" / "retroarch.exe"
        cfg = exe.parent / "retroarch.cfg"
        cfg.parent.mkdir(parents=True)
        cfg.write_text('rgui_config_directory = ":\\myconfig"\n', encoding="utf-8")
        with patch("openemux.core.retroarch_launcher.IS_WINDOWS", True):
            self.assertEqual(
                self.launcher._retroarch_options_dir([str(exe)]), exe.parent / "myconfig"
            )

    def test_a_portable_relative_folder_on_the_flatpak_is_the_default(self):
        # The Flatpak's prefix starts with "flatpak", not the executable, so
        # ":" names no folder the host can see: RetroArch's default is used.
        cfg = (
            self.base / ".var" / "app" / "org.libretro.RetroArch"
            / "config" / "retroarch" / "retroarch.cfg"
        )
        cfg.parent.mkdir(parents=True)
        cfg.write_text('rgui_config_directory = ":/config"\n', encoding="utf-8")
        self.assertEqual(self.launcher._retroarch_options_dir(self.FLATPAK), cfg.parent / "config")

    def test_macos_keeps_them_beside_retroarch_cfg(self):
        support = self.base / "Library" / "Application Support" / "RetroArch"
        with patch("openemux.core.retroarch_launcher.IS_MACOS", True), patch(
            "openemux.core.retroarch_launcher.MACOS_RETROARCH_SUPPORT", str(support)
        ):
            self.assertEqual(
                self.launcher._retroarch_options_dir(["/Applications/RetroArch.app/Contents/MacOS/RetroArch"]),
                support / "config",
            )

    def test_a_dreamcast_launch_on_the_flatpak_keeps_the_users_options(self):
        # The per-game memory card option makes every Dreamcast launch write
        # its own file; the user's Flycast options go in it too.
        self._flycast_opt(
            self.base / ".var" / "app" / "org.libretro.RetroArch" / "config" / "retroarch" / "config"
        )
        self.config.core_options = CoreOptionsStore(self.base / "core_options.json")
        override = Path(self.launcher._write_runtime_override(
            "DC", core_filename=f"flycast_libretro{CORE_SUFFIX}", launch_prefix=self.FLATPAK,
        )).read_text(encoding="utf-8")
        line = next(
            l for l in override.splitlines() if l.startswith("core_options_path")
        )
        text = Path(line.split("=", 1)[1].strip().strip('"')).read_text(encoding="utf-8")
        self.assertIn('reicast_internal_resolution = "1920x1440"', text)
        self.assertIn("reicast_per_content_vmus", text)


class WhenNothingCanLaunchTests(_ResolutionCase):
    def test_a_machine_with_a_retroarch_flatpak_uses_it_as_a_last_resort(self):
        self.config.binary_path = "retroarch"
        with patch.object(
            RetroArchLauncher, "_resolve_retroarch_binary", return_value=None
        ), patch.object(
            RetroArchLauncher,
            "_flatpak_fallback_prefix",
            return_value=["flatpak", "run", "org.libretro.RetroArch"],
        ):
            prefix, error = self.launcher._launch_prefix()
        self.assertIsNone(error)
        self.assertEqual(prefix[0], "flatpak")

    def test_a_machine_with_nothing_at_all_names_every_way_out(self):
        with patch.object(
            RetroArchLauncher, "_resolve_retroarch_binary", return_value=None
        ), patch.object(
            RetroArchLauncher, "_flatpak_fallback_prefix", return_value=None
        ):
            prefix, error = self.launcher._launch_prefix()
        self.assertIsNone(prefix)
        for hint in ("distribution", "flatpak install", "runtime.retroarch.binary"):
            self.assertIn(hint, error)

    def test_a_console_with_no_core_anywhere_names_what_it_tried(self):
        with patch.object(
            RetroArchLauncher, "_find_core_path", return_value=None
        ), patch.object(
            RetroArchLauncher, "_launch_prefix", return_value=(["retroarch"], None)
        ):
            proc, error = self.launcher._launch_process("/roms/SFC/a.sfc", "SFC")
        self.assertIsNone(proc)
        self.assertIn("No RetroArch core found for SFC", error)

    def test_a_launch_prefix_that_failed_stops_the_launch_there(self):
        with patch.object(
            RetroArchLauncher, "_launch_prefix", return_value=(None, "no retroarch")
        ):
            proc, error = self.launcher._launch_process("/roms/SFC/a.sfc", "SFC")
        self.assertIsNone(proc)
        self.assertEqual(error, "no retroarch")

    def test_a_core_that_cannot_be_started_is_reported_not_raised(self):
        core = self.base / f"mgba_libretro{CORE_SUFFIX}"
        core.write_bytes(b"core")
        (self.base / "retroarch").write_text("#!/bin/sh\n", encoding="utf-8")
        with patch(
            "openemux.core.retroarch_launcher.subprocess.Popen",
            side_effect=OSError("no such file"),
        ):
            with self.assertLogs("openemux.core.retroarch_launcher", level="WARNING"):
                proc, error = self.launcher._launch_process("/roms/SFC/a.sfc", "SFC")
        self.assertIsNone(proc)
        self.assertIn("Failed to launch RetroArch", error)


class TheCommandPipeTests(_ResolutionCase):
    """RetroArch gets a stdin pipe exactly when that is the command channel.

    The pipe is the whole of the channel outside Windows: no pipe, and the
    override's ``stdin_cmd_enable`` has nothing to read from.
    """

    def _popen_kwargs(self):
        core = self.base / f"mgba_libretro{CORE_SUFFIX}"
        core.write_bytes(b"core")
        (self.base / "retroarch").write_text("#!/bin/sh\n", encoding="utf-8")
        with patch("openemux.core.retroarch_launcher.subprocess.Popen") as popen:
            popen.return_value = Mock(pid=1)
            self.launcher._launch_process("/roms/SFC/a.sfc", "SFC")
        _close_log(popen.return_value)
        return popen.call_args.kwargs

    def test_outside_windows_retroarch_reads_its_commands_from_a_pipe(self):
        with patch.object(retroarch_command, "IS_WINDOWS", False):
            self.assertIs(self._popen_kwargs()["stdin"], subprocess.PIPE)

    def test_on_windows_stdin_is_left_as_it_was(self):
        with patch.object(retroarch_command, "IS_WINDOWS", True):
            self.assertIsNone(self._popen_kwargs()["stdin"])


class TheRuntimeOverrideCornersTests(_ResolutionCase):
    def test_a_per_rom_shader_wins_over_the_console_setting(self):
        core = self.base / f"mgba_libretro{CORE_SUFFIX}"
        core.write_bytes(b"core")
        (self.base / "retroarch").write_text("#!/bin/sh\n", encoding="utf-8")
        self.config.get_shader_for_rom = lambda _rom, _console: "crt"
        with patch("openemux.core.retroarch_launcher.subprocess.Popen") as popen:
            popen.return_value = Mock(pid=1)
            self.launcher._launch_process("/roms/SFC/a.sfc", "SFC")
        _close_log(popen.return_value)

    def test_the_dpad_can_stand_in_for_the_stick_on_a_pad_only(self):
        # A keyboard already has the stick on i/j/k/l (issue #158).
        self.config.input_profile = {
            "active_device": "gamepad_p1",
            "dpad_drives_analog": True,
            "devices": {
                "gamepad_p1": {
                    "type": "gamepad",
                    "bindings": {"up": "h0up", "down": "h0down"},
                },
                "keyboard": {"type": "keyboard", "bindings": {"up": "up"}},
            },
        }
        path = self.launcher._write_runtime_override("SFC")
        text = Path(path).read_text(encoding="utf-8")
        self.assertIn("input_player1_l_y_minus", text)

    def test_a_controller_type_reaches_every_enabled_port(self):
        self.config.input_profile = {
            "active_device": "gamepad_p1",
            "controller_type": 517,
            "devices": {
                "gamepad_p1": {"type": "gamepad", "bindings": {}},
                "gamepad_p2": {"type": "gamepad", "bindings": {}, "enabled": True},
            },
        }
        path = self.launcher._write_runtime_override("PS")
        text = Path(path).read_text(encoding="utf-8")
        self.assertIn("input_libretro_device_p1", text)
        self.assertIn("input_libretro_device_p2", text)


    def _controller_type(self, value, port2=False):
        devices = {"gamepad_p1": {"type": "gamepad", "bindings": {}}}
        if port2:
            devices["gamepad_p2"] = {"type": "gamepad", "bindings": {}, "enabled": True}
        self.config.input_profile = {
            "active_device": "gamepad_p1",
            "controller_type": value,
            "devices": devices,
        }

    def _override(self, console, core):
        path = self.launcher._write_runtime_override(console, core_filename=core)
        return Path(path).read_text(encoding="utf-8")

    def test_a_playstation_dualshock_goes_where_retroarch_reads_it(self):
        # RetroArch reads a port's device from a remap file only: from the
        # appended config alone the game started on the digital pad (issue 1526).
        self._controller_type(517, port2=True)
        text = self._override("PS", "mednafen_psx_libretro.so")
        folder = self.config.get_runtime_dir() / "remaps"
        self.assertIn(f'input_remapping_directory = "{folder}"', text)
        self.assertIn('auto_remaps_enable = "true"', text)
        self.assertIn('input_remap_sort_by_controller_enable = "false"', text)
        self.assertEqual(
            (folder / "Beetle PSX" / "Beetle PSX.rmp").read_text(encoding="utf-8"),
            'input_libretro_device_p1 = "517"\ninput_libretro_device_p2 = "517"\n',
        )

    def test_the_mega_drive_and_snes_types_go_there_too(self):
        folder = self.config.get_runtime_dir() / "remaps"
        self._controller_type(513)
        self._override("MD", "genesis_plus_gx_libretro.so")
        self.assertEqual(
            (folder / "Genesis Plus GX" / "Genesis Plus GX.rmp").read_text(encoding="utf-8"),
            'input_libretro_device_p1 = "513"\n',
        )
        self._controller_type(257)
        self._override("SFC", "snes9x_libretro.so")
        self.assertEqual(
            (folder / "Snes9x" / "Snes9x.rmp").read_text(encoding="utf-8"),
            'input_libretro_device_p1 = "257"\n',
        )
        # Only this launch's core has a file to read.
        self.assertFalse((folder / "Genesis Plus GX").exists())

    def test_no_controller_type_writes_no_remap_file(self):
        self._controller_type(None)
        text = self._override("PS", "mednafen_psx_libretro.so")
        self.assertNotIn("input_remapping_directory", text)
        self.assertIn('auto_remaps_enable = "false"', text)
        self.assertFalse((self.config.get_runtime_dir() / "remaps").exists())

    def test_a_core_whose_ids_are_not_known_keeps_its_default(self):
        self._controller_type(517)
        with self.assertLogs("openemux.core.retroarch_launcher", level="INFO") as logs:
            text = self._override("PS", "swanstation_libretro.so")
        self.assertNotIn("input_remapping_directory", text)
        self.assertFalse((self.config.get_runtime_dir() / "remaps").exists())
        self.assertTrue(
            any("controller type 517 not sent to swanstation_libretro.so" in line for line in logs.output)
        )

    def test_a_launch_without_a_core_or_on_the_wii_is_left_to_its_own(self):
        self._controller_type(517)
        self.assertEqual(self.launcher._port_device_overrides("PS", None), {})
        self.config.input_profile["controller_type"] = 769
        self.assertEqual(self.launcher._port_device_overrides("WII", "dolphin_libretro.so"), {})


class WritingTheCoreOptionsTests(_ResolutionCase):
    def test_a_file_that_cannot_be_written_is_reported_not_raised(self):
        store = CoreOptionsStore(self.base / "core_options.json")
        store.set_for_console("PS", "mednafen_psx_hw_libretro.so",
                              "beetle_psx_hw_internal_resolution", "2x")
        self.config.core_options = store
        with patch.object(Path, "write_text", side_effect=OSError("read-only")):
            with self.assertLogs("openemux.core.retroarch_launcher", level="WARNING"):
                self.assertIsNone(
                    self.launcher._write_core_options(
                        "PS", "mednafen_psx_hw_libretro.so",
                        self.base / "runtime", "stamp",
                    )
                )


class KillingAStuckGameTests(_ResolutionCase):
    def test_a_process_that_will_not_die_is_reported_not_raised(self):
        proc = Mock()
        proc.kill.side_effect = OSError("no such process")
        with self.assertLogs("openemux.core.retroarch_launcher", level="WARNING"):
            self.assertFalse(self.launcher.kill_process(proc))


class ThePathsThatAreTriedInOrderTests(_ResolutionCase):
    def test_a_configured_relative_path_falls_back_to_the_working_directory(self):
        # The project-relative candidate is tried first; this is the other one.
        core = Path(self._dir.name) / "elsewhere" / f"snes9x_libretro{CORE_SUFFIX}"
        core.parent.mkdir(parents=True)
        core.write_bytes(b"core")
        with patch.object(Path, "cwd", classmethod(lambda _cls: core.parent)):
            hint = self.launcher._resolve_core_hint(str(core))
        self.assertEqual(hint, str(core))

    def test_a_console_with_no_hint_falls_through_to_the_known_core_names(self):
        self.config.core_hints = []
        with patch.object(
            RetroArchLauncher, "_resolve_core_name", return_value=None
        ):
            self.assertIsNone(self.launcher._find_core_path("SFC"))

    def test_a_known_core_name_that_resolves_is_the_answer(self):
        self.config.core_hints = []
        with patch.object(
            RetroArchLauncher, "_resolve_core_name", return_value="/cores/snes9x.so"
        ):
            self.assertEqual(self.launcher._find_core_path("SFC"), "/cores/snes9x.so")

    def test_a_bundled_core_directory_joins_the_search(self):
        # Patched where the list is built: the launcher searches the pickers'
        # list rather than keeping one of its own.
        with patch(
            "openemux.core.cores.bundled_core_dir",
            return_value=Path("/bundle/cores"),
        ):
            self.assertIn("/bundle/cores", self.launcher._core_search_dirs())

    def test_a_configured_binary_that_only_exists_where_it_says_is_used(self):
        binary = Path(self._dir.name) / "elsewhere" / "retroarch"
        binary.parent.mkdir(parents=True)
        binary.write_text("#!/bin/sh\n", encoding="utf-8")
        self.config.binary_path = str(binary)
        self.assertEqual(self.launcher._resolve_retroarch_binary(), str(binary))


class TheLastResortLookupsTests(_ResolutionCase):
    def test_a_relative_binary_that_only_exists_beside_the_process_is_used(self):
        # The project-relative candidate is tried first; this is the fallback
        # for a working directory that happens to hold it.
        self.config.binary_path = "retroarch"
        with patch.object(
            Path, "exists", autospec=True, side_effect=lambda self: str(self) == "retroarch"
        ):
            self.assertEqual(self.launcher._resolve_retroarch_binary(), "retroarch")

    def test_a_retroarch_the_distribution_installed_is_the_final_fallback(self):
        # On ARM, where libretro publishes no build, this is the normal case.
        self.config.binary_path = "retroarch"
        with patch(
            "openemux.core.retroarch_launcher.shutil.which",
            side_effect=[None, "/usr/bin/retroarch"],
        ):
            self.assertEqual(
                self.launcher._resolve_retroarch_binary(), "/usr/bin/retroarch"
            )

    def test_a_machine_with_no_retroarch_at_all_resolves_to_nothing(self):
        self.config.binary_path = "retroarch"
        with patch(
            "openemux.core.retroarch_launcher.shutil.which", return_value=None
        ):
            self.assertIsNone(self.launcher._resolve_retroarch_binary())

    def test_on_arm_the_missing_core_message_says_why_it_may_not_exist(self):
        # Telling somebody to configure a core that was never built for their
        # machine sends them looking for a file they cannot get (issue #119).
        with patch.object(
            RetroArchLauncher, "_find_core_path", return_value=None
        ), patch.object(
            RetroArchLauncher, "_launch_prefix", return_value=(["retroarch"], None)
        ), patch("openemux.core.retroarch_launcher.MACHINE", "aarch64"):
            _proc, error = self.launcher._launch_process("/roms/SFC/a.sfc", "SFC")
        self.assertIn("aarch64", error)

    def _launch_env(self, environ):
        core = self.base / f"mgba_libretro{CORE_SUFFIX}"
        core.write_bytes(b"core")
        (self.base / "retroarch").write_text("#!/bin/sh\n", encoding="utf-8")
        with patch.object(retroarch_launcher, "IS_WINDOWS", False), patch.object(
            retroarch_launcher, "IS_MACOS", False
        ), patch.dict(retroarch_launcher.os.environ, environ), patch(
            "openemux.core.retroarch_launcher.subprocess.Popen"
        ) as popen:
            popen.return_value = Mock(pid=1)
            self.launcher._launch_process("/roms/SFC/a.sfc", "SFC")
        _close_log(popen.return_value)
        return popen.call_args.kwargs["env"]

    def test_retroarch_is_handed_a_wayland_display_that_does_not_exist(self):
        # Issue #1398: with the name merely unset it connected to wayland-0.
        env = self._launch_env({"DISPLAY": ":1", "WAYLAND_DISPLAY": "wayland-0"})
        self.assertEqual(env["WAYLAND_DISPLAY"], retroarch_launcher.NO_WAYLAND_DISPLAY)
        self.assertEqual(env["DISPLAY"], ":1")

    def test_retroarch_keeps_the_wayland_session_when_there_is_no_x_display(self):
        env = self._launch_env({"DISPLAY": "", "WAYLAND_DISPLAY": "wayland-0"})
        self.assertEqual(env["WAYLAND_DISPLAY"], "wayland-0")

    def _strip_calls(self, x11):
        core = self.base / f"mgba_libretro{CORE_SUFFIX}"
        core.write_bytes(b"core")
        (self.base / "retroarch").write_text("#!/bin/sh\n", encoding="utf-8")
        with patch(
            "openemux.core.retroarch_launcher.x11_display_available", return_value=x11
        ), patch("openemux.core.retroarch_launcher.x11_only_env") as strip, patch(
            "openemux.core.retroarch_launcher.subprocess.Popen"
        ) as popen:
            strip.side_effect = lambda env: dict(env)
            popen.return_value = Mock(pid=1)
            self.launcher._launch_process("/roms/SFC/a.sfc", "SFC")
        _close_log(popen.return_value)
        return strip.call_count

    def test_a_launch_where_x_exists_strips_the_wayland_pointers(self):
        # RetroArch would otherwise pick its native Wayland driver, where the
        # bar's clicks and the window title were never validated (#469).
        self.assertEqual(self._strip_calls(x11=True), 1)

    def test_a_launch_with_no_x_display_leaves_the_environment_alone(self):
        self.assertEqual(self._strip_calls(x11=False), 0)

    def test_a_launch_that_fails_closes_the_log_it_opened(self):
        # One leaked descriptor per failed launch, otherwise.
        core = self.base / f"mgba_libretro{CORE_SUFFIX}"
        core.write_bytes(b"core")
        (self.base / "retroarch").write_text("#!/bin/sh\n", encoding="utf-8")
        with patch(
            "openemux.core.retroarch_launcher.subprocess.Popen",
            side_effect=OSError("ENOEXEC"),
        ):
            with self.assertLogs("openemux.core.retroarch_launcher", level="WARNING"):
                proc, error = self.launcher._launch_process("/roms/SFC/a.sfc", "SFC")
        self.assertIsNone(proc)
        self.assertIn("ENOEXEC", error)

    def test_a_log_handle_that_will_not_close_does_not_hide_the_error(self):
        core = self.base / f"mgba_libretro{CORE_SUFFIX}"
        core.write_bytes(b"core")
        (self.base / "retroarch").write_text("#!/bin/sh\n", encoding="utf-8")

        class _Handle:
            def close(self):
                raise OSError("already closed")

            def write(self, _text):
                return None

            def flush(self):
                return None

        # The bar's files are staged before the log opens; with every open()
        # faked, the copy has nothing real to read.
        with patch("builtins.open", return_value=_Handle()), patch(
            "openemux.core.retroarch_launcher.subprocess.Popen",
            side_effect=OSError("ENOEXEC"),
        ), patch(
            "openemux.core.retroarch_launcher.overlay_bar.stage_assets",
            return_value=overlay_bar.OVERLAY_DIR,
        ), patch.object(RetroArchLauncher, "_capture_base", return_value=None):
            with self.assertLogs("openemux.core.retroarch_launcher", level="WARNING"):
                proc, error = self.launcher._launch_process("/roms/SFC/a.sfc", "SFC")
        self.assertIsNone(proc)
        self.assertIn("ENOEXEC", error)


class TheInputBaselineTests(unittest.TestCase):
    """OpenEmux owns the whole input configuration in its launches (issue #759).

    A user's retroarch.cfg with a remapped player-1 button, a rebound stock
    hotkey, keyboard binds for port 2 and a gamepad menu combo: none of it may
    reach the game, the file must come out byte-identical, and the launch log
    has to name the keys that were overridden.
    """

    USER_CFG = (
        'input_player1_a = "t"\n'
        'input_exit_emulator = "q"\n'
        'input_player2_a = "k"\n'
        'input_menu_toggle_gamepad_combo = "2"\n'
        'input_menu_toggle = "f1"\n'
        'video_driver = "vulkan"\n'
    )

    def _launch(self, user_cfg=None):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            binary = base / "retroarch"
            core = base / f"mgba_libretro{CORE_SUFFIX}"
            binary.write_text("", encoding="utf-8")
            core.write_text("", encoding="utf-8")
            cfg = _DummyConfig(base, binary, core)
            # "A" remapped to g, "B" released.
            cfg.input_profile = {
                "active_device": "keyboard",
                "devices": {
                    "keyboard": {"type": "keyboard", "bindings": {"a": "g", "b": ""}},
                },
            }
            user_path = base / "xdg" / "retroarch" / "retroarch.cfg"
            if user_cfg is not None:
                user_path.parent.mkdir(parents=True)
                user_path.write_text(user_cfg, encoding="utf-8")
            before = user_path.read_bytes() if user_cfg is not None else None
            launcher = RetroArchLauncher(base, cfg)
            with patch.dict(
                "openemux.core.retroarch_launcher.os.environ",
                {"XDG_CONFIG_HOME": str(base / "xdg")},
            ), patch("openemux.core.retroarch_launcher.IS_WINDOWS", False), patch("openemux.core.retroarch_launcher.subprocess.Popen") as popen_mock:
                popen_mock.return_value = Mock()
                with self.assertLogs("openemux.core.retroarch_launcher", level="INFO") as logs:
                    proc, error = launcher.launch_process("/tmp/game.gba", "GBA")
                _close_log(proc)
            self.assertIsNone(error)
            cmd = popen_mock.call_args.args[0]
            override = Path(cmd[cmd.index("--appendconfig") + 1])
            lines = override.read_text(encoding="utf-8").splitlines()
            log_text = Path(proc._openemux_log_path).read_text(encoding="utf-8")
            after = user_path.read_bytes() if user_cfg is not None else None
            return lines, log_text, logs.output, before, after

    def test_openemux_bindings_win_and_the_rest_is_retroarch_stock(self):
        lines, _log, _logs, _before, _after = self._launch(self.USER_CFG)
        self.assertIn('input_player1_a = "g"', lines)
        # Cleared stays cleared, though RetroArch's stock key for B is z.
        self.assertIn('input_player1_b = "nul"', lines)
        # A hotkey OpenEmux does not expose keeps RetroArch's stock key.
        self.assertIn('input_exit_emulator = "escape"', lines)
        self.assertIn('input_menu_toggle = "f1"', lines)
        # A port OpenEmux does not enable gets RetroArch's defaults.
        self.assertIn('input_player2_a = "nul"', lines)
        self.assertIn('input_menu_toggle_gamepad_combo = "0"', lines)
        self.assertIn('auto_remaps_enable = "false"', lines)
        # Every key once: the baseline never duplicates a layer's key.
        keys = [line.split(" = ", 1)[0] for line in lines]
        self.assertEqual(len(keys), len(set(keys)))

    def test_the_log_names_the_overridden_keys_and_the_file_is_untouched(self):
        _lines, log_text, logs, before, after = self._launch(self.USER_CFG)
        self.assertEqual(before, after)
        note = [line for line in log_text.splitlines() if "input overrides from" in line]
        self.assertEqual(len(note), 1)
        self.assertTrue(note[0].endswith(
            "retroarch.cfg: input_exit_emulator, input_menu_toggle_gamepad_combo, "
            "input_player1_a, input_player2_a"
        ), note[0])
        self.assertTrue(any("4 input keys" in line for line in logs))

    def test_a_reset_profile_keeps_the_unexposed_stock_hotkeys(self):
        from openemux.core.input_actions import RETROARCH_STOCK_KEYBOARD_HOTKEYS
        from openemux.core.input_profiles import InputProfileManager

        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            cfg = _DummyConfig(base, base / "retroarch", base / f"mgba_libretro{CORE_SUFFIX}")
            cfg.input_profile = InputProfileManager(base / "input").default_profile("SFC")
            launcher = RetroArchLauncher(base, cfg)
            path = launcher._write_runtime_override("SFC")
            written = dict(
                line.split(" = ", 1)
                for line in Path(path).read_text(encoding="utf-8").splitlines()
            )
        keyboard = cfg.input_profile["devices"]["keyboard"]["bindings"]
        claimed = {value for value in keyboard.values() if value}
        # The default profile's own keys reach the game...
        self.assertEqual(written["input_player1_a"], f'"{keyboard["a"]}"')
        # ...and every stock hotkey it does not claim keeps RetroArch's key.
        for key, stock in RETROARCH_STOCK_KEYBOARD_HOTKEYS.items():
            if stock not in claimed and key not in launcher._input_overrides("SFC"):
                self.assertEqual(written[key], f'"{stock}"', key)
        self.assertEqual(written["input_exit_emulator"], '"escape"')

    def test_without_a_users_file_the_log_says_none(self):
        _lines, log_text, logs, _before, _after = self._launch(None)
        self.assertIn("retroarch.cfg: none", log_text)
        self.assertFalse(any("input baseline" in line for line in logs))


class TheUsersRetroArchConfigTests(unittest.TestCase):
    """Which retroarch.cfg the launched RetroArch reads (issue #759)."""

    def test_the_retroarch_flatpak_keeps_its_own(self):
        with patch("openemux.core.retroarch_launcher.Path.home", return_value=Path("/home/u")):
            path = RetroArchLauncher._user_retroarch_cfg(
                ["flatpak", "run", "--die-with-parent", "org.libretro.RetroArch"]
            )
        self.assertEqual(
            path,
            Path("/home/u/.var/app/org.libretro.RetroArch/config/retroarch/retroarch.cfg"),
        )

    def test_windows_reads_the_portable_one(self):
        with patch("openemux.core.retroarch_launcher.IS_WINDOWS", True):
            path = RetroArchLauncher._user_retroarch_cfg(["/opt/ra/retroarch.exe"])
        self.assertEqual(path, Path("/opt/ra/retroarch.cfg"))

    def test_macos_reads_the_one_in_application_support(self):
        # IS_WINDOWS too: the suite also runs on Windows, whose branch comes first.
        with patch("openemux.core.retroarch_launcher.IS_WINDOWS", False), patch(
            "openemux.core.retroarch_launcher.IS_MACOS", True
        ), patch(
            "openemux.core.retroarch_launcher.MACOS_RETROARCH_SUPPORT", "/Users/u/Library/Application Support/RetroArch"
        ):
            path = RetroArchLauncher._user_retroarch_cfg(["/Applications/RetroArch.app/Contents/MacOS/RetroArch"])
        self.assertEqual(path, Path("/Users/u/Library/Application Support/RetroArch/config/retroarch.cfg"))

    def test_linux_reads_the_xdg_one(self):
        with patch("openemux.core.retroarch_launcher.IS_WINDOWS", False), patch.dict(
            "openemux.core.retroarch_launcher.os.environ", {"XDG_CONFIG_HOME": "/x"}
        ):
            self.assertEqual(
                RetroArchLauncher._user_retroarch_cfg(["/usr/bin/retroarch"]),
                Path("/x/retroarch/retroarch.cfg"),
            )

    def test_a_config_among_the_extra_flags_wins(self):
        for flags in (["--verbose", "--config", "/c/ra.cfg"], ["-c", "/c/ra.cfg"],
                      ["--config=/c/ra.cfg"]):
            self.assertEqual(
                RetroArchLauncher._user_retroarch_cfg(["/usr/bin/retroarch"], flags),
                Path("/c/ra.cfg"),
                flags,
            )

    def test_a_dangling_config_flag_is_ignored(self):
        with patch("openemux.core.retroarch_launcher.IS_WINDOWS", False), patch.dict(
            "openemux.core.retroarch_launcher.os.environ", {"XDG_CONFIG_HOME": "/x"}
        ):
            self.assertEqual(
                RetroArchLauncher._user_retroarch_cfg(["/usr/bin/retroarch"], ["--config"]),
                Path("/x/retroarch/retroarch.cfg"),
            )

    def test_without_xdg_config_home_it_is_dot_config(self):
        with patch("openemux.core.retroarch_launcher.IS_WINDOWS", False), patch.dict(
            "openemux.core.retroarch_launcher.os.environ", {}, clear=True
        ), patch("openemux.core.retroarch_launcher.Path.home", return_value=Path("/home/u")):
            self.assertEqual(
                RetroArchLauncher._user_retroarch_cfg(None),
                Path("/home/u/.config/retroarch/retroarch.cfg"),
            )


class RewindAtLaunchTests(_ResolutionCase):
    """The rewind hotkey works: RetroArch's rewind is switched on at launch."""

    def _overrides(self, console="GBA", **kwargs):
        self.launcher._write_runtime_override(console, **kwargs)
        return self.launcher.last_runtime_overrides

    def _hardcore(self, hardcore):
        from openemux.core.retroachievements import AchievementsStore

        store = AchievementsStore(self.base / "cheevos.config")
        store.set_account("player", "token")
        store.set_enabled(True)
        store.set_hardcore(hardcore)
        self.config.achievements = store

    def test_a_light_console_launches_with_rewind_on(self):
        self.assertEqual(self._overrides("GBA")["rewind_enable"], '"true"')

    def test_an_alias_is_resolved_before_the_check(self):
        self.assertEqual(self._overrides("SNES")["rewind_enable"], '"true"')

    def test_the_heavy_consoles_leave_it_to_retroarch(self):
        for console in ("N64", "PS", "SATURN", "GC", "PSP", "NDS"):
            with self.subTest(console=console):
                self.assertNotIn("rewind_enable", self._overrides(console))

    def test_hardcore_leaves_it_off(self):
        self._hardcore(True)
        self.assertNotIn("rewind_enable", self._overrides("GBA"))

    def test_achievements_without_hardcore_keep_it_on(self):
        self._hardcore(False)
        self.assertEqual(self._overrides("GBA")["rewind_enable"], '"true"')

    def test_netplay_still_turns_it_off(self):
        from openemux.core.netplay import HOST, NetplayLaunch

        session = NetplayLaunch(
            role=HOST, code="1234", nick="p1", core_filename=f"mgba_libretro{CORE_SUFFIX}"
        )
        self.assertEqual(self._overrides("GBA", netplay=session)["rewind_enable"], '"false"')


class CheatsAtLaunchTests(_ResolutionCase):
    """Enabled cheats reach RetroArch as the game's cheat file (issue 1042)."""

    ROM = "/roms/GBA/Some Game.gba"

    def setUp(self):
        super().setUp()
        from openemux.core.cheats import CheatStore, make_cheat

        self.make_cheat = make_cheat
        self.config.cheats = CheatStore(self.base / "cheats.json")
        patcher = patch.object(
            self.launcher.core_catalog, "identity_for", return_value=("mGBA", "0.10")
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def _lines(self, **kwargs):
        path = self.launcher._write_runtime_override(
            "GBA", core_filename=f"mgba_libretro{CORE_SUFFIX}", **kwargs
        )
        return Path(path).read_text(encoding="utf-8")

    def test_a_game_without_cheats_launches_unchanged(self):
        text = self._lines(rom_path=self.ROM)
        self.assertNotIn("cheat_database_path", text)
        self.assertNotIn("apply_cheats_after_load", text)

    def test_no_rom_or_no_store_writes_nothing(self):
        self.config.cheats.set(self.ROM, [self.make_cheat("a", "1")])
        self.assertNotIn("cheat_database_path", self._lines())
        self.config.cheats = None
        self.assertNotIn("cheat_database_path", self._lines(rom_path=self.ROM))

    def test_enabled_cheats_are_handed_over(self):
        self.config.cheats.set(self.ROM, [self.make_cheat("a", "1")])
        text = self._lines(rom_path=self.ROM)
        self.assertIn('apply_cheats_after_load = "true"', text)
        line = [l for l in text.splitlines() if l.startswith("cheat_database_path")][0]
        database = Path(line.split("=", 1)[1].strip().strip('"'))
        self.assertTrue((database / "mGBA" / "Some Game.cht").is_file())

    def test_hardcore_keeps_them_out(self):
        from openemux.core.retroachievements import AchievementsStore

        self.config.cheats.set(self.ROM, [self.make_cheat("a", "1")])
        store = AchievementsStore(self.base / "cheevos.config")
        store.set_account("player", "token")
        store.set_enabled(True)
        store.set_hardcore(True)
        self.config.achievements = store
        self.assertNotIn("cheat_database_path", self._lines(rom_path=self.ROM))

    def test_a_launch_passes_its_rom_along(self):
        core = self.base / f"mgba_libretro{CORE_SUFFIX}"
        core.write_bytes(b"core")
        (self.base / "retroarch").write_text("#!/bin/sh\n", encoding="utf-8")
        self.config.cheats.set(self.ROM, [self.make_cheat("a", "1")])
        with patch("openemux.core.retroarch_launcher.subprocess.Popen") as popen:
            popen.return_value = Mock(pid=1)
            self.launcher._launch_process(self.ROM, "GBA")
        _close_log(popen.return_value)
        self.assertIn("cheat_database_path", self.launcher.last_runtime_overrides)



class RetroArchsAssetsTests(_ResolutionCase):
    """The vendored RetroArch reads the fonts and icons OpenEmux downloaded (issue 1108)."""

    def setUp(self):
        super().setUp()
        self.vendored = self.base / VENDORED_RETROARCH
        self.vendored.parent.mkdir(parents=True)
        self.vendored.write_text("#!/bin/sh\n", encoding="utf-8")

    def _install_assets(self):
        root = self.config.get_runtime_dir() / "retroarch_assets"
        for marker in ("ozone/regular.ttf", "ozone/bold.ttf", "xmb/monochrome/png/menu_check.png"):
            (root / marker).parent.mkdir(parents=True, exist_ok=True)
            (root / marker).write_bytes(b"x")
        return root

    def _overrides(self, launch_prefix, windows=False):
        with patch("openemux.core.retroarch_launcher.IS_WINDOWS", windows):
            path = self.launcher._write_runtime_override("GBA", launch_prefix=launch_prefix)
        return Path(path).read_text(encoding="utf-8").splitlines()

    @staticmethod
    def _named(lines):
        return [line for line in lines if line.startswith("assets_directory")]

    def test_the_vendored_retroarch_is_pointed_at_them(self):
        root = self._install_assets()
        lines = self._overrides([str(self.vendored)])
        self.assertEqual(
            self._named(lines), [f'assets_directory = "{retroarch_launcher.cfg_path(root)}"']
        )

    def test_before_the_download_nothing_is_named(self):
        self.assertEqual(self._named(self._overrides([str(self.vendored)])), [])

    def test_a_retroarch_of_the_users_own_keeps_its_assets(self):
        # A distribution package, a configured binary or the RetroArch
        # Flatpak: their own assets may hold other XMB themes and sounds.
        self._install_assets()
        for prefix in (
            ["/usr/bin/retroarch"],
            [str(self.base / "retroarch")],
            ["flatpak", "run", "--die-with-parent", "org.libretro.RetroArch"],
            ["flatpak-spawn", "--host", "flatpak", "run", "org.libretro.RetroArch"],
            [],
            None,
        ):
            with self.subTest(prefix=prefix):
                self.assertEqual(self._named(self._overrides(prefix)), [])

    def test_windows_keeps_the_assets_beside_retroarch_exe(self):
        self._install_assets()
        self.assertEqual(self._named(self._overrides([str(self.vendored)], windows=True)), [])

    def test_a_launch_passes_its_prefix_along(self):
        self._install_assets()
        self.config.binary_path = str(self.vendored)
        (self.base / f"mgba_libretro{CORE_SUFFIX}").write_bytes(b"core")
        with patch("openemux.core.retroarch_launcher.subprocess.Popen") as popen, patch(
            "openemux.core.retroarch_launcher.IS_WINDOWS", False
        ):
            popen.return_value = Mock(pid=1)
            self.launcher._launch_process("/roms/GBA/a.gba", "GBA")
        _close_log(popen.return_value)
        self.assertIn("assets_directory", self.launcher.last_runtime_overrides)


class RomPatchLaunchTests(unittest.TestCase):
    """A ROM patch plays its base ROM, patched as it loads (issue 1169)."""

    def _launch(self, base, rom_path, console="SFC", **kwargs):
        binary = base / "retroarch"
        core = base / f"snes9x_libretro{CORE_SUFFIX}"
        binary.write_text("", encoding="utf-8")
        core.write_text("", encoding="utf-8")
        core.with_suffix(".info").write_text('needs_fullpath = "false"\n', encoding="utf-8")
        launcher = RetroArchLauncher(base, _DummyConfig(base, binary, core))
        with patch("openemux.core.retroarch_launcher.subprocess.Popen") as popen_mock:
            popen_mock.return_value = Mock()
            proc, error = launcher.launch_process(rom_path, console, **kwargs)
            _close_log(proc)
        cmd = popen_mock.call_args[0][0] if popen_mock.call_args else None
        cfgs = list((base / "runtime").glob("runtime_sfc_*.cfg"))
        return proc, error, cmd, cfgs[0].read_text(encoding="utf-8") if cfgs else ""

    def test_a_patch_is_handed_over_with_its_flag_and_its_own_save_folder(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            roms = base / "roms" / "SFC"
            roms.mkdir(parents=True)
            game = roms / "Game.sfc"
            game.write_bytes(b"rom")
            hack = roms / "Hack.bps"
            hack.write_bytes(b"patch")
            proc, error, cmd, cfg = self._launch(
                base, str(hack), patch={"format": "bps", "base": str(game)}
            )
        self.assertIsNone(error)
        self.assertIsNotNone(proc)
        self.assertEqual(cmd[-1], str(base / "runtime" / "patched" / "Hack.bps.sfc"))
        index = cmd.index("--bps")
        self.assertEqual(cmd[index + 1], str(hack))
        self.assertNotIn("--no-patch", cmd)
        self.assertIn(f'savefile_directory = "{roms}"', cfg)
        self.assertIn('sort_savefiles_enable = "false"', cfg)

    def test_a_patchs_starting_point_keeps_its_saves_in_the_sandbox(self):
        # Issue 1315: the patch's own save folder must not win over the
        # sandbox, or the session would write over the hack's real save.
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            roms = base / "roms" / "SFC"
            roms.mkdir(parents=True)
            game = roms / "Game.sfc"
            game.write_bytes(b"rom")
            hack = roms / "Hack.bps"
            hack.write_bytes(b"patch")
            sandbox = base / "sandbox"
            entry = EntryLaunch(sandbox=sandbox)
            _proc, error, cmd, cfg = self._launch(
                base, str(hack), patch={"format": "bps", "base": str(game)}, entry=entry
            )
        self.assertIsNone(error)
        self.assertIn("--bps", cmd)
        self.assertIn(f'savefile_directory = "{sandbox}"', cfg)
        self.assertNotIn(f'savefile_directory = "{roms}"', cfg)
        self.assertIn(f'savestate_directory = "{entry.states_dir(None)}"', cfg)

    def test_a_patch_that_cannot_be_played_says_why(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            proc, error, cmd, _cfg = self._launch(
                base, str(base / "Hack.bps"), patch={"format": "bps", "base": ""}
            )
        self.assertIsNone(proc)
        self.assertIsNone(cmd)
        self.assertEqual(error, "patch.error.base_missing")

    def test_a_rom_never_takes_a_same_name_patch(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            proc, error, cmd, cfg = self._launch(base, "/tmp/Game.sfc")
            self.assertIn("--no-patch", cmd)
            self.assertEqual(cmd[-1], "/tmp/Game.sfc")
            self.assertNotIn("savefile_directory", cfg)
            with patch.object(retroarch_launcher.rom_patches, "BLOCK_SAME_NAME_PATCH", False):
                _proc, _error, cmd, _cfg = self._launch(base, "/tmp/Game.sfc")
        self.assertNotIn("--no-patch", cmd)


class NintendoDsLaunchTests(unittest.TestCase):
    """Issue 1306: a DS launch's layout, touchscreen and bar."""

    DESMUME = f"desmume_libretro{CORE_SUFFIX}"
    MELONDS = f"melonds_libretro{CORE_SUFFIX}"

    def setUp(self):
        self._dir = TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.base = Path(self._dir.name)
        # The XDG RetroArch under a throwaway home, never the machine's own.
        for patcher in (
            patch("openemux.core.retroarch_launcher.IS_WINDOWS", False),
            patch("openemux.core.retroarch_launcher.IS_MACOS", False),
            patch.dict("openemux.core.retroarch_launcher.os.environ", {}, clear=True),
            patch.object(Path, "home", classmethod(lambda _cls: self.base)),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _launcher(self, core, layout=None):
        cfg = _DummyConfig(self.base, self.base / "retroarch", self.base / core)
        cfg.core_options = CoreOptionsStore(self.base / "core_options.config")
        if layout is not None:
            key = "desmume_screens_layout" if core == self.DESMUME else "melonds_screen_layout"
            cfg.core_options.set_for_console("NDS", core, key, layout)
        return cfg, RetroArchLauncher(self.base, cfg)

    def _user_opt(self, name, text):
        opt = self.base / ".config" / "retroarch" / "config" / name / f"{name}.opt"
        opt.parent.mkdir(parents=True)
        opt.write_text(text, encoding="utf-8")

    def _options(self, core, layout=None):
        _cfg, launcher = self._launcher(core, layout)
        override = launcher._write_runtime_override("NDS", core_filename=core)
        lines = Path(override).read_text(encoding="utf-8").splitlines()
        [named] = [line for line in lines if line.startswith("core_options_path")]
        self.assertIn('global_core_options = "true"', lines)
        return Path(named.split("=", 1)[1].strip().strip('"')).read_text(encoding="utf-8")

    def test_nothing_chosen_touches_under_the_pointer_in_top_and_bottom(self):
        written = self._options(self.DESMUME)
        self.assertIn('desmume_pointer_type = "touch"', written)
        self.assertNotIn("desmume_screens_layout", written)

    def test_side_by_side_is_written_with_the_touchscreen(self):
        written = self._options(self.DESMUME, "left/right")
        self.assertIn('desmume_screens_layout = "left/right"', written)
        self.assertIn('desmume_pointer_type = "touch"', written)

    def test_the_mouse_retroarch_wrote_by_itself_becomes_touch(self):
        self._user_opt("DeSmuME", 'desmume_screens_layout = "top/bottom"\n'
                                  'desmume_pointer_type = "mouse"\n')
        self.assertIn('desmume_pointer_type = "touch"', self._options(self.DESMUME))

    def test_a_mode_the_user_chose_in_retroarch_is_kept(self):
        self._user_opt("melonDS", 'melonds_screen_layout = "Top/Bottom"\n'
                                  'melonds_touch_mode = "Joystick"\n')
        written = self._options(self.MELONDS, "Bottom Only")
        self.assertIn('melonds_touch_mode = "Joystick"', written)
        self.assertIn('melonds_screen_layout = "Bottom Only"', written)

    def test_melonds_gets_its_own_touch_mode(self):
        self.assertIn('melonds_touch_mode = "Touch"', self._options(self.MELONDS))

    def test_melonds_ds_options_are_not_taken_for_melonds(self):
        # melonDS DS names its options melonds_* too, and its folder sorts first.
        self._user_opt("melonDS DS", 'melonds_screen_layout = "Left/Right"\n'
                                     'melonds_touch_mode = "auto"\n')
        self._user_opt("melonDS", 'melonds_screen_layout = "Top/Bottom"\n'
                                  'melonds_touch_mode = "Mouse"\n')
        written = self._options(self.MELONDS)
        self.assertIn('melonds_touch_mode = "Touch"', written)
        self.assertNotIn("auto", written)
        self.assertNotIn("Left/Right", written)

    def test_desmume_2015_options_are_not_taken_for_desmume(self):
        # DeSmuME 2015 declares DeSmuME's own layout key, and sorts first.
        self._user_opt("DeSmuME 2015", 'desmume_screens_layout = "left/right"\n'
                                       'desmume_internal_resolution = "512x384"\n')
        written = self._options(self.DESMUME)
        self.assertNotIn("left/right", written)
        self.assertNotIn("512x384", written)
        self.assertIn('desmume_pointer_type = "touch"', written)

    def test_with_nothing_to_write_no_file_is_named(self):
        # Every default the user already overrode, and nothing chosen.
        self._user_opt("melonDS", 'melonds_screen_layout = "Top/Bottom"\n'
                                  'melonds_touch_mode = "Joystick"\n')
        _cfg, launcher = self._launcher(self.MELONDS)
        self.assertIsNone(launcher._write_core_options(
            "NDS", self.MELONDS, self.base / "runtime", "stamp"))

    def test_the_bezel_does_not_shrink_on_the_ds(self):
        cfg, launcher = self._launcher(self.DESMUME)
        cfg.get_bezel_settings = lambda: {
            "console_overrides": {"NDS": "simple"}, "custom_names": {},
            "custom_dir": self.base / "bezels"}
        with patch.object(retroarch_launcher.bezels, "resolve_image",
                          return_value=self.base / "b.png"), \
                patch.object(overlay_bar, "write_bezel_overlay", return_value="x") as write:
            self.assertEqual(launcher._bezel_overlay("NDS", self.base, self.base / "pair"), "x")
        self.assertFalse(write.call_args.kwargs["margin_active"])

    def test_a_ds_launch_draws_the_bar_over_a_full_size_picture(self):
        cfg, launcher = self._launcher(self.DESMUME)
        (self.base / "retroarch").write_text("", encoding="utf-8")
        (self.base / self.DESMUME).write_text("", encoding="utf-8")
        cfg.video_driver = "gl"
        with patch("openemux.core.retroarch_launcher.subprocess.Popen") as popen_mock:
            popen_mock.return_value = Mock()
            proc, error = launcher.launch_process("/tmp/game.nds", "NDS")
            _close_log(proc)
            cmd = popen_mock.call_args[0][0]
        self.assertIsNone(error)
        shown = Path(cmd[cmd.index("--set-shader") + 1])
        hidden = shown.with_name(f"{overlay_bar.HIDDEN_PRESET}{shown.suffix}")
        self.assertEqual(shown.read_text(encoding="utf-8"), hidden.read_text(encoding="utf-8"))


class QuickMenuCoreOptionsTests(unittest.TestCase):
    """Issue 1434: what the user changes in RetroArch's menu outlives the game.

    With ``global_core_options`` on, RetroArch saves every option to the file
    ``core_options_path`` names when the game unloads; ``_ended`` does that
    here, the way ``runloop_deinit_core_options`` does.
    """

    DESMUME = f"desmume_libretro{CORE_SUFFIX}"

    def setUp(self):
        self._dir = TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.base = Path(self._dir.name)
        self.runtime = self.base / "runtime"
        self.runtime.mkdir()
        self.config_root = self.base / ".config" / "retroarch" / "config"
        self.opt = self.config_root / "DeSmuME" / "DeSmuME.opt"
        for patcher in (
            patch("openemux.core.retroarch_launcher.IS_WINDOWS", False),
            patch("openemux.core.retroarch_launcher.IS_MACOS", False),
            patch.dict("openemux.core.retroarch_launcher.os.environ", {}, clear=True),
            patch.object(Path, "home", classmethod(lambda _cls: self.base)),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.cfg = _DummyConfig(self.base, self.base / "retroarch", self.base / self.DESMUME)
        self.cfg.core_options = CoreOptionsStore(self.base / "core_options.config")
        self.launcher = RetroArchLauncher(self.base, self.cfg)

    def _launch(self, stamp):
        path = self.launcher._write_core_options(
            "NDS", self.DESMUME, self.runtime, stamp, launch_prefix=["retroarch"])
        return path, self.launcher.last_core_options

    def _ended(self, path, **changes):
        values = core_options.read_options_file(path)
        values.update(changes)
        Path(path).write_text(core_options.render_options_file(values), encoding="utf-8")

    def test_a_change_made_in_game_reaches_the_next_launch(self):
        self.opt.parent.mkdir(parents=True)
        self.opt.write_text('desmume_cpu_mode = "interpreter"\n'
                            'desmume_pointer_type = "mouse"\n'
                            'desmume_screens_layout = "top/bottom"\n', encoding="utf-8")
        path, launch = self._launch("20261222000001")
        self._ended(path, desmume_cpu_mode="jit")
        self.assertEqual(launch.write_back(), {"desmume_cpu_mode": "jit"})
        kept = core_options.read_options_file(self.opt)
        self.assertEqual(kept["desmume_cpu_mode"], "jit")
        # OpenEmux's touchscreen stays out of RetroArch's own file.
        self.assertEqual(kept["desmume_pointer_type"], "mouse")
        second, _launch = self._launch("20261222000002")
        self.assertEqual(core_options.read_options_file(second)["desmume_cpu_mode"], "jit")

    def test_with_no_options_file_yet_it_goes_where_retroarch_would_put_it(self):
        self.config_root.mkdir(parents=True)
        path, launch = self._launch("20261222000001")
        self.assertEqual(launch.opt_path, self.opt)
        self._ended(path, desmume_cpu_mode="jit")
        launch.write_back()
        self.assertEqual(core_options.read_options_file(self.opt), {"desmume_cpu_mode": "jit"})

    def test_options_openemux_sets_itself_are_never_written_back(self):
        self.config_root.mkdir(parents=True)
        self.cfg.core_options.set_for_console("NDS", self.DESMUME, "desmume_screens_layout", "left/right")
        path, launch = self._launch("20261222000001")
        self._ended(path, desmume_screens_layout="top/bottom")
        self.assertEqual(launch.write_back(), {})
        self.assertFalse(self.opt.exists())

    def test_a_launch_with_no_options_file_leaves_nothing_to_keep(self):
        self.launcher.last_core_options = object()
        self.assertIsNone(self.launcher._write_core_options("NDS", "", self.runtime, "stamp"))
        self.assertIsNone(self.launcher.last_core_options)

    def test_a_core_whose_folder_is_unknown_has_nowhere_to_keep_them(self):
        self.config_root.mkdir(parents=True)
        self.assertEqual(
            self.launcher._core_options_file("gambatte_libretro.so", ["retroarch"]), (None, {}))

    def test_a_folder_that_cannot_be_listed_names_no_file_to_write(self):
        self.config_root.mkdir(parents=True)
        with patch.object(Path, "glob", side_effect=OSError("permission denied")):
            self.assertEqual(
                self.launcher._core_options_file(self.DESMUME, ["retroarch"]), (None, {}))

    def test_an_unreadable_options_file_is_never_written_over(self):
        # Not UTF-8: read as nothing at launch, so the defaults RetroArch
        # saves at the end must not replace the user's values in it.
        self.opt.parent.mkdir(parents=True)
        self.opt.write_bytes(b'desmume_cpu_mode = "jit\xff"\n')
        with self.assertLogs("openemux.core.retroarch_launcher", level="WARNING"):
            self.assertEqual(
                self.launcher._core_options_file(self.DESMUME, ["retroarch"]), (None, {}))

    def test_the_game_process_carries_what_its_launch_wrote(self):
        rom = self.base / "Game.sfc"
        rom.write_bytes(b"rom")
        _proc, error, _cmd, _cfg = RomPatchLaunchTests()._launch(self.base, str(rom))
        self.assertIsNone(error)
        self.assertIsNone(_proc._openemux_core_options)


class GraphicsLaunchTests(unittest.TestCase):
    """Issue 1530: a game's own Graphics values, and the runs of the test."""

    CORE = f"mednafen_psx_hw_libretro{CORE_SUFFIX}"
    SCALE = "beetle_psx_hw_internal_resolution"

    def _launcher(self, base):
        binary = base / "retroarch"
        core = base / self.CORE
        binary.write_text("", encoding="utf-8")
        core.write_text("", encoding="utf-8")
        cfg = _DummyConfig(base, binary, core)
        cfg.core_options = CoreOptionsStore(base / "core_options.config")
        return RetroArchLauncher(base, cfg), cfg

    def _written(self, override):
        lines = Path(override).read_text(encoding="utf-8").splitlines()
        named = [line for line in lines if line.startswith("core_options_path")]
        if not named:
            return None
        return Path(named[0].split("=", 1)[1].strip().strip('"')).read_text(encoding="utf-8")

    def test_the_games_value_goes_over_the_consoles(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            launcher, cfg = self._launcher(base)
            cfg.core_options.set_for_console("PS", self.CORE, self.SCALE, "2x")
            cfg.core_options.set_for_rom("/g/a.cue", "PS", self.CORE, self.SCALE, "4x")
            game = self._written(launcher._write_runtime_override("PS", core_filename=self.CORE, rom_path="/g/a.cue"))
            other = self._written(launcher._write_runtime_override("PS", core_filename=self.CORE, rom_path="/g/b.cue"))
        self.assertIn(f'{self.SCALE} = "4x"', game)
        self.assertIn(f'{self.SCALE} = "2x"', other)

    def test_a_session_never_gets_the_games_own_values(self):
        netplay = Mock()
        netplay.runtime_overrides.return_value = {}
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            launcher, cfg = self._launcher(base)
            cfg.core_options.set_for_rom("/g/a.cue", "PS", self.CORE, self.SCALE, "4x")
            with patch.object(launcher, "_gc_ipl_options", return_value={}):
                written = self._written(launcher._write_runtime_override(
                    "PS", core_filename=self.CORE, rom_path="/g/a.cue", netplay=netplay,
                ))
        self.assertIsNone(written)

    def test_nothing_chosen_still_writes_no_options_file(self):
        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            launcher, _cfg = self._launcher(base)
            written = self._written(launcher._write_runtime_override("PS", core_filename=self.CORE, rom_path="/g/a.cue"))
        self.assertIsNone(written)

    def test_a_test_run_is_capped_by_frames_and_lists_every_file_it_wrote(self):
        from openemux.core.graphics_bench import BenchLaunch

        with TemporaryDirectory() as tmp_dir:
            base = Path(tmp_dir)
            launcher, cfg = self._launcher(base)
            cfg.core_options.set_for_rom("/g/a.cue", "PS", self.CORE, self.SCALE, "4x")
            bench = BenchLaunch({self.SCALE: "2x"}, 120)
            entry = EntryLaunch(slot=0, sandbox=base / "sandbox")
            with patch("openemux.core.retroarch_launcher.subprocess.Popen") as popen_mock:
                popen_mock.return_value = Mock()
                proc, error = launcher.launch_process(
                    "/g/a.cue", "PS", check_bios=False, resume=False, entry=entry, bench=bench,
                )
                _close_log(proc)
            self.assertIsNone(error)
            cmd = popen_mock.call_args[0][0]
            self.assertIn("--max-frames=120", cmd)
            files = [Path(path) for path in bench.files]
            self.assertEqual(len(files), 4)
            self.assertTrue(all(path.exists() for path in files))
            override = [path for path in files if path.name.startswith("runtime_")][0]
            text = override.read_text(encoding="utf-8")
            self.assertIn('video_vsync = "false"', text)
            self.assertIn('cheevos_enable = "false"', text)
            options = [path for path in files if path.name.startswith("coreopts_")][0]
            # The candidate, over the game's own value.
            self.assertIn(f'{self.SCALE} = "2x"', options.read_text(encoding="utf-8"))
            self.assertEqual(bench.log_path, [path for path in files if path.suffix == ".log"][0])
            bench.cleanup()
            self.assertFalse(any(path.exists() for path in files))
