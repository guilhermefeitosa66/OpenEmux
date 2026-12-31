"""The scenes of the desktop lookbook gallery (issue 1246).

One scene per image of ``docs/design/`` that the desktop app or Big Picture
shows: its slug is the image's path under ``docs/design/img/`` without the
extension, and its function puts a freshly built window in the state the image
documents (see ``tools/lookbook_stage.py`` for what a scene gets). Adding a
component to the lookbook adds a scene here, then ``make lookbook-shots
ONLY=<slug>`` writes its images.

Nothing here imports the app at module level: the gallery points ``HOME`` at a
throwaway folder first, and the app's defaults are read at import.
"""

import time
from dataclasses import dataclass, field

DESKTOP = (1280, 800)
BIG_PICTURE = (1280, 720)


@dataclass
class Scene:
    slug: str
    setup: object
    state: str = "default"
    size: tuple = DESKTOP
    themes: tuple = ("dark", "light")
    settle: float = 0.0
    crop: tuple = None
    config: dict = field(default_factory=dict)


SCENES = []


def scene(slug, **kwargs):
    def register(function):
        SCENES.append(Scene(slug, function, **kwargs))
        return function
    return register


# -- desktop: structure -----------------------------------------------------

@scene("desktop/window-overview", themes=("dark", "light", "openemux", "nord", "gruvbox-light"), settle=2.0)
def window_overview(ctx):
    ctx.show("SFC", view_mode="cartridge")


@scene("desktop/toast", state="toast")
def toast(ctx):
    ctx.show("SFC", view_mode="cover")
    ctx.win._toast("Alien Planet Quest added to Favorites", timeout=0)


@scene("desktop/window-narrow", state="narrow", size=(520, 800))
def window_narrow(ctx):
    ctx.show("SFC", view_mode="cartridge")


@scene("foundations/narrow-360", state="narrow", size=(360, 780), themes=("dark",))
def narrow_360(ctx):
    ctx.show("SFC", view_mode="cover")
    ctx.win.split_view.set_show_content(True)


@scene("foundations/theme-dark-light", themes=("dark", "light"))
def theme_dark_light(ctx):
    ctx.show("SFC", view_mode="cover")


@scene("desktop/primary-menu", state="open")
def primary_menu(ctx):
    ctx.show("SFC", view_mode="cartridge")
    ctx.win.primary_menu_button.popup()
    ctx.cleanups.append(ctx.win.primary_menu_button.popdown)


@scene("desktop/view-mode-menu", state="open")
def view_mode_menu(ctx):
    ctx.show("SFC", view_mode="cartridge")
    ctx.win.view_mode_button.popup()
    ctx.cleanups.append(ctx.win.view_mode_button.popdown)


@scene("desktop/sort-by-menu", state="Sort by open")
def sort_by_menu(ctx):
    view_mode_menu(ctx)
    # The submenu slides in over the menu; its name is its label.
    ctx.win.view_mode_button.get_popover().set_property("visible-submenu", ctx.win.t("header.sort_by"))


def _search_no_match(ctx):
    ctx.actions.tool_show_scope({"scope": "SFC", "search": "zzzz"})
    ctx.pump(0.5)


scene("desktop/search-no-match", state="empty")(_search_no_match)
scene("patterns/search-no-result", state="empty", themes=("dark",))(_search_no_match)


def _task_banner(ctx):
    ctx.show("SFC", view_mode="cover")
    tasks = ctx.win.tasks
    task = tasks.begin("covers", ctx.win.t("status.covers.starting"), on_cancel=lambda: None)
    tasks.update(task, 12, 30, ctx.win.t("status.covers.progress"))
    ctx.cleanups.append(lambda: tasks.finish(task))


scene("desktop/task-banner", state="progress")(_task_banner)
scene("patterns/task-banner-cancel", state="progress", themes=("dark",))(_task_banner)


def _cores_offer(ctx, state):
    """The cores banner (issue 1394) with ``state``, as if the start-up check answered."""
    from openemux.core.core_offers import CHECK_OK

    offers = ctx.win.core_offers
    saved = (offers.active, offers._check, offers.state)
    offers.active = True
    offers._check = (CHECK_OK, None, list(state.outdated))
    offers.state = state

    def _restore():
        offers.active, offers._check, offers.state = saved
        offers.sync()

    ctx.cleanups.append(_restore)
    offers.sync()


@scene("desktop/cores-banner", state="missing")
def cores_banner(ctx):
    from openemux.core.core_offers import CoreOfferState

    ctx.show("SFC", view_mode="cover")
    _cores_offer(ctx, CoreOfferState(missing={"SFC": ["snes9x_libretro.so", "bsnes_libretro.so"]}))


@scene("desktop/bios-banner", state="warning")
def bios_banner(ctx):
    ctx.show("PS", view_mode="cover")
    names = ["scph5500.bin", "scph5501.bin", "scph5502.bin"]
    ctx.win.pages.set_bios_banner("PS", names)
    ctx.win.sidebar.set_bios_warning("PS", names)


@scene("desktop/prefs-bios-ps2", state="missing", settle=1.0)
def prefs_bios_ps2(ctx):
    """The PS2's BIOS row (issue 1415): the names it is known by, then any
    other BIOS of the player's own in pcsx2/bios/."""
    _add_ps2_games(ctx, count=1)
    ctx.show("SFC", view_mode="cover")
    ctx.win.open_bios_settings("PS2")
    ctx.dialog_cleanup()


@scene("desktop/prefs-bios-pokemini", state="optional", settle=1.0)
def prefs_bios_pokemini(ctx):
    """The Pokémon Mini's BIOS row (issue 1513): bios.min, optional, since
    PokeMini boots with a free BIOS of its own."""
    _add_pokemini_games(ctx, count=1)
    ctx.show("SFC", view_mode="cover")
    ctx.win.open_bios_settings("POKEMINI")
    ctx.dialog_cleanup()


@scene("patterns/undo-toast", state="toast", themes=("dark",))
def undo_toast(ctx):
    from gi.repository import Adw

    ctx.show("SFC", view_mode="cover")
    toast = Adw.Toast(title=ctx.win.t("toast.bulk_metadata.applied", count=3))
    toast.set_button_label(ctx.win.t("toast.bulk_metadata.undo"))
    toast.set_timeout(0)
    ctx.win.toast_overlay.add_toast(toast)


def _keynav(ctx):
    from openemux.ui.navigation import SOURCE_KEYBOARD

    ctx.show("SFC", view_mode="cover")
    grid = ctx.grid("SFC")
    ctx.win.navigation._set_source(SOURCE_KEYBOARD)
    grid.focus_first_card()
    card = grid.card_for(grid.entries()[0])
    card.set_focus_visual(True)
    ctx.keynav(card.get_parent())
    ctx.win.navigation.refresh_hints(force=True)
    return grid


@scene("desktop/tip-bar-keynav", state="keyboard focus")
def tip_bar_keynav(ctx):
    _keynav(ctx)


@scene("desktop/tip-bar-show-me", state="tip with an action, keyboard focus")
def tip_bar_show_me(ctx):
    # A tip that names a place (issue 1299), its "Show me" focused from the
    # keyboard as the D-pad or Tab leaves it.
    from openemux.core.tips import TIPS_BY_KEY

    ctx.show("SFC", view_mode="cover")
    ctx.win._stop_tip_rotation()
    ctx.win._current_tip = TIPS_BY_KEY["tips.wallpaper"]
    ctx.win._render_tip()
    ctx.keynav(ctx.win.tip_action_button)


@scene("foundations/focus-ring-desktop", state="keyboard focus", themes=("dark",))
def focus_ring_desktop(ctx):
    _keynav(ctx)


@scene("desktop/log-panel", state="open")
def log_panel(ctx):
    import logging

    from openemux.core import log_buffer

    ctx.show("SFC", view_mode="cover")
    ctx.win.set_log_panel_visible(True, persist=False)
    for level, text in (
        (logging.INFO, "openemux.library: 312 games in 10 consoles"),
        (logging.INFO, "openemux.covers: covers up to date for Super Nintendo"),
        (logging.WARNING, "openemux.bios: Sony PlayStation is missing scph5501.bin"),
        (logging.ERROR, "openemux.launcher: RetroArch was not found"),
    ):
        ctx.win.log_panel._append(log_buffer.LogLine(level, text))
    ctx.win.update_log_badge(1)


def _selection(ctx):
    ctx.show("GBA", view_mode="cover")
    grid = ctx.grid("GBA")
    grid.selection._apply(grid.entries()[:3])
    ctx.cleanups.append(lambda: ctx.win.leave_selection_mode(clear=True))


scene("desktop/selection", state="selection")(_selection)
scene("patterns/selection-bar", state="selection", themes=("dark",))(_selection)


@scene("desktop/selection-narrow", state="selection, narrow", size=(520, 800), themes=("dark",))
def selection_narrow(ctx):
    # The labels ellipsize before the bar outgrows the window (issue 1568).
    _selection(ctx)
    ctx.win.split_view.set_show_content(True)


@scene("desktop/context-menu", state="open", settle=1.0)
def context_menu(ctx):
    from gi.repository import Gtk

    from openemux.ui import context_menu as menus

    ctx.show("SFC", view_mode="cartridge")
    card = ctx.card("SFC", 1)
    card.show_context_menu()
    ctx.pump(0.3)
    label = ctx.win.t("context.cartridge_color")
    stack = [card.context_popover.get_child()]
    while stack:
        widget = stack.pop()
        if isinstance(widget, Gtk.Button):
            texts = []
            child = widget.get_first_child()
            pending = [child] if child else []
            while pending:
                node = pending.pop()
                if isinstance(node, Gtk.Label):
                    texts.append(node.get_label())
                sub = node.get_first_child()
                while sub is not None:
                    pending.append(sub)
                    sub = sub.get_next_sibling()
            if label in texts:
                widget.emit("clicked")
                break
        child = widget.get_first_child()
        while child is not None:
            stack.append(child)
            child = child.get_next_sibling()
    ctx.cleanups.append(menus.dismiss_context_popover)


@scene("desktop/cover-grid-hover", state="hover")
def cover_grid_hover(ctx):
    ctx.show("SFC", view_mode="cover")
    card = ctx.card("SFC", 4)
    card._on_hover_enter(None, 0, 0)
    ctx.hover(card)


