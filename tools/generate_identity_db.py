#!/usr/bin/env python3
"""Build the dump list from No-Intro and Redump DAT files (issue 1211).

Reads a folder of Logiqx XML DATs -- No-Intro's from Dat-o-Matic, Redump's
from redump.info, downloaded by hand: neither site wants automated clients --
and writes ``identity.db.zip``, the small SQLite file
``openemux.core.identity`` reads. Only names and checksums go in, and only for
the consoles OpenEmux has.

Usage:
    python3 tools/generate_identity_db.py --dats <dir> \\
        [--output src/openemux/data/identity.db.zip]

Reproducible: the same DATs give the same bytes (rows sorted, a fixed zip
timestamp), and nothing touches the network. Unlike ``generate_name_db.py``
it imports the app's ``systems`` and ``rom_naming``, so the console names and
the region and version parsing are the app's own.

No-Intro's DATs come under its Data Usage License (free use and
redistribution, no attribution required) and Redump's data is public domain;
``THIRD_PARTY_NOTICES.md`` names both anyway.
"""

import argparse
import hashlib
import logging
import re
import sqlite3
import sys
import tempfile
import xml.etree.ElementTree as ElementTree
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from openemux.core import rom_naming  # noqa: E402
from openemux.core.identity import (  # noqa: E402
    DB_FILENAME,
    FORMAT_VERSION,
    SCHEMA,
    SOURCE_NO_INTRO,
    SOURCE_REDUMP,
)
from openemux.core.systems import SYSTEMS  # noqa: E402

logger = logging.getLogger("generate_identity_db")

DEFAULT_OUTPUT = ROOT / "src" / "openemux" / "data" / "identity.db.zip"

#: The zip's timestamp, fixed so a rebuild from the same DATs is the same file.
ZIP_DATE = (2020, 1, 1, 0, 0, 0)

#: DAT names that are not a console's libretro thumbnail name. No-Intro
#: publishes some consoles in several variants; the one named here is the one
#: whose checksums match how ``hasher`` reads a file: the data without its
#: header (NES, Atari 7800, Lynx, FDS), a Nintendo 64 image in big-endian
#: order, a DS cartridge decrypted. The other variants (``(Headered)``,
#: ``(A78)``, ``(LNX)``, ``(ByteSwapped)``, ``(Encrypted)``...) are left out,
#: or every game would be listed twice.
SYSTEM_ALIASES = {
    "Atari - Atari 2600": "A2600",
    "Atari - Atari 5200": "A5200",
    "Atari - Atari 7800 (BIN)": "A7800",
    "Atari - Atari Lynx (LYX)": "LYNX",
    "Bandai - WonderSwan Color": "WS",
    "Magnavox - Odyssey 2": "O2",
    "NEC - PC Engine - TurboGrafx-16": "PCE",
    "NEC - PC Engine CD & TurboGrafx CD": "PCECD",
    "Nintendo - Family Computer Disk System (FDS)": "FDS",
    "Nintendo - Nintendo 64 (BigEndian)": "N64",
    "Nintendo - Nintendo DS (Decrypted)": "NDS",
    "Nintendo - Nintendo Entertainment System (Headerless)": "FC",
    "SNK - NeoGeo Pocket": "NGP",
    "SNK - NeoGeo Pocket Color": "NGP",
    "Sega - Mega CD & Sega CD": "MCD",
    "Sega - Mega Drive - Genesis": "MD",
    "Sega - SG-1000 - SC-3000": "SG1000",
}

#: Notes a DAT name may carry after the console's name that do not change
#: what is in it; any other note is a variant, which only an alias admits.
NEUTRAL_NOTES = ("parent-clone",)

#: A disc's sheet, which Redump lists beside the tracks: a user's sheet
#: differs in spacing and naming, so only the tracks are compared.
SHEET_SUFFIXES = (".cue", ".gdi")

_LAST_NOTE = re.compile(r"\s*\(([^()]*)\)\s*$")
_LANGUAGES_TAG = re.compile(r"\(([A-Z][a-z](?:[,+][A-Z][a-z])*)\)")
_TAG = re.compile(r"\(([^()]*)\)")
_DATE_NOTE = re.compile(r"[0-9][0-9 :.-]*")


def system_ids():
    """DAT system name -> OpenEmux system id."""
    known = {system["thumbnail_system"]: system["id"] for system in SYSTEMS if system.get("thumbnail_system")}
    known.update(SYSTEM_ALIASES)
    return known


def system_for(dat_name, known):
    """The system id of a DAT's header name, or None.

    An exact name (a thumbnail name or an alias), dropping trailing notes one
    at a time while they are neutral: a ``(Parent-Clone)``
    or a date. A format note (``(Headered)``, ``(ByteSwapped)``, ``(Video)``)
    is a different variant of the console's list, and is skipped unless
    :data:`SYSTEM_ALIASES` names it.
    """
    name = (dat_name or "").strip()
    while name not in known:
        last = _LAST_NOTE.search(name)
        if last is None:
            return None
        note = last.group(1).strip().casefold()
        if note not in NEUTRAL_NOTES and not _DATE_NOTE.fullmatch(note):
            return None
        name = name[: last.start()].strip()
    return known[name]


def source_for(header):
    """Redump or No-Intro, from the header's homepage, url or author."""
    text = " ".join(
        (header.findtext(field) or "") for field in ("homepage", "url", "author", "description")
    ).lower()
    return SOURCE_REDUMP if "redump" in text else SOURCE_NO_INTRO


