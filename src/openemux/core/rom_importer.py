"""Import ROM files into the per-console library layout.

Pure logic (no GTK): the UI layer drives this through :func:`import_roms_async`,
mirroring the threading pattern used by :mod:`openemux.core.cover_sync`.
"""

import hashlib
import logging
import os
import shutil
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from threading import Thread

from openemux.core.archives import (
    ARCHIVE_EXTENSIONS,
    extract_archive,
    is_archive,
    loads_archives_natively,
)
from openemux.core import disc_header, library_layout, rom_patches
from openemux.core.arcade import ARCADE, is_arcade, is_bios_set, is_known_set
from openemux.core.dir_walk import walk_files
from openemux.core.disc_sheets import is_sheet, same_file_key, sheet_references, stays_in_folder
from openemux.core.systems import SYSTEM_IDS, get_supported_extensions

logger = logging.getLogger(__name__)

# Several extensions are shared by more than one console (".bin" alone is used by
# a dozen systems). detect_console() returns every candidate, but the head of the
# list is what the UI offers first, so it is worth curating for the common cases.
_PREFERRED_BY_EXTENSION = {
    ".bin": ["MD", "PS", "PS2", "A2600", "SMS", "PCE"],
    ".rom": ["A2600", "CV", "INTV", "O2"],
    ".iso": ["PS", "PS2", "PSP", "GC", "WII", "SATURN", "MCD", "PCECD"],
    # Dolphin's own formats, GameCube first (issue 1513); the disc header
    # decides on import when it can (core/disc_header.py).
    ".rvz": ["GC", "WII"],
    ".wia": ["GC", "WII"],
    ".ciso": ["GC", "WII"],
    ".chd": ["PS", "PS2", "SATURN", "MCD", "PCECD"],
    ".cue": ["PS", "PS2", "SATURN", "MCD", "PCECD"],
    ".pbp": ["PS", "PSP"],
    # PSP games far outnumber the PS2 ones compressed this way (issue 1415).
    ".cso": ["PSP", "PS2"],
    ".md": ["MD", "S32X"],
}


def _build_extension_map():
    mapping = {}
    for system_id in SYSTEM_IDS:
        for ext in get_supported_extensions(system_id):
            mapping.setdefault(ext, []).append(system_id)

    ordered = {}
    for ext, candidates in mapping.items():
        preferred = [c for c in _PREFERRED_BY_EXTENSION.get(ext, []) if c in candidates]
        rest = [c for c in candidates if c not in preferred]
        ordered[ext] = preferred + rest
    return ordered


EXTENSION_TO_SYSTEMS = _build_extension_map()

# Extensions the file chooser should offer, archives and ROM patches
# (issue 1169) included.
IMPORTABLE_EXTENSIONS = sorted(
    set(EXTENSION_TO_SYSTEMS) | set(ARCHIVE_EXTENSIONS) | set(rom_patches.PATCH_EXTENSIONS)
)

#: Every ROM extension, for reading the ROM inside a zip of any console.
_ROM_EXTENSIONS = tuple(EXTENSION_TO_SYSTEMS)


def detect_console(path):
    """Return candidate console ids for ``path``, most likely first.

    Unambiguous extensions yield a single-element list; unrecognized ones yield
    an empty list. ``.zip`` archives are resolved from their inner entries.
    """
    path = Path(path)
    suffix = path.suffix.lower()

    if suffix in ARCHIVE_EXTENSIONS:
        return _detect_console_from_archive(path)

    candidates = list(EXTENSION_TO_SYSTEMS.get(suffix, []))
    header_console = _disc_header_console(path, candidates)
    if header_console:
        return [header_console]
    # Only Arcade takes a .7z, and only as a set it knows: any other 7z (a
    # console game packed by its owner) stays unknown, as it was before
    # Arcade existed (issue 1142).
    if candidates == [ARCADE] and not (is_known_set(path) or is_bios_set(path)):
        return []
    return candidates


