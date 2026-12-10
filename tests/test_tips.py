import random
import unittest
from pathlib import Path

from openemux.core.input_actions import DEFAULT_KEYBOARD_BINDINGS
from openemux.core.tips import (
    ACTION_DETAILS,
    ACTION_GAME_MENU,
    ACTION_SETTINGS,
    CONDITIONS,
    TIP_ICON,
    TIP_KEYS,
    TIPS,
    TIPS_BY_KEY,
    Tip,
    TipDeck,
    format_key_label,
    render_tip,
    tip_key_labels,
)
from openemux.i18n import LOCALE_TRANSLATIONS, SUPPORTED_LOCALES, tr


class TipCatalogTests(unittest.TestCase):
    def test_tip_list_is_not_empty(self):
        self.assertGreaterEqual(len(TIP_KEYS), 6)
        self.assertEqual(len(TIP_KEYS), len(set(TIP_KEYS)))

    def test_every_tip_is_translated_in_every_locale(self):
        for locale in SUPPORTED_LOCALES:
            catalog = LOCALE_TRANSLATIONS[locale]
            for key in TIP_KEYS:
                self.assertIn(key, catalog, f"{locale} is missing {key}")
                text = catalog[key]
                self.assertTrue(text.strip(), f"{locale}/{key} is empty")
                self.assertNotEqual(text, key, f"{locale}/{key} falls back to the raw key")

    def test_translations_are_not_english_copies(self):
        english = LOCALE_TRANSLATIONS["en"]
        for locale in SUPPORTED_LOCALES:
            if locale == "en":
                continue
            for key in TIP_KEYS:
                self.assertNotEqual(
                    LOCALE_TRANSLATIONS[locale][key],
                    english[key],
                    f"{locale}/{key} is an untranslated English placeholder",
                )

    def test_tips_render_in_every_locale_and_stay_short(self):
        for locale in SUPPORTED_LOCALES:
            for key in TIP_KEYS:
                text = render_tip(lambda k, _loc=locale, **kw: tr(_loc, k, **kw), key)
                self.assertNotIn("{", text, f"{locale}/{key} has an unresolved placeholder")
                self.assertLessEqual(len(text), 70, f"{locale}/{key} is too long: {text!r}")


class KeyLabelTests(unittest.TestCase):
    def test_labels_follow_the_shipped_defaults(self):
        labels = tip_key_labels()
        self.assertEqual(labels["save_key"], format_key_label(DEFAULT_KEYBOARD_BINDINGS["save_state"]))
        self.assertEqual(labels["hotkey"], format_key_label(DEFAULT_KEYBOARD_BINDINGS["enable_hotkey"]))

    def test_format_key_label(self):
        self.assertEqual(format_key_label("f2"), "F2")
        self.assertEqual(format_key_label("right shift"), "Right Shift")
        self.assertEqual(format_key_label("z"), "Z")
        self.assertEqual(format_key_label(""), "")
        self.assertEqual(format_key_label(None), "")

    def test_retroarch_tokens_read_as_keys(self):
        # Bindings are stored as RetroArch tokens since issue #144, and
        # "num1" or "pageup" is not what anyone reads off their keyboard.
        self.assertEqual(format_key_label("num1"), "1")
        self.assertEqual(format_key_label("keypad7"), "Keypad 7")
        self.assertEqual(format_key_label("pageup"), "Page Up")
        self.assertEqual(format_key_label("pagedown"), "Page Down")
        self.assertEqual(format_key_label("equals"), "=")
        self.assertEqual(format_key_label("rshift"), "Right Shift")
        self.assertEqual(format_key_label("del"), "Delete")


class TipDeckTests(unittest.TestCase):
    """The shuffled walk (issue 1299): every tip once before any repeats."""

    def test_an_empty_deck_has_no_tip(self):
        self.assertIsNone(TipDeck([]).next_tip())

    def test_a_single_tip_repeats(self):
        deck = TipDeck([Tip("a")])
        self.assertEqual(deck.next_tip().key, "a")
        self.assertEqual(deck.next_tip().key, "a")

    def test_every_tip_shows_once_before_any_repeats(self):
        deck = TipDeck(rng=random.Random(1234))
        for _round in range(20):
            shown = [deck.next_tip().key for _ in TIPS]
            self.assertEqual(sorted(shown), sorted(TIP_KEYS))

    def test_never_the_same_tip_twice_in_a_row_across_rounds(self):
        deck = TipDeck(rng=random.Random(7))
        previous = None
        for _ in range(len(TIPS) * 50):
            tip = deck.next_tip()
            self.assertIsNot(tip, previous)
            previous = tip

    def test_a_round_that_would_open_with_the_last_tip_swaps_it_away(self):
        class Reverse:
            # Deals the same order every round, so the tip that ends one
            # round would open the next.
            @staticmethod
            def shuffle(order):
                order.sort(key=lambda tip: tip.key)

        deck = TipDeck([Tip("a"), Tip("b"), Tip("c")], rng=Reverse())
        shown = [deck.next_tip().key for _ in range(4)]
        self.assertEqual(shown[:3], ["c", "b", "a"])
        self.assertNotEqual(shown[3], "a")

    def test_a_skipped_tip_never_lets_the_one_on_screen_open_the_next_round(self):
        # Review of issue 1299: the tip dealt last is skipped for its
        # condition, and the one before it is the tip already on screen.
        class Fixed:
            @staticmethod
            def shuffle(order):
                order[:] = [Tip("b"), Tip("a"), Tip("s", condition="no")]

        deck = TipDeck([Tip("a"), Tip("b"), Tip("s", condition="no")], rng=Fixed())
        deck.current = Tip("a")
        self.assertEqual(deck.next_tip(lambda _condition: False).key, "b")

    def test_the_tip_on_screen_shows_again_when_nothing_else_applies(self):
        class Fixed:
            @staticmethod
            def shuffle(order):
                order[:] = [Tip("s", condition="no"), Tip("a")]

        deck = TipDeck([Tip("a"), Tip("s", condition="no")], rng=Fixed())
        deck.current = Tip("a")
        self.assertEqual(deck.next_tip(lambda _condition: False).key, "a")
        self.assertEqual(deck.current.key, "a")

    def test_a_tip_whose_condition_fails_is_skipped(self):
        deck = TipDeck([Tip("a", condition="no"), Tip("b")], rng=random.Random(3))
        asked = []

        def applies(condition):
            asked.append(condition)
            return False

        for _ in range(5):
            self.assertEqual(deck.next_tip(applies).key, "b")
        self.assertTrue(asked)
        self.assertEqual(set(asked), {"no"})

    def test_the_condition_is_asked_only_about_the_tip_coming_up(self):
        deck = TipDeck([Tip("a", condition="x"), Tip("b", condition="y")], rng=random.Random(5))
        asked = []

        def applies(condition):
            asked.append(condition)
            return True

        deck.next_tip(applies)
        self.assertEqual(len(asked), 1)

    def test_no_tip_when_no_condition_holds(self):
        deck = TipDeck([Tip("a", condition="x"), Tip("b", condition="y")])
        self.assertIsNone(deck.next_tip(lambda _condition: False))
        self.assertIsNone(deck.current)

    def test_without_an_answer_every_tip_applies(self):
        deck = TipDeck([Tip("a", condition="x")])
        self.assertEqual(deck.next_tip().key, "a")
        self.assertEqual(deck.current.key, "a")


