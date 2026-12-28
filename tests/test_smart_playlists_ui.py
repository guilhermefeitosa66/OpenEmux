"""Smart playlists in the window (issue 1170): the editor, the sidebar, the
pages, Big Picture and the refresh when the data under them changes.

Built on the real window (``tests.window_harness``): the editor reads the
library, the play history and the metadata from it, and every path a smart
playlist takes is a collection's path.
"""

import unittest
from unittest import mock

from tests.gtk_display import HAVE_DISPLAY, needs_display
from tests.bigpicture_harness import BigPictureCase
from tests.window_harness import WindowCase

if HAVE_DISPLAY:
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gtk

    from openemux.core import smart_collections as smart
    from openemux.ui import console_sidebar as sidebar_module
    from openemux.ui.console_icons import PLAYLIST_ICON, SMART_PLAYLIST_ICON, console_icon, scope_icon_name
    from openemux.ui.context_menu import SEPARATOR, Submenu
    from openemux.ui.scopes import collection_scope

FAVORITES = {"match": "all", "rules": [{"field": "favorite", "op": "yes"}]}
SNES = {"match": "all", "rules": [{"field": "console", "op": "any_of", "value": ["SFC"]}]}


def _walk(widget):
    child = widget.get_first_child()
    while child is not None:
        yield child
        yield from _walk(child)
        child = child.get_next_sibling()


class _SmartCase(WindowCase):
    def setUp(self):
        super().setUp()
        present = mock.patch.object(Adw.Dialog, "present", lambda dialog, *args: None)
        present.start()
        self.addCleanup(present.stop)
        self.smart = self.win.smart_playlists
        self.manager = self.win.collection_manager

    def names(self, roms):
        return sorted(rom["name"] for rom in roms)

    def make(self, name="SNES", definition=SNES):
        slug = self.manager.create_smart(name, definition)
        self.win.refresh_library(force=True)
        return slug

    def editor(self, slug=None):
        return self.smart.open_editor(slug)


