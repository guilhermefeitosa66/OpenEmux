"""The console table, and the resolver every other subsystem calls (issue #245).

`systems.py` had no test file at all, while `resolve_system_id()` is called by
the scanner, the playlist manager, the launcher, the cover sync, the BIOS
catalog and the UI -- so a typo in the table, a duplicate id or an alias that
resolves to nothing surfaces as a console that quietly has no games rather
than as an error.

Two kinds of test here: the accessors (behaviour) and the table itself
(invariants every entry must hold, checked entry by entry so a new console
cannot be added half-filled).
"""

import unittest

from openemux.core.platform import CORE_SUFFIX, normalize_core_filename
from openemux.core.systems import (
    ALIAS_TO_ID,
    CONSOLE_ORDER,
    LEGACY_ID_MAP,
    SYSTEM_IDS,
    SYSTEMS,
    SYSTEMS_BY_ID,
    curated_core_filenames,
    get_downloadable_core_candidates,
    get_icon_name,
    get_opt_in_core_candidates,
    get_runtime_core_candidates,
    get_supported_extensions,
    get_system,
    get_system_display_name,
    get_thumbnail_system,
    get_track_extensions,
    is_opt_in_core,
    opt_in_core_filenames,
    opt_in_core_name,
    resolve_system_id,
    console_sort_key,
    sort_consoles,
)

DEFAULT_ICON = "applications-games-symbolic"


class ResolveSystemIdTests(unittest.TestCase):
    def test_a_canonical_id_resolves_to_itself(self):
        self.assertEqual(resolve_system_id("SFC"), "SFC")

    def test_the_familiar_western_names_resolve_to_the_canonical_ids(self):
        # The rename users notice: the library is keyed by the Japanese ids.
        self.assertEqual(resolve_system_id("NES"), "FC")
        self.assertEqual(resolve_system_id("SNES"), "SFC")

    def test_case_and_surrounding_space_do_not_matter(self):
        # Config files and folder names are typed by hand.
        self.assertEqual(resolve_system_id("  sfc "), "SFC")
        self.assertEqual(resolve_system_id("snes"), "SFC")

    def test_none_stays_none(self):
        # "no console" is a real state in the UI (the Favourites view), and it
        # must not become the string "NONE".
        self.assertIsNone(resolve_system_id(None))

    def test_an_unknown_value_comes_back_upper_cased_rather_than_dropped(self):
        # Deliberate: a console the table does not know still keys a folder
        # consistently, instead of collapsing to None and losing the ROMs.
        self.assertEqual(resolve_system_id("jaguar"), "JAGUAR")

    def test_every_alias_in_the_table_resolves_to_a_real_system(self):
        for alias, system_id in ALIAS_TO_ID.items():
            with self.subTest(alias=alias):
                self.assertIn(system_id, SYSTEMS_BY_ID)
                self.assertEqual(resolve_system_id(alias), system_id)

    def test_every_legacy_id_resolves_to_a_real_system(self):
        for legacy, target in LEGACY_ID_MAP.items():
            with self.subTest(legacy=legacy):
                self.assertIn(target, SYSTEMS_BY_ID)
                self.assertEqual(resolve_system_id(legacy), target)


class AccessorTests(unittest.TestCase):
    def test_the_accessors_take_an_alias_as_readily_as_an_id(self):
        self.assertEqual(get_system_display_name("NES"), get_system_display_name("FC"))
        self.assertEqual(get_supported_extensions("SNES"), get_supported_extensions("SFC"))

    def test_an_unknown_console_gets_answers_it_can_live_with(self):
        # Every one of these is read straight into the UI or a path, so None
        # would be a crash and an empty list is the honest answer.
        self.assertIsNone(get_system("JAGUAR"))
        self.assertEqual(get_system_display_name("jaguar"), "JAGUAR")
        self.assertEqual(get_supported_extensions("JAGUAR"), [])
        self.assertEqual(get_runtime_core_candidates("JAGUAR"), [])
        self.assertIsNone(get_thumbnail_system("JAGUAR"))
        self.assertEqual(get_icon_name("JAGUAR"), DEFAULT_ICON)

    def test_a_console_on_the_list_answers_from_its_own_entry(self):
        # Every console currently names the same generic icon, so this asserts
        # where the answer came from rather than what it was.
        for system in SYSTEMS:
            self.assertEqual(get_icon_name(system["id"]), system["icon_name"])

    def test_extensions_come_back_lower_cased(self):
        # The scanner compares against a lower-cased suffix, so an entry typed
        # ".BIN" would silently match nothing.
        for system_id in SYSTEM_IDS:
            with self.subTest(system=system_id):
                extensions = get_supported_extensions(system_id)
                self.assertEqual(extensions, [ext.lower() for ext in extensions])

    def test_core_candidates_carry_this_platform_s_extension(self):
        # The table spells every candidate ".so"; this is the only reader that
        # corrects it, and on Windows the ".so" name resolves to nothing.
        for system_id in SYSTEM_IDS:
            for name in get_runtime_core_candidates(system_id):
                with self.subTest(system=system_id, core=name):
                    self.assertTrue(name.endswith(CORE_SUFFIX))

    def test_the_correction_is_the_shared_one(self):
        candidates = get_runtime_core_candidates("SFC")
        raw = SYSTEMS_BY_ID["SFC"]["runtime_core_candidates"]
        self.assertEqual(candidates, [normalize_core_filename(name) for name in raw])

    def test_the_accessors_hand_back_copies_the_caller_cannot_corrupt(self):
        # get_system returns the live dict, so the lists must not be shared
        # with what a caller may mutate.
        extensions = get_supported_extensions("SFC")
        extensions.append(".bogus")
        self.assertNotIn(".bogus", get_supported_extensions("SFC"))


