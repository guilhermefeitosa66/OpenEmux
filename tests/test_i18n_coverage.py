"""Every user-facing string goes through the catalogue, and nothing else does.

Two directions, both of which had drifted (issue #232).

*Out:* four strings reached the user in English whatever the locale -- a
tooltip rewritten on click, a file-filter name, a core error sentence, and two
pt_BR values left byte-identical to English.

*In:* 34 keys survived the Preferences refactor with nothing left to show
them, and were carried -- and translated -- in all seven locales anyway: 238
entries of pure maintenance. Nothing was watching, which is why they lasted.
"""

import ast
import os
import unittest

from openemux.core import runtime_manager as runtime_manager_module
from openemux.i18n import LOCALE_TRANSLATIONS, SUPPORTED_LOCALES, tr

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE_ROOTS = ("src/openemux", "tools", "scripts", "tests")

#: Keys built at runtime, as the constant head of the f-string that builds
#: them. Every one is a closed enum walked in full by the code that renders it
#: -- the console list, the action list, the theme names -- so a key under one
#: of these prefixes is reachable even though no literal spells it out.
DYNAMIC_PREFIXES = (
    # Weekday and month names, by number (issue 1458).
    "date.weekday.",
    "date.month.",
    # Each game info source's subtitle in Settings (issue 1217), built from
    # its id.
    "prefs.game_info.",
    # Each game info source's name and "from ..." in a field's tooltip
    # (issue 1217), built from its id.
    "metadata.source.",
    "metadata.from.",
    # Which list verified a dump (issue 1211), built from the dump's source.
    "identity.source.",
    # Why an old setup's game was not imported (issue 1173), built from the
    # matching's reason.
    "setup_import.reason.",
    # The rows of the library backup, what a restore counts and why one is
    # refused (issue 1461), built from the row's name and the reason.
    "settings.system.library_backup.",
    "library_backup.count.",
    "library_backup.reason.",
    # Replace or Merge (issue 1479), built from the mode's name.
    "library_backup.mode.",
    # Smart playlists (issue 1170): the editor walks every field, operator,
    # unit, limit order, match and template of core.smart_collections.
    "smart.field.",
    "smart.op.",
    "smart.unit.",
    "smart.limit.last_played",
    "smart.limit.play_count",
    "smart.limit.rating",
    "smart.limit.added",
    "smart.limit.random",
    "smart.match.",
    "smart.template.",
    # Console folders (issue 1147): why a name is refused, why an empty
    # folder is kept, and the confirm button of a rename or a merge.
    "folders.invalid.",
    "folders.keep.",
    "folders.confirm.rename",
    "folders.confirm.merge",
    # The theme editor builds these from the key table (issue 1011).
    "theme_editor.density.",
    "theme_editor.fit.",
    "theme_editor.group.",
    "theme_editor.key.",
    "theme_editor.section.",
    "theme_editor.subtitle.",
    # The AI agents' toast per area and the package names (issue 1031).
    "agents.toast.",
    # Playing together: the check's outcome names its message (issue 1075).
    "netplay.error.",
    "netplay.host.joiner.",
    # The relay's region, by the name in the invite (issue 1283).
    "netplay.relay.region.",
    "settings.agents.package.",
    "cartridge_color.palette.",
    "artwork.provider.",
    # The Artwork tab and its two dialogs, per slot (issue 1097).
    "artwork.adjust.title.",
    "artwork.match.",
    "details.artwork.cover.replaces_",
    "details.artwork.drop_",
    "details.artwork.label.replaces_",
    "context.cover.",
    "context.label.",
    "import_mode.",
    "input.action.",
    "input.analog_dpad.mode.",
    "input.device.",
    "input.tuning.",
    "input.turbo.mode.",
    # The Metadata dialog and the Table's columns, from the field list
    # (issue 1023).
    "metadata.field.",
    "prefs.provider.",
    "sort_order.",
    "theme.",
    "view_mode.",
    "welcome.",
)

#: Keys retired in issues #232, #469 and #614. Listed by name rather than merely deleted:
#: the unreachable-key test below would pass with them present *and* absent if
#: the scan were ever weakened, and a name here is a claim that stays checked.
RETIRED = frozenset(
    """
    about.website bios.none console.gba.full console.nes.full console.snes.full
    context.rescan.all dialog.scan.all dialog.scan.console dialog.sync.all
    dialog.sync.console dialog.sync.current empty.indexed favorites.empty
    input.capture.keyboard_only settings.back.subtitle settings.back.title
    settings.bios.subtitle settings.input.subtitle settings.input.title
    settings.roms.subtitle settings.roms.title settings.shaders.subtitle
    settings.shaders.title settings.system.subtitle settings.system.title
    settings.title settings.ui.render_cartridge.subtitle
    settings.ui.render_cartridge.title settings.ui.subtitle settings.ui.title
    sidebar.library sidebar.settings status.idle status.running
    """.split()
) | frozenset(
    # The game window and its preference, gone with the window (issue #469).
    """
    prefs.group.game_window prefs.game_window.title prefs.game_window.subtitle
    prefs.game_window.subtitle.xwayland prefs.game_window.unavailable
    prefs.game_window.unavailable_windows toast.game_window.restart
    toast.game_window.standalone toast.game_window.unavailable game_window.pause
    game_window.resume game_window.reset game_window.save_state
    game_window.load_state game_window.menu game_window.volume
    game_window.volume.settling game_window.mute game_window.controller_settings
    game_window.starting
    """.split()
) | frozenset(
    # A file count with no title, replaced by the list of games not received (issue 614).
    "share.result.skipped.one share.result.skipped.many".split()
)


