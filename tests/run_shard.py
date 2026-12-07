"""One shard of the test run (issue 1094).

    python -m tests.run_shard [-v] [--durations N] tests.test_grid tests.test_window ...

``scripts/run_tests.py`` splits the suite into shards and starts each one
through this module, in a process of its own: it does what ``python -m
unittest <names>`` does, plus two things the runner needs.

* Before any test is loaded, :func:`tests.fast_io.install` drops the
  durability fsync when the runner asked for it.
* With ``OPENEMUX_TESTS_REPORT`` set, it writes a JSON report there: the
  counts the summary adds up, and how long each test module took, which is
  what the next run balances its shards on (``tests/durations.json``).

``--list`` runs nothing: it prints, as JSON, the test classes of each given
module and how many tests each has. The runner asks for it to spread a module
too long (or too big) for one shard across several, class by class.

It is not a test file (``discover`` only collects ``test*.py``).
"""

import faulthandler
import json
import os
import sys
import time
import unittest

from tests import fast_io

#: Where the runner wants the JSON report of this shard.
REPORT = "OPENEMUX_TESTS_REPORT"
#: Seconds after which a shard that is still running prints every thread's
#: stack and exits: the runner sets it a little under its own timeout, so a
#: hung test says where it hung instead of being killed in silence.
WATCHDOG = "OPENEMUX_TESTS_WATCHDOG"


def module_of(test):
    """``tests.test_grid`` for any test, class or load failure in it."""
    name = type(test).__module__
    if name == "unittest.loader":
        # A name that failed to import is a _FailedTest whose "method" is
        # the part of the name that failed.
        name = test._testMethodName
    return name


class TimingResult(unittest.TextTestResult):
    """A text result that also clocks each test module.

    The clock runs from a module's first test to the next module's first, so
    a module's class fixtures are counted, give or take the boundary.
    """

    clock = staticmethod(time.monotonic)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.durations = {}
        self._current = None
        self._since = None

    def startTest(self, test):
        module = module_of(test)
        if module != self._current:
            self._close(self.clock())
            self._current = module
            self._since = self.clock()
        super().startTest(test)

    def _close(self, now):
        if self._current is not None:
            elapsed = now - self._since
            self.durations[self._current] = self.durations.get(self._current, 0.0) + elapsed

    def stopTestRun(self):
        self._close(self.clock())
        self._current = None
        super().stopTestRun()


def report_of(result):
    """The JSON-able summary of a finished run."""
    return {
        "run": result.testsRun,
        "failures": len(result.failures),
        "errors": len(result.errors),
        "skipped": len(result.skipped),
        "expected_failures": len(result.expectedFailures),
        "unexpected_successes": len(result.unexpectedSuccesses),
        "ok": result.wasSuccessful(),
        "durations": {name: round(seconds, 3) for name, seconds in sorted(result.durations.items())},
    }


def iter_tests(suite):
    """Every test in a (nested) suite."""
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from iter_tests(item)
        else:
            yield item


def classes_of(suite):
    """``{"tests.test_x.SomeTests": number of tests}``, in the order they run.

    A module that failed to load has no class to split by, so it is not listed:
    the runner keeps it whole and the failure shows up where it runs.
    """
    counts = {}
    for test in iter_tests(suite):
        cls = type(test)
        if cls.__module__ == "unittest.loader":
            continue
        name = f"{cls.__module__}.{cls.__qualname__}"
        counts[name] = counts.get(name, 0) + 1
    return counts


def arm_watchdog(env, stream=None, dump_later=faulthandler.dump_traceback_later):
    """Print every thread's stack and exit if the shard outlives ``WATCHDOG`` seconds."""
    try:
        seconds = float(env.get(WATCHDOG, ""))
    except ValueError:
        return False
    if seconds <= 0:
        return False
    dump_later(seconds, exit=True, file=sys.stderr if stream is None else stream)
    return True


def skipped_module(name, reason):
    """One skipped test standing for a module that skipped itself, as discover does."""

    def test_skipped(self):
        self.skipTest(reason)

    case = type("ModuleSkipped", (unittest.TestCase,), {name: test_skipped})
    case.__module__ = name
    return case(name)


def load(loader, names, clock=time.monotonic):
    """The suite of ``names``, and how long importing each module took.

    Importing a module (GTK, the app, the harness) can cost more than its
    tests do; counted with them, the next split balances on the whole time.
    """
    suite = unittest.TestSuite()
    times = {}
    for name in names:
        since = clock()
        try:
            suite.addTest(loader.loadTestsFromName(name))
        except unittest.SkipTest as skip:
            # A module that skips itself at import (a Linux-only interface on
            # Windows): `discover` turns that into one skipped test, and
            # loading by name raises it instead.
            suite.addTest(skipped_module(name, str(skip)))
        module = ".".join(name.split(".")[:2])
        times[module] = times.get(module, 0.0) + clock() - since
    return suite, times


def main(argv=None, env=None, stream=None, loader=None, out=None):
    argv = sys.argv[1:] if argv is None else argv
    env = os.environ if env is None else env
    stream = sys.stderr if stream is None else stream
    verbosity = 1
    listing = False
    durations = None
    names = []
    args = iter(argv)
    for arg in args:
        if arg in ("-v", "--verbose"):
            verbosity = 2
        elif arg == "--list":
            listing = True
        elif arg == "--durations":
            durations = int(next(args, "0"))
        else:
            names.append(arg)
    if not names:
        stream.write("usage: python -m tests.run_shard [-v] [--durations N] [--list] name [name ...]\n")
        return 2
    loader = unittest.defaultTestLoader if loader is None else loader
    if listing:
        listed = {name: classes_of(loader.loadTestsFromName(name)) for name in names}
        (sys.stdout if out is None else out).write(json.dumps(listed) + "\n")
        return 0
    fast_io.install(env)
    arm_watchdog(env)
    suite, load_times = load(loader, names)
    # What unittest.main does: show warnings once each, unless the run said
    # otherwise (-W or PYTHONWARNINGS).
    warnings = None if sys.warnoptions else "default"
    options = {}
    if durations and sys.version_info >= (3, 12):
        # The slowest tests of the shard; unittest only has it from 3.12 on.
        options["durations"] = durations
    runner = unittest.TextTestRunner(
        stream=stream, verbosity=verbosity, resultclass=TimingResult, warnings=warnings,
        **options,
    )
    result = runner.run(suite)
    for module, seconds in load_times.items():
        result.durations[module] = result.durations.get(module, 0.0) + seconds
    path = env.get(REPORT)
    if path:
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(report_of(result), handle, indent=1)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":  # pragma: no cover - the process entry point
    sys.exit(main())
