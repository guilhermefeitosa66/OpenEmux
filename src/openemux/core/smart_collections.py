"""Smart playlists: collections defined by rules that keep themselves up to date
(issue 1170).

A smart playlist holds no list of games. It holds a definition -- match all or
any of a few rules, and an optional limit -- and its games are whichever games
of the library match it right now. Every rule reads data OpenEmux already
keeps: the ROM entry, the game metadata, the play history, the favorites, the
save states, the artwork, the RetroAchievements cache, the per-game core and
the hand-made playlists.

A definition is plain data, the same dict the rules file holds::

    {"match": "all",
     "rules": [{"field": "console", "op": "any_of", "value": ["SFC"]},
               {"field": "play_count", "op": "is", "value": 0}],
     "limit": {"count": 25, "by": "last_played_desc"}}

Adding a field (play status, issue 1171) is one entry in ``FIELDS`` and one
reader in ``_READERS``; the operators come from its kind, and the editor, the
storage and the MCP schema all read ``FIELDS``.

Pure and widget-free: one test file, the repo's core-module convention.
"""

import math
import random
import re
import time
from collections import Counter, namedtuple

from openemux.core.game_metadata import is_rom_hack
from openemux.core.library_facets import HAS_STATE, MISSING_ARTWORK, RomFacts
from openemux.core.library_search import fold
from openemux.core.systems import resolve_system_id

# -- the definition -----------------------------------------------------------
MATCH_ALL = "all"
MATCH_ANY = "any"
MATCHES = (MATCH_ALL, MATCH_ANY)

#: How many games a limit may keep, at most.
MAX_LIMIT = 10000

#: The orders a limit picks its games by.
LIMIT_LAST_PLAYED_DESC = "last_played_desc"
LIMIT_LAST_PLAYED_ASC = "last_played_asc"
LIMIT_PLAY_COUNT_DESC = "play_count_desc"
LIMIT_RATING_DESC = "rating_desc"
LIMIT_ADDED_DESC = "added_desc"
LIMIT_RANDOM = "random"
LIMIT_ORDERS = (
    LIMIT_LAST_PLAYED_DESC,
    LIMIT_LAST_PLAYED_ASC,
    LIMIT_PLAY_COUNT_DESC,
    LIMIT_RATING_DESC,
    LIMIT_ADDED_DESC,
    LIMIT_RANDOM,
)

# -- kinds and operators -------------------------------------------------------
TEXT = "text"
NUMBER = "number"
DATE = "date"
BOOL = "bool"
CHOICE = "choice"

CONTAINS = "contains"
NOT_CONTAINS = "not_contains"
IS = "is"
IS_NOT = "is_not"
EMPTY = "empty"
NOT_EMPTY = "not_empty"
AT_LEAST = "at_least"
AT_MOST = "at_most"
BETWEEN = "between"
IN_LAST = "in_last"
NOT_IN_LAST = "not_in_last"
BEFORE = "before"
AFTER = "after"
NEVER = "never"
YES = "yes"
NO = "no"
ANY_OF = "any_of"
NONE_OF = "none_of"

#: Every operator a kind offers, in menu order. ``NEVER`` is only offered by
#: a date that can be missing (see ``Field.optional``), and ``EMPTY`` /
#: ``NOT_EMPTY`` only by a number that can be.
KIND_OPS = {
    TEXT: (CONTAINS, NOT_CONTAINS, IS, IS_NOT, EMPTY, NOT_EMPTY),
    NUMBER: (IS, IS_NOT, AT_LEAST, AT_MOST, BETWEEN, EMPTY, NOT_EMPTY),
    DATE: (IN_LAST, NOT_IN_LAST, BEFORE, AFTER, NEVER),
    BOOL: (YES, NO),
    CHOICE: (ANY_OF, NONE_OF),
}

#: Operators that take no value.
VALUELESS_OPS = (EMPTY, NOT_EMPTY, NEVER, YES, NO)

#: What ``in_last`` counts in, and how many days each is.
UNITS = ("days", "weeks", "months")
UNIT_DAYS = {"days": 1, "weeks": 7, "months": 30}

DAY_SECONDS = 86400

#: What a field needs to be offered. ``ACHIEVEMENTS``: the library shows
#: RetroAchievements (signed in, with a key).
ACHIEVEMENTS = "achievements"

#: ``optional``: the value can be missing (a metadata field nobody filled in, a
#: game never played), so the "is empty" / "never" operators make sense.
Field = namedtuple("Field", "id kind optional requires")

