"""The RetroAchievements Web API, for the library's progress (issue 1026).

Issue 1172 adds two public calls for one game at a time: the versions
RetroAchievements supports (``API_GetGameHashes``), so the details can say
why a file has no achievements, and the median times to beat, complete and
master (``API_GetGameProgression``). Issue 1217 adds a game's summary
(``API_GetGame``): developer, publisher, genre and release date, for the
game info lookup.

RetroAchievements documents its Web API (``/API/API_*.php``) for apps and
front-ends, and sends emulators to rcheevos: so the library reads the user's
progress here, while unlocking stays RetroArch's. The Web API authenticates
with the user's **Web API key** (the ``y`` parameter), from the "Keys" section
of their RetroAchievements settings: https://api-docs.retroachievements.org/

The key goes in the query string, which is why nothing here logs a URL: an
error says which call failed and how, never the request.

The docs ask clients to cache and not to burst. Every call goes through
:class:`WebApi`, which spaces them out (``MIN_INTERVAL_SECONDS``) and is used
from one worker at a time.

Widget-free, one test file: the repo's core-module convention.
"""

import json
import logging
import time
from pathlib import Path

from openemux.core.atomic_write import atomic_write_bytes

logger = logging.getLogger(__name__)

API_BASE = "https://retroachievements.org/API/"
BADGE_BASE = "https://media.retroachievements.org/Badge/"
REQUEST_TIMEOUT_SECONDS = 15
MIN_INTERVAL_SECONDS = 0.5
#: The most rows ``API_GetUserCompletionProgress`` returns per request.
PAGE_SIZE = 500
#: A ceiling on pages, so a misbehaving answer cannot loop forever.
MAX_PAGES = 40


class WebApiError(Exception):
    """A Web API call failed. Never carries the key or the URL."""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def _user_agent():
    from openemux import __version__

    return f"OpenEmux/{__version__}"


