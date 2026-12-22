"""The "Save States" and "Screenshots" pages, and what acts on a capture (issue 1133).

OpenEmu lists every save state and every screenshot in a sidebar entry of its
own; so does the library now. A page is a grid of thumbnails grouped by game,
the newest game first (``core.captures`` does the grouping). A click on a
thumbnail opens its menu and never starts a game (the rule of issue 1072).

:class:`CaptureActions` is what the menus do, shared with Game details: play
from a state, open or copy a screenshot, show files in the file manager, and
delete (to the trash, after asking).
"""

import logging
from collections import OrderedDict
from datetime import datetime
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Adw, Gdk, GdkPixbuf, GLib, Gtk, Pango

from openemux.core import captures, file_trash, save_states, screenshots
from openemux.core.captures import KIND_SCREENSHOTS, KIND_STATES
from openemux.core.input_actions import DEFAULT_KEYBOARD_BINDINGS
from openemux.core.systems import get_system_display_name
from openemux.core.tips import format_key_label
from openemux.ui.context_menu import SEPARATOR, build_context_popover, present_context_popover, unparent_when_idle
from openemux.ui.image_files import load_texture

logger = logging.getLogger(__name__)

#: A thumbnail's size on the pages, at scale 1.0 (4:3, the shape most
#: consoles draw).
TILE_WIDTH = 176
TILE_HEIGHT = 132
#: The keyboard action that makes each kind of capture.
HOTKEY_ACTION = {KIND_STATES: "save_state", KIND_SCREENSHOTS: "screenshot"}
#: Each page's empty state: its title and body keys.
EMPTY_KEYS = {
    KIND_STATES: ("captures.states.empty.title", "captures.states.empty.body"),
    KIND_SCREENSHOTS: ("captures.screenshots.empty.title", "captures.screenshots.empty.body"),
}
#: The window subtitle's keys for each page: one, and many.
SUBTITLE_KEYS = {
    KIND_STATES: ("header.subtitle.states.one", "header.subtitle.states"),
    KIND_SCREENSHOTS: ("header.subtitle.screenshots.one", "header.subtitle.screenshots"),
}
#: Each page's icon, the sidebar's too.
KIND_ICON = {KIND_STATES: "media-floppy-symbolic", KIND_SCREENSHOTS: "camera-photo-symbolic"}
#: Decoded thumbnails, by (path, mtime): a redraw (a search, the page shown
#: again) reuses them instead of decoding every file on the main thread.
_TEXTURES = OrderedDict()
#: How many decoded thumbnails are kept (a tile is about 90 KB).
TEXTURE_CACHE_SIZE = 512


def thumbnail_texture(path):
    """The image at ``path`` decoded at tile size; None when there is none.

    Decoded small on purpose: a page of full-size screenshots would hold
    every one of them in memory, and a picture asks for its image's size.
    """
    if not path:
        return None
    try:
        key = (str(path), Path(path).stat().st_mtime)
    except OSError:
        key = None
    cached = _TEXTURES.get(key) if key else None
    if cached is not None:
        _TEXTURES.move_to_end(key)
        return cached
    try:
        pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), TILE_WIDTH, TILE_HEIGHT, True)
    except GLib.Error as exc:
        logger.debug("captures: no thumbnail for %s: %s", path, exc)
        return None
    texture = Gdk.Texture.new_for_pixbuf(pixbuf)
    if key:
        _TEXTURES[key] = texture
        while len(_TEXTURES) > TEXTURE_CACHE_SIZE:
            _TEXTURES.popitem(last=False)
    return texture


def stamp(mtime):
    """A capture's date and time, the way Game details writes a save state's."""
    return datetime.fromtimestamp(mtime).strftime("%d/%m/%Y %H:%M")


def hotkey_label(config, kind, console=None):
    """The key that makes a ``kind`` capture: the console's own binding, else the default.

    The pages span every console, so they name the default key; Game details
    knows the game's console and names the user's own.
    """
    action = HOTKEY_ACTION[kind]
    bindings = DEFAULT_KEYBOARD_BINDINGS
    if console:
        try:
            bindings = config.get_input_profile(console)["devices"]["keyboard"]["bindings"]
        except (AttributeError, KeyError, TypeError, OSError) as exc:
            logger.debug("captures: no keyboard bindings for %s: %s", console, exc)
    key = format_key_label(bindings.get(action) or DEFAULT_KEYBOARD_BINDINGS.get(action, ""))
    # With a hotkey modifier bound, the key alone does nothing (issue #144).
    modifier = format_key_label(bindings.get("enable_hotkey"))
    return f"{modifier} + {key}" if modifier else key