@needs_display
class TheControllerTests(_SmartCase):
    def test_a_smart_playlist_holds_the_games_its_rules_match(self):
        slug = self.make()
        self.assertEqual(
            self.names(self.manager.load_entries(slug)), ["Chrono Trigger", "Super Metroid"]
        )

    def test_the_facts_follow_achievements(self):
        self.assertIsNone(self.smart.facts().achievement_progress)
        with mock.patch.object(self.win.achievements, "enabled", return_value=True):
            self.assertIsNotNone(self.smart.facts().achievement_progress)
            self.assertTrue(self.smart.achievements_on())

    def test_the_facts_read_favorites_metadata_cores_and_playlists(self):
        rom = self.rom()
        self.win.playlist_manager.toggle_favorite(rom)
        self.win.game_metadata.set_fields(rom["path"], {"genre": "RPG"})
        self.win.config_manager.set_rom_core(rom["path"], "snes9x_libretro.so")
        hand_made = self.manager.create("Mine")
        self.manager.add(hand_made, [rom["path"]])
        facts = self.smart.facts()
        self.assertIn(rom["path"], facts.favorites)
        self.assertEqual(facts.meta(rom["path"], "genre"), "RPG")
        self.assertEqual(facts.core_for(rom["path"]), "snes9x_libretro.so")
        self.assertEqual(facts.collections_of(rom["path"]), frozenset({hand_made}))
        self.assertTrue(smart.matches_rule(rom, {"field": "missing_artwork", "op": "yes"}, facts))
        # The dump check's answer (issue 1272): none yet, so "not checked".
        self.assertEqual(facts.dump_status(rom["path"]), "not_checked")
        with mock.patch.object(self.win.identity, "dump_status", return_value="verified"):
            self.assertTrue(smart.matches_rule(
                rom, {"field": "dump", "op": "any_of", "value": ["verified"]}, self.smart.facts()
            ))

    def test_the_choices(self):
        consoles = dict(self.smart.console_choices())
        self.assertIn("SFC", consoles)
        hand_made = self.manager.create("Mine")
        self.manager.create_smart("Smart", FAVORITES)
        self.assertEqual(self.smart.collection_choices(), [(hand_made, "Mine")])
        rom = self.rom()
        self.win.config_manager.set_rom_core(rom["path"], "/cores/snes9x_libretro.so")
        # The core as every other picker names it, its version included (issue 1405).
        with mock.patch.object(self.win.core_catalog, "label_for", return_value="Snes9x 1.61") as label:
            choices = self.smart.core_choices(self.smart.library_roms())
        label.assert_called_once_with("snes9x_libretro.so")
        self.assertEqual(
            choices,
            [("", self.said("smart.core.default")), ("/cores/snes9x_libretro.so", "Snes9x 1.61")],
        )
        self.win.game_metadata.set_fields(rom["path"], {"genre": "RPG"})
        self.assertEqual(self.smart.genres(self.smart.library_roms()), [("RPG", 1)])

    def test_create_goes_to_the_new_playlist(self):
        slug = self.smart.create("Favs", FAVORITES)
        self.assertEqual(self.win.current_console, collection_scope(slug))
        self.assertIn(self.said("smart.toast.created", name="Favs"), self.toasts)

    def test_an_agents_create_stays_where_the_user_is(self):
        self.win.sidebar.select("FC")
        self.smart.create("Favs", FAVORITES, select=False)
        self.assertEqual(self.win.current_console, "FC")

    def test_update_renames_and_sets_the_rules(self):
        slug = self.make()
        self.win.sidebar.select(collection_scope(slug))
        self.smart.update(slug, "Favs", FAVORITES)
        self.assertEqual(self.manager.get_name(slug), "Favs")
        self.assertEqual(self.manager.rules(slug), FAVORITES)
        self.smart.update(slug, "Favs", SNES)
        self.assertEqual(self.manager.rules(slug), SNES)

    def test_convert_asks_first_and_keeps_todays_games(self):
        slug = self.make()
        self.win.sidebar.select(collection_scope(slug))
        with self.caught_dialog() as caught:
            self.smart.confirm_convert(slug)
        caught[-1].emit("response", "cancel")
        self.assertTrue(self.manager.is_smart(slug))
        with self.caught_dialog() as caught:
            self.smart.confirm_convert(slug)
        caught[-1].emit("response", "convert")
        self.assertFalse(self.manager.is_smart(slug))
        self.assertEqual(len(self.manager.paths(slug)), 2)
        self.assertIn(self.said("smart.toast.converted", name="SNES", count=2), self.toasts)

    def test_converting_one_game_says_one(self):
        rom = self.rom()
        self.win.playlist_manager.toggle_favorite(rom)
        slug = self.make("Favs", FAVORITES)
        self.smart.convert(slug)
        self.assertIn(self.said("smart.toast.converted.one", name="Favs"), self.toasts)


@needs_display
class KeepingThePageCurrentTests(_SmartCase):
    def test_refresh_only_acts_on_a_smart_page(self):
        self.win.sidebar.select("SFC")
        self.assertFalse(self.smart.refresh())
        hand_made = self.manager.create("Mine")
        self.win.refresh_library(force=True)
        self.win.sidebar.select(collection_scope(hand_made))
        self.assertFalse(self.smart.refresh())

    def test_a_burst_of_changes_reevaluates_once(self):
        slug = self.make("Favs", FAVORITES)
        self.win.sidebar.select(collection_scope(slug))
        with mock.patch.object(self.win.pages, "ensure_collection_loaded") as reload:
            self.assertTrue(self.smart.refresh())
            self.assertTrue(self.smart.refresh())
            self.pump()
        reload.assert_called_once_with(slug)

    def test_a_refresh_that_runs_after_leaving_the_page_does_nothing(self):
        slug = self.make("Favs", FAVORITES)
        self.win.sidebar.select(collection_scope(slug))
        self.smart.refresh()
        self.win.current_console = "SFC"
        with mock.patch.object(self.win.pages, "ensure_collection_loaded") as reload:
            self.pump()
        reload.assert_not_called()

    def test_a_favorite_updates_the_page_on_screen(self):
        slug = self.make("Favs", FAVORITES)
        self.win.sidebar.select(collection_scope(slug))
        grid = self.win.pages.grid_for(collection_scope(slug))
        self.assertIsNone(grid)  # nothing matched: the empty state, no grid
        self.win._toggle_favorite_from_ui(self.rom())
        self.pump()
        grid = self.win.pages.grid_for(collection_scope(slug))
        self.assertEqual([entry.rom["name"] for entry in grid.visible_entries()], ["Chrono Trigger"])

    def test_the_hooks_ask_for_a_refresh(self):
        slug = self.make("Favs", FAVORITES)
        hand_made = self.manager.create("Mine")
        with mock.patch.object(self.smart, "refresh") as refresh:
            self.win.on_game_ended(self.rom())
            self.win._after_collection_changed(hand_made)
            self.win.metadata.refresh_paths([self.rom()["path"]])
        self.assertEqual(refresh.call_count, 3)
        self.assertTrue(self.manager.is_smart(slug))


