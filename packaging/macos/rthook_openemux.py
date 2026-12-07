# PyInstaller runtime hook: runs before entry.py, inside the frozen app.
#
# The app finds the bundled RetroArch at ``vendors/...`` relative to its project
# root (core/platform.py), exactly as in a checkout. In the bundle that root is
# Contents/Resources -- build.sh copies RetroArch.app there -- while
# sys._MEIPASS, where the code is, is Contents/Frameworks.
#
# OPENEMUX_PACKAGED tells core/mcp/launch.py this is the macOS app, so agents
# are given this executable rather than a Python interpreter.
import os
import sys
from pathlib import Path

os.environ["OPENEMUX_PROJECT_ROOT"] = str(Path(sys._MEIPASS).parent / "Resources")
os.environ["OPENEMUX_PACKAGED"] = "1"
