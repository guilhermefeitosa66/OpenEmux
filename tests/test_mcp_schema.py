"""The JSON Schema subset tool arguments are checked against (issue 1031)."""

import unittest

from openemux.core.mcp.schema import SchemaError, validate


class SchemaTests(unittest.TestCase):
    def assertRefused(self, schema, value, text):
        with self.assertRaises(SchemaError) as caught:
            validate(schema, value)
        self.assertIn(text, str(caught.exception))

    def test_types(self):
        validate({"type": "integer"}, 3)
        validate({"type": "number"}, 2.5)
        validate({"type": ["string", "null"]}, None)
        validate({}, object())  # no type: anything
        self.assertRefused({"type": "integer"}, True, "must be integer")
        self.assertRefused({"type": "number"}, False, "must be number")
        self.assertRefused({"type": "integer"}, 1.5, "must be integer")
        self.assertRefused({"type": ["string", "null"]}, 3, "string or null")

    def test_enum(self):
        validate({"enum": ["a", "b"]}, "a")
        self.assertRefused({"enum": ["a", 1]}, "c", "one of: a, 1")

    def test_strings(self):
        validate({"type": "string", "minLength": 1, "maxLength": 3}, "abc")
        self.assertRefused({"type": "string", "minLength": 1}, "", "must not be empty")
        self.assertRefused({"type": "string", "maxLength": 2}, "abc", "longer than 2")

    def test_numbers(self):
        validate({"type": "integer", "minimum": 1, "maximum": 3}, 3)
        validate({"type": "integer"}, 99)
        self.assertRefused({"minimum": 1}, 0, "at least 1")
        self.assertRefused({"maximum": 1}, 2, "at most 1")

    def test_objects(self):
        schema = {
            "type": "object",
            "properties": {"a": {"type": "integer"}},
            "required": ["a"],
            "additionalProperties": False,
        }
        validate(schema, {"a": 1})
        self.assertRefused(schema, {}, "arguments.a is required")
        self.assertRefused(schema, {"a": "x"}, "arguments.a must be integer")
        self.assertRefused(schema, {"a": 1, "b": 2}, "arguments.b is not a known argument")
        # A schema for the extra keys, and the default that allows anything.
        typed = {"type": "object", "additionalProperties": {"type": "string"}}
        validate(typed, {"x": "y"})
        self.assertRefused(typed, {"x": 1}, "arguments.x must be string")
        validate({"type": "object"}, {"anything": [1]})

    def test_arrays(self):
        schema = {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 2}
        validate(schema, ["a"])
        validate({"type": "array"}, [1, "x"])
        self.assertRefused(schema, [], "at least 1 item")
        self.assertRefused(schema, ["a", "b", "c"], "at most 2 items")
        self.assertRefused(schema, ["a", 1], "arguments[1] must be string")

    def test_a_schema_error_is_a_value_error(self):
        self.assertTrue(issubclass(SchemaError, ValueError))


if __name__ == "__main__":
    unittest.main()
