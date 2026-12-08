"""Steam's two VDF formats: binary (``shortcuts.vdf``) and text (``loginusers.vdf``).

Issue 1164. The binary reader keeps every node it reads -- its type, its key
exactly as spelled, its value -- and the writer puts them back the same way,
so a shortcut the user made in Steam comes out of a round trip byte for byte.
A file with a type this module does not know is refused rather than guessed
at: writing it back would lose what it could not read.

Widget-free, one test file: the repo's core-module convention.
"""

import struct

#: Node types of the binary format.
MAP = 0x00
STRING = 0x01
INT32 = 0x02
FLOAT32 = 0x03
UINT64 = 0x07
END = 0x08

_FIXED = {INT32: "<i", FLOAT32: "<f", UINT64: "<Q"}


class VdfError(ValueError):
    """The file is not binary VDF this module can read and write back."""


class Node:
    """One entry of a binary VDF map: ``kind``, ``key`` and ``value``.

    A map's value is a list of nodes. Strings are kept with
    ``surrogateescape``, so bytes that are not UTF-8 survive the round trip.
    """

    __slots__ = ("kind", "key", "value")

    def __init__(self, kind, key, value):
        self.kind = kind
        self.key = key
        self.value = value

    def __eq__(self, other):
        return isinstance(other, Node) and (self.kind, self.key, self.value) == (
            other.kind, other.key, other.value
        )

    def __repr__(self):
        return f"Node({self.kind!r}, {self.key!r}, {self.value!r})"


def _read_cstring(data, pos):
    end = data.find(b"\x00", pos)
    if end < 0:
        raise VdfError("unterminated string")
    return data[pos:end].decode("utf-8", "surrogateescape"), end + 1


def _read_map(data, pos, top=False):
    nodes = []
    while True:
        if pos >= len(data):
            if top:
                # Some writers leave off the last map end.
                return nodes, pos
            raise VdfError("unterminated map")
        kind = data[pos]
        pos += 1
        if kind == END:
            return nodes, pos
        key, pos = _read_cstring(data, pos)
        if kind == MAP:
            value, pos = _read_map(data, pos)
        elif kind == STRING:
            value, pos = _read_cstring(data, pos)
        elif kind in _FIXED:
            fmt = _FIXED[kind]
            size = struct.calcsize(fmt)
            if pos + size > len(data):
                raise VdfError("truncated value")
            (value,) = struct.unpack_from(fmt, data, pos)
            pos += size
        else:
            raise VdfError(f"unknown node type 0x{kind:02x}")
        nodes.append(Node(kind, key, value))


def loads(data):
    """The top-level nodes of binary VDF ``data`` (bytes)."""
    data = bytes(data)
    nodes, pos = _read_map(data, 0, top=True)
    # The top level ends with a map end of its own; anything after it is not ours.
    if pos != len(data):
        raise VdfError("trailing bytes")
    return nodes


def _cstring(text):
    """``text`` as a NUL-terminated string; a NUL inside would end it early."""
    data = text.encode("utf-8", "surrogateescape")
    if b"\x00" in data:
        # Written as is, the rest would be read as nodes of their own.
        raise VdfError("a string holds a NUL")
    return data + b"\x00"


def _write_map(nodes, out):
    for node in nodes:
        out.append(bytes([node.kind]))
        out.append(_cstring(node.key))
        if node.kind == MAP:
            _write_map(node.value, out)
        elif node.kind == STRING:
            out.append(_cstring(node.value))
        else:
            out.append(struct.pack(_FIXED[node.kind], node.value))
    out.append(bytes([END]))


def dumps(nodes):
    """Binary VDF bytes for the top-level ``nodes``."""
    out = []
    _write_map(nodes, out)
    return b"".join(out)


# ----- maps of nodes, read the way Steam does: keys case-insensitive ---------

def find(nodes, key):
    """The first node named ``key``, ignoring case; else None."""
    wanted = key.lower()
    for node in nodes:
        if node.key.lower() == wanted:
            return node
    return None


def get(nodes, key, default=None):
    node = find(nodes, key)
    return default if node is None else node.value


def put(nodes, key, kind, value):
    """Set ``key``, keeping its spelling and place when it is already there."""
    node = find(nodes, key)
    if node is None:
        nodes.append(Node(kind, key, value))
    else:
        node.kind = kind
        node.value = value


# ----- text VDF --------------------------------------------------------------

def _tokens(text):
    pos, size = 0, len(text)
    while pos < size:
        char = text[pos]
        if char.isspace():
            pos += 1
        elif text.startswith("//", pos):
            end = text.find("\n", pos)
            pos = size if end < 0 else end
        elif char in "{}":
            yield char
            pos += 1
        elif char == '"':
            pos += 1
            chunk = []
            while pos < size and text[pos] != '"':
                if text[pos] == "\\" and pos + 1 < size:
                    pos += 1
                chunk.append(text[pos])
                pos += 1
            pos += 1
            yield ("str", "".join(chunk))
        else:
            start = pos
            while pos < size and not text[pos].isspace() and text[pos] not in '{}"':
                pos += 1
            yield ("str", text[start:pos])


def loads_text(text):
    """A text VDF document as nested dicts; keys keep their case.

    Lenient on purpose: it only has to read Steam's own small files, and a
    damaged one reads as far as it goes.
    """
    root = {}
    stack = [root]
    pending = None
    for token in _tokens(text):
        if token == "{":
            child = {}
            if pending is not None:
                stack[-1][pending] = child
                pending = None
            stack.append(child)
        elif token == "}":
            pending = None
            if len(stack) > 1:
                stack.pop()
        elif pending is None:
            pending = token[1]
        else:
            stack[-1][pending] = token[1]
            pending = None
    return root
