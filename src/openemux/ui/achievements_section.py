"""The "Achievements" section of the game details dialog (issues 1026, 1040).

What RetroAchievements has for the game and what the user unlocked in it.
The details are the game's hub (issue 1040), so the section stays short: a
progress bar with the count and points under it, one row of as many badges
as fit its width (the latest unlocks first, then locked ones; issue 1072)
and "See All", which pushes the
whole list onto a page of its own inside the dialog: one row per achievement
(badge, title, description, points, unlock date or "Locked", hardcore said
out loud), with the refresh button in its header.

Issue 1380: the full list opens with the newest unlocks first, then the
locked ones in set order, like the badge row; a sort menu in its header also
offers the set's order and the rarest first, remembered for every game. Each
row says what share of players has the achievement (of hardcore players,
while the user plays in hardcore).

Both draw from the cache at once; the section asks for a fresh copy in the
background, and the refresh buttons ask again.

Issue 1172: a game with no achievements says why (an unsupported console,
not checked yet, a version RetroAchievements does not support, or a file it
does not know), lists the versions RA supports with their patch links, and
lets the user say which game a file is ("Find the game..."). A recognized
game shows its median time to beat, to complete and to master.
"""

import time
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Graphene", "1.0")
from gi.repository import Adw, Gio, GLib, Graphene, Gsk, Gtk

from openemux.core import achievements_match, achievements_order, achievements_sync
from openemux.core.achievements_order import unlocked_at
from openemux.core.retroachievements import hardcore_in_effect
from openemux.ui import library_achievements as library
from openemux.ui.icons import TROPHY_ICON
from openemux.ui.image_files import load_texture
from openemux.ui.library_achievements import compact_badges, format_date

#: A badge beside its row, in pixels (RetroAchievements' are 64).
BADGE_SIZE = 44

#: The least room between two badges in the section's row.
BADGE_GAP = 6

#: The most badges the section's row can hold: as many as fit the 524 px the
#: details' 560 px clamp leaves inside its margins (issue 1072). Fewer show
#: when the dialog is narrower.
MAX_BADGES = 10

#: Between the section's parts (progress, badges, See All): the gap
#: libadwaita leaves between a group's elements.
SECTION_SPACING = 12

#: Opening the dialog refreshes a list older than this.
STALE_SECONDS = 5 * 60

#: Whether an unrecognized file's hash shows under the versions RetroAchievements
#: supports (issue 1172), selectable, for a forum post.
SHOW_FILE_HASH = True

#: The full list's sorts, in the menu's order (issue 1380), with their words
#: (literal, so the i18n check sees them).
ORDER_KEYS = (
    (achievements_order.RECENT, "achievements.details.order_recent"),
    (achievements_order.SET, "achievements.details.order_set"),
    (achievements_order.RAREST, "achievements.details.order_rarest"),
)


def times_text(t, times):
    """``("Time to beat 5 h · Complete 18 h · Master 22 h", tooltip)``.

    A time RetroAchievements does not have is left out; ``("", "")`` when it
    has none (issue 1172).
    """
    times = times or {}
    parts = []
    for key, label in (
        (library.beat_key(), "achievements.time.beat"),
        ("complete", "achievements.time.complete"),
        ("master", "achievements.time.master"),
    ):
        value = library.duration_text(t, times.get(key))
        if value:
            parts.append(t(label, time=value))
    if not parts:
        return "", ""
    tooltip = t("achievements.time.tooltip")
    hardcore = library.duration_text(t, times.get("beat_hardcore"))
    if hardcore and not library.HARDCORE_TIME_TO_BEAT:
        tooltip = f"{tooltip} {t('achievements.time.tooltip_hardcore', time=hardcore)}"
    return " · ".join(parts), tooltip


def _hardcore(win):
    """Compare with hardcore players while the user plays in hardcore."""
    config = getattr(win, "config_manager", None)
    return hardcore_in_effect(getattr(config, "achievements", None))


def _plain_row(title, subtitle=""):
    """An action row showing ``title`` as text, never as markup."""
    row = Adw.ActionRow(title=title)
    row.set_use_markup(False)
    row.set_title_lines(0)
    if subtitle:
        row.set_subtitle(subtitle)
    return row


