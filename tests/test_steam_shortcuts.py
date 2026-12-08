"""Steam's shortcuts, written for the games OpenEmux adds (issue 1164).

Every Steam folder here is a temporary one: the suite never reads or writes
the developer's own Steam.
"""

import json
import shutil
import struct
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

from openemux.core import steam_shortcuts as steam
from openemux.core import steam_vdf
from openemux.core.mcp import launch as mcp_launch
from openemux.core.steam_shortcuts import (
    APP_KEY,
    Launch,
    Shortcut,
    SteamError,
    SteamInstall,
    SteamLibrary,
    SteamStore,
)


def _string(key, value):
    return b"\x01" + key.encode() + b"\x00" + value.encode() + b"\x00"


def _int(key, value):
    return b"\x02" + key.encode() + b"\x00" + struct.pack("<i", value)


#: The user's own shortcut, as Steam writes it: a random id, lower-case keys.
HAND_MADE_ENTRY = (
    _int("appid", -1000)
    + _string("appname", "Hand Made")
    + _string("exe", '"/usr/bin/openemux"')
    + _string("LaunchOptions", "--big-picture")
    + _int("AllowOverlay", 0)
    + b"\x00tags\x00\x08"
)


def _file(*entries):
    body = b"".join(b"\x00" + str(i).encode() + b"\x00" + e + b"\x08" for i, e in enumerate(entries))
    return b"\x00shortcuts\x00" + body + b"\x08\x08"


class _SteamCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.install = SteamInstall(self.tmp / "Steam")
        (self.install.root / "userdata" / "42" / "config").mkdir(parents=True)
        self.library = SteamLibrary(self.install, "42")

    def image(self, name, data=b"img"):
        path = self.tmp / name
        path.write_bytes(data)
        return path

    def shortcut(self, key="/roms/SFC/Game.sfc", name="Game", art=None, keep_only=False, exe="/usr/bin/openemux"):
        return Shortcut(key, name, Launch(exe, ["--play", key]), art, keep_only)


class FindingSteamTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)

    def test_the_default_home_is_the_real_one(self):
        with mock.patch.object(steam, "get_real_home", return_value=Path("/x")):
            self.assertEqual(steam.default_home(), Path("/x"))

    def test_native_and_flatpak_steam_are_found_once_each(self):
        native = self.home / ".local" / "share" / "Steam"
        (native / "userdata").mkdir(parents=True)
        (self.home / ".steam").mkdir()
        (self.home / ".steam" / "steam").symlink_to(native)
        flatpak = self.home / ".var" / "app" / steam.FLATPAK_STEAM_ID / ".local" / "share" / "Steam"
        (flatpak / "userdata").mkdir(parents=True)
        found = steam.find_installs(self.home)
        self.assertEqual(found, [SteamInstall(self.home / ".steam" / "steam"), SteamInstall(flatpak, True)])
        self.assertIn("flatpak=True", repr(found[1]))
        self.assertNotEqual(found[0], "x")

    def test_no_steam_is_no_install(self):
        self.assertEqual(steam.find_installs(self.home), [])


class AccountTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.install = SteamInstall(self.root)

    def test_accounts_come_with_their_names_the_last_one_first(self):
        for account in ("0", "100", "200", "notes"):
            (self.root / "userdata" / account).mkdir(parents=True)
        (self.root / "config").mkdir()
        (self.root / "config" / "loginusers.vdf").write_text(
            '"users" {'
            f' "{steam.STEAMID64_BASE + 100}" {{ "AccountName" "first" "MostRecent" "0" }}'
            f' "{steam.STEAMID64_BASE + 200}" {{ "PersonaName" "Second" "MostRecent" "1" }}'
            ' "junk" { "AccountName" "x" }'
            ' "123" "flat"'
            '}'
        )
        accounts = steam.list_accounts(self.install)
        self.assertEqual([(a.id, a.name, a.most_recent) for a in accounts],
                         [("200", "Second", True), ("100", "first", False)])
        self.assertIn("Second", repr(accounts[0]))

    def test_without_loginusers_the_id_is_the_name(self):
        (self.root / "userdata" / "7").mkdir(parents=True)
        self.assertEqual(steam.list_accounts(self.install)[0].name, "7")

    def test_an_unreadable_userdata_is_no_account(self):
        self.assertEqual(steam.list_accounts(self.install), [])

    def test_a_users_entry_that_is_not_a_map_is_skipped(self):
        (self.root / "userdata" / "7").mkdir(parents=True)
        (self.root / "config").mkdir()
        (self.root / "config" / "loginusers.vdf").write_text('"users" "nothing"')
        self.assertEqual(steam.list_accounts(self.install)[0].name, "7")

    def test_the_wanted_account_wins_else_the_first(self):
        accounts = [steam.Account("1"), steam.Account("2")]
        self.assertEqual(steam.pick_account(accounts, "2").id, "2")
        self.assertEqual(steam.pick_account(accounts, "9").id, "1")
        self.assertIsNone(steam.pick_account([], "1"))


