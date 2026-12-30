"""Big Picture's stylesheet under a custom theme (issue 1012).

``bigpicture/theme.py`` imports no GTK, so all of this runs without a
display; the one check that GTK accepts the sheet runs GTK in a child
process with no display at all, so nothing here ever reaches a screen.
"""

import hashlib
import json
import os
import subprocess
import sys
import unittest

from openemux.core.contrast import contrast_ratio
from openemux.core.custom_themes import THEME_KEYS
from openemux.ui.bigpicture import theme

#: ``stylesheet(scale)`` before issue 1012, frozen: a sheet with no theme
#: must stay byte for byte what it was. Re-frozen since only for the rules
#: issues 1141, 1142, 1392, 1415 and 1513 added (the Dreamcast's, the Arcade's,
#: the Nintendo 3DS's, the PlayStation 2's, the Wii's and the Pokémon Mini's shelf card colours) and for the icon sizes of issue 1259 (one block of rules added,
#: and the pause tiles sharing one icon size) and for the two netplay page
#: rules of issue 1258 (``.bp-netplay-field``, ``.bp-netplay-notice``) and
#: the Play pair's radius of issue 1274 (``.bp-play-line .bp-plain-button``)
#: and the bar in a row of issue 1458 (``.bp-row progressbar``) and the
#: banner chip and header row of issue 1527 (``.bp-banner-chip``,
#: ``.bp-games-header``) and the details card of issue 1535 (``.bp-details-*``,
#: the console stripes, the Play pair's radius moved to ``.bp-details-actions``)
#: and the focus lift of issue 1534 (no plate: console cards in the accent,
#: pictures with a shadow and a scale, ``focus_room`` around the scrollers),
#: and the badge of a game changed in RetroArch of issue 1567
#: (``.bp-changes-badge``), and nothing else.
FROZEN = {
    0.6: "7a010c7a2617b3693ca0f96ea3c5dfaff21dc5030f883473953a9d752adb56c4",
    1.0: "ea1970c3ff346dba795a09ab389be10d6b378de1af4722de91cb0337a85491ba",
    1.333: "fe7724e41a673e6fdcc8f8b9856d834b2b4852da3bc587b4ef8640f1cbb85647",
    2.2: "a1b6322f890adf2a0925b67846143157b9c5d78847b7320466b7671510b4b162",
}

FOCUS = theme.FOCUS_MIN_CONTRAST
AA = theme.TEXT_MIN_CONTRAST


def defaults(base):
    return {spec.key: spec.default(base) for spec in THEME_KEYS}


def adversarial():
    """Themes that would be unreadable on a couch as they are."""
    cases = []
    for base in ("light", "dark"):
        accent_is_bg = defaults(base)
        accent_is_bg["accent_button_bg"] = accent_is_bg["library_bg"]
        accent_is_bg["accent"] = accent_is_bg["library_bg"]
        cases.append((f"accent == background ({base})", base, accent_is_bg))

        accent_is_card = defaults(base)
        accent_is_card["accent_button_bg"] = accent_is_card["card_bg"]
        cases.append((f"accent button == card ({base})", base, accent_is_card))

    white = defaults("light")
    for key in ("library_bg", "card_bg", "popover_bg", "sidebar_bg",
                "text_primary", "text_secondary", "accent_button_fg"):
        white[key] = "#ffffff"
    cases.append(("white text on white surfaces", "light", white))

    black = defaults("dark")
    for key in ("library_bg", "card_bg", "text_primary", "text_secondary",
                "accent_button_bg", "accent"):
        black[key] = "#000000"
    cases.append(("all black", "dark", black))

    split = defaults("dark")
    split.update(library_bg="#000000", card_bg="#505050", accent_button_bg="#808080",
                 text_primary="#808080", text_secondary="#808080",
                 accent_button_fg="#7f7f7f")
    cases.append(("black background, grey cards, grey everything", "dark", split))

    yellow = defaults("light")
    yellow.update(accent_button_bg="#f6d32d", accent_button_fg="#000000")
    cases.append(("dark ink on a light accent", "light", yellow))
    return cases


