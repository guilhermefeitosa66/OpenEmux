"""One Dreamcast memory card per game (issue 1213)."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from openemux.core import dreamcast_vmu
from openemux.core.dreamcast_vmu import (
    CARD_SIZE,
    CardSession,
    VmuCardStore,
    is_card_name,
    shared_card,
    stem_card_name,
)


def _card(byte=1):
    """A card's worth of bytes; ``byte=0`` is a blank one."""
    return bytes([byte]) * CARD_SIZE


class _Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.games = self.root / "DC"
        self.games.mkdir()
        self.bios = self.games / "bios"
        self.rom = self.games / "Crazy Taxi.chd"
        self.rom.write_bytes(b"disc")
        self.store = VmuCardStore(self.root / "vmu_cards.json")

    def tearDown(self):
        self._tmp.cleanup()

    def shared(self, data):
        path = shared_card(self.bios)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def flycast_loads(self, product_id, session=None):
        """What Flycast does at load: read the legacy card, write the id's."""
        legacy = self.games / stem_card_name(self.rom)
        target = self.games / f"{product_id}.A1.bin"
        if not target.exists():
            data = legacy.read_bytes() if legacy.exists() else _card(0)
            target.write_bytes(data)
            if legacy.exists():
                legacy.unlink()
        return target


class NamesTest(unittest.TestCase):
    def test_card_names(self):
        self.assertTrue(is_card_name("T-8101N.A1.bin"))
        for name in (".A1.bin", "x.A2.bin", "a/b.A1.bin", "a\\b.A1.bin", ".hidden.A1.bin", "x.srm"):
            with self.subTest(name=name):
                self.assertFalse(is_card_name(name))

    def test_stem_card_and_shared_card(self):
        self.assertEqual(stem_card_name("/g/Crazy Taxi.chd"), "Crazy Taxi.A1.bin")
        self.assertEqual(shared_card("/b"), Path("/b/dc/vmu_save_A1.bin"))


