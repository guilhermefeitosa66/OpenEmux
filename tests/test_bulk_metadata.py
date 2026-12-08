"""The bulk metadata editor's model (issue 1029). No GTK."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from openemux.core import bulk_metadata
from openemux.core.bulk_metadata import (
    MIXED,
    STATE_CLEARED,
    STATE_SET,
    STATE_UNTOUCHED,
    BulkEdit,
)
from openemux.core.filename_pattern import compile_pattern
from openemux.core.game_metadata import MetadataStore

A = "/roms/NES/Contra (USA).nes"
B = "/roms/NES/Contra (Japan).nes"
C = "/roms/NES/Gradius.nes"


def roms(*paths):
    return [{"path": path, "console": "FC", "name": Path(path).stem} for path in paths]


class BulkEditTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.store = MetadataStore(Path(self._tmp.name) / "game_metadata.json")
        self.store.set_fields(A, {"developer": "Konami", "region": "USA", "notes": "mine"})
        self.store.set_fields(B, {"developer": "Konami", "region": "Japan"})

    def edit(self, *paths):
        return BulkEdit(self.store, roms(*(paths or (A, B, C))))


class SharedTests(BulkEditTestCase):
    def test_shared_mixed_and_all_empty(self):
        edit = self.edit(A, B)
        self.assertEqual(edit.shared("developer"), "Konami")
        self.assertIs(edit.shared("region"), MIXED)
        self.assertEqual(edit.shared("genre"), "")
        self.assertIs(self.edit().shared("developer"), MIXED)

    def test_a_fresh_edit_changes_nothing(self):
        edit = self.edit()
        self.assertEqual(edit.summary(), (0, 0))
        self.assertEqual(edit.pending(), {})
        self.assertEqual(edit.planned(A), {"developer": "Konami", "region": "USA", "notes": "mine"})
        self.assertEqual(edit.apply(), {})


class FormTests(BulkEditTestCase):
    def test_set_clear_and_reset(self):
        edit = self.edit()
        self.assertEqual(edit.field_state("publisher"), STATE_UNTOUCHED)
        edit.set_field("publisher", "  Konami  ")
        self.assertEqual(edit.field_state("publisher"), STATE_SET)
        edit.clear_field("developer")
        self.assertEqual(edit.field_state("developer"), STATE_CLEARED)
        self.assertEqual(edit.changes(A), [("developer", "Konami", ""), ("publisher", "", "Konami")])
        self.assertEqual(edit.changes(C), [("publisher", "", "Konami")])
        self.assertEqual(edit.summary(), (3, 5))
        edit.reset_field("developer")
        edit.reset_field("never-set")
        self.assertEqual(edit.field_state("developer"), STATE_UNTOUCHED)
        self.assertEqual(edit.summary(), (3, 3))

    def test_a_mixed_field_left_alone_keeps_each_value(self):
        edit = self.edit(A, B)
        edit.set_field("genre", "Action")
        edit.apply()
        self.assertEqual(self.store.value(A, "region"), "USA")
        self.assertEqual(self.store.value(B, "region"), "Japan")
        self.assertEqual(self.store.value(B, "genre"), "Action")
        # Notes are never part of the batch.
        self.assertEqual(self.store.value(A, "notes"), "mine")


class HelperTests(BulkEditTestCase):
    def test_pattern_fills_and_misses(self):
        edit = self.edit()
        self.assertFalse(edit.has_pattern)
        self.assertFalse(edit.pattern_missed(C))
        matched = edit.set_pattern(compile_pattern("%title% (%region%)"))
        self.assertEqual(matched, 2)
        self.assertTrue(edit.has_pattern)
        self.assertTrue(edit.pattern_missed(C))
        self.assertFalse(edit.pattern_missed(A))
        # The pattern replaces what it reads; A already says USA.
        self.assertEqual(edit.changes(A), [])
        self.store.set_fields(B, {"region": "Asia"})
        edit = self.edit()
        edit.set_pattern(compile_pattern("%title% (%region%)"))
        self.assertEqual(edit.changes(B), [("region", "Asia", "Japan")])
        self.assertEqual(edit.set_pattern(None), 0)
        self.assertFalse(edit.has_pattern)
        self.assertEqual(edit.changes(B), [])

    def test_lookup_fills_only_empty_fields(self):
        edit = self.edit()
        edit.set_lookup({A: {"developer": "Other", "genre": "Shooter"}, C: {"developer": "Konami"}})
        self.assertEqual(edit.changes(A), [("genre", "", "Shooter")])
        self.assertEqual(edit.changes(C), [("developer", "", "Konami")])
        self.assertEqual(edit.changes(B), [])

    def test_the_form_beats_the_pattern_which_beats_the_lookup(self):
        edit = self.edit(C)
        edit.set_lookup({C: {"region": "Lookup", "genre": "Lookup"}})
        edit.set_pattern(compile_pattern("%region%"))
        self.assertEqual(edit.planned(C), {"region": "Gradius", "genre": "Lookup"})
        edit.set_field("region", "Form")
        self.assertEqual(edit.planned(C), {"region": "Form", "genre": "Lookup"})


class ApplyTests(BulkEditTestCase):
    def test_apply_then_undo(self):
        edit = self.edit()
        edit.set_field("publisher", "Konami")
        edit.clear_field("region")
        self.assertEqual(edit.pending()[A], {"region": "", "publisher": "Konami"})
        snapshot = edit.apply()
        self.assertEqual(set(snapshot), {A, B, C})
        self.assertEqual(snapshot[C], [("publisher", "", "Konami")])
        self.assertEqual(self.store.get(A), {"developer": "Konami", "publisher": "Konami", "notes": "mine"})
        self.assertEqual(self.store.get(C), {"publisher": "Konami"})
        self.assertEqual(bulk_metadata.undo(self.store, snapshot), sorted([A, B, C]))
        self.assertEqual(self.store.get(A), {"developer": "Konami", "region": "USA", "notes": "mine"})
        self.assertEqual(self.store.get(B), {"developer": "Konami", "region": "Japan"})
        self.assertNotIn(C, self.store)

    def test_values_written_while_the_editor_is_open_survive(self):
        edit = self.edit(A, C)
        edit.set_field("publisher", "Konami")
        # A lookup fills C's genre before Apply.
        self.store.merge_lookup(C, {"genre": "Shooter"})
        edit.apply()
        self.assertEqual(self.store.get(C), {"genre": "Shooter", "publisher": "Konami"})

    def test_undo_keeps_what_changed_after_apply(self):
        edit = self.edit(A, C)
        edit.set_field("publisher", "Konami")
        edit.set_field("genre", "Action")
        snapshot = edit.apply()
        self.store.set_fields(C, {"publisher": "Konami", "genre": "Shooter", "notes": "later"})
        bulk_metadata.undo(self.store, snapshot)
        self.assertEqual(self.store.get(C), {"genre": "Shooter", "notes": "later"})
        self.assertEqual(self.store.get(A), {"developer": "Konami", "region": "USA", "notes": "mine"})
        # Nothing left to take back.
        self.assertEqual(bulk_metadata.undo(self.store, snapshot), [])

    def test_a_game_deleted_meanwhile_is_skipped_but_one_added_back_is_not(self):
        self.store.forget(C)
        edit = self.edit()
        edit.set_field("genre", "Action")
        self.store.forget(B)
        snapshot = edit.apply()
        self.assertEqual(set(snapshot), {A, C})
        self.assertNotIn(B, self.store)

    def test_lookup_records_are_kept_only_on_apply(self):
        edit = self.edit(A, C)
        edit.set_lookup({C: {"developer": "Konami"}},
                        {A: {"status": "not_found"}, C: {"status": "found", "by": "checksum"}})
        self.assertIsNone(self.store.lookup(C))
        self.assertEqual(set(edit.apply()), {C})
        self.assertEqual(self.store.lookup(C)["screenscraper"]["status"], "found")
        self.assertEqual(self.store.lookup(A)["screenscraper"]["status"], "not_found")

    def test_fields_from_the_lookup_are_the_sources(self):
        # Issue 1217: what the lookup layer gave is the source's; the form's
        # and the file name's are the user's.
        edit = self.edit(A, C)
        edit.set_field("publisher", "Typed")
        edit.set_lookup(
            {C: {"genre": "Shooter", "publisher": "Konami"}, A: {"genre": "Run and gun"}},
            {C: {"sources": {"libretro": {"status": "found"}}, "fields": {"genre": "libretro", "publisher": "libretro"}},
             A: {"sources": {}, "fields": {}}},
        )
        edit.apply()
        self.assertEqual(self.store.sources(C), {"genre": "libretro"})
        self.assertEqual(self.store.value(C, "publisher"), "Typed")
        # A field the record names no source for stays unmarked.
        self.assertEqual(self.store.sources(A), {})


if __name__ == "__main__":
    unittest.main()
