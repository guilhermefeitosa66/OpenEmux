"""The data-driven half of a ROM's context menu (issue #245).

`ui/rom_context.py` had no test file and sat at 10% coverage, while it decides
what a right-click actually offers: which submenus appear at all, and which row
in each carries the check mark. Every one of those decisions is an `if` over
config and catalog state -- no widgets involved -- so a fake window is enough,
and getting one wrong shows up as a menu that quietly lies about what is
selected.
"""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from openemux.core.cores import CoreCatalog
from openemux.core.scraper import COVER_ART, LABEL_ART
from openemux.ui.context_menu import SEPARATOR, Submenu
from openemux.ui.rom_context import RomContextMenuServices, card_menu_entries

CHECK = "emblem-ok-symbolic"


class _Core:
    def __init__(self, filename, display_name, version=""):
        self.filename = filename
        self.display_name = display_name
        self.version = version
        self.installed = True


class _CoreCatalog:
    def __init__(self, cores=(), downloadable=()):
        self._cores = list(cores)
        self._downloadable = list(downloadable)

    def cores_for_console(self, _console):
        return list(self._cores)

    def downloadable_for_console(self, _console):
        return list(self._downloadable)

    def display_name_for(self, filename):
        for core in self._cores:
            if core.filename == filename:
                return core.display_name
        return filename

    # The real labels (issue 1405), over these cores.
    version_label = staticmethod(lambda name, version: f"{name} {version}")

    def label(self, core):
        return CoreCatalog.label(self, core)

    def label_for(self, filename):
        for core in self._cores:
            if core.filename == filename:
                return self.label(core)
        return self.display_name_for(filename)


class _ShaderCatalog:
    def __init__(self, options=()):
        self.options = list(options)
        self.show_all_asked = None

    def get_options(self, show_all=False):
        self.show_all_asked = show_all
        return list(self.options)

    def label_for_shader(self, shader_id):
        return f"label:{shader_id}"


class _CollectionManager:
    def __init__(self, collections=(), members=()):
        self._collections = list(collections)
        self._members = set(members)

    def list_collections(self):
        return list(self._collections)

    def contains(self, slug, path):
        return (slug, path) in self._members

    def is_smart(self, slug):
        return any(c["slug"] == slug and c.get("kind") == "smart" for c in self._collections)


class _SavedColors:
    """The saved custom colors (issue 983) the submenu reads."""

    def __init__(self, saved):
        self._saved = list(saved)

    def saved_colors(self):
        return list(self._saved)


class _Config:
    def __init__(self, **overrides):
        self.cartridge_colors = _SavedColors(overrides.get("saved_colors", ()))
        self._rom_core = overrides.get("rom_core", {})
        self._console_core = overrides.get("console_core", {})
        self._rom_shader = overrides.get("rom_shader", {})
        self._console_shader = overrides.get("console_shader", {})
        self._rom_color = overrides.get("rom_color", {})
        self._shader_settings = overrides.get("shader_settings", {})
        # A directory that does not exist is a console with no saves, which is
        # what most of these tests want; list_states() answers [] for it.
        self.states_dir = overrides.get("states_dir", Path("/nonexistent/states"))

    def get_rom_core_override(self, path):
        return self._rom_core.get(path)

    def get_console_core_override(self, console):
        return self._console_core.get(console)

    def get_rom_shader_override(self, path):
        return self._rom_shader.get(path)

    def get_shader_for_console(self, console):
        return self._console_shader.get(console, "none")

    def get_rom_cartridge_color_override(self, path):
        return self._rom_color.get(path)

    def get_shader_settings(self):
        return dict(self._shader_settings)

    def get_console_states_dir(self, _console):
        return self.states_dir


class _Statuses:
    """The metadata store, as far as the status submenu reads it (issue 1171)."""

    def __init__(self, statuses):
        self.statuses = statuses

    def value(self, path, field):
        return self.statuses.get(path, "") if field == "status" else ""


class _Hidden:
    """The window's hidden games (issue 1459)."""

    def __init__(self, paths):
        self.paths = set(paths)
        self.calls = []

    def is_hidden(self, rom):
        return rom.get("path") in self.paths

    def set_hidden(self, roms, hidden):
        self.calls.append((roms, hidden))


