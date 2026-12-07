"""Filling in game metadata from ScreenScraper (issue 1024).

Pure orchestration, no GTK: which games to ask about, one request at a time
through the same throttle and quota latch the cover sync uses, and what to
keep from each answer. The window runs :func:`run_lookup` in a thread with
the task banner on top.

ScreenScraper is the only source in this round, and it only runs while the
user has it on as an artwork provider: no new account, no new host. What it
answers fills *empty* fields only; a value the user typed survives unless
they ask to look a game up again and confirm.
"""

import logging
from datetime import datetime, timezone

from openemux.core import rom_naming, screenscraper
from openemux.core.cover_sync import screenscraper_credentials
from openemux.core.game_metadata import (
    LOOKUP_ERROR,
    LOOKUP_FOUND,
    LOOKUP_NOT_FOUND,
    is_rom_hack,
    route_hack_version,
)

logger = logging.getLogger(__name__)

PROVIDER_ID = "screenscraper"


def provider_enabled(sync_settings):
    """Whether the user has ScreenScraper on as an artwork provider."""
    for entry in (sync_settings or {}).get("providers") or ():
        if entry.get("id") == PROVIDER_ID:
            return bool(entry.get("enabled", True))
    return False


#: Why a lookup cannot run, for the message the user sees.
UNAVAILABLE_OFF = "off"
UNAVAILABLE_NO_ACCOUNT = "no_account"


def unavailable_reason(sync_settings):
    """None when a lookup can run; else ``UNAVAILABLE_OFF`` (the user turned
    ScreenScraper off) or ``UNAVAILABLE_NO_ACCOUNT`` (no developer credential:
    a build from source without one, and no account of the user's own)."""
    if not provider_enabled(sync_settings):
        return UNAVAILABLE_OFF
    if not screenscraper_credentials(sync_settings).is_usable():
        return UNAVAILABLE_NO_ACCOUNT
    return None


def lookup_available(sync_settings):
    """On, and with the developer credential every request needs."""
    return unavailable_reason(sync_settings) is None


def pending_automatic(roms, store, since, known=None):
    """The games the automatic pass should ask about.

    Only games new to the library -- not among the ``known`` paths the
    library held before the scan -- added after ``since`` (when this version
    first ran, see ``ConfigManager.ensure_metadata_lookup_since``) and never
    looked up. Upgrading with a large library must not spend the user's daily
    quota behind their back, and a file's ``added`` stamp alone is its ctime,
    which a ``chown`` or a restored backup moves for every game. The rest is
    one "Look up game info" away.
    """
    if not since:
        return []
    known = known or ()
    return [
        rom
        for rom in roms
        if rom["path"] not in known
        and float(rom.get("added") or 0.0) >= since
        and store.lookup(rom["path"]) is None
    ]


def _now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def fetch_fields(rom, sync_settings, quota=None, opener=None, hack=False):
    """Ask ScreenScraper about one game without writing anything.

    Returns ``(fields, record)``: the fields it knows (never the title) and
    the lookup record to keep (``status``, ``by``, ``at``). For a ROM hack
    (``hack``, ScreenScraper's own flag or a hack tag in the file name) the
    version found is the hack's and comes back as ``hack_version`` (issue
    1086). A ROM patch (issue 1169) is a hack, looked up by name: its own
    file's checksum identifies nothing.
    """
    patch = bool(rom.get("patch"))
    hack = hack or patch
    fields, by, status = screenscraper.lookup_game_metadata(
        screenscraper_credentials(sync_settings or {}),
        rom["console"],
        rom.get("name") or "",
        rom_path=None if patch else rom.get("path"),
        region_priority=(sync_settings or {}).get("region_priority"),
        opener=opener,
        quota=quota,
    )
    if by:
        record = {"status": LOOKUP_FOUND, "by": by, "at": _now()}
    elif status == screenscraper.STATUS_NOT_FOUND:
        record = {"status": LOOKUP_NOT_FOUND, "at": _now()}
    else:
        record = {"status": LOOKUP_ERROR, "at": _now()}
    fields = {key: value for key, value in fields.items() if key != "title"}
    if by and (patch or rom_naming.has_hack_tag(rom.get("name") or "")):
        fields["rom_hack"] = "1"
    return route_hack_version(fields, hack), record


