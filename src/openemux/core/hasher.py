import hashlib
import logging
import zipfile
import zlib
from collections import namedtuple
from functools import lru_cache
from pathlib import Path

from openemux.core import archives, rom_headers

logger = logging.getLogger(__name__)

#: What identifies a ROM by content: its file name (extension included), size,
#: CRC32 and MD5. Any field may be None when it could not be read.
RomIdentity = namedtuple("RomIdentity", "file_name size crc32 md5")

#: What a dump checklist (No-Intro, Redump) compares: the size, CRC32 and
#: SHA-1 of the dump itself, with any header left out (``skipped`` bytes) and
#: a Nintendo 64 image in big-endian order (issue 1211). ``sha1`` is None for
#: an archived entry too big to read.
DumpHashes = namedtuple("DumpHashes", "size crc32 sha1 skipped")

#: Above this uncompressed size an archived ROM is identified by CRC and size
#: only: those come from the zip's directory for free, while the MD5 needs the
#: whole entry decompressed, which for a disc-sized file would stall a worker.
ARCHIVE_MD5_CAP_BYTES = 64 * 1024 * 1024


def compute_crc32(rom_path: str, chunk_size: int = 65536) -> str:
    """Compute CRC32 hash of a ROM file, returned as uppercase hex string."""
    return rom_digests(rom_path)[0]


def compute_md5(rom_path: str) -> str:
    """MD5 of a ROM file as an uppercase hex string."""
    return rom_digests(rom_path)[1]


def rom_digests(rom_path, chunk_size: int = 65536):
    """``(crc32, md5)`` for a ROM, read once and remembered.

    A cover-sync pass asked for a ROM's CRC in the name-index stage and then
    for its CRC *and* MD5 in the ScreenScraper stage, and did it again for the
    box-art and label passes -- up to six full reads of the same file, which
    for a PlayStation or PC-Engine CD image is minutes of pure I/O
    (issue #231). Both digests now come from one pass, memoized on the file's
    identity so every later stage is free.

    The key carries mtime and size, so a ROM that changed on disk is re-read
    rather than answered from a stale entry.
    """
    return _all_digests(rom_path, chunk_size)[:2]


def rom_sha1(rom_path, extensions=()):
    """SHA-1 of a ROM as an uppercase hex string, from the same single read as
    its CRC32 and MD5 (issue 1211). For a ``.zip`` it is the ROM inside, like
    :func:`rom_identity`'s CRC, and None above :data:`ARCHIVE_MD5_CAP_BYTES`.

    Never raises: None when the file cannot be read.
    """
    path = Path(rom_path)
    if archives.is_archive(path):
        info = archives.archive_rom_entry(path, extensions)
        if info is not None:
            if info.file_size > ARCHIVE_MD5_CAP_BYTES:
                return None
            return _archive_entry_digests(path, info)[1]
    try:
        return _all_digests(path)[2]
    except OSError as exc:
        logger.debug("hasher sha1 unavailable: error=%s", exc)
        return None


def _all_digests(rom_path, chunk_size: int = 65536):
    """``(crc32, md5, sha1)``: :func:`rom_digests`' single read, SHA-1 included."""
    path = Path(rom_path)
    try:
        stat = path.stat()
        stamp = (stat.st_mtime_ns, stat.st_size)
    except OSError:
        # Unreadable: let the read itself raise, as it always did.
        return _digests(str(path), None, chunk_size)
    return _cached_digests(str(path), stamp, chunk_size)


@lru_cache(maxsize=1024)
def _cached_digests(path, _stamp, chunk_size):
    return _digests(path, _stamp, chunk_size)


def _digests(path, _stamp, chunk_size):
    crc = 0
    md5 = hashlib.md5()  # nosec B324 - content fingerprint, not security
    sha1 = hashlib.sha1(usedforsecurity=False)  # what dump lists compare
    with open(path, "rb") as handle:
        while chunk := handle.read(chunk_size):
            crc = zlib.crc32(chunk, crc)
            md5.update(chunk)
            sha1.update(chunk)
    return format(crc & 0xFFFFFFFF, "08X"), md5.hexdigest().upper(), sha1.hexdigest().upper()


def rom_identity(rom_path, extensions=()):
    """The :data:`RomIdentity` of a ROM, as a content lookup should see it.

    For a ``.zip`` it describes the ROM *inside* -- the entry the scanner
    names the game after -- because the archive's own CRC, MD5 and size match
    no database: a zipped Game Boy library never found a cartridge label on
    ScreenScraper (issue #506). An archive that holds no matching entry, or
    cannot be read, is described as the plain file it is.

    Never raises: what cannot be read comes back as None.
    """
    path = Path(rom_path)
    if archives.is_archive(path):
        identity = _archive_identity(path, extensions)
        if identity is not None:
            return identity
    try:
        crc, md5 = rom_digests(path)
    except OSError as exc:
        logger.debug("hasher digests unavailable: error=%s", exc)
        crc = md5 = None
    try:
        size = path.stat().st_size
    except OSError:
        size = None
    return RomIdentity(path.name, size, crc, md5)


def _archive_identity(path, extensions):
    try:
        stat = path.stat()
    except OSError:
        return None
    return _cached_archive_identity(
        str(path), (stat.st_mtime_ns, stat.st_size), tuple(sorted(extensions))
    )


