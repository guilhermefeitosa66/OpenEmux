"""What the library offers about cores (issue 1394)."""

import unittest

from openemux.core.core_offers import (
    CHECK_OFF,
    CHECK_OFFLINE,
    CHECK_OK,
    OFFER_DOWNLOAD,
    OFFER_UPDATE,
    CoreOfferState,
    Offer,
    missing_cores,
    offer_for,
    outdated_by_console,
)
from openemux.core.systems import get_downloadable_core_candidates, get_opt_in_core_candidates


SFC = get_downloadable_core_candidates("SFC")
MD = get_downloadable_core_candidates("MD")


class MissingCoresTests(unittest.TestCase):
    def test_a_console_some_core_runs_is_not_missing(self):
        found = missing_cores(["SFC", "MD"], lambda console: console == "MD")
        self.assertEqual(found, {"SFC": SFC})

    def test_the_index_limits_the_cores_offered(self):
        found = missing_cores(["SFC"], lambda _c: False, index={SFC[0], "other_libretro.so"})
        self.assertEqual(found, {"SFC": [SFC[0]]})

    def test_a_console_with_nothing_to_download_is_left_out(self):
        self.assertEqual(missing_cores(["SFC"], lambda _c: False, index=set()), {})
        self.assertEqual(missing_cores(["SFC"], lambda _c: False, unavailable=SFC), {})

    def test_cores_known_unavailable_are_left_out(self):
        found = missing_cores(["SFC"], lambda _c: False, unavailable=[SFC[0]])
        self.assertEqual(found, {"SFC": SFC[1:]})

    def test_an_opt_in_core_is_never_offered(self):
        consoles = [c for c in ("NDS", "GBA", "PSP", "N64", "SAT") if get_opt_in_core_candidates(c)]
        for console in consoles:
            with self.subTest(console=console):
                offered = missing_cores([console], lambda _c: False).get(console, [])
                self.assertFalse(set(offered) & set(get_opt_in_core_candidates(console)))


class OutdatedByConsoleTests(unittest.TestCase):
    def test_each_console_gets_its_outdated_installed_cores(self):
        installed = {"SFC": ["a_libretro.so", "b_libretro.so"], "MD": ["c_libretro.so"]}
        found = outdated_by_console(["SFC", "MD"], ["b_libretro.so"], installed.get)
        self.assertEqual(found, {"SFC": ["b_libretro.so"]})

    def test_nothing_outdated_looks_at_nothing(self):
        def _boom(_console):
            raise AssertionError("looked")

        self.assertEqual(outdated_by_console(["SFC"], [], _boom), {})


class OfferForTests(unittest.TestCase):
    def _state(self, **kwargs):
        kwargs.setdefault("checked", CHECK_OK)
        return CoreOfferState(**kwargs)

    def test_a_console_page_is_offered_its_own_missing_cores(self):
        state = self._state(missing={"SFC": ["a"], "MD": ["b"]})
        self.assertEqual(
            offer_for(state, "SFC", ["SFC", "MD"]), Offer(OFFER_DOWNLOAD, ("SFC",), ("a",), "SFC")
        )

    def test_a_console_page_is_offered_its_own_updates(self):
        state = self._state(outdated=["x", "y"], outdated_by_console={"MD": ["y"]})
        self.assertEqual(offer_for(state, "MD", ["SFC", "MD"]), Offer(OFFER_UPDATE, ("MD",), ("y",), "MD"))
        self.assertIsNone(offer_for(state, "SFC", ["SFC", "MD"]))

    def test_a_download_comes_before_an_update(self):
        state = self._state(
            missing={"SFC": ["a"]}, outdated=["y"], outdated_by_console={"SFC": ["y"], "MD": ["y"]}
        )
        self.assertEqual(offer_for(state, "SFC", ["SFC", "MD"]).kind, OFFER_DOWNLOAD)
        self.assertEqual(offer_for(state, None, ["SFC", "MD"]).kind, OFFER_DOWNLOAD)

    def test_the_library_is_offered_the_cores_of_every_console_without(self):
        state = self._state(missing={"SFC": ["a", "s"], "MD": ["b", "s"], "GB": ["c"]})
        offer = offer_for(state, "all", ["MD", "SFC"])
        # In the library's order, each core once, and only consoles with games.
        self.assertEqual(offer, Offer(OFFER_DOWNLOAD, ("MD", "SFC"), ("b", "s", "a")))

    def test_the_library_is_offered_every_update(self):
        state = self._state(outdated=["x", "y"], outdated_by_console={"SFC": ["x"]})
        self.assertEqual(
            offer_for(state, "favorites", ["SFC", "MD"]), Offer(OFFER_UPDATE, ("SFC",), ("x", "y"))
        )

    def test_nothing_to_offer(self):
        self.assertIsNone(offer_for(self._state(), None, ["SFC"]))
        self.assertIsNone(offer_for(self._state(), "SFC", ["SFC"]))
        self.assertIsNone(offer_for(None, None, ["SFC"]))

    def test_offline_offers_nothing(self):
        state = self._state(checked=CHECK_OFFLINE, missing={"SFC": ["a"]})
        self.assertIsNone(offer_for(state, "SFC", ["SFC"]))

    def test_without_a_check_a_download_is_still_offered(self):
        state = self._state(checked=CHECK_OFF, missing={"SFC": ["a"]})
        self.assertEqual(offer_for(state, "SFC", ["SFC"]).kind, OFFER_DOWNLOAD)


if __name__ == "__main__":
    unittest.main()
