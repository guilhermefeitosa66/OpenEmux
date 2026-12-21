#!/bin/sh
# Install MacPorts and, from it, the GTK stack the macOS app is made of, for a
# Mac where Homebrew has nothing to pour: Intel. Homebrew stopped building
# bottles for macOS on x86_64 in September 2026, and compiling its whole stack
# (llvm and rust included) never finished on a CI runner.
#
#   packaging/macos/install-macports.sh   # or: make install-sys-deps-macports
#
# Then `make dmg OPENEMUX_MACOS_DEPS=macports` builds from /opt/local.
#
# Everything that decides what ends up in /opt/local is pinned in this file:
# the MacPorts version and its hash, the ports-tree commit, the ports and the
# variants. The prebuilt toolchain's key is the hash of this file
# (packaging/macos/macports-toolchain.sh), so any change here asks for a new
# toolchain: see "Refreshing the Intel toolchain" in docs/DEVELOPMENT.md.
#
# Every port is built +quartz -x11 (variants.conf): MacPorts' prebuilt GTK 4 is
# the X11 build, which would need XQuartz on the user's Mac. The ports that
# have an X11 variant (cairo, pango, gtk4, libsdl2...) are therefore compiled;
# the rest come as MacPorts binaries.
set -eu

MACPORTS_VERSION="${MACPORTS_VERSION:-2.12.7}"
# The ports tree at a fixed commit of macports/macports-ports, not master: the
# same script must build the same prefix on any day, or no key describes it.
# Bumping it (with the toolchain rebuilt) is how the ports get updated.
MACPORTS_PORTS_REF="${MACPORTS_PORTS_REF:-2ac9deef304675992ec7aab469fba3334e471735}"
PREFIX=/opt/local
PORTS="python313 py313-gobject3 py313-cairo gtk4 libadwaita librsvg \
adwaita-icon-theme gsettings-desktop-schemas webp-pixbuf-loader libsdl2"

if [ "$(uname -s)" != "Darwin" ]; then
    echo "packaging/macos/install-macports.sh: for a Mac" >&2
    exit 1
fi

# MacPorts' own base, built from its release tarball (pinned and checked):
# the .pkg installer's post-install script fails on GitHub's runners.
MACPORTS_SHA256="${MACPORTS_SHA256:-5e0902802ec32ad728938d936b268a2595d171d855758b5a097d77029201bf50}"
if [ ! -x "$PREFIX/bin/port" ]; then
    TMP="$(mktemp -d)"
    TARBALL="MacPorts-$MACPORTS_VERSION.tar.gz"
    curl -fsSL --retry 3 -o "$TMP/$TARBALL" \
        "https://github.com/macports/macports-base/releases/download/v$MACPORTS_VERSION/$TARBALL"
    echo "$MACPORTS_SHA256  $TMP/$TARBALL" | shasum -a 256 -c -
    tar -xzf "$TMP/$TARBALL" -C "$TMP"
    (cd "$TMP/MacPorts-$MACPORTS_VERSION" && ./configure --prefix="$PREFIX" >/dev/null && make -j"$(sysctl -n hw.ncpu)" >/dev/null && sudo make install >/dev/null)
    rm -rf "$TMP"
fi
export PATH="$PREFIX/bin:$PREFIX/sbin:$PATH"
[ -n "${GITHUB_PATH:-}" ] && printf '%s\n%s\n' "$PREFIX/bin" "$PREFIX/sbin" >> "$GITHUB_PATH"

printf '%s\n' '-x11 +quartz' | sudo tee "$PREFIX/etc/macports/variants.conf" >/dev/null
# The ports tree from GitHub, at the pinned commit, indexed here: MacPorts' rsync and its HTTPS
# tarball both fail from GitHub's runners.
# A tree indexed from another commit (an older run, master) is replaced: the
# key says the prefix was built from MACPORTS_PORTS_REF.
PORTS_TREE="$PREFIX/var/macports/sources/macports-ports"
PORTS_MARK="$PORTS_TREE/.openemux-ports-ref"
if [ ! -f "$PORTS_TREE/PortIndex" ] || [ "$(cat "$PORTS_MARK" 2>/dev/null)" != "$MACPORTS_PORTS_REF" ]; then
    sudo rm -rf "$PORTS_TREE"
    sudo mkdir -p "$PORTS_TREE"
    curl -fsSL --retry 5 "https://github.com/macports/macports-ports/archive/$MACPORTS_PORTS_REF.tar.gz" \
        | sudo tar -xzf - -C "$PORTS_TREE" --strip-components 1
    (cd "$PORTS_TREE" && sudo "$PREFIX/bin/portindex" >/dev/null)
    printf '%s\n' "$MACPORTS_PORTS_REF" | sudo tee "$PORTS_MARK" >/dev/null
fi
printf '%s\n' "file://$PORTS_TREE [default]" | sudo tee "$PREFIX/etc/macports/sources.conf" >/dev/null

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
