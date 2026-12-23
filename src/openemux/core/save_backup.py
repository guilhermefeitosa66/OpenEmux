"""Export and import everything a player would hate to lose (issue #293).

Two kinds of file, in two different places, because RetroArch puts them there:

* **save states** live under OpenEmux's own tree, ``~/.openemux/states/<CONSOLE>/``
  (the launcher points ``savestate_directory`` at it -- issue #73);
* **battery saves** -- ``.srm``, ``.rtc``, and whatever else a core invents --
  live *next to the ROM*, because ``savefile_directory`` is deliberately left
  at RetroArch's default.

Finding the second kind is the same question the rename path already answers:
a file in a console's ROM folder that is neither a ROM nor artwork belongs to
a core. Matching on that rather than on a fixed extension list is what makes
multi-dotted shapes like ``Game.data.szsnes`` come along.

Pure and widget-free, one test file: the repo's core-module convention.
"""

import json
import logging
import zipfile
import zlib
from datetime import datetime, timezone
from pathlib import Path
from threading import Thread

from openemux.core import atomic_write, library_layout, rom_patches
from openemux.core.archives import is_archive, loads_archives_natively
from openemux.core.bios_catalog import bios_system_subdir, folder_entry
from openemux.core.bios_importer import console_bios_names
from openemux.core.disc_sheets import folder_listed_files, same_file_key
from openemux.core.scraper import SUPPORTED_COVER_EXTS
from openemux.core.systems import (
    SYSTEM_IDS,
    get_supported_extensions,
    get_track_extensions,
    resolve_system_id,
)

logger = logging.getLogger(__name__)

#: Bumped when the archive layout changes in a way an older app cannot read.
BACKUP_VERSION = 1

MANIFEST_NAME = "openemux-saves.json"
STATES_PREFIX = "states"
SAVES_PREFIX = "saves"

#: What to do when a file being imported already exists.
ON_COLLISION_SKIP = "skip"
ON_COLLISION_NEWEST = "newest"
ON_COLLISION_OVERWRITE = "overwrite"
COLLISION_POLICIES = (ON_COLLISION_SKIP, ON_COLLISION_NEWEST, ON_COLLISION_OVERWRITE)
#: Share nearby (issue #588) also keeps both copies; an import never does.
ON_COLLISION_KEEP_BOTH = "keep_both"
SHARE_COLLISION_POLICIES = COLLISION_POLICIES + (ON_COLLISION_KEEP_BOTH,)

_ART_SUFFIXES = {f".{ext.lower().lstrip('.')}" for ext in SUPPORTED_COVER_EXTS}


# Above any memory card a core writes beside a disc game (a Dreamcast VMU is
# 128 KiB), below any disc track worth the name.
_MEMORY_CARD_MAX = 1024 * 1024


def is_battery_save(path, console, listed=None):
    """Is this file in a console's ROM folder a core's save rather than content?

    Neither a ROM (any extension the console's cores load), nor a disc track
    a sheet beside it names (a Dreamcast ``.gdi``'s ``.bin`` and ``.raw``),
    nor artwork. A small file with a track extension a sheet does not name is
    a save: a Dreamcast game's memory card is ``T-8101N.A1.bin``, 128 KiB,
    named after the disc's product id (issue 1213). A
    large one is a track whose sheet is gone (one a delete left behind before
    issue 1141), never something to put in a saves archive. ``listed`` is what the folder's
    sheets name (:func:`folder_listed_files`), for a caller asking about many
    files of one folder. A directory is never one; neither is a dotfile,
    which is somebody else's bookkeeping.
    """
    path = Path(path)
    if not path.is_file() or path.name.startswith("."):
        return False
    suffix = path.suffix.lower()
    if not suffix:
        return False
    if suffix in _ART_SUFFIXES or suffix in rom_patches.FORMATS:
        # A ROM patch is a game (issue 1169), not a save.
        return False
    if suffix in set(get_supported_extensions(console)):
        return False
    if suffix in set(get_track_extensions(console)):
        if listed is None:
            listed = folder_listed_files(path.parent)
        if same_file_key(path) in listed:
            return False
        try:
            return path.stat().st_size <= _MEMORY_CARD_MAX
        except OSError:
            return False
    return True


