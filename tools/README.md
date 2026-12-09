# Tools

Developer tooling that is not part of the shipped application code. Nothing
here is imported by the app, and nothing here ships in a package.

| Tool | What it is for | How to run it |
| --- | --- | --- |
| `generate_name_db.py` | Regenerates the game-name database the cover lookup reads | `make name-db` |
| `build_arcade_sets.py` | Rebuilds the arcade set names and titles (`src/openemux/data/arcade_sets.tsv`) from libretro-database (issue 1142) | see the script's docstring |
| `draw_arcade_icon.py` | Draws the 32 px Arcade console icon from OpenEmu's 16 px one (issue 1142) | see the script's docstring |
| `icon_browser.py` | Browse the symbolic icons the UI is allowed to use | `make icons` |
| `gen_retroarch_input_defaults.py` | Regenerate RetroArch's default input table every launch starts from (issue #759), after a RetroArch bump | see the script's docstring |
| `gen_cartridge_colors.py` | Generate the per-colour copies of every cartridge frame | see below |
| `import_cartridge_frames.py` | Put the Android relief cartridge frames into the desktop SVGs | see below |
| `make_see_through_layers.py` | Make each console's see-through layers (board, clearness, outline) from its white shell (issue 1236) | see below |
| `draw_console_icons.py` | Draw the console icons OpenEmu has none of (Dreamcast; Arcade once the console exists), 16 px and 32 px, the same art as the Android app's (issue 1194) | in the script |
| `export_controller_art.py` | Export the Android bundled skins' controller art for the desktop input page (issue 814) | see below |
| `selection_input_harness.py` | Drive the real grid with synthesized input on a nested X server | see below |
| `grid_virtualization_probe.py` | Assert the grid still builds only a screenful of cards | see below |
| `phone_shots.py` | The site's Android in-game shots: a bundled skin over a demo gameplay frame | see `docs/DEVELOPMENT.md` (Android and Share nearby captures) |
| `site_captures.py` | The site's high-resolution desktop captures, taken in the devbox | see `docs/DEVELOPMENT.md` (The website) |

The last three exist because the unit suite cannot reach what they check:
without a display, constructing a GTK widget segfaults the interpreter
(`tests/gtk_display.py`), so nothing under `tests/` ever builds a `RomGrid`.
They run against [Xephyr], a nested X server, and each one exits `0` when
every check passes — which is what makes them usable from the regression test
book rather than only by hand.

[Xephyr]: https://www.freedesktop.org/wiki/Software/Xephyr/

