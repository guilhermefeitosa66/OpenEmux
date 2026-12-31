"""Automatic save history: the last few versions of each game's save (issue 1168).

A game's in-game save -- ``.srm``, ``.sav``, a memory card -- is one file,
and one bad session ruins it. This keeps copies of it: after a session that
changed it, before a launch when it changed outside one, and before anything
OpenEmux does overwrites it (a restore, an import, a save received from
another device). Game details lists the copies and puts one back.

Two kinds of :class:`SaveSet`, the files a copy holds:

* **a game's**: the core saves beside the ROM, same stem then a dot -- the
  rule export (#293), rename (#134) and Share Nearby (#588) already use,
  because ``savefile_directory`` is left at RetroArch's default;
* **a console's shared ones**: memory cards every game of a console writes
  to (:data:`SHARED_SAVE_DIRS`). Restoring one changes every game's saves on
  that card, which is why it is a set of its own.

Each copy is one zip under ``<root>/<CONSOLE>/<set>/``: the files under
``files/`` and a ``copy.json`` manifest -- when, why, the session's length,
which device, a SHA-256 per file and the copy before it. That metadata is
also what a future sync between devices would compare (``content_hash``,
``parent``, ``device``); nothing here syncs.

Pure and widget-free, one test file: the repo's core-module convention. The
caller decides whether history is on and whether the game is running.
"""

import hashlib
import io
import json
import logging
import os
import re
import shutil
import socket
import threading
import time
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from openemux.core import rom_patches
from openemux.core.atomic_write import atomic_write_bytes, atomic_write_stream, atomic_write_text
from openemux.core.paths import PATH_ERRORS
from openemux.core.save_backup import is_battery_save, save_name_matcher
from openemux.core.systems import get_supported_extensions, resolve_system_id

logger = logging.getLogger(__name__)

#: Why a copy was taken. Shown in Game details, so each has a string.
REASON_AFTER_SESSION = "after_session"
REASON_AFTER_NETPLAY = "after_netplay"
REASON_BEFORE_LAUNCH = "before_launch"
REASON_BEFORE_RESTORE = "before_restore"
REASON_BEFORE_IMPORT = "before_import"
#: A save about to be replaced by one from another device; ``label`` names it.
REASON_BEFORE_RECEIVE = "before_receive"
#: A save received from another device that the user chose not to use
#: (issue 1222): kept here so it is never lost; ``label`` names the device.
REASON_RECEIVED_UNUSED = "received_unused"
REASONS = (
    REASON_AFTER_SESSION,
    REASON_AFTER_NETPLAY,
    REASON_BEFORE_LAUNCH,
    REASON_BEFORE_RESTORE,
    REASON_BEFORE_IMPORT,
    REASON_BEFORE_RECEIVE,
    REASON_RECEIVED_UNUSED,
)

#: Copies kept per save set; the oldest go first. Issue 1168, open question 3.
DEFAULT_KEEP = 10
#: Every copy of every game together. Over it, the oldest copies across all
#: games go, but never a set's newest. Issue 1168, open question 3.
DEFAULT_TOTAL_CAP = 500 * 1024 * 1024

#: Bumped when a copy's layout changes in a way an older app cannot read.
FORMAT_VERSION = 1
MANIFEST_NAME = "copy.json"
SET_FILE = "set.json"
FILES_PREFIX = "files/"
COPY_SUFFIX = ".zip"

KIND_GAME = "game"
KIND_SHARED = "shared"

#: Saves every game of a console shares, as folders relative to the ROM's
#: folder (the save directory, since ``savefile_directory`` is left at its
#: default). Dolphin keeps its user folder in the save directory, and the
#: GameCube memory cards under ``User/GC`` -- one card for every game.
#: Issue 1168, open question 1.
#: Azahar keeps an emulated SD card the same way, with every 3DS game's saves
#: and extra data on it (issue 1392). Its ``nand`` folder is the console's own
#: system data and is left alone.
#: pcsx2 keeps the PS2's memory cards under ``pcsx2/memcards``: ``Mcd001.ps2``
#: shared by every game, or one ``<game>.ps2`` each when the core is set to
#: per-content cards; the folder holds both (issue 1415). Its BIOS is in the
#: system folder, not here.
SHARED_SAVE_DIRS = {
    "GC": ("User/GC",),
    # The Wii's saves live in the NAND Dolphin makes under its user folder
    # (issue 1513), one folder per title, never per game file: only the disc
    # games' titles (00010000), not the console's settings, tickets and
    # system titles beside them, which a restore must never roll back.
    "WII": ("User/Wii/title/00010000",),
    "N3DS": ("Azahar/sdmc/Nintendo 3DS",),
    "PS2": ("pcsx2/memcards",),
}
#: On that SD card, under its two id folders: what is installed for a title
#: (an update, extra content), which is no save and can be gigabytes.
_SD_INSTALLED = re.compile(r"[^/]+/[^/]+/title/[^/]+/[^/]+/content/")
#: Files under a shared folder that are not saves: Dolphin reads the IPL
#: (the GameCube BIOS), the DSP dumps and the system fonts from there too.
SHARED_SKIP_NAMES = frozenset({
    "ipl.bin", "dsp_rom.bin", "dsp_coef.bin",
    "font_western.bin", "font_japanese.bin", "font_ansi.bin", "font_sjis.bin",
})

