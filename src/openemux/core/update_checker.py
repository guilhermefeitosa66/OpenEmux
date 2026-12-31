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


def fetch_latest_release(api_url=DEFAULT_API_URL, timeout=DEFAULT_TIMEOUT, errors=None, cached=None):
    """
    Read the latest release from the GitHub API.

    Returns {"version": str, "url": str} or None when the check cannot be made.
    GitHub excludes drafts and pre-releases from this endpoint, so whatever it
    returns is a real release. A failure is appended to ``errors`` when given,
    so the caller can honour a ``Retry-After`` (issue 1423).

    ``cached`` is what the last check read. When it carries the ``etag``
    GitHub sent, the request is conditional (issue 1585): a ``304 Not
    Modified`` does not count against the rate limit and means the latest
    release is still ``cached``, which is returned. The release read keeps
    its own ``etag``, when GitHub sent one.
    """
    # Imported here, not at module scope: urllib.request brings http.client
    # and ssl with it -- ~13 ms of every launch -- and this is the only
    # thing in the module that speaks HTTP (issue #364).
    import urllib.error
    import urllib.request

    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "OpenEmux",
    }
    kept = _kept_release(cached)
    if kept is not None and kept.get("etag"):
        headers["If-None-Match"] = kept["etag"]
    request = urllib.request.Request(api_url, headers=headers)
    try:
        # Fixed https endpoint from config, not user input.
        with urllib.request.urlopen(request, timeout=timeout) as resp:  # nosec B310
            payload = json.loads(resp.read().decode("utf-8"))
            reply_headers = getattr(resp, "headers", None)
            etag = reply_headers.get("ETag") if reply_headers is not None else None
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        if getattr(exc, "code", None) == 304 and "If-None-Match" in headers:
            logger.info("update check: unchanged since the last check (latest=%s)", kept["version"])
            return kept
        logger.info("update check failed: %s", exc)
        if errors is not None:
            errors.append(exc)
        return None

    version = payload.get("tag_name") or payload.get("name")
    if not version:
        return None
    release = {"version": str(version), "url": payload.get("html_url") or DEFAULT_DOWNLOAD_URL}
    if isinstance(etag, str) and etag:
        release["etag"] = etag
    return release


def _kept_release(cached):
    """``cached`` as a release dict, or None when it does not name a version."""
    if not isinstance(cached, dict) or not isinstance(cached.get("version"), str):
        return None
    release = {"version": cached["version"], "url": cached.get("url") or DEFAULT_DOWNLOAD_URL}
    if isinstance(cached.get("etag"), str) and cached["etag"]:
        release["etag"] = cached["etag"]
    return release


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


def check_for_update(
    current_version, api_url=DEFAULT_API_URL, timeout=DEFAULT_TIMEOUT, outcome=None, cached=None
):
    """
    Returns {"version", "url"} when a newer release exists, otherwise None.

    Never raises: a failed check (offline, rate limited, API change) is simply
    "no update to report", since this runs unattended. ``outcome``, when
    given, is filled with the ``latest`` release read and the ``errors`` met.
    ``cached`` is what the last check read (see :func:`fetch_latest_release`).
    """
    errors = [] if outcome is None else outcome.setdefault("errors", [])
    latest = fetch_latest_release(api_url=api_url, timeout=timeout, errors=errors, cached=cached)
    if outcome is not None:
        outcome["latest"] = latest
    return _newer(latest, current_version)


def cached_update(schedule, current_version):
    """The newer release the last check found, while it is still newer; else None.

    While a ``Retry-After`` holds the check, or after one that failed, the
    banner still shows what the last good check found (issues 1423, 1442).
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
    asked while a ``Retry-After`` GitHub sent holds (issue 1423). The request
    is conditional on what the last check read (issue 1585). A check the
    player started passes ``on_error``, which then gets the failure instead
    of ``on_done`` getting None.
    """

    def _worker():
        result = None
        outcome = {"errors": [], "latest": None}
        try:
            cached = None
            if schedule is not None:
                schedule.ensure_allowed(APP_UPDATE)
                cached = schedule.result(APP_UPDATE)
            result = check_for_update(
                current_version, api_url=api_url, timeout=timeout, outcome=outcome, cached=cached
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
