""""Find the best settings": which Resolution a game holds at full speed (issue 1530).

Only ever on the user's request, and nothing is saved until they apply the
answer. The game runs a few times in a sandbox, uncapped and silent, at a few
candidate resolutions, and the highest one that keeps full speed with room
to spare is recommended.

How a run is measured: RetroArch stops by itself after ``--max-frames``
frames. Each candidate runs twice, at a short and at a long frame count, and
the difference in wall time over the difference in frames is the speed --
the boot, the core's start and the state load are in both runs and cancel
out. Vsync and audio sync are off, so a run goes as fast as the machine
draws it.

Where it is measured: from the game's newest save state (the automatic one or
a slot), staged as the entry state of a sandbox launch like a starting
point's (issue 1215); with none, from the start of the game, and the result
says so. The sandbox takes the battery saves and the states; achievements,
the history list, auto-save and saving RetroArch's config are off; and the
run never goes through the game session, so no play time or history is
recorded. Every file the runs write is removed after each one.

"Full speed with room to spare" is ``HEADROOM`` times the console's 60
frames a second: an average that stands in for the slowest moments.

Widget-free, one test file: the repo's core-module convention.
"""

import logging
import math
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from openemux.core import save_states, starting_points

logger = logging.getLogger(__name__)

#: The frame rate the consoles draw at (PAL games ask for less).
TARGET_FPS = 60
#: How far above it a candidate must run to be recommended.
HEADROOM = 1.25
#: The two frame counts of a candidate's runs.
SHORT_FRAMES = 120
LONG_FRAMES = 720
#: At most this many candidates, spread from the original to the screen's.
MAX_CANDIDATES = 6
#: A run that has not ended by then is stopped and the test fails.
RUN_TIMEOUT_S = 180
#: The entry slot of a run; its state goes to the sandbox, never a real slot.
ENTRY_SLOT = 0

#: Why the recommendation is what it is: the i18n keys of the reason.
REASON_LIMIT = "graphics.find.reason.limit"
REASON_SCREEN = "graphics.find.reason.screen"
REASON_NONE = "graphics.find.reason.none"


class BenchLaunch:
    """What one measuring run adds to a launch (``RetroArchLauncher``'s ``bench``)."""

    def __init__(self, options, max_frames):
        #: The candidate, in the core's own keys: written over the game's.
        self.options = dict(options)
        self.max_frames = int(max_frames)
        #: Every file the launch wrote, for :meth:`cleanup`.
        self.files = []
        self.log_path = None

    def overrides(self):
        """Config keys of the run: uncapped, silent, and nothing of the player's touched."""
        return {
            "video_vsync": '"false"',
            "audio_sync": '"false"',
            "audio_enable": '"false"',
            "vrr_runloop_enable": '"false"',
            "fastforward_ratio": '"0.0"',
            "pause_nonactive": '"false"',
            "cheevos_enable": '"false"',
            "history_list_enable": '"false"',
            "config_save_on_exit": '"false"',
            "savestate_auto_save": '"false"',
            "savestate_auto_load": '"false"',
            "video_fullscreen": '"false"',
        }

    def cli_args(self):
        return [f"--max-frames={self.max_frames}"]

    def cleanup(self):
        """Remove every file the launch wrote; one that will not go is logged."""
        for path in self.files:
            try:
                Path(path).unlink(missing_ok=True)
            except OSError as exc:
                logger.warning("graphics test: cannot remove %s: %s", path, exc)
        self.files = []


def candidates(option, screen_width, limit=MAX_CANDIDATES):
    """The resolutions worth measuring on a screen ``screen_width`` wide.

    From the first value up to the widest that is not wider than the screen
    (the first one always), and at most ``limit`` of them, spread evenly with
    the first and the last kept.
    """
    fitting = [value for value in option.values if option.sizes[value][0] <= screen_width]
    if not fitting:
        fitting = option.values[:1]
    if len(fitting) <= limit:
        return fitting
    step = (len(fitting) - 1) / (limit - 1)
    return [fitting[round(index * step)] for index in range(limit)]


def speed(short_seconds, long_seconds, frames=LONG_FRAMES - SHORT_FRAMES):
    """Frames a second between the two runs; infinite when no time passed."""
    elapsed = long_seconds - short_seconds
    if elapsed <= 0:
        return math.inf
    return frames / elapsed


def holds(fps):
    """Is ``fps`` full speed with room to spare?"""
    return fps >= TARGET_FPS * HEADROOM


@dataclass
class Recommendation:
    """What the test found, for the user to apply or not."""

    key: str
    value: str
    current: str
    reason: str
    #: Format arguments of the reason: values, not labels (the UI names them).
    reason_values: dict = field(default_factory=dict)
    measured: dict = field(default_factory=dict)
    from_state: bool = False


def recommend(option, measured, tried, current, from_state=False):
    """The highest candidate that held, and why.

    ``measured`` is ``{value: fps}`` of the candidates run, ``tried`` their
    order (low to high), ``current`` the value in effect now.
    """
    held = [value for value in tried if value in measured and holds(measured[value])]
    if not held:
        return Recommendation(
            option.key, tried[0], current, REASON_NONE, {"value": tried[0]}, dict(measured), from_state
        )
    best = held[-1]
    later = tried[tried.index(best) + 1:]
    missed = [value for value in later if value in measured]
    if missed:
        return Recommendation(
            option.key, best, current, REASON_LIMIT, {"value": best, "missed": missed[0]}, dict(measured), from_state
        )
    return Recommendation(option.key, best, current, REASON_SCREEN, {"value": best}, dict(measured), from_state)


