"""Which known dump is a game's file? No-Intro and Redump by checksum (issue 1211).

No-Intro (cartridges) and Redump (discs) list every good dump they know: its
name, region, languages, revision, and the size, CRC32 and SHA-1 of its data.
A file whose checksums are in the list is that dump, exactly: the proper name
needs no guessing from the file name, and the dump is a verified good one.

Three pieces:

* :class:`IdentityIndex` -- the list, a small read-only SQLite file built by
  ``tools/generate_identity_db.py`` from the DAT files and shipped zipped in
  the package (``data/identity.db.zip``). Without it every game is
  :data:`NOT_CHECKED` and nothing else changes.
* :class:`IdentityCache` -- the checksums of each file, kept in
  ``rom_files.json`` beside the issue 1209 fingerprints (issue 1272), read
  once and kept while the file's size and modification time stay the same,
  so starts and rescans read nothing. Only checksums are kept, not the
  answer: a newer list re-matches every game without reading a file again.
* :class:`Identifier` -- reads what has to be read and matches it.

A cartridge is matched by its data without a header (see
:mod:`openemux.core.rom_headers`), a zipped one by the ROM inside. A disc is
matched track by track: every track its ``.cue`` or ``.gdi`` names has to be
one track of the same Redump entry, and no track of that entry missing. An
``.m3u`` is verified when each of its discs is. Compressed images (CHD, RVZ,
CSO...) hold other bytes than the dump Redump hashed, so they are
:data:`NOT_CHECKED` and never decompressed. Arcade sets have their own list
(issue 1142) and are not identified here at all.

Nothing here renames a file. Widget-free, one test file: the repo's
core-module convention.
"""

import logging
import shutil
import sqlite3
import tempfile
import threading
import zipfile
from collections import namedtuple
from pathlib import Path

from openemux.core import disc_sheets, hasher, rom_files
from openemux.core.arcade import is_arcade
from openemux.core.atomic_write import atomic_write_text
from openemux.core.paths import sqlite_readonly_uri, store_path

logger = logging.getLogger(__name__)

#: The file's checksums are those of a dump the list knows.
VERIFIED = "verified"
#: Read, and in no list: a hack, a translation, a modified, trimmed or bad
#: dump, or a game the lists do not have.
UNKNOWN = "unknown"
#: Not compared: no list, a compressed format, or a file that cannot be read.
NOT_CHECKED = "not_checked"
#: Not read yet.
PENDING = "pending"

SOURCE_NO_INTRO = "no-intro"
SOURCE_REDUMP = "redump"

#: What :meth:`Identifier.identify` answers. Every field but ``status`` is ""
#: unless the file is :data:`VERIFIED`.
Identification = namedtuple(
    "Identification", "status name region languages revision source game_key"
)


def _answer(status):
    return Identification(status, "", "", "", "", "", "")


#: Images whose bytes are not the dump's: compared with nothing, never read.
COMPRESSED_EXTENSIONS = frozenset(
    {".chd", ".rvz", ".ciso", ".cso", ".pbp", ".cdi", ".gcz", ".wbfs", ".7z", ".rar"}
)

def is_compressed(path):
    """Whether ``path`` is an image :data:`COMPRESSED_EXTENSIONS` leaves alone."""
    return Path(path).suffix.lower() in COMPRESSED_EXTENSIONS


#: The sheets whose tracks are a disc.
TRACK_SHEETS = (".cue", ".gdi")

#: How many sheets deep an ``.m3u`` may point (an ``.m3u`` of ``.cue``).
SHEET_DEPTH = 2

# ----- the index ------------------------------------------------------------

#: The index's tables. ``system`` is OpenEmux's system id; ``tracks`` how
#: many files a dump has (1 for a cartridge; a disc's tracks, its sheet not
#: counted); ``game_key`` the name without its tags, the same for every
#: region and revision of a game.
SCHEMA = """
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE dumps(
    id INTEGER PRIMARY KEY,
    system TEXT NOT NULL,
    name TEXT NOT NULL,
    game_key TEXT NOT NULL,
    region TEXT NOT NULL,
    languages TEXT NOT NULL,
    revision TEXT NOT NULL,
    source TEXT NOT NULL,
    tracks INTEGER NOT NULL
);
CREATE TABLE files(dump_id INTEGER NOT NULL, size INTEGER NOT NULL, crc32 TEXT NOT NULL, sha1 TEXT);
CREATE INDEX files_crc ON files(crc32, size);
CREATE INDEX files_dump ON files(dump_id);
"""

#: The schema's version, in ``meta``: an index of another one is not read.
FORMAT_VERSION = "1"

