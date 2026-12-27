"""RetroArch's runtime logs and playlists, read for an import (issue 1173).

Formats as RetroArch 1.22.2 writes them (``runtime_file.c``, ``playlist.c``):

* a runtime log (``.lrtl``) is JSON whose values are all strings:
  ``runtime`` ``"H:MM:SS"`` (hours not padded), ``last_played``
  ``"YYYY-MM-DD HH:MM:SS"`` in local time, and since 1.22.0 ``play_count``.
  Its file name is the content's file name with ``.lrtl`` (for a zip, the
  file inside it); no path is stored. Per-core logs sit in a folder named
  after the core's ``corename``; the aggregate log has no folder.
* a playlist (``.lpl``) is JSON with ``items``: ``path`` (``a.zip#b.sfc``
  for a file in an archive), ``crc32`` (``"XXXXXXXX|crc"`` or ``"DETECT"``)
  and ``db_name`` (``"Nintendo - Game Boy.lpl"``).

Every reader is tolerant: a file that cannot be read gives nothing, never an
exception, so one broken log does not stop the import.
"""

import json
import logging
import re
from datetime import datetime
from pathlib import Path

from openemux.core.setup_import.model import SOURCE_RETROARCH, Entry
from openemux.core.systems import SYSTEMS

logger = logging.getLogger(__name__)

RUNTIME_SUFFIX = ".lrtl"
PLAYLIST_SUFFIX = ".lpl"
LAST_PLAYED_FORMAT = "%Y-%m-%d %H:%M:%S"
FAVORITES_FILE = "content_favorites.lpl"

_CFG_LINE = re.compile(r'^\s*([A-Za-z0-9_]+)\s*=\s*"?(.*?)"?\s*$')
_RUNTIME = re.compile(r"^(\d+):(\d{1,2}):(\d{1,2})$")
# RetroArch's ``archive#member``: the ``#`` right after an archive extension.
# Any other ``#`` belongs to a file or folder name (issue 1440).
_ARCHIVE_DELIM = re.compile(r"\.(?:zip|7z|apk)#", re.IGNORECASE)


def read_cfg(path):
    """``retroarch.cfg`` as ``{key: value}``; empty when unreadable."""
    values = {}
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return values
    for line in lines:
        match = _CFG_LINE.match(line)
        if match:
            values[match.group(1)] = match.group(2)
    return values


def cfg_dir(value):
    """A directory setting of ``retroarch.cfg``, or None for "default"."""
    value = (value or "").strip()
    if not value or value == "default":
        return None
    return Path(value).expanduser()


def _normalize(text):
    return re.sub(r"[^0-9a-z]", "", str(text).casefold())


def _core_stem(filename):
    stem = Path(filename).stem
    return stem[: -len("_libretro")] if stem.endswith("_libretro") else stem


_BY_THUMBNAIL = {}
_BY_CORE = {}
for _system in SYSTEMS:
    _BY_THUMBNAIL.setdefault(_system["thumbnail_system"].casefold(), []).append(_system["id"])
    for _core in _system.get("runtime_core_candidates", ()):
        _BY_CORE.setdefault(_normalize(_core_stem(_core)), []).append(_system["id"])


def consoles_for_db_name(db_name):
    """The consoles a playlist's ``db_name`` names: ``"Nintendo - Game
    Boy.lpl"`` is ``("GB",)``. Empty when it names none."""
    name = str(db_name or "")
    if name.lower().endswith(PLAYLIST_SUFFIX):
        name = name[: -len(PLAYLIST_SUFFIX)]
    return tuple(_BY_THUMBNAIL.get(name.strip().casefold(), ()))


def consoles_for_core(core_name):
    """The consoles whose cores include ``core_name`` (``"Snes9x"``,
    ``"Genesis Plus GX"``). Only a hint: empty for a core OpenEmux does not
    ship, and the game is then looked for on every console."""
    return tuple(_BY_CORE.get(_normalize(core_name), ()))


def parse_runtime(text):
    """``"H:MM:SS"`` as seconds; 0 when it is not one."""
    match = _RUNTIME.match(str(text or "").strip())
    if not match:
        return 0
    hours, minutes, seconds = (int(part) for part in match.groups())
    return hours * 3600 + minutes * 60 + seconds


def parse_local_time(text, fmt):
    """A local date-time string as epoch seconds; 0 when it is not one."""
    try:
        return datetime.strptime(str(text or "").strip(), fmt).timestamp()
    except (ValueError, OverflowError, OSError):
        return 0.0


def _as_count(value):
    try:
        return max(0, int(str(value).strip()))
    except (TypeError, ValueError):
        return 0


