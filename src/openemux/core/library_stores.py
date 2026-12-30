"""The library data as plain values, for a backup and its restore (issue 1461).

Every store that says something about a game keys it by the ROM's full path,
which means nothing on another computer. :func:`read_stores` reads them all
into one dictionary, :func:`remap_stores` renames every game in it (to a
number for the backup file, to a path for this computer), and
:func:`write_stores` puts the result back.

**A new store takes one line here**: in :data:`BACKED_UP` with how its file is
laid out, or in :data:`LEFT_OUT` with the reason. A test fails while a name of
``STORE_FILENAMES`` is in neither.

The files are read and written directly, not through the store objects: a
restore is applied before any of them is built.

Widget-free, one test file.
"""

import json

import yaml

from openemux.core.atomic_write import atomic_write_text
from openemux.core.collections import KIND_SMART, CollectionManager
from openemux.core.paths import (
    from_stored_path,
    read_path_lines,
    to_stored_path,
    with_stored_keys,
    write_path_lines,
)
from openemux.core.state_recovery import quarantine_state_file

#: What reading a store that does not parse raises.
DAMAGED = (ValueError, yaml.YAMLError)


class KeyedJson:
    """A JSON file keyed by ROM path: ``{path: anything}``.

    ``under`` is the key the games are kept below, for a file with a header
    (``new_file`` is what such a file holds before its first game).
    ``path_fields`` name the fields of an entry that hold a ROM path as well.
    """

    def __init__(self, under=None, new_file=None, path_fields=()):
        self.under = under
        self.new_file = new_file or {}
        self.path_fields = path_fields

    def _load(self, path):
        if not path.exists():
            return dict(self.new_file)
        return _mapping(json.loads(path.read_text(encoding="utf-8")))

    def read(self, config, name):
        data = self._load(config.store_path(name))
        games = _mapping(data.get(self.under) or {}) if self.under else data
        return {
            from_stored_path(str(path)): self._convert(entry, from_stored_path)
            for path, entry in games.items()
        }

    def write(self, config, name, games):
        path = config.store_path(name)
        if not games and not path.exists():
            return
        stored = with_stored_keys(
            {key: self._convert(entry, to_stored_path) for key, entry in games.items()}
        )
        if self.under:
            stored = {**self._load(path), self.under: stored}
        atomic_write_text(path, json.dumps(stored, indent=2, sort_keys=True))

    def remap(self, games, rename):
        return _renamed_keys(
            {key: self._convert(entry, lambda path: rename(path) or "") for key, entry in games.items()},
            rename,
        )

    def games(self, games):
        yield from games
        for entry in games.values():
            for field in self.path_fields:
                if isinstance(entry, dict) and entry.get(field):
                    yield entry[field]

    def _convert(self, entry, convert):
        if not self.path_fields or not isinstance(entry, dict):
            return entry
        return {
            field: convert(value) if field in self.path_fields and isinstance(value, str) else value
            for field, value in entry.items()
        }

    @staticmethod
    def empty():
        return {}

    @staticmethod
    def is_valid(data):
        return isinstance(data, dict)


class RomOverrides(KeyedJson):
    """The ``rom_overrides`` of a YAML settings file. The rest of the file (the
    consoles' own choices) is a setting: it is neither backed up nor changed."""

    def __init__(self):
        super().__init__(under="rom_overrides")

    def _load(self, path):
        if not path.exists():
            return {}
        return _mapping(yaml.safe_load(path.read_text(encoding="utf-8")) or {})

    def write(self, config, name, games):
        path = config.store_path(name)
        if not games and not path.exists():
            return
        data = {**self._load(path), self.under: with_stored_keys(games)}
        atomic_write_text(path, yaml.safe_dump(data, sort_keys=True))


class Playlists:
    """The favorites, the collections and the smart playlists.

    The console lists in the same folder are what the last scan found, so
    they are left to the next scan.
    """

    @staticmethod
    def _favorites(config):
        return config.get_playlists_dir() / "FAVORITES.list"

    @staticmethod
    def _manager(config):
        return CollectionManager(config.get_playlists_dir() / "collections")

    def read(self, config, _name):
        favorites = self._favorites(config)
        manager = self._manager(config)
        collections = []
        for entry in manager.list_collections():
            if entry["kind"] == KIND_SMART:
                content = {"rules": manager.rules(entry["slug"])}
            else:
                content = {"games": manager.paths(entry["slug"])}
            collections.append({**entry, **content})
        return {
            "favorites": read_path_lines(favorites) if favorites.exists() else [],
            "collections": collections,
        }

    def write(self, config, _name, data):
        write_path_lines(self._favorites(config), sorted(set(data["favorites"])))
        self._manager(config).replace_all(data["collections"])

    def remap(self, data, rename):
        return {
            "favorites": _renamed(data["favorites"], rename),
            "collections": [
                {**entry, "games": _renamed(entry["games"], rename)} if "games" in entry else dict(entry)
                for entry in data["collections"]
            ],
        }

    def games(self, data):
        yield from data["favorites"]
        for entry in data["collections"]:
            yield from entry.get("games", ())

    @staticmethod
    def empty():
        return {"favorites": [], "collections": []}

    @staticmethod
    def is_valid(data):
        def texts(values):
            return isinstance(values, list) and all(isinstance(value, str) for value in values)

        return (
            isinstance(data, dict)
            and texts(data.get("favorites"))
            and isinstance(data.get("collections"), list)
            and all(
                isinstance(entry, dict)
                and isinstance(entry.get("slug"), str)
                and isinstance(entry.get("name"), str)
                and texts(entry.get("games", []))
                for entry in data["collections"]
            )
        )


