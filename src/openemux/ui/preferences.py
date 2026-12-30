"""GNOME HIG-compliant preferences dialog for OpenEmux.

Replaces the former card-grid settings views (settings_grid.py + the
`_build_settings_views` monolith in window.py) with an ``Adw.PreferencesDialog``
built from boxed lists (``AdwPreferencesGroup`` + Adwaita rows), per the GNOME
Human Interface Guidelines.

The dialog owns all settings widgets and its own keyboard-capture controller for
input mapping; it delegates data operations to the owning window and its
``ConfigManager``.
"""
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
import logging
from threading import Thread

from gi.repository import Adw, Gio, Gtk, Gdk, GLib, Graphene, Pango

from openemux.ui import steam_flow
from openemux.core import (
    bezels,
    core_options,
    retroachievements,
    rom_importer,
    save_backup,
    save_history,
    steam_shortcuts,
    steamgriddb,
)
from openemux.core.embedded_credentials import has_embedded_dev_credentials
from openemux.core.config import (
    BIG_PICTURE_TEXT_SIZE_STEP,
    MAX_BIG_PICTURE_TEXT_SIZE,
    MIN_BIG_PICTURE_TEXT_SIZE,
)
from openemux.core.console_order import apply_console_order
from openemux.core.gamepad_backend import list_gamepads, make_capture_reader, make_held_reader
from openemux.core.gamepad_reader import GAMEPAD_ERROR_KEYS, describe_token
from openemux.core.library_view import SORT_ACHIEVEMENTS, SORT_ORDERS, VIEW_MODES
from openemux.core.input_actions import (
    ACTION_ORDER,
    GLOBAL_HOTKEY_ACTIONS,
    OPTIONAL_ACTIONS,
    action_label_key,
    get_actions_for_console,
    retroarch_key_token,
)
from openemux.core.input_profiles import (
    ANALOG_DPAD_MODES,
    TURBO_DUTY_RANGE,
    TURBO_MODES,
    TURBO_PERIOD_RANGE,
    DEVICE_IDS,
    EXTRA_PORT_DEVICE_IDS,
    controller_type_text_keys,
    controller_types_for,
    device_type_for,
    player_for_device,
)
from openemux.core.controller_layouts import drawing_folder, drawing_varies, layout_for
from openemux.core.input_capture import InputCaptureSession
from openemux.core.input_held import HeldKeys, key_token, lit_actions
from openemux.core.input_tuning import INPUT_TUNING
from openemux.core.shaders import normalize_shader_id, resolve_default_shader_id
from openemux.core.mcp.launch import client_setups, package_kind, server_command
from openemux.core.share.identity import default_device_name
from openemux.ui.console_folders import ConsoleFoldersGroup
from openemux.ui.reorderable_rows import RowReorderer, install_autoscroll
from openemux.ui import theming
from openemux.ui.theme_picker import ThemePicker
from openemux.ui.wallpaper_rows import WallpaperRows
from openemux.ui.console_icons import console_icon
from openemux.ui.controller_drawing import ControllerDrawing
from openemux.ui.portable_import_dialog import PortableImportGroup
from openemux.ui.setup_import_dialog import SetupImportGroup
from openemux.core.systems import (
    SYSTEM_IDS,
    get_system_display_name,
    opt_in_core_name,
    resolve_system_id,
    sort_consoles,
)
from openemux.core.bios_importer import (
    REASON_ERROR,
    REASON_NOT_BIOS,
    REASON_OTHER_CONSOLE,
    bios_import_body,
    import_bios_files_async,
)
from openemux.core.bios_manager import describe_entry, scan_all_bios_status
from openemux.i18n import LANGUAGE_META, SUPPORTED_LOCALES, normalize_locale


logger = logging.getLogger(__name__)

#: Where a RetroAchievements user finds their Web API key (issue 1026).
KEYS_URL = "https://retroachievements.org/controlpanel.php"


def _steam_worker(target):
    """Run ``target`` on a daemon thread; the seam the tests replace (issue 1164)."""
    Thread(target=target, daemon=True).start()

#: The pages, in sidebar order: name, title key, icon. Each one is an empty
#: shell until it is first shown (issue 1047): building all seven up front
#: held the click on Settings for ~400 ms.
PAGES = (
    ("library", "prefs.page.library", "folder-symbolic"),
    ("bios", "prefs.page.bios", "media-floppy-symbolic"),
    ("input", "prefs.page.input", "input-gaming-symbolic"),
    ("video", "prefs.page.video", "applications-graphics-symbolic"),
    ("cores", "prefs.page.cores", "application-x-executable-symbolic"),
    ("system", "prefs.page.system", "applications-system-symbolic"),
    # Every sign-in in one place: the services are unrelated to each other,
    # and more of them are expected (Steam, other metadata sources).
    ("accounts", "prefs.page.accounts", "system-users-symbolic"),
    ("agents", "prefs.page.agents", "utilities-terminal-symbolic"),
)

#: The places inside a page that the app sends the user to by name -- a
#: button whose service needs an account, a toast about one: the page, and
#: the widget on it that takes the focus (which scrolls it into view).
PLACES = {
    "artwork": ("library", "_sync_covers_row"),
    "game_info": ("library", "_game_info_focus_row"),
    "screenscraper": ("accounts", "_ss_user_row"),
    "achievements": ("accounts", "_achievements_focus_row"),
    "hardcore": ("accounts", "_cheevos_hardcore_row"),
    # The tip bar's "Show me" (issue 1299).
    "shaders": ("video", "_shaders_nav_row"),
    "wallpaper": ("system", "_wallpaper_focus_row"),
    "agents": ("agents", "_agents_row"),
}

#: How long after the dialog appears the pages nobody opened yet start being
#: built in the background: past the open animation, so they never cost it a
#: frame, and soon enough that the search finds their rows.
BACKGROUND_BUILD_DELAY_MS = 300
#: How long the "Picture strength" slider must rest before the picture is
#: drawn again at it.
BACKGROUND_STRENGTH_DELAY_MS = 250

#: What to say when a picked bezel image is refused, per
#: ``bezels.validate_png`` error key (issue #507).
_BEZEL_ERROR_TOASTS = {
    "not_png": "toast.bezels.not_png",
    "too_small": "toast.bezels.too_small",
    "unreadable": "toast.bezels.unreadable",
}


