"""The automatic online checks run at most once a week (issue 1423), except the
new-version check, which runs at every start (issue 1585)."""

import email.message
import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from openemux.core import check_schedule
from openemux.core.check_schedule import (
    APP_UPDATE,
    CHECK_INTERVAL_SECONDS,
    CORE_INDEX,
    EVERY_START,
    MAX_RETRY_AFTER_SECONDS,
    OPTIONAL_CORES,
    CheckSchedule,
    RateLimited,
    retry_after_seconds,
    schedule_for,
)

#: 2026-12-21 12:00:00 UTC.
NOW = 1797854400.0
DAY = 24 * 60 * 60


def http_error(code=429, retry_after=None, **more):
    headers = email.message.Message()
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    for name, value in more.items():
        headers[name.replace("_", "-")] = value
    return urllib.error.HTTPError("https://x.invalid", code, "Too Many Requests", headers, io.BytesIO(b""))


class Clock:
    def __init__(self, now=NOW):
        self.now = now

    def __call__(self):
        return self.now


class ScheduleCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "online_checks.json"
        self.clock = Clock()
        self.schedule = CheckSchedule(self.path, clock=self.clock)


class WhenACheckIsDue(ScheduleCase):
    def test_never_checked_is_due(self):
        self.assertTrue(self.schedule.due(OPTIONAL_CORES))
        self.assertIsNone(self.schedule.last_run(OPTIONAL_CORES))

    def test_a_check_within_the_week_is_not_due(self):
        self.schedule.record(OPTIONAL_CORES)
        self.clock.now += CHECK_INTERVAL_SECONDS - 1
        self.assertFalse(self.schedule.due(OPTIONAL_CORES))

    def test_a_week_later_it_is_due_again(self):
        self.schedule.record(OPTIONAL_CORES)
        self.clock.now += CHECK_INTERVAL_SECONDS
        self.assertTrue(self.schedule.due(OPTIONAL_CORES))

    def test_a_failed_check_also_waits_the_week(self):
        self.schedule.record(OPTIONAL_CORES, error=OSError("offline"))
        self.clock.now += DAY
        self.assertFalse(self.schedule.due(OPTIONAL_CORES))
        self.assertFalse(json.loads(self.path.read_text())["checks"][OPTIONAL_CORES]["ok"])

    def test_a_record_in_the_future_counts_as_due(self):
        # The clock was set back after the last check.
        self.schedule.record(OPTIONAL_CORES)
        self.clock.now -= DAY
        self.assertTrue(self.schedule.due(OPTIONAL_CORES))

    def test_each_check_keeps_its_own_record(self):
        self.schedule.record(OPTIONAL_CORES)
        self.assertFalse(self.schedule.due(OPTIONAL_CORES))
        self.assertTrue(self.schedule.due(CORE_INDEX))

    def test_the_record_survives_a_new_schedule_on_the_same_file(self):
        self.schedule.record(OPTIONAL_CORES)
        again = CheckSchedule(self.path, clock=self.clock)
        self.assertEqual(again.last_run(OPTIONAL_CORES), NOW)
        self.assertFalse(again.due(OPTIONAL_CORES))


class TheNewVersionCheckRunsAtEveryStart(ScheduleCase):
    """Issue 1585: a release published today shows on the next start."""

    def test_only_the_new_version_check_skips_the_week(self):
        self.assertEqual(EVERY_START, frozenset({APP_UPDATE}))

    def test_a_check_an_hour_ago_is_due_again(self):
        self.schedule.record(APP_UPDATE, result={"version": "v1.31.0", "url": "https://x.invalid"})
        self.clock.now += 3600
        self.assertTrue(self.schedule.due(APP_UPDATE))
        # The core checks around it keep the week.
        self.schedule.record(CORE_INDEX)
        self.schedule.record(OPTIONAL_CORES)
        self.clock.now += DAY
        self.assertFalse(self.schedule.due(CORE_INDEX))
        self.assertFalse(self.schedule.due(OPTIONAL_CORES))
        self.assertTrue(self.schedule.due(APP_UPDATE))

    def test_a_retry_after_still_holds_it(self):
        with self.assertLogs("openemux.core.check_schedule", level="INFO"):
            self.schedule.record(APP_UPDATE, error=http_error(retry_after="3600"))
        self.clock.now += 1800
        self.assertFalse(self.schedule.due(APP_UPDATE))
        self.clock.now += 1800
        self.assertTrue(self.schedule.due(APP_UPDATE))