def lookup_one(rom, store, sync_settings, overwrite=False, quota=None, opener=None):
    """Look one game up and fold the answer in. Returns ``(changed, record)``.

    ``changed`` is the list of fields written; ``record`` the lookup record
    kept on the game (``status``, ``by``, ``at``). A request that never got
    an answer (quota, network, refusal) is recorded as an error, so the
    automatic pass does not ask again; "Look up game info" does.
    """
    fields, record = fetch_fields(
        rom, sync_settings, quota=quota, opener=opener, hack=is_rom_hack(store.get(rom["path"]))
    )
    changed = store.merge_lookup(rom["path"], fields, lookup=record, overwrite=overwrite)
    return changed, record


def fetch_many(roms, sync_settings, should_cancel=None, progress=None, opener=None):
    """Ask about every game of ``roms`` for the bulk editor (issue 1029).

    Unlike :func:`run_lookup`, nothing is written: the answers come back for
    the editor to preview and keep on Apply. Returns ``(fields_by_path,
    records_by_path, summary)``; the summary is :func:`run_lookup`'s, with
    ``filled`` the number of games with something to offer.
    """
    run = screenscraper.ScreenScraperRun()
    total = len(roms)
    found = {}
    records = {}
    summary = {"done": 0, "total": total, "found": 0, "filled": 0, "cancelled": False}
    for rom in roms:
        if should_cancel and should_cancel():
            summary["cancelled"] = True
            break
        if run.closed:
            break
        fields, record = fetch_fields(rom, sync_settings, quota=run, opener=opener)
        records[str(rom["path"])] = record
        summary["done"] += 1
        if record["status"] == LOOKUP_FOUND:
            summary["found"] += 1
        if fields:
            found[str(rom["path"])] = fields
            summary["filled"] += 1
        if progress:
            progress(summary["done"], total)
    summary["problem"] = run.worst_problem(labels=True)
    logger.info(
        "bulk metadata lookup: done=%d total=%d found=%d cancelled=%s problem=%s",
        summary["done"],
        total,
        summary["found"],
        summary["cancelled"],
        summary["problem"],
    )
    return found, records, summary


def run_lookup(roms, store, sync_settings, should_cancel=None, progress=None, opener=None):
    """Look every game of ``roms`` up, in order. Returns a summary dict.

    ``progress(done, total)`` is called after each game; ``should_cancel()``
    is checked before each one. The run stops early when the quota latch
    closes. The summary: ``done``, ``total``, ``found``, ``filled`` (games
    with at least one field written), ``cancelled`` and ``problem`` (a
    ``screenscraper.PROBLEM_*`` or None).
    """
    run = screenscraper.ScreenScraperRun()
    total = len(roms)
    summary = {"done": 0, "total": total, "found": 0, "filled": 0, "cancelled": False}
    for rom in roms:
        if should_cancel and should_cancel():
            summary["cancelled"] = True
            break
        if run.closed:
            break
        changed, record = lookup_one(rom, store, sync_settings, quota=run, opener=opener)
        summary["done"] += 1
        if record["status"] == LOOKUP_FOUND:
            summary["found"] += 1
        if changed:
            summary["filled"] += 1
        if progress:
            progress(summary["done"], total)
    summary["problem"] = run.worst_problem(labels=True)
    logger.info(
        "metadata lookup: done=%d total=%d found=%d filled=%d cancelled=%s problem=%s",
        summary["done"],
        total,
        summary["found"],
        summary["filled"],
        summary["cancelled"],
        summary["problem"],
    )
    return summary
