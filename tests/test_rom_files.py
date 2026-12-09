"""One store for what is known about each game's file (issue 1272)."""

import json
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from openemux.core import rom_files
from openemux.core.rom_files import FINGERPRINT, IDENTITY, RomFileStore

PRINT = {"dev": 1, "ino": 2, "size": 3, "quick": "q", "stamp": "s", "console": "SFC", "name": "Game"}
SUMS = {"stamp": "1:2", "kind": "none"}


class _Folder(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.file = self.root / "rom_files.json"
        self.addCleanup(rom_files.forget_stores)

    def saved(self):
        return json.loads(self.file.read_text(encoding="utf-8"))


class SectionTests(_Folder):
    def test_an_absent_file_is_an_empty_store(self):
        store = RomFileStore(self.file)
        self.assertIsNone(store.get("/a.sfc", IDENTITY))
        self.assertEqual(store.section(FINGERPRINT), {})
        self.assertFalse(self.file.exists())

    def test_sections_live_side_by_side_and_round_trip(self):
        store = RomFileStore(self.file)
        store.put("/a.sfc", IDENTITY, SUMS)
        store.put("/a.sfc", FINGERPRINT, PRINT)
        self.assertEqual(self.saved(), {"/a.sfc": {"fingerprint": PRINT, "identity": SUMS}})
        again = RomFileStore(self.file)
        self.assertEqual(again.get("/a.sfc", IDENTITY), SUMS)
        self.assertEqual(again.section(FINGERPRINT), {"/a.sfc": PRINT})

    def test_a_copy_never_reaches_the_store(self):
        store = RomFileStore(self.file)
        value = dict(SUMS)
        store.put("/a.sfc", IDENTITY, value, save=False)
        value["kind"] = "file"
        store.get("/a.sfc", IDENTITY)["kind"] = "disc"
        self.assertEqual(store.get("/a.sfc", IDENTITY), SUMS)
        self.assertFalse(self.file.exists())

    def test_drop_keeps_the_other_section_and_the_last_one_drops_the_game(self):
        store = RomFileStore(self.file)
        store.put("/a.sfc", IDENTITY, SUMS, save=False)
        store.put("/a.sfc", FINGERPRINT, PRINT, save=False)
        self.assertTrue(store.drop("/a.sfc", IDENTITY))
        self.assertEqual(self.saved(), {"/a.sfc": {"fingerprint": PRINT}})
        self.assertFalse(store.drop("/a.sfc", IDENTITY))
        self.assertFalse(store.drop("/b.sfc", IDENTITY))
        self.assertTrue(store.drop("/a.sfc", FINGERPRINT, save=False))
        self.assertEqual(self.saved(), {"/a.sfc": {"fingerprint": PRINT}})
        store.save()
        self.assertEqual(self.saved(), {})

    def test_update_changes_a_section_in_one_step(self):
        store = RomFileStore(self.file)
        store.put("/a.sfc", IDENTITY, SUMS, save=False)
        seen = []

        def filled(value):
            seen.append(value)
            return {**value, "filled": True}

        self.assertTrue(store.update("/a.sfc", IDENTITY, filled))
        self.assertEqual(self.saved(), {"/a.sfc": {"identity": {**SUMS, "filled": True}}})
        # The callable gets a copy, and None leaves the entry alone.
        seen[0]["kind"] = "disc"
        self.assertFalse(store.update("/a.sfc", IDENTITY, lambda value: None))
        self.assertEqual(store.get("/a.sfc", IDENTITY), {**SUMS, "filled": True})
        self.assertFalse(store.update("/b.sfc", IDENTITY, filled))
        self.assertFalse(store.update("/a.sfc", FINGERPRINT, filled))
        self.assertTrue(store.update("/a.sfc", IDENTITY, lambda value: SUMS, save=False))
        self.assertEqual(self.saved(), {"/a.sfc": {"identity": {**SUMS, "filled": True}}})
        self.assertEqual(store.get("/a.sfc", IDENTITY), SUMS)

    def test_a_load_that_fails_is_tried_again_not_left_empty(self):
        self.file.write_text(json.dumps({"/a.sfc": {"identity": SUMS}}), encoding="utf-8")
        store = RomFileStore(self.file)
        with mock.patch.object(store, "_load", side_effect=RuntimeError("bug")):
            with self.assertRaises(RuntimeError):
                store.get("/a.sfc", IDENTITY)
        self.assertEqual(store.get("/a.sfc", IDENTITY), SUMS)

    def test_move_carries_one_section(self):
        store = RomFileStore(self.file)
        store.put("/a.sfc", IDENTITY, SUMS, save=False)
        store.put("/a.sfc", FINGERPRINT, PRINT, save=False)
        self.assertTrue(store.move("/a.sfc", "/b.sfc", IDENTITY))
        self.assertEqual(self.saved(), {"/a.sfc": {"fingerprint": PRINT}, "/b.sfc": {"identity": SUMS}})
        renamed = dict(PRINT, name="Renamed")
        self.assertTrue(store.move("/a.sfc", "/b.sfc", FINGERPRINT, renamed, save=False))
        self.assertEqual(store.get("/b.sfc", FINGERPRINT), renamed)
        self.assertIsNone(store.get("/a.sfc", FINGERPRINT))
        self.assertFalse(store.move("/a.sfc", "/c.sfc", FINGERPRINT))
        self.assertFalse(store.move("/b.sfc", "/c.sfc", "other"))

    def test_replace_section_saves_only_a_change(self):
        store = RomFileStore(self.file)
        store.put("/a.sfc", IDENTITY, SUMS, save=False)
        store.put("/a.sfc", FINGERPRINT, PRINT, save=False)
        store.put("/b.sfc", FINGERPRINT, PRINT, save=False)
        with mock.patch.object(rom_files, "atomic_write_text") as write:
            self.assertFalse(store.replace_section(FINGERPRINT, {"/a.sfc": PRINT, "/b.sfc": PRINT}))
        write.assert_not_called()
        self.assertTrue(store.replace_section(FINGERPRINT, {"/c.sfc": PRINT}))
        self.assertEqual(self.saved(), {"/a.sfc": {"identity": SUMS}, "/c.sfc": {"fingerprint": PRINT}})

    def test_paths_are_saved_in_stored_form(self):
        store = RomFileStore(self.file)
        with mock.patch.object(rom_files, "to_stored_path", side_effect=lambda path: "@" + path):
            store.put("/a.sfc", IDENTITY, SUMS)
        self.assertEqual(list(self.saved()), ["@/a.sfc"])
        with mock.patch.object(rom_files, "from_stored_path", side_effect=lambda key: key.lstrip("@")):
            self.assertEqual(RomFileStore(self.file).get("/a.sfc", IDENTITY), SUMS)

    def test_what_is_not_a_section_is_skipped(self):
        self.file.write_text(json.dumps({
            "/a.sfc": {"identity": SUMS, "unknown": 1},
            "/b.sfc": {"unknown": 1},
            "/c.sfc": "text",
        }), encoding="utf-8")
        store = RomFileStore(self.file)
        self.assertEqual(store.section(IDENTITY), {"/a.sfc": SUMS})
        self.assertIsNone(store.get("/b.sfc", IDENTITY))

    def test_a_broken_file_is_set_aside(self):
        for text in ("{oops", "[]"):
            with self.subTest(text=text):
                self.file.write_text(text, encoding="utf-8")
                with self.assertLogs("openemux.core.state_recovery", "ERROR"):
                    self.assertEqual(RomFileStore(self.file).section(IDENTITY), {})

    def test_a_failed_save_is_not_fatal(self):
        store = RomFileStore(self.file)
        with mock.patch.object(rom_files, "atomic_write_text", side_effect=OSError("full")):
            with self.assertLogs(rom_files.logger, "INFO"):
                store.put("/a.sfc", IDENTITY, SUMS)
        self.assertEqual(store.get("/a.sfc", IDENTITY), SUMS)

    def test_saves_from_two_threads_keep_every_entry(self):
        store = RomFileStore(self.file)

        def put(prefix):
            for number in range(40):
                store.put(f"/{prefix}{number}.sfc", IDENTITY, SUMS)

        threads = [threading.Thread(target=put, args=(prefix,)) for prefix in "ab"]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(len(self.saved()), 80)


class MigrationTests(_Folder):
    def legacy(self, section, data):
        path = RomFileStore.legacy_file(mock.Mock(store_file=self.file), section)
        path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
        return path

    def test_both_old_files_move_in_and_go(self):
        identity_file = self.legacy(IDENTITY, {"/a.sfc": SUMS})
        prints_file = self.legacy(FINGERPRINT, {"/a.sfc": PRINT, "/b.sfc": PRINT})
        self.assertEqual(identity_file.name, "rom_identity.json")
        self.assertEqual(prints_file.name, "rom_fingerprints.json")
        store = RomFileStore(self.file)
        # Nothing is read until the store is used.
        self.assertTrue(identity_file.exists())
        with self.assertLogs(rom_files.logger, "INFO"):
            self.assertEqual(store.get("/a.sfc", IDENTITY), SUMS)
        self.assertEqual(store.section(FINGERPRINT), {"/a.sfc": PRINT, "/b.sfc": PRINT})
        self.assertEqual(
            self.saved(),
            {"/a.sfc": {"identity": SUMS, "fingerprint": PRINT}, "/b.sfc": {"fingerprint": PRINT}},
        )
        self.assertFalse(identity_file.exists())
        self.assertFalse(prints_file.exists())

    def test_one_old_file_is_enough(self):
        prints_file = self.legacy(FINGERPRINT, {"/a.sfc": PRINT})
        self.assertEqual(RomFileStore(self.file).section(FINGERPRINT), {"/a.sfc": PRINT})
        self.assertFalse(prints_file.exists())

    def test_a_broken_old_file_is_set_aside_and_the_other_kept(self):
        self.legacy(IDENTITY, "{oops")
        self.legacy(FINGERPRINT, {"/a.sfc": PRINT})
        store = RomFileStore(self.file)
        with self.assertLogs("openemux.core.state_recovery", "ERROR"):
            self.assertEqual(store.section(FINGERPRINT), {"/a.sfc": PRINT})
        self.assertEqual(store.section(IDENTITY), {})

    def test_an_unwritten_store_keeps_the_old_files_for_next_time(self):
        prints_file = self.legacy(FINGERPRINT, {"/a.sfc": PRINT})
        store = RomFileStore(self.file)
        with mock.patch.object(rom_files, "atomic_write_text", side_effect=OSError("full")):
            self.assertEqual(store.section(FINGERPRINT), {"/a.sfc": PRINT})
        self.assertTrue(prints_file.exists())
        self.assertEqual(RomFileStore(self.file).section(FINGERPRINT), {"/a.sfc": PRINT})
        self.assertFalse(prints_file.exists())

    def test_an_old_file_that_cannot_be_removed_loses_nothing(self):
        prints_file = self.legacy(FINGERPRINT, {"/a.sfc": PRINT})
        store = RomFileStore(self.file)
        real_unlink = Path.unlink

        def locked(path, *args, **kwargs):
            if path == prints_file:
                raise PermissionError("locked")
            return real_unlink(path, *args, **kwargs)

        with mock.patch.object(Path, "unlink", locked), self.assertLogs(rom_files.logger, "INFO") as logs:
            self.assertEqual(store.section(FINGERPRINT), {"/a.sfc": PRINT})
        self.assertIn("not removed", "\n".join(logs.output))
        store.put("/b.sfc", IDENTITY, SUMS)
        self.assertEqual(self.saved(), {"/a.sfc": {"fingerprint": PRINT}, "/b.sfc": {"identity": SUMS}})
        # The new file wins from now on; the old one is never read again.
        self.assertEqual(RomFileStore(self.file).section(FINGERPRINT), {"/a.sfc": PRINT})

    def test_an_existing_store_ignores_the_old_files(self):
        self.file.write_text(json.dumps({"/b.sfc": {"identity": SUMS}}), encoding="utf-8")
        prints_file = self.legacy(FINGERPRINT, {"/a.sfc": PRINT})
        self.assertEqual(RomFileStore(self.file).section(FINGERPRINT), {})
        self.assertTrue(prints_file.exists())


class SharedTests(_Folder):
    def test_one_store_per_file(self):
        first = rom_files.store_for(self.file)
        self.assertIs(rom_files.store_for(self.file), first)
        self.assertIsNot(rom_files.store_for(self.root / "other.json"), first)
        rom_files.forget_stores()
        self.assertIsNot(rom_files.store_for(self.file), first)

    def test_the_default_file_is_the_named_store(self):
        with mock.patch.object(rom_files, "store_path", return_value=self.file) as named:
            self.assertEqual(rom_files.store_for().store_file, self.file)
            self.assertEqual(RomFileStore().store_file, self.file)
        named.assert_called_with("rom_files")


if __name__ == "__main__":
    unittest.main()
