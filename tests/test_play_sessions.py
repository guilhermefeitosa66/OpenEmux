"""The log of play sessions: what it keeps, follows and survives (issue 1457)."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from openemux.core.play_sessions import PlaySessions
from openemux.core.state_recovery import reset_quarantine_log

GAME = "/roms/SFC/Example.sfc"
OTHER = "/roms/SFC/Other.sfc"
START = 1798000000


class _LogCase(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.addCleanup(reset_quarantine_log)
        self.file = Path(self._tmp.name) / "play_sessions.json"
        self.log = PlaySessions(self.file)

    def reopened(self):
        return PlaySessions(self.file)


class RecordingTests(_LogCase):
    def test_a_session_is_saved_in_the_documented_shape(self):
        self.log.record(GAME, "SFC", START + 0.9, 2710)
        self.assertEqual(
            json.loads(self.file.read_text(encoding="utf-8")),
            {GAME: {"console": "SFC", "sessions": [[START, 2710]]}},
        )

    def test_sessions_come_back_oldest_first(self):
        # A clock set back between two games dates the second one earlier.
        self.log.record(GAME, "SFC", START, 60)
        self.log.record(GAME, "SFC", START - 500, 90)
        log = self.reopened()
        self.assertEqual(log.sessions(GAME), [(START - 500, 90), (START, 60)])
        self.assertEqual(log.console(GAME), "SFC")
        self.assertEqual(log.paths(), [GAME])

    def test_a_session_under_a_second_is_not_one(self):
        self.log.record(GAME, "SFC", START, 0)
        self.assertEqual(self.log.sessions(GAME), [])
        self.assertFalse(self.file.exists())

    def test_a_game_not_in_the_log_has_nothing(self):
        self.assertEqual(self.log.sessions(GAME), [])
        self.assertEqual(self.log.console(GAME), "")

    def test_the_file_stays_small(self):
        # The issue promises 25 to 50 bytes a session.
        for number in range(100):
            self.log.record(GAME, "SFC", START + number * 86400, 2710)
        self.assertLess(self.file.stat().st_size, 100 * 50)


class FollowingTests(_LogCase):
    def test_a_rename_carries_the_sessions(self):
        self.log.record(GAME, "SFC", START, 60)
        self.log.repath("SFC", GAME, OTHER)
        self.assertEqual(self.reopened().sessions(OTHER), [(START, 60)])
        self.assertEqual(self.reopened().sessions(GAME), [])

    def test_a_path_with_sessions_of_its_own_joins_both(self):
        self.log.record(GAME, "SFC", START + 100, 60)
        self.log.record(OTHER, "SFC", START, 30)
        self.log.repath("SFC", GAME, OTHER)
        self.assertEqual(self.reopened().sessions(OTHER), [(START, 30), (START + 100, 60)])

    def test_a_game_moved_to_another_console_is_that_consoles(self):
        self.log.record("/roms/GB/Example.gbc", "GB", START, 60)
        self.log.repath("GBC", "/roms/GB/Example.gbc", "/roms/GBC/Example.gbc")
        self.assertEqual(self.reopened().console("/roms/GBC/Example.gbc"), "GBC")

    def test_a_deleted_games_sessions_go_with_it(self):
        self.log.record(GAME, "SFC", START, 60)
        self.log.record(OTHER, "SFC", START, 60)
        self.log.forget(GAME)
        self.assertEqual(self.reopened().paths(), [OTHER])

    def test_a_game_never_played_writes_nothing(self):
        self.log.repath("SFC", GAME, OTHER)
        self.log.forget(GAME)
        self.assertFalse(self.file.exists())


class DamageTests(_LogCase):
    def test_a_file_that_does_not_parse_is_kept_aside(self):
        for text in ("{not json", "[1]"):
            with self.subTest(text=text):
                self.file.write_text(text, encoding="utf-8")
                with self.assertLogs("openemux.core.state_recovery", "ERROR"):
                    log = self.reopened()
                self.assertEqual(log.paths(), [])
                kept = list(self.file.parent.glob("play_sessions.json.broken-*"))
                self.assertIn(text, [path.read_text(encoding="utf-8") for path in kept])
                log.record(GAME, "SFC", START, 60)
                self.assertEqual(self.reopened().sessions(GAME), [(START, 60)])

    def test_the_good_sessions_of_a_hand_edited_file_are_kept(self):
        self.file.write_text(
            '{"%s": {"console": "SFC", "sessions": '
            '[[%d, 60], [1], "ab", 7, null, [1, Infinity], ["x", 5], [5, 0]]},'
            ' "/a": 1, "/b": {"sessions": 5}, "/c": {"sessions": [[1]]},'
            ' "/d": {"sessions": [[1, 2]]}}' % (GAME, START),
            encoding="utf-8",
        )
        log = self.reopened()
        self.assertEqual(log.sessions(GAME), [(START, 60)])
        self.assertEqual(log.paths(), [GAME, "/d"])
        self.assertEqual(log.console("/d"), "")

    def test_a_session_with_an_impossible_date_or_length_is_dropped(self):
        for bad in ("1e999", "NaN", "1e300", "9" * 400, "-5"):
            with self.subTest(bad[:20]):
                self.file.write_text(
                    '{"%s": {"console": "SFC", "sessions": [[%d, 60], [%s, 60], [%d, %s]]}}'
                    % (GAME, START, bad, START, bad),
                    encoding="utf-8",
                )
                self.assertEqual(self.reopened().sessions(GAME), [(START, 60)])

    def test_a_log_that_cannot_be_written_raises_nothing(self):
        with mock.patch(
            "openemux.core.play_sessions.atomic_write_text", side_effect=OSError("disk full")
        ), self.assertLogs("openemux.core.play_sessions", "INFO"):
            self.log.record(GAME, "SFC", START, 60)
        # Still in memory, so the next write that works saves it too.
        self.log.record(OTHER, "SFC", START, 60)
        self.assertEqual(self.reopened().sessions(GAME), [(START, 60)])


if __name__ == "__main__":
    unittest.main()
