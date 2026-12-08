"""libretro's cheat database, offered in the Cheats dialog (issue 1214).

libretro collects cheat codes in libretro-database's ``cht/`` folder: one
folder per system, named like the thumbnail folders (``Nintendo - Super
Nintendo Entertainment System``), and one or more ``.cht`` files per game,
named after its No-Intro or Redump name. A game often has one file per cheat
device: ``Super Mario World (USA).cht`` holds raw codes, ``Super Mario World
(USA) (Game Genie).cht`` the Game Genie ones.

The RetroArch buildbot serves the whole folder as one zip, the file
RetroArch's own "Update Cheats" fetches. It is downloaded only when the user
asks for it, kept whole and read in place: 40 MB on disk instead of 180 MB in
28,000 small files. The data is CC BY-SA 4.0 (libretro-database's licence);
the dialog names the source.

A game's file is found by name, best first: the exact name a checksum match
identified (``identified_name``, for when a game has one), the ROM's file
name, then the cleaned title compared with every game of the console, the
region of the ROM's file name winning ties. What a match gets wrong, the user
fixes by picking the game, which :class:`openemux.core.cheats.CheatStore`
remembers.

Nothing here touches the user's cheats: a code the user adds becomes an
ordinary cheat in ``cheats.json``.
"""

import email.utils
import http.client
import logging
import os
import re
import threading
import time
import zipfile
import zlib
from pathlib import Path, PurePosixPath

from openemux.core import cheats
from openemux.core.achievements_match import REGIONS, clean_title, file_tags
from openemux.core.systems import get_thumbnail_system

logger = logging.getLogger(__name__)

#: Where the buildbot serves the database: RetroArch's ``cheats.zip``.
DEFAULT_URL = "https://buildbot.libretro.com/assets/frontend/cheats.zip"

#: The file kept under OpenEmux's runtime directory.
DATABASE_FILENAME = "cheats.zip"

#: The download's size as the page states it before asking (39.4 MB measured
#: on 2026-12-08; the database grows slowly).
APPROX_SIZE_MB = 40

#: Past this age the page offers to check for new codes.
STALE_AFTER_DAYS = 30

#: A member bigger than this is not a cheat file (the biggest is 3 MB).
MAX_MEMBER_BYTES = 16 * 1024 * 1024

#: A download bigger than this is not the cheat database (it is 40 MB): it
#: stops rather than fill the disk.
MAX_DOWNLOAD_BYTES = 512 * 1024 * 1024

#: How many games a search lists.
SEARCH_LIMIT = 200

#: Copy buffer for the download.
CHUNK_BYTES = 256 * 1024

#: Cheat devices as the file names spell them, and the name shown for each.
DEVICES = {
    "game genie": "Game Genie",
    "gamegenie": "Game Genie",
    "action replay": "Action Replay",
    "pro action replay": "Pro Action Replay",
    "gameshark": "GameShark",
    "code breaker": "Code Breaker",
    "codebreaker": "Code Breaker",
    "game buster": "Game Buster",
    "xploder": "Xploder",
}

_DEVICE_SUFFIX = re.compile(r"^(.*?)\s*\(([^()]*)\)\s*$")
_CHT_LINE = re.compile(r"^\s*([A-Za-z0-9_]+)\s*=\s*(.*?)\s*$")
_CHT_KEY = re.compile(r"^cheat(\d+)_([a-z_]+)$")
_QUOTED = re.compile(r'^"([^"]*)"\s*(?:#.*)?$')


class CheatDatabaseError(Exception):
    """The database cannot be downloaded or read."""


class DownloadCancelled(CheatDatabaseError):
    """The download stopped because it was cancelled."""


# ----- names -----------------------------------------------------------------
def split_device(stem):
    """``(game, device)`` of a file stem; ``device`` is None for raw codes.

    ``"Contra III (USA) (Game Genie)"`` gives ``("Contra III (USA)", "Game
    Genie")``; ``"Contra III (USA)"`` gives ``("Contra III (USA)", None)``.
    """
    match = _DEVICE_SUFFIX.match(stem)
    if match:
        device = DEVICES.get(match.group(2).strip().lower())
        if device:
            return match.group(1), device
    return stem, None