class _Window:
    """Exactly the surface RomContextMenuServices reads off the window."""

    def __init__(self, **kwargs):
        self.config_manager = kwargs.get("config", _Config())
        self.core_catalog = kwargs.get("core_catalog", _CoreCatalog())
        self.shader_catalog = kwargs.get("shader_catalog", _ShaderCatalog())
        self.collection_manager = kwargs.get("collections", _CollectionManager())
        self.current_console = kwargs.get("current_console", "SFC")
        self.current_view_mode = kwargs.get("view_mode", "cover")
        self.selected = kwargs.get("selected", [])
        self.auto_state = kwargs.get("auto_state", False)
        self.play_together_ok = kwargs.get("play_together", False)
        self.game_metadata = _Statuses(kwargs.get("statuses", {}))
        self.hidden_games = _Hidden(kwargs.get("hidden", ()))
        self.calls = []

    def t(self, key, **params):
        return key if not params else f"{key}({','.join(sorted(params))})"

    def has_auto_state(self, rom):
        # Whether Play would resume this game (issue 910): a read, not an action.
        return self.auto_state

    def can_play_together(self, rom):
        # Whether "Play together" is offered (issue 1075): a read, not an action.
        return self.play_together_ok

    def _target_roms_for(self, rom):
        return list(self.selected) if rom in self.selected and len(self.selected) > 1 else [rom]

    def __getattr__(self, name):
        # Every win.<action>(...) the menu wires up: recorded, never executed
        # for real.
        if name.startswith("_"):
            raise AttributeError(name)

        def _record(*args, **kwargs):
            self.calls.append((name, args, kwargs))

        return _record


ROM = {"console": "SFC", "path": "/roms/SFC/Game.sfc", "name": "Game"}


def _labels(submenu):
    return [entry[0] for entry in submenu.entries if entry is not SEPARATOR]


def _checked(submenu):
    return [
        entry[0]
        for entry in submenu.entries
        if entry is not SEPARATOR and len(entry) > 2 and entry[2] == CHECK
    ]


def _by_title(entries, title):
    for entry in entries:
        if isinstance(entry, Submenu) and entry.label == title:
            return entry
    return None


class WhichSubmenusAppearTests(unittest.TestCase):
    def test_the_bare_case_offers_load_state_shader_and_collections(self):
        # No cores installed, not a cartridge view, not inside a collection.
        # The shader submenu stays: even with no presets it carries the "use
        # the console's choice" row, which is a real thing to pick.
        services = RomContextMenuServices(_Window(view_mode="cover"))
        entries = services.build_submenus(ROM)
        self.assertEqual(
            [entry.label for entry in entries if isinstance(entry, Submenu)],
            ["context.load_state", "context.status", "context.shader", "context.add_to_collection"],
        )

    def test_a_cover_view_is_not_a_cartridge_view(self):
        # normalize_view_mode() defaults an unknown value to "cartridge", so
        # the absence has to be checked against a real mode, not a typo.
        services = RomContextMenuServices(_Window(view_mode="cover"))
        self.assertIsNone(
            _by_title(services.build_submenus(ROM), "context.cartridge_color")
        )

    def test_load_state_comes_first_and_collections_last(self):
        # Deliberate ordering: resuming is what the menu is reached for during
        # play; filing a game away is housekeeping.
        services = RomContextMenuServices(
            _Window(core_catalog=_CoreCatalog([_Core("snes9x_libretro.so", "Snes9x")]))
        )
        entries = services.build_submenus(ROM)
        self.assertEqual(entries[0].label, "context.load_state")
        self.assertEqual(entries[-4].label, "context.add_to_collection")
        # Hide (issue 1459) is the other way to file a game away.
        self.assertEqual(entries[-3][0], "context.hide")
        # Share nearby (issue #589) follows the collections, and sending the
        # saves alone (issue 1222) closes the list.
        self.assertEqual(entries[-2][0], "share.menu.single")
        self.assertEqual(entries[-1][0], "share.menu.saves_single")

    def test_hide_acts_on_the_selection_and_reads_unhide_on_a_hidden_game(self):
        # Issue 1459.
        other = {**ROM, "path": "/roms/SFC/Other.sfc"}
        window = _Window(selected=[ROM, other])
        entry = RomContextMenuServices(window).build_submenus(ROM)[-3]
        self.assertEqual(entry[0], "context.hide.many(count)")
        entry[1]()
        self.assertEqual(window.hidden_games.calls, [([ROM, other], True)])
        window = _Window(hidden=[ROM["path"]])
        entry = RomContextMenuServices(window).build_submenus(ROM)[-3]
        self.assertEqual((entry[0], entry[2]), ("context.unhide", "view-reveal-symbolic"))
        entry[1]()
        self.assertEqual(window.hidden_games.calls, [([ROM], False)])
        window = _Window(selected=[ROM, other], hidden=[ROM["path"], other["path"]])
        entry = RomContextMenuServices(window).build_submenus(ROM)[-3]
        self.assertEqual(entry[0], "context.unhide.many(count)")

    def test_play_together_follows_start_fresh_where_it_is_offered(self):
        # Issue 1075: only on the consoles that can be played together;
        # issue 1105: a submenu, to host the game or to join from it.
        window = _Window(auto_state=True, play_together=True)
        entries = RomContextMenuServices(window).build_submenus(ROM)
        labels = [getattr(e, "label", None) or e[0] for e in entries if e is not SEPARATOR]
        start = labels.index("context.start_fresh")
        self.assertEqual(labels[start + 1], "netplay.menu.play_together")
        menu = [e for e in entries if isinstance(e, Submenu) and e.label == "netplay.menu.play_together"][0]
        self.assertEqual((menu.label, menu.icon_name), ("netplay.menu.play_together", "system-users-symbolic"))
        self.assertEqual([e[0] for e in menu.entries], ["netplay.menu.host", "netplay.menu.join_game"])
        menu.entries[0][1]()
        menu.entries[1][1]()
        self.assertEqual(window.calls, [("play_together", (ROM,), {}), ("join_game", (ROM,), {})])
        plain = RomContextMenuServices(_Window(auto_state=True)).build_submenus(ROM)
        self.assertNotIn("netplay.menu.play_together", [getattr(e, "label", None) for e in plain])

    def test_share_offers_the_game_or_the_selection_it_belongs_to(self):
        other = {**ROM, "path": "/roms/SFC/Other.sfc"}
        window = _Window(selected=[ROM, other])
        label, callback, icon = RomContextMenuServices(window).build_submenus(ROM)[-2]
        self.assertEqual((label, icon), ("share.menu.many(count)", "openemux-share-symbolic"))
        callback()
        self.assertEqual(window.calls[-1], ("share_roms", ([ROM, other],), {}))
        label, callback, _icon = RomContextMenuServices(window).build_submenus(ROM)[-1]
        self.assertEqual(label, "share.menu.saves_many(count)")
        callback()
        self.assertEqual(window.calls[-1], ("share_roms", ([ROM, other],), {"saves_only": True}))
        entries = RomContextMenuServices(_Window(selected=[other])).build_submenus(ROM)
        self.assertEqual([entries[-2][0], entries[-1][0]], ["share.menu.single", "share.menu.saves_single"])

    def test_a_rom_with_no_console_or_path_gets_no_per_rom_submenu(self):
        # Both are keys into config overrides; without them there is nothing
        # to store a choice against.
        window = _Window(
            core_catalog=_CoreCatalog([_Core("snes9x_libretro.so", "Snes9x")]),
            shader_catalog=_ShaderCatalog([("crt", "CRT")]),
        )
        services = RomContextMenuServices(window)
        for broken in ({"console": "SFC"}, {"path": "/x.sfc"}, {}):
            with self.subTest(rom=broken):
                titles = [
                    entry.label
                    for entry in services.build_submenus({**broken, "name": "x"})
                    if isinstance(entry, Submenu)
                ]
                self.assertNotIn("context.core", titles)
                self.assertNotIn("context.shader", titles)
                if "path" not in broken:
                    self.assertNotIn("context.status", titles)
                # This one used to index rom["console"] directly and raise
                # KeyError out of the right-click.
                self.assertNotIn("context.load_state", titles)


