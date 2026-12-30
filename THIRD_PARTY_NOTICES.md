# Third-Party Notices

OpenEmux itself is licensed under the **MIT License** (see [`LICENSE`](LICENSE)).
It is a *front-end*: it does not include, copy, or link any RetroArch source
code. It launches RetroArch as a separate external program (its own binary /
AppImage) via the command line. Under both the GPL and general copyright law,
running another program at arm's length does not make the calling program a
derivative work, so OpenEmux's own code can be — and is — MIT-licensed.

When OpenEmux **redistributes** third-party software (for example, the vendored
RetroArch bundled inside every Linux package, or libretro cores it downloads),
those components remain under **their own licenses**. This is a "mere
aggregation" of independently-licensed works. The notices below cover the
components OpenEmux ships or fetches.

---

## Theme color schemes

The ready-made themes (issue 1012) reuse published color schemes. Only the
colors are used; no code, picture or other file of any of them is shipped.
The pictures of every ready-made theme are OpenEmux's own (see
`src/openemux/ui/assets/themes/CREDITS.md`).

- **Dracula** — https://draculatheme.com — Copyright (c) Dracula Theme, MIT License.
- **Tokyo Night** — https://github.com/enkia/tokyo-night-vscode-theme — Copyright (c) enkia, MIT License.
- **Rosé Pine** (main and Dawn) — https://rosepinetheme.com (https://github.com/rose-pine/rose-pine-theme) — Copyright (c) Rosé Pine, MIT License.
- **Nord** — https://www.nordtheme.com — Copyright (c) 2016-present Sven Greb, MIT License.
- **Gruvbox** — https://github.com/morhetz/gruvbox — Copyright (c) Pavel Pertsev (morhetz), MIT License.
- **Solarized** — https://ethanschoonover.com/solarized — Copyright (c) 2011 Ethan Schoonover, MIT License.
- **Everforest** — https://github.com/sainnhe/everforest — Copyright (c) 2019 Sainnhe Park, MIT License.

## RetroArch

- **License:** GNU General Public License v3.0 or later (GPL-3.0-or-later)
- **Copyright:** The RetroArch / libretro team and contributors; the OpenEmux
  patches, the OpenEmux project
- **Source:** https://github.com/libretro/RetroArch (upstream);
  https://github.com/guilhermefeitosa66/openemux-retroarch (the build
  OpenEmux ships, below)
