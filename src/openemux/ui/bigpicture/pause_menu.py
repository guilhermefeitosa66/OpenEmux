"""Big Picture's in-game pause menu: a side sheet over the paused game (issues 957, 1536).

The game is a RetroArch window of its own, full screen. The pause gesture
(Guide by default; Settings › Controllers offers the others) reaches
OpenEmux through the navigator, which keeps watching the pad during a game
for that one gesture. The game is paused over the command channel and this
window comes up over it, full screen, the pad steering it again:

* behind, the game's picture blurred and dimmed: the newest save state's
  screenshot, else the cover (``recent.latest_picture``); none, the dark;
* at the top left, a note naming the gesture: "Guide opened the menu · the
  game is paused";
* on the right, a full-height sheet: the game's thumbnail, its title,
  "Paused · <console>", a HARDCORE tag when RetroAchievements hardcore is on,
  "Playing for 12 min · Snes9x"; then one row per verb, scrolling on a short
  screen: Continue (the accent), Save and Load (with the slot and whether it
  holds a state), the slot slider, See all (every saved state; A loads one),
  Screenshot, Fast forward and Slow motion (off in hardcore), Audio, Starting
  point, Graphics, Restart (which asks first), RetroArch's own menu and Quit,
  last and in red; and the pad's hints at its foot.

Skins, the skin editor and the touch controls are phone things and stay on
the phone. If the window cannot get in front of the game (a compositor that
refuses to raise it), the game is unpaused and RetroArch's own menu opens
instead, so the pad is never left with nothing to steer.
"""

import logging

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GdkPixbuf, GLib, Gtk, Pango

from pathlib import Path

from openemux.core import core_options, cover_cache, pause_trigger, save_states
from openemux.core.pause_session import MAX_SLOT, MIN_SLOT, PauseSession
from openemux.core.systems import get_system_display_name
from openemux.ui.bigpicture import theme
from openemux.ui.bigpicture.details import shown_title, stamp
from openemux.ui.bigpicture.recent import latest_picture
from openemux.ui.bigpicture.splash import core_label
from openemux.ui.bigpicture.widgets import ROW_ACTION, ROW_CHOICE, HintBar, Row, once

logger = logging.getLogger(__name__)

#: How long the window has to become the active one before the fallback.
ACTIVATION_TIMEOUT_MS = 2000
#: How long after Save the slot is read again: RetroArch writes the file
#: after the command, on its own frame.
SAVE_SETTLE_MS = 600
#: Where the gesture's key goes in the note's sentence.
GESTURE_MARK = "\u0000"
#: The picture's decode size: the backdrop is blurred, so a small one does.
PICTURE_SIZE = 640


def square(pixbuf, size):
    """The middle square of ``pixbuf``, ``size`` px a side: the thumbnail's crop."""
    width, height = pixbuf.get_width(), pixbuf.get_height()
    side = min(width, height)
    middle = pixbuf.new_subpixbuf((width - side) // 2, (height - side) // 2, side, side)
    return middle.scale_simple(size, size, GdkPixbuf.InterpType.BILINEAR)


def gesture_glyph(mode, g):
    """The pad's gesture for ``mode`` in the pad's own labels, or ``None`` when off."""
    if mode == pause_trigger.HOLD_START:
        return f"{g['start']}⏳"
    if mode == pause_trigger.START_SELECT:
        return f"{g['start']} + {g['menu']}"
    if mode == pause_trigger.L3_R3:
        return "L3 + R3"
    if mode == pause_trigger.OFF:
        return None
    return g["guide"]


class SlotScale(Gtk.Scale):
    """The slot slider; Left and Right step it (the navigator's number-row hook)."""

    def __init__(self, on_change):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL)
        self.set_range(MIN_SLOT, MAX_SLOT)
        self.set_increments(1, 1)
        self.set_digits(0)
        self.set_round_digits(0)
        self.set_draw_value(False)
        self.set_hexpand(True)
        for slot in range(MIN_SLOT, MAX_SLOT + 1):
            self.add_mark(slot, Gtk.PositionType.BOTTOM, None)
        self._on_change = on_change
        self.connect("value-changed", lambda _s: self._on_change(int(round(self.get_value()))))

    def step(self, delta):
        value = int(round(self.get_value())) + int(delta)
        if value < MIN_SLOT or value > MAX_SLOT:
            return True
        self.set_value(value)
        return True


