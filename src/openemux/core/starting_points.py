"""Starting points: a save state pinned under its game with a name (issue 1215).

"Final level", "All items", "Boss rush": a moment worth going back to. A
starting point is a *copy* of a save state, kept in OpenEmux's own folder so
nothing that happens to the slot it came from (a quick save over it, a delete,
"Start fresh") changes it:

    <root>/<CONSOLE>/<id>/meta.json       name, game, core, when
    <root>/<CONSOLE>/<id>/state           the state itself
    <root>/<CONSOLE>/<id>/screenshot.png  its picture, when the state had one

Playing one is a session that never touches the game's real progress: the
state is handed to RetroArch as an *entry state* (``--entryslot``, loaded
before the first frame), and the battery save is a throwaway copy in a sandbox
folder (see :class:`SaveSandbox`).

Pure and widget-free, one test file: the repo's core-module convention.
"""

import hashlib
import json
import logging
import re
import shutil
import time
import uuid
from dataclasses import dataclass, replace
from pathlib import Path

from openemux.core import dreamcast_vmu
from openemux.core.atomic_write import atomic_write_text
from openemux.core.paths import from_stored_path, to_stored_path
from openemux.core.platform import cfg_path
from openemux.core.save_history import game_save_set, linked_cards, shared_save_sets
from openemux.core.save_states import AUTO_SLOT, rom_state_stem
from openemux.core.systems import resolve_system_id

logger = logging.getLogger(__name__)

META_NAME = "meta.json"
STATE_NAME = "state"
THUMBNAIL_NAME = "screenshot.png"
#: The meta file's format, written so a later change can read old ones.
META_VERSION = 1
#: The longest name kept; a longer one is cut, not refused.
MAX_NAME_LENGTH = 80

#: RetroArch's verdict on the entry state, in its own log (``command.c``
#: ``command_event_load_entry_state``, RetroArch 1.10+):
#: ``[State] Loading entry state from "<path>" succeeded.``; before 1.19 the
#: same verdict read ``Found entry state in "<path>" succeeded.``
_ENTRY_RESULT_RE = re.compile(
    r'(?:Loading entry state from|Found entry state in) ".*?" (succeeded|failed)'
)
#: The sandbox's own states folder: a starting point's quick saves land there,
#: never on the user's slots.
SANDBOX_STATES = "states"
ENTRY_LOADED = "loaded"
ENTRY_FAILED = "failed"


@dataclass(frozen=True)
class StartingPoint:
    """One starting point on disk."""

    id: str
    console: str
    rom_path: str
    name: str
    created: float
    folder: Path
    core: str = ""
    core_version: str = ""

    @property
    def state_path(self):
        return self.folder / STATE_NAME

    @property
    def thumbnail(self):
        """The picture, or ``None`` when the state had none."""
        path = self.folder / THUMBNAIL_NAME
        return path if path.is_file() else None


def clean_name(name):
    """``name`` as stored: one line, trimmed, cut to :data:`MAX_NAME_LENGTH`."""
    text = " ".join(str(name or "").split())
    return text[:MAX_NAME_LENGTH].rstrip()


