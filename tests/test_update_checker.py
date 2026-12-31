import json
import unittest
import unittest.mock
import urllib.error
from unittest.mock import patch

from openemux.core import update_checker
from openemux.core.update_checker import (
    check_for_update,
    check_for_update_async,
    fetch_latest_release,
    is_newer,
    parse_version,
)


class FakeResponse:
    def __init__(self, payload, headers=None):
        self._payload = json.dumps(payload).encode("utf-8")
        if headers is not None:
            self.headers = headers

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class ParseVersionTests(unittest.TestCase):
    def test_parses_tag_and_plain_forms(self):
        self.assertEqual(parse_version("v1.2.3"), (1, 2, 3))
        self.assertEqual(parse_version("1.2.3"), (1, 2, 3))
        self.assertEqual(parse_version("OpenEmux 1.2"), (1, 2))

    def test_returns_none_without_digits(self):
        self.assertIsNone(parse_version("nightly"))
        self.assertIsNone(parse_version(""))
        self.assertIsNone(parse_version(None))


class IsNewerTests(unittest.TestCase):
    def test_detects_newer_versions(self):
        self.assertTrue(is_newer("v1.1.2", "1.1.1"))
        self.assertTrue(is_newer("v1.2.0", "1.1.9"))
        self.assertTrue(is_newer("v2.0.0", "1.9.9"))

    def test_same_or_older_is_not_newer(self):
        self.assertFalse(is_newer("v1.1.1", "1.1.1"))
        self.assertFalse(is_newer("v1.1.0", "1.1.1"))
        self.assertFalse(is_newer("v1.0.0", "1.1.1"))

    def test_different_lengths_compare_by_value_not_length(self):
        # 1.2 == 1.2.0, and 1.2.1 > 1.2
        self.assertFalse(is_newer("v1.2", "1.2.0"))
        self.assertFalse(is_newer("v1.2.0", "1.2"))
        self.assertTrue(is_newer("v1.2.1", "1.2"))

    def test_double_digit_components_are_not_compared_as_text(self):
        self.assertTrue(is_newer("v1.10.0", "1.9.0"))
        self.assertFalse(is_newer("v1.9.0", "1.10.0"))

    def test_unparseable_input_is_never_newer(self):
        self.assertFalse(is_newer("nightly", "1.1.1"))
        self.assertFalse(is_newer("v1.2.0", "unknown"))


class FetchLatestReleaseTests(unittest.TestCase):
    def test_returns_version_and_url(self):
        payload = {"tag_name": "v1.2.0", "html_url": "https://example.test/releases/v1.2.0"}
        with patch("urllib.request.urlopen", return_value=FakeResponse(payload)):
            release = fetch_latest_release()
        self.assertEqual(release["version"], "v1.2.0")
        self.assertEqual(release["url"], "https://example.test/releases/v1.2.0")

    def test_network_failure_returns_none(self):
        with patch(
            "urllib.request.urlopen",
            side_effect=urllib.error.URLError("offline"),
        ):
            self.assertIsNone(fetch_latest_release())

    def test_malformed_payload_returns_none(self):
        with patch("urllib.request.urlopen", return_value=FakeResponse({})):
            self.assertIsNone(fetch_latest_release())


def not_modified():
    import email.message
    import io

    return urllib.error.HTTPError("u", 304, "Not Modified", email.message.Message(), io.BytesIO(b""))


