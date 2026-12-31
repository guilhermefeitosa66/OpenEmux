"""Per-console core options for the cores that can look better (issue #296).

Core options are *not* config keys: RetroArch keeps them in their own file and
``--appendconfig`` cannot carry them. What it can carry is
``core_options_path``, which points RetroArch at one options file for the
launch -- so a launch writes its own file and names it.

The catalog below is deliberately small and deliberately verified. Every key,
every value and every default was read back from the cores themselves: each
core was run once so RetroArch wrote its ``.opt`` file, and the value lists
were confirmed against the strings the core ships. An option written with a
vocabulary the core does not know is silently ignored, which is the one
failure mode this feature must not have -- so an unknown value is refused
here rather than written.

Widget-free, one test file: the repo's core-module convention.
"""

import json
import logging
import os
from pathlib import Path

from openemux.core import dreamcast_vmu
from openemux.core.atomic_write import atomic_write_text
from openemux.core.state_recovery import quarantine_state_file
from openemux.core.systems import resolve_system_id

logger = logging.getLogger(__name__)


class CoreOption:
    """An option the user can pick, with the values its core actually accepts.

    ``consoles`` limits the option to some of the consoles its core serves,
    for a core that runs more than one: Gambatte runs Game Boy and Game Boy
    Color, and colorizing only means something for the first. ``None`` is
    every console the core serves.

    ``value_label_keys`` maps a value to the i18n key of what the picker shows
    for it, for values that need translating ("disabled" -> "Off"). A value
    with no key falls back to ``VALUE_LABELS``, then to itself.

    ``writes`` maps a value to the core's own options it stands for, for a
    choice the core splits over several keys (Azahar's "one screen" and
    "which one"). Such a value is a name of ours: ``expand`` replaces it
    before anything reaches the core. A value not there is the core's own.
    """

    def __init__(
        self, key, label_key, values, default, consoles=None, value_label_keys=None, writes=None,
        setting=None, restart=False, sizes=None, native=None, value_names=None,
    ):
        self.key = key
        self.label_key = label_key
        self.values = list(values)
        self.default = default
        self.consoles = None if consoles is None else frozenset(consoles)
        self.value_label_keys = dict(value_label_keys or {})
        self.writes = {value: dict(options) for value, options in (writes or {}).items()}
        #: Which of the Graphics settings this is (issue 1530), one of
        #: ``GRAPHICS_SETTINGS``; ``None`` for an option of the Advanced group.
        self.setting = setting
        #: The core only reads it when the game starts: its own description
        #: says "Restart". The rest are sent to a running game.
        self.restart = bool(restart)
        #: A resolution's values as the picture's ``(width, height)``, and the
        #: console's own size: the labels ("3x, for a 1080p screen") and the
        #: candidates of "Find the best settings" come from them.
        self.sizes = {value: tuple(size) for value, size in (sizes or {}).items()}
        self.native = tuple(native) if native else None
        #: Names shown as they are, untranslated ("16x"), for values whose
        #: stored spelling is a number or a code.
        self.value_names = dict(value_names or {})

    @property
    def graphics(self):
        return self.setting is not None

    def is_valid(self, value):
        return value in self.values

    def applies_to(self, console):
        return self.consoles is None or resolve_system_id(console) in self.consoles


#: The Graphics settings (issue 1530), in the order they are shown, with the
#: i18n keys of their name and of the line under it. One set of plain names
#: for every console: each core maps the ones it has to its own keys, and a
#: console shows only what its current core supports.
GRAPHICS_LABELS = {
    # The DS and 3DS screens (issues 1306, 1392, 1574): a Graphics setting
    # so that a game can have its own, which the in-game bar also sets.
    "screen_layout": ("core_options.ds_layout", "graphics.screen_layout.description"),
    "resolution": ("graphics.resolution", "graphics.resolution.description"),
    "texture_filter": ("graphics.texture_filter", "graphics.texture_filter.description"),
    "anisotropy": ("graphics.anisotropy", "graphics.anisotropy.description"),
    "msaa": ("graphics.msaa", "graphics.msaa.description"),
    "widescreen": ("graphics.widescreen", "graphics.widescreen.description"),
    "pgxp": ("graphics.pgxp", "graphics.pgxp.description"),
    "perspective": ("graphics.perspective", "graphics.perspective.description"),
    "texture_upscale": ("graphics.texture_upscale", "graphics.texture_upscale.description"),
    "mode7": ("graphics.mode7", "graphics.mode7.description"),
    "blending": ("graphics.blending", "graphics.blending.description"),
    "mesh": ("graphics.mesh", "graphics.mesh.description"),
    "stutter": ("graphics.stutter", "graphics.stutter.description"),
    "frameskip": ("graphics.frameskip", "graphics.frameskip.description"),
}
GRAPHICS_SETTINGS = tuple(GRAPHICS_LABELS)

#: "Off" and "On" for the cores' ``disabled``/``enabled``.
OFF_ON = {"disabled": "graphics.value.off", "enabled": "graphics.value.on"}


def _graphics(key, setting, values, default, **kwargs):
    """A Graphics option: its label is the setting's own name."""
    return CoreOption(key, GRAPHICS_LABELS[setting][0], values, default, setting=setting, **kwargs)


def _sizes(values):
    """``{"640x480": (640, 480)}`` for values spelled as the picture's size."""
    sizes = {}
    for value in values:
        width, _x, height = value.partition("x")
        sizes[value] = (int(width), int(height))
    return sizes


def _scaled(values, native, factors):
    """``{value: native size times its factor}``, in the values' order."""
    width, height = native
    return {value: (round(width * factor), round(height * factor)) for value, factor in zip(values, factors)}


def _numbered(count, start=1):
    return [str(n) for n in range(start, start + count)]


#: The DS and 3DS screen layouts (issue 1574), in the in-game bar's order,
#: by the name of each in ``core_options.ds_layout.*``.
SCREEN_LAYOUTS = ("top_bottom", "side_by_side", "top_only", "bottom_only", "large_top", "large_bottom")


def _layout_labels(*values):
    """A layout option's ``value_label_keys``: its values in ``SCREEN_LAYOUTS`` order."""
    return {value: f"core_options.ds_layout.{name}" for value, name in zip(values, SCREEN_LAYOUTS)}


