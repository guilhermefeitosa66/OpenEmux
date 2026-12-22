"""Import from your old setup: readers, sources, matching and plan (issue 1173).

Every setup here is made up in a temporary folder (``setup_import_fixtures``);
the user's real RetroArch or ES-DE is never read.
"""

import json
import os
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from openemux.core.game_metadata import MetadataStore
from openemux.core.play_history import PlayHistory
from openemux.core.setup_import import esde, matching, plan, retroarch, sources
from openemux.core.setup_import.model import SOURCE_ESDE, SOURCE_RETROARCH, Entry
from tests.setup_import_fixtures import (
    PNG,
    es_settings,
    gamelist,
    playlist,
    runtime_log,
    write,
)

SNES_DB = "Nintendo - Super Nintendo Entertainment System.lpl"


def local(text, fmt="%Y-%m-%d %H:%M:%S"):
    return datetime.strptime(text, fmt).timestamp()


class TempCase(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()


# -- RetroArch ---------------------------------------------------------------
class RetroArchReaderTests(TempCase):
    def test_cfg_values_are_read_and_a_missing_file_is_empty(self):
        cfg = write(
            self.tmp / "retroarch.cfg",
            'playlist_directory = "~/lists"\nnot a line\nruntime_log_directory = "default"\n',
        )
        values = retroarch.read_cfg(cfg)
        self.assertEqual(values["playlist_directory"], "~/lists")
        self.assertEqual(values["runtime_log_directory"], "default")
        self.assertEqual(retroarch.read_cfg(self.tmp / "missing.cfg"), {})

    def test_cfg_dir_reads_default_and_empty_as_none(self):
        self.assertIsNone(retroarch.cfg_dir(""))
        self.assertIsNone(retroarch.cfg_dir(None))
        self.assertIsNone(retroarch.cfg_dir("default"))
        self.assertEqual(retroarch.cfg_dir("/x/y"), Path("/x/y"))

    def test_consoles_come_from_the_db_name_and_the_core(self):
        self.assertEqual(retroarch.consoles_for_db_name(SNES_DB), ("SFC",))
        self.assertEqual(retroarch.consoles_for_db_name("Nintendo - Game Boy"), ("GB",))
        self.assertEqual(retroarch.consoles_for_db_name(None), ())
        self.assertEqual(retroarch.consoles_for_core("Snes9x"), ("SFC",))
        self.assertIn("MD", retroarch.consoles_for_core("Genesis Plus GX"))
        self.assertEqual(retroarch.consoles_for_core("Some Core Nobody Ships"), ())

    def test_runtime_and_times_parse_or_read_as_zero(self):
        self.assertEqual(retroarch.parse_runtime("123:04:05"), 123 * 3600 + 245)
        self.assertEqual(retroarch.parse_runtime("0:00:07"), 7)
        self.assertEqual(retroarch.parse_runtime("soon"), 0)
        self.assertEqual(retroarch.parse_runtime(None), 0)
        self.assertEqual(
            retroarch.parse_local_time("2024-05-06 07:08:09", retroarch.LAST_PLAYED_FORMAT),
            local("2024-05-06 07:08:09"),
        )
        self.assertEqual(retroarch.parse_local_time("0000-00-00 00:00:00", "%Y-%m-%d %H:%M:%S"), 0.0)

    def test_a_runtime_log_from_1_22_has_a_play_count(self):
        log = runtime_log(self.tmp / "Game.lrtl", "2:00:00", "2024-05-06 07:08:09", play_count=7)
        self.assertEqual(
            retroarch.read_runtime_log(log), (7200, 7, local("2024-05-06 07:08:09"))
        )

    def test_a_runtime_log_from_before_1_22_has_none(self):
        log = runtime_log(self.tmp / "Game.lrtl", "0:30:00")
        self.assertEqual(retroarch.read_runtime_log(log)[:2], (1800, 0))

    def test_a_broken_runtime_log_gives_nothing(self):
        self.assertIsNone(retroarch.read_runtime_log(self.tmp / "missing.lrtl"))
        self.assertIsNone(retroarch.read_runtime_log(write(self.tmp / "a.lrtl", "{nope")))
        self.assertIsNone(retroarch.read_runtime_log(write(self.tmp / "b.lrtl", "[1]")))
        odd = write(self.tmp / "c.lrtl", json.dumps({"runtime": "1:00:00", "play_count": "x"}))
        self.assertEqual(retroarch.read_runtime_log(odd), (3600, 0, 0.0))

    def test_a_content_path_in_an_archive_is_named_after_the_file_inside(self):
        self.assertEqual(
            retroarch.split_content_path("/r/snes/a.zip#Game (USA).sfc"),
            ("/r/snes/a.zip", "Game (USA)"),
        )
        self.assertEqual(retroarch.split_content_path("/r/snes/b.sfc"), ("/r/snes/b.sfc", "b"))
        self.assertEqual(retroarch.split_content_path("C:\\roms\\c.gb"), ("C:\\roms\\c.gb", "c"))

    def test_a_hash_outside_an_archive_delimiter_is_part_of_the_name(self):
        # Issue 1440: only the "#" right after an archive extension splits.
        self.assertEqual(
            retroarch.split_content_path("/r/snes/Game #2 (USA).sfc"),
            ("/r/snes/Game #2 (USA).sfc", "Game #2 (USA)"),
        )
        self.assertEqual(
            retroarch.split_content_path("/r/My #1 games/a.zip#Game.sfc"),
            ("/r/My #1 games/a.zip", "Game"),
        )
        self.assertEqual(
            retroarch.split_content_path("/r/x/B.ZIP#Inner #3.sfc"),
            ("/r/x/B.ZIP", "Inner #3"),
        )
        self.assertEqual(retroarch.split_content_path("/r/x/c.7z#d.gb"), ("/r/x/c.7z", "d"))
        self.assertEqual(retroarch.split_content_path("/r/x/e.zip#"), ("/r/x/e.zip", "e"))
        self.assertEqual(retroarch.split_content_path("/r/x/f.zip.sfc"), ("/r/x/f.zip.sfc", "f.zip"))

    def test_a_playlist_gives_paths_crcs_and_consoles(self):
        lpl = playlist(
            self.tmp / "Nintendo - Game Boy.lpl",
            [
                {"path": "/r/gb/a.gb", "crc32": "deadbeef|crc"},
                {"path": "/r/snes/b.zip#B.sfc", "crc32": "SLUS-1234|serial", "db_name": SNES_DB},
                {"path": "/r/gb/c.gb", "crc32": "DETECT", "db_name": ""},
            ],
        )
        items = retroarch.read_playlist(lpl)
        self.assertEqual(items[0], {"path": "/r/gb/a.gb", "name": "a", "crc32": "DEADBEEF", "consoles": ("GB",)})
        self.assertEqual(items[1]["path"], "/r/snes/b.zip")
        self.assertEqual(items[1]["name"], "B")
        self.assertIsNone(items[1]["crc32"])
        self.assertEqual(items[1]["consoles"], ("SFC",))
        # No db_name of its own: the playlist's name says the console.
        self.assertEqual(items[2]["consoles"], ("GB",))

    def test_a_playlist_that_is_not_json_or_has_odd_items_gives_what_it_can(self):
        self.assertEqual(retroarch.read_playlist(self.tmp / "missing.lpl"), [])
        self.assertEqual(retroarch.read_playlist(write(self.tmp / "old.lpl", "/r/a.gb\nA\n")), [])
        self.assertEqual(retroarch.read_playlist(write(self.tmp / "x.lpl", '{"items": 3}')), [])
        odd = write(
            self.tmp / "y.lpl",
            json.dumps({"items": [1, {"label": "no path"}, {"path": "/r/a.zip#"}, {"path": "/"}]}),
        )
        self.assertEqual([item["name"] for item in retroarch.read_playlist(odd)], ["a"])


class RetroArchCollectTests(TempCase):
    def _setup(self, favorites=True):
        lists = self.tmp / "playlists"
        playlist(lists / SNES_DB, [{"path": "/r/snes/Game.sfc", "crc32": "12345678|crc"}])
        playlist(lists / "builtin" / "content_history.lpl", [{"path": "/r/gb/Pocket.gb", "db_name": "Nintendo - Game Boy.lpl"}])
        fav = None
        if favorites:
            fav = playlist(
                lists / "builtin" / "content_favorites.lpl",
                [{"path": "/r/snes/Game.sfc", "db_name": SNES_DB}],
            )
        return sources.RetroArchSetup(self.tmp, lists, lists / "logs", fav)

    def test_logs_are_tied_to_the_playlist_entry_with_the_same_name(self):
        setup = self._setup()
        logs = setup.logs
        runtime_log(logs / "Snes9x" / "Game.lrtl", "1:00:00", "2024-01-01 10:00:00", 3)
        runtime_log(logs / "bsnes" / "Game.lrtl", "0:30:00", "2024-02-01 10:00:00", 1)
        entries = setup.collect()
        played = [e for e in entries if e.play_seconds]
        self.assertEqual(len(played), 1)
        game = played[0]
        self.assertEqual(game.source, SOURCE_RETROARCH)
        self.assertEqual(game.path, "/r/snes/Game.sfc")
        self.assertEqual(game.crc32, "12345678")
        self.assertEqual(game.consoles, ("SFC",))
        # Two cores: the times add up.
        self.assertEqual(game.play_seconds, 5400)
        self.assertEqual(game.play_count, 4)
        self.assertEqual(game.last_played, local("2024-02-01 10:00:00"))
        self.assertEqual(game.label, "Game.sfc")
        favorite = [e for e in entries if e.favorite]
        self.assertEqual([e.path for e in favorite], ["/r/snes/Game.sfc"])

    def test_a_hash_in_a_path_keeps_the_log_and_the_favorite_tied_to_it(self):
        # Issue 1440: "Game #2.sfc" was read as the file "Game " named "2".
        lists = self.tmp / "playlists"
        path = "/r/My #1 games/Game #2 (USA).sfc"
        playlist(lists / SNES_DB, [{"path": path, "crc32": "12345678|crc"}])
        fav = playlist(lists / "builtin" / "content_favorites.lpl", [{"path": path, "db_name": SNES_DB}])
        setup = sources.RetroArchSetup(self.tmp, lists, lists / "logs", fav)
        runtime_log(setup.logs / "Game #2 (USA).lrtl", "0:20:00")
        played, favorite = setup.collect()
        self.assertEqual((played.path, played.consoles, played.crc32), (path, ("SFC",), "12345678"))
        self.assertEqual(played.label, "Game #2 (USA).sfc")
        self.assertEqual((favorite.path, favorite.name, favorite.favorite), (path, "Game #2 (USA)", True))

    def test_the_aggregate_log_counts_the_same_sessions_so_the_larger_wins(self):
        setup = self._setup(favorites=False)
        runtime_log(setup.logs / "Snes9x" / "Game.lrtl", "1:00:00", play_count=2)
        runtime_log(setup.logs / "Game.lrtl", "1:30:00", play_count=1)
        (game,) = setup.collect()
        self.assertEqual((game.play_seconds, game.play_count), (5400, 2))

    def test_a_log_with_no_playlist_entry_keeps_its_name_and_core(self):
        setup = self._setup(favorites=False)
        runtime_log(setup.logs / "Gambatte" / "Lonely.lrtl", "0:10:00")
        write(setup.logs / "Gambatte" / "broken.lrtl", "{")
        write(setup.logs / "notes.txt", "x")
        (game,) = setup.collect()
        self.assertIsNone(game.path)
        self.assertEqual(game.name, "Lonely")
        self.assertEqual(game.label, "Lonely")
        self.assertEqual(game.consoles, ("GB", "GBC"))

    def test_a_name_in_two_playlists_with_other_paths_is_not_guessed(self):
        setup = self._setup(favorites=False)
        playlist(setup.playlists / "Nintendo - Game Boy.lpl", [{"path": "/r/gb/Game.gb"}])
        runtime_log(setup.logs / "Game.lrtl", "0:10:00")
        (game,) = setup.collect()
        self.assertIsNone(game.path)
        # The core narrows it down to the one entry of its console.
        runtime_log(setup.logs / "Snes9x" / "Game.lrtl", "0:20:00")
        paths = sorted(str(e.path) for e in setup.collect())
        self.assertEqual(paths, ["/r/snes/Game.sfc", "None"])

    def test_missing_folders_give_nothing(self):
        setup = sources.RetroArchSetup(self.tmp, None, self.tmp / "nope", None)
        self.assertEqual(setup.collect(), [])
        self.assertEqual(retroarch._runtime_logs(None), [])


# -- ES-DE -------------------------------------------------------------------
class EsdeReaderTests(TempCase):
    def test_settings_are_read_without_a_root_element(self):
        path = es_settings(self.tmp / "es_settings.xml", ROMDirectory="/games", MediaDirectory="")
        values = esde.read_settings(path)
        self.assertEqual(values["ROMDirectory"], "/games")
        self.assertEqual(values["MediaDirectory"], "")
        bare = write(self.tmp / "bare.xml", '<string name="A" value="b" /><string value="no name" />')
        self.assertEqual(esde.read_settings(bare), {"A": "b"})
        self.assertEqual(esde.read_settings(self.tmp / "missing.xml"), {})
        self.assertEqual(esde.read_settings(write(self.tmp / "bad.xml", "<a")), {})

    def test_ratings_become_stars(self):
        self.assertEqual(esde.stars("1"), "5")
        self.assertEqual(esde.stars("0.5"), "3")
        self.assertEqual(esde.stars("0.1"), "1")
        self.assertEqual(esde.stars("0.8"), "4")
        self.assertEqual(esde.stars("7"), "5")
        for unrated in ("0", "-1", "nan", "inf", "", None, "x"):
            self.assertEqual(esde.stars(unrated), "", unrated)

    def test_release_dates(self):
        self.assertEqual(esde.release_date("19950311T000000"), "1995-03-11")
        self.assertEqual(esde.release_date("19950000T000000"), "1995")
        self.assertEqual(esde.release_date("19950300T000000"), "1995-03")
        for bad in ("", None, "0000", "00000000T000000", "1995"):
            self.assertEqual(esde.release_date(bad), "", bad)

    def test_a_gamelist_gives_every_field_it_has(self):
        media = self.tmp / "media"
        # Absolute on every platform: "/abs/..." has no drive on Windows.
        absolute = str(self.tmp / "abs" / "Other.sfc")
        write(media / "snes" / "covers" / "sub" / "Game.png", "x")
        path = gamelist(
            self.tmp / "gamelists" / "snes" / "gamelist.xml",
            [
                {
                    "path": "./sub/Game.zip",
                    "name": "The Game",
                    "desc": "A description.",
                    "rating": "0.8",
                    "releasedate": "19950311T000000",
                    "developer": "Dev",
                    "publisher": "Pub",
                    "genre": "Action",
                    "players": "1-2",
                    "favorite": "true",
                    "playcount": "4",
                    "lastplayed": "20240102T030405",
                    "playtime": "3600",
                },
                {"path": absolute, "playcount": "bad"},
                {"path": "relative/no-dot.sfc"},
                {"name": "no path"},
            ],
        )
        game, other = esde.read_gamelist(path, "snes", rom_dir=self.tmp / "ROMs", media_dir=media)
        self.assertEqual(game.source, SOURCE_ESDE)
        self.assertEqual(game.name, "Game")
        self.assertEqual(game.label, "Game.zip")
        self.assertEqual(game.relative, "sub/Game.zip")
        self.assertEqual(game.path, str(self.tmp / "ROMs" / "snes" / "sub" / "Game.zip"))
        self.assertEqual(game.consoles, ("SFC",))
        self.assertEqual(game.system, "snes")
        self.assertEqual(game.rating, "4")
        self.assertTrue(game.favorite)
        self.assertEqual((game.play_count, game.play_seconds), (4, 3600.0))
        self.assertEqual(game.last_played, local("20240102T030405", esde.DATE_FORMAT))
        self.assertEqual(
            game.fields,
            {"developer": "Dev", "publisher": "Pub", "genre": "Action", "players": "1-2", "release_date": "1995-03-11"},
        )
        self.assertEqual(game.cover, str(media / "snes" / "covers" / "sub" / "Game.png"))
        self.assertEqual(other.path, absolute)
        self.assertIsNone(other.relative)
        self.assertEqual(other.play_count, 0)
        self.assertFalse(other.has_data())

    def test_names_fill_titles_only_when_switched_on(self):
        path = gamelist(self.tmp / "gamelist.xml", [{"path": "./a.sfc", "name": "Alpha"}])
        (game,) = esde.read_gamelist(path, "snes")
        self.assertNotIn("title", game.fields)
        self.assertIsNone(game.path)
        with mock.patch.object(esde, "IMPORT_NAMES", True):
            (game,) = esde.read_gamelist(path, "snes")
        self.assertEqual(game.fields["title"], "Alpha")

    def test_an_unknown_system_and_a_broken_file(self):
        path = gamelist(self.tmp / "gamelist.xml", [{"path": "./a.bin"}])
        (game,) = esde.read_gamelist(path, "toaster")
        self.assertEqual(game.consoles, ())
        self.assertEqual(esde.read_gamelist(self.tmp / "missing.xml", "snes"), [])
        self.assertEqual(esde.read_gamelist(write(self.tmp / "bad.xml", "<gameList>"), "snes"), [])

    def test_a_gamelist_with_a_byte_order_mark(self):
        path = gamelist(self.tmp / "gamelist.xml", [{"path": "./a.sfc", "favorite": "true"}])
        path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())
        (game,) = esde.read_gamelist(path, "snes")
        self.assertTrue(game.favorite)

    def test_a_gamelist_with_entities_is_not_read(self):
        # No DOCTYPE fits inside the wrapping root: no entity is expanded.
        path = write(
            self.tmp / "gamelist.xml",
            '<?xml version="1.0"?>\n<!DOCTYPE g [<!ENTITY x "xx">]>\n'
            "<gameList><game><path>./a.sfc</path><name>&x;</name></game></gameList>",
        )
        self.assertEqual(esde.read_gamelist(path, "snes"), [])

    def test_a_cover_outside_the_covers_folder_is_not_taken(self):
        media = self.tmp / "media"
        (media / "gb" / "covers").mkdir(parents=True)
        write(self.tmp / "secret.png", "x")
        self.assertIsNone(esde.find_cover(media, "gb", "../../../secret.gb", "secret"))

    def test_covers_are_found_by_relative_path_or_name(self):
        media = self.tmp / "media"
        write(media / "gb" / "covers" / "Alone.jpg", "x")
        self.assertEqual(esde.find_cover(media, "gb", None, "Alone"), str(media / "gb" / "covers" / "Alone.jpg"))
        self.assertIsNone(esde.find_cover(media, "gb", "Other.gb", "Other"))
        self.assertIsNone(esde.find_cover(None, "gb", "Alone.gb", "Alone"))

    def test_collect_reads_every_system_folder(self):
        gamelists = self.tmp / "gamelists"
        gamelist(gamelists / "snes" / "gamelist.xml", [{"path": "./a.sfc", "favorite": "true"}])
        gamelist(gamelists / "gb" / "gamelist.xml", [{"path": "./b.gb"}])
        (gamelists / "empty").mkdir()
        write(gamelists / "stray.txt", "x")
        setup = sources.EsdeSetup(self.tmp, gamelists)
        self.assertEqual(sorted(e.name for e in setup.collect()), ["a", "b"])
        self.assertEqual(sources.EsdeSetup(self.tmp, self.tmp / "nope").collect(), [])


