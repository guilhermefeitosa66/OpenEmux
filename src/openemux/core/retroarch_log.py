"""Read a finished RetroArch log to say why a launch died (issue #226).

A game that exits within a second or two never got as far as running, and
the reason is in RetroArch's log and nowhere else. This reads it back for the
toast -- and recognizes the one failure the launcher can do something about,
an AppImage that cannot mount itself (issue #248).

(It also used to tell the game window which display server RetroArch had
taken; that window is gone, issue #469.)
"""

import logging
import re
from collections import namedtuple

logger = logging.getLogger(__name__)

# -- why a launch died (issue #226) ---------------------------------------
#
# A game that exits within a second or two with a nonzero code never got as
# far as running. The reason is in the log and nowhere else, and the app used
# to answer with "finished (exit code 1)" -- indistinguishable from a clean
# quit -- so the user had no way to find out why.

#: How much of a *finished* log is read from the end. A failed launch says
#: what went wrong in its last handful of lines.
TAIL_LIMIT_BYTES = 8192

#: The AppImage runtime failing to mount itself, in every wording it uses:
#: the loader cannot find libfuse2, fusermount is missing or not setuid, or
#: the kernel has no /dev/fuse. All the same class of failure, and all fixed
#: by unpacking the image instead of mounting it (issue #248).
FUSE_FAILURE_RE = re.compile(
    r"libfuse\.so\.2"
    r"|AppImages require FUSE to run"
    r"|Cannot mount AppImage"
    r"|fuse: device not found"
    r"|fusermount[3]?: (?:command )?not found",
    re.IGNORECASE,
)

#: Lines the AppImage runtime and the dynamic loader emit that a user needs
#: to see verbatim, matched before the generic error scan so they win.
_FATAL_PATTERNS = (
    (FUSE_FAILURE_RE,
     "The RetroArch AppImage needs FUSE (libfuse2), which this system does not have."),
)

#: Noise that is present in a *healthy* run too, so it can never be the
#: reason a launch failed (see the module docstring for the same trap).
_BENIGN_RE = re.compile(
    r"Failed to connect to Wayland server|udev|Could not open joystick",
    re.IGNORECASE,
)


def failure_reason(text):
    """One line explaining why a launch died, or None if the log does not say.

    A known-fatal signature wins; otherwise the last error-looking line that
    is not part of every healthy run. None means "nothing here worth showing"
    -- better silence than a scary line that is present on a good launch too.
    """
    if not text:
        return None
    for pattern, explanation in _FATAL_PATTERNS:
        if pattern.search(text):
            return explanation

    for line in reversed([line.strip() for line in text.splitlines()]):
        if not line or _BENIGN_RE.search(line):
            continue
        if "[ERROR]" in line or "error" in line.lower() or "not found" in line.lower():
            return line[:200]
    return None


def read_failure_reason(log_path, limit=TAIL_LIMIT_BYTES):
    """:func:`failure_reason` for the tail of a finished launch log.

    Never raises: a log we cannot read simply has no reason to give.
    """
    if not log_path:
        return None
    try:
        with open(log_path, "rb") as handle:
            handle.seek(0, 2)
            size = handle.tell()
            handle.seek(max(0, size - limit))
            raw = handle.read()
    except OSError as exc:
        logger.debug("launch failure: cannot read RetroArch log %s: %s", log_path, exc)
        return None
    return failure_reason(raw.decode("utf-8", errors="replace"))


#: The dynamic loader refusing a core that asks for an executable stack.
#: glibc 2.41 and newer fail the ``dlopen`` instead of granting it, so the
#: core can never load on this system, whatever the game (issue 1304; the
#: libretro melonDS core is built that way). Only the line that names a
#: libretro core counts: another library refused the same way is not the
#: core's fault, and choosing another core would not help.
EXECSTACK_FAILURE_RE = re.compile(
    r"_libretro\.(?:so|dylib|dll)\S*: cannot enable executable stack", re.IGNORECASE
)

#: Failures the user can only get past by choosing something else, each with
#: the i18n key of the sentence that says so. The loader's own line stays in
#: :func:`failure_reason` for the log; this is what the toast shows instead.
_FAILURE_KEYS = ((EXECSTACK_FAILURE_RE, "launch_failure.core_cannot_run"),)


def failure_key(text):
    """The i18n key explaining a known launch failure, or None (issue 1304)."""
    if not text:
        return None
    for pattern, key in _FAILURE_KEYS:
        if pattern.search(text):
            return key
    return None


