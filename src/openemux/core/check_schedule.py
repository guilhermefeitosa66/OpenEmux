"""When each automatic online check last ran, and when it may run again (issue 1423).

Every start used to ask GitHub and the RetroArch buildbot the same questions
again -- is there a newer OpenEmux, have the optional cores been rebuilt, has
the buildbot rebuilt the installed cores -- so a developer, the pipeline's
devboxes and any player who opens the app often were soon rate limited (HTTP
429). Now each check records the time it last ran, success or failure, in
``online_checks.json`` beside the config, and the start-up asks again only
when :data:`CHECK_INTERVAL_SECONDS` have passed.

The new-version check is the exception (issue 1585): a release published
today must show on the next start, so the checks in :data:`EVERY_START` are
due at every start. They are still recorded, and a server's ``Retry-After``
still holds them; the update checker keeps the request cheap with an
``If-None-Match`` instead.

The rules:

* a missing, unreadable or malformed record counts as "never checked": the
  check runs once and is recorded;
* a record in the future (the clock was set back) counts as due;
* a 429 (or 503) carrying ``Retry-After`` is honoured: no request before that
  time, not even one the player asked for (:meth:`CheckSchedule.ensure_allowed`);
* a check the player starts by hand ignores the interval and refreshes the
  record (:meth:`CheckSchedule.record`).

What a check learnt can be kept with it (``result``), so the days in between
still show what the last check found.
"""

import json
import logging
import threading
import time
from datetime import datetime, timezone

from openemux.core.atomic_write import atomic_write_text
from openemux.core.state_recovery import quarantine_state_file

logger = logging.getLogger(__name__)

#: How long an automatic check waits after its last run: a week.
CHECK_INTERVAL_SECONDS = 7 * 24 * 60 * 60

#: The longest ``Retry-After`` taken at its word. A larger value (a typo on the
#: server, or a clock set back after it was recorded) is capped to this.
MAX_RETRY_AFTER_SECONDS = 30 * 24 * 60 * 60

#: The statuses whose ``Retry-After`` says when to come back. GitHub answers
#: its secondary rate limit with a 403 that carries one.
RETRY_AFTER_STATUSES = (403, 429, 503)

#: The checks, by the name their record is kept under.
APP_UPDATE = "app_update"
OPTIONAL_CORES = "optional_cores"
CORE_INDEX = "core_index"

#: The checks the week does not apply to: asked at every start, unless a
#: server's ``Retry-After`` holds them (issue 1585).
EVERY_START = frozenset({APP_UPDATE})

SCHEMA_VERSION = 1

#: One lock for the process: the checks record from their own threads.
_lock = threading.Lock()


class RateLimited(RuntimeError):
    """A request refused before it was made: the server asked to wait."""

    def __init__(self, until):
        self.until = until
        super().__init__(f"rate limited, retry after {_iso(until)}")


