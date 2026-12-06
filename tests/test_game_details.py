"""The game details dialog (issues 913 and 1082), built against the real window."""

import unittest
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.window_harness import WindowCase

if HAVE_DISPLAY:
    from gi.repository import Adw

    from openemux.core import artwork_sources, metadata_lookup, save_states
    from openemux.core.config import COVER_ART_TYPE_BOXART, COVER_ART_TYPE_CARTRIDGE_LABEL
    from openemux.core.scraper import COVER_ART, LABEL_ART
    from openemux.ui import game_details_artwork as art_module
    from openemux.ui import game_details_form as form_module
    from openemux.ui.game_details import GameDetailsDialog, release_year
    from openemux.ui.game_details_form import _size_text

ON = {"providers": [{"id": "screenscraper", "enabled": True}],
      "screenscraper_devid": "dev", "screenscraper_devpassword": "pw"}


def inline(target, *args):
    target(*args)


def idle(_target, *_args):
    """A runner that never runs: no thread, no render."""


class _Core:
    def __init__(self, filename, display_name):
        self.filename = filename
        self.display_name = display_name


def _png(path):
    from gi.repository import GdkPixbuf

    path.parent.mkdir(parents=True, exist_ok=True)
    pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 4, 6)
    pixbuf.fill(0x336699FF)
    pixbuf.savev(str(path), "png", [], [])
    return path


