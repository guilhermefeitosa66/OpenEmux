from copy import deepcopy

from openemux.core.arcade import BIOS_SETS
from openemux.core.platform import normalize_core_filename
from openemux.core.systems import get_runtime_core_candidates, resolve_system_id

# Requirement entries:
# - {"file": "<filename>", "cores": ["core_libretro.so", ...]?}
# - {"any_of": ["file1", "file2"], "cores": [...]} (satisfied if any file exists)
# - "in_system_dir": False on either, for a file the core does not look for at
#   the top of RetroArch's system folder (see core_reads_bios_folder).
# - {"any_in_folder": "<check>", "folder": "<system_subdir>", "shown": [...]}
#   (issue 1415): a core that boots any BIOS of the folder whatever its name
#   (pcsx2 and pcsx2/bios). Satisfied by any file there that passes the named
#   check (``bios_folder.CHECKS``); "shown" are names only, the ones the
#   screens suggest, never what presence, import or Share nearby go by. Its
#   console's "system_subdir" is that folder.
#
# An entry with no "cores" counts for every core of the console, and any entry,
# optional ones included, makes the launcher point the core's system folder at
# the console's BIOS folder (issue 1156). On a console with no required file,
# name the cores of every optional one: an entry for all of them would move the
# system folder of cores that keep data of their own there (Dolphin's Sys).
#
# A console may also name a "system_subdir": the folder, inside RetroArch's
# system directory, where its core looks for the files. Its BIOS files then
# live in that subfolder of the console's BIOS folder (see bios_files_dir). The
# launcher points the system directory at the BIOS folder by the rule above, so
# the core finds them there and keeps its own files beside them.
#: Where pcsx2 reads a BIOS, in RetroArch's system directory (issue 1415).
PS2_BIOS_FOLDER = "pcsx2/bios"

#: The names the screens suggest for a PS2 BIOS, the same as the Android app's
#: (issue 1414): the last revision of each region's dump as libretro-database's
#: System.dat names them (Americas, Europe, Japan, Asia). Names only.
PS2_BIOS_NAMES = (
    "ps2-0230a-20080220.bin",
    "ps2-0230e-20080220.bin",
    "ps2-0230j-20080220.bin",
    "ps2-0230h-20080220.bin",
)

