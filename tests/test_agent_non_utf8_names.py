"""An AI agent and a game whose file name is not valid UTF-8 (issue 1489).

The whole chain is real: a line on ``openemux-mcp``'s stdin, the socket, the
app's bridge on the GTK main loop and the window. Only what would leave the
process (a game, a download, a lookup, the trash) is stubbed.
"""

import io
import json
import os
import shutil
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.platform_marks import raw_byte_names
from tests.window_harness import WindowCase

from openemux.core.mcp.bridge import BridgeClient, BridgeServer
from openemux.core.mcp.catalog import TOOLS
from openemux.core.mcp.server import AppBackend, McpServer, serve

if HAVE_DISPLAY:
    from openemux.core import metadata_lookup
    from openemux.ui import starting_points


@needs_display
@raw_byte_names("a game an agent names")
class _WireCase(WindowCase):
    library = {"SFC": ["Zed Quest.sfc"], "FC": ["Pokémon 赤.nes"]}

    RAW = b"Caf\xe9 Run.sfc"
    #: The id as the agent reads it: a backslash, "udce9", no surrogate.
    ID = "SFC/Caf\\udce9 Run.sfc"
    NAME = "Caf\\udce9 Run"

    def setUp(self):
        super().setUp()
        self.path = self.add_raw(self.RAW)
        self.config.set_ai_agents_enabled(True)
        folder = Path(self.config.config_file).parent
        environ = {"XDG_RUNTIME_DIR": str(self.tmp)}
        agents = self.win.agents
        agents._server_factory = lambda handler: BridgeServer(handler, folder, environ)
        self.assertTrue(agents.sync())
        self.addCleanup(agents.stop)
        backend = AppBackend(folder, client=BridgeClient(folder, environ), start_app=mock.Mock())
        self.addCleanup(backend.close)
        self.mcp = McpServer(backend)

    def add_raw(self, name, console="SFC"):
        """A game whose file is called these very bytes, scanned into the library."""
        raw = os.fsencode(self.home.console_dir(console)) + b"/" + name
        with open(raw, "wb") as handle:
            handle.write(b"rom")
        self.win.playlist_manager.scan_and_rebuild_all_playlists()
        self.win.refresh_library()
        self.pump()
        return os.fsdecode(raw)

    def patch(self, target, attribute, **kwargs):
        patcher = mock.patch.object(target, attribute, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def wire(self, method, params):
        """The bytes openemux-mcp answers on stdout, the app running its main loop."""
        line = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
        out = io.BytesIO()
        agent = threading.Thread(target=serve, args=(self.mcp, [line], out), daemon=True)
        agent.start()
        self.assertTrue(self.pump_until(lambda: not agent.is_alive(), timeout=20))
        return out.getvalue()

    def call(self, tool, **arguments):
        """``(text, is_error, structured)`` of a tool call."""
        result = json.loads(self.wire("tools/call", {"name": tool, "arguments": arguments}))["result"]
        return result["content"][0]["text"], result["isError"], result.get("structuredContent")

    def ok(self, tool, **arguments):
        text, is_error, structured = self.call(tool, **arguments)
        self.assertFalse(is_error, text)
        # The two forms of an answer name the games alike.
        self.assertEqual(json.loads(text), structured)
        return structured

    def refused(self, tool, **arguments):
        text, is_error, _structured = self.call(tool, **arguments)
        self.assertTrue(is_error, text)
        return text


class ReadingTests(_WireCase):
    def test_the_whole_library_is_listed(self):
        games = self.ok("list_games")["games"]
        self.assertEqual({g["id"] for g in games}, {self.ID, "SFC/Zed Quest.sfc", "FC/Pokémon 赤.nes"})
        self.assertEqual({g["name"] for g in games}, {self.NAME, "Zed Quest", "Pokémon 赤"})

    def test_a_search_for_the_name_as_listed_finds_it(self):
        self.assertEqual([g["id"] for g in self.ok("list_games", query=self.NAME)["games"]], [self.ID])

    def test_its_details(self):
        self.ok("set_favorite", games=[self.ID], favorite=True)
        details = self.ok("get_game", game=self.ID)
        self.assertEqual((details["id"], details["name"], details["title"]), (self.ID, self.NAME, self.NAME))
        self.assertTrue(details["favorite"])

    def test_every_resource(self):
        for uri in ("openemux://library", "openemux://settings", "openemux://themes", "openemux://theme-format"):
            with self.subTest(uri):
                answer = json.loads(self.wire("resources/read", {"uri": uri}))
                text = answer["result"]["contents"][0]["text"]
                if uri == "openemux://library":
                    listed = json.loads(text)["consoles"]["SFC"]
                    self.assertIn(self.ID, [game["id"] for game in listed])

    def test_answers_without_such_a_name_are_the_bytes_they_were(self):
        answer = self.wire("tools/call", {"name": "list_games", "arguments": {"scope": "FC"}})
        self.assertIn("Pokémon 赤".encode("utf-8"), answer)
        self.assertEqual(answer, json.dumps(json.loads(answer), ensure_ascii=False).encode("utf-8") + b"\n")
        self.assertNotIn(b"\\u", answer)


class SendingTheIdBackTests(_WireCase):
    def test_every_tool_that_takes_a_game_finds_it(self):
        self.patch(metadata_lookup, "unavailable_reason", return_value=None)
        lookup = self.patch(self.win.metadata, "start_lookup", return_value=True)
        launch = self.patch(self.win.game, "launch")
        sync = self.patch(self.win, "_start_artwork_sync")
        self.patch(self.win.runtime_manager, "is_running", return_value=False)
        self.patch(self.win, "open_game_details", return_value=mock.Mock(visible_tab=lambda: "summary"))
        states = Path(self.config.get_console_states_dir("SFC"))
        states.mkdir(parents=True, exist_ok=True)
        stem = Path(self.path).stem
        (states / f"{stem}.state1").write_bytes(b"state")
        cover = self.tmp / "cover.png"
        cover.write_bytes(b"\x89PNG\r\n\x1a\n")
        self.patch(starting_points.file_trash, "move_to_trash",
                   side_effect=lambda path: shutil.rmtree(path) or True)
        core = SimpleNamespace(filename="snes9x_libretro.so")
        self.patch(self.win.core_catalog, "cores_for_console", return_value=[core])
        shader = self.win.shader_catalog.get_options(True)[-1][0]

        one, many = {"game": self.ID}, {"games": [self.ID]}
        done = set()

        def use(tool, **arguments):
            done.add(tool)
            return self.ok(tool, **arguments)

        self.assertEqual(use("get_game", **one)["id"], self.ID)
        self.assertEqual(use("set_favorite", **many, favorite=True), {"changed": 1})
        self.assertEqual(use("set_hidden", **many, hidden=True), {"changed": 1})
        self.assertEqual(use("set_hidden", **many, hidden=False), {"changed": 1})
        best = use("create_collection", name="Best", **many)["id"]
        self.assertEqual(self.ok("list_games", scope=f"collection:{best}")["games"][0]["id"], self.ID)
        self.assertEqual(use("remove_from_collection", collection=best, **many), {"removed": 1})
        self.assertEqual(use("add_to_collection", collection=best, **many), {"added": 1})
        self.assertEqual(use("set_metadata", **many, fields={"genre": "Racing"}), {"updated": 1})
        self.assertEqual(self.ok("get_game", **one)["metadata"]["genre"], "Racing")
        self.assertEqual(use("lookup_metadata", **many)["games"], 1)
        self.assertEqual(lookup.call_args.args[0][0]["path"], self.path)
        self.assertEqual(use("launch_game", **one), {"launching": self.ID})
        self.assertEqual(launch.call_args.args[0]["path"], self.path)
        self.assertEqual([s["slot"] for s in use("list_save_states", **one)["states"]], [1])
        point = use("create_starting_point", **one, state_slot=1, name="Boss")["starting_point"]["id"]
        self.assertEqual(use("list_starting_points", **one)["starting_points"][0]["id"], point)
        use("rename_starting_point", **one, starting_point=point, name="Final boss")
        self.assertEqual(use("delete_starting_point", **one, starting_point=point, confirm=True), {"deleted": point})
        self.assertEqual(use("delete_save_state", **one, state_slot=1, confirm=True), {"deleted": 1})
        self.assertEqual(use("list_save_history", **one)["versions"], [])
        self.assertEqual(use("show_game_details", **one)["showing"], self.ID)
        self.assertEqual(use("set_cartridge_color", **many, color="#112233")["updated"], 1)
        use("set_core", **one, core=core.filename)
        use("set_shader", **one, shader=shader)
        details = self.ok("get_game", **one)
        self.assertEqual((details["core"], details["shader"]), (core.filename, shader))
        self.assertEqual(use("sync_artwork", **many)["games"], 1)
        sync.assert_called_once()
        self.assertEqual(use("set_artwork_from_file", **one, path=str(cover)), {"saved": True})
        self.assertTrue(self.ok("get_game", **one)["has_cover"])
        with mock.patch.object(self.win, "_remove_cover_for_rom") as remove:
            self.assertEqual(use("remove_artwork", **many, confirm=True), {"removed": 1})
        self.assertEqual(remove.call_args.args[0]["path"], self.path)

        # These three have tests of their own.
        done |= {"restore_save_version", "rename_game", "delete_game"}
        takes_a_game = {t.name for t in TOOLS if {"game", "games"} & set(t.input_schema()["properties"])}
        self.assertEqual(done, takes_a_game)

    def test_renaming_it_to_a_name_that_is_text(self):
        self.assertEqual(self.ok("rename_game", game=self.ID, name="Café Run"), {"renamed": "SFC/Café Run.sfc"})
        self.assertFalse(os.path.exists(self.path))
        self.assertEqual(self.ok("get_game", game="SFC/Café Run.sfc")["name"], "Café Run")

    def test_its_save_history_is_listed_restored_and_follows_a_rename(self):
        save = Path(self.path).with_suffix(".srm")
        save.write_bytes(b"first")
        self.assertTrue(self.win.save_history.snapshot_rom(self.path, "SFC", "after_session"))
        save.write_bytes(b"second")
        version = self.ok("list_save_history", game=self.ID)["versions"][0]["version"]
        self.assertEqual(
            self.ok("restore_save_version", game=self.ID, version=version, confirm=True)["restored"], version)
        self.assertEqual(save.read_bytes(), b"first")
        renamed = self.ok("rename_game", game=self.ID, name="Café Run")["renamed"]
        kept = self.ok("list_save_history", game=renamed)["versions"]
        self.assertIn(version, [entry["version"] for entry in kept])

    def test_deleting_it(self):
        delete = self.patch(self.win, "_delete_roms", side_effect=lambda roms: [
            os.unlink(rom["path"]) for rom in roms] and self.win.playlist_manager.scan_and_rebuild_all_playlists())
        self.assertEqual(self.ok("delete_game", games=[self.ID], confirm=True),
                         {"moved_to_trash": [self.ID], "failed": []})
        delete.assert_called_once()
        self.assertFalse(os.path.exists(self.path))

    def test_the_spellings_an_agent_may_send(self):
        shown_path = self.path.replace("\udce9", "\\udce9")
        for spelling in (
            self.ID,
            self.ID.replace("\\", "\\\\"),  # copied from the JSON text, escape and all
            self.ID.replace("/", "\\"),  # Windows separators
            self.ID.replace("\\", "/"),  # ...or every backslash turned
            "SFC/Caf\udce9 Run.sfc",  # the escape read as JSON: the surrogate itself
            shown_path,
        ):
            with self.subTest(ascii(spelling)):
                self.assertEqual(self.ok("get_game", game=spelling)["id"], self.ID)

    def test_an_id_from_before_the_folder_was_renamed(self):
        folder = self.home.console_dir("SFC")
        folder.rename(folder.with_name("snes"))
        self.config.assign_console_folder("snes", "SFC")
        self.win.playlist_manager.scan_and_rebuild_all_playlists()
        self.assertEqual(self.ok("get_game", game=self.ID)["id"], self.ID.replace("SFC", "snes", 1))


    def test_a_console_folder_with_such_a_name(self):
        folder = self.home.console_dir("SFC")
        folder.rename(folder.with_name("Sup\udce9r"))
        self.config.assign_console_folder("Sup\udce9r", "SFC")
        self.win.playlist_manager.scan_and_rebuild_all_playlists()
        listed = {g["id"] for g in self.ok("list_games", scope="SFC")["games"]}
        self.assertEqual(listed, {"Sup\\udce9r/Caf\\udce9 Run.sfc", "Sup\\udce9r/Zed Quest.sfc"})
        for game in listed | {self.ID}:
            self.assertIn(self.ok("get_game", game=game)["id"], listed)


class TwoFilesWithOneIdTests(_WireCase):
    """The other file's name really has a backslash, "udce9" and so on in it."""

    def setUp(self):
        super().setUp()
        self.twin = self.add_raw(b"Caf\\udce9 Run.sfc")

    def test_both_are_listed_and_neither_is_touched(self):
        self.assertEqual([g["id"] for g in self.ok("list_games", scope="SFC")["games"]].count(self.ID), 2)
        delete = self.patch(self.win, "_delete_roms")
        for spelling in (self.ID, self.ID.replace("\\", "\\\\"), self.twin):
            with self.subTest(spelling):
                self.assertIn("fits 2 games", self.refused("delete_game", games=[spelling], confirm=True))
        delete.assert_not_called()

    def test_renaming_one_in_the_app_frees_the_other(self):
        rom = next(r for r in self.win.playlist_manager.load_playlist("SFC") if r["path"] == self.twin)
        self.win._apply_rename(rom, "Other")
        self.ok("set_favorite", games=[self.ID], favorite=True)
        self.assertTrue(self.win.playlist_manager.is_favorite(self.path))


class ErrorTests(_WireCase):
    def test_an_error_that_names_the_game_reaches_the_agent(self):
        self.assertEqual(self.refused("delete_save_state", game=self.ID, state_slot=3, confirm=True),
                         f"{self.NAME} has no save state in slot 3.")
        self.assertEqual(self.refused("restore_save_version", game=self.ID, version="v9", confirm=True),
                         f"{self.NAME} has no saved version v9.")
        self.assertIn("no starting point", self.refused(
            "rename_starting_point", game=self.ID, starting_point="nope", name="x"))

    def test_a_game_that_is_not_there(self):
        self.assertIn("No game", self.refused("get_game", game="SFC/Caf\udce8 Run.sfc"))

    def test_what_the_server_echoes_itself(self):
        answer = json.loads(self.wire("tools/call", {"name": "caf\udce9"}))
        self.assertEqual(answer["error"]["message"], "unknown tool: caf\\udce9")
