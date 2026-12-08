"""The library's side of dump identification (issue 1211).

One owner for what the window does with :mod:`openemux.core.identity`: the
background pass after a scan that reads new and changed files and fills the
empty Release fields of the verified ones, the Table's "Dump" cell, one
game's answer for Game details, and following renames and deletions.

Without a dump list (none ships yet) every answer is "Not checked", the pass
reads nothing and the Dump column is not offered.
"""

import logging
import threading
import weakref

from gi.repository import GLib

from openemux.core import identity
from openemux.core.game_metadata import is_rom_hack
from openemux.core.library_view import DUMP_COLUMN, parse_metadata_sort
from openemux.core.systems import get_supported_extensions

logger = logging.getLogger(__name__)

#: The banner task kind of the pass.
TASK_KIND = "identity"

#: How many files the pass reads between two saves of the cache.
SAVE_EVERY = 50

#: The text of a Dump cell, per answer.
CELL_KEYS = {
    identity.VERIFIED: "identity.cell.verified",
    identity.UNKNOWN: "identity.cell.unknown",
    identity.NOT_CHECKED: "identity.cell.not_checked",
}


class LibraryIdentity:
    def __init__(self, win, identifier=None, thread_runner=None):
        self.win = win
        if identifier is None:
            # One per config folder, shared with the cover sync's hash stage.
            config = win.config_manager
            identifier = identity.Identifier(
                identity.IdentityIndex(config.store_path("identity_index") / identity.DB_FILENAME),
                identity.IdentityCache(config.store_path("rom_identity")),
            )
            identity.reset_shared_identifier(identifier)
        self.identifier = identifier
        #: ``thread_runner(target)`` starts a worker; tests run it inline.
        self._start_thread = thread_runner or (
            lambda target: threading.Thread(target=target, daemon=True).start()
        )
        self._cancel = None
        self._again = False
        #: Told when a pass ends: Game details waiting on "Checking..." redraws.
        self._listeners = []

    @property
    def t(self):
        return self.win.t

    @property
    def running(self):
        return self._cancel is not None

    # ----- what the library reads -----------------------------------------
    def available(self):
        """Whether there is a dump list to compare with."""
        return self.identifier.available()

    def status(self, rom):
        """A game's :data:`identity.Identification` from what was read, or
        None for a game not identified here (arcade). Reads nothing."""
        return self.identifier.identify(
            rom["path"], rom.get("console"), get_supported_extensions(rom.get("console")), read=False
        )

    def check(self, rom, on_done):
        """Read one game now, on a worker; ``on_done(answer)`` on the main
        thread. Game details asks when its File tab opens on an unread game."""
        console = rom.get("console")
        path = rom["path"]

        def worker():
            try:
                answer = self.identifier.identify(path, console, get_supported_extensions(console))
            except Exception:  # noqa: BLE001 - the details must hear back
                logger.exception("identity check failed: %s", path)
                answer = identity.Identification(identity.NOT_CHECKED, "", "", "", "", "", "")
            GLib.idle_add(self._deliver, on_done, answer)

        self._start_thread(worker)

    @staticmethod
    def _deliver(on_done, answer):
        on_done(answer)
        return False

    def is_rom_hack(self, path):
        return is_rom_hack(self.win.game_metadata.get(path))

    def cell_text(self, path):
        """The Table's Dump cell: "Verified", "Not recognized" (or "ROM hack"
        for a game marked as one), "Not checked"; empty while unread."""
        answer = self.identifier.cached_answer(path)
        if answer is None:
            return ""
        if answer.status == identity.UNKNOWN and self.is_rom_hack(path):
            return self.t("identity.cell.rom_hack")
        key = CELL_KEYS.get(answer.status)
        return self.t(key) if key else ""

    def add_listener(self, callback):
        """``callback()`` after each pass, while its owner lives."""
        self._listeners.append(weakref.WeakMethod(callback))

    def _tell_listeners(self):
        alive = []
        for ref in self._listeners:
            callback = ref()
            if callback is not None:
                alive.append(ref)
                callback()
        self._listeners = alive

    # ----- the pass -------------------------------------------------------
    def start_refresh(self):
        """Read the games no entry describes yet, in the background.

        Asked again while one runs, it runs once more when that one ends.
        Returns whether a pass started now.
        """
        if not self.available():
            return False
        if self.running:
            self._again = True
            return False
        roms = [rom for rom in self.win._library_roms() if self.identifier.applies_to(rom.get("console"))]
        cancel = threading.Event()
        self._cancel = cancel
        tasks = self.win.tasks
        label = self.t("identity.task.label")
        task_id = tasks.begin(TASK_KIND, label, len(roms), on_cancel=cancel.set)
        logger.info("identity pass start: games=%d", len(roms))

        def update(done, total):
            tasks.update(task_id, done, total, label)
            return False

        def worker():
            try:
                fills = self._run(roms, cancel, lambda done, total: GLib.idle_add(update, done, total))
            except Exception:  # noqa: BLE001 - the banner must always finish
                logger.exception("identity pass failed")
                fills = {}
            GLib.idle_add(self._on_done, task_id, cancel, fills)

        self._start_thread(worker)
        return True

    def _run(self, roms, cancel, progress):
        """Read what needs reading; returns ``{path: fields}`` to fill."""
        identifier = self.identifier
        fills = {}
        unsaved = 0
        for done, rom in enumerate(roms, start=1):
            if cancel.is_set():
                break
            path, console = rom["path"], rom.get("console")
            if identifier.needs_reading(path, console):
                identifier.entry(path, console, get_supported_extensions(console), save=False)
                unsaved += 1
                if unsaved >= SAVE_EVERY:
                    identifier.cache.save()
                    unsaved = 0
            if not identifier.is_filled(path):
                fields = identity.metadata_fields(identifier.cached_answer(path))
                if fields:
                    fills[path] = fields
            progress(done, len(roms))
        if unsaved:
            identifier.cache.save()
        return fills

    def _on_done(self, task_id, cancel, fills):
        self.win.tasks.finish(task_id)
        if self._cancel is cancel:
            self._cancel = None
        filled = self.fill_metadata(fills)
        logger.info("identity pass end: filled=%d", len(filled))
        self._redraw(bool(filled))
        self._tell_listeners()
        again, self._again = self._again, False
        if again and not cancel.is_set():
            self.start_refresh()
        return False

    def fill_metadata(self, fills):
        """Put region, languages and revision in the fields that are empty.

        Never over a value the user typed, and once per game: a field the user
        empties afterwards stays empty. Not a Save, so no file is renamed.
        """
        store = self.win.game_metadata
        changes = {}
        for path, fields in fills.items():
            empty = {field: value for field, value in fields.items() if not store.value(path, field)}
            if empty:
                changes[path] = empty
        written = store.update_many(changes) if changes else []
        # Filled once: the games written and the ones with nothing empty to
        # fill. A game the store skipped (renamed or deleted meanwhile) is
        # not marked, or its new path would never be filled. One save.
        done = {str(path) for path in written}
        marked = False
        for path in fills:
            if path not in changes or str(path) in done:
                self.identifier.mark_filled(path, save=False)
                marked = True
        if marked:
            self.identifier.cache.save()
        return written

    def _redraw(self, metadata_changed):
        """Redraw the page when it shows what the pass changed."""
        columns = self.win.metadata.columns_for(self.win._display_settings)
        column = parse_metadata_sort(self.win._sort_order)
        if metadata_changed or DUMP_COLUMN in columns or (column and column[0] == DUMP_COLUMN):
            self.win._reload_current_page()

    # ----- following the files --------------------------------------------
    def repath(self, old_path, new_path):
        self.identifier.repath(old_path, new_path)

    def forget(self, rom_path):
        self.identifier.forget(rom_path)
