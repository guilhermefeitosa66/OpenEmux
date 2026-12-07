"""Screenshots taken in game (issue 1133).

The launcher points ``screenshot_directory`` at OpenEmux's own per-console
tree (``~/.openemux/screenshots/<CONSOLE>/``) and keeps RetroArch's automatic
file names, so a screenshot is a file named after its game:

    <rom-stem>-YYMMDD-HHMMSS.png

The stem is the content file's name without its extension, the same key the
save states use (``save_states.rom_state_stem``). It may hold dashes of its
own, so the date is matched from the end.

Pure and widget-free, one test file: the repo's core-module convention.
"""

import logging
import re
from pathlib import Path

from openemux.core.save_states import rom_state_stem

logger = logging.getLogger(__name__)

_SHOT_NAME_RE = re.compile(r"^(?P<stem>.+)-\d{6}-\d{6}\.png$", re.IGNORECASE)


class Screenshot:
    """One screenshot on disk: its file, the game it belongs to, its date."""

    def __init__(self, path, stem, mtime):
        self.path = Path(path)
        self.stem = stem
        self.mtime = mtime


def stem_of(name):
    """The game stem a screenshot file name carries, or None for any other file."""
    match = _SHOT_NAME_RE.match(name)
    return match.group("stem") if match else None


def _shots_in(directory):
    """Every screenshot directly in ``directory``; nothing when it cannot be listed."""
    try:
        entries = list(Path(directory).iterdir())
    except OSError as exc:
        logger.debug("screenshots: cannot list %s: %s", directory, exc)
        return []
    shots = []
    for path in entries:
        stem = stem_of(path.name)
        if stem is None:
            continue
        try:
            if not path.is_file():
                continue
            mtime = path.stat().st_mtime
        except OSError:
            continue
        shots.append(Screenshot(path, stem, mtime))
    return shots


def _newest_first(shots):
    return sorted(shots, key=lambda shot: (shot.mtime, shot.path.name), reverse=True)


def list_console(shots_dir):
    """``{stem: [screenshots, newest first]}`` for one console's folder."""
    grouped = {}
    for shot in _shots_in(shots_dir):
        grouped.setdefault(shot.stem, []).append(shot)
    return {stem: _newest_first(shots) for stem, shots in grouped.items()}


def list_screenshots(shots_dir, rom_path):
    """The screenshots of ``rom_path``, newest first."""
    stem = rom_state_stem(rom_path)
    return _newest_first(shot for shot in _shots_in(shots_dir) if shot.stem == stem)


def rename_screenshots(shots_dir, old_stem, new_stem):
    """Rename every screenshot of ``old_stem`` to ``new_stem``; how many moved.

    Follows the ROM rename (#134), like the save states. A target that already
    exists is never overwritten.
    """
    if old_stem == new_stem:
        return 0
    moved = 0
    for shot in _shots_in(shots_dir):
        if shot.stem != old_stem:
            continue
        target = shot.path.with_name(f"{new_stem}{shot.path.name[len(old_stem):]}")
        if target.exists():
            logger.warning("screenshot rename skipped, target exists: %s -> %s", shot.path, target)
            continue
        try:
            shot.path.rename(target)
            moved += 1
        except OSError as exc:
            logger.warning("screenshot rename failed: path=%s error=%s", shot.path, exc)
    return moved


def delete_screenshot(shot, remove):
    """Remove one screenshot with ``remove`` (the trash); True when it went."""
    return bool(remove(shot.path))
