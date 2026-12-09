"""Filling in game metadata from its sources (issues 1024 and 1217).

Pure orchestration, no GTK: which games to ask about, which sources to ask
(``core/metadata_sources/``, in the user's order), and what to keep from each
answer. The window runs :func:`run_lookup` in a thread with the task banner
on top.

The sources are asked in the order of Settings ▸ Library ▸ Game info, and the
first one with a value fills each field: ScreenScraper, then the offline
database, by default. What they answer fills *empty* fields only; a value
the user typed survives unless they ask to look a game up again and confirm.
ScreenScraper's quota is spent through the same throttle and latch the cover
sync uses.
"""

import logging
from datetime import datetime, timezone

from openemux.core import metadata_sources, rom_naming
from openemux.core.game_metadata import (
    LOOKUP_FOUND,
    is_rom_hack,
    route_hack_version,
)
from openemux.core.metadata_sources import (
    SOURCE_LIBRETRO,
    SOURCE_SCREENSCRAPER,
    UNAVAILABLE_NO_ACCOUNT,
    UNAVAILABLE_NO_DATA,
    UNAVAILABLE_OFF,
    UNAVAILABLE_SIGNED_OUT,
    GameQuery,
)

logger = logging.getLogger(__name__)

PROVIDER_ID = SOURCE_SCREENSCRAPER


def usable_sources(settings):
    """The sources a lookup asks now, in order: on, and able to run."""
    sources = []
    for source_id in metadata_sources.enabled_ids(settings):
        source = metadata_sources.get_source(source_id)
        if source.unavailable(settings or {}) is None:
            sources.append(source)
    return sources


def unavailable_reason(settings):
    """None when a lookup can run; else why not, for the message the user sees.

    ``UNAVAILABLE_OFF``: every source is off. ``UNAVAILABLE_NO_ACCOUNT``:
    ScreenScraper is the only one on and has no developer credential (a build
    from source without one). ``UNAVAILABLE_SIGNED_OUT``: RetroAchievements
    is on but nobody is signed in. ``UNAVAILABLE_NO_DATA``: only the offline
    database is on, and its file is missing. With several sources on and
    none able to run, the first of those reasons wins.
    """
    enabled = metadata_sources.enabled_ids(settings)
    if not enabled:
        return UNAVAILABLE_OFF
    reasons = [metadata_sources.get_source(source_id).unavailable(settings or {}) for source_id in enabled]
    if None in reasons:
        return None
    for reason in (UNAVAILABLE_NO_ACCOUNT, UNAVAILABLE_SIGNED_OUT):
        if reason in reasons:
            return reason
    return UNAVAILABLE_NO_DATA


def lookup_available(settings):
    """At least one source is on and able to run."""
    return unavailable_reason(settings) is None


def new_runs(settings):
    """One run's state per source (ScreenScraper's quota latch)."""
    return {source.id: source.new_run() for source in usable_sources(settings)}


def worst_problem(runs):
    """What went wrong in a run, for the banner: ScreenScraper's problem."""
    for source_id, run in (runs or {}).items():
        problem = metadata_sources.get_source(source_id).problem(run)
        if problem:
            return problem
    return None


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


def fetch_fields(rom, settings, quota=None, opener=None, hack=False, ids=None, runs=None):
    """Ask every usable source about one game without writing anything.

    Returns ``(fields, record)``: the fields found, first source first (never
    the title), and the record to keep -- ``{"sources": {source id: {status,
    by, at}}, "ids": {source id: id}, "fields": {field: source id}}``.
    ``ids`` are the game's known source ids (ScreenScraper is asked by its id
    when it has one); ``runs`` the run's state per source (:func:`new_runs`),
    ``quota`` ScreenScraper's alone, as before there were sources. For a ROM
    hack (``hack``, ScreenScraper's own flag or a hack tag in the file name)
    the version found is the hack's and comes back as ``hack_version``
    (issue 1086). A ROM patch (issue 1169) is a hack, looked up by name: its
    own file's checksum identifies nothing, so no source is given its path.
    """
    patch = bool(rom.get("patch"))
    hack = hack or patch
    runs = dict(runs) if runs is not None else {}
    if quota is not None:
        runs[SOURCE_SCREENSCRAPER] = quota
    game = GameQuery(rom["console"], rom.get("name") or "", None if patch else rom.get("path"))
    fields, by_field, outcomes, found_ids = {}, {}, {}, {}
    for source in usable_sources(settings):
        if source.id not in runs:
            runs[source.id] = source.new_run()
        if getattr(runs[source.id], "closed", False):
            # Out of quota earlier in this run: not asked, so nothing is
            # recorded and the game stays a candidate for a later pass.
            continue
        if all(field in fields for field in source.fields):
            # Everything it could give, a source above already gave: asking
            # would only spend a request (RetroAchievements, issue 1217).
            continue
        answer = source.lookup(game, ids or {}, runs[source.id], settings=settings or {}, opener=opener)
        outcome = {"status": answer.status, "at": _now()}
        if answer.by:
            outcome["by"] = answer.by
        outcomes[source.id] = outcome
        found_ids.update(answer.ids)
        for field, value in answer.fields.items():
            if field != "title" and value and field not in fields:
                fields[field] = value
                by_field[field] = source.id
    if outcomes.get(SOURCE_SCREENSCRAPER, {}).get("by") and (patch or rom_naming.has_hack_tag(rom.get("name") or "")):
        fields["rom_hack"] = "1"
        by_field["rom_hack"] = SOURCE_SCREENSCRAPER
    routed = route_hack_version(fields, hack)
    if "version" in by_field and "version" not in routed:
        by_field.setdefault("hack_version", by_field.pop("version"))
    record = {"sources": outcomes, "ids": found_ids, "fields": {f: by_field[f] for f in routed if f in by_field}}
    return routed, record


