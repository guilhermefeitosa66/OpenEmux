"""Which save two devices last agreed on, and what a received save means (issue 1222).

A battery save that arrives over Share Nearby is never placed by its date:
clocks differ, and a newer file can hold less progress. It is compared by
content with the save already here and with the version both devices last
agreed on -- the one last sent to, or received from, that peer:

* the same bytes: nothing to do;
* no save here: it is placed;
* the save here is the agreed one: this device has not played since, so the
  incoming save is placed (the old one goes into save history first);
* the incoming save is the agreed one: this device played since, and its
  save stays;
* anything else -- both played, or the two never agreed -- is a conflict the
  user decides.

The agreed hashes live in one small JSON file per device (the "sync record"),
keyed by console, the game's ROM and the save's suffix, then by the peer's
device id. Only ever read and written here; never sent, except as the one
``base_sha256`` per item a sender offers.

The same record keeps each game's agreed play time (issue 1336): the seconds
both devices had once they last merged it, keyed by console and ROM. Both
sides merge with :func:`merge_play_time`, so time played on each since is
added once and never twice. A library restore that changes a game's play time
makes this device forget its agreed value (issue 1485): the restored time may
already hold what the peer played since.

Pure apart from reading and writing that file and hashing files.
"""

import hashlib
import json
import logging
import threading
import time
from pathlib import Path

from openemux.core.atomic_write import atomic_write_text

logger = logging.getLogger(__name__)

FORMAT_VERSION = 1
FILE_NAME = "sync.json"
#: ROMs up to this size are known by their content; bigger ones (disc
#: images) by name and size, so neither side hashes gigabytes before a send.
#: The manifest's own hash limit: every ROM item below it carries a sha256.
IDENTITY_HASH_LIMIT = 64 * 1024 * 1024
_CHUNK = 1024 * 1024

CASE_IDENTICAL = "identical"
CASE_NEW = "new"
CASE_RECEIVER_UNCHANGED = "receiver_unchanged"
CASE_SENDER_UNCHANGED = "sender_unchanged"
CASE_CONFLICT = "conflict"

#: The most play time a peer may claim for one game: a century. Anything
#: beyond is a broken or hostile value, and is ignored.
MAX_PLAY_SECONDS = 100 * 365 * 24 * 3600