class IdTests(unittest.TestCase):
    def test_the_id_is_the_crc_with_the_top_bit(self):
        expected = zlib.crc32(b'"/a"Game') | 0x80000000
        self.assertEqual(steam.shortcut_id('"/a"', "Game"), expected)

    def test_signed_and_unsigned_go_both_ways(self):
        self.assertEqual(steam.signed(0xFFFFFFFF), -1)
        self.assertEqual(steam.signed(5), 5)
        self.assertEqual(steam.unsigned(-1), 0xFFFFFFFF)
        self.assertEqual(steam.rungameid(0x80000001), (0x80000001 << 32) | 0x02000000)


class LaunchTests(unittest.TestCase):
    def test_arguments_are_quoted_only_when_needed(self):
        self.assertEqual(steam.quote_arg("--play"), "--play")
        self.assertEqual(steam.quote_arg("/roms/A B $x.sfc"), '"/roms/A B \\$x.sfc"')
        self.assertEqual(steam.quote_arg(""), '""')

    def test_a_launch_has_steams_fields(self):
        launch = Launch("/usr/bin/openemux", ["--play", "/r/a b.sfc"])
        self.assertEqual(launch.exe, '"/usr/bin/openemux"')
        self.assertEqual(launch.start_dir_value, '"/usr/bin"')
        self.assertEqual(launch.options, '--play "/r/a b.sfc"')
        self.assertEqual(launch, Launch("/usr/bin/openemux", ["--play", "/r/a b.sfc"]))
        self.assertNotEqual(launch, "x")
        self.assertIn("openemux", repr(launch))

    def test_the_host_command_per_package(self):
        which = {"flatpak": "/bin/flatpak", "openemux": "/usr/local/bin/openemux", "env": "/bin/env"}.get
        self.assertEqual(steam.host_command(mcp_launch.FLATPAK, which=which),
                         ["/bin/flatpak", "run", steam.APP_ID])
        self.assertEqual(steam.host_command(mcp_launch.APPIMAGE, environ={"APPIMAGE": "/a/O.AppImage"}),
                         ["/a/O.AppImage"])
        self.assertEqual(steam.host_command(mcp_launch.SYSTEM, which=which), ["/usr/local/bin/openemux"])
        self.assertEqual(steam.host_command(mcp_launch.SYSTEM, which=lambda _n: None), ["/usr/bin/openemux"])
        source = steam.host_command(mcp_launch.SOURCE, environ={}, project_root="/src/oe", python="/py",
                                    which=lambda _n: None)
        self.assertEqual(source, ["/usr/bin/env", f"PYTHONPATH={Path('/src/oe') / 'src'}", "/py", "-m", "openemux.main"])
        with mock.patch.object(steam, "get_project_root", return_value=Path("/p")):
            self.assertIn(f"PYTHONPATH={Path('/p') / 'src'}", steam.host_command(mcp_launch.SOURCE, environ={}))
        self.assertEqual(steam.host_command(mcp_launch.FLATPAK, which=lambda _n: None)[0], "/usr/bin/flatpak")

    def test_a_flatpak_steam_reaches_the_host_through_flatpak_spawn(self):
        launch = steam.launch_for(["/usr/bin/openemux", "--play", "/r/a.sfc"], steam_flatpak=True)
        self.assertEqual(launch.exe, '"/usr/bin/flatpak-spawn"')
        self.assertEqual(launch.options, "--host /usr/bin/openemux --play /r/a.sfc")
        self.assertEqual(steam.launch_for(["/x/y", "a"]).program, "/x/y")

    def test_the_flatpak_override_command(self):
        self.assertIn("--talk-name=org.freedesktop.Flatpak", steam.flatpak_steam_override())