class TipCatalogShapeTests(unittest.TestCase):
    def test_every_action_names_a_known_kind_and_place(self):
        # That each Settings place exists is checked where GTK is loaded
        # (test_window, TheTipBarTests).
        details_tabs = {"summary", "info", "artwork", "file", "personal"}
        for tip in TIPS:
            if tip.action is None:
                continue
            kind = tip.action[0]
            self.assertIn(kind, (ACTION_SETTINGS, ACTION_DETAILS, ACTION_GAME_MENU), tip.key)
            if kind == ACTION_DETAILS:
                self.assertIn(tip.action[1], details_tabs, tip.key)

    def test_every_condition_is_one_the_window_answers(self):
        for tip in TIPS:
            if tip.condition is not None:
                self.assertIn(tip.condition, CONDITIONS, tip.key)

    def test_tips_by_key_holds_every_tip(self):
        self.assertEqual(set(TIPS_BY_KEY), set(TIP_KEYS))

    def test_key_combination_tips_stay_plain_text(self):
        for key in ("tips.save_state", "tips.load_state", "tips.fast_forward", "tips.big_picture"):
            self.assertIsNone(TIPS_BY_KEY[key].action, key)


class TipIconTests(unittest.TestCase):
    def test_the_marker_is_a_bundled_symbolic_icon(self):
        # A symbolic icon, not an emoji (issue 1299). Adwaita has no bulb, so
        # OpenEmux draws its own and bundles it with the symbolic icons.
        self.assertTrue(TIP_ICON.endswith("-symbolic"))
        icons = Path(__file__).resolve().parents[1] / "src/openemux/ui/assets/icons/symbolic/hicolor/scalable/actions"
        self.assertTrue((icons / f"{TIP_ICON}.svg").is_file())


class NoHotkeyTests(unittest.TestCase):
    """The default binds no hotkey modifier: the key tips say "Press F2"."""

    def test_with_no_hotkey_the_direct_wording_is_used(self):
        self.assertEqual(DEFAULT_KEYBOARD_BINDINGS["enable_hotkey"], "")
        text = render_tip(lambda k, **kw: tr("en", k, **kw), "tips.save_state")
        self.assertEqual(text, "Press F2 in a game to save your state")

    def test_with_a_hotkey_the_hold_wording_is_used(self):
        bindings = dict(DEFAULT_KEYBOARD_BINDINGS, enable_hotkey="rshift")
        text = render_tip(lambda k, **kw: tr("en", k, **kw), "tips.save_state", bindings)
        self.assertEqual(text, "Hold Right Shift and press F2 to save your state")

    def test_every_hotkey_tip_has_a_direct_wording_in_every_locale(self):
        for locale in SUPPORTED_LOCALES:
            for tip in TIPS:
                if not tip.direct:
                    continue
                key = tip.direct
                self.assertIn(key, LOCALE_TRANSLATIONS[locale], f"{locale} is missing {key}")
                text = render_tip(lambda k, _loc=locale, **kw: tr(_loc, k, **kw), tip.key)
                self.assertNotIn("{", text, f"{locale}/{key}")
                self.assertLessEqual(len(text), 70, f"{locale}/{key} is too long: {text!r}")

    def test_no_tip_renders_an_empty_key_name(self):
        for tip in TIPS:
            text = render_tip(lambda k, **kw: tr("en", k, **kw), tip.key)
            self.assertNotIn("  ", text, tip.key)


class KeyLabelFallbackTests(unittest.TestCase):
    """The name of a key nothing in the table knows about."""

    def test_a_plain_word_is_capitalised(self):
        self.assertEqual(format_key_label("insert"), "Insert")

    def test_a_two_word_binding_capitalises_both(self):
        self.assertEqual(format_key_label("scroll lock"), "Scroll Lock")

    def test_a_tip_with_no_key_renders_nothing_at_all(self):
        # The caller asks for whatever tip is current; there may be none.
        self.assertEqual(render_tip(lambda key, **_kw: key, ""), "")
        self.assertEqual(render_tip(lambda key, **_kw: key, None), "")


if __name__ == "__main__":
    unittest.main()