class AnUnreadableRecord(ScheduleCase):
    def test_garbage_is_set_aside_and_counts_as_never_checked(self):
        self.path.write_text("{not json")
        with self.assertLogs("openemux.core.state_recovery", level="ERROR"):
            self.assertTrue(self.schedule.due(OPTIONAL_CORES))
        self.assertFalse(self.path.exists())
        self.schedule.record(OPTIONAL_CORES)
        self.assertFalse(self.schedule.due(OPTIONAL_CORES))

    def test_the_wrong_shapes_count_as_never_checked(self):
        for raw in ([], {"checks": []}, {"checks": {OPTIONAL_CORES: "x"}}, {"checks": {OPTIONAL_CORES: {"last_run": 5}}},
                    {"checks": {OPTIONAL_CORES: {"last_run": "yesterday"}}}):
            with self.subTest(raw=raw):
                self.path.write_text(json.dumps(raw))
                self.assertTrue(self.schedule.due(OPTIONAL_CORES))

    def test_a_date_without_a_zone_is_taken_as_utc(self):
        self.path.write_text(json.dumps({"checks": {OPTIONAL_CORES: {"last_run": "2026-12-21T12:00:00"}}}))
        self.assertEqual(self.schedule.last_run(OPTIONAL_CORES), NOW)

    def test_a_record_that_cannot_be_written_is_only_logged(self):
        with mock.patch.object(check_schedule, "atomic_write_text", side_effect=OSError("read-only")):
            with self.assertLogs("openemux.core.check_schedule", level="WARNING"):
                self.schedule.record(OPTIONAL_CORES)
        self.assertTrue(self.schedule.due(OPTIONAL_CORES))


class RetryAfter(ScheduleCase):
    def test_seconds_hold_the_check_even_past_the_week(self):
        wait = CHECK_INTERVAL_SECONDS + DAY
        with self.assertLogs("openemux.core.check_schedule", level="INFO"):
            self.schedule.record(OPTIONAL_CORES, error=http_error(retry_after=str(wait)))
        self.clock.now += CHECK_INTERVAL_SECONDS
        self.assertFalse(self.schedule.due(OPTIONAL_CORES))
        with self.assertRaises(RateLimited) as caught:
            self.schedule.ensure_allowed(OPTIONAL_CORES)
        self.assertIn("retry after", str(caught.exception))
        self.clock.now += DAY
        self.assertTrue(self.schedule.due(OPTIONAL_CORES))
        self.schedule.ensure_allowed(OPTIONAL_CORES)

    def test_a_short_wait_still_leaves_the_week(self):
        self.schedule.record(OPTIONAL_CORES, error=http_error(retry_after="60"))
        self.clock.now += 120
        self.assertIsNone(self.schedule.blocked_until(OPTIONAL_CORES))
        self.assertFalse(self.schedule.due(OPTIONAL_CORES))

    def test_a_refusal_before_asking_is_no_run(self):
        self.schedule.record(OPTIONAL_CORES, error=http_error(retry_after="3600"))
        self.clock.now += 600
        self.schedule.record(OPTIONAL_CORES, error=RateLimited(NOW + 3600))
        self.assertEqual(self.schedule.blocked_until(OPTIONAL_CORES), NOW + 3600)
        # The week still counts from the check that was answered.
        self.assertEqual(self.schedule.last_run(OPTIONAL_CORES), NOW)

    def test_a_failure_without_a_wait_keeps_the_one_it_was_under(self):
        self.schedule.record(OPTIONAL_CORES, error=http_error(retry_after="3600"))
        self.schedule.record(OPTIONAL_CORES, error=OSError("offline"))
        self.assertEqual(self.schedule.blocked_until(OPTIONAL_CORES), NOW + 3600)

    def test_githubs_primary_rate_limit_waits_until_its_reset(self):
        # Issue 1585: a spent primary limit is a 403 with X-RateLimit-Reset and no Retry-After.
        reset = str(int(NOW) + 1800)
        spent = {"X_RateLimit_Remaining": "0", "X_RateLimit_Reset": reset}
        self.assertEqual(retry_after_seconds(http_error(403, **spent), self.clock), 1800)
        self.assertEqual(retry_after_seconds(http_error(403, retry_after="120", **spent), self.clock), 120)
        past = {"X_RateLimit_Remaining": "0", "X_RateLimit_Reset": str(int(NOW) - 60)}
        self.assertEqual(retry_after_seconds(http_error(403, **past), self.clock), 0)
        for headers in (
            {"X_RateLimit_Remaining": "12", "X_RateLimit_Reset": reset},
            {"X_RateLimit_Reset": reset},
            {"X_RateLimit_Remaining": "0"},
            {"X_RateLimit_Remaining": "0", "X_RateLimit_Reset": "soon"},
        ):
            with self.subTest(headers=headers):
                self.assertIsNone(retry_after_seconds(http_error(403, **headers), self.clock))
        with self.assertLogs("openemux.core.check_schedule", level="INFO"):
            self.schedule.record(APP_UPDATE, error=http_error(403, **spent))
        self.assertFalse(self.schedule.due(APP_UPDATE))
        self.clock.now += 1800
        self.assertTrue(self.schedule.due(APP_UPDATE))

    def test_an_http_error_without_headers_is_no_wait(self):
        error = http_error(429)
        error.headers = None
        self.assertIsNone(retry_after_seconds(error, self.clock))

    def test_githubs_secondary_rate_limit_is_a_403_with_a_wait(self):
        self.assertEqual(retry_after_seconds(http_error(code=403, retry_after="60"), clock=self.clock), 60)
        self.assertIsNone(retry_after_seconds(http_error(code=403), clock=self.clock))

    def test_a_good_check_clears_the_wait(self):
        self.schedule.record(OPTIONAL_CORES, error=http_error(retry_after="3600"))
        self.schedule.record(OPTIONAL_CORES)
        self.assertIsNone(self.schedule.blocked_until(OPTIONAL_CORES))

    def test_a_wait_too_long_to_be_true_is_capped(self):
        self.path.write_text(json.dumps({"checks": {OPTIONAL_CORES: {"retry_until": "2099-01-01T00:00:00Z"}}}))
        self.assertEqual(self.schedule.blocked_until(OPTIONAL_CORES), NOW + MAX_RETRY_AFTER_SECONDS)

    def test_an_http_date(self):
        error = http_error(retry_after="Mon, 21 Dec 2026 13:00:00 GMT")
        self.assertEqual(retry_after_seconds(error, clock=self.clock), 3600)

    def test_an_http_date_in_the_past_is_no_wait(self):
        error = http_error(retry_after="Mon, 21 Dec 2026 11:00:00 GMT")
        self.assertEqual(retry_after_seconds(error, clock=self.clock), 0)

    def test_a_date_without_a_zone(self):
        error = http_error(retry_after="Mon, 21 Dec 2026 13:00:00")
        with mock.patch("email.utils.parsedate_to_datetime") as parse:
            from datetime import datetime

            parse.return_value = datetime(2026, 12, 21, 13, 0, 0)
            self.assertEqual(retry_after_seconds(error, clock=self.clock), 3600)

    def test_what_is_not_a_wait(self):
        cases = {
            "no header": http_error(),
            "garbage": http_error(retry_after="soon"),
            "a digit int() refuses": http_error(retry_after="\u00b3"),
            "a 404": http_error(code=404, retry_after="60"),
            "no http error": OSError("offline"),
            "no headers at all": type("E", (Exception,), {"code": 429, "headers": None})(),
        }
        for name, error in cases.items():
            with self.subTest(name):
                self.assertIsNone(retry_after_seconds(error, clock=self.clock))
        with mock.patch("email.utils.parsedate_to_datetime", return_value=None):
            self.assertIsNone(retry_after_seconds(http_error(retry_after="x y"), clock=self.clock))

    def test_a_wrapped_error_is_followed_to_its_cause(self):
        try:
            try:
                raise http_error(code=503, retry_after="120")
            except urllib.error.HTTPError as exc:
                raise RuntimeError("download failed") from exc
        except RuntimeError as wrapped:
            self.assertEqual(retry_after_seconds(wrapped, clock=self.clock), 120)

    def test_a_cause_loop_ends(self):
        error = RuntimeError("a")
        error.__context__ = error
        self.assertIsNone(retry_after_seconds(error, clock=self.clock))


