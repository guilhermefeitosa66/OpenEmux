"""What an import would change, writing it, and undoing it (issue 1173).

The preview and the write are one computation: :func:`build_plan` reads the
old setups and the library and works out every change, writing nothing;
:func:`apply_plan` writes the kinds the user kept switched on and returns a
journal; :func:`undo` reverts what that journal says the import wrote.

The merge rules make the import safe to run again:

* play time and play count take the larger value, never the sum
  (:func:`merge_play_seconds`): RetroArch logs play time by default and
  OpenEmux launches RetroArch with the user's own ``retroarch.cfg``, so its
  logs likely hold the sessions played from OpenEmux already;
* last played takes the latest date;
* favorites are only added;
* a rating and the game info fill empty fields only, so what the user
  typed is never changed;
* a cover is copied only for a game that has none.

Undo reverts a value only while it is still the one the import wrote: a
game played or edited since keeps the newer value.
"""

import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path

from openemux.core import scraper
from openemux.core.atomic_write import atomic_write_text
from openemux.core.game_metadata import clean_value
from openemux.core.setup_import.matching import LibraryIndex
from openemux.core.systems import SYSTEM_IDS

logger = logging.getLogger(__name__)

KIND_PLAY = "play"
KIND_FAVORITES = "favorites"
KIND_INFO = "info"
KIND_COVERS = "covers"
KINDS = (KIND_PLAY, KIND_FAVORITES, KIND_INFO, KIND_COVERS)

#: The kinds switched on in the preview before the user touches anything.
#: Covers too: one is only ever copied where none exists (open question 4).
DEFAULT_KINDS = KINDS

PLAY_FIELDS = ("last_played", "play_count", "play_seconds")

JOURNAL_FILENAME = "setup_import_undo.json"


def merge_play_seconds(current, imported):
    """A game's play time after an import: the larger of the two.

    The one place to change if the maintainer prefers the sum (issue 1173,
    open question 1).
    """
    return max(current, imported)


_MERGE = {
    "play_seconds": merge_play_seconds,
    "play_count": max,
    "last_played": max,
}


@dataclass
class GameChange:
    """What an import would change for one game."""

    game: dict
    play: dict = field(default_factory=dict)
    favorite: bool = False
    fields: dict = field(default_factory=dict)
    cover: str = None

    def kinds(self):
        found = set()
        if self.play:
            found.add(KIND_PLAY)
        if self.favorite:
            found.add(KIND_FAVORITES)
        if self.fields:
            found.add(KIND_INFO)
        if self.cover:
            found.add(KIND_COVERS)
        return found


@dataclass
class Plan:
    """The preview: what was found, what matched and what would change."""

    found: int = 0
    matched: int = 0
    changes: list = field(default_factory=list)
    unmatched: list = field(default_factory=list)

    def count(self, kind):
        """How many games the import would change for ``kind``."""
        return sum(1 for change in self.changes if kind in change.kinds())

    def has_changes(self, kinds=KINDS):
        return any(self.count(kind) for kind in kinds)


def library_games(playlist_manager):
    """Every game in the library, as the console pages list them."""
    games = []
    for console in SYSTEM_IDS:
        if playlist_manager.playlist_exists(console):
            games.extend(playlist_manager.load_playlist(console))
    return games


def collect_entries(setups):
    """Every entry of every setup, the empty ones left out."""
    entries = []
    for setup in setups:
        entries.extend(entry for entry in setup.collect() if entry.has_data())
    return entries


def _match_all(entries, index):
    matched = {}
    unmatched = []
    claimed = set()
    later = []
    for entry in entries:
        game, reason = index.match(entry, use_crc=False)
        if game is None:
            later.append((entry, reason))
            continue
        claimed.add(game["path"])
        matched.setdefault(game["path"], (game, []))[1].append(entry)
    for entry, reason in later:
        game = None
        if entry.crc32:
            game, reason = index.match(entry, claimed=claimed)
        if game is None:
            unmatched.append((entry, reason))
            continue
        claimed.add(game["path"])
        matched.setdefault(game["path"], (game, []))[1].append(entry)
    return matched, unmatched


