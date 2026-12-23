"""Which folder of the ROM root holds which console (issue 1147).

OpenEmux used to know a console folder only when it was spelled exactly like
the internal id (``SFC``, ``A2600``): a muOS ``SNES`` folder, an ES-DE
``megadrive`` or a ``Genesis`` someone named by hand were ignored, and the app
made 93 empty folders of its own next to them. This module is the one answer
to "where does console X live" and "which console is folder Y", read by the
scanner, the art and BIOS lookups, the importers and Share nearby.

A folder one level below the ROM root belongs to a console, in this order:

1. the user said so (``library.folders`` in the config: a rename, or an
   unrecognised folder assigned in Settings);
2. its name is the console's id or one of its aliases, in any letter case and
   spacing (:data:`~openemux.core.systems.FOLDER_ALIASES`);
3. the user marked it "not a console folder" (``library.ignored_folders``):
   never scanned;
4. it was inferred from its files earlier (``library.detected_folders``);
5. it is inferred from its files now: only extensions exactly one console
   uses vote, and the winner needs 90% of the votes;
6. otherwise it is unassigned, listed in Settings and never scanned.

A console may have several folders; all are scanned. Its *primary* folder is
where new files go -- the first one the user named, else the one named after
the id, else the first alias folder, else the first detected one -- and when
the console has no folder at all yet, ``<roms>/<first configured name or
ID>``, which is created only when something is written into it.
"""

import logging
import os
import threading
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from openemux.core.dir_walk import relative_to_base, walk_files
from openemux.core.systems import FOLDER_ALIASES, SYSTEM_IDS, console_sort_key, resolve_system_id

logger = logging.getLogger(__name__)

#: Subfolders of a console folder that hold the app's own files, never games.
RESERVED_SUBFOLDERS = ("covers", "labels", "bios")

#: How many files inference looks at before it decides (a big disc folder
#: must not stall a scan).
INFERENCE_FILE_LIMIT = 2000

#: The share of the votes the winning console needs.
INFERENCE_SHARE = 0.9

HOW_USER = "user"
HOW_ID = "id"
HOW_ALIAS = "alias"
HOW_DETECTED = "detected"

_DROPPED_CHARS = str.maketrans("", "", " -_.'’")


def normalize_folder_name(name):
    """``name`` in the form the alias table is written in.

    Unicode-normalised (NFKC), casefolded, with spaces, dashes, underscores,
    dots and apostrophes removed: ``Super Nintendo``, ``super_nintendo`` and
    ``SUPER-NINTENDO`` are all ``supernintendo``.
    """
    return unicodedata.normalize("NFKC", str(name)).casefold().translate(_DROPPED_CHARS)


def _build_alias_index():
    index = {}
    for console, aliases in FOLDER_ALIASES.items():
        for alias in (console, *aliases):
            index.setdefault(normalize_folder_name(alias), console)
    return index


_ALIAS_INDEX = _build_alias_index()


def console_for_folder_name(name):
    """The console a folder called ``name`` is, by name alone; or ``None``."""
    return _ALIAS_INDEX.get(normalize_folder_name(name))


def is_reserved_subfolder(name):
    return str(name).casefold() in RESERVED_SUBFOLDERS


def _detect_candidates(path):
    # Imported here: the importer resolves its target folders through this
    # module, so a top-level import would be a cycle.
    from openemux.core.rom_importer import detect_console

    return detect_console(path)


def is_library_backup(path):
    """Whether ``path`` has the name of a library backup (issue 1461): a zip
    full of ROMs that is itself no game."""
    name = Path(path).name
    return name.startswith("openemux-library-") and name.endswith(".zip")


def iter_console_files(folder, limit=None):
    """The files of a console folder, skipping ``covers/``, ``labels/`` and ``bios/``.

    The skipped names are matched on the path *below* ``folder``: a ROM root
    that itself sits under a folder called ``bios`` or ``Covers`` is not
    skipped whole (the scanner used to test the absolute path).
    """
    folder = Path(folder)
    count = 0
    for file in walk_files(folder):
        try:
            parts = file.relative_to(folder).parts[:-1]
        except ValueError:  # pragma: no cover - walk_files yields under folder
            continue
        if any(is_reserved_subfolder(part) for part in parts) or is_library_backup(file):
            continue
        yield file
        count += 1
        if limit is not None and count >= limit:
            return