CONSOLE_BIOS_REQUIREMENTS = {
    # The BIOS sets FinalBurn Neo marks as such (issue 1142), every one
    # optional: each is needed by some games only (neogeo.zip by 256 of them).
    # FinalBurn Neo also finds them next to the games, its own default.
    "ARCADE": {
        "required": [],
        # Named for FinalBurn Neo: an entry for every core would move the
        # system folder of any other arcade core (issue 1156).
        "optional": [{"file": f"{name}.zip", "cores": ["fbneo_libretro.so"]} for name in sorted(BIOS_SETS)],
    },
    "A5200": {
        "required": [
            {"file": "5200.rom"},
        ],
        "optional": [
            {"file": "ATARIXL.ROM"},
            {"file": "ATARIBAS.ROM"},
            {"file": "ATARIOSA.ROM"},
            {"file": "ATARIOSB.ROM"},
        ],
    },
    "LYNX": {
        "required": [
            {"file": "lynxboot.img"},
        ],
        "optional": [],
    },
    "FDS": {
        "required": [
            {"file": "disksys.rom", "cores": ["nestopia_libretro.so", "fceumm_libretro.so"]},
        ],
        "optional": [
            {"file": "gamegenie.nes", "cores": ["fceumm_libretro.so"]},
        ],
    },
    "GG": {
        "required": [],
        "optional": [
            {"file": "bios.gg", "cores": ["gearsystem_libretro.so"]},
        ],
    },
    "INTV": {
        "required": [
            {"file": "exec.bin"},
            {"file": "grom.bin"},
        ],
        "optional": [],
    },
    "MCD": {
        "required": [
            {
                "any_of": ["bios_CD_U.bin", "bios_CD_E.bin", "bios_CD_J.bin"],
                "cores": ["genesis_plus_gx_libretro.so", "picodrive_libretro.so"],
            },
        ],
        "optional": [
            {"file": "bios_MD.bin", "cores": ["genesis_plus_gx_libretro.so"]},
        ],
    },
    # melonDS writes its firmware settings back into firmware.bin and keeps a
    # firmware.bin.bak beside it: the imported dump changes once it is used.
    "NDS": {
        "required": [],
        "optional": [
            {"file": "bios7.bin", "cores": ["desmume_libretro.so", "melonds_libretro.so"]},
            {"file": "bios9.bin", "cores": ["desmume_libretro.so", "melonds_libretro.so"]},
            {"file": "firmware.bin", "cores": ["desmume_libretro.so", "melonds_libretro.so"]},
            {"file": "dsi_bios7.bin", "cores": ["melonds_libretro.so"]},
            {"file": "dsi_bios9.bin", "cores": ["melonds_libretro.so"]},
            {"file": "dsi_firmware.bin", "cores": ["melonds_libretro.so"]},
            {"file": "dsi_nand.bin", "cores": ["melonds_libretro.so"]},
        ],
    },
    "O2": {
        "required": [
            {"file": "o2rom.bin"},
        ],
        "optional": [
            {"file": "c52.bin"},
            {"file": "g7400.bin"},
            {"file": "jopac.bin"},
        ],
    },
    "PCECD": {
        "required": [
            {
                "any_of": ["syscard3.pce", "syscard2.pce", "syscard1.pce", "gexpress.pce"],
                "cores": ["mednafen_pce_fast_libretro.so", "mednafen_supergrafx_libretro.so"],
            }
        ],
        "optional": [],
    },
    "PS": {
        "required": [
            {
                "any_of": [
                    "scph5500.bin",
                    "scph5501.bin",
                    "scph5502.bin",
                    "PSXONPSP660.bin",
                    "ps1_rom.bin",
                    "scph101.bin",
                    "scph7001.bin",
                    "scph1001.bin",
                ],
                "cores": ["mednafen_psx_libretro.so", "pcsx_rearmed_libretro.so"],
            }
        ],
        "optional": [],
    },
    # LRPS2 (issue 1415) lists every file in <system>/pcsx2/bios/ and boots
    # the one that is a BIOS, under any name. It keeps its shader cache and the
    # HDD image in other folders of <system>/pcsx2/.
    "PS2": {
        "system_subdir": PS2_BIOS_FOLDER,
        "required": [
            {"any_in_folder": "ps2", "folder": PS2_BIOS_FOLDER, "shown": list(PS2_BIOS_NAMES)},
        ],
        "optional": [],
    },
    "SATURN": {
        "required": [
            {
                "any_of": ["sega_101.bin", "mpr-17933.bin"],
                "cores": ["mednafen_saturn_libretro.so"],
            },
            {
                "any_of": ["saturn_bios.bin", "sega_101.bin", "mpr-17933.bin"],
                "cores": ["kronos_libretro.so"],
            },
        ],
        "optional": [
            {"file": "mpr-18811-mx.ic1", "cores": ["mednafen_saturn_libretro.so", "kronos_libretro.so"]},
            {"file": "mpr-19367-mx.ic1", "cores": ["mednafen_saturn_libretro.so", "kronos_libretro.so"]},
        ],
    },
    "SMS": {
        "required": [],
        "optional": [
            {"file": "bios.sms", "cores": ["gearsystem_libretro.so"]},
        ],
    },
    # PokeMini boots with a free BIOS of its own and reads the real one,
    # bios.min, from the top of the system folder when it is there (issue 1513).
    "POKEMINI": {
        "required": [],
        "optional": [
            {"file": "bios.min", "cores": ["pokemini_libretro.so"]},
        ],
    },
    "GC": {
        "required": [],
        "optional": [
            # Dolphin never reads IPL.bin from the top of the system folder: it
            # looks in <save dir>/User/GC/<region>/ and then in
            # <system dir>/dolphin-emu/Sys/GC/<region>/, so pointing it at this
            # console's BIOS folder would not reach the file (issue 1156).
            # The launch copies it there instead (gc_ipl, issue 1163).
            {"file": "IPL.bin", "cores": ["dolphin_libretro.so"], "in_system_dir": False},
        ],
    },
    # Flycast boots without a BIOS (its own HLE BIOS) and reads a real one
    # from <system>/dc/. It writes the memory cards (vmu_save_A1.bin ...) and
    # the console's clock and settings (dc_nvmem.bin) beside it.
    "DC": {
        "system_subdir": "dc",
        "required": [],
        "optional": [
            {"file": "dc_boot.bin", "cores": ["flycast_libretro.so"]},
        ],
    },
}


