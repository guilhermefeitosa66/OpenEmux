# Play status: mark each game Playing, Beaten, Completed, Dropped…

## What

A retro library grows faster than anyone plays it. OpenEmux knows what you played and for how long. It doesn't know what you *finished*, what you're in the middle of, or what you gave up on.

Other frontends keep a play status per game. LaunchBox (13.22) has one, Playnite has one, Backloggd is built around one. You mark a game "Playing" or "Beaten", and the library can sort and filter on it. That's what turns a pile of ROMs into a backlog you can work through.

OpenEmux has the pieces around it: a rating and notes per game (#1023), play time (#910), and RetroAchievements progress (#1026). RetroAchievements even tells us when a game is beaten or mastered. The app fetches that answer today and throws it away.

## What was checked

On `develop` at ba7e10c (2026-12-07):

- **Game metadata** (`core/game_metadata.py`): the personal group has `rating` and `notes`. No status, completed or backlog field.
- **Play history** (`core/play_history.py`): last played, play count, play time. Nothing about progress.
- **RetroAchievements**: `achievements.cell.mastered` labels the achievements pill when every achievement is unlocked. That's a count, not a stored status, and nothing else reads it.
- **Big Picture filter chips** (`core/library_facets.py`): Favorites, Has save state, Missing artwork, Never played, Has achievements. No status.
- **Source search** for `play_status`, `backlog`, `beaten`, `completion`: only bootstrap state and the mastered pill.
- **Issues and PRs**, open and closed: nothing for "play status", "beaten", "backlog", "completion" or "dropped". "playnite" and "launchbox" only turn up #927 (Android sort with an "unplayed" order), #910, #913, #1024 and #1164, none about a status.

## Proposal

### The statuses

One status per game, or none. Proposed set:

| Status | Means |
|---|---|
| *(none)* | Not set. The default for every game. |
| Want to play | On the backlog. |
| Playing | Started, still going. |
| Beaten | Reached the ending, or the main goal. |
| Completed | Did everything you meant to do in it. |
| Mastered | Every RetroAchievements achievement, in hardcore. |
| Dropped | Stopped, not coming back. |

Why these:

- **No "Unplayed" value.** "Never played" already exists, from play history (the Big Picture chip). A status that duplicates it would go stale the first time you play.
- **Beaten, Completed and Mastered** follow RetroAchievements' own award kinds. RA reports exactly four: `beaten-softcore`, `beaten-hardcore`, `completed` (every achievement, casual) and `mastered` (every achievement, hardcore). LaunchBox uses the same three.
- **Dropped** lets a game leave the backlog without guilt. Backloggd calls it "Abandoned".
- **Left out:** LaunchBox's "Won't play", "Continuous" (endless games) and "Paused"; Backloggd's "Shelved" and "Retired". See the open questions.

### Where it's set

- **Game details → Personal**: a "Status" row with a dropdown, next to the rating.
- **Right-click menu**: a "Status" submenu with the choices as radio items, like Core and Shader. It works on a multi-selection too.
- **Bulk edit** (#1029, #1087): a Status row, like Rating.
- **Big Picture**: the same choices from the game's menu, with a pad.
- **MCP**: `set_metadata` gains a `status` field (it lists every metadata field already).

### Where it shows

- **Card**: a small badge for Playing, Beaten, Completed, Mastered and Dropped, with an accessible name (#915). Nothing for no status or Want to play, so an untouched library looks exactly as it does today.
- **Table view**: a Status column, sortable.
- **Sort by**: a "Status" order. Playing first, then Want to play, no status, Beaten, Completed, Mastered, Dropped.
- **Big Picture**: a "Playing" filter chip, and the status in the game's detail line.
- **Game details → Summary**: the status, with the date it was set.

A sidebar entry or ready-made collections ("Playing", "Backlog") belong with smart collections (guilhermefeitosa66/OpenEmux#1170). Status becomes one of their rules: "status is Playing", "status is Want to play".

### Suggestions, never overwrites

Two sources can set a status by themselves:

1. **The first session.** When a game with no status is played for the first time (a real session, not a crash at start), it becomes Playing. Playnite does the same: a game with play time and no status (or its default one) gets its "Played" status.
2. **RetroAchievements awards.** The library already calls `GetUserCompletionProgress` for the progress pill. Each row also carries `HighestAwardKind` and `HighestAwardDate`. OpenEmux keeps them in the achievements cache and maps them: `beaten-*` → Beaten, `completed` → Completed, `mastered` → Mastered.

The rules:

- An automatic status only fills an empty status, or replaces one that was itself automatic, and only moves forward (Playing → Beaten → Completed → Mastered).
- **A status the user chose is never changed.** When RA's award is ahead of it, Game details shows one line instead: "RetroAchievements says Beaten (3 Mar 2026). Use it".
- An automatic status is marked as such in the file, so the rules can tell.
- Both suggestions can be switched off with one setting ("Set the status from play and achievements"), on by default. *(Open question.)*

### Storage and sync

- `status` is a new field in the personal group of `game_metadata.json`, next to rating and notes. Plain JSON, documented in `docs/game-metadata.md`, like the rest.
- It is stored as a fixed id (`want_to_play`, `playing`, `beaten`, `completed`, `mastered`, `dropped`), never a translated label. Anything else cleans to empty.
- **Share Nearby** carries it with the rest of `metadata.info`. As with every info field, the receiver only fills it when its own copy has none.
- **Android today**: it has the same metadata fields (`GameInfo.kt`, #1028), rating and notes included, and drops keys it doesn't know. So a status shared to a phone is lost there, harmlessly, until Android adds the field. That's a separate `repo-mobile` issue.

## Open questions for the maintainer

1. **How many statuses?** Six is the proposal. Five would drop Want to play (a collection can do backlog). Seven would add Paused/On hold.
2. **Card badge or not?** The card already has a favorite star, a resume badge, a missing-art badge and the achievements pill. The alternative is no badge, Table and Game details only.
3. **Automatic suggestions on by default, with a setting, or no setting?** "Fewer options" argues for no setting, always on, since they never touch a hand-set value.
4. **Count casual "beaten" as Beaten?** LaunchBox does. Proposal: yes, and only Mastered needs hardcore.

## Acceptance criteria

- [ ] A game's status can be set and cleared in Game details, the right-click menu (one game or many), bulk edit and Big Picture with a pad.
- [ ] The status shows on the card (per question 2), in a sortable Table column, in "Sort by" and as a Big Picture chip.
- [ ] Playing a game with no status for the first time sets it to Playing.
- [ ] A RetroAchievements beaten, completed or mastered award sets Beaten, Completed or Mastered, on an empty or automatic status only.
- [ ] A hand-set status is never changed automatically; Game details offers RA's award instead.
- [ ] `status` is stored in `game_metadata.json`, documented in `docs/game-metadata.md`, and travels with Share Nearby (`docs/share-protocol.md` updated).
- [ ] MCP `set_metadata` accepts `status` with its allowed values; `docs/MCP.md` updated.
- [ ] Test book scenarios for each place it's set, each place it shows, both suggestions and the "never overwrite" rule.
- [ ] 100% coverage of the new code; every new string in all eight locales.

## Not in scope

- Smart collections or a sidebar "Playing" shelf: guilhermefeitosa66/OpenEmux#1170, which can use status as a rule once this lands.
- Android: its own `repo-mobile` issue to add the field, so Share keeps it.
- Syncing with RetroAchievements' "Want to Play" list, Backloggd or HowLongToBeat.
- RA "Time to beat" estimates.
- User-defined statuses.

<details>
<summary>Technical notes</summary>

**Files**

- `src/openemux/core/game_metadata.py`: add `("status", GROUP_PERSONAL)` to `FIELD_GROUPS`, a `STATUSES` tuple, a `clean_value` branch like `rating`'s, and `status` in `UNSEARCHED_FIELDS`, `TABLE_FIELDS` and `BULK_FIELDS`. A `_status_auto` marker beside the fields (like `LOOKUP_KEY`) records an automatic status.
- `src/openemux/core/retroachievements_web.py`: `completion_progress()` keeps `HighestAwardKind` and `HighestAwardDate`; `src/openemux/core/achievements_cache.py`: `set_progress()` / `progress_for()` carry them (the `Progress` namedtuple grows `award` and `award_date`).
- `src/openemux/core/achievements_sync.py`: after `set_progress`, apply award suggestions.
- `src/openemux/ui/game_session.py`: `record_play_time()` (line ~500) is where a real session ends; suggest Playing there.
- A small pure module (e.g. `core/play_status.py`) for the rules: which source wins, forward-only, the hand-set guard. One test file.
- `src/openemux/core/library_view.py`: a `SORT_STATUS` order next to `SORT_ACHIEVEMENTS`. Table column sorting comes free through `meta_status_*`.
- `src/openemux/core/library_facets.py`: a `PLAYING` facet.
- UI: `ui/game_details_form.py` (Personal tab, next to `RatingStars`), `ui/rom_context.py` (a submenu like Core/Shader), `ui/bulk_metadata_dialog.py`, `ui/rom_card.py` (badge), `ui/bigpicture/details.py` and `games.py`.
- `src/openemux/core/mcp/catalog.py`: `METADATA_VALUES` is built from `FIELDS`, so `status` appears by itself; give it an `enum`. Update `docs/MCP.md`.
- Share: `core/share/manifest.py` sends `clean_fields(...)`, and `core/share/library_hooks.py` merges with `merge_lookup` (empty fields only), so `status` travels with no protocol change. List it in `docs/share-protocol.md`.
- Android: `pkg/android/openemux/.../data/GameInfo.kt` mirrors the desktop fields; `cleanFields` drops unknown keys.

**Sources**

- LaunchBox, Game Progress Tracking (13.22): https://feedback.launchbox-app.com/help/articles/6612691-game-progress-tracking. Not Started (Unplayed, Want to Play, Won't Play), Active (In Progress, Continuous, Paused), Done (Beaten, Completed, Mastered, Dropped). Automatic rules from play time and RA/Steam/GOG achievements.
- Backloggd: https://backloggd.com/about/. Played, Playing, Backlog, Wishlist; played as Completed, Abandoned, Retired, Shelved.
- Playnite, completion statuses: https://api.playnite.link/docs/manual/library/libraryManager.html#completion-statuses (a default status for new games, a status for games once played). Default list in `GameDatabase.cs`: Not Played, Played, Beaten, Completed, Playing, Abandoned, On Hold, Plan to Play; the "Played" rule only replaces an empty or default status. https://github.com/JosefNemec/Playnite/blob/master/source/Playnite/Database/GameDatabase.cs
- RetroAchievements `GetUserCompletionProgress`: https://api-docs.retroachievements.org/v1/get-user-completion-progress.html (`HighestAwardKind`, `HighestAwardDate` per row). `GetGameInfoAndUserProgress` with `a=1`: https://api-docs.retroachievements.org/v1/get-game-info-and-user-progress.html.
- RA beaten / mastery definitions: https://docs.retroachievements.org/guidelines/content/progression-and-win-condition-guidelines.html, https://docs.retroachievements.org/general/faq.html.
- `HighestAwardKind` is `"mastered"`, `"completed"`, `"beaten-hardcore"`, `"beaten-softcore"` or null (RAWeb, `public/API/API_GetUserCompletionProgress.php`: https://github.com/RetroAchievements/RAWeb/blob/master/public/API/API_GetUserCompletionProgress.php). `app/Platform/Services/PlayerProgressionService.php` maps them: the Game Beaten award in casual/hardcore is `beaten-softcore`/`beaten-hardcore`, the Mastery award in casual/hardcore is `completed`/`mastered`. A beaten award never replaces a completed or mastered one: https://github.com/RetroAchievements/RAWeb/blob/master/app/Platform/Services/PlayerProgressionService.php

</details>
