import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from openemux.core.config import ConfigManager


class ConfigBootstrapDefaultsTests(unittest.TestCase):
    def test_bootstrap_defaults_are_present(self):
        with TemporaryDirectory() as tmp_dir:
            cfg_path = Path(tmp_dir) / "config.yaml"
            manager = ConfigManager(config_file=cfg_path)
            state = manager.get_bootstrap_state()
            updater = manager.get_retroarch_updater_settings()

        self.assertEqual(state.get("status"), "pending")
        self.assertEqual(state.get("version"), 1)
        self.assertIn("completed_steps", state)
        self.assertTrue(updater["enabled"])
        self.assertEqual(updater["mode"], "buildbot_all_cores")
        self.assertIn("cores_base_url", updater)

    def test_bootstrap_need_run_transitions(self):
        with TemporaryDirectory() as tmp_dir:
            cfg_path = Path(tmp_dir) / "config.yaml"
            manager = ConfigManager(config_file=cfg_path)
            self.assertTrue(manager.bootstrap_needs_run())

            manager.start_bootstrap_run()
            self.assertTrue(manager.bootstrap_needs_run())

            manager.finish_bootstrap_success()
            self.assertFalse(manager.bootstrap_needs_run())

            manager.request_bootstrap_retry()
            self.assertTrue(manager.bootstrap_needs_run())

    def test_the_flatpak_migration_state_round_trips(self):
        # Issue 1558: what the copy from Flathub's RetroArch did, said once.
        with TemporaryDirectory() as tmp_dir:
            cfg_path = Path(tmp_dir) / "config.yaml"
            manager = ConfigManager(config_file=cfg_path)
            self.assertIsNone(manager.get_flatpak_migration())
            manager.mark_flatpak_migration_announced()  # nothing stored: no-op
            self.assertIsNone(manager.get_flatpak_migration())
            manager.set_flatpak_migration({"status": "copied", "copied": {"system": 2}, "kept": 0, "error": ""})
            stored = manager.get_flatpak_migration()
            self.assertEqual(stored["status"], "copied")
            self.assertFalse(stored["announced"])
            self.assertTrue(stored["at"].endswith("Z"))
            manager.mark_flatpak_migration_announced()
            reread = ConfigManager(config_file=cfg_path).get_flatpak_migration()
        self.assertTrue(reread["announced"])
        self.assertEqual(reread["copied"], {"system": 2})

    def test_the_updater_can_be_turned_on_again(self):
        # The old Flatpak default wrote it off (issue 1558).
        with TemporaryDirectory() as tmp_dir:
            cfg_path = Path(tmp_dir) / "config.yaml"
            manager = ConfigManager(config_file=cfg_path)
            manager.config["runtime"]["retroarch"]["updater"]["enabled"] = False
            manager.save_config()
            manager.enable_retroarch_updater()
            self.assertTrue(ConfigManager(config_file=cfg_path).get_retroarch_updater_settings()["enabled"])

    def test_locale_setter_normalizes_invalid_values(self):
        with TemporaryDirectory() as tmp_dir:
            cfg_path = Path(tmp_dir) / "config.yaml"
            manager = ConfigManager(config_file=cfg_path)

            manager.set_locale("de")
            self.assertEqual(manager.get_locale(), "de")

            manager.set_locale("invalid-locale")
            self.assertEqual(manager.get_locale(), "en")

    def test_cartridge_frame_is_on_by_default(self):
        with TemporaryDirectory() as tmp_dir:
            manager = ConfigManager(config_file=Path(tmp_dir) / "config.yaml")
            self.assertTrue(manager.get_ui_settings()["render_cartridge_overlay"])

    def test_view_mode_defaults_to_the_cartridge_shelf(self):
        with TemporaryDirectory() as tmp_dir:
            manager = ConfigManager(config_file=Path(tmp_dir) / "config.yaml")
            self.assertEqual(manager.get_view_mode(), "cartridge")

    def test_view_mode_round_trips_and_keeps_the_legacy_key_in_step(self):
        with TemporaryDirectory() as tmp_dir:
            cfg_path = Path(tmp_dir) / "config.yaml"
            manager = ConfigManager(config_file=cfg_path)

            manager.set_view_mode("list")
            settings = manager.get_ui_settings()
            self.assertEqual(settings["view_mode"], "list")
            self.assertFalse(settings["render_cartridge_overlay"])

            manager.flush()  # the view mode is written once the changes pause (issue 905)
            self.assertEqual(ConfigManager(config_file=cfg_path).get_view_mode(), "list")

    def test_zoom_defaults_to_100_percent_and_round_trips(self):
        with TemporaryDirectory() as tmp_dir:
            cfg_path = Path(tmp_dir) / "config.yaml"
            manager = ConfigManager(config_file=cfg_path)
            self.assertEqual(manager.get_zoom(), 1.0)

            manager.set_zoom(1.5)
            manager.flush()
            self.assertEqual(ConfigManager(config_file=cfg_path).get_zoom(), 1.5)

    def test_a_junk_zoom_does_not_break_the_library(self):
        with TemporaryDirectory() as tmp_dir:
            cfg_path = Path(tmp_dir) / "config.yaml"
            cfg_path.write_text("ui:\n  zoom: enormous\n", encoding="utf-8")
            self.assertEqual(ConfigManager(config_file=cfg_path).get_zoom(), 1.0)

    def test_an_unknown_view_mode_falls_back_instead_of_breaking_the_library(self):
        with TemporaryDirectory() as tmp_dir:
            cfg_path = Path(tmp_dir) / "config.yaml"
            cfg_path.write_text("ui:\n  view_mode: mosaic\n", encoding="utf-8")
            self.assertEqual(ConfigManager(config_file=cfg_path).get_view_mode(), "cartridge")

    def test_a_config_from_before_view_modes_carries_its_choice_over(self):
        """The cartridge switch was the only layout control there was."""
        with TemporaryDirectory() as tmp_dir:
            cfg_path = Path(tmp_dir) / "config.yaml"
            cfg_path.write_text(
                "ui:\n  version: 1\n  render_cartridge_overlay: false\n", encoding="utf-8"
            )
            self.assertEqual(ConfigManager(config_file=cfg_path).get_view_mode(), "cover")

    def test_config_written_before_the_new_default_switches_over_once(self):
        with TemporaryDirectory() as tmp_dir:
            cfg_path = Path(tmp_dir) / "config.yaml"
            cfg_path.write_text("ui:\n  render_cartridge_overlay: false\n", encoding="utf-8")

            manager = ConfigManager(config_file=cfg_path)
            self.assertTrue(manager.get_ui_settings()["render_cartridge_overlay"])

            # Turning it back off has to stick: the flip happens only once.
            manager.set_render_cartridge_overlay(False)
            manager.flush()  # a view-mode change is written once the changes pause (issue 905)
            reopened = ConfigManager(config_file=cfg_path)
            self.assertFalse(reopened.get_ui_settings()["render_cartridge_overlay"])


