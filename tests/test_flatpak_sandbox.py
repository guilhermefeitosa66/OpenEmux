"""No sandbox permission is added to the Flatpak without somebody noticing (#257).

`--talk-name=org.freedesktop.Flatpak` allows ``flatpak-spawn --host`` with
arbitrary commands -- unrestricted code execution outside the sandbox -- and
combined with ``--filesystem=home`` the sandbox provides essentially no
confinement. Both are architecturally required by the current launch design:
OpenEmux drives an emulator that lives in its own Flatpak, on the host.

The defect was never that they are there. It was that they were unremarked
lines in a manifest, on an app heading for Flathub, whose linter asks for a
justification in the submission. This file is the thing that keeps them
remarked: the permission set is written down here, so adding one fails until
the manifest explains it and this list is updated deliberately.
"""

import unittest
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
APP_ID = "io.github.guilhermefeitosa66.OpenEmux"
MANIFEST = REPO_ROOT / f"packaging/flatpak/{APP_ID}.yaml"

#: Exactly what the sandbox is allowed to ask for. Changing this list is the
#: point: a new permission is a deliberate edit here plus a rationale in the
#: manifest, not a line that slips through review.
EXPECTED_FINISH_ARGS = [
    "--socket=wayland",
    "--socket=fallback-x11",
    "--share=ipc",
    "--device=all",
    "--share=network",
    "--filesystem=home",
    "--filesystem=~/.var/app/org.libretro.RetroArch:ro",
    "--filesystem=~/.var/app/org.libretro.RetroArch/config/retroarch/system:create",
    "--filesystem=~/.var/app/com.valvesoftware.Steam/.local/share/Steam",
    "--talk-name=org.freedesktop.Flatpak",
]

#: The two Flathub calls out, and what the manifest has to say about each.
WIDEST_PERMISSIONS = {
    "--talk-name=org.freedesktop.Flatpak": (
        "flatpak-spawn",
        "retroarch_launcher.py",
    ),
    "--filesystem=home": (
        "Gtk.FileDialog",
        "issue #235",
        "DEFAULT_CONFIG_DIR",
        "--appendconfig",
    ),
}


def _manifest():
    return yaml.safe_load(MANIFEST.read_text(encoding="utf-8"))


class ThePermissionSetIsWrittenDownTests(unittest.TestCase):
    def test_the_sandbox_asks_for_exactly_these(self):
        self.assertEqual(_manifest()["finish-args"], EXPECTED_FINISH_ARGS)

    def test_nothing_wider_has_crept_in(self):
        # The ones that would make the rest of this file pointless.
        for permission in ("--filesystem=host", "--socket=session-bus",
                           "--socket=system-bus", "--share=all",
                           "--talk-name=org.freedesktop.systemd1"):
            with self.subTest(permission=permission):
                self.assertNotIn(permission, _manifest()["finish-args"])


class TheControllersAreVisibleInsideTests(unittest.TestCase):
    """The evdev reader needs /dev/input; without it no pad is seen (issue 1001)."""

    def setUp(self):
        self.text = MANIFEST.read_text(encoding="utf-8")

    def test_the_sandbox_is_given_the_input_devices(self):
        finish_args = _manifest()["finish-args"]
        self.assertTrue(
            "--device=all" in finish_args or "--device=input" in finish_args,
            "the Flatpak lost access to /dev/input: no controller would be "
            "seen in the library, Big Picture or Preferences (issue 1001)",
        )

    def test_dri_is_not_listed_beside_all(self):
        # `all` already carries the GPU; Flathub's linter calls the pair
        # redundant.
        finish_args = _manifest()["finish-args"]
        if "--device=all" in finish_args:
            self.assertNotIn("--device=dri", finish_args)

    def test_the_manifest_says_why_and_why_not_the_narrower_one(self):
        for term in ("/dev/input", "gamepad_reader.py", "--device=input",
                     "1.15.6", "1.14.6", "issue 1001"):
            with self.subTest(term=term):
                self.assertIn(term, self.text)

    def test_the_packaging_readme_notes_the_flatpak_version(self):
        readme = (REPO_ROOT / "packaging/README.md").read_text(encoding="utf-8")
        for term in ("--device=all", "--device=input", "1.15.6"):
            with self.subTest(term=term):
                self.assertIn(term, readme)


class EveryWidePermissionCarriesItsRationaleTests(unittest.TestCase):
    """Flathub asks for the justification; it lives beside the line."""

    def setUp(self):
        self.text = MANIFEST.read_text(encoding="utf-8")

    def test_the_manifest_explains_the_two_widest(self):
        for permission, expected_terms in WIDEST_PERMISSIONS.items():
            for term in expected_terms:
                with self.subTest(permission=permission, term=term):
                    self.assertIn(
                        term,
                        self.text,
                        f"the rationale for {permission} no longer mentions {term}",
                    )

    def test_it_says_plainly_what_the_combination_means(self):
        self.assertIn("no confinement", self.text)

    def test_the_packaging_readme_says_the_same(self):
        readme = (REPO_ROOT / "packaging/README.md").read_text(encoding="utf-8")
        self.assertIn("--talk-name=org.freedesktop.Flatpak", readme)
        self.assertIn("--filesystem=home", readme)


class TheStatedPrerequisiteForNarrowingIsStillTrueTests(unittest.TestCase):
    """The rationale claims things about the code; they have to hold."""

    def test_the_permission_is_used_where_the_manifest_says_it_is(self):
        launcher = (
            REPO_ROOT / "src/openemux/core/retroarch_launcher.py"
        ).read_text(encoding="utf-8")
        self.assertIn("flatpak-spawn", launcher)
        self.assertIn("org.libretro.RetroArch", launcher)

    def test_no_file_chooser_bypasses_the_portal_any_more(self):
        # Three Gtk.FileChooserDialog uses -- the in-process widget, which does
        # not go through the portal -- used to be counted here, as the tripwire
        # for revisiting --filesystem=home once they were gone. Issue #235
        # ported them; what the tripwire guards now is that none comes back,
        # since a single in-process chooser would reinstate the whole argument
        # for the grant.
        sources = sorted((REPO_ROOT / "src/openemux/ui").glob("*.py"))
        offenders = [
            source.relative_to(REPO_ROOT).as_posix()
            for source in sources
            if "Gtk.FileChooserDialog(" in source.read_text(encoding="utf-8")
        ]
        self.assertEqual(
            offenders,
            [],
            "a non-portal file chooser came back; use Gtk.FileDialog so the "
            "picker sees what the portal grants, not what the sandbox does "
            "(issues #235, #257)",
        )

    def test_the_app_still_keeps_its_data_under_the_real_home(self):
        # Asked of the function rather than of the source: one place answers
        # "where does the app keep its data" now (issue #239), and it is that
        # answer -- not how config.py spells it -- that makes
        # --filesystem=home load-bearing. When it stops being $HOME, this
        # fails, which is the moment to revisit the grant.
        from pathlib import Path as _Path

        from openemux.core.paths import default_config_dir

        directory = default_config_dir()
        self.assertEqual(directory.parent, _Path.home())
        self.assertEqual(directory.name, ".openemux")
        config = (REPO_ROOT / "src/openemux/core/config.py").read_text(encoding="utf-8")
        self.assertIn("DEFAULT_CONFIG_DIR", config, "the manifest names this symbol")


if __name__ == "__main__":
    unittest.main()
