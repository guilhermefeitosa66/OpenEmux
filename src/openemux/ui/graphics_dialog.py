"""The Graphics settings of a game or a console (issue 1530).

Game details' "Graphics" row opens it for the game: every setting starts on
"Console default (X)", and picking a value gives the game its own, with the
reset arrow of the core and shader rows. Preferences › Cores › Advanced opens
it for a console, where the values are the console's.

For a game, "Find the best settings" measures which Resolution the game holds
at full speed (``core/graphics_bench.py``); nothing is saved until the user
applies the answer. When the game's core has no Graphics settings and another
core of the console has, the dialog offers that core for this game.

:class:`BenchController` runs the test for both layouts: Big Picture's
details page drives it too.
"""

import logging

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk

from openemux.core import core_options, graphics_bench
from openemux.core.systems import get_system_display_name

logger = logging.getLogger(__name__)

#: What the test assumes when the screen cannot be read.
DEFAULT_SCREEN_WIDTH = 1920
#: The sandbox folder of a test, under the runtime folder.
SANDBOX_FOLDER = "graphics-test"


def console_core(win, console):
    """The core a game of ``console`` without a core of its own launches with."""
    override = win.config_manager.get_console_core_override(console)
    if override:
        return override
    cores = win.core_catalog.cores_for_console(console)
    return cores[0].filename if cores else None


def game_core(win, rom):
    """The core file a launch of ``rom`` runs now, or ``None``."""
    launcher = win.runtime_manager.retroarch_launcher
    path = launcher.resolve_core_path(rom["console"], rom["path"])
    return path.replace("\\", "/").rsplit("/", 1)[-1] if path else None


def other_core(win, console, current):
    """Another core of ``console`` that has Graphics settings, or ``None``.

    Installed first, then the ones offered for download, in the catalog's
    order: for a ``mednafen_psx`` game, Beetle PSX HW.
    """
    catalog = win.core_catalog
    choices = catalog.cores_for_console(console) + catalog.downloadable_for_console(console)
    for core in choices:
        if core.filename != current and core_options.graphics_options(core.filename, console):
            return core.filename
    return None


def offered(win, rom):
    """Does the game get a Graphics row: its core has settings, or another core does."""
    console = rom["console"]
    core = game_core(win, rom)
    if core_options.graphics_options(core, console):
        return True
    return other_core(win, console, core) is not None


def summary(t, win, rom):
    """The Graphics row's subtitle: "Console default", or the game's own settings named."""
    console = rom["console"]
    core = game_core(win, rom)
    own = win.config_manager.core_options.get_for_rom(rom["path"], console, core)
    names = [
        t(option.label_key) for option in core_options.graphics_options(core, console) if option.key in own
    ]
    if not names:
        return t("graphics.summary.console")
    return t("graphics.summary.own", settings=", ".join(names))


def screen_width(widget):
    """The width in pixels of the screen ``widget`` is on, or ``DEFAULT_SCREEN_WIDTH``."""
    native = widget.get_native() if widget is not None else None
    surface = native.get_surface() if native is not None else None
    if surface is None:
        return DEFAULT_SCREEN_WIDTH
    monitor = surface.get_display().get_monitor_at_surface(surface)
    if monitor is None:
        return DEFAULT_SCREEN_WIDTH
    return monitor.get_geometry().width * monitor.get_scale_factor()