def infer_folder_console(folder):
    """``(console, candidates)`` for a folder whose name says nothing.

    Only files whose extension one console alone uses vote (a ``.zip`` votes
    with what it holds). The console is inferred when it has at least
    :data:`INFERENCE_SHARE` of the votes; otherwise ``console`` is ``None`` and
    ``candidates`` lists the consoles the files could belong to, most likely
    first, for the user to choose from. A folder of ``.bin``/``.cue``/``.iso``
    files only is never guessed.
    """
    votes = Counter()
    maybe = Counter()
    # How high detection ranked each console (its curated "most likely
    # first"), so a tie is not broken by the list order of the consoles.
    rank = {}
    for file in iter_console_files(folder, limit=INFERENCE_FILE_LIMIT):
        candidates = _detect_candidates(file)
        if len(candidates) == 1:
            votes[candidates[0]] += 1
        for position, console in enumerate(candidates):
            maybe[console] += 1
            rank[console] = min(rank.get(console, position), position)
    if votes:
        console, count = votes.most_common(1)[0]
        if count / sum(votes.values()) >= INFERENCE_SHARE:
            return console, [console]
    ranked = sorted(
        maybe,
        key=lambda console: (-votes[console], -maybe[console], rank[console], console_sort_key(console)),
    )
    return None, ranked


@dataclass
class ConsoleFolder:
    """One folder below the ROM root, and what the layout made of it."""

    name: str
    path: Path
    console: str = None
    how: str = None
    candidates: list = field(default_factory=list)


def _clean_names(values):
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, (list, tuple)):
        return []
    return [str(value) for value in values if isinstance(value, str) and value]


def normalize_folder_config(folders=None, detected=None, ignored=None):
    """The three layout settings, coerced into shape (bad entries dropped)."""
    clean_folders = {}
    if isinstance(folders, dict):
        for console, names in folders.items():
            system_id = resolve_system_id(console)
            names = _clean_names(names)
            if system_id in SYSTEM_IDS and names:
                clean_folders.setdefault(system_id, [])
                for name in names:
                    if name not in clean_folders[system_id]:
                        clean_folders[system_id].append(name)
    clean_detected = {}
    if isinstance(detected, dict):
        for name, console in detected.items():
            system_id = resolve_system_id(console) if isinstance(console, str) else None
            if isinstance(name, str) and name and system_id in SYSTEM_IDS:
                clean_detected[name] = system_id
    clean_ignored = []
    for name in _clean_names(ignored):
        if name not in clean_ignored:
            clean_ignored.append(name)
    return clean_folders, clean_detected, clean_ignored


def _lookup(name, table):
    """``table[name]``, or the entry whose key matches ``name`` ignoring case."""
    if name in table:
        return table[name]
    folded = name.casefold()
    for key, value in table.items():
        if key.casefold() == folded:
            return value
    return None


class LibraryLayout:
    """A snapshot of the ROM root: every folder and the console it holds."""

    def __init__(self, roms_dir, folders=None, detected=None, ignored=None, infer=True):
        self.roms_dir = Path(roms_dir)
        self.folders_config, self.detected_config, self.ignored_config = normalize_folder_config(
            folders, detected, ignored
        )
        self.entries = []
        self.unassigned = []
        self.ignored = []
        self.new_detections = {}
        explicit = {}
        for console, names in self.folders_config.items():
            for name in names:
                explicit.setdefault(name, console)
        ignored_set = {name.casefold() for name in self.ignored_config}
        for name in self._list_root():
            path = self.roms_dir / name
            console = _lookup(name, explicit)
            if console is not None:
                self.entries.append(ConsoleFolder(name, path, console, HOW_USER))
                continue
            console = console_for_folder_name(name)
            if console is not None:
                how = HOW_ID if name.casefold() == console.casefold() else HOW_ALIAS
                self.entries.append(ConsoleFolder(name, path, console, how))
                continue
            if name.casefold() in ignored_set:
                self.ignored.append(ConsoleFolder(name, path))
                continue
            console = _lookup(name, self.detected_config)
            candidates = [console] if console else []
            if console is None and infer:
                console, candidates = infer_folder_console(path)
                if console is not None:
                    self.new_detections[name] = console
            if console is not None:
                self.entries.append(ConsoleFolder(name, path, console, HOW_DETECTED, candidates))
            else:
                self.unassigned.append(ConsoleFolder(name, path, None, None, candidates))
        self._by_console = {}
        for entry in self.entries:
            self._by_console.setdefault(entry.console, []).append(entry)
        for console, entries in self._by_console.items():
            entries.sort(key=lambda entry: self._rank(console, entry))
        self._by_name = {entry.name: entry for entry in self.entries}

    def _list_root(self):
        names = []
        try:
            with os.scandir(self.roms_dir) as listing:
                for item in listing:
                    if item.name.startswith(".") or is_reserved_subfolder(item.name):
                        continue
                    try:
                        if not item.is_dir():
                            continue
                    except OSError:  # pragma: no cover - a vanished entry mid-listing
                        continue
                    names.append(item.name)
        except OSError:
            return []
        return sorted(names, key=lambda name: (name.casefold(), name))

    def _rank(self, console, entry):
        configured = self.folders_config.get(console, [])
        if entry.how == HOW_USER:
            position = next(
                (index for index, name in enumerate(configured) if name.casefold() == entry.name.casefold()),
                len(configured),
            )
            return (0, position, "")
        order = {HOW_ID: 1, HOW_ALIAS: 2, HOW_DETECTED: 3}[entry.how]
        return (order, 0, entry.name.casefold())

    def consoles(self):
        """The consoles that have at least one folder, in ``SYSTEM_IDS`` order."""
        return [console for console in SYSTEM_IDS if console in self._by_console]

    def entries_for(self, console):
        return list(self._by_console.get(resolve_system_id(console), []))

    def folders(self, console):
        """Every existing folder of ``console``, the primary first."""
        return [entry.path for entry in self.entries_for(console)]

    def primary(self, console):
        """Where new files for ``console`` go; it may not exist yet."""
        system_id = resolve_system_id(console)
        entries = self._by_console.get(system_id)
        if entries:
            return entries[0].path
        configured = self.folders_config.get(system_id)
        return self.roms_dir / (configured[0] if configured else system_id)

    def entry(self, name):
        return self._by_name.get(name)

    def console_of_name(self, name):
        entry = self._by_name.get(name)
        return entry.console if entry else None

    def console_of_path(self, path):
        """The console of a path inside the ROM root, by its first folder."""
        relative = relative_to_base(path, self.roms_dir)
        if relative is None or len(relative.parts) < 2:
            return None
        return self.console_of_name(relative.parts[0])

    def all_names(self):
        """Every folder name below the root: assigned, unassigned and ignored."""
        return [entry.name for entry in (*self.entries, *self.unassigned, *self.ignored)]


