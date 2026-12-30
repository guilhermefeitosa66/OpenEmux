"""Browsing and deleting RetroArch save states (issue #73).

The launcher points ``savestate_directory`` at OpenEmux's own per-console
tree (``~/.openemux/states/<CONSOLE>/``), so managing states is plain
filesystem work over files RetroArch names after the content file:

    <rom-stem>.state      slot 0
    <rom-stem>.state<N>   slot N (1..)
    <rom-stem>.state.auto the automatic state -- not a user slot, ignored
    <...>.png             companion screenshot, when thumbnails are enabled

Pure and widget-free, one test file: the repo's core-module convention.
"""

import logging
import re
from pathlib import Path

from openemux.core.rom_patches import save_stem

logger = logging.getLogger(__name__)

_STATE_SUFFIX_RE = re.compile(r"^\.state(\d*)$")

#: The slot number a ``SaveState`` for the automatic state carries (issue
#: 1133): not a user slot, so it sorts apart from them.
AUTO_SLOT = -1


class SaveState:
    """One state file on disk: slot, timestamps, optional screenshot."""

    def __init__(self, path, slot, mtime, thumbnail=None):
        self.path = Path(path)
        self.slot = int(slot)
        self.mtime = mtime
        self.thumbnail = Path(thumbnail) if thumbnail else None


def rom_state_stem(rom_path):
    """The basename RetroArch keys a ROM's states on: the content file stem.

    A ROM patch's is its whole file name (issue 1169): it is launched
    through a file named that way, so its states never mix with its base
    ROM's (see :func:`openemux.core.rom_patches.save_stem`).
    """
    return save_stem(rom_path)


def _slot_for(path):
    match = _STATE_SUFFIX_RE.match(path.suffix)
    if match is None:
        return None
    return int(match.group(1)) if match.group(1) else 0


def _entries(directory):
    """List a directory, or nothing when it cannot be listed.

    A subdirectory the user cannot read, or one removed between the is_dir()
    check and the listing, used to raise straight out of the states context
    menu and the hot-apply poll (issue #234).
    """
    try:
        return list(directory.iterdir())
    except OSError as exc:
        logger.debug("save states: cannot list %s: %s", directory, exc)
        return []


def _is_dir(path):
    """``path.is_dir()``, False when it cannot be checked.

    Before Python 3.13, Path.is_dir() raises any OSError other than "no such
    file" (a permission error, a file removed mid-scan) instead of answering.
    """
    try:
        return path.is_dir()
    except OSError:
        return False


def _scan_dirs(directory):
    """The console directory and each per-core subdirectory under it."""
    return [directory] + [entry for entry in _entries(directory) if _is_dir(entry)]


def list_states(states_dir, rom_path):
    """Every user slot saved for ``rom_path``, sorted by slot number.

    RetroArch with ``sort_savestates_enable`` on files each state into a
    per-core subdirectory (``SFC/Snes9x/…``) rather than the console dir
    itself, so the immediate subdirectories are scanned too. When the same
    slot exists in more than one place (two cores saved it), the newest file
    wins -- it is the one the user just made.
    """
    directory = Path(states_dir)
    if not directory.is_dir():
        return []
    stem = rom_state_stem(rom_path)
    by_slot = {}
    for scan_dir in _scan_dirs(directory):
        for path in _entries(scan_dir):
            if not path.is_file() or path.stem != stem:
                continue
            slot = _slot_for(path)
            if slot is None:  # .state.auto, .png companions, unrelated files
                continue
            try:
                mtime = path.stat().st_mtime
            except OSError:
                continue
            current = by_slot.get(slot)
            if current is not None and current.mtime >= mtime:
                continue
            thumbnail = path.with_name(path.name + ".png")
            by_slot[slot] = SaveState(
                path,
                slot,
                mtime,
                thumbnail=thumbnail if thumbnail.is_file() else None,
            )
    return sorted(by_slot.values(), key=lambda state: state.slot)


def has_auto_state(states_dir, rom_path):
    """Whether RetroArch left a ``.state.auto`` for ``rom_path`` (issue 910).

    The file ``savestate_auto_save`` writes on exit, in the console directory
    or a per-core subdirectory, like the numbered slots.
    """
    return auto_state_path(states_dir, rom_path) is not None


def auto_state_path(states_dir, rom_path):
    """The ``.state.auto`` of ``rom_path``, or ``None`` (see :func:`has_auto_state`)."""
    directory = Path(states_dir)
    if not directory.is_dir():
        return None
    name = f"{rom_state_stem(rom_path)}.state.auto"
    for scan_dir in _scan_dirs(directory):
        candidate = scan_dir / name
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


