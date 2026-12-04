"""``python -m openemux.core.mcp``: what every ``openemux-mcp`` launcher runs."""

import sys

from openemux.core.mcp.server import main

if __name__ == "__main__":  # pragma: no cover - the module is the process
    sys.exit(main())
