import os
import subprocess
import logging
import time
import weakref
from datetime import datetime
from threading import Event, Thread
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gtk, Adw, Gdk, GLib, Gio, GObject, Pango

from openemux.core.appimage_env import host_env
from openemux.core.bios_manager import find_missing_required_for_core, get_console_bios_dir
from openemux.core.check_schedule import APP_UPDATE, schedule_for
from openemux.core import flatpak_migration
from openemux.core.cores import CoreCatalog
from openemux.core.extra_cores import (
    CANCELLED as EXTRA_CANCELLED,
    MISMATCH as EXTRA_MISMATCH,
    POKEDAISY_ATTRIBUTION,
    READY as EXTRA_READY,
    ExtraCoreInstaller,
    is_extra_core,
)
from openemux.core.retroarch_buildbot_updater import RetroArchBuildbotUpdater
from openemux.core.first_boot import FirstBootBootstrapper, _first_failure_reason, menu_assets_owed
from openemux.core.system_packs import owed_packs
from openemux.core.library_view import (
    DEFAULT_ZOOM,
    DUMP_COLUMN,
    SORT_ACHIEVEMENTS,
    SORT_ORDERS,
    SORT_ORDERS_NEEDING_FILE_STAT,
    SORT_PLATFORM,
    SORT_ORDERS_NEEDING_HISTORY,
    VIEW_MODE_CARTRIDGE,
    VIEW_MODE_LIST,
    VIEW_MODES,
    SURFACE_NOTCH,
    WHEEL_NOTCH,
    ZOOM_LEVELS,
    ScrollZoomAccumulator,
    can_zoom,
    normalize_sort_order,
    normalize_view_mode,
    normalize_zoom,
    pinch_steps,
    sort_roms,
    zoom_percent,
    zoom_step,
)
from openemux.core.platform import IS_MACOS, IS_WINDOWS
from openemux.core import file_trash, save_states
from openemux.core.play_history import PlayHistory, format_play_time
from openemux.core.play_sessions import PlaySessions
from openemux.core import artwork_sources, cartridge_render
from openemux.core.config import COVER_ART_TYPE_CARTRIDGE_LABEL
from openemux.core.screenscraper import PROBLEM_QUOTA, PROBLEM_REFUSED, PROBLEM_UNREACHABLE
from openemux.core.cover_sync import (
    build_artwork_passes,
    sync_artwork_async,
)
from openemux.core.collections import CollectionManager
from openemux.core.game_data import GameData, PathStore, library_game_data
from openemux.core.playlist_manager import PlaylistManager
from openemux.core.save_history import SaveHistory
from openemux.core.starting_points import StartingPointStore
from openemux.core.paths import display_text, get_project_root
from openemux.core.rom_actions import RomActionError, can_rename, delete_rom, rename_rom
from openemux.core.runtime_manager import RuntimeManager
from openemux.core.theme import toggled_theme
from openemux.core.update_checker import (
    DEFAULT_DOWNLOAD_URL,
    cached_update,
    check_for_update_async,
)
from openemux.core.scraper import (
    COVER_ART,
    LABEL_ART,
    SUPPORTED_COVER_EXTS,
    find_local_art,
    remove_local_art,
    save_local_art,
)
from openemux.core.rom_patches import PatchBaseStore
from openemux.core.scanner import RomScanner
from openemux.core.shaders import ShaderCatalog
from openemux.core.state_recovery import quarantined_files, reset_quarantine_log
from openemux.core.tips import (
    ACTION_DETAILS,
    ACTION_GAME_MENU,
    ACTION_SETTINGS,
    CARTRIDGE_VIEW,
    COVERS_MISSING,
    HAS_GAMES,
    NO_ACHIEVEMENTS_KEY,
    STEAM_AVAILABLE,
    TIP_ICON,
    TipDeck,
    render_tip,
)
from openemux import __version__
from openemux.core.console_order import (
    apply_console_order,
    merge_visible_into_order,
    move_console,
    place_console,
)
from openemux.core.systems import (
    SYSTEM_IDS,
    get_downloadable_core_candidates,
    get_opt_in_core_candidates,
    get_system_display_name,
    is_opt_in_core,
)
from openemux.i18n import LANGUAGE_META, tr
from openemux.core.gamepad_backend import make_navigator
from openemux.ui.cartridge_color_dialog import open_cartridge_color_dialog
from openemux.ui.grid import RomGrid
from openemux.ui.game_session import GameSession
from openemux.ui.hidden_games import HiddenGames
from openemux.ui.steam_flow import SteamFlow
from openemux.ui.console_folders import ConsoleFolderActions
from openemux.ui.core_offers_ui import CoreOffers
from openemux.ui.import_flow import ImportFlow
from openemux.ui.open_files import OpenFilesFlow
from openemux.ui.log_panel import BugReportDialog, LogPanel
from openemux.ui.library_backup import LibraryBackupFlow
from openemux.ui.library_achievements import LibraryAchievements
from openemux.ui.library_identity import LibraryIdentity
from openemux.ui.library_metadata import LibraryMetadata
from openemux.ui.library_relink import LibraryRelink
from openemux.ui.library_pages import LibraryPages, is_mixed_scope
from openemux.ui.retranslate import RetranslateRegistry
from openemux.ui.save_history_ui import SaveHistoryActions
from openemux.ui.scene_background import SceneBackground
from openemux.ui.smart_playlists import SmartPlaylists
from openemux.ui.theme_crossfade import ThemeCrossfade
from openemux.ui.console_icons import console_icon
from openemux.ui.icons import (
    DELETE_ICON, EDIT_ICON, MOON_ICON, SELECT_ALL_ICON, SHARE_ICON, SUN_ICON, SYNC_COVERS_ICON,
)
from openemux.ui.captures import SUBTITLE_KEYS as CAPTURE_SUBTITLE_KEYS, CaptureActions, CapturesPage
from openemux.ui.starting_points import StartingPointActions
from openemux.ui.statistics_page import StatisticsPage
from openemux.ui.trophy_case import TrophyCase
from openemux.ui.console_sidebar import ConsoleSidebar
from openemux.core.captures import KIND_SCREENSHOTS, KIND_STATES, any_present as captures_present
from openemux.core.game_metadata import display_title
from openemux.ui.file_dialogs import image_filters
# Re-exported: `from openemux.ui.window import FAVORITES_ID` is what the tests
# and the test book already say, and the vocabulary is shared, not the
# window's (issue #237).
from openemux.ui.scopes import (  # noqa: F401
    ALL_CONSOLES_ID,
    COLLECTION_ID_PREFIX,
    FAVORITES_ID,
    HIDDEN_ID,
    LIBRARY_EMPTY_ID,
    RECENT_ID,
    SAVE_STATES_ID,
    SCREENSHOTS_ID,
    STATISTICS_ID,
    TROPHIES_ID,
    collection_scope,
    collection_slug,
    is_capture_scope,
    is_collection_scope,
    is_games_scope,
    landing_view,
    sidebar_row_ids,
)
from openemux.ui.rom_context import RomContextMenuServices
from openemux.ui.task_banner import TaskBanner
from openemux.ui.agent_bridge import AgentBridgeHost
from openemux.ui.navigation import NavigationController
from openemux.ui.preferences import PLACES as PREFERENCE_PLACES, OpenEmuxPreferences
from openemux.ui.quick_controller import QuickControllerDialog
from openemux.ui import theme_css, theming
from openemux.ui.welcome import WelcomeAssistant

logger = logging.getLogger(__name__)

#: Slots reserved in the bottom bar for input hints (see set_hints).
MAX_INPUT_HINTS = 8

#: Big Picture (issue 914) always shows the covers and the cartridges at one
#: zoom of its own, the user's being left alone and back on the way out: the
#: largest, 200% (issue 953). The games take the whole width and a game's
#: details are a page of their own (issue 975), so nothing shares the row with
#: them; the couch scale (``bigpicture.theme``) makes everything else bigger.
BIG_PICTURE_ZOOM = ZOOM_LEVELS[-1]

#: The console sidebar's width: (min, max) px and the share of the window.
DEFAULT_SIDEBAR_WIDTHS = (260, 360)
DEFAULT_SIDEBAR_FRACTION = 0.28
#: With a theme's sidebar width (issue 1012): the width is the ceiling, and
#: a narrow window still takes the sidebar down to this, by this share.
THEMED_SIDEBAR_MIN = 200
THEMED_SIDEBAR_FRACTION = 0.4



def _custom_frame_listener(window_ref):
    """The cartridge_render listener for one window, called off the main thread."""

    def listener(console, color):
        window = window_ref()
        if window is not None:
            GLib.idle_add(window.custom_frame_ready, console, color)

    return listener



def platform_accel(accel):
    """``accel`` with ``<Primary>`` spelled as this platform's primary modifier.

    GTK parses ``<Primary>`` as Control everywhere, macOS included, where the
    primary modifier is Command -- ``<Meta>`` to GTK. Without this, Control+Q
    would quit on a Mac and Command+Q would not.
    """
    return accel.replace("<Primary>", "<Meta>") if IS_MACOS else accel

