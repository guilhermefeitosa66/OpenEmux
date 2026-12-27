import os
import threading
import unittest
from pathlib import Path

from openemux.core.share import send
from openemux.core.share.manifest import BuiltManifest
from openemux.core.share.protocol import ErrorCode, ShareError
from openemux.core.share.save_sync import SyncStore
from openemux.core.share.send import OutgoingTransfer
from tests.share_fixtures import temp_library


class FakeClient:
    def __init__(self, answers, put_error=None, cancel_error=None, features=("saves_only", "save_sync")):
        self.answers = list(answers)
        self.put_error = put_error
        self.cancel_error = cancel_error
        self.features = list(features)
        self.calls = []

    def info(self):
        return {"features": self.features}

    def offer(self, sender, manifest):
        self.calls.append(("offer",))
        return "offer1", "123456"

    def poll(self, offer_id):
        self.calls.append(("poll",))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def put_file(self, offer_id, item_id, path, size, on_chunk):
        self.calls.append(("put", item_id))
        if callable(self.put_error):
            self.put_error(item_id, on_chunk)
        elif self.put_error is not None:
            raise self.put_error
        for _ in range(2):
            on_chunk(size // 2)

    def cancel(self, offer_id):
        self.calls.append(("cancel",))
        if self.cancel_error is not None:
            raise self.cancel_error


ACCEPTED = {"status": "accepted", "items": [
    {"id": "i1", "action": "send"},
    {"id": "i2", "action": "skip", "reason": "exists_skip"},
    {"id": "i3", "action": "send"},
    {"id": "zz", "action": "send"},
    "junk",
]}


class SendTestCase(unittest.TestCase):
    def setUp(self):
        self.lib = temp_library(self)
        sources = {}
        items = []
        for n in (1, 2, 3, 4):
            path = self.lib.file(f"roms/SFC/f{n}.bin", b"x" * 10)
            sources[f"i{n}"] = path
            items.append({"id": f"i{n}", "kind": "rom", "name": path.name, "size": 10,
                          "mtime": int(path.stat().st_mtime)})
        manifest = {"games": [{"id": "g1", "console": "SFC", "title": "G", "items": items}],
                    "total_size": 40, "file_count": 4}
        self.built = BuiltManifest(manifest, sources)
        self.codes, self.progress, self.done = [], [], []

    def transfer(self, client):
        return OutgoingTransfer(
            client, {"id": "s"}, self.built, on_code=self.codes.append,
            on_progress=self.progress.append, on_done=self.done.append, poll_interval=0,
        )


class FlowTests(SendTestCase):
    def test_accepted_uploads_only_the_send_items_in_order(self):
        client = FakeClient([{"status": "pending"}, ACCEPTED])
        result = self.transfer(client).run()
        self.assertEqual(self.codes, ["123456"])
        self.assertEqual([c for c in client.calls if c[0] == "put"], [("put", "i1"), ("put", "i3")])
        self.assertEqual(result, {"status": "done", "sent": ["i1", "i3"], "skipped": [
            {"item_id": "i2", "reason": "exists_skip"}, {"item_id": "i4", "reason": None},
        ], "outcomes": {}})
        self.assertEqual(self.done, [result])
        self.assertEqual(self.progress[-1], {
            "item_id": "i3", "name": "f3.bin", "bytes": 10, "size": 10, "done_bytes": 20,
            "total_bytes": 20, "files_done": 2, "file_count": 2,
        })

    def test_progress_is_throttled_but_the_last_of_each_file_always_arrives(self):
        # One callback per chunk flooded the main loop on a fast network.
        transfer = OutgoingTransfer(
            FakeClient([ACCEPTED]), {"id": "s"}, self.built, on_progress=self.progress.append,
            poll_interval=0, clock=lambda: 100.0,
        )
        transfer.run()
        # i1: first chunk, then its last; i3: only its last (same instant).
        self.assertEqual([(p["item_id"], p["bytes"]) for p in self.progress],
                         [("i1", 5), ("i1", 10), ("i3", 10)])

    def test_final_answers_other_than_accepted(self):
        for status in ("declined", "expired", "cancelled"):
            self.assertEqual(self.transfer(FakeClient([{"status": status}])).run()["status"], status)

    def test_an_accepted_answer_without_items(self):
        result = self.transfer(FakeClient([{"status": "accepted"}])).run()
        self.assertEqual((result["sent"], len(result["skipped"])), ([], 4))

    def test_an_unknown_status_fails(self):
        client = FakeClient([{"status": "odd"}])
        result = self.transfer(client).run()
        self.assertEqual((result["status"], result["error"]), ("failed", ErrorCode.BAD_REQUEST))
        self.assertIn(("cancel",), client.calls)

    def test_offer_errors(self):
        for code, status in ((ErrorCode.DECLINED, "declined"), (ErrorCode.EXPIRED, "expired"),
                             (ErrorCode.CANCELLED, "cancelled")):
            client = FakeClient([ShareError(code)])
            self.assertEqual(self.transfer(client).run()["status"], status)

    def test_a_client_error_is_reported(self):
        client = FakeClient([ACCEPTED], put_error=ShareError(ErrorCode.INTERNAL, "boom"),
                            cancel_error=ShareError(ErrorCode.UNREACHABLE))
        with self.assertLogs(send.logger, "WARNING"):
            result = self.transfer(client).run()
        self.assertEqual((result["status"], result["error"]), ("failed", ErrorCode.INTERNAL))

    def test_an_unreachable_offer_has_nothing_to_cancel(self):
        class Unreachable(FakeClient):
            def offer(self, sender, manifest):
                raise ShareError(ErrorCode.UNREACHABLE)

        client = Unreachable([])
        with self.assertLogs(send.logger, "WARNING"):
            result = self.transfer(client).run()
        self.assertEqual((result["status"], client.calls), ("failed", []))

    def test_a_cut_connection_after_the_receiver_cancelled(self):
        client = FakeClient([ACCEPTED, {"status": "cancelled"}], put_error=ShareError(ErrorCode.UNREACHABLE))
        with self.assertLogs(send.logger, "WARNING"):
            self.assertEqual(self.transfer(client).run()["status"], "cancelled")
        client = FakeClient([ACCEPTED, ShareError(ErrorCode.UNREACHABLE)],
                            put_error=ShareError(ErrorCode.UNREACHABLE))
        with self.assertLogs(send.logger, "WARNING"):
            self.assertEqual(self.transfer(client).run()["status"], "failed")

    def test_the_receiver_cancels_with_a_410(self):
        client = FakeClient([ACCEPTED], put_error=ShareError(ErrorCode.CANCELLED))
        self.assertEqual(self.transfer(client).run()["status"], "cancelled")


class CancelTests(SendTestCase):
    def test_cancel_before_anything(self):
        transfer = self.transfer(FakeClient([]))
        transfer.cancel()
        self.assertEqual(transfer.run()["status"], "cancelled")
        self.assertEqual(transfer.client.calls, [])

    def test_cancel_mid_upload_tells_the_receiver(self):
        transfer = None

        def put_error(item_id, on_chunk):
            transfer.cancel()
            on_chunk(5)

        client = FakeClient([ACCEPTED], put_error=put_error)
        transfer = self.transfer(client)
        self.assertEqual(transfer.run()["status"], "cancelled")
        self.assertEqual(client.calls[-1], ("cancel",))

    def test_cancel_while_waiting_for_the_answer(self):
        client = FakeClient([{"status": "pending"}] * 1000)
        transfer = OutgoingTransfer(client, {}, self.built, poll_interval=30)
        thread = transfer.start()
        while ("poll",) not in client.calls:
            threading.Event().wait(0.01)
        transfer.cancel()
        thread.join(5)
        self.assertEqual(transfer.result["status"], "cancelled")


class SourceTests(SendTestCase):
    def test_a_source_that_changed_or_vanished(self):
        rewritten = lambda p: os.utime(p, (p.stat().st_mtime + 5, p.stat().st_mtime + 5))
        for change in (lambda p: p.write_bytes(b"short"), lambda p: p.unlink(), rewritten):
            self.setUp()
            change(Path(self.built.sources["i3"]))
            client = FakeClient([ACCEPTED])
            with self.assertLogs(send.logger, "WARNING"):
                result = self.transfer(client).run()
            self.assertEqual((result["status"], result["error"], result["sent"]),
                             ("failed", ErrorCode.SOURCE_CHANGED, ["i1"]))
            self.assertEqual(client.calls[-1], ("cancel",))

    def test_without_callbacks(self):
        transfer = OutgoingTransfer(FakeClient([ACCEPTED]), {}, self.built, poll_interval=0)
        self.assertEqual(transfer.run()["status"], "done")


class SaveSyncTests(unittest.TestCase):
    """Issue 1222: saves go only to a receiver that compares them, and the result is remembered."""

    def setUp(self):
        self.lib = temp_library(self)
        rom = self.lib.file("roms/SFC/Game.sfc", b"rom")
        save = self.lib.file("roms/SFC/Game.srm", b"save")
        other = self.lib.file("roms/SFC/Other.srm", b"other")
        mtime = int(rom.stat().st_mtime)
        games = [
            {"id": "g1", "console": "SFC", "title": "Game", "items": [
                {"id": "r", "kind": "rom", "name": "Game.sfc", "size": 3, "mtime": mtime},
                {"id": "s", "kind": "battery_save", "name": "Game.srm", "size": 4, "mtime": mtime,
                 "sha256": "a" * 64},
            ]},
            {"id": "g2", "console": "SFC", "title": "Other", "match": {"name": "Other.sfc", "size": 1},
             "items": [{"id": "o", "kind": "battery_save", "name": "Other.srm", "size": 5, "mtime": mtime,
                        "sha256": "b" * 64}]},
        ]
        self.built = BuiltManifest({"games": games, "total_size": 12, "file_count": 3},
                                   {"r": rom, "s": save, "o": other})
        self.built.save_keys = {"s": "key-s", "o": "key-o"}
        self.offered = []

    def client(self, answers, features=("saves_only", "save_sync")):
        client = FakeClient(answers, features=features)
        offer = client.offer

        def recording(sender, manifest):
            self.offered.append(manifest)
            return offer(sender, manifest)

        client.offer = recording
        return client

    def test_a_receiver_without_save_sync_gets_no_saves(self):
        answer = {"status": "accepted", "items": [{"id": "r", "action": "send"}]}
        result = OutgoingTransfer(self.client([answer], features=()), {}, self.built, poll_interval=0).run()
        [manifest] = self.offered
        self.assertEqual([[i["id"] for i in g["items"]] for g in manifest["games"]], [["r"]])
        self.assertEqual((manifest["file_count"], manifest["total_size"]), (1, 3))
        self.assertEqual(result["skipped"][:2], [{"item_id": "s", "reason": "peer_outdated"},
                                                 {"item_id": "o", "reason": "peer_outdated"}])
        self.assertEqual(result["sent"], ["r"])

    def test_a_receiver_without_saves_only_gets_the_saves_of_the_games_it_is_sent(self):
        answer = {"status": "accepted", "items": [{"id": "r", "action": "send"}]}
        OutgoingTransfer(self.client([answer], features=("save_sync",)), {}, self.built, poll_interval=0).run()
        [manifest] = self.offered
        self.assertEqual([[i["id"] for i in g["items"]] for g in manifest["games"]], [["r", "s"]])

    def test_nothing_left_to_offer_ends_at_once(self):
        self.built.manifest["games"] = self.built.manifest["games"][1:]
        client = self.client([], features=())
        result = OutgoingTransfer(client, {}, self.built, poll_interval=0).run()
        self.assertEqual(self.offered, [])
        self.assertEqual((result["status"], result["skipped"]), ("done", [{"item_id": "o",
                                                                           "reason": "peer_outdated"}]))

    def test_the_outcomes_are_reported_and_remembered(self):
        answer = {"status": "accepted", "items": [
            {"id": "r", "action": "skip", "reason": "exists_skip"},
            {"id": "s", "action": "send", "outcome": "replaced"},
            {"id": "o", "action": "skip", "reason": "identical", "outcome": "identical"},
        ]}
        sync = SyncStore(self.lib.root / "sync.json")
        transfer = OutgoingTransfer(self.client([answer]), {}, self.built, poll_interval=0, sync=sync,
                                    peer_id="peer")
        result = transfer.run()
        self.assertEqual(result["outcomes"], {"s": "replaced", "o": "identical"})
        self.assertEqual((sync.base("peer", "key-s"), sync.base("peer", "key-o")), ("a" * 64, "b" * 64))

    def test_an_outcome_for_anything_but_a_save_is_ignored(self):
        answer = {"status": "accepted", "items": [{"id": "r", "action": "send", "outcome": "placed"},
                                                  {"id": "s", "action": "send", "outcome": "bogus"}]}
        result = OutgoingTransfer(self.client([answer]), {}, self.built, poll_interval=0).run()
        self.assertEqual(result["outcomes"], {})


class PlayTimeTests(unittest.TestCase):
    """Issue 1336: the receiver's play time comes back in its answer and is merged here."""

    def setUp(self):
        self.lib = temp_library(self)
        self.rom = self.lib.file("roms/SFC/Game.sfc", b"rom")
        other = self.lib.file("roms/SFC/Other.sfc", b"other")
        mtime = int(self.rom.stat().st_mtime)
        games = [
            {"id": "g1", "console": "SFC", "title": "Game",
             "metadata": {"playtime_seconds": 8 * 3600, "playtime_base_seconds": 5 * 3600},
             "items": [{"id": "r", "kind": "rom", "name": "Game.sfc", "size": 3, "mtime": mtime}]},
            {"id": "g2", "console": "SFC", "title": "Other",
             "items": [{"id": "o", "kind": "rom", "name": "Other.sfc", "size": 5, "mtime": mtime}]},
        ]
        self.built = BuiltManifest({"games": games, "total_size": 8, "file_count": 2},
                                   {"r": self.rom, "o": other}, keys={"g1": str(self.rom), "g2": str(other)})
        self.built.play_keys = {"g1": "SFC|game"}
        self.sync = SyncStore(self.lib.root / "sync.json")
        self.merged = []

    def run_with(self, games, answers=None, **kwargs):
        answer = {"status": "accepted", "items": [{"id": "r", "action": "skip", "reason": "exists_skip"},
                                                  {"id": "o", "action": "send"}]}
        if games is not None:
            answer["games"] = games
        kwargs.setdefault("on_play_time", lambda *args: self.merged.append(args))
        client = FakeClient(answers or [answer])
        return OutgoingTransfer(client, {}, self.built, poll_interval=0, sync=self.sync, peer_id="peer",
                                **kwargs).run()

    def test_both_played_since_the_last_sync(self):
        result = self.run_with([{"id": "g1", "playtime_seconds": 7 * 3600, "playtime_base_seconds": 5 * 3600}])
        self.assertEqual(result["status"], "done")
        self.assertEqual(self.merged, [(self.rom, 10 * 3600, 8 * 3600)])
        self.assertEqual(self.sync.play_base("peer", "SFC|game"), 10 * 3600)

    def test_records_that_differ_merge_by_the_larger_value(self):
        self.run_with([{"id": "g1", "playtime_seconds": 9 * 3600, "playtime_base_seconds": 4 * 3600}])
        self.assertEqual(self.merged, [(self.rom, 9 * 3600, 8 * 3600)])

    def test_a_receiver_with_no_record_merges_by_the_larger_value(self):
        self.run_with([{"id": "g1", "playtime_seconds": 7 * 3600, "playtime_base_seconds": "x"}])
        self.assertEqual(self.merged, [(self.rom, 8 * 3600, 8 * 3600)])

    def test_unusable_answers_merge_nothing(self):
        self.run_with(["junk", {"id": "zz", "playtime_seconds": 1}, {"id": "g2", "playtime_seconds": 1},
                       {"id": "g1", "playtime_seconds": -1}, {"id": "g1", "playtime_seconds": True}])
        self.run_with("junk")
        self.run_with(None)
        self.assertEqual(self.merged, [])
        self.assertIsNone(self.sync.play_base("peer", "SFC|game"))

    def test_a_game_without_a_play_key_is_merged_but_not_recorded(self):
        self.built.play_keys = {}
        self.run_with([{"id": "g1", "playtime_seconds": 0}])
        self.assertEqual(self.merged, [(self.rom, 8 * 3600, 8 * 3600)])
        self.assertIsNone(self.sync.play_base("peer", "SFC|game"))

    def test_without_the_library_hook_nothing_is_merged_or_recorded(self):
        self.run_with([{"id": "g1", "playtime_seconds": 7 * 3600}], on_play_time=None)
        self.assertIsNone(self.sync.play_base("peer", "SFC|game"))

    def test_a_hook_that_fails_is_logged_and_not_recorded(self):
        def fail(*args):
            raise RuntimeError("boom")

        with self.assertLogs(send.logger, "ERROR"):
            result = self.run_with([{"id": "g1", "playtime_seconds": 1}], on_play_time=fail)
        self.assertEqual(result["status"], "done")
        self.assertIsNone(self.sync.play_base("peer", "SFC|game"))

    def test_a_failed_upload_merges_nothing(self):
        answer = {"status": "accepted", "items": [{"id": "o", "action": "send"}],
                  "games": [{"id": "g1", "playtime_seconds": 1}]}
        client = FakeClient([answer], put_error=ShareError(ErrorCode.INTERNAL, "commit failed"))
        result = OutgoingTransfer(client, {}, self.built, poll_interval=0, sync=self.sync, peer_id="peer",
                                  on_play_time=lambda *args: self.merged.append(args)).run()
        self.assertEqual(result["status"], "failed")
        self.assertEqual(self.merged, [])

    def test_without_a_sync_record_the_library_still_gets_it(self):
        self.sync = None
        self.run_with([{"id": "g1", "playtime_seconds": 1}])
        self.assertEqual(self.merged, [(self.rom, 8 * 3600, 8 * 3600)])


if __name__ == "__main__":
    unittest.main()