def region_of(name):
    for match in _TAG.finditer(name):
        parts = [part.strip() for part in match.group(1).split(",")]
        if parts and all(part.casefold() in rom_naming.REGION_WORDS for part in parts):
            return ", ".join(parts)
    return ""


def languages_of(name):
    match = _LANGUAGES_TAG.search(name)
    return ", ".join(re.split(r"[,+]", match.group(1))) if match else ""


def describe(name):
    """``(region, languages, revision, game_key)`` from a dump's name."""
    return (
        region_of(name),
        languages_of(name),
        rom_naming.version_from_file_name(name),
        rom_naming.base_title(name).casefold(),
    )


def read_dat(path, known):
    """``(system, source, dat label, [(name, [(size, crc, sha1)])])``, or None."""
    try:
        root = ElementTree.parse(path).getroot()
    except (ElementTree.ParseError, OSError) as exc:
        logger.warning("skipped %s: %s", path.name, exc)
        return None
    header = root.find("header")
    if header is None:
        logger.warning("skipped %s: no header", path.name)
        return None
    label = (header.findtext("name") or "").strip()
    system = system_for(label, known)
    if system is None:
        logger.warning("skipped %s: no console for %r", path.name, label)
        return None
    games = []
    for game in list(root.iter("game")) + list(root.iter("machine")):
        files = []
        for rom in game.iter("rom"):
            if (rom.get("name") or "").lower().endswith(SHEET_SUFFIXES):
                continue
            try:
                size = int(rom.get("size") or "")
            except ValueError:
                continue
            crc = (rom.get("crc") or "").upper()
            if not crc:
                continue
            files.append((size, crc, (rom.get("sha1") or "").upper() or None))
        name = (game.get("name") or "").strip()
        if name and files:
            games.append((name, sorted(files)))
    version = (header.findtext("version") or "").strip()
    return system, source_for(header), f"{label} {version}".strip(), games


def collect(dats_dir):
    """Every dump of every DAT in ``dats_dir``, sorted, plus the DATs' labels."""
    known = system_ids()
    dumps, labels = [], []
    paths = sorted(p for p in Path(dats_dir).iterdir() if p.suffix.lower() in (".dat", ".xml"))
    for path in paths:
        read = read_dat(path, known)
        if read is None:
            continue
        system, source, label, games = read
        labels.append(label)
        for name, files in games:
            dumps.append((system, name, source, files))
        logger.info("%s: %d dumps (%s, %s)", path.name, len(games), system, source)
    dumps.sort()
    return dumps, sorted(labels)


#: Consoles with a list of their own instead of these DATs.
NOT_FROM_DATS = ("ARCADE",)


def per_system(dumps):
    """Dumps per console, every console OpenEmux has included (0 when none)."""
    counts = {system["id"]: 0 for system in SYSTEMS if system["id"] not in NOT_FROM_DATS}
    for system, _name, _source, _files in dumps:
        counts[system] = counts.get(system, 0) + 1
    return counts


def build(dats_dir, output, every_console=False):
    """Write the zipped list to ``output``; returns how many dumps it holds.

    With ``every_console``, a console left with no dump (a DAT missing, or
    named in a way :func:`system_for` does not know) stops the build before
    anything is written.
    """
    dumps, labels = collect(dats_dir)
    if not dumps:
        raise SystemExit(f"no dumps found in {dats_dir}: nothing written")
    counts = per_system(dumps)
    for system, count in sorted(counts.items()):
        logger.info("%-7s %7d", system, count)
    empty = sorted(system for system, count in counts.items() if not count)
    if every_console and empty:
        raise SystemExit(f"no dumps for {', '.join(empty)}: nothing written")
    digest = hashlib.sha256(repr(dumps).encode("utf-8")).hexdigest()[:16]
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / DB_FILENAME
        conn = sqlite3.connect(db_path)
        try:
            conn.executescript(SCHEMA)
            conn.executemany(
                "INSERT INTO meta(key, value) VALUES (?, ?)",
                [("format", FORMAT_VERSION), ("version", digest), ("dats", "\n".join(labels))],
            )
            for dump_id, (system, name, source, files) in enumerate(dumps, start=1):
                region, languages, revision, game_key = describe(name)
                conn.execute(
                    "INSERT INTO dumps VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (dump_id, system, name, game_key, region, languages, revision, source, len(files)),
                )
                conn.executemany(
                    "INSERT INTO files VALUES (?, ?, ?, ?)",
                    [(dump_id, size, crc, sha1) for size, crc, sha1 in files],
                )
            conn.commit()
            conn.execute("VACUUM")
        finally:
            conn.close()
        info = zipfile.ZipInfo(DB_FILENAME, date_time=ZIP_DATE)
        info.compress_type = zipfile.ZIP_DEFLATED
        with zipfile.ZipFile(output, "w") as archive:
            archive.writestr(info, db_path.read_bytes())
    logger.info("wrote %s: %d dumps, version %s", output, len(dumps), digest)
    return len(dumps)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dats", required=True, help="folder of Logiqx XML DAT files")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT))
    parser.add_argument(
        "--every-console",
        action="store_true",
        help="fail when a console OpenEmux supports (arcade aside) gets no dump",
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    build(args.dats, args.output, every_console=args.every_console)
    return 0


if __name__ == "__main__":  # pragma: no cover - the command line
    sys.exit(main())