# Keys, values, defaults and the cores' own "(Restart)" markings below were
# read from the Buildbot's Linux x86_64 cores of 2026-12-28 with
# ``tools/probe_core_options.py`` (issue 1530). The values offered are a
# subset where the core's list goes far past any screen, never a value the
# core does not list.
_DOLPHIN_SCALES = _numbered(8)
_AZAHAR_SCALES = _numbered(10)
_PCSX2_SCALES = ["1x (Native)", "2x", "4x", "8x"]
_PPSSPP_SIZES = [
    "480x272", "960x544", "1440x816", "1920x1088", "2400x1360",
    "2880x1632", "3360x1904", "3840x2176", "4320x2448", "4800x2720",
]
_FLYCAST_SIZES = [
    "640x480", "960x720", "1280x960", "1440x1080", "1920x1440", "2560x1920", "2880x2160", "3840x2880",
]
_MUPEN_SIZES = ["320x240", "640x480", "960x720", "1280x960", "1440x1080", "1600x1200", "1920x1440", "2880x2160"]
#: Mupen64Plus-Next draws widescreen at a size of its own: each 4:3 size
#: writes the 16:9 one of about the same height, so Widescreen keeps the
#: chosen resolution. Both lists are the core's.
_MUPEN_WIDE = {
    "320x240": "640x360",
    "640x480": "960x540",
    "960x720": "1280x720",
    "1280x960": "1920x1080",
    "1440x1080": "1920x1080",
    "1600x1200": "2560x1440",
    "1920x1440": "2560x1440",
    "2880x2160": "3840x2160",
}
_BEETLE_SCALES = ["1x(native)", "2x", "3x", "4x", "5x", "6x", "8x", "16x"]
_SWANSTATION_SCALES = ["1", "2", "3", "4", "5", "6", "8"]
_DESMUME_SIZES = [
    "256x192", "512x384", "768x576", "1024x768", "1280x960",
    "1536x1152", "1792x1344", "2048x1536", "2304x1728", "2560x1920",
]
_MELONDS_SCALES = [f"{n}x native ({256 * n}x{192 * n})" for n in range(1, 9)]
_KRONOS_SCALES = ["original", "2X", "4X", "8X"]
_ANISOTROPY_NAMES = {"2x": "2x", "4x": "4x", "8x": "8x", "16x": "16x"}

#: NooDS's layouts, by our names (issue 1587): its arrangement and sizing.
_NOODS_LAYOUTS = {
    # The core's own default pair, so the default OpenEmux never writes is
    # what the core runs: vertical, unless the user rotated the screens.
    "top_bottom": ("Automatic", "Even"),
    "side_by_side": ("Horizontal", "Even"),
    "top_only": ("Single Screen", "Even"),
    "bottom_only": ("Single Screen", "Enlarge Bottom"),
    "large_top": ("Horizontal", "Enlarge Top"),
    "large_bottom": ("Horizontal", "Enlarge Bottom"),
}


#: Citra's layouts, by our names (issue 1574): Citra has the layout and the
#: screen swap Azahar has, under its own spellings.
_CITRA_LAYOUTS = {
    "default": ("Default Top-Bottom Screen", "Top"),
    "side_by_side": ("Side by Side", "Top"),
    "top_only": ("Single Screen Only", "Top"),
    "bottom_only": ("Single Screen Only", "Bottom"),
    "large_top": ("Large Screen, Small Screen", "Top"),
    "large_bottom": ("Large Screen, Small Screen", "Bottom"),
}


