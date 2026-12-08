"""ROM hacks and translations from patch files (issue 1169).

A ``.ips``, ``.bps``, ``.ups`` or ``.xdelta`` in a console's folder is a game
of its own: it plays a **base ROM** with the patch applied at launch, and the
ROM file is never changed. This module is everything about patches that needs
no GTK:

* reading a patch: its format, and for ``.bps``/``.ups`` the size and CRC32 of
  the ROM it was made for;
* applying ``.ips``, ``.bps`` and ``.ups`` in memory, for the cores RetroArch
  cannot patch for and for the RetroAchievements hash;
* pairing each patch with its base ROM: the user's pick, then the checksum,
  then the name;
* the launch plan: which file RetroArch is handed and with which flags.

**Copier headers.** Some SNES dumps start with a 512-byte header that old
copier devices added (the file's size is then 512 over a multiple of 1 KiB).
Patches are made for the dump without it, so a header puts every change at
the wrong offset. OpenEmux removes it: a ``.bps``/``.ups`` that names the ROM
without its header matches it, and an ``.ips`` is applied to the ROM without
its header unless the patch's name says ``headered``. RetroArch does nothing
about headers when it patches, so such a game always gets a patched copy
written here, without the header -- SNES cores play a ROM either way, and a
``.bps``/``.ups`` checks its result against the headerless ROM it promises.
:func:`strips_header` says when that happens.

**Saves.** A patched game must not share saves with its base ROM. RetroArch
names the battery save, the save states and the screenshots after the content
file it is handed, so a patched game is launched through a file named after
the *patch file*, extension included (``Hack.bps.sfc``): its saves are
``Hack.bps.srm``, ``Hack.bps.state1``..., which can never collide with the
base ROM's ``Hack.srm`` or with another patch's. :func:`save_stem` is that
name, and :func:`openemux.core.save_states.rom_state_stem` uses it.

The decisions the maintainer may still change (the issue's open questions)
are each one constant or one function here: :data:`BLOCK_SAME_NAME_PATCH`,
:data:`MAX_PATCHED_COPY_BYTES` and :func:`battery_save_dir`.
"""

import json
import logging
import os
import re
import shutil
import zipfile
import zlib
from dataclasses import dataclass, field
from pathlib import Path

from openemux.core import archives, hasher
from openemux.core.atomic_write import atomic_write_bytes, atomic_write_text
from openemux.core.paths import from_stored_path, store_path, to_stored_path
from openemux.core.rom_naming import base_title
from openemux.core.state_recovery import quarantine_state_file

logger = logging.getLogger(__name__)

#: Patch file extension -> format name.
FORMATS = {".ips": "ips", ".bps": "bps", ".ups": "ups", ".xdelta": "xdelta"}
PATCH_EXTENSIONS = tuple(FORMATS)

#: RetroArch's command-line flag for each format.
FLAGS = {"ips": "--ips", "bps": "--bps", "ups": "--ups", "xdelta": "--xdelta"}

#: The formats OpenEmux can apply itself. ``.xdelta`` only works through
#: RetroArch, so only with a core that loads the game into memory.
APPLIED_FORMATS = ("ips", "bps", "ups")

#: The formats that name the ROM they were made for (its size and CRC32).
CHECKSUM_FORMATS = ("bps", "ups")

#: Open question 1: the base ROM's own entry launches with ``--no-patch``, so
#: a patch with exactly its name, which RetroArch would apply on its own, is
#: played only through the patch's entry.
BLOCK_SAME_NAME_PATCH = True

#: Open question 2: the largest base ROM a patched copy is written for, when
#: the core cannot be patched by RetroArch. Larger ones (disc images) get
#: "can't play this patch" instead.
MAX_PATCHED_COPY_BYTES = 512 * 1024 * 1024

