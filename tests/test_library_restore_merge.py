"""Merging a library backup into the library here, end to end (issue 1479)."""

import json
from unittest import mock

from openemux.core import library_preview as lp
from openemux.core import library_restore as lr
from openemux.core import library_stores
from tests.library_backup_case import LibraryCase
from tests.test_library_restore import rewrite


class MergeCase(LibraryCase):
    def setUp(self):
        super().setUp()
        self.old = self.filled()
        self.archive = self.old.back_up()
        self.new = self.computer("new")
        self.alpha = self.new.add("SFC/Alpha.sfc", b"alpha" * 10)
        self.mine = self.new.add("SFC/Mine.sfc", b"mine")
        self.new.add("SFC/covers/Alpha.jpg", b"my jpg")
        self.new.set_stores(
            playlists={
                "favorites": [self.mine],
                "collections": [{"slug": "mine", "name": "best", "kind": "list", "games": [self.mine]}],
            },
            play_history={
                self.alpha: {"last_played": 500.0, "play_count": 1, "play_seconds": 20.0},
                self.mine: {"last_played": 1.0, "play_count": 1, "play_seconds": 2.0},
            },
            game_metadata={self.alpha: {"rating": "2"}},
            cores={self.alpha: "bsnes_libretro.so"},
        )
        self.before = self.new.stores()

    def merge(self, computer=None, archive=None):
        computer = computer or self.new
        computer.stage(archive or self.archive, mode=lr.MODE_MERGE)
        return computer.restart()


class MergeTests(MergeCase):
    def test_nothing_here_is_lost_and_the_backup_is_added(self):
        result = self.merge()
        self.assertEqual((result["error"], result["mode"]), (None, "merge"))
        stores = self.new.stores()
        playlists = stores["playlists"]
        disc = str(self.new.roms / "PS" / "Disc.cue")
        self.assertEqual(playlists["favorites"], sorted([self.mine, self.alpha]))
        self.assertEqual(
            [(entry["slug"], entry["name"], entry.get("games")) for entry in playlists["collections"]],
            [("mine", "best", [self.mine, disc, self.alpha]), ("played", "Played", None)],
        )
        self.assertEqual(
            stores["play_history"][self.alpha], {"last_played": 500.0, "play_count": 3, "play_seconds": 60.0}
        )
        self.assertEqual(stores["play_history"][self.mine], self.before["play_history"][self.mine])
        self.assertEqual(stores["game_metadata"][self.alpha], {"rating": "2"})
        self.assertEqual(stores["game_metadata"][disc], {"rating": "4", "notes": "Good", "hidden": "1"})
        self.assertEqual(stores["cores"], {self.alpha: "bsnes_libretro.so"})
        self.assertEqual(stores["shaders"], {self.alpha: "crt-easymode"})
        files = self.new.files()
        # The picture here stays; the missing ones are added.
        self.assertEqual(files["SFC/covers/Alpha.jpg"], b"my jpg")
        self.assertNotIn("SFC/covers/Alpha.png", files)
        self.assertEqual(files["SFC/labels/Alpha.png"], b"label")
        self.assertEqual(files["PS/Disc.cue"], self.old.files()["PS/Disc.cue"])

    def test_a_smart_playlist_rule_with_an_impossible_number_is_dropped(self):
        def damage(document):
            for entry in document["stores"]["playlists"]["collections"]:
                if entry["kind"] == "smart":
                    entry["rules"]["rules"].append({"field": "play_count", "op": "at_least", "value": 10**400})

        damaged = rewrite(self.archive, self.tmp / "damaged.zip", damage)
        for mode in lr.MODES:
            with self.subTest(mode):
                new = self.computer(mode)
                new.stage(damaged, mode=mode)
                self.assertIsNone(new.restart()["error"])
                played = [entry for entry in new.stores()["playlists"]["collections"] if entry["kind"] == "smart"]
                self.assertEqual(
                    [entry["rules"]["rules"] for entry in played],
                    [[{"field": "play_count", "op": "at_least", "value": 1}]],
                )

    def test_merging_twice_is_merging_once(self):
        self.merge()
        once = self.new.snapshot()
        self.merge()
        self.assertEqual(self.new.snapshot(), once)

    def test_a_backup_made_here_raises_no_play_time(self):
        self.old.set_stores(
            play_history={self.game: {"last_played": 900.0, "play_count": 5, "play_seconds": 400.0}},
            play_sessions={self.game: {"console": "SFC", "sessions": [[1798000000, 60], [1799000000, 300]]}},
        )
        before = self.old.stores()
        self.merge(self.old)
        self.assertEqual(self.old.stores(), before)

    def test_what_is_done_after_the_copy_is_kept(self):
        self.new.stage(self.archive, mode=lr.MODE_MERGE)
        self.new.set_stores(game_metadata={self.alpha: {"rating": "5", "notes": "Played since"}})
        self.assertIsNone(self.new.restart()["error"])
        self.assertEqual(self.new.stores()["game_metadata"][self.alpha], {"rating": "5", "notes": "Played since"})

    def test_the_undo_brings_back_the_library_from_before(self):
        self.merge()
        self.assertTrue(lr.stage_undo(self.new.config))
        self.assertIsNone(self.new.restart()["error"])
        self.assertEqual(self.new.stores(), self.before)
        self.assertEqual(self.new.files()["SFC/covers/Alpha.jpg"], b"my jpg")

    def test_games_waiting_here_keep_waiting(self):
        waiting = str(self.new.roms / "SFC" / "Far.sfc")
        self.new.config.waiting_games.replace({waiting: {"console": "SFC", "size": 3, "quick": "x"}})
        self.new.set_stores(play_history={waiting: {"last_played": 1.0, "play_count": 1, "play_seconds": 1.0}})
        self.merge()
        self.assertIn(waiting, self.new.config.waiting_games.paths())
        self.assertIn(waiting, self.new.stores()["play_history"])

    def test_a_crash_after_writing_is_finished_with_the_same_merge(self):
        whole = self.computer("whole")
        for path in ("SFC/Alpha.sfc", "SFC/Mine.sfc"):
            whole.add(path, (self.new.roms / path).read_bytes())
        whole.add("SFC/covers/Alpha.jpg", b"my jpg")
        whole.set_stores(**json.loads(json.dumps(self.before).replace(str(self.new.roms), str(whole.roms))))
        self.merge(whole)
        real = library_stores.write_stores

        def write_then_die(config, stores):
            real(config, stores)
            raise KeyboardInterrupt

        self.new.stage(self.archive, mode=lr.MODE_MERGE)
        with mock.patch.object(lr.library_stores, "write_stores", write_then_die):
            with self.assertRaises(KeyboardInterrupt):
                lr.apply_pending(self.new.config)
        self.new.reload()
        self.assertIsNone(self.new.restart()["error"])
        self.assertEqual(
            json.dumps(self.new.stores(), sort_keys=True),
            json.dumps(whole.stores(), sort_keys=True).replace(str(whole.roms), str(self.new.roms)),
        )

    def test_a_restore_staged_before_there_was_a_merge_replaces(self):
        self.new.stage(self.archive)
        pending = lr._pending_file(self.new.config)
        note = json.loads(pending.read_text())
        self.assertEqual(note.pop("mode"), "replace")
        pending.write_text(json.dumps(note))
        self.assertIsNone(self.new.restart()["error"])
        self.assertNotIn(self.mine, self.new.stores()["playlists"]["favorites"])

    def test_the_plan_of_each_mode(self):
        _backup, plan = self.new.plan(self.archive)
        self.assertIs(plan.for_mode(lr.MODE_REPLACE), plan)
        merged = plan.for_mode(lr.MODE_MERGE)
        self.assertEqual(plan.cleared, [self.mine])
        self.assertEqual(merged.cleared, [])
        self.assertLess(len(merged.files), len(plan.files))
        self.assertTrue(all(not file.replaces for file in merged.files))
        self.assertEqual(merged.matched, plan.matched)


