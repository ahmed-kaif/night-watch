"""Shared JSON type helpers.

`bool` is a subclass of `int` in Python, so `isinstance(True, int)` is True.
Always use `is_int` (exact `type(x) is int`) for integer checks.
"""


def json_type(x) -> str:
    """JSON type name of a parsed JSON value."""
    if x is None:
        return "null"
    if type(x) is bool:
        return "boolean"
    if type(x) in (int, float):
        return "number"
    if type(x) is str:
        return "string"
    if type(x) is list:
        return "array"
    if type(x) is dict:
        return "object"
    return "other"


def is_int(x) -> bool:
    """True for a real JSON integer. Rejects True, 1.0 and "1"."""
    return type(x) is int


def is_str(x) -> bool:
    """True for a JSON string."""
    return type(x) is str


def is_bool(x) -> bool:
    """True for a JSON boolean. Rejects 0 and 1."""
    return type(x) is bool


def is_num(x) -> bool:
    """True for a JSON number that is not a boolean."""
    return type(x) in (int, float)
