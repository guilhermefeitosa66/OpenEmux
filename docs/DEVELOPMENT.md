# OpenEmux — Developer Guide

Everything you need to hack on OpenEmux, run the tests, and build the release
artifacts. For user-facing install instructions, see the main
[README](../README.md#download--install).

## Table of contents

- [Requirements](#requirements)
- [Project layout](#project-layout)
- [Running from source](#running-from-source)
- [Running it without taking the screen](#running-it-without-taking-the-screen)
- [The in-game controls live inside RetroArch](#the-in-game-controls-live-inside-retroarch)
- [Developing on Windows](#developing-on-windows)
  - [Gamepads: two backends, one token vocabulary](#gamepads-two-backends-one-token-vocabulary)
- [Developing on macOS](#developing-on-macos)
- [Tests](#tests)
  - [Lint](#lint)
  - [Dependencies and the lock files](#dependencies-and-the-lock-files)
  - [Supply chain](#supply-chain)
- [Building the packages](#building-the-packages)
  - [AppImage](#appimage)
  - [Debian / Ubuntu (`.deb`)](#debian--ubuntu-deb)
  - [Fedora (`.rpm`)](#fedora-rpm)
  - [Flatpak](#flatpak)
  - [Windows (portable zip + installer)](#windows-portable-zip--installer)
  - [macOS (.dmg, beta)](#macos-dmg-beta)
  - [Building for ARM without an ARM machine](#building-for-arm-without-an-arm-machine)
  - [What ARM does not get](#what-arm-does-not-get)
  - [Build everything](#build-everything)
  - [Checksums](#checksums)
  - [Package CI](#package-ci)
- [Testing the packages on other distros](#testing-the-packages-on-other-distros)
- [How the packages are laid out](#how-the-packages-are-laid-out)
- [The website](#the-website)
- [Cutting a release](#cutting-a-release)

## Requirements

- **Python ≥ 3.10**
- **GTK 4** and **libadwaita ≥ 1.5** (the UI uses `Adw.AboutDialog` and
  `Adw.NavigationSplitView`). This is the hard floor — Ubuntu 22.04 (libadwaita
  1.1) cannot run OpenEmux.
- **PyGObject** and **pycairo** — installed from system packages, not pip, so the
  GObject-introspection typelibs match the system GTK.
- **Docker** — required to build any of the distributable packages.

## Project layout

```
src/openemux/
  core/     non-UI logic (config, scanner, launcher, cover sync, update check, …)
            core/share/ is Share nearby; its wire format is specified in
            docs/share-protocol.md, which the Android app is written against
            core/netplay_check.py is Play together's check before RetroArch
            connects; both apps follow docs/NETPLAY_PROTOCOL.md
  ui/       GTK4/Adwaita widgets (window, grid, preferences, …)
  i18n/     translations (tr(locale, key) + one Python module per locale)
tests/      unittest suite — the core modules plus the UI logic that imports
            cleanly headless; needs the GTK4 typelibs, see Tests below
packaging/
  build.sh  entry point: `packaging/build.sh {appimage|deb|rpm|flatpak|windows}`
  docker/   one Dockerfile per target — the build toolchains
  appimage/ AppImage recipe + in-container build script + bundle entry point
  deb/      in-container .deb build/test script
  rpm/      .rpm spec + in-container build/test script
  flatpak/  Flatpak manifest + its module manifests + in-container build script
  windows/  MSYS2 bundle staging, the NSIS installer script, the package lock
  common/   shared by every format: install layout, launcher, desktop entry,
            AppStream metainfo, DEP-5 copyright
docs/       this guide, PRODUCT.md, the share and netplay protocols, README and AppStream images
```

See [`CLAUDE.md`](../CLAUDE.md) for a deeper tour of the module responsibilities
and data flows.

## Running from source

```bash
git clone https://github.com/guilhermefeitosa66/OpenEmux.git
cd OpenEmux

# Install system deps (GTK4, Adwaita, PyGObject — needs sudo), create the venv,
# and install Python packages. Equivalent to install-sys-deps + venv + setup.
make bootstrap

# Run the app
make run
```

`make run` first runs `make dev-ready` (`scripts/dev_ready.sh`), which takes a
fraction of a second when nothing changed. It keeps the development venv on
the **system** Python (`/usr/bin/python3`, or `VENV_PYTHON=...`): a `.venv`
built from another version (typically through a pyenv/conda/asdf shim on
`PATH`) is rebuilt, `requirements.lock` is reinstalled when it changed, and the
sources are compiled ahead. An old 3.10 venv made the app visibly slower in
development than the packaged builds, which run 3.12+.

`make install-sys-deps` targets Debian/Ubuntu (`apt`). On Fedora, install the
equivalents (`gtk4`, `libadwaita`, `python3-gobject`, `python3-cairo`,
`python3-pyyaml`, `librsvg2`, `gobject-introspection`, and
`xorg-x11-server-Xvfb` for the tests) with `dnf`, then run `make venv setup`.
On Arch the test display is `xorg-server-xvfb`.

RetroArch is resolved at launch from
`vendors/RetroArch-Linux-x86_64/usr/bin/retroarch` (fetched by `make
bootstrap`), a system `retroarch`, or a configured path — check with
`make check-retroarch`.

## Running it without taking the screen

`make run` opens the app on your desktop and takes the mouse and keyboard with
it. That is what you want when you are the one looking. It is exactly what you
do not want when something else is driving — an assistant checking a change has
to click, type, resize and screenshot, and the machine is unusable until it is
done.

[`devbox/`](../devbox/README.md) is one [distrobox] container on the current
Ubuntu LTS with an X server of its own (Xvnc, headless), running the app **from
this checkout**:

```bash
make devbox-up                          # create it (first run: a few minutes)
make devbox-app                         # start the app on the virtual display
make devbox-app ACTION=restart          # after editing the source — it is live
make devbox-shot OUT=/tmp/grid.png      # capture it (WIN=1 for the window alone)
make devbox-xdo CMD='key ctrl+f'        # drive it
make devbox-res RES=520x900             # narrow, for the adaptive layout
make devbox                             # a shell inside, tools on PATH
```

Your session is untouched throughout. When you *do* want to watch,
`make devbox-view` opens a VNC viewer on it.

The container keeps a `$HOME` of its own, so `~/.openemux` in there is
throwaway and your real config and library are never opened. It opens on a
synthetic library — placeholder ROMs with real No-Intro names across eight
consoles, the rest of the consoles empty on purpose — with the bootstrap marked
done, so the app goes straight to the main window instead of downloading every
libretro core. `make devbox-app ACTION=start` with `--first-boot`, or
`DEVBOX_ROMS=~/games/roms` at create time, ask for the real versions of both.

Because it tracks the current LTS rather than the 24.04 the packages target, it
is also a second stack to run the suite against: GTK 4.22 / libadwaita 1.9 in
the container against 4.14 / 1.5 on a Mint 22.3 host, for instance.

```bash
make devbox-tests                       # the whole suite, in there
make devbox-verify                      # is the container able to run the app?
make devbox-status
make devbox-rm PURGE=1                  # throw it away, home and all
```

This is **not** the packaging matrix below: that installs release artifacts on
six distros and borrows your real display to do it. The devbox runs the source,
on a display nobody is looking at. Its README documents the handful of things
that were surprising enough to write down — distrobox shares the host's `/tmp`,
network *and* PID namespace, and each of those is a way for a container to
reach out and touch the session it is meant to leave alone.

## The in-game controls live inside RetroArch

A game always plays in **RetroArch's own window**. Its controls — close, menu,
pause, reset, slow motion, fast-forward, turbo, save/load state, volume,
fullscreen, hide — are a bar RetroArch draws itself, as an input overlay
(issue #469). Until then they lived in a libadwaita "game window" that
captured RetroArch's X11 window with `XReparentWindow`; that window, its
preference and the XWayland forcing it needed are gone.

The pieces:

| Piece | Where | What it does |
| --- | --- | --- |
| The bar | [`data/overlay/openemux-bar.cfg`](../src/openemux/data/overlay/openemux-bar.cfg) + PNGs | One overlay page per combination of the toggles and shown/hidden; each button fires a RetroArch hotkey, and a toggle also swaps to the page with the other icon (`pause_toggle\|overlay_next`). |
| Its generator | [`scripts/build_overlay.py`](../scripts/build_overlay.py) | Renders the PNGs from SVG paths and writes the `.cfg`. The output is committed; run it again after changing the bar: `/usr/bin/python3 scripts/build_overlay.py` (it needs GdkPixbuf's SVG loader). |
| The margin | [`data/overlay/margin.glsl`](../src/openemux/data/overlay/margin.glsl) / `.slang` | A last shader pass that shrinks the game so the bar does not cover it. |
| The launch | [`core/overlay_bar.py`](../src/openemux/core/overlay_bar.py) | The overlay overrides, and `prepare_shaders`: a folder holding exactly two presets — the console's own shader with and without the margin — that `video_shader_dir` points at, so the hide/show buttons' `shader_next` gives the space back to the game. |
| The title | [`core/window_title.py`](../src/openemux/core/window_title.py) | Renames RetroArch's window to `<game> — <core> · RetroArch` over X11 and keeps it that way. |

Three constraints that are easy to break:

- **The bar's height is said in three places** — `STRIP` in the generator,
  `overlay_bar.MARGIN`, and `MARGIN` in both shaders. `tests/test_overlay_bar.py`
  fails if they disagree; a mismatch cuts the game or makes it resample.
- **A console shader's last pass must render at the viewport.** Appending the
  margin makes it an intermediate pass, and an intermediate pass with no scale
  of its own renders at the *console's* resolution — dot grids and CRT masks
  vanish. `prepare_shaders` rewrites its scale to the shrunk viewport.
- **RetroArch runs as an X client wherever there is an X display** (XWayland
  included): the launcher strips the Wayland pointers and pins
  `input_driver = "x"`. That is the setup the bar was validated on — the X
  input driver is what delivers its clicks — and the only one where the window
  can be retitled. The library itself is left on whatever backend GTK picks.
- **A preset only loads on the driver whose format it is written in** —
  `.glslp` on `gl`, `.slangp` on `glcore`/`vulkan` — and a GPU core can make
  RetroArch *switch* driver mid-launch (the N64 cores go from `gl` to
  `glcore`; a `.glslp` there is a black screen). So the launch starts on the
  driver the core will ask for: [`core/hw_driver.py`](../src/openemux/core/hw_driver.py)
  predicts it from what the core asked for last time (read back from its log),
  a short table, and the `.info`'s `required_hw_api`.
- RetroArch's `input_overlay_enable_autopreferred` would swap the bar for a
  system's touch gamepad (PlayStation and PSP ship one); the launch turns it
  off.

## Tests

```bash
make test
# or directly (skips the widget tests on a desktop session, see below):
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests

# with a coverage report (needs `make setup-dev` once):
make coverage

# start the real app, wait for its window, quit (needs a display):
make smoke

# correctness-only lint (no formatting rules):
make lint
```

The suite is stdlib `unittest` and mocks the network. It covers the `core/`
modules **and** the part of `ui/` that can be exercised without a running app —
key routing, window sizing, the grid model, the retranslation pass, the context
menus — so about a fifth of the files import `gi` or a module from
`openemux.ui`. **The GTK4 and libadwaita typelibs therefore have to be
installed** (`make install-sys-deps`, or the Fedora equivalents above): without
them those files fail at import, not at assert, and `make test` is red for a
reason that has nothing to do with your change.

A *display* is a separate question, and only the tests that construct real
widgets need one. GTK does not raise when there is none — it **segfaults**,
taking the run down with no failing test to point at, which is how CI ran red
for weeks (issue #242). So `tests/gtk_display.py` asks
`Gdk.Display.get_default()` once and exposes `@needs_display`; a class that
builds widgets carries that decorator and skips itself on a headless box. CI
runs the suite under `xvfb-run`, where nothing is skipped.

On a developer's machine the display is their own screen, and a run that used
it flashed windows and stole focus for its whole length (issue #528). So
`make test` and `make coverage` go through
[`scripts/run_tests.py`](../scripts/run_tests.py), which runs the suite under
`xvfb-run -a` the way CI does — `WAYLAND_DISPLAY` unset, GDK pinned to X11, the
file-chooser portals off — so every widget test runs and nothing appears.
`make install-sys-deps` installs Xvfb (`xorg-x11-server-Xvfb` on Fedora,
`xorg-server-xvfb` on Arch); without it the run says what is missing and skips
the widget tests rather than drawing on your desktop. A bare
`python -m unittest` on a desktop session (Wayland, an X11 session, a desktop
name in the environment) skips them too, with a note saying why. Set
`OPENEMUX_TESTS_ON_DESKTOP=1` to run them on your screen anyway. Windows has no
Xvfb, and its runs are unchanged.

Add a `test_<module>.py` alongside any new core module. One file per module is
the default, not a rule: `config.py` is covered by a `test_config_<concern>.py`
family instead, which is the better shape once a module carries several
independent behaviours.

`make coverage` runs the same suite under [coverage.py](https://coverage.readthedocs.io/)
(configured in `pyproject.toml`, measuring all of `src/openemux` — an untested
module counts as 0%, so the total reflects the whole app). `fail_under` in
`[tool.coverage.report]` is a **floor, not a target**: raise it as coverage
rises, never lower it to make a red run pass. It sits at 100, which is where
the suite is, so a PR that adds a line nothing executes turns the run red in
the same PR that added it. A line that genuinely cannot run — a platform
branch this build never reaches — gets a `# pragma: no cover` with a comment
saying why, rather than a point off the floor. CI does the same and, on every
push to `develop`, refreshes the README's coverage badge by pushing
`coverage.json` to the CI-owned `badges` branch.

**Run it under a display.** The UI is measured like everything else, and the
tests that build real widgets skip themselves without a display they may use.
`make coverage` runs them on a private Xvfb display, so with Xvfb installed it
is the honest number, and the one CI enforces; a bare `coverage run` reports far
less than the suite covers.

`make smoke` runs [`scripts/smoke_start.py`](../scripts/smoke_start.py), which
is the one check the unit suite cannot make: it constructs the real
`Adw.Application`, waits for the window to become visible, and reads the
start-up log back. `main.py` does real work before GTK comes up (renderer pick,
legacy config migration, start-up logging, GTK typelib check) and no test ever
touches it, so a crash there used to reach release day (issue #242). It runs
against a throwaway `HOME` with the bootstrap pre-completed, so it never sees
your `~/.openemux` and never downloads a core. Exit codes: `0` pass, `1` fail,
`2` the check could not be made (no display, no GTK stack) — which is also a
reason not to ship.

CI runs the suite on **Python 3.10, 3.11, 3.12 and 3.13** — the floor
`pyproject.toml` declares and the `.rpm` requires — plus the smoke start under
`xvfb-run`. Package builds are a separate workflow; see
[Package CI](#package-ci).

### Lint

`make lint` runs [ruff](https://docs.astral.sh/ruff/) and CI gates on it. It is
configured for **correctness only** (`[tool.ruff.lint]` in `pyproject.toml`):
pyflakes (`F`), syntax/IO errors (`E9`), pylint's error category (`PLE`) and a
handful of bugbear rules that are bugs rather than preferences — a mutable
default argument, a `return` inside `finally` swallowing the exception, a loop
variable captured by a closure.

**No formatting rules, deliberately.** This project has no formatter and is not
getting one: nothing in that list has an opinion about quotes, line length,
import order or whitespace. What it does catch is the class of mistake a test
only finds if it happens to execute the line — cheaper than a test for the
whole class, and it still holds for the lines coverage does not reach.

An import that exists for its side effect rather than its name is kept with a
`# noqa: F401` and a sentence saying why (`main.py` imports `Gtk` because
importing it is what runs `Gtk.init()`).

### Dependencies and the lock files

| File | What it is | Who reads it |
| --- | --- | --- |
| `requirements.txt` | runtime intent, unpinned | `make lock-deps` |
| `requirements.lock` | resolved runtime pins | every package; `pip-audit`; `make setup` |
| `requirements-dev.txt` | dev-tool intent (coverage, ruff) | `make lock-deps` |
| `requirements-dev.lock` | the runtime lock **plus** the dev tools | `pip-audit`; `make setup-dev`; CI |

`make lock-deps` regenerates both, each in its own throwaway venv — never
against your working venv, which by now holds bandit, pillow, requests,
CairoSVG and git-filter-repo, none of which belong in a file the packages ship.
The dev lock is built *from* the runtime lock, so it is always a strict
superset and the two can never drift.

`make setup` and `make setup-dev` install from the **locks**, not from the
`.txt` files, so what CI runs is the same list `pip-audit` reads. They used to
differ — CI installed the unpinned `requirements.txt` while the audit read the
lock, so a CVE against the version pip actually resolved was invisible, and
`coverage` was in neither.

### Supply chain

Every GitHub Action is pinned to a **full commit SHA** with the version in a
trailing comment. A tag is mutable, and the test job holds `contents: write`
for the coverage-badge push. `.github/dependabot.yml` proposes updates weekly
for both `github-actions` and `pip`, so a pin moves through a reviewed PR
rather than by somebody remembering.

## Developing on macOS

The app runs from source on macOS (Apple Silicon and Intel) with GTK 4,
libadwaita and PyGObject from [Homebrew](https://brew.sh). This is the
development setup; the release package is a beta `.dmg` (see
[macOS (.dmg, beta)](#macos-dmg-beta)).

```bash
make bootstrap      # brew install the GTK stack and build .venv
make run
```

`make bootstrap` runs `install-sys-deps-macos` (Homebrew, no sudo), then
`dev-ready`, which builds `.venv` from Homebrew's `python3` with
`--system-site-packages`: PyGObject and pycairo come from Homebrew, built
against its GTK, and are left out of the pip install. `/usr/bin/python3` on a
Mac is Apple's and has neither.

What differs from Linux, all decided in `core/platform.py`:

- **Cores** are `.dylib`, downloaded from the buildbot's `apple/osx/<arch>`
  tree (`arm64` or `x86_64`; the apple tree spells ARM `arm64`). A config
  carrying another platform's default cores URL is corrected on start.
- **RetroArch** is an app bundle. The order is the configured binary, `PATH`,
  the vendored `vendors/RetroArch-macOS/RetroArch.app`, then
  `/Applications/RetroArch.app` or `~/Applications/RetroArch.app`.
  `make vendor-retroarch` fetches `RetroArch-macOS-openemux.dmg`, RetroArch
  1.22.2 with OpenEmux patches (the `macos-universal` entry of
  `vendors/manifest.json`, one bundle for Apple Silicon and Intel: libretro's
  universal `RetroArch_Metal.app` with the binary the fork's
  `openemux-macos.yml` builds, issue 1560), and unpacks its `RetroArch.app`
  with `hdiutil` and `ditto`, checked against both recorded hashes. The launch override names the
  `glcore` video driver, so shader presets resolve to `.slangp`: with `metal`,
  RetroArch 1.22 stalls in fullscreen (`core/video_driver.py`).
- **Gamepads** are read through SDL2 (`brew install sdl2`), as on Windows.
- **Reveal in Files** uses Finder (`open -R`); no freedesktop `.desktop`
  entry is written.

**Tests.** There is no Xvfb, so a test run on a Mac skips the widget tests
rather than opening windows on your screen (`tests/gtk_display.py`);
`OPENEMUX_TESTS_ON_DESKTOP=1` runs them there anyway. The core suite runs as
on Linux: `PYTHONPATH=src .venv/bin/python -m unittest discover -s tests`. The
window tests and the coverage floor are checked in Linux CI. Tests that only
make sense on a filesystem storing raw bytes (non-UTF-8 ROM names, which APFS
refuses) are skipped with `raw_byte_names` from `tests/platform_marks.py`.

The release package is a `.dmg`: see [macOS (.dmg, beta)](#macos-dmg-beta).
Not checked yet against the real macOS RetroArch: gamepad button numbering and
its command channel.

## Developing on Windows

Development happens on Linux; this environment exists so the Windows port
(issue #118) can be written and exercised on the platform it targets. It is a
bootstrap, not the long-term workflow -- once the portable `.zip` exists it
carries its own GTK4 and Python, and a clean Windows machine with no MSYS2 is
the better test target.

GTK 4, libadwaita, Python and the GObject bindings all come from MSYS2's
**UCRT64** environment, which is the only practical source of that stack on
Windows -- and the same pacman repository the shipped bundle is assembled from,
so what runs here and what we ship share one ABI. (Until October 2026 this was
MINGW64; MSYS2 then dropped GTK 4 and libadwaita from it, and UCRT64 is the
environment MSYS2 recommends -- same GCC toolchain, linked against the C runtime
Windows 10+ ships. See issue #527.)

A machine set up before that move still has the old `mingw-w64-x86_64-*`
packages. Re-running `setup-dev.ps1` installs the UCRT64 set beside them, and
`dev-shell.cmd` opens a UCRT64 shell from then on; the old set can be removed
with `pacman -Rns $(pacman -Qq | grep '^mingw-w64-x86_64-')` once nothing needs
it. Nothing removes it automatically.

```powershell
powershell -ExecutionPolicy Bypass -File scripts\windows\setup-dev.ps1
```

That installs MSYS2 (pinned and SHA256-verified, straight from the
msys2-installer releases), runs `make install-sys-deps-windows`, downloads the
vendored RetroArch, and verifies the toolchain. Every step is idempotent, so
re-running it is safe and cheap. Pass `-SkipVendor` to skip the ~193 MiB
RetroArch download, and `-Msys2Root D:\msys64` to install elsewhere.

Then work from the development shell:

```
scripts\windows\dev-shell.cmd
```

Inside it, `make run`, `make test` and `make coverage` behave exactly as they do
on Linux. The system `PATH` is deliberately never modified: putting
`ucrt64\bin` on it would shadow system DLLs for every process on the machine,
so MSYS2 sets the environment up for that one shell instead.

What the setup script deliberately does **not** install, and why:

| Not installed | Why |
| --- | --- |
| Docker | Windows artifacts are built in a Linux container, on Linux |
| Inno Setup | the installer is produced on Linux too |
| A Windows-native Python | it cannot import MSYS2's PyGObject |
| A second `make` | MSYS2 supplies it; another on `PATH` is the classic "works in cmd, fails in ucrt64" bug |

There is **no venv on Windows**: PyGObject cannot be pip-built under MSYS2, so
pacman owns the whole dependency set and a venv would only hide it. `make venv`
and `make setup` are therefore no-ops that verify the pacman-provided stack
(`scripts/check_gtk_stack.py`) instead of installing anything.

`make install-sys-deps-windows` is the package list, for a developer who already
has the shell open. Keep it, the list in `setup-dev.ps1`, and this section in
sync. Both must hold every root in `packaging/windows/msys2_packages.py`, and so
must the CI job: `tests/test_ci_workflows.py` fails the moment one of the four
drifts.

### Gamepads: two backends, one token vocabulary

A binding stored in `~/.openemux/input/<CONSOLE>.config` is a RetroArch token --
`"3"` for a button, `"+1"`/`"-1"` for an axis, `"h0up"` for a hat. A token is an
*index*, so the reader that produces it and the driver that consumes it have to
count the same way.

| | Reads | Numbering agrees with |
| --- | --- | --- |
| Linux | `/dev/input/event*` (`core/gamepad_reader.py`, `core/ui_gamepad.py`) | RetroArch's `udev` joypad driver, its default there |
| Windows | SDL2 via `ctypes` (`core/gamepad_sdl.py`) | RetroArch's `sdl2` joypad driver, which the launch override pins |

`core/gamepad_backend.py` is the only place that picks; the UI asks it and never
branches on the answer. RetroArch's default on Windows is `xinput`, whose button
order is its own, so `retroarch_launcher` writes `input_joypad_driver = "sdl2"`
into the launch-scoped `--appendconfig` -- a user's own RetroArch keeps whatever
driver they chose.

To exercise the SDL path on Linux -- which is where this project is developed,
and the only place a real controller is usually plugged in:

```bash
OPENEMUX_GAMEPAD_BACKEND=sdl2 make run
```

It needs `libSDL2-2.0.so.0` (`apt install libsdl2-2.0-0`). An unknown value
warns and falls back to the platform default rather than leaving the app with no
gamepad at all.

SDL has one event queue per process and OpenEmux reads it from two places -- the
navigator that drives the UI, and the capture reader while remapping -- so both
subscribe to a single `SdlJoystickPump` rather than polling separately, which
would make them steal each other's presses.

### Line endings

`.gitattributes` normalizes the repository to LF, because Git for Windows'
default `core.autocrlf=true` otherwise puts a `\r` in the shebang of
`packaging/**/*.sh` and `devbox/*.sh` ("bad interpreter") and in Makefile
recipes -- which breaks the *Linux* builds from a Windows checkout. The files
Windows itself runs (`*.ps1`, `*.cmd`, `*.bat`, `*.iss`) are the exception and
keep CRLF.

### Vendored RetroArch

`scripts/vendor_retroarch.py` fetches the RetroArch build for the current
platform and verifies it against `vendors/manifest.json`:

```bash
make vendor-retroarch   # download what this platform needs
make verify-vendors     # check what is already there, without downloading
```

Neither build is committed to git: 171 MiB to download for Linux and 193 MiB
for Windows, each unpacked into a portable tree under `vendors/`. `make
bootstrap` fetches the one for this platform, and `make deb` / `make rpm` /
`make appimage` / `make windows` each fetch what they bundle before starting a
container.

libretro publishes no checksums, so the first fetch of a new upstream version
records what it saw (`--record`) for review and commit; every later run
verifies against that and fails hard on a mismatch. Two hashes per artifact:
`sha256` pins the download, and `tree_sha256` pins what unpacking it produced —
which is what actually ships, and the only one `--verify` can still check once
the download cache is gone.

**Why a tree and not a binary.** RetroArch `dlopen`s its cores and resolves
`libGL`, the X11/Wayland client libraries and the host's audio stack from the
host, so no platform gets a single portable file. Upstream's Linux build is an
AppImage; what OpenEmux vendors is that image's own contents, unwrapped —
`usr/bin/retroarch` plus the 56 libraries it finds through
`RUNPATH=$ORIGIN/../lib`, the libraries byte for byte as libretro published
them. The binary itself is ours (issue 1557): RetroArch 1.22.2 with OpenEmux
patches, built by the public fork
[`openemux-retroarch`](https://github.com/guilhermefeitosa66/openemux-retroarch)
on the same Ubuntu 16.04 base, checked there against libretro's binary, and
written over it by `scripts/vendor_retroarch.py` (the entry's
`patched_binary`, pinned by its published sha256). Nothing in
RetroArch knows it was launched from an image, so unwrapping it costs nothing
and buys back the FUSE dependency, the unpacking on first launch, and a
squashfs image nested inside the OpenEmux AppImage (issue #328). An AppImage a
*user* points `runtime.retroarch.binary` at still gets the
`--appimage-extract-and-run` handling it needs.

What the patches change for a player (the fork's `CHANGES-openemux.md` has the
full list): the in-game bar's strip is kept clear by RetroArch's own viewport
(issue 1557); **the fullscreen toggle resizes the game's window in place**
instead of rebuilding the video (issue 1530), so a 3D game keeps running with
its Graphics settings when the player presses F or the bar's button. Before
that, Dolphin came back from the toggle at the console's native resolution. It
needs windowed fullscreen, which OpenEmux always turns on; on X11, Windows and
macOS. Under Wayland (only when there is no X11 display) the toggle still
rebuilds the video. The patches also add the
`SAVE_STATE_SLOT` command that the Big Picture pause menu and the starting
points save with, and that carries a game across a relaunch the player asks
for: "Restart and continue" after a Graphics setting that needs a restart, and
an input remap applied in game. On a RetroArch that is not ours (the
distribution's on ARM, or a binary the user picks), all of that is missing. The
toggle there can drop a 3D core back to its defaults, and "Restart and continue"
or a remap in game says the change applies at the next launch instead. OpenEmux
accepts those limitations: it never closes and relaunches a game behind the
player's back to work around them.

On such a RetroArch the bar's eye also has to swap shader presets to give the
strip back to the game (the margin pass), and RetroArch announces every swap:
hiding or showing the bar prints `Shader: "Controls hidden..."` over the game.
Ours keeps the strip through the viewport, so there the eye only swaps pages
and nothing is printed (issue 1573); the same holds on any RetroArch for the DS
and 3DS, and for a video driver with no shader pipeline.

### Tests that do not run on Windows

The whole suite runs on Windows -- `make test` in the development shell, and a
`windows-latest` job in [`tests.yml`](../.github/workflows/tests.yml) under the
same MSYS2 stack the bundle ships. The tests that cannot mean anything there are
marked, each with a reason:

```python
from tests.platform_marks import linux_only, posix_only

@posix_only("0o600 on the file holding the account token")
def test_the_file_is_owner_only(self):
```

`posix_only` covers file modes and `chmod`; `linux_only` covers the evdev
kernel ABI, `/proc`, the FHS install prefixes, AppImages, X11 and the uinput
device tests. Both are in [`tests/platform_marks.py`](../tests/platform_marks.py).

Far more than thirty are reported skipped there, and it is worth knowing why:
the runner has no interactive desktop, so `Gdk.Display.get_default()` comes back
`None` and every test decorated `needs_display` skips itself
([`tests/gtk_display.py`](../tests/gtk_display.py)) -- several hundred of them.
The Windows job therefore covers the core and the packaging, not the widgets.
The Linux matrix runs those under `xvfb`, and the widgets are looked at by hand
in the devbox.

Skipping these is not lowering the bar -- what they assert *is* a Linux
behaviour, and asserting it on Windows would only be asserting that Windows is
Windows. But a mark is a claim, so make it the narrowest one that fits (a
method, not its class) and say which platform behaviour is at stake. A bare
"skipped on Windows" leaves the next reader unable to tell a platform truth
from a bug nobody got around to fixing.

## Building the packages

All artifacts build **inside Docker** and land in `dist/`. Each package
script not only builds but also **install-tests** the result in a clean
container (dependency resolution via apt/dnf plus a GTK4/Adwaita import smoke
test), so a green run means the package actually installs and imports.

Every Linux artifact is built **for the architecture of the machine building
it**, on x86_64 and on aarch64. That is not a limitation waiting to be lifted:
an AppDir is assembled out of one architecture's debs and runs nowhere else,
and `dpkg` and `rpmbuild` stamp what they are running on. Build ARM on ARM --
CI has a runner for it, and `PLATFORM=` below emulates one when you do not.

### AppImage

Universal, runs on any recent distro.

```bash
make appimage
# -> dist/OpenEmux-<version>-x86_64.AppImage   (or -aarch64 on an ARM host)
```

The recipe is written for x86_64 and rendered for the host by
[`packaging/appimage/arch_recipe.py`](../packaging/appimage/arch_recipe.py):
four values differ -- `AppImage.arch`, `apt.arch`, the library triplet, and the
apt archive host (`ports.ubuntu.com` serves ARM, `archive.ubuntu.com` does not
carry it at all) -- and the ninety-line package list does not. On x86_64 the
render is byte-identical to the file in git. Every substitution asserts how
many times it matched, so a recipe edit that moves an anchor fails the build
rather than quietly producing an x86_64 recipe on an ARM machine.

### Debian / Ubuntu (`.deb`)

Targets **Ubuntu 24.04 LTS and newer**. Built and tested in an `ubuntu:24.04`
container; `apt` pulls the GTK4/Adwaita dependencies.

```bash
make deb
# -> dist/openemux_<version>_amd64.deb   (or _arm64 on an ARM host)
```

### Fedora (`.rpm`)

Targets **Fedora 40 and newer**. Built and tested in a Fedora container.

```bash
make rpm
# -> dist/openemux-<version>-1.fc<NN>.x86_64.rpm   (or .aarch64 on an ARM host)
```

Override the build image if needed, e.g. `RPM_BUILD_IMAGE=fedora:42 make rpm`
or `DEB_BUILD_IMAGE=ubuntu:25.04 make deb`.

### Flatpak

Builds a single-file bundle (`flatpak install ./OpenEmux-<version>.flatpak`;
the GNOME runtime is pulled from the user's configured remote), and refreshes
the ostree repo under `flatpak-repo/` that the separate
[`openemux-flatpak`](https://github.com/guilhermefeitosa66/openemux-flatpak)
repository publishes for `flatpak update`-able installs. The first run
downloads the GNOME runtime + SDK inside the container (a few GB).

The Flatpak **bundles its own RetroArch** (issue 1558): the manifest's
`retroarch` module builds RetroArch 1.22.2 with OpenEmux patches from the fork
[`guilhermefeitosa66/openemux-retroarch`](https://github.com/guilhermefeitosa66/openemux-retroarch)
at a pinned tag and commit, so the build also fetches that repository and
compiles it (about a minute on eight cores, a few on a CI runner, and the
same on the aarch64 leg). Games run in it inside the sandbox, and OpenEmux
downloads the cores into the sandbox's own `config/retroarch/cores`, as on
every other format. Nothing needs Flathub's `org.libretro.RetroArch` any more;
on its first start the new build copies a user's `system/`, `saves/`,
`states/` and `config/` from it once, without changing it.

```bash
make flatpak
# -> dist/OpenEmux-<version>.flatpak  (+ flatpak-repo/)
# -> dist/OpenEmux-<version>-aarch64.flatpak on an ARM host
```

The x86_64 bundle keeps its unsuffixed name because it is a published release
asset that links point at; only the ARM one is suffixed, so the two do not
overwrite each other in `dist/`.

### Windows (portable zip + installer)

Cross-built on Linux, in Docker, like every other artifact -- there is no
Windows machine anywhere in the release path. Three pieces make that work, and
none of them is Wine:

- the **mingw-w64 cross compiler** turns `openemux-launcher.c` into
  `OpenEmux.exe`, the small GUI binary that points the runtime at the bundle and
  starts Python;
- **MSYS2 packages** (the UCRT64 environment) supply GTK 4, libadwaita and
  Python already compiled for Windows. They are downloaded and unpacked, never built;
- **NSIS** has a native Linux build, so `makensis` compiles the installer as an
  ordinary Linux program. (Issue #118 proposed Inno Setup; its compiler is a
  32-bit Windows binary, which would have dragged Wine and an i386 architecture
  into an otherwise self-contained Debian image.)

```bash
make windows            # fetches vendors/RetroArch-Win64 (~202 MiB, RetroArch 1.22.2 with OpenEmux patches) the first time
# -> dist/OpenEmux-<version>-windows-x86_64.zip
# -> dist/OpenEmux-<version>-setup.exe
```

The installer installs **per user**, under `%LOCALAPPDATA%\Programs\OpenEmux`, so
it never raises a UAC prompt. That is not only convenience: OpenEmux downloads
libretro cores into its own directory on first boot, and under `Program Files`
that write would fail for a standard user -- the app would install cleanly and
then be unable to launch a game.

#### Portable mode

The two artifacts carry the same tree but one file: the `.zip` has
`portable.txt` beside `OpenEmux.exe` (copied from `packaging/windows/`, removed
again before NSIS runs; `build.sh` fails if the zip lacks it or the installer
bundle has it). When the app finds the marker at start
(`core/paths.portable_root()`), everything it writes stays in the unzipped
folder and nothing reaches `%USERPROFILE%`, `%APPDATA%` or `%LOCALAPPDATA%`:

```
OpenEmux\
  OpenEmux.exe
  portable.txt
  data\
    openemux\   the config dir: settings, library, playlists, input, saves, states, BIOS
    roms\       the default ROM folder (covers under roms\covers\)
    cache\      XDG_CACHE_HOME: bytecode, artwork-manager scratch, fontconfig, pixbuf loaders
    config\     XDG_CONFIG_HOME   share\  XDG_DATA_HOME   state\  XDG_STATE_HOME
    tmp\        TEMP and TMP
```

OpenEmux's own roots follow `core/paths.py`; `core/portable.py` sets the XDG
variables, `TEMP`/`TMP` and a fontconfig wrapper (MSYS2's `fonts.conf` names
`%LOCALAPPDATA%\fontconfig\cache` first) from `main.prepare_process()`, before
GTK is imported. Without the marker, the installer keeps `%USERPROFILE%\.openemux`
and `%USERPROFILE%\games\roms` exactly as before. The bundled RetroArch already
runs portable on both.

Paths inside the portable folder are stored **relative** to it, with forward
slashes (`data/roms/SFC/game.sfc`), so the folder can move to another drive
letter or place: `core/paths.to_stored_path` / `from_stored_path` convert at the
disk boundary of every store that persists a path -- the path keys of
`config.yaml` (`config.PATH_SETTINGS`), the `.list` files (console playlists,
favorites, collections, through `read_path_lines` / `write_path_lines`) and the
stores keyed by ROM path (`cores.config`, `shaders.config`,
`cartridge_colors.config`, `play_history.json`, `play_sessions.json`). In memory
every path stays absolute, so lookups against the scanner's paths are unchanged. A path outside
the folder (a ROM folder on another disk) stays absolute; an absolute path left
by an older portable config is moved under the current folder when its old
location is gone or is another portable folder (a copy made with the original
still plugged in). Without the marker both helpers are the identity, so the
installer and Linux write exactly what they always did. The RetroArch overrides
written at launch still get absolute paths, computed from the current folder.

#### The pinned MSYS2 runtime

`packaging/windows/packages.lock` names every MSYS2 package the bundle ships,
with its version and SHA-256. MSYS2 is a rolling repository, so resolving
dependencies against the live index at build time would mean the artifact
quietly changed from one afternoon to the next and a GTK regression could not be
bisected. Between updates every build installs exactly those bytes, and a
package that changed upstream fails the build loudly.

To move the bundle to a newer GTK or Python:

```bash
python3 packaging/windows/msys2_packages.py --update   # rewrite the lock
git diff packaging/windows/packages.lock               # the diff is the review
make windows-clean && make windows                     # rebuild and smoke-test
```

#### What is left out, and why

Two different axes, and the second one is easy to miss. **Size** is what the
download costs. **File count** is what the *install* costs: NSIS extracts one
file at a time, so 21.909 of them took far longer than 610 MB has any right to,
and that was the actual complaint (issue #365). `stage.py` prints both numbers
at the end of phase 2; a build that grows either is worth looking at.

| Dropped | Size | Files | Why |
| --- | --- | --- | --- |
| `vendors/RetroArch-Win64/cores` | 1.8 GB | — | Cores carry many different licences. They are downloaded from the buildbot on first boot, exactly as on Linux, which keeps all of them out of the installer |
| `vendors/RetroArch-Win64/database` | 169 MB | 146 | RDB files for RetroArch's own content scanner, which OpenEmux never invokes |
| `vendors/RetroArch-Win64/shaders` | 101 MB | 5.411 | Nothing reads them: the shader feature works off `~/.openemux/runtime/shaders_{glsl,slang}` |
| `vendors/RetroArch-Win64/overlays` | 33 MB | 1.829 | A feature OpenEmux exposes no UI for |
| `vendors/RetroArch-Win64/assets/xmb` | 71 MB | 5.499 | Nine icon themes for a menu driver the bundled build does not run — RetroArch 1.22.2 defaults to `ozone`, and OpenEmux never sets `menu_driver` |
| `share/terminfo` + `lib/terminfo` | 24 MB | 5.792 | Terminal capability descriptions, shipped twice by ncurses, which arrives as a transitive dependency. A GTK4 app opens no terminal |
| `share/locale`, all but 8 languages | 57 MB | 1.485 | GTK/GLib strings in 185 languages. What is readable is the subset the app itself is translated into; outside those its own UI is English anyway |
| `share/zoneinfo` | 4.5 MB | 1.803 | Unreachable on Windows twice over: Python's `TZPATH` is baked to the POSIX string `/ucrt64/share/zoneinfo`, and GLib reads time zones from the registry |
| Headers, static libs, pkg-config, docs | — | — | Build-time files; the bundle only runs the stack |
| `tkinter`, the Tcl/Tk runtime and the Tcl extension packages | — | 28 | A second, unused GUI toolkit inside Python's standard library, plus the `itcl`/`tdbc`/`thread` packages that outlive it |

That is 21.909 files down to 6.870, and 572 MiB down to 435 MiB — the two
numbers phase 2 prints.

**The Qt5 DLLs stay, and it is not an oversight.** `Qt5Core`, `Qt5Gui`,
`Qt5Network` and `Qt5Widgets` are 20 MB that exist for RetroArch's WIMP desktop
menu, which the launch override switches off (issue #367) — so they read as dead
weight, and issue #365 proposed dropping them. They are not loaded on demand:
`retroarch.exe` names all four in its PE import table (`objdump -p` says so), and
Windows resolves an import table before the process starts. Removing them stops
RetroArch from launching at all. Phase 5 asserts they are present.

GStreamer stays too. GTK 4 declares it as a dependency for its optional
media-playback backend, and dropping a hard dependency that is only loaded
lazily is the kind of change that breaks a bundle on a user's machine and
nowhere else.

#### The launcher's job

Nothing in the bundle knows where the user installed it, so `OpenEmux.exe` works
out its own directory and sets `OPENEMUX_PROJECT_ROOT`, `PYTHONPATH`,
`GI_TYPELIB_PATH`, `GSETTINGS_SCHEMA_DIR`, `XDG_DATA_DIRS`, the gdk-pixbuf
loader cache and `PATH` from it.

It also sets `SSL_CERT_FILE`. OpenSSL bakes its default CA path in at build
time, and MSYS2 builds it as `C:\msys64\ucrt64\etc\ssl\cert.pem` -- a path
that exists on no user's machine. Without the override every HTTPS request fails
to verify, which on first boot means no cores and no cover art: the app installs
cleanly and then cannot fetch anything. The build's phase-5 check greps the
staged bundle for exactly that kind of baked-in build-machine path.

### macOS (.dmg, beta)

```bash
make vendor-retroarch   # the universal RetroArch.app, into vendors/RetroArch-macOS
make dmg                # dist/OpenEmux-<version>-macos-<arm64|x86_64>.dmg, for this Mac
```

`packaging/macos/build.sh` (reached through `packaging/build.sh macos`) runs
natively, not in Docker. PyInstaller turns the app plus Homebrew's GTK 4 (MacPorts'
on Intel), libadwaita, typelibs, pixbuf loaders (WebP included), schemas, icon themes and
SDL2/SDL3 into `OpenEmux.app`, with every dylib repointed into the bundle;
the build tools are pinned in `packaging/macos/requirements.txt`. The
`openemux` package ships as plain `.py` files so `Path(__file__)` lookups
work, and a runtime hook points the project root at `Contents/Resources`, where
the vendored `RetroArch.app` goes at the same relative path as in a checkout,
with `vendors/RetroArch-COPYING` beside it. A local build without one falls
back to `/Applications/RetroArch.app`; the release build sets
`OPENEMUX_REQUIRE_RETROARCH=1`, which makes a missing RetroArch an error.

- **A beta**, tested by the community: nobody on the project has a Mac to run
  it on. Every release says so (`release/macos-beta-section.md`).
- **Two architectures**, each built natively on its own runner:
  `macos-arm64` on `macos-15` and `macos-x86_64` on `macos-15-intel`. The
  RetroArch inside is the same universal bundle in both. The Intel build is
  untested by anyone so far.
- **Oldest macOS** is the one the Homebrew bottles were built for, so it is the
  runner's: macOS 15 for both (`macos-14` and `macos-13`, the older
  Apple Silicon and Intel images, are retired). A local build carries this Mac's
  version as its minimum and is for testing.
- **Unsigned** apart from the ad-hoc signature Apple Silicon requires. Without
  a Developer ID and notarization, Gatekeeper refuses the first open; users
  allow it once in System Settings → Privacy & Security → "Open Anyway".
  `RetroArch.app` keeps the ad-hoc signature the fork's workflow gave it when
  it put OpenEmux's binary in (the outer app is re-sealed without `--deep`), so
  macOS may ask for "Open Anyway" once more, for RetroArch.
- **Releases only, by hand.** `.github/workflows/macos.yml` has no trigger but
  `workflow_dispatch`, and no other workflow starts a macOS runner. Dispatched
  with `release_tag`, it builds both `.dmg` files from that tag and a separate
  job (the only one with `contents: write`) attaches them to the release with a
  refreshed `SHA256SUMS` (step 9 of [Cutting a release](#cutting-a-release)).
  Dispatched without it, on a branch, it only uploads them as workflow
  artifacts. CI builds carry no ScreenScraper credential.
- **Intel takes its stack from MacPorts**, not Homebrew, which stopped pouring
  Intel bottles in September 2026 (`make install-sys-deps-macports`,
  `packaging/macos/install-macports.sh`, then
  `make dmg OPENEMUX_MACOS_DEPS=macports`). MacPorts has no binaries for the
  `+quartz -x11` variants the app needs, so compiling that stack takes well over
  an hour; the release workflow uses a prebuilt one instead (below).

#### Refreshing the Intel toolchain

The Intel leg of `macos.yml` does not compile MacPorts: it downloads `/opt/local`
as `.github/workflows/macos-toolchain.yml` built it, from the pre-release
`macos-toolchain-<key>` of this repository, checks it against the SHA256 pinned
in `packaging/macos/macports-toolchain.lock` and unpacks it
(`packaging/macos/macports-toolchain.sh install`, issue 1407). The hash fetched
next to the file is never used; a file that does not match the lock fails the
job and is never unpacked.

The **key** is `x86_64-macos<major>-<hash>`: the runner's macOS major and a hash
of `install-macports.sh`, which pins everything that decides the prefix (the
MacPorts version and its tarball hash, the ports-tree commit
`MACPORTS_PORTS_REF`, the ports and the variants). The runner image's weekly
version is not part of it. `packaging/macos/macports-toolchain.sh key` prints it.

When the lock has no toolchain for the current key, the job does not fail: it
compiles from source as before, an hour and more, with a warning in the run
saying which key it expected. That happens after any change to
`install-macports.sh` (a MacPorts or ports-tree bump, a new port) and when
`macos-15-intel` moves to a new macOS. To refresh:

1. Land the recipe change on `develop` (the workflow can only be dispatched from
   there).
2. `gh workflow run macos-toolchain.yml` and wait for it (it is the long
   compile, done once). It refuses to replace an existing
   `macos-toolchain-<key>` release: delete that one first to rebuild the same key.
3. Copy the `key=` and `sha256=` lines from the run's summary into
   `packaging/macos/macports-toolchain.lock`, in a PR.
4. Check it with `gh workflow run macos.yml --ref <that branch>` (artifacts
   only): the Intel MacPorts step says "prebuilt toolchain" and takes minutes,
   and its "List the bundled libraries" step matches a from-source build's.

Old `macos-toolchain-*` pre-releases can be deleted once no release branch pins
them.

### Building for ARM without an ARM machine

`PLATFORM=` runs the whole build inside a QEMU-emulated container. It is slow
-- an emulated `apt install` is minutes rather than seconds, and the AppImage
and Flatpak are slower still -- and it exists so a packaging change can be
tried before it reaches CI, not as a way to produce release artifacts.

```bash
# once per boot: register the arm64 handler with the kernel
docker run --rm --privileged tonistiigi/binfmt --install arm64

PLATFORM=linux/arm64 ./packaging/build.sh deb
PLATFORM=linux/arm64 ./packaging/build.sh rpm
```

The release builds ARM on ARM instead: the packages workflow schedules those
jobs onto GitHub's `ubuntu-24.04-arm` runners, which are free for this
repository because it is public.

### What ARM does not get

**No bundled RetroArch.** libretro publishes no ARM build -- the buildbot's
aarch64 directory holds cores only, and its `stable/<version>/linux/` lists
`x86/` and `x86_64/` and nothing else. So the ARM packages lean on the
distribution's `retroarch`: the `.deb` **depends** on it, because Ubuntu noble
and Debian bookworm both package it for arm64; the `.rpm` only **recommends**
it, because Fedora does not package RetroArch at all -- it is in RPM Fusion --
and a hard requirement would make the package refuse to install on a stock
system. The launcher then resolves in this order:

1. `runtime.retroarch.binary`, if it names something that exists;
2. that path on `PATH`;
3. the vendored RetroArch for this architecture;
4. `retroarch` on `PATH`;
5. `flatpak run org.libretro.RetroArch`, if that Flatpak is installed;
6. an error naming all of the above.

The Flatpak is the exception: it builds RetroArch from source for each
architecture it is built on, aarch64 included (issue 1558).

Building an ARM RetroArch for the other packages is possible and is not done
here: the thing that
would have to be proven is that it *works* -- GL/EGL, audio and gamepad on a
real ARM desktop -- and until somebody can prove that on hardware, shipping one
would be shipping a binary nobody has run. The chain above is the position
issue #119 names to fall back to.

**Fewer cores.** The buildbot builds 153 cores for aarch64 against 217 for
x86_64, so some consoles have none at all. `core/config.py` points the updater
at the right architecture's tree and migrates a config that names another
one -- an ARM install pointed at the x86_64 tree downloads cores that fetch
perfectly and then never load -- and the launch error says the buildbot may
simply not build one, rather than telling the user to configure a file they
cannot get.

### Build everything

```bash
make packages          # appimage + deb + rpm + flatpak + windows, then checksums
make checksums         # (re)write dist/SHA256SUMS over whatever is in dist/
make packages-clean    # remove all built artifacts from dist/
```

### Checksums

`make packages` finishes by writing **`dist/SHA256SUMS`**, one file listing
every artifact, which ships with the release so users can run:

```bash
sha256sum -c SHA256SUMS --ignore-missing
```

SHA-256 rather than MD5: MD5 collisions are practical, which makes an MD5
useless against exactly the tampering a checksum exists to detect. One
combined file rather than one per artifact keeps verification to a single
command.

### Package CI

[`.github/workflows/packages.yml`](../.github/workflows/packages.yml) runs the
same `packaging/build.sh <target>` this page describes, so a broken package
shows up in a pull request instead of on release day (issue #241).

| Trigger | Formats |
| --- | --- |
| Pull request touching `packaging/**`, `pyproject.toml`, `requirements*`, `Makefile`, `src/openemux/data/**` | `deb`, `rpm` — on x86_64 **and** aarch64 |
| Push to `main`, Monday 05:00 UTC, `workflow_dispatch` | every format, on both architectures (the Windows bundle is x86_64 only) |

The ARM legs run on `ubuntu-24.04-arm`. They are in the pull-request set on
purpose: nobody builds those by hand, so they are the ones that would regress
in silence.

Each format's own build script ends with an install smoke test, so a green job
means the package installed in a clean container of its target distro, not just
that it compiled. Every run uploads `dist/` as an artifact (kept 14 days), which
is enough to hand somebody a release candidate without building it locally.

`workflow_dispatch` takes a **Which formats to build** choice (`all`,
`deb+rpm`, `appimage`, `flatpak`, `windows`, `aarch64`) so a single format --
or every format for ARM alone -- can be re-run on its own:

```bash
gh workflow run packages.yml -f targets=flatpak
```

CI is given no secrets: without a `.env`, `_EMBEDDED_BLOB` stays empty and the
artifacts carry no ScreenScraper credential. That is deliberate — it keeps a CI
build reproducible by anyone — and it is also why the packages that ship in a
release are still built locally.

The Windows leg needs one step the others do not: the vendored RetroArch is a
gitignored 193 MiB download, so the job runs `make vendor-retroarch` before
`packaging/build.sh`. It is cached on `vendors/manifest.json`'s own hash, so a
RetroArch bump re-downloads and nothing else does.

## Testing the packages on other distros

Building a package proves it builds. Whether it *installs and runs* on the
distros people actually use is a separate question, and
[`packaging/testenv/`](../packaging/testenv/README.md) answers it: six
throwaway desktops — Ubuntu, Debian and Fedora, each in an X11 and a Wayland
flavour — driven by [distrobox]. They share the host's kernel, GPU and display,
so a full pass costs minutes instead of the hours a VM matrix would.

```bash
make distrobox-install     # once, if the host does not have distrobox yet
make packages              # the artifacts under test

make ubuntu-x11            # bring the container up, drop into a shell
make fedora-wayland        # same, on a nested weston session
```

Inside the container, one target per format:

```bash
make deb-install           # install the .deb, resolving Depends with apt
make deb-run               # launch it in this container's session
make deb-smoke             # launch it, screenshot it, fail if it dies
make smoke-all             # every format this distro can take
make help                  # the full list, tailored to this container
```

Or without the shell:

```bash
make ubuntu-x11 RUN="deb-install deb-smoke"
make testenv-matrix                    # all six, every format
make testenv-matrix SMOKE_SECONDS=12   # shorter runs, less screen time
```

`dist/` is bind-mounted read-only, and each container gets its own `$HOME`, so
first-boot bootstrap runs for real and your own library and config are never
touched. The `.deb` is only offered on Ubuntu and Debian, the `.rpm` only on
Fedora; the AppImage and the Flatpak run everywhere.

On an X11 host there is no Wayland session to borrow, so the `*-wayland`
containers start weston nested — a compositor in a window — and the app really
does speak Wayland to a real compositor.

A smoke run starts the app, screenshots it once its window is up, and requires
it to still be alive when the clock runs out. It distinguishes the ways that
can go wrong, because they mean different things: a crash, a *clean* exit
(these windows sit on your desktop while the matrix runs, and one stray click
closes the app), and `INCONCLUSIVE` when the nested compositor itself went
away — that last one proves nothing about the app and wants a rerun. Evidence
per run lands in the container's home:

```
~/openemux-testenv/logs/<distro>-<session>-<format>.log
~/openemux-testenv/shots/<distro>-<session>-<format>.png
```

Housekeeping, and the knobs worth knowing:

```bash
make testenv-list                      # what exists
make testenv-status                    # containers + the artifacts they serve
make testenv-rm-fedora-wayland         # drop one  (PURGE=1 drops its home too)
make testenv-rm-all

make ubuntu-x11 UBUNTU_IMAGE=ubuntu:26.04   # test a newer base
make ubuntu-x11 DIST_DIR=/path/to/dist      # artifacts from another checkout
```

The last one matters when driving the matrix from a worktree, whose own `dist/`
is empty. A container remembers which `dist/` it was created against, and
`testenv-status` says so rather than serving stale artifacts behind your back.

This covers dependency resolution, the launcher, the install layout, GTK and
libadwaita version differences, and both display backends. It does not cover a
real GNOME or KDE session, portals, drivers or kernels; those still want a VM.
The README in that directory has the details, including the handful of things
that were surprising enough to write down.

[distrobox]: https://distrobox.it

## How the packages are laid out

The `.deb`, the `.rpm` and the Arch package share one install layout, assembled
by [`packaging/common/stage_tree.sh`](../packaging/common/stage_tree.sh):

- **`/opt/openemux/`** — the app "project root": `src/` plus the vendored
  RetroArch. The launcher sets `OPENEMUX_PROJECT_ROOT` to this path.
- **`/usr/bin/openemux`** — launcher
  ([`openemux-launcher.sh`](../packaging/common/openemux-launcher.sh)) that
  exports `OPENEMUX_PROJECT_ROOT` + `PYTHONPATH` and runs `openemux.main`.
  It picks the first interpreter that can actually `import gi`, starting at
  `/usr/bin/python3` — deliberately *not* `python3` from `PATH`, which a
  version manager (pyenv, conda, asdf) shadows with an interpreter that has no
  PyGObject.
- **`/usr/share/applications/…desktop`** (from
  [`packaging/common/openemux.desktop`](../packaging/common/openemux.desktop)),
  the hicolor **icons** in several sizes and a `/usr/share/pixmaps` fallback —
  desktop integration.

GTK4, libadwaita, PyGObject, pycairo and PyYAML come from **distro system
packages** (declared as package dependencies) — nothing is bundled except
RetroArch. There is no pip step in the native packages.

The version is read from `src/openemux/__init__.py`, the single source of truth
(`pyproject.toml` derives it dynamically; the AppImage recipe carries its own
copy that must be kept in sync).

## Embedded ScreenScraper credentials

Official builds bake the project's ScreenScraper **developer** account
(`devid` + `devpassword`) into the artifact so cover scraping via ScreenScraper
works out of the box. End users still add their own ScreenScraper account
(`ssid`/`sspassword`) in Settings ▸ Accounts — that is what spends their own quota
rather than the project's shared pool.

The credential lives **only** in a local, gitignored `.env`. CI builds packages
(see [Package CI](#package-ci)) but is given no secret, so its artifacts carry
no credential; the packages that ship in a release are produced locally on an
x86_64 host (see below). Copy [`.env.example`](../.env.example) to `.env` and
fill it in:

```bash
cp .env.example .env
# edit .env:
#   SCREENSCRAPER_DEVID=...
#   SCREENSCRAPER_DEVPASSWORD=...
```

`.env` is ignored by git; only `.env.example` is committed. With it in place:

- **Developing (`make run`)** — the `run` target sources `.env`, so the app
  reads the credential from the `SCREENSCRAPER_DEVID`/`SCREENSCRAPER_DEVPASSWORD`
  environment variables via
  [`embedded_credentials.get_embedded_dev_credentials()`](../src/openemux/core/embedded_credentials.py).
  ScreenScraper works in dev, the Developer ID/password fields in Preferences
  stay **hidden**, and the key is **never written to `~/.openemux/config.yaml`**.
  > If you previously typed the dev key into Preferences, remove
  > `covers.sync.screenscraper_devid` and `covers.sync.screenscraper_devpassword`
  > from `~/.openemux/config.yaml` once and let `.env` supply it instead.
- **Building (`make packages`)** — [`packaging/build.sh`](../packaging/build.sh)
  sources `.env` and forwards the two variables into the build container.
  [`packaging/embed_screenscraper_credentials.py`](../packaging/embed_screenscraper_credentials.py)
  then rewrites `_EMBEDDED_BLOB` in the **staged copy only** (never the host
  source): the `.deb`/`.rpm` inject in
  [`stage_tree.sh`](../packaging/common/stage_tree.sh), the AppImage in its
  recipe's `script:` step. The value is lightly obfuscated (XOR + base64) — not
  real secrecy, just so it is not a plaintext, grep-able string.

`_EMBEDDED_BLOB` is **empty in git** and a unit test guards that it stays empty,
so a build without a `.env` simply ships no credential. ScreenScraper is still
on in a fresh config (issue #455), but with no credential it returns nothing and
the sync falls through to the next provider. End users may add their own
ScreenScraper account (`ssid`/`sspassword`) in Settings ▸ Accounts — separate from this
developer credential — for a quota of their own.

**Rotation.** A credential shipped in a client is extractable, so if the project
account is ever abused, request a new `devid`/`devpassword` from ScreenScraper
staff, update your `.env`, and cut a new release — no source change needed.

## The website

The website, https://openemux.libre-apps.org, lives in its own repository:
[`guilhermefeitosa66/site-openemux-libre-apps-org`](https://github.com/guilhermefeitosa66/site-openemux-libre-apps-org)
(private), checked out at `../site-openemux-libre-apps-org`. It holds the
source (`site/page.html`, `site/manual.html`, one string table per language),
the generator (`tools/build_site.py`), the link-preview drawer
(`tools/site_art.py`), the site's tests and the generated pages with every
asset they use (`public/`), which Vercel deploys on each push to its `main`.
Its README and `DEVELOPMENT.md` cover building, the image pipeline and the
page's animations. It was served by GitHub Pages from `docs/` here, at
`guilhermefeitosa66.github.io/OpenEmux/`, until 2026-11; those URLs now show
a notice with a link to the new address (the `pages-redirect` branch), without
redirecting on their own.

The site speaks the app's languages (`LANGUAGE_META` in
`src/openemux/i18n/__init__.py`, copied into its `site/languages.json`), its
manual quotes the app's own UI strings, and its "What's new" links the release
notes in `release/`; its tests compare them with an OpenEmux checkout at
`../OpenEmux`. A new language here means a new language there. Renaming a
release artifact in `packaging/` means updating the download pattern
(`data-asset`) in the site too.

What stays here is what runs the app: the tools that take the site's
captures. Their output is copied into the site repository's
`public/assets/`, then `make images` there encodes the AVIF/WebP widths.

### Desktop captures

The desktop captures are made in the devbox from the fictional demo library,
at 2× (`GDK_SCALE=2`), by `tools/site_captures.py` run inside the devbox
(under the pipeline's devbox lock when other workers share it):

```bash
./devbox/devbox.sh exec env DEVBOX_REPO="$PWD" /usr/bin/python3 tools/site_captures.py /tmp/captures
```

It writes `grid-sfc.png` and `cart-{sfc,fc,gba,n64,md,ps}.png` (2640×1756, window
content only). Look at each one (no toast, no red Log badge, no "Search
artwork…" placeholder), copy them to `public/assets/desktop/` of the site
repository and run `make images` there. The cartridge wall is
`tools/demo_library.py <roms_dir> --wall ../site-openemux-libre-apps-org/public/assets/carts`.

### Published images

Every image and video the project publishes, what uses it and what makes it.
A refresh re-shoots the same set: same files, names, scenes, games, framing,
pixel sizes and variants. A file that can no longer be produced is listed in
the pull request, not renamed or dropped. Paths starting with `public/` are in
the site repository, whose `site/images.json` lists the AVIF/WebP widths of
each capture.

| Files | Used in | Made by | Size |
| --- | --- | --- | --- |
| `public/assets/desktop/grid-sfc.png` | site: opening (desktop), OG image | `tools/site_captures.py` (devbox, 2×) | 2640×1756 |
| `public/assets/desktop/cart-{sfc,fc,gba,n64,md,ps}.png` | site: screenshot gallery | `tools/site_captures.py` | 2640×1756 |
| `public/assets/android/library-snes.png` | site: opening (phone), OG image | emulator capture (below) | 1440×3120 |
| `public/assets/android/game-{snes,gba,n64,megadrive,ps,nds}-portrait.png` | site: Android gallery | `tools/phone_shots.py` + `tools/demo_gameplay.py` | 1080×2238 |
| `public/assets/android/game-{gba,nds}-landscape.png` | site: Android gallery | `tools/phone_shots.py` + `tools/demo_gameplay.py` | 2238×1080 |
| `public/assets/share/phone-{1-pick,2-code,3-progress,4-sent}.png` | site: Share nearby | emulator capture (below) | 1440×3120 |
| `public/assets/share/desktop-{1-ready,2-offer,3-progress,4-received,4-library}.png` | site: Share nearby | devbox capture (below) | 2236×1516 |
| `public/assets/carts/<console>-<slug>.webp` (84) | site: cartridge wall | `tools/demo_library.py --wall` | 400 px wide |
| `public/assets/og-opening.png`, `logo-128.png` | site: `og:image`, header and favicon | the site's `tools/site_art.py` | 1200×630, 128×128 |
| `openemux-promo.mp4`, `openemux-promo-poster.jpg` (no longer published: the site dropped the video on 2026-11-13) | nowhere | `openemux-video` (Remotion; its README) | 1920×1080, 30 fps, 44 s (the 66 s render sped up 1.5x with ffmpeg); poster = frame 495 of the render |
| `public/manual/img/*.webp` (64) | site: the manual; `overview.webp` is also its `og:image` | devbox crops of a 1880×1280 window, lossless WebP (issue 524) | as in the site's `site/manual.html` |
| `docs/assets/logo.png` | README, promo video (the app ships its own copy, `src/openemux/ui/assets/images/logo.png`; the site has one in `public/assets/`) | original art, not re-made | 735×776 |
| `docs/assets/openemux-{roms-nes,roms-snes,settings}.png` | AppStream `<screenshots>` (pinned to a commit) | devbox, 1320×878 window | 1320×878 |
| `docs/assets/openemux-gameplay-gba.png` | AppStream `<screenshots>` (pinned) | devbox: a `demo_gameplay.py` frame in RetroArch over the library | 1300×860 |
| `docs/assets/openemux-{all,library-snes}.png` | no page: inputs of the promo video | devbox, 1320×878 window | 1320×878 |
| `src/openemux/ui/assets/images/welcome/*.png` (10, `SLIDES` in `welcome.py`) | welcome assistant | devbox 1320×878 captures resized | 1200×800 |

The README shows only `logo.png`. Nothing references these any more (kept,
not re-shot): `docs/assets/openemux-gameplay-nes.png`,
`openemux-roms-{gba,n64}.png`, `openemux-settings-{bios,input}.png` and the six
`openemux-mobile-*.png`. `docs/assets/CREDITS.md` says where the games shown
come from (the site carries a copy).

### Android and Share nearby captures

`public/assets/android/` and `public/assets/share/` of the site (issue #684) come from the
Android app and from both apps talking to each other. Nothing in them is real
game art: the same demo library, the same fictional gameplay.

**In-game shots** (`android/game-<console>-<orientation>.png`) are composites,
because the demo games have no ROM to run: `tools/phone_shots.py` draws the
frame from `tools/demo_gameplay.py` into the screen rectangles of the app's own
bundled skin, with the skin art on top, exactly as the app layers them.

```bash
.venv/bin/python tools/demo_gameplay.py /tmp/frames \
    --console SFC --console GBA --console N64 --console MD --console PS --console NDS
.venv/bin/python tools/phone_shots.py \
    ../openemux-android/pkg/android/openemux/src/main/assets/skins /tmp/frames ../site-openemux-libre-apps-org/public/assets/android
```

The default set is every console portrait plus GBA and NDS landscape;
`--shot CONSOLE:ORIENTATION` picks others. Output is the skin art's size
(1080 px on the short side).

**The library shot and the Share nearby steps are real captures.** The phone
is a throwaway AVD (`pixel_7_pro`, 1440×3120, `android-35` `google_apis`
x86_64; deleted afterwards), booted only through the pipeline's
`emulator-lock.sh` (port 5580, no window) — never the maintainer's emulator.
The desktop is the devbox app (`GDK_SCALE=2`, dark theme), on its own
display `:77`.

1. **Phone.** Build a debug APK (`./gradlew assembleDebug --no-daemon`; a
   debug build is what lets `run-as` write the labels), install it, run its
   first-boot download, then `adb shell cmd locale set-app-locales
   com.openemux.mobile --locales en-US` and `adb shell cmd uimode night yes`.
   Generate the demo library (`tools/demo_library.py /tmp/demolib`), push
   each console's ROMs to
   `/sdcard/Android/data/com.openemux.mobile/files/roms/<CONSOLE>/` and its
   `labels/*.png` to the app's private `files/labels/<CONSOLE>/` (a tar pushed
   to `/data/local/tmp` and unpacked with `run-as`), and restart the app.
   Clean status bar: `adb shell settings put global sysui_demo_allowed 1`,
   then the SystemUI demo broadcasts (`enter`, `clock -e hhmm 0941`,
   `battery -e level 100`, `network -e wifi show -e level 4 -e fully true`,
   `notifications -e visible false`). Settings → Share Nearby → Device Name:
   "Android Phone". Capture with `adb exec-out screencap -p`.
2. **SNES library** (`android/library-snes.png`): Library → Super Nintendo,
   cartridge view, top of the list.
3. **Desktop.** Under the devbox lock: `devbox-seed --wipe`,
   `tools/demo_library.py ~/games/demo --configure`, theme dark, share device
   name "Linux Desktop" (both through `ConfigManager`), `devbox-res
   2800x1900`, `GDK_SCALE=2 devbox-app start`. Move the game being sent
   (ROM, cover, label) out of the desktop library first, so step 4 shows it
   arriving. Every `xdotool` call must run with `DISPLAY=:77` (source
   `/openemux/devkit/lib.sh` in the same shell): a bare call inside
   `devbox.sh exec` reaches the developer's own screen. Window actions are
   easiest over D-Bus (`org.gtk.Actions.Activate` on
   `/io/github/guilhermefeitosa66/OpenEmux/window/1`, e.g. `receive-games`);
   capture with `devbox-shot --win`.
4. **The game sent** is the SNES demo title whose gameplay the site shows,
   *Robot Man X*. On the phone its ROM and label are named `Robot Man X.sfc` /
   `Robot Man X.png` (no region tag): the desktop stores a received label under
   the game's title, so with the tag the received cartridge shows a blank label.
   Pad the ROM to a realistic 512 KB (`truncate -s 524288`), and slow the
   phone's uplink so the progress step can be caught: `adb root`, then
   `adb shell tc qdisc add dev wlan0 root tbf rate 300kbit burst 16kbit
   latency 400ms` (a slower rate makes the desktop drop the connection).
5. **The flow, phone → desktop.** The phone finds the devbox app by mDNS
   through the emulator's network (Connect by Address with `10.0.2.2` is the
   fallback). Desktop: Import ▾ → Receive Games. Phone: the game → ⋯ → Share
   Nearby. Capture, in one session so the code matches:
   `share/phone-1-pick.png` and `phone-1-what.png` (What to Send) with
   `desktop-1-ready.png`; tap Linux Desktop → `phone-2-code.png` with
   `desktop-2-offer.png` (same six digits); Accept →
   `desktop-3-progress.png` with `phone-3-progress.png`; then
   `phone-4-sent.png`, `desktop-4-received.png` and, after Show in Library and
   scrolling to the game, `desktop-4-library.png`.

Convert the phone PNGs to RGB (the screencap is RGBA), copy everything into
place in the site repository, run `make images` there, and take the emulator down (`adb emu kill` happens when
`emulator-lock.sh`'s command ends; `avdmanager delete avd -n <name>`).

## Cutting a release

`main` holds released code only and is protected by a repository ruleset: no
direct push, no force-push, and a pull request with a code-owner approval to
merge. A release is therefore a branch and a PR like anything else — it just
starts from `develop` and lands on `main`.

1. Branch off up-to-date `develop`: `release/vX.Y.Z`. Unlike a feature branch
   this one is **kept forever** — the tag marks the point, the branch is what
   you can `git checkout` to sit in that version.
2. Bump the version in all four places: `src/openemux/__init__.py` (the single
   source of truth), the `version:` in `packaging/appimage/AppImageBuilder.yml`,
   a `%changelog` entry in `packaging/rpm/openemux.spec`, and a `<release>`
   entry at the top of `<releases>` in
   `packaging/common/io.github.guilhermefeitosa66.OpenEmux.metainfo.xml`.
   `tests/test_reproducible_builds.py` checks all four against each other.
3. Write `release/RELEASE_NOTES_vX.Y.Z.md`, following the previous file in that
   folder. It is committed, and step 7 publishes the release from it. While
   macOS is a beta, the notes include `release/macos-beta-section.md`.
4. Commit as `[no-issue] chore: release X.Y.Z`.
5. `make packages-clean && make packages`, and confirm every artifact is green
   (build **and** install-test) and that `dist/SHA256SUMS` covers them all.
   Clean first: `dist/` still holds the previous version's artifacts and step 7
   uploads everything in there.
6. `make testenv-matrix` — the build containers install-test each artifact on
   the distro that built it, which is the easy half. This installs and launches
   all of them on Ubuntu, Debian and Fedora, under X11 and Wayland. See
   [Testing the packages on other distros](#testing-the-packages-on-other-distros).
7. Open the PR to `main` and merge it:

   ```bash
   gh pr create --base main --title "Release vX.Y.Z"
   gh pr merge <n> --squash --admin       # NOT --delete-branch: the branch stays
   ```

8. Tag and publish **from `main`**:

   ```bash
   git checkout main && git pull
   gh release create vX.Y.Z dist/* --target main \
     --title "OpenEmux X.Y.Z" --notes-file release/RELEASE_NOTES_vX.Y.Z.md
   ```

   `--target main` is not optional. Without it `gh` tags the repository's
   *default* branch, which is `develop` — and `develop` does not carry the
   version bump until step 10, so the tag lands on the previous version while
   the uploaded artifacts still look right. Verify before moving on:

   ```bash
   test "$(gh api repos/guilhermefeitosa66/OpenEmux/git/refs/tags/vX.Y.Z --jq .object.sha)" \
     = "$(git rev-parse main)"
   ```

   The README/website download links point at `releases/latest`, so they need
   no per-version edits — only update them when adding a new *format*.
9. Publish the Flatpak to the distribution repo, or `flatpak update` never
   offers the new version:
   `gh workflow run publish.yml --repo guilhermefeitosa66/openemux-flatpak -f ref=vX.Y.Z`.
   That workflow builds the tag from step 8, which is the second place a tag on
   the wrong commit shows up — as a published Flatpak one version behind.
   Then the macOS beta, which `make packages` cannot build:
   `gh workflow run macos.yml -f release_tag=vX.Y.Z`. It builds from the tag
   on two macOS runners and attaches `OpenEmux-X.Y.Z-macos-arm64.dmg` and
   `OpenEmux-X.Y.Z-macos-x86_64.dmg` with an updated `SHA256SUMS`; check that
   the three jobs pass and that the release lists both `.dmg` files and a
   `SHA256SUMS` naming them. If the Intel job warns that no toolchain is
   pinned for its key, the release is still good, only slower: refresh the
   toolchain afterwards ([Refreshing the Intel toolchain](#refreshing-the-intel-toolchain)).
10. Merge `main` back into `develop` and push, so the version bump is not
    stranded on the release branch.

[`CLAUDE.md`](../CLAUDE.md#releases) carries the same sequence for the
assistant; keep the two in sync.
