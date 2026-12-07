# The devbox — running OpenEmux without taking the screen

`make run` puts OpenEmux on your desktop and takes the mouse and keyboard with
it. That is fine when you are the one testing. It is not fine when somebody
else is driving — an assistant checking a change has to click, type, resize and
screenshot, and every one of those lands on the display you are working on.

The devbox is one [distrobox] container on the current Ubuntu LTS with an X
server of its own (and, with `WAYLAND=1`, a headless Wayland compositor),
running the app **from this checkout**. Nothing it does
touches your session: the app opens on a display nobody is looking at, and you
can carry on working. When you *do* want to look, `make devbox-view` opens a
VNC viewer on it.

```bash
make devbox-up                          # create it (first run: a few minutes)
make devbox-app                         # start the app on the virtual display
make devbox-shot OUT=/tmp/grid.png      # capture it
make devbox-xdo CMD='key ctrl+f'        # drive it
make devbox                             # a shell inside, with the tools on PATH
make devbox-down                        # done: remove it (an agent's box)
```

**Every agent has a devbox of its own** — a pipeline worktree, a Claude Code
session — and removes it when its work ends; the shared box on `:77` is the
maintainer's. See [One devbox per agent](#one-devbox-per-agent).

## One devbox per agent

A devbox is one X display and one app instance. When agents shared one, they
stepped on each other: on 2026-12-04 one session restarted the app from its
worktree while another was recording a video in the same box, and the
recording picked up the wrong branch's app, with each session's clicks,
windows and resizes in the other's captures. A lock serialized one command at
a time, not a whole task. So each agent now gets **its own container, home,
X display, VNC port and app** (issue 1089).

**Who the agent is** — nobody has to choose; `devbox.sh` works it out:

1. `DEVBOX_AGENT=<id>` (`make devbox-app AGENT=<id>`), when set. `AGENT=shared`
   names the maintainer's box.
2. In a git worktree (every pipeline worktree): the worktree's directory name.
   `OpenEmux-wt/dev-1089` → `openemux-devbox-dev-1089`.
3. In the main checkout, inside a Claude Code session: that session
   (`s-<first 8 characters of its id>`).
4. Otherwise — you, at a terminal, in the main checkout — the shared
   `openemux-devbox` on `:77`, home `~/.local/share/openemux-devbox/home`,
   exactly as before. `make devbox-view` keeps opening it.

Two sessions working in the *same* worktree share its box; give one of them
`AGENT=<something>`.

**What an agent's box is made of:**

- Container `openemux-devbox-<id>`; home and record under
  `~/.local/share/openemux-devbox-agents/<id>/` (`home/`, and `agent.env`:
  name, display, port, checkout). `make devbox-where` prints them as shell
  assignments (`eval "$(./devbox/devbox.sh where)"`); the app log is
  `$DEVBOX_HOME/.devbox/app.log`, captures land in `$DEVBOX_HOME/devbox-out`.
- A display from `:100`–`:163` and VNC on `16000 + n` (loopback), picked under
  a lock the first time the agent needs one: free means no live X server holds
  its lock, no socket without a lock, no other agent's record and nothing
  listening on the port. The container is created with it, so it never moves.
  Inside the box, `$DEVBOX_DISPLAY` names it — never write `:77` in a tool.
- Created from a **base image**, not provisioned from scratch (below).
- **Memory first.** Before a container is created or started, `devbox.sh` asks
  `memoria-livre --precisa 2` (on a machine without that tool, the same rule
  from `/proc/meminfo`: 2 GB above a 6 GB floor). When it does not fit, it
  waits, checking every 30 s, for up to an hour (`DEVBOX_MEM_WAIT`), and says
  so. `DEVBOX_MEM_GB` changes the 2.

**Teardown is part of the work.** `make devbox-down` (or `devbox.sh down`)
stops the app and the session and removes the container, its home and its
record, and the display goes back to the pool. It acts only on the caller's
own box. On the shared box it only stops it. A devbox left running holds
memory on a machine that runs many agents at once — it froze before when
memory ran out — so this runs on success, on failure and on an abandoned task.
The pipeline also runs it from `cleanup.sh` for every worktree of the issue,
and its supervisor removes boxes whose worktree is gone or whose owner process
has died. `make devbox-list` shows every agent's box, its state and how long it
has been idle.

