"""tests/run_shard.py and tests/fast_io.py: one shard of the test run (issue 1094)."""

import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from openemux.core import atomic_write
from tests import fast_io, run_shard


class _Cases:
    """Cases for the shard to run, out of discover's reach (it only collects
    module-level classes): one of them fails on purpose."""

    class Passing(unittest.TestCase):
        def test_one(self):
            pass

        def test_two(self):
            pass

    class Mixed(unittest.TestCase):
        def test_fails(self):
            self.fail("on purpose")

        @unittest.skip("on purpose")
        def test_skipped(self):
            pass  # pragma: no cover - skipped



def _suite(*cases):
    loader = unittest.TestLoader()
    return unittest.TestSuite(loader.loadTestsFromTestCase(case) for case in cases)


class FakeLoader:
    """Loads the private cases above by a fake module name."""

    def __init__(self):
        self.asked = []

    def loadTestsFromName(self, name):
        self.asked.append(name)
        if name == "tests.test_broken":
            return unittest.defaultTestLoader.loadTestsFromName("tests.test_does_not_exist")
        return _suite(_Cases.Mixed if "mixed" in name else _Cases.Passing)


class FastIoTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, atomic_write, "_fsync", atomic_write._fsync)
        self.addCleanup(setattr, fast_io, "_real_fsync", fast_io._real_fsync)

    def test_nothing_changes_unless_the_runner_asked(self):
        before = atomic_write._fsync
        self.assertFalse(fast_io.install({}))
        self.assertFalse(fast_io.install({fast_io.NO_FSYNC: "0"}))
        self.assertIs(atomic_write._fsync, before)

    def test_the_switch_makes_the_fsync_a_no_op(self):
        with mock.patch.object(atomic_write.os, "fsync") as fsync:
            self.assertTrue(fast_io.install({fast_io.NO_FSYNC: "1"}))
            with tempfile.TemporaryDirectory() as tmp:
                atomic_write.atomic_write_text(Path(tmp) / "a.yaml", "a: 1\n")
                # The write itself is still real.
                self.assertEqual((Path(tmp) / "a.yaml").read_text(encoding="utf-8"), "a: 1\n")
        fsync.assert_not_called()

    def test_installing_twice_keeps_the_real_one(self):
        fast_io._real_fsync = None
        real = atomic_write._fsync
        fast_io.install({fast_io.NO_FSYNC: "1"})
        fast_io.install({fast_io.NO_FSYNC: "1"})
        self.assertIs(fast_io._real_fsync, real)

    def test_durable_puts_the_real_one_back(self):
        fast_io.install({fast_io.NO_FSYNC: "1"})
        patcher = fast_io.durable()
        patcher.start()
        self.addCleanup(patcher.stop)
        with mock.patch.object(atomic_write.os, "fsync") as fsync:
            atomic_write._fsync(3)
        fsync.assert_called_once_with(3)

    def test_durable_without_the_switch_is_the_real_one(self):
        fast_io._real_fsync = None
        real = atomic_write._fsync
        with fast_io.durable():
            self.assertIs(atomic_write._fsync, real)


class ModuleOfTests(unittest.TestCase):
    def test_a_test_belongs_to_its_class_module(self):
        self.assertEqual(run_shard.module_of(_Cases.Passing("test_one")), __name__)

    def test_a_name_that_failed_to_load_goes_by_the_part_that_failed(self):
        failed = next(iter(unittest.defaultTestLoader.loadTestsFromName("tests.test_nope_x")))
        self.assertEqual(run_shard.module_of(failed), "test_nope_x")


