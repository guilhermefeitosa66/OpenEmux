"""Reading the sheets that tie a disc game's files together.

A ``.cue`` lists the track files of one disc, a ``.gdi`` does the same for a
Dreamcast disc, and an ``.m3u`` lists the discs of a multi-disc game. The
library scan hides the tracks a sheet lists, the share feature sends them with
their sheet and the importer keeps them in the sheet's console, so all three
read sheets through here (issue #1155).
"""

import codecs
import os
import re
from pathlib import Path

#: One field of a ``.gdi`` line: a quoted name, or a run of non-blanks. Not
#: shell rules: an unquoted ``Tom's.raw`` is a plain name, not an open quote.
GDI_FIELD_RE = re.compile(r'"([^"]*)"|(\S+)')

#: A cue sheet's ``FILE "name" BINARY`` line; the name may be unquoted.
CUE_FILE_RE = re.compile(r'^\s*FILE\s+(?:"([^"]+)"|([^\s]+))', re.IGNORECASE)


def _read_lines(path):
    """The sheet's lines, or ``None`` when it cannot be read.

    UTF-8, with or without the byte-order mark some Windows tools write: left
    in, it hides the first ``FILE`` line and the first disc of an ``.m3u``.
    A line that is not UTF-8 comes from an old Windows rip tool, which wrote
    the ANSI code page, so ``Caf\xe9`` still names ``Café`` (issue 1318).
    Decoded line by line: one such ``TITLE`` line must not turn the UTF-8
    names on the other lines into mojibake.
    """
    try:
        data = path.read_bytes()
    except OSError:
        return None
    try:
        return data.decode("utf-8-sig").splitlines()
    except UnicodeDecodeError:
        pass
    if data.startswith(codecs.BOM_UTF8):
        data = data[len(codecs.BOM_UTF8):]
    return [_decode_line(line) for line in data.splitlines()]


def _decode_line(line):
    try:
        return line.decode("utf-8")
    except UnicodeDecodeError:
        return line.decode("cp1252", errors="replace")


def cue_references(cue_path):
    """The file names a cue sheet lists, in order, or ``None`` when unreadable."""
    lines = _read_lines(cue_path)
    if lines is None:
        return None
    names = []
    for line in lines:
        match = CUE_FILE_RE.match(line)
        if match:
            name = (match.group(1) or match.group(2) or "").strip()
            if name:
                names.append(name)
    return names


def gdi_references(gdi_path):
    """The track files a ``.gdi`` lists, or ``None`` when unreadable.

    The first line is the track count; each following line is
    ``number lba type sector-size file offset``, with the file name quoted
    when it holds spaces.
    """
    lines = _read_lines(gdi_path)
    if lines is None:
        return None
    names = []
    for line in lines[1:]:
        fields = [quoted or bare for quoted, bare in GDI_FIELD_RE.findall(line)]
        if len(fields) >= 6:
            names.append(fields[4])
    return names


def m3u_entries(m3u_path):
    """The discs an ``.m3u`` lists, or ``None`` when unreadable."""
    lines = _read_lines(m3u_path)
    if lines is None:
        return None
    return [line.strip() for line in lines if line.strip() and not line.strip().startswith("#")]


_READERS = {
    ".cue": cue_references,
    ".gdi": gdi_references,
    ".m3u": m3u_entries,
}

#: Extensions of the files that list other files of the same game.
SHEET_EXTENSIONS = tuple(_READERS)


def is_sheet(path):
    return path.suffix.lower() in _READERS


def sheet_references(sheet_path):
    """The names ``sheet_path`` lists, as written in it, or ``None``.

    ``None`` when the sheet cannot be read or is not a sheet at all. The names
    are relative to the sheet's folder.
    """
    reader = _READERS.get(sheet_path.suffix.lower())
    if reader is None:
        return None
    return reader(sheet_path)


def stays_in_folder(name):
    """Whether a name a sheet lists is in the sheet's folder or below it.

    ``tracks/Track 1.bin`` is; ``../Other.bin`` and an absolute path are not,
    and a copy of the sheet elsewhere could not find them (issue 1318).
    """
    # A leading slash is rooted on every system, even where isabs() says no
    # (Windows, Python 3.13+, for "\\Track.bin").
    if not name or name[0] in "/\\" or os.path.isabs(name) or os.path.splitdrive(name)[0]:
        return False
    normalized = os.path.normpath(name)
    return normalized not in (os.curdir, os.pardir) and not normalized.startswith(os.pardir + os.sep)


def same_file_key(path):
    """One spelling for a path, so a sheet's entry matches the file it names.

    Normalised, not resolved: resolve() stats every segment, and a sheet and
    its tracks are usually reached by the same walk (issue 901).
    """
    return os.path.normcase(os.path.normpath(os.fspath(path)))


def listed_files(sheets):
    """The :func:`same_file_key` of every file the given sheets list."""
    keys = set()
    for sheet in sheets:
        for name in sheet_references(sheet) or ():
            keys.add(same_file_key(sheet.parent / name))
    return keys


def folder_listed_files(folder):
    """What the sheets in ``folder`` list, as :func:`same_file_key` values.

    A Dreamcast ``.bin`` is a disc track when a ``.gdi`` or ``.cue`` beside it
    names it, and a core's save (a game's Flycast memory card, named after
    the disc: ``T-8101N.A1.bin``, issue 1213) when none does (issue 1141).
    """
    try:
        entries = [entry for entry in Path(folder).iterdir() if is_sheet(entry) and entry.is_file()]
    except OSError:
        return set()
    return listed_files(entries)