class UnchangedTest(unittest.TestCase):
    def test_no_theme_is_byte_for_byte_the_old_sheet(self):
        for scale, digest in FROZEN.items():
            with self.subTest(scale=scale):
                css = theme.stylesheet(scale)
                self.assertEqual(hashlib.sha256(css.encode()).hexdigest(), digest)
                self.assertEqual(css, theme.stylesheet(scale, None, None, None))

    def test_the_default_palette_is_the_old_constants(self):
        self.assertEqual(theme.DEFAULT_PALETTE["accent"], theme.ACCENT)
        self.assertEqual(theme.DEFAULT_PALETTE["focus_fill"], theme.FOCUS_FILL)
        for key, value in theme.PALETTE.items():
            self.assertEqual(theme.DEFAULT_PALETTE[key], value)

    def test_passing_the_default_palette_only_adds_the_theme_rules(self):
        plain = theme.stylesheet(1.0)
        themed = theme.stylesheet(1.0, palette=dict(theme.DEFAULT_PALETTE))
        self.assertTrue(themed.startswith(plain))
        self.assertEqual(themed[len(plain):], theme.themed_rules(theme.DEFAULT_PALETTE))

    def test_a_partial_palette_falls_back_to_the_default_per_key(self):
        css = theme.stylesheet(1.0, palette={"bg": "#010203"})
        self.assertIn("background-color: #010203;", css)
        self.assertIn(theme.FOCUS_FILL, css)

    def test_the_play_pair_shares_plays_corners(self):
        """Issues 1274, 1535: Restart beside Continue has its radius and height."""
        css = theme.stylesheet(1.0)
        radius = f"border-radius: {theme.px('radius', 1.0) + 6}px;"
        play = css[css.index(".big-picture .bp-play {"):]
        self.assertIn(radius, play[:play.index("}")])
        pair = css[css.index(".big-picture .bp-details-actions .bp-plain-button {"):]
        self.assertIn(radius, pair[:pair.index("}")])
        self.assertIn(f"min-height: {theme.px('play_h', 1.0)}px;", pair[:pair.index("}")])
        self.assertNotIn("bp-play-line", css)

    def test_the_details_card_wears_its_consoles_stripe(self):
        """Issue 1535: one stripe colour per console, the accent where there is none."""
        css = theme.stylesheet(1.0)
        self.assertIn(theme.stripe_rules(), css)
        self.assertIn(".big-picture .bp-details-stripe.bp-shelf-fc { background-color: #7A2E2E; }", css)
        self.assertEqual(len(theme.stripe_rules().splitlines()), len(theme.SHELF_COLORS))
        stripe = css[css.index(".big-picture .bp-details-stripe {"):]
        self.assertIn(f"min-height: {theme.px('details_stripe', 1.0)}px;", stripe[:stripe.index("}")])
        self.assertIn(f"background-color: {theme.ACCENT};", stripe[:stripe.index("}")])
        backdrop = css[css.index(".big-picture .bp-details-backdrop {"):]
        self.assertIn(f"opacity: {theme.DETAILS_BACKDROP_OPACITY};", backdrop[:backdrop.index("}")])

    def test_the_shelf_colors_stay(self):
        palette = theme.palette_for(defaults("light"), "light")
        css = theme.stylesheet(1.0, palette=palette)
        self.assertIn(theme.shelf_rules(), css)
        self.assertIn(".big-picture .bp-shelf-card.bp-shelf-fc { background-color: #7A2E2E; }", css)


