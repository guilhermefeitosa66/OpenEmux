# OpenEmux Makefile

# Windows (MSYS2 UCRT64) vs Linux. MSYS2's make inherits OS=Windows_NT from
# Windows itself, which is what makes this detection work from inside the
# UCRT64 shell. Only the interpreter and the vendored RetroArch differ -- every
# recipe below is POSIX sh, and MSYS2 supplies sh, find, xargs and sha256sum.
#
# There is no venv on Windows: PyGObject cannot be pip-built under MSYS2, so
# the whole dependency set comes from pacman and a venv would only hide it.
ifeq ($(OS),Windows_NT)
VENV :=
PYTHON := python
RETROARCH_VENDOR := vendors/RetroArch-Win64/retroarch.exe
else
VENV := .venv
PYTHON := $(VENV)/bin/python3
RETROARCH_VENDOR := vendors/RetroArch-Linux-x86_64/usr/bin/retroarch
endif

# macOS: GTK4, libadwaita and PyGObject come from Homebrew, and the venv is
# built from Homebrew's Python so it can see Homebrew's PyGObject
# (scripts/dev_ready.sh adds --system-site-packages there). /usr/bin/python3
# on a Mac is Apple's, too old and without the bindings.
UNAME_S := $(shell uname -s 2>/dev/null)
ifeq ($(UNAME_S),Darwin)
BREW_PREFIX := $(shell brew --prefix 2>/dev/null || echo /opt/homebrew)
VENV_PYTHON ?= $(BREW_PREFIX)/bin/python3
RETROARCH_VENDOR := vendors/RetroArch-macOS/RetroArch.app/Contents/MacOS/RetroArch
endif

# scripts/vendor_retroarch.py is standard library only, on purpose: it runs on
# the dev box, inside the MSYS2 shell, in the build container and on a CI runner
# that has no venv at all. Sending it through $(PYTHON) made `make
# vendor-retroarch` fail with "\.venv/bin/python3: No such file or directory" on
# every one of those -- for a script that needs nothing installed.
ifeq ($(OS),Windows_NT)
VENDOR_PYTHON := python
else
VENDOR_PYTHON := $(if $(wildcard $(VENV)/bin/python3),$(VENV)/bin/python3,python3)
endif

# The interpreter the development venv is built from: the system one, never
# `python3` from PATH, which pyenv/conda/asdf shadow. A venv made from a shim
# runs the app on whatever version it pointed at that day (a 3.10 venv was
# found running `make run` while CI and the packages run 3.12+, and the same
# code is markedly slower there). Override with `make VENV_PYTHON=... venv`.
VENV_PYTHON ?= $(if $(wildcard /usr/bin/python3),/usr/bin/python3,python3)

# `python -m pip`, never .venv/bin/pip. A console script carries the absolute
# path of the interpreter it was installed against baked into its shebang, so
# renaming or moving the checkout breaks it -- which is the state this repo is
# in today: .venv/bin/pip still points at .../pessoal/opemux/.venv, and every
# recipe that used it failed with "bad interpreter" (issue #243). The module
# form resolves through $(PYTHON) and cannot go stale.
PIP := $(PYTHON) -m pip

.PHONY: all setup setup-dev venv dev-ready run test test-affected coverage smoke lint icons lookbook lookbook-shots lookbook-check lookbook-android name-db game-facts identity-db clean install-sys-deps bootstrap check-retroarch lock-deps
.PHONY: install-sys-deps-windows install-sys-deps-macos install-sys-deps-macports vendor-retroarch vendor-retroarch-win64 verify-vendors
.PHONY: appimage appimage-clean deb rpm flatpak windows windows-clean dmg dmg-clean checksums packages packages-clean aur-git aur-release aur-publish
.PHONY: distrobox-install testenv-matrix testenv-list testenv-status testenv-rm-all
.PHONY: ubuntu-x11 ubuntu-wayland debian-x11 debian-wayland fedora-x11 fedora-wayland
.PHONY: devbox devbox-up devbox-app devbox-shot devbox-xdo devbox-res devbox-rec
.PHONY: devbox-tests devbox-seed devbox-verify devbox-view devbox-status devbox-rm devbox-wl
.PHONY: devbox-down devbox-where devbox-list devbox-base

