"""What the user knows about each game beyond its file (issue 1023).

Version, region, developer, the ROM hack a file is... none of it belongs in
the file name, and a ROM entry is rebuilt from the filesystem on every scan,
so it lives here: one JSON file keyed by ROM path, like the play history.

The file is the user's own local game database, documented in
``docs/game-metadata.md``: plain JSON they can read, back up and edit. Every
field is optional and a missing one means "empty"; nothing here is required
for a game to show up.

A lookup fills it in (``core/metadata_lookup.py``, from the sources of
``core/metadata_sources/``), but only where the user left a field empty: a
value they typed is never overwritten unless they ask for it ("Look up
again", after confirming). Beside the fields, each entry keeps what the app
itself learned (issue 1217): ``_lookup``, each source's last answer;
``_ids``, the sources' own ids for the game; ``_sources``, which source
filled each field that still holds its value.

Deliberately tolerant, like the other side stores: a file that cannot be read
is kept aside and the library opens with no metadata rather than an error.
"""

import json
import logging
import threading
import time
from pathlib import Path

from openemux.core.arcade import set_title
from openemux.core import play_status
from openemux.core.atomic_write import atomic_write_text
from openemux.core.library_search import fold
from openemux.core.paths import from_stored_path, store_path, with_stored_keys
from openemux.core.rom_naming import is_hack_version
from openemux.core.state_recovery import quarantine_state_file

logger = logging.getLogger(__name__)

#: The editable fields, in the order the dialog shows them, with their group.
#: ``title`` is the display title (issue 1082): stored apart from the file
#: name, which it never changes; empty means the file name. ``rating`` is the
#: user's own score, ``"1"`` to ``"5"``. ``rom_hack`` is ``"1"`` for a game the
#: user marked as a ROM hack (issue 1086): the switch of the details' ROM hack
#: row, which also decides where a version read from the file name goes.
#: ``status`` is the play status (issue 1171), one of
#: :data:`openemux.core.play_status.STATUSES`.
GROUP_TITLE = "title"
GROUP_GAME = "game"
GROUP_RELEASE = "release"
GROUP_HACK = "hack"
GROUP_PERSONAL = "personal"

FIELD_GROUPS = (
    ("title", GROUP_TITLE),
    ("subtitle", GROUP_TITLE),
    ("genre", GROUP_GAME),
    ("series", GROUP_GAME),
    ("players", GROUP_GAME),
    ("developer", GROUP_GAME),
    ("publisher", GROUP_GAME),
    ("version", GROUP_RELEASE),
    ("region", GROUP_RELEASE),
    ("languages", GROUP_RELEASE),
    ("release_date", GROUP_RELEASE),
    ("product_code", GROUP_RELEASE),
    ("rom_hack", GROUP_HACK),
    # The hack first, then what it is based on (issue 1086).
    ("hack_author", GROUP_HACK),
    ("hack_version", GROUP_HACK),
    ("base_game", GROUP_HACK),
    ("base_rom_version", GROUP_HACK),
    ("rating", GROUP_PERSONAL),
    ("status", GROUP_PERSONAL),
    ("notes", GROUP_PERSONAL),
)

#: Every stored field key, in order.
FIELDS = tuple(name for name, _group in FIELD_GROUPS)

#: The fields filled in by hand for a ROM hack, in order (``rom_hack`` is the
#: switch that shows them).
HACK_FIELDS = tuple(
    name for name, group in FIELD_GROUPS if group == GROUP_HACK and name != "rom_hack"
)

#: The fields the Table view can show as a column, in the order its columns
#: go: all but the notes, which are free text and would not fit a column, the
#: title, which the Title column already shows, and the ROM hack flag, which
#: only says whether the hack fields apply. The order is the Table's own, kept
#: when issue 1086 regrouped the fields of the details.
TABLE_FIELDS = (
    "rating",
    "status",
    "subtitle",
    "genre",
    "series",
    "players",
    "version",
    "region",
    "languages",
    "developer",
    "publisher",
    "release_date",
    "product_code",
    "base_game",
    "hack_author",
    "hack_version",
    "base_rom_version",
)

