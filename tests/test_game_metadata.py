import json
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from openemux.core import game_metadata
from openemux.core.game_metadata import (
    FIELDS,
    LOOKUP_KEY,
    MAX_FIELD_LENGTH,
    MAX_NOTES_LENGTH,
    TABLE_FIELDS,
    MetadataStore,
    clean_fields,
    clean_value,
)

ROM = "/roms/GBA/Pokemon LeafGreen.gba"


class CleaningTests(unittest.TestCase):
    def test_values_are_stripped_capped_and_stringified(self):
        self.assertEqual(clean_value("developer", "  Game Freak  "), "Game Freak")
        self.assertEqual(clean_value("players", 2), "2")
        self.assertEqual(clean_value("region", None), "")
        self.assertEqual(len(clean_value("developer", "x" * 9999)), MAX_FIELD_LENGTH)
        self.assertEqual(len(clean_value("notes", "x" * 9999)), MAX_NOTES_LENGTH)

    def test_only_known_non_empty_scalar_fields_are_kept(self):
        self.assertEqual(
            clean_fields(
                {"developer": "Nintendo", "region": " ", "title": "No", "genre": ["RPG"],
                 "series": {"a": 1}, "evil": "x", "rating": "9"}
            ),
            {"developer": "Nintendo", "title": "No"},
        )
        self.assertEqual(clean_fields("not a dict"), {})

    def test_field_lists(self):
        # The display title and the rating are stored since issue 1082; the
        # title is never a Table column (the Title column shows it).
        # Issue 1086 put the subtitle with the title and the rating with the
        # notes, and added the ROM hack switch.
        self.assertEqual(FIELDS[:2], ("title", "subtitle"))
        self.assertEqual(FIELDS[-3:], ("rating", "status", "notes"))
        self.assertNotIn("title", TABLE_FIELDS)
        self.assertIn("rating", TABLE_FIELDS)
        self.assertNotIn("notes", TABLE_FIELDS)
        self.assertNotIn("rom_hack", TABLE_FIELDS)
        self.assertEqual(set(TABLE_FIELDS), set(FIELDS) - {"title", "notes", "rom_hack"})
        self.assertNotIn("title", game_metadata.BULK_FIELDS)
        self.assertEqual(len(FIELDS), 20)
        self.assertEqual(
            game_metadata.HACK_FIELDS,
            ("hack_author", "hack_version", "base_game", "base_rom_version"),
        )

    def test_the_rom_hack_flag_is_one_or_nothing(self):
        for value in ("1", "true", "Yes", 1, True):
            self.assertEqual(clean_value("rom_hack", value), "1")
        for value in ("0", "", None, "no", False):
            self.assertEqual(clean_value("rom_hack", value), "")

    def test_is_rom_hack(self):
        self.assertTrue(game_metadata.is_rom_hack({"rom_hack": "1"}))
        self.assertTrue(game_metadata.is_rom_hack({"base_game": "FireRed"}))
        self.assertFalse(game_metadata.is_rom_hack({"version": "1.2"}))
        self.assertFalse(game_metadata.is_rom_hack(None))

    def test_a_hack_version_goes_to_hack_version(self):
        route = game_metadata.route_hack_version
        self.assertEqual(route({"version": "1.2", "region": "USA"}, True),
                         {"hack_version": "1.2", "region": "USA"})
        self.assertEqual(route({"version": "1.2", "rom_hack": "1"}, False),
                         {"hack_version": "1.2", "rom_hack": "1"})
        # The hack version already known wins; Release > Version stays empty.
        self.assertEqual(route({"version": "1.2", "hack_version": "1.3"}, True), {"hack_version": "1.3"})
        self.assertEqual(route({"region": "USA"}, True), {"region": "USA"})
        self.assertEqual(route({"version": "Rev 1"}, False), {"version": "Rev 1"})
        # A revision is the original game's, hack or not.
        self.assertEqual(route({"version": "Rev 1"}, True), {"version": "Rev 1"})
        self.assertEqual(route(None, False), {})

    def test_the_flag_is_not_searched(self):
        with TemporaryDirectory() as tmp:
            store = MetadataStore(Path(tmp) / "m.json")
            store.set_fields(ROM, {"rom_hack": "1", "base_game": "FireRed"})
            self.assertEqual(store.search_text(ROM), "firered")

    def test_a_rating_is_one_to_five_or_nothing(self):
        for value in ("1", "5", " 3 "):
            self.assertEqual(clean_value("rating", value), value.strip())
        for value in ("0", "6", "4.5", "four", None, 4):
            expected = "4" if value == 4 else ""
            self.assertEqual(clean_value("rating", value), expected)

    def test_rating_stars(self):
        self.assertEqual(game_metadata.rating_stars("4"), "★★★★☆")
        self.assertEqual(game_metadata.rating_stars("1"), "★☆☆☆☆")
        self.assertEqual(game_metadata.rating_stars(""), "")
        self.assertEqual(game_metadata.rating_stars("7"), "")


class DisplayTitleTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.store = MetadataStore(Path(self._tmp.name) / "game_metadata.json")
        self.rom = {"name": "Pokemon LeafGreen (USA) (Rev 1)", "path": ROM}

    def test_the_file_name_until_a_title_is_stored(self):
        self.assertEqual(game_metadata.display_title(self.rom, self.store), self.rom["name"])
        self.store.set_fields(ROM, {"title": "Pokémon LeafGreen"})
        self.assertEqual(self.store.title(ROM), "Pokémon LeafGreen")
        self.assertEqual(game_metadata.display_title(self.rom, self.store), "Pokémon LeafGreen")
        # The file's name, the key of everything else, never changes with it.
        self.assertEqual(self.rom["name"], "Pokemon LeafGreen (USA) (Rev 1)")

    def test_an_arcade_set_shows_its_title_until_one_is_stored(self):
        # Issue 1142: the set's title from the shipped list is the default name.
        rom = {"name": "sf2", "path": "/roms/ARCADE/sf2.zip", "console": "ARCADE"}
        title = "Street Fighter II: The World Warrior (World 910522)"
        self.assertEqual(game_metadata.default_name(rom), title)
        self.assertEqual(game_metadata.display_title(rom), title)
        self.assertEqual(game_metadata.display_title(rom, self.store), title)
        self.store.set_fields(rom["path"], {"title": "SF2"})
        self.assertEqual(game_metadata.display_title(rom, self.store), "SF2")
        self.assertEqual(rom["name"], "sf2")

    def test_the_default_name_of_a_console_game_or_no_rom(self):
        self.assertEqual(game_metadata.default_name(self.rom), self.rom["name"])
        self.assertEqual(game_metadata.default_name(None), "")

    def test_without_a_store_or_a_rom(self):
        self.assertEqual(game_metadata.display_title(self.rom), self.rom["name"])
        self.assertEqual(game_metadata.display_title(None, self.store), "")

    def test_the_title_is_searched_and_the_rating_is_not(self):
        self.store.set_fields(ROM, {"title": "Pokémon Verde", "rating": "4"})
        self.assertEqual(self.store.search_text(ROM), "pokemon verde")


class BulkStoreTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "game_metadata.json"
        self.store = MetadataStore(self.path)

    def test_update_many_touches_only_the_given_fields_in_one_save(self):
        other = "/roms/GBA/Other.gba"
        gone = "/roms/GBA/Gone.gba"
        quiet = "/roms/GBA/Quiet.gba"
        self.store.merge_lookup(ROM, {"region": "USA"}, lookup={"status": "found", "by": "name"})
        self.store.set_fields(other, {"developer": "A"})
        self.store.forget(gone)
        revision = self.store.revision
        with mock.patch.object(self.store, "save", wraps=self.store.save) as save:
            written = self.store.update_many(
                {
                    ROM: {"developer": " B ", "evil": "x"},
                    other: {"developer": ""},
                    gone: {"developer": "C"},
                    "/roms/GBA/Never.gba": {"region": ""},
                },
                lookups={quiet: {"status": "not_found"}, gone: {"status": "found"}},
            )
        save.assert_called_once()
        self.assertEqual(written, sorted([ROM, other]))
        self.assertEqual(self.store.revision, revision + 1)
        # The region the lookup wrote is not in the batch: it stays.
        self.assertEqual(self.store.get(ROM), {"developer": "B", "region": "USA"})
        self.assertEqual(self.store.lookup(ROM)["screenscraper"]["status"], "found")
        self.assertNotIn(other, self.store)
        self.assertNotIn(gone, self.store)
        self.assertEqual(self.store.get(quiet), {})
        self.assertEqual(self.store.lookup(quiet)["screenscraper"]["status"], "not_found")

    def test_nothing_to_write_saves_nothing(self):
        self.assertEqual(self.store.update_many({ROM: {"region": ""}}), [])
        self.assertEqual(self.store.update_many({}, lookups={ROM: {"status": "bogus"}}), [])
        self.assertEqual(self.store.revision, 0)
        self.assertFalse(self.path.exists())

    def test_revive_makes_a_deleted_path_editable_again(self):
        self.store.forget(ROM)
        self.assertEqual(self.store.update_many({ROM: {"region": "USA"}}), [])
        self.store.revive([ROM])
        self.assertEqual(self.store.update_many({ROM: {"region": "USA"}}), [ROM])

    def test_snapshot(self):
        self.store.set_fields(ROM, {"developer": "A"})
        self.assertEqual(self.store.snapshot([ROM, "/x"]), {ROM: {"developer": "A"}, "/x": {}})

    def test_bulk_fields_leave_notes_out(self):
        self.assertNotIn("notes", game_metadata.BULK_FIELDS)
        self.assertIn("developer", game_metadata.BULK_FIELDS)


class StoreTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "game_metadata.json"

    def store(self):
        return MetadataStore(self.path)

    def test_an_unknown_game_is_empty(self):
        store = self.store()
        self.assertEqual(store.get(ROM), {})
        self.assertEqual(store.value(ROM, "developer"), "")
        self.assertIsNone(store.lookup(ROM))
        self.assertEqual(store.search_text(ROM), "")
        self.assertNotIn(ROM, store)
        self.assertFalse(self.path.exists())

    def test_fields_survive_a_restart(self):
        store = self.store()
        store.set_fields(ROM, {"developer": "Game Freak", "region": "USA"})
        self.assertEqual(store.revision, 1)
        reopened = self.store()
        self.assertEqual(reopened.get(ROM), {"developer": "Game Freak", "region": "USA"})
        self.assertIn(ROM, reopened)
        self.assertEqual(reopened.value(ROM, "region"), "USA")
        on_disk = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(on_disk[ROM]["developer"], "Game Freak")

    def test_saving_keeps_the_lookup_record_and_drops_empty_fields(self):
        store = self.store()
        store.merge_lookup(ROM, {"developer": "Game Freak"}, lookup={"status": "found", "by": "checksum"})
        store.set_fields(ROM, {"developer": "", "region": "Europe"})
        self.assertEqual(store.get(ROM), {"region": "Europe"})
        self.assertEqual(store.lookup(ROM), {"screenscraper": {"status": "found", "by": "checksum"}})

    def test_clearing_every_field_removes_the_game(self):
        store = self.store()
        store.set_fields(ROM, {"developer": "x"})
        store.set_fields(ROM, {})
        self.assertNotIn(ROM, store)
        revision = store.revision
        store.set_fields(ROM, {})  # nothing to remove: no write
        self.assertEqual(store.revision, revision)

    def test_a_lookup_fills_empty_fields_only(self):
        store = self.store()
        store.set_fields(ROM, {"developer": "Mine"})
        changed = store.merge_lookup(ROM, {"developer": "Theirs", "publisher": "Nintendo"})
        self.assertEqual(changed, ["publisher"])
        self.assertEqual(store.get(ROM), {"developer": "Mine", "publisher": "Nintendo"})

    def test_looking_up_again_may_replace(self):
        store = self.store()
        store.set_fields(ROM, {"developer": "Mine", "publisher": "Nintendo"})
        changed = store.merge_lookup(ROM, {"developer": "Theirs", "publisher": "Nintendo"}, overwrite=True)
        self.assertEqual(changed, ["developer"])
        self.assertEqual(store.value(ROM, "developer"), "Theirs")

    def test_a_lookup_that_brings_nothing_writes_nothing(self):
        store = self.store()
        self.assertEqual(store.merge_lookup(ROM, {}), [])
        self.assertEqual(store.revision, 0)
        self.assertEqual(store.merge_lookup(ROM, {}, lookup={"status": "bogus"}), [])
        self.assertFalse(self.path.exists())

    def test_a_not_found_is_still_recorded(self):
        store = self.store()
        store.merge_lookup(ROM, {}, lookup={"status": "not_found", "at": "2026-12-01T00:00:00+00:00"})
        self.assertEqual(store.lookup(ROM)["screenscraper"]["status"], "not_found")
        self.assertEqual(store.get(ROM), {})

    def test_search_text_is_folded(self):
        store = self.store()
        store.set_fields(ROM, {"developer": "Gáme Freak", "notes": "Rev 1"})
        self.assertEqual(store.search_text(ROM), "game freak rev 1")

    def test_repath_and_forget(self):
        store = self.store()
        store.set_fields(ROM, {"developer": "x"})
        self.assertFalse(store.is_gone(ROM))
        store.repath(ROM, "/roms/GBA/New.gba")
        self.assertTrue(store.is_gone(ROM))
        self.assertFalse(store.is_gone("/roms/GBA/New.gba"))
        self.assertEqual(store.get("/roms/GBA/New.gba"), {"developer": "x"})
        self.assertNotIn(ROM, store)
        revision = store.revision
        store.repath(ROM, "/elsewhere")
        store.forget(ROM)
        self.assertEqual(store.revision, revision)
        store.forget("/roms/GBA/New.gba")
        self.assertEqual(self.store().get("/roms/GBA/New.gba"), {})

    def test_a_lookup_never_writes_under_a_path_that_went_away(self):
        store = self.store()
        store.forget(ROM)
        self.assertEqual(store.merge_lookup(ROM, {"developer": "x"}), [])
        store.repath("/roms/a.gba", "/roms/b.gba")
        self.assertEqual(store.merge_lookup("/roms/a.gba", {"developer": "x"}), [])
        self.assertEqual(store.merge_lookup("/roms/b.gba", {"developer": "x"}), ["developer"])
        # The user typing for that path again brings it back.
        store.set_fields(ROM, {"region": "USA"})
        self.assertEqual(store.merge_lookup(ROM, {"developer": "x"}), ["developer"])

    def test_a_corrupt_file_is_kept_aside(self):
        self.path.write_text("{not json", encoding="utf-8")
        with mock.patch.object(game_metadata, "quarantine_state_file") as quarantine:
            store = self.store()
        quarantine.assert_called_once()
        self.assertEqual(store.get(ROM), {})

    def test_a_non_object_file_is_kept_aside(self):
        self.path.write_text("[]", encoding="utf-8")
        with mock.patch.object(game_metadata, "quarantine_state_file") as quarantine:
            self.store()
        quarantine.assert_called_once()

    def test_junk_entries_are_cleaned_on_read(self):
        self.path.write_text(
            json.dumps(
                {
                    ROM: {"developer": " x ", "evil": "y", LOOKUP_KEY: {"status": "found", "by": "guess", "at": 5}},
                    "/roms/a.gba": "not an entry",
                    "/roms/b.gba": {"evil": "only"},
                    "/roms/c.gba": {LOOKUP_KEY: {"status": "error", "by": "name", "at": "2026"}},
                    "/roms/d.gba": {LOOKUP_KEY: "nope"},
                }
            ),
            encoding="utf-8",
        )
        store = self.store()
        self.assertEqual(store.get(ROM), {"developer": "x"})
        self.assertEqual(store.lookup(ROM), {"screenscraper": {"status": "found"}})
        self.assertNotIn("/roms/a.gba", store)
        self.assertNotIn("/roms/b.gba", store)
        self.assertEqual(store.lookup("/roms/c.gba"), {"screenscraper": {"status": "error", "by": "name", "at": "2026"}})
        self.assertNotIn("/roms/d.gba", store)

    def test_a_failed_write_is_logged_not_raised(self):
        store = self.store()
        with mock.patch.object(game_metadata, "atomic_write_text", side_effect=OSError("disk full")):
            with self.assertLogs(game_metadata.logger, "INFO"):
                store.set_fields(ROM, {"developer": "x"})
        self.assertEqual(store.value(ROM, "developer"), "x")

    def test_two_threads_can_write(self):
        store = self.store()

        def write(index):
            store.merge_lookup(f"/roms/{index}.gba", {"developer": str(index)})

        threads = [threading.Thread(target=write, args=(i,)) for i in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(len(json.loads(self.path.read_text(encoding="utf-8"))), 8)



class HiddenTests(unittest.TestCase):
    """The hidden flag (issue 1459): beside the fields, not one of them."""

    A, B = "/roms/SFC/A.sfc", "/roms/SFC/B.sfc"

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "game_metadata.json"
        self.store = MetadataStore(self.path)

    def test_only_what_changes_is_written_and_reported(self):
        self.assertEqual(self.store.set_hidden([self.A, self.B, self.A], True), [self.A, self.B])
        self.assertEqual(self.store.hidden_paths(), {self.A, self.B})
        revision = self.store.revision
        self.assertEqual(self.store.set_hidden([self.A], True), [])
        self.assertEqual(self.store.revision, revision)
        self.assertEqual(self.store.set_hidden([self.A, "/roms/SFC/C.sfc"], False), [self.A])
        self.assertEqual(MetadataStore(self.path).hidden_paths(), {self.B})

    def test_the_file_says_it_plainly_and_a_junk_value_is_not_hidden(self):
        self.store.set_fields(self.A, {"genre": "RPG"})
        self.store.set_hidden([self.A], True)
        saved = json.loads(self.path.read_text())
        self.assertEqual(saved[self.A]["hidden"], "1")
        saved[self.B] = {"hidden": "0", "genre": "Action"}
        self.path.write_text(json.dumps(saved))
        self.assertEqual(MetadataStore(self.path).hidden_paths(), {self.A})

    def test_no_field_edit_shows_or_drops_it(self):
        self.store.set_fields(self.A, {"genre": "RPG"})
        self.store.set_hidden([self.A], True)
        self.assertNotIn("hidden", self.store.get(self.A))
        self.store.set_fields(self.A, {"genre": "Action", "hidden": ""})
        self.store.set_fields(self.A, {})
        self.assertEqual(self.store.hidden_paths(), {self.A})
        self.store.set_hidden([self.A], False)
        self.store.set_fields(self.B, {"genre": "RPG", "hidden": "1"})
        self.assertEqual(self.store.hidden_paths(), frozenset())
        self.assertEqual(self.store.get(self.B)["genre"], "RPG")

    def test_unhiding_keeps_the_rest_of_the_entry(self):
        self.store.set_fields(self.A, {"rating": "4"})
        self.store.set_hidden([self.A], True)
        self.store.set_hidden([self.A], False)
        self.assertEqual(self.store.get(self.A)["rating"], "4")

    def test_it_follows_a_moved_game_and_dies_with_a_deleted_one(self):
        self.store.set_hidden([self.A, self.B], True)
        # What finds a game moved in the file manager keeps an eye on it.
        self.assertIn(self.A, self.store.personal_paths())
        self.store.repath(self.A, "/roms/SFC/New.sfc")
        self.store.forget(self.B)
        self.assertEqual(self.store.hidden_paths(), {"/roms/SFC/New.sfc"})
        # A late change to a path that is gone starts no entry of its own.
        self.assertEqual(self.store.set_hidden([self.A, self.B], True), [])


class SourceRecordTests(unittest.TestCase):
    """Issue 1217: each source's lookup, the sources' ids, and which source
    filled each field."""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "game_metadata.json"
        self.store = MetadataStore(self.path)

    RECORD = {
        "sources": {
            "screenscraper": {"status": "found", "by": "checksum", "at": "2026-12-08"},
            "libretro": {"status": "found", "by": "checksum"},
        },
        "ids": {"screenscraper": "42"},
        "fields": {"developer": "screenscraper", "genre": "libretro"},
    }

    def test_a_lookup_keeps_outcomes_ids_and_sources(self):
        changed = self.store.merge_lookup(ROM, {"developer": "A", "genre": "B"}, lookup=self.RECORD)
        self.assertEqual(sorted(changed), ["developer", "genre"])
        self.assertEqual(set(self.store.lookup(ROM)), {"screenscraper", "libretro"})
        self.assertEqual(self.store.ids(ROM), {"screenscraper": "42"})
        self.assertEqual(self.store.sources(ROM), {"developer": "screenscraper", "genre": "libretro"})
        # The fields alone, without the app's records.
        self.assertEqual(self.store.get(ROM), {"developer": "A", "genre": "B"})
        # Kept on disk, read back the same.
        again = MetadataStore(self.path)
        self.assertEqual(again.ids(ROM), {"screenscraper": "42"})
        self.assertEqual(again.sources(ROM), self.store.sources(ROM))

    def test_an_empty_id_drops_the_kept_one(self):
        # Review of issue 1217: a source saying its kept id is stale.
        self.store.merge_lookup(ROM, {"developer": "A"}, lookup=self.RECORD)
        self.assertEqual(self.store.merge_lookup(ROM, {}, lookup={"sources": {}, "ids": {"screenscraper": ""}}), [])
        self.assertEqual(self.store.ids(ROM), {})
        # Nothing kept to drop: nothing written.
        before = self.store.revision
        self.store.merge_lookup(ROM, {}, lookup={"sources": {}, "ids": {"screenscraper": ""}})
        self.assertEqual(self.store.revision, before)

    def test_a_later_lookup_merges_per_source(self):
        self.store.merge_lookup(ROM, {"developer": "A"}, lookup=self.RECORD)
        self.store.merge_lookup(ROM, {}, lookup={"sources": {"libretro": {"status": "not_found"}}})
        self.assertEqual(self.store.lookup(ROM)["screenscraper"]["by"], "checksum")
        self.assertEqual(self.store.lookup(ROM)["libretro"], {"status": "not_found"})
        self.assertEqual(self.store.ids(ROM), {"screenscraper": "42"})

    def test_a_field_not_filled_has_no_source(self):
        self.store.set_fields(ROM, {"developer": "Mine"})
        self.store.merge_lookup(ROM, {"developer": "A", "genre": "B"}, lookup=self.RECORD)
        self.assertEqual(self.store.sources(ROM), {"genre": "libretro"})

    def test_an_edit_makes_a_field_the_users(self):
        self.store.merge_lookup(ROM, {"developer": "A", "genre": "B"}, lookup=self.RECORD)
        fields = self.store.get(ROM)
        fields["genre"] = "Mine"
        self.store.set_fields(ROM, fields)
        self.assertEqual(self.store.sources(ROM), {"developer": "screenscraper"})
        self.assertEqual(self.store.ids(ROM), {"screenscraper": "42"})
        # mark_sources gives a field back to a source (the details' Save).
        self.store.mark_sources(ROM, {"genre": "libretro", "publisher": "libretro"})
        self.assertEqual(self.store.sources(ROM), {"developer": "screenscraper", "genre": "libretro"})
        revision = self.store.revision
        self.store.mark_sources(ROM, {"genre": "libretro"})
        self.assertEqual(self.store.revision, revision)
        self.store.mark_sources("/unknown.gba", {"genre": "libretro"})
        self.assertNotIn("/unknown.gba", self.store)

    def test_update_many_with_sources(self):
        self.store.merge_lookup(ROM, {"developer": "A"}, lookup=self.RECORD)
        written = self.store.update_many(
            {ROM: {"developer": "Typed", "genre": "Found"}},
            lookups={ROM: {"sources": {"libretro": {"status": "found"}}, "fields": {"genre": "libretro"}}},
            sources={ROM: {"genre": "libretro"}},
        )
        self.assertEqual(written, [ROM])
        self.assertEqual(self.store.sources(ROM), {"genre": "libretro"})
        # A flat record (an editor from before the sources) is ScreenScraper's.
        self.store.update_many({}, lookups={ROM: {"status": "not_found"}})
        self.assertEqual(self.store.lookup(ROM)["screenscraper"], {"status": "not_found"})

    def test_junk_records_are_dropped(self):
        self.path.write_text(
            json.dumps({
                ROM: {
                    "genre": "Puzzle",
                    "_lookup": {"libretro": {"status": "found"}, "bad": "x", "": {"status": "found"}},
                    "_ids": {"screenscraper": 42, "libretro": "", "x" * 80: "1", "ok": "a\nb"},
                    "_sources": {"genre": "libretro", "developer": "libretro", "evil": "x", "notes": 5},
                },
                "/roms/b.gba": {"genre": "X", "_lookup": [], "_ids": "x", "_sources": "y"},
            }),
            encoding="utf-8",
        )
        store = MetadataStore(self.path)
        self.assertEqual(store.lookup(ROM), {"libretro": {"status": "found"}})
        self.assertEqual(store.ids(ROM), {"screenscraper": "42"})
        self.assertEqual(store.sources(ROM), {"genre": "libretro"})
        self.assertIsNone(store.lookup("/roms/b.gba"))
        self.assertEqual(store.ids("/roms/b.gba"), {})
        self.assertEqual(store.ids("/unknown.gba"), {})
        self.assertEqual(store.sources("/unknown.gba"), {})

    def test_a_record_that_is_not_a_dict_is_ignored(self):
        self.assertEqual(self.store.merge_lookup(ROM, {}, lookup="nope"), [])
        self.assertNotIn(ROM, self.store)


if __name__ == "__main__":
    unittest.main()


class StatusTests(unittest.TestCase):
    """The play status and who set it (issue 1171)."""

    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "game_metadata.json"
        # 2026-12-07 at noon, in the local zone.
        self.now = time.mktime((2026, 12, 7, 12, 0, 0, 0, 0, -1))

    def store(self):
        return MetadataStore(self.path, clock=lambda: self.now)

    def test_only_a_known_status_is_kept(self):
        self.assertEqual(clean_value("status", " Playing "), "playing")
        self.assertEqual(clean_value("status", "finished"), "")
        self.assertIn("status", TABLE_FIELDS)
        self.assertIn("status", game_metadata.UNSEARCHED_FIELDS)

    def test_a_status_set_by_hand_is_the_user_s(self):
        store = self.store()
        store.set_fields(ROM, {"status": "beaten", "notes": "x"})
        self.assertEqual(store.get(ROM), {"status": "beaten", "notes": "x"})
        self.assertEqual(store.status_record(ROM), {"by": "user", "at": "2026-12-07"})
        self.assertEqual(store.search_text(ROM), "x")
        # Saved again unchanged: the record stays as it was.
        self.now += 86400
        store.set_fields(ROM, {"status": "beaten", "notes": "y"})
        self.assertEqual(store.status_record(ROM)["at"], "2026-12-07")
        # Cleared: no status, no record.
        store.set_fields(ROM, {"notes": "y"})
        self.assertIsNone(store.status_record(ROM))
        self.assertIsNone(self.store().status_record("/elsewhere"))

    def test_the_paths_with_a_status(self):
        # Issue 1476: the Trophy Case asks for the finished games only.
        store = self.store()
        store.set_fields(ROM, {"status": "mastered"})
        store.set_fields("/roms/b.sfc", {"status": "playing"})
        store.set_fields("/roms/c.sfc", {"notes": "x"})
        self.assertEqual(store.status_paths(("mastered", "completed")), {ROM})
        self.assertEqual(store.status_paths(()), frozenset())

    def test_the_bulk_editor_marks_the_status_the_user_s(self):
        store = self.store()
        self.assertTrue(store.suggest_status(ROM, "playing", "play"))
        store.update_many({ROM: {"status": "dropped"}})
        self.assertEqual(store.status_record(ROM)["by"], "user")
        store.update_many({ROM: {"status": ""}})
        self.assertEqual(store.get(ROM), {})
        self.assertIsNone(store.status_record(ROM))

    def test_a_shared_status_fills_an_empty_one_as_the_user_s(self):
        store = self.store()
        self.assertEqual(store.merge_lookup(ROM, {"status": "completed"}), ["status"])
        self.assertEqual(store.status_record(ROM)["by"], "user")
        # Not over one the receiver has.
        self.assertEqual(store.merge_lookup(ROM, {"status": "dropped"}), [])
        self.assertEqual(store.value(ROM, "status"), "completed")

    def test_suggestions_fill_and_move_forward(self):
        store = self.store()
        self.assertTrue(store.suggest_status(ROM, "playing", "play"))
        self.assertEqual(store.status_record(ROM), {"by": "play", "at": "2026-12-07"})
        self.assertTrue(store.suggest_status(ROM, "beaten", "retroachievements", "2026-03-03T10:00:00+00:00"))
        self.assertEqual(
            store.status_record(ROM), {"by": "retroachievements", "at": "2026-03-03T10:00:00+00:00"}
        )
        self.assertFalse(store.suggest_status(ROM, "playing", "play"))
        self.assertFalse(store.suggest_status(ROM, "nonsense", "play"))
        self.assertEqual(store.value(ROM, "status"), "beaten")

    def test_a_suggestion_never_replaces_the_user_s_status(self):
        store = self.store()
        store.set_fields(ROM, {"status": "dropped"})
        revision = store.revision
        self.assertFalse(store.suggest_status(ROM, "mastered", "retroachievements"))
        self.assertEqual(store.value(ROM, "status"), "dropped")
        self.assertEqual(store.revision, revision)

    def test_many_suggestions_are_written_once(self):
        store = self.store()
        store.set_fields("/mine", {"status": "dropped"})
        store.forget("/gone")
        revision = store.revision
        changed = store.suggest_statuses({
            ROM: ("beaten", "retroachievements", "2026-03-03"),
            "/b": ("mastered", "retroachievements", ""),
            "/mine": ("mastered", "retroachievements", ""),
            "/gone": ("playing", "play", None),
        })
        self.assertEqual(changed, [ROM, "/b"])
        self.assertEqual(store.revision, revision + 1)
        self.assertEqual(store.status_record("/b"), {"by": "retroachievements", "at": "2026-12-07"})
        self.assertEqual(json.loads(self.path.read_text())["/b"]["status"], "mastered")
        # Nothing to change: nothing written.
        self.assertEqual(store.suggest_statuses({"/mine": ("beaten", "play", None)}), [])
        self.assertEqual(store.revision, revision + 1)

    def test_no_suggestion_for_a_game_gone_since(self):
        store = self.store()
        store.forget(ROM)
        self.assertFalse(store.suggest_status(ROM, "playing", "play"))

    def test_the_record_is_kept_on_disk_and_cleaned_on_load(self):
        store = self.store()
        store.suggest_status(ROM, "playing", "play")
        self.assertEqual(json.loads(self.path.read_text())[ROM]["_status"]["by"], "play")
        self.assertEqual(self.store().status_record(ROM), {"by": "play", "at": "2026-12-07"})
        self.path.write_text(json.dumps({
            ROM: {"status": "beaten", "_status": {"by": "someone"}},
            "/b": {"notes": "n", "_status": {"by": "play", "at": "2026-01-01"}},
            "/c": {"status": "playing", "_status": {"by": "play", "at": 5}},
        }))
        store = self.store()
        self.assertIsNone(store.status_record(ROM))
        # A record without a status is dropped.
        self.assertIsNone(store.status_record("/b"))
        self.assertEqual(store.status_record("/c"), {"by": "play"})
