"""Which RetroArch a launch runs: ours, with the OpenEmux patches, or a stock one.

OpenEmux ships **RetroArch 1.22.2 with OpenEmux patches**, built from the
public fork https://github.com/guilhermefeitosa66/openemux-retroarch (issue
1556). One of those patches lets the in-game bar keep its strip clear through
RetroArch's own viewport (``overlayN_viewport_reserve_bottom``), so the
picture, the pointer and the touchscreen all agree on where the game is
drawn. A stock RetroArch -- a distribution's, Flathub's, a user's own -- has
no such key, and there the bar keeps today's margin pass.

The two are told apart by one thing only: the version our build prints,
``1.22.2-openemux.<n>`` (``retroarch --version`` and the log). Never by path,
since a user may point the setting at any binary, and never by guessing: a
wrong "yes" drops the margin pass on a RetroArch that cannot reserve the
strip, and the bar covers the game again (issue 1557).

The answer is cached per binary, keyed by its path, size and modification
time, so a launch pays for ``--version`` once per process and again only when
the file changes. A failure is cached the same way: a binary that hangs on
``--version`` would otherwise cost every launch its timeout.
"""

import logging
import os
import re
import shutil
import subprocess
from pathlib import Path

from openemux.core.platform import popen_kwargs

logger = logging.getLogger(__name__)

#: How our builds spell their version: upstream's, then the patch set's number.
OPENEMUX_VERSION = re.compile(r"\b(\d+\.\d+\.\d+-openemux\.\d+)\b")
#: Any RetroArch's version number, for the log line of a stock one.
ANY_VERSION = re.compile(r"\bv?(\d+\.\d+\.\d+)\b")

#: Seconds ``--version`` may take. RetroArch answers in well under one.
PROBE_TIMEOUT = 5

#: Launch prefixes that run Flathub's ``org.libretro.RetroArch``: stock by
#: definition, and probing one starts a whole sandbox, which takes seconds.
FLATPAK_LAUNCHERS = frozenset({"flatpak", "flatpak-spawn"})

#: (path, size, mtime_ns, prefix) -> version string, or None for no answer.
_cache = {}

#: The real ``Popen``, taken when this module loads. The probe is not a
#: launch: a test that swaps ``subprocess.Popen`` to catch the game's command
#: line must not get ``--version`` as one of its launches, and must not have
#: its stand-in run as if it were a process.
_POPEN = subprocess.Popen


def _run(argv, env=None):
    """``argv``'s combined output; raises ``OSError`` or ``TimeoutExpired``."""
    with _POPEN(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, errors="replace",
                env=env, **popen_kwargs()) as proc:
        try:
            return proc.communicate(timeout=PROBE_TIMEOUT)[0] or ""
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            raise


def clear_cache():
    """Forget every answer (tests, and nothing else, need this)."""
    _cache.clear()


def _binary_key(prefix):
    """The cache key for ``prefix``, or ``None`` when its binary is missing."""
    binary = prefix[0]
    path = binary if (os.sep in binary or "/" in binary) else shutil.which(binary)
    if not path:
        return None
    try:
        stat = os.stat(path)
    except OSError:
        return None
    return (str(Path(path).resolve()), stat.st_size, stat.st_mtime_ns, tuple(prefix[1:]))


def version_of(prefix, run=_run, env=None):
    """What ``[*prefix, "--version"]`` reports, as ``"1.22.2-openemux.1"`` or
    ``"1.22.2"``, or ``None`` when there is no answer.

    ``None`` too for a Flatpak launch prefix, which is never run: it can only
    be Flathub's build. ``env`` is the environment the launch itself uses, so
    the vendored tree is probed with the libraries it will run with.
    """
    if not prefix or Path(prefix[0]).name in FLATPAK_LAUNCHERS:
        return None
    key = _binary_key(prefix)
    if key is None:
        return None
    if key in _cache:
        return _cache[key]
    version = None
    try:
        output = run([*prefix, "--version"], env=env)
        match = OPENEMUX_VERSION.search(output) or ANY_VERSION.search(output)
        if match:
            version = match.group(1)
    except (OSError, subprocess.SubprocessError) as exc:
        logger.info("retroarch: %s --version gave no answer: %s", prefix[0], exc)
    _cache[key] = version
    return version


def is_openemux_build(version):
    """Whether ``version`` (from :func:`version_of`) is one of our builds."""
    return bool(version and OPENEMUX_VERSION.fullmatch(version))


#: The first of our builds with the ``screen_layout_next`` hotkey (issue 1574):
#: ``1.22.2-openemux.3``. A fork on a newer RetroArch carries every patch.
SCREEN_LAYOUT_UPSTREAM = (1, 22, 2)
SCREEN_LAYOUT_REVISION = 3


def has_screen_layout_hotkey(version):
    """Whether ``version`` is one of our builds with ``screen_layout_next``."""
    if not is_openemux_build(version):
        return False
    upstream, revision = version.split("-openemux.")
    upstream = tuple(int(part) for part in upstream.split("."))
    if upstream != SCREEN_LAYOUT_UPSTREAM:
        return upstream > SCREEN_LAYOUT_UPSTREAM
    return int(revision) >= SCREEN_LAYOUT_REVISION
