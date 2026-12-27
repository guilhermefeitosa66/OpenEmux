"""The Statistics page: play time by week, month and year (issue 1458).

The page only reads. The sums come from :mod:`openemux.core.play_stats`, over
the session log of issue 1457; "Clear statistics…" empties that log and leaves
every game's total play time as it was.

Big Picture shows the same lists (``bigpicture/statistics.py``) from the same
:class:`StatisticsPage`, so a game left out here is left out there too.
"""

from datetime import datetime
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk, Pango

from openemux.core import cover_cache, play_stats
from openemux.core.game_metadata import display_title
from openemux.core.paths import display_text
from openemux.core.play_stats import MONTH, PERIODS, WEEK, YEAR
from openemux.core.scraper import COVER_ART, LABEL_ART, resolve_local_art
from openemux.i18n.dates import day_range, first_weekday, full_date, month_name, weekday_name
from openemux.ui.icons import STATISTICS_ICON
from openemux.ui.rom_card import texture_for
from openemux.ui.save_history_ui import duration_text
from openemux.ui.scopes import STATISTICS_ID

#: The widest the lists get: the width of a preferences page's column.
PAGE_WIDTH = 600
#: A game's cover on its row, fitted in this square.
COVER_SIZE = 48
PLACEHOLDER_ICON = "applications-games-symbolic"

PERIOD_KEYS = {WEEK: "stats.period.week", MONTH: "stats.period.month", YEAR: "stats.period.year"}
PLAYED_KEYS = {WEEK: "stats.played.week", MONTH: "stats.played.month", YEAR: "stats.played.year"}
NOTHING_KEYS = {WEEK: "stats.nothing.week", MONTH: "stats.nothing.month", YEAR: "stats.nothing.year"}


def slice_title(t, period, part):
    """What one line of a period is called: its weekday, its days, its month."""
    if period == WEEK:
        return weekday_name(t, part.first)
    if period == MONTH:
        return day_range(t, part.first, part.last)
    month = month_name(t, part.first)
    # Lower case in the middle of a date in some languages, a title here.
    return month[:1].upper() + month[1:]


def time_text(t, seconds):
    """A line's time; a day without play is 0 minutes, not "under a minute"."""
    return duration_text(t, seconds) if seconds else t("duration.minutes", minutes=0)


def shares(seconds):
    """Each time as a fraction of the longest one, for the bars."""
    longest = max(seconds, default=0) or 1
    return [value / longest for value in seconds]


def load_cover(win, rom, size, apply):
    """Decode the game's cover off the main thread; ``apply(texture)`` if there is one."""
    def _apply(pixbuf):
        apply(texture_for(pixbuf))
        return GLib.SOURCE_REMOVE

    def _work():
        path = resolve_local_art(rom, win.roms_path, kinds=(COVER_ART, LABEL_ART))
        pixbuf = cover_cache.load_cover(str(path), size * 2, size * 2) if path else None
        if pixbuf is not None:
            GLib.idle_add(_apply, pixbuf)

    cover_cache.submit(_work)


class ButtonLine(Gtk.Box):
    """Buttons side by side that Up and Down leave.

    GTK looks for the next widget down among the buttons of the line first,
    and finds one: the focus went back and forth between them and never
    reached the lists below.
    """

    def do_focus(self, direction):
        if direction in (Gtk.DirectionType.UP, Gtk.DirectionType.DOWN) and self.get_focus_child():
            return False
        return Gtk.Box.do_focus(self, direction)