class TheTableItselfTests(unittest.TestCase):
    """Invariants a new console entry has to hold, checked one by one."""

    def test_there_are_systems(self):
        self.assertGreater(len(SYSTEMS), 20)

    def test_ids_are_unique(self):
        self.assertEqual(len(SYSTEM_IDS), len(set(SYSTEM_IDS)))

    def test_every_entry_carries_every_field_the_app_reads(self):
        for system in SYSTEMS:
            with self.subTest(system=system.get("id")):
                for field in (
                    "id",
                    "display_name",
                    "aliases",
                    "extensions",
                    "thumbnail_system",
                    "runtime_core_candidates",
                    "icon_name",
                ):
                    self.assertIn(field, system)

    def test_ids_are_upper_case_and_free_of_path_separators(self):
        # An id is a directory name under ~/games/roms and ~/.openemux.
        for system_id in SYSTEM_IDS:
            with self.subTest(system=system_id):
                self.assertEqual(system_id, system_id.upper())
                self.assertNotIn("/", system_id)
                self.assertNotIn("\\", system_id)
                self.assertTrue(system_id.strip())

    def test_display_names_are_unique_and_non_empty(self):
        names = [system["display_name"] for system in SYSTEMS]
        self.assertEqual(len(names), len(set(names)))
        for name in names:
            self.assertTrue(name.strip())

    def test_display_names_are_single_names_not_regional_pairs(self):
        # Issue 654: "Sega Genesis / Mega Drive" style labels cluttered the
        # sidebar and the shelf, so every console carries one name.
        for system in SYSTEMS:
            with self.subTest(system=system["id"]):
                self.assertNotIn("/", system["display_name"])

    def test_the_consoles_that_had_double_names_use_the_popular_one(self):
        expected = {
            "FC": "Nintendo (NES)",
            "SFC": "Super Nintendo",
            "MD": "Mega Drive",
            "MCD": "Mega CD",
            "PCE": "PC Engine",
            "PCECD": "PC Engine CD",
            "O2": "Odyssey\u00b2",
        }
        for system_id, name in expected.items():
            with self.subTest(system=system_id):
                self.assertEqual(get_system_display_name(system_id), name)

    def test_every_extension_is_a_dotted_suffix(self):
        for system in SYSTEMS:
            for ext in system["extensions"]:
                with self.subTest(system=system["id"], ext=ext):
                    self.assertTrue(ext.startswith("."), "an extension needs its dot")
                    self.assertNotIn("*", ext)

    def test_no_system_lists_the_same_extension_twice(self):
        for system in SYSTEMS:
            with self.subTest(system=system["id"]):
                extensions = system["extensions"]
                self.assertEqual(len(extensions), len(set(extensions)))

    def test_no_alias_collides_with_another_system_s_id(self):
        # An alias that shadows a real id makes that console unreachable.
        for system in SYSTEMS:
            for alias in system["aliases"]:
                with self.subTest(system=system["id"], alias=alias):
                    other = SYSTEMS_BY_ID.get(str(alias).upper())
                    if other is not None:
                        self.assertIs(other, system)

    def test_no_alias_is_claimed_by_two_systems(self):
        # ALIAS_TO_ID is built by overwriting, so a second claim silently wins
        # and one console becomes unreachable by its own name.
        claimed = {}
        for system in SYSTEMS:
            for alias in system["aliases"]:
                key = str(alias).upper()
                with self.subTest(alias=alias):
                    self.assertEqual(
                        claimed.get(key, system["id"]),
                        system["id"],
                        f"{alias} is claimed by {claimed.get(key)} too",
                    )
                claimed[key] = system["id"]

    def test_no_system_lists_two_spellings_of_the_same_alias(self):
        # resolve_system_id() upper-cases before the lookup, so ["nes", "NES"]
        # is one alias written twice -- dead weight that reads like two.
        for system in SYSTEMS:
            with self.subTest(system=system["id"]):
                folded = [str(alias).upper() for alias in system["aliases"]]
                self.assertEqual(len(folded), len(set(folded)))

    def test_no_alias_merely_restates_its_own_id(self):
        # ALIAS_TO_ID already maps every id to itself, so such an entry is
        # dead weight that reads as though the console needed it.
        for system in SYSTEMS:
            for alias in system["aliases"]:
                with self.subTest(system=system["id"], alias=alias):
                    self.assertNotEqual(str(alias).upper(), system["id"])

    def test_the_ids_users_know_the_consoles_by_still_resolve(self):
        # The three renames are the ones people type: whatever the table does
        # internally, these have to keep working.
        self.assertEqual(resolve_system_id("NES"), "FC")
        self.assertEqual(resolve_system_id("SNES"), "SFC")
        self.assertEqual(resolve_system_id("GBA"), "GBA")

    def test_every_core_candidate_looks_like_a_libretro_core(self):
        for system in SYSTEMS:
            for name in system["runtime_core_candidates"]:
                with self.subTest(system=system["id"], core=name):
                    self.assertTrue(name.endswith("_libretro.so"), "the table spells .so")

    def test_thumbnail_systems_are_unique_where_they_are_set(self):
        # Two consoles pointing at one libretro thumbnail directory would make
        # each other's covers appear in the wrong library.
        seen = {}
        for system in SYSTEMS:
            name = system["thumbnail_system"]
            if not name:
                continue
            with self.subTest(system=system["id"], thumbnail=name):
                self.assertNotIn(name, seen, f"also used by {seen.get(name)}")
            seen[name] = system["id"]

    def test_icon_names_are_symbolic(self):
        for system in SYSTEMS:
            with self.subTest(system=system["id"]):
                self.assertTrue(system["icon_name"].endswith("-symbolic"))