#: The fields the bulk editor sets across many games (issue 1029): the same
#: as the Table's. Notes are one game's own free text, and so is its title.
BULK_FIELDS = TABLE_FIELDS

#: The ratings a game can have, lowest first. Empty means unrated.
RATINGS = ("1", "2", "3", "4", "5")

#: Fields left out of the search text: a rating of "4" would match every
#: game whose name has a 4 in it, and a status is stored as an id, not the
#: words the user reads.
UNSEARCHED_FIELDS = ("rating", "rom_hack", "status")

#: Where each lookup's outcome is recorded, beside the fields:
#: ``{source id: {"status", "by", "at"}}`` (issue 1217). A record from
#: before then is one source's, flat, and was ScreenScraper's.
LOOKUP_KEY = "_lookup"
#: The sources' own ids for the game, ``{source id: id}`` (issue 1217).
IDS_KEY = "_ids"
#: Which source filled each field still holding its value, ``{field: source
#: id}`` (issue 1217). A field the user edits is theirs again.
SOURCES_KEY = "_sources"
#: The app's own records, kept apart from the fields.
PRIVATE_KEYS = (LOOKUP_KEY, IDS_KEY, SOURCES_KEY)
#: The source of a flat record from before issue 1217.
LEGACY_LOOKUP_SOURCE = "screenscraper"
LOOKUP_FOUND = "found"
LOOKUP_NOT_FOUND = "not_found"
LOOKUP_ERROR = "error"
LOOKUP_STATUSES = (LOOKUP_FOUND, LOOKUP_NOT_FOUND, LOOKUP_ERROR)
LOOKUP_BY_ID = "id"
LOOKUP_BY_CHECKSUM = "checksum"
LOOKUP_BY_NAME = "name"
LOOKUP_BY = (LOOKUP_BY_ID, LOOKUP_BY_CHECKSUM, LOOKUP_BY_NAME)
#: A source id or a source's id for a game: short plain text.
MAX_ID_LENGTH = 64

#: Who set the play status and when (issue 1171), beside the fields:
#: ``{"by": "user" | "play" | "retroachievements", "at": "2026-12-07"}``. A
#: suggestion may only replace a status that was itself suggested.
STATUS_KEY = "_status"

#: ``"1"`` on a game the user hid from the library (issue 1459), absent on
#: every other. One of the user's personal values, but not one of ``FIELDS``:
#: no form, Table column, bulk edit, lookup or Share nearby transfer reads or
#: writes it, only :meth:`MetadataStore.set_hidden`.
HIDDEN_KEY = "hidden"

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
    if field == "rating":
        return text if text in RATINGS else ""
    if field in ("rom_hack", HIDDEN_KEY):
        return "1" if text.lower() in ("1", "true", "yes") else ""
    if field == "status":
        return play_status.clean(text)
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


def default_name(rom):
    """The name a game is shown under when nobody gave it a title: an arcade
    set's title from the shipped list (issue 1142), else ``rom["name"]``."""
    if not isinstance(rom, dict):
        return ""
    return set_title(rom) or rom.get("name", "")


def display_title(rom, store=None):
    """The name a game is shown under: its stored title, else
    :func:`default_name`.

    ``rom["name"]`` itself never changes with it: artwork files, caches and
    side stores are keyed by the name (issue 1082).
    """
    name = default_name(rom)
    if store is None or not isinstance(rom, dict):
        return name
    return store.value(rom.get("path", ""), "title") or name


def is_rom_hack(fields):
    """Whether ``fields`` describe a ROM hack: the flag, or any hack field
    filled in (data saved before issue 1086 has no flag)."""
    fields = fields or {}
    return fields.get("rom_hack") == "1" or any(fields.get(name) for name in HACK_FIELDS)


def route_hack_version(fields, hack):
    """``fields`` with the version moved to Hack version for a ROM hack.

    A version read off a hack's file name or found by a lookup is the hack's
    own (``v1.2``), not the original game's revision (issue 1086). A Hack
    version already present wins. Returns a new dict.
    """
    fields = dict(fields or {})
    if not (hack or fields.get("rom_hack") == "1"):
        return fields
    version = fields.get("version", "")
    if not is_hack_version(version):
        # "Rev 1" is the original game's revision even in a hack's name.
        return fields
    del fields["version"]
    if not fields.get("hack_version"):
        fields["hack_version"] = version
    return fields