def _iso(timestamp):
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(value):
    """``value`` as a POSIX timestamp, or None when it is not an ISO date."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def retry_after_seconds(error, clock=time.time):
    """The wait a 429/503 asked for, in seconds, or None.

    Follows the exception's cause chain, since the HTTP error usually arrives
    wrapped (``ManifestError("download failed: ...") from exc``). The header is
    either a number of seconds or an HTTP date. GitHub's primary rate limit
    sends no ``Retry-After``: once it is spent (``X-RateLimit-Remaining: 0``)
    the wait runs until its ``X-RateLimit-Reset`` (issue 1585).
    """
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        if getattr(error, "code", None) in RETRY_AFTER_STATUSES:
            headers = getattr(error, "headers", None)
            if headers is None:
                return None
            wait = _parse_retry_after(headers.get("Retry-After"), clock)
            if wait is None:
                wait = _rate_limit_reset(headers, clock)
            return wait
        error = error.__cause__ or error.__context__
    return None


def _rate_limit_reset(headers, clock):
    """Seconds until a spent rate limit resets, or None while it is not spent."""
    if str(headers.get("X-RateLimit-Remaining", "")).strip() != "0":
        return None
    reset = str(headers.get("X-RateLimit-Reset", "")).strip()
    if not (reset.isascii() and reset.isdigit()):
        return None
    return max(0, int(reset) - int(clock()))


def _parse_retry_after(value, clock):
    if value is None:
        return None
    value = str(value).strip()
    # isascii too: isdigit() alone accepts "³", which int() refuses.
    if value.isascii() and value.isdigit():
        return int(value)
    # Here, not at the top: the module is imported on every start, and an
    # HTTP date is the rare case (issue #364 counts start-up imports).
    from email.utils import parsedate_to_datetime

    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when is None:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max(0, int(when.timestamp() - clock()))


class CheckSchedule:
    """The record of the automatic online checks, in one small JSON file."""

    def __init__(self, path, clock=time.time, interval=CHECK_INTERVAL_SECONDS):
        self.path = path
        self.clock = clock
        self.interval = interval

    # -- the file -------------------------------------------------------------
    def _load(self):
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            quarantine_state_file(self.path, exc)
            return {}
        checks = raw.get("checks") if isinstance(raw, dict) else None
        if not isinstance(checks, dict):
            return {}
        return {name: entry for name, entry in checks.items() if isinstance(entry, dict)}

    def _entry(self, name):
        with _lock:
            return self._load().get(name, {})

    # -- reading --------------------------------------------------------------
    def last_run(self, name):
        """When ``name`` last ran, as a timestamp, or None."""
        return _parse_iso(self._entry(name).get("last_run"))

    def blocked_until(self, name):
        """The time a server asked ``name`` to wait until, if still ahead; else None."""
        until = _parse_iso(self._entry(name).get("retry_until"))
        now = self.clock()
        if until is None or until <= now:
            return None
        return min(until, now + MAX_RETRY_AFTER_SECONDS)

    def due(self, name):
        """Whether the automatic check ``name`` should run now."""
        if self.blocked_until(name) is not None:
            logger.debug("online check %s: waiting for the server's Retry-After", name)
            return False
        if name in EVERY_START:
            return True
        last = self.last_run(name)
        now = self.clock()
        if last is None or last > now:
            return True
        if now - last >= self.interval:
            return True
        logger.debug("online check %s: ran %s, not due yet", name, _iso(last))
        return False

    def result(self, name):
        """What the last run of ``name`` kept, or None."""
        return self._entry(name).get("result")

    def ensure_allowed(self, name):
        """Raise :class:`RateLimited` while a server's ``Retry-After`` holds ``name``."""
        until = self.blocked_until(name)
        if until is not None:
            raise RateLimited(until)

    # -- writing --------------------------------------------------------------
    def record(self, name, error=None, result=None, keep_result=False):
        """Note that ``name`` just ran; ``error`` is what made it fail, if anything.

        A failure counts as a run: a check that failed does not ask again at
        every start. A ``Retry-After`` in ``error`` holds the check until then.
        ``result`` replaces what the last run kept, unless ``keep_result``.
        A refusal made before asking (``RateLimited``) is no run and changes
        nothing: a player's check refused under a wait must not push the next
        automatic one back. Never raises: a record that cannot be written only
        means one more check next time.
        """
        if isinstance(error, RateLimited):
            return
        now = self.clock()
        wait = retry_after_seconds(error, self.clock) if error is not None else None

        def _change(entry):
            entry["last_run"] = _iso(now)
            entry["ok"] = error is None
            if wait:
                entry["retry_until"] = _iso(now + min(wait, MAX_RETRY_AFTER_SECONDS))
            elif error is None:
                # A failure without a wait of its own keeps the one it was under.
                entry.pop("retry_until", None)
            if not keep_result:
                _set_result(entry, result)

        self._update(name, _change)
        if wait:
            logger.info("online check %s: the server asked to wait %ss", name, wait)

    def keep(self, name, result):
        """Replace what ``name`` keeps without counting a run (what an update left)."""
        self._update(name, lambda entry: _set_result(entry, result))

    def _update(self, name, change):
        with _lock:
            checks = self._load()
            entry = dict(checks.get(name, {}))
            change(entry)
            checks[name] = entry
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                atomic_write_text(
                    self.path,
                    json.dumps({"version": SCHEMA_VERSION, "checks": checks}, indent=2, sort_keys=True),
                )
            except OSError as exc:
                logger.warning("online checks: record not written: %s", exc)


def _set_result(entry, result):
    if result is None:
        entry.pop("result", None)
    else:
        entry["result"] = result


def schedule_for(config_manager, clock=time.time):
    """The schedule kept beside ``config_manager``'s config file."""
    return CheckSchedule(config_manager.store_path("online_checks"), clock=clock)


__all__ = [
    "APP_UPDATE",
    "CHECK_INTERVAL_SECONDS",
    "CORE_INDEX",
    "CheckSchedule",
    "EVERY_START",
    "MAX_RETRY_AFTER_SECONDS",
    "OPTIONAL_CORES",
    "RateLimited",
    "retry_after_seconds",
    "schedule_for",
]