class TheCuratedCoreSetTests(unittest.TestCase):
    """What the first boot waits for (issue #442)."""

    def test_it_is_every_candidate_of_every_console_once(self):
        expected = {
            name
            for system_id in SYSTEM_IDS
            for name in get_runtime_core_candidates(system_id)
            if not is_opt_in_core(name)
        }
        curated = curated_core_filenames()
        self.assertEqual(set(curated), expected)
        self.assertEqual(len(curated), len(set(curated)))
        self.assertEqual(curated, sorted(curated))

    def test_it_is_spelled_with_this_platforms_extension(self):
        for name in curated_core_filenames():
            with self.subTest(core=name):
                self.assertTrue(name.endswith(CORE_SUFFIX))

    def test_the_opt_in_cores_are_left_out(self):
        # FinalBurn Neo is fetched only by the user (issue 1142).
        self.assertIn(normalize_core_filename("fbneo_libretro.so"), get_runtime_core_candidates("ARCADE"))
        self.assertNotIn(normalize_core_filename("fbneo_libretro.so"), curated_core_filenames())
        self.assertEqual(opt_in_core_filenames(), [normalize_core_filename("fbneo_libretro.so")])

    def test_it_is_a_small_fraction_of_the_buildbot(self):
        # The point of the split: a few dozen, not a few hundred.
        self.assertLess(len(curated_core_filenames()), 60)



class TheOptInCoreTests(unittest.TestCase):
    """Cores the user downloads on purpose (issue 1142)."""

    def test_any_spelling_of_fbneo_is_opt_in(self):
        for name in ("fbneo_libretro.so", "fbneo_libretro.dll", "fbneo_libretro.dylib",
                     "/home/me/.config/retroarch/cores/fbneo_libretro.so"):
            with self.subTest(name=name):
                self.assertTrue(is_opt_in_core(name))
                self.assertEqual(opt_in_core_name(name), "FinalBurn Neo")

    def test_other_cores_and_nothing_are_not(self):
        for name in ("snes9x_libretro.so", "", None):
            with self.subTest(name=name):
                self.assertFalse(is_opt_in_core(name))
                self.assertEqual(opt_in_core_name(name), "")

    def test_arcade_has_only_an_opt_in_core(self):
        self.assertEqual(get_downloadable_core_candidates("ARCADE"), [])
        self.assertEqual(
            get_opt_in_core_candidates("ARCADE"), [normalize_core_filename("fbneo_libretro.so")]
        )
        self.assertEqual(get_opt_in_core_candidates("SFC"), [])
        self.assertEqual(get_downloadable_core_candidates("SFC"), get_runtime_core_candidates("SFC"))


