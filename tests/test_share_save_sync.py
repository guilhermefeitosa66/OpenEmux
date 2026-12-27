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
    merge_play_time,
    play_key,
    record_key,
    rom_identity,
    valid_play_seconds,
)

HOUR = 3600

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
        self.assertEqual(data, {"version": 1, "play_time": {},
                                "saves": {"k": {"other": {"sha256": B, "time": 1234},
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


class PlayTimeTests(unittest.TestCase):
    """Issue 1336: the play time two devices keep after a transfer."""

    def test_both_played_since_the_last_sync_adds_each_side_once(self):
        # The issue's example: both at 5 h, the sender played to 8 h, the receiver to 7 h.
        self.assertEqual(merge_play_time(8 * HOUR, 7 * HOUR, 5 * HOUR, 5 * HOUR), 10 * HOUR)

    def test_without_an_agreed_value_both_share_the_larger_one(self):
        for sender_base, receiver_base in ((None, None), (5 * HOUR, None), (None, 5 * HOUR),
                                           (5 * HOUR, 4 * HOUR)):
            self.assertEqual(merge_play_time(8 * HOUR, 7 * HOUR, sender_base, receiver_base), 8 * HOUR)
            self.assertEqual(merge_play_time(7 * HOUR, 8 * HOUR, sender_base, receiver_base), 8 * HOUR)

    def test_a_game_the_receiver_did_not_have_gets_the_senders_time(self):
        self.assertEqual(merge_play_time(3 * HOUR, 0, None, None), 3 * HOUR)

    def test_nothing_played_since_keeps_the_agreed_value(self):
        self.assertEqual(merge_play_time(5 * HOUR, 5 * HOUR, 5 * HOUR, 5 * HOUR), 5 * HOUR)

    def test_a_side_below_the_agreed_value_adds_nothing(self):
        # The receiver's count was reset: only the sender's new time is added.
        self.assertEqual(merge_play_time(6 * HOUR, HOUR, 5 * HOUR, 5 * HOUR), 6 * HOUR)
        self.assertEqual(merge_play_time(0, 0, 5 * HOUR, 5 * HOUR), 5 * HOUR)

    def test_valid_play_seconds(self):
        for value in (0, 1, 5400, save_sync.MAX_PLAY_SECONDS):
            self.assertTrue(valid_play_seconds(value), value)
        for value in (None, True, False, -1, 1.5, 5400.0, "5400", save_sync.MAX_PLAY_SECONDS + 1, [1]):
            self.assertFalse(valid_play_seconds(value), value)

    def test_play_key(self):
        self.assertEqual(play_key("SFC", f"sha256:{A}"), f"SFC|sha256:{A}")


class PlayTimeStoreTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)
        self.path = self.dir / "share" / "sync.json"

    def test_record_then_read_back_beside_the_saves(self):
        store = SyncStore(self.path, clock=lambda: 99.9)
        self.assertIsNone(store.play_base("peer", "g"))
        store.record("peer", {"k": A})
        store.record_play_time("peer", {"g": 5 * HOUR})
        data = json.loads(self.path.read_text())
        self.assertEqual(data["play_time"], {"g": {"peer": {"seconds": 5 * HOUR, "time": 99}}})
        self.assertEqual(data["saves"], {"k": {"peer": {"sha256": A, "time": 99}}})
        again = SyncStore(self.path)
        self.assertEqual((again.play_base("peer", "g"), again.base("peer", "k")), (5 * HOUR, A))
        self.assertIsNone(again.play_base("other", "g"))
        self.assertIsNone(again.play_base("", "g"))

    def test_nothing_without_a_peer_or_anything_agreed(self):
        store = SyncStore(self.path)
        store.record_play_time("", {"g": 1})
        store.record_play_time("peer", {})
        store.record_play_time("peer", None)
        self.assertFalse(self.path.exists())

    def test_an_unusable_play_time_entry_reads_as_none(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text(json.dumps({"version": 1, "play_time": {
            "a": {"peer": {"seconds": -1}}, "b": {"peer": "x"}, "c": {"peer": {"seconds": 1.5}},
            "d": "x",
        }}))
        store = SyncStore(self.path)
        for key in "abcd":
            self.assertIsNone(store.play_base("peer", key), key)

    def test_a_record_from_before_play_time_keeps_its_saves(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text(json.dumps({"version": 1, "saves": {"k": {"peer": {"sha256": A, "time": 1}}}}))
        store = SyncStore(self.path)
        self.assertIsNone(store.play_base("peer", "g"))
        store.record_play_time("peer", {"g": 60})
        self.assertEqual(SyncStore(self.path).base("peer", "k"), A)

    def test_forgetting_a_rom_forgets_it_for_every_peer_and_keeps_the_rest(self):
        store = SyncStore(self.path, clock=lambda: 99.9)
        for peer in ("one", "two"):
            store.record(peer, {record_key("SFC", "sha256:x", ".srm"): A})
            store.record_play_time(peer, {play_key("SFC", "sha256:x"): 60, play_key("PS", "name:a|b:9"): 70})
        self.assertEqual(store.play_time_roms(), {"sha256:x", "name:a|b:9"})
        store.forget_play_time({"sha256:x", "sha256:never shared"})
        for read in (store, SyncStore(self.path)):
            self.assertEqual(read.play_time_roms(), {"name:a|b:9"})
            for peer in ("one", "two"):
                self.assertIsNone(read.play_base(peer, play_key("SFC", "sha256:x")))
                self.assertEqual(read.play_base(peer, play_key("PS", "name:a|b:9")), 70)
                self.assertEqual(read.base(peer, record_key("SFC", "sha256:x", ".srm")), A)

    def test_forgetting_what_was_never_agreed_writes_nothing(self):
        SyncStore(self.path).forget_play_time({"sha256:x"})
        self.assertFalse(self.path.exists())

    def test_forgetting_that_cannot_be_written_is_an_error(self):
        store = SyncStore(self.path)
        store.record_play_time("peer", {play_key("SFC", "sha256:x"): 60})
        with mock.patch.object(save_sync, "atomic_write_text", side_effect=OSError("full")):
            with self.assertRaises(OSError):
                store.forget_play_time({"sha256:x"})
        self.assertEqual(store.play_base("peer", play_key("SFC", "sha256:x")), 60)


if __name__ == "__main__":
    unittest.main()