def newest_state(states_dir, rom_path):
    """The game's newest save state, the automatic one included, or ``None``."""
    found = [state.path for state in save_states.list_states(states_dir, rom_path)]
    auto = save_states.auto_state_path(states_dir, rom_path)
    if auto is not None:
        found.append(auto)
    newest = None
    newest_time = None
    for path in found:
        try:
            mtime = Path(path).stat().st_mtime
        except OSError:
            continue
        if newest_time is None or mtime > newest_time:
            newest, newest_time = Path(path), mtime
    return newest


#: The answer of a test that stopped on something unexpected.
ERROR_OTHER = "graphics.find.error.other"


class BenchFailed(Exception):
    """A run did not start or did not end well: ``key`` says which, for the UI."""

    def __init__(self, key, detail=""):
        super().__init__(detail or key)
        self.key = key
        self.detail = detail


class GraphicsBench:
    """One "Find the best settings" test of one game.

    ``launch(bench_launch, entry)`` starts a run and returns ``(process,
    error)``, as ``RetroArchLauncher.launch_process`` does. ``on_progress(
    index, total, value)`` is called as each candidate starts, ``on_done(
    recommendation, error_key)`` once at the end -- both from the test's own
    thread when started with :meth:`start`. A cancelled test reports
    ``(None, None)``.
    """

    def __init__(
        self, launch, option, tried, current, sandbox_dir, rom_path, console,
        state=None, cards=None, on_progress=None, on_done=None, clock=time.monotonic,
        timeout=RUN_TIMEOUT_S,
    ):
        self._launch = launch
        self.option = option
        self.tried = list(tried)
        self.current = current
        self.sandbox = starting_points.SaveSandbox(sandbox_dir)
        self.rom_path = rom_path
        self.console = console
        self.state = state
        self.cards = cards
        self._on_progress = on_progress or (lambda *_args: None)
        self._on_done = on_done or (lambda *_args: None)
        self._clock = clock
        self._timeout = timeout
        self._cancelled = threading.Event()
        self._lock = threading.Lock()
        self._process = None
        self._thread = None

    @property
    def cancelled(self):
        return self._cancelled.is_set()

    def start(self):
        self._thread = threading.Thread(target=self.run, name="graphics-test", daemon=True)
        self._thread.start()
        return self._thread

    def cancel(self):
        """Stop now: the running game is killed and nothing is recommended."""
        self._cancelled.set()
        with self._lock:
            process = self._process
        if process is not None:
            _stop(process)

    def run(self):
        """The whole test; ``on_done`` is always called, the sandbox always removed."""
        try:
            recommendation = self._measure()
        except BenchFailed as exc:
            logger.warning("graphics test failed: %s %s", exc.key, exc.detail)
            self._on_done(None, None if self.cancelled else exc.key)
            return
        except Exception:
            # Anything else (a sandbox copy on a full disk, a process that
            # would not die): still an answer, or the window keeps waiting
            # for a test that is gone and refuses every launch.
            logger.exception("graphics test stopped on an error")
            self._on_done(None, None if self.cancelled else ERROR_OTHER)
            return
        finally:
            self.sandbox.discard()
        self._on_done(recommendation, None)

    def _measure(self):
        self.sandbox.prepare(self.rom_path, self.console, self.cards)
        entry = starting_points.EntryLaunch(
            slot=ENTRY_SLOT, state=self.state, sandbox=self.sandbox.directory, hardcore_off=True,
        )
        measured = {}
        for index, value in enumerate(self.tried):
            self._on_progress(index, len(self.tried), value)
            options = self.option.writes.get(value) or {self.option.key: value}
            short = self._run(options, SHORT_FRAMES, entry)
            long = self._run(options, LONG_FRAMES, entry)
            measured[value] = speed(short, long)
            logger.info("graphics test: %s=%s runs at %.1f fps", self.option.key, value, measured[value])
            if not holds(measured[value]):
                # Higher only asks more of the machine.
                break
        return recommend(self.option, measured, self.tried, self.current, from_state=self.state is not None)

    def _run(self, options, frames, entry):
        """One run, timed; raises :class:`BenchFailed`."""
        if self.cancelled:
            raise BenchFailed("cancelled")
        bench = BenchLaunch(options, frames)
        started = self._clock()
        try:
            process, error = self._launch(bench, entry)
            if process is None:
                raise BenchFailed("graphics.find.error.launch", error or "")
            with self._lock:
                self._process = process
            if self.cancelled:
                _stop(process)
            try:
                code = process.wait(timeout=self._timeout)
            except subprocess.TimeoutExpired:
                _stop(process)
                raise BenchFailed("graphics.find.error.timeout") from None
            finally:
                with self._lock:
                    self._process = None
                _close_log(process)
            if self.cancelled:
                raise BenchFailed("cancelled")
            if code != 0:
                raise BenchFailed("graphics.find.error.exit", f"exit code {code}")
            return self._clock() - started
        finally:
            bench.cleanup()


def _stop(process):
    """Terminate, then kill: the test leaves no process behind."""
    try:
        process.terminate()
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)
    except OSError as exc:
        logger.debug("graphics test: process already gone: %s", exc)


def _close_log(process):
    handle = getattr(process, "_openemux_log_handle", None)
    if handle is not None:
        try:
            handle.close()
        except OSError:
            pass


__all__ = [
    "BenchFailed",
    "BenchLaunch",
    "GraphicsBench",
    "HEADROOM",
    "Recommendation",
    "TARGET_FPS",
    "candidates",
    "holds",
    "newest_state",
    "recommend",
    "speed",
]