class StoreTest(_Base):
    def test_link_is_kept_across_instances(self):
        self.store.link(self.rom, self.games / "MK-51035.A1.bin")
        again = VmuCardStore(self.root / "vmu_cards.json")
        self.assertEqual(again.card_name(self.rom), "MK-51035.A1.bin")
        data = json.loads((self.root / "vmu_cards.json").read_text())
        self.assertEqual(data["version"], 1)

    def test_a_stem_card_is_never_stored(self):
        self.store.link(self.rom, self.games / "Crazy Taxi.A1.bin")
        self.assertEqual(self.store.card_name(self.rom), "")
        self.assertEqual(self.store.paths(), [])

    def test_link_ignores_what_is_not_a_card_and_unchanged_links(self):
        self.store.link(self.rom, self.games / "Crazy Taxi.srm")
        self.assertEqual(self.store.paths(), [])
        self.store.link(self.rom, self.games / "MK-51035.A1.bin")
        with mock.patch.object(self.store, "_save") as save:
            self.store.link(self.rom, self.games / "MK-51035.A1.bin")
        save.assert_not_called()

    def test_card_for_prefers_the_stored_card_then_the_stem_card(self):
        self.assertIsNone(self.store.card_for(self.rom))
        self.assertEqual(self.store.card_paths(self.rom), [])
        stem = self.games / "Crazy Taxi.A1.bin"
        stem.write_bytes(_card())
        self.assertEqual(self.store.card_for(self.rom), stem)
        self.store.link(self.rom, self.games / "MK-51035.A1.bin")
        # Linked but not on disk: the stem card still answers.
        self.assertEqual(self.store.card_for(self.rom), stem)
        (self.games / "MK-51035.A1.bin").write_bytes(_card())
        self.assertEqual(self.store.card_paths(self.rom), [self.games / "MK-51035.A1.bin"])

    def test_save_card_names(self):
        self.assertEqual(self.store.save_card_names(self.rom, "DC"), ())
        self.store.link(self.rom, self.games / "MK-51035.A1.bin")
        self.assertEqual(self.store.save_card_names(self.rom, "dreamcast"), ("MK-51035.A1.bin",))
        self.assertEqual(self.store.save_card_names(self.rom, "PS"), ())

    def test_save_card_names_skips_a_stored_stem_card(self):
        # A file written by an older build, or by hand.
        self.store._games[str(self.rom)] = {"card": "Crazy Taxi.A1.bin", "seeded": False}
        self.assertEqual(self.store.save_card_names(self.rom, "DC"), ())

    def test_card_owners(self):
        disc2 = self.games / "Shenmue (Disc 2).chd"
        card = self.games / "MK-51035.A1.bin"
        self.store.link(disc2, card)
        self.store.link(self.rom, card)
        self.store.link(self.root / "other" / "x.chd", self.root / "other" / "MK-51035.A1.bin")
        self.assertEqual(self.store.card_owners(card), sorted([str(self.rom), str(disc2)]))
        self.assertEqual(self.store.card_owners(self.games / "T-1.A1.bin"), [])

    def test_repath_and_forget(self):
        self.store.link(self.rom, self.games / "MK-51035.A1.bin")
        new = self.games / "Taxi.chd"
        self.store.repath(self.rom, new)
        self.assertEqual(self.store.card_name(new), "MK-51035.A1.bin")
        self.assertEqual(self.store.card_name(self.rom), "")
        self.store.repath(self.rom, new)  # nothing there any more: no-op
        self.store.forget(new)
        self.assertEqual(self.store.paths(), [])
        with mock.patch.object(self.store, "_save") as save:
            self.store.forget(new)
        save.assert_not_called()

    def test_a_damaged_file_is_quarantined(self):
        path = self.root / "vmu_cards.json"
        for text in ("{", "[]", '{"games": []}'):
            with self.subTest(text=text):
                path.write_text(text)
                with mock.patch.object(dreamcast_vmu, "quarantine_state_file") as quarantine:
                    store = VmuCardStore(path)
                quarantine.assert_called_once()
                self.assertEqual(store.paths(), [])

    def test_entries_are_cleaned_on_load(self):
        path = self.root / "vmu_cards.json"
        path.write_text(json.dumps({"games": {
            "/g/a.chd": {"card": "../x.A1.bin", "seeded": True},
            "/g/b.chd": {"card": "T-1.A1.bin"},
            "/g/c.chd": {"card": 5, "seeded": "yes"},
            "/g/d.chd": "junk",
        }}))
        store = VmuCardStore(path)
        self.assertEqual(sorted(store.paths()), ["/g/a.chd", "/g/b.chd"])
        self.assertEqual(store.card_name("/g/a.chd"), "")
        self.assertTrue(store.seeded("/g/a.chd"))
        self.assertEqual(store.card_name("/g/b.chd"), "T-1.A1.bin")

    def test_a_write_that_fails_is_logged(self):
        with mock.patch.object(dreamcast_vmu, "atomic_write_text", side_effect=OSError("full")):
            with self.assertLogs(dreamcast_vmu.logger, "WARNING"):
                self.store.link(self.rom, self.games / "T-1.A1.bin")
        self.assertEqual(self.store.card_name(self.rom), "T-1.A1.bin")


