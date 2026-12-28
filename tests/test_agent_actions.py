"""Every MCP tool, run against a real window (issue 1031).

The calls go through the bridge host's ``dispatch`` -- the same path a request
from ``openemux-mcp`` takes once it is on the main loop -- so the schema check,
the confirm rule and the window's own methods are all in the loop. Only what
would leave the process (a game, a download, a lookup) is stubbed.
"""

import shutil
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.window_harness import WindowCase

if HAVE_DISPLAY:
    from openemux.core import theme_archive
    from openemux.core.mcp.catalog import TOOLS
    from openemux.ui import agent_actions as actions_module
    from openemux.ui.agent_actions import AgentActions, AgentError
    from openemux.ui.scopes import ALL_CONSOLES_ID


@needs_display
class _AgentCase(WindowCase):
    library = {
        "SFC": ["Chrono Trigger.sfc", "Super Metroid.sfc"],
        "FC": ["Metroid.nes"],
    }
    CT = "SFC/Chrono Trigger.sfc"
    SM = "SFC/Super Metroid.sfc"
    MET = "FC/Metroid.nes"

    def setUp(self):
        super().setUp()
        self.config.set_ai_agents_enabled(True)
        self.actions = self.win.agents.actions

    def answer(self, tool, **arguments):
        return self.win.agents.dispatch({"tool": tool, "arguments": arguments})

    def ok(self, tool, **arguments):
        response = self.answer(tool, **arguments)
        self.assertTrue(response["ok"], response)
        return response["result"]

    def refused(self, tool, **arguments):
        response = self.answer(tool, **arguments)
        self.assertFalse(response["ok"], response)
        return response["error"]

    def rom(self, game_id):
        return self.actions.resolve(game_id)

    def patch(self, target, attribute, **kwargs):
        patcher = mock.patch.object(target, attribute, **kwargs)
        mocked = patcher.start()
        self.addCleanup(patcher.stop)
        return mocked


class HandlerTableTests(_AgentCase):
    def test_every_tool_has_a_handler(self):
        for tool in TOOLS:
            self.assertTrue(callable(getattr(AgentActions, f"tool_{tool.name}", None)), tool.name)


class GameIdTests(_AgentCase):
    def test_ids_are_paths_in_the_roms_folder(self):
        self.assertEqual(set(self.actions.library()), {self.CT, self.SM, self.MET})

    def test_a_game_outside_the_roms_folder_is_named_by_its_path(self):
        self.assertEqual(self.actions.game_id({"path": "/elsewhere/x.sfc"}), "/elsewhere/x.sfc")

    def test_backslashes_and_full_paths_resolve_too(self):
        self.assertEqual(self.actions.resolve("SFC\\Chrono Trigger.sfc")["name"], "Chrono Trigger")
        full = str(self.rom(self.CT)["path"])
        self.assertEqual(self.actions.resolve(full)["name"], "Chrono Trigger")
        with self.assertRaises(AgentError):
            self.actions.resolve("SFC/Nope.sfc")

    def test_another_spelling_never_picks_a_subfolder_game(self):
        # Review of issue 1489: "\udce9" with its backslash turned into "/" is
        # also the path of a file in a subfolder called "Caf".
        bad, nested = {"path": "/roms/SFC/Caf\udce9 Run.sfc"}, {"path": "/roms/SFC/Caf/udce9 Run.sfc"}
        names = {"SFC/Caf/udce9 Run.sfc": [("SFC/Caf\\udce9 Run.sfc", bad), ("SFC/Caf/udce9 Run.sfc", nested)]}
        self.assertIs(self.actions._find("SFC/Caf\\udce9 Run.sfc", names), bad)
        self.assertIs(self.actions._find("SFC/Caf\udce9 Run.sfc", names), bad)
        self.assertIs(self.actions._find("SFC/Caf/udce9 Run.sfc", names), nested)
        for spelling in ("SFC/Caf\\\\udce9 Run.sfc", "SFC\\Caf\\udce9 Run.sfc"):
            with self.subTest(spelling), self.assertRaisesRegex(AgentError, "fits 2 games"):
                self.actions._find(spelling, names)

    def test_another_spelling_finds_the_only_game_it_fits(self):
        rom = {"path": "/roms/SFC/Caf\udce9 Run.sfc"}
        names = {"SFC/Caf/udce9 Run.sfc": [("SFC/Caf\\udce9 Run.sfc", rom)]}
        self.assertIs(self.actions._find("SFC/Caf\\\\udce9 Run.sfc", names), rom)
        self.assertIsNone(self.actions._find("SFC/Other.sfc", names))

    def test_an_id_from_before_a_folder_rename_still_resolves(self):
        # Issue 1147: the folder is called "snes" now; ids an agent kept
        # name the console id.
        names = {"snes/Chrono Trigger.sfc": [("snes/Chrono Trigger.sfc", {"name": "Chrono Trigger"})]}
        roms = Path(self.win.roms_path)
        (roms / "snes").mkdir()
        self.config.assign_console_folder("snes", "SFC")
        found = self.actions._resolve_by_console_id("SFC/Chrono Trigger.sfc", names)
        self.assertEqual(found["name"], "Chrono Trigger")
        self.assertIsNone(self.actions._resolve_by_console_id("Chrono Trigger.sfc", names))
        self.assertIsNone(self.actions._resolve_by_console_id("XYZ/Chrono Trigger.sfc", names))
        self.assertIsNone(self.actions._resolve_by_console_id("SFC/Other.sfc", names))
        with self.assertRaises(AgentError):
            self.actions.resolve("GBA/Nope.gba")


class RomPatchSummaryTests(_AgentCase):
    def test_a_patch_names_its_format_status_and_base(self):
        # Issue 1169: an agent sees which game a patch plays.
        base = self.rom(self.CT)["path"]
        patch = {"name": "Hack", "console": "SFC", "path": "/elsewhere/Hack.bps",
                 "patch": {"format": "bps", "base": base}}
        self.assertEqual(self.actions.summary(patch)["patch"],
                         {"format": "bps", "status": "ready", "base": self.CT})
        patch["patch"] = {"format": "ips", "base": ""}
        self.assertEqual(self.actions.summary(patch)["patch"],
                         {"format": "ips", "status": "base_missing", "base": None})
        self.assertNotIn("patch", self.actions.summary(self.rom(self.CT)))


class StatusTests(_AgentCase):
    def test_idle(self):
        status = self.ok("get_status")
        self.assertIsNone(status["playing"])
        self.assertFalse(status["big_picture"])
        self.assertIn(status["package"], ("source", "system", "flatpak", "appimage", "windows"))

    def test_playing_and_busy(self):
        self.patch(self.win.runtime_manager, "is_running", return_value=True)
        self.win.runtime_manager.active_rom = self.rom(self.CT)
        self.addCleanup(setattr, self.win.runtime_manager, "active_rom", None)
        self.win.tasks._tasks["t"] = {"id": "t", "kind": "scan", "label": "Scanning", "current": 1, "total": 3}
        self.addCleanup(self.win.tasks._tasks.pop, "t", None)
        status = self.ok("get_status")
        self.assertEqual(status["playing"]["id"], self.CT)
        self.assertEqual(status["background_tasks"][0]["kind"], "scan")