def state_title(t, state):
    """"Automatic" for the automatic state, "Slot N" for the others."""
    if state.slot == save_states.AUTO_SLOT:
        return t("details.states.auto")
    return t("details.states.slot", slot=state.slot)


def _signature(groups):
    """What a page draws from ``groups``: equal signatures draw the same page."""
    return tuple(
        (
            group.console,
            group.stem,
            group.title,
            group.rom is None,
            tuple((str(item.path), item.mtime, str(getattr(item, "thumbnail", None))) for item in group.items),
        )
        for group in groups
    )


def show_menu(widget, entries, x=None, y=None):
    """Pop ``entries`` up over ``widget`` (under it, or at ``x``, ``y``)."""
    popover = build_context_popover(entries)
    popover.set_parent(widget)
    if x is None:
        width = widget.get_width()
        x, y = width / 2, widget.get_height()
    # Gdk.Rectangle ignores constructor arguments: set the fields.
    rect = Gdk.Rectangle()
    rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
    popover.set_pointing_to(rect)
    popover.connect("closed", unparent_when_idle)
    present_context_popover(popover)
    return popover


def attach_menu(widget, entries_for):
    """Right-click, long-press and the Menu key on ``widget`` open its menu.

    ``entries_for()`` builds the entries when the menu opens, so they are
    never stale. A click is the caller's: on a tile it opens the same menu.
    """
    right = Gtk.GestureClick()
    right.set_button(Gdk.BUTTON_SECONDARY)

    def _released(gesture, _n, x, y):
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        show_menu(widget, entries_for(), x, y)

    right.connect("released", _released)
    widget.add_controller(right)
    long_press = Gtk.GestureLongPress()

    def _long_pressed(gesture, x, y):
        # Claimed, so the button under the finger does not also emit
        # "clicked" on release and open the menu a second time.
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        show_menu(widget, entries_for(), x, y)

    long_press.connect("pressed", _long_pressed)
    widget.add_controller(long_press)
    keys = Gtk.EventControllerKey()

    def _key(_controller, keyval, _code, state):
        menu_key = keyval == Gdk.KEY_Menu
        shift_f10 = keyval == Gdk.KEY_F10 and state & Gdk.ModifierType.SHIFT_MASK
        if menu_key or shift_f10:
            show_menu(widget, entries_for())
            return True
        return False

    keys.connect("key-pressed", _key)
    widget.add_controller(keys)


