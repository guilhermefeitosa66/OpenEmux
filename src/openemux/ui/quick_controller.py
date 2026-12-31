"""The quick controller setup: one console's controls, without the whole page (issue 1578).

The header's controller button and the console's sidebar entry "Controller"
open this dialog for the console on screen. It holds the console's controller
drawing -- click a control, press the key or pad button for it -- a Map All
that walks every drawn control, and under the drawing the in-game control bar
as it looks in game, each button with the key or pad combo that triggers it,
hotkey included (``core/quick_controls.py``). Advanced opens Preferences ->
Input on the same console, where everything else lives.

There is one store of bindings: every binding made here goes straight into
the console's input profile through ``ConfigManager.save_input_profile``, the
way Preferences' Save writes it, re-reading the profile first so nothing that
Preferences wrote meanwhile is reverted (issue 126). A running game of this
console gets the new bindings once, when the dialog closes, through the same
apply Preferences uses (issue 129).

The capture follows the Input page's: ``InputCaptureSession`` decides what a
press does, the window's exclusive-input flag keeps the pad away from UI
navigation while it is being read (issue 32), and the reader only runs while a
capture is armed.
"""

import logging

from gi.repository import Adw, Gdk, GLib, Gtk, Pango

from openemux.core.controller_layouts import drawing_varies, layout_for
from openemux.core.gamepad_backend import make_capture_reader
from openemux.core.gamepad_reader import GAMEPAD_ERROR_KEYS
from openemux.core.input_actions import (
    GLOBAL_HOTKEY_ACTIONS,
    action_label_key,
    get_actions_for_console,
    retroarch_key_token,
)
from openemux.core.input_capture import InputCaptureSession
from openemux.core.input_profiles import PLAYER1_DEVICE_IDS, device_type_for
from openemux.core.quick_controls import (
    HOTKEY_ACTION,
    bar_items_for,
    binding_text,
    fixed_text,
    map_all_actions,
    token_text,
)
from openemux.core.systems import get_system_display_name, resolve_system_id
from openemux.ui.controller_drawing import ControllerDrawing

logger = logging.getLogger(__name__)

#: The two devices the quick setup edits: the keyboard and player 1's pad.
#: Ports 2-4 are Preferences' (Advanced).
DEVICES = tuple(PLAYER1_DEVICE_IDS)


