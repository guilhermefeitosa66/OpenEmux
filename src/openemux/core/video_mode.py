"""Noticing that RetroArch rebuilt a running game's video for a new window mode.

RetroArch's fullscreen toggle (the hotkey, the gamepad combo, the in-game
bar's button) does not resize the window: it tears the video driver down and
builds it again, and a hardware-rendered core gets its graphics context
destroyed and created anew. Some cores come back from that with their own
defaults instead of the options the game was started with: Dolphin on a Wii
game drops from the chosen internal resolution to the console's own, while
the options file still names the chosen one (issue 1530). Starting a game in
either mode is fine -- the core reads its options once, with its first
context -- so the app carries the game across a relaunch in the new mode.

This module only reads the launch's log, which RetroArch writes as it goes
(``--verbose``), from where the last poll stopped:

* ``[Environ] SET_HW_RENDER, context type`` -- the core draws on a graphics context of its
  own, the only kind a rebuild can reset;
* ``[Video] Set video size to: fullscreen.`` / ``...: 1280x720.`` -- one per
  build of the video driver, saying the mode it was built for (the launch
  sets the fullscreen size to 0 x 0, the case RetroArch logs as
  "fullscreen"). The first is the start of the game; any later one in the
  other mode is a toggle.

A rebuild in the same mode (a core asking for a new frame size) is not a
toggle and is not reported. Nothing here imports GTK.
"""

import re

#: Read at most this much new log per poll: a 3D core can log shader warnings
#: by the hundred a second, and a toggle seen late is a relaunch made late.
WATCH_CHUNK = 1024 * 1024

_HW_RENDER = re.compile(r"\[Environ\] SET_HW_RENDER, context type")
_VIDEO_SIZE = re.compile(r"\[Video\] Set video size to: (fullscreen|\d+x\d+)")


class VideoModeWatcher:
    """Turns new lines of a running launch's log into window-mode toggles.

    ``fullscreen`` is the mode the video was last built for, ``None`` until
    the log says; ``hw_render`` whether the core asked for a graphics context.
    """

    def __init__(self, log_path):
        self.log_path = log_path
        self.fullscreen = None
        self.hw_render = False
        self._offset = 0
        self._partial = ""

    def poll(self):
        """The mode RetroArch toggled to since the last call -- ``True`` for
        fullscreen -- or ``None`` when it did not toggle.

        Toggled there and back between two polls still counts: the context
        was rebuilt twice, and the mode reported is the one it ended in.
        """
        try:
            with open(self.log_path, "r", encoding="utf-8", errors="replace") as handle:
                handle.seek(self._offset)
                text = handle.read(WATCH_CHUNK)
                self._offset = handle.tell()
        except (OSError, TypeError):
            return None
        lines = (self._partial + text).split("\n")
        self._partial = lines.pop()
        toggled = False
        for line in lines:
            if _HW_RENDER.search(line):
                self.hw_render = True
                continue
            match = _VIDEO_SIZE.search(line)
            if match is None:
                continue
            fullscreen = match.group(1) == "fullscreen"
            if self.fullscreen is not None and fullscreen != self.fullscreen:
                toggled = True
            self.fullscreen = fullscreen
        return self.fullscreen if toggled else None
