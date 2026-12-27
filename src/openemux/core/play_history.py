"""When each game was last played, so the library can sort by it.

A ROM entry is derived from the filesystem on every scan, so it has nowhere to
carry this: it lives in its own JSON file keyed by ROM path.

Deliberately tolerant. A history that cannot be read or written is not worth an
error in front of the user -- the library just falls back to sorting the games
it can, so every failure path here degrades to "no history" instead of raising.
"""

import json
import logging
import time
from pathlib import Path

from openemux.core.atomic_write import atomic_write_text
from openemux.core.paths import from_stored_path, store_path, with_stored_keys
from openemux.core.state_recovery import quarantine_state_file

logger = logging.getLogger(__name__)

#: Written next to config.yaml, like the playlists and input profiles. The
#: default is only for a caller with no ConfigManager to ask; the app passes
#: ``config.get_play_history_file()``, so a manager pointed at a throwaway
#: directory keeps its history there (issue #239).
DEFAULT_HISTORY_FILE = store_path("play_history")

#: How many games the "Recently played" page shows: a short "pick up where
#: you left off" list, not the whole history (issue 942). Only the page is
#: capped -- every game's play count and play time stay recorded.
RECENT_LIMIT = 12

#: A session shorter than this adds nothing: the game never really ran.
MIN_SESSION_SECONDS = 1.0

#: The largest date, play time or play count taken as real: far beyond any
#: real one, and still a date every system can write.
MAX_PLAY_VALUE = 2**33


def is_play_value(number):
    """Whether ``number`` can be a date, a play time or a play count.

    A damaged file can hold one that cannot (issue 1490): JSON reads
    ``1e999`` as infinity, and infinity and NaN break every page that turns
    them into text.
    """
    return 0 <= number <= MAX_PLAY_VALUE