class CoreSubmenuTests(unittest.TestCase):
    def _services(self, **kwargs):
        cores = [_Core("snes9x_libretro.so", "Snes9x"), _Core("bsnes_libretro.so", "bsnes")]
        kwargs.setdefault("core_catalog", _CoreCatalog(cores))
        return RomContextMenuServices(_Window(**kwargs))

    def test_no_installed_core_means_no_submenu_rather_than_an_empty_one(self):
        services = RomContextMenuServices(_Window(core_catalog=_CoreCatalog([])))
        self.assertIsNone(_by_title(services.build_submenus(ROM), "context.core"))

    def test_automatic_is_checked_while_the_rom_has_no_override(self):
        submenu = _by_title(self._services().build_submenus(ROM), "context.core")
        self.assertEqual(_checked(submenu), ["context.core.automatic(core)"])

    def test_the_overridden_core_is_the_one_checked(self):
        services = self._services(
            config=_Config(rom_core={ROM["path"]: "bsnes_libretro.so"})
        )
        submenu = _by_title(services.build_submenus(ROM), "context.core")
        self.assertEqual(_checked(submenu), ["bsnes"])

    def test_every_installed_core_is_listed_by_display_name(self):
        submenu = _by_title(self._services().build_submenus(ROM), "context.core")
        self.assertEqual(_labels(submenu)[1:], ["Snes9x", "bsnes"])

    def test_optional_cores_not_downloaded_yet_close_the_list(self):
        # Issue 1025: choosing one downloads it, through the window.
        cores = [_Core("snes9x_libretro.so", "Snes9x")]
        catalog = _CoreCatalog(cores, downloadable=[_Core("pokedaisy_libretro.so", "PokeDaisy · download")])
        submenu = _by_title(
            self._services(core_catalog=catalog).build_submenus(ROM), "context.core"
        )
        self.assertEqual(_labels(submenu)[1:], ["Snes9x", "PokeDaisy · download"])

    def test_picking_automatic_clears_the_override(self):
        window = _Window(core_catalog=_CoreCatalog([_Core("snes9x_libretro.so", "S")]))
        submenu = _by_title(
            RomContextMenuServices(window).build_submenus(ROM), "context.core"
        )
        submenu.entries[0][1]()
        self.assertEqual(window.calls, [("set_rom_core", (ROM, None), {})])

    def test_picking_a_core_stores_that_filename(self):
        window = _Window(core_catalog=_CoreCatalog([_Core("snes9x_libretro.so", "S")]))
        submenu = _by_title(
            RomContextMenuServices(window).build_submenus(ROM), "context.core"
        )
        submenu.entries[-1][1]()
        self.assertEqual(
            window.calls, [("set_rom_core", (ROM, "snes9x_libretro.so"), {})]
        )

    def test_the_automatic_row_names_the_console_override_when_there_is_one(self):
        # The row has to say what "automatic" would actually run, or the user
        # cannot tell what they are choosing between.
        services = self._services(
            config=_Config(console_core={"SFC": "bsnes_libretro.so"})
        )
        self.assertEqual(services._auto_core_label("SFC"), "bsnes")

    def test_otherwise_it_names_the_first_resolvable_core(self):
        self.assertEqual(self._services()._auto_core_label("SFC"), "Snes9x")

    def test_each_core_and_automatic_carry_the_version(self):
        # Issue 1405: "Snes9x v1.61"; a core whose .info says "Git" is its name alone.
        cores = [_Core("snes9x_libretro.so", "Snes9x", "1.61"), _Core("bsnes_libretro.so", "bsnes", "Git")]
        services = self._services(core_catalog=_CoreCatalog(cores))
        submenu = _by_title(services.build_submenus(ROM), "context.core")
        self.assertEqual(_labels(submenu)[1:], ["Snes9x v1.61", "bsnes"])
        self.assertEqual(services._auto_core_label("SFC"), "Snes9x v1.61")
        services = self._services(
            core_catalog=_CoreCatalog(cores), config=_Config(console_core={"SFC": "snes9x_libretro.so"})
        )
        self.assertEqual(services._auto_core_label("SFC"), "Snes9x v1.61")

    def test_and_says_so_when_nothing_would_run(self):
        services = RomContextMenuServices(_Window(core_catalog=_CoreCatalog([])))
        self.assertEqual(services._auto_core_label("SFC"), "context.core.none")


