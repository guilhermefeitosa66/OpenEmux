"""The game details dialog: one place for everything about a game.

Issue 913 gave every per-game setting a home outside the context menu; issue
1082 made it the only one. The dialog is a window with tabs, the way iTunes
edited a song:

* **Summary**: the game at a glance (its box in 3D, or its cartridge when
  opened from the cartridge view (issue 1275); title, year, region,
  developer and publisher, rating, play time), Play and Favorite, the save
  states, the achievements, the core/shader/cheats and the collections;
* **Game Info**, **File** and **Personal** (``game_details_form``);
* **Artwork**: the cover, the label and the shell color with a live preview
  of the cartridge (``game_details_artwork``).

What the tabs edit (the metadata and the shell color) is one pending edit:
an action bar offers Save and Revert while something changed, and every way
out (closing, Escape, the pad's Ⓑ, Rename, Play...) asks before it is lost.
What acts at once still does: Play, Favorite, core, shader, collections and
the art files.

A click on the game, Alt+Return and the gamepad's X open it (issue 1040: the
details are the game's hub, as on Android), on Summary; the other ways in
open it on the tab they are about (``tab``).
"""

import logging
from datetime import datetime
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
from gi.repository import Adw, Gdk, GLib, Gtk, Pango

from openemux.core import cartridge_render, cheats, cheevos_hash, play_status, rom_naming, save_states, screenshots
from openemux.core.rom_actions import can_rename
from openemux.core.captures import KIND_SCREENSHOTS
from openemux.core.collections import KIND_SMART
from openemux.core.game_metadata import display_title, is_rom_hack
from openemux.core.paths import display_text
from openemux.core.scraper import COVER_ART, resolve_local_art
from openemux.core.systems import get_system_display_name, resolve_system_id
from openemux.ui import graphics_dialog
from openemux.ui.box_art import BoxArt
from openemux.ui.cheats_dialog import summary as cheats_summary
from openemux.ui.game_details_artwork import GameDetailsArtwork
from openemux.ui.game_details_form import GameDetailsForm, RatingStars, status_date
from openemux.ui.captures import attach_menu, capture_tile, hotkey_label, show_menu, stamp, thumbnail_texture
from openemux.ui.image_files import picture_for_file, set_picture_file
from openemux.ui.save_history_ui import SaveHistorySection

logger = logging.getLogger(__name__)

#: A save state's screenshot beside its row.
THUMBNAIL_SIZE = 64
#: How many screenshots the Summary shows before "See All" (issue 1133):
#: as many as fit the clamp's width.
SCREENSHOT_STRIP = 3
#: Under this width the tabs move to a bar at the bottom, until the window
#: has measured the width its tabs really need (issue 1086).
NARROW_BREAKPOINT = "max-width: 720sp"
#: Room the header bar keeps on each side of the centered tabs: the close
#: button and the bar's padding.
HEADER_SIDE_ROOM = 56

#: The tabs, in order: name, title key, icon. Issue 1086 folded ROM Hack into
#: Game Info and turned Notes into Personal.
TABS = (
    ("summary", "details.tab.summary", "view-reveal-symbolic"),
    ("info", "details.tab.info", "document-edit-symbolic"),
    ("artwork", "details.tab.artwork", "image-x-generic-symbolic"),
    ("file", "details.tab.file", "folder-symbolic"),
    ("personal", "details.tab.personal", "starred-symbolic"),
)
TAB_NAMES = tuple(name for name, _key, _icon in TABS)
#: Tab names from before issue 1086, still accepted (an agent's tool call).
TAB_ALIASES = {"hack": "info", "notes": "personal"}

#: The fields the file name is built from: a Save that changes one of them
#: renames the file, while "Rename the file when saving" is on.
NAME_FIELDS = ("title", "subtitle", "region", "version", "hack_version", "rom_hack")


def release_year(release_date):
    """The year of a release date as people type it ("2004-09-07", "2004")."""
    text = (release_date or "").strip()
    return text[:4] if len(text) >= 4 and text[:4].isdigit() else ""