def save_name_matcher(stem, siblings, console):
    """A test of file names: is this ``stem``'s save, by its name?

    A save is named after its game's stem, then a dot. A game whose stem is
    this one's plus a dot and more (``Game. 3.sfc`` beside ``Game.sfc``)
    owns the names that start with its own stem: ``Game. 3.srm`` is never
    ``Game``'s (issue 1308). ``siblings`` are the files beside the game; the
    ROMs and patches among them are the games (a patch's stem is its whole
    name, issue 1169), and so is a ``.zip`` where the console's cores load one
    as it is, the way the scanner lists it. Whether the file is a save at all
    is :func:`is_battery_save`'s question.
    """
    prefix = f"{stem}."
    roms = {ext.lower() for ext in get_supported_extensions(console)}
    archives = loads_archives_natively(console)
    longer = []
    for sibling in siblings:
        sibling = Path(sibling)
        is_game = sibling.suffix.lower() in roms or (archives and is_archive(sibling))
        if not (is_game or rom_patches.is_patch(sibling)):
            continue
        owner = rom_patches.save_stem(sibling)
        if len(owner) > len(stem) and owner.startswith(prefix):
            longer.append(f"{owner}.")

    def matches(name):
        return name.startswith(prefix) and not any(name.startswith(other) for other in longer)

    return matches


def collect_battery_saves(roms_dir, consoles=None):
    """``{console: [paths]}`` for the battery saves sitting beside the ROMs.

    Plus what a core keeps in the subfolder of its BIOS folder it reads
    (Flycast's ``bios/dc/``: the shared memory cards and the console's clock
    and settings), the BIOS itself left out.
    """
    roms_dir = Path(roms_dir)
    found = {}
    for console in _consoles_to_scan(consoles):
        # Every folder the console has (issue 1147).
        saves = sorted(
            path
            for console_dir in library_layout.console_dirs(roms_dir, console)
            for listed in (folder_listed_files(console_dir),)
            for path in console_dir.iterdir()
            if is_battery_save(path, console, listed)
        ) + _core_system_files(roms_dir, console)
        if saves:
            found[console] = saves
    return found


def _core_system_files(roms_dir, console):
    """The files a core keeps beside its BIOS, in ``<console>/bios/<subdir>/``."""
    subdir = bios_system_subdir(console)
    if not subdir or folder_entry(console) is not None:
        # A folder whose core boots any file in it (pcsx2's, issue 1415) holds
        # the player's BIOS dumps under their own names: none is a save.
        return []
    directory = library_layout.bios_dir(roms_dir, console) / subdir
    if not directory.is_dir():
        return []
    bios_names = {name.lower() for name in console_bios_names(console)}
    return sorted(
        path
        for path in directory.iterdir()
        if path.is_file() and not path.name.startswith(".") and path.name.lower() not in bios_names
    )


def collect_save_states(states_dir, consoles=None):
    """``{console: [paths]}`` for the save states, screenshots included.

    RetroArch with ``sort_savestates_enable`` files states into a per-core
    subdirectory, so those are walked too and their relative shape is kept.
    """
    states_dir = Path(states_dir)
    found = {}
    for console in _consoles_to_scan(consoles):
        console_dir = states_dir / console
        if not console_dir.is_dir():
            continue
        states = sorted(
            path for path in console_dir.rglob("*") if path.is_file()
        )
        if states:
            found[console] = states
    return found


def _consoles_to_scan(consoles):
    if consoles is None:
        return list(SYSTEM_IDS)
    wanted = []
    for console in consoles:
        canonical = resolve_system_id(console)
        if canonical in SYSTEM_IDS and canonical not in wanted:
            wanted.append(canonical)
    return wanted