_HASH_CHUNK = 1024 * 1024
_SLUG_UNSAFE = re.compile(r"[^A-Za-z0-9._ -]+")
_SLUG_MAX = 60


def _slug(text):
    cleaned = _SLUG_UNSAFE.sub("_", text).strip(" .") or "save"
    return cleaned[:_SLUG_MAX]


def _digest(text):
    return hashlib.sha1(text.encode("utf-8", PATH_ERRORS), usedforsecurity=False).hexdigest()[:10]


@dataclass(frozen=True)
class SaveSet:
    """The files one history follows, and where each goes back.

    ``directory`` is where the files live. A game's set names each file by
    what follows the stem (``.srm``, ``.data.szsnes``), so a copy restores
    beside the game even after a rename; a shared set names them by their
    path under ``directory``.

    ``cards`` are files of the game's whose name is not its stem's: a
    Dreamcast game's memory card, named after the disc (``T-8101N.A1.bin``,
    issue 1213). A copy names them by their own file name. They are not part
    of the key: the history stays the game's when its card is learned.
    """

    console: str
    kind: str
    directory: Path
    stem: str = ""
    cards: tuple = ()

    @property
    def name(self):
        """What the set is called in a list: the game's file stem, or the folder."""
        return self.stem if self.kind == KIND_GAME else self.directory.as_posix()

    @property
    def key(self):
        """Its folder under the history root: readable, unique per location."""
        if self.kind == KIND_GAME:
            label = _slug(self.stem)
            identity = str(self.directory / self.stem)
        else:
            label = "shared-" + _slug(self.directory.name)
            identity = "shared:" + str(self.directory)
        return f"{self.console}/{label}-{_digest(identity)}"

    def files(self):
        """``{name: path}`` of the set's files on disk right now."""
        if self.kind == KIND_GAME:
            return self._game_files()
        return self._shared_files()

    def _game_files(self):
        found = {}
        try:
            siblings = sorted(self.directory.iterdir())
        except OSError:
            return found
        roms = {ext.lower() for ext in get_supported_extensions(self.console)}
        # Another game whose stem starts with this one's (``Game.Two`` beside
        # ``Game``): its saves are its own, the rule save_set_for_file follows.
        is_own = save_name_matcher(self.stem, siblings, self.console)
        for path in siblings:
            if not is_own(path.name) or path.suffix.lower() in roms:
                continue
            if path.suffix.lower() in (".cue", ".m3u"):
                continue
            if rom_patches.names_a_patch_save(path.name[len(self.stem):]):
                # ``Game.bps.srm``: the patch beside the ROM's (issue 1169).
                continue
            if is_battery_save(path, self.console):
                found[path.name[len(self.stem):]] = path
        # By name: on MSYS2 a listed path and a joined one differ in their
        # separators, so a card already found by its stem never compares equal.
        listed = {path.name for path in found.values()}
        for name in self.cards:
            path = self.directory / name
            if path.is_file() and name not in listed:
                found[name] = path
        return found

    def _shared_files(self):
        found = {}
        if not self.directory.is_dir():
            return found
        for path in sorted(self.directory.rglob("*")):
            if not path.is_file() or path.name.lower() in SHARED_SKIP_NAMES:
                continue
            if path.name.startswith("."):
                continue
            name = path.relative_to(self.directory).as_posix()
            if self.console == "N3DS" and _SD_INSTALLED.match(name):
                continue
            found[name] = path
        return found

    def target(self, name):
        """Where the file called ``name`` in a copy goes back, or ``None``.

        A copy is a file on disk anyone could have edited: a name that climbs
        out of the set's folder, or a game's name with a folder in it, is
        refused rather than written.
        """
        pure = PurePosixPath(name)
        if not name or pure.is_absolute() or ".." in pure.parts or "\\" in name:
            return None
        if self.kind == KIND_GAME:
            if name in self.cards:
                return self.directory / name
            if "/" in name or not name.startswith("."):
                return None
            return self.directory / f"{self.stem}{name}"
        return self.directory.joinpath(*pure.parts)

    def copy_name(self, path):
        """What the file at ``path`` is called in a copy, or ``None``: the
        inverse of :meth:`target`.

        A card goes by its own file name, a game's other save by what follows
        the stem, a shared file by its path under the folder. A file that is
        not the set's to name (another game's, outside the folder) is ``None``.
        """
        path = Path(path)
        if self.kind != KIND_GAME:
            try:
                return path.relative_to(self.directory).as_posix()
            except ValueError:
                return None
        # The stem first: a card under the game's own name is listed as one
        # of its stem saves (see files()).
        if path.name.startswith(f"{self.stem}."):
            return path.name[len(self.stem):]
        if path.name in self.cards:
            return path.name
        return None


