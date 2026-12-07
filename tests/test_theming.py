"""The one place that talks to Adw.StyleManager (issue #245).

`ui/theming.py` had no test file. It is ten lines, and all of them are the
mapping between the stored setting and what libadwaita is told -- get it
wrong and the app either ignores the user's choice or stops following the
desktop. `tests/test_theme.py` covers the vocabulary in `core/theme.py`;
this covers the translation.
"""

import unittest

from openemux.core.theme import (
    DEFAULT_THEME,
    THEME_DARK,
    THEME_LIGHT,
    THEME_SYSTEM,
    THEMES,
)
from tests.gtk_display import needs_display


class _FakeStyleManager:
    def __init__(self, dark=False):
        self.scheme = None
        self._dark = dark

    def set_color_scheme(self, scheme):
        self.scheme = scheme

    def get_dark(self):
        return self._dark

    def get_color_scheme(self):
        return self.scheme

    def connect(self, _signal, _callback):
        return 1


class _StyleManagerStub:
    def __init__(self, manager):
        self._manager = manager

    def get_default(self):
        return self._manager


def _apply(theme, manager):
    from unittest.mock import patch

    from openemux.ui import theming

    # A handler on this fake must not pass for one on the real manager.
    with patch.object(theming.Adw, "StyleManager", _StyleManagerStub(manager)), \
            patch.object(theming, "_dark_handler", None):
        theming.apply_theme(theme)
    return manager.scheme


@needs_display
class ApplyThemeTests(unittest.TestCase):
    """Importing theming imports Adw, which needs a display to come up."""

    def _schemes(self):
        from gi.repository import Adw

        return Adw.ColorScheme

    def test_light_is_forced_not_merely_preferred(self):
        # PREFER_LIGHT still yields to a dark desktop; the setting exists to
        # override it.
        manager = _FakeStyleManager()
        self.assertEqual(_apply(THEME_LIGHT, manager), self._schemes().FORCE_LIGHT)

    def test_dark_is_forced_too(self):
        manager = _FakeStyleManager()
        self.assertEqual(_apply(THEME_DARK, manager), self._schemes().FORCE_DARK)

    def test_system_hands_the_choice_back_to_the_desktop(self):
        manager = _FakeStyleManager()
        self.assertEqual(_apply(THEME_SYSTEM, manager), self._schemes().DEFAULT)

    def test_an_unknown_value_lands_on_the_default_rather_than_raising(self):
        # A hand-edited config.yaml, or one written by an older version.
        manager = _FakeStyleManager()
        self.assertEqual(_apply("chartreuse", manager), self._schemes().DEFAULT)
        self.assertEqual(_apply(None, manager), self._schemes().DEFAULT)

    def test_the_default_theme_maps_to_the_default_scheme(self):
        manager = _FakeStyleManager()
        self.assertEqual(_apply(DEFAULT_THEME, manager), self._schemes().DEFAULT)

    def test_every_supported_theme_maps_to_something(self):
        for theme in THEMES:
            with self.subTest(theme=theme):
                manager = _FakeStyleManager()
                self.assertIsNotNone(_apply(theme, manager))

    def test_case_and_space_are_forgiven_the_same_way_the_config_forgives_them(self):
        manager = _FakeStyleManager()
        self.assertEqual(_apply("  DARK ", manager), self._schemes().FORCE_DARK)


class _AccentStyleManager(_FakeStyleManager):
    def __init__(self, red, green, blue):
        super().__init__()
        self._rgba = type("RGBA", (), {"red": red, "green": green, "blue": blue})()

    def get_accent_color_rgba(self):
        return self._rgba


@needs_display
class SystemAccentTests(unittest.TestCase):
    """The desktop's accent, for the rubber band (issue 1060)."""

    def _accent_with(self, manager):
        from unittest.mock import patch

        from openemux.ui import theming

        with patch.object(theming.Adw, "StyleManager", _StyleManagerStub(manager)):
            return theming.system_accent()

    def test_libadwaita_1_6_gives_the_accent(self):
        self.assertEqual(self._accent_with(_AccentStyleManager(0.21, 0.52, 0.89)), "#3685e3")
        # Out-of-range channels are clamped.
        self.assertEqual(self._accent_with(_AccentStyleManager(1.2, -0.1, 0.0)), "#ff0000")

    def test_libadwaita_1_5_has_none(self):
        self.assertIsNone(self._accent_with(_FakeStyleManager()))


@needs_display
class IsDarkTests(unittest.TestCase):
    """What is on screen now -- not the stored value, which may be `system`."""

    def _is_dark_with(self, manager):
        from unittest.mock import patch

        from openemux.ui import theming

        with patch.object(theming.Adw, "StyleManager", _StyleManagerStub(manager)):
            return theming.is_dark()

    def test_it_reports_what_libadwaita_is_painting(self):
        self.assertTrue(self._is_dark_with(_FakeStyleManager(dark=True)))
        self.assertFalse(self._is_dark_with(_FakeStyleManager(dark=False)))

    def test_the_answer_is_a_bool_the_toggle_can_use_directly(self):
        # toggled_theme() branches on it, so a GObject truthy value would work
        # by accident and compare wrongly.
        self.assertIsInstance(self._is_dark_with(_FakeStyleManager(dark=True)), bool)