#: Keyed on the core's filename stem, the way ``cores.config`` keys its
#: per-console choices. Only cores whose options were verified are here: a
#: core absent from this table simply has no Advanced group.
CORE_OPTIONS = {
    "mednafen_psx_hw": [
        _graphics(
            "beetle_psx_hw_internal_resolution", "resolution", _BEETLE_SCALES, "1x(native)",
            sizes=_scaled(_BEETLE_SCALES, (320, 240), (1, 2, 3, 4, 5, 6, 8, 16)), native=(320, 240),
        ),
        CoreOption(
            "beetle_psx_hw_renderer",
            "core_options.renderer",
            ["hardware", "hardware_gl", "hardware_vk"],
            "hardware",
        ),
        _graphics(
            "beetle_psx_hw_filter", "texture_filter",
            ["nearest", "bilinear", "3-point", "SABR", "xBR", "JINC2"], "nearest",
            value_label_keys={"nearest": "graphics.filter.nearest", "bilinear": "graphics.filter.smooth"},
            value_names={"3-point": "3-point"},
        ),
        _graphics(
            "beetle_psx_hw_pgxp_mode", "pgxp", ["disabled", "memory only", "memory + CPU"], "disabled",
            value_label_keys={
                "disabled": "graphics.value.off",
                "memory only": "graphics.value.on",
                "memory + CPU": "graphics.pgxp.accurate",
            },
        ),
        _graphics(
            "beetle_psx_hw_pgxp_texture", "perspective", ["disabled", "enabled"], "disabled",
            value_label_keys=OFF_ON,
        ),
        _graphics(
            "beetle_psx_hw_widescreen_hint", "widescreen", ["disabled", "enabled (16:9)"], "disabled",
            value_label_keys={"disabled": "graphics.value.off", "enabled (16:9)": "graphics.value.on"},
        ),
    ],
    "ppsspp": [
        # "Core restart required with Vulkan": the launch draws with OpenGL.
        _graphics(
            "ppsspp_internal_resolution", "resolution", _PPSSPP_SIZES, "480x272",
            sizes=_sizes(_PPSSPP_SIZES), native=(480, 272),
        ),
        _graphics(
            "ppsspp_texture_filtering", "texture_filter", ["Auto", "Nearest", "Linear", "Auto max quality"], "Auto",
            value_label_keys={
                "Auto": "graphics.filter.auto",
                "Nearest": "graphics.filter.nearest",
                "Linear": "graphics.filter.smooth",
                "Auto max quality": "graphics.filter.auto_best",
            },
        ),
        # Its texture shader and MSAA are Vulkan-only: on OpenGL they do nothing.
        _graphics(
            "ppsspp_auto_frameskip", "frameskip", ["disabled", "enabled"], "disabled", value_label_keys=OFF_ON,
        ),
    ],
    "pcsx2": [
        _graphics(
            "pcsx2_upscale_multiplier", "resolution", _PCSX2_SCALES, "1x (Native)", restart=True,
            sizes=_scaled(_PCSX2_SCALES, (640, 448), (1, 2, 4, 8)), native=(640, 448),
        ),
        _graphics(
            "pcsx2_anisotropic_filtering", "anisotropy", ["disabled", "2x", "4x", "8x", "16x"], "disabled",
            value_label_keys={"disabled": "graphics.value.off"}, value_names=_ANISOTROPY_NAMES,
        ),
        _graphics(
            "pcsx2_widescreen_hint", "widescreen", ["disabled", "enabled (16:9)"], "disabled", restart=True,
            value_label_keys={"disabled": "graphics.value.off", "enabled (16:9)": "graphics.value.on"},
        ),
        _graphics(
            "pcsx2_blending_accuracy", "blending",
            ["Minimum", "Basic", "Medium", "High", "Full", "Maximum"], "Basic",
            value_label_keys={
                "Minimum": "graphics.blending.minimum",
                "Basic": "graphics.blending.basic",
                "Medium": "graphics.blending.medium",
                "High": "graphics.blending.high",
                "Full": "graphics.blending.full",
                "Maximum": "graphics.blending.maximum",
            },
        ),
    ],
    # Nintendo 64. ParaLLEl N64 is left out: its resolution only reaches its
    # OpenGL plugins, and it draws with its own ParaLLEl-RDP by default.
    "mupen64plus_next": [
        _graphics(
            "mupen64plus-43screensize", "resolution", _MUPEN_SIZES, "640x480",
            sizes=_sizes(_MUPEN_SIZES), native=(320, 240),
            writes={
                size: {"mupen64plus-43screensize": size, "mupen64plus-169screensize": wide}
                for size, wide in _MUPEN_WIDE.items()
            },
        ),
        _graphics(
            "mupen64plus-MultiSampling", "msaa", ["0", "2", "4", "8", "16"], "0",
            value_label_keys={"0": "graphics.value.off"},
            value_names={"2": "2x", "4": "4x", "8": "8x", "16": "16x"},
        ),
        _graphics(
            "mupen64plus-aspect", "widescreen", ["4:3", "16:9 adjusted"], "4:3",
            value_label_keys={"4:3": "graphics.value.off", "16:9 adjusted": "graphics.value.on"},
        ),
    ],
    "swanstation": [
        _graphics(
            "swanstation_GPU_ResolutionScale", "resolution", _SWANSTATION_SCALES, "1",
            sizes=_scaled(_SWANSTATION_SCALES, (320, 240), (1, 2, 3, 4, 5, 6, 8)), native=(320, 240),
        ),
        _graphics(
            "swanstation_GPU_TextureFilter", "texture_filter", ["Nearest", "Bilinear", "JINC2", "xBR"], "Nearest",
            value_label_keys={"Nearest": "graphics.filter.nearest", "Bilinear": "graphics.filter.smooth"},
        ),
        _graphics(
            "swanstation_GPU_MSAA", "msaa", ["1", "2", "4", "8"], "1",
            value_label_keys={"1": "graphics.value.off"},
            value_names={"2": "2x", "4": "4x", "8": "8x"},
        ),
        _graphics(
            "swanstation_GPU_WidescreenHack", "widescreen", ["false", "true"], "false",
            value_label_keys={"false": "graphics.value.off", "true": "graphics.value.on"},
        ),
        _graphics(
            "swanstation_GPU_PGXPEnable", "pgxp", ["false", "true"], "false",
            value_label_keys={"false": "graphics.value.off", "true": "graphics.value.on"},
        ),
    ],
    "pcsx_rearmed": [
        _graphics(
            "pcsx_rearmed_neon_enhancement_enable", "resolution", ["disabled", "enabled"], "disabled",
            sizes={"disabled": (320, 240), "enabled": (640, 480)}, native=(320, 240),
        ),
    ],
    "gambatte": [
        # Original Game Boy games only: under GBC the core already shows the
        # game's own colors, so the option would do nothing there. Key, values
        # and default read from the option table in the buildbot's
        # gambatte_libretro.so, which also lists "internal" and "custom";
        # both need a second setting (a palette list, a palette file) this
        # catalog does not have.
        CoreOption(
            "gambatte_gb_colorization",
            "core_options.gb_colors",
            ["disabled", "auto", "GBC", "SGB"],
            "disabled",
            consoles=("GB",),
            value_label_keys={
                "disabled": "core_options.gb_colors.off",
                "auto": "core_options.gb_colors.auto",
                "GBC": "core_options.gb_colors.gbc",
                "SGB": "core_options.gb_colors.sgb",
            },
        ),
    ],
    "flycast": [
        # On by default and faster, but RetroAchievements' docs advise turning
        # it off for reliable save states; the choice is the player's. Flycast
        # still names its options "reicast_*" (CORE_OPTION_NAME in
        # libretro_core_option_defines.h), whatever the libretro docs say: the
        # key, values and default were read from the buildbot's
        # flycast_libretro.so.
        CoreOption(
            "reicast_threaded_rendering",
            "core_options.threaded_rendering",
            ["enabled", "disabled"],
            "enabled",
            value_label_keys={
                "enabled": "core_options.threaded_rendering.on",
                "disabled": "core_options.threaded_rendering.off",
            },
        ),
        _graphics(
            "reicast_internal_resolution", "resolution", _FLYCAST_SIZES, "640x480",
            sizes=_sizes(_FLYCAST_SIZES), native=(640, 480),
        ),
        _graphics(
            "reicast_anisotropic_filtering", "anisotropy", ["off", "2", "4", "8", "16"], "4", restart=True,
            value_label_keys={"off": "graphics.value.off"},
            value_names={"2": "2x", "4": "4x", "8": "8x", "16": "16x"},
        ),
        _graphics(
            "reicast_widescreen_hack", "widescreen", ["disabled", "enabled"], "disabled", value_label_keys=OFF_ON,
        ),
        _graphics(
            "reicast_texupscale", "texture_upscale", ["1", "2", "4", "6"], "1",
            value_label_keys={"1": "graphics.value.off"},
            value_names={"2": "2x", "4": "4x", "6": "6x"},
        ),
    ],
    # Nintendo DS: how the two screens are laid out (issue 1306), with the
    # four layouts the Android app offers and their names, and the two
    # "large" ones of the in-game bar (issue 1574): one screen large, the
    # other small beside it at the bottom, the cores' hybrid layouts with
    # only the other screen small. Keys, values and defaults read from the
    # buildbot's desmume_libretro.so and melonds_libretro.so and from each
    # core's libretro_core_options.h; the reversed layouts are left out.
    "desmume": [
        CoreOption(
            "desmume_screens_layout",
            "core_options.ds_layout",
            ["top/bottom", "left/right", "top only", "bottom only", "hybrid/top", "hybrid/bottom"],
            "top/bottom",
            value_label_keys=_layout_labels(
                "top/bottom", "left/right", "top only", "bottom only", "hybrid/top", "hybrid/bottom"),
            writes={
                value: {"desmume_screens_layout": value, "desmume_hybrid_showboth_screens": "disabled"}
                for value in ("hybrid/top", "hybrid/bottom")
            },
            setting="screen_layout",
        ),
        _graphics(
            "desmume_internal_resolution", "resolution", _DESMUME_SIZES, "256x192",
            sizes=_sizes(_DESMUME_SIZES), native=(256, 192),
        ),
    ],
    "melonds": [
        CoreOption(
            "melonds_screen_layout",
            "core_options.ds_layout",
            ["Top/Bottom", "Left/Right", "Top Only", "Bottom Only", "Hybrid Top", "Hybrid Bottom"],
            "Top/Bottom",
            value_label_keys=_layout_labels(
                "Top/Bottom", "Left/Right", "Top Only", "Bottom Only", "Hybrid Top", "Hybrid Bottom"),
            writes={
                "Hybrid Top": {"melonds_screen_layout": "Hybrid Top", "melonds_hybrid_small_screen": "Bottom"},
                "Hybrid Bottom": {"melonds_screen_layout": "Hybrid Bottom", "melonds_hybrid_small_screen": "Top"},
            },
            setting="screen_layout",
        ),
        # Only its OpenGL renderer draws above 1x, and the renderer is read
        # when the game starts: a resolution above 1x turns it on too.
        _graphics(
            "melonds_opengl_resolution", "resolution", _MELONDS_SCALES, _MELONDS_SCALES[0], restart=True,
            sizes=_scaled(_MELONDS_SCALES, (256, 192), range(1, 9)), native=(256, 192),
            writes={
                value: {"melonds_opengl_resolution": value, "melonds_opengl_renderer": "enabled"}
                for value in _MELONDS_SCALES[1:]
            },
        ),
    ],
    # NooDS (issue 1587): an arrangement and a sizing, re-read while the game
    # runs. Its single screen is the top one unless the bottom is enlarged,
    # and its horizontal arrangement with one screen enlarged is the other
    # cores' large layout. Stored under our names, as Azahar's is, and every
    # value writes both keys: stepping on from "Enlarge Bottom" must not keep
    # it. "Top and bottom" is its own default, "Automatic" (vertical unless
    # the screens are rotated): a default is never written, so it must be
    # the core's, or Graphics would say one layout while the game shows
    # another (issue 1587 review). Read from libretro-noods' src/libretro/libretro.cpp (the
    # buildbot's recipe) and the buildbot's noods_libretro.so of 2026-12-30.
    "noods": [
        CoreOption(
            "noods_screenArrangement",
            "core_options.ds_layout",
            list(_NOODS_LAYOUTS),
            "top_bottom",
            value_label_keys=_layout_labels(*_NOODS_LAYOUTS),
            writes={
                value: {"noods_screenArrangement": arrangement, "noods_screenSizing": sizing}
                for value, (arrangement, sizing) in _NOODS_LAYOUTS.items()
            },
            setting="screen_layout",
        ),
    ],
    # Nintendo 3DS (issue 1392): the DS's six choices. Azahar has one option
    # for the layout and another for which screen a single or large one is,
    # so the "only" and "large" choices write both; its "large_screen" puts
    # the other screen small beside it at the bottom (issue 1574). Keys,
    # values and defaults read from the buildbot's azahar_libretro.so.
    "azahar": [
        CoreOption(
            "citra_layout_option",
            "core_options.ds_layout",
            ["default", "side_by_side", "top_only", "bottom_only", "large_top", "large_bottom"],
            "default",
            value_label_keys=_layout_labels(
                "default", "side_by_side", "top_only", "bottom_only", "large_top", "large_bottom"),
            # Every value sets the swap too: stepping on from a bottom layout
            # must not leave the screens swapped (issue 1574 review).
            writes={
                "default": {"citra_layout_option": "default", "citra_swap_screen": "Top"},
                "side_by_side": {"citra_layout_option": "side_by_side", "citra_swap_screen": "Top"},
                "top_only": {"citra_layout_option": "single_screen", "citra_swap_screen": "Top"},
                "bottom_only": {"citra_layout_option": "single_screen", "citra_swap_screen": "Bottom"},
                "large_top": {"citra_layout_option": "large_screen", "citra_swap_screen": "Top"},
                "large_bottom": {"citra_layout_option": "large_screen", "citra_swap_screen": "Bottom"},
            },
            setting="screen_layout",
        ),
        _graphics(
            "citra_resolution_factor", "resolution", _AZAHAR_SCALES, "1",
            sizes=_scaled(_AZAHAR_SCALES, (400, 240), range(1, 11)), native=(400, 240),
        ),
        _graphics(
            "citra_texture_filter", "texture_filter",
            ["none", "Anime4K", "Bicubic", "ScaleForce", "xBRZ", "MMPX"], "none",
            value_label_keys={"none": "graphics.value.off"},
        ),
    ],
    # Citra, a 3DS core the console's picker lists by its .info (issue 1574):
    # the layout only, stored under Azahar's names, since the core has four
    # layouts and two of them are each two of ours. Keys and values read from
    # the buildbot's citra_libretro.so of 2026-12-30.
    "citra": [
        CoreOption(
            "citra_layout_option",
            "core_options.ds_layout",
            list(_CITRA_LAYOUTS),
            "default",
            value_label_keys=_layout_labels(*_CITRA_LAYOUTS),
            writes={
                value: {"citra_layout_option": layout, "citra_swap_screen": swap}
                for value, (layout, swap) in _CITRA_LAYOUTS.items()
            },
            setting="screen_layout",
        ),
    ],
    # Citra 2018 (issue 1587): Citra's layouts and swap, under its own
    # prefix, re-read while the game runs. Read from the buildbot's
    # citra2018_libretro.so of 2026-12-30.
    "citra2018": [
        CoreOption(
            "citra2018_layout_option",
            "core_options.ds_layout",
            list(_CITRA_LAYOUTS),
            "default",
            value_label_keys=_layout_labels(*_CITRA_LAYOUTS),
            writes={
                value: {"citra2018_layout_option": layout, "citra2018_swap_screen": swap}
                for value, (layout, swap) in _CITRA_LAYOUTS.items()
            },
            setting="screen_layout",
        ),
    ],
    # melonDS DS, a DS core the picker lists by its .info (issue 1574). It
    # steps through a list of up to eight layouts with a button of its own;
    # a layout of ours is a list of one, its first. Its "largescreen" layouts
    # are one screen large and the other small beside it. Keys, values and
    # defaults read from the buildbot's melondsds_libretro.so of 2026-12-30,
    # which declares them when a game loads. The core's own default list
    # starts on top and bottom, so that value writes only the first layout.
    "melondsds": [
        CoreOption(
            "melonds_screen_layout1",
            "core_options.ds_layout",
            ["top-bottom", "left-right", "top", "bottom", "largescreen-top", "largescreen-bottom"],
            "top-bottom",
            value_label_keys=_layout_labels(
                "top-bottom", "left-right", "top", "bottom", "largescreen-top", "largescreen-bottom"),
            writes={
                value: {"melonds_number_of_screen_layouts": "1", "melonds_screen_layout1": value}
                for value in ("left-right", "top", "bottom", "largescreen-top", "largescreen-bottom")
            },
            setting="screen_layout",
        ),
    ],
    # The Wii Remote's pointer (issue 1513): the right stick, absolute (the
    # core's default), or the mouse. dolphin takes one or the other, never
    # both. Key and values read from the buildbot's dolphin_libretro.so
    # ("Right Stick controls pointer (absolute)", "Mouse controls pointer");
    # its relative stick mode is left out. The GameCube has no pointer.
    "dolphin": [
        CoreOption(
            "dolphin_ir_mode",
            "core_options.wii_pointer",
            ["1", "2"],
            "1",
            consoles=("WII",),
            value_label_keys={
                "1": "core_options.wii_pointer.stick",
                "2": "core_options.wii_pointer.mouse",
            },
        ),
        _graphics(
            "dolphin_efb_scale", "resolution", _DOLPHIN_SCALES, "1",
            sizes=_scaled(_DOLPHIN_SCALES, (640, 528), range(1, 9)), native=(640, 528),
        ),
        _graphics(
            "dolphin_max_anisotropy", "anisotropy", ["0", "1", "2", "3", "4"], "0",
            value_label_keys={"0": "graphics.value.off"},
            value_names={"1": "2x", "2": "4x", "3": "8x", "4": "16x"},
        ),
        _graphics(
            "dolphin_widescreen_hack", "widescreen", ["disabled", "enabled"], "disabled", value_label_keys=OFF_ON,
        ),
        _graphics(
            "dolphin_shader_compilation_mode", "stutter", ["0", "1", "2", "3"], "0",
            value_label_keys={
                "0": "graphics.stutter.off",
                "1": "graphics.stutter.uber",
                "2": "graphics.stutter.uber_async",
                "3": "graphics.stutter.skip",
            },
        ),
    ],
    # Saturn on Kronos (Beetle Saturn has no resolution option).
    "kronos": [
        _graphics(
            "kronos_resolution_mode", "resolution", _KRONOS_SCALES, "original", restart=True,
            sizes=_scaled(_KRONOS_SCALES, (320, 224), (1, 2, 4, 8)), native=(320, 224),
        ),
        _graphics("kronos_meshmode", "mesh", ["disabled", "enabled"], "disabled", value_label_keys=OFF_ON),
    ],
    # Super Nintendo: the HD Mode 7 of the games that rotate and scale a
    # background (racing and flying games).
    "bsnes": [
        _graphics(
            "bsnes_mode7_scale", "mode7", ["1x", "2x", "3x", "4x"], "1x",
            value_label_keys={"1x": "graphics.value.off"},
        ),
    ],
    "snes9x": [
        _graphics(
            "snes9x_mode7_hires", "mode7", ["disabled", "2x", "4x"], "disabled",
            value_label_keys={"disabled": "graphics.value.off"},
        ),
    ],
}
# DeSmuME 2015 (issue 1587) declares DeSmuME's layout option with the same
# values and the same "show both screens" switch for the hybrids, re-read
# while the game runs (libretro/desmume2015's libretro.cpp and its buildbot
# core of 2026-12-30), so it has the same Screen layout. Its resolution
# option is not DeSmuME's.
CORE_OPTIONS["desmume2015"] = [CORE_OPTIONS["desmume"][0]]


