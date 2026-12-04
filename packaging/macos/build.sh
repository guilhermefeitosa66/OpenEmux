#!/bin/sh
# Build OpenEmux.app and dist/OpenEmux-<version>-macos-arm64.dmg (Apple Silicon).
#
#   packaging/macos/build.sh            # or: make dmg
#
# Runs on a Mac, not in Docker: the bundle is made of Homebrew's GTK stack, and
# only a Mac can mount, sign or image it. Needs Homebrew with the packages of
# `make install-sys-deps-macos`; the build's own Python tools go into a venv
# under build/macos.
#
# The bundle needs the same macOS as the Homebrew bottles it is made of, so the
# release .dmg is built on the oldest runner it should support (see
# .github/workflows/packages.yml). A local build is for testing on this Mac.
#
# Unsigned beyond an ad-hoc signature, which Apple Silicon requires to run at
# all: without a Developer ID and notarization, Gatekeeper asks the user to
# allow the app once in System Settings -> Privacy & Security.
set -eu

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"

if [ "$(uname -s)" != "Darwin" ] || [ "$(uname -m)" != "arm64" ]; then
    echo "packaging/macos/build.sh: builds the Apple Silicon app, on an Apple Silicon Mac" >&2
    exit 1
fi

BREW_PREFIX="$(brew --prefix)"
PYTHON="${PYTHON:-$BREW_PREFIX/bin/python3}"
BUILD="$ROOT/build/macos"
VENV="$BUILD/venv"
STAGE_SRC="$BUILD/src"
APP="$BUILD/dist/OpenEmux.app"

VERSION="$(PYTHONPATH=src "$PYTHON" -c 'import openemux; print(openemux.__version__)')"
# Homebrew pours bottles built for this macOS, and the bundle is made of them,
# so this macOS is the oldest the app runs on: 14 on the release runner.
MIN_MACOS="$(sw_vers -productVersion | cut -d. -f1).0"
DMG="$ROOT/dist/OpenEmux-$VERSION-macos-arm64.dmg"
echo "==> OpenEmux $VERSION for macOS $MIN_MACOS+ (arm64)"

# The build tools, pinned, in a venv that sees Homebrew's PyGObject. PyGObject
# and pycairo come from Homebrew, as in development (scripts/dev_ready.sh).
if [ ! -x "$VENV/bin/python3" ]; then
    "$PYTHON" -m venv --system-site-packages "$VENV"
fi
"$VENV/bin/python3" -m pip install --quiet --upgrade pip
grep -viE '^(PyGObject|pycairo)==' requirements.lock > "$BUILD/requirements.txt"
"$VENV/bin/python3" -m pip install --quiet -r "$BUILD/requirements.txt" \
    -r packaging/macos/requirements.txt

# Sources staged, never edited in place: the ScreenScraper credential is baked
# into the staged copy when the CI secrets are set (a no-op otherwise).
rm -rf "$STAGE_SRC"
mkdir -p "$STAGE_SRC"
ditto src/openemux "$STAGE_SRC/openemux"
find "$STAGE_SRC" -name __pycache__ -type d -prune -exec rm -rf {} +
"$VENV/bin/python3" packaging/embed_screenscraper_credentials.py \
    "$STAGE_SRC/openemux/core/embedded_credentials.py"

# The app icon, from the same logo the Linux packages use.
ICONSET="$BUILD/OpenEmux.iconset"
rm -rf "$ICONSET"
mkdir -p "$ICONSET"
LOGO=src/openemux/ui/assets/images/logo.png
for size in 16 32 128 256 512; do
    sips -z "$size" "$size" "$LOGO" --out "$ICONSET/icon_${size}x${size}.png" >/dev/null
    double=$((size * 2))
    sips -z "$double" "$double" "$LOGO" --out "$ICONSET/icon_${size}x${size}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$BUILD/OpenEmux.icns"

echo "==> PyInstaller"
OPENEMUX_SRC="$STAGE_SRC" OPENEMUX_ICNS="$BUILD/OpenEmux.icns" OPENEMUX_MIN_MACOS="$MIN_MACOS" \
    "$VENV/bin/python3" -m PyInstaller --noconfirm --clean \
    --distpath "$BUILD/dist" --workpath "$BUILD/work" packaging/macos/OpenEmux.spec

RESOURCES="$APP/Contents/Resources"
cp LICENSE THIRD_PARTY_NOTICES.md README.md "$RESOURCES/"

# RetroArch inside the app when one is vendored (`make vendor-retroarch`), at
# the path core/platform.py expects relative to the project root. Otherwise the
# app falls back to /Applications/RetroArch.app.
VENDORED=vendors/RetroArch-macOS/RetroArch.app
if [ -d "$VENDORED" ]; then
    echo "==> bundling $VENDORED"
    mkdir -p "$RESOURCES/vendors/RetroArch-macOS"
    ditto "$VENDORED" "$RESOURCES/$VENDORED"
    cp vendors/RetroArch-COPYING "$RESOURCES/vendors/"
else
    echo "==> no vendored RetroArch: the app will use /Applications/RetroArch.app"
fi

# Files were added after PyInstaller signed the bundle, so seal it again
# (ad-hoc). Not --deep: RetroArch.app keeps libretro's own signature.
codesign --force --sign - "$APP"
codesign --verify --strict "$APP"

echo "==> disk image"
DMG_STAGE="$BUILD/dmg"
rm -rf "$DMG_STAGE"
mkdir -p "$DMG_STAGE" "$ROOT/dist"
ditto "$APP" "$DMG_STAGE/OpenEmux.app"
ln -s /Applications "$DMG_STAGE/Applications"
rm -f "$DMG"
hdiutil create -volname "OpenEmux $VERSION" -srcfolder "$DMG_STAGE" \
    -fs HFS+ -format UDZO -ov "$DMG" >/dev/null
rm -rf "$DMG_STAGE"
echo "==> $DMG ($(du -h "$DMG" | cut -f1))"
