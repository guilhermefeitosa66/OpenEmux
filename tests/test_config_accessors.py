"""The `ConfigManager` accessors the rest of the suite never happened to ask for.

`config.py` is covered by a `test_config_<concern>.py` family, and between them
they left 79 statements: a dozen plain getters nothing had needed, the
normalising each setter does on the way in, and -- the substantial part -- the
one-time library migration that renames the pre-1.0 console directories and the
tree move underneath it.

Everything runs against a throwaway config directory; nothing here reads or
writes the developer's own `~/.openemux`.
"""

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from openemux.core import config as config_module
from openemux.core.config import (
    DEFAULT_UPDATE_TIMEOUT,
    MIGRATION_VERSION,
    ConfigManager,
    normalize_artwork_providers,
    normalize_background_strength,
)
from openemux.core.systems import LEGACY_ID_MAP, SYSTEM_IDS
from tests.platform_marks import posix_only


class _ConfigCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.config = ConfigManager(self.tmp / "config.yaml")


class NormalisingWhatWasStoredTests(unittest.TestCase):

    def test_a_provider_entry_that_is_not_a_mapping_is_dropped(self):
        # A hand-edited config, or one from a version that stored strings.
        providers = normalize_artwork_providers(["screenscraper", {"id": "libretro"}])
        self.assertTrue(all(isinstance(entry, dict) for entry in providers))
        self.assertIn("libretro", [entry["id"] for entry in providers])


class LoadingAConfigDocumentTests(_ConfigCase):
    """What a hand-edited or older config document is turned into."""

    def _reload(self, document):
        import yaml

        path = self.tmp / "hand-edited.yaml"
        path.write_text(yaml.safe_dump(document), encoding="utf-8")
        return ConfigManager(path).config

    def test_a_console_list_with_nothing_the_app_knows_falls_back_to_all(self):
        loaded = self._reload({"consoles": ["NOT-A-CONSOLE"]})
        self.assertEqual(loaded["consoles"], list(SYSTEM_IDS))

    def test_a_console_list_is_resolved_to_the_canonical_ids(self):
        loaded = self._reload({"consoles": ["SNES"]})
        self.assertEqual(loaded["consoles"], ["SFC"])

    def test_a_completed_step_list_of_the_wrong_shape_is_reset(self):
        loaded = self._reload(
            {"setup": {"bootstrap": {"completed_steps": "not a list"}}}
        )
        self.assertEqual(loaded["setup"]["bootstrap"]["completed_steps"], [])


class AWriterSwappingTheFileTests(_ConfigCase):
    """Windows refuses an open while os.replace swaps the file (issue 1092)."""

    def _denied(self, times):
        real_open = open
        calls = {"n": 0}

        def _open(path, *args, **kwargs):
            if Path(path) == self.config.config_file and calls["n"] < times:
                calls["n"] += 1
                raise PermissionError(13, "Permission denied")
            return real_open(path, *args, **kwargs)

        return mock.patch("builtins.open", _open), calls

    def test_a_brief_denial_is_waited_out_and_the_config_kept(self):
        self.config.set_roms_path("/games/mine")
        patch, calls = self._denied(2)
        with patch, mock.patch.object(config_module, "_RETRY_DENIED_READ", True), mock.patch.object(
            config_module.time, "sleep"
        ) as sleep:
            loaded = self.config.load_config()
        self.assertEqual(calls["n"], 2)
        self.assertEqual(sleep.call_count, 2)
        self.assertEqual(loaded["roms_path"], "/games/mine")
        self.assertEqual(list(self.tmp.glob("config.yaml.broken-*")), [])

    def test_a_denial_that_lasts_is_handled_as_an_unreadable_file(self):
        patch, calls = self._denied(config_module._READ_ATTEMPTS)
        with patch, mock.patch.object(config_module, "_RETRY_DENIED_READ", True), mock.patch.object(
            config_module.time, "sleep"
        ), mock.patch.object(
            config_module, "quarantine_state_file"
        ) as quarantine, self.assertLogs("openemux.core.config", level="ERROR"):
            self.config.load_config()
        self.assertEqual(calls["n"], config_module._READ_ATTEMPTS)
        self.assertIsInstance(quarantine.call_args.args[1], PermissionError)


