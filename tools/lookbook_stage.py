"""The stage the lookbook gallery renders on (issue 1246).

One throwaway home with the fictional demo library, one registered
application, and per scene a fresh ``OpenEmuxWindow`` built the way
``tests/window_harness.py`` builds it: no gamepad navigator thread, no startup
scan, no core repair, no cores offer, no RetroArch asset fetch, no update
check. A scene gets a :class:`Context` to put the window in its state; the
stage then lets the idle loop settle and captures the window's region of the
display (popovers and menus included) into a lossless WebP.

Imported by ``tools/lookbook_gallery.py`` after it has pointed ``DISPLAY`` at
the devbox's own X server.
"""

import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[1]

#: A fixed "now" for everything the demo data dates (last played, added...),
#: so the relative dates in the pictures do not change from one day to the next.
FIXED_NOW = 1796000000.0  # 2026-11-30 00:53 UTC


class Context:
    """What a scene gets: the window, the actions, and ways to wait."""

    def __init__(self, stage, win):
        self.stage = stage
        self.win = win
        from openemux.ui.agent_actions import AgentActions

        self.actions = AgentActions(win)
        #: The widget to capture instead of the whole window (a scene may set it).
        self.subject = None
        #: Another top-level window to capture instead (shortcuts, first boot).
        self.capture_window = None
        #: Extra seconds to wait before the capture (covers drawn on a thread...).
        self.settle = 0.0
        self.cleanups = []

    def pump(self, seconds=0.0):
        self.stage.pump(seconds)

    def game(self, console, index=0):
        """A demo game, by console and position in its playlist."""
        return self.win.playlist_manager.load_playlist(console)[index]

    def show(self, scope, **layout):
        self.actions.tool_show_scope({"scope": scope})
        if layout:
            self.actions.tool_set_layout(dict(layout))
        self.pump(0.3)

    def grid(self, scope):
        """The scope's grid, once a card is laid out."""
        grid = self.win.pages.grid_for(scope)
        for _ in range(100):
            entries = grid.entries()
            if entries and grid.card_for(entries[0]) is not None:
                break
            self.pump(0.05)
        return grid

    def card(self, scope, index=0):
        grid = self.grid(scope)
        return grid.card_for(grid.entries()[index])

    def dialog_cleanup(self):
        """Close whatever dialog the scene opened, without its response."""
        def close():
            dialog = self.win.get_visible_dialog()
            while dialog is not None:
                dialog.force_close()
                self.pump(0.05)
                dialog = self.win.get_visible_dialog()
        self.cleanups.append(close)

    def big_picture(self):
        """Big Picture on, with no slide between pages; returns the shell."""
        if not self.win.big_picture:
            # The "Big Picture on" toast would sit over every picture.
            self.win._toast_sink = []
            try:
                self.win.toggle_big_picture()
            finally:
                self.win._toast_sink = None
        shell = self.win.big_picture_shell
        shell.nav.set_animate_transitions(False)
        self.pump(0.5)
        return shell

    def keynav(self, widget=None):
        """The keyboard focus ring on, on ``widget`` (or wherever focus is)."""
        self.win.set_focus_visible(True)
        self.win.add_css_class("keynav-active")
        if widget is not None:
            widget.grab_focus()
        self.pump(0.2)

    def patch(self, *args, **kwargs):
        """``mock.patch(...)`` for this scene only."""
        patcher = mock.patch(*args, **kwargs)
        mocked = patcher.start()
        self.cleanups.append(patcher.stop)
        return mocked

    def patch_object(self, target, name, **kwargs):
        patcher = mock.patch.object(target, name, **kwargs)
        mocked = patcher.start()
        self.cleanups.append(patcher.stop)
        return mocked

    def keyboard_hints(self):
        """Hint bars back to keyboard glyphs after pad actions."""
        self.win.navigation._set_source("keyboard")
        self.win.navigation.refresh_hints(force=True)
        self.pump(0.2)

    def pad(self, *actions):
        for action in actions:
            self.win.navigation.on_gamepad_action(action)
            self.pump(0.15)

    def hover(self, widget):
        from gi.repository import Gtk

        widget.set_state_flags(Gtk.StateFlags.PRELIGHT, False)
        self.pump(0.1)