FIELDS = (
    Field("console", CHOICE, False, None),
    Field("title", TEXT, False, None),
    Field("genre", TEXT, True, None),
    Field("series", TEXT, True, None),
    Field("developer", TEXT, True, None),
    Field("publisher", TEXT, True, None),
    Field("region", TEXT, True, None),
    Field("languages", TEXT, True, None),
    Field("players", NUMBER, True, None),
    Field("year", NUMBER, True, None),
    Field("rating", NUMBER, True, None),
    Field("rom_hack", BOOL, False, None),
    Field("favorite", BOOL, False, None),
    Field("collection", CHOICE, False, None),
    Field("play_count", NUMBER, False, None),
    Field("play_time", NUMBER, False, None),
    Field("last_played", DATE, True, None),
    Field("date_added", DATE, False, None),
    Field("has_state", BOOL, False, None),
    Field("missing_artwork", BOOL, False, None),
    Field("has_achievements", BOOL, False, ACHIEVEMENTS),
    Field("achievement_progress", NUMBER, True, ACHIEVEMENTS),
    Field("core", CHOICE, False, None),
    Field("dump", CHOICE, False, None),
)

#: The values of the "dump" field (issue 1272): the dump check's answer. A
#: game not read yet, or with no list to compare with, is ``not_checked``.
DUMP_VERIFIED = "verified"
DUMP_UNKNOWN = "unknown"
DUMP_NOT_CHECKED = "not_checked"
DUMP_VALUES = (DUMP_VERIFIED, DUMP_UNKNOWN, DUMP_NOT_CHECKED)

FIELDS_BY_ID = {field.id: field for field in FIELDS}

#: The metadata fields read as text, straight from the store.
_METADATA_TEXT = ("genre", "series", "developer", "publisher", "region", "languages")

_INT_RE = re.compile(r"\d+")
_YEAR_RE = re.compile(r"\d{4}")
_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")


def field_ops(field_id):
    """The operators ``field_id`` offers, in menu order; () for an unknown one."""
    field = FIELDS_BY_ID.get(field_id)
    if field is None:
        return ()
    ops = KIND_OPS[field.kind]
    if not field.optional:
        ops = tuple(op for op in ops if op not in (EMPTY, NOT_EMPTY, NEVER))
    return ops


def available_fields(achievements=False):
    """The fields the editor offers, given what the library knows."""
    return tuple(field for field in FIELDS if field.requires != ACHIEVEMENTS or achievements)


def parse_date(text):
    """Local midnight of a ``YYYY-MM-DD`` date, as epoch seconds; None if not one."""
    found = _DATE_RE.match(str(text or "").strip())
    if not found:
        return None
    year, month, day = (int(part) for part in found.groups())
    try:
        return time.mktime((year, month, day, 0, 0, 0, 0, 0, -1))
    except (OverflowError, ValueError):
        return None


def players_number(text):
    """The most players a ``players`` text allows: ``"1-4"`` -> 4; None for none."""
    try:
        numbers = [int(part) for part in _INT_RE.findall(str(text or ""))]
    except ValueError:
        # More digits than Python turns into a number (issue 1490).
        return None
    return _number(max(numbers)) if numbers else None


def release_year(text):
    """The first four-digit year in a ``release_date`` text; None for none."""
    found = _YEAR_RE.search(str(text or ""))
    return float(found.group()) if found else None


def _number(value):
    """``value`` as a finite float; None for anything else (NaN and infinity too)."""
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


