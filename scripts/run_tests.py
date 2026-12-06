#!/usr/bin/env python3
"""The test runner: the suite in N processes, off the developer's screen.

    scripts/run_tests.py                         the whole suite
    scripts/run_tests.py tests.test_grid         one module (or tests/test_grid.py)
    scripts/run_tests.py --coverage              ...and the combined coverage report
    scripts/run_tests.py --affected              only what a change reaches
    scripts/run_tests.py -j 4 -v                 four shards, verbose

``make test``, ``make coverage``, ``make devbox-tests`` and CI all go through
here (issue 1094). One process used to run the whole suite: 37 minutes in the
devbox and 14 per CI job, on one core, with most of a window test's time
spent in ``fsync`` and in a software GPU renderer. So:

* **Shards.** The test modules are split into groups balanced by how long
  each module took last time (``tests/durations.json``; ``--update-durations``
  rewrites it), and each group runs in a fresh process of its own through
  ``tests/run_shard.py``, N at a time. N is the CPU count, capped by free
  memory (each process gets :data:`SHARD_BUDGET_GB` above a floor) and by the
  number of modules; ``-j`` overrides it. There are :data:`SHARDS_PER_JOB`
  times more shards than N: a process grows with every window it builds, and
  four shards on a 16 GB runner reached 5.5 GB each.
* **A display of its own per shard, on Linux.** Widget tests open real windows
  (``tests/gtk_display.py``), and on a developer's machine the display they
  find is their own screen (issue #528). Each shard gets a private X server
  -- Xvfb, or the Xvnc the devbox already has -- started with ``-displayfd``
  so the server itself picks a free number (N parallel ``xvfb-run -a`` race
  for the same one), a throwaway session bus (``dbus-run-session``), and an
  environment with every route back to the session closed
  (:func:`headless_env`). Without either server, one message says what to
  install and the widget tests skip. ``OPENEMUX_TESTS_ON_DESKTOP=1`` or
  ``--display inherit`` keeps the current display (the devbox's Wayland mode).
* **No durability work in a test.** The shards skip the ``atomic_write``
  fsync (``tests/fast_io.py``; the durability tests put it back), keep their
  temporary files on tmpfs (``/dev/shm``) and draw with ``GSK_RENDERER=cairo``
  instead of a software GPU renderer. ``--no-fast-io`` turns all three off.
* **Coverage** runs per shard in ``--parallel-mode``; the data is combined and
  ``coverage report`` enforces the ``fail_under`` floor on the whole of it.

Every shard's output is printed whole when it ends, then a summary: tests run,
failures, time and peak memory per shard. The exit code is non-zero when a
shard failed or timed out, or coverage missed its floor.
"""

import argparse
import itertools
import json
import os
import re
import select
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DURATIONS = REPO / "tests" / "durations.json"

OPT_IN = "OPENEMUX_TESTS_ON_DESKTOP"
PRIVATE_DISPLAY = "OPENEMUX_TESTS_PRIVATE_DISPLAY"
NO_FSYNC = "OPENEMUX_TESTS_NO_FSYNC"
REPORT = "OPENEMUX_TESTS_REPORT"
WATCHDOG = "OPENEMUX_TESTS_WATCHDOG"
#: Seconds before its timeout a shard dumps its threads' stacks and exits.
WATCHDOG_MARGIN = 30

#: Memory one shard is allowed to grow into, in GB.
SHARD_BUDGET_GB = 2.5
#: Memory left for everything else -- the developer's session, other agents:
#: the floor `memoria-livre` keeps, or a quarter of a small machine.
FLOOR_GB = 6.0
#: Seconds a shard may run before it is killed and counted as failed.
DEFAULT_TIMEOUT = 1800
#: Seconds an X server gets to say which display it took.
X_START_TIMEOUT = 20
#: The screen every shard's X server has: what ``xvfb-run`` gave before.
SCREEN = "1280x1024"
#: Shards per process slot: the suite is cut this much finer than the number
#: of processes running at once, and each shard is a new process.
SHARDS_PER_JOB = 4
#: A module that took longer than this, in seconds, is spread across shards
#: by test class (see :func:`spread`).
SPREAD_SECONDS = 15.0
#: Free space /dev/shm must have before temporary files go there, in GB.
TMPFS_MIN_FREE_GB = 2.0

