"""The offline database: libretro-database's facts, by CRC32 (issue 1217).

``data/game_facts.tsv`` ships with the app, built by
``tools/build_game_facts.py`` from libretro-database's ``metadat/`` (CC BY-SA
4.0, credited in the file's header and in ``THIRD_PARTY_NOTICES.md``). One
line per console and CRC32: developer, publisher, genre, franchise, release
year and month, and the number of players.

No network, no account and no quota, so a lookup still fills those fields
when ScreenScraper is off, out of quota or unreachable. A game is found by
the CRC32 its file has as stored (for a ``.zip``, the ROM inside it, read
from the archive's directory for free); headered files (iNES, copier-headered
SNES) match once the headerless checksum of issue 1211 exists.

The file is read once, on the first lookup, and kept in memory.
"""

import logging
import threading
from pathlib import Path

from openemux.core.arcade import is_arcade
from openemux.core.game_metadata import LOOKUP_FOUND, LOOKUP_NOT_FOUND
from openemux.core.hasher import rom_identity
from openemux.core.metadata_sources import SOURCE_LIBRETRO, UNAVAILABLE_NO_DATA, Answer
from openemux.core.systems import get_supported_extensions, resolve_system_id

logger = logging.getLogger(__name__)

FACTS_FILE = Path(__file__).resolve().parent.parent.parent / "data" / "game_facts.tsv"

#: The file's columns after the console and the CRC.
COLUMNS = ("developer", "publisher", "genre", "franchise", "releaseyear", "releasemonth", "maxusers")

#: Disc images and their sheets are never hashed: a .chd or .iso is
#: gigabytes to read, and its checksum (or a sheet's) is not a track CRC the
#: database lists, so it could only ever come back "not found".
DISC_EXTENSIONS = frozenset(
    (".chd", ".cue", ".gdi", ".cdi", ".iso", ".m3u", ".ccd", ".pbp", ".cso", ".rvz", ".gcm", ".ciso")
)


def facts_fields(row):
    """Our metadata fields from one line's columns (``{column: value}``)."""
    fields = {
        "developer": row.get("developer", ""),
        "publisher": row.get("publisher", ""),
        "genre": row.get("genre", ""),
        "series": row.get("franchise", ""),
    }
    year = row.get("releaseyear", "")
    if year.isdigit() and len(year) == 4:
        month = row.get("releasemonth", "")
        if month.isdigit() and 1 <= int(month) <= 12:
            fields["release_date"] = f"{year}-{int(month):02d}"
        else:
            fields["release_date"] = year
    users = row.get("maxusers", "")
    if users.isdigit() and int(users) > 0:
        # Written the way ScreenScraper writes it: "1-4", or "1".
        fields["players"] = "1" if int(users) == 1 else f"1-{int(users)}"
    return {key: value for key, value in fields.items() if value}


def parse_facts(lines):
    """``{console: {crc32: fields}}`` from the file's lines. Comment lines,
    the column header and malformed lines are skipped."""
    table = {}
    for line in lines:
        if not line or line.startswith("#"):
            continue
        parts = line.rstrip("\n").split("\t")
        if len(parts) != 2 + len(COLUMNS) or parts[0] == "console":
            continue
        console, crc = parts[0], parts[1].upper()
        fields = facts_fields(dict(zip(COLUMNS, parts[2:])))
        if fields:
            table.setdefault(console, {})[crc] = fields
    return table


class LibretroSource:
    id = SOURCE_LIBRETRO
    fields = ("developer", "publisher", "genre", "series", "players", "release_date")

    def __init__(self, facts_file=FACTS_FILE):
        self.facts_file = Path(facts_file)
        self._lock = threading.Lock()
        self._table = None

    def unavailable(self, settings):
        return None if self.facts_file.is_file() else UNAVAILABLE_NO_DATA

    def new_run(self):
        return None

    def problem(self, run):
        return None

    def table(self):
        """The whole file, read on first use; ``{}`` when it cannot be."""
        with self._lock:
            if self._table is None:
                try:
                    with open(self.facts_file, encoding="utf-8") as handle:
                        self._table = parse_facts(handle)
                except OSError as exc:
                    logger.warning("offline game info unreadable: %s", exc)
                    self._table = {}
                logger.info(
                    "offline game info loaded: consoles=%d games=%d",
                    len(self._table),
                    sum(len(games) for games in self._table.values()),
                )
            return self._table

    def lookup(self, game, ids, run, settings=None, opener=None):
        console = resolve_system_id(game.console)
        games = self.table().get(console)
        if not games or not game.path or is_arcade(console) or Path(game.path).suffix.lower() in DISC_EXTENSIONS:
            return Answer({}, {}, None, LOOKUP_NOT_FOUND)
        crc = rom_identity(game.path, get_supported_extensions(console)).crc32
        fields = games.get((crc or "").upper())
        if not fields:
            return Answer({}, {}, None, LOOKUP_NOT_FOUND)
        return Answer(dict(fields), {}, "checksum", LOOKUP_FOUND)