all: setup

# Full bootstrap: from fresh clone to running (requires sudo for sys deps).
# On Windows there is no venv and no pip step -- pacman provides everything --
# so the bootstrap is the package install plus the vendored RetroArch.
#
# vendor-retroarch is part of both since issue #328: no RetroArch is committed
# to git any more, so a fresh clone that skipped it has no emulator to launch.
ifeq ($(OS),Windows_NT)
bootstrap: install-sys-deps-windows vendor-retroarch
else ifeq ($(UNAME_S),Darwin)
bootstrap: install-sys-deps-macos dev-ready vendor-retroarch
else
bootstrap: install-sys-deps venv setup vendor-retroarch
endif
	@echo ""
	@echo "✅ OpenEmux is ready! Run 'make run' to start."

# System dependencies for Ubuntu/Mint
install-sys-deps:
	sudo apt update
	sudo apt install -y libgirepository-2.0-dev libcairo2-dev pkg-config python3-dev \
		libgtk-4-dev libadwaita-1-dev gir1.2-gtk-4.0 gir1.2-adw-1 gir1.2-rsvg-2.0 \
		xvfb
	@echo "Install RetroArch/libretro cores from your distro OR run 'make vendor-retroarch'."

# System dependencies for macOS, from Homebrew (no sudo). sdl2 is how the app
# reads gamepads there (core/gamepad_backend); webp-pixbuf-loader decodes the
# WebP cover art; adwaita-icon-theme supplies the symbolic icons.
# BREW_INSTALL lets the macOS workflow pass --overwrite: a runner image ships
# its own Python links, which a plain install refuses to replace.
BREW_INSTALL ?= brew install
install-sys-deps-macos:
	$(BREW_INSTALL) python gtk4 libadwaita pygobject3 py3cairo librsvg \
		adwaita-icon-theme gsettings-desktop-schemas webp-pixbuf-loader sdl2
	@echo "RetroArch: 'make vendor-retroarch' (or RetroArch.app in /Applications)."

# The same stack from MacPorts in /opt/local, for Intel Macs, where Homebrew no
# longer pours bottles; `make dmg OPENEMUX_MACOS_DEPS=macports` builds from it.
install-sys-deps-macports:
	MACPORTS_VERSION="$(MACPORTS_VERSION)" ./packaging/macos/install-macports.sh

# System dependencies for Windows, from inside an MSYS2 UCRT64 shell.
# scripts/windows/setup-dev.ps1 installs MSYS2 itself and then runs this list;
# this target is for a developer who already has the shell open. Keep it in sync
# with the package set in that script, with the bundle roots in
# packaging/windows/msys2_packages.py and with docs/DEVELOPMENT.md
# (tests/test_ci_workflows.py checks the first two).
install-sys-deps-windows:
	pacman -S --needed --noconfirm make git \
		mingw-w64-ucrt-x86_64-gtk4 mingw-w64-ucrt-x86_64-libadwaita \
		mingw-w64-ucrt-x86_64-gobject-introspection-runtime mingw-w64-ucrt-x86_64-librsvg \
		mingw-w64-ucrt-x86_64-adwaita-icon-theme mingw-w64-ucrt-x86_64-hicolor-icon-theme \
		mingw-w64-ucrt-x86_64-gsettings-desktop-schemas mingw-w64-ucrt-x86_64-shared-mime-info \
		mingw-w64-ucrt-x86_64-webp-pixbuf-loader \
		mingw-w64-ucrt-x86_64-python mingw-w64-ucrt-x86_64-python-gobject \
		mingw-w64-ucrt-x86_64-python-cairo mingw-w64-ucrt-x86_64-python-yaml \
		mingw-w64-ucrt-x86_64-python-cryptography mingw-w64-ucrt-x86_64-python-zeroconf \
		mingw-w64-ucrt-x86_64-python-coverage mingw-w64-ucrt-x86_64-ca-certificates \
		mingw-w64-ucrt-x86_64-SDL2 mingw-w64-ucrt-x86_64-7zip

