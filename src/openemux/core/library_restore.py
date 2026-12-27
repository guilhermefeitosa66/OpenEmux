"""The whole library in one file: the restore (issue 1461).

A restore has two halves, so that nothing is ever half restored:

1. **While the app runs** (:func:`stage_restore`): the archive is checked, its
   files are copied into a hidden folder on the disk they are going to, and
   ``pending.json``, written last, says what is to happen. Stopping, a full
   disk or a damaged archive here removes the hidden folder, and that is all.
2. **At the next start** (:func:`apply_pending`), before any store is open:
   the current library data is kept as ``undo.json``, the files are renamed
   into place and the data is written. An error puts everything back. A crash
   leaves ``pending.json``, and the start after it goes through the same steps
   again; each one can be repeated.

**What "replace" means.** The library data is replaced, and a game that is not
in the backup has none left. ROM and BIOS files are only ever added: a file
already here is never deleted or overwritten. A game of the backup whose place
another game's file has here is left out, with its data and pictures. A cover
or label of the backup takes the place of the one here, which is kept for the
undo. :func:`stage_undo` brings back the data and the covers, through the same
second half, and leaves the added games where they are.

**Share Nearby adds what each device played since the two last agreed**
(issue 1485). Play time from a backup may already hold what the other device
played, so the swap forgets the agreed time of every game whose play time it
changes, for an undo as well. The next share then takes the larger total.

**An archive is untrusted input**, whoever it came from. :func:`open_backup`
refuses one with a path that leaves its folder, a link, a compressed member or
sizes larger than the file itself, and a format this version does not know.

Widget-free, one test file.
"""

import errno
import json
import logging
import os
import shutil
import stat
import zipfile
import uuid
import zlib
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath

from openemux.core import atomic_write, library_layout, library_merge, library_stores, scraper
from openemux.core.atomic_write import atomic_write_text
from openemux.core.game_relink import fingerprint, quick_hash
from openemux.core.library_backup import (
    CHUNK,
    DOCUMENT,
    FORMAT,
    FORMAT_VERSION,
    KIND_BIOS,
    KIND_COVER,
    KIND_GAME,
    KIND_LABEL,
    REASON_DAMAGED,
    REASON_NEWER,
    REASON_NOT_A_BACKUP,
    REASON_UNSAFE,
    STAGING_NAME,
    BackupError,
    JobCancelled,
    Leftovers,
    check_file_size,
    check_space,
    error_from,
    existing_parent,
    file_kind,
    is_file_name,
)
from openemux.core.library_match import BY_PATH, DiskNames, WantedGame, match_games
from openemux.core.platform import IS_MACOS, IS_WINDOWS
from openemux.core.share import save_sync
from openemux.core.systems import SYSTEM_IDS

logger = logging.getLogger(__name__)

#: The largest document read into memory: far above any real library's.
MAX_DOCUMENT = 256 * 1024 * 1024

#: What reading a damaged archive can raise. ``RuntimeError`` is an encrypted
#: member, or JSON nested without end.
_ARCHIVE_ERRORS = (zipfile.BadZipFile, zlib.error, EOFError, ValueError, KeyError, RuntimeError)

_ART_FOLDERS = {KIND_COVER: scraper.COVER_ART, KIND_LABEL: scraper.LABEL_ART}

ACTION_RESTORE = "restore"
ACTION_UNDO = "undo"

#: The backup's library data takes the place of the data here (issue 1461).
MODE_REPLACE = "replace"
#: The backup's library data is added to the data here (issue 1479).
MODE_MERGE = "merge"
MODES = (MODE_REPLACE, MODE_MERGE)


# ----- reading an archive ----------------------------------------------------


@dataclass
class Backup:
    """An archive that passed every check."""

    path: Path
    created: str
    folders: dict
    games: dict
    files: list
    stores: dict


def open_backup(path):
    """Read and check the archive at ``path``; :class:`BackupError` if refused.

    Only its listing and its document are read here. The contents are checked
    against their checksums as they are copied.
    """
    with _as_backup_errors(), zipfile.ZipFile(path) as archive:
        members = {info.filename: info for info in archive.infolist()}
        document = _read_document(archive, members)
        return _checked(Path(path), document, members)