class TimingResultTests(unittest.TestCase):
    def test_each_module_is_clocked_from_its_first_test_to_the_next(self):
        ticks = iter([0.0, 1.0, 5.0, 5.0, 9.0])
        result = run_shard.TimingResult(io.StringIO(), True, 0)
        result.clock = lambda: next(ticks)
        first, second = _Cases.Passing("test_one"), _Cases.Passing("test_two")
        with mock.patch.object(run_shard, "module_of", side_effect=["a", "a", "b"]):
            result.startTest(first)      # closes nothing (0.0), opens a at 1.0
            result.stopTest(first)
            result.startTest(second)     # same module: the clock keeps running
            result.stopTest(second)
            result.startTest(first)      # closes a at 5.0, opens b at 5.0
            result.stopTest(first)
        result.stopTestRun()             # closes b at 9.0
        self.assertEqual(result.durations, {"a": 4.0, "b": 4.0})


class LoadTests(unittest.TestCase):
    def test_import_time_counts_for_the_module(self):
        ticks = iter([0.0, 2.0, 2.0, 2.5, 3.0, 4.0])
        suite, times = run_shard.load(FakeLoader(), ["tests.test_a", "tests.test_a.Case", "tests.test_b"],
                                      clock=lambda: next(ticks))
        self.assertEqual(suite.countTestCases(), 6)
        self.assertEqual(times, {"tests.test_a": 2.5, "tests.test_b": 1.0})


class WatchdogTests(unittest.TestCase):
    def test_a_shard_past_its_time_dumps_its_stacks_and_exits(self):
        dump = mock.Mock()
        stream = io.StringIO()
        self.assertTrue(run_shard.arm_watchdog({run_shard.WATCHDOG: "1770"}, stream, dump))
        dump.assert_called_once_with(1770.0, exit=True, file=stream)

    def test_no_watchdog_unless_the_runner_set_one(self):
        dump = mock.Mock()
        for env in ({}, {run_shard.WATCHDOG: "soon"}, {run_shard.WATCHDOG: "0"}):
            self.assertFalse(run_shard.arm_watchdog(env, io.StringIO(), dump))
        dump.assert_not_called()

    def test_the_default_stream_is_stderr(self):
        dump = mock.Mock()
        run_shard.arm_watchdog({run_shard.WATCHDOG: "5"}, dump_later=dump)
        self.assertIs(dump.call_args.kwargs["file"], run_shard.sys.stderr)


class ModuleSkippedTests(unittest.TestCase):
    def test_a_module_that_skips_itself_is_one_skipped_test(self):
        class Skipping:
            def loadTestsFromName(self, name):
                raise unittest.SkipTest("Linux only")

        suite, times = run_shard.load(Skipping(), ["tests.test_linux_only"])
        # Before the run: a suite lets go of its tests as it runs them.
        self.assertEqual(run_shard.module_of(next(iter(suite))), "tests.test_linux_only")
        result = unittest.TestResult()
        suite.run(result)
        self.assertEqual((result.testsRun, len(result.skipped)), (1, 1))
        self.assertEqual(result.skipped[0][1], "Linux only")
        self.assertIn("tests.test_linux_only", times)


class ClassesTests(unittest.TestCase):
    def test_each_class_with_its_test_count(self):
        counts = run_shard.classes_of(_suite(_Cases.Passing, _Cases.Mixed))
        self.assertEqual(counts, {f"{__name__}._Cases.Passing": 2, f"{__name__}._Cases.Mixed": 2})

    def test_a_module_that_failed_to_load_lists_nothing(self):
        suite = unittest.defaultTestLoader.loadTestsFromName("tests.test_nope_x")
        self.assertEqual(run_shard.classes_of(suite), {})


class MainTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, atomic_write, "_fsync", atomic_write._fsync)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.report = Path(self.tmp.name) / "report.json"

    def main(self, argv, env=None):
        self.stream = io.StringIO()
        self.out = io.StringIO()
        env = {run_shard.REPORT: str(self.report)} if env is None else env
        return run_shard.main(argv, env=env, stream=self.stream, loader=FakeLoader(), out=self.out)

    def test_a_passing_shard_reports_its_counts_and_times(self):
        self.assertEqual(self.main(["tests.test_a"]), 0)
        report = json.loads(self.report.read_text(encoding="utf-8"))
        self.assertEqual((report["run"], report["failures"], report["ok"]), (2, 0, True))
        self.assertIn(__name__, report["durations"])
        self.assertIn("tests.test_a", report["durations"])
        self.assertIn("Ran 2 tests", self.stream.getvalue())

    def test_a_failing_shard_says_so_and_exits_1(self):
        self.assertEqual(self.main(["-v", "tests.test_mixed"]), 1)
        report = json.loads(self.report.read_text(encoding="utf-8"))
        self.assertEqual((report["failures"], report["skipped"], report["ok"]), (1, 1, False))
        self.assertIn("test_fails", self.stream.getvalue())

    def test_no_report_unless_asked(self):
        self.assertEqual(self.main(["tests.test_a"], env={}), 0)
        self.assertFalse(self.report.exists())

    def test_the_switch_and_the_watchdog_are_set_before_the_tests_load(self):
        env = {fast_io.NO_FSYNC: "1", run_shard.WATCHDOG: "60"}
        with mock.patch.object(fast_io, "install") as install, \
                mock.patch.object(run_shard, "arm_watchdog") as arm:
            self.main(["tests.test_a"], env=env)
        install.assert_called_once_with(env)
        arm.assert_called_once_with(env)

    def test_list_runs_nothing_and_prints_the_classes(self):
        self.assertEqual(self.main(["--list", "tests.test_a", "tests.test_broken"]), 0)
        listed = json.loads(self.out.getvalue())
        self.assertEqual(listed, {"tests.test_a": {f"{__name__}._Cases.Passing": 2},
                                  "tests.test_broken": {}})
        self.assertEqual(self.stream.getvalue(), "")

    def test_no_names_is_a_usage_error(self):
        self.assertEqual(self.main([]), 2)
        self.assertIn("usage:", self.stream.getvalue())

    def test_defaults_come_from_the_process(self):
        with mock.patch.object(run_shard.sys, "argv", ["run_shard", "--list", "tests.test_x"]), \
                mock.patch.object(run_shard.sys, "stdout", io.StringIO()) as out, \
                mock.patch.object(unittest.defaultTestLoader, "loadTestsFromName",
                                  return_value=unittest.TestSuite()):
            self.assertEqual(run_shard.main(), 0)
        self.assertEqual(json.loads(out.getvalue()), {"tests.test_x": {}})

    def test_the_slowest_tests_where_unittest_can_say(self):
        with mock.patch.object(run_shard.unittest, "TextTestRunner") as runner:
            runner.return_value.run.return_value = mock.Mock(
                durations={}, wasSuccessful=lambda: True)
            with mock.patch.object(run_shard.sys, "version_info", (3, 12)):
                self.main(["--durations", "25", "tests.test_a"], env={})
            self.assertEqual(runner.call_args.kwargs["durations"], 25)
            with mock.patch.object(run_shard.sys, "version_info", (3, 11)):
                self.main(["--durations", "25", "tests.test_a"], env={})
            self.assertNotIn("durations", runner.call_args.kwargs)

    def test_warnings_follow_the_command_line(self):
        with mock.patch.object(run_shard.unittest, "TextTestRunner") as runner, \
                mock.patch.object(run_shard.sys, "warnoptions", ["ignore"]):
            runner.return_value.run.return_value = mock.Mock(
                durations={}, wasSuccessful=lambda: True)
            self.main(["tests.test_a"], env={})
        self.assertIsNone(runner.call_args.kwargs["warnings"])


class RealProcessTests(unittest.TestCase):
    def test_python_m_tests_run_shard_runs_a_module(self):
        import subprocess
        import sys

        repo = Path(__file__).resolve().parents[1]
        env = dict(os.environ, PYTHONPATH="src")
        done = subprocess.run(
            [sys.executable, "-m", "tests.run_shard", "--list", "tests.test_run_shard"],
            cwd=repo, env=env, capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        listed = json.loads(done.stdout.splitlines()[-1])
        self.assertIn("tests.test_run_shard.MainTests", listed["tests.test_run_shard"])


if __name__ == "__main__":
    unittest.main()