# -- Finding setups ----------------------------------------------------------
class SourcesTests(TempCase):
    def test_retroarch_with_its_defaults(self):
        root = self.tmp / "retroarch"
        playlist(root / "playlists" / "builtin" / "content_favorites.lpl", [])
        (root / "playlists" / "logs").mkdir()
        setup = sources.retroarch_setup(root)
        self.assertEqual(setup.playlists, root / "playlists")
        self.assertEqual(setup.logs, root / "playlists" / "logs")
        self.assertEqual(setup.favorites, root / "playlists" / "builtin" / "content_favorites.lpl")
        self.assertEqual(setup.kind, "retroarch")

    def test_retroarch_folders_moved_in_its_config(self):
        root = self.tmp / "retroarch"
        lists, logs = self.tmp / "lists", self.tmp / "times"
        lists.mkdir()
        logs.mkdir()
        fav = playlist(self.tmp / "fav.lpl", [])
        write(
            root / "retroarch.cfg",
            f'playlist_directory = "{lists}"\nruntime_log_directory = "{logs}"\n'
            f'content_favorites_path = "{fav}"\n',
        )
        setup = sources.retroarch_setup(root)
        self.assertEqual((setup.playlists, setup.logs, setup.favorites), (lists, logs, fav))

    def test_retroarch_folders_in_its_config_that_are_not_there(self):
        # ":/playlists" is relative to RetroArch's own app folder (macOS,
        # Steam); a moved setup leaves stale paths. The defaults still count.
        root = self.tmp / "retroarch"
        (root / "playlists" / "logs").mkdir(parents=True)
        write(
            root / "retroarch.cfg",
            f'playlist_directory = ":/playlists"\nruntime_log_directory = "{self.tmp / "gone"}"\n',
        )
        setup = sources.retroarch_setup(root)
        self.assertEqual((setup.playlists, setup.logs), (root / "playlists", root / "playlists" / "logs"))

    def test_retroarch_legacy_favorites_and_no_logs(self):
        root = self.tmp / "retroarch"
        (root / "playlists").mkdir(parents=True)
        legacy = playlist(root / "content_favorites.lpl", [])
        write(root / "retroarch.cfg", 'content_favorites_path = "default"\n')
        setup = sources.retroarch_setup(root)
        self.assertIsNone(setup.logs)
        self.assertEqual(setup.favorites, legacy)

    def test_retroarch_with_only_logs_moved_and_without_anything(self):
        root = self.tmp / "retroarch"
        logs = self.tmp / "times"
        logs.mkdir()
        write(root / "retroarch.cfg", f'runtime_log_directory = "{logs}"\n')
        setup = sources.retroarch_setup(root)
        self.assertIsNone(setup.playlists)
        self.assertEqual(setup.logs, logs)
        self.assertIsNone(setup.favorites)
        self.assertIsNone(sources.retroarch_setup(self.tmp / "empty"))

    def test_esde_with_settings(self):
        root = self.tmp / "ES-DE"
        (root / "gamelists").mkdir(parents=True)
        roms, media = self.tmp / "games", self.tmp / "media"
        roms.mkdir()
        media.mkdir()
        es_settings(root / "settings" / "es_settings.xml", ROMDirectory=str(roms), MediaDirectory=str(media))
        setup = sources.esde_setup(root, home=self.tmp)
        self.assertEqual((setup.roms, setup.media, setup.kind), (roms, media, "esde"))

    def test_esde_defaults_and_espath(self):
        root = self.tmp / ".emulationstation"
        (root / "gamelists").mkdir(parents=True)
        (root / "downloaded_media").mkdir()
        (self.tmp / "ROMs").mkdir()
        es_settings(root / "es_settings.xml", ROMDirectory="%ESPATH%/roms")
        setup = sources.esde_setup(root, home=self.tmp)
        self.assertEqual(setup.roms, self.tmp / "ROMs")
        self.assertEqual(setup.media, root / "downloaded_media")
        self.assertIsNone(sources.esde_setup(self.tmp / "nothing"))

    def test_esde_without_settings_uses_the_real_home(self):
        root = self.tmp / "ES-DE"
        (root / "gamelists").mkdir(parents=True)
        with mock.patch.object(Path, "home", return_value=self.tmp):
            setup = sources.esde_setup(root)
        self.assertIsNone(setup.roms)
        self.assertIsNone(setup.media)

    def test_a_picked_folder_of_each_kind(self):
        esde_root = self.tmp / "es"
        (esde_root / "gamelists").mkdir(parents=True)
        self.assertEqual(sources.setup_from_folder(esde_root, home=self.tmp).kind, "esde")
        cfg_root = self.tmp / "ra"
        (cfg_root / "playlists").mkdir(parents=True)
        self.assertEqual(sources.setup_from_folder(cfg_root).playlists, cfg_root / "playlists")
        lists = self.tmp / "lists"
        playlist(lists / "Nintendo - Game Boy.lpl", [])
        self.assertEqual(sources.setup_from_folder(lists).playlists, lists)
        logs_only = self.tmp / "only"
        (logs_only / "logs").mkdir(parents=True)
        self.assertEqual(sources.setup_from_folder(logs_only).logs, logs_only / "logs")
        self.assertIsNone(sources.setup_from_folder(self.tmp / "ra" / "playlists"))

    def test_find_setups_looks_in_the_usual_places_once_each(self):
        home = self.tmp
        (home / ".config" / "retroarch" / "playlists").mkdir(parents=True)
        (home / sources.RETROARCH_FLATPAK / "playlists").mkdir(parents=True)
        (home / "ES-DE" / "gamelists").mkdir(parents=True)
        found = sources.find_setups(home=home, env={"ESDE_APPDATA_DIR": str(home / "ES-DE")}, macos=False)
        self.assertEqual(
            [s.root for s in found],
            [home / ".config" / "retroarch", home / sources.RETROARCH_FLATPAK, home / "ES-DE"],
        )

    def test_find_setups_on_macos_and_with_xdg(self):
        home = self.tmp
        support = home / sources.MACOS_SUPPORT
        write(support / "config" / "retroarch.cfg", "")
        (home / sources.MACOS_DOCUMENTS / "playlists").mkdir(parents=True)
        (home / "xdg" / "retroarch" / "playlists").mkdir(parents=True)
        found = sources.find_setups(home=home, env={"XDG_CONFIG_HOME": str(home / "xdg")}, macos=True)
        self.assertEqual(found[0].root, home / "xdg" / "retroarch")
        self.assertEqual(found[1].playlists, home / sources.MACOS_DOCUMENTS / "playlists")

    def test_find_setups_inside_a_flatpak_still_finds_the_native_retroarch(self):
        home = self.tmp
        (home / ".config" / "retroarch" / "playlists").mkdir(parents=True)
        sandbox = home / ".var" / "app" / "io.github.x.OpenEmux" / "config"
        found = sources.find_setups(home=home, env={"XDG_CONFIG_HOME": str(sandbox)}, macos=False)
        self.assertEqual([s.root for s in found], [home / ".config" / "retroarch"])

    def test_find_setups_with_the_real_defaults(self):
        with mock.patch.object(Path, "home", return_value=self.tmp), mock.patch.dict(
            os.environ, {"XDG_CONFIG_HOME": str(self.tmp / "none")}, clear=False
        ):
            os.environ.pop("ESDE_APPDATA_DIR", None)
            self.assertEqual(sources.find_setups(macos=False), [])