@needs_display
class TheEditorTests(_SmartCase):
    def test_a_new_playlist_starts_blank_and_cannot_be_saved_unnamed(self):
        dialog = self.editor()
        self.assertFalse(dialog.editing)
        self.assertEqual(len(dialog.rule_rows), 1)
        self.assertFalse(dialog.save_button.get_sensitive())
        self.assertFalse(dialog.save())

    def test_a_template_fills_the_rules_and_the_name(self):
        dialog = self.editor()
        ids = [template.id for template in dialog.templates]
        dialog.template_row.set_selected(ids.index("never_played") + 1)
        self.assertEqual(dialog.name_row.get_text(), self.said("smart.template.never_played"))
        self.assertEqual(dialog.definition()["rules"], [{"field": "play_count", "op": "is", "value": 0}])
        self.assertEqual(dialog.count_label.get_label(), self.said("smart.count", count=3))
        # Another template renames it, while the name is still the template's.
        dialog.template_row.set_selected(ids.index("most_played") + 1)
        self.assertEqual(dialog.name_row.get_text(), self.said("smart.template.most_played"))
        self.assertTrue(dialog.limit_row.get_enable_expansion())
        # A name of the user's own is kept.
        dialog.name_row.set_text("Mine")
        dialog.template_row.set_selected(ids.index("rom_hacks") + 1)
        self.assertEqual(dialog.name_row.get_text(), "Mine")
        dialog.template_row.set_selected(0)
        self.assertEqual(dialog.definition()["rules"], [{"field": "console", "op": "any_of", "value": []}])

    def test_the_genre_template_lists_the_librarys_genres(self):
        self.win.game_metadata.set_fields(self.rom()["path"], {"genre": "RPG"})
        self.win.game_metadata.set_fields(self.rom("SFC", 1)["path"], {"genre": "Action"})
        dialog = self.editor()
        ids = [template.id for template in dialog.templates]
        dialog.template_row.set_selected(ids.index("genre") + 1)
        self.assertTrue(dialog.genre_row.get_visible())
        self.assertEqual(dialog.genre_row.get_model().get_string(0), self.said("smart.genre.option", genre="Action", count=1))
        self.assertEqual(dialog.name_row.get_text(), "Action")
        dialog.genre_row.set_selected(1)
        self.assertEqual(dialog.name_row.get_text(), "RPG")
        self.assertEqual(dialog.count_label.get_label(), self.said("smart.count.one"))
        self.assertTrue(dialog.save())
        slug = self.manager.list_slugs("smart")[0]
        self.assertEqual(self.manager.rules(slug)["rules"][0]["value"], "RPG")

    def test_the_genre_template_with_no_genres(self):
        dialog = self.editor()
        ids = [template.id for template in dialog.templates]
        dialog.template_row.set_selected(ids.index("genre") + 1)
        self.assertEqual(dialog.genre_row.get_model().get_string(0), self.said("smart.genre.none"))
        self.assertFalse(dialog.save_button.get_sensitive())
        self.assertEqual(dialog.count_label.get_label(), self.said("smart.count.incomplete"))
        dialog.genre_row.set_visible(False)
        dialog._on_genre_changed(dialog.genre_row, None)

    def test_editing_shows_the_rules_and_saves_them(self):
        slug = self.make("SNES", {**SNES, "limit": {"count": 1, "by": "random"}})
        self.win.sidebar.select(collection_scope(slug))
        dialog = self.editor(slug)
        self.assertTrue(dialog.editing)
        self.assertIsNone(dialog.template_row)
        self.assertEqual(dialog.name_row.get_text(), "SNES")
        self.assertTrue(dialog.limit_row.get_enable_expansion())
        self.assertEqual(dialog.count_label.get_label(), self.said("smart.count.one"))
        dialog.match_row.set_selected(1)
        dialog.limit_row.set_enable_expansion(False)
        self.assertTrue(dialog.save())
        self.assertEqual(self.manager.rules(slug), {**SNES, "match": "any"})

    def test_a_name_in_use_is_refused(self):
        self.manager.create("Mine")
        dialog = self.editor()
        dialog.name_row.set_text("mine")
        dialog.rule_rows[0].field_dropdown.set_selected(
            [field.id for field in dialog.fields].index("favorite")
        )
        self.assertFalse(dialog.save())
        self.assertTrue(dialog.name_row.has_css_class("error"))
        self.assertIn(self.said("collections.toast.invalid"), self.toasts)

    def test_rules_are_added_and_removed(self):
        dialog = self.editor()
        self.assertFalse(dialog.rule_rows[0].remove_button.get_sensitive())
        row = dialog.add_rule()
        self.assertEqual(len(dialog.rule_rows), 2)
        self.assertTrue(row.remove_button.get_sensitive())
        row.remove_button.emit("clicked")
        self.assertEqual(len(dialog.rule_rows), 1)

    def test_a_rule_from_a_newer_version_is_shown_and_kept(self):
        definition = {"match": "any", "rules": [{"field": "favorite", "op": "yes"}, {"field": "status", "op": "is", "value": "Beaten"}]}
        slug = self.make("Mixed", definition)
        dialog = self.editor(slug)
        unknown = dialog.rule_rows[1]
        self.assertTrue(unknown.unknown)
        self.assertIsNone(unknown.field_dropdown)
        self.assertTrue(dialog.save())
        self.assertEqual(self.manager.rules(slug), definition)