class ShaderSubmenuTests(unittest.TestCase):
    def _services(self, **kwargs):
        kwargs.setdefault(
            "shader_catalog", _ShaderCatalog([("crt", "CRT"), ("lcd", "LCD")])
        )
        return RomContextMenuServices(_Window(**kwargs))

    def test_the_console_default_is_checked_while_the_rom_has_no_override(self):
        submenu = _by_title(self._services().build_submenus(ROM), "context.shader")
        self.assertEqual(_checked(submenu), ["context.shader.use_console(shader)"])

    def test_an_override_moves_the_check_to_that_shader(self):
        services = self._services(config=_Config(rom_shader={ROM["path"]: "lcd"}))
        submenu = _by_title(services.build_submenus(ROM), "context.shader")
        self.assertEqual(_checked(submenu), ["LCD"])

    def test_the_full_list_is_asked_for_only_when_the_setting_says_so(self):
        catalog = _ShaderCatalog([("crt", "CRT")])
        services = self._services(
            shader_catalog=catalog,
            config=_Config(shader_settings={"show_all_shaders": True}),
        )
        services.build_submenus(ROM)
        self.assertTrue(catalog.show_all_asked)

    def test_and_the_curated_list_otherwise(self):
        catalog = _ShaderCatalog([("crt", "CRT")])
        services = self._services(shader_catalog=catalog)
        services.build_submenus(ROM)
        self.assertFalse(catalog.show_all_asked)