#: Options OpenEmux sets on every launch unless the user picked another value
#: inside RetroArch, as ``{key: (value, core's own default)}`` per core stem,
#: then console. RetroArch writes every option a core declares into its
#: ``.opt``, the defaults included, so a value equal to the core's default
#: says nothing about the user's wish and is replaced; any other value was a
#: choice and is kept.
#:
#: The DS cores' touchscreen (issue 1306): both default to a *relative*
#: mouse, which moves the core's own crosshair by mouse motion and only works
#: once the mouse is grabbed; their touch mode puts a touch under the pointer.
#: DeSmuME has only the two modes; melonDS also has a stick-driven cursor,
#: kept for whoever chose it. Azahar's mouse touch is on by default and reads
#: the pointer's position (issue 1392); written anyway, so a launch always
#: says it, unless the user turned it off.
POINTER_DEFAULTS = {
    "desmume": {"NDS": {"desmume_pointer_type": ("touch", "mouse")}},
    "melonds": {"NDS": {"melonds_touch_mode": ("Touch", "Mouse")}},
    "azahar": {"N3DS": {"citra_enable_mouse_touchscreen": ("enabled", "enabled")}},
    # Citra too (issue 1574): its mouse touch, on by default, is spelled
    # without "enable". melonDS DS is left alone: its default "auto" already
    # touches under the pointer and still follows the stick, which "touch"
    # would take from a player on a pad (issue 1574 review).
    "citra": {"N3DS": {"citra_mouse_touchscreen": ("enabled", "enabled")}},
    # Issue 1587: DeSmuME 2015 has DeSmuME's two modes, and Citra 2018
    # Citra's mouse touch under its own prefix. NooDS is left alone like
    # melonDS DS: its "Auto" touches under the pointer and follows the stick.
    "desmume2015": {"NDS": {"desmume_pointer_type": ("touch", "mouse")}},
    "citra2018": {"N3DS": {"citra2018_mouse_touchscreen": ("enabled", "enabled")}},
}


