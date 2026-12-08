#!/usr/bin/env python3
"""Build the offline game info database from libretro-database (issue 1217).

The metadata lookup asks ScreenScraper, which needs the network and has a
daily quota. This writes ``src/openemux/data/game_facts.tsv``: per console and
CRC32, what libretro-database's ``metadat/`` knows about the game -- the
developer, publisher, genre, franchise, release year and month and the
number of players -- so a lookup still fills those fields with no network,
no account and no quota.

The input is a checkout of https://github.com/libretro/libretro-database
(only ``metadat/`` is read). A sparse clone is enough::

    git clone --depth 1 --filter=blob:none --sparse \\
        https://github.com/libretro/libretro-database.git /tmp/lrdb
    git -C /tmp/lrdb sparse-checkout set metadat/developer metadat/publisher \\
        metadat/genre metadat/franchise metadat/releaseyear \\
        metadat/releasemonth metadat/maxusers
    make game-facts LIBRETRO_DB=/tmp/lrdb

libretro-database is CC BY-SA 4.0, so the written file is too: it carries the
attribution and the license in its header, and ships as a file of its own,
apart from OpenEmux's MIT code (the same arrangement as ``arcade_sets.tsv``).

Only the consoles OpenEmux supports go in, matched by the libretro system
name each one already names for its thumbnails (``thumbnail_system`` in
``core/systems.py``). The output is sorted, so a rebuild diffs cleanly.
"""

import argparse
import logging
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from openemux.core.systems import SYSTEMS  # noqa: E402  (after the path above)

logger = logging.getLogger("build_game_facts")

DEFAULT_OUTPUT = ROOT / "src" / "openemux" / "data" / "game_facts.tsv"

#: The ``metadat/`` folders read, each with the key the folder's files use.
FIELDS = (
    ("developer", "developer"),
    ("publisher", "publisher"),
    ("genre", "genre"),
    ("franchise", "franchise"),
    ("releaseyear", "releaseyear"),
    ("releasemonth", "releasemonth"),
    ("maxusers", "users"),
)
COLUMNS = tuple(folder for folder, _key in FIELDS)

_GAME = re.compile(r"^game \((.*?)^\)", re.MULTILINE | re.DOTALL)
_CRC = re.compile(r"\bcrc ([0-9A-Fa-f]{8})\b")


def _value(block, key):
    match = re.search(r'^\s*' + key + r' "?([^"\n]*?)"?\s*$', block, re.MULTILINE)
    return " ".join(match.group(1).split()) if match else ""


def parse_dat(text, key):
    """``{crc32: value}`` from one ``metadat/<field>/<system>.dat``.

    A block without a CRC or a value is skipped; a CRC listed twice keeps
    its first value.
    """
    values = {}
    for block in _GAME.findall(text):
        value = _value(block, key)
        if not value or "\t" in value:
            continue
        for crc in _CRC.findall(block):
            values.setdefault(crc.upper(), value)
    return values


def supported_systems():
    """``{libretro system name: OpenEmux console id}``, arcade left out (its
    sets have no CRC per game; it keeps its own list)."""
    return {
        system["thumbnail_system"]: system["id"]
        for system in SYSTEMS
        if system.get("thumbnail_system") and system["id"] != "ARCADE"
    }


def collect(metadat):
    """``{(console, crc): {column: value}}`` from a ``metadat/`` folder."""
    rows = {}
    for system_name, console in supported_systems().items():
        for folder, key in FIELDS:
            path = Path(metadat) / folder / f"{system_name}.dat"
            if not path.is_file():
                continue
            for crc, value in parse_dat(path.read_text(encoding="utf-8", errors="replace"), key).items():
                rows.setdefault((console, crc), {})[folder] = value
    return rows


def source_version(checkout):
    """The checkout's commit, for the header; "unknown" when it is not git."""
    try:
        out = subprocess.run(
            ["git", "-C", str(checkout), "log", "-1", "--format=%H %cs"],
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return out.stdout.strip() or "unknown"


def render(version, rows):
    lines = [
        "# Offline game info for OpenEmux (issue 1217): per console and CRC32.",
        f"# Source: libretro-database, metadat/{{{','.join(COLUMNS)}}}, commit {version}",
        "#   https://github.com/libretro/libretro-database",
        "# License: CC BY-SA 4.0, https://creativecommons.org/licenses/by-sa/4.0/",
        "#   This file is adapted from those DATs: only these fields are kept, joined by CRC.",
        "#   It is under the same license, not OpenEmux's MIT license.",
        "# Regenerate: make game-facts LIBRETRO_DB=<libretro-database checkout>",
        "console\tcrc32\t" + "\t".join(COLUMNS),
    ]
    for console, crc in sorted(rows):
        fields = rows[(console, crc)]
        lines.append("\t".join([console, crc] + [fields.get(column, "") for column in COLUMNS]))
    return "\n".join(lines) + "\n"


def main(argv=None):
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("checkout", type=Path, help="a libretro-database checkout (its metadat/ is read)")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)
    metadat = args.checkout / "metadat"
    if not metadat.is_dir():
        parser.error(f"{metadat} is not a folder")
    rows = collect(metadat)
    args.output.write_text(render(source_version(args.checkout), rows), encoding="utf-8")
    logger.info("wrote %d games to %s", len(rows), args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
