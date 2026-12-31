from pathlib import PurePath

from openemux.core.platform import core_stem, normalize_core_filename

SYSTEMS = [
    {
        "id": "A2600",
        "display_name": "Atari 2600",
        "aliases": [],
        "extensions": [".a26", ".bin", ".rom"],
        "thumbnail_system": "Atari - 2600",
        "runtime_core_candidates": ["stella_libretro.so"],
        "icon_name": "applications-games-symbolic",
    },
    {
        "id": "A5200",
        "display_name": "Atari 5200",
        "aliases": [],
        "extensions": [".a52", ".bin", ".rom"],
        "thumbnail_system": "Atari - 5200",
        "runtime_core_candidates": ["atari800_libretro.so"],
        "icon_name": "applications-games-symbolic",
    },
    {
        "id": "A7800",
        "display_name": "Atari 7800",
        "aliases": [],
        "extensions": [".a78", ".bin"],
        "thumbnail_system": "Atari - 7800",
        "runtime_core_candidates": ["prosystem_libretro.so"],
        "icon_name": "applications-games-symbolic",
    },
    {
        "id": "LYNX",
        "display_name": "Atari Lynx",
        "aliases": [],
        "extensions": [".lnx"],
        "thumbnail_system": "Atari - Lynx",
        "runtime_core_candidates": ["mednafen_lynx_libretro.so"],
        "icon_name": "applications-games-symbolic",
    },
    {
        "id": "ARCADE",
        "display_name": "Arcade",
        "aliases": ["fbneo"],
        # The zip (or 7z) *is* the game: a set of chip dumps FinalBurn Neo
        # opens by its exact name (issue 1142), never a container to look into.
        "extensions": [".zip", ".7z"],
        "thumbnail_system": "FBNeo - Arcade Games",
        "runtime_core_candidates": ["fbneo_libretro.so"],
        "icon_name": "applications-games-symbolic",
    },
    {
        "id": "CV",
        "display_name": "ColecoVision",
        "aliases": [],
        "extensions": [".col", ".rom", ".bin"],
        "thumbnail_system": "Coleco - ColecoVision",
        "runtime_core_candidates": ["bluemsx_libretro.so", "gearcoleco_libretro.so"],
        "icon_name": "applications-games-symbolic",
    },
    {
        "id": "FDS",
        "display_name": "Famicom Disk System",
        "aliases": [],
        "extensions": [".fds"],
        "thumbnail_system": "Nintendo - Family Computer Disk System",
        "runtime_core_candidates": ["nestopia_libretro.so", "fceumm_libretro.so"],
        "icon_name": "applications-games-symbolic",
    },
    {
        "id": "FC",
        "display_name": "Nintendo (NES)",
        "aliases": ["nes"],
        "extensions": [".nes"],
        "thumbnail_system": "Nintendo - Nintendo Entertainment System",
        "runtime_core_candidates": ["nestopia_libretro.so", "fceumm_libretro.so", "mesen_libretro.so"],
        "icon_name": "applications-games-symbolic",
    },
    {
        "id": "GB",
        "display_name": "Game Boy",
        "aliases": [],
        "extensions": [".gb"],
        "thumbnail_system": "Nintendo - Game Boy",
        "runtime_core_candidates": ["gambatte_libretro.so", "mgba_libretro.so"],
        "icon_name": "applications-games-symbolic",
    },
    {
        "id": "GBC",
        "display_name": "Game Boy Color",
        "aliases": [],
        "extensions": [".gbc"],
        "thumbnail_system": "Nintendo - Game Boy Color",
        "runtime_core_candidates": ["gambatte_libretro.so", "mgba_libretro.so"],
        "icon_name": "applications-games-symbolic",
    },
    {
        "id": "GBA",
        "display_name": "Game Boy Advance",
        "aliases": [],
        "extensions": [".gba"],
        "thumbnail_system": "Nintendo - Game Boy Advance",
        "runtime_core_candidates": ["mgba_libretro.so", "gpsp_libretro.so"],
        "icon_name": "phone-symbolic",
    },
    {
        "id": "GG",
        "display_name": "Game Gear",
        "aliases": [],
        "extensions": [".gg"],
        "thumbnail_system": "Sega - Game Gear",
        "runtime_core_candidates": ["genesis_plus_gx_libretro.so", "gearsystem_libretro.so"],
        "icon_name": "applications-games-symbolic",
    },
    {
        "id": "INTV",
        "display_name": "Intellivision",
        "aliases": [],
        "extensions": [".int", ".bin", ".rom"],
        "thumbnail_system": "Mattel - Intellivision",
        "runtime_core_candidates": ["freeintv_libretro.so"],
        "icon_name": "applications-games-symbolic",
    },
    {
        "id": "NGP",
        "display_name": "NeoGeo Pocket",
        "aliases": [],
        "extensions": [".ngp", ".ngc"],
        "thumbnail_system": "SNK - Neo Geo Pocket",
        "runtime_core_candidates": ["mednafen_ngp_libretro.so"],
        "icon_name": "applications-games-symbolic",
    },
    {
        "id": "N64",
        "display_name": "Nintendo 64",
        "aliases": [],
        "extensions": [".n64", ".z64", ".v64"],
        "thumbnail_system": "Nintendo - Nintendo 64",
        "runtime_core_candidates": ["mupen64plus_next_libretro.so", "parallel_n64_libretro.so"],
        "icon_name": "applications-games-symbolic",
    },
    {
        "id": "NDS",
        "display_name": "Nintendo DS",
        "aliases": [],
        "extensions": [".nds"],
        "thumbnail_system": "Nintendo - Nintendo DS",
        "runtime_core_candidates": ["desmume_libretro.so", "melonds_libretro.so"],
        "icon_name": "applications-games-symbolic",
    },
    {
        "id": "N3DS",
        "display_name": "Nintendo 3DS",
        "aliases": ["3ds", "nintendo3ds"],
        # What Azahar plays as it is, decrypted (issue 1392). Left out on
        # purpose: .app, .elf and .axf are too generic to claim, and a .cia is
        # an installer the core does not run.
        "extensions": [".3ds", ".cci", ".cxi", ".3dsx", ".zcci", ".zcxi", ".z3dsx"],
        "thumbnail_system": "Nintendo - Nintendo 3DS",
        "runtime_core_candidates": ["azahar_libretro.so"],
        "icon_name": "applications-games-symbolic",
    },
    {
        "id": "GC",
        "display_name": "Nintendo GameCube",
        "aliases": [],
        "extensions": [".iso", ".gcm", ".ciso", ".rvz", ".wia"],
        "thumbnail_system": "Nintendo - GameCube",
        "runtime_core_candidates": ["dolphin_libretro.so"],
        "icon_name": "applications-games-symbolic",
    },
    # The Wii runs on the GameCube's dolphin core, with no BIOS (issue 1513).
    # `.wad` channels install to a NAND, which is out of scope; `.elf`/`.dol`
    # are generic. A disc image both consoles take is told apart by its
    # header on import (core/disc_header.py); in the library the folder decides.
    {
        "id": "WII",
        "display_name": "Nintendo Wii",
        "aliases": ["nintendowii"],
        "extensions": [".wbfs", ".iso", ".rvz", ".wia", ".ciso"],
        "thumbnail_system": "Nintendo - Wii",
        "runtime_core_candidates": ["dolphin_libretro.so"],
        "icon_name": "applications-games-symbolic",
    },
    # Pokémon Mini on PokeMini (issue 1513), which boots with its own free
    # BIOS: bios.min is optional.
    {
        "id": "POKEMINI",
        "display_name": "Pokémon Mini",
        "aliases": ["pokemonmini"],
        "extensions": [".min"],
        "thumbnail_system": "Nintendo - Pokemon Mini",
        "runtime_core_candidates": ["pokemini_libretro.so"],
        "icon_name": "applications-games-symbolic",
    },
    {
        "id": "O2",
        "display_name": "Odyssey²",
        "aliases": [],
        "extensions": [".bin", ".rom"],
        "thumbnail_system": "Magnavox - Odyssey2",
        "runtime_core_candidates": ["o2em_libretro.so"],
        "icon_name": "applications-games-symbolic",
    },
    {
        "id": "SG1000",
        "display_name": "SG-1000",
        "aliases": [],
        "extensions": [".sg", ".bin"],
        "thumbnail_system": "Sega - SG-1000",
        "runtime_core_candidates": ["genesis_plus_gx_libretro.so"],
        "icon_name": "applications-games-symbolic",
    },
    {
        "id": "S32X",
        "display_name": "Sega 32X",
        "aliases": [],
        "extensions": [".32x", ".bin", ".md"],
        "thumbnail_system": "Sega - 32X",
        "runtime_core_candidates": ["picodrive_libretro.so"],
        "icon_name": "applications-games-symbolic",
    },
    {
        "id": "MCD",
        "display_name": "Mega CD",
        "aliases": [],
        "extensions": [".cue", ".chd", ".iso"],
        "thumbnail_system": "Sega - Mega-CD - Sega CD",
        "runtime_core_candidates": ["genesis_plus_gx_libretro.so", "picodrive_libretro.so"],
        "icon_name": "applications-games-symbolic",
    },
    {
        "id": "MD",
        "display_name": "Mega Drive",
        "aliases": [],
        "extensions": [".md", ".gen", ".bin", ".smd"],
        "thumbnail_system": "Sega - Mega Drive - Genesis",
        "runtime_core_candidates": ["genesis_plus_gx_libretro.so", "picodrive_libretro.so"],
        "icon_name": "applications-games-symbolic",
    },
    {
        "id": "SMS",
        "display_name": "Sega Master System",
        "aliases": [],
        "extensions": [".sms", ".bin"],
        "thumbnail_system": "Sega - Master System - Mark III",
        "runtime_core_candidates": ["genesis_plus_gx_libretro.so", "gearsystem_libretro.so"],
        "icon_name": "applications-games-symbolic",
    },
    {
        "id": "SATURN",
        "display_name": "Sega Saturn",
        "aliases": [],
        "extensions": [".cue", ".chd", ".iso"],
        "thumbnail_system": "Sega - Saturn",
        "runtime_core_candidates": ["mednafen_saturn_libretro.so", "kronos_libretro.so"],
        "icon_name": "applications-games-symbolic",
    },
    {
        "id": "DC",
        "display_name": "Sega Dreamcast",
        "aliases": ["dreamcast"],
        # A .gdi or .cue game is a sheet plus track files; only the sheet is
        # the game (see "track_extensions").
        "extensions": [".chd", ".gdi", ".cdi", ".cue", ".m3u"],
        # The track files a .gdi or .cue names. They are part of the game but
        # never a library entry of their own, and never a save.
        "track_extensions": [".bin", ".raw"],
        "thumbnail_system": "Sega - Dreamcast",
        "runtime_core_candidates": ["flycast_libretro.so"],
        "icon_name": "applications-games-symbolic",
    },
    {
        "id": "PS",
        "display_name": "Sony PlayStation",
        "aliases": [],
        "extensions": [".cue", ".chd", ".pbp", ".iso", ".bin"],
        "thumbnail_system": "Sony - PlayStation",
        "runtime_core_candidates": ["mednafen_psx_libretro.so", "pcsx_rearmed_libretro.so"],
        "icon_name": "applications-games-symbolic",
    },
    {
        "id": "PS2",
        "display_name": "PlayStation 2",
        "aliases": ["playstation2", "sonyplaystation2"],
        # LRPS2, the pcsx2 core (issue 1415). Its .info also lists .ciso, .zso,
        # .mdf, .nrg, .gz, .img, .dump and .elf: the rare formats can come
        # later on request, and the generic ones are not claimed.
        "extensions": [".iso", ".chd", ".cso", ".cue", ".bin", ".m3u"],
        "thumbnail_system": "Sony - PlayStation 2",
        "runtime_core_candidates": ["pcsx2_libretro.so"],
        "icon_name": "applications-games-symbolic",
    },
    {
        "id": "PSP",
        "display_name": "Sony PSP",
        "aliases": [],
        "extensions": [".iso", ".cso", ".pbp"],
        "thumbnail_system": "Sony - PlayStation Portable",
        "runtime_core_candidates": ["ppsspp_libretro.so"],
        "icon_name": "applications-games-symbolic",
    },
    {
        "id": "SFC",
        "display_name": "Super Nintendo",
        "aliases": ["snes"],
        "extensions": [".sfc", ".smc"],
        "thumbnail_system": "Nintendo - Super Nintendo Entertainment System",
        "runtime_core_candidates": ["snes9x_libretro.so", "bsnes_libretro.so"],
        "icon_name": "applications-games-symbolic",
    },
    {
        "id": "PCE",
        "display_name": "PC Engine",
        "aliases": [],
        "extensions": [".pce", ".sgx", ".bin"],
        "thumbnail_system": "NEC - PC Engine - TurboGrafx 16",
        "runtime_core_candidates": ["mednafen_pce_fast_libretro.so"],
        "icon_name": "applications-games-symbolic",
    },
    {
        "id": "PCECD",
        "display_name": "PC Engine CD",
        "aliases": [],
        "extensions": [".cue", ".chd", ".iso"],
        "thumbnail_system": "NEC - PC Engine CD - TurboGrafx-CD",
        "runtime_core_candidates": ["mednafen_supergrafx_libretro.so", "mednafen_pce_fast_libretro.so"],
        "icon_name": "applications-games-symbolic",
    },
    {
        "id": "VECTREX",
        "display_name": "Vectrex",
        "aliases": [],
        "extensions": [".vec", ".bin"],
        "thumbnail_system": "GCE - Vectrex",
        "runtime_core_candidates": ["vecx_libretro.so"],
        "icon_name": "applications-games-symbolic",
    },
    {
        "id": "VB",
        "display_name": "Virtual Boy",
        "aliases": [],
        "extensions": [".vb", ".vboy", ".bin"],
        "thumbnail_system": "Nintendo - Virtual Boy",
        "runtime_core_candidates": ["mednafen_vb_libretro.so"],
        "icon_name": "applications-games-symbolic",
    },
    {
        "id": "WS",
        "display_name": "WonderSwan",
        "aliases": [],
        "extensions": [".ws", ".wsc"],
        "thumbnail_system": "Bandai - WonderSwan",
        "runtime_core_candidates": ["mednafen_wswan_libretro.so"],
        "icon_name": "applications-games-symbolic",
    },
]

