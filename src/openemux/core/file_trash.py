"""Sending a file to the desktop trash (issue 1133).

Deleting a save state or a screenshot from the app moves it to the trash, so
a wrong click can be undone, the way deleting a ROM already does.
"""

import logging

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib

logger = logging.getLogger(__name__)


def move_to_trash(path):
    """Move ``path`` to the trash; False when it is gone or has no trash."""
    try:
        return bool(Gio.File.new_for_path(str(path)).trash(None))
    except GLib.Error as exc:
        logger.warning("trash failed: path=%s error=%s", path, exc)
        return False
