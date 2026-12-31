"""Identify a game the way RetroAchievements does (issue 1026).

RetroAchievements does not use the plain MD5 of the file for every console:
cartridge dumps lose a copier or emulator header first, Nintendo 64 images are
hashed in big-endian byte order, and a disc is identified by a few sectors of
its data track rather than by gigabytes of image. These are the rules of
RetroAchievements' game identification, as rcheevos implements them:
https://docs.retroachievements.org/developer-docs/game-identification.html

:func:`game_hash` answers with the lowercase MD5 RetroAchievements lists for a
game, or ``None`` when the file cannot be identified (unreadable, too big for a
cartridge, a disc format we cannot read such as CHD, a console whose rule is
not implemented). ``None`` only means "no badge": nothing else depends on it.

Widget-free, one test file: the repo's core-module convention.
"""

import hashlib
import logging
import zipfile
from functools import lru_cache
from pathlib import Path

from openemux.core import archives, rom_patches
from openemux.core.arcade import is_arcade, set_name

logger = logging.getLogger(__name__)

#: OpenEmux system id -> RetroAchievements console id (``ConsoleID`` in the
#: Web API). Only consoles RetroAchievements has sets for are here.
RA_CONSOLE_IDS = {
    "MD": 1,
    "N64": 2,
    "SFC": 3,
    "GB": 4,
    "GBA": 5,
    "GBC": 6,
    "FC": 7,
    "PCE": 8,
    "MCD": 9,
    "S32X": 10,
    "SMS": 11,
    "PS": 12,
    "LYNX": 13,
    "NGP": 14,
    "GG": 15,
    "GC": 16,
    "NDS": 18,
    "O2": 23,
    "POKEMINI": 24,
    "A2600": 25,
    "ARCADE": 27,
    "VB": 28,
    "SG1000": 33,
    "SATURN": 39,
    "DC": 40,
    "PSP": 41,
    "CV": 44,
    "INTV": 45,
    "VECTREX": 46,
    "A7800": 51,
    "WS": 53,
    "PCECD": 76,
    "FDS": 81,
}

#: Above this a cartridge is not a cartridge: no hash rather than reading a
#: mislabelled disc image into memory. The largest real ones (N64) are 64 MiB.
CARTRIDGE_CAP_BYTES = 64 * 1024 * 1024

#: The cap on a disc's boot executable, as rcheevos applies it.
EXECUTABLE_CAP_BYTES = 64 * 1024 * 1024

_CARTRIDGE_RULES = {}


def _rule(*systems):
    def register(function):
        for system in systems:
            _CARTRIDGE_RULES[system] = function
        return function

    return register


@_rule("FC")
def _nes(data):
    # iNES / NES 2.0: a 16-byte header the emulator reads, not the game.
    return data[16:] if data[:4] == b"NES\x1a" else data


@_rule("FDS")
def _fds(data):
    return data[16:] if data[:4] == b"FDS\x1a" else data


@_rule("SFC")
def _snes(data):
    # A copier header: 512 bytes on top of a multiple of 8 KiB.
    return data[512:] if len(data) % 8192 == 512 else data


@_rule("PCE")
def _pc_engine(data):
    # rcheevos tests the size's 512 bit, not a remainder.
    return data[512:] if len(data) & 512 else data


@_rule("A7800")
def _atari_7800(data):
    return data[128:] if data[1:10] == b"ATARI7800" else data


@_rule("LYNX")
def _lynx(data):
    return data[64:] if data[:5] == b"LYNX\x00" else data


@_rule("N64")
def _n64(data):
    """The big-endian (``.z64``) form, whatever order the dump is in;
    None when the first byte is none of the three orders'."""
    first = data[:1]
    if first == b"\x80":
        return data
    if first == b"\x37":  # .v64: every 16-bit word byte-swapped
        swapped = bytearray(data)
        swapped[0::2], swapped[1::2] = data[1::2], data[0::2]
        return bytes(swapped)
    if first == b"\x40":  # .n64: little-endian 32-bit words
        words = bytearray(len(data) - len(data) % 4)
        for offset in range(4):
            words[offset::4] = data[3 - offset : len(words) : 4]
        return bytes(words) + data[len(words) :]
    return None