class CartridgeColorSubmenuTests(unittest.TestCase):
    """Back in the menu (issue 1087) after issue 1082 took it out."""

    def _services(self, window):
        return RomContextMenuServices(window)

    def test_it_is_absent_outside_cartridge_view(self):
        services = RomContextMenuServices(_Window(view_mode="cover"))
        self.assertIsNone(_by_title(services.build_submenus(ROM), "context.cartridge_color"))

    def test_it_is_absent_for_a_rom_with_no_console(self):
        services = RomContextMenuServices(_Window(view_mode="cartridge"))
        rom = {"path": "/roms/x.bin", "name": "x"}
        self.assertIsNone(services._cartridge_color_submenu(rom))

    def test_it_is_absent_when_the_console_has_fewer_than_two_shells(self):
        # A menu with one choice is noise.
        from unittest.mock import patch

        from openemux.core import cartridge_render

        services = RomContextMenuServices(_Window(view_mode="cartridge"))
        with patch.object(cartridge_render, "frame_colors_for", return_value=["default"]):
            self.assertIsNone(_by_title(services.build_submenus(ROM), "context.cartridge_color"))

    def test_the_default_shell_is_checked_while_there_is_no_override(self):
        from unittest.mock import patch

        from openemux.core import cartridge_colors, cartridge_render

        services = RomContextMenuServices(_Window(view_mode="cartridge"))
        with patch.object(
            cartridge_render,
            "frame_colors_for",
            return_value=[cartridge_colors.DEFAULT_COLOR_ID, "black", "red"],
        ), patch.object(cartridge_render, "supports_custom_color", return_value=False):
            submenu = _by_title(services.build_submenus(ROM), "context.cartridge_color")
        self.assertEqual(_checked(submenu), ["cartridge_color.default"])
        # Every named color carries its swatch.
        rows = [entry for entry in submenu.entries if entry is not SEPARATOR]
        self.assertEqual([row[3] for row in rows[1:]], ["#26262A", "#B23A34"])


class CustomCartridgeColorEntriesTests(unittest.TestCase):
    """Any shell color (issue 983): the game's own, then the picker."""

    def _submenu(self, override=None, supported=True, saved=(), selected=(), colors=None):
        from unittest.mock import patch

        from openemux.core import cartridge_colors, cartridge_render

        overrides = override if isinstance(override, dict) else (
            {ROM["path"]: override} if override else {}
        )
        window = _Window(
            view_mode="cartridge",
            selected=list(selected),
            config=_Config(rom_color=overrides, saved_colors=saved),
        )
        services = RomContextMenuServices(window)
        title = "context.cartridge_color"
        if len(selected) > 1:
            title = "context.cartridge_color.many(count)"
        with patch.object(
            cartridge_render,
            "frame_colors_for",
            return_value=colors or [cartridge_colors.DEFAULT_COLOR_ID, "black"],
        ), patch.object(cartridge_render, "supports_custom_color", return_value=supported):
            return window, _by_title(services.build_submenus(ROM), title)

    def test_the_picker_closes_the_menu(self):
        window, submenu = self._submenu()
        last = submenu.entries[-1]
        self.assertEqual(last[0], "cartridge_color.pick")
        self.assertIs(submenu.entries[-2], SEPARATOR)
        self.assertEqual(_checked(submenu), ["cartridge_color.default"])
        last[1]()
        self.assertEqual(
            window.calls, [("open_cartridge_color_dialog", (ROM,), {"targets": [ROM]})]
        )

    def test_a_custom_color_is_listed_checked_with_its_swatch(self):
        window, submenu = self._submenu(override="#d23c2a")
        row = submenu.entries[-2]
        self.assertEqual(row[0], "cartridge_color.custom_hex(hex)")
        self.assertEqual(row[3], "#d23c2a")
        self.assertEqual(_checked(submenu), ["cartridge_color.custom_hex(hex)"])
        row[1]()
        self.assertEqual(window.calls, [("set_rom_cartridge_color", (ROM, "#d23c2a"), {})])

    def test_the_default_row_clears_the_override(self):
        window, submenu = self._submenu(override="black")
        submenu.entries[0][1]()
        self.assertEqual(window.calls, [("set_rom_cartridge_color", (ROM, None), {})])

    def test_saved_colors_follow_the_game_s_own(self):
        window, submenu = self._submenu(override="#d23c2a", saved=["#111111", "#222222"])
        rows = submenu.entries[-4:-1]
        self.assertEqual([row[3] for row in rows], ["#d23c2a", "#111111", "#222222"])
        self.assertEqual([row[2] for row in rows], ["emblem-ok-symbolic", None, None])
        rows[2][1]()
        self.assertEqual(window.calls, [("set_rom_cartridge_color", (ROM, "#222222"), {})])

    def test_a_saved_game_color_is_listed_once(self):
        _window, submenu = self._submenu(override="#222222", saved=["#111111", "#222222"])
        rows = submenu.entries[-3:-1]
        self.assertEqual([row[3] for row in rows], ["#111111", "#222222"])

    def test_no_picker_where_no_custom_shell_can_be_made(self):
        _window, submenu = self._submenu(supported=False, saved=["#111111"])
        labels = [entry[0] for entry in submenu.entries if entry is not SEPARATOR]
        self.assertNotIn("cartridge_color.pick", labels)
        self.assertNotIn("cartridge_color.custom_hex(hex)", labels)
        self.assertIsNot(submenu.entries[-1], SEPARATOR)

    def test_the_game_s_custom_color_is_listed_even_without_the_picker(self):
        _window, submenu = self._submenu(override="#d23c2a", supported=False, saved=["#111111"])
        self.assertEqual(submenu.entries[-1][0], "cartridge_color.custom_hex(hex)")
        self.assertEqual(submenu.entries[-1][3], "#d23c2a")
        self.assertEqual(_checked(submenu), ["cartridge_color.custom_hex(hex)"])

    def test_an_id_outside_the_table_is_title_cased(self):
        from openemux.core import cartridge_colors

        _window, submenu = self._submenu(
            colors=[cartridge_colors.DEFAULT_COLOR_ID, "black", "sea-foam"], supported=False
        )
        self.assertIn("Sea Foam", _labels(submenu))


