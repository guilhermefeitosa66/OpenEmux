"""A game's play status: Playing, Beaten, Completed... (issue 1171).

The status is one field of the game's metadata (``core/game_metadata.py``),
stored as one of :data:`STATUSES`, never as a translated label. This module
holds what the status means: the set, how it sorts, which statuses a card
badges, and the rules by which the app may set one by itself.

Two things can suggest a status: the first real session of a game (Playing)
and a RetroAchievements award (Beaten, Completed, Mastered). A suggestion
fills an empty status, or replaces one that was itself suggested, and only
moves forward. A status the user chose is never changed: the details offer
the award instead (:func:`offers`).

Pure and widget-free: one test file, the repo's core-module convention.
"""

WANT_TO_PLAY = "want_to_play"
PLAYING = "playing"
BEATEN = "beaten"
COMPLETED = "completed"
MASTERED = "mastered"
DROPPED = "dropped"

#: Every status, in the order the menus list them. Empty means "no status".
STATUSES = (WANT_TO_PLAY, PLAYING, BEATEN, COMPLETED, MASTERED, DROPPED)

#: Who set a game's status, kept beside it in the metadata file.
BY_USER = "user"
BY_PLAY = "play"
BY_ACHIEVEMENTS = "retroachievements"
SOURCES = (BY_USER, BY_PLAY, BY_ACHIEVEMENTS)
#: The sources a later suggestion may replace.
AUTOMATIC = (BY_PLAY, BY_ACHIEVEMENTS)

#: The statuses a suggestion moves through, in order: one only ever replaces
#: an earlier one.
PROGRESS = (PLAYING, BEATEN, COMPLETED, MASTERED)

#: RetroAchievements' award kinds (``HighestAwardKind``) and the status each
#: suggests. A casual "beaten" counts as Beaten; only Mastered needs hardcore.
AWARD_STATUS = {
    "beaten-softcore": BEATEN,
    "beaten-hardcore": BEATEN,
    "completed": COMPLETED,
    "mastered": MASTERED,
}

#: How long a session must last to count as starting the game: one that ends
#: within a minute was a look, or a launch that went wrong.
PLAYING_AFTER_SECONDS = 60

#: The statuses a card shows a badge for. None for "no status" or Want to
#: play, so a library nobody sorted looks as it always did.
BADGED = (PLAYING, BEATEN, COMPLETED, MASTERED, DROPPED)

#: The "Status" sort: what is in progress first, then the backlog, the games
#: with no status, the finished ones and last the dropped ones.
SORT_ORDER = (PLAYING, WANT_TO_PLAY, "", BEATEN, COMPLETED, MASTERED, DROPPED)

#: Each status's icon: the card's badge and the menus.
ICONS = {
    WANT_TO_PLAY: "user-bookmarks-symbolic",
    PLAYING: "input-gaming-symbolic",
    BEATEN: "emoji-flags-symbolic",
    COMPLETED: "emblem-ok-symbolic",
    MASTERED: "openemux-trophy-symbolic",
    DROPPED: "list-remove-symbolic",
}


def clean(value):
    """``value`` as a status: one of :data:`STATUSES`, or ""."""
    text = str(value or "").strip().lower()
    return text if text in STATUSES else ""


def label_key(status):
    """The string key of a status's name; "no status" for empty."""
    return f"play_status.{status}" if status in STATUSES else "play_status.none"


def award_status(kind):
    """The status a RetroAchievements award kind suggests, or ""."""
    return AWARD_STATUS.get(str(kind or ""), "")


def sort_key(status):
    """Where a status goes in the "Status" sort."""
    status = clean(status)
    return SORT_ORDER.index(status)


def session_counts(seconds):
    """Whether a session that ran ``seconds`` makes a game Playing."""
    try:
        return float(seconds or 0) >= PLAYING_AFTER_SECONDS
    except (TypeError, ValueError):
        return False


def _rank(status):
    return PROGRESS.index(status) if status in PROGRESS else -1


def may_suggest(current, by, suggested):
    """Whether a suggestion of ``suggested`` may replace ``current``.

    ``by`` is who set ``current``. An empty status takes any suggestion; one
    set by a suggestion takes a later one; one the user chose takes none.
    """
    if suggested not in PROGRESS:
        return False
    if not current:
        return True
    if by not in AUTOMATIC:
        return False
    return _rank(suggested) > _rank(current)


def offers(current, suggested):
    """Whether the details offer ``suggested`` over ``current``.

    True when RetroAchievements' award is ahead of the status the game has:
    a different status that is not a later step of the progress.
    """
    if suggested not in PROGRESS or suggested == current:
        return False
    return _rank(current) < _rank(suggested)