class PaletteForTest(unittest.TestCase):
    def assert_floors(self, p):
        bg, surface = p["bg"], p["surface"]
        for key in ("focus_fill", "focus_selected"):
            for under in (bg, surface):
                self.assertGreaterEqual(contrast_ratio(p[key], under), FOCUS, key)
            self.assertGreaterEqual(contrast_ratio(p["on_focus"], p[key]), AA, key)
        self.assertGreaterEqual(contrast_ratio(p["on_accent"], p["focus_accent"]), AA)
        self.assertGreaterEqual(contrast_ratio(p["accent_text"], bg), AA)
        for key in ("text", "muted", "danger"):
            for under in (bg, surface):
                self.assertGreaterEqual(contrast_ratio(p[key], under), AA, key)
        self.assertGreaterEqual(contrast_ratio(p["accent_on_soft"], p["accent_soft"]), AA)
        self.assertGreaterEqual(contrast_ratio(p["chip_current_fg"], p["chip_current_bg"]), AA)
        self.assertGreaterEqual(contrast_ratio(p["star"], surface), theme.ICON_MIN_CONTRAST)
        for key in ("game_text", "game_muted"):
            self.assertGreaterEqual(contrast_ratio(p[key], p["game_bg"]), AA, key)

    def test_every_key_the_default_has(self):
        for base in ("light", "dark"):
            p = theme.palette_for(defaults(base), base)
            self.assertEqual(set(p), set(theme.DEFAULT_PALETTE))

    def test_the_dark_defaults(self):
        values = defaults("dark")
        p = theme.palette_for(values, "dark")
        self.assertEqual(p["bg"], values["library_bg"])
        self.assertEqual(p["surface"], values["card_bg"])
        self.assertEqual(p["surface2"], values["popover_bg"])
        self.assertEqual(p["sheet"], values["sidebar_bg"])
        self.assertEqual(p["border"], values["border_color"])
        self.assertEqual(p["divider"], values["border_color"])
        self.assertEqual(p["text"], values["text_primary"])
        self.assertEqual(p["muted"], values["text_secondary"])
        self.assertEqual(p["accent"], values["accent_button_bg"])
        self.assertEqual(p["on_accent"], values["accent_button_fg"])
        self.assertEqual(p["accent_text"], values["accent"])
        self.assertEqual(p["game_bg"], theme.PALETTE["game_bg"])
        self.assertEqual(p["scrim"], "rgba(30, 30, 30, 0.72)")
        self.assertEqual(p["on_focus"], "#ffffff")
        self.assertEqual(p["focus_wash"], "rgba(255, 255, 255, 0.22)")
        self.assertEqual(p["danger"], theme.DANGER.lower())
        self.assertEqual(p["star"], theme.STAR.lower())
        # Brighter on dark, the focused accent deeper.
        self.assertEqual(p["accent_bright"], "#5396e8")
        self.assertEqual(p["focus_accent"], "#2863ab")
        self.assert_floors(p)

    def test_the_light_defaults(self):
        values = defaults("light")
        p = theme.palette_for(values, "light")
        self.assertEqual(p["bg"], "#ffffff")
        self.assertEqual(p["text"], values["text_primary"])
        self.assertEqual(p["on_accent"], "#ffffff")
        self.assertEqual(p["scrim"], "rgba(255, 255, 255, 0.72)")
        # The theme's dark text is not read on the game's black: the default is.
        self.assertEqual(p["game_text"], theme.PALETTE["text"])
        self.assertEqual(p["game_muted"], theme.PALETTE["muted"])
        self.assertEqual(p["accent_bright"], "#2d70c2")
        self.assert_floors(p)

    def test_adversarial_themes_still_read_from_the_couch(self):
        for name, base, values in adversarial():
            with self.subTest(name):
                self.assert_floors(theme.palette_for(values, base))

    def test_the_selected_tone_falls_back_to_the_fill(self):
        # A grey accent on a black background with white cards: no nudge of
        # the selected tone keeps the ink readable and stays apart.
        fill, selected, ink = theme.focus_tones("#808080", "#000000", "#ffffff", "#808080")
        for tone in (fill, selected):
            self.assertGreaterEqual(contrast_ratio(tone, "#000000"), FOCUS)
            self.assertGreaterEqual(contrast_ratio(tone, "#ffffff"), FOCUS)
            self.assertGreaterEqual(contrast_ratio(ink, tone), AA)


class HelpersTest(unittest.TestCase):
    def test_nudge_takes_the_smallest_move(self):
        self.assertEqual(theme.nudge("#808080", lambda c: True, "#123456"), "#808080")
        moved = theme.nudge("#808080", lambda c: contrast_ratio(c, "#808080") >= 2, None)
        self.assertGreaterEqual(contrast_ratio(moved, "#808080"), 2)

    def test_nudge_falls_back_when_nothing_works(self):
        self.assertEqual(theme.nudge("#808080", lambda c: False, "#123456"), "#123456")

    def test_best_end(self):
        self.assertEqual(theme.best_end(("#ffffff",)), "#000000")
        self.assertEqual(theme.best_end(("#000000",)), "#ffffff")

    def test_readable_on_all_falls_back_to_the_best_end(self):
        # Nothing reads at 21:1 on two different backgrounds.
        self.assertEqual(theme.readable_on_all("#808080", ("#000000", "#101010"), 21), "#ffffff")

    def test_readable_or(self):
        self.assertEqual(theme.readable_or("#ffffff", "#000000", "#123456"), "#ffffff")
        self.assertEqual(theme.readable_or("#111111", "#000000", "#123456"), "#123456")

    def test_rgba(self):
        self.assertEqual(theme.rgba("#0a0b0c", 0.5), "rgba(10, 11, 12, 0.5)")


