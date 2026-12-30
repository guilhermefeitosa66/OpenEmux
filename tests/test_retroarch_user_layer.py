"""What the user changes inside RetroArch is kept per game (issue 1567)."""

import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from openemux.core import core_options
from openemux.core import retroarch_user_layer as layer
from openemux.core.core_options import CoreOptionsStore, LaunchOptionsFile
from openemux.core.platform import CORE_SUFFIX
from openemux.core.retroarch_launcher import RetroArchLauncher
from openemux.core.retroarch_user_layer import ConfigCapture, UserLayerStore

from tests.test_retroarch_launcher import _close_log, _DummyConfig

ROM = "/roms/SFC/Game.sfc"


class _Tmp(unittest.TestCase):
    def setUp(self):
        self._dir = TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.base = Path(self._dir.name)
        self.store = UserLayerStore(self.base / "retroarch_user.config")


class TheOwnedKeysTests(unittest.TestCase):
    def test_what_openemux_needs_stays_openemuxs(self):
        for key in (
            "input_player1_a", "video_shader_enable", "input_overlay", "savestate_directory",
            "libretro_path", "video_driver", "audio_volume", "netplay_nickname",
            "cheevos_enable", "config_save_on_exit", "video_window_opacity", "screenshot_directory",
        ):
            self.assertTrue(layer.is_owned_key(key), key)

    def test_the_rest_is_the_users(self):
        for key in ("rewind_enable", "rewind_granularity", "video_smooth", "aspect_ratio_index", "run_ahead_enabled"):
            self.assertFalse(layer.is_owned_key(key), key)
        # ...and what RetroArch updates by itself is not.
        for key in ("bundle_assets_extract_last_version", "gamemode_enable", "video_refresh_rate"):
            self.assertTrue(layer.is_owned_key(key), key)

    def test_quotes_are_taken_off_a_written_value(self):
        self.assertEqual(layer.unquote('"true"'), "true")
        self.assertEqual(layer.unquote("7"), "7")
        self.assertEqual(layer.unquote('"'), '"')

    def test_a_number_written_another_way_is_the_same(self):
        self.assertTrue(layer.same_value("1.0", "1.000000"))
        self.assertFalse(layer.same_value("1.0", "2.0"))
        self.assertFalse(layer.same_value("true", "false"))
        self.assertFalse(layer.same_value(None, "1"))


class TheChangesTests(unittest.TestCase):
    def test_only_expected_keys_that_moved_and_are_not_owned(self):
        expected = {"rewind_granularity": "1", "video_smooth": "false", "input_player1_a": "x", "fps_show": "false"}
        ended = {
            "rewind_granularity": "4",          # changed
            "video_smooth": "false",            # the same
            "input_player1_a": "z",             # owned by rule
            "fps_show": "true",                 # owned by this launch
            "menu_driver": "ozone",             # never expected: left out
        }
        self.assertEqual(layer.config_changes(expected, ended, owned={"fps_show"}), {"rewind_granularity": "4"})

    def test_a_value_back_at_openemuxs_leaves_the_layer(self):
        kept, reverted = layer.split_changes({"a": "1", "b": "2"}, {"a": "1", "b": "9"})
        self.assertEqual(kept, {"b": "2"})
        self.assertEqual(reverted, ["a"])