def game_save_set(rom_path, console, cards=()):
    """The set of a game's own saves: beside the ROM, under its stem -- a ROM
    patch's whole file name (issue 1169) -- plus ``cards``, its files named
    otherwise (a Dreamcast memory card)."""
    rom_path = Path(rom_path)
    return SaveSet(
        resolve_system_id(console), KIND_GAME, rom_path.parent, rom_patches.save_stem(rom_path), tuple(cards)
    )


def linked_cards(store, rom_path, console):
    """The memory card files ``store`` (a
    :class:`~openemux.core.dreamcast_vmu.VmuCardStore`, or ``None``) links a
    game to: what :func:`game_save_set` takes as ``cards``."""
    return store.save_card_names(rom_path, console) if store is not None else ()


def shared_save_sets(rom_path, console):
    """The console's shared memory cards a game writes to, if it has any."""
    console = resolve_system_id(console)
    base = Path(rom_path).parent
    return [
        SaveSet(console, KIND_SHARED, base / Path(*PurePosixPath(rel).parts))
        for rel in SHARED_SAVE_DIRS.get(console, ())
    ]


def save_sets_for_rom(rom_path, console, cards=()):
    """Every set a session of this game can change: its own, then shared."""
    return [game_save_set(rom_path, console, cards)] + shared_save_sets(rom_path, console)


def save_set_for_file(path, console, cards=None):
    """The game set a save file beside a ROM belongs to, or ``None``.

    For a writer that knows the file, not the game (an import). The owner is
    the ROM beside it whose stem, then a dot, starts the file's name -- the
    longest one, so ``Game 2.srm`` never goes to ``Game``. Failing that, the
    first game ``cards`` (a :class:`~openemux.core.dreamcast_vmu.VmuCardStore`)
    links the file to: a Dreamcast memory card named after the disc.
    """
    path = Path(path)
    console = resolve_system_id(console)
    roms = {ext.lower() for ext in get_supported_extensions(console)}
    best = None
    try:
        siblings = list(path.parent.iterdir())
    except OSError:
        return None
    for sibling in siblings:
        is_patch = rom_patches.is_patch(sibling)
        if sibling == path or not (is_patch or sibling.suffix.lower() in roms):
            continue
        # A ROM patch's saves carry its whole name (issue 1169).
        stem = sibling.name if is_patch else sibling.stem
        if path.name.startswith(f"{stem}.") and (best is None or len(stem) > len(best)):
            best = stem
    if best is None:
        owners = cards.card_owners(path) if cards is not None else []
        if not owners:
            return None
        return SaveSet(console, KIND_GAME, path.parent, rom_patches.save_stem(owners[0]), (path.name,))
    return SaveSet(console, KIND_GAME, path.parent, best)


