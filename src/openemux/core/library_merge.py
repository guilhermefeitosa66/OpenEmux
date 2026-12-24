"""Merging a library backup into the library here (issue 1479).

A restore by default replaces the library data (issue 1461). A merge adds the
backup's to it instead, and no game loses anything: :func:`merge_stores`
takes the stores here and the backup's, both keyed by the paths the games
have here (``library_stores.remap_stores``), and gives what they become.

**The rule is the same everywhere: what is here stays.** The backup only
fills what is empty here, and the lists it adds to (favorites, collections,
play sessions) keep everything they hold. Play time is never added up: the
two libraries often share a past (a backup made on this computer, devices
that exchanged play time over Share nearby), and a sum would count those
hours twice. The higher of the two is taken, and never less than the merged
sessions add up to. So merging the same backup twice changes nothing the
second time.

**A new store takes one line here**: in :data:`MERGE_RULES`. A test fails
while a store of ``library_stores.BACKED_UP`` has none.

:func:`changes_by_game` says what a merge adds to each game, for the
preview; it compares the stores with what :func:`merge_stores` made of them,
so the preview cannot say something the merge does not do.

Widget-free, one test file.
"""

from openemux.core.collections import KIND_SMART, slugify
from openemux.core.game_metadata import FIELDS, HIDDEN_KEY, IDS_KEY, LOOKUP_KEY, SOURCES_KEY, STATUS_KEY

# ----- the changes a merge makes to one game, as the preview names them ------

CHANGE_FAVORITE = "favorite"
CHANGE_HIDDEN = "hidden"
CHANGE_COLLECTIONS = "collections"
CHANGE_PLAY_TIME = "play_time"
CHANGE_TIMES_PLAYED = "times_played"
CHANGE_LAST_PLAYED = "last_played"
CHANGE_INFO = "info"
CHANGE_CHEATS = "cheats"
CHANGE_SETTINGS = "settings"

#: The stores whose entry is one choice of the game's: the one here stays.
_CHEAT_STORES = ("cheats", "cheat_picks")
_SETTING_STORES = ("cores", "shaders", "cartridge_colors", "rom_patch_bases", "vmu_cards")


def _empty(value):
    return value is None or value == "" or value == [] or value == {}


#: The latest "last played" taken as a date: far beyond any real one, and
#: still a date every system can write.
MAX_TIMESTAMP = 2**33


def _timestamp(value):
    """A stored "last played" as seconds; anything that is no date is none."""
    value = _number(value)
    return value if 0 <= value <= MAX_TIMESTAMP else 0


