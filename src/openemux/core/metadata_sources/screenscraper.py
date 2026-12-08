"""ScreenScraper as a metadata source (issues 1024 and 1217).

The lookup it always did -- by checksum, then by name -- with one step in
front: a game whose ScreenScraper id is known is asked for by that id, no
hash and one request. The id comes back with every match by id or checksum
and is kept on the game (``_ids``); a match by name keeps none, so a wrong
guess is never asked for again by id.
"""

from openemux.core import screenscraper
from openemux.core.cover_sync import screenscraper_credentials
from openemux.core.game_metadata import LOOKUP_ERROR, LOOKUP_FOUND, LOOKUP_NOT_FOUND
from openemux.core.metadata_sources import (
    SOURCE_SCREENSCRAPER,
    UNAVAILABLE_NO_ACCOUNT,
    Answer,
)

#: What ``by`` values keep the id: a sure match.
_SURE = ("id", "checksum")


class ScreenScraperSource:
    id = SOURCE_SCREENSCRAPER
    fields = (
        "developer",
        "publisher",
        "players",
        "release_date",
        "genre",
        "series",
        "product_code",
        "region",
        "languages",
        "version",
        "rom_hack",
    )

    def __init__(self, opener=None):
        #: ``opener(url, timeout)`` instead of urllib's; tests pass one.
        self.opener = opener

    def unavailable(self, settings):
        if not screenscraper_credentials(settings or {}).is_usable():
            return UNAVAILABLE_NO_ACCOUNT
        return None

    def new_run(self):
        return screenscraper.ScreenScraperRun()

    def problem(self, run):
        return run.worst_problem(labels=True) if run is not None else None

    def lookup(self, game, ids, run, settings=None, opener=None):
        settings = settings or {}
        fields, by, status, game_id = screenscraper.lookup_game(
            screenscraper_credentials(settings),
            game.console,
            game.name or "",
            rom_path=game.path,
            region_priority=settings.get("region_priority"),
            opener=opener or self.opener,
            quota=run,
            game_id=(ids or {}).get(self.id),
        )
        # A kept id that ScreenScraper no longer knows (the entry was merged
        # or removed) answered "not found" before the checksum or the name
        # was tried: it is dropped (an empty id), or every later lookup would
        # spend a request on it.
        stale = {self.id: ""} if (ids or {}).get(self.id) and by != "id" else {}
        if by:
            found_ids = {self.id: game_id} if game_id and by in _SURE else stale
            return Answer(fields, found_ids, by, LOOKUP_FOUND)
        if status == screenscraper.STATUS_NOT_FOUND:
            return Answer({}, stale, None, LOOKUP_NOT_FOUND)
        return Answer({}, {}, None, LOOKUP_ERROR)
