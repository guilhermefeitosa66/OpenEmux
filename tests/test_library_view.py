import unittest

from openemux.core.library_view import (
    SURFACE_NOTCH,
    WHEEL_NOTCH,
    ScrollZoomAccumulator,
    pinch_steps,
    COVER_FILL_TOLERANCE,
    cover_crop_fraction,
    cover_fills_box,
    normalize_display_value,
    DEFAULT_VIEW_MODE,
    DEFAULT_ZOOM,
    MIN_SCALED_SPACING,
    ZOOM_LEVELS,
    LIST_ROW_MAX_THUMB_WIDTH,
    LIST_ROW_THUMB_HEIGHT,
    VIEW_MODE_CARTRIDGE,
    VIEW_MODE_COVER,
    VIEW_MODE_LIST,
    VIEW_MODES,
    DEFAULT_SORT_ORDER,
    SORT_FILE_SIZE,
    SORT_NAME_ASC,
    SORT_NAME_DESC,
    SORT_PLATFORM,
    SORT_RECENTLY_ADDED,
    SORT_RECENTLY_PLAYED,
    can_zoom,
    is_grid_view,
    normalize_sort_order,
    resolve_display_settings,
    sort_roms,
    list_thumb_column_width,
    list_thumb_size,
    normalize_view_mode,
    normalize_zoom,
    renders_cartridge,
    scale_length,
    scale_spacing,
    view_mode_from_legacy,
    zoom_percent,
    zoom_step,
)


class ViewModeTests(unittest.TestCase):
    def test_known_modes_pass_through(self):
        for mode in VIEW_MODES:
            with self.subTest(mode=mode):
                self.assertEqual(normalize_view_mode(mode), mode)

    def test_unknown_values_fall_back_to_the_default(self):
        for value in ("", None, "grid", "COVERS", "  "):
            with self.subTest(value=value):
                self.assertEqual(normalize_view_mode(value), DEFAULT_VIEW_MODE)

    def test_case_and_padding_are_tolerated(self):
        self.assertEqual(normalize_view_mode(" Cover "), VIEW_MODE_COVER)

    def test_only_the_cartridge_mode_draws_a_frame(self):
        self.assertTrue(renders_cartridge(VIEW_MODE_CARTRIDGE))
        self.assertFalse(renders_cartridge(VIEW_MODE_COVER))
        self.assertFalse(renders_cartridge(VIEW_MODE_LIST))

    def test_only_the_list_mode_leaves_the_grid(self):
        self.assertTrue(is_grid_view(VIEW_MODE_COVER))
        self.assertTrue(is_grid_view(VIEW_MODE_CARTRIDGE))
        self.assertFalse(is_grid_view(VIEW_MODE_LIST))

    def test_the_old_switch_maps_onto_the_two_grid_modes(self):
        self.assertEqual(view_mode_from_legacy(True), VIEW_MODE_CARTRIDGE)
        self.assertEqual(view_mode_from_legacy(False), VIEW_MODE_COVER)


class ResolveDisplaySettingsTests(unittest.TestCase):
    GLOBAL = {"view_mode": "cartridge", "sort_order": "name_asc", "zoom": 1.0}

    def test_scope_without_override_follows_global(self):
        resolved = resolve_display_settings(self.GLOBAL, {}, "SFC")
        self.assertEqual(resolved["view_mode"], "cartridge")
        self.assertEqual(resolved["sort_order"], "name_asc")
        self.assertEqual(resolved["zoom"], 1.0)

    def test_partial_override_only_replaces_its_key(self):
        overrides = {"MD": {"view_mode": "cover"}}
        resolved = resolve_display_settings(self.GLOBAL, overrides, "MD")
        self.assertEqual(resolved["view_mode"], "cover")
        # The keys it did not override still come from global.
        self.assertEqual(resolved["sort_order"], "name_asc")
        self.assertEqual(resolved["zoom"], 1.0)

    def test_full_override(self):
        overrides = {"__favorites__": {"view_mode": "list", "sort_order": "name_desc", "zoom": 1.5}}
        resolved = resolve_display_settings(self.GLOBAL, overrides, "__favorites__")
        self.assertEqual(resolved["view_mode"], "list")
        self.assertEqual(resolved["sort_order"], "name_desc")
        self.assertEqual(resolved["zoom"], 1.5)

    def test_values_are_normalized(self):
        overrides = {"FC": {"view_mode": "BOGUS", "zoom": 999}}
        resolved = resolve_display_settings(self.GLOBAL, overrides, "FC")
        self.assertEqual(resolved["view_mode"], DEFAULT_VIEW_MODE)
        self.assertIn(resolved["zoom"], ZOOM_LEVELS)


