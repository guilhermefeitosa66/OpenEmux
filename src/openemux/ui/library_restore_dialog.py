"""The restore's preview: Replace or Merge, and the games (issue 1479).

What restoring a backup does is planned on a worker thread
(``library_restore.plan_restore``, ``library_preview.build_preview``); this
shows it before anything is written. The desktop has
:class:`RestorePreviewDialog`: the two choices, the counts of the one chosen
and every game of the backup, by title, cover and console, in groups. Big
Picture asks the same with its own pages (``ui/bigpicture/restore_games.py``)
and shares the list built here, :class:`GameList`, which is a
``Gtk.ListView``: a library can have thousands of games.
"""

import logging
import zipfile
from datetime import datetime

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GdkPixbuf, Gio, GLib, GObject, Gtk, Pango

from openemux.core import cover_cache, library_merge, library_preview
from openemux.core.library_restore import MODE_MERGE, MODE_REPLACE, MODES
from openemux.core.library_search import fold
from openemux.core.paths import display_text
from openemux.core.scraper import COVER_ART, resolve_local_art
from openemux.core.systems import get_system_display_name
from openemux.i18n.dates import full_date
from openemux.ui.rom_card import texture_for
from openemux.ui.save_history_ui import duration_text

logger = logging.getLogger(__name__)

#: A cover in the list, in pixels: the shape of a box.
COVER_WIDTH = 32
COVER_HEIGHT = 44

#: A list this long gets a search field.
SEARCH_FROM = 20

#: How the confirm button of each mode looks; its words are
#: ``library_backup.mode.<mode>.confirm``.
CONFIRM_STYLE = {MODE_REPLACE: "destructive-action", MODE_MERGE: "suggested-action"}

#: The words of a change (``library_merge.CHANGE_*``, ``library_preview.CHANGE_*``).
CHANGE_KEYS = {
    library_merge.CHANGE_FAVORITE: "library_backup.change.favorite",
    library_merge.CHANGE_HIDDEN: "library_backup.change.hidden",
    library_merge.CHANGE_COLLECTIONS: "library_backup.change.collections",
    library_merge.CHANGE_PLAY_TIME: "library_backup.change.play_time",
    library_merge.CHANGE_TIMES_PLAYED: "library_backup.change.times_played",
    library_merge.CHANGE_LAST_PLAYED: "library_backup.change.last_played",
    library_merge.CHANGE_INFO: "library_backup.change.info",
    library_merge.CHANGE_CHEATS: "library_backup.change.cheats",
    library_merge.CHANGE_SETTINGS: "library_backup.change.settings",
    library_preview.CHANGE_COVER: "library_backup.change.cover",
    library_preview.CHANGE_LABEL: "library_backup.change.label",
}

#: Each group's title, and the line its games get in place of the changes.
GROUP_KEYS = {
    library_preview.GROUP_CLEARED: ("library_backup.group.cleared", "library_backup.change.file_stays"),
    library_preview.GROUP_HERE: ("library_backup.group.here", None),
    library_preview.GROUP_NEW: ("library_backup.group.new", "library_backup.change.copied"),
    library_preview.GROUP_WAITING: ("library_backup.group.waiting", "library_backup.change.waits"),
    library_preview.GROUP_LEFT_OUT: ("library_backup.group.left_out", "library_backup.change.left_out"),
}


def change_text(t, change):
    """One change of a game in words: "Favorite", "Play time 4 h → 9 h"."""
    kind, values = change[0], change[1:]
    key = CHANGE_KEYS[kind]
    if kind == library_merge.CHANGE_COLLECTIONS:
        return t(key, count=values[0])
    if kind == library_merge.CHANGE_PLAY_TIME:
        return t(key, before=duration_text(t, values[0]), after=duration_text(t, values[1]))
    if kind == library_merge.CHANGE_TIMES_PLAYED:
        return t(key, before=values[0], after=values[1])
    if kind == library_merge.CHANGE_LAST_PLAYED:
        return t(key, date=full_date(t, datetime.fromtimestamp(values[0]).date()))
    return t(key)