# -- the facts ---------------------------------------------------------------------
class SmartFacts:
    """What the rules read about the library, gathered once per evaluation.

    Every source is optional, so a test (or a caller that does not have one)
    passes only what it needs; a missing source reads as "nothing known".

    ``favorites``: the favorite paths. ``states_dir_for(console)`` and
    ``has_artwork(rom)``: as for the Big Picture chips (``RomFacts``), which
    this reuses so both read save states and artwork the same way.
    ``history``: an object with ``last_played``, ``play_count`` and
    ``play_seconds`` (the ``PlayHistory``). ``metadata``: an object with
    ``get(path)`` and ``value(path, field)`` (the game metadata store).
    ``achievement_progress(path)``: a progress with ``total``, ``awarded`` and
    ``awarded_hardcore``, or None; None for the whole source while the library
    does not show achievements. ``core_for(path)``: the game's own core, ""
    for the console's. ``collections``: ``{slug: paths}`` of the hand-made
    playlists. ``dump_status(path)``: the dump check's answer, one of
    :data:`DUMP_VALUES` (all ``not_checked`` without it). ``now``: epoch
    seconds the date rules count back from.
    """

    def __init__(
        self,
        favorites=(),
        states_dir_for=None,
        has_artwork=None,
        history=None,
        metadata=None,
        achievement_progress=None,
        core_for=None,
        collections=None,
        dump_status=None,
        now=None,
    ):
        self.chips = RomFacts(
            favorites,
            states_dir_for or (lambda _console: None),
            has_artwork or (lambda _rom: True),
            lambda _path: 0.0,
        )
        self.favorites = self.chips.favorites
        self.history = history
        self.metadata = metadata
        self.achievement_progress = achievement_progress
        self.core_for = core_for or (lambda _path: "")
        self.dump_status = dump_status or (lambda _path: DUMP_NOT_CHECKED)
        self.collections = {
            str(slug): frozenset(str(path) for path in paths)
            for slug, paths in (collections or {}).items()
        }
        self.now = time.time() if now is None else float(now)
        self._folded = {}

    def requirement_met(self, requires):
        if requires == ACHIEVEMENTS:
            return self.achievement_progress is not None
        return True

    def meta(self, path, field):
        if self.metadata is None:
            return ""
        return self.metadata.value(path, field) or ""

    def folded(self, path, field, text):
        """``text`` folded for comparison, once per game and field."""
        key = (path, field)
        if key not in self._folded:
            self._folded[key] = fold(text).strip()
        return self._folded[key]

    def last_played(self, path):
        return self.history.last_played(path) if self.history is not None else 0.0

    def play_count(self, path):
        return self.history.play_count(path) if self.history is not None else 0

    def play_seconds(self, path):
        return self.history.play_seconds(path) if self.history is not None else 0.0

    def collections_of(self, path):
        return frozenset(slug for slug, paths in self.collections.items() if path in paths)


def _read_title(rom, path, facts):
    return facts.folded(path, "title", facts.meta(path, "title") or rom.get("name", ""))


def _read_metadata_text(field_id):
    def read(_rom, path, facts):
        return facts.folded(path, field_id, facts.meta(path, field_id))

    return read


def _read_progress(_rom, path, facts):
    progress = facts.achievement_progress(path)
    if progress is None or not progress.total:
        return None
    awarded = max(progress.awarded, progress.awarded_hardcore)
    return round(100.0 * awarded / progress.total)


def _read_last_played(_rom, path, facts):
    stamp = facts.last_played(path)
    return stamp or None


def _read_added(rom, _path, _facts):
    return _number(rom.get("added")) or None


def _read_rom_hack(_rom, path, facts):
    if facts.metadata is None:
        return False
    return is_rom_hack(facts.metadata.get(path))


#: How each field reads a game: ``read(rom, path, facts)``. Text comes back
#: folded ("" when empty), numbers and dates as floats (None when missing),
#: yes/no as a bool, a choice as a string or a frozenset of strings.
_READERS = {
    "console": lambda rom, _path, _facts: str(rom.get("console", "")),
    "title": _read_title,
    **{field_id: _read_metadata_text(field_id) for field_id in _METADATA_TEXT},
    "players": lambda _rom, path, facts: players_number(facts.meta(path, "players")),
    "year": lambda _rom, path, facts: release_year(facts.meta(path, "release_date")),
    "rating": lambda _rom, path, facts: _number(facts.meta(path, "rating")),
    "rom_hack": _read_rom_hack,
    "favorite": lambda _rom, path, facts: path in facts.favorites,
    "collection": lambda _rom, path, facts: facts.collections_of(path),
    "play_count": lambda _rom, path, facts: float(facts.play_count(path)),
    "play_time": lambda _rom, path, facts: facts.play_seconds(path) / 60.0,
    "last_played": _read_last_played,
    "date_added": _read_added,
    "has_state": lambda rom, _path, facts: facts.chips.has(rom, HAS_STATE),
    "missing_artwork": lambda rom, _path, facts: facts.chips.has(rom, MISSING_ARTWORK),
    "has_achievements": lambda _rom, path, facts: facts.achievement_progress(path) is not None,
    "achievement_progress": _read_progress,
    "core": lambda _rom, path, facts: str(facts.core_for(path) or ""),
    "dump": lambda _rom, path, facts: str(facts.dump_status(path) or DUMP_NOT_CHECKED),
}


