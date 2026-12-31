# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Overview

OpenEmux is a Linux-native emulator frontend (GTK4/Python) inspired by OpenEmu. It manages a ROM library, launches games via RetroArch (vendored AppImage or system binary), and provides a GNOME-native UI for multi-system retro gaming.

### Repositories

OpenEmux spans several repositories, all checked out next to this one (under `~/projetos/pessoal/`). This repository is the hub: the board, the issues and the releases live here, whichever repository the code lands in.

| Repository | Checkout | Base | What it is |
|---|---|---|---|
| `guilhermefeitosa66/OpenEmux` | `.` | `develop` | The desktop app, the packaging and the release. |
| `guilhermefeitosa66/site-openemux-libre-apps-org` (private) | `../site-openemux-libre-apps-org` | `main` | The website, https://openemux.libre-apps.org: its source (`site/`), the generator (`tools/build_site.py`), its tests and the generated pages with every asset they use (`public/`). Vercel deploys each push to `main`. |
| `guilhermefeitosa66/openemux-android` | `../openemux-android` | `openemux-mobile` | The Android app (see below). |
| `guilhermefeitosa66/openemux-retroarch` | `../openemux-retroarch` | `openemux-1.22` | Our desktop RetroArch fork (GPLv3): RetroArch 1.22.2 plus the OpenEmux patches listed in its `CHANGES-openemux.md`. Its releases (`v1.22.2-openemux.<n>`) are the RetroArch the desktop packages ship. Separate from the Android fork; its code is never copied here. |
| `guilhermefeitosa66/openemux-artwork` | `../openemux-artwork` | `main` | Self-hosted cover-art mirror: reduced-size WebP synced from libretro-thumbnails, which cover sync downloads from. |
| `guilhermefeitosa66/openemux-flatpak` | `../openemux-flatpak` | `main` | Flatpak distribution repo (ostree on `gh-pages`); its `publish.yml` is dispatched after each release (step 8 below). |
| `guilhermefeitosa66/openemux-builds` | `../openemux-builds` | `main` | Android beta APKs, one pre-release per finished `repo-mobile` issue (`beta-<version>`), linked from the issue. Signed with the release key, patch number only bumped. Published by the pipeline after QA merges. |
| `guilhermefeitosa66/openemux-evidence` | `../openemux-evidence` | `main` | Images embedded in issue comments: `qa/issue-<N>/<run>/` (QA screenshots) and `design/issue-<N>/` (design specs). Nothing is built or shipped from it. |
| `guilhermefeitosa66/openemux-ops` (private) | `../openemux-ops` | `main` | Maintainer notes; `pipeline/PIPELINE.md` documents the autonomous issue pipeline. |
| `guilhermefeitosa66/openemux-video` (private) | `../openemux-video` | `main` | Remotion source of the promo video. Since 2026-11-13 the site no longer shows it (it ended on the old github.io address); a new render would have to be published elsewhere. |

Satellite repositories are named `openemux-<name>`; only this one keeps `OpenEmux`. Pipeline worktrees go in `../OpenEmux-wt/`, `../openemux-android-wt/` and `../openemux-video-wt/`, never inside a checkout. Every one of these repositories uses the personal git identity and key (`~/.ssh/id_ed25519` with `IdentitiesOnly=yes`).

`guilhermefeitosa66/esteira` (`../esteira`) is a separate public project: a generic version of this pipeline. It is not part of OpenEmux, and changes made here do not go there unless asked.

The Android repository was called `open-emux-mobile` until 2026-10-27; GitHub redirects the old name, and older issues, PRs and release notes still use it. "mobile" stays where renaming would break something: the base branch `openemux-mobile`, the `repo-mobile` label and the app package `com.openemux.mobile` (a new package would be a different app to Android, and installs would lose their library).

The Android app is a RetroArch fork with the OpenEmux frontend in Kotlin/Compose under `pkg/android/openemux/`; its APK ships in the OpenEmux release alongside the desktop packages. Its issues are filed **here**, where the board is, with the `repo-mobile` label: the pipeline then works in the mobile repository and opens the PR there with `Part of guilhermefeitosa66/OpenEmux#<N>`.

### Who reads this file

The maintainer (`guilhermefeitosa66`) and the autonomous pipeline, and, more and more, **outside contributors and their coding agents** (Claude Code here, anything else through [`AGENTS.md`](AGENTS.md), which carries the same rules in short). Everything in this file applies to everybody, with two exceptions a contributor should know about:

- **Maintainer-only tooling.** `.claude/pipeline/`, `.claude/skills/` and the satellite checkouts (`../openemux-ops`, `../openemux-evidence`, ...) exist only on the maintainer's machine: they are not in the repository. A contributor skips the steps that name them (`board.py`, `sync-local.sh`, the release, merging), works in a fork, and opens a PR to `develop`.
- **Merging, releasing, board moves** are the maintainer's. A contributor's agent never merges, never pushes to `develop` or `main`, and never publishes anything.

Process for people (branch model, what a complete PR contains, credit) is in [`CONTRIBUTING.md`](CONTRIBUTING.md); what the product is and is not, in [`docs/PRODUCT.md`](docs/PRODUCT.md). Read both before a first PR.

Adding a console has its own checklist: [`docs/ADDING_A_CONSOLE.md`](docs/ADDING_A_CONSOLE.md).

## Never in the repository: legal and licensing rules