class TheAutoResumeSettingTests(unittest.TestCase):
    """"Resume where I left off" (issue 910): off until asked for."""

    def test_it_is_off_by_default(self):
        with TemporaryDirectory() as tmp_dir:
            manager = ConfigManager(config_file=Path(tmp_dir) / "config.yaml")
            self.assertFalse(manager.get_auto_resume())

    def test_it_survives_a_restart(self):
        with TemporaryDirectory() as tmp_dir:
            cfg_path = Path(tmp_dir) / "config.yaml"
            self.assertTrue(ConfigManager(config_file=cfg_path).set_auto_resume(1))
            self.assertTrue(ConfigManager(config_file=cfg_path).get_auto_resume())
            ConfigManager(config_file=cfg_path).set_auto_resume(False)
            self.assertFalse(ConfigManager(config_file=cfg_path).get_auto_resume())


class TheGameVolumeSettingTests(unittest.TestCase):
    """The volume the last game ended at (issue 939): unset until one changes it."""

    def test_it_is_unset_by_default(self):
        with TemporaryDirectory() as tmp_dir:
            manager = ConfigManager(config_file=Path(tmp_dir) / "config.yaml")
            self.assertIsNone(manager.get_game_volume_db())

    def test_it_survives_a_restart_rounded_and_clamped(self):
        with TemporaryDirectory() as tmp_dir:
            cfg_path = Path(tmp_dir) / "config.yaml"
            self.assertEqual(ConfigManager(config_file=cfg_path).set_game_volume_db(-3.04), -3.0)
            self.assertEqual(ConfigManager(config_file=cfg_path).get_game_volume_db(), -3.0)
            self.assertEqual(ConfigManager(config_file=cfg_path).set_game_volume_db(40), 12.0)
            self.assertEqual(ConfigManager(config_file=cfg_path).get_game_volume_db(), 12.0)

    def test_the_same_value_is_not_written_again(self):
        with TemporaryDirectory() as tmp_dir:
            manager = ConfigManager(config_file=Path(tmp_dir) / "config.yaml")
            manager.set_game_volume_db(-6.0)
            with mock.patch.object(manager, "save_config") as save:
                self.assertEqual(manager.set_game_volume_db(-6.0), -6.0)
            save.assert_not_called()

    def test_a_stored_value_that_is_not_a_number_is_ignored(self):
        with TemporaryDirectory() as tmp_dir:
            manager = ConfigManager(config_file=Path(tmp_dir) / "config.yaml")
            retroarch = manager.config["runtime"]["retroarch"]
            for junk in ("loud", True, None, [1]):
                retroarch["game_volume_db"] = junk
                self.assertIsNone(manager.get_game_volume_db())
            retroarch["game_volume_db"] = -200
            self.assertEqual(manager.get_game_volume_db(), -80.0)


