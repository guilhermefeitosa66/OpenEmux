#!/bin/sh
# Make the development venv fit to run the app, then precompile the sources.
#
#   scripts/dev_ready.sh <venv-dir> <python>
#
# `make run` calls this before every start. It is quick when nothing changed
# (two interpreter checks, a hash and a compileall that finds every .pyc fresh)
# and it repairs the venv when something did:
#
# * The venv is built from <python>, the system interpreter (/usr/bin/python3),
#   never from `python3` on PATH. A version manager (pyenv, conda, asdf) shadows
#   that name, and a venv made from it runs the app on whatever interpreter the
#   shim pointed at the day it was created -- a 3.10 venv, say, while CI and the
#   packages run 3.12+, which is markedly slower at the same code. A venv whose
#   interpreter version differs from <python>'s, or that no longer runs at all
#   (the checkout was moved), is rebuilt.
# * requirements.lock changed since the last install: reinstalled.
# * Every module is compiled ahead, so the first start after a pull does not
#   pay for parsing the whole app on the way up.
set -eu

# macOS: PyGObject and pycairo come from Homebrew (pygobject3, py3cairo), built
# against its GTK. pip-building them would need the whole introspection tool
# chain and could pick up a different GTK, so the venv sees Homebrew's
# site-packages and those two pins are left out of the install.
venv_flags=""
locked_requirements() { cat requirements.lock; }
if [ "$(uname -s)" = "Darwin" ]; then
    venv_flags="--system-site-packages"
    locked_requirements() { grep -viE '^(PyGObject|pycairo)==' requirements.lock; }
fi

venv=$1
want_python=$2
stamp="$venv/.requirements.sha256"

version_of() {
    "$1" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || true
}

want=$(version_of "$want_python")
if [ -z "$want" ]; then
    echo "dev-ready: $want_python does not run; install python3 and python3-venv (make install-sys-deps)." >&2
    exit 1
fi

have=$(version_of "$venv/bin/python3")
if [ "$have" != "$want" ]; then
    if [ -n "$have" ]; then
        echo "==> dev-ready: $venv runs Python $have, the system has $want: rebuilding it"
    else
        echo "==> dev-ready: no working $venv: creating it with $want_python ($want)"
    fi
    # Guarded: an empty name must never become `rm -rf` on the repo root.
    case "$venv" in ""|"/"|".") echo "dev-ready: refusing to remove '$venv'" >&2; exit 1 ;; esac
    rm -rf "$venv"
    "$want_python" -m venv $venv_flags "$venv"
    "$venv/bin/python3" -m pip install --quiet --upgrade pip
    rm -f "$stamp"
fi

lock_sha=$(sha256sum requirements.lock | cut -d' ' -f1)
if [ ! -f "$stamp" ] || [ "$(cat "$stamp")" != "$lock_sha" ]; then
    echo "==> dev-ready: installing requirements.lock into $venv"
    locked_requirements > "$venv/.requirements.txt"
    "$venv/bin/python3" -m pip install --quiet -r "$venv/.requirements.txt"
    echo "$lock_sha" > "$stamp"
fi

"$venv/bin/python3" -m compileall -q -j 0 src/openemux > /dev/null
