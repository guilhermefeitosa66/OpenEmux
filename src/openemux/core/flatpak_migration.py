"""Bring a Flatpak user's files over from Flathub's RetroArch, once (issue 1558).

Until issue 1558 the OpenEmux Flatpak played games in ``org.libretro.RetroArch``
from Flathub, on the host. Now it bundles RetroArch and runs it in its own
sandbox, where RetroArch keeps its data in the sandbox's
``$XDG_CONFIG_HOME/retroarch`` (``paths.flatpak_retroarch_dir``). A user who
played before has files in the old RetroArch's folder,
``~/.var/app/org.libretro.RetroArch/config/retroarch``, that the new one would
never see. The first start of the new Flatpak copies them:

* ``system/``: BIOS files the user put there, Dolphin's ``Sys`` and the
  GameCube IPL OpenEmux placed there for a launch;
* ``saves/`` and ``states/``: only there when the user changed RetroArch's
  defaults; OpenEmux's own saves sit beside the ROMs and its states under
  ``~/.openemux/states``, which nothing here touches;
* ``config/``: core options and remaps set in RetroArch's menu.

Not ``retroarch.cfg`` (it names paths inside the other sandbox and drivers set
up for it; every launch hands RetroArch what it needs), not ``cores/`` (built
against another runtime: the updater downloads them again), not shaders or
assets (OpenEmux downloads its own).

**Copied, never moved.** The old folder is mounted read only
(``--filesystem=~/.var/app/org.libretro.RetroArch:ro``) and nothing here
writes to it. A file already at the destination is kept as it is, and each
copy goes to a short temporary name beside its target first, so a full disk
never leaves half a file under a real name. Symbolic links are skipped, never
followed. A folder or a file that cannot be read, or one file that cannot be
written, is skipped and the rest goes on. A full disk stops the copy: what was
copied stays, and the next start copies the rest. A run that left something
behind is tried again at the next start, :data:`MAX_ATTEMPTS` runs in all.

The ``.cfg`` overrides under ``config/`` (per core, per content folder, per
game) lose their ``*_directory`` lines on the way: those point inside the old
sandbox, now read only, and the bundled RetroArch would follow them there.
No GTK.
"""

import errno
import logging
import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

#: The Flathub RetroArch's data folder, under the user's real home.
LEGACY_RELATIVE = Path(".var/app/org.libretro.RetroArch/config/retroarch")

#: The folders copied, in this order.
FOLDERS = ("system", "saves", "states", "config")

#: What :func:`migrate` found. The first three are final: the step is not run
#: again. The others leave it owed, so the next start tries again.
COPIED = "copied"  # at least one file came over (or all were already there)
NOTHING = "nothing"  # no old folder, or nothing of these folders in it
UNREADABLE = "unreadable"  # the old folder is there, and it cannot be read
NO_SPACE = "no_space"  # the disk filled up: what was copied stays
FAILED = "failed"  # some other write error

FINAL_STATUSES = frozenset({COPIED, NOTHING, UNREADABLE})

#: Runs of the step in all, the first one included, before a status that is
#: not final is left as it is: a file that fails every time must not bring the
#: first-boot window back at every start.
MAX_ATTEMPTS = 3

#: Name of the temporary file a copy is written to before its rename: short
#: and fixed, so a long file name cannot make it too long.
PARTIAL_PREFIX = ".oe-"
PARTIAL_SUFFIX = ".partial"

#: A ``*_directory`` line of a RetroArch ``.cfg`` (``system_directory = "…"``).
_DIRECTORY_LINE = re.compile(rb"^\s*[A-Za-z0-9_]+_directory\s*=")


def gave_up(state):
    """Whether a stored state that is not final will not be retried any more."""
    return (
        bool(state)
        and state.get("status") not in FINAL_STATUSES
        and int(state.get("attempts") or 0) >= MAX_ATTEMPTS
    )


@dataclass
class MigrationResult:
    status: str
    #: Files copied, per folder of :data:`FOLDERS` that had any.
    copied: dict = field(default_factory=dict)
    #: Files left alone because the destination already had them.
    kept: int = 0
    #: Files and folders skipped because they could not be read or written.
    skipped: int = 0
    error: str = ""

    @property
    def total(self):
        return sum(self.copied.values())

    def to_state(self):
        """The shape stored in ``config.yaml`` (``setup.flatpak_retroarch_migration``)."""
        return {
            "status": self.status,
            "copied": dict(self.copied),
            "kept": self.kept,
            "skipped": self.skipped,
            "error": self.error,
        }


