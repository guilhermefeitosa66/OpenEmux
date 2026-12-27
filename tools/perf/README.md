# Performance checks

Scripts behind the library-performance scenarios of the test book (issues 899,
900 and the rest of the November 2026 review). They run in the devbox, never on
the developer's screen.

```bash
make devbox-up
# a 3000-game library with art, in the container's own home
./devbox/devbox.sh exec env OPENEMUX_SRC=$PWD/src /usr/bin/python3 -I \
    tools/perf/gen_library.py /home/$USER/.local/share/openemux-devbox/home/games/big 3000 0.8
# point the devbox config at it, then drive a session
./devbox/devbox.sh exec env DEVBOX_REPO=$PWD tools/perf/library_bench.sh --use ~/games/big
./devbox/devbox.sh exec env DEVBOX_REPO=$PWD COLD=1 tools/perf/library_bench.sh big-cold
```

`library_bench.sh` prints one JSON object per step: main-thread and
whole-process settle times after opening "All", searching, zooming in and out,
and the RSS after each step, after ten console visits and back on "All", plus
the number of cards the grids built (from the app log). Compare two checkouts by
running it with `DEVBOX_REPO` pointing at each.

The library lives in the box's home (`~/games/big` inside the container), so
`make devbox-seed --wipe` removes it; the pool of base images under
`_art_pool/` is what every cover is hard-linked from.

## Console switches (issue 1050)

`console_switch_probe.sh` runs the real app and selects every console in the
sidebar from inside the process, twice, timing each switch from the click to
the first painted frame (`sync_ms` for the handler, `paint_ms` until the page
is on screen) and the RSS after it. `PROBE_VIEW` picks the view mode,
`PROBE_RA=1` simulates a RetroAchievements account and switches with a refresh
in flight, `PROBE_PROFILE=<file>` (with `PROBE_PROFILE_KIND=return`, say)
dumps a cProfile of the switches. `PROBE_CONSOLES=4` visits only the first four
consoles, so the pages left stay within the off-screen card budget (all of them
in a cycle is the worst case: every page sleeps before it comes back), and each
switch also reports `settle_ms`, until the main loop is idle again (issue 1282).
Xvnc's frame clock paints in steps of about 250 ms, so compare `paint_ms` on the
Wayland session or not at all; `sync_ms` and `settle_ms` are fine on both.
`PROBE_WAYLAND=1` runs the probe on the box's headless mutter for that. A first
visit fills its page over several frames since issue 1474, and every Xvnc frame
costs up to a second, so `settle_ms` of first visits is only meaningful there too.
`PROBE_EARLY=1` starts switching 300 ms after the window maps, so the first
switches meet the start-up scan, the lookups and the checks (with `PROBE_RA=1`,
a RetroAchievements refresh too).

```bash
./devbox/devbox.sh exec env OPENEMUX_SRC=$PWD/src /usr/bin/python3 -I \
    tools/perf/gen_library.py /home/$USER/.local/share/openemux-devbox/home/games/perf1050 512 0.8
./devbox/devbox.sh exec env DEVBOX_REPO=$PWD PROBE_VIEW=cartridge \
    tools/perf/console_switch_probe.sh /home/$USER/.local/share/openemux-devbox/home/games/perf1050
```