#: Base ROMs that are not one file of game data: a sheet or playlist listing
#: tracks, or a compressed disc image. They cannot be patched by copy.
UNPATCHABLE_BASE_EXTENSIONS = frozenset(
    {".cue", ".gdi", ".m3u", ".chd", ".cso", ".pbp", ".rvz", ".wia", ".wbfs", ".7z"}
)

#: Where the launch copies and links go, under the runtime folder. Emptied at
#: the start of each patched launch and when a game ends.
LAUNCH_DIR_NAME = "patched"

#: A copier header's size, and the extensions of the ROMs that may have one.
HEADER_SIZE = 512
HEADER_EXTENSIONS = frozenset({".smc", ".sfc", ".swc", ".fig"})

#: An ``.ips`` named like this was made for the ROM with its header.
_HEADERED_NAME = re.compile(r"(?<![a-z])headered")

#: Errors a launch can end with: translation keys, run through ``tr()`` by the
#: UI like every other launch failure.
ERROR_BASE_MISSING = "patch.error.base_missing"
ERROR_PATCH_UNREADABLE = "patch.error.unreadable"
ERROR_NEEDS_SOFT_PATCH = "patch.error.needs_soft_patch"
ERROR_DISC = "patch.error.disc"
ERROR_TOO_LARGE = "patch.error.too_large"
ERROR_WRONG_BASE = "patch.error.wrong_base"

#: Status of a patch entry, as ``rom["patch"]["status"]`` gives it.
STATUS_READY = "ready"
STATUS_BASE_MISSING = "base_missing"


class PatchError(ValueError):
    """A patch that cannot be read or applied. ``key`` is the message's key."""

    def __init__(self, key, detail=""):
        super().__init__(detail or key)
        self.key = key


# ----- reading ---------------------------------------------------------------


def patch_format(path):
    """``"ips"``, ``"bps"``, ``"ups"``, ``"xdelta"`` or None for any other file."""
    return FORMATS.get(Path(path).suffix.lower())


def is_patch(path):
    return patch_format(path) is not None


def save_stem(path):
    """The name a game's saves, states and screenshots are keyed on.

    A ROM's is its file stem, as RetroArch names them. A patch's is the whole
    file name (``Hack.bps``): see the module docstring.
    """
    path = Path(path)
    return path.name if is_patch(path) else path.stem


def names_a_patch_save(remainder):
    """Whether what follows a ROM's stem in a file name (``.bps.srm`` after
    ``Game``) makes the file the save of the patch beside the ROM, not the
    ROM's own."""
    parts = remainder[1:].split(".", 1)
    return len(parts) == 2 and f".{parts[0].lower()}" in FORMATS


def _varint(data, pos):
    """One number in the beat encoding BPS and UPS use: ``(value, next pos)``."""
    value = 0
    shift = 1
    while True:
        if pos >= len(data):
            raise PatchError(ERROR_PATCH_UNREADABLE, "number runs past the end")
        byte = data[pos]
        pos += 1
        value += (byte & 0x7F) * shift
        if byte & 0x80:
            return value, pos
        shift <<= 7
        value += shift


def _crc(data):
    return zlib.crc32(data) & 0xFFFFFFFF


def _check_footer(patch):
    """A BPS/UPS patch's own CRC32 (its last four bytes) must match."""
    if len(patch) < 16:
        raise PatchError(ERROR_PATCH_UNREADABLE, "too short")
    if _crc(patch[:-4]) != int.from_bytes(patch[-4:], "little"):
        raise PatchError(ERROR_PATCH_UNREADABLE, "patch checksum does not match")


@dataclass(frozen=True)
class SourceRequirement:
    """The ROM a ``.bps``/``.ups`` was made for. ``crc32`` is uppercase hex,
    the way :mod:`openemux.core.hasher` writes it."""

    size: int
    crc32: str