class ADeniedReadElsewhereTests(_ConfigCase):
    def test_off_windows_a_denied_read_is_not_retried(self):
        real_open = open
        calls = []

        def _open(path, *args, **kwargs):
            if Path(path) == self.config.config_file:
                calls.append(path)
                raise PermissionError(13, "Permission denied")
            return real_open(path, *args, **kwargs)

        with mock.patch("builtins.open", _open), mock.patch.object(
            config_module, "_RETRY_DENIED_READ", False
        ), mock.patch.object(config_module, "quarantine_state_file"), self.assertLogs(
            "openemux.core.config", level="ERROR"
        ):
            self.config.load_config()
        self.assertEqual(len(calls), 1)


class WhereTheArtworkLivesTests(_ConfigCase):
    def test_covers_follow_the_rom_library_by_default(self):
        self.assertEqual(self.config.get_covers_dir(), self.config.get_roms_path())

    def test_a_covers_directory_of_its_own_is_honoured(self):
        self.config.config.setdefault("covers", {})["dir"] = "/somewhere/covers"
        self.assertEqual(self.config.get_covers_dir(), Path("/somewhere/covers"))

    def test_the_cover_source_is_normalised_on_the_way_in(self):
        self.config.set_cover_sync_setting("cover_source", "NONSENSE")
        self.assertEqual(
            self.config.get_cover_sync_settings()["cover_source"],
            config_module.DEFAULT_COVER_SOURCE,
        )

    def test_the_artwork_type_is_normalised_on_the_way_in(self):
        self.config.set_cover_sync_setting("cover_art_type", "NONSENSE")
        self.assertEqual(
            self.config.get_cover_sync_settings()["cover_art_type"],
            config_module.DEFAULT_COVER_ART_TYPE,
        )

    def test_any_other_setting_is_stored_as_it_arrives(self):
        self.config.set_cover_sync_setting("screenscraper_user", "player1")
        self.assertEqual(
            self.config.get_cover_sync_settings()["screenscraper_user"], "player1"
        )


class WhereTheScreenshotsLiveTests(_ConfigCase):
    """Issue 1133: beside the config, one folder per console."""

    def test_the_screenshots_follow_the_config_directory(self):
        self.assertEqual(self.config.get_screenshots_dir(), self.tmp / "screenshots")

    def test_a_console_alias_is_resolved(self):
        self.assertEqual(self.config.get_console_screenshots_dir("SNES"), self.tmp / "screenshots" / "SFC")


class TheUpdateSettingsTests(_ConfigCase):
    def test_opting_in_to_every_core_owes_the_sweep_again(self):
        # Issue 908: the sweep fetches the pickable cores only; the switch
        # fetches the rest, starting with the next sweep.
        self.assertFalse(self.config.get_retroarch_updater_settings()["download_all_cores"])
        self.config.mark_deferred_assets_done()
        self.assertTrue(self.config.set_download_all_cores(True))
        self.assertTrue(self.config.get_retroarch_updater_settings()["download_all_cores"])
        self.assertTrue(self.config.deferred_assets_pending())
        self.config.mark_deferred_assets_done()
        self.assertFalse(self.config.set_download_all_cores(False))
        self.assertFalse(self.config.deferred_assets_pending())

    def test_a_timeout_that_is_not_a_number_falls_back_to_the_default(self):
        self.config.config.setdefault("updates", {})["timeout_seconds"] = "soon"
        self.assertEqual(
            self.config.get_update_settings()["timeout_seconds"], DEFAULT_UPDATE_TIMEOUT
        )

    def test_a_timeout_the_user_set_is_used(self):
        self.config.config.setdefault("updates", {})["timeout_seconds"] = 30
        self.assertEqual(self.config.get_update_settings()["timeout_seconds"], 30)


class TheLibraryLayoutSettingsTests(_ConfigCase):
    def test_the_sort_order_is_normalised_on_the_way_out(self):
        self.config.config.setdefault("ui", {})["sort_order"] = "nonsense"
        self.assertEqual(
            self.config.get_sort_order(), config_module.normalize_sort_order(None)
        )

    def test_a_scope_override_of_the_wrong_shape_is_ignored(self):
        self.config.config.setdefault("ui", {})["scope_overrides"] = {"SFC": "nonsense"}
        self.assertEqual(self.config.get_scope_overrides(), {})

    def test_a_display_key_the_app_does_not_know_is_never_stored(self):
        self.config.set_scope_display("SFC", "not-a-key", "value")
        self.assertEqual(self.config.get_scope_overrides(), {})

    def test_the_first_open_scan_is_on_unless_it_was_turned_off(self):
        self.assertTrue(self.config.auto_scan_on_first_open())
        self.config.config.setdefault("library", {})["auto_scan_on_first_open"] = False
        self.assertFalse(self.config.auto_scan_on_first_open())

    def test_the_playlists_and_input_directories_are_reported(self):
        self.assertTrue(str(self.config.get_playlists_dir()))
        self.assertTrue(str(self.config.get_input_dir()))