#: The short region tags the PSP files use (``[US]``), by the region word.
SHORT_REGIONS = {"usa": "us", "europe": "eu", "japan": "jp"}


def _priority_index(name, region_priority):
    tags = file_tags(name)
    for index, region in enumerate(region_priority):
        word = str(region).strip().lower()
        if word in tags or SHORT_REGIONS.get(word) in tags:
            return index
    return len(region_priority)


def match_games(games, rom_path, title=None, identified_name=None, region_priority=()):
    """The games of ``games`` the ROM may be, best first; ``[]`` for none.

    ``identified_name`` is the game's exact No-Intro or Redump name when
    something identified it by checksum; it wins outright when the database
    has it. Then the ROM's file name, exact. Then every game whose cleaned
    title equals the ROM's cleaned title or file name, ranked by the regions
    they share with the file name, then ``region_priority``, then the tags
    they share.
    """
    by_folded = {}
    for game in games:
        by_folded.setdefault(game.casefold(), game)
    stem = PurePosixPath(str(rom_path).replace("\\", "/")).stem
    for exact in (identified_name, stem):
        if exact and exact.casefold() in by_folded:
            return [by_folded[exact.casefold()]]
    wanted = {clean_title(name) for name in (title, stem) if name} - {""}
    if not wanted:
        return []
    found = [game for game in games if clean_title(game) in wanted]
    mine = file_tags(PurePosixPath(str(rom_path).replace("\\", "/")).name)
    priority = tuple(region_priority or ())

    def key(game):
        theirs = file_tags(game)
        shared = mine & theirs
        return (
            -len(shared & REGIONS),
            _priority_index(game, priority),
            -len(shared),
            len(mine ^ theirs),
            game.lower(),
        )

    return sorted(found, key=key)


def search_games(games, query, limit=SEARCH_LIMIT):
    """The games holding every word of ``query``, by name; all for no words."""
    words = clean_title(query).split()
    found = [game for game in games if all(word in clean_title(game) for word in words)]
    found.sort(key=str.lower)
    return found[: max(0, int(limit))]


# ----- one file ----------------------------------------------------------------
def _unquote(value):
    quoted = _QUOTED.match(value)
    if quoted:
        return quoted.group(1)
    return value.split("#", 1)[0].strip()


def parse_entries(text):
    """The entries of a database ``.cht`` text, in file order.

    Each is ``{"name", "codes", "heading", "fits"}``: ``codes`` is the
    ``+``-joined value as the file has it, ``heading`` marks a name with no
    code (the DS files group codes under those), ``fits`` whether the codes
    survive :mod:`openemux.core.cheats`' caps uncut. RetroArch's memory-search
    cheats (an address and no code) are left out: only RetroArch's own
    handler applies them.
    """
    entries = {}
    declared = None
    for line in (text or "").splitlines():
        if line.lstrip().startswith("#"):
            continue
        match = _CHT_LINE.match(line)
        if not match:
            continue
        if match.group(1) == "cheats":
            try:
                declared = int(_unquote(match.group(2)))
            except ValueError:
                declared = None
            continue
        key = _CHT_KEY.match(match.group(1))
        if key:
            entries.setdefault(int(key.group(1)), {})[key.group(2)] = _unquote(match.group(2))
    result = []
    for index in sorted(entries):
        if declared is not None and index >= declared:
            continue
        entry = entries[index]
        name = " ".join(entry.get("desc", "").split())[: cheats.MAX_NAME_LENGTH]
        codes = entry.get("code", "").strip()
        if not codes:
            if name and "address" not in entry and entry.get("handler", "0") in ("", "0"):
                result.append({"name": name, "codes": "", "heading": True, "fits": False})
            continue
        result.append({
            "name": name or f"Cheat {index + 1}",
            "codes": codes,
            "heading": False,
            "fits": cheats.fits(codes),
        })
    return result