def game_line(t, group, game, mode):
    """The line under a game's title: its console, and what happens to it."""
    console = get_system_display_name(game.console) if game.console else ""
    if group == library_preview.GROUP_HERE:
        if mode == MODE_REPLACE:
            what = t("library_backup.change.replaced")
        elif game.changes:
            what = ", ".join(change_text(t, change) for change in game.changes)
        else:
            what = t("library_backup.change.nothing")
    else:
        what = t(GROUP_KEYS[group][1])
    return " · ".join(part for part in (console, what) if part)


def count_lines(t, plan, mode):
    """The counts of what ``mode`` does, one per line, as 1461's dialog had them."""
    plan = plan.for_mode(mode)
    lines = [
        t("library_backup.count.here", count=len(plan.found)),
        t("library_backup.count.copy", count=len(plan.files), size=GLib.format_size(plan.total_bytes)),
    ]
    for key in ("waiting", "kept", "left_out", "skipped", "cleared"):
        group = getattr(plan, key)
        if group:
            lines.append(t(f"library_backup.count.{key}", count=len(group)))
    return lines


class ListedGame(GObject.Object):
    """One line of the list: a group's title, or a game of it."""

    def __init__(self, group, game=None, count=0, line=""):
        super().__init__()
        self.group = group
        self.game = game
        self.count = count
        self.line = line


