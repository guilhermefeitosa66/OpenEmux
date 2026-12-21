# Adding a console

This is the step by step guide for adding a new console to OpenEmux. It covers both apps — the desktop one here and the Android one in `guilhermefeitosa66/openemux-android` — because every console lives in both.

It was written because every new console (Dreamcast, Arcade, 3DS, now PlayStation 2) kept rediscovering the same list from the last one. If you are about to add one, read this first and tick every box before you open the PR.

The order of steps matters. The Android app goes first because it makes the art — the game-case frame, the console icon, the controller skin — and the desktop tools import that art as-is.

## Before you touch any code

1. **Pick an ID.** Short uppercase id like `PS2` or `N3DS`. Check `core/systems.py` first so you do not pick one that is already taken.

2. **Pick a display name.** The name players see. Keep it the common one (PlayStation 2, not PS2), because search and aliases cover the short forms.

3. **Pick aliases.** Any name a folder or a file might use — `ps2`, `playstation2`, `ps two`. They live in `core/systems.py` next to the entry. Names that could mean several consoles (nintendo, sega, atari) are left out on purpose: a folder with one of those names is assigned by hand, never guessed.

4. **Pick the core.** Look at the RetroArch buildbot or the cores the desktop already downloads, and write down which libretro core runs this console. The desktop's core list lives in `core/cores.py`.

5. **Pick extensions.** Read the core's `.info` file for its supported extensions, and add them to the table in `core/systems.py`. If several consoles share an extension (`.bin`, `.iso`, `.chd`), make sure the preferred-by-extension table in `core/rom_importer.py` still picks the right console first.

6. **Decide on a BIOS.** Some consoles need a BIOS file before any game runs. Check `core/bios_catalog.py` and add the BIOS names and expected hashes if needed. If no BIOS is needed, say so explicitly so nobody wonders later.

7. **Pick rules to copy.** Look at the console most like the new one and grep for its id — every place that mentions `"PS"` or `"GC"` is a place the new console might need to be added. Examples: rewind, cheevos, screen aspect, input actions, the controller drawing on the input page.

## Step 1: Android (openemux-android), first

The Android repo makes the art, so start there on its `openemux-mobile` branch. None of these files live in this repository.

1. Add a `Console.kt` entry — the id, display name, aliases, extensions and core candidates.
2. Draw the game-case frame (`render-cartridge-frames.py` produces it).
3. Draw the console icon (`gen-console-ps2.py` is the PS2 example).
4. Add the controller skin for the input page, including colour variants if the console has them.
5. Regenerate the ready themes (`gen-ready-themes.py`) so the new console shows up everywhere.

When that PR merges, the art exists and the desktop tools can import it.

## Step 2: Desktop (this repository)

### The console table

1. Open `core/systems.py`.
2. Add one entry for the console — id, display name, aliases, extensions, runtime core candidates, icon name, thumbnail system.
3. **Place it in its maker's group at its release position, never at the end.** The list is grouped by maker — Nintendo, Sega, Sony, Arcade, NEC, SNK, Bandai, Atari, then the rest — and within a maker home consoles come in release order, then handhelds. A test (`tests/test_systems.py`) pins this order and fails if you append at the bottom. The `SYSTEMS` declaration order is what every list in the app shows: settings pages, console pickers, filters, Big Picture, the import page and the shelf for players who never rearranged it.

### BIOS

1. If the console needs a BIOS, add it to `core/bios_catalog.py` with the expected file names and hashes.
2. Otherwise write "no BIOS needed" next to the entry so it stays deliberate.

### Art

The desktop imports the Android art pixel for pixel — nothing is redrawn here.

1. Run `tools/import_cartridge_frames.py` to put the game-case frame SVG into `src/openemux/ui/assets/images/cartridges`.
2. If there is no OpenEmu icon for this console, run `tools/draw_console_icons.py` to draw one (Dreamcast, Arcade and 3DS were done this way).
3. Run `tools/export_controller_art.py` to put the controller drawing on the input page.

### Input

1. Add any console-specific input actions (L2, R2, L3, R3 for PlayStation 2, for example) to `core/input_actions.py`.
2. Add them to the input page so players can map them.

### Big Picture

1. The import page and the console rail already read `SYSTEM_IDS`, so once the table entry is in place the new console shows up in the right group with no extra work.
2. Check `ui/bigpicture/shelf.py` — players who never rearranged see the canonical maker order, and their own order is kept if they have one.

### Tests

Add tests for the new console:

1. `tests/test_systems.py` — the entry has every field the app reads, and the id is unique.
2. `tests/test_console_order.py` — no stored order means canonical maker order.
3. `tests/test_library_layout.py` — folders resolve to the right console id.
4. Any test that pins an order needs updating if the console changes the canonical list.

### Locales

Add user-facing strings to all eight locales:

`en.py`, `pt_BR.py`, `zh_CN.py`, `de.py`, `ja.py`, `fr.py`, `es.py`, `ta.py`

If you only add English, the other seven locales fall back to English — but the rule is all eight, so add them all.

### Credits

1. Add the console icon to the matching `CREDITS.md` or `ATTRIBUTION.md` under `src/openemux/ui/assets/` if the art is not OpenEmu's.
2. Everything else committed (code, docs, tests) is English per the project rule.

### Regression book

1. Add a scenario to `tests/regression/TESTBOOK.md` covering: where the console shows in settings, that the shelf keeps a custom order, and that a brand-new console lands in canonical position.

## Step 3: Around the apps

At release time (maintainer only):

1. Check the artwork mirror repo for any console art the apps fetch at run time.
2. README, manual and AppStream metadata get updated by the maintainer.

## What not to do

- Do not commit ROMs, BIOS files, box art, logos or sounds of commercial games or consoles. Cover art is fetched at run time from the sources in `docs/PRODUCT.md`; nothing of it goes in the repository.
- Do not change a player's saved shelf order. Their order wins; settings always show canonical.
- Do not append consoles at the end of `SYSTEMS`. Put them in their maker's group at their release position.

## Related

- `docs/PRODUCT.md` — what OpenEmux is and is not
- `CONTRIBUTING.md` — how a pull request should look
- `docs/design/LOOKBOOK.md` — how the interface should look
- Issue 1415 — PlayStation 2 support, and this checklist
