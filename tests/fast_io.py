"""The test run's durability switch (issue 1094).

``WindowCase.setUp`` builds a throwaway library, and that writes one playlist
per console through ``atomic_write``: about 70 ``fsync`` calls per window
test, 0.40 s of a test that is otherwise 0.05 s. A test's files are thrown
away when it ends, so pushing them to the disk buys nothing.

``scripts/run_tests.py`` sets ``OPENEMUX_TESTS_NO_FSYNC=1`` and each shard
calls :func:`install` before it loads a test, which swaps
``atomic_write._fsync`` for a no-op. Nothing else changes: the temporary file,
the rename and the permissions are all still real.

The tests whose subject *is* durability put the real one back for themselves
with :func:`durable` (``test_atomic_write``, ``test_config_save_debounce``), so
the fsync path is exercised in every run, switch or not.
"""

import os
from unittest import mock

#: Set to 1 by the runner to skip the durability fsync in this process.
NO_FSYNC = "OPENEMUX_TESTS_NO_FSYNC"

#: ``atomic_write._fsync`` as it was before :func:`install` replaced it.
_real_fsync = None


def _skip_fsync(fd):
    """The no-op that stands in for ``os.fsync`` during a test run."""


def install(env=None):
    """Skip the fsync when the runner asked to; True when it did."""
    global _real_fsync
    env = os.environ if env is None else env
    if env.get(NO_FSYNC) != "1":
        return False
    from openemux.core import atomic_write

    if _real_fsync is None:
        _real_fsync = atomic_write._fsync
    atomic_write._fsync = _skip_fsync
    return True


def durable():
    """A patcher that puts the real fsync back while it is started.

    Use it from ``setUpModule``/``tearDownModule`` (or a test's ``setUp`` with
    ``addCleanup``). Without :func:`install` it patches the real function with
    itself, so the same test reads the same everywhere.
    """
    from openemux.core import atomic_write

    real = atomic_write._fsync if _real_fsync is None else _real_fsync
    return mock.patch.object(atomic_write, "_fsync", real)