def _badge_holder():
    """A badge's slot: the trophy until the image arrives."""
    badge = Gtk.Image.new_from_icon_name(TROPHY_ICON)
    badge.set_pixel_size(BADGE_SIZE // 2)
    badge.set_hexpand(True)
    holder = Gtk.Box()
    holder.set_size_request(BADGE_SIZE, BADGE_SIZE)
    holder.set_valign(Gtk.Align.CENTER)
    # A border radius does not clip a widget's children: this does, so the
    # badge gets the class's rounded corners (issue 1379).
    holder.set_overflow(Gtk.Overflow.HIDDEN)
    holder.add_css_class("achievement-badge")
    holder.append(badge)
    return holder


def badge_slots(width, count, size=BADGE_SIZE, gap=BADGE_GAP):
    """The x of each badge that fits whole in ``width`` (issue 1072).

    As many of ``count`` as fit with at least ``gap`` between them. When the
    row is full, the first sits flush left, the last flush right and the
    leftover is spread between them, so the row ends at the group's edge
    with no partial badge; a game with fewer badges than that keeps them
    side by side from the left.
    """
    width, count = int(width), int(count)
    if width < size or count <= 0:
        return []
    fits = (width + gap) // (size + gap)
    if count < fits:
        return [index * (size + gap) for index in range(count)]
    if fits == 1:
        return [0]
    step = (width - size) / (fits - 1)
    return [round(index * step) for index in range(fits)]


class BadgeStrip(Gtk.Widget):
    """The section's row of badges: the ones that fit, edge to edge.

    Placed at allocation, so the count follows the dialog's width with no
    rebuild; the badges that do not fit are kept, unshown.
    """

    __gtype_name__ = "OpenEmuxAchievementBadgeStrip"

    def __init__(self):
        super().__init__()
        self.add_css_class("achievements-badge-strip")
        self.set_hexpand(True)
        self.badges = []

    def append(self, child):
        child.set_parent(self)
        self.badges.append(child)

    def shown(self):
        """The badges on screen at the last allocation."""
        return [badge for badge in self.badges if badge.get_child_visible()]

    def do_measure(self, orientation, for_size):
        size = BADGE_SIZE if self.badges else 0
        return size, size, -1, -1

    def do_size_allocate(self, width, height, baseline):
        slots = badge_slots(width, len(self.badges))
        top = max(0, (height - BADGE_SIZE) // 2)
        for index, badge in enumerate(self.badges):
            fits = index < len(slots)
            badge.set_child_visible(fits)
            if fits:
                # Measured first: GTK warns about a child allocated unmeasured.
                badge.measure(Gtk.Orientation.HORIZONTAL, -1)
                badge.measure(Gtk.Orientation.VERTICAL, BADGE_SIZE)
                where = Graphene.Point()
                where.init(slots[index], top)
                badge.allocate(BADGE_SIZE, BADGE_SIZE, -1, Gsk.Transform().translate(where))

    def do_dispose(self):
        for badge in self.badges:
            badge.unparent()
        self.badges = []
        Gtk.Widget.do_dispose(self)


def _summary(t, detail):
    items = detail.get("achievements") or []
    total = int(detail.get("total") or len(items))
    unlocked = int(detail.get("awarded") or 0)
    earned, points = achievements_sync.points(detail)
    text = t(
        "achievements.details.summary",
        unlocked=unlocked,
        total=total,
        earned=earned,
        points=points,
    )
    return text, (min(1.0, unlocked / total) if total else 0.0)


class _Badges:
    """Badge images arriving off the main thread for the current drawing.

    ``self.badges`` holds the slots, in the order the images were asked for;
    ``self._drawing`` is bumped on every redraw, so images still arriving for
    an older drawing are dropped, not put on the new slots.
    """

    def _load_badges(self, items):
        drawing = self._drawing
        self.win.achievements.load_badges(
            items, lambda index, path: self._on_badge(index, path, drawing)
        )

    def _on_badge(self, index, path, drawing=None):
        if drawing is not None and drawing != self._drawing:
            return False
        if index >= len(self.badges):
            return False
        texture = load_texture(path)
        if texture is None:
            # An image that cannot be read keeps the trophy.
            return False
        holder = self.badges[index]
        child = holder.get_first_child()
        if child is not None:
            holder.remove(child)
        # An image at a fixed pixel size, not a picture: a size request is
        # only a minimum, so a picture kept its 64 px and grew with a tall
        # row of the full list (issue 1379).
        badge = Gtk.Image.new_from_paintable(texture)
        badge.set_pixel_size(BADGE_SIZE)
        holder.append(badge)
        return False


class AchievementsSection(_Badges, Adw.PreferencesGroup):
    def __init__(self, win, rom, clock=time.time, on_see_all=None):
        super().__init__(title=win.t("achievements.details.title"))
        self.win = win
        self.t = win.t
        self.rom = rom
        self.path = str(rom.get("path", ""))
        self._clock = clock
        #: ``on_see_all(page)``: show the full list's page (the dialog pushes it).
        self.on_see_all = on_see_all
        self._rows = []
        self.badges = []
        self._drawing = 0
        #: The last list drawn, for the full page.
        self.detail = None
        #: The full list's page while it is open.
        self.list_page = None

        self.refresh_button = Gtk.Button.new_from_icon_name("view-refresh-symbolic")
        self.refresh_button.add_css_class("flat")
        self.refresh_button.set_valign(Gtk.Align.CENTER)
        self.refresh_button.set_tooltip_text(self.t("achievements.details.refresh"))
        self.refresh_button.update_property(
            [Gtk.AccessibleProperty.LABEL], [self.t("achievements.details.refresh")]
        )
        self.refresh_button.connect("clicked", lambda _b: self.refresh_all())
        self.spinner = Gtk.Spinner()
        suffix = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        suffix.append(self.spinner)
        suffix.append(self.refresh_button)
        self.set_header_suffix(suffix)

        # The progress first, the count and points under it.
        self.progress = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.bar = Gtk.ProgressBar()
        self.bar.add_css_class("achievements-details-bar")
        self.progress.append(self.bar)
        self.summary_label = Gtk.Label()
        self.summary_label.set_xalign(0.0)
        self.summary_label.set_wrap(True)
        self.summary_label.add_css_class("caption")
        self.summary_label.add_css_class("dim-label")
        self.progress.append(self.summary_label)
        # The median times under the count (issue 1172), hidden until known.
        self.times_label = Gtk.Label()
        self.times_label.set_xalign(0.0)
        self.times_label.set_wrap(True)
        self.times_label.add_css_class("caption")
        self.times_label.add_css_class("dim-label")
        self.times_label.set_visible(False)
        self.progress.append(self.times_label)

        self.game_id = None
        self.status = None
        #: The widgets of an unrecognized game's view, for the tests.
        self.version_rows = []
        self.pick_rows = []
        self.find_button = None
        self.not_this_button = None
        self.hash_label = None
        self.mismatch_label = None
        #: A library refresh asked for once while "Checking...".
        self._kicked = False
        win.achievements.add_listener(self._on_library_refreshed)
        self.draw_status()

    def draw_status(self):
        """Draw what the game has, or why it has nothing (issue 1172)."""
        status = self.status = self.win.achievements.status(self.rom)
        # A view drawn anew owns no fetch yet: one left from the view before
        # (another game picked) must not keep the spinner turning.
        self._sync_busy(False)
        if status is None:
            # Signed out while the dialog was open.
            self.game_id = None
            self.refresh_button.set_visible(False)
            self._message(self.t("achievements.details.none"))
            return
        kind = status.kind
        if kind == library.RECOGNIZED:
            self.refresh_button.set_visible(True)
            self.game_id, detail = self.win.achievements.details(self.path)
            self.show(detail)
            self._sync_times()
            fetched = (detail or {}).get("fetched_at") or 0
            if detail is None or not 0 <= self._clock() - fetched < STALE_SECONDS:
                self.refresh()
            self._fetch_times()
            return
        self.game_id = None
        self.refresh_button.set_visible(
            (kind == library.MISMATCH and status.game_id is not None) or kind == library.CHECK_FAILED
        )
        if kind == library.UNSUPPORTED:
            self._message(self.t("achievements.details.unsupported"))
        elif kind == library.CHECKING:
            self._message(self.t("achievements.details.checking"))
            if not self._kicked and not self.win.achievements.running:
                self._kicked = True
                self.win.achievements.start_refresh()
        elif kind == library.CHECK_FAILED:
            self._message(self.t("achievements.details.check_failed"))
        elif kind == library.MISMATCH:
            self._show_mismatch(status)
        else:
            self._show_unrecognized(status)

    def _on_library_refreshed(self):
        if self.status is not None and self.status.kind in (library.CHECKING, library.CHECK_FAILED):
            self.draw_status()

    # ----- an unrecognized file (issue 1172) ------------------------------------
    def _game_buttons(self, status):
        """"Find the game..." and, for a guess or a pick, "Not this game"."""
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.find_button = Gtk.Button(label=self.t("achievements.details.find"))
        self.find_button.connect("clicked", lambda _b: self.open_find())
        box.append(self.find_button)
        self.not_this_button = None
        if status.kind == library.MISMATCH:
            self.not_this_button = Gtk.Button(label=self.t("achievements.details.not_this_game"))
            self.not_this_button.connect("clicked", lambda _b: self.pick(0))
            box.append(self.not_this_button)
        return box

    def _hash_line(self, status):
        self.hash_label = None
        if not SHOW_FILE_HASH or not status.md5:
            return None
        self.hash_label = Gtk.Label(label=self.t("achievements.details.your_file", hash=status.md5))
        self.hash_label.set_xalign(0.0)
        self.hash_label.set_selectable(True)
        self.hash_label.set_wrap(True)
        self.hash_label.add_css_class("caption")
        self.hash_label.add_css_class("dim-label")
        return self.hash_label

    def _show_unrecognized(self, status):
        self._clear()
        self.version_rows = []
        self.pick_rows = []
        row = _plain_row(self.t("achievements.details.unrecognized"))
        self._add(row)
        self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=SECTION_SPACING)
        # The group sets its other widgets close under the row; a section's
        # gap, as between the parts of the other views.
        self.content.set_margin_top(SECTION_SPACING // 2)
        line = self._hash_line(status)
        if line is not None:
            self.content.append(line)
        self.content.append(self._game_buttons(status))
        self._add(self.content)

    def _show_mismatch(self, status, fetch=True):
        self._clear()
        self.version_rows = []
        self.pick_rows = []
        self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=SECTION_SPACING)
        self.mismatch_label = Gtk.Label()
        self.mismatch_label.set_xalign(0.0)
        self.mismatch_label.set_wrap(True)
        self.content.append(self.mismatch_label)
        rows = Gtk.ListBox()
        rows.add_css_class("boxed-list")
        rows.set_selection_mode(Gtk.SelectionMode.NONE)
        if status.game_id is None:
            # Several games by this name: the user says which.
            self.mismatch_label.set_label(self.t("achievements.details.mismatch_pick"))
            for game_id, title in status.games:
                row = _plain_row(title)
                row.set_activatable(True)
                row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
                row.connect("activated", lambda _r, gid=game_id: self.pick(gid))
                rows.append(row)
                self.pick_rows.append(row)
            self.content.append(rows)
        else:
            self.mismatch_label.set_label(
                self.t("achievements.details.mismatch", title=status.games[0][1])
            )
            entry = self.win.achievements.versions_for(status.game_id)
            if entry is None:
                self.mismatch_label.set_label(
                    self.mismatch_label.get_label() + "\n" + self.t("achievements.details.versions_loading")
                )
            else:
                versions = achievements_match.rank_versions(Path(self.path).name, entry[0])
                for version in versions:
                    row = self._version_row(version)
                    rows.append(row)
                    self.version_rows.append(row)
                if versions:
                    self.content.append(rows)
                else:
                    # No list to introduce.
                    self.mismatch_label.set_label(
                        self.t("achievements.details.mismatch_no_versions", title=status.games[0][1])
                    )
            if fetch and self.win.achievements.refresh_public(
                "versions", status.game_id, on_done=self._versions_callback(status.game_id)
            ):
                self._sync_busy(True)
        line = self._hash_line(status)
        if line is not None:
            self.content.append(line)
        self.content.append(self._game_buttons(status))
        self._add(self.content)

    def _version_row(self, version):
        url = version.get("patch_url") or ""
        row = _plain_row(
            version.get("name") or version.get("md5") or "",
            self.t("achievements.details.version_patch") if url else "",
        )
        if url:
            button = Gtk.Button(label=self.t("achievements.details.patch"))
            button.set_valign(Gtk.Align.CENTER)
            button.set_tooltip_text(url)
            button.connect("clicked", lambda _b: self.win._open_uri(url))
            row.add_suffix(button)
            row.patch_button = button
        return row

    def _versions_callback(self, game_id):
        return lambda ok: self._on_versions(ok, game_id)

    def _on_versions(self, ok, game_id):
        status = self.status
        if status is None or status.kind != library.MISMATCH or status.game_id != game_id:
            # An answer for a game the view moved on from: the view's own
            # fetch, if any, still runs and still owns the spinner.
            return
        self._sync_busy(False)
        if self.win.achievements.versions_for(status.game_id) is not None:
            # Redrawn from the cache, without asking again: the answer just came.
            self._show_mismatch(status, fetch=False)
        elif not ok:
            self.mismatch_label.set_label(
                self.t("achievements.details.mismatch", title=status.games[0][1])
                + "\n"
                + self.t("achievements.details.versions_failed")
            )

    def pick(self, game_id):
        """The user says which game the file is; 0 says none (issue 1172)."""
        self.win.achievements.link_game(self.path, game_id)
        self.draw_status()

    def open_find(self):
        """"Find the game...": search the console's list (issue 1172)."""
        dialog = FindGameDialog(self)
        dialog.present(self.get_root() or self.win)
        return dialog

    # ----- time to beat (issue 1172) ------------------------------------------------
    def _fetch_times(self, force=False):
        return self.win.achievements.refresh_public(
            "times", self.game_id, on_done=lambda _ok: self._sync_times(), force=force
        )

    def _sync_times(self):
        entry = self.win.achievements.times_for(self.game_id) if self.game_id is not None else None
        text, tooltip = times_text(self.t, entry[0] if entry else None)
        self.times_label.set_label(text)
        self.times_label.set_tooltip_text(tooltip or None)
        self.times_label.set_visible(bool(text))
        if self.list_page is not None:
            self.list_page.sync_times(text)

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
        row = Adw.ActionRow(title=text)
        row.set_title_lines(0)
        self._add(row)

    def show(self, detail):
        """Draw ``detail`` (the cached list), or "Loading..." while there is none."""
        if detail is None:
            self._message(self.t("achievements.details.loading"))
            return
        self.detail = detail
        self._clear()
        items = detail.get("achievements") or []
        if not items:
            self._message(self.t("achievements.details.none"))
            return
        text, fraction = _summary(self.t, detail)
        self.summary_label.set_label(text)
        self.bar.set_fraction(fraction)
        # One box in this order: the group puts its rows (See All) in a
        # boxed list above any other widget, which glued the bar under See
        # All (issue 1072). Progress, badges, then See All, a group's gap
        # apart.
        self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=SECTION_SPACING)
        parent = self.progress.get_parent()
        if parent is not None:
            parent.remove(self.progress)
        self.content.append(self.progress)

        self.strip = strip = BadgeStrip()
        shown = compact_badges(items, MAX_BADGES)
        hardcore = _hardcore(self.win)
        for item in shown:
            holder = _badge_holder()
            when = unlocked_at(item)
            title = item.get("title") or ""
            # The same rule as the full list's line (issue 1480).
            rare = achievements_order.is_rare(achievements_order.unlock_rate(item, detail, hardcore))
            if when:
                key = "achievements.details.badge_unlocked_rare" if rare else "achievements.details.badge_unlocked"
                label = self.t(key, title=title, date=format_date(when))
                if rare:
                    holder.add_css_class("achievement-badge-rare")
            else:
                key = "achievements.details.badge_locked_rare" if rare else "achievements.details.badge_locked"
                label = self.t(key, title=title)
                holder.add_css_class("achievement-badge-locked")
            holder.set_tooltip_text(label)
            holder.set_accessible_role(Gtk.AccessibleRole.IMG)
            holder.update_property([Gtk.AccessibleProperty.LABEL], [label])
            strip.append(holder)
            self.badges.append(holder)
        self.content.append(strip)

        total = int(detail.get("total") or len(items))
        self.see_all_row = Adw.ActionRow(
            title=self.t("achievements.details.see_all", total=total)
        )
        self.see_all_row.set_activatable(True)
        self.see_all_row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        self.see_all_row.connect("activated", lambda _r: self.open_list())
        see_all = Gtk.ListBox()
        see_all.add_css_class("boxed-list")
        see_all.set_selection_mode(Gtk.SelectionMode.NONE)
        see_all.append(self.see_all_row)
        self.content.append(see_all)
        self._add(self.content)
        self._load_badges(shown)

    def open_list(self):
        """"See All": the whole list, on a page of its own (issue 1040)."""
        if self.detail is None:
            return None
        self.list_page = AchievementsListPage(self)
        self.list_page.show(self.detail)
        self.list_page.sync_times(self.times_label.get_label() if self.times_label.get_visible() else "")
        self.list_page.sync_busy(self.spinner.get_spinning())
        if self.on_see_all is not None:
            self.on_see_all(self.list_page)
        return self.list_page

    # ----- refresh ------------------------------------------------------------
    def refresh(self):
        """Ask RetroAchievements for the game's list again; for a version it
        does not support, for the versions it does (issue 1172)."""
        status = self.status
        if status is not None and status.kind == library.CHECK_FAILED:
            started = self.win.achievements.start_refresh(force=True)
            self.draw_status()
            return started
        if status is not None and status.kind == library.MISMATCH and status.game_id is not None:
            started = self.win.achievements.refresh_public(
                "versions", status.game_id, on_done=self._versions_callback(status.game_id), force=True
            )
            if started:
                self._sync_busy(True)
            return started
        if self.game_id is None:
            return False
        started = self.win.achievements.refresh_game(self.path, on_done=self._on_refreshed)
        if started:
            self._sync_busy(True)
        return started

    def refresh_all(self):
        """The refresh buttons: the list, and the times with it."""
        started = self.refresh()
        if started and self.game_id is not None:
            self._fetch_times(force=True)
        return started

    def _sync_busy(self, busy):
        self.refresh_button.set_sensitive(not busy)
        self.spinner.set_spinning(busy)
        if self.list_page is not None:
            self.list_page.sync_busy(busy)

    def _on_refreshed(self, ok):
        self._sync_busy(False)
        _game_id, detail = self.win.achievements.details(self.path)
        if detail is not None:
            self.show(detail)
            if self.list_page is not None:
                self.list_page.show(detail)
        elif not ok:
            self._message(self.t("achievements.details.failed"))
        if not ok and detail is not None:
            self.win._toast(self.t("achievements.toast.failed"), timeout=5)