def _disc_header_console(path, candidates):
    """The GameCube or the Wii, when a disc both could take says which.

    Only for a file whose extension several consoles share, the GameCube or
    the Wii among them (issue 1513): its first bytes are read
    (``disc_header``), and the console they name wins when it is one of the
    candidates. ``None`` otherwise, and the extension order decides.
    """
    if len(candidates) < 2 or not {"GC", "WII"} & set(candidates):
        return None
    console = disc_header.read_console(path)
    return console if console in candidates else None


def _detect_console_from_archive(path):
    """Resolve the console of a zip from the ROM files it contains.

    An arcade set (issue 1142) is a zip named after the set, holding chip
    dumps whose ``.bin`` and ``.rom`` names would point at a dozen consoles:
    a zip whose name is a known set, or a BIOS set, is Arcade. Unless every
    ROM in it belongs to one console by its own extension, beside nothing but
    documents (see :func:`_one_console_rom`) -- ``tetris`` is an arcade set
    and also what a zipped Game Boy ``tetris.gb`` is called.
    """
    try:
        with zipfile.ZipFile(path) as archive:
            names = [info.filename for info in archive.infolist() if not info.is_dir()]
    except (zipfile.BadZipFile, OSError) as exc:
        logger.warning("rom_import: unreadable archive %s: %s", path, exc)
        return []

    # A disc game zipped with its sheet: the tracks are the sheet's, so a
    # ".bin" track must not make the zip a Mega Drive game (issue #1155).
    sheets = [name for name in names if _is_importable_sheet(Path(name))]
    candidates = []
    for name in sheets or names:
        for system_id in EXTENSION_TO_SYSTEMS.get(Path(name).suffix.lower(), []):
            if system_id != ARCADE and system_id not in candidates:
                candidates.append(system_id)
    if (is_known_set(path) or is_bios_set(path)) and not _one_console_rom(names):
        return [ARCADE]
    return candidates


# What travels beside a ROM in a zip without being one: notes, checksums,
# scans of the box.
_DOCUMENT_SUFFIXES = frozenset({
    ".txt", ".nfo", ".diz", ".md", ".pdf", ".doc", ".rtf", ".htm", ".html", ".url",
    ".sfv", ".md5", ".sha1", ".crc",
    ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp",
})


def _one_console_rom(names):
    """Whether a zip's ROMs all belong to one console, by their own extension.

    A readme, an ``.nfo`` or a picture beside the ROM does not make a set,
    and two regional dumps of one game (``Contra (USA).nes``,
    ``Contra (Japan).nes``) are still that console's. An arcade set's chips
    (``.bin``, ``.rom``, ``.p1``, ``.11c``) are claimed by many consoles or by
    none: any entry that is neither a document nor one console's ROM keeps the
    zip a set, even when one of its chips happens to wear a console's
    extension (``.int``, ``.ws``).
    """
    owners = set()
    for name in names:
        entry = Path(name)
        if entry.name.startswith(".") or "__MACOSX" in entry.parts:
            continue
        suffix = entry.suffix.lower()
        if suffix in _DOCUMENT_SUFFIXES:
            continue
        claimed = [c for c in EXTENSION_TO_SYSTEMS.get(suffix, []) if c != ARCADE]
        if not claimed:
            return False
        if len(claimed) != 1:
            return False
        owners.add(claimed[0])
    return len(owners) == 1


def _is_importable(path):
    suffix = path.suffix.lower()
    return (
        suffix in EXTENSION_TO_SYSTEMS
        or suffix in ARCHIVE_EXTENSIONS
        or suffix in rom_patches.FORMATS
    )


def _is_importable_sheet(path):
    """A sheet that is itself a game file of some console (``.cue``, ...)."""
    return is_sheet(path) and path.suffix.lower() in EXTENSION_TO_SYSTEMS


