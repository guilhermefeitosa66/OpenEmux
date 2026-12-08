"""The sync record and the save cases of Share Nearby (issue 1222)."""

import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from openemux.core.share import save_sync
from openemux.core.share.save_sync import (
    CASE_CONFLICT,
    CASE_IDENTICAL,
    CASE_NEW,
    CASE_RECEIVER_UNCHANGED,
    CASE_SENDER_UNCHANGED,
    SyncStore,
    classify,
    is_sha,
    record_key,
    rom_identity,
)

A, B, C = ("a" * 64, "b" * 64, "c" * 64)


class ClassifyTests(unittest.TestCase):
    def test_every_case(self):
        cases = (
            ((None, A, None), CASE_NEW),
            ((A, None, A), CASE_CONFLICT),
            ((A, A, None), CASE_IDENTICAL),
            ((A, B, A), CASE_RECEIVER_UNCHANGED),
            ((A, B, B), CASE_SENDER_UNCHANGED),
            ((A, B, C), CASE_CONFLICT),
            ((A, B, None), CASE_CONFLICT),
        )
        for args, expected in cases:
            self.assertEqual(classify(*args), expected, args)

    def test_is_sha(self):
        self.assertTrue(is_sha(A))
        for value in (None, 1, "A" * 64, "a" * 63, "g" * 64):
            self.assertFalse(is_sha(value), value)


class IdentityTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)

    def test_small_roms_by_content_big_ones_by_name_and_size(self):
        rom = self.dir / "Game.sfc"
        rom.write_bytes(b"rom")
        self.assertEqual(rom_identity(rom, 3), f"sha256:{hashlib.sha256(b'rom').hexdigest()}")
        self.assertEqual(rom_identity(rom, 3, A), f"sha256:{A}")
        big = save_sync.IDENTITY_HASH_LIMIT + 1
        self.assertEqual(rom_identity(self.dir / "Big Disc.CHD", big), f"name:big disc:{big}")
        self.assertEqual(record_key("PS", "name:x:1", ".srm"), "PS|name:x:1|.srm")


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        self.path = self.dir / "share" / "sync.json"

    def test_record_then_read_back_from_a_new_store(self):
        store = SyncStore(self.path, clock=lambda: 1234.5)
        self.assertIsNone(store.base("peer", "k"))
        store.record("peer", {"k": A})
        store.record("other", {"k": B})
        data = json.loads(self.path.read_text())
        self.assertEqual(data, {"version": 1, "saves": {"k": {"other": {"sha256": B, "time": 1234},
                                                              "peer": {"sha256": A, "time": 1234}}}})
        again = SyncStore(self.path)
        self.assertEqual((again.base("peer", "k"), again.base("other", "k")), (A, B))

    def test_nothing_without_a_peer_or_anything_agreed(self):
        store = SyncStore(self.path)
        store.record("", {"k": A})
        store.record("peer", {})
        self.assertFalse(self.path.exists())
        self.assertIsNone(store.base("", "k"))

    def test_an_unusable_record_reads_as_empty(self):
        self.path.parent.mkdir(parents=True)
        for text in ("{not json", json.dumps([1]), json.dumps({"saves": {"k": "x", "j": {"peer": "x"}}})):
            self.path.write_text(text)
            store = SyncStore(self.path)
            if text.startswith("{not"):
                with self.assertLogs(save_sync.logger, "WARNING"):
                    self.assertIsNone(store.base("peer", "k"))
            else:
                self.assertIsNone(store.base("peer", "k"))
                self.assertIsNone(store.base("peer", "j"))

    def test_a_write_that_fails_is_logged(self):
        store = SyncStore(self.path)
        with mock.patch.object(save_sync, "atomic_write_text", side_effect=OSError("full")), \
                self.assertLogs(save_sync.logger, "WARNING") as logs:
            store.record("peer", {"k": A})
        self.assertIn("not written", logs.output[0])
        self.assertEqual(store.base("peer", "k"), A)  # still known for this run


if __name__ == "__main__":
    unittest.main()