class TheRuntimeSettingsTests(_ConfigCase):
    def test_the_default_backend_is_the_retroarch_wrapper(self):
        self.assertEqual(self.config.get_runtime_mode(), "retroarch_wrapper")

    def test_a_console_falls_back_to_the_global_backend(self):
        self.assertEqual(
            self.config.get_runtime_mode_for_console("SFC"), "retroarch_wrapper"
        )

    def test_a_console_with_a_backend_of_its_own_uses_it(self):
        runtime = self.config.config.setdefault("runtime", {})
        runtime["console_backend"] = {"SFC": "embedded"}
        self.assertEqual(self.config.get_runtime_mode_for_console("SNES"), "embedded")

    def test_the_game_windows_settings_are_dropped_on_load(self):
        # The window that captured RetroArch's, and its volume slider, are
        # gone (issue #469): a config that still carries them sheds them.
        path = self.tmp / "old.yaml"
        path.write_text(
            "runtime:\n  game_window: true\n  master_volume_db: -6.0\n", encoding="utf-8"
        )
        runtime = ConfigManager(path).config["runtime"]
        self.assertNotIn("game_window", runtime)
        self.assertNotIn("master_volume_db", runtime)
        self.assertEqual(runtime["mode"], "retroarch_wrapper")

    def test_the_extra_retroarch_flags_default_to_none_at_all(self):
        self.assertEqual(self.config.get_retroarch_extra_flags(), [])

    def test_the_audio_and_video_drivers_are_reported_raw(self):
        retroarch = self.config.config.setdefault("runtime", {}).setdefault(
            "retroarch", {}
        )
        retroarch["audio_driver"] = "pulse"
        retroarch["video_driver"] = "gl"
        self.assertEqual(self.config.get_retroarch_audio_driver(), "pulse")
        self.assertEqual(self.config.get_retroarch_video_driver(), "gl")

    def test_a_core_override_for_a_console_the_app_does_not_know_is_refused(self):
        self.config.set_console_core_override("NOT-A-CONSOLE", "x_libretro.so")
        cores = self.config.config["runtime"]["retroarch"]["cores"]
        self.assertNotIn("NOT-A-CONSOLE", cores)

    def test_the_import_mode_is_reported(self):
        self.assertTrue(self.config.get_import_mode())

    def test_a_console_with_no_controls_profile_reports_an_empty_one(self):
        self.assertEqual(self.config.get_controls_profile("SFC"), {})


class TheDelegatedStoresTests(_ConfigCase):
    def test_the_shader_store_is_reachable_through_the_manager(self):
        self.assertEqual(
            self.config.get_shaders_config_file(), self.config.shaders.config_file
        )
        self.assertTrue(isinstance(self.config.get_shader_settings(), dict))

    def test_a_roms_effective_shader_comes_from_the_shader_store(self):
        self.config.set_shader_for_console("SFC", "crt")
        self.assertEqual(self.config.get_shader_for_rom("/roms/a.sfc", "SFC"), "crt")

    def test_a_console_cartridge_colour_round_trips(self):
        self.config.set_cartridge_color_for_console("SFC", "black")
        self.assertEqual(self.config.get_cartridge_color_for_console("SFC"), "black")


class TheBootstrapLedgerTests(_ConfigCase):
    def test_a_completed_step_is_recorded_once(self):
        self.config.mark_bootstrap_step_completed("playlists_seed")
        self.config.mark_bootstrap_step_completed("playlists_seed")
        self.assertEqual(
            self.config.get_bootstrap_state()["completed_steps"], ["playlists_seed"]
        )


@posix_only("directory permissions decide whether the layout can be created")
class CreatingTheLibraryLayoutTests(_ConfigCase):
    def test_a_migration_that_cannot_run_is_reported_not_raised(self):
        with mock.patch.object(
            ConfigManager,
            "_run_library_migration_if_needed",
            side_effect=OSError("read-only"),
        ):
            failed = self.config.ensure_rom_directories()
        self.assertIn(self.config.get_roms_path(), failed)

    def test_input_profiles_that_cannot_be_seeded_are_reported_not_raised(self):
        with mock.patch.object(
            ConfigManager, "ensure_input_profiles", side_effect=OSError("read-only")
        ):
            self.config.ensure_rom_directories()

    def test_an_unwritable_library_is_named_in_the_log(self):
        with mock.patch.object(
            config_module, "_try_mkdir", side_effect=lambda path, failed: failed.append(path)
        ):
            with self.assertLogs("openemux.core.config", level="WARNING"):
                failed = self.config.ensure_rom_directories()
        self.assertTrue(failed)