@scene("desktop/card-badges", state="badges", settle=1.0)
def card_badges(ctx):
    from openemux.core import save_states

    ctx.show("GBA", view_mode="cover")
    win = ctx.win
    roms = win.playlist_manager.load_playlist("GBA")
    win.set_play_status([roms[0]], "playing")
    win.set_play_status([roms[1]], "beaten")
    win.set_play_status([roms[2]], "completed")
    win.set_play_status([roms[3]], "dropped")
    win.config_manager.set_auto_resume(True)
    states = win.config_manager.get_console_states_dir("GBA")
    states.mkdir(parents=True, exist_ok=True)
    (states / f"{save_states.rom_state_stem(roms[4]['path'])}.state.auto").write_bytes(b"\0")
    win.pages.invalidate_contents()
    win._reload_current_page()


@scene("desktop/cartridge-grid", settle=1.5)
def cartridge_grid(ctx):
    ctx.show("GBA", view_mode="cartridge")


def _add_3ds_games(ctx, count=6):
    """Nintendo 3DS games for one scene (issue 1392).

    Not in ``demo_library``: a console more there would move the sidebar and
    the shelf of every other picture. Same made-up titles and drawings as its
    Nintendo DS shelf, empty files.
    """
    import shutil

    import demo_library
    from openemux.core.scraper import COVER_ART, LABEL_ART, get_art_path_candidates

    folder = ctx.stage.roms / "N3DS"
    ctx.cleanups.append(lambda: shutil.rmtree(folder, ignore_errors=True))
    aspect = demo_library.label_aspect("N3DS")
    for index, title in enumerate(demo_library.TITLES["NDS"][:count]):
        rom = folder / demo_library.rom_filename(title, "N3DS")
        rom.parent.mkdir(parents=True, exist_ok=True)
        rom.write_bytes(b"")
        for kind, svg in (
            (COVER_ART, demo_library.cover_svg("NDS", index, title)),
            (LABEL_ART, demo_library.label_svg("NDS", index, title, aspect)),
        ):
            path = get_art_path_candidates(ctx.stage.roms, "N3DS", rom.stem, kind)[0]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(demo_library.render_png(svg))
    done = []
    ctx.win._rescan_all_consoles(show_toast=False)
    ctx.win.run_after_rescan(lambda: done.append(True))
    for _ in range(200):
        if done:
            break
        ctx.pump(0.05)


def _add_ps2_games(ctx, count=6):
    """PlayStation 2 games for one scene (issue 1415), the same way as the
    3DS's: the PlayStation shelf's made-up titles and covers, empty files.
    A game case shows the cover, so no label is drawn."""
    import shutil

    import demo_library
    from openemux.core.scraper import COVER_ART, get_art_path_candidates

    folder = ctx.stage.roms / "PS2"
    ctx.cleanups.append(lambda: shutil.rmtree(folder, ignore_errors=True))
    for index, title in enumerate(demo_library.TITLES["PS"][:count]):
        rom = folder / demo_library.rom_filename(title, "PS2")
        rom.parent.mkdir(parents=True, exist_ok=True)
        rom.write_bytes(b"")
        path = get_art_path_candidates(ctx.stage.roms, "PS2", rom.stem, COVER_ART)[0]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(demo_library.render_png(demo_library.cover_svg("PS", index, title)))
    done = []
    ctx.win._rescan_all_consoles(show_toast=False)
    ctx.win.run_after_rescan(lambda: done.append(True))
    for _ in range(200):
        if done:
            break
        ctx.pump(0.05)


@scene("desktop/cartridge-grid-ps2", settle=1.5)
def cartridge_grid_ps2(ctx):
    _add_ps2_games(ctx)
    games = ctx.win.playlist_manager.load_playlist("PS2")
    for game, color in zip(games, ("default", "blue", "white", "clear")):
        ctx.win.config_manager.cartridge_colors.set_rom_color(game["path"], "PS2", color)
    ctx.show("PS2", view_mode="cartridge")


def _add_games(ctx, console, shelf, count=6, labels=True):
    """Games of a console the demo library has none of, for one scene (the
    Wii and the Pokémon Mini, issue 1513), as the 3DS's: ``shelf``'s made-up
    titles and drawings, empty files; a label only for a frame that has one."""
    import shutil

    import demo_library
    from openemux.core.scraper import COVER_ART, LABEL_ART, get_art_path_candidates

    folder = ctx.stage.roms / console
    ctx.cleanups.append(lambda: shutil.rmtree(folder, ignore_errors=True))
    aspect = demo_library.label_aspect(console) if labels else None
    for index, title in enumerate(demo_library.TITLES[shelf][:count]):
        rom = folder / demo_library.rom_filename(title, console)
        rom.parent.mkdir(parents=True, exist_ok=True)
        rom.write_bytes(b"")
        art = [(COVER_ART, demo_library.cover_svg(shelf, index, title))]
        if labels:
            art.append((LABEL_ART, demo_library.label_svg(shelf, index, title, aspect)))
        for kind, svg in art:
            path = get_art_path_candidates(ctx.stage.roms, console, rom.stem, kind)[0]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(demo_library.render_png(svg))
    done = []
    ctx.win._rescan_all_consoles(show_toast=False)
    ctx.win.run_after_rescan(lambda: done.append(True))
    for _ in range(200):
        if done:
            break
        ctx.pump(0.05)


def _add_wii_games(ctx, count=6):
    _add_games(ctx, "WII", "SFC", count, labels=False)


def _add_pokemini_games(ctx, count=6):
    _add_games(ctx, "POKEMINI", "GB", count)


@scene("desktop/cartridge-grid-wii", settle=1.5)
def cartridge_grid_wii(ctx):
    """The Wii keep case (issue 1513): the box art behind its sleeve."""
    _add_wii_games(ctx)
    games = ctx.win.playlist_manager.load_playlist("WII")
    for game, color in zip(games, ("default", "black", "red", "clear")):
        ctx.win.config_manager.cartridge_colors.set_rom_color(game["path"], "WII", color)
    ctx.show("WII", view_mode="cartridge")


@scene("desktop/cartridge-grid-pokemini", settle=1.5)
def cartridge_grid_pokemini(ctx):
    """The Pokémon Mini cartridge (issue 1513), its label in the window."""
    _add_pokemini_games(ctx)
    games = ctx.win.playlist_manager.load_playlist("POKEMINI")
    for game, color in zip(games, ("default", "blue", "green", "clear")):
        ctx.win.config_manager.cartridge_colors.set_rom_color(game["path"], "POKEMINI", color)
    ctx.show("POKEMINI", view_mode="cartridge")


@scene("desktop/cartridge-grid-3ds", settle=1.5)
def cartridge_grid_3ds(ctx):
    _add_3ds_games(ctx)
    games = ctx.win.playlist_manager.load_playlist("N3DS")
    for game, color in zip(games, ("default", "black", "red", "blue")):
        ctx.win.config_manager.cartridge_colors.set_rom_color(game["path"], "N3DS", color)
    ctx.show("N3DS", view_mode="cartridge")


def _play_log(ctx, empty=False):
    """A session log for the Statistics scenes (issue 1458), counted on a fixed Friday."""
    from datetime import datetime
    from unittest import mock

    clock = mock.Mock()
    clock.now.return_value = datetime(2026, 11, 27, 20)
    ctx.patch("openemux.ui.statistics_page.datetime", clock)
    played = () if empty else (
        ("SFC", 0, 11, 23, 95), ("GBA", 1, 11, 23, 20), ("MD", 0, 11, 24, 40), ("SFC", 0, 11, 26, 130),
        ("PS", 0, 11, 26, 35), ("GBA", 1, 11, 27, 50), ("SFC", 3, 11, 27, 15), ("PS", 0, 11, 12, 180),
        ("MD", 2, 11, 5, 75), ("GBA", 0, 9, 14, 240), ("SFC", 0, 6, 8, 400),
    )
    for console, index, month, day, minutes in played:
        ctx.win.play_sessions.record(
            ctx.game(console, index)["path"], console, datetime(2026, month, day, 18).timestamp(), minutes * 60
        )
    ctx.win.on_statistics_changed()


def _show_statistics(ctx):
    from openemux.ui.scopes import STATISTICS_ID

    ctx.win.sidebar.sync_statistics_row()
    ctx.win.sidebar.select(STATISTICS_ID)
    ctx.pump(0.3)


@scene("desktop/statistics", themes=("dark", "light", "gruvbox-light"), size=(1280, 1000), settle=0.8)
def statistics(ctx):
    _play_log(ctx)
    _show_statistics(ctx)


@scene("desktop/statistics-month", state="scrolled to the end", settle=0.8, themes=("dark",))
def statistics_month(ctx):
    _play_log(ctx)
    _show_statistics(ctx)
    ctx.win.statistics.toggles["month"].set_active(True)
    ctx.pump(0.3)
    bottom = ctx.win.statistics.scroll.get_vadjustment()
    bottom.set_value(bottom.get_upper())


@scene("desktop/statistics-clear", state="confirm", themes=("dark",), settle=0.8)
def statistics_clear(ctx):
    _play_log(ctx)
    _show_statistics(ctx)
    ctx.win.statistics.confirm_clear()
    ctx.dialog_cleanup()


@scene("desktop/statistics-empty", state="empty", themes=("dark",))
def statistics_empty(ctx):
    # Where "Clear statistics…" leaves the page: the row goes with the user.
    _play_log(ctx)
    _show_statistics(ctx)
    ctx.win.play_sessions.clear()
    ctx.win.on_statistics_changed()


@scene("desktop/table-view")
def table_view(ctx):
    ctx.show("SFC", view_mode="list")


