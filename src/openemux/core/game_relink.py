"""Find a game again after its file moved outside the app (issue 1209).

A rename or a folder move made in the file manager gives the game a new
path, and every store keyed by path (:mod:`openemux.core.game_data`) would
lose it. So the games holding the user's own data are fingerprinted, and
after a scan a game whose file is gone is matched against the files the scan
found that no store knows yet.

**The fingerprint** is the file's size and a SHA-1 of its first and last
64 KB: the same 128 KB read whatever the size, so a 4 GB disc image costs
what a cartridge costs. It only says "the file that used to be over there";
it never names a game. A zip's directory and a CHD's header SHA-1 are in
those bytes too. A sheet (``.cue``, ``.gdi``, ``.m3u``) names its tracks, so
its text changes when they are renamed: it is fingerprinted by the first file
it lists instead. The device and inode are kept as well: a rename on the same
disk keeps them, which tells the moved file from a copy of it.

**Gone** means the file is missing and the nearest folder still there sits on
the device the file was on. An unplugged drive or an unmounted share leaves
its mount point on another device (or nothing at all), so its games are only
unreachable, never gone.

**A match** is the same size and the same fingerprint. A gone game matching
exactly one new file -- or several, of which exactly one is the same inode --
is moved; anything else is ambiguous and nothing moves.

Widget-free, one test file.
"""

import hashlib
import json
import logging
import os
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path

from openemux.core import disc_sheets
from openemux.core.atomic_write import atomic_write_text
from openemux.core.paths import from_stored_path, store_path, to_stored_path
from openemux.core.state_recovery import quarantine_state_file

logger = logging.getLogger(__name__)

#: Bytes read from each end of a file for its fingerprint.
QUICK_CHUNK = 64 * 1024

#: How deep a sheet may point to another sheet (an ``.m3u`` of ``.cue``).
SHEET_DEPTH = 2


@dataclass(frozen=True)
class Fingerprint:
    """What identifies a game's file, and what the game was called then."""

    dev: int
    ino: int
    size: int
    quick: str
    stamp: str
    console: str = ""
    name: str = ""

    def same_contents(self, other):
        return self.size == other.size and self.quick == other.quick

    def same_file(self, other):
        return self.dev == other.dev and self.ino == other.ino


@dataclass(frozen=True)
class Move:
    """A game found again at a new path."""

    old_path: str
    new_path: str
    old_console: str
    new_console: str
    old_name: str
    new_name: str


@dataclass
class RelinkPlan:
    """What a scan found: the games to move, and the ones left alone."""

    moves: list = field(default_factory=list)
    #: Old paths that matched more than one file, or a file another game matched.
    ambiguous: set = field(default_factory=set)


def content_file(path, depth=SHEET_DEPTH):
    """The file whose bytes identify the game at ``path``.

    The first file a sheet lists, followed down to ``depth`` sheets; the path
    itself for anything else, or when the sheet names nothing that exists.
    """
    path = Path(path)
    if depth <= 0 or not disc_sheets.is_sheet(path):
        return path
    for name in disc_sheets.sheet_references(path) or ():
        listed = path.parent / name
        if listed.is_file():
            return content_file(listed, depth - 1)
    return path


def quick_hash(path, size):
    """SHA-1 of the size and of the first and last :data:`QUICK_CHUNK` bytes."""
    # Tells a moved file from others, never a security check.
    digest = hashlib.sha1(str(size).encode("ascii"), usedforsecurity=False)
    with open(path, "rb") as handle:
        digest.update(handle.read(QUICK_CHUNK))
        if size > QUICK_CHUNK:
            handle.seek(max(QUICK_CHUNK, size - QUICK_CHUNK))
            digest.update(handle.read(QUICK_CHUNK))
    return digest.hexdigest()


def _stamp(path, content, entry_stat, content_stat):
    """What changes when the file does: a changed stamp means a new fingerprint."""
    parts = [entry_stat.st_mtime_ns, entry_stat.st_size]
    if content != path:
        parts += [content_stat.st_mtime_ns, content_stat.st_size]
    return ":".join(str(part) for part in parts)


def fingerprint(path, console="", name="", previous=None):
    """The :class:`Fingerprint` of the game at ``path``, or None when unreadable.

    ``previous`` is the one on record: when its stamp still holds, it is
    returned as it is (console and name brought up to date) and nothing is
    read.
    """
    path = Path(path)
    try:
        content = content_file(path)
        entry_stat = path.stat()
        content_stat = entry_stat if content == path else content.stat()
        stamp = _stamp(path, content, entry_stat, content_stat)
        if previous is not None and previous.stamp == stamp:
            quick = previous.quick
        else:
            quick = quick_hash(content, content_stat.st_size)
    except OSError as exc:
        logger.info("relink fingerprint skipped: path=%s error=%s", path, exc)
        return None
    return Fingerprint(
        dev=content_stat.st_dev,
        ino=content_stat.st_ino,
        size=content_stat.st_size,
        quick=quick,
        stamp=stamp,
        console=console,
        name=name,
    )


def is_gone(path, recorded):
    """Whether the file at ``path`` was really removed, not merely unreachable.

    Missing, and the nearest folder still there is on the device the file
    was on: its disk is mounted and answering, and the file is not on it.
    """
    path = Path(path)
    try:
        if os.path.lexists(path):
            return False
        for parent in path.parents:
            if parent.is_dir():
                return parent.stat().st_dev == recorded.dev
    except OSError:
        # A drive that errors instead of answering is unreachable.
        return False
    return False