class ListThumbTests(unittest.TestCase):
    def test_height_is_fixed_and_the_aspect_is_kept(self):
        width, height = list_thumb_size((200, 200))
        self.assertEqual(height, LIST_ROW_THUMB_HEIGHT)
        self.assertEqual(width, LIST_ROW_THUMB_HEIGHT)

    def test_a_wide_cover_stays_wide(self):
        width, height = list_thumb_size((140, 100))
        self.assertEqual((width, height), (90, LIST_ROW_THUMB_HEIGHT))

    def test_a_very_wide_cover_is_capped_so_it_cannot_push_the_title_over(self):
        """N64/SFC boxes; without the cap their titles would sit further right."""
        width, _height = list_thumb_size((200, 100))
        self.assertEqual(width, LIST_ROW_MAX_THUMB_WIDTH)

    def test_a_tall_cover_is_narrower_than_the_row_height(self):
        width, _height = list_thumb_size((100, 200))
        self.assertEqual(width, 32)

    def test_the_column_is_the_same_width_for_every_console(self):
        """Otherwise each console's aspect gives its titles a different indent."""
        self.assertEqual(list_thumb_column_width(1.0), LIST_ROW_MAX_THUMB_WIDTH)
        self.assertEqual(list_thumb_column_width(2.0), LIST_ROW_MAX_THUMB_WIDTH * 2)

    def test_no_thumbnail_is_wider_than_its_column(self):
        for cover in ((200, 200), (200, 100), (100, 200), (280, 100)):
            with self.subTest(cover=cover):
                width, _h = list_thumb_size(cover, 1.5)
                self.assertLessEqual(width, list_thumb_column_width(1.5))

    def test_a_degenerate_size_does_not_divide_by_zero(self):
        self.assertEqual(
            list_thumb_size((0, 0)), (LIST_ROW_MAX_THUMB_WIDTH, LIST_ROW_THUMB_HEIGHT)
        )


class CoverFitTests(unittest.TestCase):
    """Fill the card with a cover only when that crops next to nothing (#508)."""

    def test_a_cover_of_the_card_shape_loses_nothing_and_fills(self):
        self.assertEqual(cover_crop_fraction((280, 200), (140, 100)), 0.0)
        self.assertTrue(cover_fills_box((280, 200), (140, 100)))

    def test_a_portrait_box_on_a_landscape_card_is_not_filled(self):
        # A Japanese SFC box (0.56) on the SFC card (1.40): filling it would
        # lose 60% of the art.
        self.assertAlmostEqual(cover_crop_fraction((56, 100), (140, 100)), 0.6)
        self.assertFalse(cover_fills_box((56, 100), (140, 100)))

    def test_a_square_scan_on_a_portrait_card_is_not_filled(self):
        self.assertAlmostEqual(cover_crop_fraction((100, 100), (70, 100)), 0.3)
        self.assertFalse(cover_fills_box((100, 100), (70, 100)))

    def test_a_cover_exactly_at_the_tolerance_still_fills(self):
        width = round(100 * (1 - COVER_FILL_TOLERANCE))
        self.assertTrue(cover_fills_box((width, 100), (100, 100)))

    def test_a_cover_just_past_the_tolerance_does_not(self):
        width = round(100 * (1 - COVER_FILL_TOLERANCE)) - 1
        self.assertFalse(cover_fills_box((width, 100), (100, 100)))

    def test_a_near_match_fills(self):
        # Chrono Trigger's 1.33 on the SFC card's 1.41.
        self.assertTrue(cover_fills_box((532, 400), (141, 100)))

    def test_a_degenerate_size_counts_as_nothing_to_crop(self):
        for image, box in (((0, 100), (140, 100)), ((56, 100), (140, 0)), ((-1, 5), (5, 5))):
            with self.subTest(image=image, box=box):
                self.assertEqual(cover_crop_fraction(image, box), 0.0)
                self.assertTrue(cover_fills_box(image, box))

    def test_the_tolerance_can_be_tightened(self):
        self.assertTrue(cover_fills_box((97, 100), (100, 100)))
        self.assertFalse(cover_fills_box((97, 100), (100, 100), tolerance=0.01))


