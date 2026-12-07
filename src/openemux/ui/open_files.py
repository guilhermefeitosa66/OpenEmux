"""A ROM double-clicked in the file manager, or named on the command line.

OpenEmux is a library, so a file from outside goes into the library first and
nothing starts on its own. A new ROM is imported the way the user imports
(copy or link, :class:`ImportFlow`), a ROM the library already has is not
copied again, and either way the library opens on the game with a toast whose
"Play" button is the one click left to play it.

Several files are an ordinary import. The only questions are the ones an
import already asks -- which console, for an extension several consoles use --
and "Play" goes through the usual launch, with its BIOS dialog and its refusal
while a game runs.
"""

import logging
from pathlib import Path

import gi

gi.require_version("Adw", "1")
from gi.repository import Adw, GLib

from openemux.core.rom_importer import detect_console

logger = logging.getLogger(__name__)

#: Seconds the "Play" toast stays: long enough to reach the button.
PLAY_TOAST_TIMEOUT = 8


class OpenFilesFlow:
    """Brings opened files into the library and offers to play one."""

    def __init__(self, window):
        self.win = window

    def open(self, paths, unreadable=0):
        """Handle ``paths`` handed to the app; ``unreadable`` counts the files
        that came with no local path (a network location with no mount)."""
        t = self.win.t
        files = [Path(p) for p in paths]
        logger.info("open files: %d path(s), %d without a local path", len(files), unreadable)
        wanted = [p for p in files if p.is_dir() or detect_console(p)]
        if not wanted:
            if not files:
                self.win._toast(t("open.not_local"), timeout=5)
            elif len(files) == 1:
                self.win._toast(t("open.unsupported", name=files[0].name), timeout=5)
            else:
                self.win._toast(t("open.unsupported_many", count=len(files)), timeout=5)
            return

        if len(wanted) == 1 and wanted[0].is_file():
            rom = self._library_entry(wanted[0])
            if rom is not None:
                self._offer(rom, added=False)
                return
            self.win.imports.begin([str(wanted[0])], detect=True, on_done=self._after_import)
            return
        self.win.imports.begin([str(p) for p in wanted], detect=True)

    def _library_entry(self, path):
        """The library's entry for ``path`` when the file is in the ROM
        folder already (opened from there), else None."""
        roms = Path(self.win.roms_path)
        candidates = {path.absolute(), path.resolve()}
        bases = {roms.absolute(), roms.resolve()}
        if not any(base in c.parents for c in candidates for base in bases):
            return None
        entries = self.win.playlist_manager.entries_for_paths([str(path)])
        return entries[0] if entries else None

    def _after_import(self, summary):
        """The import of one file ended. True when it told the user itself."""
        landed = list(summary.get("imported", [])) + list(summary.get("skipped", []))
        if len(landed) != 1:
            # Nothing came of it, or an archive became several files (a
            # multi-disc set): no one game to offer, so the usual toast.
            return False
        entries = self.win.playlist_manager.entries_for_paths(landed)
        if not entries:
            return False
        self._offer(entries[0], added=bool(summary.get("imported")))
        return True

    def _offer(self, rom, added):
        """Show ``rom`` in the library and offer to play it."""
        t = self.win.t
        key = "open.added" if added else "open.in_library"
        toast = Adw.Toast(title=t(key, name=rom["name"]))
        toast.set_timeout(PLAY_TOAST_TIMEOUT)
        toast.set_button_label(t("open.play"))
        toast.connect("button-clicked", lambda _toast: self.win.game.launch(rom))
        self.win.add_toast(toast)
        # After the import's rescan: it rebuilds the grids and goes back to
        # the page that was showing when it began.
        self.win.run_after_rescan(lambda: self._show(rom))

    def _show(self, rom):
        console = rom["console"]
        shell = getattr(self.win, "big_picture_shell", None)
        if self.win._big_picture and shell is not None:
            shell.open_library(console)
        elif not self.win.sidebar.select(console) or self.win.current_console != console:
            return
        # Selecting the row that is already selected emits nothing.
        self.win.pages.ensure_loaded(console)
        # The page settles its filter over a frame or two before the card
        # can take the focus.
        GLib.idle_add(self._focus, rom)

    def _focus(self, rom):
        grid = self.win.pages.grid_for(rom["console"])
        if grid is not None and grid.remember_path(rom["path"]):
            grid.focus_restore()
        return False
