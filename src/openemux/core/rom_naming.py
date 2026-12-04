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

#: Longest name built, without the extension: room for the extension and the
#: folder within the 255 bytes most file systems allow.
MAX_NAME_LENGTH = 180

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


def _clean(text):
    """One part of a name: forbidden and control characters out, spaces
    collapsed."""
    text = "".join(
        " " if char in _FORBIDDEN or ord(char) < 32 or ord(char) == 127 else char
        for char in text or ""
    )
    return " ".join(text.split())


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
    parts = [title]
    region = _clean(fields.get("region", ""))
    if region:
        parts.append(f"({region})")
    version = _clean(fields.get("version", ""))
    if version:
        parts.append(f"({_version_tag(version)})")
    hack_version = _clean(fields.get("hack_version", ""))
    if hack_version and hack_version != version:
        parts.append(f"({_version_tag(hack_version)})")
    return " ".join(parts)[:MAX_NAME_LENGTH].strip(" .")