class TheStoreTests(_Tmp):
    def test_nothing_yet(self):
        self.assertEqual(self.store.get(ROM, layer.CONFIG), {})
        self.assertFalse(self.store.has_changes(ROM))
        self.assertFalse(self.store.has_changes(None))
        self.assertEqual(self.store.rom_override_paths(), [])

    def test_merge_keeps_and_drops(self):
        self.assertTrue(self.store.merge(ROM, "SFC", layer.CONFIG, {"rewind_granularity": 4}))
        self.assertEqual(self.store.get(ROM, layer.CONFIG), {"rewind_granularity": "4"})
        self.assertTrue(self.store.has_changes(ROM))
        self.assertTrue(self.store.merge(ROM, "SFC", layer.CORE_OPTIONS, {"snes9x_overclock": "on"}))
        self.assertEqual(self.store.get(ROM, layer.CORE_OPTIONS), {"snes9x_overclock": "on"})
        # The same again moves nothing.
        self.assertFalse(self.store.merge(ROM, "SFC", layer.CONFIG, {"rewind_granularity": "4"}))
        self.assertFalse(self.store.merge(ROM, "SFC", layer.CONFIG, {}, []))
        self.assertTrue(self.store.merge(ROM, "SFC", layer.CONFIG, {}, ["rewind_granularity"]))
        self.assertEqual(self.store.get(ROM, layer.CONFIG), {})
        self.assertTrue(self.store.has_changes(ROM))
        self.assertTrue(self.store.merge(ROM, "SFC", layer.CORE_OPTIONS, {}, ["snes9x_overclock"]))
        self.assertFalse(self.store.has_changes(ROM))
        self.assertEqual(self.store.load(), {})

    def test_a_broken_entry_reads_as_nothing(self):
        self.store.save({ROM: {"config": ["not", "a", "dict"]}, "/x": "nope"})
        self.assertEqual(self.store.get(ROM, layer.CONFIG), {})
        self.assertEqual(self.store.get("/x", layer.CONFIG), {})
        self.assertTrue(self.store.merge("/x", "SFC", layer.CONFIG, {"video_smooth": "true"}))
        self.assertEqual(self.store.get("/x", layer.CONFIG), {"video_smooth": "true"})

    def test_a_corrupt_file_is_set_aside(self):
        self.store.config_file.write_text("{nope", encoding="utf-8")
        with self.assertLogs(level="WARNING"):
            self.assertEqual(self.store.load(), {})
        self.store.config_file.write_text("[]", encoding="utf-8")
        with self.assertLogs(level="WARNING"):
            self.assertEqual(self.store.load(), {})

    def test_discard_repath_and_forget(self):
        self.assertFalse(self.store.discard(ROM))
        self.store.merge(ROM, "SFC", layer.CONFIG, {"video_smooth": "true"})
        self.store.repath_rom("/nowhere", "/x")
        self.store.repath_rom(ROM, "/roms/SFC/Renamed.sfc")
        self.assertEqual(self.store.rom_override_paths(), ["/roms/SFC/Renamed.sfc"])
        self.assertTrue(self.store.discard("/roms/SFC/Renamed.sfc"))
        self.assertFalse(self.store.has_changes("/roms/SFC/Renamed.sfc"))
        self.store.merge(ROM, "SFC", layer.CONFIG, {"video_smooth": "true"})
        self.store.forget_rom(ROM)
        self.assertEqual(json.loads(self.store.config_file.read_text(encoding="utf-8")), {})


class AChoiceMadeInOpenEmuxTests(_Tmp):
    """A choice made in OpenEmux afterwards beats the earlier RetroArch change."""

    def setUp(self):
        super().setUp()
        self.store.merge(ROM, "NDS", layer.CORE_OPTIONS, {"a": "1", "b": "2"})
        self.store.merge("/roms/NDS/Other.nds", "NDS", layer.CORE_OPTIONS, {"a": "1"})
        self.store.merge("/roms/SFC/Snes.sfc", "SFC", layer.CORE_OPTIONS, {"a": "1"})
        self.store.merge("/roms/NDS/Config.nds", "NDS", layer.CONFIG, {"video_smooth": "true"})
        self.store.merge("/roms/NDS/Config.nds", "NDS", layer.CORE_OPTIONS, {"a": "1"})
        data = self.store.load()
        data["/broken"] = "nope"
        self.store.save(data)

    def test_the_games_own_choice(self):
        self.assertTrue(self.store.drop_core_options({"a"}, console="NDS", rom_path=ROM))
        self.assertEqual(self.store.get(ROM, layer.CORE_OPTIONS), {"b": "2"})
        self.assertEqual(self.store.get("/roms/NDS/Other.nds", layer.CORE_OPTIONS), {"a": "1"})
        self.assertFalse(self.store.drop_core_options({"zzz"}, console="NDS", rom_path=ROM))

    def test_the_consoles_choice_reaches_every_game_of_it(self):
        self.assertTrue(self.store.drop_core_options({"a"}, console="NDS"))
        self.assertNotIn("/roms/NDS/Other.nds", self.store.load())
        self.assertEqual(self.store.get("/roms/NDS/Config.nds", layer.CONFIG), {"video_smooth": "true"})
        self.assertEqual(self.store.get("/roms/NDS/Config.nds", layer.CORE_OPTIONS), {})
        self.assertEqual(self.store.get("/roms/SFC/Snes.sfc", layer.CORE_OPTIONS), {"a": "1"})

    def test_the_options_store_tells_the_layer(self):
        desmume = f"desmume_libretro{CORE_SUFFIX}"
        options = CoreOptionsStore(self.base / "core_options.config")
        calls = []
        options.on_choice = lambda keys, **kw: calls.append((keys, kw))
        options.set_for_console("NDS", desmume, "desmume_internal_resolution", "512x384")
        options.set_for_rom(ROM, "NDS", desmume, "desmume_internal_resolution", "256x192")
        self.assertEqual(calls[0], ({"desmume_internal_resolution"}, {"console": "NDS", "rom_path": None}))
        self.assertEqual(calls[1][1], {"console": "NDS", "rom_path": ROM})
        options.on_choice = None
        options.set_for_console("NDS", desmume, "desmume_internal_resolution", "256x192")
        self.assertEqual(len(calls), 2)

    def test_an_option_with_several_keys_drops_them_all(self):
        option = Mock(writes={"on": {"x_a": "1", "x_b": "2"}})
        options = CoreOptionsStore(self.base / "core_options.config")
        calls = []
        options.on_choice = lambda keys, **kw: calls.append(keys)
        with patch("openemux.core.core_options.option_for_key", return_value=option):
            options._chosen("core", "NDS", "x", "on")
        self.assertEqual(calls, [{"x", "x_a", "x_b"}])
        with patch("openemux.core.core_options.option_for_key", return_value=None):
            options._chosen("core", "NDS", "y", "on")
        self.assertEqual(calls[-1], {"y"})

    def test_the_config_manager_wires_them(self):
        from openemux.core.config import ConfigManager

        manager = ConfigManager(config_file=self.base / "cfg" / "config.yaml")
        self.assertEqual(manager.core_options.on_choice, manager.retroarch_user.drop_core_options)


