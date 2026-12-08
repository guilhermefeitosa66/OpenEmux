"""Refreshing the library's RetroAchievements data (issue 1026). No network."""

import hashlib
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from openemux.core import achievements_sync as sync
from openemux.core import cheevos_hash
from openemux.core.achievements_cache import AchievementsCache, Progress
from openemux.core.retroachievements import AchievementsStore
from openemux.core.retroachievements_web import WebApiError


class FakeClient:
    def __init__(self, hashes=None, totals=None, games=None, detail=None, error=None):
        self.titles = {}
        self.versions = []
        self.times = {}
        self.hashes = hashes or {}
        self.totals = totals or {}
        self.games = games or {}
        self.detail = detail
        self.error = error
        self.calls = []

    def game_list(self, console_id):
        self.calls.append(("list", console_id))
        if self.error:
            raise self.error
        return self.hashes, self.totals, self.titles

    def game_hashes(self, game_id):
        self.calls.append(("versions", game_id))
        if self.error:
            raise self.error
        return self.versions

    def game_progression(self, game_id):
        self.calls.append(("times", game_id))
        if self.error:
            raise self.error
        return self.times

    def completion_progress(self):
        self.calls.append(("progress",))
        return self.games

    def game_progress(self, game_id):
        self.calls.append(("game", game_id))
        if self.error:
            raise self.error
        return self.detail


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.cache = AchievementsCache(self.root / "achievements.json")
        cheevos_hash.forget()
        self.rom = self.root / "a.gba"
        self.rom.write_bytes(b"game")
        self.md5 = hashlib.md5(b"game").hexdigest()
        self.roms = [
            {"path": str(self.rom), "console": "GBA"},
            {"path": str(self.root / "missing.gba"), "console": "GBA"},
            {"path": str(self.root / "x.iso"), "console": "GC"},
            {"path": str(self.root / "y.bin"), "console": "UNKNOWN"},
        ]

    def tearDown(self):
        self._tmp.cleanup()


class RefreshTests(Base):
    def test_a_first_refresh_hashes_lists_and_reads_progress(self):
        client = FakeClient({self.md5: 5}, {5: 30}, {5: {"total": 30, "awarded": 6}})
        seen = []
        outcome, error = sync.run_refresh(self.cache, client, self.roms, progress=lambda d, t: seen.append((d, t)),
                                          now=lambda: 1000.0)
        self.assertEqual((outcome, error), (sync.DONE, None))
        self.assertEqual(client.calls, [("list", 5), ("progress",)])
        self.assertEqual(self.cache.progress_for(str(self.rom)), Progress(5, 30, 6, 0))
        self.assertEqual(seen[-1], (4, 4))

    def test_a_second_refresh_reads_nothing_it_has(self):
        client = FakeClient({self.md5: 5}, {5: 30}, {})
        sync.run_refresh(self.cache, client, self.roms, now=lambda: 1000.0)
        client.calls.clear()
        with mock.patch.object(cheevos_hash, "game_hash", side_effect=AssertionError("hashed again")):
            sync.run_refresh(self.cache, client, self.roms, now=lambda: 1060.0)
        self.assertEqual(client.calls, [])
        sync.run_refresh(self.cache, client, self.roms, force=True, now=lambda: 1070.0)
        self.assertEqual(client.calls, [("progress",)])

    def test_old_copies_are_asked_for_again(self):
        client = FakeClient({self.md5: 5}, {5: 30}, {})
        sync.run_refresh(self.cache, client, self.roms, now=lambda: 1000.0)
        client.calls.clear()
        later = 1000.0 + sync.INDEX_TTL_SECONDS + 1
        sync.run_refresh(self.cache, client, self.roms, now=lambda: later)
        self.assertEqual(client.calls, [("list", 5), ("progress",)])

    def test_a_failure_keeps_the_cache(self):
        error = WebApiError("HTTP 429", status=429)
        with self.assertLogs("openemux.core.achievements_sync", "INFO"):
            outcome, got = sync.run_refresh(self.cache, FakeClient(error=error), self.roms, now=lambda: 1.0)
        self.assertEqual((outcome, got), (sync.FAILED, error))

    def test_a_refresh_writes_the_file_once(self):
        # Issue 1050: the hashes and the progress in one write at the end,
        # failed refreshes included; a console's game list as it arrives.
        client = FakeClient({self.md5: 5}, {5: 30}, {5: {"total": 30, "awarded": 6}})
        with mock.patch.object(self.cache, "save", wraps=self.cache.save) as save:
            sync.run_refresh(self.cache, client, self.roms, now=lambda: 1000.0)
        self.assertEqual(save.call_count, 2)
        self.assertEqual(AchievementsCache(self.cache.cache_file).progress_for(str(self.rom)).awarded, 6)
        with mock.patch.object(self.cache, "save") as save, \
                self.assertLogs("openemux.core.achievements_sync", "INFO"):
            self.cache.forget(str(self.rom))
            save.reset_mock()
            sync.run_refresh(self.cache, FakeClient(error=WebApiError("down")), self.roms, now=lambda: 1.0)
        save.assert_called_once()

    def test_cancelled_while_hashing(self):
        cancel = threading.Event()
        cancel.set()
        client = FakeClient()
        self.assertEqual(sync.run_refresh(self.cache, client, self.roms, cancel), (sync.CANCELLED, None))
        self.assertEqual(client.calls, [])

    def test_cancelled_between_requests(self):
        cancel = threading.Event()
        client = FakeClient({self.md5: 5}, {5: 30})
        original = client.game_list

        def list_then_cancel(console_id):
            cancel.set()
            return original(console_id)

        client.game_list = list_then_cancel
        self.assertEqual(sync.run_refresh(self.cache, client, self.roms, cancel, now=lambda: 1.0),
                         (sync.CANCELLED, None))
        self.assertEqual(client.calls, [("list", 5)])

    def test_cancelled_before_a_console_list(self):
        cancel = threading.Event()
        other = self.root / "b.nes"
        other.write_bytes(b"nes")
        roms = self.roms + [{"path": str(other), "console": "FC"}]
        client = FakeClient({self.md5: 5}, {5: 30})
        original = client.game_list

        def list_then_cancel(console_id):
            cancel.set()
            return original(console_id)

        client.game_list = list_then_cancel
        self.assertEqual(sync.run_refresh(self.cache, client, roms, cancel, now=lambda: 1.0)[0], sync.CANCELLED)
        self.assertEqual(len(client.calls), 1)