def file_sha256(path):
    """The hex SHA-256 of ``path``'s content; ``OSError`` when unreadable."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def is_sha(value):
    """A hex SHA-256 as the wire spells it."""
    return isinstance(value, str) and len(value) == 64 and all(ch in "0123456789abcdef" for ch in value)


def rom_identity(path, size, sha256=None):
    """How the sync record knows a ROM, whatever the file is called here.

    Its content when it is small enough to hash cheaply (``sha256`` when the
    caller has it already), else its name and size. Both devices apply the
    same rule to the same file and get the same answer.
    """
    path = Path(path)
    if size <= IDENTITY_HASH_LIMIT:
        return f"sha256:{sha256 or file_sha256(path)}"
    return f"name:{path.stem.lower()}:{size}"


def record_key(console, identity, suffix):
    return f"{console}|{identity}|{suffix}"


def play_key(console, identity):
    """The sync record's key for a game's play time: its console and ROM."""
    return f"{console}|{identity}"


def _rom_of(key):
    """The ROM (:func:`rom_identity`) of a play time key."""
    return key.partition("|")[2]


def valid_play_seconds(value):
    """Whether ``value`` is play time as the wire spells it: whole, non-negative seconds."""
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= MAX_PLAY_SECONDS


def merge_play_time(sender, receiver, sender_base, receiver_base):
    """The play time both devices keep after a transfer (issue 1336).

    When both sides hold the same agreed value ``B`` from their last sync,
    the time each played since is added once: ``B + (sender - B) +
    (receiver - B)``, a side below ``B`` (its count reset) adding nothing.
    Without an agreed value both share -- the first sync, a peer from before
    this, a record lost on one side -- the larger of the two: never counted
    twice, at worst short until the next sync. Both sides call this with the
    same four numbers and get the same answer.
    """
    if sender_base is not None and sender_base == receiver_base:
        return sender_base + max(0, sender - sender_base) + max(0, receiver - sender_base)
    return max(sender, receiver)


def classify(local_sha, incoming_sha, base_sha):
    """Which case a received save is; see the module's docstring.

    ``local_sha`` is ``None`` with no save here; ``incoming_sha`` is ``None``
    when the sender did not say (an older one): it cannot be compared, so it
    is a conflict whenever a save is here.
    """
    if local_sha is None:
        return CASE_NEW
    if incoming_sha is None:
        return CASE_CONFLICT
    if local_sha == incoming_sha:
        return CASE_IDENTICAL
    if base_sha is not None and base_sha == local_sha:
        return CASE_RECEIVER_UNCHANGED
    if base_sha is not None and base_sha == incoming_sha:
        return CASE_SENDER_UNCHANGED
    return CASE_CONFLICT


SECTION_SAVES = "saves"
SECTION_PLAY_TIME = "play_time"


class SyncStore:
    """The agreed hash of each save and play time of each game, per peer;
    one file, one lock.

    A record that cannot be read is treated as empty: the worst that does is
    ask the user about a save the two devices had agreed on, and merge play
    time by its larger value.
    """

    def __init__(self, path, clock=time.time):
        self.path = Path(path)
        self.clock = clock
        self._lock = threading.Lock()
        self._sections = None

    def _load(self):
        if self._sections is not None:
            return self._sections
        sections = {SECTION_SAVES: {}, SECTION_PLAY_TIME: {}}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for name in sections:
                    if isinstance(data.get(name), dict):
                        sections[name] = {
                            key: dict(peers) for key, peers in data[name].items()
                            if isinstance(key, str) and isinstance(peers, dict)
                        }
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as exc:
            logger.warning("share sync record unreadable, starting empty: %s", exc)
        self._sections = sections
        return sections

    def _entry(self, section, peer_id, key):
        if not peer_id:
            return None
        with self._lock:
            entry = self._load()[section].get(key, {}).get(peer_id)
        return entry if isinstance(entry, dict) else None

    def base(self, peer_id, key):
        """The hash last agreed with ``peer_id`` for the save ``key``, or ``None``."""
        entry = self._entry(SECTION_SAVES, peer_id, key)
        if entry is not None and isinstance(entry.get("sha256"), str):
            return entry["sha256"]
        return None

    def play_base(self, peer_id, key):
        """The play time last agreed with ``peer_id`` for the game ``key``, or ``None``."""
        entry = self._entry(SECTION_PLAY_TIME, peer_id, key)
        if entry is not None and valid_play_seconds(entry.get("seconds")):
            return entry["seconds"]
        return None

    def record(self, peer_id, agreed):
        """Remember ``{key: sha256}`` as agreed with ``peer_id``, and write the file.

        A write that fails is logged: the next transfer of those saves asks
        the user again, which loses nothing.
        """
        self._record(SECTION_SAVES, peer_id, {key: {"sha256": sha} for key, sha in (agreed or {}).items()})

    def record_play_time(self, peer_id, agreed):
        """Remember ``{key: seconds}`` as the play time agreed with ``peer_id`` (issue 1336).

        A write that fails is logged: the next transfer of those games
        merges by the larger value, which never counts time twice.
        """
        self._record(SECTION_PLAY_TIME, peer_id, {key: {"seconds": n} for key, n in (agreed or {}).items()})

    def _record(self, section, peer_id, entries):
        if not peer_id or not entries:
            return
        now = int(self.clock())
        with self._lock:
            sections = self._load()
            for key, entry in entries.items():
                sections[section].setdefault(key, {})[peer_id] = {**entry, "time": now}
            try:
                self._write(sections)
            except OSError as exc:
                logger.warning("share sync record not written: %s", exc)

    def _write(self, sections):
        text = json.dumps({"version": FORMAT_VERSION, **sections}, indent=1, sort_keys=True)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(self.path, text)

    def play_time_roms(self):
        """The ROMs (:func:`rom_identity`) with a play time agreed with any device."""
        with self._lock:
            return {_rom_of(key) for key in self._load()[SECTION_PLAY_TIME]}

    def forget_play_time(self, roms):
        """Forget the play time agreed with every device for ``roms`` (issue 1485).

        The agreed saves stay. A write that fails raises ``OSError``, unlike
        in the methods above: an agreed value left behind counts time twice.
        """
        with self._lock:
            sections = self._load()
            agreed = sections[SECTION_PLAY_TIME]
            kept = {key: peers for key, peers in agreed.items() if _rom_of(key) not in roms}
            if len(kept) < len(agreed):
                self._write({**sections, SECTION_PLAY_TIME: kept})
                sections[SECTION_PLAY_TIME] = kept
