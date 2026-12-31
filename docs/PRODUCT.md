# OpenEmux — Product direction

This document says what OpenEmux is, what it deliberately is not, and how its
interface looks and speaks. Read it before proposing a change to the
experience: a pull request can be technically sound and still pull the app
somewhere it is not meant to go, and reviews point here when that happens.

It describes the app as it is today. Where the code falls short of a rule (and
in a few places it does), the gap is written down next to the rule instead of
being hidden. For *how* to contribute (branches, commits, what a complete pull
request contains) read [CONTRIBUTING.md](../CONTRIBUTING.md); for how to build
and run the app, the [Developer Guide](DEVELOPMENT.md).

## Product vision

**OpenEmux is a library first.** You browse a cover-art library of the games
you own, pick one and play. Everything else (scanning, covers, cores, input
profiles, shaders) exists to make those three steps feel effortless, and the
frontend gets out of the way once the game starts: the in-game controls live
inside RetroArch, not in a second layer on top of it (see
[the in-game controls live inside RetroArch](DEVELOPMENT.md#the-in-game-controls-live-inside-retroarch)).

**It is inspired by OpenEmu.** OpenEmu made retro gaming on the Mac feel
effortless and beautiful; OpenEmux brings a similar experience to the Linux
desktop, and to Windows through the same GTK/libadwaita interface. It is not a
fork, uses no OpenEmu code, and is not affiliated with or endorsed by the
OpenEmu Team; the console icons are OpenEmu's artwork, redistributed under its
BSD license. The README states the relationship in full, and that statement is
the reference:
[OpenEmux and OpenEmu](../README.md#openemux-and-openemu). The Android app is
an independent design, with a page of its own in the
[lookbook](design/android.md).

**Who it is for.** People who have their own games and want a simple,
good-looking library on their desktop, with a controller in hand and no config
file in sight. It is not built for people who want to tune emulators: they
already have RetroArch, and OpenEmux never stands between them and it.

## Principles

- **Simplicity and clarity over options.** A new setting is a cost every user
  pays in reading, and a new screen more so. When a choice can be made well on
  the user's behalf, make it.
- **Sane defaults: it works after first boot.** The first-boot bootstrap
  creates the directories, seeds the input profiles and playlists and downloads
  the libretro cores, so a user with ROMs can play without opening Preferences.
  A feature that only works after configuration is not finished.
- **Plain, literal naming.** "Black", not "Onyx"; "Red", not "Crimson". The
  cartridge colors are the live example: black, white, red, blue, green,
  yellow, orange, purple, pink, teal, gold and clear. A name says what the
  thing is, in words a user already knows.
- **Offline-first and private.** No OpenEmux account, no telemetry, no ads.
  The network is used for things the user can see and trace back to an action
  or a setting: downloading cores and shaders (libretro Buildbot; the optional
  PokeDaisy cores from the project's own `openemux-cores` releases, only when
  the user picks one; libretro's cheat database, only when the user presses
  Download in a game's Cheats), cover art
  (libretro thumbnails, the project's artwork mirror, ScreenScraper), the
  update check, the optional services a user signs into themselves
  (ScreenScraper, RetroAchievements, SteamGridDB for Steam artwork), and
  playing together over the internet, only after the user picks it and
  accepts its warning (libretro's lobby, asked over plain HTTP which relay
  to use, and libretro's relay servers, which carry the game). The
  library, the config and the play history stay on the machine. The
  automatic checks (a newer OpenEmux, rebuilt cores) never hold the app
  back from opening, run at most once a week, and honour a server's
  `Retry-After`.
- **RetroArch/libretro is the only emulation backend.** OpenEmux launches
  RetroArch (bundled or the system's) with a libretro core. Plans for embedded
  cores were evaluated and dropped; optimizing how RetroArch is used is the
  direction.
- **No ROMs, no BIOS, ever.** OpenEmux plays the games you own. It does not
  ship, download, link to or help find game or BIOS files.
- **UI and logic stay apart.** GTK and libadwaita code lives in
  `src/openemux/ui/`, everything else in `src/openemux/core/`, so the logic is
  tested without a display and the interface stays a thin layer over it.

## Non-goals

These are directions the project has ruled out. A pull request toward one of
them will be declined however well it is written, so raise it in an issue
first if you think the reasoning should change.

- **A RetroArch settings panel.** OpenEmux exposes what a library user needs.
  Per-console core choice, input mapping, shaders and a short, curated set of
  graphics settings for the 3D consoles (resolution, filters, widescreen, in
  plain words, per console or per game; issue 1530) are the ceiling of what it
  configures, not a floor to build up from. Anything beyond that is RetroArch's
  own menu, one hotkey away in game.
- **A generic launcher.** It is not a frontend for Steam, native Linux games or
  arbitrary executables.
- **A different toolkit.** No web, Electron or Qt interface, and no second UI
  stack next to GTK 4 and libadwaita.
- **Heavy new frameworks or runtime dependencies.** Each one is something every
  package format (AppImage, .deb, .rpm, Arch, Flatpak, Windows) has to ship and
  keep working. A small, well-maintained library for a real need is fine,
  discussed in an issue; a framework is not.
- **Accounts or cloud services of its own.** No sign-in, no sync service, no
  server the project would have to run.
- **ROM or BIOS sourcing,** in any form (see Principles).
- **Current consoles.** No console whose generation is still sold and
  supported by its maker (PlayStation 4/5, Nintendo Switch, Xbox One/Series).
  Today the scope ends at the PlayStation 2 (with the PSP) and the Wii (with
  the handhelds up to the 3DS), and no Xbox.

## Design system

OpenEmux has one look per surface, and the details of each (every component,
its states, the tokens, the screenshots and the gaps) live in the
**lookbook**, [`docs/design/LOOKBOOK.md`](design/LOOKBOOK.md). This section
keeps only the principles; where the two seem to disagree, the lookbook has the
detail and this section has the intent, and both are fixed in the same pull
request.

- **One look per surface.** The desktop follows the
  [GNOME Human Interface Guidelines](https://developer.gnome.org/hig/) and is
  built from libadwaita ([desktop.md](design/desktop.md)). Big Picture is the
  TV-distance, gamepad-first mode of the same app
  ([big-picture.md](design/big-picture.md), rationale in
  [BIG_PICTURE.md](BIG_PICTURE.md)). The Android app has its own Compose
  design, touch and gamepad ([android.md](design/android.md)).
- **Stock components first.** A stock Adwaita widget or style class before
  custom code or CSS on the desktop (`style.css` says so in its first line);
  the app's existing composables on Android; the existing `bigpicture/`
  widgets in Big Picture. A new component is the last resort, and it enters
  the lookbook in the same pull request.
- **Theme roles, not colors.** Colors come from the theme's named roles
  (Adwaita's named colors on the desktop, the `Oe` palette on Android), so
  light, dark, the accent color and user themes keep working. The few
  hard-coded colors are listed with their reason in
  [foundations.md](design/foundations.md); a new one needs the same kind of
  reason.
- **One right way to tell the user something**: a toast when nothing needs an
  answer, a banner while something is still true or running, an alert dialog
  when the user has to decide or the action destroys something
  ([patterns.md](design/patterns.md)).
- **Every action without a mouse**, by keyboard and by gamepad, with a visible
  focus; every icon-only control with a tooltip and an accessible label.
- **Every width.** The desktop window works down to 360 px wide; the Android
  app on phones, tablets and in landscape.
- **Every surface the feature reaches.** A desktop feature says what it does in
  Big Picture and, when the Android app has the same feature, on Android, even
  if the answer is "not shown there".
- **Plain words.** Sentence case, short literal names ("Black", not "Onyx"),
  a real ellipsis "…" on actions that open a dialog, and every string
  translatable in all eight locales
  ([foundations.md, "Writing"](design/foundations.md#8-writing)).

Where today's app breaks one of these rules, the gap is written next to the
rule in the lookbook and indexed in [gaps.md](design/gaps.md), with the
recommended fix.

## Contribution fit

**Welcome without discussion** (open the pull request directly):

- bug fixes;
- corrections to existing translations (a new language is claimed through
  the translation form first, see [CONTRIBUTING.md](../CONTRIBUTING.md));
- polish that brings the app closer to this document (a missing tooltip, a
  Title Case label, a hard-coded color that has an Adwaita name);
- tests and documentation.

**Open an issue first** (and wait for a reply) for anything that changes the
experience: a new screen, setting or workflow, a new dependency, a new network
call or service, a change to how games are launched, or anything that touches
a principle or non-goal above.

**The quality bar** for every pull request, whichever list it is on:

- 100% coverage of the code it adds;
- [`tests/regression/TESTBOOK.md`](../tests/regression/TESTBOOK.md) updated
  when user-facing behavior changes;
- every new string in every locale;
- a UI change seen running, in the devbox, not only in the test suite;
- the commit format and credit rules in [CONTRIBUTING.md](../CONTRIBUTING.md).

A change to the design system itself (a new widget pattern, a new custom
class family, a new breakpoint) updates the
[lookbook](design/LOOKBOOK.md) in the same pull request, entry and
screenshot, so it keeps describing the app as it is.
