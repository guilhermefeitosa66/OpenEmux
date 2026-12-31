"""The interface theme setting (issue #198)."""

import unittest
from unittest import mock
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml

from openemux.core.config import ConfigManager
from openemux.core.theme import (
    DEFAULT_THEME,
    NEW_INSTALL_THEMES,
    THEME_OPENEMUX,
    THEME_DARK,
    THEME_LIGHT,
    THEME_SYSTEM,
    THEMES,
    is_custom_theme_id,
    normalize_slot,
    normalize_theme,
    resolve_slot,
    toggled_theme,
)


class NormalizeThemeTests(unittest.TestCase):
    def test_every_known_theme_survives(self):
        for theme in THEMES:
            self.assertEqual(normalize_theme(theme), theme)

    def test_case_and_padding_are_forgiven(self):
        self.assertEqual(normalize_theme("  DARK "), THEME_DARK)

    def test_anything_else_is_the_default(self):
        # A hand-edited config, or one written by a future version.
        for value in ("Solarized!", "", None, 3, [], "-dash", "a" * 49, "my theme"):
            self.assertEqual(normalize_theme(value), DEFAULT_THEME, repr(value))

    def test_a_custom_theme_id_is_kept(self):
        # Whether the folder exists is decided when the theme is applied.
        for value in ("midnight", "nord-2", "9lives"):
            self.assertEqual(normalize_theme(value), value)

    def test_custom_ids_never_shadow_a_built_in(self):
        for theme in THEMES:
            self.assertFalse(is_custom_theme_id(theme))
        self.assertFalse(is_custom_theme_id(None))
        self.assertTrue(is_custom_theme_id("dark-2"))

    def test_the_default_follows_the_desktop(self):
        self.assertEqual(DEFAULT_THEME, THEME_SYSTEM)


class ToggledThemeTests(unittest.TestCase):
    def test_dark_offers_light_and_back(self):
        self.assertEqual(toggled_theme(True), THEME_LIGHT)
        self.assertEqual(toggled_theme(False), THEME_DARK)


class ToggledThemeSlotTests(unittest.TestCase):
    def test_the_toggle_goes_to_the_other_slot(self):
        # Showing the dark slot's theme, the toggle pins the light slot's.
        self.assertEqual(toggled_theme(True, "pastel", "dracula"), "pastel")
        self.assertEqual(toggled_theme(False, "pastel", "dracula"), "dracula")


class NormalizeSlotTests(unittest.TestCase):
    def test_the_slots_own_built_in_is_kept(self):
        self.assertEqual(normalize_slot("light", THEME_LIGHT), THEME_LIGHT)
        self.assertEqual(normalize_slot(" DARK", THEME_DARK), THEME_DARK)

    def test_system_and_the_other_built_in_are_the_slots_default(self):
        for value in (THEME_SYSTEM, THEME_DARK, "nonsense!", None):
            self.assertEqual(normalize_slot(value, THEME_LIGHT), THEME_LIGHT, repr(value))
        self.assertEqual(normalize_slot(THEME_LIGHT, THEME_DARK), THEME_DARK)

    def test_theme_ids_are_kept_for_the_painter_to_check(self):
        self.assertEqual(normalize_slot("dracula", THEME_DARK), "dracula")
        self.assertEqual(normalize_slot("midnight", THEME_LIGHT), "midnight")


class _Theme:
    def __init__(self, theme_id, base):
        self.id, self.base = theme_id, base


class _Store:
    def __init__(self, *themes):
        self.themes = {theme.id: theme for theme in themes}

    def get(self, theme_id):
        return self.themes.get(theme_id)


class ResolveSlotTests(unittest.TestCase):
    def test_a_built_in_is_painted_plain(self):
        self.assertIsNone(resolve_slot(THEME_DARK, THEME_DARK, _Store()))

    def test_a_theme_of_the_slots_base_is_painted(self):
        night = _Theme("night", THEME_DARK)
        self.assertIs(resolve_slot("night", THEME_DARK, _Store(night)), night)

    def test_a_missing_theme_falls_back_to_the_built_in(self):
        self.assertIsNone(resolve_slot("deleted", THEME_DARK, _Store()))
        self.assertIsNone(resolve_slot("deleted", THEME_DARK, None))

    def test_a_theme_of_the_other_base_falls_back_too(self):
        day = _Theme("day", THEME_LIGHT)
        self.assertIsNone(resolve_slot("day", THEME_DARK, _Store(day)))