def rating_stars(rating):
    """A rating as five stars, ``"4"`` -> ``"★★★★☆"``; empty when unrated."""
    if rating not in RATINGS:
        return ""
    filled = int(rating)
    return "★" * filled + "☆" * (len(RATINGS) - filled)


def _clean_record(value):
    """One source's lookup record (``status``, ``by``, ``at``), or None."""
    if not isinstance(value, dict) or value.get("status") not in LOOKUP_STATUSES:
        return None
    lookup = {"status": value["status"]}
    if value.get("by") in LOOKUP_BY:
        lookup["by"] = value["by"]
    if isinstance(value.get("at"), str):
        lookup["at"] = value["at"][:40]
    return lookup


def _clean_key(value):
    text = str(value).strip() if isinstance(value, (str, int)) else ""
    return text if text and len(text) <= MAX_ID_LENGTH and "\n" not in text else ""


def _clean_lookup(value):
    """``{source id: record}`` from a stored ``_lookup``, or None.

    A flat record from before issue 1217 is ScreenScraper's.
    """
    if not isinstance(value, dict):
        return None
    if "status" in value:
        record = _clean_record(value)
        return {LEGACY_LOOKUP_SOURCE: record} if record else None
    lookups = {}
    for source, record in value.items():
        source, record = _clean_key(source), _clean_record(record)
        if source and record:
            lookups[source] = record
    return lookups or None


def _clean_ids(value):
    """``{source id: id}`` from a stored ``_ids``, or None."""
    if not isinstance(value, dict):
        return None
    ids = {}
    for source, game_id in value.items():
        source, game_id = _clean_key(source), _clean_key(game_id)
        if source and game_id:
            ids[source] = game_id
    return ids or None


def _clean_sources(value, entry):
    """``{field: source id}`` for the fields ``entry`` holds, or None."""
    if not isinstance(value, dict):
        return None
    sources = {}
    for field, source in value.items():
        source = _clean_key(source)
        if field in FIELDS and entry.get(field) and source:
            sources[field] = source
    return sources or None


def _private(entry):
    """The app's own records of an entry (``_lookup``, ``_ids``, ``_sources``)."""
    return {key: entry[key] for key in PRIVATE_KEYS if key in entry}


def _set_private(entry, key, value):
    if value:
        entry[key] = value
    else:
        entry.pop(key, None)


def _drop_sources(entry, fields):
    """The user changed ``fields``: they are no source's any more."""
    sources = dict(entry.get(SOURCES_KEY) or {})
    for field in fields:
        sources.pop(field, None)
    _set_private(entry, SOURCES_KEY, sources)


def _fold_record(entry, record, changed):
    """Keep a lookup's ``record`` on ``entry``: each source's outcome, the ids
    it found, and the source of each field in ``changed``.

    ``record`` is ``{"sources": {source: {status, by, at}}, "ids": {...},
    "fields": {field: source}}`` (:func:`metadata_lookup.fetch_fields`). A
    flat one-source record (``status``, ``by``, ``at``) is ScreenScraper's.
    Returns whether anything was kept.
    """
    if not isinstance(record, dict):
        return False
    lookups = _clean_lookup(record.get("sources") if "sources" in record else record)
    if lookups:
        entry[LOOKUP_KEY] = {**(entry.get(LOOKUP_KEY) or {}), **lookups}
    raw_ids = record.get("ids") if isinstance(record.get("ids"), dict) else {}
    ids = _clean_ids(raw_ids)
    if ids:
        entry[IDS_KEY] = {**(entry.get(IDS_KEY) or {}), **ids}
    # An empty id is a source saying the one kept is stale: it is dropped.
    stale = [_clean_key(source) for source, game_id in raw_ids.items() if game_id == ""]
    kept_ids = dict(entry.get(IDS_KEY) or {})
    dropped = [source for source in stale if kept_ids.pop(source, None) is not None]
    if dropped:
        _set_private(entry, IDS_KEY, kept_ids)
    by_field = record.get("fields") if isinstance(record.get("fields"), dict) else {}
    sources = dict(entry.get(SOURCES_KEY) or {})
    for field in changed:
        source = _clean_key(by_field.get(field, ""))
        if source:
            sources[field] = source
    _set_private(entry, SOURCES_KEY, _clean_sources(sources, entry))
    return bool(lookups or ids or dropped)


