"""RetroAchievements as a metadata source (issue 1217, phase 3).

For a signed-in user, a game RetroAchievements knows gets its developer,
publisher, genre and release date from ``API_GetGame``. The game is the one
the library already found: by the file's hash (the achievements refresh
hashes the library), or by the user's own pick in "Find the game..." (issue
1172). Nothing is hashed here and nothing is searched by name, so a game the
library has not matched is simply not found.

At most one request per game: the answer is kept in the achievements cache
(``facts``) for a week, like the game's versions and times, and a lookup
inside that week asks nothing. An answer that cannot be fetched falls back
on an older copy when there is one.

The source reads the library's account and cache, which live in the window
(:class:`~openemux.ui.library_achievements.LibraryAchievements`): the window
:meth:`attaches <RetroAchievementsSource.attach>` them when it is built.
Detached, or signed out, the source is unavailable.
"""

import logging
import re
import time
import weakref

from openemux.core import achievements_sync
from openemux.core.game_metadata import LOOKUP_ERROR, LOOKUP_FOUND, LOOKUP_NOT_FOUND
from openemux.core.metadata_sources import SOURCE_RETROACHIEVEMENTS, UNAVAILABLE_SIGNED_OUT, Answer
from openemux.core.retroachievements_web import WebApiError

logger = logging.getLogger(__name__)

_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})")


def release_date(released, granularity):
    """``"1992-06-02 00:00:00"`` as our release date, as precise as
    RetroAchievements says it is: ``"1992-06-02"``, ``"1992-06"`` or
    ``"1992"``; ``""`` for anything else."""
    match = _DATE.match(released or "")
    if not match:
        return ""
    year, month, day = match.groups()
    if granularity == "year":
        return year
    if granularity == "month":
        return f"{year}-{month}"
    return f"{year}-{month}-{day}"


def facts_fields(facts):
    """Our metadata fields from :meth:`WebApi.game_facts`'s answer."""
    fields = {
        "developer": facts.get("developer", ""),
        "publisher": facts.get("publisher", ""),
        "genre": facts.get("genre", ""),
        "release_date": release_date(facts.get("released", ""), facts.get("granularity", "")),
    }
    return {key: value for key, value in fields.items() if value}


class RetroAchievementsSource:
    id = SOURCE_RETROACHIEVEMENTS
    fields = ("developer", "publisher", "genre", "release_date")

    def __init__(self, clock=time.time):
        self._library = None
        self._clock = clock

    def attach(self, library):
        """Read the account and the cache of ``library`` (a
        ``LibraryAchievements``). Held weakly: a closed window lets go."""
        self._library = weakref.ref(library)

    def _attached(self):
        return self._library() if self._library is not None else None

    def unavailable(self, settings):
        library = self._attached()
        if library is None or not achievements_sync.library_enabled(library.store):
            return UNAVAILABLE_SIGNED_OUT
        return None

    def new_run(self):
        """The paced client the run's games share, or None when signed out."""
        library = self._attached()
        if library is None or not achievements_sync.library_enabled(library.store):
            return None
        return achievements_sync.client_for(library.store, opener=library._opener)

    def problem(self, run):
        return None

    def _game_id(self, cache, path):
        """``(game id, by)`` of a file: its hash's game, else the user's pick."""
        game_id = cache.game_id_for(path)
        if game_id is not None:
            return game_id, "checksum"
        link = cache.link_for(path)
        return (link, "id") if link else (None, None)

    def lookup(self, game, ids, run, settings=None, opener=None):
        library = self._attached()
        if library is None or not game.path:
            return Answer({}, {}, None, LOOKUP_NOT_FOUND)
        cache = library.cache
        game_id, by = self._game_id(cache, game.path)
        if game_id is None:
            return Answer({}, {}, None, LOOKUP_NOT_FOUND)
        cached = cache.facts(game_id)
        now = self._clock()
        if achievements_sync.is_fresh(cached, now):
            facts = cached[0]
        else:
            client = run if run is not None else self.new_run()
            try:
                if client is None:
                    raise WebApiError("Signed out")
                facts = client.game_facts(game_id)
            except WebApiError as exc:
                logger.info("game info of game %s not fetched: %s", game_id, exc)
                if cached is None:
                    return Answer({}, {}, None, LOOKUP_ERROR)
                facts = cached[0]
            else:
                cache.set_facts(game_id, facts, now)
                cache.save_if_dirty()
        fields = facts_fields(facts)
        if not fields:
            return Answer({}, {}, None, LOOKUP_NOT_FOUND)
        # The game id stays in the achievements cache, where the library
        # keeps it: ``_ids`` is for ids nothing else keeps.
        return Answer(fields, {}, by, LOOKUP_FOUND)