@needs_display
class TheRuleRowTests(_SmartCase):
    def row(self, field_id, op=None):
        dialog = self.editor()
        dialog.name_row.set_text("Rows")
        row = dialog.rule_rows[0]
        row.field_dropdown.set_selected([field.id for field in dialog.fields].index(field_id))
        if op is not None:
            row.op_dropdown.set_selected(row.ops().index(op))
        return dialog, row

    def test_a_text_rule(self):
        dialog, row = self.row("genre", "contains")
        entry = row.value_widgets[0]
        self.assertFalse(dialog.save_button.get_sensitive())
        entry.set_text("rpg")
        self.assertEqual(row.rule, {"field": "genre", "op": "contains", "value": "rpg"})
        self.assertTrue(dialog.save_button.get_sensitive())
        row.op_dropdown.set_selected(row.ops().index("empty"))
        self.assertEqual(row.rule, {"field": "genre", "op": "empty"})
        self.assertEqual(row.value_widgets, [])
        # Picking the same operator again changes nothing.
        row._on_op_changed(row.op_dropdown, None)
        # Picking the same field again changes nothing either.
        row._on_field_changed(row.field_dropdown, None)
        self.assertEqual(row.rule, {"field": "genre", "op": "empty"})

    def test_a_number_rule_and_between(self):
        _dialog, row = self.row("players", "at_least")
        row.value_widgets[0].set_value(2)
        self.assertEqual(row.rule["value"], 2)
        row.op_dropdown.set_selected(row.ops().index("between"))
        low, _dash, high = row.value_widgets
        low.set_value(1)
        high.set_value(4)
        self.assertEqual(row.rule["value"], [1, 4])

    def test_a_between_rule_loaded_from_disk(self):
        slug = self.make("Range", {"match": "all", "rules": [{"field": "year", "op": "between", "value": [1990, 1995]}]})
        dialog = self.editor(slug)
        low, _dash, high = dialog.rule_rows[0].value_widgets
        self.assertEqual((low.get_value(), high.get_value()), (1990, 1995))

    def test_a_date_rule(self):
        _dialog, row = self.row("last_played", "in_last")
        spin, units = row.value_widgets
        spin.set_value(2)
        units.set_selected(smart.UNITS.index("weeks"))
        self.assertEqual(row.rule, {"field": "last_played", "op": "in_last", "value": 2, "unit": "weeks"})
        row.op_dropdown.set_selected(row.ops().index("before"))
        entry = row.value_widgets[0]
        entry.set_text(" 2020-01-01 ")
        self.assertEqual(row.rule, {"field": "last_played", "op": "before", "value": "2020-01-01"})
        # "before" to "after" both take a date: it stays.
        row.op_dropdown.set_selected(row.ops().index("after"))
        self.assertEqual(row.rule, {"field": "last_played", "op": "after", "value": "2020-01-01"})

    def test_a_choice_rule(self):
        dialog, row = self.row("console", "any_of")
        button = row.value_widgets[0]
        self.assertEqual(button.get_label(), self.said("smart.choice.pick"))
        self.assertFalse(dialog.save_button.get_sensitive())
        row.checks["SFC"].set_active(True)
        self.assertEqual(row.rule["value"], ["SFC"])
        self.assertTrue(dialog.save_button.get_sensitive())
        row.checks["FC"].set_active(True)
        self.assertEqual(len(button.get_label().split(", ")), 2)
        # "is any of" to "is none of" keeps what was ticked.
        row.op_dropdown.set_selected(row.ops().index("none_of"))
        self.assertEqual(row.rule["op"], "none_of")
        self.assertEqual(sorted(row.rule["value"]), ["FC", "SFC"])

    def test_saved_choices_the_library_does_not_offer_stay(self):
        slug = self.make("Kept", {"match": "any", "rules": [
            {"field": "console", "op": "any_of", "value": ["ZZZ"]},
            {"field": "collection", "op": "any_of", "value": ["gone"]},
            {"field": "core", "op": "any_of", "value": ["/cores/foo_libretro.so"]},
        ]})
        dialog = self.editor(slug)
        console, collection, core = dialog.rule_rows
        self.assertEqual(console.checks["ZZZ"].get_label(), "ZZZ")
        self.assertEqual(collection.checks["gone"].get_label(), "gone")
        self.assertEqual(core.checks["/cores/foo_libretro.so"].get_label(), "foo_libretro")
        self.assertTrue(all(row.checks[row.rule["value"][0]].get_active() for row in dialog.rule_rows))
        self.assertTrue(dialog.save())
        self.assertEqual(
            [rule["value"] for rule in self.manager.rules(slug)["rules"]],
            [["ZZZ"], ["gone"], ["/cores/foo_libretro.so"]],
        )

    def test_many_choices_are_counted(self):
        for index in range(3):
            self.manager.create(f"List {index}")
        _dialog, row = self.row("collection", "any_of")
        for check in row.checks.values():
            check.set_active(True)
        self.assertEqual(row.value_widgets[0].get_label(), self.said("smart.choice.many", count=3))

    def test_a_choice_with_nothing_to_choose(self):
        _dialog, row = self.row("collection", "any_of")
        popover = row.value_widgets[0].get_popover()
        labels = [w.get_label() for w in _walk(popover) if isinstance(w, Gtk.Label)]
        self.assertIn(self.said("smart.choice.none"), labels)

    def test_the_dump_choices(self):
        self.assertEqual(
            self.smart.dump_choices(),
            [
                ("verified", self.said("identity.cell.verified")),
                ("unknown", self.said("identity.cell.unknown")),
                ("not_checked", self.said("identity.cell.not_checked")),
            ],
        )
        dialog, row = self.row("dump", "any_of")
        self.assertIs(dialog.choices("dump"), dialog.choices("dump"))
        self.assertEqual(list(row.checks), ["verified", "unknown", "not_checked"])

    def test_the_core_choices_are_cached(self):
        dialog, row = self.row("core", "any_of")
        self.assertIs(dialog.choices("core"), dialog.choices("core"))
        self.assertIn("", row.checks)