#: The folder RetroArch keeps a core's own ``.opt`` in, for cores that share
#: their option keys with a sibling core: DeSmuME 2015 declares DeSmuME's
#: ``desmume_screens_layout``, and melonDS DS names its options ``melonds_*``
#: too; Azahar keeps Citra's ``citra_*``, which every fork of it declares.
#: The DS pair sort before the core they shadow (``"DeSmuME 2015/"`` <
#: ``"DeSmuME/"``), so recognising the file by its keys alone would take the
#: sibling's settings for the launched core's. Values are the cores' display
#: names, which RetroArch uses for the folder.
OPTIONS_FOLDERS = {
    "desmume": "DeSmuME",
    "melonds": "melonDS",
    "azahar": "Azahar",
    # Issue 1574: melonDS DS shares melonDS's prefix, and Citra Azahar's keys.
    "melondsds": "melonDS DS",
    "citra": "Citra",
    # Issue 1587: DeSmuME 2015 shares DeSmuME's keys; Citra 2018 has keys of
    # its own, and NooDS too, but a folder lets the first game that changes
    # the layout find where the file goes.
    "desmume2015": "DeSmuME 2015",
    "citra2018": "Citra2018",
    "noods": "NooDS",
    # Every Wii and GameCube launch writes an options file (issue 1513), so
    # dolphin's own must always be found. The cores of the Graphics settings
    # (issue 1530) too, by the library name each reports
    # (``retro_get_system_info``): their keys are shared with ``bsnes-hd
    # beta``, ``Snes9x 2010``, Flycast GLES2, PCSX ReARMed's builds and the
    # other Mupen64Plus-Next builds.
    "dolphin": "dolphin-emu",
    "pcsx2": "ParaLLEl PS2",
    "ppsspp": "PPSSPP",
    "flycast": "Flycast",
    "mupen64plus_next": "Mupen64Plus-Next",
    "mednafen_psx_hw": "Beetle PSX HW",
    "swanstation": "SwanStation",
    "pcsx_rearmed": "PCSX-ReARMed",
    "kronos": "Kronos",
    "bsnes": "bsnes",
    "snes9x": "Snes9x",
}


def options_folder(core_filename):
    """The folder of this core's own ``.opt``, or ``None`` to go by its keys."""
    return OPTIONS_FOLDERS.get(core_stem(core_filename))


def launch_defaults(core_filename, console, inherited):
    """The ``POINTER_DEFAULTS`` this launch writes, given the user's ``.opt``."""
    by_console = POINTER_DEFAULTS.get(core_stem(core_filename), {})
    defaults = by_console.get(resolve_system_id(console), {})
    return {
        key: value
        for key, (value, core_default) in defaults.items()
        if inherited.get(key, core_default) == core_default
    }


def has_launch_defaults(core_filename, console):
    """Whether this core has ``POINTER_DEFAULTS`` for this console."""
    by_console = POINTER_DEFAULTS.get(core_stem(core_filename), {})
    return bool(by_console.get(resolve_system_id(console)))


