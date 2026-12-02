"""The "Achievements" section of the game details dialog (issue 1026).

What RetroAchievements has for the game and what the user unlocked in it:
the count and points in the header, a progress bar, and one row per
achievement (badge, title, description, points, unlock date or "Locked",
hardcore said out loud). It draws from the cache at once and asks for a fresh
copy in the background; the refresh button asks again.
"""

import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk

from openemux.core import achievements_sync
from openemux.ui.icons import TROPHY_ICON
from openemux.ui.library_achievements import format_date

#: A badge beside its row, in pixels (RetroAchievements' are 64).
BADGE_SIZE = 44

#: Opening the dialog refreshes a list older than this.
STALE_SECONDS = 5 * 60


class AchievementsSection(Adw.PreferencesGroup):
    def __init__(self, win, rom, clock=time.time):
        super().__init__(title=win.t("achievements.details.title"))
        self.win = win
        self.t = win.t
        self.path = str(rom.get("path", ""))
        self._clock = clock
        self._rows = []
        self.badges = []
        #: Bumped on every redraw: badges still arriving for an older
        #: drawing are dropped, not put on the new rows.
        self._drawing = 0

        self.refresh_button = Gtk.Button.new_from_icon_name("view-refresh-symbolic")
        self.refresh_button.add_css_class("flat")
        self.refresh_button.set_valign(Gtk.Align.CENTER)
        self.refresh_button.set_tooltip_text(self.t("achievements.details.refresh"))
        self.refresh_button.update_property(
            [Gtk.AccessibleProperty.LABEL], [self.t("achievements.details.refresh")]
        )
        self.refresh_button.connect("clicked", lambda _b: self.refresh())
        self.spinner = Gtk.Spinner()
        suffix = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        suffix.append(self.spinner)
        suffix.append(self.refresh_button)
        self.set_header_suffix(suffix)

        self.bar = Gtk.ProgressBar()
        self.bar.add_css_class("achievements-details-bar")
        self.bar.set_margin_bottom(6)

        self.game_id, detail = win.achievements.details(self.path)
        if self.game_id is None:
            self.refresh_button.set_visible(False)
            self._message(self.t("achievements.details.none"))
            return
        self.show(detail)
        fetched = (detail or {}).get("fetched_at") or 0
        if detail is None or not 0 <= self._clock() - fetched < STALE_SECONDS:
            self.refresh()

    # ----- content ------------------------------------------------------------
    def _clear(self):
        self._drawing += 1
        for row in self._rows:
            self.remove(row)
        self._rows = []
        self.badges = []

    def _add(self, widget):
        self.add(widget)
        self._rows.append(widget)

    def _message(self, text):
        self._clear()
        self.set_description(None)
        row = Adw.ActionRow(title=text)
        row.set_title_lines(0)
        self._add(row)

    def show(self, detail):
        """Draw ``detail`` (the cached list), or "Loading..." while there is none."""
        if detail is None:
            self._message(self.t("achievements.details.loading"))
            return
        self._clear()
        items = detail.get("achievements") or []
        total = int(detail.get("total") or len(items))
        unlocked = int(detail.get("awarded") or 0)
        earned, points = achievements_sync.points(detail)
        self.set_description(
            self.t(
                "achievements.details.summary",
                unlocked=unlocked,
                total=total,
                earned=earned,
                points=points,
            )
        )
        if not items:
            self._message(self.t("achievements.details.none"))
            return
        self.bar.set_fraction(min(1.0, unlocked / total) if total else 0.0)
        self._add(self.bar)
        for item in items:
            self._add(self._row(item))
        drawing = self._drawing
        self.win.achievements.load_badges(
            items, lambda index, path: self._on_badge(index, path, drawing)
        )

    def _row(self, item):
        hardcore = bool(item.get("earned_hardcore"))
        when = item.get("earned_hardcore") or item.get("earned")
        row = Adw.ActionRow(title=item.get("title") or "")
        row.set_subtitle(item.get("description") or "")
        row.set_subtitle_lines(0)
        badge = Gtk.Image.new_from_icon_name(TROPHY_ICON)
        badge.set_pixel_size(BADGE_SIZE // 2)
        holder = Gtk.Box()
        holder.set_size_request(BADGE_SIZE, BADGE_SIZE)
        holder.set_valign(Gtk.Align.CENTER)
        holder.add_css_class("achievement-badge")
        badge.set_hexpand(True)
        holder.append(badge)
        row.add_prefix(holder)
        self.badges.append(holder)

        points_key = "achievements.details.points_hardcore" if hardcore else "achievements.details.points"
        facts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        facts.set_valign(Gtk.Align.CENTER)
        points = Gtk.Label(label=self.t(points_key, points=int(item.get("points") or 0)))
        points.set_xalign(1.0)
        points.add_css_class("caption-heading")
        facts.append(points)
        status = Gtk.Label(
            label=format_date(when) if when else self.t("achievements.details.locked")
        )
        status.set_xalign(1.0)
        status.add_css_class("caption")
        status.add_css_class("dim-label")
        facts.append(status)
        row.add_suffix(facts)
        if not when:
            row.add_css_class("achievement-locked")
        return row

    def _on_badge(self, index, path, drawing=None):
        if drawing is not None and drawing != self._drawing:
            return False
        if index >= len(self.badges):
            return False
        holder = self.badges[index]
        child = holder.get_first_child()
        if child is not None:
            holder.remove(child)
        picture = Gtk.Picture.new_for_filename(str(path))
        picture.set_size_request(BADGE_SIZE, BADGE_SIZE)
        picture.set_can_shrink(True)
        holder.append(picture)
        return False

    # ----- refresh ------------------------------------------------------------
    def refresh(self):
        """Ask RetroAchievements for the game's list again."""
        if self.game_id is None:
            return False
        started = self.win.achievements.refresh_game(self.path, on_done=self._on_refreshed)
        if started:
            self.refresh_button.set_sensitive(False)
            self.spinner.set_spinning(True)
        return started

    def _on_refreshed(self, ok):
        self.refresh_button.set_sensitive(True)
        self.spinner.set_spinning(False)
        _game_id, detail = self.win.achievements.details(self.path)
        if detail is not None:
            self.show(detail)
        elif not ok:
            self._message(self.t("achievements.details.failed"))
        if not ok and detail is not None:
            self.win._toast(self.t("achievements.toast.failed"), timeout=5)
