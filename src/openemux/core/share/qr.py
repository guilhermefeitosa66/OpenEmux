"""This device's address as a QR code, when ``segno`` is installed (#589).

``segno`` is optional, like ``zeroconf``: without it the Connect by Address
page shows the address as text only. Imported lazily, so a missing package
costs nothing until the page asks.
"""

import importlib
import importlib.util
import io


def available():
    try:
        return importlib.util.find_spec("segno") is not None
    except (ImportError, ValueError):
        return False


BORDER = 4


def png_bytes(text, scale=4, fit=None):
    """A PNG of ``text`` (error correction M, quiet zone 4, dark on white), or ``None``.

    ``fit``, when given, picks the largest whole ``scale`` whose image is at
    most ``fit`` pixels wide (one at least), so codes of different lengths
    come out about the same size (issue 1354).
    """
    if not available():
        return None
    segno = importlib.import_module("segno")
    code = segno.make(text, error="m", micro=False)
    if fit is not None:
        modules = code.symbol_size(scale=1, border=BORDER)[0]
        scale = max(1, fit // modules)
    buffer = io.BytesIO()
    code.save(buffer, kind="png", scale=scale, border=BORDER, dark="#000000", light="#ffffff")
    return buffer.getvalue()
