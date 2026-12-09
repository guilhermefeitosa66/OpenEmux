"""Where game info comes from (issue 1217).

A metadata source answers one question: what does it know about this game?
The lookup (``core/metadata_lookup.py``) asks every source the user has on,
in the order of Settings ▸ Library ▸ Game info, and the first source with a
value fills each empty field. Three sources so far:

* ``screenscraper`` -- online, by ScreenScraper's id, checksum or name
  (:mod:`openemux.core.metadata_sources.screenscraper`);
* ``libretro`` -- offline, libretro-database's facts by CRC32, shipped with
  the app (:mod:`openemux.core.metadata_sources.libretro`);
* ``retroachievements`` -- online for a signed-in user, the game the
  achievements library already matched
  (:mod:`openemux.core.metadata_sources.retroachievements`).

A source is any object with:

* ``id`` -- the key in the settings, the ``_lookup``/``_ids``/``_sources``
  records and the logs;
* ``fields`` -- the metadata fields it can fill;
* ``unavailable(settings)`` -- None when it can run, else an
  ``UNAVAILABLE_*`` reason;
* ``new_run()`` -- state shared by one run (ScreenScraper's quota latch), or
  None; ``problem(run)`` -- what went wrong in that run, for the banner;
* ``lookup(game, ids, run)`` -- an :data:`Answer`, never raising.

This module stays free of imports from the sources, so ``config.py`` can use
the list helpers below without pulling the network code in.
"""

from collections import namedtuple

SOURCE_SCREENSCRAPER = "screenscraper"
SOURCE_LIBRETRO = "libretro"
SOURCE_RETROACHIEVEMENTS = "retroachievements"
SOURCE_IDS = (SOURCE_SCREENSCRAPER, SOURCE_LIBRETRO, SOURCE_RETROACHIEVEMENTS)

#: A new config's list: ScreenScraper first, as before there were sources,
#: then the offline database for what it left empty, then RetroAchievements
#: (asked only while signed in, and only for what the others left empty).
#: An older list gets the sources it lacks appended, in this order.
DEFAULT_METADATA_SOURCES = (
    {"id": SOURCE_SCREENSCRAPER, "enabled": True},
    {"id": SOURCE_LIBRETRO, "enabled": True},
    {"id": SOURCE_RETROACHIEVEMENTS, "enabled": True},
)

#: Why a source cannot run.
UNAVAILABLE_OFF = "off"
UNAVAILABLE_NO_ACCOUNT = "no_account"
UNAVAILABLE_NO_DATA = "no_data"
UNAVAILABLE_SIGNED_OUT = "signed_out"

#: What a lookup asks about: the console, the game's name and its file.
GameQuery = namedtuple("GameQuery", "console name path")

#: What a source answers. ``fields`` by our field keys (``title`` included
#: when the source has one: shown, never applied); ``ids`` the source's own
#: ids to keep (``{source id: value}``); ``by`` how it matched (``"id"``,
#: ``"checksum"``, ``"name"`` or None); ``status`` a
#: ``game_metadata.LOOKUP_*``.
Answer = namedtuple("Answer", "fields ids by status")


def normalize_metadata_sources(value, screenscraper_default=True):
    """A stored source list as a full, valid, ordered list of every source.

    Unknown or repeated entries are dropped and missing sources appended in
    their default order. ``screenscraper_default`` is ScreenScraper's switch
    when the list has no entry for it: a config from before issue 1217 keeps
    the lookup off when the user had turned ScreenScraper off for artwork,
    which is what switched it off then.
    """
    normalized = []
    seen = set()
    for raw in value if isinstance(value, (list, tuple)) else ():
        if not isinstance(raw, dict):
            continue
        source_id = raw.get("id")
        if source_id not in SOURCE_IDS or source_id in seen:
            continue
        seen.add(source_id)
        normalized.append({"id": source_id, "enabled": bool(raw.get("enabled", True))})
    for default in DEFAULT_METADATA_SOURCES:
        if default["id"] in seen:
            continue
        enabled = default["enabled"]
        if default["id"] == SOURCE_SCREENSCRAPER:
            enabled = bool(screenscraper_default)
        normalized.append({"id": default["id"], "enabled": enabled})
    return normalized


def enabled_ids(settings):
    """The ids of the sources on in ``settings``, in order."""
    entries = normalize_metadata_sources((settings or {}).get("metadata_sources"))
    return [entry["id"] for entry in entries if entry["enabled"]]


def get_source(source_id):
    """The source behind ``source_id`` (one instance per process)."""
    if source_id not in _instances:
        if source_id == SOURCE_SCREENSCRAPER:
            from openemux.core.metadata_sources.screenscraper import ScreenScraperSource

            _instances[source_id] = ScreenScraperSource()
        elif source_id == SOURCE_LIBRETRO:
            from openemux.core.metadata_sources.libretro import LibretroSource

            _instances[source_id] = LibretroSource()
        elif source_id == SOURCE_RETROACHIEVEMENTS:
            from openemux.core.metadata_sources.retroachievements import RetroAchievementsSource

            _instances[source_id] = RetroAchievementsSource()
        else:
            raise KeyError(source_id)
    return _instances[source_id]


_instances = {}
