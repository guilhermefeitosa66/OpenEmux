"""The controller a launch puts in each port, where RetroArch reads it (issues 1513, 1526).

RetroArch reads ``input_libretro_device_pN`` from a remap file only. Since
remap files took the port devices over, the same line in ``retroarch.cfg``,
and so in the ``--appendconfig`` file of a launch, is never read, and the port
keeps RetroArch's default: the RetroPad. For dolphin's Wii that is the Wii
Remote held upright, whose D-pad reads Up as Left in a game played on its side
(the maintainer's QA of issue 1513, with the keyboard and with a pad; issue
1511 was the same on Android, fixed there in the engine).

The same goes for every console's "Controller type": a PlayStation set to
DualShock started as a digital pad (issue 1526).

So a launch that sets a port's device writes a core remap file holding only
those lines, in a folder of OpenEmux's own that is rebuilt at every such
launch, and points RetroArch's remap folder at it for that launch:
``<runtime>/remaps/<library name>/<library name>.rmp``. Loading a remap file
starts from RetroArch's defaults (every button as itself, every port its own)
and keeps the launch's values for what the file leaves out (the analog D-pad
mode), so the binds this launch writes are untouched. The user's own remap
files are not read during such a launch, and RetroArch, which saves the
loaded remap file on exit, writes into OpenEmux's folder, never theirs.

Widget-free.
"""

import logging
import re
import shutil
from pathlib import Path

logger = logging.getLogger(__name__)

#: The folder under OpenEmux's runtime folder the remap files are written in.
REMAPS_DIRNAME = "remaps"

#: The key of a port's device, ``input_libretro_device_p1`` and so on.
DEVICE_KEY = re.compile(r"^input_libretro_device_p(\d+)$")


def remaps_dir(runtime_dir):
    """The folder the launches' remap files are written in."""
    return Path(runtime_dir) / REMAPS_DIRNAME


def device_lines(overrides):
    """The port device lines of ``overrides``, by port."""
    lines = {}
    for key, value in overrides.items():
        match = DEVICE_KEY.match(key)
        if match:
            lines[int(match.group(1))] = (key, value)
    return [lines[port] for port in sorted(lines)]


def write(runtime_dir, library_name, overrides):
    """Write the port devices of ``overrides`` where RetroArch reads them.

    ``library_name`` is the core's own name (``retro_get_system_info``), the
    folder RetroArch looks for its remap file in. Returns the lines the
    launch's ``--appendconfig`` needs to read it, or nothing when there is no
    device to give or the file cannot be written (the launch goes on with the
    core's default controller, as before).
    """
    lines = device_lines(overrides)
    if not lines:
        return {}
    folder = remaps_dir(runtime_dir)
    target = folder / library_name / f"{library_name}.rmp"
    try:
        # Only this launch's file: one left by another core's launch, or by
        # RetroArch saving it back on exit, must not be read in its place.
        shutil.rmtree(folder, ignore_errors=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        text = "".join(f"{key} = {value}\n" for key, value in lines)
        target.write_bytes(text.encode("utf-8"))
    except OSError as exc:
        logger.warning("launch: port devices not written to %s: %s", target, exc)
        return {}
    return {
        "input_remapping_directory": f'"{folder}"',
        # Both on by default, but a user may have turned them off; with either
        # off the file is never looked for, or looked for in a folder named
        # after the pad.
        "auto_remaps_enable": '"true"',
        "input_remap_sort_by_controller_enable": '"false"',
    }