class AchievementsListPage(_Badges, Adw.NavigationPage):
    """Every achievement of the game, as the details listed them before 1040."""

    def __init__(self, section):
        super().__init__(title=section.t("achievements.details.title"))
        self.set_tag("achievements")
        self.section = section
        self.win = section.win
        self.t = section.t
        self._rows = []
        self.badges = []
        self._drawing = 0
        self._summary = ""
        self._times = ""

        toolbar = Adw.ToolbarView()
        # A custom theme paints this page like the details (issue 1011).
        toolbar.add_css_class("game-details-view")
        header = Adw.HeaderBar()
        header.set_title_widget(
            Adw.WindowTitle.new(
                self.t("achievements.details.title"), section.rom.get("name", "")
            )
        )
        self.refresh_button = Gtk.Button.new_from_icon_name("view-refresh-symbolic")
        self.refresh_button.set_tooltip_text(self.t("achievements.details.refresh"))
        self.refresh_button.update_property(
            [Gtk.AccessibleProperty.LABEL], [self.t("achievements.details.refresh")]
        )
        self.refresh_button.connect("clicked", lambda _b: section.refresh_all())
        header.pack_end(self.refresh_button)
        header.pack_end(self._build_order_menu())
        self.spinner = Gtk.Spinner()
        header.pack_end(self.spinner)
        toolbar.add_top_bar(header)

        #: The list last drawn, redrawn in another order from the sort menu.
        self.detail = None
        self.group = Adw.PreferencesGroup()
        # The bar above the group, not in it: the group puts anything that is
        # not a row after its list, which drew the bar under the last row
        # (issue 1381). Hidden until there is a list to measure.
        self.bar = Gtk.ProgressBar()
        self.bar.add_css_class("achievements-details-bar")
        self.bar.set_visible(False)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        body.append(self.bar)
        body.append(self.group)
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_vexpand(True)
        clamp = Adw.Clamp()
        clamp.set_maximum_size(560)
        clamp.set_margin_top(18)
        clamp.set_margin_bottom(24)
        clamp.set_margin_start(18)
        clamp.set_margin_end(18)
        clamp.set_child(body)
        scroller.set_child(clamp)
        toolbar.set_content(scroller)
        self.set_child(toolbar)

    def _build_order_menu(self):
        """The sort menu (issue 1380): radio items, like the library's "Sort by"."""
        config = getattr(self.win, "config_manager", None)
        self.order = achievements_order.normalize_order(
            config.get_achievements_order() if config is not None else None
        )
        self.order_action = Gio.SimpleAction.new_stateful(
            "order", GLib.VariantType.new("s"), GLib.Variant.new_string(self.order)
        )
        self.order_action.connect("change-state", self._on_order)
        actions = Gio.SimpleActionGroup()
        actions.add_action(self.order_action)
        self.insert_action_group("achievements", actions)
        menu = Gio.Menu()
        for order, key in ORDER_KEYS:
            menu.append(self.t(key), f"achievements.order::{order}")
        label = self.t("achievements.details.order")
        self.order_button = Gtk.MenuButton(icon_name="view-sort-descending-symbolic", menu_model=menu)
        self.order_button.set_tooltip_text(label)
        self.order_button.update_property([Gtk.AccessibleProperty.LABEL], [label])
        return self.order_button

    def _on_order(self, action, value):
        action.set_state(value)
        self.order = achievements_order.normalize_order(value.get_string())
        config = getattr(self.win, "config_manager", None)
        if config is not None:
            config.set_achievements_order(self.order)
        if self.detail is not None:
            self.show(self.detail)

    def sync_busy(self, busy):
        self.refresh_button.set_sensitive(not busy)
        self.spinner.set_spinning(busy)

    def show(self, detail):
        self.detail = detail
        self._drawing += 1
        for row in self._rows:
            self.group.remove(row)
        self._rows = []
        self.badges = []
        text, fraction = _summary(self.t, detail)
        self._summary = text
        self._describe()
        items = detail.get("achievements") or []
        if not items:
            # A refresh emptied the set while the page was open.
            row = Adw.ActionRow(title=self.t("achievements.details.none"))
            row.set_title_lines(0)
            self._add(row)
            self.bar.set_visible(False)
            return
        self.bar.set_fraction(fraction)
        self.bar.set_visible(True)
        hardcore = _hardcore(self.win)
        items = achievements_order.ordered(items, self.order, detail, hardcore)
        for item in items:
            self._add(self._row(item, achievements_order.unlock_rate(item, detail, hardcore), hardcore))
        self._load_badges(items)

    def sync_times(self, text):
        """The median times under the count (issue 1172)."""
        self._times = text or ""
        self._describe()

    def _describe(self):
        self.group.set_description("\n".join(part for part in (self._summary, self._times) if part))

    def _add(self, widget):
        self.group.add(widget)
        self._rows.append(widget)

    def _row(self, item, rate=None, hardcore_players=False):
        hardcore = bool(item.get("earned_hardcore"))
        when = unlocked_at(item)
        row = Adw.ActionRow(title=item.get("title") or "")
        row.set_subtitle(item.get("description") or "")
        row.set_subtitle_lines(0)
        holder = _badge_holder()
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
        said = [row.get_subtitle(), status.get_label()]
        if rate is not None:
            # How many players have it (issue 1380); hardcore players while
            # the user plays in hardcore.
            rate_key = "achievements.details.rate_hardcore" if hardcore_players else "achievements.details.rate"
            if achievements_order.is_rare(rate):
                # Rare (issue 1480): the word always, the ring only for
                # what the user earned.
                rate_key = (
                    "achievements.details.rate_rare_hardcore" if hardcore_players
                    else "achievements.details.rate_rare"
                )
                if when:
                    holder.add_css_class("achievement-badge-rare")
            share = Gtk.Label(label=self.t(rate_key, percent=achievements_order.rate_percent(rate)))
            share.set_xalign(1.0)
            share.add_css_class("caption")
            share.add_css_class("dim-label")
            facts.append(share)
            said.append(share.get_label())
        row.update_property(
            [Gtk.AccessibleProperty.DESCRIPTION], [". ".join(part for part in said if part)]
        )
        row.add_suffix(facts)
        if not when:
            row.add_css_class("achievement-locked")
        return row


