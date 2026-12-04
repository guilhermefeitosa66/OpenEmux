"""What the library knows about RetroAchievements, kept on disk (issue 1026).

The library never asks the network while drawing: a card reads this cache,
and a background refresh (:mod:`openemux.core.achievements_sync`) fills it.
One JSON file, ``~/.openemux/achievements.json``:

* ``roms`` -- each ROM's RetroAchievements hash, with the ``(mtime, size)``
  it was computed for, so a library is hashed once;
* ``index`` -- per RetroAchievements console, the hashes of its games with
  achievements (``{md5: game_id}``) and each game's achievement count, from
  ``API_GetGameList``: public data, kept for days;
* ``games`` -- the user's progress per game, from
  ``API_GetUserCompletionProgress``;
* ``details`` -- one game's achievement list with the user's unlocks, from
  ``API_GetGameInfoAndUserProgress``, fetched when its details are opened.

``games`` and ``details`` are the account's: :meth:`clear_progress` drops them
on sign-out. Safe from two threads: the refresh writes while the UI reads.

Widget-free, one test file: the repo's core-module convention.
"""

import json
import logging
import threading
from collections import namedtuple
from pathlib import Path

from openemux.core.atomic_write import atomic_write_text
from openemux.core.paths import from_stored_path, with_stored_keys
from openemux.core.state_recovery import quarantine_state_file

logger = logging.getLogger(__name__)

#: A game's progress as the library shows it.
Progress = namedtuple("Progress", "game_id total awarded awarded_hardcore")


def _dict(value):
    return value if isinstance(value, dict) else {}


def _stamp(value):
    if isinstance(value, (list, tuple)) and len(value) == 2:
        return [value[0], value[1]]
    return None