class CaptureActions:
    """What a capture's menu does, on the window's behalf.

    ``on_changed(rom)`` after a delete: the window refreshes the pages, the
    sidebar rows and the game's card.
    """

    def __init__(self, win):
        self.win = win

    def t(self, key, **kwargs):
        return self.win.t(key, **kwargs)

    # ----- the menus ------------------------------------------------------------
    def state_entries(self, rom, state, with_play=True, with_details=True, on_deleted=None, parent=None):
        entries = []
        if rom is not None and with_play:
            entries.append((self.t("captures.play_from_here"), lambda: self.play_state(rom, state), "media-playback-start-symbolic"))
        if rom is not None and with_details:
            entries.append((self.t("captures.details"), lambda: self.win.open_game_details(rom), "view-reveal-symbolic"))
        if rom is not None:
            # Pin it under the game with a name (issue 1215).
            entries.append((
                self.t("starting_points.make"),
                lambda: self.win.starting_point_actions.ask_create(rom, state, parent),
                "starred-symbolic",
            ))
        entries.append((self.t("captures.reveal"), lambda: self.reveal([state.path]), "folder-open-symbolic"))
        entries.append(SEPARATOR)
        entries.append((self.t("captures.delete"), lambda: self.confirm_delete(KIND_STATES, state, rom, on_deleted, parent), "user-trash-symbolic"))
        return entries

    def screenshot_entries(self, rom, shot, with_details=True, on_deleted=None, parent=None):
        entries = [
            (self.t("captures.open"), lambda: self.win.open_file(shot.path), "image-x-generic-symbolic"),
            (self.t("captures.copy"), lambda: self.copy_image(shot.path), "edit-copy-symbolic"),
        ]
        if rom is not None and with_details:
            entries.append((self.t("captures.details"), lambda: self.win.open_game_details(rom), "view-reveal-symbolic"))
        entries.append((self.t("captures.reveal"), lambda: self.reveal([shot.path]), "folder-open-symbolic"))
        entries.append(SEPARATOR)
        entries.append((self.t("captures.delete"), lambda: self.confirm_delete(KIND_SCREENSHOTS, shot, rom, on_deleted, parent), "user-trash-symbolic"))
        return entries

    # ----- the actions ------------------------------------------------------------
    def play_state(self, rom, state):
        """Start the game from ``state``: the automatic one is a plain resume."""
        if state.slot == save_states.AUTO_SLOT:
            self.win.game.launch(rom)
        else:
            self.win.launch_rom_at_state(rom, state.slot)

    def reveal(self, paths):
        self.win._reveal_in_file_manager(paths)

    def copy_image(self, path):
        texture = load_texture(path)
        if texture is None:
            self.win._toast(self.t("captures.copy_failed"), timeout=4)
            return False
        self.win.get_clipboard().set_content(Gdk.ContentProvider.new_for_value(texture))
        self.win._toast(self.t("captures.copied"), timeout=2)
        return True

    def confirm_delete(self, kind, item, rom, on_deleted=None, parent=None):
        """Ask, then send ``item`` to the trash. Returns the dialog."""
        heading = self.t("captures.delete.state.heading" if kind == KIND_STATES else "captures.delete.screenshot.heading")
        dialog = Adw.AlertDialog(heading=heading, body=self.t("captures.delete.body"))
        dialog.add_response("cancel", self.t("dialog.cancel"))
        dialog.add_response("delete", self.t("dialog.delete.confirm"))
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")

        def _on_response(_dialog, response):
            if response == "delete":
                self.delete(kind, item, rom, on_deleted)

        dialog.connect("response", _on_response)
        dialog.present(parent or self.win)
        return dialog

    def delete(self, kind, item, rom, on_deleted=None):
        """Send ``item`` (and a state's thumbnail) to the trash; True when it went."""
        if kind == KIND_STATES:
            removed = save_states.delete_state(item, remove=file_trash.move_to_trash)
        else:
            removed = screenshots.delete_screenshot(item, file_trash.move_to_trash)
        if not removed:
            self.win._toast(self.t("captures.delete_failed", name=item.path.name), timeout=6)
            return False
        self.win.on_captures_changed(rom)
        if on_deleted is not None:
            on_deleted()
        return True


def capture_tile(texture, title, caption=None, icon_name="image-missing-symbolic"):
    """A thumbnail with a title and an optional caption, as a flat button."""
    button = Gtk.Button()
    button.add_css_class("flat")
    button.add_css_class("capture-tile")
    # A tile keeps its size: a short row must not stretch it across the page.
    button.set_halign(Gtk.Align.START)
    button.set_valign(Gtk.Align.START)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    frame = Gtk.Frame()
    frame.set_size_request(TILE_WIDTH, TILE_HEIGHT)
    if texture is not None:
        picture = Gtk.Picture.new_for_paintable(texture)
        picture.set_content_fit(Gtk.ContentFit.COVER)
        picture.set_can_shrink(True)
        frame.set_child(picture)
    else:
        image = Gtk.Image.new_from_icon_name(icon_name)
        image.set_pixel_size(48)
        image.add_css_class("dim-label")
        frame.set_child(image)
    box.append(frame)
    label = Gtk.Label(label=title, xalign=0.0)
    label.set_ellipsize(Pango.EllipsizeMode.END)
    label.set_max_width_chars(18)
    box.append(label)
    if caption:
        sub = Gtk.Label(label=caption, xalign=0.0)
        sub.add_css_class("dim-label")
        sub.add_css_class("caption")
        box.append(sub)
    button.set_child(box)
    button.title = title
    return button


