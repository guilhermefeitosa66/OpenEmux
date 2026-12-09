"""The library's side of RetroAchievements (issue 1026).

One owner for what the window does with achievements, so ``window.py`` only
delegates: whether the library shows them at all, what a card and a Table
cell read, the background refresh in the task banner, one game's list for the
details dialog, and following renames and deletions.

Nothing here touches the network while a card draws: cards read the cache;
the refresh runs on a worker thread and the window redraws when it is done.

Issue 1172: :meth:`LibraryAchievements.status` says why a game has no
achievements (an unsupported console, not checked yet, a version
RetroAchievements does not support, or a file it does not know at all), and
the details fetch the supported versions and the median times per game.
"""

import logging
import threading
import time
import weakref
from collections import namedtuple
from pathlib import Path

from gi.repository import GLib

from openemux.core import achievements_match, achievements_sync, cheevos_hash, metadata_sources
from openemux.core.achievements_cache import KNOWN, PENDING, UNKNOWN, AchievementsCache
from openemux.core.library_view import SORT_ACHIEVEMENTS, parse_metadata_sort
from openemux.core.retroachievements_web import fetch_badge

logger = logging.getLogger(__name__)

#: The banner task kind of a refresh.
TASK_KIND = "achievements"

#: Why a game shows achievements or not (issue 1172). ``games`` lists the
#: ``(game_id, title)`` it may be (one when matched or picked, several for
#: the user to choose from); ``picked`` is True when the user chose it.
Status = namedtuple("Status", "kind game_id games md5 console_id picked")

#: RetroAchievements does not support the game's console.
UNSUPPORTED = "unsupported"
#: Not hashed yet, or the console's list still loading (the cache's word).
CHECKING = PENDING
#: A game RetroAchievements knows (the cache's word).
RECOGNIZED = KNOWN
#: An unknown file that looks like a game with achievements.
MISMATCH = "mismatch"
#: An unknown file that looks like nothing RetroAchievements has.
UNRECOGNIZED = "unrecognized"
#: Still not known after a library refresh went over it: the game list could
#: not be fetched, or the file could not be read.
CHECK_FAILED = "check_failed"


