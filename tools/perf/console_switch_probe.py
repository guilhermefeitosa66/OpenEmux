#!/usr/bin/python3
"""How long a click on a console in the sidebar takes to show its games.

Runs the real app on the devbox display and selects sidebar rows from inside
the process, timing each switch from the selection to the first frame painted
after it (issue 1050):

* ``sync_ms``  -- the selection handler itself (what blocks the click);
* ``paint_ms`` -- until the frame that shows the new page has been painted,
  card binding and layout included;
* ``settle_ms`` -- until the main loop is idle again (a low-priority idle
  runs): what the switch queued for later included.

Every console is visited once (first visits), then once more (return visits),
then the first console's metadata revision is bumped and it is visited again.

    ./devbox/devbox.sh exec env DEVBOX_REPO=$PWD PROBE_VIEW=cartridge \\
        tools/perf/console_switch_probe.sh

Environment:

``PROBE_VIEW``      cover | cartridge | list (written to the config first)
``PROBE_ROUNDS``    how many return rounds (default 2)
``PROBE_PROFILE``   a path: cProfile of the switches, dumped there
``PROBE_PROFILE_KIND`` which switches it profiles: a prefix of their kind
                    (first, return, after-metadata; default: every one)
``PROBE_CONSOLES``  visit only the first N consoles (default: every one);
                    a few, to switch between pages kept within the card budget
``PROBE_RA``        1: simulate a RetroAchievements library (signed in, a fake
                    web API that answers slowly) and switch with a refresh in flight
``PROBE_EARLY``     1: start switching 300 ms after the window maps instead of
                    once start-up has settled, so the first switches meet the
                    start-up scan, the lookups and the checks (issue 1474)

One JSON object per line on stdout; a summary line at the end.
"""

import cProfile
import json
import os
import statistics
import sys
import threading
import time

sys.path.insert(0, os.environ.get("OPENEMUX_SRC", "src"))

from openemux.main import prepare_process  # noqa: E402

prepare_process()

from gi.repository import GLib  # noqa: E402

from openemux.app import OpenEmuxApplication  # noqa: E402
from openemux.core import achievements_sync, cheevos_hash  # noqa: E402

VIEW = os.environ.get("PROBE_VIEW", "cartridge")
ROUNDS = int(os.environ.get("PROBE_ROUNDS", "2"))
PROFILE = os.environ.get("PROBE_PROFILE")
PROFILE_KIND = os.environ.get("PROBE_PROFILE_KIND", "")
RA = os.environ.get("PROBE_RA") == "1"
CONSOLES = int(os.environ.get("PROBE_CONSOLES", "0"))
EARLY = os.environ.get("PROBE_EARLY") == "1"


def emit(**fields):
    print(json.dumps(fields), flush=True)


def rss_kb():
    with open("/proc/self/status", encoding="ascii") as handle:
        for line in handle:
            if line.startswith("VmRSS"):
                return int(line.split()[1])
    return 0


class FakeClient:
    """A RetroAchievements web API that knows every game and answers slowly.

    It answers with the progress the probe seeded, so a refresh changes
    nothing the cards show: what is measured is the refresh running, not
    every card losing its progress.
    """

    def __init__(self, games, delay=1.5):
        self.games = games
        self.delay = delay

    def game_list(self, console_id):
        time.sleep(self.delay)
        return {}, {}

    def completion_progress(self):
        time.sleep(self.delay)
        return self.games

    def game_progress(self, game_id):
        time.sleep(self.delay)
        return {}


def simulate_achievements(win):
    """Signed in, as far as the library can tell, with a slow fake API."""
    ach = win.achievements
    ach._enabled = True
    # Every ROM gets a cached hash and a game id, so the cards show progress.
    # The hash is stored at the file's real stamp and under its real console,
    # as hash_roms would, so the refresh does not hash the ROMs again and
    # finds every console's list fresh.
    cache = ach.cache
    games = {}
    indexes = {}
    for number, rom in enumerate(win._library_roms(), start=1):
        console_id = cheevos_hash.RA_CONSOLE_IDS.get(str(rom.get("console") or "").upper())
        stamp = achievements_sync._stamp(rom["path"])
        if console_id is None or stamp is None:
            continue
        digest = f"{number:032x}"
        cache.remember_hash(rom["path"], console_id, stamp, digest)
        indexes.setdefault(console_id, {})[digest] = number
        games[str(number)] = {"total": 40, "awarded": number % 41, "awarded_hardcore": 0}
    for console_id, index in indexes.items():
        cache.set_index(console_id, index, {str(v): 40 for v in index.values()}, time.time())
    cache.set_progress(games, time.time())
    ach._client = lambda: FakeClient(games)


