"""Refresh the library's RetroAchievements data in the background (issue 1026).

:func:`run_refresh` brings :class:`~openemux.core.achievements_cache.AchievementsCache`
up to date for a list of ROMs: it hashes what is new, fetches the game list of
each console the library holds when its copy is old, and then the user's
progress. :func:`refresh_game` fetches one game's achievement list, and
:func:`refresh_versions` and :func:`refresh_times` the versions it supports
and its median times (issue 1172).

Everything here runs on a worker thread and only ever talks to the network
through :class:`~openemux.core.retroachievements_web.WebApi`, which spaces the
calls out. A failure keeps what the cache already had: offline, the library
goes on showing the last answer.

Widget-free, one test file: the repo's core-module convention.
"""

import logging
import time
from pathlib import Path

from openemux.core import cheevos_hash
from openemux.core.retroachievements_web import WebApi, WebApiError

logger = logging.getLogger(__name__)

#: How long a console's game list is trusted. It changes when a set is
#: published, which is rare next to how often the app starts.
INDEX_TTL_SECONDS = 7 * 24 * 3600

#: How long a game's supported versions and median times are trusted
#: (issue 1172): public data that changes about as often as the game list.
PUBLIC_TTL_SECONDS = 7 * 24 * 3600

#: How long the user's progress is trusted before a start-up refresh asks
#: again. A manual refresh and the end of a game session do not wait for it.
PROGRESS_TTL_SECONDS = 15 * 60

#: How a refresh ended.
DONE = "done"
CANCELLED = "cancelled"
FAILED = "failed"


def library_enabled(store):
    """True when the library may show achievements: signed in, with a key."""
    return bool(store is not None and store.is_signed_in() and store.get_web_api_key())


def client_for(store, opener=None):
    """A :class:`WebApi` for the account in ``store``."""
    return WebApi(store.get_username(), store.get_web_api_key(), opener=opener)


def _stamp(path):
    try:
        stat = Path(path).stat()
    except OSError:
        return None
    return [stat.st_mtime_ns, stat.st_size]


def hash_roms(cache, roms, cancel=None, progress=None):
    """Hash every ROM of a console RetroAchievements knows; returns the
    RetroAchievements console ids present. Unchanged files are not read again."""
    consoles = set()
    total = len(roms)
    for done, rom in enumerate(roms, start=1):
        if cancel is not None and cancel.is_set():
            break
        if progress is not None:
            progress(done, total)
        system = str(rom.get("console") or "").upper()
        console_id = cheevos_hash.RA_CONSOLE_IDS.get(system)
        if console_id is None or not cheevos_hash.is_supported(system):
            continue
        path = str(rom.get("path") or "")
        stamp = _stamp(path)
        # A ROM patch is hashed as the patched game (issue 1169), so its
        # stamp is the patch's and its base ROM's together.
        patch = rom.get("patch") if isinstance(rom.get("patch"), dict) else None
        base = (patch.get("base") or None) if patch else None
        if patch and base is None:
            continue
        if base is not None:
            base_stamp = _stamp(base)
            # The base's path too: another base of the same size and mtime
            # is another game.
            stamp = None if stamp is None or base_stamp is None else stamp + base_stamp + [str(base)]
        if stamp is None:
            continue
        consoles.add(console_id)
        known, _value = cache.hash_for(path, stamp)
        if not known:
            cache.remember_hash(
                path, console_id, stamp, cheevos_hash.game_hash(path, system, patch_base=base)
            )
    return consoles


def run_refresh(cache, client, roms, cancel=None, progress=None, force=False, now=time.time):
    """Bring the cache up to date for ``roms``. Returns ``(outcome, error)``.

    ``progress(done, total)`` reports the hashing; ``force`` asks for the
    user's progress even when the copy is recent (a manual refresh, the end
    of a session).
    """
    try:
        return _run_refresh(cache, client, roms, cancel, progress, force, now)
    finally:
        # One write per refresh, whatever it got through (issue 1050).
        cache.save_if_dirty()


def _run_refresh(cache, client, roms, cancel, progress, force, now):
    consoles = hash_roms(cache, roms, cancel, progress)
    if cancel is not None and cancel.is_set():
        return CANCELLED, None
    try:
        # Checked after every answer: a cancel lands while one is on its way.
        for console_id in sorted(consoles):
            age = cache.index_age(console_id, now())
            if age is not None and 0 <= age < INDEX_TTL_SECONDS:
                continue
            hashes, totals, titles = client.game_list(console_id)
            if cancel is not None and cancel.is_set():
                return CANCELLED, None
            cache.set_index(console_id, hashes, totals, now(), titles=titles)
        age = cache.progress_age(now())
        if force or age is None or not 0 <= age < PROGRESS_TTL_SECONDS:
            games = client.completion_progress()
            # A sign-out while the answer was on its way: not this account's any more.
            if cancel is not None and cancel.is_set():
                return CANCELLED, None
            cache.set_progress(games, now())
    except WebApiError as exc:
        logger.info("achievements refresh stopped: %s", exc)
        return FAILED, exc
    return DONE, None


def refresh_game(cache, client, game_id, now=time.time, cancel=None):
    """Fetch one game's achievements into the cache. Returns ``(ok, error)``.

    ``cancel`` set by the time the answer arrives (the account changed)
    drops it rather than writing another account's unlocks.
    """
    try:
        detail = client.game_progress(game_id)
    except WebApiError as exc:
        logger.info("achievements of game %s not refreshed: %s", game_id, exc)
        return False, exc
    if cancel is not None and cancel.is_set():
        return False, None
    cache.set_details(game_id, detail, now())
    cache.save_if_dirty()
    return True, None


def is_fresh(entry, now, ttl=PUBLIC_TTL_SECONDS):
    """Whether a ``(value, fetched_at)`` copy from the cache is recent."""
    return entry is not None and 0 <= now - entry[1] < ttl


def _refresh_public(fetch, store, what, game_id, now, cancel):
    try:
        value = fetch(game_id)
    except WebApiError as exc:
        logger.info("%s of game %s not refreshed: %s", what, game_id, exc)
        return False, exc
    if cancel is not None and cancel.is_set():
        return False, None
    store(game_id, value, now())
    return True, None


def refresh_versions(cache, client, game_id, now=time.time, cancel=None):
    """Fetch the versions of a game RetroAchievements supports. ``(ok, error)``."""
    return _refresh_public(client.game_hashes, cache.set_versions, "versions", game_id, now, cancel)


def refresh_times(cache, client, game_id, now=time.time, cancel=None):
    """Fetch a game's median times to beat, complete and master. ``(ok, error)``."""
    return _refresh_public(client.game_progression, cache.set_times, "times", game_id, now, cancel)


def points(detail):
    """``(earned, total)`` points of a game's cached details."""
    earned = total = 0
    for item in detail.get("achievements") or ():
        value = int(item.get("points") or 0)
        total += value
        if item.get("earned") or item.get("earned_hardcore"):
            earned += value
    return earned, total


def completion(progress):
    """A progress as a fraction in [0, 1]; 0 when the set is empty."""
    if progress is None or not progress.total:
        return 0.0
    return max(0.0, min(1.0, progress.awarded / progress.total))
