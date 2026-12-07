"""The ROM types OpenEmux registers with the desktop (core/file_types.py).

The decision lives in one module; the desktop entry, the app's MIME
definitions and the metainfo carry it. These tests keep the four in step, and
make a new single-console extension fail until somebody decides about it.
"""

import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

from openemux.core import file_types
from openemux.core.archives import ARCHIVE_EXTENSIONS
from openemux.core.rom_importer import EXTENSION_TO_SYSTEMS

REPO_ROOT = Path(__file__).resolve().parents[1]
COMMON = REPO_ROOT / "packaging/common"
APP_ID = "io.github.guilhermefeitosa66.OpenEmux"
MIME_NS = {"m": "http://www.freedesktop.org/standards/shared-mime-info"}
FREEDESKTOP_XML = Path("/usr/share/mime/packages/freedesktop.org.xml")


def _desktop_entries():
    text = (COMMON / "openemux.desktop").read_text(encoding="utf-8")
    return dict(line.split("=", 1) for line in text.splitlines() if "=" in line)


class TheDecisionTests(unittest.TestCase):
    def test_every_single_console_extension_has_a_decision(self):
        single = {ext for ext, systems in EXTENSION_TO_SYSTEMS.items() if len(systems) == 1}
        decided = set(file_types.REGISTERED) | set(file_types.EXCLUDED)
        self.assertEqual(single - decided, set(), "register or exclude, with the reason")

    def test_only_single_console_extensions_are_registered(self):
        for ext in file_types.REGISTERED:
            with self.subTest(ext=ext):
                self.assertEqual(len(EXTENSION_TO_SYSTEMS.get(ext, [])), 1)

    def test_shared_extensions_and_archives_are_never_registered(self):
        for ext in (".bin", ".iso", ".cue", ".chd", ".rom", ".md", ".pbp", ".7z",
                    *ARCHIVE_EXTENSIONS):
            with self.subTest(ext=ext):
                self.assertNotIn(ext, file_types.REGISTERED)

    def test_registered_and_excluded_do_not_overlap(self):
        self.assertEqual(set(file_types.REGISTERED) & set(file_types.EXCLUDED), set())

    def test_the_own_globs_are_registered_extensions(self):
        self.assertLessEqual(set(file_types.OWN_GLOBS), set(file_types.REGISTERED))

    def test_the_legacy_names_are_listed_beside_the_new_ones(self):
        types = file_types.mime_types()
        for canonical, legacy in file_types.LEGACY_ALIASES.items():
            with self.subTest(type=canonical):
                self.assertIn(canonical, types)
                self.assertIn(legacy, types)

    def test_a_legacy_name_is_left_out_when_its_type_is_not_registered(self):
        with mock.patch.object(file_types, "REGISTERED", {".nes": "application/x-nes-rom"}):
            self.assertEqual(file_types.mime_types(), ["application/x-nes-rom"])
            self.assertEqual(file_types.desktop_mime_line(), "application/x-nes-rom;")


class ThePackagedFilesTests(unittest.TestCase):
    def test_the_desktop_entry_lists_exactly_the_registered_types(self):
        self.assertEqual(_desktop_entries()["MimeType"], file_types.desktop_mime_line())

    def test_the_desktop_entry_passes_the_files_on(self):
        self.assertEqual(_desktop_entries()["Exec"], "openemux %U")

    def test_the_mime_definitions_add_exactly_the_own_globs(self):
        root = ET.parse(COMMON / f"{APP_ID}.xml").getroot()
        globs = {}
        defined = set()
        for mime in root.findall("m:mime-type", MIME_NS):
            for glob in mime.findall("m:glob", MIME_NS):
                globs[glob.get("pattern").lstrip("*")] = mime.get("type")
            if mime.find("m:comment", MIME_NS) is not None:
                defined.add(mime.get("type"))
        self.assertEqual(set(globs), set(file_types.OWN_GLOBS))
        for ext, mime in globs.items():
            with self.subTest(ext=ext):
                self.assertEqual(file_types.REGISTERED[ext], mime)
        self.assertEqual(defined, set(file_types.OWN_TYPES))

    def test_the_metainfo_provides_the_registered_types(self):
        root = ET.parse(COMMON / f"{APP_ID}.metainfo.xml").getroot()
        provided = {node.text for node in root.findall("provides/mediatype")}
        self.assertEqual(provided, set(file_types.REGISTERED.values()))

    def test_every_format_installs_the_mime_definitions(self):
        for path in ("packaging/common/stage_tree.sh",
                     "packaging/appimage/AppImageBuilder.yml",
                     "packaging/flatpak/io.github.guilhermefeitosa66.OpenEmux.yaml",
                     "packaging/aur/openemux-appimage/PKGBUILD"):
            with self.subTest(path=path):
                text = (REPO_ROOT / path).read_text(encoding="utf-8")
                self.assertIn(f"share/mime/packages/{APP_ID}.xml", text.replace("$APP_ID", APP_ID).replace("$_appid", APP_ID))


@unittest.skipUnless(FREEDESKTOP_XML.exists(), "no shared-mime-info database here")
class TheSystemDatabaseAgreesTests(unittest.TestCase):
    """The types file_types.py names are the ones shared-mime-info gives."""

    def test_each_extension_not_ours_is_typed_as_registered(self):
        root = ET.parse(FREEDESKTOP_XML).getroot()
        typed = {}
        for mime in root.findall("m:mime-type", MIME_NS):
            names = {mime.get("type")} | {a.get("type") for a in mime.findall("m:alias", MIME_NS)}
            for glob in mime.findall("m:glob", MIME_NS):
                typed.setdefault(glob.get("pattern").lstrip("*").lower(), set()).update(names)
        for ext, mime in file_types.REGISTERED.items():
            if ext in file_types.OWN_GLOBS:
                continue
            with self.subTest(ext=ext):
                names = typed.get(ext, set())
                legacy = file_types.LEGACY_ALIASES.get(mime)
                self.assertTrue(mime in names or legacy in names, f"{ext}: {sorted(names)}")


if __name__ == "__main__":
    unittest.main()