@posix_only("the pre-1.0 library layout this renames")
class TheLegacyLibraryMigrationTests(_ConfigCase):
    """One-time, and it keeps a copy of everything it touches."""

    def setUp(self):
        super().setUp()
        self.roms = self.tmp / "roms"
        self.playlists = self.tmp / "playlists"
        self.playlists.mkdir(parents=True)
        self.config.config["roms_path"] = str(self.roms)
        self.config.config.setdefault("library", {})["playlists_dir"] = str(
            self.playlists
        )
        self.old_id, self.new_id = next(iter(LEGACY_ID_MAP.items()))
        self.old_id = self.old_id.lower()

    def migrate(self):
        self.config._run_library_migration_if_needed(self.roms)

    def test_a_library_already_migrated_is_left_alone(self):
        self.config.config["library"]["migration"] = {"version": MIGRATION_VERSION}
        (self.playlists / f"{self.old_id}.list").write_text("x", encoding="utf-8")
        self.migrate()
        self.assertTrue((self.playlists / f"{self.old_id}.list").exists())
        self.assertFalse((self.playlists / f"{self.new_id}.list").exists())

    def test_an_old_playlist_is_copied_to_the_new_id_and_backed_up(self):
        (self.playlists / f"{self.old_id}.list").write_text("game", encoding="utf-8")
        self.migrate()
        self.assertTrue((self.playlists / f"{self.new_id}.list").exists())
        backups = list(self.playlists.glob("_migration_backup_*"))
        self.assertEqual(len(backups), 1)
        self.assertTrue((backups[0] / f"{self.old_id}.list").exists())

    def test_a_new_playlist_that_already_exists_is_not_overwritten(self):
        (self.playlists / f"{self.old_id}.list").write_text("old", encoding="utf-8")
        (self.playlists / f"{self.new_id}.list").write_text("new", encoding="utf-8")
        self.migrate()
        self.assertEqual(
            (self.playlists / f"{self.new_id}.list").read_text(encoding="utf-8"), "new"
        )

    def test_the_old_console_folder_stays_where_it_is(self):
        # Issue 1147: ``nes``/``snes``/``gba`` are recognised in place, and a
        # move here would undo a user's rename to one of those names.
        old_dir = self.roms / self.old_id
        (old_dir / "covers").mkdir(parents=True)
        (old_dir / "Game.rom").write_bytes(b"rom")
        (old_dir / "covers" / "Game.png").write_bytes(b"png")
        self.migrate()
        self.assertTrue((old_dir / "Game.rom").is_file())
        self.assertTrue((old_dir / "covers" / "Game.png").is_file())
        self.assertFalse((self.roms / self.new_id).exists())

    def test_covers_kept_in_the_old_shared_folder_move_too(self):
        legacy = self.roms / "covers" / self.old_id
        legacy.mkdir(parents=True)
        (legacy / "Game.png").write_bytes(b"png")
        self.migrate()
        self.assertTrue(
            (self.roms / self.new_id / "covers" / "Game.png").is_file()
        )

    def test_the_migration_records_that_it_ran(self):
        self.migrate()
        self.assertEqual(
            self.config.config["library"]["migration"]["version"], MIGRATION_VERSION
        )


@posix_only("moving a directory tree between two paths")
class MovingATreeTests(_ConfigCase):
    def setUp(self):
        super().setUp()
        self.src = self.tmp / "src"
        self.dst = self.tmp / "dst"

    def move(self, **kwargs):
        self.config._move_tree_contents(self.src, self.dst, **kwargs)

    def test_a_source_that_is_not_there_moves_nothing(self):
        self.move()
        self.assertFalse(self.dst.exists())

    def test_a_source_that_is_a_file_moves_nothing(self):
        self.src.write_bytes(b"x")
        self.move()
        self.assertFalse(self.dst.exists())

    def test_every_entry_is_moved_across(self):
        self.src.mkdir()
        (self.src / "a.rom").write_bytes(b"a")
        (self.src / "sub").mkdir()
        (self.src / "sub" / "b.rom").write_bytes(b"b")
        self.move()
        self.assertTrue((self.dst / "a.rom").is_file())
        self.assertTrue((self.dst / "sub" / "b.rom").is_file())

    def test_a_file_that_is_already_there_is_never_overwritten(self):
        self.src.mkdir()
        self.dst.mkdir()
        (self.src / "a.rom").write_bytes(b"old")
        (self.dst / "a.rom").write_bytes(b"new")
        self.move()
        self.assertEqual((self.dst / "a.rom").read_bytes(), b"new")

    def test_a_directory_that_is_already_there_is_merged_into(self):
        self.src.mkdir()
        self.dst.mkdir()
        (self.src / "sub").mkdir()
        (self.src / "sub" / "a.rom").write_bytes(b"a")
        (self.dst / "sub").mkdir()
        self.move()
        self.assertTrue((self.dst / "sub" / "a.rom").is_file())
        self.assertFalse((self.src / "sub").exists())


