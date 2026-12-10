"""Canonical JSON for duplicate-payload comparison.

Two events with the same `seq` are the same delivery if their canonical
forms match. `received_at` is excluded: it is network metadata (SPEC
open question 2). `json.dumps` keeps `1`, `1.0` and `true` distinct.
"""

import json


def canon(evt: dict) -> str:
    e = {k: v for k, v in evt.items() if k != "received_at"}
    return json.dumps(e, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
