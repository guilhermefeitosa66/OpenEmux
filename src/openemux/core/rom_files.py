"""What OpenEmux knows about each game's file, in one store (issue 1272).

``rom_files.json`` maps a game's path to one section per reader:

* ``identity`` -- the checksums the dump check compares (issue 1211, see
  :class:`openemux.core.identity.IdentityCache`), for every game;
* ``fingerprint`` -- what finds a game again after it moved in the file
  manager (issue 1209, see :class:`openemux.core.game_relink.FingerprintStore`),
  for the games holding the user's own data.

Each section carries its own stamp, the size and ``mtime_ns`` of the files it
was read from: a section whose stamp no longer holds is read again, and one
that does is never re-read. Both used to be files of their own
(``rom_identity.json``, ``rom_fingerprints.json``); the first load moves them
in, and deletes them once the new file is written.

The sections are kept as the readers wrote them: each reader checks its own
values. Nothing is read before the first use: building the store (the window does,
on the main thread) costs nothing, and the first reader is a worker. Tolerant
like the other small stores: a file that does not parse is quarantined and the
store starts empty, which only means files are read again. Widget-free, one
test file.
"""

import json
import logging
import threading
from pathlib import Path

from openemux.core.atomic_write import atomic_write_text
from openemux.core.paths import STORE_FILENAMES, from_stored_path, store_path, to_stored_path
from openemux.core.state_recovery import quarantine_state_file

logger = logging.getLogger(__name__)

IDENTITY = "identity"
FINGERPRINT = "fingerprint"
SECTIONS = (IDENTITY, FINGERPRINT)

#: The store each section came from before issue 1272, by its store name.
LEGACY_STORES = {IDENTITY: "rom_identity", FINGERPRINT: "rom_fingerprints"}


