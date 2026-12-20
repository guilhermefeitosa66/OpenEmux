"""The RetroAchievements Web API client (issue 1026). The network is faked."""

import json
import unittest
import urllib.error
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from openemux.core import retroachievements_web as web
from openemux.core.retroachievements_web import WebApi, WebApiError

KEY = "SECRETKEY123"


class _Response(BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


class FakeNet:
    """Answers by endpoint; records every request."""

    def __init__(self, answers):
        self.answers = answers
        self.requests = []

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        url = request.full_url
        for marker, answer in self.answers.items():
            if marker in url:
                if callable(answer):
                    answer = answer(url)
                if isinstance(answer, Exception):
                    raise answer
                body = answer if isinstance(answer, bytes) else json.dumps(answer).encode("utf-8")
                return _Response(body)
        raise AssertionError(f"unexpected request {url}")


def _api(answers, **kwargs):
    net = FakeNet(answers)
    return WebApi("player", KEY, opener=net, sleep=lambda _s: None, **kwargs), net


class CallTests(unittest.TestCase):
    def test_the_key_and_user_agent_go_with_every_call(self):
        api, net = _api({"GetGameList": []})
        api.game_list(7)
        request = net.requests[0]
        self.assertTrue(request.full_url.startswith(web.API_BASE + "API_GetGameList.php?"))
        self.assertIn("y=" + KEY, request.full_url)
        self.assertIn("i=7", request.full_url)
        self.assertIn("h=1", request.full_url)
        self.assertIn("f=1", request.full_url)
        self.assertTrue(request.get_header("User-agent").startswith("OpenEmux/"))

    def test_no_key_no_request(self):
        api = WebApi("player", "", opener=FakeNet({}))
        with self.assertRaises(WebApiError):
            api.call("GetGameList")

    def test_an_http_error_never_carries_the_key(self):
        error = urllib.error.HTTPError("https://x/?y=" + KEY, 429, "Too Many", {}, None)
        api, _net = _api({"GetGameList": error})
        with self.assertLogs("openemux.core.retroachievements_web", "WARNING") as logs, \
                self.assertRaises(WebApiError) as caught:
            api.game_list(1)
        self.assertEqual(caught.exception.status, 429)
        self.assertNotIn(KEY, str(caught.exception))
        self.assertNotIn(KEY, "\n".join(logs.output))
        self.assertIsNone(caught.exception.__cause__)

    def test_a_network_error_or_bad_json(self):
        api, _net = _api({"GetGameList": OSError("down " + KEY)})
        with self.assertLogs("openemux.core.retroachievements_web", "WARNING") as logs, \
                self.assertRaises(WebApiError) as caught:
            api.game_list(1)
        self.assertNotIn(KEY, str(caught.exception) + "".join(logs.output))
        api, _net = _api({"GetGameList": b"not json"})
        with self.assertLogs("openemux.core.retroachievements_web", "WARNING"), self.assertRaises(WebApiError):
            api.game_list(1)

    def test_calls_are_spaced_out(self):
        waits = []
        times = iter([0.0, 0.1, 0.6, 5.0, 5.0])
        net = FakeNet({"GetGameList": []})
        api = WebApi("player", KEY, opener=net, sleep=waits.append, clock=lambda: next(times))
        api.game_list(1)
        api.game_list(2)
        api.game_list(3)
        self.assertEqual(len(waits), 1)
        self.assertAlmostEqual(waits[0], web.MIN_INTERVAL_SECONDS - 0.1)

    def test_the_real_opener_is_urllib(self):
        api = WebApi("player", KEY, sleep=lambda _s: None)
        with mock.patch("urllib.request.urlopen", return_value=_Response(b"[]")) as urlopen:
            self.assertEqual(api.game_list(1), ({}, {}, {}))
        self.assertEqual(urlopen.call_args.kwargs["timeout"], web.REQUEST_TIMEOUT_SECONDS)


class GameListTests(unittest.TestCase):
    def test_hashes_and_totals(self):
        api, _net = _api({"GetGameList": [
            {"ID": 10, "Title": " Sonic ", "NumAchievements": 40, "Hashes": ["ABCDEF", "", 3]},
            {"ID": "11", "Title": "", "NumAchievements": "x", "Hashes": ["123"]},
            {"ID": 0, "Hashes": ["ignored"]},
            "junk",
        ]})
        hashes, totals, titles = api.game_list(7)
        self.assertEqual(hashes, {"abcdef": 10, "123": 11})
        self.assertEqual(totals, {10: 40, 11: 0})
        # Issue 1172: the titles are kept, for the dump check.
        self.assertEqual(titles, {10: "Sonic"})

    def test_an_unexpected_answer(self):
        api, _net = _api({"GetGameList": {"error": "nope"}})
        with self.assertRaises(WebApiError):
            api.game_list(7)


class GameHashesTests(unittest.TestCase):
    """Issue 1172: the versions RetroAchievements supports."""

    def test_the_versions_with_their_patches(self):
        api, net = _api({"GetGameHashes": {"Results": [
            {"MD5": "1B1D", "Name": " Sonic (USA, Europe) (Ru).md ", "Labels": ["nointro", "rapatches", 3],
             "PatchUrl": "https://github.com/RetroAchievements/RAPatches/raw/main/MD/1.zip"},
            {"MD5": "1BC6", "Name": "Sonic (USA, Europe).md", "Labels": None, "PatchUrl": None},
            {"MD5": "aa", "Name": None, "Labels": [], "PatchUrl": "http://insecure.example/x.zip"},
            {"MD5": "", "Name": "no hash"},
            "junk",
        ]}})
        versions = api.game_hashes(1)
        self.assertIn("API_GetGameHashes.php?", net.requests[0].full_url)
        self.assertIn("i=1", net.requests[0].full_url)
        self.assertEqual(versions, [
            {"md5": "1b1d", "name": "Sonic (USA, Europe) (Ru).md", "labels": ["nointro", "rapatches"],
             "patch_url": "https://github.com/RetroAchievements/RAPatches/raw/main/MD/1.zip"},
            {"md5": "1bc6", "name": "Sonic (USA, Europe).md", "labels": [], "patch_url": ""},
            # Only an https link is opened.
            {"md5": "aa", "name": "", "labels": [], "patch_url": ""},
        ])

    def test_the_camel_case_answer(self):
        api, _net = _api({"GetGameHashes": {"results": [
            {"md5": "CC", "name": "Game.md", "labels": ["redump"], "patchUrl": None},
        ]}})
        self.assertEqual(api.game_hashes(2), [{"md5": "cc", "name": "Game.md", "labels": ["redump"], "patch_url": ""}])

    def test_an_unexpected_answer(self):
        for answer in ([], {"Results": "nope"}, {}):
            api, _net = _api({"GetGameHashes": answer})
            with self.assertRaises(WebApiError):
                api.game_hashes(1)


class GameProgressionTests(unittest.TestCase):
    """Issue 1172: the median times, in seconds."""

    def test_the_medians(self):
        api, net = _api({"GetGameProgression": {
            "ID": 228, "MedianTimeToBeat": 17878, "MedianTimeToBeatHardcore": "19224",
            "MedianTimeToComplete": None, "MedianTimeToMaster": 0,
        }})
        self.assertEqual(api.game_progression(228), {
            "beat": 17878, "beat_hardcore": 19224, "complete": None, "master": None,
        })
        self.assertIn("API_GetGameProgression.php?", net.requests[0].full_url)
        self.assertIn("i=228", net.requests[0].full_url)

    def test_odd_values_are_none(self):
        api, _net = _api({"GetGameProgression": {"MedianTimeToBeat": True, "MedianTimeToMaster": "x",
                                                 "MedianTimeToComplete": [1]}})
        self.assertEqual(api.game_progression(1), {
            "beat": None, "beat_hardcore": None, "complete": None, "master": None,
        })

    def test_a_decimal_time_is_a_time(self):
        api, _net = _api({"GetGameProgression": {"MedianTimeToBeat": "18000.6", "MedianTimeToMaster": 59.7,
                                                 "MedianTimeToComplete": "inf"}})
        times = api.game_progression(1)
        self.assertEqual((times["beat"], times["master"], times["complete"]), (18001, 60, None))

    def test_an_unexpected_answer(self):
        api, _net = _api({"GetGameProgression": []})
        with self.assertRaises(WebApiError):
            api.game_progression(1)


class GameFactsTests(unittest.TestCase):
    """``API_GetGame`` for the game info lookup (issue 1217)."""

    def test_the_summary_fields(self):
        api, net = _api({"GetGame": {
            "Title": "Sonic", "Developer": " Sonic Team ", "Publisher": "Sega", "Genre": "Platformer",
            "Released": "1991-06-23 00:00:00", "ReleasedAtGranularity": "day", "ConsoleID": 1,
        }})
        self.assertEqual(api.game_facts(1), {
            "developer": "Sonic Team", "publisher": "Sega", "genre": "Platformer",
            "released": "1991-06-23 00:00:00", "granularity": "day",
        })
        self.assertIn("API_GetGame.php?", net.requests[0].full_url)
        self.assertIn("i=1", net.requests[0].full_url)

    def test_empty_and_odd_answers(self):
        api, _net = _api({"GetGame": {"Developer": None, "Genre": ""}})
        self.assertEqual(set(api.game_facts(1).values()), {""})
        api, _net = _api({"GetGame": []})
        with self.assertRaises(WebApiError):
            api.game_facts(1)


class AwardTests(unittest.TestCase):
    """The highest award of each game (issue 1171)."""

    def test_completion_progress_keeps_the_award(self):
        row = {"GameID": 5, "Title": "G", "MaxPossible": 10, "NumAwarded": 10, "NumAwardedHardcore": 10,
               "HighestAwardKind": "mastered", "HighestAwardDate": "2024-04-23T21:28:49+00:00"}
        api, _net = _api({"GetUserCompletionProgress": {"Count": 1, "Total": 1, "Results": [row]}})
        games = api.completion_progress()
        self.assertEqual(games[5]["award"], "mastered")
        self.assertEqual(games[5]["award_date"], "2024-04-23T21:28:49+00:00")

    def test_game_progress_asks_for_the_award(self):
        api, net = _api({"GetGameInfoAndUserProgress": {
            "Title": "G", "NumAchievements": 1, "HighestAwardKind": "beaten-hardcore",
            "HighestAwardDate": "2024-01-01T00:00:00+00:00", "Achievements": []}})
        detail = api.game_progress(9)
        self.assertIn("a=1", net.requests[0].full_url)
        self.assertEqual(detail["award"], "beaten-hardcore")
        self.assertEqual(detail["award_date"], "2024-01-01T00:00:00+00:00")


class CompletionTests(unittest.TestCase):
    def test_pages_until_the_total(self):
        def answer(url):
            offset = int(url.split("o=")[1].split("&")[0])
            rows = [{"GameID": offset + i + 1, "Title": "G", "MaxPossible": 10, "NumAwarded": 2,
                     "NumAwardedHardcore": 1} for i in range(2)]
            return {"Count": 2, "Total": 4, "Results": rows}

        with mock.patch.object(web, "PAGE_SIZE", 2):
            api, net = _api({"GetUserCompletionProgress": answer})
            games = api.completion_progress()
        self.assertEqual(sorted(games), [1, 2, 3, 4])
        self.assertEqual(
            games[3],
            {"title": "G", "total": 10, "awarded": 2, "awarded_hardcore": 1, "award": "", "award_date": ""},
        )
        self.assertEqual(len(net.requests), 2)
        self.assertIn("u=player", net.requests[0].full_url)

    def test_stops_on_an_empty_page_and_skips_junk(self):
        api, net = _api({"GetUserCompletionProgress": {"Total": 99, "Results": ["junk", {"GameID": 0}]}})
        # Two junk rows move the offset on; the next page is asked for...
        pages = iter([{"Total": 99, "Results": ["junk", {"GameID": 0}]}, {"Total": 99, "Results": []}])
        net.answers["GetUserCompletionProgress"] = lambda _url: next(pages)
        self.assertEqual(api.completion_progress(), {})
        self.assertEqual(len(net.requests), 2)

    def test_never_more_than_max_pages(self):
        with mock.patch.object(web, "MAX_PAGES", 3):
            api, net = _api({"GetUserCompletionProgress": {"Total": 10**9, "Results": [{"GameID": 1}]}})
            api.completion_progress()
        self.assertEqual(len(net.requests), 3)

    def test_an_unexpected_answer(self):
        api, _net = _api({"GetUserCompletionProgress": []})
        with self.assertRaises(WebApiError):
            api.completion_progress()


class GameProgressTests(unittest.TestCase):
    def test_the_list_in_display_order(self):
        api, net = _api({"GetGameInfoAndUserProgress": {
            "Title": "Star Quest", "NumAchievements": 3, "NumAwardedToUser": 1, "NumAwardedToUserHardcore": 1,
            "Achievements": {
                "2": {"ID": 2, "Title": "B", "Description": "d", "Points": 10, "BadgeName": "222",
                      "DisplayOrder": 2},
                "1": {"ID": 1, "Title": "A", "Points": "5", "BadgeName": "111", "DisplayOrder": 1,
                      "DateEarned": "2026-11-28 10:00:00", "DateEarnedHardcore": "2026-11-28 10:00:00"},
                "x": "junk",
            },
        }})
        detail = api.game_progress(55)
        self.assertIn("g=55", net.requests[0].full_url)
        self.assertEqual([a["title"] for a in detail["achievements"]], ["A", "B"])
        self.assertEqual(detail["achievements"][0]["earned_hardcore"], "2026-11-28 10:00:00")
        self.assertEqual(detail["achievements"][1]["earned"], "")
        self.assertEqual((detail["total"], detail["awarded"], detail["awarded_hardcore"]), (3, 1, 1))

    def test_a_list_shaped_answer_and_a_missing_count(self):
        api, _net = _api({"GetGameInfoAndUserProgress": {"Achievements": [{"ID": 1}]}})
        detail = api.game_progress(1)
        self.assertEqual(detail["total"], 1)
        # No counts: nobody to compare with (issue 1380).
        self.assertEqual((detail["players"], detail["players_hardcore"]), (0, 0))
        self.assertEqual(detail["achievements"][0]["awarded_by"], 0)

    def test_the_unlock_counts(self):
        """How many players have each achievement, and how many played (issue 1380)."""
        api, _net = _api({"GetGameInfoAndUserProgress": {
            "NumDistinctPlayers": 200, "NumDistinctPlayersHardcore": 80,
            "Achievements": [{"ID": 1, "NumAwarded": "50", "NumAwardedHardcore": 20}],
        }})
        detail = api.game_progress(1)
        self.assertEqual((detail["players"], detail["players_hardcore"]), (200, 80))
        item = detail["achievements"][0]
        self.assertEqual((item["awarded_by"], item["awarded_by_hardcore"]), (50, 20))

    def test_the_unlock_counts_in_camel_case_and_the_casual_total(self):
        api, _net = _api({"GetGameInfoAndUserProgress": {
            "numDistinctPlayersCasual": 496, "numDistinctPlayersHardcore": 350,
            "Achievements": [{"ID": 1, "numAwarded": 9, "numAwardedHardcore": 4}],
        }})
        detail = api.game_progress(1)
        self.assertEqual((detail["players"], detail["players_hardcore"]), (496, 350))
        item = detail["achievements"][0]
        self.assertEqual((item["awarded_by"], item["awarded_by_hardcore"]), (9, 4))

    def test_an_unexpected_answer(self):
        api, _net = _api({"GetGameInfoAndUserProgress": []})
        with self.assertRaises(WebApiError):
            api.game_progress(1)


PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 20


class BadgeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.dir = Path(self._tmp.name) / "badges"

    def tearDown(self):
        self._tmp.cleanup()

    def test_downloaded_once_then_cached(self):
        net = FakeNet({"Badge/": PNG})
        path = web.fetch_badge(self.dir, "250336", opener=net)
        self.assertEqual(path, self.dir / "250336.png")
        self.assertEqual(path.read_bytes(), PNG)
        self.assertEqual(net.requests[0].full_url, web.BADGE_BASE + "250336.png")
        self.assertEqual(web.fetch_badge(self.dir, "250336", opener=net), path)
        self.assertEqual(len(net.requests), 1)

    def test_the_locked_variant(self):
        net = FakeNet({"Badge/": PNG})
        path = web.fetch_badge(self.dir, "1", locked=True, opener=net)
        self.assertEqual(path.name, "1_lock.png")

    def test_a_name_that_is_not_a_plain_name_is_refused(self):
        net = FakeNet({})
        self.assertIsNone(web.fetch_badge(self.dir, "../etc", opener=net))
        self.assertIsNone(web.fetch_badge(self.dir, "", opener=net))
        self.assertIsNone(web.badge_file(self.dir, None))
        self.assertEqual(net.requests, [])

    def test_failures_cache_nothing(self):
        self.assertIsNone(web.fetch_badge(self.dir, "1", opener=FakeNet({"Badge/": OSError("down")})))
        self.assertIsNone(web.fetch_badge(self.dir, "2", opener=FakeNet({"Badge/": b"<html>"})))
        self.assertFalse(self.dir.exists() and any(self.dir.iterdir()))

    def test_an_unwritable_cache(self):
        with mock.patch.object(web, "atomic_write_bytes", side_effect=OSError("full")):
            self.assertIsNone(web.fetch_badge(self.dir, "1", opener=FakeNet({"Badge/": PNG})))

    def test_the_real_opener_is_urllib(self):
        with mock.patch("urllib.request.urlopen", return_value=_Response(PNG)):
            self.assertIsNotNone(web.fetch_badge(self.dir, "9"))


if __name__ == "__main__":
    unittest.main()