class CartridgeColorOnASelectionTests(unittest.TestCase):
    """One color for every selected game (issue 1087)."""

    OTHER = {"console": "SFC", "path": "/roms/SFC/Other.sfc", "name": "Other"}

    def _submenu(self, overrides, **kwargs):
        return CustomCartridgeColorEntriesTests._submenu(
            self, override=overrides, selected=[ROM, self.OTHER], **kwargs
        )

    def test_the_title_counts_the_games_and_a_pick_colors_them_all(self):
        window, submenu = self._submenu({})
        black = next(e for e in submenu.entries if e is not SEPARATOR and e[0] == "cartridge_color.black")
        black[1]()
        self.assertEqual(
            window.calls, [("set_rom_cartridge_colors", ([ROM, self.OTHER], "black"), {})]
        )

    def test_a_color_they_all_wear_is_checked(self):
        _window, submenu = self._submenu({ROM["path"]: "black", self.OTHER["path"]: "black"})
        self.assertEqual(_checked(submenu), ["cartridge_color.black"])

    def test_different_colors_check_nothing(self):
        _window, submenu = self._submenu({ROM["path"]: "black", self.OTHER["path"]: "#d23c2a"})
        self.assertEqual(_checked(submenu), [])
        # Mixed: no game's own custom color is singled out.
        self.assertNotIn("#d23c2a", [e[3] for e in submenu.entries if e is not SEPARATOR])

    def test_the_picker_gets_the_whole_selection(self):
        window, submenu = self._submenu({})
        submenu.entries[-1][1]()
        self.assertEqual(
            window.calls,
            [("open_cartridge_color_dialog", (ROM,), {"targets": [ROM, self.OTHER]})],
        )


class CollectionEntriesTests(unittest.TestCase):
    def test_every_collection_is_listed_with_membership_marked(self):
        collections = [
            {"name": "Fighting", "slug": "fighting"},
            {"name": "To Finish", "slug": "to-finish"},
        ]
        window = _Window(
            collections=_CollectionManager(
                collections, members={("fighting", ROM["path"])}
            )
        )
        submenu = _by_title(
            RomContextMenuServices(window).build_submenus(ROM),
            "context.add_to_collection",
        )
        self.assertEqual(_checked(submenu), ["Fighting"])
        self.assertIn("To Finish", _labels(submenu))

    def test_creating_a_new_collection_is_always_offered(self):
        window = _Window(collections=_CollectionManager([]))
        submenu = _by_title(
            RomContextMenuServices(window).build_submenus(ROM),
            "context.add_to_collection",
        )
        self.assertEqual(_labels(submenu), ["collections.new"])

    def test_remove_appears_only_while_viewing_a_collection(self):
        outside = RomContextMenuServices(_Window(current_console="SFC"))
        self.assertNotIn(
            "context.remove_from_collection",
            [e[0] for e in outside.build_submenus(ROM) if isinstance(e, tuple)],
        )

        inside = RomContextMenuServices(_Window(current_console="col:fighting"))
        self.assertIn(
            "context.remove_from_collection",
            [e[0] for e in inside.build_submenus(ROM) if isinstance(e, tuple)],
        )


class LoadStateSubmenuTests(unittest.TestCase):
    def test_empty_slots_stay_visible_and_insensitive(self):
        # The numbering must not shift around as saves come and go.
        with tempfile.TemporaryDirectory() as tmp:
            window = _Window(config=_Config(states_dir=Path(tmp)))
            submenu = _by_title(
                RomContextMenuServices(window).build_submenus(ROM),
                "context.load_state",
            )
            self.assertEqual(len(submenu.entries), 10)
            for entry in submenu.entries:
                self.assertIsNone(entry[1], "an empty slot must not be clickable")
                self.assertIn("states.slot_empty", entry[0])

    def test_a_saved_slot_is_stamped_and_launches_from_there(self):
        with tempfile.TemporaryDirectory() as tmp:
            states = Path(tmp)
            (states / "Game.state3").write_bytes(b"save")
            window = _Window(config=_Config(states_dir=states))
            submenu = _by_title(
                RomContextMenuServices(window).build_submenus(ROM),
                "context.load_state",
            )
            slot3 = submenu.entries[3]
            self.assertIn("states.slot_stamped", slot3[0])
            self.assertIsNotNone(slot3[1])
            slot3[1]()
            self.assertEqual(window.calls, [("launch_rom_at_state", (ROM, 3), {})])