class GameDetailsDialog(GameDetailsForm, GameDetailsArtwork, Adw.Dialog):
    def __init__(self, win, rom, tab="summary", lookup_runner=None, render_runner=None, view_mode=None):
        super().__init__()
        self.win = win
        self.rom = rom
        self.t = win.t
        self.config = win.config_manager
        # The hero follows the view the game was opened from (issue 1275):
        # the cartridge from the shelf, the cover from the cover and table views.
        self.hero_cartridge = cartridge_render.details_shows_cartridge(
            win._view_mode if view_mode is None else view_mode, rom["console"]
        )
        #: Whether the cartridge render for the hero failed: the box stands in.
        self.hero_cartridge_failed = False
        self._building = False
        self._init_form(lookup_runner)
        self._init_artwork(render_runner)
        #: The "Discard changes?" question while it is open.
        self.leave_question = None
        self.set_title(self.t("details.title"))
        self.set_content_width(800)
        # A floor libadwaita needs for the breakpoint (a phone's width).
        self.set_size_request(360, 400)
        self.set_content_height(760)
        self.connect("closed", self._on_closed)
        self.connect("close-attempt", lambda _d: self.leave())
        #: The header's title when the window is too narrow for the tabs.
        self.narrow_title = Adw.WindowTitle.new("", "")

        # The tabs are the root page; the achievements' full list is pushed
        # over them, with a back button (issue 1040).
        self.navigation = Adw.NavigationView()
        toolbar = Adw.ToolbarView()
        # What a custom theme's "Game details" color paints (issue 1011).
        toolbar.add_css_class("game-details-view")
        # A file dropped anywhere in the dialog stops here (issue 1097): only
        # the Artwork tab's previews take one, never the ROM import the main
        # window starts on a drop.
        self.drop_guard = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        self.drop_guard.connect("drop", self._refuse_drop)
        toolbar.add_controller(self.drop_guard)
        self.stack = Adw.ViewStack()
        header = Adw.HeaderBar()
        self.switcher = Adw.ViewSwitcher(stack=self.stack, policy=Adw.ViewSwitcherPolicy.WIDE)
        header.set_title_widget(self.switcher)
        toolbar.add_top_bar(header)

        self.pages = {
            "summary": self._build_summary_page(),
            "info": self._build_info_page(),
            "artwork": self._build_artwork_page(),
            "file": self._build_file_page(),
            "personal": self._build_personal_page(),
        }
        for name, title_key, icon in TABS:
            self.stack.add_titled_with_icon(self.pages[name], name, self.t(title_key), icon)
        toolbar.set_content(self.stack)

        # Narrow: the tabs go to the bottom, the title to the header.
        self.switcher_bar = Adw.ViewSwitcherBar(stack=self.stack)
        toolbar.add_bottom_bar(self.switcher_bar)
        self.save_bar = self._build_save_bar()
        toolbar.add_bottom_bar(self.save_bar)
        self.narrow = narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse(NARROW_BREAKPOINT))
        narrow.add_setter(self.switcher_bar, "reveal", True)
        narrow.add_setter(header, "title-widget", self.narrow_title)
        self.add_breakpoint(narrow)
        # The tabs' real width depends on the language and the font: the
        # breakpoint follows it, so no tab is ever clipped (issue 1086).
        self.connect("map", self._on_map)
        # Opened narrow, the tabs are out of the header and cannot be
        # measured: again when they come back to it.
        narrow.connect("unapply", self._on_map)

        root = Adw.NavigationPage(title=self.t("details.title"), child=toolbar)
        root.set_tag("details")
        self.navigation.add(root)
        # Toasts of its own (issue 1097): the window's sit under the dialog,
        # and on a narrow window the dialog covers them.
        self.toast_overlay = Adw.ToastOverlay(child=self.navigation)
        self.set_child(self.toast_overlay)

        self._loaded = self._snapshot()
        self._sync_dirty()
        # The checksums read the whole file: only once File is looked at.
        self.stack.connect("notify::visible-child-name", lambda *_a: self._on_tab_shown())
        self.show_tab(tab)
        self._on_tab_shown()

    def toast(self, text, timeout=3):
        """Say ``text`` over the dialog, where it can be seen."""
        toast = Adw.Toast(title=text)
        toast.set_timeout(timeout)
        self.toast_overlay.add_toast(toast)

    @staticmethod
    def _refuse_drop(*_args):
        """A file dropped outside the Artwork tab's previews: taken, and refused."""
        return False

    # ----- tabs -----------------------------------------------------------
    def show_tab(self, name):
        """Bring tab ``name`` forward; an unknown name shows Summary."""
        name = TAB_ALIASES.get(name, name)
        name = name if name in TAB_NAMES else "summary"
        self.stack.set_visible_child_name(name)
        return name

    def _on_tab_shown(self):
        if self.visible_tab() == "file":
            self.start_hashes()

    def visible_tab(self):
        return self.stack.get_visible_child_name()

    def tabs_width(self):
        """The width the header needs to show every tab whole: the
        switcher's natural width (its buttons are all as wide as the widest,
        so they stay evenly spaced) and room for the close button on each
        side, since the tabs are centered. 0 when it cannot be measured."""
        _minimum, natural, _b1, _b2 = self.switcher.measure(Gtk.Orientation.HORIZONTAL, -1)
        return natural + 2 * HEADER_SIDE_ROOM if natural > 0 else 0

    def _on_map(self, *_args):
        self.fit_tabs()

    def fit_tabs(self):
        """Move the tabs to the bottom bar below the width they need."""
        if self.switcher.get_root() is None:
            return None
        width = self.tabs_width()
        if width <= 0:
            return None
        condition = f"max-width: {width}px"
        self.narrow.set_condition(Adw.BreakpointCondition.parse(condition))
        return condition

    def navigation_push(self, page):
        """Show ``page`` over the details, with a way back (issue 1040)."""
        self.navigation.push(page)

    # ----- the pending edit ---------------------------------------------------
    def _build_save_bar(self):
        bar = Gtk.ActionBar()
        bar.add_css_class("game-details-save-bar")
        label = Gtk.Label(label=self.t("details.unsaved"))
        label.add_css_class("dim-label")
        bar.pack_start(label)
        self.save_button = Gtk.Button(label=self.t("details.save"))
        self.save_button.add_css_class("suggested-action")
        self.save_button.connect("clicked", lambda _b: self.save())
        bar.pack_end(self.save_button)
        self.revert_button = Gtk.Button(label=self.t("details.revert"))
        self.revert_button.connect("clicked", lambda _b: self.revert())
        bar.pack_end(self.revert_button)
        return bar

    def _snapshot(self):
        return self.metadata_values(), self.pending_color()

    def is_dirty(self):
        """Whether the tabs hold edits Save has not kept (a lookup's included)."""
        return self._snapshot() != self._loaded

    def _form_changed(self):
        if self._building or not hasattr(self, "_loaded"):
            return
        self._sync_dirty()

    def _sync_dirty(self):
        self._sync_rename_preview()
        self.sync_source_tooltips()
        dirty = self.is_dirty()
        self.save_bar.set_revealed(dirty)
        # libadwaita asks through close-attempt only while this is False.
        self.set_can_close(not dirty)

    def save(self):
        """Keep what the user changed in the tabs: the metadata, then the
        shell color. Only the fields edited since the window opened are
        written, over what the store holds now, so a lookup or an agent's
        change made meanwhile to other fields survives the save."""
        loaded_values, loaded_color = self._loaded
        values = self.metadata_values()
        changed = {field: value for field, value in values.items() if value != loaded_values.get(field)}
        retitled = "title" in changed and changed["title"] != self.store.title(self.path)
        if changed:
            merged = self.store.get(self.path)
            merged.update(changed)
            self.store.set_fields(self.path, merged)
            # What a lookup filled is the source's until the user edits it.
            self.store.mark_sources(self.path, self.looked_up_sources(values))
        color = self.pending_color()
        if color != loaded_color and color != self.config.get_rom_cartridge_color_override(self.path):
            self.win.set_rom_cartridge_color(self.rom, color)
        logger.info("game details saved: rom=%s", self.rom.get("name"))
        self.win.metadata.refresh_rom(self.rom, retitled=retitled)
        if any(field in changed for field in NAME_FIELDS):
            self._rename_after_save()
        self._loaded = self._snapshot()
        self._sync_dirty()
        self.refresh_hero()

    def _rename_after_save(self):
        """The file name follows the metadata just saved (issue 1086), while
        the setting is on and the game has a title of its own: without one,
        the file name *is* the title, and rebuilding it from the other fields
        alone would drop what only the name holds (languages, dump tags)."""
        if not self.config.get_rename_on_save() or not self.store.title(self.path):
            return None
        if not can_rename(self.rom):
            # An arcade set keeps its set name (issue 1142).
            return None
        runtime = self.win.runtime_manager
        if runtime.is_running() and (runtime.active_rom or {}).get("path") == self.path:
            # Its saves are being written under the old name: not now.
            return None
        stem = Path(self.path).stem
        name = rom_naming.name_from_metadata(stem, self.store.get(self.path))
        if not name or name == stem:
            return None
        renamed = self.win._apply_rename(self.rom, name)
        if renamed is not None:
            self.follow_rename(renamed)
        return renamed

    def follow_rename(self, renamed):
        """The file was renamed with the window open: show the new one."""
        self.rom = renamed
        self.path = str(renamed["path"])
        self.file_row.set_subtitle(self._file_name())
        self.path_row.set_subtitle(display_text(self.path))
        self._sync_artwork()
        self.refresh_box()

    def revert(self):
        """Put the tabs back as the game is stored."""
        current = self._with_patch_defaults(self.store.get(self.path))
        self._building = True
        try:
            for field, row in self.rows.items():
                row.set_text(current.get(field, ""))
            self.rows["title"].set_text(current.get("title") or self._default_title())
            self.set_hack(is_rom_hack(current))
            self.rating_row.set_rating(current.get("rating", ""))
            self.status_row.set_status(current.get("status", ""))
            self.notes_view.get_buffer().set_text(current.get("notes", ""))
            if self.color_row is not None:
                self._fill_color_row()
        finally:
            self._building = False
        self._schedule_preview()
        self._loaded = self._snapshot()
        self._sync_dirty()

    def reload(self):
        """The game changed outside the dialog (an agent's edit): read it
        again, unless the user is in the middle of an edit of their own."""
        if not self.is_dirty():
            self.revert()
        else:
            self._merge_outside_edit()
        self.refresh_hero()
        self._sync_artwork()
        self.refresh_box()

    def _merge_outside_edit(self):
        """With an edit pending, take the outside change into the fields the
        user has not touched, and leave theirs as they are."""
        loaded_values, loaded_color = self._loaded
        values = self.metadata_values()
        current = self._with_patch_defaults(self.store.get(self.path))
        merged = dict(loaded_values)
        self._building = True
        try:
            for field, value in values.items():
                if value != loaded_values.get(field):
                    continue
                stored = current.get(field, "")
                self._put_value(field, stored)
                merged[field] = stored
        finally:
            self._building = False
        color = loaded_color
        if self.pending_color() == loaded_color:
            stored = self.config.get_rom_cartridge_color_override(self.path)
            if self.color_row is not None:
                self._fill_color_row()
            color = stored
        self._loaded = (merged, color)
        self._sync_dirty()

    def leave(self, then=None):
        """Close, asking first when the pending edit would be lost; then
        run ``then`` (Rename, Play, Delete...). Returns the question, if asked."""
        if self.leave_question is not None:
            return self.leave_question
        if not self.is_dirty():
            self._go(then)
            return None
        self.leave_question = dialog = Adw.AlertDialog(
            heading=self.t("details.discard.heading"),
            body=self.t("details.discard.body"),
        )
        dialog.add_response("cancel", self.t("dialog.cancel"))
        dialog.add_response("discard", self.t("details.discard.discard"))
        dialog.add_response("save", self.t("details.save"))
        dialog.set_response_appearance("discard", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("save")
        dialog.set_close_response("cancel")
        dialog.connect("response", lambda _d, response: self._on_leave_response(response, then))
        dialog.present(self)
        return dialog

    def _on_leave_response(self, response, then):
        self.leave_question = None
        if response == "save":
            self.save()
        elif response != "discard":
            return
        self._go(then)

    def _go(self, then):
        self.force_close()
        if then is not None:
            then()

    # ----- Summary ------------------------------------------------------------
    def _build_summary_page(self):
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_vexpand(True)
        clamp = Adw.Clamp()
        clamp.set_maximum_size(600)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        body.set_margin_top(18)
        body.set_margin_bottom(24)
        body.set_margin_start(18)
        body.set_margin_end(18)
        self.body = body
        body.append(self._build_hero())
        # The game's starting points above its save states (issue 1215):
        # named ways into the game, hidden while there are none.
        self.starting_points_group = self._build_starting_points()
        body.append(self.starting_points_group)
        # The save states right under Play: after it, they are what people
        # look for first (issue 1072).
        self.states_group = self._build_states()
        body.append(self.states_group)
        # The in-game save's history under the states (issue 1168).
        self.save_history_group = SaveHistorySection(self)
        body.append(self.save_history_group)
        # The game's screenshots under its states (issue 1133).
        self.screenshots_group = self._build_screenshots()
        body.append(self.screenshots_group)
        # RetroAchievements (issue 1026): the section while the library shows
        # them, else a line saying what is missing (issue 1227).
        self.achievements_group = None
        self.achievements_setup = None
        body.append(self._build_achievements())
        self.settings_group = self._build_settings()
        body.append(self.settings_group)
        self.collections_group = self._build_collections()
        body.append(self.collections_group)
        clamp.set_child(body)
        scroller.set_child(clamp)
        return scroller

    def _build_achievements(self):
        if not self.win.achievements.enabled():
            from openemux.ui.achievements_section import AchievementsSetupHint

            self.achievements_setup = AchievementsSetupHint(
                self.win, on_settings_closed=self._on_achievements_settings_closed
            )
            # Signing in would show nothing on a console RetroAchievements has
            # no sets for (issue 1392).
            self.achievements_setup.set_visible(
                cheevos_hash.RA_CONSOLE_IDS.get(resolve_system_id(self.rom["console"])) is not None
            )
            return self.achievements_setup
        from openemux.ui.achievements_section import AchievementsSection

        # Short, so what follows stays in reach; "See All" pushes the
        # whole list onto a page of its own (issue 1040).
        self.achievements_group = AchievementsSection(
            self.win, self.rom, on_see_all=self.navigation_push
        )
        return self.achievements_group

    def _on_achievements_settings_closed(self):
        """Back from Settings opened by the hint: the section once it can show."""
        hint = self.achievements_setup
        # Settings can outlive these details: nothing to swap on a closed one.
        if hint is None or self._closed:
            return
        if not self.win.achievements.enabled():
            hint.sync()
            return
        self.achievements_setup = None
        self.body.insert_child_after(self._build_achievements(), hint)
        self.body.remove(hint)

    def _title(self):
        return display_text(display_title(self.rom, self.store))

    def _hero_label(self, *css):
        label = Gtk.Label()
        label.set_halign(Gtk.Align.START)
        label.set_xalign(0.0)
        label.set_wrap(True)
        label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        for name in css:
            label.add_css_class(name)
        return label

    def _build_hero(self):
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=18)
        # The box in 3D, or a placeholder where there is no cover yet: the
        # Artwork tab is the way to one.
        self.box_art = BoxArt()
        self.box_placeholder = Gtk.Image.new_from_icon_name("image-x-generic-symbolic")
        self.box_placeholder.set_pixel_size(48)
        self.box_placeholder.set_size_request(120, 160)
        self.box_placeholder.add_css_class("dim-label")
        self.box_placeholder.add_css_class("box-art-placeholder")
        self.box_stack = Gtk.Stack()
        self.box_stack.add_named(self.box_art, "box")
        self.box_stack.add_named(self.box_placeholder, "placeholder")
        # From the cartridge view, the cartridge as the shelf draws it: the
        # Artwork tab's preview render, in the box's footprint (issue 1275).
        self.box_cartridge = Gtk.Picture()
        self.box_cartridge.set_content_fit(Gtk.ContentFit.CONTAIN)
        self.box_cartridge.set_can_shrink(True)
        self.box_cartridge.set_size_request(*self.box_art.get_size_request())
        self.box_cartridge.update_property(
            [Gtk.AccessibleProperty.LABEL], [self.t("details.artwork.cartridge")]
        )
        self.box_stack.add_named(self.box_cartridge, "cartridge")
        self.box_stack.set_valign(Gtk.Align.CENTER)
        row.append(self.box_stack)
        self.refresh_box()

        facts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        facts.set_hexpand(True)
        facts.set_valign(Gtk.Align.CENTER)
        self.name_label = self._hero_label("title-2")
        facts.append(self.name_label)
        self.release_label = self._hero_label("dim-label")
        facts.append(self.release_label)
        self.credits_label = self._hero_label()
        facts.append(self.credits_label)
        # Clickable (issue 1086): a star rates the game at once, like Favorite.
        self.summary_stars = RatingStars(self.t, on_pick=self.rate)
        self.summary_stars.set_halign(Gtk.Align.START)
        facts.append(self.summary_stars)
        # The play status and since when (issue 1171); hidden without one.
        self.status_label = self._hero_label("caption")
        facts.append(self.status_label)
        # When and for how long (issue 910), or that it was never played.
        self.played_label = self._hero_label("caption", "dim-label")
        facts.append(self.played_label)

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        buttons.set_margin_top(6)
        self.play_button = Gtk.Button(label=self.t("details.play"))
        self.play_button.add_css_class("suggested-action")
        self.play_button.add_css_class("pill")
        self.play_button.connect("clicked", self._on_play)
        buttons.append(self.play_button)
        # An icon beside the label, like the dialog's other actions: the
        # star the card and the context menu use (issue 1072).
        self.favorite_content = Adw.ButtonContent()
        self.favorite_button = Gtk.Button(child=self.favorite_content)
        self.favorite_button.add_css_class("pill")
        self.favorite_button.connect("clicked", self._on_favorite)
        buttons.append(self.favorite_button)
        # Playing together from here as on Android (issue 1258): the context
        # menu's Host and Join, on the games the context menu offers them.
        self.play_together_button = Gtk.Button(
            child=Adw.ButtonContent(
                label=self.t("netplay.menu.play_together"), icon_name="system-users-symbolic"
            )
        )
        self.play_together_button.add_css_class("pill")
        self.play_together_button.connect("clicked", self._on_play_together)
        buttons.append(self.play_together_button)
        facts.append(buttons)
        facts.append(self._build_retroarch_changes())
        row.append(facts)
        self.refresh_hero()
        return row

    # ----- what the user changed inside RetroArch (issue 1567) ---------------
    def _build_retroarch_changes(self):
        """The badge saying this game keeps changes made in RetroArch, and Discard."""
        self.retroarch_changes_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        badge = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        badge.add_css_class("retroarch-changes-badge")
        badge.set_valign(Gtk.Align.CENTER)
        badge.set_tooltip_text(self.t("details.retroarch_changes.tooltip"))
        badge.append(Gtk.Image.new_from_icon_name("dialog-warning-symbolic"))
        badge.append(Gtk.Label(label=self.t("details.retroarch_changes")))
        self.retroarch_changes_row.append(badge)
        self.discard_changes_button = Gtk.Button(label=self.t("details.retroarch_changes.discard"))
        self.discard_changes_button.add_css_class("flat")
        self.discard_changes_button.connect("clicked", lambda _b: self.ask_discard_changes())
        self.retroarch_changes_row.append(self.discard_changes_button)
        return self.retroarch_changes_row

    def _retroarch_layer(self):
        return getattr(self.win.config_manager, "retroarch_user", None)

    def _sync_retroarch_changes(self):
        layer = self._retroarch_layer()
        self.retroarch_changes_row.set_visible(layer is not None and layer.has_changes(self.path))

    def ask_discard_changes(self):
        """Confirm, then throw the game's RetroArch changes away. Returns the dialog."""
        dialog = Adw.AlertDialog(
            heading=self.t("details.retroarch_changes.heading"),
            body=self.t("details.retroarch_changes.body"),
        )
        dialog.add_response("cancel", self.t("dialog.cancel"))
        dialog.add_response("discard", self.t("details.retroarch_changes.confirm"))
        dialog.set_response_appearance("discard", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.connect("response", lambda _d, response: self._on_discard_changes(response))
        dialog.present(self)
        return dialog

    def _on_discard_changes(self, response):
        if response != "discard":
            return
        layer = self._retroarch_layer()
        if layer is None:
            return
        try:
            layer.discard(self.path)
        except OSError as exc:
            logger.warning("game details: cannot discard the RetroArch changes of %s: %s", self.path, exc)
            self.toast(self.t("details.retroarch_changes.failed"))
            return
        self._sync_retroarch_changes()
        self.toast(self.t("details.retroarch_changes.discarded"))

    def refresh_box(self):
        """The cartridge from the cartridge view, else the box from the cover
        on disk now, or the placeholder."""
        if self.hero_cartridge and not self.hero_cartridge_failed:
            # Empty until the first render lands, never the cover meanwhile.
            self.box_stack.set_visible_child_name("cartridge")
            return
        art = resolve_local_art(self.rom, self.win.roms_path, kinds=(COVER_ART,))
        shown = art is not None and self.box_art.set_cover(art)
        self.box_stack.set_visible_child_name("box" if shown else "placeholder")

    def show_hero_cartridge(self, path):
        """The cartridge render at ``path`` in the hero, when it shows one;
        the box when the render failed (issue 1275)."""
        if not self.hero_cartridge:
            return
        self.hero_cartridge_failed = not set_picture_file(self.box_cartridge, path)
        self.refresh_box()

    def refresh_hero(self):
        """Read the hero's facts again, after an edit."""
        rom = self.rom
        values = self.store.get(self.path)
        title = self._title()
        self.name_label.set_label(title)
        self.narrow_title.set_title(title)
        parts = [get_system_display_name(rom["console"]), release_year(values.get("release_date"))]
        parts += [values.get("region", ""), values.get("version", "")]
        self.release_label.set_label(" · ".join(part for part in parts if part))
        credits = " · ".join(
            part for part in (values.get("developer", ""), values.get("publisher", "")) if part
        )
        self.credits_label.set_label(credits)
        self.credits_label.set_visible(bool(credits))
        self.summary_stars.show_rating(values.get("rating", ""))
        self._sync_status_label(values.get("status", ""))
        self.played_label.set_label(self.win.play_caption(rom) or self.t("details.never_played"))
        self._sync_favorite()
        self.play_together_button.set_visible(self.win.can_play_together(rom))
        self._sync_retroarch_changes()

    def _sync_status_label(self, status):
        self.status_label.set_visible(bool(status))
        if not status:
            return
        name = self.t(play_status.label_key(status))
        record = self.store.status_record(self.path) or {}
        date = status_date(record.get("at"))
        self.status_label.set_label(
            self.t("details.status.since", status=name, date=date) if date else name
        )

    def rate(self, rating):
        """Keep ``rating`` now, from the Summary's stars: like Favorite, it
        acts at once, and the Personal tab follows without an unsaved edit."""
        merged = self.store.get(self.path)
        merged["rating"] = rating
        self.store.set_fields(self.path, merged)
        self._building = True
        try:
            self.rating_row.set_rating(rating)
        finally:
            self._building = False
        self._loaded[0]["rating"] = self.rating_row.rating
        self._sync_dirty()
        self.win.metadata.refresh_rom(self.rom)
        self.refresh_hero()

    def _sync_favorite(self):
        is_favorite = self.win._is_favorite_rom(self.rom)
        key = "context.favorite.remove" if is_favorite else "context.favorite.add"
        self.favorite_content.set_label(self.t(key))
        self.favorite_content.set_icon_name(
            "starred-symbolic" if is_favorite else "non-starred-symbolic"
        )

    def _on_play(self, _button):
        self.leave(lambda: self.win.on_launch_game(self.rom))

    def play_together_entries(self):
        """The context menu's two entries; each closes the dialog first, like Play."""
        t = self.t
        return [
            (t("netplay.menu.host"), lambda: self.leave(lambda: self.win.play_together(self.rom)), None),
            (t("netplay.menu.join_game"), lambda: self.leave(lambda: self.win.join_game(self.rom)), None),
        ]

    def _on_play_together(self, button):
        show_menu(button, self.play_together_entries())

    def _on_favorite(self, _button):
        self.win._toggle_favorite_from_ui(self.rom)
        self._sync_favorite()

    # ----- core, shader, cheats -----------------------------------------------
    def _build_settings(self):
        group = Adw.PreferencesGroup(title=self.t("details.group.settings"))
        self.core_row = self._combo_row(group, "context.core", self._on_core_selected)
        self.shader_row = self._combo_row(group, "context.shader", self._on_shader_selected)
        # The game's Graphics settings (issue 1530), in a dialog of their own.
        self.graphics_row = Adw.ActionRow(title=self.t("graphics.title"), activatable=True)
        self.graphics_row.add_prefix(Gtk.Image.new_from_icon_name("video-display-symbolic"))
        self.graphics_row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        self.graphics_row.connect("activated", lambda _r: self._on_graphics())
        group.add(self.graphics_row)
        # The game's cheats (issue 1042): what is on, and the way to the list.
        self.cheats_row = Adw.ActionRow(title=self.t("cheats.title"), activatable=True)
        self.cheats_row.add_prefix(Gtk.Image.new_from_icon_name("applications-games-symbolic"))
        self.cheats_row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        self.cheats_row.connect("activated", lambda _r: self._on_cheats())
        # Not offered where the core takes none (issue 1392).
        self.cheats_row.set_visible(cheats.offered(self.rom["console"]))
        group.add(self.cheats_row)
        self._sync_cheats()
        self._sync_settings()
        return group

    def _sync_graphics(self):
        offered = graphics_dialog.offered(self.win, self.rom)
        self.graphics_row.set_visible(offered)
        if offered:
            self.graphics_row.set_subtitle(graphics_dialog.summary(self.t, self.win, self.rom))

    def _on_graphics(self):
        return self.win.open_graphics_dialog(rom=self.rom, on_changed=self._sync_graphics)

    def _sync_cheats(self):
        self.cheats_row.set_subtitle(
            cheats_summary(self.t, self.config.cheats, self.rom["path"])
        )

    def _on_cheats(self):
        dialog = self.win.open_cheats_dialog(self.rom)
        dialog.connect("closed", lambda _d: self._sync_cheats())
        return dialog

    def _combo_row(self, group, title_key, on_selected):
        row = Adw.ComboRow(title=self.t(title_key))
        reset = Gtk.Button.new_from_icon_name("edit-undo-symbolic")
        reset.add_css_class("flat")
        reset.set_valign(Gtk.Align.CENTER)
        reset.set_tooltip_text(self.t("details.reset"))
        reset.set_visible(False)
        reset.connect("clicked", lambda _b, r=row: self._reset_row(r))
        row.add_suffix(reset)
        row.reset_button = reset
        row.connect("notify::selected", on_selected)
        group.add(row)
        return row

    def _fill_row(self, row, console_label, options, override):
        """Rebuild a combo row: "Console default (X)" first, then the options.

        ``options`` is ``[(value, label)]``; ``override`` the per-game value
        in effect or ``None``. The reset arrow shows only while this game has
        its own.
        """
        self._building = True
        try:
            model = Gtk.StringList()
            model.append(self.t("details.console_default", value=console_label))
            for _value, label in options:
                model.append(label)
            row.set_model(model)
            row.options = [value for value, _label in options]
            row.console_label = console_label
            selected = 0
            if override is not None and override in row.options:
                selected = row.options.index(override) + 1
            row.set_selected(selected)
            self._mark_scope(row, bool(selected))
        finally:
            self._building = False

    def _mark_scope(self, row, overridden):
        """The reset arrow says this game has its own value.

        No subtitle (issue 1097): the selection already reads "Console
        default (X)" or the game's own choice, and the arrow says the rest.
        """
        row.reset_button.set_visible(overridden)

    def sync_core_row(self):
        """Name the cores again after a rescan (issue 1405)."""
        self._sync_settings()

    def _sync_settings(self):
        rom = self.rom
        console, path = rom["console"], rom["path"]
        catalog = self.win.core_catalog
        cores = catalog.cores_for_console(console)
        console_core = self.config.get_console_core_override(console)
        if console_core:
            auto_label = catalog.label_for(console_core)
        elif cores:
            auto_label = catalog.label(cores[0])
        else:
            auto_label = self.t("context.core.none")
        self._fill_row(
            self.core_row,
            auto_label,
            [
                (core.filename, catalog.label(core))
                for core in cores + (catalog.downloadable_for_console(console) if cores else [])
            ],
            self.config.get_rom_core_override(path),
        )
        shaders = self.win.shader_catalog
        show_all = bool(self.config.get_shader_settings().get("show_all_shaders", False))
        self._fill_row(
            self.shader_row,
            shaders.label_for_shader(self.config.get_shader_for_console(console)),
            shaders.get_options(show_all=show_all),
            self.config.get_rom_shader_override(path),
        )
        # The core decides which Graphics settings there are.
        self._sync_graphics()

    def _chosen(self, row):
        """The value a combo row's selection stands for; None for the console default."""
        index = row.get_selected()
        if index <= 0 or index > len(row.options):
            return None
        return row.options[index - 1]

    # Each handler writes only when the selection differs from what is stored,
    # and never rebuilds the row from inside its own notify::selected: a
    # set_model there corrupted the combo row (and a write on every echoed
    # notification was a loop of saves that never ended). The reset arrow is
    # updated in place; the console default's label does not change with a
    # per-game choice.
    def _on_core_selected(self, row, _pspec):
        if self._building:
            return
        chosen = self._chosen(row)
        if chosen == self.config.get_rom_core_override(self.rom["path"]):
            return
        # An optional core not on disk is downloaded first and saved only
        # once installed (issue 1025): the row is rebuilt afterwards, outside
        # this handler, to show what was actually kept.
        pending = self.win.core_needs_download(chosen)
        self.win.set_rom_core(
            self.rom, chosen, on_done=(lambda _applied: self._sync_settings()) if pending else None
        )
        if not pending:
            self._mark_scope(row, chosen is not None)

    def _on_shader_selected(self, row, _pspec):
        if self._building:
            return
        chosen = self._chosen(row)
        if chosen == self.config.get_rom_shader_override(self.rom["path"]):
            return
        self.win.set_rom_shader(self.rom, chosen)
        self._mark_scope(row, chosen is not None)

    def _reset_row(self, row):
        """Back to the console default in one step: the first item is that."""
        row.set_selected(0)

    # ----- save states ------------------------------------------------------
    def _build_states(self):
        group = Adw.PreferencesGroup(title=self.t("details.group.states"))
        rom = self.rom
        states_dir = self.config.get_console_states_dir(rom["console"])
        found = save_states.list_states(states_dir, rom["path"])
        self.states = found
        self.state_rows = []
        # The game's state files, the newest first, selected in the file
        # manager (issue 1133).
        newest = sorted(found, key=lambda state: state.mtime, reverse=True)
        self.states_reveal = self._reveal_button([state.path for state in newest])
        group.set_header_suffix(self.states_reveal)
        if self.win.has_auto_state(rom):
            auto = Adw.ActionRow(
                title=self.t("details.states.auto"),
                subtitle=self.t("card.resume.tooltip"),
            )
            auto.add_prefix(Gtk.Image.new_from_icon_name("media-playback-start-symbolic"))
            group.add(auto)
        for state in found:
            row = Adw.ActionRow(
                title=self.t("details.states.slot", slot=state.slot),
                subtitle=datetime.fromtimestamp(state.mtime).strftime("%d/%m/%Y %H:%M"),
            )
            if state.thumbnail is not None and Path(state.thumbnail).is_file():
                shot = picture_for_file(state.thumbnail)
                shot.set_size_request(THUMBNAIL_SIZE, THUMBNAIL_SIZE)
                shot.set_content_fit(Gtk.ContentFit.COVER)
                row.add_prefix(shot)
            load = Gtk.Button(label=self.t("details.states.load"))
            load.add_css_class("flat")
            load.set_valign(Gtk.Align.CENTER)
            load.connect("clicked", lambda _b, slot=state.slot: self._on_load_state(slot))
            row.add_suffix(load)
            more = Gtk.Button.new_from_icon_name("view-more-symbolic")
            more.add_css_class("flat")
            more.set_valign(Gtk.Align.CENTER)
            more.set_tooltip_text(self.t("context.more_options"))
            more.connect("clicked", lambda button, s=state: show_menu(button, self._state_entries(s)))
            row.add_suffix(more)
            row.more = more
            row.set_activatable_widget(load)
            row.slot = state.slot
            group.add(row)
            self.state_rows.append(row)
        if not found and not self.win.has_auto_state(rom):
            group.add(Adw.ActionRow(title=self.t("details.states.empty")))
        return group

    # ----- starting points (issue 1215) ---------------------------------------
    def _build_starting_points(self):
        group = Adw.PreferencesGroup(
            title=self.t("details.group.starting_points"),
            description=self.t("details.starting_points.description"),
        )
        actions = self.win.starting_point_actions
        self.starting_points = actions.list_for(self.rom)
        self.starting_point_rows = []
        for point in self.starting_points:
            row = Adw.ActionRow(title=GLib.markup_escape_text(point.name), subtitle=stamp(point.created))
            if point.thumbnail is not None:
                shot = picture_for_file(point.thumbnail)
                shot.set_size_request(THUMBNAIL_SIZE, THUMBNAIL_SIZE)
                shot.set_content_fit(Gtk.ContentFit.COVER)
                row.add_prefix(shot)
            else:
                row.add_prefix(Gtk.Image.new_from_icon_name("starred-symbolic"))
            play = Gtk.Button(label=self.t("starting_points.play"))
            play.add_css_class("flat")
            play.set_valign(Gtk.Align.CENTER)
            play.connect("clicked", lambda _b, p=point: self._on_play_starting_point(p))
            row.add_suffix(play)
            more = Gtk.Button.new_from_icon_name("view-more-symbolic")
            more.add_css_class("flat")
            more.set_valign(Gtk.Align.CENTER)
            more.set_tooltip_text(self.t("context.more_options"))
            more.connect(
                "clicked",
                lambda button, p=point: show_menu(button, actions.entries(self.rom, p, with_play=False, parent=self)),
            )
            row.add_suffix(more)
            row.play = play
            row.more = more
            row.point = point
            row.set_activatable_widget(play)
            group.add(row)
            self.starting_point_rows.append(row)
        group.set_visible(bool(self.starting_points))
        return group

    def _on_play_starting_point(self, point):
        self.leave(lambda: self.win.starting_point_actions.play(self.rom, point))

    def refresh_starting_points(self):
        """A starting point was made, renamed or deleted: read them again."""
        old = self.starting_points_group
        new = self._build_starting_points()
        self.body.insert_child_after(new, old)
        self.body.remove(old)
        self.starting_points_group = new

    def _on_load_state(self, slot):
        self.leave(lambda: self.win.launch_rom_at_state(self.rom, slot))

    def _state_entries(self, state):
        """A state row's menu: Load is its own button, so no Play here."""
        return self.win.capture_actions.state_entries(
            self.rom, state, with_play=False, with_details=False, parent=self
        )

    def _reveal_button(self, paths):
        """The header button that shows ``paths`` in the file manager; hidden with none."""
        button = Gtk.Button.new_from_icon_name("folder-open-symbolic")
        button.add_css_class("flat")
        button.set_valign(Gtk.Align.CENTER)
        button.set_tooltip_text(self.t("captures.reveal"))
        button.set_visible(bool(paths))
        button.connect("clicked", lambda _b: self.win.capture_actions.reveal(paths))
        return button

    # ----- screenshots (issue 1133) -------------------------------------------
    def _build_screenshots(self):
        group = Adw.PreferencesGroup(title=self.t("details.group.screenshots"))
        rom = self.rom
        shots_dir = self.config.get_console_screenshots_dir(rom["console"])
        self.screenshots = screenshots.list_screenshots(shots_dir, rom["path"])
        self.screenshots_reveal = self._reveal_button([shot.path for shot in self.screenshots])
        group.set_header_suffix(self.screenshots_reveal)
        self.screenshot_tiles = []
        self.see_all_screenshots = None
        if not self.screenshots:
            key = hotkey_label(self.config, KIND_SCREENSHOTS, rom["console"])
            group.add(Adw.ActionRow(title=self.t("details.screenshots.empty", hotkey=key)))
            return group
        strip = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        strip.set_homogeneous(True)
        strip.set_halign(Gtk.Align.START)
        for shot in self.screenshots[:SCREENSHOT_STRIP]:
            tile = self._screenshot_tile(shot)
            strip.append(tile)
            self.screenshot_tiles.append(tile)
        group.add(strip)
        self.see_all_screenshots = self._action_row(
            group, "details.screenshots.see_all", "view-grid-symbolic", self._open_all_screenshots
        )
        self.see_all_screenshots.set_title(
            self.t("details.screenshots.see_all", count=len(self.screenshots))
        )
        return group

    def _screenshot_entries(self, shot):
        return self.win.capture_actions.screenshot_entries(self.rom, shot, with_details=False, parent=self)

    def _screenshot_tile(self, shot):
        tile = capture_tile(thumbnail_texture(shot.path), stamp(shot.mtime))
        tile.item = shot
        tile.connect("clicked", lambda button, s=shot: show_menu(button, self._screenshot_entries(s)))
        attach_menu(tile, lambda s=shot: self._screenshot_entries(s))
        return tile

    def _open_all_screenshots(self):
        """Every screenshot of the game, on a page over the details."""
        flow = Gtk.FlowBox()
        flow.set_selection_mode(Gtk.SelectionMode.NONE)
        flow.set_homogeneous(True)
        flow.set_halign(Gtk.Align.START)
        flow.set_valign(Gtk.Align.START)
        flow.set_max_children_per_line(6)
        flow.set_column_spacing(12)
        flow.set_row_spacing(12)
        for side in ("top", "bottom", "start", "end"):
            getattr(flow, f"set_margin_{side}")(18)
        self.all_screenshot_tiles = []
        for shot in self.screenshots:
            tile = self._screenshot_tile(shot)
            flow.append(tile)
            self.all_screenshot_tiles.append(tile)
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_vexpand(True)
        scroller.set_child(flow)
        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(Adw.HeaderBar())
        toolbar.set_content(scroller)
        page = Adw.NavigationPage(title=self.t("details.group.screenshots"), child=toolbar)
        page.set_tag("screenshots")
        self.screenshots_page = page
        self.navigation_push(page)
        return page

    def refresh_captures(self):
        """Read the game's states and screenshots again (one was deleted)."""
        for name, build in (("states_group", self._build_states), ("screenshots_group", self._build_screenshots)):
            old = getattr(self, name)
            new = build()
            self.body.insert_child_after(new, old)
            self.body.remove(old)
            setattr(self, name, new)
        if self.navigation.get_visible_page() is not self.navigation.find_page("details"):
            # The full list was open: it showed the file that just went.
            self.navigation.pop_to_tag("details")

    def refresh_save_history(self, _rom=None):
        """A copy was taken or restored, or a game ended: read the history again."""
        self.save_history_group.refresh()

    def _action_row(self, group, title_key, icon, on_activate):
        row = Adw.ActionRow(title=self.t(title_key), activatable=True)
        row.add_prefix(Gtk.Image.new_from_icon_name(icon))
        row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        row.connect("activated", lambda _r: on_activate())
        group.add(row)
        return row

    # ----- playlists --------------------------------------------------------
    def _build_collections(self):
        group = Adw.PreferencesGroup(title=self.t("details.group.collections"))
        manager = self.win.collection_manager
        self.collection_rows = []
        for collection in manager.list_collections():
            if collection.get("kind") == KIND_SMART:
                # Its games follow its rules, not a switch (issue 1170).
                continue
            row = Adw.SwitchRow(title=collection["name"])
            row.set_active(manager.contains(collection["slug"], self.rom["path"]))
            row.slug = collection["slug"]
            row.connect("notify::active", self._on_collection_toggled)
            group.add(row)
            self.collection_rows.append(row)
        self.new_collection_row = self._action_row(
            group,
            "collections.new",
            "list-add-symbolic",
            lambda: self.leave(lambda: self.win.create_collection_and_add(self.rom)),
        )
        return group

    def _on_collection_toggled(self, row, _pspec):
        if self._building:
            return
        manager = self.win.collection_manager
        if row.get_active() == manager.contains(row.slug, self.rom["path"]):
            return
        self.win.toggle_rom_in_collection(self.rom, row.slug)
