"""Per-game settings for many games at once (issue 1087)."""

import unittest

from openemux.core.bulk_metadata import MIXED
from openemux.core.bulk_settings import (
    CARTRIDGE_COLOR,
    CORE,
    FAVORITE,
    SHADER,
    BulkSettings,
    undo,
)

A = {"console": "SFC", "path": "/roms/a.sfc"}
B = {"console": "GB", "path": "/roms/b.gb"}


class _Store:
    def __init__(self, values=None):
        self.values = dict(values or {})
        self.writes = []

    def read(self, key, rom):
        return self.values.get((key, rom["path"]))

    def write(self, key, rom, value):
        self.writes.append((key, rom["path"], value))
        self.values[(key, rom["path"])] = value


class BulkSettingsTests(unittest.TestCase):
    def test_shared_and_mixed(self):
        store = _Store({(SHADER, A["path"]): "crt", (SHADER, B["path"]): "crt",
                        (CARTRIDGE_COLOR, A["path"]): "black"})
        settings = BulkSettings([A, B], store.read)
        self.assertEqual(settings.shared(SHADER), "crt")
        self.assertIs(settings.shared(CARTRIDGE_COLOR), MIXED)
        self.assertIsNone(settings.shared(CORE))

    def test_picking_the_shared_value_is_no_change(self):
        settings = BulkSettings([A, B], _Store().read)
        settings.set(SHADER, None)
        self.assertFalse(settings.is_set(SHADER))
        settings.set(SHADER, "crt")
        self.assertTrue(settings.is_set(SHADER))
        self.assertEqual(settings.value(SHADER), "crt")
        settings.reset(SHADER)
        self.assertFalse(settings.is_set(SHADER))
        self.assertEqual(settings.summary(), (0, 0))

    def test_changes_skip_games_that_already_have_it_or_cannot_take_it(self):
        store = _Store({(CARTRIDGE_COLOR, A["path"]): "red"})
        settings = BulkSettings(
            [A, B], store.read, can_apply=lambda key, rom, value: rom["console"] == "SFC"
        )
        settings.set(CARTRIDGE_COLOR, "black")
        self.assertEqual(settings.changes(A["path"]), [(CARTRIDGE_COLOR, "red", "black")])
        self.assertEqual(settings.changes(B["path"]), [])
        self.assertEqual(settings.skipped(B["path"]), [CARTRIDGE_COLOR])
        self.assertEqual(settings.skipped(A["path"]), [])
        self.assertEqual(settings.summary(), (1, 1))
        settings.set(FAVORITE, True)
        settings.set(CARTRIDGE_COLOR, "red")  # A has it already; B cannot take it
        self.assertEqual(settings.changes(A["path"]), [(FAVORITE, None, True)])

    def test_apply_and_undo(self):
        store = _Store({(FAVORITE, A["path"]): False, (FAVORITE, B["path"]): True})
        settings = BulkSettings([A, B], store.read)
        settings.set(FAVORITE, True)
        settings.set(SHADER, "crt")
        snapshot = settings.apply(store.write)
        self.assertEqual(
            snapshot,
            {A["path"]: [(SHADER, None, "crt"), (FAVORITE, False, True)],
             B["path"]: [(SHADER, None, "crt")]},
        )
        self.assertEqual(store.read(FAVORITE, A), True)
        # Changed since by hand: kept.
        store.values[(SHADER, B["path"])] = "lcd"
        gone = {"console": "NES", "path": "/roms/gone.nes"}
        snapshot["/roms/gone.nes"] = [(SHADER, None, "crt")]
        restored = undo(snapshot, [A, B], store.read, store.write)
        self.assertEqual(restored, [A["path"]])
        self.assertEqual(store.read(FAVORITE, A), False)
        self.assertIsNone(store.read(SHADER, A))
        self.assertEqual(store.read(SHADER, B), "lcd")
        self.assertNotIn(gone["path"], restored)


if __name__ == "__main__":
    unittest.main()