def _walk_request(paths):
    """The requested files: ``(importable, other)``.

    ``other`` holds the files a dropped folder walk found that are no game of
    any console on their own -- a ``.wav`` audio track, say -- which still
    travel with a sheet that lists them.
    """
    files = []
    other = []
    for raw in paths:
        path = Path(raw)
        if path.is_dir():
            # Follows symlinked subdirectories, which rglob does not: dropping
            # a folder whose contents live on another disk imported nothing
            # (issue #228).
            for child in sorted(walk_files(path)):
                if not child.is_file():
                    continue
                (files if _is_importable(child) else other).append(child)
        elif path.is_file():
            files.append(path)
    return files, other


class _ImportPlan:
    """The files of one import, with each sheet's tracks tied to it.

    A ``.cue`` and the tracks it lists are one game, so they go to one console
    together: the tracks are not detected or asked about on their own, they
    take the console of the sheet at the top of the chain (an ``.m3u`` above
    its ``.cue`` files, once ``.m3u`` is importable) and keep their place
    relative to it (issue #1155).
    """

    def __init__(self, paths):
        files, other = _walk_request(paths)
        by_key = {same_file_key(path): path for path in files}
        other_by_key = {same_file_key(path): path for path in other}
        listed_by = {}
        self.missing = []
        missing_keys = set()
        outside = {}

        for sheet in [path for path in files if _is_importable_sheet(path)]:
            sheet_key = same_file_key(sheet)
            for name in sheet_references(sheet) or ():
                track = sheet.parent / name
                key = same_file_key(track)
                if key == sheet_key:
                    continue
                if not stays_in_folder(name):
                    # The sheet would still point outside the library's copy
                    # of it, and a move would take the file from wherever
                    # another game needs it: reported, never brought in
                    # (issue 1318). Settled after the loop, since another
                    # sheet may list the same file from its own folder.
                    outside.setdefault(key, (sheet, track))
                    continue
                if key not in by_key:
                    if key in other_by_key:
                        by_key[key] = other_by_key.pop(key)
                    elif track.is_file():
                        # Only the sheet was chosen: the tracks beside it on
                        # disk are part of the game, so they come along.
                        by_key[key] = track
                    else:
                        if key not in missing_keys:
                            missing_keys.add(key)
                            self.missing.append({"sheet": str(sheet), "track": str(track)})
                        continue
                    files.append(by_key[key])
                listed_by.setdefault(key, sheet)

        stray = set()
        for key, (sheet, track) in outside.items():
            if key in listed_by or (key in by_key and is_sheet(track)):
                # Tied in by another sheet, or a sheet of the request, which
                # is a game of its own and has tracks tied to it.
                continue
            # Picked up by the folder walk, it would land on its own as a
            # separate game: it stays where it is, like the one not picked.
            stray.add(key)
            if key not in missing_keys:
                missing_keys.add(key)
                self.missing.append({"sheet": str(sheet), "track": str(track)})
        if stray:
            files = [path for path in files if same_file_key(path) not in stray]

        self.files = files
        self._root = {}
        for key in listed_by:
            root = self._find_root(key, listed_by)
            if same_file_key(root) != key:
                self._root[key] = root

    @staticmethod
    def _find_root(key, listed_by):
        seen = set()
        sheet = None
        while key in listed_by and key not in seen:
            seen.add(key)
            sheet = listed_by[key]
            key = same_file_key(sheet)
        return sheet

    def sheet_of(self, path):
        """The sheet ``path`` belongs to, or ``None`` for a game of its own."""
        return self._root.get(same_file_key(path))

    def destination(self, path):
        """Where ``path`` goes under its console folder, as a relative path.

        A track keeps its place relative to its sheet, so ``FILE
        "tracks/Track 1.bin"`` still resolves. One outside the sheet's folder
        is never part of the plan (issue 1318).
        """
        sheet = self.sheet_of(path)
        if sheet is None:
            return Path(path.name)
        try:
            relative = Path(os.path.relpath(os.path.normpath(path), os.path.normpath(sheet.parent)))
        except ValueError:
            # Windows: the track is on another drive than the sheet.
            return Path(path.name)
        return relative


