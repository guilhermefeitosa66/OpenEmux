#!/usr/bin/env python3
"""Build the arcade set list from libretro-database (issue 1142).

FinalBurn Neo opens an arcade game by its set name (``sf2.zip``), which says
nothing to a person. This writes ``src/openemux/data/arcade_sets.tsv``: one
line per set, the set name and its title ("Street Fighter II: The World
Warrior (World 910522)"), read from libretro-database's
``metadat/fbneo-split/FBNeo - Arcade Games.dat``.

The source is libretro-database, not FinalBurn Neo's own DAT, on purpose:
libretro-database is CC-BY-SA-4.0, so its data can ship with the app with
attribution, while FBNeo's repository is under a non-commercial license that
OpenEmux does not redistribute anything under (decided on issue 1142). The
written file carries the attribution and the license in its header, and is
itself under CC-BY-SA-4.0.

Usage:
    python3 tools/build_arcade_sets.py --dat "path/to/FBNeo - Arcade Games.dat"
    python3 tools/build_arcade_sets.py            # downloads the DAT first

Standalone: no imports from the app.
"""

import argparse
import logging
import re
import urllib.request
from pathlib import Path

logger = logging.getLogger("build_arcade_sets")

DAT_URL = (
    "https://raw.githubusercontent.com/libretro/libretro-database/master/"
    "metadat/fbneo-split/FBNeo%20-%20Arcade%20Games.dat"
)
DEFAULT_OUTPUT = Path("src") / "openemux" / "data" / "arcade_sets.tsv"

_HEADER_VERSION = re.compile(r'^\s*version\s+"?([^"\s]+)"?\s*$', re.MULTILINE)
_GAME = re.compile(r"^game \((.*?)^\)", re.MULTILINE | re.DOTALL)
_NAME = re.compile(r'^\s*name "(.*)"\s*$', re.MULTILINE)
_ROM = re.compile(r'rom \( name ("[^"]*"|\S+) ')


def parse_dat(text):
    """``(version, {set name: title})`` from a clrmamepro DAT's text.

    A game block without exactly one zip is skipped: in this DAT every game
    is one archive, named after the set.
    """
    version_match = _HEADER_VERSION.search(text.split("game (", 1)[0])
    version = version_match.group(1) if version_match else "unknown"
    sets = {}
    for block in _GAME.findall(text):
        title = _NAME.search(block)
        roms = _ROM.findall(block)
        if title is None or len(roms) != 1:
            continue
        archive = roms[0].strip('"')
        stem, dot, suffix = archive.rpartition(".")
        if not dot or suffix.lower() != "zip" or not stem:
            continue
        clean = " ".join(title.group(1).split())
        if clean and "\t" not in stem:
            sets[stem] = clean
    return version, sets


def render(version, sets):
    """The TSV, header first, sets sorted by name so a rebuild diffs cleanly."""
    lines = [
        "# Arcade set names and titles for FinalBurn Neo (OpenEmux issue 1142).",
        f"# Source: libretro-database, metadat/fbneo-split/FBNeo - Arcade Games.dat, version {version}",
        "#   https://github.com/libretro/libretro-database",
        "# License: CC BY-SA 4.0, https://creativecommons.org/licenses/by-sa/4.0/",
        "#   This file is adapted from that DAT: only each set's name and title are kept.",
        "#   It is under the same license, not OpenEmux's MIT license.",
        "# Regenerate: python3 tools/build_arcade_sets.py",
    ]
    lines += [f"{name}\t{sets[name]}" for name in sorted(sets)]
    return "\n".join(lines) + "\n"


def main(argv=None):
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dat", type=Path, help="a local copy of the DAT (default: download it)")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)
    if args.dat:
        text = args.dat.read_text(encoding="utf-8")
    else:
        with urllib.request.urlopen(DAT_URL, timeout=60) as response:  # nosec B310 - fixed https URL
            text = response.read().decode("utf-8")
    version, sets = parse_dat(text)
    args.output.write_text(render(version, sets), encoding="utf-8")
    logger.info("wrote %d arcade sets (DAT version %s) to %s", len(sets), version, args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
