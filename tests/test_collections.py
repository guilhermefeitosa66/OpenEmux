import unittest
from unittest import mock
from pathlib import Path
from tempfile import TemporaryDirectory

from openemux.core.collections import CollectionManager, slugify


class SlugifyTests(unittest.TestCase):
    def test_slugify_makes_filesystem_safe(self):
        self.assertEqual(slugify("Fighting Games!"), "fighting-games")
        self.assertEqual(slugify("  To Finish  "), "to-finish")
        self.assertEqual(slugify("***"), "")


class CollectionManagerTests(unittest.TestCase):
    def _manager(self, tmp_dir, loader=None):
        return CollectionManager(Path(tmp_dir) / "collections", entries_loader=loader)

    def test_create_lists_and_rejects_duplicates(self):
        with TemporaryDirectory() as tmp_dir:
            m = self._manager(tmp_dir)
            m.create("Fighting")
            self.assertEqual([c["name"] for c in m.list_collections()], ["Fighting"])
            with self.assertRaises(ValueError):
                m.create("fighting")  # case-insensitive duplicate
            with self.assertRaises(ValueError):
                m.create("   ")  # empty

    def test_distinct_names_that_slug_the_same_coexist(self):
        with TemporaryDirectory() as tmp_dir:
            m = self._manager(tmp_dir)
            a = m.create("Co-op")
            b = m.create("Co op")
            self.assertNotEqual(a, b)
            self.assertEqual(len(m.list_collections()), 2)

    def test_add_remove_and_contains(self):
        with TemporaryDirectory() as tmp_dir:
            m = self._manager(tmp_dir)
            slug = m.create("Racing")
            self.assertEqual(m.add(slug, ["/g/MD/a.md", "/g/PS/b.cue"]), 2)
            self.assertEqual(m.add(slug, ["/g/MD/a.md"]), 0)  # already there
            self.assertTrue(m.contains(slug, "/g/MD/a.md"))
            self.assertEqual(m.remove(slug, ["/g/MD/a.md"]), 1)
            self.assertFalse(m.contains(slug, "/g/MD/a.md"))

    def test_rename_persists_and_survives_reload(self):
        with TemporaryDirectory() as tmp_dir:
            cdir = Path(tmp_dir) / "collections"
            m = CollectionManager(cdir)
            slug = m.create("Platformers")
            m.add(slug, ["/g/SFC/x.sfc"])
            m.rename(slug, "Platform Games")
            reloaded = CollectionManager(cdir)
            self.assertEqual(reloaded.get_name(slug), "Platform Games")
            # The games survive the rename (same slug/file).
            self.assertTrue(reloaded.contains(slug, "/g/SFC/x.sfc"))

    def test_delete_removes_index_entry_and_file(self):
        with TemporaryDirectory() as tmp_dir:
            m = self._manager(tmp_dir)
            slug = m.create("Kids")
            m.add(slug, ["/g/GBA/x.gba"])
            m.delete(slug)
            self.assertEqual(m.list_collections(), [])
            self.assertFalse((Path(tmp_dir) / "collections" / f"{slug}.list").exists())

    def test_repath_and_forget_across_collections(self):
        with TemporaryDirectory() as tmp_dir:
            m = self._manager(tmp_dir)
            a = m.create("A")
            b = m.create("B")
            m.add(a, ["/g/MD/s.md"])
            m.add(b, ["/g/MD/s.md"])
            m.repath_rom("/g/MD/s.md", "/g/MD/sonic.md")
            self.assertTrue(m.contains(a, "/g/MD/sonic.md"))
            self.assertTrue(m.contains(b, "/g/MD/sonic.md"))
            m.forget_rom("/g/MD/sonic.md")
            self.assertFalse(m.contains(a, "/g/MD/sonic.md"))
            self.assertFalse(m.contains(b, "/g/MD/sonic.md"))

    def test_load_entries_uses_injected_loader(self):
        with TemporaryDirectory() as tmp_dir:
            captured = {}

            def loader(paths):
                captured["paths"] = list(paths)
                return [{"path": p} for p in paths]

            m = self._manager(tmp_dir, loader=loader)
            slug = m.create("Fav")
            m.add(slug, ["/g/MD/a.md"])
            entries = m.load_entries(slug)
            self.assertEqual(captured["paths"], ["/g/MD/a.md"])
            self.assertEqual(entries, [{"path": "/g/MD/a.md"}])