#: Added to a held automatic state's name (see :func:`hold_auto_state`). Not
#: a state-family name, so nothing lists, loads or renames it while held.
HELD_SUFFIX = ".held"


def _with_thumbnail(path):
    """``path`` and its ``.png`` companion, the pair a state is made of."""
    path = Path(path)
    return [path, path.with_name(path.name + ".png")]


def _held_auto_states(states_dir, rom_path):
    """The automatic states set aside for ``rom_path``, wherever they are."""
    directory = Path(states_dir)
    if not _is_dir(directory):
        return []
    name = f"{rom_state_stem(rom_path)}.state.auto{HELD_SUFFIX}"
    held = []
    for scan_dir in _scan_dirs(directory):
        candidate = scan_dir / name
        try:
            if candidate.is_file():
                held.append(candidate)
        except OSError:
            continue
    return held


def _drop_auto_state(states_dir, rom_path):
    """Delete ``rom_path``'s automatic state and its thumbnail, if any."""
    current = auto_state_path(states_dir, rom_path)
    if current is None:
        return True
    gone = True
    for path in _with_thumbnail(current):
        if path.is_file():
            gone = _unlink(path) and gone
    return gone


def _mtime(path):
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None


def recover_held_auto_state(states_dir, rom_path):
    """Settle a hold no session will release: the app was killed mid-game.

    Called before every launch of the game but a relaunch. Of the held state
    and the automatic state there now -- the dead session's, or one a later
    "Resume" session saved -- the newer is the game's latest progress, and
    is the one kept as its automatic state; the older goes. Returns False
    when something could not be removed or moved back.
    """
    recovered = True
    for held in _held_auto_states(states_dir, rom_path):
        current = auto_state_path(states_dir, rom_path)
        held_mtime = _mtime(held)
        current_mtime = _mtime(current) if current is not None else None
        if current_mtime is not None and (held_mtime is None or current_mtime >= held_mtime):
            for path in _with_thumbnail(held.with_name(held.name[: -len(HELD_SUFFIX)])):
                path = path.with_name(path.name + HELD_SUFFIX)
                if path.is_file():
                    recovered = _unlink(path) and recovered
        else:
            recovered = release_auto_state(states_dir, rom_path) and recovered
    return recovered


def hold_auto_state(states_dir, rom_path):
    """Set ``rom_path``'s automatic state aside for one session (issue 1530).

    A session can save an automatic state on exit only to carry the game
    across a relaunch, with "Resume where I left off" off: the state the
    user has from before (it is listed with their saves) must not be
    overwritten by that. It is renamed with :data:`HELD_SUFFIX`, thumbnail
    and all, until :func:`release_auto_state` puts it back.

    Returns False when the state could not be moved, or a held one is still
    there (see :func:`recover_held_auto_state`), so the caller does not let
    a session overwrite it.
    """
    if _held_auto_states(states_dir, rom_path):
        return False
    current = auto_state_path(states_dir, rom_path)
    if current is None:
        return True
    try:
        for path in _with_thumbnail(current):
            if path.is_file():
                path.rename(path.with_name(path.name + HELD_SUFFIX))
    except OSError as exc:
        logger.warning("automatic state not set aside: path=%s error=%s", current, exc)
        return False
    return True


def release_auto_state(states_dir, rom_path):
    """End :func:`hold_auto_state`: the session's state goes, the user's comes back.

    Returns False when something could not be removed or moved back.
    """
    released = _drop_auto_state(states_dir, rom_path)
    for held in _held_auto_states(states_dir, rom_path):
        state = held.with_name(held.name[: -len(HELD_SUFFIX)])
        for target in _with_thumbnail(state):
            path = target.with_name(target.name + HELD_SUFFIX)
            if not path.is_file():
                continue
            try:
                path.rename(target)
            except OSError as exc:
                logger.warning("automatic state not put back: path=%s error=%s", path, exc)
                released = False
    return released


def stems_with_states(states_dir):
    """Every content stem that has at least one user slot in ``states_dir``.

    One listing of the console directory and its per-core subdirectories,
    for a whole library at once: asking ``list_states`` per game walks the
    same directories once per game, which a filter count over a console of
    a few hundred games cannot afford (issue 957).
    """
    directory = Path(states_dir)
    if not directory.is_dir():
        return set()
    stems = set()
    for scan_dir in _scan_dirs(directory):
        for path in _entries(scan_dir):
            if _slot_for(path) is not None:
                stems.add(path.stem)
    return stems