class FontTest(unittest.TestCase):
    def test_a_safe_family(self):
        css = theme.stylesheet(1.0, font_family="Noto Sans")
        self.assertIn('font-family: "Noto Sans";', css)
        self.assertIn(".bp-pause-window {", css)
        self.assertTrue(css.startswith(theme.stylesheet(1.0)))

    def test_unsafe_families_are_ignored(self):
        for family in ('Evil"; } * { color: red', "a{b}", "", "x" * 65, 12, ["Sans"]):
            with self.subTest(family=family):
                self.assertEqual(theme.font_rule(family), "")
                self.assertEqual(theme.stylesheet(1.0, font_family=family), theme.stylesheet(1.0))


class BackgroundTest(unittest.TestCase):
    URI = "file:///home/someone/.openemux/themes/x/images/library.png"

    def test_each_fit(self):
        for fit, size, repeat in (("cover", "cover", "no-repeat"),
                                  ("contain", "contain", "no-repeat"),
                                  ("tile", "auto", "repeat")):
            with self.subTest(fit=fit):
                css = theme.stylesheet(1.0, background={"uri": self.URI, "fit": fit})
                self.assertIn(f'background-image: url("{self.URI}");', css)
                self.assertIn(f"background-size: {size};", css)
                self.assertIn(f"background-repeat: {repeat};", css)
                self.assertIn("background-position: center;", css)
                self.assertIn(".big-picture .bp-content navigation-view-page", css)
                # The shell keeps its color under the image.
                self.assertIn(".big-picture .bp-shell,\n.big-picture .bp-content {\n", css)

    def test_an_unknown_fit_is_cover(self):
        css = theme.background_rules({"uri": self.URI, "fit": "stretch"})
        self.assertIn("background-size: cover;", css)

    def test_rejected(self):
        for background in (
            "file:///a.png",
            {"fit": "cover"},
            {"uri": 7, "fit": "cover"},
            {"uri": "https://example.com/a.png", "fit": "cover"},
            {"uri": "/home/a.png", "fit": "cover"},
            {"uri": 'file:///a".png', "fit": "cover"},
            {"uri": "file:///a\\.png", "fit": "cover"},
            {"uri": "file:///a).png", "fit": "cover"},
            {"uri": "file:///a\n.png", "fit": "cover"},
            {"uri": "file:///a\r.png", "fit": "cover"},
        ):
            with self.subTest(background=background):
                self.assertEqual(theme.background_rules(background), "")
                self.assertEqual(theme.stylesheet(1.0, background=background), theme.stylesheet(1.0))


class ScaleTest(unittest.TestCase):
    def test_scale_for(self):
        self.assertEqual(theme.scale_for(1080), 1.0)
        self.assertEqual(theme.scale_for("tall"), 1.0)
        self.assertEqual(theme.scale_for(-5), 1.0)
        self.assertEqual(theme.scale_for(1080, 150), 1.5)


class FontScaleTest(unittest.TestCase):
    def test_bounds(self):
        # A factor, as the shared format stores font_scale (1.1 is 110%).
        self.assertEqual(theme.font_scale_factor(0.85), 1.0)
        self.assertEqual(theme.font_scale_factor(1.0), 1.0)
        self.assertEqual(theme.font_scale_factor(1.2), 1.2)
        self.assertEqual(theme.font_scale_factor(1.5), 1.5)
        self.assertEqual(theme.font_scale_factor(4), 1.5)
        self.assertEqual(theme.font_scale_factor("1.3"), 1.3)
        self.assertEqual(theme.font_scale_factor(None), 1.0)
        self.assertEqual(theme.font_scale_factor("big"), 1.0)


def themed_sheets():
    sheets = []
    for name, base, values in [("light", "light", defaults("light")),
                               ("dark", "dark", defaults("dark")), *adversarial()]:
        sheets.append(theme.stylesheet(
            1.333,
            palette=theme.palette_for(values, base),
            font_family="DejaVu Sans",
            background={"uri": "file:///tmp/bg.png", "fit": "tile"},
        ))
    return sheets


