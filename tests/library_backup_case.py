"""A small synthetic library for the backup and restore tests (issue 1461)."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from openemux.core import library_layout, library_restore, library_stores, rom_files
from openemux.core.config import ConfigManager
from openemux.core.library_backup import plan_backup, write_backup
from openemux.core.playlist_manager import PlaylistManager
from openemux.core.scanner import RomScanner

#: Larger than both ends a fingerprint reads, so the middle counts for nothing.
BIG = 200 * 1024


class Computer:
    """One computer: a ROM folder and a config folder of its own."""

    def __init__(self, root, roms="roms"):
        self.root = Path(root)
        self.roms = self.root / roms
        self.roms.mkdir(parents=True)
        self.config_dir = self.root / "config"
        self.reload()
        self.config.config["roms_path"] = str(self.roms)
        self.config.config["library"]["playlists_dir"] = str(self.config_dir / "playlists")
        self.config.save_config()
        self.reload()

    def reload(self):
        """The app starting again: every store read from its file."""
        rom_files.forget_stores()
        self.config = ConfigManager(self.config_dir / "config.yaml")
        self.playlists = PlaylistManager(self.config, RomScanner(self.config.get_roms_path()))

    def add(self, path, data=b"rom"):
        file = self.roms / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)
        library_layout.forget(self.roms)
        return str(file)

    def scan(self):
        self.playlists.scan_and_rebuild_all_playlists()
        return self.playlists.indexed_roms()

    def set_stores(self, **stores):
        library_stores.write_stores(self.config, stores)
        self.reload()

    def stores(self):
        return library_stores.read_stores(self.config)

    def files(self):
        """``{path below the ROM folder: contents}``, hidden files included."""
        return {
            path.relative_to(self.roms).as_posix(): path.read_bytes()
            for path in sorted(self.roms.rglob("*"))
            if path.is_file()
        }

    def snapshot(self):
        """Everything of the library a failed run must leave alone."""
        return self.files(), self.stores(), self.config.waiting_games.snapshot()

    def back_up(self, folder=None, **kwargs):
        index = self.scan()
        folder = folder or self.root
        return Path(write_backup(plan_backup(self.roms), folder, self.config, index, **kwargs)["path"])

    def plan(self, archive):
        index = self.scan()
        backup = library_restore.open_backup(archive)
        return backup, library_restore.plan_restore(backup, self.config, index)

    def stage(self, archive, **kwargs):
        backup, plan = self.plan(archive)
        library_restore.stage_restore(backup, plan, self.config, **kwargs)
        return plan

    def restart(self):
        result = library_restore.apply_pending(self.config)
        self.reload()
        return result

    def restore(self, archive):
        self.stage(archive)
        return self.restart()


class LibraryCase(unittest.TestCase):
    def setUp(self):
        holder = TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.addCleanup(rom_files.forget_stores)
        self.tmp = Path(holder.name).resolve()

    def computer(self, name, **kwargs):
        return Computer(self.tmp / name, **kwargs)

    def filled(self, name="old"):
        """A computer with a bit of everything the backup covers."""
        old = self.computer(name)
        game = old.add("SFC/Alpha.sfc", b"alpha" * 10)
        disc = old.add("PS/Disc.cue", b'FILE "Disc (Track 1).bin" BINARY\nFILE "Disc (Track 2).bin" BINARY\n')
        old.add("PS/Disc (Track 1).bin", b"one" * 100)
        old.add("PS/Disc (Track 2).bin", b"two" * 100)
        patch = old.add("SFC/Alpha.ips", b"PATCH\x00\x00\x00\x00\x01xEOF")
        old.add("SFC/covers/Alpha.png", b"cover")
        old.add("SFC/labels/Alpha.png", b"label")
        old.add("PS/bios/scph5501.bin", b"bios")
        old.set_stores(
            playlists={
                "favorites": [game],
                "collections": [
                    {"slug": "best", "name": "Best", "kind": "list", "games": [disc, game]},
                    {
                        "slug": "played", "name": "Played", "kind": "smart",
                        "rules": {"match": "all", "rules": [{"field": "play_count", "op": "at_least", "value": 1}]},
                    },
                ],
            },
            play_history={game: {"last_played": 100.0, "play_count": 3, "play_seconds": 60.0}},
            play_sessions={game: {"console": "SFC", "sessions": [[1798000000, 60]]}},
            game_metadata={disc: {"rating": "4", "notes": "Good", "hidden": "1"}},
            cheats={game: [{"name": "Lives", "codes": ["7E0001:09"], "enabled": True}]},
            cheat_picks={game: "Alpha (World)"},
            cores={game: "snes9x_libretro.so"},
            shaders={game: "crt-easymode"},
            cartridge_colors={game: "#ff0000"},
            rom_patch_bases={patch: {"base": game, "size": 50, "crc32": "ABCD1234"}},
            vmu_cards={disc: {"card": "", "seeded": True}},
        )
        self.game, self.disc, self.patch = game, disc, patch
        return old


def stop_after(answers):
    """A ``cancelled`` that says no ``answers`` times, then yes."""
    left = iter(range(answers))
    return lambda: next(left, None) is None


def relocated(stores, old, new):
    """``stores`` with one ROM folder's path written as another's."""
    text = json.dumps(stores).replace(json.dumps(str(old))[1:-1], json.dumps(str(new))[1:-1])
    return json.loads(text)