class LibraryTests(_AgentCase):
    def test_consoles(self):
        consoles = self.ok("list_consoles")["consoles"]
        self.assertEqual({c["id"] for c in consoles}, {"SFC", "FC"})
        self.patch(self.win.runtime_manager.retroarch_launcher, "resolve_core_path", return_value="/c/snes9x_libretro.so")
        everything = self.ok("list_consoles", include_empty=True)["consoles"]
        self.assertGreater(len(everything), 2)
        self.assertEqual(everything[0]["core"], "snes9x_libretro.so")

    def test_listing_and_searching(self):
        listed = self.ok("list_games", scope="SFC", sort="name_desc", limit=1, offset=0)
        self.assertEqual(listed["total"], 2)
        self.assertEqual([g["id"] for g in listed["games"]], [self.SM])
        self.win.play_history.record_play_time(self.rom(self.SM)["path"], 600)
        self.win.game_metadata.set_fields(self.rom(self.CT)["path"], {"rating": "4"})
        for order, first in (("most_played", self.SM), ("highest_rated", self.CT)):
            with self.subTest(order=order):
                listed = self.ok("list_games", scope="SFC", sort=order)
                self.assertEqual(listed["games"][0]["id"], first)
        self.assertEqual(self.ok("list_games")["total"], 3)
        self.assertEqual(self.ok("list_games", query="metroid")["total"], 2)
        self.assertEqual(self.ok("list_games", missing_artwork=True)["total"], 3)

    def test_scopes(self):
        self.assertEqual(self.ok("list_games", scope="favorites")["total"], 0)
        self.win.play_history.record_launch(str(self.rom(self.MET)["path"]))
        self.assertEqual([g["id"] for g in self.ok("list_games", scope="recent")["games"]], [self.MET])
        slug = self.ok("create_collection", name="Metroids", games=[self.SM, self.MET])["id"]
        self.assertEqual(self.ok("list_games", scope=f"collection:{slug}")["total"], 2)
        self.assertIn("No collection", self.refused("list_games", scope="collection:nope"))
        self.assertIn("Unknown scope", self.refused("list_games", scope="sideways"))

    def test_scope_words_round_trip(self):
        for word in ("all", "favorites", "recent", "SFC", "collection:x"):
            if word == "collection:x":
                self.patch(self.win.collection_manager, "get_name", return_value="X")
            self.assertEqual(self.actions.scope_word(self.actions.scope_id(word)), word)

    def test_one_game(self):
        game = self.ok("get_game", game=self.CT)
        self.assertEqual(game["name"], "Chrono Trigger")
        self.assertEqual(game["play_count"], 0)
        self.assertIsNone(game["last_played"])
        self.assertIn("red", game["cartridge_colors"])
        slug = self.ok("create_collection", name="RPG", games=[self.CT])["id"]
        self.assertEqual(self.ok("get_game", game=self.CT)["collections"], [{"id": slug, "name": "RPG"}])
        self.assertIn("No game", self.refused("get_game", game="x"))

    def test_rescan(self):
        one = self.patch(self.win, "_rescan_single_console", return_value=True)
        every = self.patch(self.win, "_rescan_all_consoles", return_value=False)
        self.assertEqual(self.ok("rescan_library", console="SFC"), {"started": True, "queued": False})
        one.assert_called_once_with("SFC", show_toast=True)
        self.assertEqual(self.ok("rescan_library"), {"started": False, "queued": True})
        every.assert_called_once()

    def test_import(self):
        source = self.tmp / "new.sfc"
        source.write_bytes(b"rom")
        self.assertIn("Not found", self.refused("import_roms", paths=[str(self.tmp / "gone.sfc")]))
        run = self.patch(self.win.imports, "_run")
        with mock.patch.object(actions_module, "collect_ambiguous_extensions", return_value={".bin": ["MD", "PS"]}):
            self.assertIn(".bin", self.refused("import_roms", paths=[str(source)]))
            self.assertEqual(self.ok("import_roms", paths=[str(source)], console="SFC")["files"], 1)
        self.assertTrue(self.ok("import_roms", paths=[str(source)])["started"])
        run.assert_called_with([str(source)], {}, forced_console=None)
        self.win.imports.running = True
        self.addCleanup(setattr, self.win.imports, "running", False)
        self.assertIn("already running", self.refused("import_roms", paths=[str(source)]))
        self.assertEqual(run.call_count, 2)

    def test_rename(self):
        self.assertIn("empty", self.refused("rename_game", game=self.CT, name="  "))
        renamed = self.ok("rename_game", game=self.CT, name="Chrono Trigger (USA)")["renamed"]
        self.assertEqual(renamed, "SFC/Chrono Trigger (USA).sfc")
        self.patch(self.win, "_apply_rename")
        self.assertIn("could not rename", self.refused("rename_game", game=self.SM, name="Other"))

    def test_an_arcade_game_keeps_its_name(self):
        # Issue 1142: FinalBurn Neo opens the set by its file name.
        sf2 = {"path": "/roms/ARCADE/sf2.zip", "name": "sf2", "console": "ARCADE"}
        self.patch(self.actions, "resolve", return_value=sf2)
        apply_rename = self.patch(self.win, "_apply_rename")
        self.assertIn("keeps its set name", self.refused("rename_game", game="ARCADE/sf2.zip", name="Street Fighter II"))
        apply_rename.assert_not_called()

    def test_delete_needs_confirm_and_reports_what_went(self):
        delete = self.patch(self.win, "_delete_roms")
        self.assertIn("confirm", self.refused("delete_game", games=[self.CT]))
        delete.assert_not_called()
        full = self.actions.library()
        without = {key: value for key, value in full.items() if key != self.CT}
        with mock.patch.object(AgentActions, "library", side_effect=[full, without]):
            result = self.ok("delete_game", games=[self.CT, self.SM], confirm=True)
        self.assertEqual(result, {"moved_to_trash": [self.CT], "failed": [self.SM]})