def _clean_status_record(value):
    if not isinstance(value, dict) or value.get("by") not in play_status.SOURCES:
        return None
    record = {"by": value["by"]}
    if isinstance(value.get("at"), str):
        record["at"] = value["at"][:40]
    return record


def _follow_status(entry, old_status, record):
    """Keep ``entry``'s status record in step with its status.

    ``old_status`` is the status before the change. An unchanged status keeps
    its record, a new one gets ``record``, and no status has no record.
    """
    status = entry.get("status", "")
    if not status:
        entry.pop(STATUS_KEY, None)
    elif status != old_status:
        entry[STATUS_KEY] = record


class MetadataStore:
    """Per-game metadata, persisted as JSON. Safe to use from two threads:
    the lookup writes from a worker while the UI reads."""

    def __init__(self, metadata_file=DEFAULT_METADATA_FILE, clock=time.time):
        self.metadata_file = Path(metadata_file)
        self._clock = clock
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
            _set_private(entry, LOOKUP_KEY, _clean_lookup(raw.get(LOOKUP_KEY)))
            _set_private(entry, IDS_KEY, _clean_ids(raw.get(IDS_KEY)))
            _set_private(entry, SOURCES_KEY, _clean_sources(raw.get(SOURCES_KEY), entry))
            record = _clean_status_record(raw.get(STATUS_KEY))
            if record and entry.get("status"):
                entry[STATUS_KEY] = record
            if clean_value(HIDDEN_KEY, raw.get(HIDDEN_KEY)):
                entry[HIDDEN_KEY] = "1"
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
        """The fields of a game (a copy, without the app's own records)."""
        with self._lock:
            entry = self._entries.get(str(rom_path)) or {}
            return {k: v for k, v in entry.items() if k in FIELDS}

    def value(self, rom_path, field):
        with self._lock:
            entry = self._entries.get(str(rom_path))
            return entry.get(field, "") if entry else ""

    def title(self, rom_path):
        """The display title the user gave a game, or "" (issue 1082)."""
        return self.value(rom_path, "title")

    def lookup(self, rom_path):
        """Each source's last lookup, ``{source id: {status, by, at}}``, or
        None for a game never looked up."""
        with self._lock:
            entry = self._entries.get(str(rom_path))
            record = entry.get(LOOKUP_KEY) if entry else None
            return {source: dict(value) for source, value in record.items()} if record else None

    def ids(self, rom_path):
        """The sources' own ids for a game, ``{source id: id}``."""
        with self._lock:
            entry = self._entries.get(str(rom_path))
            return dict(entry.get(IDS_KEY) or {}) if entry else {}

    def sources(self, rom_path):
        """Which source filled each field still holding its value."""
        with self._lock:
            entry = self._entries.get(str(rom_path))
            return dict(entry.get(SOURCES_KEY) or {}) if entry else {}

    def status_record(self, rom_path):
        """Who set the game's status and when (``by``, ``at``), or None."""
        with self._lock:
            entry = self._entries.get(str(rom_path))
            record = entry.get(STATUS_KEY) if entry else None
            return dict(record) if record else None

    def hidden_paths(self):
        """The games the user hid (issue 1459), whether or not their files are
        there now."""
        with self._lock:
            return frozenset(path for path, entry in self._entries.items() if entry.get(HIDDEN_KEY))

    def status_paths(self, statuses):
        """The games whose play status is one of ``statuses`` (issue 1476),
        whether or not their files are there now."""
        wanted = set(statuses)
        with self._lock:
            return frozenset(path for path, entry in self._entries.items() if entry.get("status") in wanted)

    def _user_record(self):
        return {"by": play_status.BY_USER, "at": time.strftime("%Y-%m-%d", time.localtime(self._clock()))}

    def search_text(self, rom_path):
        """Every value of a game folded for search, one space apart."""
        with self._lock:
            entry = self._entries.get(str(rom_path))
            if not entry:
                return ""
            return fold(
                " ".join(
                    entry[f] for f in FIELDS if f in entry and f not in UNSEARCHED_FIELDS
                )
            )

    def __contains__(self, rom_path):
        with self._lock:
            return str(rom_path) in self._entries

    # -- updates -----------------------------------------------------------
    def set_fields(self, rom_path, fields):
        """Replace a game's fields with ``fields`` (what the dialog saves).

        The app's own records are kept; a field left empty is removed, and a
        field whose value changes is no source's any more.
        """
        key = str(rom_path)
        cleaned = clean_fields(fields)
        with self._lock:
            self._gone.discard(key)
            old = self._entries.get(key) or {}
            cleaned.update(_private(old))
            _drop_sources(cleaned, [f for f in FIELDS if old.get(f, "") != cleaned.get(f, "")])
            if STATUS_KEY in old:
                cleaned[STATUS_KEY] = old[STATUS_KEY]
            if HIDDEN_KEY in old:
                cleaned[HIDDEN_KEY] = old[HIDDEN_KEY]
            _follow_status(cleaned, old.get("status", ""), self._user_record())
            if cleaned:
                self._entries[key] = cleaned
            elif self._entries.pop(key, None) is None:
                return
            self._changed()

    def snapshot(self, paths):
        """``{path: fields}`` of ``paths`` as they are now (the undo of a batch)."""
        return {str(path): self.get(path) for path in paths}

    def revive(self, paths):
        """``paths`` are in the library now: a game deleted earlier in this
        session and added back is editable again (the bulk editor's selection)."""
        with self._lock:
            self._gone.difference_update(str(path) for path in paths)

    def mark_sources(self, rom_path, sources):
        """Say which source gave each field of ``sources`` (``{field: source
        id}``): the details' lookup, kept once the user saves it. Only fields
        the game holds are marked."""
        key = str(rom_path)
        with self._lock:
            entry = self._entries.get(key)
            if not entry or key in self._gone:
                return
            merged = {**(entry.get(SOURCES_KEY) or {}), **(sources or {})}
            cleaned = _clean_sources(merged, entry)
            if cleaned == entry.get(SOURCES_KEY):
                return
            _set_private(entry, SOURCES_KEY, cleaned)
            self._changed()

    def update_many(self, changes_by_path, lookups=None, sources=None):
        """Change some fields of many games in one save (the bulk editor).

        ``changes_by_path`` is ``{path: {field: value}}``: only those fields
        are touched, over what each game holds *now* (an empty value removes
        the field), so a value written meanwhile by a lookup or the one-game
        dialog survives. ``lookups`` is ``{path: record}``, lookup records to
        keep. ``sources`` is ``{path: {field: source id}}``, the fields whose
        new value a lookup gave; any other field that changes is the user's.
        A game renamed or deleted since is skipped. One write and one
        revision for the whole batch; returns the paths whose fields changed.
        """
        written = []
        lookups = lookups or {}
        sources = sources or {}
        dirty = False
        with self._lock:
            for path in set(changes_by_path) | set(lookups):
                key = str(path)
                if key in self._gone:
                    continue
                entry = dict(self._entries.get(key) or {})
                old_status = entry.get("status", "")
                changed = []
                for field, value in (changes_by_path.get(path) or {}).items():
                    if field not in FIELDS:
                        continue
                    value = clean_value(field, value)
                    if entry.get(field, "") == value:
                        continue
                    changed.append(field)
                    if value:
                        entry[field] = value
                    else:
                        entry.pop(field, None)
                _follow_status(entry, old_status, self._user_record())
                given = sources.get(path) or {}
                _drop_sources(entry, [field for field in changed if field not in given])
                record = dict(lookups[path]) if isinstance(lookups.get(path), dict) else None
                if record is not None and "sources" in record:
                    record["fields"] = given
                else:
                    record = {"sources": record, "fields": given}
                kept = _fold_record(entry, record, [field for field in changed if field in given])
                if not changed and not kept:
                    continue
                if entry:
                    self._entries[key] = entry
                else:
                    self._entries.pop(key, None)
                dirty = True
                if changed:
                    written.append(key)
            if dirty:
                self._changed()
        return sorted(written)

    def merge_lookup(self, rom_path, fields, lookup=None, overwrite=False):
        """Fold a lookup's answer into a game; returns the fields it changed.

        Only empty fields are filled, unless ``overwrite`` (the user asked to
        look up again and confirmed). ``lookup`` is the record to keep.
        """
        key = str(rom_path)
        incoming = clean_fields(fields)
        with self._lock:
            if key in self._gone:
                return []
            entry = dict(self._entries.get(key) or {})
            changed = [
                field
                for field, value in incoming.items()
                if entry.get(field) != value and (overwrite or not entry.get(field))
            ]
            old_status = entry.get("status", "")
            for field in changed:
                entry[field] = incoming[field]
            # A status from Share nearby was the sender's choice: kept as one.
            _follow_status(entry, old_status, self._user_record())
            kept = _fold_record(entry, lookup, changed)
            if not changed and not kept:
                return []
            self._entries[key] = entry
            self._changed()
        return changed

    def set_hidden(self, paths, hidden):
        """Hide games, or show them again (issue 1459), in one write.

        Returns the paths that changed. A game renamed or deleted since is
        skipped, as in :meth:`update_many`.
        """
        changed = []
        with self._lock:
            for path in dict.fromkeys(str(path) for path in paths):
                entry = self._entries.get(path) or {}
                if path in self._gone or bool(entry.get(HIDDEN_KEY)) == bool(hidden):
                    continue
                if hidden:
                    self._entries[path] = {**entry, HIDDEN_KEY: "1"}
                elif len(entry) == 1:
                    del self._entries[path]
                else:
                    del entry[HIDDEN_KEY]
                changed.append(path)
            if changed:
                self._changed()
        return changed

    def personal_paths(self):
        """The games whose personal fields (rating, notes...) are filled in,
        and the hidden ones.

        What a moved game must not lose (issue 1209). The other fields can
        come back from a lookup, so they alone do not make a game worth
        following.
        """
        personal = [name for name, group in FIELD_GROUPS if group == GROUP_PERSONAL] + [HIDDEN_KEY]
        with self._lock:
            return [
                path
                for path, entry in self._entries.items()
                if any(entry.get(name) for name in personal)
            ]

    def suggest_status(self, rom_path, status, by, at=None):
        """Set a status the app suggests (issue 1171); returns whether it did.

        ``by`` is :data:`~openemux.core.play_status.BY_PLAY` or
        ``BY_ACHIEVEMENTS`` and ``at`` the date it stands for (today when
        None). Only an empty or suggested status is replaced, and only by a
        later one: :func:`openemux.core.play_status.may_suggest`.
        """
        return bool(self.suggest_statuses({rom_path: (status, by, at)}))

    def suggest_statuses(self, suggestions):
        """:meth:`suggest_status` for many games, written once.

        ``suggestions`` maps a path to ``(status, by, at)``. Returns the
        paths whose status changed. A first RetroAchievements sync can bring
        an award for hundreds of games: one save, not one per game.
        """
        changed = []
        with self._lock:
            for rom_path, (status, by, at) in suggestions.items():
                key = str(rom_path)
                status = play_status.clean(status)
                if key in self._gone:
                    continue
                entry = dict(self._entries.get(key) or {})
                current = entry.get("status", "")
                by_now = (entry.get(STATUS_KEY) or {}).get("by")
                if not play_status.may_suggest(current, by_now, status):
                    continue
                record = self._user_record()
                record["by"] = by
                if isinstance(at, str) and at:
                    record["at"] = at[:40]
                entry["status"] = status
                entry[STATUS_KEY] = record
                self._entries[key] = entry
                changed.append(key)
            if changed:
                self._changed()
        return changed

    def is_gone(self, rom_path):
        """Whether the game at ``rom_path`` was renamed or deleted since."""
        with self._lock:
            return str(rom_path) in self._gone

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
