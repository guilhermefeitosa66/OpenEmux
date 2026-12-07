"""What makes the Arcade system different from a console (issue 1142).

An arcade game is a ROM set: a zip (or 7z) of chip dumps that FinalBurn Neo
opens by its exact file name, ``sf2.zip``. So for Arcade the archive is never
looked into, extracted, renamed or rewritten, and a few zips next to the games
are not games at all but BIOS sets other games load (``neogeo.zip``).

The set names and titles come from ``data/arcade_sets.tsv``, built from
libretro-database by ``tools/build_arcade_sets.py`` (CC-BY-SA-4.0, credited
in the file's header). Read once, on first use.
"""

import logging
from functools import lru_cache
from pathlib import Path, PurePath

logger = logging.getLogger(__name__)

#: The Arcade system's id in ``systems.SYSTEMS``.
ARCADE = "ARCADE"

#: The sets FinalBurn Neo marks as BIOS (``isbios="yes"`` in its own DAT,
#: version 1.0.0.03). Kept by hand: the libretro-database list the titles come
#: from does not say which sets are BIOS (issue 1142). They sit next to the
#: games or in the BIOS folder, and are never shown as games.
BIOS_SETS = frozenset(
    {
        "atarisy1",
        "bubsys",
        "cchip",
        "decocass",
        "isgsm",
        "konamigx",
        "midssio",
        "model1io",
        "model1io2",
        "namcoc69",
        "namcoc70",
        "namcoc75",
        "neocdz",
        "neogeo",
        "nmk004",
        "pgm",
        "skns",
        "system22",
        "systemy2",
        "ym2608",
    }
)

#: The shipped list of sets: ``name<TAB>title`` per line, ``#`` comments.
SETS_FILE = Path(__file__).resolve().parent.parent / "data" / "arcade_sets.tsv"


def is_arcade(console):
    """Whether ``console`` is the Arcade system."""
    return console == ARCADE


def set_name(path):
    """The set a file is, from its name: ``/roms/ARCADE/sf2.zip`` -> ``sf2``.

    The name is case-sensitive, as FinalBurn Neo and RetroAchievements read it.
    """
    return PurePath(str(path)).stem


def is_bios_set(path):
    """Whether the file is one of the :data:`BIOS_SETS`, which is never a game."""
    return set_name(path) in BIOS_SETS


def parse_sets(text):
    """``{set name: title}`` from the TSV's text; malformed lines are skipped."""
    sets = {}
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        name, tab, title = line.partition("\t")
        if tab and name and title.strip():
            sets[name] = title.strip()
    return sets


@lru_cache(maxsize=1)
def known_sets():
    """Every set the shipped list names, with its title. Empty if unreadable."""
    try:
        text = SETS_FILE.read_text(encoding="utf-8")
    except OSError as exc:
        logger.warning("arcade set list unreadable: path=%s error=%s", SETS_FILE, exc)
        return {}
    return parse_sets(text)


def is_known_set(path):
    """Whether the file's name is a set the shipped list knows."""
    return set_name(path) in known_sets()


def set_title(rom):
    """An arcade game's title from the shipped list, else "".

    "Street Fighter II: The World Warrior (World 910522)" for ``sf2.zip``.
    ``rom["name"]`` stays the set name: covers and other side files are keyed
    by it, and 799 of the titles hold a ``/``, which no file name can.
    """
    if not isinstance(rom, dict) or not is_arcade(rom.get("console")):
        return ""
    return known_sets().get(set_name(rom.get("path") or rom.get("name") or ""), "")