class ThemeSlotConfigTests(unittest.TestCase):
    def _manager(self, tmp_dir):
        return ConfigManager(config_file=Path(tmp_dir) / "config.yaml")

    def test_an_older_config_has_plain_light_and_dark_slots(self):
        with TemporaryDirectory() as tmp_dir:
            manager = self._manager(tmp_dir)
            for key in ("theme_light", "theme_dark"):
                manager.config["ui"].pop(key, None)
            ui = manager.get_ui_settings()
            self.assertEqual((ui["theme_light"], ui["theme_dark"]), (THEME_LIGHT, THEME_DARK))

    def test_slots_round_trip(self):
        with TemporaryDirectory() as tmp_dir:
            cfg_path = Path(tmp_dir) / "config.yaml"
            manager = ConfigManager(config_file=cfg_path)
            self.assertEqual(manager.set_theme_slot(THEME_LIGHT, "pastel"), "pastel")
            self.assertEqual(manager.set_theme_slot(THEME_DARK, "dracula"), "dracula")
            manager.flush()
            ui = ConfigManager(config_file=cfg_path).get_ui_settings()
            self.assertEqual((ui["theme_light"], ui["theme_dark"]), ("pastel", "dracula"))

    def test_a_slot_refuses_system_and_the_other_built_in(self):
        with TemporaryDirectory() as tmp_dir:
            manager = self._manager(tmp_dir)
            self.assertEqual(manager.set_theme_slot(THEME_LIGHT, THEME_SYSTEM), THEME_LIGHT)
            self.assertEqual(manager.set_theme_slot(THEME_DARK, THEME_LIGHT), THEME_DARK)
            manager.config["ui"]["theme_dark"] = "Bad value!"
            self.assertEqual(manager.get_ui_settings()["theme_dark"], THEME_DARK)

    def test_there_are_only_two_slots(self):
        with TemporaryDirectory() as tmp_dir:
            with self.assertRaises(ValueError):
                self._manager(tmp_dir).set_theme_slot(THEME_SYSTEM, THEME_LIGHT)


class DeleteThemeConfigTests(unittest.TestCase):
    """Deleting a user theme forgets it everywhere (issue 1441)."""

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.manager = ConfigManager(config_file=Path(tmp.name) / "config.yaml")
        # System mode with plain slots, as an existing config has them (a new
        # install starts on OpenEmux, issue 1597).
        self.manager.set_theme(THEME_SYSTEM)
        self.manager.set_theme_slot(THEME_DARK, THEME_DARK)
        self.day = self.manager.themes.create("Day", THEME_LIGHT, {}).id
        self.night = self.manager.themes.create("Night", THEME_DARK, {}).id

    def ui(self):
        return self.manager.get_ui_settings()

    def test_on_screen_is_the_theme_in_use_or_a_slot_under_system(self):
        self.manager.set_theme_slot(THEME_DARK, self.night)
        self.assertTrue(self.manager.theme_on_screen(self.night))
        self.assertFalse(self.manager.theme_on_screen(self.day))
        self.manager.set_theme(self.day)
        self.assertTrue(self.manager.theme_on_screen(self.day))
        self.assertFalse(self.manager.theme_on_screen(self.night))

    def test_the_theme_in_use_goes_back_to_system(self):
        self.manager.set_theme(self.night)
        self.assertTrue(self.manager.delete_theme(self.night))
        self.assertIsNone(self.manager.themes.get(self.night))
        self.assertEqual(self.ui()["theme"], THEME_SYSTEM)

    def test_a_slot_under_system_goes_back_to_its_default(self):
        self.manager.set_theme_slot(THEME_LIGHT, self.day)
        self.manager.set_theme_slot(THEME_DARK, self.night)
        self.assertTrue(self.manager.delete_theme(self.night))
        self.assertEqual((self.ui()["theme_light"], self.ui()["theme_dark"]), (self.day, THEME_DARK))
        self.assertEqual(self.ui()["theme"], THEME_SYSTEM)

    def test_a_slot_under_a_pinned_theme_is_reset_without_a_repaint(self):
        self.manager.set_theme_slot(THEME_DARK, self.night)
        self.manager.set_theme(self.day)
        self.assertFalse(self.manager.delete_theme(self.night))
        self.assertEqual(self.ui()["theme_dark"], THEME_DARK)
        self.assertEqual(self.ui()["theme"], self.day)

    def test_a_failed_delete_changes_no_setting(self):
        self.manager.set_theme(self.night)
        self.manager.set_theme_slot(THEME_DARK, self.night)
        with mock.patch.object(self.manager.themes, "delete", side_effect=OSError("busy")):
            with self.assertRaises(OSError):
                self.manager.delete_theme(self.night)
        self.assertEqual((self.ui()["theme"], self.ui()["theme_dark"]), (self.night, self.night))