- **How OpenEmux uses it:** invoked as a separate program, never linked.
  RetroArch is vendored (`vendors/`, pinned in
  [`vendors/manifest.json`](vendors/manifest.json)) and bundled into the
  OpenEmux packages so a game runs without a separate install. Shipping it
  beside the MIT app is aggregation: OpenEmux's own licence is unaffected.
  On Linux the tree is libretro's own AppImage, unwrapped into the portable
  directory it already was, so no FUSE is needed to run it (issue #328).
- **Unmodified builds:** macOS still bundles libretro's own 1.22.2 build until
  its part of issue 1556 lands; for it, the upstream tag above is the
  corresponding source. aarch64 packages and source runs without `vendors/`
  use a RetroArch installed separately (the distribution's), which OpenEmux
  does not distribute. The GPLv3 licence text ships beside every vendored
  binary (`vendors/RetroArch-COPYING`).

### RetroArch 1.22.2 with OpenEmux patches

Some packages ship **RetroArch 1.22.2 with OpenEmux patches** instead: OpenEmux's
own build of RetroArch from its public fork,
https://github.com/guilhermefeitosa66/openemux-retroarch (issue 1556). The fork
is upstream's `v1.22.2` tag plus a small, frontend-only patch set (a viewport
reserve for the in-game control bar, an overlay key buffer fix and the version
marker `1.22.2-openemux.N`), listed in its `CHANGES-openemux.md` and marked in
the header of every file it modifies. It is still a separate program, run at
arm's length; none of its code is in this repository.

- **License:** GPL-3.0-or-later, like upstream. Every package that carries it
  ships RetroArch's licence text beside it.
- **Corresponding source:** the fork's tag named by the `version` in
  [`vendors/manifest.json`](vendors/manifest.json) (`source`), together with the
  platform's build workflow in the fork (`build_recipe`).
- **Which packages carry it:** Windows x86_64 (the installer and the portable
  zip, issue 1559); Linux x86_64, the AppImage, `.deb`, `.rpm` and the AUR
  packages (`openemux`, `openemux-bin`, `openemux-appimage`, issue 1557); the
  Flatpak, built from source (below, issue 1558); and both macOS disk images,
  Apple Silicon and Intel (one universal app, below, issue 1560).
- **On Linux x86_64** the tree stays libretro's own AppImage contents, its 56
  libraries libretro's bytes; only `usr/bin/retroarch` is replaced by the
  fork's build (`patched_binary` in the manifest, pinned by its sha256),
  made by `.github/workflows/openemux-linux.yml` and `pkg/openemux/` on
  Ubuntu 16.04 like upstream's and checked there against libretro's binary.
- It is not an official libretro build: problems with it go to OpenEmux, not
  to libretro.

## libretro API

- **License:** MIT
- **Source:** https://github.com/libretro/libretro-common /
  https://www.libretro.com/
- **How OpenEmux uses it:** OpenEmux does not link the libretro API directly;
  RetroArch does. Listed for completeness.

## libretro-database data

- **License:** Creative Commons Attribution-ShareAlike 4.0 International
  (CC BY-SA 4.0), https://creativecommons.org/licenses/by-sa/4.0/
- **Source:** https://github.com/libretro/libretro-database
- **What OpenEmux ships from it, adapted:**
  - `src/openemux/data/game_facts.tsv`, the offline game info database: per
    console and CRC32, the developer, publisher, genre, franchise, release
    year and month and number of players from `metadat/` (issue 1217). Built
    by `tools/build_game_facts.py`.
  - `src/openemux/data/arcade_sets.tsv`: arcade set names and titles from
    `metadat/fbneo-split/FBNeo - Arcade Games.dat` (issue 1142). Built by
    `tools/build_arcade_sets.py`.
- **Obligation:** attribution, and these two files stay under CC BY-SA 4.0
  (each says so in its header), not OpenEmux's MIT license. They are separate
  data files read at runtime, not part of OpenEmux's code.

## libretro cores

- **License:** varies per core (GPLv2, GPLv3, and others; a few carry
  non-commercial or other terms).
- **Source:** https://docs.libretro.com/development/licenses/
- **How OpenEmux uses it:** cores are **downloaded at runtime** from the official
  RetroArch Buildbot (https://buildbot.libretro.com/) into the user's own
  configuration directory. OpenEmux does not redistribute cores in this
  repository. Each core is governed by its individual license.
- **Core system files:** the data files some cores read from RetroArch's
  system folder are downloaded the same way, from
  `https://buildbot.libretro.com/assets/system/<name>.zip`, and copied
  there at launch: PPSSPP's `PPSSPP/` (issue 1359, PPSSPP's own assets,
  GPLv2+) and Dolphin's `dolphin-emu/Sys/` (issue 1513, Dolphin's own data,
  GPLv2+, its fonts under the licences in `Sys/GC/font-licenses.txt`). No
  console BIOS or firmware is among them, and OpenEmux does not redistribute
  them.

## libretro-database (cheat codes and arcade set names)

- **License:** Creative Commons Attribution-ShareAlike 4.0 International
  (CC BY-SA 4.0), https://creativecommons.org/licenses/by-sa/4.0/
