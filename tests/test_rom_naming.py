"""A file name from the metadata, and a version from the file name (issue 1086)."""

import unittest

from openemux.core import rom_naming
from openemux.core.rom_naming import (
    MAX_NAME_BYTES,
    base_title,
    hack_version_from_file_name,
    has_hack_tag,
    is_hack_version,
    kept_tags,
    name_from_metadata,
    version_from_file_name,
)


class VersionFromFileNameTests(unittest.TestCase):
    def test_no_intro_tags(self):
        self.assertEqual(version_from_file_name("Contra (USA) (Rev 1)"), "Rev 1")
        self.assertEqual(version_from_file_name("Zelda (v1.1) [!]"), "1.1")
        self.assertEqual(version_from_file_name("Game (Version 1.2)"), "Version 1.2")

    def test_a_hack_named_with_a_bare_version(self):
        self.assertEqual(version_from_file_name("Pokemon - Monomyth v1.2"), "1.2")
        self.assertEqual(version_from_file_name("monomyth_v1_2"), "1.2")
        self.assertEqual(version_from_file_name("Monomyth-v2b"), "2b")

    def test_no_version(self):
        for stem in ("Contra (USA)", "Mega Man 2", "", None, "Elevator"):
            self.assertEqual(version_from_file_name(stem), "")


class HackTagTests(unittest.TestCase):
    def test_tags_that_mark_a_hack(self):
        for stem in ("Mario (Hack)", "Mario (USA) (Hack by Me)", "Mario [h]", "Mario [h1C]"):
            self.assertTrue(has_hack_tag(stem), stem)

    def test_other_names(self):
        for stem in ("Mario (USA)", "Shack Attack", "Mario [!]", "", None):
            self.assertFalse(has_hack_tag(stem), stem)


class BaseTitleTests(unittest.TestCase):
    def test_tags_and_version_go(self):
        self.assertEqual(base_title("Contra (USA) (Rev 1) [!]"), "Contra")
        self.assertEqual(base_title("monomyth_v1_2"), "monomyth")
        self.assertEqual(base_title("Pokemon - Monomyth v1.2 (Hack)"), "Pokemon - Monomyth")

    def test_nothing_left_keeps_the_name(self):
        self.assertEqual(base_title("(USA)"), "(USA)")
        self.assertEqual(base_title(""), "")
        self.assertEqual(base_title(None), "")