@needs_display
class TheSidebarTests(_SmartCase):
    def entries(self, scope):
        caught = []
        row = self.win.sidebar.find_row(scope)
        with mock.patch.object(
            sidebar_module, "build_context_popover", lambda entries: caught.append(entries) or Gtk.Popover()
        ):
            with mock.patch.object(sidebar_module, "present_context_popover"):
                self.win.sidebar._show_menu(row, scope, 0, 0)
        return [e for e in caught[-1] if e is not SEPARATOR and not isinstance(e, Submenu)]

    def test_a_smart_row_offers_edit_and_convert(self):
        slug = self.make()
        entries = {entry[0]: entry[1] for entry in self.entries(collection_scope(slug))}
        self.assertIn(self.said("smart.edit"), entries)
        self.assertIn(self.said("smart.convert"), entries)
        with mock.patch.object(self.smart, "open_editor") as open_editor:
            entries[self.said("smart.edit")]()
        open_editor.assert_called_once_with(slug)
        with mock.patch.object(self.smart, "confirm_convert") as convert:
            entries[self.said("smart.convert")]()
        convert.assert_called_once_with(slug)

    def test_a_hand_made_row_does_not(self):
        slug = self.manager.create("Mine")
        self.win.refresh_library(force=True)
        labels = [entry[0] for entry in self.entries(collection_scope(slug))]
        self.assertNotIn(self.said("smart.edit"), labels)

    def test_the_new_button_offers_a_smart_playlist(self):
        button = self.win.sidebar.new_collection_button
        self.assertIsInstance(button, Adw.SplitButton)
        with mock.patch.object(self.smart, "open_editor") as open_editor:
            self.win.sidebar.new_smart_button.emit("clicked")
        open_editor.assert_called_once_with()

    def test_a_smart_row_has_its_own_icon(self):
        slug = self.make()
        row = self.win.sidebar.find_row(collection_scope(slug))
        icons = [w.get_icon_name() for w in _walk(row) if isinstance(w, Gtk.Image)]
        self.assertIn(SMART_PLAYLIST_ICON, icons)

    def test_the_icon_helpers(self):
        self.assertEqual(scope_icon_name(collection_scope("x")), PLAYLIST_ICON)
        self.assertEqual(scope_icon_name(collection_scope("x"), smart=True), SMART_PLAYLIST_ICON)
        self.assertEqual(console_icon(collection_scope("x"), smart=True).get_icon_name(), SMART_PLAYLIST_ICON)