class LibraryAchievements:
    def __init__(self, win, thread_runner=None, opener=None):
        self.win = win
        config = win.config_manager
        self.store = config.achievements
        self.cache = AchievementsCache(config.store_path("achievements_cache"))
        self.badge_dir = config.store_path("achievement_badges")
        #: ``thread_runner(target)`` starts a worker; tests run it inline.
        self._start_thread = thread_runner or (
            lambda target: threading.Thread(target=target, daemon=True).start()
        )
        #: The HTTP opener; tests hand in a fake one.
        self._opener = opener
        self._cancel = None
        self._again = None
        #: Set when the account changes: answers on their way for the old
        #: one are dropped instead of written into the cache.
        self._account = threading.Event()
        #: Read from the account once and on every change, not per card.
        self._enabled = achievements_sync.library_enabled(self.store)
        #: Told when a library refresh ends (issue 1172): a details section
        #: waiting on "Checking..." redraws. Weak, so a closed one goes away.
        self._listeners = []
        #: The paths a finished library refresh went over: one of them still
        #: not checked is :data:`CHECK_FAILED`, not "Checking..." forever.
        self._covered = set()
        self._refreshing = None
        #: ``(kind, game_id)`` fetches in flight, each with its callers.
        self._public = {}
        # Game info from RetroAchievements (issue 1217) reads this account
        # and cache.
        metadata_sources.get_source(metadata_sources.SOURCE_RETROACHIEVEMENTS).attach(self)

    @property
    def t(self):
        return self.win.t

    @property
    def running(self):
        return self._cancel is not None

    # ----- what the library reads -----------------------------------------
    def enabled(self):
        """Whether the library shows achievements: signed in, with a key."""
        return self._enabled

    def progress_for(self, path):
        return self.cache.progress_for(path) if self._enabled else None

    def has_achievements(self, path):
        return self.progress_for(path) is not None

    def cell_text(self, path):
        """The Table's achievements cell: ``15/40 · 37%``, empty for none."""
        progress = self.progress_for(path)
        if progress is None or not progress.total:
            return ""
        if progress.awarded >= progress.total:
            return self.t("achievements.cell.mastered", unlocked=progress.awarded, total=progress.total)
        if not progress.awarded:
            return f"0/{progress.total}"
        percent = round(100 * progress.awarded / progress.total)
        return self.t(
            "achievements.cell.progress",
            unlocked=progress.awarded,
            total=progress.total,
            percent=percent,
        )

    def details(self, path):
        """``(game_id, cached details or None)``; ``(None, None)`` for no set."""
        if not self._enabled:
            return None, None
        game_id = self.cache.game_id_for(path)
        if game_id is None:
            return None, None
        return game_id, self.cache.details(game_id)

    # ----- why a game has no achievements (issue 1172) ---------------------
    def status(self, rom):
        """The :data:`Status` of a ROM, or None while achievements are off."""
        if not self._enabled:
            return None
        path = str(rom.get("path", ""))
        system = str(rom.get("console") or "").upper()
        if cheevos_hash.RA_CONSOLE_IDS.get(system) is None or not cheevos_hash.is_supported(system):
            return Status(UNSUPPORTED, None, [], "", None, False)
        found = self.cache.lookup(path)
        if found.state == PENDING and path in self._covered and not self.running:
            return Status(CHECK_FAILED, None, [], found.md5, found.console_id, False)
        if found.state != UNKNOWN:
            return Status(found.state, found.game_id, [], found.md5, found.console_id, False)
        titles = self.cache.titles(found.console_id)
        link = self.cache.link_for(path)
        if link == 0:
            return Status(UNRECOGNIZED, None, [], found.md5, found.console_id, True)
        if link in titles:
            return Status(MISMATCH, link, [(link, titles[link])], found.md5, found.console_id, True)
        # No link, or one to a game no longer listed: the title decides.
        names = [rom.get("name") or "", Path(path).stem]
        ids = achievements_match.candidates(names, titles)
        games = [(game_id, titles[game_id]) for game_id in ids]
        if len(ids) == 1:
            return Status(MISMATCH, ids[0], games, found.md5, found.console_id, False)
        if ids:
            return Status(MISMATCH, None, games, found.md5, found.console_id, False)
        return Status(UNRECOGNIZED, None, [], found.md5, found.console_id, False)

    def search_games(self, status, query):
        """"Find the game...": ``[(game_id, title)]`` of the console's list."""
        if status is None or status.console_id is None:
            return []
        return achievements_match.search(self.cache.titles(status.console_id), query)

    def link_game(self, path, game_id):
        """The user says the file is ``game_id``; 0 says it is no game."""
        self.cache.set_link(path, game_id)
        # The file is written off the main thread (issue 1050).
        self._start_thread(self.cache.save_if_dirty)

    def versions_for(self, game_id):
        """``(versions, fetched_at)`` cached for a game, or None."""
        return self.cache.versions(game_id)

    def times_for(self, game_id):
        """``(times, fetched_at)`` cached for a game, or None."""
        return self.cache.times(game_id)

    def time_to_beat(self, path):
        """The cached median time to beat a ROM's game, in seconds, or None."""
        if not self._enabled:
            return None
        game_id = self.cache.game_id_for(path)
        entry = self.cache.times(game_id) if game_id is not None else None
        if entry is None:
            return None
        return entry[0].get(beat_key())

    def refresh_public(self, kind, game_id, on_done, force=False, clock=time.time):
        """Fetch a game's ``"versions"`` or ``"times"`` in the background.

        ``on_done(ok)`` runs on the main thread. Returns False, and fetches
        nothing, when the cached copy is recent (and not ``force``d) or the
        library does not show achievements. Asked again while the same fetch
        runs, it fetches nothing more and tells this caller too.
        """
        if not self._enabled or game_id is None:
            return False
        read, fetch = {
            "versions": (self.cache.versions, achievements_sync.refresh_versions),
            "times": (self.cache.times, achievements_sync.refresh_times),
        }[kind]
        if not force and achievements_sync.is_fresh(read(game_id), clock()):
            return False
        key = (kind, game_id)
        if key in self._public:
            self._public[key].append(on_done)
            return True
        callers = self._public[key] = [on_done]
        client = self._client()
        account = self._account

        def worker():
            try:
                ok, _error = fetch(self.cache, client, game_id, cancel=account)
                self.cache.save_if_dirty()
            except Exception:  # noqa: BLE001 - the caller must hear back
                logger.exception("%s of game %s failed", kind, game_id)
                ok = False
            GLib.idle_add(_once, self._public_done, key, callers, ok)

        self._start_thread(worker)
        return True

    def _public_done(self, key, callers, ok):
        if self._public.get(key) is callers:
            del self._public[key]
        for on_done in callers:
            on_done(ok)

    def add_listener(self, callback):
        """``callback()`` after each library refresh, while its owner lives."""
        self._listeners.append(weakref.WeakMethod(callback))

    def _tell_listeners(self):
        alive = []
        for ref in self._listeners:
            callback = ref()
            if callback is not None:
                alive.append(ref)
                callback()
        self._listeners = alive

    # ----- the account ----------------------------------------------------
    def account_changed(self):
        """Signed in or out, or the key changed: the library follows."""
        enabled = achievements_sync.library_enabled(self.store)
        self._account.set()
        self._account = threading.Event()
        if self._cancel is not None:
            # Stopped, and forgotten: the refresh for the new account starts
            # now rather than waiting behind the one that is winding down.
            self._cancel.set()
            self._cancel = None
            self._again = None
        self._covered = set()
        if not self.store.is_signed_in():
            self.cache.clear_progress()
        self._enabled = enabled
        self.win._populate_view_mode_menu()
        self.win._reload_current_page()
        # The console pages off screen keep their cards (issue 1050): a
        # sign-out takes their pills with it, the page in view included.
        for grid in self.win.pages.grids():
            grid.refresh_achievements()
        if enabled:
            self.start_refresh(force=True)
        return enabled

    # ----- the refresh ----------------------------------------------------
    def _client(self):
        return achievements_sync.client_for(self.store, opener=self._opener)

    def start_refresh(self, force=False):
        """Bring the whole library up to date in the background.

        Asked again while one runs, it runs once more when that one ends.
        Returns whether a refresh started now.
        """
        if not self._enabled:
            return False
        if self.running:
            self._again = bool(self._again) or force
            return False
        roms = self.win._library_roms()
        cancel = threading.Event()
        self._cancel = cancel
        self._refreshing = (cancel, {str(rom.get("path") or "") for rom in roms})
        tasks = self.win.tasks
        label = self.t("achievements.task.label")
        task_id = tasks.begin(TASK_KIND, label, len(roms), on_cancel=cancel.set)
        client = self._client()
        logger.info("achievements refresh start: games=%d force=%s", len(roms), force)

        def update(done, total):
            tasks.update(task_id, done, total, label)
            return False  # once: an idle callback that returns true runs again

        def progress(done, total):
            GLib.idle_add(update, done, total)

        def worker():
            try:
                outcome, error = achievements_sync.run_refresh(
                    self.cache, client, roms, cancel, progress=progress, force=force
                )
            except Exception as exc:  # noqa: BLE001 - the banner must always finish
                logger.exception("achievements refresh failed")
                outcome, error = achievements_sync.FAILED, exc
            GLib.idle_add(self._on_refresh_done, task_id, cancel, outcome, error, force)

        self._start_thread(worker)
        return True

    def _on_refresh_done(self, task_id, cancel, outcome, error, force):
        self.win.tasks.finish(task_id)
        if self._cancel is cancel:
            self._cancel = None
        if self._refreshing is not None and self._refreshing[0] is cancel:
            paths = self._refreshing[1]
            self._refreshing = None
            if outcome != achievements_sync.CANCELLED:
                self._covered |= paths
        logger.info("achievements refresh end: %s", outcome)
        if outcome == achievements_sync.DONE:
            self._apply_awards(str(rom.get("path", "")) for rom in self.win._library_roms())
        self._redraw()
        self._refilter()
        self._tell_listeners()
        if outcome == achievements_sync.FAILED and force:
            self.win._toast(self.t("achievements.toast.failed"), timeout=5)
        again, self._again = self._again, None
        if again is not None and outcome != achievements_sync.CANCELLED:
            self.start_refresh(force=again)
        return False

    def _refilter(self):
        """Run the filter again only when it reads achievements (issue 1050).

        Otherwise a refresh changes nothing it decides, and re-filtering the
        page is work done in the middle of whatever the user is clicking.
        """
        if getattr(self.win, "_filter_has_achievements", False):
            self.win.apply_library_filters()

    def _redraw(self):
        for grid in self.win.pages.grids():
            grid.refresh_achievements()
        order = self.win._sort_order
        column = parse_metadata_sort(order)
        if order == SORT_ACHIEVEMENTS or (column and column[0] == "achievements"):
            self.win._reload_current_page()
        self.win._notify_big_picture_library()

    def refresh_game(self, path, on_done=None):
        """Fetch one game's achievements; ``on_done(ok)`` on the main thread.

        Returns False (and calls nothing) when the game has no set or the
        library does not show achievements.
        """
        game_id, _detail = self.details(path)
        if game_id is None:
            return False
        client = self._client()
        account = self._account

        def worker():
            try:
                ok, _error = achievements_sync.refresh_game(self.cache, client, game_id, cancel=account)
            except Exception:  # noqa: BLE001 - the caller must hear back
                logger.exception("achievements of game %s failed", game_id)
                ok = False
            GLib.idle_add(self._on_game_done, path, ok, on_done)

        self._start_thread(worker)
        return True

    def _apply_awards(self, paths):
        """An award RetroAchievements reported may set a game's play status
        (issue 1171): Beaten, Completed or Mastered."""
        if self._enabled:
            self.win.metadata.apply_awards(list(paths), self.cache.award_for)

    def award_for(self, path):
        """``(kind, date)`` of the game's highest award, or None (issue 1171)."""
        return self.cache.award_for(path) if self._enabled else None

    def _on_game_done(self, path, ok, on_done):
        if ok:
            self._apply_awards([path])
        for grid in self.win.pages.grids():
            grid.refresh_rom_achievements(path)
        self._refilter()
        if on_done is not None:
            on_done(ok)
        return False

    def on_game_ended(self, rom):
        """A session ended: what it unlocked shows without a restart."""
        if self._enabled:
            self.refresh_game(str(rom.get("path", "")))

    # ----- badges -----------------------------------------------------------
    def load_badges(self, achievements, on_badge):
        """Fetch badge images off the main thread; ``on_badge(index, path)``
        on the main thread for each one that arrives."""
        items = list(achievements)

        def worker():
            for index, item in enumerate(items):
                locked = not (item.get("earned") or item.get("earned_hardcore"))
                path = fetch_badge(self.badge_dir, item.get("badge"), locked, opener=self._opener)
                if path is not None:
                    GLib.idle_add(_once, on_badge, index, path)

        self._start_thread(worker)

    # ----- path changes -----------------------------------------------------
    def repath(self, old_path, new_path):
        self.cache.repath(old_path, new_path)

    def forget(self, rom_path):
        self.cache.forget(rom_path)