INDEX_DIRNAME = "identity_index"
DB_FILENAME = "identity.db"
#: Inside the package tree, like the name index, so every package format
#: that ships ``src/openemux`` ships it too.
DEFAULT_SHIPPED_ZIP = Path(__file__).resolve().parent.parent / "data" / "identity.db.zip"


class IdentityIndex:
    """Read-only access to the dump list. Never raises to callers."""

    def __init__(self, db_path=None, shipped_zip=None):
        self.db_path = Path(db_path) if db_path else store_path(INDEX_DIRNAME) / DB_FILENAME
        self.shipped_zip = Path(shipped_zip) if shipped_zip else DEFAULT_SHIPPED_ZIP
        self._lock = threading.Lock()
        #: The list's version, read once; "" when there is no usable list.
        self._version = None

    @property
    def _source_path(self):
        """Which shipped zip member the extracted copy came from."""
        return self.db_path.with_name(self.db_path.name + ".source")

    def _shipped_source(self):
        """The shipped member's CRC and size, from the zip's directory, or
        None when there is no readable shipped list."""
        try:
            with zipfile.ZipFile(self.shipped_zip) as archive:
                info = archive.getinfo(DB_FILENAME)
        except (OSError, KeyError, zipfile.BadZipFile):
            return None
        return f"{info.CRC:08X}:{info.file_size}"

    def _needs_extraction(self):
        """Whether the shipped list differs from the extracted copy.

        By the member's CRC and size, not by modification times: Flatpak
        (ostree) installs every file with an mtime of 0 and reproducible
        builds clamp it to an old date, so a newer list would never be seen.
        """
        if not self.db_path.exists():
            return True
        source = self._shipped_source()
        if source is None:
            return False
        try:
            return self._source_path.read_text(encoding="utf-8").strip() != source
        except OSError:
            return True

    def _extract(self):
        """Put the shipped list where it is read from. False when there is none."""
        if not self._needs_extraction():
            return True
        if not self.shipped_zip.exists():
            return self.db_path.exists()
        tmp_path = None
        try:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(self.shipped_zip) as archive, archive.open(DB_FILENAME) as member:
                with tempfile.NamedTemporaryFile(dir=self.db_path.parent, delete=False) as tmp:
                    tmp_path = Path(tmp.name)
                    shutil.copyfileobj(member, tmp)
            tmp_path.replace(self.db_path)
            tmp_path = None
            atomic_write_text(self._source_path, self._shipped_source() or "", durable=False)
            logger.info("identity index extracted: %s", self.db_path)
            return True
        except Exception as exc:  # noqa: BLE001 - no list means "not checked"
            logger.warning("identity index extraction failed: %s", exc)
            return False
        finally:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)

    def _connect(self):
        """A fresh read-only connection: lookups come from worker threads."""
        return sqlite3.connect(sqlite_readonly_uri(self.db_path), uri=True, timeout=1.0)

    def version(self):
        """The list's version, or "" when there is no list it can read."""
        with self._lock:
            if self._version is None:
                self._version = self._read_version()
            return self._version

    def _read_version(self):
        if not self._extract():
            return ""
        try:
            conn = self._connect()
            try:
                meta = dict(conn.execute("SELECT key, value FROM meta").fetchall())
                conn.execute("SELECT 1 FROM dumps LIMIT 1").fetchall()
                conn.execute("SELECT 1 FROM files LIMIT 1").fetchall()
            finally:
                conn.close()
        except sqlite3.Error as exc:
            logger.warning("identity index unreadable: %s", exc)
            return ""
        if meta.get("format") != FORMAT_VERSION:
            logger.warning("identity index of another format: %s", meta.get("format"))
            return ""
        return meta.get("version") or "unversioned"

    def loaded_version(self):
        """The version :meth:`version` read, or None when it was not read yet.

        Never extracts nor opens the list, so the main thread may ask
        (issue 1272): the first :meth:`version` belongs on a worker. Not
        under the lock either, which :meth:`version` holds for as long as the
        extraction takes: one attribute read needs none.
        """
        return self._version

    def available(self):
        return bool(self.version())

    def reload(self):
        """Read the list again on next use (a newer one was put in place)."""
        with self._lock:
            self._version = None

    def query(self, sql, params=()):
        """Rows for ``sql``, or [] when there is no list or it fails."""
        if not self.available():
            return []
        try:
            conn = self._connect()
            try:
                return conn.execute(sql, params).fetchall()
            finally:
                conn.close()
        except sqlite3.Error as exc:
            logger.warning("identity index query failed: %s", exc)
            return []

    def dumps_with_file(self, system, size, crc32, tracks=None):
        """``[(dump_id, sha1)]`` of the dumps of ``system`` holding that file."""
        sql = (
            "SELECT files.dump_id, files.sha1 FROM files JOIN dumps ON dumps.id = files.dump_id"
            " WHERE files.crc32 = ? AND files.size = ? AND dumps.system = ?"
        )
        params = [str(crc32).upper(), int(size), system]
        if tracks is not None:
            sql += " AND dumps.tracks = ?"
            params.append(int(tracks))
        return self.query(sql + " ORDER BY files.dump_id", params)

    def files_of(self, dump_id):
        """``[(size, crc32, sha1)]`` of one dump's files."""
        return self.query(
            "SELECT size, crc32, sha1 FROM files WHERE dump_id = ? ORDER BY rowid", (dump_id,)
        )

    def describe(self, dump_id):
        """The :data:`Identification` of a dump, :data:`VERIFIED`."""
        rows = self.query(
            "SELECT name, region, languages, revision, source, game_key FROM dumps WHERE id = ?",
            (dump_id,),
        )
        if not rows:
            return _answer(UNKNOWN)
        return Identification(VERIFIED, *rows[0])