@lru_cache(maxsize=1024)
def _cached_archive_identity(path, _stamp, extensions):
    info = archives.archive_rom_entry(path, extensions)
    if info is None:
        return None
    md5 = None
    if info.file_size <= ARCHIVE_MD5_CAP_BYTES:
        md5 = _archive_entry_digests(path, info)[0]
    return RomIdentity(
        Path(info.filename).name,
        info.file_size,
        format(info.CRC & 0xFFFFFFFF, "08X"),
        md5,
    )


def _archive_entry_digests(path, info):
    """``(md5, sha1)`` of an archived ROM, from one decompression.

    Game details shows both (issue 1272): asked one after the other, they
    used to decompress the entry twice. Remembered while the archive is
    unchanged; ``(None, None)`` when it cannot be read.
    """
    try:
        stat = Path(path).stat()
    except OSError:
        return None, None
    return _cached_entry_digests(str(path), (stat.st_mtime_ns, stat.st_size), info.filename)


@lru_cache(maxsize=1024)
def _cached_entry_digests(path, _stamp, entry_name, chunk_size=65536):
    md5 = hashlib.md5()  # nosec B324 - content fingerprint, not security
    sha1 = hashlib.sha1(usedforsecurity=False)  # what dump lists compare
    try:
        with zipfile.ZipFile(path) as archive, archive.open(entry_name) as handle:
            while chunk := handle.read(chunk_size):
                md5.update(chunk)
                sha1.update(chunk)
    except Exception as exc:  # noqa: BLE001 - CRC and size still identify it
        logger.debug("hasher archive digests unavailable: path=%s error=%s", path, exc)
        return None, None
    return md5.hexdigest().upper(), sha1.hexdigest().upper()


def dump_hashes(rom_path, system_id, extensions=()):
    """The :data:`DumpHashes` a dump list may know a cartridge by, best first.

    The dump without its header (or byte-swapped to big-endian, for N64)
    first; when a header was skipped, the whole file too, since some lists
    carry headered entries. For a ``.zip``, the ROM inside: its CRC and size
    come free from the archive's directory, and an entry above
    :data:`ARCHIVE_MD5_CAP_BYTES` is described by those alone, unread.

    Read once and remembered while the file is unchanged. Never raises: an
    empty list when nothing could be read.
    """
    path = Path(rom_path)
    try:
        stat = path.stat()
    except OSError:
        return []
    return list(
        _cached_dump_hashes(
            str(path), (stat.st_mtime_ns, stat.st_size), system_id, tuple(sorted(extensions))
        )
    )


@lru_cache(maxsize=1024)
def _cached_dump_hashes(path, _stamp, system_id, extensions):
    path = Path(path)
    if archives.is_archive(path):
        info = archives.archive_rom_entry(path, extensions)
        if info is None:
            return ()
        if info.file_size > ARCHIVE_MD5_CAP_BYTES:
            return (DumpHashes(info.file_size, format(info.CRC & 0xFFFFFFFF, "08X"), None, 0),)
        return tuple(_archive_dump_hashes(path, info, system_id))
    try:
        size = path.stat().st_size
        with open(path, "rb") as handle:
            return tuple(_stream_dump_hashes(handle, size, path.suffix, system_id))
    except OSError as exc:
        logger.debug("hasher dump hashes unavailable: path=%s error=%s", path, exc)
        return ()


def _archive_dump_hashes(path, info, system_id):
    try:
        with zipfile.ZipFile(path) as archive, archive.open(info) as handle:
            return _stream_dump_hashes(handle, info.file_size, Path(info.filename).suffix, system_id)
    except Exception as exc:  # noqa: BLE001 - a broken archive identifies nothing
        logger.debug("hasher archive dump hashes unavailable: path=%s error=%s", path, exc)
        return []


def _stream_dump_hashes(handle, size, suffix, system_id, chunk_size=65536):
    """One read of ``handle`` for the dump's hashes and, when a header is
    skipped, the whole file's."""
    head = handle.read(rom_headers.HEAD_BYTES)
    skip = rom_headers.header_size(system_id, head, size, suffix)
    order = rom_headers.n64_order(system_id, head)
    body_crc, body_sha1 = 0, hashlib.sha1(usedforsecurity=False)
    whole_crc, whole_sha1 = zlib.crc32(head), hashlib.sha1(head, usedforsecurity=False)
    pending = head[skip:]
    if skip > len(head):
        pending = handle.read(skip - len(head))
        whole_crc = zlib.crc32(pending, whole_crc)
        whole_sha1.update(pending)
        pending = b""
    while True:
        chunk = handle.read(chunk_size)
        if skip:
            whole_crc = zlib.crc32(chunk, whole_crc)
            whole_sha1.update(chunk)
        data = pending + chunk
        if not data:
            break
        if order and chunk:
            # Whole words only, so a word is never split between two reads.
            cut = len(data) - len(data) % 4
            data, pending = data[:cut], data[cut:]
        else:
            pending = b""
        data = rom_headers.to_big_endian(data, order)
        body_crc = zlib.crc32(data, body_crc)
        body_sha1.update(data)
    found = [DumpHashes(size - skip, _hex_crc(body_crc), body_sha1.hexdigest().upper(), skip)]
    if skip:
        found.append(DumpHashes(size, _hex_crc(whole_crc), whole_sha1.hexdigest().upper(), 0))
    return found


def _hex_crc(crc):
    return format(crc & 0xFFFFFFFF, "08X")


def forget_rom_digests():
    """Drop the memo. For tests, and for anything editing ROMs in place."""
    _cached_digests.cache_clear()
    _cached_archive_identity.cache_clear()
    _cached_dump_hashes.cache_clear()
    _cached_entry_digests.cache_clear()
