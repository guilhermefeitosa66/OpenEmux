"""The whole library in one file: the backup (issue 1461).

One zip holds the games, their BIOS files, covers and cartridge labels, and
what OpenEmux knows about each game (:mod:`openemux.core.library_stores`).
Accounts, keys, saves and settings are not in it.

**The format** (``openemux-library-<date>.zip``)::

    roms/<console folder>/<file>        the ROM folder as it is, with its
                                        covers/, labels/ and bios/ folders
    openemux-library.json               written last: what the archive holds

The JSON has the format ``version``, each console ``folder`` and its console,
the ``games`` (console folder, path below it, size and #1209 fingerprint), the
``files``, and the ``stores``, where a game is its number in ``games``. No
full path is in there. ``docs/library-backup.md`` describes every field.

Nothing is compressed: a ROM hardly shrinks, the size shown beforehand is the
size it takes, and :mod:`openemux.core.library_restore` can refuse whatever
says it is larger than the bytes it has. Zip64 covers files and archives
above 4 GB.

A backup is written to a hidden ``.part`` file and renamed once it is whole.
:class:`Leftovers` remembers that file while it exists, so the next start
removes it if the app was killed.

Widget-free, one test file.
"""

import errno
import json
import logging
import os
import shutil
import time
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from openemux import __version__
from openemux.core import disc_sheets, game_relink, library_layout, library_stores, rom_files
from openemux.core.archives import is_archive
from openemux.core.atomic_write import StagedFile, atomic_write_text
from openemux.core.bios_catalog import folder_entry
from openemux.core.bios_folder import accepts
from openemux.core.bios_importer import canonical_bios_names
from openemux.core.dir_walk import directory_stamps, relative_to_base, walk_entries
from openemux.core.paths import PATH_ERRORS
from openemux.core.rom_patches import FORMATS as PATCH_FORMATS
from openemux.core.save_backup import is_battery_save
from openemux.core.scraper import COVER_ART, LABEL_ART, SUPPORTED_COVER_EXTS
from openemux.core.systems import get_supported_extensions, get_track_extensions

logger = logging.getLogger(__name__)

FORMAT = "openemux-library"

#: Bumped when an older app could no longer read the archive.
FORMAT_VERSION = 1

DOCUMENT = "openemux-library.json"
ROMS_PREFIX = "roms"
PART_SUFFIX = ".part"

KIND_GAME = "game"
KIND_BIOS = "bios"
KIND_COVER = "cover"
KIND_LABEL = "label"

#: Room left on a disk after a backup or a restore.
SPACE_MARGIN = 64 * 1024 * 1024

#: What one file adds to the archive beside its bytes: its two zip headers
#: and its line in the document, generously.
FILE_OVERHEAD = 1024

CHUNK = 1024 * 1024

#: The largest file FAT32 holds.
FAT32_LIMIT = 2**32 - 1

_ART_KINDS = {COVER_ART: KIND_COVER, LABEL_ART: KIND_LABEL}

#: Files of a disc game no console lists as a game or a track of its own.
_DISC_COMPANIONS = frozenset({".ccd", ".img", ".sub", ".sbi", ".lsd", ".mds", ".mdf"})


class BackupError(Exception):
    """A backup or a restore that did not happen, and why.

    ``reason`` is one of the ``REASON_*``; ``needed`` and ``free`` are bytes,
    for :data:`REASON_NO_SPACE`; the message is for the log, or the system's
    own words for :data:`REASON_FAILED`.
    """

    def __init__(self, reason, message="", needed=0, free=0):
        super().__init__(message or reason)
        self.reason = reason
        self.needed = needed
        self.free = free


REASON_FAILED = "failed"
REASON_NO_SPACE = "no_space"
#: The disk cannot hold a file this large (FAT32 stops at 4 GB).
REASON_FILE_TOO_LARGE = "file_too_large"
#: The chosen folder is part of the library the backup is made of.
REASON_IN_LIBRARY = "in_library"
REASON_NOT_A_BACKUP = "not_a_backup"
REASON_NEWER = "newer"
REASON_DAMAGED = "damaged"
#: The archive asks for something no backup of ours holds.
REASON_UNSAFE = "unsafe"


class JobCancelled(Exception):
    """The player stopped the backup or the restore."""


def error_from(exc, part=None):
    """The :class:`BackupError` that tells an ``OSError`` to the player.

    ``part`` is the file that was being written.
    """
    if exc.errno == errno.EFBIG or (part is not None and _stopped_at_4gb(part)):
        return BackupError(REASON_FILE_TOO_LARGE, str(exc))
    return BackupError(REASON_FAILED, exc.strerror or str(exc))