class GameList:
    """The games of a :class:`library_preview.Preview` as a ``Gtk.ListView``,
    with a title over each group. ``big`` draws them as Big Picture rows."""

    def __init__(self, t, preview, roms_dir, big=False):
        self.t = t
        self.preview = preview
        self.roms_dir = roms_dir
        self.big = big
        self.mode = MODE_REPLACE
        self.query = ""
        self.store = Gio.ListStore(item_type=ListedGame)
        #: ``{cover key: texture or None}``: a cover is decoded once.
        self.covers = {}
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", self._setup)
        factory.connect("bind", self._bind)
        self.view = Gtk.ListView(model=Gtk.NoSelection(model=self.store), factory=factory)
        self.view.add_css_class("restore-games")
        self.view.update_property([Gtk.AccessibleProperty.LABEL], [t("library_backup.preview.games")])
        self.refresh()

    def set_mode(self, mode):
        self.mode = mode
        self.refresh()

    def set_query(self, text):
        self.query = fold(text.strip())
        self.refresh()

    def refresh(self):
        listed = []
        for group, games in self.preview.games(self.mode):
            shown = [game for game in games if self._matches(game)]
            if shown:
                listed.append(ListedGame(group, count=len(shown)))
                listed.extend(
                    ListedGame(group, game, line=game_line(self.t, group, game, self.mode)) for game in shown
                )
        self.store.splice(0, self.store.get_n_items(), listed)

    def _matches(self, game):
        return not self.query or self.query in fold(f"{game.title} {get_system_display_name(game.console)}")

    @property
    def games_shown(self):
        return sum(1 for index in range(self.store.get_n_items()) if self.store.get_item(index).game)

    # ----- the rows -------------------------------------------------------

    def _setup(self, _factory, item):
        box = Gtk.Box(spacing=12)
        heading = Gtk.Label(xalign=0.0)
        heading.add_css_class("bp-caps" if self.big else "heading")
        heading.set_margin_top(12)
        cover = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, can_shrink=True)
        cover.set_size_request(COVER_WIDTH, COVER_HEIGHT)
        cover.add_css_class("restore-cover")
        cover.set_valign(Gtk.Align.CENTER)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, valign=Gtk.Align.CENTER, hexpand=True)
        title = Gtk.Label(xalign=0.0, ellipsize=Pango.EllipsizeMode.END)
        line = Gtk.Label(xalign=0.0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
        if self.big:
            title.add_css_class("bp-row-title")
            line.add_css_class("bp-row-subtitle")
        else:
            box.set_margin_top(6)
            box.set_margin_bottom(6)
            line.add_css_class("dim-label")
            line.add_css_class("caption")
        texts.append(title)
        texts.append(line)
        box.append(heading)
        box.append(cover)
        box.append(texts)
        box.parts = (heading, cover, title, line)
        item.set_child(box)

    def _bind(self, _factory, item):
        listed = item.get_item()
        box = item.get_child()
        heading, cover, title, line = box.parts
        is_game = listed.game is not None
        item.set_focusable(is_game or not self.big)
        heading.set_visible(not is_game)
        for widget in (cover, title, line):
            widget.set_visible(is_game)
        if self.big:
            # A group's title is no row the pad can land on.
            for name in ("bp-row", "bp-list-row"):
                (box.add_css_class if is_game else box.remove_css_class)(name)
        if not is_game:
            heading.set_label(self.t(GROUP_KEYS[listed.group][0], count=listed.count))
            box.update_property([Gtk.AccessibleProperty.LABEL], [heading.get_label()])
            return
        game = listed.game
        title.set_label(display_text(game.title))
        line.set_label(display_text(listed.line))
        box.update_property([Gtk.AccessibleProperty.LABEL], [f"{title.get_label()}, {line.get_label()}"])
        key = self._cover_key(game)
        cover.game_key = key
        cover.set_paintable(self.covers.get(key))
        if key is not None and key not in self.covers:
            self.covers[key] = None
            self._load_cover(game, key)

    # ----- the covers -----------------------------------------------------

    @staticmethod
    def _cover_key(game):
        if game.rom:
            return ("here", game.rom["console"], game.rom["name"], game.cover_member)
        return ("backup", game.cover_member) if game.cover_member else None

    def _load_cover(self, game, key):
        archive, roms_dir = self.preview.archive, self.roms_dir

        def work():
            pixbuf = None
            path = resolve_local_art(game.rom, roms_dir, kinds=(COVER_ART,)) if game.rom else None
            if path:
                pixbuf = cover_cache.load_cover(str(path), COVER_WIDTH * 2, COVER_HEIGHT * 2)
            elif game.cover_member:
                pixbuf = _archive_cover(archive, game.cover_member)
            if pixbuf is not None:
                GLib.idle_add(self._show_cover, key, pixbuf)

        cover_cache.submit(work)

    def _show_cover(self, key, pixbuf):
        self.covers[key] = texture_for(pixbuf)
        self.refresh_covers()
        return GLib.SOURCE_REMOVE

    def refresh_covers(self):
        """Put the decoded covers on the rows bound before they were."""
        child = self.view.get_first_child()
        while child is not None:
            box = child.get_first_child()
            parts = getattr(box, "parts", None)
            if parts is not None and getattr(parts[1], "game_key", None) in self.covers:
                parts[1].set_paintable(self.covers[parts[1].game_key])
            child = child.get_next_sibling()


def _archive_cover(archive, member):
    """A cover only the backup has, read from it at the list's size."""
    try:
        with zipfile.ZipFile(archive) as backup:
            data = backup.read(member)
        loader = GdkPixbuf.PixbufLoader()
        loader.set_size(COVER_WIDTH * 2, COVER_HEIGHT * 2)
        loader.write(data)
        loader.close()
        return loader.get_pixbuf()
    except (OSError, KeyError, zipfile.BadZipFile, GLib.Error) as exc:
        logger.debug("library restore: no cover from the backup: member=%s error=%s", member, exc)
        return None


class RestorePreviewDialog(Adw.Dialog):
    """Replace or Merge, and the games, before anything is written."""

    def __init__(self, win, backup, plan, preview, on_confirm):
        super().__init__()
        self.win = win
        self.t = t = win.t
        self.plan = plan
        self.on_confirm = on_confirm
        self.mode = MODE_REPLACE
        self.set_title(t("library_backup.preview.title"))
        self.set_content_width(560)
        self.set_content_height(680)
        self.add_css_class("restore-preview")

        header = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)
        made = t("library_backup.restore.made", date=backup.created[:10]) if backup.created else ""
        header.set_title_widget(Adw.WindowTitle(title=t("library_backup.preview.title"), subtitle=made))
        self.cancel_button = Gtk.Button(label=t("dialog.cancel"))
        self.cancel_button.connect("clicked", lambda _button: self.close())
        header.pack_start(self.cancel_button)
        self.confirm_button = Gtk.Button()
        self.confirm_button.connect("clicked", lambda _button: self._confirm())
        header.pack_end(self.confirm_button)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for side in ("top", "bottom", "start", "end"):
            getattr(content, f"set_margin_{side}")(12)
        modes = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        modes.add_css_class("boxed-list")
        self.mode_rows = {}
        first = None
        for mode in MODES:
            check = Gtk.CheckButton(active=mode == MODE_REPLACE, valign=Gtk.Align.CENTER)
            if first is None:
                first = check
            else:
                check.set_group(first)
            row = Adw.ActionRow(
                title=t(f"library_backup.mode.{mode}"), subtitle=t(f"library_backup.mode.{mode}.subtitle"),
                activatable_widget=check,
            )
            row.add_prefix(check)
            check.connect("toggled", self._on_mode_toggled, mode)
            row.check = check
            modes.append(row)
            self.mode_rows[mode] = row
        content.append(modes)
        self.counts_label = Gtk.Label(xalign=0.0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
        self.counts_label.add_css_class("dim-label")
        content.append(self.counts_label)

        self.games = GameList(t, preview, win.config_manager.get_roms_path())
        total = sum(len(games) for games in preview.groups.values())
        self.search = Gtk.SearchEntry(placeholder_text=t("library_backup.preview.search"))
        self.search.connect("search-changed", self._on_search)
        self.search.set_visible(total > SEARCH_FROM)
        content.append(self.search)
        scroller = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER, child=self.games.view)
        scroller.add_css_class("card")
        self.empty = Adw.StatusPage(
            icon_name="system-search-symbolic", title=t("library_backup.preview.empty"), vexpand=True
        )
        self.empty.add_css_class("compact")
        self.stack = Gtk.Stack(vexpand=True)
        self.stack.add_named(scroller, "games")
        self.stack.add_named(self.empty, "empty")
        content.append(self.stack)

        toolbar = Adw.ToolbarView(content=content)
        toolbar.add_top_bar(header)
        self.set_child(toolbar)
        shortcuts = Gtk.ShortcutController(scope=Gtk.ShortcutScope.MANAGED)
        shortcuts.add_shortcut(
            Gtk.Shortcut(
                trigger=Gtk.ShortcutTrigger.parse_string("<Control>f"),
                action=Gtk.CallbackAction.new(self._focus_search),
            )
        )
        self.add_controller(shortcuts)
        self._sync()
        self.set_focus(self.mode_rows[MODE_REPLACE].check)

    def _focus_search(self, *_args):
        self.search.grab_focus()
        return True

    def _on_mode_toggled(self, check, mode):
        if check.get_active() and mode != self.mode:
            self.mode = mode
            self.games.set_mode(mode)
            self._sync()

    def _on_search(self, entry):
        self.games.set_query(entry.get_text())
        self._sync()

    def _sync(self):
        self.confirm_button.set_label(self.t(f"library_backup.mode.{self.mode}.confirm"))
        for name in CONFIRM_STYLE.values():
            self.confirm_button.remove_css_class(name)
        self.confirm_button.add_css_class(CONFIRM_STYLE[self.mode])
        self.counts_label.set_label(
            "\n".join(count_lines(self.t, self.plan, self.mode)) + "\n\n" + self.t(f"library_backup.mode.{self.mode}.body")
        )
        self.stack.set_visible_child_name("games" if self.games.store.get_n_items() else "empty")

    def _confirm(self):
        mode = self.mode
        self.close()
        self.on_confirm(mode)