def rom(name, console="SFC", path=None):
    return {"name": name, "console": console, "path": path or f"/roms/{console}/{name}.rom"}


class SortOrderTests(unittest.TestCase):
    LIBRARY = [
        rom("Zelda", "SFC"),
        rom("chrono trigger", "SFC"),
        rom("Astérix", "MD"),
        rom("Mega Man", "FC"),
    ]

    def names(self, roms):
        return [entry["name"] for entry in roms]

    def test_unknown_orders_fall_back_to_a_z(self):
        for value in ("", None, "by_vibes"):
            with self.subTest(value=value):
                self.assertEqual(normalize_sort_order(value), DEFAULT_SORT_ORDER)

    def test_name_ascending_ignores_case(self):
        """Otherwise every lowercase title lands in a block after the Z's."""
        self.assertEqual(
            self.names(sort_roms(self.LIBRARY, SORT_NAME_ASC)),
            ["Astérix", "chrono trigger", "Mega Man", "Zelda"],
        )

    def test_name_descending_is_the_exact_reverse(self):
        self.assertEqual(
            self.names(sort_roms(self.LIBRARY, SORT_NAME_DESC)),
            list(reversed(self.names(sort_roms(self.LIBRARY, SORT_NAME_ASC)))),
        )

    def test_platform_groups_consoles_and_sorts_inside_each(self):
        self.assertEqual(
            self.names(sort_roms(self.LIBRARY, SORT_PLATFORM)),
            # The canonical console order (issue 1420): NES, SNES, Mega Drive.
            ["Mega Man", "chrono trigger", "Zelda", "Astérix"],
        )

    def test_file_size_is_largest_first(self):
        sizes = {"/roms/SFC/Zelda.rom": 4_000_000, "/roms/SFC/chrono trigger.rom": 8_000_000}
        ordered = sort_roms(
            self.LIBRARY, SORT_FILE_SIZE, file_stat=lambda p: (sizes.get(p, 0), 0.0)
        )
        self.assertEqual(self.names(ordered)[:2], ["chrono trigger", "Zelda"])

    def test_recently_added_is_newest_first(self):
        added = {"/roms/MD/Astérix.rom": 500.0, "/roms/FC/Mega Man.rom": 900.0}
        ordered = sort_roms(
            self.LIBRARY, SORT_RECENTLY_ADDED, file_stat=lambda p: (0, added.get(p, 0.0))
        )
        self.assertEqual(self.names(ordered)[:2], ["Mega Man", "Astérix"])

    def test_recently_played_is_newest_first(self):
        played = {"/roms/SFC/Zelda.rom": 20.0, "/roms/FC/Mega Man.rom": 90.0}
        ordered = sort_roms(
            self.LIBRARY, SORT_RECENTLY_PLAYED, last_played=lambda p: played.get(p, 0.0)
        )
        self.assertEqual(self.names(ordered)[:2], ["Mega Man", "Zelda"])

    def test_games_that_tie_fall_back_to_the_title(self):
        """Never-played games are all 0, so they must not come out shuffled."""
        ordered = sort_roms(self.LIBRARY, SORT_RECENTLY_PLAYED, last_played=lambda _p: 0.0)
        self.assertEqual(self.names(ordered), self.names(sort_roms(self.LIBRARY, SORT_NAME_ASC)))

    def test_a_missing_lookup_sorts_as_unknown_instead_of_raising(self):
        """A page can outlive the files on it (deleted ROM, unplugged drive)."""
        def exploding_stat(_path):
            raise OSError("gone")

        ordered = sort_roms(self.LIBRARY, SORT_FILE_SIZE, file_stat=exploding_stat)
        self.assertEqual(len(ordered), len(self.LIBRARY))

    def test_sorting_does_not_mutate_the_caller_s_list(self):
        original = list(self.LIBRARY)
        sort_roms(self.LIBRARY, SORT_NAME_DESC)
        self.assertEqual(self.LIBRARY, original)


