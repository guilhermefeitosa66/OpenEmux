"""The port devices of a launch, in the remap file RetroArch reads (issue 1513)."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from openemux.core import port_remap


class TheDeviceLinesTests(unittest.TestCase):
    def test_only_the_device_lines_by_port(self):
        overrides = {
            "input_libretro_device_p10": '"1"',
            "input_player1_up": '"up"',
            "input_libretro_device_p2": '"513"',
            "input_libretro_device_p1": '"513"',
            "input_libretro_device_px": '"9"',
        }
        self.assertEqual(
            port_remap.device_lines(overrides),
            [
                ("input_libretro_device_p1", '"513"'),
                ("input_libretro_device_p2", '"513"'),
                ("input_libretro_device_p10", '"1"'),
            ],
        )


class WritingTheRemapTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.runtime = Path(self._tmp.name)
        self.folder = port_remap.remaps_dir(self.runtime)

    def test_the_core_file_holds_the_devices_and_retroarch_is_pointed_at_it(self):
        lines = port_remap.write(
            self.runtime,
            "dolphin-emu",
            {"input_libretro_device_p1": '"513"', "input_player1_a": '"x"', "input_libretro_device_p2": '"513"'},
        )
        rmp = self.folder / "dolphin-emu" / "dolphin-emu.rmp"
        self.assertEqual(
            rmp.read_text(encoding="utf-8"),
            'input_libretro_device_p1 = "513"\ninput_libretro_device_p2 = "513"\n',
        )
        self.assertEqual(
            lines,
            {
                "input_remapping_directory": f'"{self.folder}"',
                "auto_remaps_enable": '"true"',
                "input_remap_sort_by_controller_enable": '"false"',
            },
        )

    def test_a_file_left_from_before_is_gone(self):
        stale = self.folder / "Other" / "Game.rmp"
        stale.parent.mkdir(parents=True)
        stale.write_text("input_libretro_device_p1 = \"5\"\n", encoding="utf-8")
        port_remap.write(self.runtime, "dolphin-emu", {"input_libretro_device_p1": '"1"'})
        self.assertFalse(stale.exists())
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), ["dolphin-emu"])

    def test_no_device_writes_nothing(self):
        self.assertEqual(port_remap.write(self.runtime, "dolphin-emu", {"input_player1_a": '"x"'}), {})
        self.assertFalse(self.folder.exists())

    def test_a_file_that_cannot_be_written_leaves_the_launch_as_it_was(self):
        with patch.object(Path, "write_bytes", side_effect=OSError("read-only")), self.assertLogs(
            "openemux.core.port_remap", "WARNING"
        ) as logs:
            lines = port_remap.write(self.runtime, "dolphin-emu", {"input_libretro_device_p1": '"1"'})
        self.assertEqual(lines, {})
        self.assertIn("read-only", "\n".join(logs.output))


if __name__ == "__main__":
    unittest.main()