class ConditionalRequestTests(unittest.TestCase):
    """Issue 1585: every start asks, with the ETag of the last answer."""

    KEPT = {"version": "v1.32.0", "url": "https://example.test/r", "etag": 'W/"abc"'}

    def fetch(self, urlopen, **kwargs):
        with patch("urllib.request.urlopen", **urlopen) as opened:
            release = fetch_latest_release(**kwargs)
        return release, opened.call_args[0][0]

    def test_the_etag_github_sent_is_kept_with_the_release(self):
        reply = FakeResponse({"tag_name": "v1.32.0", "html_url": "https://example.test/r"}, {"ETag": 'W/"abc"'})
        release, request = self.fetch({"return_value": reply})
        self.assertEqual(release, self.KEPT)
        self.assertIsNone(request.get_header("If-none-match"))

    def test_a_reply_without_an_etag_keeps_none(self):
        reply = FakeResponse({"tag_name": "v1.32.0"}, {})
        release, _ = self.fetch({"return_value": reply})
        self.assertNotIn("etag", release)

    def test_the_last_etag_makes_the_request_conditional(self):
        reply = FakeResponse({"tag_name": "v1.33.0"}, {"ETag": '"new"'})
        release, request = self.fetch({"return_value": reply}, cached=self.KEPT)
        self.assertEqual(request.get_header("If-none-match"), 'W/"abc"')
        self.assertEqual(release["version"], "v1.33.0")
        self.assertEqual(release["etag"], '"new"')

    def test_a_304_means_the_release_last_read(self):
        errors = []
        with self.assertLogs("openemux.core.update_checker", level="INFO") as logs:
            release, _ = self.fetch({"side_effect": not_modified()}, cached=self.KEPT, errors=errors)
        self.assertEqual(release, self.KEPT)
        self.assertEqual(errors, [])
        self.assertIn("unchanged", logs.output[0])

    def test_without_a_kept_etag_nothing_is_conditional(self):
        for cached in (None, "v1", {"version": 1}, {"version": "v1.0.0", "etag": ""}, {"version": "v1.0.0"}):
            with self.subTest(cached=cached):
                reply = FakeResponse({"tag_name": "v1.0.0"})
                _, request = self.fetch({"return_value": reply}, cached=cached)
                self.assertIsNone(request.get_header("If-none-match"))

    def test_a_304_without_asking_for_one_is_a_failure(self):
        errors = []
        with self.assertLogs("openemux.core.update_checker", level="INFO"):
            release, _ = self.fetch({"side_effect": not_modified()}, errors=errors)
        self.assertIsNone(release)
        self.assertEqual(errors[0].code, 304)

    def test_a_kept_release_without_a_url_gets_the_download_page(self):
        cached = {"version": "v1.32.0", "etag": '"e"'}
        with self.assertLogs("openemux.core.update_checker", level="INFO"):
            release, _ = self.fetch({"side_effect": not_modified()}, cached=cached)
        self.assertEqual(release["url"], update_checker.DEFAULT_DOWNLOAD_URL)


class CheckForUpdateTests(unittest.TestCase):
    def test_reports_release_when_newer(self):
        payload = {"tag_name": "v1.2.0", "html_url": "https://example.test/r"}
        with patch("urllib.request.urlopen", return_value=FakeResponse(payload)):
            self.assertEqual(check_for_update("1.1.1")["version"], "v1.2.0")

    def test_silent_when_up_to_date(self):
        payload = {"tag_name": "v1.1.1", "html_url": "https://example.test/r"}
        with patch("urllib.request.urlopen", return_value=FakeResponse(payload)):
            self.assertIsNone(check_for_update("1.1.1"))

    def test_silent_when_check_fails(self):
        with patch(
            "urllib.request.urlopen",
            side_effect=urllib.error.URLError("offline"),
        ):
            self.assertIsNone(check_for_update("1.1.1"))


class TheStartupCheckOnItsOwnThreadTests(unittest.TestCase):
    """It runs at launch, so nothing it does may reach the user as a crash."""

    def _ran_inline(self):
        """Run the worker where the thread would have, and record the start."""
        started = []

        class _Thread:
            def __init__(self, target=None, daemon=None):
                self._target = target
                started.append(daemon)

            def start(self):
                self._target()

        return patch.object(update_checker, "Thread", _Thread), started

    def test_the_release_it_found_reaches_the_callback(self):
        told = []
        thread_patch, started = self._ran_inline()
        with thread_patch, patch.object(
            update_checker, "check_for_update", return_value={"version": "9.9.9"}
        ):
            check_for_update_async("1.0.0", told.append)
        self.assertEqual(told, [{"version": "9.9.9"}])
        self.assertEqual(started, [True])

    def test_a_check_that_crashes_is_reported_as_no_update(self):
        # No network, a mangled payload, a proxy returning HTML: none of it
        # may take the launch down.
        told = []
        thread_patch, _started = self._ran_inline()
        with thread_patch, patch.object(
            update_checker, "check_for_update", side_effect=RuntimeError("boom")
        ):
            with self.assertLogs("openemux.core.update_checker", level="INFO"):
                check_for_update_async("1.0.0", told.append)
        self.assertEqual(told, [None])

    def test_a_check_nobody_is_listening_for_still_runs(self):
        thread_patch, _started = self._ran_inline()
        with thread_patch, patch.object(
            update_checker, "check_for_update", return_value=None
        ) as check:
            check_for_update_async("1.0.0", None)
        check.assert_called_once()



