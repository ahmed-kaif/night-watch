"""P2's features against the ground truth of Night 0 (SPEC.md section 11).

Night 0's seq 6 is a TRANSFER whose expected response carries four facts.
Three of them are ``f.*`` features, which is P2's; the fourth is a built-in
fact owned by P3 (``facts.py``) and is checked here only to pin the split.
"""

import json
import pathlib

from app.features import compute_feature

NIGHT0 = pathlib.Path(__file__).resolve().parents[1] / "problem_set" / "Night_Watch_Night_0.json"


def load_night0():
    night = json.loads(NIGHT0.read_text())
    return [d["event"] for d in night["deliveries"]]


def test_night0_feature_values():
    evts = load_night0()
    history, current = evts[:5], evts[5]

    assert current["seq"] == 6 and current["type"] == "TRANSFER"

    # The three f.* facts of the expected response.
    assert compute_feature("f.mins_since_sim_swap", current, history) == 15
    assert compute_feature("f.out_count_10m", current, history) == 0
    assert compute_feature("f.failed_logins_45m", current, history) == 2


def test_night0_built_in_facts_are_not_features():
    # counterparty.is_new is a built-in fact (P3's facts.py), not an f.* feature.
    # P2 must not answer it: the feature table has no entry for it.
    evts = load_night0()
    history, current = evts[:5], evts[5]
    assert "counterparty.is_new" not in __import__("app.features", fromlist=["F"]).F
    assert compute_feature("counterparty.is_new", current, history) is None


def test_night0_failed_logins_window_boundary():
    # seq 2 is at 22:40, seq 3 at 23:03, seq 6 at 23:20.
    # 45 minutes before 23:20 is 22:35, so both logins are inside the window.
    # The 23:03 login is 17 minutes before the transfer, so it is also inside
    # the 20 minute window; the 22:40 login is 40 minutes before, outside 30.
    evts = load_night0()
    history, current = evts[:5], evts[5]
    assert compute_feature("f.failed_logins_30m", current, history) == 1
    assert compute_feature("f.failed_logins_20m", current, history) == 1
    assert compute_feature("f.failed_logins_45m", current, history) == 2


def test_night0_sim_swap_minutes():
    # SIM_SWAP at 23:05, transfer at 23:20 -> 15 whole minutes.
    evts = load_night0()
    history, current = evts[:5], evts[5]
    swap = next(e for e in history if e["type"] == "SIM_SWAP")
    assert swap["ts"] == "2026-12-10T23:05:00+06:00"
    assert current["ts"] == "2026-12-10T23:20:00+06:00"
    assert compute_feature("f.mins_since_sim_swap", current, history) == 15