class CapturesPage:
    """One of the two pages: every save state, or every screenshot.

    ``widget`` goes in the window's content stack. :meth:`refresh` reads the
    disk again; :meth:`set_filter` narrows by game title (the window's
    search bar).
    """

    def __init__(self, win, kind):
        self.win = win
        self.kind = kind
        self.groups = []
        self.shown = []
        self.query = ""
        self.tiles = []
        #: What is drawn now: None until the first draw.
        self._drawn = None
        self.stack = Gtk.Stack()
        self.empty = Adw.StatusPage(icon_name=KIND_ICON[kind])
        self.no_match = Adw.StatusPage(icon_name="system-search-symbolic")
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_vexpand(True)
        self.box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)
        for side in ("top", "bottom", "start", "end"):
            getattr(self.box, f"set_margin_{side}")(24)
        scroll.set_child(self.box)
        self.stack.add_named(self.empty, "empty")
        self.stack.add_named(self.no_match, "no-match")
        self.stack.add_named(scroll, "list")
        self.widget = self.stack

    def t(self, key, **kwargs):
        return self.win.t(key, **kwargs)

    def root(self):
        if self.kind == KIND_STATES:
            return self.win.config_manager.get_states_dir()
        return self.win.config_manager.get_screenshots_dir()

    def collect(self):
        """Every group on disk now, a hidden game's left out (issue 1459)."""
        return captures.collect(
            self.kind,
            self.root(),
            self.win.roms_for_console,
            include_auto=self.win.config_manager.get_auto_resume(),
            hidden=self.win.hidden_games.paths(),
        )

    def refresh(self, force=False):
        """Read the captures again; redraw only when something changed.

        Coming back to the window refreshes the page on screen: when nothing
        on disk changed, its scroll position and focused tile are kept.
        ``force`` redraws anyway (the page being opened).
        """
        groups = self.collect()
        drawn = self._drawn_key(groups)
        if not force and drawn == self._drawn:
            return False
        self.groups = groups
        self._render()
        return True

    def _drawn_key(self, groups):
        # The language too: a page drawn in another one is redrawn.
        return (_signature(groups), self.query, getattr(self.win, "locale", None))

    def show(self):
        """The page is being opened: no filter, and what is on disk now."""
        self.query = ""
        self.refresh(force=True)

    def set_filter(self, query):
        query = query or ""
        if self._drawn is not None and query == self.query:
            return
        self.query = query
        self._render()

    def count(self):
        """How many captures the page shows now."""
        return sum(len(group.items) for group in self.shown)

    def _render(self):
        self._drawn = self._drawn_key(self.groups)
        while child := self.box.get_first_child():
            self.box.remove(child)
        self.tiles = []
        self.shown = captures.filter_groups(self.groups, self.query)
        if not self.groups:
            title_key, body_key = EMPTY_KEYS[self.kind]
            self.empty.set_title(self.t(title_key))
            self.empty.set_description(
                self.t(body_key, hotkey=hotkey_label(self.win.config_manager, self.kind))
            )
            self.stack.set_visible_child_name("empty")
            return
        if not self.shown:
            self.no_match.set_title(self.t("search.empty.title", query=self.query.strip()))
            self.stack.set_visible_child_name("no-match")
            return
        for group in self.shown:
            self.box.append(self._group_widget(group))
        self.stack.set_visible_child_name("list")

    def _group_widget(self, group):
        section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        header = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        title = Gtk.Label(label=group.title, xalign=0.0)
        title.add_css_class("title-4")
        title.set_ellipsize(Pango.EllipsizeMode.END)
        header.append(title)
        if group.rom is None:
            caption = self.t("captures.not_in_library", console=get_system_display_name(group.console))
        else:
            caption = get_system_display_name(group.console)
        subtitle = Gtk.Label(label=caption, xalign=0.0)
        subtitle.add_css_class("dim-label")
        header.append(subtitle)
        section.append(header)
        flow = Gtk.FlowBox()
        flow.set_selection_mode(Gtk.SelectionMode.NONE)
        flow.set_homogeneous(True)
        flow.set_halign(Gtk.Align.START)
        flow.set_max_children_per_line(12)
        flow.set_column_spacing(12)
        flow.set_row_spacing(12)
        for item in group.items:
            tile = self._tile(group, item)
            flow.append(tile)
            self.tiles.append(tile)
        section.append(flow)
        section.group = group
        return section

    def _tile(self, group, item):
        if self.kind == KIND_STATES:
            texture = thumbnail_texture(item.thumbnail)
            tile = capture_tile(texture, state_title(self.t, item), stamp(item.mtime), KIND_ICON[KIND_STATES])
        else:
            tile = capture_tile(thumbnail_texture(item.path), stamp(item.mtime))
        tile.item = item
        tile.group = group
        tile.connect("clicked", lambda button: show_menu(button, self.entries_for(group, item)))
        attach_menu(tile, lambda: self.entries_for(group, item))
        return tile

    def entries_for(self, group, item):
        actions = self.win.capture_actions
        if self.kind == KIND_STATES:
            return actions.state_entries(group.rom, item)
        return actions.screenshot_entries(group.rom, item)