class WhatACheckKeeps(ScheduleCase):
    def test_a_result_is_kept_and_replaced(self):
        self.schedule.record(OPTIONAL_CORES, result={"version": "9.9.9"})
        self.assertEqual(self.schedule.result(OPTIONAL_CORES), {"version": "9.9.9"})
        self.schedule.record(OPTIONAL_CORES, error=OSError("offline"), keep_result=True)
        self.assertEqual(self.schedule.result(OPTIONAL_CORES), {"version": "9.9.9"})
        self.schedule.record(OPTIONAL_CORES)
        self.assertIsNone(self.schedule.result(OPTIONAL_CORES))

    def test_keep_changes_the_result_and_not_the_run(self):
        self.schedule.record(OPTIONAL_CORES, result={"version": "1"})
        self.clock.now += DAY
        self.schedule.keep(OPTIONAL_CORES, {"version": "2"})
        self.assertEqual(self.schedule.result(OPTIONAL_CORES), {"version": "2"})
        self.assertEqual(self.schedule.last_run(OPTIONAL_CORES), NOW)
        self.schedule.keep(OPTIONAL_CORES, None)
        self.assertIsNone(self.schedule.result(OPTIONAL_CORES))


class BesideTheConfig(unittest.TestCase):
    def test_the_file_sits_in_the_config_dir(self):
        config = mock.Mock()
        config.store_path.return_value = Path("/x/online_checks.json")
        schedule = schedule_for(config)
        config.store_path.assert_called_once_with("online_checks")
        self.assertEqual(schedule.path, Path("/x/online_checks.json"))


if __name__ == "__main__":
    unittest.main()