@contextmanager
def _as_backup_errors():
    """What a damaged archive or a failing disk raises, as a :class:`BackupError`."""
    try:
        yield
    except OSError as exc:
        logger.warning("library restore failed: %s", exc)
        raise error_from(exc) from exc
    except _ARCHIVE_ERRORS as exc:
        logger.warning("library backup refused: %s", exc)
        raise BackupError(REASON_DAMAGED, str(exc)) from exc


def _read_document(archive, members):
    info = members.get(DOCUMENT)
    if info is None:
        raise BackupError(REASON_NOT_A_BACKUP)
    if info.file_size > MAX_DOCUMENT:
        raise BackupError(REASON_UNSAFE, "the document is too large")
    document = json.loads(archive.read(info))
    if not isinstance(document, dict) or document.get("format") != FORMAT:
        raise BackupError(REASON_NOT_A_BACKUP)
    version = document.get("version")
    if type(version) is not int or version < 1:
        raise BackupError(REASON_DAMAGED, f"format version {version!r}")
    if version > FORMAT_VERSION:
        raise BackupError(REASON_NEWER)
    return document


def _checked(path, document, members):
    archive_size = path.stat().st_size
    # Nothing in a backup is compressed, so what it holds can never add up to
    # more than its own size: this is what stops a small file from filling
    # the disk.
    if sum(info.file_size for info in members.values()) > archive_size:
        raise BackupError(REASON_UNSAFE, "sizes larger than the archive")
    folders = {}
    for name, entry in _typed(document["folders"], dict).items():
        _check_path(name)
        if "/" in name or name.startswith(".") or library_layout.is_reserved_subfolder(name):
            raise BackupError(REASON_UNSAFE, f"folder {name!r}")
        folders[name] = (_typed(_typed(entry, dict)["console"], str), entry.get("primary") is True)
    games = {}
    for number, entry in enumerate(_typed(document["games"], list)):
        game = {
            "folder": _typed(_typed(entry, dict)["folder"], str),
            "path": _typed(entry["path"], str),
            "console": _typed(entry["console"], str),
            "size": _size(entry.get("size", 0)),
            "quick": _typed(entry.get("quick", ""), str),
            "name": _typed(entry.get("name", ""), str),
            "parts": [_typed(part, str) for part in _typed(entry.get("parts", []), list)],
        }
        _check_path(game["folder"])
        _check_path(game["path"])
        games[f"g{number}"] = game
    files = []
    for entry in _typed(document["files"], list):
        file = {
            "member": _typed(_typed(entry, dict)["member"], str),
            "folder": _typed(entry["folder"], str),
            "path": _typed(entry["path"], str),
            "size": _size(entry["size"]),
            "mtime_ns": _typed(entry.get("mtime_ns", 0), int),
        }
        _check_path(file["path"])
        if file["folder"] not in folders:
            raise BackupError(REASON_DAMAGED, f"unknown folder {file['folder']!r}")
        _check_member(members[file["member"]], file)
        files.append(file)
    if sum(file["size"] for file in files) > archive_size:
        # Several files made of the same member.
        raise BackupError(REASON_UNSAFE, "sizes larger than the archive")
    return Backup(
        path=path,
        created=str(document.get("created") or ""),
        folders=folders,
        games=games,
        files=files,
        stores=library_stores.clean_stores(document["stores"]),
    )


def _typed(value, kind):
    if not isinstance(value, kind) or isinstance(value, bool):
        raise ValueError(f"expected {kind.__name__}, found {type(value).__name__}")
    return value


def _size(value):
    if _typed(value, int) < 0:
        raise ValueError(f"negative size {value}")
    return value


def _check_path(path):
    """Refuse a path that is not a plain one below its folder, on any system."""
    parts = path.split("/")
    if (
        "\0" in path
        or not is_file_name(path)
        or any(part in ("", ".", "..") for part in parts)
        # On Windows a backslash separates folders and a colon names a drive
        # or a hidden stream; elsewhere both are only odd characters.
        or (IS_WINDOWS and ("\\" in path or ":" in path))
    ):
        raise BackupError(REASON_UNSAFE, f"path {path!r}")