class HiddenGamesTests(_AgentCase):
    """Issue 1459: listed in the "hidden" scope alone, found by id anywhere."""

    def test_hiding_takes_a_game_out_of_every_scope_but_hidden(self):
        self.ok("set_favorite", games=[self.CT], favorite=True)
        slug = self.ok("create_collection", name="Mine", games=[self.CT, self.SM])["id"]
        self.assertEqual(self.ok("set_hidden", games=[self.CT], hidden=True), {"changed": 1})
        self.assertEqual(self.ok("set_hidden", games=[self.CT], hidden=True), {"changed": 0})
        for scope, total in (("all", 2), ("SFC", 1), ("favorites", 0), ("hidden", 1), (f"collection:{slug}", 1)):
            self.assertEqual(self.ok("list_games", scope=scope)["total"], total, scope)
        self.assertEqual(self.ok("list_games", scope="hidden")["games"][0]["id"], self.CT)
        consoles = {c["id"]: c["games"] for c in self.ok("list_consoles")["consoles"]}
        self.assertEqual(consoles["SFC"], 1)
        mine = next(c for c in self.ok("list_collections")["collections"] if c["id"] == slug)
        self.assertEqual(mine["games"], 1)

    def test_an_id_still_finds_it_and_says_so(self):
        self.assertFalse(self.ok("get_game", game=self.CT)["hidden"])
        self.ok("set_hidden", games=[self.CT], hidden=True)
        self.assertTrue(self.ok("get_game", game=self.CT)["hidden"])
        self.assertEqual(self.ok("set_hidden", games=[self.CT], hidden=False), {"changed": 1})

    def test_the_page_can_be_shown_and_library_wide_work_covers_it(self):
        self.ok("set_hidden", games=[self.CT], hidden=True)
        self.ok("show_scope", scope="hidden")
        self.assertEqual(self.ok("get_status")["showing"], "hidden")
        self.assertEqual(len(self.actions.scope_games(ALL_CONSOLES_ID, with_hidden=True)), 3)
        self.assertEqual(sum(map(len, self.actions.resource_library()["consoles"].values())), 2)


class CollectionTests(_AgentCase):
    def test_favorites(self):
        self.assertEqual(self.ok("set_favorite", games=[self.CT, self.SM], favorite=True), {"changed": 2})
        self.assertEqual(self.ok("set_favorite", games=[self.CT], favorite=True), {"changed": 0})
        self.assertEqual(self.ok("list_games", scope="favorites")["total"], 2)

    def test_the_collection_lifecycle(self):
        slug = self.ok("create_collection", name="Best")["id"]
        self.assertEqual(self.ok("list_collections")["collections"], [{"id": slug, "name": "Best", "games": 0, "kind": "list"}])
        self.assertEqual(self.ok("add_to_collection", collection=slug, games=[self.CT, self.MET])["added"], 2)
        self.assertEqual(self.ok("remove_from_collection", collection=slug, games=[self.MET])["removed"], 1)
        self.assertEqual(self.ok("rename_collection", collection=slug, name="Top")["name"], "Top")
        self.assertIn("confirm", self.refused("delete_collection", collection=slug))
        self.assertEqual(self.ok("delete_collection", collection=slug, confirm=True), {"deleted": slug})
        self.assertIn("No collection", self.refused("add_to_collection", collection=slug, games=[self.CT]))

    def test_names_the_manager_refuses(self):
        self.assertIn("Could not create", self.refused("create_collection", name="   "))
        slug = self.ok("create_collection", name="A")["id"]
        self.assertIn("Could not rename", self.refused("rename_collection", collection=slug, name="  "))


class SmartCollectionTests(_AgentCase):
    """Smart collections (issue 1170) over MCP."""

    SNES = [{"field": "console", "op": "any_of", "value": ["SFC"]}]

    def test_the_smart_collection_lifecycle(self):
        made = self.ok("create_smart_collection", name="SNES", rules=self.SNES)
        slug = made["id"]
        self.assertEqual(made["games"], 2)
        listed = self.ok("list_collections")["collections"]
        self.assertEqual(listed, [{
            "id": slug, "name": "SNES", "games": 2, "kind": "smart",
            "rules": {"match": "all", "rules": self.SNES},
        }])
        self.assertEqual(self.ok("list_games", scope=f"collection:{slug}")["total"], 2)
        self.assertEqual(
            self.ok("set_smart_collection_rules", collection=slug, match="any",
                    rules=[{"field": "console", "op": "any_of", "value": ["FC"]}],
                    limit={"count": 1, "by": "random"}),
            {"id": slug, "games": 1},
        )
        self.assertEqual(
            self.win.collection_manager.rules(slug)["limit"], {"count": 1, "by": "random"}
        )
        self.assertIn("smart collection", self.refused("add_to_collection", collection=slug, games=[self.CT]))
        self.assertIn("smart collection", self.refused("remove_from_collection", collection=slug, games=[self.CT]))
        self.assertIn(slug, [entry["id"] for entry in self.ok("get_game", game=self.MET)["collections"]])

    def test_rules_that_cannot_work_are_refused(self):
        self.assertIn("operators", self.refused(
            "create_smart_collection", name="X", rules=[{"field": "favorite", "op": "contains"}]))
        self.assertIn("does not fit", self.refused(
            "create_smart_collection", name="X", rules=[{"field": "players", "op": "between", "value": [1]}]))
        self.assertIn("not a known argument", self.refused(
            "create_smart_collection", name="X", rules=[{"field": "favorite", "op": "yes", "x": 1}]))
        self.assertIn("no console XYZ", self.refused(
            "create_smart_collection", name="X",
            rules=[{"field": "console", "op": "any_of", "value": ["SNES", "XYZ"]}]))

    def test_a_console_alias_is_saved_as_its_id(self):
        made = self.ok("create_smart_collection", name="Super",
                       rules=[{"field": "console", "op": "any_of", "value": ["snes"]}])
        self.assertEqual(made["games"], 2)
        self.assertEqual(self.win.collection_manager.rules(made["id"])["rules"], self.SNES)

    def test_names_and_kinds_that_are_refused(self):
        hand_made = self.ok("create_collection", name="Mine")["id"]
        self.assertIn("Could not create", self.refused("create_smart_collection", name="mine", rules=self.SNES))
        self.assertIn("not a smart collection", self.refused(
            "set_smart_collection_rules", collection=hand_made, rules=self.SNES))
        self.assertIn("No collection", self.refused(
            "set_smart_collection_rules", collection="gone", rules=self.SNES))


