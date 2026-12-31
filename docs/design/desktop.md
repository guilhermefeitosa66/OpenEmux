# Desktop layout

This page is the lookbook of the desktop layout: the libadwaita window people use with a mouse and keyboard (Big Picture, the TV layout in the same window, has its own page).
Every entry says what a component is for, what it is built from (widget, CSS classes, file) and which states it has, with values read from the code.
The rule behind all of it is the first rule of the [lookbook](LOOKBOOK.md#the-rules): prefer a stock Adwaita widget or style class over custom code or CSS.
Colors, spacing, radii and type sizes are tokens: they live in [foundations.md](foundations.md) and are only referenced here.
Where the code breaks its own rule, a gap (`D-NN`) says what and recommends a fix; the gaps describe, they do not change the app.

## Contents

- [Structure](#structure): window, split view, sidebar, header bars, primary menu, search bar, banners, toasts, tip bar, log panel, selection bar
- [Library](#library): view modes, card sizes and zoom, ROM card, overlays and badges, cartridge grid, Table, grouped pages, selection, drag and drop, capture pages, Statistics
- [Menus](#menus): context menus, view-mode menu, import menu
- [Game details](#game-details): the details dialog, the achievements list
- [Dialogs](#dialogs): alert dialogs, import flow, artwork, share, netplay, Graphics, the in-game bar, quick controller setup, cheats, setup import, bulk metadata, cartridge color, smart playlist, bug report, about, shortcuts
- [Settings](#settings): the preferences dialog, its pages and row types, adding a setting
- [Themes](#themes): theme picker, ready-made theme cards, wallpaper rows, theme editor and preview, what a user theme may change
- [Onboarding](#onboarding): first boot window, welcome tour
- [Empty states](#empty-states)
- [Keyboard and gamepad focus](#keyboard-and-gamepad-focus)
- [Gaps](#gaps)

---

## Structure

### Main window
**For:** the one window of the app, holding the desktop layout and Big Picture side by side. **Use when / not when:** every screen of the desktop layout lives inside it; a task that needs its own window is an `Adw.Dialog` over it, not a new top-level window (the only other top-level window is the first boot window).
**Built from:** `Adw.ApplicationWindow` → `Gtk.Overlay` (theme cross-fade) → `Adw.ToastOverlay` → `Gtk.Stack` (`mode_stack`, pages `desktop` and Big Picture) → `Adw.NavigationSplitView`, `src/openemux/ui/window.py` (`OpenEmuxWindow.__init__`, lines 358-409). Opens maximized; minimum size `set_size_request(360, 420)` (line 209). Window classes: `.animated` while the desktop enables animations, `.keynav-active` while steering by keyboard or gamepad, `.big-picture` in Big Picture.
**States:**
- Wide (over 550sp): sidebar and content side by side.
- Narrow (`Adw.Breakpoint` `max-width: 550sp`, line 395): the split view collapses into one pane with back navigation, and the Controller settings, Big Picture and theme buttons leave the content header (issue 1044).

> **Gap D-19.** The window does not fit its own minimum width. It asks for 360 × 420 (`set_size_request`, `window.py` line 209), but on a 360 px wide screen the maximized window is laid out wider than the screen: the content header (back, refresh, download, view and picture buttons beside the console title) and the second grid column are cut on the right, and the Preferences dialog overflows too (seen in the lookbook captures and in the UX review trial of PR 1240). At 520 px the header is also cut. **Recommended:** measure the header's and the dialogs' minimum widths at 360 px, move header buttons into a menu below the narrow breakpoint, and add a devbox check at `RES=360x800` to the UI review.

![The main window in the Cartridge Grid, dark theme](img/desktop/window-overview.webp)
![The window collapsed below 550sp (captured on a 520 px wide screen: see Gap D-19)](img/desktop/window-narrow.webp)

### Split view and console sidebar
**For:** choosing where you are in the library: All, Recently played, Statistics, Favorites, Trophy Case, Save States, Screenshots, Hidden, playlists and one row per console with games. **Use when / not when:** a new place in the library is a sidebar row (a scope), not a tab or a header button.
**Built from:** `Adw.NavigationSplitView` with sidebar width 260-360 px at fraction 0.28 (`DEFAULT_SIDEBAR_WIDTHS`, `DEFAULT_SIDEBAR_FRACTION`, `window.py` lines 162-163); a custom theme with `sidebar_width` sets min `min(width, 200)`, max `width`, fraction 0.4 (lines 166-167, 1321-1327). The sidebar page is an `Adw.NavigationPage` → `Adw.ToolbarView` with an `Adw.HeaderBar` (title "Library", primary menu at the end), a `Gtk.ListBox` with `.navigation-sidebar`, and a footer `Adw.Bin` with two flat buttons: "Import ROMs" (`Adw.ButtonContent`) and "New playlist" (`Adw.SplitButton` whose arrow offers "New smart playlist…"), `src/openemux/ui/console_sidebar.py` (`ConsoleSidebar._build`, `_append_row`). The page carries `.console-sidebar-pane` (what a theme's sidebar picture paints).
A row: `Gtk.ListBoxRow` → box with margins 10/16 px, spacing 12: console icon (`console_icons.console_icon`), name (ellipsized), a hidden `dialog-warning-symbolic` with `.warning` for missing BIOS, and on non-virtual rows a flat `view-more-symbolic` button with `.sidebar-menu-button`.
Virtual rows appear only when they have content, or while the user stands on them: Favorites once something is favorited, Recently played once something was launched, Statistics once a play session was recorded (of a game that is not hidden), Trophy Case once a game is mastered or completed, Save States and Screenshots once a capture exists, Hidden once a game is hidden (`_wants_favorites_row`, `_wants_recent_row`, `StatisticsPage.wants_row`, `_wants_trophies_row`, `_wants_capture_row`, `HiddenGames.wants_row`).
**States:**
- Selected: Adwaita's `.navigation-sidebar` selection.
- Hover: the "⋯" button fades in (`set_opacity(1)`, `set_can_target(True)`), out on leave (`_show_menu_button`, `_hide_menu_button`).
- Focus (keyboard / gamepad): `.keynav-active .navigation-sidebar > row:focus` draws a 2 px `@accent_bg_color` outline at offset -2 px (`style.css` 572-578).
- Warning: the BIOS icon shows with the missing file names as tooltip (`set_bios_warning`).
- Dragging a console row to reorder: the row gets `.console-row-dragging` (opacity 0.45), the drop line is `.console-drop-above` / `.console-drop-below`, an inset 2 px accent box-shadow so the row keeps its height (`style.css` 50-63).
- Dropping files: the whole sidebar toolbar is a drop target with console detection (`import_flow.install_drop_target(toolbar, detect=True)`); it gets `.rom-drop-active` (accent tint 0.12, 2 px dashed accent outline at -8 px, radius 12 px, `style.css` 411-416).

> **Gap D-18.** The row's "⋯" button appears on pointer hover only (an `Gtk.EventControllerMotion`); keyboard or gamepad focus on the row never reveals it, while a ROM card shows its menu button on focus too (`RomItem.set_focus_visual`). **Recommended:** reveal the row button on `:focus-within` as well, or drop it and rely on the context menu key, so both surfaces behave the same.

### Header bars
**For:** the actions that belong to the window and the page in view. **Use when / not when:** a primary action of the whole library goes here; an action on selected games goes in the selection bar; an action on one game goes in its context menu or Game details.
**Built from:** `Adw.HeaderBar` inside each pane's `Adw.ToolbarView`, `window.py` `_build_content` (line 1052). Content header, start side: Reload visible page (`view-refresh-symbolic`), Import (`Adw.SplitButton`, `folder-download-symbolic`, arrow menu "More Import Options"), Sync covers (`emblem-photos-symbolic`). Title: `Adw.WindowTitle` (scope name, game count as subtitle). End side, packed from the window controls inward by frequency of use (issue 1044): Settings (`preferences-system-symbolic`), View mode (`Gtk.MenuButton`), Search (`Gtk.ToggleButton`), Light/Dark toggle, Big Picture (`video-display-symbolic`), Controller settings for this console (`input-gaming-symbolic`, only on a console page; opens the [quick controller setup](#quick-controller-setup)). Every icon-only button has a tooltip.
**States:**
- Narrow: Controller settings, Big Picture and the theme toggle hidden (breakpoint setters, `window.py` 395-409).
- Theme toggle: the icon shows what a click gives (sun while dark, moon while light), and follows `Adw.StyleManager` `notify::dark` (`_build_theme_button`).
- Themed: `headerbar` min-height follows a custom theme's density (`theme_css._shape_rules`, 47 px × factor).

### Primary menu
**For:** entries about the app itself. **Use when / not when:** app-level only; receiving games lives in the Import button's menu, not here.
**Built from:** `Gtk.MenuButton` with `open-menu-symbolic`, `set_primary(True)`, tooltip "Main Menu", a `Gio.Menu` with one section: Big Picture, Settings, Keyboard Shortcuts, Welcome, Report a Bug…, About OpenEmux (`window.py` `_build_primary_menu`, line 2088). Packed in the sidebar header. The gamepad's Select button opens it.
**States:** default `Gtk.PopoverMenu` states only.

![Primary menu open](img/desktop/primary-menu.webp)

### Search bar
**For:** filtering the page in view by name; on a console page it offers the whole library with the query kept. **Use when / not when:** search is a mode revealed on demand (HIG), never a permanent field.
**Built from:** `Gtk.SearchBar` (key capture on the window) holding a `Gtk.SearchEntry` and a flat "Search everywhere" button, as a second top bar of the content toolbar; its mode is bound both ways to the header's Search toggle (`window.py` 1139-1168). Ctrl+F toggles it; Enter launches the single match or lands on the first (issue 906); Escape closes it and clears the query.
**States:**
- No match: `self.search_empty`, an `Adw.StatusPage` (`system-search-symbolic`) laid over the page, with two pill buttons, "Clear search" and (on a console page) "Search everywhere" as `.suggested-action` (lines 1202-1221).

![Search with no match](img/desktop/search-no-match.webp)

### Banners
**For:** something still true or still running: a scan, a cover sync, an import, a game being started or played, an available update, covers to fetch after the first scan, assets that failed to download, cores missing or outdated. **Use when / not when:** use a banner for an ongoing state with at most one action; a one-off event is a toast; a decision is an alert dialog.
**Built from:** five `Adw.Banner`s stacked as top bars of the content toolbar (`window.py`, `_build_content`):
- the progress banner, driven by `TaskRegistry` (`src/openemux/ui/task_banner.py`): shows the first running task and counts the rest, with "Cancel" (or a task's own label such as "Stop") only while the task can be interrupted; also shows the drop hint "Drop the files here to import them" during a file drag;
- the update banner ("OpenEmux {version} is available", button "Download");
- the covers banner ("Fetch covers for {count} games?", button "Fetch covers", issue 909);
- the assets banner (cores and shaders not downloaded, button "Retry", issue 909);
- the cores banner (`src/openemux/ui/core_offers_ui.py`, issue 1394), about the scope on screen: on a console page "No core for {console} yet" (button "Download", every buildbot core of that console) or "Newer builds of {count} {console} cores are available" (button "Update", that console's cores); on every other view "{count} consoles have games but no core" / "{console} has games but no core" (button "Download") or "Newer builds of {count} cores are available" (button "Update all"). A download comes before an update. It stays hidden while a job writes the core folder (the progress banner speaks then), while the assets banner is up, before the start-up check answered, offline and in Flatpak.
Elsewhere: `Adw.Banner` in Preferences > Input while a game runs, in Cheats while hardcore mode is on, and in the save history page.
**States:** revealed / hidden (`set_revealed`); with or without button.

![Progress banner during a cover sync, with Cancel](img/desktop/task-banner.webp)

![Cores banner on a console page with no core](img/desktop/cores-banner.webp)

> **Gap D-04.** The update, covers and assets banners are independent (only the cores banner defers, to the progress and assets banners), so two or more can be revealed at the same time (for example the update and the covers offers), and nothing decides their order beyond pack order, while [patterns.md](patterns.md#telling-the-user-something) treats the banner as one surface. **Recommended:** write down a precedence (progress first, then one notice at a time) and route the three notice banners through one owner like `TaskRegistry`.

### BIOS banner
**For:** telling the user, on a console page, that its core needs system files the BIOS folder lacks (issue 911), one step from the fix.
**Built from:** a hand-built `Gtk.Box` with `.bios-banner` (warning tint `alpha(@warning_bg_color, 0.18)`, bottom border, padding 8/14 px, `style.css` 596-600) prepended to the page: `dialog-warning-symbolic` with `.warning`, a wrapping label naming the files, "Import BIOS" as `.suggested-action`, and a flat close button (`library_pages.py` `_build_bios_banner`, line 338).
**States:** shown; dismissed for the session (comes back after an import or a core change if files are still missing).

![BIOS banner over a console page](img/desktop/bios-banner.webp)

> **Gap D-03.** The BIOS notice is a custom box styled to look like a banner, while [patterns.md](patterns.md#telling-the-user-something) names `Adw.Banner` for "something still true". **Recommended:** use an `Adw.Banner` (title + "Import BIOS" button) per console page, or record in this entry why a dismiss button and a warning tint need the custom box.

### Toasts
**For:** something that happened and needs no answer ("Added to favorites", "Scan already running", "Cover saved"). **Use when / not when:** never for errors that need a decision (alert dialog) or for ongoing work (banner).
**Built from:** `Adw.Toast` on the window's `Adw.ToastOverlay`, through `OpenEmuxWindow._toast(text, timeout=3)` and `add_toast` (`window.py` 2601-2606); 33 `Adw.Toast(` call sites in `src/openemux/ui/`. Default timeout 3 s; longer ones are passed explicitly (6 s for a failed delete, 10 s for recovered save states). Game details has its own `Adw.ToastOverlay` so its toasts show over the dialog. While an AI agent's call runs, toasts are collected and announced once (`add_toast`, issue 1031).
**States:** with or without a button (Undo on bulk metadata and save-history restores).

![A toast at the bottom of the window](img/desktop/toast.webp)

### Tip bar and key hints
**For:** a quiet rotating tip on the left, and the input hints for the current context on the right (keyboard names or the gamepad's letters). **Use when / not when:** not for anything that needs acting on (banners own that), and never a modal "tip of the day" ([patterns.md, First-run and onboarding hints](patterns.md#first-run-and-onboarding-hints)).
**Built from:** `Gtk.CenterBox` with `.tip-bar` (`@headerbar_bg_color`, top border `@headerbar_shade_color`, padding 4/12 px, min-height 30 px, `style.css` 358-363), the last bottom bar of the content toolbar (`window.py` `_build_tip_bar`, line 1926). Start: the bulb, a `Gtk.Image` of `openemux-tip-symbolic` (`TIP_ICON`, `src/openemux/core/tips.py` line 24; OpenEmux's own drawing, since Adwaita ships no bulb) with `.dim-label .tip-bar-icon`, then the tip with `.caption .dim-label`, ellipsized, then "Show me" on a tip that names a place: a flat `Gtk.Button` with `.caption .tip-action` (`@accent_color` text, padding 2/8 px). End: up to 8 hint slots (`MAX_INPUT_HINTS`) of a key label with `.caption .hint-key` (keycap: `alpha(@window_fg_color, 0.08)` fill, 1 px border, radius 5 px) and a `.caption .dim-label` text, a vertical separator, and the flat "Log" toggle with an error-count `.log-badge`. Hints come from `NavigationController.refresh_hints` (`navigation.py` line 1133) per context: grid, sidebar, dialog/popover, grid selection.
**The tips** (issue 1299): `TIPS` in `core/tips.py`, one short line each (at most 70 characters in every locale), naming each control the way the UI labels it. A tip may carry:
- an **action**, opened by "Show me": a Settings place (`preferences.PLACES`), a tab of Game details, or a game's context menu. Game actions use the focused game, else the page's first game (`NavigationController.focus_game`). Key combinations and visible buttons stay plain text.
- a **condition** (`tips.CONDITIONS`): "has games" (on the page in view, the games "Show me" acts on), "covers missing", "no Web API key", "Steam available", "Cartridge view". Asked only when the tip comes up, never in the background; a tip that does not apply is skipped.

The key tips are worded for the shipped bindings, which hold no hotkey modifier: "Press F2 in a game to save your state" (`Tip.direct`); with a modifier bound, "Hold {hotkey} and press F2 …".
`TipDeck` walks a shuffled list: every applicable tip shows once before any repeats, and a new round never opens with the tip on screen. A tip rotates every 15 s.
**States:**
- Mouse: hints hidden, tip shown.
- Keyboard: "Enter Open", "Esc Back", "Menu Options", "Ctrl+D Favorite", "Tab Switch pane" on the grid. "Show me" takes the focus like the "Log" toggle (Tab, or Down from the last row of games with the D-pad).
- Gamepad: the pad's own letters (`controller_glyphs`), never ⓐ-style glyphs.
- A tip with an action: "Show me" after it; the tip ellipsizes before "Show me" and the hints do.
- Tips off (Settings): the tip side hides, the bar keeps its height.
- Big Picture: no tips. Its "Show tips" switch controls the desktop bar, and its subtitle says so.

![Tip bar with keyboard hints while steering by keyboard](img/desktop/tip-bar-keynav.webp)

![A tip that names a place, with "Show me"](img/desktop/tip-bar-show-me.webp)

> **Gap D-06.** The keyboard hints are hard-coded English strings ("Enter", "Esc", "Menu", "Ctrl+D", "Tab", `navigation.py` 1190-1204), not translated and not spelled for macOS, where the accelerators use Command (`platform_accel`). **Recommended:** build the key names from the accelerators (`Gtk.accelerator_get_label`) so they follow the locale and the platform.

### Log panel
**For:** showing the live log and starting a bug report, for people who are not developers.
**Built from:** `LogPanel` (`src/openemux/ui/log_panel.py`, line 71): a `Gtk.Revealer` (slide up) above the tip bar, height `PANEL_HEIGHT` 280 px, with `.log-panel` (header-bar colors, top border, padding 10/14/12 px). Inside: a `.heading` title, a `.caption .log-live` "live" label (`@success_color`), "Report a Bug…" as `.suggested-action`, a flat close button, a `.log-notice` box (accent tint 0.12, radius 8 px, 0.9em), and a `Gtk.TextView` `.log-view` (0.85em) in a `.log-scroll` (radius 8 px, 1 px border).
**States:** hidden / revealed (the tip bar's Log toggle, persisted as `show_log_panel`); error badge on the toggle (`.log-badge`, `@error_bg_color`, radius 9 px, 0.8em bold).

![Log panel open](img/desktop/log-panel.webp)

### Selection bar
**For:** actions on several selected games at once. **Use when / not when:** only while a selection exists; it belongs to the page's selection, not to the window, so it is not in the header.
**Built from:** a `Gtk.Revealer` bottom bar holding a `.toolbar` box (spacing 12, margins 6/12): a `.heading` count ("{count} selected"), then one button per action, each an `Adw.ButtonContent` (symbolic icon beside its label, `can-shrink`) on a `.raised` button (a toolbar draws icon-and-label buttons flat): "Select all" (`edit-select-all-symbolic`), "Sync covers" (`folder-download-symbolic`, the glyph of Preferences' "Sync covers" row), "Edit" (`document-edit-symbolic`, bulk metadata), "Share" (`openemux-share-symbolic`, tooltip "Share Nearby") and "Delete" (`user-trash-symbolic`, `.destructive-action`); last a flat `window-close-symbolic` "Clear selection" (`window.py` `_build_selection_bar` and `_selection_button`, line 2073). The icon names are constants in `icons.py`; every label and tooltip is registered with `_translatable`.
**States:** revealed while at least one game is selected; the count ellipsizes first, then the labels; below the 550sp breakpoint (collapsed window) the buttons keep only their icons and the tooltip names each one (issue 1568).

![Rubber-band selection with the selection bar](img/desktop/selection.webp)

![The selection bar in a narrow window: icons only](img/desktop/selection-narrow.webp)

---

## Library

### View modes
**For:** three ways to lay out the same games. **Use when / not when:** a layout is chosen per page or globally from the View mode menu, never a separate page.
**Built from:** `VIEW_MODES = ("cover", "cartridge", "list")`, default `cartridge` (`src/openemux/core/library_view.py` lines 16-28), labeled "Cover Grid", "Cartridge Grid" and "Table". Grids are one `RomGrid(Gtk.GridView)` with `.rom-grid` (no background, `style.css` 87-89; item wrapper padding and margin 0, lines 96-101), `src/openemux/ui/grid.py` line 134. The header icon is `view-grid-symbolic` for both grids and `view-list-symbolic` for the Table (`VIEW_MODE_ICONS`).
**States:** each page either follows the global layout or carries its own ("Use the global layout" in the menu).

### Card sizes and zoom
**For:** keeping each card the shape of the art it holds. **Use when / not when:** derive sizes from these functions; never hard-code a card size in a widget.
**Built from:** `src/openemux/ui/card_layout.py`: base artwork width `FIXED_ITEM_WIDTH` 200 px, height from the console's box aspect (`CONSOLE_COVER_ASPECTS`, for example FC 0.73, SFC 1.41, GBA 1.00, MD 0.70, N64 1.37; default 1.0); pages that mix consoles fit every card in `UNIFORM_SLOT_SIZE` (200 × 175); caption height 44 px, plus 18 px for the console line on mixed pages (`card_size_for`). Gap between cards `GRID_SPACING` 24 px, page margin `GRID_MARGIN` 28 px; Table rows `LIST_ROW_SPACING` 4 px, `LIST_MARGIN` 12 px, thumbnail 64 px high and at most 96 px wide, min row width 320 px (`library_view.py` 36-41). Zoom levels `ZOOM_LEVELS = (0.5, 0.75, 1.0, 1.25, 1.5, 2.0)`, default 1.0; spacing never scales under 8 px (`MIN_SCALED_SPACING`). A theme's `grid_gap` and `card_scale` are read by the widgets (`theme_css.layout_metrics`).
**States:** zoom changed by the -/+ stepper in the View mode menu (`.zoom-controls`, padding 4/8 px, min-width 180 px), Ctrl +/-/0, Ctrl + wheel, and pinch.

### ROM card
**For:** one game in a grid: its art, title and the state badges. **Use when / not when:** every list of games on the desktop uses this card (grids and Table rows are the same `RomItem`); do not build a second game tile.
**Built from:** `RomItem(Gtk.Box)` with `.rom-card` (radius 10 px, padding 8 px, `style.css` 5-8), `src/openemux/ui/rom_card.py` line 323. Children: a `Gtk.Overlay` `.rom-art` with the cover (`.rom-cover`: radius 8 px, shadow `0 4px 12px rgba(0,0,0,0.35)`), a `.rom-cover-backdrop` behind covers kept at their own proportions, the overlays below, and a caption: `.rom-title` (0.85rem, weight 500, `@window_fg_color`) and on mixed pages `.caption .dim-label .rom-console` (italic).
**States:**
- Default: art, title; the favorite star shown only on a favorite.
- Hover: `.rom-card-hover` (accent tint 0.12 and a 3 px lift, `style.css` 26-29; the lift and tint animate 0.15 s only under `.animated`), the play overlay, the star and the "⋯" button appear.
- Focus (keyboard / gamepad): the same overlays (`set_focus_visual`), and `.keynav-active gridview > child:focus-within .rom-card` draws a 2 px accent outline at -2 px with the 0.12 tint (`style.css` 121-125).
- Selected: `.rom-card-selected` (accent tint 0.30 plus a 2 px accent outline, `style.css` 219-223).
- Loading (starting a game): the play icon becomes a `Gtk.Spinner` (36 px × zoom) and the art drops to opacity 0.55 (`set_launching`, issue 904).
- No artwork: `.rom-cover-placeholder` (diagonal gradient from `@card_bg_color` to accent 0.15, 1 px border, radius 8 px) with a 0.4-opacity `applications-games-symbolic` and a flat `.artwork-search-button` (0.85em), plus the `.artwork-missing-badge`.
- Patch without its base ROM: `.patch-base-missing` dims art and title to 0.45 (issue 1169).
- Screen readers: the card's accessible label is the title and its description lists console, favorite, missing art, resume, play status, play time and achievements (`_sync_accessible_description`, issue 915).

![Cover Grid with one card hovered](img/desktop/cover-grid-hover.webp)

### Cover overlays and badges
**For:** the state of a game read at a glance on its art. These sit on pictures, so they keep their own black and white and never follow the theme (`style.css` 173-176, issue 1060).
**Built from:** children of the card's overlay, `rom_card.py` 461-640, styles in `style.css`:
| Element | Position | Widget and class | Look |
|---|---|---|---|
| Play overlay | whole art | `Gtk.Box` `.play-overlay` + `media-playback-start-symbolic` 40 px × zoom `.play-icon` | `alpha(black, 0.55)` layer, radius 8 px, white icon at 0.95. Over a cartridge (`.play-overlay.cartridge`) no layer, only the icon with an icon shadow |
| Favorite star | top left | `Gtk.Button` `starred-symbolic` `.rom-menu-button .circular .favorite-badge` | white on `alpha(black, 0.55)`; lit `#f6c90e` with `.favorite-on` or on hover |
| More options | top right, hover/focus | `Gtk.Button` `view-more-symbolic` `.rom-menu-button .circular` | white on `alpha(black, 0.55)`, 0.75 on hover, min 24 × 24 px |
| Missing artwork | bottom right | `Gtk.Image` `image-missing-symbolic` `.artwork-missing-badge` | `@warning_color` on `alpha(@window_bg_color, 0.85)` disc |
| Resume | bottom left | `Gtk.Image` `media-playback-start-symbolic` `.resume-badge` | accent disc at 0.9 (issue 910) |
| Play status | bottom left, beside resume | `Gtk.Image` `.status-badge .status-<status>` | playing: accent; beaten/completed/mastered: `@success_color` 0.9; dropped: muted (issue 1171) |
| Achievements | top right, hidden on hover | `.achievements-pill` (trophy + count), `.achievements-bar` progress at the bottom | white on `alpha(black, 0.72)`, 0.8em bold; `.mastered` in the accent; 4 px bar (issue 1026) |
Every badge has a tooltip and an accessible label (`update_property`, issue 915).

![Cards with favorite, resume, status, achievements and missing-artwork badges](img/desktop/card-badges.webp)

> **Gap D-07.** Hovering or focusing a card shows a large play icon over the art, but a plain click (including on that icon) opens Game details by default, and Play is inside the dialog (issues 1040, 1072; `RomItem.on_click`). The overlay promises the opposite of what the click does. **Recommended:** while clicks open details, show a details affordance (or no glyph) on hover, and keep the play glyph for the "click plays" setting.

> **Gap D-08.** `starred-symbolic` means three different things: the favorite star, the "Play from" submenu (`rom_context.py` line 383) and the "Personal" tab of Game details (`game_details.py` line 73). **Recommended:** keep the star for favorites only; pick distinct symbolic icons for starting points and for the Personal tab.

### Cartridge Grid
**For:** the default layout: each game drawn as its console's cartridge with the game's label on it.
**Built from:** the same `RomItem`; the art is a composite of the console's frame (`src/openemux/ui/assets/images/cartridges/`, one SVG per console in twelve colors plus default, `card_layout.cartridge_frame_for`) and the label, rendered at the display's scale (`cartridge_render_scale`). `.rom-cartridge` removes the cover's box-shadow and radius because the silhouette is the frame's alpha; the shadow is baked into the composite (`style.css` 132-141, issues 725 and 903). The shell color comes from the game's "Cartridge color" (context menu or the cartridge color dialog).
**States:** as the ROM card; the play overlay has no dark layer here (`.play-overlay.cartridge`).

![Cartridge Grid on a SNES page](img/desktop/cartridge-grid.webp)
A console's frame is the shape of its real cartridge, with no logo or wordmark, and comes in the same colors as the others. The Nintendo 3DS card (issue 1392) is the Nintendo DS's with the tab on its right edge; the first four below are default, black, red and blue, and the console's icon is in the sidebar.
![Nintendo 3DS cartridges in four shell colors, the console's icon in the sidebar](img/desktop/cartridge-grid-3ds.webp)
A **game case** is a frame whose window shows the box art instead of a label (`cartridge_render.COVER_FRAME_CONSOLES`, the Android app's `CartFrame.cover`): the PlayStation 2's DVD case (issue 1415). Its games have no label to choose, drop or fetch; the card, Game details, the shell color dialog and Big Picture all draw the cover inside it. Below, default, blue, white and Clear.
![PlayStation 2 game cases in four shell colors, the box art in each window](img/desktop/cartridge-grid-ps2.webp)
The Wii's keep case (issue 1513) is a game case too; the Pokémon Mini's small square cartridge has a label. Below, default, black, red and Clear; then default, blue, green and Clear.
![Nintendo Wii keep cases in four shell colors, the box art in each window](img/desktop/cartridge-grid-wii.webp)
![Pokémon Mini cartridges in four shell colors, a label in each window](img/desktop/cartridge-grid-pokemini.webp)

### Table
**For:** a dense list with sortable, resizable metadata columns. **Use when / not when:** the layout for large libraries and metadata work; not a separate widget from the grid.
**Built from:** the same `RomGrid` and `RomItem` in compact mode: `.rom-row` (padding 6/10 px, radius 8 px, no lift on hover, title 0.95rem, `style.css` 34-45), every other row `.rom-row-alt` (`@row_alt_bg_color`, defined as `alpha(@view_fg_color, 0.04)`, issue 1059), metadata cells `.dim-label .rom-column`. A pinned header row above the scroller (`library_pages.make_page`, line 300), in a `Gtk.ScrolledWindow` of its own with no scrollbar (`hscrollbar-policy` EXTERNAL) that follows the rows sideways (`_follow_sideways`, issue 1596): `.table-header-row` (padding 6 px) with the master `Gtk.CheckButton` (tri-state), a "Select all" caption over the art column, `.table-columns` with one bold `button.table-header` per column (min-height 24 px, no side padding) and `.table-resize-handle` edges (6 px, accent border on hover). **Column dividers** (issue 1543): a 1 px `@table_divider_color` line (`alpha(@view_fg_color, 0.10)`, stronger under `.high-contrast`) on the edge of the Title and of every column a column follows: in the header it is the handle's right border, in the rows a `.table-divider` cell's inset shadow (no width of its own, so header and rows stay lined up and the line follows a resize; the cell's text stops 6 px before it, where the header's button does). None by the checkbox and art columns, none after the last column (its handle, `.table-last-handle`, is transparent until hovered); a hairline in the same color under the header row. The columns are chosen in the View mode menu ("Columns"). **More columns than the window holds** (issue 1596): the Table never widens the window. Header and rows scroll sideways together under one horizontal scrollbar, the page's (on a grouped page, `GroupedScroll` lays the groups out at the Table's width); the header bar keeps every button, and the window gets as narrow as in the grid modes. With room for every column there is no horizontal scrollbar. On a row the star and menu buttons are flat in the row's text color (`style.css` 451-466).
**Achievements cell** (issue 1545): the column shown while RetroAchievements is on speaks the card's language. `AchievementsCell` (`rom_card.py`, `.achievements-cell`): the trophy (`TROPHY_ICON`, 16 px) and the column's text (`15/40 · 37%`, `0/24`, `32/32 · Mastered`) on one line, the card's `Gtk.ProgressBar` `.achievements-bar` under them (4 px, round ends, trough `alpha(@view_fg_color, 0.15)` since it sits on the row and not on artwork, fill `@accent_bg_color`, no minimum width). The states are the card's: nothing for a game with no set or not checked yet, no bar at 0, the trophy in `@accent_color` (`.mastered`) and a full bar when mastered; signed out, the column is not offered. A narrow column ellipsizes the text from its end and keeps the trophy and the bar. The text's accessible label is the card's "12 of 40 achievements". Default width 18 characters. Big Picture's list and Android have no such column.
**States:** hover (`.rom-card-hover` tint, no lift); selected (`.rom-card-selected`); a per-row check button ("Select this ROM").

![Table view with striped rows, columns and the header](img/desktop/table-view.webp)

![Table view with four columns: dividers after Title, Genre, Players and Region, none after Release date; two selected rows](img/desktop/table-dividers.webp)

![Table view with every column on in a 1000 px window, scrolled sideways to the last column: header bar complete, header and rows aligned, the horizontal scrollbar at the bottom](img/desktop/table-narrow.webp)

![Table view with the Achievements column: trophy, count and progress bar for games in progress, 0/24 without a bar, an accent trophy and a full bar for a mastered game, an empty cell for a game with no set](img/desktop/table-achievements.webp)

### Grouped pages
**For:** All, Favorites, Recently played, Hidden and playlists, which mix consoles: games grouped under one heading per console. The Trophy Case groups by play status instead (see below).
**Built from:** `library_pages.LibraryPages._build_grouped` and `_group_header` (line 748): a row with `.console-group-header` (margin-bottom 2 px, `style.css` 75-81), the console icon, the name as `.heading` (forced to weight 700) and the count as `.dim-label .caption` ("9 games"), margins `GRID_MARGIN` or `LIST_MARGIN`, top 12 px. The count follows the search. `src/openemux/ui/grid_group.py` holds the sections.
**States:** count updated by search; empty groups hidden.

![All page grouped by console](img/desktop/all-grouped.webp)

### Hidden page
**For:** the games the user hid (issue 1459), listed here and on no other page. **Use when / not when:** "Hide" is for a game the user keeps but does not want to see; removing it is "Delete ROM…". No confirmation: hiding is undone from its toast.
**Built from:** a [grouped page](#grouped-pages) under the sidebar row "Hidden" (`view-conceal-symbolic`, after Screenshots); `src/openemux/ui/hidden_games.py` (`HiddenGames`) says what every other page, count and row leaves out. The game menu's "Hide" reads "Unhide" (`view-reveal-symbolic`) there, "Hide N games" on a selection. Hiding keeps the page's scroll, and the focus goes to the next game.
**States:** no hidden game while the user stands on the page (`Adw.StatusPage` "No hidden games"); every game hidden: the consoles leave the sidebar, and All is an `Adw.StatusPage` "Every game is hidden" with a `.pill .suggested-action` button "Show hidden games".

![The Hidden page, its row selected](img/desktop/hidden-page.webp)
![All with every game hidden](img/desktop/hidden-everything.webp)

### Trophy Case page
**For:** the games the player finished (issue 1476): every game mastered, then every game completed, newest first. Read-only. **Use when / not when:** a game is there when its play status says Mastered or Completed, or when the RetroAchievements award already in the cache does; the page never changes a status and never asks the network. Beaten, achievements, points and ranks are not shown here.
**Built from:** a [grouped page](#grouped-pages) under the sidebar row "Trophy Case" (`openemux-trophy-symbolic`, right after Favorites), with one section per status instead of per console: the header is the status's own icon and name (`play_status.ICONS`, "Mastered", "Completed") and the count; each section is one grid mixing consoles, like Recently played (cartridges fitted to one slot). The line under each card is the console and the date (`i18n.dates.full_date`), with "· RA" for an award from RetroAchievements; a screen reader hears "earned on RetroAchievements" instead (`accessible_caption`). The order is the page's own, newest first: the sort menu does not apply. `src/openemux/ui/trophy_case.py` (`TrophyCase`) picks the games, `src/openemux/core/trophy_case.py` the groups, the order, and the one file kept of two of the same RetroAchievements game. Hidden games (issue 1459) are left out.
**States:** one section when the other is empty; no game while the user stands on the page (`Adw.StatusPage` with the trophy, "No trophies yet"); at 360 px the second card of a row is cut, the window's [Gap D-19](#main-window).

![The Trophy Case, its row selected](img/desktop/trophy-case.webp)
![The Trophy Case at 360 px (Gap D-19)](img/desktop/trophy-case-narrow.webp)
![The Trophy Case with no game left](img/desktop/trophy-case-empty.webp)

### Selection
**For:** acting on many games. **Use when / not when:** selection never launches a game.
**Built from:** `GridSelection` and `BandLayer` (`src/openemux/ui/grid_selection.py`): a rubber band drawn on a layer over the whole page, in the theme's accent (`band_colors`: fill alpha 0.18, edge 0.75; libadwaita blue `(53, 132, 228)` when no accent is known); Ctrl-click toggles, Shift-click ranges, Ctrl+A / Ctrl+Shift+A, a drag under 8 px (`CLICK_SLOP_PX`) is a click. Gamepad selection mode (hold confirm) toasts on entry and changes the hints (`window.enter_selection_mode`). Selected cards get `.rom-card-selected`; the selection bar appears.
**States:** none / some / all (the Table's master check shows the indeterminate state).

### Capture pages
**For:** the "Save States" and "Screenshots" sidebar entries: a grid of thumbnails grouped by game, newest game first (issue 1133).
**Built from:** `src/openemux/ui/captures.py`; a click on a thumbnail opens its menu and never starts a game. Empty: `Adw.StatusPage` with the kind's icon; a search with no match: `Adw.StatusPage` `system-search-symbolic` (lines 341-342).

### Statistics page
**For:** the "Statistics" sidebar entry under "Recently played": how much was played this week, month or year, on which days, which games and which consoles (issue 1458). **Use when / not when:** read only, apart from "Clear statistics…"; what one game was played is in its Game details.
**Built from:** `StatisticsPage`, `src/openemux/ui/statistics_page.py`: a `Gtk.ScrolledWindow` with an `Adw.Clamp` of 600 px (`PAGE_WIDTH`), spacing 24. From the top: Week / Month / Year as `.linked` `Gtk.ToggleButton`s; the total (`.title-1`) over a `.dim-label` line; three `Adw.PreferencesGroup`s, "Play time" and "Most played consoles" of [rows with a bar](#row-with-a-bar), "Most played games" of `Adw.ActionRow`s with the cover (48 px), the time and `go-next-symbolic`, which open Game details; a `.dim-label .caption` saying since when it counts and what it leaves out; "Clear statistics…" (`.pill`). The view menu is hidden, and typing searches the whole library.
**States:** a period with no play (`Adw.StatusPage.compact`, no lists); a game whose file is gone (its file name, no arrow, not activatable); no session to count (the full `Adw.StatusPage`, seen only right after clearing or after hiding the last game with one, since the row goes away with the user); counting began inside the period (the lines start there: "0 min" is only said of time that was counted); clearing (`Adw.AlertDialog`, "Clear" `.destructive-action`, Cancel by default); a hidden game (issue 1459) is in no total, line or list, without the page saying so (`StatisticsPage.paths`), and clearing deletes its sessions too.
**Focus:** Up and Down leave the Week / Month / Year line (`ButtonLine`), Left and Right walk it. Every row takes the focus, so the page scrolls with the keyboard and the pad.

![Statistics for the week](img/desktop/statistics.webp)
![The end of the page, on Month](img/desktop/statistics-month.webp)
![Asking before clearing](img/desktop/statistics-clear.webp)

### Row with a bar
**For:** a few times to compare in a list, instead of a chart. **Use when / not when:** the number is always there as text and the bar only repeats it, so nothing depends on seeing it or its color; a task's progress uses a [banner](#banners).
**Built from:** `bar_row(name, time, share)` in `statistics_page.py`: an `Adw.PreferencesRow`, not activatable, margins 12, with the name, the time (`.dim-label`) and under them a stock `Gtk.ProgressBar` filled to the share of the longest time in the list. The row's accessible label is "name, time" and the bar is `PRESENTATION`.
**States:** zero ("0 min", empty bar); focus (the ring of every list row).

---

## Menus

### Context menus
**For:** the actions on one game, a selection, a console row, a playlist row, the sidebar's empty area or a theme card. **Use when / not when:** every right-click, Menu key and gamepad context menu uses these helpers; a menu of app-level choices uses a `Gio.Menu` instead (see the gap).
**Built from:** `build_context_popover(entries)` in `src/openemux/ui/context_menu.py`: a `Gtk.Popover` subclass with `.menu`, no arrow, holding a `.context-menu-box` (padding 6 px) of flat buttons `.context-menu-item` (padding 6/10 px, min-height 22 px, radius 6 px, icon 16 px at opacity 0.75, `style.css` 418-434). The rows are hand-built because GTK 4 hides icons on menu-model items. Entries are a leaf `(label, action, icon)`, a leaf with a 14 px color swatch (cartridge colors), `SEPARATOR`, or a `Submenu` that opens a nested popover on hover or focus. One context menu may be open at a time (`present_context_popover`). The ROM menu's entries: `rom_context.card_menu_entries` (Game details…, favorite, Play from, Load state, Start fresh, Play together, Core, Shader, Cartridge color, Status, playlists, Hide, Share, Steam, Show in file manager, Rename…, Delete ROM…).
**States:** insensitive row (`action=None`, for example an empty save slot); radio-like rows marked by an icon on the chosen entry only; submenu open.

![ROM context menu with the Cartridge color submenu open](img/desktop/context-menu.webp)

### View-mode, import and smart-playlist menus
**For:** the header's layout menu (scope heading, "Use the global layout", the three modes as radios, "Sort by" submenu, "Columns" in the Table, "Missing artwork" / "Has achievements" filters, "Look Up Game Info", the zoom stepper), the Import button's arrow menu, and the sidebar footer's "New smart playlist…".
**Built from:** `Gio.Menu` models in `Gtk.MenuButton` / `Adw.SplitButton` (`window.py` `_populate_view_mode_menu`, line 1362), with two custom children registered into the popover (`zoom`, `table-columns`). The smart playlist entry is a bare `Gtk.Popover` holding one flat button (`console_sidebar.py` 151-158).
**States:** stateful actions draw radios and checks (`view-mode`, `sort-order`, `layout-follow-global`).

"Sort by" lists the orders in this sequence: name both ways, "Recently played", "Recently added", "Most played" (play time, not launches), "Highest rated", then "File size", "Platform" (not on a page grouped by console), "Status" and "Achievement progress" (only with achievements on). An order that ranks games puts the ones with nothing to rank last, and ties go A to Z (issue 1460). "Sort games by" in Settings has the same list.

![View mode menu open](img/desktop/view-mode-menu.webp)
![The "Sort by" list](img/desktop/sort-by-menu.webp)

> **Gap D-11.** Three menu builds coexist: icon rows hand-built in `context_menu.py`, icon-less `Gio.Menu` popovers in the header and primary menu, and a lone `Gtk.Popover` with one button for "New smart playlist…". The same kind of choice (for example "Sort by" versus a context submenu) looks different by where it opens. **Recommended:** document when each is used (model menus for app and view choices, icon menus for object actions) and make the smart-playlist entry a `Gio.Menu` item like the Import button's.

---

## Game details

### Game details dialog
**For:** the game's hub: everything about one game and every per-game setting (issues 913, 1040, 1082). A click on a game, Alt+Return and the gamepad's X open it on Summary; other ways in open it on their tab.
**Built from:** `GameDetailsDialog(GameDetailsForm, GameDetailsArtwork, Adw.Dialog)`, `src/openemux/ui/game_details.py` line 90: content 800 × 760, floor 360 × 400. `Adw.NavigationView` → `Adw.NavigationPage` → `Adw.ToolbarView` with `.game-details-view` (what a theme's `details_bg` paints) → `Adw.HeaderBar` with an `Adw.ViewSwitcher` (policy WIDE) over an `Adw.ViewStack`. Tabs (`TABS`, line 68): Summary (`view-reveal-symbolic`), Game Info (`document-edit-symbolic`), Artwork (`image-x-generic-symbolic`), File (`folder-symbolic`), Personal (`starred-symbolic`). Bottom bars: an `Adw.ViewSwitcherBar` and the save bar (`Gtk.ActionBar` `.game-details-save-bar`: "Unsaved changes" dim label, Revert, Save as `.suggested-action`). Its own `Adw.ToastOverlay`. A file drop anywhere is refused except on the Artwork previews.
- Summary (`_build_summary_page`, line 411): `Adw.Clamp` max 600 px, body spacing 18 with margins 18/24. Hero: `BoxArt` (the cover as a 3D box) or a 120 × 160 `image-x-generic-symbolic` 48 px placeholder; opened from the cartridge view (`cartridge_render.details_shows_cartridge`, issue 1275), a `Gtk.Picture` in the box's footprint shows the cartridge as the shelf draws it instead (the Artwork tab's preview render, so it follows a staged color and a new or removed label), falling back to the box when the console has no shell or the render fails; facts: `.title-2` title, `.dim-label` release, credits, `RatingStars` (`.rating-stars`, `@warning_color`, 1.2em, clickable), `.caption` status, `.caption .dim-label` played time; buttons: Play (`.suggested-action .pill`), Favorite (`.pill`, `Adw.ButtonContent` with the star) and Play together (`.pill`, `Adw.ButtonContent` with `system-users-symbolic`, issue 1258: shown only where the context menu offers it, `win.can_play_together`; a click opens the context menu's Host / Join popover through `captures.show_menu`, and each entry leaves the dialog like Play). Then `Adw.PreferencesGroup`s: starting points, save states (rows with a 64 px thumbnail, flat Load and "⋯"), save history, screenshots (strip of 3, "See All" pushes a page), achievements (`AchievementsSection`, "See All" pushes a page), settings (Cheats row, Core and Shader `Adw.ComboRow`s with a flat reset, then the [Graphics](#graphics) row: an `Adw.ActivatableRow` with `video-display-symbolic`, a `go-next-symbolic` suffix and the subtitle "Console default" or "Its own: Resolution, …", shown where the game's core, or another core of its console, has Graphics settings), playlists (`Adw.SwitchRow` per playlist).
- Game Info, File, Personal: `Adw.PreferencesPage`s of `Adw.EntryRow`, `Adw.ComboRow` and an `Adw.ExpanderRow` for ROM hacks (`game_details_form.py`).
- Artwork: `Adw.PreferencesPage` with the cover and cartridge groups, a 200 px cartridge preview, a Steam group, drop previews (`game_details_artwork.py`). The Steam group, shown where Steam is installed, follows the slots' layout (preview, then rows): a read-only preview of the images the game keeps for Steam (issue 1298), centered, spacing 12 px: the banner (`FixedSizePicture` 320 × 103, Steam's 1920 × 620 shape) with the logo drawn over its lower left, then a row of the kept portrait (59 × 88), the wide capsule (181 × 88) and the icon (56 × 56), which together fit the banner's width (so the 360 px floor holds); with no banner, or one that cannot be read, the logo alone takes the banner's place. Each image's tooltip and accessible name is the picker's slot name. A slot with nothing kept, or an image that cannot be read, is left out; with nothing kept the preview's group hides and the "Steam Artwork…" row's group takes the "Steam" title. The picker is the only way to change them: its Save refreshes the preview (`SteamFlow.art_listeners`). Images are decoded at 2× on the cover pool, local files only.
**States:**
- Narrow (`max-width: 720sp`, measured against the real tab width): the switcher moves to the bottom bar and the header shows an `Adw.WindowTitle`.
- Dirty: the save bar is revealed; leaving asks with an `Adw.AlertDialog` ("Discard changes?").
- Changed in RetroArch (issue 1567): under the Play row, `_build_retroarch_changes` shows a `.retroarch-changes-badge` pill (`@warning_bg_color` / `@warning_fg_color`, radius 999 px, padding 4/12 px, bold, `dialog-warning-symbolic` + "Changed in RetroArch", tooltip saying the changes are kept) and a `.flat` "Discard changes" button. Shown only when `config_manager.retroarch_user.has_changes(path)`; hidden it takes no room. Discard asks with an `Adw.AlertDialog` ("Discard RetroArch changes?", Cancel default, "Discard" destructive) and then toasts "RetroArch changes discarded". Use this pill for a per-game state that changes how the game runs and that the user can undo; not for metadata.
- Drop over an artwork preview: `.artwork-drop-hover` (2 px dashed `@accent_color`, accent tint 0.15, radius 8 px).
- Empty sections: a plain `Adw.ActionRow` saying so (no save states, no screenshots with the hotkey to take one).

![Game details: the Play together pill and its menu](img/desktop/details-play-together.webp)

![Game details: a game changed in RetroArch, its badge and Discard changes](img/desktop/details-retroarch-changes.webp)
![Discard changes asks first](img/desktop/details-retroarch-discard.webp)

![Game details, Summary tab](img/desktop/details-summary.webp)
![Game details, Summary tab opened from the cartridge view](img/desktop/details-summary-cartridge.webp)
![Game details, Artwork tab](img/desktop/details-artwork.webp)
![Game details, Artwork tab: the Steam artwork the game keeps](img/desktop/details-artwork-steam.webp)

> **Gap D-09.** Two star colors: the favorite star is the fixed gold `#f6c90e` (`style.css` 199, 214, 269, 465, `.favorites-sidebar-icon`), the rating stars are `@warning_color` (`style.css` 716-719), and they sit side by side in the Summary hero. **Recommended:** one star color for both, recorded as a token in `foundations.md`.

### Achievements list
**For:** every achievement of a game, pushed over the details by "See All" in the Achievements section (issues 1040, 1379, 1380, 1381). **Use when / not when:** the section keeps the short form (progress, one strip of badges, "See All"); the full list is only ever this page.
**Built from:** `AchievementsListPage` (`src/openemux/ui/achievements_section.py`), an `Adw.NavigationPage` in the dialog's `Adw.NavigationView`: header with an `Adw.WindowTitle` (the title and the game's name), refresh button, sort menu and spinner; content an `Adw.Clamp` (max 560 px, margins 18/24/18) around a vertical `Gtk.Box` (6 px spacing): first the progress bar (`.achievements-details-bar`), then an `Adw.PreferencesGroup` whose description is the summary and the median times, so the bar sits above the summary and the list. The bar stays outside the group on purpose: `Adw.PreferencesGroup.add()` puts any widget that is not a row after its list, which drew the bar under the last row (issue 1381). One `Adw.ActionRow` per achievement: title, description (`set_subtitle_lines(0)`, it wraps), prefix the badge, suffix the points (`.caption-heading`, "· Hardcore" when unlocked in hardcore) over the date or "Locked" and the share of players who have it, "N% of players" (`.caption .dim-label` both; "of hardcore players" while the user plays in hardcore). The row's accessible description reads the description, the date and the share.
- Order (issue 1380): the newest unlocks first, then the locked ones in RetroAchievements' order, the same order as the section's badge strip (`achievements_order.ordered`). The sort menu is a `Gtk.MenuButton` (`view-sort-descending-symbolic`, tooltip "Sort") with a `Gio.Menu` of radio items on the stateful action `achievements.order`, like the header's "Sort by": "Recently Unlocked", "Set Order", "Rarest First". One choice for every game, kept in the config (`ui.achievements_order`).
- Badge: `_badge_holder()`, a 44 × 44 `Gtk.Box` (`BADGE_SIZE`) with `.achievement-badge` (6 px radius) and `set_overflow(HIDDEN)`, which is what clips its child to the radius (a CSS radius does not). It shows the 22 px trophy icon until the image arrives, then the image as a `Gtk.Image` at pixel size 44, never a `Gtk.Picture`: a picture keeps its natural size (RetroAchievements' badges are 64 px) and grows with a tall row. The same holder makes the section's badge strip.
**States:**
- Locked: the row has `.achievement-locked`, the badge is dimmed (opacity 0.55).
- Waiting for a badge, or a badge file that cannot be read: the trophy icon.
- Refreshing: the header's spinner turns and the refresh button is insensitive.
- Empty set after a refresh: one row, "RetroAchievements has no achievements for this game." The progress bar is hidden.
- No player counts (a list cached before issue 1380, or an answer without them): no share line; "Rarest First" keeps those achievements last, in set order.
- Rare (issue 1480): under 10% of players as the row shows it (`achievements_order.is_rare`; "10%" is not rare), the share line reads "Rare · N% of players". Unlocked, the badge holder also gets `.achievement-badge-rare`: a 2 px `outline` in `@accent_bg_color` (the card's "Mastered" pill color) with a −2 px offset, so it sits inside the box, follows the radius and changes no size. Locked rare achievements keep the word and get no ring. The section's badge strip uses the same class, and its tooltip and accessible name read "<title> · Rare · <date>" or "<title> · Rare · Locked".

![Achievements list with made-up badges: short, wrapping and missing descriptions, the newest unlock first, locked last, the share of players under each, a rare unlock with the accent ring](img/desktop/details-achievements-list.webp)

![The achievements list's sort menu open: Recently Unlocked, Set Order, Rarest First](img/desktop/details-achievements-sort.webp)

---

## Dialogs

All dialogs are `Adw.Dialog` (in-window, adaptive) or `Adw.AlertDialog`; the only other `Gtk.Window`s are the first boot window and the shortcuts window.

### Alert dialogs
**For:** a decision, or an action that destroys something: delete ROMs, discard changes, which console a file belongs to, rename, new playlist, theme delete. **Use when / not when:** never for news that needs no answer (toast).
**Built from:** `Adw.AlertDialog` (37 call sites): heading, body, `add_response`; the destructive answer gets `Adw.ResponseAppearance.DESTRUCTIVE` (13 sites), a confirming one `SUGGESTED` (23 sites); default and close response "cancel" (`window.py` `_confirm_delete_roms`, line 4130). Some carry an extra child (a name entry, a base choice in "New Theme…").
**States:** default response focused; destructive in red.

![Delete ROM confirmation](img/desktop/alert-delete.webp)

### Import flow
**For:** getting ROMs into the library from the Import button, a drop or the empty library.
**Built from:** `src/openemux/ui/import_flow.py`: a `Gtk.FileDialog` picker; `Adw.AlertDialog`s for "which console" (one response per console, labeled with its id and display name) and for extensions several consoles claim; the run is a progress-banner task; then rescan and artwork fetch. Drop targets: the content stack and the sidebar (`install_drop_target`), with `.rom-drop-active` and the banner's drop hint while a drag hovers.
**States:** drag over (dashed accent outline); running (banner with Cancel); done (toast).

![Dragging ROM files over the library](img/desktop/drop-import.webp)

### Artwork dialogs
**For:** "Pick another match…" (search results by name and hash, one click to pick) and "Adjust…" (crop, flip, rotate, reset) from the Artwork tab; "Steam artwork…" (SteamGridDB images per Steam slot).
**Built from:** `ArtworkMatchDialog` 820 × 620 and `ArtworkAdjustDialog` 780 × 620 (`src/openemux/ui/artwork_dialogs.py` lines 691, 719): results in a `Gtk.FlowBox`, the picked one stamped with `.artwork-check` (accent disc, padding 12 px, shadow). `SteamArtworkDialog` 760 × 640 (`steam_artwork_dialog.py`): strips of toggle images, the chosen one `.steam-art-choice:checked` (accent 0.25 fill, 3 px inset accent ring), under a `.dim-label` hint "Pick an image for each slot, or keep the first."; the game list scrolls on its own past 200 px (about three and a half rows, the matched game scrolled into view), so a name many games share never pushes the strips out of the dialog; no API key: `Adw.StatusPage` `image-x-generic-symbolic`. Each strip loads on its own (issue 1294): a `Gtk.Spinner` as its last item while a page of its list loads, then one `.rom-cover-placeholder` box per image ("Skeleton or placeholder") until its thumbnail arrives; a thumbnail that failed is a `.dim-label` `image-missing-symbolic` with "No preview (W×H)" as its tooltip, and can still be chosen. A failed list is inline "Error with retry" at the strip's end (`network-wireless-no-route-symbolic`, the message, a "Retry" button); the other strips go on. Scrolling a strip to its end loads its next page (the "Pagination" standard of `patterns.md`). Save waits for every strip's first page, not for the thumbnails.
**States:** searching, results, list loading, placeholders, loaded, no preview, list failed with Retry, loading more, picked, no results, nothing for a slot.

![Steam artwork while it loads: thumbnails, placeholders, no preview, Retry and a spinner](img/desktop/steam-artwork.webp)

### Share Nearby
**For:** sending games to another device on the network, and receiving them (issue 589).
**Built from:** `ShareDialog` 480 × 640 (`src/openemux/ui/share_dialog.py`) with an `Adw.NavigationView`: device list, then waiting, progress and result pages that replace it. Status pages: ready to receive (share icon), unavailable (`dialog-error-symbolic`), no devices (`network-wireless-no-route-symbolic`). `IncomingOfferDialog` 480 × 720 (`share_offer.py`): sender, games, size, the verification code `.share-code` (monospace, tabular figures, letter-spacing 0.1em) and the QR `.share-qr` (white, padding 8 px, radius 6 px); focus starts on Decline.

![Share Nearby, device list](img/desktop/share.webp)

### Play together (netplay)
**For:** hosting or joining a netplay game (issue 1075).
**Built from:** `HostDialog` and `JoinDialog`, both `DIALOG_WIDTH` 400 (`src/openemux/ui/netplay_dialogs.py`), following their content's height (`follows-content-size`, issue 1350): a line that shows after the dialog opened (the relay, the status, a notice) grows it instead of pushing the buttons past its bottom edge, and the column scrolls only when the window is too short; `Adw.PreferencesGroup` of `Adw.ActionRow` (address, code) or `Adw.EntryRow` (join). The one-time code row is `row.netplay-code` (subtitle monospace 1.5em bold, letter-spacing 0.15em); a failed check is a `.netplay-notice` box (warning tint 0.2, radius 8 px).
**Over the internet (issue 1283):** under the subtitle, a `.linked` pair of `Gtk.ToggleButton`s, "On this network" / "Over the internet" (the theme editor's `ChoiceRow` pattern; `Adw.ToggleGroup` needs libadwaita 1.7). Internet mode swaps the instruction, the address and code rows and the ports footnote for an instruction to send the invite, an **Invite** `Adw.ActionRow` (monospace, selectable, copy button) and a `.dim-label .caption` footnote naming the relay and saying "Not encrypted". The first time, `internet_warning()` asks first (`Adw.AlertDialog`, "Cancel" / "Play Over the Internet", suggested). The joiner's Address row is "Address or invite": an invite fills the Code row and makes it insensitive, and a `.dim-label .caption` line names the relay.
**Join QR code (issue 1354):** under the values, a centred `Gtk.Picture` of the join link (`openemux://play?v=1&...`, `netplay_link.host_link`, `docs/NETPLAY_PROTOCOL.md` section 14) drawn by `qr_picture()` / `show_link()` at a whole number of pixels per module up to `QR_SIZE` (200), on Share nearby's white `.share-qr` backing in either theme, then a `.dim-label .caption` "Joining from a phone? Scan this with OpenEmux." (the picture itself is `PRESENTATION` to assistive technologies: the caption says it once). On this network it carries the first address and the code; over the internet, the invite, and it shows only once the invite does. No address, connecting, starting, or no `segno`: no QR and no caption.
**States:** waiting (either mode), connecting to the relay (spinner, no invite, no QR), relay unreachable (notice, back on "On this network"), joiner failed, starting (the toggle and the QR hide). Join: filled, invite pasted, checking, error.
![Host dialog on this network, with the address, the code and their QR](img/desktop/netplay-host.webp)
![Host dialog over the internet, with the invite](img/desktop/netplay-internet.webp)
![Join dialog with an invite pasted](img/desktop/netplay-join-invite.webp)

### Cheats
**For:** a game's cheats: list, editor, import/export, and "Find codes…" from libretro's database (issues 1042, 1214).
**Built from:** `CheatsDialog` 480 × 560 with an `Adw.NavigationView`, an `Adw.Banner` while hardcore mode is on, a `.boxed-list` of `.cheat-row`s (codes in monospace); `CheatEditDialog` 420 wide; `CheatCodesPage` and `GamePickerPage` (`Adw.NavigationPage`, `cheat_codes.py`). Empty: `Adw.StatusPage` `applications-games-symbolic` with three pill buttons (Add, Import, Find codes).

### Graphics
**For:** the curated graphics settings of the 3D consoles (and the SNES' HD Mode 7) in plain words, for a game (its own values over the console's) or for a console; and "Find the best settings", which measures the Resolution a game holds at full speed (issue 1530). **Use when / not when:** settings a core exposes that change how the game is drawn; anything else stays in RetroArch's own menu (`docs/PRODUCT.md`, Non-goals).
**Built from:** `GraphicsDialog(Adw.Dialog)` 560 × 640, `src/openemux/ui/graphics_dialog.py`: `Adw.ToolbarView` with an `Adw.HeaderBar` (`Adw.WindowTitle`: "Graphics" over the game's or console's name) over an `Adw.PreferencesPage`. Settings group: its description says the scope ("For this game. “Console default” follows the … setting." / "For every … game without settings of its own."), one `Adw.ComboRow` per setting with a two-line subtitle saying what it does; in a game's scope the first value is "Console default (X)" and a flat `edit-undo-symbolic` reset shows while the game has its own (the [Game details](#game-details-dialog) core and shader rows' pattern). Resolution values are multiples ("1x (original)", "3x, for a 1080p screen": the smallest value that reaches each of 720p, 1080p, 1440p and 4K names it). Another core group (a game's core with no settings, another core of the console with some): an `Adw.ActionRow` "Beetle PSX HW has graphics settings for this console" with "Save states made with … do not load in it." and a "Use for this game" button. "Find the best settings" group (games only, cores with a Resolution): description, a `.suggested-action .pill` "Find" header suffix; while it runs a row with a `Gtk.ProgressBar` and "Cancel"; the answer as an `Adw.ActionRow` (title "Recommended: …", the reason as a four-line subtitle) over three buttons: Cancel (`.flat`), "Apply to all … games", "Apply to this game" (`.suggested-action`).
**States:** console default (no reset arrow), the game's own value (reset arrow, Game details subtitle "Its own: …"); test unavailable (`.dim-label` row: "Close the running game to test."), running (progress row, Find insensitive), answered (result row and buttons), stopped or failed (a toast; nothing saved). Nothing is saved until a value is picked or an answer applied.
![A game's Graphics: its own Resolution and a test's answer](img/desktop/graphics-game.webp)
![A console's Graphics, from Preferences › Cores](img/desktop/graphics-console.webp)
![A DS game's Graphics: "Screen layout" first, the game's own layout](img/desktop/graphics-ds.webp)
For the DS and 3DS, "Screen layout" is the first setting (issue 1574): six values in the same order everywhere ("Top and bottom", "Side by side", "Top screen only", "Bottom screen only", "Top screen large", "Bottom screen large"), whatever the core calls them; the layout a game ends on, changed from the in-game bar or its key, becomes the game's own value here. Every DS and 3DS core OpenEmux can list has it (issue 1587), except the few that cannot change the layout from outside, by decision (`NO_SCREEN_LAYOUT` in `core_options.py`, each with its reason): PokeDaisy DS, whose own menu owns the layout; Panda3DS, which has no layout option; and the 3DS cores that exist only as an `.info`. Their games keep the plain in-game bar and have no "Screen layout" here.
Big Picture: a list on the details page, a group on the console's Settings page and a pause-menu page ([Big Picture](big-picture.md#game-details)). Android: issue 1529's other part.

### In-game bar
**For:** the controls over a running game (issues 469, 1546), drawn by RetroArch as an input overlay, not by GTK. **Use when / not when:** an action a player needs during play that RetroArch can run as a hotkey; anything that needs a choice or text goes to the pause menu or RetroArch's own menu.
**Built from:** `scripts/build_overlay.py`, which renders every button (`btn_*.png`, Lucide-style 24-unit icons on a `raised` tile) and writes `src/openemux/data/overlay/openemux-bar.cfg` with one page per combination of toggles (the overlay has no state, so a toggle is a page swap) and its semi-transparent twin; `core/overlay_bar.py` stages and picks them. Each button is a RetroArch hotkey action (`menu_toggle`, `toggle_fast_forward`, ...). Groups, separated by thin dividers: Quit; Menu; Pause, Reset, Slow motion, Fast forward, Rewind; Save and Load state; Volume (mute, -, +); Fullscreen; Hide controls. The DS and 3DS bar (`openemux-bar-dual.cfg`, issue 1574) adds "Screen layout" (two stacked screens) before Hide controls: each press is the `screen_layout_next` hotkey of our RetroArch, the next of the six layouts, live. The same action is a control of its own ("Next screen layout", F7 by default) in Settings › Controls, so a key or a pad button does what the button does.
**States:** shown, hidden (only the show button); a toggle on (Fast forward, Slow motion, Mute, Pause) is its tile in `accent`; opaque or semi-transparent. The DS/3DS bar only with our RetroArch from `1.22.2-openemux.3`; any other RetroArch gets the plain bar.

### Quick controller setup
**For:** mapping one console's controls without the whole Input page: its controller drawing and the in-game bar's actions with the key or pad combo of each (issue 1578). **Use when / not when:** opened from a console's header controller button and its sidebar menu entry "Controller settings"; everything else about input (ports 2–4, sticks, turbo timing, reset) stays on [Preferences › Input](#preferences-dialog), one click away through "Advanced…".
**Built from:** `QuickControllerDialog(Adw.Dialog)` 720 wide, natural height (`src/openemux/ui/quick_controller.py`), model in `core/quick_controls.py`: `Adw.ToolbarView` + `Adw.HeaderBar` ("<Console> Controls") over a scrolling `Adw.Clamp` with its own `Adw.ToastOverlay`. Top row: a `.linked` pair of `Gtk.ToggleButton`s, "Keyboard" | "Controller" (player 1; opens on the profile's `active_device`), and "Map all". The Input page's drawing card (`.card.controller-drawing-card` holding `ControllerDrawing`) and its caption (`.controller-drawing-caption`, `.dim-label` at rest, `.accent` while capturing). "In-game Controls" (`.heading`) with a flat "Hotkey: …" button (binds `enable_hotkey`). A `.card` holding a homogeneous `Gtk.FlowBox` (4–10 per line, wraps) of the bar's buttons in their in-game order: a `.circular` icon button over a `.caption .dim-label` label (two lines, ellipsized) with its binding; the item being captured gets `.input-mapping-current`. Icons: Adwaita's where it has the glyph, else the bar's own drawn as `openemux-bar-*-symbolic`. A `.dim-label .caption` hint and "Advanced…" (end). A console whose drawing cannot be read gets an `Adw.PreferencesGroup` of binding rows instead of the card (every console has one since issue 1576; on the Wii it is the controller the Input page picked).
**States:** resting (caption "Click a control, then press its key or button"; hover or focus names a control and its binding), capturing (the target `.current`, the caption and the item's label "Press key..." / "Press button..."; Escape clears a single capture, cancels Map all), Controller (hotkeys read "Select + X": the hotkey, then the pad button named after the control it shares), fixed items (Exit shows RetroArch's `escape`, Hide controls "--"; insensitive, tooltip "set by RetroArch"), narrow (the drawing scales, the bar wraps). Every binding is saved at once into the console's profile (no Save button); a running game of that console gets them once, when the dialog closes.
![Quick controller setup of a console page](img/desktop/quick-controller.webp)
![Narrow, Save state waiting for a key](img/desktop/quick-controller-narrow.webp)
Big Picture: not shown; its own console Settings holds the controls and the header button does not exist there. Android: has its own controls setup.

### Setup import and portable import
**For:** bringing over an old RetroArch or ES-DE setup (issue 1173), and copying the profile into a portable folder (issue 768).
**Built from:** `SetupImportDialog` 520 × 620 (`setup_import_dialog.py`): `Adw.NavigationView` with three pages (setups found plus "Choose a folder…", a preview that writes nothing, the result with "Undo import"); a working state is an `Adw.StatusPage`. `portable_import_dialog.py` asks, shows progress and errors.

### Bulk metadata
**For:** editing metadata of many games at once (issue 1029).
**Built from:** `BulkMetadataDialog` 920 × 720 (`bulk_metadata_dialog.py`): the form beside a `.boxed-list` preview of each game; shared values show as themselves, differing ones as "Multiple values"; ScreenScraper lookup and a file-name pattern fill fields; Apply asks first and the toast offers Undo. Narrow below 720sp.

### Cartridge color
**For:** any shell color for one game, beyond the named ones (issue 983).
**Built from:** `CartridgeColorDialog` 600 wide (`cartridge_color_dialog.py`), narrow below 500sp: the game's cartridge preview beside `ColorPicker` (`color_picker.py`: a drawn saturation/brightness plane, a `.hue-slider` whose trough is the hue gradient, a hex entry), saved colors as `.color-swatch` buttons (28 px), `.palette-add` (dashed) and `PaletteArea` palettes (`.palette-dots`). The same picker is used by the theme editor.

![Custom cartridge color dialog](img/desktop/cartridge-color.webp)

### Smart playlist editor
**For:** the rules of a smart playlist (issue 1170).
**Built from:** `SmartPlaylistDialog` 620 × 640 (`smart_playlists.py`): rule rows with `Gtk.SpinButton`s, an `Adw.SpinRow` limit.

### Report a Bug
**For:** handing the developer the log and system facts through a pre-filled GitHub issue form.
**Built from:** an `Adw.Dialog` 560 wide built in `log_panel.py` (line 209): numbered steps (`.report-step`, 26 px accent disc), a facts grid in `.monospace`, "Copy" (`.suggested-action .pill`, `.success` "Copied" label) and "Open the form" (`.pill`, `web-browser-symbolic`).

### About
**Built from:** `Adw.AboutDialog` (`window.py` `_show_about`): version, website, source and foundation links, MIT license, acknowledgements (OpenEmu, RetroArch, libretro, PokeDaisy) and legal sections.

### Keyboard shortcuts
**For:** listing every accelerator. Rule: an action with an accelerator is listed here; gamepad controls are not (the tip bar shows them in context).
**Built from:** `Gtk.ShortcutsWindow` (modal) with one section and three groups, General, Library, Game (`window.py` `_show_shortcuts`, line 2546), including gestures (Ctrl + wheel, pinch, stretch). Opened by Ctrl+? and the primary menu.

![Keyboard Shortcuts window](img/desktop/shortcuts.webp)

> **Gap D-12.** The shortcuts window misses accelerators the window registers: Ctrl+R (rescan), Ctrl+? (this window), Ctrl+= and the keypad zoom keys (`_install_actions`, `window.py` 2111-2142), which breaks the rule that every accelerator is listed. It is also built on `Gtk.ShortcutsWindow`, deprecated since GTK 4.18 in favor of `Adw.ShortcutsDialog` (libadwaita 1.8). **Recommended:** generate the list from the action table so it cannot drift, and move to `Adw.ShortcutsDialog` where the runtime has it.

> **Gap D-13.** There is no dialog size scale: content widths are 400, 420, 480, 520, 560, 600, 620, 760, 780, 800, 820, 900, 920 and 1100 px, and dialog breakpoints are 500, 720 and 760sp (`game_details.py`, `bulk_metadata_dialog.py`, `cartridge_color_dialog.py`, `theme_editor.py`). **Recommended:** a short set of dialog sizes (small alert-like, medium form, large two-pane) in `foundations.md`, and one narrow breakpoint for two-pane dialogs.

---

## Settings

### Preferences dialog
**For:** every setting, in one place. **Use when / not when:** per-game settings go in Game details, not here.
**Built from:** `OpenEmuxPreferences(Adw.PreferencesDialog)`, `src/openemux/ui/preferences.py` line 147. Pages (`PAGES`, line 106), built lazily on first show and then in the background one per idle turn so search finds their rows (issue 1047):
| Page | Icon | Groups (en) |
|---|---|---|
| Library | `folder-symbolic` | ROMs Folder, Games (layout rows), Console Order, Artwork Providers, Game info, Share Nearby, Maintenance (subpage: Console Folders, from the ROMs Folder group's last row) |
| BIOS | `media-floppy-symbolic` | per-console BIOS files and import |
| Input | `input-gaming-symbolic` | Controller, Controller drawing, Game Controls, System Hotkeys, Stick and Feedback, Turbo |
| Video | `applications-graphics-symbolic` | Game Window, In-Game Bar, Per Console (subpages: Shaders per Console, Bezels) |
| Cores | `application-x-executable-symbolic` | Cores per Console, Advanced (one [Graphics](#graphics) row per console whose core has them, then the other core options), Core downloads |
| System | `applications-system-symbolic` | Language, Interface (theme, wallpaper, background picture), Big Picture, Getting started, Saves, Library Backup, Initial Setup, Portable |
| Accounts | `system-users-symbolic` | ScreenScraper Account, RetroAchievements, SteamGridDB |
| AI Agents | `utilities-terminal-symbolic` | setup commands in `.card .agent-setup-text` labels |
`PLACES` (line 122) maps named destinations (artwork, game_info, screenscraper, achievements, hardcore) to a page and a row that takes focus.
**Row types used** (counts across `src/openemux/ui/`, Big Picture excluded): `Adw.ActionRow` 85, `Adw.ComboRow` 30, `Adw.SwitchRow` 26, `Adw.EntryRow` 13, `Adw.ExpanderRow` 8, `Adw.PasswordEntryRow` 5, `Adw.SpinRow` (Input, Big Picture text size, smart playlists), two `Adw.PreferencesRow` (the theme cards, the [rows with a bar](#row-with-a-bar)), and `Gtk.Scale` inside rows for "Picture strength", wallpaper transparency and the theme editor. Subpages are pushed with `_build_subpage` and reached from a `_subpage_row` (a prefix icon, the title, a summary as subtitle and `go-next-symbolic`); a long per-console list goes on one (Video's Bezels and Shaders, issue 1046; Library's Console Folders, issue 1544). A row that names a console leads with its `console_icon` (16 px).
**Input page specifics:** the controller drawing (`ControllerDrawing`, `.controller-drawing-card` with no padding, targets `button.controller-target` that ring in the accent with a dark and a light line so they read on any console body, `.current` and `.lit` while capturing, `style.css` 285-350); the row being remapped gets `.input-mapping-current` (accent 0.18, radius 8 px).
**States:** search (built-in); a page shell visible before its build; a group's description under its title.

![Preferences, Library page](img/desktop/prefs-library.webp)
![Preferences, Library's Console Folders subpage: each console row led by its icon](img/desktop/prefs-console-folders.webp)
![Preferences, Input page with the controller drawing](img/desktop/prefs-input.webp)
![Preferences, Cores page: each core named with its version](img/desktop/prefs-cores.webp)
![Preferences, Input page scrolled to the Nintendo 3DS drawing](img/desktop/prefs-input-3ds.webp)
![Preferences, Input page scrolled to the PlayStation 2 drawing, with L3 and R3 beside Select and Start](img/desktop/prefs-input-ps2.webp)
A console whose core boots any BIOS file of its folder (the PS2's pcsx2, issue 1415) has one row naming the files it is known by, then "another BIOS file of your own" and the folder; "Open BIOS settings" brings the console's row into view, opened.
![Preferences, BIOS page with the PlayStation 2 row open](img/desktop/prefs-bios-ps2.webp)
A console whose controller depends on the game (the Wii, issue 1513) starts its "Controller type" row on "Automatic", which picks each game's controller at launch; the subtitle says so and names the controller the drawing shows. The Wii Remote and Nunchuk drawing has no key under the menu key: on Android that key opens the in-game controller sheet, which the desktop does not have.
![Preferences, Input page scrolled to the Nintendo Wii drawing: the Wii Remote and Nunchuk](img/desktop/prefs-input-wii.webp)
![Preferences, Input page scrolled to the Pokémon Mini drawing, with A, B and C over the POWER and SHAKE keys](img/desktop/prefs-input-pokemini.webp)
A BIOS the core can do without (the Pokémon Mini's `bios.min`) is listed as optional, and its console never shows the missing-BIOS warning.
![Preferences, BIOS page with the Pokémon Mini row open, its BIOS optional](img/desktop/prefs-bios-pokemini.webp)

### Adding a setting
The order: a row in an existing group before a new group, a new group before a new page. In practice:
1. Pick the page's builder (`_build_<page>_page`) and the group it belongs to.
2. Use the stock row for the value's type: `Adw.SwitchRow` (on/off), `Adw.ComboRow` (a choice), `Adw.SpinRow` (a number), `Adw.EntryRow` / `Adw.PasswordEntryRow` (text, secrets), `Adw.ActionRow` with a suffix button (an action or a file). Title in sentence case, a subtitle when the effect is not obvious.
3. Read the initial value from `ConfigManager` and save on `notify::active` / `notify::selected` / `changed`. For a `Adw.ComboRow`, compare with the stored value and return inside the handler; never rebuild the model there (it looped and crashed on GTK 4.22).
4. Add the strings to every locale in `src/openemux/i18n/locales/`, and a scenario to `tests/regression/TESTBOOK.md`.
5. If other parts of the app send the user to it, add it to `PLACES`.

> **Gap D-16.** A comment in `preferences.py` still says "building all seven up front", while there are eight pages (Library, BIOS, Input, Video, Cores, System, Accounts, AI Agents). **Recommended:** update the comment.

---

## Themes

### Theme picker
**For:** choosing System, Light, Dark, a ready-made theme or one of the user's own, and managing the user's themes (issues 1011, 1012).
**Built from:** `ThemePicker` (`src/openemux/ui/theme_picker.py` line 94), first rows of Settings > System > Interface: an `Adw.ComboRow` "Theme" with a flat Edit button and a flat menu (Duplicate, Rename, Export…, Delete) only on a user theme; under "System", two `Adw.ComboRow`s "Light theme" and "Dark theme", each listing themes of that base only; a `Adw.PreferencesRow` "Themes" holding `Gtk.FlowBox`es of cards (ready-made, then "Mine"); a card applies its theme on click, and the cards of the person's themes and of the ready-made ones open the standard [context menu](#context-menus) (`captures.attach_menu`: right-click, long-press, Menu, Shift+F10) with the Theme row menu's actions for that card's theme, without selecting it first (issue 1300; Duplicate still applies the copy, as on the Theme row): Duplicate, Rename…, Export…, a separator and Delete… on the person's themes, Duplicate and Export… on a ready-made one, none on System, Light and Dark; "New Theme…" and "Import Theme…" `Adw.ActionRow`s. Name and base for a new theme, rename and delete are `Adw.AlertDialog`s. `src/openemux/ui/theming.py` is the only module that sets the color scheme and paints a theme; a theme change cross-fades (`theme_crossfade.py`, `.theme-fade-host`).
**States:** the card in use gets `.ready-theme-current` (2 px accent outline at -2 px) on `.ready-theme-card` (flat button, padding 6 px, radius 12 px).
**Default:** a new install starts on **OpenEmux** (issue 1597), the project's own ready-made theme (the website's palette, no background picture), listed first among the ready-made ones, with OpenEmux in the "Dark theme" slot too, so the header toggle goes from it to Light and back. An existing config keeps what it holds. Screens and captures that want the app's own look use it; the lookbook's base images stay on plain Dark and Light, which every theme starts from.

![Settings, Interface group with theme cards](img/desktop/theme-picker.webp)
![The main window in the OpenEmux theme, a new install's look](img/desktop/window-overview.openemux.webp)

### Library backup
**For:** the whole library in one file, and back (issue 1461, [format](../library-backup.md)).
**Built from:** the "Library Backup" group of Settings > System: `Adw.ActionRow`s with a prefix icon and `go-next-symbolic`, a description that says what is left out. The flow is `LibraryBackupFlow` (`src/openemux/ui/library_backup.py`), one for both layouts: Settings closes, the task banner shows the work with Cancel, an `Adw.AlertDialog` shows the counts and the size of a backup before anything is written, and a restore opens its preview (below). "Choose Folder…" is suggested, "Replace" destructive, Cancel the default in both.
**States:** "Undo the last restore" only when there is one; "Cancel the restore" in its place while one waits for the restart. The banner's label holds the progress ("Backing up your library: 1.2 GB of 5.0 GB"): a task counted in bytes is begun with `counted=False`, which leaves the raw numbers out. A finished restore or undo that waits says so in a toast that stays. A failure is a dialog: why, then "Nothing was changed."

![Library Backup group in Settings, System](img/desktop/library-backup-rows.webp)
![What a backup holds, before choosing the folder](img/desktop/library-backup-ask.webp)
![The restore's preview with Replace chosen, before it copies anything](img/desktop/library-restore-ask.webp)

**Restore preview (issue 1479):** `RestorePreviewDialog(Adw.Dialog)` 560 × 680 (`src/openemux/ui/library_restore_dialog.py`), header bar with Cancel, the title "Restore Library" and the backup's date as an `Adw.WindowTitle`, and the confirm button, which follows the choice: "Replace" `.destructive-action` or "Merge" `.suggested-action`. Content: a `.boxed-list` of two radio `Adw.ActionRow`s (a grouped `Gtk.CheckButton` prefix, Replace active), a `.dim-label` with the counts and what the choice does, a `Gtk.SearchEntry` above 20 games (Ctrl+F), and the games in a `Gtk.ListView` (`GameList`, virtualized for thousands) inside a `.card` scroller: a `.heading` title per group with its count, then rows of a 32 × 44 cover (the one here, else the backup's, decoded on the cover pool), the title and a `.dim-label .caption` line "Console · what happens". No match: `Adw.StatusPage` "No games found" (`.compact`).
**States:** Replace (the games that lose their data first); Merge (what each game gets, the ones with nothing to add last); searching; no match; narrow (the lines wrap).
![The preview with Merge chosen: what each game gets](img/desktop/library-restore-merge.webp)
![The preview at 360 px](img/desktop/library-restore-narrow.webp)

### Theme card and preview
**For:** a miniature of the app in a theme's colors and shapes.
**Built from:** `ThemePreview` and `ThemeCard(Gtk.DrawingArea)` (`src/openemux/ui/theme_preview.py`, line 400): drawn with cairo, not real widgets, because libadwaita's named colors are global (header, sidebar with a selected console, three cards, the details pane with Play; grid or Table layout). Preview height 300 px (170 narrow), miniature scale 0.4 of a 1100 px reference; card image 320 px (`theme_picker.CARD_IMAGE`).

### Wallpaper rows
**For:** the user's own picture behind the theme on screen, and how much of the library color lies over it (issue 1235).
**Built from:** `WallpaperRows` (`src/openemux/ui/wallpaper_rows.py` line 45): a "Wallpaper" row with a thumbnail, "Choose…" and a reset button; a "Transparency" row (only once a picture is set) with a `Gtk.Scale` 0-90 % applied 250 ms after it rests (`TRANSPARENCY_DELAY_MS`), with a readability warning. Followed by the "Background picture" `Adw.SwitchRow` and "Picture strength" scale.

![Wallpaper and Transparency rows with a picture set, dark theme](img/desktop/wallpaper-rows.webp)

### Theme editor
**For:** creating and editing a theme: sections, one row per setting with reset-to-base, "Reset All", contrast warnings, a live preview, and a switch that paints the whole app with the draft.
**Built from:** `ThemeEditorDialog(Adw.Dialog)` 1100 × 740 (`src/openemux/ui/theme_editor.py` line 551): section list, controls and preview side by side; below `max-width: 760sp` the preview moves above the controls and the section list becomes a "Section" row. Controls: `ColorPicker` for colors, `Gtk.Scale` (160 px, `SCALE_WIDTH`) or `Gtk.SpinButton` for numbers, choices, a font row, image rows (staged copies, never the user's file), "Start from a Palette" (`PaletteArea`). Save as `.suggested-action`; Cancel restores what was on screen. Contrast is checked against WCAG AA (4.5:1 text, 3:1 `icon_color`).
**States:** dirty; contrast warning on a pair; whole-app preview on.

![Theme editor](img/desktop/theme-editor.webp)

### What a user theme may and may not change
The contract is `docs/THEME_FORMAT.md`; the CSS is generated by `src/openemux/ui/theme_css.py`, only for the keys the theme changed, so an unchanged theme paints exactly like its base. The key list and defaults are tokens: see [foundations.md](foundations.md).
- **May change:** Adwaita's named colors through `NAMED_COLORS` (window, sidebar, header bar, view, card, popover/dialog, text, accent, accent button, borders); app areas through `APP_RULES` (`.library-area`, `.game-details-view`, secondary text, sidebar selection) and `row_alt_bg_color`; corner radius (cards at the value, buttons/entries/rows at half, covers at value − 4, pills and circular buttons excluded), border width, shadow color and strength (cards and covers), icon size and color (header bar, Table header, sidebar icons), font family and scale (`window`), density (boxed-list rows 50 px, sidebar rows 36 px, `.rom-card` and `.rom-row` padding, header bar 47 px, all × factor), grid gap, card scale, sidebar width, and library/sidebar background pictures with fit, dim and blur.
- **May not change:** the cover overlays and badges (black, white and the favorite gold stay fixed so they read on any art, issue 1060); the QR code's white; the hue slider; the play overlay; Big Picture's sizes (it reads only `console_list_bg` among the Big-Picture-only keys); layout, breakpoints, which widgets exist, or any CSS outside the generated rules. A theme file carries values only, never CSS.

> **Gap D-15.** The editor's base value for `corner_radius` is 12 (`THEME_FORMAT.md`), but without a theme the app draws `.rom-card` at 10 px and `.rom-cover` at 8 px (`style.css` 6, 128). Touching the slider and putting it back on "12" therefore changes the cards, and the preview's "base" look is not the real one. **Recommended:** make the default radius in `custom_themes.THEME_KEYS` match `style.css` (or the reverse), per [foundations.md](foundations.md).

---

## Onboarding

### First boot window
**For:** the progress screen while the first start creates folders and downloads cores.
**Built from:** `FirstBootWindow(Adw.ApplicationWindow)` 640 × 480 (`src/openemux/ui/first_boot_window.py`): an `Adw.ToolbarView` with an untitled header bar and an `Adw.StatusPage` (`system-software-install-symbolic`, title from `bootstrap.title`) holding a 420 px box: a `.dim-label` subtitle, a `Gtk.ProgressBar` with percentage text, a `.caption .dim-label` status line. `bp-*` classes only matter when the app opens in Big Picture.
**States:** running; closing while running asks first (`_on_close_request`); finished.

![First boot window](img/desktop/first-boot.webp)

### Welcome tour
**For:** a slide tour on the first launch, re-openable from the primary menu and Settings > System.
**Built from:** `WelcomeAssistant(Adw.Dialog)` 900 × 640 (`src/openemux/ui/welcome.py`): a topic sidebar (`Gtk.ListBox` `.navigation-sidebar`, one row per slide with its icon) beside an `Adw.Carousel` in an `Adw.Clamp`, with `Adw.CarouselIndicatorDots`, Back/Next and a "don't show again" toggle. Slides (`SLIDES`): welcome, import, views (cycles four images every 2500 ms with a 400 ms slide), covers, shaders, shortcuts, gamepad; "oldsetup" is inserted after import when an old setup is found. Heading `.title-1`, body `.body`, illustration `.welcome-image` (radius 10 px, shadow `0 6px 18px rgba(0,0,0,0.35)`).
**States:** a slide without its image renders without it; Left/Right step, Escape closes.

![Welcome tour, first slide](img/desktop/welcome.webp)

---

## Empty states

Rule: an `Adw.StatusPage` with an icon, one line saying what is missing, and the action that fixes it. The ones in the desktop layout:
| Where | Icon | Title (en) / description | Action | File |
|---|---|---|---|---|
| Library with no consoles | `folder-download-symbolic` | "Your library is empty" / folder, import, drop | "Choose your ROM folder" (`.suggested-action .pill`), "Import files…" (`.pill`) | `window.py` 3091 |
| Search with no match | `system-search-symbolic` | no match for the query | "Clear search", "Search everywhere" | `window.py` 1202 |
| Favorites | `starred-symbolic` | `favorites.empty.*` | none | `library_pages.py` 807 |
| Recently played | `document-open-recent-symbolic` | `recent.empty.*` | none | `library_pages.py` 813 |
| All (everything filtered) | `folder-open-symbolic` | "No games here yet" / `empty.all_indexed` | none | `library_pages.py` 819 |
| Smart playlist with no match | smart playlist icon | `smart.empty.*` | "Edit rules" (`.pill .suggested-action`) | `library_pages.py` 828 |
| Playlist | playlist icon | `collections.empty.*` | none | `library_pages.py` 840 |
| Console page | `applications-games-symbolic` | "No games here yet" / the playlist file path | none | `library_pages.py` 845 |
| Save States / Screenshots | the kind's icon | per kind | none | `captures.py` 341 |
| Statistics, nothing recorded / nothing in the period | `openemux-statistics-symbolic` | `stats.empty.*` / `stats.nothing.*` | none (playing is what fills it) | `statistics_page.py` |
| Cheats | `applications-games-symbolic` | `cheats.empty.*` | Add (`.pill .suggested-action`), Import, Find codes (`.pill`) | `cheats_dialog.py` 141 |
| Share: no devices / unavailable | `network-wireless-no-route-symbolic` / `dialog-error-symbolic` | | | `share_dialog.py` 172-179 |
| Steam artwork without a key | `image-x-generic-symbolic` | `steam.art.no_key.title` | | `steam_artwork_dialog.py` 127 |

![Empty library](img/desktop/empty-library.webp)
![Statistics after clearing](img/desktop/statistics-empty.webp)

> **Gap D-01.** Most library empty states carry no action (Favorites, Recently played, All, playlists, console pages, capture pages), and the console page's description is the playlist file path, which is not "what is missing" in the user's words. **Recommended:** add the action each needs (Import to a console page, "Browse the library" from Favorites) and a sentence instead of the path when a change touches them.

> **Gap D-02.** A console page not loaded yet shows a plain `.dim-label` label "Select {console} to load playlist" (`window.py` 3078-3082), not a status page, in developer wording. **Recommended:** a spinner or nothing while loading, and the console's real empty state once loaded.

---

## Keyboard and gamepad focus

### Focus rings
**For:** showing where focus is while steering without a mouse.
**Built from:** `NavigationController._sync_focus_visibility` (`navigation.py` line 575) adds `.keynav-active` to the window for keyboard and gamepad input and removes it for the mouse. Under it: rows, list rows, buttons and sidebar rows get a 2 px `@accent_bg_color` outline at -2 px (`style.css` 572-578); grid cards get the ring on the card, never on the cell (`style.css` 107-125). GTK's own ring on grid and flow-box children is suppressed.
**States:** mouse (no custom ring), keyboard, gamepad (also drives hints and selection mode).

---

## Writing

> **Gap D-14.** Title Case is still common in labels that new code would write in sentence case: "Cover Grid", "Cartridge Grid", "Look Up Game Info", "More Import Options", "Import ROMs", "Main Menu", "Keyboard Shortcuts", "New Theme…", "Import Theme…", tab "Game Info" (while the Settings group is "Game info"), and group titles "ROMs Folder", "Console Order", "Shaders per Console", "In-Game Bar", "Game Controls", "Stick and Feedback", "Share Nearby" (`src/openemux/i18n/locales/en.py`). "Stopping..." uses three periods where every other string uses "…" (`banner.stopping`). **Recommended:** convert them when a change touches them, as [foundations.md, 8. Writing](foundations.md#8-writing) says, starting with the pairs that disagree ("Game Info" / "Game info").

> **Gap D-10.** Custom font sizes outside the 0.8-0.95em band of [foundations.md, 4. Type scale](foundations.md#4-type-scale): `.netplay-code` subtitle 1.5em, `.rating-stars` 1.2em, and `.controller-drawing-caption` an absolute 14px that ignores the user's font scale (`style.css` 293-296, 702-707, 721-723). **Recommended:** `.title-*` classes for the code and the stars, and a relative size (or `.caption`) for the drawing caption.

> **Gap D-17.** Radii in `style.css` span 5, 6, 8, 9, 10, 12, 13, 999 and 9999 px, with two spellings of a pill (`999px` and `9999px` on `button.controller-target.round`). **Recommended:** the radius scale in [foundations.md](foundations.md), and one pill value.

---

## Gaps

| ID | Title |
|---|---|
| D-01 | Library empty states without an action; console page shows a file path |
| D-02 | Unloaded console page is a dim label, not a status page |
| D-03 | BIOS notice is a custom box, not an `Adw.Banner` |
| D-04 | Three content banners can show at once, with no precedence |
| D-06 | Keyboard hint labels are hard-coded English and not macOS-aware |
| D-07 | Play glyph on hover, but a click opens details |
| D-08 | `starred-symbolic` means favorite, Play from and Personal |
| D-09 | Favorite gold and rating `@warning_color`: two star colors |
| D-10 | Font sizes outside the allowed band, one in absolute px |
| D-11 | Three ways of building menus |
| D-12 | Shortcuts window misses registered accelerators and is deprecated |
| D-13 | No dialog size scale; three dialog breakpoints |
| D-14 | Title Case and "..." left in labels |
| D-15 | Theme default corner radius differs from the unthemed app |
| D-16 | A `preferences.py` comment still counts seven pages |
| D-17 | Radius values and two pill spellings |
| D-18 | Sidebar "⋯" button shown on hover only |
| D-19 | The window does not fit 360 px; header and Preferences overflow |
