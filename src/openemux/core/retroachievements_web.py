"""The RetroAchievements Web API, for the library's progress (issue 1026).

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

    # ----- the three calls the library makes --------------------------------
    def game_list(self, console_id):
        """``({md5: game_id}, {game_id: achievement count})`` of a console's
        games with achievements."""
        payload = self.call("GetGameList", i=int(console_id), h=1, f=1)
        hashes = {}
        totals = {}
        if not isinstance(payload, list):
            raise WebApiError("Unexpected answer")
        for game in payload:
            if not isinstance(game, dict):
                continue
            game_id = _int(game.get("ID"))
            if not game_id:
                continue
            totals[game_id] = _int(game.get("NumAchievements"))
            for value in game.get("Hashes") or ():
                if isinstance(value, str) and value:
                    hashes[value.lower()] = game_id
        return hashes, totals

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
                }
            offset += len(results)
            if not results or offset >= _int(payload.get("Total")):
                break
        return games

    def game_progress(self, game_id):
        """One game's achievements and the user's unlocks in it."""
        payload = self.call("GetGameInfoAndUserProgress", g=int(game_id), u=self.username)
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
                }
            )
        achievements.sort(key=lambda a: (a["order"], a["id"]))
        return {
            "title": str(payload.get("Title") or ""),
            "total": _int(payload.get("NumAchievements")) or len(achievements),
            "awarded": _int(payload.get("NumAwardedToUser")),
            "awarded_hardcore": _int(payload.get("NumAwardedToUserHardcore")),
            "achievements": achievements,
        }


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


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