class MetadataTests(_AgentCase):
    def test_setting_fields(self):
        self.assertEqual(
            self.ok("set_metadata", games=[self.CT], fields={"genre": "RPG", "developer": "Square"}),
            {"updated": 1},
        )
        self.ok("set_metadata", games=[self.CT], fields={"developer": "Squaresoft"})
        self.assertEqual(
            self.ok("get_game", game=self.CT)["metadata"], {"genre": "RPG", "developer": "Squaresoft"}
        )
        self.assertIn("not a known argument", self.refused("set_metadata", games=[self.CT], fields={"x": "y"}))

    def test_the_play_status(self):
        # Issue 1171: set like any field, and the user's from then on.
        self.ok("set_metadata", games=[self.CT], fields={"status": "playing"})
        self.assertEqual(self.ok("get_game", game=self.CT)["metadata"], {"status": "playing"})
        self.assertEqual(self.win.metadata.store.status_record(self.rom(self.CT)["path"])["by"], "user")
        self.assertIn("must be one of", self.refused("set_metadata", games=[self.CT], fields={"status": "won"}))

    def test_a_display_title_and_a_rating(self):
        # Issue 1082: the title is the name shown, apart from the file's.
        self.assertEqual(self.ok("get_game", game=self.CT)["title"], "Chrono Trigger")
        refresh = self.patch(self.win.metadata, "refresh_rom")
        details = self.patch(self.win, "refresh_game_details")
        self.ok("set_metadata", games=[self.CT], fields={"title": "Chrono", "rating": "5"})
        refresh.assert_called_once_with(self.rom(self.CT), retitled=True)
        details.assert_called_once_with(self.rom(self.CT)["path"])
        game = self.ok("get_game", game=self.CT)
        self.assertEqual(game["title"], "Chrono")
        self.assertEqual(game["metadata"]["rating"], "5")
        self.ok("set_metadata", games=[self.CT], fields={"genre": "RPG"})
        self.assertEqual(refresh.call_args.kwargs, {"retitled": False})

    def test_lookup_needs_an_account(self):
        with mock.patch("openemux.core.metadata_lookup.unavailable_reason", return_value="no-account"):
            self.assertIn("ScreenScraper account", self.refused("lookup_metadata", games=[self.CT]))

    def test_lookup(self):
        from openemux.core import metadata_lookup

        self.patch(metadata_lookup, "unavailable_reason", return_value=None)
        start = self.patch(self.win.metadata, "start_lookup", return_value=True)
        self.assertEqual(self.ok("lookup_metadata", games=[self.CT])["games"], 1)
        self.assertEqual(self.ok("lookup_metadata", scope="SFC")["games"], 2)
        self.assertEqual(start.call_count, 2)
        self.assertIn("No games", self.refused("lookup_metadata", scope="favorites"))
        start.return_value = False
        self.assertIn("already running", self.refused("lookup_metadata"))


class PlayTests(_AgentCase):
    def setUp(self):
        super().setUp()
        self.running = self.patch(self.win.runtime_manager, "is_running", return_value=False)
        self.launch = self.patch(self.win.game, "launch")
        self.stop = self.patch(self.win.game, "stop")
        self.at_state = self.patch(self.win, "launch_rom_at_state")
        self.states = self.patch(actions_module.save_states, "list_states", return_value=[
            SimpleNamespace(slot=1, mtime=100.0, path=Path("/s/1"))
        ])

    def test_launching(self):
        self.assertEqual(self.ok("launch_game", game=self.CT), {"launching": self.CT})
        self.launch.assert_called_once_with(self.rom(self.CT), resume=True)
        self.ok("launch_game", game=self.CT, fresh=True)
        self.assertFalse(self.launch.call_args.kwargs["resume"])
        self.ok("launch_game", game=self.CT, state_slot=1)
        self.at_state.assert_called_once()
        self.assertIn("no save state in slot 4", self.refused("launch_game", game=self.CT, state_slot=4))
        self.running.return_value = True
        self.assertIn("already running", self.refused("launch_game", game=self.CT))

    def test_stopping(self):
        self.assertEqual(self.ok("stop_game"), {"stopped": False})
        self.running.return_value = True
        self.assertEqual(self.ok("stop_game"), {"stopped": True})
        self.stop.assert_called_once()

    def test_save_states(self):
        self.assertEqual(self.ok("list_save_states", game=self.CT), {"states": [{"slot": 1, "saved": 100.0}]})
        delete = self.patch(actions_module.save_states, "delete_state", return_value=True)
        grid = mock.Mock()
        self.patch(self.win.pages, "grids", return_value=[grid])
        self.assertIn("confirm", self.refused("delete_save_state", game=self.CT, state_slot=1))
        self.assertEqual(self.ok("delete_save_state", game=self.CT, state_slot=1, confirm=True), {"deleted": 1})
        grid.refresh_rom_play_state.assert_called_once()
        self.assertIn("no save state", self.refused("delete_save_state", game=self.CT, state_slot=2, confirm=True))
        delete.return_value = False
        self.assertIn("could not delete", self.refused("delete_save_state", game=self.CT, state_slot=1, confirm=True))


class StartingPointToolTests(_AgentCase):
    """Issue 1215: an agent lists, makes, renames, deletes and plays starting points."""

    def setUp(self):
        super().setUp()
        self.patch(self.win.runtime_manager, "is_running", return_value=False)
        self.hardcore = self.patch(self.win.game, "hardcore_in_effect", return_value=False)
        self.launch_point = self.patch(self.win.game, "launch_starting_point")
        self.at_state = self.patch(self.win, "launch_rom_at_state")
        self.launcher = self.win.runtime_manager.retroarch_launcher
        self.patch(self.launcher, "resolve_core_path", return_value="/cores/snes9x_libretro.so")
        source = self.tmp / "slot1.state"
        source.write_bytes(b"state")
        self.patch(actions_module.save_states, "list_states", return_value=[
            SimpleNamespace(slot=1, mtime=100.0, path=source, thumbnail=None)
        ])

    def _make(self, name="Final level"):
        return self.ok("create_starting_point", game=self.CT, state_slot=1, name=name)["starting_point"]

    def test_make_list_rename_delete(self):
        made = self._make()
        self.assertEqual(made["name"], "Final level")
        self.assertEqual(made["core"], "snes9x_libretro.so")
        listed = self.ok("list_starting_points", game=self.CT)["starting_points"]
        self.assertEqual([p["id"] for p in listed], [made["id"]])
        renamed = self.ok("rename_starting_point", game=self.CT, starting_point=made["id"], name="Boss rush")
        self.assertEqual(renamed["starting_point"]["name"], "Boss rush")
        self.assertIn("needs a name", self.refused(
            "rename_starting_point", game=self.CT, starting_point=made["id"], name="  "))
        self.assertIn("confirm", self.refused("delete_starting_point", game=self.CT, starting_point=made["id"]))
        with mock.patch("openemux.ui.starting_points.file_trash.move_to_trash", return_value=False):
            self.assertIn("could not delete", self.refused(
                "delete_starting_point", game=self.CT, starting_point=made["id"], confirm=True))
        with mock.patch("openemux.ui.starting_points.file_trash.move_to_trash", side_effect=lambda path: shutil.rmtree(path) or True):
            self.assertEqual(
                self.ok("delete_starting_point", game=self.CT, starting_point=made["id"], confirm=True),
                {"deleted": made["id"]},
            )
        self.assertEqual(self.ok("list_starting_points", game=self.CT), {"starting_points": []})
        self.assertIn("list_starting_points has the ids", self.refused(
            "rename_starting_point", game=self.CT, starting_point="nope", name="x"))

    def test_making_one_from_an_empty_slot_or_failing(self):
        self.assertIn("no save state in slot 2", self.refused(
            "create_starting_point", game=self.CT, state_slot=2, name="x"))
        self.patch(self.win.starting_point_actions, "create", return_value=None)
        self.assertIn("could not make", self.refused("create_starting_point", game=self.CT, state_slot=1, name="x"))

    def test_launching_one_uses_the_core_that_made_it_when_installed(self):
        made = self._make()
        resolve = self.patch(self.launcher, "resolve_core_file", return_value="/cores/snes9x_libretro.so")
        self.assertEqual(self.ok("launch_game", game=self.CT, starting_point=made["id"]), {"launching": self.CT})
        rom = self.rom(self.CT)
        point = self.launch_point.call_args.args[1]
        self.assertEqual(point.id, made["id"])
        self.assertEqual(self.launch_point.call_args.kwargs, {"core_filename": "snes9x_libretro.so", "hardcore_off": False})
        resolve.return_value = None
        self.ok("launch_game", game=self.CT, starting_point=made["id"])
        self.assertIsNone(self.launch_point.call_args.kwargs["core_filename"])
        self.assertEqual(self.launch_point.call_args.args[0]["path"], rom["path"])

    def test_hardcore_refuses_unless_told_to_play_softcore(self):
        made = self._make()
        self.hardcore.return_value = True
        self.assertIn("without_hardcore", self.refused("launch_game", game=self.CT, starting_point=made["id"]))
        self.assertIn("without_hardcore", self.refused("launch_game", game=self.CT, state_slot=1))
        self.ok("launch_game", game=self.CT, starting_point=made["id"], without_hardcore=True)
        self.assertTrue(self.launch_point.call_args.kwargs["hardcore_off"])
        self.ok("launch_game", game=self.CT, state_slot=1, without_hardcore=True)
        self.at_state.assert_called_once_with(self.rom(self.CT), 1, hardcore_off=True)


