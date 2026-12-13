#!/bin/sh
# Install MacPorts and, from it, the GTK stack the macOS app is made of, for a
# Mac where Homebrew has nothing to pour: Intel. Homebrew stopped building
# bottles for macOS on x86_64 in September 2026, and compiling its whole stack
# (llvm and rust included) never finished on a CI runner.
#
#   MACPORTS_VERSION=2.12.7 packaging/macos/install-macports.sh   # or: make install-sys-deps-macports
#
# Then `make dmg OPENEMUX_MACOS_DEPS=macports` builds from /opt/local.
#
# Every port is built +quartz -x11 (variants.conf): MacPorts' prebuilt GTK 4 is
# the X11 build, which would need XQuartz on the user's Mac. The ports that
# have an X11 variant (cairo, pango, gtk4, libsdl2...) are therefore compiled;
# the rest come as MacPorts binaries.
set -eu

: "${MACPORTS_VERSION:?MACPORTS_VERSION, e.g. 2.12.7}"
PREFIX=/opt/local
PORTS="python313 py313-gobject3 py313-cairo gtk4 libadwaita librsvg \
adwaita-icon-theme gsettings-desktop-schemas webp-pixbuf-loader libsdl2"

if [ "$(uname -s)" != "Darwin" ]; then
    echo "packaging/macos/install-macports.sh: for a Mac" >&2
    exit 1
fi

if [ ! -x "$PREFIX/bin/port" ]; then
    case "$(sw_vers -productVersion | cut -d. -f1)" in
        15) RELEASE=15-Sequoia ;;
        26) RELEASE=26-Tahoe ;;
        *) echo "install-macports.sh: no MacPorts installer known for macOS $(sw_vers -productVersion)" >&2; exit 1 ;;
    esac
    PKG="MacPorts-$MACPORTS_VERSION-$RELEASE.pkg"
    TMP="$(mktemp -d)"
    curl -fsSL --retry 3 -o "$TMP/$PKG" \
        "https://github.com/macports/macports-base/releases/download/v$MACPORTS_VERSION/$PKG"
    # Signed with MacPorts' Developer ID and notarized: Gatekeeper has to accept it.
    pkgutil --check-signature "$TMP/$PKG"
    spctl --assess --type install -vv "$TMP/$PKG"
    sudo installer -pkg "$TMP/$PKG" -target /
    rm -rf "$TMP"
fi
export PATH="$PREFIX/bin:$PREFIX/sbin:$PATH"
[ -n "${GITHUB_PATH:-}" ] && printf '%s\n%s\n' "$PREFIX/bin" "$PREFIX/sbin" >> "$GITHUB_PATH"

printf '%s\n' '-x11 +quartz' | sudo tee "$PREFIX/etc/macports/variants.conf" >/dev/null
sudo port -N selfupdate

# Homebrew's /usr/local is searched by the compiler by default: a header or a
# library of it would end up in a port built here. Moved aside while ports
# compile, and back on any exit.
HIDDEN=""
restore() {
    for d in $HIDDEN; do sudo mv "/usr/local/$d.macports-off" "/usr/local/$d"; done
}
trap restore EXIT
for d in include lib; do
    if [ -d "/usr/local/$d" ]; then
        sudo mv "/usr/local/$d" "/usr/local/$d.macports-off"
        HIDDEN="$HIDDEN $d"
    fi
done

# shellcheck disable=SC2086
sudo port -N install $PORTS
port installed active