def source_requirement(path):
    """The base ROM a ``.bps``/``.ups`` file names, or None.

    None for the other formats, and for a file that cannot be read or is not
    a valid patch. Reads only the header and the footer.
    """
    fmt = patch_format(path)
    if fmt not in CHECKSUM_FORMATS:
        return None
    try:
        with open(path, "rb") as handle:
            head = handle.read(64)
            handle.seek(-12, os.SEEK_END)
            footer = handle.read(12)
        magic = b"BPS1" if fmt == "bps" else b"UPS1"
        if not head.startswith(magic) or len(footer) != 12:
            return None
        size, _pos = _varint(head, 4)
    except (OSError, PatchError) as exc:
        logger.debug("patch header unreadable: path=%s error=%s", path, exc)
        return None
    return SourceRequirement(size, format(int.from_bytes(footer[0:4], "little"), "08X"))


# ----- copier headers --------------------------------------------------------


def has_copier_header(size, suffix):
    """Whether a ROM of ``size`` bytes and extension ``suffix`` starts with a
    copier header (see the module's docstring)."""
    return str(suffix).lower() in HEADER_EXTENSIONS and size % 1024 == HEADER_SIZE


def _strips(data, suffix, patch, fmt, patch_name):
    """Whether the patch goes on ``data`` without its copier header."""
    if not has_copier_header(len(data), suffix):
        return False
    if fmt in CHECKSUM_FORMATS:
        try:
            _check_footer(patch)
            source_size, _pos = _varint(patch, 4)
        except PatchError:
            return False
        source_crc = int.from_bytes(patch[-12:-8], "little")
        return len(data) - HEADER_SIZE == source_size and _crc(data[HEADER_SIZE:]) == source_crc
    if fmt == "ips":
        return not _HEADERED_NAME.search(_fold(patch_name))
    return False


def prepare_source(data, suffix, patch, fmt, patch_name=""):
    """``(bytes, stripped)``: the base ROM's bytes the patch goes on, without
    the copier header when the patch was made for the ROM without it."""
    if _strips(data, suffix, patch, fmt, patch_name):
        return data[HEADER_SIZE:], True
    return data, False


def strips_header(patch_path, base_path, extensions=()):
    """Whether launching the patch removes the base ROM's copier header."""
    fmt = patch_format(patch_path)
    base = Path(base_path)
    if fmt not in APPLIED_FORMATS:
        return False
    try:
        if not archives.is_archive(base) and not has_copier_header(base.stat().st_size, base.suffix):
            return False
        data, suffix = read_base_bytes(base, extensions)
        patch = Path(patch_path).read_bytes()
    except (OSError, PatchError):
        return False
    return prepare_source(data, suffix, patch, fmt, Path(patch_path).name)[1]


# ----- applying --------------------------------------------------------------


def apply_patch(source, patch, fmt):
    """The patched bytes of ``source``. Raises :class:`PatchError`.

    ``.bps`` and ``.ups`` check that ``source`` is the ROM they were made for
    (:data:`ERROR_WRONG_BASE`) and that the result is what they promise.
    """
    appliers = {"ips": _apply_ips, "bps": _apply_bps, "ups": _apply_ups}
    if fmt not in appliers:
        raise PatchError(ERROR_NEEDS_SOFT_PATCH, f"{fmt} is applied by RetroArch only")
    try:
        return appliers[fmt](source, patch)
    except PatchError:
        raise
    except (IndexError, ValueError, OverflowError, MemoryError) as exc:
        # A patch file is untrusted input: whatever slipped past the checks
        # below is still a broken patch, never a crash of the caller.
        raise PatchError(ERROR_PATCH_UNREADABLE, str(exc)) from exc


def _check_target_size(size):
    """A BPS/UPS header names the size of its result: never trusted past
    :data:`MAX_PATCHED_COPY_BYTES`, so a crafted header cannot make the
    app allocate gigabytes."""
    if size > MAX_PATCHED_COPY_BYTES:
        raise PatchError(ERROR_TOO_LARGE, "patched result too large")


def _broken(detail):
    return PatchError(ERROR_PATCH_UNREADABLE, detail)