class RunningTests(unittest.TestCase):
    def setUp(self):
        self.proc = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.proc, ignore_errors=True)

    def process(self, pid, comm):
        (self.proc / str(pid)).mkdir()
        (self.proc / str(pid) / "comm").write_text(comm + "\n")

    def test_a_process_named_steam_is_steam_running(self):
        self.process(1, "bash")
        (self.proc / "self").mkdir()
        (self.proc / "2").mkdir()  # gone between the listing and the read
        self.assertFalse(steam.steam_running(proc=self.proc))
        self.process(3, "steam")
        self.assertTrue(steam.steam_running(proc=self.proc))

    def test_an_unreadable_proc_is_no_steam(self):
        self.assertFalse(steam.steam_running(proc=self.proc / "missing"))

    def test_from_the_flatpak_the_host_answers(self):
        runner = mock.Mock(return_value=mock.Mock(returncode=0))
        self.assertTrue(steam.steam_running(in_flatpak=True, runner=runner))
        self.assertEqual(runner.call_args[0][0][:2], ["flatpak-spawn", "--host"])
        runner.return_value = mock.Mock(returncode=1)
        self.assertFalse(steam.steam_running(in_flatpak=True, runner=runner))
        runner.side_effect = OSError("no")
        self.assertFalse(steam.steam_running(in_flatpak=True, runner=runner))

    def test_the_steam_command_per_install(self):
        self.assertEqual(steam.steam_command(SteamInstall("/s"), ["-shutdown"]), ["steam", "-shutdown"])
        self.assertEqual(
            steam.steam_command(SteamInstall("/s", True), (), in_flatpak=True),
            ["flatpak-spawn", "--host", "flatpak", "run", steam.FLATPAK_STEAM_ID],
        )

    def test_shutdown_waits_for_steam_to_go(self):
        runner = mock.Mock()
        states = iter([True, True, False])
        sleeps = []
        ok = steam.shutdown_steam(SteamInstall("/s"), runner=runner, is_running=lambda: next(states),
                                  sleep=sleeps.append)
        self.assertTrue(ok)
        self.assertEqual(runner.call_args[0][0], ["steam", "-shutdown"])
        self.assertEqual(len(sleeps), 2)

    def test_shutdown_gives_up_and_never_kills(self):
        ok = steam.shutdown_steam(SteamInstall("/s"), runner=mock.Mock(), is_running=lambda: True,
                                  sleep=lambda _s: None, wait_s=1)
        self.assertFalse(ok)

    def test_a_shutdown_that_cannot_run_says_so(self):
        runner = mock.Mock(side_effect=subprocess.TimeoutExpired("steam", 30))
        self.assertFalse(steam.shutdown_steam(SteamInstall("/s"), runner=runner, is_running=lambda: False))

    def test_shutdown_asks_the_real_check_by_default(self):
        with mock.patch.object(steam, "steam_running", return_value=False) as running:
            self.assertTrue(steam.shutdown_steam(SteamInstall("/s"), runner=mock.Mock()))
        running.assert_called_once_with(False)

    def test_steam_starts_again_detached(self):
        popen = mock.Mock()
        self.assertTrue(steam.start_steam(SteamInstall("/s"), popen=popen))
        self.assertTrue(popen.call_args[1]["start_new_session"])
        popen.side_effect = OSError("no")
        self.assertFalse(steam.start_steam(SteamInstall("/s"), popen=popen))


class ImageTests(_SteamCase):
    def test_png_and_jpeg_are_copied_the_rest_refused(self):
        stem = self.tmp / "target"
        self.assertEqual(steam.copy_image(self.image("a.png"), stem), self.tmp / "target.png")
        self.assertEqual(steam.copy_image(self.image("a.jpeg"), stem), self.tmp / "target.jpg")
        with self.assertRaises(SteamError):
            steam.copy_image(self.image("a.webp"), stem)


