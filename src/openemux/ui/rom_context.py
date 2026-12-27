"""A ROM card's context menu: every row of it, and the services behind them.

Two halves that only made sense together. The data-driven submenus -- a
shader, a core, a save state, a collection for a single game -- have been
assembled here from the start, so the card does not have to know about every
subsystem. The rest of the menu (favourite, the artwork submenu, reveal,
rename, delete) was built inside the card itself, which is how a card widget
came to own a hundred lines of menu policy (issue #238). Both are here now.

The card is read, never driven: :func:`card_menu_entries` asks it what it is
showing and returns rows. Presenting them is still the card's business, since
the popover is parented to it.
"""

from openemux.ui import steam_flow
from openemux.core import cartridge_colors, cartridge_render, play_status
from openemux.core.library_view import renders_cartridge
from openemux.core.rom_actions import can_rename
from openemux.core.scraper import COVER_ART, LABEL_ART
from openemux.ui.context_menu import SEPARATOR, Submenu
from openemux.ui.console_icons import HIDDEN_ICON
from openemux.ui.icons import SHARE_ICON
from openemux.core.collections import KIND_SMART
from openemux.ui.scopes import collection_slug, is_collection_scope


#: The selected games wear different shell colors: no row is checked.
MIXED_COLORS = object()
#: The selected games have different play statuses: no row is checked.
MIXED_STATUSES = object()


def card_menu_entries(card):
    """Every row of ``card``'s context menu, in order.

    ``card`` supplies the strings and the answers: what it is showing, whether
    the ROM is a favourite, whether there is local artwork to remove, and
    which of rename/delete the grid was given a handler for.
    """
    t = card.t
    rom = card.rom
    is_favorite = card.is_favorite(rom)
    entries = []
    services = card.context_services
    if services is not None:
        # Everything about the game, in one window with tabs (issues 913 and
        # 1082). A card that is part of a multi-selection edits them all.
        count = services.selection_count(rom)
        if count > 1:
            entries.append(
                (t("context.metadata.many", count=count), "rom.metadata", "text-x-generic-symbolic")
            )
        else:
            entries.append((t("context.details"), "rom.details", "document-properties-symbolic"))
    entries.append(
        (
            t("context.favorite.remove") if is_favorite else t("context.favorite.add"),
            "rom.toggle-favorite",
            "starred-symbolic" if is_favorite else "non-starred-symbolic",
        ),
    )

    # The artwork lives in the details' Artwork tab (issue 1082): sync and
    # manage left the menu, where one misclick replaced a chosen label
    # without asking. The shell color came back (issue 1087). A card with no details to open keeps
    # its own way to choose or remove the art it shows (issue #77).
    if services is None:
        showing_label = bool(card.cartridge_frame_path) and card.supports_label()
        kind, art_dir = ("label", LABEL_ART) if showing_label else ("cover", COVER_ART)
        artwork_entries = [
            (
                t(f"context.{kind}.choose"),
                f"rom.choose-{kind}",
                "insert-image-symbolic" if showing_label else "image-x-generic-symbolic",
            )
        ]
        if card.has_local_cover(rom, art_dir):
            artwork_entries.append(
                (t(f"context.{kind}.remove"), f"rom.remove-{kind}", "user-trash-symbolic")
            )
        entries.append(
            Submenu(
                t(f"context.{kind}.artwork"), artwork_entries, "image-x-generic-symbolic"
            )
        )

    # Data-driven submenus. Their own section, between the artwork rows and
    # the file actions.
    if services is not None:
        extra = services.build_submenus(rom)
        if extra:
            entries.append(SEPARATOR)
            entries.extend(extra)

    # Own section: these act on the file on disk, not on the library entry.
    entries.append(SEPARATOR)
    entries.append((t("context.reveal"), "rom.reveal-in-files", "folder-open-symbolic"))
    if card.on_rename_rom and can_rename(rom):
        entries.append((t("context.rename"), "rom.rename", "document-edit-symbolic"))
    if card.on_delete_rom:
        entries.append((t("context.delete"), "rom.delete", "user-trash-symbolic"))
    return entries