def is_folder_entry(entry):
    """Whether ``entry`` takes any file of a folder (``any_in_folder``)."""
    return "any_in_folder" in entry


def folder_entry(console):
    """``console``'s ``any_in_folder`` entry, or ``None`` (issue 1415)."""
    data = CONSOLE_BIOS_REQUIREMENTS.get(resolve_system_id(console), {})
    for entry in data.get("required", []) + data.get("optional", []):
        if is_folder_entry(entry):
            return deepcopy(entry)
    return None


def _entry_key(entry):
    if is_folder_entry(entry):
        return f"folder::{entry['folder']}::cores::{','.join(sorted(entry.get('cores', [])))}"
    if "file" in entry:
        return f"file::{entry['file']}::cores::{','.join(sorted(entry.get('cores', [])))}"
    names = sorted(entry.get("any_of", []))
    return f"any::{','.join(names)}::cores::{','.join(sorted(entry.get('cores', [])))}"


def _core_matches_entry(entry, core_filename):
    cores = entry.get("cores", [])
    if not cores:
        return True
    # The catalog above spells every core ".so". Normalize both sides so the
    # same entries match a ".dll" on Windows, instead of duplicating ~20 core
    # lists per platform (issue #118).
    normalized = normalize_core_filename(core_filename)
    return normalized in {normalize_core_filename(core) for core in cores}


def get_console_bios_requirements(console):
    system_id = resolve_system_id(console)
    raw = CONSOLE_BIOS_REQUIREMENTS.get(system_id)
    if not raw:
        return {"required": [], "optional": []}
    return {
        "required": deepcopy(raw.get("required", [])),
        "optional": deepcopy(raw.get("optional", [])),
    }


def get_console_bios_union(console):
    system_id = resolve_system_id(console)
    requirements = get_console_bios_requirements(system_id)
    seen_required = set()
    seen_optional = set()
    required = []
    optional = []

    for entry in requirements.get("required", []):
        key = _entry_key(entry)
        if key in seen_required:
            continue
        seen_required.add(key)
        required.append(deepcopy(entry))

    for entry in requirements.get("optional", []):
        key = _entry_key(entry)
        if key in seen_optional:
            continue
        seen_optional.add(key)
        optional.append(deepcopy(entry))

    return {"required": required, "optional": optional}


def get_required_for_core(console, core_filename):
    system_id = resolve_system_id(console)
    requirements = get_console_bios_requirements(system_id)
    return [entry for entry in requirements.get("required", []) if _core_matches_entry(entry, core_filename)]


def get_optional_for_core(console, core_filename):
    system_id = resolve_system_id(console)
    requirements = get_console_bios_requirements(system_id)
    return [entry for entry in requirements.get("optional", []) if _core_matches_entry(entry, core_filename)]


def core_reads_bios_folder(console, core_filename):
    """Whether the core looks for any of the console's BIOS files, required or
    optional, at the top of RetroArch's system folder (issue 1156).

    Optional files count too: a core that runs without them still uses them
    when they are there (DS firmware, the Master System boot screen).
    """
    entries = get_required_for_core(console, core_filename) + get_optional_for_core(console, core_filename)
    return any(entry.get("in_system_dir", True) for entry in entries)


def consoles_with_bios_entries():
    result = []
    for system_id in CONSOLE_BIOS_REQUIREMENTS:
        data = CONSOLE_BIOS_REQUIREMENTS.get(system_id, {})
        if data.get("required") or data.get("optional"):
            result.append(system_id)
    return sorted(result)


def has_any_bios_requirement(console):
    system_id = resolve_system_id(console)
    data = CONSOLE_BIOS_REQUIREMENTS.get(system_id, {})
    return bool(data.get("required") or data.get("optional"))


def bios_system_subdir(console):
    """The subfolder of the system directory ``console``'s core reads, or ``""``."""
    data = CONSOLE_BIOS_REQUIREMENTS.get(resolve_system_id(console), {})
    return data.get("system_subdir", "")


def bios_files_dir(bios_dir, console):
    """Where ``console``'s BIOS files go inside its BIOS folder ``bios_dir``."""
    subdir = bios_system_subdir(console)
    return bios_dir / subdir if subdir else bios_dir


def get_console_candidate_cores(console):
    return get_runtime_core_candidates(console)