#: The one order every console list follows (issue 1420): settings pages,
#: pickers, Big Picture lists, the default shelf. Grouped by maker; within a
#: maker, home consoles in release order, then handhelds in release order.
#: Makers in the order players look for them most (the maintainer's call):
#: Nintendo, Sega, Sony, Arcade, NEC, SNK, Bandai, Atari, and last the other
#: makers' consoles together in release order. ``SYSTEMS`` is sorted by it below, so the declaration
#: order above means nothing. A new console goes into its maker's group at
#: its release position, never at the end (``tests/test_systems.py`` fails
#: until it is here). An id with no system yet is skipped.
CONSOLE_ORDER = (
    # Nintendo
    "FC", "FDS", "SFC", "N64", "GC", "WII",
    "GB", "VB", "GBC", "GBA", "POKEMINI", "NDS", "N3DS",
    # Sega
    "SG1000", "SMS", "MD", "MCD", "S32X", "SATURN", "DC",
    "GG",
    # Sony
    "PS", "PS2",
    "PSP",
    # Arcade
    "ARCADE",
    # NEC
    "PCE", "PCECD",
    # SNK
    "NGP",
    # Bandai
    "WS",
    # Atari
    "A2600", "A5200", "A7800",
    "LYNX",
    # Others
    "O2", "INTV", "CV", "VECTREX",
)

