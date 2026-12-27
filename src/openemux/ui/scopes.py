"""The id space the sidebar, the page cache and the navigation share.

"Where the user is" is one string throughout the UI: a console id (`SFC`), one
of the two sentinels below, or a collection's `col:<slug>`. Keeping collections
in the same id space as the consoles is what lets one selection handler, one
page cache and the controller's console cycling treat them uniformly.

These lived in `ui/window.py`, which meant every module that needed the
vocabulary had to import the 3,800-line window -- `ui/rom_context.py` did it
from inside a method to dodge the cycle. They are their own module now
(issue #237); `ui/window.py` re-exports them, so
`from openemux.ui.window import FAVORITES_ID` keeps working.
"""

#: The "All" view: every console's ROMs in one grid.
ALL_CONSOLES_ID = "__all__"
#: The "Favorites" view.
FAVORITES_ID = "__favorites__"
#: The "Recently played" view: the last games launched, most recent first
#: (issue 910). Absent until the first launch, like Favorites until the
#: first star.
RECENT_ID = "__recent__"
#: The "Save States" and "Screenshots" pages (issue 1133): every capture of
#: every game. Absent until there is one, like Favorites.
SAVE_STATES_ID = "__states__"
SCREENSHOTS_ID = "__screenshots__"
CAPTURE_SCOPES = (SAVE_STATES_ID, SCREENSHOTS_ID)
#: The "Hidden" view: the games the user hid (issue 1459), listed nowhere
#: else. Absent until there is one, like Favorites.
HIDDEN_ID = "__hidden__"
#: The "Trophy Case" page (issue 1476): the games mastered or completed.
#: Absent until there is one, like Favorites.
TROPHIES_ID = "__trophies__"
#: The "Statistics" page (issue 1458): play time by period. Absent until a
#: session was recorded.
STATISTICS_ID = "__statistics__"
#: The rows above the playlists and the consoles, in their order.
BUILT_IN_ORDER = (
    ALL_CONSOLES_ID, RECENT_ID, STATISTICS_ID, FAVORITES_ID, TROPHIES_ID, SAVE_STATES_ID, SCREENSHOTS_ID,
    HIDDEN_ID,
)
#: The onboarding page a library with nothing in it lands on (issue #224).
LIBRARY_EMPTY_ID = "library-empty"
#: A collection's sidebar/scope id is this prefix plus its slug.
COLLECTION_ID_PREFIX = "col:"


def is_collection_scope(scope):
    return isinstance(scope, str) and scope.startswith(COLLECTION_ID_PREFIX)


def collection_slug(scope):
    return scope[len(COLLECTION_ID_PREFIX):] if is_collection_scope(scope) else None


def is_capture_scope(scope):
    """Whether ``scope`` is one of the two capture pages (issue 1133)."""
    return scope in CAPTURE_SCOPES


def is_games_scope(scope):
    """Whether ``scope`` lists games: not the capture pages, not Statistics."""
    return scope != STATISTICS_ID and not is_capture_scope(scope)


def collection_scope(slug):
    return f"{COLLECTION_ID_PREFIX}{slug}"


