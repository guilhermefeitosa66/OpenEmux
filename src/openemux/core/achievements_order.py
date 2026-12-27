"""The order of a game's achievements, and how rare each one is (issue 1380).

RetroAchievements sends a game's list in the set author's order. The full
list ("See All" in Game details) shows it, by default, the way the badge row
does: the user's unlocks first, newest first, then the locked ones in set
order. "Set Order" keeps RetroAchievements' order, and "Rarest First" puts the
achievements the fewest players have on top.

How rare an achievement is comes with the same answer as the list: how many
players unlocked it (``awarded_by``, ``awarded_by_hardcore``) and how many
played the game (``players``, ``players_hardcore``). A list cached before
1380 has none of these, so it has no rates until its next refresh.

An achievement fewer than ``RARE_BELOW_PERCENT`` percent of players have is
rare (issue 1480): its line says so, and its badge gets a ring once unlocked.
"""

#: Unlocked first, newest first, then locked in set order.
RECENT = "recent"
#: RetroAchievements' own order (``DisplayOrder``).
SET = "set"
#: The fewest players first.
RAREST = "rarest"

ORDERS = (RECENT, SET, RAREST)

#: Below this share of players, as the row shows it, an achievement is rare
#: (issue 1480). Steam's limit.
RARE_BELOW_PERCENT = 10
DEFAULT_ORDER = RECENT


def normalize_order(value):
    """One of ``ORDERS``; anything else is the default."""
    return value if value in ORDERS else DEFAULT_ORDER


def unlocked_at(item):
    """When ``item`` was unlocked (the hardcore date first), or None."""
    return item.get("earned_hardcore") or item.get("earned") or None


def unlock_rate(item, detail, hardcore=False):
    """The share of players (0 to 1) who unlocked ``item``, or None.

    ``hardcore`` counts hardcore unlocks among hardcore players, for someone
    who plays in hardcore; otherwise every unlock among every player. None
    when the list does not say (an older cache, or a game nobody played).
    """
    players = _count((detail or {}).get("players_hardcore" if hardcore else "players"))
    awarded = (item or {}).get("awarded_by_hardcore" if hardcore else "awarded_by")
    if not players or awarded is None:
        return None
    return min(1.0, _count(awarded) / players)


def rate_percent(rate):
    """``rate`` as the number a row shows: whole percent, one decimal under 1%.

    A rare achievement must not read "0%" when somebody has it, so anything
    above nothing is at least "0.1".
    """
    percent = rate * 100
    if percent == 0 or percent >= 1:
        return str(round(percent))
    return f"{max(percent, 0.1):.1f}"


def is_rare(rate):
    """Whether an achievement with ``rate`` (0 to 1, or None) is rare.

    It follows the number the row shows, so "10%" (9.6 rounded up) is not
    rare, and with no rate nothing is.
    """
    if rate is None:
        return False
    return float(rate_percent(rate)) < RARE_BELOW_PERCENT


def ordered(items, order, detail=None, hardcore=False):
    """``items`` (in set order, as the list comes) in the order ``order`` names.

    Sorts are stable, so ties keep the set's order.
    """
    items = list(items)
    order = normalize_order(order)
    if order == SET:
        return items
    if order == RAREST:

        def rarity(item):
            rate = unlock_rate(item, detail, hardcore)
            # No rate (an older cache) goes last, in set order.
            return (rate is None, rate or 0.0)

        return sorted(items, key=rarity)
    unlocked = [item for item in items if unlocked_at(item)]
    unlocked.sort(key=lambda item: str(unlocked_at(item)), reverse=True)
    return unlocked + [item for item in items if not unlocked_at(item)]


def _count(value):
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0
