"""Hidden games (issue 1459): one rule, asked in one place.

A game the user hid is listed only on the "Hidden" page. The flag is the
metadata store's (:data:`openemux.core.game_metadata.HIDDEN_KEY`); this is the
window's side of it: what every page, count and sidebar row leaves out, and
the change itself with its toast. Nothing on disk changes: the game keeps its
favorite star, playlists, play time and saves, and scans, cover sync and
lookups go on covering it.
"""

import logging
from pathlib import Path

import gi

gi.require_version("Adw", "1")
from gi.repository import Adw, GLib

from openemux.core.game_metadata import display_title
from openemux.ui.library_metadata import UNDO_TIMEOUT
from openemux.ui.scopes import HIDDEN_ID

#: Frames a rebuilt page gets to be as long as it was before.
SETTLE_FRAMES = 5
#: Frames the focus is put back on the neighbouring game for.
FOCUS_FRAMES = 2

logger = logging.getLogger(__name__)


class HiddenGames:
    """The window's hidden games: one per window."""

    def __init__(self, win):
        self.win = win

    # ----- what is hidden -------------------------------------------------
    def paths(self):
        return self.win.game_metadata.hidden_paths()

    def is_hidden(self, rom):
        return str(rom.get("path", "")) in self.paths()

    def listed(self, roms):
        """``roms`` without the hidden ones: what every page but Hidden lists."""
        hidden = self.paths()
        if not hidden:
            return list(roms)
        return [rom for rom in roms if str(rom.get("path", "")) not in hidden]

    def listed_paths(self, paths):
        """:meth:`listed` for bare paths, spelled as the play history or a
        playlist has them."""
        hidden = self.paths()
        if not hidden:
            return list(paths)
        return [path for path in paths if str(Path(str(path).strip())) not in hidden]

    def entries(self):
        """The Hidden page's games: the hidden ones whose files are there."""
        return self.win.playlist_manager.entries_for_paths(self.paths())

    def wants_row(self):
        """Whether "Hidden" belongs in the sidebar.

        While a hidden game is in the library; and while the user stands on
        the page, as with Favorites (issue #382), so unhiding the last game
        does not take the page from under them.
        """
        if not self.win.library_consoles:
            return False
        if self.win.current_console == HIDDEN_ID:
            return True
        # One at a time: resolving checks the file, and the first one there
        # is the answer.
        resolve = self.win.playlist_manager.entries_for_paths
        return any(resolve([path]) for path in self.paths())

    def has_favorites(self):
        """Whether the Favorites page has a game to list."""
        return bool(self.listed_paths(self.win.playlist_manager.list_favorite_paths()))

    def has_recent(self):
        """Whether the Recently played page has a game to list."""
        history = self.win.play_history
        if not self.paths():
            return history.has_history()
        return bool(self.listed_paths(history.recent()))

    # ----- hiding and showing again ---------------------------------------
    def set_hidden(self, roms, hidden):
        """Hide ``roms`` or show them again, with a toast that undoes it.

        Returns the paths that changed.
        """
        win = self.win
        store = win.game_metadata
        titles = {str(rom.get("path", "")): display_title(rom, store) for rom in roms}
        # They are in the library now, whatever happened to a path before.
        store.revive(titles)
        changed = store.set_hidden(titles, hidden)
        if not changed:
            return changed
        logger.info("games %s: count=%d", "hidden" if hidden else "unhidden", len(changed))
        origin = win.current_console
        self._refresh(gone=changed)
        landed = win.current_console
        if len(changed) == 1:
            title = win.t("toast.hidden.one" if hidden else "toast.unhidden.one", name=titles[changed[0]])
        else:
            title = win.t("toast.hidden.many" if hidden else "toast.unhidden.many", count=len(changed))
        toast = Adw.Toast(title=title)
        toast.set_timeout(UNDO_TIMEOUT)
        toast.set_button_label(win.t("toast.bulk_metadata.undo"))
        toast.connect("button-clicked", lambda _t: self._undo(changed, hidden, origin, landed))
        win.add_toast(toast)
        return changed

    def _undo(self, paths, hidden, origin, landed):
        self.win.game_metadata.set_hidden(paths, not hidden)
        # Hiding a console's last game took its page away: undoing it goes
        # back there, unless the user has moved on since.
        self._refresh(origin if self.win.current_console == landed else None)

    def _refresh(self, view=None, gone=()):
        """Every page, count and sidebar row follows; ``view`` is the page to
        land on, the current one when None. ``gone`` are the games that may
        have left the page on screen."""
        win = self.win
        keep_place = self._place(gone)
        # A console leaving or coming back rebuilds the sidebar, and selecting
        # a page clears the search: not while the user hides its results.
        win._carrying_search_query = True
        try:
            win.refresh_library(preferred_view=view)
        finally:
            win._carrying_search_query = False
        win.apply_library_filters()
        keep_place()
        win._notify_big_picture_library()

    def _place(self, gone):
        """Where the user is on the page on screen; call the answer once the
        page is rebuilt to put them back there.

        Tidying a library is one game after another: the page must not jump
        to its top at every one, nor the focus leave the games.
        """
        win = self.win
        scope = win.current_console
        grid = win.pages.grid_for(scope)
        scroll = win.pages.scroll_for(scope)
        if grid is None or scroll is None:
            return lambda: None
        offset = scroll.get_vadjustment().get_value()
        focus = win.get_focus()
        held = focus is not None and focus.is_ancestor(scroll)
        neighbour = _neighbour([entry.rom.get("path") for entry in grid.visible_entries()], set(gone))

        def _put_back():
            grid = win.pages.grid_for(scope)
            if win.current_console != scope or grid is None:
                return
            if neighbour is not None:
                grid.remember_path(neighbour)
            frames = iter(range(SETTLE_FRAMES))
            scroll = win.pages.scroll_for(scope)

            # GTK gives a rebuilt page's first card the focus, and with it the
            # memory and, on a grouped page, the scroll; and the cards at the
            # offset are only built a frame after it is set. So: twice.
            passes = iter(range(FOCUS_FRAMES))

            def _focus(_widget, _clock):
                if win.pages.grid_for(scope) is not grid or next(passes, None) is None:
                    return GLib.SOURCE_REMOVE
                if neighbour is not None:
                    grid.remember_path(neighbour)
                scroll.get_vadjustment().set_value(offset)
                grid.focus_restore()
                return GLib.SOURCE_CONTINUE

            def _settle(_widget, _clock):
                adjustment = scroll.get_vadjustment()
                longest = adjustment.get_upper() - adjustment.get_page_size()
                if longest < offset and next(frames, None) is not None:
                    # Not laid out yet, or shorter than it was.
                    return GLib.SOURCE_CONTINUE
                adjustment.set_value(offset)
                if held:
                    scroll.add_tick_callback(_focus)
                return GLib.SOURCE_REMOVE

            scroll.add_tick_callback(_settle)

        return _put_back


def _neighbour(paths, gone):
    """The game next to the first of ``gone`` in ``paths``: the one after it,
    or the one before when it was the last. None when there is neither."""
    first = next((index for index, path in enumerate(paths) if path in gone), None)
    if first is None:
        return None
    after = (path for path in paths[first:] if path not in gone)
    return next(after, paths[first - 1] if first else None)