MISSING_XVFB = (
    "Xvfb not found: widget tests will be skipped so nothing opens on your "
    "desktop (and `make coverage` will miss its 100% floor without them).\n"
    "Install it with `make install-sys-deps` (Debian/Ubuntu), "
    "`sudo dnf install xorg-x11-server-Xvfb` (Fedora) or "
    "`sudo pacman -S xorg-server-xvfb` (Arch).\n"
    f"Set {OPT_IN}=1 to run them on your screen instead.\n"
)


# --- Which tests -------------------------------------------------------------


def all_modules(repo=REPO):
    """Every test module, as ``tests.test_x``, in name order."""
    return sorted(f"tests.{path.stem}" for path in (Path(repo) / "tests").glob("test_*.py"))


def normalize(name):
    """``tests/test_x.py`` -> ``tests.test_x``; dotted names pass through."""
    if name.endswith(".py"):
        name = name[:-3]
    return name.replace("\\", "/").strip("/").replace("/", ".")


def module_key(name):
    """The module a name belongs to: ``tests.test_x.Case.test_y`` -> ``tests.test_x``."""
    return ".".join(name.split(".")[:2])


def changed_files(base, repo=REPO, run=subprocess.run):
    """Files changed since ``base``, committed or not, untracked included."""
    commands = (
        ["git", "diff", "--name-only", f"{base}...HEAD"],
        ["git", "diff", "--name-only", "HEAD"],
        ["git", "ls-files", "--others", "--exclude-standard"],
    )
    files = set()
    for command in commands:
        try:
            done = run(command, cwd=repo, capture_output=True, text=True)
        except FileNotFoundError as error:
            raise RuntimeError("--affected needs git, and there is none here; "
                               "run `make test-affected` on the host") from error
        if done.returncode != 0:
            raise RuntimeError(f"`{' '.join(command)}` failed: {done.stderr.strip()}")
        files.update(line.strip() for line in done.stdout.splitlines() if line.strip())
    return sorted(files)


def dotted_name(path):
    """The module a changed file is, or None: ``src/openemux/core/x.py`` -> ``openemux.core.x``."""
    if not path.endswith(".py"):
        return None
    if path.startswith("src/"):
        parts = path[len("src/"):-3].split("/")
    elif path.startswith("tests/"):
        parts = path[:-3].split("/")
    else:
        return None
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def imports(source, dotted):
    """Whether a test file's source imports the module ``dotted``.

    Either by its full name (``import openemux.core.config``,
    ``from openemux.core.config import X``, a ``mock.patch`` target) or from
    its package (``from openemux.core import config``).
    """
    if re.search(rf"(?<![\w.]){re.escape(dotted)}(?!\w)", source):
        return True
    package, _, name = dotted.rpartition(".")
    if not package:
        return False
    pattern = rf"^\s*from\s+{re.escape(package)}\s+import\s+(\([^)]*\)|[^\n]*)"
    for match in re.finditer(pattern, source, re.MULTILINE):
        listed = re.sub(r"#[^\n]*", "", match.group(1))
        if name in re.findall(r"\w+", listed):
            return True
    return False


def affected_modules(files, repo=REPO):
    """The test modules a set of changed files reaches.

    A changed test module is picked as it is; a changed module of the app or a
    changed test helper picks every test module that imports it. Any other
    file (a script, a workflow, a packaging file) picks the test modules that
    name it: its path, or its file name in quotes.
    """
    repo = Path(repo)
    modules = all_modules(repo)
    picked = set()
    targets = []
    others = []
    for path in files:
        dotted = dotted_name(path)
        if dotted is None:
            name = path.rsplit("/", 1)[-1]
            others.append((path, f'"{name}"', f"'{name}'"))
        elif dotted in modules:
            picked.add(dotted)
        else:
            targets.append(dotted)
    if targets or others:
        for module in modules:
            path = repo / "tests" / f"{module.split('.', 1)[1]}.py"
            source = path.read_text(encoding="utf-8")
            if any(imports(source, target) for target in targets) or any(
                any(needle in source for needle in needles) for needles in others
            ):
                picked.add(module)
    return sorted(picked)