**The base image.** Measured on 2026-12-04 (the maintainer's machine, warm
apt mirrors): provisioning a box from a bare `ubuntu:26.04` takes **~200 s**
and leaves a **1.2 GB** writable layer per container; a box created from the
base image comes up in **~5 s** and adds **~10 kB** of its own (the base, 1.3 GB,
exists once on the machine; building it took ~290 s). So the
provisioned system is committed once into `openemux-devbox-base:<hash of
provision.sh>`, and every agent's box starts from it. The first agent to need
a base builds it (others wait on a lock rather than race it); a branch that
changes `provision.sh` gets a new base on first use, and older bases are
deleted when a new one is built. `make devbox-base` builds it ahead of time;
`DEVBOX_BASE=0` provisions from scratch instead.

## This is not `packaging/testenv/`

They look alike and answer different questions.

|  | `packaging/testenv/` | `devbox/` |
|---|---|---|
| Runs | the release artifacts in `dist/` | the source in `src/` |
| Answers | does the `.deb` install and start on Debian 13? | does the change I just made look right? |
| Display | **yours** — it borrows the host session | its own, headless |
| Distros | six (Ubuntu/Debian/Fedora × X11/Wayland) | one, the current Ubuntu LTS |
| When | before a release | all day, while you work |

Use testenv to answer packaging questions. Use the devbox to look at the app.

## What the container is

- **Ubuntu 26.04 LTS** — deliberately not the 24.04 the packages target. That
  floor is testenv's job; here the point is to meet the newest GTK and
  libadwaita, which is where an API that moved shows up first. On a Mint 22.3
  host the difference is GTK 4.22 / libadwaita 1.9 in here against 4.14 / 1.5
  outside, so `make devbox-tests` is a second run of the suite against a stack
  the host does not have.
- **A `$HOME` of its own**, under `~/.local/share/openemux-devbox-agents/<id>/home`
  for an agent's box (`make devbox-where`), `~/.local/share/openemux-devbox/home`
  for the shared one. The
  `~/.openemux` in there is throwaway — your real config, library and playlists
  are never opened. Captures and logs land in that home, which is a plain
  directory on the host, so nothing needs copying out.
- **The checkout at its real path.** Save a file on the host and the next
  `make devbox-app ACTION=restart` runs it. Nothing to sync, nothing to rebuild.
- **No venv.** The app's three runtime dependencies come from apt, and the
  interpreter is spelled `/usr/bin/python3` everywhere. See *The traps* below
  for why that matters.

## The tools

Inside the container, on `PATH`; from the host, one `make` target each.

| Inside | From the host | |
|---|---|---|
| `devbox-app start\|stop\|restart\|status\|log` | `make devbox-app ACTION=…` | the app |
| `devbox-shot [--win] [path]` | `make devbox-shot OUT=… WIN=1` | screenshot |
| `devbox-xdo <xdotool args>` | `make devbox-xdo CMD='key ctrl+f'` | drive it |
| `devbox-res [WxH]` | `make devbox-res RES=520x900` | resize the screen |
| `devbox-rec start\|stop` | `make devbox-rec CMD=start` | record it |
| `devbox-seed [--wipe] [--tour]` | `make devbox-seed` | config + library |
| `devbox-tests [args]` | `make devbox-tests` | the unit suite, in shards (below) |
| `devbox-verify` | `make devbox-verify` | is any of this working? |
| `devbox-x start\|stop\|status` | — | the virtual display |
| `devbox-wl start\|stop\|status\|env` | `make devbox-wl ACTION=…` | the headless Wayland session |
| `devbox-win [--list]` | — | which window is the app's |