#: Consoles whose hash is the MD5 of the whole file.
PLAIN_SYSTEMS = frozenset(
    {"MD", "GB", "GBA", "GBC", "S32X", "SMS", "NGP", "GG", "O2", "A2600", "VB", "SG1000", "CV", "INTV", "VECTREX", "WS", "POKEMINI"}
)

#: Disc consoles we can identify, and how.
DISC_SYSTEMS = frozenset({"MCD", "SATURN", "PS"})

_SEGA_MAGIC = {"MCD": b"SEGADISCSYSTEM  ", "SATURN": b"SEGA SEGASATURN "}


def is_supported(system_id):
    """True when a game of this console can be identified at all."""
    return (
        system_id in PLAIN_SYSTEMS
        or system_id in _CARTRIDGE_RULES
        or system_id in DISC_SYSTEMS
        or is_arcade(system_id)
    )


def _arcade_hash(path):
    """An arcade set is known by its name, not its contents (issue 1142).

    rcheevos' ``rc_hash_arcade``: the MD5 of the file name without its
    extension, case-sensitive, so ``sf2.zip`` is the MD5 of ``sf2``. The
    file is never opened.
    """
    return hashlib.md5(set_name(path).encode("utf-8")).hexdigest()  # nosec B324 - RetroAchievements' id


def game_hash(path, system_id, patch_base=None):
    """The RetroAchievements hash of a ROM, lowercase hex, or ``None``.

    Never raises. Memoized on the file's ``(mtime, size)``, so a library is
    read once and a ROM that changed on disk is read again.

    ``patch_base`` makes ``path`` a ROM patch (issue 1169): the hash is the
    patched game's, the bytes RetroArch hashes after patching in memory.
    RetroAchievements lists many hacks under their own hash. ``None`` for a
    disc and for a patch OpenEmux cannot apply itself (``.xdelta``).
    """
    if not is_supported(system_id):
        return None
    try:
        stat = Path(path).stat()
        if patch_base is not None:
            if system_id in DISC_SYSTEMS:
                return None
            base = Path(patch_base).stat()
            return _cached_patch_hash(
                str(path), str(patch_base), system_id,
                (stat.st_mtime_ns, stat.st_size, base.st_mtime_ns, base.st_size),
            )
    except OSError:
        return None
    return _cached_hash(str(path), system_id, stat.st_mtime_ns, stat.st_size)


@lru_cache(maxsize=1024)
def _cached_patch_hash(path, base, system_id, _stamps):
    try:
        # Capped like a plain cartridge, before the base ROM is read.
        data = rom_patches.patched_bytes(
            path, base, _system_extensions(system_id), max_bytes=CARTRIDGE_CAP_BYTES
        )
    except rom_patches.PatchError as exc:
        logger.debug("cheevos hash of patch unavailable: path=%s error=%s", path, exc.key)
        return None
    return _hash_cartridge(data, system_id)


@lru_cache(maxsize=4096)
def _cached_hash(path, system_id, _mtime, _size):
    if is_arcade(system_id):
        return _arcade_hash(path)
    try:
        if system_id in DISC_SYSTEMS:
            return _disc_hash(Path(path), system_id)
        data = _cartridge_bytes(Path(path), system_id)
    except (OSError, ValueError, zipfile.BadZipFile, EOFError) as exc:
        logger.debug("cheevos hash unavailable: path=%s error=%s", path, type(exc).__name__)
        return None
    if data is None:
        return None
    return _hash_cartridge(data, system_id)


def _hash_cartridge(data, system_id):
    if len(data) > CARTRIDGE_CAP_BYTES:
        return None
    rule = _CARTRIDGE_RULES.get(system_id)
    if rule is not None:
        data = rule(data)
        if data is None:
            return None
    return hashlib.md5(data).hexdigest()  # nosec B324 - RetroAchievements' id


