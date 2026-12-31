"""Statistics in Big Picture: play time by week, month and year (issue 1458).

Opened from a row at the top of Recent. The same lists as the desktop's page,
from the same source (``win.statistics``), in rows: LB and RB, or the chips,
change the period, and A on a game opens its details. Every row takes the
focus, with nothing to open on most, because that is how a pad scrolls.
Clearing the statistics is the desktop's.
"""

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk, Pango

from openemux.core.play_stats import PERIODS, WEEK
from openemux.ui.bigpicture.recent import THUMB, RecentRow
from openemux.ui.bigpicture.widgets import BigPage, Chip, empty_state, note, page_heading
from openemux.ui.icons import STATISTICS_ICON
from openemux.ui.save_history_ui import duration_text
from openemux.ui.statistics_page import (
    NOTHING_KEYS, PERIOD_KEYS, PLAYED_KEYS, load_cover, shares, slice_title, time_text,
)


class TimeRow(Gtk.Button):
    """A name and its time, over a bar when there are times to compare."""

    def __init__(self, name, time, share=None):
        super().__init__()
        self.name, self.time, self.share = name, time, share
        self.add_css_class("bp-row")
        self.add_css_class("flat")
        self.update_property([Gtk.AccessibleProperty.LABEL], [f"{name}, {time}"])
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, valign=Gtk.Align.CENTER)
        line = Gtk.Box(css_classes=["bp-row-content"])
        line.append(Gtk.Label(
            label=name, xalign=0.0, hexpand=True, ellipsize=Pango.EllipsizeMode.END,
            css_classes=["bp-row-title"],
        ))
        line.append(Gtk.Label(label=time, css_classes=["bp-row-value"]))
        column.append(line)
        if share is not None:
            column.append(
                Gtk.ProgressBar(fraction=share, accessible_role=Gtk.AccessibleRole.PRESENTATION)
            )
        self.set_child(column)


class StatisticsPage(BigPage):
    context = "bp-page"

    def __init__(self, shell):
        t = shell.win.t
        title = t("sidebar.statistics")
        super().__init__(shell, title, crumbs=[t("big_picture.recent.title"), title], tag="bp-statistics")
        self.period = WEEK
        self._drawn = None
        #: The game whose details were opened: B comes back to its row.
        self._opened_row = None
        self.chips = {}
        chips = Gtk.Box(spacing=12)
        for period in PERIODS:
            chip = Chip(t(PERIOD_KEYS[period]), on_activate=lambda period=period: self.show_period(period))
            chips.append(chip)
            self.chips[period] = chip
        self.body.append(chips)
        self.heading = page_heading("")
        self.rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        # Above the rows: under them, no focus would scroll down to it.
        self.since = note("")
        self.nothing = empty_state(STATISTICS_ICON, "")
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for child in (self.heading, self.nothing, self.since, self.rows):
            column.append(child)
        self.scroller = self.scrolled(column)
        self.body.append(self.scroller)

    def show_period(self, period):
        self.period = period
        self._opened_row = None
        self.refresh()
        self.scroller.get_vadjustment().set_value(0)
        self.focus_default()
        return True

    def step_section(self, delta):
        """LB and RB: the period before or after this one."""
        return self.show_period(PERIODS[(PERIODS.index(self.period) + delta) % len(PERIODS)])

    def refresh(self):
        """Count again; the rows, and the focus on one, stay when nothing changed."""
        source, t = self.win.statistics, self.win.t
        stats = source.load(self.period)
        games = source.games(stats)
        drawn = (stats, [(rom is None, name) for rom, name, _seconds in games], self.win.locale)
        if drawn == self._drawn:
            return
        self._drawn = drawn
        self._opened_row = None
        for period, chip in self.chips.items():
            chip.set_label(t(PERIOD_KEYS[period]))
            chip.set_current(period == self.period)
        self.heading.set_visible(bool(stats.seconds))
        self.heading.title_label.set_label(duration_text(t, stats.seconds))
        self.heading.subtitle_label.set_label(t(PLAYED_KEYS[self.period]))
        self.heading.subtitle_label.set_visible(True)
        self.nothing.set_visible(not stats.seconds)
        self.nothing.label.set_label(t(NOTHING_KEYS[self.period]))
        self.since.set_visible(stats.since is not None)
        if stats.since is not None:
            self.since.set_label(source.since_text(stats))

        while child := self.rows.get_first_child():
            self.rows.remove(child)
        if not stats.seconds:
            return
        self._add_bars("stats.group.time", [(slice_title(t, self.period, part), part.seconds) for part in stats.slices])
        self._add_title("stats.group.games")
        for rom, name, seconds in games:
            self.rows.append(self._game_row(rom, name, time_text(t, seconds)))
        self._add_bars("stats.group.consoles", source.consoles(stats))

    def _add_title(self, key):
        self.rows.append(Gtk.Label(
            label=self.win.t(key), xalign=0.0, margin_top=12, css_classes=["bp-section-title"],
        ))

    def _add_bars(self, title_key, lines):
        self._add_title(title_key)
        for (name, seconds), share in zip(lines, shares([seconds for _name, seconds in lines])):
            self.rows.append(TimeRow(name, time_text(self.win.t, seconds), share))

    def _game_row(self, rom, name, time):
        if rom is None:
            return TimeRow(name, time)
        row = RecentRow(rom, time, self.shell.open_details, title=name)
        row.connect("clicked", self._on_game_clicked)
        load_cover(self.win, rom, max(THUMB), row.picture.set_paintable)
        return row

    def _on_game_clicked(self, row):
        self._opened_row = row

    def focus_default(self):
        if self._opened_row is not None:
            return self._opened_row.grab_focus()
        return self.chips[self.period].grab_focus()

    def hints(self, g, t):
        pairs = [(g["consoles"], t("stats.period")), (g["back"], t("hints.back"))]
        focus = self.win.get_focus()
        if isinstance(focus, RecentRow):
            pairs.insert(0, (g["confirm"], t("big_picture.hints.details")))
        elif isinstance(focus, Chip):
            pairs.insert(0, (g["confirm"], t("big_picture.hints.pick")))
        return pairs


__all__ = ["StatisticsPage", "TimeRow"]
