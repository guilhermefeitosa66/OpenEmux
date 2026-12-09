"""Steam artwork from SteamGridDB, with the user's own API key (issue 1164).

A shortcut's cover fills only Steam's portrait slot; SteamGridDB has the
hero banner, the logo, the wide capsule and the icon Steam shows around it.
It is an optional account, like ScreenScraper and RetroAchievements: the user
makes a key on SteamGridDB's site, and without one nothing here is called.

SteamGridDB finds games by name only, so a match needs the name and, when the
game's details know it, the release year: a name many games share (Tetris,
Battletoads) is a match only with a year that tells them apart.

The images are kept next to the game's other artwork, in
``<console>/steam/<name>_<slot>.<ext>``, so adding the game again or an update
needs no network. The key is never logged and never in an error.

Widget-free, one test file: the repo's core-module convention.
"""

import json
import logging
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

from openemux.core import library_layout
from openemux.core.atomic_write import atomic_write_bytes, atomic_write_text
from openemux.core.state_recovery import quarantine_state_file

logger = logging.getLogger(__name__)

API_URL = "https://www.steamgriddb.com/api/v2"
#: Where the user makes and revokes a key ("Get a key" opens it).
KEY_PAGE_URL = "https://www.steamgriddb.com/profile/preferences/api"
REQUEST_TIMEOUT_SECONDS = 20
#: A thumbnail is only a preview: one that stalls gives up sooner than an API
#: call, so it does not hold up its strip (issue 1294).
THUMB_TIMEOUT_SECONDS = 8
#: How many images one page of a slot's strip asks for; the picker loads the
#: next page when the strip is scrolled to its end. The API ignores more than 50.
CHOICES_PER_SLOT = 12

#: Only static images; adult, humor and flashing images stay out. Sent
#: explicitly so a change of the API's defaults cannot let them in.
COMMON_FILTERS = {"types": "static", "nsfw": "false", "humor": "false", "epilepsy": "false"}

#: What each Steam slot asks SteamGridDB for.
SLOT_QUERIES = {
    "portrait": ("grids", {"dimensions": "600x900"}),
    "wide": ("grids", {"dimensions": "920x430,460x215"}),
    "hero": ("heroes", {"dimensions": "1920x620,3840x1240"}),
    "logo": ("logos", {"mimes": "image/png,image/webp"}),
    "icon": ("icons", {"mimes": "image/png"}),
}
SLOTS = tuple(SLOT_QUERIES)
#: The slots fetched for every game; the portrait only when there is no cover.
DEFAULT_SLOTS = ("wide", "hero", "logo", "icon")

_MIME_EXTS = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}
_ART_EXTS = (".png", ".jpg", ".webp")


class SgdbError(Exception):
    """SteamGridDB could not answer. Never carries the key."""


class AuthError(SgdbError):
    """The key was refused."""


class Unavailable(SgdbError):
    """Offline, SteamGridDB down, or asking us to slow down."""


# ----- the key ---------------------------------------------------------------

class KeyStore:
    """The API key, in its own owner-only file (``steamgriddb.config``)."""

    def __init__(self, path):
        self.path = Path(path)

    def get(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError(f"not an object: {type(data).__name__}")
        except FileNotFoundError:
            return ""
        except (OSError, ValueError) as exc:
            quarantine_state_file(self.path, exc)
            return ""
        return str(data.get("api_key") or "")

    def set(self, key):
        key = (key or "").strip()
        # Created 0600 and never widened: the key is never world-readable.
        atomic_write_text(self.path, json.dumps({"api_key": key} if key else {}), mode=0o600)
        return key


# ----- names and years -------------------------------------------------------

def normalize(name):
    """A name for comparing: case, accents and punctuation ignored."""
    text = unicodedata.normalize("NFKD", str(name or ""))
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"[^\w\s]", " ", text.casefold())
    return " ".join(text.replace("_", " ").split())


def year_of(value):
    """The year in a release date: ``1994``, ``"1994-03-19"``, a Unix time; else None."""
    if isinstance(value, bool) or value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        if 1900 <= value <= 2100:
            return int(value)
        try:
            return datetime.fromtimestamp(value, tz=timezone.utc).year
        except (OverflowError, OSError, ValueError):
            return None
    found = re.search(r"\b(19|20)\d{2}\b", str(value))
    return int(found.group(0)) if found else None


class Result:
    """A game SteamGridDB knows: its id, name and release year."""

    def __init__(self, game_id, name, year=None, verified=False):
        self.id = int(game_id)
        self.name = str(name)
        self.year = year
        self.verified = bool(verified)

    def __repr__(self):
        return f"Result({self.id}, {self.name!r}, {self.year})"