class WritingTests(_SteamCase):
    def entries(self):
        return self.library.entries()

    def test_a_new_file_gets_the_shortcut_with_steams_fields(self):
        owned, report = self.library.apply([self.shortcut()])
        (entry,) = self.entries()
        appid = self.shortcut().appid
        self.assertEqual(owned, {"/roms/SFC/Game.sfc": appid})
        self.assertEqual(report.added, ["/roms/SFC/Game.sfc"])
        self.assertEqual(steam_vdf.get(entry, "appid"), steam.signed(appid))
        self.assertEqual(steam_vdf.get(entry, "Exe"), '"/usr/bin/openemux"')
        self.assertEqual(steam_vdf.get(entry, "LaunchOptions"), "--play /roms/SFC/Game.sfc")
        self.assertEqual([n.value for n in steam_vdf.get(entry, "tags")], [steam.TAG])
        self.assertEqual(self.library.present_ids(), {appid})
        self.assertIn("added", repr(report))

    def test_the_users_own_shortcut_is_left_byte_for_byte(self):
        self.library.path.write_bytes(_file(HAND_MADE_ENTRY))
        owned, _ = self.library.apply([self.shortcut()])
        data = self.library.path.read_bytes()
        self.assertIn(b"\x000\x00" + HAND_MADE_ENTRY + b"\x08", data)
        self.library.apply([], ["/roms/SFC/Game.sfc"], owned)
        self.assertEqual(self.library.path.read_bytes(), _file(HAND_MADE_ENTRY))

    def test_every_write_keeps_a_backup_of_the_file_before(self):
        self.library.path.write_bytes(_file(HAND_MADE_ENTRY))
        self.library.apply([self.shortcut()])
        backup = self.library.path.with_name("shortcuts.vdf.backup")
        self.assertEqual(backup.read_bytes(), _file(HAND_MADE_ENTRY))

    def test_an_update_keeps_the_users_switches(self):
        owned, _ = self.library.apply([self.shortcut()])
        nodes = self.library.read()
        entry = steam_vdf.find(nodes, "shortcuts").value[0].value
        steam_vdf.put(entry, "AllowOverlay", steam_vdf.INT32, 0)
        steam_vdf.find(entry, "tags").value.clear()
        self.library.write(nodes)
        owned, report = self.library.apply([self.shortcut(keep_only=True)], owned=owned)
        (entry,) = self.entries()
        self.assertEqual(report.updated, ["/roms/SFC/Game.sfc"])
        self.assertEqual(steam_vdf.get(entry, "AllowOverlay"), 0)
        self.assertEqual([n.value for n in steam_vdf.get(entry, "tags")], [steam.TAG])

    def test_missing_or_damaged_tags_are_put_back(self):
        owned, _ = self.library.apply([self.shortcut()])
        nodes = self.library.read()
        entry = steam_vdf.find(nodes, "shortcuts").value[0].value
        tags = steam_vdf.find(entry, "tags")
        tags.value = [steam_vdf.Node(steam_vdf.STRING, "0", "Mine")]
        self.library.write(nodes)
        self.library.apply([self.shortcut()], owned=owned)
        self.assertEqual([n.value for n in steam_vdf.get(self.entries()[0], "tags")], ["Mine", steam.TAG])
        nodes = self.library.read()
        entry = steam_vdf.find(nodes, "shortcuts").value[0].value
        entry.remove(steam_vdf.find(entry, "tags"))
        self.library.write(nodes)
        self.library.apply([self.shortcut()], owned=owned)
        self.assertEqual([n.value for n in steam_vdf.get(self.entries()[0], "tags")], [steam.TAG])

    def test_a_renamed_game_moves_its_shortcut_and_art_to_the_new_id(self):
        cover = self.image("cover.png")
        owned, _ = self.library.apply([self.shortcut(art={"portrait": cover})])
        old_id = owned["/roms/SFC/Game.sfc"]
        (self.library.grid_dir / f"{old_id}.json").write_text("{}")
        owned, report = self.library.apply([self.shortcut(name="Game II", keep_only=True)], owned=owned)
        new_id = owned["/roms/SFC/Game.sfc"]
        self.assertNotEqual(old_id, new_id)
        self.assertEqual(len(self.entries()), 1)
        self.assertEqual(steam_vdf.get(self.entries()[0], "AppName"), "Game II")
        names = sorted(p.name for p in self.library.grid_dir.iterdir())
        self.assertEqual(names, [f"{new_id}.json", f"{new_id}p.png"])

    def test_a_shortcut_removed_in_steam_is_not_put_back_by_an_update(self):
        cover = self.image("cover.png")
        owned, _ = self.library.apply([self.shortcut(art={"portrait": cover})])
        self.library.write([steam_vdf.Node(steam_vdf.MAP, "shortcuts", [])])
        owned, report = self.library.apply([self.shortcut(keep_only=True)], owned=owned)
        self.assertEqual(owned, {})
        self.assertEqual(self.entries(), [])
        self.assertEqual(list(self.library.grid_dir.iterdir()), [])
        # Never added at all: nothing to forget either.
        self.assertEqual(self.library.apply([self.shortcut(keep_only=True)])[0], {})

    def test_removing_takes_the_shortcut_and_its_art(self):
        owned, _ = self.library.apply([self.shortcut(art={"portrait": self.image("c.png")})])
        owned, report = self.library.apply([], ["/roms/SFC/Game.sfc", "never-added"], owned)
        self.assertEqual((owned, report.removed), ({}, ["/roms/SFC/Game.sfc"]))
        self.assertEqual(list(self.library.grid_dir.iterdir()), [])

    def test_removing_one_already_gone_from_steam_still_forgets_it(self):
        owned = {"/roms/x": 0x80000005}
        owned, report = self.library.apply([], ["/roms/x"], owned)
        self.assertEqual((owned, report.removed), ({}, []))

    def test_every_slot_gets_its_name_and_the_icon_its_field(self):
        art = {slot: self.image(f"{slot}.png") for slot in steam.ART_SLOTS}
        art["missing"] = None
        art["gone"] = self.tmp / "gone.png"
        owned, _ = self.library.apply([self.shortcut(art={**art})])
        appid = owned["/roms/SFC/Game.sfc"]
        names = sorted(p.name for p in self.library.grid_dir.iterdir())
        self.assertEqual(names, sorted(f"{appid}{s}.png" for s in ("", "p", "_hero", "_logo", "_icon")))
        self.assertEqual(steam_vdf.get(self.entries()[0], "icon"),
                         str(self.library.grid_dir / f"{appid}_icon.png"))

    def test_new_art_replaces_the_old_in_another_format(self):
        owned, _ = self.library.apply([self.shortcut(art={"hero": self.image("h.jpg")})])
        appid = owned["/roms/SFC/Game.sfc"]
        self.library.apply([self.shortcut(art={"hero": self.image("h.png")})], owned=owned)
        self.assertEqual([p.name for p in self.library.grid_dir.iterdir()], [f"{appid}_hero.png"])

    def test_wide_art_leaves_the_logo_position_steam_wrote(self):
        # <appid>.json shares the wide image's stem; it is Steam's, not an old image.
        owned, _ = self.library.apply([self.shortcut(art={"wide": self.image("w.jpg")})])
        appid = owned["/roms/SFC/Game.sfc"]
        position = self.library.grid_dir / f"{appid}.json"
        position.write_text("{}")
        self.library.apply([self.shortcut(art={"wide": self.image("w.png")})], owned=owned)
        self.assertTrue(position.exists())
        self.assertFalse((self.library.grid_dir / f"{appid}.jpg").exists())

    def test_a_nul_never_reaches_a_shortcuts_name(self):
        self.assertEqual(self.shortcut(name="Ga\x00me").name, "Game")

    def test_art_steam_cannot_read_is_reported_not_fatal(self):
        _owned, report = self.library.apply([self.shortcut(art={"hero": self.image("h.webp")})])
        self.assertEqual(report.art_failed, [("/roms/SFC/Game.sfc", "hero")])
        self.assertEqual(len(self.entries()), 1)

    def test_art_left_by_steam_itself_is_not_ours_to_list(self):
        self.library.grid_dir.mkdir(parents=True)
        (self.library.grid_dir / "123_tenfoot.png").write_bytes(b"x")
        (self.library.grid_dir / "123p.txt").write_bytes(b"x")
        self.assertEqual(self.library.art_files(123), [])

    def test_an_unreadable_grid_lists_nothing(self):
        self.assertEqual(self.library.art_files(1), [])

    def test_art_that_cannot_be_removed_or_moved_is_logged(self):
        owned, _ = self.library.apply([self.shortcut(art={"hero": self.image("h.png")})])
        with mock.patch.object(Path, "unlink", side_effect=OSError("busy")), \
                self.assertLogs("openemux.core.steam_shortcuts", "INFO"):
            self.library.remove_art(owned["/roms/SFC/Game.sfc"])
        with mock.patch.object(Path, "replace", side_effect=OSError("busy")), \
                self.assertLogs("openemux.core.steam_shortcuts", "INFO"):
            self.library._move_art(owned["/roms/SFC/Game.sfc"], 0x80000009)

    def test_a_file_that_is_not_vdf_is_refused(self):
        self.library.path.write_bytes(b"\x00s\x00\x09")
        with self.assertRaises(SteamError):
            self.library.apply([self.shortcut()])

    def test_an_unreadable_file_is_refused(self):
        self.library.path.mkdir()
        with self.assertRaises(SteamError):
            self.library.read()

    def test_a_file_without_a_shortcuts_map_gets_one(self):
        self.library.path.write_bytes(b"\x00other\x00\x08\x08")
        self.library.apply([self.shortcut()])
        nodes = self.library.read()
        self.assertEqual([n.key for n in nodes], ["other", "shortcuts"])

    def test_entries_are_renumbered(self):
        self.library.path.write_bytes(_file(HAND_MADE_ENTRY, HAND_MADE_ENTRY))
        owned, _ = self.library.apply([self.shortcut()])
        keys = [n.key for n in steam_vdf.find(self.library.read(), "shortcuts").value]
        self.assertEqual(keys, ["0", "1", "2"])

    def test_a_stray_value_in_the_shortcuts_map_is_kept(self):
        self.library.path.write_bytes(b"\x00shortcuts\x00" + _string("odd", "x") + b"\x08\x08")
        owned, _ = self.library.apply([self.shortcut()])
        self.library.apply([self.shortcut()], owned=owned)
        self.assertEqual(len(steam_vdf.find(self.library.read(), "shortcuts").value), 2)

    def test_an_entry_with_no_id_is_left_alone(self):
        self.library.path.write_bytes(_file(_string("AppName", "No id")))
        self.library.apply([self.shortcut()])
        self.assertEqual(len(self.entries()), 2)
        self.assertEqual(len(self.library.present_ids()), 1)


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.store = SteamStore(self.tmp / "steam.json")

    def test_owned_shortcuts_the_account_and_choices_persist(self):
        self.store.set_owned({"/a": 0x80000001, APP_KEY: -5})
        self.store.set_account(100)
        self.store.set_art_choice("/a", {"game": 3})
        again = SteamStore(self.tmp / "steam.json")
        self.assertEqual(again.owned(), {"/a": 0x80000001, APP_KEY: steam.unsigned(-5)})
        self.assertTrue(again.is_added("/a"))
        self.assertEqual(again.account(), "100")
        self.assertEqual(again.art_choice("/a"), {"game": 3})
        again.set_art_choice("/a", None)
        self.assertEqual(again.art_choice("/a"), {})

    def test_each_account_keeps_its_own_shortcuts(self):
        self.store.set_account(100)
        self.store.set_owned({"/a": 1})
        self.store.set_account(200)
        self.assertEqual(self.store.owned(), {})
        self.store.set_owned({"/b": 2})
        self.store.set_account(200)  # the same account: nothing moves
        self.assertEqual(self.store.owned(), {"/b": 2})
        self.store.set_account(100)
        self.assertEqual((self.store.account(), self.store.owned()), ("100", {"/a": 1}))

    def test_an_empty_store_has_nothing(self):
        self.assertEqual((self.store.owned(), self.store.account()), ({}, ""))

    def test_a_damaged_store_is_kept_aside(self):
        for text in ("[1]", "{nope"):
            self.store.path.write_text(text)
            with mock.patch.object(steam, "quarantine_state_file") as quarantine:
                self.assertEqual(self.store.load(), {})
            quarantine.assert_called_once()

    def test_odd_values_are_dropped(self):
        self.store.path.write_text(json.dumps({"shortcuts": {"/a": "x", "/b": 1}, "art": []}))
        self.assertEqual(self.store.owned(), {"/b": 1})
        self.assertEqual(self.store.art_choice("/a"), {})
        self.store.path.write_text(json.dumps({"art": {"/a": "x"}}))
        self.assertEqual(self.store.art_choice("/a"), {})

    def test_a_renamed_game_is_followed(self):
        self.store.set_owned({"/old": 1})
        self.store.set_art_choice("/old", {"game": 2})
        self.assertTrue(self.store.repath("/old", "/new"))
        self.assertEqual(self.store.owned(), {"/new": 1})
        self.assertEqual(self.store.art_choice("/new"), {"game": 2})
        self.assertFalse(self.store.repath("/other", "/x"))


if __name__ == "__main__":
    unittest.main()