def without_chevron(row):
    """A verb that acts at once: no › at its end (only a row that opens a page keeps one)."""
    child = row.get_child().get_last_child()
    if child is not None and child.has_css_class("bp-row-chevron"):
        child.set_visible(False)
    return row


def _scrolled(child):
    """A page of the sheet: scrolls up and down when the screen is short."""
    scrolled = Gtk.ScrolledWindow()
    scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    scrolled.set_vexpand(True)
    scrolled.set_child(child)
    return scrolled


class PauseMenuWindow(Adw.Window):
    """The menu over the paused game. One per main window, reused."""

    def __init__(self, win):
        super().__init__()
        self.win = win
        t = self.t = win.t
        self.rom = None
        self.session = None
        self._process = None
        #: The game process the Graphics page changed something in (issue 1530).
        self._graphics_changed = None
        self._watchdog = 0
        #: Bumped on every open: a picture that loads late lands only on its own game.
        self._picture_job = 0
        self.add_css_class("big-picture")
        self.add_css_class("bp-pause-window")
        self.set_title(t("big_picture.pause.title"))
        self.set_decorated(False)
        self.connect("close-request", self._on_close_request)
        # The window's own keys: the main window's handler never sees them,
        # and the keyboard hints promise Esc as B.
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        self.add_controller(keys)
        # "Slot" shows in the hints only while Save, Load or the slider has the focus.
        self.connect("notify::focus-widget", self._on_focus_moved)

        overlay = Gtk.Overlay()
        self.set_content(overlay)
        # Behind: the game's picture, blurred and dimmed by the stylesheet.
        self.backdrop = Gtk.Picture()
        self.backdrop.add_css_class("bp-pause-backdrop")
        self.backdrop.set_content_fit(Gtk.ContentFit.COVER)
        self.backdrop.set_can_shrink(True)
        self.backdrop.set_hexpand(True)
        self.backdrop.set_vexpand(True)
        overlay.set_child(self.backdrop)

        # Top left: which gesture opened the menu.
        self.gesture_note = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self.gesture_note.add_css_class("bp-pause-note")
        self.gesture_note.set_halign(Gtk.Align.START)
        self.gesture_note.set_valign(Gtk.Align.START)
        # The sentence around the key, split where the locale puts {gesture}.
        self.gesture_before = Gtk.Label(xalign=0.0)
        self.gesture_before.set_valign(Gtk.Align.CENTER)
        self.gesture_note.append(self.gesture_before)
        self.gesture_key = Gtk.Label()
        self.gesture_key.add_css_class("bp-key")
        self.gesture_key.set_valign(Gtk.Align.CENTER)
        self.gesture_note.append(self.gesture_key)
        self.gesture_label = Gtk.Label(xalign=0.0)
        self.gesture_label.set_valign(Gtk.Align.CENTER)
        self.gesture_note.append(self.gesture_label)
        overlay.add_overlay(self.gesture_note)

        # Right: the sheet, full height.
        sheet = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        sheet.add_css_class("bp-pause-sheet")
        sheet.set_halign(Gtk.Align.END)
        sheet.set_valign(Gtk.Align.FILL)
        self.sheet = sheet
        overlay.add_overlay(sheet)

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        header.add_css_class("bp-pause-header")
        self.thumbnail = Gtk.Image()
        self.thumbnail.add_css_class("bp-pause-thumb")
        self.thumbnail.set_overflow(Gtk.Overflow.HIDDEN)
        self.thumbnail.set_valign(Gtk.Align.CENTER)
        header.append(self.thumbnail)
        titles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        titles.set_hexpand(True)
        titles.set_valign(Gtk.Align.CENTER)
        self.title_label = Gtk.Label(xalign=0.0)
        self.title_label.add_css_class("bp-pause-title")
        self.title_label.set_ellipsize(Pango.EllipsizeMode.END)
        titles.append(self.title_label)
        status_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.status_label = Gtk.Label(xalign=0.0)
        self.status_label.add_css_class("bp-pane-meta")
        self.status_label.set_ellipsize(Pango.EllipsizeMode.END)
        status_row.append(self.status_label)
        self.hardcore_tag = Gtk.Label(label=t("big_picture.pause.hardcore"))
        self.hardcore_tag.add_css_class("bp-tag")
        self.hardcore_tag.add_css_class("bp-tag-accent")
        self.hardcore_tag.set_valign(Gtk.Align.CENTER)
        status_row.append(self.hardcore_tag)
        # A two-player session cannot be paused (issue 1075).
        self.netplay_tag = Gtk.Label(label=t("netplay.pause_off"))
        self.netplay_tag.add_css_class("bp-tag")
        self.netplay_tag.set_valign(Gtk.Align.CENTER)
        status_row.append(self.netplay_tag)
        titles.append(status_row)
        self.meta_label = Gtk.Label(xalign=0.0)
        self.meta_label.add_css_class("bp-pane-meta")
        self.meta_label.set_ellipsize(Pango.EllipsizeMode.END)
        titles.append(self.meta_label)
        header.append(titles)
        sheet.append(header)

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_vexpand(True)
        sheet.append(self.stack)

        rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        rows.add_css_class("bp-pause-rows")
        self.rows_box = rows
        self.continue_row = Row(t("big_picture.pause.continue"), icon_name="media-playback-start-symbolic",
                                on_activate=self.resume, primary=True)
        self.save_row = Row(t("big_picture.pause.save"), icon_name="media-floppy-symbolic",
                            on_activate=self._on_save)
        self.load_row = Row(t("big_picture.pause.load"), icon_name="document-open-symbolic",
                            on_activate=self._on_load)
        slots = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        slots.add_css_class("bp-pause-slot")
        self.slot_label = Gtk.Label(xalign=0.0)
        self.slot_label.add_css_class("bp-row-title")
        self.slot_label.set_width_chars(8)
        slots.append(self.slot_label)
        self.slot_scale = SlotScale(self._on_slot_changed)
        slots.append(self.slot_scale)
        self.see_all_row = Row(t("big_picture.pause.see_all"), icon_name="view-list-symbolic",
                               on_activate=self.show_states)
        self.shot_row = Row(t("big_picture.pause.screenshot"), icon_name="camera-photo-symbolic",
                            on_activate=self._on_screenshot)
        self.fast_row = Row(t("big_picture.pause.fast_forward"), icon_name="media-seek-forward-symbolic",
                            on_activate=self._on_fast_forward)
        self.slow_row = Row(t("big_picture.pause.slow_motion"), icon_name="media-seek-backward-symbolic",
                            on_activate=self._on_slow_motion)
        self.audio_row = Row(t("big_picture.pause.audio"), icon_name="audio-volume-high-symbolic",
                             on_activate=self._on_mute)
        # The moment on screen, pinned under the game with a name (issue 1215).
        self.point_row = Row(t("big_picture.pause.starting_point"), icon_name="starred-symbolic",
                             on_activate=self._on_starting_point)
        # The game's Graphics settings, tried on screen (issue 1530).
        self.graphics_row = Row(t("graphics.title"), icon_name="video-display-symbolic",
                                on_activate=self.show_graphics)
        self.restart_row = Row(t("big_picture.pause.restart"), icon_name="view-refresh-symbolic",
                               on_activate=self._ask_restart)
        self.menu_row = Row(t("big_picture.pause.retroarch_menu"), icon_name="open-menu-symbolic",
                            on_activate=self._on_retroarch_menu)
        self.quit_row = Row(t("big_picture.pause.quit"), icon_name="system-shutdown-symbolic",
                            on_activate=self._ask_quit, destructive=True)
        for row in (self.continue_row, self.save_row, self.load_row, self.shot_row, self.fast_row,
                    self.slow_row, self.audio_row, self.point_row, self.restart_row, self.menu_row,
                    self.quit_row):
            without_chevron(row)
        for child in (self.continue_row, self.save_row, self.load_row, slots, self.see_all_row,
                      self.shot_row, self.fast_row, self.slow_row, self.audio_row, self.point_row,
                      self.graphics_row, self.restart_row, self.menu_row, self.quit_row):
            rows.append(child)
        self.stack.add_named(_scrolled(rows), "main")

        states_page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        states_page.add_css_class("bp-pause-rows")
        heading = Gtk.Label(label=t("big_picture.pause.states"), xalign=0.0)
        heading.add_css_class("bp-section-title")
        states_page.append(heading)
        self.states_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.states_box.add_css_class("bp-pause-rows")
        states_page.append(self.states_box)
        self.states_empty = Gtk.Label(label=t("big_picture.pane.states.empty"), xalign=0.0)
        self.states_empty.add_css_class("bp-pane-meta")
        self.states_empty.set_wrap(True)
        states_page.append(self.states_empty)
        self.state_rows = []
        self.stack.add_named(_scrolled(states_page), "states")

        graphics_page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        graphics_page.add_css_class("bp-pause-rows")
        heading = Gtk.Label(label=t("graphics.title"), xalign=0.0)
        heading.add_css_class("bp-section-title")
        graphics_page.append(heading)
        lead = Gtk.Label(label=t("graphics.pause.lead"), xalign=0.0)
        lead.add_css_class("bp-pane-meta")
        lead.set_wrap(True)
        graphics_page.append(lead)
        self.graphics_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.graphics_box.add_css_class("bp-pause-rows")
        graphics_page.append(self.graphics_box)
        self.graphics_rows = {}
        self.graphics_restart_row = Row(
            t("graphics.pause.restart"), t("graphics.pause.restart.subtitle"), kind=ROW_ACTION,
            on_activate=self._restart_for_graphics,
        )
        self.graphics_restart_row.set_visible(False)
        graphics_page.append(self.graphics_restart_row)
        self.stack.add_named(_scrolled(graphics_page), "graphics")

        # What the last verb did ("Saved to slot 1"), under the list.
        self.note_label = Gtk.Label(xalign=0.0)
        self.note_label.add_css_class("bp-pane-meta")
        self.note_label.set_wrap(True)
        sheet.append(self.note_label)
        # The pad's hints at the sheet's foot: the shell's bar is behind the
        # game, so the window carries one of its own.
        self.hint_bar = HintBar()
        self.hint_bar.add_css_class("bp-pause-hints")
        self.hint_bar.clock.set_visible(False)
        sheet.append(self.hint_bar)

    # -- opening and closing -------------------------------------------------------
    def session_for(self, rom):
        """This game's session: the same one while the same process runs."""
        runtime = self.win.runtime_manager
        process = runtime.active_process
        if self.session is None or process is not self._process:
            achievements = self.win.config_manager.achievements
            hardcore = bool(
                achievements.is_signed_in() and achievements.get_enabled() and achievements.get_hardcore()
            )
            session_side = getattr(runtime, "active_netplay", None)
            self.session = PauseSession(
                runtime.send_command, hardcore=hardcore,
                netplay_role=session_side.role if session_side is not None else None,
            )
            launched = getattr(runtime, "_launched_at", None)
            if launched is not None:
                self.session.started_at = launched
            self._process = process
        return self.session

    def open(self, rom):
        """The gesture happened: pause the game, come up over it."""
        self.rom = rom
        session = self.session_for(rom)
        if not session.pause():
            # The game never got the command: a menu over it would leave it
            # running with nothing reading the pad.
            logger.warning("pause menu: the game did not take the pause command")
            return False
        self.win.pause_menu_open = True
        self.stack.set_visible_child_name("main")
        self.note_label.set_label("")
        self._sync()
        self._sync_gesture()
        self._load_picture()
        self.slot_scale.set_value(session.slot)
        self.present()
        self.fullscreen()
        GLib.idle_add(once(self.continue_row.grab_focus))
        self._arm_watchdog()
        self.win.navigation.refresh_hints(force=True)
        logger.info("pause menu: open for %s", rom.get("name", ""))
        return True

    def _arm_watchdog(self):
        if self._watchdog:
            GLib.source_remove(self._watchdog)
        self._watchdog = GLib.timeout_add(ACTIVATION_TIMEOUT_MS, self._on_watchdog)

    def _on_watchdog(self):
        """Not in front after the timeout: RetroArch's own menu, so the pad has something."""
        self._watchdog = 0
        if self.win.pause_menu_open and not self.is_active():
            logger.warning("pause menu: the window did not come to the front; RetroArch's menu instead")
            self.close_menu()
            if self.session is not None:
                self.session.retroarch_menu()
        return GLib.SOURCE_REMOVE

    def close_menu(self):
        """Hide, without touching the game (it ended, or a fallback runs)."""
        if self._watchdog:
            GLib.source_remove(self._watchdog)
            self._watchdog = 0
        self.win.pause_menu_open = False
        self.set_visible(False)
        self.win.navigation.refresh_hints(force=True)

    def resume(self):
        """Continue: unpause and give the screen back to the game."""
        if self.session is not None:
            self.session.resume()
        self.close_menu()
        return True

    def _on_close_request(self, *_args):
        # Alt+F4 or the compositor: the same as Continue, the window kept.
        self.resume()
        return True

    def _on_key(self, _controller, keyval, _keycode, _state):
        """Escape is B, as on every other Big Picture page."""
        if keyval != Gdk.KEY_Escape:
            return False
        return self.handle_back()

    # -- the pad -------------------------------------------------------------------------
    def handle_back(self):
        """B: out of "See all", else back to the game."""
        if self.stack.get_visible_child_name() == "states":
            self.stack.set_visible_child_name("main")
            GLib.idle_add(once(self.see_all_row.grab_focus))
            return True
        if self.stack.get_visible_child_name() == "graphics":
            self.stack.set_visible_child_name("main")
            GLib.idle_add(once(self.graphics_row.grab_focus))
            return True
        return self.resume()

    def step_slot(self, delta):
        return self.slot_scale.step(delta)

    def _slot_focused(self):
        """Save, Load or the slider has the focus: the shoulders' slot is worth saying."""
        return self.get_focus() in (self.save_row, self.load_row, self.slot_scale)

    def hints(self, g, t):
        pairs = [
            (g["confirm"], t("big_picture.hints.select")),
            (g["back"], t("big_picture.pause.continue")),
            (g["guide"], t("big_picture.pause.continue")),
        ]
        if self.stack.get_visible_child_name() != "main":
            pairs[1] = (g["back"], t("hints.back"))
        if self._slot_focused():
            pairs.append((g["consoles"], t("big_picture.pause.slot_hint")))
        return pairs

    def set_hints(self, pairs, confirm_glyph=None):
        """The pairs the navigator worked out, on the sheet's own bar."""
        self.hint_bar.set_hints(pairs, confirm_glyph=confirm_glyph)

    def _on_focus_moved(self, *_args):
        if self.win.pause_menu_open:
            self.win.navigation.refresh_hints(force=True)

    # -- what it shows --------------------------------------------------------------------
    def _states(self):
        rom = self.rom or {}
        states_dir = self.win.config_manager.get_console_states_dir(rom.get("console", ""))
        return save_states.list_states(states_dir, rom.get("path", ""))

    def _core_label(self):
        return core_label(self.win, self.rom or {})

    def _sync_gesture(self):
        """The note at the top left: the gesture of Settings › Controllers, in the pad's labels."""
        mode = self.win.config_manager.get_big_picture_settings()["pause_trigger"]
        glyph = gesture_glyph(mode, self.win.navigation.glyphs())
        self.gesture_key.set_visible(glyph is not None)
        self.gesture_key.set_label(glyph or "")
        if glyph is None:
            before, after = "", self.t("big_picture.pause.note_off")
        else:
            before, _mark, after = self.t("big_picture.pause.note", gesture=GESTURE_MARK).partition(GESTURE_MARK)
        self.gesture_before.set_label(before.strip())
        self.gesture_before.set_visible(bool(before.strip()))
        self.gesture_label.set_label(after.strip())

    def _load_picture(self):
        """The game's newest state screenshot, else its cover: the backdrop and the thumbnail."""
        self._picture_job += 1
        job = self._picture_job
        self.backdrop.set_paintable(None)
        self.thumbnail.set_from_paintable(None)
        self.thumbnail.set_visible(False)
        shell = getattr(self.win, "big_picture_shell", None)
        size = theme.px("pause_thumb", shell.scale() if shell is not None else 1.0)
        self.thumbnail.set_pixel_size(size)
        win, rom = self.win, dict(self.rom or {})

        def _worker():
            path = latest_picture(win, rom)
            pixbuf = cover_cache.load_cover(str(path), PICTURE_SIZE, PICTURE_SIZE) if path else None
            GLib.idle_add(self._apply_picture, job, pixbuf, size)

        cover_cache.submit(_worker)

    def _apply_picture(self, job, pixbuf, size):
        if job != self._picture_job or pixbuf is None:
            return GLib.SOURCE_REMOVE
        from openemux.ui.rom_card import texture_for

        self.backdrop.set_paintable(texture_for(pixbuf))
        self.thumbnail.set_from_paintable(Gdk.Texture.new_for_pixbuf(square(pixbuf, size * 2)))
        self.thumbnail.set_visible(True)
        return GLib.SOURCE_REMOVE

    def _sync(self):
        t, session = self.t, self.session
        rom = self.rom or {}
        self.title_label.set_label(shown_title(self.win, self.rom) if self.rom else "")
        console = rom.get("console")
        self.status_label.set_label(
            t("big_picture.pause.paused_on", console=get_system_display_name(console)) if console else ""
        )
        minutes = session.played_minutes()
        parts = [t("big_picture.pause.playing_for", minutes=minutes), self._core_label()]
        self.meta_label.set_label(" · ".join(part for part in parts if part))
        self.hardcore_tag.set_visible(session.hardcore)
        self.netplay_tag.set_visible(not session.pause_allowed)
        self.fast_row.set_sensitive(session.speed_allowed)
        self.menu_row.set_sensitive(session.menu_allowed)
        self.slow_row.set_sensitive(session.speed_allowed)
        # Hardcore refuses states; a session's other player would be thrown out.
        self.point_row.set_sensitive(session.speed_allowed)
        # Never in a game played together (issue 1530).
        self.graphics_row.set_visible(session.pause_allowed and bool(self._graphics_options()))
        for row, on in ((self.fast_row, session.fast_forward), (self.slow_row, session.slow_motion),
                        (self.audio_row, session.muted)):
            if on:
                row.add_css_class("bp-on")
            else:
                row.remove_css_class("bp-on")
        self._sync_slot()

    def _sync_slot(self):
        if self.session is None:
            # A settle timer outlived the session (the game ended meanwhile).
            return
        t, slot = self.t, self.session.slot
        used = any(state.slot == slot for state in self._states())
        self.slot_label.set_label(t("details.states.slot", slot=slot))
        caption = t("big_picture.pause.slot_used" if used else "big_picture.pause.slot_empty", slot=slot)
        self.save_row.set_subtitle(caption)
        self.load_row.set_subtitle(caption)
        self.load_row.set_sensitive(used and self.session.load_allowed)

    def _on_slot_changed(self, slot):
        if self.session is not None:
            self.session.set_slot(slot)
            self._sync_slot()

    # -- the actions ------------------------------------------------------------------------
    def _ask_restart(self):
        self._ask(self.t("big_picture.pause.restart_question"), self.t("big_picture.pause.restart"),
                  self._restart)

    def _restart(self):
        self.session.restart()
        self.resume()

    def _ask_quit(self):
        self._ask(self.t("big_picture.pause.quit_question"), self.t("big_picture.pause.quit"), self._quit)

    def _quit(self):
        self.close_menu()
        self.session.quit()

    def _ask(self, heading, confirm_label, on_confirm):
        dialog = Adw.AlertDialog(heading=heading)
        dialog.add_response("cancel", self.t("dialog.cancel"))
        dialog.add_response("confirm", confirm_label)
        dialog.set_response_appearance("confirm", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.connect("response", lambda _d, response: on_confirm() if response == "confirm" else None)
        dialog.present(self)
        return dialog

    def _on_save(self):
        if self.session.save():
            self.note_label.set_label(self.t("big_picture.pause.saved", slot=self.session.slot))
            GLib.timeout_add(SAVE_SETTLE_MS, once(self._sync_slot))

    def _on_starting_point(self):
        """Save the moment as a starting point (issue 1215); the note says how it went."""
        rom = self.rom
        if not rom:
            return False
        self.note_label.set_label(self.t("big_picture.pause.starting_point.saving"))

        def _done(point):
            if not self.win.pause_menu_open:
                return
            key = "big_picture.pause.starting_point.saved" if point else "big_picture.pause.starting_point.failed"
            self.note_label.set_label(self.t(key, name=point.name if point else ""))

        return self.win.starting_point_actions.save_running(rom, _done)

    def _on_load(self):
        if self.session.load():
            self.resume()

    def _on_fast_forward(self):
        self.session.toggle_fast_forward()
        self._sync()

    def _on_slow_motion(self):
        self.session.toggle_slow_motion()
        self._sync()

    def _on_mute(self):
        self.session.toggle_mute()
        self._sync()

    def _on_screenshot(self):
        if self.session.screenshot():
            self.note_label.set_label(self.t("big_picture.pause.screenshot_taken"))

    def _on_retroarch_menu(self):
        self.close_menu()
        self.session.retroarch_menu()

    # -- Graphics (issue 1530) --------------------------------------------------------------------
    def _running_core(self):
        """The core file the running game was started with, or ``None``."""
        path = getattr(self._process, "_openemux_core_path", None)
        return Path(path).name if path else None

    def _graphics_options(self):
        rom = self.rom or {}
        core = self._running_core()
        if not rom or core is None:
            return []
        return core_options.graphics_options(core, rom["console"])

    def _graphics_value(self, option):
        rom, core = self.rom, self._running_core()
        store = self.win.config_manager.core_options
        return store.effective(rom["path"], rom["console"], core).get(option.key, option.default)

    def show_graphics(self):
        """The game's Graphics settings: A on one steps to its next value."""
        t = self.t
        child = self.graphics_box.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self.graphics_box.remove(child)
            child = following
        self.graphics_rows = {}
        # "Restart and continue" while this game has a change it may not show yet.
        self.graphics_restart_row.set_visible(
            self._graphics_changed is not None and self._graphics_changed is self._process
        )
        for option in self._graphics_options():
            subtitle = t("graphics.pause.after_restart") if option.restart else t(core_options.description_key(option))
            row = Row(
                t(option.label_key), subtitle, kind=ROW_CHOICE,
                value=core_options.value_label(self._graphics_value(option), option, t),
                on_activate=lambda option=option: self.step_graphics(option),
            )
            self.graphics_box.append(row)
            self.graphics_rows[option.key] = row
        self.stack.set_visible_child_name("graphics")
        first = next(iter(self.graphics_rows.values()), None)
        if first is not None:
            GLib.idle_add(once(first.grab_focus))
        return True

    def step_graphics(self, option):
        """The next value, kept for this game; a live one reaches the game at once."""
        rom, core = self.rom, self._running_core()
        current = self._graphics_value(option)
        index = option.values.index(current) if current in option.values else -1
        value = option.values[(index + 1) % len(option.values)]
        self.win.config_manager.core_options.set_for_rom(rom["path"], rom["console"], core, option.key, value)
        self.graphics_rows[option.key].set_value(core_options.value_label(value, option, self.t))
        if not option.restart:
            written = core_options.expand(core, {option.key: value}, rom["console"])
            for key, sent in written.items():
                self.session.set_core_option(key, sent)
            # The game's own value: not carried into the core's .opt at the end.
            launch_options = getattr(self._process, "_openemux_core_options", None)
            if launch_options is not None:
                launch_options.own(written)
        self._graphics_changed = self._process
        self.graphics_restart_row.set_visible(True)
        return value

    def _restart_for_graphics(self):
        """Save the moment, start the game again with the new values, come back to it."""
        self.close_menu()
        self.session.resume()
        return self.win.game.apply_input_changes(saving_key="graphics.pause.applying")

    # -- every state -----------------------------------------------------------------------------
    def show_states(self):
        """See all: every saved slot, newest date shown; A loads one."""
        t = self.t
        child = self.states_box.get_first_child()
        while child is not None:
            following = child.get_next_sibling()
            self.states_box.remove(child)
            child = following
        self.state_rows = []
        for state in self._states():
            row = Row(
                t("details.states.slot", slot=state.slot), stamp(state.mtime),
                on_activate=lambda slot=state.slot: self._load_slot(slot),
            )
            self.states_box.append(row)
            self.state_rows.append(row)
        self.states_empty.set_visible(not self.state_rows)
        self.stack.set_visible_child_name("states")
        if self.state_rows:
            GLib.idle_add(once(self.state_rows[0].grab_focus))
        return True

    def _load_slot(self, slot):
        if self.session.load_slot(slot):
            self.slot_scale.set_value(slot)
            self.resume()


__all__ = ["PauseMenuWindow", "SlotScale", "ACTIVATION_TIMEOUT_MS", "gesture_glyph", "square", "without_chevron"]
