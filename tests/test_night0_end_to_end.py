"""End-to-end: Night 0 through the whole P2 pipeline (SPEC.md section 11).

The compiled rules are the exact JSON of SPEC.md section 7, and the
evaluator follows the contract of docs/PLAN.md 5.3. This is the check that
the whole Bank layer produces Night 0's expected answer: HOLD, reason
ACCOUNT_TAKEOVER, rule R-ATO-03, balance 65000 and four facts.
"""

import asyncio
import json
import pathlib

from app.night import create_night
from app import night as night_mod

NIGHT0 = pathlib.Path(__file__).resolve().parents[1] / "problem_set" / "Night_Watch_Night_0.json"

# The compiled rules of SPEC.md section 7, exactly.
R_1 = {
    "default": {"decision": "APPROVE", "reason": "NONE"},
    "rules": [{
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
    }],
}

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
            "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER"},
            "stop": False,
        },
    ],
}


def json_type(x):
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


def get_fact(name, ctx):
    """The keyword lookup of docs/PLAN.md 5.4, built-ins included."""
    if name.startswith("event."):
        v = ctx.evt
        for part in name[len("event."):].split("."):
            if not isinstance(v, dict):
                return None
            v = v.get(part)
        return v
    if name.startswith("f."):
        return ctx.feature(name)
    # Built-in facts.
    evt = ctx.evt
    out = evt["type"] in ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")
    if name == "account.balance":
        return ctx.balance_before if out else None
    if name == "txn.hour":
        return int(evt["ts"][11:13]) if out else None
    if name == "txn.geo_is_home":
        if not out:
            return None
        geo = evt.get("geo")
        if not isinstance(geo, str):
            return None
        return geo == (evt.get("customer") or {}).get("home_geo")
    if name == "txn.amount_pct_of_monthly_avg":
        if not out:
            return None
        avg = (evt.get("customer") or {}).get("avg_monthly_out", 0)
        return evt["amount"] * 100 // max(1, avg)
    if evt["type"] == "TRANSFER":
        cp = evt.get("counterparty") or {}
        if name == "counterparty.is_new":
            return cp.get("first_seen") is None
        if name == "counterparty.first_seen_days":
            fs = cp.get("first_seen")
            if fs is None:
                return None
            from datetime import date
            return (date.fromisoformat(evt["ts"][:10])
                    - date.fromisoformat(fs)).days
        if name == "counterparty.confirmed_fraud":
            return cp.get("account_id") in ctx.confirmed_fraud
        if name == "counterparty.mins_since_beneficiary_add":
            best = None
            for e in ctx.history:
                if e.get("type") != "BENEFICIARY_ADD":
                    continue
                if (e.get("customer") or {}).get("id") != \
                        (evt.get("customer") or {}).get("id"):
                    continue
                if (e.get("beneficiary") or {}).get("account_id") != \
                        cp.get("account_id"):
                    continue
                best = e
            if best is None:
                return None
            from app.timeutil import ts_sec
            return (ts_sec(evt["ts"]) - ts_sec(best["ts"])) // 60
    return None


def eval_cond(c, ctx):
    if "all" in c:
        return all(eval_cond(x, ctx) for x in c["all"])
    if "any" in c:
        return any(eval_cond(x, ctx) for x in c["any"])
    if "not" in c:
        return not eval_cond(c["not"], ctx)
    v = get_fact(c["fact"], ctx)
    op, val = c["op"], c.get("value")
    if op == "is_missing":
        return v is None
    if v is None:
        return False
    if op in ("eq", "neq"):
        if json_type(v) != json_type(val):
            return False
        return (v == val) if op == "eq" else (v != val)
    if op in ("gt", "gte", "lt", "lte"):
        if json_type(v) != "number":
            return False
        return {"gt": v > val, "gte": v >= val,
                "lt": v < val, "lte": v <= val}[op]
    if op in ("in", "not_in"):
        match = any(json_type(el) == json_type(v) and el == v for el in val)
        return match if op == "in" else not match
    if op == "contains_any":
        if json_type(v) != "string":
            return False
        import unicodedata
        norm = lambda s: unicodedata.normalize("NFC", s).lower()
        return any(json_type(el) == "string" and norm(el) in norm(v)
                   for el in val)
    return False