class SaveHistoryToolTests(_AgentCase):
    """Issue 1168: an agent lists a game's save versions and restores one."""

    def setUp(self):
        super().setUp()
        from openemux.core.save_history import game_save_set

        self.game = self.rom(self.CT)
        self.save = Path(self.game["path"]).with_suffix(".srm")
        self.set = game_save_set(self.game["path"], "SFC")

    def test_listing_and_restoring_a_version(self):
        self.assertEqual(self.ok("list_save_history", game=self.CT), {"enabled": True, "versions": []})
        self.save.write_bytes(b"good")
        good = self.win.save_history.snapshot(self.set, "after_session", session_seconds=30)
        listed = self.ok("list_save_history", game=self.CT)["versions"]
        self.assertEqual(listed, [{
            "version": good.id, "saved": good.created, "reason": "after_session", "label": "",
            "session_seconds": 30.0, "size": 4, "shared": False,
        }])
        self.save.write_bytes(b"ruined")
        self.assertIn("confirm", self.refused("restore_save_version", game=self.CT, version=good.id))
        result = self.ok("restore_save_version", game=self.CT, version=good.id, confirm=True)
        self.assertEqual(self.save.read_bytes(), b"good")
        self.assertEqual(result["restored"], good.id)
        self.assertIsNotNone(result["backup"])

    def test_a_restore_over_the_same_save_has_no_backup(self):
        self.save.write_bytes(b"same")
        copy = self.win.save_history.snapshot(self.set, "after_session")
        result = self.ok("restore_save_version", game=self.CT, version=copy.id, confirm=True)
        self.assertIsNone(result["backup"])

    def test_refusals(self):
        self.assertIn("no saved version", self.refused("restore_save_version", game=self.CT, version="x", confirm=True))
        self.save.write_bytes(b"good")
        copy = self.win.save_history.snapshot(self.set, "after_session")
        with mock.patch.object(self.win.save_history, "restore", side_effect=OSError("disk full")):
            self.assertIn("disk full", self.refused("restore_save_version", game=self.CT, version=copy.id, confirm=True))
        self.patch(self.win.runtime_manager, "is_running", return_value=True)
        self.assertIn("stop_game", self.refused("restore_save_version", game=self.CT, version=copy.id, confirm=True))


class ViewTests(_AgentCase):
    def test_showing_a_page_with_a_search(self):
        self.assertEqual(self.ok("show_scope", scope="FC", search="met"), {"showing": "FC"})
        self.pump()
        self.assertEqual(self.win.current_console, "FC")
        self.assertEqual(self.win.search_entry.get_text(), "met")
        self.ok("show_scope", scope="all")
        self.patch(self.win.sidebar, "select", return_value=False)
        self.assertIn("nothing to show", self.refused("show_scope", scope="favorites"))

    def test_showing_a_games_details_on_a_tab(self):
        result = self.ok("show_game_details", game=self.CT, tab="artwork")
        self.addCleanup(self.win.game_details.force_close)
        self.assertEqual(result, {"showing": self.CT, "tab": "artwork"})
        self.assertEqual(self.win.game_details.visible_tab(), "artwork")
        self.win._big_picture = True
        self.addCleanup(setattr, self.win, "_big_picture", False)
        self.assertIn("Big Picture", self.refused("show_game_details", game=self.CT))

    def test_layout_of_the_page_on_screen(self):
        result = self.ok("set_layout", view_mode="list", sort="name_desc", zoom=1.5)
        self.assertEqual((result["view_mode"], result["sort"], result["zoom"]), ("list", "name_desc", 1.5))
        current = self.actions.scope_word(self.win._current_scope())
        self.ok("set_layout", scope=current, follow_global=True)
        self.assertFalse(self.config.has_scope_override(self.win._current_scope()))
        self.assertIn("without", self.refused("set_layout", scope=current, follow_global=True, view_mode="list"))
        self.assertIn("needs a scope", self.refused("set_layout", follow_global=True))
        for order in ("most_played", "highest_rated"):
            self.assertEqual(self.ok("set_layout", sort=order)["sort"], order)
        self.ok("set_layout", sort="meta_genre_asc")
        self.assertIn("Unknown sort", self.refused("set_layout", sort="sideways"))

    def test_layout_of_another_page(self):
        other = "FC" if self.win._current_scope() != "FC" else "SFC"
        result = self.ok("set_layout", scope=other, view_mode="cartridge")
        self.assertEqual((result["scope"], result["view_mode"]), (other, "cartridge"))
        self.assertEqual(self.config.get_display_settings(other)["view_mode"], "cartridge")
        # A page that already has its own layout keeps it when one value changes.
        self.ok("set_layout", scope=other, sort="name_desc")
        settings = self.config.get_display_settings(other)
        self.assertEqual((settings["view_mode"], settings["sort_order"]), ("cartridge", "name_desc"))

    def test_table_columns_and_console_order(self):
        self.assertEqual(
            self.ok("set_table_columns", columns=["genre", "developer"]),
            {"columns": ["genre", "developer"], "art": "cover", "widths": {}},
        )
        self.assertEqual(self.config.get_table_columns(), ["genre", "developer"])
        # The art column alone (issue 1039): the columns stay as they were.
        self.assertEqual(
            self.ok("set_table_columns", art="cartridge"),
            {"columns": ["genre", "developer"], "art": "cartridge", "widths": {}},
        )
        self.assertEqual(self.config.get_table_art(), "cartridge")
        self.assertEqual(self.ok("get_settings")["table_art"], "cartridge")
        # Widths (issue 1039): set, then one put back to its default.
        result = self.ok("set_table_columns", widths={"title": 320, "developer": 150})
        self.assertEqual(result["widths"], {"title": 320, "developer": 150})
        self.assertEqual(self.win.metadata.widths.get("title"), 320)
        result = self.ok("set_table_columns", widths={"title": None})
        self.assertEqual(result["widths"], {"developer": 150})
        self.assertIsNone(self.win.metadata.widths.get("title"))
        self.assertEqual(self.ok("get_settings")["table_column_widths"], {"developer": 150})
        self.ok("set_console_order", consoles=["FC", "SFC"])
        self.assertEqual(self.win.visible_consoles[:2], ["FC", "SFC"])
        self.ok("set_console_order", consoles=[])
        self.assertFalse(self.config.get_console_order())

    def test_big_picture(self):
        toggle = self.patch(self.win, "toggle_big_picture")
        self.assertEqual(self.ok("set_big_picture", open=False), {"big_picture": False})
        toggle.assert_not_called()
        self.ok("set_big_picture", open=True)
        toggle.assert_called_once()

    def test_language(self):
        change = self.patch(self.win, "_apply_language_change")
        self.ok("set_language", locale=self.win.locale)
        change.assert_not_called()
        other = "de" if self.win.locale != "de" else "fr"
        self.assertEqual(self.ok("set_language", locale=other), {"locale": other})
        change.assert_called_once_with(other)


