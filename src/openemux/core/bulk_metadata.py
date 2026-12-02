"""Editing the metadata of many games at once (issue 1029).

The model behind the bulk editor, no GTK. A :class:`BulkEdit` is what the
user has asked for so far, in three layers, and what each game will hold once
it is applied:

1. **The form**: a field set (or cleared) for every selected game. A field
   the user did not touch keeps each game's own value -- "Multiple values"
   stays multiple.
2. **From file name**: what a pattern read out of each game's file name.
3. **Look up**: what ScreenScraper knows, for the fields a game has empty.

For each game and field the first layer that has something wins. Nothing is
written until :meth:`BulkEdit.apply`, which saves the whole batch at once and
returns what undoing it takes.
"""

from pathlib import Path

from openemux.core.game_metadata import BULK_FIELDS, clean_fields, clean_value

#: A field whose value differs between the selected games.
MIXED = object()

#: How the form holds a field.
STATE_UNTOUCHED = "untouched"
STATE_SET = "set"
STATE_CLEARED = "cleared"


class BulkEdit:
    def __init__(self, store, roms):
        self.store = store
        self.roms = list(roms)
        self.paths = [str(rom["path"]) for rom in self.roms]
        #: Each game's fields when the editor opened: what the form compares
        #: against, and the undo of the batch.
        self.before = store.snapshot(self.paths)
        self._form = {}
        self._pattern = {}
        self._lookup = {}

    # -- what the games hold now ------------------------------------------
    def shared(self, field):
        """The value every game has for ``field`` ("" when all are empty),
        or :data:`MIXED`."""
        values = {self.before[path].get(field, "") for path in self.paths}
        if len(values) == 1:
            return values.pop()
        return MIXED

    # -- the form -----------------------------------------------------------
    def set_field(self, field, value):
        """Give ``field`` the value ``value`` in every game ("" clears it)."""
        self._form[field] = clean_value(field, value)

    def clear_field(self, field):
        self.set_field(field, "")

    def reset_field(self, field):
        """Back to each game's own value."""
        self._form.pop(field, None)

    def field_state(self, field):
        if field not in self._form:
            return STATE_UNTOUCHED
        return STATE_SET if self._form[field] else STATE_CLEARED

    # -- the fill helpers -----------------------------------------------------
    def set_pattern(self, pattern):
        """Read every game's file name with ``pattern`` (None drops it).

        Returns how many games it matched.
        """
        self._pattern = {}
        if pattern is None:
            return 0
        for path in self.paths:
            self._pattern[path] = pattern.extract(Path(path).stem)
        return sum(1 for values in self._pattern.values() if values is not None)

    @property
    def has_pattern(self):
        return bool(self._pattern)

    def pattern_missed(self, path):
        """Whether the pattern in use did not match ``path``'s file name."""
        return self.has_pattern and self._pattern.get(str(path)) is None

    def set_lookup(self, fields_by_path):
        """What a lookup found, ``{path: fields}``; only empty fields take it."""
        self._lookup = {str(path): clean_fields(fields) for path, fields in fields_by_path.items()}

    # -- the outcome ------------------------------------------------------------
    def planned(self, path):
        """The fields ``path`` will hold once the batch is applied."""
        path = str(path)
        fields = dict(self.before.get(path) or {})
        pattern = self._pattern.get(path) or {}
        lookup = self._lookup.get(path) or {}
        for field in BULK_FIELDS:
            if field in self._form:
                fields[field] = self._form[field]
            elif field in pattern:
                fields[field] = pattern[field]
            elif field in lookup and not fields.get(field):
                fields[field] = lookup[field]
        return clean_fields(fields)

    def changes(self, path):
        """``[(field, old, new)]`` for ``path``, in the form's order."""
        old = self.before.get(str(path)) or {}
        new = self.planned(path)
        return [
            (field, old.get(field, ""), new.get(field, ""))
            for field in BULK_FIELDS
            if old.get(field, "") != new.get(field, "")
        ]

    def pending(self):
        """``{path: fields}`` of the games the batch changes."""
        return {path: self.planned(path) for path in self.paths if self.changes(path)}

    def summary(self):
        """``(games, fields)``: how many games change, and how many fields."""
        counts = [len(self.changes(path)) for path in self.paths]
        return sum(1 for count in counts if count), sum(counts)

    def apply(self):
        """Write the batch in one save. Returns the undo: ``{path: fields}``
        of the games written, as they were before."""
        written = self.store.set_many(self.pending())
        return {path: self.before.get(path) or {} for path in written}


def undo(store, snapshot):
    """Put the games of an :meth:`BulkEdit.apply` back. Returns the paths."""
    return store.set_many(snapshot)