def _check_member(info, file):
    mode = info.external_attr >> 16
    if stat.S_IFMT(mode) not in (0, stat.S_IFREG) or info.is_dir():
        raise BackupError(REASON_UNSAFE, f"{info.filename!r} is no plain file")
    if info.compress_type != zipfile.ZIP_STORED or info.compress_size != info.file_size:
        raise BackupError(REASON_UNSAFE, f"{info.filename!r} is compressed")
    if info.file_size != file["size"]:
        raise BackupError(REASON_DAMAGED, f"size of {info.filename!r}")


# ----- planning --------------------------------------------------------------


@dataclass
class RestoreFile:
    """One file to copy out of the archive."""

    member: str
    target: Path
    kind: str
    size: int
    mtime_ns: int
    #: The art it takes the place of.
    replaces: list = field(default_factory=list)
    #: The console of the folder it is in.
    console: str = ""


@dataclass
class RestorePlan:
    """What a restore would do, before anything is written."""

    files: list = field(default_factory=list)
    #: ``{game: path here}`` for the games that will be on this computer.
    found: dict = field(default_factory=dict)
    #: ``{game: the path it would have}`` for the ones that will not.
    waiting: dict = field(default_factory=dict)
    #: The games of ``found`` whose file is here already: the others are
    #: copied from the backup.
    matched: set = field(default_factory=set)
    #: The paths of the games not restored: another game's file is there.
    left_out: list = field(default_factory=list)
    #: The games whose data here is not replaced by any, but removed.
    cleared: list = field(default_factory=list)
    #: ROM and BIOS files kept because a different file has that name here.
    kept: list = field(default_factory=list)
    #: Files this version or this computer has no place for.
    skipped: list = field(default_factory=list)

    @property
    def total_bytes(self):
        return sum(file.size for file in self.files)

    def count(self, kind):
        return sum(1 for file in self.files if file.kind == kind)

    def for_mode(self, mode):
        """What this plan does in ``mode``. A merge takes no picture's place
        and takes no game's data away."""
        if mode == MODE_REPLACE:
            return self
        return replace(
            self, files=[file for file in self.files if not file.replaces], cleared=[], matched=set(self.matched)
        )


def plan_restore(backup, config, index, cancelled=lambda: False):
    """What restoring ``backup`` means on this computer.

    ``index`` is what the scans found (``PlaylistManager.indexed_roms``).
    Reads the ends of the files a game could be, and writes nothing.
    """
    with _as_backup_errors():
        plan = _plan(backup, config.get_roms_path(), index, cancelled)
        stays = {*plan.found.values(), *plan.waiting.values()}
        plan.cleared = sorted(library_stores.games_with_data(config, backup.stores) - stays)
        return plan


def _plan(backup, roms_dir, index, cancelled):
    places = _Places(backup, roms_dir)
    disk = DiskNames()
    in_archive = {(file["folder"], file["path"]) for file in backup.files}
    wanted = {
        number: WantedGame(
            target=places.game(game["folder"], game["console"], game["path"]),
            console=game["console"],
            size=game["size"],
            quick=game["quick"],
            by_name=(game["folder"], game["path"]) not in in_archive,
        )
        for number, game in backup.games.items()
        if game["console"] in SYSTEM_IDS
    }

    def read(*args):
        if cancelled():
            raise JobCancelled()
        return fingerprint(*args)

    matches = match_games(wanted, index, disk, read)
    plan = RestorePlan(found={number: path for number, (path, _how) in matches.items()}, matched=set(matches))
    elsewhere = _files_here_elsewhere(backup, matches)
    displaced = {number for number, game in wanted.items() if number not in matches and disk.find(game.target)}
    displaced_files, displaced_names = _only_of(backup, displaced)
    names_here = {
        (game["console"], game["name"]): index[matches[number][0]][1]
        for number, game in backup.games.items()
        if number in matches and matches[number][1] != BY_PATH
    }
    quick = {(game["folder"], game["path"]): game["quick"] for game in backup.games.values()}
    with zipfile.ZipFile(backup.path) as archive:
        checksums = {info.filename: info.CRC for info in archive.infolist()}
    #: ``{target: the file of the backup that goes there}``.
    coming = {}
    for file in backup.files:
        if cancelled():
            raise JobCancelled()
        key = (file["folder"], file["path"])
        console = backup.folders[file["folder"]][0]
        kind = file_kind(console, file["path"]) if console in SYSTEM_IDS else None
        if kind is None or not _can_be_named_here(file["path"]):
            plan.skipped.append(file["path"])
            continue
        if key in elsewhere:
            continue
        target = places.file(file["folder"], file["path"], kind)
        if kind in _ART_FOLDERS:
            if (console, target.stem) in displaced_names:
                continue
            # Art is found by its game's name: a game that has another name
            # here has its cover under that one.
            name = names_here.get((console, target.stem), target.stem)
            target = target.with_name(f"{name}{target.suffix}")
        there = disk.find(target)
        if there is None and key in displaced_files:
            continue
        if there is None and target not in coming:
            coming[target] = key
            plan.files.append(_restore_file(file, target, kind, console))
        elif target in coming or not _same_file(there, file, kind, quick.get(key), checksums[file["member"]]):
            if kind in (KIND_GAME, KIND_BIOS) or target in coming:
                plan.kept.append(str(target))
            else:
                coming[target] = key
                plan.files.append(_restore_file(file, there, kind, console))
    for file in plan.files:
        if file.kind in _ART_FOLDERS:
            file.replaces = _art_of_same_game(file.target)
    for number, game in wanted.items():
        if number in plan.found:
            continue
        source = coming.get(game.target)
        if source == (backup.games[number]["folder"], backup.games[number]["path"]):
            plan.found[number] = str(game.target)
        elif source is not None or number in displaced:
            plan.left_out.append(str(game.target))
        else:
            plan.waiting[number] = str(game.target)
    return plan


