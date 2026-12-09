"""The editable tabs of Game details: Game Info, Personal and File.

What the user knows about a game (issue 1023) used to be a dialog of its own,
then a page pushed over the details (issue 1072). Since issue 1082 it is part
of the details window, one tab per kind of fact, the way iTunes edited a
song. Issue 1086 sorted the facts out: Game Info describes the game (Title,
Game, Release and, behind a switch, the ROM hack it is), Personal holds the
user's own rating, play status (issue 1171) and notes, and File what the app knows about the file,
read-only, with Rename, Rename from Metadata, Show in folder and Delete.

Every field is optional. The title is stored apart from the file name; left
equal to the file name, nothing is stored. The file name can follow the
metadata (``core/rom_naming``): on request, or on every Save while the
"Rename the file when saving" setting is on.

ScreenScraper fills the form in (issue 1024). It asks before it replaces a
value the user typed, and fills the empty fields without asking. Nothing is
written until Save: the dialog keeps one pending edit for every tab.
"""

import logging
import threading
from datetime import datetime
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk

from openemux.core import hasher, identity, metadata_lookup, metadata_sources, play_status, rom_naming, rom_patches
from openemux.core.rom_actions import can_rename
from openemux.core.game_metadata import (
    FIELD_GROUPS,
    GROUP_GAME,
    GROUP_HACK,
    GROUP_RELEASE,
    GROUP_TITLE,
    HACK_FIELDS,
    RATINGS,
    clean_value,
    default_name,
    is_rom_hack,
)
from openemux.core.paths import display_text
from openemux.core.systems import get_supported_extensions, get_system_display_name
from openemux.ui.library_metadata import UNAVAILABLE_KEYS, lookup_outcome, open_unavailable_place

logger = logging.getLogger(__name__)

#: Group order and title key, as the Game Info tab and the bulk editor show
#: them. In the details the title group comes first, and the ROM hack group
#: is a row with a switch at the bottom (issue 1086).
GROUPS = (
    (GROUP_GAME, "metadata.group.game"),
    (GROUP_RELEASE, "metadata.group.release"),
    (GROUP_HACK, "metadata.group.hack"),
)


