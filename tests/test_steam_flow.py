"""Add to Steam from the library, Settings and the menus (issue 1164).

A real window over a throwaway home; Steam is a folder under it. Steam is
never asked whether it runs, never closed and never started: those calls are
replaced. SteamGridDB is a fake client; no real key appears.
"""

import shutil
import struct
import unittest
import zlib
from pathlib import Path
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.platform_marks import linux_only
from tests.window_harness import WindowCase

if HAVE_DISPLAY:
    from openemux.core import steam_shortcuts as steam
    from openemux.core import steam_vdf
    from openemux.core import steamgriddb as sgdb
    from openemux.ui import steam_flow as flow_module
    from openemux.core.systems import get_system_display_name
    from openemux.ui.steam_flow import Target, convert_for_steam

FAKE_KEY = "test-key-not-real"

steam_linux_only = linux_only(
    "Add to Steam (steam_shortcuts.SUPPORTED): elsewhere there is no Steam to find or close, "
    "so the entries and the group are never built"
)


def _png():
    """A real 1x1 PNG, built by hand so no image library is needed."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    header = struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00\xff")) + chunk(b"IEND", b""))


PNG = _png()


class _FakeClient:
    """SteamGridDB for one test: a search answer and an image per slot."""

    def __init__(self, results=None, error=None):
        self.results = results if results is not None else [sgdb.Result(9, "Chrono Trigger", 1995)]
        self.error = error
        self.searches = []

    def search(self, term):
        self.searches.append(term)
        if self.error is not None:
            raise self.error
        return self.results

    def images(self, slot, game_id):
        return [sgdb.Image(1, f"https://cdn/{slot}.png")]

    def download(self, url, target_stem):
        target = target_stem.with_name(target_stem.name + ".png")
        target.write_bytes(PNG)
        return target


class _FlowCase(WindowCase):
    def setUp(self):
        super().setUp()
        self.flow = self.win.steam
        self.steam_root = self.home.steam_home / ".local" / "share" / "Steam"
        self.config_dir = self.steam_root / "userdata" / "42" / "config"
        self.config_dir.mkdir(parents=True)
        self.running = False
        patches = [
            mock.patch.object(flow_module, "_run_in_worker", lambda target: target()),
            mock.patch.object(flow_module.GLib, "idle_add", lambda cb, *args: cb(*args)),
            mock.patch.object(flow_module.steam, "steam_running", lambda *_a: self.running),
            mock.patch.object(flow_module.steam, "shutdown_steam", return_value=True),
            mock.patch.object(flow_module.steam, "start_steam", return_value=True),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.shutdown = flow_module.steam.shutdown_steam
        self.start = flow_module.steam.start_steam

    def entries(self):
        library = steam.SteamLibrary(steam.SteamInstall(self.steam_root), "42")
        return library.entries()

    def names(self):
        return [steam_vdf.get(e, "AppName") for e in self.entries()]

    def add_cover(self, rom):
        covers = self.home.console_dir(rom["console"]) / "covers"
        covers.mkdir(exist_ok=True)
        path = covers / f"{rom['name']}.png"
        path.write_bytes(PNG)
        return path


@needs_display
class AddingAndRemovingTests(_FlowCase):
    @steam_linux_only
    def test_a_game_goes_to_steam_with_its_cover(self):
        rom = self.rom()
        self.add_cover(rom)
        heard = []
        self.flow.listeners.append(lambda: heard.append(True))
        self.flow.add_roms([rom])
        (entry,) = self.entries()
        self.assertEqual(steam_vdf.get(entry, "AppName"), rom["name"])
        self.assertIn(f"--play {steam.quote_arg(rom['path'])}", steam_vdf.get(entry, "LaunchOptions"))
        appid = steam.unsigned(steam_vdf.get(entry, "appid"))
        self.assertTrue((self.config_dir / "grid" / f"{appid}p.png").exists())
        self.assertTrue(self.flow.is_added(rom))
        self.assertIn(self.said("steam.toast.added", count=1), self.toasts)
        self.assertEqual(heard, [True])

    @steam_linux_only
    def test_the_menu_item_removes_when_every_game_is_in(self):
        roms = [self.rom(), self.rom(index=1)]
        self.flow.toggle_roms(roms)
        self.assertEqual(len(self.entries()), 2)
        self.flow.toggle_roms(roms)
        self.assertEqual(self.entries(), [])
        self.assertIn(self.said("steam.toast.removed", count=2), self.toasts)

    @steam_linux_only
    def test_with_settings_open_the_message_lands_there(self):
        heard = []
        self.flow.toaster = lambda text, timeout=3: heard.append(text)
        self.flow.add_roms([self.rom()])
        self.assertEqual(heard, [self.said("steam.toast.added", count=1)])
        self.assertNotIn(heard[0], self.toasts)

    def test_nothing_asked_for_writes_nothing(self):
        self.flow.add_roms([None, {}])
        self.flow.remove_roms([])
        self.assertFalse((self.config_dir / "shortcuts.vdf").exists())

    def test_without_steam_it_says_so(self):
        shutil.rmtree(self.steam_root)
        self.assertFalse(self.flow.available())
        self.flow.add_roms([self.rom()])
        self.assertEqual(self.toasts, [self.said("steam.toast.not_found")])

    def test_a_second_write_waits_for_the_first(self):
        self.flow.busy = True
        self.flow.add_roms([self.rom()])
        self.assertEqual(self.toasts, [self.said("steam.toast.busy")])

    @steam_linux_only
    def test_a_write_that_fails_says_why(self):
        (self.config_dir / "shortcuts.vdf").write_bytes(b"\x00s\x00\x09")
        with self.assertLogs("openemux.ui.steam_flow", "ERROR"):
            self.flow.add_roms([self.rom()])
        self.assertTrue(self.toasts[0].startswith(self.said("steam.toast.failed", error="")[:10]))
        self.assertFalse(self.flow.busy)

    @steam_linux_only
    def test_openemux_itself_opens_big_picture(self):
        self.flow.add_app()
        (entry,) = self.entries()
        self.assertEqual(steam_vdf.get(entry, "AppName"), "OpenEmux")
        self.assertTrue(steam_vdf.get(entry, "LaunchOptions").endswith("--big-picture"))
        self.assertTrue(self.flow.app_added())
        self.flow.update()
        self.assertEqual(len(self.entries()), 1)
        self.flow.remove_app()
        self.assertEqual(self.entries(), [])
        self.assertEqual(
            self.toasts[-3:],
            [self.said("steam.toast.app_added"), self.said("steam.toast.updated"),
             self.said("steam.toast.app_removed")],
        )


@needs_display
@steam_linux_only
class KeepingInStepTests(_FlowCase):
    def test_a_renamed_game_follows_on_the_next_write(self):
        rom = self.rom()
        self.flow.add_roms([rom])
        renamed = self.win._apply_rename(rom, "Chrono Trigger (USA)")
        self.flow.update()
        self.assertEqual(self.names(), [renamed["name"]])
        self.assertTrue(self.flow.is_added(renamed))

    def test_games_that_share_a_title_get_shortcuts_of_their_own(self):
        # Steam's id is the command plus the name: one name would be one shortcut.
        roms = [self.rom(), self.rom(index=1), self.rom("FC")]
        with mock.patch.object(self.win.game_metadata, "title", return_value="Metroid"):
            self.flow.add_roms(roms)
        sfc, fc = get_system_display_name("SFC"), get_system_display_name("FC")
        self.assertEqual(self.names(), [
            f"Metroid ({sfc}) ({Path(roms[0]['path']).name})",
            f"Metroid ({sfc}) ({Path(roms[1]['path']).name})",
            f"Metroid ({fc})",
        ])
        self.assertEqual(len({steam_vdf.get(e, "appid") for e in self.entries()}), 3)

    def test_a_deleted_game_is_removed_on_the_next_write(self):
        rom = self.rom()
        self.flow.add_roms([rom, self.rom(index=1)])
        Path(rom["path"]).unlink()
        self.win.playlist_manager.forget_rom(rom["console"], rom["path"])
        self.flow.update()
        self.assertEqual(self.names(), [self.rom()["name"]])


@needs_display
@steam_linux_only
class SteamRunningTests(_FlowCase):
    def setUp(self):
        super().setUp()
        self.running = True

    def test_nothing_is_written_until_the_user_closes_steam(self):
        with self.caught_dialog() as dialogs:
            self.flow.add_roms([self.rom()])
        self.assertFalse((self.config_dir / "shortcuts.vdf").exists())
        dialogs[0].emit("response", "cancel")
        self.assertFalse((self.config_dir / "shortcuts.vdf").exists())
        dialogs[0].emit("response", "close")
        self.shutdown.assert_called_once()
        self.start.assert_called_once()
        self.assertEqual(len(self.entries()), 1)

    def test_a_steam_that_will_not_close_is_left_alone(self):
        self.shutdown.return_value = False
        with self.caught_dialog() as dialogs:
            self.flow.add_roms([self.rom()])
        dialogs[0].emit("response", "close")
        self.start.assert_not_called()
        self.assertFalse((self.config_dir / "shortcuts.vdf").exists())
        self.assertIn(self.said("steam.toast.failed", error=self.said("steam.toast.close_failed")), self.toasts)


@needs_display
@steam_linux_only
class FromOurFlatpakTests(_FlowCase):
    """The sandbox can neither see Steam nor close it (issue 1558): the user is asked."""

    def setUp(self):
        super().setUp()
        self.flow.in_flatpak = True
        self.addCleanup(setattr, self.flow, "in_flatpak", False)

    def test_the_user_closes_steam_and_nothing_restarts_it(self):
        with self.caught_dialog() as dialogs:
            self.flow.add_roms([self.rom()])
        (dialog,) = dialogs
        self.assertEqual(dialog.get_heading(), self.said("steam.sandbox.heading"))
        self.assertEqual(dialog.get_body(), self.said("steam.sandbox.body"))
        dialog.emit("response", "cancel")
        self.assertFalse((self.config_dir / "shortcuts.vdf").exists())
        dialog.emit("response", "closed")
        self.assertEqual(len(self.entries()), 1)
        self.shutdown.assert_not_called()
        self.start.assert_not_called()


@needs_display
@steam_linux_only
class FlatpakSteamTests(_FlowCase):
    def setUp(self):
        super().setUp()
        flatpak = self.home.steam_home / ".var" / "app" / steam.FLATPAK_STEAM_ID / ".steam" / "steam"
        shutil.rmtree(self.steam_root)
        self.steam_root = flatpak
        self.config_dir = flatpak / "userdata" / "42" / "config"
        self.config_dir.mkdir(parents=True)

    def test_the_shortcut_goes_through_flatpak_spawn_and_the_user_is_told_the_step(self):
        with self.caught_dialog() as dialogs:
            self.flow.add_roms([self.rom()])
        self.assertEqual(steam_vdf.get(self.entries()[0], "Exe"), '"/usr/bin/flatpak-spawn"')
        self.assertEqual(self.flow.target().label, "42 (Flatpak)")
        (dialog,) = dialogs
        shown = dialog.get_extra_child().label.get_label()
        self.assertEqual(" ".join(shown.replace("\\\n", " ").split()), steam.flatpak_steam_override())
        with mock.patch.object(self.win, "get_clipboard") as clipboard:
            dialog.emit("response", "ok")
            clipboard.assert_not_called()
            dialog.emit("response", "copy")
        clipboard.return_value.set.assert_called_once_with(steam.flatpak_steam_override())

    def test_from_our_flatpak_the_question_names_the_step_too(self):
        self.flow.in_flatpak = True
        self.addCleanup(setattr, self.flow, "in_flatpak", False)
        with self.caught_dialog() as dialogs:
            self.flow.add_roms([self.rom()])
        self.assertIn(self.said("steam.flatpak.body"), dialogs[0].get_body())
        self.assertIn("--talk-name=org.freedesktop.Flatpak", dialogs[0].get_extra_child().label.get_label())

    def test_the_close_steam_question_names_the_step_too(self):
        self.running = True
        with self.caught_dialog() as dialogs:
            self.flow.add_roms([self.rom()])
        self.assertIn(self.said("steam.flatpak.body"), dialogs[0].get_body())
        self.assertIn("--talk-name=org.freedesktop.Flatpak", dialogs[0].get_extra_child().label.get_label())


@needs_display
class AccountTests(_FlowCase):
    @steam_linux_only
    def test_the_chosen_account_wins(self):
        (self.steam_root / "userdata" / "77" / "config").mkdir(parents=True)
        self.assertEqual([t.account.id for t in self.flow.targets()], ["42", "77"])
        self.flow.set_account("77")
        self.assertEqual(self.flow.target().account.id, "77")
        self.flow.set_account("gone")
        self.assertEqual(self.flow.target().account.id, "42")

    @steam_linux_only
    def test_each_account_keeps_its_own_shortcuts(self):
        (self.steam_root / "userdata" / "77" / "config").mkdir(parents=True)
        rom = self.rom()
        self.flow.add_roms([rom])
        self.assertEqual(self.flow.store.account(), "42")  # the first write pins it
        self.flow.set_account("77")
        self.assertFalse(self.flow.is_added(rom))
        self.flow.update()
        self.assertEqual(len(self.entries()), 1)  # 42's shortcut stays, still ours
        self.flow.set_account("42")
        self.assertTrue(self.flow.is_added(rom))
        self.flow.remove_roms([rom])
        self.assertEqual(self.entries(), [])

    def test_only_where_it_is_supported(self):
        with mock.patch.object(flow_module.steam, "SUPPORTED", False):
            self.assertEqual(self.flow.targets(), [])
        self.assertEqual(Target(steam.SteamInstall("/s"), steam.Account("1", "Me")).label, "Me")

    @steam_linux_only
    def test_a_given_home_is_used_instead_of_the_default(self):
        flow = flow_module.SteamFlow(self.win, home=self.home.steam_home, in_flatpak=False, kind="system")
        self.assertEqual(len(flow.targets()), 1)
        self.assertEqual(flow._launch(flow.target(), ["x"]).program, "/usr/bin/openemux"
                         if shutil.which("openemux") is None else shutil.which("openemux"))


@needs_display
@steam_linux_only
class SteamGridDBTests(_FlowCase):
    def setUp(self):
        super().setUp()
        self.flow.keys.set(FAKE_KEY)
        self.client = _FakeClient()
        patcher = mock.patch.object(flow_module.sgdb, "Client", lambda key: self.client)
        patcher.start()
        self.addCleanup(patcher.stop)

    def grid(self):
        return sorted(p.name for p in (self.config_dir / "grid").iterdir())

    def test_a_matched_game_gets_every_slot(self):
        rom = self.rom()
        self.flow.add_roms([rom])
        self.assertEqual(len(self.grid()), 5)
        self.assertEqual(self.flow.store.art_choice(rom["path"])["game"], 9)
        self.assertTrue(self.flow.has_key())

    def test_with_a_cover_the_portrait_is_the_cover(self):
        rom = self.rom()
        self.add_cover(rom)
        self.flow.add_roms([rom])
        _title, _year, directory, stem = self.flow.art_target(rom)
        self.assertNotIn("portrait", sgdb.cached_art(directory, stem))
        self.assertEqual(len(self.grid()), 5)

    def test_a_portrait_picked_in_the_picker_beats_the_cover(self):
        rom = self.rom()
        self.add_cover(rom)
        _title, _year, directory, stem = self.flow.art_target(rom)
        directory.mkdir(parents=True)
        (directory / f"{stem}_portrait.png").write_bytes(PNG)
        shortcut = self.flow._shortcut_for(self.flow.target(), rom, flow_module._ArtGatherer(self.flow), False)
        self.assertEqual(shortcut.art["portrait"], directory / f"{stem}_portrait.png")

    def test_no_match_is_said_and_not_searched_again_on_an_update(self):
        self.client.results = []
        rom = self.rom()
        self.flow.add_roms([rom])
        self.assertIn(self.said("steam.toast.no_art", count=1), self.toasts)
        self.assertEqual(self.flow.store.art_choice(rom["path"]), {"none": True})
        self.flow.update()
        self.assertEqual(len(self.client.searches), 1)

    def test_a_second_update_with_nothing_changed_asks_nothing(self):
        self.flow.add_roms([self.rom()])
        self.flow.update()
        self.assertEqual(len(self.client.searches), 1)

    def test_offline_the_shortcut_is_still_added(self):
        self.client.error = sgdb.Unavailable("offline")
        self.flow.add_roms([self.rom(), self.rom(index=1)])
        self.assertEqual(len(self.entries()), 2)
        self.assertIn(self.said("steam.toast.art_skipped"), self.toasts)
        self.assertEqual(len(self.client.searches), 1)

    def test_a_refused_key_is_said(self):
        self.client.error = sgdb.AuthError("no")
        self.flow.add_roms([self.rom(), self.rom(index=1)])
        self.assertIn(self.said("steam.toast.key_refused"), self.toasts)
        self.assertEqual(len(self.client.searches), 1)

    def test_the_picker_opens_and_a_save_writes_a_game_in_steam(self):
        rom = self.rom()
        with mock.patch("openemux.ui.steam_artwork_dialog.SteamArtworkDialog") as dialog:
            self.flow.open_artwork(rom)
        dialog.return_value.present.assert_called_once_with(self.win)
        heard = []
        self.flow.art_listeners.append(heard.append)
        self.flow.artwork_saved(rom)
        # Game details hears of it first (issue 1298).
        self.assertEqual(heard, [rom])
        # A listener that fails costs neither the others nor the Steam write.
        self.flow.art_listeners.insert(0, mock.Mock(side_effect=RuntimeError("bug")))
        with self.assertLogs("openemux.ui.steam_flow", "ERROR"):
            self.flow.artwork_saved(rom)
        self.assertEqual(heard, [rom, rom])
        self.flow.art_listeners.clear()
        self.assertIn(self.said("steam.art.saved"), self.toasts)
        self.flow.add_roms([rom])
        with mock.patch.object(self.flow, "add_roms") as add:
            self.flow.artwork_saved(rom)
        add.assert_called_once_with([rom])


@needs_display
class ConvertTests(_FlowCase):
    def test_png_is_copied_and_anything_else_becomes_png(self):
        src = self.tmp / "a.png"
        src.write_bytes(PNG)
        self.assertEqual(convert_for_steam(src, self.tmp / "out").name, "out.png")
        webp = self.tmp / "b.webp"
        webp.write_bytes(PNG)  # decoded by content, whatever the name says
        self.assertEqual(convert_for_steam(webp, self.tmp / "conv").name, "conv.png")

    def test_an_image_that_cannot_be_read_or_written_is_refused(self):
        bad = self.tmp / "bad.webp"
        bad.write_bytes(b"not an image")
        with self.assertLogs("openemux.ui.image_files", "WARNING"), self.assertRaises(steam.SteamError):
            convert_for_steam(bad, self.tmp / "x")
        good = self.tmp / "good.webp"
        good.write_bytes(PNG)
        texture = mock.Mock()
        texture.save_to_png.return_value = False
        with mock.patch("openemux.ui.image_files.load_texture", return_value=texture), \
                self.assertRaises(steam.SteamError):
            convert_for_steam(good, self.tmp / "y")



@needs_display
class WorkerSeamTests(unittest.TestCase):
    def test_the_real_worker_runs_on_a_thread(self):
        with mock.patch.object(flow_module.threading, "Thread") as thread:
            flow_module._run_in_worker(lambda: None)
        thread.return_value.start.assert_called_once()


if __name__ == "__main__":
    unittest.main()