def _apply_ips(source, patch):
    if not patch.startswith(b"PATCH"):
        raise PatchError(ERROR_PATCH_UNREADABLE, "not an IPS patch")
    out = bytearray(source)
    pos = 5
    while True:
        if pos + 3 > len(patch):
            raise PatchError(ERROR_PATCH_UNREADABLE, "IPS patch ends without EOF")
        if patch[pos:pos + 3] == b"EOF":
            pos += 3
            break
        if pos + 5 > len(patch):
            raise PatchError(ERROR_PATCH_UNREADABLE, "IPS record cut short")
        offset = int.from_bytes(patch[pos:pos + 3], "big")
        size = int.from_bytes(patch[pos + 3:pos + 5], "big")
        pos += 5
        if size:
            chunk = patch[pos:pos + size]
            if len(chunk) != size:
                raise PatchError(ERROR_PATCH_UNREADABLE, "IPS record cut short")
            pos += size
        else:
            if pos + 3 > len(patch):
                raise PatchError(ERROR_PATCH_UNREADABLE, "IPS run cut short")
            size = int.from_bytes(patch[pos:pos + 2], "big")
            chunk = patch[pos + 2:pos + 3] * size
            pos += 3
        if offset > len(out):
            out.extend(bytes(offset - len(out)))
        out[offset:offset + size] = chunk
    if pos + 3 <= len(patch):
        # Lunar IPS: a size after EOF truncates the result.
        del out[int.from_bytes(patch[pos:pos + 3], "big"):]
    return bytes(out)


def _apply_bps(source, patch):
    if not patch.startswith(b"BPS1"):
        raise PatchError(ERROR_PATCH_UNREADABLE, "not a BPS patch")
    _check_footer(patch)
    source_crc = int.from_bytes(patch[-12:-8], "little")
    target_crc = int.from_bytes(patch[-8:-4], "little")
    source_size, pos = _varint(patch, 4)
    if len(source) != source_size or _crc(source) != source_crc:
        raise PatchError(ERROR_WRONG_BASE, "base ROM does not match")
    target_size, pos = _varint(patch, pos)
    _check_target_size(target_size)
    metadata_size, pos = _varint(patch, pos)
    pos += metadata_size
    end = len(patch) - 12
    out = bytearray(target_size)
    out_pos = source_rel = target_rel = 0
    while pos < end:
        data, pos = _varint(patch, pos)
        command, length = data & 3, (data >> 2) + 1
        if out_pos + length > target_size:
            raise PatchError(ERROR_PATCH_UNREADABLE, "BPS writes past the end")
        # Every read is checked to stay inside what it reads from: a slice
        # past the end would quietly shrink ``out``, a negative index wrap.
        if command == 0:  # source read
            if out_pos + length > len(source):
                raise _broken("BPS reads past the base ROM")
            out[out_pos:out_pos + length] = source[out_pos:out_pos + length]
        elif command == 1:  # target read
            if pos + length > end:
                raise _broken("BPS data runs past the end")
            out[out_pos:out_pos + length] = patch[pos:pos + length]
            pos += length
        else:
            delta, pos = _varint(patch, pos)
            step = -(delta >> 1) if delta & 1 else delta >> 1
            if command == 2:  # source copy
                source_rel += step
                if source_rel < 0 or source_rel + length > len(source):
                    raise _broken("BPS copies from outside the base ROM")
                out[out_pos:out_pos + length] = source[source_rel:source_rel + length]
                source_rel += length
            else:  # target copy: may overlap what it is writing, byte by byte
                target_rel += step
                if target_rel < 0 or target_rel >= out_pos:
                    raise _broken("BPS copies from what is not written yet")
                for index in range(length):
                    out[out_pos + index] = out[target_rel + index]
                target_rel += length
        out_pos += length
    if _crc(out) != target_crc:
        raise PatchError(ERROR_PATCH_UNREADABLE, "patched result does not match")
    return bytes(out)