def find_moves(gone, candidates, fingerprint_of=fingerprint):
    """Match the games whose file is gone with the files nobody knows yet.

    ``gone`` maps an old path to its recorded :class:`Fingerprint`;
    ``candidates`` maps a new path to ``(console, name, size)`` as the scan
    index has it. A candidate is fingerprinted only when its size could
    match (a sheet, whose own size says nothing, whenever a sheet is gone),
    so a scan where nothing moved reads nothing.
    """
    plan = RelinkPlan()
    if not gone or not candidates:
        return plan
    sizes = set()
    sheet_gone = False
    for old_path, recorded in gone.items():
        if disc_sheets.is_sheet(Path(old_path)):
            sheet_gone = True
        else:
            sizes.add(recorded.size)

    found = {}
    for new_path, (console, name, size) in candidates.items():
        sheet = disc_sheets.is_sheet(Path(new_path))
        if (sheet and not sheet_gone) or (not sheet and size not in sizes):
            continue
        current = fingerprint_of(new_path, console, name)
        if current is not None:
            found[new_path] = current

    matches = {}
    for old_path, recorded in gone.items():
        same = [new for new, current in found.items() if recorded.same_contents(current)]
        if len(same) > 1:
            # A copy beside the moved file: the moved one kept its inode.
            same = [new for new in same if recorded.same_file(found[new])] or same
        matches[old_path] = same

    claimed = {}
    for old_path, same in matches.items():
        for new_path in same:
            claimed.setdefault(new_path, []).append(old_path)

    for old_path, same in sorted(matches.items()):
        if not same:
            continue
        if len(same) > 1 or len(claimed[same[0]]) > 1:
            plan.ambiguous.add(old_path)
            logger.info("relink ambiguous: old=%s matches=%s", old_path, sorted(same))
            continue
        new_path = same[0]
        recorded = gone[old_path]
        current = found[new_path]
        plan.moves.append(
            Move(
                old_path=old_path,
                new_path=new_path,
                old_console=recorded.console or current.console,
                new_console=current.console,
                old_name=recorded.name,
                new_name=current.name,
            )
        )
    return plan


class FingerprintStore:
    """``rom_fingerprints.json``: the fingerprint of every game worth following.

    ``{path: {dev, ino, size, quick, stamp, console, name}}``, paths in stored
    form. Tolerant like the other small stores: a file that does not parse is
    quarantined and the store starts empty, which only means the next scan
    fingerprints again.
    """

    def __init__(self, store_file=None):
        self.store_file = Path(store_file) if store_file else store_path("rom_fingerprints")
        self._lock = threading.Lock()
        self._entries = self._load()

    def _load(self):
        try:
            data = json.loads(self.store_file.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("not an object")
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            quarantine_state_file(self.store_file, exc)
            return {}
        entries = {}
        for key, value in data.items():
            try:
                entries[from_stored_path(str(key))] = Fingerprint(
                    dev=int(value["dev"]),
                    ino=int(value["ino"]),
                    size=int(value["size"]),
                    quick=str(value["quick"]),
                    stamp=str(value["stamp"]),
                    console=str(value.get("console") or ""),
                    name=str(value.get("name") or ""),
                )
            except (KeyError, TypeError, ValueError):
                continue
        return entries

    def _save(self):
        payload = {to_stored_path(path): asdict(entry) for path, entry in self._entries.items()}
        try:
            atomic_write_text(
                self.store_file, json.dumps(payload, indent=1, sort_keys=True), durable=False
            )
        except OSError as exc:
            logger.info("relink fingerprints not saved: %s", exc)

    def get(self, path):
        with self._lock:
            return self._entries.get(str(path))

    def snapshot(self):
        with self._lock:
            return dict(self._entries)

    def refresh(self, known, index):
        """Fingerprint every known game that is on disk; forget the unknown ones.

        ``known`` is the set of paths holding the user's data; ``index`` maps
        a path to ``(console, name, size)``. A known game that is not on disk
        keeps the fingerprint it had: that is what finds it again. Returns how
        many files were read.
        """
        with self._lock:
            entries = dict(self._entries)
        updated = {path: entry for path, entry in entries.items() if path in known}
        read = 0
        for path in known:
            if not os.path.isfile(path):
                continue
            previous = entries.get(path)
            console, name, _size = index.get(
                path, (previous.console if previous else "", previous.name if previous else "", 0)
            )
            current = fingerprint(path, console, name, previous=previous)
            if current is None:
                continue
            if previous is None or current.stamp != previous.stamp:
                read += 1
            updated[path] = current
        with self._lock:
            changed = updated != self._entries
            self._entries = updated
            if changed:
                self._save()
        return read

    def move(self, old_path, new_path, console="", name=""):
        """Carry a moved game's fingerprint to its new path."""
        with self._lock:
            entry = self._entries.pop(str(old_path), None)
            if entry is None:
                return
            self._entries[str(new_path)] = Fingerprint(
                entry.dev, entry.ino, entry.size, entry.quick, entry.stamp,
                console or entry.console, name or entry.name,
            )
            self._save()


def plan_relink(store, known, index):
    """The moves a scan found, then the fingerprints brought up to date.

    ``known`` is every path holding the user's data (snapshot from
    :meth:`GameData.known_paths`), ``index`` every game the scans found
    (:meth:`PlaylistManager.indexed_roms`). Matching comes first: a gone
    game's fingerprint is what finds it, and refreshing keeps it.
    """
    recorded = store.snapshot()
    gone = {
        path: entry
        for path, entry in recorded.items()
        if path in known and path not in index and is_gone(path, entry)
    }
    candidates = {path: value for path, value in index.items() if path not in known}
    plan = find_moves(gone, candidates)
    store.refresh(known, index)
    return plan
