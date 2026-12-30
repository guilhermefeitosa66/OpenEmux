"""Every store that keeps something about a game under its path (issue 1209).

Play history, play sessions, favorites, metadata, collections, cheats, per-game settings,
the achievements cache and the save history all key a game by its ROM path.
When that path changes -- a rename in the app, a console folder renamed
(issue 1147), a file moved in the file manager and found again after a scan
-- each of them has to follow, and when the game is deleted each has to let
it go. :class:`GameData` is that one list, so a store added later joins it
once and every one of those paths carries it.

A store joins with a :class:`PathStore`: how it follows a new path, how it
forgets a deleted game, and which paths hold something the user would miss
(their own data, not a cache that rebuilds itself). Those last paths are the
games a move must not orphan, so they are the ones fingerprinted.

Widget-free, one test file.
"""

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Optional

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PathStore:
    """One store keyed by ROM path, as :class:`GameData` drives it.

    ``repath(console, old_path, new_path)`` and ``forget(console, path)``;
    ``forget`` is None for a store that outlives the game (the save history
    keeps a deleted game's copies). ``paths()`` lists the games holding the
    user's own data; None for a store that is only a cache.
    """

    name: str
    repath: Callable[[str, str, str], None]
    forget: Optional[Callable[[str, str], None]] = None
    paths: Optional[Callable[[], Iterable[str]]] = None


class GameData:
    """Every per-game store, driven together."""

    def __init__(self, stores):
        self.stores = tuple(stores)

    def repath(self, console, old_path, new_path):
        """Point every store at a game's new path.

        One store that cannot write (a read-only file, a full disk) is logged
        and the rest still follow: half a game's data at its new path beats
        none of it.
        """
        old_path, new_path = str(old_path), str(new_path)
        for store in self.stores:
            try:
                store.repath(console, old_path, new_path)
            except OSError as exc:
                logger.warning(
                    "game data not moved: store=%s old=%s new=%s error=%s",
                    store.name, old_path, new_path, exc,
                )

    def forget(self, console, rom_path):
        """Drop a deleted game from every store that does not outlive it."""
        rom_path = str(rom_path)
        for store in self.stores:
            if store.forget is None:
                continue
            try:
                store.forget(console, rom_path)
            except OSError as exc:
                logger.warning(
                    "game data not forgotten: store=%s path=%s error=%s",
                    store.name, rom_path, exc,
                )

    def known_paths(self, strict=False):
        """Every game some store holds the user's own data for, one spelling each.

        A store that cannot be read is logged and left out; with ``strict``
        its error is raised instead, for a caller that would take the missing
        games for games nobody holds data for (the fingerprints, issue 1209).
        """
        known = set()
        for store in self.stores:
            if store.paths is None:
                continue
            try:
                paths = list(store.paths())
            except OSError as exc:
                if strict:
                    raise
                logger.warning("game data paths unreadable: store=%s error=%s", store.name, exc)
                continue
            known.update(str(Path(str(path))) for path in paths if path)
        return known


def library_game_data(
    playlists, play_history, play_sessions, config, collections, metadata, achievements, save_history,
    patch_bases, steam_store, starting_points, trash,
):
    """The stores of a library, in the order a rename has always moved them.

    ``metadata`` and ``achievements`` are anything with ``repath(old, new)``
    and ``forget(path)`` (the window wraps both stores to refresh its own
    caches); ``metadata.store`` is the :class:`MetadataStore` underneath.
    ``trash`` removes a deleted game's starting points (the app's trash).
    """

    def _no_console(method):
        return lambda _console, *paths: method(*paths)

    def _patch_bases_repath(console, old_path, new_path):
        # The ROM patches paired with this ROM keep it as their base, picked
        # now, since the name they were matched by is changing (issue 1169).
        # Before the playlists, which still hold the old pairing.
        paired = [
            rom["path"] for rom in playlists.load_playlist(console)
            if (rom.get("patch") or {}).get("base") == old_path
        ]
        patch_bases.follow_base(old_path, new_path, paired)
        patch_bases.rename(old_path, new_path)

    def _save_history_repath(console, old_path, new_path):
        # The save history follows the game's saves (issue 1168).
        save_history.move_rom(old_path, new_path, console)

    return GameData(
        [
            # A pick follows its base and its patch; a deleted game keeps the
            # picks of its patches, like before. Its CRC finds a moved base
            # again, so it needs no fingerprint.
            PathStore("patch_bases", _patch_bases_repath),
            PathStore(
                "playlists",
                playlists.repath_rom,
                playlists.forget_rom,
                playlists.list_favorite_paths,
            ),
            PathStore(
                "play_history",
                _no_console(play_history.repath),
                _no_console(play_history.forget),
                play_history.paths,
            ),
            # The dates behind the play time (issue 1457).
            PathStore(
                "play_sessions",
                play_sessions.repath,
                _no_console(play_sessions.forget),
                play_sessions.paths,
            ),
            PathStore(
                "shaders",
                _no_console(config.repath_rom_shader),
                _no_console(config.forget_rom_shader),
                config.shaders.rom_override_paths,
            ),
            PathStore(
                "cores",
                _no_console(config.repath_rom_core),
                _no_console(config.forget_rom_core),
                config.cores.rom_override_paths,
            ),
            # A game's own Graphics values (issue 1530).
            PathStore(
                "core_options",
                _no_console(config.core_options.repath_rom),
                _no_console(config.core_options.forget_rom),
                config.core_options.rom_override_paths,
            ),
            # What the user changed inside RetroArch (issue 1567).
            PathStore(
                "retroarch_user",
                _no_console(config.retroarch_user.repath_rom),
                _no_console(config.retroarch_user.forget_rom),
                config.retroarch_user.rom_override_paths,
            ),
            PathStore(
                "cartridge_colors",
                _no_console(config.repath_rom_cartridge_color),
                _no_console(config.forget_rom_cartridge_color),
                config.cartridge_colors.rom_override_paths,
            ),
            PathStore(
                "collections",
                _no_console(collections.repath_rom),
                _no_console(collections.forget_rom),
                collections.all_paths,
            ),
            PathStore(
                "metadata",
                _no_console(metadata.repath),
                _no_console(metadata.forget),
                metadata.store.personal_paths,
            ),
            PathStore(
                "cheats",
                _no_console(config.cheats.repath),
                _no_console(config.cheats.forget),
                config.cheats.paths,
            ),
            # A cache rebuilt from the network: it follows, but holds nothing
            # a move could lose.
            PathStore(
                "achievements",
                _no_console(achievements.repath),
                _no_console(achievements.forget),
            ),
            # Its Steam shortcut follows on the next write (issue 1164).
            PathStore("steam", _no_console(steam_store.repath)),
            # Starting points belong to their game (issue 1215).
            PathStore(
                "starting_points",
                _no_console(starting_points.repath),
                lambda _console, path: starting_points.forget(path, remove=trash),
                lambda: [point.rom_path for point in starting_points.list_all()],
            ),
            # Which memory card is each Dreamcast game's (issue 1213).
            PathStore(
                "vmu_cards",
                _no_console(config.vmu_cards.repath),
                _no_console(config.vmu_cards.forget),
                config.vmu_cards.paths,
            ),
            # A restored game still waiting for its file (issue 1461).
            PathStore(
                "waiting_games",
                _no_console(config.waiting_games.repath),
                _no_console(config.waiting_games.forget),
            ),
            # Kept when the game is deleted, like before.
            PathStore("save_history", _save_history_repath),
        ]
    )