_ORDER_INDEX = {console: index for index, console in enumerate(CONSOLE_ORDER)}


def console_sort_key(console):
    """Where ``console`` sits in :data:`CONSOLE_ORDER`; unknown ids go last."""
    return _ORDER_INDEX.get(console, len(CONSOLE_ORDER))


def sort_consoles(consoles):
    """``consoles`` as a list in the canonical order (unknown ids last, as given)."""
    return sorted(consoles, key=console_sort_key)


SYSTEMS.sort(key=lambda system: console_sort_key(system["id"]))

SYSTEMS_BY_ID = {system["id"]: system for system in SYSTEMS}
SYSTEM_IDS = [system["id"] for system in SYSTEMS]

LEGACY_ID_MAP = {
    "NES": "FC",
    "SNES": "SFC",
    "GBA": "GBA",
}

#: Folder names other frontends and handhelds give each console (issue 1147):
#: EmulationStation/ES-DE, Batocera, RetroArch's playlist names, Onion and
#: muOS, plus the plain display names. Written already normalised (see
#: ``library_layout.normalize_folder_name``: casefolded, with spaces, dashes,
#: underscores, dots and apostrophes dropped), so ``Super Nintendo``,
#: ``super_nintendo`` and ``SUPERNINTENDO`` are one entry. These match folders
#: on disk only; ``resolve_system_id`` keeps reading id strings as it always
#: did. Names that mean several consoles (``nintendo``, ``sega``, ``atari``,
#: ``ngc``) are left out on purpose: a folder called that is assigned by hand.
FOLDER_ALIASES = {
    "A2600": ("atari2600", "2600", "a2600"),
    "A5200": ("atari5200", "5200", "a5200"),
    "A7800": ("atari7800", "7800", "a7800"),
    "LYNX": ("lynx", "atarilynx"),
    "CV": ("cv", "colecovision", "coleco"),
    "FDS": ("fds", "famicomdisksystem", "familycomputerdisksystem"),
    "FC": ("fc", "nes", "famicom", "nintendoentertainmentsystem", "familycomputer"),
    "GB": ("gb", "gameboy", "nintendogameboy"),
    "GBC": ("gbc", "gameboycolor", "nintendogameboycolor"),
    "GBA": ("gba", "gameboyadvance", "nintendogameboyadvance"),
    "GG": ("gg", "gamegear", "segagamegear"),
    "INTV": ("intv", "intellivision", "mattelintellivision"),
    "NGP": ("ngp", "ngpc", "neogeopocket", "neogeopocketcolor"),
    "N64": ("n64", "nintendo64"),
    "NDS": ("nds", "nintendods"),
    "N3DS": ("n3ds", "3ds", "nintendo3ds", "nintendo3dsfamily"),
    "GC": ("gc", "gamecube", "nintendogamecube"),
    "WII": ("wii", "nintendowii"),
    "POKEMINI": ("pokemini", "pokemonmini", "nintendopokemonmini"),
    "O2": ("o2", "odyssey2", "magnavoxodyssey2", "videopac", "philipsvideopac"),
    "SG1000": ("sg1000", "segasg1000"),
    "S32X": ("s32x", "32x", "sega32x"),
    "MCD": ("mcd", "segacd", "megacd", "segamegacd"),
    "MD": ("md", "genesis", "megadrive", "segagenesis", "segamegadrive"),
    "SMS": ("sms", "mastersystem", "segamastersystem"),
    "SATURN": ("saturn", "segasaturn"),
    "DC": ("dc", "dreamcast", "segadreamcast"),
    "PS": ("ps", "ps1", "psx", "psone", "playstation", "sonyplaystation"),
    "PS2": ("ps2", "playstation2", "sonyplaystation2"),
    "PSP": ("psp", "playstationportable", "sonyplaystationportable"),
    "SFC": ("sfc", "snes", "supernintendo", "supernes", "superfamicom", "nintendosnes", "snessfc"),
    "PCE": ("pce", "pcengine", "tg16", "turbografx", "turbografx16", "necpcengine"),
    "PCECD": ("pcecd", "pcenginecd", "tgcd", "turbografxcd", "turbografx16cd"),
    "VECTREX": ("vectrex", "gcevectrex"),
    "VB": ("vb", "virtualboy", "nintendovirtualboy"),
    "WS": ("ws", "wsc", "wonderswan", "wonderswancolor", "bandaiwonderswan"),
    "ARCADE": ("arcade", "fbneo", "finalburnneo", "fba", "finalburnalpha"),
}