class ZoomTests(unittest.TestCase):
    def test_known_levels_pass_through(self):
        for level in ZOOM_LEVELS:
            with self.subTest(level=level):
                self.assertEqual(normalize_zoom(level), level)

    def test_an_arbitrary_value_snaps_to_the_nearest_level(self):
        self.assertEqual(normalize_zoom(1.1), 1.0)
        self.assertEqual(normalize_zoom(1.4), 1.5)
        self.assertEqual(normalize_zoom(9.0), 2.0)
        self.assertEqual(normalize_zoom(0.1), 0.5)

    def test_junk_and_nonsense_fall_back_to_100_percent(self):
        for value in (None, "", "big", 0, -2):
            with self.subTest(value=value):
                self.assertEqual(normalize_zoom(value), DEFAULT_ZOOM)

    def test_a_stored_string_is_still_a_zoom(self):
        self.assertEqual(normalize_zoom("1.5"), 1.5)

    def test_stepping_walks_the_levels(self):
        self.assertEqual(zoom_step(1.0, 1), 1.25)
        self.assertEqual(zoom_step(1.0, -1), 0.75)

    def test_stepping_stops_at_the_ends_instead_of_wrapping(self):
        self.assertEqual(zoom_step(ZOOM_LEVELS[-1], 1), ZOOM_LEVELS[-1])
        self.assertEqual(zoom_step(ZOOM_LEVELS[0], -1), ZOOM_LEVELS[0])

    def test_can_zoom_reports_the_ends_so_the_buttons_can_dim(self):
        self.assertFalse(can_zoom(ZOOM_LEVELS[0], -1))
        self.assertTrue(can_zoom(ZOOM_LEVELS[0], 1))
        self.assertFalse(can_zoom(ZOOM_LEVELS[-1], 1))
        self.assertTrue(can_zoom(ZOOM_LEVELS[-1], -1))

    def test_percentage_label(self):
        self.assertEqual(zoom_percent(1.0), 100)
        self.assertEqual(zoom_percent(0.75), 75)
        self.assertEqual(zoom_percent(2.0), 200)


class ScalingTests(unittest.TestCase):
    def test_lengths_scale_with_the_zoom(self):
        self.assertEqual(scale_length(200, 1.0), 200)
        self.assertEqual(scale_length(200, 0.5), 100)
        self.assertEqual(scale_length(200, 2.0), 400)

    def test_a_length_never_collapses_to_zero(self):
        self.assertEqual(scale_length(1, 0.5), 1)

    def test_gaps_shrink_with_the_cards_but_keep_them_apart(self):
        self.assertEqual(scale_spacing(24, 1.0), 24)
        self.assertEqual(scale_spacing(24, 2.0), 48)
        self.assertEqual(scale_spacing(4, 0.5), MIN_SCALED_SPACING)

    def test_list_thumbnails_follow_the_zoom(self):
        _w, height = list_thumb_size((200, 200), 1.0)
        _w2, doubled = list_thumb_size((200, 200), 2.0)
        self.assertEqual(doubled, height * 2)

    def test_the_width_cap_scales_too_so_the_row_stays_proportional(self):
        width, _h = list_thumb_size((200, 100), 2.0)
        self.assertEqual(width, LIST_ROW_MAX_THUMB_WIDTH * 2)


