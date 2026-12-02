"""Reading metadata out of file names (issue 1029).

The bulk editor's "From file name" helper, the classic of music taggers:
``%title% (%region%) (%version%)`` against ``Contra (USA) (Rev 1)`` gives the
region and the version. One direction only: file name to fields, never back.

A pattern is text with ``%field%`` tokens. The text between them must appear
as written; each token takes the shortest run of characters that lets the
rest match, and the whole name must match. ``%title%`` and ``%any%`` take
their part of the name and throw it away: the title is the file name itself,
and ``%any%`` skips what the user does not care about.
"""

import re

from openemux.core.game_metadata import BULK_FIELDS, clean_value

#: Tokens that match but are not stored.
DISCARDED_TOKENS = ("title", "any")

#: Every token a pattern may use, in the order the hint lists them.
TOKENS = DISCARDED_TOKENS + BULK_FIELDS

_TOKEN = re.compile(r"%([A-Za-z_]+)%")

#: Why a pattern was refused.
ERROR_EMPTY = "empty"
ERROR_UNKNOWN = "unknown"


class PatternError(ValueError):
    """A pattern that cannot be used: ``kind`` is ``ERROR_*``, ``token`` the
    offending ``%name%`` for an unknown one."""

    def __init__(self, kind, token=""):
        super().__init__(f"{kind}: {token}" if token else kind)
        self.kind = kind
        self.token = token


class FilenamePattern:
    def __init__(self, text, regex, groups):
        self.text = text
        self._regex = regex
        #: The token of each group of ``regex``, in order.
        self._groups = groups
        #: The stored fields, in the order the pattern first names them.
        self.fields = list(dict.fromkeys(g for g in groups if g not in DISCARDED_TOKENS))

    def extract(self, stem):
        """``{field: value}`` read from ``stem`` (a file name without its
        extension), empty values dropped; None when the name does not match."""
        match = self._regex.fullmatch(stem or "")
        if match is None:
            return None
        values = {}
        for index, field in enumerate(self._groups):
            if field in DISCARDED_TOKENS:
                continue
            value = clean_value(field, match.group(index + 1))
            if value:
                values[field] = value
        return values


def compile_pattern(text):
    """A :class:`FilenamePattern` for ``text``, or :class:`PatternError`.

    A pattern needs at least one token that stores something; a token that
    is not a field is refused rather than taken as literal text, since it is
    almost always a typo.
    """
    text = (text or "").strip()
    parts = []
    groups = []
    position = 0
    for match in _TOKEN.finditer(text):
        name = match.group(1).lower()
        if name not in TOKENS:
            raise PatternError(ERROR_UNKNOWN, match.group(0))
        parts.append(re.escape(text[position:match.start()]))
        parts.append("(.*?)")
        groups.append(name)
        position = match.end()
    parts.append(re.escape(text[position:]))
    pattern = FilenamePattern(text, re.compile("".join(parts), re.DOTALL), groups)
    if not pattern.fields:
        raise PatternError(ERROR_EMPTY)
    return pattern