def _restore_file(file, target, kind, console):
    return RestoreFile(file["member"], target, kind, file["size"], file["mtime_ns"], console=console)


def _files_here_elsewhere(backup, matches):
    """The files of the games already here under another path or name.

    They are not copied again, except one another game of the backup needs.
    """
    here, needed = set(), set()
    for number, game in backup.games.items():
        found = matches.get(number)
        files = here if found is not None and found[1] != BY_PATH else needed
        files.update((game["folder"], path) for path in [game["path"], *game["parts"]])
    return here - needed


def _only_of(backup, numbers):
    """``(files, (console, name) of the pictures)`` no game but ``numbers`` has."""
    files, names = ({True: set(), False: set()} for _ in range(2))
    for number, game in backup.games.items():
        files[number in numbers].update((game["folder"], path) for path in [game["path"], *game["parts"]])
        names[number in numbers].add((game["console"], game["name"]))
    return files[True] - files[False], names[True] - names[False]


def _can_be_named_here(path):
    """Whether this system can make files with these names at all."""
    for name in PurePosixPath(path).parts:
        if len(name.encode("utf-8", "surrogateescape")) > 255:
            return False
        if IS_WINDOWS or IS_MACOS:
            try:
                name.encode("utf-8")
            except UnicodeEncodeError:
                return False
        if IS_WINDOWS and (
            name[-1] in " ." or any(char in '<>"|?*' or char < " " for char in name)
            or name.split(".")[0].strip().upper() in _WINDOWS_DEVICES
        ):
            return False
    return True


_WINDOWS_DEVICES = frozenset(
    ["CON", "PRN", "AUX", "NUL", *(f"{port}{digit}" for port in ("COM", "LPT") for digit in range(1, 10))]
)


def _same_file(path, file, kind, quick, checksum):
    """Whether the file here is the one in the archive.

    A game is compared by its size and fingerprint: reading gigabytes to say
    "already here" is not worth it, and the file here is kept either way.
    """
    try:
        size = path.stat().st_size
        if size != file["size"]:
            return False
        if kind == KIND_GAME:
            return not quick or path.suffix.lower() in _SHEETS or quick_hash(path, size) == quick
        return zlib.crc32(path.read_bytes()) == checksum
    except OSError:
        return False


#: A sheet's fingerprint is its first track's, not its own.
_SHEETS = (".cue", ".gdi", ".m3u")


def _art_of_same_game(target):
    """The pictures of one kind a game has here: the new one takes their place."""
    return [
        path
        for path in (target.with_name(f"{target.stem}.{ext}") for ext in scraper.SUPPORTED_COVER_EXTS)
        if path.exists()
    ]