class NormalisingOneSettingByNameTests(unittest.TestCase):
    """The page store normalises whatever it is handed, by key."""

    def test_each_known_key_goes_through_its_own_rule(self):
        self.assertEqual(
            normalize_display_value("view_mode", "not-a-mode"), DEFAULT_VIEW_MODE
        )
        self.assertEqual(
            normalize_display_value("sort_order", "not-an-order"), DEFAULT_SORT_ORDER
        )
        self.assertEqual(normalize_display_value("zoom", "not-a-zoom"), DEFAULT_ZOOM)

    def test_a_key_with_no_rule_is_stored_as_it_came(self):
        # Group-by is a plain console id; there is nothing to normalise.
        self.assertEqual(normalize_display_value("group_by", "SFC"), "SFC")



class TableColumnTests(unittest.TestCase):
    """Sorting by a Table column and choosing the columns (issue 1023)."""

    LIBRARY = [
        {"name": "Beta", "path": "/b"},
        {"name": "Alpha", "path": "/a"},
        {"name": "Gamma", "path": "/g"},
        {"name": "Delta", "path": "/d"},
    ]
    DEVELOPERS = {"/b": "Nintendo", "/a": "Sega", "/g": "", "/d": "nintendo"}

    def metadata(self, path, field):
        if field == "title":
            # No game here has a display title (issue 1082).
            return ""
        self.assertEqual(field, "developer")
        return self.DEVELOPERS[path]

    def names(self, roms):
        return [entry["name"] for entry in roms]

    def test_order_names_round_trip(self):
        from openemux.core.library_view import metadata_sort_order, parse_metadata_sort

        self.assertEqual(metadata_sort_order("region"), "meta_region_asc")
        self.assertEqual(parse_metadata_sort(metadata_sort_order("region", True)), ("region", True))
        for value in ("name_asc", "meta_notes_asc", "meta_bogus_desc", "meta_region", None):
            self.assertIsNone(parse_metadata_sort(value), value)
        self.assertEqual(normalize_sort_order(" META_Region_Desc "), "meta_region_desc")
        self.assertEqual(normalize_sort_order("meta_notes_asc"), DEFAULT_SORT_ORDER)

    def test_ascending_puts_empties_last(self):
        ordered = sort_roms(self.LIBRARY, "meta_developer_asc", metadata=self.metadata)
        self.assertEqual(self.names(ordered), ["Beta", "Delta", "Alpha", "Gamma"])

    def test_descending_still_puts_empties_last(self):
        ordered = sort_roms(self.LIBRARY, "meta_developer_desc", metadata=self.metadata)
        # Games with the same value stay A to Z by title.
        self.assertEqual(self.names(ordered), ["Alpha", "Beta", "Delta", "Gamma"])

    def test_a_display_title_moves_a_game_in_every_order(self):
        # Issue 1082: "Gamma" shown as "Aardvark" sorts first by name, and
        # second inside its developer, but its file name is not touched.
        titles = {"/g": "Aardvark"}

        def metadata(path, field):
            if field == "title":
                return titles.get(path, "")
            return {"/b": "Sega", "/g": "Sega"}.get(path, "")

        self.assertEqual(self.names(sort_roms(self.LIBRARY, "name_asc", metadata=metadata)),
                         ["Gamma", "Alpha", "Beta", "Delta"])
        self.assertEqual(self.names(sort_roms(self.LIBRARY, "name_desc", metadata=metadata)),
                         ["Delta", "Beta", "Alpha", "Gamma"])
        self.assertEqual(self.names(sort_roms(self.LIBRARY, "meta_developer_asc", metadata=metadata)),
                         ["Gamma", "Beta", "Alpha", "Delta"])

    def test_ratings_sort_best_first_and_unrated_last(self):
        ratings = {"/b": "3", "/a": "5", "/d": "1"}

        def metadata(path, field):
            return "" if field == "title" else ratings.get(path, "")

        ordered = sort_roms(self.LIBRARY, "meta_rating_desc", metadata=metadata)
        self.assertEqual(self.names(ordered), ["Alpha", "Beta", "Delta", "Gamma"])
        ordered = sort_roms(self.LIBRARY, "meta_rating_asc", metadata=metadata)
        self.assertEqual(self.names(ordered), ["Delta", "Beta", "Alpha", "Gamma"])

    def test_an_arcade_set_sorts_by_its_title(self):
        # Issue 1142: "sf2" is "Street Fighter II", after "Delta".
        arcade_game = {"name": "sf2", "path": "/roms/ARCADE/sf2.zip", "console": "ARCADE"}
        ordered = sort_roms(self.LIBRARY + [arcade_game], "name_asc", metadata=lambda path, field: "")
        self.assertEqual(self.names(ordered), ["Alpha", "Beta", "Delta", "Gamma", "sf2"])

    def test_without_metadata_it_is_by_title(self):
        ordered = sort_roms(self.LIBRARY, "meta_developer_asc")
        self.assertEqual(self.names(ordered), ["Alpha", "Beta", "Delta", "Gamma"])

    def test_columns_are_normalised(self):
        from openemux.core.library_view import TABLE_COLUMN_CHARS, normalize_table_columns
        from openemux.core.game_metadata import TABLE_FIELDS

        self.assertEqual(set(TABLE_COLUMN_CHARS), set(TABLE_FIELDS) | {"achievements", "dump"})
        self.assertEqual(normalize_table_columns(("achievements", "region")), ["region", "achievements"])
        # The dump check's column (issue 1211) comes last.
        self.assertEqual(normalize_table_columns(("dump", "achievements")), ["achievements", "dump"])
        self.assertEqual(normalize_table_columns(("region", "version", "x", 3)), ["version", "region"])
        self.assertEqual(normalize_table_columns(None), [])

    def test_table_art_is_normalised(self):
        from openemux.core.library_view import TABLE_ART_MODES, normalize_table_art

        self.assertEqual(TABLE_ART_MODES, ("cover", "cartridge", "none"))
        self.assertEqual(normalize_table_art(" NONE "), "none")
        self.assertEqual(normalize_table_art("cartridge"), "cartridge")
        self.assertEqual(normalize_table_art("poster"), "cover")
        self.assertEqual(normalize_table_art(None), "cover")

    def test_table_widths_are_normalised(self):
        from openemux.core.library_view import normalize_table_widths

        self.assertEqual(normalize_table_widths(None), {})
        self.assertEqual(
            normalize_table_widths({"title": 250.6, "region": 9000, "genre": True, "x": 100, "players": "90"}),
            {"title": 251, "region": 800},
        )

    def test_title_width_follows_the_longest_title_within_bounds(self):
        from openemux.core.library_view import (
            TABLE_TITLE_FLOOR_CHARS,
            TABLE_TITLE_MAX_CHARS,
            table_title_chars,
        )

        self.assertEqual(table_title_chars([]), TABLE_TITLE_FLOOR_CHARS)
        self.assertEqual(table_title_chars(["Tetris", None]), TABLE_TITLE_FLOOR_CHARS)
        self.assertEqual(table_title_chars(["Tetris", "x" * 25]), 25)
        self.assertEqual(table_title_chars(["x" * 90]), TABLE_TITLE_MAX_CHARS)