def legacy_dir(real_home):
    """The Flathub RetroArch's folder under ``real_home``."""
    return Path(real_home) / LEGACY_RELATIVE


def _files(folder, on_unreadable):
    """Every regular file under ``folder``, as paths relative to it, sorted.

    A directory that cannot be listed, ``folder`` included, is left out and
    handed to ``on_unreadable`` with the error. Symbolic links are left out,
    file or folder: one could point anywhere on the machine.
    """
    found = []
    pending = [Path(folder)]
    while pending:
        current = pending.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    if entry.is_symlink():
                        logger.info("flatpak migration: skipped the link %s", entry.path)
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        pending.append(Path(entry.path))
                    elif entry.is_file(follow_symlinks=False):
                        found.append(Path(entry.path).relative_to(folder))
        except OSError as exc:
            on_unreadable(current, exc)
    return sorted(found)


def _without_directories(source):
    """``source``'s bytes without its ``*_directory`` lines."""
    lines = Path(source).read_bytes().splitlines(keepends=True)
    return b"".join(line for line in lines if not _DIRECTORY_LINE.match(line))


def _copy_one(source, target, strip_directories=False):
    """Copy ``source`` to ``target`` through a temporary file beside it."""
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(prefix=PARTIAL_PREFIX, suffix=PARTIAL_SUFFIX, dir=target.parent)
    os.close(handle)
    partial = Path(name)
    try:
        if strip_directories:
            partial.write_bytes(_without_directories(source))
            shutil.copystat(source, partial)
        else:
            shutil.copy2(source, partial)
        os.replace(partial, target)
    except BaseException:
        try:
            partial.unlink()
        except OSError:
            pass
        raise


def migrate(source, destination):
    """Copy :data:`FOLDERS` from ``source`` into ``destination``. Never raises ``OSError``.

    ``source`` is the old RetroArch folder (:func:`legacy_dir`), ``destination``
    the bundled RetroArch's (``paths.flatpak_retroarch_dir``).
    """
    source = Path(source)
    destination = Path(destination)
    try:
        if not source.is_dir():
            return MigrationResult(NOTHING)
        os.listdir(source)
    except OSError as exc:
        logger.warning("flatpak migration: cannot read %s: %s", source, exc)
        return MigrationResult(UNREADABLE, error=str(exc))

    result = MigrationResult(NOTHING)
    seen_any = False

    def _unreadable(path, exc):
        logger.warning("flatpak migration: cannot read %s: %s", path, exc)
        result.skipped += 1

    write_errors = []
    for name in FOLDERS:
        folder = source / name
        if folder.is_symlink() or not folder.is_dir():
            continue
        for relative in _files(folder, _unreadable):
            seen_any = True
            target = destination / name / relative
            if target.exists() or target.is_symlink():
                result.kept += 1
                continue
            strip = name == "config" and relative.suffix == ".cfg"
            try:
                _copy_one(folder / relative, target, strip_directories=strip)
            except OSError as exc:
                if exc.errno == errno.ENOSPC:
                    logger.warning("flatpak migration: stopped at %s: %s", target, exc)
                    result.status = NO_SPACE
                    result.error = str(exc)
                    return result
                if exc.errno in (errno.EACCES, errno.EPERM) and not os.access(folder / relative, os.R_OK):
                    # One file the sandbox may not read: skipped, as nothing to retry.
                    _unreadable(folder / relative, exc)
                    continue
                # One file that cannot be written: skipped, the rest goes on,
                # and the next start tries it again.
                logger.warning("flatpak migration: could not write %s: %s", target, exc)
                result.skipped += 1
                write_errors.append(str(exc))
                continue
            result.copied[name] = result.copied.get(name, 0) + 1
    if write_errors:
        result.status = FAILED
        result.error = write_errors[0]
        logger.warning(
            "flatpak migration: %d file(s) not written, copied=%s", len(write_errors), result.copied
        )
        return result
    if seen_any:
        result.status = COPIED
    logger.info(
        "flatpak migration: %s from %s to %s: copied=%s kept=%d skipped=%d",
        result.status, source, destination, result.copied, result.kept, result.skipped,
    )
    return result
