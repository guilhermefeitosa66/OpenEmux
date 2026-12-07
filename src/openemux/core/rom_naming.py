"""A game's file name from its metadata, and its version from its file name.

Issue 1086 turned the direction around: the metadata is the source and the
file name can follow it, No-Intro style (``Title (Region) (Rev 1)``), with a
ROM hack's own version kept (``(v1.2)``) so it is not lost. The other way, a
version found in a hack's file name (``monomyth_v1_2``) belongs in Hack
version, not in the original game's Release > Version.

Pure functions: no file is touched here (``rom_actions.rename_rom`` does the
renaming, artwork, saves and all).
"""

import re

#: Longest name built, in UTF-8 bytes, without the extension: room for the
#: extension within the 255 bytes most file systems allow.
MAX_NAME_BYTES = 180

#: The fields a name is built from.
NAME_PARTS = ("title", "subtitle", "region", "version", "hack_version")

#: Characters no file name may hold on one of the systems OpenEmux runs on
#: (Windows forbids the most of them).
_FORBIDDEN = '/\\:*?"<>|'

#: A version tag in parentheses, No-Intro style: ``(Rev 1)``, ``(Rev A)``,
#: ``(v1.2)``, ``(Version 1.1)``.
_TAG_VERSION = re.compile(r"\((Rev [0-9A-Z]+|v\d+(?:[._]\d+)*[a-z]?|Version \d+(?:\.\d+)*)\)", re.IGNORECASE)
#: A bare version at the end of the name, as hacks are often named:
#: ``Monomyth v1.2``, ``monomyth_v1_2``, ``Monomyth-v1.2b``.
_TRAILING_VERSION = re.compile(r"[\s_-]+v(\d+(?:[._]\d+)*[a-z]?)$", re.IGNORECASE)
#: The tags a file name ends with: ``(USA)``, ``[!]``, ``(Hack)``...
_TRAILING_TAGS = re.compile(r"(\s*[\(\[][^\(\)\[\]]*[\)\]])+\s*$")
#: Tags that say a dump is a hack: ``(Hack)``, GoodTools' ``[h]``, ``[h1C]``.
_HACK_TAG = re.compile(r"\((?:[^()]*\b)?hack\b[^()]*\)|\[h\d*[A-Za-z]?\]", re.IGNORECASE)


def _plain_version(text):
    """``1_2`` -> ``1.2``: underscores stand for dots in a file name."""
    return text.replace("_", ".")


def version_from_file_name(stem):
    """The version a file name carries, or "".

    ``Contra (USA) (Rev 1)`` gives ``Rev 1``; ``Monomyth (v1.2)``,
    ``Monomyth v1.2`` and ``monomyth_v1_2`` give ``1.2``.
    """
    stem = (stem or "").strip()
    tag = _TAG_VERSION.search(stem)
    if tag:
        value = tag.group(1)
        if value[:1] in "vV" and value[1:2].isdigit():
            return _plain_version(value[1:])
        return value
    trailing = _TRAILING_VERSION.search(stem)
    return _plain_version(trailing.group(1)) if trailing else ""


def hack_version_from_file_name(stem):
    """The hack's own version a file name carries (``v1.2`` -> ``1.2``), or
    "": a ``(Rev 1)`` tag is the original game's revision, not the hack's."""
    stem = (stem or "").strip()
    for tag in _TAG_VERSION.finditer(stem):
        value = tag.group(1)
        if is_hack_version(value):
            return _plain_version(value.lstrip("vV"))
    trailing = _TRAILING_VERSION.search(stem)
    return _plain_version(trailing.group(1)) if trailing else ""


def has_hack_tag(stem):
    """Whether a file name marks itself as a hack: ``(Hack)``, ``[h1]``..."""
    return bool(_HACK_TAG.search(stem or ""))


def base_title(stem):
    """The title part of a file name: its trailing tags and version removed.

    ``Contra (USA) (Rev 1)`` -> ``Contra``; ``monomyth_v1_2`` -> ``monomyth``.
    The whole name when nothing would be left.
    """
    original = (stem or "").strip()
    text = original
    while True:
        trimmed = _TRAILING_VERSION.sub("", _TRAILING_TAGS.sub("", text)).strip()
        if trimmed == text:
            break
        text = trimmed
    return text or original