@scene("desktop/table-achievements", state="achievements")
def table_achievements(ctx):
    # Issue 1545: the trophy and the bar in the Table's Achievements column,
    # one game of each state the card has (in progress, none unlocked,
    # mastered, no set), from a made-up progress, never an account.
    from openemux.core.achievements_cache import Progress

    win = ctx.win
    roms = win.playlist_manager.load_playlist("SFC")
    sets = [(15, 40), (0, 24), (32, 32), None, (7, 50), (41, 60)]
    progress = {
        rom["path"]: Progress(index + 1, total, awarded, 0)
        for index, (rom, counts) in enumerate(zip(roms, sets))
        if counts is not None
        for awarded, total in [counts]
    }
    achievements = win.achievements
    ctx.patch_object(achievements, "_enabled", new=True)
    ctx.patch_object(achievements.cache, "progress_for", side_effect=lambda path: progress.get(str(path)))
    config = win.config_manager
    before = config.get_table_columns()
    ctx.actions.tool_set_table_columns({"columns": ["achievements"]})
    ctx.cleanups.append(lambda: ctx.actions.tool_set_table_columns({"columns": before}))
    ctx.show("SFC", view_mode="list")
    win.pages.invalidate_contents()
    win._reload_current_page()


@scene("desktop/table-dividers", state="selection")
def table_dividers(ctx):
    # Issue 1543: the column dividers over striped and selected rows, with
    # columns that fit the window, so the last one shows it has none.
    config = ctx.win.config_manager
    before = config.get_table_columns()
    ctx.actions.tool_set_table_columns({"columns": ["genre", "players", "region", "release_date"]})
    ctx.cleanups.append(lambda: ctx.actions.tool_set_table_columns({"columns": before}))
    ctx.show("SFC", view_mode="list")
    grid = ctx.grid("SFC")
    grid.selection._apply(grid.entries()[1:3])
    ctx.cleanups.append(lambda: ctx.win.leave_selection_mode(clear=True))


@scene("desktop/table-narrow", state="scrolled sideways", size=(1000, 720), themes=("dark",), settle=0.8)
def table_narrow(ctx):
    # Issue 1596: more columns than the window holds. The header bar keeps its
    # buttons, and the Table scrolls sideways, header and rows together: the
    # picture is taken at the last column.
    from openemux.core.game_metadata import TABLE_FIELDS

    config = ctx.win.config_manager
    before = config.get_table_columns()
    ctx.actions.tool_set_table_columns({"columns": list(TABLE_FIELDS)})
    ctx.cleanups.append(lambda: ctx.actions.tool_set_table_columns({"columns": before}))
    ctx.show("SFC", view_mode="list")
    ctx.pump(0.5)
    rows = ctx.win.pages.page_for("SFC").scroll.get_hadjustment()
    rows.set_value(rows.get_upper() - rows.get_page_size())


@scene("desktop/all-grouped", settle=1.0)
def all_grouped(ctx):
    ctx.show("all", view_mode="cover")


def _hide(ctx, *games, scope=None):
    """Hide ``games`` (issue 1459) for this scene, the toast not in the picture."""
    paths = [game["path"] for game in games]
    ctx.cleanups.append(lambda: ctx.win.game_metadata.set_hidden(paths, False))
    ctx.patch_object(ctx.win, "add_toast")
    ctx.win.hidden_games.set_hidden(games, True)
    if scope is not None:
        ctx.win.sidebar.select(scope)
    ctx.pump(0.5)


@scene("desktop/hidden-page", settle=1.0)
def hidden_page(ctx):
    from openemux.ui.scopes import HIDDEN_ID

    ctx.show("all", view_mode="cover")
    _hide(ctx, ctx.game("SFC", 0), ctx.game("SFC", 2), ctx.game("GBA", 0), scope=HIDDEN_ID)


@scene("desktop/hidden-everything", state="empty")
def hidden_everything(ctx):
    ctx.show("all", view_mode="cover")
    _hide(ctx, *ctx.win._library_roms())


def _details(tab):
    def setup(ctx):
        ctx.show("SFC", view_mode="cover")
        ctx.win.open_game_details(ctx.game("SFC", 0), tab=tab)
        ctx.dialog_cleanup()
    return setup


scene("desktop/details-summary", settle=1.0)(_details("summary"))
scene("desktop/details-artwork", settle=1.0)(_details("artwork"))


def _steam_art(path, size, draw):
    """A made-up Steam image drawn here: no SteamGridDB, no third-party art."""
    import cairo

    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, *size)
    draw(cairo.Context(surface), *size)
    surface.write_to_png(str(path))


def _steam_backdrop(cr, width, height):
    import cairo

    sky = cairo.LinearGradient(0, 0, width, height)
    sky.add_color_stop_rgb(0, 0.10, 0.12, 0.35)
    sky.add_color_stop_rgb(1, 0.45, 0.16, 0.52)
    cr.set_source(sky)
    cr.paint()
    cr.set_source_rgb(0.95, 0.62, 0.25)
    cr.arc(width * 0.78, height * 0.42, height * 0.28, 0, 6.2832)
    cr.fill()


def _steam_words(cr, text, size, x, y):
    cr.select_font_face("Sans", 0, 1)
    cr.set_font_size(size)
    cr.move_to(x, y)
    cr.text_path(text)
    cr.set_source_rgb(0.1, 0.05, 0.2)
    cr.set_line_width(size / 8)
    cr.stroke_preserve()
    cr.set_source_rgb(1, 1, 1)
    cr.fill()


@scene("desktop/details-artwork-steam", state="Steam artwork kept", settle=1.5)
def details_artwork_steam(ctx):
    """The Artwork tab's Steam group with the game's kept images (issue 1298):
    the banner with the logo over it, then the wide capsule and the icon.

    Steam is said to be here and the images are drawn by ``_steam_art``.
    """
    from pathlib import Path

    from gi.repository import Gtk

    from openemux.core import steamgriddb as sgdb

    rom = ctx.game("SFC", 0)
    folder = sgdb.cache_dir(Path(ctx.win.roms_path), rom["console"])
    folder.mkdir(parents=True, exist_ok=True)
    stem = folder / rom["name"]
    title = "Alien Planet"
    _steam_art(f"{stem}_hero.png", (960, 310), _steam_backdrop)
    _steam_art(f"{stem}_logo.png", (520, 120), lambda cr, w, h: _steam_words(cr, title, 76, 12, 92))

    def wide(cr, width, height):
        _steam_backdrop(cr, width, height)
        _steam_words(cr, title, 52, 24, height - 36)

    def icon(cr, width, height):
        _steam_backdrop(cr, width, height)
        _steam_words(cr, "AP", 120, 36, 172)

    _steam_art(f"{stem}_wide.png", (460, 215), wide)
    _steam_art(f"{stem}_icon.png", (256, 256), icon)
    # The stage home is shared: later scenes of this game must not find them.
    ctx.cleanups.append(lambda: sgdb.clear_cached(folder, rom["name"]))
    ctx.patch_object(ctx.win.steam, "available", new=lambda: True)
    ctx.show("SFC", view_mode="cover")
    ctx.win.open_game_details(rom, tab="artwork")
    ctx.dialog_cleanup()
    ctx.pump(0.5)
    # The Steam group is at the bottom of the tab: scrolled into view.
    widget = ctx.win.get_visible_dialog().steam_art_row
    while widget is not None and not isinstance(widget, Gtk.ScrolledWindow):
        widget = widget.get_parent()
    adjustment = widget.get_vadjustment()
    adjustment.set_value(adjustment.get_upper())


@scene("desktop/details-summary-cartridge", state="opened from the cartridge view", settle=1.5)
def details_summary_cartridge(ctx):
    # Issue 1275: from the shelf, the Summary shows the cartridge, not the box.
    ctx.show("SFC", view_mode="cartridge")
    ctx.win.open_game_details(ctx.game("SFC", 0), tab="summary")
    ctx.dialog_cleanup()


@scene("desktop/details-play-together", state="menu open", settle=1.0)
def details_play_together(ctx):
    ctx.show("SFC", view_mode="cover")
    ctx.win.open_game_details(ctx.game("SFC", 0), tab="summary")
    ctx.pump(0.5)
    details = ctx.win.get_visible_dialog()
    details._on_play_together(details.play_together_button)
    ctx.dialog_cleanup()


def _retroarch_changes(ctx, rom):
    """Made-up settings the user changed in RetroArch for ``rom`` (issue 1567)."""
    store = ctx.win.config_manager.retroarch_user
    store.merge(rom["path"], rom["console"], "config", {"rewind_granularity": "4"})
    ctx.cleanups.append(lambda: store.discard(rom["path"]))


@scene("desktop/details-retroarch-changes", state="changed in RetroArch", settle=1.0)
def details_retroarch_changes(ctx):
    ctx.show("SFC", view_mode="cover")
    rom = ctx.game("SFC", 0)
    _retroarch_changes(ctx, rom)
    ctx.win.open_game_details(rom, tab="summary")
    ctx.dialog_cleanup()


@scene("desktop/details-retroarch-discard", state="discard question", settle=1.0)
def details_retroarch_discard(ctx):
    ctx.show("SFC", view_mode="cover")
    rom = ctx.game("SFC", 0)
    _retroarch_changes(ctx, rom)
    ctx.win.open_game_details(rom, tab="summary")
    ctx.pump(0.5)
    ctx.win.get_visible_dialog().ask_discard_changes()
    ctx.dialog_cleanup()


# -- desktop: Graphics settings (issue 1530) --------------------------------

def _graphics_game(ctx):
    """A made-up GameCube game on dolphin: the demo library has no 3D console.

    The dialog asks which core the game runs with; the gallery's box has no
    dolphin installed, so the answer is pinned for the scene.
    """
    from openemux.ui import graphics_dialog

    real = graphics_dialog.game_core
    graphics_dialog.game_core = lambda win, rom: "dolphin_libretro.so"
    ctx.cleanups.append(lambda: setattr(graphics_dialog, "game_core", real))
    rom = {"path": "/demo/GC/Star Racer.iso", "console": "GC", "name": "Star Racer"}
    store = ctx.win.config_manager.core_options
    store.set_for_rom(rom["path"], "GC", "dolphin_libretro.so", "dolphin_efb_scale", "3")
    ctx.cleanups.append(lambda: store.forget_rom(rom["path"]))
    return rom