def _stopped_at_4gb(part):
    """Whether writing ``part`` ended where FAT32 does, with room left on the
    disk. Windows calls that a full disk."""
    try:
        size = part.stat().st_size
        return FAT32_LIMIT - 2 * CHUNK <= size <= FAT32_LIMIT and shutil.disk_usage(part.parent).free > SPACE_MARGIN
    except OSError:
        return False


def check_file_size(path, size):
    """Raise :class:`BackupError` when the disk cannot hold a file of ``size``
    bytes at ``path``, however much is free. ``path`` is left empty.

    Linux refuses to move to a position its filesystem has no room for, so
    nothing is written to find out. Where the move is allowed and the write
    is not, :func:`error_from` tells the same.
    """
    with open(path, "wb") as probe:
        try:
            os.lseek(probe.fileno(), size, os.SEEK_SET)
        except OSError as exc:
            raise BackupError(REASON_FILE_TOO_LARGE, str(exc)) from exc


@dataclass(frozen=True)
class BackupFile:
    """One file going into the archive."""

    source: Path
    folder: str
    path: str
    kind: str
    size: int
    mtime_ns: int


@dataclass
class BackupPlan:
    """What a backup would hold, before anything is written."""

    roms_dir: Path
    #: ``{folder name: (console, is it the console's primary folder)}``.
    folders: dict = field(default_factory=dict)
    files: list = field(default_factory=list)

    @property
    def total_bytes(self):
        return sum(file.size for file in self.files)

    def count(self, kind):
        return sum(1 for file in self.files if file.kind == kind)


def file_kind(console, path):
    """What the file at ``path`` (below its console folder) is, by its name.

    None for what is no part of a backup: a hidden file, art that is no
    picture, and anything in ``bios/`` that is no BIOS, which is where some
    cores keep their memory cards. A :data:`KIND_GAME` is anything else; the
    planner still leaves the saves among those out.
    """
    parts = PurePosixPath(path).parts
    if any(part.startswith(".") for part in parts) or not is_file_name(path):
        return None
    reserved = next(
        (index for index, part in enumerate(parts[:-1]) if library_layout.is_reserved_subfolder(part)), None
    )
    if reserved is None:
        return KIND_GAME
    kind = parts[reserved].casefold()
    if kind == KIND_BIOS:
        return KIND_BIOS if _is_bios_place(console, parts[reserved + 1:]) else None
    if len(parts) != 2 or PurePosixPath(parts[-1]).suffix.lower().lstrip(".") not in SUPPORTED_COVER_EXTS:
        return None
    return _ART_KINDS[kind]


def _is_bios_place(console, parts):
    """Whether ``parts``, below ``bios/``, is where ``console`` has a BIOS: a
    name of the catalog, or any name in a folder whose core boots whatever
    BIOS is there (pcsx2, issue 1415)."""
    if parts[-1].lower() in canonical_bios_names(console):
        return True
    folder = folder_entry(console)
    return folder is not None and PurePosixPath(*parts[:-1]).as_posix() == folder["folder"]


def is_file_name(text):
    """Whether ``text`` can be bytes on a disk. A broken UTF-16 name, which
    only Windows can make, cannot be written anywhere else."""
    try:
        text.encode("utf-8", PATH_ERRORS)
    except UnicodeEncodeError:
        return False
    return True


def _is_game_file(path, console, listed):
    """Whether a file of a console folder belongs to a game.

    ``listed`` is what the sheets of its folder name: a track is a track
    whatever its extension, and one no sheet names may be a memory card.
    """
    if disc_sheets.same_file_key(path) in listed:
        return True
    suffix = path.suffix.lower()
    known = {*get_supported_extensions(console), *PATCH_FORMATS, *_DISC_COMPANIONS}
    if suffix in known or is_archive(path) or disc_sheets.is_sheet(path):
        return True
    return suffix in get_track_extensions(console) and not is_battery_save(path, console, listed)


def plan_backup(roms_dir, cancelled=lambda: False):
    """Every file a backup of ``roms_dir`` would hold, from its listing alone.

    Links are followed, as the scan does: the archive gets the file. The walk
    enters no folder twice, which ends a loop of links, and a folder two
    console folders lead to goes in once.
    """
    layout = library_layout.layout_for(roms_dir)
    plan = BackupPlan(Path(roms_dir))
    seen = set()
    for console in layout.consoles():
        primary = layout.primary(console)
        for entry in layout.entries_for(console):
            try:
                info = entry.path.stat()
            except OSError:  # pragma: no cover - a folder that vanished since the listing
                continue
            if (info.st_dev, info.st_ino) in seen:
                continue
            seen.add((info.st_dev, info.st_ino))
            plan.folders[entry.name] = (console, entry.path == primary)
            plan.files.extend(_folder_files(entry, console, cancelled))
    plan.files = _each_once(plan.files, layout.roms_dir)
    return plan