@posix_only("removing an emptied directory tree")
class RemovingAnEmptiedTreeTests(_ConfigCase):
    def test_a_path_that_is_not_there_is_nothing_to_remove(self):
        self.config._remove_empty_tree(self.tmp / "gone")

    def test_a_file_is_never_removed_as_a_tree(self):
        path = self.tmp / "a.rom"
        path.write_bytes(b"x")
        self.config._remove_empty_tree(path)
        self.assertTrue(path.exists())

    def test_an_empty_tree_is_removed_from_the_leaves_up(self):
        deep = self.tmp / "a" / "b" / "c"
        deep.mkdir(parents=True)
        self.config._remove_empty_tree(self.tmp / "a")
        self.assertFalse((self.tmp / "a").exists())

    def test_a_tree_that_still_holds_something_is_kept(self):
        deep = self.tmp / "a" / "b"
        deep.mkdir(parents=True)
        (deep / "keep.rom").write_bytes(b"x")
        self.config._remove_empty_tree(self.tmp / "a")
        self.assertTrue((deep / "keep.rom").is_file())



class TheLogPanelSettingTests(_ConfigCase):
    """Off until asked for; the bar button and Settings share it (issue #461)."""

    def test_it_starts_off(self):
        self.assertFalse(self.config.get_ui_settings()["show_log_panel"])

    def test_it_is_stored(self):
        self.config.set_show_log_panel(True)
        self.assertTrue(self.config.get_ui_settings()["show_log_panel"])


class TheStartFullscreenSettingTests(_ConfigCase):
    """Windowed until asked for; read by the launcher at each launch (issue #505)."""

    def test_it_starts_off(self):
        self.assertFalse(self.config.get_ui_settings()["start_games_fullscreen"])

    def test_it_is_stored_in_the_file(self):
        self.config.set_start_games_fullscreen(True)
        self.assertTrue(self.config.get_ui_settings()["start_games_fullscreen"])
        reloaded = ConfigManager(self.tmp / "config.yaml")
        self.assertIs(reloaded.get_ui_settings()["start_games_fullscreen"], True)

    def test_a_hand_edited_value_comes_back_a_bool(self):
        for stored, expected in (("yes", True), (1, True), (0, False)):
            self.config.config["ui"]["start_games_fullscreen"] = stored
            self.assertIs(self.config.get_ui_settings()["start_games_fullscreen"], expected)
class ThePlayStatusSuggestionsSettingTests(_ConfigCase):
    """The first session and RetroAchievements set the status (issue 1171)."""

    def test_on_by_default_and_kept(self):
        self.assertIs(self.config.get_play_status_suggestions(), True)
        self.assertIs(self.config.set_play_status_suggestions(0), False)
        self.assertIs(self.config.get_play_status_suggestions(), False)
        self.config.config["ui"].pop("play_status_suggestions", None)
        self.assertIs(self.config.get_play_status_suggestions(), True)


class TheClickOpensDetailsSettingTests(_ConfigCase):
    """A click on a game opens its details by default (issue 1072)."""

    def test_rename_on_save_is_on_by_default_and_kept(self):
        # Issue 1086: saving Game details renames the file after the metadata.
        self.assertIs(self.config.get_rename_on_save(), True)
        self.assertIs(self.config.get_ui_settings()["rename_on_save"], True)
        self.assertIs(self.config.set_rename_on_save(0), False)
        self.assertIs(self.config.get_rename_on_save(), False)
        self.config.config["ui"].pop("rename_on_save", None)
        self.assertIs(self.config.get_rename_on_save(), True)

    def test_it_starts_on(self):
        self.assertIs(self.config.get_click_opens_details(), True)
        self.assertIs(self.config.get_ui_settings()["click_opens_details"], True)

    def test_it_is_stored_in_the_file(self):
        self.assertIs(self.config.set_click_opens_details(0), False)
        self.assertIs(self.config.get_click_opens_details(), False)
        reloaded = ConfigManager(self.tmp / "config.yaml")
        self.assertIs(reloaded.get_click_opens_details(), False)
        self.assertIs(reloaded.get_ui_settings()["click_opens_details"], False)

    def test_a_hand_edited_value_comes_back_a_bool(self):
        for stored, expected in (("yes", True), (1, True), (0, False), ("", False)):
            self.config.config["ui"]["click_opens_details"] = stored
            self.assertIs(self.config.get_click_opens_details(), expected)

    def test_a_config_without_the_key_reads_on(self):
        self.config.config["ui"].pop("click_opens_details", None)
        self.assertIs(self.config.get_click_opens_details(), True)
        self.assertIs(self.config.get_ui_settings()["click_opens_details"], True)