class AchievementsSortTests(unittest.TestCase):
    """By RetroAchievements progress (issue 1026)."""

    LIBRARY = [
        {"name": "Beta", "path": "/b"},
        {"name": "Alpha", "path": "/a"},
        {"name": "Gamma", "path": "/g"},
        {"name": "Delta", "path": "/d"},
        {"name": "Epsilon", "path": "/e"},
    ]

    def progress(self, path):
        from openemux.core.achievements_cache import Progress

        return {
            "/b": Progress(1, 10, 5, 0),
            "/a": Progress(2, 4, 4, 0),
            "/g": Progress(3, 8, 0, 0),
            "/e": Progress(4, 0, 0, 0),
        }.get(path)

    def names(self, roms):
        return [entry["name"] for entry in roms]

    def test_most_complete_first_games_without_a_set_last(self):
        from openemux.core.library_view import SORT_ACHIEVEMENTS

        ordered = sort_roms(self.LIBRARY, SORT_ACHIEVEMENTS, achievements=self.progress)
        self.assertEqual(self.names(ordered), ["Alpha", "Beta", "Gamma", "Delta", "Epsilon"])

    def test_the_column_both_ways(self):
        ordered = sort_roms(self.LIBRARY, "meta_achievements_asc", achievements=self.progress)
        self.assertEqual(self.names(ordered), ["Gamma", "Beta", "Alpha", "Delta", "Epsilon"])
        ordered = sort_roms(self.LIBRARY, "meta_achievements_desc", achievements=self.progress)
        self.assertEqual(self.names(ordered), ["Alpha", "Beta", "Gamma", "Delta", "Epsilon"])

    def test_without_achievements_it_is_by_title(self):
        from openemux.core.library_view import SORT_ACHIEVEMENTS, normalize_sort_order

        self.assertEqual(normalize_sort_order("achievements"), SORT_ACHIEVEMENTS)
        ordered = sort_roms(self.LIBRARY, SORT_ACHIEVEMENTS)
        self.assertEqual(self.names(ordered), ["Alpha", "Beta", "Delta", "Epsilon", "Gamma"])