def _each_once(files, roms_dir):
    """``files`` without the ones another path of the library leads to as well.

    The one kept is where the file really is, or else the first.
    """
    root = os.path.realpath(roms_dir)
    folders, chosen, places = {}, {}, []
    for file in files:
        parent = file.source.parent
        if parent not in folders:
            real = os.path.realpath(parent)
            folders[parent] = (real, real == os.path.join(root, parent.relative_to(roms_dir)))
        real, is_there = folders[parent]
        place = (real, file.source.name)
        places.append(place)
        if place not in chosen or (is_there and not chosen[place][1]):
            chosen[place] = (file, is_there)
    return [file for file, place in zip(files, places, strict=True) if chosen[place][0] is file]


def _folder_files(entry, console, cancelled):
    listed = {}
    for path, info in walk_entries(entry.path):
        if cancelled():
            raise JobCancelled()
        if info is None or library_layout.is_library_backup(path):
            continue
        relative = path.relative_to(entry.path).as_posix()
        kind = file_kind(console, relative)
        if kind is None:
            continue
        if kind == KIND_BIOS:
            folder = folder_entry(console)
            if folder is not None and not accepts(folder, path):
                # Its name says nothing, so the file itself has to.
                continue
        if kind == KIND_GAME:
            if path.parent not in listed:
                listed[path.parent] = disc_sheets.folder_listed_files(path.parent)
            if not _is_game_file(path, console, listed[path.parent]):
                continue
        yield BackupFile(path, entry.name, relative, kind, info.st_size, info.st_mtime_ns)


def default_name(now=None):
    """``openemux-library-YYYY-MM-DD.zip``."""
    return f"openemux-library-{(now or datetime.now()).strftime('%Y-%m-%d')}.zip"


def free_name(folder, name):
    """``name`` in ``folder``, with a number when it is taken."""
    path = Path(folder) / name
    number = 2
    while os.path.lexists(path):
        path = Path(folder) / f"{Path(name).stem}-{number}.zip"
        number += 1
    return path


def existing_parent(path):
    """The nearest folder of ``path`` that exists: the one whose disk it is on."""
    path = Path(path)
    while not path.is_dir() and path != path.parent:
        path = path.parent
    return path


def check_space(folder, needed):
    """Raise :class:`BackupError` when ``needed`` bytes would not fit."""
    needed += SPACE_MARGIN
    free = shutil.disk_usage(existing_parent(folder)).free
    if free < needed:
        raise BackupError(REASON_NO_SPACE, needed=needed, free=free)


def is_in_library(folder, layout):
    """Whether ``folder`` is the ROM folder, below it, or somewhere a link in a
    console folder leads to: a backup there would be part of the next one."""
    folder = Path(os.path.realpath(folder))
    if any(_same_folder(parent, layout.roms_dir) for parent in (folder, *folder.parents)):
        return True
    return any(
        _same_folder(folder, entry.path / below)
        for entry in layout.entries
        for below in directory_stamps(entry.path)
    )


def _same_folder(one, other):
    try:
        return os.path.samefile(one, other)
    except OSError:
        return False


class Leftovers:
    """The unfinished files and folders of the run in progress.

    Noted before they are made and crossed off once they are gone or in
    place, so the next start can remove what a killed app left behind.
    """

    def __init__(self, config):
        self.note = config.store_path("library_restore") / "unfinished.json"

    def expect(self, paths):
        atomic_write_text(self.note, json.dumps([str(path) for path in paths]))

    def clear(self):
        self.note.unlink(missing_ok=True)

    def remove(self, keep=()):
        """Delete what is noted, but for the folders in ``keep``. Only names a
        run of ours gives are touched."""
        try:
            paths = json.loads(self.note.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError) as exc:
            logger.warning("library backup: leftovers unreadable: %s", exc)
            paths = []
        for path in paths if isinstance(paths, list) else []:
            if path not in keep:
                remove_unfinished(Path(str(path)))
        self.clear()


#: The hidden folder a restore copies into, on the disk the files go to.
STAGING_NAME = ".openemux-restore"


