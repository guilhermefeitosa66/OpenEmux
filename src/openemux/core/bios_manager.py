import logging
from pathlib import Path

from openemux.core import library_layout
from openemux.core.arcade import is_arcade
from openemux.core.bios_catalog import (
    bios_files_dir,
    get_console_bios_union,
    get_required_for_core,
    has_any_bios_requirement,
)
from openemux.core.systems import SYSTEM_IDS, get_system_display_name, resolve_system_id

logger = logging.getLogger(__name__)


def _entry_label(entry):
    if "file" in entry:
        return entry["file"]
    names = entry.get("any_of", [])
    if not names:
        return ""
    return " | ".join(names)


def _evaluate_entry(entry, bios_dir):
    bios_dir = Path(bios_dir)
    if "file" in entry:
        filename = entry["file"]
        exists = (bios_dir / filename).exists()
        return {
            "label": filename,
            "present": exists,
            "present_files": [filename] if exists else [],
            "missing_files": [] if exists else [filename],
            "kind": "file",
        }

    names = list(entry.get("any_of", []))
    present_files = [name for name in names if (bios_dir / name).exists()]
    return {
        "label": _entry_label(entry),
        "present": bool(present_files),
        "present_files": present_files,
        "missing_files": [name for name in names if name not in present_files],
        "kind": "any_of",
    }


def get_console_bios_dir(config_manager, console):
    """Where ``console``'s BIOS files go: its BIOS folder, or the subfolder of
    it its core reads (Flycast's ``dc/``, see ``bios_catalog.bios_files_dir``).
    """
    system_id = resolve_system_id(console)
    return bios_files_dir(Path(config_manager.get_console_bios_dir(system_id)), system_id)


def scan_console_bios_status(config_manager, console):
    system_id = resolve_system_id(console)
    # Only looked at, never created (issue 1147): a missing bios/ is "no
    # BIOS yet", and the folder is made when the first file is imported.
    bios_dir = get_console_bios_dir(config_manager, system_id)

    union = get_console_bios_union(system_id)
    required = [_evaluate_entry(entry, bios_dir) for entry in union.get("required", [])]
    optional = [_evaluate_entry(entry, bios_dir) for entry in union.get("optional", [])]
    if is_arcade(system_id):
        # FinalBurn Neo also finds a BIOS set next to the games, which is
        # where importing one puts it (issue 1142), in any of the console's
        # folders (issue 1147).
        games_dirs = library_layout.console_dirs(config_manager.get_roms_path(), system_id)
        for index, entry in enumerate(union.get("optional", [])):
            for games_dir in games_dirs:
                if optional[index]["present"]:
                    break
                beside_games = _evaluate_entry(entry, games_dir)
                if beside_games["present"]:
                    optional[index] = beside_games
    return {
        "console": system_id,
        "display_name": get_system_display_name(system_id),
        "bios_dir": bios_dir,
        "required": required,
        "optional": optional,
        "has_entries": bool(required or optional),
    }


def scan_all_bios_status(config_manager):
    result = {}
    for console in SYSTEM_IDS:
        if not has_any_bios_requirement(console):
            continue
        status = scan_console_bios_status(config_manager, console)
        if status["has_entries"]:
            result[status["console"]] = status
    return result


def find_missing_required_for_core(config_manager, console, core_filename, ensure_dir=None):
    """The required files ``core_filename`` lacks for ``console``, by label.

    Only looks: the BIOS folder is never created by a check, at start-up or
    before a launch (issue 1147). ``ensure_dir`` is accepted and ignored, for
    callers written when it could.
    """
    system_id = resolve_system_id(console)
    bios_dir = get_console_bios_dir(config_manager, system_id)
    missing = []
    for entry in get_required_for_core(system_id, core_filename):
        evaluated = _evaluate_entry(entry, bios_dir)
        if evaluated["present"]:
            continue
        missing.append(evaluated["label"])
    return missing