class TheControllerLabelSettingsTests(unittest.TestCase):
    """Issue 914: which pad's letters the hints draw, and the confirm/cancel swap."""

    def test_defaults_follow_the_pad_and_keep_the_buttons_as_they_are(self):
        with TemporaryDirectory() as tmp_dir:
            manager = ConfigManager(config_file=Path(tmp_dir) / "config.yaml")
            self.assertEqual(manager.get_controller_glyph_family(), "auto")
            self.assertFalse(manager.get_swap_confirm_cancel())

    def test_they_survive_a_restart_and_junk_reads_as_auto(self):
        with TemporaryDirectory() as tmp_dir:
            cfg_path = Path(tmp_dir) / "config.yaml"
            manager = ConfigManager(config_file=cfg_path)
            manager.set_controller_glyph_family("nintendo")
            manager.set_swap_confirm_cancel(True)
            reopened = ConfigManager(config_file=cfg_path)
            self.assertEqual(reopened.get_controller_glyph_family(), "nintendo")
            self.assertTrue(reopened.get_swap_confirm_cancel())
            reopened.set_controller_glyph_family("sega")
            self.assertEqual(ConfigManager(config_file=cfg_path).get_controller_glyph_family(), "auto")


class TheDeferredAssetDebtTests(unittest.TestCase):
    """What the first boot leaves for the background (issue #442)."""

    def test_a_fresh_config_owes_nothing(self):
        with TemporaryDirectory() as tmp_dir:
            manager = ConfigManager(config_file=Path(tmp_dir) / "config.yaml")
            self.assertFalse(manager.deferred_assets_pending())

    def test_the_debt_survives_a_restart_until_it_is_paid(self):
        with TemporaryDirectory() as tmp_dir:
            cfg_path = Path(tmp_dir) / "config.yaml"
            ConfigManager(config_file=cfg_path).mark_deferred_assets_pending()
            reopened = ConfigManager(config_file=cfg_path)
            self.assertTrue(reopened.deferred_assets_pending())

            reopened.mark_deferred_assets_done()
            self.assertFalse(ConfigManager(config_file=cfg_path).deferred_assets_pending())


class TheUnavailableCoresTests(unittest.TestCase):
    """The curated cores the buildbot does not build here (issue #512)."""

    def test_a_config_without_the_key_has_none(self):
        with TemporaryDirectory() as tmp_dir:
            manager = ConfigManager(config_file=Path(tmp_dir) / "config.yaml")
            self.assertEqual(manager.get_unavailable_cores(), {"version": None, "names": []})

    def test_they_survive_a_restart(self):
        with TemporaryDirectory() as tmp_dir:
            cfg_path = Path(tmp_dir) / "config.yaml"
            ConfigManager(config_file=cfg_path).set_unavailable_cores(
                "1.17.0", ["b_libretro.so", "a_libretro.so"]
            )
            self.assertEqual(
                ConfigManager(config_file=cfg_path).get_unavailable_cores(),
                {"version": "1.17.0", "names": ["a_libretro.so", "b_libretro.so"]},
            )

    def test_a_hand_edited_value_reads_as_none(self):
        with TemporaryDirectory() as tmp_dir:
            manager = ConfigManager(config_file=Path(tmp_dir) / "config.yaml")
            bootstrap = manager.config.setdefault("setup", {}).setdefault("bootstrap", {})
            bootstrap["cores_unavailable"] = "junk"
            self.assertEqual(manager.get_unavailable_cores()["names"], [])
            bootstrap["cores_unavailable"] = {"version": "1.17.0", "names": "junk"}
            self.assertEqual(
                manager.get_unavailable_cores(), {"version": "1.17.0", "names": []}
            )


if __name__ == "__main__":
    unittest.main()