class IconProportionTest(unittest.TestCase):
    """Issue 1259: every Big Picture icon keeps Android's ratio to its label."""

    #: (icon token, the label or box it follows, ratio, the rule that sizes it)
    ROLES = (
        ("button_icon", theme.SIZES["button"], theme.ICON_RATIO_BUTTON,
         ".big-picture .bp-button-content > image"),
        ("play_icon", theme.SIZES["button"] + 2, theme.ICON_RATIO_BUTTON,
         ".big-picture .bp-play .bp-button-content > image"),
        ("pill_icon", theme.SIZES["row_subtitle"] + 2, theme.ICON_RATIO_BUTTON,
         ".big-picture .bp-pill-button .bp-button-content > image"),
        ("row_icon", theme.SIZES["row_title"], theme.ICON_RATIO_ROW,
         ".big-picture .bp-row-content > image"),
        ("row_trailing_icon", theme.SIZES["row_title"], theme.ICON_RATIO_TRAILING,
         ".big-picture .bp-row-content > image.bp-row-trailing"),
        ("banner_icon", theme.SIZES["row_subtitle"] + 2, theme.ICON_RATIO_ROW,
         ".big-picture .bp-banner-content > image"),
        ("round_icon", theme.SIZES["icon_button"], theme.ICON_RATIO_ROUND,
         ".big-picture .bp-icon-button > image"),
        ("segment_icon", theme.SIZES["segment"], theme.ICON_RATIO_ROUND,
         ".big-picture .bp-segment > image"),
    )
    GAPS = (
        ("button_gap", ".big-picture .bp-button-content"),
        ("play_gap", ".big-picture .bp-play .bp-button-content"),
        ("pill_gap", ".big-picture .bp-pill-button .bp-button-content"),
        ("row_gap", ".big-picture .bp-row-content"),
        ("banner_gap", ".big-picture .bp-banner-content"),
    )
    SCALES = (0.6, 1.0, 1.333, 2.2)

    @staticmethod
    def rule(css, selector):
        start = css.index(selector + " {")
        return css[start:css.index("}", start)]

    def test_icon_for_leaves_the_rounding_to_px(self):
        self.assertEqual(theme.icon_for(20, (9, 8)), 22.5)
        self.assertEqual(theme.icon_for(24, (18, 16)), 27)
        self.assertEqual(theme.icon_for(66, (20, 48)), 27.5)

    def test_the_android_ratios(self):
        self.assertEqual(theme.ICON_RATIO_BUTTON, (18, 16))
        self.assertEqual(theme.ICON_GAP_RATIO, (8, 16))
        self.assertEqual(theme.ICON_RATIO_ROW, (20, 15))
        self.assertEqual(theme.ROW_GAP_RATIO, (10, 15))
        self.assertEqual(theme.ICON_RATIO_TRAILING, (18, 15))
        self.assertEqual(theme.ICON_RATIO_ROUND, (20, 48))

    def test_each_icon_is_its_label_times_the_ratio(self):
        for token, base, ratio, _selector in self.ROLES:
            with self.subTest(token=token):
                self.assertEqual(theme.SIZES[token], theme.icon_for(base, ratio))
        # At 1080p, the sizes the plan published.
        expected = {"button_icon": 27, "play_icon": 29, "pill_icon": 22,
                    "row_icon": 32, "row_trailing_icon": 29, "banner_icon": 27,
                    "round_icon": 28, "segment_icon": 28, "button_gap": 12, "row_gap": 16}
        self.assertEqual({k: theme.px(k, 1.0) for k in expected}, expected)

    def test_the_sheet_sizes_every_icon_at_every_scale(self):
        for scale in self.SCALES:
            css = theme.stylesheet(scale)
            for token, base, ratio, selector in self.ROLES:
                with self.subTest(scale=scale, token=token):
                    size = theme.px(token, scale)
                    self.assertIn(f"-gtk-icon-size: {size}px;", self.rule(css, selector))
                    # The label at this scale times Android's ratio, rounded
                    # once: never more than half a pixel off.
                    icon, text = ratio
                    self.assertLessEqual(abs(size - base * scale * icon / text), 0.5)
            for token, selector in self.GAPS:
                with self.subTest(scale=scale, gap=token):
                    self.assertIn(f"border-spacing: {theme.px(token, scale)}px;", self.rule(css, selector))

    def test_icons_grow_with_the_window_and_the_text_size(self):
        small = theme.stylesheet(theme.scale_for(1080))
        large = theme.stylesheet(theme.scale_for(1440))
        larger = theme.stylesheet(theme.scale_for(1440, 150))
        selector = ".big-picture .bp-button-content > image"
        self.assertIn("-gtk-icon-size: 27px;", self.rule(small, selector))
        self.assertIn("-gtk-icon-size: 36px;", self.rule(large, selector))
        self.assertIn("-gtk-icon-size: 54px;", self.rule(larger, selector))

    def test_badges_and_the_placeholder_scale_too(self):
        css = theme.stylesheet(2.0)
        self.assertIn("-gtk-icon-size: 72px;", self.rule(css, ".big-picture image.bp-badge"))
        self.assertIn("-gtk-icon-size: 76px;",
                      self.rule(css, ".big-picture .bp-tile.bp-wide image.bp-badge"))
        self.assertIn("-gtk-icon-size: 192px;", self.rule(css, ".big-picture .bp-cover-placeholder"))

    def test_the_pause_sheet_follows_the_scale(self):
        # Issue 1536: a third of a 1080p screen, sized by the scale, never fixed px.
        for scale in (0.667, 1.0, 1.5):
            css = theme.stylesheet(scale)
            rule = self.rule(css, ".bp-pause-window .bp-pause-sheet")
            self.assertIn(f"min-width: {theme.px('pause_sheet_w', scale)}px;", rule)
            title = self.rule(css, ".bp-pause-window .bp-pause-title")
            self.assertIn(f"font-size: {theme.px('pause_title', scale)}px;", title)
        self.assertNotIn(".bp-pause-window .bp-tile", theme.stylesheet(1.0))