# Environment setup, from the lock files rather than from requirements*.txt.
# `pip-audit` reads the locks, so installing anything else means CI audits one
# dependency set and runs on another, and a CVE against the version pip
# actually resolved goes unseen (issue #243). requirements*.txt stay as the
# statement of intent that `make lock-deps` resolves.
#
# Both are no-ops on Windows: PyGObject cannot be pip-built
# under MSYS2, so pacman owns the whole dependency set and a venv would only
# hide it. Verify the imports instead, which is what those steps exist to buy.
ifeq ($(OS),Windows_NT)
venv:
	@echo "No venv on Windows -- MSYS2 pacman provides Python and the bindings."

setup:
	@echo "No pip step on Windows; verifying the pacman-provided stack instead."
	@$(PYTHON) scripts/check_gtk_stack.py
else ifeq ($(UNAME_S),Darwin)
venv:
	$(VENV_PYTHON) -m venv --system-site-packages $(VENV)
	$(PIP) install --upgrade pip

# Homebrew provides PyGObject and pycairo; see scripts/dev_ready.sh.
setup:
	grep -viE '^(PyGObject|pycairo)==' requirements.lock | $(PIP) install -r /dev/stdin
else
venv:
	$(VENV_PYTHON) -m venv $(VENV)
	$(PIP) install --upgrade pip

setup:
	$(PIP) install -r requirements.lock
endif

# Fetch the vendored RetroArch for this platform, verified against
# vendors/manifest.json. Neither build is committed to git: 171 MiB for Linux
# and 193 MiB for Windows, both downloaded once and unpacked into a portable
# tree under vendors/. A no-op on aarch64, where libretro publishes none.
vendor-retroarch:
	$(VENDOR_PYTHON) scripts/vendor_retroarch.py

# The *Windows* RetroArch, named rather than inferred. The target above takes
# the artifact for the host it runs on, and the Windows bundle is cross-built on
# Linux -- where "this platform" is the Linux tree, so `make vendor-retroarch`
# on a Linux box fetches that and not this. `make windows` depends on this
# target, so the download happens by itself the first time.
vendor-retroarch-win64:
	$(VENDOR_PYTHON) scripts/vendor_retroarch.py win64

# Check every vendored artifact against the manifest without downloading.
verify-vendors:
	$(VENDOR_PYTHON) scripts/vendor_retroarch.py --verify

# Development extras (coverage.py) on top of the runtime dependencies.
# On Windows coverage comes from mingw-w64-ucrt-x86_64-python-coverage, installed by
# install-sys-deps-windows, so there is nothing extra to do.
ifeq ($(OS),Windows_NT)
setup-dev: setup
	@$(PYTHON) -c "import coverage; print('OK: coverage', coverage.__version__)"
else
setup-dev: setup
	$(PIP) install -r requirements-dev.lock
endif

# Regenerate both lock files, each in its own throwaway venv.
#
# It used to be `pip freeze` against the working venv, which by now also holds
# bandit, pillow, requests, CairoSVG, pip-audit and git-filter-repo: running it
# would have written 40+ unrelated packages into the file the packages ship and
# `pip-audit` reads, and the audit would then be auditing the maintainer's
# desktop (issue #243).
#
# requirements.lock is runtime only -- it is copied into every package and the
# AppImage installs a hashed form of it, so a dev tool in there ships to users.
# requirements-dev.lock is that same set plus the dev tools, built *from* the
# runtime lock so it is always a strict superset: CI installs it and audits
# both, which is what makes "what was audited" and "what was installed" the
# same list.
lock-deps:
	@set -e; \
		tmp=$$(mktemp -d); \
		trap 'rm -rf "$$tmp"' EXIT; \
		python3 -m venv "$$tmp/run"; \
		"$$tmp/run/bin/python" -m pip install -q --upgrade pip; \
		"$$tmp/run/bin/python" -m pip install -q -r requirements.txt; \
		"$$tmp/run/bin/python" -m pip freeze --exclude pip > requirements.lock; \
		python3 -m venv "$$tmp/dev"; \
		"$$tmp/dev/bin/python" -m pip install -q --upgrade pip; \
		"$$tmp/dev/bin/python" -m pip install -q -r requirements.lock -r requirements-dev.txt; \
		"$$tmp/dev/bin/python" -m pip freeze --exclude pip > requirements-dev.lock; \
		echo "==> requirements.lock"; cat requirements.lock; \
		echo "==> requirements-dev.lock"; cat requirements-dev.lock


