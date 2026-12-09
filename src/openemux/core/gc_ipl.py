"""The imported GameCube IPL, put where Dolphin looks for it (issue 1163).

The BIOS page imports ``IPL.bin`` into the GameCube's ``bios/`` folder, but
Dolphin's libretro core never reads it from there. It looks for
``<save dir>/User/GC/<USA|EUR|JAP>/IPL.bin`` and then for
``<system dir>/dolphin-emu/Sys/GC/<USA|EUR|JAP>/IPL.bin``, in the folder of
the region of the disc it boots, and it skips the IPL anyway unless its
"Skip GameCube BIOS" option (``dolphin_skip_gc_bios``, on by default) is off.
With no IPL for the disc's region it boots without one, as it always has.

So a GameCube launch with Dolphin copies the imported dump into the region
folders it serves under ``dolphin-emu/Sys/GC`` in RetroArch's system folder,
and turns the skip off when a copy is in place. The system folder, not the
save one: where RetroArch hands Dolphin its save directory depends on the
user's save settings (by default ``<game folder>/dolphin-emu``, with
"Sort saves into folders by core name" on), while the system folder is one
place, already holding Dolphin's other ``Sys`` files. ``system_directory``
itself is left alone, so those files and Dolphin's cheats stay where they
are.

The region comes from the dump itself: its CRC32 against Dolphin's table of
known IPLs. An NTSC dump is the same on a USA and a Japanese console, so it
goes to both ``USA`` and ``JAP``; the Brazilian MPAL one runs NTSC-U games
(``USA``); PAL goes to ``EUR``. An unknown dump, and the Triforce arcade IPL,
are not used.

Only copies this module wrote are ever replaced or removed: they are listed
in ``Sys/GC/.openemux-ipl``. An ``IPL.bin`` put there by hand is left alone
(Dolphin boots that one). A dump replaced or deleted on the BIOS page takes
its old copies with it at the next GameCube launch. A copy is written only
when its bytes differ, so launching again, or importing the same dump again,
writes nothing.

No GTK; the launcher calls :func:`launch_options`.
"""

import logging
import os
import shutil
import zlib
from dataclasses import dataclass, field
from pathlib import Path

from openemux.core.core_options import core_stem

logger = logging.getLogger(__name__)

#: The core this applies to (``core_options.core_stem`` of its file).
CORE_STEM = "dolphin"

#: Dolphin's core option; its default, "enabled", never boots the IPL.
SKIP_OPTION = "dolphin_skip_gc_bios"

#: The file the BIOS page imports, and the name Dolphin looks for.
IPL_NAME = "IPL.bin"

#: The region folders Dolphin looks in for a GameCube disc.
FOLDERS = ("USA", "EUR", "JAP")

#: Dolphin hashes the first 2 MiB, the size of the official IPLs.
HASHED_BYTES = 2 * 1024 * 1024

#: The copies this module wrote, one region folder per line.
RECORD_NAME = ".openemux-ipl"

_NTSC = frozenset({"USA", "JAP"})

#: Redump's CRC32 of each known GameCube IPL (Dolphin's Core/Boot/Boot.cpp),
#: to the region folders it serves.
KNOWN = {
    0x6DAC1F2A: _NTSC,  # NTSC 1.0
    0xD5E6FEEA: _NTSC,  # NTSC 1.1
    0xD235E3F9: _NTSC,  # NTSC 1.2 (DOL-001)
    0x86573808: _NTSC,  # NTSC 1.2 (DOL-101)
    0x667D0B64: frozenset({"USA"}),  # MPAL 1.1 (Brazil)
    0x4F319F43: frozenset({"EUR"}),  # PAL 1.0
    0xAD1B7F16: frozenset({"EUR"}),  # PAL 1.2
}

_CHUNK = 64 * 1024


@dataclass(frozen=True)
class Sync:
    """What a launch found: the imported dump's CRC32 (``None`` with none
    imported) and the region folders it is in now."""

    crc: int | None
    folders: frozenset = field(default_factory=frozenset)


def is_dolphin(core_filename):
    """Whether ``core_filename`` is Dolphin's libretro core."""
    return core_stem(core_filename) == CORE_STEM