def _file_digest(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _same_contents(source, dest):
    if source.stat().st_size != dest.stat().st_size:
        return False
    return _file_digest(source) == _file_digest(dest)


def _clashes(source, dest):
    """Whether ``dest`` holds a file that is neither ``source`` nor a copy of it."""
    try:
        if not dest.exists() or dest.resolve() == source.resolve():
            return False
        return not _same_contents(source, dest)
    except OSError:
        # Unreadable either side: not knowing is no licence to overwrite.
        return True


def _link_or_equivalent(source, dest):
    """Link ``dest`` to ``source``, degrading rather than failing.

    The symlink is absolute, and to the file as given: a link relative to the
    library would break the moment either side moved, and resolving the source
    would follow a link the user made on purpose somewhere else.

    Windows only lets an unprivileged process create a symlink when Developer
    Mode is on, so ``symlink_to`` raises there for most users. A hard link is
    the honest substitute -- same bytes, no second copy, no privilege needed --
    and it fails in turn when the two paths are on different volumes, which is
    common for a ROM library on a second drive. Copying is what is left; the
    user asked not to duplicate, so say which strategy actually ran rather than
    letting them believe a link was made.

    Returns the strategy used: ``"symlink"``, ``"hardlink"`` or ``"copy"``.
    """
    try:
        dest.symlink_to(source.absolute())
        return "symlink"
    except OSError as exc:
        logger.info("rom_import: symlink unavailable for %s (%s); trying a hard link", dest, exc)

    try:
        os.link(str(source), str(dest))
        return "hardlink"
    except OSError as exc:
        logger.info("rom_import: hard link unavailable for %s (%s); copying instead", dest, exc)

    shutil.copy2(str(source), str(dest))
    return "copy"


def _unique_destination(dest):
    """Return ``dest`` or a ``name (2).ext`` style sibling that does not exist."""
    if not dest.exists():
        return dest
    stem, suffix = dest.stem, dest.suffix
    counter = 2
    while True:
        candidate = dest.with_name(f"{stem} ({counter}){suffix}")
        if not candidate.exists():
            return candidate
        counter += 1


#: How an imported ROM gets into the library.
IMPORT_COPY = "copy"
IMPORT_MOVE = "move"
IMPORT_LINK = "link"
IMPORT_MODES = (IMPORT_COPY, IMPORT_MOVE, IMPORT_LINK)


def normalize_import_mode(value):
    value = str(value or "").strip().lower()
    return value if value in IMPORT_MODES else IMPORT_COPY


def import_roms(paths, roms_dir, on_progress=None, move=False, console_overrides=None,
                forced_console=None, mode=None):
    """Bring ROM files into ``<roms_dir>/<CONSOLE>/``.

    ``mode`` is ``copy`` (the default), ``move``, or ``link`` -- a symbolic
    link pointing at where the ROM already lives, for a collection that is
    shared with other applications or too large to duplicate (issue #298).
    The scanner sees a symlinked *file* exactly like a real one; a symlinked
    *directory* is a different question, and #228's.

    ``console_overrides`` maps a lowercase extension to a console id, letting the
    UI resolve an ambiguous extension once and apply it to the whole batch.
    ``forced_console`` overrides detection entirely and sends every file to that
    console -- the UI uses it when the user picked a target explicitly.

    A disc sheet (``.cue``) and the tracks it lists go to the sheet's console
    together; a track the sheet lists that is not in the import is listed
    under ``"missing_tracks"`` as ``{"sheet": ..., "track": ...}``. An arcade
    set whose name is already taken by a different file is left out and
    listed under ``"kept"``: FinalBurn Neo opens a set by its exact name.

    Returns ``{"imported": [...], "skipped": [...], "unknown": [...], "errors": [...],
    "extracted": [...], "missing_tracks": [...], "kept": [...]}``.
    """
    mode = normalize_import_mode(mode or (IMPORT_MOVE if move else IMPORT_COPY))
    roms_dir = Path(roms_dir)
    overrides = {str(k).lower(): v for k, v in (console_overrides or {}).items()}

    plan = _ImportPlan(paths)
    files = plan.files
    # ROM patches (issue 1169) go where their base ROM goes, so the ROMs
    # are placed first; a zip's patches are taken out of it to be placed.
    staging = tempfile.TemporaryDirectory(prefix="openemux-import-")
    archive_patches = []
    for source in [path for path in files if is_archive(path) and plan.sheet_of(path) is None]:
        found = _archive_patches(source, Path(staging.name))
        archive_patches.extend(found)
        if found and not detect_console(source):
            files.remove(source)
    roms = [path for path in files if not rom_patches.is_patch(path)]
    patches = [path for path in files if rom_patches.is_patch(path)] + archive_patches
    total = len(roms) + len(patches)
    placed = []

    def console_for(path):
        if forced_console:
            return forced_console
        suffix = path.suffix.lower()
        # An archive is opened once: what it holds decides both whether it is
        # an arcade set and, with no answer for its extension, its console.
        candidates = detect_console(path) if suffix in ARCHIVE_EXTENSIONS else None
        # An arcade set wins over the "which console?" answer for its
        # extension: that answer is for the zips holding a console ROM, and
        # would otherwise carry every set in the same import along.
        if candidates == [ARCADE]:
            return ARCADE
        if candidates is None:
            # A disc whose header names the GameCube or the Wii goes there
            # whatever was answered for its extension (issue 1513): the
            # answer was asked for the discs the header could not tell.
            header_console = _disc_header_console(path, EXTENSION_TO_SYSTEMS.get(suffix, []))
            if header_console:
                return header_console
        console = overrides.get(suffix)
        if console:
            return console
        if candidates is None:
            candidates = detect_console(path)
        return candidates[0] if candidates else None

    # "extracted" lists the archives that had to be unpacked because the target
    # console's core cannot read a ROM out of a zip; the UI surfaces this so the
    # behavior difference between consoles is visible rather than surprising.
    result = {
        "imported": [],
        "skipped": [],
        "unknown": [],
        "errors": [],
        "extracted": [],
        "missing_tracks": list(plan.missing),
        # The arcade sets left out because a different file of the same
        # name is already there: an arcade set cannot be renamed (issue 1142).
        "kept": [],
    }
    for missing in plan.missing:
        logger.warning("rom_import: %s lists %s, which is not in the import", missing["sheet"], missing["track"])

    # A disc game goes in whole or not at all: a track whose name is taken in
    # the console folder by a different file cannot be renamed (the sheet
    # would point at the other file), so the sheet and every track of its
    # game are refused before anything is written.
    clashes = {}
    for source in roms:
        sheet = plan.sheet_of(source)
        console = console_for(sheet) if sheet is not None else None
        if console is None:
            continue
        dest = library_layout.console_dir(roms_dir, console) / plan.destination(source)
        if _clashes(source, dest):
            clashes.setdefault(same_file_key(sheet), f"a different file named {dest.name} is already in {dest.parent}")

    def _place(index, source, console, sheet, mode):
        try:
            # The console's primary folder, made now if this is its first
            # game (issue 1147): whatever the user named it.
            target_dir = library_layout.ensure_console_dir(roms_dir, console)

            # Cores that need a real file on disk cannot read a ROM out of an
            # archive, so unpack rather than copying the container across.
            if sheet is None and is_archive(source) and not loads_archives_natively(console):
                # An archive the core cannot read has to become real files, so
                # there is nothing for a link to point at: link mode extracts
                # like copy mode does.
                extracted = extract_archive(
                    source, target_dir, extensions=get_supported_extensions(console)
                )
                if not extracted:
                    logger.info("rom_import: nothing extracted from %s", source)
                    result["unknown"].append(str(source))
                    _emit(on_progress, index, total, source, console, "unknown")
                    return
                if mode == IMPORT_MOVE:
                    source.unlink(missing_ok=True)
                for path in extracted:
                    result["imported"].append(str(path))
                result["extracted"].append(str(source))
                logger.info("rom_import: extracted %s -> %s (%d files)", source, target_dir, len(extracted))
                _emit(on_progress, index, total, source, console, "imported")
                return

            dest = target_dir / plan.destination(source)

            if dest.exists() and dest.resolve() == source.resolve():
                result["skipped"].append(str(dest))
                _emit(on_progress, index, total, source, console, "skipped")
                return

            if dest.exists() and _same_contents(source, dest):
                logger.info("rom_import: already imported %s", dest)
                result["skipped"].append(str(dest))
                _emit(on_progress, index, total, source, console, "skipped")
                return

            if dest.exists() and is_arcade(console):
                # FinalBurn Neo opens a set by its exact name: "sf2 (2).zip"
                # would be a file no game can use (issue 1142).
                logger.info("rom_import: arcade set kept out, name taken: %s", dest)
                result["kept"].append(str(source))
                _emit(on_progress, index, total, source, console, "kept")
                return

            dest.parent.mkdir(parents=True, exist_ok=True)
            dest = _unique_destination(dest)
            if mode == IMPORT_MOVE:
                shutil.move(str(source), str(dest))
            elif mode == IMPORT_LINK:
                _link_or_equivalent(source, dest)
            else:
                shutil.copy2(str(source), str(dest))
            logger.info("rom_import: imported %s -> %s (%s)", source, dest, mode)
            result["imported"].append(str(dest))
            _emit(on_progress, index, total, source, console, "imported")
        except OSError as exc:
            logger.warning("rom_import: failed to import %s: %s", source, exc)
            result["errors"].append({"path": str(source), "error": str(exc)})
            _emit(on_progress, index, total, source, console, "error")

    try:
        for index, source in enumerate(roms, start=1):
            sheet = plan.sheet_of(source)
            console = console_for(sheet or source)

            clash = clashes.get(same_file_key(sheet or source))
            if clash is not None:
                logger.warning("rom_import: not importing %s: %s", source, clash)
                result["errors"].append({"path": str(source), "error": clash})
                _emit(on_progress, index, total, source, console, "error")
                continue

            if not console:
                logger.info("rom_import: unknown console for %s", source)
                result["unknown"].append(str(source))
                _emit(on_progress, index, total, source, console, "unknown")
                continue
            placed.append((source, console))
            _place(index, source, console, sheet, mode)

        placer = _PatchPlacer(roms_dir, placed)
        for index, source in enumerate(patches, start=len(roms) + 1):
            console = (
                forced_console
                or placer.console_for(source)
                or overrides.get(source.suffix.lower())
            )
            if not console:
                logger.info("rom_import: no base ROM or console for patch %s", source)
                result["unknown"].append(str(source))
                _emit(on_progress, index, total, source, console, "unknown")
                continue
            # A patch taken out of a zip lives in a folder about to go.
            from_archive = source in archive_patches
            _place(index, source, console, None, IMPORT_COPY if from_archive else mode)
    finally:
        staging.cleanup()

    logger.info(
        "rom_import finished: imported=%d extracted=%d skipped=%d unknown=%d errors=%d",
        len(result["imported"]),
        len(result["extracted"]),
        len(result["skipped"]),
        len(result["unknown"]),
        len(result["errors"]),
    )
    return result


def _emit(on_progress, current, total, source, console, status):
    if not on_progress:
        return
    on_progress(
        {
            "current": current,
            "total": total,
            "path": str(source),
            "name": Path(source).name,
            "console": console,
            "status": status,
        }
    )


def collect_ambiguous_extensions(paths, roms_dir=None, library=None):
    """Return ``{extension: [candidate ids]}`` for files needing disambiguation.

    The tracks a sheet in the same import lists are left out: they follow the
    sheet's console, so asking about them would only invite a split.

    A ROM patch (issue 1169) goes with its base ROM, in this import or in the
    library -- ``library(console)`` giving its games, or a scan of
    ``roms_dir``; one whose base is in neither can belong to any console, so
    it is asked about.
    """
    ambiguous = {}
    plan = _ImportPlan(paths)
    placed = []
    for source in plan.files:
        if rom_patches.is_patch(source) or plan.sheet_of(source) is not None:
            continue
        candidates = detect_console(source)
        if candidates:
            placed.append((source, candidates[0]))
        suffix = source.suffix.lower()
        if suffix not in ambiguous and len(candidates) > 1:
            ambiguous[suffix] = candidates
    placer = _PatchPlacer(roms_dir, placed, library)
    for source in plan.files:
        suffix = source.suffix.lower()
        if rom_patches.is_patch(source) and suffix not in ambiguous:
            if placer.console_for(source) is None:
                ambiguous[suffix] = list(SYSTEM_IDS)
    return ambiguous


def _archive_patches(archive_path, dest_dir):
    """The ROM patches inside a zip, written to ``dest_dir`` (issue 1169)."""
    written = []
    try:
        with zipfile.ZipFile(archive_path) as archive:
            for info in archive.infolist():
                name = PurePosixPath(info.filename).name
                if info.is_dir() or name.startswith(".") or not rom_patches.is_patch(name):
                    continue
                if "\\" in name or ":" in name:
                    # A Windows separator or drive would leave the staging
                    # folder there: zip-slip.
                    logger.warning("rom_import: patch entry refused: %s", info.filename)
                    continue
                target = _unique_destination(dest_dir / name)
                with archive.open(info) as source, open(target, "wb") as handle:
                    shutil.copyfileobj(source, handle)
                written.append(target)
    except (zipfile.BadZipFile, OSError) as exc:
        logger.warning("rom_import: patches not read from %s: %s", archive_path, exc)
    return written


class _PatchPlacer:
    """Which console a ROM patch goes to: its base ROM's (issue 1169).

    The base is looked for among the ROMs of the same import first, then in
    the library: by the checksum a ``.bps``/``.ups`` carries, else by name
    when only one console has a game of that name.
    """

    def __init__(self, roms_dir, placed, library=None):
        self.roms_dir = Path(roms_dir) if roms_dir is not None else None
        self.placed = placed
        #: ``library(console)`` -> the console's games, from the playlist
        #: index, where the caller has it (the window); else a scan.
        self.library = library
        self._library = None

    def console_for(self, patch):
        imported = [
            {"name": Path(source).stem, "path": str(source), "size": _size(source), "console": console}
            for source, console in self.placed
        ]
        base = rom_patches.find_base(patch, imported, None, _ROM_EXTENSIONS)
        if base is not None:
            return base["console"]
        library = self._library_roms()
        requirement = rom_patches.source_requirement(patch)
        if requirement is not None:
            for console, roms in library.items():
                extensions = get_supported_extensions(console)
                if rom_patches.match_by_checksum(requirement, roms, extensions):
                    return console
        named = [
            console for console, roms in library.items()
            if rom_patches.match_by_name(Path(patch).stem, roms)
        ]
        return named[0] if len(named) == 1 else None

    def _library_roms(self):
        if self._library is None:
            self._library = {}
            source = self.library
            if source is None and self.roms_dir is not None:
                # Imported here: the scanner reaches this module through the
                # library layout's console detection.
                from openemux.core.scanner import RomScanner

                source = RomScanner(self.roms_dir).scan_console
            if source is not None:
                for console in SYSTEM_IDS:
                    roms = [rom for rom in source(console) if "patch" not in rom]
                    if roms:
                        self._library[console] = roms
        return self._library


def _size(path):
    try:
        return Path(path).stat().st_size
    except OSError:
        return None


def import_roms_async(paths, roms_dir, on_done, on_progress=None, move=False,
                      console_overrides=None, forced_console=None, mode=None):
    """Run :func:`import_roms` on a background thread (see ``sync_covers_async``)."""

    def _worker():
        summary = import_roms(
            paths=paths,
            roms_dir=roms_dir,
            on_progress=on_progress,
            move=move,
            console_overrides=console_overrides,
            forced_console=forced_console,
            mode=mode,
        )
        if on_done:
            on_done(summary)

    Thread(target=_worker, daemon=True).start()
