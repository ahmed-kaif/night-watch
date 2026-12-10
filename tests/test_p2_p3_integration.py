"""P2 against P3's real modules (app/evaluator.py, app/facts.py).

The other P2 tests use a stub compiler and evaluator so the suite runs
without an LLM key. This file runs Night 0 through the real evaluator, so
the two layers are checked together. Only the compiler is stubbed, because
compiling the English rules needs an LLM key.
"""

import asyncio
import json
import pathlib

from app import night as night_mod
from app.evaluator import evaluate_ruleset
from app.night import create_night

NIGHT0 = pathlib.Path(__file__).resolve().parents[1] / "problem_set" / "Night_Watch_Night_0.json"

# The compiled rules of SPEC.md section 7, exactly. The R-2 ruleset is the
# live one at Night 0's seq 6.
R_2 = {
    "default": {"decision": "APPROVE", "reason": "NONE"},
    "rules": [
        {
            "id": "R-ATO-02", "priority": 10, "enabled": True,
            "when": {"all": [
                {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
                {"fact": "counterparty.is_new", "op": "eq", "value": True},
                {"any": [
                    {"fact": "event.amount", "op": "gte", "value": 50000},
                    {"fact": "f.out_count_10m", "op": "gte", "value": 1},
                ]},
            ]},
            "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER",
                     "freeze": True},
            "stop": True,
        },
        {
            "id": "R-ATO-03", "priority": 20, "enabled": True,
            "when": {"all": [
                {"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
                {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
            ]},
            "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER",
                     "freeze": False},
            "stop": False,
        },
    ],
}


def install(monkeypatch):
    """Stub only the compiler; use P3's real evaluator."""
    async def compile_ruleset(rules_json):
        return R_2 if rules_json.get("version") == "R-2" else None

    monkeypatch.setattr(night_mod, "compile_ruleset", compile_ruleset)
    monkeypatch.setattr(night_mod, "evaluate_ruleset", evaluate_ruleset)


def load():
    night = json.loads(NIGHT0.read_text())
    return [d["event"] for d in night["deliveries"]], night


def test_night0_with_the_real_evaluator(monkeypatch):
    install(monkeypatch)
    events, night = load()

    async def scenario():
        n, _ = await create_night(events[0])
        for evt in events[1:6]:        # seq 2..6
            status, body = await n.process(evt)
        return body

    body = asyncio.run(scenario())
    expected = night["deliveries"][5]["body"]

    for field in ("decision", "reason_codes", "matched_rules", "actions",
                  "balance_after", "facts"):
        assert body[field] == expected[field], field


def test_p2_features_reach_the_real_evaluator(monkeypatch):
    """The real evaluator must be able to read P2's features."""
    install(monkeypatch)
    events, night = load()

    async def scenario():
        n, _ = await create_night(events[0])
        for evt in events[1:6]:
            await n.process(evt)
        return n

    n = asyncio.run(scenario())
    assert n.accounts["A-113"].available == 65000
    assert n.holds[6].open is True
    assert n.holds[6].amount == 15000


def test_real_evaluator_multi_match_policy(monkeypatch):
    """P3's evaluator picks the most severe decision. P2 must carry it."""
    install(monkeypatch)
    two_rules = {
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {"id": "R-A", "priority": 10, "enabled": True,
             "when": {"fact": "event.amount", "op": "gte", "value": 1},
             "then": {"decision": "APPROVE", "reason": "NONE", "freeze": False},
             "stop": False},
            {"id": "R-B", "priority": 20, "enabled": True,
             "when": {"fact": "event.amount", "op": "gte", "value": 1},
             "then": {"decision": "DECLINE", "reason": "MULE_ACTIVITY",
                      "freeze": True},
             "stop": False},
        ],
    }

    async def compile_ruleset(rules_json):
        return two_rules

    monkeypatch.setattr(night_mod, "compile_ruleset", compile_ruleset)

    events = [{
        "session_id": "S-1", "seq": 1,
        "received_at": "2026-12-10T22:30:00+06:00",
        "ts": "2026-12-10T22:30:00+06:00", "type": "SESSION_START",
        "config": {
            "night_start": "2026-12-10T22:30:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 5, "gap_timeout_ms": 1500,
            "accounts": [{"account_id": "A-1", "customer_id": "C-1",
                          "balance": 100000}],
            "rules": {"version": "R-X",
                      "default": {"decision": "APPROVE", "reason": "NONE"},
                      "rules": []},
        },
    }]
    money = {
        "session_id": "S-1", "seq": 2,
        "received_at": "2026-12-10T23:00:00+06:00",
        "ts": "2026-12-10T23:00:00+06:00", "type": "TRANSFER",
        "customer": {"id": "C-1", "segment": "SALARIED", "age_band": "26-35",
                     "account_age_days": 100, "last_active_days": 1,
                     "avg_monthly_out": 30000, "home_geo": "Dhaka"},
        "account_id": "A-1", "amount": 500, "rail": "NPSB",
        "device_id": "D-1", "geo": "Dhaka",
        "counterparty": {"account_id": "X-1", "bank": "EBL", "name": "P",
                         "first_seen": None},
    }

    async def scenario():
        n, _ = await create_night(events[0])
        return await n.process(money)

    _, body = asyncio.run(scenario())
    assert body["decision"] == "DECLINE"
    assert body["matched_rules"] == ["R-A", "R-B"]
    assert body["reason_codes"] == ["MULE_ACTIVITY"]
    # The freeze came from the matched DECLINE rule.
    assert body["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]