# ----- the checksums of each file -------------------------------------------

#: How a file is read. ``file``: one cartridge (``hashes``, the candidates
#: :func:`hasher.dump_hashes` gives); ``disc``: a sheet's tracks (``tracks``,
#: None for a track that is missing); ``set``: an ``.m3u``'s discs (``discs``,
#: each a list of tracks); ``none``: nothing to compare.
KINDS = ("file", "disc", "set", "none")


class IdentityCache:
    """Each file's checksums, by path: the ``identity`` section of
    ``rom_files.json`` (:mod:`openemux.core.rom_files`).

    ``{stamp, kind, hashes|tracks|discs, filled, system}`` per path.
    ``stamp`` is the size and modification time of the file and of every file
    its sheet names: a changed one means a new read. ``filled`` says the
    metadata got the identification's region, languages and revision once, so
    a field the user empties is not filled again.

    It shares the store with the fingerprints of issue 1209, which follow
    only the games holding the user's data; this section covers the whole
    library. ``files`` is that store, or the path of its file.
    """

    def __init__(self, files=None):
        self.files = files if isinstance(files, rom_files.RomFileStore) else rom_files.store_for(files)

    @property
    def store_file(self):
        return self.files.store_file

    def save(self):
        self.files.save()

    def get(self, path):
        entry = self.files.get(path, rom_files.IDENTITY)
        if not isinstance(entry, dict) or entry.get("kind") not in KINDS or not isinstance(entry.get("stamp"), str):
            return None
        return entry

    def put(self, path, entry, save=True):
        self.files.put(path, rom_files.IDENTITY, entry, save=save)

    def mark_filled(self, path, save=True):
        def filled(entry):
            if not isinstance(entry, dict) or entry.get("kind") not in KINDS or not isinstance(entry.get("stamp"), str):
                return None
            return {**entry, "filled": True}

        # One step under the store's lock: a worker writing a newer entry in
        # between is never overwritten by this older copy.
        self.files.update(path, rom_files.IDENTITY, filled, save=save)

    def repath(self, old_path, new_path):
        self.files.move(old_path, new_path, rom_files.IDENTITY)

    def forget(self, path):
        self.files.drop(path, rom_files.IDENTITY)


# ----- reading and matching -------------------------------------------------


def _listed(path):
    """The files a sheet names that are there, in order (a missing one as None)."""
    names = disc_sheets.sheet_references(path)
    if not names:
        return []
    found = []
    for name in names:
        listed = path.parent / name
        found.append(listed if listed.is_file() else None)
    return found


def _stamp(path, depth=SHEET_DEPTH):
    """What changes when a game's files do, or None when the file is gone."""
    try:
        stat = path.stat()
    except OSError:
        return None
    parts = [f"{stat.st_mtime_ns}:{stat.st_size}"]
    if depth > 0 and disc_sheets.is_sheet(path):
        for listed in _listed(path):
            parts.append(_stamp(listed, depth - 1) or "-" if listed is not None else "-")
    return "|".join(parts)


def _hash_list(hashes):
    return [[h.size, h.crc32, h.sha1] for h in hashes]


def _track_hashes(path):
    """``[size, crc32, sha1]`` of a track, or None when it cannot be read."""
    found = hasher.dump_hashes(path, None)
    return _hash_list(found)[0] if found else None


def _disc_tracks(sheet):
    return [_track_hashes(track) if track is not None else None for track in _listed(sheet)]