class CancelWritesTests(Base):
    def test_a_progress_answer_after_a_cancel_is_dropped(self):
        cancel = threading.Event()
        client = FakeClient({self.md5: 5}, {5: 30}, {5: {"total": 30, "awarded": 6}})
        original = client.completion_progress

        def progress_then_cancel():
            cancel.set()
            return original()

        client.completion_progress = progress_then_cancel
        self.assertEqual(sync.run_refresh(self.cache, client, self.roms, cancel, now=lambda: 1.0)[0],
                         sync.CANCELLED)
        self.assertIsNone(self.cache.progress_age(2.0))

    def test_a_game_answer_after_a_cancel_is_dropped(self):
        cancel = threading.Event()
        cancel.set()
        client = FakeClient(detail={"total": 1, "awarded": 1})
        self.assertEqual(sync.refresh_game(self.cache, client, 5, cancel=cancel), (False, None))
        self.assertIsNone(self.cache.details(5))


class GameTests(Base):
    def test_refresh_one_game(self):
        detail = {"total": 2, "awarded": 1, "achievements": []}
        self.assertEqual(sync.refresh_game(self.cache, FakeClient(detail=detail), 5, now=lambda: 9.0), (True, None))
        self.assertEqual(self.cache.details(5)["fetched_at"], 9.0)
        self.assertEqual(AchievementsCache(self.cache.cache_file).details(5)["fetched_at"], 9.0)

    def test_a_failed_game(self):
        error = WebApiError("down")
        with self.assertLogs("openemux.core.achievements_sync", "INFO"):
            self.assertEqual(sync.refresh_game(self.cache, FakeClient(error=error), 5), (False, error))