def _apply_ups(source, patch):
    if not patch.startswith(b"UPS1"):
        raise PatchError(ERROR_PATCH_UNREADABLE, "not a UPS patch")
    _check_footer(patch)
    source_crc = int.from_bytes(patch[-12:-8], "little")
    target_crc = int.from_bytes(patch[-8:-4], "little")
    source_size, pos = _varint(patch, 4)
    if len(source) != source_size or _crc(source) != source_crc:
        raise PatchError(ERROR_WRONG_BASE, "base ROM does not match")
    target_size, pos = _varint(patch, pos)
    _check_target_size(target_size)
    out = bytearray(target_size)
    out[:min(len(source), target_size)] = source[:target_size]
    end = len(patch) - 12
    offset = 0
    while pos < end:
        skip, pos = _varint(patch, pos)
        offset += skip
        while True:
            if pos >= end:
                raise PatchError(ERROR_PATCH_UNREADABLE, "UPS hunk cut short")
            byte = patch[pos]
            pos += 1
            if byte == 0:
                offset += 1
                break
            if offset < target_size:
                out[offset] ^= byte
            offset += 1
    if _crc(out) != target_crc:
        raise PatchError(ERROR_PATCH_UNREADABLE, "patched result does not match")
    return bytes(out)


def read_base_bytes(base_path, extensions=(), max_bytes=None):
    """``(bytes, suffix)`` of a base ROM: the file's, or the ROM entry's of a
    ``.zip``. Raises :class:`PatchError` for what cannot be patched by copy,
    a ROM over ``max_bytes`` (default :data:`MAX_PATCHED_COPY_BYTES`)
    included, checked before it is read."""
    if max_bytes is None:
        max_bytes = MAX_PATCHED_COPY_BYTES
    base = Path(base_path)
    if base.suffix.lower() in UNPATCHABLE_BASE_EXTENSIONS:
        raise PatchError(ERROR_DISC)
    try:
        if archives.is_archive(base):
            info = archives.archive_rom_entry(base, extensions)
            if info is None:
                raise PatchError(ERROR_BASE_MISSING, "no ROM in the archive")
            if info.file_size > max_bytes:
                raise PatchError(ERROR_TOO_LARGE)
            with zipfile.ZipFile(base) as archive:
                return archive.read(info), Path(info.filename).suffix
        if base.stat().st_size > max_bytes:
            raise PatchError(ERROR_TOO_LARGE)
        return base.read_bytes(), base.suffix
    except (OSError, zipfile.BadZipFile) as exc:
        raise PatchError(ERROR_BASE_MISSING, str(exc)) from exc


def patched_bytes(patch_path, base_path, extensions=(), max_bytes=None):
    """The base ROM's bytes with the patch applied. Raises :class:`PatchError`.

    ``max_bytes`` caps the base ROM read for it (see :func:`read_base_bytes`).
    """
    fmt = patch_format(patch_path)
    if fmt not in APPLIED_FORMATS:
        raise PatchError(ERROR_NEEDS_SOFT_PATCH)
    data, suffix = read_base_bytes(base_path, extensions, max_bytes)
    try:
        patch = Path(patch_path).read_bytes()
    except OSError as exc:
        raise PatchError(ERROR_PATCH_UNREADABLE, str(exc)) from exc
    source, _stripped = prepare_source(data, suffix, patch, fmt, Path(patch_path).name)
    return apply_patch(source, patch, fmt)


# ----- pairing with a base ROM -----------------------------------------------


def display_name(patch_path, rom_names):
    """The library name of a patch: its file stem, or ``Stem (BPS)`` when a
    ROM of the console has that very name (``Game.ips`` beside ``Game.sfc``),
    so the two never share artwork or a label."""
    path = Path(patch_path)
    if path.stem in rom_names:
        return f"{path.stem} ({path.suffix.lstrip('.').upper()})"
    return path.stem


def _fold(text):
    return " ".join(str(text).casefold().split())


