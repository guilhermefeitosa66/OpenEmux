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


class SyncStore:
    """The agreed hash of each save, per peer; one file, one lock.

    A record that cannot be read is treated as empty: the worst that does is
    ask the user about a save the two devices had agreed on.
    """

    def __init__(self, path, clock=time.time):
        self.path = Path(path)
        self.clock = clock
        self._lock = threading.Lock()
        self._saves = None

    def _load(self):
        if self._saves is not None:
            return self._saves
        saves = {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("saves"), dict):
                saves = {
                    key: dict(peers) for key, peers in data["saves"].items()
                    if isinstance(key, str) and isinstance(peers, dict)
                }
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as exc:
            logger.warning("share sync record unreadable, starting empty: %s", exc)
        self._saves = saves
        return saves

    def base(self, peer_id, key):
        """The hash last agreed with ``peer_id`` for the save ``key``, or ``None``."""
        if not peer_id:
            return None
        with self._lock:
            entry = self._load().get(key, {}).get(peer_id)
        if isinstance(entry, dict) and isinstance(entry.get("sha256"), str):
            return entry["sha256"]
        return None

    def record(self, peer_id, agreed):
        """Remember ``{key: sha256}`` as agreed with ``peer_id``, and write the file.

        A write that fails is logged: the next transfer of those saves asks
        the user again, which loses nothing.
        """
        if not peer_id or not agreed:
            return
        now = int(self.clock())
        with self._lock:
            saves = self._load()
            for key, sha in agreed.items():
                saves.setdefault(key, {})[peer_id] = {"sha256": sha, "time": now}
            text = json.dumps({"version": FORMAT_VERSION, "saves": saves}, indent=1, sort_keys=True)
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                atomic_write_text(self.path, text)
            except OSError as exc:
                logger.warning("share sync record not written: %s", exc)