def _combined(entries):
    """One entry's worth of data out of every entry that matched a game."""
    play = {
        "play_seconds": max(entry.play_seconds for entry in entries),
        "play_count": max(entry.play_count for entry in entries),
        "last_played": max(entry.last_played for entry in entries),
    }
    fields = {}
    for entry in entries:
        values = dict(entry.fields)
        if entry.rating:
            values["rating"] = entry.rating
        for name, value in values.items():
            fields.setdefault(name, value)
    cover = next((entry.cover for entry in entries if entry.cover), None)
    return play, any(entry.favorite for entry in entries), fields, cover


def build_plan(entries, games, roms_dir, play_history, metadata, favorites, has_cover, crc=None):
    """Work out the import without writing anything.

    ``favorites`` is the set of favorite paths; ``has_cover(game)`` says
    whether a game already has a cover. ``crc`` replaces the CRC32 reader,
    for tests.
    """
    index = LibraryIndex(games, roms_dir, crc)
    matched, unmatched = _match_all(entries, index)
    plan = Plan(found=len(matched) + len(unmatched), matched=len(matched), unmatched=unmatched)
    for path, (game, found) in matched.items():
        imported, favorite, fields, cover = _combined(found)
        change = GameChange(game)
        current = play_history.entry(path)
        for name in PLAY_FIELDS:
            value = _MERGE[name](current[name], imported[name])
            if value != current[name]:
                change.play[name] = value
        for name, value in fields.items():
            value = clean_value(name, value)
            if value and not metadata.value(path, name):
                change.fields[name] = value
        change.favorite = favorite and path not in favorites
        if cover and not has_cover(game):
            change.cover = cover
        if change.kinds():
            plan.changes.append(change)
    plan.changes.sort(key=lambda change: change.game["path"])
    logger.info(
        "setup import planned: found=%d matched=%d unmatched=%d changes=%d",
        plan.found, plan.matched, len(plan.unmatched), len(plan.changes),
    )
    return plan


def apply_plan(plan, kinds, play_history, metadata, playlist_manager, roms_dir,
               save_art=scraper.save_local_art, has_cover=None):
    """Write the plan's changes of ``kinds``; returns the undo journal.

    The library may have moved on since the preview (a game played, a cover
    synced, a favorite set), so every change is merged again with what is
    there now: the preview's values never overwrite newer ones, and the
    journal only lists what this import really changed. ``has_cover(game)``
    is the same check :func:`build_plan` was given.
    """
    kinds = set(kinds)
    journal = {
        "at": time.time(), "play": {}, "fields": {}, "favorites": [], "covers": [],
        "cover_stamps": {},
    }
    if KIND_PLAY in kinds:
        changes = {}
        for change in plan.changes:
            if not change.play:
                continue
            path = change.game["path"]
            old = play_history.entry(path)
            merged = {
                name: _MERGE[name](old[name], value) for name, value in change.play.items()
            }
            merged = {name: value for name, value in merged.items() if value != old[name]}
            if not merged:
                continue
            changes[path] = merged
            journal["play"][path] = {name: [old[name], value] for name, value in merged.items()}
        play_history.update_many(changes)
    if KIND_INFO in kinds:
        changes = {c.game["path"]: dict(c.fields) for c in plan.changes if c.fields}
        written = set(metadata.update_many(changes))
        for path, fields in changes.items():
            if path in written:
                journal["fields"][path] = fields
    if KIND_FAVORITES in kinds:
        already = set(playlist_manager.list_favorite_paths())
        paths = [c.game["path"] for c in plan.changes if c.favorite and c.game["path"] not in already]
        if paths:
            playlist_manager.set_favorites(paths, True)
            journal["favorites"] = sorted(paths)
    if KIND_COVERS in kinds:
        for change in plan.changes:
            if not change.cover:
                continue
            game = change.game
            if has_cover is not None and has_cover(game):
                continue
            try:
                target = save_art(roms_dir, game["console"], game["name"], change.cover)
            except (OSError, ValueError) as exc:
                logger.info("setup import cover skipped: path=%s error=%s", game["path"], exc)
                continue
            journal["covers"].append(str(target))
            stamp = cover_stamp(target)
            if stamp is not None:
                journal["cover_stamps"][str(target)] = stamp
    logger.info(
        "setup import applied: play=%d info=%d favorites=%d covers=%d",
        len(journal["play"]), len(journal["fields"]),
        len(journal["favorites"]), len(journal["covers"]),
    )
    return journal


