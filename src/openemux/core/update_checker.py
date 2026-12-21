"""
Checks GitHub for a newer OpenEmux release.

Pure core logic: the check runs on a worker thread and reports back through a
callback, which fires on that worker thread. Marshalling to the GTK main loop is
the UI layer's job, same as openemux.core.cover_sync.
"""

import json
import logging
import re
from threading import Thread

from openemux.core.check_schedule import APP_UPDATE

logger = logging.getLogger(__name__)

DEFAULT_API_URL = "https://api.github.com/repos/guilhermefeitosa66/OpenEmux/releases/latest"
DEFAULT_DOWNLOAD_URL = "https://github.com/guilhermefeitosa66/OpenEmux/releases/latest"
DEFAULT_TIMEOUT = 10

_VERSION_RE = re.compile(r"(\d+(?:\.\d+)*)")


def parse_version(value):
    """Turn "v1.2.3" / "1.2.3" / "OpenEmux 1.2" into a comparable tuple."""
    match = _VERSION_RE.search(str(value or ""))
    if not match:
        return None
    return tuple(int(part) for part in match.group(1).split("."))


def is_newer(candidate, current):
    """True when `candidate` is a strictly newer version than `current`."""
    new = parse_version(candidate)
    old = parse_version(current)
    if new is None or old is None:
        return False
    # Pad so 1.2 and 1.2.0 compare equal instead of by length.
    size = max(len(new), len(old))
    new += (0,) * (size - len(new))
    old += (0,) * (size - len(old))
    return new > old


def fetch_latest_release(api_url=DEFAULT_API_URL, timeout=DEFAULT_TIMEOUT, errors=None):
    """
    Read the latest release from the GitHub API.

    Returns {"version": str, "url": str} or None when the check cannot be made.
    GitHub excludes drafts and pre-releases from this endpoint, so whatever it
    returns is a real release. A failure is appended to ``errors`` when given,
    so the caller can honour a ``Retry-After`` (issue 1423).
    """
    # Imported here, not at module scope: urllib.request brings http.client
    # and ssl with it -- ~13 ms of every launch -- and this is the only
    # thing in the module that speaks HTTP (issue #364).
    import urllib.error
    import urllib.request

    request = urllib.request.Request(
        api_url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "OpenEmux",
        },
    )
    try:
        # Fixed https endpoint from config, not user input.
        with urllib.request.urlopen(request, timeout=timeout) as resp:  # nosec B310
            payload = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        logger.info("update check failed: %s", exc)
        if errors is not None:
            errors.append(exc)
        return None

    version = payload.get("tag_name") or payload.get("name")
    if not version:
        return None
    return {"version": str(version), "url": payload.get("html_url") or DEFAULT_DOWNLOAD_URL}


def _newer(release, current_version):
    """``release`` when it is newer than ``current_version``, else None."""
    if not release:
        return None
    if not is_newer(release["version"], current_version):
        logger.info(
            "update check: up to date (current=%s latest=%s)", current_version, release["version"]
        )
        return None
    logger.info(
        "update check: newer release available (current=%s latest=%s)",
        current_version,
        release["version"],
    )
    return release


def check_for_update(current_version, api_url=DEFAULT_API_URL, timeout=DEFAULT_TIMEOUT, outcome=None):
    """
    Returns {"version", "url"} when a newer release exists, otherwise None.

    Never raises: a failed check (offline, rate limited, API change) is simply
    "no update to report", since this runs unattended. ``outcome``, when
    given, is filled with the ``latest`` release read and the ``errors`` met.
    """
    errors = [] if outcome is None else outcome.setdefault("errors", [])
    latest = fetch_latest_release(api_url=api_url, timeout=timeout, errors=errors)
    if outcome is not None:
        outcome["latest"] = latest
    return _newer(latest, current_version)


def cached_update(schedule, current_version):
    """The newer release the last check found, while it is still newer; else None.

    Between two weekly checks (issue 1423) the banner still shows what the
    last one found, without asking GitHub again.
    """
    release = schedule.result(APP_UPDATE)
    if not isinstance(release, dict) or not isinstance(release.get("version"), str):
        return None
    if not is_newer(release["version"], current_version):
        return None
    return {"version": release["version"], "url": release.get("url") or DEFAULT_DOWNLOAD_URL}


def check_for_update_async(
    current_version,
    on_done,
    api_url=DEFAULT_API_URL,
    timeout=DEFAULT_TIMEOUT,
    schedule=None,
    on_error=None,
):
    """Run the check on a daemon thread; the callback fires on that thread.

    With a ``schedule`` (:mod:`openemux.core.check_schedule`) the run is
    recorded, failed or not, with the latest release it read, and nothing is
    asked while a ``Retry-After`` GitHub sent holds (issue 1423). A check the
    player started passes ``on_error``, which then gets the failure instead
    of ``on_done`` getting None.
    """

    def _worker():
        result = None
        outcome = {"errors": [], "latest": None}
        try:
            if schedule is not None:
                schedule.ensure_allowed(APP_UPDATE)
            result = check_for_update(
                current_version, api_url=api_url, timeout=timeout, outcome=outcome
            )
        except Exception as exc:  # never let a startup check break the app
            logger.info("update check crashed: %s", exc)
            outcome["errors"].append(exc)
        if schedule is not None:
            errors = outcome["errors"]
            # A failed check keeps what the last good one found.
            schedule.record(
                APP_UPDATE,
                error=errors[0] if errors else None,
                result=outcome["latest"],
                keep_result=bool(errors),
            )
        if outcome["errors"] and on_error is not None:
            on_error(outcome["errors"][0])
        elif on_done:
            on_done(result)

    Thread(target=_worker, daemon=True).start()