# -- parsing and validating ------------------------------------------------------
def _clean_value(field, op, value, unit=None):
    """The value a complete rule holds for ``op``, or None if it holds none."""
    if op in VALUELESS_OPS:
        return True
    kind = field.kind
    if kind == TEXT:
        text = str(value).strip() if isinstance(value, (str, int, float)) else ""
        return text if text else None
    if kind == NUMBER:
        if op == BETWEEN:
            if not isinstance(value, (list, tuple)) or len(value) != 2:
                return None
            low, high = (_number(part) for part in value)
            if low is None or high is None:
                return None
            return [min(low, high), max(low, high)]
        return _number(value)
    if kind == DATE:
        if op in (IN_LAST, NOT_IN_LAST):
            amount = _number(value)
            if amount is None or amount < 0 or unit not in UNITS:
                return None
            return amount
        return value if parse_date(value) is not None else None
    if kind == CHOICE:
        if not isinstance(value, (list, tuple)):
            return None
        values = [str(part) for part in value if isinstance(part, (str, int))]
        if field.id == "console":
            # ROMs carry canonical ids: "SNES" or "snes" is "SFC" (issue 1170).
            values = list(dict.fromkeys(resolve_system_id(part) for part in values))
        elif field.id == "dump":
            values = [part for part in values if part in DUMP_VALUES]
        return values or None
    return None  # pragma: no cover - every kind is handled above


def rule_status(rule):
    """``"ok"``, ``"incomplete"`` (a known field missing its value) or ``"unknown"``.

    An unknown rule names a field or an operator this version does not know:
    a rules file written by a newer OpenEmux. It never matches, and it is kept
    as it is so saving here does not lose it.
    """
    if not isinstance(rule, dict):
        return "unknown"
    field = FIELDS_BY_ID.get(rule.get("field"))
    if field is None or rule.get("op") not in field_ops(field.id):
        return "unknown"
    value = _clean_value(field, rule["op"], rule.get("value"), rule.get("unit"))
    return "ok" if value is not None else "incomplete"


def clean_rule(rule):
    """A complete rule in its stored form, or ``rule`` itself when it is unknown.

    Returns None for an incomplete one.
    """
    status = rule_status(rule)
    if status == "unknown":
        return rule
    if status == "incomplete":
        return None
    field = FIELDS_BY_ID[rule["field"]]
    op = rule["op"]
    cleaned = {"field": field.id, "op": op}
    if op in VALUELESS_OPS:
        return cleaned
    value = _clean_value(field, op, rule.get("value"), rule.get("unit"))
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, list) and field.kind == NUMBER:
        value = [int(part) if part.is_integer() else part for part in value]
    cleaned["value"] = value
    if field.kind == DATE and op in (IN_LAST, NOT_IN_LAST):
        cleaned["unit"] = rule["unit"]
    return cleaned


def clean_limit(limit):
    """``{"count", "by"}`` for a usable limit, else None."""
    if not isinstance(limit, dict):
        return None
    count = _number(limit.get("count"))
    by = limit.get("by")
    if count is None or count < 1 or by not in LIMIT_ORDERS:
        return None
    return {"count": int(min(count, MAX_LIMIT)), "by": by}


def parse_definition(raw):
    """A definition from a rules file or a caller, tolerant of anything.

    The match defaults to "all"; rules that are not dicts are dropped,
    incomplete ones too (the editor never saves one), unknown ones kept.
    """
    raw = raw if isinstance(raw, dict) else {}
    match = raw.get("match") if raw.get("match") in MATCHES else MATCH_ALL
    rules = raw.get("rules") if isinstance(raw.get("rules"), list) else []
    cleaned = []
    for rule in rules:
        if not isinstance(rule, dict):
            continue
        kept = clean_rule(rule)
        if kept is not None:
            cleaned.append(kept)
    definition = {"match": match, "rules": cleaned}
    limit = clean_limit(raw.get("limit"))
    if limit is not None:
        definition["limit"] = limit
    return definition


def is_savable(definition):
    """Whether the editor may save it: at least one complete rule, none half-made."""
    rules = (definition or {}).get("rules") or []
    statuses = [rule_status(rule) for rule in rules]
    return "ok" in statuses and "incomplete" not in statuses