@scene("desktop/graphics-game", state="a game's own value, a test result", size=(1280, 1000), settle=1.0)
def graphics_game(ctx):
    from openemux.core import graphics_bench
    from openemux.ui.graphics_dialog import BenchController, GraphicsDialog

    ctx.show("SFC", view_mode="cover")
    rom = _graphics_game(ctx)
    dialog = GraphicsDialog(ctx.win, rom=rom)
    # The answer a test gave: what the dialog shows before anything is saved.
    dialog.controller = BenchController(ctx.win, rom)
    dialog._on_done(graphics_bench.Recommendation(
        "dolphin_efb_scale", "4", "3", graphics_bench.REASON_LIMIT, {"value": "4", "missed": "5"},
        {"1": 410.0, "2": 260.0, "3": 140.0, "4": 82.0, "5": 51.0}, True,
    ), None)
    dialog.present(ctx.win)
    ctx.dialog_cleanup()


@scene("desktop/graphics-console", state="a console's settings", size=(1280, 1000), settle=1.0)
def graphics_console(ctx):
    from openemux.ui.graphics_dialog import GraphicsDialog

    config = ctx.win.config_manager
    before = config.get_console_core_override("PS2")
    config.set_console_core_override("PS2", "pcsx2_libretro.so")
    ctx.cleanups.append(lambda: config.set_console_core_override("PS2", before))
    ctx.show("SFC", view_mode="cover")
    GraphicsDialog(ctx.win, console="PS2").present(ctx.win)
    ctx.dialog_cleanup()


@scene("desktop/graphics-ds", state="the DS screen layout", size=(1280, 1000), settle=1.0)
def graphics_ds(ctx):
    """Issue 1574: "Screen layout" first, a game's own layout kept from play."""
    from openemux.ui import graphics_dialog
    from openemux.ui.graphics_dialog import GraphicsDialog

    real = graphics_dialog.game_core
    graphics_dialog.game_core = lambda win, rom: "desmume_libretro.so"
    ctx.cleanups.append(lambda: setattr(graphics_dialog, "game_core", real))
    rom = {"path": "/demo/NDS/Pocket Garden.nds", "console": "NDS", "name": "Pocket Garden"}
    store = ctx.win.config_manager.core_options
    store.set_for_rom(rom["path"], "NDS", "desmume_libretro.so", "desmume_screens_layout", "hybrid/top")
    ctx.cleanups.append(lambda: store.forget_rom(rom["path"]))
    ctx.show("SFC", view_mode="cover")
    GraphicsDialog(ctx.win, rom=rom).present(ctx.win)
    ctx.dialog_cleanup()


def _achievement_badge(path, hue):
    """A made-up achievement badge, 64 px like RetroAchievements' own."""
    import cairo

    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 64, 64)
    cr = cairo.Context(surface)
    cr.set_source_rgb(*hue)
    cr.paint()
    cr.set_source_rgba(1, 1, 1, 0.85)
    cr.arc(32, 32, 14, 0, 6.2832)
    cr.fill()
    surface.write_to_png(str(path))


@scene("desktop/details-achievements-list", state="See All", settle=1.0)
def details_achievements_list(ctx):
    _achievements_list_page(ctx)


@scene("desktop/details-achievements-sort", state="sort menu open", settle=1.0)
def details_achievements_sort(ctx):
    # The list's sort menu (issue 1380), "Recently Unlocked" picked.
    page = _achievements_list_page(ctx)
    page.order_button.popup()
    ctx.cleanups.append(page.order_button.popdown)


def _achievements_list_page(ctx):
    # The full list a game's "See All" pushes (issues 1040, 1379): made-up
    # achievements and badges, one description short, one that wraps, one
    # with none, the newest unlock first with the share of players under
    # each (issue 1380); "Clean Sweep" a rare unlock, with its ring (issue 1480).
    # The page is fed directly: the gallery has no account.
    import shutil
    import tempfile
    from pathlib import Path
    from types import SimpleNamespace

    from openemux.ui.achievements_section import AchievementsListPage

    folder = Path(tempfile.mkdtemp(prefix="lookbook-badges-"))
    ctx.cleanups.append(lambda: shutil.rmtree(folder, ignore_errors=True))
    hues = ((0.75, 0.26, 0.20), (0.18, 0.45, 0.68), (0.20, 0.55, 0.34), (0.50, 0.30, 0.60))
    badges = []
    for index, hue in enumerate(hues):
        badges.append(folder / f"badge-{index}.png")
        _achievement_badge(badges[-1], hue)
    achievements = [
        {"id": 1, "title": "First Steps", "description": "Finish the first stage", "points": 5,
         "earned": "2026-11-28 10:00:00", "earned_hardcore": "2026-11-28 10:00:00", "awarded_by": 960},
        {"id": 2, "title": "Clean Sweep", "points": 10, "earned": "2026-11-29 11:00:00", "awarded_by": 84,
         "description": "Clear every stage of the second world without losing a life, "
                        "collecting each hidden token on the way"},
        {"id": 3, "title": "Collector", "description": "", "points": 25, "earned": "", "awarded_by": 42},
        {"id": 4, "title": "Untouchable", "description": "Beat the final boss without taking a hit",
         "points": 50, "earned": "", "awarded_by": 5},
    ]
    detail = {"total": 4, "awarded": 2, "players": 1200, "achievements": achievements}
    ctx.show("SFC", view_mode="cover")
    game = ctx.game("SFC", 0)
    ctx.win.open_game_details(game, tab="summary")
    ctx.dialog_cleanup()
    ctx.pump(0.5)
    details = ctx.win.get_visible_dialog()
    win = ctx.win

    def load_badges(items, done):
        for index in range(len(items)):
            done(index, badges[index])

    section = SimpleNamespace(
        t=win.t, rom=game, refresh_all=lambda: None,
        win=SimpleNamespace(t=win.t, achievements=SimpleNamespace(load_badges=load_badges)),
    )
    page = AchievementsListPage(section)
    details.navigation.set_animate_transitions(False)
    details.navigation_push(page)
    page.show(detail)
    return page


def _alert_delete(ctx):
    ctx.show("SFC", view_mode="cover")
    ctx.win._confirm_delete_roms([ctx.game("SFC", 0)])
    ctx.dialog_cleanup()


scene("desktop/alert-delete")(_alert_delete)
scene("patterns/delete-confirm", themes=("dark",))(_alert_delete)


@scene("desktop/cartridge-color", settle=1.5)
def cartridge_color(ctx):
    ctx.show("SFC", view_mode="cartridge")
    ctx.win.open_cartridge_color_dialog(ctx.game("SFC", 0))
    ctx.dialog_cleanup()


@scene("desktop/drop-import", state="drop")
def drop_import(ctx):
    ctx.show("all", view_mode="cover")
    ctx.win.imports._on_drop_enter(ctx.win.content_stack)
    ctx.cleanups.append(lambda: ctx.win.imports._on_drop_leave(ctx.win.content_stack))


@scene("desktop/share", state="nothing found")
def share(ctx):
    from openemux.ui.share_coordinator import ShareCoordinator

    class Offline:
        identity = None
        server = None
        discovery = None

        def start(self):
            pass

        def stop(self):
            pass

        def peers(self):
            return []

    ctx.show("SFC", view_mode="cover")
    ctx.win._share_coordinator = ShareCoordinator(ctx.win, service_factory=lambda *a, **k: Offline())
    dialog = ctx.win.share.open_send([ctx.game("SFC", 0)])
    ctx.pump(0.3)
    dialog._on_nothing_found()
    ctx.dialog_cleanup()


@scene("desktop/netplay-host", state="waiting")
def netplay_host(ctx):
    """The host's dialog on the same network: the address, the code and their QR (issue 1354)."""
    from openemux.ui import netplay_dialogs

    ctx.show("SFC", view_mode="cover")
    rom = ctx.game("SFC", 0)
    dialog = netplay_dialogs.HostDialog(
        ctx.win.t, rom.get("name", ""), "Super Nintendo", ["192.168.1.20"], "K7P4QX", None,
        on_mode=lambda _mode: None,
    )
    dialog.present(ctx.win)
    ctx.dialog_cleanup()


@scene("desktop/netplay-internet", state="invite")
def netplay_internet(ctx):
    """The host's dialog over the internet, with its invite (issue 1283)."""
    from openemux.core.netplay_relay import encode_invite
    from openemux.ui import netplay_dialogs

    ctx.show("SFC", view_mode="cover")
    rom = ctx.game("SFC", 0)
    dialog = netplay_dialogs.HostDialog(
        ctx.win.t, rom.get("name", ""), "Super Nintendo", ["192.168.1.20"], "K7P4QX", None,
        on_mode=lambda _mode: None,
    )
    dialog.set_mode(netplay_dialogs.INTERNET)
    dialog.show_invite(encode_invite("madrid", bytes(range(1, 13)), "K7P4QX"), "madrid")
    dialog.present(ctx.win)
    ctx.dialog_cleanup()


@scene("desktop/netplay-join-invite", state="invite pasted")
def netplay_join_invite(ctx):
    """The joiner's dialog with an invite pasted: the code filled, the relay named (issue 1283).

    Pasted after the dialog opened, as a person does it: the relay line then
    grows the dialog, and "Cancel" and "Join" stay whole (issue 1350).
    """
    from openemux.core.netplay_relay import encode_invite
    from openemux.ui import netplay_dialogs

    ctx.show("SFC", view_mode="cover")
    rom = ctx.game("SFC", 0)
    dialog = netplay_dialogs.JoinDialog(
        ctx.win.t, lambda *_a: None, game=rom.get("name", ""), console="Super Nintendo",
    )
    dialog.present(ctx.win)
    ctx.pump(0.3)
    dialog.address_row.set_text(encode_invite("madrid", bytes(range(1, 13)), "K7P4QX"))
    ctx.dialog_cleanup()