class AchievementsCache:
    def __init__(self, cache_file):
        self.cache_file = Path(cache_file)
        self._lock = threading.RLock()
        #: Serializes the writes, so an older snapshot never lands after a
        #: newer one (a refresh and one game's refresh run on two threads).
        self._write_lock = threading.Lock()
        data = self._load()
        self._roms = {
            from_stored_path(str(path)): entry
            for path, entry in _dict(data.get("roms")).items()
            if isinstance(entry, dict)
        }
        self._index = {str(k): v for k, v in _dict(data.get("index")).items() if isinstance(v, dict)}
        self._games = {str(k): v for k, v in _dict(data.get("games")).items() if isinstance(v, dict)}
        self._details = {str(k): v for k, v in _dict(data.get("details")).items() if isinstance(v, dict)}
        self._progress_at = float(data.get("progress_at") or 0) if _is_number(data.get("progress_at")) else 0.0
        #: Bumped on every change, so a page can tell it must redraw.
        self.revision = 0
        #: Changes not written yet: a refresh writes once, when it ends.
        self._dirty = False

    # -- persistence -------------------------------------------------------
    def _load(self):
        try:
            with open(self.cache_file, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            if not isinstance(data, dict):
                raise ValueError(f"not an object: {type(data).__name__}")
            return data
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            quarantine_state_file(self.cache_file, exc)
            return {}

    def save(self):
        """Write the cache. The JSON is built outside the lock (issue 1050):
        a card reading its progress never waits on a write. Compact, since
        nobody edits it by hand and it grows with the library."""
        with self._write_lock:
            with self._lock:
                # Each entry is replaced, never changed in place, so a shallow
                # copy of every table is a consistent snapshot.
                snapshot = {
                    "roms": with_stored_keys(dict(self._roms)),
                    "index": dict(self._index),
                    "games": dict(self._games),
                    "details": dict(self._details),
                    "progress_at": self._progress_at,
                }
                self._dirty = False
            text = json.dumps(snapshot, separators=(",", ":"))
            try:
                atomic_write_text(self.cache_file, text)
            except OSError as exc:
                logger.info("achievements cache not saved: %s", exc)
                # Still to write: the next save_if_dirty tries again.
                self._dirty = True

    def save_if_dirty(self):
        """Write the changes a refresh made, once, at its end (issue 1050)."""
        if self._dirty:
            self.save()

    def _changed(self, save=True):
        self.revision += 1
        self._dirty = True
        if save:
            self.save()

    # -- hashes ------------------------------------------------------------
    def hash_for(self, rom_path, stamp):
        """``(known, hash)``: the stored hash when it was taken at ``stamp``."""
        with self._lock:
            entry = self._roms.get(str(rom_path))
            if entry is None or _stamp(entry.get("stamp")) != _stamp(stamp):
                return False, None
            value = entry.get("hash")
            return True, value if isinstance(value, str) else None

    def remember_hash(self, rom_path, console_id, stamp, value):
        """Store a ROM's hash; written to disk by the next :meth:`save`."""
        with self._lock:
            self._dirty = True
            self._roms[str(rom_path)] = {
                "console": int(console_id),
                "stamp": _stamp(stamp),
                "hash": value,
            }

    # -- the consoles' game lists --------------------------------------------
    def index_age(self, console_id, now):
        with self._lock:
            entry = self._index.get(str(console_id))
            if not entry or not _is_number(entry.get("fetched_at")):
                return None
            return now - entry["fetched_at"]

    def set_index(self, console_id, hashes, totals, now):
        with self._lock:
            self._index[str(console_id)] = {
                "fetched_at": now,
                "hashes": {str(k): int(v) for k, v in hashes.items()},
                "totals": {str(k): int(v) for k, v in totals.items()},
            }
            # Written as it arrives: a console's list is slow to fetch, rare
            # (kept for days), and lost with the app closed mid-refresh.
            self._changed()

    def game_id_for(self, rom_path):
        """The RetroAchievements game a ROM is, or None (unknown or no set)."""
        with self._lock:
            entry = self._roms.get(str(rom_path))
            if not entry or not entry.get("hash"):
                return None
            index = self._index.get(str(entry.get("console")))
            if not index:
                return None
            game_id = _dict(index.get("hashes")).get(entry["hash"])
            return int(game_id) if game_id else None

    def _catalog_total(self, console_key, game_id):
        index = self._index.get(console_key) or {}
        return _as_int(_dict(index.get("totals")).get(str(game_id)))

    # -- progress ------------------------------------------------------------
    def progress_age(self, now):
        with self._lock:
            return now - self._progress_at if self._progress_at else None

    def set_progress(self, games, now):
        with self._lock:
            self._games = {
                str(game_id): {
                    "total": _as_int(row.get("total")),
                    "awarded": _as_int(row.get("awarded")),
                    "awarded_hardcore": _as_int(row.get("awarded_hardcore")),
                }
                for game_id, row in games.items()
            }
            self._progress_at = now
            self._changed(save=False)

    def progress_for(self, rom_path):
        """The :data:`Progress` of a ROM's game, or None when it has no set."""
        with self._lock:
            game_id = self.game_id_for(rom_path)
            if game_id is None:
                return None
            key = str(game_id)
            console_key = str(self._roms[str(rom_path)].get("console"))
            detail = self._details.get(key)
            row = self._games.get(key)
            fetched = detail.get("fetched_at") if detail is not None else None
            # The newer answer wins: a refresh of the whole library after the
            # dialog was last opened knows more than the dialog's copy.
            if detail is not None and (
                row is None or (_is_number(fetched) and fetched >= self._progress_at)
            ):
                return Progress(
                    game_id,
                    _as_int(detail.get("total")),
                    _as_int(detail.get("awarded")),
                    _as_int(detail.get("awarded_hardcore")),
                )
            if row is not None:
                return Progress(
                    game_id,
                    row["total"] or self._catalog_total(console_key, game_id),
                    row["awarded"],
                    row["awarded_hardcore"],
                )
            total = self._catalog_total(console_key, game_id)
            if not total:
                return None
            return Progress(game_id, total, 0, 0)

    # -- one game's list ---------------------------------------------------------
    def details(self, game_id):
        with self._lock:
            entry = self._details.get(str(game_id))
            return dict(entry) if entry is not None else None

    def set_details(self, game_id, detail, now):
        with self._lock:
            self._details[str(game_id)] = {**detail, "fetched_at": now}
            # The game's row follows, so the card agrees with the dialog.
            self._games[str(game_id)] = {
                "total": _as_int(detail.get("total")),
                "awarded": _as_int(detail.get("awarded")),
                "awarded_hardcore": _as_int(detail.get("awarded_hardcore")),
            }
            self._changed(save=False)

    def clear_progress(self):
        """Forget the account's data (sign-out); the public index stays."""
        with self._lock:
            if not self._games and not self._details and not self._progress_at:
                return
            self._games = {}
            self._details = {}
            self._progress_at = 0.0
            self._changed()

    # -- path changes ----------------------------------------------------------
    def repath(self, old_path, new_path):
        with self._lock:
            entry = self._roms.pop(str(old_path), None)
            if entry is None:
                return
            self._roms[str(new_path)] = entry
            self._changed()

    def forget(self, rom_path):
        with self._lock:
            if self._roms.pop(str(rom_path), None) is None:
                return
            self._changed()


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _as_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0
