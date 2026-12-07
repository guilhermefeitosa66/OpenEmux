"""What ``OpenEmux.app/Contents/MacOS/OpenEmux`` runs.

The app, or -- with ``--mcp`` as the first argument -- the MCP server AI agents
start (issue 1031). One executable for both, as with the AppImage: a frozen app
has no ``python -m openemux.core.mcp`` to offer, so ``core/mcp/launch.py`` hands
agents this executable plus ``--mcp``.
"""

import sys


def run():
    if sys.argv[1:2] == ["--mcp"]:
        from openemux.core.mcp.server import main as mcp_main

        return mcp_main()
    from openemux.main import main

    return main()


sys.exit(run())
