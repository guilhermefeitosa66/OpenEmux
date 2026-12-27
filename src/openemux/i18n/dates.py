"""Dates in words and the first day of the week (issue 1458).

The words are the app's own strings, because its language can differ from the
system's, which is all ``strftime`` knows. The first day of the week belongs
to the region instead: English is read in places that start on Sunday and in
places that start on Monday.
"""

import os

from openemux.i18n import _canonical_locale_tag, _windows_ui_locale

MONDAY = 0
SATURDAY = 5
SUNDAY = 6

#: Where dates come from, most specific first (``LANGUAGE`` is only words).
_REGION_ENV_VARS = ("LC_ALL", "LC_TIME", "LANG")

#: The region a language with no region of its own is most read in.
_LIKELY_REGION = {"en": "US", "ja": "JP", "ta": "IN"}

#: Regions whose week does not start on Monday (Unicode CLDR, ``weekData``).
_SUNDAY_REGIONS = frozenset(
    "AG AS BD BR BS BT BW BZ CA CO DM DO ET GT GU HK HN ID IL IN JM JP KE KH KR LA MH MM MO MT MX MZ "
    "NI NP PA PE PH PK PR PT PY SA SG SV TH TT TW UM US VE VI WS YE ZA ZW".split()
)
_SATURDAY_REGIONS = frozenset("AE AF BH DJ DZ EG IQ IR JO KW LY OM QA SD SY".split())


def _region(tag):
    return tag.partition("_")[2]


def first_weekday(locale, environ=None):
    """The day a week starts on, 0 for Monday as ``date.weekday()`` counts.

    The system's region decides; ``locale``, the app's language, only when
    the system names none.
    """
    env = os.environ if environ is None else environ
    tags = [_canonical_locale_tag(env.get(name)) for name in _REGION_ENV_VARS]
    if environ is None:
        tags.append(_canonical_locale_tag(_windows_ui_locale()))
    region = next(filter(None, map(_region, tags)), "") or _region(locale) or _LIKELY_REGION.get(locale, "")
    if region in _SUNDAY_REGIONS:
        return SUNDAY
    return SATURDAY if region in _SATURDAY_REGIONS else MONDAY


def weekday_name(t, day):
    return t(f"date.weekday.{day.weekday()}")


def month_name(t, day):
    return t(f"date.month.{day.month}")


def full_date(t, day):
    """``12 January 2027``"""
    return t("date.full", day=day.day, month=month_name(t, day), year=day.year)


def day_range(t, first, last):
    """``6–12 January``: days of one month, or one day of it."""
    if first == last:
        return t("date.day", day=first.day, month=month_name(t, first))
    return t("date.days", first=first.day, last=last.day, month=month_name(t, first))