class PrepareTest(_Base):
    def test_the_shared_card_is_copied_once(self):
        self.shared(_card(7))
        session = self.store.prepare(self.rom, self.bios)
        seed = self.games / "Crazy Taxi.A1.bin"
        self.assertEqual(session.seed, seed)
        self.assertEqual(seed.read_bytes(), _card(7))
        self.assertTrue(self.store.seeded(self.rom))
        seed.unlink()
        self.assertIsNone(self.store.prepare(self.rom, self.bios).seed)

    def test_nothing_is_copied_without_saves_to_carry(self):
        cases = {
            "no shared card": None,
            "blank": _card(0),
            "empty": b"",
            "too big": _card() + b"x",
        }
        for label, data in cases.items():
            with self.subTest(label):
                path = shared_card(self.bios)
                if data is None:
                    path.unlink(missing_ok=True)
                else:
                    self.shared(data)
                session = self.store.prepare(self.rom, self.bios)
                self.assertIsNone(session.seed)
                self.assertFalse(self.store.seeded(self.rom))

    def test_a_game_with_a_card_is_not_copied_into(self):
        self.shared(_card(7))
        (self.games / "Crazy Taxi.A1.bin").write_bytes(_card(3))
        session = self.store.prepare(self.rom, self.bios)
        self.assertIsNone(session.seed)
        self.assertEqual((self.games / "Crazy Taxi.A1.bin").read_bytes(), _card(3))
        self.assertIn("Crazy Taxi.A1.bin", session.before)

    def test_a_copy_that_fails_still_launches(self):
        self.shared(_card(7))
        with mock.patch.object(dreamcast_vmu, "atomic_write_bytes", side_effect=OSError("ro")):
            with self.assertLogs(dreamcast_vmu.logger, "WARNING"):
                session = self.store.prepare(self.rom, self.bios)
        self.assertIsNone(session.seed)
        self.assertFalse(self.store.seeded(self.rom))

    def test_abandon_undoes_the_copy(self):
        self.shared(_card(7))
        session = self.store.prepare(self.rom, self.bios)
        self.store.abandon(session)
        self.assertFalse(session.seed.exists())
        self.assertFalse(self.store.seeded(self.rom))
        self.store.abandon(None)
        self.store.abandon(CardSession(str(self.rom), self.games))

    def test_abandon_keeps_a_copy_something_wrote(self):
        self.shared(_card(7))
        session = self.store.prepare(self.rom, self.bios)
        session.seed.write_bytes(_card(9))
        self.store.abandon(session)
        self.assertTrue(session.seed.exists())


