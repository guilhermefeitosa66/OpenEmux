"""Which game of a library backup is which game here (issue 1461).

A backup names a game by its console, its path below the console folder and
its #1209 fingerprint. It is a game of this computer by the first of these
that answers:

1. the file at that same path in this computer's console folder;
2. the one game of the console with the same fingerprint;
3. the one game of the console with the same file name, for a game whose file
   is not in the backup.

A name proves nothing when the fingerprints say otherwise: a file here with
other contents is another game (:func:`is_another_game`), and gets nothing of
the one in the backup.

"The one game" is meant literally: when two games here match, or two of the
backup match the same one, nothing is guessed.

Names are compared in one Unicode form, since macOS may store an accent as a
letter of its own and Linux does not.

A game found by none of them waits (:class:`WaitingGames`): its data is kept
under the path it would have here, and the scan that finds its file gives the
data to it.

Widget-free, one test file.
"""

import json
import logging
import os
import threading
import unicodedata
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from openemux.core import disc_sheets, game_relink
from openemux.core.arcade import is_arcade
from openemux.core.atomic_write import atomic_write_text
from openemux.core.paths import from_stored_path, with_stored_keys
from openemux.core.state_recovery import quarantine_state_file

logger = logging.getLogger(__name__)

#: How a game was found.
BY_PATH = "path"
BY_FINGERPRINT = "fingerprint"
BY_NAME = "name"


@dataclass(frozen=True)
class WantedGame:
    """A game of the backup: where it would be here, and what identifies it.

    ``quick`` is empty for a game whose file could not be read when the
    backup was made. ``by_name`` allows the third rule.
    """

    target: Path
    console: str
    size: int = 0
    quick: str = ""
    by_name: bool = True


def same_name(name):
    """``name`` in the one form names are compared in."""
    return unicodedata.normalize("NFC", name)


class DiskNames:
    """Finds a path on disk whose names may be spelled in another Unicode form.

    Each folder is listed once, and only when the exact name is not there.
    """

    def __init__(self):
        self._listed = {}

    def find(self, path):
        """The existing path that is ``path``, or None."""
        path = Path(path)
        # os.path.exists: False, not an error, for a name too long to exist.
        if os.path.exists(path):
            return path
        if path.parent == path:
            return None
        parent = self.find(path.parent)
        if parent is None:
            return None
        name = self._names(parent).get(same_name(path.name))
        return parent / name if name else None

    def _names(self, folder):
        key = str(folder)
        if key not in self._listed:
            try:
                names = sorted(entry.name for entry in folder.iterdir())
            except OSError:
                names = []
            self._listed[key] = {same_name(name): name for name in names}
        return self._listed[key]


def is_another_game(game, path, fingerprint_of=game_relink.fingerprint):
    """Whether the file at ``path`` is known to be a different game than ``game``.

    Not known for a file that cannot be read, a sheet whose tracks are not
    here, or a game of the backup without a fingerprint. An arcade set is what
    it is called: a newer version of it has other contents and is the same
    game.
    """
    if not game.quick or is_arcade(game.console):
        return False
    sheet = disc_sheets.is_sheet(Path(path))
    if sheet and game_relink.content_file(path) == Path(path):
        return False
    try:
        if not sheet and os.path.getsize(path) != game.size:
            return True
    except OSError:
        return False
    current = fingerprint_of(path, game.console, "")
    return current is not None and (current.size, current.quick) != (game.size, game.quick)


def match_games(wanted, index, disk=None, fingerprint_of=game_relink.fingerprint):
    """``{key: (path, how)}`` for the games of ``wanted`` that are here.

    ``wanted`` maps any key to a :class:`WantedGame`; ``index`` is what the
    scans found, ``{path: (console, name, size)}``. A file is only read when
    its size could match (a sheet's own size says nothing about its game).
    """
    disk = disk or DiskNames()
    found = {}
    for key, game in wanted.items():
        path = disk.find(game.target)
        if path is not None and os.path.isfile(path) and not is_another_game(game, path, fingerprint_of):
            found[key] = (str(path), BY_PATH)
    taken = {path for path, _how in found.values()}
    here = {path: entry for path, entry in index.items() if path not in taken}
    left = {key: game for key, game in wanted.items() if key not in found}

    contents = _contents_of(here, [game for game in left.values() if game.quick], fingerprint_of)
    by_contents = _one_to_one(
        {key: (game.console, game.size, game.quick) for key, game in left.items() if game.quick},
        contents,
    )
    found.update({key: (path, BY_FINGERPRINT) for key, path in by_contents.items()})

    taken = set(by_contents.values())
    by_file_name = _one_to_one(
        {
            key: (game.console, same_name(game.target.name))
            for key, game in left.items() if game.by_name and key not in by_contents
        },
        {
            path: (console, same_name(Path(path).name))
            for path, (console, _name, _size) in here.items() if path not in taken
        },
    )
    found.update({
        key: (path, BY_NAME)
        for key, path in by_file_name.items() if not is_another_game(wanted[key], path, fingerprint_of)
    })
    return found


