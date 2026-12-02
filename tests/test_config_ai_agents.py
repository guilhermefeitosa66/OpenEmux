"""The settings issue 1031 added: AI agents, the update check, RetroArch drivers."""

import shutil
import tempfile
import unittest
from pathlib import Path

import yaml

from openemux.core.config import ConfigManager


class _Case(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.path = self.tmp / "config.yaml"
        self.config = ConfigManager(self.path)

    def stored(self):
        return yaml.safe_load(self.path.read_text(encoding="utf-8"))


class AiAgentsSwitchTests(_Case):
    def test_off_by_default(self):
        self.assertFalse(self.config.get_ai_agents_enabled())

    def test_turning_it_on_is_written_at_once(self):
        self.assertTrue(self.config.set_ai_agents_enabled(1))
        self.assertTrue(self.config.get_ai_agents_enabled())
        # openemux-mcp reads the file, not the debounced copy in memory.
        self.assertIs(self.stored()["ai_agents"]["enabled"], True)

    def test_a_hand_edited_section_that_is_not_a_mapping_reads_as_off(self):
        self.config.config["ai_agents"] = "yes"
        self.assertFalse(self.config.get_ai_agents_enabled())
        self.config.set_ai_agents_enabled(True)
        self.assertEqual(self.config.config["ai_agents"], {"enabled": True})

    def test_only_a_real_true_counts(self):
        self.config.config["ai_agents"] = {"enabled": "true"}
        self.assertFalse(self.config.get_ai_agents_enabled())


class UpdateCheckTests(_Case):
    def test_the_setter_stores_a_bool(self):
        self.assertFalse(self.config.set_update_check_on_startup(0))
        self.assertFalse(self.config.get_update_settings()["check_on_startup"])
        self.assertTrue(self.config.set_update_check_on_startup("x"))


class RetroArchDriverTests(_Case):
    def test_a_driver_name_is_normalized_and_stored(self):
        self.assertEqual(self.config.set_retroarch_video_driver(" Vulkan "), "vulkan")
        self.assertEqual(self.config.get_retroarch_video_driver(), "vulkan")
        self.assertEqual(self.config.set_retroarch_audio_driver("pulse"), "pulse")
        self.assertEqual(self.config.get_retroarch_audio_driver(), "pulse")

    def test_anything_but_a_bare_name_is_refused(self):
        # The value lands in RetroArch's appendconfig: no quotes, no newlines.
        for bad in ("", None, 'gl"\nvideo_fullscreen = "true', "a b", "x" * 33):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    self.config.set_retroarch_audio_driver(bad)
        self.assertNotEqual(self.config.get_retroarch_audio_driver(), "a b")


if __name__ == "__main__":
    unittest.main()