# -- matching ---------------------------------------------------------------------
def _match_text(op, value, wanted):
    if op == EMPTY:
        return not value
    if op == NOT_EMPTY:
        return bool(value)
    if not value:
        return False
    if op == CONTAINS:
        return wanted in value
    if op == NOT_CONTAINS:
        return wanted not in value
    if op == IS:
        return value == wanted
    return value != wanted  # IS_NOT


def _match_number(op, value, wanted):
    if op == EMPTY:
        return value is None
    if op == NOT_EMPTY:
        return value is not None
    if value is None:
        return False
    if op == BETWEEN:
        return wanted[0] <= value <= wanted[1]
    wanted = float(wanted)
    if op == IS:
        return value == wanted
    if op == IS_NOT:
        return value != wanted
    if op == AT_LEAST:
        return value >= wanted
    return value <= wanted  # AT_MOST


def _match_date(op, value, rule, now):
    if op == NEVER:
        return not value
    if op in (IN_LAST, NOT_IN_LAST):
        cutoff = now - float(rule["value"]) * UNIT_DAYS[rule["unit"]] * DAY_SECONDS
        if op == IN_LAST:
            return bool(value) and value >= cutoff
        # "Not played in the last six months" is true of a game never played.
        return not value or value < cutoff
    if not value:
        return False
    day = parse_date(rule["value"])
    if op == BEFORE:
        return value < day
    return value >= day + DAY_SECONDS  # AFTER: from the next day on


def _match_choice(op, value, wanted):
    wanted = set(wanted)
    found = bool(value & wanted) if isinstance(value, frozenset) else value in wanted
    return found if op == ANY_OF else not found


def _compile_rule(rule):
    """``check(rom, path, facts)`` for one rule; one that never matches if it is
    unknown or incomplete."""
    rule = clean_rule(rule)
    if rule is None or rule_status(rule) != "ok":
        return lambda _rom, _path, _facts: False
    field = FIELDS_BY_ID[rule["field"]]
    read = _READERS[field.id]
    op = rule["op"]
    wanted = rule.get("value")

    if field.kind == TEXT:
        folded = fold(wanted).strip() if isinstance(wanted, str) else ""

        def compare(value, _facts):
            return _match_text(op, value, folded)
    elif field.kind == NUMBER:
        def compare(value, _facts):
            return _match_number(op, value, wanted)
    elif field.kind == DATE:
        def compare(value, facts):
            return _match_date(op, value, rule, facts.now)
    elif field.kind == BOOL:
        def compare(value, _facts):
            return bool(value) == (op == YES)
    else:
        def compare(value, _facts):
            return _match_choice(op, value, wanted)

    def check(rom, path, facts):
        if not facts.requirement_met(field.requires):
            return False
        return compare(read(rom, path, facts), facts)

    return check


def matches_rule(rom, rule, facts):
    """Whether ``rom`` meets one rule. Unknown or incomplete rules never match."""
    return _compile_rule(rule)(rom, str(rom.get("path", "")), facts)


def _compile(definition):
    """``test(rom, facts)`` for a whole definition. No rules: nothing matches."""
    definition = definition or {}
    checks = [_compile_rule(rule) for rule in definition.get("rules") or []]
    if not checks:
        return lambda _rom, _facts: False
    combine = all if definition.get("match", MATCH_ALL) == MATCH_ALL else any

    def test(rom, facts):
        path = str(rom.get("path", ""))
        return combine(check(rom, path, facts) for check in checks)

    return test


def matches(rom, definition, facts):
    """Whether ``rom`` is in the smart playlist. No rules: nothing is."""
    return _compile(definition)(rom, facts)


def _limit_key(by, facts):
    if by == LIMIT_LAST_PLAYED_DESC:
        return lambda rom: -facts.last_played(str(rom.get("path", "")))
    if by == LIMIT_LAST_PLAYED_ASC:
        return lambda rom: facts.last_played(str(rom.get("path", "")))
    if by == LIMIT_PLAY_COUNT_DESC:
        return lambda rom: -facts.play_count(str(rom.get("path", "")))
    if by == LIMIT_RATING_DESC:
        return lambda rom: -(_number(facts.meta(str(rom.get("path", "")), "rating")) or 0.0)
    return lambda rom: -(_number(rom.get("added")) or 0.0)  # LIMIT_ADDED_DESC