def _read_size(path, depth=SHEET_DEPTH):
    """How many bytes identifying the game at ``path`` reads."""
    try:
        size = path.stat().st_size
    except OSError:
        return 0
    if depth > 0 and disc_sheets.is_sheet(path):
        return sum(_read_size(listed, depth - 1) for listed in _listed(path) if listed is not None)
    return size


def read_entry(path, system_id, extensions=()):
    """The cache entry of the game at ``path``: what its files hash to."""
    path = Path(path)
    stamp = _stamp(path) or ""
    suffix = path.suffix.lower()
    if suffix == ".m3u":
        discs = []
        for disc in _listed(path):
            if disc is None or disc.suffix.lower() not in TRACK_SHEETS + (".iso", ".bin"):
                return {"stamp": stamp, "kind": "none"}
            discs.append(_disc_tracks(disc) if disc.suffix.lower() in TRACK_SHEETS else [_track_hashes(disc)])
        return {"stamp": stamp, "kind": "set", "discs": discs}
    if suffix in TRACK_SHEETS:
        return {"stamp": stamp, "kind": "disc", "tracks": _disc_tracks(path)}
    hashes = hasher.dump_hashes(path, system_id, extensions)
    if not hashes:
        return {"stamp": stamp, "kind": "none"}
    return {"stamp": stamp, "kind": "file", "hashes": _hash_list(hashes)}


def _sha1_agrees(mine, listed):
    return not mine or not listed or str(mine).upper() == str(listed).upper()


def _match_file(index, system_id, hashes):
    for size, crc32, sha1 in hashes:
        for dump_id, listed_sha1 in index.dumps_with_file(system_id, size, crc32, tracks=1):
            if _sha1_agrees(sha1, listed_sha1):
                return index.describe(dump_id)
    return _answer(UNKNOWN)


def _match_disc(index, system_id, tracks):
    """The dump whose tracks are exactly these, each once."""
    if not tracks or any(track is None for track in tracks):
        return _answer(UNKNOWN)
    size, crc32, sha1 = tracks[0]
    for dump_id, listed_sha1 in index.dumps_with_file(system_id, size, crc32, tracks=len(tracks)):
        if not _sha1_agrees(sha1, listed_sha1):
            continue
        listed = list(index.files_of(dump_id))
        if _same_tracks(tracks, listed):
            return index.describe(dump_id)
    return _answer(UNKNOWN)


def _same_tracks(tracks, listed):
    left = list(listed)
    for size, crc32, sha1 in tracks:
        for position, (l_size, l_crc, l_sha1) in enumerate(left):
            if l_size == size and str(l_crc).upper() == str(crc32).upper() and _sha1_agrees(sha1, l_sha1):
                del left[position]
                break
        else:
            return False
    return not left


def match_entry(index, system_id, entry):
    """The :data:`Identification` of a cache entry against the list."""
    kind = entry.get("kind")
    if kind == "file":
        return _match_file(index, system_id, entry.get("hashes") or [])
    if kind == "disc":
        return _match_disc(index, system_id, entry.get("tracks"))
    if kind == "set":
        answers = [_match_disc(index, system_id, tracks) for tracks in entry.get("discs") or []]
        if answers and all(answer.status == VERIFIED for answer in answers):
            return answers[0]
        return _answer(UNKNOWN)
    return _answer(NOT_CHECKED)


#: Consoles the shipped dump list has nothing for (issues 1392 and 1415):
#: reading their files, gigabytes each, could only end in "Not recognized".
#: The Wii too (issue 1513): its discs are Redump's, not in the shipped list;
#: and the Pokémon Mini until the list is generated again with its No-Intro
#: DAT (``tools/generate_identity_db.py`` picks it up by its libretro name).
UNLISTED_SYSTEMS = frozenset({"N3DS", "PS2", "WII", "POKEMINI"})


