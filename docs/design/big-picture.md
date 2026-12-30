# Big Picture

Big Picture is the couch layout of the desktop app: one page at a time, read from three metres away, driven with a pad.
It lives in `src/openemux/ui/bigpicture/` and is a separate widget tree the window swaps in for its desktop layout.
Every size and color comes from one generated stylesheet, `src/openemux/ui/bigpicture/theme.py` (`stylesheet()`).
The rationale, the history and the maintainer's decisions are in [docs/BIG_PICTURE.md](../BIG_PICTURE.md); this page documents the components, their states and their values.
Gap IDs on this page use the prefix `BP-`.

## Contents

- [Entering and leaving](#entering-and-leaving)
- [Navigation model](#navigation-model)
- [Sizes at TV distance](#sizes-at-tv-distance)
- [Palette and theme integration](#palette-and-theme-integration)
- [Focus visuals](#focus-visuals)
- [Components](#components)
  - [Shell](#shell) · [Tab bar](#tab-bar) · [Page frame and breadcrumb](#page-frame-and-breadcrumb) · [Hint bar](#hint-bar)
  - [Row](#row) · [Tile](#tile) · [Chip](#chip) · [Segments (view switch)](#segments-view-switch) · [Buttons](#buttons) · [Task banner](#task-banner) · [Empty state](#empty-state)
  - [Home](#home) · [Collections](#collections) · [Scope card](#scope-card) · [Games page](#games-page) · [Game details](#game-details) · [Recent](#recent) · [Statistics](#statistics)
  - [Chooser](#chooser) · [Play together pages](#play-together-pages) · [Text entry](#text-entry) · [On-screen keyboard](#on-screen-keyboard) · [File browser](#file-browser) · [Import page](#import-page)
  - [Settings](#settings) · [Input settings](#input-settings) · [Cover sync page (tasks)](#cover-sync-page-tasks) · [Confirmation dialog](#confirmation-dialog) · [Toast](#toast)
  - [Launch splash](#launch-splash) · [Pause menu](#pause-menu)
- [Relation to the Android gamepad layout](#relation-to-the-android-gamepad-layout)
- [Gaps](#gaps)

## Entering and leaving

| Way in | Way out |
|---|---|
| F11 (capture-phase key handler, `window.py` `_on_big_picture_key`) | F11 |
| Guide / Home / PS on the pad (action `big_picture`, `navigation.py` `_resolve_big_picture`) | The same button (outside a game) |
| Header-bar button, icon `video-display-symbolic`, action `win.big-picture` (`window.py`, `big_picture_btn`) | "Back to desktop", the round button at the tab bar's right end (`tab_bar.py`, `DESKTOP`) |
| Main menu, `openemux --big-picture`, Settings › System › "Start in Big Picture" (config `ui.big_picture.start`) | |

`OpenEmuxWindow.toggle_big_picture()` (`window.py`) adds the `big-picture` CSS class to the window, shows the `big-picture` child of `mode_stack`, goes fullscreen and calls `BigPictureShell.enter()`, which forces the color scheme, generates the stylesheet, borrows the desktop page stack and lands on Home. Leaving reverses each step. A toast confirms both ways (`big_picture.toast.on`: "Big Picture on. Guide, F11 or “Back to desktop” leaves it.", `big_picture.toast.off`: "Back to the desktop"). Escape and B never leave the mode (`window.py` `_on_window_escape`).

While the mode is on, the game grid zoom is forced to `BIG_PICTURE_ZOOM` = the last of `ZOOM_LEVELS` (`core/library_view.py`: 2.0) and the view mode is Big Picture's own (`ui.big_picture.view_mode`, cartridges by default), without touching the desktop's saved values (`window.py` `display_settings_for`).

## Navigation model

The pad's meaning is resolved per context in `src/openemux/ui/navigation.py` (`_resolve_big_picture`). The contexts are `bp-home`, `bp-games`, `bp-pane`, `bp-tabs` (the tab bar), `bp-page`, `bp-osk`, `bp-grid`, `bp-browser`, `bp-pause`, `bp-selection`, `bp-text` (`navigation.py` lines 40 to 56), plus the desktop's dialog and popover contexts.

| Pad (Xbox face) | Keyboard (`BP_KEYBOARD_GLYPHS`) | Everywhere | On the grid (`bp-grid`) |
|---|---|---|---|
| D-pad / left stick | Arrows | Move the focus | Move between cards |
| A (south) | Enter | Activate | Open the game's details page |
| B (east) | Esc | Back one level (`shell.handle_back`): splash, keyboard, the page's own back, pop, then Home | Back to Home (to Collections from a collection's games) |
| X (west) | Ctrl+D | The page's secondary action | Favorite |
| Y (north) | Alt+Enter | The page's other action (Order on a Home console card, Details on a Home game, Options on details) | Options |
| LB / RB | Tab / Shift+Tab | The tabs, from any page; a page with sections of its own (game details, Settings, Statistics) walks those (`shell.step_console`) | The tabs |
| LT / RT, pressed | Page Up / Page Down | The Library's console strip (`prev_section` / `next_section`, `shell.step_strip`), the focus kept where it is; Shift on the text keyboard | The console before or after |
| LT / RT, held | Shift+arrows | | Range selection in multi-select |
| View | Ctrl+F | Search (opens the on-screen keyboard) | |
| Menu (Start) | Menu key | Search's Done on the keyboard | The Sort chip, Filter beside it (pad); multi-select (keyboard) |
| A held | (Enter⏳) | | Multi-select |
| Guide | F11 | Leave Big Picture; during a game, the pause menu | |

Rules the code keeps:

- Every focusable piece is a real `Gtk.Button` (or a box of them), so GTK's focus chain and `activate` work without special cases (`widgets.py` module docstring).
- The arrows on the grid and on the keyboard go through the pad's table, so the keyboard and the pad cannot drift apart (`navigation.py` around line 530).
- A choice is never a popover: it is a full page ([Chooser](#chooser)).
- Up from a page's top row reaches the tab on screen in the [Tab bar](#tab-bar), never another tab GTK's geometry finds above (`navigation.py` `_reach_tab_bar_if_stuck`); Down from the bar goes to the page's `focus_default` (`TabBar.pad_move`). On the games page the header, the strip and the grid take Up and Down in that order (`GamesPage._header_move`, `_strip_move`).
- The pad's triggers report a press as well as their hold (`core/ui_gamepad.py` `TRIGGER_PRESS_ACTIONS`): the press walks the strip, the hold still ranges in multi-select. The hint bar names them `LT/RT` (`L2/R2`, `ZL/ZR`; `controller_glyphs.glyphs()["triggers"]`).
- Pushing a page lands focus with `page.focus_default()`; the page's `on_shown()` has the last word once the slide ends (`shell.py` `_watch_page`, `_on_page_shown`).
- The slide between pages follows `gtk-enable-animations` (`shell.py` `_sync_animations`).

## Sizes at TV distance

One number drives every size: `scale = (window height / 1080) × (Text size / 100)`, clamped to 0.6 to 2.2 and rounded to three decimals (`theme.py` `scale_for`, `MIN_SCALE`, `MAX_SCALE`). "Text size" is 80 to 150 %, step 10, default 100 (`core/config.py`, `MIN/MAX/DEFAULT_BIG_PICTURE_TEXT_SIZE`, `BIG_PICTURE_TEXT_SIZE_STEP`). A custom theme's font scale can only raise it, up to ×1.5 (`theme.py` `font_scale_factor`, `MAX_FONT_SCALE_FACTOR`). GTK CSS cannot multiply, so `shell.apply_scale()` regenerates the whole sheet and installs it at `STYLE_PROVIDER_PRIORITY_APPLICATION + 1` when the height, the setting or the theme changes. Every value is `px(name, scale) = max(1, round(SIZES[name] × scale))`.

Values at scale 1.0 (1080p), from `theme.py` `SIZES`. At 720p everything is ×0.667, at 2160p ×2.0.

| Role | Key | px | Used by |
|---|---|---|---|
| Safe inset | `safe_x` / `safe_y` | 96 / 54 | `.bp-safe` pads `54 48 0 48` (half of `safe_x` on the sides, no bottom) |
| Page title | `page_title` | 58, weight 700 | `.bp-page-title` ("Collections", "Settings") |
| Title | `title` | 40, weight 700 | `.bp-title`, dialog `title-1` |
| Breadcrumb | `crumb` | 32, weight 700 (dim parts 500) | `.bp-crumb`, `.bp-crumb-dim` |
| Pane title | `pane_title` | 38, weight 700 | `.bp-pane-title` (game title, pause sheet) |
| Dialog heading | `dialog_heading` | 36, weight 700 | `.bp-dialog-heading`, alert titles |
| Card name | `shelf_name` | 28, weight 700 | `.bp-shelf-name` |
| Home section title | `home_title` | 30, weight 700 | `.bp-section-title` on Home ("Jump back in", "Consoles") |
| Tab label | `tab_label` | 24, weight 500 (700 current) | `.bp-tab-label` |
| Resume tile title / caption | `resume_title` / `resume_caption` | 24 weight 700 / 18 | `.bp-resume-title`, `.bp-resume-caption` |
| Strip label | `strip_label` | 16, weight 700 | `.bp-strip-label` |
| Glyph cap | `glyph_font` | 18, weight 700 | `.bp-glyph` (LB, RB, LT, RT beside the tabs and the strip) |
| Section title | `section_title` | 26, weight 600 | `.bp-section-title`, `.bp-group-header` |
| OSK key label | `osk_font` | 26, weight 600 | `.bp-osk-key` |
| Row title | `row_title` | 24, weight 500 | `.bp-row-title` |
| Button label | `button` | 24, weight 600 | `.bp-button`, `.bp-accent-button`, `.bp-plain-button` |
| Body / hint | `body` / `hint` | 22 | `.bp-body`, `.bp-hint`, toasts |
| Chip label | `chip` | 22, weight 500 | `.bp-chip` |
| Page subtitle | `page_subtitle` | 22 | `.bp-page-subtitle`, search field |
| Eyebrow / caps | `eyebrow` | 20, weight 600, letter-spacing 1px | `.bp-eyebrow` (accent text), `.bp-caps` (muted) |
| Row subtitle | `row_subtitle` | 18 | `.bp-row-subtitle`, `.bp-back-link`, `.bp-note` |
| Hint key | `hint_key` | 18, weight 700 | `.bp-key` |
| Row height / padding | `row_height` / `row_padding` | 72 / 24 | `.bp-row` |
| List row | `list_row` | 92 | `.bp-list-row` (Recent, Import formats) |
| Button height | `button_height` | 68 | `.bp-button` |
| Accent button height | `search_h` | 70 | `.bp-accent-button`, `.bp-plain-button` |
| Chip height | `chip_h` | 56 | `.bp-chip`, `.bp-pill-button` |
| Play button | `play_h` | 78 | `.bp-play` |
| Icon button | `icon_button` | 66, round | `.bp-icon-button` |
| Segment | `segment` | 66 wide, 58 tall | `.bp-segment` |
| OSK key | `osk_key` | 60 square | `.bp-osk-key` |
| Hint bar | `hint_bar` | 64 | `.bp-hints` |
| Hint key cap | `key_height` | 36 | `.bp-key`, switch, stepper |
| Tab bar | `topbar_h` / `topbar_gap` / `tab_h` / `tab_pad` / `glyph_h` / `topbar_button` / `logo` | 64 / 14 / 52 / 26 / 36 / 60 / 48 | `.bp-topbar`, `.bp-tab`, `.bp-glyph`, the round buttons |
| Card (Collections) | `shelf_card_h` / `shelf_art` / `shelf_pad_x` / `shelf_gap` | 150 / 76 / 24 / 20 | `.bp-shelf-card` |
| Console card (Home) | `console_card_w` × `console_card_h` / `console_art` | 250 × 300 / 120 | `.bp-shelf-card.bp-vertical` |
| Resume tile | `resume_w` × `resume_h` / `resume_badge` | 400 × 250 / 56 | `.bp-resume-tile`, `.bp-resume-badge` |
| Strip tile | `strip_tile_w` × `strip_tile_h` | 96 × 84 | `.bp-strip-tile` |
| Tile | `tile_width` × `tile_height` | 240 × 160 (wide tile 200 × 96) | `.bp-tile`, `.bp-tile.bp-wide` |
| Pause sheet | `pause_sheet_w`, `pause_thumb`, `pause_title` | 600 wide, thumbnail 96, title 30 | `.bp-pause-sheet`, `.bp-pause-thumb`, `.bp-pause-title` |
| Details | `details_side` / `cover_w` × `cover_h` | 520 / 480 × 600 | `.bp-details-side`, `.bp-details-cover` |
| Details card | `details_card_pad` / `details_stripe` / `details_console_icon`; 75% × 88% of the page (`CARD_WIDTH`, `CARD_HEIGHT`) | 48 / 6 / 32 | `.bp-details-card`, `.bp-details-stripe`, `.bp-details-console` |
| Save state | `state_thumb` | 160 wide, picture 120 tall | `.bp-state` |
| Banner | `banner_h` | 66 | `.bp-banner` |
| Splash art | `splash_art_h` | 400 min height | `.bp-splash-art` |
| Side panel | `side` | 560 | `.bp-side` |
| Radius | `radius` / `radius_small` | 18 / 12 | cards, rows; scope cards and Play use `radius + 6` = 24 |
| Gap | `gap` | 16 | paddings derived from it (`gap // 2`, `gap // 3`...) |
| Button icon / gap | `button_icon` / `button_gap` (`play_icon`, `pill_icon` and their gaps) | 27 / 12 (Play 29 / 13, pill 22 / 10) | `.bp-button-content` inside `.bp-accent-button`, `.bp-plain-button`, `.bp-button`, `.bp-play`, `.bp-pill-button` |
| Row icon / gap | `row_icon` / `row_gap`, `row_trailing_icon` | 32 / 16, trailing 29 | `.bp-row-content > image`, `image.bp-row-trailing` (rows, file browser, Import formats) |
| Banner icon / gap | `banner_icon` / `banner_gap` | 27 / 13 | `.bp-banner-content` |
| Round icon | `round_icon`, `segment_icon` | 28 | `.bp-icon-button > image`, `.bp-segment > image` |
| Badge icon | `badge // 2`, `wide_badge - 4` | 36 | `image.bp-badge` |
| Cover placeholder | `cover_placeholder` | 96 | `.bp-cover-placeholder` |
| Focus room | `focus_room` | 32 | room for a lifted picture and its shadow: the scroller gutter, the games grid's padding |
| Lift shadow | `lift_y` / `lift_blur` | 8 / 20 | a focused picture's drop shadow (`LIFT_SHADOW`) |

**Icon sizes are derived, never typed (issue 1259).** Every icon beside a label (or alone in a round button) is its label's size, or its button's, times Android's proportion from `Components.kt`, so it grows with the window and with "Text size" exactly as its text does. The ratios are constants in `theme.py`, and `icon_for(base, ratio)` turns them into tokens that `px()` rounds once at the scale in use:

| Role | Android | Ratio (`theme.py`) | Applied to |
|---|---|---|---|
| Icon beside a button label | `PrimaryButton` / `SecondaryButton`: 18 dp icon, 16 sp label, 8 dp gap | `ICON_RATIO_BUTTON` 18/16, `ICON_GAP_RATIO` 8/16 | `button` 24, Play `button + 2`, pill `row_subtitle + 2`, search `page_subtitle` |
| Leading icon of a row | `ListRow`: 20 dp icon beside the 15 sp body, 10 dp apart | `ICON_RATIO_ROW` 20/15, `ROW_GAP_RATIO` 10/15 | `row_title` 24; banners `row_subtitle + 2` |
| Trailing icon of a row | the details' pencil: 18 dp on 15 sp | `ICON_RATIO_TRAILING` 18/15 | `row_title` |
| Icon alone in a round button | `RoundIconButton`: 20 dp in a 48 dp circle | `ICON_RATIO_ROUND` 20/48 | `icon_button` 66, `segment` 66 |

A new icon+label button builds its content with `button_content(icon_name, label)` (`widgets.py`), never a `Gtk.Box` with a `spacing` and never `set_pixel_size()`: the class carries the size and the gap.

Not every size follows the scale: see [Gap BP-02](#gaps).

## Palette and theme integration

Default palette (`theme.py` `PALETTE`, `DEFAULT_PALETTE`), copied from the Android app's `Theme.kt`:

| Token | Value | Token | Value |
|---|---|---|---|
| `bg` | `#121216` | `accent` | `#7C3AED` |
| `surface` | `#1C1C23` | `accent_bright` | `#8B5CF6` |
| `surface2` | `#24242C` | `accent_text` | `#B79CFF` |
| `sheet` | `#1A1A20` | `accent_soft` | `#3B2A6B` |
| `raised` | `#2A2A33` | `accent_on_soft` | `#D4C4FF` |
| `border`, `divider` | `#2B2B35`, `#2A2A33` | `danger` / `warning` | `#FF8A80` / `#F6D32D` |
| `text` | `#F3F3F6` | `star` | `#F5C543` |
| `muted` / `faint` / `chevron` | `#A3A3B2` / `#8C8C9A` / `#6E6E7C` | `focus_fill` | `#3B2A6B` |
| `scrim` | `rgba(11, 11, 14, 0.72)` | `focus_accent` | `#5B21B6` |
| `game_bg` | `#0B0B0E` | `focus_selected` | `#4E3A8C` |

Shelf card colors per console are `core/big_picture_shelf.py` `SHELF_COLORS` (copied from Android's `Console.kt`), "All games" is `#1F3A5A`.

Theme integration (`shell.py` `_force_dark`, `theme_args`; `theme.py` `palette_for`):

- **System, Light, Dark:** Big Picture forces `Adw.ColorScheme.FORCE_DARK` and uses the default palette. A built-in theme with a wallpaper only passes the picture (`background_rules`, behind `.bp-content`).
- **Custom theme:** the desktop's custom stylesheet is suspended (`theming.set_suspended(True)`) and the theme's colors map onto Big Picture roles: `library_bg` → `bg`, `card_bg` → `surface`, `popover_bg` → `surface2`, `sidebar_bg` → `sheet`, `accent_button_bg` → `accent`, `border_color` → `border`. Floors are applied: text at WCAG AA on bg and surface, focus tones at least 1.6:1 from bg and surface, the star at 3:1 (`FOCUS_MIN_CONTRAST`, `TEXT_MIN_CONTRAST`, `ICON_MIN_CONTRAST`). A light custom theme forces `FORCE_LIGHT`. The theme may also bring its font (`font_rule`), its library image and a single color for every console card (`console_list_rules`).
- A theme change while the mode is on repaints at once (`theming.add_listener(self._on_theme_painted)`).

## Focus visuals

Issue 951's controller focus, last in the sheet so it wins at equal specificity (`theme.py`, the block after `/* Focus (issue 951) */`):

- **Plain item** (row, tile, tab pill, chip, segment, OSK key, step, section, search, plain/pill/icon button, banner, state, back link): background and border become `focus_fill` (`#3B2A6B`), text `on_focus` (`#ffffff`), `outline: none; box-shadow: none`. Nothing is drawn around it.
- **Item already selected** (current chip, `bp-on` chip, current segment, current row, current tab pill, `bp-on` pause row): `focus_selected` (`#4E3A8C`).
- **Accent item** (`.bp-accent-button`, `.bp-play`, `.bp-row.bp-primary`, `suggested-action` buttons and OSK keys, the pause menu's Continue): `focus_accent` (`#5B21B6`).
- **Tab:** the button stays transparent, only its pill takes `focus_fill`.
- **Console and collection cards** (`.bp-shelf-card`: Home's consoles, Collections): the background becomes `accent`, text `on_accent`, at the card's own size; no ring, no plate, no scale (issue 1534). `focus_fill` is too close to the consoles' own colors (the GBC's purple) to read from the couch.
- **Pictures** (the "Jump back in" tile `.bp-resume-tile`, the games grid's covers and cartridges `.rom-card`): they lift toward the viewer (issue 1534). A drop shadow (`LIFT_SHADOW`, `0 8px 20px` black 60 % at 1080p; on a cartridge a `drop-shadow` filter, on the focused card only, so it follows the outline) and, with animations on (`.big-picture.animated`), `transform: scale()`: 1.06 for a tile (`RESUME_LIFT`), 1.08 for a cover (`COVER_LIFT`), in 120 ms. No background, no ring. A transform never changes the allocation, so no other item moves; the scale's overflow stays inside the grid's gap. With reduced motion only the shadow is drawn.
- **Grid cells** in Big Picture are `FitRomItem`s (`rom_card.py`): the card's natural width is its pinned width, so a full-resolution cover or a long title never widens a card past its cover; the column's spare width goes to the gap (issue 1534, the GBA spill).
- **Switch on a focused row:** track `focus_track` (white 28 %), checked track `on_focus`, checked knob `accent`. A focused number row's value gets `focus_wash` (white 22 %).
- **Scrollers** never draw a scrollbar in the mode, and `.bp-scroller` gives its content a `focus_room` gutter at the sides (and a page's at its bottom) inside the clip, and reaches out by as much, so a lifted picture and its shadow are never cut. A row of pictures that lift (`bp_scroller(..., lift=True)`, `.bp-lift-row`: "Jump back in") has the room above and below too and reaches over the headings around it; no other row does, since a widget's allocation takes the pointer and a row reaching over the chips next to it would take their clicks. The games grid pads its rows by `focus_room`; at its sides the grid's margin and the half gap leave room enough. `widgets.reveal_whole()` scrolls the room into view as focus moves (issue 999).
- Some widgets still show the desktop's keyboard focus ring instead of the fill (seen in the captures: the Cancel button of the confirmation dialog, the list view's column header, the targets on the controller drawing): see Gap BP-13.

![Home with the first game focused: the tile lifted, with its shadow](img/big-picture/home.webp)

## Components

### Shell
**For:** the root of the mode: the tab bar across the top, then the navigation stack, then the hint bar. **Use when / not when:** one per window; pages are pushed on it, never shown in a dialog.
**Built from:** `Gtk.Box` `.bp-shell` holding a vertical `.bp-content` box: `TabBar`, a `Gtk.Overlay` with the `Adw.NavigationView` (the search keyboard slides up over it in a `Gtk.Revealer`, `SLIDE_UP`) and the `HintBar`; `src/openemux/ui/bigpicture/shell.py` (`BigPictureShell`). Background `bg`, text `text`. The tabs' first pages are Home and the games page from the start, Collections, Import and Settings built the first time they are shown (`_root_for`).
**States:** active (mode on), inactive (stylesheet still installed, hints cleared); search open (keyboard sheet `.bp-sheet` over the page: `sheet` color, top border, top radius 24, padding `32 48`).

### Tab bar
**For:** the five tabs (Home, Library, Collections, Import, Settings), Search and the way out, across the top of every page (issue 1534). **Use when / not when:** only for top-level tabs; Search and "Back to desktop" are actions, round buttons at the right end, never under the pill, and LB/RB never land on them.
**Built from:** `TabBar` (`Gtk.Box` `.bp-topbar`): the app's logo `.bp-topbar-logo` (48), the shoulder's name `.bp-glyph`, the `TabButton`s (`Gtk.Button` `.bp-tab` with a `.bp-tab-pill` box holding a `.bp-tab-label`), the other shoulder's name, a spacer, then `icon_button`s `system-search-symbolic` and `video-display-symbolic` (`.bp-topbar-desktop`); `src/openemux/ui/bigpicture/tab_bar.py`. Bar min height 64, padding `40 48 0 48` at 1080p, spacing 14; pill 52 tall, padding `0 26`, label 24. The glyphs follow the pad in hand (`LB`/`RB`, `L1`/`R1`, `L`/`R`), `Shift+Tab`/`Tab` from the keyboard (`navigation.bar_glyphs`). The round buttons carry their name as the accessible label and the tooltip.
**States:** default (muted label, no pill fill); current `.bp-current` (pill `accent_soft`, label `accent_on_soft`, weight 700); focus (pill `focus_fill`; on the current tab `focus_selected`); a round button focused (`focus_fill`). Hints: "Open" ("Search" or "Back to desktop" on those), Tabs, Back to Home.
![The tab bar with "Back to desktop" focused](img/big-picture/tabs-desktop.webp)
![The tab bar with a pad in hand, the Library tab focused](img/big-picture/tabs-gamepad.webp)

### Page frame and breadcrumb
**For:** every page's frame: the safe inset, an optional breadcrumb row, a body. **Use when / not when:** subclass for every pushed page; pages with no crumb (`crumbs=[]`) have no top row.
**Built from:** `Adw.NavigationPage` `BigPage` with a `.bp-safe` box (spacing 24), `crumb()` (last part `.bp-crumb`, others and the `›` separators `.bp-crumb-dim`), `page_heading()` (`.bp-page-title` + `.bp-page-subtitle`), `caps()` (`.bp-caps`, upper-cased), `eyebrow()` (`.bp-eyebrow`), `body()`, `note()`; `src/openemux/ui/bigpicture/widgets.py`.
**States:** default only. Default hints: Confirm, Back (`BigPage.hints`).

### Hint bar
**For:** what each button does now, always visible at the bottom, with the clock at the right. **Use when / not when:** fed by the page's `hints(glyphs, t)`; at most 8 pairs (`MAX_HINTS`).
**Built from:** `HintBar` (`Gtk.Box` `.bp-hints`, a `Gtk.CenterBox` with a spacer size-grouped to the clock so the hints stay centered), slots of a `.bp-key` keycap + `.bp-hint` label, spacing 28; `src/openemux/ui/bigpicture/widgets.py`. Height 64, top border `divider`, background `bg`. Keycap: min 36 × 36, radius 18, `raised`, 18 px bold. Clock `.bp-clock`: weight 600, tabular figures, 12 or 24 h from the desktop's setting (GNOME `clock-format`, Cinnamon `clock-use-24h`), refreshed every 30 s (`shell.py` `clock_text`, `_start_clock`).
**States:** the confirm keycap is `.bp-confirm` (`accent_bright` fill, `on_accent` text); labels ellipsize so seven hints fit 1280 px. Glyphs come from `controller_glyphs.glyphs()` for the family of the pad in hand, the last one pressed (Xbox A/B/X/Y, LB/RB, View, Menu, Guide; PlayStation ✕ ○ □ △, L1/R1, Share, Options, PS; Nintendo B/A/Y/X, L/R, −, +, Home; generic) or from `BP_KEYBOARD_GLYPHS` (Enter, Esc, Ctrl+D, Alt+Enter, Tab, Ctrl+F, Menu, F11) when a keyboard or mouse drives. "Swap confirm and cancel" swaps the south and east labels.
![Hint bar with Xbox glyphs on the games grid](img/big-picture/games-cartridges.webp)
> **Gap BP-09.** The glyph table names the pad's View and Start by the desktop's actions (`menu`, `start`), and Big Picture remaps them at hint time (`navigation.py` `_big_picture_hints`: `g["search"] = g["menu"]`, `g["select"] = g["start"]`), while `BP_KEYBOARD_GLYPHS` carries both pairs. Pages use `search`/`select` in some places and `start` in others (`shell.py` OSK Done, `chooser.py`). **Recommended:** one action vocabulary for Big Picture (`view`, `menu`) shared by the pad and keyboard tables.

> **Gap BP-10.** PlayStation faces are Unicode text (`✕ ○ □ △`, `controller_glyphs.py`), so they depend on the font's coverage; the Android app draws them as vectors on purpose ("never a font glyph, whose coverage varies by device", `Gamepad.kt` `PadGlyph`). **Recommended:** draw the four shapes (an icon or a drawing area) in the keycap.

> **Gap BP-12.** Hint sets are not uniform across tab roots: Recent shows Details and Tabs but no Back (`recent.py` `hints`), though B there goes to the Library like on Import and Settings, which do show Back. **Recommended:** every tab root other than Library lists B.

### Row
**For:** one setting, choice, number, text value, action or line of information; the main list item. **Use when / not when:** any vertical list the D-pad walks; not for art (use cards or tiles).
**Built from:** `Row` (`Gtk.Button` `.bp-row .flat`) with `.bp-row-title`, `.bp-row-subtitle`, optional `.bp-tag` ("DEFAULT"), `.bp-row-value`, and an end piece by kind: `ROW_ACTION` chevron `›`, `ROW_CHOICE` value + chevron, `ROW_SWITCH` `Gtk.Switch` (not focusable itself), `ROW_NUMBER` `‹ value ›` (`.bp-step`, `.bp-number`, Left/Right step), `ROW_TEXT` value + pencil, `ROW_INFO` not focusable; `src/openemux/ui/bigpicture/widgets.py`. Min height 72, padding `0 24`, radius 12, `surface` with a 1px `border`.
**States:** default; focus (`focus_fill`, every label `on_focus`); current `.bp-current` (`accent_soft`; focused `focus_selected`); primary `.bp-primary` (`accent`, title `on_accent`; focused `focus_accent`); destructive `.bp-danger` (title `danger`); disabled / info `.bp-disabled` or `:disabled` (opacity 0.5); switch checked (`accent` track). Tag: 14 px bold caps on `raised`, `.bp-tag-accent` on `accent_soft`.
![Details page rows with the Core row focused and its DEFAULT tag](img/big-picture/details-rows.webp)

### Tile
**For:** a big square or wide button with a badge, a name and a count (the BIOS card in Settings, the System tiles). **Use when / not when:** a small set of peer actions; not for long lists.
**Built from:** `Tile` (`Gtk.Button` `.bp-tile .flat`, optional `.bp-wide`, optional style class) with `make_badge()` (`.bp-badge`: texture, icon at `badge // 2` = 36 px (wide: `wide_badge - 4` = 36) or letters), `.bp-tile-name`, `.bp-tile-count`; `src/openemux/ui/bigpicture/widgets.py`. 240 × 160 (wide: 200 × 96, badge 40), radius 18, padding 16, `surface` + `border`. Names stay on one line and ellipsize; a wide tile grows to `TILE_NAME_CHARS` = 28 characters.
**States:** default; focus (`focus_fill`); on `.bp-on` (`accent_soft`, name and icon `accent_on_soft`; focused `focus_selected`); danger `.bp-danger` (`danger` text).

### Chip
**For:** the games page's Sort and Filter (issue 1534), or a period on [Statistics](#statistics). **Use when / not when:** a control that opens a [Chooser](#chooser) and says what it holds ("Sort · Name (A-Z)", "Filter · All", "Filter · Favorites", "Filter · 2 on"), or what a page counts. Consoles are on the [strip](#games-page), not chips.
**Built from:** `Chip` (`Gtk.Button` `.bp-chip`, `.bp-chip-icon` with a `PixelIcon` `.bp-chip-art` or glyph `.bp-chip-glyph`); `src/openemux/ui/bigpicture/widgets.py`, used in `games.py`. Height 56, pill radius, `surface2`, 22 px weight 500; icon 32, glyph 24, gap 10. The icon carries the soft pixel grid: at 1080p the 16 px art at 2x (issue 1257).
**States:** default; focus (`focus_fill`); current `.bp-current` (inverted: `chip_current_bg` `#F3F3F6`, text `#17171C`; focused `focus_selected`), the Sort chip and a period; a filter on `.bp-on` (`accent_soft` / `accent_on_soft`; focused `focus_selected`).
![The games header with Sort focused and a filter on](img/big-picture/games-header.webp)

### Segments (view switch)
**For:** Cartridges / Covers / List on the games page. **Use when / not when:** two to four mutually exclusive icon choices.
**Built from:** `Segments` (`Gtk.Box` `.bp-segments`, buttons `.bp-segment`; icons `media-floppy-symbolic`, `view-grid-symbolic`, `view-list-symbolic`); `widgets.py`, `games.py` `VIEWS`. Container `surface2`, radius 16, padding 5; segment 66 × 58, radius 12.
**States:** default (muted, transparent); current `.bp-current` (`raised`, `text`); focus `focus_fill`, current focused `focus_selected`.

### Buttons
**For:** the remaining button kinds. **Use when / not when:** see each.
**Built from:** `theme.py` rules, helpers in `widgets.py`:
- `.bp-accent-button`: the page's main action ("Import ROMs", "Choose files"). Height 70, radius 18, `accent`, 24 px weight 600. Focus `focus_accent`.
- `.bp-plain-button`: a secondary full button ("Choose a whole folder", "Receive games"). Same shape on `surface2`. Focus `focus_fill`. Beside `.bp-play` it is that pair's secondary action ("Restart" in [Game details](#game-details), issues 1274 and 1535): same line (`.bp-details-actions`), stretched to Play's height and given Play's radius, Play first.
- `.bp-button` (`button()`): dialog and panel buttons, height 68, radius 16, `surface2` + border; `suggested-action` on `accent`, `destructive-action` with `danger` text.
- `.bp-icon-button` (`icon_button()`): round 66 px on `surface`, icon `round_icon` 28 (favorite, options, rename, pause ✕; 60 px for Search and "Back to desktop" on the [Tab bar](#tab-bar)); `.bp-on` turns the icon `star`. In the details card's button row they take Play's height on `surface2`.
- `.bp-pill-button`: outlined pill, height 56, 1px `accent_soft` border ("Search artwork…", "See all").
- `.bp-play`: Play / Continue, height 78, radius 24, `accent`, 26 px; focus `focus_accent`.
- `.bp-back-link`: "‹ Collections" (a collection's games), 18 px muted, no background; focusable (Gap BP-07). New ones use `back_link()` / `BigPage.add_back_link()` (`widgets.py`, issue 1274): top-left of the body, clicked only (`set_focusable(False)`), doing what B does there: "‹ Back to game details" on the Play together [Chooser](#chooser) and [pages](#play-together-pages).
**States:** default, focus (above), disabled (no rule of its own except `.bp-osk-key:disabled`, opacity 0.45, in `style.css`).
> **Gap BP-07.** The on-screen back link (`.bp-back-link` in `games.py`) is focusable, so A on them means "back". The Android app makes on-screen back arrows touch-only for exactly that reason (`Gamepad.kt` `touchOnly()`: "focused, they turned A into 'back' against the hint bar"). **Recommended:** take the back links out of the pad's focus chain (`set_focusable(False)`), keep them clickable.

### Task banner
**For:** a running background task (with progress), a newer release, or cores to download or update, on Home and over the games. **Use when / not when:** mirrors `win.tasks`, `win.update_banner` and the desktop's cores banner (`win.core_offers`, issue 1394); never for one-off messages (use a toast).
**Built from:** `TaskBanners` (`banners.py`) holding three `Banner` (`Gtk.Button` `.bp-banner`: icon, `.bp-banner-title`, `.bp-banner-detail` "· 19 of 133", chevron, `Gtk.ProgressBar`); `widgets.py`. Min height 66, radius 16, `surface` + border, progress `accent_bright`, bar height `max(4, gap // 3)`.
**States:** hidden (no task); indeterminate (no progress bar); determinate (bar shown); focus (`focus_fill`). A on the task banner asks to stop it (`shell.run_task_action`, a confirmation); A on the update banner does what the desktop banner's button does. The cores banner (icon `folder-download-symbolic` for a download, `software-update-available-symbolic` for an update, the button's word as its detail: "· Download", "· Update all") says on Home what the desktop says over the library, and on the games page what it says for that scope; A runs the same download or update.
**Chip form (issue 1527):** on the games page the banners are chips in the header row, before Search (`TaskBanners(compact=True)` lays them side by side; `Banner(compact=True)` adds `.bp-banner-chip`): `chip_h` tall, pill radius, `surface2` with no border, the icon at `chip_glyph`, text at the chip's size and weight, no chevron, the title cut at `Banner.COMPACT_CHARS` with the whole text as the tooltip, and the progress a line `max(2, gap // 5)` high under the text. The cores offer reads "Cores · Update all" / "Cores · Update" / "Cores · Download" (`big_picture.banner.cores_chip`), the desktop's sentence its tooltip. Use the chip form only in a header row; Home keeps the full banners.
![Home with a running task banner](img/big-picture/home-banner.webp)
![Home with the cores banner offering Update all](img/big-picture/home-cores-banner.webp)
![Games page with a task chip and the cores chip, the cores chip focused](img/big-picture/games-notices.webp)

### Empty state
**For:** a page or pane with nothing to show. **Built from:** `empty_state(icon, text)` (`.bp-empty` with an `.bp-empty-icon` tile 88 px on `surface2`, radius 18, icon 36 px, and a centered wrapped label); `widgets.py`. Used by Home ("Your library is empty", with "Import ROMs"), Collections, Recent ("Nothing played yet"), the file browser ("Nothing to import here"), Settings ("Choose a setting on the left").
![Recent with nothing played](img/big-picture/recent-empty.webp)
![Home with an empty library](img/big-picture/home-empty.webp)
![Collections with none yet](img/big-picture/collections-empty.webp)

### Home
**For:** the first page of the mode and the Home tab (issue 1534, direction B of issue 1528): the task banners, "Jump back in", then "Consoles". **Use when / not when:** the way back to a game and to a console; collections are their own tab, Recently played the "See all" tile.
**Built from:** `HomePage` (`home.py`). "Jump back in": the games played last, newest first, `MAX_TILES` = 8 `ResumeTile`s (`Gtk.Button` `.bp-resume-tile`, 400 × 250, radius 18, `surface`) in a horizontal `bp_scroller`: the newest state's screenshot, else the cover, `ContentFit.COVER`, loaded off the main thread (`cover_cache.submit`); a `.bp-resume-shade` gradient; the title `.bp-resume-title` and "when · how long" `.bp-resume-caption` (`win.play_caption`); a round play badge `.bp-resume-badge` shown on the focused tile only. Then `SeeAllTile` (`.bp-see-all`, "See all ›") opens [Recent](#recent) over Home. "Consoles": the vertical [scope cards](#scope-card), All games first, then each console with games. Sections titled with `.bp-section-title` at `home_title`.
**States:** played games; nothing played yet (the row's place says "Games you play show up here", focus on the first card); empty library (both sections hidden, the [empty state](#empty-state) with "Import ROMs", which opens Import); focus (a tile lifts with a shadow; a card takes the `accent`); a rebuild (a scan, a game ending) keeps the focused tile, "See all" or card. Hints on a tile: Continue (A runs what Play runs, the automatic state when there is one), Favorite (X), Details (Y), Tabs, Search; on a card: Open, Order (Y opens Settings › ROM folder), Tabs, Search.
![Home: Jump back in over the consoles, the first game focused](img/big-picture/home.webp)
![Home with nothing played yet, All games focused](img/big-picture/home-nothing-played.webp)
![Home with Nintendo 3DS games, its card focused](img/big-picture/home-3ds.webp)
![Home with PlayStation 2 games, its card focused](img/big-picture/home-ps2.webp)
![Home with Nintendo Wii games, its card focused](img/big-picture/home-wii.webp)
![Home with Pokémon Mini games, its card focused](img/big-picture/home-pokemini.webp)

### Collections
**For:** the scopes that are not consoles, a tab of their own (issue 1534): Favorites, the Trophy Case (while a game is mastered or completed, issue 1476), Hidden (while a game is hidden, issue 1459), then every playlist, regular and smart. **Use when / not when:** the root of the Collections tab; A on a card pushes the [games page](#games-page) for that scope with a "‹ Collections" link back.
**Built from:** `CollectionsPage` (`collections_page.py`): `page_heading("Collections")`, then a `Gtk.Grid` of horizontal [scope cards](#scope-card), `COLUMNS` = 3, spacing `GRID_SPACING` = 24 (unscaled).
**States:** cards; none yet (the [empty state](#empty-state): "Favorites, playlists and the Trophy Case show up here", the focus on the tab bar); a rebuild keeps the focused card. Hints: Open, Back to Home, Tabs, Search.
![Collections with the Trophy Case card focused](img/big-picture/collections.webp)

### Scope card
**For:** one scope on Home or Collections: its art, a short line, its name, its count. **Use when / not when:** `card_for(shell, scope_id, vertical=…)`; no card for Recently played.
**Built from:** `ScopeCard` (`cards.py`, `Gtk.Button` `.bp-shelf-card` + `bp-shelf-<console>` or `bp-shelf-all`; `.bp-shelf-art` with the console's pixel art (`PixelIcon`) or an icon, `.bp-shelf-eyebrow` short code ("Library", "Playlist" or the console's), `.bp-shelf-name` up to two lines, `.bp-shelf-count`). Horizontal on Collections: min height 150, radius 24, padding `16 24`, art 76 (icon 38). Vertical on Home (`.bp-vertical`): 250 × 300, the art 120 over centred text that wraps rather than widens the card. Text white, eyebrow white 72 %, count white 78 %.
**States:** default (console color, or `surface2` for a collection); focus (the background becomes `accent`, at the card's size).
![The Trophy Case on the games page](img/big-picture/trophy-case.webp)
> **Gap BP-05.** Card text is hard-coded white (`color: #ffffff`, eyebrow and count `rgba(255,255,255,…)`) while Favorites and playlist cards have no console color and sit on `surface2`. Under a light custom theme `surface2` is the theme's `popover_bg`, so those cards get white text on a light background (no contrast floor is applied to them). **Recommended:** derive the card ink from the card's background (`readable_on`), as the palette already does for the other roles.

### Games page
**For:** the games of one scope across the whole width: the Library tab's root on All games or a console, or a collection's games pushed over Collections. **Use when / not when:** the grid itself is the desktop's page, borrowed.
**Built from:** `GamesPage` (`games.py`), two rows over the games (issues 1527, 1534). The header row (`.bp-games-header`): the back link "‹ Collections" (only over Collections), the title `.bp-title` (ellipsized), the count `.bp-page-subtitle`, the "Searching for …" note while a search is on, the Sort and Filter [chips](#chip), a spacer, `Segments` (the view switch), then the [task banners as chips](#task-banner). Sort opens a [Chooser](#chooser) with the desktop's orders for the page (`win._sort_orders_for_scope`) and applies one as the desktop does; Filter opens a multi-choice Chooser: All, then every facet with its count ("Favorites (3)"), any number on, All turning them off. The strip (`.bp-strip`): the triggers' names (`.bp-glyph`, `LT`/`RT`, `Page Up`/`Page Down`) either side of a horizontal `bp_scroller` of `StripTile`s (`.bp-strip-tile`, 96 × 84: the console's pixel art over its short code, "ALL" first), the current one `.bp-current`; a collection's scope marks none. Then `win.content_overlay` moved in (`attach_content`). Grid cards from zoom 2.0, grown to fill the width (issue 1000) but never so tall that fewer than two rows (`grid.BIG_PICTURE_ROWS`) fit in the page's scroller: `RomGrid._max_fit_card_width` caps them, drawing them under the zoom's size when the screen is short; `.rom-title` 22, `.rom-console` 18, `gridview` padding `16 0`.
**Focus:** Up from the games' top row reaches the strip's current tile (`focus_above_grid`), Up from the strip the Sort chip, Up from the header the tab bar; Down goes back the same way. LT/RT (Page Up/Page Down) step the strip from anywhere on the page, wrapping, and keep the focus on the games when it was there; from a collection, RT goes to the first console and LT to the last. Menu (Start) on the games lands on the Sort chip. The Library remembers the scope it last showed while the mode is on; it opens on All games the first time.
**States:** cartridges, covers, list views; focus on a card (the cover lifts: a shadow and a 1.08 scale, never past its column); search active (`.bp-pane-meta` label shows the query); filters on; multi-select (`bp-selection`: A toggles, X select all, Y remove, View share, B done); empty (the desktop's status pages, `statuspage` title 36, icon 72).
![Games, cartridge view, first card focused](img/big-picture/games-cartridges.webp)
![Games, cover view](img/big-picture/games-covers.webp)
![Games, list view](img/big-picture/games-list.webp)
![Games, multi-select](img/big-picture/games-selection.webp)
![The Filter chooser with two facets on](img/big-picture/games-filter.webp)
![A collection's games, pushed over Collections with its way back](img/big-picture/games-collection.webp)

### Game details
**For:** one game, as a card over the page it came from: art, title, Continue, the save states, starting points, per-game settings. **Use when / not when:** A on a game in the grid, in Recent or in search; LB/RB walk the neighbouring games inside the card.
**Built from:** `GameDetailsPage` / `GameDetail` (`details.py`, issue 1535). The page stays a page of the navigation stack (so every [Chooser](#chooser), the [Text entry](#text-entry) and the confirmations open over it as before), with no crumb row. Under the card, `.bp-details-backdrop`: a `Gtk.Picture` of the still `shell.open_details` takes of the page it opens from (`snapshot_of`: `Gtk.WidgetPaintable` → `get_current_image()`), at `DETAILS_BACKDROP_OPACITY` 0.3 over the page background; a page not drawn yet gives no image and the card stands over the plain background. LB/RB and a return from a chooser keep the same image. The card, `.bp-details-card` (`surface`, 1px `border`, radius 24, a drop shadow), is laid out by `CardFrame` at 75% of the page's width and 88% of its height, never below its own minimum, never past the page. Along its top, `.bp-details-stripe` (6 px) in the console's colour (`core/big_picture_shelf.py`, `stripe_rules()` beside `shelf_rules()`; the accent for a console without one). Then two columns 48 apart inside 48 of padding: `.bp-details-side` (min 520) with `CoverFrame` (`.bp-details-cover` 480 × 600, radius 18, `surface2`) and a `.bp-pill-button` "Search artwork…", which does not scroll; and the info column in a vertical `bp_scroller`: the console's pixel icon (`console_mark`, `details_console_icon` 32) and `.bp-details-console` (its name in capitals, `eyebrow` size, muted), `.bp-pane-title` (two lines) and a rename icon button, `.bp-pane-meta` "Console · Core · played", `.bp-details-actions`: `.bp-play` Continue / Play, `.bp-plain-button` "Restart" (only with an automatic state: it starts fresh), the round ★ (`.bp-on` when a favorite) and ⋯ (the options sheet, `open_options`); then save states and starting points as horizontal rows of `StateTile` (`.bp-state`), then Rows: Play together (issue 1258: only where the context menu offers it; A opens a [Chooser](#chooser) with Host and Join, then the [Play together pages](#play-together-pages)), Status, Core, Shader, Graphics (issue 1530: a [Chooser](#chooser) listing "Find the best settings" first, "Stop the test" with its progress while one runs, then each setting with its value or "Console default (X)"; picking a setting opens its values, picking the test starts it and a toast says so, and its answer comes back as a chooser with "Apply to this game", "Apply to all … games" and "Cancel"; a game whose core has none offers another core with `shell.confirm`), Cartridge color, Playlists, Save history, Steam rows, Hide (a subtitle says what it does; "Unhide" on a hidden game, the card stays open either way), and the file path as a `.bp-note`.
**States:** Continue or Play (when an automatic state exists, and Restart beside it); favorite on (`.bp-on`, star color); no states (`.bp-pane-meta` empty line); no cover (placeholder icon `.bp-cover-placeholder`, 96 px at 1080p, `dim-label`); no backdrop (plain background). The art follows the games page's view (issue 1275): from the cartridge view, `CoverFrame` shows the cartridge as the shelf draws it (the console's shell in the game's color, with its label or blank), rendered by `cartridge_render.render_game_cartridge`; from the cover view, and for a console with no shell, the cover. Focus lands on Continue. Pad: A on the focused control, B closes the card (back to the same game in the grid; a click or tap on the dimmed page around it does the same), X favorite, Y options, LB/RB previous / next game. Hints: Continue/Play (Confirm on any other control), Close, Favorite, Options, "Previous / next game".
![The details card from the cartridge view, Continue focused](img/big-picture/details.webp)
![The details card from the cover view](img/big-picture/details-cover.webp)
![The card's save states, a slot focused](img/big-picture/details-card-states.webp)
![A hidden game, its Unhide row focused](img/big-picture/details-hidden.webp)
![A game that plays together: its Play together row focused](img/big-picture/details-play-together.webp)
![A game changed in RetroArch: the badge under the title, Discard changes focused](img/big-picture/details-retroarch-changes.webp)

A game with settings changed inside RetroArch (issue 1567) shows `.bp-changes-badge` under the title (the `warning` role, a 2 px border in it, radius 999 px, weight 600, `dialog-warning-symbolic` + "Changed in RetroArch") and "Discard changes" (`.bp-plain-button`, `edit-undo-symbolic`) last in the action row; both hidden otherwise, and the focus moves to Play when the button goes. A asks with `shell.confirm(..., destructive=True)`, Cancel focused.
![The Graphics list: the test first, then each setting](img/big-picture/graphics.webp)
> **Gap BP-03.** Two sources for one size: the state tile's picture is sized from `STATE_THUMBNAIL` = 72 × scale in Python (`details.py`) while the stylesheet asks `.bp-state picture` for 120 px min height and `.bp-state` for 160 wide (`state_thumb`); `SIZES["state_tile"]` = 150 is defined and never used; `COVER_SIZE` repeats `cover_w`/`cover_h`; the splash's `ART_SIZE` (420 × 420) sits next to `splash_art_h` = 400. **Recommended:** read every size from `theme.SIZES` through `theme.px()` and delete the unused key.

### Recent
**For:** the last 12 games played (`RECENT_LIMIT`), newest first. **Built from:** `RecentPage` / `RecentRow` (`recent.py`): `.bp-row .bp-list-row` (min 92) with a 128 × 96 picture (the last state's screenshot, else the cover), `.bp-row-title`, `.bp-row-subtitle` "Console · played 2 h ago", chevron. Above them, once a play session was recorded (of a game that is not hidden), a "Statistics" `Row` with its icon opens [Statistics](#statistics); the page still opens on the first game.
**States:** list; empty (`empty_state`, "Nothing played yet", focus goes to the tab bar, or to "Statistics" when it is there); focus (`focus_fill`). Hints: Details ("Open" on "Statistics"), Tabs.
![Recent with the Statistics row on top](img/big-picture/recent.webp)

### Statistics
**For:** play time this week, month or year: the desktop's [Statistics page](desktop.md#statistics-page) for the couch (issue 1458). **Use when / not when:** opened from Recent, B goes back; it is not a tab.
**Built from:** `StatisticsPage` (`statistics.py`), a `BigPage` reading `win.statistics`: Week / Month / Year `Chip`s, `page_heading()` with the total, the `note()` saying since when it counts, then under `.bp-section-title`s the periods' lines and the consoles as `TimeRow`s, and the games as Recent's rows (`RecentRow`), which open the game's details. `TimeRow` is a `.bp-row` with the name, the time as `.bp-row-value` and a `Gtk.ProgressBar` under them: `accent_bright` on `raised`, `on_focus` on `focus_wash` while focused. The time is always text. A `TimeRow` takes the focus though A does nothing on it: that is how the pad scrolls, and `ROW_INFO` would be drawn as disabled.
**States:** a period with no play (`empty_state`); a missing game (a `TimeRow` with no bar); hidden games are left out, as on the desktop. Hints: Pick on a chip, Details on a game, Period (LB/RB), Back.
**Not shown here:** "Clear statistics…", which is the desktop's.
![Statistics, a row focused](img/big-picture/statistics.webp)

### Chooser
**For:** picking one option: a full page instead of a drop-down. **Use when / not when:** every `ROW_CHOICE`; A picks and pops, B keeps the current value.
**Built from:** `ChooserPage` / `OptionRow` (`chooser.py`): an optional back link (`open_chooser(..., back=...)`, only Play together's asks, issue 1274), optional lead `body()`, then rows `.bp-row` with a radio mark (`●` current, `○` other) as `.bp-row-title`; spacing 12.
**States:** current option `.bp-current` (`accent_soft`) and focused on open; focus `focus_fill` / `focus_selected`. Hints: Pick, Keep current.
![Core chooser](img/big-picture/chooser.webp)
![Play together's chooser, with its back link](img/big-picture/chooser-play-together.webp)

### Play together pages
**For:** hosting and joining a game on the same network with the pad (issue 1258): the desktop's Host and Join dialogs ask for text a pad cannot type. **Use when / not when:** whenever the coordinator (`netplay_coordinator.py`) starts a session in Big Picture; the alerts (errors, the other player left) stay `Adw.AlertDialog`s, drawn big like the [Confirmation dialog](#confirmation-dialog).
**Built from:** `NetplayHostPage` / `NetplayJoinPage` (`netplay_pages.py`), `BigPage`s with the dialogs' interface (`present`, `close`, `finish`, `show_*`), each with the back link "‹ Back to game details" at the top-left (issue 1274), which is B. Host: crumb "Game › Play together", `.bp-note` "Game · Console", centred `body()` instruction, the address(es) and the code in `.bp-panel .bp-netplay-field` boxes with `.bp-pane-title` values (code `monospace`, `K7P-4QX`) and, beside them, the join QR code (issue 1354) in a third such box: the `.bp-row-subtitle` "Joining from a phone? Scan this with OpenEmux." over the desktop dialog's `qr_picture()` at up to 240 px on its white `.share-qr` backing, the value boxes then centred on its height; with more than one address the row is already wide, and the QR box goes under it instead (no address or no `segno`: no QR box), a spinner with its status, the ports `.bp-note`, and a "Cancel" `Row`. Join: crumb "Game › Join someone's game", Address and Code as `ROW_TEXT` rows that open the [Text entry](#text-entry) (the code masked to its alphabet and dash), a primary "Join" `Row`, sensitive only with both values whole.
**States:** waiting, joiner failed (`.bp-netplay-notice`, `danger`), starting (host); filled, checking (rows insensitive, Join hidden, spinner, a "Cancel" row with the focus), error (notice, focus back on Join) (join). B, the back link, Cancel, or the mode ending all cancel once; `finish()` leaves without a cancel. Hints: A and B Cancel (host, the pad rests on "Cancel"); Change (Join on the Join row), Cancel (join), A and B Cancel while checking.
**Not shown here:** playing over the internet (issue 1283). The host page has no "Over the internet" choice: its invite has to be copied into a message, which a television and a pad do not do. Hosting over the internet is the desktop dialog's.
![The host's page: address, code and the wait](img/big-picture/netplay-host.webp)
![The joiner's page after a wrong code](img/big-picture/netplay-join.webp)

### Text entry
**For:** editing one text value (device name, a login) with the pad. **Built from:** `TextEntryPage` (`chooser.py`) with an `OnScreenKeyboard` in `MODE_TEXT`, max length 64 (`MAX_TEXT_LENGTH`), optional password mask. Hints: Type, Backspace (X), Space (Y), Done (Menu), Back.
![Text entry for the Share nearby device name](img/big-picture/text-entry.webp)

### On-screen keyboard
**For:** typing with the D-pad: search (live filtering) and text values. **Use when / not when:** View / Ctrl+F opens it over any page in search mode; a real keyboard still types into it while it shows (`shell.py` `_on_sheet_key`).
**Built from:** `OnScreenKeyboard` (`osk.py`): a `.bp-osk-field` (min height 84, radius 16, `bg`, 2px `accent_bright` border, 34 px weight 600); a `Gtk.Grid` of `.bp-osk-key .flat` buttons (60 × 60, radius 12, `surface2` + border, 26 px), rows staggered half a key (`ROW_STAGGER` = 1 half column), spacing 10; a function row: Shift (text mode), Space, Backspace, Clear, Cancel (text mode), Done (`suggested-action`). Search rows: digits, `QWERTYUIOP`, `ASDFGHJKL'`, `ZXCVBNM-.&` (capitals only). Text rows add lower case and symbols (`ROWS_TEXT`).
**States:** focus (`focus_fill`; Done `focus_accent`); disabled key (opacity 0.45, `style.css`); Shift on (letters capitalised). Up/Down land on the nearest key of the next row; Left/Right wrap in a row; the function row is the last row.
![Search keyboard over the games](img/big-picture/osk-search.webp)

### File browser
**For:** choosing files or a folder to import with the pad (GTK's file chooser cannot be pad-driven). **Built from:** `FileBrowserPage` / `EntryRow` (`file_browser.py`): crumb "Import › Choose files", the folder path as `body()` ellipsized at the start, rows `.bp-row` (folders with a chevron, importable files only), spacing 8.
**States:** marked file (`.bp-current`, a check); empty folder (`empty_state`); files mode hints Open, Mark (X), Import (Y), Up (B); folder mode hints Open, Import this folder (Y), Up a folder (B). With a `pick_label` (`shell.open_browser`) it chooses one thing that is not imported: the label replaces "Import", A on a file picks it, and there is no marking.
![File browser in files mode with one file marked](img/big-picture/file-browser.webp)

### Import page
**For:** the Import tab: how games get in. **Built from:** `ImportPage` (`import_page.py`): heading, lead line, three full-width buttons ("Choose files" `.bp-accent-button`, "Choose a whole folder" and "Receive games" `.bp-plain-button`), then "ACCEPTED FORMATS" (`caps`) and one non-focusable `FormatRow` (`.bp-row .bp-list-row`, pixel art 40 × 40 with the soft pixel grid, the console name and its extensions) per console.
**States:** focus on the buttons only. Hints: Choose, Back, Tabs.
![Import tab](img/big-picture/import.webp)

### Settings
**For:** every preference as rows a pad walks. **Use when / not when:** the Settings tab; changes apply at once, no Save (except Input).
**Built from:** `SettingsPage` (`settings.py`): left column (fixed 560 px, `page_heading`, the BIOS card as a `Row` with an icon, then `caps()` group headings: Appearance (Theme, Language), Accounts (Achievements, ScreenScraper), Artwork (providers, Game info), Consoles (one entry per console), Share nearby, General (ROM folder, Controllers, Check for updates (not in the Flatpak), System, About)); right side a `Gtk.Stack` of sections, "Choose a setting on the left" until one is picked. The left entry for the section on screen is `.bp-current`. A console's section shows its core's Graphics settings (issue 1530) as a group of their own above the other core options, each row with the line saying what it does. System holds "Text size" (`ROW_NUMBER`, "100%", Left/Right in steps of 10, applied live), pause trigger, button glyphs and swap confirm/cancel.
**States:** nothing chosen (empty state); entry chosen (`.bp-current` on the left); focus in the list (hints Open, Back, Tabs) or in the pane (hints Change, Back); irreversible actions ask first (`shell.confirm`).
![Settings, Appearance › Theme section, Text size row focused](img/big-picture/settings.webp)

**Library backup (issue 1461):** System's "Library Backup" group has the desktop's rows and runs the desktop's flow (`win.library_backup`): the same dialogs drawn as `.bp-dialog`, the [file browser](#file-browser) in place of the system picker, a toast when the work starts, since the [task banner](#task-banner) is on Home.
![Settings, System, "Back up library" focused](img/big-picture/settings-library-backup.webp)
Replace or Merge (issue 1479) is a [chooser](#settings) page, "Restore Library", Replace marked and focused; the dialog that follows has the chosen mode's heading, counts and three responses (the confirm, "Show Games", Cancel). "Show Games" pushes `RestoreGamesPage` (`restore_games.py`): the desktop's `GameList` drawn as `.bp-row .bp-list-row` rows, `bp-caps` group titles that the pad does not stop on, hint Back; B brings the dialog back.
![Replace or Merge, Replace focused](img/big-picture/library-restore-mode.webp)
![The merge's counts, before it copies anything](img/big-picture/library-restore-ask.webp)
![The games of the backup, as a merge treats them](img/big-picture/library-restore-games.webp)

### Input settings
**For:** the controller mapping, pad-driven. **Built from:** `InputSection` (`settings_input.py`): rows for console, device, controller type, stick and turbo tuning (`ROW_NUMBER`, steps 0.05 or 5), a `ControllerDrawing` in a desktop `card` (`controller-drawing-card`) with a focusable target per button, one row per action with its binding. Capture: a `.bp-scrim` overlay with a `card .bp-dialog` box, `.bp-dialog-heading` and a `.bp-title` countdown from 8 s (`CAPTURE_TIMEOUT`); Escape, Guide or the timeout cancel without clearing.
**States:** unsaved changes; capturing (scrim); held input lit on the drawing. Hints: Change, Map all (X), Reset (Y), Back on an action row; the section opens with the settings list's own hints (Open, Back, Tabs) until focus reaches a row.
![Input settings with the controller drawing](img/big-picture/settings-input.webp)
![A capture in progress, scrim and countdown](img/big-picture/settings-input-capture.webp)
> **Gap BP-08.** Some pieces inside the mode use desktop classes instead of Big Picture ones: the controller drawing and the capture card are libadwaita `card` (colors from the forced Adwaita scheme, not the palette's `surface`), a drawing caption uses `accent`, the details placeholder `dim-label`, the cover `rom-cover`. **Recommended:** `.bp-panel` / `.bp-dialog` and palette tokens for anything drawn in the mode.

### Cover sync page (tasks)
**For:** artwork sync with a progress mirror readable from a couch. **Built from:** `CoversPage` (`tasks.py`): rows on the left, `.bp-side` column (min 560) with a `ProgressPanel` (`.bp-panel`: radius 18, `surface` + border, padding 24; eyebrow, title wrapped at 44 characters, progress bar, a 32 px spinner when there is no total, a destructive Stop `.bp-button`).
**States:** idle, determinate, indeterminate (spinner), stoppable.

### Confirmation dialog
**For:** yes/no before an irreversible action. **Built from:** `shell.confirm()` (`shell.py`): `Adw.AlertDialog` `.bp-dialog`, Cancel focused by default and as the close response, the confirm response destructive or suggested. The desktop dialogs that stay dialogs (Share nearby, the welcome tour, "which console?") are drawn bigger by `theme.py` (alert heading 36, body 22, rows 72, response buttons 68).
![A confirmation dialog in Big Picture](img/big-picture/confirm-dialog.webp)

### Toast
**For:** short feedback. **Built from:** the window's `Adw.Toast`, `.big-picture toast` at 22 px with a bottom margin of the hint bar plus 16 so it sits above the bar (`theme.py`).

### Launch splash
**For:** the gap between asking for a game and its window taking the screen. **Built from:** `LaunchSplash` (`splash.py`), a `mode_stack` child `bp-splash`: `.bp-splash` on `game_bg`, the game's label or cover art (`.bp-splash-art`, `ART_SIZE` 420 × 420), "Starting Snes9x" (`.bp-splash-caption`, 24 px `game_muted`).
**States:** starting (art + caption; closes when the window loses focus or after `MAX_WAIT_S` = 15 s); error (`.bp-splash-error`, 24 px `danger`, wrapped at 60 characters, buttons "Show log" and "Close" (`suggested-action`, focused)); hints only in the error state (Choose, Close).
![Launch splash, error state](img/big-picture/splash-error.webp)

### Pause menu
**For:** the in-game menu over a paused RetroArch window. **Built from:** `PauseMenuWindow` (`pause_menu.py`, issue 1536), an undecorated full-screen `Adw.Window` `.big-picture .bp-pause-window` on `game_bg`, a `Gtk.Overlay` of three layers:
- **Behind:** `.bp-pause-backdrop`, a `Gtk.Picture` (`COVER`) of the game's newest save-state screenshot, else its cover or label (`recent.latest_picture`), decoded at 640 px and drawn blurred and dimmed by the stylesheet (`filter: blur() brightness(0.5)`). No picture: the plain `game_bg`. A live frame of the game stays out (`docs/BIG_PICTURE.md`).
- **Top left:** `.bp-pause-note`, the gesture of Settings › Controllers as a `.bp-key` pill in the pad's own labels (Guide, PS or Home; Start⏳ for Hold Start; Start + Select; L3 + R3) inside "<gesture> opened the menu · the game is paused"; with the trigger Off, only "The game is paused".
- **Right:** `.bp-pause-sheet`, full height, at least `pause_sheet_w` (600 at 1080p, a third of the screen, through the scale), `sheet` at 94 %, a `border` line on its left. Header: the thumbnail (`.bp-pause-thumb`, the picture's middle square, `pause_thumb` 96, radius 12; hidden without a picture), the title (`.bp-pause-title`, `pause_title` 30, weight 700), "Paused · Super Nintendo" with the HARDCORE tag (`.bp-tag-accent`) and the netplay tag, then "Playing for 12 min · Snes9x". Then a `stack` (crossfade) of three pages, each a vertical `Gtk.ScrolledWindow` so a 1280 × 720 screen scrolls: the rows, "See all" (every state, A loads one) and Graphics. Under it the line of what the last verb did ("Saved to slot 1") and the sheet's own `HintBar` (`.bp-pause-sheet .bp-hints`: no border, no background, no clock).

The rows are the [Row](#row) of Settings (`.bp-pause-rows`, transparent until focused, radius 16), in this order: Continue (`bp-primary`, focused on open), Save and Load (subtitle "Slot 0 · empty" / "in use"), the slot slider (`SlotScale`, trough `raised`, highlight `accent`, white 36 px knob; Left/Right step it), See all, Screenshot, Fast forward, Slow motion, Audio, Starting point, Graphics, Restart (asks first), RetroArch menu, Quit (`bp-danger`, asks first). A verb that acts at once has no ›; See all and Graphics open a page and keep it. Graphics (issue 1530; hidden in a game played together and for a core without settings): heading, lead "Saved for this game. A changes the value.", a `ROW_CHOICE` per setting (A steps to the next value, saved as the game's own; a live one reaches the game at once, the others say "After a restart") (the DS and 3DS "Screen layout" is live, issue 1574: the same six layouts as the desktop's in-game bar), then the `ROW_ACTION` "Restart and continue" once something changed (saves the moment, relaunches, loads it); B back to the rows.

**States:** default; row on (`.bp-on`: `accent_soft`, title and icon `accent_on_soft`; focused `focus_selected`), for Fast forward, Slow motion and Audio; hardcore (Fast forward, Slow motion and Starting point insensitive); no picture (no backdrop, no thumbnail); focus (`focus_fill`, Continue `focus_accent`). **Hints:** Select, Continue (B), Continue (Guide), plus Slot (LB/RB) while Save, Load or the slider has the focus; on See all and Graphics, B is Back. They come from `PauseMenuWindow.hints()` through the navigator, which `shell.set_hints()` forwards to the sheet while the menu is open, and are redrawn on every focus move. Fallback: if the window is not active within 2 s (`ACTIVATION_TIMEOUT_MS`), RetroArch's own menu opens.
![The pause menu: the side sheet over the game's blurred picture](img/big-picture/pause.webp)
![The pause menu with RetroAchievements hardcore on](img/big-picture/pause-hardcore.webp)

## Relation to the Android gamepad layout

Issue 957 made Big Picture follow the Android app's gamepad layout element by element ([docs/BIG_PICTURE.md](../BIG_PICTURE.md)). Current state, read from `pkg/android/openemux/src/main/java/com/openemux/mobile/ui/` in the Android repository.

**Shared (same values or same model):**

- Palette: accent `#7C3AED`, focus fill `#3B2A6B` (dark soft), accent focus `#5B21B6`, selected `#4E3A8C` (Android `Theme.kt` `FocusTones`; desktop `theme.py`).
- Focus model (issue 951): the background takes the focus tone, nothing drawn around it. Art items differ since issue 1534: Android puts a plate behind them (`FocusMat` = 6 dp); the desktop draws none, its console cards take the accent and its pictures lift (shadow and scale).
- Console card colors and short names (`core/big_picture_shelf.py` copied from `Console.kt`; Arcade and Dreamcast are desktop additions).
- A pill on the current tab. Android keeps a rail of four tabs (Library, Recent, Import, Settings, `AppNav.kt` `TAB_ITEMS`); the desktop's are five across the top since issue 1534 (Home, Library, Collections, Import, Settings), see the table below.
- Hint bar centered at the bottom with the confirm key filled in `accent_bright` (Android `PadBadge`, desktop `.bp-key.bp-confirm`); faces follow the pad family.
- Recent limit 12 (`ShelfLayout.kt` `RECENT_LIMIT`, desktop `play_history.RECENT_LIMIT`).
- Buttons: A confirms, B backs one level, X favorite, Y options/share, shoulders walk tabs or chips.

**Different:**

| Topic | Android | Desktop Big Picture |
|---|---|---|
| When it applies | Automatic: `InputMode.padLayout` when a controller is connected or the "Controller layout" setting says always; the focus look and hint bar show only in gamepad mode | An explicit mode entered with F11, Guide, a button or a setting; the hint bar always shows (keyboard glyphs without a pad) |
| Theme | Follows light and dark (`FocusTones.SoftLight` `#E4D9FD`, `OnLight` `#D3C2FB`) | Forced dark under System, Light and Dark; light only under a custom light theme |
| Focus scale | `gamepadFocus(scale = …)` grows the item in 120 ms | Pictures grow (1.06 tiles, 1.08 covers) in 120 ms with a shadow; console cards change color at their size (issue 1534) |
| Sizing | Density-independent dp with fixed values (`HintBarHeight` 40 dp, hint label 12 sp, badge 22 dp, `PadTarget` 44 dp) | One scale factor from window height and "Text size" (hint bar 64 px, hint 22 px, keycap 36 px at 1080p) |
| First page | The shelf: 2 columns on phones, 3 on an expanded tablet (`WindowLayout.kt` `shelfSpecOf`), cards 104 or 148 dp, a Continue row | Home: "Jump back in" (8 wide tiles and "See all") over a carousel of tall console cards; collections on their own tab, 3 columns |
| Tabs | A rail of 80 dp, 88 dp on a wide tablet (`RailWidth`), custom icons (Cart, Clock, Download, Sliders), no exit entry | A bar across the top, text tabs between the shoulders' names, Search and "Back to desktop" as round buttons at its right |
| Back affordances | On-screen back arrows are `touchOnly()` | Back links are focusable (Gap BP-07) |
| PlayStation faces | Drawn vectors (`PadGlyph`) | Unicode text (Gap BP-10) |
| Pause menu | Tile grid of 5 columns (4 upright) (`game/TileGrid.kt`), with skins, shader and screens tiles | A side sheet of rows over the game's blurred picture; no skins, shader or screens rows |
| Clock | Not in the hint bar | Right end of the hint bar (issue 977) |
| Game details | `DetailScreen.kt` with tabs (`GameDetailTabs.kt`) | One page, two columns, no tabs |

**Recommendation (to record, not decided here):** keep the shared tokens in one place both sides read (the palette, focus tones, shelf colors and the button vocabulary are copied by hand today, with comments pointing at the other file). Decide explicitly, per row of the table above, whether the difference is intended (a TV versus a phone) or drift; the likely drift candidates are the focus scale, the back-link focusability, the PlayStation glyphs and the light theme. Record the decisions back in docs/BIG_PICTURE.md so issue 957's "element by element" claim stays checkable.

## Gaps

> **Gap BP-02.** Many sizes are fixed pixels in Python and do not follow the scale: box spacings everywhere (`spacing=24` in `BigPage`, 28 in the hint bar, 10 in the OSK grid, 48 between the details columns), `GRID_SPACING` = 24 on Collections, the Settings left column `set_size_request(560, -1)`, the splash art 420 × 420, Recent thumbnails 128 × 96, the Import format icon 40, the spinner 32. At 720p or with Text size 150 % they keep their 1080p value while the text around them scales. **Recommended:** route them through `theme.px()` or move them into the generated stylesheet (`border-spacing`, `min-width`).

> **Gap BP-03.** Duplicate or unused size sources (state tile, cover, splash art, `state_tile`), see [Game details](#game-details).


> **Gap BP-05.** White text on theme-colored Favorites and playlist cards, see [Scope card](#scope-card).

> **Gap BP-06.** docs/BIG_PICTURE.md is behind the code: it says the palette is dark "always, whatever the desktop's theme" while a light custom theme now forces light (`shell.py` `_force_dark`); its Settings list misses the Accounts group (Achievements, ScreenScraper) and Game info. **Recommended:** update docs/BIG_PICTURE.md in the PR that changes the behavior, as the test book rule already asks for behavior.

> **Gap BP-07.** Focusable back links, see [Buttons](#buttons).

> **Gap BP-08.** Desktop classes inside the mode, see [Input settings](#input-settings).

> **Gap BP-09.** Glyph action names remapped at hint time, see [Hint bar](#hint-bar).

> **Gap BP-10.** PlayStation faces depend on font coverage, see [Hint bar](#hint-bar).

> **Gap BP-11.** Focus styles are listed class by class in one selector list (`theme.py`): a new focusable class gets no focus look until it is added there (18 selectors today; `.bp-shelf-card` and the grid card have rules of their own). **Recommended:** a single `.bp-focusable` class every focusable Big Picture widget carries, styled once.

> **Gap BP-12.** Recent's hints omit Back, see [Hint bar](#hint-bar).

> **Gap BP-13.** The desktop focus ring leaks into the mode: the confirmation dialog's Cancel button, the list view's column header and the controller drawing's targets show the desktop's keyboard focus ring (accent outline) rather than the Big Picture fill, because they are not in the focus selector list (`theme.py`). **Recommended:** the single focus class of BP-11, carried by those widgets too.