class _Places:
    """Where the folders of the backup are on this computer.

    A console's main folder is its main folder here, whatever each is called.
    Another folder of the console goes into the folder of that name when it is
    the same console's here too, and otherwise becomes a subfolder of the main
    one, where the scan finds its games.
    """

    def __init__(self, backup, roms_dir):
        self._layout = library_layout.layout_for(roms_dir)
        self._roms_dir = roms_dir
        self._folders = backup.folders

    def _base(self, folder, console):
        """``(console folder here, subfolder for its games)``."""
        primary = self._layout.primary(console)
        entry = self._layout.entry(folder)
        if entry is not None and entry.console == console:
            return entry.path, ""
        if self._folders.get(folder, (None, True))[1]:
            return primary, ""
        return primary, folder

    def game(self, folder, console, path):
        base, subfolder = self._base(folder, console)
        return base / subfolder / path

    def file(self, folder, path, kind):
        console = self._folders[folder][0]
        if kind == KIND_GAME:
            return self.game(folder, console, path)
        base, _subfolder = self._base(folder, console)
        inside = PurePosixPath(path)
        if kind == KIND_BIOS:
            below = inside.parts[1 + [part.casefold() for part in inside.parts].index(KIND_BIOS):]
            return library_layout.bios_dir(self._roms_dir, console).joinpath(*below)
        return base / _ART_FOLDERS[kind] / inside.name


# ----- the first half: staging ----------------------------------------------


def _folder(config):
    return config.store_path("library_restore")


def _pending_file(config):
    return _folder(config) / "pending.json"


def _undo_file(config):
    return _folder(config) / "undo.json"


def has_pending(config):
    """Whether a restore or an undo waits for the next start."""
    return _pending_file(config).exists()


def can_undo(config):
    """Whether the last restore can be undone: it was made in this ROM folder."""
    undo = _read_json(_undo_file(config))
    return undo is not None and undo["roms_dir"] == str(config.get_roms_path())


def stage_restore(backup, plan, config, progress=None, cancelled=lambda: False, mode=MODE_REPLACE):
    """Copy the plan's files beside where they go, for the next start.

    ``mode`` is :data:`MODE_REPLACE` or :data:`MODE_MERGE`.
    ``progress(done, total)`` is in bytes. Raises :class:`BackupError` or
    :class:`JobCancelled`, and leaves nothing behind when it does.
    """
    plan = plan.for_mode(mode)
    discard_pending(config)
    folders = {}
    leftovers = Leftovers(config)
    with _as_backup_errors():
        try:
            for file in plan.files:
                folders.setdefault(_staging_for(file.target, config.get_roms_path()), []).append(file)
            _check_disks(folders)
            leftovers.expect(folders)
            for folder in folders:
                shutil.rmtree(folder, ignore_errors=True)
            entries = _copy_files(backup, folders, plan.total_bytes, progress, cancelled)
            if hasattr(os, "sync"):
                # Once for all of them: thousands of covers synced one by one
                # would take minutes on a hard disk.
                os.sync()
            _write_pending(config, backup, plan, folders, entries, mode)
        except BaseException:
            for folder in folders:
                shutil.rmtree(folder, ignore_errors=True)
            raise
        finally:
            leftovers.clear()
    logger.info(
        "library restore staged: mode=%s files=%d bytes=%d games=%d waiting=%d left_out=%d cleared=%d kept=%d skipped=%d",
        mode, len(plan.files), plan.total_bytes, len(plan.found), len(plan.waiting), len(plan.left_out),
        len(plan.cleared), len(plan.kept), len(plan.skipped),
    )


def _check_disks(folders):
    """Every disk has room for all that goes to it."""
    needed = {}
    for folder, files in folders.items():
        disk = folder.parent.stat().st_dev
        size = needed.get(disk, (0, None))[0] + sum(file.size for file in files)
        needed[disk] = (size, folder.parent)
    for size, folder in needed.values():
        check_space(folder, size)


def _staging_for(target, roms_dir):
    """A hidden folder on the disk ``target`` goes to, so the last step is a
    rename. The ROM folder itself where it can be: the scan never looks at a
    hidden folder there. Its files have numbers for names, which no scan
    takes for games wherever they are.
    """
    near = existing_parent(target)
    root = existing_parent(roms_dir)
    same_disk = near.stat().st_dev == root.stat().st_dev
    return (root if same_disk else near) / STAGING_NAME