class WebApi:
    """A paced client of the Web API for one account.

    ``opener(request, timeout=...)`` is ``urllib.request.urlopen`` unless a
    test hands in its own; ``sleep`` and ``clock`` likewise.
    """

    def __init__(self, username, api_key, opener=None, sleep=time.sleep, clock=time.monotonic):
        self.username = (username or "").strip()
        self.api_key = (api_key or "").strip()
        self._opener = opener
        self._sleep = sleep
        self._clock = clock
        self._last = None

    def _pace(self):
        if self._last is not None:
            wait = MIN_INTERVAL_SECONDS - (self._clock() - self._last)
            if wait > 0:
                self._sleep(wait)
        self._last = self._clock()

    def _open(self, url):
        # urllib.request is imported here, as in retroachievements.login: it
        # costs start-up time and only this path speaks HTTP (issue #364).
        import urllib.request

        request = urllib.request.Request(url, headers={"User-Agent": _user_agent()})
        open_url = self._opener or urllib.request.urlopen
        return open_url(request, timeout=REQUEST_TIMEOUT_SECONDS)  # nosec B310

    def call(self, endpoint, **params):
        """The decoded JSON of ``API_<endpoint>.php``. Raises :class:`WebApiError`."""
        import urllib.error
        import urllib.parse

        if not self.api_key:
            raise WebApiError("No Web API key")
        query = urllib.parse.urlencode({**params, "y": self.api_key})
        url = f"{API_BASE}API_{endpoint}.php?{query}"
        self._pace()
        try:
            with self._open(url) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            logger.warning("retroachievements web: %s answered HTTP %s", endpoint, exc.code)
            raise WebApiError(f"HTTP {exc.code}", status=exc.code) from None
        except (OSError, ValueError) as exc:
            logger.warning("retroachievements web: %s failed: %s", endpoint, type(exc).__name__)
            raise WebApiError(type(exc).__name__) from None

    # ----- the calls the library makes ----------------------------------------
    def game_list(self, console_id):
        """``({md5: game_id}, {game_id: achievement count}, {game_id: title})``
        of a console's games with achievements."""
        payload = self.call("GetGameList", i=int(console_id), h=1, f=1)
        hashes = {}
        totals = {}
        titles = {}
        if not isinstance(payload, list):
            raise WebApiError("Unexpected answer")
        for game in payload:
            if not isinstance(game, dict):
                continue
            game_id = _int(game.get("ID"))
            if not game_id:
                continue
            totals[game_id] = _int(game.get("NumAchievements"))
            title = game.get("Title")
            if isinstance(title, str) and title.strip():
                titles[game_id] = title.strip()
            for value in game.get("Hashes") or ():
                if isinstance(value, str) and value:
                    hashes[value.lower()] = game_id
        return hashes, totals, titles

    def game_hashes(self, game_id):
        """The versions of a game RetroAchievements supports (issue 1172).

        A list of ``{"md5", "name", "labels", "patch_url"}``: the file name RA
        gives each version (No-Intro or Redump style), its labels and the
        link to the patch a version needs, or ``""``. Only an ``https`` link
        is kept, since the details open it in the browser.
        """
        payload = self.call("GetGameHashes", i=int(game_id))
        if not isinstance(payload, dict):
            raise WebApiError("Unexpected answer")
        rows = payload.get("Results")
        if rows is None:
            rows = payload.get("results")
        if not isinstance(rows, list):
            raise WebApiError("Unexpected answer")
        versions = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            md5 = row.get("MD5", row.get("md5"))
            name = row.get("Name", row.get("name"))
            if not isinstance(md5, str) or not md5:
                continue
            labels = row.get("Labels", row.get("labels"))
            patch = row.get("PatchUrl", row.get("patchUrl"))
            versions.append(
                {
                    "md5": md5.lower(),
                    "name": name.strip() if isinstance(name, str) else "",
                    "labels": [str(v) for v in labels if isinstance(v, str)]
                    if isinstance(labels, list)
                    else [],
                    "patch_url": patch if isinstance(patch, str) and patch.startswith("https://") else "",
                }
            )
        return versions

    def game_facts(self, game_id):
        """A game's developer, publisher, genre and release date (issue 1217):
        ``{"developer", "publisher", "genre", "released", "granularity"}``,
        each ``""`` where RetroAchievements has none."""
        payload = self.call("GetGame", i=int(game_id))
        if not isinstance(payload, dict):
            raise WebApiError("Unexpected answer")
        return {
            key: str(payload.get(field) or "").strip()
            for key, field in (
                ("developer", "Developer"),
                ("publisher", "Publisher"),
                ("genre", "Genre"),
                ("released", "Released"),
                ("granularity", "ReleasedAtGranularity"),
            )
        }

    def game_progression(self, game_id):
        """A game's median times, in seconds, or None where RA has none
        (issue 1172): ``{"beat", "beat_hardcore", "complete", "master"}``.

        The docs do not give the unit; RAWeb's endpoint says seconds
        ("median number of seconds required to beat the game").
        """
        payload = self.call("GetGameProgression", i=int(game_id))
        if not isinstance(payload, dict):
            raise WebApiError("Unexpected answer")
        return {
            key: _seconds(payload.get(field))
            for key, field in (
                ("beat", "MedianTimeToBeat"),
                ("beat_hardcore", "MedianTimeToBeatHardcore"),
                ("complete", "MedianTimeToComplete"),
                ("master", "MedianTimeToMaster"),
            )
        }

    def completion_progress(self):
        """``{game_id: {...}}`` of every game the user has played."""
        games = {}
        offset = 0
        for _page in range(MAX_PAGES):
            payload = self.call(
                "GetUserCompletionProgress", u=self.username, c=PAGE_SIZE, o=offset
            )
            if not isinstance(payload, dict):
                raise WebApiError("Unexpected answer")
            results = payload.get("Results") or []
            for row in results:
                if not isinstance(row, dict):
                    continue
                game_id = _int(row.get("GameID"))
                if not game_id:
                    continue
                games[game_id] = {
                    "title": str(row.get("Title") or ""),
                    "total": _int(row.get("MaxPossible")),
                    "awarded": _int(row.get("NumAwarded")),
                    "awarded_hardcore": _int(row.get("NumAwardedHardcore")),
                    # "beaten-softcore", "beaten-hardcore", "completed" or
                    # "mastered"; empty for none (issue 1171).
                    "award": str(row.get("HighestAwardKind") or ""),
                    "award_date": str(row.get("HighestAwardDate") or ""),
                }
            offset += len(results)
            if not results or offset >= _int(payload.get("Total")):
                break
        return games

    def game_progress(self, game_id):
        """One game's achievements and the user's unlocks in it."""
        payload = self.call("GetGameInfoAndUserProgress", g=int(game_id), u=self.username, a=1)
        if not isinstance(payload, dict):
            raise WebApiError("Unexpected answer")
        raw = payload.get("Achievements") or {}
        rows = raw.values() if isinstance(raw, dict) else raw
        achievements = []
        for item in rows:
            if not isinstance(item, dict):
                continue
            achievements.append(
                {
                    "id": _int(item.get("ID")),
                    "title": str(item.get("Title") or ""),
                    "description": str(item.get("Description") or ""),
                    "points": _int(item.get("Points")),
                    "badge": str(item.get("BadgeName") or ""),
                    "order": _int(item.get("DisplayOrder")),
                    "earned": str(item.get("DateEarned") or ""),
                    "earned_hardcore": str(item.get("DateEarnedHardcore") or ""),
                    # How many players unlocked it (issue 1380): its rarity.
                    "awarded_by": _int(_field(item, "NumAwarded")),
                    "awarded_by_hardcore": _int(_field(item, "NumAwardedHardcore")),
                }
            )
        achievements.sort(key=lambda a: (a["order"], a["id"]))
        return {
            "title": str(payload.get("Title") or ""),
            "total": _int(payload.get("NumAchievements")) or len(achievements),
            "awarded": _int(payload.get("NumAwardedToUser")),
            "awarded_hardcore": _int(payload.get("NumAwardedToUserHardcore")),
            "award": str(payload.get("HighestAwardKind") or ""),
            "award_date": str(payload.get("HighestAwardDate") or ""),
            # Everyone who played the game, and those who played in hardcore
            # (issue 1380). The docs also show the total as "...Casual".
            "players": _int(
                _field(payload, "NumDistinctPlayers") or _field(payload, "NumDistinctPlayersCasual")
            ),
            "players_hardcore": _int(_field(payload, "NumDistinctPlayersHardcore")),
            "achievements": achievements,
        }