# The registry: what each ROM root is configured with, and the last layout
# built for it. Modules that only know the ROM root (the art lookups, the
# scanner, Share nearby) resolve through it; ConfigManager keeps it current.
_LOCK = threading.Lock()
_CONFIG = {}
_CACHE = {}
_NO_CONFIG = ({}, {}, [])


def _key(roms_dir):
    return os.path.normpath(os.fspath(Path(roms_dir).expanduser()))


def configure(roms_dir, folders=None, detected=None, ignored=None):
    """Record the layout settings of a ROM root (and drop its cached layout)."""
    key = _key(roms_dir)
    with _LOCK:
        _CONFIG[key] = normalize_folder_config(folders, detected, ignored)
        _CACHE.pop(key, None)


def forget(roms_dir=None):
    """Drop the cached layout of one ROM root, or of all of them."""
    with _LOCK:
        if roms_dir is None:
            _CACHE.clear()
        else:
            _CACHE.pop(_key(roms_dir), None)


def _root_stamp(key):
    try:
        return os.stat(key).st_mtime_ns
    except OSError:
        return None


def layout_for(roms_dir, refresh=False):
    """The layout of ``roms_dir``, rebuilt when its root listing changed.

    The root's mtime moves when a folder is added, removed or renamed in it,
    which is everything the name rules read. What inference reads (the files
    inside an unknown folder) does not move it: the library scan asks with
    ``refresh=True``.
    """
    key = _key(roms_dir)
    stamp = _root_stamp(key)
    with _LOCK:
        config = _CONFIG.get(key, _NO_CONFIG)
        cached = _CACHE.get(key)
        if not refresh and cached is not None and cached[0] == stamp and cached[1] is config:
            return cached[2]
    # Inference opens up to thousands of files per unknown folder: only the
    # library scan (``refresh``) pays for it, on its own thread. Other
    # rebuilds -- from a card, a tooltip, the main thread -- keep what the
    # last scan saw of the folders still unassigned.
    layout = LibraryLayout(key, *config, infer=refresh)
    if not refresh and cached is not None:
        known = {entry.name: entry.candidates for entry in cached[2].unassigned}
        for entry in layout.unassigned:
            entry.candidates = entry.candidates or known.get(entry.name, [])
    with _LOCK:
        if _CONFIG.get(key, _NO_CONFIG) is config:
            _CACHE[key] = (stamp, config, layout)
    return layout


def console_dirs(roms_dir, console):
    """Every existing folder of ``console`` under ``roms_dir``, primary first."""
    return layout_for(roms_dir).folders(console)


def bios_dir(roms_dir, console):
    """The ``bios/`` of ``console``: the first of its folders that has one,
    else the primary's (not created)."""
    for folder in console_dirs(roms_dir, console):
        if (folder / "bios").is_dir():
            return folder / "bios"
    return console_dir(roms_dir, console) / "bios"


def console_dir(roms_dir, console):
    """The primary folder of ``console`` under ``roms_dir`` (not created)."""
    return layout_for(roms_dir).primary(console)


def ensure_console_dir(roms_dir, console, sub=None):
    """The primary folder of ``console`` (or its ``sub`` folder), created now.

    Every entry point that opens or writes into a console folder goes through
    this, so "Open folder" and "Import BIOS" work on a console that has no
    folder yet, and nothing is created before it is needed.
    """
    target = console_dir(roms_dir, console)
    if sub:
        target = target / sub
    existed = target.is_dir()
    target.mkdir(parents=True, exist_ok=True)
    if not existed:
        forget(roms_dir)
    return target


def console_of_path(roms_dir, path):
    """The console a path inside ``roms_dir`` belongs to, or ``None``."""
    return layout_for(roms_dir).console_of_path(path)