def read_failure_key(log_path, limit=TAIL_LIMIT_BYTES):
    """:func:`failure_key` for the tail of a finished launch log.

    Never raises: a log we cannot read has no key to give.
    """
    if not log_path:
        return None
    try:
        with open(log_path, "rb") as handle:
            handle.seek(0, 2)
            size = handle.tell()
            handle.seek(max(0, size - limit))
            raw = handle.read()
    except OSError as exc:
        logger.debug("launch failure: cannot read RetroArch log %s: %s", log_path, exc)
        return None
    return failure_key(raw.decode("utf-8", errors="replace"))


def is_fuse_failure(text):
    """Did this launch die because the AppImage runtime could not mount?

    Kept apart from :func:`failure_reason` because the two answer different
    questions: that one produces a sentence for the user, this one decides
    whether the launch is worth retrying unpacked (issue #248).
    """
    return bool(text) and bool(FUSE_FAILURE_RE.search(text))


def read_is_fuse_failure(log_path, limit=TAIL_LIMIT_BYTES):
    """:func:`is_fuse_failure` for the tail of a finished launch log.

    Never raises: a log we cannot read is not a reason to retry.
    """
    if not log_path:
        return False
    try:
        with open(log_path, "rb") as handle:
            handle.seek(0, 2)
            size = handle.tell()
            handle.seek(max(0, size - limit))
            raw = handle.read()
    except OSError as exc:
        logger.debug("launch failure: cannot read RetroArch log %s: %s", log_path, exc)
        return False
    return is_fuse_failure(raw.decode("utf-8", errors="replace"))


# -- an arcade set FinalBurn Neo could not run (issue 1142) ----------------
#
# FinalBurn Neo does not fail the load when a set is wrong: it puts its own
# error screen up and RetroArch keeps running, so the launch never looks like
# one that died. What went wrong is in the log, as the core reports it while
# it loads the set (libretro FBNeo, ``src/burner/libretro/libretro.cpp``).
# The launcher asks for the core's INFO lines on arcade launches
# (``libretro_log_level``), which is where most of these are.

#: How much of a finished arcade log is read from the start: the set is
#: loaded at the beginning, whatever the game did afterwards.
HEAD_LIMIT_BYTES = 256 * 1024

#: The set FinalBurn Neo could not run, and why.
ARCADE_UNKNOWN = "unknown"
ARCADE_MISSING = "missing"
ARCADE_MISMATCH = "mismatch"
ARCADE_NOT_WORKING = "not_working"

ArcadeSetProblem = namedtuple("ArcadeSetProblem", "kind sets")

_FBNEO_RUNNING = "[FBNeo] Running v"
_FBNEO_KNOWN = "[FBNeo] Romset name:"
_FBNEO_NOT_WORKING = "[FBNeo] This romset is known but marked as not working"
_FBNEO_REQUIRED = re.compile(r"\[FBNeo\] ROM at index \d+ with name .* is required")
_FBNEO_SEARCHING = re.compile(r"\[FBNeo\] Searching all possible locations for romset (\S+)")
_FBNEO_FOUND = "[FBNeo] Romset found at "
_FBNEO_NO_ARCHIVE = "[FBNeo] None of those archives was found in your paths"


def arcade_set_problem(text):
    """What FinalBurn Neo said was wrong with the set, or None.

    ``kind`` is one of the ``ARCADE_*`` names; ``sets`` lists the set files
    (``sf2.zip``, its parent, its BIOS) it looked for and found nowhere, for
    ``ARCADE_MISSING``. A log without FinalBurn Neo's start-up line says
    nothing either way, so it gives None: better silence than a wrong
    message.
    """
    if not text or _FBNEO_RUNNING not in text:
        return None
    if _FBNEO_KNOWN not in text:
        # The core started and never named the set: it does not know it.
        return ArcadeSetProblem(ARCADE_UNKNOWN, ())
    if _FBNEO_NOT_WORKING in text:
        return ArcadeSetProblem(ARCADE_NOT_WORKING, ())
    if not (_FBNEO_REQUIRED.search(text) or _FBNEO_NO_ARCHIVE in text):
        # Every ROM was found. A parent or a BIOS that is nowhere is not a
        # problem then: a non-merged set carries their files itself.
        return None
    searched = []
    found = set()
    current = None
    for line in text.splitlines():
        match = _FBNEO_SEARCHING.search(line)
        if match:
            current = match.group(1)
            searched.append(current)
        elif _FBNEO_FOUND in line and current is not None:
            found.add(current)
    missing = tuple(f"{name}.zip" for name in dict.fromkeys(searched) if name not in found)
    if missing:
        return ArcadeSetProblem(ARCADE_MISSING, missing)
    # Every file is there, but not every ROM in them is the one this version
    # of FinalBurn Neo expects.
    return ArcadeSetProblem(ARCADE_MISMATCH, ())


