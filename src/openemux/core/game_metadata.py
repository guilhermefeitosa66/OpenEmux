"""What the user knows about each game beyond its file (issue 1023).

Version, region, developer, the ROM hack a file is... none of it belongs in
the file name, and a ROM entry is rebuilt from the filesystem on every scan,
so it lives here: one JSON file keyed by ROM path, like the play history.

The file is the user's own local game database, documented in
``docs/game-metadata.md``: plain JSON they can read, back up and edit. Every
field is optional and a missing one means "empty"; nothing here is required
for a game to show up.

ScreenScraper fills it in (``core/metadata_lookup.py``), but only where the
user left a field empty: a value they typed is never overwritten unless they
ask for it ("Look up again", after confirming).

Deliberately tolerant, like the other side stores: a file that cannot be read
is kept aside and the library opens with no metadata rather than an error.
"""

import json
import logging
import threading
from pathlib import Path

from openemux.core.atomic_write import atomic_write_text
from openemux.core.library_search import fold
from openemux.core.paths import from_stored_path, store_path, with_stored_keys
from openemux.core.state_recovery import quarantine_state_file

logger = logging.getLogger(__name__)

#: The editable fields, in the order the dialog shows them, with their group.
#: ``title`` is the display name: the dialog edits it through the existing
#: rename, so it is never stored here.
GROUP_GAME = "game"
GROUP_RELEASE = "release"
GROUP_HACK = "hack"
GROUP_NOTES = "notes"

FIELD_GROUPS = (
    ("subtitle", GROUP_GAME),
    ("genre", GROUP_GAME),
    ("series", GROUP_GAME),
    ("players", GROUP_GAME),
    ("version", GROUP_RELEASE),
    ("region", GROUP_RELEASE),
    ("languages", GROUP_RELEASE),
    ("developer", GROUP_RELEASE),
    ("publisher", GROUP_RELEASE),
    ("release_date", GROUP_RELEASE),
    ("product_code", GROUP_RELEASE),
    ("base_game", GROUP_HACK),
    ("hack_author", GROUP_HACK),
    ("hack_version", GROUP_HACK),
    ("base_rom_version", GROUP_HACK),
    ("notes", GROUP_NOTES),
)

#: Every stored field key, in order.
FIELDS = tuple(name for name, _group in FIELD_GROUPS)

#: The fields the Table view can show as a column: all but the notes, which
#: are free text and would not fit a column.
TABLE_FIELDS = tuple(name for name in FIELDS if name != "notes")

#: The fields the bulk editor sets across many games (issue 1029): the same
#: as the Table's. Notes are one game's own free text.
BULK_FIELDS = TABLE_FIELDS

#: Where each lookup's outcome is recorded, beside the fields.
LOOKUP_KEY = "_lookup"
LOOKUP_FOUND = "found"
LOOKUP_NOT_FOUND = "not_found"
LOOKUP_ERROR = "error"
LOOKUP_STATUSES = (LOOKUP_FOUND, LOOKUP_NOT_FOUND, LOOKUP_ERROR)
LOOKUP_BY_CHECKSUM = "checksum"
LOOKUP_BY_NAME = "name"
LOOKUP_BY = (LOOKUP_BY_CHECKSUM, LOOKUP_BY_NAME)

#: A field is a line of text; the notes may be a few paragraphs. The caps keep
#: a hand-edited or shared file from growing without bound (a Share manifest
#: is limited to 1 MB).
MAX_FIELD_LENGTH = 512
MAX_NOTES_LENGTH = 4000

DEFAULT_METADATA_FILE = store_path("game_metadata")


def clean_value(field, value):
    """``value`` as it may be stored for ``field``: a stripped, capped string.

    Anything that is not text (a number in a hand-edited file) is written the
    way it reads; None and empty mean "no value" and come back as "".
    """
    if value is None:
        return ""
    text = value if isinstance(value, str) else str(value)
    text = text.strip()
    limit = MAX_NOTES_LENGTH if field == "notes" else MAX_FIELD_LENGTH
    return text[:limit]


def clean_fields(fields):
    """The known, non-empty fields of ``fields``, cleaned. Never raises."""
    if not isinstance(fields, dict):
        return {}
    cleaned = {}
    for field in FIELDS:
        if field in fields and not isinstance(fields[field], (dict, list)):
            value = clean_value(field, fields[field])
            if value:
                cleaned[field] = value
    return cleaned


def _clean_lookup(value):
    if not isinstance(value, dict) or value.get("status") not in LOOKUP_STATUSES:
        return None
    lookup = {"status": value["status"]}
    if value.get("by") in LOOKUP_BY:
        lookup["by"] = value["by"]
    if isinstance(value.get("at"), str):
        lookup["at"] = value["at"][:40]
    return lookup


