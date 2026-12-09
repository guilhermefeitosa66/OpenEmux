"""Made-up RetroArch and ES-DE setups for the import tests (issue 1173).

Never the user's real setup: everything is written into a temporary folder,
in the formats RetroArch 1.22.2 and ES-DE 3.x write.
"""

import json
from pathlib import Path


def write(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def runtime_log(path, runtime="1:02:03", last_played="2024-05-06 07:08:09", play_count=None):
    data = {"version": "1.0", "runtime": runtime, "last_played": last_played}
    if play_count is not None:
        data["play_count"] = str(play_count)
        data["state_slot"] = "0"
    return write(path, json.dumps(data, indent=2))


def playlist(path, items, db_name=None):
    entries = []
    for item in items:
        if isinstance(item, str):
            item = {"path": item}
        entries.append(
            {
                "path": item["path"],
                "label": Path(item["path"]).stem,
                "core_path": "DETECT",
                "core_name": "DETECT",
                "crc32": item.get("crc32", "DETECT"),
                "db_name": item.get("db_name", db_name or Path(path).name),
            }
        )
    return write(path, json.dumps({"version": "1.5", "items": entries}, indent=2))


def gamelist(path, games):
    """``games`` are dicts of ES-DE tags; ``path`` is required."""
    body = []
    for game in games:
        tags = "".join(f"<{tag}>{value}</{tag}>" for tag, value in game.items())
        body.append(f"  <game>{tags}</game>")
    return write(
        path,
        '<?xml version="1.0"?>\n<alternativeEmulator><label></label></alternativeEmulator>\n'
        "<gameList>\n" + "\n".join(body) + "\n  <folder><path>./sub</path></folder>\n</gameList>\n",
    )


def es_settings(path, **values):
    lines = ['<?xml version="1.0"?>']
    lines += [f'<string name="{name}" value="{value}" />' for name, value in values.items()]
    lines.append('<bool name="ShowHelpPrompts" value="true" />')
    return write(path, "\n".join(lines) + "\n")


PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
