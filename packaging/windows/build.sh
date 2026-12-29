#!/usr/bin/env bash
# Builds the OpenEmux Windows artifacts: a portable .zip and an installer .exe.
# Runs *inside* the container defined by packaging/docker/windows.Dockerfile --
# launch it through `packaging/build.sh windows` (or `make windows`), not
# directly on the host.
#
# Nothing here runs on Windows. The GTK/Python runtime is downloaded already
# compiled from MSYS2, the launcher is cross-compiled with mingw-w64, and the
# installer is produced by NSIS's native Linux build.
set -euo pipefail

# Hand the tree back even when a later step fails, so a failed run does not
# leave root-owned files behind. Not a list of paths: see
# packaging/common/hand_back.sh for what naming them by hand kept missing.
trap 'sh packaging/common/hand_back.sh || true' EXIT

VERSION="$(sed -n 's/.*"\(.*\)".*/\1/p' src/openemux/__init__.py)"
echo "==> building OpenEmux ${VERSION} for Windows x86_64"

BUILD_DIR="build/win"
EXTRACTED="$BUILD_DIR/extracted"
BUNDLE="$BUILD_DIR/OpenEmux"
CACHE="$BUILD_DIR/msys2-cache"

# The download cache survives; everything derived from it is rebuilt, so a
# half-finished previous run cannot leak files into this bundle.
rm -rf "$EXTRACTED" "$BUNDLE"
mkdir -p "$BUILD_DIR" dist

echo "==> phase 1: fetch the UCRT64 runtime from MSYS2"
python3 packaging/windows/msys2_packages.py --prefix "$EXTRACTED" --cache "$CACHE"

echo "==> phase 2: stage the bundle tree"
python3 packaging/windows/stage.py --extracted "$EXTRACTED" --bundle "$BUNDLE"

echo "==> phase 3: application icon"
# Windows picks the size it wants out of a multi-resolution .ico; 16 and 32 are
# the ones the taskbar and Explorer actually use, and leaving them out gets a
# blurry downscale of the 256 instead.
convert src/openemux/ui/assets/images/logo.png \
  -background none \
  \( -clone 0 -resize 16x16 \) \
  \( -clone 0 -resize 32x32 \) \
  \( -clone 0 -resize 48x48 \) \
  \( -clone 0 -resize 64x64 \) \
  \( -clone 0 -resize 128x128 \) \
  \( -clone 0 -resize 256x256 \) \
  -delete 0 "$BUNDLE/openemux.ico"
cp "$BUNDLE/openemux.ico" packaging/windows/openemux.ico

echo "==> phase 4: cross-compile the launcher"
# The resource compiler resolves "openemux.ico" relative to the .rc file, which
# is why the icon was copied next to it above.
# The quotes are escaped twice on purpose. windres does not hand -D straight to
# the preprocessor: it builds a command line and runs it through a shell, which
# eats one level. With a single level the macro expands to a bare 1.11.3 and
# `VALUE "FileVersion", 1.11.3` is a syntax error -- which is where the Windows
# build stopped before it ever produced an .exe (issue #118).
x86_64-w64-mingw32-windres \
  -DOPENEMUX_VERSION="\\\"${VERSION}\\\"" \
  -DOPENEMUX_VERSION_COMMA="$(echo "$VERSION" | tr '.' ','),0" \
  -I packaging/windows \
  packaging/windows/openemux-launcher.rc \
  -O coff -o "$BUILD_DIR/openemux-launcher.res"

# -mwindows marks the binary as GUI subsystem, so double-clicking it opens no
# console; -municode selects the wide entry point. Together they make the C
# runtime start at wWinMainCRTStartup, which is why the launcher defines
# wWinMain and not main.
x86_64-w64-mingw32-gcc \
  -O2 -s -municode -mwindows \
  packaging/windows/openemux-launcher.c \
  "$BUILD_DIR/openemux-launcher.res" \
  -o "$BUNDLE/OpenEmux.exe"

# openemux-mcp.exe, the MCP server AI agents start (issue 1031): the same
# launcher as a console program -- no -mwindows -- so its stdin and stdout are
# the protocol's, and it runs python.exe on openemux.core.mcp.
x86_64-w64-mingw32-gcc \
  -O2 -s -municode -DOPENEMUX_CONSOLE \
  packaging/windows/openemux-launcher.c \
  "$BUILD_DIR/openemux-launcher.res" \
  -o "$BUNDLE/openemux-mcp.exe"

