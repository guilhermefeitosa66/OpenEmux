"""The ``openemux://theme-format`` resource: every key an agent may set (issue 1031).

Generated from :data:`~openemux.core.custom_themes.THEME_KEYS`, the same
whitelist the editor and the file format use, so it never drifts from what
the app accepts. Background pictures are left out: an agent sets colors,
shapes and sizes; a picture is chosen in the theme editor.
"""

from openemux.core.custom_themes import KIND_CHOICE, KIND_COLOR, KIND_IMAGE, KIND_NUMBER, THEME_KEYS


def agent_keys():
    """The theme keys an agent may set: all but the background pictures'."""
    return tuple(
        spec for spec in THEME_KEYS
        if spec.kind != KIND_IMAGE and not spec.group.endswith("_image")
    )


def _describe(spec):
    if spec.kind == KIND_COLOR:
        return f"color `#rrggbb`; light base `{spec.light}`, dark base `{spec.dark}`"
    if spec.kind == KIND_NUMBER:
        if spec.fraction:
            return f"fraction {spec.minimum:g}-{spec.maximum:g} (0.35 = 35 %); default {spec.light:g}"
        return f"pixels {spec.minimum:g}-{spec.maximum:g}; default {spec.light:g}"
    if spec.kind == KIND_CHOICE:
        return "one of " + ", ".join(f"`{choice}`" for choice in spec.choices) + f"; default `{spec.light}`"
    return "a font family name; empty is the system font"


def theme_reference():
    lines = [
        "# OpenEmux theme settings",
        "",
        "A theme has a `base` (`light` or `dark`) and changes only the settings",
        "it names; the rest stay as the base draws them. Keep text readable:",
        "OpenEmux warns when text falls below 4.5:1 contrast on its surface.",
        "",
        "| key | section | value |",
        "|---|---|---|",
    ]
    for spec in agent_keys():
        lines.append(f"| `{spec.key}` | {spec.section} | {_describe(spec)} |")
    return "\n".join(lines) + "\n"
