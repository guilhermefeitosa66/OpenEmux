"""The save history switch and folder (issue 1168)."""

import shutil
import tempfile
import unittest
from pathlib import Path

import yaml

from openemux.core.config import ConfigManager


class SaveHistorySettingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.path = self.tmp / "config.yaml"
        self.config = ConfigManager(self.path)

    def test_on_by_default(self):
        self.assertTrue(self.config.get_save_history_enabled())

    def test_turning_it_off_is_written(self):
        self.assertFalse(self.config.set_save_history_enabled(0))
        self.assertFalse(self.config.get_save_history_enabled())
        stored = yaml.safe_load(self.path.read_text(encoding="utf-8"))
        self.assertIs(stored["save_history"]["enabled"], False)

    def test_a_hand_edited_section_that_is_not_a_mapping_reads_as_on(self):
        self.config.config["save_history"] = "no"
        self.assertTrue(self.config.get_save_history_enabled())
        self.config.set_save_history_enabled(False)
        self.assertEqual(self.config.config["save_history"], {"enabled": False})

    def test_the_copies_live_beside_the_config(self):
        self.assertEqual(self.config.get_save_history_dir(), self.tmp / "save-history")


if __name__ == "__main__":
    unittest.main()