def _copy_files(backup, folders, total, progress, cancelled):
    entries = []
    done = 0
    with zipfile.ZipFile(backup.path) as archive:
        for folder, files in folders.items():
            folder.mkdir(parents=True)
            largest = folder / "size"
            check_file_size(largest, max(file.size for file in files))
            largest.unlink()
            for file in files:
                staged = folder / str(len(entries))
                size = 0
                with archive.open(file.member) as source, open(staged, "xb") as copy:
                    # Reading to the end is what checks the checksum.
                    while chunk := source.read(CHUNK):
                        if cancelled():
                            raise JobCancelled()
                        copy.write(chunk)
                        size += len(chunk)
                        done += len(chunk)
                        if progress is not None:
                            progress(done, total)
                if size != file.size:
                    raise EOFError(f"{file.member} ends early")
                entries.append(_pending_entry(staged, file.target, file.size, file.mtime_ns, file.replaces))
    if cancelled():
        raise JobCancelled()
    return entries


def _pending_entry(staged, target, size, mtime_ns, replaces):
    return {
        "staged": str(staged), "target": str(target), "size": size, "mtime_ns": mtime_ns,
        "replaces": [str(path) for path in replaces],
    }


def _write_pending(config, backup, plan, folders, entries, mode):
    paths = {**plan.found, **plan.waiting}
    contents = {
        path: {key: backup.games[number][key] for key in ("console", "size", "quick")}
        for number, path in paths.items()
    }
    waiting = {path: contents[path] for path in plan.waiting.values()}
    for entry in entries:
        # What to wait for if another file is there by the next start.
        entry["game"] = contents.get(entry["target"])
    pending = {
        "id": uuid.uuid4().hex,
        "action": ACTION_RESTORE,
        "mode": mode,
        "roms_dir": str(config.get_roms_path()),
        "files": entries,
        "staging": [str(folder) for folder in folders],
        "stores": library_stores.remap_stores(backup.stores, paths.get),
        "waiting": waiting,
        "summary": {
            "mode": mode, "games": len(plan.found), "waiting": len(waiting),
            "kept": len(plan.kept), "skipped": len(plan.skipped),
        },
    }
    atomic_write_text(_pending_file(config), json.dumps(pending))


def discard_pending(config):
    """Forget what waits for the next start, and the files copied for it."""
    pending = _read_json(_pending_file(config))
    _pending_file(config).unlink(missing_ok=True)
    if pending is not None and pending["action"] == ACTION_RESTORE:
        for folder in pending["staging"]:
            shutil.rmtree(folder, ignore_errors=True)


def stage_undo(config):
    """Have the next start bring back what the last restore replaced."""
    if not can_undo(config):
        return False
    undo = _read_json(_undo_file(config))
    discard_pending(config)
    files = []
    for art in undo["art"]:
        copy, target = Path(art["copy"]), Path(art["path"])
        if copy.is_file():
            info = copy.stat()
            files.append(_pending_entry(copy, target, info.st_size, info.st_mtime_ns, _art_of_same_game(target)))
    pending = {
        "id": uuid.uuid4().hex, "action": ACTION_UNDO, "roms_dir": undo["roms_dir"], "files": files,
        "staging": [], "stores": undo["stores"], "waiting": undo["waiting"], "summary": {},
    }
    with _as_backup_errors():
        atomic_write_text(_pending_file(config), json.dumps(pending))
    return True


def _read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        logger.warning("library restore: unreadable: path=%s error=%s", path, exc)
        return None


# ----- the second half: at the next start --------------------------------------


def apply_pending(config):
    """Finish a staged restore or undo. Runs before any store is opened.

    Returns None with nothing to do, else ``{"action", "error", **summary}``
    where ``error`` is None when it worked and the reason when everything was
    put back.
    """
    pending = _read_json(_pending_file(config))
    Leftovers(config).remove(keep=pending["staging"] if pending else ())
    if pending is None:
        return None
    run = _Swap(config, pending)
    result = {"action": pending["action"], "error": None, **pending["summary"]}
    try:
        run.forward()
    except Exception as exc:
        logger.exception("library restore could not be finished")
        result["error"] = str(exc)
        try:
            run.back()
        except Exception:
            # pending.json is still there: the next start goes forward again,
            # from copies that are all complete.
            logger.exception("library restore could not be put back yet")
    library_layout.forget(config.get_roms_path())
    logger.info("library restore applied: %s", result)
    return result