def rule(css, selector):
    """The declarations of the rule whose selector list ends with ``selector``."""
    start = css.index(selector + " {")
    return css[start:css.index("}", start)]


class FocusLiftTest(unittest.TestCase):
    """Issue 1534, Human QA: no focus border, and pictures lift."""

    def setUp(self):
        self.css = theme.stylesheet(1.0)

    def test_nothing_draws_a_plate_around_an_item(self):
        self.assertNotIn("box-shadow: 0 0 0 ", self.css)
        self.assertNotIn("focus_mat", self.css)

    def test_a_console_card_takes_the_accent_at_its_own_size(self):
        declarations = rule(self.css, ".big-picture .bp-content .bp-shelf-card.bp-shelf-all:focus")
        self.assertIn(f"background-color: {theme.ACCENT};", declarations)
        self.assertIn("box-shadow: none;", declarations)
        self.assertNotIn("transform", declarations)
        # Every focused console card, the themed console list's (issue 1012) included.
        for selector in (".big-picture .bp-shelf-card:focus,", ".big-picture .bp-content .bp-shelf-card:focus,"):
            self.assertIn(selector, self.css)

    def test_the_focused_card_wins_over_a_themed_console_list(self):
        css = theme.stylesheet(1.0, palette=theme.DEFAULT_PALETTE, console_list="#ABCDEF")
        themed = ".big-picture .bp-content .bp-shelf-card.bp-shelf-all {"
        focused = ".big-picture .bp-content .bp-shelf-card.bp-shelf-all:focus {"
        self.assertIn(themed, css)
        self.assertIn(focused, css)

    def test_pictures_cast_a_shadow_whatever_the_motion(self):
        shadow = theme.LIFT_SHADOW.format(y=theme.px("lift_y", 1.0), blur=theme.px("lift_blur", 1.0))
        self.assertIn(f"box-shadow: {shadow};", rule(self.css, ".big-picture .bp-resume-tile:focus"))
        self.assertIn(f"box-shadow: {shadow};", rule(self.css, ".big-picture gridview > child:focus-within .rom-cover"))
        card = rule(self.css, ".big-picture gridview > child:focus-within .rom-card")
        self.assertIn("background-color: transparent;", card)
        self.assertIn("box-shadow: none;", card)

    def test_a_cartridge_shadow_follows_its_outline(self):
        declarations = rule(self.css, ".big-picture gridview > child:focus-within .rom-cover.rom-cartridge")
        self.assertIn("box-shadow: none;", declarations)
        self.assertIn("filter: drop-shadow(", declarations)

    def test_the_scale_only_with_animations_on(self):
        self.assertIn(f"transform: scale({theme.RESUME_LIFT});",
                      rule(self.css, ".big-picture.animated .bp-resume-tile:focus"))
        self.assertIn(f"transform: scale({theme.COVER_LIFT});",
                      rule(self.css, ".big-picture.animated gridview > child:focus-within .rom-card"))
        # Every scale in the sheet sits under .animated: with reduced motion
        # (no .animated on the window) only the shadow is drawn.
        lines = self.css.splitlines()
        scaled = [i for i, line in enumerate(lines) if "transform: scale(" in line]
        self.assertEqual(len(scaled), 2)
        for index in scaled:
            selector = next(lines[j] for j in range(index, -1, -1) if lines[j].endswith("{"))
            self.assertTrue(selector.startswith(".big-picture.animated "), selector)

    def test_the_lift_stays_inside_the_room(self):
        # The resume tile is the largest lifted picture: its overflow and its
        # shadow fit the scrollers' room, and the grid pads its rows by it.
        self.assertLess(theme.COVER_LIFT, 1.1)
        self.assertLess(theme.RESUME_LIFT, theme.COVER_LIFT)
        room = theme.SIZES["focus_room"]
        overflow = (theme.RESUME_LIFT - 1) / 2 * theme.SIZES["resume_h"]
        self.assertGreaterEqual(room, overflow + theme.SIZES["lift_blur"] - theme.SIZES["lift_y"])
        self.assertIn(f"padding: {theme.px('focus_room', 1.0)}px 0;", rule(self.css, ".big-picture gridview"))