def match(results, title, year=None):
    """The result for ``title``: same name and, when known, same year; else None.

    With a year, the first result with that name and that year. Without one,
    a name counts only when one game has it.
    """
    wanted = normalize(title)
    same = [r for r in results if normalize(r.name) == wanted]
    if year is not None:
        for result in same:
            if result.year == year:
                return result
        # SteamGridDB often has no release date: the one game with that name
        # and no year is still the match.
        undated = [r for r in same if r.year is None]
        return undated[0] if len(same) == 1 and undated else None
    return same[0] if len(same) == 1 else None


class Image:
    """One image SteamGridDB offers for a slot."""

    def __init__(self, image_id, url, thumb="", width=0, height=0, mime=""):
        self.id = int(image_id)
        self.url = str(url)
        self.thumb = str(thumb or url)
        self.width = int(width or 0)
        self.height = int(height or 0)
        self.mime = str(mime or "")

    def __repr__(self):
        return f"Image({self.id}, {self.url!r})"


# ----- the API ---------------------------------------------------------------

class Client:
    """SteamGridDB's API v2, authenticated with the user's key.

    ``opener`` is ``urllib.request.urlopen`` unless a test passes its own.
    """

    def __init__(self, key, opener=None):
        self.key = (key or "").strip()
        self._opener = opener

    def _open(self, request, timeout):
        if self._opener is not None:
            return self._opener(request, timeout=timeout)
        import urllib.request

        return urllib.request.urlopen(request, timeout=timeout)  # nosec B310

    def _request(self, url, auth, timeout=REQUEST_TIMEOUT_SECONDS):
        import http.client
        import urllib.error
        import urllib.request

        from openemux import __version__

        headers = {"User-Agent": f"OpenEmux/{__version__}"}
        if auth:
            headers["Authorization"] = f"Bearer {self.key}"
        request = urllib.request.Request(url, headers=headers)
        try:
            with self._open(request, timeout) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise AuthError("SteamGridDB refused the API key") from None
            if exc.code == 404:
                return None
            # 429 and the 5xx: stop the batch, say so.
            logger.info("steamgriddb: HTTP %s for %s", exc.code, url.split("?")[0])
            raise Unavailable(f"SteamGridDB answered HTTP {exc.code}") from None
        except (OSError, ValueError, http.client.HTTPException) as exc:
            # HTTPException: a connection cut mid-body (IncompleteRead) is not an OSError.
            logger.info("steamgriddb: not reached: %s", type(exc).__name__)
            raise Unavailable("SteamGridDB could not be reached") from None

    def _get(self, path, params=None):
        data = self._get_payload(path, params).get("data")
        return data if isinstance(data, list) else []

    def _get_payload(self, path, params=None):
        """The API's whole answer to ``path``: ``{"success", "data", ...}``."""
        import urllib.parse

        if not self.key:
            raise AuthError("No SteamGridDB API key")
        url = f"{API_URL}{path}"
        if params:
            url += "?" + urllib.parse.urlencode(params)
        body = self._request(url, auth=True)
        if body is None:
            return {"data": []}
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise Unavailable("SteamGridDB sent something unreadable") from None
        if not isinstance(payload, dict) or not payload.get("success"):
            raise Unavailable("SteamGridDB did not answer the request")
        return payload

    def search(self, term):
        """The games SteamGridDB has under ``term``, best first."""
        import urllib.parse

        term = str(term or "").strip()
        if not term:
            return []
        rows = self._get(f"/search/autocomplete/{urllib.parse.quote(term, safe='')}")
        results = []
        for row in rows:
            if isinstance(row, dict) and row.get("id") is not None and row.get("name"):
                results.append(
                    Result(row["id"], row["name"], year_of(row.get("release_date")), row.get("verified"))
                )
        return results

    def check_key(self):
        """True for a key SteamGridDB accepts; raises :class:`AuthError` for one it refuses."""
        self.search("Tetris")
        return True

    def images(self, slot, game_id, limit=CHOICES_PER_SLOT):
        """The first page of images of ``slot`` for ``game_id``, best first."""
        return self.image_page(slot, game_id, 0, limit)[0]

    def image_page(self, slot, game_id, page=0, limit=CHOICES_PER_SLOT):
        """One page of ``slot``'s images: ``(images, more)``.

        ``page`` counts from 0, as the API's does. ``more`` says whether a
        next page has anything: from the answer's ``total`` when it has one,
        else from a page that came back full.
        """
        endpoint, filters = SLOT_QUERIES[slot]
        page, limit = int(page), int(limit)
        params = {**COMMON_FILTERS, **filters, "limit": limit, "page": page}
        payload = self._get_payload(f"/{endpoint}/game/{int(game_id)}", params)
        rows = payload.get("data")
        rows = rows if isinstance(rows, list) else []
        total = payload.get("total")
        if isinstance(total, int) and not isinstance(total, bool):
            more = (page + 1) * limit < total
        else:
            more = len(rows) >= limit
        images = []
        for row in rows:
            if not isinstance(row, dict) or row.get("id") is None or not row.get("url"):
                continue
            if row.get("nsfw") or row.get("humor") or row.get("epilepsy"):
                continue
            images.append(Image(row["id"], row["url"], row.get("thumb"), row.get("width"),
                                row.get("height"), row.get("mime")))
        return images, more

    def fetch(self, url, timeout=REQUEST_TIMEOUT_SECONDS):
        """The bytes of an image on SteamGridDB's CDN (no key: it is public).

        Only ``https``: the URL comes from the API's answer, and urllib would
        also open ``file://`` and ``ftp://`` ones.
        """
        if not str(url).lower().startswith("https://"):
            raise Unavailable("The image is not on an https address")
        body = self._request(url, auth=False, timeout=timeout)
        if not body:
            raise Unavailable("The image is gone")
        return body

    def thumbnail(self, image):
        """The bytes of ``image``'s preview, with the shorter thumbnail timeout."""
        return self.fetch(image.thumb, timeout=THUMB_TIMEOUT_SECONDS)

    def download(self, url, target_stem):
        """Download an image to ``target_stem`` plus its extension; the path written."""
        body = self.fetch(url)
        ext = Path(url.split("?")[0]).suffix.lower()
        if ext == ".jpeg":
            ext = ".jpg"
        if ext not in _ART_EXTS:
            ext = ".png"
        target = Path(target_stem)
        target = target.with_name(target.name + ext)
        atomic_write_bytes(target, body)
        return target


