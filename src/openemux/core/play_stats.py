"""Play time by period, game and console, from the session log (issue 1458).

Everything the statistics pages show is computed here from
:class:`openemux.core.play_sessions.PlaySessions`. A session counts whole on
the day it started, in local time: one that runs past midnight is not split.
Only the period today is in is summed, up to today, so the lines of a period
always add up to its total.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta

WEEK = "week"
MONTH = "month"
YEAR = "year"
PERIODS = (WEEK, MONTH, YEAR)

#: How many games and consoles are listed.
TOP = 5


@dataclass(frozen=True)
class Slice:
    """One line of a period: a day, a week or a month, both ends included."""

    first: date
    last: date
    seconds: int = 0


@dataclass(frozen=True)
class PlayStats:
    """What was played in one period."""

    period: str
    seconds: int = 0
    slices: tuple = ()
    #: ``(path, seconds)``, the most played first.
    games: tuple = ()
    #: ``(console, seconds)``, the most played first.
    consoles: tuple = ()
    #: The day of the oldest session of the whole log, or None.
    since: date | None = None


def week_start(day, first_weekday):
    """The first day of ``day``'s week; ``first_weekday`` is 0 for Monday."""
    return day - timedelta(days=(day.weekday() - first_weekday) % 7)


def period_start(period, today, first_weekday=0):
    """The first day of the week, month or year ``today`` is in."""
    if period == WEEK:
        return week_start(today, first_weekday)
    if period == MONTH:
        return today.replace(day=1)
    return today.replace(month=1, day=1)


def period_slices(period, today, first_weekday=0):
    """The period's lines as ``(first, last)`` days, oldest first, up to today.

    A week's are its days and a year's its months. A month's are its weeks,
    cut at the first of the month so that no day of another month counts.
    """
    slices = []
    first = period_start(period, today, first_weekday)
    while first <= today:
        if period == WEEK:
            following = first + timedelta(days=1)
        elif period == MONTH:
            following = week_start(first, first_weekday) + timedelta(days=7)
        else:
            following = (first + timedelta(days=31)).replace(day=1)
        slices.append((first, min(following - timedelta(days=1), today)))
        first = following
    return slices


def summarize(sessions, period, now=None, first_weekday=0):
    """The :class:`PlayStats` of the ``period`` that ``now`` is in.

    ``sessions`` are ``(path, console, start, seconds)``. One that starts
    after ``now`` (a clock that was set back) or has no real start is left out.

    The lines start with the oldest session of all: before it nothing was
    counted, and "0 min" would claim that nothing was played.
    """
    now = now or datetime.now()
    today = now.date()
    first_day = period_start(period, today, first_weekday)
    begins = datetime(first_day.year, first_day.month, first_day.day).timestamp()
    until = now.timestamp()

    oldest = None
    days, games, consoles = {}, {}, {}
    for path, console, start, seconds in sessions:
        if not 0 < start <= until:
            continue
        oldest = start if oldest is None else min(oldest, start)
        if start < begins:
            continue
        day = datetime.fromtimestamp(start).date()
        for totals, key in ((days, day), (games, path), (consoles, console)):
            totals[key] = totals.get(key, 0) + seconds

    since = None if oldest is None else datetime.fromtimestamp(oldest).date()
    return PlayStats(
        period=period,
        seconds=sum(days.values()),
        slices=tuple(
            Slice(first, last, sum(s for day, s in days.items() if first <= day <= last))
            for first, last in period_slices(period, today, first_weekday)
            if since is not None and last >= since
        ),
        games=_most_played(games),
        consoles=_most_played(consoles),
        since=since,
    )


def _most_played(totals):
    """The ``TOP`` largest totals; a tie is settled by name, so it never flickers."""
    return tuple(sorted(totals.items(), key=lambda item: (-item[1], item[0]))[:TOP])