class TheCaptureTests(_Tmp):
    def _capture(self, text, **kwargs):
        path = self.base / "base.cfg"
        path.write_text(text, encoding="utf-8")
        args = {
            "expected": {"rewind_granularity": "2", "video_smooth": "false"},
            "baseline": {"rewind_granularity": "1", "video_smooth": "false"},
            "owned": (),
        }
        args.update(kwargs)
        return ConfigCapture(path, args["expected"], args["baseline"], args["owned"], ROM, "SFC")

    def test_a_change_is_kept_for_the_game(self):
        capture = self._capture('rewind_granularity = "2"\nvideo_smooth = "true"\n')
        self.assertTrue(capture.collect(self.store))
        self.assertEqual(self.store.get(ROM, layer.CONFIG), {"video_smooth": "true"})

    def test_a_value_put_back_leaves_the_layer(self):
        self.store.merge(ROM, "SFC", layer.CONFIG, {"rewind_granularity": "2"})
        capture = self._capture('rewind_granularity = "1"\nvideo_smooth = "false"\n')
        self.assertTrue(capture.collect(self.store))
        self.assertFalse(self.store.has_changes(ROM))

    def test_nothing_changed_nothing_moves(self):
        capture = self._capture('rewind_granularity = "2"\nvideo_smooth = "false"\n')
        self.assertFalse(capture.collect(self.store))
        self.assertFalse(capture.collect(None))

    def test_a_file_that_is_gone_or_not_text(self):
        capture = self._capture("")
        Path(capture.path).unlink()
        self.assertFalse(capture.collect(self.store))
        Path(capture.path).write_bytes(b'video_smooth = "\xff"\n')
        with self.assertLogs("openemux.core.retroarch_user_layer", level="WARNING"):
            self.assertEqual(capture.changes(), {})

    def test_the_copy_goes_once_read(self):
        capture = self._capture('video_smooth = "true"\n')
        capture.collect(self.store)
        self.assertFalse(Path(capture.path).exists())
        capture = self._capture('video_smooth = "true"\n')
        with patch.object(Path, "unlink", side_effect=OSError("busy")), \
                self.assertLogs("openemux.core.retroarch_user_layer", level="WARNING"):
            capture.collect(None)

    def test_a_store_that_cannot_write_says_so(self):
        capture = self._capture('video_smooth = "true"\n')
        store = Mock()
        store.merge.side_effect = OSError("read-only")
        with self.assertLogs("openemux.core.retroarch_user_layer", level="WARNING"):
            self.assertFalse(capture.collect(store))