if __name__ == "__main__":
    unittest.main()


class DreamcastTests(unittest.TestCase):
    """Issue 1141: the Dreamcast, played with Flycast."""

    def test_the_entry(self):
        self.assertEqual(resolve_system_id("dreamcast"), "DC")
        self.assertEqual(get_system_display_name("DC"), "Sega Dreamcast")
        self.assertEqual(get_supported_extensions("DC"), [".chd", ".gdi", ".cdi", ".cue", ".m3u"])
        self.assertEqual(get_thumbnail_system("DC"), "Sega - Dreamcast")
        self.assertEqual(get_runtime_core_candidates("DC"), [normalize_core_filename("flycast_libretro.so")])
        self.assertIn(normalize_core_filename("flycast_libretro.so"), curated_core_filenames())

    def test_a_gdis_tracks_are_the_dreamcasts_track_files(self):
        self.assertEqual(get_track_extensions("DC"), [".bin", ".raw"])

    def test_other_consoles_and_unknown_ones_have_no_track_files(self):
        self.assertEqual(get_track_extensions("PS"), [])
        self.assertEqual(get_track_extensions("JAGUAR"), [])

    def test_track_files_are_never_a_dreamcast_extension(self):
        # A track listed as an extension would show as a game of its own and
        # make every .bin a Dreamcast candidate on import.
        self.assertFalse(set(get_track_extensions("DC")) & set(get_supported_extensions("DC")))


class CanonicalOrderTests(unittest.TestCase):
    """One console order for every list (issue 1420).

    Pinned literally: a console added at the end of ``SYSTEMS``, or left out
    of ``CONSOLE_ORDER``, fails here until it is put in its maker's group at
    its release position.
    """

    EXPECTED = (
        "FC", "FDS", "SFC", "N64", "GC", "WII", "GB", "VB", "GBC", "GBA", "POKEMINI", "NDS", "N3DS",
        "SG1000", "SMS", "MD", "MCD", "S32X", "SATURN", "DC", "GG",
        "PS", "PS2", "PSP",
        "ARCADE",
        "PCE", "PCECD",
        "NGP",
        "WS",
        "A2600", "A5200", "A7800", "LYNX",
        "O2", "INTV", "CV", "VECTREX",
    )

    def test_the_order_is_pinned(self):
        self.assertEqual(CONSOLE_ORDER, self.EXPECTED)

    def test_no_console_is_listed_twice(self):
        self.assertEqual(len(CONSOLE_ORDER), len(set(CONSOLE_ORDER)))

    def test_every_console_has_a_place_in_the_order(self):
        missing = [console for console in SYSTEM_IDS if console not in CONSOLE_ORDER]
        self.assertEqual(missing, [], "put new consoles in their maker's group in CONSOLE_ORDER")

    def test_the_systems_follow_the_order(self):
        self.assertEqual(SYSTEM_IDS, [c for c in CONSOLE_ORDER if c in SYSTEMS_BY_ID])
        self.assertEqual([system["id"] for system in SYSTEMS], SYSTEM_IDS)
        self.assertEqual(list(SYSTEMS_BY_ID), SYSTEM_IDS)

    def test_arcade_comes_right_after_sony(self):
        self.assertEqual(SYSTEM_IDS[SYSTEM_IDS.index("PSP") + 1], "ARCADE")

    def test_the_other_makers_close_the_list(self):
        self.assertEqual(SYSTEM_IDS[-4:], ["O2", "INTV", "CV", "VECTREX"])

    def test_sort_consoles_uses_the_order(self):
        self.assertEqual(
            sort_consoles({"CV", "A2600", "ARCADE", "PS", "MD", "FC"}),
            ["FC", "MD", "PS", "ARCADE", "A2600", "CV"],
        )
        self.assertEqual(sort_consoles(()), [])

    def test_an_unknown_console_goes_last_and_keeps_its_place(self):
        self.assertEqual(console_sort_key("NOPE"), len(CONSOLE_ORDER))
        self.assertEqual(console_sort_key(None), len(CONSOLE_ORDER))
        self.assertEqual(sort_consoles(["ZZ", "MD", "YY", "FC"]), ["FC", "MD", "ZZ", "YY"])
