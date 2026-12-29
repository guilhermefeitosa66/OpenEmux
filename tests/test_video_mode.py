"""Issue 1530: RetroArch's fullscreen toggle, read from the launch's log.

The toggle rebuilds the video driver, and some hardware-rendered cores come
back from it on their default graphics settings; the game session relaunches
such a game in the new mode. These tests feed the watcher the lines RetroArch
writes (copied from a real Dolphin run's shape, nothing of a game in them).
"""

import os
import tempfile
import unittest
from pathlib import Path

from openemux.core.video_mode import VideoModeWatcher

_START = [
    "[INFO] [Environ] GET_PREFERRED_HW_RENDER: RETRO_HW_CONTEXT_OPENGL_CORE.",
    "[INFO] [Environ] SET_HW_RENDER, context type: glcore.",
    "[INFO] [Video] Set video size to: 1280x720.",
]
_TO_FULLSCREEN = ["[INFO] [Video] Set video size to: fullscreen.", "[INFO] [GLX] Using windowed fullscreen."]
_TO_WINDOW = ["[INFO] [Video] Set video size to: 1280x720."]


class VideoModeWatcherTests(unittest.TestCase):
    def setUp(self):
        handle, path = tempfile.mkstemp(suffix=".log")
        os.close(handle)
        self.path = Path(path)
        self.addCleanup(self.path.unlink)
        self.watcher = VideoModeWatcher(str(self.path))

    def write(self, lines, end="\n"):
        with open(self.path, "a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + end)

    def test_the_start_of_the_game_is_not_a_toggle(self):
        self.write(_START)
        self.assertIsNone(self.watcher.poll())
        self.assertFalse(self.watcher.fullscreen)
        self.assertTrue(self.watcher.hw_render)

    def test_a_toggle_each_way_is_reported_with_the_new_mode(self):
        self.write(_START)
        self.watcher.poll()
        self.write(_TO_FULLSCREEN)
        self.assertIs(self.watcher.poll(), True)
        self.assertIsNone(self.watcher.poll())
        self.write(_TO_WINDOW)
        self.assertIs(self.watcher.poll(), False)

    def test_a_game_started_fullscreen_reports_the_way_back(self):
        self.write(_START[:2] + _TO_FULLSCREEN)
        self.assertIsNone(self.watcher.poll())
        self.assertTrue(self.watcher.fullscreen)
        self.write(_TO_WINDOW)
        self.assertIs(self.watcher.poll(), False)

    def test_there_and_back_between_polls_still_counts(self):
        # The context was rebuilt twice: the settings are lost all the same.
        self.write(_START)
        self.watcher.poll()
        self.write(_TO_FULLSCREEN + _TO_WINDOW)
        self.assertIs(self.watcher.poll(), False)

    def test_a_rebuild_in_the_same_mode_is_not_a_toggle(self):
        # A core asking for a new frame size rebuilds the driver too.
        self.write(_START)
        self.watcher.poll()
        self.write(["[INFO] [Video] Set video size to: 1280x720."])
        self.assertIsNone(self.watcher.poll())

    def test_a_software_core_says_so(self):
        self.write(["[INFO] [Video] Set video size to: 1280x720."])
        self.watcher.poll()
        self.assertFalse(self.watcher.hw_render)

    def test_a_failed_hardware_request_is_not_a_hardware_core(self):
        self.write(["[ERROR] [Environ] SET_HW_RENDER: No valid callback passed, returning..."])
        self.watcher.poll()
        self.assertFalse(self.watcher.hw_render)

    def test_a_line_cut_by_the_read_waits_for_its_end(self):
        self.write(_START)
        self.watcher.poll()
        self.write(["[INFO] [Video] Set video size to: full"], end="")
        self.assertIsNone(self.watcher.poll())
        self.write(["screen."])
        self.assertIs(self.watcher.poll(), True)

    def test_no_log_is_no_toggle(self):
        self.assertIsNone(VideoModeWatcher(str(self.path) + ".missing").poll())
        self.assertIsNone(VideoModeWatcher(None).poll())


if __name__ == "__main__":
    unittest.main()