class TheCoreOptionsSplitTests(_Tmp):
    def _launch(self, ended, **kwargs):
        path = self.base / "coreopts.cfg"
        path.write_text(core_options.render_options_file(ended), encoding="utf-8")
        args = {
            "written": {"mine": "a", "theirs": "a", "pinned": "a"},
            "owned": {"mine", "pinned"},
            "opt_path": self.base / "Core.opt",
            "user_keys": {"mine"},
            "baseline": {"mine": "a"},
            "rom_path": ROM,
            "console": "SFC",
        }
        args.update(kwargs)
        return LaunchOptionsFile(
            str(path), args["written"], args["owned"], args["opt_path"],
            user_keys=args["user_keys"], baseline=args["baseline"],
            rom_path=args["rom_path"], console=args["console"],
        )

    def test_the_games_own_go_to_its_layer_the_rest_to_the_cores_file(self):
        launch = self._launch({"mine": "b", "theirs": "b", "pinned": "b"})
        self.assertEqual(launch.write_back(), {"theirs": "b"})
        self.assertTrue(launch.keep_user_changes(self.store))
        self.assertEqual(self.store.get(ROM, layer.CORE_OPTIONS), {"mine": "b"})

    def test_a_value_back_at_openemuxs_leaves_the_layer(self):
        self.store.merge(ROM, "SFC", layer.CORE_OPTIONS, {"mine": "b"})
        launch = self._launch({"mine": "a"}, written={"mine": "b"})
        self.assertTrue(launch.keep_user_changes(self.store))
        self.assertFalse(self.store.has_changes(ROM))

    def test_a_value_the_pause_menu_set_is_openemuxs(self):
        launch = self._launch({"mine": "b"})
        launch.own({"mine": "b"})
        self.assertFalse(launch.keep_user_changes(self.store))

    def test_nothing_to_keep(self):
        self.assertFalse(self._launch({"mine": "b"}).keep_user_changes(None))
        self.assertFalse(self._launch({"mine": "b"}, rom_path=None).keep_user_changes(self.store))
        launch = self._launch({})
        Path(launch.path).unlink()
        self.assertFalse(launch.keep_user_changes(self.store))
        self.assertEqual(launch.write_back(), {})

    def test_a_file_that_is_not_text(self):
        launch = self._launch({})
        Path(launch.path).write_bytes(b'mine = "\xff"\n')
        with self.assertLogs("openemux.core.core_options", level="WARNING"):
            self.assertFalse(launch.keep_user_changes(self.store))

    def test_a_store_that_cannot_write_says_so(self):
        store = Mock()
        store.merge.side_effect = OSError("read-only")
        with self.assertLogs("openemux.core.core_options", level="WARNING"):
            self.assertFalse(self._launch({"mine": "b"}).keep_user_changes(store))


class _LauncherCase(unittest.TestCase):
    """A launch over a throwaway home, with a ``retroarch.cfg`` of the user's."""

    SNES9X = f"snes9x_libretro{CORE_SUFFIX}"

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
        self.user_cfg = self.base / ".config" / "retroarch" / "retroarch.cfg"
        self.user_cfg.parent.mkdir(parents=True)
        self.user_cfg.write_text(
            'rewind_granularity = "1"\nvideo_smooth = "false"\ninput_player1_a = "x"\n',
            encoding="utf-8",
        )
        binary = self.base / "retroarch"
        core = self.base / self.SNES9X
        binary.write_text("", encoding="utf-8")
        core.write_text("", encoding="utf-8")
        core.with_suffix(".info").write_text('needs_fullpath = "false"\n', encoding="utf-8")
        self.cfg = _DummyConfig(self.base, binary, core)
        self.cfg.retroarch_user = UserLayerStore(self.base / "retroarch_user.config")
        self.rom = self.base / "Game.sfc"
        self.rom.write_bytes(b"rom")
        self.launcher = RetroArchLauncher(self.base, self.cfg)

    def _launch(self, **kwargs):
        with patch("openemux.core.retroarch_launcher.subprocess.Popen") as popen_mock:
            popen_mock.return_value = Mock()
            proc, error = self.launcher.launch_process(str(self.rom), "SFC", **kwargs)
            _close_log(proc)
        self.assertIsNone(error)
        cmd = popen_mock.call_args[0][0]
        runtime = Path(cmd[cmd.index("--appendconfig") + 1]).read_text(encoding="utf-8")
        return proc, cmd, runtime