@scene("desktop/steam-artwork", state="loading")
def steam_artwork(ctx):
    """"Steam Artwork…" while it loads (issue 1294): thumbnails in, a placeholder
    still waiting, a "no preview", a row with Retry and a row's spinner.

    SteamGridDB is a stub and the thumbnails are flat colour blocks drawn here:
    no key, no network, no third-party art.
    """
    from gi.repository import GdkPixbuf

    from openemux.core import steamgriddb as sgdb
    from openemux.ui import steam_artwork_dialog as dialog_module

    sizes = {"portrait": (60, 90), "wide": (92, 43), "hero": (192, 62), "logo": (120, 48), "icon": (64, 64)}
    colours = (0x3584E4FF, 0x2EC27EFF, 0xE5A50AFF, 0xC061CBFF, 0xE66100FF, 0x26A269FF)

    def block(width, height, colour):
        pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, width, height)
        pixbuf.fill(colour)
        return pixbuf.save_to_bufferv("png", [], [])[1]

    class Client:
        def search(self, term):
            return [sgdb.Result(1, term)]

        def image_page(self, slot, game_id, page=0):
            if slot == "hero":
                raise sgdb.Unavailable("stub")
            width, height = sizes[slot]
            count = {"portrait": 6, "wide": 4, "icon": 8}.get(slot, 5)
            images = [sgdb.Image(n, f"https://cdn.invalid/{slot}{n}.png", width=width * 10,
                                 height=height * 10) for n in range(count)]
            slot_of.update((image.thumb, slot) for image in images)
            return images, False

        def thumbnail(self, image):
            if image.id == 1:
                raise sgdb.Unavailable("stub")
            return block(*sizes[slot_of[image.thumb]], colours[image.id % len(colours)])

    workers, thumbs, slot_of = [], [], {}
    ctx.patch_object(dialog_module.sgdb, "Client", new=lambda key: Client())
    ctx.patch_object(dialog_module, "_run_in_worker", new=workers.append)
    ctx.patch_object(dialog_module, "_run_in_pool", new=thumbs.append)
    ctx.show("SFC", view_mode="cover")
    ctx.win.steam.keys.set("lookbook-key-not-real")
    dialog = dialog_module.SteamArtworkDialog(ctx.win, ctx.win.steam, ctx.game("SFC", 0))
    dialog.present(ctx.win)
    workers.pop(0)()  # the search: picks the one game
    ctx.pump(0.2)
    # Every slot's list but the logo's, which is still loading.
    for index, job in enumerate(list(workers)):
        if dialog_module.SLOT_ORDER[index] != "logo":
            job()
    ctx.pump(0.2)
    # All the thumbnails but the portrait row's last two, still placeholders.
    for job in thumbs[:4] + thumbs[6:]:
        job()
    ctx.dialog_cleanup()


@scene("desktop/shortcuts")
def shortcuts(ctx):
    from gi.repository import Gtk

    ctx.show("SFC", view_mode="cover")
    ctx.win._show_shortcuts()
    ctx.pump(0.5)
    window = [w for w in Gtk.Window.list_toplevels() if isinstance(w, Gtk.ShortcutsWindow)][0]
    ctx.capture_window = window
    ctx.cleanups.append(window.destroy)


def _prefs(page, console=None, before=None):
    def setup(ctx):
        if before is not None:
            before(ctx)
        ctx.show("SFC", view_mode="cover")
        ctx.win._open_preferences(page=page, console=console)
        ctx.dialog_cleanup()
    return setup


# Placeholder cores (empty files and their .info), so the pickers have
# something to name: the gallery's home has no core (issue 1405). The
# versions are spelled the ways real .info files spell them: a number, one
# with its own "v", a placeholder ("Git") that names no version.
_VERSIONED_CORES = (
    ("snes9x", "Snes9x", "Nintendo - Super Nintendo Entertainment System", "1.61"),
    ("bsnes", "bsnes", "Nintendo - Super Nintendo Entertainment System", "115"),
    ("mgba", "mGBA", "Nintendo - Game Boy Advance", "0.10-dev"),
    ("gpsp", "gpSP", "Nintendo - Game Boy Advance", "Git"),
    ("genesis_plus_gx", "Genesis Plus GX", "Sega - Mega Drive - Genesis", "v1.7.4"),
    ("melonds", "melonDS", "Nintendo - Nintendo DS", "Git"),
)


def _versioned_cores(ctx):
    import shutil
    import tempfile
    from pathlib import Path

    from openemux.core.platform import CORE_SUFFIX

    folder = Path(tempfile.mkdtemp(prefix="lookbook-cores-"))
    for stem, name, database, version in _VERSIONED_CORES:
        (folder / f"{stem}_libretro{CORE_SUFFIX}").write_bytes(b"")
        (folder / f"{stem}_libretro.info").write_text(
            f'corename = "{name}"\ndatabase = "{database}"\ndisplay_version = "{version}"\n',
            encoding="utf-8",
        )
    catalog = ctx.win.core_catalog
    dirs = list(catalog.core_dirs)
    catalog.core_dirs = [folder] + dirs

    def undo():
        catalog.core_dirs = dirs
        catalog.refresh()
        shutil.rmtree(folder, ignore_errors=True)

    catalog.refresh()
    ctx.cleanups.append(undo)


scene("desktop/prefs-library", settle=0.5)(_prefs("library"))
scene("desktop/prefs-input", settle=0.5)(_prefs("input", "SFC"))


@scene("desktop/prefs-console-folders", settle=1.0)
def prefs_console_folders(ctx):
    """Library's Console Folders subpage: a row per console, its icon first (issue 1544)."""
    ctx.show("SFC", view_mode="cover")
    prefs = ctx.win._open_preferences(page="library")
    ctx.dialog_cleanup()
    ctx.pump(0.3)
    prefs._console_folders_row.emit("activated")
# Each core named with its version, "melonDS v1.1" (issue 1405).
scene("desktop/prefs-cores", settle=0.5)(_prefs("cores", before=_versioned_cores))


@scene("desktop/prefs-input-3ds", settle=1.0)
def prefs_input_3ds(ctx):
    from gi.repository import Graphene, Gtk

    ctx.show("SFC", view_mode="cover")
    prefs = ctx.win._open_preferences(page="input", console="N3DS")
    ctx.dialog_cleanup()
    ctx.pump(1.0)
    group = prefs._drawing_group
    scroller = group.get_ancestor(Gtk.ScrolledWindow)
    # The drawing's heading at the top of the page: the page opens above it.
    _ok, point = group.compute_point(scroller, Graphene.Point())
    adjustment = scroller.get_vadjustment()
    adjustment.set_value(adjustment.get_value() + point.y - 70)


@scene("desktop/library-backup-rows")
def library_backup_rows(ctx):
    from openemux.core import library_restore

    ctx.show("SFC", view_mode="cover")
    # As after a restore: "Undo the last restore" shows too.
    ctx.patch_object(library_restore, "can_undo", return_value=True)
    prefs = ctx.win._open_preferences(page="system")
    ctx.pump(0.5)
    prefs._library_backup_rows["undo"].grab_focus()
    ctx.pump(0.5)
    prefs._library_backup_rows["backup"].grab_focus()
    ctx.dialog_cleanup()


@scene("desktop/library-backup-ask")
def library_backup_ask(ctx):
    from openemux.core.library_backup import plan_backup

    ctx.show("SFC", view_mode="cover")
    ctx.win.library_backup._confirm_backup(plan_backup(ctx.stage.roms))
    ctx.dialog_cleanup()


def _library_restore_plan(ctx):
    """A backup from another computer: some games here already, some with no file."""
    from openemux.core.library_backup import KIND_GAME
    from openemux.core.library_restore import Backup, RestoreFile, RestorePlan

    size = 48 * 1024 * 1024
    plan = RestorePlan(
        files=[RestoreFile(f"roms/PS/{n}.chd", ctx.stage.roms / "PS" / f"{n}.chd", KIND_GAME, size, 0) for n in range(26)],
        found={f"g{n}": "" for n in range(64)},
        waiting={"g64": "", "g65": ""},
        kept=["one"],
        left_out=["one"],
        cleared=["one", "two", "three"],
    )
    return Backup(None, "2026-12-20T18:30:00", {}, {}, [], {}), plan


def _library_restore_preview(ctx):
    """The games of that backup, by group, with what a merge adds (issue 1479)."""
    from openemux.core import library_preview as lp

    games = sorted(ctx.win.playlist_manager.indexed_roms().items(), key=lambda item: item[1][1])

    def game(path, console, name, changes=()):
        return lp.PreviewGame(name, console, path, {"path": path, "console": console, "name": name}, changes=list(changes))

    changes = [
        [("favorite",), ("collections", 2), ("play_time", 4 * 3600, 9 * 3600)],
        [("hidden",), ("info",)],
        [("times_played", 3, 7), ("cover",)],
        [],
        [("cheats",), ("settings",)],
        [],
    ]
    here = [game(path, console, name, changes[n % len(changes)]) for n, (path, (console, name, _size)) in enumerate(games[:9])]
    new = [game(path, console, name) for path, (console, name, _size) in games[9:13]]
    waiting = [lp.PreviewGame(name, console, path, {}) for path, (console, name, _size) in games[13:15]]
    left_out = [lp.PreviewGame("Pixel Quest (Rev 1)", "SFC", "/x", {})]
    cleared = [game(path, console, name) for path, (console, name, _size) in games[15:17]]
    return lp.Preview(
        None, {"here": here, "new": new, "waiting": waiting, "left_out": left_out, "cleared": cleared}
    )


def _library_restore_dialog(ctx, mode):
    from openemux.ui.library_restore_dialog import RestorePreviewDialog

    backup, plan = _library_restore_plan(ctx)
    dialog = RestorePreviewDialog(ctx.win, backup, plan, _library_restore_preview(ctx), lambda _mode: None)
    dialog.mode_rows[mode].check.set_active(True)
    dialog.present(ctx.win)
    ctx.dialog_cleanup()
    return dialog


@scene("desktop/library-restore-ask")
def library_restore_ask(ctx):
    ctx.show("SFC", view_mode="cover")
    _library_restore_dialog(ctx, "replace")


@scene("desktop/library-restore-merge", state="merge")
def library_restore_merge(ctx):
    ctx.show("SFC", view_mode="cover")
    _library_restore_dialog(ctx, "merge")


@scene("desktop/library-restore-narrow", state="narrow", size=(360, 780), themes=("dark",))
def library_restore_narrow(ctx):
    ctx.show("SFC", view_mode="cover")
    _library_restore_dialog(ctx, "merge")


@scene("desktop/prefs-input-ps2", settle=1.0)
def prefs_input_ps2(ctx):
    _prefs_input_drawing(ctx, "PS2")


@scene("desktop/quick-controller", size=(1280, 1000), settle=1.0)
def quick_controller(ctx):
    """The quick controller setup of a console page (issue 1578)."""
    ctx.show("PS", view_mode="cover")
    ctx.win.open_quick_controller("PS")
    ctx.dialog_cleanup()