#: What a backup holds, by its ``STORE_FILENAMES`` name.
BACKED_UP = {
    "playlists": Playlists(),
    "play_history": KeyedJson(),
    "play_sessions": KeyedJson(),
    "game_metadata": KeyedJson(),
    "cheats": KeyedJson(),
    "cheat_picks": KeyedJson(),
    "cores": RomOverrides(),
    "shaders": RomOverrides(),
    "cartridge_colors": RomOverrides(),
    "rom_patch_bases": KeyedJson(path_fields=("base",)),
    "vmu_cards": KeyedJson(under="games", new_file={"version": 1}),
}

_ACCOUNT = "an account, a key or a token: never in a backup"
_SAVES = "saves: 'Export saves' keeps them"
_SETTINGS = "settings of this computer, not library data"
_REBUILT = "rebuilt by a scan, a download or a render"
_THIS_COMPUTER = "only true on this computer"

#: What a backup leaves out on purpose, and why.
LEFT_OUT = {
    "achievements": _ACCOUNT,
    "steamgriddb": _ACCOUNT,
    "share": _ACCOUNT,
    "agents": _ACCOUNT,
    # Also holds the ScreenScraper account.
    "config": _SETTINGS,
    "states": _SAVES,
    "save_history": _SAVES,
    "starting_points": _SAVES,
    "input": _SETTINGS,
    "core_options": _SETTINGS,
    "retroarch_user": _SETTINGS,
    "themes": _SETTINGS,
    "wallpapers": _SETTINGS,
    "bezels": _SETTINGS,
    "screenshots": "pictures the player took; not part of what was agreed in issue 1461",
    # The BIOS files a backup holds are the ones in the ROM folder.
    "bios": "the folder older versions used; the files are under the ROM folder now",
    "extra_cores": _REBUILT,
    "achievements_cache": _REBUILT,
    "achievement_badges": _REBUILT,
    "rom_files": _REBUILT,
    "rom_fingerprints": _REBUILT,
    "rom_identity": _REBUILT,
    "artwork_index": _REBUILT,
    "identity_index": _REBUILT,
    "cartridge_cache": _REBUILT,
    "cartridge_frames": _REBUILT,
    "theme_backgrounds": _REBUILT,
    "runtime": _THIS_COMPUTER,
    "online_checks": _THIS_COMPUTER,
    "session": _THIS_COMPUTER,
    "folder_ops": _THIS_COMPUTER,
    "steam": _THIS_COMPUTER,
    "library_restore": "the restore's own files",
}


def read_stores(config, set_aside=False):
    """``{store: data}`` of everything in :data:`BACKED_UP`, keyed by ROM path.

    A store that cannot be read raises ``OSError`` or one of :data:`DAMAGED`:
    a backup missing one in silence would be found out when it is needed. With
    ``set_aside`` a damaged file is renamed out of the way and the store reads
    as empty, which is what the app does with it at start-up.
    """
    stores = {}
    for name, layout in BACKED_UP.items():
        try:
            stores[name] = layout.read(config, name)
        except DAMAGED as exc:
            if not set_aside:
                raise
            quarantine_state_file(config.store_path(name), exc)
            stores[name] = layout.empty()
    return stores


def write_stores(config, stores):
    """Make ``stores`` the library data. A store it does not name (one newer
    than the backup) is left as it is: the backup says nothing about it."""
    for name, data in stores.items():
        BACKED_UP[name].write(config, name, data)


def remap_stores(stores, rename):
    """``stores`` with every game renamed by ``rename(game)``.

    A game ``rename`` answers None for is left out.
    """
    return {name: BACKED_UP[name].remap(data, rename) for name, data in stores.items()}


def clean_stores(stores):
    """The stores of a backup file this version knows.

    A store from a newer app is left out. One without the shape it should
    have raises ``ValueError``: the file is damaged or was not made by us.
    """
    cleaned = {}
    for name, data in _mapping(stores).items():
        layout = BACKED_UP.get(name)
        if layout is None:
            continue
        if not layout.is_valid(data):
            raise ValueError(f"unexpected layout of {name}")
        cleaned[name] = data
    return cleaned


def stored_games(stores):
    """Every game the stores name, once each, in a stable order."""
    seen = {}
    for name, data in stores.items():
        for game in BACKED_UP[name].games(data):
            seen.setdefault(game)
    return list(seen)


def games_with_data(config, names):
    """Every game the stores ``names`` hold something about here. A damaged
    store holds nothing: the start-up sets it aside."""
    found = set()
    for name in names:
        try:
            found.update(BACKED_UP[name].games(BACKED_UP[name].read(config, name)))
        except DAMAGED:
            continue
    return found


def _mapping(value):
    if not isinstance(value, dict):
        raise ValueError(f"not a mapping: {type(value).__name__}")
    return value


def _renamed(games, rename):
    return [new for new in map(rename, games) if new]


def _renamed_keys(games, rename):
    renamed = ((rename(game), entry) for game, entry in games.items())
    return {new: entry for new, entry in renamed if new}