def find_ipl(bios_dir):
    """The imported ``IPL.bin`` in ``bios_dir`` (any case), or ``None``."""
    bios_dir = Path(bios_dir)
    exact = bios_dir / IPL_NAME
    if exact.is_file():
        return exact
    try:
        entries = list(bios_dir.iterdir())
    except OSError:
        return None
    for entry in sorted(entries):
        if entry.name.lower() == IPL_NAME.lower() and entry.is_file():
            return entry
    return None


def crc32(path):
    """The CRC32 of ``path``'s first :data:`HASHED_BYTES`, as Dolphin computes it."""
    value = 0
    left = HASHED_BYTES
    with open(path, "rb") as handle:
        while left > 0:
            chunk = handle.read(min(_CHUNK, left))
            if not chunk:
                break
            value = zlib.crc32(chunk, value)
            left -= len(chunk)
    return value & 0xFFFFFFFF


def gc_sys_dir(system_dir):
    """Dolphin's ``Sys/GC`` under RetroArch's system folder."""
    return Path(system_dir) / "dolphin-emu" / "Sys" / "GC"


def target(system_dir, folder):
    """Where Dolphin finds the IPL of region ``folder``."""
    return gc_sys_dir(system_dir) / folder / IPL_NAME


def _recorded(record):
    if not record.is_file():
        return set()
    # errors="replace": a damaged record is read as far as it goes, never
    # raised out of a launch (UnicodeDecodeError is not an OSError).
    text = record.read_text(encoding="utf-8", errors="replace")
    return {line.strip() for line in text.splitlines()} & set(FOLDERS)


def _copy_if_changed(source, crc, size, dest):
    """Write ``source`` over ``dest`` through a ``.part`` file, unless ``dest``
    already holds the same bytes (same size, same CRC32)."""
    if dest.is_file() and dest.stat().st_size == size and crc32(dest) == crc:
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    try:
        shutil.copyfile(source, part)
        os.replace(part, dest)
    except OSError:
        part.unlink(missing_ok=True)
        raise


def sync(bios_dir, system_dir):
    """Put the IPL imported into ``bios_dir`` where Dolphin looks for it under
    RetroArch's ``system_dir``, and take the copies made before out of
    every other region.

    Raises ``OSError`` when a copy cannot be written or removed.
    """
    ipl = find_ipl(bios_dir)
    crc = crc32(ipl) if ipl is not None else None
    wanted = KNOWN.get(crc, frozenset())
    record = gc_sys_dir(system_dir) / RECORD_NAME
    ours = _recorded(record)
    by_hand = {
        folder for folder in FOLDERS
        if folder not in ours
        and (target(system_dir, folder).exists() or target(system_dir, folder).is_symlink())
    }
    claimed = ours | (set(wanted) - by_hand)
    if claimed != ours:
        # Recorded before copying: a copy written and then lost from the
        # record would pass for one put there by hand, and stay for good.
        record.parent.mkdir(parents=True, exist_ok=True)
        record.write_text("".join(f"{f}\n" for f in FOLDERS if f in claimed), encoding="utf-8")
    written = []
    for folder in FOLDERS:
        dest = target(system_dir, folder)
        if folder in by_hand:
            # Put there by hand: Dolphin boots that one.
            continue
        if folder in wanted:
            _copy_if_changed(ipl, crc, ipl.stat().st_size, dest)
            written.append(folder)
        elif dest.is_file():
            dest.unlink()
    if written:
        record.write_text("\n".join(written) + "\n", encoding="utf-8")
    elif record.exists():
        record.unlink()
    return Sync(crc, wanted)


def launch_options(bios_dir, system_dir, place=sync):
    """The core options a GameCube launch with Dolphin adds.

    ``{SKIP_OPTION: "disabled"}`` when a copy of the imported IPL is in place
    for at least one region, ``{}`` otherwise (Dolphin boots as it always
    has). A copy that cannot be made leaves the launch as it was.
    """
    try:
        found = place(bios_dir, system_dir)
    except OSError as exc:
        logger.warning("launch: GameCube IPL not placed in %s: %s", gc_sys_dir(system_dir), exc)
        return {}
    if found.crc is None:
        logger.info("launch: no GameCube IPL imported")
        return {}
    if not found.folders:
        logger.info("launch: IPL.bin is not a known GameCube IPL (CRC32 %08x), not used", found.crc)
        return {}
    logger.info(
        "launch: GameCube IPL (CRC32 %08x) in %s for %s",
        found.crc, gc_sys_dir(system_dir), ", ".join(sorted(found.folders)),
    )
    return {SKIP_OPTION: "disabled"}