def _size_text(size):
    """Bytes as a person reads them: "16.0 MB"."""
    value = float(size or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return ""  # pragma: no cover - the loop always returns at "GB"


def _start_thread(target, *args):
    threading.Thread(target=target, args=args, daemon=True).start()


class RatingStars(Gtk.Box):
    """Five star buttons: the game's rating (issue 1082), clickable.

    Each star is a button a keyboard reaches; the one pressed sets the rating
    to its number, and pressing the star of the rating in place takes it
    back to unrated. ``on_pick(rating)`` is called with the new rating.
    """

    def __init__(self, t, rating="", on_pick=None):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self.set_valign(Gtk.Align.CENTER)
        self.add_css_class("rating-stars")
        self._on_pick = on_pick
        self.rating = rating if rating in RATINGS else ""
        self.star_buttons = []
        for value in RATINGS:
            button = Gtk.Button()
            button.add_css_class("flat")
            button.add_css_class("circular")
            button.set_tooltip_text(t("details.rating.value", value=value))
            button.update_property(
                [Gtk.AccessibleProperty.LABEL], [t("details.rating.value", value=value)]
            )
            button.connect("clicked", lambda _b, v=value: self.pick(v))
            self.append(button)
            self.star_buttons.append(button)
        self.show_rating(self.rating)

    def pick(self, value):
        """A star was pressed: its rating, or none when it is the current one."""
        rating = "" if value == self.rating else value
        if self._on_pick is not None:
            self._on_pick(rating)

    def show_rating(self, rating):
        self.rating = rating if rating in RATINGS else ""
        filled = int(self.rating) if self.rating else 0
        for index, button in enumerate(self.star_buttons, start=1):
            button.set_icon_name("starred-symbolic" if index <= filled else "non-starred-symbolic")
            if index <= filled:
                button.add_css_class("rating-star-on")
            else:
                button.remove_css_class("rating-star-on")


class RatingRow(Adw.ActionRow):
    """The rating row of the Personal tab: the stars and a clear button."""

    def __init__(self, t, rating="", on_changed=None):
        super().__init__(title=t("metadata.field.rating"))
        self.t = t
        self._on_changed = on_changed
        self.rating = rating if rating in RATINGS else ""
        self.stars = RatingStars(t, self.rating, on_pick=self.set_rating)
        self.star_buttons = self.stars.star_buttons
        self.clear_button = Gtk.Button.new_from_icon_name("edit-clear-symbolic")
        self.clear_button.add_css_class("flat")
        self.clear_button.set_valign(Gtk.Align.CENTER)
        self.clear_button.set_tooltip_text(t("details.rating.clear"))
        self.clear_button.update_property(
            [Gtk.AccessibleProperty.LABEL], [t("details.rating.clear")]
        )
        self.clear_button.connect("clicked", lambda _b: self.set_rating(""))
        self.add_suffix(self.stars)
        self.add_suffix(self.clear_button)
        self._sync()

    def set_rating(self, rating):
        rating = rating if rating in RATINGS else ""
        if rating == self.rating:
            return
        self.rating = rating
        self._sync()
        if self._on_changed is not None:
            self._on_changed()

    def _sync(self):
        self.stars.show_rating(self.rating)
        self.clear_button.set_sensitive(bool(self.rating))
        self.set_subtitle(
            self.t("details.rating.value", value=self.rating)
            if self.rating
            else self.t("details.rating.none")
        )


class StatusRow(Adw.ComboRow):
    """The play status row of the Personal tab (issue 1171): no status, or
    one of :data:`play_status.STATUSES`."""

    def __init__(self, t, status="", on_changed=None):
        super().__init__(title=t("metadata.field.status"))
        self._on_changed = on_changed
        self.choices = ("",) + play_status.STATUSES
        self.set_model(Gtk.StringList.new([t(play_status.label_key(s)) for s in self.choices]))
        self.set_status(status)
        self.connect("notify::selected", self._on_selected)

    @property
    def status(self):
        selected = self.get_selected()
        return self.choices[selected] if 0 <= selected < len(self.choices) else ""

    def set_status(self, status):
        self.set_selected(self.choices.index(play_status.clean(status)))

    def _on_selected(self, *_args):
        if self._on_changed is not None:
            self._on_changed()


class StatusOfferRow(Adw.ActionRow):
    """"RetroAchievements says Beaten (2026-03-03)", with "Use it" (issue
    1171): shown when an award is ahead of the status the user chose."""

    def __init__(self, t, on_use):
        super().__init__()
        self.t = t
        self.suggested = ""
        self.icon = Gtk.Image.new_from_icon_name(play_status.ICONS[play_status.MASTERED])
        self.add_prefix(self.icon)
        self.use_button = Gtk.Button(label=t("details.status.use"))
        self.use_button.set_valign(Gtk.Align.CENTER)
        self.use_button.connect("clicked", lambda _b: on_use(self.suggested))
        self.add_suffix(self.use_button)
        self.set_visible(False)

    def offer(self, suggested, date):
        """Show ``suggested`` (a status) and the award's ``date``; "" hides it."""
        self.suggested = suggested
        self.set_visible(bool(suggested))
        if not suggested:
            return
        self.icon.set_from_icon_name(play_status.ICONS[suggested])
        status = self.t(play_status.label_key(suggested))
        self.set_title(self.t("details.status.offer", status=status))
        self.set_subtitle(status_date(date))


def status_date(value):
    """A stored status or award date as the app shows a day elsewhere:
    ``2026-03-03T21:28:49+00:00`` -> ``03/03/2026``. Text that is not a
    date is shown as it is."""
    day = str(value or "").strip().split(" ", 1)[0].split("T", 1)[0]
    try:
        return datetime.strptime(day, "%Y-%m-%d").strftime("%d/%m/%Y")
    except ValueError:
        return day


class GameDetailsForm:
    """The form behind the editable tabs. Mixed into the details dialog."""

    def _init_form(self, lookup_runner=None):
        self.store = self.win.game_metadata
        self.path = str(self.rom["path"])
        #: ``lookup_runner(target, *args)`` starts a thread; tests run inline.
        self._run = lookup_runner or _start_thread
        self._hashes_started = False
        #: The dump check shown in the File tab (issue 1211).
        self.identity_answer = None
        self._closed = False
        self.rows = {}
        #: The lookup's "replace what you typed?" question while it is open.
        self.lookup_question = None
        #: What the last lookup put in the form, ``{field: (value, source
        #: id)}``: on Save, the fields still holding it are the source's
        #: (issue 1217).
        self._looked_up = {}
        #: The source of each field of the answer being put in the form.
        self._incoming_sources = {}

    # ----- building ---------------------------------------------------------
    def _with_patch_defaults(self, current):
        """A ROM patch's fields before the user saved any (issue 1169): it is
        a ROM hack, and its base game is its base ROM's title."""
        info = self.rom.get("patch") if isinstance(self.rom.get("patch"), dict) else None
        if info is None:
            return current
        current = dict(current)
        if not is_rom_hack(current):
            current["rom_hack"] = "1"
        base = info.get("base") or ""
        if not current.get("base_game") and base:
            current["base_game"] = self.store.title(base) or rom_naming.base_title(
                info.get("base_name") or Path(base).stem
            )
        return current

    def _build_info_page(self):
        current = self._with_patch_defaults(self.store.get(self.path))
        page = Adw.PreferencesPage()
        page.add(self._build_title(current))
        for group_id, title_key in GROUPS:
            if group_id != GROUP_HACK:
                page.add(self._build_group(group_id, title_key, current))
        page.add(self._build_hack(current))
        return page

    def _build_personal_page(self):
        current = self.store.get(self.path)
        page = Adw.PreferencesPage()
        group = Adw.PreferencesGroup()
        self.rating_row = RatingRow(self.t, current.get("rating", ""), self._form_changed)
        group.add(self.rating_row)
        self.status_row = StatusRow(self.t, current.get("status", ""), self._on_status_changed)
        group.add(self.status_row)
        self.status_offer_row = StatusOfferRow(self.t, self.status_row.set_status)
        group.add(self.status_offer_row)
        self.sync_status_offer()
        page.add(group)
        page.add(self._build_notes(current.get("notes", "")))
        return page

    def _on_status_changed(self):
        self.sync_status_offer()
        self._form_changed()

    def sync_status_offer(self):
        """Offer RetroAchievements' award when it is ahead of the status in
        the form (issue 1171); hidden otherwise."""
        award = self.win.achievements.award_for(self.path)
        suggested = play_status.award_status(award[0]) if award else ""
        if not play_status.offers(self.status_row.status, suggested):
            suggested = ""
        self.status_offer_row.offer(suggested, award[1] if award else "")

    def _build_file_page(self):
        page = Adw.PreferencesPage()
        page.add(self._build_file())
        if rom_patches.patch_status(self.rom) is not None:
            page.add(self._build_patch())
        page.add(self._build_file_actions())
        return page

    # ----- a ROM patch's base ROM (issue 1169) ---------------------------------
    def _build_patch(self):
        """Which ROM the patch plays: found automatically, or picked here."""
        group = Adw.PreferencesGroup(
            title=self.t("patch.group.title"), description=self.t("patch.group.description")
        )
        self._patch_roms = [
            rom for rom in self.win.playlist_manager.load_playlist(self.rom["console"])
            if not rom.get("patch")
        ]
        names = [self.t("patch.base.automatic")] + [rom["name"] for rom in self._patch_roms]
        self.base_row = Adw.ComboRow(title=self.t("patch.base.title"), model=Gtk.StringList.new(names))
        self.base_row.set_expression(Gtk.PropertyExpression.new(Gtk.StringObject, None, "string"))
        self.base_row.set_enable_search(True)
        # Anywhere in the name ("kart" finds "Super Mario Kart"); libadwaita
        # before 1.6 matches only the start.
        if hasattr(self.base_row, "set_search_match_mode"):
            self.base_row.set_search_match_mode(Gtk.StringFilterMatchMode.SUBSTRING)
        pick = self.win.patch_bases.get(self.path) or {}
        paths = [rom["path"] for rom in self._patch_roms]
        if pick.get("base") in paths:
            self.base_row.set_selected(paths.index(pick["base"]) + 1)
        self.base_row.connect("notify::selected", lambda *_a: self._on_base_selected())
        group.add(self.base_row)
        self.patch_status_row = self._fact_row(group, "patch.status.title", "")
        self._sync_patch_status()
        return group

    def _on_base_selected(self):
        console = self.rom["console"]
        extensions = get_supported_extensions(console)
        index = self.base_row.get_selected()
        base = self._patch_roms[index - 1]["path"] if index > 0 else None
        self.win.patch_bases.set(self.path, base, extensions)
        found = rom_patches.find_base(
            self.path, self._patch_roms, self.win.patch_bases.get(self.path), extensions
        )
        self.rom["patch"] = {
            **self.rom["patch"],
            "base": found["path"] if found else "",
            "base_name": found["name"] if found else "",
        }
        self._sync_patch_status()
        # The library and its index learn the new base from a scan.
        self.win._rescan_single_console(console)

    def _sync_patch_status(self):
        info = self.rom["patch"]
        base = info.get("base")
        extensions = get_supported_extensions(self.rom["console"])
        if base and rom_patches.fits_base(self.path, base, extensions):
            text = self.t("patch.status.ready", name=info.get("base_name") or Path(base).stem)
            if rom_patches.strips_header(self.path, base, extensions):
                text = f"{text}\n{self.t('patch.status.header')}"
        else:
            # Missing, or picked by hand and not the ROM a .bps/.ups names.
            requirement = rom_patches.source_requirement(self.path)
            if requirement is None:
                text = self.t("patch.status.missing")
            else:
                key = "patch.status.wrong_base" if base else "patch.status.missing_crc"
                text = self.t(key, crc=requirement.crc32, size=_size_text(requirement.size))
        self.patch_status_row.set_subtitle(text)

    def _file_name(self):
        return display_text(self.rom.get("name", ""))

    def _default_title(self):
        """What the Title row shows when the user gave none: the file's name,
        or an arcade set's title (issue 1142)."""
        return display_text(default_name(self.rom))

    def _build_title(self, current):
        """Title and Subtitle, with the lookup's button in the group's header
        (issue 1086): it takes no row, and is found without scrolling."""
        group = Adw.PreferencesGroup(title=self.t("details.group.title"))
        self.title_group = group
        self.lookup_button = Gtk.Button()
        self.lookup_button.set_valign(Gtk.Align.CENTER)
        self.lookup_button.connect("clicked", lambda _b: self._on_lookup_clicked())
        group.set_header_suffix(self.lookup_button)
        row = Adw.EntryRow(title=self.t("metadata.field.title"))
        # The file's name until the user types another (issue 1082).
        row.set_text(current.get("title") or self._default_title())
        row.connect("changed", lambda _r: self._form_changed())
        group.add(row)
        self.rows["title"] = row
        for field in (name for name, group_id in FIELD_GROUPS if group_id == GROUP_TITLE):
            if field != "title":
                group.add(self._entry_row(field, current))
        self._sync_lookup_status()
        return group

    def _entry_row(self, field, current):
        row = Adw.EntryRow(title=self.t(f"metadata.field.{field}"))
        row.set_text(current.get(field, ""))
        row.connect("changed", lambda _r: self._form_changed())
        self.rows[field] = row
        return row

    def _build_group(self, group_id, title_key, current):
        group = Adw.PreferencesGroup(title=self.t(title_key))
        for field in (name for name, group in FIELD_GROUPS if group == group_id):
            group.add(self._entry_row(field, current))
        return group

    def _build_hack(self, current):
        """The ROM hack row: a switch, off and collapsed for most games; on,
        it shows the hack's four fields (issue 1086)."""
        group = Adw.PreferencesGroup()
        self.hack_row = Adw.ExpanderRow(title=self.t("metadata.group.hack.row"))
        self.hack_row.set_subtitle(self.t("metadata.group.hack.subtitle"))
        self.hack_row.set_show_enable_switch(True)
        hack = is_rom_hack(current)
        self.hack_row.set_enable_expansion(hack)
        self.hack_row.set_expanded(hack)
        for field in HACK_FIELDS:
            self.hack_row.add_row(self._entry_row(field, current))
        self.hack_row.connect("notify::enable-expansion", lambda *_a: self._on_hack_toggled())
        group.add(self.hack_row)
        return group

    def is_hack(self):
        """Whether the ROM hack switch is on."""
        return self.hack_row.get_enable_expansion()

    def set_hack(self, hack):
        """Turn the ROM hack switch on or off, as the store or a lookup says."""
        self.hack_row.set_enable_expansion(bool(hack))
        self.hack_row.set_expanded(bool(hack))

    def _on_hack_toggled(self):
        if self.is_hack():
            self.hack_row.set_expanded(True)
            if not self._building:
                self._take_hack_version()
        self._form_changed()

    def _take_hack_version(self):
        """The switch was just turned on: a version in the file name is the
        hack's (issue 1086). It fills an empty Hack version and, when Release
        > Version holds that same version, it moves rather than stays there."""
        version = rom_naming.hack_version_from_file_name(Path(self.path).stem) or (
            rom_naming.hack_version_from_file_name(self._file_name())
        )
        if not version:
            return
        release = self.rows["version"].get_text().strip()
        if not self.rows["hack_version"].get_text().strip():
            self.rows["hack_version"].set_text(version)
        if release.lstrip("vV") == version.lstrip("vV"):
            self.rows["version"].set_text("")

    def _build_notes(self, text):
        group = Adw.PreferencesGroup(title=self.t("metadata.field.notes"))
        self.notes_view = Gtk.TextView()
        self.notes_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.notes_view.set_top_margin(10)
        self.notes_view.set_bottom_margin(10)
        self.notes_view.set_left_margin(12)
        self.notes_view.set_right_margin(12)
        self.notes_view.set_size_request(-1, 240)
        self.notes_view.get_buffer().set_text(text)
        self.notes_view.get_buffer().connect("changed", lambda _b: self._form_changed())
        self.notes_view.update_property(
            [Gtk.AccessibleProperty.LABEL], [self.t("metadata.field.notes")]
        )
        frame = Gtk.Frame()
        frame.add_css_class("card")
        frame.set_child(self.notes_view)
        group.add(frame)
        return group

    def _fact_row(self, group, title_key, value):
        row = Adw.ActionRow(title=self.t(title_key), subtitle=value)
        row.add_css_class("property")
        row.set_subtitle_selectable(True)
        group.add(row)
        return row

    def _build_file(self):
        group = Adw.PreferencesGroup(title=self.t("metadata.group.file"))
        rom = self.rom
        self._fact_row(group, "metadata.fact.console", get_system_display_name(rom["console"]))
        self.file_row = self._fact_row(group, "metadata.fact.file", self._file_name())
        self.path_row = self._fact_row(group, "details.fact.path", display_text(self.path))
        try:
            size = Path(self.path).stat().st_size
        except OSError:
            size = None
        self._fact_row(
            group,
            "metadata.fact.size",
            _size_text(size) if size is not None else self.t("metadata.fact.unknown"),
        )
        self.crc_row = self._fact_row(group, "metadata.fact.crc32", self.t("metadata.fact.calculating"))
        self.md5_row = self._fact_row(group, "metadata.fact.md5", self.t("metadata.fact.calculating"))
        self.sha1_row = self._fact_row(group, "metadata.fact.sha1", self.t("metadata.fact.calculating"))
        self._build_dump_rows(group)
        played = self.win.play_history.last_played(self.path)
        self._fact_row(
            group,
            "metadata.fact.last_played",
            datetime.fromtimestamp(played).strftime("%Y-%m-%d %H:%M")
            if played
            else self.t("metadata.fact.never"),
        )
        return group

    # ----- the dump check (issue 1211) ---------------------------------------
    def _build_dump_rows(self, group):
        """"Dump" (verified, not recognized, not checked...) and, for a
        verified one, "Identified as" with the dump's proper name. Neither
        for a game not identified at all (arcade)."""
        self.dump_row = self._fact_row(group, "metadata.fact.dump", "")
        self.identified_row = self._fact_row(group, "metadata.fact.identified_as", "")
        library = getattr(self.win, "identity", None)
        answer = library.status(self.rom) if library is not None else None
        self._show_identity(answer)

    def _show_identity(self, answer):
        if self._closed:
            return
        self.identity_answer = answer
        self.dump_row.set_visible(answer is not None)
        verified = answer is not None and answer.status == identity.VERIFIED
        self.identified_row.set_visible(verified)
        if answer is None:
            return
        self.dump_row.set_subtitle(self._dump_text(answer))
        self.identified_row.set_subtitle(answer.name if verified else "")

    def _dump_text(self, answer):
        if answer.status == identity.VERIFIED:
            source = self.t(f"identity.source.{answer.source}") if answer.source else ""
            return self.t("identity.status.verified", source=source)
        if answer.status == identity.UNKNOWN:
            if is_rom_hack(self.store.get(self.path)):
                return self.t("identity.status.rom_hack")
            return self.t("identity.status.unknown")
        if answer.status == identity.PENDING:
            return self.t("identity.status.checking")
        return self.t("identity.status.not_checked")

    def _start_identity_check(self):
        """Read the game now when nothing was read yet: the pass after a scan
        may not have reached it."""
        library = getattr(self.win, "identity", None)
        answer = self.identity_answer
        if library is None or answer is None or answer.status != identity.PENDING:
            return False
        library.check(self.rom, self._show_identity)
        return True

    def _build_file_actions(self):
        group = Adw.PreferencesGroup()
        self.reveal_row = self._action_row(
            group, "context.reveal", "folder-open-symbolic",
            lambda: self.win._reveal_rom_in_files(self.rom),
        )
        self.rename_row = self._action_row(
            group, "context.rename", "document-edit-symbolic",
            lambda: self.leave(lambda: self.win._rename_rom_from_ui(self.rom)),
        )
        # The file name built from the metadata (issue 1086), shown before
        # anything is renamed and editable in the rename dialog.
        self.rename_metadata_row = self._action_row(
            group, "details.rename_metadata", "document-edit-symbolic",
            self.rename_from_metadata,
        )
        self.rename_on_save_row = Adw.SwitchRow(
            title=self.t("details.rename_on_save.title"),
            subtitle=self.t("details.rename_on_save.subtitle"),
        )
        self.rename_on_save_row.set_active(self.config.get_rename_on_save())
        self.rename_on_save_row.connect(
            "notify::active",
            lambda row, _p: self.config.set_rename_on_save(row.get_active()),
        )
        group.add(self.rename_on_save_row)
        # An arcade set keeps its set name; its title is edited above (issue 1142).
        renamable = can_rename(self.rom)
        for row in (self.rename_row, self.rename_metadata_row, self.rename_on_save_row):
            row.set_visible(renamable)
        self.delete_row = self._action_row(
            group, "context.delete", "user-trash-symbolic",
            lambda: self.leave(lambda: self.win._confirm_delete_roms([self.rom])),
        )
        self.delete_row.add_css_class("error")
        return group

    # ----- the file name from the metadata ------------------------------------
    def name_from_form(self):
        """The file name (no extension) the form's metadata builds, or ""."""
        values = self.metadata_values()
        return rom_naming.name_from_metadata(Path(self.path).stem, values)

    def _sync_rename_preview(self):
        """Rename from Metadata says the name it would give, and is off when
        that is the name the file already has."""
        name = self.name_from_form()
        current = Path(self.path).stem
        self.rename_metadata_row.set_subtitle(name or self.t("details.rename_metadata.none"))
        self.rename_metadata_row.set_sensitive(bool(name) and name != current)

    def rename_from_metadata(self):
        """The rename dialog, prefilled with the name the metadata builds.

        Like Rename, it leaves the details first (asking about unsaved edits,
        which Save keeps and so go into the name)."""
        def ask():
            name = rom_naming.name_from_metadata(
                Path(self.path).stem, self.store.get(self.path)
            )
            if name == Path(self.path).stem:
                # Saving on the way out already renamed it to that.
                return
            self.win._rename_rom_from_ui(
                self.rom, name=name or None, heading_key="details.rename_metadata.heading"
            )

        return self.leave(ask)

    # ----- the file's checksums ---------------------------------------------
    def start_hashes(self):
        """Read the file's CRC32 and MD5, once: a multi-GB disc image takes a
        while, so only when the File tab is first shown."""
        if self._hashes_started:
            return False
        self._hashes_started = True
        self._run(self._hash_worker)
        self._start_identity_check()
        return True

    def _hash_worker(self):
        extensions = get_supported_extensions(self.rom["console"])
        found = hasher.rom_identity(self.path, extensions)
        sha1 = hasher.rom_sha1(self.path, extensions)
        GLib.idle_add(self._show_hashes, found.crc32, found.md5, sha1)

    def _show_hashes(self, crc32, md5, sha1=None):
        if self._closed:
            return False
        unknown = self.t("metadata.fact.unknown")
        self.crc_row.set_subtitle(crc32 or unknown)
        self.md5_row.set_subtitle(md5 or unknown)
        self.sha1_row.set_subtitle(sha1 or unknown)
        return False

    # ----- the lookup -------------------------------------------------------
    def _lookup_settings(self):
        return self.win.config_manager.get_cover_sync_settings()

    def _sync_lookup_status(self):
        """The button says "Look Up" for a game never looked up and "Look Up
        Again" after (issue 1086); the outcome is the Title group's line."""
        records = self.store.lookup(self.path) or {}
        self.lookup_button.set_label(
            self.t("metadata.lookup.again" if records else "metadata.lookup.run")
        )
        self.lookup_button.set_tooltip_text(self.t("metadata.lookup.hint"))
        reason = metadata_lookup.unavailable_reason(self._lookup_settings())
        # Clickable either way: when the lookup cannot run, the click opens
        # Settings where it is fixed, and the subtitle says what is missing.
        self.lookup_button.set_sensitive(True)
        if reason is not None:
            self.title_group.set_description(self.t(UNAVAILABLE_KEYS[reason]))
            return
        self.title_group.set_description(lookup_outcome(self.t, records, self._lookup_settings()))

    def _on_lookup_clicked(self):
        """Look the game up, or, when it cannot be, go to where that is fixed."""
        reason = metadata_lookup.unavailable_reason(self._lookup_settings())
        if reason is None:
            self.start_lookup()
            return
        prefs = open_unavailable_place(self.win, reason)
        if prefs is not None:
            # Back from Settings, the row says whether it can run now.
            prefs.connect("closed", self._on_settings_closed)

    def _on_settings_closed(self, _prefs):
        if not self._closed:
            self._sync_lookup_status()

    def start_lookup(self):
        """Look this game up again, off the UI thread.

        The answer goes into the form and is only kept when the user saves.
        """
        self.lookup_button.set_sensitive(False)
        self.title_group.set_description(self.t("metadata.lookup.running"))
        self._run(self._lookup_worker, self._lookup_settings(), self.is_hack())

    def _lookup_worker(self, settings, hack=False):
        try:
            fields, record = metadata_lookup.fetch_fields(
                self.rom, settings, hack=hack, ids=self.store.ids(self.path)
            )
        except Exception:  # noqa: BLE001 - a lookup never takes the dialog down
            logger.exception("metadata lookup failed: rom=%s", self.rom.get("name"))
            fields, record = {}, None
        GLib.idle_add(self._on_lookup_done, fields, record)

    def _form_value(self, field):
        if field == "notes":
            buffer = self.notes_view.get_buffer()
            return buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False)
        return self.rows[field].get_text()

    def _set_form_value(self, field, value):
        if field == "notes":
            self.notes_view.get_buffer().set_text(value)
        else:
            self.rows[field].set_text(value)

    def _put_value(self, field, value):
        """Show a stored value in its row (the title falls back to the file name)."""
        if field == "title":
            self.rows["title"].set_text(value or self._default_title())
        elif field == "rom_hack":
            self.set_hack(value == "1")
        elif field == "rating":
            self.rating_row.set_rating(value)
        elif field == "status":
            self.status_row.set_status(value)
        else:
            self._set_form_value(field, value)

    def _on_lookup_done(self, fields, record):
        if record is not None:
            # The outcome and the ids found are the app's own record, not
            # the user's data: kept now. The fields wait for Save.
            self.store.merge_lookup(self.path, {}, lookup=record)
        if self._closed:
            return False
        self._sync_lookup_status()
        if fields.get("rom_hack") == "1" and not self.is_hack():
            # ScreenScraper or the file name says it is a hack (issue 1086).
            self._building = True
            try:
                self.set_hack(True)
            finally:
                self._building = False
            self._form_changed()
        incoming = {
            field: clean_value(field, value)
            for field, value in fields.items()
            if field == "notes" or (field in self.rows and field != "title")
        }
        by_field = (record or {}).get("fields") or {}
        self._incoming_sources = {field: by_field.get(field, "") for field in incoming}
        stored = self.store.get(self.path)
        given = self.store.sources(self.path)
        typed = [
            field
            for field, value in incoming.items()
            if value
            and self._form_value(field).strip() not in ("", value)
            # A value a source gave, untouched since, is the source's to
            # update (issue 1217): only what the user typed is asked about.
            and not (field in given and self._form_value(field) == stored.get(field, ""))
        ]
        if not typed:
            self._fill_from_lookup(incoming, replace=False)
            return False
        # A value the user typed is theirs: replacing it is asked (issue 1082).
        self.lookup_question = dialog = Adw.AlertDialog(
            heading=self.t("metadata.lookup.confirm.typed"),
            body=self.t("metadata.lookup.confirm.fields", count=len(typed)),
        )
        dialog.add_response("keep", self.t("metadata.lookup.confirm.keep"))
        dialog.add_response("replace", self.t("metadata.lookup.confirm.replace"))
        dialog.set_response_appearance("replace", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("keep")
        dialog.set_close_response("keep")
        dialog.connect(
            "response",
            lambda _d, response: self._on_lookup_question(incoming, response),
        )
        dialog.present(self)
        return False

    def _on_lookup_question(self, incoming, response):
        self.lookup_question = None
        self._fill_from_lookup(incoming, replace=response == "replace")

    def _fill_from_lookup(self, incoming, replace):
        """Put a lookup's answer in the form: every field, the empty ones, and
        the ones still holding what a source gave."""
        stored = self.store.get(self.path)
        given = self.store.sources(self.path)
        sources = self._incoming_sources
        for field, value in incoming.items():
            current = self._form_value(field)
            ours = field in given and current == stored.get(field, "")
            if value and (replace or ours or not current.strip()):
                if sources.get(field):
                    # Recorded first: the row's change redraws its tooltip.
                    self._looked_up[field] = (value, sources[field])
                self._set_form_value(field, value)

    def looked_up_sources(self, values):
        """``{field: source id}`` of the fields of ``values`` (what is being
        saved) that still hold what the last lookup put there."""
        return {
            field: source
            for field, (value, source) in self._looked_up.items()
            if values.get(field) == value
        }

    def _field_source(self, field, value, stored, given):
        """The source whose value ``field`` holds: the last lookup's, unsaved,
        or the stored one's; "" for the user's own."""
        looked = self._looked_up.get(field)
        if looked is not None and looked[0] == value:
            return looked[1]
        if field in given and value == stored.get(field, ""):
            return given[field]
        return ""

    def sync_source_tooltips(self):
        """A field a source filled says so in its tooltip (issue 1217):
        "Genre: Platform · from the offline database". A field the user
        typed, or changed since, has none."""
        stored = self.store.get(self.path)
        given = self.store.sources(self.path)
        for field, row in self.rows.items():
            value = row.get_text()
            source = self._field_source(field, value, stored, given) if value else ""
            if source in metadata_sources.SOURCE_IDS:
                row.set_tooltip_text(
                    self.t(
                        "metadata.field.from_source",
                        field=self.t(f"metadata.field.{field}"),
                        value=value,
                        source=self.t(f"metadata.from.{source}"),
                    )
                )
            else:
                row.set_tooltip_text(None)

    # ----- the values -------------------------------------------------------
    def metadata_values(self):
        """What the form holds now, by field key, as the store keeps it."""
        values = {field: row.get_text() for field, row in self.rows.items()}
        if values["title"].strip() == self._default_title().strip():
            # The default name (the file's, or an arcade set's title) is not a title.
            values["title"] = ""
        values["rom_hack"] = "1" if self.is_hack() else ""
        if not self.is_hack():
            # Off means "not a hack": its fields go with it on Save, though
            # they come back while the window is open (issue 1086).
            values.update({field: "" for field in HACK_FIELDS})
        values["rating"] = self.rating_row.rating
        values["status"] = self.status_row.status
        values["notes"] = self._form_value("notes")
        return values

    def _on_closed(self, *_args):
        self._closed = True