def forget():
    """Drop the memo. For tests."""
    _cached_hash.cache_clear()
    _cached_patch_hash.cache_clear()


def _system_extensions(system_id):
    from openemux.core.systems import get_system

    system = get_system(system_id) or {}
    return tuple(system.get("extensions") or ())


def _cartridge_bytes(path, system_id):
    """The ROM's bytes, the entry's for a ``.zip``; None when too big or empty."""
    if archives.is_archive(path):
        info = archives.archive_rom_entry(path, _system_extensions(system_id))
        if info is None or info.file_size > CARTRIDGE_CAP_BYTES:
            return None
        with zipfile.ZipFile(path) as archive:
            return archive.read(info)
    if path.stat().st_size > CARTRIDGE_CAP_BYTES:
        return None
    return path.read_bytes()


# ----- discs -----------------------------------------------------------------


class _Track:
    """The first data track of a disc image: where it is and how it is laid out.

    ``sector_size`` is 2352 for a raw image and 2048 for a cooked one;
    ``data_offset`` is where the 2048 bytes of user data start in a sector
    (16 for Mode 1, 24 for Mode 2 Form 1, 0 for cooked); ``start`` is the byte
    offset of the track's first sector in ``path``.
    """

    def __init__(self, path, sector_size, data_offset, start=0):
        self.path = Path(path)
        self.sector_size = sector_size
        self.data_offset = data_offset
        self.start = start

    def read(self, handle, sector, length=2048):
        """``length`` bytes of user data from ``sector`` on (relative to the track)."""
        out = bytearray()
        while len(out) < length:
            handle.seek(self.start + sector * self.sector_size + self.data_offset)
            chunk = handle.read(min(2048, length - len(out)))
            if not chunk:
                break
            out += chunk
            sector += 1
        return bytes(out)


_MODES = {
    "MODE1/2048": (2048, 0),
    "MODE1/2352": (2352, 16),
    "MODE2/2352": (2352, 24),
    "MODE2/2336": (2336, 8),
}

_SYNC = b"\x00" + b"\xff" * 10 + b"\x00"


def _detect_layout(path, fallback=None):
    """``(sector_size, data_offset)`` of an image, the way rcheevos' reader
    finds it: the ISO 9660 volume descriptor at sector 16 first, then the
    file's size, then what the cue sheet said."""
    with open(path, "rb") as handle:
        handle.seek(16 * 2352)
        raw = handle.read(32)
        handle.seek(16 * 2048)
        cooked = handle.read(8)
        size = handle.seek(0, 2)
    if raw[:12] == _SYNC:
        return 2352, 24 if raw[25:30] == b"CD001" else 16
    if cooked[1:6] == b"CD001":
        return 2048, 0
    if fallback is not None:
        return fallback
    if size and size % 2352 == 0:
        return 2352, 24
    if size and size % 2048 == 0:
        return 2048, 0
    if size and size % 2336 == 0:
        return 2336, 8
    return None


def _cue_track(cue_path):
    """The first data track a ``.cue`` sheet describes, or None."""
    text = cue_path.read_text(encoding="utf-8", errors="replace")
    current_file = None
    for raw in text.splitlines():
        line = raw.strip()
        upper = line.upper()
        if upper.startswith("FILE "):
            rest = line[5:].strip()
            if rest.startswith('"'):
                current_file = rest[1:].split('"', 1)[0]
            else:
                current_file = rest.rsplit(" ", 1)[0]
        elif upper.startswith("TRACK ") and current_file:
            parts = upper.split()
            mode = parts[2] if len(parts) > 2 else ""
            if mode.startswith("MODE"):
                image = cue_path.parent / current_file
                layout = _detect_layout(image, _MODES.get(mode))
                return _Track(image, *layout) if layout else None
    return None


def _raw_track(path):
    """A bare image, laid out as :func:`_detect_layout` finds it."""
    layout = _detect_layout(path)
    return _Track(path, *layout) if layout else None