def cover_stamp(path):
    """``[size, mtime_ns]`` of a cover the import copied, or None when it is
    gone: undo deletes a cover only while it is still that file."""
    try:
        stat = Path(path).stat()
    except OSError:
        return None
    return [stat.st_size, stat.st_mtime_ns]


def journal_counts(journal):
    """``{kind: games}`` of what an import wrote."""
    journal = journal or {}
    return {
        KIND_PLAY: len(journal.get("play") or {}),
        KIND_FAVORITES: len(journal.get("favorites") or []),
        KIND_INFO: len(journal.get("fields") or {}),
        KIND_COVERS: len(journal.get("covers") or []),
    }


def undo(journal, play_history, metadata, playlist_manager):
    """Revert what ``journal`` says an import wrote, where it still stands."""
    play = {}
    for path, fields in (journal.get("play") or {}).items():
        current = play_history.entry(path)
        reverted = {
            name: pair[0]
            for name, pair in fields.items()
            if name in current and current[name] == pair[1]
        }
        if reverted:
            play[path] = reverted
    play_history.update_many(play)
    fields = {}
    for path, values in (journal.get("fields") or {}).items():
        reverted = {
            name: "" for name, value in values.items() if metadata.value(path, name) == value
        }
        if reverted:
            fields[path] = reverted
    metadata.update_many(fields)
    favorites = journal.get("favorites") or []
    if favorites:
        playlist_manager.set_favorites(favorites, False)
    stamps = journal.get("cover_stamps") or {}
    for cover in journal.get("covers") or []:
        if cover in stamps and cover_stamp(cover) != stamps[cover]:
            # Replaced since the import (a cover the user picked): theirs stays.
            logger.info("setup import undo: cover changed since, kept: path=%s", cover)
            continue
        try:
            Path(cover).unlink()
        except OSError as exc:
            logger.info("setup import undo: cover not removed: path=%s error=%s", cover, exc)
    scraper.forget_art_index()
    logger.info("setup import undone")


def save_journal(path, journal):
    try:
        atomic_write_text(Path(path), json.dumps(journal, indent=1, sort_keys=True))
    except OSError as exc:
        logger.info("setup import journal not saved: %s", exc)


def load_journal(path):
    """The last import's journal, or None."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if _journal_is_sound(data) else None


_JOURNAL_SHAPE = {
    "play": dict, "fields": dict, "favorites": list, "covers": list, "cover_stamps": dict,
}


def _journal_is_sound(data):
    """Whether a journal read back has the shape :func:`apply_plan` writes:
    a damaged file must not break Settings or the undo."""
    if not isinstance(data, dict):
        return False
    at = data.get("at", 0)
    if isinstance(at, bool) or not isinstance(at, (int, float)):
        return False
    return all(
        isinstance(data.get(key, kind()), kind) for key, kind in _JOURNAL_SHAPE.items()
    )


def clear_journal(path):
    try:
        Path(path).unlink()
    except FileNotFoundError:
        pass
    except OSError as exc:
        logger.info("setup import journal not removed: %s", exc)