class _Swap:
    """The steps of one swap, each of which can be repeated after a crash."""

    def __init__(self, config, pending):
        self.config = config
        self.pending = pending
        self.before_file = _folder(config) / "before.json"
        self.undo = _undo_file(config)
        # Two folders in turn: the last restore's covers stay until this one
        # is done.
        used = (_read_json(self.undo) or {}).get("art_folder")
        self.art_folder = _folder(config) / ("art-2" if used == "art-1" else "art-1")

    def _before(self):
        """The automatic backup this very swap made, if it got that far."""
        before = _read_json(self.before_file)
        return before if before is not None and before["id"] == self.pending["id"] else None

    def forward(self):
        if (_read_json(self.undo) or {}).get("id") == self.pending["id"]:
            # All done but the tidying up when the app was killed.
            discard_pending(self.config)
            return
        before = self._before()
        if before is None:
            self._check_staged()
            before = self._keep_current()
        self._move_art_away(before)
        for entry in self.pending["files"]:
            self._move_in(entry)
        stores, waiting = self.pending["stores"], self.pending["waiting"]
        if self.pending.get("mode") == MODE_MERGE:
            # From the data as it was before this swap began, which a crash
            # halfway through does not change: the retry merges the same.
            stores = library_merge.merge_stores(before["stores"], stores)
            waiting = {**waiting, **before["waiting"]}
        not_moved_in = {
            entry["target"]: entry["game"]
            for entry in self.pending["files"] if entry.get("game") and Path(entry["staged"]).exists()
        }
        waiting = {**waiting, **not_moved_in}
        # Before the data: an error in between then leaves no restored time
        # beside an agreed value that would count it again.
        self._forget_agreed_play_time(before["stores"], stores, waiting)
        library_stores.write_stores(self.config, stores)
        # The next scan looks whether the file there is the game after all.
        self.config.waiting_games.replace(waiting)
        self._finish()

    def _forget_agreed_play_time(self, before, stores, waiting):
        """Forget the play time agreed with other devices for the games whose
        play time ``stores`` changes.

        The sync record names a game by its ROM's contents. When one of the
        changed games has no file here to read, every agreed play time is
        forgotten: the record cannot tell which one is that game's.
        """
        sync = save_sync.SyncStore(self.config.store_path("share") / save_sync.FILE_NAME)
        agreed = sync.play_time_roms()
        if not agreed:
            return
        seconds, after = _play_seconds(before), _play_seconds(stores)
        # A game whose time the swap clears changes too.
        changed = {game for game in seconds.keys() | after.keys() if after.get(game, 0) != seconds.get(game, 0)}
        roms = None
        if changed.isdisjoint(waiting):
            try:
                roms = _agreed_roms_of(changed, agreed)
            except OSError as exc:
                logger.info("library restore: a game with a new play time cannot be read: %s", exc)
        if roms is None:
            logger.info("library restore: every agreed play time is forgotten")
            roms = agreed
        sync.forget_play_time(roms)

    def _check_staged(self):
        if self.pending["roms_dir"] != str(self.config.get_roms_path()):
            raise OSError(errno.ENOENT, "the ROM folder was changed", self.pending["roms_dir"])
        for entry in self.pending["files"]:
            if Path(entry["staged"]).stat().st_size != entry["size"]:
                raise OSError(errno.EIO, "a copied file is incomplete", entry["staged"])

    def _keep_current(self):
        """The automatic backup: the data as it is, and where its art goes."""
        shutil.rmtree(self.art_folder, ignore_errors=True)
        replaced = {path: None for entry in self.pending["files"] for path in entry["replaces"]}
        before = {
            "id": self.pending["id"],
            "roms_dir": self.pending["roms_dir"],
            "art_folder": self.art_folder.name,
            "art": [
                {"path": path, "copy": str(self.art_folder / f"{number}{Path(path).suffix}")}
                for number, path in enumerate(replaced)
                if Path(path).is_file()
            ],
            "stores": library_stores.read_stores(self.config, set_aside=True),
            "waiting": self.config.waiting_games.snapshot(),
        }
        atomic_write_text(self.before_file, json.dumps(before))
        return before

    def _move_art_away(self, before):
        for art in before["art"]:
            if not Path(art["copy"]).exists():
                _move(Path(art["path"]), Path(art["copy"]))

    def _move_in(self, entry):
        staged, target = Path(entry["staged"]), Path(entry["target"])
        if not staged.exists():
            # Moved in before the crash this run is finishing after.
            return
        try:
            _move(staged, target)
        except FileExistsError:
            # Added since the backup was read: the player's file stays, and
            # the staged one, still there, says this one is not ours.
            logger.info("library restore: a file is there by now: %s", target)
            return
        try:
            os.utime(target, ns=(entry["mtime_ns"], entry["mtime_ns"]))
        except (OSError, OverflowError) as exc:
            logger.debug("library restore: time not set: path=%s error=%s", target, exc)

    def _finish(self):
        if self.pending["action"] == ACTION_UNDO:
            # Nothing to go back to: the player asked for the state before.
            self.undo.unlink(missing_ok=True)
            _pending_file(self.config).unlink()
            self.before_file.unlink(missing_ok=True)
            for name in ("art-1", "art-2"):
                shutil.rmtree(_folder(self.config) / name, ignore_errors=True)
            return
        previous = (_read_json(self.undo) or {}).get("art_folder")
        os.replace(self.before_file, self.undo)
        _pending_file(self.config).unlink()
        if previous and previous != self.art_folder.name:
            shutil.rmtree(_folder(self.config) / previous, ignore_errors=True)
        for folder in self.pending["staging"]:
            shutil.rmtree(folder, ignore_errors=True)

    def back(self):
        """Put everything back, and forget the restore.

        If that fails too, ``pending.json`` stays and the next start goes
        forward again.
        """
        before = self._before()
        if before is not None:
            for entry in self.pending["files"]:
                staged, target = Path(entry["staged"]), Path(entry["target"])
                if not staged.exists() and target.exists():
                    _move(target, staged)
            for art in before["art"]:
                if Path(art["copy"]).exists():
                    _move(Path(art["copy"]), Path(art["path"]))
            library_stores.write_stores(self.config, before["stores"])
            self.config.waiting_games.replace(before["waiting"])
            self.before_file.unlink()
            shutil.rmtree(self.art_folder, ignore_errors=True)
        discard_pending(self.config)