#: Options OpenEmux sets on every launch of a console, whatever the user
#: chose: they are how a feature works, not a preference. Per core stem, then
#: console. Flycast gives each Dreamcast game a memory card of its own in
#: slot A1 (issue 1213, ``core/dreamcast_vmu.py``); the value was read from
#: Flycast's ``libretro_core_options.h``. Azahar draws with OpenGL (issue
#: 1392): its "Auto" follows RetroArch's driver, and a Vulkan pick would switch
#: away from the ``glcore`` the launch starts on (``hw_driver``), where the
#: in-game bar's shader would not load.
FIXED_OPTIONS = {
    "flycast": {
        "DC": {dreamcast_vmu.PER_GAME_OPTION: dreamcast_vmu.PER_GAME_VALUE},
    },
    "azahar": {
        "N3DS": {"citra_graphics_api": "OpenGL"},
    },
    # The same for pcsx2 (issue 1415): its "Auto" renderer follows RetroArch's
    # preferred context, and Vulkan or paraLLEl-GS would leave glcore.
    "pcsx2": {
        "PS2": {"pcsx2_renderer": "OpenGL"},
    },
    # Dolphin runs on one thread (issue 1513). In its dual-core mode the
    # frontend's thread is the GPU thread, and the core's
    # ``retro_serialize_size`` waits for a job on the CPU thread without
    # declaring itself as that thread, as ``retro_serialize`` does: the CPU
    # thread then waits for the GPU, which is the waiting thread, and saving
    # a state (or the auto-save when a game closes) froze RetroArch for good.
    # On one thread the frontend's thread is the CPU thread and the state is
    # written in place. Fixed, not a default: a freeze on closing costs the
    # player the progress since the last save.
    "dolphin": {
        "GC": {"dolphin_main_cpu_thread": "disabled"},
        "WII": {"dolphin_main_cpu_thread": "disabled"},
    },
}


def fixed_options(core_filename, console):
    """The options every launch of ``console`` on this core carries, or ``{}``."""
    by_console = FIXED_OPTIONS.get(core_stem(core_filename), {})
    return dict(by_console.get(resolve_system_id(console), {}))


#: Values whose stored spelling is not what a person should be shown. Only
#: where the two genuinely differ: a resolution reads fine as "960x544" and a
#: filter as "bilinear", but "hardware_vk" names an API, not a setting.
VALUE_LABELS = {
    "hardware": "Hardware",
    "hardware_gl": "OpenGL",
    "hardware_vk": "Vulkan",
}


def value_label(value, option=None, translate=None):
    """What the picker shows for a stored value.

    ``translate`` turns an i18n key into the user's language (the UI's
    ``self.t``); it is needed only for an option with ``value_label_keys``
    or a resolution (``CoreOption.sizes``).
    """
    if option is not None and translate is not None and value in option.sizes:
        return resolution_labels(option, translate)[value]
    key = option.value_label_keys.get(value) if option is not None else None
    if key and translate is not None:
        return translate(key)
    if option is not None and value in option.value_names:
        return option.value_names[value]
    return VALUE_LABELS.get(value, value)


#: The screens a resolution is named after: ``(name, width, height)``.
SCREENS = (("720p", 1280, 720), ("1080p", 1920, 1080), ("1440p", 2560, 1440), ("4K", 3840, 2160))


def screen_for(size):
    """The largest screen ``size`` fills, by width: ``"1080p"``, or ``None``."""
    width, _height = size
    found = None
    for name, screen_width, _screen_height in SCREENS:
        if width >= screen_width:
            found = name
    return found


def _factor_text(size, native):
    factor = size[0] / native[0]
    text = f"{factor:.1f}".rstrip("0").rstrip(".")
    return f"{text}x"


def resolution_labels(option, translate):
    """``{value: label}`` of a resolution: "1x (original)", "3x, for a 1080p screen".

    Each screen is named once, on the smallest value that fills it: "4x" and
    "5x" both fill 1440p, and only the first says so.
    """
    labels = {}
    named = set()
    for value in option.values:
        size = option.sizes[value]
        factor = _factor_text(size, option.native)
        if size == option.native:
            labels[value] = translate("graphics.resolution.original")
            continue
        screen = screen_for(size)
        if screen is not None and screen not in named:
            named.add(screen)
            labels[value] = translate("graphics.resolution.for_screen", factor=factor, screen=screen)
        else:
            labels[value] = factor
    return labels


def core_stem(core_filename):
    """``mednafen_psx_hw_libretro.so`` -> ``mednafen_psx_hw``."""
    if not core_filename:
        return ""
    name = Path(str(core_filename)).name
    for suffix in ("_libretro.so", "_libretro.dll", "_libretro.dylib", ".so", ".dylib"):
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name


def _all_options(core_filename):
    return list(CORE_OPTIONS.get(core_stem(core_filename), []))


def options_for_core(core_filename, console):
    """The options this core exposes for this console, or ``[]`` when none."""
    return [option for option in _all_options(core_filename) if option.applies_to(console)]


def graphics_options(core_filename, console):
    """This core's Graphics settings for this console, in ``GRAPHICS_SETTINGS`` order."""
    found = [option for option in options_for_core(core_filename, console) if option.graphics]
    return sorted(found, key=lambda option: GRAPHICS_SETTINGS.index(option.setting))


def advanced_options(core_filename, console):
    """The rest: the options of the Advanced group."""
    return [option for option in options_for_core(core_filename, console) if not option.graphics]


def resolution_option(core_filename, console):
    """This core's Resolution for this console, or ``None``."""
    for option in graphics_options(core_filename, console):
        if option.setting == "resolution":
            return option
    return None


def screen_layout_option(core_filename, console):
    """This core's Screen layout for this console (issue 1574), or ``None``."""
    for option in graphics_options(core_filename, console):
        if option.setting == "screen_layout":
            return option
    return None


#: The DS and 3DS cores that have no Screen layout, on purpose (issue 1587):
#: their games keep the plain in-game bar, and Graphics has no "Screen
#: layout". By core stem, each with the reason; every DS and 3DS core
#: OpenEmux can list is either here or has a layout (``test_core_options``
#: walks them), so a core never loses the button without someone deciding.
NO_SCREEN_LAYOUT = {
    # Its "pokedaisy_ds_layout" is only the layout the game opens in, read
    # once at load, and the companion settings PokeDaisy saves win over it:
    # the layout belongs to PokeDaisy's own menu (openemux-cores' pinned
    # source, linux/libretro-ds/pd_ds_libretro.cpp).
    "pokedaisy_ds": "PokeDaisy's own menu sets the layout",
    # Declares no layout option at all (src/libretro_core.cpp, and the
    # buildbot's panda3ds_libretro.so of 2026-12-30).
    "panda3ds": "the core has no layout option",
    # An .info and no build on any platform of the buildbot (2026-12-30):
    # no options to read, so none are guessed.
    "azahar_splitscreen": "no build to read the options from",
    "citra_canary": "no build to read the options from",
    "trident": "no build to read the options from",
}


def has_no_screen_layout(core_filename):
    """Whether this core is one of ``NO_SCREEN_LAYOUT``'s."""
    return core_stem(core_filename) in NO_SCREEN_LAYOUT


def layout_writes(option, name):
    """The core's own options for the layout called ``name`` in ``SCREEN_LAYOUTS``."""
    value = option.values[SCREEN_LAYOUTS.index(name)]
    return dict(option.writes.get(value) or {option.key: value})


def option_keys(option):
    """Every key of the core's that ``option``'s values write."""
    keys = {option.key}
    for written in option.writes.values():
        keys.update(written)
    return keys


def collapse(option, values):
    """The value of ``option`` that the core's ``values`` stand for, or ``None``.

    The reverse of ``expand``: Azahar's ``single_screen`` with ``Top`` is
    ``top_only``. A value whose every write matches wins; then one of the
    option's own values on its key alone (DeSmuME's hybrid layout with both
    small screens, set in RetroArch's menu). A value the option does not
    offer is ``None``.
    """
    for value in option.values:
        written = option.writes.get(value)
        if written and all(values.get(key) == want for key, want in written.items()):
            return value
    value = values.get(option.key)
    return value if value in option.values and value not in option.writes else None


