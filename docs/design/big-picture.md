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
  - [Shell](#shell) · [Rail](#rail) · [Page frame and breadcrumb](#page-frame-and-breadcrumb) · [Hint bar](#hint-bar)
  - [Row](#row) · [Tile](#tile) · [Chip](#chip) · [Segments (view switch)](#segments-view-switch) · [Buttons](#buttons) · [Task banner](#task-banner) · [Empty state](#empty-state)
  - [Shelf and shelf card](#shelf-and-shelf-card) · [Games page](#games-page) · [Game details](#game-details) · [Recent](#recent) · [Statistics](#statistics)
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
| Header-bar button, icon `video-display-symbolic`, action `win.big-picture` (`window.py`, `big_picture_btn`) | "Back to desktop", last on the rail (`rail.py`, `DESKTOP`) |
| Main menu, `openemux --big-picture`, Settings › System › "Start in Big Picture" (config `ui.big_picture.start`) | |

`OpenEmuxWindow.toggle_big_picture()` (`window.py`) adds the `big-picture` CSS class to the window, shows the `big-picture` child of `mode_stack`, goes fullscreen and calls `BigPictureShell.enter()`, which forces the color scheme, generates the stylesheet, borrows the desktop page stack and lands on the Shelf. Leaving reverses each step. A toast confirms both ways (`big_picture.toast.on`: "Big Picture on. Guide, F11 or “Back to desktop” leaves it.", `big_picture.toast.off`: "Back to the desktop"). Escape and B never leave the mode (`window.py` `_on_window_escape`).

While the mode is on, the game grid zoom is forced to `BIG_PICTURE_ZOOM` = the last of `ZOOM_LEVELS` (`core/library_view.py`: 2.0) and the view mode is Big Picture's own (`ui.big_picture.view_mode`, cartridges by default), without touching the desktop's saved values (`window.py` `display_settings_for`).

## Navigation model

The pad's meaning is resolved per context in `src/openemux/ui/navigation.py` (`_resolve_big_picture`). The contexts are `bp-shelf`, `bp-games`, `bp-pane`, `bp-rail`, `bp-page`, `bp-osk`, `bp-grid`, `bp-browser`, `bp-pause`, `bp-selection`, `bp-text` (`navigation.py` lines 40 to 56), plus the desktop's dialog and popover contexts.

| Pad (Xbox face) | Keyboard (`BP_KEYBOARD_GLYPHS`) | Everywhere | On the grid (`bp-grid`) |
|---|---|---|---|
| D-pad / left stick | Arrows | Move the focus | Move between cards |
| A (south) | Enter | Activate | Open the game's details page |
| A held | (Enter⏳ in the glyph table) | | Enter multi-select |
| B (east) | Esc | Back one level (`shell.handle_back`): splash, keyboard, the page's own back, pop, then the Library tab | Back to the Shelf |
| X (west) | Ctrl+D | The page's secondary action | Favorite |
| Y (north) | Alt+Enter | The page's other action (Order on the Shelf, Options on details) | Options |
| LB / RB | Tab / Shift+Tab | Tabs, from a tab's first page; a page's own sections (`shell.step_console`) | Console chips |
| LT / RT | Shift+arrows | Shift on the text keyboard | Range selection |
| View | Ctrl+F | Search (opens the on-screen keyboard) | |
| Menu (Start) | Menu key | Search's Done on the keyboard | Multi-select |
| Guide | F11 | Leave Big Picture; during a game, the pause menu | |

Rules the code keeps:

- Every focusable piece is a real `Gtk.Button` (or a box of them), so GTK's focus chain and `activate` work without special cases (`widgets.py` module docstring).
- The arrows on the grid and on the keyboard go through the pad's table, so the keyboard and the pad cannot drift apart (`navigation.py` around line 530).
- A choice is never a popover: it is a full page ([Chooser](#chooser)).
- Pushing a page lands focus with `page.focus_default()`; the page's `on_shown()` has the last word once the slide ends (`shell.py` `_watch_page`, `_on_page_shown`).
- The slide between pages follows `gtk-enable-animations` (`shell.py` `_sync_animations`).

## Sizes at TV distance

One number drives every size: `scale = (window height / 1080) × (Text size / 100)`, clamped to 0.6 to 2.2 and rounded to three decimals (`theme.py` `scale_for`, `MIN_SCALE`, `MAX_SCALE`). "Text size" is 80 to 150 %, step 10, default 100 (`core/config.py`, `MIN/MAX/DEFAULT_BIG_PICTURE_TEXT_SIZE`, `BIG_PICTURE_TEXT_SIZE_STEP`). A custom theme's font scale can only raise it, up to ×1.5 (`theme.py` `font_scale_factor`, `MAX_FONT_SCALE_FACTOR`). GTK CSS cannot multiply, so `shell.apply_scale()` regenerates the whole sheet and installs it at `STYLE_PROVIDER_PRIORITY_APPLICATION + 1` when the height, the setting or the theme changes. Every value is `px(name, scale) = max(1, round(SIZES[name] × scale))`.

Values at scale 1.0 (1080p), from `theme.py` `SIZES`. At 720p everything is ×0.667, at 2160p ×2.0.

| Role | Key | px | Used by |
|---|---|---|---|
| Safe inset | `safe_x` / `safe_y` | 96 / 54 | `.bp-safe` pads `54 48 0 48` (half of `safe_x` on the sides, no bottom) |
| Page title | `page_title` | 58, weight 700 | `.bp-page-title` ("Shelf", "Settings") |
| Title | `title` | 40, weight 700 | `.bp-title`, dialog `title-1` |
| Breadcrumb | `crumb` | 32, weight 700 (dim parts 500) | `.bp-crumb`, `.bp-crumb-dim` |
| Pane title | `pane_title` | 38, weight 700 | `.bp-pane-title` (game title, pause sheet) |
| Dialog heading | `dialog_heading` | 36, weight 700 | `.bp-dialog-heading`, alert titles |
| Shelf card name | `shelf_name` | 28, weight 700 | `.bp-shelf-name` |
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
| Rail label | `rail_label` | 15, weight 500 (700 current) | `.bp-tab-label` |
| Row height / padding | `row_height` / `row_padding` | 72 / 24 | `.bp-row` |
| List row | `list_row` | 92 | `.bp-list-row` (Recent, Import formats) |
| Button height | `button_height` | 68 | `.bp-button` |
| Search / accent button height | `search_h` | 70 (search min width `search_w` 510) | `.bp-search`, `.bp-accent-button`, `.bp-plain-button` |
| Chip height | `chip_h` | 56 | `.bp-chip`, `.bp-pill-button` |
| Play button | `play_h` | 78 | `.bp-play` |
| Icon button | `icon_button` | 66, round | `.bp-icon-button` |
| Segment | `segment` | 66 wide, 58 tall | `.bp-segment` |
| OSK key | `osk_key` | 60 square | `.bp-osk-key` |
| Hint bar | `hint_bar` | 64 | `.bp-hints` |
| Hint key cap | `key_height` | 36 | `.bp-key`, switch, stepper |
| Rail | `rail_width` / `rail_icon` / `rail_pill` / `logo` | 96 / 26 / 60 / 48 | `.bp-rail`, `.bp-tab` |
| Shelf card | `shelf_card_h` / `shelf_art` / `shelf_pad_x` / `shelf_gap` | 150 / 76 / 24 / 20 | `.bp-shelf-card` |
| Tile | `tile_width` × `tile_height` | 240 × 160 (wide tile 200 × 96) | `.bp-tile`, `.bp-tile.bp-wide` |
| Pause sheet | `pause_sheet_w`, `pause_thumb`, `pause_title` | 600 wide, thumbnail 96, title 30 | `.bp-pause-sheet`, `.bp-pause-thumb`, `.bp-pause-title` |
| Details | `details_side` / `cover_w` × `cover_h` | 520 / 480 × 600 | `.bp-details-side`, `.bp-details-cover` |
| Details card | `details_card_pad` / `details_stripe` / `details_console_icon`; 75% × 88% of the page (`CARD_WIDTH`, `CARD_HEIGHT`) | 48 / 6 / 32 | `.bp-details-card`, `.bp-details-stripe`, `.bp-details-console` |
| Save state | `state_thumb` | 160 wide, picture 120 tall | `.bp-state` |
| Banner | `banner_h` | 66 | `.bp-banner` |
| Splash art | `splash_art_h` | 400 min height | `.bp-splash-art` |
| Side panel | `side` | 560 | `.bp-side` |
| Radius | `radius` / `radius_small` | 18 / 12 | cards, rows; shelf card and Play use `radius + 6` = 24 |
| Gap | `gap` | 16 | paddings derived from it (`gap // 2`, `gap // 3`...) |
| Button icon / gap | `button_icon` / `button_gap` (`play_icon`, `pill_icon`, `search_icon` and their gaps) | 27 / 12 (Play 29 / 13, pill 22 / 10, search 25 / 11) | `.bp-button-content` inside `.bp-accent-button`, `.bp-plain-button`, `.bp-button`, `.bp-play`, `.bp-pill-button`, `.bp-search` |
| Row icon / gap | `row_icon` / `row_gap`, `row_trailing_icon` | 32 / 16, trailing 29 | `.bp-row-content > image`, `image.bp-row-trailing` (rows, file browser, Import formats) |
| Banner icon / gap | `banner_icon` / `banner_gap` | 27 / 13 | `.bp-banner-content` |
| Round icon | `round_icon`, `segment_icon` | 28 | `.bp-icon-button > image`, `.bp-segment > image` |
| Badge icon | `badge // 2`, `wide_badge - 4` | 36 | `image.bp-badge` |
| Cover placeholder | `cover_placeholder` | 96 | `.bp-cover-placeholder` |
| Focus mat | `focus_mat` | 9 | plate around art items, scroller gutter |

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
| `border`, `divider` | `#2B2B35`, `#2A2A33` | `danger` | `#FF8A80` |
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
- **Rail tab:** the button stays transparent, only its pill takes `focus_fill`.
- **Art items** (shelf card, grid card `.rom-card`): a plate of `focus_fill` drawn outside the item with `box-shadow: 0 0 0 9px` (`focus_mat`); the grid card also gets `focus_fill` behind it and radius 12.
- **Switch on a focused row:** track `focus_track` (white 28 %), checked track `on_focus`, checked knob `accent`. A focused number row's value gets `focus_wash` (white 22 %).
- **Scrollers** never draw a scrollbar in the mode, and `.bp-scroller` adds a `focus_mat` gutter inside the clip so the plate is never cut; `widgets.reveal_whole()` scrolls the plate into view as focus moves (issue 999).
- There is no scale-up on focus (no `transform` in the sheet): see [Gap BP-01](#gaps).
- Some widgets still show the desktop's keyboard focus ring instead of the fill (seen in the captures: the Cancel button of the confirmation dialog, the list view's column header, the targets on the controller drawing): see Gap BP-13.

![Shelf with the first card focused: the plate around the card](img/big-picture/shelf.webp)

## Components

### Shell
**For:** the root of the mode: rail on the left, then a column with the navigation stack and the hint bar. **Use when / not when:** one per window; pages are pushed on it, never shown in a dialog.
**Built from:** `Gtk.Box` `.bp-shell` holding `NavRail` and a `.bp-content` box with an `Adw.NavigationView` inside a `Gtk.Overlay` (the search keyboard slides up over it in a `Gtk.Revealer`, `SLIDE_UP`) and the `HintBar`; `src/openemux/ui/bigpicture/shell.py` (`BigPictureShell`). Background `bg`, text `text`.
**States:** active (mode on), inactive (stylesheet still installed, hints cleared); search open (keyboard sheet `.bp-sheet` over the page: `sheet` color, top border, top radius 24, padding `32 48`).

### Rail
**For:** the four tabs (Library, Recent, Import, Settings) and the way out. **Use when / not when:** only for top-level tabs; "Back to desktop" is an action drawn like a tab, never takes the pill, LB/RB skip it.
**Built from:** `Gtk.Box` `.bp-rail` of `TabButton` (`Gtk.Button` `.bp-tab` with a `.bp-tab-pill` box holding the icon and a `.bp-tab-label`); logo `.bp-rail-logo` (app icon, 48 px, 32 px under it); `src/openemux/ui/bigpicture/rail.py` (`NavRail`, `TabButton`). Rail min width 96, right border 1px `divider`, padding `54 8`. Icons: `view-grid-symbolic`, `document-open-recent-symbolic`, `folder-download-symbolic`, `emblem-system-symbolic`, `video-display-symbolic`. "Back to desktop" wraps to two lines, at most 11 characters wide (`DESKTOP_LABEL_CHARS`).
**States:** default (muted label, no pill fill); current `.bp-current` (pill `accent_soft`, icon `accent_on_soft`, label weight 700, color `text`); focus (pill `focus_fill`; on the current tab `focus_selected`). Hints: "Open" (or "Back to desktop" on the way out) and Tabs.
![Rail with "Back to desktop" focused](img/big-picture/rail-desktop.webp)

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
**For:** a console chip (walks with LB/RB), a filter chip with its count, or a period on [Statistics](#statistics). **Use when / not when:** switching scope or toggling a filter on the games page, or what a page counts.
**Built from:** `Chip` (`Gtk.Button` `.bp-chip`, `.bp-chip-icon` with a `PixelIcon` `.bp-chip-art` or glyph `.bp-chip-glyph`); `src/openemux/ui/bigpicture/widgets.py`, used in `games.py`. Height 56, pill radius, `surface2`, 22 px weight 500; icon 32, glyph 24, gap 10. The icon carries the soft pixel grid: at 1080p the 16 px art at 2x (issue 1257).
**States:** default; focus (`focus_fill`); current console `.bp-current` (inverted: `chip_current_bg` `#F3F3F6`, text `#17171C`; focused `focus_selected`); filter on `.bp-on` (`accent_soft` / `accent_on_soft`; focused `focus_selected`).
![Games page with a filter chip on and focused](img/big-picture/games-chips.webp)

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
- `.bp-icon-button` (`icon_button()`): round 66 px on `surface`, icon `round_icon` 28 (search, filters, favorite, options, rename, pause ✕); `.bp-on` turns the icon `star`. In the details card's button row they take Play's height on `surface2`.
- `.bp-pill-button`: outlined pill, height 56, 1px `accent_soft` border ("Search artwork…", "See all").
- `.bp-play`: Play / Continue, height 78, radius 24, `accent`, 26 px; focus `focus_accent`.
- `.bp-back-link`: "‹ Shelf", 18 px muted, no background; focusable (Gap BP-07). New ones use `back_link()` / `BigPage.add_back_link()` (`widgets.py`, issue 1274): top-left of the body, clicked only (`set_focusable(False)`), doing what B does there: "‹ Back to game details" on the Play together [Chooser](#chooser) and [pages](#play-together-pages).
- `.bp-search`: the Shelf's "Search all consoles" pill, 70 high, min 510 wide, `surface`.
**States:** default, focus (above), disabled (no rule of its own except `.bp-osk-key:disabled`, opacity 0.45, in `style.css`).
> **Gap BP-07.** The on-screen back link (`.bp-back-link` in `games.py`) is focusable, so A on them means "back". The Android app makes on-screen back arrows touch-only for exactly that reason (`Gamepad.kt` `touchOnly()`: "focused, they turned A into 'back' against the hint bar"). **Recommended:** take the back links out of the pad's focus chain (`set_focusable(False)`), keep them clickable.

### Task banner
**For:** a running background task (with progress), a newer release, or cores to download or update, over the Shelf and the games. **Use when / not when:** mirrors `win.tasks`, `win.update_banner` and the desktop's cores banner (`win.core_offers`, issue 1394); never for one-off messages (use a toast).
**Built from:** `TaskBanners` (`banners.py`) holding three `Banner` (`Gtk.Button` `.bp-banner`: icon, `.bp-banner-title`, `.bp-banner-detail` "· 19 of 133", chevron, `Gtk.ProgressBar`); `widgets.py`. Min height 66, radius 16, `surface` + border, progress `accent_bright`, bar height `max(4, gap // 3)`.
**States:** hidden (no task); indeterminate (no progress bar); determinate (bar shown); focus (`focus_fill`). A on the task banner asks to stop it (`shell.run_task_action`, a confirmation); A on the update banner does what the desktop banner's button does. The cores banner (icon `folder-download-symbolic` for a download, `software-update-available-symbolic` for an update, the button's word as its detail: "· Download", "· Update all") says on the Shelf what the desktop says over the library, and on the games page what it says for that scope; A runs the same download or update.
**Chip form (issue 1527):** on the games page the banners are chips in the header row, before Search (`TaskBanners(compact=True)` lays them side by side; `Banner(compact=True)` adds `.bp-banner-chip`): `chip_h` tall, pill radius, `surface2` with no border, the icon at `chip_glyph`, text at the chip's size and weight, no chevron, the title cut at `Banner.COMPACT_CHARS` with the whole text as the tooltip, and the progress a line `max(2, gap // 5)` high under the text. The cores offer reads "Cores · Update all" / "Cores · Update" / "Cores · Download" (`big_picture.banner.cores_chip`), the desktop's sentence its tooltip. Use the chip form only in a header row; the Shelf keeps the full banners.
![Shelf with a running task banner](img/big-picture/shelf-banner.webp)
![Shelf with the cores banner offering Update all](img/big-picture/shelf-cores-banner.webp)
![Games page with a task chip and the cores chip, the cores chip focused](img/big-picture/games-notices.webp)

### Empty state
**For:** a page or pane with nothing to show. **Built from:** `empty_state(icon, text)` (`.bp-empty` with an `.bp-empty-icon` tile 88 px on `surface2`, radius 18, icon 36 px, and a centered wrapped label); `widgets.py`. Used by Recent ("Nothing played yet"), the file browser ("Nothing to import here"), Settings ("Choose a setting on the left").
![Recent with nothing played](img/big-picture/recent-empty.webp)

### Shelf and shelf card
**For:** the Library tab's root: page heading "Shelf", "N consoles · M games", the search pill, "Import ROMs", the banners, "Consoles", then the cards. **Use when / not when:** one card per scope with games: All games first, Favorites, Trophy Case (while a game is mastered or completed, issue 1476), Hidden (while a game is hidden, issue 1459), the playlists, then each console; no card for Recently played (it has a tab).
**Built from:** `ShelfPage` and `ShelfCard` (`Gtk.Button` `.bp-shelf-card` + `bp-shelf-<console>` or `bp-shelf-all`; `.bp-shelf-art` with the console's pixel art (`PixelIcon`) or an icon, `.bp-shelf-eyebrow` short code, `.bp-shelf-name` up to two lines, `.bp-shelf-count`); `src/openemux/ui/bigpicture/shelf.py`. Grid of `COLUMNS` = 3, spacing `GRID_SPACING` = 24 (unscaled). Card min height 150, radius 24, padding `16 24`, art 76 (icon 38; the 32 px art at 2x with the soft pixel grid at 1080p), text white, eyebrow white 72 %, count white 78 %.
**States:** default (console color); focus (9 px `focus_fill` plate outside the card); refresh keeps the focused card. Hints: Open, Order (Y opens Settings › ROM folder), Search, Tabs.
![Shelf, first card focused](img/big-picture/shelf.webp)
![Shelf with Nintendo 3DS games, its card focused](img/big-picture/shelf-3ds.webp)
![Shelf with PlayStation 2 games, its card focused](img/big-picture/shelf-ps2.webp)
![Shelf with Nintendo Wii games, its card focused](img/big-picture/shelf-wii.webp)
![Shelf with Pokémon Mini games, its card focused](img/big-picture/shelf-pokemini.webp)
![Shelf with the Trophy Case card focused](img/big-picture/shelf-trophies.webp)
![The Trophy Case on the games page](img/big-picture/trophy-case.webp)
> **Gap BP-05.** Card text is hard-coded white (`color: #ffffff`, eyebrow and count `rgba(255,255,255,…)`) while Favorites and playlist cards have no console color and sit on `surface2`. Under a light custom theme `surface2` is the theme's `popover_bg`, so those cards get white text on a light background (no contrast floor is applied to them). **Recommended:** derive the card ink from the card's background (`readable_on`), as the palette already does for the other roles.

### Games page
**For:** the games of one scope across the whole width. **Use when / not when:** pushed from a shelf card; the grid itself is the desktop's page, borrowed.
**Built from:** `GamesPage` (`games.py`), two rows over the games (issue 1527). The header row (`.bp-games-header`, at least `icon_button` tall): back link "‹ Shelf", the title `.bp-title` (ellipsized), the count `.bp-page-subtitle`, the "Searching for …" note while a search is on, the filter chips in a horizontal `bp_scroller` that takes the remaining width (⋯ hides it and a spacer keeps the buttons right), the [task banners as chips](#task-banner), then Search and ⋯ `.bp-icon-button`. No eyebrow and no view heading: the current console chip and the current segment say both. The second row: the console chips in a horizontal `bp_scroller` (expands) with `Segments` at its right. Then `win.content_overlay` moved in (`attach_content`). Grid cards from zoom 2.0, grown to fill the width (issue 1000) but never so tall that fewer than two rows (`grid.BIG_PICTURE_ROWS`) fit in the page's scroller: `RomGrid._max_fit_card_width` caps them, drawing them under the zoom's size when the screen is short; `.rom-title` 22, `.rom-console` 18, `gridview` padding `16 0`. The games are in the order saved for the page on the desktop, "Most played" and "Highest rated" included; there is no control for it here (issue 1460).
**Focus:** Up from the top row of games lands on the view switch (`focus_above_grid`); Left walks the console chips; Up from them reaches the header row. LB/RB walk the console chips.
**States:** cartridges, covers, list views; focus on a card (`focus_fill` behind and a 9 px plate); search active (`.bp-pane-meta` label shows the query); filters on; multi-select (`bp-selection`: A toggles, X select all, Y remove, View share, B done); empty (the desktop's status pages, `statuspage` title 36, icon 72).
![Games, cartridge view, first card focused](img/big-picture/games-cartridges.webp)
![Games, cover view](img/big-picture/games-covers.webp)
![Games, list view](img/big-picture/games-list.webp)
![Games, multi-select](img/big-picture/games-selection.webp)

### Game details
**For:** one game, as a card over the page it came from: art, title, Continue, the save states, starting points, per-game settings. **Use when / not when:** A on a game in the grid, in Recent or in search; LB/RB walk the neighbouring games inside the card.
**Built from:** `GameDetailsPage` / `GameDetail` (`details.py`, issue 1535). The page stays a page of the navigation stack (so every [Chooser](#chooser), the [Text entry](#text-entry) and the confirmations open over it as before), with no crumb row. Under the card, `.bp-details-backdrop`: a `Gtk.Picture` of the still `shell.open_details` takes of the page it opens from (`snapshot_of`: `Gtk.WidgetPaintable` → `get_current_image()`), at `DETAILS_BACKDROP_OPACITY` 0.3 over the page background; a page not drawn yet gives no image and the card stands over the plain background. LB/RB and a return from a chooser keep the same image. The card, `.bp-details-card` (`surface`, 1px `border`, radius 24, a drop shadow), is laid out by `CardFrame` at 75% of the page's width and 88% of its height, never below its own minimum, never past the page. Along its top, `.bp-details-stripe` (6 px) in the console's colour (`core/big_picture_shelf.py`, `stripe_rules()` beside `shelf_rules()`; the accent for a console without one). Then two columns 48 apart inside 48 of padding: `.bp-details-side` (min 520) with `CoverFrame` (`.bp-details-cover` 480 × 600, radius 18, `surface2`) and a `.bp-pill-button` "Search artwork…", which does not scroll; and the info column in a vertical `bp_scroller`: the console's pixel icon (`console_mark`, `details_console_icon` 32) and `.bp-details-console` (its name in capitals, `eyebrow` size, muted), `.bp-pane-title` (two lines) and a rename icon button, `.bp-pane-meta` "Console · Core · played", `.bp-details-actions`: `.bp-play` Continue / Play, `.bp-plain-button` "Restart" (only with an automatic state: it starts fresh), the round ★ (`.bp-on` when a favorite) and ⋯ (the options sheet, `open_options`); then save states and starting points as horizontal rows of `StateTile` (`.bp-state`), then Rows: Play together (issue 1258: only where the context menu offers it; A opens a [Chooser](#chooser) with Host and Join, then the [Play together pages](#play-together-pages)), Status, Core, Shader, Graphics (issue 1530: a [Chooser](#chooser) listing "Find the best settings" first, "Stop the test" with its progress while one runs, then each setting with its value or "Console default (X)"; picking a setting opens its values, picking the test starts it and a toast says so, and its answer comes back as a chooser with "Apply to this game", "Apply to all … games" and "Cancel"; a game whose core has none offers another core with `shell.confirm`), Cartridge color, Playlists, Save history, Steam rows, Hide (a subtitle says what it does; "Unhide" on a hidden game, the card stays open either way), and the file path as a `.bp-note`.
**States:** Continue or Play (when an automatic state exists, and Restart beside it); favorite on (`.bp-on`, star color); no states (`.bp-pane-meta` empty line); no cover (placeholder icon `.bp-cover-placeholder`, 96 px at 1080p, `dim-label`); no backdrop (plain background). The art follows the games page's view (issue 1275): from the cartridge view, `CoverFrame` shows the cartridge as the shelf draws it (the console's shell in the game's color, with its label or blank), rendered by `cartridge_render.render_game_cartridge`; from the cover view, and for a console with no shell, the cover. Focus lands on Continue. Pad: A on the focused control, B closes the card (back to the same game in the grid; a click or tap on the dimmed page around it does the same), X favorite, Y options, LB/RB previous / next game. Hints: Continue/Play (Confirm on any other control), Close, Favorite, Options, "Previous / next game".
![The details card from the cartridge view, Continue focused](img/big-picture/details.webp)
![The details card from the cover view](img/big-picture/details-cover.webp)
![The card's save states, a slot focused](img/big-picture/details-card-states.webp)
![A hidden game, its Unhide row focused](img/big-picture/details-hidden.webp)
![A game that plays together: its Play together row focused](img/big-picture/details-play-together.webp)
![The Graphics list: the test first, then each setting](img/big-picture/graphics.webp)
> **Gap BP-03.** Two sources for one size: the state tile's picture is sized from `STATE_THUMBNAIL` = 72 × scale in Python (`details.py`) while the stylesheet asks `.bp-state picture` for 120 px min height and `.bp-state` for 160 wide (`state_thumb`); `SIZES["state_tile"]` = 150 is defined and never used; `COVER_SIZE` repeats `cover_w`/`cover_h`; the splash's `ART_SIZE` (420 × 420) sits next to `splash_art_h` = 400. **Recommended:** read every size from `theme.SIZES` through `theme.px()` and delete the unused key.

### Recent
**For:** the last 12 games played (`RECENT_LIMIT`), newest first. **Built from:** `RecentPage` / `RecentRow` (`recent.py`): `.bp-row .bp-list-row` (min 92) with a 128 × 96 picture (the last state's screenshot, else the cover), `.bp-row-title`, `.bp-row-subtitle` "Console · played 2 h ago", chevron. Above them, once a play session was recorded (of a game that is not hidden), a "Statistics" `Row` with its icon opens [Statistics](#statistics); the page still opens on the first game.
**States:** list; empty (`empty_state`, "Nothing played yet", focus goes to the rail, or to "Statistics" when it is there); focus (`focus_fill`). Hints: Details ("Open" on "Statistics"), Tabs.
![Recent with the Statistics row on top](img/big-picture/recent.webp)

### Statistics
**For:** play time this week, month or year: the desktop's [Statistics page](desktop.md#statistics-page) for the couch (issue 1458). **Use when / not when:** opened from Recent, B goes back; it is not a rail tab.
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

**Library backup (issue 1461):** System's "Library Backup" group has the desktop's rows and runs the desktop's flow (`win.library_backup`): the same dialogs drawn as `.bp-dialog`, the [file browser](#file-browser) in place of the system picker, a toast when the work starts, since the [task banner](#task-banner) is on the Shelf.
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

The rows are the [Row](#row) of Settings (`.bp-pause-rows`, transparent until focused, radius 16), in this order: Continue (`bp-primary`, focused on open), Save and Load (subtitle "Slot 0 · empty" / "in use"), the slot slider (`SlotScale`, trough `raised`, highlight `accent`, white 36 px knob; Left/Right step it), See all, Screenshot, Fast forward, Slow motion, Audio, Starting point, Graphics, Restart (asks first), RetroArch menu, Quit (`bp-danger`, asks first). A verb that acts at once has no ›; See all and Graphics open a page and keep it. Graphics (issue 1530; hidden in a game played together and for a core without settings): heading, lead "Saved for this game. A changes the value.", a `ROW_CHOICE` per setting (A steps to the next value, saved as the game's own; a live one reaches the game at once, the others say "After a restart"), then the `ROW_ACTION` "Restart and continue" once something changed (saves the moment, relaunches, loads it); B back to the rows.

**States:** default; row on (`.bp-on`: `accent_soft`, title and icon `accent_on_soft`; focused `focus_selected`), for Fast forward, Slow motion and Audio; hardcore (Fast forward, Slow motion and Starting point insensitive); no picture (no backdrop, no thumbnail); focus (`focus_fill`, Continue `focus_accent`). **Hints:** Select, Continue (B), Continue (Guide), plus Slot (LB/RB) while Save, Load or the slider has the focus; on See all and Graphics, B is Back. They come from `PauseMenuWindow.hints()` through the navigator, which `shell.set_hints()` forwards to the sheet while the menu is open, and are redrawn on every focus move. Fallback: if the window is not active within 2 s (`ACTIVATION_TIMEOUT_MS`), RetroArch's own menu opens.
![The pause menu: the side sheet over the game's blurred picture](img/big-picture/pause.webp)
![The pause menu with RetroAchievements hardcore on](img/big-picture/pause-hardcore.webp)

## Relation to the Android gamepad layout

Issue 957 made Big Picture follow the Android app's gamepad layout element by element ([docs/BIG_PICTURE.md](../BIG_PICTURE.md)). Current state, read from `pkg/android/openemux/src/main/java/com/openemux/mobile/ui/` in the Android repository.

**Shared (same values or same model):**

- Palette: accent `#7C3AED`, focus fill `#3B2A6B` (dark soft), accent focus `#5B21B6`, selected `#4E3A8C` (Android `Theme.kt` `FocusTones`; desktop `theme.py`).
- Focus model (issue 951): the background takes the focus tone, nothing drawn around it; art items get a plate. Android `FocusMat` = 6 dp, desktop `focus_mat` = 9 px at 1080p (the 720p captures × 1.5).
- Console card colors and short names (`core/big_picture_shelf.py` copied from `Console.kt`; Arcade and Dreamcast are desktop additions).
- Four tabs in the same order: Library, Recent, Import, Settings (Android `AppNav.kt` `TAB_ITEMS`), as a rail with a pill on the current tab.
- Hint bar centered at the bottom with the confirm key filled in `accent_bright` (Android `PadBadge`, desktop `.bp-key.bp-confirm`); faces follow the pad family.
- Recent limit 12 (`ShelfLayout.kt` `RECENT_LIMIT`, desktop `play_history.RECENT_LIMIT`).
- Buttons: A confirms, B backs one level, X favorite, Y options/share, shoulders walk tabs or chips.

**Different:**

| Topic | Android | Desktop Big Picture |
|---|---|---|
| When it applies | Automatic: `InputMode.padLayout` when a controller is connected or the "Controller layout" setting says always; the focus look and hint bar show only in gamepad mode | An explicit mode entered with F11, Guide, a button or a setting; the hint bar always shows (keyboard glyphs without a pad) |
| Theme | Follows light and dark (`FocusTones.SoftLight` `#E4D9FD`, `OnLight` `#D3C2FB`) | Forced dark under System, Light and Dark; light only under a custom light theme |
| Focus scale | `gamepadFocus(scale = …)` grows the item in 120 ms | No scale-up (Gap BP-01) |
| Sizing | Density-independent dp with fixed values (`HintBarHeight` 40 dp, hint label 12 sp, badge 22 dp, `PadTarget` 44 dp) | One scale factor from window height and "Text size" (hint bar 64 px, hint 22 px, keycap 36 px at 1080p) |
| Shelf | 2 columns on phones, 3 on an expanded tablet (`WindowLayout.kt` `shelfSpecOf`), cards 104 or 148 dp, a Continue row on the shelf | Always 3 columns (`COLUMNS`), cards 150 px; no Continue row (Recent is the tab) |
| Rail | 80 dp, 88 dp on a wide tablet (`RailWidth`), custom icons (Cart, Clock, Download, Sliders), no exit entry | 96 px, freedesktop symbolic icons, logo on top, "Back to desktop" last |
| Back affordances | On-screen back arrows are `touchOnly()` | Back links are focusable (Gap BP-07) |
| PlayStation faces | Drawn vectors (`PadGlyph`) | Unicode text (Gap BP-10) |
| Pause menu | Tile grid of 5 columns (4 upright) (`game/TileGrid.kt`), with skins, shader and screens tiles | A side sheet of rows over the game's blurred picture; no skins, shader or screens rows |
| Clock | Not in the hint bar | Right end of the hint bar (issue 977) |
| Game details | `DetailScreen.kt` with tabs (`GameDetailTabs.kt`) | One page, two columns, no tabs |

**Recommendation (to record, not decided here):** keep the shared tokens in one place both sides read (the palette, focus tones, shelf colors and the button vocabulary are copied by hand today, with comments pointing at the other file). Decide explicitly, per row of the table above, whether the difference is intended (a TV versus a phone) or drift; the likely drift candidates are the focus scale, the back-link focusability, the PlayStation glyphs and the light theme. Record the decisions back in docs/BIG_PICTURE.md so issue 957's "element by element" claim stays checkable.

## Gaps

> **Gap BP-01.** The focus block's comment says art items "sit on a plate of the tone and grow a little" (`theme.py`, focus section), but no rule scales anything; Android scales focused items (`Gamepad.kt` `gamepadFocus`, `scale`, 120 ms). **Recommended:** either add a `transform: scale()` on focused art items (GTK 4 CSS supports it) or fix the comment.

> **Gap BP-02.** Many sizes are fixed pixels in Python and do not follow the scale: box spacings everywhere (`spacing=24` in `BigPage`, 28 in the hint bar, 10 in the OSK grid, 48 between the details columns), `GRID_SPACING` = 24 on the Shelf, the Settings left column `set_size_request(560, -1)`, the splash art 420 × 420, Recent thumbnails 128 × 96, the Import format icon 40, the spinner 32. At 720p or with Text size 150 % they keep their 1080p value while the text around them scales. **Recommended:** route them through `theme.px()` or move them into the generated stylesheet (`border-spacing`, `min-width`).

> **Gap BP-03.** Duplicate or unused size sources (state tile, cover, splash art, `state_tile`), see [Game details](#game-details).


> **Gap BP-05.** White text on theme-colored Favorites and playlist cards, see [Shelf and shelf card](#shelf-and-shelf-card).

> **Gap BP-06.** docs/BIG_PICTURE.md is behind the code: it says the palette is dark "always, whatever the desktop's theme" while a light custom theme now forces light (`shell.py` `_force_dark`); its Settings list misses the Accounts group (Achievements, ScreenScraper) and Game info. **Recommended:** update docs/BIG_PICTURE.md in the PR that changes the behavior, as the test book rule already asks for behavior.

> **Gap BP-07.** Focusable back links, see [Buttons](#buttons).

> **Gap BP-08.** Desktop classes inside the mode, see [Input settings](#input-settings).

> **Gap BP-09.** Glyph action names remapped at hint time, see [Hint bar](#hint-bar).

> **Gap BP-10.** PlayStation faces depend on font coverage, see [Hint bar](#hint-bar).

> **Gap BP-11.** Focus styles are listed class by class in one selector list (`theme.py`): a new focusable class gets no focus look until it is added there (18 selectors today; `.bp-shelf-card` and the grid card have rules of their own). **Recommended:** a single `.bp-focusable` class every focusable Big Picture widget carries, styled once.

> **Gap BP-12.** Recent's hints omit Back, see [Hint bar](#hint-bar).

> **Gap BP-13.** The desktop focus ring leaks into the mode: the confirmation dialog's Cancel button, the list view's column header and the controller drawing's targets show the desktop's keyboard focus ring (accent outline) rather than the Big Picture fill, because they are not in the focus selector list (`theme.py`). **Recommended:** the single focus class of BP-11, carried by those widgets too.

> **Gap BP-14.** At Text size 150 % the Shelf header's subtitle is cut ("145 ga…"): the header row does not wrap or give the subtitle room as the scale grows. **Recommended:** let the header wrap under the title at large scales, and check every page at 150 % when a header changes.
