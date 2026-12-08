"""Renaming, merging and removing console folders (issue 1147).

What Settings -> Console folders does to the disk. The UI only calls these;
the stores keyed by ROM path follow through the ``(old, new)`` pairs a move
returns.

**Rename / merge.** :func:`plan_folder_move` walks the source folder and says
what will move and, when the target exists (a merge), which files clash: a
file with the same name, size and SHA-256 on both sides is a duplicate and
the source copy is dropped; one with different content is a *conflict* and
stays in the source folder, never overwritten. :func:`apply_folder_move`
writes a journal first (``~/.openemux/folder-ops/<id>.json``), then moves:
one ``os.rename`` for a plain rename on one filesystem, a hop through a
temporary name for a case-only rename (case-insensitive filesystems), and
file by file for a merge or across filesystems. Symlinks move as links.

A journal left ``running`` (the app died mid-way) is finished forward at the
next start by :func:`finish_folder_move`: every step is idempotent. A done
one can be undone (:func:`undo_folder_move`) from the toast or, for 30 days,
with ``openemux --undo-folder-op <id>``.

**Remove empty folders.** :func:`plan_empty_folders` sorts the console
folders that hold no game and no BIOS into "remove" and "keep, because": art
for games that are not there, or anything OpenEmux did not put there.
:func:`remove_empty_folder` checks again right before it acts and falls back
to ``rmdir``, which cannot remove a folder that is not empty.
"""

import errno
import hashlib
import json
import logging
import os
import shutil
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from openemux.core import library_layout
from openemux.core.archives import ARCHIVE_EXTENSIONS
from openemux.core.artwork_sources import SOURCES_FILE
from openemux.core.atomic_write import atomic_write_text
from openemux.core.disc_sheets import folder_listed_files
from openemux.core.save_backup import is_battery_save
from openemux.core.scraper import is_image_file
from openemux.core.systems import get_supported_extensions, get_track_extensions

logger = logging.getLogger(__name__)

#: How long a finished journal is kept for ``--undo-folder-op``.
JOURNAL_MAX_AGE_SECONDS = 30 * 24 * 3600

STATE_RUNNING = "running"
STATE_DONE = "done"
STATE_UNDONE = "undone"

#: Why a name cannot be used, as an i18n key suffix.
INVALID_EMPTY = "empty"
INVALID_SEPARATOR = "separator"
INVALID_DOTS = "dots"
INVALID_RESERVED = "reserved"
INVALID_OTHER_CONSOLE = "other_console"
INVALID_SAME = "same"

#: Why an empty-looking folder is kept.
KEEP_ARTWORK = "artwork"
KEEP_OTHER = "other"

_TEMP_SUFFIX = ".openemux-rename"


class FolderOpError(Exception):
    """A rename or merge that could not start (the folder vanished, a name is taken)."""


# -- Names --------------------------------------------------------------------


def validate_folder_name(layout, console, src_name, new_name):
    """``(error, merge)`` for renaming folder ``src_name`` to ``new_name``.

    ``error`` is ``None`` or one of the ``INVALID_*`` values; ``merge`` says
    whether ``new_name`` is another folder of the same console already, so
    the two will be merged.
    """
    name = (new_name or "").strip()
    if not name:
        return INVALID_EMPTY, False
    if "/" in name or "\\" in name or "\0" in name:
        return INVALID_SEPARATOR, False
    if name.startswith("."):
        return INVALID_DOTS, False
    if library_layout.is_reserved_subfolder(name):
        return INVALID_RESERVED, False
    if name == src_name:
        return INVALID_SAME, False
    others = [other for other in layout.all_names() if other != src_name]
    if name.casefold() == src_name.casefold() and name not in others:
        return None, False  # a case-only rename
    named = library_layout.console_for_folder_name(name)
    if named is not None and named != console:
        return INVALID_OTHER_CONSOLE, False
    existing = name if name in others else next(
        (other for other in others if other.casefold() == name.casefold()), None
    )
    if existing is None:
        return None, False
    if layout.console_of_name(existing) == console:
        return None, True
    return INVALID_OTHER_CONSOLE, False


# -- Planning -----------------------------------------------------------------