class StatusSortTests(unittest.TestCase):
    """By play status (issue 1171): Playing first, Dropped last."""

    LIBRARY = [
        {"name": "Beta", "path": "/b"},
        {"name": "Alpha", "path": "/a"},
        {"name": "Gamma", "path": "/g"},
        {"name": "Delta", "path": "/d"},
        {"name": "Epsilon", "path": "/e"},
    ]
    STATUSES = {"/b": "dropped", "/a": "beaten", "/g": "playing", "/e": "want_to_play"}

    def metadata(self, path, field):
        return self.STATUSES.get(path, "") if field == "status" else ""

    def names(self, roms):
        return [entry["name"] for entry in roms]

    def test_the_sort_order(self):
        from openemux.core.library_view import SORT_STATUS, normalize_sort_order

        self.assertEqual(normalize_sort_order("status"), SORT_STATUS)
        ordered = sort_roms(self.LIBRARY, SORT_STATUS, metadata=self.metadata)
        self.assertEqual(self.names(ordered), ["Gamma", "Epsilon", "Delta", "Alpha", "Beta"])

    def test_the_column_both_ways(self):
        ordered = sort_roms(self.LIBRARY, "meta_status_asc", metadata=self.metadata)
        self.assertEqual(self.names(ordered), ["Gamma", "Epsilon", "Delta", "Alpha", "Beta"])
        ordered = sort_roms(self.LIBRARY, "meta_status_desc", metadata=self.metadata)
        self.assertEqual(self.names(ordered), ["Beta", "Alpha", "Delta", "Epsilon", "Gamma"])

    def test_without_metadata_it_is_by_title(self):
        from openemux.core.library_view import SORT_STATUS

        ordered = sort_roms(self.LIBRARY, SORT_STATUS)
        self.assertEqual(self.names(ordered), ["Alpha", "Beta", "Delta", "Epsilon", "Gamma"])


class MostPlayedSortTests(unittest.TestCase):
    """By play time (issue 1460): the longest first, never the launches."""

    LIBRARY = [{"name": name, "path": f"/{name}"} for name in ("Delta", "alpha", "Gamma", "Beta")]

    def names(self, roms):
        return [entry["name"] for entry in roms]

    def test_the_longest_play_time_first_and_none_last(self):
        seconds = {"/Gamma": 60.0, "/Beta": 7200.5}
        ordered = sort_roms(self.LIBRARY, "most_played", play_seconds=lambda p: seconds.get(p, 0.0))
        self.assertEqual(self.names(ordered), ["Beta", "Gamma", "alpha", "Delta"])

    def test_equal_times_go_by_title(self):
        ordered = sort_roms(self.LIBRARY, "most_played", play_seconds=lambda _p: 90.0)
        self.assertEqual(self.names(ordered), ["alpha", "Beta", "Delta", "Gamma"])

    def test_when_it_was_last_played_does_not_count(self):
        ordered = sort_roms(
            self.LIBRARY, "most_played", last_played=lambda p: 500.0 if p == "/Gamma" else 0.0,
            play_seconds=lambda p: 10.0 if p == "/Delta" else 0.0,
        )
        self.assertEqual(self.names(ordered), ["Delta", "alpha", "Beta", "Gamma"])

    def test_without_a_history_it_is_by_title(self):
        self.assertEqual(
            self.names(sort_roms(self.LIBRARY, "most_played")), ["alpha", "Beta", "Delta", "Gamma"]
        )