def collect_facts(ruleset, ctx):
    """Every fact an enabled rule of the live ruleset reads."""
    names = []

    def walk(c):
        if not isinstance(c, dict):
            return
        if "fact" in c:
            names.append(c["fact"])
        for k in ("all", "any"):
            for x in c.get(k, []):
                walk(x)
        if "not" in c:
            walk(c["not"])

    for r in ruleset["rules"]:
        if r.get("enabled"):
            walk(r["when"])
    out = {}
    for n in names:
        if n.startswith("event."):
            continue
        out[n] = get_fact(n, ctx)
    return out


def evaluate_ruleset(ruleset, ctx):
    matched = []
    for r in ruleset["rules"]:
        if not r.get("enabled"):
            continue
        if eval_cond(r["when"], ctx):
            matched.append(r)
            if r.get("stop"):
                break
    facts = collect_facts(ruleset, ctx)
    if not matched:
        d = ruleset["default"]
        return {"decision": d["decision"], "reason_codes": [d["reason"]],
                "matched_rules": [], "freeze_requested": False,
                "facts": facts}
    order = {"DECLINE": 0, "HOLD": 1, "APPROVE": 2}
    best = min(matched, key=lambda r: order[r["then"]["decision"]])
    return {
        "decision": best["then"]["decision"],
        "reason_codes": [r["then"]["reason"] for r in matched],
        "matched_rules": [r["id"] for r in matched],
        "freeze_requested": any(r["then"]["decision"] == "DECLINE"
                                and r["then"].get("freeze") for r in matched),
        "facts": facts,
    }


def make_compile(monkeypatch):
    """Compile R-1 for SESSION_START and R-2 for the RULES_UPDATE."""
    async def compile_ruleset(rules_json):
        version = rules_json.get("version")
        if version == "R-1":
            return R_1
        if version == "R-2":
            return R_2
        return None
    monkeypatch.setattr(night_mod, "compile_ruleset", compile_ruleset)
    monkeypatch.setattr(night_mod, "evaluate_ruleset", evaluate_ruleset)


def load():
    night = json.loads(NIGHT0.read_text())
    return [d["event"] for d in night["deliveries"]]


def test_night0_end_to_end(monkeypatch):
    make_compile(monkeypatch)
    events = load()

    async def scenario():
        n, (status, body) = await create_night(events[0])
        assert status == 200
        assert body == {"decision": "ACK", "reason_codes": ["NONE"],
                        "matched_rules": [], "actions": []}
        results = [(status, body)]

        for evt in events[1:]:
            results.append(await n.process(evt))
        return results

    results = asyncio.run(scenario())

    # seq 2, 3, 4: plain ACKs
    for i in (1, 2, 3):
        status, body = results[i]
        assert status == 200
        assert body == {"decision": "ACK", "reason_codes": ["NONE"],
                        "matched_rules": [], "actions": []}

    # seq 5: RULES_UPDATE
    status, body = results[4]
    assert status == 200
    assert body["decision"] == "ACK"

    # seq 6: the graded money event
    status, body = results[5]
    assert status == 200
    assert body["decision"] == "HOLD"
    assert body["reason_codes"] == ["ACCOUNT_TAKEOVER"]
    assert body["matched_rules"] == ["R-ATO-03"]
    assert body["actions"] == []
    assert body["balance_after"] == 65000
    assert body["facts"] == {
        "f.mins_since_sim_swap": 15,
        "counterparty.is_new": True,
        "f.out_count_10m": 0,
        "f.failed_logins_45m": 2,
    }

    # seq 7: SESSION_END
    status, body = results[6]
    assert status == 200
    assert body["decision"] == "ACK"


def test_night0_expected_body_matches_the_fixture(monkeypatch):
    """Compare against the fixture's own expected body, field by field."""
    make_compile(monkeypatch)
    night = json.loads(NIGHT0.read_text())
    events = [d["event"] for d in night["deliveries"]]
    expected = night["deliveries"][5]["body"]

    async def scenario():
        n, _ = await create_night(events[0])
        for evt in events[1:6]:        # seq 2..6, stop before SESSION_END
            status, body = await n.process(evt)
        return body

    body = asyncio.run(scenario())

    for field in ("decision", "reason_codes", "matched_rules", "actions",
                  "balance_after", "facts"):
        assert body[field] == expected[field], field


def test_night0_hold_lowers_the_available_balance(monkeypatch):
    make_compile(monkeypatch)
    events = load()

    async def scenario():
        n, _ = await create_night(events[0])
        for evt in events[1:]:
            await n.process(evt)
        return n

    n = asyncio.run(scenario())
    # 80000 - the reserved 15000
    assert n.accounts["A-113"].available == 65000
    assert n.holds[6].open is True
    assert n.holds[6].amount == 15000