def sidebar_row_ids(
    consoles,
    collection_slugs=(),
    has_favorites=False,
    has_recent=False,
    has_states=False,
    has_screenshots=False,
    has_hidden=False,
    has_statistics=False,
    has_trophies=False,
):
    """The rows the sidebar shows for this library, in order.

    With nothing in the library there are none. Every row here is a view
    *over* ROMs, so they would all lead to an empty page -- and leaving
    Favorites behind is what buried the onboarding page: the list selects
    its first row as soon as it takes focus, so a fresh install landed on
    "No favorites yet: right-click a game", about a game the user does not
    have (issue #224). The rows come back with the first import.

    ``has_favorites`` is the same argument on a smaller scale: the row only
    exists while something is in it. A place to go should exist because
    there is something there, and "Favorites" over an empty favorites list
    is a view of ROMs the user does not have in it, sitting above every
    console that does have games (issue #382). It defaults to *off* on
    purpose -- a caller that has not looked gets no row rather than a row
    that leads nowhere.

    A collection is not the same case: the *user* made it, and it shows
    while empty because they would otherwise have nowhere to drop games.
    Favorites is built in; nobody asked for it.

    ``consoles`` are the ones with a game to list. With every game hidden
    (issue 1459) there are none, and ``has_hidden`` is what tells that library
    from an empty one: "All" and "Hidden" stay, the way back.
    """
    if not consoles and not has_hidden:
        return []
    return [
        ALL_CONSOLES_ID,
        # "Recently played" first: the shortest path back to the last game
        # (issue 910). Only once something was launched.
        *([RECENT_ID] if has_recent else []),
        *([STATISTICS_ID] if has_statistics else []),
        *([FAVORITES_ID] if has_favorites else []),
        # The games finished (issue 1476): a view over the library, like
        # Favorites, and only while it has one.
        *([TROPHIES_ID] if has_trophies else []),
        # Every save state and screenshot (issue 1133): views over the
        # captures, not the ROMs, so after the views over the library.
        *([SAVE_STATES_ID] if has_states else []),
        *([SCREENSHOTS_ID] if has_screenshots else []),
        *([HIDDEN_ID] if has_hidden else []),
        # Collections sit between Favorites and the consoles: user groupings
        # above the hardware, mixing consoles like All does.
        *[collection_scope(slug) for slug in collection_slugs],
        *consoles,
    ]


def default_landing_view(has_favorites=False, has_recent=False):
    """Where the library opens when it has no view to go back to.

    Recently played when something was played (issue 910): a returning
    player is in the last game with one press. Favorites when there is at
    least one favorite, All otherwise. It used to be Favorites
    unconditionally, which is a row that may not even be in the sidebar any
    more (issue #382) -- and All is the more honest destination for a
    library nobody has told us anything about yet.
    """
    if has_recent:
        return RECENT_ID
    return FAVORITES_ID if has_favorites else ALL_CONSOLES_ID


def landing_view(
    visible_consoles,
    target_view,
    collection_slugs=(),
    has_favorites=False,
    has_recent=False,
    has_states=False,
    has_screenshots=False,
    has_hidden=False,
    has_statistics=False,
    has_trophies=False,
):
    """Which page a rebuilt library lands on.

    With nothing in it, the onboarding page -- that state's whole reason
    for existing, and unreachable until now (issue #224).

    A collection counts as somewhere to land. It never did: the set tested
    here held only the consoles and the two virtual views, so a rescan
    threw the user out of a collection and into Favorites, losing the view
    and the scroll position -- and the startup scan rescans on every single
    launch (issue #225).

    "Favorites" is only a destination while the row exists, so a target of
    ``FAVORITES_ID`` over an empty favorites list falls back like any other
    view that is gone (issue #382).

    A library with every game hidden (issue 1459) is not an empty one: it
    lands on "All", which leads to "Hidden".
    """
    if not visible_consoles and not has_hidden:
        return LIBRARY_EMPTY_ID
    fallback = default_landing_view(has_favorites, has_recent)
    if is_collection_scope(target_view):
        # Only if it still exists: a collection deleted since is no more a
        # destination than a console that is gone.
        if collection_slug(target_view) in set(collection_slugs):
            return target_view
        return fallback
    known = set(visible_consoles) | {ALL_CONSOLES_ID}
    if has_favorites:
        known.add(FAVORITES_ID)
    if has_recent:
        known.add(RECENT_ID)
    # A capture page stays put across a rescan while its row exists (issue
    # 1133), the same rule as Favorites.
    if has_states:
        known.add(SAVE_STATES_ID)
    if has_screenshots:
        known.add(SCREENSHOTS_ID)
    if has_hidden:
        known.add(HIDDEN_ID)
    if has_statistics:
        known.add(STATISTICS_ID)
    if has_trophies:
        known.add(TROPHIES_ID)
    if target_view in known:
        return target_view
    return fallback