ALIAS_TO_ID = {}
for system in SYSTEMS:
    ALIAS_TO_ID[system["id"].upper()] = system["id"]
    for alias in system.get("aliases", []):
        ALIAS_TO_ID[str(alias).upper()] = system["id"]


def resolve_system_id(value):
    if value is None:
        return None
    key = str(value).strip().upper()
    key = LEGACY_ID_MAP.get(key, key)
    return ALIAS_TO_ID.get(key, key)


def get_system(value):
    system_id = resolve_system_id(value)
    return SYSTEMS_BY_ID.get(system_id)


def get_system_display_name(value):
    system = get_system(value)
    if system:
        return system["display_name"]
    return str(value).upper()


def get_supported_extensions(value):
    system = get_system(value)
    if not system:
        return []
    return [ext.lower() for ext in system.get("extensions", [])]


def get_track_extensions(value):
    """The extensions of a console's disc track files, which a sheet names.

    A Dreamcast ``.gdi`` names ``.bin`` and ``.raw`` tracks that are not games
    on their own: they belong to the game but are neither listed nor saves.
    """
    system = get_system(value)
    if not system:
        return []
    return [ext.lower() for ext in system.get("track_extensions", [])]


def get_runtime_core_candidates(value):
    """Core filenames to try for ``value``, with the extension this platform uses.

    ``SYSTEMS`` above spells every candidate ``.so``. That stays the canonical
    form and the extension is corrected here, because this is the only reader of
    those lists -- rewriting them per platform would be the same information
    stored twice, and one of the copies would drift (issue #118).
    """
    system = get_system(value)
    if not system:
        return []
    return [normalize_core_filename(name) for name in system.get("runtime_core_candidates", [])]