class FindGameDialog(Adw.Dialog):
    """"Find the game...": the console's games with achievements, searched
    by title; picking one says the file is that game (issue 1172)."""

    def __init__(self, section):
        super().__init__(title=section.t("achievements.find.title"))
        self.section = section
        self.t = section.t
        self.set_content_width(420)
        self.set_content_height(480)
        self.rows = []
        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(Adw.HeaderBar())
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_margin_top(12)
        box.set_margin_bottom(12)
        box.set_margin_start(12)
        box.set_margin_end(12)
        self.entry = Gtk.SearchEntry()
        self.entry.set_placeholder_text(self.t("achievements.find.placeholder"))
        self.entry.update_property(
            [Gtk.AccessibleProperty.LABEL], [self.t("achievements.find.placeholder")]
        )
        box.append(self.entry)
        self.list = Gtk.ListBox()
        self.list.add_css_class("boxed-list")
        self.list.set_selection_mode(Gtk.SelectionMode.NONE)
        # As tall as its rows, not the whole dialog.
        self.list.set_valign(Gtk.Align.START)
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_vexpand(True)
        scroller.set_child(self.list)
        box.append(scroller)
        toolbar.set_content(box)
        self.set_child(toolbar)
        self.entry.set_text(achievements_match.plain_title(section.rom.get("name") or Path(section.path).stem))
        self.entry.connect("search-changed", lambda _e: self.search())
        self.search()

    def search(self):
        for row in self.rows:
            self.list.remove(row)
        self.rows = []
        found = self.section.win.achievements.search_games(self.section.status, self.entry.get_text())
        for game_id, title in found:
            row = _plain_row(title)
            row.set_activatable(True)
            row.connect("activated", lambda _r, gid=game_id: self.choose(gid))
            self.list.append(row)
            self.rows.append(row)
        if not found:
            row = _plain_row(self.t("achievements.find.none"))
            self.list.append(row)
            self.rows.append(row)
        return found

    def choose(self, game_id):
        self.close()
        self.section.pick(game_id)