class OpenEmuxPreferences(Adw.PreferencesDialog):
    """Settings dialog. Instantiated fresh each time it is opened.

    Only the page it opens on is built right away; the others are built the
    first time they are shown, or in the background once the dialog is up.
    """

    def __init__(self, window, page=None):
        super().__init__()
        self.win = window
        self.config = window.config_manager
        self.t = window.t

        self.set_title(self.t("prefs.title"))
        self.set_search_enabled(True)

        # Input-capture state (self-contained; mirrors the old window logic).
        self._input_buttons = {}
        self._input_rows = {}
        # The controller drawing above the list (issue 815): its group, the
        # widget for the console on screen, and the layouts read so far.
        self._drawing_group = None
        self._drawing = None
        self._drawing_console = None
        self._drawing_shown = None
        self._drawing_highlight = None
        self._controller_layouts = {}
        self._loaded_profile = None
        self._visible_actions = list(ACTION_ORDER)
        # The bindings being edited and which action is listening: a plain
        # state machine, with no widget in it (issue #238).
        self._capture = InputCaptureSession()
        self._capture.load({}, ACTION_ORDER)
        self._gamepad_reader = None
        # What is held down right now, to light it on the drawing (issue
        # 816): the keys this dialog saw go down, and what the pad reader
        # says, while the input page is the one in front of the user.
        self._held_keys = HeldKeys()
        self._held_pad = frozenset()
        self._held_reader = None
        self._held_reader_port = None
        self._active_root = None
        self._active_handler = 0
        # Filled once the shells exist; the page signals can fire before.
        self._pages = {}
        self._built = set()
        # Built with the System page (issue 1235).
        self.wallpaper_rows = None
        # The Console Folders list, once the Library page is built.
        self._console_folders = None
        self._background_source = 0

        self._key_controller = Gtk.EventControllerKey()
        self._key_controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        self._key_controller.connect("key-pressed", self._on_key_pressed)
        self._key_controller.connect("key-released", self._on_key_released)
        self.add_controller(self._key_controller)
        # A key let go of somewhere else never reports its release here.
        self._focus_controller = Gtk.EventControllerFocus()
        self._focus_controller.connect("leave", lambda _c: self._forget_held_keys())
        self.add_controller(self._focus_controller)

        # Never leave a reader thread behind -- nor the window stuck in
        # exclusive-capture mode -- when the dialog goes away.
        self.connect("closed", lambda _d: self._on_closed())
        # A page is built the moment it is shown -- before the handler below,
        # which reads the input page's widgets once it is the visible one.
        self.connect("notify::visible-page", lambda *_a: self._ensure_visible_page())
        # The pad is read for the drawing only while the input page is what
        # the user is looking at: every way in or out of that passes here.
        self.connect("notify::visible-page", lambda *_a: self._sync_held_reader())
        self.connect("map", lambda _d: self._on_mapped())
        self.connect("unmap", lambda _d: self._on_unmapped())

        # Kept by name so a caller can open the dialog straight on one of
        # them -- the header's controller button lands on "input". Every
        # shell is in the sidebar from the first frame, title and icon.
        for name, title_key, icon_name in PAGES:
            shell = Adw.PreferencesPage(title=self.t(title_key), icon_name=icon_name)
            self._pages[name] = shell
            self.add(shell)
        first = page if page in self._pages else PAGES[0][0]
        self._ensure_page(first)
        self.set_visible_page(self._pages[first])

    # ----- lazy pages (issue 1047) ------------------------------------------
    def _ensure_page(self, name):
        """Build ``name``'s page into its shell, once."""
        if name in self._built:
            return
        # Marked first: a builder may show its own page, which lands here again.
        # A builder that fails is not retried -- a second run would add its
        # groups twice -- and the page stays as far as it got.
        self._built.add(name)
        try:
            getattr(self, f"_build_{name}_page")()
        except Exception:
            logger.exception("Preferences: building the %s page failed", name)

    def ensure_all_pages(self):
        """Build every page not built yet."""
        for name, _title, _icon in PAGES:
            self._ensure_page(name)

    def _ensure_visible_page(self):
        if len(self._pages) < len(PAGES):
            # Still adding the shells: the first one added becomes visible on
            # its own, and it need not be the page the dialog opens on.
            return
        visible = self.get_visible_page()
        for name, shell in self._pages.items():
            if shell is visible:
                self._ensure_page(name)
                return

    def _start_background_build(self):
        """Once the dialog is up, build the rest, one page per idle turn.

        One at a time and at low priority, so input and drawing go first; the
        dialog's search only finds rows that exist, which is why they are
        built at all before anybody opens them.
        """
        self._background_source = GLib.idle_add(
            self._build_next_page, priority=GLib.PRIORITY_LOW
        )
        return False

    def _build_next_page(self):
        for name, _title, _icon in PAGES:
            if name not in self._built:
                self._ensure_page(name)
                return True
        self._background_source = 0
        return False

    def _stop_background_build(self):
        if self._background_source:
            GLib.source_remove(self._background_source)
            self._background_source = 0

    def show_page(self, name):
        """Open on a named page. Unknown names leave the dialog as it is."""
        page = self._pages.get(name)
        if page is not None:
            self._ensure_page(name)
            self.set_visible_page(page)

    def show_place(self, place):
        """Open on a named place (``PLACES``): its page, scrolled to it.

        The focus goes to the place's first row, which also scrolls it into
        view -- once the page has been laid out, hence the idle. Unknown
        names leave the dialog as it is.
        """
        if place not in PLACES:
            return
        page_name, attribute = PLACES[place]
        self.show_page(page_name)
        GLib.idle_add(self._focus_place, attribute)

    def _focus_place(self, attribute):
        widget = getattr(self, attribute, None)
        if widget is not None:
            widget.grab_focus()
        return False

    def select_input_console(self, console_id):
        """Point the Input page at a console, whatever the library is showing.

        The combo defaults to the console on screen; opened from a console's
        context menu, the console the user right-clicked is the one they mean.
        Setting it emits notify::selected, which rebuilds the rows.
        """
        self._ensure_page("input")
        if console_id in self._console_ids:
            self._console_combo.set_selected(self._console_ids.index(console_id))

    # ----- shared helpers -------------------------------------------------
    def _on_closed(self):
        # A key typed or pasted without pressing its check mark is still the
        # one the user meant (issue 1227).
        self._commit_achievements_key(closing=True)
        if self.wallpaper_rows is not None:
            self.wallpaper_rows.close()
        # Its subpage is never destroyed with the dialog (issue 1544).
        if self._console_folders is not None:
            self._console_folders.detach()
        self._stop_background_build()
        self._stop_gamepad_reader()
        self._stop_held_reader()
        self._set_exclusive_input(False)

    def _toast(self, text, timeout=3):
        toast = Adw.Toast(title=text)
        toast.set_timeout(timeout)
        self.add_toast(toast)

    # ----- Library page ---------------------------------------------------
    def _build_library_page(self):
        page = self._pages["library"]

        folder_group = Adw.PreferencesGroup(title=self.t("prefs.group.roms_folder"))
        self._roms_path_row = Adw.ActionRow(
            title=self.t("settings.path.title"),
            subtitle=str(self.config.get_roms_path()),
        )
        self._roms_path_row.set_subtitle_selectable(True)
        choose_btn = Gtk.Button(label=self.t("prefs.roms.choose"))
        choose_btn.set_valign(Gtk.Align.CENTER)
        choose_btn.add_css_class("flat")
        choose_btn.connect("clicked", lambda _b: self.win._choose_roms_path())
        self._roms_path_row.add_suffix(choose_btn)
        open_btn = Gtk.Button(icon_name="folder-open-symbolic")
        open_btn.set_valign(Gtk.Align.CENTER)
        open_btn.add_css_class("flat")
        open_btn.set_tooltip_text(self.t("prefs.roms.open"))
        open_btn.connect("clicked", lambda _b: self.win._open_roms_folder())
        self._roms_path_row.add_suffix(open_btn)
        folder_group.add(self._roms_path_row)

        # Copy or link (issue #298). A link keeps one copy of a collection
        # that other applications also read, and costs nothing on a drive
        # that cannot hold a second one.
        self._import_modes = [rom_importer.IMPORT_COPY, rom_importer.IMPORT_LINK]
        self._import_mode_row = Adw.ComboRow(
            title=self.t("settings.library.import_mode.title"),
            subtitle=self.t("settings.library.import_mode.subtitle"),
        )
        self._import_mode_row.set_model(
            Gtk.StringList.new([self.t(f"import_mode.{m}") for m in self._import_modes])
        )
        current_mode = self.config.get_import_mode()
        self._import_mode_row.set_selected(
            self._import_modes.index(current_mode) if current_mode in self._import_modes else 0
        )
        self._import_mode_row.connect("notify::selected", self._on_import_mode_changed)
        folder_group.add(self._import_mode_row)
        # Where each console's games are, under the ROMs folder (issue 1147):
        # a long list, so on a subpage of its own reached from a row that
        # sums it up, like Video's Bezels and Shaders (issue 1544).
        self._console_folders_row = None
        self._console_folders = ConsoleFoldersGroup(
            self, self.win.folder_actions, on_change=self._refresh_console_folders_row
        )
        self._console_folders_subpage = self._build_subpage(
            self.t("prefs.group.console_folders"), [self._console_folders.group]
        )
        self._console_folders_row = self._subpage_row(
            "prefs.group.console_folders", "folder-symbolic", self._console_folders_subpage
        )
        self._refresh_console_folders_row()
        folder_group.add(self._console_folders_row)
        page.add(folder_group)

        # What a click on a game does (issue 1072): its details, where Play
        # is, or the game itself. Read at every click.
        games_group = Adw.PreferencesGroup(title=self.t("prefs.group.games"))
        self._click_opens_details_row = Adw.SwitchRow(
            title=self.t("settings.library.click_opens_details.title"),
            subtitle=self.t("settings.library.click_opens_details.subtitle"),
        )
        self._click_opens_details_row.set_active(self.config.get_click_opens_details())
        self._click_opens_details_row.connect(
            "notify::active", self._on_click_opens_details_changed
        )
        games_group.add(self._click_opens_details_row)
        # The first session and RetroAchievements awards may set a game's
        # play status, never one the user chose (issue 1171).
        self._status_suggestions_row = Adw.SwitchRow(
            title=self.t("settings.library.status_suggestions.title"),
            subtitle=self.t("settings.library.status_suggestions.subtitle"),
        )
        self._status_suggestions_row.set_active(self.config.get_play_status_suggestions())
        self._status_suggestions_row.connect(
            "notify::active",
            lambda row, *_a: self.config.set_play_status_suggestions(row.get_active()),
        )
        games_group.add(self._status_suggestions_row)
        # How the library lays the games out, and in which order: the
        # library's own look, so here rather than with the game's picture.
        self._build_library_layout_rows(games_group)
        page.add(games_group)

        page.add(self._build_console_order_group())
        page.add(self._build_artwork_providers_group())
        page.add(self._build_game_info_group())

        maint_group = Adw.PreferencesGroup(title=self.t("prefs.group.maintenance"))
        scan_row = Adw.ActionRow(
            title=self.t("settings.scan.title"),
            subtitle=self.t("settings.scan.subtitle"),
        )
        scan_row.set_activatable(True)
        scan_row.add_prefix(Gtk.Image.new_from_icon_name("view-refresh-symbolic"))
        scan_row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        scan_row.connect("activated", lambda _r: self.win._show_scan_roms_dialog())
        maint_group.add(scan_row)
        page.add(maint_group)
        # Play time, favorites and ratings from RetroArch or ES-DE (issue 1173).
        self._setup_import_group = SetupImportGroup(self.win, self._toast)
        page.add(self._setup_import_group)
        page.add(self._build_share_group())
        # Dragging a console past the rows the page shows (issue 1048).
        self._library_autoscroll = install_autoscroll(page)
        self._console_reorderer.autoscroll = self._library_autoscroll
        self._provider_reorderer.autoscroll = self._library_autoscroll
        self._game_info_reorderer.autoscroll = self._library_autoscroll
        return page

    def _refresh_console_folders_row(self):
        # The group's first build runs before the row exists.
        if self._console_folders_row is not None:
            self._console_folders_row.set_subtitle(self._console_folders.summary())

    def _build_library_layout_rows(self, group):
        """View mode and sort order, into the Library page's Games group."""
        # The cartridge frame is one of the view modes now, so this row mirrors
        # the header's switcher rather than owning a switch of its own.
        self._view_modes = list(VIEW_MODES)
        self._view_mode_combo = Adw.ComboRow(
            title=self.t("settings.ui.view_mode.title"),
            subtitle=self.t("settings.ui.view_mode.subtitle"),
        )
        self._view_mode_combo.set_model(
            Gtk.StringList.new([self.t(f"view_mode.{mode}") for mode in self._view_modes])
        )
        current_mode = self.config.get_ui_settings()["view_mode"]
        self._view_mode_combo.set_selected(
            self._view_modes.index(current_mode) if current_mode in self._view_modes else 0
        )
        self._view_mode_combo.connect("notify::selected", self._on_view_mode_changed)
        group.add(self._view_mode_combo)

        self._sort_orders = list(SORT_ORDERS)
        if not self.win.achievements.enabled() and SORT_ACHIEVEMENTS in self._sort_orders:
            # Offered only while the library shows achievements (issue 1026).
            self._sort_orders.remove(SORT_ACHIEVEMENTS)
        self._sort_combo = Adw.ComboRow(
            title=self.t("settings.ui.sort_order.title"),
            subtitle=self.t("settings.ui.sort_order.subtitle"),
        )
        self._sort_combo.set_model(
            Gtk.StringList.new([self.t(f"sort_order.{order}") for order in self._sort_orders])
        )
        current_order = self.config.get_ui_settings()["sort_order"]
        self._sort_combo.set_selected(
            self._sort_orders.index(current_order) if current_order in self._sort_orders else 0
        )
        self._sort_combo.connect("notify::selected", self._on_sort_order_changed)
        group.add(self._sort_combo)

    # ----- Console order ---------------------------------------------------
    def _build_console_order_group(self):
        """The sidebar's console order, in one place (issue #386).

        Same shape as the artwork providers below: one uniform row per
        console, a drag handle at its start and a "Move" menu at its end, and
        Alt+Up / Alt+Down on a focused row (issue 1048, ``RowReorderer``).

        The list is the *arrangement*, not the library: a console the stored
        order knows keeps its row even with no games right now, because that
        slot is what brings it back where the user put it.
        """
        self._console_order_group = Adw.PreferencesGroup(
            title=self.t("prefs.group.console_order"),
            description=self.t("prefs.console_order.description.drag"),
        )
        self._console_reorderer = RowReorderer(
            self.t,
            "console",
            lambda: self._console_order_list()[0],
            self._apply_console_order,
        )
        restore = Gtk.Button(label=self.t("prefs.console_order.restore"))
        restore.set_valign(Gtk.Align.CENTER)
        restore.add_css_class("flat")
        restore.connect("clicked", lambda _b: self._restore_console_order())
        self._console_order_group.set_header_suffix(restore)
        self._console_order_rows = []
        self._rebuild_console_order_rows()
        return self._console_order_group

    def _console_order_list(self):
        """Every console in the arrangement: the ones with games, plus the ones
        the stored order remembers."""
        stored = self.config.get_console_order()
        present = list(getattr(self.win, "visible_consoles", []) or [])
        known = list(dict.fromkeys(present + stored))
        return apply_console_order(known, stored), set(present)

    def _rebuild_console_order_rows(self):
        for row in self._console_order_rows:
            self._console_order_group.remove(row)
        self._console_order_rows = []
        self._console_reorderer.reset()
        consoles, present = self._console_order_list()
        if not consoles:
            row = Adw.ActionRow(
                title=self.t("prefs.console_order.empty"),
                subtitle=self.t("prefs.console_order.empty.subtitle"),
            )
            self._console_order_group.add(row)
            self._console_order_rows.append(row)
            return
        for index, console in enumerate(consoles):
            row = self._make_console_order_row(
                console, index, len(consoles), console in present
            )
            self._console_order_group.add(row)
            self._console_order_rows.append(row)

    def _make_console_order_row(self, console, index, count, has_games):
        row = Adw.ActionRow(
            title=f"{console} - {get_system_display_name(console)}",
            subtitle="" if has_games else self.t("prefs.console_order.no_games"),
        )
        self._console_reorderer.install(
            row, console, index, count, icon=lambda c=console: console_icon(c)
        )
        return row

    def _apply_console_order(self, order, _moved):
        """Store a dragged or moved arrangement; the sidebar follows at once.

        The list here is the whole arrangement -- the consoles with games and
        the ones the stored order remembers -- so it is stored as it is.
        """
        self.win.reorder_consoles(order)
        self._rebuild_console_order_rows()

    def _restore_console_order(self):
        self.config.clear_console_order()
        self.win.reorder_consoles([])
        self._rebuild_console_order_rows()

    # ----- Artwork providers ----------------------------------------------
    def _build_artwork_providers_group(self):
        """The ordered provider list (issue #76).

        One uniform row per provider so the right-side controls line up: a
        drag handle at the start, then the enable switch and the "Move" menu
        (issue 1048). No per-kind options: an enabled provider fetches every
        artwork kind it serves.
        """
        self._providers_group = Adw.PreferencesGroup(
            title=self.t("prefs.group.artwork"),
            description=self.t("prefs.artwork_providers.description"),
        )
        # Fetching the art sits with where it comes from. First in the group:
        # the provider rows below are rebuilt (and appended) on every change.
        self._sync_covers_row = Adw.ActionRow(
            title=self.t("settings.sync.title"),
            subtitle=self.t("settings.sync.subtitle"),
        )
        self._sync_covers_row.set_activatable(True)
        self._sync_covers_row.add_prefix(Gtk.Image.new_from_icon_name("folder-download-symbolic"))
        self._sync_covers_row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        self._sync_covers_row.connect("activated", lambda _r: self.win._show_sync_covers_dialog())
        self._providers_group.add(self._sync_covers_row)
        self._provider_reorderer = RowReorderer(
            self.t,
            "provider",
            lambda: [entry["id"] for entry in self.config.get_artwork_providers()],
            self._apply_provider_order,
        )
        self._provider_rows = []
        self._rebuild_provider_rows()
        return self._providers_group

    def _rebuild_provider_rows(self):
        for row in self._provider_rows:
            self._providers_group.remove(row)
        self._provider_rows = []
        self._provider_reorderer.reset()
        providers = self.config.get_artwork_providers()
        for index, entry in enumerate(providers):
            row = self._make_provider_row(entry, index, len(providers))
            self._providers_group.add(row)
            self._provider_rows.append(row)
        if hasattr(self, "_ss_user_row"):
            self._update_screenscraper_rows_visibility()

    def _make_provider_row(self, entry, index, count):
        provider_id = entry["id"]
        row = Adw.ActionRow(
            title=self.t(f"prefs.provider.{provider_id}"),
            subtitle=self.t(f"prefs.provider.{provider_id}.subtitle"),
        )

        switch = Gtk.Switch(active=bool(entry.get("enabled", True)))
        switch.set_valign(Gtk.Align.CENTER)
        switch.connect(
            "notify::active",
            lambda sw, _p, pid=provider_id: self._set_provider_enabled(pid, sw.get_active()),
        )
        if provider_id == "screenscraper":
            # Its account is on the Accounts page; one click away from here.
            # It goes before the switch, so the switch and the reorder menu
            # (when there is one) end every provider row and the switches
            # line up (issue 1139).
            account = Gtk.Button(icon_name="system-users-symbolic")
            account.set_valign(Gtk.Align.CENTER)
            account.add_css_class("flat")
            account.set_tooltip_text(self.t("prefs.screenscraper.account_button"))
            account.update_property([Gtk.AccessibleProperty.LABEL], [self.t("prefs.screenscraper.account_button")])
            account.connect("clicked", lambda _b: self.show_place("screenscraper"))
            row.add_suffix(account)
        row.add_suffix(switch)
        self._provider_reorderer.install(row, provider_id, index, count)
        return row

    def _mutate_providers(self, mutate):
        providers = self.config.get_artwork_providers()
        mutate(providers)
        self.config.set_artwork_providers(providers)

    def _apply_provider_order(self, order, _moved):
        """Store the providers in ``order``, each keeping its switch."""

        def _mutate(providers):
            by_id = {entry["id"]: entry for entry in providers}
            providers[:] = [by_id[pid] for pid in order if pid in by_id] + [
                entry for entry in providers if entry["id"] not in order
            ]

        self._mutate_providers(_mutate)
        self._rebuild_provider_rows()

    def _set_provider_enabled(self, provider_id, enabled):
        def _mutate(providers):
            for entry in providers:
                if entry["id"] == provider_id:
                    entry["enabled"] = bool(enabled)

        self._mutate_providers(_mutate)
        if hasattr(self, "_ss_user_row"):
            self._update_screenscraper_rows_visibility()

    # ----- Game info sources (issue 1217) ---------------------------------
    def _build_game_info_group(self):
        """Where "Look Up" gets game info from: the sources in order, each
        with a switch, like the artwork providers above. The first source
        with a value fills each empty field."""
        self._game_info_group = Adw.PreferencesGroup(
            title=self.t("prefs.group.game_info"),
            description=self.t("prefs.game_info.description"),
        )
        self._game_info_reorderer = RowReorderer(
            self.t,
            "game-info",
            lambda: [entry["id"] for entry in self.config.get_metadata_sources()],
            self._apply_game_info_order,
        )
        self._game_info_rows = []
        self._rebuild_game_info_rows()
        return self._game_info_group

    def _rebuild_game_info_rows(self):
        for row in self._game_info_rows:
            self._game_info_group.remove(row)
        self._game_info_rows = []
        self._game_info_reorderer.reset()
        sources = self.config.get_metadata_sources()
        for index, entry in enumerate(sources):
            row = self._make_game_info_row(entry, index, len(sources))
            self._game_info_group.add(row)
            self._game_info_rows.append(row)
        #: Where "Look Up" sends the user when every source is off.
        self._game_info_focus_row = self._game_info_rows[0]

    def _make_game_info_row(self, entry, index, count):
        source_id = entry["id"]
        row = Adw.ActionRow(
            title=self.t(f"metadata.source.{source_id}"),
            subtitle=self.t(f"prefs.game_info.{source_id}.subtitle"),
        )
        switch = Gtk.Switch(active=bool(entry["enabled"]))
        switch.set_valign(Gtk.Align.CENTER)
        switch.update_property([Gtk.AccessibleProperty.LABEL], [self.t(f"metadata.source.{source_id}")])
        switch.connect(
            "notify::active",
            lambda sw, _p, sid=source_id: self._set_game_info_enabled(sid, sw.get_active()),
        )
        row.add_suffix(switch)
        self._game_info_reorderer.install(row, source_id, index, count)
        return row

    def _apply_game_info_order(self, order, _moved):
        """Store the sources in ``order``, each keeping its switch."""
        by_id = {entry["id"]: entry for entry in self.config.get_metadata_sources()}
        self.config.set_metadata_sources([by_id[sid] for sid in order if sid in by_id])
        self._rebuild_game_info_rows()

    def _set_game_info_enabled(self, source_id, enabled):
        sources = self.config.get_metadata_sources()
        for entry in sources:
            if entry["id"] == source_id:
                entry["enabled"] = bool(enabled)
        self.config.set_metadata_sources(sources)

    def _build_share_group(self):
        """The name Share nearby announces this device by (issue #589)."""
        group = Adw.PreferencesGroup(
            title=self.t("prefs.group.share"),
            description=self.t("prefs.share.description", hostname=default_device_name()),
        )
        self._share_name_row = Adw.EntryRow(title=self.t("prefs.share.device_name"))
        self._share_name_row.set_text(self.config.get_share_device_name())
        self._share_name_row.set_show_apply_button(True)
        self._share_name_row.connect(
            "apply", lambda row: self.config.set_share_device_name(row.get_text())
        )
        group.add(self._share_name_row)
        return group

    def _build_screenscraper_group(self):
        """The ScreenScraper account, on the Accounts page.

        The account rows are always there: this is the page for accounts,
        and one typed in while the provider is off is kept for when it is on.
        While it is off, a row says so and leads to the switch.
        """
        settings = self.config.get_cover_sync_settings()
        group = Adw.PreferencesGroup(
            title=self.t("prefs.group.screenscraper"),
            description=self.t("prefs.screenscraper.description"),
        )

        self._ss_off_row = Adw.ActionRow(
            title=self.t("prefs.screenscraper.off.title"),
            subtitle=self.t("prefs.screenscraper.off.subtitle"),
        )
        self._ss_off_row.set_activatable(True)
        self._ss_off_row.add_prefix(Gtk.Image.new_from_icon_name("dialog-warning-symbolic"))
        self._ss_off_row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        self._ss_off_row.connect("activated", lambda _r: self.show_place("artwork"))
        group.add(self._ss_off_row)

        self._ss_user_row = Adw.EntryRow(title=self.t("prefs.screenscraper.user"))
        self._ss_user_row.set_text(settings.get("screenscraper_user", ""))
        self._ss_user_row.connect(
            "changed",
            lambda row: self.config.set_cover_sync_setting("screenscraper_user", row.get_text()),
        )
        group.add(self._ss_user_row)

        self._ss_password_row = Adw.PasswordEntryRow(title=self.t("prefs.screenscraper.password"))
        self._ss_password_row.set_text(settings.get("screenscraper_password", ""))
        self._ss_password_row.connect(
            "changed",
            lambda row: self.config.set_cover_sync_setting("screenscraper_password", row.get_text()),
        )
        group.add(self._ss_password_row)

        # The developer credential is the project's own account, baked into
        # official builds (or supplied via a local .env in development). It is not
        # a normal setting, so it lives behind a collapsed "Advanced" disclosure
        # rather than sitting in plain sight -- only an advanced user overriding
        # it with their own ScreenScraper developer account ever needs it.
        self._ss_devid_row = Adw.EntryRow(title=self.t("prefs.screenscraper.devid"))
        self._ss_devid_row.set_text(settings.get("screenscraper_devid", ""))
        self._ss_devid_row.connect(
            "changed",
            lambda row: self.config.set_cover_sync_setting("screenscraper_devid", row.get_text()),
        )

        self._ss_devpassword_row = Adw.PasswordEntryRow(
            title=self.t("prefs.screenscraper.devpassword")
        )
        self._ss_devpassword_row.set_text(settings.get("screenscraper_devpassword", ""))
        self._ss_devpassword_row.connect(
            "changed",
            lambda row: self.config.set_cover_sync_setting("screenscraper_devpassword", row.get_text()),
        )

        self._ss_advanced_row = Adw.ExpanderRow(
            title=self.t("prefs.screenscraper.advanced.title"),
            subtitle=self.t("prefs.screenscraper.advanced.subtitle"),
        )
        self._ss_advanced_row.set_expanded(False)
        self._ss_advanced_row.add_row(self._ss_devid_row)
        self._ss_advanced_row.add_row(self._ss_devpassword_row)
        group.add(self._ss_advanced_row)

        # Official builds embed the project's developer credential; when present
        # a friendlier "ready to use" note replaces the "credentials needed" hint.
        self._ss_embedded = has_embedded_dev_credentials()
        self._ss_hint_row = Adw.ActionRow(
            title=self.t("prefs.screenscraper.hint.title"),
            subtitle=self.t("prefs.screenscraper.hint.subtitle"),
        )
        self._ss_hint_row.set_subtitle_lines(0)
        group.add(self._ss_hint_row)

        self._ss_embedded_hint_row = Adw.ActionRow(
            title=self.t("prefs.screenscraper.hint.embedded.title"),
            subtitle=self.t("prefs.screenscraper.hint.embedded.subtitle"),
        )
        self._ss_embedded_hint_row.set_subtitle_lines(0)
        group.add(self._ss_embedded_hint_row)

        self._update_screenscraper_rows_visibility()
        return group

    def _update_screenscraper_rows_visibility(self):
        uses_screenscraper = any(
            entry["id"] == "screenscraper" and entry.get("enabled", True)
            for entry in self.config.get_artwork_providers()
        )
        self._ss_off_row.set_visible(not uses_screenscraper)
        # "Ready to use" when the build carries the credential, otherwise the
        # "credentials needed" hint (the user must supply one under Advanced).
        self._ss_hint_row.set_visible(not self._ss_embedded)
        self._ss_embedded_hint_row.set_visible(self._ss_embedded)

    # ----- BIOS page ------------------------------------------------------
    def _build_bios_page(self):
        page = self._pages["bios"]
        self._bios_group = Adw.PreferencesGroup(
            title=self.t("settings.bios.title"),
            description=GLib.markup_escape_text(self.t("bios.instructions")),
        )
        # The reload stays for files copied in by hand through "Show folder";
        # an import refreshes the rows by itself (issue 667).
        reload_btn = Gtk.Button(icon_name="view-refresh-symbolic")
        reload_btn.add_css_class("flat")
        reload_btn.set_valign(Gtk.Align.CENTER)
        reload_btn.set_tooltip_text(self.t("bios.reload"))
        reload_btn.connect("clicked", lambda _b: self._reload_bios(show_toast=True))
        self._bios_reload_btn = reload_btn
        self._bios_group.set_header_suffix(reload_btn)
        page.add(self._bios_group)
        self._bios_rows = []
        self._bios_import_buttons = {}
        self._bios_import_running = False
        self._reload_bios(show_toast=False)
        return page

    def _reload_bios(self, show_toast=False):
        for row in getattr(self, "_bios_rows", []):
            self._bios_group.remove(row)
        self._bios_rows = []
        self._bios_import_buttons = {}

        status_by_console = scan_all_bios_status(self.config)
        if not status_by_console:
            empty = Adw.ActionRow(title=self.t("bios.no_requirements"))
            self._bios_group.add(empty)
            self._bios_rows.append(empty)
            return

        for console_id in sort_consoles(status_by_console):
            status = status_by_console[console_id]
            present = sum(
                1 for e in status["required"] + status["optional"] if e["present"]
            )
            total = len(status["required"]) + len(status["optional"])
            expander = Adw.ExpanderRow(
                title=f"{console_id} — {status['display_name']}",
                subtitle=f"{present}/{total}",
            )
            expander._bios_console = console_id
            # The row names a console, so show its icon like everywhere else.
            expander.add_prefix(console_icon(console_id))
            # One Import per console: the file is checked against this
            # console's names, so the row is the routing (issue 667).
            import_btn = Gtk.Button(label=self.t("bios.import.button"))
            import_btn.set_valign(Gtk.Align.CENTER)
            import_btn.set_sensitive(not self._bios_import_running)
            import_btn.set_tooltip_text(
                self.t("bios.import.tooltip", console=status["display_name"])
            )
            import_btn.connect(
                "clicked", lambda _b, cid=console_id: self._open_bios_import_picker(cid)
            )
            expander.add_suffix(import_btn)
            self._bios_import_buttons[console_id] = import_btn

            for section_key, entries in (
                ("bios.section.required", status["required"]),
                ("bios.section.optional", status["optional"]),
            ):
                for entry in entries:
                    label_text = describe_entry(entry, self.t)
                    if entry.get("kind") in ("any_of", "folder") and label_text:
                        label_text = self.t("bios.one_of", names=label_text)
                    row = Adw.ActionRow(title=label_text, subtitle=self.t(section_key))
                    icon = Gtk.Image.new_from_icon_name(
                        "emblem-ok-symbolic" if entry["present"] else "dialog-warning-symbolic"
                    )
                    icon.add_css_class("success" if entry["present"] else "warning")
                    row.add_prefix(icon)
                    expander.add_row(row)
            # Opening the folder stays, quieter, for whoever manages files by hand.
            folder_row = Adw.ActionRow(title=self.t("bios.show_folder"), activatable=True)
            folder_row.add_prefix(Gtk.Image.new_from_icon_name("folder-symbolic"))
            folder_row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
            folder_row.connect(
                "activated", lambda _r, cid=console_id: self.win._open_console_bios_folder(cid)
            )
            expander.add_row(folder_row)
            self._bios_group.add(expander)
            self._bios_rows.append(expander)

        if show_toast:
            self._toast(self.t("bios.reloaded"))

    def show_bios_console(self, console_id):
        """Open ``console_id``'s row on the BIOS page, for the page banner."""
        self._ensure_page("bios")
        for row in getattr(self, "_bios_rows", []):
            if getattr(row, "_bios_console", None) == console_id:
                row.set_expanded(True)
                # Scrolled to, once laid out: a console low in the list (the
                # PS2, issue 1415) was opened out of sight.
                GLib.idle_add(self._scroll_to_bios_row, row)
                return True
        return False

    @staticmethod
    def _scroll_to_bios_row(row):
        """Bring an opened BIOS row to the top of its page, its files under it."""
        row.grab_focus()
        scroller = row.get_ancestor(Gtk.ScrolledWindow)
        if scroller is not None:
            ok, point = row.compute_point(scroller, Graphene.Point())
            if ok:
                adjustment = scroller.get_vadjustment()
                adjustment.set_value(adjustment.get_value() + point.y - 12)
        return False

    def _open_bios_import_picker(self, console_id):
        dialog = Gtk.FileDialog()
        dialog.set_title(
            self.t("bios.import.dialog_title", console=get_system_display_name(console_id))
        )
        dialog.set_modal(True)
        # No file filter: BIOS extensions vary (.bin .rom .img .gg .nes ...),
        # and a filter would hide the oddly named file the summary explains.
        dialog.open_multiple(self._dialog_parent(), None, self._on_bios_files_chosen, console_id)

    def _on_bios_files_chosen(self, dialog, result, console_id):
        try:
            files = dialog.open_multiple_finish(result)
        except GLib.Error:
            return  # dismissed
        if files is None:
            return
        paths = [files.get_item(i).get_path() for i in range(files.get_n_items())]
        paths = [path for path in paths if path]
        if not paths:
            return
        self._set_bios_import_running(True)
        import_bios_files_async(
            paths,
            self.config,
            console_id,
            lambda summary: GLib.idle_add(self._on_bios_import_done, summary),
        )

    def _set_bios_import_running(self, running):
        self._bios_import_running = running
        for button in self._bios_import_buttons.values():
            button.set_sensitive(not running)

    def _on_bios_import_done(self, summary):
        self._set_bios_import_running(False)
        # The rows read the disk again, so the imported files show as present
        # now; the pre-launch check reads the disk on every launch already.
        self._reload_bios(show_toast=False)
        # The sidebar icon and the console page's banner clear without a
        # restart (issue 911).
        self.win.sync_bios_warnings([summary["console"]])
        # Settings may have been closed while the files were copying; an
        # Adw.Dialog presented on an unrooted widget never shows, so fall back
        # to the main window.
        parent = self if self.get_root() is not None else self.win
        self._build_bios_import_summary(summary).present(parent)
        return GLib.SOURCE_REMOVE

    def _bios_import_heading(self, imported, total):
        if imported == 0:
            return self.t("bios.import.heading_none")
        if imported == total:
            if imported == 1:
                return self.t("bios.import.heading_one")
            return self.t("bios.import.heading_all", count=imported)
        return self.t("bios.import.heading_some", imported=imported, total=total)

    def _bios_rejection_reason(self, entry, console_id):
        if entry["reason"] == REASON_ERROR:
            return self.t("bios.import.reason_error", error=entry["error"])
        console = get_system_display_name(console_id)
        if entry["reason"] == REASON_OTHER_CONSOLE:
            owners = ", ".join(get_system_display_name(c) for c in entry["consoles"])
            return self.t("bios.import.reason_other_console", owners=owners, console=console)
        if entry["reason"] == REASON_NOT_BIOS:
            return self.t("bios.import.reason_not_bios", console=console)
        return self.t("bios.import.reason_unknown", console=console)

    def _build_bios_import_summary(self, summary):
        console_id = summary["console"]
        imported = summary["imported"]
        rejected = summary["rejected"]
        body = ""
        if rejected:
            body = bios_import_body(self.t, console_id)
        dialog = Adw.AlertDialog(
            heading=self._bios_import_heading(len(imported), len(imported) + len(rejected)),
            body=body,
        )
        listbox = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        listbox.add_css_class("boxed-list")
        sections = (
            ("bios.import.section_imported", imported, "emblem-ok-symbolic", "success"),
            ("bios.import.section_rejected", rejected, "dialog-warning-symbolic", "warning"),
        )
        for section_key, entries, icon_name, css in sections:
            if not entries:
                continue
            header = Gtk.Label(label=self.t(section_key), xalign=0)
            header.add_css_class("heading")
            header.add_css_class("dim-label")
            header.set_margin_top(6)
            header.set_margin_bottom(6)
            header.set_margin_start(12)
            header_row = Gtk.ListBoxRow(child=header, activatable=False, selectable=False)
            listbox.append(header_row)
            for entry in entries:
                row = Adw.ActionRow(title=entry["name"], use_markup=False)
                if css == "success":
                    if entry["replaced"]:
                        row.set_subtitle(self.t("bios.import.replaced"))
                else:
                    row.set_subtitle(self._bios_rejection_reason(entry, console_id))
                icon = Gtk.Image.new_from_icon_name(icon_name)
                icon.add_css_class(css)
                icon.update_property([Gtk.AccessibleProperty.LABEL], [self.t(section_key)])
                row.add_prefix(icon)
                listbox.append(row)
        scroller = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            propagate_natural_height=True,
            max_content_height=320,
        )
        scroller.set_child(listbox)
        dialog.set_extra_child(scroller)
        dialog.add_response("ok", self.t("bios.import.ok"))
        dialog.set_default_response("ok")
        dialog.set_close_response("ok")
        return dialog

    def _apply_console_icon_factory(self, combo_row):
        """Render a console ComboRow as "<icon> ID — Name", like the sidebar.

        The pre-libadwaita UI showed console icons in these selectors and the
        refactor dropped them; this restores that without duplicating the icon
        lookup, which stays owned by the window.
        """

        def _setup(_factory, list_item):
            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            box.set_margin_top(4)
            box.set_margin_bottom(4)
            list_item.set_child(box)

        def _bind(_factory, list_item):
            box = list_item.get_child()
            while child := box.get_first_child():
                box.remove(child)
            item = list_item.get_item()
            console_id = item.get_string() if item else ""
            box.append(console_icon(console_id))
            label = Gtk.Label(label=f"{console_id} — {get_system_display_name(console_id)}")
            label.set_halign(Gtk.Align.START)
            label.set_xalign(0)
            box.append(label)

        for setter in (combo_row.set_factory, combo_row.set_list_factory):
            factory = Gtk.SignalListItemFactory()
            factory.connect("setup", _setup)
            factory.connect("bind", _bind)
            setter(factory)

    def _apply_device_icon_factory(self, combo_row):
        """Render the device ComboRow as "<icon> Label".

        Icons are themed symbolic names resolved by GTK, so binding stays cheap
        and touches no filesystem -- do not swap this for a file-backed icon.
        """
        # The model holds translated labels; map them back to device ids so the
        # binding never depends on a list position (which is invalid for the
        # ComboRow's closed-state factory).
        device_by_label = {
            self.t(f"input.device.{device_id}"): device_id for device_id in self._device_ids
        }

        def _setup(_factory, list_item):
            box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            box.set_margin_top(4)
            box.set_margin_bottom(4)
            icon = Gtk.Image()
            label = Gtk.Label()
            label.set_halign(Gtk.Align.START)
            label.set_xalign(0)
            box.append(icon)
            box.append(label)
            list_item.set_child(box)

        def _bind(_factory, list_item):
            box = list_item.get_child()
            icon = box.get_first_child()
            label = icon.get_next_sibling()
            item = list_item.get_item()
            text = item.get_string() if item else ""
            device_id = device_by_label.get(text, "keyboard")
            icon.set_from_icon_name(
                "input-keyboard-symbolic" if device_id == "keyboard" else "input-gaming-symbolic"
            )
            label.set_label(text)

        for setter in (combo_row.set_factory, combo_row.set_list_factory):
            factory = Gtk.SignalListItemFactory()
            factory.connect("setup", _setup)
            factory.connect("bind", _bind)
            setter(factory)

    # ----- Input page -----------------------------------------------------
    def _build_input_page(self):
        page = self._pages["input"]

        # Bindings reach RetroArch only through the --appendconfig file
        # written at spawn, so a remap only lands in a running game via the
        # state-carrying relaunch (issue #129). Save and Reset trigger it
        # themselves; the banner's button covers the rows that write straight
        # to disk as they change (analog mode, turbo, tuning sliders).
        #
        # Adw.PreferencesPage has no banner slot, so it rides in a group of
        # its own -- which must be the first thing on the page.
        self._relaunch_banner = Adw.Banner(title=self.t("prefs.input.banner.running"))
        self._relaunch_banner.set_button_label(self.t("prefs.input.banner.apply_now"))
        self._relaunch_banner.connect("button-clicked", self._on_relaunch_clicked)
        self._relaunch_banner.set_revealed(False)
        banner_group = Adw.PreferencesGroup()
        banner_group.add(self._relaunch_banner)
        page.add(banner_group)

        controller_group = Adw.PreferencesGroup(title=self.t("prefs.group.controller"))
        self._console_ids = list(SYSTEM_IDS)
        self._console_combo = Adw.ComboRow(title=self.t("input.console"))
        # Model holds bare console ids so the factory can resolve each icon; the
        # factory renders "<icon> ID — Name".
        self._console_combo.set_model(Gtk.StringList.new(self._console_ids))
        self._apply_console_icon_factory(self._console_combo)
        default_console = (
            self.win.current_console
            if self.win.current_console in self._console_ids
            else self._console_ids[0]
        )
        self._console_combo.set_selected(self._console_ids.index(default_console))
        self._console_combo.connect("notify::selected", self._on_console_changed)
        controller_group.add(self._console_combo)

        self._device_ids = list(DEVICE_IDS)
        # Picks which map is being edited, not which one is live: the
        # keyboard and player 1's pad are both always active (issue #150).
        self._device_combo = Adw.ComboRow(
            title=self.t("input.device"),
            subtitle=self.t("input.device.subtitle"),
        )
        self._device_combo.set_model(
            Gtk.StringList.new([self.t(f"input.device.{d}") for d in self._device_ids])
        )
        self._apply_device_icon_factory(self._device_combo)
        self._device_combo.set_selected(0)
        self._device_combo.connect("notify::selected", self._on_device_changed)
        controller_group.add(self._device_combo)

        self._port_enabled_switch = Adw.SwitchRow(
            title=self.t("input.port.enable"),
            subtitle=self.t("input.port.enable.subtitle"),
        )
        self._port_enabled_switch.set_visible(False)
        controller_group.add(self._port_enabled_switch)

        # Which controller the core is told is plugged in (issue #151). Only
        # shown where the console's core publishes more than one -- most
        # publish exactly one, and a combo with a single entry is furniture.
        self._controller_type_row = Adw.ComboRow(
            title=self.t("input.controller_type.title"),
            subtitle=self.t("input.controller_type.subtitle"),
        )
        self._controller_type_guard = False
        self._controller_type_ids = []
        self._sync_controller_type_row()
        self._controller_type_row.connect(
            "notify::selected", self._on_controller_type_changed
        )
        controller_group.add(self._controller_type_row)

        # Analog-as-D-pad (issue #71): per console, RetroArch's own
        # analog_dpad_mode, so the stick and the D-pad steer together.
        self._analog_dpad_ids = list(ANALOG_DPAD_MODES)
        self._analog_dpad_row = Adw.ComboRow(
            title=self.t("input.analog_dpad.title"),
            subtitle=self.t("input.analog_dpad.subtitle"),
        )
        self._analog_dpad_row.set_model(
            Gtk.StringList.new(
                [self.t(f"input.analog_dpad.mode.{mode}") for mode in self._analog_dpad_ids]
            )
        )
        self._analog_dpad_guard = False
        self._sync_analog_dpad_row()
        self._analog_dpad_row.connect("notify::selected", self._on_analog_dpad_changed)
        controller_group.add(self._analog_dpad_row)

        # The other direction (issue #156): the pad's D-pad standing in for
        # the stick, for a game that only reads analog.
        self._dpad_analog_row = Adw.SwitchRow(
            title=self.t("input.dpad_analog.title"),
            subtitle=self.t("input.dpad_analog.subtitle"),
        )
        self._dpad_analog_guard = False
        self._sync_dpad_analog_row()
        self._dpad_analog_row.connect("notify::active", self._on_dpad_analog_changed)
        controller_group.add(self._dpad_analog_row)
        page.add(controller_group)

        # Stick and feedback tuning (issues #154, #155). Global rather than
        # per console: a worn stick drifts the same on every system, and
        # vibration strength belongs to the pad -- making these per console
        # would mean setting the deadzone thirty-one times.
        tuning_group = Adw.PreferencesGroup(
            title=self.t("prefs.group.input_tuning"),
            description=self.t("prefs.group.input_tuning.description"),
        )
        self._tuning_guard = True
        self._tuning_rows = {}
        for name, digits, step in (
            ("analog_deadzone", 2, 0.05),
            ("analog_sensitivity", 2, 0.05),
            ("axis_threshold", 2, 0.05),
        ):
            low, high = INPUT_TUNING[name][3], INPUT_TUNING[name][4]
            row = Adw.SpinRow.new_with_range(low, high, step)
            row.set_digits(digits)
            row.set_title(self.t(f"input.tuning.{name}"))
            row.set_subtitle(self.t(f"input.tuning.{name}.subtitle"))
            row.set_value(self.config.get_input_tuning_value(name))
            row.connect("notify::value", self._on_tuning_changed, name)
            tuning_group.add(row)
            self._tuning_rows[name] = row

        rumble = Adw.SpinRow.new_with_range(0, 100, 5)
        rumble.set_title(self.t("input.tuning.rumble_gain"))
        rumble.set_subtitle(self.t("input.tuning.rumble_gain.subtitle"))
        rumble.set_value(self.config.get_input_tuning_value("rumble_gain"))
        rumble.connect("notify::value", self._on_tuning_changed, "rumble_gain")
        tuning_group.add(rumble)
        self._tuning_rows["rumble_gain"] = rumble

        self._poll_row = Adw.ComboRow(
            title=self.t("input.tuning.poll_type_behavior"),
            subtitle=self.t("input.tuning.poll_type_behavior.subtitle"),
        )
        self._poll_row.set_model(
            Gtk.StringList.new([self.t(f"input.tuning.poll.{i}") for i in range(3)])
        )
        self._poll_row.set_selected(self.config.get_input_tuning_value("poll_type_behavior"))
        self._poll_row.connect("notify::selected", self._on_poll_type_changed)
        tuning_group.add(self._poll_row)

        self._focus_row = Adw.ComboRow(
            title=self.t("input.tuning.auto_game_focus"),
            subtitle=self.t("input.tuning.auto_game_focus.subtitle"),
        )
        self._focus_row.set_model(
            Gtk.StringList.new([self.t(f"input.tuning.focus.{i}") for i in range(3)])
        )
        self._focus_row.set_selected(self.config.get_input_tuning_value("auto_game_focus"))
        self._focus_row.connect("notify::selected", self._on_auto_focus_changed)
        tuning_group.add(self._focus_row)

        self._descriptor_row = Adw.SwitchRow(
            title=self.t("input.tuning.descriptor_label_show"),
            subtitle=self.t("input.tuning.descriptor_label_show.subtitle"),
        )
        self._descriptor_row.set_active(
            self.config.get_input_tuning_value("descriptor_label_show")
        )
        self._descriptor_row.connect("notify::active", self._on_descriptor_changed)
        tuning_group.add(self._descriptor_row)
        self._tuning_guard = False
        page.add(tuning_group)

        # Turbo timing (issue #72): tuning knobs; the modifier button itself is
        # a normal binding row ("Turbo") in the mapping list below.
        turbo_group = Adw.PreferencesGroup(
            title=self.t("prefs.group.turbo"),
            description=self.t("prefs.turbo.description"),
        )
        self._turbo_guard = False
        self._turbo_period_row = Adw.SpinRow.new_with_range(*TURBO_PERIOD_RANGE, 1)
        self._turbo_period_row.set_title(self.t("input.turbo.period"))
        self._turbo_period_row.set_subtitle(self.t("input.turbo.period.subtitle"))
        self._turbo_period_row.connect("notify::value", self._on_turbo_changed)
        turbo_group.add(self._turbo_period_row)

        self._turbo_duty_row = Adw.SpinRow.new_with_range(*TURBO_DUTY_RANGE, 1)
        self._turbo_duty_row.set_title(self.t("input.turbo.duty"))
        self._turbo_duty_row.set_subtitle(self.t("input.turbo.duty.subtitle"))
        self._turbo_duty_row.connect("notify::value", self._on_turbo_changed)
        turbo_group.add(self._turbo_duty_row)

        self._turbo_mode_ids = list(TURBO_MODES)
        self._turbo_mode_row = Adw.ComboRow(title=self.t("input.turbo.mode"))
        self._turbo_mode_row.set_model(
            Gtk.StringList.new(
                [self.t(f"input.turbo.mode.{mode}") for mode in self._turbo_mode_ids]
            )
        )
        self._turbo_mode_row.connect("notify::selected", self._on_turbo_changed)
        turbo_group.add(self._turbo_mode_row)
        self._sync_turbo_rows()
        page.add(turbo_group)

        # Two groups: the controls a game reads (d-pad, face buttons, start…)
        # and the frontend hotkeys (save/load state, volume, fullscreen…).
        # They are bound the same way but answer different questions, and
        # RetroArch itself treats the hotkeys as global rather than per-port.
        self._bindings_group = Adw.PreferencesGroup(title=self.t("prefs.group.bindings.game"))
        self._system_bindings_group = Adw.PreferencesGroup(
            title=self.t("prefs.group.bindings.system"),
            description=self.t("prefs.group.bindings.system.description"),
        )
        actions_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._map_all_btn = Gtk.Button(label=self.t("input.map_all"))
        self._map_all_btn.add_css_class("flat")
        self._map_all_btn.connect("clicked", lambda _b: self._start_map_all())
        actions_box.append(self._map_all_btn)
        reset_btn = Gtk.Button(label=self.t("input.reset"))
        reset_btn.add_css_class("flat")
        reset_btn.connect("clicked", lambda _b: self._reset_defaults())
        actions_box.append(reset_btn)
        save_btn = Gtk.Button(label=self.t("input.save"))
        save_btn.add_css_class("suggested-action")
        save_btn.connect("clicked", lambda _b: self._save_input())
        actions_box.append(save_btn)
        self._bindings_group.set_header_suffix(actions_box)

        # The console's controller, drawn: click a button on it to remap it
        # (issue 815). Right above the list, so Save is next to it; hidden
        # for a console with no drawing.
        self._drawing_group = Adw.PreferencesGroup(
            title=self.t("prefs.group.controller_drawing"),
            description=self.t("prefs.group.controller_drawing.description"),
        )
        # The card is the controller: the drawing fills it edge to edge and
        # paints the console's body beside the art, so nothing of the theme's
        # own card colour is left around it. The caption sits under the card,
        # on the page, where its colours do not depend on the body's.
        self._drawing_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._drawing_card.add_css_class("card")
        self._drawing_card.add_css_class("controller-drawing-card")
        self._drawing_card.set_overflow(Gtk.Overflow.HIDDEN)
        self._drawing_group.add(self._drawing_card)
        self._drawing_caption = Gtk.Label()
        self._drawing_caption.add_css_class("dim-label")
        self._drawing_caption.add_css_class("controller-drawing-caption")
        self._drawing_caption.set_wrap(True)
        self._drawing_caption.set_justify(Gtk.Justification.CENTER)
        self._drawing_group.add(self._drawing_caption)
        page.add(self._drawing_group)

        page.add(self._bindings_group)
        page.add(self._system_bindings_group)

        self._refresh_bindings()
        self._sync_relaunch_banner()
        return page

    def _sync_relaunch_banner(self):
        """Show the banner only while there is a game to relaunch."""
        banner = getattr(self, "_relaunch_banner", None)
        if banner is None:
            return
        banner.set_revealed(self.win.runtime_manager.is_running())

    def _on_relaunch_clicked(self, _banner):
        # State-preserving apply, same as Save uses -- the button exists for
        # the rows that persist as they change and so never pass through
        # _save_input (issue #129).
        self.win.apply_input_changes_to_running_game()
        # The game is briefly gone and then back, so the banner is left up
        # rather than flickering; this re-checks once the dust settles, which
        # is also what takes it down if the relaunch failed.
        GLib.timeout_add_seconds(5, self._sync_relaunch_banner_once)

    def _sync_relaunch_banner_once(self):
        self._sync_relaunch_banner()
        return False

    def _current_console(self):
        idx = self._console_combo.get_selected()
        if idx < 0 or idx >= len(self._console_ids):
            return self._console_ids[0]
        return self._console_ids[idx]

    def _current_device(self):
        idx = self._device_combo.get_selected()
        if idx < 0 or idx >= len(self._device_ids):
            return "keyboard"
        return self._device_ids[idx]

    def _sync_turbo_rows(self):
        settings = self.config.input_profiles.get_turbo_settings(self._current_console())
        self._turbo_guard = True
        self._turbo_period_row.set_value(settings["period"])
        self._turbo_duty_row.set_value(settings["duty_cycle"])
        self._turbo_mode_row.set_selected(self._turbo_mode_ids.index(settings["mode"]))
        self._turbo_guard = False

    def _on_turbo_changed(self, *_a):
        if self._turbo_guard:
            return
        self.config.input_profiles.set_turbo_settings(
            self._current_console(),
            {
                "period": int(self._turbo_period_row.get_value()),
                "duty_cycle": int(self._turbo_duty_row.get_value()),
                "mode": self._turbo_mode_ids[self._turbo_mode_row.get_selected()],
            },
        )

    def _sync_dpad_analog_row(self):
        console = self._current_console()
        # Only where the core reads a stick at all -- elsewhere there is
        # nothing for the D-pad to stand in for.
        has_stick = "l_up" in get_actions_for_console(console)
        self._dpad_analog_row.set_visible(has_stick)
        if not has_stick:
            return
        self._dpad_analog_guard = True
        self._dpad_analog_row.set_active(
            self.config.input_profiles.get_dpad_drives_analog(console)
        )
        self._dpad_analog_guard = False

    def _on_dpad_analog_changed(self, *_a):
        if self._dpad_analog_guard:
            return
        self.config.input_profiles.set_dpad_drives_analog(
            self._current_console(), self._dpad_analog_row.get_active()
        )

    def _on_tuning_changed(self, row, _param, name):
        if self._tuning_guard:
            return
        self.config.set_input_tuning_value(name, row.get_value())

    def _on_poll_type_changed(self, *_a):
        if self._tuning_guard:
            return
        self.config.set_input_tuning_value(
            "poll_type_behavior", self._poll_row.get_selected()
        )

    def _on_auto_focus_changed(self, *_a):
        if self._tuning_guard:
            return
        self.config.set_input_tuning_value(
            "auto_game_focus", self._focus_row.get_selected()
        )

    def _on_descriptor_changed(self, *_a):
        if self._tuning_guard:
            return
        self.config.set_input_tuning_value(
            "descriptor_label_show", self._descriptor_row.get_active()
        )

    def _sync_controller_type_row(self):
        console = self._current_console()
        types = controller_types_for(console)
        self._controller_type_row.set_visible(bool(types))
        if not types:
            self._controller_type_ids = []
            return
        # None first: "whatever the core boots with", which is the default and
        # the only honest option for a core we have not verified -- or, for
        # the Wii, "Automatic", the controller each game plays with.
        default_key, subtitle_key = controller_type_text_keys(console)
        self._controller_type_ids = [None] + [ident for ident, _label in types]
        labels = [self.t(default_key)] + [
            label for _ident, label in types
        ]
        self._controller_type_row.set_subtitle(self.t(subtitle_key))
        self._controller_type_guard = True
        self._controller_type_row.set_model(Gtk.StringList.new(labels))
        current = self.config.input_profiles.get_controller_type(console)
        self._controller_type_row.set_selected(
            self._controller_type_ids.index(current)
            if current in self._controller_type_ids
            else 0
        )
        self._controller_type_guard = False

    def _on_controller_type_changed(self, *_a):
        if self._controller_type_guard:
            return
        index = self._controller_type_row.get_selected()
        if index < 0 or index >= len(self._controller_type_ids):
            return
        console = self._current_console()
        self.config.input_profiles.set_controller_type(console, self._controller_type_ids[index])
        # The Wii draws the controller just picked (issue 1576).
        self._rebuild_drawing(console)

    def _sync_analog_dpad_row(self):
        mode = self.config.input_profiles.get_analog_dpad_mode(self._current_console())
        self._analog_dpad_guard = True
        self._analog_dpad_row.set_selected(self._analog_dpad_ids.index(mode))
        self._analog_dpad_guard = False

    def _on_analog_dpad_changed(self, *_a):
        if self._analog_dpad_guard:
            return
        mode = self._analog_dpad_ids[self._analog_dpad_row.get_selected()]
        self.config.input_profiles.set_analog_dpad_mode(self._current_console(), mode)

    def _on_console_changed(self, *_a):
        self._cancel_capture()
        self._sync_controller_type_row()
        self._sync_analog_dpad_row()
        self._sync_dpad_analog_row()
        self._sync_turbo_rows()
        self._refresh_bindings()

    def _on_device_changed(self, *_a):
        self._cancel_capture()
        self._refresh_bindings()

    def _input_action_label(self, action):
        return self.t(action_label_key(self._current_console(), action))

    def _input_action_subtitle(self, action):
        """Extra explanation for rows whose title cannot carry it.

        Only ``enable_hotkey`` needs one today: it reads as one more row among
        the System Hotkeys while actually gating every one of them (#124).
        """
        if action == "enable_hotkey":
            return self.t("input.action.enable_hotkey.subtitle")
        return None

    def _binding_display(self, value):
        if not value:
            return self.t("input.binding.empty")
        if self._current_device() == "keyboard":
            return value
        # Gamepad bindings are stored as RetroArch tokens ("3", "+2", "h0up");
        # show something a human can recognise while keeping the token.
        kind, detail = describe_token(value)
        if kind == "button":
            return self.t("input.binding.button", index=detail)
        if kind == "axis":
            return self.t("input.binding.axis", axis=detail)
        if kind == "hat":
            arrows = {"up": "↑", "down": "↓", "left": "←", "right": "→"}
            return self.t("input.binding.hat", direction=arrows.get(detail, detail))
        return value

    def _group_for_action(self, action):
        """Frontend hotkeys go to the System group, controls to the Game one."""
        if action in GLOBAL_HOTKEY_ACTIONS:
            return self._system_bindings_group
        return self._bindings_group

    def _set_capture_prompt(self, prompt, action=None):
        """Show "press a key…" on the group holding the row being captured.

        ``prompt=None`` restores both groups to their resting descriptions --
        the System group keeps a standing one explaining what it is for.
        """
        system_default = self.t("prefs.group.bindings.system.description")
        if self._drawing_group is not None:
            on_drawing = (
                prompt is not None and self._drawing is not None and action in self._drawing.buttons
            )
            self._drawing_group.set_description(
                prompt if on_drawing else self.t("prefs.group.controller_drawing.description")
            )
        if prompt is None or action is None:
            self._bindings_group.set_description(None)
            self._system_bindings_group.set_description(system_default)
            return
        if action in GLOBAL_HOTKEY_ACTIONS:
            self._bindings_group.set_description(None)
            self._system_bindings_group.set_description(prompt)
        else:
            self._bindings_group.set_description(prompt)
            self._system_bindings_group.set_description(system_default)

    def _refresh_bindings(self):
        for action, row in list(self._input_rows.items()):
            self._group_for_action(action).remove(row)
        self._input_rows = {}
        self._input_buttons = {}

        console_id = self._current_console()
        device_id = self._current_device()
        profile = self.config.get_input_profile(console_id)
        if device_id not in profile.get("devices", {}):
            device_id = "keyboard"
            self._device_combo.set_selected(0)
        device = profile.get("devices", {}).get(device_id, {})
        bindings = device.get("bindings", {})
        visible_actions = get_actions_for_console(console_id)
        if device_id in EXTRA_PORT_DEVICE_IDS:
            # RetroArch hotkeys are global, so ports 2-4 only map gameplay.
            visible_actions = [a for a in visible_actions if a not in GLOBAL_HOTKEY_ACTIONS]

        self._loaded_profile = profile
        self._visible_actions = list(visible_actions)
        # Map-all never demands the optional actions (turbo): forcing a user
        # through binding a modifier they may not want defeats the flow.
        self._capture.load(
            {
                action: str(bindings.get(action, "")).strip().lower()
                for action in visible_actions
            },
            [action for action in visible_actions if action not in OPTIONAL_ACTIONS],
        )
        is_extra_port = device_id in EXTRA_PORT_DEVICE_IDS
        self._port_enabled_switch.set_visible(is_extra_port)
        if is_extra_port:
            self._port_enabled_switch.set_active(bool(device.get("enabled", False)))
        self._map_all_btn.set_sensitive(True)
        self._set_capture_prompt(None)
        # Ports 2-4 map no hotkeys at all (they are global), so the whole
        # System group goes away rather than standing there empty.
        self._system_bindings_group.set_visible(
            any(action in GLOBAL_HOTKEY_ACTIONS for action in visible_actions)
        )

        for action in visible_actions:
            row = Adw.ActionRow(title=self._input_action_label(action))
            subtitle = self._input_action_subtitle(action)
            if subtitle:
                row.set_subtitle(subtitle)
            button = Gtk.Button(label=self._binding_display(self._capture.binding_for(action)))
            button.set_valign(Gtk.Align.CENTER)
            button.set_size_request(150, -1)
            button.connect("clicked", self._on_binding_clicked, action)
            row.add_suffix(button)
            row.set_activatable_widget(button)
            self._group_for_action(action).add(row)
            self._input_rows[action] = row
            self._input_buttons[action] = button

        # Another console or another device. The keys seen so far belonged to
        # the rows left behind; the pad reader moves only if the port did, and
        # what it holds lights the new drawing by the new bindings.
        self._held_keys.clear()
        self._rebuild_drawing(console_id)
        self._sync_held_reader()

    # -- the controller drawing (issue 815) ---------------------------------
    def _drawing_controller_type(self, console_id):
        """The controller type the console's drawing depends on: on the Wii, the
        chosen controller (issue 1576); elsewhere None, without reading the profile."""
        if not drawing_varies(console_id):
            return None
        return self.config.input_profiles.get_controller_type(console_id)

    def _drawing_folder(self, console_id):
        """Which drawing the console shows."""
        return drawing_folder(console_id, self._drawing_controller_type(console_id))

    def _controller_layout(self, console_id):
        """The console's drawing, read once per dialog (None: it has none)."""
        controller_type = self._drawing_controller_type(console_id)
        folder = drawing_folder(console_id, controller_type)
        if folder not in self._controller_layouts:
            self._controller_layouts[folder] = layout_for(console_id, controller_type=controller_type)
        return self._controller_layouts[folder]

    def _rebuild_drawing(self, console_id):
        """Put the console's drawing on the page, or hide the group.

        Only a console change, or on the Wii another controller, builds a new
        drawing; a device change keeps it and refreshes what each target says
        and whether it can be used.
        """
        folder = self._drawing_folder(console_id)
        if self._drawing is None or self._drawing_console != console_id or self._drawing_shown != folder:
            if self._drawing is not None:
                self._drawing_card.remove(self._drawing)
                # Unparent its targets now: by the time it is finalized its
                # Python side, which does that in do_dispose, is gone.
                self._drawing.run_dispose()
                self._drawing = None
            self._drawing_highlight = None
            self._drawing_console = console_id
            self._drawing_shown = folder
            layout = self._controller_layout(console_id)
            self._drawing_group.set_visible(layout is not None)
            if layout is None:
                self._sync_drawing_caption()
                return
            self._drawing = ControllerDrawing(
                layout,
                on_activate=self._on_drawing_activated,
                on_highlight=self._on_drawing_highlight,
                not_remappable_text=self.t("input.drawing.not_remappable"),
            )
            self._drawing.update_property(
                [Gtk.AccessibleProperty.LABEL],
                [self.t("input.drawing.accessible_name", console=get_system_display_name(console_id))],
            )
            self._drawing_card.append(self._drawing)
        self._sync_drawing()

    def _drawing_target_text(self, action, binding_text=None):
        if binding_text is None:
            binding_text = self._binding_display(self._capture.binding_for(action))
        return self.t(
            "input.drawing.target", action=self._input_action_label(action), binding=binding_text
        )

    def _sync_drawing(self):
        """Bring every target in line with the bindings and the capture."""
        drawing = self._drawing
        if drawing is None:
            return
        for action in drawing.buttons:
            # An action the device does not map (the hotkeys on ports 2-4)
            # is drawn but, like a control with no action, not remappable.
            if action in self._input_buttons:
                drawing.set_action_state(action, self._drawing_target_text(action), True)
            else:
                drawing.set_action_state(action, self.t("input.drawing.not_remappable"), False)
        drawing.set_current(self._capture.active_action if self._capture.capturing else None)
        self._sync_lit()
        self._sync_drawing_caption()

    # -- lighting what is pressed (issue 816) --------------------------------
    def _lit_bindings(self):
        """The bindings on screen, action -> token, as the held tokens are spelled."""
        keyboard = self._current_device() == "keyboard"
        bindings = {}
        for action in self._input_buttons:
            value = self._capture.binding_for(action)
            bindings[action] = key_token(value) if keyboard else value
        return bindings

    def _sync_lit(self):
        """Light the button being captured, or else the ones whose input is held."""
        drawing = self._drawing
        if drawing is None:
            return
        if self._capture.capturing:
            drawing.set_lit({self._capture.active_action})
            return
        held = self._held_keys.tokens if self._current_device() == "keyboard" else self._held_pad
        drawing.set_lit(lit_actions(self._lit_bindings(), held))

    def _input_page_is_live(self):
        """The input page is on screen, in a dialog the user is in.

        Shown, on the input page, and in a window that has the focus: a pad
        pressed while another application is in front is none of this
        dialog's business.
        """
        if not self.get_mapped() or self.get_visible_page() is not self._pages.get("input"):
            return False
        root = self._active_root
        return root is None or root.is_active()

    def _lights_keys(self):
        # The page first: until it is shown, the input page may not be built.
        return (
            self.get_visible_page() is self._pages.get("input")
            and self._current_device() == "keyboard"
        )

    def _is_typing(self):
        """The keyboard focus is in a text field: the keys are text, not buttons."""
        return isinstance(self.get_focus(), Gtk.Editable)

    def _lights_a_drawn_button(self, key_name):
        """Would this key, held alone, light a button of the drawing?"""
        drawing = self._drawing
        if drawing is None:
            return False
        lit = lit_actions(self._lit_bindings(), {key_token(key_name)})
        return any(action in drawing.buttons for action in lit)

    @staticmethod
    def _types_a_character(keyval, state):
        """Is this the kind of key press the dialog's type-to-search would take?

        A printable character with no Ctrl, Alt or Super held. Space is left
        out: it activates the focused button, and that has to keep working.
        """
        if state & (
            Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK | Gdk.ModifierType.SUPER_MASK
        ):
            return False
        return Gdk.keyval_to_unicode(keyval) > 0x20 and Gdk.keyval_to_unicode(keyval) != 0x7F

    def _light_key(self, keyval, keycode, state):
        """A key went down with nothing being captured: light what it is bound to.

        Answers whether the key is taken from the dialog. Almost never: an
        arrow still moves the focus and Enter still activates, lit or not. The
        exception is a key that both lights a drawn button and types a
        character. Left alone, it would start the dialog's type-to-search,
        which takes the page away from under the button it just lit; so here,
        on the input page with the keyboard as the device, that key shows its
        button instead. Its autorepeat is the same press over again and gets
        the same answer. With the focus in a text field (the search itself,
        once it is open) nothing is lit and nothing is taken: that is typing.
        """
        if not self._lights_keys() or self._is_typing():
            return False
        key_name = Gdk.keyval_name(keyval)
        if self._held_keys.press(keycode, key_name):
            self._sync_lit()
        return self._types_a_character(keyval, state) and self._lights_a_drawn_button(key_name)

    def _forget_held_keys(self):
        if self._held_keys.clear():
            self._sync_lit()

    def _on_key_released(self, _controller, _keyval, keycode, _state):
        if self._held_keys.release(keycode):
            self._sync_lit()

    def _on_mapped(self):
        # The window the dialog is shown in: the pad stops being read while
        # another window has the focus.
        root = self.get_root()
        if isinstance(root, Gtk.Window):
            self._active_root = root
            self._active_handler = root.connect(
                "notify::is-active", lambda *_a: self._sync_held_reader()
            )
        self._sync_held_reader()
        if not self._background_source and len(self._built) < len(PAGES):
            self._background_source = GLib.timeout_add(
                BACKGROUND_BUILD_DELAY_MS, self._start_background_build
            )

    def _on_unmapped(self):
        self._stop_background_build()
        if self._active_root is not None:
            self._active_root.disconnect(self._active_handler)
            self._active_root = None
            self._active_handler = 0
        self._forget_held_keys()
        self._stop_held_reader()

    def _sync_held_reader(self):
        """Read the pad for the drawing exactly while that is called for.

        Wanted while the input page is live, a pad is the device being edited
        and no capture owns it; stopped the moment any of that ends, so no
        reader outlives the page, the dialog or the device it was started for.
        It only reads: UI navigation keeps the pad.
        """
        wanted = (
            self._drawing is not None
            and self._current_device() != "keyboard"
            and not self._capture.capturing
            and self._input_page_is_live()
        )
        port = player_for_device(self._current_device()) if wanted else None
        if self._held_reader is not None and port != self._held_reader_port:
            self._stop_held_reader()
        if not wanted or self._held_reader is not None:
            return
        device, error_key = self._device_for_port(port)
        if error_key:
            return  # no pad on that port: nothing to light, and nothing to say
        self._held_reader_port = port
        reader = make_held_reader(
            on_change=lambda tokens: GLib.idle_add(self._on_pad_held, reader, tokens),
            device=device,
        )
        self._held_reader = reader
        reader.start()

    def _stop_held_reader(self):
        reader = self._held_reader
        self._held_reader = None
        self._held_reader_port = None
        if reader is not None:
            # Not waited for: its thread ends on its own within a poll, and a
            # join here would stall the click that starts a capture.
            reader.stop(join_timeout=0)
        if self._held_pad:
            self._held_pad = frozenset()
            self._sync_lit()

    def _on_pad_held(self, reader, tokens):
        # From the reader's thread through the main loop: by now that reader
        # may have been stopped, and what it saw is stale.
        if reader is self._held_reader:
            self._held_pad = frozenset(tokens)
            self._sync_lit()
        return False

    def _sync_drawing_caption(self):
        """The line under the drawing: the capture, else the hovered or focused target."""
        caption = self._drawing_caption
        drawing = self._drawing
        action = self._capture.active_action if self._capture.capturing else None
        if drawing is not None and action in drawing.buttons:
            waiting_key = (
                "input.capture.waiting" if self._current_device() == "keyboard"
                else "input.capture.waiting_gamepad"
            )
            caption.set_text(self._drawing_target_text(action, self.t(waiting_key)))
            # dim-label would fade the accent to half strength.
            caption.remove_css_class("dim-label")
            caption.add_css_class("accent")
            return
        caption.remove_css_class("accent")
        caption.add_css_class("dim-label")
        highlight = self._drawing_highlight
        if drawing is not None and highlight in self._input_buttons:
            caption.set_text(self._drawing_target_text(highlight))
        else:
            caption.set_text("")

    def _on_drawing_highlight(self, action):
        self._drawing_highlight = action
        self._sync_drawing_caption()

    def _on_drawing_activated(self, action):
        # The row's own path: same prompt, exclusivity, reader and commit.
        self._start_capture(action, sequence_mode=False)

    def _set_active_row(self, action=None):
        for row_action, row in self._input_rows.items():
            if row_action == action:
                row.add_css_class("input-mapping-current")
            else:
                row.remove_css_class("input-mapping-current")

    def _on_binding_clicked(self, _button, action):
        self._start_capture(action, sequence_mode=False)

    def _start_capture(self, action, sequence_mode):
        if action not in self._input_buttons:
            return
        self._stop_gamepad_reader()
        # Take the controller away from UI navigation for the duration: the
        # very buttons being mapped (B, A, the D-pad) are also the ones that
        # drive the interface, and they would close this dialog mid-capture.
        self._set_exclusive_input(True)
        self._capture.start(action, sequence_mode)
        # The capture owns the input from here: nothing held is lit, and the
        # pad is the capture reader's alone.
        self._held_keys.clear()
        self._stop_held_reader()
        self._set_active_row(action)

        is_gamepad = self._current_device() != "keyboard"
        waiting_key = "input.capture.waiting_gamepad" if is_gamepad else "input.capture.waiting"
        prompt_key = (
            "input.capture.waiting_for_gamepad" if is_gamepad else "input.capture.waiting_for"
        )
        self._input_buttons[action].set_label(self.t(waiting_key))
        prompt = self.t(prompt_key, action=self._input_action_label(action))
        if is_gamepad:
            prompt = f"{prompt} — {self.t('input.capture.cancel_hint')}"
        self._set_capture_prompt(prompt, action)
        self._sync_drawing()

        if is_gamepad:
            self._start_gamepad_reader()

    # -- gamepad reader plumbing ------------------------------------------
    def _device_for_port(self, port):
        """Pick the physical pad to listen on for RetroArch port ``port``.

        Pads are taken in the backend's own enumeration order -- the
        /dev/input/event* order under evdev, the SDL device-index order under
        SDL2 -- which is the order the matching RetroArch joypad driver
        assigns ports in, so port N listens on the Nth pad.
        Returns ``(device, error_key)``; ``device=None`` with no error means
        "let the reader choose", which only happens for port 1.
        """
        if port <= 1:
            return None, None
        gamepads = list_gamepads()
        if len(gamepads) < port:
            return None, "input.capture.port_unavailable"
        return gamepads[port - 1], None

    def _start_gamepad_reader(self):
        port = player_for_device(self._current_device())
        device, error_key = self._device_for_port(port)
        if error_key:
            self._cancel_capture()
            self._toast(self.t(error_key, port=port), timeout=6)
            return
        self._gamepad_reader = make_capture_reader(
            on_token=lambda token: GLib.idle_add(self._on_gamepad_token, token),
            on_error=lambda reason: GLib.idle_add(self._on_gamepad_error, reason),
            device=device,
        )
        self._gamepad_reader.start()

    def _stop_gamepad_reader(self):
        reader = self._gamepad_reader
        self._gamepad_reader = None
        if reader is not None:
            reader.stop()

    def _on_gamepad_token(self, token):
        # The reader runs on its own thread; capture may have been cancelled
        # between the press and this idle callback.
        if not self._capture.capturing or self._current_device() == "keyboard":
            return False
        self._gamepad_reader = None
        self._commit_capture(token)
        return False

    def _on_gamepad_error(self, reason):
        if not self._capture.capturing:
            return False
        self._gamepad_reader = None
        self._cancel_capture()
        key = GAMEPAD_ERROR_KEYS.get(reason, "input.capture.no_gamepad")
        self._toast(self.t(key), timeout=6)
        return False

    def _set_exclusive_input(self, active):
        """Toggle the window's exclusive-capture mode, if there is a window.

        Guarded with getattr so the dialog keeps working against a stub window
        in tests and against any caller that predates the flag.
        """
        setter = getattr(self.win, "set_input_capture_active", None)
        if setter is not None:
            setter(active)

    def _cancel_capture(self, show_toast=False):
        self._stop_gamepad_reader()
        self._set_exclusive_input(False)
        cancelled = self._capture.cancel()
        if cancelled.action in self._input_buttons:
            self._input_buttons[cancelled.action].set_label(
                self._binding_display(self._capture.binding_for(cancelled.action))
            )
        self._set_active_row(None)
        if hasattr(self, "_bindings_group"):
            self._set_capture_prompt(None)
        self._sync_drawing()
        self._sync_held_reader()
        if show_toast and cancelled.was_sequence:
            self._toast(self.t("input.capture.cancelled"))

    def _start_map_all(self):
        self._cancel_capture()
        first = self._capture.begin_sequence()
        if first is None:
            return
        self._start_capture(first, sequence_mode=True)

    def _set_binding(self, action, value):
        """Store a binding through the session, then render what it did."""
        released = self._capture.set_binding(action, value)
        self._render_binding(action, released)
        return released

    def _render_binding(self, action, released):
        """Repaint the rows a stored binding touched, and say what it took."""
        for other_action in released:
            if other_action in self._input_buttons:
                self._input_buttons[other_action].set_label(self._binding_display(""))
        value = self._capture.binding_for(action)
        if action in self._input_buttons:
            self._input_buttons[action].set_label(self._binding_display(value))
        self._sync_drawing()
        # Say what was taken away. The row going blank on its own read as a
        # glitch, and the value came back on the next visit anyway; now it
        # really is released, so the message is the whole story. Not during
        # map-all: one toast per button is noise, not information.
        if released and not self._capture.sequence_mode:
            self._toast(
                self.t(
                    "toast.input_released",
                    binding=self._binding_display(value),
                    actions=", ".join(
                        self._input_action_label(other) for other in released
                    ),
                )
            )

    @staticmethod
    def _normalize_key(keyval):
        """A captured key, as the token RetroArch will resolve.

        GTK and RetroArch are different vocabularies -- ``=`` is ``equal`` to
        one and ``equals`` to the other -- and a token RetroArch cannot resolve
        produces a binding that reads as bound here and never fires (#144).
        """
        key_name = Gdk.keyval_name(keyval)
        if not key_name:
            return ""
        return retroarch_key_token(key_name.lower())

    def _commit_capture(self, value):
        """Store a captured binding and advance the sequence, if any.

        Shared by keyboard and gamepad capture.
        """
        outcome = self._capture.commit(value)
        if outcome is None:
            return
        self._render_binding(outcome.action, outcome.released)
        if outcome.next_action is not None:
            self._start_capture(outcome.next_action, sequence_mode=True)
            return
        self._cancel_capture()
        if outcome.finished:
            self._toast(self.t("input.capture.completed"))

    def _on_key_pressed(self, _controller, keyval, keycode, state):
        if not self._capture.capturing:
            return self._light_key(keyval, keycode, state)
        key_name = self._normalize_key(keyval)
        action = self._capture.active_action

        # Escape always aborts, for both device types.
        if key_name == "escape":
            if self._capture.sequence_mode:
                self._cancel_capture(show_toast=True)
            else:
                self._set_binding(action, "")
                self._cancel_capture()
            return True

        # While capturing a gamepad binding, swallow other keys so a stray
        # keystroke cannot be stored as a controller token.
        if self._current_device() != "keyboard":
            return True

        if not key_name:
            return True
        self._commit_capture(key_name)
        return True

    def _save_input(self):
        console_id = self._current_console()
        device_id = self._current_device()
        # Read the profile back rather than trusting the snapshot taken when
        # the bindings were last refreshed. The analog-stick and turbo rows
        # write straight to disk as they change, so saving a binding from a
        # stale snapshot silently reverted whichever of them was touched
        # first -- change the stick row, press Save, lose the choice (#126).
        profile = self.config.get_input_profile(console_id)
        devices = profile.setdefault("devices", {})
        device = devices.setdefault(
            device_id,
            {"type": device_type_for(device_id), "bindings": {}},
        )
        valid_actions = get_actions_for_console(console_id)
        existing = device.get("bindings") or {}
        device["bindings"] = {
            a: self._capture.bindings.get(a, existing.get(a, "")) for a in valid_actions
        }
        if device_id in EXTRA_PORT_DEVICE_IDS:
            # Ports 2-4 are opt-in and never take over player 1.
            device["enabled"] = self._port_enabled_switch.get_active()
        else:
            profile["active_device"] = device_id
        self.config.save_input_profile(console_id, profile)
        # Read the rows back from what was actually stored. The buffer is what
        # the user asked for; the profile is what the store kept, and the two
        # used to be allowed to disagree silently until the dialog was
        # reopened (issue #281).
        self._refresh_bindings()
        self._toast(self.t("toast.input_saved", console=console_id))
        # A remap saved mid-game reaches the running game through the
        # state-carrying relaunch (#129) -- but only when the profile being
        # edited is the running console's; saving the SNES bindings must not
        # restart a Game Boy session that never reads them.
        self._apply_to_running_game_if_relevant(console_id)
        # A game may have started (or ended) since the page was built.
        self._sync_relaunch_banner()

    def _reset_defaults(self):
        console_id = self._current_console()
        profile = self.config.reset_input_profile(console_id)
        self._loaded_profile = profile
        self._cancel_capture()
        self._refresh_bindings()
        self._toast(self.t("toast.input_reset", console=console_id))
        # A reset writes the profile just like Save does (#129).
        self._apply_to_running_game_if_relevant(console_id)

    def _apply_to_running_game_if_relevant(self, console_id):
        """Push a just-written profile into the running game, if it uses it."""
        manager = self.win.runtime_manager
        if not manager.is_running():
            return
        active = (manager.active_rom or {}).get("console")
        if active and resolve_system_id(active) == resolve_system_id(console_id):
            self.win.apply_input_changes_to_running_game()

    # ----- Video / Shaders page ------------------------------------------
    def _build_video_page(self):
        page = self._pages["video"]

        # Windowed or fullscreen, for every game (issue #505). Read at each
        # launch, like the bar below.
        launch_mode = Adw.PreferencesGroup(title=self.t("prefs.group.launch_mode"))
        self._start_fullscreen_row = Adw.SwitchRow(
            title=self.t("settings.launch_mode.fullscreen.title"),
            subtitle=self.t("settings.launch_mode.fullscreen.subtitle"),
        )
        self._start_fullscreen_row.set_active(
            self.config.get_ui_settings()["start_games_fullscreen"]
        )
        self._start_fullscreen_row.connect("notify::active", self._on_start_fullscreen_changed)
        launch_mode.add(self._start_fullscreen_row)
        # RetroArch's automatic save state, on exit and on the next launch
        # (issue 910). Off by default: it changes what Play does.
        self._auto_resume_row = Adw.SwitchRow(
            title=self.t("settings.launch_mode.resume.title"),
            subtitle=self.t("settings.launch_mode.resume.subtitle"),
        )
        self._auto_resume_row.set_active(self.config.get_auto_resume())
        self._auto_resume_row.connect("notify::active", self._on_auto_resume_changed)
        launch_mode.add(self._auto_resume_row)
        page.add(launch_mode)

        # The in-game bar RetroArch draws (issue #469). Read at each launch, so
        # a change reaches the next game, not the one already running.
        game_bar = Adw.PreferencesGroup(title=self.t("prefs.group.game_bar"))
        self._translucent_bar_row = Adw.SwitchRow(
            title=self.t("settings.game_bar.translucent.title"),
            subtitle=self.t("settings.game_bar.translucent.subtitle"),
        )
        self._translucent_bar_row.set_active(
            self.config.get_ui_settings()["translucent_game_bar"]
        )
        self._translucent_bar_row.connect("notify::active", self._on_translucent_bar_changed)
        game_bar.add(self._translucent_bar_row)
        page.add(game_bar)

        # The two per-console lists are long, so each lives on a subpage of
        # its own, reached from a row that sums it up (issue 1046). Built
        # here, once, and pushed when the row is activated.
        self._bezels_subpage = self._build_subpage(
            self.t("prefs.nav.bezels"), [self._build_bezels_group()]
        )
        self._shaders_subpage = self._build_subpage(
            self.t("prefs.nav.shaders"), self._build_shaders_groups()
        )
        per_console = Adw.PreferencesGroup(title=self.t("prefs.group.per_console"))
        self._bezels_nav_row = self._subpage_row(
            "prefs.nav.bezels", "video-display-symbolic", self._bezels_subpage
        )
        per_console.add(self._bezels_nav_row)
        self._shaders_nav_row = self._subpage_row(
            "prefs.nav.shaders", "applications-graphics-symbolic", self._shaders_subpage
        )
        per_console.add(self._shaders_nav_row)
        page.add(per_console)
        self._refresh_video_summaries()
        return page

    def _build_subpage(self, title, groups):
        """A subpage of the dialog: a header bar with a back button over
        ``groups``, laid out like any other preferences page."""
        content = Adw.PreferencesPage()
        for group in groups:
            content.add(group)
        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(Adw.HeaderBar())
        toolbar.set_content(content)
        return Adw.NavigationPage(title=title, child=toolbar)

    def _subpage_row(self, title_key, icon_name, subpage):
        row = Adw.ActionRow(title=self.t(title_key))
        row.set_activatable(True)
        row.add_prefix(Gtk.Image.new_from_icon_name(icon_name))
        row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        row.connect("activated", lambda _r: self._open_subpage(subpage))
        return row

    def _open_subpage(self, subpage):
        # A page still on the stack (a double activation, or the pop not yet
        # finished) cannot be pushed a second time.
        if subpage.get_parent() is None:
            self.push_subpage(subpage)

    def _bezel_summary(self):
        count = sum(
            1 for row in self._bezel_rows.values() if row._bezel_mode != bezels.NONE
        )
        if count == 0:
            return self.t("settings.bezels.summary.none")
        if count == 1:
            return self.t("settings.bezels.summary.one")
        return self.t("settings.bezels.summary.many", count=count)

    def _shader_summary(self):
        # One read of shaders.config, not one per console: this runs after
        # every row change.
        overrides = self.config.get_shader_settings().get("console_overrides") or {}
        count = sum(
            1
            for console_id in SYSTEM_IDS
            if overrides.get(console_id)
            and normalize_shader_id(overrides[console_id])
            != resolve_default_shader_id(console_id)
        )
        if count == 0:
            return self.t("settings.shaders.summary.default")
        if count == 1:
            return self.t("settings.shaders.summary.one")
        return self.t("settings.shaders.summary.many", count=count)

    def _refresh_video_summaries(self):
        # Called by every change below; the rows exist once the page is built.
        if getattr(self, "_shaders_nav_row", None) is None:
            return
        self._bezels_nav_row.set_subtitle(self._bezel_summary())
        self._shaders_nav_row.set_subtitle(self._shader_summary())

    def _build_shaders_groups(self):
        """The Shaders subpage: the options that act on the whole list, then
        one row per console."""
        options = Adw.PreferencesGroup()
        self._show_all_switch = Adw.SwitchRow(title=self.t("settings.shaders.show_all"))
        self._show_all_switch.set_active(
            self.config.get_shader_settings().get("show_all_shaders", False)
        )
        self._show_all_switch.connect("notify::active", self._on_show_all_toggled)
        options.add(self._show_all_switch)

        restore_row = Adw.ActionRow(title=self.t("settings.shaders.restore_defaults"))
        restore_row.set_activatable(True)
        restore_row.add_prefix(Gtk.Image.new_from_icon_name("edit-undo-symbolic"))
        restore_row.connect("activated", lambda _r: self._restore_shader_defaults())
        options.add(restore_row)
        self._restore_shaders_row = restore_row

        self._shaders_group = Adw.PreferencesGroup(title=self.t("prefs.group.shaders"))
        self._shader_rows = []
        self._rebuild_shader_rows()
        return [options, self._shaders_group]

    # ----- bezels (issue #507) ---------------------------------------------
    def _build_bezels_group(self):
        """One row per 4:3 console: no bezel, the built-in one, or an image.

        Read at each launch, like the bar above it. Only the consoles whose
        games are 4:3 are listed (``bezels.BEZEL_CONSOLES``).
        """
        group = Adw.PreferencesGroup(
            title=self.t("prefs.group.bezels"),
            description=self.t("settings.bezels.description"),
        )
        labels = [self.t("bezel.none"), self.t("bezel.simple"), self.t("bezel.custom")]
        self._bezel_rows = {}
        for console_id in SYSTEM_IDS:
            if console_id not in bezels.BEZEL_CONSOLES:
                continue
            row = Adw.ComboRow(
                title=f"{console_id} — {get_system_display_name(console_id)}"
            )
            row.add_prefix(console_icon(console_id))
            row.set_model(Gtk.StringList.new(labels))
            row.set_subtitle_lines(1)
            row._bezel_mode = self.config.get_bezel_for_console(console_id)
            row.set_selected(bezels.BEZEL_MODES.index(row._bezel_mode))
            button = Gtk.Button(icon_name="folder-open-symbolic")
            button.set_valign(Gtk.Align.CENTER)
            button.add_css_class("flat")
            button.set_tooltip_text(self.t("bezels.change_image"))
            button.update_property(
                [Gtk.AccessibleProperty.LABEL], [self.t("bezels.change_image")]
            )
            button.connect("clicked", lambda _b, c=console_id: self._choose_custom_bezel(c))
            row.add_suffix(button)
            row._bezel_button = button
            row.connect("notify::selected", self._on_bezel_changed, console_id)
            self._refresh_bezel_row(row, console_id)
            group.add(row)
            self._bezel_rows[console_id] = row
        footer = Gtk.Label(label=self.t("settings.bezels.footer"), wrap=True, xalign=0)
        footer.add_css_class("dim-label")
        footer.add_css_class("caption")
        footer.set_margin_top(12)
        group.add(footer)
        return group

    def _refresh_bezel_row(self, row, console_id):
        custom = row._bezel_mode == bezels.CUSTOM
        name = self.config.get_custom_bezel_name(console_id) if custom else None
        row.set_subtitle(name or "")
        row._bezel_button.set_visible(custom)

    def _revert_bezel_row(self, row):
        # Back to what is stored; the notify that follows sees no change.
        row.set_selected(bezels.BEZEL_MODES.index(row._bezel_mode))

    def _on_bezel_changed(self, row, _param, console_id):
        idx = row.get_selected()
        if not 0 <= idx < len(bezels.BEZEL_MODES):
            return
        mode = bezels.BEZEL_MODES[idx]
        if mode == row._bezel_mode:
            return
        if mode == bezels.CUSTOM:
            stored = bezels.custom_path(console_id, self.config.store_path("bezels"))
            if not stored.is_file():
                # Nothing to go back to yet: the picker decides.
                self._choose_custom_bezel(console_id)
                return
        self.config.set_bezel_for_console(console_id, mode)
        row._bezel_mode = mode
        self._refresh_bezel_row(row, console_id)
        self._refresh_video_summaries()

    def _dialog_parent(self):
        """The window a file picker belongs to.

        `Gtk.FileDialog` wants a `Gtk.Window`, and this is an `Adw.Dialog`:
        passing `self` raises `TypeError` and no picker opens (#507). The
        window it is shown in is its root; not shown yet, there is none.
        """
        root = self.get_root()
        return root if isinstance(root, Gtk.Window) else None

    def _choose_custom_bezel(self, console_id):
        png = Gtk.FileFilter()
        png.set_name(self.t("bezels.dialog.filter"))
        png.add_pattern("*.png")
        png.add_mime_type("image/png")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(png)
        dialog = Gtk.FileDialog()
        dialog.set_title(self.t("bezels.dialog.title"))
        dialog.set_modal(True)
        dialog.set_filters(filters)
        dialog.set_default_filter(png)
        dialog.open(self._dialog_parent(), None, self._on_bezel_image_chosen, console_id)

    def _on_bezel_image_chosen(self, dialog, result, console_id):
        row = self._bezel_rows[console_id]
        try:
            source = dialog.open_finish(result)
        except GLib.Error:
            source = None  # dismissed
        path = source.get_path() if source is not None else None
        if not path:
            self._revert_bezel_row(row)
            return
        error = self.config.set_custom_bezel(console_id, path)
        if error:
            self._toast(self.t(_BEZEL_ERROR_TOASTS[error]))
            self._revert_bezel_row(row)
            return
        row._bezel_mode = bezels.CUSTOM
        row.set_selected(bezels.BEZEL_MODES.index(bezels.CUSTOM))
        self._refresh_bezel_row(row, console_id)
        self._refresh_video_summaries()

    def _shader_options_for_console(self, console_id):
        show_all = bool(self._show_all_switch.get_active())
        selected = normalize_shader_id(self.config.get_shader_for_console(console_id))
        options = self.win.shader_catalog.get_options(show_all=show_all)
        option_ids = [sid for sid, _label in options]
        if selected not in option_ids:
            options.append((selected, self.win.shader_catalog.label_for_shader(selected)))
        return options, selected

    def _rebuild_shader_rows(self):
        for row in getattr(self, "_shader_rows", []):
            self._shaders_group.remove(row)
        self._shader_rows = []

        for console_id in SYSTEM_IDS:
            options, selected = self._shader_options_for_console(console_id)
            ids = [sid for sid, _label in options]
            labels = [label for _sid, label in options]
            row = Adw.ComboRow(
                title=f"{console_id} — {get_system_display_name(console_id)}"
            )
            # The row names a console, so show its icon here too.
            row.add_prefix(console_icon(console_id))
            row.set_model(Gtk.StringList.new(labels))
            row.set_selected(ids.index(selected) if selected in ids else 0)
            row._shader_ids = ids
            row.connect("notify::selected", self._on_shader_changed, console_id)
            self._shaders_group.add(row)
            self._shader_rows.append(row)
        self._refresh_video_summaries()

    def _on_shader_changed(self, row, _param, console_id):
        ids = getattr(row, "_shader_ids", [])
        idx = row.get_selected()
        if 0 <= idx < len(ids):
            self.config.set_shader_for_console(console_id, normalize_shader_id(ids[idx]))
            self._refresh_video_summaries()

    def _on_show_all_toggled(self, switch, _param):
        self.config.set_show_all_shaders(switch.get_active())
        self._rebuild_shader_rows()

    def _restore_shader_defaults(self):
        self.config.reset_shader_defaults()
        self._rebuild_shader_rows()
        self._toast(self.t("toast.shaders.defaults_restored"))

    def _on_view_mode_changed(self, *_a):
        index = self._view_mode_combo.get_selected()
        if 0 <= index < len(self._view_modes):
            self.win._apply_view_mode(self._view_modes[index])

    def _on_sort_order_changed(self, *_a):
        index = self._sort_combo.get_selected()
        if 0 <= index < len(self._sort_orders):
            self.win._apply_sort_order(self._sort_orders[index])

    # ----- Cores page -----------------------------------------------------
    def _build_cores_page(self):
        page = self._pages["cores"]
        group = Adw.PreferencesGroup(
            title=self.t("prefs.group.cores"),
            description=self.t("prefs.group.cores.description"),
        )
        page.add(group)

        self._core_rows = {}
        self._no_core_rows = {}
        for console_id in SYSTEM_IDS:
            title = f"{console_id} — {get_system_display_name(console_id)}"
            # Nothing installed: say so rather than offer an empty picker.
            # Both rows exist from the start and the catalog decides which
            # one shows, so cores that arrive while the dialog is open turn
            # the first into the second (issue 1405).
            empty = Adw.ActionRow(title=title, subtitle=self.t("settings.cores.none"))
            empty.add_prefix(console_icon(console_id))
            empty.set_sensitive(False)
            group.add(empty)
            self._no_core_rows[console_id] = empty

            row = Adw.ComboRow(title=title)
            row.add_prefix(console_icon(console_id))
            row._core_filenames = None
            row._core_handler = row.connect("notify::selected", self._on_core_changed, console_id)
            group.add(row)
            self._core_rows[console_id] = row
            self._sync_core_row(console_id, self.config.get_console_core_override(console_id))

        # The deferred sweep after the first boot fetches only the cores some
        # picker above would list; the ~200 others the buildbot builds are an
        # opt-in (issue 908). Turning it on owes the sweep again, and the
        # window starts it right away.
        download_group = Adw.PreferencesGroup(title=self.t("prefs.group.core_downloads"))
        self._download_all_cores_row = Adw.SwitchRow(
            title=self.t("settings.cores.download_all.title"),
            subtitle=self.t("settings.cores.download_all.subtitle"),
        )
        self._download_all_cores_row.add_prefix(
            Gtk.Image.new_from_icon_name("folder-download-symbolic")
        )
        self._download_all_cores_row.set_active(
            self.config.get_retroarch_updater_settings()["download_all_cores"]
        )
        self._download_all_cores_row.connect("notify::active", self._on_download_all_cores_changed)
        download_group.add(self._download_all_cores_row)
        page.add(download_group)

        # Settings the core itself understands, which do not travel in the
        # config file the launch appends (issue #296). Only for the cores that
        # have any, so this group is empty on most libraries.
        self._core_options_group = Adw.PreferencesGroup(
            title=self.t("prefs.group.core_options"),
            description=self.t("prefs.group.core_options.description"),
        )
        page.add(self._core_options_group)
        self._core_options_rows = []
        self._refresh_core_options()
        return page

    def _core_row_choices(self, console_id):
        """``(filenames, labels, subtitle)`` of a console's core row, or None with no core.

        Each core is named by the catalog's :meth:`~CoreCatalog.label`, its
        version included (issue 1405).
        """
        catalog = self.win.core_catalog
        cores = catalog.cores_for_console(console_id)
        downloadable = catalog.downloadable_for_console(console_id)
        if not cores and not downloadable:
            return None
        # Optional cores not downloaded yet go last (issue 1025).
        choices = cores + downloadable
        filenames = [None] + [core.filename for core in choices]
        if cores:
            auto_label = catalog.label(cores[0])
            labels = [self.t("settings.cores.automatic", core=auto_label)]
            subtitle = self.t("settings.cores.auto_resolves", core=auto_label)
        else:
            # Only a core the user fetches on purpose runs it (issue
            # 1142): nothing to resolve yet, and its license said.
            labels = [self.t("settings.cores.none")]
            opt_in = opt_in_core_name(downloadable[0].filename)
            subtitle = self.t("settings.cores.opt_in", core=opt_in) if opt_in else labels[0]
        labels += [catalog.label(core) for core in choices]
        return filenames, labels, subtitle

    def relabel_core_rows(self):
        """Name the cores again after a rescan, keeping each row's choice.

        After "Update cores" the versions change while the dialog is open
        (issue 1405), and a console may gain its first core or lose its last.
        """
        for console_id, row in getattr(self, "_core_rows", {}).items():
            filenames = row._core_filenames or []
            index = row.get_selected()
            selected = filenames[index] if 0 <= index < len(filenames) else None
            self._sync_core_row(console_id, selected)

    def _sync_core_row(self, console_id, selected):
        """Fill a console's core row from the catalog, ``selected`` chosen.

        The model is replaced with the row's handler blocked: a rebuild must
        never run through ``notify::selected``, which would save the echo as a
        choice (and looped on GTK 4.22).
        """
        row = self._core_rows[console_id]
        choice = self._core_row_choices(console_id)
        self._no_core_rows[console_id].set_visible(choice is None)
        row.set_visible(choice is not None)
        filenames, labels, subtitle = choice or ([None], [""], "")
        row.handler_block(row._core_handler)
        try:
            row.set_subtitle(subtitle)
            row.set_model(Gtk.StringList.new(labels))
            row._core_filenames = filenames if choice is not None else None
            row.set_selected(filenames.index(selected) if selected in filenames else 0)
        finally:
            row.handler_unblock(row._core_handler)

    def _resolved_core_for(self, console_id):
        """The core this console would launch with right now."""
        override = self.config.get_console_core_override(console_id)
        if override:
            return override
        cores = self.win.core_catalog.cores_for_console(console_id)
        return cores[0].filename if cores else None

    def _refresh_core_options(self):
        """Rebuild the Advanced group for whichever cores are chosen now.

        Rebuilt rather than built once: changing a console's core changes
        which options it has, and a stale group would offer settings the new
        core never heard of.
        """
        for row in self._core_options_rows + getattr(self, "_graphics_rows", []):
            self._core_options_group.remove(row)
        self._core_options_rows = []
        #: One "Graphics" row per console that has them (issue 1530).
        self._graphics_rows = []

        store = self.config.core_options
        any_rows = False
        for console_id in SYSTEM_IDS:
            core_filename = self._resolved_core_for(console_id)
            if core_options.graphics_options(core_filename, console_id):
                # The console's Graphics settings (issue 1530): one row, the
                # same dialog a game's opens.
                row = Adw.ActionRow(
                    title=self.t("graphics.title"),
                    subtitle=f"{console_id} — {get_system_display_name(console_id)}",
                    activatable=True,
                )
                row.add_prefix(console_icon(console_id))
                row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
                row.connect("activated", lambda _r, c=console_id: self.open_console_graphics(c))
                row.console_id = console_id
                self._core_options_group.add(row)
                self._graphics_rows.append(row)
                any_rows = True
            options = core_options.advanced_options(core_filename, console_id)
            if not options:
                continue
            chosen = store.get_for_console(console_id, core_filename)
            for option in options:
                labels = [core_options.value_label(v, option, self.t) for v in option.values]
                row = Adw.ComboRow(
                    title=self.t(option.label_key),
                    subtitle=f"{console_id} — {get_system_display_name(console_id)}",
                )
                row.add_prefix(console_icon(console_id))
                row.set_model(Gtk.StringList.new(labels))
                current = chosen.get(option.key, option.default)
                row.set_selected(
                    option.values.index(current) if current in option.values else 0
                )
                row._core_option = (console_id, core_filename, option)
                row.connect("notify::selected", self._on_core_option_changed)
                self._core_options_group.add(row)
                self._core_options_rows.append(row)
                any_rows = True
        self._core_options_group.set_visible(any_rows)

    def open_console_graphics(self, console_id):
        """The console's Graphics settings (issue 1530), over these preferences."""
        from openemux.ui.graphics_dialog import GraphicsDialog

        dialog = GraphicsDialog(self.win, console=console_id)
        dialog.present(self)
        return dialog

    def _on_core_option_changed(self, row, _param):
        console_id, core_filename, option = row._core_option
        idx = row.get_selected()
        if not (0 <= idx < len(option.values)):
            return
        self.config.core_options.set_for_console(
            console_id, core_filename, option.key, option.values[idx]
        )

    def _on_core_changed(self, row, _param, console_id):
        filenames = row._core_filenames or []
        idx = row.get_selected()
        if not (0 <= idx < len(filenames)):
            return
        chosen = filenames[idx]
        if chosen == self.config.get_console_core_override(console_id):
            # The echo of a row put back, or relabelled, below.
            return
        previous = self.config.get_console_core_override(console_id)
        self.win.set_console_core(
            console_id,
            chosen,
            on_done=lambda applied: self._on_core_applied(row, console_id, chosen, previous, applied),
        )

    def _on_core_applied(self, row, console_id, chosen, previous, applied):
        """After the choice is saved, or refused (issue 1025).

        Runs inside the row's own handler for a core on disk, and later, on
        the main loop, for an optional core that had to be downloaded; the
        row is touched only in that later case.
        """
        filenames = row._core_filenames
        if not applied:
            # The download failed: the row goes back to what is in effect.
            row.set_selected(filenames.index(previous) if previous in filenames else 0)
            return
        if chosen:
            self.win._warn_missing_bios_for_core(console_id, chosen)
            label = self.win.core_catalog.label_for(chosen)
            if row.get_model().get_string(filenames.index(chosen)) != label:
                # Downloaded just now: the row names it installed, and
                # "Automatic (…)" and the subtitle follow the catalog too.
                self._sync_core_row(console_id, chosen)
        # The new core has its own options, or none at all.
        self._refresh_core_options()

    def _on_import_mode_changed(self, row, *_a):
        idx = row.get_selected()
        if 0 <= idx < len(self._import_modes):
            self.config.set_import_mode(self._import_modes[idx])

    # ----- System page ----------------------------------------------------
    def _build_system_page(self):
        page = self._pages["system"]

        lang_group = Adw.PreferencesGroup(title=self.t("prefs.group.language"))
        self._locale_ids = list(SUPPORTED_LOCALES)
        self._language_combo = Adw.ComboRow(
            title=self.t("settings.system.language.title"),
            subtitle=self.t("settings.system.language.subtitle"),
        )
        self._language_combo.set_model(
            Gtk.StringList.new(
                [
                    f"{LANGUAGE_META.get(l, LANGUAGE_META['en'])['flag']} "
                    f"{LANGUAGE_META.get(l, LANGUAGE_META['en'])['native_name']}"
                    for l in self._locale_ids
                ]
            )
        )
        current = normalize_locale(self.win.locale)
        self._language_combo.set_selected(
            self._locale_ids.index(current) if current in self._locale_ids else 0
        )
        self._language_combo.connect("notify::selected", self._on_language_changed)
        lang_group.add(self._language_combo)
        page.add(lang_group)

        interface_group = Adw.PreferencesGroup(title=self.t("prefs.group.interface"))

        # First rows of the group: it is the setting that changes the most on
        # screen. "System" is the default and keeps following the desktop,
        # with a light and a dark theme of the person's choosing under it --
        # the header's toggle pins one of those two. The user's own themes
        # follow the built-ins (issue 1011).
        self.theme_picker = ThemePicker(self)
        self._theme_combo = self.theme_picker.combo
        interface_group.add(self.theme_picker.combo)
        for row in self.theme_picker.slot_rows.values():
            interface_group.add(row)
        interface_group.add(self.theme_picker.cards)
        interface_group.add(self.theme_picker.new_row)
        interface_group.add(self.theme_picker.import_row)

        # The person's own picture behind the theme on screen (issue 1235),
        # first: its own transparency reads before the global fade below.
        self.wallpaper_rows = WallpaperRows(self)
        interface_group.add(self.wallpaper_rows.row)
        interface_group.add(self.wallpaper_rows.transparency_row)

        # Over every theme, ready-made and the person's own: no picture, or a
        # fainter one than the theme sets (never a stronger one, so the
        # theme's text stays as readable as its contrast check says).
        ui = self.config.get_ui_settings()
        self._background_picture_row = Adw.SwitchRow(
            title=self.t("settings.system.background_picture.title"),
            subtitle=self.t("settings.system.background_picture.subtitle"),
        )
        self._background_picture_row.set_active(ui["background_picture"])
        self._background_picture_row.connect("notify::active", self._on_background_picture_changed)
        interface_group.add(self._background_picture_row)
        self._background_strength_scale = Gtk.Scale.new_with_range(
            Gtk.Orientation.HORIZONTAL, 0, 100, 5
        )
        self._background_strength_scale.set_value(ui["background_strength"])
        self._background_strength_scale.set_draw_value(True)
        self._background_strength_scale.set_value_pos(Gtk.PositionType.LEFT)
        self._background_strength_scale.set_format_value_func(self._format_strength)
        self._background_strength_scale.set_hexpand(True)
        self._background_strength_scale.set_size_request(220, -1)
        self._background_strength_scale.set_valign(Gtk.Align.CENTER)
        # A wheel turned over the slider while scrolling down the page would
        # walk it to 0% and take the picture away unnoticed: the wheel
        # scrolls the page here, and the slider moves by dragging or keys.
        wheel = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.VERTICAL)
        wheel.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        wheel.connect("scroll", self._scroll_page_not_strength)
        self._background_strength_scale.add_controller(wheel)
        self._background_strength_source = 0
        self._background_strength_scale.connect(
            "value-changed", self._on_background_strength_changed
        )
        self._background_strength_row = Adw.ActionRow(
            title=self.t("settings.system.background_strength.title"),
            subtitle=self.t("settings.system.background_strength.subtitle"),
        )
        self._background_strength_row.add_suffix(self._background_strength_scale)
        self._background_strength_row.set_sensitive(ui["background_picture"])
        interface_group.add(self._background_strength_row)

        self._tips_row = Adw.SwitchRow(
            title=self.t("settings.system.tips.title"),
            subtitle=self.t("settings.system.tips.subtitle"),
        )
        self._tips_row.set_active(self.config.get_ui_settings()["show_tips"])
        self._tips_row.connect("notify::active", self._on_show_tips_changed)
        interface_group.add(self._tips_row)

        self._gamepad_nav_row = Adw.SwitchRow(
            title=self.t("settings.system.gamepad_nav.title"),
            subtitle=self.t("settings.system.gamepad_nav.subtitle"),
        )
        self._gamepad_nav_row.set_active(self.config.get_ui_settings()["gamepad_navigation"])
        self._gamepad_nav_row.connect("notify::active", self._on_gamepad_nav_changed)
        interface_group.add(self._gamepad_nav_row)

        # Which pad's letters the hint bar draws, and a Nintendo-style
        # confirm on the east button (issue 914).
        self._glyph_families = ["auto", "xbox", "playstation", "nintendo", "generic"]
        family_labels = [
            self.t("controller.family.auto"),
            self.t("controller.family.xbox"),
            self.t("controller.family.playstation"),
            self.t("controller.family.nintendo"),
            self.t("controller.family.generic"),
        ]
        self._glyph_family_row = Adw.ComboRow(
            title=self.t("settings.system.glyphs.title"),
            subtitle=self.t("settings.system.glyphs.subtitle"),
        )
        self._glyph_family_row.set_model(Gtk.StringList.new(family_labels))
        self._glyph_family_row.set_selected(
            self._glyph_families.index(self.config.get_controller_glyph_family())
        )
        self._glyph_family_row.connect("notify::selected", self._on_glyph_family_changed)
        interface_group.add(self._glyph_family_row)
        self._swap_confirm_row = Adw.SwitchRow(
            title=self.t("settings.system.swap.title"),
            subtitle=self.t("settings.system.swap.subtitle"),
        )
        self._swap_confirm_row.set_active(self.config.get_swap_confirm_cancel())
        self._swap_confirm_row.connect("notify::active", self._on_swap_confirm_changed)
        interface_group.add(self._swap_confirm_row)
        page.add(interface_group)

        # The couch layout: whether to open in it, and how big its text is.
        # The same two settings its own Settings page offers, so a change made
        # at the desk reaches the TV and the other way round.
        big_picture_group = Adw.PreferencesGroup(title=self.t("prefs.group.big_picture"))
        big_picture = self.config.get_big_picture_settings()
        self._big_picture_start_row = Adw.SwitchRow(
            title=self.t("settings.system.big_picture.start.title"),
            subtitle=self.t("settings.system.big_picture.start.subtitle"),
        )
        self._big_picture_start_row.set_active(big_picture["start"])
        self._big_picture_start_row.connect("notify::active", self._on_big_picture_start_changed)
        big_picture_group.add(self._big_picture_start_row)
        self._big_picture_text_size_row = Adw.SpinRow.new_with_range(
            MIN_BIG_PICTURE_TEXT_SIZE, MAX_BIG_PICTURE_TEXT_SIZE, BIG_PICTURE_TEXT_SIZE_STEP
        )
        self._big_picture_text_size_row.set_title(self.t("settings.system.big_picture.text_size.title"))
        self._big_picture_text_size_row.set_subtitle(
            self.t("settings.system.big_picture.text_size.subtitle")
        )
        self._big_picture_text_size_row.set_value(big_picture["text_size"])
        self._big_picture_text_size_row.connect(
            "notify::value", self._on_big_picture_text_size_changed
        )
        big_picture_group.add(self._big_picture_text_size_row)
        page.add(big_picture_group)

        welcome_group = Adw.PreferencesGroup(title=self.t("prefs.group.welcome"))
        self._welcome_startup_row = Adw.SwitchRow(
            title=self.t("settings.system.welcome.startup.title"),
            subtitle=self.t("settings.system.welcome.startup.subtitle"),
        )
        self._welcome_startup_row.set_active(self.config.get_show_welcome_on_startup())
        self._welcome_startup_row.connect("notify::active", self._on_welcome_startup_changed)
        welcome_group.add(self._welcome_startup_row)

        open_welcome_row = Adw.ActionRow(
            title=self.t("settings.system.welcome.open.title"),
            subtitle=self.t("settings.system.welcome.open.subtitle"),
        )
        open_welcome_row.set_activatable(True)
        open_welcome_row.add_prefix(Gtk.Image.new_from_icon_name("start-here-symbolic"))
        open_welcome_row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        open_welcome_row.connect("activated", self._on_open_welcome)
        welcome_group.add(open_welcome_row)
        page.add(welcome_group)

        saves_group = Adw.PreferencesGroup(title=self.t("prefs.group.saves"))
        # A copy of each game's in-game save after every session (issue 1168).
        self._save_history_row = Adw.SwitchRow(
            title=self.t("settings.system.saves.history.title"),
            subtitle=self.t("settings.system.saves.history.subtitle", count=save_history.DEFAULT_KEEP),
        )
        self._save_history_row.add_prefix(
            Gtk.Image.new_from_icon_name("document-open-recent-symbolic")
        )
        self._save_history_row.set_active(self.config.get_save_history_enabled())
        self._save_history_row.connect("notify::active", self._on_save_history_changed)
        saves_group.add(self._save_history_row)
        export_row = Adw.ActionRow(
            title=self.t("settings.system.saves.export.title"),
            subtitle=self.t("settings.system.saves.export.subtitle"),
        )
        export_row.set_activatable(True)
        export_row.add_prefix(Gtk.Image.new_from_icon_name("media-floppy-symbolic"))
        export_row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        export_row.connect("activated", self._on_export_saves)
        saves_group.add(export_row)

        import_row = Adw.ActionRow(
            title=self.t("settings.system.saves.import.title"),
            subtitle=self.t("settings.system.saves.import.subtitle"),
        )
        import_row.set_activatable(True)
        import_row.add_prefix(Gtk.Image.new_from_icon_name("folder-download-symbolic"))
        import_row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        import_row.connect("activated", self._on_import_saves)
        saves_group.add(import_row)
        page.add(saves_group)

        self._library_backup_group = Adw.PreferencesGroup(
            title=self.t("prefs.group.library_backup"), description=self.t("prefs.library_backup.description")
        )
        self._library_backup_rows = {}
        flow = self.win.library_backup
        for name, icon, action in (
            ("backup", "media-floppy-symbolic", flow.back_up),
            ("restore", "folder-download-symbolic", flow.restore),
            ("undo", "edit-undo-symbolic", flow.undo),
            ("cancel", "window-close-symbolic", flow.cancel_pending),
        ):
            row = Adw.ActionRow(
                title=self.t(f"settings.system.library_backup.{name}.title"),
                subtitle=self.t(f"settings.system.library_backup.{name}.subtitle"),
            )
            row.set_activatable(True)
            row.add_prefix(Gtk.Image.new_from_icon_name(icon))
            row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
            row.connect("activated", lambda _row, action=action: action())
            self._library_backup_group.add(row)
            self._library_backup_rows[name] = row
        # Again each time it shows: the restore may have ended meanwhile.
        self._library_backup_group.connect("map", self._sync_library_backup_rows)
        self._sync_library_backup_rows()
        page.add(self._library_backup_group)

        # Only a portable Windows install has a profile to import (issue #768).
        portable_group = PortableImportGroup.build(self.win.locale, self._toast)
        if portable_group is not None:
            page.add(portable_group)

        setup_group = Adw.PreferencesGroup(title=self.t("prefs.group.setup"))
        state = self.config.get_bootstrap_state()
        status = state.get("status", "pending")
        failed_step = state.get("failed_step")
        if status == "completed":
            subtitle = self.t("settings.system.bootstrap.ok")
        elif status == "failed":
            subtitle = self.t("settings.system.bootstrap.failed", step=failed_step or "-")
        else:
            subtitle = self.t("settings.system.bootstrap.pending")
        status_row = Adw.ActionRow(
            title=self.t("settings.system.bootstrap.title"), subtitle=subtitle
        )
        icon_name = {
            "completed": "emblem-ok-symbolic",
            "failed": "dialog-warning-symbolic",
        }.get(status, "content-loading-symbolic")
        status_row.add_prefix(Gtk.Image.new_from_icon_name(icon_name))
        setup_group.add(status_row)

        retry_row = Adw.ActionRow(
            title=self.t("settings.system.bootstrap.retry.title"),
            subtitle=self.t("settings.system.bootstrap.retry.subtitle"),
        )
        retry_row.set_activatable(True)
        retry_row.add_prefix(Gtk.Image.new_from_icon_name("view-refresh-symbolic"))
        retry_row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        retry_row.connect("activated", lambda _r: self.win._trigger_bootstrap_retry())
        setup_group.add(retry_row)

        # Cores lost after the first boot, e.g. by replacing the Windows app
        # folder (issue #512).
        self._verify_cores_row = Adw.ActionRow(
            title=self.t("settings.system.cores.verify.title")
        )
        self._verify_cores_row.add_prefix(Gtk.Image.new_from_icon_name("system-software-install-symbolic"))
        self._verify_cores_chevron = Gtk.Image.new_from_icon_name("go-next-symbolic")
        self._verify_cores_spinner = Gtk.Spinner()
        self._verify_cores_row.add_suffix(self._verify_cores_chevron)
        self._verify_cores_row.add_suffix(self._verify_cores_spinner)
        self._verify_cores_row.connect(
            "activated", lambda _r: self.win._start_core_repair(manual=True)
        )
        setup_group.add(self._verify_cores_row)

        # Newer builds of the installed cores, only when asked (issue 1360).
        self._update_cores_row = Adw.ActionRow(
            title=self.t("settings.system.cores.update.title")
        )
        self._update_cores_row.add_prefix(Gtk.Image.new_from_icon_name("software-update-available-symbolic"))
        self._update_cores_chevron = Gtk.Image.new_from_icon_name("go-next-symbolic")
        self._update_cores_spinner = Gtk.Spinner()
        self._update_cores_row.add_suffix(self._update_cores_chevron)
        self._update_cores_row.add_suffix(self._update_cores_spinner)
        self._update_cores_row.connect("activated", lambda _r: self.win._start_core_update())
        setup_group.add(self._update_cores_row)
        self.set_core_job_running(self.win._core_repair_running)
        page.add(setup_group)

        # Troubleshooting: the log, and the way to hand it to the developer.
        # Worded for someone who has never filed a bug report.
        trouble_group = Adw.PreferencesGroup(
            title=self.t("prefs.group.troubleshooting"),
            description=self.t("settings.system.troubleshooting.description"),
        )
        self._log_panel_row = Adw.SwitchRow(
            title=self.t("settings.system.log_panel.title"),
            subtitle=self.t("settings.system.log_panel.subtitle"),
        )
        self._log_panel_row.add_prefix(Gtk.Image.new_from_icon_name("utilities-terminal-symbolic"))
        self._log_panel_row.set_active(self.config.get_ui_settings()["show_log_panel"])
        self._log_panel_row.connect(
            "notify::active", lambda row, *_a: self.win.set_log_panel_visible(row.get_active())
        )
        trouble_group.add(self._log_panel_row)

        self._report_row = Adw.ActionRow(
            title=self.t("settings.system.report.title"),
            subtitle=self.t("settings.system.report.subtitle"),
        )
        self._report_row.set_activatable(True)
        self._report_row.add_prefix(Gtk.Image.new_from_icon_name("dialog-warning-symbolic"))
        self._report_row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        self._report_row.connect("activated", lambda _r: self.win.show_bug_report())
        trouble_group.add(self._report_row)
        page.add(trouble_group)
        return page

    # ----- Accounts page --------------------------------------------------
    def _build_accounts_page(self):
        page = self._pages["accounts"]
        page.add(self._build_screenscraper_group())

        self._achievements_group = Adw.PreferencesGroup(
            title=self.t("prefs.group.achievements"),
            description=self.t("prefs.group.achievements.description"),
        )
        page.add(self._achievements_group)
        self._achievements_rows = []
        self._refresh_achievements()
        if steam_shortcuts.SUPPORTED and steam_flow.flow_for(self.win) is not None:
            page.add(self._build_steamgriddb_group())
            self._steam_group = Adw.PreferencesGroup(
                title=self.t("prefs.group.steam"),
                description=self.t("prefs.group.steam.description"),
            )
            self._steam_rows = []
            page.add(self._steam_group)
            self._refresh_steam()
            self.win.steam.listeners.append(self._refresh_steam)
            self.win.steam.toaster = self._toast
            self.connect("closed", lambda *_a: self._forget_steam_listener())
        return page

    # ----- Steam and SteamGridDB (issue 1164) ----------------------------------
    def _forget_steam_listener(self):
        if self._refresh_steam in self.win.steam.listeners:
            self.win.steam.listeners.remove(self._refresh_steam)
        if getattr(self.win.steam.toaster, "__self__", None) is self:
            self.win.steam.toaster = None

    def _build_steamgriddb_group(self):
        group = Adw.PreferencesGroup(
            title=self.t("prefs.group.steamgriddb"),
            description=self.t("prefs.group.steamgriddb.description"),
        )
        self._sgdb_key_row = Adw.PasswordEntryRow(title=self.t("settings.steamgriddb.key"))
        self._sgdb_key_row.set_text(self.win.steam.keys.get())
        self._sgdb_key_row.set_show_apply_button(True)
        self._sgdb_key_row.connect("apply", self._on_sgdb_key_applied)
        group.add(self._sgdb_key_row)
        hint = Adw.ActionRow(title=self.t("settings.steamgriddb.hint"))
        hint.set_title_lines(0)
        link = Gtk.LinkButton.new_with_label(steamgriddb.KEY_PAGE_URL, self.t("settings.steamgriddb.link"))
        link.set_valign(Gtk.Align.CENTER)
        hint.add_suffix(link)
        group.add(hint)
        return group

    def _on_sgdb_key_applied(self, row):
        key = row.get_text().strip()
        if not key:
            self.win.steam.keys.set("")
            self._toast(self.t("toast.steamgriddb.key_removed"))
            return
        row.set_sensitive(False)

        def _worker():
            try:
                steamgriddb.Client(key).check_key()
            except steamgriddb.AuthError:
                GLib.idle_add(self._on_sgdb_key_checked, key, "toast.steamgriddb.key_refused")
                return
            except steamgriddb.SgdbError:
                GLib.idle_add(self._on_sgdb_key_checked, key, "toast.steamgriddb.unreachable")
                return
            GLib.idle_add(self._on_sgdb_key_checked, key, None)

        _steam_worker(_worker)

    def _on_sgdb_key_checked(self, key, error):
        self._sgdb_key_row.set_sensitive(True)
        if error is not None:
            self._toast(self.t(error), timeout=6)
            return False
        self.win.steam.keys.set(key)
        self._toast(self.t("toast.steamgriddb.key_saved"))
        return False

    def _refresh_steam(self):
        """The Steam group for what is on this machine: the account, OpenEmux itself, an update."""
        for row in self._steam_rows:
            self._steam_group.remove(row)
        self._steam_rows = []
        flow = self.win.steam

        def add(row):
            self._steam_group.add(row)
            self._steam_rows.append(row)

        targets = flow.targets()
        if not targets:
            missing = Adw.ActionRow(title=self.t("settings.steam.not_found"))
            missing.set_title_lines(0)
            add(missing)
            return
        if len(targets) > 1:
            model = Gtk.StringList.new([t.label for t in targets])
            self._steam_account_row = Adw.ComboRow(title=self.t("settings.steam.account"), model=model)
            current = flow.target()
            self._steam_account_row.set_selected(targets.index(current) if current in targets else 0)
            self._steam_account_row.connect(
                "notify::selected",
                lambda row, *_a: self._on_steam_account_chosen(targets[row.get_selected()]),
            )
            add(self._steam_account_row)

        self._steam_app_row = Adw.ActionRow(subtitle=self.t("settings.steam.app.subtitle"))
        self._steam_app_button = Gtk.Button()
        self._steam_app_button.set_valign(Gtk.Align.CENTER)
        self._steam_app_button.connect(
            "clicked", lambda _b: flow.remove_app() if flow.app_added() else flow.add_app()
        )
        self._steam_app_row.add_suffix(self._steam_app_button)
        self._sync_steam_app_row()
        add(self._steam_app_row)

        self._steam_update_row = Adw.ActionRow(
            title=self.t("settings.steam.update"),
            subtitle=self.t("settings.steam.update.subtitle"),
        )
        update_button = Gtk.Button(label=self.t("settings.steam.update.button"))
        update_button.set_valign(Gtk.Align.CENTER)
        update_button.connect("clicked", lambda _b: flow.update())
        self._steam_update_row.add_suffix(update_button)
        add(self._steam_update_row)

    def _on_steam_account_chosen(self, target):
        """Another account: its own shortcuts, so "Add OpenEmux" says what is true there.

        Only the app row changes: rebuilding the combo from its own handler
        loops on GTK 4.22.
        """
        self.win.steam.set_account(target.account.id)
        self._sync_steam_app_row()

    def _sync_steam_app_row(self):
        added = self.win.steam.app_added()
        self._steam_app_row.set_title(self.t("settings.steam.app.remove" if added else "settings.steam.app.add"))
        self._steam_app_button.set_label(
            self.t("settings.steam.app.remove_button" if added else "settings.steam.app.add_button")
        )

    def set_core_job_running(self, running):
        """Show the Verify and Update cores rows busy, or ready, for the window's core job.

        Before the System page is built there is no row: building it reads
        the window's state then.
        """
        row = getattr(self, "_verify_cores_row", None)
        if row is None:
            return
        row.set_sensitive(not running)
        row.set_activatable(not running)
        row.set_subtitle(
            self.t(
                "settings.system.cores.verify.running"
                if running
                else "settings.system.cores.verify.subtitle"
            )
        )
        self._verify_cores_chevron.set_visible(not running)
        self._verify_cores_spinner.set_visible(running)
        self._verify_cores_spinner.set_spinning(running)
        update_row = self._update_cores_row
        update_row.set_sensitive(not running)
        update_row.set_activatable(not running)
        update_row.set_subtitle(
            self.t(
                "settings.system.cores.verify.running"
                if running
                else "settings.system.cores.update.subtitle"
            )
        )
        self._update_cores_chevron.set_visible(not running)
        self._update_cores_spinner.set_visible(running)
        self._update_cores_spinner.set_spinning(running)

    @property
    def _wallpaper_focus_row(self):
        """The Wallpaper row, once the System page has built it."""
        return self.wallpaper_rows.row if self.wallpaper_rows is not None else None

    # ----- RetroAchievements (issue #300) ---------------------------------
    @property
    def _achievements_focus_row(self):
        """Where "set up RetroAchievements" lands: the Web API key once signed
        in (what the library's progress still needs), else the username."""
        if self.config.achievements.is_signed_in():
            return self._cheevos_key_row
        return self._cheevos_user_row

    def _refresh_achievements(self):
        """Rebuild the group for whichever state the account is in.

        Signed out it asks for one; signed in it says who, and offers the two
        switches that only mean anything with an account.
        """
        # Emptied before the rows go: removing a focused key field emits its
        # focus "leave", which must not see it as live and save it.
        rows, self._achievements_rows = self._achievements_rows, []
        for row in rows:
            self._achievements_group.remove(row)
        store = self.config.achievements

        def add(row):
            self._achievements_group.add(row)
            self._achievements_rows.append(row)

        if store.is_signed_in():
            account = Adw.ActionRow(
                title=self.t("settings.achievements.signed_in", user=store.get_username()),
            )
            sign_out = Gtk.Button(label=self.t("settings.achievements.signout"))
            sign_out.set_valign(Gtk.Align.CENTER)
            sign_out.add_css_class("flat")
            # Clicking it leaves the key field alone: a key typed there is
            # not saved (and toasted) on the way out of the account.
            sign_out.set_focus_on_click(False)
            sign_out.connect("clicked", self._on_achievements_sign_out)
            account.add_suffix(sign_out)
            add(account)

            enable = Adw.SwitchRow(
                title=self.t("settings.achievements.enable.title"),
                subtitle=self.t("settings.achievements.enable.subtitle"),
            )
            enable.set_active(store.get_enabled())
            enable.connect(
                "notify::active", lambda row, *_a: store.set_enabled(row.get_active())
            )
            add(enable)

            self._cheevos_hardcore_row = hardcore = Adw.SwitchRow(
                title=self.t("settings.achievements.hardcore.title"),
                subtitle=self.t("settings.achievements.hardcore.subtitle"),
            )
            hardcore.set_active(store.get_hardcore())
            hardcore.connect(
                "notify::active", lambda row, *_a: store.set_hardcore(row.get_active())
            )
            add(hardcore)

            # The library's progress (issue 1026) reads RetroAchievements'
            # Web API, which takes the user's own key, not the token.
            self._cheevos_key_row = Adw.PasswordEntryRow(
                title=self.t("settings.achievements.web_api_key")
            )
            self._cheevos_key_row.set_text(store.get_web_api_key())
            self._cheevos_key_row.set_show_apply_button(True)
            self._cheevos_key_row.connect("apply", self._on_achievements_key_applied)
            # Kept on leaving the field too, not only on the check mark: a
            # pasted key and a closed dialog used to keep nothing (issue 1227).
            key_focus = Gtk.EventControllerFocus()
            key_focus.connect("leave", self._on_achievements_key_leave)
            self._cheevos_key_row.add_controller(key_focus)
            add(self._cheevos_key_row)

            hint = Adw.ActionRow(
                title=self.t("settings.achievements.web_api_key.hint"),
            )
            hint.set_title_lines(0)
            link = Gtk.LinkButton.new_with_label(
                KEYS_URL, self.t("settings.achievements.web_api_key.link")
            )
            link.set_valign(Gtk.Align.CENTER)
            hint.add_suffix(link)
            add(hint)
            return

        self._cheevos_user_row = Adw.EntryRow(
            title=self.t("settings.achievements.username")
        )
        self._cheevos_user_row.set_text(store.get_username())
        add(self._cheevos_user_row)

        self._cheevos_password_row = Adw.PasswordEntryRow(
            title=self.t("settings.achievements.password")
        )
        add(self._cheevos_password_row)

        sign_in_row = Adw.ActionRow(title=self.t("settings.achievements.signed_out"))
        self._cheevos_sign_in = Gtk.Button(label=self.t("settings.achievements.signin"))
        self._cheevos_sign_in.set_valign(Gtk.Align.CENTER)
        self._cheevos_sign_in.add_css_class("suggested-action")
        self._cheevos_sign_in.connect("clicked", self._on_achievements_sign_in)
        sign_in_row.add_suffix(self._cheevos_sign_in)
        add(sign_in_row)

    def _on_achievements_sign_in(self, _button):
        username = self._cheevos_user_row.get_text().strip()
        password = self._cheevos_password_row.get_text()
        self._cheevos_sign_in.set_sensitive(False)

        def _worker():
            try:
                token = retroachievements.login(username, password)
            except retroachievements.LoginError as exc:
                GLib.idle_add(self._on_achievements_login_failed, str(exc))
                return
            GLib.idle_add(self._on_achievements_login_ok, username, token)

        Thread(target=_worker, daemon=True).start()

    def _on_achievements_key_applied(self, row, toast=None):
        self.config.achievements.set_web_api_key(row.get_text())
        enabled = self.win.achievements.account_changed()
        (toast or self._toast)(
            self.t(
                "toast.achievements.key_saved" if enabled else "toast.achievements.key_removed"
            )
        )

    def _on_achievements_key_leave(self, _controller):
        # Where the focus went is only known once it has landed.
        GLib.idle_add(self._commit_achievements_key_after_leave)

    def _commit_achievements_key_after_leave(self):
        """Save the key the field just let go of, unless it did not really.

        The focus still in the field means the window went inactive (the user
        switched to the browser, mid-paste): nothing is saved yet. The focus
        outside this dialog means Settings is closing, so the toast goes to
        the window.
        """
        row = getattr(self, "_cheevos_key_row", None)
        root = self.get_root()
        focus = root.get_focus() if root is not None else None
        if focus is not None and (focus is row or focus.is_ancestor(row)):
            return False
        closing = root is not None and not (focus is not None and focus.is_ancestor(self))
        self._commit_achievements_key(closing=closing)
        return False

    def _commit_achievements_key(self, closing=False):
        """Save the key field when it holds something other than the saved key.

        Run when the field loses the focus and when Settings closes (issue
        1227); closing, the toast goes to the window, the dialog being gone.
        Nothing happens when there is no field (signed out, the page never
        built, a row left from before a sign-out) or when it matches the key
        already saved.
        """
        row = getattr(self, "_cheevos_key_row", None)
        if row is None or row not in getattr(self, "_achievements_rows", ()):
            return
        if row.get_text().strip() == self.config.achievements.get_web_api_key():
            return
        self._on_achievements_key_applied(row, toast=self.win._toast if closing else None)

    def _on_achievements_login_ok(self, username, token):
        self.config.achievements.set_account(username, token)
        # Asking to sign in is asking for achievements; the switch is there to
        # turn them off again, not a second thing to remember.
        self.config.achievements.set_enabled(True)
        self._refresh_achievements()
        self.win.achievements.account_changed()
        self._toast(self.t("toast.achievements.signed_in", user=username))
        return False

    def _on_achievements_login_failed(self, message):
        self._cheevos_sign_in.set_sensitive(True)
        # The password entry is left alone: retyping it after a typo in the
        # username is the annoying half.
        self._toast(self.t("toast.achievements.failed", error=message), timeout=5)
        return False

    def _on_achievements_sign_out(self, _button):
        self.config.achievements.sign_out()
        self._refresh_achievements()
        self.win.achievements.account_changed()
        self._toast(self.t("toast.achievements.signed_out"))

    def _sync_library_backup_rows(self, *_args):
        """One of the last two rows, or neither: what waits, else what was done."""
        flow = self.win.library_backup
        flow.on_change = self._sync_library_backup_rows
        pending = flow.has_pending()
        self._library_backup_rows["cancel"].set_visible(pending)
        self._library_backup_rows["undo"].set_visible(not pending and flow.can_undo())

    # ----- saves backup (issue #293) --------------------------------------
    def _saves_filter(self):
        zip_filter = Gtk.FileFilter()
        zip_filter.set_name(self.t("saves.dialog.filter"))
        zip_filter.add_pattern("*.zip")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(zip_filter)
        return filters, zip_filter

    def _on_save_history_changed(self, row, *_a):
        # Off stops new copies; the ones already kept stay restorable.
        self.config.set_save_history_enabled(row.get_active())

    def _on_export_saves(self, _row):
        dialog = Gtk.FileDialog()
        dialog.set_title(self.t("saves.export.dialog.title"))
        dialog.set_modal(True)
        dialog.set_initial_name(save_backup.default_backup_name())
        filters, default = self._saves_filter()
        dialog.set_filters(filters)
        dialog.set_default_filter(default)
        dialog.save(self._dialog_parent(), None, self._on_export_target_chosen)

    def _on_export_target_chosen(self, dialog, result):
        try:
            target = dialog.save_finish(result)
        except GLib.Error:
            return  # dismissed
        if target is None or not target.get_path():
            return
        save_backup.export_saves_async(
            target.get_path(),
            self.config.get_states_dir(),
            self.config.get_roms_path(),
            on_done=lambda summary: GLib.idle_add(self._on_export_done, summary),
        )

    def _on_export_done(self, summary):
        if summary.get("error"):
            self._toast(self.t("toast.saves.failed", error=summary["error"]))
            return False
        self._toast(
            self.t(
                "toast.saves.exported",
                states=summary.get("states", 0),
                saves=summary.get("saves", 0),
            )
        )
        return False

    def _on_import_saves(self, _row):
        dialog = Gtk.FileDialog()
        dialog.set_title(self.t("saves.import.dialog.title"))
        dialog.set_modal(True)
        filters, default = self._saves_filter()
        dialog.set_filters(filters)
        dialog.set_default_filter(default)
        dialog.open(self._dialog_parent(), None, self._on_import_source_chosen)

    def _on_import_source_chosen(self, dialog, result):
        try:
            source = dialog.open_finish(result)
        except GLib.Error:
            return  # dismissed
        if source is None or not source.get_path():
            return
        # Every save the import replaces is kept in its history first (issue 1168).
        hook = save_history.import_hook(self.config, self.win.save_history)
        save_backup.import_saves_async(
            source.get_path(),
            self.config.get_states_dir(),
            self.config.get_roms_path(),
            on_done=lambda outcome: GLib.idle_add(self._on_import_done, outcome),
            before_overwrite=hook,
        )

    def _on_import_done(self, outcome):
        errors = outcome.get("errors") or []
        if errors and not outcome.get("restored"):
            self._toast(self.t("toast.saves.failed", error=errors[0]["error"]))
            return False
        self._toast(
            self.t(
                "toast.saves.imported",
                restored=outcome.get("restored", 0),
                skipped=outcome.get("skipped", 0),
            )
        )
        return False

    @property
    def _themes(self):
        return self.theme_picker.ids

    def _on_theme_changed(self, row, *_a):
        self.theme_picker.on_selected(row)

    def _on_download_all_cores_changed(self, row, *_a):
        enabled = row.get_active()
        self.config.set_download_all_cores(enabled)
        if enabled:
            self.win._start_deferred_asset_download()

    def _on_show_tips_changed(self, row, *_a):
        enabled = row.get_active()
        self.config.set_show_tips(enabled)
        self.win._apply_tips_visibility(enabled)

    def _on_translucent_bar_changed(self, row, *_a):
        self.config.set_translucent_game_bar(row.get_active())

    def _on_start_fullscreen_changed(self, row, *_a):
        self.config.set_start_games_fullscreen(row.get_active())

    def _on_auto_resume_changed(self, row, *_a):
        self.config.set_auto_resume(row.get_active())
        # The resume badges follow the setting, so the page on screen
        # re-reads its cards (issue 910).
        self.win._reload_current_page()

    def _on_background_picture_changed(self, row, *_a):
        shown = row.get_active()
        self.config.set_background_picture(shown)
        self._background_strength_row.set_sensitive(shown)
        theming.set_background_picture(shown, self.config.get_ui_settings()["background_strength"])

    def _scroll_page_not_strength(self, controller, _dx, dy):
        scrolled = self._background_strength_scale.get_ancestor(Gtk.ScrolledWindow)
        if scrolled is not None:
            adjustment = scrolled.get_vadjustment()
            # A wheel's notch is one step; a touchpad already gives pixels
            # (GTK 4.8 says which; before it, every scroll counts in notches).
            get_unit = getattr(controller, "get_unit", None)
            if get_unit is None or get_unit() == Gdk.ScrollUnit.WHEEL:
                dy *= max(adjustment.get_step_increment(), 48)
            adjustment.set_value(adjustment.get_value() + dy)
        return True

    def _format_strength(self, _scale, value, *_args):
        return f"{int(round(value))}%"

    def _on_background_strength_changed(self, _scale):
        # A drag moves the slider many times a second; the picture is drawn
        # again once it rests.
        if self._background_strength_source:
            GLib.source_remove(self._background_strength_source)
        self._background_strength_source = GLib.timeout_add(
            BACKGROUND_STRENGTH_DELAY_MS, self._apply_background_strength
        )

    def _apply_background_strength(self):
        self._background_strength_source = 0
        strength = self.config.set_background_strength(self._background_strength_scale.get_value())
        theming.set_background_picture(self.config.get_ui_settings()["background_picture"], strength)
        return GLib.SOURCE_REMOVE

    def _on_gamepad_nav_changed(self, row, *_a):
        self.win._apply_gamepad_navigation(row.get_active())

    def _on_glyph_family_changed(self, row, *_a):
        self.config.set_controller_glyph_family(self._glyph_families[row.get_selected()])
        self.win.apply_controller_preferences()

    def _on_click_opens_details_changed(self, row, *_a):
        self.config.set_click_opens_details(row.get_active())

    def _on_swap_confirm_changed(self, row, *_a):
        self.config.set_swap_confirm_cancel(row.get_active())
        self.win.apply_controller_preferences()

    def _on_welcome_startup_changed(self, row, *_a):
        self.config.set_show_welcome_on_startup(row.get_active())

    def _on_big_picture_start_changed(self, row, *_a):
        self.config.set_big_picture_start(row.get_active())

    def _on_big_picture_text_size_changed(self, row, *_a):
        self.config.set_big_picture_text_size(int(row.get_value()))
        # Live when the mode is on: the shell regenerates its stylesheet.
        shell = getattr(self.win, "big_picture_shell", None)
        if shell is not None:
            shell.apply_scale()

    # ----- AI Agents page (issue 1031) --------------------------------------
    #: Where "What Agents Can Do" leads: the tool list and what is left out.
    AGENTS_DOCS_URL = "https://github.com/guilhermefeitosa66/OpenEmux/blob/main/docs/MCP.md"

    def _build_agents_page(self):
        page = self._pages["agents"]
        intro = Adw.PreferencesGroup(description=self.t("settings.agents.description"))
        self._agents_row = Adw.SwitchRow(
            title=self.t("settings.agents.allow.title"),
            subtitle=self.t("settings.agents.allow.subtitle"),
        )
        self._agents_row.set_active(self.config.get_ai_agents_enabled())
        self._agents_row.connect("notify::active", self._on_agents_allowed_changed)
        intro.add(self._agents_row)
        page.add(intro)

        kind = package_kind()
        command = server_command(kind)
        setup = Adw.PreferencesGroup(
            title=self.t("settings.agents.setup.title"),
            description=self.t(
                "settings.agents.setup.description",
                package=self.t(f"settings.agents.package.{kind}"),
            ),
        )
        self._agent_setup_rows = {}
        for entry in client_setups(command):
            setup.add(self._agent_setup_row(entry))
        page.add(setup)
        footer = Adw.PreferencesGroup(description=self.t("settings.agents.remote_only"))
        page.add(footer)

        docs = Adw.PreferencesGroup()
        docs_row = Adw.ActionRow(
            title=self.t("settings.agents.docs.title"),
            subtitle=self.t("settings.agents.docs.subtitle"),
        )
        docs_row.set_activatable(True)
        docs_row.add_suffix(Gtk.Image.new_from_icon_name("web-browser-symbolic"))
        docs_row.connect("activated", lambda _r: self.win._open_uri(self.AGENTS_DOCS_URL))
        docs.add(docs_row)
        page.add(docs)
        return page

    def _agent_setup_row(self, entry):
        """One client: an expander with its command or snippet and a Copy button."""
        subtitle_key = (
            "settings.agents.client.command" if entry["kind"] == "command"
            else "settings.agents.client.snippet"
        )
        row = Adw.ExpanderRow(title=entry["name"], subtitle=self.t(subtitle_key))
        box = Gtk.Box(spacing=6, margin_top=6, margin_bottom=12, margin_start=12, margin_end=12)
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, hexpand=True)
        if entry["file"]:
            where = Gtk.Label(
                label=self.t("settings.agents.client.file", file=entry["file"]),
                xalign=0, wrap=True, selectable=True,
            )
            where.add_css_class("dim-label")
            where.add_css_class("caption")
            column.append(where)
        text = Gtk.Label(label=entry["text"], xalign=0, wrap=True, selectable=True)
        text.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        text.add_css_class("monospace")
        text.add_css_class("card")
        text.add_css_class("agent-setup-text")
        column.append(text)
        box.append(column)
        copy = Gtk.Button(icon_name="edit-copy-symbolic", valign=Gtk.Align.START)
        copy.add_css_class("flat")
        copy.set_tooltip_text(self.t("settings.agents.copy"))
        copy.update_property([Gtk.AccessibleProperty.LABEL], [self.t("settings.agents.copy")])
        copy.connect("clicked", lambda _b, value=entry["text"]: self._copy_agent_setup(value))
        box.append(copy)
        row.add_row(box)
        self._agent_setup_rows[entry["id"]] = (row, text, copy)
        return row

    def _copy_agent_setup(self, text):
        self.get_clipboard().set(text)
        self._toast(self.t("settings.agents.copied"), timeout=2)

    def _on_agents_allowed_changed(self, row, _param):
        enabled = row.get_active()
        if enabled == self.config.get_ai_agents_enabled():
            return
        listening = self.win.set_ai_agents_enabled(enabled)
        if enabled and not listening:
            self._toast(self.t("settings.agents.listen_failed"), timeout=6)

    def _on_open_welcome(self, _row):
        # Close Preferences first so the assistant is not stacked over it.
        self.close()
        self.win._open_welcome()

    def _on_language_changed(self, *_a):
        idx = self._language_combo.get_selected()
        if idx < 0 or idx >= len(self._locale_ids):
            return
        selected = normalize_locale(self._locale_ids[idx])
        if selected == self.win.locale:
            return
        self.win._apply_language_change(selected)
        # Rebuild the dialog so its own labels follow the new locale.
        GLib.idle_add(self._reopen_after_language)

    def _reopen_after_language(self):
        self.close()
        # Back where the language was picked.
        self.win._open_preferences(page="system")
        return False

    def refresh_roms_path(self):
        if hasattr(self, "_roms_path_row"):
            self._roms_path_row.set_subtitle(str(self.config.get_roms_path()))