class AnIndexThatCannotBeTrustedTests(unittest.TestCase):
    """The .list files are the data; the index is only the display names."""

    def _manager(self, tmp_dir, loader=None):
        return CollectionManager(Path(tmp_dir) / "collections", entries_loader=loader)

    def test_an_index_that_is_not_a_mapping_is_rebuilt_from_the_lists(self):
        with TemporaryDirectory() as tmp_dir:
            manager = self._manager(tmp_dir)
            slug = manager.create("Best of SNES")
            manager.index_path.write_text("- oops\n", encoding="utf-8")

            self.assertEqual(
                [entry["slug"] for entry in manager.list_collections()], [slug]
            )

    def test_a_directory_that_cannot_be_listed_rebuilds_to_nothing(self):
        with TemporaryDirectory() as tmp_dir:
            manager = self._manager(tmp_dir)
            manager.create("Best of SNES")
            manager.index_path.write_text("- oops\n", encoding="utf-8")
            with mock.patch.object(
                Path, "glob", side_effect=OSError("permission denied")
            ):
                self.assertEqual(manager.list_collections(), [])

    def test_entries_that_are_not_collections_are_skipped(self):
        with TemporaryDirectory() as tmp_dir:
            manager = self._manager(tmp_dir)
            manager.collections_dir.mkdir(parents=True, exist_ok=True)
            manager.index_path.write_text(
                "collections:\n"
                "  - just a string\n"
                "  - slug: \"\"\n"
                "    name: No slug\n"
                "  - slug: rpgs\n"
                "    name: RPGs\n"
                "  - slug: rpgs\n"
                "    name: RPGs again\n",
                encoding="utf-8",
            )

            self.assertEqual(
                manager.list_collections(), [{"slug": "rpgs", "name": "RPGs", "kind": "list"}]
            )


class WhatACollectionAnswersWhenItHasNothingTests(unittest.TestCase):
    def _manager(self, tmp_dir, loader=None):
        return CollectionManager(Path(tmp_dir) / "collections", entries_loader=loader)

    def test_a_collection_with_no_list_file_holds_no_paths(self):
        with TemporaryDirectory() as tmp_dir:
            self.assertEqual(self._manager(tmp_dir).paths("never-created"), [])

    def test_without_a_loader_there_are_no_entries_to_show(self):
        with TemporaryDirectory() as tmp_dir:
            manager = self._manager(tmp_dir)
            slug = manager.create("RPGs")
            manager.add(slug, ["/g/SFC/a.sfc"])
            self.assertEqual(manager.load_entries(slug), [])


class NamesThatCollideTests(unittest.TestCase):
    def _manager(self, tmp_dir):
        return CollectionManager(Path(tmp_dir) / "collections")

    def test_three_names_that_slugify_alike_all_coexist(self):
        with TemporaryDirectory() as tmp_dir:
            manager = self._manager(tmp_dir)
            slugs = [
                manager.create("RPGs"),
                manager.create("RPGs!"),
                manager.create("RPGs?"),
            ]
            self.assertEqual(slugs, ["rpgs", "rpgs-2", "rpgs-3"])

    def test_renaming_onto_another_collections_name_is_refused(self):
        with TemporaryDirectory() as tmp_dir:
            manager = self._manager(tmp_dir)
            manager.create("RPGs")
            other = manager.create("Shooters")
            with self.assertRaises(ValueError):
                manager.rename(other, "rpgs")

    def test_renaming_a_collection_that_is_not_there_is_refused(self):
        with TemporaryDirectory() as tmp_dir:
            with self.assertRaises(ValueError):
                self._manager(tmp_dir).rename("never-created", "RPGs")

    def test_a_rename_of_a_game_no_collection_holds_changes_nothing(self):
        with TemporaryDirectory() as tmp_dir:
            manager = self._manager(tmp_dir)
            slug = manager.create("RPGs")
            manager.add(slug, ["/g/SFC/a.sfc"])
            manager.repath_rom("/g/SFC/b.sfc", "/g/SFC/c.sfc")
            self.assertEqual(manager.paths(slug), ["/g/SFC/a.sfc"])