class TheCapturedLaunchTests(_LauncherCase):
    def test_retroarch_saves_into_a_copy_never_the_users_file(self):
        proc, cmd, runtime = self._launch()
        copy = Path(cmd[cmd.index("-c") + 1])
        self.assertTrue(copy.name.startswith("base_sfc_"))
        self.assertEqual(copy.read_text(encoding="utf-8"), self.user_cfg.read_text(encoding="utf-8"))
        if os.name != "nt":  # Windows has no owner-only mode bits to check
            self.assertEqual(copy.stat().st_mode & 0o777, 0o600)
        self.assertLess(cmd.index("-c"), cmd.index("-L"))
        self.assertIn('config_save_on_exit = "true"', runtime)
        capture = proc._openemux_config_capture
        self.assertEqual(capture.rom_path, str(self.rom))
        self.assertEqual(capture.expected["video_smooth"], "false")
        # Rewind is the user's to change; the bar's keys are OpenEmux's.
        self.assertNotIn("rewind_enable", capture.owned)
        self.assertIn("config_save_on_exit", capture.owned)

    def test_what_the_user_changed_reaches_the_next_launch(self):
        proc, cmd, _runtime = self._launch()
        copy = Path(cmd[cmd.index("-c") + 1])
        copy.write_text(
            'rewind_granularity = "4"\nvideo_smooth = "false"\nrewind_enable = "false"\n'
            'input_player1_a = "q"\nconfig_save_on_exit = "false"\n',
            encoding="utf-8",
        )
        self.assertTrue(proc._openemux_config_capture.collect(self.cfg.retroarch_user))
        self.assertEqual(
            self.cfg.retroarch_user.get(str(self.rom), layer.CONFIG),
            {"rewind_granularity": "4", "rewind_enable": "false"},
        )
        user_before = self.user_cfg.read_text(encoding="utf-8")
        _proc, _cmd, runtime = self._launch()
        self.assertIn('rewind_granularity = "4"', runtime)
        self.assertIn('rewind_enable = "false"', runtime)
        self.assertEqual(self.user_cfg.read_text(encoding="utf-8"), user_before)

    def test_a_layer_never_goes_over_what_openemux_owns(self):
        self.cfg.retroarch_user.merge(str(self.rom), "SFC", layer.CONFIG, {
            "config_save_on_exit": "false", "input_player1_a": "q", "video_smooth": "true",
        })
        _proc, _cmd, runtime = self._launch()
        self.assertIn('config_save_on_exit = "true"', runtime)
        self.assertNotIn('input_player1_a = "q"', runtime)
        self.assertIn('video_smooth = "true"', runtime)


class TheLaunchesThatKeepTodaysWayTests(_LauncherCase):
    def _no_capture(self, cmd, proc):
        self.assertNotIn("-c", cmd)
        self.assertIsNone(proc._openemux_config_capture)

    def test_no_retroarch_cfg_yet(self):
        self.user_cfg.unlink()
        proc, cmd, runtime = self._launch()
        self._no_capture(cmd, proc)
        self.assertIn('config_save_on_exit = "false"', runtime)

    def test_a_config_of_the_users_own(self):
        for flags in (["-c", str(self.user_cfg)], ["--config", str(self.user_cfg)], [f"--config={self.user_cfg}"]):
            self.cfg.get_retroarch_extra_flags = lambda flags=flags: list(flags)
            proc, cmd, _runtime = self._launch()
            self.assertIsNone(proc._openemux_config_capture)
            self.assertEqual(cmd.count("-c") + cmd.count("--config"), flags.count("-c") + flags.count("--config"))

    def test_a_copy_that_cannot_be_made(self):
        with patch("openemux.core.retroarch_launcher.shutil.copyfile", side_effect=OSError("full")):
            with self.assertLogs("openemux.core.retroarch_launcher", level="WARNING"):
                proc, cmd, _runtime = self._launch()
        self._no_capture(cmd, proc)

    def test_no_game_a_session_or_a_measuring_run(self):
        self.assertIsNone(self.launcher._capture_base("SFC", ["retroarch"], [], None, None, None))
        self.assertIsNone(self.launcher._capture_base("SFC", ["retroarch"], [], ROM, object(), None))
        self.assertIsNone(self.launcher._capture_base("SFC", ["retroarch"], [], ROM, None, object()))

    def test_no_store_no_layer(self):
        self.cfg.retroarch_user = None
        self.assertEqual(self.launcher._user_layer(ROM, layer.CONFIG), {})
        self.cfg.retroarch_user = UserLayerStore(self.base / "x.config")
        self.assertEqual(self.launcher._user_layer(None, layer.CONFIG), {})


