"""The Trophy Case (issue 1476): the window's side of it.

What the page lists, whether its sidebar row and shelf card exist, and the
line under each card. The list is :func:`openemux.core.trophy_case.collect`'s,
fed by the play status in the metadata store and by the awards the
achievements cache already holds: nothing here asks the network, and nothing
writes a status.

Only games in the library are listed (a path that resolves to one of its
files), and never a hidden one (issue 1459).
"""

from openemux.core import trophy_case
from openemux.core.systems import get_system_display_name
from openemux.i18n.dates import full_date

#: The award kinds the case reads from the cache.
AWARD_KINDS = tuple(trophy_case.AWARD_TIERS)


class TrophyCase:
    """The window's Trophy Case: one per window."""

    def __init__(self, win):
        self.win = win
        #: ``path -> Trophy`` of the last :meth:`groups`, for the captions.
        self._by_path = {}

    # ----- what is in it --------------------------------------------------
    def _awards(self):
        """The awards the library shows, ``{path: (kind, date)}``: none while
        it does not show achievements (signed out, no key)."""
        achievements = self.win.achievements
        if not achievements.enabled():
            return {}
        return achievements.cache.awarded_paths(AWARD_KINDS)

    def _candidates(self, awards):
        store = self.win.game_metadata
        paths = set(store.status_paths(trophy_case.TIERS)) | set(awards)
        return self.win.hidden_games.listed_paths(sorted(paths))

    def groups(self):
        """``[(tier, [Trophy, ...]), ...]``, Mastered first, each newest
        first; a tier with no game is left out."""
        win = self.win
        awards = self._awards()
        roms = win.playlist_manager.entries_for_paths(self._candidates(awards))
        roms = win.hidden_games.listed(roms)
        store = win.game_metadata
        cache = win.achievements.cache
        found = trophy_case.collect(
            roms,
            lambda path: store.value(path, "status"),
            store.status_record,
            awards.get,
            cache.game_id_for,
        )
        self._by_path = {
            str(trophy.rom.get("path", "")): trophy for trophies in found.values() for trophy in trophies
        }
        return [(tier, found[tier]) for tier in trophy_case.TIERS if found[tier]]

    def entries(self):
        """Every game of the page, in its order."""
        return [trophy.rom for _tier, trophies in self.groups() for trophy in trophies]

    def has_trophies(self):
        """Whether the page has a game to list."""
        if not self.win.library_consoles:
            return False
        awards = self._awards()
        candidates = self._candidates(awards)
        if not candidates:
            return False
        # One at a time: resolving checks the file, and the first one there
        # is the answer.
        resolve = self.win.playlist_manager.entries_for_paths
        return any(resolve([path]) for path in candidates)

    def signature(self):
        """What the cards' lines were drawn from: a page whose games stay but
        whose dates or marks move is drawn again."""
        return tuple(
            (path, trophy.tier, trophy.retroachievements, trophy.date)
            for path, trophy in sorted(self._by_path.items())
        )

    # ----- the line under a card -------------------------------------------
    def _line(self, rom, mark_key):
        trophy = self._by_path.get(str(rom.get("path", "")))
        if trophy is None:
            return None
        t = self.win.t
        text = get_system_display_name(rom.get("console", ""))
        if trophy.date:
            text = t("trophies.caption", console=text, date=full_date(t, trophy.date))
        return t(mark_key, caption=text) if trophy.retroachievements else text

    def caption(self, rom):
        """``"Super Nintendo · 3 December 2026"``, with `` · RA`` for an award
        from RetroAchievements; None for a game not in the case."""
        return self._line(rom, "trophies.caption.ra")

    def accessible_caption(self, rom):
        """The caption as a screen reader says it: "RA" in full."""
        return self._line(rom, "trophies.a11y.ra")