def description_key(option):
    """The i18n key of the one line under a Graphics setting."""
    return GRAPHICS_LABELS[option.setting][1]


def option_prefix(core_filename):
    """The prefix a core's own option keys share, or ``""``.

    Not the same thing as the file name: Beetle PSX HW ships as
    ``mednafen_psx_hw_libretro.so`` and names its options ``beetle_psx_hw_*``.
    The launcher recognises the core's existing options file by this prefix,
    so it has to come from the options themselves. A core with one option
    here gets that whole key, which still finds its file: RetroArch writes
    every option the core declares into it.
    """
    options = _all_options(core_filename)
    if not options:
        return ""
    return os.path.commonprefix([option.key for option in options])


def option_for_key(core_filename, key, console):
    for option in options_for_core(core_filename, console):
        if option.key == key:
            return option
    return None


def sanitize(core_filename, chosen, console, keep_defaults=False):
    """Drop anything this core would not understand, or not for this console.

    A value the core does not know is silently ignored by RetroArch, which
    looks exactly like the setting doing nothing -- so it never gets written.
    The default is dropped too: it is what the core does anyway, and leaving
    it out keeps the file to what the user actually changed. A game's own
    values keep it (``keep_defaults``): "original" on a game is a choice
    over the console's "3x", not nothing.
    """
    clean = {}
    for key, value in (chosen or {}).items():
        option = option_for_key(core_filename, key, console)
        if option is None:
            logger.info("core_options: %s has no option %s for %s", core_filename, key, console)
            continue
        if not option.is_valid(value):
            logger.warning("core_options: %r is not a value %s accepts", value, key)
            continue
        if value == option.default and not keep_defaults:
            continue
        clean[key] = value
    return clean


def expand(core_filename, chosen, console):
    """``chosen`` in the core's own keys and values (``CoreOption.writes``)."""
    expanded = {}
    for key, value in chosen.items():
        option = option_for_key(core_filename, key, console)
        writes = option.writes.get(value) if option is not None else None
        expanded.update(writes or {key: value})
    return expanded


def render_options_file(chosen, inherited=None):
    """The text RetroArch reads: ``key = "value"``, one per line.

    ``inherited`` is whatever the user already configured for this core inside
    RetroArch itself; ours are applied on top rather than replacing it, so
    pointing RetroArch at our file for one launch does not quietly discard
    everything else they set.
    """
    merged = dict(inherited or {})
    merged.update(chosen or {})
    lines = [f'{key} = "{value}"' for key, value in sorted(merged.items())]
    return "\n".join(lines) + ("\n" if lines else "")


def read_options_file(path):
    """Parse a RetroArch options file into a dict. Missing file -> ``{}``."""
    path = Path(path)
    if not path.is_file():
        return {}
    values = {}
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            if not sep:
                continue
            values[key.strip()] = value.strip().strip('"')
    except OSError as exc:
        logger.warning("core_options: cannot read %s: %s", path, exc)
        return {}
    return values


def update_options_file(path, values):
    """Set ``values`` in the options file at ``path``, leaving every other line.

    A key already in the file is changed where it stands; a new one goes at
    the end. A file that does not exist yet is created, folder and all.
    Errors propagate: the caller says what could not be kept.
    """
    path = Path(path)
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    seen = set()
    kept = []
    for line in lines:
        key, sep, _value = line.partition("=")
        key = key.strip()
        if sep and key in values:
            seen.add(key)
            kept.append(f'{key} = "{values[key]}"')
        else:
            kept.append(line)
    kept.extend(f'{key} = "{value}"' for key, value in sorted(values.items()) if key not in seen)
    atomic_write_text(path, "\n".join(kept) + "\n")


class LaunchOptionsFile:
    """The options file one launch pointed RetroArch at (issue 1434).

    With ``global_core_options`` on, RetroArch saves the options to the file
    ``core_options_path`` names -- ours -- when the game unloads and when the
    Quick Menu saves them, never to the core's own ``.opt``. What the user
    changed there during the game is carried to ``opt_path`` when it ends.

    ``written`` is what the launch wrote, ``owned`` the keys OpenEmux set
    itself (``fixed_options``, a launch's ``extra``, the user's choices in
    OpenEmux): those stay OpenEmux's, the next launch writes them again.
    ``opt_path`` is the core's own ``.opt``, or ``None`` when it has none and
    its folder is not known.
    """

    def __init__(self, path, written, owned, opt_path, user_keys=(), baseline=None, rom_path=None, console=None,
                 core=None):
        self.path = path
        self.written = dict(written)
        self.owned = frozenset(owned)
        self.opt_path = opt_path
        # The game's own (issue 1567): keys whose in-game change belongs to
        # this game's RetroArch layer rather than to the core's ``.opt`` --
        # the user's choices in OpenEmux, which a change made in RetroArch
        # now wins over, and what the layer already holds. ``baseline`` is
        # their value without the layer: a key put back to it leaves it.
        self.user_keys = frozenset(user_keys) if rom_path else frozenset()
        self.baseline = dict(baseline or {})
        self.rom_path = rom_path
        self.console = console
        #: The DS and 3DS screen layout (issue 1574): set in the running game,
        #: from the in-game bar or RetroArch's menu, it is the game's own
        #: choice, kept by ``keep_screen_layout`` -- neither carried into the
        #: core's ``.opt`` nor a change "made in RetroArch".
        self.layout = screen_layout_option(core, console) if core and rom_path and console else None
        self.core = core
        if self.layout is not None:
            self.own(option_keys(self.layout))

    def own(self, keys):
        """Make ``keys`` OpenEmux's: a value set in the running game (issue 1530).

        The pause menu's Graphics sends a game's own value to RetroArch, which
        saves it to this file when the game ends; owned, it is not carried
        into the core's ``.opt`` for every other game.
        """
        self.owned = self.owned | frozenset(keys)
        self.user_keys = self.user_keys - frozenset(keys)

    def _ended(self):
        try:
            return read_options_file(self.path)
        except ValueError as exc:  # the file RetroArch saved is not UTF-8
            logger.warning("core options: cannot read the game's options in %s: %s", self.path, exc)
            return None

    def changes(self, ended=None):
        """What the file says now that differs from what the launch wrote."""
        ended = read_options_file(self.path) if ended is None else ended
        return {
            key: value
            for key, value in ended.items()
            if key not in self.owned and key not in self.user_keys and self.written.get(key) != value
        }

    def user_changes(self, ended=None):
        """The changes that are the game's own (issue 1567)."""
        ended = read_options_file(self.path) if ended is None else ended
        return {
            key: value
            for key, value in ended.items()
            if key in self.user_keys and self.written.get(key) != value
        }

    def keep_screen_layout(self, store, ended=None):
        """Keep the layout the game ended on as the game's own; returns whether it moved."""
        if store is None or self.layout is None:
            return False
        ended = self._ended() if ended is None else ended
        if not ended:
            return False
        now = collapse(self.layout, ended)
        # Against what the game would start on now, not what this launch
        # wrote: the pause menu may have stored another layout since.
        try:
            kept = store.effective(self.rom_path, self.console, self.core).get(self.layout.key)
        except (OSError, ValueError):
            kept = None
        if now is None or now == (kept or self.layout.default):
            return False
        try:
            store.set_for_rom(self.rom_path, self.console, self.core, self.layout.key, now)
        except (OSError, ValueError) as exc:
            logger.warning("core options: cannot keep the screen layout for %s: %s", self.rom_path, exc)
            return False
        logger.info("screen layout kept for the game: %s=%s", self.layout.key, now)
        return True

    def keep_user_changes(self, store, ended=None):
        """Keep the game's own changes in ``store``; returns whether its layer moved."""
        if store is None or not self.user_keys:
            return False
        ended = self._ended() if ended is None else ended
        if not ended:
            return False
        changed = self.user_changes(ended)
        kept = {key: value for key, value in changed.items() if self.baseline.get(key) != value}
        reverted = [key for key in changed if key not in kept]
        try:
            return store.merge(self.rom_path, self.console, "core_options", kept, reverted)
        except (OSError, ValueError) as exc:
            logger.warning("core options: cannot keep the game's changes for %s: %s", self.rom_path, exc)
            return False

    def write_back(self):
        """Keep the in-game changes in the core's ``.opt``; returns them."""
        ended = self._ended()
        if ended is None:
            return {}
        changes = self.changes(ended)
        if not changes:
            return {}
        if self.opt_path is None:
            logger.info("core options: no options file to keep %d in-game change(s) in", len(changes))
            return {}
        try:
            update_options_file(self.opt_path, changes)
        except (OSError, ValueError) as exc:
            # ValueError: a ``.opt`` that is not UTF-8 is left as it is.
            logger.warning("core options: cannot keep in-game changes in %s: %s", self.opt_path, exc)
            return {}
        logger.info(
            "core options kept from the game: keys=%s path=%s", ",".join(sorted(changes)), self.opt_path
        )
        return changes


