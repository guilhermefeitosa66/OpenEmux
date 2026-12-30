"""Which RetroArch a launch runs: ours, or a stock one (issue 1557)."""

import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from openemux.core import retroarch_build

OURS = "Version: 1.22.2-openemux.1 (Git e3b486c) Dec 29 2026\n"
STOCK = "Version: 1.22.2 (Git 69a4f0e)\n"


class _Run:
    """A stand-in for the probe's runner that records its calls."""

    def __init__(self, stdout="", stderr="", raises=None):
        self.output, self.raises = stdout + stderr, raises
        self.calls = []

    def __call__(self, argv, env=None):
        self.calls.append((argv, {"env": env}))
        if self.raises is not None:
            raise self.raises
        return self.output


class VersionOfTests(unittest.TestCase):
    def setUp(self):
        retroarch_build.clear_cache()
        self.addCleanup(retroarch_build.clear_cache)
        self._dir = TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.binary = Path(self._dir.name) / "retroarch"
        self.binary.write_text("#!/bin/sh\n", encoding="utf-8")

    def test_our_build_answers_with_its_marker(self):
        run = _Run(stdout=OURS)
        version = retroarch_build.version_of([str(self.binary)], run=run)
        self.assertEqual(version, "1.22.2-openemux.1")
        self.assertTrue(retroarch_build.is_openemux_build(version))
        argv, _kwargs = run.calls[0]
        self.assertEqual(argv, [str(self.binary), "--version"])

    def test_a_stock_build_is_not_ours(self):
        version = retroarch_build.version_of([str(self.binary)], run=_Run(stderr=STOCK))
        self.assertEqual(version, "1.22.2")
        self.assertFalse(retroarch_build.is_openemux_build(version))

    def test_the_marker_counts_only_as_a_whole_version(self):
        self.assertFalse(retroarch_build.is_openemux_build("1.22.2-openemux."))
        self.assertFalse(retroarch_build.is_openemux_build("openemux.1"))
        self.assertFalse(retroarch_build.is_openemux_build(None))
        self.assertFalse(retroarch_build.is_openemux_build(""))

    def test_no_version_in_the_output_is_no_answer(self):
        version = retroarch_build.version_of([str(self.binary)], run=_Run(stdout="usage: ...\n"))
        self.assertIsNone(version)
        self.assertFalse(retroarch_build.is_openemux_build(version))

    def test_a_binary_that_cannot_run_is_no_answer(self):
        for error in (OSError("exec format error"), subprocess.TimeoutExpired("retroarch", 5)):
            with self.subTest(error=type(error).__name__):
                retroarch_build.clear_cache()
                run = _Run(raises=error)
                self.assertIsNone(retroarch_build.version_of([str(self.binary)], run=run))

    def test_a_missing_binary_is_never_run(self):
        run = _Run(stdout=OURS)
        missing = Path(self._dir.name) / "nowhere" / "retroarch"
        self.assertIsNone(retroarch_build.version_of([str(missing)], run=run))
        self.assertEqual(run.calls, [])

    def test_a_bare_name_is_looked_up_on_path(self):
        run = _Run(stdout=OURS)
        with mock.patch.object(retroarch_build.shutil, "which", return_value=str(self.binary)):
            self.assertEqual(retroarch_build.version_of(["retroarch"], run=run), "1.22.2-openemux.1")
        with mock.patch.object(retroarch_build.shutil, "which", return_value=None):
            self.assertIsNone(retroarch_build.version_of(["not-installed"], run=run))
        self.assertEqual(len(run.calls), 1)

    def test_a_flatpak_prefix_is_stock_and_never_run(self):
        # Flathub's org.libretro.RetroArch: stock by definition, and a probe
        # would start a whole sandbox.
        run = _Run(stdout=OURS)
        for prefix in (["flatpak-spawn", "--host", "flatpak", "run", "org.libretro.RetroArch"],
                       ["/usr/bin/flatpak", "run", "org.libretro.RetroArch"]):
            with self.subTest(prefix=prefix[0]):
                self.assertIsNone(retroarch_build.version_of(prefix, run=run))
        self.assertIsNone(retroarch_build.version_of([], run=run))
        self.assertEqual(run.calls, [])

    def test_the_answer_is_cached_per_binary(self):
        run = _Run(stdout=OURS)
        for _ in range(3):
            retroarch_build.version_of([str(self.binary)], run=run)
        self.assertEqual(len(run.calls), 1)

    def test_a_failure_is_cached_too(self):
        # A binary that hangs on --version would cost every launch its timeout.
        run = _Run(raises=subprocess.TimeoutExpired("retroarch", 5))
        retroarch_build.version_of([str(self.binary)], run=run)
        retroarch_build.version_of([str(self.binary)], run=run)
        self.assertEqual(len(run.calls), 1)

    def test_a_changed_binary_is_asked_again(self):
        retroarch_build.version_of([str(self.binary)], run=_Run(stdout=STOCK))
        stat = self.binary.stat()
        os.utime(self.binary, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))
        run = _Run(stdout=OURS)
        self.assertEqual(retroarch_build.version_of([str(self.binary)], run=run), "1.22.2-openemux.1")
        self.assertEqual(len(run.calls), 1)

    def test_another_prefix_for_the_same_binary_is_asked_again(self):
        retroarch_build.version_of([str(self.binary)], run=_Run(stdout=STOCK))
        run = _Run(stdout=OURS)
        retroarch_build.version_of([str(self.binary), "--appimage-extract-and-run"], run=run)
        self.assertEqual(run.calls[0][0], [str(self.binary), "--appimage-extract-and-run", "--version"])

    def test_the_launch_environment_is_passed_through(self):
        run = _Run(stdout=OURS)
        retroarch_build.version_of([str(self.binary)], run=run, env={"A": "1"})
        self.assertEqual(run.calls[0][1]["env"], {"A": "1"})

    def test_an_unreadable_binary_is_no_answer(self):
        run = _Run(stdout=OURS)
        with mock.patch.object(retroarch_build.os, "stat", side_effect=PermissionError("denied")):
            self.assertIsNone(retroarch_build.version_of([str(self.binary)], run=run))
        self.assertEqual(run.calls, [])