def beat_key():
    """Which median is "time to beat": RA's softcore one, unless
    :data:`HARDCORE_TIME_TO_BEAT` asks for the hardcore one."""
    return "beat_hardcore" if HARDCORE_TIME_TO_BEAT else "beat"


#: Whether "time to beat" is RetroAchievements' hardcore median (issue 1172).
#: Off, it is the softcore one, and the hardcore one goes in the tooltip.
HARDCORE_TIME_TO_BEAT = False


#: The words of a median time, one key per unit (literal, so the i18n check sees them).
TIME_KEYS = {"hours": "achievements.time.hours", "minutes": "achievements.time.minutes"}


def duration_text(t, seconds):
    """``"5 h"`` or ``"45 min"`` for a median time; "" for none (issue 1172)."""
    parts = achievements_match.time_parts(seconds)
    if parts is None:
        return ""
    unit, value = parts
    return t(TIME_KEYS[unit], **{unit: value})


def _once(callback, *args):
    """Run ``callback`` from the idle loop exactly once, whatever it returns."""
    callback(*args)
    return False


def unlocked_at(item):
    """When ``item`` was unlocked (the hardcore date first), or None."""
    return item.get("earned_hardcore") or item.get("earned") or None


def compact_badges(items, limit):
    """The few achievements the details show side by side (issue 1040).

    The latest unlocks first, then the locked ones in RetroAchievements'
    order, ``limit`` at most. A stable sort keeps unlocks of the same moment
    in the set's own order.
    """
    unlocked = [item for item in items if unlocked_at(item)]
    unlocked.sort(key=lambda item: str(unlocked_at(item)), reverse=True)
    locked = [item for item in items if not unlocked_at(item)]
    return (unlocked + locked)[: max(0, int(limit))]


def format_date(value):
    """``2026-11-28 14:03:00`` -> ``2026-11-28``: the date of an unlock."""
    text = str(value or "").strip()
    return text.split(" ", 1)[0].split("T", 1)[0]