#: Region names No-Intro puts in a file name's first tag: a tag made only of
#: these is the region, which the metadata's region replaces.
REGION_WORDS = frozenset(
    word.casefold()
    for word in (
        "USA", "Europe", "Japan", "World", "Asia", "Korea", "China", "Taiwan", "Hong Kong",
        "Brazil", "Australia", "Canada", "France", "Germany", "Spain", "Italy", "Netherlands",
        "Sweden", "Denmark", "Norway", "Finland", "Russia", "UK", "Scandinavia", "Mexico",
        "Portugal", "Greece", "Poland", "India", "Unknown",
    )
)
_TAG = re.compile(r"\(([^()]*)\)|\[([^\[\]]*)\]")


def _is_region(text):
    parts = [part.strip().casefold() for part in text.split(",")]
    return bool(parts) and all(part in REGION_WORDS for part in parts)


def _is_version(text):
    return bool(_TAG_VERSION.fullmatch(f"({text})"))


def kept_tags(stem, region=True, version=True):
    """The tags of a file name the metadata does not rebuild, in order:
    ``(En,Fr,De)``, ``(Disc 1)``, ``(Beta)``, ``[!]``... A region tag goes
    when ``region`` (the metadata writes its own), a version tag when
    ``version``; otherwise they stay (issue 1086)."""
    trailing = _TRAILING_TAGS.search(stem or "")
    if not trailing:
        return [], []
    parens, brackets = [], []
    for match in _TAG.finditer(trailing.group(0)):
        if match.group(1) is not None:
            text = match.group(1).strip()
            if text and not (region and _is_region(text)) and not (version and _is_version(text)):
                parens.append(f"({_clean(text)})")
        elif match.group(2).strip():
            brackets.append(f"[{_clean(match.group(2))}]")
    return parens, brackets


def _clean(text):
    """One part of a name: forbidden and control characters out, spaces
    collapsed."""
    text = "".join(
        " " if char in _FORBIDDEN or ord(char) < 32 or ord(char) == 127 else char
        for char in text or ""
    )
    return " ".join(text.split())


def is_hack_version(version):
    """Whether a version reads as a hack's own (``1.2``, ``v1.2``) rather
    than the original game's revision (``Rev 1``), which stays in Version."""
    text = (version or "").strip()
    return bool(re.fullmatch(r"v?\d+(?:[._]\d+)*[a-z]?", text, re.IGNORECASE))


def _version_tag(version):
    """``Rev 1`` stays; a bare number gets the ``v`` file names use."""
    return f"v{version}" if version[:1].isdigit() else version


def name_from_metadata(file_stem, fields):
    """A file name (no extension) built from a game's metadata, or "".

    ``<Title>[ - <Subtitle>] (<Region>) (<Version>) (v<Hack version>)``,
    each part only when set. The title is the display title, or the title
    part of the file name when the user gave none, so tags are not doubled.
    "" when the metadata has none of those parts, or nothing usable is left.
    """
    fields = fields or {}
    if not any(_clean(fields.get(key, "")) for key in NAME_PARTS):
        # Nothing the metadata adds: the name the file has holds more (its
        # tags) than one rebuilt from nothing would.
        return ""
    title = _clean(fields.get("title", "")) or _clean(base_title(file_stem))
    subtitle = _clean(fields.get("subtitle", ""))
    if subtitle and subtitle.casefold() not in title.casefold():
        title = f"{title} - {subtitle}" if title else subtitle
    if not title:
        return ""
    region = _clean(fields.get("region", ""))
    version = _clean(fields.get("version", ""))
    hack_version = _clean(fields.get("hack_version", ""))
    parens, brackets = kept_tags(file_stem, region=bool(region), version=bool(version or hack_version))
    tags = []
    if region:
        tags.append(f"({region})")
    tags.extend(parens)
    if version:
        tags.append(f"({_version_tag(version)})")
    if hack_version and hack_version != version:
        tags.append(f"({_version_tag(hack_version)})")
    tags.extend(brackets)
    suffix = " ".join(tags)
    # The cap is in bytes (file systems count them), and it shortens the
    # title, never a tag: a cut tag would be read back wrong.
    room = MAX_NAME_BYTES - len(suffix.encode("utf-8")) - (1 if suffix else 0)
    title = _fit_bytes(title, max(room, 1)).strip(" .")
    if not title:
        return ""
    return f"{title} {suffix}" if suffix else title


def _fit_bytes(text, limit):
    """``text`` cut to at most ``limit`` UTF-8 bytes, on a character boundary."""
    return text.encode("utf-8")[:limit].decode("utf-8", "ignore")