@needs_display
class ThePagesTests(_SmartCase):
    def test_an_empty_smart_page_offers_its_rules(self):
        slug = self.make("Favs", FAVORITES)
        self.win.sidebar.select(collection_scope(slug))
        page = self.win.pages.page_for(collection_scope(slug))
        buttons = [w for w in _walk(page.scroll) if isinstance(w, Gtk.Button)
                   and w.get_label() == self.said("smart.empty.edit")]
        self.assertEqual(len(buttons), 1)
        with mock.patch.object(self.smart, "open_editor") as open_editor:
            buttons[0].emit("clicked")
        open_editor.assert_called_once_with(slug)

    def test_an_empty_hand_made_page_keeps_its_wording(self):
        slug = self.manager.create("Mine")
        self.win.refresh_library(force=True)
        self.win.sidebar.select(collection_scope(slug))
        page = self.win.pages.page_for(collection_scope(slug))
        titles = [w.get_title() for w in _walk(page.scroll) if isinstance(w, Adw.StatusPage)]
        self.assertIn(self.said("collections.empty.title"), titles)

    def test_the_game_menu_hides_smart_playlists(self):
        smart_slug = self.make()
        self.manager.create("Mine")
        self.win.sidebar.select(collection_scope(smart_slug))
        menu = self.win._rom_context_services
        submenu = menu._add_to_collection_submenu(self.rom())
        labels = [entry[0] for entry in submenu.entries if isinstance(entry, tuple)]
        self.assertIn("Mine", labels)
        self.assertNotIn("SNES", labels)
        self.assertIsNone(menu._remove_from_collection_entry(self.rom()))

    def test_game_details_switch_only_hand_made_playlists(self):
        self.make()
        self.manager.create("Mine")
        dialog = self.win.open_game_details(self.rom())
        titles = [row.get_title() for row in dialog.collection_rows]
        self.assertEqual(titles, ["Mine"])


@needs_display
class BigPictureTests(BigPictureCase):
    def test_the_collections_card_shows_the_smart_icon(self):
        from openemux.ui.bigpicture.cards import card_for

        manager = self.win.collection_manager
        slug = manager.create_smart("SNES", SNES)
        self.win.refresh_library(force=True)
        card = card_for(self.shell, collection_scope(slug))
        self.assertEqual(card.style_kind, "collection")
        icons = [w.get_icon_name() for w in _walk(card) if isinstance(w, Gtk.Image)]
        self.assertIn(SMART_PLAYLIST_ICON, icons)
        page = self.shell.collections_page()
        page.refresh()
        self.assertIn(collection_scope(slug), [card.scope_id for card in page.cards])
        self.assertEqual(self.shell.game_count(collection_scope(slug)), 2)

if __name__ == "__main__":
    unittest.main()