def _field(row, name):
    """``row[name]``, or its camelCase twin: the docs show both spellings."""
    value = row.get(name)
    if value is None:
        value = row.get(name[0].lower() + name[1:])
    return value


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _seconds(value):
    """A positive number of seconds, or None."""
    if isinstance(value, bool):
        return None
    try:
        # A decimal string ("18000.5") is a time too.
        number = round(float(value))
    except (TypeError, ValueError, OverflowError):
        return None
    return number if number > 0 else None


def _safe_badge_name(name):
    name = str(name or "")
    return name if name and all(c.isalnum() or c in "_-" for c in name) else ""


def badge_file(cache_dir, badge, locked=False):
    """Where a badge image is cached (it may not be there yet), or None."""
    name = _safe_badge_name(badge)
    if not name:
        return None
    return Path(cache_dir) / f"{name}{'_lock' if locked else ''}.png"


def fetch_badge(cache_dir, badge, locked=False, opener=None):
    """The cached badge image, downloaded first when missing; None on failure.

    Badges are RetroAchievements' own images: downloaded and cached, never
    shipped. A badge name is digits in practice; anything that is not a plain
    name is refused rather than put in a path or a URL.
    """
    target = badge_file(cache_dir, badge, locked)
    if target is None:
        return None
    if target.exists():
        return target
    import urllib.request

    url = f"{BADGE_BASE}{target.name}"
    request = urllib.request.Request(url, headers={"User-Agent": _user_agent()})
    open_url = opener or urllib.request.urlopen
    try:
        with open_url(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:  # nosec B310
            data = response.read()
    except (OSError, ValueError) as exc:
        logger.debug("retroachievements badge %s not fetched: %s", target.name, type(exc).__name__)
        return None
    if not data.startswith(b"\x89PNG"):
        return None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_bytes(target, data)
    except OSError as exc:
        logger.debug("retroachievements badge %s not cached: %s", target.name, exc)
        return None
    return target