class WeeklyChecks(unittest.TestCase):
    """The run is recorded, and a Retry-After holds the next one (issue 1423)."""

    def setUp(self):
        import tempfile
        from pathlib import Path

        from openemux.core.check_schedule import CheckSchedule

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.schedule = CheckSchedule(Path(tmp.name) / "online_checks.json")
        thread = patch.object(update_checker, "Thread", _InlineThread)
        thread.start()
        self.addCleanup(thread.stop)

    def run_check(self, urlopen, **kwargs):
        told, failed = [], []
        with patch("urllib.request.urlopen", **urlopen):
            check_for_update_async(
                "1.0.0", told.append, schedule=self.schedule, on_error=failed.append, **kwargs
            )
        return told, failed

    def test_a_good_check_is_recorded_with_the_release_it_read(self):
        payload = {"tag_name": "v1.0.0", "html_url": "https://example.test/r"}
        told, failed = self.run_check({"return_value": FakeResponse(payload)})
        self.assertEqual((told, failed), ([None], []))
        self.assertEqual(self.schedule.result("app_update"), {"version": "v1.0.0", "url": "https://example.test/r"})
        # Issue 1585: the next start asks again.
        self.assertTrue(self.schedule.due("app_update"))

    def test_every_start_asks_and_a_304_keeps_the_release_it_found(self):
        # Yesterday's check read 1.31.0; 1.32.0 is out today (issue 1585).
        self.schedule.record("app_update", result={"version": "v1.31.0", "url": "https://x.test/31", "etag": '"31"'})
        reply = FakeResponse({"tag_name": "v1.32.0", "html_url": "https://x.test/32"}, {"ETag": '"32"'})
        with patch("urllib.request.urlopen", return_value=reply) as urlopen:
            told = []
            check_for_update_async("1.31.0", told.append, schedule=self.schedule)
        self.assertEqual(urlopen.call_args[0][0].get_header("If-none-match"), '"31"')
        self.assertEqual(told, [{"version": "v1.32.0", "url": "https://x.test/32", "etag": '"32"'}])
        # The next start sends the new ETag; GitHub answers 304.
        with patch("urllib.request.urlopen", side_effect=not_modified()) as urlopen:
            told = []
            with self.assertLogs("openemux.core.update_checker", level="INFO"):
                check_for_update_async("1.31.0", told.append, schedule=self.schedule)
        self.assertEqual(urlopen.call_count, 1)
        self.assertEqual(urlopen.call_args[0][0].get_header("If-none-match"), '"32"')
        self.assertEqual(told[0]["version"], "v1.32.0")
        self.assertEqual(self.schedule.result("app_update")["etag"], '"32"')

    def test_a_429_is_recorded_reported_and_holds_the_next_request(self):
        import email.message
        import io

        headers = email.message.Message()
        headers["Retry-After"] = "3600"
        error = urllib.error.HTTPError("u", 429, "Too Many Requests", headers, io.BytesIO(b""))
        self.schedule.record("app_update", result={"version": "v9.0.0", "url": "https://example.test/9"})
        with self.assertLogs("openemux", level="INFO"):
            told, failed = self.run_check({"side_effect": error})
        self.assertEqual(told, [])
        self.assertIs(failed[0], error)
        # The last good answer is kept for the banner.
        self.assertEqual(update_checker.cached_update(self.schedule, "1.0.0")["version"], "v9.0.0")
        # Even asked by hand, nothing goes out before the Retry-After.
        with patch("urllib.request.urlopen") as urlopen, self.assertLogs("openemux", level="INFO"):
            told, failed = [], []
            check_for_update_async("1.0.0", told.append, schedule=self.schedule, on_error=failed.append)
        urlopen.assert_not_called()
        self.assertIn("retry after", str(failed[0]))

    def test_without_on_error_a_failure_is_no_update(self):
        told = []
        with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("offline")):
            with self.assertLogs("openemux.core.update_checker", level="INFO"):
                check_for_update_async("1.0.0", told.append, schedule=self.schedule)
        self.assertEqual(told, [None])
        # Recorded as failed; with no Retry-After the next start asks again (issue 1585).
        self.assertIsNotNone(self.schedule.last_run("app_update"))
        self.assertTrue(self.schedule.due("app_update"))


class CachedUpdate(unittest.TestCase):
    def test_only_a_still_newer_release_is_shown(self):
        schedule = unittest.mock.Mock()
        cases = [
            (None, None),
            ({"version": 5}, None),
            ({"version": "v1.0.0"}, None),
            ({"version": "v2.0.0"}, {"version": "v2.0.0", "url": update_checker.DEFAULT_DOWNLOAD_URL}),
            ({"version": "v2.0.0", "url": "https://x.test"}, {"version": "v2.0.0", "url": "https://x.test"}),
        ]
        for kept, expected in cases:
            with self.subTest(kept=kept):
                schedule.result.return_value = kept
                self.assertEqual(update_checker.cached_update(schedule, "1.0.0"), expected)


class _InlineThread:
    def __init__(self, target=None, daemon=None):
        self._target = target

    def start(self):
        self._target()


if __name__ == "__main__":
    unittest.main()