class TheRealRunnerTests(unittest.TestCase):
    """``_run`` against real processes: this interpreter stands in for RetroArch."""

    def test_it_returns_stdout_and_stderr_together(self):
        script = "import sys; print('Version: 1.22.2-openemux.1'); print('log', file=sys.stderr)"
        output = retroarch_build._run([sys.executable, "-c", script])
        self.assertIn("1.22.2-openemux.1", output)
        self.assertIn("log", output)

    def test_it_ignores_a_swapped_popen(self):
        # A launch test that replaces subprocess.Popen never sees the probe.
        with mock.patch("subprocess.Popen") as popen:
            output = retroarch_build._run([sys.executable, "-c", "print('1.22.2')"])
        popen.assert_not_called()
        self.assertIn("1.22.2", output)

    def test_it_stops_a_binary_that_does_not_answer(self):
        with mock.patch.object(retroarch_build, "PROBE_TIMEOUT", 0.2):
            with self.assertRaises(subprocess.TimeoutExpired):
                retroarch_build._run([sys.executable, "-c", "import time; time.sleep(30)"])

    def test_a_file_that_is_not_a_program_raises_oserror(self):
        with TemporaryDirectory() as folder:
            fake = Path(folder) / "retroarch"
            fake.write_text("not a program", encoding="utf-8")
            with self.assertRaises(OSError):
                retroarch_build._run([str(fake), "--version"])


if __name__ == "__main__":
    unittest.main()


class ScreenLayoutHotkeyTests(unittest.TestCase):
    """Issue 1574: the ``screen_layout_next`` hotkey came with our third build."""

    def test_only_our_builds_from_the_third_have_it(self):
        self.assertTrue(retroarch_build.has_screen_layout_hotkey("1.22.2-openemux.3"))
        self.assertTrue(retroarch_build.has_screen_layout_hotkey("1.22.2-openemux.12"))
        self.assertFalse(retroarch_build.has_screen_layout_hotkey("1.22.2-openemux.2"))
        # A fork rebased on a newer RetroArch starts its count again.
        self.assertTrue(retroarch_build.has_screen_layout_hotkey("1.23.0-openemux.1"))
        self.assertFalse(retroarch_build.has_screen_layout_hotkey("1.21.0-openemux.9"))
        self.assertFalse(retroarch_build.has_screen_layout_hotkey("1.22.2"))
        self.assertFalse(retroarch_build.has_screen_layout_hotkey(None))