class PlayHistory:
    """Last-played timestamps and play counts, persisted as JSON."""

    def __init__(self, history_file=DEFAULT_HISTORY_FILE, clock=time.time):
        self.history_file = Path(history_file)
        self._clock = clock
        self._entries = self._load()

    # -- persistence -------------------------------------------------------
    def _load(self):
        try:
            with open(self.history_file, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            if not isinstance(data, dict):
                raise ValueError(f"not an object: {type(data).__name__}")
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            # "Recently played" is rebuilt by playing again, but only the
            # file knows what was played before -- keep it (issue #209).
            quarantine_state_file(self.history_file, exc)
            return {}
        entries = {}
        for path, raw in data.items():
            if not isinstance(raw, dict):
                continue
            entry = {
                "last_played": _as_float(raw.get("last_played")),
                "play_count": _as_int(raw.get("play_count")),
                # Seconds played across every session (issue 910); a
                # history from before it reads as never timed.
                "play_seconds": _as_float(raw.get("play_seconds")),
            }
            # With nothing left that makes sense, the game was never played.
            if any(entry.values()):
                entries[from_stored_path(str(path))] = entry
        return entries

    def save(self):
        try:
            atomic_write_text(
                self.history_file,
                json.dumps(with_stored_keys(self._entries), indent=2, sort_keys=True),
            )
        except OSError as exc:
            logger.info("play history not saved: %s", exc)

    # -- queries -----------------------------------------------------------
    def last_played(self, rom_path):
        """Epoch seconds of the last launch; 0.0 for a game never played."""
        entry = self._entries.get(str(rom_path))
        return entry["last_played"] if entry else 0.0

    def play_count(self, rom_path):
        entry = self._entries.get(str(rom_path))
        return entry["play_count"] if entry else 0

    def play_seconds(self, rom_path):
        """Seconds played across every session; 0.0 for a game never timed."""
        entry = self._entries.get(str(rom_path))
        return entry.get("play_seconds", 0.0) if entry else 0.0

    def has_history(self):
        return bool(self._entries)

    def recent(self, limit=None):
        """The ROM paths played, most recent first; the last ``limit`` if given.

        The page caps *after* resolving the paths to library entries, so a
        game whose file is gone does not leave it one short (issue 942); it
        asks for the whole order and keeps the first ``RECENT_LIMIT``.
        """
        played = [
            (entry["last_played"], path)
            for path, entry in self._entries.items()
            if entry["last_played"] > 0
        ]
        played.sort(reverse=True)
        if limit is not None:
            played = played[:limit]
        return [path for _stamp, path in played]

    # -- updates -----------------------------------------------------------
    def record_launch(self, rom_path):
        """Stamp a launch and persist it. Returns the timestamp written."""
        key = str(rom_path)
        now = float(self._clock())
        entry = self._entries.setdefault(
            key, {"last_played": 0.0, "play_count": 0, "play_seconds": 0.0}
        )
        entry["last_played"] = now
        entry["play_count"] += 1
        self.save()
        return now

    def record_play_time(self, rom_path, seconds):
        """Add a session's length to the game's play time (issue 910).

        Called when the game ends with how long the process ran; a session
        that died at once adds nothing worth counting.
        """
        key = str(rom_path)
        seconds = max(0.0, float(seconds or 0.0))
        if seconds < MIN_SESSION_SECONDS:
            return self.play_seconds(key)
        entry = self._entries.setdefault(
            key, {"last_played": 0.0, "play_count": 0, "play_seconds": 0.0}
        )
        entry["play_seconds"] = entry.get("play_seconds", 0.0) + seconds
        self.save()
        return entry["play_seconds"]

    def entry(self, rom_path):
        """A copy of a game's ``last_played``, ``play_count`` and
        ``play_seconds``; all zero for a game never played."""
        entry = self._entries.get(str(rom_path)) or {}
        return {
            "last_played": entry.get("last_played", 0.0),
            "play_count": entry.get("play_count", 0),
            "play_seconds": entry.get("play_seconds", 0.0),
        }

    def update_many(self, changes_by_path):
        """Set some fields of many games in one write (issue 1173).

        ``changes_by_path`` is ``{path: {field: value}}`` with the fields of
        :meth:`entry`; other keys are ignored, and a value that makes no sense
        leaves the field as it is. A game left with nothing played is dropped.
        Returns the paths that changed.
        """
        changed = []
        for path, fields in changes_by_path.items():
            key = str(path)
            entry = self.entry(key)
            before = dict(entry)
            for field, value in (fields or {}).items():
                if field == "play_count":
                    entry[field] = _as_int(value, entry[field])
                elif field in entry:
                    entry[field] = _as_float(value, entry[field])
            if entry == before:
                continue
            changed.append(key)
            if any(entry.values()):
                self._entries[key] = entry
            else:
                self._entries.pop(key, None)
        if changed:
            self.save()
        return changed

    def forget(self, rom_path):
        """Drop a ROM's history (the file was deleted)."""
        if self._entries.pop(str(rom_path), None) is not None:
            self.save()

    def paths(self):
        """Every game with a recorded launch or play time (issue 1209)."""
        return list(self._entries)

    def repath(self, old_path, new_path):
        """Follow a renamed ROM, so its history is not orphaned by the rename."""
        entry = self._entries.pop(str(old_path), None)
        if entry is None:
            return
        self._entries[str(new_path)] = entry
        self.save()


def _as_float(value, default=0.0):
    """``value`` as a date or a play time, ``default`` when it cannot be one."""
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return number if is_play_value(number) else default


def format_play_time(seconds):
    """``"1 h 20 min"``, ``"12 min"`` or ``"under a minute"``-style parts.

    Returns ``(hours, minutes)`` so the caller can pick its own translated
    wording; both zero for anything under a minute.
    """
    total = int(max(0.0, float(seconds or 0.0)) // 60)
    return total // 60, total % 60


def _as_int(value, default=0):
    """``value`` as a play count, ``default`` when it cannot be one."""
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return number if is_play_value(number) else default