class _DesktopStyleManager:
    """A style manager over a desktop that can flip between light and dark."""

    def __init__(self, desktop_dark=False):
        from gi.repository import Adw

        self.Adw = Adw
        self.desktop_dark = desktop_dark
        self.scheme = Adw.ColorScheme.DEFAULT
        self.handlers = []

    def set_color_scheme(self, scheme):
        self.scheme = scheme

    def get_color_scheme(self):
        return self.scheme

    def get_dark(self):
        forced = {self.Adw.ColorScheme.FORCE_DARK: True, self.Adw.ColorScheme.FORCE_LIGHT: False}
        return forced.get(self.scheme, self.desktop_dark)

    def connect(self, signal, callback):
        self.handlers.append((signal, callback))
        return len(self.handlers)

    def flip(self, dark):
        self.desktop_dark = dark
        for signal, callback in list(self.handlers):
            if signal == "notify::dark":
                callback(self, None)


class _SlotTheme:
    def __init__(self, theme_id, base, color):
        self.id, self.base = theme_id, base
        self.values = {"window_bg": color}
        self.folder = None


class _SlotStore:
    def __init__(self, *themes):
        self.themes = {theme.id: theme for theme in themes}

    def get(self, theme_id):
        return self.themes.get(theme_id)


@needs_display
class SystemSlotTests(unittest.TestCase):
    """System mode paints the slot the desktop asks for, and follows it."""

    def setUp(self):
        from unittest.mock import patch

        from openemux.ui import theming

        self.theming = theming
        self.manager = _DesktopStyleManager()
        patcher = patch.object(theming.Adw, "StyleManager", _StyleManagerStub(self.manager))
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ("_dark_handler", "_suspended", "_applied", "_slots", "_system_shown"):
            original = getattr(theming, name)
            self.addCleanup(setattr, theming, name, original)
        theming._dark_handler = None
        theming._suspended = False
        self.addCleanup(theming.apply_theme, THEME_SYSTEM)
        self.store = _SlotStore(
            _SlotTheme("day", THEME_LIGHT, "#fafafa"),
            _SlotTheme("night", THEME_DARK, "#101010"),
        )

    def _system(self, light="day", dark="night"):
        return self.theming.apply_theme(THEME_SYSTEM, store=self.store, slots=(light, dark))

    def _painted(self):
        return self.theming.current_paint().values.get("window_bg")

    def test_the_slot_the_desktop_asks_for_is_painted_on_its_own_scheme(self):
        self.manager.desktop_dark = True
        self.assertEqual(self._system(), THEME_SYSTEM)
        self.assertEqual(self._painted(), "#101010")
        # The scheme stays the desktop's, so it can keep telling us.
        self.assertEqual(self.manager.scheme, self.manager.Adw.ColorScheme.DEFAULT)

    def test_a_desktop_flip_paints_the_other_slot(self):
        self._system()
        self.assertEqual(self._painted(), "#fafafa")
        self.manager.flip(True)
        self.assertEqual(self._painted(), "#101010")
        self.manager.flip(False)
        self.assertEqual(self._painted(), "#fafafa")

    def test_a_flip_that_changes_nothing_repaints_nothing(self):
        self._system()
        before = self.theming._generation
        self.manager.flip(False)
        self.assertEqual(self.theming._generation, before)

    def test_plain_built_in_slots_paint_nothing_over_the_scheme(self):
        self._system(THEME_LIGHT, THEME_DARK)
        self.assertIsNone(self.theming.current_paint().base)
        self.manager.flip(True)
        self.assertIsNone(self.theming.current_paint().base)
        self.assertEqual(self.theming._system_shown, THEME_DARK)

    def test_a_missing_or_wrong_base_theme_shows_the_slots_built_in(self):
        self._system("gone", "day")  # "day" is light: not a dark slot's theme
        self.assertIsNone(self.theming.current_paint().base)
        self.manager.flip(True)
        self.assertIsNone(self.theming.current_paint().base)

    def test_without_slots_system_is_plain_light_and_dark(self):
        self.theming.apply_theme(THEME_SYSTEM, store=self.store)
        self.assertEqual(self.theming._slots[1:], (THEME_LIGHT, THEME_DARK))

    def test_the_desktop_is_watched_once(self):
        self._system()
        self._system()
        self.assertEqual(len(self.manager.handlers), 1)

    def test_a_flip_outside_system_mode_is_ignored(self):
        self._system()
        self.theming.apply_theme("night", store=self.store)
        self.manager.flip(True)
        self.manager.flip(False)
        self.assertEqual(self._painted(), "#101010")

    def test_a_forced_scheme_is_not_taken_for_the_desktop(self):
        # A live preview forces its base; the slot must not chase it.
        self._system()
        self.theming.paint(THEME_DARK, {"window_bg": "#ff0000"})
        self.manager.flip(False)
        self.assertEqual(self._painted(), "#ff0000")
        self.theming.restore()
        self.assertEqual(self._painted(), "#fafafa")
        self.assertEqual(self.manager.scheme, self.manager.Adw.ColorScheme.DEFAULT)

    def test_big_picture_holds_the_slot_until_it_closes(self):
        self._system()
        self.theming.set_suspended(True)
        self.manager.flip(True)
        self.assertEqual(self._painted(), "#fafafa")
        self.theming.set_suspended(False)
        self.assertEqual(self._painted(), "#101010")

    def test_apply_settings_reads_the_slots_from_config(self):
        from types import SimpleNamespace

        config = SimpleNamespace(
            themes=self.store,
            get_ui_settings=lambda: {
                "theme": THEME_SYSTEM, "theme_light": "day", "theme_dark": "night",
            },
        )
        self.manager.desktop_dark = True
        self.assertEqual(self.theming.apply_settings(config), THEME_SYSTEM)
        self.assertEqual(self._painted(), "#101010")


if __name__ == "__main__":
    unittest.main()