def evaluate(roms, definition, facts, seed=""):
    """The games of ``roms`` in the smart playlist, in library order.

    With a limit, the first ``count`` by its order are kept; "random" picks
    the same games all day (seeded by ``seed`` and the date), so a page that
    refreshes after every game does not reshuffle under the user.
    """
    definition = parse_definition(definition)
    test = _compile(definition)
    matched = [rom for rom in roms if test(rom, facts)]
    limit = definition.get("limit")
    if limit is None or len(matched) <= limit["count"]:
        return matched
    if limit["by"] == LIMIT_RANDOM:
        # The local date, so the pick changes at the user's midnight, not UTC's.
        day = "%04d-%02d-%02d" % time.localtime(facts.now)[:3]
        kept = random.Random(f"{seed}:{day}").sample(range(len(matched)), limit["count"])
    else:
        key = _limit_key(limit["by"], facts)
        order = sorted(range(len(matched)), key=lambda index: key(matched[index]))
        kept = order[: limit["count"]]
    return [matched[index] for index in sorted(kept)]


# -- templates --------------------------------------------------------------------
Template = namedtuple("Template", "id definition requires")

TEMPLATE_GENRE = "genre"

TEMPLATES = (
    Template("never_played", {"match": MATCH_ALL, "rules": [
        {"field": "play_count", "op": IS, "value": 0},
    ]}, None),
    Template("recently_added", {"match": MATCH_ALL, "rules": [
        {"field": "date_added", "op": IN_LAST, "value": 30, "unit": "days"},
    ]}, None),
    Template("two_players", {"match": MATCH_ALL, "rules": [
        {"field": "players", "op": AT_LEAST, "value": 2},
    ]}, None),
    Template("has_achievements", {"match": MATCH_ALL, "rules": [
        {"field": "has_achievements", "op": YES},
    ]}, ACHIEVEMENTS),
    Template("highly_rated", {"match": MATCH_ALL, "rules": [
        {"field": "rating", "op": AT_LEAST, "value": 4},
    ]}, None),
    Template("forgotten_favorites", {"match": MATCH_ALL, "rules": [
        {"field": "favorite", "op": YES},
        {"field": "last_played", "op": NOT_IN_LAST, "value": 6, "unit": "months"},
    ]}, None),
    Template("most_played", {"match": MATCH_ALL, "rules": [
        {"field": "play_count", "op": AT_LEAST, "value": 1},
    ], "limit": {"count": 25, "by": LIMIT_PLAY_COUNT_DESC}}, None),
    Template("rom_hacks", {"match": MATCH_ALL, "rules": [
        {"field": "rom_hack", "op": YES},
    ]}, None),
    Template(TEMPLATE_GENRE, {"match": MATCH_ALL, "rules": [
        {"field": "genre", "op": IS, "value": ""},
    ]}, None),
)

TEMPLATES_BY_ID = {template.id: template for template in TEMPLATES}


def available_templates(achievements=False):
    """The templates the editor offers, given what the library knows."""
    return tuple(t for t in TEMPLATES if t.requires != ACHIEVEMENTS or achievements)


def template_definition(template_id, genre=""):
    """A fresh copy of a template's definition; the genre one gets ``genre``."""
    template = TEMPLATES_BY_ID[template_id]
    definition = {
        "match": template.definition["match"],
        "rules": [dict(rule) for rule in template.definition["rules"]],
    }
    if "limit" in template.definition:
        definition["limit"] = dict(template.definition["limit"])
    if template_id == TEMPLATE_GENRE:
        definition["rules"][0]["value"] = str(genre or "")
    return definition


def genres(roms, metadata):
    """``[(genre, count)]`` of the library, most games first.

    Spellings that differ only in case or accents count as one, under the
    spelling most games use.
    """
    if metadata is None:
        return []
    counts = Counter()
    spellings = {}
    for rom in roms:
        text = str(metadata.value(str(rom.get("path", "")), "genre") or "").strip()
        if not text:
            continue
        key = fold(text)
        counts[key] += 1
        spellings.setdefault(key, Counter())[text] += 1
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return [(spellings[key].most_common(1)[0][0], count) for key, count in ordered]


__all__ = [
    "FIELDS",
    "FIELDS_BY_ID",
    "LIMIT_ORDERS",
    "MATCHES",
    "SmartFacts",
    "TEMPLATES",
    "available_fields",
    "available_templates",
    "clean_limit",
    "clean_rule",
    "evaluate",
    "field_ops",
    "genres",
    "is_savable",
    "matches",
    "matches_rule",
    "parse_definition",
    "rule_status",
    "template_definition",
]