class ThemeTests(_AgentCase):
    def test_listing(self):
        kinds = {entry["id"]: entry["kind"] for entry in self.ok("list_themes")["themes"]}
        self.assertEqual(kinds["dark"], "built-in")
        self.assertEqual(kinds["dracula"], "ready-made")
        self.assertEqual(self.ok("get_theme", theme="dracula")["id"], "dracula")
        self.assertIn("not one of the user's own", self.refused("get_theme", theme="dark"))

    def test_create_use_edit_delete(self):
        made = self.ok("create_theme", name="Grape", base="dark", values={"accent": "#b388ff"})
        theme_id = made["id"]
        self.assertEqual(self.config.get_ui_settings()["theme"], theme_id)
        self.assertEqual(self.ok("get_theme", theme=theme_id)["values"], {"accent": "#b388ff"})
        self.ok("update_theme", theme=theme_id, name="Grape 2", values={"accent": None, "window_bg": "#101010"})
        got = self.ok("get_theme", theme=theme_id)
        self.assertEqual((got["name"], got["values"]), ("Grape 2", {"window_bg": "#101010"}))
        self.assertIn("confirm", self.refused("delete_theme", theme=theme_id))
        self.ok("delete_theme", theme=theme_id, confirm=True)
        self.assertEqual(self.config.get_ui_settings()["theme"], "system")

    def test_a_theme_not_in_use_is_left_alone(self):
        theme_id = self.ok("create_theme", name="Quiet", base="light", use=False)["id"]
        self.assertNotEqual(self.config.get_ui_settings()["theme"], theme_id)
        use = self.patch(self.actions, "_use_theme")
        self.ok("update_theme", theme=theme_id, values={"accent": "#000000"})
        self.ok("delete_theme", theme=theme_id, confirm=True)
        use.assert_not_called()

    def test_deleting_a_slot_theme_resets_the_slot_and_repaints_under_system(self):
        # Issue 1441: the slot used to keep the dead id and its colours.
        theme_id = self.ok("create_theme", name="Slot", base="dark", use=False)["id"]
        self.config.set_theme("system")
        self.config.set_theme_slot("dark", theme_id)
        use = self.patch(self.actions, "_use_theme")
        self.ok("delete_theme", theme=theme_id, confirm=True)
        self.assertEqual(self.config.get_ui_settings()["theme_dark"], "dark")
        use.assert_called_once_with("system")

    def test_deleting_a_slot_theme_under_a_pinned_theme_only_resets_the_slot(self):
        theme_id = self.ok("create_theme", name="Slot", base="light", use=False)["id"]
        self.config.set_theme("dark")
        self.config.set_theme_slot("light", theme_id)
        use = self.patch(self.actions, "_use_theme")
        self.ok("delete_theme", theme=theme_id, confirm=True)
        self.assertEqual(self.config.get_ui_settings()["theme_light"], "light")
        use.assert_not_called()

    def test_editing_a_slot_theme_under_system_repaints_it(self):
        theme_id = self.ok("create_theme", name="Slot", base="dark", use=False)["id"]
        self.config.set_theme("system")
        self.config.set_theme_slot("dark", theme_id)
        use = self.patch(self.actions, "_use_theme")
        self.ok("update_theme", theme=theme_id, values={"accent": "#000000"})
        use.assert_called_once_with("system")

    def test_bad_values(self):
        self.assertIn("needs a name", self.refused("create_theme", name="   ", base="dark"))
        self.assertIn("not a theme setting", self.refused("create_theme", name="X", base="dark", values={"bogus": "#000000"}))
        self.assertIn("not a valid value", self.refused("create_theme", name="X", base="dark", values={"accent": "purple"}))
        theme_id = self.ok("create_theme", name="Y", base="dark", use=False)["id"]
        self.assertIn("needs a name", self.refused("update_theme", theme=theme_id, name="  "))
        self.assertIn("No theme", self.refused("set_theme", theme="nope"))

    def test_storage_failures(self):
        theme_id = self.ok("create_theme", name="Z", base="dark", use=False)["id"]
        with mock.patch.object(self.actions.themes, "create", side_effect=OSError("disk full")):
            self.assertIn("disk full", self.refused("create_theme", name="W", base="dark"))
        with mock.patch.object(self.actions.themes, "save", side_effect=OSError("ro")):
            self.assertIn("Could not save", self.refused("update_theme", theme=theme_id, values={}))
        with mock.patch.object(self.actions.themes, "delete", side_effect=OSError("ro")):
            self.assertIn("Could not delete", self.refused("delete_theme", theme=theme_id, confirm=True))

    def test_set_and_preview(self):
        self.assertEqual(self.ok("set_theme", theme="dark"), {"theme": "dark"})
        self.assertEqual(self.ok("set_theme", theme="dracula"), {"theme": "dracula"})
        self.assertEqual(self.ok("preview_theme", base="light", values={"accent": "#ff0000"}), {"previewing": True})
        self.assertEqual(self.ok("end_theme_preview"), {"theme": "dracula"})

    def test_export_and_import(self):
        theme_id = self.ok("create_theme", name="Share", base="dark", use=False)["id"]
        path = Path(self.ok("export_theme", theme=theme_id, path=str(self.tmp / "share"))["path"])
        self.assertEqual(path.suffix, theme_archive.EXTENSION)
        self.assertTrue(path.exists())
        same = self.ok("export_theme", theme=theme_id, path=str(path))["path"]
        self.assertEqual(same, str(path))
        imported = self.ok("import_theme", path=str(path))
        self.assertNotEqual(imported["id"], theme_id)
        self.assertEqual(self.config.get_ui_settings()["theme"], imported["id"])
        junk = self.tmp / "junk.openemux-theme"
        junk.write_text("not a zip")
        self.assertIn("Not a theme", self.refused("import_theme", path=str(junk)))
        with mock.patch.object(theme_archive, "export_theme", side_effect=OSError("ro")):
            self.assertIn("Could not export", self.refused("export_theme", theme=theme_id, path=str(path)))

    def test_cartridge_colors(self):
        self.assertEqual(self.ok("set_cartridge_color", games=[self.CT], color=" Red ")["color"], "red")
        self.assertEqual(self.config.get_rom_cartridge_color_override(str(self.rom(self.CT)["path"])), "red")
        self.assertEqual(self.ok("set_cartridge_color", games=[self.CT], color="ABC")["color"], "#aabbcc")
        # A see-through shell (issue 1236).
        self.assertEqual(self.ok("set_cartridge_color", games=[self.CT], color="#AABBCC80")["color"], "#aabbcc80")
        self.assertIsNone(self.ok("set_cartridge_color", games=[self.CT], color=None)["color"])
        self.assertIn("not a cartridge color", self.refused("set_cartridge_color", games=[self.CT], color="plaid"))


