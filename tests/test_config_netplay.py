"""The last host's address, kept for the next "Join someone's game" (issue 1105)."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml

from openemux.core.config import ConfigManager


class LastAddressTests(unittest.TestCase):
    def setUp(self):
        self._dir = TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.path = Path(self._dir.name) / "config.yaml"

    def _manager(self, stored=None):
        if stored is not None:
            self.path.write_text(yaml.safe_dump(stored), encoding="utf-8")
        return ConfigManager(config_file=self.path)

    def test_none_yet(self):
        self.assertEqual(self._manager().get_netplay_last_address(), "")

    def test_it_survives_a_restart(self):
        self._manager().set_netplay_last_address("  192.168.0.12 ")
        self.assertEqual(self._manager().get_netplay_last_address(), "192.168.0.12")

    def test_garbage_in_the_file_reads_as_none(self):
        self.assertEqual(self._manager({"netplay": "x"}).get_netplay_last_address(), "")
        self.assertEqual(self._manager({"netplay": {"last_address": 12}}).get_netplay_last_address(), "")

    def test_a_section_that_is_not_a_mapping_is_replaced(self):
        manager = self._manager({"netplay": ["x"]})
        manager.set_netplay_last_address(None)
        self.assertEqual(manager.get_netplay_last_address(), "")
        manager.set_netplay_last_address("a" * 400)
        self.assertEqual(len(manager.get_netplay_last_address()), ConfigManager.NETPLAY_ADDRESS_MAX)


if __name__ == "__main__":
    unittest.main()
