"""
A JSON Schema check for model output, covering exactly the subset the four
scoring schemas in `prompts.py` use.

Anthropic enforces the schema server-side, so this exists for providers that
cannot — Ollama constrains generation to the schema but does not guarantee it,
and a 4B model is exactly the case where the guarantee matters. Keeping it to
the subset we actually write means no new dependency for a check we can read in
one sitting; swap in `jsonschema` here if the schemas ever outgrow it.

Supported: type (object/array/string/number/integer/boolean/null), properties,
required, additionalProperties: false, items, enum, minimum, maximum.
"""

from __future__ import annotations

from typing import Any

from app.services.prompts import JsonSchema

_TYPES: dict[str, type | tuple[type, ...]] = {
    "object": dict,
    "array": list,
    "string": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
    "null": type(None),
}


class SchemaError(ValueError):
    """One reason the payload does not match, phrased for the retry prompt."""


def _fail(path: str, message: str) -> None:
    raise SchemaError(f"{path or 'root'}: {message}")


def _check_type(value: Any, expected: str, path: str) -> None:
    python_type = _TYPES.get(expected)
    if python_type is None:  # a keyword we do not use; nothing to assert
        return
    # bool is an int subclass in Python; a boolean where a number belongs is a
    # different answer, not a rounding detail.
    if expected in ("integer", "number") and isinstance(value, bool):
        _fail(path, f"expected {expected}, got boolean")
    if not isinstance(value, python_type):
        _fail(path, f"expected {expected}, got {type(value).__name__}")


def validate(value: Any, schema: JsonSchema, path: str = "") -> None:
    """Raise SchemaError on the first mismatch, or return None."""
    expected = schema.get("type")
    if isinstance(expected, str):
        _check_type(value, expected, path)

    enum = schema.get("enum")
    if enum is not None and value not in enum:
        _fail(path, f"{value!r} is not one of {enum}")

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        minimum = schema.get("minimum")
        maximum = schema.get("maximum")
        if minimum is not None and value < minimum:
            _fail(path, f"{value} is below the minimum {minimum}")
        if maximum is not None and value > maximum:
            _fail(path, f"{value} is above the maximum {maximum}")

    if expected == "object" and isinstance(value, dict):
        properties: dict[str, JsonSchema] = schema.get("properties") or {}
        for key in schema.get("required") or []:
            if key not in value:
                _fail(path, f"missing required property {key!r}")
        if schema.get("additionalProperties") is False:
            extra = sorted(set(value) - set(properties))
            if extra:
                _fail(path, f"unexpected properties {extra}")
        for key, sub_schema in properties.items():
            if key in value:
                validate(value[key], sub_schema, f"{path}.{key}" if path else key)

    if expected == "array" and isinstance(value, list):
        items = schema.get("items")
        if isinstance(items, dict):
            for index, item in enumerate(value):
                validate(item, items, f"{path}[{index}]")
