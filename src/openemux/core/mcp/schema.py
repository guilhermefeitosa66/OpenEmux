"""Check a tool's arguments against its input schema (issue 1031).

The subset of JSON Schema the tool catalog uses, and nothing more: ``type``
(one or a list), ``enum``, ``properties``/``required``/``additionalProperties``
for objects, ``items``/``minItems``/``maxItems`` for arrays, ``minimum``/
``maximum`` for numbers and ``minLength``/``maxLength`` for strings. Pulling a
full validator in for that would be a new dependency every package format has
to ship (docs/PRODUCT.md, non-goals).

Arguments come from an agent and are untrusted text, exactly like what a user
types into a dialog: :func:`validate` is the first of two checks, the second
being whatever the core module already does with the value.
"""

_TYPES = {
    "object": dict,
    "array": list,
    "string": str,
    "boolean": bool,
    "null": type(None),
}


class SchemaError(ValueError):
    """An argument that does not fit the schema; the message says which."""


def _is_type(value, name):
    if name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if name == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    return isinstance(value, _TYPES[name])


def validate(schema, value, where="arguments"):
    """Raise :class:`SchemaError` unless ``value`` fits ``schema``."""
    expected = schema.get("type")
    if expected is not None:
        names = expected if isinstance(expected, list) else [expected]
        if not any(_is_type(value, name) for name in names):
            raise SchemaError(f"{where} must be {' or '.join(names)}")
    if "enum" in schema and value not in schema["enum"]:
        choices = ", ".join(str(choice) for choice in schema["enum"])
        raise SchemaError(f"{where} must be one of: {choices}")
    if isinstance(value, dict):
        _validate_object(schema, value, where)
    elif isinstance(value, list):
        _validate_array(schema, value, where)
    elif isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            raise SchemaError(f"{where} must not be empty")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            raise SchemaError(f"{where} is longer than {schema['maxLength']} characters")
    elif _is_type(value, "number"):
        if "minimum" in schema and value < schema["minimum"]:
            raise SchemaError(f"{where} must be at least {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            raise SchemaError(f"{where} must be at most {schema['maximum']}")


def _validate_object(schema, value, where):
    properties = schema.get("properties", {})
    for name in schema.get("required", []):
        if name not in value:
            raise SchemaError(f"{where}.{name} is required")
    for name, item in value.items():
        if name in properties:
            validate(properties[name], item, f"{where}.{name}")
            continue
        extra = schema.get("additionalProperties", True)
        if extra is False:
            raise SchemaError(f"{where}.{name} is not a known argument")
        if isinstance(extra, dict):
            validate(extra, item, f"{where}.{name}")


def _validate_array(schema, value, where):
    if len(value) < schema.get("minItems", 0):
        raise SchemaError(f"{where} needs at least {schema['minItems']} item(s)")
    if "maxItems" in schema and len(value) > schema["maxItems"]:
        raise SchemaError(f"{where} takes at most {schema['maxItems']} items")
    items = schema.get("items")
    if items is not None:
        for index, item in enumerate(value):
            validate(items, item, f"{where}[{index}]")
