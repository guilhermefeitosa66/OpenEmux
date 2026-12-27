# Interaction patterns

This page says how OpenEmux handles the recurring moments of an interface: waiting, failing, confirming, undoing, searching, selecting, and so on.
For each pattern it names the standard on the three surfaces: the desktop window (GTK4/libadwaita), Big Picture (the TV and gamepad layout in `src/openemux/ui/bigpicture/`) and the Android app (Compose, `openemux-android/pkg/android/openemux/`).
Where the code already does it, the existing instance is the standard and the file is cited; where it does not, the heading says "(standard, no instance yet)".
The desktop uses stock libadwaita widgets as the GNOME HIG asks; the floor is libadwaita 1.5 (`src/openemux/ui/setup_import_dialog.py:128`, `src/openemux/ui/theming.py:402`), so 1.6 widgets (`Adw.Spinner`, `Adw.ButtonRow`) are not available yet.
Android uses the app's own components (`ui/Components.kt`, `ui/PadWindows.kt`) over a few Material 3 pieces; Big Picture uses its own widgets (`bigpicture/widgets.py`) and borrows the desktop's dialogs. Paths below are relative to `src/openemux/ui/` (desktop, Big Picture) or to `pkg/android/openemux/src/main/java/com/openemux/mobile/ui/` (Android).

## Summary

| Pattern | Desktop | Big Picture | Android | Instance today |
|---|---|---|---|---|
| Telling the user something | `Adw.Toast` / `Adw.Banner` / `Adw.AlertDialog` | window toasts, `widgets.Banner`, `shell.confirm` | `android.widget.Toast`, `UpdateBanner`, `Notice`, `OeConfirmDialog` | D, BP, A |
| Inline spinner | `Gtk.Spinner` (`Adw.Spinner` from 1.6) | `Gtk.Spinner` (`tasks.ProgressPanel`) | `CircularProgressIndicator`, `SyncSpinner` | D, BP, A |
| Skeleton / placeholder | card placeholder + fade in (`rom_card.py`) | same cards (borrowed grid) | `LabelShimmer` | D, BP, A |
| Progress with cancel | `Adw.Banner` with Cancel (`task_banner.py`) | `widgets.Banner` + `tasks.ProgressPanel` Stop | `ArtworkSyncPill` + sheet, `LaunchingOverlay` Cancel | D, BP, A |
| Error with retry | `Adw.StatusPage` + pill button, `Adw.Banner` Retry | splash error + Close/Log | `Notice(DANGER)`, `EmptyState` action | D, BP, A |
| Offline / network failure | `Adw.Banner` (assets), StatusPage (cheats), toast | toast only | paused pill (`SyncPause.Offline`) | D (partial), BP (partial), A |
| Destructive confirmation | `Adw.AlertDialog` + `DESTRUCTIVE` | `shell.confirm` (`Adw.AlertDialog`, `.bp-dialog`) | `OeConfirmDialog` (M3 `AlertDialog`) | D, BP, A |
| Undo toast | `Adw.Toast` + button "Undo" | none | none (no snackbar) | D only |
| Multi-step flows | `Adw.NavigationView`, `Adw.Carousel` | `BigPage` stack (`Adw.NavigationView`) | screens + `ModalBottomSheet` | D, BP, A |
| Forms and validation | `Adw.EntryRow` + `.error` | `TextEntryPage` (OSK) | `OeTextField(isError)` | D, BP, A |
| Search with results / no result | `Gtk.SearchEntry` + `Adw.StatusPage` | OSK search + the same StatusPage | `SearchField` + `EmptyList` | D, BP, A |
| First-run / onboarding | `Adw.Carousel` tour, `Adw.Banner`, tip bar | `HintBar`, Settings rows | `SetupScreen`, gamepad hint row | D, BP, A |
| Notifications / badges | `.log-badge`, card badges, `Gio.Notification` | `make_badge` | `StatusBadge`, `TransferChip`, system notification | D, BP, A |
| Long lists / lazy loading | `Gtk.GridView` + `GroupedScroll` | borrowed grid | `LazyVerticalGrid` / `LazyColumn` / `LazyRow` | D, BP, A |
| Pagination | Steam artwork strips (`_Strip.load_next`) | the same dialog | none | D, BP |
| Drag and drop | `Gtk.DragSource` / `Gtk.DropTarget` | `OrderedRow` Left/Right (no drag) | long-press `reorderGestures` | D, BP, A |
| Selection mode / bulk actions | selection bar (`Gtk.Revealer`) | "Select" on the pad | `SelectionBar` | D, BP (partial), A |
| Large screens | `Adw.NavigationSplitView` + `Adw.Breakpoint` | scale from window height | `WindowLayout` size classes | D, BP, A |
| Right-to-left | none | none | one RTL focus rule | no RTL locale |
| Reduced motion | `.animated` class, Adw animations | `nav.set_animate_transitions` | `areAnimatorsEnabled`, `ANIMATOR_DURATION_SCALE` | D, BP, A |
| Long-running background tasks | `TaskBanner` registry | mirrored banners | sync pill + sheet | D, BP, A |
| Permission prompts | none needed | none needed | `POST_NOTIFICATIONS` once, SAF pickers | A |
| External links | `Gtk.UriLauncher` (`_open_uri`), `Gtk.LinkButton` | same window methods | `LocalUriHandler.openUri` | D, A |

