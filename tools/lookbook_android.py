#!/usr/bin/env python3
"""The Android lookbook images (issue 1246): Compose previews → ``docs/design/img/android/``.

    make lookbook-android                    # runs the previews in ../openemux-android, copies them
    make lookbook-android ANDROID=<checkout> # another checkout (a worktree)
    python3 tools/lookbook_android.py --no-build   # copy what the last run left

The Android app's components are rendered on the JVM by Robolectric and
Roborazzi, no emulator (``src/lookbook/`` in
``openemux-android``). The test run leaves PNGs and a ``manifest.json`` in
``pkg/android/openemux/build/outputs/lookbook/``; this copies each PNG here as
lossless WebP under its slug and records it in ``docs/design/img/gallery.json``
with ``"generator": "compose"``. Images this run did not produce are left
alone: the full screens captured by hand in an emulator stay ``capture``.

The previews run on the host; the copy runs in the devbox, whose GdkPixbuf
writes lossless WebP (the host's may not, and a lossy file is refused).
Gradle runs with ``--no-daemon``, after ``memoria-livre --espera 3`` (it waits for the memory) when that
command exists (the build takes about 3 GB).
"""

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
IMG = REPO / "docs" / "design" / "img"
MANIFEST = IMG / "gallery.json"
def _main_checkout():
    """The main OpenEmux checkout, also from a worktree in ``../OpenEmux-wt/<name>``."""
    try:
        common = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--path-format=absolute",
                                 "--git-common-dir"], check=True, capture_output=True, text=True)
    except (OSError, subprocess.CalledProcessError):
        return REPO
    return Path(common.stdout.strip()).parent


ANDROID = _main_checkout().parent / "openemux-android"
PROJECT = Path("pkg") / "android" / "openemux"
OUTPUT = PROJECT / "build" / "outputs" / "lookbook"
TESTS = "com.openemux.mobile.ui.lookbook.*"
#: Previews the lookbook does not use, and why: Robolectric draws dialog
#: windows edge to edge, so the emulator capture of the dialog stays.
SKIP = {"confirm-dialog": "Robolectric draws dialog windows at the full screen width"}


def gradle_command():
    return ["./gradlew", "--no-daemon", "-Plookbook", "testDebugUnitTest", "--tests", TESTS]


def build(android, run=subprocess.run):
    if shutil.which("memoria-livre"):
        run(["memoria-livre", "--espera", "3"], check=True)
    run(gradle_command(), cwd=android / PROJECT, check=True)


def webp_name(png_name):
    """``library-carts.light.png`` → ``library-carts.light.webp``."""
    return png_name[: -len(".png")] + ".webp" if png_name.endswith(".png") else png_name


def to_webp(source, target):
    """Lossless WebP through GdkPixbuf (the encoder the desktop gallery uses)."""
    import gi

    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf

    pixbuf = GdkPixbuf.Pixbuf.new_from_file(str(source))
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target.unlink()
    pixbuf.savev(str(target), "webp", ["lossless"], ["1"])
    if b"VP8L" not in target.read_bytes()[:64]:
        target.unlink()
        raise SystemExit("lookbook_android: this GdkPixbuf writes lossy WebP; "
                         "copy in the devbox (make lookbook-android does)")


def copy(android, img=IMG, manifest_path=MANIFEST, convert=to_webp):
    """Copy the run's images in; returns the names written."""
    output = android / OUTPUT
    entries = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    if isinstance(entries, dict):
        entries = entries.get("entries", [])
    manifest = (json.loads(manifest_path.read_text(encoding="utf-8"))
                if manifest_path.exists() else {"images": {}})
    images = manifest.setdefault("images", {})
    written = []
    for entry in entries:
        if entry.get("slug") in SKIP:
            continue
        name = "android/" + webp_name(entry["file"])
        convert(output / entry["file"], img / name)
        info = {"generator": "compose", "surface": "android"}
        for key in ("component", "state", "theme", "layout", "source"):
            if entry.get(key):
                info[key] = entry[key]
        images[name] = info
        written.append(name)
    manifest_path.write_text(
        json.dumps({"images": dict(sorted(images.items()))}, indent=1, sort_keys=True) + "\n",
        encoding="utf-8")
    return written


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--repo", type=Path, default=ANDROID, help="the openemux-android checkout")
    parser.add_argument("--no-build", action="store_true", help="copy the last run's images only")
    parser.add_argument("--build-only", action="store_true", help="run the previews, copy nothing")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    android = args.repo.expanduser().resolve()
    if not (android / PROJECT).is_dir():
        raise SystemExit(f"lookbook_android: no Android project in {android}")
    if not args.no_build:
        build(android)
    if args.build_only:
        return 0
    written = copy(android)
    print(f"{len(written)} Android image(s) in {IMG / 'android'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