#: Cores a console names that are never downloaded on the user's behalf: not at
#: first boot, not by the core repair, not by a launch that finds none. The user
#: fetches one on purpose from "Cores per Console" (issue 1142). FinalBurn Neo's
#: license is non-commercial, and OpenEmux does not redistribute it or fetch it
#: unasked. Spelled ``.so`` like the candidate lists, with the name a picker shows
#: before the core (and its ``.info``) is on disk.
OPT_IN_CORES = {"fbneo_libretro.so": "FinalBurn Neo"}


def is_opt_in_core(filename):
    """Whether ``filename`` (any platform's extension) is in :data:`OPT_IN_CORES`."""
    if not filename:
        return False
    return f"{core_stem(PurePath(str(filename)).name)}.so" in OPT_IN_CORES


def opt_in_core_name(filename):
    """The picker name of an opt-in core, or ``""`` for any other core."""
    if not is_opt_in_core(filename):
        return ""
    return OPT_IN_CORES[f"{core_stem(PurePath(str(filename)).name)}.so"]


def get_opt_in_core_candidates(value):
    """The opt-in cores ``value`` names, with this platform's extension."""
    return [name for name in get_runtime_core_candidates(value) if is_opt_in_core(name)]


def get_downloadable_core_candidates(value):
    """The candidates of ``value`` that may be downloaded unasked (no opt-in core)."""
    return [name for name in get_runtime_core_candidates(value) if not is_opt_in_core(name)]


def curated_core_filenames():
    """Every core some console names, once each, with this platform's extension.

    This is the set that makes every console playable, and so the set the first
    boot waits for: 36 cores out of the ~240 the buildbot lists. The rest only
    populate the core pickers, and they arrive after the window opens (issue
    #442). The opt-in cores are left out (:data:`OPT_IN_CORES`).
    """
    return sorted(
        {name for system_id in SYSTEM_IDS for name in get_downloadable_core_candidates(system_id)}
    )


def opt_in_core_filenames():
    """The opt-in cores, with this platform's extension."""
    return sorted(normalize_core_filename(name) for name in OPT_IN_CORES)


def get_thumbnail_system(value):
    system = get_system(value)
    if not system:
        return None
    return system.get("thumbnail_system")


def get_icon_name(value):
    system = get_system(value)
    if not system:
        return "applications-games-symbolic"
    return system.get("icon_name", "applications-games-symbolic")
