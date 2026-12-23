"""BIOS folders whose core boots any file of its own (issue 1415).

pcsx2 lists every file in ``<system>/pcsx2/bios/`` and boots the one that is
a PS2 BIOS, whatever its name. Its catalog entry (``any_in_folder`` in
``bios_catalog``) is therefore satisfied by any file there that passes the
console's check, and a file is imported under its own name only when it
passes. The check reads the file, never a hash list: OpenEmux knows no BIOS
by its contents.
"""

from pathlib import Path

#: A PS2 BIOS dump is 4 MiB; a file larger than this is not one.
MAX_BYTES = 16 * 1024 * 1024

#: How far pcsx2 looks for the ROM directory: 512 Ki entries of 16 bytes.
ROMDIR_SCAN_BYTES = 512 * 1024 * 16

_ENTRY = 16
_CHUNK = 64 * 1024


def looks_like_ps2_bios(path):
    """pcsx2's own test of a BIOS (``LoadBiosVersion``): read as 16-byte
    entries from the start, the file has one whose name begins with ``RESET``
    in its first 8 MiB. A zip, a text file or a disc image has none.
    """
    path = Path(path)
    try:
        if not path.is_file() or path.stat().st_size > MAX_BYTES:
            return False
        with open(path, "rb") as handle:
            # Read in chunks: the directory sits near the start of a real dump,
            # so the answer usually comes from the first one.
            read = 0
            while read < ROMDIR_SCAN_BYTES:
                chunk = handle.read(_CHUNK)
                if not chunk:
                    return False
                if any(chunk.startswith(b"RESET", offset) for offset in range(0, len(chunk), _ENTRY)):
                    return True
                read += len(chunk)
    except OSError:
        return False
    return False

#: The checks an ``any_in_folder`` entry names.
CHECKS = {"ps2": looks_like_ps2_bios}


def accepts(entry, path):
    """Whether ``path`` is a file ``entry``'s folder would boot."""
    return CHECKS[entry["any_in_folder"]](path)


def bios_files_in(directory, entry):
    """The names of the files in ``directory`` that satisfy ``entry``, sorted.

    Hidden files are left out. A folder that is not there holds none.
    """
    try:
        paths = sorted(Path(directory).iterdir())
    except OSError:
        return []
    return [path.name for path in paths if not path.name.startswith(".") and accepts(entry, path)]