class TheBezelSettingsTests(_ConfigCase):
    """One bezel per 4:3 console, none by default (issue #507)."""

    def png(self, name="My Frame.png", width=960, height=540):
        # Decodable: the import decodes it, not only its header.
        import gi
        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import GdkPixbuf
        path = self.tmp / name
        pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, width, height)
        pixbuf.fill(0x204060FF)
        pixbuf.savev(str(path), "png", [], [])
        return path

    def test_every_console_starts_with_none(self):
        settings = self.config.get_bezel_settings()
        self.assertEqual(settings["console_overrides"], {})
        self.assertEqual(settings["custom_dir"], self.tmp / "bezels")
        self.assertEqual(self.config.get_bezel_for_console("MD"), "none")

    def test_a_choice_is_stored_under_the_canonical_id_and_none_drops_it(self):
        self.config.set_bezel_for_console("SNES", "simple")
        self.assertEqual(self.config.get_bezel_for_console("SFC"), "simple")
        self.assertEqual(ConfigManager(self.tmp / "config.yaml").get_bezel_for_console("SFC"),
                         "simple")
        self.config.set_bezel_for_console("SFC", "none")
        self.assertNotIn("SFC", self.config.config["bezels"]["console_overrides"])

    def test_an_unknown_stored_mode_reads_as_none(self):
        self.config.config["bezels"]["console_overrides"]["MD"] = "fancy"
        self.config.config["bezels"]["console_overrides"]["SNES"] = "simple"
        self.assertEqual(self.config.get_bezel_settings()["console_overrides"], {"SFC": "simple"})

    def test_an_old_config_without_the_section_has_none_anywhere(self):
        del self.config.config["bezels"]
        self.assertEqual(self.config.get_bezel_for_console("MD"), "none")
        self.assertIsNone(self.config.get_custom_bezel_name("MD"))
        self.config.set_bezel_for_console("MD", "simple")
        self.assertEqual(self.config.get_bezel_for_console("MD"), "simple")

    def test_a_hand_emptied_section_is_written_into_again(self):
        # ``bezels:`` or ``console_overrides:`` left empty loads as None.
        self.config.config["bezels"] = None
        self.config.set_bezel_for_console("MD", "simple")
        self.assertEqual(self.config.get_bezel_for_console("MD"), "simple")
        self.config.config["bezels"] = {"console_overrides": None, "custom_names": None}
        self.assertIsNone(self.config.set_custom_bezel("PS", self.png()))
        self.assertEqual(self.config.get_bezel_for_console("PS"), "custom")
        self.assertEqual(self.config.get_custom_bezel_name("PS"), "My Frame.png")

    def test_a_section_that_is_not_a_mapping_reads_as_no_bezels(self):
        # A launch reads this on every start: a hand-edited scalar must not
        # crash it, nor the Video page.
        self.config.config["bezels"] = "simple"
        self.assertEqual(self.config.get_bezel_for_console("MD"), "none")
        self.config.config["bezels"] = {"console_overrides": ["MD"],
                                        "custom_names": {"PS": None}}
        self.assertEqual(self.config.get_bezel_settings()["console_overrides"], {})
        self.assertIsNone(self.config.get_custom_bezel_name("PS"))

    def test_a_custom_image_is_imported_and_selected(self):
        self.assertIsNone(self.config.set_custom_bezel("PS", self.png()))
        self.assertEqual(self.config.get_bezel_for_console("PS"), "custom")
        self.assertEqual(self.config.get_custom_bezel_name("PS"), "My Frame.png")
        self.assertTrue((self.tmp / "bezels" / "PS.png").is_file())

    def test_a_bad_image_changes_nothing(self):
        bad = self.tmp / "photo.png"
        bad.write_bytes(b"\xff\xd8\xff" * 20)
        self.assertEqual(self.config.set_custom_bezel("PS", bad), "not_png")
        self.assertEqual(self.config.set_custom_bezel("PS", self.png("s.png", 100, 100)),
                         "too_small")
        self.assertEqual(self.config.set_custom_bezel("PS", self.tmp / "gone.png"), "unreadable")
        self.assertEqual(self.config.get_bezel_for_console("PS"), "none")

    def test_a_copy_that_fails_is_unreadable(self):
        with mock.patch.object(config_module.bezels, "import_custom", side_effect=OSError("full")):
            self.assertEqual(self.config.set_custom_bezel("PS", self.png()), "unreadable")
        self.assertEqual(self.config.get_bezel_for_console("PS"), "none")