def _string_literals():
    """Every string constant in the source, minus the catalogues themselves."""
    found = set()
    for root in SOURCE_ROOTS:
        for dirpath, dirs, files in os.walk(os.path.join(REPO_ROOT, root)):
            dirs[:] = [d for d in dirs if d not in {"__pycache__", "locales"}]
            for name in files:
                if not name.endswith(".py"):
                    continue
                path = os.path.join(dirpath, name)
                with open(path, encoding="utf-8") as handle:
                    try:
                        tree = ast.parse(handle.read())
                    except SyntaxError:
                        continue
                for node in ast.walk(tree):
                    if isinstance(node, ast.Constant) and isinstance(node.value, str):
                        found.add(node.value)
    return found


class NoKeyIsCarriedWithNothingToShowItTests(unittest.TestCase):
    """A key no code can reach is 7 translations nobody will ever read."""

    def test_every_english_key_is_reachable_from_the_source(self):
        literals = _string_literals()
        unreachable = sorted(
            key
            for key in LOCALE_TRANSLATIONS["en"]
            if key not in literals
            and not key.startswith(DYNAMIC_PREFIXES)
        )
        self.assertEqual(
            unreachable,
            [],
            "unreachable keys -- delete them, or add the prefix that builds "
            f"them to DYNAMIC_PREFIXES: {unreachable}",
        )

    def test_the_retired_keys_are_gone_from_every_locale(self):
        for locale in SUPPORTED_LOCALES:
            leftover = sorted(RETIRED & set(LOCALE_TRANSLATIONS[locale]))
            with self.subTest(locale=locale):
                self.assertEqual(leftover, [], f"{locale} still carries {leftover}")

    def test_a_dynamic_prefix_still_names_something(self):
        # A prefix left behind after its family is deleted silently exempts
        # whatever key happens to start with it.
        for prefix in DYNAMIC_PREFIXES:
            with self.subTest(prefix=prefix):
                self.assertTrue(
                    any(k.startswith(prefix) for k in LOCALE_TRANSLATIONS["en"]),
                    f"{prefix} covers no key any more",
                )


class TheFourStringsThatBypassedTheCatalogueTests(unittest.TestCase):
    def test_the_image_filter_name_is_translated(self):
        for locale in SUPPORTED_LOCALES:
            with self.subTest(locale=locale):
                self.assertIn("dialog.filter.images", LOCALE_TRANSLATIONS[locale])

    def test_the_two_pt_br_dialog_titles_are_no_longer_english(self):
        for key in ("dialog.sync.title", "dialog.scan.title"):
            with self.subTest(key=key):
                self.assertNotEqual(tr("pt_BR", key), tr("en", key))


class CoreReturnsAKeyNotASentenceTests(unittest.TestCase):
    """``RuntimeManager`` has no locale, so it names the failure instead."""

    class _AlwaysRunning(runtime_manager_module.RuntimeManager):
        def __init__(self):  # noqa: D107 - deliberately skips the real setup
            pass

        def is_running(self):
            return True

    def test_launching_over_a_running_game_returns_the_key(self):
        ok, message = self._AlwaysRunning().launch("/roms/x.sfc", "SFC")

        self.assertFalse(ok)
        self.assertEqual(message, "toast.launch.already_running")

    def test_the_key_resolves_in_every_locale(self):
        for locale in SUPPORTED_LOCALES:
            with self.subTest(locale=locale):
                text = tr(locale, "toast.launch.already_running")
                self.assertNotEqual(text, "toast.launch.already_running")

    def test_free_text_from_the_launcher_survives_translation(self):
        # The UI runs every failure through tr(), which must be the identity
        # for a sentence that is not a key -- otherwise the launcher's own
        # messages ("Could not start the game: ...") would come out as
        # themselves-as-a-key and read like a bug report.
        sentence = "Could not start the game: no such file"
        self.assertEqual(tr("pt_BR", sentence), sentence)


if __name__ == "__main__":
    unittest.main()