class BenchController:
    """One "Find the best settings" test, run for the UI.

    The callbacks are brought back to the main loop. The window keeps the one
    test running (``win.graphics_bench``): a second one, or a game, waits.
    """

    def __init__(self, win, rom, on_progress=None, on_done=None):
        self.win = win
        self.rom = dict(rom)
        self.console = rom["console"]
        self.core = game_core(win, rom)
        self.option = core_options.resolution_option(self.core, self.console)
        self._on_progress = on_progress or (lambda *_args: None)
        self._on_done = on_done or (lambda *_args: None)
        self.bench = None
        self.progress = None

    @staticmethod
    def running(win):
        bench = getattr(win, "graphics_bench", None)
        return bench is not None and bench.bench is not None

    def available(self):
        """Why the test cannot run now (an i18n key), or ``None``."""
        if self.option is None:
            return "graphics.find.no_resolution"
        # A game still starting has no process yet, but it will share the launcher.
        starting = getattr(getattr(self.win, "game", None), "_launching", None) is not None
        if starting or self.win.runtime_manager.is_running() or BenchController.running(self.win):
            return "graphics.find.busy"
        return None

    def current(self):
        store = self.win.config_manager.core_options
        return store.effective(self.rom["path"], self.console, self.core).get(self.option.key, self.option.default)

    def start(self, width):
        """Start the test; ``False`` when :meth:`available` says it cannot."""
        if self.available() is not None:
            return False
        config = self.win.config_manager
        rom_path = self.rom["path"]
        launcher = self.win.runtime_manager.retroarch_launcher
        patch = self.rom.get("patch")

        def _launch(bench, entry):
            return launcher.launch_process(rom_path, self.console, resume=False, entry=entry, bench=bench, patch=patch)

        self.bench = graphics_bench.GraphicsBench(
            _launch,
            self.option,
            graphics_bench.candidates(self.option, width),
            self.current(),
            config.get_runtime_dir() / SANDBOX_FOLDER,
            rom_path,
            self.console,
            state=graphics_bench.newest_state(config.get_console_states_dir(self.console), rom_path),
            cards=getattr(config, "vmu_cards", None),
            on_progress=lambda *args: GLib.idle_add(self._progress, *args),
            on_done=lambda *args: GLib.idle_add(self._done, *args),
        )
        self.win.graphics_bench = self
        logger.info("graphics test: started for %s", self.rom.get("name", rom_path))
        self.bench.start()
        return True

    def cancel(self):
        if self.bench is not None:
            self.bench.cancel()

    def _progress(self, index, total, value):
        self.progress = (index, total, value)
        self._on_progress(index, total, value)
        return False

    def _done(self, recommendation, error):
        self.bench = None
        self.progress = None
        if getattr(self.win, "graphics_bench", None) is self:
            self.win.graphics_bench = None
        self._on_done(recommendation, error)
        return False

    # -- applying the answer ------------------------------------------------------
    def apply_to_game(self, recommendation):
        store = self.win.config_manager.core_options
        store.set_for_rom(self.rom["path"], self.console, self.core, recommendation.key, recommendation.value)

    def apply_to_console(self, recommendation):
        """The console's value; this game gives its own back, so it follows."""
        store = self.win.config_manager.core_options
        store.set_for_console(self.console, self.core, recommendation.key, recommendation.value)
        store.set_for_rom(self.rom["path"], self.console, self.core, recommendation.key, None)

    def describe(self, recommendation):
        """``(headline, reason)`` of an answer, in the user's words."""
        t = self.win.t
        label = lambda value: core_options.value_label(value, self.option, t)  # noqa: E731
        headline = t("graphics.find.recommended", value=label(recommendation.value))
        values = {name: label(value) for name, value in recommendation.reason_values.items()}
        reason = t(recommendation.reason, **values)
        if recommendation.value != recommendation.current:
            reason = f"{reason} {t('graphics.find.now', value=label(recommendation.current))}"
        if not recommendation.from_state:
            reason = f"{reason} {t('graphics.find.from_start')}"
        return headline, reason