# Running the app. Sources the gitignored .env first so a ScreenScraper
# developer credential there reaches the app as env vars -- no need to store it
# in ~/.openemux/config.yaml (see docs/DEVELOPMENT.md).
#
# `dev-ready` runs first: it rebuilds a venv made from another Python version
# than the system's, reinstalls requirements.lock when it changed, and compiles
# the sources ahead, so a start after a pull or a Python upgrade is as quick as
# the packaged app (scripts/dev_ready.sh). Quick when nothing changed.
run: dev-ready
	set -a; [ -f .env ] && . ./.env; set +a; PYTHONPATH=src $(PYTHON) src/openemux/main.py

ifeq ($(OS),Windows_NT)
dev-ready:
	@$(PYTHON) -m compileall -q src/openemux > /dev/null
else
dev-ready:
	@scripts/dev_ready.sh "$(VENV)" "$(VENV_PYTHON)"
endif

# Run the unit test suite in parallel shards (issue 1094), each on a private
# X server, never on the developer's screen: the widget tests open real
# windows (issue #528). scripts/run_tests.py says what to install when Xvfb is
# missing. JOBS=4 sets the number of shards; TESTS=tests.test_grid picks
# modules.
TEST_JOBS = $(if $(JOBS),-j $(JOBS))
test:
	$(PYTHON) scripts/run_tests.py $(TEST_JOBS) $(TESTS)

# Only the test modules the branch's changes reach (changed test files, and
# every test file that imports a changed module), against origin/develop.
# A quick first pass, never a substitute for `make test` before a push.
test-affected:
	$(PYTHON) scripts/run_tests.py --affected $(TEST_JOBS)

# Correctness-only lint: no formatting opinions, no style rules. See the
# [tool.ruff] block in pyproject.toml for what is selected and why.
lint:
	$(PYTHON) -m ruff check .

# Run the unit test suite under coverage.py and print the report
# (needs `make setup-dev`; configuration lives in pyproject.toml)
# The shards measure in --parallel-mode; the runner combines the data and
# `coverage report` enforces fail_under on the whole of it.
coverage:
	$(PYTHON) scripts/run_tests.py --coverage $(TEST_JOBS)

# Start the real app, wait for its window and quit -- the check the unit suite
# cannot make, since it never constructs an Adw.Application (issue #242). Runs
# against a throwaway HOME, so it never touches ~/.openemux. Needs a display;
# under `xvfb-run -a` it needs no desktop at all, which is how CI runs it.
smoke:
	$(PYTHON) scripts/smoke_start.py

# Regenerate the game-name database (issue #184) from a local checkout of
# the artwork mirror. MIRROR/DATS are overridable:
#   make name-db MIRROR=../openemux-artwork DATS=/path/to/dats
name-db:
	$(PYTHON) tools/generate_name_db.py --mirror $(or $(MIRROR),../openemux-artwork) \
		$(if $(DATS),--dats $(DATS),) --output src/openemux/data/games.db.zip

# Regenerate the offline game info database (issue 1217) from a checkout of
# libretro-database (a sparse one with metadat/ is enough; see the tool's
# docstring). Reads files only, no network:
#   make game-facts LIBRETRO_DB=/path/to/libretro-database
game-facts:
	$(PYTHON) tools/build_game_facts.py $(or $(LIBRETRO_DB),../libretro-database)

# Build the No-Intro / Redump dump list (issue 1211) from a folder of Logiqx
# DAT files downloaded by hand. No network; the same DATs give the same file.
#   make identity-db DATS=/path/to/dats
identity-db:
	$(if $(DATS),,$(error DATS=<folder of DAT files> is required))
	$(PYTHON) tools/generate_identity_db.py --dats $(DATS) --every-console --output src/openemux/data/identity.db.zip

