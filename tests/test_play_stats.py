"""Play time by week, month and year, from the session log (issue 1458)."""

import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

from openemux.core.play_sessions import PlaySessions
from openemux.core.play_stats import MONTH, WEEK, YEAR, period_slices, summarize
from openemux.i18n import SUPPORTED_LOCALES, tr
from openemux.i18n.dates import (
    MONDAY, SATURDAY, SUNDAY, day_range, first_weekday, full_date, month_name, weekday_name,
)

#: A Wednesday.
NOW = datetime(2026, 12, 16, 20, 0)


def at(*when):
    """Local time as the log stores it."""
    return int(datetime(*when).timestamp())


def session(start, seconds=60, path="/roms/SFC/A.sfc", console="SFC"):
    return (path, console, start, seconds)


class ThePeriodsLinesTests(unittest.TestCase):
    def test_a_week_is_its_days_up_to_today(self):
        self.assertEqual(
            period_slices(WEEK, NOW.date(), MONDAY),
            [(date(2026, 12, day), date(2026, 12, day)) for day in (14, 15, 16)],
        )

    def test_a_week_starts_on_the_day_asked_for(self):
        self.assertEqual(period_slices(WEEK, NOW.date(), SUNDAY)[0][0], date(2026, 12, 13))
        self.assertEqual(period_slices(WEEK, NOW.date(), SATURDAY)[0][0], date(2026, 12, 12))
        # On its own first day a week has one line, not eight.
        self.assertEqual(len(period_slices(WEEK, date(2026, 12, 13), SUNDAY)), 1)

    def test_a_week_can_begin_in_another_year(self):
        self.assertEqual(period_slices(WEEK, date(2027, 1, 1), MONDAY)[0][0], date(2026, 12, 28))

    def test_a_month_is_its_weeks_cut_at_its_ends(self):
        self.assertEqual(
            period_slices(MONTH, NOW.date(), MONDAY),
            [
                (date(2026, 12, 1), date(2026, 12, 6)),
                (date(2026, 12, 7), date(2026, 12, 13)),
                (date(2026, 12, 14), date(2026, 12, 16)),
            ],
        )

    def test_a_year_is_its_months(self):
        slices = period_slices(YEAR, date(2028, 12, 31))
        self.assertEqual([first.month for first, _last in slices], list(range(1, 13)))
        self.assertEqual(slices[1], (date(2028, 2, 1), date(2028, 2, 29)))
        self.assertEqual(slices[-1], (date(2028, 12, 1), date(2028, 12, 31)))


