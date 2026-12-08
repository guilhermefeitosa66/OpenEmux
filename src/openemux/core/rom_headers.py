"""Dump headers and byte orders, found by signature (issue 1211).

No-Intro hashes a cartridge's data, not what an emulator or a copier device
put in front of it. An NES file keeps its 16-byte iNES header because every
emulator needs it, so its CRC never equals No-Intro's. To compare a file with
a DAT, the header has to go first, and Nintendo 64 images have to be in the
big-endian order No-Intro uses.

Headers are found by their signature, never by a fixed offset: a headerless
NES dump stripped of 16 bytes would lose real data and match nothing.

Widget-free, one test file: the repo's core-module convention.
"""

import array

#: ``system id -> (signature, where it starts, header size)``.
SIGNATURE_HEADERS = {
    "FC": (b"NES\x1a", 0, 16),
    "FDS": (b"FDS\x1a", 0, 16),
    "LYNX": (b"LYNX", 0, 64),
    "A7800": (b"ATARI7800", 1, 128),
}

#: How many bytes of a file :func:`header_size` and :func:`n64_order` read.
HEAD_BYTES = 16

# The SNES copier header: one rule for the dump check and for applying a
# patch (issue 1169, ``rom_patches`` imports it from here).

#: A copier header's size, and the extensions of the ROMs that may have one.
COPIER_HEADER_SIZE = 512
COPIER_EXTENSIONS = frozenset({".smc", ".sfc", ".swc", ".fig"})

#: The first four bytes of a Nintendo 64 image, in each byte order.
N64_BIG_ENDIAN = b"\x80\x37\x12\x40"  # .z64, what No-Intro hashes
N64_BYTE_SWAPPED = b"\x37\x80\x40\x12"  # .v64
N64_LITTLE_ENDIAN = b"\x40\x12\x37\x80"  # .n64

Z64, V64, N64 = "z64", "v64", "n64"

_N64_ORDERS = {N64_BIG_ENDIAN: Z64, N64_BYTE_SWAPPED: V64, N64_LITTLE_ENDIAN: N64}


def has_copier_header(size, suffix):
    """Whether a file of ``size`` bytes with extension ``suffix`` starts
    with an SNES copier header: 512 bytes over a multiple of 1 KiB."""
    return str(suffix).lower() in COPIER_EXTENSIONS and size % 1024 == COPIER_HEADER_SIZE


def header_size(system_id, head, size, suffix):
    """How many bytes at the start of the file are a header, not the dump.

    ``head`` is the file's first :data:`HEAD_BYTES` bytes (or all of it, if
    shorter), ``size`` its size, ``suffix`` its extension. 0 when it has none.
    """
    if system_id == "SFC":
        return COPIER_HEADER_SIZE if has_copier_header(size, suffix) else 0
    rule = SIGNATURE_HEADERS.get(system_id)
    if rule is None:
        return 0
    signature, offset, length = rule
    if size <= length or head[offset:offset + len(signature)] != signature:
        return 0
    return length


def n64_order(system_id, head):
    """The byte order of a Nintendo 64 image (:data:`Z64`, :data:`V64` or
    :data:`N64`), or None for anything else."""
    if system_id != "N64":
        return None
    return _N64_ORDERS.get(bytes(head[:4]))


def to_big_endian(data, order):
    """``data`` (a whole number of 4-byte words) in big-endian order.

    A trailing part word, which a real image never has, is left as it is.
    """
    if order not in (V64, N64):
        return data
    whole = len(data) - len(data) % 4
    words = array.array("H" if order == V64 else "I", data[:whole])
    # "H" swaps the two bytes of each 16-bit half; "I" reverses each word.
    words.byteswap()
    return words.tobytes() + data[whole:]