class Identifier:
    """Reads a game's files once and says which known dump they are."""

    def __init__(self, index=None, cache=None):
        self.index = index if index is not None else IdentityIndex()
        self.cache = cache if cache is not None else IdentityCache()
        self._lock = threading.Lock()
        #: ``path -> (stamp, list version, answer)``: the Table asks per row.
        self._answers = {}

    @staticmethod
    def applies_to(system_id):
        """Whether games of ``system_id`` are identified here at all."""
        return bool(system_id) and not is_arcade(system_id) and system_id not in UNLISTED_SYSTEMS

    def available(self):
        return self.index.available()

    def entry(self, path, system_id, extensions=(), read=True, read_limit=None, save=True):
        """The cache entry of ``path``, read now when it is missing or stale.

        Without ``read``, or when reading would take more than ``read_limit``
        bytes, a missing entry stays missing (None). ``save=False`` leaves
        writing the cache to the caller (a pass over many games saves once).
        """
        path = Path(path)
        stamp = _stamp(path)
        if stamp is None:
            return None
        cached = self.cache.get(path)
        if cached is not None and cached.get("stamp") == stamp:
            return cached
        if not read or (read_limit is not None and _read_size(path) > read_limit):
            return None
        entry = read_entry(path, system_id, extensions)
        entry["system"] = system_id
        if cached is not None and cached.get("filled"):
            entry["filled"] = True
        self.cache.put(path, entry, save=save)
        return entry

    def needs_reading(self, path, system_id):
        """Whether ``path`` has no up-to-date entry yet (the background pass)."""
        path = Path(path)
        if not self.applies_to(system_id) or is_compressed(path):
            return False
        stamp = _stamp(path)
        cached = self.cache.get(path)
        return stamp is not None and (cached is None or cached.get("stamp") != stamp)

    def identify(self, path, system_id, extensions=(), read=True, read_limit=None):
        """The :data:`Identification` of the game at ``path``.

        None when the console is not identified here (arcade). Without a
        list, :data:`NOT_CHECKED`, and nothing is read.
        """
        if not self.applies_to(system_id):
            return None
        version = self.index.version()
        if not version or is_compressed(path):
            return _answer(NOT_CHECKED)
        entry = self.entry(path, system_id, extensions, read=read, read_limit=read_limit)
        if entry is None:
            return _answer(PENDING)
        return self._matched(path, system_id, entry, version)

    def cached_answer(self, path):
        """The identification of ``path`` from what was read before, without
        touching the disk: what a Table cell draws. None when never read."""
        entry = self.cache.get(path)
        if entry is None or not self.applies_to(entry.get("system")):
            return None
        version = self.index.version()
        if not version or is_compressed(path):
            return _answer(NOT_CHECKED)
        return self._matched(path, entry["system"], entry, version)

    def known_answer(self, path, system_id=None):
        """The answer a pass already matched for ``path``, or None.

        Reads no file and no list, so the main thread may ask (issue 1272):
        None while the list is not loaded, for a console not identified here,
        and for a game not read or not matched since it or the list changed.
        :data:`NOT_CHECKED` without a list and for a compressed image.
        ``system_id`` is the game's console, when the caller knows it.
        """
        version = self.index.loaded_version()
        if version is None:
            return None
        entry = self.cache.get(path)
        if not self.applies_to(system_id or (entry or {}).get("system")):
            return None
        if not version or is_compressed(path):
            return _answer(NOT_CHECKED)
        if entry is None:
            return None
        with self._lock:
            known = self._answers.get(str(path))
        if known is not None and known[:2] == (entry["stamp"], version):
            return known[2]
        return None

    def _matched(self, path, system_id, entry, version):
        """:func:`match_entry`, remembered while the file and the list stay."""
        key = str(path)
        with self._lock:
            known = self._answers.get(key)
        if known is not None and known[:2] == (entry["stamp"], version):
            return known[2]
        answer = match_entry(self.index, system_id, entry)
        with self._lock:
            self._answers[key] = (entry["stamp"], version, answer)
        return answer

    def is_filled(self, path):
        entry = self.cache.get(path)
        return bool(entry and entry.get("filled"))

    def mark_filled(self, path, save=True):
        self.cache.mark_filled(path, save=save)

    def repath(self, old_path, new_path):
        # A rename keeps the file's size and time, so its answer still holds.
        with self._lock:
            known = self._answers.pop(str(old_path), None)
            if known is not None:
                self._answers[str(new_path)] = known
        self.cache.repath(old_path, new_path)

    def forget(self, path):
        with self._lock:
            self._answers.pop(str(path), None)
        self.cache.forget(path)


def metadata_fields(answer):
    """The game metadata a verified identification gives: region, languages
    and the revision as Release > Version. Only what the dump's name says."""
    if answer is None or answer.status != VERIFIED:
        return {}
    fields = {"region": answer.region, "languages": answer.languages, "version": answer.revision}
    return {field: value for field, value in fields.items() if value}


_SHARED = None
_SHARED_LOCK = threading.Lock()


def shared_identifier():
    """The one :class:`Identifier` the library and the cover sync share."""
    global _SHARED
    if _SHARED is None:
        with _SHARED_LOCK:
            if _SHARED is None:
                _SHARED = Identifier()
    return _SHARED


def reset_shared_identifier(identifier=None):
    """Replace the shared one (tests, or a new config directory)."""
    global _SHARED
    with _SHARED_LOCK:
        _SHARED = identifier