class TheCoreOptionsLayerTests(unittest.TestCase):
    """The game's own core options, over the user's choices in OpenEmux."""

    DESMUME = f"desmume_libretro{CORE_SUFFIX}"

    def setUp(self):
        self._dir = TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.base = Path(self._dir.name)
        self.runtime = self.base / "runtime"
        self.runtime.mkdir()
        (self.base / ".config" / "retroarch" / "config").mkdir(parents=True)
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
        self.cfg.retroarch_user = UserLayerStore(self.base / "retroarch_user.config")
        self.launcher = RetroArchLauncher(self.base, self.cfg)

    def _launch(self, stamp, rom=ROM, bench=None):
        path = self.launcher._write_core_options(
            "NDS", self.DESMUME, self.runtime, stamp, launch_prefix=["retroarch"], rom_path=rom, bench=bench)
        return path, self.launcher.last_core_options

    def _ended(self, path, **changes):
        values = core_options.read_options_file(path)
        values.update(changes)
        Path(path).write_text(core_options.render_options_file(values), encoding="utf-8")

    def test_a_change_to_an_openemux_choice_is_the_games_and_wins(self):
        self.cfg.core_options.set_for_console("NDS", self.DESMUME, "desmume_internal_resolution", "512x384")
        path, launch = self._launch("20261230000001")
        self._ended(path, desmume_internal_resolution="1024x768")
        launch.write_back()
        self.assertTrue(launch.keep_user_changes(self.cfg.retroarch_user))
        self.assertEqual(
            self.cfg.retroarch_user.get(ROM, layer.CORE_OPTIONS), {"desmume_internal_resolution": "1024x768"})
        second, launch = self._launch("20261230000002")
        self.assertEqual(core_options.read_options_file(second)["desmume_internal_resolution"], "1024x768")
        # Put back to OpenEmux's: the layer is empty again.
        self._ended(second, desmume_internal_resolution="512x384")
        self.assertTrue(launch.keep_user_changes(self.cfg.retroarch_user))
        self.assertFalse(self.cfg.retroarch_user.has_changes(ROM))

    def test_the_screen_layout_the_game_ended_on_is_the_games_setting_not_the_layer(self):
        # Issue 1574: a layout changed while playing (the bar, a key) is kept
        # as the game's own Graphics setting, so it never lands in the layer.
        path, launch = self._launch("20261230000001")
        self._ended(path, desmume_screens_layout="top only")
        # The order the end of a game runs them in (runtime_manager).
        launch.keep_screen_layout(self.cfg.core_options)
        launch.write_back()
        launch.keep_user_changes(self.cfg.retroarch_user)
        self.assertFalse(self.cfg.retroarch_user.has_changes(ROM))
        self.assertEqual(
            self.cfg.core_options.get_for_rom(ROM, "NDS", self.DESMUME)["desmume_screens_layout"], "top only")

    def test_a_layer_alone_still_writes_the_file(self):
        self.cfg.retroarch_user.merge(ROM, "NDS", layer.CORE_OPTIONS, {"desmume_cpu_mode": "jit"})
        path, launch = self._launch("20261230000001")
        self.assertEqual(core_options.read_options_file(path)["desmume_cpu_mode"], "jit")
        self.assertIn("desmume_cpu_mode", launch.user_keys)

    def test_a_measuring_run_or_no_game_has_no_layer(self):
        self.cfg.retroarch_user.merge(ROM, "NDS", layer.CORE_OPTIONS, {"desmume_cpu_mode": "jit"})
        bench = Mock(options={})
        path, launch = self._launch("20261230000001", bench=bench)
        self.assertNotEqual(core_options.read_options_file(path).get("desmume_cpu_mode"), "jit")
        self.assertEqual(launch.user_keys, frozenset())
        _path, launch = self._launch("20261230000002", rom=None)
        self.assertEqual(launch.user_keys, frozenset())


if __name__ == "__main__":
    unittest.main()