class _DetailsCase(WindowCase):
    def setUp(self):
        super().setUp()
        self.rom = self.rom()
        self.store = self.win.game_metadata
        self.cores = [_Core("snes9x_libretro.so", "Snes9x"), _Core("bsnes_libretro.so", "bsnes")]
        catalog = self.win.core_catalog
        for name, value in (
            ("cores_for_console", lambda _console: list(self.cores)),
            ("display_name_for", lambda filename: {c.filename: c.display_name for c in self.cores}.get(filename, filename)),
        ):
            patcher = mock.patch.object(catalog, name, side_effect=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def dialog(self, tab="summary", lookup_runner=idle, render_runner=idle, rom=None):
        dialog = GameDetailsDialog(
            self.win, rom or self.rom, tab=tab, lookup_runner=lookup_runner, render_runner=render_runner
        )
        self.addCleanup(dialog.force_close)
        return dialog

    def shells(self, colors=("default", "black"), custom=False):
        """A console with a cartridge drawn in ``colors``."""
        return mock.patch.multiple(
            art_module.cartridge_render,
            has_frame=mock.Mock(return_value=True),
            frame_colors_for=mock.Mock(return_value=list(colors)),
            supports_custom_color=mock.Mock(return_value=custom),
        )

    def covers_dir(self, kind=None):
        kind = kind or COVER_ART
        return self.home.console_dir(self.rom["console"]) / kind


@needs_display
class TheTabsTests(_DetailsCase):
    def test_six_tabs_in_order_and_summary_first(self):
        dialog = self.dialog()
        pages = dialog.stack.get_pages()
        names = [pages.get_item(i).get_name() for i in range(pages.get_n_items())]
        self.assertEqual(names, ["summary", "info", "hack", "artwork", "file", "notes"])
        self.assertEqual(
            [pages.get_item(i).get_title() for i in range(pages.get_n_items())],
            [self.said(f"details.tab.{name}") for name in names],
        )
        self.assertEqual(dialog.visible_tab(), "summary")
        self.assertIs(dialog.switcher.get_stack(), dialog.stack)
        self.assertIs(dialog.switcher_bar.get_stack(), dialog.stack)

    def test_it_opens_on_the_tab_asked_for(self):
        self.assertEqual(self.dialog(tab="artwork").visible_tab(), "artwork")
        dialog = self.dialog(tab="nonsense")
        self.assertEqual(dialog.visible_tab(), "summary")
        self.assertEqual(dialog.show_tab("notes"), "notes")
        self.assertEqual(dialog.visible_tab(), "notes")

    def test_the_tabs_are_the_navigations_root_page(self):
        dialog = self.dialog()
        self.assertIs(dialog.get_child(), dialog.navigation)
        self.assertEqual(dialog.navigation.get_visible_page().get_tag(), "details")
        page = Adw.NavigationPage(title="x", child=Adw.Bin())
        dialog.navigation_push(page)
        self.assertIs(dialog.navigation.get_visible_page(), page)


@needs_display
class TheSummaryTests(_DetailsCase):
    def test_the_hero_names_the_game_and_its_release(self):
        self.store.set_fields(self.rom["path"], {
            "release_date": "1994-03-11", "region": "Japan", "version": "Rev 1",
            "developer": "Square", "publisher": "Nintendo", "rating": "4",
        })
        dialog = self.dialog()
        self.assertEqual(dialog.name_label.get_label(), self.rom["name"])
        console = dialog.release_label.get_label().split(" · ")[0]
        self.assertEqual(dialog.release_label.get_label(), f"{console} · 1994 · Japan · Rev 1")
        self.assertEqual(dialog.credits_label.get_label(), "Square · Nintendo")
        self.assertEqual(dialog.rating_label.get_label(), "★★★★☆")
        self.assertTrue(dialog.rating_label.get_visible())
        self.assertEqual(dialog.played_label.get_label(), self.said("details.never_played"))

    def test_what_is_unknown_is_left_out(self):
        dialog = self.dialog()
        self.assertNotIn(" · ", dialog.release_label.get_label())
        self.assertFalse(dialog.credits_label.get_visible())
        self.assertFalse(dialog.rating_label.get_visible())

    def test_release_year(self):
        self.assertEqual(release_year("2004-09-07"), "2004")
        self.assertEqual(release_year(" 1991 "), "1991")
        self.assertEqual(release_year("Sept 2004"), "")
        self.assertEqual(release_year(None), "")

    def test_a_display_title_names_the_game(self):
        self.store.set_fields(self.rom["path"], {"title": "Chrono"})
        dialog = self.dialog()
        self.assertEqual(dialog.name_label.get_label(), "Chrono")
        self.assertEqual(dialog.narrow_title.get_title(), "Chrono")

    def test_a_played_game_says_when_and_for_how_long(self):
        self.win.play_history.record_launch(self.rom["path"])
        self.win.play_history.record_play_time(self.rom["path"], 600)
        dialog = self.dialog()
        self.assertEqual(dialog.played_label.get_label(), self.win.play_caption(self.rom))

    def test_without_a_cover_a_placeholder_stands_in(self):
        dialog = self.dialog()
        self.assertEqual(dialog.box_stack.get_visible_child_name(), "placeholder")
        self.assertIsNone(dialog.box_art.texture)

    def test_with_a_cover_the_box_shows_it(self):
        _png(self.covers_dir() / f"{self.rom['name']}.png")
        dialog = self.dialog()
        self.assertEqual(dialog.box_stack.get_visible_child_name(), "box")
        self.assertIsNotNone(dialog.box_art.texture)

    def test_play_closes_then_launches(self):
        dialog = self.dialog()
        with mock.patch.object(self.win, "on_launch_game") as launch, \
                mock.patch.object(dialog, "force_close") as close:
            dialog.play_button.emit("clicked")
        launch.assert_called_once_with(self.rom)
        close.assert_called_once()

    def test_the_favorite_button_toggles_and_relabels(self):
        dialog = self.dialog()
        content = dialog.favorite_content
        self.assertIs(dialog.favorite_button.get_child(), content)
        self.assertEqual(content.get_label(), self.said("context.favorite.add"))
        self.assertEqual(content.get_icon_name(), "non-starred-symbolic")
        dialog.favorite_button.emit("clicked")
        self.assertTrue(self.win.playlist_manager.is_favorite(self.rom["path"]))
        self.assertEqual(content.get_label(), self.said("context.favorite.remove"))
        self.assertEqual(content.get_icon_name(), "starred-symbolic")


def _children(box):
    child, found = box.get_first_child(), []
    while child is not None:
        found.append(child)
        child = child.get_next_sibling()
    return found


@needs_display
class TheSectionOrderTests(_DetailsCase):
    """Issue 1072: the save states right under Play, above the achievements."""

    def test_the_save_states_follow_the_hero(self):
        dialog = self.dialog()
        children = _children(dialog.body)
        self.assertIs(children[1], dialog.states_group)
        self.assertIsNone(dialog.achievements_group)
        self.assertIs(children[2], dialog.settings_group)
        self.assertIs(children[-1], dialog.collections_group)

    def test_the_achievements_come_after_the_save_states(self):
        with mock.patch.object(self.win.achievements, "enabled", return_value=True), \
                mock.patch.object(self.win.achievements, "details", return_value=(None, None)):
            dialog = self.dialog()
        children = _children(dialog.body)
        self.assertEqual(
            children[1:4],
            [dialog.states_group, dialog.achievements_group, dialog.settings_group],
        )


@needs_display
class ThePerGameSettingsTests(_DetailsCase):
    def test_the_rows_show_the_console_default_and_its_source(self):
        dialog = self.dialog()
        self.assertEqual(dialog.core_row.get_selected(), 0)
        self.assertEqual(
            dialog.core_row.get_subtitle(), self.said("details.scope.console", value="Snes9x")
        )
        self.assertFalse(dialog.core_row.reset_button.get_visible())
        self.assertEqual(dialog.core_row.get_model().get_string(0), self.said("details.console_default", value="Snes9x"))
        self.assertEqual(dialog.core_row.get_model().get_string(2), "bsnes")

    def test_a_console_override_is_the_default_the_row_names(self):
        self.config.set_console_core_override("SFC", "bsnes_libretro.so")
        dialog = self.dialog()
        self.assertEqual(dialog.core_row.get_subtitle(), self.said("details.scope.console", value="bsnes"))

    def test_picking_a_core_sets_the_override_and_reset_clears_it(self):
        dialog = self.dialog()
        dialog.core_row.set_selected(2)
        self.assertEqual(self.config.get_rom_core_override(self.rom["path"]), "bsnes_libretro.so")
        self.assertEqual(dialog.core_row.get_subtitle(), self.said("details.scope.game"))
        self.assertTrue(dialog.core_row.reset_button.get_visible())
        dialog.core_row.reset_button.emit("clicked")
        self.assertIsNone(self.config.get_rom_core_override(self.rom["path"]))
        self.assertEqual(dialog.core_row.get_selected(), 0)
        self.assertFalse(dialog.core_row.reset_button.get_visible())
        # Acting at once, a core is never part of the pending edit.
        self.assertFalse(dialog.is_dirty())

    def test_an_optional_core_is_offered_and_the_row_rebuilt_once_it_is_settled(self):
        # Issue 1025: PokeDaisy is listed before it is downloaded; picking it
        # waits for the download, and the row then shows what was kept.
        offered = [mock.Mock(filename="pokedaisy_libretro.so", display_name="PokeDaisy · download")]
        with mock.patch.object(self.win.core_catalog, "downloadable_for_console", return_value=offered):
            dialog = self.dialog()
            last = dialog.core_row.get_model().get_n_items() - 1
            self.assertEqual(dialog.core_row.get_model().get_string(last), "PokeDaisy · download")
            with mock.patch.object(self.win, "core_needs_download", return_value=True), mock.patch.object(
                self.win, "set_rom_core"
            ) as set_core, mock.patch.object(dialog, "_sync_settings") as sync:
                dialog.core_row.set_selected(last)
                set_core.call_args.kwargs["on_done"](False)
        sync.assert_called_once()

    def test_a_notification_that_changes_nothing_writes_nothing(self):
        # GTK may echo notify::selected after the row was rebuilt; the
        # handlers compare with what is stored before writing.
        self.config.set_rom_core(self.rom["path"], "bsnes_libretro.so")
        self.config.set_rom_shader(self.rom["path"], "SFC", "disabled")
        dialog = self.dialog()
        with mock.patch.object(self.win, "set_rom_core") as core, mock.patch.object(
            self.win, "set_rom_shader"
        ) as shader:
            dialog._on_core_selected(dialog.core_row, None)
            dialog._on_shader_selected(dialog.shader_row, None)
        core.assert_not_called()
        shader.assert_not_called()

    def test_an_existing_override_opens_selected(self):
        self.config.set_rom_core(self.rom["path"], "bsnes_libretro.so")
        dialog = self.dialog()
        self.assertEqual(dialog.core_row.get_selected(), 2)
        self.assertTrue(dialog.core_row.reset_button.get_visible())

    def test_the_shader_row_writes_the_per_game_shader(self):
        dialog = self.dialog()
        options = dialog.shader_row.options
        self.assertTrue(options)
        dialog.shader_row.set_selected(1)
        self.assertEqual(self.config.get_rom_shader_override(self.rom["path"]), options[0])
        dialog.shader_row.reset_button.emit("clicked")
        self.assertIsNone(self.config.get_rom_shader_override(self.rom["path"]))

    def test_a_selection_outside_the_options_means_the_default(self):
        dialog = self.dialog()
        dialog.core_row.options = []
        self.assertIsNone(dialog._chosen(dialog.core_row))

    def test_no_core_installed_names_none(self):
        self.cores.clear()
        dialog = self.dialog()
        self.assertEqual(
            dialog.core_row.get_subtitle(),
            self.said("details.scope.console", value=self.said("context.core.none")),
        )

    def test_the_cheats_row_opens_the_cheats_and_reads_them_again(self):
        dialog = self.dialog()
        cheats = mock.Mock()
        with mock.patch.object(self.win, "open_cheats_dialog", return_value=cheats) as open_it:
            dialog.cheats_row.emit("activated")
        open_it.assert_called_once_with(self.rom)
        self.assertEqual(cheats.connect.call_args.args[0], "closed")
        with mock.patch.object(dialog, "_sync_cheats") as sync:
            cheats.connect.call_args.args[1](cheats)
        sync.assert_called_once_with()


@needs_display
class TheSaveStatesTests(_DetailsCase):
    def _state(self, slot, thumbnail=False):
        states_dir = self.config.get_console_states_dir(self.rom["console"])
        states_dir.mkdir(parents=True, exist_ok=True)
        stem = save_states.rom_state_stem(self.rom["path"])
        suffix = f".state{slot}" if slot else ".state"
        (states_dir / f"{stem}{suffix}").write_bytes(b"state")
        if thumbnail:
            _png(states_dir / f"{stem}{suffix}.png")

    def test_no_state_says_so(self):
        dialog = self.dialog()
        self.assertEqual(dialog.state_rows, [])
        self.assertIsNotNone(dialog.states_group.get_first_child())

    def test_each_state_gets_a_row_and_load_launches_into_it(self):
        self._state(3, thumbnail=True)
        self._state(0)
        dialog = self.dialog()
        self.assertEqual([row.slot for row in dialog.state_rows], [0, 3])
        with mock.patch.object(self.win, "launch_rom_at_state") as launch, \
                mock.patch.object(dialog, "force_close") as close:
            dialog.state_rows[1].get_activatable_widget().emit("clicked")
        launch.assert_called_once_with(self.rom, 3)
        close.assert_called_once()

    def test_the_automatic_state_is_listed_when_play_would_resume_it(self):
        with mock.patch.object(self.win, "has_auto_state", return_value=True):
            dialog = self.dialog()
        self.assertIsNotNone(dialog.states_group.get_first_child())
        self.assertEqual(dialog.state_rows, [])


@needs_display
class TheCollectionsTests(_DetailsCase):
    def test_the_playlist_switches_follow_membership(self):
        slug = self.win.collection_manager.create("RPGs")
        dialog = self.dialog()
        row = dialog.collection_rows[0]
        self.assertFalse(row.get_active())
        row.set_active(True)
        self.assertTrue(self.win.collection_manager.contains(slug, self.rom["path"]))
        row.set_active(False)
        self.assertFalse(self.win.collection_manager.contains(slug, self.rom["path"]))

    def test_a_switch_notified_while_building_is_ignored(self):
        self.win.collection_manager.create("RPGs")
        dialog = self.dialog()
        dialog._building = True
        with mock.patch.object(self.win, "toggle_rom_in_collection") as toggle:
            dialog.collection_rows[0].set_active(True)
        toggle.assert_not_called()
        dialog._building = False

    def test_a_switch_already_in_step_changes_nothing(self):
        slug = self.win.collection_manager.create("RPGs")
        self.win.collection_manager.add(slug, [self.rom["path"]])
        dialog = self.dialog()
        with mock.patch.object(self.win, "toggle_rom_in_collection") as toggle:
            dialog._on_collection_toggled(dialog.collection_rows[0], None)
        toggle.assert_not_called()

    def test_a_new_playlist_takes_the_game_and_closes(self):
        dialog = self.dialog()
        with mock.patch.object(self.win, "create_collection_and_add") as create, \
                mock.patch.object(dialog, "force_close") as close:
            dialog.new_collection_row.emit("activated")
        create.assert_called_once_with(self.rom)
        close.assert_called_once()


@needs_display
class TheGameInfoTests(_DetailsCase):
    def test_the_fields_open_with_what_is_stored(self):
        self.store.set_fields(self.rom["path"], {
            "developer": "Square", "hack_author": "Me", "notes": "Hi", "rating": "3",
        })
        dialog = self.dialog()
        self.assertEqual(dialog.rows["developer"].get_text(), "Square")
        self.assertEqual(dialog.rows["hack_author"].get_text(), "Me")
        self.assertEqual(dialog._form_value("notes"), "Hi")
        self.assertEqual(dialog.rating_row.rating, "3")
        # No title stored: the file's name, which is not a title.
        self.assertEqual(dialog.rows["title"].get_text(), self.rom["name"])
        self.assertEqual(dialog.metadata_values()["title"], "")
        self.assertFalse(dialog.is_dirty())
        self.assertFalse(dialog.save_bar.get_revealed())
        self.assertTrue(dialog.get_can_close())

    def test_an_edit_shows_the_save_bar_and_save_keeps_it(self):
        dialog = self.dialog()
        dialog.rows["region"].set_text("Japan")
        dialog.rows["title"].set_text("Chrono")
        dialog.notes_view.get_buffer().set_text("Beat it")
        dialog.rating_row.star_buttons[4].emit("clicked")
        self.assertTrue(dialog.is_dirty())
        self.assertTrue(dialog.save_bar.get_revealed())
        self.assertFalse(dialog.get_can_close())
        with mock.patch.object(self.win.metadata, "refresh_rom") as refresh:
            dialog.save_button.emit("clicked")
        refresh.assert_called_once_with(self.rom, retitled=True)
        self.assertEqual(
            self.store.get(self.rom["path"]),
            {"region": "Japan", "title": "Chrono", "notes": "Beat it", "rating": "5"},
        )
        self.assertFalse(dialog.is_dirty())
        self.assertFalse(dialog.save_bar.get_revealed())
        self.assertEqual(dialog.name_label.get_label(), "Chrono")
        self.assertEqual(dialog.rating_label.get_label(), "★★★★★")

    def test_save_writes_only_what_was_edited_over_what_is_stored_now(self):
        # Code review: a lookup or an agent may change the game meanwhile.
        dialog = self.dialog()
        dialog.rows["region"].set_text("Japan")
        self.store.set_fields(self.rom["path"], {"genre": "RPG", "developer": "Square"})
        with self.shells(), mock.patch.object(self.win, "set_rom_cartridge_color") as color:
            self.config.set_rom_cartridge_color(self.rom["path"], "SFC", "black")
            dialog.save()
        color.assert_not_called()
        self.assertEqual(
            self.store.get(self.rom["path"]),
            {"genre": "RPG", "developer": "Square", "region": "Japan"},
        )
        with mock.patch.object(self.win.metadata, "refresh_rom") as refresh:
            dialog.save()  # nothing edited since: nothing written
        refresh.assert_called_once_with(self.rom, retitled=False)

    def test_a_save_that_keeps_the_title_is_no_retitle(self):
        dialog = self.dialog()
        dialog.rows["region"].set_text("Japan")
        with mock.patch.object(self.win.metadata, "refresh_rom") as refresh:
            dialog.save()
        refresh.assert_called_once_with(self.rom, retitled=False)

    def test_revert_puts_the_stored_values_back(self):
        self.store.set_fields(self.rom["path"], {"title": "Chrono", "rating": "2"})
        dialog = self.dialog()
        dialog.rows["title"].set_text("Other")
        dialog.rows["developer"].set_text("X")
        dialog.rating_row.set_rating("")
        dialog.notes_view.get_buffer().set_text("note")
        dialog.revert_button.emit("clicked")
        self.assertEqual(dialog.rows["title"].get_text(), "Chrono")
        self.assertEqual(dialog.rows["developer"].get_text(), "")
        self.assertEqual(dialog.rating_row.rating, "2")
        self.assertEqual(dialog._form_value("notes"), "")
        self.assertFalse(dialog.is_dirty())

    def test_use_file_name_takes_the_title_away(self):
        self.store.set_fields(self.rom["path"], {"title": "Chrono"})
        dialog = self.dialog()
        self.assertEqual(dialog.file_name_row.get_subtitle(), self.rom["name"])
        dialog.use_file_name_button.emit("clicked")
        self.assertEqual(dialog.rows["title"].get_text(), self.rom["name"])
        self.assertEqual(dialog.metadata_values()["title"], "")
        dialog.save()
        self.assertEqual(self.store.title(self.rom["path"]), "")

    def test_the_rating_row(self):
        dialog = self.dialog()
        row = dialog.rating_row
        self.assertEqual(row.get_subtitle(), self.said("details.rating.none"))
        self.assertFalse(row.clear_button.get_sensitive())
        row.star_buttons[2].emit("clicked")
        self.assertEqual(row.rating, "3")
        self.assertEqual(row.get_subtitle(), self.said("details.rating.value", value="3"))
        icons = [button.get_icon_name() for button in row.star_buttons]
        self.assertEqual(icons, ["starred-symbolic"] * 3 + ["non-starred-symbolic"] * 2)
        self.assertTrue(row.star_buttons[0].has_css_class("rating-star-on"))
        self.assertFalse(row.star_buttons[3].has_css_class("rating-star-on"))
        with mock.patch.object(row, "_on_changed") as changed:
            row.set_rating("3")
            changed.assert_not_called()
            row.set_rating("9")
        changed.assert_called_once_with()
        self.assertEqual(row.rating, "")
        row.set_rating("4")
        row.clear_button.emit("clicked")
        self.assertEqual(row.rating, "")
        standalone = form_module.RatingRow(self.win.t, "bogus")
        standalone.set_rating("2")
        self.assertEqual(standalone.rating, "2")

    def test_the_rom_hack_and_notes_tabs_hold_their_fields(self):
        dialog = self.dialog()
        hack = dialog.pages["hack"]
        notes = dialog.pages["notes"]
        self.assertTrue(dialog.rows["base_game"].is_ancestor(hack))
        self.assertTrue(dialog.notes_view.is_ancestor(notes))
        self.assertFalse(dialog.rows["base_game"].is_ancestor(dialog.pages["info"]))


@needs_display
class TheLookupTests(_DetailsCase):
    def settings(self, values):
        return mock.patch.object(self.win.config_manager, "get_cover_sync_settings", return_value=values)

    def test_lookup_status_lines(self):
        cases = [
            (None, "metadata.lookup.hint"),
            ({"status": "found", "by": "checksum"}, "metadata.lookup.by_checksum"),
            ({"status": "found", "by": "name"}, "metadata.lookup.by_name"),
            ({"status": "not_found"}, "metadata.lookup.not_found"),
            ({"status": "error"}, "metadata.lookup.error"),
        ]
        with self.settings(ON):
            for record, key in cases:
                with mock.patch.object(self.store, "lookup", return_value=record):
                    dialog = self.dialog()
                self.assertEqual(dialog.lookup_row.get_subtitle(), self.said(key), record)
                self.assertTrue(dialog.lookup_button.get_sensitive())
        with self.settings({"providers": []}):
            dialog = self.dialog()
        self.assertEqual(dialog.lookup_row.get_subtitle(), self.said("metadata.lookup.off"))
        # Still clickable: the click goes to where it is fixed.
        self.assertTrue(dialog.lookup_button.get_sensitive())

    def test_an_unavailable_lookup_opens_settings(self):
        prefs = Adw.Dialog()
        with self.settings({"providers": []}):
            dialog = self.dialog()
            with mock.patch.object(self.win, "_open_preferences", return_value=prefs) as open_prefs, \
                    mock.patch.object(dialog, "start_lookup") as start:
                dialog.lookup_button.emit("clicked")
        open_prefs.assert_called_once_with(place="artwork")
        start.assert_not_called()
        # Back from Settings, the row follows what changed there.
        with self.settings(ON):
            prefs.emit("closed")
        self.assertEqual(dialog.lookup_row.get_subtitle(), self.said("metadata.lookup.hint"))
        # Closed in the meantime: nothing to update.
        dialog._closed = True
        with self.settings({"providers": []}):
            prefs.emit("closed")
        self.assertEqual(dialog.lookup_row.get_subtitle(), self.said("metadata.lookup.hint"))

    def test_with_no_account_the_click_opens_the_account_and_big_picture_returns_nothing(self):
        with self.settings({"providers": ON["providers"]}), mock.patch(
            "openemux.core.cover_sync.embedded_credentials.get_embedded_dev_credentials",
            return_value=("", ""),
        ):
            dialog = self.dialog()
            self.assertEqual(dialog.lookup_row.get_subtitle(), self.said("metadata.lookup.no_account"))
            with mock.patch.object(self.win, "_open_preferences", return_value=None) as open_prefs:
                dialog.lookup_button.emit("clicked")
        open_prefs.assert_called_once_with(place="screenscraper")

    def answer(self, fields):
        return mock.patch.object(
            metadata_lookup.screenscraper, "lookup_game_metadata",
            return_value=(fields, "checksum", "ok"),
        )

    def test_a_lookup_fills_empty_fields_without_asking(self):
        with self.settings(ON):
            dialog = self.dialog(lookup_runner=inline)
            dialog.rows["region"].set_text("Japan")
            with self.answer({"developer": "Square", "region": "Japan", "notes": "From SS", "title": "X"}):
                dialog.lookup_button.emit("clicked")
                self.pump()
        self.assertIsNone(dialog.lookup_question)
        self.assertEqual(dialog.rows["developer"].get_text(), "Square")
        self.assertEqual(dialog._form_value("notes"), "From SS")
        # The lookup never names the game: the title is the user's alone.
        self.assertEqual(dialog.rows["title"].get_text(), self.rom["name"])
        # Nothing is kept until Save; the lookup's own record is.
        self.assertEqual(self.store.get(self.rom["path"]), {})
        self.assertEqual(self.store.lookup(self.rom["path"])["status"], "found")

    def test_a_lookup_asks_before_replacing_what_was_typed(self):
        with self.settings(ON):
            dialog = self.dialog(lookup_runner=inline)
            dialog.rows["developer"].set_text("Mine")
            dialog.rows["region"].set_text("Typed")
            answer = {"developer": "Square", "region": "USA", "genre": "RPG"}
            with self.answer(answer):
                dialog.start_lookup()
                self.pump()
            question = dialog.lookup_question
            self.assertIsNotNone(question)
            self.addCleanup(question.force_close)
            self.assertEqual(question.get_body(), self.said("metadata.lookup.confirm.fields", count=2))
            self.assertEqual(question.get_default_response(), "keep")
            question.emit("response", "keep")
            self.assertIsNone(dialog.lookup_question)
            self.assertEqual(dialog.rows["developer"].get_text(), "Mine")
            self.assertEqual(dialog.rows["genre"].get_text(), "RPG")
            with self.answer(answer):
                dialog.start_lookup()
                self.pump()
            dialog.lookup_question.emit("response", "replace")
        self.assertEqual(dialog.rows["developer"].get_text(), "Square")
        self.assertEqual(dialog.rows["region"].get_text(), "USA")

    def test_a_lookup_that_crashes_or_ends_after_closing(self):
        with self.settings(ON):
            dialog = self.dialog(lookup_runner=inline)
            with mock.patch.object(metadata_lookup, "fetch_fields", side_effect=RuntimeError("bug")):
                with self.assertLogs(form_module.logger, "ERROR"):
                    dialog.start_lookup()
                self.pump()
            dialog._closed = True
            self.assertFalse(dialog._on_lookup_done({"developer": "x"}, None))
        self.assertEqual(dialog.rows["developer"].get_text(), "")

    def test_the_default_runners_use_threads(self):
        with mock.patch.object(form_module.threading, "Thread") as thread:
            dialog = GameDetailsDialog(self.win, self.rom, tab="file", render_runner=idle)
            self.addCleanup(dialog.force_close)
        thread.return_value.start.assert_called()
        with mock.patch.object(art_module.threading, "Thread") as thread, self.shells():
            dialog = GameDetailsDialog(self.win, self.rom, lookup_runner=idle)
            self.addCleanup(dialog.force_close)
        thread.return_value.start.assert_called()


@needs_display
class TheFileTabTests(_DetailsCase):
    def test_the_checksums_wait_for_the_file_tab(self):
        # Code review: they read the whole file, a multi-GB image included.
        dialog = self.dialog(lookup_runner=inline)
        self.pump()
        self.assertEqual(dialog.crc_row.get_subtitle(), self.said("metadata.fact.calculating"))
        dialog.show_tab("file")
        self.pump()
        self.assertEqual(len(dialog.crc_row.get_subtitle()), 8)
        self.assertFalse(dialog.start_hashes())
        self.assertTrue(self.dialog(tab="file", lookup_runner=idle)._hashes_started)

    def test_the_file_facts(self):
        dialog = self.dialog(tab="file", lookup_runner=inline)
        self.pump()
        self.assertEqual(len(dialog.crc_row.get_subtitle()), 8)
        self.assertEqual(len(dialog.md5_row.get_subtitle()), 32)
        self.assertEqual(dialog.path_row.get_subtitle(), self.rom["path"])
        dialog._show_hashes(None, None)
        self.assertEqual(dialog.crc_row.get_subtitle(), self.said("metadata.fact.unknown"))
        dialog._closed = True
        self.assertFalse(dialog._show_hashes("X", "Y"))
        self.assertEqual(_size_text(0), "0 B")
        self.assertEqual(_size_text(2048), "2.0 KB")
        self.assertEqual(_size_text(3 * 1024 ** 3), "3.0 GB")

    def test_facts_of_a_missing_file_and_a_played_game(self):
        gone = dict(self.rom, path=self.rom["path"] + ".gone")
        self.win.play_history.record_launch(gone["path"])
        dialog = self.dialog(tab="file", lookup_runner=inline, rom=gone)
        self.pump()
        self.assertEqual(dialog.crc_row.get_subtitle(), self.said("metadata.fact.unknown"))

    def test_the_file_rows_reach_the_windows_actions(self):
        dialog = self.dialog()
        with mock.patch.object(self.win, "_reveal_rom_in_files") as reveal, \
                mock.patch.object(self.win, "_rename_rom_from_ui") as rename, \
                mock.patch.object(self.win, "_confirm_delete_roms") as delete, \
                mock.patch.object(dialog, "force_close") as close:
            dialog.reveal_row.emit("activated")
            dialog.rename_row.emit("activated")
            dialog.delete_row.emit("activated")
        reveal.assert_called_once_with(self.rom)
        rename.assert_called_once_with(self.rom)
        delete.assert_called_once_with([self.rom])
        self.assertEqual(close.call_count, 2)
        self.assertTrue(dialog.delete_row.has_css_class("error"))


@needs_display
class TheWayOutTests(_DetailsCase):
    """Every way out asks before the pending edit is lost (issue 1082)."""

    def edited(self):
        dialog = self.dialog()
        dialog.rows["region"].set_text("Japan")
        return dialog

    def test_nothing_changed_leaves_at_once(self):
        dialog = self.dialog()
        then = mock.Mock()
        with mock.patch.object(dialog, "force_close") as close:
            self.assertIsNone(dialog.leave(then))
        close.assert_called_once_with()
        then.assert_called_once_with()

    def test_an_edit_asks_and_cancel_stays(self):
        dialog = self.edited()
        then = mock.Mock()
        question = dialog.leave(then)
        self.addCleanup(question.force_close)
        self.assertEqual(question.get_heading(), self.said("details.discard.heading"))
        self.assertEqual(question.get_close_response(), "cancel")
        # Asked once: a second Escape answers nothing new.
        self.assertIs(dialog.leave(), question)
        with mock.patch.object(dialog, "force_close") as close:
            question.emit("response", "cancel")
        close.assert_not_called()
        then.assert_not_called()
        self.assertIsNone(dialog.leave_question)
        self.assertEqual(dialog.rows["region"].get_text(), "Japan")

    def test_discard_leaves_without_saving(self):
        dialog = self.edited()
        then = mock.Mock()
        question = dialog.leave(then)
        with mock.patch.object(dialog, "force_close") as close:
            question.emit("response", "discard")
        close.assert_called_once_with()
        then.assert_called_once_with()
        self.assertEqual(self.store.get(self.rom["path"]), {})

    def test_save_keeps_the_edit_then_leaves(self):
        dialog = self.edited()
        question = dialog.leave()
        with mock.patch.object(dialog, "force_close") as close:
            question.emit("response", "save")
        close.assert_called_once_with()
        self.assertEqual(self.store.get(self.rom["path"]), {"region": "Japan"})

    def test_closing_asks_through_close_attempt(self):
        dialog = self.edited()
        dialog.present(self.win)
        self.pump()
        dialog.close()
        self.pump()
        self.assertIsNotNone(dialog.leave_question)
        self.addCleanup(dialog.leave_question.force_close)
        self.assertFalse(dialog._closed)

    def test_the_pads_back_closes_through_the_same_question(self):
        dialog = self.edited()
        with mock.patch.object(self.win.navigation, "_scope_for", return_value=dialog), \
                mock.patch.object(dialog, "close") as close:
            self.win.navigation._cmd_close_dialog()
        close.assert_called_once_with()

    def test_reload_reads_an_outside_edit_unless_the_user_is_editing(self):
        dialog = self.dialog()
        self.store.set_fields(self.rom["path"], {"title": "Agent"})
        dialog.reload()
        self.assertEqual(dialog.rows["title"].get_text(), "Agent")
        self.assertEqual(dialog.name_label.get_label(), "Agent")
        dialog.rows["region"].set_text("Mine")
        self.store.set_fields(self.rom["path"], {"title": "Again", "region": "USA", "rating": "4"})
        dialog.reload()
        # The user's own edit stays; the fields they left take the change.
        self.assertEqual(dialog.rows["region"].get_text(), "Mine")
        self.assertEqual(dialog.rows["title"].get_text(), "Again")
        self.assertEqual(dialog.rating_row.rating, "4")
        self.assertEqual(dialog.name_label.get_label(), "Again")
        self.assertTrue(dialog.is_dirty())
        dialog.save()
        self.assertEqual(
            self.store.get(self.rom["path"]), {"title": "Again", "region": "Mine", "rating": "4"}
        )

    def test_an_outside_color_change_reaches_an_untouched_color_row(self):
        with self.shells(), mock.patch.object(
            art_module.cartridge_colors, "order_color_ids", side_effect=lambda ids: list(ids)
        ):
            dialog = self.dialog()
            dialog.rows["region"].set_text("Mine")
            self.config.set_rom_cartridge_color(self.rom["path"], "SFC", "black")
            dialog.reload()
            self.assertEqual(dialog.pending_color(), "black")
            dialog.color_row.set_selected(0)
            self.config.set_rom_cartridge_color(self.rom["path"], "SFC", "#123456")
            dialog.reload()
        # Picked by the user: theirs stays.
        self.assertIsNone(dialog.pending_color())
        with self.shells(colors=("default",)):
            plain = self.dialog()
            plain.rows["region"].set_text("x")
            plain.reload()
        self.assertIsNone(plain.color_row)


@needs_display
class TheArtworkTabTests(_DetailsCase):
    def test_the_cover_group_says_where_the_cover_came_from(self):
        dialog = self.dialog()
        self.assertEqual(dialog.cover_row.get_subtitle(), self.said("details.artwork.none"))
        self.assertFalse(dialog.cover_rows["remove"].get_visible())
        self.assertFalse(dialog.cover_thumb.get_visible())
        art = _png(self.covers_dir() / f"{self.rom['name']}.png")
        artwork_sources.record(
            self.win.roms_path, self.rom["console"], COVER_ART, self.rom["name"], art,
            artwork_sources.SOURCE_MANUAL,
        )
        with mock.patch.object(self.win.pages, "grids", return_value=[mock.Mock()]) as grids:
            dialog._on_artwork_changed()
        grids.return_value[0].refresh_rom_artwork.assert_called_once_with(self.rom)
        self.assertEqual(dialog.cover_row.get_subtitle(), self.said("details.artwork.source.manual"))
        self.assertTrue(dialog.cover_rows["remove"].get_visible())
        self.assertTrue(dialog.cover_thumb.get_visible())
        self.assertEqual(dialog.box_stack.get_visible_child_name(), "box")
        dialog._closed = True
        with mock.patch.object(dialog, "_sync_artwork") as sync:
            dialog._on_artwork_changed()
        sync.assert_not_called()

    def test_the_cover_rows_go_through_the_window(self):
        dialog = self.dialog()
        rows = dialog.cover_rows
        with mock.patch.object(self.win, "_choose_cover_for_rom") as choose, \
                mock.patch.object(self.win, "confirm_sync_rom_artwork") as sync, \
                mock.patch.object(self.win, "open_artwork_manager") as manage, \
                mock.patch.object(self.win, "_remove_cover_for_rom") as remove:
            for name in ("choose", "sync", "manage", "remove"):
                rows[name].emit("activated")
        self.assertEqual(choose.call_args.args[2], COVER_ART)
        self.assertEqual(sync.call_args.args[:2], (self.rom, COVER_ART_TYPE_BOXART))
        self.assertIs(sync.call_args.kwargs["parent"], dialog)
        manage.assert_called_once_with(self.rom, COVER_ART)
        self.assertEqual(remove.call_args.args[2], COVER_ART)

    def test_no_cartridge_group_where_no_cartridge_is_drawn(self):
        with mock.patch.object(art_module.cartridge_render, "has_frame", return_value=False):
            dialog = self.dialog()
        self.assertIsNone(dialog.label_group)
        self.assertIsNone(dialog.color_row)
        dialog._schedule_preview()  # nothing to preview: no error

    def test_the_label_rows_go_through_the_window(self):
        with self.shells():
            dialog = self.dialog()
        rows = dialog.label_rows
        # The preview sits above the label's rows, not under them.
        self.assertFalse(dialog.cartridge_preview.is_ancestor(dialog.label_group))
        with mock.patch.object(self.win, "confirm_sync_rom_artwork") as sync, \
                mock.patch.object(self.win, "open_artwork_manager") as manage:
            rows["sync"].emit("activated")
            rows["manage"].emit("activated")
        self.assertEqual(sync.call_args.args[1], COVER_ART_TYPE_CARTRIDGE_LABEL)
        manage.assert_called_once_with(self.rom, LABEL_ART)
        self.assertEqual(dialog.label_row.get_subtitle(), self.said("details.artwork.none"))
        self.assertFalse(rows["remove"].get_visible())

    def test_the_color_is_staged_previewed_and_kept_by_save(self):
        with self.shells(), mock.patch.object(
            art_module.cartridge_colors, "order_color_ids", side_effect=lambda ids: list(ids)
        ):
            dialog = self.dialog()
        self.assertEqual(dialog.color_row.options, ["black"])
        with mock.patch.object(dialog, "_schedule_preview") as preview, \
                mock.patch.object(self.win, "set_rom_cartridge_color") as set_color:
            dialog.color_row.set_selected(1)
            preview.assert_called_once_with()
            set_color.assert_not_called()
            self.assertTrue(dialog.is_dirty())
            self.assertEqual(dialog.color_row.get_subtitle(), self.said("details.scope.game"))
            dialog.save()
        set_color.assert_called_once_with(self.rom, "black")

    def test_every_color_carries_its_swatch(self):
        # Issue 1087: the names alone did not say which color.
        self.config.set_cartridge_color_for_console("SFC", "red")
        with self.shells(), mock.patch.object(
            art_module.cartridge_colors, "order_color_ids", side_effect=lambda ids: list(ids)
        ):
            dialog = self.dialog()
        label = self.said("details.console_default", value=self.said("cartridge_color.red"))
        self.assertEqual(
            dialog.color_row.swatches,
            {self.said("cartridge_color.black"): "#26262A", label: "#B23A34"},
        )
        self.assertIsNotNone(dialog.color_row.get_factory())

    def test_revert_puts_the_stored_color_back(self):
        with self.shells(), mock.patch.object(
            art_module.cartridge_colors, "order_color_ids", side_effect=lambda ids: list(ids)
        ):
            dialog = self.dialog()
            dialog.color_row.set_selected(1)
            dialog.revert()
        self.assertEqual(dialog.color_row.get_selected(), 0)
        self.assertFalse(dialog.is_dirty())

    def test_a_custom_color_is_listed_and_the_picker_keeps_its_own(self):
        """Issue 983: the game's own color in the list, the picker beside it."""
        self.config.set_rom_cartridge_color(self.rom["path"], "SFC", "#d23c2a")
        with self.shells(custom=True):
            dialog = self.dialog()
        self.assertEqual(dialog.color_row.options[-1], "#d23c2a")
        self.assertEqual(dialog.pending_color(), "#d23c2a")
        self.assertEqual(
            dialog._color_label("#d23c2a"), self.said("cartridge_color.custom_hex", hex="#D23C2A")
        )
        self.assertEqual(dialog._color_label("deep-blue"), "Deep Blue")
        picker = mock.Mock()
        with mock.patch.object(self.win, "open_cartridge_color_dialog", return_value=picker) as open_it:
            dialog.color_row.pick_button.emit("clicked")
        open_it.assert_called_once_with(self.rom)
        self.assertEqual(picker.connect.call_args.args[0], "closed")
        self.config.set_rom_cartridge_color(self.rom["path"], "SFC", "#00ff00")
        with self.shells(custom=True):
            picker.connect.call_args.args[1](picker)
        self.assertEqual(dialog.color_row.options[-1], "#00ff00")
        # Kept by the picker itself: nothing for Save to do.
        self.assertFalse(dialog.is_dirty())

    def test_a_cancelled_custom_color_keeps_the_color_picked_before(self):
        # Code review: cancelling the picker dropped the staged color.
        with self.shells(custom=True), mock.patch.object(
            art_module.cartridge_colors, "order_color_ids", side_effect=lambda ids: list(ids)
        ):
            dialog = self.dialog()
            dialog.color_row.set_selected(1)
            picker = mock.Mock()
            with mock.patch.object(self.win, "open_cartridge_color_dialog", return_value=picker):
                dialog.color_row.pick_button.emit("clicked")
            picker.connect.call_args.args[1](picker)
        self.assertEqual(dialog.pending_color(), "black")
        self.assertTrue(dialog.is_dirty())

    def test_saved_colours_are_listed_but_not_where_none_can_be_made(self):
        self.config.cartridge_colors.remember_color("#222222")
        with self.shells(custom=True):
            dialog = self.dialog()
        self.assertIn("#222222", dialog.color_row.options)
        with self.shells(custom=False):
            dialog = self.dialog()
        self.assertFalse(hasattr(dialog.color_row, "pick_button"))
        self.assertNotIn("#222222", dialog.color_row.options)

    def test_one_shell_color_means_no_color_row(self):
        with self.shells(colors=("default",)):
            dialog = self.dialog()
        self.assertIsNone(dialog.color_row)
        self.config.set_rom_cartridge_color(self.rom["path"], "SFC", "black")
        self.assertEqual(dialog.pending_color(), "black")

    def test_the_preview_renders_the_staged_color(self):
        label = _png(self.covers_dir(LABEL_ART) / f"{self.rom['name']}.png")
        rendered = _png(self.tmp / "preview.png")
        with self.shells(), mock.patch.object(
            art_module.cartridge_render, "cartridge_frame", return_value="frame.svg"
        ) as frame, mock.patch.object(
            art_module.cartridge_render, "render_cartridge", return_value=rendered
        ) as render:
            dialog = self.dialog(render_runner=inline)
            self.pump()
            self.assertEqual(render.call_args.args[0], label)
            self.assertIsNotNone(dialog.cartridge_preview.get_paintable())
            dialog.color_row.set_selected(1)
            self.pump()
        self.assertEqual(frame.call_args_list[-1].kwargs["color"], dialog.color_row.options[0])

    def test_a_preview_that_fails_or_comes_late_paints_nothing(self):
        with self.shells(), mock.patch.object(
            art_module.cartridge_render, "cartridge_frame", return_value="frame.svg"
        ), mock.patch.object(
            art_module.cartridge_render, "render_cartridge", side_effect=RuntimeError("bad svg")
        ):
            dialog = self.dialog(render_runner=inline)
            with self.assertLogs(art_module.logger, "ERROR"):
                dialog._schedule_preview()
            self.pump()
        self.assertIsNone(dialog.cartridge_preview.get_paintable())
        with self.shells(), mock.patch.object(art_module.cartridge_render, "cartridge_frame", return_value=None):
            dialog._preview_worker(dialog._preview_generation, None, "black")
            self.pump()
        self.assertFalse(dialog._show_preview(dialog._preview_generation - 1, "x.png"))
        dialog._closed = True
        self.assertFalse(dialog._show_preview(dialog._preview_generation, "x.png"))


@needs_display
class TheWindowsWaysInTests(_DetailsCase):
    def test_open_game_details_tracks_the_dialog_on_screen(self):
        dialog = self.win.open_game_details(self.rom, tab="file")
        self.addCleanup(dialog.force_close)
        self.assertIs(self.win.game_details, dialog)
        self.assertEqual(dialog.visible_tab(), "file")
        with mock.patch.object(dialog, "reload") as reload:
            self.assertTrue(self.win.refresh_game_details(self.rom["path"]))
            self.assertFalse(self.win.refresh_game_details("/elsewhere"))
        reload.assert_called_once_with()
        # Asked again for the same game: the same window, on the new tab.
        self.assertIs(self.win.open_game_details(self.rom, tab="notes"), dialog)
        self.assertEqual(dialog.visible_tab(), "notes")
        dialog.force_close()
        self.pump()
        self.assertIsNone(self.win.game_details)
        self.assertFalse(self.win.refresh_game_details(self.rom["path"]))
        other = mock.Mock()
        self.win.game_details = other
        self.win._on_game_details_closed(dialog)
        self.assertIs(self.win.game_details, other)
        self.win.game_details = None

    def test_big_picture_has_its_own_page(self):
        self.win._big_picture = True
        self.addCleanup(setattr, self.win, "_big_picture", False)
        with mock.patch.object(self.win, "big_picture_shell", create=True) as shell:
            self.assertIsNone(self.win.open_game_details(self.rom))
        shell.open_details.assert_called_once_with(self.rom)

    def test_metadata_opens_the_details_on_game_info_or_the_bulk_editor(self):
        with mock.patch.object(self.win, "open_game_details") as details:
            self.win.open_metadata_dialog(self.rom)
        details.assert_called_once_with(self.rom, tab="info")
        other = self.win.playlist_manager.load_playlist("SFC")[1]
        with mock.patch.object(self.win, "_target_roms_for", return_value=[self.rom, other]), \
                mock.patch.object(self.win.metadata, "open_bulk_dialog") as bulk:
            self.win.edit_metadata_for(self.rom)
        bulk.assert_called_once_with([self.rom, other])


@needs_display
class TheSyncQuestionTests(_DetailsCase):
    """A sync asks before it replaces art the user chose (issue 1082)."""

    def test_synced_or_missing_art_syncs_at_once(self):
        with mock.patch.object(self.win, "sync_rom_artwork") as sync:
            self.assertIsNone(self.win.confirm_sync_rom_artwork(self.rom, COVER_ART_TYPE_BOXART))
        sync.assert_called_once_with(self.rom, COVER_ART_TYPE_BOXART, on_finished=None)

    def test_chosen_art_asks_first(self):
        for kind, art_type, key in (
            (COVER_ART, COVER_ART_TYPE_BOXART, "details.sync.replace.cover.heading"),
            (LABEL_ART, COVER_ART_TYPE_CARTRIDGE_LABEL, "details.sync.replace.label.heading"),
        ):
            _png(self.covers_dir(kind) / f"{self.rom['name']}.png")
            done = mock.Mock()
            with mock.patch.object(self.win, "sync_rom_artwork") as sync:
                question = self.win.confirm_sync_rom_artwork(self.rom, art_type, on_finished=done)
                self.addCleanup(question.force_close)
                self.assertEqual(question.get_heading(), self.said(key))
                self.assertEqual(question.get_close_response(), "cancel")
                question.emit("response", "cancel")
                sync.assert_not_called()
                question.emit("response", "replace")
            sync.assert_called_once_with(self.rom, art_type, on_finished=done)


if __name__ == "__main__":
    unittest.main()
