"""Filling game metadata from ScreenScraper (issue 1024). No network."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from openemux.core import metadata_lookup, screenscraper
from openemux.core.game_metadata import MetadataStore

ON = {"providers": [{"id": "libretro", "enabled": True}, {"id": "screenscraper", "enabled": True}],
      "screenscraper_devid": "dev", "screenscraper_devpassword": "pw", "region_priority": ["USA"]}
OFF = {"providers": [{"id": "screenscraper", "enabled": False}]}


def rom(name, added=0.0):
    return {"path": f"/roms/GBA/{name}.gba", "console": "GBA", "name": name, "added": added}


class GateTests(unittest.TestCase):
    def test_provider_enabled(self):
        self.assertTrue(metadata_lookup.provider_enabled(ON))
        self.assertFalse(metadata_lookup.provider_enabled(OFF))
        self.assertFalse(metadata_lookup.provider_enabled({}))
        self.assertFalse(metadata_lookup.provider_enabled(None))

    def test_lookup_available_needs_credentials_too(self):
        self.assertTrue(metadata_lookup.lookup_available(ON))
        self.assertFalse(metadata_lookup.lookup_available(OFF))
        with patch("openemux.core.cover_sync.embedded_credentials.get_embedded_dev_credentials",
                   return_value=("", "")):
            self.assertFalse(metadata_lookup.lookup_available({"providers": ON["providers"]}))


class StoreTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.store = MetadataStore(Path(self._tmp.name) / "game_metadata.json")


class PendingTests(StoreTestCase):
    def test_only_new_games_never_looked_up(self):
        old, new, done = rom("Old", 10.0), rom("New", 200.0), rom("Done", 300.0)
        self.store.merge_lookup(done["path"], {}, lookup={"status": "not_found"})
        self.assertEqual(metadata_lookup.pending_automatic([old, new, done], self.store, 100.0), [new])
        self.assertEqual(metadata_lookup.pending_automatic([new], self.store, 0), [])
        self.assertEqual(metadata_lookup.pending_automatic([{"path": "/x", "added": None}], self.store, 1.0), [])
        # A game the library already held is not new, whatever its ctime says.
        self.assertEqual(metadata_lookup.pending_automatic([new], self.store, 100.0, {new["path"]}), [])


class LookupOneTests(StoreTestCase):
    def lookup(self, answer, **kwargs):
        with patch.object(screenscraper, "lookup_game_metadata", return_value=answer) as call:
            result = metadata_lookup.lookup_one(rom("Game"), self.store, ON, **kwargs)
        return result, call

    def test_found_fills_and_records(self):
        (changed, record), call = self.lookup(({"title": "Other", "developer": "Square"}, "checksum", "ok"))
        self.assertEqual(changed, ["developer"])
        self.assertEqual((record["status"], record["by"]), ("found", "checksum"))
        self.assertEqual(self.store.get(rom("Game")["path"]), {"developer": "Square"})
        self.assertEqual(call.call_args.kwargs["region_priority"], ["USA"])

    def test_not_found_and_error_are_recorded(self):
        (_changed, record), _ = self.lookup(({}, None, screenscraper.STATUS_NOT_FOUND))
        self.assertEqual(record["status"], "not_found")
        (_changed, record), _ = self.lookup(({}, None, screenscraper.STATUS_QUOTA))
        self.assertEqual(record["status"], "error")

    def test_fetch_fields_writes_nothing(self):
        with patch.object(screenscraper, "lookup_game_metadata",
                          return_value=({"title": "T", "developer": "Square"}, "name", "ok")):
            fields, record = metadata_lookup.fetch_fields(rom("Game"), ON)
        self.assertEqual(fields, {"developer": "Square"})
        self.assertEqual((record["status"], record["by"]), ("found", "name"))
        self.assertNotIn(rom("Game")["path"], self.store)

    def test_a_hack_version_goes_to_hack_version(self):
        # The stored switch (issue 1086): the version found is the hack's.
        self.store.set_fields(rom("Game")["path"], {"rom_hack": "1"})
        (changed, _record), _ = self.lookup(({"version": "v1.2", "region": "USA"}, "name", "ok"))
        self.assertEqual(sorted(changed), ["hack_version", "region"])
        self.assertEqual(self.store.value(rom("Game")["path"], "hack_version"), "v1.2")
        self.assertEqual(self.store.value(rom("Game")["path"], "version"), "")

    def test_fetch_fields_routes_a_hack_version(self):
        answer = ({"version": "1.2"}, "name", "ok")
        with patch.object(screenscraper, "lookup_game_metadata", return_value=answer):
            plain, _ = metadata_lookup.fetch_fields(rom("Game"), ON)
            asked, _ = metadata_lookup.fetch_fields(rom("Game"), ON, hack=True)
            tagged, _ = metadata_lookup.fetch_fields(rom("Game (Hack)"), ON)
        self.assertEqual(plain, {"version": "1.2"})
        self.assertEqual(asked, {"hack_version": "1.2"})
        # A hack tag in the file name turns the switch on too.
        self.assertEqual(tagged, {"hack_version": "1.2", "rom_hack": "1"})
        # Only when ScreenScraper answered: a failed lookup sets nothing.
        with patch.object(screenscraper, "lookup_game_metadata", return_value=({}, None, "error")):
            failed, _ = metadata_lookup.fetch_fields(rom("Game (Hack)"), ON)
        self.assertEqual(failed, {})

    def test_a_rom_patch_is_a_hack_looked_up_by_name(self):
        # Issue 1169: the patch file's own checksum identifies nothing.
        patched = dict(rom("Game (Translation)"), path="/roms/GBA/Game (Translation).ips",
                       patch={"format": "ips", "base": "/roms/GBA/Game.gba"})
        answer = ({"version": "1.2"}, "name", "ok")
        with patch.object(screenscraper, "lookup_game_metadata", return_value=answer) as lookup:
            fields, _ = metadata_lookup.fetch_fields(patched, ON)
        self.assertIsNone(lookup.call_args.kwargs["rom_path"])
        self.assertEqual(fields, {"hack_version": "1.2", "rom_hack": "1"})

    def test_overwrite_is_passed_on(self):
        self.store.set_fields(rom("Game")["path"], {"developer": "Mine"})
        (changed, _record), _ = self.lookup(({"developer": "Square"}, "name", "ok"), overwrite=True)
        self.assertEqual(changed, ["developer"])


class RunTests(StoreTestCase):
    def test_every_game_is_asked_and_counted(self):
        answers = iter([({"developer": "A"}, "checksum", "ok"), ({}, None, "not_found")])
        progress = []
        with patch.object(screenscraper, "lookup_game_metadata", side_effect=lambda *a, **k: next(answers)):
            summary = metadata_lookup.run_lookup(
                [rom("A"), rom("B")], self.store, ON, progress=lambda done, total: progress.append((done, total))
            )
        self.assertEqual(progress, [(1, 2), (2, 2)])
        self.assertEqual(
            summary,
            {"done": 2, "total": 2, "found": 1, "filled": 1, "cancelled": False, "problem": None},
        )

    def test_cancel_stops_before_the_next_game(self):
        with patch.object(screenscraper, "lookup_game_metadata") as call:
            summary = metadata_lookup.run_lookup([rom("A")], self.store, ON, should_cancel=lambda: True)
        call.assert_not_called()
        self.assertTrue(summary["cancelled"])

    def test_a_closed_latch_stops_the_run(self):
        def answer(*args, quota=None, **kwargs):
            quota.note_status(430)
            return {}, None, screenscraper.STATUS_QUOTA

        with patch.object(screenscraper, "lookup_game_metadata", side_effect=answer) as call:
            summary = metadata_lookup.run_lookup([rom("A"), rom("B")], self.store, ON)
        self.assertEqual(call.call_count, 1)
        self.assertEqual((summary["done"], summary["problem"]), (1, screenscraper.PROBLEM_QUOTA))


class FetchManyTests(StoreTestCase):
    def test_answers_come_back_and_only_records_are_kept(self):
        answers = iter([({"title": "T", "developer": "A"}, "checksum", "ok"), ({}, None, "not_found")])
        progress = []
        with patch.object(screenscraper, "lookup_game_metadata", side_effect=lambda *a, **k: next(answers)):
            found, records, summary = metadata_lookup.fetch_many(
                [rom("A"), rom("B")], ON, progress=lambda done, total: progress.append((done, total))
            )
        self.assertEqual(found, {rom("A")["path"]: {"developer": "A"}})
        self.assertEqual(progress, [(1, 2), (2, 2)])
        self.assertEqual(
            summary,
            {"done": 2, "total": 2, "found": 1, "filled": 1, "cancelled": False, "problem": None},
        )
        self.assertEqual(records[rom("A")["path"]]["status"], "found")
        self.assertEqual(records[rom("B")["path"]]["status"], "not_found")
        # Nothing written, not even the records: the editor keeps them on Apply.
        self.assertNotIn(rom("A")["path"], self.store)

    def test_cancel_and_latch_stop_it(self):
        with patch.object(screenscraper, "lookup_game_metadata") as call:
            found, _records, summary = metadata_lookup.fetch_many([rom("A")], ON, should_cancel=lambda: True)
        call.assert_not_called()
        self.assertEqual(found, {})
        self.assertTrue(summary["cancelled"])

        def answer(*args, quota=None, **kwargs):
            quota.note_status(430)
            return {}, None, screenscraper.STATUS_QUOTA

        with patch.object(screenscraper, "lookup_game_metadata", side_effect=answer) as call:
            _found, _records, summary = metadata_lookup.fetch_many([rom("A"), rom("B")], ON)
        self.assertEqual(call.call_count, 1)
        self.assertEqual(summary["problem"], screenscraper.PROBLEM_QUOTA)


if __name__ == "__main__":
    unittest.main()