# ----- the cache beside the library -------------------------------------------

def cache_dir(roms_dir, console):
    """Where a console's Steam artwork is kept: ``<console folder>/steam``."""
    return library_layout.console_dir(Path(roms_dir), console) / "steam"


def cached_art(directory, stem):
    """``{slot: path}`` of the images kept for ``stem``."""
    found = {}
    for slot in SLOTS:
        for ext in _ART_EXTS:
            path = Path(directory) / f"{stem}_{slot}{ext}"
            if path.is_file():
                found[slot] = path
                break
    return found


def clear_cached(directory, stem, slots=SLOTS):
    for slot in slots:
        for ext in _ART_EXTS:
            path = Path(directory) / f"{stem}_{slot}{ext}"
            try:
                path.unlink()
            except FileNotFoundError:
                pass


def store_image(client, image, directory, stem, slot):
    """Download ``image`` as ``slot`` of ``stem``, replacing what was kept."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    written = client.download(image.url, directory / f"{stem}_{slot}")
    for ext in _ART_EXTS:
        other = directory / f"{stem}_{slot}{ext}"
        if other != written and other.exists():
            other.unlink()
    return written


#: What :func:`fetch_art` says happened.
CACHED = "cached"
FETCHED = "fetched"
NO_MATCH = "no_match"


def fetch_art(client, title, year, directory, stem, choice=None, slots=DEFAULT_SLOTS):
    """The Steam artwork for one game: ``(art, choice, status)``.

    ``art`` maps slots to files in ``directory``; ``choice`` is what to
    remember (the SteamGridDB game and the image chosen per slot). Images
    already kept are used as they are: with all of ``slots`` kept, nothing is
    asked of the network. Raises :class:`AuthError` and :class:`Unavailable`
    for the caller to stop on.
    """
    choice = dict(choice or {})
    art = cached_art(directory, stem)
    missing = [slot for slot in slots if slot not in art]
    if not missing:
        return {s: art[s] for s in slots}, choice, CACHED
    game_id = choice.get("game")
    if not game_id:
        found = match(client.search(title), title, year)
        if found is None:
            return {s: art[s] for s in slots if s in art}, choice, NO_MATCH
        game_id = found.id
        choice = {"game": found.id, "name": found.name, "images": {}}
    picked = dict(choice.get("images") or {})
    for slot in missing:
        images = client.images(slot, game_id)
        if not images:
            continue
        image = next((i for i in images if i.id == picked.get(slot)), images[0])
        art[slot] = store_image(client, image, directory, stem, slot)
        picked[slot] = image.id
    choice["images"] = picked
    return {s: art[s] for s in slots if s in art}, choice, FETCHED