class BackgroundPictureSettingTests(_ConfigCase):
    def test_an_old_config_shows_the_picture_at_full_strength(self):
        ui = self.config.get_ui_settings()
        self.assertTrue(ui["background_picture"])
        self.assertEqual(ui["background_strength"], 100)

    def test_both_are_stored(self):
        self.config.set_background_picture(False)
        self.assertEqual(self.config.set_background_strength(42.4), 42)
        self.config.save_config()
        again = ConfigManager(self.tmp / "config.yaml").get_ui_settings()
        self.assertFalse(again["background_picture"])
        self.assertEqual(again["background_strength"], 42)

    def test_a_strength_is_a_whole_percent_in_range(self):
        self.assertEqual(normalize_background_strength(150), 100)
        self.assertEqual(normalize_background_strength(-3), 0)
        self.assertEqual(normalize_background_strength("55"), 55)
        for bad in (None, "much", float("nan"), [1]):
            self.assertEqual(normalize_background_strength(bad), 100, bad)
        self.config.config["ui"]["background_strength"] = "junk"
        self.assertEqual(self.config.get_ui_settings()["background_strength"], 100)


if __name__ == "__main__":
    unittest.main()


class GameMetadataSettingsTests(_ConfigCase):
    """The Table columns and the automatic lookup's start (issues 1023/1024)."""

    def test_the_metadata_file_sits_beside_the_config(self):
        self.assertEqual(self.config.get_game_metadata_file(), self.tmp / "game_metadata.json")

    def test_table_columns_default_and_are_normalised(self):
        from openemux.core.library_view import DEFAULT_TABLE_COLUMNS

        self.assertEqual(self.config.get_table_columns(), list(DEFAULT_TABLE_COLUMNS))
        self.config.set_table_columns([])
        self.assertEqual(self.config.get_table_columns(), [])
        self.config.set_table_columns(["region", "bogus", "developer", "region", "notes"])
        self.assertEqual(self.config.get_table_columns(), ["region", "developer"])
        self.config.config["ui"]["table_columns"] = "developer"
        self.assertEqual(self.config.get_table_columns(), [])

    def test_table_art_defaults_to_the_cover_and_is_normalised(self):
        # A config from before issue 1039 has no key: the cover, as it showed.
        self.assertEqual(self.config.get_table_art(), "cover")
        self.config.set_table_art("Cartridge")
        self.assertEqual(self.config.get_table_art(), "cartridge")
        self.assertEqual(self.config.config["ui"]["table_art"], "cartridge")
        self.config.set_table_art("none")
        self.assertEqual(self.config.get_table_art(), "none")
        self.config.config["ui"]["table_art"] = "poster"
        self.assertEqual(self.config.get_table_art(), "cover")

    def test_table_widths_are_saved_per_column_and_reset(self):
        self.assertEqual(self.config.get_table_widths(), {})
        self.assertEqual(self.config.set_table_width("title", 300), {"title": 300})
        self.config.set_table_width("developer", 5)
        self.assertEqual(self.config.get_table_widths(), {"title": 300, "developer": 48})
        self.config.set_table_width("title", None)
        self.assertEqual(self.config.get_table_widths(), {"developer": 48})
        self.config.set_table_width("bogus", 200)
        self.assertEqual(self.config.get_table_widths(), {"developer": 48})

    def test_lookup_since_is_stamped_once(self):
        self.assertEqual(self.config.ensure_metadata_lookup_since(clock=lambda: 50.0), 50.0)
        self.assertEqual(self.config.ensure_metadata_lookup_since(clock=lambda: 99.0), 50.0)
        self.config.config["metadata"] = {"lookup_since": "garbage"}
        self.assertEqual(self.config.ensure_metadata_lookup_since(clock=lambda: 70.0), 70.0)
        self.config.config["metadata"] = "garbage"
        self.assertEqual(self.config.ensure_metadata_lookup_since(clock=lambda: 80.0), 80.0)

    def test_a_column_sort_is_kept(self):
        self.config.set_sort_order("meta_developer_desc")
        self.assertEqual(self.config.get_sort_order(), "meta_developer_desc")