def match_by_name(patch_stem, roms):
    """The ROM a patch is named after, or None when no single one is.

    The same stem first (``Game.ips``/``Game.sfc``, RetroArch's own rule);
    then the longest ROM name the patch's name starts with
    (``Game (USA) [T-En].bps``); then the same title with the tags removed
    (``Chrono Trigger (Retranslation)`` -> ``Chrono Trigger (USA)``) when
    only one ROM has it -- two regions of the game is a choice for the user.
    """
    stem = _fold(patch_stem)
    for rom in roms:
        if _fold(rom["name"]) == stem:
            return rom
    prefixed = [rom for rom in roms if stem.startswith(_fold(rom["name"]) + " ")]
    if prefixed:
        return max(prefixed, key=lambda rom: len(rom["name"]))
    title = _fold(base_title(patch_stem))
    same_title = [rom for rom in roms if _fold(base_title(rom["name"])) == title]
    return same_title[0] if len(same_title) == 1 else None


def _rom_identity(rom, extensions):
    return hasher.rom_identity(rom["path"], extensions)


def _matches_without_header(requirement, rom, extensions):
    """Whether ``rom`` is the ROM a ``.bps``/``.ups`` asks for once its copier
    header is removed."""
    path = Path(rom["path"])
    if not archives.is_archive(path) and (
        path.suffix.lower() not in HEADER_EXTENSIONS
        or rom.get("size") != requirement.size + HEADER_SIZE
    ):
        return False
    try:
        data, suffix = read_base_bytes(path, extensions)
    except PatchError:
        return False
    return (
        has_copier_header(len(data), suffix)
        and len(data) - HEADER_SIZE == requirement.size
        and format(_crc(data[HEADER_SIZE:]), "08X") == requirement.crc32
    )


def match_by_checksum(requirement, roms, extensions):
    """The ROM whose size and CRC32 a ``.bps``/``.ups`` asks for, or None.
    Only ROMs of the right size are hashed (a zip's size is its entry's).
    A ROM that matches only without its copier header comes second."""
    for rom in roms:
        if not archives.is_archive(rom["path"]) and rom.get("size") != requirement.size:
            continue
        identity = _rom_identity(rom, extensions)
        if identity.size == requirement.size and identity.crc32 == requirement.crc32:
            return rom
    for rom in roms:
        if _matches_without_header(requirement, rom, extensions):
            return rom
    return None


def fits_base(patch_path, base_path, extensions=()):
    """False only when a ``.bps``/``.ups`` was made for another ROM than
    ``base_path``; a patch that names no ROM fits any."""
    requirement = source_requirement(patch_path)
    if requirement is None:
        return True
    try:
        size = Path(base_path).stat().st_size
    except OSError:
        return False
    base = {"path": str(base_path), "size": size}
    return match_by_checksum(requirement, [base], extensions) is not None


def find_base(patch_path, roms, pick=None, extensions=()):
    """The base ROM of a patch among ``roms`` (the console's ROM entries).

    In order: the user's pick (by path, or by checksum when the ROM was
    renamed or moved); the checksum a ``.bps``/``.ups`` carries; the name.
    None when nothing matches.
    """
    if pick:
        for rom in roms:
            if rom["path"] == pick.get("base"):
                return rom
        if pick.get("crc32") and pick.get("size") is not None:
            found = match_by_checksum(
                SourceRequirement(int(pick["size"]), pick["crc32"]), roms, extensions
            )
            if found is not None:
                return found
    requirement = source_requirement(patch_path)
    if requirement is not None:
        found = match_by_checksum(requirement, roms, extensions)
        if found is not None:
            return found
    return match_by_name(Path(patch_path).stem, roms)


