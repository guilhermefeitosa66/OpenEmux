#!/usr/bin/env bash
#
# Time console switches in the real app (issue 1050). INSIDE the devbox:
#
#   ./devbox/devbox.sh exec env DEVBOX_REPO=$PWD PROBE_VIEW=cartridge \
#       tools/perf/console_switch_probe.sh [<roms dir>]
#
# Points the config at <roms dir> when given (tools/perf/gen_library.py makes
# one), sets the global view mode to $PROBE_VIEW, and runs
# console_switch_probe.py, which prints one JSON line per switch.
# PROBE_WAYLAND=1 runs it on the box's headless mutter instead of the Xvnc,
# whose frames take up to a second to paint (issue 1474).
set -uo pipefail
. /openemux/devkit/lib.sh
devbox-x start >/dev/null
require_display
load_bus
cd "$DEVBOX_REPO"
/usr/bin/python3 - "${1:-}" "${PROBE_VIEW:-cartridge}" "$DEVBOX_REPO/src" <<'PY'
import sys
sys.path.insert(0, sys.argv[3])
from openemux.core.config import ConfigManager
config = ConfigManager()
if sys.argv[1]:
    config.config["roms_path"] = sys.argv[1]
config.set_view_mode(sys.argv[2])
config.save_config()
PY
rm -f "$HOME/.openemux/session.json"
export PYTHONPATH=src GDK_BACKEND=x11
if [ "${PROBE_WAYLAND:-}" = 1 ]; then
	devbox-wl start >/dev/null
	require_wl
	load_wl
	export GDK_BACKEND=wayland
fi
exec /usr/bin/python3 tools/perf/console_switch_probe.py 2>"${DEVBOX_OUT:-/tmp}/console_switch_probe.log"