class ConsoleSettingsTests(_AgentCase):
    def setUp(self):
        super().setUp()
        self.core_path = self.patch(
            self.win.runtime_manager.retroarch_launcher, "resolve_core_path", return_value="/c/snes9x_libretro.so"
        )
        self.option = mock.Mock(key="region", values=["auto", "ntsc"], default="auto")
        self.option.is_valid.side_effect = lambda value: value in ("auto", "ntsc")
        self.patch(actions_module, "options_for_core", side_effect=lambda core, console: [self.option] if core else [])
        self.patch(self.win.core_catalog, "cores_for_console",
                   return_value=[SimpleNamespace(filename="snes9x_libretro.so", display_name="Snes9x")])

    def test_reading(self):
        settings = self.ok("get_console_settings", console="SFC")
        self.assertEqual(settings["core_in_use"], "snes9x_libretro.so")
        self.assertEqual(settings["cores"], [{"id": "snes9x_libretro.so", "name": "Snes9x"}])
        self.assertEqual(settings["core_options"], [{"key": "region", "values": ["auto", "ntsc"], "value": "auto"}])
        self.core_path.return_value = None
        self.assertEqual(self.ok("get_console_settings", console="SFC")["core_options"], [])

    def test_cores(self):
        per_console = self.patch(self.win, "set_console_core")
        per_game = self.patch(self.win, "set_rom_core")
        self.ok("set_core", console="SFC", core="snes9x_libretro.so")
        per_console.assert_called_once_with("SFC", "snes9x_libretro.so")
        self.ok("set_core", game=self.CT, core=None)
        per_game.assert_called_once_with(self.rom(self.CT), None)
        self.assertIn("not a core", self.refused("set_core", console="SFC", core="x.so"))
        self.assertIn("either console or game", self.refused("set_core", core=None))
        self.assertIn("either console or game", self.refused("set_core", console="SFC", game=self.CT, core=None))

    def test_shaders(self):
        shader = self.win.shader_catalog.get_options(True)[0][0]
        per_game = self.patch(self.win, "set_rom_shader")
        self.ok("set_shader", game=self.CT, shader=None)
        per_game.assert_called_once_with(self.rom(self.CT), None)
        self.ok("set_shader", console="SFC", shader=shader)
        self.assertEqual(self.config.get_shader_for_console("SFC"), shader)
        self.assertIn("Unknown shader", self.refused("set_shader", console="SFC", shader="glow"))
        self.assertIn("always has a shader", self.refused("set_shader", console="SFC", shader=None))

    def test_bezels(self):
        self.assertEqual(self.ok("set_bezel", console="SFC", mode="simple"), {"bezel": "simple"})
        self.assertIn("needs image", self.refused("set_bezel", console="SFC", mode="custom"))
        bad = self.tmp / "bad.png"
        bad.write_text("not a png")
        self.assertIn("cannot be a bezel", self.refused("set_bezel", console="SFC", mode="custom", image=str(bad)))

    def test_a_custom_bezel(self):
        self.patch(self.config, "set_custom_bezel", return_value=None)
        self.ok("set_bezel", console="SFC", mode="custom", image=str(self.tmp / "frame.png"))

    def test_core_options(self):
        store = self.patch(self.config.core_options, "set_for_console")
        self.assertEqual(self.ok("set_core_option", console="SFC", key="region", value="ntsc"),
                         {"key": "region", "value": "ntsc"})
        store.assert_called_once_with("SFC", "snes9x_libretro.so", "region", "ntsc")
        self.assertIn("takes one of", self.refused("set_core_option", console="SFC", key="region", value="pal"))
        self.assertIn("no option", self.refused("set_core_option", console="SFC", key="turbo", value="on"))
        self.core_path.return_value = None
        self.assertIn("no option", self.refused("set_core_option", console="SFC", key="region", value="ntsc"))

    def test_the_options_asked_for_are_the_consoles_own(self):
        # Issue #1134: one core can serve two consoles with different options.
        self.ok("get_console_settings", console="GB")
        actions_module.options_for_core.assert_called_with("snes9x_libretro.so", "GB")
        self.ok("set_core_option", console="GBC", key="region", value="ntsc")
        actions_module.options_for_core.assert_called_with("snes9x_libretro.so", "GBC")

    def test_downloading_cores(self):
        sweep = self.patch(self.win, "_start_deferred_asset_download")
        repair = self.patch(self.win, "_start_core_repair")
        self.ok("download_cores", all=True)
        sweep.assert_called_once()
        self.assertTrue(self.config.get_retroarch_updater_settings()["download_all_cores"])
        self.ok("download_cores")
        repair.assert_called_once_with(manual=True)


