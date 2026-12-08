"""The tools, resources and prompts offered to AI agents (issue 1031)."""

import json
import re
import unittest
from pathlib import Path

from openemux.core.mcp import catalog
from openemux.core.mcp.catalog import PROMPTS, RESOURCES, TOOLS, TOOLS_BY_NAME, Tool
from openemux.core.mcp.theme_reference import agent_keys, theme_reference
from openemux.core.custom_themes import KIND_IMAGE, THEME_KEYS
from openemux.i18n.locales.en import TRANSLATIONS

DOCS = Path(__file__).resolve().parents[1] / "docs" / "MCP.md"


class ToolTests(unittest.TestCase):
    def test_table_widths_are_bounded_known_columns(self):
        from openemux.core.mcp.schema import SchemaError, validate

        schema = TOOLS_BY_NAME["set_table_columns"].input_schema()
        validate(schema, {"widths": {"title": 300, "developer": None}, "art": "none"})
        for bad in ({"widths": {"bogus": 100}}, {"widths": {"title": 10}}, {"widths": {"title": 9999}},
                    {"widths": {"title": "wide"}}, {"art": "poster"}):
            with self.subTest(bad=bad), self.assertRaises(SchemaError):
                validate(schema, bad)

    def test_the_play_status_takes_its_ids_only(self):
        # Issue 1171: an id or "" (cleared), never a label.
        from openemux.core.mcp.schema import SchemaError, validate

        schema = TOOLS_BY_NAME["set_metadata"].input_schema()
        validate(schema, {"games": ["x"], "fields": {"status": "beaten"}})
        validate(schema, {"games": ["x"], "fields": {"status": ""}})
        with self.assertRaises(SchemaError):
            validate(schema, {"games": ["x"], "fields": {"status": "Beaten"}})

    def test_names_are_unique_and_snake_case(self):
        names = [tool.name for tool in TOOLS]
        self.assertEqual(len(names), len(set(names)))
        for name in names:
            self.assertRegex(name, r"^[a-z][a-z_]*$")
        self.assertEqual(set(TOOLS_BY_NAME), set(names))

    def test_every_listing_is_json(self):
        listing = [tool.describe() for tool in TOOLS]
        json.dumps(listing)
        for entry in listing:
            self.assertEqual(entry["inputSchema"]["type"], "object")
            self.assertFalse(entry["inputSchema"]["additionalProperties"])

    def test_a_change_names_its_area_and_its_toast_exists(self):
        for tool in TOOLS:
            if tool.read_only:
                continue
            with self.subTest(tool=tool.name):
                self.assertIn(tool.area, catalog.AREAS)
                self.assertIn(f"agents.toast.{tool.area}", TRANSLATIONS)

    def test_annotations(self):
        reading = TOOLS_BY_NAME["get_status"].describe()["annotations"]
        self.assertTrue(reading["readOnlyHint"])
        self.assertNotIn("destructiveHint", reading)
        deleting = TOOLS_BY_NAME["delete_game"].describe()["annotations"]
        self.assertFalse(deleting["readOnlyHint"])
        self.assertTrue(deleting["destructiveHint"])
        self.assertTrue(TOOLS_BY_NAME["sync_artwork"].describe()["annotations"]["openWorldHint"])

    def test_a_destructive_tool_requires_confirm(self):
        for tool in TOOLS:
            schema = tool.input_schema()
            with self.subTest(tool=tool.name):
                if tool.destructive:
                    self.assertIn("confirm", schema["required"])
                    self.assertEqual(schema["properties"]["confirm"]["type"], "boolean")
                else:
                    self.assertNotIn("confirm", schema["properties"])

    def test_a_tool_with_nothing_required_says_so_by_omission(self):
        schema = Tool("x", "X", "x").input_schema()
        self.assertNotIn("required", schema)

    def test_no_tool_reaches_a_credential(self):
        text = json.dumps([tool.describe() for tool in TOOLS]).lower()
        for word in ("password", "screenscraper_user", "retroachievements", "token"):
            self.assertNotIn(word, text)


class ResourceAndPromptTests(unittest.TestCase):
    def test_resources(self):
        uris = [resource.uri for resource in RESOURCES]
        self.assertIn("openemux://theme-format", uris)
        for resource in RESOURCES:
            self.assertEqual(resource.describe()["uri"], resource.uri)
        self.assertEqual(catalog.RESOURCES_BY_URI["openemux://theme-format"].mime_type, "text/markdown")

    def test_a_prompt_renders_its_argument(self):
        prompt = catalog.PROMPTS_BY_NAME["design_theme"]
        self.assertEqual(prompt.describe()["arguments"][0]["name"], "description")
        rendered = prompt.render({"description": " dark purple "})
        self.assertIn("dark purple.", rendered["messages"][0]["content"]["text"])

    def test_a_prompt_without_its_required_argument_is_refused(self):
        for prompt in PROMPTS:
            with self.subTest(prompt=prompt.name):
                with self.assertRaises(ValueError):
                    prompt.render({})


class ThemeReferenceTests(unittest.TestCase):
    def test_no_background_picture_is_offered(self):
        keys = agent_keys()
        self.assertTrue(keys)
        self.assertLess(len(keys), len(THEME_KEYS))
        for spec in keys:
            self.assertNotEqual(spec.kind, KIND_IMAGE)
            self.assertFalse(spec.group.endswith("_image"))

    def test_every_offered_key_is_described(self):
        text = theme_reference()
        for spec in agent_keys():
            self.assertIn(f"`{spec.key}`", text)
        # One line of each kind: color, fraction, pixels, choice, font.
        for phrase in ("color `#rrggbb`", "fraction", "pixels", "one of", "font family"):
            self.assertIn(phrase, text)


class DocsTests(unittest.TestCase):
    """docs/MCP.md lists exactly the tools the catalog has."""

    def setUp(self):
        self.text = DOCS.read_text(encoding="utf-8")

    def test_every_tool_is_documented_and_nothing_else(self):
        table = re.findall(r"^\| `([a-z_]+)` \|", self.text, re.M)
        self.assertEqual(table, [tool.name for tool in TOOLS])

    def test_destructive_tools_are_marked(self):
        for tool in TOOLS:
            row = re.search(rf"^\| `{tool.name}` \|.*$", self.text, re.M).group(0)
            with self.subTest(tool=tool.name):
                self.assertEqual("asks first" in row, tool.destructive)

    def test_the_not_offered_list_is_there(self):
        block = self.text.split("<!-- not-offered:start -->", 1)[1].split("<!-- not-offered:end -->", 1)[0]
        for word in ("Passwords", "Share nearby", "ROMs or BIOS"):
            self.assertIn(word, block)


if __name__ == "__main__":
    unittest.main()