def remove_unfinished(path):
    """Delete a part file or a staging folder, and nothing else."""
    if path.name == STAGING_NAME:
        shutil.rmtree(path, ignore_errors=True)
    elif path.name.startswith(".openemux-library-") and path.name.endswith(PART_SUFFIX):
        path.unlink(missing_ok=True)


def write_backup(plan, folder, config, index, progress=None, cancelled=lambda: False, now=None):
    """Write ``plan`` and the library data into a new archive in ``folder``.

    ``index`` is what the scans found (``PlaylistManager.indexed_roms``).
    ``progress(done, total)`` is in bytes. A file that can no longer be read
    is left out and counted; anything else raises :class:`BackupError` or
    :class:`JobCancelled`, and no archive is left behind.

    Returns ``{"path", "games", "bytes", "unreadable": [paths]}``.
    """
    layout = library_layout.layout_for(plan.roms_dir)
    target = free_name(folder, default_name(now))
    if is_in_library(folder, layout):
        raise BackupError(REASON_IN_LIBRARY)
    part = target.with_name(f".{target.name}{PART_SUFFIX}")
    leftovers = Leftovers(config)
    try:
        stores = library_stores.read_stores(config)
        check_space(folder, plan.total_bytes + FILE_OVERHEAD * (len(plan.files) + len(index)))
        leftovers.expect([part])
        try:
            check_file_size(part, plan.total_bytes)
            with zipfile.ZipFile(part, "w", zipfile.ZIP_STORED) as archive:
                written, unreadable = _write_files(archive, plan, progress, cancelled)
                document = build_document(plan, written, stores, config, index, layout, cancelled)
                archive.writestr(DOCUMENT, json.dumps(document))
            _sync(part)
            StagedFile(target, part).commit(replace=False)
        except OSError as exc:
            logger.warning("library backup failed: %s", exc)
            raise error_from(exc, part) from exc
        finally:
            part.unlink(missing_ok=True)
            leftovers.clear()
    except OSError as exc:
        logger.warning("library backup failed: %s", exc)
        raise error_from(exc) from exc
    except library_stores.DAMAGED as exc:
        logger.warning("library backup failed: a store does not parse: %s", exc)
        raise BackupError(REASON_FAILED, str(exc)) from exc
    summary = {
        "path": str(target),
        "games": len(document["games"]),
        "bytes": target.stat().st_size,
        "unreadable": unreadable,
    }
    logger.info(
        "library backup written: path=%s games=%d files=%d bytes=%d unreadable=%d",
        target, summary["games"], len(written), summary["bytes"], len(unreadable),
    )
    return summary


def _sync(path):
    """Have the archive on the disk before it gets the name of a whole one."""
    with open(path, "rb+") as handle:
        os.fsync(handle.fileno())


def _write_files(archive, plan, progress, cancelled):
    """The plan's files into ``archive``: ``([(file, member, size)], [unreadable])``."""
    written, unreadable = [], []
    members = set()
    done = 0
    total = plan.total_bytes
    for file in plan.files:
        member = _member_name(file, members)
        try:
            source = open(file.source, "rb")
        except OSError as exc:
            logger.warning("library backup: file left out: path=%s error=%s", file.source, exc)
            unreadable.append(str(file.source))
            continue
        info = zipfile.ZipInfo(member, _zip_date(file.mtime_ns))
        info.external_attr = 0o644 << 16
        size = 0
        with source, archive.open(info, "w", force_zip64=True) as target:
            while True:
                if cancelled():
                    raise JobCancelled()
                try:
                    chunk = source.read(CHUNK)
                except OSError as exc:
                    # Half of it is in the archive by now, but the document
                    # will not name it, so no restore ever takes it.
                    logger.warning("library backup: file left out: path=%s error=%s", file.source, exc)
                    unreadable.append(str(file.source))
                    size = None
                    break
                if not chunk:
                    break
                target.write(chunk)
                size += len(chunk)
                done += len(chunk)
                if progress is not None:
                    progress(done, total)
        if size is not None:
            written.append((file, member, size))
    return written, unreadable


def _member_name(file, taken):
    """The file's name in the archive, one no other file has.

    A file name is bytes and may not be text at all (issue #214), which a zip
    cannot hold: those bytes and a backslash are written as ``%FF``. The real
    name is in the document.
    """
    name = "".join(
        f"%{ord(char) & 0xFF:02X}" if "\ud800" <= char <= "\udfff" or char == "\\" else char
        for char in f"{ROMS_PREFIX}/{file.folder}/{file.path}"
    )
    member, number = name, 2
    while member in taken:
        member = f"{name}~{number}"
        number += 1
    taken.add(member)
    return member


