"""A file name from the metadata, and a version from the file name (issue 1086)."""

import unittest

from openemux.core import rom_naming
from openemux.core.rom_naming import (
    MAX_NAME_LENGTH,
    base_title,
    has_hack_tag,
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
        self.assertEqual(name_from_metadata("(USA)", {"subtitle": "Part 2"}), "(USA) - Part 2")

    def test_without_a_title_the_file_name_gives_it(self):
        self.assertEqual(name_from_metadata("Contra (USA) (Rev 1)", {"region": "Japan"}), "Contra (Japan)")
        # No metadata to build from: no name, the file's own tags stay.
        self.assertEqual(name_from_metadata("Contra (USA) (Rev 1)", None), "")
        self.assertEqual(name_from_metadata("Contra (USA)", {"genre": "Action"}), "")

    def test_characters_a_file_name_cannot_hold(self):
        fields = {"title": 'Who? / What: "Me"*', "region": "U<S>A|\x07"}
        self.assertEqual(name_from_metadata("x", fields), "Who What Me (U S A)")

    def test_nothing_usable(self):
        self.assertEqual(name_from_metadata("", {"region": "USA"}), "")
        self.assertEqual(name_from_metadata("", {"title": " / "}), "")

    def test_long_names_are_capped(self):
        name = name_from_metadata("x", {"title": "A" * 400, "region": "USA"})
        self.assertEqual(len(name), MAX_NAME_LENGTH)
        self.assertEqual(name_from_metadata("x", {"title": "A" * (MAX_NAME_LENGTH - 1) + " B"}),
                         "A" * (MAX_NAME_LENGTH - 1))

    def test_version_tag(self):
        self.assertEqual(rom_naming._version_tag("Rev A"), "Rev A")
        self.assertEqual(rom_naming._version_tag("2"), "v2")


if __name__ == "__main__":
    unittest.main()