Housekeeping: `make devbox-status`, `make devbox-view`, `make devbox-where`,
`make devbox-list`, `make devbox-down` (an agent's box: gone, home and all),
`make devbox-rm` (`PURGE=1` also drops the home, and with it every capture).

Knobs, all overridable on the command line:

```bash
make devbox-up DEVBOX_IMAGE=ubuntu:24.04     # a different base
make devbox-up AGENT=video                   # a box with a name of your choosing
make devbox-up AGENT=shared                  # the maintainer's box on :77
make devbox-up DEVBOX_DISPLAY=:78            # the shared box, if :77 is taken
make devbox-up DEVBOX_GEOMETRY=1920x1080     # a different screen
make devbox-up DEVBOX_ROMS=~/games/roms      # your real library instead of the fake one
```

## Running the suite

`devbox-tests` goes through `scripts/run_tests.py`, the same runner as CI and
`make test` (issue 1094). It splits the test modules into shards balanced on
`tests/durations.json` and runs each in a process of its own, with an Xvnc of
its own (the box has no Xvfb; the runner starts it with `-displayfd`, so it
takes a free display number by itself, and with a VNC socket in the run's
directory instead of a port) and a throwaway session bus. The box's own display
on `$DEVBOX_DISPLAY` is not used, so a run never draws over the app you are
looking at. The shards skip the durability fsync, keep temp files on
`/dev/shm` and draw with cairo.

```bash
make devbox-tests                        # the whole suite: about 2 minutes
make devbox-tests CMD=tests.test_grid    # one module
make devbox-tests CMD=--affected         # only what the branch reaches
make devbox-tests CMD=--coverage         # the combined coverage report
make devbox-tests JOBS=4                 # four shards
make devbox-tests CMD=--no-fast-io       # keep the fsync, the disk and GTK's renderer
```

The number of shards is the CPU count, capped by `MemAvailable` (2.5 GB a
shard above a 6 GB floor); the end of the run prints each shard's tests, time
and peak memory. A module that alone would take longer than 15 s, or than a
shard's share, is spread over several shards by test class: `test_preferences`
held 8.7 GB in one process.

`--affected` is the quick first pass for an agent: the test files the branch
changed and every test file that imports a module it changed, against
`origin/develop`. It never replaces the whole suite before a push.

## The library it opens on

A fresh `~/.openemux` sends the app to first boot, which downloads every
libretro core before it will show a window, and an empty library shows empty
states and nothing else. So `devbox-seed` — which `devbox-app start` runs for
you the first time — marks the bootstrap done and writes a **synthetic
library**: 39 zero-byte files with real No-Intro names across eight consoles,
and the rest of the consoles left empty on purpose, because the checklist wants
two populated consoles *and* the empty state and one library can be both.

Every value it writes goes through `ConfigManager`, so it cannot drift from the
schema the app actually reads.

Two things it turns off, both because they would otherwise be in every capture:
the welcome tour (`--tour` keeps it) and the start-up update check. To get the
real first-boot experience, cores and all: `devbox-app start --first-boot`.

## Driving the app

Keyboard first. `Tab`, `Return` and accelerators survive a different window
size and a changed layout; a click at (412, 260) does not, and it also proves
nothing about whether the UI can be driven from the keyboard.

```bash
make devbox-xdo CMD='key ctrl+f'
make devbox-xdo CMD='type sonic'
make devbox-xdo CMD=win                     # what is being targeted right now
```

`make` splits `CMD=` on whitespace, so an argument that contains a space wants
the script directly: `./devbox/devbox.sh xdo type 'Super Mario'`.

Check the state between steps rather than chaining keystrokes blind — one
`CMD=win` or one screenshot costs a second and saves a whole sequence typed
into the wrong window. `devbox-win` decides what "the app's window" means: the
focused window when it is the app's (that is the open dialog, which is where a
keystroke has to land), otherwise the most recent one.

For a capture of the window rather than the screen, `WIN=1` — it trims GTK4's
client-side shadow, which otherwise pads every image with transparent margin. A
full-screen grab is safe here in a way it is not on the host, since this
display holds the app and nothing else.

The Python driver from the `refresh-screenshots` skill
(`.claude/skills/refresh-screenshots/scripts/{ui,app}.py`) works unchanged in
here — `wmctrl`, `xwininfo`, ImageMagick and `python3-xlib` are all installed.
Point `DISPLAY` at the box's display (`$DEVBOX_DISPLAY` inside it) and `app.Session` behaves exactly as it does outside.

## Wayland

Most users run a Wayland session, and some bugs only exist there: popovers,
focus, grabs, clipboard, scaling. Issues 984 and 985 (submenus flickering, then
clicks no longer reaching the window) came from KDE Plasma on Wayland, which an
X11-only box could never show. So the container also runs a **headless
mutter**, and `WAYLAND=1` (`DEVBOX_WAYLAND=1` inside) points the same tools at
it:

```bash
make devbox-app WAYLAND=1                       # the app on Wayland
make devbox-xdo WAYLAND=1 CMD='key ctrl+f'      # xdotool's verbs
make devbox-xdo WAYLAND=1 CMD='mousemove 520 260'
make devbox-xdo WAYLAND=1 CMD='click 3'
make devbox-shot WAYLAND=1 OUT=/tmp/wl.png      # WIN=1 trims to the window
make devbox-tests WAYLAND=1                     # the suite on Wayland
make devbox-wl ACTION=status                    # the session itself
```