class PreviewTests(MergeCase):
    def preview(self, computer=None):
        computer = computer or self.new
        index = computer.scan()
        backup, plan = computer.plan(self.archive)
        return lp.build_preview(backup, plan, computer.config, index)

    @staticmethod
    def titles(groups):
        return [(group, [game.title for game in games]) for group, games in groups]

    def test_the_groups_of_each_mode(self):
        preview = self.preview()
        self.assertEqual(
            self.titles(preview.games(lr.MODE_MERGE)),
            [("here", ["Alpha"]), ("new", ["Alpha (IPS)", "Disc"])],
        )
        self.assertEqual(
            self.titles(preview.games(lr.MODE_REPLACE)),
            [("cleared", ["Mine"]), ("here", ["Alpha"]), ("new", ["Alpha (IPS)", "Disc"])],
        )
        self.assertEqual((preview.count("new"), preview.count("waiting")), (2, 0))
        alpha = preview.groups["here"][0]
        self.assertEqual(alpha.console, "SFC")
        self.assertEqual(alpha.rom, {"path": self.alpha, "console": "SFC", "name": "Alpha"})
        self.assertEqual(alpha.cover_member, "roms/SFC/covers/Alpha.png")
        self.assertEqual(
            alpha.changes,
            [
                ("favorite",), ("collections", 1), ("play_time", 20.0, 60.0), ("times_played", 1, 3),
                ("cheats",), ("settings",), ("label",),
            ],
        )
        self.assertEqual(preview.groups["cleared"][0].rom, {"path": self.mine, "console": "SFC", "name": "Mine"})

    def test_what_the_preview_says_is_what_the_merge_does(self):
        preview = self.preview()
        favorites = set(self.before["playlists"]["favorites"])
        promised = {
            game.path for games in preview.groups.values() for game in games if ("favorite",) in game.changes
        }
        self.merge()
        self.assertEqual(set(self.new.stores()["playlists"]["favorites"]) - favorites, promised)

    def test_titles_games_without_a_file_and_games_left_out(self):
        self.old.set_stores(game_metadata={self.game: {"title": "The Alpha"}})
        archive = self.archive = self.old.back_up()
        other = self.computer("other")
        other.add("SFC/Alpha.sfc", b"another alpha")
        other.set_stores(game_metadata={str(other.roms / "SFC" / "Alpha.sfc"): {"title": "  "}})
        backup = lr.open_backup(archive)
        index = other.scan()
        plan = lr.plan_restore(backup, other.config, index)
        plan.waiting[next(iter(plan.found))] = plan.found.pop(next(iter(plan.found)))
        preview = lp.build_preview(backup, plan, other.config, index)
        left_out = preview.groups["left_out"]
        self.assertEqual([game.title for game in left_out], ["Alpha (IPS)", "The Alpha"])
        self.assertEqual(left_out[1].rom, {})
        self.assertEqual([game.title for game in preview.groups["waiting"]], ["Disc"])
        # A game here with no metadata store entry of its own is still listed.
        self.assertEqual(preview.groups["cleared"][0].title, "Alpha")

    def test_a_store_here_that_cannot_be_read_is_empty(self):
        self.new.config.store_path("cheats").write_text("{broken")
        alpha = self.preview().groups["here"][0]
        self.assertIn(("cheats",), alpha.changes)