def _zip_date(mtime_ns):
    """A zip only knows the years 1980 to 2107; the exact time is in the document."""
    try:
        date = time.localtime(mtime_ns // 1_000_000_000)[:6]
    except (OverflowError, OSError, ValueError):
        return (1980, 1, 1, 0, 0, 0)
    return min(max(date, (1980, 1, 1, 0, 0, 0)), (2107, 12, 31, 23, 59, 58))


def build_document(plan, written, stores, config, index, layout, cancelled=lambda: False):
    """What the archive holds, as the JSON at its end.

    The games are the scanned ones and every other game a store knows: one on
    a drive that is not plugged in keeps its data, and is named without its
    file. A game with neither data nor a file in the archive is not named.
    """
    recorded = game_relink.FingerprintStore(rom_files.store_for(config.store_path("rom_files"))).snapshot()
    recorded.update(_waiting_fingerprints(config))
    on_disk = {str(file.source): file for file, _member, _size in written}
    with_data = set(library_stores.stored_games(stores))
    games, numbers = [], {}
    dropped = 0
    for path in [*index, *sorted(with_data)]:
        if cancelled():
            raise JobCancelled()
        if path in numbers or (path not in with_data and path not in on_disk):
            continue
        console = index[path][0] if path in index else None
        place = _place_of(path, layout, console) if is_file_name(path) else None
        if place is None:
            dropped += 1
            continue
        file = on_disk.get(path)
        contents = game_relink.fingerprint(path, previous=recorded.get(path)) if file else None
        contents = contents or recorded.get(path)
        folder, relative, console = place
        entry = {"folder": folder, "path": relative, "console": console}
        if path in index:
            # What its covers are called.
            entry["name"] = index[path][1]
        if contents is not None:
            entry.update(size=contents.size, quick=contents.quick)
        parts = _sheet_files(file) if file else []
        if parts:
            entry["parts"] = parts
        numbers[path] = f"g{len(games)}"
        games.append(entry)
    if dropped:
        logger.info("library backup: %d games of no known console left out", dropped)
    return {
        "format": FORMAT,
        "version": FORMAT_VERSION,
        "app_version": __version__,
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "folders": {
            name: {"console": console, "primary": primary}
            for name, (console, primary) in plan.folders.items()
        },
        "games": games,
        "files": [
            {
                "member": member, "folder": file.folder, "path": file.path, "kind": file.kind,
                "size": size, "mtime_ns": file.mtime_ns,
            }
            for file, member, size in written
        ],
        "stores": library_stores.remap_stores(stores, numbers.get),
    }


def _waiting_fingerprints(config):
    """The games an earlier restore still waits for go on as they came."""
    return {
        path: game_relink.Fingerprint(0, 0, entry["size"], entry["quick"], "")
        for path, entry in config.waiting_games.snapshot().items()
        if entry.get("size") and entry.get("quick")
    }


def _place_of(path, layout, console=None):
    """``(folder, path below it, console)`` of a game, or None.

    A path outside the ROM folder (the folder it was in before the player
    moved the library) is placed by the first of its folders named after a
    console.
    """
    relative = relative_to_base(path, layout.roms_dir)
    if relative is not None and len(relative.parts) > 1:
        folder = relative.parts[0]
        console = console or layout.console_of_name(folder) or library_layout.console_for_folder_name(folder)
        if console:
            return folder, Path(*relative.parts[1:]).as_posix(), console
        return None
    parts = Path(path).parts
    for position in range(len(parts) - 2, 0, -1):
        console = library_layout.console_for_folder_name(parts[position])
        if console:
            return parts[position], Path(*parts[position + 1:]).as_posix(), console
    return None


def _sheet_files(file, depth=game_relink.SHEET_DEPTH):
    """Every file a sheet needs, below the console folder: its discs, their tracks."""
    base = Path(file.source).parent
    folder = PurePosixPath(file.path).parent
    found = []

    def follow(sheet, left):
        if left <= 0 or not disc_sheets.is_sheet(sheet):
            return
        for name in disc_sheets.sheet_references(sheet) or ():
            if not disc_sheets.stays_in_folder(name):
                continue
            listed = sheet.parent / os.path.normpath(name)
            relative = (folder / listed.relative_to(base).as_posix()).as_posix()
            if relative not in found:
                found.append(relative)
                follow(listed, left - 1)

    follow(Path(file.source), depth)
    return found