# ----- the database ---------------------------------------------------------------
class CheatDatabase:
    """The downloaded ``cheats.zip``: what it holds and how to get it.

    Safe to use from two threads: the dialog reads on a worker thread.
    """

    def __init__(self, path, url=DEFAULT_URL, timeout=30, clock=time.time, urlopen=None):
        self.path = Path(path)
        self.url = url
        self.timeout = max(5, int(timeout))
        self._clock = clock
        self._urlopen = urlopen
        self._lock = threading.RLock()
        self._index = None
        self._index_stamp = None

    # ----- state ------------------------------------------------------------
    def available(self):
        """Whether the database has been downloaded."""
        return self.path.is_file()

    def age_days(self):
        """Days since the buildbot last rebuilt the copy kept; None without one."""
        try:
            mtime = self.path.stat().st_mtime
        except OSError:
            return None
        return max(0.0, (self._clock() - mtime) / 86400)

    def stale(self):
        """Whether the copy kept is old enough to look for a newer one."""
        age = self.age_days()
        return age is not None and age > STALE_AFTER_DAYS

    # ----- the network ------------------------------------------------------
    def _open(self, request):
        if self._urlopen is not None:
            return self._urlopen(request, timeout=self.timeout)
        # Imported here: urllib.request brings ssl with it, and only a press
        # of the page's buttons needs it.
        import urllib.request

        # url is the configured https RetroArch buildbot link
        return urllib.request.urlopen(request, timeout=self.timeout)  # nosec B310

    @staticmethod
    def _request(url, method="GET"):
        import urllib.request

        return urllib.request.Request(url, method=method, headers={"User-Agent": "OpenEmux"})

    @staticmethod
    def _last_modified(headers):
        value = headers.get("Last-Modified") if headers is not None else None
        if not value:
            return None
        try:
            return email.utils.parsedate_to_datetime(value).timestamp()
        except (TypeError, ValueError):
            return None

    def download(self, on_progress=None, cancel_event=None):
        """Fetch the database, replacing the copy kept only once it is whole.

        ``on_progress(done, total)`` gets bytes so far and the size (None
        when the server does not say). Raises :class:`DownloadCancelled` when
        ``cancel_event`` is set, :class:`CheatDatabaseError` on any failure;
        either way the copy kept, if any, is untouched.
        """
        part = self.path.with_name(self.path.name + ".part")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self._open(self._request(self.url)) as response:
                stamp = self._last_modified(response.headers)
                total = response.headers.get("Content-Length")
                total = int(total) if total and str(total).isdigit() else None
                done = 0
                with open(part, "wb") as handle:
                    while True:
                        if cancel_event is not None and cancel_event.is_set():
                            raise DownloadCancelled("cancelled")
                        chunk = response.read(CHUNK_BYTES)
                        if not chunk:
                            break
                        done += len(chunk)
                        if done > MAX_DOWNLOAD_BYTES:
                            raise CheatDatabaseError("the download is too big for the cheat database")
                        handle.write(chunk)
                        if on_progress is not None:
                            on_progress(done, total)
            with zipfile.ZipFile(part) as archive:
                if not any(name.endswith(".cht") for name in archive.namelist()):
                    raise CheatDatabaseError("the download holds no cheat files")
            if stamp is not None:
                os.utime(part, (stamp, stamp))
            os.replace(part, self.path)
        except CheatDatabaseError:
            self._discard(part)
            raise
        except (OSError, ValueError, zipfile.BadZipFile, http.client.HTTPException) as exc:
            # HTTPException: a chunked reply cut short (IncompleteRead) or a
            # garbled one; neither is an OSError.
            self._discard(part)
            raise CheatDatabaseError(str(exc)) from exc
        with self._lock:
            self._index = None
        logger.info("cheat database downloaded: path=%s bytes=%d", self.path, done)

    @staticmethod
    def _discard(path):
        try:
            path.unlink()
        except OSError:
            pass

    def newer_available(self):
        """Whether the buildbot has a newer database than the copy kept.

        One HEAD request. No copy kept counts as newer; a server that does
        not date its file counts as not. Raises :class:`CheatDatabaseError`
        when the server cannot be reached.
        """
        try:
            mtime = self.path.stat().st_mtime
        except OSError:
            return True
        try:
            with self._open(self._request(self.url, method="HEAD")) as response:
                stamp = self._last_modified(response.headers)
        except (OSError, ValueError, http.client.HTTPException) as exc:
            raise CheatDatabaseError(str(exc)) from exc
        return stamp is not None and stamp > mtime + 1

    # ----- reading ----------------------------------------------------------
    def _games_by_folder(self):
        """``{folder: {game: [stem, ...]}}``, read once per copy of the zip."""
        try:
            stat = self.path.stat()
        except OSError:
            return {}
        stamp = (stat.st_mtime_ns, stat.st_size)
        with self._lock:
            if self._index is not None and self._index_stamp == stamp:
                return self._index
            index = {}
            try:
                with zipfile.ZipFile(self.path) as archive:
                    names = archive.namelist()
            except (OSError, zipfile.BadZipFile) as exc:
                logger.warning("cheat database unreadable: path=%s error=%s", self.path, exc)
                names = []
            for name in names:
                parts = name.split("/")
                if len(parts) != 2 or not parts[1].lower().endswith(".cht"):
                    continue
                stem = parts[1][: -len(".cht")]
                game, _device = split_device(stem)
                index.setdefault(parts[0], {}).setdefault(game, []).append(stem)
            self._index, self._index_stamp = index, stamp
            return index

    def _folder(self, console):
        return get_thumbnail_system(console)

    def has_console(self, console):
        """Whether the database has a folder for ``console``."""
        folder = self._folder(console)
        return bool(folder) and folder in self._games_by_folder()

    def games(self, console):
        """Every game the database has codes for on ``console``, by name."""
        return sorted(self._games_by_folder().get(self._folder(console) or "", {}), key=str.lower)

    def files(self, console, game):
        """``[(stem, device)]`` of one game: raw codes first, then by device."""
        stems = self._games_by_folder().get(self._folder(console) or "", {}).get(game, [])
        found = [(stem, split_device(stem)[1]) for stem in stems]
        found.sort(key=lambda item: (item[1] is not None, (item[1] or "").lower(), item[0].lower()))
        return found

    def match(self, console, rom_path, title=None, identified_name=None, region_priority=()):
        """:func:`match_games` over ``console``'s games."""
        return match_games(self.games(console), rom_path, title, identified_name, region_priority)

    def search(self, console, query, limit=SEARCH_LIMIT):
        """:func:`search_games` over ``console``'s games."""
        return search_games(self.games(console), query, limit)

    def read(self, console, stem):
        """:func:`parse_entries` of one file; :class:`CheatDatabaseError` if unreadable."""
        member = f"{self._folder(console)}/{stem}.cht"
        try:
            with zipfile.ZipFile(self.path) as archive:
                info = archive.getinfo(member)
                if info.file_size > MAX_MEMBER_BYTES:
                    raise CheatDatabaseError(f"{member}: too big for a cheat file")
                data = archive.read(info)
        except CheatDatabaseError:
            raise
        except (OSError, KeyError, ValueError, EOFError, NotImplementedError, RuntimeError,
                zipfile.BadZipFile, zlib.error) as exc:
            # A damaged copy fails in zlib or as a compression the zipfile
            # module lacks: still "unreadable", never a dead worker thread.
            raise CheatDatabaseError(str(exc)) from exc
        return parse_entries(data.decode("utf-8-sig", errors="replace"))


def database_for(config_manager):
    """The cheat database of a running app, under its runtime directory."""
    settings = config_manager.get_retroarch_updater_settings()
    return CheatDatabase(
        Path(config_manager.get_runtime_dir()) / DATABASE_FILENAME,
        url=settings.get("cheats_url") or DEFAULT_URL,
        timeout=settings.get("request_timeout_sec", 30),
    )
