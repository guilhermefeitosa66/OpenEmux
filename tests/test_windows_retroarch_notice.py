"""The notices the Windows bundle carries for its RetroArch (issue 1559).

The Windows installer and portable zip ship RetroArch 1.22.2 with OpenEmux
patches. GPLv3 asks that the binary travel with its licence and with where its
corresponding source is, and that nobody mistakes it for an official libretro
build. ``packaging/windows/stage.py`` writes both notices from
``vendors/manifest.json``: README-OpenEmux.txt beside RetroArch's COPYING, and
LICENSES.txt, the installer's licence page. These tests run those functions
against a scratch bundle.
"""

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
STAGE_PATH = REPO_ROOT / "packaging/windows/stage.py"
NSI = REPO_ROOT / "packaging/windows/openemux.nsi"
BUILD_SH = REPO_ROOT / "packaging/windows/build.sh"


def _load_stage():
    spec = importlib.util.spec_from_file_location("windows_stage_notice", STAGE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


stage = _load_stage()

PATCHED = {
    "version": "1.22.2-openemux.1",
    "license": "GPL-3.0-or-later",
    "source": "https://github.com/guilhermefeitosa66/openemux-retroarch/tree/v1.22.2-openemux.1",
    "build_recipe": "https://github.com/guilhermefeitosa66/openemux-retroarch/blob/"
                    "d6d23c0ca319fd6c95fb82fffc9e1c2a9cd108d1/.github/workflows/openemux-windows.yml",
}
STOCK = {
    "version": "1.22.2",
    "license": "GPL-3.0-or-later",
    "source": "https://github.com/libretro/RetroArch",
}


class NoticeTextTests(unittest.TestCase):
    def test_our_build_says_what_it_is_and_where_its_source_is(self):
        text = stage.retroarch_notice(PATCHED)
        self.assertTrue(text.startswith(
            "RetroArch 1.22.2 with OpenEmux patches (1.22.2-openemux.1)\n"
        ))
        self.assertIn("not an official libretro build", text)
        self.assertIn("GPL-3.0-or-later", text)
        self.assertIn("COPYING", text)
        # URLs are never broken across lines: they have to stay clickable.
        self.assertIn(f"Corresponding source:\n{PATCHED['source']}\n", text)
        self.assertIn(f"Build recipe:\n{PATCHED['build_recipe']}\n", text)

    def test_a_stock_build_is_called_unmodified(self):
        text = stage.retroarch_notice(STOCK)
        self.assertTrue(text.startswith("RetroArch 1.22.2\n"))
        self.assertIn("unmodified", text)
        self.assertNotIn("OpenEmux patches", text)
        self.assertNotIn("Build recipe", text)
        self.assertTrue(text.endswith(
            "Corresponding source:\nhttps://github.com/libretro/RetroArch\n"
        ))

    def test_prose_lines_fit_a_plain_text_window(self):
        for line in stage.retroarch_notice(PATCHED).splitlines():
            if not line.startswith("https://"):
                self.assertLessEqual(len(line), 76, line)

    def test_the_title_is_underlined_to_its_length(self):
        first, second = stage.retroarch_notice(PATCHED).splitlines()[:2]
        self.assertEqual(second, "=" * len(first))

    def test_the_real_manifest_entry_is_ours(self):
        # The entry the bundle is staged from is the one issue 1559 pins.
        entry = stage.retroarch_entry()
        self.assertIn(stage.OPENEMUX_BUILD_MARKER, entry["version"])
        self.assertIn("OpenEmux patches", stage.retroarch_notice(entry))

    def test_the_manifest_path_can_be_given(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / "manifest.json"
            manifest.write_text(json.dumps({"artifacts": {"win64": STOCK}}), encoding="utf-8")
            self.assertEqual(stage.retroarch_entry(manifest), STOCK)


class WrittenNoticeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.bundle = Path(self._tmp.name) / "OpenEmux"
        (self.bundle / "vendors" / "RetroArch-Win64").mkdir(parents=True)

    def test_the_notice_sits_beside_retroarchs_copying(self):
        stage.write_retroarch_notices(self.bundle, PATCHED)
        notice = self.bundle / "vendors" / "RetroArch-Win64" / stage.RETROARCH_NOTICE
        self.assertEqual(notice.name, "README-OpenEmux.txt")
        self.assertEqual(notice.read_text(encoding="utf-8"), stage.retroarch_notice(PATCHED))

    def test_the_licence_page_shows_both_licences(self):
        stage.write_retroarch_notices(self.bundle, PATCHED)
        text = (self.bundle / stage.LICENSES).read_text(encoding="utf-8")
        mit = (REPO_ROOT / "LICENSE").read_text(encoding="utf-8").strip()
        self.assertTrue(text.startswith("OpenEmux\n========\n\n"))
        self.assertIn(mit, text)
        # OpenEmux's licence first, then the bundled RetroArch's notice.
        self.assertLess(text.index(mit), text.index("Bundled RetroArch"))
        self.assertTrue(text.endswith(stage.retroarch_notice(PATCHED)))

    def test_copy_documents_writes_them_from_the_manifest(self):
        stage.copy_documents(self.bundle)
        for name in ("LICENSE", "THIRD_PARTY_NOTICES.md", "README.md", stage.LICENSES):
            with self.subTest(name=name):
                self.assertTrue((self.bundle / name).is_file())
        notice = self.bundle / "vendors" / "RetroArch-Win64" / stage.RETROARCH_NOTICE
        self.assertEqual(
            notice.read_text(encoding="utf-8"),
            stage.retroarch_notice(stage.retroarch_entry()),
        )


class InstallerTests(unittest.TestCase):
    def test_the_installer_licence_page_is_licenses_txt(self):
        nsi = NSI.read_text(encoding="utf-8")
        self.assertIn('!insertmacro MUI_PAGE_LICENSE "${BUNDLE_DIR}\\LICENSES.txt"', nsi)
        self.assertNotIn('MUI_PAGE_LICENSE "${BUNDLE_DIR}\\LICENSE"\n', nsi)

    def test_the_build_gates_on_both_notices(self):
        # The portable zip and the installer read the same bundle, so one gate
        # covers both artifacts.
        build = BUILD_SH.read_text(encoding="utf-8")
        self.assertIn('test -f "$BUNDLE/vendors/RetroArch-Win64/README-OpenEmux.txt"', build)
        self.assertIn('test -f "$BUNDLE/LICENSES.txt"', build)


if __name__ == "__main__":
    unittest.main()
