"""Every save state and every screenshot, grouped by game (issue 1133).

What the "Save States" and "Screenshots" pages list. Both kinds of file live
in one folder per console under OpenEmux's own tree and carry the game's
content stem in their name, so a group is ``(console, stem)``, matched to the
library's ROM with that stem when there is one. A group with no ROM is a game
that is gone (deleted, or renamed outside the app): it is still listed, so
its files can be found and cleaned up.

Pure and widget-free, one test file: the repo's core-module convention.
"""

from pathlib import Path

from openemux.core import save_states, screenshots
from openemux.core.systems import SYSTEM_IDS, resolve_system_id

#: The two kinds of capture, and the scope id of each page.
KIND_STATES = "states"
KIND_SCREENSHOTS = "screenshots"


class CaptureGroup:
    """One game's save states or screenshots, newest first."""

    def __init__(self, console, stem, rom, items):
        self.console = console
        self.stem = stem
        #: The library entry, or None when the game is not in the library.
        self.rom = rom
        self.items = list(items)

    @property
    def newest(self):
        return max(item.mtime for item in self.items)

    @property
    def title(self):
        return self.rom.get("name") or self.stem if self.rom else self.stem


def _console_dirs(root):
    """``(console, folder)`` for every console folder under ``root``."""
    root = Path(root)
    try:
        entries = sorted(root.iterdir())
    except OSError:
        return []
    found = []
    for entry in entries:
        console = resolve_system_id(entry.name)
        if console in SYSTEM_IDS and entry.name == console and entry.is_dir():
            found.append((console, entry))
    return found


def _roms_by_stem(roms):
    return {save_states.rom_state_stem(rom["path"]): rom for rom in roms or () if rom.get("path")}


def _roms_by_stem_for(console, roms_for, hidden):
    # Two games can share a stem, and so their captures: the last one takes
    # them, which a hidden game never is.
    return _roms_by_stem(sorted(roms_for(console) or (), key=lambda rom: rom.get("path") not in hidden))


def _listed(stem, items, roms, hidden):
    return bool(items) and (roms.get(stem) or {}).get("path") not in hidden


def _lister(kind, include_auto):
    if kind == KIND_STATES:
        return lambda folder: save_states.list_console_states(folder, include_auto=include_auto)
    return screenshots.list_console


def _groups(root, list_console, roms_for, hidden):
    groups = []
    for console, folder in _console_dirs(root):
        by_stem = list_console(folder)
        if not by_stem:
            continue
        roms = _roms_by_stem_for(console, roms_for, hidden)
        for stem, items in by_stem.items():
            if _listed(stem, items, roms, hidden):
                groups.append(CaptureGroup(console, stem, roms.get(stem), items))
    # Newest game first; the title breaks ties so the order is stable.
    groups.sort(key=lambda group: (-group.newest, group.title.casefold()))
    return groups


def collect(kind, root, roms_for, include_auto=False, hidden=()):
    """Every group of ``kind`` under ``root``, the newest game first.

    ``roms_for(console)`` gives the library's ROM dicts for a console.
    ``include_auto`` lists the automatic save state too (only when Play
    would resume it, as in Game details). A game whose path is in ``hidden``
    is left out with its captures (issue 1459).
    """
    return _groups(root, _lister(kind, include_auto), roms_for, hidden)


def any_present(kind, root, include_auto=False, roms_for=None, hidden=()):
    """Whether anything of ``kind`` exists under ``root``: the sidebar row's test.

    With ``hidden`` (and ``roms_for`` to match a stem to its game), a hidden
    game's captures do not count (issue 1459). It stops at the first one that
    does, rather than building every group the way :func:`collect` does: the
    sidebar asks on every navigation.
    """
    list_console = _lister(kind, include_auto)
    for console, folder in _console_dirs(root):
        by_stem = list_console(folder)
        if not by_stem:
            continue
        if not hidden:
            return True
        roms = _roms_by_stem_for(console, roms_for, hidden)
        if any(_listed(stem, items, roms, hidden) for stem, items in by_stem.items()):
            return True
    return False


def filter_groups(groups, query):
    """The groups whose title holds ``query`` (case-insensitive); all on an empty one."""
    needle = (query or "").strip().casefold()
    if not needle:
        return list(groups)
    return [group for group in groups if needle in group.title.casefold()]