# Browse the symbolic icons the UI may use (Adwaita only -- see the tool's
# docstring for why the desktop's other themes are excluded).
#   make icons              browse everything
#   make icons FILTER=view  open on a filter
icons:
	PYTHONPATH=src $(PYTHON) tools/icon_browser.py $(FILTER)

# The design lookbook (issue 1246), docs/design/ as a browsable site and its
# images generated from the real components.
#   make lookbook                       build/lookbook/index.html (offline; xdg-open it)
#   make lookbook-shots                 desktop + Big Picture images, in your own devbox
#   make lookbook-shots ONLY='desktop/toast*'   some scenes (globs over the slugs)
#   make lookbook-check                 render to a temp dir, list the images that changed
#   make lookbook-android               Compose previews of ../openemux-android -> img/android
lookbook:
	$(PYTHON) tools/lookbook_html.py $(OUT)

LOOKBOOK_GALLERY = ./devbox/devbox.sh x start >/dev/null && ./devbox/devbox.sh exec bash -c '. /openemux/devkit/lib.sh && cd "$(CURDIR)" && \
	dbus-run-session -- /usr/bin/python3 tools/lookbook_gallery.py $(foreach g,$(ONLY),--only "$(g)") $(1)'

lookbook-shots:
	@$(call LOOKBOOK_GALLERY,)

lookbook-check:
	@$(call LOOKBOOK_GALLERY,--check)

lookbook-android:
	/usr/bin/python3 tools/lookbook_android.py --build-only $(if $(ANDROID),--repo $(ANDROID),)
	./devbox/devbox.sh exec /usr/bin/python3 "$(CURDIR)/tools/lookbook_android.py" --no-build $(if $(ANDROID),--repo $(abspath $(ANDROID)),)

# -f rather than -x: the vendored Windows build is a .exe, and MSYS2 does not
# report the executable bit for it the way Linux does for an ELF.
check-retroarch:
	@echo "Checking RetroArch binary..."
	@if [ -f $(RETROARCH_VENDOR) ]; then \
		echo "Using vendored RetroArch: $(RETROARCH_VENDOR)"; \
	elif command -v retroarch >/dev/null 2>&1; then \
		echo "Using system RetroArch: $$(command -v retroarch)"; \
	elif [ -x /Applications/RetroArch.app/Contents/MacOS/RetroArch ]; then \
		echo "Using installed RetroArch.app: /Applications/RetroArch.app"; \
	else \
		echo "RetroArch not found. Run 'make vendor-retroarch' or install retroarch."; \
		exit 1; \
	fi

# --- Packaging ---
#
# Every target builds inside the container defined by
# packaging/docker/<target>.Dockerfile, so the host only needs Docker, and each
# build install-tests its own artifact. Results land in dist/.
# The AppImage additionally requires an x86_64 host. See docs/DEVELOPMENT.md.

# The three formats that bundle an emulator fetch it first (171 MiB, once):
# nothing is committed to git since issue #328, and packaging/build.sh refuses
# to start a 20-minute container build without it. The Flatpak needs none --
# it launches the host's org.libretro.RetroArch.

# Universal AppImage (Ubuntu 24.04 build container)
appimage: vendor-retroarch
	./packaging/build.sh appimage

# Debian/Ubuntu .deb — built and install-tested in an Ubuntu 24.04 container
deb: vendor-retroarch
	./packaging/build.sh deb

# Fedora .rpm — built and install-tested in a Fedora container
rpm: vendor-retroarch
	./packaging/build.sh rpm

# Arch package (.pkg.tar.zst) — built with makepkg and install-tested with
# pacman in an archlinux:base-devel container.
arch: vendor-retroarch
	./packaging/build.sh arch

# The AUR's openemux-git recipe (packaging/aur/) -- built from a clone of this
# checkout's HEAD, install-tested in the Arch image, and the PKGBUILD + .SRCINFO
# to push to the AUR written to build/aur/openemux-git/. Not part of
# `packages`, and nothing lands in dist/: it is not a release artifact.
aur-git:
	./packaging/build.sh aur

