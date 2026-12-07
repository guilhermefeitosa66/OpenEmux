"""What a reader hands to the matching: one game as the old setup saw it."""

from dataclasses import dataclass, field

SOURCE_RETROARCH = "retroarch"
SOURCE_ESDE = "esde"

#: The game-info fields an import can fill, all of them in
#: ``core/game_metadata.py``'s ``FIELDS``.
INFO_FIELDS = ("developer", "publisher", "genre", "players", "release_date")


@dataclass
class Entry:
    """One game in the old setup, with whatever it knows about it.

    ``name`` is the file name without its extension, what every source can
    give. ``path`` is the full path in the old setup when the source has one;
    ``relative`` is the path below the console folder (ES-DE's ``./``
    paths). ``consoles`` are the OpenEmux consoles it may be, empty when the
    source does not say. ``label`` is what the "not imported" list shows.
    """

    source: str
    name: str
    label: str
    path: str = None
    relative: str = None
    consoles: tuple = ()
    system: str = ""
    crc32: str = None
    play_seconds: float = 0.0
    play_count: int = 0
    last_played: float = 0.0
    favorite: bool = False
    rating: str = ""
    fields: dict = field(default_factory=dict)
    cover: str = None

    def has_data(self):
        """Whether there is anything to import from this entry."""
        return bool(
            self.play_seconds
            or self.play_count
            or self.last_played
            or self.favorite
            or self.rating
            or self.fields
            or self.cover
        )