def _number(value):
    """A stored count or time as a number; anything else is none."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return value


# ----- the rules, one per store ----------------------------------------------


def _keep_here(here, backup):
    """Each game's entry here stays; a game with none takes the backup's."""
    return {**backup, **here}


def _metadata_entry(here, backup):
    """A game's metadata, field by field: a value here stays, an empty one is
    filled from the backup. What the app keeps about a field (which source
    filled it, who set the status) comes along only with the field."""
    merged = dict(here)
    taken = set()
    for key, value in backup.items():
        if key in (SOURCES_KEY, STATUS_KEY) or _empty(value):
            continue
        if key in (LOOKUP_KEY, IDS_KEY) and isinstance(value, dict) and isinstance(here.get(key), dict):
            merged[key] = {**value, **here[key]}
        elif _empty(here.get(key)):
            merged[key] = value
            taken.add(key)
    sources = backup.get(SOURCES_KEY)
    if isinstance(sources, dict):
        added = {field: source for field, source in sources.items() if field in taken}
        if added:
            mine = here.get(SOURCES_KEY)
            merged[SOURCES_KEY] = {**added, **(mine if isinstance(mine, dict) else {})}
    if "status" in taken and STATUS_KEY in backup:
        merged[STATUS_KEY] = backup[STATUS_KEY]
    return merged


def _metadata(here, backup):
    merged = _keep_here(here, backup)
    for game in here.keys() & backup.keys():
        if isinstance(here[game], dict) and isinstance(backup[game], dict):
            merged[game] = _metadata_entry(here[game], backup[game])
    return merged


def _sessions(here, backup):
    """Every session of both, the same one (same start, same length) once."""
    merged = _keep_here(here, backup)
    for game in here.keys() & backup.keys():
        mine, theirs = here[game], backup[game]
        if not (isinstance(mine, dict) and isinstance(theirs, dict)):
            continue
        sessions = {tuple(session) for entry in (mine, theirs) for session in _logged(entry)}
        merged[game] = {
            **theirs,
            **mine,
            "console": mine.get("console") or theirs.get("console") or "",
            "sessions": [list(session) for session in sorted(sessions)],
        }
    return merged


def _history(here, backup, sessions):
    """The later "last played", and the higher count and time, never below
    what the merged ``sessions`` add up to."""
    merged = {}
    for game in here.keys() | backup.keys():
        mine = here.get(game) if isinstance(here.get(game), dict) else {}
        theirs = backup.get(game) if isinstance(backup.get(game), dict) else {}
        if game not in backup:
            merged[game] = here[game]
            continue
        if game not in here:
            merged[game] = backup[game]
            continue
        logged = _logged(sessions.get(game))
        merged[game] = {
            **theirs,
            **mine,
            "last_played": max(_timestamp(mine.get("last_played")), _timestamp(theirs.get("last_played"))),
            "play_count": max(_number(mine.get("play_count")), _number(theirs.get("play_count")), len(logged)),
            "play_seconds": max(
                _number(mine.get("play_seconds")), _number(theirs.get("play_seconds")),
                sum(session[1] for session in logged),
            ),
        }
    return merged


def _logged(entry):
    if not isinstance(entry, dict) or not isinstance(entry.get("sessions"), list):
        return []
    return [
        session for session in entry["sessions"]
        if isinstance(session, list) and len(session) == 2 and all(map(_is_number, session))
    ]


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _collection_key(entry):
    """Collections are the same by name, and only when they are the same kind."""
    return entry.get("kind") == KIND_SMART, entry["name"].strip().casefold()


def _playlists(here, backup):
    """Favorites of both; a collection of the same name holds the games of
    both, a smart playlist of the same name is the one here, and the others
    are added after the ones here."""
    collections = [dict(entry) for entry in here["collections"]]
    by_name = {_collection_key(entry): entry for entry in collections}
    slugs = {entry["slug"] for entry in collections}
    #: Which slug each of the backup's collections has after the merge.
    landed = {}
    new = []
    for entry in backup["collections"]:
        mine = by_name.get(_collection_key(entry))
        if mine is not None:
            landed[entry["slug"]] = mine["slug"]
            if mine.get("kind") != KIND_SMART:
                mine["games"] = list(dict.fromkeys([*mine.get("games", []), *entry.get("games", [])]))
            continue
        slug = _free_slug(entry["slug"] or slugify(entry["name"]) or "collection", slugs)
        slugs.add(slug)
        landed[entry["slug"]] = slug
        added = {**entry, "slug": slug}
        collections.append(added)
        new.append(added)
        by_name[_collection_key(entry)] = added
    for entry in new:
        if entry.get("kind") == KIND_SMART:
            entry["rules"] = _rules_with_slugs(entry.get("rules"), landed)
    return {
        "favorites": list(dict.fromkeys([*here["favorites"], *backup["favorites"]])),
        "collections": collections,
    }


def _free_slug(slug, taken):
    if slug not in taken:
        return slug
    number = 2
    while f"{slug}-{number}" in taken:
        number += 1
    return f"{slug}-{number}"


def _rules_with_slugs(definition, landed):
    """A smart playlist of the backup names collections by their slug there."""
    if not isinstance(definition, dict) or not isinstance(definition.get("rules"), list):
        return definition
    rules = []
    for rule in definition["rules"]:
        if isinstance(rule, dict) and rule.get("field") == "collection":
            value = rule.get("value")
            if isinstance(value, list):
                rule = {**rule, "value": [landed.get(slug, slug) if isinstance(slug, str) else slug for slug in value]}
            elif isinstance(value, str):
                rule = {**rule, "value": landed.get(value, value)}
        rules.append(rule)
    return {**definition, "rules": rules}


#: How each store of ``library_stores.BACKED_UP`` is merged. The play
#: history is not here: it needs the merged sessions (:func:`merge_stores`).
MERGE_RULES = {
    "playlists": _playlists,
    "play_sessions": _sessions,
    "game_metadata": _metadata,
    "cheats": _keep_here,
    "cheat_picks": _keep_here,
    "cores": _keep_here,
    "shaders": _keep_here,
    "cartridge_colors": _keep_here,
    "rom_patch_bases": _keep_here,
    "vmu_cards": _keep_here,
}

#: The stores merged after the others, from what those became.
MERGED_AFTER = ("play_history",)


def merge_stores(here, backup):
    """The stores ``here`` with the ``backup``'s added (see the module).

    Both are ``library_stores.read_stores`` dictionaries keyed by the paths
    the games have here. A store the backup does not hold stays as it is.
    """
    merged = dict(here)
    for name, data in backup.items():
        if name in MERGE_RULES:
            merged[name] = MERGE_RULES[name](here.get(name) or _empty_like(name), data)
    if "play_history" in backup:
        merged["play_history"] = _history(
            here.get("play_history") or {}, backup["play_history"], merged.get("play_sessions") or {}
        )
    return merged


def _empty_like(name):
    return {"favorites": [], "collections": []} if name == "playlists" else {}


# ----- what the preview says ------------------------------------------------


def changes_by_game(here, merged):
    """``{game: [change, ...]}`` of the games ``merged`` adds something to.

    A change is a tuple whose first item is one of the ``CHANGE_*`` names:
    ``(CHANGE_COLLECTIONS, count)``, ``(CHANGE_PLAY_TIME, seconds before,
    seconds after)``, ``(CHANGE_TIMES_PLAYED, before, after)``,
    ``(CHANGE_LAST_PLAYED, timestamp)``, the others alone.
    """
    changes = {}

    def add(game, *change):
        changes.setdefault(game, []).append(change)

    playlists = here.get("playlists") or _empty_like("playlists")
    new_playlists = merged.get("playlists") or playlists
    for game in set(new_playlists["favorites"]) - set(playlists["favorites"]):
        add(game, CHANGE_FAVORITE)
    in_here = _memberships(playlists)
    added = {}
    for game, slugs in _memberships(new_playlists).items():
        count = len(slugs - in_here.get(game, set()))
        if count:
            added[game] = count
    metadata, new_metadata = here.get("game_metadata") or {}, merged.get("game_metadata") or {}
    for game, entry in new_metadata.items():
        mine = metadata.get(game) if isinstance(metadata.get(game), dict) else {}
        if not isinstance(entry, dict):
            continue
        if entry.get(HIDDEN_KEY) and not mine.get(HIDDEN_KEY):
            add(game, CHANGE_HIDDEN)
    for game, count in added.items():
        add(game, CHANGE_COLLECTIONS, count)
    history, new_history = here.get("play_history") or {}, merged.get("play_history") or {}
    for game, entry in new_history.items():
        mine = history.get(game) if isinstance(history.get(game), dict) else {}
        if not isinstance(entry, dict):
            continue
        for key, change in (("play_seconds", CHANGE_PLAY_TIME), ("play_count", CHANGE_TIMES_PLAYED)):
            before, after = _number(mine.get(key)), _number(entry.get(key))
            if after > before:
                add(game, change, before, after)
        last_played = _timestamp(entry.get("last_played"))
        if last_played > _timestamp(mine.get("last_played")):
            add(game, CHANGE_LAST_PLAYED, last_played)
    for game, entry in new_metadata.items():
        mine = metadata.get(game) if isinstance(metadata.get(game), dict) else {}
        if isinstance(entry, dict) and any(_empty(mine.get(field)) and not _empty(entry.get(field)) for field in FIELDS):
            add(game, CHANGE_INFO)
    for change, names in ((CHANGE_CHEATS, _CHEAT_STORES), (CHANGE_SETTINGS, _SETTING_STORES)):
        games = set()
        for name in names:
            games.update((merged.get(name) or {}).keys() - (here.get(name) or {}).keys())
        for game in games:
            add(game, change)
    return changes


def _memberships(playlists):
    """``{game: {slug of each hand-made collection it is in}}``."""
    found = {}
    for entry in playlists["collections"]:
        if entry.get("kind") == KIND_SMART:
            continue
        for game in entry.get("games", ()):
            found.setdefault(game, set()).add(entry["slug"])
    return found
