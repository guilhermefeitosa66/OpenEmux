"""Per-game settings for many games at once (issue 1087).

The bulk editor (issue 1029) changed metadata only. The rest of what a game
keeps for itself -- its shell color, shader, core and whether it is a
favorite -- is the same kind of edit: the selected games share a value or
they do not, the user picks one, a preview says what changes for each game,
and Apply writes the lot in one go, undone by one toast.

The model knows nothing of where each setting lives: ``read(key, rom)``
gives a game's value, ``can_apply(key, rom, value)`` says whether that game
can take one (a console with no shell in that color cannot), and ``apply``
and :func:`undo` write through ``write(key, rom, value)``.
"""

from openemux.core.bulk_metadata import MIXED

CARTRIDGE_COLOR = "cartridge_color"
SHADER = "shader"
CORE = "core"
FAVORITE = "favorite"

#: Every setting the editor offers, in the order of its rows.
SETTINGS = (CARTRIDGE_COLOR, SHADER, CORE, FAVORITE)


class BulkSettings:
    def __init__(self, roms, read, can_apply=None):
        self.roms = list(roms)
        self.paths = [str(rom["path"]) for rom in self.roms]
        self._read = read
        self._can_apply = can_apply or (lambda _key, _rom, _value: True)
        self.before = {
            key: {str(rom["path"]): read(key, rom) for rom in self.roms} for key in SETTINGS
        }
        self.chosen = {}

    def shared(self, key):
        """The value every game has for ``key``, or ``MIXED``."""
        values = set(self.before[key].values())
        return values.pop() if len(values) == 1 else MIXED

    def set(self, key, value):
        """Give every game ``value``; the shared value already in place is no change."""
        if value == self.shared(key):
            self.reset(key)
        else:
            self.chosen[key] = value

    def reset(self, key):
        """Leave ``key`` as each game has it."""
        self.chosen.pop(key, None)

    def is_set(self, key):
        return key in self.chosen

    def value(self, key):
        """The value picked for ``key``; only meaningful while :meth:`is_set`."""
        return self.chosen.get(key)

    def changes(self, path):
        """``[(key, old, new)]``: what Apply writes for the game at ``path``."""
        path = str(path)
        rom = self.roms[self.paths.index(path)]
        result = []
        for key in SETTINGS:
            if key not in self.chosen:
                continue
            old, new = self.before[key][path], self.chosen[key]
            if old != new and self._can_apply(key, rom, new):
                result.append((key, old, new))
        return result

    def skipped(self, path):
        """The settings picked that the game at ``path`` cannot take."""
        path = str(path)
        rom = self.roms[self.paths.index(path)]
        return [key for key, value in self.chosen.items() if not self._can_apply(key, rom, value)]

    def summary(self):
        """``(games, settings)``: how many games change, and how many values."""
        counts = [len(self.changes(path)) for path in self.paths]
        return sum(1 for count in counts if count), sum(counts)

    def apply(self, write, skip=None):
        """Write every change; returns the undo, ``{path: [(key, old, saved)]}``.

        ``saved`` is what the game holds after the write, read back: a value
        equal to the console's own is stored as no override at all, and the
        undo has to recognise that to put the game's own value back. A
        write that left the game as it was is no change. ``skip(path)`` leaves
        out a game renamed or deleted while the editor was open.
        """
        snapshot = {}
        for rom, path in zip(self.roms, self.paths):
            if skip is not None and skip(path):
                continue
            written = []
            for key, old, new in self.changes(path):
                write(key, rom, new)
                saved = self._read(key, rom)
                if saved != old:
                    written.append((key, old, saved))
            if written:
                snapshot[path] = written
        return snapshot


def undo(snapshot, roms, read, write):
    """Take a :meth:`BulkSettings.apply` back.

    A value goes back only while the game still holds the one the batch
    wrote: anything changed since is kept. Returns the paths restored.
    """
    by_path = {str(rom["path"]): rom for rom in roms}
    restored = []
    for path, changes in snapshot.items():
        rom = by_path.get(path)
        if rom is None:
            continue
        touched = False
        for key, old, new in changes:
            if read(key, rom) == new:
                write(key, rom, old)
                touched = True
        if touched:
            restored.append(path)
    return restored