@scene("desktop/quick-controller-narrow", state="capturing, narrow", size=(520, 900),
       themes=("dark",), settle=1.0)
def quick_controller_narrow(ctx):
    """Narrow: a bottom sheet, the bar wrapping, Save state waiting for a key."""
    ctx.show("SFC", view_mode="cover")
    dialog = ctx.win.open_quick_controller("SFC")
    ctx.dialog_cleanup()
    ctx.pump(0.3)
    dialog._start_capture("save_state", False)
    ctx.cleanups.append(dialog._cancel_capture)


def _prefs_input_drawing(ctx, console, anchor="_drawing_group", above=70):
    """Preferences, Input, scrolled to ``console``'s ``anchor`` widget."""
    from gi.repository import Graphene, Gtk

    ctx.show("SFC", view_mode="cover")
    prefs = ctx.win._open_preferences(page="input", console=console)
    ctx.dialog_cleanup()
    ctx.pump(1.0)
    group = getattr(prefs, anchor)
    scroller = group.get_ancestor(Gtk.ScrolledWindow)
    _ok, point = group.compute_point(scroller, Graphene.Point())
    adjustment = scroller.get_vadjustment()
    adjustment.set_value(adjustment.get_value() + point.y - above)


@scene("desktop/prefs-input-wii", settle=1.0)
def prefs_input_wii(ctx):
    """The Wii (issue 1513): the Wii Remote and Nunchuk drawing, the
    controller the "Controller type" row's Automatic gives most games."""
    _prefs_input_drawing(ctx, "WII")


@scene("desktop/prefs-input-pokemini", settle=1.0)
def prefs_input_pokemini(ctx):
    _prefs_input_drawing(ctx, "POKEMINI")


@scene("desktop/theme-picker", settle=0.5, themes=("dark", "light", "nord"))
def theme_picker(ctx):
    ctx.show("SFC", view_mode="cover")
    prefs = ctx.win._open_preferences(page="system")
    ctx.pump(0.3)
    prefs.theme_picker.combo.grab_focus()
    ctx.dialog_cleanup()


@scene("desktop/wallpaper-rows", settle=1.5)
def wallpaper_rows(ctx):
    ctx.show("SFC", view_mode="cover")
    prefs = ctx.win._open_preferences(page="system")
    ctx.pump(0.3)
    cover = next((ctx.stage.roms / "SFC").rglob("*.png"))
    prefs.wallpaper_rows.choose(str(cover))
    ctx.pump(1.0)
    prefs.wallpaper_rows.row.grab_focus()
    ctx.dialog_cleanup()


@scene("desktop/theme-editor", settle=1.0)
def theme_editor(ctx):
    from openemux.core.custom_themes import Theme
    from openemux.ui import theming

    ctx.show("SFC", view_mode="cover")
    prefs = ctx.win._open_preferences(page="system")
    ctx.pump(0.3)
    prefs.theme_picker.open_editor(Theme("", "My theme", "dark"), is_new=True)
    ctx.dialog_cleanup()
    ctx.cleanups.append(theming.restore)


@scene("desktop/first-boot", themes=("light", "dark"))
def first_boot(ctx):
    from openemux.ui.first_boot_window import FirstBootWindow

    window = FirstBootWindow(application=ctx.win.get_application(), locale="en")
    window.set_default_size(*ctx.win.get_default_size())
    window.present()
    ctx.capture_window = window

    def close():
        window.finish()
        window.destroy()
    ctx.cleanups.append(close)


def _welcome(ctx):
    ctx.show("SFC", view_mode="cover")
    ctx.win._open_welcome()
    ctx.dialog_cleanup()


scene("desktop/welcome", settle=1.0)(_welcome)
scene("patterns/welcome-tour", settle=1.0, themes=("dark",))(_welcome)


@scene("desktop/empty-library", state="empty")
def empty_library(ctx):
    ctx.patch_object(ctx.win, "_discover_visible_consoles", return_value=[])
    ctx.win.refresh_library(force=True)


def _trophies(ctx):
    """Two games mastered and three completed (issue 1476), one of each by
    RetroAchievements, on different days; put back after the scene."""
    import time as _time

    store = ctx.win.game_metadata
    picks = [
        (ctx.game("SFC", 0), "mastered", "2026-12-03", False),
        (ctx.game("GBA", 0), "mastered", "2026-11-18T20:10:00+00:00", True),
        (ctx.game("FC", 0), "completed", "2026-12-21", False),
        (ctx.game("MD", 0), "completed", "2026-12-09T18:00:00+00:00", True),
        (ctx.game("SFC", 2), "completed", "2026-06-01", False),
    ]
    paths = [game["path"] for game, *_rest in picks]
    ctx.cleanups.append(lambda: store.update_many({path: {"status": ""} for path in paths}))
    for game, status, day, by_ra in picks:
        if by_ra:
            store.suggest_status(game["path"], status, "retroachievements", day)
            continue
        stamp = _time.mktime(_time.strptime(day, "%Y-%m-%d")) + 12 * 3600
        ctx.patch_object(store, "_clock", return_value=stamp)
        store.update_many({game["path"]: {"status": status}})
    ctx.win.refresh_trophies()
    ctx.pump(0.3)


def _show_trophies(ctx):
    from openemux.ui.scopes import TROPHIES_ID

    ctx.win.sidebar.select(TROPHIES_ID)
    ctx.pump(0.5)


@scene("desktop/trophy-case", themes=("dark", "light", "gruvbox-light"), settle=1.0)
def trophy_case(ctx):
    ctx.show("all", view_mode="cartridge")
    _trophies(ctx)
    _show_trophies(ctx)


@scene("desktop/trophy-case-narrow", state="narrow", size=(360, 780), themes=("dark",), settle=1.0)
def trophy_case_narrow(ctx):
    ctx.show("all", view_mode="cover")
    _trophies(ctx)
    _show_trophies(ctx)
    ctx.win.split_view.set_show_content(True)


@scene("desktop/trophy-case-empty", state="empty", themes=("dark",), settle=0.5)
def trophy_case_empty(ctx):
    from openemux.ui.scopes import TROPHIES_ID

    ctx.show("all", view_mode="cover")
    _trophies(ctx)
    _show_trophies(ctx)
    store = ctx.win.game_metadata
    for game in ctx.win.trophy_case.entries():
        store.update_many({game["path"]: {"status": ""}})
    ctx.win.refresh_trophies()
    ctx.pump(0.3)
    ctx.win.sidebar.select(TROPHIES_ID)


# -- Big Picture --------------------------------------------------------------
# Big Picture is always dark (its own palette); a ready-made theme maps onto it.

BP = dict(size=BIG_PICTURE, themes=("dark",))
BP_THEMED = dict(size=BIG_PICTURE, themes=("dark", "nord", "gruvbox-light"))


def _bp_lift(ctx):
    """Draw a focused picture lifted, as with animations on (issue 1534).

    The gallery runs with ``gtk-enable-animations`` off, the reduced-motion
    look: only the shadow. ``.animated`` on the window adds the scale.
    """
    if not ctx.win.has_css_class("animated"):
        ctx.win.add_css_class("animated")
        ctx.cleanups.append(lambda: ctx.win.remove_css_class("animated"))


def _bp_played(ctx):
    """Three games played at different times, so Home's row is in an order."""
    _play_log(ctx)
    ctx.win.play_history.update_many({
        ctx.game(console)["path"]: {"last_played": time.time() - hours * 3600, "play_count": 1}
        for console, hours in (("PS", 2), ("SFC", 5), ("GBA", 30))
    })


@scene("big-picture/home", state="focus", settle=1.0, **BP_THEMED)
def bp_home(ctx):
    """Home (issue 1534): Jump back in over the consoles, the first game focused."""
    _bp_lift(ctx)
    _bp_played(ctx)
    shell = ctx.big_picture()
    shell.home.refresh()
    ctx.pump(0.5)
    shell.home.focus_default()
    ctx.win.navigation.refresh_hints(force=True)


@scene("big-picture/home-nothing-played", state="card focus", **BP)
def bp_home_nothing_played(ctx):
    ctx.patch_object(ctx.win.pages, "recent_entries", return_value=[])
    shell = ctx.big_picture()
    shell.home.refresh()
    shell.home.cards[0].grab_focus()
    ctx.win.navigation.refresh_hints(force=True)


@scene("big-picture/home-empty", state="empty library", **BP)
def bp_home_empty(ctx):
    shell = ctx.big_picture()
    ctx.patch_object(shell, "game_count", return_value=0)
    shell.home.refresh()
    shell.home.focus_default()
    ctx.win.navigation.refresh_hints(force=True)
    ctx.pump(0.3)
    ctx.win.queue_draw()  # the sections just hidden leave no trace in the capture


def _bp_collections(ctx):
    _trophies(ctx)
    win = ctx.win
    win.playlist_manager.toggle_favorite(ctx.game("SFC", 0))  # no toast in the picture
    slug = win.collection_manager.create("Couch co-op")
    win.collection_manager.add(slug, [ctx.game("SFC", 1)["path"], ctx.game("FC", 0)["path"]])
    win.refresh_library(force=True)
    ctx.pump(0.3)
    shell = ctx.big_picture()
    shell.switch_tab("collections")
    ctx.pump(0.3)
    return shell


@scene("big-picture/collections", state="Trophy Case focus", **BP)
def bp_collections(ctx):
    from openemux.ui.scopes import TROPHIES_ID

    shell = _bp_collections(ctx)
    page = shell.collections_page()
    next(card for card in page.cards if card.scope_id == TROPHIES_ID).grab_focus()
    ctx.win.navigation.refresh_hints(force=True)


@scene("big-picture/collections-empty", state="empty", **BP)
def bp_collections_empty(ctx):
    shell = ctx.big_picture()
    shell.switch_tab("collections")
    page = shell.collections_page()
    ctx.patch_object(page, "scopes", return_value=[])
    page.refresh()
    page.focus_default()
    ctx.pump(0.3)
    ctx.win.navigation.refresh_hints(force=True)
    ctx.win.queue_draw()