def _open_track(path):
    suffix = path.suffix.lower()
    if suffix == ".cue":
        return _cue_track(path)
    if suffix in (".iso", ".bin", ".img"):
        return _raw_track(path)
    return None  # CHD, PBP, CSO...: compressed formats we do not read


def _disc_hash(path, system_id):
    track = _open_track(path)
    if track is None:
        return None
    with open(track.path, "rb") as handle:
        if system_id == "PS":
            return _playstation_hash(track, handle)
        header = track.read(handle, 0, 512)
    if len(header) < 512 or header[:16] != _SEGA_MAGIC[system_id]:
        return None
    return hashlib.md5(header).hexdigest()  # nosec B324 - RetroAchievements' id


def _directory_records(data):
    """``(name, sector, size, is_dir)`` of each record in an ISO 9660 directory."""
    offset = 0
    while offset < len(data):
        length = data[offset]
        if length == 0:
            # Records never cross a sector: skip to the next one.
            offset = (offset // 2048 + 1) * 2048
            continue
        record = data[offset : offset + length]
        offset += length
        if len(record) < 34:
            break
        name_length = record[32]
        name = record[33 : 33 + name_length].decode("latin-1")
        sector = int.from_bytes(record[2:6], "little")
        size = int.from_bytes(record[10:14], "little")
        yield name, sector, size, bool(record[25] & 0x02)


def _find_file(track, handle, file_path):
    """``(sector, size)`` of a file on an ISO 9660 track, or None.

    ``file_path`` uses backslashes between folders, as ``SYSTEM.CNF`` writes
    it; names compare case-insensitively and without the ``;1`` version.
    """
    volume = track.read(handle, 16)
    if volume[1:6] != b"CD001":
        return None
    root = volume[156:190]
    sector = int.from_bytes(root[2:6], "little")
    size = int.from_bytes(root[10:14], "little")
    parts = [part for part in file_path.replace("/", "\\").split("\\") if part]
    for index, part in enumerate(parts):
        wanted = part.upper().split(";", 1)[0]
        listing = track.read(handle, sector, size)
        for name, entry_sector, entry_size, is_dir in _directory_records(listing):
            if name.upper().split(";", 1)[0] == wanted and is_dir == (index < len(parts) - 1):
                sector, size = entry_sector, entry_size
                break
        else:
            return None
    return sector, size


def _boot_executable(config_text, key="BOOT"):
    """The executable ``SYSTEM.CNF`` boots: ``cdrom:\\`` and leading ``\\`` gone."""
    for raw in config_text.splitlines():
        line = raw.strip()
        if not line.startswith(key):
            continue
        rest = line[len(key) :].lstrip()
        if not rest.startswith("="):
            continue
        value = rest[1:].strip()
        if value.lower().startswith("cdrom:"):
            value = value[6:]
        value = value.lstrip("\\")
        end = 0
        while end < len(value) and not value[end].isspace() and value[end] != ";":
            end += 1
        return value[:end][:63] or None
    return None


def _playstation_hash(track, handle):
    """The boot executable's name, then its contents (rcheevos' PlayStation rule)."""
    config = _find_file(track, handle, "SYSTEM.CNF")
    name = None
    if config is not None:
        text = track.read(handle, config[0], config[1]).decode("latin-1")
        name = _boot_executable(text)
    found = _find_file(track, handle, name) if name else None
    if found is None:
        # What rcheevos falls back to when SYSTEM.CNF names nothing usable.
        name = "PSX.EXE"
        found = _find_file(track, handle, name)
    if found is None:
        return None
    sector, size = found
    header = track.read(handle, sector, 32)
    if header.startswith(b"PS-X EXE") and len(header) >= 32:
        # The header's text size plus the 2 KiB header itself.
        size = int.from_bytes(header[28:32], "little") + 2048
    size = min(size, EXECUTABLE_CAP_BYTES)
    digest = hashlib.md5(name.encode("latin-1"))  # nosec B324 - RetroAchievements' id
    digest.update(track.read(handle, sector, size))
    return digest.hexdigest()