class GraphicsDialog(Adw.Dialog):
    """The Graphics settings of ``rom`` (a game's own) or of ``console``."""

    def __init__(self, win, rom=None, console=None, on_changed=None):
        super().__init__()
        self.win = win
        self.t = t = win.t
        self.rom = rom
        self.console = rom["console"] if rom is not None else console
        self.store = win.config_manager.core_options
        self._on_changed = on_changed or (lambda: None)
        self.rows = []
        self.controller = None
        self.recommendation = None
        self.set_title(t("graphics.title"))
        self.set_content_width(560)
        self.set_content_height(640)

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        subtitle = rom.get("name", "") if rom is not None else get_system_display_name(self.console)
        header.set_title_widget(Adw.WindowTitle.new(t("graphics.title"), subtitle))
        toolbar.add_top_bar(header)
        self.page = Adw.PreferencesPage()
        toolbar.set_content(self.page)
        self.set_child(toolbar)

        self.settings_group = Adw.PreferencesGroup()
        self.page.add(self.settings_group)
        self._build_core_hint()
        if rom is not None:
            self._build_find()
        self.connect("closed", lambda _d: self._on_closed())
        self.rebuild()

    # -- the settings ---------------------------------------------------------------
    def core(self):
        return game_core(self.win, self.rom) if self.rom is not None else console_core(self.win, self.console)

    def rebuild(self):
        """Every row again, for the core in effect now (outside any row's handler)."""
        for row in self.rows:
            self.settings_group.remove(row)
        self.rows = []
        core = self.core()
        options = core_options.graphics_options(core, self.console)
        console_name = get_system_display_name(self.console)
        scope = "graphics.scope.game" if self.rom is not None else "graphics.scope.console"
        self.settings_group.set_description(self.t(scope, console=console_name))
        self.settings_group.set_visible(bool(options))
        console_values = self.store.get_for_console(self.console, core)
        own = self.store.get_for_rom(self.rom["path"], self.console, core) if self.rom is not None else {}
        for option in options:
            self.rows.append(self._setting_row(option, core, console_values, own))
        self._sync_core_hint(core, bool(options))
        self._sync_find(core)

    def _setting_row(self, option, core, console_values, own):
        t = self.t
        row = Adw.ComboRow(title=t(option.label_key), subtitle=t(core_options.description_key(option)))
        row.set_subtitle_lines(2)
        labels = [core_options.value_label(value, option, t) for value in option.values]
        console_value = console_values.get(option.key, option.default)
        if self.rom is not None:
            console_label = core_options.value_label(console_value, option, t)
            labels.insert(0, t("details.console_default", value=console_label))
            selected = option.values.index(own[option.key]) + 1 if option.key in own else 0
        else:
            selected = option.values.index(console_value) if console_value in option.values else 0
        row.set_model(Gtk.StringList.new(labels))
        row.set_selected(selected)
        row.option = option
        row.core = core
        if self.rom is not None:
            reset = Gtk.Button.new_from_icon_name("edit-undo-symbolic")
            reset.add_css_class("flat")
            reset.set_valign(Gtk.Align.CENTER)
            reset.set_tooltip_text(t("details.reset"))
            reset.set_visible(option.key in own)
            reset.connect("clicked", lambda _b, r=row: r.set_selected(0))
            row.add_suffix(reset)
            row.reset_button = reset
        row.connect("notify::selected", self._on_selected)
        self.settings_group.add(row)
        return row

    def chosen(self, row):
        """The value a row's selection stands for; ``None`` for "Console default"."""
        index = row.get_selected()
        if self.rom is not None:
            index -= 1
        if 0 <= index < len(row.option.values):
            return row.option.values[index]
        return None

    def _on_selected(self, row, _pspec):
        # Never a rebuild from in here: set_model inside notify::selected
        # loops on GTK 4.22 (the core and shader rows' rule). The handler is
        # connected after the row's first selection, so building saves nothing.
        value = self.chosen(row)
        option = row.option
        if self.rom is None:
            if value is None or value == self.store.get_for_console(self.console, row.core).get(option.key, option.default):
                return
            self.store.set_for_console(self.console, row.core, option.key, value)
        else:
            if value == self.store.get_for_rom(self.rom["path"], self.console, row.core).get(option.key):
                return
            self.store.set_for_rom(self.rom["path"], self.console, row.core, option.key, value)
            row.reset_button.set_visible(value is not None)
        self._on_changed()

    # -- another core ---------------------------------------------------------------
    def _build_core_hint(self):
        self.core_group = Adw.PreferencesGroup()
        self.core_row = Adw.ActionRow()
        self.core_row.set_subtitle_lines(2)
        self.core_button = Gtk.Button(label=self.t("graphics.other_core.use"))
        self.core_button.set_valign(Gtk.Align.CENTER)
        self.core_button.connect("clicked", lambda _b: self.use_other_core())
        self.core_row.add_suffix(self.core_button)
        self.core_group.add(self.core_row)
        self.page.add(self.core_group)
        self.other = None

    def _sync_core_hint(self, core, has_settings):
        """Offered for a game only, when its core has nothing and another one has."""
        self.other = None
        if self.rom is not None and not has_settings:
            self.other = other_core(self.win, self.console, core)
        self.core_group.set_visible(self.other is not None)
        if self.other is None:
            return
        catalog = self.win.core_catalog
        self.core_row.set_title(self.t("graphics.other_core.title", core=catalog.display_name_for(self.other)))
        current = catalog.display_name_for(core) if core else self.t("context.core.none")
        self.core_row.set_subtitle(self.t("graphics.other_core.subtitle", current=current))

    def use_other_core(self):
        """This game's core becomes the other one (downloaded first when it must be)."""
        if self.other is None:
            return
        self.win.set_rom_core(self.rom, self.other, on_done=lambda _applied: self._core_changed())
        if not self.win.core_needs_download(self.other):
            self._core_changed()

    def _core_changed(self):
        self.rebuild()
        self._on_changed()

    # -- Find the best settings ----------------------------------------------------------
    def _build_find(self):
        t = self.t
        self.find_group = Adw.PreferencesGroup(
            title=t("graphics.find.title"), description=t("graphics.find.description")
        )
        self.find_button = Gtk.Button(label=t("graphics.find.button"))
        self.find_button.add_css_class("suggested-action")
        self.find_button.add_css_class("pill")
        self.find_button.set_valign(Gtk.Align.CENTER)
        self.find_button.connect("clicked", lambda _b: self.start_test())
        self.find_group.set_header_suffix(self.find_button)

        self.busy_row = Adw.ActionRow()
        self.busy_row.add_css_class("dim-label")
        self.find_group.add(self.busy_row)

        self.progress_row = Adw.ActionRow()
        self.progress_bar = Gtk.ProgressBar()
        self.progress_bar.set_valign(Gtk.Align.CENTER)
        self.progress_bar.set_hexpand(True)
        self.progress_row.add_suffix(self.progress_bar)
        self.stop_button = Gtk.Button(label=t("graphics.find.cancel"))
        self.stop_button.set_valign(Gtk.Align.CENTER)
        self.stop_button.connect("clicked", lambda _b: self.cancel_test())
        self.progress_row.add_suffix(self.stop_button)
        self.find_group.add(self.progress_row)

        self.result_row = Adw.ActionRow()
        self.result_row.set_subtitle_lines(4)
        self.find_group.add(self.result_row)
        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        buttons.set_halign(Gtk.Align.END)
        buttons.set_margin_top(12)
        self.apply_game_button = Gtk.Button(label=t("graphics.find.apply_game"))
        self.apply_game_button.add_css_class("suggested-action")
        self.apply_game_button.connect("clicked", lambda _b: self.apply(console=False))
        self.apply_console_button = Gtk.Button(
            label=t("graphics.find.apply_console", console=get_system_display_name(self.console))
        )
        self.apply_console_button.connect("clicked", lambda _b: self.apply(console=True))
        self.dismiss_button = Gtk.Button(label=t("graphics.find.cancel"))
        self.dismiss_button.add_css_class("flat")
        self.dismiss_button.connect("clicked", lambda _b: self.dismiss())
        for button in (self.dismiss_button, self.apply_console_button, self.apply_game_button):
            buttons.append(button)
        self.result_buttons = buttons
        self.find_group.add(buttons)
        self.page.add(self.find_group)

    def _sync_find(self, core):
        if self.rom is None:
            return
        has_resolution = core_options.resolution_option(core, self.console) is not None
        self.find_group.set_visible(has_resolution)
        running = self.controller is not None and self.controller.bench is not None
        reason = None
        if has_resolution and not running:
            reason = BenchController(self.win, self.rom).available()
        self.find_button.set_sensitive(has_resolution and reason is None and not running)
        self.busy_row.set_visible(reason is not None)
        if reason is not None:
            self.busy_row.set_title(self.t(reason))
        self.progress_row.set_visible(running)
        showing = self.recommendation is not None and not running
        self.result_row.set_visible(showing)
        self.result_buttons.set_visible(showing)

    def start_test(self):
        self.recommendation = None
        self.controller = BenchController(self.win, self.rom, on_progress=self._on_progress, on_done=self._on_done)
        if not self.controller.start(screen_width(self)):
            self.controller = None
            self._sync_find(self.core())
            return False
        self.progress_bar.set_fraction(0.0)
        self.progress_row.set_title(self.t("graphics.find.starting"))
        self._sync_find(self.core())
        return True

    def cancel_test(self):
        if self.controller is not None:
            self.controller.cancel()

    def _on_progress(self, index, total, value):
        label = core_options.value_label(value, self.controller.option, self.t)
        self.progress_row.set_title(self.t("graphics.find.testing", value=label, index=index + 1, total=total))
        self.progress_bar.set_fraction(index / total if total else 0.0)

    def _on_done(self, recommendation, error):
        controller = self.controller
        self.recommendation = recommendation
        if recommendation is not None:
            headline, reason = controller.describe(recommendation)
            self.result_row.set_title(headline)
            self.result_row.set_subtitle(reason)
        elif error is not None:
            self.win._toast(self.t(error), timeout=6)
        else:
            self.win._toast(self.t("graphics.find.cancelled"), timeout=4)
        self._sync_find(self.core())

    def apply(self, console):
        if self.recommendation is None or self.controller is None:
            return
        if console:
            self.controller.apply_to_console(self.recommendation)
            message = self.t("graphics.find.applied_console", console=get_system_display_name(self.console))
        else:
            self.controller.apply_to_game(self.recommendation)
            message = self.t("graphics.find.applied_game")
        self.recommendation = None
        self.win._toast(message, timeout=4)
        self.rebuild()
        self._on_changed()

    def dismiss(self):
        """Cancel: the answer goes, nothing saved."""
        self.recommendation = None
        self._sync_find(self.core())

    def _on_closed(self):
        # Closing the dialog stops a test still running: nothing is left behind.
        self.cancel_test()
