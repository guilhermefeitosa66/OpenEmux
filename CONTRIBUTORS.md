# Contributors

OpenEmux is shaped as much by the people who report bugs, test releases and ask
for the right feature as by the people who write the code. This file records
that — including contributions that predate the practice of crediting them.

## Maintainer

- **Guilherme Feitoza** ([@guilhermefeitosa66](https://github.com/guilhermefeitosa66)) — author and maintainer.

## Community contributions

Listed by the work each person set in motion.

### Xefir ([@Xefir](https://github.com/Xefir))

Asked for Flatpak distribution in [#67](https://github.com/guilhermefeitosa66/OpenEmux/issues/67), which
became the whole Flatpak delivery path: the `.flatpak` bundle shipped with every
release, the `make flatpak` target, and the
[openemux-flatpak](https://github.com/guilhermefeitosa66/openemux-flatpak)
repository that makes `flatpak update` work.

### mozertdev ([@mozertdev](https://github.com/mozertdev))

From the [Diolinux Plus](https://plus.diolinux.com.br/) community. Ran a
detailed hands-on test of **v1.9.2** end to end — install, import, artwork,
layout, collections, controller remapping, autofire, save states and a full
play session — and wrote it up step by step. That report produced eight issues
covering gamepad hotkeys, the master volume control, analog stick defaults,
artwork gaps, cover-rendering performance, live input remapping, a restart
action, and one-click access to Preferences.

Came back for **v1.11.2** with a second end-to-end report,
[#273](https://github.com/guilhermefeitosa66/OpenEmux/issues/273): five defects
— library loading blocking the interface, a context menu that could be left
stuck open, control remapping that mixed the old binding with the new one, the
volume slider drifting away from RetroArch, and the mouse cursor staying hidden
over the game after a screen lock — plus five feature suggestions, from save
backup and export to a visual controller map. The plan that came out of it is
[#274](https://github.com/guilhermefeitosa66/OpenEmux/issues/274). Also
contributed the game-name database in
[#188](https://github.com/guilhermefeitosa66/OpenEmux/pull/188).

After trying the in-game control bar, suggested an option to make it
semi-transparent for people who keep it on screen, which became
[#477](https://github.com/guilhermefeitosa66/OpenEmux/issues/477).

After testing input remapping again, pointed out that the bindings in game were
still a mix of OpenEmux's and RetroArch's own defaults, and suggested OpenEmux
own the whole controller configuration. That became
[#759](https://github.com/guilhermefeitosa66/OpenEmux/issues/759): every launch
now starts from RetroArch's stock input defaults with OpenEmux's bindings on
top, so nothing from a user's `retroarch.cfg` mixes in.

For the Android skin editor, asked that going back to a bundled skin never
throw a custom layout away. In
[#782](https://github.com/guilhermefeitosa66/OpenEmux/issues/782) each console
keeps the player's skins in a list of their own, so a custom skin is still
there, unchanged, after playing a while with a bundled one. Suggested
dragging the controls anywhere on the screen, as paid emulator apps do, which
became the editor's move, magnetic grid and resize in
[#784](https://github.com/guilhermefeitosa66/OpenEmux/issues/784).

Suggested remapping the desktop controls on a drawing of the console's
controller, which became
[#760](https://github.com/guilhermefeitosa66/OpenEmux/issues/760); its first
part, [#814](https://github.com/guilhermefeitosa66/OpenEmux/issues/814), brings
the Android skins' controller art to the desktop, and the second,
[#815](https://github.com/guilhermefeitosa66/OpenEmux/issues/815), draws that
controller on the input page so a click on one of its buttons remaps it.

Pointed out that the in-game bar's hide button, a down arrow, read as "more"
or "minimize" rather than "hide this bar", which gave it the Android app's eye
in [#938](https://github.com/guilhermefeitosa66/OpenEmux/issues/938).

Reported that a volume turned down during a game was back at full on the next
one, so every game started far too loud. Since
[#939](https://github.com/guilhermefeitosa66/OpenEmux/issues/939) the next game
starts at the volume the last one ended at, and never muted.

### Marc Mader ([@marcmaderhome](https://github.com/marcmaderhome))

Reported in [#179](https://github.com/guilhermefeitosa66/OpenEmux/issues/179) that no
game would launch on a fully-Flatpak setup (OpenEmux + RetroArch, Fedora
Silverblue): the OpenEmux sandbox could not see the RetroArch Flatpak's cores
directory. The report exposed a missing `--filesystem` grant in the manifest
that broke every Flatpak-on-Flatpak install, fixed in v1.10.2.

### CoverUnited (Reddit)

Reported on Reddit that a game would open inside the OpenEmux window and then
lose it mid-play, leaving RetroArch as *"a square in the center of the monitor
without any chance of moving it or anything else, but gaming still going"* —
the first user-facing sighting of a failure the project had only described
from the code side. That report became
[#267](https://github.com/guilhermefeitosa66/OpenEmux/issues/267): the game
window now says what it is doing while it waits, gives up in seconds instead
of twenty, and hands the game back a normal decorated window instead of
stranding it.

### felipeonline (Reddit)

Reported on Reddit, in the feedback thread for OpenEmux 1.16.0, that upgrading the Windows zip by
copying the new release over the old folder kept the settings but left RetroArch with no cores,
and that the only way out was deleting `~/.openemux` and every setting with it. That report became
[#512](https://github.com/guilhermefeitosa66/OpenEmux/issues/512): OpenEmux now notices missing
cores at start-up and brings them back on its own, and Preferences gained a "Verify cores" row.

### Sheik Adhnan ([@Adhnan23](https://github.com/Adhnan23))

Reported in [#394](https://github.com/guilhermefeitosa66/OpenEmux/issues/394) that the AppImage
could not start on Arch at all, and that on every distribution that is not Debian-derived not one
HTTPS request succeeded — so first-time setup stopped before it could download a single core. Then
chased it down and sent the fix,
[#395](https://github.com/guilhermefeitosa66/OpenEmux/pull/395): four instances of the same shape,
the bundle handing its own Ubuntu environment to a process that is not part of it, each measured
against the released 1.13.0 AppImage rather than reasoned about. The structural test that came with
it — every `subprocess` call in the app must pass an explicit environment — is what stops it
happening a fifth time.

The same work brought the native **Arch Linux package**, the packaged icons finally being the size
the folder they sit in claims, and **தமிழ் (Tamil)**, the project's first locale contributed by
someone other than the maintainer.

### felipeonline (Reddit)

Asked, in the Reddit feedback thread on **v1.16.0** while playing on the
Windows build, for a way to start games in fullscreen instead of toggling it on
every launch. That request became
[#505](https://github.com/guilhermefeitosa66/OpenEmux/issues/505): a "Start
games in fullscreen" switch in Settings → Video that every launch now follows.

In the same thread, also reported that cartridge labels never synced for Game
Boy and Game Boy Color even with a ScreenScraper account set. That report became
[#506](https://github.com/guilhermefeitosa66/OpenEmux/issues/506): a zipped ROM
is now looked up by the game inside the archive rather than by the archive
itself, a Game Boy game filed under Game Boy Color is found on one more try, and
a sync that ScreenScraper refused or never answered says so instead of counting
every game as a plain miss.

In the same thread, also reported that some covers showed up cropped at the
top or the bottom of the library grid. That report became
[#508](https://github.com/guilhermefeitosa66/OpenEmux/issues/508): a card has
its console's typical box shape, and a cover of another shape (a portrait
Japanese box on a landscape Super Nintendo card) was filled into it and lost up
to 60% of its art. Now only a cover close to the card's shape fills it, and any
other is shown whole on the card's backdrop.

In the same thread, also suggested decorative borders for 4:3 games, so the
black bars beside them on a wide screen are not just black. That became
[#507](https://github.com/guilhermefeitosa66/OpenEmux/issues/507): a bezel per
console, built in or picked from an image, drawn by RetroArch under the
in-game bar.

Running the Windows zip build, also reported there that the app's taskbar icon
did not match the one on `OpenEmux.exe`. That report became
[#509](https://github.com/guilhermefeitosa66/OpenEmux/issues/509): the app's
windows belonged to `pythonw.exe`, so Windows showed Python's icon, grouped
OpenEmux with any other Python program and pinned a bare interpreter that could
not start the app. The process now tells the shell it is OpenEmux, takes its
icon from the launcher, and a pinned button starts the app through
`OpenEmux.exe`.

In the same thread, also asked for the cover manager to open on the cover the
game already has, with ways to adjust it from there. That became
[#510](https://github.com/guilhermefeitosa66/OpenEmux/issues/510): the artwork
manager now opens on a "Current" tab that shows the cover and label as they
are, says whether the sync wrote them, you chose them or they were simply found
in the folder, and offers picking another match, replacing, adjusting and
resetting to the synced art right there.

In the same thread, reported that games vanished from the "All" view on a big
library, little by little as it was scrolled and resized. That report became
[#511](https://github.com/guilhermefeitosa66/OpenEmux/issues/511): the grouped
pages ("All", "Favorites", the collections) now keep every game on screen
however long a console's group is.

### McPoon (Reddit)

Asked *"Any retroachievements?"* on Reddit, in the thread presenting the Android app. That
question became [#515](https://github.com/guilhermefeitosa66/OpenEmux/issues/515): the Android app
signs in to RetroAchievements once in Settings, hands the account to every game it launches, and
keeps hardcore mode off until the player asks for it.

### maxpelle72 ([@maxpelle72](https://github.com/maxpelle72))

Asked for the user data to live in the executable's folder in
[#757](https://github.com/guilhermefeitosa66/OpenEmux/issues/757). That request became the Windows
portable mode: the `.zip` now keeps settings, library, saves, covers and caches in its own `data\`
folder and writes nothing to the user profile, so it really does run from a USB stick
([#766](https://github.com/guilhermefeitosa66/OpenEmux/issues/766)), and stores the paths inside
that folder relative to it, so the stick can come back on another drive letter with everything in
place ([#767](https://github.com/guilhermefeitosa66/OpenEmux/issues/767)). Someone moving from the
installer can bring everything along too: the portable copy offers to copy the profile's settings,
library and saves into its folder, without touching the original
([#768](https://github.com/guilhermefeitosa66/OpenEmux/issues/768)).

### JuamPiX84 (Reddit)

Asked on Reddit for a way to rename a game inside the Android app. That request became
[#790](https://github.com/guilhermefeitosa66/OpenEmux/issues/790): "Rename…" on a game's detail
screen renames its file and carries its save states, battery saves, playtime, artwork and per-game
settings along, so the game resumes where it was under its new name.

### mtesseracttech ([@mtesseracttech](https://github.com/mtesseracttech))

Asked for an `openemux-git` package on the AUR, so Arch users can install and update OpenEmux with
one command instead of downloading each release. That request became
[#986](https://github.com/guilhermefeitosa66/OpenEmux/issues/986): the `openemux-git` recipe in
`packaging/aur/`, built from the repository with the distribution's RetroArch, and `make aur-git`
to build, test and prepare it for the AUR. Then suggested the release-based packages most apps
offer, bumped on every release:
[#991](https://github.com/guilhermefeitosa66/OpenEmux/issues/991) added `openemux`, `openemux-bin`
and `openemux-appimage`, with a workflow that updates them for each release.
Then asked for RetroAchievements in the library itself, the way Steam shows achievements:
[#1026](https://github.com/guilhermefeitosa66/OpenEmux/issues/1026) puts a trophy with the
unlocked count and a progress bar on every game that has achievements, lists them in the game's
details, and adds a filter, a sort and a Table column for them. The Android app followed:
[#1041](https://github.com/guilhermefeitosa66/OpenEmux/issues/1041) brings the same progress to
its library tiles, the game page and the Table view, read with the user's Web API key. Then
proposed telling the user why a game has no achievements, and how long it takes to beat
([#1172](https://github.com/guilhermefeitosa66/OpenEmux/issues/1172)); on Android
([#1178](https://github.com/guilhermefeitosa66/OpenEmux/issues/1178)) the game page now says when a
dump is not a version RetroAchievements supports, lists the supported ones with their patch links,
and shows RetroAchievements' median time to beat, complete and master.
Then proposed a play status per game (Playing, Beaten, Completed, Dropped...)
([#1171](https://github.com/guilhermefeitosa66/OpenEmux/issues/1171)); the Android app has it too
([#1177](https://github.com/guilhermefeitosa66/OpenEmux/issues/1177)): set from the game's Personal
tab or the library, shown on the tiles, sorted and filtered by, and filled in by RetroAchievements
awards without ever replacing the player's own choice.
Then proposed playing ROM hacks and translations straight from their patch files
([#1168](https://github.com/guilhermefeitosa66/OpenEmux/issues/1168)) and a history of each game's
save ([#1169](https://github.com/guilhermefeitosa66/OpenEmux/issues/1169)); on Android
([#1175](https://github.com/guilhermefeitosa66/OpenEmux/issues/1175)) a `.ips`, `.bps`, `.ups` or
`.xdelta` file is a game of its own, paired with its base ROM and played with saves of its own, and
the last ten versions of every battery save are kept and can be restored from the game's page.
Then proposed bringing over play time, favorites and ratings from RetroArch and ES-DE
([#1173](https://github.com/guilhermefeitosa66/OpenEmux/issues/1173)); on Android
([#1179](https://github.com/guilhermefeitosa66/OpenEmux/issues/1179)) Settings → "Bring over what you
had" reads a RetroArch or ES-DE folder, previews what it would fill for the games already in the
library, fills only what is empty, and can be undone.

Reported, with a screen recording, that the submenus of a game's right-click menu ("Load state",
"Core") flickered open and closed on a KDE Plasma Wayland session
([#985](https://github.com/guilhermefeitosa66/OpenEmux/issues/985)). The menu gave the focus back to
its focused row each time a submenu appeared, which closed the submenu; that refocus is now ignored.

Asked for what OpenEmu does in Finder: double-click a ROM in the file manager and OpenEmux opens it
([#1131](https://github.com/guilhermefeitosa66/OpenEmux/issues/1131)). The ROM is added to the
library with the user's import mode and the game is shown with a "Play" button; OpenEmux is
offered in "Open With" for the extensions that belong to one console, in every Linux package.

Then proposed one place for everything about a game: [#1082](https://github.com/guilhermefeitosa66/OpenEmux/issues/1082) turned the separate Metadata,
label and cartridge color entries into a tabbed "Game details" window (Summary, Game Info, ROM
Hack, Artwork, File, Notes), with a display title kept apart from the file name, a rating per game
(also a Table column), the game's box drawn in 3D in the Summary, a live cartridge preview, and
syncs that ask before they replace what the user chose. Then a detailed follow-up,
[#1086](https://github.com/guilhermefeitosa66/OpenEmux/issues/1086): Game Info sorted into Title,
Game, Release and a ROM hack row with a switch (a hack's version kept apart from the original
game's), a Personal tab for the rating and the notes, clickable stars in the Summary, "Rename from
Metadata" with a setting that keeps the file name in step with the metadata, and tabs that move to
the bottom bar before they are cut off.
And another, [#1097](https://github.com/guilhermefeitosa66/OpenEmux/issues/1097): the Artwork tab
gives the cover and the cartridge one layout (a large preview with a drop shadow, then its rows),
takes an image dropped on either preview, and absorbs the separate artwork manager window: its
search became "Pick another match…" and its editor "Adjust…", both started from the slot, with
less repeated text on the rows.

Also reported, with start-up logs and a screen recording, that on KDE Wayland the window stopped
taking clicks after a few minutes of use
([#984](https://github.com/guilhermefeitosa66/OpenEmux/issues/984)), most often after the
right-click menu's submenus had flickered. The logs narrowed it down to the nested submenus and the
order their popups came down in: a menu now always closes its submenus innermost first.

Suggested PokeDaisy's libretro cores, with its live Pokémon companion, as alternative cores for
Game Boy, Game Boy Color, Game Boy Advance and Nintendo DS
([#1025](https://github.com/guilhermefeitosa66/OpenEmux/issues/1025)). OpenEmux now builds them
from source in `openemux-cores` and downloads one, verified, when it is chosen. The Android app
offers them too (issue 1030), built for its ABIs by the same repository.

Asked in issue 983 for a way to pick any cartridge color, because none of the named shells
matched some of their Pokémon carts. That became the "Pick a Color…" entry and the Custom Color
dialog: a saturation and brightness plane, a hue slider and a hex field with a live preview of
the game's own cartridge, on every cartridge console.

Asked in issue 1023 for metadata of their own on each game (version, region, developer, the ROM
hack a file is and which version of it) instead of cramming it into the title, and in issue 1024
for filling it from the game databases by checksum. Together they became the Metadata dialog, the
library's Table view with columns to pick and sort by, search over that metadata, and the
ScreenScraper lookup that fills the empty fields, kept in a plain file the user owns
(`docs/game-metadata.md`).

Reported, with the diagnosis and a check on macOS, that WebP covers showed as an empty thumbnail
in Game details' Artwork tab on GTK 4.24 (issue 1098): GTK's own file loader handed every format
it does not read itself to its SVG loader. The app now decodes each image file it shows, so WebP,
GIF and extensionless files render everywhere, and saving in the artwork manager updates an open
Game details.

Proposed moving the keyboard's default restart key from `R` to `F10` (issue 1106): `R` sits among
the shoulder keys, and RetroArch restarts the game the moment it is pressed. New profiles start on
`F10`, and existing ones move from `R` to `F10` unless the user had picked another key.

Proposed OpenEmu's "Save States" and "Screenshots" pages (issue 1133): every save state and every
screenshot in one place, grouped by game, with "Play from here", "Show in file manager" and a
delete that goes to the trash. Screenshots taken in game now land in OpenEmux's own folder, next to
the save states, and Game details shows a game's screenshots and can delete or reveal its states.

Ported OpenEmux to macOS in PR 1101: the app runs from source on a Mac with Homebrew's GTK stack
(`.dylib` cores from the buildbot's `apple/osx` tree, RetroArch as an app bundle, gamepads through
SDL2, Finder for "Show in Files"), the menu shortcuts use Command, games run on `glcore` because
Metal freezes in fullscreen, and PyInstaller builds an `OpenEmux.app` in a `.dmg`. That became
the macOS beta (issue 1110): Apple Silicon and Intel disk images with RetroArch inside, built by
hand at release time.

Asked for "System" to follow the desktop with themes of their choosing rather than plain Light
and Dark ([#1117](https://github.com/guilhermefeitosa66/OpenEmux/issues/1117)): under "System",
a "Light theme" and a "Dark theme" pick which theme the desktop's light and dark styles show, and
the app switches between them live.

Found that an imported GameCube `IPL.bin` never reached Dolphin, which looks for it in a folder
per region, and traced where with strace (issue 1163). The Android app had the same gap (issue
1174): it now copies the dump into the folder of its own region, told from its checksum, and turns
off Dolphin's "Skip GameCube BIOS", so a game of that region plays the GameCube boot animation.

Researched and proposed arcade games with FinalBurn Neo
([#1142](https://github.com/guilhermefeitosa66/OpenEmux/issues/1142)): an "Arcade" system whose ROM
sets are imported whole and keep their names, BIOS sets recognized, set titles from
libretro-database, and FinalBurn Neo offered for download in "Cores" with its non-commercial
license said, never fetched by itself.

Proposed smart playlists ([#1170](https://github.com/guilhermefeitosa66/OpenEmux/issues/1170)):
a playlist defined by rules (console, genre, players, rating, play count, last played, date
added, achievements...) that keeps itself up to date, edited in a rule editor with match all or
any and a limit, started from ready-made ones such as "Never played" or a genre, shown in Big
Picture and reachable by AI agents over MCP.
Then proposed and designed playing together over the internet through libretro's relay
([#1210](https://github.com/guilhermefeitosa66/OpenEmux/issues/1210)), and wrote its first part,
the relay transport and the invite format; the host dialog's "Over the internet" and the invite a
joiner pastes followed ([#1283](https://github.com/guilhermefeitosa66/OpenEmux/issues/1283)).
Then proposed and designed merging a game's play time when it travels over Share Nearby
([#1336](https://github.com/guilhermefeitosa66/OpenEmux/issues/1336)): each computer remembers the
play time it last agreed on with the other, so the time played on both since is added once and
never twice, and both end up with the same total.
Then proposed and designed marking the rare achievements in the achievements list
([#1480](https://github.com/guilhermefeitosa66/OpenEmux/issues/1480)): under 10% of players the
line says "Rare", and a badge the user unlocked gets a ring in the accent color, in the list and in
the badge strip of Game details.
Then proposed and designed merging a library backup into the library already there
([#1479](https://github.com/guilhermefeitosa66/OpenEmux/issues/1479)): Merge beside Replace, the
rules that keep everything here and add the backup's without counting play time twice, and the
preview that lists every game of the backup before anything is written.
Then proposed a Trophy Case ([#1476](https://github.com/guilhermefeitosa66/OpenEmux/issues/1476)):
one page with every game mastered and, below, every game completed, newest first with the date,
from the play status or the RetroAchievements award, marked when RetroAchievements gave it.

### laurorual ([@laurorual](https://github.com/laurorual))

Moved a muOS library from an R36S handheld into OpenEmux and reported what got in the way
(issue 1147): folders named the way other frontends name them (`SNES`) were ignored, and the app
filled the ROMs folder with empty folders for every console. Console folders are now recognised
by their common names or by the files inside, created only when something goes in them, and can
be renamed, merged and cleaned up from Settings. On Android the library no longer fills a fresh
install with empty folders for all 33 consoles (issue 1152).

Asked in the same issue whether OpenEmux could play RetroArch netplay online, which led to
the work on playing together over the internet through a relay
([#1210](https://github.com/guilhermefeitosa66/OpenEmux/issues/1210),
[#1283](https://github.com/guilhermefeitosa66/OpenEmux/issues/1283)).

### Aashman16wi — [@Aashman16wi](https://github.com/Aashman16wi)

Asked for the Nintendo 3DS with the Azahar core, on the desktop and on Android
([#1392](https://github.com/guilhermefeitosa66/OpenEmux/issues/1392)).

Then found that a second controller was never announced, and fixed it, and wrote the first version
of the checklist for adding a console, [`docs/ADDING_A_CONSOLE.md`](docs/ADDING_A_CONSOLE.md)
([#1433](https://github.com/guilhermefeitosa66/OpenEmux/pull/1433)).

### Rafael Cerrejon ([@rcerrejon](https://github.com/rcerrejon))

Reported in issue 1567 that settings saved inside RetroArch (core options, rewind, other
preferences) were lost the next time a game started. That became the per-game layer of changes
made in RetroArch, kept and applied last on every launch, with the "Changed in RetroArch" badge
and "Discard changes" in game details, on the desktop and on Android.

## How contributions are credited

- **Reporting an issue counts.** If your report or suggestion leads to a change,
  the commit that implements it carries you as `Co-authored-by:`, and the issue
  is referenced in the commit message.
- **Feedback from outside GitHub counts too** — Reddit, Diolinux Plus, or
  anywhere else. Tell us the name or handle you would like to be credited under.
- If you would rather **not** be listed here, or want your entry changed, open an
  issue and it will be removed or edited.
