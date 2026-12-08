"""Which game in the library an old setup's entry is (issue 1173).

An entry is matched only when it points at exactly one game, tried in order:

1. the same full path (OpenEmux opened the same ROM folder, issue 1147);
2. within the entry's consoles: the same path below the console folder,
   then the same file name (for a zip, the name of the file inside counts too);
3. the same CRC32, for a RetroArch entry that has one and names its
   consoles, against the games of those consoles nothing else matched. Hashing is the slow step, so it comes
   last and each file is hashed once.

Anything else gets a reason and is never imported: no game, several games,
or a system OpenEmux does not know.
"""

import os
from pathlib import Path

from openemux.core.dir_walk import relative_to_base
from openemux.core.hasher import rom_identity
from openemux.core.systems import get_supported_extensions

REASON_NOT_FOUND = "not_found"
REASON_AMBIGUOUS = "ambiguous"
REASON_UNKNOWN_SYSTEM = "unknown_system"
REASONS = (REASON_NOT_FOUND, REASON_AMBIGUOUS, REASON_UNKNOWN_SYSTEM)


def _path_key(path):
    return os.path.normpath(str(path))


def _rom_crc(path, console):
    return rom_identity(path, get_supported_extensions(console)).crc32


class LibraryIndex:
    """The library's games, indexed every way an entry can name them.

    ``games`` are library entries (``path``, ``console``, ``name``).
    ``crc`` is how a game's CRC32 is read, for tests.
    """

    def __init__(self, games, roms_dir, crc=None):
        self._crc = crc or _rom_crc
        self._crc_cache = {}
        self._by_path = {}
        self._by_relative = {}
        self._by_name = {}
        self._by_console = {}
        for game in games:
            path, console = game["path"], game["console"]
            self._by_path[_path_key(path)] = game
            self._by_console.setdefault(console, []).append(game)
            relative = relative_to_base(path, roms_dir)
            if relative is not None and len(relative.parts) > 1:
                below = Path(*relative.parts[1:]).as_posix().casefold()
                self._by_relative.setdefault((console, below), []).append(game)
            names = {Path(path).stem.casefold(), str(game.get("name") or "").casefold()}
            for name in names - {""}:
                self._by_name.setdefault(name, []).append(game)

    def __len__(self):
        return len(self._by_path)

    def _one(self, games):
        unique = {game["path"]: game for game in games}
        if len(unique) == 1:
            return next(iter(unique.values())), None
        return None, (REASON_AMBIGUOUS if unique else None)

    def match(self, entry, claimed=(), use_crc=True):
        """``(game, None)`` for a match, else ``(None, reason)``.

        ``claimed`` are paths already matched to another entry: the CRC32
        step does not hash them again. ``use_crc=False`` skips that step, for
        a first pass over every entry.
        """
        if entry.path:
            game = self._by_path.get(_path_key(entry.path))
            if game is not None:
                return game, None
        if entry.system and not entry.consoles:
            return None, REASON_UNKNOWN_SYSTEM
        consoles = set(entry.consoles)
        reason = None
        if entry.relative and consoles:
            below = Path(entry.relative).as_posix().casefold()
            found = [g for c in consoles for g in self._by_relative.get((c, below), ())]
            game, reason = self._one(found)
            if game is not None:
                return game, None
        found = [
            game for game in self._by_name.get(entry.name.casefold(), ())
            if not consoles or game["console"] in consoles
        ]
        game, name_reason = self._one(found)
        if game is not None:
            return game, None
        reason = reason or name_reason
        # Only against the entry's own consoles: without one, every ROM in
        # the library would be read in full to hash it.
        if entry.crc32 and use_crc and consoles:
            game = self._match_crc(entry, consoles, set(claimed))
            if game is not None:
                return game, None
        return None, reason or REASON_NOT_FOUND

    def _match_crc(self, entry, consoles, claimed):
        candidates = [
            game
            for console in consoles
            for game in self._by_console.get(console, ())
            if game["path"] not in claimed
        ]
        found = [game for game in candidates if self._game_crc(game) == entry.crc32]
        game, _reason = self._one(found)
        return game

    def _game_crc(self, game):
        path = game["path"]
        if path not in self._crc_cache:
            try:
                self._crc_cache[path] = self._crc(path, game["console"])
            except OSError:
                self._crc_cache[path] = None
        return self._crc_cache[path]
