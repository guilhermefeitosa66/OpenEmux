"""Reading metadata out of file names (issue 1029)."""

import unittest

from openemux.core.filename_pattern import (
    ERROR_EMPTY,
    ERROR_UNKNOWN,
    TOKENS,
    PatternError,
    compile_pattern,
)


class PatternTests(unittest.TestCase):
    def test_the_no_intro_shape(self):
        pattern = compile_pattern("%title% (%region%) (%version%)")
        self.assertEqual(pattern.fields, ["region", "version"])
        self.assertEqual(
            pattern.extract("Contra (USA) (Rev 1)"), {"region": "USA", "version": "Rev 1"}
        )
        # Each token takes the shortest run that lets the rest of the name match.
        self.assertEqual(
            pattern.extract("Super Mario Bros. (World) (Rev A)"), {"region": "World", "version": "Rev A"}
        )

    def test_the_whole_name_must_match(self):
        pattern = compile_pattern("%title% (%region%)")
        self.assertIsNone(pattern.extract("Contra"))
        self.assertIsNone(pattern.extract(""))
        self.assertIsNone(pattern.extract(None))
        self.assertEqual(pattern.extract("Contra (USA)"), {"region": "USA"})

    def test_literal_text_is_not_a_regex(self):
        pattern = compile_pattern("[%developer%] %any%.v%version%")
        self.assertEqual(pattern.extract("[Konami] Contra.v1.1"), {"developer": "Konami", "version": "1.1"})
        self.assertIsNone(pattern.extract("(Konami) Contra.v1.1"))

    def test_empty_values_are_dropped_and_values_cleaned(self):
        pattern = compile_pattern("%title% (%region%)")
        self.assertEqual(pattern.extract("Contra ( )"), {})
        self.assertEqual(pattern.extract("Contra ( Japan )"), {"region": "Japan"})

    def test_tokens_are_case_insensitive_and_repeat(self):
        pattern = compile_pattern(" %TITLE% - %Region% - %region% ")
        self.assertEqual(pattern.text, "%TITLE% - %Region% - %region%")
        self.assertEqual(pattern.fields, ["region"])
        self.assertEqual(pattern.extract("Game - USA - Europe"), {"region": "Europe"})

    def test_unknown_token_is_refused(self):
        with self.assertRaises(PatternError) as caught:
            compile_pattern("%title% (%foo%)")
        self.assertEqual((caught.exception.kind, caught.exception.token), (ERROR_UNKNOWN, "%foo%"))
        self.assertIn("%foo%", str(caught.exception))
        # Notes are not a token: they are one game's own text.
        with self.assertRaises(PatternError):
            compile_pattern("%notes%")

    def test_a_pattern_must_store_something(self):
        for text in ("", None, "plain text", "%title% (%any%)"):
            with self.assertRaises(PatternError) as caught:
                compile_pattern(text)
            self.assertEqual(caught.exception.kind, ERROR_EMPTY)
            self.assertEqual(str(caught.exception), ERROR_EMPTY)

    def test_tokens(self):
        # The rating (issue 1082) and the play status (issue 1171) are bulk
        # fields, so a pattern may read them too.
        self.assertEqual(TOKENS[:5], ("title", "any", "rating", "status", "subtitle"))
        self.assertNotIn("notes", TOKENS)


if __name__ == "__main__":
    unittest.main()
