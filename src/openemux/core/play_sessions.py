"""When each game was played and for how long, one entry per session.

:mod:`openemux.core.play_history` keeps totals, which cannot say how much was
played in a given week. This log keeps what a total loses (issue 1457): the
start and the length of every session, in its own JSON file keyed by ROM path::

    {"/roms/SFC/Example.sfc": {"console": "SFC", "sessions": [[1798000000, 2710]]}}

Starts are epoch seconds, lengths whole seconds. The file stays on this
device: nothing sends it, and play time that comes from an import or from
another device has no session dates, so it is never in here.

As tolerant as the play history: a log that cannot be read or written is
noted in the app's log and never stops a game.
"""

import json
import logging
from pathlib import Path

from openemux.core.atomic_write import atomic_write_text
from openemux.core.paths import from_stored_path, with_stored_keys
from openemux.core.play_history import MIN_SESSION_SECONDS, is_play_value
from openemux.core.state_recovery import quarantine_state_file

logger = logging.getLogger(__name__)


class PlaySessions:
    """The start and length of every session, persisted as JSON."""

    def __init__(self, sessions_file):
        self.sessions_file = Path(sessions_file)
        self._entries = {}
        self._load()

    # -- persistence -------------------------------------------------------
    def _load(self):
        try:
            data = json.loads(self.sessions_file.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError(f"not an object: {type(data).__name__}")
        except FileNotFoundError:
            return
        except (OSError, ValueError) as exc:
            # Nothing can rebuild the dates, so the file is kept (issue #209).
            quarantine_state_file(self.sessions_file, exc)
            return
        for path, entry in data.items():
            stored = entry.get("sessions") if isinstance(entry, dict) else None
            if not isinstance(stored, list):
                continue
            sessions = [session for session in map(_as_session, stored) if session]
            if sessions:
                self._add(from_stored_path(path), str(entry.get("console") or ""), sessions)

    def save(self):
        try:
            # On one line: an indent would put every number on its own.
            atomic_write_text(
                self.sessions_file, json.dumps(with_stored_keys(self._entries), sort_keys=True)
            )
        except OSError as exc:
            logger.info("play sessions not saved: %s", exc)

    # -- queries -----------------------------------------------------------
    def sessions(self, rom_path):
        """The game's sessions as ``(start, seconds)``, oldest first."""
        entry = self._entries.get(str(rom_path))
        return [tuple(session) for session in entry["sessions"]] if entry else []

    def console(self, rom_path):
        """The console the game was played on; empty for a game not in the log."""
        entry = self._entries.get(str(rom_path))
        return entry["console"] if entry else ""

    def paths(self):
        """Every game with a session."""
        return list(self._entries)

    def all_sessions(self):
        """Every session of every game, as ``(path, console, start, seconds)``."""
        for path, entry in self._entries.items():
            for start, seconds in entry["sessions"]:
                yield path, entry["console"], start, seconds

    # -- updates -----------------------------------------------------------
    def record(self, rom_path, console, started, seconds):
        """Add a session that has ended, if it is long enough to count.

        The same minimum as ``PlayHistory.record_play_time``, so a session is
        in the log exactly when it is in the total.
        """
        if seconds < MIN_SESSION_SECONDS:
            return
        self._add(str(rom_path), console, [[int(started), int(seconds)]])
        self.save()

    def forget(self, rom_path):
        """Drop a deleted game's sessions."""
        if self._entries.pop(str(rom_path), None) is not None:
            self.save()

    def clear(self):
        """Drop every session. The totals in the play history are not touched."""
        self._entries = {}
        self.save()

    def repath(self, console, old_path, new_path):
        """Follow a game to its new path, joining any sessions already there."""
        entry = self._entries.pop(str(old_path), None)
        if entry is None:
            return
        self._add(str(new_path), console, entry["sessions"])
        self.save()

    def _add(self, path, console, sessions):
        entry = self._entries.setdefault(path, {"console": console, "sessions": []})
        entry["console"] = console
        entry["sessions"] = sorted(entry["sessions"] + sessions)


def _as_session(value):
    """A stored ``[start, seconds]`` pair, or None for anything else."""
    try:
        start, seconds = value
        start, seconds = int(start), int(seconds)
    except (TypeError, ValueError, OverflowError):
        return None
    if seconds < MIN_SESSION_SECONDS or not (is_play_value(start) and is_play_value(seconds)):
        return None
    return [start, seconds]