# -- Matching ----------------------------------------------------------------
def game(roms, console_dir, rel, console, name=None):
    path = str(Path(roms) / console_dir / rel)
    return {"path": path, "console": console, "name": name or Path(rel).stem}


class MatchingTests(TempCase):
    def setUp(self):
        super().setUp()
        self.roms = self.tmp / "roms"
        self.games = [
            game(self.roms, "snes", "Game.sfc", "SFC"),
            game(self.roms, "snes", "sub/Deep.sfc", "SFC"),
            game(self.roms, "snes", "Zipped.zip", "SFC", name="Inner"),
            game(self.roms, "gb", "Tetris.gb", "GB"),
            game(self.roms, "gb", "other/Tetris.gb", "GB"),
            game(self.roms, "gbc", "Color.gbc", "GBC"),
            {"path": "/elsewhere/Loose.sfc", "console": "SFC", "name": "Loose"},
        ]
        self.crcs = {}
        self.index = matching.LibraryIndex(self.games, self.roms, crc=self._crc)

    def _crc(self, path, console):
        value = self.crcs.get(path)
        if isinstance(value, Exception):
            raise value
        return value

    def entry(self, name, **kwargs):
        return Entry(source="x", name=name, label=name, **kwargs)

    def test_the_same_path_wins_whatever_the_console_says(self):
        found, reason = self.index.match(self.entry("x", path=self.games[0]["path"], consoles=("GB",)))
        self.assertEqual((found, reason), (self.games[0], None))
        self.assertEqual(len(self.index), 7)

    def test_a_path_not_in_the_library_falls_back_to_the_name(self):
        found, _ = self.index.match(self.entry("Game", path="/old/snes/Game.sfc", consoles=("SFC",)))
        self.assertEqual(found, self.games[0])

    def test_the_path_below_the_console_folder(self):
        found, _ = self.index.match(self.entry("Deep", relative="sub/Deep.sfc", consoles=("SFC",)))
        self.assertEqual(found, self.games[1])

    def test_the_name_within_the_console_and_the_name_inside_a_zip(self):
        found, _ = self.index.match(self.entry("game", consoles=("SFC",)))
        self.assertEqual(found, self.games[0])
        found, _ = self.index.match(self.entry("Inner", consoles=("SFC",)))
        self.assertEqual(found, self.games[2])
        found, _ = self.index.match(self.entry("Color"))
        self.assertEqual(found, self.games[5])

    def test_two_games_with_the_name_are_ambiguous(self):
        self.assertEqual(self.index.match(self.entry("Tetris", consoles=("GB",))), (None, "ambiguous"))
        self.assertEqual(
            self.index.match(self.entry("Tetris", relative="x/Tetris.gb", consoles=("GB",))),
            (None, "ambiguous"),
        )

    def test_a_relative_path_can_be_ambiguous_and_still_match_by_name(self):
        index = matching.LibraryIndex(
            [game(self.roms, "snes", "a/X.sfc", "SFC"), game(self.roms, "sfc", "a/X.sfc", "SFC")],
            self.roms,
        )
        self.assertEqual(index.match(self.entry("X", relative="a/X.sfc", consoles=("SFC",))), (None, "ambiguous"))

    def test_an_unknown_system_and_nothing_found(self):
        self.assertEqual(self.index.match(self.entry("Game", system="toaster")), (None, "unknown_system"))
        self.assertEqual(self.index.match(self.entry("Nope", consoles=("SFC",))), (None, "not_found"))

    def test_crc32_matches_unclaimed_games_of_the_console_hashing_each_once(self):
        self.crcs = {self.games[0]["path"]: "AAAAAAAA", self.games[1]["path"]: "BBBBBBBB"}
        self.crcs[self.games[2]["path"]] = OSError("unreadable")
        renamed = self.entry("Renamed", crc32="BBBBBBBB", consoles=("SFC",))
        self.assertEqual(self.index.match(renamed, use_crc=False), (None, "not_found"))
        self.assertEqual(self.index.match(renamed), (self.games[1], None))
        with mock.patch.object(self, "_crc", side_effect=AssertionError("hashed twice")):
            self.assertEqual(self.index.match(renamed), (self.games[1], None))
        claimed = {self.games[1]["path"]}
        self.assertEqual(self.index.match(renamed, claimed=claimed), (None, "not_found"))

    def test_crc32_without_a_console_hashes_nothing(self):
        # Every ROM in the library would be read in full to hash it.
        self.crcs = {self.games[3]["path"]: "CCCCCCCC"}
        with mock.patch.object(self, "_crc", side_effect=AssertionError("hashed")):
            self.assertEqual(self.index.match(self.entry("Gone", crc32="CCCCCCCC")), (None, "not_found"))

    def test_the_default_crc_reader_hashes_the_file(self):
        rom = write(self.roms / "gb" / "Real.gb", "rom bytes")
        index = matching.LibraryIndex([{"path": str(rom), "console": "GB", "name": "Real"}], self.roms)
        import zlib

        crc = format(zlib.crc32(b"rom bytes") & 0xFFFFFFFF, "08X")
        found, _ = index.match(self.entry("Other", crc32=crc, consoles=("GB",)))
        self.assertEqual(found["path"], str(rom))


