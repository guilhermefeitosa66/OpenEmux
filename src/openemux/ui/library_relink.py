"""Games moved in the file manager keep their data (issue 1209).

The window's side of :mod:`openemux.core.game_relink`: which games hold the
user's data is read on the main thread before a scan starts, the matching
and the fingerprints run in the scan's worker, and the moves are applied on
the main thread when it reports back -- through the same
:class:`~openemux.core.game_data.GameData` a rename in the app uses -- before
the library is drawn again.
"""

import logging
from pathlib import Path

from openemux.core import rom_files
from openemux.core.game_relink import FingerprintStore, plan_relink
from openemux.core.rom_actions import follow_moved_rom

logger = logging.getLogger(__name__)


class LibraryRelink:
    def __init__(self, win):
        self.win = win
        self.store = FingerprintStore(rom_files.store_for(win.config_manager.store_path("rom_files")))

    def known_paths(self):
        """Main thread, before the scan: the games holding the user's data.

        None when a store cannot be read at all: then this scan neither
        matches nor fingerprints, rather than forgetting every fingerprint.
        """
        try:
            # Strict: one unreadable store would otherwise drop the
            # fingerprints of every game only it holds data for.
            return self.win.game_data.known_paths(strict=True)
        except Exception:
            logger.exception("relink: the stores could not be read")
            return None

    def plan(self, known):
        """Scan worker, after the scan: what moved, fingerprints brought up to date."""
        if known is None:
            return None
        try:
            index = self.win.playlist_manager.indexed_roms()
            plan = plan_relink(self.store, known, index)
            # The games of a restored backup that had no file here (issue 1461).
            waiting = self.win.config_manager.waiting_games
            taken = {path for move in plan.moves for path in (move.old_path, move.new_path)}
            plan.moves.extend(
                move for move in waiting.find(known, index)
                if move.old_path not in taken and move.new_path not in taken
            )
            moved = {move.old_path for move in plan.moves}
            plan.displaced = [
                entry for entry in waiting.displaced({*known, *index}) if entry[1] not in moved
            ]
            # A favorite still waited for is not a deleted one.
            plan.ambiguous.update(waiting.paths(), (free for _console, _path, free in plan.displaced))
            return plan
        except Exception:
            # A failed re-link must never fail the scan that ran it.
            logger.exception("relink: matching failed")
            return None

    def apply(self, plan):
        """Main thread: move each game's data, then prune the favorites.

        The prune runs only here, after the moves: a favorite renamed in the
        file manager looks deleted until its new path is known. Returns how
        many games moved. Without a plan (the scan or the matching failed)
        nothing is pruned either.
        """
        if plan is None:
            return 0
        try:
            return self._apply(plan)
        except Exception:
            # Run from the scan's done handler: an error here must not keep
            # the scan's task from finishing.
            logger.exception("relink: applying the moves failed")
            return 0

    def _apply(self, plan):
        win = self.win
        moves = list(plan.moves)
        for console, path, free in plan.displaced:
            win.game_data.repath(console, path, free)
            logger.info("relink: another game's file is there, its data waits on: old=%s new=%s", path, free)
        config = win.config_manager
        for move in moves:
            win.game_data.repath(move.new_console, move.old_path, move.new_path)
            # Saved once after the loop: the store holds the whole library's
            # checksums too (issue 1272), so a save per game adds up.
            self.store.move(move.old_path, move.new_path, move.new_console, move.new_name, save=False)
            try:
                follow_moved_rom(
                    Path(win.roms_path),
                    move,
                    states_dir=config.get_console_states_dir(move.new_console),
                    screenshots_dir=config.get_console_screenshots_dir(move.new_console),
                )
            except OSError as exc:
                logger.warning("relink: companions not followed: %s: %s", move.new_path, exc)
            logger.info("relink moved: old=%s new=%s", move.old_path, move.new_path)
        if moves:
            self.store.save()
        removed = win.playlist_manager.remove_missing_favorites(keep=plan.ambiguous)
        if removed or moves:
            win.sidebar.sync_favorites_row()
        if moves:
            key = "toast.relinked.one" if len(moves) == 1 else "toast.relinked"
            win._toast(win.t(key, count=len(moves)), timeout=5)
        return len(moves)