class SettleTest(_Base):
    def test_the_first_run_carries_the_shared_saves_to_the_product_id_card(self):
        self.shared(_card(7))
        session = self.store.prepare(self.rom, self.bios)
        card = self.flycast_loads("MK-51035")
        self.assertEqual(self.store.settle(session), "MK-51035.A1.bin")
        self.assertEqual(card.read_bytes(), _card(7))
        self.assertFalse((self.games / "Crazy Taxi.A1.bin").exists())
        self.assertEqual(self.store.card_name(self.rom), "MK-51035.A1.bin")
        self.assertEqual(shared_card(self.bios).read_bytes(), _card(7))

    def test_an_unused_copy_is_removed_when_the_game_had_its_own_card(self):
        own = self.games / "MK-51035.A1.bin"
        own.write_bytes(_card(3))
        self.shared(_card(7))
        session = self.store.prepare(self.rom, self.bios)
        self.assertIsNotNone(session.seed)
        os.utime(own, ns=(1, 1))  # the session wrote the game's own card
        self.assertEqual(self.store.settle(session), "MK-51035.A1.bin")
        self.assertFalse(session.seed.exists())
        self.assertEqual(own.read_bytes(), _card(3))

    def test_a_copy_something_wrote_is_kept(self):
        own = self.games / "MK-51035.A1.bin"
        own.write_bytes(_card(3))
        self.shared(_card(7))
        session = self.store.prepare(self.rom, self.bios)
        session.seed.write_bytes(_card(9))
        os.utime(own, ns=(1, 1))
        self.store.settle(session)
        self.assertTrue(session.seed.exists())

    def test_a_disc_without_product_id_keeps_the_copy_it_wrote(self):
        self.shared(_card(7))
        session = self.store.prepare(self.rom, self.bios)
        session.seed.write_bytes(_card(8))  # Flycast saved to the copy
        self.assertEqual(self.store.settle(session), "Crazy Taxi.A1.bin")
        self.assertTrue(session.seed.exists())
        self.assertEqual(self.store.card_name(self.rom), "")
        self.assertEqual(self.store.card_for(self.rom), session.seed)

    def test_a_copy_nothing_wrote_is_removed_and_offered_again(self):
        # Either the game used a card of its own nobody wrote (an earlier
        # disc's), or a disc with no id saved nothing: the copy is only the
        # shared card's bytes, and kept it would pass for the game's card.
        self.shared(_card(7))
        session = self.store.prepare(self.rom, self.bios)
        self.assertEqual(self.store.settle(session), "")
        self.assertFalse(session.seed.exists())
        self.assertFalse(self.store.seeded(self.rom))
        self.assertIsNone(self.store.card_for(self.rom))
        again = self.store.prepare(self.rom, self.bios)
        self.assertEqual(again.seed.read_bytes(), _card(7))
        self.assertEqual(shared_card(self.bios).read_bytes(), _card(7))

    def test_a_written_copy_wins_over_another_changed_card(self):
        self.shared(_card(7))
        session = self.store.prepare(self.rom, self.bios)
        session.seed.write_bytes(_card(8))
        other = self.games / "T-9999N.A1.bin"
        other.write_bytes(_card(2))
        os.utime(other, ns=(4_000_000_000_000_000_000, 4_000_000_000_000_000_000))
        self.assertEqual(self.store.settle(session), "Crazy Taxi.A1.bin")
        self.assertEqual(self.store.card_name(self.rom), "")

    def test_a_card_linked_to_another_game_is_never_taken(self):
        # Game B's card lands in the folder while A runs (Share Nearby, a
        # copy by hand): it stays B's, or a restore of A would overwrite it.
        other_rom = self.games / "Shenmue.chd"
        theirs = self.games / "MK-51059.A1.bin"
        theirs.write_bytes(_card(4))
        self.store.link(other_rom, theirs)
        session = self.store.prepare(self.rom, self.bios)
        os.utime(theirs, ns=(3_000_000_000, 3_000_000_000))
        self.assertEqual(self.store.settle(session), "")
        self.assertEqual(self.store.card_name(self.rom), "")
        mine = self.flycast_loads("MK-51035")
        session = self.store.prepare(self.rom, self.bios)
        mine.write_bytes(_card(5))
        os.utime(theirs, ns=(9_000_000_000, 9_000_000_000))
        os.utime(mine, ns=(5_000_000_000, 5_000_000_000))
        self.assertEqual(self.store.settle(session), "MK-51035.A1.bin")
        self.assertEqual(self.store.card_owners(theirs), [str(other_rom)])

    def test_a_new_card_is_learned_without_a_copy(self):
        session = self.store.prepare(self.rom, self.bios)
        self.flycast_loads("T-8101N")
        self.assertEqual(self.store.settle(session), "T-8101N.A1.bin")
        self.assertEqual(self.store.card_name(self.rom), "T-8101N.A1.bin")

    def test_the_newest_changed_card_wins(self):
        session = self.store.prepare(self.rom, self.bios)
        old, new = self.games / "A.A1.bin", self.games / "B.A1.bin"
        old.write_bytes(_card())
        new.write_bytes(_card())
        os.utime(old, ns=(1, 1))
        os.utime(new, ns=(2_000_000_000, 2_000_000_000))
        self.assertEqual(self.store.settle(session), "B.A1.bin")

    def test_nothing_changed_keeps_the_stored_link(self):
        card = self.games / "MK-51035.A1.bin"
        card.write_bytes(_card())
        self.store.link(self.rom, card)
        session = self.store.prepare(self.rom, self.bios)
        self.assertEqual(self.store.settle(session), "")
        self.assertEqual(self.store.card_name(self.rom), "MK-51035.A1.bin")
        self.assertEqual(self.store.settle(None), "")

    def test_folders_that_cannot_be_read(self):
        session = CardSession(str(self.rom), self.root / "gone")
        self.assertEqual(self.store.settle(session), "")
        weird = self.games / "dir.A1.bin"
        weird.mkdir()
        self.assertEqual(dreamcast_vmu._cards(self.games), {})
        with mock.patch.object(Path, "stat", side_effect=OSError("gone")):
            self.assertEqual(dreamcast_vmu._cards(self.games), {})

    def test_helpers_on_missing_files(self):
        self.assertEqual(dreamcast_vmu._file_digest(self.root / "none"), "")
        self.assertIsNone(dreamcast_vmu._holds_saves(self.root / "none"))
        dreamcast_vmu._remove(self.root / "none")
        with mock.patch.object(Path, "unlink", side_effect=PermissionError("ro")):
            with self.assertLogs(dreamcast_vmu.logger, "WARNING"):
                dreamcast_vmu._remove(self.rom)


if __name__ == "__main__":
    unittest.main()