The website itself (its source, `build_site.py`, `site_art.py` and the
published pages) lives in its own repository,
[`site-openemux-libre-apps-org`](https://github.com/guilhermefeitosa66/site-openemux-libre-apps-org),
checked out at `../site-openemux-libre-apps-org`. The site's capture tools
(`phone_shots.py`, `site_captures.py`) stay here because they run the app;
what they write is copied into that repository's `public/assets/`.

## `generate_name_db.py` — the game-name database (issue #184)

Regenerates `src/openemux/data/games.db.zip`: the SQLite + FTS5 game-name
base consumed by the staged cover lookup (issue #175, stage 1 and stage 4)
and the manual cover-picker suggestions (issue #185).

```bash
make name-db                       # uses ../openemux-artwork
make name-db MIRROR=/path/mirror DATS=/path/dats
```

### Source of truth

A local checkout of [`openemux-artwork`](https://github.com/guilhermefeitosa66/openemux-artwork)
— the project's own mirror. Every row in the database corresponds to an
artwork file that actually exists there, the stored stems already carry the
libretro filename convention (`&*/:` etc. replaced with `_`), and a
regeneration needs nothing beyond `git pull` in the mirror — zero load on
libretro's infrastructure. The upstream thumbnail set changes rarely
(once in 2025), so regenerating 1–2× a year after a mirror sync is enough.

The first version of this base was built end-to-end by
[@mozertdev](https://github.com/mozertdev) (#188), who prototyped the whole
pipeline and settled the FTS5 approach; this generator reproduces it from
the mirror.

### Delivery

The zip ships **inside the package tree** (`src/openemux/data/`), so every
packaging path that ships `src/openemux` — AppImage, .deb/.rpm, Flatpak,
source checkout — carries it automatically (~2 MB). The app extracts it on
first use to `~/.openemux/artwork-index/games.db`
(`openemux.core.artwork_index`). This full cross-system shape supersedes
the per-system `index/<System>.db` delivery sketched in #175.

### Optional: CRC index (stage 1)

Passing `DATS=<dir>` — a directory of logiqx-XML DAT files named
`<Thumbnail System Name>.dat` (from
[libretro-database](https://github.com/libretro/libretro-database),
No-Intro/Redump) — adds the `crc_index` table, which lets stage 1 of the
lookup ladder resolve a renamed ROM by CRC32. Only entries whose name has
artwork in the mirror are kept. Without DATs the table is absent and the
app silently skips the hash stage.

## `games.db` schema

```sql
games(id INTEGER PRIMARY KEY, name TEXT, system TEXT)
games_fts    -- FTS5 over (name, system), content='games'
crc_index(crc32 TEXT, system TEXT, name TEXT)   -- optional
```

`name` is the artwork filename stem; `system` the libretro thumbnail
system name (e.g. `Nintendo - Super Nintendo Entertainment System`).

## `generate_identity_db.py` — the No-Intro / Redump dump list (issue 1211)

Builds `src/openemux/data/identity.db.zip`, the list the dump check
(`openemux.core.identity`) compares each game with, from a folder of Logiqx
XML DAT files:

```bash
make identity-db DATS=/path/to/dats
```

- **Where the DATs come from.** No-Intro's from
  [Dat-o-Matic](https://datomatic.no-intro.org/) (its daily pack, "Standard
  DAT"), Redump's from [redump.info](https://redump.info/downloads/). Both are
  downloaded **by hand**: Dat-o-Matic bans automated clients, and
  redump.info's robots.txt disallows `/datfile/`. The app never downloads
  them either.
- **Which consoles.** A DAT counts when its header `<name>` is a console's
  `thumbnail_system` in `core/systems.py`, after a trailing note such as
  `(Headerless)` or `(Parent-Clone)` is dropped, or one of the few names in
  `SYSTEM_ALIASES`. Any other DAT is skipped with a line in the log.
- **What goes in.** For each dump: its name, the region, languages and
  revision read from the name, the name without its tags (`game_key`), the
  source (Redump when the header names it, otherwise No-Intro), and the size,
  CRC32 and SHA-1 of each file. A disc's `.cue` or `.gdi` is left out: a
  user's sheet differs in spacing and naming, so only the tracks are compared.
- **Reproducible.** Rows are sorted and the zip has a fixed timestamp: the
  same DATs give the same file. `meta.version` is a hash of the contents,
  which the app uses to tell a new list from the old one.

The schema is `identity.SCHEMA`:

```sql
meta(key, value)        -- format, version, dats
dumps(id, system, name, game_key, region, languages, revision, source, tracks)
files(dump_id, size, crc32, sha1)
```

Licences: No-Intro's Data Usage License and Redump's public-domain statement
(see `THIRD_PARTY_NOTICES.md`).

## `icon_browser.py` — pick an icon for the UI

A searchable grid of the symbolic icons, rendered through the app's own theme
and stylesheet, with the icon name under each one; clicking one copies its name
to the clipboard. The icons the view modes use today are
marked, so a candidate can be compared against what is already in the UI.

```bash
make icons                  # browse everything
make icons FILTER=view      # open on a filter
```

**Only Adwaita is listed, deliberately.** The developer's desktop usually has
extra icon themes installed (Papirus, Numix, Mint's XApp set) and the running
GTK theme happily offers all of them — but an icon from those renders as a
broken image on a stock GNOME system, inside the Flatpak's GNOME runtime, or on
any distro without that theme package. `adwaita-icon-theme` is what the
packages declare as a dependency, so Adwaita plus GTK's own built-ins is exactly
the safe set.

## `gen_cartridge_colors.py` — the coloured cartridge frames

Writes a `<CONSOLE>-<colour>.svg` beside every cartridge frame: the original
file plus a "Colorize" filter (Inkscape's *Filters > Color > Colorize* chain —
desaturate, flat colour, multiply, clip back to the art's alpha) applied to the
element labelled `frame`. The label-clip marker is never touched, and the
colours come from issue #79.

```bash
.venv/bin/python tools/gen_cartridge_colors.py          # every base frame
.venv/bin/python tools/gen_cartridge_colors.py MD SMS   # only these
```

It reads the SVGs through `Rsvg` to measure each shell, so it needs the
PyGObject stack — the project venv, not a bare `python3` (see the pyenv trap in
[`packaging/README.md`](../packaging/README.md)).

The chain carries one primitive Inkscape's does not: a linear luminance ramp
between the desaturate and the flood. `multiply` can only darken, so a black
shell (MD, SMS) multiplied by any colour stays black; the ramp normalises each
console's own plastic to the same light-grey band first — measured from the
embedded artwork — which is what makes one colour read the same across every
console.

Relief frames (art embedded as WebP, see below) are skipped: their colours come
already baked from the Android generator.

"Clear" gets no copy: it is a see-through shell the app generates (see
`make_see_through_layers.py` below).

## `import_cartridge_frames.py` — the relief cartridge frames

Twenty-three consoles (all but SFC) have relief frames: real height, cast
shadows, embossed lettering. They are rendered by the Android app's generator,
`pkg/android/openemux/tools/render-cartridge-frames.py` in
[openemux-android](https://github.com/guilhermefeitosa66/openemux-android),
which is their only source: change a frame there, then import it here.

```bash
.venv/bin/python tools/import_cartridge_frames.py            # every relief frame
.venv/bin/python tools/import_cartridge_frames.py GB FC      # only these
.venv/bin/python tools/import_cartridge_frames.py --from DIR # drawables elsewhere
```

It reads `cart_<console>[_<colour>].webp` from the Android checkout's
`src/main/res/drawable-nodpi` (next to this repository by default) and embeds
each one, as is, in the matching `<CONSOLE>[-<colour>].svg`, dropping the
colour variant's "Colorize" filter: the WebP is already coloured, and coloured
better than the filter could (the label window's shadow and the metal contacts
keep their own colour). The `label-clip` marker and the rest of the file stay as
they were, and a raster whose shape is not the frame's is refused. Stdlib only.

The art is WebP because PNG would make the frames three times heavier; librsvg
2.58 and later decode it on their own (`tests/test_cartridge_render.py` fails if
the shells come out blank). The Android `bake-frames.py` goes the other way for
SFC, which stays hand-drawn.

The generator's "Clear" shells are not imported: the app draws clear as a
see-through shell of its own (see `make_see_through_layers.py` below).

## `make_see_through_layers.py` — the see-through shells' layers

A cartridge colour below full opacity (`#rrggbbaa`, the "Opacity" slider of
the Custom Color dialog, and the named "Clear") is a see-through shell (issue
1236). The app mixes the shell in that colour like any custom colour, then
makes it see-through with the console's layers, `see-through/<CONSOLE>.svg`
next to the frames, which this tool makes from the white shell:

- `board`: the circuit board seen through the plastic. Its size, place, edge
  contacts and parts come from `BOARDS`, which follows the real cartridges
  (board drawings and reproductions for GB, GBC, GBA, FC and MD, photos for
  the rest). Inside the shell, never under the label window.
- `clearness`: how much of the shell a fully clear one lets through: the flat
  faces, but not the ridges, grooves or outline, which stay readable.
- `shell-silhouette`: the solid outline, which `core/cartridge_render.py`
  casts the shadow from and cuts it out under, so the shadow never shows
  through the plastic.

```bash
.venv/bin/python tools/make_see_through_layers.py          # every console with a white shell
.venv/bin/python tools/make_see_through_layers.py GB N64   # only these
```

Needs Pillow (`requirements-dev.txt`) and the PyGObject stack (it rasterizes
the white shell through `CartridgeFrame`). Re-run it after importing new relief
frames, regenerating SFC's colours or changing `BOARDS`. Android draws its own
shells; the same see-through shell belongs in its generator too.

## `export_controller_art.py` — the controller drawings

The input page draws each console's controller from the Android app's bundled
skins (OpenEmux's own skin format, `pkg/android/openemux/docs/skin-format.md`
in openemux-android). Change a skin there, then export it here.

```bash
.venv/bin/python tools/export_controller_art.py               # every console
.venv/bin/python tools/export_controller_art.py N64 PS        # only these
.venv/bin/python tools/export_controller_art.py --android DIR # another checkout
.venv/bin/python tools/export_controller_art.py --skins DIR   # a folder of <CONSOLE>.zip
```

It reads the default `<CONSOLE>.zip` of each console from the Android checkout
(next to this repository by default; put it on `origin/openemux-mobile`
first), takes the `phone-portrait` layout, crops it 16 px below the screens and
the frame and scales it to half size. It writes
`src/openemux/ui/assets/controllers/<CONSOLE>/`: `background.png`, each
control's image (a D-pad's pad, a stick's base and knob) and a `layout.json`
that `openemux.core.controller_layouts` reads. Quick actions, the frame and
the screens are left out. Truecolor PNG, deterministic: a re-run with the same
skins leaves no diff. Needs Pillow (`requirements-dev.txt`).

## `selection_input_harness.py` — grid input, on a real display

Runs the production `RomGrid` inside a `ScrolledWindow` on a nested X server
and drives it with XTest-synthesized pointer and keyboard events. It is the
only thing in the repository that exercises the GTK gesture stack — claims,
propagation, item activation.

```bash
Xephyr :7 -screen 900x650 &
DISPLAY=:7 GDK_BACKEND=x11 PYTHONPATH=src .venv/bin/python tools/selection_input_harness.py
# HARNESS_CARDS=4 (default 12) picks the library size; 4 leaves empty page
# space so the click-on-empty and band-geometry checks run.
```

Covered here and nowhere else: selection by pointer (Ctrl-click, Shift-range,
click-to-clear, launch), selection by keyboard (Shift+arrow ranges and where
they re-root), the rubber band — including that it selects exactly the cards it
was drawn over rather than merely the right *number* of them — one card per ROM
on screen with no card bound to two games, filtering and the dropping of a
filtered-out selection, focus memory across leaving and re-entering the grid,
per-ROM artwork refresh finding the right ROM, and one context menu open at a
time (issue #275).

Those last checks exist because each behaviour *was* implemented against "one
live widget per ROM, forever, in a stable list" — the invariant virtualization
deleted (issue #219). This harness is the net that migration had to keep green.

## `grid_virtualization_probe.py` — does the grid still recycle cards?

Puts the production grid on a nested X server twice, once on a small library
and once on one ten times bigger, and asserts the two build the *same* number
of cards. The grid used to be a `Gtk.FlowBox` with one live widget per ROM:
opening "All consoles" on a few thousand games built tens of thousands of
widgets before the first frame and held a decoded texture per card for as long
as the page existed (issue #219).

```bash
Xephyr :9 -screen 900x650 &
DISPLAY=:9 GDK_BACKEND=x11 PYTHONPATH=src .venv/bin/python tools/grid_virtualization_probe.py
```

Exit code `0` and `RT-034 OK` on stdout when the grid virtualizes.
