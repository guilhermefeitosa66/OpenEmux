"""Which RetroAchievements game is a file it does not recognize? (issue 1172)

RetroAchievements knows a game by the hash of one of its supported versions.
Another dump of the same game hashes differently, so the cache has no game id
for it. The details still want to say "this version has no achievements;
these versions do", so they need a good guess at the game. This module makes
it from names alone:

* :func:`candidates` compares the game's name with the titles of the
  console's games (the list the library already keeps), cleaned the way
  cover sync cleans names: no ``(...)`` or ``[...]`` tags, no accents, no
  punctuation, ", The" moved to the front;
* :func:`search` is "Find the game...": the titles holding every word typed;
* :func:`rank_versions` puts the supported version closest to the user's
  file first: same region, then the most tags in common.

Widget-free and network-free, one test file: the repo's core-module convention.
"""

import re
import unicodedata

#: Whether the details guess the game from its name. Off, only "Find the
#: game..." links an unrecognized file to a game.
MATCH_BY_TITLE = True

#: RetroAchievements' title tags (``~Hack~ Title``), and the words in a file
#: name that mean the same thing. A tagged title only matches a file that
#: says so too: a plain "Super Mario World" is not "~Hack~ Super Mario World".
TITLE_TAGS = {
    "hack": ("hack",),
    "homebrew": ("homebrew",),
    "prototype": ("prototype", "proto", "beta"),
    "unlicensed": ("unlicensed", "unl"),
    "demo": ("demo", "sample"),
    "test kit": ("test",),
}

#: Region words in No-Intro and Redump names, for :func:`rank_versions`.
REGIONS = frozenset(
    {
        "usa", "europe", "japan", "world", "australia", "brazil", "canada", "china",
        "france", "germany", "italy", "korea", "netherlands", "spain", "sweden",
        "taiwan", "uk", "asia", "scandinavia", "russia", "hong kong",
        "u", "e", "j", "ue", "ju", "eu",
    }
)

#: The most results "Find the game..." lists.
SEARCH_LIMIT = 50

_TAG_GROUP = re.compile(r"[\(\[][^\)\]]*[\)\]]")
_RA_TAG = re.compile(r"^\s*~([^~]+)~\s*")
_SUBSET = re.compile(r"\[\s*subset\b", re.IGNORECASE)
_NOT_WORD = re.compile(r"[^0-9a-z]+")


def _strip_accents(value):
    decomposed = unicodedata.normalize("NFKD", value)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def clean_title(name):
    """A name reduced to what two spellings of a title share.

    ``"Legend of Zelda, The - A Link to the Past (USA) [!]"`` and
    ``"The Legend of Zelda: A Link to the Past"`` both give
    ``"the legend of zelda a link to the past"``.
    """
    text = _TAG_GROUP.sub(" ", str(name or ""))
    text = re.sub(r"\s+", " ", text.replace("_", " ")).strip()
    # "Legend of Zelda, The - A Link..." and "Legend of Zelda, The".
    match = re.match(r"^(.*?),\s*the\b(.*)$", text, flags=re.IGNORECASE)
    if match:
        text = f"The {match.group(1)}{match.group(2)}"
    text = _strip_accents(text).lower()
    return _NOT_WORD.sub(" ", text).strip()


def plain_title(name):
    """A name without its ``(...)``/``[...]`` tags, as typed in a search."""
    text = _TAG_GROUP.sub(" ", str(name or "")).replace("_", " ")
    return re.sub(r"\s+", " ", text).strip()


def _title_parts(title):
    """``(tag, [cleaned names])`` of a RetroAchievements title.

    ``tag`` is the ``~Hack~``-style tag, lowercased, or "". A title naming
    several versions (``"Pokémon Red Version | Pokémon Blue Version"``)
    gives one name per version. A subset (``[Subset - Bonus]``) gives none:
    it is never the game itself.
    """
    title = str(title or "")
    if _SUBSET.search(title):
        return "", []
    tag = ""
    match = _RA_TAG.match(title)
    if match:
        tag = match.group(1).strip().lower()
        title = title[match.end():]
    names = [clean_title(part) for part in title.split("|")]
    return tag, [name for name in names if name]


def _file_says(raw_name, tag):
    """Whether a file name carries a RetroAchievements title tag."""
    words = set(_NOT_WORD.split(_strip_accents(str(raw_name or "")).lower()))
    return any(word in words for word in TITLE_TAGS.get(tag, (tag,)))


def candidates(names, titles):
    """The ids of the games ``names`` may be, best name first.

    ``names`` are tried in order (the game's title, then its file name); the
    first that matches anything wins. ``titles`` is ``{game_id: title}``.
    Returns a sorted list: one id is a match, several are for the user to
    pick from, none is "not recognized".
    """
    if not MATCH_BY_TITLE:
        return []
    table = {}
    for game_id, title in titles.items():
        tag, parts = _title_parts(title)
        for part in parts:
            table.setdefault(part, []).append((tag, int(game_id)))
    for raw in names:
        cleaned = clean_title(raw)
        if not cleaned:
            continue
        found = sorted(
            {game_id for tag, game_id in table.get(cleaned, ()) if not tag or _file_says(raw, tag)}
        )
        if found:
            return found
    return []


def search(titles, query, limit=SEARCH_LIMIT):
    """``[(game_id, title)]`` holding every word of ``query``, by title.

    Tagged titles (hacks, subsets) are found too: the user picks on purpose.
    An empty query lists the first titles.
    """
    words = clean_title(query).split()
    found = []
    for game_id, title in titles.items():
        haystack = clean_title(_RA_TAG.sub(lambda m: f"{m.group(1)} ", str(title)))
        if all(word in haystack for word in words):
            found.append((int(game_id), str(title)))
    found.sort(key=lambda item: (clean_title(item[1]), item[0]))
    return found[: max(0, int(limit))]


def file_tags(name):
    """The lowercased tags of a No-Intro or Redump name.

    ``"Sonic (USA, Europe) (Rev 1) [!]"`` gives
    ``{"usa", "europe", "rev 1", "!"}``.
    """
    tags = set()
    for group in _TAG_GROUP.findall(str(name or "")):
        for part in group[1:-1].split(","):
            part = part.strip().lower()
            if part:
                tags.add(part)
    return tags


def rank_versions(file_name, versions):
    """``versions`` with the one closest to ``file_name`` first.

    Closest is the most regions in common, then the most tags in common,
    then the fewest tags that differ; ties keep RetroAchievements' name order.
    """
    mine = file_tags(file_name)

    def key(version):
        theirs = file_tags(version.get("name"))
        shared = mine & theirs
        return (
            -len(shared & REGIONS),
            -len(shared),
            len(mine ^ theirs),
            str(version.get("name") or "").lower(),
        )

    return sorted(versions, key=key)


def time_parts(seconds):
    """``("hours", n)`` for an hour and more, rounded; else ``("minutes", n)``.

    None for no time at all. A time is a median of many players, so the
    details round it: "5 h", "45 min".
    """
    try:
        seconds = int(seconds)
    except (TypeError, ValueError):
        return None
    if seconds <= 0:
        return None
    minutes = max(1, int(seconds / 60 + 0.5))
    # Rounded to minutes first: 59 min 50 s is "1 h", never "60 min".
    if minutes >= 60:
        return "hours", int(seconds / 3600 + 0.5)
    return "minutes", minutes