def read_arcade_set_problem(log_path, limit=HEAD_LIMIT_BYTES):
    """:func:`arcade_set_problem` for the start of a finished launch log.

    Never raises: a log we cannot read has nothing to say.
    """
    if not log_path:
        return None
    try:
        with open(log_path, "rb") as handle:
            raw = handle.read(limit)
    except OSError as exc:
        logger.debug("arcade set: cannot read RetroArch log %s: %s", log_path, exc)
        return None
    return arcade_set_problem(raw.decode("utf-8", errors="replace"))


# -- a 3DS file the core could not open (issue 1392) ------------------------

#: What Azahar says, as a RetroArch message and in its own log, when it cannot
#: open the game: an encrypted dump, or a file that is not a 3DS game. Its
#: wordings, read from the core; only ever looked for in a 3DS launch's log.
#: Its generic lines ("Failed to load ROM!", "Failed to determine system
#: mode!") are left out: they may have another cause.
DUMP_PROBLEM_RE = re.compile(
    r"must be decrypted before"
    r"|Failed to load ROM metadata"
    r"|ROM format is not supported"
    r"|Failed to obtain loader for"
)

DUMP_PROBLEM_KEY = "launch_failure.needs_decrypted_dump"


def read_dump_problem_key(log_path, limit=HEAD_LIMIT_BYTES):
    """The i18n key for a 3DS file the core could not open, or ``None``.

    Never raises: a log we cannot read has nothing to say.
    """
    if not log_path:
        return None
    try:
        with open(log_path, "rb") as handle:
            raw = handle.read(limit)
    except OSError as exc:
        logger.debug("3DS launch: cannot read RetroArch log %s: %s", log_path, exc)
        return None
    if DUMP_PROBLEM_RE.search(raw.decode("utf-8", errors="replace")):
        return DUMP_PROBLEM_KEY
    return None


# -- the volume a game ended at (issue 939) --------------------------------
#
# OpenEmux launches RetroArch with config_save_on_exit off, so a user's own
# retroarch.cfg is never written -- and nothing RetroArch changes at runtime
# survives the game either. The volume is the one change a player notices:
# turned down during a game, it was back at full on the next. Every volume
# change made from the bar's buttons, the hotkeys or VOLUME_UP/VOLUME_DOWN on
# the command channel goes through RetroArch's command_event_set_volume, which
# logs the new value; the last such line is where the game ended. (The slider
# in RetroArch's own menu sets the volume without logging it, so that one is
# not carried over.)

#: RetroArch's own limits for audio_volume (command_event_set_volume).
VOLUME_MIN_DB = -80.0
VOLUME_MAX_DB = 12.0

#: ``[INFO] [Audio] Audio volume: -3.0 dB.`` -- the label is RetroArch's
#: translated MSG_AUDIO_VOLUME, so only the shape around it is matched.
VOLUME_LINE_RE = re.compile(r"\[Audio\] .*: (-?\d+(?:[.,]\d+)?) dB\.\s*$")


def clamp_volume_db(value):
    """``value`` inside the range RetroArch itself accepts."""
    return max(VOLUME_MIN_DB, min(VOLUME_MAX_DB, float(value)))


def _volume_from_line(line):
    # The cheap test first: a long session's log is mostly other lines.
    if "dB." not in line:
        return None
    match = VOLUME_LINE_RE.search(line)
    if not match:
        return None
    return clamp_volume_db(match.group(1).replace(",", "."))


def last_volume_db(lines):
    """The volume, in dB, of the last volume change among ``lines``.

    ``None`` when the game never changed it: then there is nothing new to
    remember, and whatever was remembered before still stands.
    """
    volume = None
    for line in lines:
        found = _volume_from_line(line)
        if found is not None:
            volume = found
    return volume


def read_last_volume_db(log_path):
    """:func:`last_volume_db` for a finished launch log.

    Read line by line: a long session under --verbose is easily megabytes.
    Never raises: a log we cannot read has no volume to give.
    """
    if not log_path:
        return None
    try:
        with open(log_path, "r", encoding="utf-8", errors="replace") as handle:
            return last_volume_db(handle)
    except OSError as exc:
        logger.debug("volume: cannot read RetroArch log %s: %s", log_path, exc)
        return None