class MetadataStore:
    """Per-game metadata, persisted as JSON. Safe to use from two threads:
    the lookup writes from a worker while the UI reads."""

    def __init__(self, metadata_file=DEFAULT_METADATA_FILE):
        self.metadata_file = Path(metadata_file)
        self._lock = threading.RLock()
        self._entries = self._load()
        #: Paths renamed or deleted while the app runs: a lookup that started
        #: before must not write its answer back under them.
        self._gone = set()
        #: Bumped on every change, so a page can tell it must redraw.
        self.revision = 0

    # -- persistence -------------------------------------------------------
    def _load(self):
        try:
            with open(self.metadata_file, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            if not isinstance(data, dict):
                raise ValueError(f"not an object: {type(data).__name__}")
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            # The only copy of what the user typed: keep it aside.
            quarantine_state_file(self.metadata_file, exc)
            return {}
        entries = {}
        for path, raw in data.items():
            if not isinstance(raw, dict):
                continue
            entry = clean_fields(raw)
            lookup = _clean_lookup(raw.get(LOOKUP_KEY))
            if lookup:
                entry[LOOKUP_KEY] = lookup
            if entry:
                entries[from_stored_path(str(path))] = entry
        return entries

    def save(self):
        with self._lock:
            text = json.dumps(with_stored_keys(self._entries), indent=2, sort_keys=True)
        try:
            atomic_write_text(self.metadata_file, text)
        except OSError as exc:
            logger.info("game metadata not saved: %s", exc)

    def _changed(self):
        self.revision += 1
        self.save()

    # -- queries -----------------------------------------------------------
    def get(self, rom_path):
        """The fields of a game (a copy, without the lookup record)."""
        with self._lock:
            entry = self._entries.get(str(rom_path)) or {}
            return {k: v for k, v in entry.items() if k != LOOKUP_KEY}

    def value(self, rom_path, field):
        with self._lock:
            entry = self._entries.get(str(rom_path))
            return entry.get(field, "") if entry else ""

    def lookup(self, rom_path):
        """The last lookup's record (``status``, ``by``, ``at``), or None."""
        with self._lock:
            entry = self._entries.get(str(rom_path))
            record = entry.get(LOOKUP_KEY) if entry else None
            return dict(record) if record else None

    def search_text(self, rom_path):
        """Every value of a game folded for search, one space apart."""
        with self._lock:
            entry = self._entries.get(str(rom_path))
            if not entry:
                return ""
            return fold(" ".join(entry[f] for f in FIELDS if f in entry))

    def __contains__(self, rom_path):
        with self._lock:
            return str(rom_path) in self._entries

    # -- updates -----------------------------------------------------------
    def set_fields(self, rom_path, fields):
        """Replace a game's fields with ``fields`` (what the dialog saves).

        The lookup record is kept; a field left empty is removed.
        """
        key = str(rom_path)
        cleaned = clean_fields(fields)
        with self._lock:
            self._gone.discard(key)
            lookup = (self._entries.get(key) or {}).get(LOOKUP_KEY)
            if lookup:
                cleaned[LOOKUP_KEY] = lookup
            if cleaned:
                self._entries[key] = cleaned
            elif self._entries.pop(key, None) is None:
                return
            self._changed()

    def snapshot(self, paths):
        """``{path: fields}`` of ``paths`` as they are now (the undo of a batch)."""
        return {str(path): self.get(path) for path in paths}

    def set_many(self, fields_by_path):
        """Replace the fields of many games in one save (the bulk editor).

        Like :meth:`set_fields` for each game, lookup records kept, but one
        write and one revision for the whole batch. A game renamed or deleted
        since the batch was planned is skipped. Returns the paths written.
        """
        written = []
        with self._lock:
            for path, fields in fields_by_path.items():
                key = str(path)
                if key in self._gone:
                    continue
                cleaned = clean_fields(fields)
                lookup = (self._entries.get(key) or {}).get(LOOKUP_KEY)
                if lookup:
                    cleaned[LOOKUP_KEY] = lookup
                if cleaned:
                    self._entries[key] = cleaned
                elif self._entries.pop(key, None) is None:
                    continue
                written.append(key)
            if written:
                self._changed()
        return written

    def merge_lookup(self, rom_path, fields, lookup=None, overwrite=False):
        """Fold a lookup's answer into a game; returns the fields it changed.

        Only empty fields are filled, unless ``overwrite`` (the user asked to
        look up again and confirmed). ``lookup`` is the record to keep.
        """
        key = str(rom_path)
        incoming = clean_fields(fields)
        record = _clean_lookup(lookup)
        with self._lock:
            if key in self._gone:
                return []
            entry = dict(self._entries.get(key) or {})
            changed = [
                field
                for field, value in incoming.items()
                if entry.get(field) != value and (overwrite or not entry.get(field))
            ]
            for field in changed:
                entry[field] = incoming[field]
            if record:
                entry[LOOKUP_KEY] = record
            if not changed and not record:
                return []
            self._entries[key] = entry
            self._changed()
        return changed

    def repath(self, old_path, new_path):
        """Follow a renamed ROM, so its metadata is not orphaned."""
        with self._lock:
            self._gone.add(str(old_path))
            self._gone.discard(str(new_path))
            entry = self._entries.pop(str(old_path), None)
            if entry is None:
                return
            self._entries[str(new_path)] = entry
            self._changed()

    def forget(self, rom_path):
        """Drop a game's metadata (the file was deleted)."""
        with self._lock:
            self._gone.add(str(rom_path))
            if self._entries.pop(str(rom_path), None) is None:
                return
            self._changed()
