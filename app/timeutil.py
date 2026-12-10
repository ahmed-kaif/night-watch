"""Timestamp helpers shared by the Bank layer.

All timestamps in the spec are whole seconds with a +06:00 (Dhaka) offset:
``YYYY-MM-DDTHH:MM:SS+06:00``. The offset is always the same, so the Dhaka
clock hour and date can be read straight off the string.
"""

from datetime import date, datetime


def ts_sec(ts: str) -> int:
    """Seconds since the epoch for a spec timestamp."""
    return int(datetime.fromisoformat(ts).timestamp())


def dhaka_hour(ts: str) -> int:
    """Dhaka clock hour (0-23) of a spec timestamp."""
    return int(ts[11:13])


def dhaka_date(ts: str) -> str:
    """Dhaka calendar date (YYYY-MM-DD) of a spec timestamp."""
    return ts[:10]


def hour_key(ts: str) -> str:
    """Capacity bucket key, e.g. ``2026-12-10T23``."""
    return ts[:13]


def days_between(d1: str, d2: str) -> int:
    """Whole days from ``d1`` to ``d2``, both YYYY-MM-DD."""
    return (date.fromisoformat(d2) - date.fromisoformat(d1)).days
