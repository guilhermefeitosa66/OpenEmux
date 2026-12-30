"""The notice OpenEmux.app carries for its RetroArch (issue 1560).

Both macOS disk images ship RetroArch 1.22.2 with OpenEmux patches inside the
app. GPLv3 asks that the binary travel with its licence and with where its
corresponding source is, and that nobody mistakes it for an official libretro
build. ``packaging/macos/retroarch_notice.py`` writes that notice from
``vendors/manifest.json`` and ``packaging/macos/build.sh`` runs it beside
``RetroArch-COPYING``. The build itself needs a Mac; these tests run the
script's functions against scratch files.
"""

import contextlib
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "packaging/macos/retroarch_notice.py"
BUILD_SH = REPO_ROOT / "packaging/macos/build.sh"


def _load():
    spec = importlib.util.spec_from_file_location("macos_retroarch_notice", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


notice = _load()

PATCHED = {
    "version": "1.22.2-openemux.1",
    "license": "GPL-3.0-or-later",
    "source": "https://github.com/guilhermefeitosa66/openemux-retroarch/tree/v1.22.2-openemux.1",
    "build_recipe": "https://github.com/guilhermefeitosa66/openemux-retroarch/blob/"
                    "0123456789abcdef0123456789abcdef01234567/.github/workflows/openemux-macos.yml",
    "build_deps": "https://github.com/libretro/retroarch-apple-deps/tree/"
                  "ed3cd541f006be74171f9e7989275d8f82d18096",
}
STOCK = {
    "version": "1.22.2",
    "license": "GPL-3.0-or-later",
    "source": "https://github.com/libretro/RetroArch",
}


class NoticeTextTests(unittest.TestCase):
    def test_our_build_says_what_it_is_and_where_its_source_is(self):
        text = notice.retroarch_notice(PATCHED)
        self.assertTrue(text.startswith(
            "RetroArch 1.22.2 with OpenEmux patches (1.22.2-openemux.1)\n"
        ))
        self.assertIn("not an official libretro build", text)
        self.assertIn("signs it ad hoc", text)
        self.assertIn("GPL-3.0-or-later", text)
        self.assertIn("RetroArch-COPYING", text)
        self.assertIn("vendors/RetroArch-macOS/RetroArch.app", text)
        # URLs are never broken across lines: they have to stay clickable.
        self.assertIn(f"Corresponding source:\n{PATCHED['source']}\n", text)
        self.assertIn(f"Build recipe:\n{PATCHED['build_recipe']}\n", text)
        self.assertTrue(text.endswith(f"Prebuilt dependencies:\n{PATCHED['build_deps']}\n"))

    def test_a_stock_build_is_called_unmodified(self):
        text = notice.retroarch_notice(STOCK)
        self.assertTrue(text.startswith("RetroArch 1.22.2\n"))
        self.assertIn("unmodified", text)
        self.assertNotIn("OpenEmux patches", text)
        self.assertNotIn("Build recipe", text)
        self.assertNotIn("Prebuilt dependencies", text)
        self.assertTrue(text.endswith(
            "Corresponding source:\nhttps://github.com/libretro/RetroArch\n"
        ))

    def test_prose_lines_fit_a_plain_text_window(self):
        for entry in (PATCHED, STOCK):
            for line in notice.retroarch_notice(entry).splitlines():
                if not line.startswith("https://"):
                    self.assertLessEqual(len(line), notice.WIDTH, line)

    def test_the_title_is_underlined_to_its_length(self):
        first, second = notice.retroarch_notice(PATCHED).splitlines()[:2]
        self.assertEqual(second, "=" * len(first))

    def test_the_real_manifest_entry_is_ours(self):
        # The entry both .dmg files are built from is the one issue 1560 pins.
        entry = notice.retroarch_entry()
        self.assertIn(notice.OPENEMUX_BUILD_MARKER, entry["version"])
        self.assertTrue(entry["build_recipe"].endswith("/openemux-macos.yml"))
        self.assertIn("/libretro/retroarch-apple-deps/tree/", entry["build_deps"])
        self.assertIn("OpenEmux patches", notice.retroarch_notice(entry))

    def test_the_manifest_path_can_be_given(self):
        with tempfile.TemporaryDirectory() as tmp:
            manifest = Path(tmp) / "manifest.json"
            manifest.write_text(
                json.dumps({"artifacts": {"macos-universal": STOCK}}), encoding="utf-8"
            )
            self.assertEqual(notice.retroarch_entry(manifest), STOCK)


class CommandLineTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def _main(self, args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = notice.main(args)
        return code, out.getvalue(), err.getvalue()

    def test_it_writes_the_notice_of_the_real_manifest(self):
        output = self.tmp / notice.NOTICE
        code, out, _err = self._main([str(output)])
        self.assertEqual(code, 0)
        self.assertIn(str(output), out)
        self.assertEqual(
            output.read_text(encoding="utf-8"),
            notice.retroarch_notice(notice.retroarch_entry()),
        )

    def test_it_reads_the_manifest_it_is_given(self):
        manifest = self.tmp / "manifest.json"
        manifest.write_text(
            json.dumps({"artifacts": {"macos-universal": STOCK}}), encoding="utf-8"
        )
        output = self.tmp / "notice.txt"
        code, _out, _err = self._main([str(output), str(manifest)])
        self.assertEqual(code, 0)
        self.assertEqual(output.read_text(encoding="utf-8"), notice.retroarch_notice(STOCK))

    def test_a_wrong_number_of_arguments_prints_the_usage(self):
        for args in ([], ["a", "b", "c"]):
            with self.subTest(args=args):
                code, _out, err = self._main(args)
                self.assertEqual(code, 2)
                self.assertIn("usage:", err)


class BuildScriptTests(unittest.TestCase):
    def test_the_build_writes_the_notice_beside_the_licence_and_gates_on_it(self):
        build = BUILD_SH.read_text(encoding="utf-8")
        self.assertIn("packaging/macos/retroarch_notice.py", build)
        target = '"$RESOURCES/vendors/RetroArch-README-OpenEmux.txt"'
        self.assertIn(target, build)
        self.assertIn(f"test -f {target}", build)
        self.assertEqual(notice.NOTICE, "RetroArch-README-OpenEmux.txt")
        # Written after the licence it points at, inside the vendored branch.
        self.assertLess(
            build.index('cp vendors/RetroArch-COPYING "$RESOURCES/vendors/"'),
            build.index("packaging/macos/retroarch_notice.py"),
        )

    def test_the_app_is_sealed_without_deep(self):
        # --deep would re-sign RetroArch.app again: it already carries the
        # ad-hoc signature the fork's workflow gave it.
        build = BUILD_SH.read_text(encoding="utf-8")
        self.assertIn('codesign --force --sign - "$APP"', build)
        self.assertNotIn("codesign --force --deep", build)


if __name__ == "__main__":
    unittest.main()
