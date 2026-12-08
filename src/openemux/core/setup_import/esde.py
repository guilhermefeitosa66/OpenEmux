"""ES-DE's ``gamelist.xml`` files and covers, read for an import (issue 1173).

As ES-DE 3.x documents them (``INSTALL.md``, "gamelist.xml"): one file per
system in ``<ES-DE>/gamelists/<system>/``. A ``path`` starts with ``./``
(below the system's ROM folder) or is absolute. ``rating`` is 0 to 1 in
tenths, ``releasedate`` and ``lastplayed`` are ``%Y%m%dT%H%M%S``,
``playcount`` and ``playtime`` (seconds, since 3.4.0) are integers, and
``favorite`` is ``true``/``false``. Values equal to the default are not
written at all. Covers are files in ``downloaded_media/<system>/covers/``
named after the ROM's path below the system folder, without its extension.

Descriptions and scraped names are read by nobody yet: OpenEmux has no
description field, and a lookup never sets a game's title (the maintainer's
call on issue 1173; see :data:`IMPORT_NAMES`).
"""

import logging
import math
import xml.etree.ElementTree as ET  # nosec B405 - local files the user chose
from pathlib import Path

from openemux.core.library_layout import console_for_folder_name
from openemux.core.setup_import.model import SOURCE_ESDE, Entry
from openemux.core.setup_import.retroarch import parse_local_time

logger = logging.getLogger(__name__)

DATE_FORMAT = "%Y%m%dT%H%M%S"
COVER_EXTS = ("png", "jpg", "webp")
GAMELIST = "gamelist.xml"

#: Whether ES-DE's ``name`` fills an empty title. Off: like the ScreenScraper
#: lookup, an import does not rename games (issue 1173, open question 3).
IMPORT_NAMES = False

#: ES-DE's tags and the OpenEmux field each one fills.
TEXT_FIELDS = {
    "developer": "developer",
    "publisher": "publisher",
    "genre": "genre",
    "players": "players",
}


def _read_xml(path):
    """A file of ES-DE's as one element, or None when unreadable.

    ES-DE writes files with more than one top-level element (the settings,
    and a gamelist's ``<alternativeEmulator>`` before ``<gameList>``), so the
    content is wrapped in a root of its own.
    """
    try:
        # utf-8-sig: a file saved with a byte-order mark is still read.
        text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return None
    if text.lstrip().startswith("<?xml"):
        text = text.split("?>", 1)[1]
    try:
        return ET.fromstring(f"<root>{text}</root>")  # nosec B314 - local file
    except ET.ParseError:
        return None


def read_settings(path):
    """``es_settings.xml`` as ``{name: value}``; empty when unreadable."""
    root = _read_xml(path)
    if root is None:
        return {}
    return {
        node.get("name"): node.get("value", "")
        for node in root
        if node.get("name")
    }


def stars(rating):
    """ES-DE's 0-1 rating as OpenEmux's ``"1"`` to ``"5"``, half up; ``""``
    for unrated."""
    try:
        value = float(rating)
    except (TypeError, ValueError):
        return ""
    if not math.isfinite(value) or value <= 0:
        return ""
    return str(min(5, max(1, math.floor(value * 5 + 0.5))))


def release_date(text):
    """``19950311T000000`` as ``1995-03-11``; ``""`` when it is not a date."""
    text = str(text or "").strip()
    digits = text[:8]
    if len(digits) != 8 or not digits.isdigit() or digits[:4] == "0000":
        return ""
    year, month, day = digits[:4], digits[4:6], digits[6:8]
    if month == "00":
        return year
    if day == "00":
        return f"{year}-{month}"
    return f"{year}-{month}-{day}"


def _count(text):
    try:
        return max(0, int(str(text).strip()))
    except (TypeError, ValueError):
        return 0


def _text(node, tag):
    return (node.findtext(tag) or "").strip()


def find_cover(media_dir, system, relative, name):
    """The ES-DE cover of a game, or None."""
    if media_dir is None:
        return None
    folder = Path(media_dir) / system / "covers"
    stem = str(Path(relative).with_suffix("")) if relative else name
    base = folder.resolve()
    for ext in COVER_EXTS:
        candidate = folder / f"{stem}.{ext}"
        # A path with "../" in the gamelist must not pick a file from
        # outside the covers folder.
        if candidate.is_file() and candidate.resolve().is_relative_to(base):
            return str(candidate)
    return None


def _entry(game, system, consoles, rom_dir, media_dir):
    raw = _text(game, "path")
    if not raw:
        return None
    relative = None
    if raw.startswith("./"):
        relative = raw[2:]
        path = str(Path(rom_dir) / system / relative) if rom_dir else None
    elif Path(raw).is_absolute():
        path = raw
    else:
        return None
    name = Path(raw).stem
    fields = {}
    for tag, field in TEXT_FIELDS.items():
        value = _text(game, tag)
        if value:
            fields[field] = value
    date = release_date(_text(game, "releasedate"))
    if date:
        fields["release_date"] = date
    if IMPORT_NAMES and _text(game, "name"):
        fields["title"] = _text(game, "name")
    return Entry(
        source=SOURCE_ESDE,
        name=name,
        label=Path(raw).name,
        path=path,
        relative=relative,
        consoles=consoles,
        system=system,
        play_seconds=float(_count(_text(game, "playtime"))),
        play_count=_count(_text(game, "playcount")),
        last_played=parse_local_time(_text(game, "lastplayed"), DATE_FORMAT),
        favorite=_text(game, "favorite").lower() == "true",
        rating=stars(_text(game, "rating")),
        fields=fields,
        cover=find_cover(media_dir, system, relative, name),
    )


def read_gamelist(path, system, rom_dir=None, media_dir=None):
    """The :class:`Entry` of every ``<game>`` in one system's file."""
    root = _read_xml(path)
    if root is None:
        return []
    console = console_for_folder_name(system)
    consoles = (console,) if console else ()
    entries = []
    for game in root.iter("game"):
        entry = _entry(game, system, consoles, rom_dir, media_dir)
        if entry is not None:
            entries.append(entry)
    return entries


def collect(setup):
    """Every :class:`Entry` an ES-DE setup has to give."""
    entries = []
    try:
        systems = sorted(child for child in setup.gamelists.iterdir() if child.is_dir())
    except OSError:
        systems = []
    for folder in systems:
        gamelist = folder / GAMELIST
        if gamelist.is_file():
            entries.extend(read_gamelist(gamelist, folder.name, setup.roms, setup.media))
    logger.info("setup import read es-de: gamelists=%s entries=%d", setup.gamelists, len(entries))
    return entries