class NameFromMetadataTests(unittest.TestCase):
    def test_no_intro_order(self):
        fields = {"title": "Contra", "subtitle": "Alien Wars", "region": "USA", "version": "Rev 1"}
        self.assertEqual(name_from_metadata("whatever", fields), "Contra - Alien Wars (USA) (Rev 1)")

    def test_a_hack_keeps_its_version(self):
        fields = {"title": "Pokemon - Monomyth", "region": "USA", "hack_version": "1.2", "rom_hack": "1"}
        self.assertEqual(name_from_metadata("monomyth_v1_2", fields), "Pokemon - Monomyth (USA) (v1.2)")
        self.assertEqual(name_from_metadata("monomyth_v1_2", {"hack_version": "1.2"}), "monomyth (v1.2)")

    def test_versions_are_not_doubled(self):
        fields = {"title": "Game", "version": "1.1", "hack_version": "1.1"}
        self.assertEqual(name_from_metadata("x", fields), "Game (v1.1)")

    def test_subtitle_already_in_the_title(self):
        fields = {"title": "Zelda - A Link to the Past", "subtitle": "a link to the past"}
        self.assertEqual(name_from_metadata("x", fields), "Zelda - A Link to the Past")

    def test_subtitle_alone(self):
        self.assertEqual(name_from_metadata("", {"subtitle": "Part 2"}), "Part 2")

    def test_without_a_title_the_file_name_gives_it(self):
        self.assertEqual(name_from_metadata("Contra (USA) (Rev 1)", {"region": "Japan"}), "Contra (Japan) (Rev 1)")
        # No metadata to build from: no name, the file's own tags stay.
        self.assertEqual(name_from_metadata("Contra (USA) (Rev 1)", None), "")
        self.assertEqual(name_from_metadata("Contra (USA)", {"genre": "Action"}), "")

    def test_characters_a_file_name_cannot_hold(self):
        fields = {"title": 'Who? / What: "Me"*', "region": "U<S>A|\x07"}
        self.assertEqual(name_from_metadata("x", fields), "Who What Me (U S A)")

    def test_nothing_usable(self):
        self.assertEqual(name_from_metadata("", {"region": "USA"}), "")
        self.assertEqual(name_from_metadata("", {"title": " / "}), "")

    def test_long_names_are_capped_in_bytes_keeping_the_tags_whole(self):
        name = name_from_metadata("x", {"title": "A" * 400, "region": "USA"})
        self.assertEqual(len(name.encode("utf-8")), MAX_NAME_BYTES)
        self.assertTrue(name.endswith("A (USA)"))
        wide = name_from_metadata("x", {"title": "漢" * 150, "region": "Europe"})
        self.assertLessEqual(len(wide.encode("utf-8")), MAX_NAME_BYTES)
        self.assertTrue(wide.endswith("漢 (Europe)"))
        self.assertEqual(name_from_metadata("x", {"title": "A" * (MAX_NAME_BYTES - 1) + " B"}),
                         "A" * (MAX_NAME_BYTES - 1))
        # Tags that leave no room: one byte of title, or none at all.
        self.assertEqual(name_from_metadata("x", {"title": "Zed", "region": "R" * 300})[:2], "Z ")
        self.assertEqual(name_from_metadata("x", {"title": ".Zed", "region": "R" * 300}), "")

    def test_tags_the_metadata_does_not_rebuild_stay(self):
        stem = "Test Game (USA) (En,Fr,De) (Rev 1) (Disc 1) [!]"
        self.assertEqual(name_from_metadata(stem, {"title": "Zelda"}),
                         "Zelda (USA) (En,Fr,De) (Rev 1) (Disc 1) [!]")
        self.assertEqual(name_from_metadata(stem, {"title": "Zelda", "region": "Japan", "version": "Rev 2"}),
                         "Zelda (Japan) (En,Fr,De) (Disc 1) (Rev 2) [!]")
        # Two discs keep two names.
        self.assertNotEqual(name_from_metadata("FF7 (USA) (Disc 1)", {"title": "FF7"}),
                            name_from_metadata("FF7 (USA) (Disc 2)", {"title": "FF7"}))

    def test_kept_tags(self):
        self.assertEqual(kept_tags("Game (USA, Europe) (Beta) [h1] [] ()"), (["(Beta)"], ["[h1]"]))
        self.assertEqual(kept_tags("Game (USA, Europe) (v1.1)", region=False, version=False),
                         (["(USA, Europe)", "(v1.1)"], []))
        self.assertEqual(kept_tags("Game"), ([], []))
        self.assertEqual(kept_tags(None), ([], []))

    def test_a_hacks_own_version(self):
        self.assertTrue(is_hack_version("1.2"))
        self.assertTrue(is_hack_version("v1_2b"))
        self.assertFalse(is_hack_version("Rev 1"))
        self.assertFalse(is_hack_version(None))
        self.assertEqual(hack_version_from_file_name("SMW (USA) (Rev 1) [h1]"), "")
        self.assertEqual(hack_version_from_file_name("X (Rev 1) (v1.3)"), "1.3")
        self.assertEqual(hack_version_from_file_name("monomyth_v1_2"), "1.2")
        self.assertEqual(hack_version_from_file_name(None), "")

    def test_version_tag(self):
        self.assertEqual(rom_naming._version_tag("Rev A"), "Rev A")
        self.assertEqual(rom_naming._version_tag("2"), "v2")


if __name__ == "__main__":
    unittest.main()