class SmartPlaylistTests(unittest.TestCase):
    """Smart playlists (issue 1170): rules instead of a list."""

    RULES = {"match": "all", "rules": [{"field": "favorite", "op": "yes"}]}

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name) / "collections"
        self.resolved = []

        def resolver(slug, definition):
            self.resolved.append((slug, definition))
            return [{"path": "/g/SFC/a.sfc"}, {"path": "/g/FC/b.nes"}]

        self.manager = CollectionManager(self.dir, entries_loader=lambda paths: paths, smart_resolver=resolver)

    def test_create_smart_writes_rules_and_marks_the_index(self):
        slug = self.manager.create_smart("Favs", self.RULES)
        self.assertTrue(self.manager.is_smart(slug))
        self.assertEqual(self.manager.list_collections(), [{"slug": slug, "name": "Favs", "kind": "smart"}])
        self.assertIn("kind: smart", (self.dir / "collections.yaml").read_text())
        self.assertTrue((self.dir / f"{slug}.rules.yaml").exists())
        self.assertFalse((self.dir / f"{slug}.list").exists())
        self.assertEqual(self.manager.rules(slug), self.RULES)
        self.assertEqual(self.manager.list_slugs("smart"), [slug])
        self.assertEqual(self.manager.list_slugs("list"), [])

    def test_its_games_come_from_the_resolver(self):
        slug = self.manager.create_smart("Favs", self.RULES)
        self.assertEqual(self.manager.paths(slug), ["/g/SFC/a.sfc", "/g/FC/b.nes"])
        self.assertEqual(self.manager.load_entries(slug), [{"path": "/g/SFC/a.sfc"}, {"path": "/g/FC/b.nes"}])
        self.assertTrue(self.manager.contains(slug, "/g/FC/b.nes"))
        self.assertEqual(self.resolved[0], (slug, self.RULES))

    def test_without_a_resolver_it_is_empty(self):
        manager = CollectionManager(self.dir)
        slug = manager.create_smart("Favs", self.RULES)
        self.assertEqual(manager.paths(slug), [])

    def test_nothing_is_added_or_removed_by_hand(self):
        slug = self.manager.create_smart("Favs", self.RULES)
        self.assertEqual(self.manager.add(slug, ["/g/x.sfc"]), 0)
        self.assertEqual(self.manager.remove(slug, ["/g/SFC/a.sfc"]), 0)
        self.assertFalse((self.dir / f"{slug}.list").exists())

    def test_renames_and_deletes_of_roms_leave_it_alone(self):
        smart_slug = self.manager.create_smart("Favs", self.RULES)
        list_slug = self.manager.create("Mine")
        self.manager.add(list_slug, ["/g/SFC/a.sfc"])
        self.manager.repath_rom("/g/SFC/a.sfc", "/g/SFC/z.sfc")
        self.manager.forget_rom("/g/FC/b.nes")
        self.assertEqual(self.manager.paths(list_slug), ["/g/SFC/z.sfc"])
        self.assertFalse((self.dir / f"{smart_slug}.list").exists())
        self.assertEqual(self.resolved, [])

    def test_set_rules_and_refusals(self):
        slug = self.manager.create_smart("Favs", self.RULES)
        other = {"match": "any", "rules": [{"field": "play_count", "op": "is", "value": 0}], "limit": {"count": 5, "by": "random"}}
        self.manager.set_rules(slug, other)
        self.assertEqual(self.manager.rules(slug), other)
        hand_made = self.manager.create("Mine")
        self.assertIsNone(self.manager.rules(hand_made))
        self.assertFalse(self.manager.is_smart("nope"))
        with self.assertRaises(ValueError):
            self.manager.set_rules(hand_made, other)
        with self.assertRaises(ValueError):
            self.manager.convert_to_list(hand_made)
        with self.assertRaises(ValueError):
            self.manager.create_smart("mine", other)

    def test_convert_to_list_keeps_todays_games(self):
        slug = self.manager.create_smart("Favs", self.RULES)
        self.assertEqual(self.manager.convert_to_list(slug), 2)
        self.assertFalse(self.manager.is_smart(slug))
        self.assertFalse((self.dir / f"{slug}.rules.yaml").exists())
        self.assertEqual(self.manager.paths(slug), ["/g/SFC/a.sfc", "/g/FC/b.nes"])
        self.assertEqual(self.manager.list_collections()[0]["kind"], "list")

    def test_convert_when_the_rules_file_is_already_gone(self):
        slug = self.manager.create_smart("Favs", self.RULES)
        (self.dir / f"{slug}.rules.yaml").unlink()
        self.assertTrue(self.manager.is_smart(slug))  # the index still says so
        self.assertEqual(self.manager.rules(slug), {"match": "all", "rules": []})
        self.assertEqual(self.manager.convert_to_list(slug), 2)

    def test_delete_removes_the_rules_file(self):
        slug = self.manager.create_smart("Favs", self.RULES)
        self.manager.delete(slug)
        self.assertFalse((self.dir / f"{slug}.rules.yaml").exists())
        self.assertEqual(self.manager.list_collections(), [])

    def test_a_broken_rules_file_is_set_aside_and_the_playlist_stays_smart(self):
        slug = self.manager.create_smart("Favs", self.RULES)
        rules_file = self.dir / f"{slug}.rules.yaml"
        for broken in ("- just\n- a list\n", "{unclosed: [\n"):
            rules_file.write_text(broken)
            with self.assertLogs("openemux.core.state_recovery", "WARNING"):
                self.assertEqual(self.manager.rules(slug), {"match": "all", "rules": []})
            self.assertTrue(self.manager.is_smart(slug))
            self.assertTrue(list(self.dir.glob(f"{slug}.rules.yaml.broken-*")))

    def test_an_older_version_dropping_the_kind_does_not_lose_it(self):
        slug = self.manager.create_smart("Favs", self.RULES)
        # An older OpenEmux rewrites the index with slug and name only.
        (self.dir / "collections.yaml").write_text(f"version: 1\ncollections:\n- slug: {slug}\n  name: Favs\n")
        self.assertTrue(self.manager.is_smart(slug))
        self.assertEqual(self.manager.list_collections()[0]["kind"], "smart")
        self.assertEqual(self.manager.rules(slug), self.RULES)

    def test_a_broken_rules_file_keeps_it_smart_when_the_index_had_no_kind(self):
        slug = self.manager.create_smart("Favs", self.RULES)
        # An older OpenEmux dropped the kind, then the rules file broke.
        (self.dir / "collections.yaml").write_text(f"version: 1\ncollections:\n- slug: {slug}\n  name: Favs\n")
        (self.dir / f"{slug}.rules.yaml").write_text("{unclosed: [\n")
        with self.assertLogs("openemux.core.state_recovery", "WARNING"):
            self.assertEqual(self.manager.rules(slug), {"match": "all", "rules": []})
        self.assertFalse((self.dir / f"{slug}.rules.yaml").exists())
        self.assertTrue(self.manager.is_smart(slug))
        self.assertIn("kind: smart", (self.dir / "collections.yaml").read_text())

    def test_a_new_list_ignores_the_rules_an_older_version_left_behind(self):
        # An older OpenEmux deleted a smart "Favs" knowing only its list file.
        self.manager.create("Other")
        (self.dir / "favs.rules.yaml").write_text("match: all\nrules: []\n")
        slug = self.manager.create("Favs")
        self.assertEqual(slug, "favs")
        self.assertFalse(self.manager.is_smart(slug))
        self.assertFalse((self.dir / "favs.rules.yaml").exists())
        self.assertEqual(self.manager.add(slug, ["/g/x.sfc"]), 1)

    def test_a_lost_index_rebuilds_smart_playlists_from_their_rules(self):
        smart_slug = self.manager.create_smart("Best Favs", self.RULES)
        list_slug = self.manager.create("Mine")
        (self.dir / "collections.yaml").unlink()
        listed = {c["slug"]: c["kind"] for c in self.manager.list_collections()}
        self.assertEqual(listed, {smart_slug: "smart", list_slug: "list"})
        self.assertEqual(self.manager.get_name(smart_slug), "Best Favs")

    def test_a_rules_file_with_no_slug_is_not_rebuilt_into_a_playlist(self):
        self.manager.create("Mine")
        (self.dir / ".rules.yaml").write_text("match: all\nrules: []\n")
        (self.dir / "collections.yaml").unlink()
        self.assertEqual([c["slug"] for c in self.manager.list_collections()], ["mine"])


if __name__ == "__main__":
    unittest.main()
