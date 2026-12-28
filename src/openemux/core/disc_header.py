"""GameCube and Wii disc images told apart by their first bytes (issue 1513).

Both consoles play on Dolphin and share ``.iso``, ``.rvz``, ``.wia`` and
``.ciso``. In the library the folder a game sits in decides its console; a
file imported from anywhere else is read here, a few bytes only, never the
whole image:

- a plain image carries the Wii magic ``0x5D1C9EA3`` at ``0x18`` or the
  GameCube magic ``0xC2339F3D`` at ``0x1C``, both big-endian;
- Dolphin's ``.rvz`` and ``.wia`` start with ``RVZ\\x01`` / ``WIA\\x01`` and
  keep the disc type (a big-endian u32 at ``0x48``: 1 GameCube, 2 Wii)
  readable without decompressing, followed by a copy of the disc header at
  ``0x58``;
- a ``.wbfs`` is always a Wii disc, its header at its first sector;
- a ``.ciso`` holds the disc as it is after a 32 KiB block map.

The Wii game id (``SMNE01``) read from the same header is what
:mod:`openemux.core.wii_controllers` picks a game's controller by.

Anything short, unreadable or unknown is ``None``: the extension order decides,
as it did before. Widget-free, one test file: the repo's core-module convention.
"""

import logging

logger = logging.getLogger(__name__)

GC = "GC"
WII = "WII"

#: The most :func:`read_console` reads: the plain magics end at 0x20, the
#: RVZ/WIA disc type at 0x4C.
HEADER_BYTES = 0x60

#: The most :func:`read_wii_game_id` reads: a CISO's disc header sits after
#: its 32 KiB block map.
ID_BYTES = 0x8000 + 0x20

_WII_MAGIC = 0x5D1C9EA3
_GC_MAGIC = 0xC2339F3D
_WII_MAGIC_AT = 0x18
_GC_MAGIC_AT = 0x1C
_DISC_TYPE_AT = 0x48
_DISC_TYPES = {1: GC, 2: WII}
_CONTAINERS = (b"RVZ\x01", b"WIA\x01")
#: Where an RVZ or WIA file keeps its copy of the disc header.
_CONTAINER_DISC_AT = 0x58
_WBFS = b"WBFS"
#: The byte of a WBFS header that gives its sector size, as a power of two.
_WBFS_SECTOR_SHIFT_AT = 8
_CISO = b"CISO"
_CISO_DISC_AT = 0x8000
_ID_LENGTH = 6


def _u32(head, at):
    if len(head) < at + 4:
        return None
    return int.from_bytes(head[at:at + 4], "big")


def nintendo_console(head):
    """``"GC"`` or ``"WII"`` for a disc header that says so, else ``None``.
    A CISO's disc header is :data:`ID_BYTES` in, past its block map."""
    if head[:4] == _CISO:
        return nintendo_console(head[_CISO_DISC_AT:])
    if head[:4] in _CONTAINERS:
        return _DISC_TYPES.get(_u32(head, _DISC_TYPE_AT))
    if head[:4] == _WBFS:
        return WII
    if _u32(head, _WII_MAGIC_AT) == _WII_MAGIC:
        return WII
    if _u32(head, _GC_MAGIC_AT) == _GC_MAGIC:
        return GC
    return None


def _read_head(path, size):
    try:
        with open(path, "rb") as handle:
            return handle.read(size)
    except OSError as exc:
        logger.debug("disc_header: cannot read %s: %s", path, exc)
        return None


def read_console(path):
    """The console the disc image at ``path`` names, reading at most
    :data:`HEADER_BYTES` (:data:`ID_BYTES` for a CISO); ``None`` when it
    cannot be read or told."""
    head = _read_head(path, HEADER_BYTES)
    if head is not None and head[:4] == _CISO:
        head = _read_head(path, ID_BYTES)
    return None if head is None else nintendo_console(head)


def _wii_disc_at(head):
    """Where the Wii disc header of the file starting with ``head`` begins."""
    if head[:4] == _WBFS:
        shift = head[_WBFS_SECTOR_SHIFT_AT] if len(head) > _WBFS_SECTOR_SHIFT_AT else None
        return 1 << shift if shift is not None and 9 <= shift <= 12 else None
    if head[:4] == _CISO:
        return _CISO_DISC_AT if nintendo_console(head) == WII else None
    if nintendo_console(head) != WII:
        return None
    return _CONTAINER_DISC_AT if head[:4] in _CONTAINERS else 0


def wii_game_id(head):
    """The game id (``SMNE01``) of the Wii disc whose file starts with
    ``head``; ``None`` for a GameCube disc, anything else or a short file."""
    at = _wii_disc_at(head)
    if at is None or len(head) < at + _ID_LENGTH:
        return None
    game_id = head[at:at + _ID_LENGTH]
    if not all(0x41 <= byte <= 0x5A or 0x30 <= byte <= 0x39 for byte in game_id):
        return None
    return game_id.decode("ascii")


def read_wii_game_id(path):
    """:func:`wii_game_id` of the file at ``path``, reading at most
    :data:`ID_BYTES`; ``None`` when it cannot be read or told."""
    head = _read_head(path, ID_BYTES)
    return None if head is None else wii_game_id(head)