def patch_entry(patch_path, console, info, roms, picks=None, extensions=()):
    """The library entry of a patch file: a scanner rom dict with ``patch``.

    ``info`` is the file's ``stat``; ``roms`` the console's ROM entries;
    ``picks`` a :class:`PatchBaseStore` or None.
    """
    path = Path(patch_path)
    pick = picks.get(str(path)) if picks is not None else None
    base = find_base(path, roms, pick, extensions)
    return {
        "name": display_name(path, {rom["name"] for rom in roms}),
        "path": str(path),
        "console": console,
        "size": int(info.st_size),
        "added": float(info.st_ctime),
        "patch": {
            "format": patch_format(path),
            "base": base["path"] if base else "",
            "base_name": base["name"] if base else "",
        },
    }


def patch_status(rom):
    """:data:`STATUS_READY`, :data:`STATUS_BASE_MISSING`, or None for a ROM."""
    info = (rom or {}).get("patch")
    if not isinstance(info, dict):
        return None
    return STATUS_READY if info.get("base") else STATUS_BASE_MISSING


def clean_patch_info(value):
    """A ``patch`` record from the playlist index, or None when malformed."""
    if not isinstance(value, dict) or value.get("format") not in FLAGS:
        return None
    return {
        "format": value["format"],
        "base": str(value.get("base") or ""),
        "base_name": str(value.get("base_name") or ""),
    }