class Stage:
    def __init__(self):
        self.root = Path(tempfile.mkdtemp(prefix="lookbook-home-", dir=os.environ.get("LOOKBOOK_TMP")))
        os.environ["HOME"] = str(self.root)
        os.environ["XDG_CONFIG_HOME"] = str(self.root / ".config")
        os.environ["XDG_DATA_HOME"] = str(self.root / ".local" / "share")
        os.environ["XDG_CACHE_HOME"] = str(self.root / ".cache")
        os.environ["XDG_STATE_HOME"] = str(self.root / ".local" / "state")
        self._patches = []
        self._seed()
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        gi.require_version("GdkX11", "4.0")
        from gi.repository import Adw, Gio, Gtk

        Adw.init()
        # As the app does at start-up: OpenEmux's own icons (the tip bar's
        # bulb, the trophy) are in no icon theme of the box.
        from openemux.ui.icons import register_bundled_icons

        register_bundled_icons()
        settings = Gtk.Settings.get_default()
        settings.set_property("gtk-enable-animations", False)
        settings.set_property("gtk-cursor-blink", False)
        self.app = Adw.Application(application_id="io.github.openemux.Lookbook",
                                   flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.app.register()
        self.app.config_manager = self.config
        self._hold_back()

    # -- the throwaway home ------------------------------------------------
    def _seed(self):
        sys.path.insert(0, str(REPO / "src"))
        sys.path.insert(0, str(REPO / "tools"))
        import demo_library
        from openemux.core.config import ConfigManager
        from openemux.core.playlist_manager import PlaylistManager
        from openemux.core.scanner import RomScanner

        self.roms = self.root / "Games" / "roms"
        demo_library.write(self.roms)
        config = ConfigManager()
        config.config["roms_path"] = str(self.roms)
        config.finish_bootstrap_success()
        config.config["locale"] = "en"
        config.config["locale_selected_by_user"] = True
        config.set_show_welcome_on_startup(False)
        config.config.setdefault("updates", {})["check_on_startup"] = False
        config.save_config()
        demo_library.configure(self.roms, config)
        PlaylistManager(config, RomScanner(config.get_roms_path())).scan_and_rebuild_all_playlists()
        self.config = config
        self._pristine = self.root.parent / (self.root.name + "-pristine")
        shutil.copytree(self.root / ".openemux", self._pristine, symlinks=True)

    def _reset_config(self):
        """Every scene starts from the seeded config, whatever the last one changed."""
        from openemux.core.config import ConfigManager

        target = self.root / ".openemux"
        shutil.rmtree(target, ignore_errors=True)
        shutil.copytree(self._pristine, target, symlinks=True)
        self.config = ConfigManager()
        self.app.config_manager = self.config

    def _hold_back(self):
        from openemux.ui import window as window_module
        from openemux.ui.core_offers_ui import CoreOffers
        from openemux.ui.window import OpenEmuxWindow

        for patch in (
            mock.patch.object(window_module, "make_navigator", lambda **kwargs: mock.Mock()),
            # The throwaway home has no cores, so the start-up offer would put
            # "no core" banners on every scene; the cores-banner scenes set it.
            mock.patch.object(CoreOffers, "start", return_value=False),
            mock.patch.object(OpenEmuxWindow, "_start_startup_scan"),
            mock.patch.object(OpenEmuxWindow, "_start_core_repair", return_value=False),
            mock.patch("openemux.ui.window.menu_assets_owed", return_value=False),
            # Nor PPSSPP's system files (issue 1359): a download and its banner.
            mock.patch("openemux.ui.window.owed_packs", return_value=[]),
            mock.patch("time.time", return_value=FIXED_NOW),
        ):
            patch.start()
            self._patches.append(patch)

    # -- the loop -----------------------------------------------------------
    def pump(self, seconds=0.0):
        from gi.repository import GLib

        context = GLib.MainContext.default()
        deadline = time.monotonic() + seconds
        while True:
            while context.pending():
                context.iteration(False)
            if time.monotonic() >= deadline:
                break
            time.sleep(0.02)
        while context.pending():
            context.iteration(False)

    # -- one scene ----------------------------------------------------------
    def render(self, scene, theme, target):
        from openemux.ui import theming
        from openemux.ui.window import OpenEmuxWindow

        self._reset_config()
        # The tip bar picks its tip at random: the same tip in every picture.
        random.seed(1246)
        # The pointer off the window, or it hovers whatever is under it (a
        # card's tooltip in the middle of the grid).
        subprocess.run(["xdotool", "mousemove", "--sync", "4000", "4000"], capture_output=True)
        self.config.set_theme(theme)
        for key, value in scene.config.items():
            self.config.config[key] = value
        self.config.save_config()
        win = OpenEmuxWindow(self.app)
        win.unmaximize()
        win.set_default_size(*scene.size)
        theming.apply_settings(self.config)
        ctx = Context(self, win)
        fullscreen = mock.patch.object(win, "fullscreen")
        unfullscreen = mock.patch.object(win, "unfullscreen")
        fullscreen.start()
        unfullscreen.start()
        try:
            win.present()
            self.pump(1.0)
            scene.setup(ctx)
            self.pump(0.6 + scene.settle + ctx.settle)
            self.capture(ctx.capture_window or win, ctx.subject, target, scene.crop)
        finally:
            for cleanup in reversed(ctx.cleanups):
                try:
                    cleanup()
                except Exception:  # noqa: BLE001 - a failed cleanup must not stop the run
                    pass
            fullscreen.stop()
            unfullscreen.stop()
            win.emit("close-request")
            win.destroy()
            self.pump(0.2)

    def capture(self, win, subject, target, crop=None):
        """The window's region of the screen (popovers included), as lossless WebP."""
        import gi

        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import GdkPixbuf, GdkX11  # noqa: F401 - GdkX11 types the surface

        xid = win.get_surface().get_xid()
        x, y, width, height = self._geometry(xid)
        if subject is not None:
            ok, bounds = subject.compute_bounds(win)
            if ok:
                x += int(bounds.get_x())
                y += int(bounds.get_y())
                width = int(bounds.get_width())
                height = int(bounds.get_height())
        if crop is not None:
            cx, cy, cw, ch = crop
            x, y, width, height = x + cx, y + cy, cw, ch
        _, _, root_width, root_height = self._geometry("root")
        if x < 0 or y < 0 or x + width > root_width or y + height > root_height:
            raise RuntimeError(f"{width}x{height}+{x}+{y} is not all on the {root_width}x{root_height} "
                               "screen: give the scene a size that fits the devbox display")
        target.parent.mkdir(parents=True, exist_ok=True)
        png = target.with_suffix(".capture.png")
        subprocess.run(["import", "-window", "root", "-crop", f"{width}x{height}+{x}+{y}",
                        "+repage", f"PNG24:{png}"], check=True, capture_output=True)
        pixbuf = GdkPixbuf.Pixbuf.new_from_file(str(png))
        png.unlink()
        if target.exists():
            target.unlink()
        pixbuf.savev(str(target), "webp", ["lossless"], ["1"])

    @staticmethod
    def _geometry(xid):
        which = ["-root"] if xid == "root" else ["-id", str(xid)]
        out = subprocess.run(["xwininfo", *which], check=True, capture_output=True,
                             text=True).stdout
        values = {}
        for line in out.splitlines():
            key, _, value = line.strip().partition(":")
            values[key] = value.strip()
        return (int(values["Absolute upper-left X"]), int(values["Absolute upper-left Y"]),
                int(values["Width"]), int(values["Height"]))

    def close(self):
        for patch in reversed(self._patches):
            patch.stop()
        shutil.rmtree(self.root, ignore_errors=True)
        shutil.rmtree(self._pristine, ignore_errors=True)