# --- How many shards, and which tests in each ---------------------------------


def load_durations(path=DURATIONS):
    """``{module: seconds}`` from the last recorded run; empty when there is none."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {name: float(seconds) for name, seconds in data.items()}


def weigh(names, durations):
    """``{name: seconds}``: a name weighs what its module took last time.

    A module nobody timed yet counts as the median of the ones that were.
    """
    default = statistics.median(durations.values()) if durations else 1.0
    return {name: durations.get(module_key(name), default) for name in names}


def spread(weights, jobs, listed):
    """Swap each heavy module for its test classes, so several shards share it.

    A module is heavy when it alone would take longer than
    :data:`SPREAD_SECONDS` or than one shard's share of the run: kept whole, it
    would be the shard everybody waits for, and the memory a process holds
    grows with the windows it built (``test_preferences`` alone reached 8.7 GB).
    ``listed(modules)`` gives ``{module: {class: tests}}``; a module it cannot
    list, with one class, or with a class imported from elsewhere stays whole.
    """
    if jobs < 2:
        return weights
    limit = min(SPREAD_SECONDS, sum(weights.values()) / jobs)
    heavy = [name for name, weight in weights.items()
             if weight > limit and name == module_key(name)]
    if not heavy:
        return weights
    classes = listed(heavy)
    spread_weights = dict(weights)
    for module in heavy:
        counts = classes.get(module) or {}
        own = all(name.rsplit(".", 1)[0] == module for name in counts)
        if len(counts) < 2 or not own:
            continue
        total = sum(counts.values())
        del spread_weights[module]
        for name, count in counts.items():
            spread_weights[name] = weights[module] * count / total
    return spread_weights


# Modules that make virtual gamepads through /dev/uinput. The devices are the
# whole machine's, so two shards running them at once read each other's
# buttons: they always share one shard, classes included.
TOGETHER = frozenset({"tests.test_ui_gamepad_device", "tests.test_gamepad_sdl_device"})


def split(weights, jobs, together=TOGETHER):
    """Up to ``jobs`` groups of names of about equal weight.

    Longest first, each onto the lightest group so far. Names of the modules
    in ``together`` go as one unit, into the same group.
    """
    units = {}
    for name in weights:
        key = "" if module_key(name) in together else name
        units.setdefault(key, []).append(name)
    unit_weight = {key: sum(weights[name] for name in names) for key, names in units.items()}
    shards = [[] for _ in range(max(1, min(jobs, len(units))))]
    loads = [0.0] * len(shards)
    for key in sorted(units, key=lambda k: (-unit_weight[k], k)):
        lightest = loads.index(min(loads))
        shards[lightest].extend(units[key])
        loads[lightest] += unit_weight[key]
    return [sorted(shard) for shard in shards if shard]


def cpu_count():
    """CPUs this process may use (a container's or a CI runner's share)."""
    if hasattr(os, "sched_getaffinity"):
        return len(os.sched_getaffinity(0))
    return os.cpu_count() or 1  # pragma: no cover - Windows and macOS


def meminfo(path="/proc/meminfo"):
    """``(total, available)`` in GB, or None where there is no /proc."""
    values = {}
    try:
        with open(path, encoding="ascii") as handle:
            for line in handle:
                key, _, rest = line.partition(":")
                fields = rest.split()
                if fields:
                    values[key] = int(fields[0]) / (1024 * 1024)
    except (OSError, ValueError):
        return None
    if "MemTotal" not in values or "MemAvailable" not in values:
        return None
    return values["MemTotal"], values["MemAvailable"]


def default_jobs(cpus, memory, count):
    """Shards for ``count`` modules: one per CPU, as many as memory allows."""
    jobs = max(1, cpus)
    if memory is not None:
        total, available = memory
        floor = min(FLOOR_GB, total / 4)
        jobs = min(jobs, max(1, int((available - floor) // SHARD_BUDGET_GB)))
    return max(1, min(jobs, count))


# --- Where each shard draws -----------------------------------------------------


def find_x_server(which=shutil.which):
    """``(kind, path)`` of a private X server: Xvfb, else Xvnc; None without either."""
    for kind in ("Xvfb", "Xvnc"):
        path = which(kind)
        if path:
            return kind, path
    return None


def decide_display(display, env, platform, server):
    """``own`` (a server per shard), ``inherit``, ``missing`` or ``direct``.

    ``direct`` is every platform but Linux: no Xvfb there, and the run draws
    where it always did. ``missing`` runs without a display after a message.
    """
    if not platform.startswith("linux"):
        return "direct"
    if display == "inherit" or env.get(OPT_IN) == "1":
        return "inherit"
    if server is not None:
        return "own"
    # Already on a display nobody looks at, with no server to start another.
    if env.get(PRIVATE_DISPLAY) == "1":
        return "inherit"
    return "missing"


def headless_env(env):
    """A copy of ``env`` that cannot reach the developer's session."""
    env = dict(env)
    env.pop("WAYLAND_DISPLAY", None)
    env["GDK_BACKEND"] = "x11"
    env[PRIVATE_DISPLAY] = "1"
    # A file dialog goes through xdg-desktop-portal over the session bus, which
    # is the developer's, and the portal draws on *their* screen whatever
    # DISPLAY says. no-portals is GTK 4's switch; GTK_USE_PORTAL the older one.
    flags = [flag for flag in env.get("GDK_DEBUG", "").split(",") if flag]
    if "no-portals" not in flags:
        flags.append("no-portals")
    env["GDK_DEBUG"] = ",".join(flags)
    env["GTK_USE_PORTAL"] = "0"
    return env