class PatchBaseStore:
    """The base ROM the user picked for each patch, in Game details.

    ``{patch path: {"base": path, "size": n, "crc32": "ABCD1234"}}``: the
    checksum finds the ROM again after it is renamed or moved. Tolerant like
    the other small stores: a file that cannot be read means "no picks".
    """

    def __init__(self, store_file=None):
        self.store_file = Path(store_file) if store_file else store_path("rom_patch_bases")
        self._entries = self._load()

    def _load(self):
        try:
            data = json.loads(self.store_file.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("not an object")
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            quarantine_state_file(self.store_file, exc)
            return {}
        entries = {}
        for key, value in data.items():
            if isinstance(value, dict) and isinstance(value.get("base"), str):
                entry = dict(value)
                entry["base"] = from_stored_path(value["base"])
                entries[from_stored_path(str(key))] = entry
        return entries

    def _save(self):
        payload = {
            to_stored_path(key): {**value, "base": to_stored_path(value["base"])}
            for key, value in self._entries.items()
        }
        try:
            atomic_write_text(self.store_file, json.dumps(payload, indent=2, sort_keys=True))
        except OSError as exc:
            logger.info("patch base picks not saved: %s", exc)

    def get(self, patch_path):
        entry = self._entries.get(str(patch_path))
        return dict(entry) if entry else None

    def set(self, patch_path, base_path, extensions=()):
        """Pick ``base_path`` for a patch; None or "" goes back to automatic."""
        if not base_path:
            if self._entries.pop(str(patch_path), None) is not None:
                self._save()
            return
        identity = hasher.rom_identity(base_path, extensions)
        self._entries[str(patch_path)] = {
            "base": str(base_path),
            "size": identity.size,
            "crc32": identity.crc32,
        }
        self._save()

    def follow_base(self, old_base, new_base, patch_paths=()):
        """Follow a base ROM renamed or moved in the app.

        Every pick of ``old_base`` moves to ``new_base``; each patch of
        ``patch_paths`` (the ones paired with it automatically) gets it as a
        pick, since the name it was matched by is gone and an IPS has no
        checksum to find the ROM again.
        """
        old_base, new_base = str(old_base), str(new_base)
        changed = False
        for entry in self._entries.values():
            if entry.get("base") == old_base:
                entry["base"] = new_base
                changed = True
        for patch_path in patch_paths:
            if str(patch_path) not in self._entries:
                self._entries[str(patch_path)] = {"base": new_base}
                changed = True
        if changed:
            self._save()

    def rename(self, old_path, new_path):
        """Follow a patch renamed in the app."""
        entry = self._entries.pop(str(old_path), None)
        if entry is not None:
            self._entries[str(new_path)] = entry
            self._save()


# ----- launching -------------------------------------------------------------


def core_loads_from_memory(core_path):
    """Whether RetroArch can soft-patch for this core: the core reads the game
    from memory, not from the file itself (``needs_fullpath`` in its ``.info``).

    False when the ``.info`` file is not beside the core: a patched copy then
    works either way, while a wrong guess would start the unpatched game.
    """
    info = Path(core_path).with_suffix(".info")
    try:
        text = info.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep and key.strip() == "needs_fullpath":
            return value.strip().strip('"').lower() != "true"
    return True


def battery_save_dir(patch_path):
    """Open question 3: a patched game's battery save goes beside the patch
    file, the way a ROM's goes beside the ROM."""
    return Path(patch_path).parent


@dataclass
class LaunchPlan:
    """What RetroArch is handed for a patched game."""

    content: Path
    args: list = field(default_factory=list)
    save_dir: Path = None


def launch_dir(runtime_dir):
    return Path(runtime_dir) / LAUNCH_DIR_NAME


def clear_launch_dir(runtime_dir):
    """Delete the links and patched copies of earlier launches."""
    folder = launch_dir(runtime_dir)
    try:
        entries = list(folder.iterdir())
    except OSError:
        return
    for entry in entries:
        try:
            entry.unlink()
        except OSError as exc:
            logger.debug("patched launch file not removed: path=%s error=%s", entry, exc)


def _link_or_copy(source, dest):
    """A hard link, which has the target's name for RetroArch whatever the
    base is called; a copy where one cannot be made (another disk)."""
    try:
        os.link(source, dest)
    except OSError:
        shutil.copyfile(source, dest)


def plan_launch(patch_path, base_path, core_path, runtime_dir, extensions=()):
    """How to start a patched game. Raises :class:`PatchError`.

    A core that reads the game from memory gets a link named after the patch
    and the patch's flag: RetroArch patches as it loads. Any other core, and a
    base ROM whose copier header must go (:func:`strips_header`), gets a
    patched copy under that name, written here (not ``.xdelta``, not a disc).
    """
    patch = Path(patch_path)
    fmt = patch_format(patch)
    if not base_path or not Path(base_path).is_file():
        raise PatchError(ERROR_BASE_MISSING)
    if not patch.is_file():
        raise PatchError(ERROR_PATCH_UNREADABLE, "patch file missing")
    base = Path(base_path)
    folder = launch_dir(runtime_dir)
    clear_launch_dir(runtime_dir)
    folder.mkdir(parents=True, exist_ok=True)
    stem = save_stem(patch)
    if core_loads_from_memory(core_path) and not strips_header(patch, base, extensions):
        # RetroArch skips a BPS/UPS made for another ROM and starts the plain
        # game, under the patch's saves: refused here instead, as the copy
        # path refuses it.
        if not fits_base(patch, base, extensions):
            raise PatchError(ERROR_WRONG_BASE)
        content = folder / f"{stem}{base.suffix}"
        try:
            _link_or_copy(base, content)
        except OSError as exc:
            raise PatchError(ERROR_BASE_MISSING, str(exc)) from exc
        return LaunchPlan(content, [FLAGS[fmt], str(patch)], battery_save_dir(patch))
    if fmt not in APPLIED_FORMATS:
        raise PatchError(ERROR_NEEDS_SOFT_PATCH)
    source, suffix = read_base_bytes(base, extensions)
    try:
        patch_data = patch.read_bytes()
    except OSError as exc:
        raise PatchError(ERROR_PATCH_UNREADABLE, str(exc)) from exc
    source, _stripped = prepare_source(source, suffix, patch_data, fmt, patch.name)
    data = apply_patch(source, patch_data, fmt)
    content = folder / f"{stem}{suffix}"
    try:
        atomic_write_bytes(content, data)
    except OSError as exc:
        raise PatchError(ERROR_TOO_LARGE, str(exc)) from exc
    return LaunchPlan(content, [], battery_save_dir(patch))