#: The most bytes of ROMs a swap hashes to tell which agreed play times to
#: forget. It runs at start-up, before the window shows: past this, every
#: agreed play time is forgotten instead (issue 1485).
FORGET_HASH_BUDGET = 512 * 1024 * 1024


def _agreed_roms_of(games, agreed):
    """The ROMs (:func:`save_sync.rom_identity`) in ``agreed`` that may be ``games``.

    ``None`` when telling them would read more than :data:`FORGET_HASH_BUDGET`.
    A ROM too large to hash is known by its name and size, and the name may
    be the sender's (a game received and kept under another name): every
    agreed one of that size counts. ``OSError`` when a game cannot be read.
    """
    sizes = {game: os.stat(game).st_size for game in games}
    small = [game for game, size in sizes.items() if size <= save_sync.IDENTITY_HASH_LIMIT]
    if sum(sizes[game] for game in small) > FORGET_HASH_BUDGET:
        return None
    roms = {save_sync.rom_identity(game, sizes[game]) for game in small}
    large = {str(size) for size in sizes.values() if size > save_sync.IDENTITY_HASH_LIMIT}
    roms |= {rom for rom in agreed if rom.startswith("name:") and rom.rpartition(":")[2] in large}
    return roms


def _play_seconds(stores):
    """``{game: its play time}`` of the games in ``stores`` that have any."""
    return {
        game: entry["play_seconds"]
        for game, entry in stores.get("play_history", {}).items()
        if isinstance(entry, dict) and entry.get("play_seconds")
    }


def _move(source, target):
    """Rename ``source`` to a name nothing has yet, across disks if it must.

    Raises :class:`FileExistsError` when the name is taken, with ``source``
    where it was.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    if os.path.lexists(target):
        raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(target))
    try:
        os.rename(source, target)
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
        with open(source, "rb") as stream:
            staged = atomic_write.stage_stream(target, stream)
        staged.commit(replace=False)
        shutil.copystat(source, target)
        source.unlink()