def lookup_one(rom, store, settings, overwrite=False, quota=None, opener=None, runs=None):
    """Look one game up and fold the answer in. Returns ``(changed, record)``.

    ``changed`` is the list of fields written; ``record`` what
    :func:`fetch_fields` returned to keep. A source that never answered
    (quota, network, refusal) is recorded as an error, so the automatic pass
    does not ask again; "Look up game info" does.
    """
    path = rom["path"]
    fields, record = fetch_fields(
        rom,
        settings,
        quota=quota,
        opener=opener,
        hack=is_rom_hack(store.get(path)),
        ids=store.ids(path),
        runs=runs,
    )
    changed = store.merge_lookup(path, fields, lookup=record, overwrite=overwrite)
    return changed, record


def _count(summary, record, changed):
    """Add one game's outcome to a run's summary."""
    summary["done"] += 1
    found = [
        source
        for source, outcome in (record.get("sources") or {}).items()
        if outcome.get("status") == LOOKUP_FOUND
    ]
    if found:
        summary["found"] += 1
    if changed:
        summary["filled"] += 1
        if found and set(found) <= {SOURCE_LIBRETRO}:
            # Filled by the offline database alone: ScreenScraper off, out of
            # quota, unreachable or not knowing the game, and no other online
            # source (RetroAchievements, issue 1217) giving anything either.
            summary["offline"] += 1


def _new_summary(total):
    return {"done": 0, "total": total, "found": 0, "filled": 0, "offline": 0, "cancelled": False}


def fetch_many(roms, settings, should_cancel=None, progress=None, opener=None, store=None):
    """Ask about every game of ``roms`` for the bulk editor (issue 1029).

    Unlike :func:`run_lookup`, nothing is written: the answers come back for
    the editor to preview and keep on Apply. Returns ``(fields_by_path,
    records_by_path, summary)``; the summary is :func:`run_lookup`'s, with
    ``filled`` the number of games with something to offer. ``store`` gives
    each game's known source ids.
    """
    runs = new_runs(settings)
    total = len(roms)
    found = {}
    records = {}
    summary = _new_summary(total)
    for rom in roms:
        if should_cancel and should_cancel():
            summary["cancelled"] = True
            break
        if _quota_closed(runs):
            break
        path = rom["path"]
        ids = store.ids(path) if store is not None else {}
        fields, record = fetch_fields(rom, settings, opener=opener, ids=ids, runs=runs)
        records[str(path)] = record
        if fields:
            found[str(path)] = fields
        _count(summary, record, fields)
        if progress:
            progress(summary["done"], total)
    summary["problem"] = worst_problem(runs)
    logger.info(
        "bulk metadata lookup: done=%d total=%d found=%d offline=%d cancelled=%s problem=%s",
        summary["done"],
        total,
        summary["found"],
        summary["offline"],
        summary["cancelled"],
        summary["problem"],
    )
    return found, records, summary


def _quota_closed(runs):
    """Whether the run should stop: ScreenScraper's quota ran out and it was
    the only source asked."""
    run = runs.get(SOURCE_SCREENSCRAPER)
    return run is not None and run.closed and len(runs) == 1


def run_lookup(roms, store, settings, should_cancel=None, progress=None, opener=None):
    """Look every game of ``roms`` up, in order. Returns a summary dict.

    ``progress(done, total)`` is called after each game; ``should_cancel()``
    is checked before each one. The run stops early when ScreenScraper's
    quota latch closes and no other source is on; with the offline database
    on it goes on without ScreenScraper. The summary: ``done``, ``total``,
    ``found``, ``filled`` (games with at least one field written),
    ``offline`` (games filled by the offline database alone), ``cancelled``
    and ``problem`` (a ``screenscraper.PROBLEM_*`` or None).
    """
    runs = new_runs(settings)
    total = len(roms)
    summary = _new_summary(total)
    for rom in roms:
        if should_cancel and should_cancel():
            summary["cancelled"] = True
            break
        if _quota_closed(runs):
            break
        changed, record = lookup_one(rom, store, settings, opener=opener, runs=runs)
        _count(summary, record, changed)
        if progress:
            progress(summary["done"], total)
    summary["problem"] = worst_problem(runs)
    logger.info(
        "metadata lookup: done=%d total=%d found=%d filled=%d offline=%d cancelled=%s problem=%s",
        summary["done"],
        total,
        summary["found"],
        summary["filled"],
        summary["offline"],
        summary["cancelled"],
        summary["problem"],
    )
    return summary