@scene("big-picture/trophy-case", **BP, settle=1.0)
def bp_trophy_case(ctx):
    from openemux.ui.scopes import TROPHIES_ID

    _trophies(ctx)
    shell = ctx.big_picture()
    shell.switch_tab("collections")
    shell.open_collection(TROPHIES_ID)
    ctx.pump(0.8)


@scene("big-picture/home-3ds", state="focus", **BP)
def bp_home_3ds(ctx):
    _add_3ds_games(ctx)
    _focus_console_card(ctx, "bp-shelf-n3ds")


@scene("big-picture/home-ps2", state="focus", **BP)
def bp_home_ps2(ctx):
    _add_ps2_games(ctx)
    _focus_console_card(ctx, "bp-shelf-ps2")


@scene("big-picture/home-wii", state="focus", **BP)
def bp_home_wii(ctx):
    _add_wii_games(ctx)
    _focus_console_card(ctx, "bp-shelf-wii")


@scene("big-picture/home-pokemini", state="focus", **BP)
def bp_home_pokemini(ctx):
    _add_pokemini_games(ctx)
    _focus_console_card(ctx, "bp-shelf-pokemini")


def _focus_console_card(ctx, css_class):
    """A console's tall card on Home, focused and scrolled to."""
    ctx.patch_object(ctx.win.pages, "recent_entries", return_value=[])
    shell = ctx.big_picture()
    shell.home.refresh()
    card = next(card for card in shell.home.cards if card.has_css_class(css_class))
    card.grab_focus()
    ctx.pump(0.3)
    ctx.win.navigation.refresh_hints(force=True)


@scene("foundations/focus-fill-big-picture", state="gamepad focus", **BP)
def bp_focus_fill(ctx):
    ctx.patch_object(ctx.win.pages, "recent_entries", return_value=[])
    shell = ctx.big_picture()
    shell.home.refresh()
    shell.home.cards[1].grab_focus()
    ctx.win.navigation.refresh_hints(force=True)


@scene("big-picture/tabs-desktop", state="focus", **BP)
def bp_tabs_desktop(ctx):
    shell = ctx.big_picture()
    shell.tab_bar.desktop_button.grab_focus()
    ctx.win.navigation.refresh_hints(force=True)


@scene("big-picture/tabs-gamepad", state="gamepad, tab focus", **BP)
def bp_tabs_gamepad(ctx):
    """The bar with a pad in hand: LB and RB beside the tabs (issue 1534)."""
    shell = ctx.big_picture()
    shell.switch_tab("library")
    ctx.pump(0.5)
    nav = ctx.win.navigation
    ctx.patch_object(nav, "gamepad_connected", new=True)
    nav._set_source("gamepad")
    shell.tab_bar.focus_current()
    ctx.pump(0.2)
    nav.refresh_hints(force=True)


def _bp_games(ctx, view):
    _bp_lift(ctx)
    ctx.win.config_manager.set_big_picture_view_mode(view)
    shell = ctx.big_picture()
    shell.open_library("GBA")
    ctx.pump(0.8)
    shell.library.focus_default()
    ctx.pump(0.5)
    return shell


@scene("big-picture/games-cartridges", state="gamepad", **BP_THEMED, settle=1.5)
def bp_games_cartridges(ctx):
    _bp_games(ctx, "cartridge")
    ctx.win.navigation._set_source("gamepad")
    ctx.win.navigation.refresh_hints(force=True)


@scene("big-picture/games-covers", **BP, settle=1.0)
def bp_games_covers(ctx):
    _bp_games(ctx, "cover")


@scene("big-picture/games-list", **BP)
def bp_games_list(ctx):
    _bp_games(ctx, "list")


@scene("big-picture/games-filter", state="two facets on", **BP, settle=1.0)
def bp_games_filter(ctx):
    """The Filter chip's chooser (issue 1534): any number of facets, All clears."""
    from openemux.core import library_facets

    shell = _bp_games(ctx, "cover")
    games = shell.library
    games.set_facets({library_facets.FAVORITES, library_facets.NEVER_PLAYED})
    games.open_filter()
    ctx.pump(0.5)
    ctx.win.navigation.refresh_hints(force=True)


@scene("big-picture/games-header", state="Sort focus", **BP, settle=1.0)
def bp_games_header(ctx):
    """Menu on the games: the Sort chip, Filter beside it (issue 1534)."""
    from openemux.core import library_facets

    shell = _bp_games(ctx, "cover")
    games = shell.library
    games.set_facets({library_facets.FAVORITES})
    games.focus_header()
    ctx.win.navigation.refresh_hints(force=True)


@scene("big-picture/games-collection", state="from Collections", **BP, settle=1.0)
def bp_games_collection(ctx):
    """A collection's games, pushed over Collections with the way back."""
    shell = _bp_collections(ctx)
    from openemux.ui.scopes import FAVORITES_ID

    shell.open_collection(FAVORITES_ID)
    ctx.pump(0.8)
    shell.library.focus_default()
    ctx.pump(0.3)
    ctx.win.navigation.refresh_hints(force=True)


@scene("big-picture/games-notices", state="task and cores chips", **BP, settle=1.0)
def bp_games_notices(ctx):
    """The tasks as chips in the games page's header row (issue 1527)."""
    from openemux.core.core_offers import CoreOfferState

    shell = _bp_games(ctx, "cartridge")
    task = ctx.win.tasks.begin("covers", "Syncing covers", total=278)
    ctx.win.tasks.update(task, current=4)
    ctx.cleanups.append(lambda: ctx.win.tasks.finish(task))
    outdated = ["mgba_libretro.so", "gpsp_libretro.so"]
    _cores_offer(ctx, CoreOfferState(outdated=outdated, outdated_by_console={"GBA": outdated}))
    shell.sync_status()
    ctx.pump(0.3)
    shell.library.banners.cores.grab_focus()
    ctx.win.navigation.refresh_hints(force=True)


@scene("big-picture/games-selection", state="selection", **BP, settle=3.5)
def bp_games_selection(ctx):
    _bp_games(ctx, "cover")
    ctx.pad("search", "right", "confirm", "right")
    ctx.keyboard_hints()
    ctx.cleanups.append(lambda: ctx.win.leave_selection_mode(clear=True))


def _bp_card(ctx, console="GBA", index=0, view=None):
    """A game's details card over the games page it opens from (issue 1535).

    The card's backdrop is a still of that page, so the page is drawn first.
    """
    config = ctx.win.config_manager
    if view is not None:
        before = config.get_big_picture_settings()["view_mode"]
        config.set_big_picture_view_mode(view)
        ctx.cleanups.append(lambda: config.set_big_picture_view_mode(before))
    shell = ctx.big_picture()
    shell.open_library(console)
    ctx.pump(0.8)
    shell.library.focus_default()
    ctx.pump(0.5)
    shell.open_details(ctx.game(console, index))
    ctx.pump(0.8)
    return shell


@scene("big-picture/details", **BP, settle=1.0)
def bp_details(ctx):
    # Big Picture's cartridge view (its default): the card shows the
    # cartridge (issue 1275), Continue focused.
    _bp_card(ctx)


@scene("big-picture/details-cover", state="opened from the cover view", **BP, settle=1.0)
def bp_details_cover(ctx):
    _bp_card(ctx, view="cover")


@scene("big-picture/details-card-states", state="a save state focused", **BP, settle=1.0)
def bp_details_card_states(ctx):
    """The card's save states row (issue 1535): the automatic state and two slots."""
    from openemux.core import save_states

    win = ctx.win
    game = ctx.game("GBA", 0)
    win.config_manager.set_auto_resume(True)
    states = win.config_manager.get_console_states_dir("GBA")
    states.mkdir(parents=True, exist_ok=True)
    stem = save_states.rom_state_stem(game["path"])
    from pathlib import Path

    from gi.repository import GdkPixbuf

    made = [states / f"{stem}.state.auto"]
    made[0].write_bytes(b"\0")
    for slot, colour in ((1, 0x3B82F6FF), (2, 0xF59E0BFF)):
        # A plain made-up screenshot per slot: a colour, never a game's frame.
        state = states / f"{stem}.state{slot}"
        state.write_bytes(b"\0")
        shot = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, 160, 120)
        shot.fill(colour)
        shot.savev(str(state) + ".png", "png", [], [])
        made += [state, Path(str(state) + ".png")]
    ctx.cleanups.append(lambda: [path.unlink(missing_ok=True) for path in made])
    shell = _bp_card(ctx)
    detail = shell._details.detail
    detail.state_tiles[1].grab_focus()
    win.navigation.refresh_hints(force=True)


@scene("big-picture/details-rows", state="row focus", **BP, settle=0.5)
def bp_details_rows(ctx):
    _versioned_cores(ctx)
    shell = _bp_card(ctx)
    shell._details.detail.core_row.grab_focus()
    ctx.win.navigation.refresh_hints(force=True)


@scene("big-picture/details-hidden", state="Unhide row focus", **BP, settle=0.5)
def bp_details_hidden(ctx):
    game = ctx.game("GBA", 0)
    _hide(ctx, game)
    shell = ctx.big_picture()
    shell.open_library("GBA")
    ctx.pump(0.8)
    shell.open_details(game)
    ctx.pump(0.8)
    shell._details.detail.hide_row.grab_focus()
    ctx.win.navigation.refresh_hints(force=True)


@scene("big-picture/chooser", **BP)
def bp_chooser(ctx):
    _versioned_cores(ctx)
    shell = ctx.big_picture()
    shell.open_details(ctx.game("GBA", 0))
    ctx.pump(0.5)
    shell._details.detail._open_core_chooser()


@scene("big-picture/graphics", state="a game's Graphics list", **BP, settle=0.5)
def bp_graphics(ctx):
    """The details page's Graphics list (issue 1530): the test first, then each setting."""
    rom = _graphics_game(ctx)
    shell = ctx.big_picture()
    shell.open_details(ctx.game("GBA", 0))
    ctx.pump(0.5)
    detail = shell._details.detail
    detail.rom = rom
    detail._open_graphics()


@scene("big-picture/details-play-together", state="Play together focus", **BP, settle=1.0)
def bp_details_play_together(ctx):
    """A game that plays together: its Play together row (issues 1274, 1535)."""
    shell = _bp_card(ctx, "SFC")
    detail = shell._details.detail
    detail.play_together_row.grab_focus()
    ctx.win.navigation.refresh_hints(force=True)