#: The store's entry for the games' own values (issue 1530); every other
#: top-level key is a console id.
GAMES = "games"


class CoreOptionsStore:
    """Per-console core-option choices, in ``~/.openemux/core_options.config``.

    Keyed by console and then by option key, so the same core serving two
    consoles keeps a setting per console -- the way the shader and core
    stores already work. A game's own values (issue 1530) are under
    ``GAMES``, by the game's path: ``{"console": ..., "options": {...}}``.
    """

    def __init__(self, config_file):
        self.config_file = Path(config_file).expanduser()
        #: Called as ``(keys, console=..., rom_path=...)`` with the core's own
        #: keys of a choice just made in OpenEmux, so a change the user made
        #: in RetroArch for the same option stops winning over it (issue 1567).
        self.on_choice = None

    def _chosen(self, core_filename, console, key, value, rom_path=None):
        if self.on_choice is None:
            return
        option = option_for_key(core_filename, key, console)
        keys = {key}
        if option is not None:
            for written in option.writes.values():
                keys.update(written)
        self.on_choice(keys, console=resolve_system_id(console), rom_path=rom_path)

    def load(self):
        if not self.config_file.exists():
            return {}
        try:
            data = json.loads(self.config_file.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError(f"not an object: {type(data).__name__}")
            return data
        except (OSError, ValueError) as exc:
            # The next set_for_console would write "{}" over every tuned
            # option in the file. Keep it instead (issue #209).
            quarantine_state_file(self.config_file, exc)
            return {}

    def save(self, data):
        atomic_write_text(self.config_file, json.dumps(data, indent=2, sort_keys=True))
        return data

    def get_for_console(self, console, core_filename):
        chosen = self.load().get(str(console), {})
        return sanitize(core_filename, chosen, console)

    def set_for_console(self, console, core_filename, key, value):
        """Set (or with ``value=None`` clear) one option for a console."""
        option = option_for_key(core_filename, key, console)
        if option is None:
            return self.get_for_console(console, core_filename)
        data = self.load()
        console_options = dict(data.get(str(console), {}))
        if value is None or value == option.default or not option.is_valid(value):
            console_options.pop(key, None)
        else:
            console_options[key] = value
        if console_options:
            data[str(console)] = console_options
        else:
            data.pop(str(console), None)
        self.save(data)
        self._chosen(core_filename, console, key, value)
        return self.get_for_console(console, core_filename)

    # -- a game's own values (issue 1530) -----------------------------------
    def _games(self, data):
        games = data.get(GAMES)
        return games if isinstance(games, dict) else {}

    def game_values(self, rom_path):
        """What the game has of its own, as stored (unchecked), or ``{}``."""
        entry = self._games(self.load()).get(str(rom_path))
        options = entry.get("options") if isinstance(entry, dict) else None
        return dict(options) if isinstance(options, dict) else {}

    def get_for_rom(self, rom_path, console, core_filename):
        """The game's own values this core understands, defaults included."""
        return sanitize(core_filename, self.game_values(rom_path), console, keep_defaults=True)

    def set_for_rom(self, rom_path, console, core_filename, key, value):
        """Set (or with ``value=None`` give back to the console) one of the game's values."""
        option = option_for_key(core_filename, key, console)
        if option is None or (value is not None and not option.is_valid(value)):
            return self.get_for_rom(rom_path, console, core_filename)
        data = self.load()
        games = self._games(data)
        entry = games.get(str(rom_path))
        options = dict(entry.get("options") or {}) if isinstance(entry, dict) else {}
        if value is None:
            options.pop(key, None)
        else:
            options[key] = value
        if options:
            games[str(rom_path)] = {"console": resolve_system_id(console), "options": options}
        else:
            games.pop(str(rom_path), None)
        if games:
            data[GAMES] = games
        else:
            data.pop(GAMES, None)
        self.save(data)
        self._chosen(core_filename, console, key, value, rom_path=rom_path)
        return self.get_for_rom(rom_path, console, core_filename)

    def set_many_for_rom(self, rom_path, console, core_filename, values):
        """Several of the game's values at once (the test's "Apply to this game")."""
        for key, value in values.items():
            self.set_for_rom(rom_path, console, core_filename, key, value)
        return self.get_for_rom(rom_path, console, core_filename)

    def effective(self, rom_path, console, core_filename):
        """What a launch of the game writes: the console's, then the game's over it."""
        chosen = self.get_for_console(console, core_filename)
        if rom_path:
            chosen.update(self.get_for_rom(rom_path, console, core_filename))
        return chosen

    def rom_override_paths(self):
        """Every game with values of its own."""
        return list(self._games(self.load()))

    def repath_rom(self, old_path, new_path):
        """Follow a renamed or moved game."""
        data = self.load()
        games = self._games(data)
        entry = games.pop(str(old_path), None)
        if entry is None:
            return
        games[str(new_path)] = entry
        data[GAMES] = games
        self.save(data)

    def forget_rom(self, rom_path):
        """Drop a deleted game's values."""
        data = self.load()
        games = self._games(data)
        if games.pop(str(rom_path), None) is None:
            return
        if games:
            data[GAMES] = games
        else:
            data.pop(GAMES, None)
        self.save(data)