OpenEmux exists only as long as it is clean. One ROM in the history, one proprietary file, one piece of code under an incompatible licence is enough for a takedown of the repository, the releases or the Flatpak/AUR packages, and git history keeps it forever (removing it takes a history rewrite on a protected branch). **These rules have no exceptions, no "only for testing" and no "only in a fixture".**

Never commit, ship, download, link to or help find:

1. **Game files**: ROMs, disc images (`.iso`, `.bin/.cue`, `.chd`, `.rvz`...), homebrew of unclear licence, save files or save states from commercial games, game footage or music. Test fixtures are **synthetic**: placeholder files generated by the test itself or by `devbox-seed` / `tools/demo_library.py` (made-up names, a few bytes of filler). Never a real game's header, checksum-matching dump or excerpt.
2. **BIOS and firmware**: console BIOS, boot ROMs, IPL, keys (`prod.keys`, `title.keys`...), system firmware of any console, even "just the hash to check against" when it comes with the file. OpenEmux tells the user *which* file is missing and where to put it (`bios_manager.py`); it never obtains it.
3. **Copyrighted art and trademarks we have no licence for**: box art, logos, screenshots, fonts or sounds of commercial games or consoles. Cover art is fetched at run time, on the user's action, from the sources listed in `docs/PRODUCT.md`; nothing of it is committed. The console icons are OpenEmu's BSD artwork (`src/openemux/ui/assets/icons/ATTRIBUTION.md`); new art is our own or under a licence listed below, credited in the matching `CREDITS.md`/`ATTRIBUTION.md`.
4. **Code or assets under a licence that does not allow it.** This repository is **MIT**. Acceptable for code we include: MIT, BSD, ISC, Apache-2.0, zlib, PSF, MPL-2.0 (file-level), LGPL only as a separately installed library. **GPL code is never copied into this repository**, not even from our own Android repo (a RetroArch fork, GPLv3) or from RetroArch/libretro: RetroArch is run as a separate program (`THIRD_PARTY_NOTICES.md` explains why that matters). Assets: CC0, CC-BY, CC-BY-SA, OFL (fonts). Never: no licence stated, "free for personal use", CC-BY-NC / CC-BY-ND, "found it on the internet", code pasted from a tutorial or an answer without a compatible licence, or output from a tool whose terms forbid redistribution.
5. **Sources that forbid it**: scraping a site whose terms prohibit automated access, bypassing a rate limit or an API key requirement, embedding another project's private API keys. Network services follow the rules in `docs/PRODUCT.md` ("Offline-first and private").
6. **Secrets**: API keys, passwords, tokens, signing keys and keystores (`../chaves-certificados` never leaves the machine), personal `config.yaml`/`.env` files, ScreenScraper or RetroAchievements credentials (the config defaults stay empty).
7. **Personal data**: a real user's library listing, paths with a real home directory name, logs with usernames or IPs. Screenshots use the demo library.