# The AUR's release recipes -- openemux, openemux-bin, openemux-appimage
# (packaging/aur/release.sh, issue #991) -- written for a published release,
# built from its GitHub downloads, install- and swap-tested in the Arch image.
# Output in build/aur/release/. `aur-publish` then pushes them to the AUR
# (AUR_SSH_PRIVATE_KEY), or with DRY_RUN=1 prints the diff and pushes nothing.
#   make aur-release TAG=v1.24.0
#   make aur-publish TAG=v1.24.0 DRY_RUN=1
# TAG is read from the environment (make exports command-line variables)
# and checked before use, so it never reaches the shell unquoted.
aur-release:
	@printf '%s\n' "$$TAG" | grep -Eqx 'v[0-9]+\.[0-9]+\.[0-9]+' || { echo "usage: make aur-release TAG=vX.Y.Z [PKGREL=N]" >&2; exit 2; }
	AUR_TAG="$$TAG" AUR_MODE=check AUR_PKGREL=$(or $(PKGREL),1) ./packaging/build.sh aur-release

aur-publish:
	@printf '%s\n' "$$TAG" | grep -Eqx 'v[0-9]+\.[0-9]+\.[0-9]+' || { echo "usage: make aur-publish TAG=vX.Y.Z [DRY_RUN=1] [PKGREL=N]" >&2; exit 2; }
	AUR_TAG="$$TAG" AUR_MODE=$(if $(filter 1,$(DRY_RUN)),dry-run,publish) AUR_PKGREL=$(or $(PKGREL),1) ./packaging/build.sh aur-release

# Flatpak bundle — built and install-tested in an Ubuntu 24.04 container.
# Also refreshes flatpak-repo/ (the ostree repo published to openemux-flatpak).
flatpak:
	./packaging/build.sh flatpak

# Windows portable .zip + installer .exe — cross-built in a Debian container.
# Runs on Linux like every other target; there is no Windows machine in the
# release path. The bundled RetroArch is fetched first (193 MiB, once).
windows: vendor-retroarch-win64
	./packaging/build.sh windows

# The app and disk image for this Mac (arm64 or x86_64). Not part of `packages`,
# which runs in Docker on Linux: the release .dmg files are built and attached by
# .github/workflows/macos.yml, dispatched by hand at release time with
# `release_tag`; see packaging/macos/build.sh.
dmg:
	./packaging/build.sh macos

# The build venv is kept with the rest of build/macos: rebuilding it is
# a few minutes of pip for nothing.
dmg-clean:
	rm -rf build/macos/dist build/macos/work build/macos/src dist/OpenEmux-*-macos-*.dmg

# One SHA256SUMS over every artifact in dist/, so a download can be verified
# with `sha256sum -c SHA256SUMS`. SHA-256 rather than MD5: MD5 collisions are
# practical, which makes it useless against a tampered file -- the one thing
# the checksum is for. One file rather than one per artifact keeps a single
# command verifying the whole release.
checksums:
	@cd dist && rm -f SHA256SUMS && \
		find . -maxdepth 1 -type f ! -name SHA256SUMS -printf '%P\n' | sort | \
		xargs -r sha256sum > SHA256SUMS && \
		echo "==> dist/SHA256SUMS" && cat SHA256SUMS

# Build all release artifacts into dist/, checksummed.
# `windows` comes before `checksums` for the same reason every other target
# does: SHA256SUMS is written over whatever is in dist/ at that moment, so an
# artifact built afterwards would ship unverifiable.
packages: appimage deb rpm arch flatpak windows checksums