def x_server_command(kind, path, fd, socket_path):
    """The command line of a private X server that reports its display on ``fd``."""
    command = [path, "-displayfd", str(fd), "-nolisten", "tcp"]
    if kind == "Xvfb":
        return [*command, "-screen", "0", f"{SCREEN}x24"]
    # Xvnc will not start without somewhere to listen for VNC: a socket in the
    # run's own directory, never a TCP port.
    return [*command, "-geometry", SCREEN, "-depth", "24", "-rfbport", "-1",
            "-rfbunixpath", str(socket_path), "-SecurityTypes", "None"]


class XServer:
    """A private X server for one shard."""

    # Names each server's VNC socket. Not the pipe's fd: start() closes it,
    # so the next server's pipe gets the same number, and two Xvnc at once
    # fought over one socket path.
    _serial = itertools.count(1)

    def __init__(self, kind, path, socket_dir, popen=subprocess.Popen,
                 clock=time.monotonic, wait_readable=None):
        self.kind, self.path, self.socket_dir = kind, path, socket_dir
        self.popen, self.clock = popen, clock
        self.wait_readable = wait_readable or (
            lambda fd, timeout: bool(select.select([fd], [], [], timeout)[0])
        )
        self.process = None
        self.display = None
        self.socket_path = Path(socket_dir) / f"vnc-{next(self._serial)}"

    def start(self, timeout=X_START_TIMEOUT):
        """Start it and return ``:N``, the display it took."""
        read_fd, write_fd = os.pipe()
        try:
            self.process = self.popen(
                x_server_command(self.kind, self.path, write_fd, self.socket_path),
                pass_fds=(write_fd,), stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        except BaseException:
            os.close(read_fd)
            raise
        finally:
            os.close(write_fd)
        try:
            number = self._read_display(read_fd, timeout)
        finally:
            os.close(read_fd)
        if not number:
            self.stop()
            raise RuntimeError(f"{self.kind} did not start a display within {timeout:.0f} s")
        self.display = f":{number}"
        return self.display

    def _read_display(self, fd, timeout):
        data = b""
        deadline = self.clock() + timeout
        while not data.endswith(b"\n"):
            remaining = deadline - self.clock()
            if remaining <= 0 or not self.wait_readable(fd, remaining):
                return None
            chunk = os.read(fd, 32)
            if not chunk:
                return None
            data += chunk
        return data.decode("ascii").strip()

    def stop(self):
        if self.process is None or self.process.poll() is not None:
            return
        self.process.terminate()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()


def tmpfs_dir(platform, root="/dev/shm", statvfs=getattr(os, "statvfs", None),
              writable=os.access):
    """Where a run's temporary files go: tmpfs when there is room, else None."""
    if not platform.startswith("linux") or statvfs is None:
        return None
    try:
        stats = statvfs(root)
    except OSError:
        return None
    if not writable(root, os.W_OK):
        return None
    free_gb = stats.f_bavail * stats.f_frsize / (1024 ** 3)
    return root if free_gb >= TMPFS_MIN_FREE_GB else None


# --- One shard ---------------------------------------------------------------------


def shard_command(python, names, coverage=False, verbose=False, dbus=None, durations=0):
    """The command line of one shard."""
    command = [python]
    if coverage:
        command += ["-m", "coverage", "run", "--parallel-mode"]
    command += ["-m", "tests.run_shard"]
    if verbose:
        command.append("-v")
    if durations:
        command += ["--durations", str(durations)]
    command += names
    if dbus:
        command = [dbus, "--", *command]
    return command


def shard_env(env, mode, display=None, tmpdir=None, fast_io=True, renderer="cairo",
              report=None, timeout=None):
    """The environment of one shard."""
    env = headless_env(env) if mode == "own" else dict(env)
    if display is not None:
        env["DISPLAY"] = display
    paths = [part for part in env.get("PYTHONPATH", "").split(os.pathsep) if part and part != "src"]
    env["PYTHONPATH"] = os.pathsep.join(["src", *paths])
    if tmpdir is not None:
        env["TMPDIR"] = tmpdir
    if fast_io:
        # An explicit value in the caller's environment wins: that is how a
        # measurement runs with one of these off.
        env.setdefault(NO_FSYNC, "1")
        if renderer != "default":
            env.setdefault("GSK_RENDERER", renderer)
    if report is not None:
        env[REPORT] = str(report)
    if timeout is not None:
        env[WATCHDOG] = str(max(timeout - WATCHDOG_MARGIN, timeout / 2))
    return env


def reap(process, wait4=getattr(os, "wait4", None)):
    """``(exit code, peak RSS in MB or None)`` once ``process`` ended, else None."""
    if wait4 is None:
        code = process.poll()
        return None if code is None else (code, None)
    pid, status, usage = wait4(process.pid, os.WNOHANG)
    if pid == 0:
        return None
    process.returncode = os.waitstatus_to_exitcode(status)
    # ru_maxrss is in KB on Linux and covers the children the process reaped:
    # with dbus-run-session in front, that is the test process.
    return process.returncode, usage.ru_maxrss / 1024


def kill(process, killpg=getattr(os, "killpg", None)):
    """Kill a shard and everything it started."""
    try:
        if killpg is None:
            process.kill()
        else:
            killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


class Shard:
    """One group of test modules and the process running it."""

    def __init__(self, index, names, workdir):
        self.index = index
        self.names = names
        self.log = Path(workdir) / f"shard-{index}.log"
        self.report_path = Path(workdir) / f"shard-{index}.json"
        self.server = None
        self.process = None
        self.code = None
        self.peak_mb = None
        self.seconds = None
        self.started = None
        self.timed_out = False

    def report(self):
        try:
            return json.loads(self.report_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None


# --- The run ------------------------------------------------------------------------


def parse_args(argv):
    parser = argparse.ArgumentParser(
        prog="scripts/run_tests.py",
        description="Run the test suite in parallel shards, off the developer's screen.",
    )
    parser.add_argument("names", nargs="*",
                        help="test modules, files or dotted names (default: every tests/test_*.py)")
    parser.add_argument("-j", "--jobs", type=int, default=0,
                        help="shards to run (default: CPUs, capped by free memory)")
    parser.add_argument("--coverage", action="store_true",
                        help="measure, combine and report coverage (fail_under applies)")
    parser.add_argument("--affected", nargs="?", const="origin/develop", metavar="BASE",
                        help="only the test modules reached by changes since BASE "
                             "(default origin/develop), uncommitted ones included")
    parser.add_argument("-v", "--verbose", action="store_true", help="one line per test")
    parser.add_argument("--durations", type=int, default=0, metavar="N",
                        help="each shard ends with its N slowest tests (Python 3.12+)")
    parser.add_argument("--python", default=sys.executable, help="interpreter for the shards")
    parser.add_argument("--display", choices=("auto", "inherit"), default="auto",
                        help="auto: a private X server per shard on Linux; "
                             "inherit: the current display")
    parser.add_argument("--no-fast-io", dest="fast_io", action="store_false",
                        help="keep the fsync, the disk temp dir and GTK's own renderer")
    parser.add_argument("--renderer", default="cairo",
                        help="GSK_RENDERER for the shards (default cairo; "
                             "'default' leaves GTK's choice)")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT,
                        help=f"seconds a shard may run (default {DEFAULT_TIMEOUT})")
    parser.add_argument("--update-durations", action="store_true",
                        help="record this run's module times in tests/durations.json")
    args = parser.parse_args(argv)
    if args.jobs < 0:
        parser.error("--jobs cannot be negative")
    return args


class Runner:
    """A run of the suite; everything it touches outside is a hook a test replaces."""

    def __init__(self, env=None, platform=None, which=shutil.which, out=None, err=None,
                 popen=subprocess.Popen, call=subprocess.call, run=subprocess.run,
                 clock=time.monotonic, sleep=time.sleep, repo=REPO, durations=DURATIONS):
        self.env = dict(os.environ) if env is None else env
        self.platform = sys.platform if platform is None else platform
        self.which = which
        self.out = sys.stdout if out is None else out
        self.err = sys.stderr if err is None else err
        self.popen, self.call, self.run = popen, call, run
        self.clock, self.sleep = clock, sleep
        self.repo, self.durations = Path(repo), Path(durations)

    def cpu_count(self):
        return cpu_count()

    def meminfo(self):
        return meminfo()

    def tmpfs(self):
        return tmpfs_dir(self.platform)

    def x_server(self, kind, path, socket_dir):
        return XServer(kind, path, socket_dir, popen=self.popen)

    def reap(self, process):
        return reap(process)

    def kill(self, process):
        kill(process)

    def list_classes(self, python, modules):
        """``{module: {class: tests}}`` from a shard process that runs nothing.

        It imports the modules, so it gets no display at all: nothing is drawn,
        and ``tests/gtk_display.py`` only marks the widget tests as skipped.
        """
        env = {key: value for key, value in self.env.items()
               if key not in ("DISPLAY", "WAYLAND_DISPLAY")}
        env["PYTHONPATH"] = shard_env(env, "direct", fast_io=False)["PYTHONPATH"]
        try:
            done = self.run([python, "-m", "tests.run_shard", "--list", *modules],
                            cwd=self.repo, env=env, capture_output=True, text=True, timeout=300)
            listed = json.loads(done.stdout) if done.returncode == 0 else {}
        except (OSError, ValueError, subprocess.TimeoutExpired):
            listed = {}
        return listed if isinstance(listed, dict) else {}

    def say(self, text):
        self.err.write(text)
        self.err.flush()

    def select(self, args):
        """The names the run is about, or None when there is nothing to run."""
        if args.affected is not None:
            names = affected_modules(changed_files(args.affected, self.repo, self.run), self.repo)
            if not names:
                self.say(f"No test module is reached by the changes since {args.affected}.\n"
                         "Run the whole suite once before pushing.\n")
                return None
            self.say(f"Affected since {args.affected}: {len(names)} module(s): "
                     f"{' '.join(names)}\n")
            return names
        if args.names:
            return [normalize(name) for name in args.names]
        return all_modules(self.repo)

    def main(self, args):
        try:
            names = self.select(args)
        except RuntimeError as error:
            self.say(f"{error}\n")
            return 2
        if names is None:
            return 0
        durations = load_durations(self.durations)
        modules = {module_key(name) for name in names}
        jobs = args.jobs or default_jobs(self.cpu_count(), self.meminfo(), len(modules))
        # More, smaller shards than processes at a time: each shard is a fresh
        # process, so what a process accumulates (GTK keeps every window's
        # caches for its life) stays a fraction of the suite.
        batches = jobs * SHARDS_PER_JOB
        weights = spread(weigh(names, durations), batches,
                         lambda heavy: self.list_classes(args.python, heavy))
        groups = split(weights, batches)

        server = find_x_server(self.which)
        mode = decide_display(args.display, self.env, self.platform, server)
        if mode == "missing":
            self.say(MISSING_XVFB)
        dbus = self.which("dbus-run-session") if mode == "own" else None
        tmp_root = self.tmpfs() if args.fast_io else None
        workdir = Path(tempfile.mkdtemp(prefix="openemux-tests-", dir=tmp_root))
        tmpdir = None
        if tmp_root is not None:
            tmpdir = workdir / "tmp"
            tmpdir.mkdir()
        if args.coverage:
            # Stale data of an interrupted run would be combined with this one.
            self.call([args.python, "-m", "coverage", "erase"], cwd=self.repo)

        self.say(f"{len(names)} test module(s) in {len(groups)} shard(s), "
                 f"{min(jobs, len(groups))} at a time"
                 f"{', under coverage' if args.coverage else ''}"
                 f"{', each on its own X server' if mode == 'own' else ''}\n")
        shards = [Shard(i + 1, group, workdir) for i, group in enumerate(groups)]
        started = self.clock()
        try:
            try:
                self._wait(shards, jobs, args.timeout,
                           lambda shard: self._start(shard, args, mode, server, dbus,
                                                     workdir, tmpdir))
            finally:
                for shard in shards:
                    if shard.process is not None and shard.code is None:
                        self.kill(shard.process)
                    if shard.server is not None:
                        shard.server.stop()
            code = self._summary(shards, self.clock() - started)
            if args.update_durations:
                self._record(shards, durations)
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
        if args.coverage:
            self.call([args.python, "-m", "coverage", "combine", "-q"], cwd=self.repo)
            # Only the files short of 100%, with the lines: the full table is
            # some 400 rows of 100% that hide the one that is not.
            report = [args.python, "-m", "coverage", "report", "--show-missing", "--skip-covered"]
            whole = not args.names and args.affected is None
            if not whole:
                # A part of the suite never covers the whole app: the floor
                # is for the full run.
                report.append("--fail-under=0")
            if self.call(report, cwd=self.repo) != 0:
                self.say("Coverage is below the floor (fail_under in pyproject.toml).\n")
                code = 1
            elif not whole:
                self.say("Coverage of a part of the suite: the floor applies to the whole run.\n")
        return code

    def _start(self, shard, args, mode, server, dbus, workdir, tmpdir):
        display = None
        if mode == "own":
            shard.server = self.x_server(server[0], server[1], workdir)
            display = shard.server.start()
        env = shard_env(self.env, mode, display, str(tmpdir) if tmpdir else None,
                        args.fast_io, args.renderer, shard.report_path, args.timeout)
        command = shard_command(args.python, shard.names, args.coverage, args.verbose, dbus,
                                args.durations)
        # Its own process group, so a timeout takes the bus and the tests down too.
        extra = {"start_new_session": True} if self.platform != "win32" else {}
        with open(shard.log, "wb") as log:
            shard.process = self.popen(command, cwd=self.repo, env=env, stdin=subprocess.DEVNULL,
                                       stdout=log, stderr=subprocess.STDOUT, **extra)
        shard.started = self.clock()

    def _wait(self, shards, jobs, timeout, start):
        """Run the shards, ``jobs`` at a time, in order."""
        queue = list(shards)
        running = []
        while True:
            while queue and len(running) < jobs:
                shard = queue.pop(0)
                try:
                    start(shard)
                except (OSError, RuntimeError) as error:
                    # Its X server would not start (a loaded runner, a broken
                    # box): that shard fails, the others run and the summary
                    # still comes.
                    self.say(f"shard {shard.index} could not start: {error}\n")
                    shard.code, shard.seconds = 1, 0.0
                    if shard.server is not None:
                        shard.server.stop()
                    continue
                running.append(shard)
            for shard in list(running):
                done = self.reap(shard.process)
                now = self.clock()
                if done is None and now - shard.started > timeout:
                    self.kill(shard.process)
                    try:
                        shard.process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        pass
                    shard.timed_out = True
                    self.say(f"shard {shard.index} killed after {timeout:.0f} s\n")
                    done = (-9, None)
                if done is not None:
                    self._finish(shard, done, now)
                    running.remove(shard)
            if not queue and not running:
                return
            self.sleep(0.2)

    def _finish(self, shard, done, now):
        shard.code, shard.peak_mb = done
        shard.seconds = now - shard.started
        if shard.server is not None:
            shard.server.stop()
        self.out.write(f"\n===== shard {shard.index}: {len(shard.names)} module(s), "
                       f"exit {shard.code} =====\n")
        try:
            self.write_log(shard.log.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            self.out.write("(no output)\n")
        self.out.flush()

    def write_log(self, text):
        """Write a shard's output, whatever the console can encode.

        A Windows console is cp1252: one character outside it (the U+FFFD a
        broken byte was replaced with, a test's non-Latin title) raised
        UnicodeEncodeError and took the whole run down with the shards still
        running.
        """
        try:
            self.out.write(text)
        except UnicodeEncodeError:
            encoding = getattr(self.out, "encoding", None) or "ascii"
            self.out.write(text.encode(encoding, "replace").decode(encoding))

    def _summary(self, shards, wall):
        total = {"run": 0, "failures": 0, "errors": 0, "skipped": 0}
        failed = []
        self.out.write("\n===== summary =====\n")
        for shard in shards:
            report = shard.report()
            ok = shard.code == 0 and bool(report and report.get("ok"))
            if not ok:
                failed.append(str(shard.index))
            if report is None:
                counts = "no report"
            else:
                for key in total:
                    total[key] += report.get(key, 0)
                counts = (f"{report.get('run', 0)} tests, {report.get('failures', 0)} failures, "
                          f"{report.get('errors', 0)} errors, {report.get('skipped', 0)} skipped")
            peak = f", peak {shard.peak_mb:.0f} MB" if shard.peak_mb is not None else ""
            state = " TIMED OUT" if shard.timed_out else ("" if ok else " FAILED")
            self.out.write(f"  shard {shard.index}: {counts}, {shard.seconds:.1f} s{peak}{state}\n")
        verdict = f"FAILED (shard {', '.join(failed)})" if failed else "OK"
        self.out.write(f"Ran {total['run']} tests in {len(shards)} shard(s) in {wall:.1f} s: "
                       f"{total['failures']} failures, {total['errors']} errors, "
                       f"{total['skipped']} skipped -- {verdict}\n")
        self.out.flush()
        return 1 if failed else 0

    def _record(self, shards, durations):
        # A module spread by class ran in several shards: its time is the sum.
        measured = {}
        for shard in shards:
            for name, seconds in (shard.report() or {}).get("durations", {}).items():
                measured[name] = measured.get(name, 0.0) + seconds
        merged = dict(durations)
        merged.update(measured)
        text = json.dumps({name: round(seconds, 1) for name, seconds in sorted(merged.items())},
                          indent=1)
        self.durations.write_text(text + "\n", encoding="utf-8")
        self.say(f"Recorded the module times in {self.durations}\n")


def _terminate(signum, frame):
    """SIGTERM (a CI cancel, `timeout`, the pipeline) ends the run like Ctrl+C:
    the shards, their X servers and the run's directory are cleaned up."""
    raise KeyboardInterrupt


def main(argv=None, runner=None, install=signal.signal):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    install(signal.SIGTERM, _terminate)
    return (Runner() if runner is None else runner).main(args)


if __name__ == "__main__":  # pragma: no cover - the process entry point
    sys.exit(main())