class PlayFromSubmenuTests(unittest.TestCase):
    """Issue 1215: "Play from" lists the game's starting points, first of the play rows."""

    class _Points:
        def __init__(self, rows):
            self.rows = rows

        def play_from_entries(self, rom):
            return self.rows

    def test_no_starting_points_no_submenu(self):
        window = _Window()
        self.assertIsNone(_by_title(RomContextMenuServices(window).build_submenus(ROM), "context.play_from"))
        window.starting_point_actions = self._Points([])
        self.assertIsNone(_by_title(RomContextMenuServices(window).build_submenus(ROM), "context.play_from"))

    def test_one_row_per_point_before_load_state(self):
        window = _Window()
        window.starting_point_actions = self._Points([("Final level", lambda: None, None)])
        entries = RomContextMenuServices(window).build_submenus(ROM)
        submenu = _by_title(entries, "context.play_from")
        self.assertEqual([row[0] for row in submenu.entries], ["Final level"])
        self.assertLess(entries.index(submenu), entries.index(_by_title(entries, "context.load_state")))


class TheDetailsRowTests(unittest.TestCase):
    """Issue 913: the first row of the menu opens the game details."""

    def test_it_comes_first_when_the_window_is_there(self):
        entries = card_menu_entries(_Card(services=RomContextMenuServices(_Window())))
        self.assertEqual(entries[0][:2], ("context.details", "rom.details"))

    def test_without_the_window_there_is_no_dialog_to_open(self):
        entries = card_menu_entries(_Card())
        self.assertNotIn("rom.details", [e[1] for e in entries if isinstance(e, tuple)])


class StartFreshTests(unittest.TestCase):
    """Issue 910: a launch that skips the automatic save state, once."""

    def test_it_is_offered_only_over_an_automatic_state(self):
        entries = RomContextMenuServices(_Window(view_mode="cover")).build_submenus(ROM)
        self.assertNotIn("context.start_fresh", [e[0] for e in entries if isinstance(e, tuple)])

    def test_it_sits_right_after_load_state_and_launches_without_the_state(self):
        window = _Window(view_mode="cover", auto_state=True)
        window.game = mock.Mock()
        entries = RomContextMenuServices(window).build_submenus(ROM)
        self.assertEqual(entries[0].label, "context.load_state")
        label, callback, icon = entries[1]
        self.assertEqual((label, icon), ("context.start_fresh", "view-refresh-symbolic"))
        callback()
        window.game.launch.assert_called_once_with(ROM, resume=False)


class _Card:
    """The surface `card_menu_entries` reads. The card is never driven."""

    def __init__(self, **kwargs):
        self.rom = kwargs.get("rom", ROM)
        self.cartridge_frame_path = kwargs.get("frame")
        self.context_services = kwargs.get("services")
        self.on_rename_rom = kwargs.get("on_rename")
        self.on_delete_rom = kwargs.get("on_delete")
        self._favorite = kwargs.get("favorite", False)
        self._label = kwargs.get("label", True)
        self._local_art = set(kwargs.get("local_art", ()))
        self.asked = []

    def t(self, key, **params):
        return key

    def is_favorite(self, _rom):
        return self._favorite

    def supports_label(self):
        return self._label

    def has_local_cover(self, _rom, art_dir):
        self.asked.append(art_dir)
        return art_dir in self._local_art


def _rows(entries):
    return [entry[0] for entry in entries if entry is not SEPARATOR
            and not isinstance(entry, Submenu)]