appimage-clean:
	rm -rf AppDir AppDir.squashfs appimage-build appimage-builder-cache dist/*.AppImage dist/*.zsync

# The staged bundle tree, but not build/win/msys2-cache: that holds the
# downloaded MSYS2 packages, they are checksum-verified against packages.lock on
# every use, and re-fetching ~400 MiB to rebuild is a poor trade.
windows-clean:
	rm -rf build/win/extracted build/win/OpenEmux dist/OpenEmux-*-windows-x86_64.zip dist/OpenEmux-*-setup.exe

# Remove every packaged artifact
packages-clean: appimage-clean windows-clean dmg-clean
	rm -rf dist/*.deb dist/*.rpm dist/*.pkg.tar.* dist/*.flatpak dist/SHA256SUMS flatpak-repo build/aur
	@# The flatpak build runs as root inside its container, so the tree it
	@# leaves behind is root-owned and rm(1) on the host cannot touch it.
	@# Delete it the way it was created rather than reaching for sudo.
	@if [ -e .flatpak-build-dir ]; then \
		img=openemux-build-flatpak; \
		docker image inspect $$img >/dev/null 2>&1 || img=alpine; \
		docker run --rm -v "$(CURDIR)":/work -w /work $$img rm -rf /work/.flatpak-build-dir; \
	fi

# --- Test environments (distrobox) ---
#
# A container per (distro, session) pair, each one a throwaway desktop where
# the artifacts in dist/ get installed and launched the way a user would.
#
#   make distrobox-install     install distrobox itself (once, needs sudo)
#   make ubuntu-x11            bring the container up and drop into a shell
#   make fedora-wayland        same, on a nested weston session
#
# Inside, `make deb-install`, `make appimage-run`, `make flatpak-smoke` and
# friends are served by packaging/testenv/Makefile. To skip the shell and run
# them straight from here:
#
#   make ubuntu-x11 RUN="deb-install deb-smoke"
#   make testenv-matrix        smoke every format on every distro/session
#
# dist/ is bind-mounted read-only, so a test can never eat a release artifact.
# Build it first with `make packages`. Driving the matrix from a worktree,
# whose dist/ is empty? Point at the real one: DIST_DIR=/path/to/dist.
TESTENV := ./packaging/testenv/testenv.sh
DIST_DIR ?= $(CURDIR)/dist
export DIST_DIR

# Base images, overridable: `make ubuntu-x11 UBUNTU_IMAGE=ubuntu:26.04`.
# Ubuntu 24.04 is the floor the .deb targets (libadwaita >= 1.5); Debian's
# first release clearing it is 13, since bookworm ships libadwaita 1.2 and
# cannot install the package at all. The .rpm is built on the fc40 floor and
# install-tested here on a current Fedora.
UBUNTU_IMAGE ?= ubuntu:24.04
DEBIAN_IMAGE ?= debian:13
FEDORA_IMAGE ?= fedora:42
export UBUNTU_IMAGE DEBIAN_IMAGE FEDORA_IMAGE

# Every scenario worth running, in the order the matrix runs them.
TESTENVS := ubuntu-x11 ubuntu-wayland debian-x11 debian-wayland fedora-x11 fedora-wayland

distrobox-install:
	$(TESTENV) install-distrobox

# One target per scenario. With RUN= they are non-interactive, which is what
# makes the matrix (and a CI job) possible; without it you get a shell.
$(TESTENVS):
	@$(TESTENV) $(if $(RUN),run $(subst -, ,$@) $(RUN),up $(subst -, ,$@))

# Every format on every distro and session, installed and smoke-tested.
# Serial on purpose: they all compete for the same screen. Shorten the runs
# with SMOKE_SECONDS=12 when the machine is also being used for other work.
testenv-matrix:
	@rc=0; for e in $(TESTENVS); do \
	  printf '\n\033[1;35m=== %s ===\033[0m\n' "$$e"; \
	  $(MAKE) --no-print-directory $$e RUN="$(if $(SMOKE_SECONDS),SMOKE_SECONDS=$(SMOKE_SECONDS)) smoke-all" || rc=1; \
	done; exit $$rc

testenv-list:
	@$(TESTENV) list

testenv-status:
	@$(TESTENV) status

# make testenv-rm-fedora-wayland      (add PURGE=1 to drop its home too)
testenv-rm-%:
	@$(TESTENV) rm $(if $(PURGE),--purge,) $(subst -, ,$*)

testenv-rm-all:
	@$(TESTENV) rm-all $(if $(PURGE),--purge,)

# Cleaning
# --- Devbox: the app on a display nobody is looking at ---
#
# One distrobox container on the current Ubuntu LTS, running the app from THIS
# checkout on an X server of its own. `make run` puts the app on the
# developer's screen and takes the mouse and keyboard with it; this does not,
# so the app can be driven and photographed while the machine stays usable.
#
#   make devbox              bring it up and drop into a shell
#   make devbox-app          start the app on the virtual display
#   make devbox-shot         screenshot it
#   make devbox-xdo CMD='key ctrl+f'
#   make devbox-view         watch the session over VNC, when you want to look
#
# It is not packaging/testenv/: that matrix installs release artifacts on six
# distros, and borrows the real display to do it. See devbox/README.md.
# WAYLAND=1 on any of the targets below aims it at the container's headless
# Wayland session (mutter) instead of its X display: make devbox-app WAYLAND=1.
#
# One devbox per agent (issue 1089): an agent -- a pipeline worktree, a Claude
# Code session -- gets a box of its own, and removes it when its work ends:
#   make devbox-up           bring this agent's box up (any target does)
#   make devbox-down         remove it: container, Xvnc, home, display
#   make devbox-where        where its home and display are
# AGENT=<id> on any target names the box; AGENT=shared is the maintainer's :77.
DEVBOX = $(if $(WAYLAND),DEVBOX_WAYLAND=$(WAYLAND) ,)$(if $(AGENT),DEVBOX_AGENT=$(AGENT) ,)./devbox/devbox.sh

# The tools take arguments; these are the pass-throughs.
ACTION ?= start
CMD    ?=
RES    ?=
OUT    ?=

devbox:
	@$(DEVBOX) enter

devbox-up:
	@$(DEVBOX) up

# make devbox-app ACTION=restart|stop|status|log
devbox-app:
	@$(DEVBOX) app $(ACTION)

# make devbox-shot OUT=/tmp/grid.png WIN=1
devbox-shot:
	@$(DEVBOX) shot $(if $(WIN),--win,) $(OUT)

# make devbox-xdo CMD='key ctrl+f'   (no CMD: show the targeted window)
devbox-xdo:
	@$(DEVBOX) xdo $(if $(CMD),$(CMD),win)

# make devbox-res RES=720x900        (no RES: list the modes)
devbox-res:
	@$(DEVBOX) res $(RES)

# make devbox-rec CMD=start|stop|status
devbox-rec:
	@$(DEVBOX) rec $(if $(CMD),$(CMD),status)

# The unit suite inside the box, in parallel shards, each on an Xvnc of its
# own, so the GTK-widget tests run instead of skipping (issue 1094).
#   make devbox-tests CMD=tests.test_grid      one module
#   make devbox-tests CMD=--coverage           the combined coverage report
#   make devbox-tests CMD=--affected           only what the branch reaches
#   make devbox-tests JOBS=4                   four shards
devbox-tests:
	@$(DEVBOX) tests $(TEST_JOBS) $(CMD)

devbox-seed:
	@$(DEVBOX) seed $(if $(WIPE),--wipe,)

devbox-verify:
	@$(DEVBOX) verify

# make devbox-wl ACTION=start|stop|status   the headless Wayland session itself
devbox-wl:
	@$(DEVBOX) wl $(ACTION)

devbox-view:
	@$(DEVBOX) view

devbox-status:
	@$(DEVBOX) status

# PURGE=1 also drops the container's home, and with it the throwaway
# ~/.openemux, the synthetic library and every capture taken so far.
devbox-rm:
	@$(DEVBOX) rm $(if $(PURGE),--purge,)

# The end of an agent's work: its container, Xvnc, home and display, gone.
# On the shared box it only stops it.
devbox-down:
	@$(DEVBOX) down

devbox-where:
	@$(DEVBOX) where

devbox-list:
	@$(DEVBOX) list

devbox-base:
	@$(DEVBOX) base

# The VENV guard matters: on Windows VENV is empty, and an unguarded
# `rm -rf $(VENV)` would expand to a bare `rm -rf` in the repo root.
clean:
	@if [ -n "$(VENV)" ]; then rm -rf $(VENV); fi
	find . -type d -name "__pycache__" -exec rm -rf {} +