def read_runtime_log(path):
    """``(seconds, play_count, last_played)`` of a ``.lrtl``, or None."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    return (
        parse_runtime(data.get("runtime")),
        _as_count(data.get("play_count")),
        parse_local_time(data.get("last_played"), LAST_PLAYED_FORMAT),
    )


def split_content_path(path):
    """``(file, name)`` of a playlist path: ``a.zip#Game.sfc`` is the file
    ``a.zip`` holding a game named ``Game``. A ``#`` that does not follow an
    archive extension is part of the name: ``Game #2.sfc`` is one file."""
    text = str(path or "")
    delim = _ARCHIVE_DELIM.search(text)
    if delim is None:
        archive, inner = text, ""
    else:
        archive, inner = text[: delim.end() - 1], text[delim.end():]
    return archive, Path((inner or archive).replace("\\", "/")).stem


def read_playlist(path):
    """A playlist's items as dicts with ``path``, ``name``, ``crc32`` and
    ``consoles``. Empty for a file that is not a JSON playlist (RetroArch's
    old six-line format included)."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return []
    fallback = consoles_for_db_name(Path(path).name)
    found = []
    for item in items:
        if not isinstance(item, dict) or not item.get("path"):
            continue
        file_path, name = split_content_path(item["path"])
        if not name:
            continue
        crc, _bar, kind = str(item.get("crc32") or "").partition("|")
        found.append(
            {
                "path": file_path,
                "name": name,
                "crc32": crc.upper() if kind == "crc" and len(crc) == 8 else None,
                "consoles": consoles_for_db_name(item.get("db_name")) or fallback,
            }
        )
    return found


def _playlists(playlist_dir):
    if playlist_dir is None:
        return []
    found = []
    for folder in (playlist_dir, playlist_dir / "builtin"):
        found.extend(sorted(folder.glob("*" + PLAYLIST_SUFFIX)))
    return found


def _runtime_logs(log_dir):
    """``(core or None, path)`` for every log: the aggregate ones first."""
    if log_dir is None:
        return []
    try:
        children = sorted(log_dir.iterdir())
    except OSError:
        return []
    found = []
    for child in children:
        if child.suffix == RUNTIME_SUFFIX and child.is_file():
            found.append((None, child))
        elif child.is_dir():
            found.extend((child.name, log) for log in sorted(child.glob("*" + RUNTIME_SUFFIX)))
    return found


def _item_for(items_by_name, name, hint):
    """The one playlist item a runtime log called ``name`` is, or None."""
    candidates = items_by_name.get(name.casefold(), [])
    if hint:
        candidates = [
            item for item in candidates
            if not item["consoles"] or set(item["consoles"]) & set(hint)
        ]
    if len({item["path"] for item in candidates}) != 1:
        return None
    return candidates[0]


def collect(setup):
    """Every :class:`Entry` a RetroArch setup has to give.

    A game played with two cores has a log per core: their times add up.
    With aggregate logging also on, the same sessions are in the aggregate
    log too, so the larger of the two totals is kept, never their sum.
    """
    items = []
    for playlist in _playlists(setup.playlists):
        items.extend(read_playlist(playlist))
    items_by_name = {}
    for item in items:
        items_by_name.setdefault(item["name"].casefold(), []).append(item)

    groups = {}
    for core, path in _runtime_logs(setup.logs):
        read = read_runtime_log(path)
        if read is None:
            continue
        name = path.stem
        hint = consoles_for_core(core) if core else ()
        item = _item_for(items_by_name, name, hint)
        key = item["path"] if item else (name.casefold(), hint)
        group = groups.setdefault(
            key,
            {"name": name, "item": item, "hint": hint, "cores": [0, 0], "aggregate": [0, 0], "last": 0.0},
        )
        totals = group["cores"] if core else group["aggregate"]
        totals[0] += read[0]
        totals[1] += read[1]
        group["last"] = max(group["last"], read[2])

    entries = []
    for group in groups.values():
        item = group["item"] or {}
        entries.append(
            Entry(
                source=SOURCE_RETROARCH,
                name=group["name"],
                label=Path(item["path"]).name if item else group["name"],
                path=item.get("path"),
                consoles=tuple(item.get("consoles") or group["hint"]),
                crc32=item.get("crc32"),
                play_seconds=float(max(group["cores"][0], group["aggregate"][0])),
                play_count=max(group["cores"][1], group["aggregate"][1]),
                last_played=group["last"],
            )
        )

    if setup.favorites is not None:
        for item in read_playlist(setup.favorites):
            entries.append(
                Entry(
                    source=SOURCE_RETROARCH,
                    name=item["name"],
                    label=Path(item["path"]).name,
                    path=item["path"],
                    consoles=item["consoles"],
                    crc32=item["crc32"],
                    favorite=True,
                )
            )
    logger.info(
        "setup import read retroarch: playlists=%s logs=%s entries=%d",
        setup.playlists, setup.logs, len(entries),
    )
    return entries