class RomContextMenuServices:
    def __init__(self, window):
        self.win = window

    def build_submenus(self, rom):
        """Return the extra entries to splice into ``rom``'s context menu."""
        # Load state comes first and the collection entries last: picking up
        # where you left off is what people reach this menu for during play,
        # while filing a game away is housekeeping. The add/remove collection
        # pair stays adjacent -- they are two halves of the same thing.
        entries = []
        play_from = self._play_from_submenu(rom)
        if play_from is not None:
            entries.append(play_from)
        load_state = self._load_state_submenu(rom)
        if load_state is not None:
            entries.append(load_state)
        start_fresh = self._start_fresh_entry(rom)
        if start_fresh is not None:
            entries.append(start_fresh)
        together = self._play_together_entry(rom)
        if together is not None:
            entries.append(together)
        status = self._status_submenu(rom)
        if status is not None:
            entries.append(status)
        core = self._core_submenu(rom)
        if core is not None:
            entries.append(core)
        shader = self._shader_submenu(rom)
        if shader is not None:
            entries.append(shader)
        color = self._cartridge_color_submenu(rom)
        if color is not None:
            entries.append(color)
        entries.append(self._add_to_collection_submenu(rom))
        remove = self._remove_from_collection_entry(rom)
        if remove is not None:
            entries.append(remove)
        entries.append(self._hide_entry(rom))
        entries.append(self._share_entry(rom))
        entries.append(self._send_saves_entry(rom))
        steam = self._steam_submenu(rom)
        if steam is not None:
            entries.append(steam)
        return entries

    def _steam_submenu(self, rom):
        """Add to Steam / Remove from Steam, and "Steam artwork…" (issue 1164).

        Only where there is a Steam to add to. On a multi-selection it acts on
        every selected game: "Remove" when all of them are in Steam already.
        """
        flow = steam_flow.flow_for(self.win)
        if flow is None or not rom.get("path") or not flow.available():
            return None
        t = self.win.t
        targets = self.win._target_roms_for(rom)
        owned = flow.store.owned()  # read once, not once per selected game
        added = all(r.get("path") in owned for r in targets)
        if len(targets) > 1:
            label = t("steam.menu.remove_many" if added else "steam.menu.add_many", count=len(targets))
        else:
            label = t("steam.menu.remove" if added else "steam.menu.add")
        entries = [(label, (lambda r=targets: flow.toggle_roms(r)), None)]
        if len(targets) == 1:
            entries.append((t("steam.menu.artwork"), (lambda r=rom: flow.open_artwork(r)), None))
        return Submenu(t("steam.menu"), entries, "applications-games-symbolic")

    def selection_count(self, rom):
        """How many games the menu acts on: the selection ``rom`` is part of, or 1."""
        return len(self.win._target_roms_for(rom))

    def _hide_entry(self, rom):
        """Hide the game, or the selection it is part of; on the Hidden page,
        show it again (issue 1459)."""
        targets = self.win._target_roms_for(rom)
        hide = not self.win.hidden_games.is_hidden(rom)
        if len(targets) > 1:
            text = self.win.t("context.hide.many" if hide else "context.unhide.many", count=len(targets))
        else:
            text = self.win.t("context.hide" if hide else "context.unhide")
        return (
            text,
            (lambda r=targets: self.win.hidden_games.set_hidden(r, hide)),
            HIDDEN_ICON if hide else "view-reveal-symbolic",
        )

    def _share_entry(self, rom):
        # Always offered: when sharing cannot work here, the dialog says why.
        targets = self.win._target_roms_for(rom)
        if len(targets) > 1:
            text = self.win.t("share.menu.many", count=len(targets))
        else:
            text = self.win.t("share.menu.single")
        return (text, (lambda r=targets: self.win.share_roms(r)), SHARE_ICON)

    def _send_saves_entry(self, rom):
        # The saves alone (issue 1222); the dialog says when a game has none.
        targets = self.win._target_roms_for(rom)
        if len(targets) > 1:
            text = self.win.t("share.menu.saves_many", count=len(targets))
        else:
            text = self.win.t("share.menu.saves_single")
        return (text, (lambda r=targets: self.win.share_roms(r, saves_only=True)), SHARE_ICON)

    def _add_to_collection_submenu(self, rom):
        cm = self.win.collection_manager
        t = self.win.t
        # A smart playlist takes no game by hand (issue 1170).
        collections = [c for c in cm.list_collections() if c.get("kind") != KIND_SMART]
        entries = []
        for collection in collections:
            in_it = cm.contains(collection["slug"], rom.get("path", ""))
            entries.append(
                (
                    collection["name"],
                    (lambda r=rom, s=collection["slug"]: self.win.toggle_rom_in_collection(r, s)),
                    "emblem-ok-symbolic" if in_it else None,
                )
            )
        if collections:
            entries.append(SEPARATOR)
        # Creating a collection and adding the game in one step -- the common
        # case when the first game of a new grouping shows up.
        entries.append(
            (t("collections.new"), (lambda r=rom: self.win.create_collection_and_add(r)), "list-add-symbolic")
        )
        return Submenu(t("context.add_to_collection"), entries, "list-add-symbolic")

    def _remove_from_collection_entry(self, rom):
        # Only while viewing a collection: removing here never touches the file.
        scope = self.win.current_console
        if not is_collection_scope(scope):
            return None
        if self.win.collection_manager.is_smart(collection_slug(scope)):
            # Its games follow its rules: there is nothing to remove by hand.
            return None
        return (
            self.win.t("context.remove_from_collection"),
            (lambda r=rom: self.win.remove_rom_from_current_collection(r)),
            "list-remove-symbolic",
        )

    def _status_submenu(self, rom):
        """The play status (issue 1171), for the game or the selection it is
        part of. The check marks the status every one of them already has."""
        if not rom.get("path"):
            return None
        t = self.win.t
        targets = self.win._target_roms_for(rom)
        store = self.win.game_metadata
        statuses = {store.value(str(r.get("path", "")), "status") for r in targets}
        current = statuses.pop() if len(statuses) == 1 else MIXED_STATUSES

        def _row(status, label):
            return (
                label,
                (lambda: self.win.set_play_status(targets, status)),
                "emblem-ok-symbolic" if current == status else None,
            )

        entries = [_row("", t("play_status.none")), SEPARATOR]
        entries += [_row(status, t(play_status.label_key(status))) for status in play_status.STATUSES]
        if len(targets) > 1:
            label = t("context.status.many", count=len(targets))
        else:
            label = t("context.status")
        return Submenu(label, entries, play_status.ICONS[play_status.BEATEN])

    def _core_submenu(self, rom):
        console = rom.get("console")
        path = rom.get("path")
        if not console or not path:
            return None

        config = self.win.config_manager
        catalog = self.win.core_catalog
        t = self.win.t

        cores = catalog.cores_for_console(console)
        if not cores:
            # Nothing installed for this system -- no choice to offer.
            return None

        override = config.get_rom_core_override(path)
        auto_label = self._auto_core_label(console)

        entries = [
            (
                t("context.core.automatic", core=auto_label),
                (lambda r=rom: self.win.set_rom_core(r, None)),
                "emblem-ok-symbolic" if not override else None,
            ),
            SEPARATOR,
        ]
        # Optional cores not downloaded yet go last; choosing one fetches it
        # (issue 1025).
        for core in cores + catalog.downloadable_for_console(console):
            checked = override == core.filename
            entries.append(
                (
                    catalog.label(core),
                    (lambda r=rom, f=core.filename: self.win.set_rom_core(r, f)),
                    "emblem-ok-symbolic" if checked else None,
                )
            )
        return Submenu(t("context.core"), entries, "application-x-executable-symbolic")

    def _auto_core_label(self, console):
        """What the console/automatic level would run, for the Automatic row."""
        config = self.win.config_manager
        catalog = self.win.core_catalog
        console_override = config.get_console_core_override(console)
        if console_override:
            return catalog.label_for(console_override)
        for core in catalog.cores_for_console(console):
            return catalog.label(core)
        return self.win.t("context.core.none")

    def _cartridge_color_submenu(self, rom):
        """Pick the shell color -- only where a shell is being drawn.

        Back in the menu after issue 1082 took it out (issue 1087). Absent
        (``None``) outside the Cartridge view, for consoles with no frame and
        for consoles whose only shell is the default: a menu with one choice
        is noise. On a card that is part of a multi-selection it colors every
        selected game; one whose console has no shell in that color keeps its
        own. The check marks the color every one of them already wears.
        """
        console = rom.get("console")
        path = rom.get("path")
        if not console or not path:
            return None
        if not renders_cartridge(self.win.current_view_mode):
            return None
        available = cartridge_render.frame_colors_for(console)
        if len(available) < 2:
            return None

        config = self.win.config_manager
        t = self.win.t
        targets = self.win._target_roms_for(rom)
        overrides = {config.get_rom_cartridge_color_override(r["path"]) for r in targets}
        current = overrides.pop() if len(overrides) == 1 else MIXED_COLORS

        def _label(color_id):
            key = cartridge_colors.color_name_key(color_id)
            # An id on disk but not in the table still shows up, title-cased.
            return t(key) if key else color_id.replace("-", " ").title()

        def _apply(color_id):
            if len(targets) > 1:
                return lambda: self.win.set_rom_cartridge_colors(targets, color_id)
            return lambda: self.win.set_rom_cartridge_color(rom, color_id)

        def _check(color_id):
            return "emblem-ok-symbolic" if current == color_id else None

        entries = []
        for color_id in cartridge_colors.order_color_ids(available):
            if color_id == cartridge_colors.DEFAULT_COLOR_ID:
                # Clearing the override; "" keeps the labels aligned with the
                # swatch column of the color rows below.
                entries.append((_label(color_id), _apply(None), _check(None), ""))
                entries.append(SEPARATOR)
                continue
            entries.append(
                (_label(color_id), _apply(color_id), _check(color_id), cartridge_colors.color_swatch(color_id))
            )
        # Any color (issue 983): the one in use -- listed even where no new
        # one can be made, so the menu still says what is in use -- then the
        # saved ones and the picker.
        can_pick = cartridge_render.supports_custom_color(console)
        in_use = current if current is not MIXED_COLORS else None
        custom = cartridge_colors.custom_color_choices(
            config.cartridge_colors.saved_colors() if can_pick else (), in_use
        )
        if custom or can_pick:
            entries.append(SEPARATOR)
        for color in custom:
            entries.append(
                (t("cartridge_color.custom_hex", hex=color.upper()), _apply(color), _check(color), color)
            )
        if can_pick:
            entries.append(
                (
                    t("cartridge_color.pick"),
                    (lambda: self.win.open_cartridge_color_dialog(rom, targets=targets)),
                    None,
                    "",
                )
            )
        if len(targets) > 1:
            label = t("context.cartridge_color.many", count=len(targets))
        else:
            label = t("context.cartridge_color")
        return Submenu(label, entries, "color-select-symbolic")

    def _play_from_submenu(self, rom):
        """The game's starting points, one row each (issue 1215); None without any."""
        entries_for = getattr(getattr(self.win, "starting_point_actions", None), "play_from_entries", None)
        rows = entries_for(rom) if callable(entries_for) else []
        if not rows:
            return None
        return Submenu(self.win.t("context.play_from"), rows, "starred-symbolic")

    def _load_state_submenu(self, rom):
        """Pick a save-state slot to launch this ROM from (issue #73 redo).

        One row per slot, stamped with the save's date/time; empty slots stay
        visible but insensitive, so the numbering never shifts around. In-game
        saving and loading is RetroArch-hotkey territory -- this menu only
        covers "start the game from that save".
        """
        from datetime import datetime

        from openemux.core import save_states

        console = rom.get("console")
        path = rom.get("path")
        # Guarded like every sibling submenu: both are keys into per-console
        # and per-ROM state, and this one used to index them directly, so a
        # ROM dict missing either raised KeyError straight out of the
        # right-click (issue #245).
        if not console or not path:
            return None

        t = self.win.t
        states_dir = self.win.config_manager.get_console_states_dir(console)
        entries = []
        for slot, mtime in save_states.slot_entries(states_dir, path):
            if mtime is None:
                label = t("states.slot_empty", slot=slot)
                entries.append((label, None, None))
                continue
            stamp = datetime.fromtimestamp(mtime).strftime("%d/%m/%Y %H:%M")
            label = t("states.slot_stamped", slot=slot, stamp=stamp)
            entries.append(
                (label, (lambda r=rom, s=slot: self.win.launch_rom_at_state(r, s)), None)
            )
        return Submenu(t("context.load_state"), entries, "media-floppy-symbolic")

    def _start_fresh_entry(self, rom):
        """Launch without the automatic state, when there is one to skip (issue 910).

        Play resumes it; this is the one-off way around, so it only shows
        on a game whose card carries the resume badge.
        """
        if not self.win.has_auto_state(rom):
            return None
        return (
            self.win.t("context.start_fresh"),
            (lambda r=rom: self.win.game.launch(r, resume=False)),
            "view-refresh-symbolic",
        )

    def _play_together_entry(self, rom):
        """Two players on the same network (issue 1075), on the consoles it works for.

        Both start from the same game (issue 1105): one hosts it, the other
        joins from it.
        """
        if not self.win.can_play_together(rom):
            return None
        t = self.win.t
        return Submenu(
            t("netplay.menu.play_together"),
            [
                (t("netplay.menu.host"), (lambda r=rom: self.win.play_together(r)), None),
                (t("netplay.menu.join_game"), (lambda r=rom: self.win.join_game(r)), None),
            ],
            "system-users-symbolic",
        )

    def _shader_submenu(self, rom):
        console = rom.get("console")
        path = rom.get("path")
        if not console or not path:
            return None

        config = self.win.config_manager
        catalog = self.win.shader_catalog
        t = self.win.t

        show_all = bool(config.get_shader_settings().get("show_all_shaders", False))
        options = catalog.get_options(show_all=show_all)
        override = config.get_rom_shader_override(path)
        console_shader = config.get_shader_for_console(console)
        console_label = catalog.label_for_shader(console_shader)

        entries = [
            (
                t("context.shader.use_console", shader=console_label),
                (lambda r=rom: self.win.set_rom_shader(r, None)),
                "emblem-ok-symbolic" if override is None else None,
            ),
            SEPARATOR,
        ]
        for shader_id, label in options:
            checked = override is not None and shader_id == override
            entries.append(
                (
                    label,
                    (lambda r=rom, s=shader_id: self.win.set_rom_shader(r, s)),
                    "emblem-ok-symbolic" if checked else None,
                )
            )
        return Submenu(t("context.shader"), entries, "applications-graphics-symbolic")