Every new third-party component (dependency, vendored file, colour scheme, font, icon) is added to `THIRD_PARTY_NOTICES.md` (or the asset folder's `CREDITS.md`) **in the same PR**, with licence, copyright and source. A new runtime dependency also needs an issue first (`docs/PRODUCT.md`, "Non-goals").

If you are unsure whether something is allowed, it is not: leave it out and ask in the issue.

## Design system: follow the lookbook

The app has one look per surface, and a contributor's PR must not invent a second one:

- **Desktop, libadwaita layout** (`src/openemux/ui/`, `style.css`, themes in `theme_css.py`/`theming.py`): GNOME HIG, stock Adwaita widgets and style classes first.
- **Desktop, Big Picture** (`src/openemux/ui/bigpicture/`, [`docs/BIG_PICTURE.md`](docs/BIG_PICTURE.md)): TV distance, gamepad first, mirrors the Android gamepad layout.
- **Android** (`../openemux-android`, `pkg/android/openemux/`, Compose): its own Material-based design, touch and gamepad.

The reference is the **lookbook**, [`docs/design/LOOKBOOK.md`](docs/design/LOOKBOOK.md) (issue 1246): its rules, then one page per surface (`desktop.md`, `big-picture.md`, `android.md`), the shared tokens (`foundations.md`: color roles, spacing, radii, type, motion, icons, writing, accessibility), the interaction patterns with the standard for the ones not used yet (`patterns.md`), the known gaps (`gaps.md`) and the review procedure (`UX_REVIEW.md`), with images in `docs/design/img/`. The images are **generated from the real components**: `make lookbook-shots` (desktop and Big Picture, in your own devbox, scenes in `tools/lookbook_scenes.py`) and `make lookbook-android` (Compose previews rendered on the JVM in `openemux-android`); `make lookbook` builds the browsable HTML version into `build/lookbook/` (`xdg-open build/lookbook/index.html`). `docs/PRODUCT.md` keeps only the design principles. Rules:

- **Use what the lookbook defines.** Before building a widget, dialog, empty state, loading/error state or layout, look it up there and reuse it (the same widget, the same CSS class family, the same composable). No new hard-coded colors, sizes or fonts: theme roles and existing tokens.
- **A new component or pattern updates the lookbook in the same PR**: the entry (purpose, when to use, states, file) and its picture as a **gallery entry**: a scene in `tools/lookbook_scenes.py` or a Compose preview test in `openemux-android`, never a hand-made screenshot unless no gallery can reach the state (then `gallery.json` says `capture` and why). Regenerate the images the change moves (`make lookbook-shots ONLY=...`) and commit them: the image diff is the visual regression check. A UI the lookbook does not describe, added without that update, is an incomplete PR, the same way a behavior change without a TESTBOOK update is.
- **Every surface the feature reaches.** A new desktop feature says what it does in Big Picture (and, when the Android app has the same feature, on Android), even if the answer is "not shown there".
- **Screenshots on the issue and the PR.** Any change a user can see attaches screenshots (before and after for a change, every new screen for a feature) to the PR description, and the pipeline's plan attaches its design spec to the issue. Capture in the devbox or the emulator with the demo library, English locale, TrueColor, never on a real library.
- **A gap is fixed, not copied.** Where the app breaks its own rule, the lookbook says so (a **Gap** with an ID, indexed in `docs/design/gaps.md`). New code follows the rule, not the gap; a PR that fixes a gap deletes it from its page and from `gaps.md`.
- **Check it with `ux-review`.** The procedure (run the change, capture what the diff touches, compare with the lookbook, report findings by severity) is in `docs/design/UX_REVIEW.md`; the local `ux-review` skill runs it. Run it before asking for review on any UI change. `tests/test_lookbook_doc.py` keeps the lookbook's links, images (lossless WebP) and gap index consistent.

## Commands

```bash
# Full setup from a fresh clone (requires sudo for system deps)
make bootstrap

# Run the app
make run

# Run all unit tests -- in the devbox, never on the developer's screen (~2 min)
make devbox-tests

# On the host: parallel shards on private Xvfb displays, never the developer's screen
make test

# Run a single test file there
make devbox-tests CMD=tests.test_scanner

# Only the tests the branch's changes reach (a first pass, never instead of the full run)
make devbox-tests CMD=--affected

# The whole suite with the combined coverage report (fail_under applies)
make devbox-tests CMD=--coverage

# Clean build artifacts
make clean

# Check RetroArch availability
make check-retroarch
```

## Running the tests: use the devbox too

The suite opens real windows. `tests/gtk_display.py` exists because GTK
**segfaults** rather than failing when a widget is built with no display, so
every test that builds one is skipped without a display and runs with one.

**One runner for every run: `scripts/run_tests.py`** (issue 1094). CI,
`make test`, `make coverage` and `make devbox-tests` all go through it. It
splits the test modules into shards balanced on `tests/durations.json` (one per
CPU, capped by free memory; `JOBS=N` overrides) and runs each with
`tests/run_shard.py` in a process of its own, with its own X server (Xvfb, or
Xvnc in the devbox, started with `-displayfd`), its own session bus,
`WAYLAND_DISPLAY` unset and the portals off, so the widget tests run and
nothing appears (issue #528). The shards skip the durability fsync
(`tests/fast_io.py`; the tests about durability put it back), keep temp files
on `/dev/shm` and draw with `GSK_RENDERER=cairo`. With `--coverage` the data of
every shard is combined and the 100% floor checked on the whole. A heavy
module is spread across shards by test class; the two that drive virtual
gamepads through `/dev/uinput` always share one shard, since those devices are
the whole machine's. The summary at the end gives each
shard's tests, time and peak memory; `--update-durations` records the module
times when the suite has changed shape.

A bare `python -m unittest` on a desktop session skips the widget tests
instead, with a note saying why; `OPENEMUX_TESTS_ON_DESKTOP=1` puts them back
on the real screen for someone who wants to watch. Without Xvfb installed, the
run says what to install (`make install-sys-deps` does it on Debian/Ubuntu).

**Affected tests first, the whole suite once before the push.** While working,
`make devbox-tests CMD=--affected` (or `make test-affected` on the host) runs
the test files the branch changed and every test file that imports a module it
changed. Before pushing, the whole suite runs once: it takes about two minutes
in the devbox, so there is no reason to skip it.

For UI work, still: **`make devbox-tests`**. The container has an Xvnc of its own,
headless unless somebody asks for `make devbox-view`, and it tracks the current
Ubuntu LTS, so the suite also meets a much newer GTK/libadwaita than a
developer's desktop typically has.

```bash
make devbox-tests                        # the whole suite, in shards
make devbox-tests CMD=tests.test_grid    # one module
make devbox-tests CMD=--affected         # what the branch reaches
make devbox-tests JOBS=4                 # four shards
```

**Wayland too** (issue 994): the same container runs a headless mutter, isolated
like `:77` (a private runtime dir and session bus, input through mutter's
RemoteDesktop D-Bus API, never `/dev/uinput`). `WAYLAND=1` sends the suite there:

```bash
make devbox-tests WAYLAND=1 CMD=tests.test_grid   # one module on Wayland
make devbox-tests WAYLAND=1                       # the suite, one shard at a time (slow)
```

The Wayland run goes one shard at a time: the box has a single compositor, and
shards running at once would share its focus.

Most users run a Wayland session, and popover, focus and grab bugs can show up
only there; a change to popovers, menus, focus or input deserves a run on both.
`devbox/README.md` ("Wayland") has the tools and the traps.

Two traps inside the container:

* **`python3` is the developer's pyenv**, which has no PyGObject -- `$HOME` is
  shared, shims and all. Use `/usr/bin/python3`, which is what `DEVBOX_PYTHON`
  in `devbox/lib.sh` is for.
* `coverage` comes from `python3-coverage`, which `devbox/provision.sh`
  installs. A container built before that was added needs
  `sudo apt-get install -y python3-coverage` inside it once (or
  `make devbox-down && make devbox-up` for an agent's box,
  `make devbox-rm PURGE=1 && make devbox-up` for the shared one).

Running the suite on the host is still right for a core-only change: those
tests need no display and take seconds
(`.venv/bin/python scripts/run_tests.py tests.test_scanner`). `devbox/devbox.sh` (for `devbox-tests`)
and `devbox/bin/devbox-tests` set
`OPENEMUX_TESTS_PRIVATE_DISPLAY=1` so the guard knows the box's display is nobody's screen;
without it, the host's `XDG_SESSION_TYPE` that distrobox forwards would skip
every widget test in there. Anything under `src/openemux/ui/` goes
through the devbox.

**Stop what you started.** The container stays up after the command that needed
it returns, and the Xvnc inside it goes on running too -- idle, and holding a
share of the developer's memory for the rest of the day. Ending the activity
includes ending the processes it raised: your own devbox comes down and is
removed when your work ends (see "Your own devbox" below), and nothing of a
`make packages` run is left either:

```bash
make devbox-down                     # your box: container, Xvnc, home and display, gone
docker ps                            # anything left from `make packages`
```

The packaging builds are the same story from the other side: `make packages`
runs a Docker container per format, and a build interrupted halfway leaves them
behind. Check with `docker ps` when a run of them ends badly.

## Running the app: use the devbox, not the developer's screen

`make run` opens OpenEmux on the developer's desktop and takes the mouse and
keyboard with it. Driving it from there — clicking, typing, resizing,
screenshotting — makes the machine unusable for as long as the test lasts.

**So do not run the app on the host display.** `devbox/` is a distrobox
container on the current Ubuntu LTS with an X server of its own (an Xvnc, one
per agent -- see "Your own devbox" below),
running the app from this checkout. It is the default way to look at a change:

```bash
make devbox-up                          # create it (first run: a few minutes)
make devbox-app                         # start the app on the virtual display
make devbox-app ACTION=restart          # after editing the source — it is live
make devbox-shot OUT=/tmp/grid.png      # capture the screen (WIN=1 for the window)
make devbox-xdo CMD='key ctrl+f'        # drive it from the keyboard
make devbox-res RES=520x900             # narrow, to check the adaptive layout
make devbox-tests                       # the suite against a newer GTK/libadwaita
make devbox-verify                      # is the container able to run the app?
make devbox-view                        # watch it over VNC, when you want to look
make devbox                             # a shell inside, tools on PATH
make devbox-down                        # done: remove your box
```

The container has a `$HOME` of its own, so `~/.openemux` in there is throwaway
and the user's real config and library are never touched. It opens on a
synthetic library (39 placeholder ROMs across eight consoles, the rest empty on
purpose) with the bootstrap pre-marked done, the welcome tour off and the
update check off — `devbox-seed --tour` and `devbox-app start --first-boot` ask
for the real thing. `make devbox-down` throws an agent's whole box away (on the
maintainer's shared box it only stops it; `make devbox-rm PURGE=1` removes that one).

The checkout is mounted at its real path, so an edit saved on the host is live
in the container: restart the app, do not rebuild anything.

`devbox/README.md` documents the traps, and they matter — distrobox shares the
host's `/tmp`, network **and PID namespace**, so a display collision or a
`pkill` by name reaches the developer's own session. Read it before changing
anything in `devbox/`.

### Your own devbox, never someone else's

**Every agent works in a devbox of its own** -- an interactive session, a
pipeline seat, a screenshot or video run alike -- and **removes it when its work
ends**. The shared `openemux-devbox` on `:77` has one display and one app: two
agents in it test each other's windows, and on 2026-12-04 a video recording
captured an app another session had restarted from its branch, with that
session's clicks in the frame. So do not start, restart or drive an app you did
not start, and do not use `:77` for agent work (it stays the maintainer's, for
`make devbox-view`).

Nothing to set up (issue 1089): `devbox/devbox.sh` gives each agent its own
container, home, X display (`:100` and up) and VNC port, named after the
worktree it runs from (`OpenEmux-wt/dev-1089` → `openemux-devbox-dev-1089`) or,
in the main checkout, after the Claude Code session; `AGENT=<id>` on any
`make devbox-*` target names it explicitly. Run the commands **from the
checkout you are working in**: a worktree's `./devbox/devbox.sh` is that
worktree's box.

```bash
make devbox-up          # your box: memory checked first, created from the base image in seconds
make devbox-app         # ...and every other devbox-* target, on your box only
make devbox-where       # its name, home, display and VNC port (eval "$(./devbox/devbox.sh where)")
make devbox-down        # done, failed or abandoned: container, Xvnc, home and display, gone
make devbox-list        # every agent's box on the machine; nothing of yours should be left
```

- **Memory first.** A box is about 2 GB; before one is created or started,
  `devbox.sh` runs `memoria-livre --precisa 2` and waits (up to an hour, saying
  so) when it does not fit.
- **Where things are.** The app log is `$DEVBOX_HOME/.devbox/app.log` and
  captures land in `$DEVBOX_HOME/devbox-out`; inside the box the display is
  `$DEVBOX_DISPLAY`. Never hard-code `:77` or `~/.local/share/openemux-devbox`.
- **Teardown is part of the work**: `make devbox-down` before the final answer,
  on success, failure or an abandoned task. It acts only on your own box.
  Never `distrobox stop` or `rm` a box that is not yours, and never `pkill` by
  name: distrobox shares the host's PID namespace.
- A box made by hand the old way (exporting `DEVBOX_NAME`, `DEVBOX_ROOT`,
  `DEVBOX_DISPLAY`, `DEVBOX_VNC_PORT`) still works as it did: explicit variables
  win.

`devbox/README.md` ("One devbox per agent") has the identity rules, the display
slots, the base image and the measured costs. The pipeline's tools
(`devbox-lock.sh`, `devbox-reap.sh`, `cleanup.sh`, the supervisor) follow the
same rule: each worktree's box is removed when its job ends.

This is **not** `packaging/testenv/`: that matrix installs the *release
artifacts* on six distros and borrows the real display to do it, which is what
makes it unusable while somebody is working. Use it for packaging questions,
before a release; use the devbox to look at the app.

The same tools drive a headless **Wayland** session in the same container
(issue 994), with `WAYLAND=1`: `make devbox-app WAYLAND=1`,
`make devbox-xdo WAYLAND=1 CMD='key ctrl+f'`, `make devbox-shot WAYLAND=1 OUT=/tmp/wl.png`.
xdotool's verbs, no window ids; the app runs on one session at a time. It stops
with the rest (`./devbox/devbox.sh x stop`, `make devbox-down`); on its own,
`make devbox-wl ACTION=stop`.

`make run` is still the right call when the *user* asks to see the app on their
own screen.

## Architecture

### Entry Point & Bootstrap Flow

`src/openemux/app.py` defines `OpenEmuxApplication` (an `Adw.Application`). On first launch, it checks `FirstBootBootstrapper.needs_bootstrap()` and shows `FirstBootWindow` (a progress screen) while a background thread runs the bootstrap steps: creating config/directories, seeding input profiles and playlists, setting up the RetroArch environment, and downloading all libretro cores from the RetroArch Buildbot. After bootstrap completes, `OpenEmuxWindow` is presented.

`src/openemux/main.py` is the entry point (`openemux.main:main`) and holds everything that must happen **before** the GTK stack is imported: the renderer pick, the legacy-config migration, the GDK backend choice, start-up logging and the typelib fallback, all in `prepare_process()`. It is reached through `build_application()`, which runs that preparation and only then imports `openemux.app`. **Importing `main` must stay free of side effects** — `from gi.repository import Gtk` runs `Gtk.init()` and opens the display, and the preparation used to run at import, so merely importing a helper from `main` (as two test files do) migrated the developer's real config directory and hijacked the root logger. `tests/test_import_side_effects.py` guards this.

### Module Layout

- `src/openemux/core/` — non-UI logic:
  - `config.py` — `ConfigManager`: reads/writes `~/.openemux/config.yaml`, provides typed accessors for all settings, handles config migration
  - `systems.py` — `SYSTEMS` list defining every supported console (id, display name, file extensions, thumbnail system name, libretro core candidates); `resolve_system_id()` normalizes aliases to canonical IDs (e.g., `"NES"` → `"FC"`, `"SNES"` → `"SFC"`)
  - `runtime_manager.py` — `RuntimeManager`: dispatches game launches to `RetroArchLauncher`, tracks the active process
  - `retroarch_launcher.py` — builds the RetroArch CLI invocation (binary path, core selection, input mappings via `--appendconfig`, shader override)
  - `scanner.py` — `RomScanner`: walks the ROM directory tree and matches files by extension per system
  - `playlist_manager.py` — manages per-console `.lpl` playlists (JSON files in `~/.openemux/playlists/`)
  - `cover_sync.py` — syncs cover art from libretro thumbnail repos into `~/games/roms/covers/<console>/`
  - `input_actions.py` — defines the canonical action list and per-console action subsets; provides default keyboard/gamepad bindings
  - `input_profiles.py` — `InputProfileManager`: persists per-console input profiles as JSON in `~/.openemux/input/<CONSOLE>.config`
  - `shaders.py` — `ShaderCatalog` and `ShaderConfigStore`: catalog of predefined shader IDs, per-console shader persistence in `~/.openemux/shaders.config`
  - `bios_manager.py` — scans `~/.openemux/bios/<console>/` for required BIOS files
  - `scraper.py` — local cover image lookup and save helpers
  - `first_boot.py` — `FirstBootBootstrapper`: orchestrates first-boot steps as resumable `BootstrapStep` dataclasses
  - `retroarch_buildbot_updater.py` — downloads cores and shader packs from the RetroArch Buildbot
  - `mcp/` — `openemux-mcp`, the MCP server AI agents start over stdio (issue 1031): `server.py` (JSON-RPC, no SDK), `catalog.py` (every tool, resource and prompt; `docs/MCP.md` must list the same tools), `bridge.py` (the token-authenticated Unix socket / named pipe to the running app), `launch.py` (which package is running and each client's setup). It must never import GTK; the app side is `ui/agent_bridge.py` + `ui/agent_actions.py`

- `src/openemux/ui/` — GTK4/Adwaita UI:
  - `window.py` — `OpenEmuxWindow`: the main application window. Built on `Adw.NavigationSplitView` (adaptive sidebar + content) with `Adw.ToolbarView` header bars, a primary menu (Preferences/Shortcuts/About), search in an `Adw.SearchBar`, an `Adw.Banner` for background-task progress, and `Adw.StatusPage` empty states. Follows the GNOME HIG.
  - `preferences.py` — `OpenEmuxPreferences`: the `Adw.PreferencesDialog` (ROMs, BIOS, Input, Video/Shaders, System) built from `AdwPreferencesGroup` + Adwaita rows; owns the input-capture controller. Replaces the former `settings_grid.py`.
  - `grid.py` — `RomGrid`: the cover-art grid widget; per-ROM context menu via `Gio.Menu` + `Gtk.PopoverMenu`
  - `first_boot_window.py` — progress window shown during bootstrap
  - `style.css` — GTK CSS styling

- `src/openemux/i18n/` — internationalization; `tr(locale, key, **kwargs)` for string lookup; `locales/` holds one Python module per locale, each a flat `dict` of key to string

### Key Data Flows

- **System IDs**: All consoles use short canonical IDs (`FC`, `SFC`, `GBA`, `MD`, etc.) defined in `systems.py`. Always use `resolve_system_id()` when accepting user/config input.
- **Config**: `ConfigManager` is created in `OpenEmuxApplication` and passed down to all subsystems. Runtime config lives at `~/.openemux/config.yaml`.
- **Input**: Profiles are loaded by `InputProfileManager`, translated to RetroArch `input_*` keys by `RetroArchLauncher`, and injected via a temporary `--appendconfig` file at launch time.
- **Shaders**: Per-console shader selection is stored in `~/.openemux/shaders.config` via `ShaderConfigStore`. `RetroArchLauncher` writes a runtime override to apply the shader.
- **Covers**: Local covers live at `~/games/roms/covers/<CONSOLE>/<title>.{png,jpg,webp}`. Sync fetches from libretro thumbnails.

## Conventions

- Separate UI from core logic: GTK/Adw code stays in `src/openemux/ui/`, everything else in `src/openemux/core/`.
- PEP 8 naming: `snake_case` for functions/variables, `PascalCase` for classes.
- No formatter or linter is configured; avoid reformatting unrelated code.
- Commit style: `[issue-<id>] <type>: <summary>` — the issue reference first, then Conventional Commits (`fix:`, `feat:`, `refactor:`, `chore:`). One logical change per commit. Examples:
  - `[issue-45] feat: choose the libretro core per console`
  - `[issue-32] fix: capture gamepad input exclusively while remapping`
  - Work with no issue behind it (releases, small chores) uses `[no-issue]` in the same slot: `[no-issue] chore: release 1.7.0`.
- **Credit the reporter — checking the issue is a step of committing.** Before writing any `[issue-<id>]` commit, read the issue *with its comments* (`gh issue view <id> --comments`) and identify who earned credit: whoever opened it, whoever suggested the feature or the approach, and anyone who materially contributed in the thread (a POC, a diagnosis, a reproduction, a test). Each of them gets a `Co-authored-by: <login> <ID+login@users.noreply.github.com>` trailer on the commit (get the ID with `gh api users/<login> --jq .id`) and an entry in `CONTRIBUTORS.md`. The same applies to work driven by a Reddit thread or a Diolinux Plus post. An issue opened by the maintainer needs no trailer — but that conclusion must come from having looked, every time.
  - Always the `<ID+login@users.noreply.github.com>` form, never a personal address: GitHub only attributes a co-author when the trailer email is verified on that account, so a personal address produces a trailer that credits nobody (it happened to `mozertdev` across 10 commits in v1.10.0). Verify after merging with `gh api repos/guilhermefeitosa66/OpenEmux/contributors --jq '.[].login'`.
  - Someone with no GitHub account (a Reddit or Diolinux Plus user, someone the maintainer names as the source of a suggestion) cannot be a `Co-authored-by:`: credit them in `CONTRIBUTORS.md`.
- Tests use Python `unittest` and live under `tests/`. Each `test_<module>.py` tests the corresponding core module.
- **Every new feature lands at 100% coverage of the code it adds.** The suite is
  at 100% and the floor in `pyproject.toml` keeps it there; a PR that adds a
  branch nothing executes takes the number down, and the number is only worth
  having while it is exact. Cover the new lines in the same PR -- the failure
  paths and the guards included, since those are the ones a person never
  exercises by hand. The only lines that may be left out are the ones that
  genuinely cannot run (a platform branch this build never reaches), and each
  gets `# pragma: no cover` with a comment saying why. Measure it with
  `make devbox-tests CMD=--coverage`; a bare host run under-reports, because
  the UI tests skip themselves without a display.

## Assignees on issues and pull requests

**Every open issue and every pull request has an assignee.** Whenever you look at one on GitHub (`gh issue view`, `gh pr view`, a list, a board column), check its assignees first; if there are none, the first action is to assign at least the author:

```bash
gh issue edit <N> --add-assignee "$(gh issue view <N> --json author -q .author.login)"
gh pr edit <N> --add-assignee "$(gh pr view <N> --json author -q .author.login)"
```

- The author (the reporter, for an issue) is always assigned. Add others alongside when they have a role: the reporter and the developer can be different people, so an issue someone else reported and we develop carries both the reporter and `guilhermefeitosa66`.
- Everything we open (issues, sub-issues, `[qa]` issues, PRs) goes out with `--assignee guilhermefeitosa66`.
- The pipeline only dispatches issues assigned to `guilhermefeitosa66` (`dispatch.py`, `ours()`), so a contributor's issue assigned only to them keeps its real board status without a seat picking it up. To hand one to the pipeline, add `guilhermefeitosa66` and run `board.py snapshot save <N>` before moving it to the Dev queue.

## Regression test book

`tests/regression/TESTBOOK.md` is the manual-QA regression suite — scenarios written the way a
person would execute them, each with a stable `RT-NNN` id and a machine-executable **Check**.

**Any PR that adds, changes or removes user-facing behavior must update the test book in the same
PR**: add scenarios for new behavior, edit the ones a change affects, retire (never delete) the
ones for removed behavior. Follow the rules and the scenario template in the file's own header;
ids are never renumbered or reused. A behavior change without a test-book change is an incomplete
PR.

The `regression-tests` skill reads this file and runs every scenario, so keep Steps/Check concrete
and executable — interface words in quotes, exact commands in Check, and destructive actions only
as `MANUAL` or `AUTO-SUITE`.

## Code review

Every review of a PR here (`/code-review`, `revisar-prs`, the pipeline's dev stage, a human, another agent) checks, besides correctness:

### Blocking: reject at once

A PR that breaks any rule in "Never in the repository" above is **rejected on the spot**, however good the rest is, and before anything else is reviewed or run:

1. Submit a review with **Request changes** (`gh pr review <PR> --request-changes --body-file ...`), never an approval with a note, and never a merge "to fix it afterwards": once merged, the file is in history.
2. The review comment says, in English and politely: **what** was found (file and line, or the asset), **which rule** it breaks (link the "Never in the repository" section of `CLAUDE.md` or `docs/PRODUCT.md`), **why** that matters for the project (a takedown of the repository and the packages; history keeps it forever), and **what to do** (remove it and rewrite the branch so the file is not in any commit; replace it with a synthetic fixture / our own asset / a compatible library; or add the missing licence and credit if it is in fact compatible).
3. If the file is already pushed to a branch of *this* repository (not a fork), tell the maintainer: it may need to be purged from the remote.
4. Nothing of a blocked PR runs on the maintainer's machine or CI.

What to look for: binary files and archives in the diff (`git diff --stat`, `git diff --numstat` showing `-`), fixtures that are not generated, new files under `assets/`, `vendors/`, `tests/fixtures/` or `data/`, URLs to download sites, new dependencies (`requirements*.txt`, `pyproject.toml`, `build.gradle*`) and their licences, copied blocks with a foreign copyright header, keys and tokens.

### Must be fixed before merge

- **Lookbook**: the UI uses the components, tokens and patterns of `docs/design/LOOKBOOK.md`; a new component is added to the lookbook in the PR; screenshots are attached. A deviation with no reason is a requested change, with the lookbook entry it should follow. `ux-review` produces this part of the review for UI PRs.
- The quality bar of `docs/PRODUCT.md` ("Contribution fit"): 100% coverage of the new code, TESTBOOK, every string in all eight locales, the UI seen running, commit format and credit.
- The fit with `docs/PRODUCT.md`: principles and non-goals. A PR toward a non-goal is declined with the section that rules it out.

## Git workflow

Branches that are **never deleted**:

- **`main`** — released code only. It moves solely through a release PR.
- **`develop`** — the integration branch. All day-to-day work lands here.
- **`release/v<X.Y.Z>`** — one per released version, kept permanently. The tag marks the point; the branch is what you can actually `git checkout` to sit in that version.

Every other branch (`feat/…`, `fix/…`, `chore/…`) is disposable: delete it, locally and on the remote, as soon as its PR is merged. `gh pr merge <n> --squash --delete-branch` removes the remote one; `git branch -d` the local.

Every change — feature, fix, config, chore — goes through a branch and a pull request. Never commit directly to `develop` or `main`.

1. Create a branch off up-to-date `develop` (`feat/…`, `fix/…`, `chore/…`). Use a git worktree when work should run in parallel with other tasks.
2. Commit there following the commit-style convention above.
3. Open a PR **to `develop`**: `gh pr create`. `develop` is the repo's default branch on GitHub, so this is already the base — pass `--base develop` explicitly anyway when in doubt.
4. Merging the PR is allowed without asking: `gh pr merge <n> --squash --delete-branch --admin`. (GitHub refuses `gh pr review --approve` on a PR you authored, so skip that step.)
   `--admin` is required because of the branch protection described below; without it `gh` refuses with *"the base branch policy prohibits the merge"*.
5. After the merge, update the user's local clone, and delete the local branch (`--delete-branch` only removes the remote one). Remove the worktree if one was used.
   **Every merge into `develop` or `main` ends with the maintainer's local branches up to date**, whoever merged and from wherever: a session, a pipeline worker in a worktree, `/aprovar`, a release. The same goes for `openemux-mobile` in `../openemux-android`. Run `.claude/pipeline/bin/sync-local.sh`. It fast-forwards `develop` and `main` here and `openemux-mobile` there. A checked-out branch with local changes, or one that has diverged, is left alone with a note. It never merges, rebases or resets. The pipeline's `worker.py end` already calls it after every job.

The `gh` CLI is already authenticated for this.

### Branch protection

`develop` and `main` are covered by the repository ruleset **"Protected branches (develop, main)"** (`gh api repos/guilhermefeitosa66/OpenEmux/rulesets`):

- a pull request with **1 approving review from a code owner** is required to merge — `.github/CODEOWNERS` assigns every path to `@guilhermefeitosa66`, so in practice the owner's approval is the one that counts;
- an approval is dismissed when new commits are pushed;
- force-pushes and deletion of either branch are blocked.

Repository admins are bypass actors, so the owner can merge without an approval — but `gh` still blocks client-side, hence `--admin` on every `gh pr merge`. Collaborator PRs cannot be merged until the owner approves them.

## Releases

When the user asks for a new release, run the whole sequence — no confirmation needed for the steps themselves, only for the version number if it is ambiguous.

1. Branch off up-to-date `develop`: `release/v<X.Y.Z>`.
2. Bump the version in **all four** places:
   - `src/openemux/__init__.py` → `__version__`
   - `packaging/appimage/AppImageBuilder.yml` → `version:` under the app metadata (~line 42)
   - `packaging/rpm/openemux.spec` → a new `%changelog` entry (the `Version:` field itself is templated)
   - `packaging/common/io.github.guilhermefeitosa66.OpenEmux.metainfo.xml` → a new `<release>` entry at the top of `<releases>` (AppStream shows it in software centers)
3. Write `release/RELEASE_NOTES_v<X.Y.Z>.md`, following the previous file in that folder. Only the English notes are committed. While macOS is a beta, the notes carry the section in `release/macos-beta-section.md` (version filled in): beta, unsigned with the "Open Anyway" step, community-tested, where to report.
   Then prepare the site's "What's new" in the site repository (`../site-openemux-libre-apps-org`, on a local branch): the version in `site/version.txt`, the `news.*` strings in all eight `site/strings/*.json` (headline, four highlights, the three earlier releases), and the CSS animation in `site/page.html` when the headline feature changed. The download links follow `site/version.txt`. Rebuild with `make build` and run `make test` there; the `release` skill (phase 3.5) has the details. The site goes live in step 10, once the release exists.
4. Commit as `[no-issue] chore: release <X.Y.Z>` (the bump and the notes).
5. Build every artifact into `dist/`: `make packages-clean && make packages` (or `make appimage` / `make deb` / `make rpm` / `make flatpak` individually). Clean first — `dist/` keeps the previous version's artifacts, and step 7 uploads everything in there. Builds run in Docker containers and need an x86_64 host; see `docs/DEVELOPMENT.md`.
   `make packages` ends with `make checksums`, which writes **`dist/SHA256SUMS`** over every artifact so users can run `sha256sum -c SHA256SUMS`. Never ship a release without it, and never swap it for per-file `.md5`: MD5 collisions are practical, so an MD5 proves nothing against a tampered download.
6. Open the PR from the release branch **to `main`**: `gh pr create --base main`, then merge it (squash, delete branch).
7. Tag and publish from `main`: `git checkout main && git pull`, then `gh release create v<X.Y.Z> dist/* --target main --title "OpenEmux <X.Y.Z>" --notes-file release/RELEASE_NOTES_v<X.Y.Z>.md`. `dist/*` includes the `.flatpak` bundle and `SHA256SUMS`.
   **`--target main` is not optional.** Without it `gh` tags the repo's *default* branch, which is `develop` — and `develop` does not carry the version bump until step 9, so the tag lands on the previous version. The uploaded artifacts still look right (they are built locally), which is what makes this easy to miss; the damage shows up in step 8, where the Flatpak workflow builds that tag and publishes a release one version behind. After creating the release, verify: `gh api repos/guilhermefeitosa66/OpenEmux/git/refs/tags/v<X.Y.Z> --jq .object.sha` must equal `git rev-parse main`.
8. Publish the Flatpak to the distribution repo so `flatpak update` sees the new version: dispatch the workflow in the satellite repo with the release tag —
   `gh workflow run publish.yml --repo guilhermefeitosa66/openemux-flatpak -f ref=v<X.Y.Z>` — and confirm it succeeded.
   Then the macOS beta: the `.dmg` files cannot come out of `make packages` (Docker on Linux), so `.github/workflows/macos.yml` -- dispatched by hand, never triggered any other way -- builds them from the tag on two macOS runners and attaches them to the release, refreshing `SHA256SUMS` to list them:
   `gh workflow run macos.yml -f release_tag=v<X.Y.Z>` -- confirm the run succeeded (`gh run list --workflow macos.yml --limit 1`, `gh run watch <id>`: both builds and the attach job), then that the release lists `OpenEmux-<X.Y.Z>-macos-arm64.dmg`, `OpenEmux-<X.Y.Z>-macos-x86_64.dmg` and a `SHA256SUMS` naming both (`gh release view v<X.Y.Z> --json assets --jq '.assets[].name'`; `gh release download v<X.Y.Z> -p SHA256SUMS -O - | grep macos`). A failure there does not undo the release: fix it and dispatch again (the attach step replaces, never duplicates).
   Then the AUR's release packages (`openemux`, `openemux-bin`, `openemux-appimage`; see `packaging/README.md`): dispatch `.github/workflows/aur.yml` for the same tag. Publishing needs the `AUR_SSH_PRIVATE_KEY` secret; while it is not set, dispatch a dry run instead, which builds, checks and prints the diff without pushing, so the release never fails over it:
   `if gh secret list | grep -q '^AUR_SSH_PRIVATE_KEY'; then DRY=false; else DRY=true; fi; gh workflow run aur.yml -f tag=v<X.Y.Z> -f dry_run=$DRY` -- and confirm the run succeeded (`gh run list --workflow aur.yml --limit 1`, `gh run watch <id>`).
9. Merge `main` back into `develop` so the version bump is not stranded on the release branch, and push.
10. Publish the site: merge the branch from step 3 into `main` of the site repository and push. Vercel deploys it; check that https://openemux.libre-apps.org/ names the new version and that its download buttons fetch files of the release from step 7.

The `release/v<X.Y.Z>` branch is **kept** — it is not deleted with the PR, unlike a feature branch.