def export_saves(dest_zip, states_dir, roms_dir, consoles=None, on_progress=None):
    """Write every save state and battery save into one zip.

    Returns ``{"states": n, "saves": n, "consoles": [...], "path": str}``.
    """
    dest_zip = Path(dest_zip)
    states = collect_save_states(states_dir, consoles)
    saves = collect_battery_saves(roms_dir, consoles)

    total = sum(len(paths) for paths in states.values()) + sum(
        len(paths) for paths in saves.values()
    )
    written = 0
    dest_zip.parent.mkdir(parents=True, exist_ok=True)
    # Written beside the target and renamed into place: a half-written backup
    # that looks like a whole one is worse than no backup.
    staging = dest_zip.with_name(f".{dest_zip.name}.part")
    try:
        with zipfile.ZipFile(staging, "w", zipfile.ZIP_DEFLATED) as archive:
            for console, paths in sorted(states.items()):
                base = Path(states_dir) / console
                for path in paths:
                    archive.write(path, f"{STATES_PREFIX}/{console}/{path.relative_to(base)}")
                    written += 1
                    _emit(on_progress, written, total, path)
            for console, paths in sorted(saves.items()):
                primary = library_layout.console_dir(roms_dir, console)
                bios = library_layout.bios_dir(roms_dir, console)
                for path in paths:
                    if path.is_relative_to(bios):
                        # A core's file beside its BIOS (Flycast's memory
                        # cards in bios/dc/) goes back beside the BIOS.
                        name = f"bios/{path.relative_to(bios).as_posix()}"
                    elif path.parent == primary:
                        name = path.name
                    else:
                        # A save from another folder of the console keeps that
                        # folder's name, so two folders' "Mario.srm" never
                        # collide and each goes back beside its game.
                        name = f"{path.parent.name}/{path.name}"
                    archive.write(path, f"{SAVES_PREFIX}/{console}/{name}")
                    written += 1
                    _emit(on_progress, written, total, path)
            archive.writestr(
                MANIFEST_NAME,
                json.dumps(
                    {
                        "version": BACKUP_VERSION,
                        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        "states": sum(len(p) for p in states.values()),
                        "saves": sum(len(p) for p in saves.values()),
                        "consoles": sorted(set(states) | set(saves)),
                    },
                    indent=2,
                    sort_keys=True,
                ),
            )
        staging.replace(dest_zip)
    finally:
        if staging.exists():
            staging.unlink(missing_ok=True)

    summary = {
        "path": str(dest_zip),
        "states": sum(len(p) for p in states.values()),
        "saves": sum(len(p) for p in saves.values()),
        "consoles": sorted(set(states) | set(saves)),
    }
    logger.info(
        "save_backup exported: path=%s states=%d saves=%d consoles=%d",
        dest_zip, summary["states"], summary["saves"], len(summary["consoles"]),
    )
    return summary


def read_manifest(src_zip):
    """The archive's manifest, or ``None`` if this is not one of ours."""
    try:
        with zipfile.ZipFile(src_zip) as archive:
            with archive.open(MANIFEST_NAME) as handle:
                return json.loads(handle.read().decode("utf-8"))
    except (KeyError, OSError, ValueError, zipfile.BadZipFile) as exc:
        logger.warning("save_backup unreadable archive: path=%s error=%s", src_zip, exc)
        return None


#: What reading one damaged member of a backup can raise. A compressed
#: member fails in zlib (``zlib.error``) or ends early (``EOFError``) as often
#: as on its CRC (``BadZipFile``); each fails that member alone (issue 1309).
_MEMBER_ERRORS = (OSError, zipfile.BadZipFile, zlib.error, EOFError)


def import_saves(src_zip, states_dir, roms_dir, on_collision=ON_COLLISION_NEWEST,
                 on_progress=None, before_overwrite=None):
    """Restore an archive written by :func:`export_saves`.

    ``before_overwrite(path, console)`` is called before a battery save that
    is already there is replaced: the save history's chance to keep a copy
    of it (issue 1168).

    Returns ``{"restored": n, "skipped": n, "errors": [...], "manifest": {...}}``.
    Never overwrites a newer file unless asked to: the default keeps whichever
    side was saved last, which is what someone restoring onto a machine they
    have already played on wants.
    """
    if on_collision not in COLLISION_POLICIES:
        on_collision = ON_COLLISION_NEWEST
    manifest = read_manifest(src_zip)
    result = {"restored": 0, "skipped": 0, "errors": [], "manifest": manifest}
    if manifest is None:
        result["errors"].append({"path": str(src_zip), "error": "not an OpenEmux save backup"})
        return result

    states_dir = Path(states_dir)
    roms_dir = Path(roms_dir)
    with zipfile.ZipFile(src_zip) as archive:
        members = [info for info in archive.infolist() if not info.is_dir()]
        total = len(members)
        for index, info in enumerate(members, start=1):
            if info.filename == MANIFEST_NAME:
                continue
            target = _target_for(info.filename, states_dir, roms_dir)
            if target is None:
                result["skipped"] += 1
                continue
            try:
                if target.exists() and not _should_replace(target, info, on_collision):
                    result["skipped"] += 1
                    _emit(on_progress, index, total, target)
                    continue
                # Through a temporary file: a member that fails halfway (a bad
                # CRC, a full disk) leaves the save it was replacing as it was
                # (issue 1309). Staged before the history keeps its copy, so a
                # member that cannot be read leaves no "Before an import" entry
                # for an overwrite that never happened.
                with archive.open(info) as source:
                    staged = atomic_write.stage_stream(target, source)
                try:
                    if before_overwrite is not None and target.exists() and info.filename.startswith(f"{SAVES_PREFIX}/"):
                        before_overwrite(target, Path(info.filename).parts[1])
                    staged.commit()
                finally:
                    staged.discard()
                result["restored"] += 1
                _emit(on_progress, index, total, target)
            except _MEMBER_ERRORS as exc:
                logger.warning("save_backup restore failed: path=%s error=%s", target, exc)
                result["errors"].append({"path": str(target), "error": str(exc)})

    logger.info(
        "save_backup imported: path=%s restored=%d skipped=%d errors=%d",
        src_zip, result["restored"], result["skipped"], len(result["errors"]),
    )
    return result


