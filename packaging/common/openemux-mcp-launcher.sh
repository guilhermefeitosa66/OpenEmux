#!/bin/sh
# openemux-mcp for the native (.deb/.rpm/Arch) installs (issue 1031): the MCP
# server an AI agent starts over stdio. It needs no GTK -- only the distro
# Python and PyYAML, which the package already depends on -- and it must never
# write to stdout itself: stdout is the protocol.
set -eu

PROJECT_ROOT="/opt/openemux"
export OPENEMUX_PROJECT_ROOT="$PROJECT_ROOT"
export PYTHONPATH="$PROJECT_ROOT/src${PYTHONPATH:+:$PYTHONPATH}"
unset PYTHONHOME 2>/dev/null || true

# The same reasoning as openemux-launcher.sh: a version manager's shim first in
# PATH has none of the distro's modules, so pick an interpreter that has them.
for candidate in /usr/bin/python3 /usr/local/bin/python3 python3; do
    interpreter="$(command -v "$candidate" 2>/dev/null)" || continue
    if "$interpreter" -c 'import yaml' >/dev/null 2>&1; then
        exec "$interpreter" -m openemux.core.mcp "$@"
    fi
done

echo "openemux-mcp: no Python 3 interpreter with PyYAML was found (install python3-yaml)." >&2
exit 1