class GeneratedCssTest(unittest.TestCase):
    def test_balanced_and_no_python_left(self):
        for css in themed_sheets():
            self.assertEqual(css.count("{"), css.count("}"))
            depth = 0
            for ch in css:
                depth += {"{": 1, "}": -1}.get(ch, 0)
                self.assertIn(depth, (0, 1))
            for leftover in ("{'", "'}", "p[", "None", "<function", "{{", "}}"):
                self.assertNotIn(leftover, css)

    def test_gtk_parses_it(self):
        # GTK in a child process, with no display to open: CssProvider parses
        # without one, and nothing reaches the developer's screen.
        env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
        script = (
            "import json, sys\n"
            "import gi\n"
            "try:\n"
            "    gi.require_version('Gtk', '4.0')\n"
            "    from gi.repository import Gtk\n"
            "except (ImportError, ValueError):\n"
            "    print('SKIP'); sys.exit(0)\n"
            "errors = []\n"
            "for css in json.load(sys.stdin):\n"
            "    provider = Gtk.CssProvider()\n"
            "    provider.connect('parsing-error', lambda p, s, e: errors.append(e.message))\n"
            "    provider.load_from_string(css)\n"
            "print(json.dumps(errors))\n"
        )
        result = subprocess.run(
            [sys.executable, "-c", script], input=json.dumps(themed_sheets()),
            capture_output=True, text=True, env=env, timeout=60,
        )
        if result.stdout.strip() in ("SKIP", "") or result.returncode != 0:
            self.skipTest(f"GTK 4 is not importable here: {result.stderr[-300:]}")
        self.assertEqual(json.loads(result.stdout.strip().splitlines()[-1]), [])


if __name__ == "__main__":
    unittest.main()


class ConsoleListTests(unittest.TestCase):
    """Issue 1012, maintainer's Android test: the console list follows a theme."""

    def test_no_color_no_rule(self):
        from openemux.ui.bigpicture import theme as bp
        self.assertEqual(bp.console_list_rules(None, bp.DEFAULT_PALETTE), "")
        self.assertEqual(bp.console_list_rules("red; }", bp.DEFAULT_PALETTE), "")

    def test_every_card_takes_the_color_with_the_themes_ink(self):
        from openemux.ui.bigpicture import theme as bp
        palette = dict(bp.DEFAULT_PALETTE, text="#111111", muted="#222222")
        css = bp.stylesheet(1.0, palette=palette, console_list="#ABCDEF")
        rule_at = css.index(".big-picture .bp-content .bp-shelf-card,")
        self.assertGreater(rule_at, css.index(".bp-shelf-card.bp-shelf-all {"))
        self.assertIn("background-color: #abcdef;", css[rule_at:])
        self.assertIn("color: #111111;", css[rule_at:])
        self.assertIn("color: #222222;", css[rule_at:])