---

## Telling the user something

**For:** choosing the one right surface for a message. **Use when / not when:** the rule (rule 4 of the [lookbook](LOOKBOOK.md#the-rules)): something happened and needs no answer is a toast; something is still true or still running is a banner; the user has to decide, or the action destroys something, is an alert dialog.

| Situation | Desktop | Big Picture | Android |
|---|---|---|---|
| Happened, no answer | `Adw.Toast` through `window._toast(text, timeout)` (`window.py:2601`), default 3 s | the same window toast; Big Picture pages call `win._toast` (`bigpicture/details.py:511`, `bigpicture/settings_input.py:413`) | `android.widget.Toast` (34 calls, for example `ImportFlow.kt:184`); a custom pill for "Labels ready", 3 s (`ArtworkSync.kt:248`, `delay(3000)` at line 259) |
| Still true / running | `Adw.Banner` at the top of the content (`window.py:1170-1197`) | `widgets.Banner` in `banners.TaskBanners` on the Shelf and games pages | `UpdateBanner` (`UpdateBanner.kt:54`), `ArtworkSyncPill` (`ArtworkSync.kt:92`), inline `Notice(kind)` (`BackupScreen.kt:216`) |
| Decide / destroys | `Adw.AlertDialog` | `shell.confirm` (`bigpicture/shell.py:845`) | `OeConfirmDialog` (`PadWindows.kt:63`) |

**Built from:** desktop toast title is Pango markup, so text that carries user data must be escaped (`window._core_toast` does it, `window.py:895-898`). Banners: one `Adw.Banner` per concern (tasks, update, covers, assets), never a shared one for unrelated notices (`window.py:1175-1177`).
**States:** toast with button (Undo, Play, Show log, Open Preferences), see "Undo toast"; banner with or without button; alert with default and close response on the safe answer.

> **Gap P-01.** Toasts that carry a game name are not escaped: `_toast` (`window.py:2601`), `_toggle_favorite_from_ui` (`window.py:3938-3943`) and `_remove_cover_for_rom` (`window.py:4018`) pass names straight into the markup title, while `_core_toast` escapes because "text like `<urlopen error ...>` would leave the toast blank" (`window.py:895-898`). A name with `&` or `<` breaks the toast. **Recommended:** escape in `_toast`/`add_toast` once, for every caller.

> **Gap P-02.** Android has two toast looks: the system `Toast` (no action, system styling) and the app's own pill (`Modifier.toastPill()`, `ArtworkSync.kt:240`), and no Material 3 `Snackbar` anywhere (`Snackbar` not found in code). **Recommended:** one in-app toast composable (the pill, or an M3 `Snackbar` in `SnackbarHost`) that can carry an action, used for every "happened" message.

## Loading

### Inline spinner
**For:** a short wait of unknown length, in place of the thing that is loading. **Use when / not when:** the wait is under a few seconds or has no total; not when a total is known (use a progress bar).
**Built from:**
- Desktop: `Gtk.Spinner` (the libadwaita floor is 1.5; move to `Adw.Spinner` when it reaches 1.6). Instances: the play button of a card while the game starts (`rom_card.py:485`, class `.play-icon`), the cheat list "loading" stack page, 32x32 (`cheat_codes.py:120`), Share nearby "searching" (`share_dialog.py:192`), achievements (`achievements_section.py:249`), the core check in Preferences (`preferences.py:2954`).
- Big Picture: `Gtk.Spinner` 32x32 in `tasks.ProgressPanel` when the task has no total (`bigpicture/tasks.py:52-57`).
- Android: M3 `CircularProgressIndicator`, 18 dp, stroke 2 dp, in `Oe.AccentText` (`AppNav.kt:678`), and the app's `SyncSpinner` (Canvas arc, 1000 ms per turn, `ArtworkSync.kt:290`).
**States:** spinning; hidden when done (never left visible and stopped).

### Skeleton or placeholder
**For:** keeping the layout stable while art loads. **Use when / not when:** a list or grid whose items arrive before their images.
**Built from:**
- Desktop: the card shows a placeholder box until the cover arrives (`rom_card.py:435-460`, `_build_placeholder`), then fades the cover in over 280 ms with `Adw.TimedAnimation` (`rom_card.py:1836-1842`).
- Big Picture: the same cards (the games page borrows the window's grid, `bigpicture/games.py:159`).
- Android: `LabelShimmer`, a 1400 ms horizontal sweep, "distinct from the blank no-art label" (`ArtworkSync.kt:314-330`).
**States:** placeholder, loaded, no art (a distinct blank, never the shimmer forever).

### Progress with cancel
**For:** a task with a known total or one the user may want to stop. **Use when / not when:** longer than a few seconds; a background task goes to the task banner (see "Long-running background tasks"), a foreground one to its own dialog page.
**Built from:**
- Desktop, background: `Adw.Banner` title "Label (3/10) (+1)" and a "Cancel" button while the task can be interrupted, "Stopping..." after it is pressed (`task_banner.py:115-143`). The button label can be renamed ("Stop" for the running game, `task_banner.py:58-60`). `Adw.Banner` cannot hold a bar, so the count is in the title.
- Desktop, foreground: `Gtk.ProgressBar` in the dialog (first boot `first_boot_window.py`, share transfer `share_pages.py:148-156`), and closing during a transfer asks first (`share_pages.confirm_cancel`, `share_pages.py:159`).
- Big Picture: `widgets.Banner` with a `Gtk.ProgressBar` under the title (`bigpicture/widgets.py:490-532`); A on it offers Stop (`banners.py` docstring); `tasks.ProgressPanel` has a destructive "Stop" button (`bigpicture/tasks.py:58`).
- Android: M3 `LinearProgressIndicator`, determinate when the total is known, indeterminate otherwise (`AppNav.kt:682-683`, `share/ShareScreen.kt:222-224`); `LaunchingOverlay` has a Cancel `SecondaryButton` (`AppNav.kt:685`); a transfer asks before cancelling (`CancelTransferDialog`, `share/TransferViews.kt:146`).
**States:** determinate, indeterminate, cancelling, done (banner hides).

![Cover sync running in the progress banner with Cancel](img/patterns/task-banner-cancel.webp)
![Big Picture Shelf with the task banner and its progress line](img/patterns/bp-task-banner.webp)

## Error with retry

**For:** something failed and trying again may work. **Use when / not when:** the failure blocks a page or a feature (full status page) or a background job (banner); a one-off failure of a single action is a toast.
**Built from:**
- Desktop, page level: `Adw.StatusPage` with an icon, title and a `.pill.suggested-action` button (`cheat_codes._status_page`, `cheat_codes.py:59-68`; failed download page with `network-wireless-no-route-symbolic` and "Retry", lines 105-108).
- Desktop, background: `Adw.Banner` with a "Retry" button (`assets_banner`, `window.py:1191-1197`).
- Desktop, inline: a part of a dialog that failed while the rest works says so where it is, a `.dim-label` icon and sentence with a plain "Retry" `Gtk.Button` (not `.suggested-action`, which stays the dialog's own action): the strips of "Steam Artwork…" (`steam_artwork_dialog._Strip._error`, issue 1294).
- Desktop, setup: an activatable `Adw.ActionRow` "retry" in Preferences (`preferences.py:2937-2945`).
- Big Picture: a failed launch shows the reason on the splash with the log one button away and Close focused (`bigpicture/splash.py:111-121`), not a toast.
- Android: `Notice(text, NoticeKind.DANGER)` with an assertive live region (`BackupScreen.kt:216-230`); the launch error screen "with a way on" (`AppNav.kt`, comment above line 690).
**States:** error (icon + one sentence + the action), retrying (spinner or banner), recovered.

## Offline and network failure

**For:** telling the user the network is the cause, and what will happen. **Use when / not when:** any feature that downloads (cores, covers, labels, cheats, achievements, metadata).
**Built from:**
- Desktop: bootstrap downloads fall back to a persistent banner that says what will be fetched later, with Retry (`window.py:1191-1197`, string `banner.assets.failed`); cheats show a failed StatusPage (above); single requests toast with "Check the connection" (`toast.core_download_failed`, `achievements.toast.failed` in `i18n/locales/en.py`).
- Big Picture: window toasts only.
- Android: the artwork sync pauses and the pill says so ("paused, offline", `SyncPause.Offline`, `ArtworkSync.kt:85-88`), in a paused color.
**States:** online, paused offline, failed with retry.

> **Gap P-03.** The desktop cover sync has no offline state: `core/cover_sync.py` has no offline detection, and a run without network ends in `toast.sync_done` with "{errors} missed" (`window.py:4717`), while Android pauses with "paused, offline". **Recommended:** detect offline as Android does and keep the banner up with a Retry button.

> **Gap P-04.** Big Picture mirrors only the task and update banners (`bigpicture/banners.py:36-53`): the covers banner and the "could not be downloaded, Retry" assets banner (`window.py:1184-1197`) never reach the TV layout. **Recommended:** mirror every desktop banner in `TaskBanners`, A doing what the banner button does.

## Destructive confirmation

**For:** an action that deletes or cannot be undone. **Use when / not when:** the file or data is lost or hard to recover; not when an Undo toast can restore it (prefer Undo).
**Built from:**
- Desktop: `Adw.AlertDialog`, cancel response first, the destructive one with `Adw.ResponseAppearance.DESTRUCTIVE`, `set_default_response("cancel")` and `set_close_response("cancel")`. Every destructive dialog follows this (for example `window._confirm_delete_roms`, `window.py:4130-4145`; `captures.py:260`; `theme_picker.py:590`; `console_folders.py:368`). A "keep going" alert names the safe answer "keep" (`share_pages.py:159-168`, `first_boot_window.py:97-99`).
- Big Picture: `shell.confirm(heading, body, confirm_label, on_confirm, destructive=True)`, an `Adw.AlertDialog` with `.bp-dialog`, the safe answer focused, B as Cancel (`bigpicture/shell.py:845-859`); the desktop's alerts are drawn bigger under `.big-picture dialog.alert` (`bigpicture/theme.py:1227-1240`). Settings asks before anything that cannot be undone "because on a pad A and Y are a thumb's width apart" (`bigpicture/settings.py` docstring).
- Android: `OeConfirmDialog`, an M3 `AlertDialog` with two `TextButton`s, the confirm one in `Oe.Danger`, gamepad focus landing on dismiss first (`PadWindows.kt:56-90`).
**States:** open with focus on the safe answer; Escape / B / scrim tap closes as cancel.

![Delete game confirmation with the red Delete response](img/patterns/delete-confirm.webp)
![Big Picture confirmation, Cancel focused](img/patterns/bp-confirm.webp)

> **Gap P-05.** Android's `OeConfirmDialog` always paints the confirm button in `Oe.Danger`, including non-destructive confirmations such as importing a game file that replaces nothing (`detail_files_import`, `GameFilesCard.kt:186-191`). The desktop and Big Picture switch to `SUGGESTED` for those (`bigpicture/shell.py:851-854`). **Recommended:** a `destructive: Boolean` parameter, accent color when false.

> **Gap P-06.** The pause menu's own confirmations (Restart, Quit) are built in `PauseMenuWindow._ask` without the `.bp-dialog` class that `shell.confirm` adds (`bigpicture/pause_menu.py:377-386` vs `bigpicture/shell.py:847`). **Recommended:** route both through one helper.

## Undo toast

**For:** a change that is easy to reverse and should not ask first. **Use when / not when:** bulk edits, moves, restores; not for a file deletion that has no undo path (confirm instead).
**Built from:** desktop `Adw.Toast` with `set_button_label(t("...undo"))` and a `button-clicked` handler that reverts: folder move, 10 s (`console_folders.py:290-294`); bulk metadata, `UNDO_TIMEOUT = 10` (`library_metadata.py:55`, 461-463); save copy restore, 8 s (`save_history_ui.py:259-264`). Other toasts with an action: "Play" after opening a file, `PLAY_TOAST_TIMEOUT = 8` (`open_files.py:28`, 90-92), "Show log" (`game_session.py:918-923`).
**States:** shown with button; dismissed by timeout; after Undo, a short confirmation toast ("folders.undone", `console_folders.py:283`).

![Bulk metadata edit on three games: the "3 games changed" toast with Undo](img/patterns/undo-toast.webp)

> **Gap P-07.** Undo windows differ: 10 s for folders and bulk metadata, 8 s for a save restore. **Recommended:** one constant (10 s) for every Undo toast.

> **Gap P-08.** Removing a cover or label neither asks nor offers Undo: `_remove_cover_for_rom` deletes the file and shows a plain 3 s toast (`window.py:4013-4020`). **Recommended:** an Undo button on that toast (keep the file until the toast goes), like the other reversible edits.

> **Gap P-09.** Big Picture restores a save copy with a plain toast (`bigpicture/details.py:556-560`) where the desktop offers Undo, and Android has no undo toast at all (no action-capable toast, see P-02). A desktop toast button cannot be reached with the pad either (no pad route to `Adw.Toast` buttons found in code). **Recommended:** in Big Picture, put Undo on the hint bar (for example Y) while the toast is up; on Android, a snackbar with an action.

## Multi-step flows and wizards

**For:** a task in ordered steps. **Use when / not when:** three or more steps or a choice that changes the next step; one question is an alert.
**Built from:**
- Desktop: `Adw.NavigationView` pages inside an `Adw.Dialog` (setup import, `setup_import_dialog.py`; share, `share_dialog.py`; cheats, `cheats_dialog.py`); the welcome tour is an `Adw.Carousel` with `Adw.CarouselIndicatorDots`, Back/Next and a topic sidebar (`welcome.py:1-12`, 94, 331); the first boot is a progress window with a "quit?" alert (`first_boot_window.py:97`).
- Big Picture: pushed `BigPage`s on the shell's `Adw.NavigationView` (`bigpicture/shell.py:535`), crumbs on top (`widgets.crumb`), B pops; the input capture is a scrim card with a countdown (`bigpicture/settings_input.py` docstring).
- Android: full screens and `ModalBottomSheet` through `PadWindows.kt` (sheet root with its own pad scope), for example `SetupScreen.kt` ("the steps, the progress, what went wrong and the button", line 136) and `CarryOverScreen.kt`.
**States:** current step, back, done, failed step (with retry).

## Forms and validation

**For:** text the user types. **Use when / not when:** names, addresses, keys, patterns.
**Built from:**
- Desktop: `Adw.EntryRow` in `Adw.PreferencesGroup`; invalid input adds `.error` to the row; a live check writes the reason in a status row subtitle (`bulk_metadata_dialog.py:344-350`) or the row's own subtitle (`theme_editor.py:529-533`).
- Big Picture: `TextEntryPage`, the on-screen keyboard over one value, Done hands it back, Cancel or B drops it (`bigpicture/chooser.py:143-190`, `bigpicture/osk.py`).
- Android: `OeTextField(isError = ...)`, a 1.5 dp border in `Oe.Danger` when in error, accent when focused (`Components.kt:565-680`); used live (`CartColorSheet.kt:150`, `JoinScreen.kt:220-229`, `RenameSheet.kt:107`).
**States:** empty, typing, invalid (red border or `.error` + reason), valid, saving (read-only, `SettingsScreens.kt:835`).

> **Gap P-10.** Desktop validation has two timings: the smart playlist name is only marked `.error` after Save, with a toast as the explanation (`smart_playlists.py:683-687`), while the bulk metadata pattern and the theme editor check as the user types and explain inline. **Recommended:** validate live, explain in the row (subtitle or a status row), keep Save insensitive while invalid.

## Search

**For:** narrowing the library. **Use when / not when:** any list long enough to scroll.
**Built from:**
- Desktop: `Gtk.SearchEntry` in an `Adw.SearchBar`; no result shows an `Adw.StatusPage` (`system-search-symbolic`, "No games match “{query}”") over the page with two pill buttons, "Clear search" and the suggested "Search everywhere" when another scope would match (`window.py:1199-1220`, 4868, 4895-4901). Other searchable lists follow the icon (`captures.py:342`, `cheat_codes.py:115`).
- Big Picture: the OSK in search mode slides up and filters as letters go in, Done lands on the first match (`bigpicture/osk.py` docstring, `shell.py:639-683`); the heading says "Searching for …" (`bigpicture/games.py:394-398`); no result is the same desktop StatusPage, because Big Picture borrows the window's content overlay that holds it (`window.py:1238-1241`, `bigpicture/games.py:159-166`).
- Android: the app's `SearchField` (44 dp, 14 dp corners, `LibraryScreens.kt:2308`); no result is `EmptyList` with "Nothing found for “{query}”." (`library_no_results`) (`LibraryScreens.kt:2250-2265`).
**States:** empty query, results, no result (with a way out).

![Search with no result, Clear search and Search everywhere](img/patterns/search-no-result.webp)

> **Gap P-11.** Android's no-result state is one line of text with no way out for a query (`EmptyList`, `LibraryScreens.kt:2252-2264`): only the filter case gets a "clear" button. The desktop offers "Clear search" and "Search everywhere". **Recommended:** a Clear search button (and search all consoles when scoped).

## First-run and onboarding hints

**For:** teaching the app without blocking it. **Use when / not when:** first launch and the first time a feature matters; never a modal for a tip.
**Built from:**
- Desktop: the welcome tour (`welcome.py`, `Adw.Dialog` + `Adw.Carousel`, with a "Show on startup" switch); after the first scan an `Adw.Banner` offers the covers (`covers_banner`, `window.py:1184-1189`); a quiet tip bar under the content, "deliberately not an Adw.Banner" (`window._build_tip_bar`, `window.py:1898-1903`, `.tip-bar`, `.hint-key`); empty states that say what to do (`library_pages._empty_page_for`, `library_pages.py:803-850`).
- Big Picture: the `HintBar` always says what each button does now (`bigpicture/widgets.py:310`, `shell.hints_for`); the tour is reachable from Settings (`bigpicture/settings.py:1075-1083`).
- Android: `SetupScreen.kt`; the gamepad hint row (`LibraryScreens.kt:186`); `EmptyState` with an action (`Components.kt:813-829`).
**States:** shown once, dismissed, re-openable from settings.

![Welcome tour on its first slide](img/patterns/welcome-tour.webp)

## Notifications and badges

**For:** a count or a state on an item, and news while the app is in the background. **Use when / not when:** a badge for a state the user acts on later; a system notification only for something that needs an answer while the window is not in front.
**Built from:**
- Desktop: `.log-badge` on the Log button, the count of errors since last seen (`window.py:1963-1966`, `log_panel.py:153`); card badges `.favorite-badge`, `.resume-badge`, `.status-badge`, `.achievements-pill` (`style.css:198`, 470, 481, 509); `Gio.Notification` for an incoming share offer (`share_coordinator.py:395-397`).
- Big Picture: `widgets.make_badge` (`bigpicture/widgets.py:284`).
- Android: `StatusBadge` (`PlayStatusViews.kt:70`), `ConsoleBadge` (`AppNav.kt:809`), `TransferChip` (`share/TransferChip.kt`), and system notifications for share (permission below).
**States:** hidden at zero, count, cleared when seen.

## Long lists and lazy loading

**For:** libraries of thousands of games. **Use when / not when:** any list that can grow without bound.
**Built from:**
- Desktop: `Gtk.GridView` over a filtered list model, "a screenful of widgets rather than one per game" (`grid.py` docstring); grouped pages put far groups to sleep (`grouped_scroll.py`, issue 899).
- Big Picture: the borrowed desktop grid; short fixed lists (Recent, 12 rows, `bigpicture/recent.py`) and choosers are plain boxes.
- Android: `LazyVerticalGrid` (`LibraryScreens.kt:224`, `DetailScreen.kt:780`), `LazyColumn` (`AchievementsViews.kt:373`), `LazyRow` (`LibraryScreens.kt:590`).
**States:** loading items (placeholder), loaded, empty.

### Long settings lists: fold the groups
A settings page with many groups of several rows each, where the player comes for one group, folds every group to a header that opens on a tap or A, rather than scrolling through every row. Everything starts folded, except the group the page was opened for; an action taken inside a group keeps it open.
- Android: `CollapsibleCard` (`ui/CollapsibleCard.kt`, issue 1422), in Settings › BIOS ([android.md](android.md#collapsiblecard)).
- Desktop: not used; the desktop BIOS page is a preferences page. The libadwaita equivalent is `Adw.ExpanderRow`.

### Pagination
No library surface pages its lists; everything scrolls with virtualized views. Keep it that way: a library is browsed, not paged. When a remote source returns pages, load the next page when the list's end comes into view and show an inline spinner as the last row, never "Page 2" buttons.
- Desktop: the strips of "Steam Artwork…" load SteamGridDB's next page as they are scrolled to their end, a `Gtk.Spinner` as the last item (`steam_artwork_dialog._Strip`, issue 1294).

## Drag and drop

**For:** reordering and bringing files in. **Use when / not when:** always with a non-drag alternative (keys, menu, pad).
**Built from:**
- Desktop: console sidebar and Preferences lists reorder with `Gtk.DragSource`/`Gtk.DropTarget`, a drop line above or below, plus Alt+Up/Alt+Down and a row menu (Move to Top/Up/Down/Bottom) (`reorderable_rows.py` docstring, `console_sidebar.py:420`); files dropped on the window import (`import_flow.install_drop_target`, `import_flow.py:50-65`), the banner borrowed for the drop hint (`task_banner.show_notice`); artwork dropped on the details dialog (`game_details_artwork.py`).
- Big Picture: no drag; `OrderedRow` moves a row with Left/Right (`bigpicture/settings.py:249-268`).
- Android: long press then drag on the shelf with haptic feedback, plus accessibility actions Move up / Move down (`LibraryScreens.kt:330-360`, `reorderGestures` at 455, `ShelfLayout.reorderTarget`).
**States:** idle, dragging (dimmed source, drop line), drop accepted, drop refused.

## Selection mode and bulk actions

**For:** acting on many games at once. **Use when / not when:** any library grid or list.
**Built from:**
- Desktop: click, Ctrl/Shift, rubber band and Ctrl+A over one `SelectionModel` (`grid_selection.py`); a bottom bar revealed while something is selected: count, Select all, Sync covers, Edit (bulk metadata), Share (`.raised`), Delete (`.destructive-action`), clear (`window._build_selection_bar`, `window.py:1785-1849`), built as a `Gtk.Revealer` around a `.toolbar` box.
- Big Picture: the grid hint "Select" (`bigpicture/games.py:480`) and Share acting on the selection (`bigpicture/shell.py:861-869`).
- Android: `RomSelection` (long press or Start enters, deselecting the last ends it, `Selection.kt`); `SelectionBar` at the top with Share, Color, Status and a red Trash (`LibraryScreens.kt:1530-1555`); Back clears (`LibraryScreens.kt:1041`).
**States:** off, some selected (count), all selected.

![Selection bar with three games selected](img/patterns/selection-bar.webp)

> **Gap P-12.** Big Picture can select but shows no bulk actions: the desktop selection bar is a bottom bar of the window's toolbar (`window.py:1249`), which Big Picture does not borrow (it takes only `content_overlay`, `bigpicture/games.py:159-166`); only Share uses the selection. **Recommended:** a pad bar like Android's `SelectionBar`, its actions on the hint bar.

> **Gap P-13.** Four of the selection bar's labels are set once and never registered for retranslation (`select_all_button`, `sync_button`, `selection_metadata_button`, `delete_button`, `window.py:1800-1825`), while the Share label is (`_translatable`, line 1813). **Recommended:** register them like Share.

## Large screens and tablets

**For:** using the room. **Use when / not when:** every screen that can be wider than a phone.
**Built from:**
- Desktop: `Adw.NavigationSplitView`, the window collapsing at `max-width: 550sp` (`window.py:395`); dialogs with their own `Adw.Breakpoint` (`game_details.py:146`, `bulk_metadata_dialog.py:150`).
- Big Picture: one scale factor, window height over 1080 times the text size preference (`bigpicture/theme.py` docstring, `scale_for`).
- Android: `WindowLayout` with Material 3 size classes (width Compact < 600 dp <= Medium < 840 dp <= Expanded), foldable postures, and decisions by width: `splitSettings`, `libraryPane` (Expanded only), `twoColumnDetail`, `landscapeDetail` (`WindowLayout.kt:9-95`); text columns capped at 640 dp (`Modifier.readingWidth`, `Components.kt:833`).
**States:** compact, medium, expanded; tabletop and book postures (Android).

## Right-to-left readiness (standard, no instance yet)

No right-to-left locale ships (desktop `i18n/locales/`: de, en, es, fr, ja, pt_BR, ta, zh_CN; Android `res/values-*`: the same set). The standard: let GTK and Compose mirror the layout (`Gtk.Label` `xalign` and box order follow the text direction; Compose uses `start`/`end`), use direction-aware icons (`go-next-symbolic` style) and never left/right in code. Android already resolves "row end" from `LocalLayoutDirection` (`LibraryScreens.kt:1897`). `android:supportsRtl` was not found in the app's manifest.

> **Gap P-14.** Big Picture draws direction as literal glyphs: "‹"/"›" around number rows (`bigpicture/widgets.py:113-118`), the banner and file browser chevrons (`widgets.py:133`, 515, `file_browser.py:43`) and the crumb separator (`widgets.crumb`, line 597). **Recommended:** symbolic `go-previous`/`go-next` icons, which GTK flips in RTL.

## Reduced motion

**For:** honoring the system's "reduce animations". **Use when / not when:** every animation, loop and auto-advance.
**Built from:**
- Desktop: libadwaita animations and stack transitions follow `gtk-enable-animations` on their own; app CSS transitions live under `.animated`, which the window carries only while the setting is on (`window._sync_animations_class`, `window.py:3772-3782`, `style.css:10-15`); the theme crossfade checks the setting (`theme_crossfade.py:47`).
- Big Picture: `nav.set_animate_transitions(animate)` from the same setting (`bigpicture/shell.py:214-217`).
- Android: the theme fade checks `ValueAnimator.areAnimatorsEnabled()` (`ThemeFade.kt:39`); the game name reads `ANIMATOR_DURATION_SCALE` (`GameName.kt:45-52`).
**States:** animated, still.

> **Gap P-15.** The welcome tour's slideshow advances every 2500 ms on a timer whatever the setting (`welcome.py:59`, 302-315): with animations off the slide still changes by itself. **Recommended:** no auto-advance when `gtk-enable-animations` is off.

> **Gap P-16.** `.achievements-pill` has `transition: opacity 150ms` outside `.animated` (`style.css:509-516`), against the file's own rule at `style.css:10-15`. Android's `SyncSpinner` and `LabelShimmer` are infinite transitions with no explicit check of the setting (`ArtworkSync.kt:290`, 316). **Recommended:** move the transition under `.animated`; on Android, show a still shimmer and a static icon when animators are off.

## Long-running background tasks

**For:** work that outlives the action that started it (scan, cover sync, import, core download, the running game). **Use when / not when:** the user can keep browsing meanwhile.
**Built from:**
- Desktop: `TaskBanner`, a registry of tasks rendered on one `Adw.Banner`: the first task's label, its count, "(+N)" for the others, Cancel while interruptible (`task_banner.py`); starting a second scan or sync while one runs toasts "already running" (`window.py:4222`, 4542).
- Big Picture: the same registry read by `TaskBanners.sync` (`bigpicture/banners.py:36`), and the cover sync page's `ProgressPanel` (`bigpicture/tasks.py:25-103`).
- Android: `ArtworkSyncPill` (covers first, then labels, paused state) opening a sheet with one row per job (`ArtworkSync.kt:92-230`); the emulator downloads pill and sheet (`SetupScreen.kt:57-60`).
**States:** running (count or bar), several (+N), cancelling, paused (Android), done (a toast with the result).

## Permission prompts (Android)

**For:** asking for a runtime permission at the moment it is needed. **Use when / not when:** only when a feature cannot work without it; files go through the system pickers, which need no permission.
**Built from:** `POST_NOTIFICATIONS` asked once, the first time a share screen opens, on Android 13+, remembered in `share_notif_asked` (`share/ShareScreen.kt:375-390`); files through Storage Access Framework contracts (`OpenDocument`, `OpenMultipleDocuments`, `OpenDocumentTree`, `CreateDocument`, for example `SettingsScreens.kt:984-987`, `BackupScreen.kt:93-96`). Desktop and Big Picture ask for nothing (portals and `Gtk.FileDialog` / the pad browser).
**States:** not asked, asked once, granted, denied (the feature still works, without notifications).

## External links

**For:** opening a web page or a folder outside the app. **Use when / not when:** documentation, an account key page, a release download.
**Built from:**
- Desktop: `window._open_uri(uri)` with `Gtk.UriLauncher` and a toast on failure (`window.py:945-954`); used by the update banner, the agents docs row, achievements and the log panel (`preferences.py:3528`, `achievements_section.py:441`, `log_panel.py:316`). Folders open with `Gio.AppInfo.launch_default_for_uri` (`window.py:3464`).
- Big Picture: the same window methods.
- Android: `LocalUriHandler.current.openUri` wrapped in `runCatching` (`UpdateBanner.kt:56`, 101).
**States:** opened, failed (toast).

> **Gap P-17.** `_open_uri` reports every failure as "Could not open the download page" (`window.py:952-954`, `toast.update.open_failed`), also for the docs, achievements and log links. **Recommended:** a generic "Could not open the link" string, or one per caller.

> **Gap P-18.** Two link mechanisms on the desktop: `Gtk.LinkButton` rows in Preferences (`preferences.py:3039`, 3230) open links without `_open_uri`'s failure toast and logging. **Recommended:** route them through `_open_uri`.