class Probe:
    def __init__(self, app):
        self.app = app
        self.results = []
        self.queue = []
        self.profiler = cProfile.Profile() if PROFILE else None

    def wait_for_window(self):
        win = self.app.main_window
        if win is None or not win.get_mapped():
            return GLib.SOURCE_CONTINUE
        self.win = win
        # Let start-up settle (cover sync, scans, idles) before measuring --
        # unless start-up is what is being measured.
        GLib.timeout_add(300 if EARLY else 4000, self.start)
        return GLib.SOURCE_REMOVE

    def start(self):
        win = self.win
        if RA:
            simulate_achievements(win)
        consoles = [c for c in win.visible_consoles if win.pages.has(c)]
        if CONSOLES:
            consoles = consoles[:CONSOLES]
        emit(at="start", consoles=len(consoles), view=VIEW, rss_kb=rss_kb(), ra=RA, early=EARLY)
        first = [("first", c) for c in consoles]
        rounds = [(f"return{r}", c) for r in range(1, ROUNDS + 1) for c in consoles]
        self.queue = first + rounds
        if consoles:
            self.queue.append(("metadata-bump", "__bump__"))
            self.queue.append(("after-metadata", consoles[0]))
            self.queue.append(("away", consoles[1] if len(consoles) > 1 else consoles[0]))
        GLib.timeout_add(50 if EARLY else 300, self.next)
        return GLib.SOURCE_REMOVE

    def next(self):
        if not self.queue:
            self.finish()
            return GLib.SOURCE_REMOVE
        kind, console = self.queue.pop(0)
        if console == "__bump__":
            self.win.game_metadata.revision += 1
            GLib.timeout_add(300, self.next)
            return GLib.SOURCE_REMOVE
        if RA and kind.startswith("return") and not self.win.achievements.running:
            self.win.achievements.start_refresh(force=True)
        clock = self.win.get_frame_clock()
        t0 = time.perf_counter()
        profiling = self.profiler is not None and kind.startswith(PROFILE_KIND)
        if profiling:
            self.profiler.enable()
        self.win.sidebar.select(console)
        t_sync = time.perf_counter()
        state = {"handler": None, "settled": None}

        def settled():
            # The main loop has nothing left to do at a higher priority: the
            # idles the switch queued, the layout, the binding and the frame.
            state["settled"] = time.perf_counter()
            return GLib.SOURCE_REMOVE

        def painted(_clock):
            clock.disconnect(state["handler"])
            # Queued after the frame: before it, the clock waiting for its
            # tick leaves the loop idle and the switch would look settled.
            GLib.idle_add(settled, priority=GLib.PRIORITY_LOW)
            t_paint = time.perf_counter()
            if profiling:
                self.profiler.disable()
            grid = self.win.pages.grid_for(console)
            cards = len(getattr(grid, "_bound", {}) or {}) if grid is not None else 0
            record = {
                "kind": kind,
                "console": console,
                "sync_ms": round((t_sync - t0) * 1000, 1),
                "paint_ms": round((t_paint - t0) * 1000, 1),
                "cards": cards,
                "ra_running": bool(RA and self.win.achievements.running),
                "rss_kb": rss_kb(),
            }
            self.results.append(record)
            emit(**record)
            GLib.timeout_add(500, lambda: self.record_settle(record, t0, state))

        state["handler"] = clock.connect("after-paint", painted)
        self.win.queue_draw()
        return GLib.SOURCE_REMOVE

    def record_settle(self, record, t0, state):
        """``settle_ms``: until the main loop was idle after the switch."""
        if state["settled"] is None:
            return GLib.SOURCE_CONTINUE
        record["settle_ms"] = round((state["settled"] - t0) * 1000, 1)
        emit(kind=record["kind"], console=record["console"], settle_ms=record["settle_ms"])
        GLib.timeout_add(300, self.next)
        return GLib.SOURCE_REMOVE

    def finish(self):
        summary = {"at": "summary", "view": VIEW, "ra": RA, "rss_kb": rss_kb()}
        for kind in sorted({r["kind"] for r in self.results}):
            rows = [r for r in self.results if r["kind"] == kind]
            for key in ("sync_ms", "paint_ms", "settle_ms"):
                values = [r[key] for r in rows if key in r]
                if not values:
                    continue
                summary[f"{kind}_{key}_median"] = round(statistics.median(values), 1)
                summary[f"{kind}_{key}_max"] = max(values)
        emit(**summary)
        if self.profiler is not None:
            self.profiler.dump_stats(PROFILE)
        self.app.quit()


def main():
    os.environ.setdefault("OPENEMUX_NO_UPDATE_CHECK", "1")
    app = OpenEmuxApplication()
    probe = Probe(app)
    GLib.timeout_add(100, probe.wait_for_window)
    # A watchdog: a probe that hangs must not keep the devbox busy.
    threading.Timer(600, lambda: os._exit(3)).start()
    status = app.run([sys.argv[0]])
    os._exit(status)


if __name__ == "__main__":
    main()