@dataclass
class FolderPlan:
    """What a rename or merge of one console folder will do."""

    console: str
    src: Path
    dst: Path
    merge: bool = False
    case_only: bool = False
    was_primary: bool = False
    moves: list = field(default_factory=list)
    duplicates: list = field(default_factory=list)
    conflicts: list = field(default_factory=list)
    counts: dict = field(default_factory=dict)


def _relative_files(folder):
    """Every file below ``folder``, relative, symlinks (to dirs too) as files."""
    files = []
    for dirpath, dirnames, filenames in os.walk(folder):
        base = Path(dirpath)
        kept = []
        for name in dirnames:
            if (base / name).is_symlink():
                filenames.append(name)
            else:
                kept.append(name)
        dirnames[:] = kept
        for name in filenames:
            files.append((base / name).relative_to(folder))
    return sorted(files)


def _kind_of(relative, path, console, rom_suffixes, listed_by_dir=None):
    first = relative.parts[0].casefold() if len(relative.parts) > 1 else None
    if first in library_layout.RESERVED_SUBFOLDERS:
        return first
    suffix = relative.suffix.lower()
    if suffix in rom_suffixes or suffix in ARCHIVE_EXTENSIONS:
        return "games"
    listed_by_dir = {} if listed_by_dir is None else listed_by_dir
    if path.parent not in listed_by_dir:
        listed_by_dir[path.parent] = folder_listed_files(path.parent)
    if is_battery_save(path, console, listed_by_dir[path.parent]):
        return "saves"
    if suffix in get_track_extensions(console):
        # A disc track a sheet beside it names (a .gdi's .bin and .raw).
        return "games"
    return "other"


def _same_content(left, right):
    try:
        if left.is_symlink() or right.is_symlink():
            return left.is_symlink() and right.is_symlink() and os.readlink(left) == os.readlink(right)
        if left.stat().st_size != right.stat().st_size:
            return False
        return _sha256(left) == _sha256(right)
    except OSError:
        return False


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def plan_folder_move(roms_dir, console, src_name, dst_name):
    """The dry run of renaming ``src_name`` to ``dst_name`` (a merge if it exists)."""
    roms_dir = Path(roms_dir)
    src = roms_dir / src_name
    if not src.is_dir():
        raise FolderOpError(f"{src} is not a folder")
    dst = roms_dir / dst_name.strip()
    # On a case-sensitive disk "snes" and "SNES" can both exist: that is a merge.
    case_only = (
        dst.name != src.name
        and dst.name.casefold() == src.name.casefold()
        and not (os.path.lexists(dst) and dst.name in _listing(dst.parent))
    )
    merge = not case_only and os.path.lexists(dst)
    entries = library_layout.layout_for(roms_dir).entries_for(console)
    was_primary = bool(entries) and entries[0].name == src.name
    plan = FolderPlan(
        console=console, src=src, dst=dst, merge=merge, case_only=case_only, was_primary=was_primary
    )
    counts = {"games": 0, "covers": 0, "labels": 0, "bios": 0, "saves": 0, "other": 0}
    rom_suffixes = {ext.lower() for ext in get_supported_extensions(console)}
    listed_by_dir = {}
    for relative in _relative_files(src):
        path = src / relative
        target = dst / relative
        if merge and os.path.lexists(target):
            if _same_content(path, target):
                plan.duplicates.append(str(relative))
            else:
                plan.conflicts.append(str(relative))
                continue
        else:
            plan.moves.append(str(relative))
        counts[_kind_of(relative, path, console, rom_suffixes, listed_by_dir)] += 1
    plan.counts = counts
    return plan


# -- Journal ------------------------------------------------------------------


def _journal_path(journal_dir, op_id):
    return Path(journal_dir) / f"{op_id}.json"


def _write_journal(journal_dir, journal):
    atomic_write_text(_journal_path(journal_dir, journal["id"]), json.dumps(journal, indent=2))