@scene("big-picture/details-retroarch-changes", state="Discard changes focus", **BP, settle=1.0)
def bp_details_retroarch_changes(ctx):
    """A game changed in RetroArch: the badge, and Discard changes (issue 1567)."""
    _retroarch_changes(ctx, ctx.game("SFC", 0))
    shell = _bp_card(ctx, "SFC")
    detail = shell._details.detail
    detail.discard_changes_button.grab_focus()
    ctx.win.navigation.refresh_hints(force=True)


@scene("big-picture/chooser-play-together", **BP, settle=0.5)
def bp_chooser_play_together(ctx):
    """Play together's Host / Join chooser, with its back link (issue 1274)."""
    shell = ctx.big_picture()
    shell.open_details(ctx.game("SFC", 0))
    ctx.pump(0.5)
    shell._details.detail._open_play_together()


@scene("big-picture/netplay-host", **BP, settle=0.5)
def bp_netplay_host(ctx):
    shell = ctx.big_picture()
    rom = ctx.game("SFC", 0)
    shell.open_details(rom)
    ctx.pump(0.5)
    page = shell.netplay_host_page(
        ctx.win.t, rom.get("name", ""), "Super Nintendo", ["192.168.1.20"], "K7P4QX", lambda: None,
    )
    page.present(ctx.win)


@scene("big-picture/netplay-join", state="error", **BP, settle=0.5)
def bp_netplay_join(ctx):
    shell = ctx.big_picture()
    rom = ctx.game("SFC", 0)
    shell.open_details(rom)
    ctx.pump(0.5)
    page = shell.netplay_join_page(
        ctx.win.t, lambda *_a: None, address="192.168.1.20",
        game=rom.get("name", ""), console="Super Nintendo",
    )
    page.present(ctx.win)
    page._set_code("K7P4QX")
    page.show_error(ctx.win.t("netplay.error.wrong_code"))


@scene("big-picture/text-entry", **BP)
def bp_text_entry(ctx):
    ctx.patch("openemux.ui.bigpicture.settings.default_device_name", return_value="Living Room PC")
    ctx.patch("socket.gethostname", return_value="living-room-pc")
    ctx.win.config_manager.set_share_device_name("Living Room PC")
    shell = ctx.big_picture()
    page = shell.open_settings("share")
    ctx.pump(0.3)
    page.sections["share"]._edit_device_name()


@scene("big-picture/osk-search", **BP, settle=0.8)
def bp_osk(ctx):
    shell = _bp_games(ctx, "cover")
    shell.show_search()
    shell.osk.type_char("M")
    shell.osk.type_char("A")


@scene("big-picture/file-browser", state="marked", **BP)
def bp_file_browser(ctx):
    shell = ctx.big_picture()
    page = shell.open_browser("files", lambda paths: None)
    page.open("files", lambda paths: None, folder=str(ctx.stage.roms / "GBA"))
    ctx.pump(0.4)
    files = [row for row in page.rows if not row.entry.is_dir]
    page.toggle_mark(files[0])
    files[1].grab_focus()
    ctx.win.navigation.refresh_hints(force=True)


@scene("big-picture/import", **BP)
def bp_import(ctx):
    ctx.big_picture().open_import()


@scene("big-picture/recent-empty", state="empty", **BP)
def bp_recent_empty(ctx):
    ctx.patch_object(ctx.win.play_history, "recent", return_value=[])
    ctx.big_picture().open_recent()


@scene("big-picture/recent", state="focus", settle=0.8, **BP)
def bp_recent(ctx):
    # Last played in an order that is not by name: the picture shows which one it is.
    _bp_played(ctx)
    ctx.big_picture().open_recent()


@scene("big-picture/statistics", state="row focus", settle=0.8, **BP_THEMED)
def bp_statistics(ctx):
    _play_log(ctx)
    shell = ctx.big_picture()
    shell.open_recent()
    page = shell.open_statistics()
    ctx.pump(0.5)
    ctx.pad("down")
    ctx.keyboard_hints()
    page.scroller.get_vadjustment().set_value(0)


@scene("big-picture/settings", state="row focus", **BP)
def bp_settings(ctx):
    page = ctx.big_picture().open_settings("theme")
    ctx.pump(0.3)
    page.sections["theme"].rows["bp_text_size"].grab_focus()
    ctx.win.navigation.refresh_hints(force=True)


@scene("big-picture/settings-library-backup", state="row focus", **BP)
def bp_settings_library_backup(ctx):
    page = ctx.big_picture().open_settings("system")
    ctx.pump(0.3)
    page.sections["system"].rows["library_backup"].grab_focus()
    ctx.win.navigation.refresh_hints(force=True)


@scene("big-picture/library-restore-mode", state="Replace focused", **BP)
def bp_library_restore_mode(ctx):
    ctx.big_picture().open_settings("system")
    ctx.pump(0.3)
    backup, plan = _library_restore_plan(ctx)
    ctx.win.library_backup._choose_mode(backup, plan, _library_restore_preview(ctx))
    ctx.pump(0.5)
    ctx.win.navigation.refresh_hints(force=True)


@scene("big-picture/library-restore-ask", state="merge", **BP)
def bp_library_restore_ask(ctx):
    ctx.big_picture().open_settings("system")
    ctx.pump(0.3)
    backup, plan = _library_restore_plan(ctx)
    ctx.win.library_backup._ask_mode(backup, plan, _library_restore_preview(ctx), "merge")
    ctx.dialog_cleanup()


@scene("big-picture/library-restore-games", state="merge", **BP)
def bp_library_restore_games(ctx):
    ctx.big_picture().open_settings("system")
    ctx.pump(0.3)
    backup, plan = _library_restore_plan(ctx)
    ctx.win.library_backup._show_games(backup, plan, _library_restore_preview(ctx), "merge")
    ctx.pump(0.5)
    ctx.win.navigation.refresh_hints(force=True)


@scene("big-picture/settings-input", **BP)
def bp_settings_input(ctx):
    ctx.big_picture().open_settings("input", console="GBA")


@scene("big-picture/settings-input-capture", state="capture", **BP)
def bp_settings_input_capture(ctx):
    page = ctx.big_picture().open_settings("input", console="GBA")
    ctx.pump(0.5)
    page.input._start_capture("select", sequence_mode=False)
    ctx.pump(0.1)
    page.input._stop_countdown()
    ctx.cleanups.append(page.input._cancel_capture)


def _bp_confirm(ctx):
    page = ctx.big_picture().open_settings("roms")
    ctx.pump(0.3)
    page.entries["roms"].grab_focus()
    page.sections["roms"]._confirm_restore_order()
    ctx.dialog_cleanup()


scene("big-picture/confirm-dialog", **BP)(_bp_confirm)
scene("patterns/bp-confirm", **BP)(_bp_confirm)


def _bp_task_banner(ctx):
    shell = ctx.big_picture()
    task = ctx.win.tasks.begin("covers", "Syncing covers", total=278)
    ctx.win.tasks.update(task, current=4)
    shell.sync_status()
    shell.home.cards[0].grab_focus()
    ctx.cleanups.append(lambda: ctx.win.tasks.finish(task))


scene("big-picture/home-banner", state="task", **BP)(_bp_task_banner)
scene("patterns/bp-task-banner", state="task", **BP)(_bp_task_banner)


@scene("big-picture/home-cores-banner", state="update", **BP)
def bp_cores_banner(ctx):
    from openemux.core.core_offers import CoreOfferState

    shell = ctx.big_picture()
    outdated = ["snes9x_libretro.so", "genesis_plus_gx_libretro.so", "mgba_libretro.so"]
    _cores_offer(ctx, CoreOfferState(outdated=outdated, outdated_by_console={"SFC": outdated[:1]}))
    shell.sync_status()
    shell.home.cards[0].grab_focus()


class _RunningGame:
    """A stand-in for a running RetroArch: the pause menu needs one to open over."""

    def poll(self):
        return None


def _bp_pause(ctx, hardcore=False):
    """The pause menu over a demo game, its command channel stubbed (issue 1536)."""
    from openemux.ui.bigpicture.pause_menu import PauseMenuWindow

    ctx.big_picture()
    win = ctx.win
    runtime = win.runtime_manager
    rom = ctx.game("SFC", 0)
    runtime.active_process = _RunningGame()
    runtime.active_rom = {"path": rom["path"], "console": "SFC"}
    runtime._launched_at = time.monotonic() - 12 * 60
    ctx.patch_object(runtime, "send_command", return_value=True)
    ctx.patch_object(PauseMenuWindow, "fullscreen")
    if hardcore:
        store = win.config_manager.achievements
        for name in ("is_signed_in", "get_enabled", "get_hardcore"):
            ctx.patch_object(store, name, return_value=True)
    win.pause_menu = PauseMenuWindow(win)
    win.pause_menu.set_default_size(*win.get_default_size())
    win.open_pause_menu()
    ctx.capture_window = win.pause_menu

    def close():
        win.pause_menu.close_menu()
        runtime.active_process = None
        win.pause_menu.destroy()
    ctx.cleanups.append(close)


@scene("big-picture/pause", state="Continue focus", **BP, settle=1.0)
def bp_pause(ctx):
    _bp_pause(ctx)


@scene("big-picture/pause-hardcore", state="hardcore", **BP, settle=1.0)
def bp_pause_hardcore(ctx):
    _bp_pause(ctx, hardcore=True)


@scene("big-picture/splash-error", state="error", **BP)
def bp_splash_error(ctx):
    shell = ctx.big_picture()
    shell.splash.show_starting(ctx.game("GBA", 0))
    shell.splash.show_error(
        "RetroArch was not found. Install it from your distribution, or with "
        "`flatpak install flathub org.libretro.RetroArch`, or set runtime.retroarch.binary "
        "to a RetroArch of your own.")
    ctx.cleanups.append(shell.splash.close)


# 1600x900: the largest 16:9 window the devbox screen (1600x1000) holds whole.
@scene("foundations/big-picture-text-150", state="text 150%", size=(1600, 900), themes=("dark",))
def bp_text_150(ctx):
    ctx.win.config_manager.set_big_picture_text_size(150)
    shell = ctx.big_picture()
    shell.apply_scale()
    shell.home.cards[0].grab_focus()