class PublicDataTests(Base):
    """Issue 1172: a game's supported versions and median times."""

    def test_the_titles_go_into_the_index(self):
        client = FakeClient({self.md5: 5}, {5: 30}, {})
        client.titles = {5: "Chrono"}
        sync.run_refresh(self.cache, client, self.roms, now=lambda: 1000.0)
        self.assertEqual(self.cache.titles(5), {5: "Chrono"})

    def test_versions_and_times(self):
        client = FakeClient()
        client.versions = [{"md5": "aa", "name": "A (USA).gba", "labels": [], "patch_url": ""}]
        client.times = {"beat": 3600, "beat_hardcore": None, "complete": None, "master": None}
        self.assertEqual(sync.refresh_versions(self.cache, client, 5, now=lambda: 9.0), (True, None))
        self.assertEqual(sync.refresh_times(self.cache, client, 5, now=lambda: 9.0), (True, None))
        self.assertEqual(client.calls, [("versions", 5), ("times", 5)])
        self.assertEqual(self.cache.versions(5), (client.versions, 9.0))
        self.assertEqual(self.cache.times(5), (client.times, 9.0))

    def test_a_failure_keeps_what_was_there(self):
        error = WebApiError("down")
        with self.assertLogs("openemux.core.achievements_sync", "INFO"):
            self.assertEqual(sync.refresh_versions(self.cache, FakeClient(error=error), 5), (False, error))
        self.assertIsNone(self.cache.versions(5))

    def test_an_answer_after_a_cancel_is_dropped(self):
        cancel = threading.Event()
        cancel.set()
        self.assertEqual(sync.refresh_times(self.cache, FakeClient(), 5, cancel=cancel), (False, None))
        self.assertIsNone(self.cache.times(5))

    def test_is_fresh(self):
        self.assertFalse(sync.is_fresh(None, 10))
        self.assertTrue(sync.is_fresh(([], 5.0), 10))
        self.assertFalse(sync.is_fresh(([], 5.0), 5.0 + sync.PUBLIC_TTL_SECONDS))
        # A clock that went back is not trusted.
        self.assertFalse(sync.is_fresh(([], 50.0), 10))


class HelperTests(Base):
    def test_library_enabled_needs_an_account_and_a_key(self):
        store = AchievementsStore(self.root / "cheevos.config")
        self.assertFalse(sync.library_enabled(None))
        self.assertFalse(sync.library_enabled(store))
        store.set_account("player", "token")
        self.assertFalse(sync.library_enabled(store))
        store.set_web_api_key("key")
        self.assertTrue(sync.library_enabled(store))
        client = sync.client_for(store)
        self.assertEqual((client.username, client.api_key), ("player", "key"))

    def test_points_and_completion(self):
        detail = {"achievements": [
            {"points": 5, "earned": "2026-01-01"},
            {"points": 10, "earned_hardcore": "2026-01-02"},
            {"points": 25},
            {},
        ]}
        self.assertEqual(sync.points(detail), (15, 40))
        self.assertEqual(sync.points({}), (0, 0))
        self.assertEqual(sync.completion(None), 0.0)
        self.assertEqual(sync.completion(Progress(1, 0, 0, 0)), 0.0)
        self.assertEqual(sync.completion(Progress(1, 4, 1, 0)), 0.25)
        self.assertEqual(sync.completion(Progress(1, 4, 9, 0)), 1.0)


if __name__ == "__main__":
    unittest.main()


class RomPatchHashingTests(Base):
    """A ROM patch is hashed with its base, and only with one (issue 1169)."""

    def test_a_patch_is_hashed_as_the_patched_game(self):
        hack = self.root / "Hack.ips"
        hack.write_bytes(b"PATCH" + b"\0\0\0\0\1Z" + b"EOF")
        roms = [
            {"path": str(hack), "console": "GBA", "patch": {"format": "ips", "base": str(self.rom)}},
            {"path": str(hack), "console": "GBA", "patch": {"format": "ips", "base": ""}},
        ]
        consoles = sync.hash_roms(self.cache, roms)
        self.assertEqual(consoles, {5})
        known, value = self.cache.hash_for(str(hack), sync._stamp(str(hack)) + sync._stamp(str(self.rom)) + [str(self.rom)])
        self.assertTrue(known)
        self.assertEqual(value, hashlib.md5(b"Zame").hexdigest())

    def test_a_missing_base_skips_the_patch(self):
        hack = self.root / "Hack.ips"
        hack.write_bytes(b"PATCHEOF")
        roms = [{"path": str(hack), "console": "GBA", "patch": {"format": "ips", "base": str(self.root / "gone.gba")}}]
        self.assertEqual(sync.hash_roms(self.cache, roms), set())