class ArtworkTests(_AgentCase):
    def setUp(self):
        super().setUp()
        self.sync = self.patch(self.win, "_start_artwork_sync")
        self.cover_sync = self.patch(self.win, "_start_cover_sync")
        self.patch(actions_module.cartridge_render, "consoles_with_frames", return_value=["SFC"])

    def test_syncing_games(self):
        self.assertEqual(self.ok("sync_artwork", games=[self.CT, self.MET]), {"started": True, "games": 2})
        passes = self.sync.call_args.args[0]
        self.assertEqual(len(passes), 2)
        self.ok("sync_artwork", games=[self.CT], kind="label")
        self.assertEqual(self.sync.call_args.args[0][0][0], actions_module.PASS_TYPES["label"])
        self.assertIn("has cartridge labels", self.refused("sync_artwork", games=[self.MET], kind="label"))

    def test_syncing_a_scope(self):
        self.ok("sync_artwork", scope="SFC")
        self.assertEqual(set(self.cover_sync.call_args.kwargs["library"]), {"SFC"})
        self.ok("sync_artwork", scope="SFC", kind="label")
        self.assertEqual({entry[0] for entry in self.sync.call_args.args[0]}, {actions_module.PASS_TYPES["label"]})
        self.assertFalse(self.sync.call_args.kwargs["replace_existing"])
        self.assertIn("No games", self.refused("sync_artwork", scope="favorites"))
        self.win._cover_sync_running = True
        self.addCleanup(setattr, self.win, "_cover_sync_running", False)
        self.assertIn("already running", self.refused("sync_artwork"))

    def test_from_a_file(self):
        refresh = self.patch(self.win, "refresh_rom_artwork")
        image = self.tmp / "cover.png"
        image.write_bytes(b"\x89PNG\r\n\x1a\n")
        self.assertEqual(self.ok("set_artwork_from_file", game=self.CT, path=str(image)), {"saved": True})
        refresh.assert_called_once()
        self.assertTrue(self.win._has_local_cover(self.rom(self.CT)))
        self.ok("set_artwork_from_file", game=self.CT, path=str(image), kind="label")
        self.assertIn("Not a file", self.refused("set_artwork_from_file", game=self.CT, path=str(self.tmp)))
        gif = self.tmp / "x.gif"
        gif.write_bytes(b"GIF89a")
        self.assertIn("PNG, JPEG or WebP", self.refused("set_artwork_from_file", game=self.CT, path=str(gif)))

    def test_removing(self):
        refresh = self.patch(self.win, "refresh_rom_artwork")
        remove = self.patch(self.win, "_remove_cover_for_rom")
        self.assertIn("confirm", self.refused("remove_artwork", games=[self.CT]))
        self.patch(self.win, "_has_local_cover", side_effect=lambda rom, kind: rom["name"].startswith("Chrono"))
        self.assertEqual(self.ok("remove_artwork", games=[self.CT, self.MET], kind="label", confirm=True), {"removed": 1})
        self.assertIn("has that artwork", self.refused("remove_artwork", games=[self.MET], confirm=True))
        remove.call_args.kwargs["on_done"]()
        refresh.assert_called_once()

    def test_providers(self):
        providers = self.ok("set_artwork_providers", providers=["libretro"])["providers"]
        self.assertEqual(providers[0], {"id": "libretro", "enabled": True})
        self.assertTrue(all(not entry["enabled"] for entry in providers[1:]))


class BiosAndInputTests(_AgentCase):
    def test_bios(self):
        self.assertIn("SFC", self.ok("get_bios_status", console="SFC"))
        self.assertIsInstance(self.ok("get_bios_status"), dict)

    def test_keyboard_bindings(self):
        profile = self.ok("get_input_profile", console="SFC")
        self.assertIn("a", profile["actions"])
        self.assertEqual(self.ok("set_keyboard_bindings", console="SFC", bindings={"a": " X "}), {"bindings": {"a": "x"}})
        stored = self.config.get_input_profile("SFC")["devices"]["keyboard"]["bindings"]
        self.assertEqual(stored["a"], "x")
        self.assertIn("no action", self.refused("set_keyboard_bindings", console="SFC", bindings={"jump": "x"}))
        self.assertIn("not a key name", self.refused("set_keyboard_bindings", console="SFC", bindings={"b": "z\naudio_dsp_plugin = x"}))
        stored = self.config.get_input_profile("SFC")["devices"]["keyboard"]["bindings"]
        self.assertFalse(any("\n" in str(value) for value in stored.values()))

    def test_a_running_game_gets_the_new_controls(self):
        self.patch(self.win.runtime_manager, "is_running", return_value=True)
        self.win.runtime_manager.active_rom = self.rom(self.CT)
        self.addCleanup(setattr, self.win.runtime_manager, "active_rom", None)
        relaunch = self.patch(self.win, "apply_input_changes_to_running_game")
        self.ok("set_keyboard_bindings", console="SFC", bindings={"b": "z"})
        self.ok("reset_input_profile", console="SFC")
        self.assertEqual(relaunch.call_count, 2)
        self.ok("reset_input_profile", console="FC")
        self.assertEqual(relaunch.call_count, 2)


class SettingsTests(_AgentCase):
    def test_reading_never_shows_a_credential(self):
        settings = self.ok("get_settings")
        self.assertIn("auto_resume", settings)
        self.assertNotIn("password", str(settings).lower())

    def test_every_setting(self):
        for name in ("_start_deferred_asset_download", "apply_controller_preferences",
                     "_apply_tips_visibility", "_apply_gamepad_navigation", "_reload_current_page"):
            self.patch(self.win, name)
        self.win.big_picture_shell = mock.Mock()
        values = {
            "start_games_fullscreen": True, "click_opens_details": False,
            "translucent_game_bar": False, "auto_resume": False,
            "show_tips": False, "show_welcome_on_startup": False, "check_updates_on_startup": False,
            "download_all_cores": True, "show_all_shaders": True, "gamepad_navigation": False,
            "controller_glyphs": "nintendo", "swap_confirm_cancel": True, "big_picture_start": True,
            "big_picture_text_size": 120, "import_mode": "link", "video_driver": "vulkan", "audio_driver": "pulse",
        }
        settings = self.ok("set_settings", **values)
        for key, value in values.items():
            self.assertEqual(settings[key], value, key)
        self.win.big_picture_shell.apply_scale.assert_called_once()
        self.win.big_picture_shell = None
        self.ok("set_settings", download_all_cores=False, big_picture_text_size=100)
        self.assertIn("not a driver", self.refused("set_settings", video_driver="gl core"))


class ResourceTests(_AgentCase):
    def resource(self, uri):
        return self.win.agents.dispatch({"resource": uri})

    def test_each_resource(self):
        library = self.resource("openemux://library")["result"]["consoles"]
        self.assertEqual(len(library["SFC"]), 2)
        self.assertIn("auto_resume", self.resource("openemux://settings")["result"])
        theme_id = self.ok("create_theme", name="Res", base="dark", values={"accent": "#123456"}, use=False)["id"]
        themes = {e["id"]: e for e in self.resource("openemux://themes")["result"]["themes"]}
        self.assertEqual(themes[theme_id]["values"], {"accent": "#123456"})
        self.assertNotIn("values", themes["dark"])
        self.assertFalse(self.resource("openemux://nope")["ok"])


@needs_display
class ShowingAllTests(WindowCase):
    def test_get_status_on_the_all_page(self):
        self.config.set_ai_agents_enabled(True)
        self.win.current_console = None
        self.assertEqual(self.win.agents.actions.tool_get_status({})["showing"], "all")
        self.assertEqual(self.win.agents.actions.scope_id(None), ALL_CONSOLES_ID)


if __name__ == "__main__":
    unittest.main()