def _contents_of(here, wanted, fingerprint_of):
    """``{path: (console, size, quick)}`` of the files that could be wanted."""
    sizes = {(game.console, game.size) for game in wanted}
    sheets = {game.console for game in wanted if disc_sheets.is_sheet(game.target)}
    contents = {}
    for path, (console, name, size) in here.items():
        if disc_sheets.is_sheet(Path(path)):
            if console not in sheets:
                continue
        elif (console, size) not in sizes:
            continue
        current = fingerprint_of(path, console, name)
        if current is not None:
            contents[path] = (console, current.size, current.quick)
    return contents


def _one_to_one(wanted, here):
    """``{key: path}`` where one wanted game and one path share a value."""
    asked = Counter(wanted.values())
    offered = Counter(here.values())
    paths = {value: path for path, value in here.items()}
    return {
        key: paths[value]
        for key, value in wanted.items()
        if asked[value] == 1 and offered[value] == 1
    }


class WaitingGames:
    """The restored games whose file is not on this computer yet.

    ``{path it would have here: {"console", "size", "quick"}}``. Their data is
    in the ordinary stores under that path; this list is what keeps a scan
    from dropping their favorites, and what finds them again.
    """

    def __init__(self, store_file):
        self.store_file = Path(store_file)
        self._lock = threading.RLock()
        self._games = self._load()

    def _load(self):
        try:
            data = json.loads(self.store_file.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError(f"not an object: {type(data).__name__}")
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            quarantine_state_file(self.store_file, exc)
            return {}
        return {
            from_stored_path(str(path)): entry
            for path, entry in data.items()
            if isinstance(entry, dict)
        }

    def replace(self, games):
        """Make ``games`` the whole list."""
        with self._lock:
            self._games = dict(games)
            self._save()

    def _save(self):
        if not self._games:
            self.store_file.unlink(missing_ok=True)
            return
        atomic_write_text(
            self.store_file, json.dumps(with_stored_keys(self._games), indent=2, sort_keys=True)
        )

    def snapshot(self):
        with self._lock:
            return {path: dict(entry) for path, entry in self._games.items()}

    def paths(self):
        with self._lock:
            return list(self._games)

    def repath(self, old_path, new_path):
        """Follow a game to ``new_path``; one that is there waits no longer."""
        with self._lock:
            entry = self._games.pop(str(old_path), None)
            if entry is None:
                return
            if not Path(new_path).is_file():
                self._games[str(new_path)] = entry
            self._save()

    def forget(self, path):
        with self._lock:
            if self._games.pop(str(path), None) is not None:
                self._save()

    def find(self, known, index):
        """The moves that give waiting games their files, after a scan.

        ``known`` is every path that holds the player's data, ``index`` what
        the scans found: a file that already has data of its own is never
        given another game's. A game whose file turned up exactly where it was
        expected needs no move, and is only taken off the list.
        """
        wanted = {
            path: WantedGame(
                Path(path), str(entry.get("console") or ""), entry.get("size") or 0, entry.get("quick") or ""
            )
            for path, entry in self.snapshot().items()
        }
        for path in [path for path in wanted if Path(path).is_file()]:
            if not is_another_game(wanted[path], path):
                del wanted[path]
                self.forget(path)
        if not wanted:
            return []
        free = {path: entry for path, entry in index.items() if path not in known}
        moves = []
        for old_path, (new_path, how) in sorted(match_games(wanted, free).items()):
            console, name, _size = index[new_path]
            logger.info("restored game found: by=%s path=%s", how, new_path)
            moves.append(
                game_relink.Move(
                    old_path=old_path, new_path=new_path, old_console=console, new_console=console,
                    old_name=Path(old_path).stem, new_name=name,
                )
            )
        return moves

    def displaced(self, used):
        """``[(console, path, free path)]`` of the games still waited for whose
        path another game's file has taken, after :meth:`find`.

        Their data moves to a path nothing has (``used`` are the taken ones),
        and goes on waiting there.
        """
        waiting = self.snapshot()
        used = {*used, *waiting}
        found = []
        for path, entry in sorted(waiting.items()):
            if not Path(path).is_file():
                continue
            number = 2
            while str(free := Path(path).with_stem(f"{Path(path).stem} ({number})")) in used or os.path.lexists(free):
                number += 1
            used.add(str(free))
            found.append((str(entry.get("console") or ""), path, str(free)))
        return found
