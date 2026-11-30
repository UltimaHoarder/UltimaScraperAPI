"""Type guards for decoded JSON, whose shape is only known at runtime.

``isinstance(value, dict)`` narrows an ``Any`` to ``dict[Unknown, Unknown]``;
these guards narrow to the JSON shapes instead: objects have string keys and
arbitrary values, arrays hold arbitrary values.
"""

from typing import Any, TypeIs


def is_json_object(value: object) -> TypeIs[dict[str, Any]]:
    """True when ``value`` is a decoded JSON object."""
    return isinstance(value, dict)


def is_json_array(value: object) -> TypeIs[list[Any]]:
    """True when ``value`` is a decoded JSON array."""
    return isinstance(value, list)


def json_object(value: object) -> dict[str, Any]:
    """``value`` when it is a JSON object, else an empty object."""
    return value if is_json_object(value) else {}


def json_array(value: object) -> list[Any]:
    """``value`` when it is a JSON array, else an empty array."""
    return value if is_json_array(value) else []