# -- Plan, apply, undo ---------------------------------------------------------
class FakePlaylists:
    def __init__(self, games=(), favorites=()):
        self.games = list(games)
        self.favorites = set(favorites)

    def playlist_exists(self, console):
        return any(g["console"] == console for g in self.games)

    def load_playlist(self, console):
        return [g for g in self.games if g["console"] == console]

    def list_favorite_paths(self):
        return sorted(self.favorites)

    def set_favorites(self, paths, favorite):
        paths = set(paths)
        changed = (paths - self.favorites) if favorite else (paths & self.favorites)
        if favorite:
            self.favorites |= changed
        else:
            self.favorites -= changed
        return len(changed)


class FakeSetup:
    def __init__(self, entries):
        self.entries = entries

    def collect(self):
        return list(self.entries)


class PlanTests(TempCase):
    def setUp(self):
        super().setUp()
        self.roms = self.tmp / "roms"
        self.g1 = game(self.roms, "snes", "Game.sfc", "SFC")
        self.g2 = game(self.roms, "gb", "Pocket.gb", "GB")
        self.g3 = game(self.roms, "gb", "Quiet.gb", "GB")
        self.playlists = FakePlaylists([self.g1, self.g2, self.g3])
        self.history = PlayHistory(self.tmp / "play_history.json")
        self.metadata = MetadataStore(self.tmp / "game_metadata.json")
        self.covers = set()

    def entry(self, name, **kwargs):
        kwargs.setdefault("consoles", ("SFC",) if name == "Game" else ("GB",))
        return Entry(source="x", name=name, label=name, **kwargs)

    def build(self, entries, crc=None):
        return plan.build_plan(
            entries,
            plan.library_games(self.playlists),
            self.roms,
            self.history,
            self.metadata,
            self.playlists.favorites,
            lambda g: g["path"] in self.covers,
            crc=crc,
        )

    def test_library_games_and_collected_entries(self):
        self.assertEqual(len(plan.library_games(self.playlists)), 3)
        setup = FakeSetup([self.entry("Game", favorite=True), self.entry("Empty")])
        self.assertEqual([e.name for e in plan.collect_entries([setup])], ["Game"])

    def test_the_plan_merges_every_source_and_never_overwrites(self):
        self.history.update_many({self.g1["path"]: {"play_seconds": 7200, "play_count": 9, "last_played": 50}})
        self.metadata.set_fields(self.g1["path"], {"developer": "Mine", "rating": "2"})
        cover = write(self.tmp / "cover.png", "x")
        entries = [
            self.entry("Game", play_seconds=3600, play_count=12, last_played=100, rating="5",
                       fields={"developer": "Theirs", "genre": "RPG"}, cover=str(cover)),
            self.entry("Game", play_seconds=5000, favorite=True, fields={"genre": "Later"}),
            self.entry("Pocket", play_seconds=60, rating="nope", fields={"players": "  "}),
            self.entry("Nobody"),
        ]
        result = self.build(entries)
        self.assertEqual((result.found, result.matched), (3, 2))
        self.assertEqual([(e.name, r) for e, r in result.unmatched], [("Nobody", "not_found")])
        first, second = result.changes
        self.assertEqual(first.game, self.g2)
        self.assertEqual(first.play, {"play_seconds": 60})
        self.assertEqual(first.fields, {})
        self.assertEqual(second.game, self.g1)
        # Larger play time and count, latest date; the user's 7200 s stays.
        self.assertEqual(second.play, {"play_count": 12, "last_played": 100})
        self.assertEqual(second.fields, {"genre": "RPG"})
        self.assertTrue(second.favorite)
        self.assertEqual(second.cover, str(cover))
        self.assertEqual(result.count(plan.KIND_PLAY), 2)
        self.assertEqual(result.count(plan.KIND_FAVORITES), 1)
        self.assertEqual(result.count(plan.KIND_INFO), 1)
        self.assertEqual(result.count(plan.KIND_COVERS), 1)
        self.assertTrue(result.has_changes())
        self.assertFalse(result.has_changes(kinds=()))

    def test_nothing_new_is_no_change(self):
        self.playlists.favorites.add(self.g1["path"])
        self.covers.add(self.g1["path"])
        result = self.build([self.entry("Game", favorite=True, cover="/c.png")])
        self.assertEqual(result.changes, [])
        self.assertEqual(result.matched, 1)

    def test_crc32_is_a_second_pass_over_what_names_left(self):
        crcs = {self.g2["path"]: "AAAAAAAA", self.g3["path"]: "BBBBBBBB"}
        entries = [
            self.entry("Renamed", crc32="AAAAAAAA", play_seconds=10),
            self.entry("Pocket", play_seconds=20),
            self.entry("Lost", crc32="FFFFFFFF", play_seconds=30),
            self.entry("Hushed", crc32="BBBBBBBB", play_seconds=40),
        ]
        result = self.build(entries, crc=lambda path, console: crcs.get(path))
        played = {c.game["path"]: c.play["play_seconds"] for c in result.changes}
        # "Renamed" hashes to Pocket, but Pocket was already claimed by name.
        self.assertEqual(played, {self.g2["path"]: 20, self.g3["path"]: 40})
        self.assertEqual(sorted(e.name for e, _ in result.unmatched), ["Lost", "Renamed"])

    def test_the_default_crc_reader_is_used_without_one(self):
        with mock.patch.object(matching, "_rom_crc", return_value=None) as reader:
            result = plan.build_plan(
                [self.entry("Renamed", crc32="AAAAAAAA", play_seconds=1)],
                plan.library_games(self.playlists), self.roms, self.history,
                self.metadata, set(), lambda g: False,
            )
        self.assertEqual(result.matched, 0)
        self.assertTrue(reader.called)

    def _apply(self, result, kinds=plan.KINDS, save_art=None, has_cover=None):
        def save(roms, console, name, source):
            target = Path(roms) / console / "covers" / f"{name}.png"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(PNG)
            return target

        return plan.apply_plan(
            result, kinds, self.history, self.metadata, self.playlists, self.roms,
            save_art=save_art or save, has_cover=has_cover,
        )

    def test_apply_writes_each_kind_and_undo_reverts_it(self):
        self.history.update_many({self.g1["path"]: {"play_seconds": 10, "play_count": 1, "last_played": 5}})
        result = self.build([
            self.entry("Game", play_seconds=100, play_count=2, last_played=50, favorite=True,
                       fields={"genre": "RPG"}, rating="4", cover="/c.png"),
            self.entry("Pocket", play_seconds=30, favorite=True),
        ])
        journal = self._apply(result)
        self.assertEqual(self.history.entry(self.g1["path"])["play_seconds"], 100)
        self.assertEqual(self.metadata.value(self.g1["path"], "rating"), "4")
        self.assertEqual(self.playlists.favorites, {self.g1["path"], self.g2["path"]})
        cover = Path(journal["covers"][0])
        self.assertTrue(cover.exists())
        self.assertEqual(
            plan.journal_counts(journal),
            {"play": 2, "favorites": 2, "info": 1, "covers": 1},
        )
        # Saved and read back, as the Settings row does after a restart.
        journal_file = self.tmp / plan.JOURNAL_FILENAME
        plan.save_journal(journal_file, journal)
        journal = plan.load_journal(journal_file)
        # Played again and edited since: those values stay.
        self.history.update_many({self.g2["path"]: {"play_seconds": 99}})
        self.metadata.update_many({self.g1["path"]: {"genre": "Edited"}})
        plan.undo(journal, self.history, self.metadata, self.playlists)
        self.assertEqual(self.history.entry(self.g1["path"]), {"last_played": 5, "play_count": 1, "play_seconds": 10})
        self.assertEqual(self.history.entry(self.g2["path"])["play_seconds"], 99)
        self.assertEqual(self.metadata.value(self.g1["path"], "rating"), "")
        self.assertEqual(self.metadata.value(self.g1["path"], "genre"), "Edited")
        self.assertEqual(self.playlists.favorites, set())
        self.assertFalse(cover.exists())

    def test_apply_merges_again_with_what_changed_since_the_preview(self):
        result = self.build([
            self.entry("Game", play_seconds=100, play_count=2, last_played=50, favorite=True,
                       cover="/c.png"),
            self.entry("Pocket", play_seconds=30, play_count=1),
        ])
        # Between the preview and "Import": Game played longer, Pocket
        # favorited and given a cover by hand.
        self.history.update_many({
            self.g1["path"]: {"play_seconds": 500, "play_count": 1, "last_played": 90},
            self.g2["path"]: {"play_seconds": 30, "play_count": 1},
        })
        self.playlists.favorites.add(self.g1["path"])
        journal = self._apply(result, has_cover=lambda g: g["path"] == self.g1["path"])
        self.assertEqual(self.history.entry(self.g1["path"]),
                         {"last_played": 90, "play_count": 2, "play_seconds": 500})
        self.assertEqual(journal["play"], {self.g1["path"]: {"play_count": [1, 2]}})
        self.assertEqual(journal["favorites"], [])
        self.assertEqual(journal["covers"], [])
        # Undo leaves the user's own favorite alone.
        plan.undo(journal, self.history, self.metadata, self.playlists)
        self.assertIn(self.g1["path"], self.playlists.favorites)
        self.assertEqual(self.history.entry(self.g1["path"])["play_seconds"], 500)

    def test_undo_keeps_a_cover_replaced_since_the_import(self):
        result = self.build([self.entry("Game", cover="/c.png")])
        journal = self._apply(result)
        cover = Path(journal["covers"][0])
        self.assertEqual(journal["cover_stamps"], {str(cover): plan.cover_stamp(cover)})
        cover.write_bytes(PNG + b"the user's own")
        plan.undo(journal, self.history, self.metadata, self.playlists)
        self.assertTrue(cover.exists())
        self.assertIsNone(plan.cover_stamp(self.tmp / "gone.png"))

    def test_apply_only_the_kinds_switched_on(self):
        result = self.build([self.entry("Game", play_seconds=100, favorite=True, cover="/c.png", rating="3")])
        journal = self._apply(result, kinds=(plan.KIND_FAVORITES,))
        self.assertEqual(plan.journal_counts(journal), {"play": 0, "favorites": 1, "info": 0, "covers": 0})
        self.assertEqual(self.history.entry(self.g1["path"])["play_seconds"], 0)
        journal = self._apply(self.build([self.entry("Pocket", play_seconds=5)]), kinds=())
        self.assertEqual(plan.journal_counts(journal), plan.journal_counts(None))

    def test_a_cover_that_cannot_be_copied_is_skipped(self):
        result = self.build([self.entry("Game", cover="/c.gif")])

        def refuse(*_args):
            raise ValueError("Unsupported cover extension")

        journal = self._apply(result, save_art=refuse)
        self.assertEqual(journal["covers"], [])

    def test_info_for_a_game_gone_since_the_preview_is_not_journaled(self):
        result = self.build([self.entry("Game", rating="3")])
        with mock.patch.object(self.metadata, "update_many", return_value=[]):
            journal = self._apply(result, kinds=(plan.KIND_INFO,))
        self.assertEqual(journal["fields"], {})

    def test_undo_of_an_empty_journal_and_a_cover_already_gone(self):
        plan.undo({}, self.history, self.metadata, self.playlists)
        plan.undo({"fields": {self.g2["path"]: {"genre": "Never written"}}},
                  self.history, self.metadata, self.playlists)
        plan.undo({"covers": [str(self.tmp / "gone.png")], "play": {self.g1["path"]: {"play_seconds": [0, 5], "odd": [0, 1]}}},
                  self.history, self.metadata, self.playlists)
        self.assertEqual(self.history.entry(self.g1["path"])["play_seconds"], 0)

    def test_the_journal_file(self):
        path = self.tmp / plan.JOURNAL_FILENAME
        self.assertIsNone(plan.load_journal(path))
        plan.save_journal(path, {"at": 1})
        self.assertEqual(plan.load_journal(path), {"at": 1})
        plan.clear_journal(path)
        plan.clear_journal(path)
        self.assertFalse(path.exists())
        write(path, "[1]")
        self.assertIsNone(plan.load_journal(path))
        for damaged in ({"at": "yesterday"}, {"at": True}, {"at": 1, "play": []},
                        {"at": 1, "covers": {}}, {"at": 1, "cover_stamps": []}):
            write(path, json.dumps(damaged))
            self.assertIsNone(plan.load_journal(path), damaged)
        write(path, "{")
        self.assertIsNone(plan.load_journal(path))
        folder = self.tmp / "folder"
        write(folder / "inside", "x")
        plan.save_journal(folder, {"at": 1})
        plan.clear_journal(folder)
        self.assertTrue(folder.is_dir())

    def test_the_play_time_rule_is_the_larger(self):
        self.assertEqual(plan.merge_play_seconds(10, 30), 30)
        self.assertEqual(plan.merge_play_seconds(30, 10), 30)


if __name__ == "__main__":
    unittest.main()