class ThemeConfigTests(unittest.TestCase):
    def _manager(self, tmp_dir):
        return ConfigManager(config_file=Path(tmp_dir) / "config.yaml")

    def test_a_new_install_starts_on_openemux(self):
        # Issue 1597: the project's own theme, in the dark slot too.
        with TemporaryDirectory() as tmp_dir:
            cfg_path = Path(tmp_dir) / "config.yaml"
            ui = ConfigManager(config_file=cfg_path).get_ui_settings()
            self.assertEqual((ui["theme"], ui["theme_light"], ui["theme_dark"]),
                             (THEME_OPENEMUX, THEME_LIGHT, THEME_OPENEMUX))
            # Written down at once, so the next start reads it back.
            stored = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))["ui"]
            self.assertEqual({key: stored[key] for key in NEW_INSTALL_THEMES}, NEW_INSTALL_THEMES)

    def test_the_toggle_goes_from_openemux_to_light_and_back(self):
        with TemporaryDirectory() as tmp_dir:
            ui = self._manager(tmp_dir).get_ui_settings()
            light, dark = ui["theme_light"], ui["theme_dark"]
            self.assertEqual(toggled_theme(True, light, dark), THEME_LIGHT)
            self.assertEqual(toggled_theme(False, light, dark), THEME_OPENEMUX)

    def test_an_existing_config_keeps_what_it_holds(self):
        # Nobody's look changes on an update: a stored System stays System.
        with TemporaryDirectory() as tmp_dir:
            cfg_path = Path(tmp_dir) / "config.yaml"
            cfg_path.write_text(yaml.safe_dump({"ui": {
                "theme": THEME_SYSTEM, "theme_light": THEME_LIGHT, "theme_dark": THEME_DARK,
            }}), encoding="utf-8")
            ui = ConfigManager(config_file=cfg_path).get_ui_settings()
            self.assertEqual((ui["theme"], ui["theme_light"], ui["theme_dark"]),
                             (THEME_SYSTEM, THEME_LIGHT, THEME_DARK))

    def test_an_existing_config_lacking_the_keys_reads_as_system(self):
        # A key missing from a config means what it meant when it was written.
        with TemporaryDirectory() as tmp_dir:
            cfg_path = Path(tmp_dir) / "config.yaml"
            cfg_path.write_text(yaml.safe_dump({"locale": "en"}), encoding="utf-8")
            ui = ConfigManager(config_file=cfg_path).get_ui_settings()
            self.assertEqual((ui["theme"], ui["theme_light"], ui["theme_dark"]),
                             (DEFAULT_THEME, THEME_LIGHT, THEME_DARK))
            self.assertEqual(DEFAULT_THEME, THEME_SYSTEM)

    def test_round_trips(self):
        with TemporaryDirectory() as tmp_dir:
            cfg_path = Path(tmp_dir) / "config.yaml"
            manager = ConfigManager(config_file=cfg_path)
            manager.set_theme(THEME_DARK)
            manager.flush()  # the theme is written once the changes pause (issue 905)

            reloaded = ConfigManager(config_file=cfg_path)
            self.assertEqual(reloaded.get_ui_settings()["theme"], THEME_DARK)

    def test_an_unknown_stored_value_reads_back_as_the_default(self):
        with TemporaryDirectory() as tmp_dir:
            cfg_path = Path(tmp_dir) / "config.yaml"
            manager = ConfigManager(config_file=cfg_path)
            manager.config["ui"]["theme"] = "Mid night!"
            # Junk is what a missing value is (System), not the new install's.
            self.assertEqual(manager.get_ui_settings()["theme"], THEME_SYSTEM)

    def test_setting_an_unknown_value_stores_the_default(self):
        with TemporaryDirectory() as tmp_dir:
            manager = self._manager(tmp_dir)
            self.assertEqual(manager.set_theme("Mid night!"), THEME_SYSTEM)

    def test_a_custom_theme_id_round_trips(self):
        with TemporaryDirectory() as tmp_dir:
            cfg_path = Path(tmp_dir) / "config.yaml"
            manager = ConfigManager(config_file=cfg_path)
            self.assertEqual(manager.set_theme("midnight"), "midnight")
            manager.flush()
            reloaded = ConfigManager(config_file=cfg_path)
            self.assertEqual(reloaded.get_ui_settings()["theme"], "midnight")

    def test_the_manager_has_a_theme_store_beside_the_config(self):
        with TemporaryDirectory() as tmp_dir:
            manager = self._manager(tmp_dir)
            self.assertEqual(manager.themes.root, Path(tmp_dir) / "themes")


if __name__ == "__main__":
    unittest.main()