def slot_entries(states_dir, rom_path, max_slot=9):
    """``(slot, mtime-or-None)`` for every slot up to ``max_slot``.

    The context menu's "load state" list wants the full slot range with the
    empty ones visible (shown as "empty"), so absence is data here, not an
    omission.
    """
    by_slot = {state.slot: state.mtime for state in list_states(states_dir, rom_path)}
    return [(slot, by_slot.get(slot)) for slot in range(max_slot + 1)]


#: What may follow the stem in a state-family filename: ``.state``,
#: ``.state<N>``, ``.state.auto``, each optionally with a ``.png`` thumbnail,
#: and a held automatic state's ``.held`` (issue 1530).
_STATE_FAMILY_RE = re.compile(r"^\.state(?:\d*|\.auto)(?:\.png)?(?:\.held)?$")


def rename_states(states_dir, old_stem, new_stem):
    """Move every state file keyed on ``old_stem`` to ``new_stem`` (#134).

    Covers slot files, the automatic state and their thumbnails, in the
    console dir and each immediate per-core subdirectory (the
    ``sort_savestates_enable`` layout). A move that would overwrite an
    existing target is skipped and logged -- same refuse-don't-overwrite
    rule as the ROM rename itself. Returns how many files moved.
    """
    directory = Path(states_dir)
    if old_stem == new_stem or not directory.is_dir():
        return 0
    moved = 0
    for scan_dir in _scan_dirs(directory):
        for path in sorted(_entries(scan_dir)):
            if not path.is_file() or not path.name.startswith(old_stem):
                continue
            remainder = path.name[len(old_stem):]
            # The remainder check is what keeps "Mega Man X2.state" safe
            # while "Mega Man X" is being renamed.
            if not _STATE_FAMILY_RE.match(remainder):
                continue
            target = path.with_name(f"{new_stem}{remainder}")
            if target.exists():
                logger.warning(
                    "save state rename skipped, target exists: %s -> %s", path, target
                )
                continue
            try:
                path.rename(target)
                moved += 1
            except OSError as exc:
                logger.warning("save state rename failed: path=%s error=%s", path, exc)
    if moved:
        logger.info(
            "save states renamed: dir=%s old=%s new=%s files=%d",
            directory, old_stem, new_stem, moved,
        )
    return moved


def _unlink(path):
    try:
        Path(path).unlink()
        return True
    except OSError as exc:
        logger.warning("save state delete failed: path=%s error=%s", path, exc)
        return False


def delete_state(state, remove=None):
    """Remove one state and its screenshot; True when the state file went.

    ``remove`` is how each file goes: deleted for good by default, or the
    trash the app's own Delete uses (issue 1133).
    """
    remove = remove or _unlink
    removed = bool(remove(state.path))
    if removed and state.thumbnail is not None and state.thumbnail.is_file():
        remove(state.thumbnail)
    return removed


def list_console_states(states_dir, include_auto=False):
    """``{stem: [states, newest first]}`` for every game in one console's folder.

    The Save States page's listing (issue 1133): one walk of the folder and
    its per-core subdirectories for all its games. With ``include_auto`` the
    automatic state is listed too, as slot :data:`AUTO_SLOT`. When the same
    slot exists twice (two cores saved it), the newest wins, as in
    :func:`list_states`.
    """
    directory = Path(states_dir)
    if not _is_dir(directory):
        return {}
    found = {}
    for scan_dir in _scan_dirs(directory):
        for path in _entries(scan_dir):
            if path.name.endswith(".state.auto"):
                if not include_auto:
                    continue
                stem, slot = path.name[: -len(".state.auto")], AUTO_SLOT
            else:
                slot = _slot_for(path)
                if slot is None:
                    continue
                stem = path.stem
            try:
                if not path.is_file():
                    continue
                mtime = path.stat().st_mtime
            except OSError:
                continue
            slots = found.setdefault(stem, {})
            current = slots.get(slot)
            if current is not None and current.mtime >= mtime:
                continue
            thumbnail = path.with_name(path.name + ".png")
            slots[slot] = SaveState(
                path, slot, mtime, thumbnail=thumbnail if thumbnail.is_file() else None
            )
    return {
        stem: sorted(slots.values(), key=lambda state: (state.mtime, state.slot), reverse=True)
        for stem, slots in found.items()
    }