- **Copyright:** The libretro team and contributors
- **Source:** https://github.com/libretro/libretro-database
- **How OpenEmux uses it:**
  - **Cheat codes** (issue 1214): the Cheats dialog's "Find codes…" page
    offers the codes of the database's `cht/` folder. The database is
    **downloaded at runtime**, only when the user presses its Download
    button, from the RetroArch Buildbot
    (https://buildbot.libretro.com/assets/frontend/cheats.zip), and kept as
    that zip in OpenEmux's runtime directory. OpenEmux does not redistribute
    it. The page names the source and the licence.
  - **Arcade set names** (issue 1142): `src/openemux/data/arcade_sets.tsv` is
    built from the database by `tools/build_arcade_sets.py` and shipped under
    CC BY-SA 4.0, credited in the file's header.

## PokeDaisy libretro cores (optional)

- **Attribution:** Based on PokeDaisy by Lidor Itzhari - https://github.com/lidor30/pokedaisy
- **License:** GNU General Public License version 3, with an additional term
  under its section 7(b): the attribution above must be preserved. Inside the
  cores: mGBA and armGBA (MPL 2.0), DSperate, dsperate-lr and melonDS
  (GPL 3.0), zlib (zlib License), libretro.h (MIT).
- **Source:** https://gitlab.com/pokedaisy/pokedaisy; built from its stable
  tags by https://github.com/guilhermefeitosa66/openemux-cores, whose every
  release carries the upstream tag and commit, the source archive and the
  licence texts.
- **How OpenEmux uses it:** never installed by default and never the
  default core. When the user chooses a PokeDaisy core for a console or a game,
  OpenEmux downloads it from the `openemux-cores` releases, checks its SHA-256
  against the release's `manifest.json` and installs it with the other cores.
  RetroArch loads it in its own process; nothing of it is linked into
  OpenEmux, which stays MIT.

---

## No-Intro and Redump dump lists

The dump check (issue 1211) compares each game's checksums with a list built
by `tools/generate_identity_db.py` from the DAT files of
[No-Intro](https://datomatic.no-intro.org/) (cartridges) and
[Redump](https://redump.info/) (discs). The list holds only names and
checksums, never game data, and ships as `src/openemux/data/identity.db.zip`
in every package (built from the DATs of 2026-12-08: No-Intro's daily pack and
Redump's datfiles for GameCube, Mega CD, Saturn, Dreamcast, PlayStation, PSP
and PC Engine CD).

- **No-Intro:** the data is published under Dat-o-Matic's
  [Data Usage License](https://datomatic.no-intro.org/terms.html) (2026-09-11),
  which allows any use, redistribution included, with no attribution required.
  It does not cover the images users upload there, which OpenEmux never uses.
- **Redump:** its [About page](https://redump.info/about) says the data is
  considered public domain.

Neither asks for credit; both are named here because the names and checksums
are their work. OpenEmux never downloads from either site: the DATs are
downloaded by hand when the list is rebuilt.

---

## The Windows bundle

The Linux packages depend on the distribution's GTK stack and install nothing of
it. The Windows installer and portable zip have nowhere to depend on, so they
**redistribute** a Windows build of that whole stack, taken unmodified from the
MSYS2 UCRT64 repository (https://repo.msys2.org/mingw/ucrt64/). The exact
package set and versions are pinned in
[`packaging/windows/packages.lock`](packaging/windows/packages.lock), which is
the authoritative list of what any given build shipped.

The components are redistributed as unmodified dynamic libraries, and OpenEmux
links none of them statically.

### GTK 4, libadwaita, GLib, Pango, gdk-pixbuf, librsvg

- **License:** GNU Lesser General Public License, v2.1 or later (LGPL-2.1+)
- **Source:** https://gitlab.gnome.org/GNOME/ — and, for the exact Windows
  builds shipped, the MSYS2 packages named in `packages.lock`, whose own
  sources are at https://github.com/msys2/MINGW-packages
- **Obligation when redistributing:** the LGPL requires that a user be able to
  replace these libraries with their own versions. The bundle satisfies this by
  shipping them as ordinary, separate `.dll` files in `bin\`, which the user can
  substitute; nothing is statically linked and no relinking is required.

### GStreamer (core and base libraries)

- **License:** GNU Lesser General Public License, v2.1 or later (LGPL-2.1+)
- **Source:** https://gitlab.freedesktop.org/gstreamer/gstreamer
- **How OpenEmux uses it:** it does not. GTK 4 declares it as a dependency for
  its optional media-playback backend, so it arrives with the GTK packages and
  is shipped rather than second-guessed. Only the core and base *libraries* are
  included — none of the plugin sets whose licences vary.

### Python

- **License:** Python Software Foundation License 2.0
- **Source:** https://www.python.org/
- **How OpenEmux uses it:** the bundled interpreter runs the application.

### PyGObject and pycairo

- **License:** LGPL-2.1+ (PyGObject), LGPL-2.1 / MPL-1.1 (pycairo)
- **Source:** https://gitlab.gnome.org/GNOME/pygobject ,
  https://github.com/pygobject/pycairo

### SDL2

- **License:** zlib License
- **Source:** https://www.libsdl.org/
- **How OpenEmux uses it:** the gamepad backend on Windows, where Linux's
  evdev interface does not exist.

### Adwaita icon theme, Cantarell, Source Code Pro

- **License:** CC-BY-SA-3.0 (icon theme), SIL Open Font License 1.1 (fonts)
- **Source:** https://gitlab.gnome.org/GNOME/adwaita-icon-theme ,
  https://gitlab.gnome.org/GNOME/cantarell-fonts ,
  https://github.com/adobe-fonts/source-code-pro

### RetroArch 1.22.2 with OpenEmux patches (bundled in the Flatpak)

The Flatpak (`io.github.guilhermefeitosa66.OpenEmux`) builds and ships
**RetroArch 1.22.2 with OpenEmux patches** (issue 1558): a modified RetroArch,
distributed under the GPLv3 like the original.

- **Corresponding source:** the public fork
  [`guilhermefeitosa66/openemux-retroarch`](https://github.com/guilhermefeitosa66/openemux-retroarch),
  tag `v1.22.2-openemux.1` (commit `9f1b09d6aeb477589af5074f417e0b51c80f7241`),
  which is upstream's `v1.22.2` plus the changes listed in its
  `CHANGES-openemux.md` and marked in each modified file's header. The build
  recipe is the `retroarch` module of
  [`packaging/flatpak/io.github.guilhermefeitosa66.OpenEmux.yaml`](packaging/flatpak/io.github.guilhermefeitosa66.OpenEmux.yaml):
  flatpak-builder runs the fork's own `configure` and `make` against the GNOME
  runtime. No RetroArch source is in this repository.
- **Licence text:** the fork's `COPYING`, installed in the Flatpak as
  `share/licenses/io.github.guilhermefeitosa66.OpenEmux/RetroArch-COPYING`.
- **How OpenEmux uses it:** as everywhere else, a separate program it starts
  with a command line, never linked: an aggregation, so OpenEmux's own code
  stays MIT.

### RetroArch (bundled, Windows only)

The Windows artifacts ship **RetroArch 1.22.2 with OpenEmux patches** (see
above) so that OpenEmux works without a separate install: libretro's own
`RetroArch.7z` tree for Windows x86_64, unchanged, with `retroarch.exe` replaced
by the one the fork's `openemux-windows.yml` workflow builds, in libretro's own
cross-compilation image and checked against the official exe (the same DLLs,
the same features). This is a redistribution of a GPLv3 binary and carries the
obligations above: the build is pinned in
[`vendors/manifest.json`](vendors/manifest.json), RetroArch's own licence text
ships beside the executable inside the bundle as `COPYING`, and
`README-OpenEmux.txt` beside it says which build it is and where its source is.
The installer's licence page (`LICENSES.txt`) shows OpenEmux's licence followed
by that notice.

That licence text does not come from the archive. The upstream `RetroArch.7z`
contains no `COPYING` of its own -- only `assets/COPYING`, which is CC-BY-4.0
and covers the assets -- so
[`vendors/RetroArch-COPYING`](vendors/RetroArch-COPYING) is the `COPYING` from
the same upstream tag, committed here and recorded in the manifest with its
hash. Refresh it whenever the vendored RetroArch version changes.

### RetroArch (bundled, macOS)

Both macOS disk images ship **RetroArch 1.22.2 with OpenEmux patches** (see
above) inside `OpenEmux.app`, at
`Contents/Resources/vendors/RetroArch-macOS/RetroArch.app`: libretro's own
universal `RetroArch_Metal.app` for 1.22.2, unchanged, with
`Contents/MacOS/RetroArch` replaced by the universal (arm64 and x86_64) binary
the fork's `openemux-macos.yml` workflow builds with upstream's Xcode recipe and
checks against the official one (the same architectures, linked frameworks and
features, on Apple Silicon and on Intel). Like libretro's, that binary links
libretro's prebuilt Apple dependencies statically (FFmpeg with x264, libvpx and
Opus; SDL2; mbedTLS; KSCrash) from
[`libretro/retroarch-apple-deps`](https://github.com/libretro/retroarch-apple-deps)
at the commit `vendors/manifest.json` names (`build_deps`), whose submodules are
those libraries' sources and whose build scripts are their recipes; together
with the fork's tag and workflow they are the corresponding source.

Replacing the binary breaks libretro's Developer ID signature and
notarization, so the app is re-signed ad hoc (`codesign --force --deep -s -`),
without libretro's entitlements and provisioning profile, which belong to
libretro's Apple team. OpenEmux's macOS build is already an unsigned beta, so
nothing changes for the user beyond what the release notes' macOS section says.

The obligations above apply: the build is pinned in
[`vendors/manifest.json`](vendors/manifest.json), RetroArch's licence text ships
beside the app as `Contents/Resources/vendors/RetroArch-COPYING` (the same
[`vendors/RetroArch-COPYING`](vendors/RetroArch-COPYING) as on Windows, from
the upstream tag), and
`RetroArch-README-OpenEmux.txt` beside it says which build it is and where its
source is (written from the manifest by `packaging/macos/retroarch_notice.py`).

### RetroArch assets (bundled, Windows only)

- **License:** CC-BY-4.0
- **Source:** https://github.com/libretro/retroarch-assets
- **How OpenEmux uses it:** it does not, directly. The assets directory travels
  inside the bundled RetroArch, which reads its own menu artwork and fonts from
  it. Its licence ships with it, as `assets/COPYING`.

**libretro cores are not included.** They are downloaded from the buildbot on
first launch, exactly as on Linux, which keeps their many different licences out
of the installer entirely.

---

> This file is informational and is **not legal advice**. If you plan to
> redistribute OpenEmux together with RetroArch and/or cores commercially or at
> scale, review each component's license (and any trademark terms) for your
> specific case.