class QuickControllerDialog(Adw.Dialog):
    def __init__(self, win, console):
        super().__init__()
        self.win = win
        self.t = win.t
        self.config = win.config_manager
        self.console = resolve_system_id(console)
        self._capture = InputCaptureSession(hotkeys_share_controls=True)
        self._reader = None
        self._dirty = False
        self._highlight = None
        #: action -> (button, label) of each bindable bar item.
        self._bar_items = {}
        #: action -> the binding button of the list shown with no drawing.
        self._list_buttons = {}
        self._list_rows = []
        #: (item, label) of the bar buttons RetroArch binds itself.
        self._fixed = []
        self._device = self._starting_device()
        # The Wii draws the controller its input page picked (issue 1576).
        controller_type = (
            self.config.input_profiles.get_controller_type(self.console)
            if drawing_varies(self.console) else None
        )
        self._layout = layout_for(self.console, controller_type=controller_type)

        self.set_title(
            self.t("quick_controller.title", console=get_system_display_name(self.console))
        )
        self.set_content_width(720)
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        self.toasts = Adw.ToastOverlay()
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_propagate_natural_height(True)
        clamp = Adw.Clamp(maximum_size=720)
        clamp.set_child(self._build_body())
        scroller.set_child(clamp)
        self.toasts.set_child(scroller)
        view.set_content(self.toasts)
        self.set_child(view)

        keys = Gtk.EventControllerKey()
        # Ahead of the dialog's own keys: Escape cancels a capture rather
        # than closing the dialog, and a captured key activates nothing.
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._on_key_pressed)
        self.add_controller(keys)
        self.connect("closed", lambda _d: self._on_closed())
        self._load()

    # ----- building -------------------------------------------------------
    def _starting_device(self):
        """The device the profile says drives player 1: what the user plays with."""
        profile = self.config.get_input_profile(self.console)
        device = profile.get("active_device", "keyboard")
        return device if device in DEVICES else "keyboard"

    def _build_body(self):
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        body.set_margin_top(6)
        body.set_margin_bottom(24)
        body.set_margin_start(12)
        body.set_margin_end(12)

        top = Gtk.Box(spacing=12)
        switch = Gtk.Box()
        switch.add_css_class("linked")
        self.device_buttons = {}
        group = None
        for device, key in zip(DEVICES, ("quick_controller.device.keyboard",
                                         "quick_controller.device.controller")):
            button = Gtk.ToggleButton(label=self.t(key))
            if group is None:
                group = button
            else:
                button.set_group(group)
            button.set_active(device == self._device)
            button.connect("toggled", self._on_device_toggled, device)
            switch.append(button)
            self.device_buttons[device] = button
        top.append(switch)
        spacer = Gtk.Box(hexpand=True)
        top.append(spacer)
        self.map_all_button = Gtk.Button(label=self.t("input.map_all"))
        self.map_all_button.connect("clicked", lambda _b: self._start_map_all())
        top.append(self.map_all_button)
        body.append(top)

        if self._layout is not None:
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            card.add_css_class("card")
            card.add_css_class("controller-drawing-card")
            card.set_overflow(Gtk.Overflow.HIDDEN)
            self.drawing = ControllerDrawing(
                self._layout,
                on_activate=lambda action: self._start_capture(action, False),
                on_highlight=self._on_highlight,
                not_remappable_text=self.t("input.drawing.not_remappable"),
            )
            self.drawing.update_property(
                [Gtk.AccessibleProperty.LABEL],
                [self.t("input.drawing.accessible_name",
                        console=get_system_display_name(self.console))],
            )
            card.append(self.drawing)
            body.append(card)
            self.list_group = None
        else:
            # No drawing for this console (Dreamcast, Arcade): its controls as
            # the Input page lists them, so the dialog is still the quick way.
            self.drawing = None
            self.list_group = Adw.PreferencesGroup(title=self.t("prefs.group.bindings.game"))
            body.append(self.list_group)

        self.caption = Gtk.Label()
        self.caption.add_css_class("dim-label")
        self.caption.add_css_class("controller-drawing-caption")
        self.caption.set_wrap(True)
        self.caption.set_justify(Gtk.Justification.CENTER)
        body.append(self.caption)

        heading = Gtk.Box(spacing=12)
        title = Gtk.Label(label=self.t("quick_controller.in_game"), xalign=0, hexpand=True)
        title.add_css_class("heading")
        heading.append(title)
        self.hotkey_button = Gtk.Button()
        self.hotkey_button.add_css_class("flat")
        self.hotkey_button.set_tooltip_text(self.t("input.action.enable_hotkey.subtitle"))
        self.hotkey_button.connect(
            "clicked", lambda _b: self._start_capture(HOTKEY_ACTION, False)
        )
        heading.append(self.hotkey_button)
        body.append(heading)

        bar_card = Gtk.Box()
        bar_card.add_css_class("card")
        self.bar = Gtk.FlowBox()
        self.bar.set_selection_mode(Gtk.SelectionMode.NONE)
        self.bar.set_homogeneous(True)
        self.bar.set_min_children_per_line(4)
        self.bar.set_max_children_per_line(10)
        self.bar.set_row_spacing(6)
        self.bar.set_column_spacing(2)
        self.bar.set_margin_top(12)
        self.bar.set_margin_bottom(12)
        self.bar.set_margin_start(6)
        self.bar.set_margin_end(6)
        self.bar.set_hexpand(True)
        self.bar.update_property(
            [Gtk.AccessibleProperty.LABEL], [self.t("quick_controller.in_game")]
        )
        for item in bar_items_for(self.console):
            self.bar.append(self._bar_item(item))
        bar_card.append(self.bar)
        body.append(bar_card)

        hint = Gtk.Label(label=self.t("quick_controller.hint"), xalign=0, wrap=True)
        hint.add_css_class("dim-label")
        hint.add_css_class("caption")
        body.append(hint)

        advanced = Gtk.Button(label=self.t("quick_controller.advanced"))
        advanced.set_halign(Gtk.Align.END)
        advanced.connect("clicked", lambda _b: self._open_advanced())
        body.append(advanced)
        return body

    def _bar_item(self, item):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.set_halign(Gtk.Align.CENTER)
        button = Gtk.Button(icon_name=item.icon)
        button.add_css_class("circular")
        button.set_halign(Gtk.Align.CENTER)
        label = Gtk.Label()
        label.add_css_class("caption")
        label.add_css_class("dim-label")
        label.set_justify(Gtk.Justification.CENTER)
        label.set_wrap(True)
        label.set_lines(2)
        label.set_max_width_chars(9)
        label.set_ellipsize(Pango.EllipsizeMode.END)
        box.append(button)
        box.append(label)
        name = self.t(item.label_key)
        if item.action is None:
            # Bound by RetroArch itself: shown as the bar is, never rebound.
            button.set_sensitive(False)
            box.set_tooltip_text(self.t("quick_controller.fixed_tooltip", action=name))
            button.update_property([Gtk.AccessibleProperty.LABEL], [name])
            self._fixed.append((item, label))
        else:
            action = item.action
            button.connect("clicked", lambda _b: self._start_capture(action, False))
            self._bar_items[action] = (button, label, box)
        return box

    # ----- the bindings on screen -----------------------------------------
    def _keyboard(self):
        return self._device == "keyboard"

    def _label_for(self, action):
        return self.t(action_label_key(self.console, action))

    def _load(self):
        """Take the device's bindings from the profile and show them."""
        profile = self.config.get_input_profile(self.console)
        bindings = profile.get("devices", {}).get(self._device, {}).get("bindings", {})
        actions = get_actions_for_console(self.console)
        self._actions = actions
        drawn = (
            list(self.drawing.buttons) if self.drawing is not None
            else [a for a in actions if a not in GLOBAL_HOTKEY_ACTIONS and a != "turbo"]
        )
        self._capture.load(
            {action: str(bindings.get(action, "")).strip().lower() for action in actions},
            map_all_actions(self.console, drawn),
        )
        if self.list_group is not None:
            self._build_list(drawn)
        self._sync()

    def _build_list(self, actions):
        for row in self._list_rows:
            self.list_group.remove(row)
        self._list_rows = []
        self._list_buttons = {}
        for action in actions:
            row = Adw.ActionRow(title=self._label_for(action))
            button = Gtk.Button()
            button.set_valign(Gtk.Align.CENTER)
            button.set_size_request(150, -1)
            button.connect("clicked", lambda _b, a=action: self._start_capture(a, False))
            row.add_suffix(button)
            row.set_activatable_widget(button)
            self.list_group.add(row)
            self._list_rows.append(row)
            self._list_buttons[action] = button

    def _text(self, action):
        """What an action's place says: its binding, or that it is listening."""
        if self._capture.active_action == action:
            return self.t(
                "input.capture.waiting" if self._keyboard() else "input.capture.waiting_gamepad"
            )
        return binding_text(
            action, self._capture.bindings, self._keyboard(), self._label_for, self.t
        )

    def _sync(self):
        """Bring every place on screen in line with the bindings and the capture."""
        active = self._capture.active_action
        for action, (button, label, box) in self._bar_items.items():
            text = self._text(action)
            label.set_text(text)
            tip = self.t("input.drawing.target", action=self._label_for(action), binding=text)
            box.set_tooltip_text(tip)
            button.update_property([Gtk.AccessibleProperty.LABEL], [tip])
            if action == active:
                box.add_css_class("input-mapping-current")
            else:
                box.remove_css_class("input-mapping-current")
        for item, label in self._fixed:
            label.set_text(fixed_text(item, self._keyboard(), self.t))
        for action, button in self._list_buttons.items():
            button.set_label(self._text(action))
        hotkey = self._capture.binding_for(HOTKEY_ACTION)
        hotkey_text = (
            self._text(HOTKEY_ACTION) if active == HOTKEY_ACTION
            else token_text(hotkey, self._capture.bindings, self._keyboard(),
                            self._label_for, self.t) if hotkey
            else self.t("input.binding.empty")
        )
        self.hotkey_button.set_label(self.t("quick_controller.hotkey", binding=hotkey_text))
        if self.drawing is not None:
            # Every drawn control is one the console lists (issue 816), and
            # both devices map them all: each target stays usable.
            for action in self.drawing.buttons:
                self.drawing.set_action_state(
                    action,
                    self.t("input.drawing.target", action=self._label_for(action),
                           binding=self._text(action)),
                    True,
                )
            self.drawing.set_current(active)
            self.drawing.set_lit({active} if active else ())
        self._sync_caption()

    def _sync_caption(self):
        """The line under the drawing: the capture, the hovered control, or the hint."""
        active = self._capture.active_action
        caption = self.caption
        if active is not None:
            caption.set_text(
                self.t("input.drawing.target", action=self._label_for(active),
                       binding=self._prompt())
            )
            caption.remove_css_class("dim-label")
            caption.add_css_class("accent")
            return
        caption.remove_css_class("accent")
        caption.add_css_class("dim-label")
        if self._highlight in self._capture.bindings:
            caption.set_text(
                self.t("input.drawing.target", action=self._label_for(self._highlight),
                       binding=self._text(self._highlight))
            )
        else:
            caption.set_text(self.t("quick_controller.caption"))

    def _prompt(self):
        if self._keyboard():
            return self.t("input.capture.waiting")
        return f"{self.t('input.capture.waiting_gamepad')} — {self.t('input.capture.cancel_hint')}"

    def _on_highlight(self, action):
        self._highlight = action
        self._sync_caption()

    # ----- capture --------------------------------------------------------
    def _start_capture(self, action, sequence_mode):
        if action not in self._capture.bindings:
            return
        self._stop_reader()
        self._set_exclusive(True)
        self._refresh_from_disk()
        self._capture.start(action, sequence_mode)
        self._sync()
        if not self._keyboard():
            self._start_reader()

    def _start_map_all(self):
        self._cancel_capture()
        first = self._capture.begin_sequence()
        if first is not None:
            self._start_capture(first, True)

    def _set_exclusive(self, active):
        self.win.set_input_capture_active(active)

    def _start_reader(self):
        # Player 1's pad: the reader picks it, as the Input page's does. Each
        # callback names its reader: a press queued by a reader since replaced
        # (another control clicked meanwhile) must not land on the new one.
        holder = []
        reader = make_capture_reader(
            on_token=lambda token: GLib.idle_add(self._on_token, token, holder[0]),
            on_error=lambda reason: GLib.idle_add(self._on_reader_error, reason, holder[0]),
            device=None,
        )
        holder.append(reader)
        self._reader = reader
        reader.start()

    def _stop_reader(self):
        reader = self._reader
        self._reader = None
        if reader is not None:
            reader.stop()

    def _on_token(self, token, reader):
        # From the reader's thread: the capture may be over, or another one
        # armed with a reader of its own, by now.
        if reader is not self._reader:
            return False
        self._reader = None
        self._commit(token)
        return False

    def _on_reader_error(self, reason, reader):
        if reader is not self._reader:
            return False
        self._reader = None
        self._cancel_capture()
        self._toast(self.t(GAMEPAD_ERROR_KEYS.get(reason, "input.capture.no_gamepad")), 6)
        return False

    def _cancel_capture(self, show_toast=False):
        self._stop_reader()
        self._set_exclusive(False)
        cancelled = self._capture.cancel()
        self._sync()
        if show_toast and cancelled.was_sequence:
            self._toast(self.t("input.capture.cancelled"))

    def _commit(self, value):
        # Only ever called with a capture armed: the key handler and the
        # reader's callback both check first.
        outcome = self._capture.commit(value)
        self._persist([outcome.action, *outcome.released])
        if outcome.released and not self._capture.sequence_mode:
            self._toast(
                self.t(
                    "toast.input_released",
                    binding=token_text(value, self._capture.bindings, self._keyboard(),
                                       self._label_for, self.t),
                    actions=", ".join(self._label_for(a) for a in outcome.released),
                )
            )
        if outcome.next_action is not None:
            self._start_capture(outcome.next_action, True)
            return
        self._cancel_capture()
        if outcome.finished:
            self._toast(self.t("input.capture.completed"))

    def _on_key_pressed(self, _controller, keyval, _keycode, _state):
        if not self._capture.capturing:
            return False
        name = Gdk.keyval_name(keyval)
        key = retroarch_key_token(name.lower()) if name else ""
        if key == "escape":
            if self._capture.sequence_mode:
                self._cancel_capture(show_toast=True)
            else:
                # Escape on a single capture clears it, as on the Input page.
                action = self._capture.active_action
                self._capture.set_binding(action, "")
                self._persist([action])
                self._cancel_capture()
            return True
        if not self._keyboard() or not key:
            # A pad is being read: a stray key is never stored as its token.
            return True
        self._commit(key)
        return True

    # ----- storing --------------------------------------------------------
    def _stored_bindings(self, profile):
        device = profile.get("devices", {}).get(self._device, {})
        return device.get("bindings") or {}

    def _refresh_from_disk(self):
        """Take up what was written elsewhere (Preferences, an agent) meanwhile.

        In place: a Map all under way keeps its walk.
        """
        stored = self._stored_bindings(self.config.get_input_profile(self.console))
        for action in self._capture.bindings:
            self._capture.bindings[action] = str(stored.get(action, "")).strip().lower()

    def _persist(self, changed):
        """Write the ``changed`` actions of the device into the console's profile, now.

        Read back first, as Preferences' Save does (issue 126), and only what
        this press changed is written over it: the profile may hold what
        another screen wrote since the dialog opened, for this very device.
        """
        profile = self.config.get_input_profile(self.console)
        devices = profile.setdefault("devices", {})
        device = devices.setdefault(
            self._device, {"type": device_type_for(self._device), "bindings": {}}
        )
        existing = device.get("bindings") or {}
        device["bindings"] = {
            action: self._capture.bindings[action] if action in changed
            else existing.get(action, "")
            for action in self._actions
        }
        self.config.save_input_profile(self.console, profile)
        self._dirty = True
        logger.info("quick controller: saved %s %s", self.console, self._device)

    # ----- the rest -------------------------------------------------------
    def _on_device_toggled(self, button, device):
        if not button.get_active() or device == self._device:
            return
        self._cancel_capture()
        self._device = device
        self._load()

    def _toast(self, text, timeout=3):
        toast = Adw.Toast(title=GLib.markup_escape_text(text))
        toast.set_timeout(timeout)
        self.toasts.add_toast(toast)

    def _open_advanced(self):
        console = self.console
        self.close()
        self.win._open_preferences(page="input", console=console)

    def _on_closed(self):
        self._cancel_capture()
        if not self._dirty:
            return
        self._dirty = False
        manager = self.win.runtime_manager
        if not manager.is_running():
            return
        running = (manager.active_rom or {}).get("console")
        if running and resolve_system_id(running) == self.console:
            self.win.apply_input_changes_to_running_game()