Inside the container, `eval "$(devbox-wl env)"` points a shell at the session
(`GDK_BACKEND=wayland` included) for anything the tools do not cover.

What runs, all of it recorded by pid in `~/.devbox/wl-*.pid` and stopped by
`devbox-wl stop`, `devbox-x stop` and `distrobox stop`:

| | | RSS |
|---|---|---|
| `dbus-daemon` | a private session bus: mutter's D-Bus APIs live on it | 3 MB |
| `pipewire` + `wireplumber` | the screenshots are a ScreenCast stream, read off PipeWire | 25 MB |
| `mutter --headless --virtual-monitor` | the compositor, software rendering, no GPU | 170–200 MB |
| `devbox-wl-drive serve` | input and screenshots | 30 MB |

Up in about a second. The app itself takes about 230 MB, as on X11.

**How the input gets in.** `devbox-wl-drive` holds one
`org.gnome.Mutter.RemoteDesktop` session linked to a `ScreenCast` of the
virtual monitor, and every `devbox-xdo` call is a short client of it. The
events go into mutter's own virtual devices; nothing touches the kernel.
`key`, `keydown`/`keyup`, `type`, `mousemove X Y` (absolute screen pixels),
`click [--repeat N] 1|2|3` (4/5 scroll), `mousedown`/`mouseup` and `sleep`
are there, chained in one call as xdotool allows
(`mousemove 520 260 click 3 key Escape`; `type` takes the rest of the line);
window
ids are not (mutter alone has no API that lists windows), so `win`, `list`,
`--match`, `devbox-res`, `devbox-rec` and `devbox-win` are X11 only. The app
opens maximised (issue 965), so mouse coordinates mean the same on both
sessions at the default size.

**One session at a time for the app.** It owns the container's `~/.openemux`,
so `devbox-app start` refuses to start it on one session while it runs on the
other. The two display servers themselves can be up together; they share
nothing.

**What it does not cover.** The GPU paths (the 985 reporter used Vulkan on real
hardware): rendering is software, as on `:77`. KDE: KWin's `--virtual` mode
works too (the research in issue 994 drove it through
`org_kde_kwin_fake_input` and `ScreenShot2`), but its screenshots need a DRM
render node and it brings most of Plasma into the image, so it is not built in.

### The Wayland traps

Each of these cost a failed run while this was being built.

**`XDG_RUNTIME_DIR` in here is the host's `/run/user/<uid>`**, where the
developer's own `wayland-0` and session bus live. A compositor started with
defaults would put its socket next to theirs, and a client started with
defaults would connect to *their* compositor and type into their desktop.
Everything runs with a private `~/.devbox/wl-run` (mode 0700), a fixed socket
name nobody else uses (`openemux-wl-77`), `DISPLAY` unset (so GTK cannot fall
back to X and report a pass that never touched Wayland), a private session bus
and the system bus pointed at nothing. The driver refuses to serve on any bus
outside that dir, and `devbox-wl start` lists the host's runtime dir before and
after: a new `wayland-*` socket there stops everything. (`/tmp/.X11-unix` is
not compared: mutter runs with `--no-x11`, and other X servers come and go
there all the time.)

**Never `/dev/uinput`.** No `ydotool`, no uinput anything: the container shares
the host's kernel, so a uinput device would be a keyboard on the developer's
desktop — the same accident as `xdotool` hitting the host display.

**Headless mutter opens every render node it can see, NVIDIA's included** —
the device whose wedge once hung Xvnc in `drm_open`. It runs under
`bwrap --tmpfs /dev/dri`, sees none, and says "surfaceless renderer without
GPU".

**WirePlumber opens the host's sound card.** By default it monitors ALSA,
bluez and v4l2, and `/dev/snd` is the host's. Both PipeWire and WirePlumber
run with `/dev/snd` hidden, and a profile in the private dir turns every
monitor but video off.

**Absolute pointer motion needs a ScreenCast stream**, and the stream needs
PipeWire *and* a session manager: without WirePlumber nothing links it, and
the screenshot gets no frames.

**A RemoteDesktop session dies with the D-Bus connection that made it**, so a
pointer moved by a one-shot command stops hovering when the command exits.
That is why there is a daemon.

**The first click after the session starts was dropped once.** The driver
parks the pointer with one motion as soon as the stream is up.

**The pid on file is the program, never the `bwrap` around it.** The program
writes its own pid from inside the sandbox and then execs; stopping it lets
`bwrap` exit on its own. `--die-with-parent` is the wrong tool here: `bwrap`'s
parent is `devbox-wl`, which exits right after start.