def _read_object(path):
    """The JSON object in ``path``: None when there is no file, {} when it
    does not parse (and it is quarantined)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("not an object")
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        quarantine_state_file(path, exc)
        return {}
    return data


class RomFileStore:
    """``{path: {section: value}}``, saved as ``rom_files.json``. Thread-safe."""

    def __init__(self, store_file=None):
        self.store_file = Path(store_file) if store_file else store_path("rom_files")
        self._lock = threading.RLock()
        self._save_lock = threading.Lock()
        self._loaded = None

    @property
    def _entries(self):
        """Every entry, read (and the old files migrated) on first use."""
        with self._lock:
            if self._loaded is None:
                self._loaded = {}
                try:
                    self._loaded = self._load()
                except BaseException:
                    # Never left as the empty placeholder: a later save
                    # would write it over the real file.
                    self._loaded = None
                    raise
            return self._loaded

    def legacy_file(self, section):
        """Where ``section`` was kept before: beside this store."""
        return self.store_file.with_name(STORE_FILENAMES[LEGACY_STORES[section]])

    def _load(self):
        data = _read_object(self.store_file)
        if data is None:
            return self._migrate()
        return self._entries_from(data)

    @staticmethod
    def _entries_from(data):
        entries = {}
        for key, value in data.items():
            if not isinstance(value, dict):
                continue
            sections = {name: item for name, item in value.items() if name in SECTIONS}
            if sections:
                entries[from_stored_path(str(key))] = sections
        return entries

    def _migrate(self):
        """The two old files, moved in: written here, then deleted."""
        entries = {}
        moved = []
        for section in SECTIONS:
            legacy = self.legacy_file(section)
            data = _read_object(legacy)
            if data is None:
                continue
            moved.append(legacy)
            for key, value in data.items():
                entries.setdefault(from_stored_path(str(key)), {})[section] = value
        if not moved:
            return entries
        # Under the store's lock, which every other reader waits on: written
        # straight away, not through save(), whose lock a thread may hold
        # while it waits for this one.
        if self._write_text(self._payload(entries)):
            for legacy in moved:
                try:
                    legacy.unlink(missing_ok=True)
                except OSError as exc:
                    # Harmless: this file is read from now on, never the old one.
                    logger.info("old rom file not removed: %s: %s", legacy.name, exc)
            logger.info("rom files migrated: games=%d from=%s", len(entries), [p.name for p in moved])
        return entries

    @staticmethod
    def _payload(entries):
        payload = {to_stored_path(path): sections for path, sections in entries.items()}
        return json.dumps(payload, sort_keys=True)

    def _write_text(self, text):
        """Write ``text`` as the store; False when it could not be."""
        try:
            atomic_write_text(self.store_file, text, durable=False)
        except OSError as exc:
            logger.info("rom files not saved: %s", exc)
            return False
        return True

    def save(self):
        # Loaded first, then the snapshot taken and written under a lock of
        # its own, so two threads saving at once (the dump check's pass and a
        # relink) never land an older snapshot after a newer one.
        entries = self._entries
        with self._save_lock:
            with self._lock:
                text = self._payload(entries)
            self._write_text(text)

    # ----- one section --------------------------------------------------------
    def get(self, path, section):
        """A copy of ``path``'s ``section``, or None."""
        with self._lock:
            value = self._entries.get(str(path), {}).get(section)
            return _copy(value)

    def put(self, path, section, value, save=True):
        with self._lock:
            self._entries.setdefault(str(path), {})[section] = _copy(value)
        if save:
            self.save()

    def update(self, path, section, change, save=True):
        """Replace ``path``'s ``section`` with ``change(current)`` in one
        step under the lock; ``change`` returning None leaves it as it is.
        Returns whether it changed."""
        with self._lock:
            sections = self._entries.get(str(path))
            if sections is None or section not in sections:
                return False
            value = change(_copy(sections[section]))
            if value is None:
                return False
            sections[section] = _copy(value)
        if save:
            self.save()
        return True

    def drop(self, path, section, save=True):
        """Forget ``path``'s ``section``; returns whether there was one."""
        with self._lock:
            sections = self._entries.get(str(path))
            if sections is None or section not in sections:
                return False
            del sections[section]
            if not sections:
                del self._entries[str(path)]
        if save:
            self.save()
        return True

    def move(self, old_path, new_path, section, value=None, save=True):
        """Carry ``old_path``'s ``section`` to ``new_path`` (replaced by
        ``value`` when given); returns whether there was one to carry."""
        with self._lock:
            sections = self._entries.get(str(old_path))
            if sections is None or section not in sections:
                return False
            moved = sections.pop(section)
            if not sections:
                del self._entries[str(old_path)]
            self._entries.setdefault(str(new_path), {})[section] = _copy(value) if value is not None else moved
        if save:
            self.save()
        return True

    def section(self, section):
        """``{path: value}`` of every game that has ``section``, copied."""
        with self._lock:
            return {
                path: _copy(sections[section])
                for path, sections in self._entries.items()
                if section in sections
            }

    def replace_section(self, section, values):
        """Make ``values`` (``{path: value}``) the whole of ``section``.

        Saves only when something changed; returns whether it did.
        """
        values = {str(path): _copy(value) for path, value in values.items()}
        with self._lock:
            current = {path: sections[section] for path, sections in self._entries.items() if section in sections}
            if current == values:
                return False
            for path in current:
                if path not in values:
                    sections = self._entries[path]
                    del sections[section]
                    if not sections:
                        del self._entries[path]
            for path, value in values.items():
                self._entries.setdefault(path, {})[section] = value
        self.save()
        return True


def _copy(value):
    """A copy deep enough that a caller's edit never reaches the store."""
    return json.loads(json.dumps(value)) if isinstance(value, (dict, list)) else value


_SHARED = {}
_SHARED_LOCK = threading.Lock()


def store_for(store_file=None):
    """The one :class:`RomFileStore` of ``store_file``: the dump check and the
    relink share it, so neither writes over what the other wrote."""
    path = Path(store_file) if store_file else store_path("rom_files")
    key = str(path.absolute())
    with _SHARED_LOCK:
        store = _SHARED.get(key)
        if store is None:
            store = _SHARED[key] = RomFileStore(path)
        return store


def forget_stores():
    """Drop the shared stores (tests, or a new config directory)."""
    with _SHARED_LOCK:
        _SHARED.clear()