class StartingPointStore:
    """Every starting point, under ``root`` (``~/.openemux/starting-points``)."""

    def __init__(self, root, clock=time.time, new_id=None):
        self.root = Path(root)
        self._clock = clock
        self._new_id = new_id or (lambda: uuid.uuid4().hex)

    # ----- reading ----------------------------------------------------------
    def _read(self, folder, console):
        try:
            data = json.loads((folder / META_NAME).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            logger.debug("starting points: skipping %s: %s", folder, exc)
            return None
        if not isinstance(data, dict) or not data.get("rom") or not (folder / STATE_NAME).is_file():
            return None
        try:
            created = float(data.get("created") or 0)
        except (TypeError, ValueError):
            created = 0.0
        return StartingPoint(
            id=folder.name,
            console=console,
            rom_path=from_stored_path(str(data["rom"])),
            name=clean_name(data.get("name")) or folder.name,
            created=created,
            folder=folder,
            core=str(data.get("core") or ""),
            core_version=str(data.get("core_version") or ""),
        )

    def _folders(self, console=None):
        consoles = [resolve_system_id(console)] if console else None
        if consoles is None:
            try:
                consoles = sorted(entry.name for entry in self.root.iterdir() if entry.is_dir())
            except OSError:
                return
        for name in consoles:
            try:
                folders = sorted(entry for entry in (self.root / name).iterdir() if entry.is_dir())
            except OSError:
                continue
            for folder in folders:
                yield name, folder

    def list_all(self):
        """Every starting point, the newest first."""
        found = [point for point in (self._read(folder, console) for console, folder in self._folders()) if point]
        return sorted(found, key=lambda point: point.created, reverse=True)

    def list_for(self, rom_path, console):
        """The starting points of one game, the oldest first (the order they were made)."""
        rom_path = str(rom_path)
        found = [
            point for point in (self._read(folder, name) for name, folder in self._folders(console))
            if point and point.rom_path == rom_path
        ]
        return sorted(found, key=lambda point: point.created)

    def get(self, console, point_id):
        """The starting point ``point_id`` of ``console``, or ``None``."""
        if not point_id or "/" in point_id or "\\" in point_id or point_id.startswith("."):
            return None
        return self._read(self.root / resolve_system_id(console) / point_id, resolve_system_id(console))

    # ----- writing ----------------------------------------------------------
    def _write_meta(self, point):
        data = {
            "version": META_VERSION,
            "name": point.name,
            "rom": to_stored_path(point.rom_path),
            "created": point.created,
            "core": point.core,
            "core_version": point.core_version,
        }
        atomic_write_text(point.folder / META_NAME, json.dumps(data, indent=2, sort_keys=True) + "\n")

    def create(self, rom_path, console, state_path, name, thumbnail=None, core="", core_version=""):
        """Copy ``state_path`` (and its ``thumbnail``) into a new starting point.

        Raises ``OSError`` when the state can't be copied; nothing is left
        behind then.
        """
        console = resolve_system_id(console)
        folder = self.root / console / self._new_id()
        folder.mkdir(parents=True, exist_ok=False)
        try:
            shutil.copy2(state_path, folder / STATE_NAME)
            if thumbnail is not None and Path(thumbnail).is_file():
                try:
                    shutil.copy2(thumbnail, folder / THUMBNAIL_NAME)
                except OSError as exc:
                    # A starting point without its picture still works.
                    logger.warning("starting point picture not copied: %s: %s", thumbnail, exc)
            point = StartingPoint(
                id=folder.name,
                console=console,
                rom_path=str(rom_path),
                name=clean_name(name) or folder.name,
                created=self._clock(),
                folder=folder,
                core=core or "",
                core_version=core_version or "",
            )
            self._write_meta(point)
        except OSError:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        return point

    def rename(self, point, name):
        """Give ``point`` a new name; the renamed point, or ``None`` for an empty name."""
        name = clean_name(name)
        if not name:
            return None
        renamed = replace(point, name=name)
        self._write_meta(renamed)
        return renamed

    def delete(self, point, remove=None):
        """Remove ``point``'s folder (``remove(path)``, the trash in the app); True when gone."""
        if remove is not None:
            return bool(remove(point.folder))
        try:
            shutil.rmtree(point.folder)
        except OSError as exc:
            logger.warning("starting point not deleted: %s: %s", point.folder, exc)
            return False
        return True

    def repath(self, old_path, new_path):
        """A game was renamed or moved: its starting points follow. Returns how many."""
        old_path, new_path = str(old_path), str(new_path)
        moved = 0
        for point in self.list_all():
            if point.rom_path == old_path:
                self._write_meta(replace(point, rom_path=new_path))
                moved += 1
        return moved

    def forget(self, rom_path, remove=None):
        """A game was deleted: its starting points go too (``remove``, as in
        :meth:`delete`: the trash in the app). Returns how many."""
        rom_path = str(rom_path)
        gone = 0
        for point in self.list_all():
            if point.rom_path == rom_path and self.delete(point, remove=remove):
                gone += 1
        return gone


# ----- launching ------------------------------------------------------------
def entry_state_path(states_dir, rom_path, slot):
    """Where RetroArch looks for the entry state of slot ``slot``.

    ``<states dir>/<stem>.state<slot>.entry`` (``runloop_get_entry_state_path``),
    with the per-core and per-content subfolders off, which a starting-point
    launch makes sure of.
    """
    return Path(states_dir) / f"{rom_state_stem(rom_path)}.state{int(slot)}.entry"


@dataclass(frozen=True)
class EntryLaunch:
    """A launch that starts in a save state: RetroArch's ``--entryslot``.

    RetroArch loads ``<stem>.state<slot>.entry`` before the first frame and,
    when there is none, the slot's own state (RetroArch 1.21+). So:

    * "Load state" from a slot is ``EntryLaunch(slot=N)``: a stale ``.entry``
      file is removed first, and the slot's own state loads.
    * A starting point is ``EntryLaunch(slot=N, state=<its file>,
      sandbox=<folder>)``: its state is staged as the entry file, and the
      session's battery saves *and* save states go to the sandbox, never
      beside the ROM or onto the user's slots.
    * "Load state" from the automatic state is ``EntryLaunch(slot=AUTO_SLOT)``:
      no entry slot, the automatic state is loaded whatever "Resume where I
      left off" says.

    ``slot`` is the one the launch starts on anyway (RetroArch makes the entry
    slot the current one), so quick saves land where they always do.
    """

    slot: int = 0
    state: Path | None = None
    sandbox: Path | None = None
    hardcore_off: bool = False
    #: Play with this core instead of the game's (a starting point made with it).
    core_filename: str | None = None

    @property
    def uses_entry_slot(self):
        """Does this launch pass ``--entryslot``? Not for the automatic state."""
        return self.slot != AUTO_SLOT

    def states_dir(self, default):
        """Where this launch's save states go: the sandbox's, or ``default``."""
        if self.sandbox is None:
            return Path(default)
        return Path(self.sandbox) / SANDBOX_STATES

    def stage(self, states_dir, rom_path):
        """Put the entry file in place, or clear a stale one. Raises ``OSError``.

        ``states_dir`` is the launch's, from :meth:`states_dir`.
        """
        if not self.uses_entry_slot:
            return None
        path = entry_state_path(states_dir, rom_path, self.slot)
        if self.state is None:
            path.unlink(missing_ok=True)
            return None
        Path(states_dir).mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self.state, path)
        return path

    def overrides(self):
        """The keys of a starting-point session; none for a plain slot launch."""
        if self.sandbox is None:
            if not self.uses_entry_slot:
                # "Load state > Automatic": loaded even with resume off.
                return {"savestate_auto_load": '"true"'}
            return {}
        sandbox = cfg_path(self.sandbox)
        return {
            # A quick save in the session lands in the sandbox too: on the
            # real folder it would overwrite the user's own slot.
            "savestate_directory": f'"{cfg_path(self.states_dir(None))}"',
            # The battery save goes to the sandbox, wherever the user's
            # retroarch.cfg would put it.
            "savefile_directory": f'"{sandbox}"',
            "savefiles_in_content_dir": '"false"',
            "sort_savefiles_enable": '"false"',
            "sort_savefiles_by_content_enable": '"false"',
            # The entry file is where entry_state_path says.
            "savestates_in_content_dir": '"false"',
            "sort_savestates_enable": '"false"',
            "sort_savestates_by_content_enable": '"false"',
            # "Continue playing" keeps resuming the user's own game.
            "savestate_auto_save": '"false"',
            "savestate_auto_load": '"false"',
        }


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 16), b""):
            digest.update(block)
    return digest.hexdigest()