### Tests on Wayland

The whole suite runs there **one shard at a time** (`devbox-tests` passes
`-j 1` with `WAYLAND=1`): there is a single compositor, and shards running at
once would share its focus. That is slow, so on Wayland run the modules a change touches
(`make devbox-tests WAYLAND=1 CMD=tests.test_grid`). No test is skipped for
being on Wayland. One fails there and only
there:

| Test | On Wayland | Why |
|---|---|---|
| `test_bigpicture_shell.TheTabs.test_back_to_desktop_on_the_rail_leaves_the_mode` | fails in the full windowed half (`'Open' != 'Back to desktop'`); passes when run alone | focus reaches the "Back to desktop" rail button, but the Big Picture hint bar still shows the previous hint: it is not refreshed after the focus change. A real Wayland-only bug, found by this session (issue 994); it stays in the run so it stays visible |

When a test has to be left out on Wayland, it goes in this table with the
reason.

## The traps

Every one of these was hit while building this, and each is a case where the
wrong thing *looks* like it works.

**distrobox shares the host's network, PID namespace and `/tmp`.** That is
three separate ways for something in here to reach out and touch the desktop
this is supposed to leave alone:

- The X display number must be one the host will never use (`:77`, `:100` and
  up for agents), because
  both places an X server advertises itself are shared. And "something answers
  on `:77`" is not the same question as "that is *my* server": the check is
  that it advertises the VNC extension, which only Xvnc does. Without that
  assertion a display collision would not fail — it would connect, and every
  keystroke below would land on your screen.
- The test run's X servers (one per shard) do not take a fixed number: the
  runner starts them with `-displayfd`, and the server itself takes the lowest
  free display, checking the lock files in the shared `/tmp`. They live for
  one shard and are stopped by pid when it ends.
- Nothing is ever killed by name. `pkill openemux` in here would take down the
  copy *you* have open. Only pids this kit wrote down.
- `pgrep -x openbox` matches **your** window manager. Asking the process table
  whether the WM is running reported yes while `:77` had none — and a display
  with no window manager quietly ignores resize requests, so every "narrow
  layout" capture came out as the wide layout with the right-hand side cut off.
  The question has to be asked of the display: `_NET_SUPPORTING_WM_CHECK`.

**Match `xprop` on the property being *present*, never on its wording for
absent.** There are two wordings, and which one you get depends on history: a
server that has hosted a window manager before answers `not found.`, while one
that never has answers `no such atom on any window`, because nothing has
interned the atom yet. A check written against the first string alone reports a
window manager on every freshly started server — exactly the case where there
is none — so it passed on a reused display and failed on a rebuilt one.

**The host's `PATH` and home come through.** `python3` in here resolves to the
developer's pyenv shim, which has no PyGObject, so the app dies at `import gi`
with an error that looks like a broken container. Everything spells out
`/usr/bin/python3`. Same reason the app is not started through `make run`: that
would use the host's `.venv`.

**`grep -q` at the end of a pipeline lies under `set -o pipefail`.** It exits at
the first match, the producer dies of SIGPIPE, and the pipeline reports 141 —
a failure — for a check that just succeeded. It only shows up once the producer
is big enough to still be writing, which is why it passed for `distrobox list`
and failed for `xdpyinfo`. Capture into a variable and match with `<<<`.

**Do not regenerate the X cookie before deciding to start a server.** Replacing
it under a running Xvnc locks you out of a display that is working perfectly
well. `devbox-x` reads the pid out of `/tmp/.X77-lock` to tell "mine, and
wedged" from "somebody else's, hands off".

**`wmctrl -i` wants a hex window id**; `xdotool` hands out decimal. The pair
silently does nothing at all — the screen shrinks, the window does not, and the
capture comes out cropped instead of narrow.

## What it does not cover

- **A real GPU.** Rendering is software (llvmpipe). Fine for layout, colour and
  every capture; not the place to judge performance.
- **Running a game.** RetroArch opens fullscreen and grabs input, and no core
  is downloaded here anyway. Validate the built argv with a probe and leave the
  real session to a person.
- **Wayland on a GPU, or KDE.** The Wayland session is a software-rendered
  mutter (see *Wayland* above). The packaged apps on real Wayland desktops are
  `packaging/testenv/`'s job.
- **The packages.** Nothing here is installed; it runs from `src/`.

[distrobox]: https://distrobox.it