class HighestRatedSortTests(unittest.TestCase):
    """By rating (issue 1460): five stars first, unrated last."""

    LIBRARY = [{"name": name, "path": f"/{name}"} for name in ("Delta", "alpha", "Gamma", "Beta", "Omega")]
    RATINGS = {"/Gamma": "5", "/Delta": "3", "/Beta": "3", "/Omega": "1"}

    def metadata(self, path, field):
        return self.RATINGS.get(path, "") if field == "rating" else ""

    def names(self, roms):
        return [entry["name"] for entry in roms]

    def test_the_best_first_ties_by_title_and_unrated_last(self):
        ordered = sort_roms(self.LIBRARY, "highest_rated", metadata=self.metadata)
        self.assertEqual(self.names(ordered), ["Gamma", "Beta", "Delta", "Omega", "alpha"])

    def test_without_metadata_it_is_by_title(self):
        self.assertEqual(
            self.names(sort_roms(self.LIBRARY, "highest_rated")), ["alpha", "Beta", "Delta", "Gamma", "Omega"]
        )


class CtrlScrollZoomTests(unittest.TestCase):
    """Ctrl + wheel / touchpad scroll as zoom steps (issue 1045)."""

    def setUp(self):
        self.acc = ScrollZoomAccumulator()

    def test_one_wheel_notch_up_is_one_step_in(self):
        self.assertEqual(self.acc.feed(-1.0, WHEEL_NOTCH), 1)

    def test_one_wheel_notch_down_is_one_step_out(self):
        self.assertEqual(self.acc.feed(1.0, WHEEL_NOTCH), -1)

    def test_high_resolution_fractions_add_up_to_a_notch(self):
        steps = [self.acc.feed(-0.1, WHEEL_NOTCH) for _ in range(10)]
        self.assertEqual(sum(steps), 1)
        self.assertEqual(steps[-1], 1)

    def test_a_touchpad_steps_once_per_notch_of_travel(self):
        steps = [self.acc.feed(5.0, SURFACE_NOTCH) for _ in range(30)]
        self.assertEqual(sum(steps), -2)
        self.assertEqual(steps.count(-1), 2)

    def test_turning_back_drops_what_had_built_up(self):
        self.acc.feed(50.0, SURFACE_NOTCH)
        self.assertEqual(self.acc.feed(-50.0, SURFACE_NOTCH), 0)
        self.assertEqual(self.acc.pending, -50.0)

    def test_reset_starts_from_zero(self):
        self.acc.feed(0.5, WHEEL_NOTCH)
        self.acc.reset()
        self.assertEqual(self.acc.pending, 0.0)
        self.assertEqual(self.acc.feed(0.5, WHEEL_NOTCH), 0)

    def test_pinch_steps(self):
        self.assertEqual(pinch_steps(1.0), 0)
        self.assertEqual(pinch_steps(1.2), 0)
        self.assertEqual(pinch_steps(1.25), 1)
        self.assertEqual(pinch_steps(1.6), 2)
        self.assertEqual(pinch_steps(0.8), -1)
        self.assertEqual(pinch_steps(0.5), -3)
        self.assertEqual(pinch_steps(0), 0)
        self.assertEqual(pinch_steps(-1), 0)


if __name__ == "__main__":
    unittest.main()
