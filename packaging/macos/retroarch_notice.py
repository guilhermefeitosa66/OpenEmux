"""Write the notice OpenEmux.app carries beside its RetroArch (issue 1560).

Both macOS disk images ship RetroArch 1.22.2 with OpenEmux patches inside the
app, at ``Contents/Resources/vendors/RetroArch-macOS/RetroArch.app``. GPLv3
asks that the binary travel with its licence (``RetroArch-COPYING``, beside
it) and with where its corresponding source is, and nobody should mistake it
for an official libretro build. ``packaging/macos/build.sh`` runs this script
to write that notice, ``RetroArch-README-OpenEmux.txt``, next to the licence.

    python3 packaging/macos/retroarch_notice.py <output file> [manifest]

The text comes from the ``macos-universal`` entry of ``vendors/manifest.json``
rather than from a file kept by hand, so the version and the source it names
are always the ones of the RetroArch actually bundled. Standard library only:
it runs with whatever Python the build has.
"""

import json
import sys
import textwrap
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
MANIFEST = REPO / "vendors" / "manifest.json"
ARTIFACT = "macos-universal"
#: What OpenEmux's own RetroArch builds append to the upstream version.
OPENEMUX_BUILD_MARKER = "-openemux."
NOTICE = "RetroArch-README-OpenEmux.txt"
WIDTH = 76


def retroarch_entry(manifest_path=None):
    """The ``macos-universal`` entry of the manifest: the RetroArch bundled."""
    path = Path(manifest_path) if manifest_path else MANIFEST
    return json.loads(path.read_text(encoding="utf-8"))["artifacts"][ARTIFACT]


def retroarch_notice(entry):
    """The text of RetroArch-README-OpenEmux.txt, from the manifest entry."""
    version = entry["version"]
    where = "vendors/RetroArch-macOS/RetroArch.app, in this folder,"
    if OPENEMUX_BUILD_MARKER in version:
        upstream = version.split(OPENEMUX_BUILD_MARKER)[0]
        title = f"RetroArch {upstream} with OpenEmux patches ({version})"
        about = (
            f"OpenEmux carries RetroArch {upstream} with a small, frontend-only "
            f"patch set from the OpenEmux project ({where} as a separate "
            "program). OpenEmux builds it from its public fork of RetroArch "
            "and signs it ad hoc. It is not an official libretro build: "
            "report problems with it to OpenEmux, not to libretro."
        )
    else:
        title = f"RetroArch {version}"
        about = (
            f"OpenEmux carries libretro's own RetroArch {version} build for "
            f"macOS, unmodified ({where} as a separate program)."
        )
    paragraphs = [
        textwrap.fill(text, width=WIDTH)
        for text in (
            about,
            f"Licence: {entry['license']}. The full text is in "
            "RetroArch-COPYING, beside this file.",
        )
    ]
    # Each URL on a line of its own, whole: wrapped, it stops being a link.
    paragraphs.append(f"Corresponding source:\n{entry['source']}")
    if entry.get("build_recipe"):
        paragraphs.append(f"Build recipe:\n{entry['build_recipe']}")
    if entry.get("build_deps"):
        # libretro's prebuilt FFmpeg, SDL2 and the rest, linked in statically:
        # part of the corresponding source too (their sources are its
        # submodules, their recipes its build scripts).
        paragraphs.append(f"Prebuilt dependencies:\n{entry['build_deps']}")
    body = "\n\n".join(paragraphs)
    return f"{title}\n{'=' * len(title)}\n\n{body}\n"


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if not 1 <= len(args) <= 2:
        print(
            "usage: retroarch_notice.py <output file> [manifest]", file=sys.stderr
        )
        return 2
    output = Path(args[0])
    entry = retroarch_entry(args[1] if len(args) == 2 else None)
    output.write_text(retroarch_notice(entry), encoding="utf-8")
    print(f"==> wrote {output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