class TheSumsTests(unittest.TestCase):
    def test_the_lines_add_up_to_the_total_in_every_period(self):
        sessions = [session(at(2026, month, day, 12), month * 100 + day) for month in range(1, 13) for day in (1, 7, 16)]
        for period in (WEEK, MONTH, YEAR):
            stats = summarize(sessions, period, NOW)
            self.assertEqual(sum(part.seconds for part in stats.slices), stats.seconds, period)
            self.assertGreater(stats.seconds, 0)
        self.assertEqual(summarize(sessions, WEEK, NOW).seconds, 1216)
        self.assertEqual(summarize(sessions, MONTH, NOW).seconds, 1201 + 1207 + 1216)

    def test_a_session_past_midnight_counts_whole_on_the_day_it_started(self):
        stats = summarize([session(at(2026, 12, 14, 23, 50), 3600)], WEEK, NOW)
        self.assertEqual([part.seconds for part in stats.slices], [3600, 0, 0])

    def test_a_session_across_a_boundary_belongs_to_the_period_it_started_in(self):
        sunday_night = session(at(2026, 12, 13, 23, 59, 59), 7200)
        self.assertEqual(summarize([sunday_night], WEEK, NOW, MONDAY).seconds, 0)
        self.assertEqual(summarize([sunday_night], WEEK, NOW, SUNDAY).seconds, 7200)
        self.assertEqual(summarize([session(at(2026, 12, 14), 60)], WEEK, NOW, MONDAY).seconds, 60)
        new_year = datetime(2027, 1, 1, 9)
        self.assertEqual(summarize([session(at(2026, 12, 31, 23, 59), 7200)], YEAR, new_year).seconds, 0)

    def test_the_five_most_played_the_longest_first(self):
        sessions = [
            session(at(2026, 12, 15, 10), minutes * 60, f"/roms/{console}/{name}", console)
            for name, console, minutes in (
                ("A", "SFC", 10), ("B", "FC", 60), ("C", "GBA", 30), ("D", "MD", 30), ("E", "PS", 5), ("F", "N64", 1),
            )
        ] + [session(at(2026, 12, 16, 10), 3600, "/roms/SFC/A", "SFC")]
        stats = summarize(sessions, WEEK, NOW)
        self.assertEqual(
            [(Path(path).name, seconds // 60) for path, seconds in stats.games],
            [("A", 70), ("B", 60), ("C", 30), ("D", 30), ("E", 5)],
        )
        self.assertEqual([console for console, _seconds in stats.consoles], ["SFC", "FC", "GBA", "MD", "PS"])

    def test_since_is_the_oldest_session_of_the_whole_log(self):
        stats = summarize([session(at(2026, 12, 15)), session(at(2025, 3, 2, 8))], WEEK, NOW)
        self.assertEqual(stats.since, date(2025, 3, 2))
        self.assertEqual(stats.seconds, 60)

    def test_no_line_for_the_days_before_the_first_session(self):
        # "0 min" there would say nothing was played; nothing was counted.
        sessions = [session(at(2026, 12, 8, 12))]
        self.assertEqual([part.first.day for part in summarize(sessions, MONTH, NOW).slices], [7, 14])
        self.assertEqual([part.first.month for part in summarize(sessions, YEAR, NOW).slices], [12])
        self.assertEqual(len(summarize(sessions, WEEK, NOW).slices), 3)
        self.assertEqual(summarize([], WEEK, NOW).slices, ())

    def test_an_empty_log(self):
        stats = summarize([], MONTH, NOW)
        self.assertEqual((stats.seconds, stats.games, stats.consoles, stats.since), (0, (), (), None))

    def test_a_session_with_no_real_start_is_left_out(self):
        # A clock set back, no start at all, and numbers no date can hold.
        starts = [at(2026, 12, 16, 21), 0, -5, 10 ** 30]
        stats = summarize([session(start) for start in starts], YEAR, NOW)
        self.assertEqual((stats.seconds, stats.since), (0, None))

    def test_now_is_the_clocks(self):
        self.assertEqual(summarize([session(int(datetime.now().timestamp()))], YEAR).seconds, 60)


class TheLogTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / "play_sessions.json"
        self.log = PlaySessions(self.file)

    def test_every_session_of_every_game(self):
        self.log.record("/roms/SFC/A.sfc", "SFC", 200, 60)
        self.log.record("/roms/SFC/A.sfc", "SFC", 100, 30)
        self.log.record("/roms/FC/B.nes", "FC", 150, 10)
        self.assertEqual(
            sorted(self.log.all_sessions()),
            [("/roms/FC/B.nes", "FC", 150, 10), ("/roms/SFC/A.sfc", "SFC", 100, 30), ("/roms/SFC/A.sfc", "SFC", 200, 60)],
        )

    def test_clear_empties_the_file_too(self):
        self.log.record("/roms/SFC/A.sfc", "SFC", 200, 60)
        self.log.clear()
        self.assertEqual(list(self.log.all_sessions()), [])
        self.assertEqual(PlaySessions(self.file).paths(), [])
        self.log.record("/roms/SFC/A.sfc", "SFC", 300, 60)
        self.assertEqual(PlaySessions(self.file).sessions("/roms/SFC/A.sfc"), [(300, 60)])


class TheFirstDayOfTheWeekTests(unittest.TestCase):
    def test_the_systems_region_decides_whatever_the_language(self):
        for tag, day in (("en_US.UTF-8", SUNDAY), ("en_GB.UTF-8", MONDAY), ("de_DE", MONDAY), ("ar_EG", SATURDAY)):
            self.assertEqual(first_weekday("en", {"LANG": tag}), day, tag)

    def test_the_date_setting_comes_before_the_language_setting(self):
        self.assertEqual(first_weekday("en", {"LANG": "en_US.UTF-8", "LC_TIME": "nl_BE.UTF-8"}), MONDAY)
        self.assertEqual(first_weekday("en", {"LC_TIME": "nl_BE", "LC_ALL": "en_US"}), SUNDAY)

    def test_the_apps_language_decides_when_the_system_names_no_region(self):
        for environ in ({}, {"LANG": "C.UTF-8"}, {"LANG": "de"}):
            self.assertEqual(first_weekday("pt_BR", environ), SUNDAY)
            self.assertEqual(first_weekday("en", environ), SUNDAY)
            self.assertEqual(first_weekday("fr", environ), MONDAY)

    def test_the_real_environment(self):
        with mock.patch.dict("os.environ", {"LC_ALL": "en_GB.UTF-8"}):
            self.assertEqual(first_weekday("en"), MONDAY)


class DatesInWordsTests(unittest.TestCase):
    DAY = date(2027, 1, 12)

    def said(self, locale):
        return lambda key, **kwargs: tr(locale, key, **kwargs)

    def test_each_language_writes_them_its_own_way(self):
        for locale, full, days in (
            ("en", "12 January 2027", "6–12 January"),
            ("de", "12. Januar 2027", "6.–12. Januar"),
            ("es", "12 de enero de 2027", "6–12 de enero"),
            ("ja", "2027年1月12日", "1月6日～12日"),
        ):
            t = self.said(locale)
            self.assertEqual(full_date(t, self.DAY), full)
            self.assertEqual(day_range(t, date(2027, 1, 6), self.DAY), days)
        self.assertEqual(day_range(self.said("en"), self.DAY, self.DAY), "12 January")

    def test_every_language_names_seven_days_and_twelve_months(self):
        for locale in SUPPORTED_LOCALES:
            t = self.said(locale)
            self.assertEqual(len({weekday_name(t, date(2027, 1, day)) for day in range(1, 8)}), 7, locale)
            self.assertEqual(len({month_name(t, date(2027, month, 1)) for month in range(1, 13)}), 12, locale)
        self.assertEqual(weekday_name(self.said("en"), self.DAY), "Tuesday")


if __name__ == "__main__":
    unittest.main()