class OpenEmuxWindow(Adw.ApplicationWindow):
    def __init__(self, application, **kwargs):
        super().__init__(application=application, **kwargs)

        self.config_manager = application.config_manager
        self.locale = self.config_manager.get_locale()
        self._share_coordinator = None
        #: Playing together (issue 1075), made on first use.
        self._netplay_coordinator = None
        self.set_title("OpenEmux")
        self._setup_window_icon()
        self.set_default_size(*self._default_window_size())
        # A game library is a full-screen kind of app: open maximised every
        # time. The share-of-the-monitor default is what un-maximising gives
        # back, and leaving Big Picture's fullscreen lands here again (issue 965).
        self.maximize()
        # Minimum size required for the adaptive breakpoint to compute layout.
        self.set_size_request(360, 420)
        self.load_css()

        self.roms_path = self.config_manager.get_roms_path()
        #: The base ROMs picked by hand for ROM patches (issue 1169).
        self.patch_bases = PatchBaseStore(self.config_manager.store_path("rom_patch_bases"))
        self.scanner = RomScanner(self.roms_path, patch_bases=self.patch_bases)
        self.playlist_manager = PlaylistManager(self.config_manager, self.scanner)
        # Smart playlists (issue 1170): their games come from the library, so
        # the window resolves them for the manager.
        self.smart_playlists = SmartPlaylists(self)
        self.collection_manager = CollectionManager(
            self.config_manager.get_playlists_dir() / "collections",
            entries_loader=self.playlist_manager.entries_for_paths,
            smart_resolver=self._resolve_smart_playlist,
        )
        self.current_console = None
        # Every content-stack page, its grid and its load state: one owner
        # for the four dictionaries that used to move separately (issue #237).
        self.pages = LibraryPages(self)
        # Every save state and every screenshot (issue 1133): two pages of
        # their own, outside the ROM pages above, and the menus they share
        # with Game details.
        self.capture_actions = CaptureActions(self)
        self.capture_pages = {
            SAVE_STATES_ID: CapturesPage(self, KIND_STATES),
            SCREENSHOTS_ID: CapturesPage(self, KIND_SCREENSHOTS),
        }
        self.connect("notify::is-active", self._on_active_changed)
        self.play_history = PlayHistory(self.config_manager.get_play_history_file())
        # The start and length of every session (issue 1457).
        self.play_sessions = PlaySessions(self.config_manager.get_play_sessions_file())
        # The page that sums them by week, month and year (issue 1458).
        self.statistics = StatisticsPage(self)
        # Copies of each game's save after every session (issue 1168).
        self.save_history = SaveHistory(
            self.config_manager.get_save_history_dir(),
            # A Dreamcast game's memory card is in its set (issue 1213).
            cards=getattr(self.config_manager, "vmu_cards", None),
        )
        self.save_history_actions = SaveHistoryActions(self)
        # Save states pinned under their game with a name (issue 1215).
        self.starting_points = StartingPointStore(self.config_manager.get_starting_points_dir())
        self.starting_point_actions = StartingPointActions(self)
        # What the user knows about each game, the Table's columns and the
        # ScreenScraper lookup (issues 1023 and 1024).
        self.metadata = LibraryMetadata(self)
        self.game_metadata = self.metadata.store
        #: The Game details dialog on screen, if any (issue 1082).
        self.game_details = None
        # RetroAchievements in the library (issue 1026).
        self.achievements = LibraryAchievements(self)
        # Which No-Intro / Redump dump each game is (issue 1211).
        self.identity = LibraryIdentity(self)
        # Games moved in the file manager keep their data (issue 1209).
        self.relink = LibraryRelink(self)
        # What the user hid from the library (issue 1459).
        self.hidden_games = HiddenGames(self)
        # The games mastered or completed (issue 1476).
        self.trophy_case = TrophyCase(self)
        #: Every console with games, and those with a game to list: a console
        #: whose games are all hidden is only in the first.
        self.library_consoles = []
        self.visible_consoles = []
        # The queued "remember this view" idle, so a sweep through the sidebar
        # is one write and not one per row (issue #383).
        self._remember_view_source = None
        self._cover_sync_running = False
        # Missing and outdated cores offered over the library (issue 1394).
        self.core_offers = CoreOffers(self)
        # Every job that writes to the core folder -- the deferred sweep and
        # the missing-core repair -- holds this one flag, so they never run
        # at the same time (issue #512).
        self._core_job_running = False
        # The repair alone, which is what the Preferences row shows.
        self._core_repair_running = False
        self._core_repair_task = None
        self._scan_running = False
        # A rescan asked for while one was running, to run when it ends (#225).
        self._rescan_pending = None
        # Steps waiting for the library to show what is on disk: run once the
        # scans running or queued now have refreshed it (run_after_rescan).
        self._after_rescan = []
        self.imports = ImportFlow(self)
        # Renaming, merging and assigning console folders (issue 1147).
        self.folder_actions = ConsoleFolderActions(self)
        # The whole library in one file, and back (issue 1461).
        self.library_backup = LibraryBackupFlow(self)
        # A ROM double-clicked in the file manager (OpenEmuxApplication.do_open).
        self.open_files = OpenFilesFlow(self)
        # Callbacks that re-apply translated text, registered where each
        # widget is built -- see _translatable.
        self._retranslate = RetranslateRegistry()
        # "Show only ROMs without artwork" (issue #127). Session-only: a way
        # to work through the gaps, not a mode to leave the library in.
        self._filter_missing_artwork = False
        # "Only With Achievements" (issue 1026), session-only like the above.
        self._filter_has_achievements = False
        # The progress banner's registry. Created before the header bars, so
        # a task begun during construction is remembered until there is a
        # banner to draw it on (issue #237).
        self.tasks = TaskBanner(self.t)

        project_root = str(get_project_root())
        self.project_root = Path(project_root)
        # One catalog for the window and the launcher, cached on disk beside
        # the config and warmed on a worker once the window is up (issue
        # 908): the first right-click on a card no longer parses the info
        # directory on the main thread.
        self.core_catalog = CoreCatalog(
            project_root=self.project_root,
            cache_file=self.config_manager.config_dir / "cores_catalog.json",
        )
        self.core_catalog.downloadable_label = lambda name: self.t("core.extra.pending", name=name)
        self.core_catalog.version_label = lambda name, version: self.t(
            "core.label_with_version", name=name, version=version
        )
        self.core_catalog.offer_downloads = self._extra_core_installer().available()
        # The latest choice asked for per console or game: a download that
        # ends after the user picked something else must not overwrite it.
        self._core_choice_seq = {}
        # Optional cores being downloaded now, by filename (issue 1025): a
        # second pick of the same one waits for the first.
        self._extra_core_jobs = {}
        # One preset index per process, cached beside the config (issue
        # 904): the launcher used to build its own by walking the shader
        # packs on the first launch.
        self.shader_catalog = ShaderCatalog(
            runtime_dir=self.config_manager.get_runtime_dir(),
            cache_file=self.config_manager.config_dir / "shaders_index.json",
        )
        self.runtime_manager = RuntimeManager(
            project_root,
            self.config_manager,
            core_catalog=self.core_catalog,
            shader_catalog=self.shader_catalog,
        )
        # Launch, the relaunch dance and the runtime poll: one collaborator,
        # because they only make sense together (issue #237).
        self.game = GameSession(self)
        # Games in Steam's library, for the Steam Deck's Game Mode (issue 1164).
        self.steam = SteamFlow(self)
        # Covers downloaded by a running sync, waiting for a batched reveal
        # (issue #187): flushed by size, by time, or when the sync moves on
        # to another console.
        self._reveal_pending = []
        self._reveal_timer = None
        #: True while "Search everywhere" moves to the All page, so the
        #: selection handler keeps the query instead of clearing it (issue 906).
        self._carrying_search_query = False
        #: Big Picture, the couch layout (issue 914): off until F11, the
        #: Guide button, the header button or the "Start in Big Picture"
        #: setting. The shell is built on first use.
        self._big_picture = False
        #: Big Picture's in-game pause menu, built on first use, and whether
        #: it is showing (issue 957).
        self.pause_menu = None
        self.pause_menu_open = False
        #: The "Find the best settings" test running now (issue 1530), or None.
        self.graphics_bench = None
        self.big_picture_shell = None
        # The card transitions follow the desktop's animation setting (issue
        # 915): a class on the window the CSS keys off.
        self._gtk_settings = Gtk.Settings.get_default()
        if self._gtk_settings is not None:
            self._gtk_settings.connect("notify::gtk-enable-animations", self._sync_animations_class)
        self._sync_animations_class()
        #: The tour waits for the first games (issue 909); the folder picker
        #: asks for covers once the scan it started has counted them.
        self._welcome_pending = False
        self._offer_covers_after_scan = False
        self._rom_context_services = RomContextMenuServices(self)

        self.toast_overlay = Adw.ToastOverlay()
        # A theme change fades from the old look, laid over everything here.
        fade_overlay = Gtk.Overlay(child=self.toast_overlay)
        self.set_content(fade_overlay)
        self.theme_fade = ThemeCrossfade(
            fade_overlay, background_ready=lambda: self.scene_background.ready())
        #: Where toasts go while an AI agent's call runs (issue 1031); None
        #: the rest of the time. See add_toast.
        self._toast_sink = None

        self._preferences_dialog = None
        self._update_download_url = DEFAULT_DOWNLOAD_URL

        # ----- Navigation split view (sidebar + content), HIG-adaptive -----
        self.content_stack = Adw.ViewStack()
        self.content_stack.connect("notify::visible-child-name", self._on_visible_child_changed)

        self.split_view = Adw.NavigationSplitView()
        self.split_view.set_min_sidebar_width(DEFAULT_SIDEBAR_WIDTHS[0])
        self.split_view.set_max_sidebar_width(DEFAULT_SIDEBAR_WIDTHS[1])
        self.split_view.set_sidebar_width_fraction(DEFAULT_SIDEBAR_FRACTION)
        self.sidebar = ConsoleSidebar(self)
        # navigation.py steers the list directly, so it keeps a plain name.
        self.console_list = self.sidebar.list_box
        self.split_view.set_sidebar(self.sidebar.page)
        # What a custom theme's sidebar image paints (issue 1012).
        self.sidebar.page.add_css_class("console-sidebar-pane")
        self.split_view.set_content(self._build_content())
        # The desktop layout and Big Picture share the window: one stack,
        # the split view on one side and the couch shell (built on first use)
        # on the other. Nothing is torn down to switch.
        self.mode_stack = Gtk.Stack()
        self.mode_stack.set_hhomogeneous(False)
        self.mode_stack.set_vhomogeneous(False)
        self.mode_stack.add_named(self.split_view, "desktop")
        self.toast_overlay.set_child(self.mode_stack)

        breakpoint = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 550sp"))
        breakpoint.add_setter(self.split_view, "collapsed", True)
        # The content header is dense at full width, so the least used
        # buttons leave first: Controller settings (also in the console's
        # context menu and Preferences), Big Picture (also F11) and the theme
        # toggle (also Preferences > System). With all three in, the header
        # alone is wider than this breakpoint. Search, View mode and
        # Settings, the most used, stay at every width (issue 1044).
        # The controller button's visibility already follows the page, so the
        # breakpoint only flags the width and the same sync decides.
        breakpoint.connect("apply", lambda _b: self._set_header_narrow(True))
        breakpoint.connect("unapply", lambda _b: self._set_header_narrow(False))
        # The selection bar keeps its icons and drops its labels (issue 1568).
        breakpoint.connect("apply", lambda _b: self._set_selection_bar_narrow(True))
        breakpoint.connect("unapply", lambda _b: self._set_selection_bar_narrow(False))
        breakpoint.add_setter(self.big_picture_btn, "visible", False)
        breakpoint.add_setter(self.theme_btn, "visible", False)
        self.add_breakpoint(breakpoint)
        self.narrow_breakpoint = breakpoint

        self._install_actions()

        # ----- Gamepad / keyboard UI navigation -----
        self.navigation = NavigationController(self)
        ui_settings = self.config_manager.get_ui_settings()
        self._gamepad_nav_enabled = ui_settings.get("gamepad_navigation", True)
        # True while the preferences dialog waits for a button/key to bind.
        self.input_capture_active = False
        self.gamepad_navigator = make_navigator(
            on_action=lambda action: GLib.idle_add(self.navigation.on_gamepad_action, action),
            on_connected=lambda name: GLib.idle_add(self.navigation.on_gamepad_connected, name),
            on_disconnected=lambda: GLib.idle_add(self.navigation.on_gamepad_disconnected),
            on_active=lambda name: GLib.idle_add(self.navigation.on_gamepad_active, name),
            # A running game owns the pad; so does the remapping dialog. The
            # preferences switch pauses the reader without tearing the thread
            # down.
            # Big Picture's pause menu, open over a paused game, takes the pad
            # back while it shows (issue 957).
            should_suspend=lambda: (
                not self._gamepad_nav_enabled
                or self.input_capture_active
                or (self.runtime_manager.is_running() and not self.pause_menu_open)
            ),
            # While a game runs in Big Picture, the pad is still watched for
            # the pause gesture, and only for it (issue 957).
            watch_game=lambda: (
                self._big_picture
                and self._gamepad_nav_enabled
                and not self.pause_menu_open
                and self.runtime_manager.is_running()
            ),
        )
        self.gamepad_navigator.swap_confirm_cancel = self.config_manager.get_swap_confirm_cancel()
        self.gamepad_navigator.pause_trigger.set_mode(
            self.config_manager.get_big_picture_settings()["pause_trigger"]
        )
        self.gamepad_navigator.start()
        self.connect("close-request", self._on_close_stop_gamepad)
        self.connect("close-request", self._on_close_stop_game)
        # A setting changed in the last half second is still waiting for its
        # debounced write (issue 905).
        self.connect("close-request", self._on_close_flush_config)
        # The last word on where the library was left (issue #383). The
        # per-navigation write is what survives a crash or a session logout;
        # this one catches a view changed by something other than the sidebar.
        self.connect("close-request", self._on_close_remember_view)
        # Custom cartridge shells are made in the background (issue 983);
        # the cards wearing one redraw when it is ready. A weak reference,
        # since the listener outlives nothing it should keep alive.
        self._custom_frame_listener = _custom_frame_listener(weakref.ref(self))
        cartridge_render.add_custom_frame_listener(self._custom_frame_listener)
        self.connect("close-request", self._on_close_drop_frame_listener)

        self._install_escape_handler()

        # AI agents through openemux-mcp (issue 1031): listening only while
        # Settings > AI Agents allows it.
        self.agents = AgentBridgeHost(self)
        self.agents.sync()
        self.connect("close-request", self._on_close_stop_agents)

        self._click_debug_controller = Gtk.GestureClick()
        self._click_debug_controller.set_button(0)
        self._click_debug_controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        self._click_debug_controller.connect("pressed", self._on_global_click_pressed)
        self.add_controller(self._click_debug_controller)

        # Open where the user left it (issue #383). A stored view that is gone
        # by now -- a console with no ROMs any more, a deleted collection, the
        # favorites emptied -- is landing_view()'s problem, and it falls back
        # to Favorites or All by the same rule a rescan uses.
        self.refresh_library(preferred_view=self._startup_view())
        self._start_startup_scan()
        self._warm_core_catalog()
        self._maybe_show_bootstrap_warning()
        self._maybe_announce_flatpak_migration()
        # A repair that starts chains the deferred sweep from its done handler.
        if not self._start_core_repair():
            self._start_deferred_asset_download()
        self._start_update_check()
        self._start_extra_core_update()
        # Missing cores and newer builds, offered over the library (issue 1394).
        self.core_offers.start()
        GLib.timeout_add_seconds(1, self.game.poll)
        # `--big-picture`, or the setting: into the couch layout once the
        # window is on screen, so the fullscreen request has a surface.
        if self._wants_big_picture_at_start():
            GLib.idle_add(self._enter_big_picture_at_start)

    @property
    def _core_job_running(self):
        """Whether a job is writing the core folder (issue #512)."""
        return self._core_job_flag

    @_core_job_running.setter
    def _core_job_running(self, running):
        changed = running != getattr(self, "_core_job_flag", None)
        self._core_job_flag = running
        # The cores banner hides while a job runs and looks again after it
        # (issue 1394).
        offers = getattr(self, "core_offers", None)
        if changed and offers is not None:
            offers.on_core_job(running)

    def _warm_core_catalog(self):
        """Scan the core directories on a worker, so the first menu finds them scanned."""
        Thread(
            target=self._warm_core_catalog_worker, daemon=True, name="openemux-core-catalog"
        ).start()

    def _warm_core_catalog_worker(self):
        self.core_catalog.warm_up()
        GLib.idle_add(self._on_core_catalog_warm)

    def _on_core_catalog_warm(self):
        """The rescan is done: what is on screen names the cores again.

        Menus and choosers are built each time they open, so they read the new
        scan by themselves. The rows already built do not: Preferences › Cores,
        an open game details dialog, Big Picture's console settings and game
        details would go on naming the old versions after "Update cores"
        (issue 1405).
        """
        dialog = self._open_preferences_dialog()
        if dialog is not None:
            dialog.relabel_core_rows()
        if self.game_details is not None:
            self.game_details.sync_core_row()
        if self.big_picture_shell is not None:
            self.big_picture_shell.cores_changed()
        return GLib.SOURCE_REMOVE

    def _on_assets_banner_clicked(self, _banner):
        self.assets_banner.set_revealed(False)
        self._start_deferred_asset_download()

    def _on_covers_banner_clicked(self, _banner):
        self.covers_banner.set_revealed(False)
        self._start_cover_sync(scope="all", selected_console=None)

    def prepare_console_core(self, console, on_progress=None, cancel_event=None, rom_path=None):
        """Have a core for ``console`` before a launch, fetching it when none is there.

        ``"ready"`` when the launcher resolves one (or just downloaded one),
        ``"cancelled"`` or ``"failed"`` otherwise (issue 909). Called from
        the session's launch worker, never on the main thread.

        A game or console set to an optional core that is not on disk gets it
        first (issue 1025); that download failing answers ``"failed"`` or
        ``"mismatch"``, and the game does not start on some other core.
        """
        launcher = self.runtime_manager.retroarch_launcher
        chosen = self._chosen_core(console, rom_path)
        if is_extra_core(chosen) and not launcher.resolve_core_file(chosen):
            state = self._extra_core_installer().install(
                chosen, on_progress=on_progress, cancel_event=cancel_event
            )
            if state in (EXTRA_CANCELLED, EXTRA_MISMATCH):
                return state
            if state == EXTRA_READY:
                self.core_catalog.refresh()
            elif state == "failed":
                return state
            # Unavailable here (no build for this machine, downloads off): the
            # launcher passes over a missing choice, as for any other core.
        core_path = launcher.resolve_core_path(console, rom_path)
        if core_path:
            return self._prepare_system_pack(console, core_path, on_progress, cancel_event)
        if get_opt_in_core_candidates(console) and not get_downloadable_core_candidates(console):
            # Only a core the user fetches on purpose runs it (issue 1142).
            return "opt_in"
        state = FirstBootBootstrapper(self.config_manager).download_console_core(
            console, on_progress=on_progress, cancel_event=cancel_event
        )
        if state == "ready":
            # The catalog cached what was on disk; the launcher resolves
            # through it (issue 908).
            self.core_catalog.refresh()
            # And the console's "no core" banner can go (issue 1394).
            GLib.idle_add(self.core_offers.refresh_idle)
            return self._prepare_system_pack(
                console, launcher.resolve_core_path(console, rom_path), on_progress, cancel_event
            )
        return state

    def _prepare_system_pack(self, console, core_path, on_progress=None, cancel_event=None):
        """Fetch the system files ``core_path`` reads, when still owed (issue 1359).

        ``"ready"`` unless the download was cancelled: without the files the
        game still starts, and a failure is said with a toast, like a core's.
        """
        state = FirstBootBootstrapper(self.config_manager).download_system_pack(
            console, core_path, on_progress=on_progress, cancel_event=cancel_event
        )
        if state == "cancelled":
            return state
        if state == "failed":
            text = self.t("toast.system_files_failed", console=get_system_display_name(console))
            GLib.idle_add(self._system_files_toast, text)
        return "ready"

    def _system_files_toast(self, text):
        self._core_toast(text, 6)
        return GLib.SOURCE_REMOVE

    def _chosen_core(self, console, rom_path=None):
        """The core the user picked for this game, else for its console, else ``None``."""
        if rom_path:
            rom_core = self.config_manager.get_rom_core_override(rom_path)
            if rom_core:
                return rom_core
        return self.config_manager.get_console_core_override(console)

    def _extra_core_installer(self):
        """Installs optional cores where the buildbot's go (issue 1025)."""
        core_dir = RetroArchBuildbotUpdater(self.config_manager).core_dir
        return ExtraCoreInstaller(
            self.config_manager, core_dir, schedule=schedule_for(self.config_manager)
        )

    def install_extra_core(self, filename, on_done=None):
        """Download an optional core under the task banner, then ``on_done(state)``.

        ``state`` is one of :mod:`openemux.core.extra_cores`' outcomes, and
        ``on_done`` always runs later on the main loop, never inside the
        caller: a picker's handler may revert its own row from it.
        """
        name = self.core_catalog.display_name_for(filename)
        waiting = self._extra_core_jobs.get(filename)
        if waiting is not None:
            waiting.append(on_done)
            return
        self._extra_core_jobs[filename] = [on_done]
        cancel_event = Event()
        task_id = self.tasks.begin(
            "cores", self.t("status.extra_core.downloading", core=name), on_cancel=cancel_event.set
        )

        def _on_progress(evt):
            GLib.idle_add(self.tasks.update, task_id, evt.get("current", 0), evt.get("total", 0))

        def _worker():
            try:
                if is_opt_in_core(filename):
                    # From the buildbot, like the other cores, but only now
                    # that the user picked it (issue 1142).
                    state = FirstBootBootstrapper(self.config_manager).download_opt_in_core(
                        filename, on_progress=_on_progress, cancel_event=cancel_event
                    )
                else:
                    state = self._extra_core_installer().install(
                        filename, on_progress=_on_progress, cancel_event=cancel_event
                    )
            except Exception:
                logger.exception("optional core install crashed")
                state = "failed"
            GLib.idle_add(self._on_extra_core_done_ui, task_id, filename, name, state)

        Thread(target=_worker, daemon=True).start()

    def _on_extra_core_done_ui(self, task_id, filename, name, state):
        self.tasks.finish(task_id)
        if state == EXTRA_READY:
            self.core_catalog.refresh()
            self.core_offers.refresh()
            self._core_toast(self.t("toast.extra_core.installed", core=name))
        elif state == EXTRA_MISMATCH:
            self._core_toast(self.t("toast.extra_core.mismatch", core=name), timeout=6)
        elif state != EXTRA_CANCELLED:
            self._core_toast(self.t("toast.extra_core.failed", core=name), timeout=6)
        for callback in self._extra_core_jobs.pop(filename, []):
            if callback is not None:
                callback(state)
        return GLib.SOURCE_REMOVE

    def core_needs_download(self, filename):
        """Whether choosing ``filename`` downloads it first (an optional core not on disk)."""
        return (
            bool(filename)
            and (is_extra_core(filename) or is_opt_in_core(filename))
            and not self.core_catalog.is_installed(filename)
        )

    def _with_core(self, filename, apply, on_done=None, target=None):
        """Run ``apply`` once ``filename`` is installed; ``on_done(applied)`` after.

        A core that is there (or Automatic, ``None``) applies at once; an
        optional core not downloaded yet applies only after it is installed,
        so a failure leaves the previous choice in place (issue 1025).
        """
        seq = self._core_choice_seq.get(target, 0) + 1
        self._core_choice_seq[target] = seq
        if not self.core_needs_download(filename):
            apply()
            if on_done is not None:
                on_done(True)
            return

        def _installed(state):
            # Applied only if nothing else was chosen for the same console or
            # game while it downloaded.
            applied = state == EXTRA_READY and self._core_choice_seq.get(target) == seq
            if applied:
                apply()
            if on_done is not None:
                on_done(applied)

        self.install_extra_core(filename, _installed)

    def set_console_core(self, console, core_filename, on_done=None):
        """Persist a console's core (``None``: Automatic), downloading it first if needed."""
        self._with_core(
            core_filename,
            lambda: self.config_manager.set_console_core_override(console, core_filename),
            on_done,
            target=("console", console),
        )

    def _start_extra_core_update(self):
        """Bring installed optional cores up to their latest build, in the background.

        Asks the network nothing when none is installed (issue 1025), and at
        most once a week (issue 1423, :meth:`ExtraCoreInstaller.update_installed`).
        """
        installer = self._extra_core_installer()
        if not installer.available() or not installer.load_record():
            return False

        def _worker():
            try:
                updated = installer.update_installed()
            except Exception:
                logger.exception("optional core update crashed")
                updated = []
            if updated:
                GLib.idle_add(self._on_extra_cores_updated_ui, updated)

        Thread(target=_worker, daemon=True, name="openemux-extra-cores").start()
        return True

    def _on_extra_cores_updated_ui(self, updated):
        logger.info("optional cores updated: %s", ", ".join(updated))
        self.core_catalog.refresh()
        self._warm_core_catalog()
        return GLib.SOURCE_REMOVE

    def _start_deferred_asset_download(self):
        """Fetch the cores and shaders the first boot left for later.

        The first boot waits only for what makes every console playable (issue
        #442); the remaining ~200 cores and the second shader pack come down
        here, under the task banner, while the library is already usable.
        Owed until a sweep finishes clean, so a sweep cut short by closing the
        app resumes at the next launch. An install whose sweep was done before
        RetroArch's fonts and icons were part of it fetches only those, once
        (issue 1108), and the same for the system files a core reads, such as
        PPSSPP's (issue 1359).
        """
        if self._core_job_running:
            return False
        sweep_owed = self.config_manager.deferred_assets_pending()
        if (
            not sweep_owed
            and not menu_assets_owed(self.config_manager)
            and not owed_packs(self.config_manager)
        ):
            return False
        self._core_job_running = True
        cancel_event = Event()
        if sweep_owed:
            label = "status.cores.downloading"
        elif menu_assets_owed(self.config_manager):
            label = "status.assets.downloading"
        else:
            label = "status.system_files.downloading"
        task_id = self.tasks.begin("cores", self.t(label), on_cancel=cancel_event.set)

        def _on_progress(evt):
            GLib.idle_add(
                self.tasks.update, task_id, evt.get("current", 0), evt.get("total", 0)
            )

        def _worker():
            try:
                bootstrapper = FirstBootBootstrapper(self.config_manager)
                download = (
                    bootstrapper.download_deferred_assets
                    if sweep_owed
                    else bootstrapper.download_menu_assets
                )
                summary = download(on_progress=_on_progress, cancel_event=cancel_event)
            except Exception as exc:
                # The done handler is what clears the running flag; a worker
                # that dies before reaching it must still reach it (#214).
                logger.exception("deferred asset download crashed")
                summary = {"error": str(exc)}
            GLib.idle_add(self._on_deferred_assets_done_ui, task_id, summary)

        Thread(target=_worker, daemon=True).start()
        return True

    def _on_deferred_assets_done_ui(self, task_id, summary):
        self._core_job_running = False
        self.tasks.finish(task_id)
        # Owed still, and not by the user's choice: say so where it stays
        # readable, with a way to try again now (issue 909).
        failed = bool(summary.get("failed")) or bool(summary.get("error"))
        # RetroArch's fonts and icons fetched alone (issue 1108) are retried
        # at every start until they arrive; a banner about cores and shaders
        # nobody asked for, on every start of an offline machine, is not.
        if summary.get("assets_only"):
            failed = False
        self.assets_banner.set_revealed(failed and not summary.get("cancelled"))
        # Both catalogs cached what was on disk when the window opened; the
        # cores and presets that just arrived are invisible until they rescan.
        # Each catalog is one object for the window and the launcher (issues
        # 908 and 904).
        self.core_catalog.refresh()
        self.shader_catalog.refresh()
        self._warm_core_catalog()
        logger.info(
            "deferred asset download finished: failed=%s cancelled=%s error=%s",
            summary.get("failed"),
            summary.get("cancelled"),
            summary.get("error"),
        )
        return GLib.SOURCE_REMOVE

    def _start_core_repair(self, manual=False):
        """Bring back the cores some console names that are no longer on disk.

        The first boot is never re-run: replacing the Windows app folder with
        a new release drops every core it held while the config still says
        they were downloaded (issue #512). At start-up this runs only after a
        completed first boot with the updater on, and stays silent unless
        something is actually missing; ``manual`` is the Preferences row, which
        always reports. Returns whether a repair started.
        """
        if self._core_job_running:
            if manual:
                self._core_toast(self.t("toast.cores.verify.busy"))
            return False
        if not manual:
            if self.config_manager.get_bootstrap_state().get("status") != "completed":
                return False
            if not self.config_manager.get_retroarch_updater_settings()["enabled"]:
                return False
        self._core_job_running = True
        self._core_repair_running = True
        self._notify_core_repair_running(True)
        cancel_event = Event()
        label = self.t("status.cores.repairing" if manual else "status.cores.restoring")

        def _begin_task(_missing):
            self._core_repair_task = self.tasks.begin(
                "cores", label, on_cancel=cancel_event.set
            )
            return GLib.SOURCE_REMOVE

        def _update_task(current, total):
            if self._core_repair_task:
                self.tasks.update(self._core_repair_task, current, total)
            return GLib.SOURCE_REMOVE

        # An idle callback is starved while the row's spinner animates on a
        # slow renderer -- the frame clock is always due before it -- so the
        # repair reports back at the default priority instead.
        def _on_progress(evt):
            GLib.idle_add(
                _update_task,
                evt.get("current", 0),
                evt.get("total", 0),
                priority=GLib.PRIORITY_DEFAULT,
            )

        def _worker():
            # The check touches the disk, so it runs here and not on the main
            # loop; the banner only appears once something is found missing.
            try:
                summary = FirstBootBootstrapper(self.config_manager).repair_missing_cores(
                    on_progress=_on_progress,
                    cancel_event=cancel_event,
                    manual=manual,
                    on_missing=lambda missing: GLib.idle_add(
                        _begin_task, missing, priority=GLib.PRIORITY_DEFAULT
                    ),
                )
            except Exception as exc:
                # The done handler is what clears the running flag (#214).
                logger.exception("core repair crashed")
                summary = {"error": str(exc)}
            GLib.idle_add(
                self._on_core_repair_done_ui, manual, summary, priority=GLib.PRIORITY_DEFAULT
            )

        Thread(target=_worker, daemon=True).start()
        return True

    def _on_core_repair_done_ui(self, manual, summary):
        self._core_job_running = False
        self._core_repair_running = False
        if self._core_repair_task:
            self.tasks.finish(self._core_repair_task)
            self._core_repair_task = None
        if summary.get("downloaded"):
            # One catalog for the window and the launcher (issue 908).
            self.core_catalog.refresh()
            self._warm_core_catalog()
        message = self._core_repair_message(manual, summary)
        if message:
            self._core_toast(*message)
        self._notify_core_repair_running(False)
        # Owed before the repair, or owed again because the folder was empty.
        # Not right after the user cancelled a core download, though: the
        # debt stays recorded and the next launch picks it up.
        if not summary.get("cancelled"):
            self._start_deferred_asset_download()
        return GLib.SOURCE_REMOVE

    def _core_repair_message(self, manual, summary):
        """The toast for a finished repair, as (text, timeout), or None.

        The start-up repair speaks only when it brought something back; a
        failure there is logged and retried at the next launch.
        """
        if summary.get("error"):
            if not manual:
                return None
            count = len(summary.get("missing") or []) or 1
            return self._counted("toast.cores.verify.failed", count, error=summary["error"]), 6
        if summary.get("disabled"):
            return (self.t("toast.cores.verify.disabled"), 3) if manual else None
        if summary.get("failed"):
            if not manual:
                return None
            text = self._counted(
                "toast.cores.verify.failed",
                summary["failed"],
                error=_first_failure_reason(summary),
            )
            return text, 6
        downloaded = summary.get("downloaded", 0)
        if downloaded:
            key = "toast.cores.verify.downloaded" if manual else "toast.cores.restored"
            return self._counted(key, downloaded), 3
        if manual and not summary.get("cancelled"):
            return self.t("toast.cores.verify.ok"), 3
        return None

    # -- updating installed cores (issue 1360) ---------------------------------
    def _start_core_update(self, only=None):
        """Replace the installed buildbot cores that have a newer build.

        Only ever on the user's action: the Preferences row, or the cores
        banner, which passes ``only`` for a console's cores (issue 1394). Shares the repair's running flags, so
        the two never download into the same folder at once and both rows
        show busy. Returns whether the update started.
        """
        if self._core_job_running:
            self._core_toast(self.t("toast.cores.verify.busy"))
            return False
        self._core_job_running = True
        self._core_repair_running = True
        self._notify_core_repair_running(True)
        cancel_event = Event()
        self._core_repair_task = self.tasks.begin(
            "cores", self.t("status.cores.update.checking"), on_cancel=cancel_event.set
        )

        def _relabel(_outdated):
            if self._core_repair_task:
                self.tasks.update(self._core_repair_task, label=self.t("status.cores.updating"))
            return GLib.SOURCE_REMOVE

        def _update_task(current, total):
            if self._core_repair_task:
                self.tasks.update(self._core_repair_task, current, total)
            return GLib.SOURCE_REMOVE

        def _on_progress(evt):
            GLib.idle_add(
                _update_task,
                evt.get("current", 0),
                evt.get("total", 0),
                priority=GLib.PRIORITY_DEFAULT,
            )

        def _worker():
            try:
                updater = RetroArchBuildbotUpdater(
                    self.config_manager, schedule=schedule_for(self.config_manager)
                )
                summary = updater.update_installed_cores(
                    on_progress=_on_progress,
                    on_outdated=lambda outdated: GLib.idle_add(
                        _relabel, outdated, priority=GLib.PRIORITY_DEFAULT
                    ),
                    cancel_event=cancel_event,
                    only=only,
                )
            except Exception as exc:
                # The done handler is what clears the running flag (#214).
                logger.exception("core update crashed")
                summary = {"error": str(exc)}
            GLib.idle_add(self._on_core_update_done_ui, summary, priority=GLib.PRIORITY_DEFAULT)

        Thread(target=_worker, daemon=True, name="openemux-core-update").start()
        return True

    def _on_core_update_done_ui(self, summary):
        self._core_job_running = False
        self._core_repair_running = False
        if self._core_repair_task:
            self.tasks.finish(self._core_repair_task)
            self._core_repair_task = None
        if summary.get("downloaded"):
            self.core_catalog.refresh()
            self._warm_core_catalog()
        message = self._core_update_message(summary)
        if message:
            self._core_toast(*message)
        self._notify_core_repair_running(False)
        # What is still outdated is only known from the index (issue 1394).
        self.core_offers.after_update(summary)
        return GLib.SOURCE_REMOVE

    def _core_update_message(self, summary):
        """The toast for a finished update, as (text, timeout), or None."""
        if summary.get("error"):
            return self.t("toast.cores.update.check_failed", error=summary["error"]), 6
        if summary.get("disabled"):
            return self.t("toast.cores.verify.disabled"), 3
        # Before the counts: a core already downloading when the user pressed
        # Cancel still lands, and "Updated N cores" would contradict them.
        if summary.get("cancelled"):
            return None
        if summary.get("failed"):
            text = self._counted(
                "toast.cores.update.failed",
                summary["failed"],
                error=_first_failure_reason(summary),
            )
            return text, 6
        downloaded = summary.get("downloaded", 0)
        if downloaded:
            return self._counted("toast.cores.update.done", downloaded), 3
        return self.t("toast.cores.update.ok"), 3

    def _counted(self, key, count, **kwargs):
        """The ``.one`` variant of ``key`` for a single item, ``key`` otherwise."""
        if count == 1:
            return self.t(f"{key}.one", **kwargs)
        return self.t(key, count=count, **kwargs)

    def _open_preferences_dialog(self):
        """The Preferences dialog when it is on screen, else None."""
        dialog = self._preferences_dialog
        if dialog is not None and dialog.get_parent() is not None:
            return dialog
        return None

    def _core_toast(self, text, timeout=3):
        # A toast title is markup, and a download error carries text like
        # "<urlopen error ...>" that would leave the toast blank.
        text = GLib.markup_escape_text(text)
        dialog = self._open_preferences_dialog()
        if dialog is not None:
            dialog._toast(text, timeout)
            return
        toast = Adw.Toast(title=text)
        toast.set_timeout(timeout)
        self.add_toast(toast)

    def _notify_core_repair_running(self, running):
        dialog = self._open_preferences_dialog()
        if dialog is not None:
            dialog.set_core_job_running(running)

    def _start_update_check(self):
        """Ask GitHub for a newer release, at every start (issue 1585).

        Only a ``Retry-After`` GitHub sent holds it (issue 1423); meanwhile the
        banner shows what the last check found, if that is still newer than
        this version. Never waits: the request runs on its own thread. A
        failed check (offline, rate limited) keeps showing what the last good
        one found (issue 1442).
        """
        settings = self.config_manager.get_update_settings()
        self._update_download_url = settings["download_url"]
        if not settings["check_on_startup"]:
            logger.info("update check: disabled by config")
            return
        schedule = schedule_for(self.config_manager)
        if not schedule.due(APP_UPDATE):
            self._on_update_check_done(cached_update(schedule, __version__))
            return

        def _on_done(release):
            # The run is already recorded: after a failure the schedule still
            # holds the last good release, after a success the one just read.
            if not release:
                release = cached_update(schedule, __version__)
            GLib.idle_add(self._on_update_check_done, release)

        check_for_update_async(
            __version__,
            _on_done,
            api_url=settings["api_url"],
            timeout=settings["timeout_seconds"],
            schedule=schedule,
        )

    def _on_update_check_done(self, release):
        # No release, a failed check or already up to date: stay quiet.
        if not release:
            return False
        self._update_download_url = release.get("url") or self._update_download_url
        self.update_banner.set_title(
            self.t("banner.update.available", version=release["version"])
        )
        self.update_banner.set_revealed(True)
        return False

    def _on_update_banner_clicked(self, _banner):
        logger.info("update banner: opening %s", self._update_download_url)
        self.update_banner.set_revealed(False)
        self._open_uri(self._update_download_url)

    def _open_uri(self, uri):
        launcher = Gtk.UriLauncher.new(uri)
        launcher.launch(self, None, self._on_uri_launched)

    def _on_uri_launched(self, launcher, result):
        try:
            launcher.launch_finish(result)
        except GLib.Error as exc:
            logger.info("failed to open uri: %s", exc)
            self._toast(self.t("toast.update.open_failed"), timeout=4)

    def _on_global_click_pressed(self, gesture, n_press, x, y):
        button = gesture.get_current_button()
        # Avoid Gtk.Widget.pick() here: dropdown/popover interactions may trigger
        # compute_point assertions while transient widgets are being recycled.
        target = self.get_focus()
        # DEBUG on purpose: this fires on every mouse press anywhere in the
        # window, which at INFO buried the log in click traces (issue #221).
        # It is a debugging aid -- run with the root logger at DEBUG to get it.
        logger.debug(
            "ui click: button=%s presses=%s target=%s view=%s current_console=%s x=%.1f y=%.1f",
            button,
            n_press,
            self._describe_widget(target),
            self.content_stack.get_visible_child_name(),
            self.current_console,
            x,
            y,
        )

    def _describe_widget(self, widget):
        if widget is None:
            return "None"
        name = widget.__class__.__name__
        if isinstance(widget, Gtk.Button):
            child = widget.get_child()
            if isinstance(child, Gtk.Label):
                return f"{name}(label={child.get_text()})"
            return f"{name}(button)"
        if isinstance(widget, Gtk.Label):
            return f"{name}(text={widget.get_text()})"
        if isinstance(widget, Gtk.Image):
            return f"{name}(icon={widget.get_icon_name()})"
        return name

    def _on_visible_child_changed(self, _stack, _param):
        logger.info(
            "ui view changed: visible_view=%s current_console=%s",
            self.content_stack.get_visible_child_name(),
            self.current_console,
        )
        self._sync_console_header_controls()

    def _console_scope_id(self):
        """The console this page is showing, or None.

        All, Favourites and a collection each span several consoles, so there
        is no single input profile to jump to from them.
        """
        scope = self.current_console
        return scope if scope in SYSTEM_IDS else None

    def _sync_console_header_controls(self):
        """Show the header controls that only make sense on a console page."""
        button = getattr(self, "console_input_btn", None)
        if button is None:
            return  # called before the header exists
        narrow = getattr(self, "_header_narrow", False)
        button.set_visible(self._console_scope_id() is not None and not narrow)
        # The layout menu is about game cards: the capture pages (issue 1133)
        # and Statistics (issue 1458) have none.
        view_mode = getattr(self, "view_mode_button", None)
        if view_mode is not None:
            view_mode.set_visible(is_games_scope(self.current_console))

    def _on_console_input_clicked(self):
        console = self._console_scope_id()
        if console is not None:
            self.open_quick_controller(console)

    def _set_header_narrow(self, narrow):
        """The narrow breakpoint drops the controller button (issue 1044)."""
        self._header_narrow = narrow
        self._sync_console_header_controls()

    def t(self, key, **kwargs):
        # Escaped on the way out: these strings become GTK labels, tooltips
        # and toasts, and the ones interpolating a ROM name can carry a lone
        # surrogate from a non-UTF-8 filename. GTK cannot take one -- it
        # raises inside PyGObject and takes the whole render with it (#214).
        return display_text(tr(self.locale, key, **kwargs))

    def _setup_window_icon(self):
        images_dir = Path(__file__).parent / "assets" / "images"
        icon_theme = Gtk.IconTheme.get_for_display(self.get_display())
        icon_theme.add_search_path(str(images_dir))
        icon_name = self.get_application().get_application_id() or "logo"
        if hasattr(Gtk.Window, "set_default_icon_name"):
            Gtk.Window.set_default_icon_name(icon_name)
        if hasattr(self, "set_icon_name"):
            self.set_icon_name(icon_name)

    def load_css(self):
        css_provider = Gtk.CssProvider()
        css_path = os.path.join(os.path.dirname(__file__), "style.css")
        css_provider.load_from_path(css_path)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(),
            css_provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )

    def _build_content(self):
        """Build the content pane: an Adw.NavigationPage with a toolbar view."""
        toolbar = Adw.ToolbarView()

        header = Adw.HeaderBar()
        self.window_title = Adw.WindowTitle.new(self.t("app.title"), "")
        header.set_title_widget(self.window_title)

        # The end buttons are packed by how often they are used (issue 1044):
        # pack_end fills from the window controls inwards, so the most used
        # one goes first and sits at the edge, where the pointer finds it
        # fastest. Left to right they read Controller settings, Big Picture,
        # Theme, Search, View mode, Settings -- and GTK's tab order follows
        # the same child order, so focus moves the way the eye does.

        # The primary menu lives only in the sidebar header, so Preferences
        # cost a trip through the hamburger -- and once the split view
        # collapses, a back-navigation first. The action already exists, so
        # this is only a second way in (issue #131). The most used button in
        # the header, so it stays at every width (issue 1044).
        self.preferences_btn = Gtk.Button()
        # preferences-system-symbolic, not emblem-system-symbolic: several
        # common icon themes draw the latter as a hamburger, which would put
        # two identical menu glyphs in adjacent header bars.
        self.preferences_btn.set_icon_name("preferences-system-symbolic")
        self._translatable(lambda: self.preferences_btn.set_tooltip_text(self.t("header.preferences")))
        self.preferences_btn.set_action_name("win.preferences")
        header.pack_end(self.preferences_btn)

        header.pack_end(self._build_view_mode_button())

        self.search_button = Gtk.ToggleButton()
        self.search_button.set_icon_name("system-search-symbolic")
        self._translatable(lambda: self.search_button.set_tooltip_text(self.t("header.search.toggle")))
        header.pack_end(self.search_button)

        header.pack_end(self._build_theme_button())

        # Big Picture, one click away for a mouse user too: the way to a
        # couch layout should not depend on knowing F11 (issue 914).
        self.big_picture_btn = Gtk.Button()
        self.big_picture_btn.set_icon_name("video-display-symbolic")
        self._translatable(lambda: self.big_picture_btn.set_tooltip_text(self.t("header.big_picture")))
        self.big_picture_btn.set_action_name("win.big-picture")
        header.pack_end(self.big_picture_btn)

        # This console's quick controller setup (issue 1578). Only shown on a
        # console's own page: on All, Favourites or a collection there is no
        # single console to configure. The least used button, and the
        # farthest from the edge: coming and going with the page, it moves
        # none of the others (issue 1044). The narrow width hides it too;
        # both go through _sync_console_header_controls.
        self.console_input_btn = Gtk.Button()
        self.console_input_btn.set_icon_name("input-gaming-symbolic")
        self._translatable(lambda: self.console_input_btn.set_tooltip_text(self.t("header.console_input")))
        self.console_input_btn.set_visible(False)
        self.console_input_btn.connect(
            "clicked", lambda _b: self._on_console_input_clicked()
        )
        header.pack_end(self.console_input_btn)

        refresh_btn = Gtk.Button()
        refresh_btn.set_icon_name("view-refresh-symbolic")
        self._translatable(lambda: refresh_btn.set_tooltip_text(self.t("header.refresh")))
        refresh_btn.connect("clicked", self._on_refresh_clicked)
        header.pack_start(refresh_btn)

        # A split button: the main part still opens the file picker in one
        # click, the arrow offers the other way games come in (issue #611).
        self.import_btn = Adw.SplitButton()
        self.import_btn.set_icon_name("folder-download-symbolic")
        self._translatable(lambda: self.import_btn.set_tooltip_text(self.t("header.import")))
        self._translatable(lambda: self.import_btn.set_dropdown_tooltip(self.t("header.import_more")))
        # Rebuilt on a language change: a Gio.Menu's labels are fixed once set.
        self._translatable(lambda: self.import_btn.set_menu_model(self._build_import_menu()))
        self.import_btn.connect("clicked", lambda _b: self.imports.open_picker())
        header.pack_start(self.import_btn)

        self.covers_btn = Gtk.Button()
        self.covers_btn.set_icon_name("emblem-photos-symbolic")
        self._translatable(lambda: self.covers_btn.set_tooltip_text(self.t("header.sync_covers")))
        self.covers_btn.connect("clicked", self._on_sync_covers_clicked)
        header.pack_start(self.covers_btn)

        toolbar.add_top_bar(header)

        # Search revealed on demand (HIG: search is a mode, not a permanent field).
        self.search_entry = Gtk.SearchEntry()
        self.search_entry.set_hexpand(True)
        self.search_entry.connect("search-changed", self._on_search_changed)
        # Enter launches the one match or lands on the first (issue 906).
        self.search_entry.connect("activate", self._on_search_activate)
        # The scope is said in the placeholder; a console page offers the
        # whole library one click away, with the query kept (issue 906).
        self.search_everywhere_button = Gtk.Button()
        self.search_everywhere_button.add_css_class("flat")
        self.search_everywhere_button.set_visible(False)
        self.search_everywhere_button.connect("clicked", self._on_search_everywhere)
        self._translatable(
            lambda: self.search_everywhere_button.set_label(self.t("search.everywhere"))
        )
        search_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        search_row.append(self.search_entry)
        search_row.append(self.search_everywhere_button)
        self.search_bar = Gtk.SearchBar()
        self.search_bar.set_key_capture_widget(self)
        self.search_bar.connect_entry(self.search_entry)
        self.search_bar.set_child(search_row)
        # Escape closes the bar: the query goes with it and the focus comes
        # back to the games (issue 906).
        self.search_bar.connect("notify::search-mode-enabled", self._on_search_mode_changed)
        self.search_button.bind_property(
            "active", self.search_bar, "search-mode-enabled",
            GObject.BindingFlags.BIDIRECTIONAL,
        )
        toolbar.add_top_bar(self.search_bar)

        # Progress banner replaces the former custom status bar (HIG feedback).
        self.banner = Adw.Banner()
        self.banner.set_revealed(False)
        self.tasks.attach(self.banner)
        toolbar.add_top_bar(self.banner)

        # Kept separate from the progress banner: that one is driven by the task
        # registry and shows one task at a time, so it has no room for a notice
        # that stays up until acted on.
        self.update_banner = Adw.Banner()
        self.update_banner.set_revealed(False)
        self.update_banner.set_button_label(self.t("banner.update.action"))
        self.update_banner.connect("button-clicked", self._on_update_banner_clicked)
        toolbar.add_top_bar(self.update_banner)

        # After the first scan: the covers are one click away (issue 909).
        self.covers_banner = Adw.Banner()
        self.covers_banner.set_revealed(False)
        self._translatable(lambda: self.covers_banner.set_button_label(self.t("banner.covers.action")))
        self.covers_banner.connect("button-clicked", self._on_covers_banner_clicked)
        toolbar.add_top_bar(self.covers_banner)

        # The background download could not finish (offline, most likely):
        # say what will be fetched later, and offer to try now (issue 909).
        self.assets_banner = Adw.Banner()
        self.assets_banner.set_revealed(False)
        self._translatable(lambda: self.assets_banner.set_title(self.t("banner.assets.failed")))
        self._translatable(lambda: self.assets_banner.set_button_label(self.t("banner.assets.retry")))
        self.assets_banner.connect("button-clicked", self._on_assets_banner_clicked)
        toolbar.add_top_bar(self.assets_banner)

        # Missing cores and newer builds, for the scope on screen (issue
        # 1394). It defers to the assets banner, whose Retry covers more.
        self.assets_banner.connect("notify::revealed", lambda *_a: self.core_offers.sync())
        self._translatable(lambda: self.core_offers.sync())
        toolbar.add_top_bar(self.core_offers.banner)

        # A search that matches nothing says so, over whichever page is
        # showing, with a way out (issue 906).
        self.search_empty = Adw.StatusPage(icon_name="system-search-symbolic")
        self.search_empty.set_visible(False)
        empty_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        empty_actions.set_halign(Gtk.Align.CENTER)
        self.search_empty_clear = Gtk.Button()
        self.search_empty_clear.add_css_class("pill")
        self.search_empty_clear.connect("clicked", lambda _b: self.search_entry.set_text(""))
        self._translatable(lambda: self.search_empty_clear.set_label(self.t("search.empty.clear")))
        empty_actions.append(self.search_empty_clear)
        self.search_empty_everywhere = Gtk.Button()
        self.search_empty_everywhere.add_css_class("pill")
        self.search_empty_everywhere.add_css_class("suggested-action")
        self.search_empty_everywhere.set_visible(False)
        self.search_empty_everywhere.connect("clicked", self._on_search_everywhere)
        self._translatable(
            lambda: self.search_empty_everywhere.set_label(self.t("search.everywhere"))
        )
        empty_actions.append(self.search_empty_everywhere)
        self.search_empty.set_child(empty_actions)
        # Registered once both buttons exist: the placeholder and the offer
        # are re-said on a language change too.
        self._translatable(lambda: self._sync_search_scope(self.current_console))
        content_overlay = Gtk.Overlay()
        # What a custom theme's "Library" color and picture paint (issue
        # 1011), on the overlay so the live scene below can draw over it.
        content_overlay.add_css_class("library-area")
        # A ready-made theme's picture, laid out live for the library's shape
        # under the pages, which take the overlay's size.
        self.scene_background = SceneBackground()
        # The overlay takes its expansion from this child, not from the
        # pages: without it, Big Picture's box would give the pages no height.
        self.scene_background.set_hexpand(True)
        self.scene_background.set_vexpand(True)
        content_overlay.set_child(self.scene_background)
        content_overlay.add_overlay(self.content_stack)
        content_overlay.set_measure_overlay(self.content_stack, True)
        content_overlay.add_overlay(self.search_empty)
        toolbar.set_content(content_overlay)
        # Big Picture borrows the overlay -- the page stack and the search's
        # empty state -- and gives it back to this toolbar view on the way out.
        self.content_toolbar = toolbar
        self.content_overlay = content_overlay
        # Installed on the stack rather than on each grid so that every page —
        # including the empty-library Adw.StatusPage — accepts dropped ROMs.
        self.imports.install_drop_target(self.content_stack)
        self._install_zoom_gestures(self.content_stack)

        toolbar.add_bottom_bar(self._build_selection_bar())
        # Above the tip bar, whose "Log" button opens it: the panel slides up
        # out of the bar that controls it.
        self.log_panel = LogPanel(self)
        toolbar.add_bottom_bar(self.log_panel.widget)
        toolbar.add_bottom_bar(self._build_tip_bar())

        page = Adw.NavigationPage.new(toolbar, self.t("app.title"))
        page.set_tag("content")
        self.content_page = page
        return page

    #: Toolbar icon per view mode. The two grid modes share one: the popover's
    #: radio marks which of them is on, and swapping the button's icon between
    #: two near-identical grids reads as noise.
    VIEW_MODE_ICONS = {
        "cover": "view-grid-symbolic",
        "cartridge": "view-grid-symbolic",
        "list": "view-list-symbolic",
    }

    def _build_theme_button(self):
        """One click between light and dark (issue #198).

        The icon shows what the click *gives* you -- a sun while the app is
        dark, a moon while it is light -- rather than what is on screen, so
        the button reads as an action instead of a status light. The full
        three-way choice, "System" included, lives in Preferences > System.
        """
        self.theme_btn = Gtk.Button()
        self.theme_btn.connect("clicked", self._on_theme_toggle_clicked)
        # Under "System" the desktop can flip the appearance while the app is
        # open, and the icon has to follow it.
        #
        # Adw.StyleManager.get_default() lives as long as the process, so a
        # handler left connected to it keeps this window alive after it is
        # closed -- the closure holds `self`. The id is kept and dropped on
        # close-request (issue #237).
        self._style_manager = Adw.StyleManager.get_default()
        self._style_manager_handler = self._style_manager.connect(
            "notify::dark", lambda *_: self._sync_theme_button()
        )
        # The Table's column dividers get stronger in high contrast (issue
        # 1543): GTK 4.14 has no prefers-contrast media query, so the CSS
        # keys off a class on the window, as with .animated.
        self._high_contrast_handler = self._style_manager.connect(
            "notify::high-contrast", self._sync_high_contrast_class
        )
        self._sync_high_contrast_class()
        self.connect("close-request", self._on_close_disconnect_style_manager)
        # A custom theme's sizes the widgets read themselves (issue 1012).
        self._theme_grid_metrics = (None, None)
        theming.add_listener(self._on_theme_painted)
        self._on_theme_painted()
        self._translatable(self._sync_theme_button)
        self._sync_theme_button()
        return self.theme_btn

    def _sync_theme_button(self):
        button = getattr(self, "theme_btn", None)
        if button is None:
            return  # a retranslate that ran before the header was built
        dark = theming.is_dark()
        button.set_icon_name(SUN_ICON if dark else MOON_ICON)
        button.set_tooltip_text(
            self.t("header.theme.to_light" if dark else "header.theme.to_dark")
        )

    def _on_theme_painted(self):
        """Follow a theme's sidebar width, grid gap and card size (issue 1012).

        The width is a ceiling: the split view still shares a narrow window
        (fraction) and collapses at its breakpoint as before, so a wide
        sidebar never squeezes the library out. The grid only rebuilds when
        its gap or card size really changed -- a color change repaints by CSS.
        """
        metrics = theme_css.layout_metrics(theming.current_paint().values)
        width = metrics.get("sidebar_width")
        if width is None:
            self.split_view.set_min_sidebar_width(DEFAULT_SIDEBAR_WIDTHS[0])
            self.split_view.set_max_sidebar_width(DEFAULT_SIDEBAR_WIDTHS[1])
            self.split_view.set_sidebar_width_fraction(DEFAULT_SIDEBAR_FRACTION)
        else:
            self.split_view.set_min_sidebar_width(min(width, THEMED_SIDEBAR_MIN))
            self.split_view.set_max_sidebar_width(width)
            self.split_view.set_sidebar_width_fraction(THEMED_SIDEBAR_FRACTION)
        grid = (metrics.get("grid_gap"), metrics.get("card_scale"))
        if grid == self._theme_grid_metrics:
            return
        self._theme_grid_metrics = grid
        pages = getattr(self, "pages", None)
        if pages is not None and not getattr(self, "_big_picture", False):
            pages.invalidate_contents()
            self._reload_current_page()

    def _on_close_disconnect_style_manager(self, *_args):
        """Let go of the process-lifetime style manager on the way out."""
        theming.remove_listener(self._on_theme_painted)
        for name in ("_style_manager_handler", "_high_contrast_handler"):
            handler = getattr(self, name, None)
            if handler is not None:
                self._style_manager.disconnect(handler)
                setattr(self, name, None)
        return False

    def _sync_high_contrast_class(self, *_args):
        """``.high-contrast`` on the window while the desktop asks for it (issue 1543)."""
        enabled = bool(self._style_manager.get_high_contrast())
        if enabled:
            self.add_css_class("high-contrast")
        else:
            self.remove_css_class("high-contrast")
        return enabled

    def _on_theme_toggle_clicked(self, _button):
        ui = self.config_manager.get_ui_settings()
        theme = toggled_theme(theming.is_dark(), ui["theme_light"], ui["theme_dark"])
        self.config_manager.set_theme(theme)
        self.theme_fade.run(lambda: theming.apply_settings(self.config_manager))
        self._sync_theme_button()

    def _build_view_mode_button(self):
        """The layout switcher, in the header where the user browses.

        It used to be a switch buried in Preferences, which is the wrong place
        for something people flip while looking at their library. The zoom
        controls live in the same menu, as they do in GNOME Files.
        """
        self.view_mode_button = Gtk.MenuButton()
        self._translatable(lambda: self.view_mode_button.set_tooltip_text(self.t("header.view_mode")))
        self._populate_view_mode_menu()
        return self.view_mode_button

    def _populate_view_mode_menu(self):
        """(Re)build the layout menu so it acts on the page in view.

        The menu is scope-aware: its heading names the scope being edited and
        the "Use the global layout" item reflects whether this page follows the
        global default or carries its own layout. It is rebuilt when the scope
        changes so both stay honest.
        """
        scope_label = self.sidebar.label_for(self._current_scope())
        # Everything the menu is built from (issue 1050). Every layout change
        # and every account change asks for a rebuild, and most of them would
        # build the very same popover, zoom stepper included. A click on
        # another page still rebuilds it: its heading names the page.
        key = (
            scope_label,
            self.locale,
            self._view_mode,
            tuple(self._sort_orders_for_scope()),
            self.achievements.enabled(),
            (tuple(self.config_manager.get_table_columns()), self.config_manager.get_table_art())
            if self._view_mode == VIEW_MODE_LIST
            else None,
        )
        if key == getattr(self, "_view_mode_menu_key", None) and self.view_mode_button.get_popover() is not None:
            return
        self._view_mode_menu_key = key
        menu = Gio.Menu()

        # The scope banner, and the toggle between global and this page's own.
        scope_section = Gio.Menu()
        scope_section.append(self.t("layout.follow_global"), "win.layout-follow-global")
        menu.append_section(self.t("layout.scope_header", scope=scope_label), scope_section)

        mode_section = Gio.Menu()
        for mode in VIEW_MODES:
            mode_section.append(self.t(f"view_mode.{mode}"), f"win.view-mode::{mode}")
        menu.append_section(None, mode_section)

        # Sorting sits behind a submenu: six orders as a flat list would bury
        # the three view modes above them.
        sort_menu = Gio.Menu()
        for order in self._sort_orders_for_scope():
            sort_menu.append(self.t(f"sort_order.{order}"), f"win.sort-order::{order}")
        sort_section = Gio.Menu()
        sort_section.append_submenu(self.t("header.sort_by"), sort_menu)
        if self._view_mode == VIEW_MODE_LIST:
            # Which metadata the Table shows (issue 1023); Title always. One
            # custom item: its check buttons keep the menu open (issue 1039).
            columns_menu = Gio.Menu()
            columns_item = Gio.MenuItem.new(None, None)
            columns_item.set_attribute_value("custom", GLib.Variant("s", "table-columns"))
            columns_menu.append_item(columns_item)
            sort_section.append_submenu(self.t("header.columns"), columns_menu)
        menu.append_section(None, sort_section)

        # A filter, not a layout -- but this is the menu people already open
        # to change what the library shows them (issue #127).
        filter_section = Gio.Menu()
        filter_section.append(
            self.t("filter.missing_artwork"), "win.filter-missing-artwork"
        )
        if self.achievements.enabled():
            filter_section.append(
                self.t("filter.has_achievements"), "win.filter-has-achievements"
            )
        # ScreenScraper for the games on this page (issue 1024).
        filter_section.append(self.t("header.lookup_metadata"), "win.lookup-metadata")
        menu.append_section(None, filter_section)

        zoom_section = Gio.Menu()
        zoom_item = Gio.MenuItem.new(None, None)
        # A custom item: a menu model cannot express a -/+ stepper, and
        # Gtk.PopoverMenu fills the slot with whatever widget is registered
        # under this id.
        zoom_item.set_attribute_value("custom", GLib.Variant("s", "zoom"))
        zoom_section.append_item(zoom_item)
        menu.append_section(None, zoom_section)

        self.view_mode_button.set_menu_model(menu)
        self.view_mode_button.set_icon_name(
            self.VIEW_MODE_ICONS.get(self._view_mode, "view-grid-symbolic")
        )
        # Re-setting the model rebuilds the popover, so the zoom stepper has to
        # be registered against the fresh one every time.
        popover = self.view_mode_button.get_popover()
        if popover is not None:
            popover.add_child(self._build_zoom_controls(), "zoom")
            if self._view_mode == VIEW_MODE_LIST:
                popover.add_child(self.metadata.build_column_chooser(), "table-columns")

    def _build_zoom_controls(self):
        """A -/+ stepper with the current percentage between the buttons."""
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        box.add_css_class("zoom-controls")

        self.zoom_out_button = Gtk.Button.new_from_icon_name("zoom-out-symbolic")
        self.zoom_out_button.add_css_class("circular")
        self.zoom_out_button.add_css_class("flat")
        # Owned by the stepper, not by the window: this whole box is built
        # again every time the layout menu is repopulated, which is every
        # sidebar click. Registering unowned left two closures behind per
        # click, replayed in full on the next language change (issue #237).
        self._translatable(
            lambda: self.zoom_out_button.set_tooltip_text(self.t("header.zoom.out")),
            owner=box,
        )
        self.zoom_out_button.connect("clicked", lambda _b: self._step_zoom(-1))

        self.zoom_label = Gtk.Label()
        self.zoom_label.set_hexpand(True)
        self.zoom_label.add_css_class("numeric")

        self.zoom_in_button = Gtk.Button.new_from_icon_name("zoom-in-symbolic")
        self.zoom_in_button.add_css_class("circular")
        self.zoom_in_button.add_css_class("flat")
        self._translatable(
            lambda: self.zoom_in_button.set_tooltip_text(self.t("header.zoom.in")),
            owner=box,
        )
        self.zoom_in_button.connect("clicked", lambda _b: self._step_zoom(1))

        for child in (self.zoom_out_button, self.zoom_label, self.zoom_in_button):
            box.append(child)
        self._sync_zoom_controls()
        return box

    def _sync_zoom_controls(self):
        if not hasattr(self, "zoom_label"):
            return
        self.zoom_label.set_label(f"{zoom_percent(self._zoom)}%")
        self.zoom_out_button.set_sensitive(can_zoom(self._zoom, -1))
        self.zoom_in_button.set_sensitive(can_zoom(self._zoom, 1))

    def _step_zoom(self, delta):
        self._apply_zoom(zoom_step(self._zoom, delta))

    def _install_zoom_gestures(self, widget):
        """Ctrl + wheel and pinch zoom the library (issue 1045).

        On the page stack, so every view gets it; in the capture phase, so the
        page's scroller does not scroll first. Dialogs are not inside the
        stack, so they never see it.
        """
        self._scroll_zoom = ScrollZoomAccumulator()
        scroll = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.VERTICAL)
        scroll.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        scroll.connect("scroll", self._on_zoom_scroll)
        scroll.connect("scroll-end", lambda _c: self._scroll_zoom.reset())
        widget.add_controller(scroll)
        self._pinch_origin = self._zoom
        pinch = Gtk.GestureZoom.new()
        pinch.connect("begin", self._on_zoom_pinch_begin)
        pinch.connect("scale-changed", self._on_zoom_pinch)
        widget.add_controller(pinch)

    def _on_zoom_scroll(self, controller, _dx, dy):
        """Step the zoom with Ctrl held; anything else scrolls as usual."""
        if not dy or self._scroll_from_popover(controller):
            # A sideways Ctrl+scroll (dy 0) still scrolls the Table view, and
            # a menu open over the grid scrolls itself rather than zooming.
            return False
        ctrl = controller.get_current_event_state() & Gdk.ModifierType.CONTROL_MASK
        if not ctrl or self._big_picture:
            self._scroll_zoom.reset()
            return False
        notch = SURFACE_NOTCH if controller.get_unit() == Gdk.ScrollUnit.SURFACE else WHEEL_NOTCH
        steps = self._scroll_zoom.feed(dy, notch)
        if steps:
            self._step_zoom(steps)
        return True

    def _scroll_from_popover(self, controller):
        """True when the scroll happened in a popover attached inside the stack.

        A popover is a surface of its own, yet its events travel through the
        widget it hangs off, so the page stack's capture controller sees them.
        """
        event = controller.get_current_event()
        native = self.content_stack.get_native()
        if event is None or native is None:
            return False
        return event.get_surface() != native.get_surface()

    def _on_zoom_pinch_begin(self, _gesture, _sequence):
        self._pinch_origin = self._zoom

    def _on_zoom_pinch(self, _gesture, scale):
        """Spread to zoom in, pinch to zoom out, one level per threshold.

        Counted from the zoom the pinch began on, so fingers that overshoot a
        limit and come back land on that zoom again; ``_apply_zoom`` ignores
        a level already showing.
        """
        if self._big_picture:
            return
        self._apply_zoom(zoom_step(self._pinch_origin, pinch_steps(scale)))

    def _apply_zoom(self, zoom):
        """Resize the artwork on every grid-based layout and remember it."""
        zoom = normalize_zoom(zoom)
        if zoom == self._zoom or getattr(self, "_big_picture", False):
            # Big Picture's zoom is fixed; the desktop's stays as it was.
            return
        self._write_scope_display("zoom", zoom)
        self._sync_zoom_controls()
        self._reload_current_page()
        self._toast(self.t("toast.zoom", percent=zoom_percent(zoom)), timeout=1)

    def _current_scope(self):
        """The page whose layout the controls edit: a console, All or Favorites."""
        return self.current_console or ALL_CONSOLES_ID

    # ----- the layout of the page being looked at -------------------------
    #
    # Read from the config for the current scope, never stored. These used to
    # be three fields kept in step by hand with the stateful actions and the
    # per-scope overrides -- three copies of one fact, and every path that
    # changed the layout had to remember all three (issue #237). The config is
    # the owner; the actions are a view of it, synced in one place
    # (_refresh_scope_settings); nothing else holds a copy.

    def display_settings_for(self, scope):
        """The layout a page of ``scope`` is built with.

        The scope's saved layout, except while Big Picture is on: then the
        zoom is ``BIG_PICTURE_ZOOM`` whatever was saved (issue 953). A copy,
        so the saved settings are never touched by the override.
        """
        settings = dict(self.config_manager.get_display_settings(scope))
        if getattr(self, "_big_picture", False):
            settings["zoom"] = BIG_PICTURE_ZOOM
            # The games page's view switch (issue 957): Big Picture's own
            # view, so the desktop's per-scope choice is never touched.
            settings["view_mode"] = self.config_manager.get_big_picture_settings()["view_mode"]
            # Not a saved key: tells the grid its cards wear the couch
            # layout's big titles, which must not widen them (issue 954).
            settings["big_picture"] = True
        return settings

    @property
    def _display_settings(self):
        return self.display_settings_for(self._current_scope())

    @property
    def _view_mode(self):
        return self._display_settings["view_mode"]

    @property
    def _zoom(self):
        return self._display_settings["zoom"]

    @property
    def _sort_order(self):
        return self._display_settings["sort_order"]

    def _write_scope_display(self, key, value):
        """Persist a layout change against the right level.

        A page that carries its own layout keeps the change to itself; a page
        following the global default edits the global default -- which is how
        the global can be changed from any page, and why no control here is
        ever a silent no-op.
        """
        scope = self._current_scope()
        if self.config_manager.has_scope_override(scope):
            self.config_manager.set_scope_display(scope, key, value)
        else:
            setter = {
                "view_mode": self.config_manager.set_view_mode,
                "sort_order": self.config_manager.set_sort_order,
                "zoom": self.config_manager.set_zoom,
            }[key]
            setter(value)

    def _refresh_scope_settings(self):
        """Re-read the layout for the current scope and sync every control."""
        settings = self._display_settings

        view_action = self.lookup_action("view-mode")
        if view_action is not None and view_action.get_state().get_string() != settings["view_mode"]:
            view_action.set_state(GLib.Variant("s", settings["view_mode"]))
        sort_action = self.lookup_action("sort-order")
        if sort_action is not None and sort_action.get_state().get_string() != settings["sort_order"]:
            sort_action.set_state(GLib.Variant("s", settings["sort_order"]))
        follow_action = self.lookup_action("layout-follow-global")
        if follow_action is not None:
            follows = not self.config_manager.has_scope_override(self._current_scope())
            if follow_action.get_state().get_boolean() != follows:
                follow_action.set_state(GLib.Variant("b", follows))

        if hasattr(self, "view_mode_button"):
            self._populate_view_mode_menu()
        self._sync_zoom_controls()

    def _on_layout_follow_global_action(self, action, _param):
        follow = not action.get_state().get_boolean()
        action.set_state(GLib.Variant("b", follow))
        scope = self._current_scope()
        if follow:
            self.config_manager.clear_scope_override(scope)
        else:
            # Seed the page's own layout from what it shows now, so unchecking
            # changes nothing until the user actually picks something different.
            self.config_manager.enable_scope_override(scope)
        self._refresh_scope_settings()
        self._reload_current_page()
        key = "toast.layout.global" if follow else "toast.layout.scoped"
        self._toast(self.t(key, scope=self.sidebar.label_for(scope)), timeout=2)

    def _on_view_mode_action(self, action, value):
        mode = normalize_view_mode(value.get_string())
        action.set_state(GLib.Variant("s", mode))
        self._apply_view_mode(mode)

    def _apply_view_mode(self, mode):
        """Switch the library layout and re-render the page being looked at."""
        mode = normalize_view_mode(mode)
        if mode == self._view_mode:
            return
        self._write_scope_display("view_mode", mode)
        if hasattr(self, "view_mode_button"):
            self.view_mode_button.set_icon_name(
                self.VIEW_MODE_ICONS.get(mode, "view-grid-symbolic")
            )
        action = self.lookup_action("view-mode")
        if action is not None and action.get_state().get_string() != mode:
            action.set_state(GLib.Variant("s", mode))
        if hasattr(self, "view_mode_button"):
            # The "Columns" submenu comes and goes with the Table (issue 1023).
            self._populate_view_mode_menu()
        self._reload_current_page()

    def _on_sort_order_action(self, action, value):
        order = normalize_sort_order(value.get_string())
        action.set_state(GLib.Variant("s", order))
        self._apply_sort_order(order)

    def _apply_sort_order(self, order):
        order = normalize_sort_order(order)
        if order == self._sort_order:
            return
        self._write_scope_display("sort_order", order)
        self._reload_current_page()
        self._toast(self.t("toast.sorted", order=self.metadata.sort_label(order)), timeout=2)

    def _sort_orders_for_scope(self):
        """The orders worth offering on the page the user is on.

        "Platform" is dropped from the grouped pages (issue #384): every game
        already sits under its console's header, so picking it would change
        nothing the user can see. Console pages keep the full list -- the
        order is equally inert there, but it has always been, and this issue
        is not the place to change what a console page offers.
        """
        orders = list(SORT_ORDERS)
        if not self.achievements.enabled():
            # Offered only while the library shows achievements (issue 1026).
            orders.remove(SORT_ACHIEVEMENTS)
        if self._scope_groups_by_console():
            return [order for order in orders if order != SORT_PLATFORM]
        return orders

    def _scope_groups_by_console(self):
        """Whether the page on screen draws its games in per-console groups."""
        return is_mixed_scope(self._current_scope())

    def _sorted_roms(self, roms, order=None):
        """Apply the chosen order, reading the disk only when it is needed.

        ``order`` defaults to the current scope's; a page rendered for another
        scope (Favorites refreshed while a console is on screen) passes its own.

        Stat-ing a whole library costs real time on a slow disk, so the lookups
        are wired up only for the orders that actually use them.
        """
        order = order or self._sort_order
        needs_stat = order in SORT_ORDERS_NEEDING_FILE_STAT
        needs_history = order in SORT_ORDERS_NEEDING_HISTORY
        return sort_roms(
            roms,
            order,
            file_stat=self._file_stat_from_index(roms) if needs_stat else None,
            last_played=self.play_history.last_played if needs_history else None,
            play_seconds=self.play_history.play_seconds if needs_history else None,
            metadata=self._sort_value,
            achievements=self.achievements.progress_for,
        )

    def _sort_value(self, path, field):
        """A Table column's value for sorting: the Dump column's from the dump
        check (issue 1211), every other one from the metadata."""
        if field == DUMP_COLUMN:
            return self.identity.cell_text(path)
        return self.game_metadata.value(path, field)

    @classmethod
    def _file_stat_from_index(cls, roms):
        """A ``(size, added)`` lookup that reads the index before the disk.

        The scan writes each ROM's size and arrival time beside the list
        (issue 901), so "recently added" and "file size" on "All" are a
        dictionary lookup per game rather than a stat of the whole library
        on every render. A game the index does not know is stat-ed as before.
        """
        known = {
            rom.get("path", ""): (rom["size"], rom["added"])
            for rom in roms
            if "size" in rom and "added" in rom
        }

        def lookup(path):
            found = known.get(path)
            return found if found is not None else cls._rom_file_stat(path)

        return lookup

    @staticmethod
    def _rom_file_stat(path):
        """``(size, added)`` for a ROM. A file that is gone sorts as unknown."""
        try:
            info = os.stat(path)
        except OSError:
            return 0, 0.0
        # st_ctime, not st_mtime: copying a ROM in preserves the original file's
        # modification time, so "recently added" has to mean when *this* copy
        # appeared, which is what the inode change time records.
        return info.st_size, info.st_ctime

    def _build_selection_bar(self):
        """Actions for a multi-ROM selection, revealed only while one exists.

        Lives below the content next to the tip bar rather than in the header:
        it belongs to what is selected on the page, not to the window.
        """
        self._selected_roms = []
        self._selection_actions = []
        self._selection_bar_narrow = False

        self.selection_label = Gtk.Label()
        self.selection_label.add_css_class("heading")
        self.selection_label.set_hexpand(True)
        self.selection_label.set_xalign(0)
        # Narrow windows give up the count before the buttons' labels.
        self.selection_label.set_ellipsize(Pango.EllipsizeMode.END)

        select_all_button = self._selection_button(SELECT_ALL_ICON, "selection.select_all")
        select_all_button.connect("clicked", lambda _b: self._select_all_visible())

        sync_button = self._selection_button(SYNC_COVERS_ICON, "selection.sync_covers")
        sync_button.connect("clicked", lambda _b: self._sync_covers_for_selection())

        # Many games at once (issue 1029); one game gets its own dialog.
        self.selection_metadata_button = self._selection_button(
            EDIT_ICON, "selection.edit_metadata"
        )
        self.selection_metadata_button.connect(
            "clicked", lambda _b: self.metadata.edit_games(self._selected_roms)
        )

        self.selection_share_button = self._selection_button(
            SHARE_ICON, "share.selection.label", tooltip_key="share.selection.tooltip"
        )
        self.selection_share_button.connect("clicked", lambda _b: self.share_roms(self._selected_roms))

        self.selection_delete_button = self._selection_button(DELETE_ICON, "selection.delete")
        self.selection_delete_button.add_css_class("destructive-action")
        self.selection_delete_button.connect(
            "clicked", lambda _b: self._confirm_delete_roms(self._selected_roms)
        )

        clear_button = Gtk.Button.new_from_icon_name("window-close-symbolic")
        clear_button.add_css_class("flat")
        self._translatable(lambda: clear_button.set_tooltip_text(self.t("selection.clear")))
        clear_button.connect("clicked", lambda _b: self._clear_selection())

        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        box.add_css_class("toolbar")
        box.set_margin_top(6)
        box.set_margin_bottom(6)
        box.set_margin_start(12)
        box.set_margin_end(12)
        for child in (
            self.selection_label, select_all_button, sync_button, self.selection_metadata_button,
            self.selection_share_button, self.selection_delete_button, clear_button,
        ):
            box.append(child)

        self.selection_bar = Gtk.Revealer()
        self.selection_bar.set_child(box)
        self.selection_bar.set_reveal_child(False)
        return self.selection_bar

    def _selection_button(self, icon_name, label_key, tooltip_key=None):
        """One action of the selection bar: a symbolic icon beside its label (issue 1568).

        ``raised`` because a toolbar draws an icon-and-label button flat. The
        content may shrink, ellipsizing its label, so the bar never holds the
        window wider than it is; below the narrow breakpoint the label goes
        and the icon stays, named by the tooltip
        (:meth:`_set_selection_bar_narrow`). ``tooltip_key`` is a tooltip the
        button keeps at every width.
        """
        content = Adw.ButtonContent(icon_name=icon_name, can_shrink=True)
        button = Gtk.Button(child=content)
        button.add_css_class("raised")
        self._selection_actions.append((button, content, label_key, tooltip_key))
        self._translatable(lambda: self._label_selection_button(button, content, label_key, tooltip_key))
        return button

    def _label_selection_button(self, button, content, label_key, tooltip_key):
        label = self.t(label_key)
        content.set_label("" if self._selection_bar_narrow else label)
        # A tooltip is only a description: the name a screen reader reads has
        # to survive the label going away in a narrow window.
        button.update_property([Gtk.AccessibleProperty.LABEL], [label])
        if tooltip_key is not None:
            button.set_tooltip_text(self.t(tooltip_key))
        else:
            button.set_tooltip_text(label if self._selection_bar_narrow else None)

    def _set_selection_bar_narrow(self, narrow):
        """Icons only in the collapsed window, where the labels cannot fit."""
        self._selection_bar_narrow = narrow
        for action in self._selection_actions:
            self._label_selection_button(*action)

    def _on_selection_changed(self, roms):
        self._selected_roms = list(roms)
        count = len(self._selected_roms)
        if count:
            self.selection_label.set_label(self.t("selection.count", count=count))
        self.selection_bar.set_reveal_child(bool(count))
        self.pages.update_master_check()

    def _clear_selection(self):
        grid = self.pages.grid_for(self.current_console)
        if grid:
            grid.clear_selection()
        self._on_selection_changed([])
        self.leave_selection_mode(clear=False)

    def _select_all_visible(self):
        """Ctrl+A / the master checkbox: every ROM the search still shows."""
        grid = self.pages.grid_for(self.current_console)
        if grid:
            grid.select_all()

    # -- gamepad selection mode (issue #78) ----------------------------------

    @property
    def selection_mode_active(self):
        return getattr(self, "_selection_mode", False)

    def enter_selection_mode(self):
        if self.selection_mode_active:
            return
        self._selection_mode = True
        self.navigation.refresh_hints()
        self._toast(self.t("toast.selection_mode.entered"), timeout=3)

    def leave_selection_mode(self, clear=True):
        if not self.selection_mode_active:
            return
        self._selection_mode = False
        if clear:
            self._clear_selection()
        self.navigation.refresh_hints()

    def focus_selection_actions(self):
        """Gamepad Ⓧ in selection mode: put focus on the selection bar."""
        if self._selected_roms and self.selection_bar.get_reveal_child():
            self.selection_bar.get_child().child_focus(Gtk.DirectionType.TAB_FORWARD)

    def _build_tip_bar(self):
        """A quiet single-line hint bar at the bottom of the content pane.

        Deliberately not an Adw.Banner: banners are for things that need acting
        on, and the progress/update banners already own the top of the pane.
        """
        self.tip_label = Gtk.Label()
        self.tip_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.tip_label.set_single_line_mode(True)
        # Without this the label centres itself across the whole bar and reads as
        # detached from the bulb sitting at the far left.
        self.tip_label.set_xalign(0)
        self.tip_label.set_halign(Gtk.Align.START)
        self.tip_label.add_css_class("caption")
        self.tip_label.add_css_class("dim-label")

        # OpenEmux's own bulb (Adwaita ships none): a symbolic icon, so it
        # takes the theme's color and scale like every other icon.
        bulb = Gtk.Image.new_from_icon_name(TIP_ICON)
        bulb.add_css_class("dim-label")
        bulb.add_css_class("tip-bar-icon")
        self._tip_bulb = bulb

        # Only on a tip that names a place: it opens that place (issue
        # 1299). A button, so the keyboard and the gamepad reach it like the
        # "Log" toggle; the tip ellipsizes before it does.
        self.tip_action_button = Gtk.Button()
        self.tip_action_button.add_css_class("flat")
        self.tip_action_button.add_css_class("caption")
        self.tip_action_button.add_css_class("tip-action")
        self.tip_action_button.set_valign(Gtk.Align.CENTER)
        self._translatable(lambda: self.tip_action_button.set_label(self.t("tips.show_me")))
        self.tip_action_button.connect("clicked", lambda _b: self._run_tip_action())
        self.tip_action_button.set_visible(False)

        tip_side = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        tip_side.append(bulb)
        tip_side.append(self.tip_label)
        tip_side.append(self.tip_action_button)
        self._tip_side = tip_side

        # Input hints (gamepad glyphs or key names) on the right; filled by the
        # NavigationController through set_hints().
        #
        # The slots are built once and only ever have their text swapped.
        # Appending/removing them per update left the box measuring 0 even with
        # visible children, so it was allocated no width and the keycaps spilled
        # off the right edge of the window.
        self.hint_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.hint_box.set_halign(Gtk.Align.END)
        self._hint_slots = []
        for _ in range(MAX_INPUT_HINTS):
            key = Gtk.Label()
            key.add_css_class("caption")
            key.add_css_class("hint-key")
            text = Gtk.Label()
            text.add_css_class("caption")
            text.add_css_class("dim-label")
            slot = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            slot.append(key)
            slot.append(text)
            slot.set_visible(False)
            self.hint_box.append(slot)
            self._hint_slots.append((slot, key, text))

        # A CenterBox, not a plain Box: the end widget is guaranteed its natural
        # width and the tip ellipsizes into what is left. In a Box the tip's
        # hexpand won the negotiation and pushed the hints off the right edge.
        # The log's own switch, at the far right after the input hints: one
        # click from the library rather than a trip through Settings.
        self.log_toggle = Gtk.ToggleButton()
        self.log_toggle.add_css_class("flat")
        self.log_toggle.add_css_class("log-toggle")
        log_content = Gtk.Box(spacing=6)
        log_content.append(Gtk.Image.new_from_icon_name("utilities-terminal-symbolic"))
        log_label = Gtk.Label()
        self._translatable(lambda: log_label.set_label(self.t("log.toggle")))
        log_content.append(log_label)
        self.log_badge = Gtk.Label()
        self.log_badge.add_css_class("log-badge")
        self.log_badge.set_visible(False)
        log_content.append(self.log_badge)
        self.log_toggle.set_child(log_content)
        self._translatable(lambda: self.log_toggle.set_tooltip_text(self.t("log.toggle.tooltip")))
        self.log_toggle.connect("toggled", lambda b: self.set_log_panel_visible(b.get_active()))

        end_side = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        end_side.append(self.hint_box)
        end_side.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        end_side.append(self.log_toggle)

        bar = Gtk.CenterBox()
        bar.add_css_class("tip-bar")
        bar.set_start_widget(tip_side)
        bar.set_end_widget(end_side)

        self.tip_bar = bar
        self._has_hints = False
        self._tip_deck = TipDeck()
        self._current_tip = None
        self._tip_timeout_id = 0
        self._rotate_tip()
        self.connect("close-request", self._on_close_stop_tips)
        self._apply_tips_visibility(self.config_manager.get_ui_settings()["show_tips"])
        self.set_log_panel_visible(
            self.config_manager.get_ui_settings()["show_log_panel"], persist=False
        )
        return bar

    def set_log_panel_visible(self, visible, persist=True):
        """Open or close the log panel; the bar button and Settings follow."""
        visible = bool(visible)
        self.log_panel.set_open(visible)
        if self.log_toggle.get_active() != visible:
            self.log_toggle.set_active(visible)
        if persist and self.config_manager.get_ui_settings()["show_log_panel"] != visible:
            self.config_manager.set_show_log_panel(visible)

    def update_log_badge(self, count):
        """The red count on the "Log" button: errors since the panel was open."""
        self.log_badge.set_label(str(count) if count < 100 else "99+")
        self.log_badge.set_visible(count > 0)

    def show_bug_report(self):
        BugReportDialog(self).present()

    def _apply_tips_visibility(self, enabled):
        """Show or hide the tip bar, keeping the timer in step.

        Rotating while hidden would burn a wakeup every 15s for nothing, so the
        timer is torn down rather than left running behind an invisible widget.
        """
        bar = getattr(self, "tip_bar", None)
        if bar is None:
            return
        # Only the tip half goes away: the bar itself stays whenever input
        # hints are being shown on its right side.
        self._tips_enabled = bool(enabled)
        self._tip_side.set_visible(self._tips_enabled)
        self._update_tip_bar_visibility()
        if enabled:
            if not getattr(self, "_tip_timeout_id", 0):
                self._rotate_tip()
                self._tip_timeout_id = GLib.timeout_add_seconds(15, self._on_tip_timeout)
        else:
            self._stop_tip_rotation()

    def _update_tip_bar_visibility(self):
        # Always shown now: with tips off and no hints it still carries the
        # "Log" button, and the log must never depend on the tips.
        self.tip_bar.set_visible(True)

    def set_hints(self, pairs):
        """Fill the right side of the bottom bar with (glyph, label) hints."""
        pairs = list(pairs)[:MAX_INPUT_HINTS]
        if self._big_picture and self.big_picture_shell is not None:
            # The couch layout has a hint bar of its own; the desktop's slots
            # stay empty so nothing is drawn twice when the mode ends.
            self.big_picture_shell.set_hints(pairs)
            pairs = []
        for index, (slot, key, text) in enumerate(self._hint_slots):
            if index < len(pairs):
                glyph, label = pairs[index]
                key.set_label(glyph)
                text.set_label(label)
                slot.set_visible(True)
            else:
                slot.set_visible(False)
        self._has_hints = bool(pairs)
        self.hint_box.set_visible(self._has_hints)
        self._update_tip_bar_visibility()

    def _render_tip(self):
        """Re-render the current tip (used on language change too)."""
        label = getattr(self, "tip_label", None)
        if label is None:
            return
        tip = self._current_tip
        label.set_text(render_tip(self.t, tip.key if tip is not None else None))
        self.tip_action_button.set_visible(tip is not None and tip.action is not None)

    def _rotate_tip(self):
        self._current_tip = self._tip_deck.next_tip(self._tip_applies)
        self._render_tip()

    def _tip_applies(self, condition):
        """Answer a tip's condition (``tips.CONDITIONS``), asked only when
        the tip comes up, never in the background."""
        if condition == HAS_GAMES:
            return self._page_has_games()
        if condition == COVERS_MISSING:
            # The page in view, already in memory; stops at the first gap.
            return any(not self._has_local_cover(rom) for rom in self.scope_roms())
        if condition == NO_ACHIEVEMENTS_KEY:
            return not self.config_manager.achievements.get_web_api_key()
        if condition == STEAM_AVAILABLE:
            return self._page_has_games() and self.steam.available()
        if condition == CARTRIDGE_VIEW:
            return self._page_has_games() and self._view_mode == VIEW_MODE_CARTRIDGE
        return True

    def _page_has_games(self):
        """Whether the page in view shows a game: the one "Show me" acts on.

        Not the library's: an empty Favorites page, a page still loading or a
        search that hides every game has no card for the game tips to open.
        """
        grid = self.pages.grid_for(self.current_console)
        return grid is not None and bool(grid.visible_entries())

    def _run_tip_action(self):
        """"Show me": open the place the tip on screen names."""
        tip = self._current_tip
        if tip is None or tip.action is None:
            return
        kind, *target = tip.action
        if kind == ACTION_SETTINGS:
            self._open_preferences(place=target[0])
        elif kind == ACTION_DETAILS:
            self.navigation.focus_game(lambda rom: self.open_game_details(rom, tab=target[0]))
        elif kind == ACTION_GAME_MENU:
            self.navigation.open_game_menu()

    def _on_tip_timeout(self):
        self._rotate_tip()
        return GLib.SOURCE_CONTINUE

    def _stop_tip_rotation(self):
        if getattr(self, "_tip_timeout_id", 0):
            GLib.source_remove(self._tip_timeout_id)
            self._tip_timeout_id = 0

    def _on_close_stop_tips(self, *_args):
        self._stop_tip_rotation()
        return False

    def _build_import_menu(self):
        # Receiving from a device is a way of bringing games in, so it lives
        # next to Import rather than in the primary menu (issue #611).
        menu = Gio.Menu()
        menu.append(self.t("import.menu.import"), "win.import")
        menu.append(self.t("share.menu.receive"), "win.receive-games")
        return menu

    def _build_primary_menu(self):
        # Only entries about the app itself; receiving games sits in the
        # Import button's menu.
        app_section = Gio.Menu()
        app_section.append(self.t("menu.big_picture"), "win.big-picture")
        app_section.append(self.t("menu.preferences"), "win.preferences")
        app_section.append(self.t("menu.shortcuts"), "win.shortcuts")
        app_section.append(self.t("menu.welcome"), "win.welcome")
        app_section.append(self.t("menu.report_bug"), "win.report-bug")
        app_section.append(self.t("menu.about"), "win.about")
        menu = Gio.Menu()
        menu.append_section(None, app_section)
        button = Gtk.MenuButton()
        button.set_icon_name("open-menu-symbolic")
        button.set_menu_model(menu)
        self._translatable(lambda: button.set_tooltip_text(self.t("menu.primary")))
        button.set_primary(True)
        # Held for the gamepad's Select button, which opens this menu from
        # wherever the focus happens to be.
        self.primary_menu_button = button
        return button

    def _install_actions(self):
        # Plain-key accels (Delete, F2, F5) are safe next to the search entry:
        # a focused entry consumes the key press before window accels run.
        # Written <Primary> and registered through platform_accel(), which
        # makes it Command on macOS.
        for name, handler, accels in (
            ("welcome", lambda *_: self._open_welcome(), None),
            ("preferences", lambda *_: self._open_preferences(), ["<Primary>comma"]),
            ("shortcuts", lambda *_: self._show_shortcuts(), ["<Primary>question"]),
            ("about", lambda *_: self._show_about(), None),
            ("report-bug", lambda *_: self.show_bug_report(), None),
            ("receive-games", lambda *_: self.receive_games(), None),
            ("search", lambda *_: self._toggle_search(), ["<Primary>f"]),
            ("rescan", lambda *_: self._on_refresh_clicked(None), ["F5", "<Primary>r"]),
            ("import", lambda *_: self.imports.open_picker(), ["<Primary>o"]),
            ("sync-covers", lambda *_: self._sync_covers_for_current_scope(), ["<Primary><Shift>s"]),
            ("delete-rom", lambda *_: self._delete_selected_or_focused(), ["Delete"]),
            ("select-all", lambda *_: self._select_all_visible(), ["<Primary>a"]),
            ("select-none", lambda *_: self._clear_selection(), ["<Primary><Shift>a"]),
            ("rename-rom", lambda *_: self._rename_focused_rom(), ["F2"]),
            ("toggle-favorite", lambda *_: self._favorite_focused_rom(), ["<Primary>d"]),
            ("focus-pane", lambda *_: self.navigation.toggle_pane_focus(), ["F6"]),
            # Both the main-row and keypad forms: on many layouts Ctrl+"+"
            # arrives as Ctrl+= (no shift), which is why that one is listed too.
            ("zoom-in", lambda *_: self._step_zoom(1), ["<Primary>plus", "<Primary>equal", "<Primary>KP_Add"]),
            ("zoom-out", lambda *_: self._step_zoom(-1), ["<Primary>minus", "<Primary>KP_Subtract"]),
            ("zoom-reset", lambda *_: self._apply_zoom(DEFAULT_ZOOM), ["<Primary>0"]),
            # Big Picture (issue 914): the couch layout. F11 is handled in
            # the capture phase (_on_big_picture_key), not as an accel: with
            # both, one press toggled twice. The Guide button, the header
            # button and the main menu reach the same action.
            ("big-picture", lambda *_: self.toggle_big_picture(), None),
            ("quit", lambda *_: self.get_application().quit(), ["<Primary>q"]),
        ):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", handler)
            self.add_action(action)
            app = self.get_application()
            if accels and app is not None:
                app.set_accels_for_action(f"win.{name}", [platform_accel(a) for a in accels])

        # Stateful, so the header menu draws the current layout as the selected
        # radio entry instead of three identical rows.
        view_mode_action = Gio.SimpleAction.new_stateful(
            "view-mode",
            GLib.VariantType.new("s"),
            GLib.Variant("s", self._view_mode),
        )
        view_mode_action.connect("activate", self._on_view_mode_action)
        self.add_action(view_mode_action)

        sort_order_action = Gio.SimpleAction.new_stateful(
            "sort-order",
            GLib.VariantType.new("s"),
            GLib.Variant("s", self._sort_order),
        )
        sort_order_action.connect("activate", self._on_sort_order_action)
        self.add_action(sort_order_action)
        # The Table's column checks and "Look up game info" (issue 1023).
        self.metadata.register_actions()

        # Whether the page in view follows the global layout or has its own.
        follow_global_action = Gio.SimpleAction.new_stateful(
            "layout-follow-global",
            None,
            GLib.Variant("b", not self.config_manager.has_scope_override(self._current_scope())),
        )
        follow_global_action.connect("activate", self._on_layout_follow_global_action)
        self.add_action(follow_global_action)

        # "Show only ROMs without artwork" (issue #127): a view filter, so it
        # sits with the other view controls rather than in Preferences, and
        # it is deliberately not persisted -- it is a way to work through the
        # gaps, not a mode to leave the library in.
        missing_artwork_action = Gio.SimpleAction.new_stateful(
            "filter-missing-artwork", None, GLib.Variant("b", False)
        )
        missing_artwork_action.connect("activate", self._on_missing_artwork_action)
        self.add_action(missing_artwork_action)
        has_achievements_action = Gio.SimpleAction.new_stateful(
            "filter-has-achievements", None, GLib.Variant("b", False)
        )
        has_achievements_action.connect("activate", self._on_has_achievements_action)
        self.add_action(has_achievements_action)

    def _focused_rom_item(self):
        return RomGrid.item_for_widget(self.get_focus())

    def _delete_selected_or_focused(self):
        if self._selected_roms:
            self._confirm_delete_roms(self._selected_roms)
            return
        item = self._focused_rom_item()
        if item is not None:
            self._confirm_delete_roms([item.rom])

    def _rename_focused_rom(self):
        item = self._focused_rom_item()
        if item is not None:
            self._rename_rom_from_ui(item.rom)

    def _favorite_focused_rom(self):
        item = self._focused_rom_item()
        if item is not None:
            # Through the card so its star badge stays in sync.
            item.toggle_favorite()

    def _install_escape_handler(self):
        """Escape clears the selection, else steps back from grid to sidebar.

        Bubble phase on the window: dialogs, popovers and the search bar all
        consume their own Escape first, so this only sees the leftovers.
        """
        controller = Gtk.EventControllerKey()
        controller.connect("key-pressed", self._on_window_escape)
        self.add_controller(controller)
        # Big Picture's keys, decided in the capture phase (issue 914). Escape:
        # the navigation views inside the mode pop their pages on Escape
        # before a bubble handler runs, so "back" is decided here, with
        # anything that owns its Escape still left alone. F11: handled here
        # rather than as an application accelerator, so the toggle no longer
        # depends on the accel path reaching this window -- in the 1.23.5
        # AppImage on Cinnamon it did not, while the same key worked from
        # the Flatpak. The shortcuts window still lists F11.
        first = Gtk.EventControllerKey()
        first.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        first.connect("key-pressed", self._on_big_picture_key)
        self.add_controller(first)

    def _on_big_picture_key(self, _controller, keyval, _keycode, state):
        if keyval == Gdk.KEY_F11:
            if state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK):
                return False
            if self.input_capture_active:
                return False
            self.toggle_big_picture()
            return True
        if keyval != Gdk.KEY_Escape or not self._big_picture:
            return False
        if self.input_capture_active:
            # The capture's own controller owns Escape: it cancels the
            # capture, and nothing here may pop the page under it.
            return False
        if (
            self.get_visible_dialog() is not None
            or self.navigation._active_popover() is not None
        ):
            return False
        return self._on_window_escape(None, keyval, 0, 0)

    def _on_window_escape(self, _controller, keyval, _keycode, _state):
        if keyval != Gdk.KEY_Escape:
            return False
        if self._selected_roms:
            self._clear_selection()
            return True
        if self._big_picture:
            # Escape is B: the search sheet, then the page, and at home
            # nothing -- B never leaves the mode, so neither does Escape.
            # One Escape too many used to land a keyboard user back on the
            # desktop; F11 and "Back to desktop" are the ways out (issue 914).
            self.big_picture_shell.handle_back()
            return True
        return self.navigation.escape_to_sidebar()

    # ----- Big Picture (issue 914) ----------------------------------------
    @property
    def big_picture(self):
        return self._big_picture

    def _ensure_big_picture_shell(self):
        if self.big_picture_shell is None:
            # Imported here: the mode is one of two, and a desktop session
            # that never leaves the desktop should not pay for its widgets.
            from openemux.ui.bigpicture.shell import BigPictureShell

            self.big_picture_shell = BigPictureShell(self)
            self.mode_stack.add_named(self.big_picture_shell, "big-picture")
            self.mode_stack.add_named(self.big_picture_shell.splash, "bp-splash")
            self.connect("close-request", self._on_close_release_big_picture)
        return self.big_picture_shell

    def _on_close_release_big_picture(self, *_args):
        if self.big_picture_shell is not None:
            self.big_picture_shell.release()
        return False

    def toggle_big_picture(self):
        """The couch layout on and off: fullscreen, the shell in for the desktop.

        The desktop layout is never torn down: the shell borrows the page
        stack and gives it back, so leaving lands on the very desktop that
        was there. The zoom is ``BIG_PICTURE_ZOOM`` while the mode is on and
        games open fullscreen; the user's own settings are left alone.
        """
        self._big_picture = not self._big_picture
        self._set_launch_fullscreen(self._big_picture)
        if self._big_picture:
            shell = self._ensure_big_picture_shell()
            self.add_css_class("big-picture")
            self.mode_stack.set_visible_child_name("big-picture")
            self.fullscreen()
            shell.enter()
        else:
            self.big_picture_shell.leave()
            self.mode_stack.set_visible_child_name("desktop")
            self.remove_css_class("big-picture")
            self.unfullscreen()
            self.set_hints([])
            GLib.idle_add(self.navigation._cmd_focus_grid)
        self._reload_current_page()
        # A page switch in the mode syncs the header's stepper to the mode's
        # zoom; leaving puts it back on the desktop's (issue 953).
        self._sync_zoom_controls()
        logger.info("big picture: %s", "on" if self._big_picture else "off")
        self._toast(
            self.t("big_picture.toast.on" if self._big_picture else "big_picture.toast.off"),
            timeout=2,
        )
        self.navigation.refresh_hints(force=True)
        return self._big_picture

    def _set_launch_fullscreen(self, enabled):
        runtime = getattr(self, "runtime_manager", None)
        launcher = getattr(runtime, "retroarch_launcher", None)
        if launcher is not None:
            launcher.force_fullscreen = enabled

    def _wants_big_picture_at_start(self):
        application = self.get_application()
        if getattr(application, "start_big_picture", False):
            return True
        return bool(self.config_manager.get_big_picture_settings()["start"])

    def _enter_big_picture_at_start(self):
        if not self._big_picture:
            self.toggle_big_picture()
        return GLib.SOURCE_REMOVE

    def open_pause_menu(self):
        """The pause gesture during a game: Big Picture's pause menu (issue 957)."""
        runtime = self.runtime_manager
        if not self._big_picture or not runtime.is_running() or self.pause_menu_open:
            return False
        active = dict(runtime.active_rom or {})
        if not active.get("path"):
            return False
        active["name"] = self.game._game_name(active)
        if self.pause_menu is None:
            from openemux.ui.bigpicture.pause_menu import PauseMenuWindow

            self.pause_menu = PauseMenuWindow(self)
        return self.pause_menu.open(active)

    def open_onscreen_keyboard(self):
        """The pad's way into the search box (issue 914)."""
        if self._big_picture:
            self.big_picture_shell.open_search()
            return None
        if not self.search_entry.get_sensitive():
            return None
        from openemux.ui.onscreen_keyboard import OnScreenKeyboard

        dialog = OnScreenKeyboard(self)
        dialog.present(self)
        return dialog

    def apply_controller_preferences(self):
        """Hand the button-label family and the confirm/cancel swap to the readers."""
        swap = self.config_manager.get_swap_confirm_cancel()
        navigator = getattr(self, "gamepad_navigator", None)
        if navigator is not None:
            navigator.swap_confirm_cancel = swap
        self.navigation.refresh_hints(force=True)

        self.connect("close-request", self._on_close_stop_game)
    def _on_close_stop_agents(self, *_args):
        self.agents.stop()
        return False

    def set_ai_agents_enabled(self, enabled):
        """Settings > AI Agents' switch: store it, then listen or stop."""
        self.config_manager.set_ai_agents_enabled(enabled)
        listening = self.agents.sync()
        logger.info("AI agents: %s", "allowed" if enabled else "not allowed")
        return listening

    def _on_close_flush_config(self, *_args):
        self.config_manager.flush()
        return False

    def _on_close_stop_gamepad(self, *_args):
        self.gamepad_navigator.stop()
        return False

    def _on_close_stop_game(self, *_args):
        """Closing the library takes the running game with it.

        A game OpenEmux started must never outlive the app: a RetroArch left
        running is a process only a process manager can reach. The wait is
        bounded by the stop escalation and normally over in milliseconds --
        RetroArch answers the QUIT command -- but it is deliberately
        synchronous, since after this the app is on its way out and no worker
        would survive it.
        """
        # The session's save history copy is taken on the way (issue 1168).
        self.game.stop_for_exit()
        # A graphics test's game goes too (issue 1530).
        if self.graphics_bench is not None:
            self.graphics_bench.cancel()
        return False

    def set_input_capture_active(self, active):
        """Give the remapping dialog exclusive ownership of the controller.

        While this is set the navigator thread suspends (so no held direction
        keeps repeating) and every action that still reaches the main loop is
        resolved as a no-op, which is what stops B from closing the dialog
        instead of being stored as a binding.
        """
        active = bool(active)
        if active == self.input_capture_active:
            return
        self.input_capture_active = active
        self.navigation.refresh_hints()

    def _apply_gamepad_navigation(self, enabled):
        self.config_manager.set_gamepad_navigation(enabled)
        self._gamepad_nav_enabled = bool(enabled)

    def _toggle_search(self):
        if not self.search_button.get_sensitive():
            return
        if self._big_picture:
            # Ctrl+F is Start here: the keyboard over the games, not the
            # desktop's search bar, which the mode does not show.
            self.big_picture_shell.open_search()
            return
        self.search_button.set_active(not self.search_button.get_active())

    def _open_preferences(self, page=None, console=None, place=None):
        """Open Settings on ``page``, or scrolled to a named ``place``.

        A place (``preferences.PLACES``) is where a button or a toast sends
        the user to fix what it needs: an account, a provider switch. Big
        Picture's Settings has a section of the same name for each. Returns
        the desktop dialog, or None in Big Picture.
        """
        if self._big_picture:
            # Settings has a page set of its own in the couch layout.
            self.big_picture_shell.open_settings(place or page, console=console)
            return None
        if place is not None:
            page = PREFERENCE_PLACES[place][0]
        # Built on the page it opens on, and only that one (issue 1047).
        self._preferences_dialog = OpenEmuxPreferences(self, page=page)
        if console is not None:
            # Reached from a console's own context menu: the Input page would
            # otherwise open on whatever the library is showing, which is not
            # necessarily the console that was right-clicked.
            self._preferences_dialog.select_input_console(console)
        if place is not None:
            self._preferences_dialog.show_place(place)
        self._preferences_dialog.present(self)
        return self._preferences_dialog

    def open_quick_controller(self, console):
        """The quick controller setup for ``console`` (issue 1578).

        Reached from the header's controller button and the console's sidebar
        entry. Big Picture has no such dialog: its own Settings holds the
        console's controls, so it goes there as before. Returns the dialog,
        or None in Big Picture.
        """
        if self._big_picture:
            self._open_preferences(page="input", console=console)
            return None
        dialog = QuickControllerDialog(self, console)
        dialog.present(self)
        return dialog

    def _open_welcome(self):
        WelcomeAssistant(self).present(self)

    def maybe_show_welcome(self):
        """Show the onboarding tour on startup unless the user opted out.

        Deferred to the idle loop so the main window paints first and the
        assistant lands on top of a ready-to-use library.
        """
        if not self.config_manager.get_show_welcome_on_startup():
            return
        if not self.visible_consoles:
            # A tour before there is anything to tour is forgotten (issue
            # 909): it opens once the first scan has found games.
            self._welcome_pending = True
            return
        GLib.idle_add(self._open_welcome)

    def maybe_report_recovered_state(self):
        """Tell the user when a state file was set aside on the way in.

        The stores keep an unreadable file as ``<name>.broken-<timestamp>``
        and fall back to defaults (issue #209). Without this the app would
        still just look like it had forgotten everything -- which is exactly
        the experience the quarantine exists to end.
        """
        recovered = quarantined_files()
        if not recovered:
            return
        reset_quarantine_log()
        if len(recovered) == 1:
            text = self.t(
                "toast.state_recovered.one", name=Path(recovered[0]["kept_as"]).name
            )
        else:
            text = self.t("toast.state_recovered.many", count=len(recovered))
        # Longer than a normal toast: it is the only notice the user gets,
        # and the welcome tour may be painting over the window right now.
        GLib.idle_add(self._toast, text, 10)

    def _show_about(self):
        about = Adw.AboutDialog()
        about.set_application_name(self.t("app.title"))
        about.set_application_icon(self.get_application().get_application_id() or "io.github.guilhermefeitosa66.OpenEmux")
        about.set_developer_name("OpenEmux")
        about.set_version(__version__)
        about.set_comments(self.t("about.comments"))
        about.set_website("https://openemux.libre-apps.org/")
        about.add_link(self.t("about.link.source"), "https://github.com/guilhermefeitosa66/OpenEmux")
        # The foundation that hosts the project's site, next to it.
        about.add_link(self.t("about.link.foundation"), "https://libre-apps.org/")
        about.set_license_type(Gtk.License.MIT_X11)
        # Project names stay untranslated; libadwaita turns the URL into a link.
        about.add_acknowledgement_section(self.t("about.ack.inspired_by"), ["OpenEmu https://openemu.org/"])
        about.add_acknowledgement_section(
            self.t("about.ack.emulation"),
            ["RetroArch https://www.retroarch.com/", "libretro https://www.libretro.com/"],
        )
        # PokeDaisy's licence binds its attribution verbatim wherever the
        # cores are credited (GPL 3.0 section 7(b), issue 1025).
        about.add_acknowledgement_section(self.t("about.ack.optional_cores"), [POKEDAISY_ATTRIBUTION])
        # The console icons are OpenEmu's artwork (see assets/icons/ATTRIBUTION.md).
        about.add_legal_section(
            self.t("about.legal.console_icons"), "© 2009-2023 OpenEmu Team", Gtk.License.BSD_3, None
        )
        about.add_legal_section(
            "PokeDaisy",
            "© 2026 Lidor Itzhari",
            Gtk.License.CUSTOM,
            f"{POKEDAISY_ATTRIBUTION}\n\n{self.t('about.legal.pokedaisy')}",
        )
        about.present(self)

    def _show_shortcuts(self):
        # Gamepad controls are deliberately absent: the hint bar at the bottom
        # documents them live, in context.
        groups = (
            ("shortcuts.group.general", (
                ("<Primary>f", "shortcuts.search"),
                ("F11", "shortcuts.big_picture"),
                ("<Primary>comma", "shortcuts.preferences"),
                ("<Primary>q", "shortcuts.quit"),
            )),
            ("shortcuts.group.library", (
                ("F5", "shortcuts.rescan"),
                ("<Primary>o", "shortcuts.import"),
                ("<Primary><Shift>s", "shortcuts.sync_covers"),
                ("Tab", "shortcuts.focus_pane"),
                ("F6", "shortcuts.focus_pane"),
                ("Right", "shortcuts.enter_grid"),
                ("BackSpace", "shortcuts.back_to_sidebar"),
                ("<Primary>plus", "shortcuts.zoom_in"),
                ("<Primary>minus", "shortcuts.zoom_out"),
                ("<Primary>0", "shortcuts.zoom_reset"),
                (Gtk.ShortcutType.GESTURE, "shortcuts.zoom_wheel"),
                (Gtk.ShortcutType.GESTURE_STRETCH, "shortcuts.zoom_in"),
                (Gtk.ShortcutType.GESTURE_PINCH, "shortcuts.zoom_out"),
            )),
            ("shortcuts.group.rom", (
                ("Return", "shortcuts.open_rom"),
                ("<Alt>Return", "shortcuts.details"),
                ("Menu", "shortcuts.context_menu"),
                ("<Primary>d", "shortcuts.favorite"),
                ("F2", "shortcuts.rename"),
                ("Delete", "shortcuts.delete"),
                ("<Primary>a", "shortcuts.select_all"),
                ("<Primary><Shift>a", "shortcuts.select_none"),
                ("<Shift>Up", "shortcuts.select_range"),
                ("<Ctrl>space", "shortcuts.select_toggle"),
            )),
        )
        section = Gtk.ShortcutsSection(section_name="general", visible=True)
        for group_key, entries in groups:
            group = Gtk.ShortcutsGroup(title=self.t(group_key))
            for accel, key in entries:
                if isinstance(accel, str):
                    shortcut = Gtk.ShortcutsShortcut(accelerator=platform_accel(accel), title=self.t(key))
                else:
                    # A mouse or touchpad gesture rather than keys (issue 1045).
                    shortcut = Gtk.ShortcutsShortcut(shortcut_type=accel, title=self.t(key))
                    if accel == Gtk.ShortcutType.GESTURE:
                        shortcut.set_property("icon", Gio.ThemedIcon.new("input-mouse-symbolic"))
                group.add_shortcut(shortcut)
            section.add_group(group)
        window = Gtk.ShortcutsWindow(modal=True, transient_for=self)
        window.add_section(section)
        window.present()

    def _toast(self, text, timeout=3):
        toast = Adw.Toast(title=text)
        toast.set_timeout(timeout)
        self.add_toast(toast)

    def add_toast(self, toast):
        """Show ``toast``, unless an AI agent's call is collecting them.

        A change an agent makes is announced once, as the agent's (issue
        1031): the toasts the window would raise along the way -- fifty of
        them for fifty favorites -- are handed to the bridge instead.
        """
        sink = self._toast_sink
        if sink is not None:
            sink.append(toast.get_title())
            return
        self.toast_overlay.add_toast(toast)

    #: Share of the monitor the window un-maximises to, and the size used when the
    #: monitor cannot be read (headless, or a display with no monitor yet).
    DEFAULT_SCREEN_SHARE = 0.8
    FALLBACK_WINDOW_SIZE = (1200, 800)

    @classmethod
    def _size_for_monitor(cls, geometry):
        """80% of a monitor, never larger than the monitor itself."""
        if geometry is None or geometry.width <= 0 or geometry.height <= 0:
            return cls.FALLBACK_WINDOW_SIZE
        return (
            min(geometry.width, int(geometry.width * cls.DEFAULT_SCREEN_SHARE)),
            min(geometry.height, int(geometry.height * cls.DEFAULT_SCREEN_SHARE)),
        )

    def _default_window_size(self):
        """Un-maximise to a share of the screen rather than a fixed box.

        The fixed 1200x800 was *taller* than a 720p monitor, so those users
        got a window the compositor had to clamp -- opening cut off before
        anyone touched it. GTK reports geometry in logical pixels, so a HiDPI
        screen reports its scaled size and needs no special case.
        """
        display = Gdk.Display.get_default()
        if display is None:
            return self.FALLBACK_WINDOW_SIZE
        monitors = display.get_monitors()
        if monitors is None or monitors.get_n_items() == 0:
            return self.FALLBACK_WINDOW_SIZE
        monitor = monitors.get_item(0)
        return self._size_for_monitor(monitor.get_geometry() if monitor else None)

    def _translatable(self, apply, owner=None):
        """Apply translated text now, and again on every language change.

        Registered next to the widget it belongs to; see
        :mod:`openemux.ui.retranslate` for why, and for what ``owner`` is for.
        """
        self._retranslate.add(apply, owner)

    def _apply_language_change(self, locale):
        self.config_manager.set_locale(locale)
        self.locale = locale
        language_name = LANGUAGE_META.get(locale, LANGUAGE_META["en"])["native_name"]
        visible = self.content_stack.get_visible_child_name()
        self._retranslate.apply_all()
        self._render_tip()
        # Every label in the stack and the sidebar has to be built again.
        self.refresh_library(preferred_view=visible, force=True)
        self._toast(self.t("toast.language.updated", language=language_name))

    def _update_window_title(self, console_id):
        if console_id == ALL_CONSOLES_ID:
            title = self.t("sidebar.all")
        elif console_id == FAVORITES_ID:
            title = self.t("sidebar.favorites")
        elif console_id == RECENT_ID:
            title = self.t("sidebar.recent")
        elif console_id in (HIDDEN_ID, TROPHIES_ID) or is_collection_scope(console_id) or not is_games_scope(console_id):
            title = self.sidebar.label_for(console_id)
        elif console_id:
            # The name alone (issue 912): the id is the folder, and the
            # sidebar's tooltip still carries it.
            title = get_system_display_name(console_id)
        else:
            title = self.t("app.title")
        subtitle = ""
        grid = self.pages.grid_for(console_id)
        if grid is not None:
            # What the page holds, asked of the model. It used to be a walk
            # over the grid's child widgets, which on a virtualized view is a
            # screenful, and on a grouped page (issue #384) is not a grid at
            # all.
            count = grid.count()
            if count == 0:
                subtitle = self.t("header.subtitle.no_games")
            elif count == 1:
                subtitle = self.t("header.subtitle.one_game")
            else:
                subtitle = self.t("header.subtitle.games", count=count)
        elif is_capture_scope(console_id):
            page = self.capture_pages[console_id]
            count = page.count()
            one_key, many_key = CAPTURE_SUBTITLE_KEYS[page.kind]
            if count == 1:
                subtitle = self.t(one_key)
            elif count:
                subtitle = self.t(many_key, count=count)
        self.window_title.set_title(title)
        self.window_title.set_subtitle(subtitle)
        if hasattr(self, "content_page"):
            self.content_page.set_title(title)
        self._sync_search_empty_state()

    def _build_console_dropdown(self, console_ids, default_id=None, include_all=False, all_label_key=None):
        ids = []
        if include_all:
            ids.append(ALL_CONSOLES_ID)
        ids.extend(console_ids)

        model = Gtk.StringList.new(ids)
        dropdown = Gtk.DropDown.new(model, None)
        dropdown._console_ids = ids
        dropdown._all_label_key = all_label_key

        factory = Gtk.SignalListItemFactory()
        factory._all_label_key = all_label_key
        factory.connect("setup", self._on_console_dropdown_setup)
        factory.connect("bind", self._on_console_dropdown_bind)
        dropdown.set_factory(factory)

        list_factory = Gtk.SignalListItemFactory()
        list_factory._all_label_key = all_label_key
        list_factory.connect("setup", self._on_console_dropdown_setup)
        list_factory.connect("bind", self._on_console_dropdown_bind)
        dropdown.set_list_factory(list_factory)

        self._set_console_dropdown_active_id(dropdown, default_id or (ALL_CONSOLES_ID if include_all else ids[0]))
        return dropdown

    def _on_console_dropdown_setup(self, _factory, list_item):
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row.set_margin_top(4)
        row.set_margin_bottom(4)
        row.set_margin_start(4)
        row.set_margin_end(4)
        list_item.set_child(row)

    def _on_console_dropdown_bind(self, _factory, list_item):
        row = list_item.get_child()
        while child := row.get_first_child():
            row.remove(child)

        item = list_item.get_item()
        console_id = item.get_string() if item else ""

        icon = console_icon(console_id)
        row.append(icon)

        if console_id == ALL_CONSOLES_ID:
            # The factory carries the caller's label override, so the import
            # picker can render this entry as "detect automatically".
            label_text = self.t(getattr(_factory, "_all_label_key", None) or "sidebar.all")
        else:
            label_text = get_system_display_name(console_id)

        label = Gtk.Label(label=label_text)
        label.set_halign(Gtk.Align.START)
        label.set_xalign(0)
        row.append(label)

    def _get_console_dropdown_active_id(self, dropdown):
        idx = int(dropdown.get_selected())
        ids = getattr(dropdown, "_console_ids", [])
        if idx < 0 or idx >= len(ids):
            return None
        return ids[idx]

    def _set_console_dropdown_active_id(self, dropdown, console_id):
        ids = getattr(dropdown, "_console_ids", [])
        if not ids:
            return
        if console_id not in ids:
            dropdown.set_selected(0)
            return
        dropdown.set_selected(ids.index(console_id))

    # ----- collections ----------------------------------------------------
    def _prompt_new_collection(self, on_created=None):
        """Ask for a name, create the collection, then call ``on_created(slug)``."""
        dialog = Adw.AlertDialog(
            heading=self.t("collections.new.heading"),
            body=self.t("collections.new.body"),
        )
        entry = Gtk.Entry()
        entry.set_text(self.t("collections.new.default"))
        dialog.set_extra_child(entry)
        dialog.add_response("cancel", self.t("dialog.cancel"))
        dialog.add_response("create", self.t("collections.new.confirm"))
        dialog.set_response_appearance("create", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("create")
        dialog.set_close_response("cancel")

        def _on_response(_dlg, response):
            if response != "create":
                return
            name = entry.get_text().strip()
            try:
                slug = self.create_collection(name)
            except ValueError:
                self._toast(self.t("collections.toast.invalid"), timeout=4)
                return
            if on_created is not None:
                on_created(slug)

        dialog.connect("response", _on_response)
        dialog.present(self)
        GLib.idle_add(lambda: (dialog.set_focus(entry), entry.select_region(0, -1), False)[-1])

    def _prompt_rename_collection(self, slug):
        current = self.collection_manager.get_name(slug) or ""
        dialog = Adw.AlertDialog(
            heading=self.t("collections.rename.heading"),
            body=self.t("collections.rename.body"),
        )
        entry = Gtk.Entry()
        entry.set_text(current)
        dialog.set_extra_child(entry)
        dialog.add_response("cancel", self.t("dialog.cancel"))
        dialog.add_response("rename", self.t("dialog.rename.confirm"))
        dialog.set_response_appearance("rename", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("rename")
        dialog.set_close_response("cancel")

        def _on_response(_dlg, response):
            if response != "rename":
                return
            try:
                self.rename_collection(slug, entry.get_text().strip())
            except ValueError:
                self._toast(self.t("collections.toast.invalid"), timeout=4)

        dialog.connect("response", _on_response)
        dialog.present(self)
        GLib.idle_add(lambda: (dialog.set_focus(entry), entry.select_region(0, -1), False)[-1])

    def _confirm_delete_collection(self, slug):
        name = self.collection_manager.get_name(slug) or ""
        dialog = Adw.AlertDialog(
            heading=self.t("collections.delete.heading", name=name),
            body=self.t("collections.delete.body"),
        )
        dialog.add_response("cancel", self.t("dialog.cancel"))
        dialog.add_response("delete", self.t("collections.delete.confirm"))
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")

        def _on_response(_dlg, response):
            if response == "delete":
                self.delete_collection(slug)

        dialog.connect("response", _on_response)
        dialog.present(self)

    # The three changes themselves, shared by the dialogs above and by AI
    # agents (issue 1031). ValueError for a name the manager refuses.
    def create_collection(self, name):
        slug = self.collection_manager.create(name)
        self.sidebar.rebuild(self.visible_consoles)
        self.sidebar.reselect_current()
        self.pages.ensure_collection_page(slug)
        self._toast(self.t("collections.toast.created", name=name))
        return slug

    def rename_collection(self, slug, name):
        self.collection_manager.rename(slug, name)
        self.sidebar.rebuild(self.visible_consoles)
        self.sidebar.reselect_current()
        if self.current_console == collection_scope(slug):
            self._update_window_title(self.current_console)

    def delete_collection(self, slug):
        name = self.collection_manager.get_name(slug) or ""
        was_current = self.current_console == collection_scope(slug)
        self.collection_manager.delete(slug)
        scope = collection_scope(slug)
        # forget() drops the grid too. Popping the pages and the load
        # flags but not _grids left the deleted collection's grid
        # receiving artwork refreshes for a page nobody could reach
        # (issue #237).
        page = self.pages.forget(scope)
        if page is not None:
            self.content_stack.remove(page)
        self.sidebar.rebuild(self.visible_consoles)
        self._toast(self.t("collections.toast.deleted", name=name))
        if was_current:
            self.sidebar.select(FAVORITES_ID)

    # -- Share nearby (issue #589) ---------------------------------------

    @property
    def share(self):
        """The Share nearby coordinator, made on first use: nothing listens before."""
        if self._share_coordinator is None:
            # Imported here: the session pulls in http.client and ssl, which
            # start-up must not pay for (tests/test_startup_bytecode.py).
            from openemux.ui.share_coordinator import ShareCoordinator
            self._share_coordinator = ShareCoordinator(self)
        return self._share_coordinator

    def share_roms(self, roms, saves_only=False):
        """Share nearby ``roms``; ``saves_only`` sends their saves alone (issue 1222)."""
        roms = list(roms)
        if roms:
            self.share.open_send(roms, saves_only=saves_only)

    def receive_games(self):
        self.share.open_receive()

    # -- Playing together (issue 1075) -----------------------------------

    @property
    def netplay(self):
        """The coordinator of playing together, made on first use."""
        if self._netplay_coordinator is None:
            from openemux.ui.netplay_coordinator import NetplayCoordinator
            self._netplay_coordinator = NetplayCoordinator(self)
        return self._netplay_coordinator

    def can_play_together(self, rom):
        """Is "Play together" offered on ``rom``? Asked by every context menu,
        so it does not make the coordinator."""
        from openemux.core.netplay import console_allowed
        return bool(rom.get("path")) and console_allowed(rom.get("console"))

    def play_together(self, rom):
        self.netplay.host(rom)

    def join_game(self, rom):
        self.netplay.join(rom)

    def _target_roms_for(self, rom):
        """The roms an action applies to: the selection if it holds ``rom``."""
        selected = list(getattr(self, "_selected_roms", []) or [])
        paths = {r["path"] for r in selected}
        if rom["path"] in paths and len(selected) > 1:
            return selected
        return [rom]

    def toggle_rom_in_collection(self, rom, slug):
        """Add the target roms to a collection, or remove a lone one already in."""
        targets = self._target_roms_for(rom)
        if len(targets) == 1 and self.collection_manager.contains(slug, rom["path"]):
            self.collection_manager.remove(slug, [rom["path"]])
            self._toast(self.t("collections.toast.removed_one", name=rom["name"]))
        else:
            added = self.collection_manager.add(slug, [r["path"] for r in targets])
            name = self.collection_manager.get_name(slug) or ""
            self._toast(self.t("collections.toast.added", count=added, name=name))
        self._after_collection_changed(slug)

    def create_collection_and_add(self, rom):
        targets = self._target_roms_for(rom)
        self._prompt_new_collection(
            on_created=lambda slug: (
                self.collection_manager.add(slug, [r["path"] for r in targets]),
                self._after_collection_changed(slug),
            )
        )

    def remove_rom_from_current_collection(self, rom):
        if not is_collection_scope(self.current_console):
            return
        slug = collection_slug(self.current_console)
        targets = self._target_roms_for(rom)
        self.collection_manager.remove(slug, [r["path"] for r in targets])
        self._after_collection_changed(slug)

    def _after_collection_changed(self, slug):
        scope = collection_scope(slug)
        if self.pages.has(scope):
            self.pages.ensure_collection_loaded(slug)
        # A smart playlist may have an "In playlist" rule (issue 1170).
        self.smart_playlists.refresh()

    def _resolve_smart_playlist(self, slug, definition):
        """The games of a smart playlist now: the collection manager's resolver."""
        return self.smart_playlists.resolve(slug, definition)

    def _maybe_show_bootstrap_warning(self):
        state = self.config_manager.get_bootstrap_state()
        if state.get("status") != "failed":
            return
        failed_step = state.get("failed_step", "-")
        toast = Adw.Toast(title=self.t("toast.bootstrap.failed", step=failed_step))
        toast.set_timeout(6)
        self.add_toast(toast)

    #: The toast each outcome of the Flatpak's copy from Flathub's RetroArch
    #: gets (issue 1558). ``nothing`` gets none: there was nothing to say.
    FLATPAK_MIGRATION_TOASTS = {
        "copied": "toast.flatpak_migration.copied",
        "unreadable": "toast.flatpak_migration.unreadable",
        "no_space": "toast.flatpak_migration.no_space",
        "failed": "toast.flatpak_migration.failed",
    }

    def _maybe_announce_flatpak_migration(self):
        """Say once what the first start of the new Flatpak copied (issue 1558)."""
        state = self.config_manager.get_flatpak_migration()
        if not state or state.get("announced"):
            return
        self.config_manager.mark_flatpak_migration_announced()
        status = state.get("status")
        count = sum(int(n) for n in (state.get("copied") or {}).values())
        key = self.FLATPAK_MIGRATION_TOASTS.get(status)
        if key is None or (status == "copied" and not count):
            return
        if flatpak_migration.gave_up(state):
            # No "tries again at the next start": it will not (issue 1558).
            key = "toast.flatpak_migration.stopped"
        toast = Adw.Toast(title=self.t(key, count=count))
        toast.set_timeout(8)
        self.add_toast(toast)

    def _startup_view(self):
        """Where the window opens: on the view it was closed on (issue #383).

        A console, All, Favorites, a collection or "Recently played" alike.
        Issue 910 once sent every library with play history to "Recently
        played" instead, overriding the stored view; issue 1049 took that back.
        ``landing_view`` still decides where a view that is gone falls back to.
        """
        return self.config_manager.session.get_last_view()

    def refresh_library(self, preferred_view=None, force=False):
        """Rediscover the library and rebuild whatever the change affects.

        A rescan or an import usually finds the same consoles it found before,
        and tearing the whole stack and sidebar down for that meant every page
        was thrown away and rebuilt -- twice at startup, since the launch
        builds the library and the startup scan finishes seconds later and
        does it again (#230). When the visible set has not moved, the pages
        stay and only their contents are invalidated; ``force`` is for the
        language change, where every label has to be built again.
        """
        previous_visible = self.content_stack.get_visible_child_name() if hasattr(self, "content_stack") else None
        # Discovery fills _initial_roms, so the reset has to come first or the
        # snapshots it just took are thrown away and every page re-reads its
        # playlist on the first visit.
        self._initial_roms = {}
        had_games = bool(self.library_consoles)
        discovered = self._discover_visible_consoles()
        if (
            not force
            and self.pages.any_page()
            # No console to list is an empty library or one with every game
            # hidden (issue 1459), and those are different pages.
            and had_games == bool(self.library_consoles)
            and discovered == getattr(self, "visible_consoles", None)
        ):
            self.visible_consoles = discovered
            # The pages are still the right pages; their contents may not be.
            self.pages.invalidate_contents()
            self.sidebar.sync_footer()
            self.sidebar.sync_recent_row()
            self.sidebar.sync_favorites_row()
            self.sidebar.sync_capture_rows()
            self.sidebar.sync_hidden_row()
            self.sidebar.sync_trophies_row()
            # A capture page on screen matches its files to the library: an
            # import or a rename can turn "Not in your library" into a game.
            if is_capture_scope(previous_visible):
                self.capture_pages[previous_visible].refresh()
            self._refresh_statistics()
            target = preferred_view or previous_visible or self.current_console
            if self.pages.has(target):
                self.current_console = target
                self.pages.ensure_loaded(target)
                self.content_stack.set_visible_child_name(target)
                self._update_window_title(target)
            self.sync_bios_warnings()
            self.core_offers.refresh()
            return

        while child := self.content_stack.get_first_child():
            self.content_stack.remove(child)

        self.pages.reset()

        self.visible_consoles = discovered
        self.sidebar.sync_footer()
        self.sidebar.rebuild(self.visible_consoles)
        if self.visible_consoles and self._welcome_pending:
            self._welcome_pending = False
            GLib.idle_add(self._open_welcome)

        if self.library_consoles:
            self.pages.add(ALL_CONSOLES_ID, self.t("sidebar.all"))

        # The page exists whether or not its row does, like Favorites: the
        # row comes with the first launch (issue 910).
        self.pages.add(RECENT_ID, self.t("sidebar.recent"))
        self.pages.add(FAVORITES_ID, self.t("sidebar.favorites"))
        self.pages.add(HIDDEN_ID, self.t("sidebar.hidden"))
        self.pages.add(TROPHIES_ID, self.t("sidebar.trophies"))
        # The capture pages live outside LibraryPages (they hold files, not
        # games), so they are put back in the stack here (issue 1133).
        for scope, page in self.capture_pages.items():
            self.content_stack.add_named(page.widget, scope)
        self.content_stack.add_named(self.statistics.widget, STATISTICS_ID)

        for collection in self.collection_manager.list_collections():
            self.pages.ensure_collection_page(collection["slug"])

        if self.visible_consoles:
            for console in self.visible_consoles:
                page = self.pages.add(console, console)
                placeholder = Gtk.Label(label=self.t("empty.select_console", console=console))
                placeholder.add_css_class("dim-label")
                placeholder.set_margin_top(32)
                page.scroll.set_child(placeholder)

        if not self.library_consoles:
            # Drag-and-drop is the fastest way in and used to go unmentioned
            # here: the page only offered "choose a folder", so the one thing
            # someone with a folder of ROMs open would try was undocumented.
            # Most people installing a frontend already keep a folder of
            # games: pointing at it is the common case and the suggested
            # action; importing files one by one comes second (issue 909).
            empty = Adw.StatusPage(
                icon_name="folder-download-symbolic",
                title=self.t("library.empty.title"),
                description=self.t("library.empty.body"),
            )
            actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            actions.set_halign(Gtk.Align.CENTER)
            choose = Gtk.Button(label=self.t("library.empty.choose"))
            choose.add_css_class("suggested-action")
            choose.add_css_class("pill")
            choose.connect("clicked", lambda _b: self._choose_roms_path())
            actions.append(choose)
            import_btn = Gtk.Button(label=self.t("library.empty.action"))
            import_btn.add_css_class("pill")
            import_btn.connect("clicked", lambda _b: self.imports.open_picker())
            actions.append(import_btn)
            empty.set_child(actions)
            self.content_stack.add_titled(empty, LIBRARY_EMPTY_ID, "Library")

        target_view = preferred_view
        if target_view is None:
            target_view = previous_visible or self.current_console

        self.sync_bios_warnings()
        # An import may have added a console that has no core (issue 1394).
        self.core_offers.refresh()

        desired = landing_view(
            self.visible_consoles,
            target_view,
            [c["slug"] for c in self.collection_manager.list_collections()],
            has_favorites=self.hidden_games.has_favorites(),
            has_recent=self.hidden_games.has_recent(),
            has_states=self.has_captures(SAVE_STATES_ID),
            has_screenshots=self.has_captures(SCREENSHOTS_ID),
            has_hidden=self.hidden_games.wants_row(),
            has_statistics=self.statistics.wants_row(),
            has_trophies=self.trophy_case.has_trophies(),
        )
        if desired != LIBRARY_EMPTY_ID:
            if not self.sidebar.select(desired):
                first_row = self.console_list.get_row_at_index(0)
                if first_row:
                    self.console_list.select_row(first_row)
            self._notify_big_picture_library()
            return

        self.console_list.unselect_all()
        self.current_console = None
        self._set_search_enabled(False)
        self.content_stack.set_visible_child_name(LIBRARY_EMPTY_ID)
        self._update_window_title(None)
        self._notify_big_picture_library()

    def _notify_big_picture_library(self):
        if self._big_picture and self.big_picture_shell is not None:
            self.big_picture_shell.on_library_changed()

    def _discover_visible_consoles(self):
        """The consoles with a game to list, in the order the user put them in.

        ``library_consoles`` is set along the way: every console with games,
        the ones whose games are all hidden included (issue 1459). Scans,
        cover sync and lookups go by it; the pages and the sidebar do not.

        The walk is over SYSTEM_IDS because that is where the ROMs are looked
        up; the *order* is the user's (issue #386), applied at the end so the
        sidebar, the console groups on the mixed pages and the console cycling
        all read the same list.
        """
        found, visible = [], []
        for console in SYSTEM_IDS:
            if self.playlist_manager.playlist_exists(console):
                roms = self.playlist_manager.load_playlist(console)
            else:
                roms = []

            if roms:
                found.append(console)
                self._initial_roms[console] = roms
                if self.hidden_games.listed(roms):
                    visible.append(console)
        order = self.config_manager.get_console_order()
        self.library_consoles = apply_console_order(found, order)
        return apply_console_order(visible, order)

    def reorder_consoles(self, order):
        """Store a new console order and show it, without a rescan.

        The sidebar's drag, its Ctrl+Up/Ctrl+Down and Preferences all end here.
        Written once per settled arrangement -- never per motion event.
        """
        stored = self.config_manager.set_console_order(order)
        self.visible_consoles = apply_console_order(self.visible_consoles, stored)
        self.library_consoles = apply_console_order(self.library_consoles, stored)
        self.sidebar.rebuild(self.visible_consoles)
        self.sidebar.reselect_current()
        # The groups on "All", "Favorites" and the collections follow the same
        # order (issue #384), so their pages have to be built again.
        self.pages.invalidate_contents()
        self._reload_current_page()
        return stored

    def move_console_in_order(self, console, delta):
        """Move one console up or down; True when it actually moved."""
        current = list(self.visible_consoles)
        moved = move_console(current, console, delta)
        if moved == current:
            return False
        self.reorder_consoles(merge_visible_into_order(
            self.config_manager.get_console_order(), moved
        ))
        return True

    def place_console_in_order(self, console, before):
        """Drop ``console`` just above ``before`` (``None`` puts it last)."""
        current = list(self.visible_consoles)
        moved = place_console(current, console, before)
        if moved == current:
            return False
        self.reorder_consoles(merge_visible_into_order(
            self.config_manager.get_console_order(), moved
        ))
        return True

    def _on_console_selected(self, _listbox, row):
        if not row:
            return
        started = time.perf_counter()
        # A selection belongs to the page it was made on, so leaving drops it.
        self._clear_selection()
        self.current_console = row.id
        logger.info("ui sidebar select: console_id=%s", self.current_console)
        # The layout controls follow the page you are on, so re-sync them to
        # this scope before its page is (re)rendered.
        self._refresh_scope_settings()
        self._set_search_enabled(True)
        self._sync_search_scope(self.current_console)
        if self.current_console == ALL_CONSOLES_ID:
            self.pages.ensure_all_loaded()
        elif self.current_console == FAVORITES_ID:
            self.pages.ensure_favorites_loaded()
        elif self.current_console == RECENT_ID:
            self.pages.ensure_recent_loaded()
        elif self.current_console == HIDDEN_ID:
            self.pages.ensure_hidden_loaded()
        elif self.current_console == TROPHIES_ID:
            self.pages.ensure_trophies_loaded()
        elif is_collection_scope(self.current_console):
            self.pages.ensure_collection_loaded(collection_slug(self.current_console))
        elif is_capture_scope(self.current_console):
            self.capture_pages[self.current_console].show()
        elif self.current_console == STATISTICS_ID:
            self.statistics.refresh()
        else:
            self.pages.ensure_loaded(self.current_console)
        self.content_stack.set_visible_child_name(self.current_console)
        self._sync_console_header_controls()
        if not self._carrying_search_query:
            self.search_entry.set_text("")
        self._update_window_title(self.current_console)
        # The cores banner speaks about the scope on screen (issue 1394).
        self.core_offers.sync()
        # Navigating away is when a "Favorites" row kept alive only to show
        # its empty state is dropped (issue #382). On idle: the list is
        # mid-selection here, and removing a row from under it is not.
        GLib.idle_add(self._sync_favorites_row_idle)
        self._remember_view_soon()
        # On a collapsed (narrow) layout, reveal the content pane.
        if self.split_view.get_collapsed():
            self.split_view.set_show_content(True)
        if self._big_picture:
            self.big_picture_shell.on_scope_changed(self.current_console)
        self._log_switch_time(self.current_console, started)

    def _log_switch_time(self, console, started):
        """One log line per console switch (issue 1282): how long the handler
        took, and how long until the frame showing the page was painted.

        What tells a slow switch apart from a slow frame, or from something
        else keeping the main loop busy, on a machine nobody can profile.
        """
        handler_ms = (time.perf_counter() - started) * 1000
        clock = self.get_frame_clock()
        if clock is None:
            # Not on screen yet: there is no frame to wait for.
            logger.info("ui console switch: console=%s handler_ms=%.1f", console, handler_ms)
            return
        # One pending measurement at a time: switches made while nothing is
        # painted (a minimised window, a sweep through the sidebar) would
        # otherwise all log on the next frame, the hidden time included.
        self._drop_switch_paint_handler()

        def painted(_clock):
            self._drop_switch_paint_handler()
            logger.info(
                "ui console switch: console=%s handler_ms=%.1f painted_ms=%.1f",
                console, handler_ms, (time.perf_counter() - started) * 1000,
            )

        self._switch_paint_handler = (clock, clock.connect("after-paint", painted))

    def _drop_switch_paint_handler(self):
        pending = getattr(self, "_switch_paint_handler", None)
        self._switch_paint_handler = None
        if pending is not None:
            clock, handler = pending
            clock.disconnect(handler)

    def _sync_favorites_row_idle(self):
        self.sidebar.sync_favorites_row()
        # The same rule keeps an emptied "Recently played" row until the
        # user leaves it (issue 910), and the capture rows (issue 1133).
        self.sidebar.sync_recent_row()
        self.sidebar.sync_capture_rows()
        self.sidebar.sync_hidden_row()
        self.sidebar.sync_statistics_row()
        self.sidebar.sync_trophies_row()
        self._notify_big_picture_library()
        return GLib.SOURCE_REMOVE

    def _remember_view_soon(self):
        """Queue a write of the current view, at most one per idle turn.

        Writing from the close handler alone loses the view whenever the
        process does not exit cleanly -- a crash, a pkill, a session logout --
        and the file is a few dozen bytes written atomically, so it is written
        as the view changes instead. Coalesced on an idle so a gamepad
        sweeping the sidebar does not write once per row (issue #383).
        """
        if self._remember_view_source is not None:
            return
        self._remember_view_source = GLib.idle_add(self._remember_view_idle)

    def _remember_view_idle(self):
        self._remember_view_source = None
        self._remember_current_view()
        return GLib.SOURCE_REMOVE

    def _remember_current_view(self):
        """Store where the library is now, if it is anywhere at all."""
        view = self.current_console
        if not view or view == LIBRARY_EMPTY_ID:
            # An empty library has its own landing page and nothing to
            # remember; overwriting the stored view with it would throw away
            # the console the user was on before the drive went missing.
            return
        self.config_manager.session.set_last_view(view)

    def _on_close_drop_frame_listener(self, *_args):
        cartridge_render.remove_custom_frame_listener(self._custom_frame_listener)
        return False

    def custom_frame_ready(self, console, color):
        """A custom shell finished in the background: redraw who wears it."""
        for grid in self.pages.grids():
            grid.custom_frame_ready(console, color)
        return GLib.SOURCE_REMOVE

    def _on_close_remember_view(self, *_args):
        self._remember_current_view()
        return False

    def _set_search_enabled(self, enabled):
        if not enabled:
            self.search_entry.set_text("")
            if hasattr(self, "search_button"):
                self.search_button.set_active(False)
        if hasattr(self, "search_button"):
            self.search_button.set_sensitive(enabled)
        self.search_entry.set_sensitive(enabled)

    def _choose_roms_path(self):
        # Gtk.FileDialog, not the deprecated Gtk.FileChooserDialog: the
        # in-process widget never goes through the XDG portal, so under Flatpak
        # it could only ever show what the sandbox already had -- while the
        # import dialog beside it, already ported, could reach removable media
        # and /mnt. Two pickers, two behaviours (issue #235).
        dialog = Gtk.FileDialog()
        dialog.set_title(self.t("settings.path.dialog_title"))
        dialog.set_accept_label(self.t("settings.path.select_button"))
        dialog.set_modal(True)
        current = self.config_manager.get_roms_path()
        if current.exists():
            dialog.set_initial_folder(Gio.File.new_for_path(str(current)))
        dialog.select_folder(self, None, self._on_roms_path_chosen)

    def _on_roms_path_chosen(self, dialog, result):
        try:
            selected_file = dialog.select_folder_finish(result)
        except GLib.Error:
            # Dismissed by the user; nothing to report.
            return
        if selected_file is None:
            return

        selected_path = selected_file.get_path()
        if not selected_path:
            toast = Adw.Toast(title=self.t("toast.path_invalid"))
            toast.set_timeout(3)
            self.add_toast(toast)
            return

        self.config_manager.set_roms_path(selected_path)
        # Returns what it could not create rather than raising into the GTK
        # main loop, which is where an unwritable folder used to take this
        # handler down mid-way (issue #234).
        unwritable = self.config_manager.ensure_rom_directories()
        self.roms_path = self.config_manager.get_roms_path()
        self.scanner = RomScanner(self.roms_path, patch_bases=self.patch_bases)
        self.playlist_manager = PlaylistManager(self.config_manager, self.scanner)
        # Rebind the collection loader to the fresh playlist manager.
        self.collection_manager = CollectionManager(
            self.config_manager.get_playlists_dir() / "collections",
            entries_loader=self.playlist_manager.entries_for_paths,
            smart_resolver=self._resolve_smart_playlist,
        )
        self._offer_covers_after_scan = True
        self._rescan_all_consoles(show_toast=False)

        if unwritable:
            self._toast(
                self.t("toast.path_not_writable", path=str(self.roms_path)), timeout=6
            )
        else:
            toast = Adw.Toast(title=self.t("toast.path_updated", path=str(self.roms_path)))
            toast.set_timeout(4)
            self.add_toast(toast)

    def _open_roms_folder(self):
        self._open_path_in_file_manager(self.config_manager.get_roms_path())

    def _open_console_bios_folder(self, console):
        # Creating it is _open_path_in_file_manager's business, where the
        # failure has a toast to land in (issue #234).
        self._open_path_in_file_manager(
            get_console_bios_dir(self.config_manager, console)
        )

    def _reveal_rom_in_files(self, rom):
        self._reveal_in_file_manager(rom.get("path", ""))

    def _reveal_in_file_manager(self, path):
        """Open the file manager with ``path`` selected, not just its folder.

        Uses the freedesktop FileManager1 interface, which Nautilus, Nemo,
        Dolphin and Thunar all implement. If no such service is on the bus we
        fall back to opening the containing folder -- worse, but not nothing.

        ``path`` may be a list (issue 1133): a game's save states, all
        selected where the file manager can; Explorer and Finder select the
        first one, which the callers make the newest.
        """
        paths = [Path(p) for p in path] if isinstance(path, (list, tuple)) else [Path(path)]
        existing = [p for p in paths if p.exists()]
        if not existing:
            name = paths[0].name if paths else ""
            self._toast(self.t("context.reveal.missing", name=name), timeout=4)
            return
        path = existing[0]

        if IS_WINDOWS:
            # Explorer's own equivalent of ShowItems. There is no session bus
            # here, so the D-Bus call below could only ever fail.
            #
            # The comma is part of the switch -- `/select,<path>` -- and must be
            # passed as its own argv element or Explorer opens the parent
            # instead of selecting. Explorer also exits non-zero on success, so
            # the return code is deliberately not checked.
            try:
                subprocess.Popen(["explorer", "/select,", str(path)])
                logger.info("reveal in explorer: path=%s", path)
                return
            except OSError as exc:
                logger.info("explorer /select failed (%s); opening parent folder", exc)
            self._open_path_in_file_manager(path.parent)
            return

        if IS_MACOS:
            # Finder's own "reveal": no session bus on macOS either.
            try:
                subprocess.Popen(["open", "-R", str(path)])
                logger.info("reveal in finder: path=%s", path)
                return
            except OSError as exc:
                logger.info("open -R failed (%s); opening parent folder", exc)
            self._open_path_in_file_manager(path.parent)
            return

        try:
            connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            connection.call_sync(
                "org.freedesktop.FileManager1",
                "/org/freedesktop/FileManager1",
                "org.freedesktop.FileManager1",
                "ShowItems",
                GLib.Variant("(ass)", ([p.as_uri() for p in existing], "")),
                None,
                Gio.DBusCallFlags.NONE,
                5000,
                None,
            )
            logger.info("reveal in file manager: path=%s", path)
            return
        except GLib.Error as exc:
            logger.info("FileManager1 unavailable (%s); opening parent folder", exc)

        self._open_path_in_file_manager(path.parent)

    def _open_path_in_file_manager(self, path):
        path = Path(path)
        if IS_WINDOWS:
            # Neither branch below works here: GIO's Windows backend answers
            # "No application is registered as handling this file" for a
            # file:// directory URI, and there is no xdg-open -- so without
            # this the button only ever produced an error toast.
            try:
                # mkdir inside the try for the same reason as the branch
                # below (issue #234): on an unmounted or read-only path it
                # raises, and outside the try that raise escapes past the
                # error toast, leaving the button doing nothing with no
                # explanation.
                path.mkdir(parents=True, exist_ok=True)
                os.startfile(path)  # noqa: S606 - a directory the user chose
                return
            except OSError as exc:
                self._toast_open_failed(path, exc)
                return
        try:
            # Inside the try on purpose: this used to sit above it, so "Open
            # folder" on an unmounted or read-only path raised past every
            # fallback and past the error toast at the bottom -- the button
            # simply did nothing, with no explanation (issue #234).
            path.mkdir(parents=True, exist_ok=True)
            Gio.AppInfo.launch_default_for_uri(path.as_uri(), None)
            return
        except Exception:
            pass
        try:
            # host_env, for the same reason RetroArch gets it (issue #249):
            # xdg-open is a `#!/bin/sh` script, and inheriting the bundle's
            # LD_LIBRARY_PATH loads the *host's* shell against Ubuntu-noble
            # libraries. On Arch that is a bash built for readline 8.3 handed
            # readline 8.2, so the child died with "undefined symbol:
            # rl_print_keybinding" -- after Popen had already succeeded, which
            # is why "Open folder" simply did nothing and no toast appeared.
            subprocess.Popen(["xdg-open", str(path)], env=host_env(os.environ))
            return
        except Exception as exc:
            self._toast_open_failed(path, exc)

    def open_file(self, path):
        """Open a file in its default application (a screenshot, issue 1133)."""
        path = Path(path)
        try:
            if IS_WINDOWS:
                os.startfile(path)  # noqa: S606 - a file the app wrote
            elif IS_MACOS:
                subprocess.Popen(["open", str(path)], env=host_env(os.environ))
            else:
                try:
                    Gio.AppInfo.launch_default_for_uri(path.as_uri(), None)
                except GLib.Error:
                    # The same fallback, and the same host_env, as "Open
                    # folder" (issue #249).
                    subprocess.Popen(["xdg-open", str(path)], env=host_env(os.environ))
            return True
        except OSError as exc:
            self._toast_open_failed(path, exc)
            return False

    def _toast_open_failed(self, path, exc):
        toast = Adw.Toast(title=self.t("bios.open_path_failed", path=str(path), error=str(exc)))
        toast.set_timeout(4)
        self.add_toast(toast)

    def set_rom_core(self, rom, core_filename, on_done=None):
        """Persist a per-ROM core override (``core_filename=None`` clears it).

        An optional core not downloaded yet is fetched first, and the choice
        is saved only once it is installed (issue 1025); ``on_done(applied)``
        says which way it went.
        """
        self._with_core(
            core_filename, lambda: self._apply_rom_core(rom, core_filename), on_done, target=("rom", rom["path"])
        )

    def _apply_rom_core(self, rom, core_filename):
        self.config_manager.set_rom_core(rom["path"], core_filename)
        if core_filename is None:
            self._toast(self.t("toast.core.rom_auto", name=rom["name"]))
            return
        label = self.core_catalog.display_name_for(core_filename)
        self._toast(self.t("toast.core.rom_set", name=rom["name"], core=label))
        self._warn_missing_bios_for_core(rom["console"], core_filename)

    def _warn_missing_bios_for_core(self, console, core_filename):
        missing = find_missing_required_for_core(self.config_manager, console, core_filename, t=self.t)
        if missing:
            self._toast(
                self.t("toast.core.bios_warning", core=core_filename, bios=", ".join(missing)),
                timeout=6,
            )
        self.sync_bios_warnings([console])

    # ----- missing BIOS, before the first launch fails (issue 911) ---------
    def missing_bios_for_console(self, console):
        """The system files the console's core needs and the BIOS folder lacks.

        The core is the one a launch would run -- the console's override or
        the first curated candidate installed -- so the answer is the same
        the launcher gives, only before anyone clicks Play.
        """
        if console not in SYSTEM_IDS:
            return []
        core_path = self.runtime_manager.retroarch_launcher.resolve_core_path(console)
        if not core_path:
            return []
        # A look, not a launch: no BIOS folder is created for it.
        return find_missing_required_for_core(
            self.config_manager, console, Path(core_path).name, ensure_dir=False, t=self.t
        )

    def sync_bios_warnings(self, consoles=None):
        """Re-check the consoles' BIOS and show or clear the warnings.

        The sidebar row gets its icon, the console's page its banner. Called
        after the library is rebuilt, after a BIOS import, after a core
        change and after a Share nearby transfer, which is every way the
        answer can move while the window is open.
        """
        targets = [c for c in (consoles or self.visible_consoles) if c in SYSTEM_IDS]
        for console in targets:
            missing = self.missing_bios_for_console(console)
            self.sidebar.set_bios_warning(console, missing)
            self.pages.set_bios_banner(console, missing)

    def open_cores_settings(self):
        """Settings, on the Cores page (issue 1142)."""
        self._open_preferences(page="cores")

    def open_bios_settings(self, console):
        """Preferences, on the BIOS page, with ``console``'s row open."""
        self._open_preferences(page="bios")
        dialog = self._open_preferences_dialog()
        if dialog is not None:
            dialog.show_bios_console(console)

    def set_rom_shader(self, rom, shader_id):
        """Persist a per-ROM shader override (``shader_id=None`` clears it)."""
        self.config_manager.set_rom_shader(rom["path"], rom["console"], shader_id)
        if shader_id is None:
            label = self.t("context.shader.use_console_short")
        else:
            label = self.shader_catalog.label_for_shader(shader_id)
        self._toast(self.t("toast.shader.rom_set", name=rom["name"], shader=label))

    @property
    def current_view_mode(self):
        """The active library view mode (context menus gate entries on it)."""
        return self._view_mode

    def _cartridge_color_for_rom(self, rom):
        """The shell color a card should draw with: per-ROM, then per-console."""
        return self.config_manager.get_cartridge_color_for_rom(rom["path"], rom["console"])

    def set_rom_cartridge_color(self, rom, color_id):
        """Persist a per-ROM shell color (``color_id=None`` clears it).

        Only the picked card is re-composed; the rest of the shelf is
        untouched. The card may live on more than one loaded page (console
        page plus Favorites), so every grid gets a chance to refresh it.
        """
        self.config_manager.set_rom_cartridge_color(rom["path"], rom["console"], color_id)
        for grid in self.pages.grids():
            grid.refresh_rom_frame(rom)

    def set_play_status(self, roms, status):
        """The play status picked in a menu, for one game or many (issue 1171)."""
        return self.metadata.set_status(roms, status)

    def set_rom_cartridge_colors(self, roms, color_id):
        """One shell color for many games (issue 1087); returns how many took it.

        A game whose console has no shell in that color keeps its own: a
        multi-selection may span consoles (Favorites, a collection).
        """
        applied = 0
        for rom in roms:
            if cartridge_render.can_wear(rom["console"], color_id):
                self.set_rom_cartridge_color(rom, color_id)
                applied += 1
        return applied

    def open_cartridge_color_dialog(self, rom, targets=None):
        """The Custom Color dialog for one game's shell (issue 983), or for
        every game of ``targets`` (issue 1087)."""
        return open_cartridge_color_dialog(self, rom, targets=targets)

    def confirm_sync_rom_artwork(self, rom, art_kind, parent=None, on_finished=None):
        """Sync one game's art, asking first when it would replace art the
        user chose (issue 1082): a misclick must not throw away a cover or a
        label they picked. Returns the question, or None when it synced
        straight away (no art, or art the sync wrote)."""
        kind = LABEL_ART if art_kind == COVER_ART_TYPE_CARTRIDGE_LABEL else COVER_ART
        if not artwork_sources.is_user_choice(Path(self.roms_path), rom["console"], rom["name"], kind):
            self.sync_rom_artwork(rom, art_kind, on_finished=on_finished)
            return None
        if kind == LABEL_ART:
            heading, body = "details.sync.replace.label.heading", "details.sync.replace.label.body"
        else:
            heading, body = "details.sync.replace.cover.heading", "details.sync.replace.cover.body"
        dialog = Adw.AlertDialog(heading=self.t(heading), body=self.t(body))
        dialog.add_response("cancel", self.t("dialog.cancel"))
        dialog.add_response("replace", self.t("details.sync.replace.confirm"))
        dialog.set_response_appearance("replace", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.connect(
            "response",
            lambda _d, response: response == "replace"
            and self.sync_rom_artwork(rom, art_kind, on_finished=on_finished),
        )
        dialog.present(parent or self)
        return dialog

    def sync_rom_artwork(self, rom, art_kind, on_finished=None):
        """Fetch one ROM's artwork of ``art_kind`` right away, in the background.

        The context menu's sync entries are a quick single-ROM action: no
        window, no picking -- the same provider chain the library-wide sync
        uses, aimed at one game. Art already on disk is replaced, because the
        reason to sync one game by hand is usually that what it has is wrong.

        ``on_finished`` runs after the card refresh (the artwork manager's
        reset re-reads its state there, issue #510). Returns whether a sync
        started: one already running refuses this one.
        """
        if self._cover_sync_running:
            self._toast(self.t("toast.sync_running"), timeout=3)
            return False
        passes = [(art_kind, {rom["console"]: [rom]})]
        logger.info(
            "rom artwork sync: rom=%s console=%s kind=%s", rom["name"], rom["console"], art_kind
        )

        def _finished():
            self.refresh_rom_artwork(rom)
            if callable(on_finished):
                on_finished()

        self._start_artwork_sync(passes, replace_existing=True, on_finished=_finished)
        return True

    def open_artwork_match(self, rom, art_dir=COVER_ART, parent=None, on_saved=None, notify=None):
        """Pick another match… for one slot (issue 1097): the search the
        artwork manager used to hold, as a dialog over ``parent``. ``notify``
        says the outcome where it shows (Game details' own toasts)."""
        from openemux.ui.artwork_dialogs import ArtworkMatchDialog

        dialog = ArtworkMatchDialog(self, rom, art_dir=art_dir, on_saved=on_saved, notify=notify)
        dialog.present(parent or self)
        return dialog

    def open_artwork_adjust(self, rom, art_dir=COVER_ART, parent=None, on_saved=None, notify=None):
        """Adjust… (issue 1097): the editor on the slot's current image.

        Returns the dialog, or None when the slot has no art or its file
        cannot be decoded (``notify``, or a toast, says so).
        """
        from openemux.ui.artwork_dialogs import ArtworkAdjustDialog

        path = find_local_art(Path(self.roms_path), rom["console"], rom["name"], art_dir)
        pixbuf = ArtworkAdjustDialog.load(path) if path is not None else None
        if pixbuf is None:
            (notify or self._toast)(self.t("artwork.toast.unreadable"))
            return None
        dialog = ArtworkAdjustDialog(self, rom, art_dir, pixbuf, on_saved=on_saved, notify=notify)
        dialog.present(parent or self)
        return dialog

    def refresh_rom_artwork(self, rom, fade=False):
        """Re-fetch one ROM's card artwork after its art changed on disk."""
        for grid in self.pages.grids():
            grid.refresh_rom_artwork(rom, fade=fade)
        # An open Game details on this game shows the new art too (issue 1098).
        dialog = self.game_details
        if dialog is not None and str(dialog.rom.get("path", "")) == str(rom.get("path", "")):
            dialog.refresh_artwork()

    # -- play history and resume (issue 910) --------------------------------

    def play_caption(self, rom):
        """``"2 h ago · 1 h 20 min played"``: a card's line on the Recently played page.

        ``None`` for a game never launched, so the card falls back to the
        console's name.
        """
        path = rom.get("path")
        stamp = self.play_history.last_played(path) if path else 0.0
        if not stamp:
            return None
        ago = self._played_ago(stamp)
        hours, minutes = format_play_time(self.play_history.play_seconds(path))
        if hours:
            played = self.t("play.time.hours", hours=hours, minutes=minutes)
        elif minutes:
            played = self.t("play.time.minutes", minutes=minutes)
        else:
            return ago
        return self.t("play.caption", ago=ago, played=played)

    def _played_ago(self, stamp, now=None):
        """How long ago ``stamp`` was, in the coarsest unit that still says something."""
        elapsed = max(0.0, (now if now is not None else time.time()) - stamp)
        if elapsed < 60:
            return self.t("play.ago.now")
        if elapsed < 3600:
            return self.t("play.ago.minutes", minutes=int(elapsed // 60))
        if elapsed < 86400:
            return self.t("play.ago.hours", hours=int(elapsed // 3600))
        if elapsed < 7 * 86400:
            return self.t("play.ago.days", days=int(elapsed // 86400))
        return datetime.fromtimestamp(stamp).strftime("%d/%m/%Y")

    def has_auto_state(self, rom):
        """Whether Play would resume ``rom`` from RetroArch's automatic state.

        Only with "Resume where I left off" on: the file may sit there from an
        earlier session, but with the setting off the launch ignores it, and
        a badge promising otherwise would lie.
        """
        if not self.config_manager.get_auto_resume():
            return False
        console = rom.get("console")
        path = rom.get("path")
        if not console or not path:
            return False
        return save_states.has_auto_state(
            self.config_manager.get_console_states_dir(console), path
        )

    def _sync_animations_class(self, *_args):
        """``.animated`` on the window while GNOME wants animations (issue 915)."""
        enabled = True
        if self._gtk_settings is not None:
            enabled = bool(self._gtk_settings.get_property("gtk-enable-animations"))
        if enabled:
            self.add_css_class("animated")
        else:
            self.remove_css_class("animated")
        return enabled

    def set_rom_launching(self, rom, launching):
        """The game's card shows "Starting…" on every page it is on (issue 904)."""
        for grid in self.pages.grids():
            grid.set_rom_launching(rom, launching)

    def on_game_ended(self, rom):
        """Bring the library up to date with a game that just ended.

        The play time and the last-played order changed, and so may the
        automatic state the resume badge reports: the Recently played page
        is rebuilt when it has been built at all, and the game's card on
        every other page re-reads its play state.
        """
        if self.pause_menu is not None and self.pause_menu_open:
            # The game is gone under its pause menu (issue 957).
            self.pause_menu.close_menu()
        self.sidebar.sync_recent_row()
        if self.pages.grid_for(RECENT_ID) is not None or self.current_console == RECENT_ID:
            self.pages.ensure_recent_loaded()
        for grid in self.pages.grids():
            grid.refresh_rom_play_state(rom)
        # The session may have left save states and screenshots (issue 1133).
        self._refresh_captures()
        self._refresh_statistics()
        # What the session unlocked (issue 1026).
        self.achievements.on_game_ended(rom)
        # Restore is possible again now that nothing runs (issue 1168).
        self.on_save_history_changed(rom)
        # Play counts, play time and last played feed smart playlists (issue 1170).
        self.smart_playlists.refresh()
        # Big Picture's chips count states and plays, and Recent lists them.
        self._notify_big_picture_library()

    # ----- save states and screenshots (issue 1133) -------------------------------
    def roms_for_console(self, console):
        """The library's ROM dicts for ``console`` (the capture pages' lookup)."""
        roms = self._initial_roms.get(console)
        if roms is None and self.playlist_manager.playlist_exists(console):
            roms = self.playlist_manager.load_playlist(console)
        return roms or []

    def has_captures(self, scope):
        """Whether anything for the ``scope`` capture page is on disk."""
        page = self.capture_pages[scope]
        # Those of a hidden game are listed nowhere (issue 1459): they do not count.
        return captures_present(
            page.kind,
            page.root(),
            include_auto=self.config_manager.get_auto_resume(),
            roms_for=self.roms_for_console,
            hidden=self.hidden_games.paths(),
        )

    def _refresh_captures(self):
        """Bring the capture rows and the capture page on screen up to date."""
        self.sidebar.sync_capture_rows()
        if is_capture_scope(self.current_console):
            self.capture_pages[self.current_console].refresh()
            self._update_window_title(self.current_console)

    def _refresh_statistics(self):
        """Bring the "Statistics" row, and its page when on screen, up to date."""
        self.sidebar.sync_statistics_row()
        if self.current_console == STATISTICS_ID:
            self.statistics.refresh()

    def refresh_trophies(self):
        """A status or an award changed (issue 1476): the "Trophy Case" row,
        and its page when it was built, follow."""
        self.sidebar.sync_trophies_row()
        if self.pages.grid_for(TROPHIES_ID) is not None or self.current_console == TROPHIES_ID:
            self.pages.ensure_trophies_loaded()
        # Big Picture's shelf card and count follow too.
        self._notify_big_picture_library()

    def on_statistics_changed(self):
        """The session log was cleared: every view of it follows (issue 1458)."""
        self._refresh_statistics()
        self._notify_big_picture_library()

    def on_captures_changed(self, rom=None):
        """A save state or screenshot was deleted: every view of it follows."""
        self._refresh_captures()
        if rom is not None:
            for grid in self.pages.grids():
                grid.refresh_rom_play_state(rom)
        details = getattr(self, "game_details", None)
        if details is not None and hasattr(details, "refresh_captures"):
            details.refresh_captures()

    def on_starting_points_changed(self, rom=None):
        """A starting point was made, renamed or deleted (issue 1215)."""
        details = getattr(self, "game_details", None)
        if details is not None and hasattr(details, "refresh_starting_points"):
            details.refresh_starting_points()
        shell = getattr(self, "big_picture_shell", None)
        if shell is not None and hasattr(shell, "refresh_starting_points"):
            shell.refresh_starting_points(rom)

    def _on_active_changed(self, *_args):
        """Back in the window: a capture page shows what was saved meanwhile,
        and Statistics knows when a new day has begun."""
        if self.is_active():
            self._refresh_captures()
            self._refresh_statistics()

    def launch_rom_at_state(self, rom, slot, hardcore_off=None):
        """Launch ``rom`` and load the state parked on ``slot`` (issue #180)."""
        self.game.launch_at_state(rom, slot, hardcore_off=hardcore_off)

    def open_game_details(self, rom, tab="summary"):
        """The game details dialog (issue 913): from the menu, Alt+Return or the pad's X.

        ``tab`` is the one it opens on (issue 1082): every way in lands on
        the part of the game it is about. Returns the dialog (None in Big
        Picture, whose layout has a page for it).
        """
        if self._big_picture:
            # The couch layout has a page for it, not a dialog.
            self.big_picture_shell.open_details(rom)
            return None
        current = self.game_details
        if current is not None and current.path == str(rom.get("path", "")):
            # Already open on this game: show the tab, never a second window.
            current.show_tab(tab)
            return current
        from openemux.ui.game_details import GameDetailsDialog

        # The view the game is opened from picks the hero's art (issue 1275).
        dialog = GameDetailsDialog(self, rom, tab=tab, view_mode=self._view_mode)
        self.game_details = dialog
        dialog.connect("closed", self._on_game_details_closed)
        dialog.present(self)
        return dialog

    def _on_game_details_closed(self, dialog):
        if self.game_details is dialog:
            self.game_details = None

    def refresh_game_details(self, path):
        """Something outside the details changed a game (an agent's edit):
        an open details dialog on it reads it again. True when one did."""
        dialog = self.game_details
        if dialog is None or str(dialog.rom.get("path", "")) != str(path):
            return False
        dialog.reload()
        return True

    def open_cheats_dialog(self, rom):
        """A game's cheats (issue 1042), over whatever asked for them."""
        from openemux.ui.cheats_dialog import CheatsDialog

        dialog = CheatsDialog(self, rom)
        dialog.present(self)
        return dialog

    def open_graphics_dialog(self, rom=None, console=None, on_changed=None):
        """A game's Graphics settings, or a console's (issue 1530)."""
        from openemux.ui.graphics_dialog import GraphicsDialog

        dialog = GraphicsDialog(self, rom=rom, console=console, on_changed=on_changed)
        dialog.present(self)
        return dialog

    def open_metadata_dialog(self, rom):
        """A game's metadata (issue 1023): its details on Game Info (issue 1082)."""
        return self.metadata.open_dialog(rom)

    def edit_metadata_for(self, rom):
        """Edit metadata from a card: the bulk editor when ``rom`` is part of
        a multi-selection (issue 1029), its details on Game Info otherwise."""
        return self.metadata.edit_games(self._target_roms_for(rom))

    def scope_roms(self):
        """Every game of the page in view, whatever the search box shows."""
        grid = self.pages.grid_for(self.current_console)
        if grid is None:
            return []
        grids = grid.grids() if getattr(grid, "is_group", False) else [grid]
        return [rom for each in grids for rom in each.roms()]

    def _library_roms(self):
        """Every game of the library, the hidden ones too, from the playlists."""
        roms = []
        for console in self.library_consoles:
            roms.extend(self.playlist_manager.load_playlist(console))
        return roms

    def _is_favorite_rom(self, rom):
        return self.playlist_manager.is_favorite(rom["path"])

    def _has_local_cover(self, rom, kind=COVER_ART):
        return bool(find_local_art(Path(self.roms_path), rom["console"], rom["name"], kind))

    def _toggle_favorite_from_ui(self, rom):
        is_now_favorite = self.playlist_manager.toggle_favorite(rom)
        toast_key = "toast.favorite.added" if is_now_favorite else "toast.favorite.removed"
        toast = Adw.Toast(title=self.t(toast_key, name=rom["name"]))
        toast.set_timeout(3)
        self.add_toast(toast)
        self.after_favorites_changed()
        return is_now_favorite

    def after_favorites_changed(self):
        """The favorites changed: their page, the sidebar row and Big Picture follow."""
        if self.current_console == FAVORITES_ID:
            self.pages.ensure_favorites_loaded()
        elif self.pages.grid_for(FAVORITES_ID) is not None:
            self.pages.ensure_favorites_loaded()
        # The first star puts the row in the sidebar, the last one takes it
        # out -- unless the user is standing on the page (issue #382).
        self.sidebar.sync_favorites_row()
        # A smart playlist may ask for favorites (issue 1170).
        self.smart_playlists.refresh()
        self._notify_big_picture_library()

    def _choose_cover_for_rom(self, rom, on_done=None, kind=COVER_ART):
        title_key = "dialog.label.choose.title" if kind == LABEL_ART else "dialog.cover.choose.title"
        dialog = Gtk.FileDialog()
        dialog.set_title(self.t(title_key))
        dialog.set_accept_label(self.t("dialog.start"))
        dialog.set_modal(True)
        filters, default_filter = image_filters(self.t("dialog.filter.images"))
        dialog.set_filters(filters)
        dialog.set_default_filter(default_filter)

        def _on_chosen(dlg, result):
            try:
                selected = dlg.open_finish(result)
            except GLib.Error:
                # Dismissed by the user; nothing to report.
                return
            if selected is None:
                return
            path = selected.get_path()
            if path:
                self.set_rom_art_from_file(rom, path, kind, on_done=on_done, origin="menu")

        dialog.open(self, None, _on_chosen)

    def set_rom_art_from_file(self, rom, path, kind=COVER_ART, on_done=None, origin="menu", notify=None):
        """Save the image at ``path`` as ``rom``'s art of ``kind``, as chosen by
        the user: from the file chooser, or dropped on a preview in the
        Artwork tab (issue 1097). ``notify`` says the outcome where it shows
        (Game details' own toasts); the window's toasts otherwise. Returns
        whether it was saved."""
        notify = notify or self._toast
        suffix = Path(path).suffix.lower().lstrip(".")
        if suffix not in SUPPORTED_COVER_EXTS:
            notify(self.t("toast.cover.invalid_extension"))
            return False
        try:
            saved = save_local_art(Path(self.roms_path), rom["console"], rom["name"], path, kind)
            artwork_sources.record(
                Path(self.roms_path), rom["console"], kind, rom["name"], saved,
                artwork_sources.SOURCE_MANUAL, origin=origin,
            )
        except (OSError, ValueError) as exc:
            # An unreadable file, or the slot's own file dropped back on it
            # (shutil.SameFileError is an OSError).
            logger.warning("artwork from file failed: rom=%s error=%s", rom.get("name"), exc)
            notify(self.t("artwork.toast.save_failed"))
            return False
        updated_key = "toast.label.updated" if kind == LABEL_ART else "toast.cover.updated"
        notify(self.t(updated_key, name=display_title(rom, self.game_metadata)))
        if callable(on_done):
            on_done()
        return True

    def _remove_cover_for_rom(self, rom, on_done=None, kind=COVER_ART):
        removed = remove_local_art(Path(self.roms_path), rom["console"], rom["name"], kind)
        if removed:
            artwork_sources.forget(Path(self.roms_path), rom["console"], kind, rom["name"])
            removed_key = "toast.label.removed" if kind == LABEL_ART else "toast.cover.removed"
            toast = Adw.Toast(title=self.t(removed_key, name=display_title(rom, self.game_metadata)))
            toast.set_timeout(3)
            self.add_toast(toast)
            if callable(on_done):
                on_done()

    def _rename_rom_from_ui(self, rom, name=None, heading_key="dialog.rename.heading"):
        """Ask for a new file name and rename. ``name`` prefills the entry
        (Rename from Metadata, issue 1086: the name it built, to preview and
        edit); the game's own name otherwise. Nothing for a game whose file
        keeps its name (an arcade set, issue 1142): F2 reaches here past the
        menus that hide Rename."""
        if not can_rename(rom):
            return
        entry = Gtk.Entry()
        entry.set_text(display_text(rom["name"] if name is None else name))
        entry.set_activates_default(True)

        dialog = Adw.AlertDialog(
            heading=self.t(heading_key),
            body=self.t("dialog.rename.body"),
        )
        dialog.set_extra_child(entry)
        dialog.add_response("cancel", self.t("dialog.cancel"))
        dialog.add_response("rename", self.t("dialog.rename.confirm"))
        dialog.set_response_appearance("rename", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("rename")
        dialog.set_close_response("cancel")

        def _on_response(_dlg, response):
            if response != "rename":
                return
            self._apply_rename(rom, entry.get_text())

        dialog.connect("response", _on_response)
        dialog.present(self)

        def _focus_entry():
            # After present(), and through the dialog: AdwAlertDialog picks its
            # own focus while mapping (the default response), so a plain
            # grab_focus here loses the race. Selecting the name means typing
            # replaces it and Enter confirms, so renaming never needs the mouse.
            dialog.set_focus(entry)
            entry.select_region(0, -1)
            return False

        GLib.idle_add(_focus_entry)

    @property
    def game_data(self):
        """Every store keyed by ROM path, as the window holds them now (issue 1209).

        Built on each use: a new ROM folder replaces the playlist and
        collection managers.
        """
        data = library_game_data(
            self.playlist_manager,
            self.play_history,
            self.play_sessions,
            self.config_manager,
            self.collection_manager,
            self.metadata,
            self.achievements,
            self.save_history,
            self.patch_bases,
            self.steam.store,
            self.starting_points,
            # A deleted game's starting points go to the trash, like the game.
            file_trash.move_to_trash,
        )
        # Each file's dump checksums follow it (issue 1211): a cache that
        # rebuilds itself, so it lists no paths of its own.
        identity = PathStore(
            "identity",
            lambda _console, old_path, new_path: self.identity.repath(old_path, new_path),
            lambda _console, path: self.identity.forget(path),
        )
        return GameData(data.stores + (identity,))

    def repath_rom_everywhere(self, console, old_path, new_path):
        """Point every store keyed by ROM path at the ROM's new path.

        After a ROM rename, and for each game a console-folder rename or
        merge moved (issue 1147).
        """
        self.game_data.repath(console, old_path, new_path)

    def on_save_history_changed(self, rom):
        """A copy of ``rom``'s save was taken or restored: Game details follows."""
        details = getattr(self, "game_details", None)
        if details is not None and hasattr(details, "refresh_save_history"):
            details.refresh_save_history(rom)
        shell = getattr(self, "big_picture_shell", None)
        if shell is not None and hasattr(shell, "refresh_save_history"):
            shell.refresh_save_history(rom)
        return False

    def _apply_rename(self, rom, new_name):
        """Rename ``rom`` and everything keyed on it; the renamed rom, or None
        when it failed (a toast says why)."""
        try:
            renamed = rename_rom(
                Path(self.roms_path),
                rom,
                new_name,
                states_dir=self.config_manager.get_console_states_dir(rom["console"]),
                screenshots_dir=self.config_manager.get_console_screenshots_dir(rom["console"]),
            )
        except (RomActionError, OSError) as exc:
            # OSError: a read-only folder, a name the file system refuses.
            self._toast(self.t("toast.rom.rename_failed", error=str(exc)), timeout=6)
            return None
        self.repath_rom_everywhere(rom["console"], rom["path"], renamed["path"])
        self._toast(self.t("toast.rom.renamed", name=renamed["name"]))
        self._reload_current_page()
        return renamed

    def _confirm_delete_roms(self, roms):
        roms = [rom for rom in roms or [] if rom]
        if not roms:
            return
        heading = (
            self.t("dialog.delete.heading", name=roms[0]["name"])
            if len(roms) == 1
            else self.t("dialog.delete.heading.many", count=len(roms))
        )
        dialog = Adw.AlertDialog(heading=heading, body=self.t("dialog.delete.body"))
        dialog.add_response("cancel", self.t("dialog.cancel"))
        dialog.add_response("delete", self.t("dialog.delete.confirm"))
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")

        def _on_response(_dlg, response):
            if response == "delete":
                self._delete_roms(roms)

        dialog.connect("response", _on_response)
        dialog.present(self)

    def _delete_roms(self, roms):
        deleted = 0
        for rom in roms:
            try:
                delete_rom(Path(self.roms_path), rom)
            except RomActionError as exc:
                logger.warning("rom delete failed: rom=%s error=%s", rom.get("name"), exc)
                self._toast(self.t("toast.rom.delete_failed", name=rom["name"]), timeout=6)
                continue
            self.game_data.forget(rom["console"], rom["path"])
            self.sidebar.sync_recent_row()
            deleted += 1

        if deleted:
            self._toast(self.t("toast.rom.deleted", count=deleted))
        self._on_selection_changed([])
        self._reload_current_page()
        # forget_rom drops the ROM from FAVORITES.list too, so the last
        # favorite can go this way as well as through the star.
        self.sidebar.sync_favorites_row()
        self.sidebar.sync_hidden_row()
        # forget drops the game's sessions too (issue 1458): the last game
        # played can take the "Statistics" row with it.
        if deleted:
            self.on_statistics_changed()
        # Big Picture: a details page showing a game that just went has nothing
        # left to show (issues 957, 975).
        if deleted and self._big_picture:
            self.big_picture_shell.forget_games({rom["path"] for rom in roms})

    def _sync_covers_for_selection(self):
        selected = list(self._selected_roms)
        if not selected:
            return
        by_console = {}
        for rom in selected:
            by_console.setdefault(rom["console"], []).append(rom)
        self._clear_selection()
        self._start_cover_sync(scope="selection", selected_console=None, library=by_console)

    def _reload_current_page(self):
        """Re-read the page the user is looking at after the library changed."""
        console = self.current_console
        if console == ALL_CONSOLES_ID:
            self.pages.ensure_all_loaded()
        elif console == FAVORITES_ID:
            self.pages.ensure_favorites_loaded()
        elif console == RECENT_ID:
            self.pages.ensure_recent_loaded()
        elif console == TROPHIES_ID:
            self.pages.ensure_trophies_loaded()
        elif is_collection_scope(console):
            self.pages.ensure_collection_loaded(collection_slug(console))
        else:
            self.pages.ensure_loaded(console)

    def _scan_current_console(self):
        self._show_scan_roms_dialog()

    def _rescan_single_console(self, console, show_toast=False):
        if not console or console == ALL_CONSOLES_ID:
            return self._rescan_all_consoles(show_toast=show_toast)
        if self._scan_running:
            self._queue_rescan(console=console, show_toast=show_toast)
            if show_toast:
                toast = Adw.Toast(title=self.t("toast.scan_running"))
                toast.set_timeout(3)
                self.add_toast(toast)
            return None

        origin_view = self.content_stack.get_visible_child_name()
        self._scan_running = True
        task_id = self.tasks.begin("scan", self.t("status.scan.starting"), total=1)
        known = self.relink.known_paths()

        def _worker():
            summary = {"console": console, "roms": 0}
            try:
                summary["roms"] = len(
                    self.playlist_manager.scan_and_rebuild_playlist(console)
                )
                summary["relink"] = self.relink.plan(known)
            except Exception as exc:
                # _on_rescan_*_done_ui is what clears _scan_running. A worker
                # that dies without reaching it leaves the flag set for the
                # rest of the session, and every later scan is refused with
                # "a scan is already running" (issue #214).
                logger.exception("rescan crashed: console=%s", console)
                summary["error"] = str(exc)
            GLib.idle_add(self._on_rescan_single_done_ui, task_id, summary, show_toast, origin_view)

        Thread(target=_worker, daemon=True).start()
        return {"started": True}

    def _rescan_all_consoles(self, show_toast=False, only_changed=False):
        if self._scan_running:
            self._queue_rescan(console=None, show_toast=show_toast)
            if show_toast:
                toast = Adw.Toast(title=self.t("toast.scan_running"))
                toast.set_timeout(3)
                self.add_toast(toast)
            return None
        origin_view = self.content_stack.get_visible_child_name()
        self._scan_running = True
        task_id = self.tasks.begin("scan", self.t("status.scan.starting"))

        def _on_progress(evt):
            GLib.idle_add(
                self.tasks.update,
                task_id,
                evt.get("current", 0),
                evt.get("total", 0),
                self.t("status.scan.progress", current=evt.get("current", 0), total=evt.get("total", 0)),
            )

        known = self.relink.known_paths()

        def _worker():
            try:
                summary = self.playlist_manager.scan_and_rebuild_all_playlists(
                    on_progress=_on_progress, only_changed=only_changed
                )
                summary["relink"] = self.relink.plan(known)
            except Exception as exc:
                logger.exception("rescan crashed")
                summary = {
                    "consoles": {},
                    "total_consoles": 0,
                    "total_roms": 0,
                    "failed": {},
                    "error": str(exc),
                }
            GLib.idle_add(self._on_rescan_all_done_ui, task_id, summary, show_toast, origin_view)

        Thread(target=_worker, daemon=True).start()
        return {"started": True}

    def run_after_rescan(self, callback):
        """Run ``callback`` once the library shows what is on disk.

        At once when no scan is running or queued. Otherwise after the
        refresh that ends the scan: a step that navigates or focuses a card
        has to wait for it, because the refresh rebuilds the grids and
        returns to the page that was showing when the scan began.
        """
        if self._scan_running or self._rescan_pending is not None:
            self._after_rescan.append(callback)
            return
        callback()

    def _drain_after_rescan(self):
        if self._rescan_pending is not None:
            # Another scan starts next and refreshes again: wait for that one.
            return
        waiting, self._after_rescan = self._after_rescan, []
        for callback in waiting:
            # One failing step must not drop the rest, nor stop the scan's
            # done handler (its toasts and banners) that runs this.
            try:
                callback()
            except Exception:
                logger.exception("after-rescan step failed")

    def _queue_rescan(self, console, show_toast):
        """Remember a rescan that could not start, to run when this one ends.

        Two callers hand in ``show_toast=False`` and depend on the rescan
        actually happening: the one after an import ("new files on disk:
        rebuild the playlists so they show up") and the one after the ROM
        folder changes. Imports are gated only by ``ImportFlow.running``, so one
        can finish while the always-on startup scan is still in flight -- and
        the request was dropped with no retry and no message. The user saw
        "imported" and then no new games, which reads as a failed import
        (issue #225).
        """
        pending = self._rescan_pending
        if pending is not None and pending["console"] is None:
            # A whole-library rescan already queued covers any single console.
            pending["show_toast"] = pending["show_toast"] or show_toast
            return
        if pending is not None and console is not None and pending["console"] != console:
            # Two different consoles asked: only the whole library covers both.
            console = None
        self._rescan_pending = {
            "console": console,
            "show_toast": bool(show_toast or (pending or {}).get("show_toast")),
        }
        logger.info("rescan queued: console=%s", console or "all")

    def _run_pending_rescan(self):
        """Start the rescan that was asked for while one was already running."""
        pending = self._rescan_pending
        self._rescan_pending = None
        if pending is None:
            return False
        logger.info("rescan queued run: console=%s", pending["console"] or "all")
        if pending["console"] is None:
            self._rescan_all_consoles(show_toast=pending["show_toast"])
        else:
            self._rescan_single_console(pending["console"], show_toast=pending["show_toast"])
        return False

    def _on_rescan_single_done_ui(self, task_id, summary, show_toast, origin_view):
        self._scan_running = False
        # Before the library is drawn again, so a moved game shows its data.
        self.relink.apply(summary.get("relink"))
        # Games that just arrived get their metadata looked up (issue 1024).
        GLib.idle_add(self._lookup_new_games)
        # After this handler, so its own toast lands first and the queued run
        # starts against a library that has already been refreshed.
        GLib.idle_add(self._run_pending_rescan)
        self.tasks.update(task_id, current=1, total=1)
        self.tasks.finish(task_id)
        self.refresh_library(preferred_view=origin_view or summary.get("console"))
        self._on_search_changed(self.search_entry)
        self._drain_after_rescan()
        if summary.get("error"):
            self._toast(self.t("toast.scan_failed", error=summary["error"]), timeout=6)
            return False
        if show_toast:
            toast = Adw.Toast(title=self.t("toast.playlist_rebuilt", console=summary.get("console")))
            toast.set_timeout(4)
            self.add_toast(toast)
        return False

    def _on_rescan_all_done_ui(self, task_id, summary, show_toast, origin_view):
        self._scan_running = False
        self.relink.apply(summary.get("relink"))
        GLib.idle_add(self._lookup_new_games)
        GLib.idle_add(self._run_pending_rescan)
        self.tasks.finish(task_id)
        self.refresh_library(preferred_view=origin_view)
        self._on_search_changed(self.search_entry)
        self._drain_after_rescan()
        if self._offer_covers_after_scan:
            # The folder was just chosen: the covers are the next thing a new
            # library wants, and nothing used to suggest them (issue 909).
            self._offer_covers_after_scan = False
            total = int(summary.get("total_roms") or 0)
            if total > 0 and not self._cover_sync_running:
                self.covers_banner.set_title(self.t("banner.covers.offer", count=total))
                self.covers_banner.set_revealed(True)
        if summary.get("error"):
            self._toast(self.t("toast.scan_failed", error=summary["error"]), timeout=6)
            return False
        failed = summary.get("failed") or {}
        if failed:
            # The rest of the library did scan; say which consoles did not
            # instead of reporting a clean run (issue #214).
            self._toast(
                self.t("toast.scan_partial", consoles=", ".join(sorted(failed))),
                timeout=6,
            )
            return False
        if show_toast:
            toast = Adw.Toast(
                title=self.t(
                    "toast.playlists_rebuilt_all",
                    consoles=summary["total_consoles"],
                    roms=summary["total_roms"],
                )
            )
            toast.set_timeout(4)
            self.add_toast(toast)
        return False

    def _lookup_new_games(self):
        self.metadata.lookup_new_games(self._library_roms())
        # After every scan: new games get hashed, and the progress is asked
        # for when the copy is old (issue 1026).
        self.achievements.start_refresh()
        # New and changed files are compared with the dump list (issue 1211).
        self.identity.start_refresh()
        return False

    def _start_startup_scan(self):
        """Pick up what changed on the disk since the last run.

        Only the consoles whose folders moved are walked (issue 901): the
        rest answer from their index, so a second launch of an unchanged
        library writes no playlist and performs no fsync. Refresh, and the
        scan dialog, still walk everything.
        """
        # What the library held before, so the games the scan finds can be
        # told apart and looked up (issue 1024).
        self.metadata.remember_library(self._library_roms())
        # A folder rename a crash interrupted is finished before the scan
        # reads the folders (issue 1147).
        try:
            self.folder_actions.recover()
        except Exception:
            logger.exception("folder op recovery failed")
        self._rescan_all_consoles(show_toast=False, only_changed=True)

    def _show_sync_covers_dialog(self):
        if not self.library_consoles:
            self._toast(self.t("toast.sync_no_consoles"))
            return

        combo = self._build_console_dropdown(
            self.library_consoles,
            default_id=None,
            include_all=True,
        )
        default_scope = "all"
        if self.current_console in self.visible_consoles:
            default_scope = self.current_console
        elif self.current_console == ALL_CONSOLES_ID:
            default_scope = ALL_CONSOLES_ID
        elif self.library_consoles:
            default_scope = self.library_consoles[0]
        if default_scope == "all":
            # Unreachable: the guard at the top of this method returns when
            # there are no visible consoles, so the branch above always fires.
            # Kept as the belt to that braces, and marked so it does not read
            # as a gap in the coverage report.
            default_scope = ALL_CONSOLES_ID  # pragma: no cover
        self._set_console_dropdown_active_id(combo, default_scope)

        # Adw.AlertDialog with an extra child, the same shape the import flow's
        # console prompt uses -- Gtk.Dialog and get_content_area() are both
        # deprecated, and the hand-built content area was reimplementing the
        # margins Adwaita already applies (issue #235).
        dialog = self._scope_dialog("dialog.sync.title", "dialog.sync.scope", combo)

        def _on_response(_dlg, response):
            if response != "start":
                return
            selected = self._get_console_dropdown_active_id(combo) or self.current_console or self.library_consoles[0]
            if selected == ALL_CONSOLES_ID:
                self._start_cover_sync(scope="all", selected_console=None)
            else:
                self._start_cover_sync(scope="console", selected_console=selected)

        dialog.connect("response", _on_response)
        dialog.present(self)

    def _show_scan_roms_dialog(self):
        combo = self._build_console_dropdown(
            SYSTEM_IDS,
            default_id=None,
            include_all=True,
        )

        default_scope = self.current_console if self.current_console in SYSTEM_IDS else ALL_CONSOLES_ID
        self._set_console_dropdown_active_id(combo, default_scope)

        dialog = self._scope_dialog("dialog.scan.title", "dialog.scan.scope", combo)

        def _on_response(_dlg, response):
            if response != "start":
                return
            selected = self._get_console_dropdown_active_id(combo) or ALL_CONSOLES_ID
            if selected == ALL_CONSOLES_ID:
                self._rescan_all_consoles(show_toast=True)
            else:
                self._rescan_single_console(selected, show_toast=True)

        dialog.connect("response", _on_response)
        dialog.present(self)

    def _scope_dialog(self, heading_key, body_key, child):
        """An ``Adw.AlertDialog`` asking for a console, with ``child`` inside.

        The scan and sync prompts differ only in their two strings, so they
        share the assembly rather than each hand-building a content area.
        """
        dialog = Adw.AlertDialog(
            heading=self.t(heading_key),
            body=self.t(body_key),
        )
        dialog.set_extra_child(child)
        dialog.add_response("cancel", self.t("dialog.cancel"))
        dialog.add_response("start", self.t("dialog.start"))
        dialog.set_response_appearance("start", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("start")
        dialog.set_close_response("cancel")
        return dialog

    def _on_sync_covers_clicked(self, _button):
        self._sync_covers_for_current_scope()

    def _sync_covers_for_current_scope(self):
        """Sync covers for the selected console, or all of them when 'All' is on."""
        if not self.library_consoles:
            self._toast(self.t("toast.sync_no_consoles"))
            return
        selected = self.current_console
        if selected in self.visible_consoles:
            self._start_cover_sync(scope="console", selected_console=selected)
        else:
            self._start_cover_sync(scope="all", selected_console=None)

    def _start_cover_sync(self, scope, selected_console, library=None):
        if self._cover_sync_running:
            toast = Adw.Toast(title=self.t("toast.sync_running"))
            toast.set_timeout(3)
            self.add_toast(toast)
            return
        # However the sync was started, the offer is answered.
        self.covers_banner.set_revealed(False)

        # A caller can hand in the exact ROMs to cover (a selection); otherwise
        # the scope decides how much of the library is read.
        if library is None:
            library = {}
            if scope == "console" and selected_console in self.library_consoles:
                library[selected_console] = self.playlist_manager.load_playlist(selected_console)
            else:
                for console in self.library_consoles:
                    library[console] = self.playlist_manager.load_playlist(console)

        # Every sync is multi-kind now (issue #76): box art everywhere, labels
        # where a frame exists -- each pass skips per kind, and passes no
        # enabled provider serves are dropped inside the sync itself.
        passes = build_artwork_passes(library, cartridge_render.label_consoles())
        if not passes:
            self._toast(self.t("toast.sync_no_consoles"))
            return
        self._start_artwork_sync(passes)

    def _start_post_import_artwork_sync(self, imported_paths):
        """Fetch artwork for the ROMs an import just added.

        Box art for every console involved, plus cartridge labels for the ones
        that have a frame to composite a label into -- a label scraped for a
        console with no frame has nothing to sit in and would be served as box
        art on the card instead. Only the imported ROMs are covered, and the
        artwork type configured in Preferences is left alone: both kinds are
        wanted here regardless of which one the user picked for manual syncs.
        """
        if not imported_paths:
            return

        library = {}
        for entry in self.playlist_manager.entries_for_paths(imported_paths):
            library.setdefault(entry["console"], []).append(entry)
        passes = build_artwork_passes(library, cartridge_render.label_consoles())
        if not passes:
            return

        if self._cover_sync_running:
            # A sync the user started explicitly is already in flight. Don't
            # fight it, and don't nag with "sync already running" on a path the
            # user did not ask for -- the next manual sync picks these up.
            logger.info("post-import artwork sync skipped: a sync is already running")
            return

        logger.info(
            "post-import artwork sync: passes=%s",
            [(kind, sorted(lib)) for kind, lib in passes],
        )
        self._start_artwork_sync(passes)

    def _start_artwork_sync(self, passes, replace_existing=False, on_finished=None):
        """Run a multi-kind artwork sync as a single cancellable task.

        ``on_finished`` runs on the UI thread once the sync is done, for the
        callers whose view the generic reload does not cover (a single ROM
        synced while a collection is on screen).
        """
        self._cover_sync_running = True
        cancel_event = Event()
        self._cover_sync_cancel = cancel_event
        task_id = self.tasks.begin(
            "covers",
            self.t("status.covers.starting"),
            on_cancel=cancel_event.set,
        )
        toast = Adw.Toast(title=self.t("toast.sync_started"))
        toast.set_timeout(3)
        self.add_toast(toast)

        def _on_progress(evt):
            # One task spans both kinds, so the label follows what is in flight.
            label = (
                "status.labels.progress"
                if evt.get("art_kind") == COVER_ART_TYPE_CARTRIDGE_LABEL
                else "status.covers.progress"
            )
            GLib.idle_add(
                self.tasks.update,
                task_id,
                evt.get("processed", 0),
                evt.get("total", 0),
                self.t(label),
            )
            # Batched incremental reveal (issue #187): box art that just
            # landed shows up while the run is still going. Labels wait for
            # the final reload -- a label alone re-composites the cartridge
            # anyway when the grid reloads.
            if (
                evt.get("result") == "downloaded"
                and evt.get("rom_path")
                and evt.get("art_kind") != COVER_ART_TYPE_CARTRIDGE_LABEL
            ):
                GLib.idle_add(
                    self._queue_cover_reveal,
                    {
                        "console": evt.get("console"),
                        "name": evt.get("rom_name"),
                        "path": evt.get("rom_path"),
                    },
                )

        def _on_done(summary):
            GLib.idle_add(self._on_cover_sync_done_ui, task_id, summary, on_finished)

        sync_artwork_async(
            passes=passes,
            covers_dir=self.roms_path,
            on_done=_on_done,
            sync_settings=self.config_manager.get_cover_sync_settings(),
            on_progress=_on_progress,
            should_cancel=cancel_event.is_set,
            replace_existing=replace_existing,
        )

    # -- incremental cover reveal (issue #187) ------------------------------
    #: Flush the pending reveals after this many downloads...
    COVER_REVEAL_BATCH = 8
    #: ...or after this long, whichever comes first: visible, intentional
    #: steps instead of per-file flicker.
    COVER_REVEAL_FLUSH_MS = 2500

    def _queue_cover_reveal(self, rom):
        """Collect one downloaded cover for the next batched reveal (UI thread)."""
        pending = self._reveal_pending
        console_changed = bool(pending) and pending[-1]["console"] != rom["console"]
        if console_changed:
            # The sync moved on: everything gathered for the previous console
            # is complete, so reveal it now rather than on the next timeout.
            self._flush_cover_reveal()
        self._reveal_pending.append(rom)
        if len(self._reveal_pending) >= self.COVER_REVEAL_BATCH:
            self._flush_cover_reveal()
        elif self._reveal_timer is None:
            self._reveal_timer = GLib.timeout_add(
                self.COVER_REVEAL_FLUSH_MS, self._flush_cover_reveal_from_timer
            )
        return False

    def _flush_cover_reveal_from_timer(self):
        self._reveal_timer = None
        self._flush_cover_reveal()
        return False

    def _flush_cover_reveal(self):
        if self._reveal_timer is not None:
            GLib.source_remove(self._reveal_timer)
            self._reveal_timer = None
        pending, self._reveal_pending = self._reveal_pending, []
        for rom in pending:
            # Only the scope on screen updates mid-run: targeted card
            # refreshes, never a full grid reload. Everything else waits for
            # the end-of-run reload, which stays as the consistency backstop.
            if self.current_console in (ALL_CONSOLES_ID, FAVORITES_ID, RECENT_ID, HIDDEN_ID, TROPHIES_ID) or (
                self.current_console == rom["console"]
            ):
                self.refresh_rom_artwork(rom, fade=True)

    def _on_cover_sync_done_ui(self, task_id, summary, on_finished=None):
        self._cover_sync_running = False
        self._cover_sync_cancel = None
        # Whatever is still queued reveals before the final reload takes
        # over; a cancelled run's grid then matches exactly what is on disk.
        self._flush_cover_reveal()
        self.tasks.finish(task_id)
        # Covers already downloaded are kept -- each is an independent file, so
        # a stopped run leaves useful work rather than a half-written state.
        done_key = "toast.sync_cancelled" if summary.get("cancelled") else "toast.sync_done"
        toast = Adw.Toast(
            title=self.t(
                done_key,
                downloaded=summary["downloaded"],
                skipped=summary["skipped"],
                errors=summary["errors"],
            )
        )
        toast.set_timeout(6)
        self.add_toast(toast)
        if not summary.get("cancelled"):
            self._toast_screenscraper_problem(summary.get("screenscraper_problem"))
        if self.current_console == ALL_CONSOLES_ID:
            self.pages.ensure_all_loaded()
        elif self.current_console == FAVORITES_ID:
            self.pages.ensure_favorites_loaded()
        elif self.current_console == RECENT_ID:
            self.pages.ensure_recent_loaded()
        elif self.current_console == TROPHIES_ID:
            self.pages.ensure_trophies_loaded()
        elif self.pages.grid_for(self.current_console) is not None:
            self.pages.ensure_loaded(self.current_console)
        if on_finished:
            on_finished()
        return False

    #: ScreenScraper problems a sync reports, to the text that explains each.
    SCREENSCRAPER_PROBLEM_TOASTS = {
        PROBLEM_REFUSED: "toast.screenscraper.refused",
        PROBLEM_QUOTA: "toast.screenscraper.quota",
        PROBLEM_UNREACHABLE: "toast.screenscraper.unreachable",
    }

    def _toast_screenscraper_problem(self, problem):
        """Say that ScreenScraper refused or never answered during a sync.

        Those ROMs are counted as missed like any game without art, which is
        how a wrong account used to fail with no word at all (issue #506).
        The button opens Settings at the ScreenScraper account.
        """
        key = self.SCREENSCRAPER_PROBLEM_TOASTS.get(problem)
        if key is None:
            return None
        toast = Adw.Toast(title=self.t(key))
        toast.set_timeout(8)
        toast.set_button_label(self.t("toast.screenscraper.open_prefs"))
        toast.connect("button-clicked", lambda _t: self._open_preferences(place="screenscraper"))
        self.add_toast(toast)
        return toast

    def _on_refresh_clicked(self, _button):
        selected_console = self.sidebar.selected_id() or self.current_console
        if selected_console == ALL_CONSOLES_ID:
            self._rescan_all_consoles(show_toast=False)
            return
        if selected_console == FAVORITES_ID:
            self.pages.ensure_favorites_loaded()
            return
        if selected_console == RECENT_ID:
            self.pages.ensure_recent_loaded()
            return
        if selected_console == HIDDEN_ID:
            self.pages.ensure_hidden_loaded()
            return
        if selected_console == TROPHIES_ID:
            self.pages.ensure_trophies_loaded()
            return
        if selected_console in SYSTEM_IDS:
            self._rescan_single_console(selected_console, show_toast=False)

    def on_launch_game(self, rom):
        self.game.launch(rom)

    def on_grid_open(self, rom):
        """A plain click on a card (issue 1040): the game's details.

        Details are the game's hub, as on Android; Play is their first button,
        and a double-click or the play icon on the cover still launch. Big
        Picture keeps its own click, which ``on_grid_activate`` handles.
        """
        if self._big_picture:
            self.on_grid_activate(rom)
            return
        self.open_game_details(rom)

    def on_grid_activate(self, rom):
        """A card activated (Enter, the pad's A, a double-click): launch it,
        or in Big Picture show it.

        Big Picture's A on a game opens its details page; Play is there
        (issues 957, 975).
        """
        if self._big_picture and self.big_picture_shell is not None:
            if self.selection_mode_active:
                # Multi-select: A (Enter, a click) toggles the game, as on
                # Android; it neither opens the details nor leaves the mode
                # (issue 957, QA round 1).
                self._toggle_selected_rom(rom)
                return
            self.big_picture_shell.show_game(rom)
            return
        self.on_launch_game(rom)

    def _toggle_selected_rom(self, rom):
        item = self._focused_rom_item()
        grid = self.pages.grid_for(self.current_console)
        if item is None or grid is None or item.rom.get("path") != rom.get("path"):
            return
        grid.toggle_item(item)
        self.navigation.refresh_hints()

    def apply_input_changes_to_running_game(self):
        """Carry a saved remap into the running game (issue #129).

        Called from the preferences dialog, which is why it stays on the
        window: the session behind it is what does the work.
        """
        return self.game.apply_input_changes()

    def _on_search_changed(self, _entry):
        self.apply_library_filters()

    def _visible_grid(self):
        visible = self.content_stack.get_visible_child_name()
        return self.pages.grid_for(visible) if visible else None

    def _on_search_activate(self, _entry):
        """Enter in the search box: launch the one match, or land on the first (issue 906)."""
        grid = self._visible_grid()
        if grid is None:
            return
        count = grid.count()
        if count == 1:
            self.on_launch_game(grid.visible_entries()[0].rom)
        elif count > 1:
            grid.focus_first_card()

    def _on_search_mode_changed(self, bar, _pspec):
        if bar.get_search_mode():
            return
        # Closing the bar (Escape, the button) clears the query so the page
        # is whole again, and puts the focus back on the games.
        self.search_entry.set_text("")
        grid = self._visible_grid()
        if grid is not None and self.get_mapped():
            grid.focus_first_card()

    def _sync_search_scope(self, scope):
        """Say in the placeholder what the box searches, and offer the whole library."""
        if scope in SYSTEM_IDS:
            placeholder = self.t("search.placeholder.console", console=get_system_display_name(scope))
        elif scope in (FAVORITES_ID, RECENT_ID, HIDDEN_ID, TROPHIES_ID) or is_collection_scope(scope) or is_capture_scope(scope):
            placeholder = self.t("search.placeholder.scope", scope=self.sidebar.label_for(scope))
        else:
            placeholder = self.t("search.placeholder.library")
        self.search_entry.set_placeholder_text(placeholder)
        # Typing on Statistics goes to the whole library by itself.
        offer = (
            bool(scope) and scope not in (ALL_CONSOLES_ID, STATISTICS_ID) and self.pages.has(ALL_CONSOLES_ID)
        )
        self.search_everywhere_button.set_visible(offer)
        self.search_empty_everywhere.set_visible(offer)

    def _on_search_everywhere(self, *_args):
        """Carry the query over to the "All" page (issue 906)."""
        query = self.search_entry.get_text()
        self._carrying_search_query = True
        try:
            if not self.sidebar.select(ALL_CONSOLES_ID):
                return
        finally:
            self._carrying_search_query = False
        self.search_entry.set_text(query)
        self.search_button.set_active(True)
        self.search_entry.grab_focus()
        # Setting the text moved the cursor before it, where typing goes on.
        self.search_entry.set_position(-1)
        self.apply_library_filters()

    def _on_grid_count_changed(self, grid):
        """A grid's filter let a different number through (incremental, issue 906)."""
        visible = self._visible_grid()
        if visible is None:
            return
        if visible is not grid and not (
            getattr(visible, "is_group", False) and grid in visible.grids()
        ):
            return
        self._update_window_title(self.current_console)

    def _sync_search_empty_state(self):
        """The "No games match" page shows when a query leaves nothing, once the filter is done."""
        query = self.search_entry.get_text().strip()
        grid = self._visible_grid()
        show = bool(query) and grid is not None and grid.count() == 0 and grid.filter_pending() == 0
        if show:
            self.search_empty.set_title(self.t("search.empty.title", query=query))
            body_key = (
                "search.empty.body.scope"
                if self.search_everywhere_button.get_visible()
                else "search.empty.body.library"
            )
            self.search_empty.set_description(self.t(body_key))
        self.search_empty.set_visible(show)

    def apply_library_filters(self):
        """Decide card visibility from the search query and the artwork filter.

        One place owns it. Filtering used to be an ad-hoc loop inside the
        search handler; adding a second independent loop for the artwork
        filter would let the two fight over the same visibility flag (#127).

        Public because the grid calls back into it when a card's artwork
        state settles, which happens after the filter first ran.
        """
        visible = self.content_stack.get_visible_child_name()
        if is_capture_scope(visible):
            self.capture_pages[visible].set_filter(self.search_entry.get_text())
            self._update_window_title(visible)
            return
        if visible == STATISTICS_ID and self.search_entry.get_text().strip():
            # Nothing to search here: the whole library answers (issue 1458).
            self._on_search_everywhere()
            return
        grid = self.pages.grid_for(visible) if visible else None
        if grid is None:
            return
        self._apply_filters_to(grid)

    def _apply_filters_to(self, grid):
        """The same decision, for a page that is not the visible one yet.

        A page whose rebuild was skipped keeps the filter it had when it was
        last on screen, so it has to be re-filtered before it is shown again
        (#230).

        The grid does the matching. It used to be a walk over the cards,
        hiding the ones that did not match -- which needs a widget per ROM,
        the thing virtualization takes away (#219). The window still decides
        *what* the filter is.
        """
        extra = None
        if self._big_picture and self.big_picture_shell is not None:
            # The games page's filter chips (issue 957).
            extra = self.big_picture_shell.facet_filter()
        extra = self._with_achievements_filter(extra)
        grid.set_filter(
            self.search_entry.get_text(),
            only_missing_artwork=self._filter_missing_artwork,
            extra=extra,
        )
        self._sync_search_empty_state()

    def _with_achievements_filter(self, extra):
        """``extra`` narrowed to games with achievements when that filter is on."""
        if not (self._filter_has_achievements and self.achievements.enabled()):
            return extra
        has = self.achievements.has_achievements
        # The cache's revision is in the key: a refresh that identified more
        # games makes the grid run the filter again.
        revision = self.achievements.cache.revision
        if extra is None:
            return (("achievements", revision), lambda rom: has(rom.get("path", "")))
        key, predicate = extra
        return (("achievements", revision, key), lambda rom: predicate(rom) and has(rom.get("path", "")))

    def _on_has_achievements_action(self, action, _param):
        enabled = not action.get_state().get_boolean()
        action.set_state(GLib.Variant("b", enabled))
        self._filter_has_achievements = enabled
        self.apply_library_filters()

    def _on_missing_artwork_action(self, action, _param):
        enabled = not action.get_state().get_boolean()
        action.set_state(GLib.Variant("b", enabled))
        self._filter_missing_artwork = enabled
        self.apply_library_filters()

    def _trigger_bootstrap_retry(self):
        app = self.get_application()
        if not hasattr(app, "request_bootstrap_retry_from_ui"):
            return
        started = app.request_bootstrap_retry_from_ui(self)
        if not started:
            toast = Adw.Toast(title=self.t("toast.bootstrap.already_running"))
            toast.set_timeout(3)
            self.add_toast(toast)
            return
        toast = Adw.Toast(title=self.t("toast.bootstrap.retry_started"))
        toast.set_timeout(3)
        self.add_toast(toast)

    def on_bootstrap_finished(self, result):
        if result.get("success"):
            toast = Adw.Toast(title=self.t("toast.bootstrap.completed"))
            toast.set_timeout(4)
            self.add_toast(toast)
            # A retry from Preferences finishes with this window already up,
            # so the start in __init__ ran before the step owed anything.
            self._start_deferred_asset_download()
            return
        failed_step = result.get("failed_step")
        if failed_step:
            title = self.t("toast.bootstrap.failed", step=failed_step)
        else:
            # No step to name: the run died around the loop rather than inside
            # it (issue #215). "step: None" told the user nothing; the error
            # itself is the only thing here worth reading.
            title = self.t(
                "toast.bootstrap.crashed",
                error=result.get("error") or self.t("toast.bootstrap.unknown_error"),
            )
        toast = Adw.Toast(title=title)
        toast.set_timeout(6)
        self.add_toast(toast)