@dataclass(frozen=True)
class SaveCopy:
    """One copy of a set, as its manifest describes it."""

    id: str
    path: Path
    created: float
    reason: str
    label: str = ""
    session_seconds: float | None = None
    device: str = ""
    content_hash: str = ""
    parent: str = ""
    files: tuple = field(default_factory=tuple)
    size: int = 0

    @property
    def files_size(self):
        """The saves' own size, uncompressed: what the player would restore."""
        return sum(int(entry.get("size") or 0) for entry in self.files)


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(_HASH_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _content_hash(entries):
    """One hash for a set's whole content: its names and their hashes."""
    digest = hashlib.sha256()
    for entry in sorted(entries, key=lambda item: item["name"]):
        digest.update(f"{entry['name']}\0{entry['sha256']}\n".encode("utf-8"))
    return digest.hexdigest()


def describe_files(files):
    """``[{name, size, sha256}]`` for ``{name: path}``; unreadable files left out."""
    entries = []
    for name, path in sorted(files.items()):
        try:
            entries.append({"name": name, "size": path.stat().st_size, "sha256": _sha256(path)})
        except OSError as exc:
            logger.warning("save_history unreadable save: path=%s error=%s", path, exc)
    return entries


class SaveHistory:
    """The copies of every save set, under one folder."""

    def __init__(self, root, keep=DEFAULT_KEEP, total_cap=DEFAULT_TOTAL_CAP,
                 clock=time.time, device=None, cards=None):
        self.root = Path(root)
        #: The Dreamcast card store (issue 1213), or ``None``: what puts a
        #: game's memory card, named after its disc, in the game's set.
        self.cards = cards
        self.keep = max(1, int(keep))
        self.total_cap = int(total_cap)
        self._clock = clock
        self.device = device if device is not None else socket.gethostname()
        # Copies are taken on the launch and after-session workers, the import
        # worker and the main thread: one at a time, or two would both miss
        # the other's copy and prune the same files.
        self._lock = threading.RLock()

    # -- reading -------------------------------------------------------------
    def set_dir(self, save_set):
        return self.root / save_set.key

    def copies(self, save_set):
        """The set's copies, newest first. A copy that cannot be read is skipped."""
        folder = self.set_dir(save_set)
        try:
            paths = [path for path in folder.iterdir() if path.suffix == COPY_SUFFIX]
        except OSError:
            return []
        copies = [copy for copy in map(read_copy, paths) if copy is not None]
        copies.sort(key=lambda copy: (copy.created, copy.path.name), reverse=True)
        return copies

    def newest(self, save_set):
        copies = self.copies(save_set)
        return copies[0] if copies else None

    def find(self, save_set, copy_id):
        for copy in self.copies(save_set):
            if copy.id == copy_id:
                return copy
        return None

    # -- writing -------------------------------------------------------------
    def snapshot(self, save_set, reason, label="", session_seconds=None, force=False,
                 protect=(), replace=None):
        """Copy the set's files now; the new :class:`SaveCopy`, or ``None``.

        ``None`` when the set has no files, or when they are exactly what the
        newest copy holds (unless ``force``): a session that changed nothing
        adds nothing. Any caller may take one -- the game's end, a restore,
        an import, a save arriving from another device -- each with its own
        ``reason`` and, for the last, a ``label`` naming the device.

        ``replace`` (``{name: path}``) puts other files in the copy in place
        of the set's own: a received save kept without being used (issue
        1222) is copied with the rest of the set around it.
        """
        if reason not in REASONS:
            raise ValueError(f"unknown save history reason: {reason}")
        with self._lock:
            return self._snapshot(save_set, reason, label, session_seconds, force, protect, replace)

    def _snapshot(self, save_set, reason, label, session_seconds, force, protect, replace=None):
        files = save_set.files()
        files.update(replace or {})
        entries = describe_files(files)
        if not entries:
            return None
        content_hash = _content_hash(entries)
        newest = self.newest(save_set)
        if newest is not None and newest.content_hash == content_hash and not force:
            return None
        created = float(self._clock())
        copy_id = uuid.uuid4().hex
        manifest = {
            "version": FORMAT_VERSION,
            "id": copy_id,
            "created": datetime.fromtimestamp(created, timezone.utc).isoformat(timespec="microseconds"),
            "created_epoch": created,
            "reason": reason,
            "label": str(label or ""),
            "session_seconds": None if session_seconds is None else float(session_seconds),
            "device": self.device,
            "console": save_set.console,
            "kind": save_set.kind,
            "name": save_set.name,
            "content_hash": content_hash,
            "parent": newest.content_hash if newest is not None else "",
            "files": entries,
        }
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for entry in entries:
                archive.write(files[entry["name"]], FILES_PREFIX + entry["name"])
            archive.writestr(MANIFEST_NAME, json.dumps(manifest, indent=2, sort_keys=True))
        folder = self.set_dir(save_set)
        folder.mkdir(parents=True, exist_ok=True)
        self._write_set_file(save_set)
        stamp = datetime.fromtimestamp(created, timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        path = folder / f"{stamp}-{copy_id[:8]}{COPY_SUFFIX}"
        atomic_write_bytes(path, buffer.getvalue())
        logger.info(
            "save_history copy: set=%s reason=%s files=%d path=%s",
            save_set.key, reason, len(entries), path,
        )
        self.prune(save_set, protect=protect)
        return read_copy(path)

    def _write_set_file(self, save_set):
        target = self.set_dir(save_set) / SET_FILE
        if target.exists():
            return
        atomic_write_text(
            target,
            json.dumps(
                {"version": FORMAT_VERSION, "console": save_set.console,
                 "kind": save_set.kind, "name": save_set.name},
                indent=2, sort_keys=True,
            ),
        )

    def game_set(self, rom_path, console, cards=()):
        """:func:`game_save_set`, with the game's memory card and ``cards``
        (one about to arrive, not linked yet) in it."""
        names = tuple(dict.fromkeys((*linked_cards(self.cards, rom_path, console), *cards)))
        return game_save_set(rom_path, console, names)

    def sets_for_rom(self, rom_path, console):
        """:func:`save_sets_for_rom`, the game's memory card included."""
        return save_sets_for_rom(rom_path, console, linked_cards(self.cards, rom_path, console))

    def snapshot_rom(self, rom_path, console, reason, label="", session_seconds=None):
        """Copy every set a game touches (its own, its console's shared cards)."""
        taken = []
        for save_set in self.sets_for_rom(rom_path, console):
            try:
                copy = self.snapshot(save_set, reason, label=label, session_seconds=session_seconds)
            except (OSError, zipfile.BadZipFile) as exc:
                logger.warning("save_history copy failed: set=%s error=%s", save_set.key, exc)
                continue
            if copy is not None:
                taken.append(copy)
        return taken

    def restore(self, save_set, copy_id):
        """Put a copy's files back; ``{"restored": copy, "backup": copy-or-None}``.

        The current files are copied first ("before restore"), so a restore
        can always be undone by restoring ``backup``. Files the copy does not
        hold are left where they are: a same-stem file is not always a save.
        Raises ``KeyError`` for an unknown copy and ``ValueError`` for one
        whose files cannot go back.
        """
        with self._lock:
            return self._restore(save_set, copy_id)

    def _restore(self, save_set, copy_id):
        copy = self.find(save_set, copy_id)
        if copy is None:
            raise KeyError(copy_id)
        with zipfile.ZipFile(copy.path) as archive:
            members = [
                (info, save_set.target(info.filename[len(FILES_PREFIX):]))
                for info in archive.infolist()
                if info.filename.startswith(FILES_PREFIX) and not info.is_dir()
            ]
            if not members or any(target is None for _info, target in members):
                raise ValueError(f"copy {copy_id} cannot be restored into {save_set.key}")
            # The copy being restored is never the one the backup prunes: the
            # player may want to go back to it after trying another.
            backup = self.snapshot(save_set, REASON_BEFORE_RESTORE, protect=(copy.path,))
            for info, target in members:
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as source:
                    atomic_write_stream(target, source)
        logger.info("save_history restored: set=%s copy=%s", save_set.key, copy_id)
        return {"restored": copy, "backup": backup}

    def move(self, old_set, new_set):
        """Carry a set's history to its new key (a renamed game). True if moved."""
        with self._lock:
            return self._move(old_set, new_set)

    def _move(self, old_set, new_set):
        source = self.set_dir(old_set)
        target = self.set_dir(new_set)
        if source == target or not source.is_dir():
            return False
        target.mkdir(parents=True, exist_ok=True)
        for path in source.iterdir():
            if path.suffix == COPY_SUFFIX and not (target / path.name).exists():
                os.replace(path, target / path.name)
        shutil.rmtree(source, ignore_errors=True)
        (target / SET_FILE).unlink(missing_ok=True)
        self._write_set_file(new_set)
        self.prune(new_set)
        return True

    def move_rom(self, old_path, new_path, console):
        """A renamed game's own history follows it; shared sets stay put."""
        return self.move(game_save_set(old_path, console), game_save_set(new_path, console))

    # -- housekeeping --------------------------------------------------------
    def prune(self, save_set=None, protect=()):
        """Keep :attr:`keep` copies of ``save_set``, then the total under the cap.

        The cap never takes a set's newest copy: the one that matters most
        is the one most recently right. Nor does anything take a path in
        ``protect`` (the copy a restore is putting back). Returns the number
        of copies removed.
        """
        with self._lock:
            return self._prune(save_set, set(protect))

    def _prune(self, save_set, protect):
        removed = 0
        if save_set is not None:
            copies = self.copies(save_set)
            excess = len(copies) - self.keep
            if excess > 0:
                oldest_first = [copy for copy in reversed(copies) if copy.path not in protect]
                for copy in oldest_first[:excess]:
                    removed += _remove(copy.path)
        if self.total_cap <= 0:
            return removed
        every = self._all_copy_files()
        total = sum(size for _folder, _path, size in every)
        if total <= self.total_cap:
            return removed
        newest_of = {}
        for folder, path, _size in every:
            if folder not in newest_of or path.name > newest_of[folder].name:
                newest_of[folder] = path
        for folder, path, size in sorted(every, key=lambda item: item[1].name):
            if total <= self.total_cap:
                break
            if newest_of[folder] == path or path in protect:
                continue
            if _remove(path):
                removed += 1
                total -= size
        return removed

    def _all_copy_files(self):
        """``(set folder, copy path, size)`` for every copy under the root.

        Ordered by file name, which starts with the copy's UTC time.
        """
        found = []
        if not self.root.is_dir():
            return found
        for path in self.root.glob(f"*/*/*{COPY_SUFFIX}"):
            try:
                found.append((path.parent, path, path.stat().st_size))
            except OSError:
                continue
        return found

    def total_size(self):
        return sum(size for _folder, _path, size in self._all_copy_files())


def before_overwrite_hook(history, reason=REASON_BEFORE_IMPORT, label=""):
    """A ``hook(path, console)`` that copies the set a save file belongs to.

    For a writer about to replace save files it knows by path -- an import
    today, a save received from another device later. Each set is copied
    once per hook, however many of its files arrive; a failed copy is logged
    and the write goes ahead, as it would with history off.
    """
    seen = set()

    def hook(path, console):
        save_set = save_set_for_file(path, console, getattr(history, "cards", None))
        if save_set is None or save_set.key in seen:
            return
        seen.add(save_set.key)
        try:
            history.snapshot(save_set, reason, label=label)
        except (OSError, zipfile.BadZipFile) as exc:
            logger.warning("save_history copy failed: set=%s error=%s", save_set.key, exc)

    return hook


def import_hook(config, history):
    """The ``before_overwrite`` hook an import of saves passes on.

    ``None`` with save history off. Every place that imports a backup asks
    here, so none of them can forget to keep a copy first (issues 1168, 1309).
    """
    if not config.get_save_history_enabled():
        return None
    return before_overwrite_hook(history)


def _remove(path):
    try:
        Path(path).unlink()
        return 1
    except OSError as exc:
        logger.warning("save_history prune failed: path=%s error=%s", path, exc)
        return 0


def read_copy(path):
    """The :class:`SaveCopy` a zip describes, or ``None`` if it is not one."""
    path = Path(path)
    try:
        size = path.stat().st_size
        with zipfile.ZipFile(path) as archive:
            data = json.loads(archive.read(MANIFEST_NAME).decode("utf-8"))
        if not isinstance(data, dict) or int(data.get("version", 0)) > FORMAT_VERSION:
            raise ValueError("not a save history copy this app can read")
        session = data.get("session_seconds")
        return SaveCopy(
            id=str(data["id"]),
            path=path,
            created=float(data["created_epoch"]),
            reason=str(data.get("reason") or ""),
            label=str(data.get("label") or ""),
            session_seconds=None if session is None else float(session),
            device=str(data.get("device") or ""),
            content_hash=str(data.get("content_hash") or ""),
            parent=str(data.get("parent") or ""),
            files=tuple(entry for entry in data.get("files") or () if isinstance(entry, dict)),
            size=size,
        )
    except FileNotFoundError:
        # Pruned between the listing and the read: the copy that ends a
        # session prunes on a worker while the window lists the copies.
        return None
    except (OSError, KeyError, TypeError, ValueError, zipfile.BadZipFile) as exc:
        logger.warning("save_history unreadable copy: path=%s error=%s", path, exc)
        return None
