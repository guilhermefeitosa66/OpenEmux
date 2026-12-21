#!/bin/sh
# The Intel toolchain: /opt/local as packaging/macos/install-macports.sh builds
# it, compiled once and reused, so the Intel leg of .github/workflows/macos.yml
# does not spend an hour compiling GTK at every release (issue 1407).
#
#   packaging/macos/macports-toolchain.sh key          # the key of the current recipe
#   packaging/macos/macports-toolchain.sh pack <dir>   # /opt/local -> <dir>/<asset>.tar.zst + .sha256
#   packaging/macos/macports-toolchain.sh install      # prebuilt if the lock matches, else compile
#
# .github/workflows/macos-toolchain.yml runs `pack` and publishes the archive
# on the pre-release macos-toolchain-<key> of this repository. The key and the
# archive's SHA256 are then pinned in packaging/macos/macports-toolchain.lock,
# and `install` uses the archive only when the key matches the recipe and the
# file matches the pinned hash: never a hash fetched next to the file.
#
#   key matches, hash matches   -> extracted to /opt/local, a few minutes
#   no lock entry for this key  -> warning, compiled from source as before
#   download fails              -> warning, compiled from source as before
#   hash does not match         -> error, nothing extracted, nothing compiled
#
# The key is <arch>-macos<major>-<hash of install-macports.sh and its pins>.
# The runner image version is left out on purpose: GitHub refreshes images
# weekly, and what the binaries depend on is the architecture and the macOS
# major they were built for, which are both in it.
set -eu

HERE="$(cd "$(dirname "$0")" && pwd)"
# Overridable for the tests in tests/test_ci_workflows.py; nothing else sets them.
ROOT="${MACPORTS_ROOT:-/}"
LOCK="${MACPORTS_TOOLCHAIN_LOCK:-$HERE/macports-toolchain.lock}"
FROM_SOURCE="${MACPORTS_FROM_SOURCE:-$HERE/install-macports.sh}"
SUDO="${SUDO-sudo}"
PREFIX="${ROOT%/}/opt/local"

sha256() {
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum "$@" | cut -d' ' -f1
    else
        shasum -a 256 "$@" | cut -d' ' -f1
    fi
}

key() {
    arch="${MACPORTS_ARCH:-$(uname -m)}"
    major="${MACPORTS_MACOS_MAJOR:-$(sw_vers -productVersion | cut -d. -f1)}"
    # The recipe, plus any pin overridden from the environment.
    recipe="$({
        cat "$HERE/install-macports.sh"
        echo "MACPORTS_VERSION=${MACPORTS_VERSION:-}"
        echo "MACPORTS_SHA256=${MACPORTS_SHA256:-}"
        echo "MACPORTS_PORTS_REF=${MACPORTS_PORTS_REF:-}"
    } | sha256 | cut -c1-12)"
    echo "$arch-macos$major-$recipe"
}

asset() {
    echo "openemux-macports-$1.tar.zst"
}

lock_value() {
    sed -n "s/^$1=//p" "$LOCK" 2>/dev/null | head -n 1
}

tmp=""
from_source() {
    echo "::warning title=Intel toolchain::$1 Compiling the MacPorts stack from source (over an hour). Run the 'macOS toolchain' workflow and pin its key and hash in packaging/macos/macports-toolchain.lock (docs/DEVELOPMENT.md, \"Refreshing the Intel toolchain\")."
    [ -n "${tmp:-}" ] && rm -rf "$tmp"
    exec "$FROM_SOURCE"
}

cmd_pack() {
    out="${1:?pack <dir>}"
    k="$(key)"
    test -x "$PREFIX/bin/port" || { echo "no MacPorts in $PREFIX to pack" >&2; exit 1; }
    # Sources and build trees are only needed while compiling.
    $SUDO rm -rf "$PREFIX/var/macports/distfiles" "$PREFIX/var/macports/build"
    mkdir -p "$out"
    file="$out/$(asset "$k")"
    $SUDO tar -C "$ROOT" -cf - opt/local | zstd -q -T0 -10 -o "$file"
    sum="$(sha256 "$file")"
    # The `sha256sum -c` format; the lock takes only the hash.
    echo "$sum  $(asset "$k")" > "$file.sha256"
    echo "key=$k"
    echo "sha256=$sum"
    ls -l "$file"
}

cmd_install() {
    k="$(key)"
    pinned_key="$(lock_value key)"
    pinned_sha="$(lock_value sha256)"
    if [ -z "$pinned_key" ] || [ -z "$pinned_sha" ]; then
        from_source "No prebuilt toolchain is pinned (the lock is empty)."
    fi
    if [ "$pinned_key" != "$k" ]; then
        from_source "The pinned toolchain is $pinned_key, this recipe is $k."
    fi
    tmp="$(mktemp -d)"
    trap 'rm -rf "$tmp"' EXIT
    name="$(asset "$k")"
    if ! gh release download "macos-toolchain-$k" --pattern "$name" --dir "$tmp"; then
        from_source "Could not download $name from the release macos-toolchain-$k."
    fi
    actual="$(sha256 "$tmp/$name")"
    if [ "$actual" != "$pinned_sha" ]; then
        echo "::error title=Intel toolchain::$name has SHA256 $actual, the lock pins $pinned_sha. Not using it: replace the release asset or re-pin the lock after rebuilding the toolchain."
        exit 1
    fi
    echo "==> prebuilt toolchain $k (SHA256 checked against the lock)"
    $SUDO mkdir -p "$ROOT"
    zstd -q -dc "$tmp/$name" | $SUDO tar -xpf - -C "$ROOT"
    if [ -n "${GITHUB_PATH:-}" ]; then
        printf '%s\n%s\n' "$PREFIX/bin" "$PREFIX/sbin" >> "$GITHUB_PATH"
    fi
    if [ -z "${MACPORTS_ROOT:-}" ]; then
        # The stack build.sh needs, present and loadable.
        "$PREFIX/bin/python3.13" -c "import gi; gi.require_version('Gtk', '4.0'); gi.require_version('Adw', '1'); print('PyGObject', gi.__version__)"
    fi
}

case "${1:-}" in
    key) key ;;
    pack) shift; cmd_pack "$@" ;;
    install) cmd_install ;;
    *) echo "usage: $0 key | pack <dir> | install" >&2; exit 2 ;;
esac
