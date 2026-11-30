"""Runtime checks for caller-supplied counts.

Callers outside this package (and JSON settings) can pass any object, so
these accept ``object`` and reject bool and float as well as wrong values.
"""


def is_positive_int(value: object) -> bool:
    """True for an int > 0 (bool excluded)."""
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def is_nonnegative_int(value: object) -> bool:
    """True for an int >= 0 (bool excluded)."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0