rm -f packaging/windows/openemux.ico "$BUILD_DIR/openemux-launcher.res"

echo "==> phase 5: verify the bundle"
# Cheap checks for the failures that are invisible until a user double-clicks:
# a missing typelib, uncompiled schemas, or a RetroArch that did not come along.
test -f "$BUNDLE/OpenEmux.exe"
# The launcher exports its own path, which is what points a pinned taskbar
# button back at OpenEmux.exe instead of at a bare pythonw.exe that cannot
# start the app (issue #509). A wide-string literal, so UTF-16LE in the binary.
python3 -c 'import sys; sys.exit("OPENEMUX_LAUNCHER".encode("utf-16-le") not in open(sys.argv[1], "rb").read())' \
  "$BUNDLE/OpenEmux.exe"
test -f "$BUNDLE/bin/pythonw.exe"
test -f "$BUNDLE/openemux-mcp.exe"
test -f "$BUNDLE/bin/python.exe"
# A console program: its PE header says subsystem 3 (CUI), where OpenEmux.exe
# says 2 (GUI). Built as GUI, an agent would get no stdout from it at all.
python3 - "$BUNDLE/openemux-mcp.exe" "$BUNDLE/OpenEmux.exe" <<'PYEOF'
import struct, sys
def subsystem(path):
    data = open(path, "rb").read()
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    return struct.unpack_from("<H", data, pe + 24 + 68)[0]
assert subsystem(sys.argv[1]) == 3, "openemux-mcp.exe is not a console program"
assert subsystem(sys.argv[2]) == 2, "OpenEmux.exe is not a GUI program"
PYEOF
test -f "$BUNDLE/lib/girepository-1.0/Adw-1.typelib"
test -f "$BUNDLE/lib/girepository-1.0/Gtk-4.0.typelib"
test -f "$BUNDLE/lib/girepository-1.0/Rsvg-2.0.typelib"
test -f "$BUNDLE/share/glib-2.0/schemas/gschemas.compiled"
# Not loaders.cache: that file holds absolute paths to the loader modules, so
# one written here would name a directory that does not exist on a user's
# machine -- and the tool that writes it has to dlopen Windows DLLs, which this
# Linux host cannot do. What the build can guarantee is that the loaders and
# the tool are both present; the cache is written on first launch by
# core/pixbuf_loaders.py (issue #118).
test -f "$BUNDLE/bin/gdk-pixbuf-query-loaders.exe"
test -n "$(ls -A "$BUNDLE/lib/gdk-pixbuf-2.0/2.10.0/loaders")"
# The two formats that are loader-only and that OpenEmux actually needs: SVG
# for its own artwork, WebP for the covers libretro serves.
ls "$BUNDLE/lib/gdk-pixbuf-2.0/2.10.0/loaders/"*svg* >/dev/null
ls "$BUNDLE/lib/gdk-pixbuf-2.0/2.10.0/loaders/"*webp* >/dev/null
test -f "$BUNDLE/etc/ssl/certs/ca-bundle.crt"
test -f "$BUNDLE/src/openemux/main.py"
test -f "$BUNDLE/vendors/RetroArch-Win64/retroarch.exe"
test -d "$BUNDLE/vendors/RetroArch-Win64/cores"
test -f "$BUNDLE/LICENSE"
test -f "$BUNDLE/THIRD_PARTY_NOTICES.md"
# RetroArch is GPLv3 and redistributed (OpenEmux's build of it); its licence
# must ship beside the binary. stage.py fails earlier if it cannot find one -- this is the last
# gate. One exact name, not a glob over two: `ls COPYING* LICENSE*` fails as a
# whole when either pattern matches nothing, so it reported a missing licence
# for a bundle that had one. stage.py writes it as COPYING whatever it was
# called upstream, precisely so this can be a plain test.
test -f "$BUNDLE/vendors/RetroArch-Win64/COPYING"
# Which RetroArch build it is and where its source is (GPLv3 section 6), and
# the installer's licence page, which shows both licences. stage.py writes them.
test -f "$BUNDLE/vendors/RetroArch-Win64/README-OpenEmux.txt"
test -f "$BUNDLE/LICENSES.txt"
# The four Qt5 DLLs are named in retroarch.exe's PE import table, so Windows
# resolves them before the process starts. They look like dead weight -- the
# WIMP desktop menu they exist for is switched off at launch (issue #367), and
# issue #365 proposed dropping them for the 20 MB -- but removing them stops
# RetroArch from launching at all. This is the gate that says so out loud.
for dll in Qt5Core Qt5Gui Qt5Network Qt5Widgets; do
  test -f "$BUNDLE/vendors/RetroArch-Win64/$dll.dll"