class AchievementsSetupHint(Adw.PreferencesGroup):
    """The Achievements section while the library cannot show any (issue 1227).

    Signed out, or signed in without a Web API key: one line saying what is
    missing, and a button to the place in Settings that fixes it (the key row
    once signed in, the username before). Nothing is fetched.
    ``on_settings_closed()`` runs when the Settings it opened closes, so the
    details can put the real section in once the key is there.
    """

    def __init__(self, win, on_settings_closed=None):
        super().__init__(title=win.t("achievements.details.title"))
        self.win = win
        self.t = win.t
        self.on_settings_closed = on_settings_closed
        self.row = Adw.ActionRow()
        self.row.set_use_markup(False)
        self.row.set_title_lines(0)
        self.button = Gtk.Button(label=self.t("achievements.details.setup.open"))
        self.button.set_valign(Gtk.Align.CENTER)
        self.button.connect("clicked", lambda _b: self.open_settings())
        self.row.add_suffix(self.button)
        self.add(self.row)
        self.sync()

    def sync(self):
        """Say what is missing now: the key, or the account and the key."""
        signed_in = self.win.achievements.store.is_signed_in()
        key = "achievements.details.setup.key" if signed_in else "achievements.details.setup.sign_in"
        self.row.set_title(self.t(key))

    def open_settings(self):
        """Open Settings at RetroAchievements; returns the dialog (None in Big Picture)."""
        prefs = self.win._open_preferences(place="achievements")
        if prefs is not None and self.on_settings_closed is not None:
            prefs.connect("closed", lambda _d: self.on_settings_closed())
        return prefs
