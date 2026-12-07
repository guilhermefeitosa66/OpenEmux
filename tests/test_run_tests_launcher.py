"""scripts/run_tests.py: the sharded test run that stays off the developer's screen.

Issue #528 put the run on a private display; issue 1094 split it into shards,
each with an X server, a session bus and a temp dir of its own.
"""

import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.platform_marks import posix_only

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = REPO_ROOT / "scripts" / "run_tests.py"


def load_launcher():
    """scripts/run_tests.py, which is not importable as a package."""
    spec = importlib.util.spec_from_file_location("run_tests", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


launcher = load_launcher()
DESKTOP = {"WAYLAND_DISPLAY": "wayland-0", "XDG_SESSION_TYPE": "wayland",
           "PYTHONPATH": "src"}


def found(name):
    return f"/usr/bin/{name}"


def not_found(name):
    return None


def make_repo(root, tests=None):
    """A fake checkout with ``tests/<name>.py`` files holding ``tests[name]``."""
    (root / "tests").mkdir(parents=True)
    for name, source in (tests or {}).items():
        (root / "tests" / f"{name}.py").write_text(source, encoding="utf-8")
    return root


class NamesTests(unittest.TestCase):
    def test_every_test_module_in_name_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = make_repo(Path(tmp), {"test_b": "", "test_a": "", "helper": ""})
            self.assertEqual(launcher.all_modules(repo), ["tests.test_a", "tests.test_b"])

    def test_the_real_suite_is_found(self):
        self.assertIn("tests.test_run_tests_launcher", launcher.all_modules())

    def test_files_and_dotted_names_are_both_accepted(self):
        self.assertEqual(launcher.normalize("tests/test_grid.py"), "tests.test_grid")
        self.assertEqual(launcher.normalize("tests\\test_grid.py"), "tests.test_grid")
        self.assertEqual(launcher.normalize("tests.test_grid.GridTests.test_x"),
                         "tests.test_grid.GridTests.test_x")

    def test_a_name_belongs_to_its_module(self):
        self.assertEqual(launcher.module_key("tests.test_grid.GridTests.test_x"), "tests.test_grid")
        self.assertEqual(launcher.module_key("tests.test_grid"), "tests.test_grid")


class AffectedTests(unittest.TestCase):
    SOURCES = {
        "test_config": "from openemux.core.config import ConfigManager\n",
        "test_grid": "from openemux.ui import (\n    grid,  # the widget\n    window,\n)\n",
        "test_patch": "mock.patch('openemux.core.scanner.RomScanner')\n",
        "test_window": "from tests.window_harness import WindowCase\n",
        "test_other": "from openemux.core import configuration\nimport openemux.core.config_x\n",
        "test_comment": "from openemux.ui import window  # grid is elsewhere\n",
    }

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = make_repo(Path(self.tmp.name), self.SOURCES)

    def affected(self, *files):
        return launcher.affected_modules(list(files), self.repo)

    def test_a_changed_test_module_runs_itself(self):
        self.assertEqual(self.affected("tests/test_other.py"), ["tests.test_other"])

    def test_a_changed_app_module_runs_what_imports_it_by_full_name(self):
        self.assertEqual(self.affected("src/openemux/core/config.py"), ["tests.test_config"])

    def test_a_patch_target_counts_as_an_import(self):
        self.assertEqual(self.affected("src/openemux/core/scanner.py"), ["tests.test_patch"])

    def test_an_import_from_the_package_counts_even_across_lines(self):
        self.assertEqual(self.affected("src/openemux/ui/grid.py"), ["tests.test_grid"])

    def test_a_name_in_a_comment_does_not_count(self):
        self.assertNotIn("tests.test_comment", self.affected("src/openemux/ui/grid.py"))
        self.assertIn("tests.test_comment", self.affected("src/openemux/ui/window.py"))

    def test_a_file_outside_the_package_runs_the_tests_that_name_it(self):
        repo = make_repo(Path(self.tmp.name) / "other", {
            "test_runner": 'load(REPO / "scripts" / "run_tests.py")\n',
            "test_flow": "WORKFLOW = '.github/workflows/tests.yml'\n",
            "test_none": "from openemux.core import config\n",
        })
        affected = launcher.affected_modules
        self.assertEqual(affected(["scripts/run_tests.py"], repo), ["tests.test_runner"])
        self.assertEqual(affected([".github/workflows/tests.yml"], repo), ["tests.test_flow"])
        self.assertEqual(affected(["README.md"], repo), [])

    def test_a_changed_helper_runs_its_users(self):
        self.assertEqual(self.affected("tests/window_harness.py"), ["tests.test_window"])

    def test_a_package_init_is_the_package(self):
        self.assertEqual(launcher.dotted_name("src/openemux/core/__init__.py"), "openemux.core")

    def test_files_that_are_not_python_modules_reach_nothing(self):
        self.assertEqual(self.affected("README.md", "scripts/run_tests.py", "Makefile"), [])
        self.assertIsNone(launcher.dotted_name("scripts/run_tests.py"))

    def test_a_top_level_name_has_no_package_form(self):
        self.assertFalse(launcher.imports("import os\n", "openemux"))
        self.assertTrue(launcher.imports("import openemux\n", "openemux"))

    def test_changed_files_combine_commits_the_worktree_and_new_files(self):
        calls = []

        def run(command, **kwargs):
            calls.append(command)
            out = ["a.py\nb.py\n", "b.py\n\n", "c.py\n"][len(calls) - 1]
            return SimpleNamespace(returncode=0, stdout=out, stderr="")

        self.assertEqual(launcher.changed_files("origin/develop", self.repo, run),
                         ["a.py", "b.py", "c.py"])
        self.assertEqual(calls[0], ["git", "diff", "--name-only", "origin/develop...HEAD"])
        self.assertEqual(calls[1], ["git", "diff", "--name-only", "HEAD"])

    def test_a_git_failure_says_what_failed(self):
        def run(command, **kwargs):
            return SimpleNamespace(returncode=128, stdout="", stderr="bad revision\n")

        with self.assertRaisesRegex(RuntimeError, "bad revision"):
            launcher.changed_files("nope", self.repo, run)

    def test_no_git_at_all_says_where_to_run_it(self):
        def run(command, **kwargs):
            raise FileNotFoundError("git")

        with self.assertRaisesRegex(RuntimeError, "make test-affected"):
            launcher.changed_files("origin/develop", self.repo, run)


class SplitTests(unittest.TestCase):
    def test_longest_first_onto_the_lightest_shard(self):
        weights = {"tests.test_a": 10, "tests.test_b": 6, "tests.test_c": 5, "tests.test_d": 1}
        shards = launcher.split(weights, 2)
        self.assertEqual(shards, [["tests.test_a", "tests.test_d"], ["tests.test_b", "tests.test_c"]])

    def test_an_untimed_module_weighs_the_median(self):
        durations = {"tests.test_a": 10, "tests.test_b": 2, "tests.test_c": 4}
        weights = launcher.weigh(["tests.test_a", "tests.test_new"], durations)
        self.assertEqual(weights, {"tests.test_a": 10, "tests.test_new": 4})

    def test_nothing_timed_weighs_the_same(self):
        self.assertEqual(launcher.weigh(["tests.test_a"], {}), {"tests.test_a": 1.0})
        shards = launcher.split(launcher.weigh(["tests.test_a", "tests.test_b", "tests.test_c"], {}), 3)
        self.assertEqual(sorted(map(len, shards)), [1, 1, 1])

    def test_the_uinput_modules_share_a_shard_classes_and_all(self):
        weights = {"tests.test_a": 9, "tests.test_pad.One": 4, "tests.test_pad.Two": 4,
                   "tests.test_stick": 4, "tests.test_b": 8}
        shards = launcher.split(weights, 4, together={"tests.test_pad", "tests.test_stick"})
        self.assertIn(["tests.test_pad.One", "tests.test_pad.Two", "tests.test_stick"], shards)
        self.assertEqual(len(shards), 3)
        self.assertEqual(launcher.TOGETHER,
                         {"tests.test_ui_gamepad_device", "tests.test_gamepad_sdl_device"})

    def test_never_more_shards_than_names(self):
        self.assertEqual(launcher.split({"tests.test_a": 1}, 8), [["tests.test_a"]])

    def test_a_dotted_test_weighs_as_its_module(self):
        weights = launcher.weigh(["tests.test_a.Case.test_x"], {"tests.test_a": 9})
        self.assertEqual(weights, {"tests.test_a.Case.test_x": 9})

    def test_durations_are_read_and_bad_files_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "durations.json"
            self.assertEqual(launcher.load_durations(path), {})
            path.write_text('{"tests.test_a": 2}', encoding="utf-8")
            self.assertEqual(launcher.load_durations(path), {"tests.test_a": 2.0})
            path.write_text("[1, 2]", encoding="utf-8")
            self.assertEqual(launcher.load_durations(path), {})
            path.write_text("{oops", encoding="utf-8")
            self.assertEqual(launcher.load_durations(path), {})

    def test_the_committed_durations_name_real_modules(self):
        durations = launcher.load_durations()
        self.assertTrue(durations, "tests/durations.json is missing or empty")
        self.assertLessEqual(set(durations), set(launcher.all_modules()) | {"tests.run_shard"})


class SpreadTests(unittest.TestCase):
    CLASSES = {"tests.test_big": {"tests.test_big.ATests": 30, "tests.test_big.BTests": 10}}

    def spread(self, weights, jobs, listed=None):
        self.asked = []

        def lister(modules):
            self.asked.append(modules)
            return self.CLASSES if listed is None else listed

        return launcher.spread(weights, jobs, lister)

    def test_a_heavy_module_becomes_its_classes(self):
        weights = self.spread({"tests.test_big": 40.0, "tests.test_small": 1.0}, 4)
        self.assertEqual(weights, {"tests.test_small": 1.0, "tests.test_big.ATests": 30.0,
                                   "tests.test_big.BTests": 10.0})
        self.assertEqual(self.asked, [["tests.test_big"]])

    def test_heavy_means_more_than_a_shard_share_too(self):
        # 10 s is under SPREAD_SECONDS, but more than a quarter of 12 s.
        weights = self.spread({"tests.test_big": 10.0, "tests.test_small": 2.0}, 4)
        self.assertIn("tests.test_big.ATests", weights)

    def test_one_shard_or_nothing_heavy_asks_nothing(self):
        weights = {"tests.test_big": 40.0}
        self.assertEqual(self.spread(weights, 1), weights)
        light = {"tests.test_a": 1.0, "tests.test_b": 1.0}
        self.assertEqual(self.spread(light, 2), light)
        self.assertEqual(self.asked, [])

    def test_a_single_test_class_name_is_never_split_again(self):
        weights = {"tests.test_big.ATests": 40.0, "tests.test_small": 1.0}
        self.assertEqual(self.spread(weights, 2), weights)

    def test_modules_it_cannot_split_stay_whole(self):
        weights = {"tests.test_big": 40.0, "tests.test_small": 1.0}
        self.assertEqual(self.spread(weights, 2, listed={}), weights)
        one = {"tests.test_big": {"tests.test_big.ATests": 3}}
        self.assertEqual(self.spread(weights, 2, listed=one), weights)
        borrowed = {"tests.test_big": {"tests.test_big.ATests": 3, "tests.test_other.BTests": 2}}
        self.assertEqual(self.spread(weights, 2, listed=borrowed), weights)

class JobsTests(unittest.TestCase):
    def test_one_per_cpu_when_memory_allows(self):
        self.assertEqual(launcher.default_jobs(4, (16.0, 14.0), 300), 4)

    def test_memory_caps_it_above_the_floor(self):
        # 20 GB free, 6 GB floor: 14 GB is five shards of 2.5 GB.
        self.assertEqual(launcher.default_jobs(22, (62.0, 20.0), 300), 5)

    def test_a_small_machine_keeps_a_quarter(self):
        # 8 GB total: the floor is 2 GB, so 5 GB free leaves one shard.
        self.assertEqual(launcher.default_jobs(8, (8.0, 5.0), 300), 1)

    def test_never_zero_even_out_of_memory(self):
        self.assertEqual(launcher.default_jobs(8, (62.0, 3.0), 300), 1)
        self.assertEqual(launcher.default_jobs(0, None, 300), 1)

    def test_never_more_than_the_modules(self):
        self.assertEqual(launcher.default_jobs(22, None, 3), 3)

    def test_cpu_count_is_this_process_share(self):
        self.assertGreaterEqual(launcher.cpu_count(), 1)

    def test_meminfo_reads_total_and_available(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "meminfo"
            path.write_text("MemTotal: 16777216 kB\nMemFree: 1 kB\nMemAvailable: 8388608 kB\n"
                            "HugePages_Total:\n", encoding="ascii")
            self.assertEqual(launcher.meminfo(path), (16.0, 8.0))
            path.write_text("MemTotal: 16777216 kB\n", encoding="ascii")
            self.assertIsNone(launcher.meminfo(path))
            path.write_text("MemTotal: lots kB\n", encoding="ascii")
            self.assertIsNone(launcher.meminfo(path))
            self.assertIsNone(launcher.meminfo(Path(tmp) / "missing"))


class DisplayTests(unittest.TestCase):
    SERVER = ("Xvfb", "/usr/bin/Xvfb")

    def test_other_platforms_run_as_they_are(self):
        self.assertEqual(launcher.decide_display("auto", DESKTOP, "win32", self.SERVER), "direct")
        self.assertEqual(launcher.decide_display("auto", DESKTOP, "darwin", None), "direct")

    def test_linux_gets_a_server_per_shard(self):
        self.assertEqual(launcher.decide_display("auto", DESKTOP, "linux", self.SERVER), "own")

    def test_the_devbox_too_when_it_has_a_server(self):
        env = dict(DESKTOP, OPENEMUX_TESTS_PRIVATE_DISPLAY="1")
        self.assertEqual(launcher.decide_display("auto", env, "linux", self.SERVER), "own")
        self.assertEqual(launcher.decide_display("auto", env, "linux", None), "inherit")

    def test_the_opt_in_and_inherit_keep_the_current_display(self):
        env = dict(DESKTOP, OPENEMUX_TESTS_ON_DESKTOP="1")
        self.assertEqual(launcher.decide_display("auto", env, "linux", self.SERVER), "inherit")
        self.assertEqual(launcher.decide_display("inherit", DESKTOP, "linux", self.SERVER),
                         "inherit")

    def test_an_opt_in_other_than_1_is_not_an_opt_in(self):
        env = dict(DESKTOP, OPENEMUX_TESTS_ON_DESKTOP="0")
        self.assertEqual(launcher.decide_display("auto", env, "linux", self.SERVER), "own")

    def test_linux_without_a_server_is_missing(self):
        self.assertEqual(launcher.decide_display("auto", DESKTOP, "linux", None), "missing")

    def test_xvfb_first_then_xvnc(self):
        self.assertEqual(launcher.find_x_server(found), ("Xvfb", "/usr/bin/Xvfb"))

        def only_vnc(name):
            return found(name) if name == "Xvnc" else None

        self.assertEqual(launcher.find_x_server(only_vnc), ("Xvnc", "/usr/bin/Xvnc"))
        self.assertIsNone(launcher.find_x_server(not_found))

    def test_the_server_reports_its_display_and_listens_on_no_port(self):
        xvfb = launcher.x_server_command("Xvfb", "/usr/bin/Xvfb", 7, "/run")
        self.assertEqual(xvfb[:3], ["/usr/bin/Xvfb", "-displayfd", "7"])
        self.assertIn("tcp", xvfb)
        self.assertIn("1280x1024x24", xvfb)
        xvnc = launcher.x_server_command("Xvnc", "/usr/bin/Xvnc", 7, Path("/run") / "vnc-3")
        self.assertEqual(xvnc[xvnc.index("-rfbport") + 1], "-1")
        self.assertEqual(xvnc[xvnc.index("-rfbunixpath") + 1], str(Path("/run") / "vnc-3"))

    def test_each_server_has_a_socket_of_its_own(self):
        # Not named after the pipe's fd, which the next server gets back.
        first = launcher.XServer("Xvnc", "Xvnc", "/run")
        second = launcher.XServer("Xvnc", "Xvnc", "/run")
        self.assertNotEqual(first.socket_path, second.socket_path)
        self.assertEqual(first.socket_path.parent, Path("/run"))


class HeadlessEnvTests(unittest.TestCase):
    def test_every_route_to_the_session_is_closed(self):
        env = launcher.headless_env(DESKTOP)
        self.assertNotIn("WAYLAND_DISPLAY", env)
        self.assertEqual(env["GDK_BACKEND"], "x11")
        self.assertEqual(env["OPENEMUX_TESTS_PRIVATE_DISPLAY"], "1")
        self.assertEqual(env["GDK_DEBUG"], "no-portals")
        self.assertEqual(env["GTK_USE_PORTAL"], "0")
        self.assertEqual(env["PYTHONPATH"], "src")

    def test_the_caller_environment_is_not_touched(self):
        original = dict(DESKTOP)
        launcher.headless_env(original)
        self.assertEqual(original, DESKTOP)

    def test_existing_gdk_debug_flags_are_kept(self):
        env = launcher.headless_env({"GDK_DEBUG": "events,,misc"})
        self.assertEqual(env["GDK_DEBUG"], "events,misc,no-portals")

    def test_no_portals_is_not_added_twice(self):
        env = launcher.headless_env({"GDK_DEBUG": "no-portals"})
        self.assertEqual(env["GDK_DEBUG"], "no-portals")

    def test_works_without_a_wayland_display(self):
        self.assertNotIn("WAYLAND_DISPLAY", launcher.headless_env({}))


class ShardEnvTests(unittest.TestCase):
    def test_a_private_server_gets_the_headless_closures(self):
        env = launcher.shard_env(DESKTOP, "own", ":5", "/dev/shm/x/tmp", report="/r.json")
        self.assertEqual(env["DISPLAY"], ":5")
        self.assertNotIn("WAYLAND_DISPLAY", env)
        self.assertEqual(env["TMPDIR"], "/dev/shm/x/tmp")
        self.assertEqual(env["OPENEMUX_TESTS_NO_FSYNC"], "1")
        self.assertEqual(env["GSK_RENDERER"], "cairo")
        self.assertEqual(env["OPENEMUX_TESTS_REPORT"], "/r.json")

    def test_the_watchdog_goes_off_before_the_timeout(self):
        self.assertEqual(launcher.shard_env({}, "direct", timeout=1800)["OPENEMUX_TESTS_WATCHDOG"],
                         "1770")
        self.assertEqual(launcher.shard_env({}, "direct", timeout=40)["OPENEMUX_TESTS_WATCHDOG"],
                         "20.0")
        self.assertNotIn("OPENEMUX_TESTS_WATCHDOG", launcher.shard_env({}, "direct"))

    def test_other_modes_keep_the_environment(self):
        env = launcher.shard_env(DESKTOP, "inherit")
        self.assertEqual(env["WAYLAND_DISPLAY"], "wayland-0")
        self.assertNotIn("DISPLAY", env)
        self.assertNotIn("TMPDIR", env)
        self.assertNotIn("OPENEMUX_TESTS_REPORT", env)

    def test_src_is_on_the_path_once(self):
        self.assertEqual(launcher.shard_env({}, "direct")["PYTHONPATH"], "src")
        env = launcher.shard_env({"PYTHONPATH": f"src{os.pathsep}/extra"}, "direct")
        self.assertEqual(env["PYTHONPATH"], f"src{os.pathsep}/extra")

    def test_no_fast_io_changes_nothing_about_durability_or_drawing(self):
        env = launcher.shard_env({}, "direct", fast_io=False)
        self.assertNotIn("OPENEMUX_TESTS_NO_FSYNC", env)
        self.assertNotIn("GSK_RENDERER", env)

    def test_the_callers_own_choices_win(self):
        env = launcher.shard_env({"OPENEMUX_TESTS_NO_FSYNC": "0", "GSK_RENDERER": "ngl"}, "direct")
        self.assertEqual(env["OPENEMUX_TESTS_NO_FSYNC"], "0")
        self.assertEqual(env["GSK_RENDERER"], "ngl")

    def test_the_default_renderer_leaves_gtk_to_choose(self):
        self.assertNotIn("GSK_RENDERER", launcher.shard_env({}, "direct", renderer="default"))


class ShardCommandTests(unittest.TestCase):
    def test_a_plain_shard(self):
        self.assertEqual(launcher.shard_command("py", ["tests.test_a"]),
                         ["py", "-m", "tests.run_shard", "tests.test_a"])

    def test_the_slowest_tests_table(self):
        self.assertEqual(launcher.shard_command("py", ["tests.test_a"], durations=25),
                         ["py", "-m", "tests.run_shard", "--durations", "25", "tests.test_a"])

    def test_coverage_verbose_and_a_bus(self):
        self.assertEqual(
            launcher.shard_command("py", ["tests.test_a"], coverage=True, verbose=True,
                                   dbus="/usr/bin/dbus-run-session"),
            ["/usr/bin/dbus-run-session", "--", "py", "-m", "coverage", "run", "--parallel-mode",
             "-m", "tests.run_shard", "-v", "tests.test_a"],
        )


class TmpfsTests(unittest.TestCase):
    def stats(self, free_gb):
        return lambda root: SimpleNamespace(f_bavail=int(free_gb * 1024), f_frsize=1024 ** 2)

    def test_dev_shm_when_there_is_room(self):
        self.assertEqual(launcher.tmpfs_dir("linux", statvfs=self.stats(8),
                                            writable=lambda *a: True), "/dev/shm")

    def test_the_disk_when_tmpfs_is_small_missing_or_read_only(self):
        self.assertIsNone(launcher.tmpfs_dir("linux", statvfs=self.stats(1),
                                             writable=lambda *a: True))
        self.assertIsNone(launcher.tmpfs_dir("linux", statvfs=self.stats(8),
                                             writable=lambda *a: False))

        def missing(root):
            raise FileNotFoundError(root)

        self.assertIsNone(launcher.tmpfs_dir("linux", statvfs=missing))
        self.assertIsNone(launcher.tmpfs_dir("linux", statvfs=None))
        self.assertIsNone(launcher.tmpfs_dir("win32", statvfs=self.stats(8)))


class FakeServerProcess:
    def __init__(self, ends=None, stuck=False):
        self.ended = ends
        self.stuck = stuck
        self.terminated = self.killed = False

    def poll(self):
        return self.ended

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.killed = True

    def wait(self, timeout=None):
        if timeout is not None and self.stuck:
            raise subprocess.TimeoutExpired("X", timeout)
        return 0


@posix_only("the private X server reads its display off a pipe with select()")
class XServerTests(unittest.TestCase):
    def start(self, answer, readable=True, timeout=5):
        def popen(command, pass_fds, **kwargs):
            self.command = command
            if answer:
                os.write(pass_fds[0], answer)
            return FakeServerProcess()

        server = launcher.XServer("Xvfb", "/usr/bin/Xvfb", "/run", popen=popen,
                                  clock=iter([0.0, 0.0, 1.0, 1.0, 2.0, 99.0]).__next__,
                                  wait_readable=lambda fd, t: readable)
        return server, server.start(timeout=timeout)

    def test_the_display_the_server_took(self):
        server, display = self.start(b"42\n")
        self.assertEqual(display, ":42")
        self.assertEqual(server.display, ":42")
        self.assertEqual(self.command[1], "-displayfd")

    def test_a_server_that_says_nothing_is_stopped_and_reported(self):
        with self.assertRaisesRegex(RuntimeError, "did not start a display"):
            self.start(b"")

    def test_a_server_that_never_answers_times_out(self):
        with self.assertRaisesRegex(RuntimeError, "within 5 s"):
            self.start(b"", readable=False)

    def test_a_server_that_cannot_be_run_leaves_no_pipe_open(self):
        opened = []
        real_pipe = os.pipe

        def pipe():
            fds = real_pipe()
            opened.extend(fds)
            return fds

        server = launcher.XServer("Xvfb", "/nowhere/Xvfb", "/run",
                                  popen=mock.Mock(side_effect=FileNotFoundError("no Xvfb")))
        with mock.patch.object(launcher.os, "pipe", pipe), self.assertRaises(FileNotFoundError):
            server.start()
        for fd in opened:
            with self.assertRaises(OSError):
                os.fstat(fd)

    def test_a_deadline_already_gone_stops_waiting(self):
        server = launcher.XServer("Xvfb", "X", "/run", popen=lambda *a, **k: FakeServerProcess(),
                                  clock=iter([0.0, 10.0]).__next__,
                                  wait_readable=lambda fd, t: True)
        with self.assertRaises(RuntimeError):
            server.start(timeout=5)

    def test_the_real_wait_for_the_pipe(self):
        server = launcher.XServer("Xvfb", "X", "/run")
        read_fd, write_fd = os.pipe()
        try:
            self.assertFalse(server.wait_readable(read_fd, 0))
            os.write(write_fd, b"1\n")
            self.assertTrue(server.wait_readable(read_fd, 1))
        finally:
            os.close(read_fd)
            os.close(write_fd)

    def test_stop_terminates_then_kills_a_stuck_server(self):
        server = launcher.XServer("Xvfb", "X", "/run")
        server.stop()  # never started: nothing to do
        server.process = FakeServerProcess()
        server.stop()
        self.assertTrue(server.process.terminated)
        self.assertFalse(server.process.killed)
        stuck = server.process = FakeServerProcess(stuck=True)
        server.stop()
        self.assertTrue(stuck.killed)
        ended = server.process = FakeServerProcess(ends=0)
        server.stop()
        self.assertFalse(ended.terminated)


class ReapAndKillTests(unittest.TestCase):
    @posix_only("os.WNOHANG and os.wait4 are POSIX only")
    def test_reap_reports_the_exit_code_and_the_peak(self):
        process = SimpleNamespace(pid=7, returncode=None)
        usage = SimpleNamespace(ru_maxrss=2048 * 1024)
        self.assertIsNone(launcher.reap(process, wait4=lambda pid, opts: (0, 0, usage)))
        status = 3 << 8  # exited with 3
        self.assertEqual(launcher.reap(process, wait4=lambda pid, opts: (7, status, usage)),
                         (3, 2048.0))
        self.assertEqual(process.returncode, 3)

    def test_reap_without_wait4_polls(self):
        self.assertEqual(launcher.reap(SimpleNamespace(poll=lambda: 1), wait4=None), (1, None))
        self.assertIsNone(launcher.reap(SimpleNamespace(poll=lambda: None), wait4=None))

    @posix_only("process groups and SIGKILL are POSIX only")
    def test_kill_takes_the_whole_group(self):
        killpg = mock.Mock()
        launcher.kill(SimpleNamespace(pid=9), killpg=killpg)
        self.assertEqual(killpg.call_args.args[0], 9)

    def test_kill_without_groups(self):
        process = mock.Mock()
        launcher.kill(process, killpg=None)
        process.kill.assert_called_once_with()
        gone = mock.Mock(**{"kill.side_effect": ProcessLookupError})
        launcher.kill(gone, killpg=None)  # already gone: nothing to do

    @posix_only("process groups and SIGKILL are POSIX only")
    def test_kill_a_group_already_gone(self):
        launcher.kill(SimpleNamespace(pid=9), killpg=mock.Mock(side_effect=ProcessLookupError))

    @posix_only("os.wait4 is POSIX only")
    def test_a_real_process_is_reaped(self):
        process = subprocess.Popen([sys.executable, "-c", "raise SystemExit(4)"])
        done = None
        while done is None:
            done = launcher.reap(process)
        self.assertEqual(done[0], 4)
        self.assertGreater(done[1], 0)


class ShardReportTests(unittest.TestCase):
    def test_a_missing_or_broken_report_is_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            shard = launcher.Shard(1, ["tests.test_a"], tmp)
            self.assertIsNone(shard.report())
            shard.report_path.write_text("{", encoding="utf-8")
            self.assertIsNone(shard.report())


class ArgsTests(unittest.TestCase):
    def test_defaults(self):
        args = launcher.parse_args([])
        self.assertEqual((args.names, args.jobs, args.coverage, args.affected, args.display,
                          args.fast_io, args.renderer, args.timeout, args.update_durations,
                          args.durations),
                         ([], 0, False, None, "auto", True, "cairo", 1800, False, 0))

    def test_affected_defaults_to_develop(self):
        self.assertEqual(launcher.parse_args(["--affected"]).affected, "origin/develop")
        self.assertEqual(launcher.parse_args(["--affected", "main"]).affected, "main")

    def test_negative_jobs_are_refused(self):
        with mock.patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit):
            launcher.parse_args(["-j", "-1"])


class FakeShardProcess:
    def __init__(self, pid, code):
        self.pid = pid
        self.code = code

    def wait(self, timeout=None):
        if self.code == "stuck-forever":
            raise subprocess.TimeoutExpired("shard", timeout)
        return -9


class FakeRunner(launcher.Runner):
    """A run whose shards are faked: each writes the report its script says."""

    def __init__(self, repo, script=None, **kwargs):
        self.script = script or {}
        self.started, self.killed, self.servers, self.calls = [], [], [], []
        self.time = 0.0
        self.cpus, self.memory, self.shm, self.git_files, self.classes = 2, None, None, [], {}
        self.out_buffer, self.err_buffer = io.StringIO(), io.StringIO()
        kwargs.setdefault("env", dict(DESKTOP))
        kwargs.setdefault("platform", "linux")
        kwargs.setdefault("which", found)
        super().__init__(out=self.out_buffer, err=self.err_buffer, popen=self.popen,
                         call=self.call_, run=self.git, clock=self.clock, sleep=self.sleep_,
                         repo=repo, durations=repo / "tests" / "durations.json", **kwargs)

    def clock(self):
        return self.time

    def sleep_(self, seconds):
        self.time += seconds

    def call_(self, command, cwd=None):
        self.calls.append(command)
        return self.script.get("coverage-report", 0) if "report" in command else 0

    def git(self, command, **kwargs):
        return SimpleNamespace(returncode=0, stdout="\n".join(self.git_files), stderr="")

    def list_classes(self, python, modules):
        return self.classes

    def cpu_count(self):
        return self.cpus

    def meminfo(self):
        return self.memory

    def tmpfs(self):
        return self.shm

    def x_server(self, kind, path, socket_dir):
        server = mock.Mock()
        server.start.return_value = f":{len(self.servers) + 10}"
        self.servers.append(server)
        return server

    def popen(self, command, cwd=None, env=None, stdout=None, **kwargs):
        index = len(self.started) + 1
        self.started.append(SimpleNamespace(command=command, env=env, kwargs=kwargs))
        behaviour = self.script.get(index, {})
        stdout.write(f"output of shard {index}\n".encode())
        report = behaviour.get("report", {
            "run": 3, "failures": 0, "errors": 0, "skipped": 1, "ok": True,
            "durations": {launcher.module_key(name): 1.5
                          for name in command if name.startswith("tests.test_")},
        })
        if report is not None:
            Path(env["OPENEMUX_TESTS_REPORT"]).write_text(json.dumps(report), encoding="utf-8")
        return FakeShardProcess(index, behaviour.get("code", 0))

    def reap(self, process):
        if process.code in ("stuck", "stuck-forever"):
            return None
        return (process.code, 100.0 * process.pid)

    def kill(self, process):
        self.killed.append(process.pid)


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = make_repo(Path(self.tmp.name), {
            "test_a": "from openemux.core import config\n", "test_b": "", "test_c": "",
        })

    def run_main(self, argv=(), setup=None, **kwargs):
        runner = FakeRunner(self.repo, **kwargs)
        for key, value in (setup or {}).items():
            setattr(runner, key, value)
        code = runner.main(launcher.parse_args(list(argv)))
        return runner, code

    def test_the_whole_suite_in_shards_each_on_its_own_server(self):
        runner, code = self.run_main(["-j", "1"])
        self.assertEqual(code, 0)
        # One process at a time, but each module in a fresh one.
        self.assertEqual(len(runner.started), 3)
        self.assertEqual(len(runner.servers), 3)
        self.assertIn("3 shard(s), 1 at a time", runner.err_buffer.getvalue())
        first = runner.started[0]
        self.assertEqual(first.command[:3], ["/usr/bin/dbus-run-session", "--", sys.executable])
        self.assertEqual(first.env["DISPLAY"], ":10")
        self.assertNotIn("WAYLAND_DISPLAY", first.env)
        self.assertTrue(first.kwargs["start_new_session"])
        for server in runner.servers:
            server.stop.assert_called()
        out = runner.out_buffer.getvalue()
        self.assertIn("output of shard 1", out)
        self.assertIn("output of shard 2", out)
        self.assertIn("output of shard 3", out)
        self.assertIn("Ran 9 tests in 3 shard(s)", out)
        self.assertIn("peak 300 MB", out)
        self.assertIn("-- OK", out)
        self.assertIn("each on its own X server", runner.err_buffer.getvalue())
        self.assertEqual(first.env["OPENEMUX_TESTS_WATCHDOG"], "1770")

    def test_the_durations_table_reaches_every_shard(self):
        runner, _ = self.run_main(["--durations", "25"])
        for shard in runner.started:
            self.assertIn("--durations", shard.command)

    def test_named_modules_only(self):
        runner, _ = self.run_main(["tests/test_b.py"])
        self.assertEqual(len(runner.started), 1)
        self.assertEqual(runner.started[0].command[-1], "tests.test_b")

    def test_a_heavy_module_is_spread_by_class(self):
        (self.repo / "tests" / "durations.json").write_text(
            '{"tests.test_a": 100, "tests.test_b": 1, "tests.test_c": 1}', encoding="utf-8")
        classes = {"tests.test_a": {"tests.test_a.ATests": 5, "tests.test_a.BTests": 5}}
        runner, _ = self.run_main(["-j", "2"], setup={"classes": classes})
        commands = [shard.command for shard in runner.started]
        self.assertTrue(any("tests.test_a.ATests" in c for c in commands))
        self.assertTrue(any("tests.test_a.BTests" in c for c in commands))
        self.assertFalse(any("tests.test_a" in c for c in commands))

    def test_a_failing_shard_fails_the_run_and_says_which(self):
        report = {"run": 3, "failures": 1, "errors": 0, "skipped": 0, "ok": False}
        runner, code = self.run_main(script={2: {"code": 1, "report": report}})
        self.assertEqual(code, 1)
        self.assertIn("FAILED (shard 2)", runner.out_buffer.getvalue())

    def test_a_shard_that_left_no_report_failed(self):
        runner, code = self.run_main(script={1: {"report": None}})
        self.assertEqual(code, 1)
        self.assertIn("no report", runner.out_buffer.getvalue())

    def test_a_shard_over_its_time_is_killed(self):
        runner, code = self.run_main(["--timeout", "1"], script={1: {"code": "stuck"}})
        self.assertEqual(code, 1)
        self.assertEqual(runner.killed, [1])
        self.assertIn("killed after 1 s", runner.err_buffer.getvalue())
        self.assertIn("TIMED OUT", runner.out_buffer.getvalue())

    def test_a_killed_shard_that_will_not_die_is_left_behind(self):
        runner, code = self.run_main(["--timeout", "1"], script={1: {"code": "stuck-forever"}})
        self.assertEqual(code, 1)
        self.assertEqual(runner.killed, [1])

    def test_an_interrupted_run_kills_what_it_started(self):
        runner = FakeRunner(self.repo)

        def interrupted(process):
            raise KeyboardInterrupt

        runner.reap = interrupted
        with self.assertRaises(KeyboardInterrupt):
            runner.main(launcher.parse_args(["-j", "2"]))
        # Two were running; the third never started.
        self.assertEqual(runner.killed, [1, 2])
        self.assertEqual(len(runner.started), 2)
        for server in runner.servers:
            server.stop.assert_called()

    def test_coverage_is_erased_combined_and_reported(self):
        runner, code = self.run_main(["--coverage"])
        self.assertEqual(code, 0)
        self.assertEqual([c[3:] for c in runner.calls], [["erase"], ["combine", "-q"],
                          ["report", "--show-missing", "--skip-covered"]])
        self.assertIn("--parallel-mode", runner.started[0].command)

    def test_coverage_under_the_floor_fails_the_run(self):
        runner, code = self.run_main(["--coverage"], script={"coverage-report": 2})
        self.assertEqual(code, 1)
        self.assertIn("below the floor", runner.err_buffer.getvalue())

    def test_coverage_of_part_of_the_suite_is_reported_without_the_floor(self):
        runner, code = self.run_main(["--coverage", "tests.test_a"])
        self.assertEqual(code, 0)
        self.assertEqual(runner.calls[-1][3:],
                         ["report", "--show-missing", "--skip-covered", "--fail-under=0"])
        self.assertIn("the floor applies to the whole run", runner.err_buffer.getvalue())

    def test_a_shard_whose_server_will_not_start_fails_alone(self):
        def x_server(kind, path, socket_dir):
            server = mock.Mock()
            if not runner_servers:
                server.start.side_effect = RuntimeError("Xvfb did not start a display within 20 s")
            else:
                server.start.return_value = ":11"
            runner_servers.append(server)
            return server

        runner_servers = []
        runner, code = self.run_main(["-j", "1"], setup={"x_server": x_server})
        self.assertEqual(code, 1)
        self.assertEqual(len(runner.started), 2)  # the other two still ran
        runner_servers[0].stop.assert_called()
        err = runner.err_buffer.getvalue()
        self.assertIn("shard 1 could not start: Xvfb did not start a display", err)
        self.assertIn("FAILED (shard 1)", runner.out_buffer.getvalue())

    def test_memory_and_cpus_decide_how_many_run_at_once(self):
        runner, _ = self.run_main(setup={"cpus": 8, "memory": (62.0, 8.0)})
        self.assertIn("1 at a time", runner.err_buffer.getvalue())
        runner, _ = self.run_main(["-j", "3"], setup={"cpus": 1})
        self.assertIn("3 at a time", runner.err_buffer.getvalue())

    def test_only_jobs_shards_run_at_once(self):
        runner = FakeRunner(self.repo, script={1: {"code": "stuck"}})
        running = []

        def reap(process):
            running.append(len(runner.started))
            if process.code == "stuck" and runner.time < 1:
                return None
            return (0, 1.0)

        runner.reap = reap
        runner.main(launcher.parse_args(["-j", "2"]))
        # While shard 1 hung on, shard 3 waited for shard 2's slot.
        self.assertEqual(running[:2], [2, 2])
        self.assertEqual(len(runner.started), 3)

    def test_temporary_files_go_to_tmpfs(self):
        shm = Path(self.tmp.name) / "shm"
        shm.mkdir()
        runner, _ = self.run_main(setup={"shm": str(shm)})
        self.assertTrue(runner.started[0].env["TMPDIR"].startswith(str(shm)))
        self.assertEqual(list(shm.iterdir()), [], "the run's directory is removed")

    def test_no_fast_io_keeps_the_disk(self):
        shm = Path(self.tmp.name) / "shm"
        shm.mkdir()
        runner, _ = self.run_main(["--no-fast-io"], setup={"shm": str(shm)})
        self.assertNotIn("TMPDIR", runner.started[0].env)
        self.assertNotIn("OPENEMUX_TESTS_NO_FSYNC", runner.started[0].env)

    def test_without_a_server_it_says_what_to_install(self):
        runner, code = self.run_main(which=not_found)
        self.assertEqual(code, 0)
        self.assertEqual(runner.err_buffer.getvalue().count("Xvfb not found"), 1)
        self.assertEqual(runner.servers, [])
        self.assertEqual(runner.started[0].command[0], sys.executable)

    def test_windows_runs_plain_processes(self):
        runner, _ = self.run_main(platform="win32")
        self.assertEqual(runner.servers, [])
        self.assertNotIn("start_new_session", runner.started[0].kwargs)
        self.assertEqual(runner.started[0].env["WAYLAND_DISPLAY"], "wayland-0")

    def test_affected_runs_only_what_the_change_reaches(self):
        runner, code = self.run_main(["--affected"],
                                     setup={"git_files": ["src/openemux/core/config.py"]})
        self.assertEqual(code, 0)
        self.assertEqual(runner.started[0].command[-1], "tests.test_a")
        self.assertIn("Affected since origin/develop: 1 module(s)", runner.err_buffer.getvalue())

    def test_affected_with_nothing_reached_runs_nothing(self):
        runner, code = self.run_main(["--affected"], setup={"git_files": ["README.md"]})
        self.assertEqual(code, 0)
        self.assertEqual(runner.started, [])
        self.assertIn("Run the whole suite once before pushing", runner.err_buffer.getvalue())

    def test_affected_on_a_bad_base_is_a_usage_error(self):
        runner = FakeRunner(self.repo)
        runner.run = lambda command, **kw: SimpleNamespace(returncode=128, stdout="",
                                                           stderr="unknown revision")
        self.assertEqual(runner.main(launcher.parse_args(["--affected", "nope"])), 2)
        self.assertIn("unknown revision", runner.err_buffer.getvalue())

    def test_update_durations_sums_a_module_spread_over_shards(self):
        durations = self.repo / "tests" / "durations.json"
        durations.write_text('{"tests.test_gone": 3}', encoding="utf-8")
        report = {"run": 1, "failures": 0, "errors": 0, "skipped": 0, "ok": True,
                  "durations": {"tests.test_a": 2.0}}
        self.run_main(["--update-durations", "-j", "2"],
                      script={1: {"report": report}, 2: {"report": report}, 3: {"report": None}})
        recorded = json.loads(durations.read_text(encoding="utf-8"))
        self.assertEqual(recorded, {"tests.test_a": 4.0, "tests.test_gone": 3})

    def test_a_shard_whose_log_is_gone_says_so(self):
        runner = FakeRunner(self.repo)
        with tempfile.TemporaryDirectory() as tmp:
            shard = launcher.Shard(1, ["tests.test_a"], tmp)
            shard.started = 0.0
            runner._finish(shard, (0, None), 1.0)
        self.assertIn("(no output)", runner.out_buffer.getvalue())

    def test_a_log_the_console_cannot_encode_is_written_anyway(self):
        raw = io.BytesIO()
        console = io.TextIOWrapper(raw, encoding="cp1252", newline="\n")
        runner = FakeRunner(self.repo)
        runner.out = console
        runner.write_log("ok \ufffd \u65e5\n")
        console.flush()
        self.assertEqual(raw.getvalue(), b"ok ? ?\n")
        runner.out = io.StringIO()
        runner.write_log("\u65e5\n")
        self.assertEqual(runner.out.getvalue(), "\u65e5\n")

    def test_main_parses_the_command_line_and_cleans_up_on_sigterm(self):
        runner = mock.Mock()
        runner.main.return_value = 7
        install = mock.Mock()
        self.assertEqual(launcher.main(["-j", "2"], runner=runner, install=install), 7)
        self.assertEqual(runner.main.call_args.args[0].jobs, 2)
        signum, handler = install.call_args.args
        self.assertEqual(signum, launcher.signal.SIGTERM)
        with self.assertRaises(KeyboardInterrupt):
            handler(signum, None)


class ListClassesTests(unittest.TestCase):
    def runner(self, result=None, error=None):
        self.seen = {}

        def run(command, **kwargs):
            self.seen = dict(kwargs, command=command)
            if error is not None:
                raise error
            return result

        env = {"DISPLAY": ":0", "WAYLAND_DISPLAY": "w", "PYTHONPATH": "lib"}
        return launcher.Runner(env=env, run=run)

    def test_it_asks_a_shard_process_without_a_display(self):
        listed = {"tests.test_a": {"tests.test_a.ATests": 2}}
        runner = self.runner(SimpleNamespace(returncode=0, stdout=json.dumps(listed)))
        self.assertEqual(runner.list_classes("py", ["tests.test_a"]), listed)
        self.assertEqual(self.seen["command"], ["py", "-m", "tests.run_shard", "--list", "tests.test_a"])
        self.assertNotIn("DISPLAY", self.seen["env"])
        self.assertNotIn("WAYLAND_DISPLAY", self.seen["env"])
        self.assertEqual(self.seen["env"]["PYTHONPATH"], f"src{os.pathsep}lib")

    def test_anything_unexpected_lists_nothing(self):
        for result in (SimpleNamespace(returncode=1, stdout=""),
                       SimpleNamespace(returncode=0, stdout="not json"),
                       SimpleNamespace(returncode=0, stdout="[1]")):
            self.assertEqual(self.runner(result).list_classes("py", ["tests.test_a"]), {})
        timeout = subprocess.TimeoutExpired("py", 300)
        self.assertEqual(self.runner(error=timeout).list_classes("py", ["tests.test_a"]), {})

    def test_the_real_suite_lists_its_classes(self):
        runner = launcher.Runner()
        listed = runner.list_classes(sys.executable, ["tests.test_run_tests_launcher"])
        classes = listed["tests.test_run_tests_launcher"]
        self.assertIn("tests.test_run_tests_launcher.ListClassesTests", classes)


class RealHooksTests(unittest.TestCase):
    def test_the_real_hooks(self):
        runner = launcher.Runner(platform="win32")
        self.assertGreaterEqual(runner.cpu_count(), 1)
        self.assertIsNone(runner.tmpfs())
        runner.meminfo()
        self.assertIsInstance(runner.x_server("Xvfb", "X", "/run"), launcher.XServer)
        process = mock.Mock(pid=0)
        with mock.patch.object(launcher, "kill") as kill, \
                mock.patch.object(launcher, "reap", return_value=None) as reap:
            runner.kill(process)
            self.assertIsNone(runner.reap(process))
        kill.assert_called_once_with(process)
        reap.assert_called_once_with(process)


class WiringTests(unittest.TestCase):
    def test_make_and_the_devbox_go_through_the_runner(self):
        makefile = (REPO_ROOT / "Makefile").read_text(encoding="utf-8")
        self.assertIn("scripts/run_tests.py $(TEST_JOBS) $(TESTS)", makefile)
        self.assertIn("scripts/run_tests.py --coverage", makefile)
        self.assertIn("scripts/run_tests.py --affected", makefile)
        devbox = (REPO_ROOT / "devbox" / "bin" / "devbox-tests").read_text(encoding="utf-8")
        self.assertIn("scripts/run_tests.py", devbox)
        self.assertNotIn("unittest discover", devbox)


if __name__ == "__main__":
    unittest.main()