def _target_for(member_name, states_dir, roms_dir):
    """Where an archive member lands, or ``None`` if it may not land at all.

    A member naming a console we do not know, or trying to climb out of its
    directory, is refused rather than written -- an archive is untrusted
    input, whoever it came from.
    """
    parts = Path(member_name).parts
    if len(parts) < 3:
        return None
    prefix, console, rest = parts[0], parts[1], parts[2:]
    if any(part in ("..", "") or part.startswith("/") for part in rest):
        return None
    canonical = resolve_system_id(console)
    if canonical not in SYSTEM_IDS:
        return None
    if prefix == STATES_PREFIX:
        base = states_dir / canonical
    elif prefix == SAVES_PREFIX:
        # Backups name the console: they restore into the primary folder,
        # whatever it is called here, unless the save came from another
        # folder of the console that this library has too (issue 1147).
        base = library_layout.console_dir(roms_dir, canonical)
        if len(rest) > 2 and rest[0] == "bios":
            # A core's file kept beside its BIOS (bios/dc/vmu_save_A1.bin):
            # back to the console's BIOS folder, wherever that is. Only into
            # the subfolder the core reads, and never a BIOS file: export
            # writes nothing else there, so a backup carrying more is not one
            # of ours.
            subdir = bios_system_subdir(canonical)
            names = {name.lower() for name in console_bios_names(canonical)}
            if not subdir or rest[1] != subdir or rest[-1].lower() in names:
                return None
            base = library_layout.bios_dir(roms_dir, canonical)
            rest = rest[1:]
        elif len(rest) == 2:
            if library_layout.layout_for(roms_dir).console_of_name(rest[0]) == canonical:
                base = Path(roms_dir) / rest[0]
            rest = rest[1:]
    else:
        return None
    target = (base / Path(*rest)).resolve()
    try:
        target.relative_to(base.resolve())
    except ValueError:
        return None
    return target


def _should_replace(target, info, on_collision):
    return should_replace(target, datetime(*info.date_time).timestamp(), on_collision)


def should_replace(target, incoming_mtime, on_collision):
    """Whether a file arriving with ``incoming_mtime`` replaces ``target``.

    "newest" replaces only a strictly older file: a tie keeps the one already
    there, so an older save can never win. A target that cannot be read is
    replaced -- there is nothing to keep. "keep_both" never replaces.
    """
    if on_collision == ON_COLLISION_OVERWRITE:
        return True
    if on_collision != ON_COLLISION_NEWEST:
        return False
    try:
        return incoming_mtime > target.stat().st_mtime
    except OSError:
        return True


def _emit(on_progress, current, total, path):
    if not on_progress:
        return
    on_progress({"current": current, "total": total, "path": str(path), "name": Path(path).name})


def export_saves_async(dest_zip, states_dir, roms_dir, on_done, consoles=None,
                       on_progress=None):
    """Run :func:`export_saves` on a background thread (see ``import_roms_async``)."""

    def _worker():
        try:
            summary = export_saves(
                dest_zip, states_dir, roms_dir, consoles=consoles, on_progress=on_progress
            )
        except OSError as exc:
            logger.warning("save_backup export failed: path=%s error=%s", dest_zip, exc)
            summary = {"path": str(dest_zip), "error": str(exc)}
        if on_done:
            on_done(summary)

    Thread(target=_worker, daemon=True).start()


def import_saves_async(src_zip, states_dir, roms_dir, on_done,
                       on_collision=ON_COLLISION_NEWEST, on_progress=None,
                       before_overwrite=None):
    """Run :func:`import_saves` on a background thread."""

    def _worker():
        try:
            result = import_saves(
                src_zip, states_dir, roms_dir,
                on_collision=on_collision, on_progress=on_progress,
                before_overwrite=before_overwrite,
            )
        except _MEMBER_ERRORS as exc:
            logger.warning("save_backup import failed: path=%s error=%s", src_zip, exc)
            result = {"restored": 0, "skipped": 0, "errors": [{"path": str(src_zip), "error": str(exc)}]}
        if on_done:
            on_done(result)

    Thread(target=_worker, daemon=True).start()


def default_backup_name(now=None):
    """``openemux-saves-YYYY-MM-DD.zip`` -- the name the file chooser offers."""
    stamp = (now or datetime.now()).strftime("%Y-%m-%d")
    return f"openemux-saves-{stamp}.zip"