def read_journal(journal_dir, op_id):
    """One journal by id, or ``None`` when there is none (or it is unreadable)."""
    try:
        data = json.loads(_journal_path(journal_dir, op_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("id") == op_id else None


def list_journals(journal_dir):
    """Every readable journal, oldest first."""
    journals = []
    try:
        names = sorted(Path(journal_dir).glob("*.json"))
    except OSError:  # pragma: no cover - glob on a missing dir yields nothing
        return []
    for path in names:
        journal = read_journal(journal_dir, path.stem)
        if journal is not None:
            journals.append(journal)
    return journals


def pending_journals(journal_dir):
    """The operations a crash left unfinished, to finish forward."""
    return [journal for journal in list_journals(journal_dir) if journal.get("state") == STATE_RUNNING]


def prune_journals(journal_dir, now=None, max_age=JOURNAL_MAX_AGE_SECONDS):
    """Drop finished journals older than ``max_age``; returns how many."""
    now = time.time() if now is None else now
    removed = 0
    for journal in list_journals(journal_dir):
        if journal.get("state") == STATE_RUNNING:
            continue
        try:
            created = float(journal.get("created", now))
        except (TypeError, ValueError):
            created = 0.0  # damaged: old enough to go
        if now - created <= max_age:
            continue
        try:
            _journal_path(journal_dir, journal["id"]).unlink()
            removed += 1
        except OSError:
            continue
    return removed


# -- Moving -------------------------------------------------------------------


@dataclass
class MoveResult:
    """What a rename, merge or undo did: the journal and the paths that moved."""

    journal: dict
    pairs: list = field(default_factory=list)
    left: list = field(default_factory=list)


def _move_file(source, target):
    """Move one file (or link) to a free ``target``; ``False`` if it is taken."""
    if os.path.lexists(target):
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.rename(source, target)
        return True
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
    # Another filesystem (a symlinked console folder): copy, check, remove.
    if source.is_symlink():
        os.symlink(os.readlink(source), target)
    else:
        shutil.copy2(source, target)
        if target.stat().st_size != source.stat().st_size:
            target.unlink()
            raise OSError(errno.EIO, "copy came out short", str(target))
    source.unlink()
    return True


def _prune_empty_dirs(folder):
    """Remove the directories left empty under (and including) ``folder``."""
    if not folder.is_dir() or folder.is_symlink():
        return
    for dirpath, _dirnames, _filenames in sorted(os.walk(folder), key=lambda item: -len(item[0])):
        try:
            os.rmdir(dirpath)
        except OSError:
            continue


def _prune_parents(path, stop):
    """Remove the directories above ``path`` left empty, up to ``stop`` (kept)."""
    parent = path.parent
    while parent != stop and stop in parent.parents:
        try:
            parent.rmdir()
        except OSError:
            return
        parent = parent.parent


def _listing(folder):
    try:
        return set(os.listdir(folder))
    except OSError:
        return set()


def _rename_whole(src, dst, case_only):
    if case_only:
        temporary = src.with_name(src.name + _TEMP_SUFFIX)
        os.rename(src, temporary)
        os.rename(temporary, dst)
    else:
        os.rename(src, dst)


def _run(journal):
    """Carry out a journal's moves, skipping what is already done."""
    src, dst = Path(journal["src"]), Path(journal["dst"])
    moves, duplicates = journal["moves"], journal["duplicates"]
    if not journal["merge"]:
        # One entry of the ROM root renamed: the folder itself, whatever it
        # holds or links to, stays where it is on disk.
        temporary = src.with_name(src.name + _TEMP_SUFFIX)
        if journal["case_only"] and temporary.is_dir():
            os.rename(temporary, dst)  # the crash fell between the two hops
        elif src.is_dir() and (journal["case_only"] or not os.path.lexists(dst)):
            _rename_whole(src, dst, journal["case_only"])
        elif src.is_dir():
            # A folder of that name appeared after the plan: never rename
            # onto it, and never report a move that did not happen.
            raise FolderOpError(f"{dst.name} exists already")
        return
    for relative in moves:
        source = src / relative
        if os.path.lexists(source):
            _move_file(source, dst / relative)
    for relative in duplicates:
        source = src / relative
        if os.path.lexists(source):
            source.unlink()
    _prune_empty_dirs(src)


def _pairs(journal, reverse=False):
    src, dst = Path(journal["src"]), Path(journal["dst"])
    # Not the duplicates: the copy in the target keeps its own history,
    # favorites and settings, before and after an undo.
    pairs = [(str(src / relative), str(dst / relative)) for relative in journal["moves"]]
    if reverse:
        pairs = [(new, old) for old, new in pairs]
    return pairs


def apply_folder_move(plan, journal_dir):
    """Rename or merge as ``plan`` says, journalled. Returns a :class:`MoveResult`."""
    if not plan.merge and not plan.case_only and os.path.lexists(plan.dst):
        raise FolderOpError(f"{plan.dst.name} exists already")
    journal = {
        "id": time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6],
        "created": time.time(),
        "state": STATE_RUNNING,
        "console": plan.console,
        "src": str(plan.src),
        "dst": str(plan.dst),
        "merge": plan.merge,
        "case_only": plan.case_only,
        "was_primary": plan.was_primary,
        "moves": list(plan.moves),
        "duplicates": list(plan.duplicates),
        "conflicts": list(plan.conflicts),
    }
    _write_journal(journal_dir, journal)
    logger.info(
        "folder op started: id=%s console=%s src=%s dst=%s merge=%s moves=%d conflicts=%d",
        journal["id"], plan.console, plan.src.name, plan.dst.name, plan.merge,
        len(plan.moves), len(plan.conflicts),
    )
    _run(journal)
    journal["state"] = STATE_DONE
    _write_journal(journal_dir, journal)
    library_layout.forget(plan.src.parent)
    return MoveResult(journal, _pairs(journal), list(plan.conflicts))


def finish_folder_move(journal_dir, journal):
    """Finish forward a journal a crash left running."""
    logger.info("folder op finishing after a crash: id=%s", journal["id"])
    _run(journal)
    journal["state"] = STATE_DONE
    _write_journal(journal_dir, journal)
    library_layout.forget(Path(journal["src"]).parent)
    return MoveResult(journal, _pairs(journal), list(journal.get("conflicts", [])))


def follow_done(config_manager, journal):
    """The folder settings after a rename or merge finished."""
    left = bool(journal.get("conflicts")) and Path(journal["src"]).is_dir()
    config_manager.follow_console_folder_move(
        journal["console"], Path(journal["src"]).name, Path(journal["dst"]).name,
        bool(journal.get("was_primary")), old_remains=left,
    )


def follow_undo(config_manager, journal):
    """The folder settings after a rename or merge was undone."""
    config_manager.follow_console_folder_move(
        journal["console"], Path(journal["dst"]).name, Path(journal["src"]).name,
        bool(journal.get("was_primary")), old_remains=bool(journal["merge"]),
    )


def undo_folder_move(journal_dir, journal):
    """Put everything a done rename or merge moved back where it was."""
    if journal.get("state") != STATE_DONE:
        raise FolderOpError(f"operation {journal.get('id')} is not done, nothing to undo")
    src, dst = Path(journal["src"]), Path(journal["dst"])
    if not journal["merge"] and (journal["case_only"] or not os.path.lexists(src)) and dst.is_dir():
        _rename_whole(dst, src, journal["case_only"])
    else:
        for relative in journal["moves"]:
            if os.path.lexists(dst / relative):
                _move_file(dst / relative, src / relative)
                _prune_parents(dst / relative, dst)
        for relative in journal["duplicates"]:
            # Its twin stays in the target: the dropped copy comes back.
            target = src / relative
            if not os.path.lexists(target) and os.path.lexists(dst / relative):
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(dst / relative, target, follow_symlinks=False)
        if not journal["merge"]:
            _prune_empty_dirs(dst)
    journal["state"] = STATE_UNDONE
    _write_journal(journal_dir, journal)
    library_layout.forget(src.parent)
    logger.info("folder op undone: id=%s", journal["id"])
    return MoveResult(journal, _pairs(journal, reverse=True), [])


# -- Remove empty folders -----------------------------------------------------


@dataclass
class EmptyFolders:
    """Which console folders "Remove empty folders" would remove, and which it keeps."""

    remove: list = field(default_factory=list)
    keep: list = field(default_factory=list)  # [(ConsoleFolder, reason, images)]


def folder_status(path, console):
    """``None`` for a folder with games or BIOS; else ``(reason or None, images)``.

    ``reason`` is ``None`` for a folder that can go, :data:`KEEP_ARTWORK`
    when its ``covers/`` or ``labels/`` hold images of games that are not
    there, :data:`KEEP_OTHER` when it holds anything else OpenEmux did not
    put there: a file of another kind, a hidden file, a subfolder, a link.
    """
    path = Path(path)
    if path.is_symlink():
        return KEEP_OTHER, 0
    rom_suffixes = {ext.lower() for ext in get_supported_extensions(console)}
    images = 0
    other = False
    for relative in _relative_files(path):
        file = path / relative
        first = relative.parts[0].casefold() if len(relative.parts) > 1 else None
        if first == "bios":
            return None
        if first in ("covers", "labels"):
            if relative.name == SOURCES_FILE and len(relative.parts) == 2:
                continue
            if len(relative.parts) == 2 and not file.is_symlink() and is_image_file(file):
                images += 1
            else:
                other = True
            continue
        suffix = relative.suffix.lower()
        if suffix in rom_suffixes or suffix in ARCHIVE_EXTENSIONS:
            return None
        other = True
    for dirpath, dirnames, _filenames in os.walk(path):
        if Path(dirpath) == path:
            if any(name.casefold() not in library_layout.RESERVED_SUBFOLDERS for name in dirnames):
                other = True
        elif dirnames:
            other = True
    if other:
        return KEEP_OTHER, images
    if images:
        return KEEP_ARTWORK, images
    return None, 0


def plan_empty_folders(layout):
    """Sort the layout's console folders for "Remove empty folders"."""
    result = EmptyFolders()
    for entry in layout.entries:
        status = folder_status(entry.path, entry.console)
        if status is None:
            continue
        reason, images = status
        if reason is None:
            result.remove.append(entry)
        else:
            result.keep.append((entry, reason, images))
    return result


def remove_empty_folder(entry, trash=None):
    """Remove one folder :func:`plan_empty_folders` listed; whether it went.

    Checked again first: a file added since the dialog opened keeps it.
    ``trash(path)`` sends it to the trash and returns whether it could; when
    it cannot, OpenEmux's own bookkeeping files go and the directories are
    ``rmdir``-ed, which fails on anything that is not empty.
    """
    path = Path(entry.path)
    status = folder_status(path, entry.console)
    if status is None or status[0] is not None:
        return False
    if trash is not None and trash(path):
        library_layout.forget(path.parent)
        return True
    for kind in ("covers", "labels"):
        for sub in path.iterdir():
            if sub.name.casefold() == kind and (sub / SOURCES_FILE).is_file():
                (sub / SOURCES_FILE).unlink()
    _prune_empty_dirs(path)
    library_layout.forget(path.parent)
    return not path.exists()


# -- Command line -------------------------------------------------------------


def undo_from_command_line(op_id, config_manager=None, out=None):
    """``openemux --undo-folder-op <id>``, with the app closed; an exit status.

    For support: a rename or merge done up to 30 days ago is put back, the
    stores keyed by ROM path rewritten on disk and the folder settings
    restored. The app rescans on its next start.
    """
    import sys

    from openemux.core.portable_import import rewrite_rom_paths

    out = out or sys.stdout
    if config_manager is None:
        from openemux.core.config import ConfigManager

        config_manager = ConfigManager()
    journal_dir = config_manager.store_path("folder_ops")
    journal = read_journal(journal_dir, op_id)
    if journal is None:
        print(f"No folder operation {op_id!r} in {journal_dir}.", file=out)
        return 1
    try:
        result = undo_folder_move(journal_dir, journal)
    except (FolderOpError, OSError) as exc:
        print(f"Could not undo {op_id}: {exc}", file=out)
        return 1
    rewrite_rom_paths(config_manager.config_dir, result.pairs)
    src, dst = Path(journal["src"]).name, Path(journal["dst"]).name
    follow_undo(config_manager, journal)
    print(f"Undone: {dst} -> {src} ({len(result.pairs)} files).", file=out)
    return 0