class MetadataSourcesTests(_ConfigCase):
    """Issue 1217: the game info sources, in order, each with a switch."""

    def test_a_new_config_has_every_source_on_screenscraper_first(self):
        self.assertEqual(
            self.config.get_metadata_sources(),
            [{"id": "screenscraper", "enabled": True}, {"id": "libretro", "enabled": True},
             {"id": "retroachievements", "enabled": True}],
        )
        self.assertEqual(self.config.get_cover_sync_settings()["metadata_sources"], self.config.get_metadata_sources())

    def test_screenscraper_off_for_artwork_starts_off_here(self):
        providers = self.config.get_artwork_providers()
        for entry in providers:
            entry["enabled"] = entry["id"] != "screenscraper"
        self.config.set_artwork_providers(providers)
        self.assertEqual(self.config.get_metadata_sources()[0], {"id": "screenscraper", "enabled": False})

    def test_set_keeps_the_order_and_survives_a_reload(self):
        saved = self.config.set_metadata_sources([{"id": "libretro", "enabled": True}])
        self.assertEqual([entry["id"] for entry in saved], ["libretro", "screenscraper", "retroachievements"])
        reloaded = ConfigManager(self.tmp / "config.yaml")
        self.assertEqual(reloaded.get_metadata_sources(), saved)
        # The artwork switch no longer decides once the list is stored.
        providers = reloaded.get_artwork_providers()
        for entry in providers:
            entry["enabled"] = False
        reloaded.set_artwork_providers(providers)
        self.assertTrue(reloaded.get_metadata_sources()[1]["enabled"])

    def test_a_broken_metadata_section_is_replaced(self):
        self.config.config["metadata"] = "junk"
        self.assertEqual(len(self.config.get_metadata_sources()), 3)
        self.config.set_metadata_sources([])
        self.assertIsInstance(self.config.config["metadata"], dict)


class TheAchievementsOrderTests(_ConfigCase):
    """One sort for every game's full achievement list (issue 1380)."""

    def test_recent_by_default_and_kept(self):
        self.assertEqual(self.config.get_achievements_order(), "recent")
        self.assertEqual(self.config.set_achievements_order("rarest"), "rarest")
        self.assertEqual(self.config.get_achievements_order(), "rarest")
        self.config.flush()
        reloaded = ConfigManager(self.tmp / "config.yaml")
        self.assertEqual(reloaded.get_achievements_order(), "rarest")

    def test_an_odd_value_is_the_default(self):
        self.assertEqual(self.config.set_achievements_order("loudest"), "recent")
        self.config.config["ui"]["achievements_order"] = 3
        self.assertEqual(self.config.get_achievements_order(), "recent")


class HandEditedExtraFlagsTests(_ConfigCase):
    """``extra_flags`` as a person may leave it in config.yaml (issue #1439)."""

    def _flags_from(self, value_yaml):
        path = self.tmp / "edited.yaml"
        path.write_text(
            "runtime:\n  retroarch:\n    extra_flags:" + value_yaml + "\n", encoding="utf-8"
        )
        return ConfigManager(path).get_retroarch_extra_flags()

    def test_an_empty_value_means_no_flags(self):
        self.assertEqual(self._flags_from(""), [])

    def test_a_string_is_split_like_a_command_line(self):
        self.assertEqual(
            self._flags_from(' "--fullscreen --config \'/tmp/my dir/x.cfg\'"'),
            ["--fullscreen", "--config", "/tmp/my dir/x.cfg"],
        )

    def test_a_string_with_an_open_quote_is_ignored_with_a_warning(self):
        with self.assertLogs("openemux.core.config", level="WARNING"):
            self.assertEqual(self._flags_from(' "--config \'/tmp/x"'), [])

    def test_a_list_keeps_its_scalars_as_text_and_drops_the_rest(self):
        with self.assertLogs("openemux.core.config", level="WARNING") as logs:
            flags = self._flags_from(
                " ['--max-frames', 600, '--scale', 1.5, '--x', true, '--y', false,"
                " null, [nested], {a: 1}, '--verbose']"
            )
        self.assertEqual(
            flags,
            ["--max-frames", "600", "--scale", "1.5", "--x", "true", "--y", "false",
             "--verbose"],
        )
        self.assertEqual(len(logs.records), 3)

    def test_any_other_value_means_no_flags(self):
        self.assertEqual(self._flags_from(" {fullscreen: true}"), [])
        self.assertEqual(self._flags_from(" 7"), [])