class TheRowsACardOffersTests(unittest.TestCase):
    """The half of the menu the card used to build inside itself (issue #238)."""

    def test_the_bare_card_offers_the_favourite_toggle_and_reveal(self):
        entries = card_menu_entries(_Card())
        self.assertEqual(_rows(entries), ["context.favorite.add", "context.reveal"])

    def test_a_favourite_offers_to_stop_being_one(self):
        entries = card_menu_entries(_Card(favorite=True))
        self.assertIn("context.favorite.remove", _rows(entries))

    def test_rename_and_delete_appear_only_where_the_grid_wired_them(self):
        entries = card_menu_entries(
            _Card(on_rename=lambda *_a: None, on_delete=lambda *_a: None)
        )
        self.assertEqual(
            _rows(entries)[-2:], ["context.rename", "context.delete"]
        )

    def test_artwork_with_nothing_stored_locally_offers_no_removal(self):
        card = _Card()
        artwork = _by_title(card_menu_entries(card), "context.cover.artwork")
        self.assertEqual(_labels(artwork), ["context.cover.choose"])

    def test_artwork_already_on_disk_can_be_taken_off_again(self):
        card = _Card(local_art=(COVER_ART,))
        artwork = _by_title(card_menu_entries(card), "context.cover.artwork")
        self.assertEqual(
            _labels(artwork), ["context.cover.choose", "context.cover.remove"]
        )

    def test_a_cartridge_card_asks_about_the_label_rather_than_the_cover(self):
        # Issue #77: one artwork kind at a time, and it follows what the card
        # is showing rather than the console's default.
        card = _Card(frame="/frames/fc.png", label=True, local_art=(LABEL_ART,))
        artwork = _by_title(card_menu_entries(card), "context.label.artwork")
        self.assertEqual(card.asked, [LABEL_ART])
        self.assertIn("context.label.remove", _labels(artwork))

    def test_a_console_whose_cartridge_carries_no_label_keeps_the_cover(self):
        card = _Card(frame="/frames/ps.png", label=False)
        self.assertIsNotNone(
            _by_title(card_menu_entries(card), "context.cover.artwork")
        )

    def test_with_the_details_the_artwork_rows_leave_the_menu(self):
        # Issue 1082: sync, manage, choose and remove are the Artwork tab's.
        card = _Card(services=RomContextMenuServices(_Window()), local_art=(COVER_ART,))
        entries = card_menu_entries(card)
        rows = _rows(entries)
        for gone in ("context.cover.sync", "context.label.sync", "context.metadata"):
            self.assertNotIn(gone, rows)
        self.assertIsNone(_by_title(entries, "context.cover.artwork"))
        titles = [entry.label for entry in entries if isinstance(entry, Submenu)]
        self.assertIn("context.load_state", titles)

    def test_a_multi_selection_edits_every_game_s_metadata(self):
        other = dict(ROM, path="/roms/SFC/other.sfc")
        window = _Window(selected=[ROM, other])
        entries = card_menu_entries(_Card(services=RomContextMenuServices(window)))
        self.assertEqual(entries[0][:2], ("context.metadata.many", "rom.metadata"))
        self.assertNotIn("rom.details", [e[1] for e in entries if isinstance(e, tuple)])


if __name__ == "__main__":
    unittest.main()


class StatusSubmenuTests(unittest.TestCase):
    """The play status in the menu (issue 1171)."""

    def test_no_status_is_checked_on_a_game_without_one(self):
        services = RomContextMenuServices(_Window())
        menu = _by_title(services.build_submenus(ROM), "context.status")
        self.assertEqual(
            _labels(menu),
            ["play_status.none", "play_status.want_to_play", "play_status.playing",
             "play_status.beaten", "play_status.completed", "play_status.mastered",
             "play_status.dropped"],
        )
        self.assertEqual(_checked(menu), ["play_status.none"])

    def test_the_game_s_status_is_checked_and_a_pick_sets_it(self):
        window = _Window(statuses={ROM["path"]: "beaten"})
        menu = _by_title(RomContextMenuServices(window).build_submenus(ROM), "context.status")
        self.assertEqual(_checked(menu), ["play_status.beaten"])
        dropped = [e for e in menu.entries if e is not SEPARATOR and e[0] == "play_status.dropped"][0]
        dropped[1]()
        self.assertEqual(window.calls[-1], ("set_play_status", ([ROM], "dropped"), {}))

    def test_a_selection_is_set_together_and_mixed_checks_nothing(self):
        other = {"console": "SFC", "path": "/roms/SFC/Other.sfc", "name": "Other"}
        window = _Window(selected=[ROM, other], statuses={ROM["path"]: "playing"})
        menu = _by_title(RomContextMenuServices(window).build_submenus(ROM), "context.status.many(count)")
        self.assertEqual(_checked(menu), [])
        menu.entries[0][1]()
        self.assertEqual(window.calls[-1], ("set_play_status", ([ROM, other], ""), {}))

    def test_a_selection_that_agrees_is_checked(self):
        other = {"console": "SFC", "path": "/roms/SFC/Other.sfc", "name": "Other"}
        window = _Window(
            selected=[ROM, other], statuses={ROM["path"]: "playing", other["path"]: "playing"}
        )
        menu = _by_title(RomContextMenuServices(window).build_submenus(ROM), "context.status.many(count)")
        self.assertEqual(_checked(menu), ["play_status.playing"])