done
# What the prune of issue #365 must not have taken with it: ozone is the menu
# driver the vendored build runs, its fonts live in assets/pkg, and the
# languages the app is translated into keep their GTK strings.
test -d "$BUNDLE/vendors/RetroArch-Win64/assets/ozone"
test -f "$BUNDLE/vendors/RetroArch-Win64/assets/pkg/osd-font.ttf"
test -f "$BUNDLE/share/locale/pt_BR/LC_MESSAGES/gtk40.mo"
test -f "$BUNDLE/share/locale/ja/LC_MESSAGES/gtk40.mo"
# ...and what it must have: the axis is file count, not bytes (issue #365).
test ! -d "$BUNDLE/share/terminfo"
test ! -d "$BUNDLE/lib/terminfo"
test ! -d "$BUNDLE/share/zoneinfo"
test ! -d "$BUNDLE/vendors/RetroArch-Win64/assets/xmb"

# Nothing in the bundle may point at the machine that built it. An absolute
# MSYS2 path baked into a config or cache means a file that resolves on a
# developer's box and nowhere else -- exactly how the OpenSSL CA bundle broke.
# Collected first, then tested. `| grep -q .` exits on the first line and
# SIGPIPEs the grep still walking the bundle; with `set -o pipefail` the
# pipeline then reports failure, the `if` takes the else branch, and a bundle
# that *does* carry the build machine's paths passes the check.
LEAKED_PATHS="$(grep -rIl --exclude-dir=vendors -e 'C:/msys64' -e 'C:\\msys64' "$BUNDLE" 2>/dev/null || true)"
if [ -n "$LEAKED_PATHS" ]; then
  echo "!! files in the bundle reference the build machine's MSYS2 prefix:" >&2
  head -n 20 <<< "$LEAKED_PATHS" >&2
  exit 1
fi

echo "==> phase 6: portable zip"
ZIP="OpenEmux-${VERSION}-windows-x86_64.zip"
rm -f "dist/$ZIP"
# The marker is what makes the zip portable: with it beside OpenEmux.exe, every
# data root lands in OpenEmux\data\ instead of the user profile (issue #766,
# core/paths.portable_root). It goes into the bundle only for as long as the
# zip takes; the installer reads the same tree and must never carry it.
cp packaging/windows/portable.txt "$BUNDLE/portable.txt"
# -r from inside build/win so the archive contains a single OpenEmux/ directory
# instead of spilling several hundred files into whatever the user unzips into.
( cd "$BUILD_DIR" && zip -q -r -9 "../../dist/$ZIP" "OpenEmux" )
rm -f "$BUNDLE/portable.txt"
# Collected into a variable, then tested -- never `| grep -q` under pipefail.
ZIP_LISTING="$(python3 -m zipfile -l "dist/$ZIP")"
if ! grep -q '^OpenEmux/portable\.txt ' <<< "$ZIP_LISTING"; then
  echo "!! dist/$ZIP has no OpenEmux/portable.txt: it would not run portable" >&2
  exit 1
fi
echo "==> built: dist/$ZIP"

echo "==> phase 7: installer"
SETUP="OpenEmux-${VERSION}-setup.exe"
rm -f "dist/$SETUP"
# An installed copy that found the marker would keep the user's library inside
# its install directory, where the uninstaller deletes it.
if [ -e "$BUNDLE/portable.txt" ]; then
  echo "!! the installer bundle carries portable.txt; it must not" >&2
  exit 1
fi
makensis -V2 \
  "-DVERSION=${VERSION}" \
  "-DBUNDLE_DIR=$PWD/$BUNDLE" \
  "-DOUTPUT_FILE=$PWD/dist/$SETUP" \
  packaging/windows/openemux.nsi
test -f "dist/$SETUP"
echo "==> built: dist/$SETUP"

echo ""
echo "==> Windows artifacts:"
ls -lh "dist/$ZIP" "dist/$SETUP"
