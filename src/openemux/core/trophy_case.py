"""The Trophy Case (issue 1476): the games the player mastered or completed.

A game is in it when its play status says Mastered or Completed, or when the
RetroAchievements award the cache already holds says so. The page only reads:
a status the user chose is never changed here, and nothing is fetched.

Two groups, Mastered then Completed, each newest first. A game that qualifies
for both is under Mastered only. Two files of the same RetroAchievements game
(two regions of one set) are listed once.

Pure and widget-free: one test file, the repo's core-module convention.
"""

from collections import namedtuple
from datetime import date, datetime
from pathlib import PurePath

from openemux.core import play_status

MASTERED = play_status.MASTERED
COMPLETED = play_status.COMPLETED
#: The groups, in the order the page shows them.
TIERS = (MASTERED, COMPLETED)

#: The award kinds that put a game in the case, and the group each leads to.
AWARD_TIERS = {"mastered": MASTERED, "completed": COMPLETED}

#: One game in the case. ``retroachievements``: the group comes from an award
#: (it gets the RA mark); ``date``: a :class:`datetime.date`, or None.
Trophy = namedtuple("Trophy", "rom tier retroachievements date")


def _rank(tier):
    return TIERS.index(tier) if tier in TIERS else len(TIERS)


def parse_date(value):
    """``value`` as a date: ``2026-12-03`` or RetroAchievements'
    ``2026-12-03T10:20:30+00:00``; None when it is neither."""
    text = str(value or "").strip()
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        pass
    else:
        # RetroAchievements answers in UTC: the day is the player's own.
        return (moment.astimezone() if moment.tzinfo else moment).date()
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def trophy_for(rom, status, record, award):
    """The :data:`Trophy` of one game, or None when it has none.

    ``status`` is its play status, ``record`` who set it and when
    (``{"by", "at"}`` or None), ``award`` its RetroAchievements award
    ``(kind, date)`` or None.
    """
    record = record or {}
    status = play_status.clean(status)
    by_status = status if status in TIERS else ""
    kind = award[0] if award else ""
    by_award = AWARD_TIERS.get(str(kind or ""), "")
    if not by_status and not by_award:
        return None
    if by_award and (not by_status or _rank(by_award) <= _rank(by_status)):
        # The award is the higher of the two, or the same: its mark and date.
        return Trophy(rom, by_award, True, parse_date(award[1]))
    from_award = record.get("by") == play_status.BY_ACHIEVEMENTS
    return Trophy(rom, by_status, from_award, parse_date(record.get("at")))


def _title(trophy):
    rom = trophy.rom
    return str(rom.get("name") or PurePath(str(rom.get("path", ""))).stem).casefold()


def _better(one, other):
    """Whether ``one`` is the file to keep of two of the same game."""
    def key(trophy):
        return (-_rank(trophy.tier), trophy.retroachievements, trophy.date or date.min)

    if key(one) != key(other):
        return key(one) > key(other)
    return _title(one) < _title(other)


def collect(roms, status_of, record_of, award_of, game_id_of):
    """``{tier: [Trophy, ...]}`` for ``roms``, each list newest first.

    The four callables take a ROM's path: its status, its status record, its
    award (or None) and its RetroAchievements game id (or None). Games with no
    date come last in their group, by title. Every tier is a key, empty or not.
    """
    best = {}
    for rom in roms or ():
        path = str(rom.get("path", ""))
        trophy = trophy_for(rom, status_of(path), record_of(path), award_of(path))
        if trophy is None:
            continue
        game_id = game_id_of(path)
        key = ("ra", game_id) if game_id else ("path", path)
        kept = best.get(key)
        if kept is None or _better(trophy, kept):
            best[key] = trophy
    groups = {tier: [] for tier in TIERS}
    for trophy in best.values():
        groups[trophy.tier].append(trophy)
    for tier in TIERS:
        # Titles A-Z first, then a stable sort on the date, newest first.
        groups[tier].sort(key=_title)
        groups[tier].sort(key=lambda t: t.date or date.min, reverse=True)
    return groups


__all__ = ["AWARD_TIERS", "COMPLETED", "MASTERED", "TIERS", "Trophy", "collect", "parse_date", "trophy_for"]