class StatisticsPage:
    """The page and what it counts. ``widget`` goes in the window's content stack."""

    def __init__(self, win):
        self.win = win
        self.period = WEEK
        #: What is drawn now: None until the first draw.
        self._drawn = None
        self.dialog = None
        self.game_rows = []
        self._build()

    def t(self, key, **kwargs):
        return self.win.t(key, **kwargs)

    # ----- what is counted ------------------------------------------------
    def paths(self):
        """The games both statistics pages count: every one with a session,
        but the hidden ones (issue 1459)."""
        return self.win.hidden_games.listed_paths(self.win.play_sessions.paths())

    def sessions(self):
        """The sessions both statistics pages count."""
        paths = set(self.paths())
        return [session for session in self.win.play_sessions.all_sessions() if session[0] in paths]

    def has_sessions(self):
        """Whether a session can be counted: one with a real start that is
        not in the future (``summarize`` leaves the others out)."""
        now = datetime.now().timestamp()
        return any(0 < session[2] <= now for session in self.sessions())

    def wants_row(self):
        """Whether "Statistics" belongs in the sidebar.

        Once there is a session to count; and while the user stands on the
        page, as with Favorites, so clearing it, or hiding its last game, does
        not take the page from under them.
        """
        return self.has_sessions() or self.win.current_console == STATISTICS_ID

    def load(self, period):
        """The :class:`~openemux.core.play_stats.PlayStats` of ``period``, as of now."""
        return play_stats.summarize(
            self.sessions(), period, datetime.now(), first_weekday(self.win.locale)
        )

    def games(self, stats):
        """The period's games as ``(rom or None, name, seconds)``.

        A game whose file is gone has no ROM and goes by its file name.
        """
        paths = [path for path, _seconds in stats.games]
        roms = {str(rom["path"]): rom for rom in self.win.playlist_manager.entries_for_paths(paths)}
        games = []
        for path, seconds in stats.games:
            rom = roms.get(path)
            name = Path(path).name if rom is None else display_title(rom, self.win.game_metadata)
            games.append((rom, display_text(name), seconds))
        return games

    def consoles(self, stats):
        """The period's consoles as ``(name, seconds)``."""
        return [(self.win.sidebar.label_for(console), seconds) for console, seconds in stats.consoles]

    def since_text(self, stats):
        return self.t("stats.since", date=full_date(self.t, stats.since))

    # ----- construction ---------------------------------------------------
    def _build(self):
        self.widget = Gtk.Stack()
        self.empty = Adw.StatusPage(icon_name=STATISTICS_ICON)
        self.widget.add_named(self.empty, "empty")

        self.toggles = {}
        self.switch = ButtonLine(halign=Gtk.Align.CENTER, css_classes=["linked"])
        for period in PERIODS:
            toggle = Gtk.ToggleButton(active=period == self.period)
            if self.toggles:
                toggle.set_group(self.toggles[WEEK])
            toggle.connect("toggled", self._on_period_toggled, period)
            self.switch.append(toggle)
            self.toggles[period] = toggle

        # WORD_CHAR: one long word, as in Tamil, may not set the page's width.
        self.total = Gtk.Label(
            css_classes=["title-1"], wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
            justify=Gtk.Justification.CENTER,
        )
        self.played = Gtk.Label(
            css_classes=["dim-label"], wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
            justify=Gtk.Justification.CENTER,
        )
        self.heading = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.heading.append(self.total)
        self.heading.append(self.played)
        self.nothing = Adw.StatusPage(icon_name=STATISTICS_ICON, css_classes=["compact"])
        self.lists = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)
        self.since = Gtk.Label(
            css_classes=["dim-label", "caption"], wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, xalign=0.0,
        )
        self.clear_button = Gtk.Button(halign=Gtk.Align.CENTER, css_classes=["pill"])
        self.clear_button.connect("clicked", lambda _button: self.confirm_clear())

        column = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=24,
            margin_top=24, margin_bottom=24, margin_start=12, margin_end=12,
        )
        for child in (self.switch, self.heading, self.nothing, self.lists, self.since, self.clear_button):
            column.append(child)
        self.scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
        self.scroll.set_child(Adw.Clamp(maximum_size=PAGE_WIDTH, child=column))
        self.widget.add_named(self.scroll, "list")

    def _on_period_toggled(self, toggle, period):
        if toggle.get_active():
            self.period = period
            self.refresh()

    # ----- drawing --------------------------------------------------------
    def refresh(self):
        """Count again; redraw only when something changed.

        Coming back to the window refreshes the page: the scroll position and
        the focused row are kept when it says the same as before.
        """
        stats = self.load(self.period)
        games = self.games(stats) if stats.since else []
        drawn = (stats, [(rom is None, name) for rom, name, _seconds in games], self.win.locale)
        if drawn == self._drawn:
            return False
        self._drawn = drawn
        self._render(stats, games)
        return True

    def _render(self, stats, games):
        t = self.t
        self.empty.set_title(t("stats.empty.title"))
        self.empty.set_description(t("stats.empty.body"))
        self.widget.set_visible_child_name("list" if stats.since else "empty")
        if not stats.since:
            return
        self.switch.update_property([Gtk.AccessibleProperty.LABEL], [t("stats.period")])
        for period, toggle in self.toggles.items():
            toggle.set_label(t(PERIOD_KEYS[period]))
            toggle.get_child().set_ellipsize(Pango.EllipsizeMode.END)
        self.since.set_label(self.since_text(stats))
        self.clear_button.set_label(t("stats.clear"))
        self.clear_button.get_child().set_properties(
            wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, justify=Gtk.Justification.CENTER,
        )

        self.heading.set_visible(bool(stats.seconds))
        self.lists.set_visible(bool(stats.seconds))
        self.nothing.set_visible(not stats.seconds)
        self.nothing.set_title(t(NOTHING_KEYS[stats.period]))
        self.total.set_label(duration_text(t, stats.seconds))
        self.played.set_label(t(PLAYED_KEYS[stats.period]))

        while child := self.lists.get_first_child():
            self.lists.remove(child)
        self.game_rows = []
        if not stats.seconds:
            return
        self._add_bars(
            "stats.group.time", [(slice_title(t, stats.period, part), part.seconds) for part in stats.slices]
        )
        group = Adw.PreferencesGroup(title=t("stats.group.games"))
        for rom, name, seconds in games:
            row = self._game_row(rom, name, seconds)
            self.game_rows.append(row)
            group.add(row)
        self.lists.append(group)
        self._add_bars("stats.group.consoles", self.consoles(stats))

    def _add_bars(self, title_key, lines):
        group = Adw.PreferencesGroup(title=self.t(title_key))
        for (name, seconds), share in zip(lines, shares([seconds for _name, seconds in lines])):
            group.add(bar_row(name, time_text(self.t, seconds), share))
        self.lists.append(group)

    def _game_row(self, rom, name, seconds):
        row = Adw.ActionRow(use_markup=False, title=name, title_lines=2, activatable=rom is not None)
        cover = Gtk.Image(
            icon_name=PLACEHOLDER_ICON, pixel_size=COVER_SIZE // 2, margin_top=6, margin_bottom=6,
        )
        cover.set_size_request(COVER_SIZE, COVER_SIZE)
        row.add_prefix(cover)
        row.add_suffix(time_label(time_text(self.t, seconds)))
        if rom is not None:
            row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
            row.connect("activated", lambda _row: self.win.open_game_details(rom))

            def _show(texture):
                cover.set_from_paintable(texture)
                cover.set_pixel_size(COVER_SIZE)

            load_cover(self.win, rom, COVER_SIZE, _show)
        return row

    # ----- clearing -------------------------------------------------------
    def confirm_clear(self):
        t = self.t
        dialog = Adw.AlertDialog(heading=t("stats.clear.heading"), body=t("stats.clear.body"))
        dialog.add_response("cancel", t("dialog.cancel"))
        dialog.add_response("clear", t("stats.clear.confirm"))
        dialog.set_response_appearance("clear", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.connect("response", self._on_clear_response)
        self.dialog = dialog
        dialog.present(self.win)

    def _on_clear_response(self, _dialog, response):
        self.dialog = None
        if response != "clear":
            return
        self.win.play_sessions.clear()
        self.win.on_statistics_changed()
        self.win._toast(self.t("stats.cleared"))


def time_label(text):
    """A time beside a name. It may break between its words: in Tamil, with
    larger text, "1 h 30 min" alone is half a phone's screen."""
    return Gtk.Label(
        label=text, css_classes=["dim-label"], wrap=True, wrap_mode=Pango.WrapMode.WORD,
        justify=Gtk.Justification.RIGHT, xalign=1.0,
        # One line where there is room: else a row as tall as a cover breaks it.
        natural_wrap_mode=Gtk.NaturalWrapMode.NONE,
    )


def bar_row(name, time, share):
    """A name and its time over a bar, for a list of times to compare.

    The time is always there as text: the bar only repeats it, so it is
    hidden from screen readers, which hear "Monday, 1 h 20 min".
    """
    row = Adw.PreferencesRow(activatable=False)
    row.update_property([Gtk.AccessibleProperty.LABEL], [f"{name}, {time}"])
    line = Gtk.Box(spacing=12)
    line.append(Gtk.Label(label=name, xalign=0.0, hexpand=True, ellipsize=Pango.EllipsizeMode.END))
    line.append(time_label(time))
    box = Gtk.Box(
        orientation=Gtk.Orientation.VERTICAL, spacing=6,
        margin_top=12, margin_bottom=12, margin_start=12, margin_end=12,
    )
    box.append(line)
    box.append(Gtk.ProgressBar(fraction=share, accessible_role=Gtk.AccessibleRole.PRESENTATION))
    row.set_child(box)
    row.name, row.time, row.share = name, time, share
    return row