def _hashes(directory):
    """``{relative path: sha256}`` of every file under ``directory``.

    The staged entry file is left out: it is OpenEmux's, not the session's.
    """
    found = {}
    directory = Path(directory)
    # A folder that is gone or unreadable simply yields nothing.
    for path in sorted(directory.rglob("*")):
        if path.is_file() and not path.name.endswith(".entry"):
            try:
                found[path.relative_to(directory).as_posix()] = _sha256(path)
            except OSError:
                continue
    return found


class SaveSandbox:
    """The battery-save folder of one starting-point session.

    RetroArch is pointed at it (``savefile_directory``) instead of the folder
    beside the ROM, and its save states go to a folder inside it. The game's
    real saves are copied in (its own, and the console's shared memory cards
    under the same relative path), so a game that reads its save at boot
    finds it, and nothing is ever copied back: whatever the session writes
    goes when the sandbox does.
    """

    def __init__(self, directory):
        self.directory = Path(directory)
        self._baseline = {}

    def prepare(self, rom_path, console, cards=None):
        """Create the folder and copy the game's battery saves in. Returns the names copied.

        ``cards`` (a :class:`~openemux.core.dreamcast_vmu.VmuCardStore`) adds
        the game's memory card, under its own name: Flycast looks for it by
        that name in the save folder (issue 1307).
        """
        if self.directory.exists():
            shutil.rmtree(self.directory, ignore_errors=True)
        self.directory.mkdir(parents=True)
        # The name RetroArch keys saves on, as states: a ROM patch's is its
        # whole file name, "Hack.bps" (issue 1315).
        stem = rom_state_stem(rom_path)
        copied = []
        save_set = game_save_set(rom_path, console, linked_cards(cards, rom_path, console))
        for name, path in sorted(save_set.files().items()):
            target = self.directory / (name if name in save_set.cards else f"{stem}{name}")
            try:
                shutil.copy2(path, target)
            except OSError as exc:
                logger.warning("starting point: save not copied into the sandbox: %s: %s", path, exc)
                continue
            copied.append(target.name)
        base = Path(rom_path).parent
        if resolve_system_id(console) == dreamcast_vmu.CONSOLE:
            copied += self._copy_cards(base, copied)
        for save_set in shared_save_sets(rom_path, console):
            # Shared sets are folders under the ROM's (the save directory).
            relative = save_set.directory.relative_to(base)
            for name, path in sorted(save_set.files().items()):
                target = self.directory / relative / name
                try:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(path, target)
                except OSError as exc:
                    logger.warning("starting point: shared save not copied into the sandbox: %s: %s", path, exc)
                    continue
                copied.append((relative / name).as_posix())
        self._baseline = _hashes(self.directory)
        return copied

    def _copy_cards(self, folder, copied):
        """Copy in the other Dreamcast cards beside the game (issue 1307).

        Flycast opens the card named after the disc's product id, which
        OpenEmux cannot read: a card the game was never seen to use (saved
        outside OpenEmux, copied in by hand) is not linked to it. So the
        sandbox holds every card a launch beside the ROM would find; they are
        only copies, and none goes back. Returns the names copied.
        """
        names = []
        try:
            entries = sorted(folder.iterdir())
        except OSError as exc:
            logger.warning("starting point: memory cards not listed: %s: %s", folder, exc)
            return names
        for path in entries:
            if not dreamcast_vmu.is_card_name(path.name) or path.name in copied or not path.is_file():
                continue
            try:
                shutil.copy2(path, self.directory / path.name)
            except OSError as exc:
                logger.warning("starting point: card not copied into the sandbox: %s: %s", path, exc)
                continue
            names.append(path.name)
        return names

    def changed(self):
        """Did the session write a save that differs from what it was given?"""
        return _hashes(self.directory) != self._baseline

    def discard(self):
        shutil.rmtree(self.directory, ignore_errors=True)


def entry_state_result(text):
    """RetroArch's verdict on the entry state in ``text``, a launch log.

    :data:`ENTRY_LOADED`, :data:`ENTRY_FAILED`, or ``None`` when the log has
    no such line (yet, or a RetroArch that doesn't know entry states).
    """
    match = _ENTRY_RESULT_RE.search(text or "")
    if match is None:
        return None
    return ENTRY_LOADED if match.group(1) == "succeeded" else ENTRY_FAILED


def read_entry_state_result(log_path):
    """:func:`entry_state_result` for a log file; ``None`` when it can't be read."""
    if not log_path:
        return None
    try:
        text = Path(log_path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    return entry_state_result(text)
