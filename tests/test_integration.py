"""End-to-end checks over HTTP, mirroring the integration checklist in
docs/PLAN.md §6.

The rule compiler needs an LLM, so the compiled Night 0 rulesets are
substituted for the real ones (the same trick tests/test_night0_end_to_end.py
uses). The edge itself is what these tests are about.
"""

import asyncio
import json
import uuid

import pytest
from fastapi.testclient import TestClient

from app import night as night_mod
from app import sequencer
from app.main import app

client = TestClient(app)

BASE_TS = "2026-12-10T22:30:00+06:00"

CUSTOMER = {
    "id": "C-1",
    "segment": "SALARIED",
    "age_band": "26-35",
    "account_age_days": 100,
    "last_active_days": 1,
    "avg_monthly_out": 5000,
    "home_geo": "Rajshahi",
}


def _sid() -> str:
    return "S-" + uuid.uuid4().hex[:12]


def _start(session_id=None, seq=1, gap_ms=1500, accounts=None):
    return {
        "session_id": session_id or _sid(),
        "seq": seq,
        "type": "SESSION_START",
        "ts": BASE_TS,
        "received_at": BASE_TS,
        "config": {
            "night_start": BASE_TS,
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 5,
            "gap_timeout_ms": gap_ms,
            "accounts": accounts
            if accounts is not None
            else [{"account_id": "A-1", "customer_id": "C-1", "balance": 1000}],
            "rules": {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []},
        },
    }


def _login(session_id, seq, ts):
    return {
        "session_id": session_id,
        "seq": seq,
        "type": "LOGIN",
        "ts": ts,
        "received_at": ts,
        "customer": CUSTOMER,
        "device_id": "D-1",
        "geo": "Dhaka",
        "success": False,
    }


def _transfer(session_id, seq, ts, **kw):
    e = _login(session_id, seq, ts)
    e["type"] = "TRANSFER"
    e.pop("success")
    e.update(
        {
            "account_id": "A-1",
            "amount": 100,
            "rail": "NPSB",
            "device_id": "D-1",
            "geo": "Dhaka",
            "counterparty": {"account_id": "X-1", "bank": "B", "name": "N", "first_seen": None},
        }
    )
    e.update(kw)
    return e


def post(evt):
    return client.post("/decide", content=json.dumps(evt), headers={"content-type": "application/json"})


@pytest.fixture(autouse=True)
def _clean():
    sequencer.sessions.clear()
    yield
    sequencer.sessions.clear()


@pytest.fixture
def compiled_night0(monkeypatch):
    """Serve the pre-compiled Night 0 rulesets instead of calling an LLM."""
    from tests.test_night0_end_to_end import R_1, R_2, evaluate_ruleset

    async def compile_ruleset(rules_json):
        version = rules_json.get("version")
        if version == "R-1":
            return R_1
        if version == "R-2":
            return R_2
        return None

    monkeypatch.setattr(night_mod, "compile_ruleset", compile_ruleset)
    monkeypatch.setattr(night_mod, "evaluate_ruleset", evaluate_ruleset)


# --- checklist 1: night 0 replays -------------------------------------------


def test_night0_replay_end_to_end(compiled_night0):
    """Every delivery of night 0 is answered 200 with the expected shape.

    Only the fields the edge layer owns are checked here. `decision`,
    `reason_codes`, `matched_rules`, `balance_after` and `facts` come from
    the decision pipeline and the rule engine (P2/P3), so they are asserted
    by their own owners.
    """
    with open("tests/nights/night0.json") as f:
        night = json.load(f)

    pipeline_fields = ("decision", "reason_codes", "matched_rules", "balance_after", "facts", "explanation")
    for d in night["deliveries"]:
        r = post(d["event"])
        assert r.status_code == d["status"], f"seq={d['event']['seq']}: {r.text}"
        body = r.json()
        expected = d["body"]
        for key, value in expected.items():
            if key in pipeline_fields:
                continue
            assert body.get(key) == value, f"seq={d['event']['seq']} {key}"


def test_night0_non_money_events_ack_exactly(compiled_night0):
    """Every non-money event answers with exactly the plain ACK body."""
    with open("tests/nights/night0.json") as f:
        night = json.load(f)

    plain_ack = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}
    money = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY", "SALARY_CREDIT", "REMITTANCE_IN"}
    for d in night["deliveries"]:
        if d["event"]["type"] in money:
            continue
        r = post(d["event"])
        assert r.json() == plain_ack, f"seq={d['event']['seq']}"


def test_night0_out_of_order_wave_is_ordered():
    """seq 4 sent before seq 3 is processed after seq 3.

    Driven through the sequencer directly so both events are in flight at
    the same time on one event loop.
    """
    with open("tests/nights/night0.json") as f:
        night = json.load(f)

    by_seq = {d["event"]["seq"]: d["event"] for d in night["deliveries"]}

    async def run():
        await sequencer.submit(by_seq[1])
        await sequencer.submit(by_seq[2])
        task4 = asyncio.create_task(sequencer.submit(by_seq[4]))
        await asyncio.sleep(0.05)
        assert not task4.done(), "seq 4 must wait for the missing seq 3"
        await sequencer.submit(by_seq[3])
        return await task4

    status, _ = asyncio.run(run())
    assert status == 200
    history = [e["seq"] for e in sequencer.sessions["S-014"].night.history]
    assert history == [1, 2, 3, 4]


# --- checklist 2 and 3: duplicates ------------------------------------------


def test_duplicate_returns_identical_response():
    sid = _sid()
    post(_start(sid))
    evt = _login(sid, 2, "2026-12-10T22:32:00+06:00")
    first = post(evt)
    second = post(evt)
    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()


def test_same_seq_different_payload_is_409():
    sid = _sid()
    post(_start(sid))
    post(_login(sid, 2, "2026-12-10T22:32:00+06:00"))
    r = post(_login(sid, 2, "2026-12-10T22:33:00+06:00"))
    assert r.status_code == 409
    assert r.json() == {"error": "PAYLOAD_MISMATCH"}


# --- checklist 4: gaps -------------------------------------------------------


def test_gap_is_filled_in_order():
    """seq 3 arrives first and waits; seq 2 fills the hole and both complete."""
    sid = _sid()

    async def run():
        await sequencer.submit(_start(sid))
        task3 = asyncio.create_task(sequencer.submit(_login(sid, 3, "2026-12-10T22:33:00+06:00")))
        await asyncio.sleep(0.05)
        assert not task3.done(), "seq 3 must wait for the missing seq 2"
        status2, _ = await sequencer.submit(_login(sid, 2, "2026-12-10T22:32:00+06:00"))
        status3, _ = await task3
        return status2, status3

    status2, status3 = asyncio.run(run())
    assert status2 == 200
    assert status3 == 200
    night = sequencer.sessions[sid].night
    assert [e["seq"] for e in night.history] == [1, 2, 3]


# --- checklist 6: isolation --------------------------------------------------


def test_two_sessions_do_not_share_state():
    s1, s2 = _sid(), _sid()
    post(_start(s1))
    post(_start(s2))
    post(_login(s1, 2, "2026-12-10T22:32:00+06:00"))
    assert len(sequencer.sessions[s1].night.history) == 2
    assert len(sequencer.sessions[s2].night.history) == 1


# --- checklist 7: every 400 code --------------------------------------------


def test_error_codes():
    sid = _sid()
    post(_start(sid))

    assert client.post("/decide", content=b"[]").json() == {"error": "MALFORMED_JSON"}
    assert client.post("/decide", content=b"{bad}").json() == {"error": "MALFORMED_JSON"}
    assert client.post("/decide", content=b'{"x": NaN}').json() == {"error": "MALFORMED_JSON"}
    assert post(_transfer(sid, 2, "2026-12-10T22:32:00+06:00", amount=None)).json() == {
        "error": "MISSING_FIELD"
    }
    assert post(_transfer(sid, 3, "2026-12-10T22:33:00+06:00", amount=-5)).json() == {
        "error": "INVALID_FIELD"
    }
    assert post(_transfer(sid, 4, "2026-12-10T22:34:00+06:00", amount=1.0)).json() == {
        "error": "INVALID_FIELD"
    }
    assert post(_transfer(sid, 5, "2026-12-10T22:35:00+06:00", amount=True)).json() == {
        "error": "INVALID_FIELD"
    }
    assert post(dict(_login(sid, 6, "2026-12-10T22:36:00+06:00"), type="FOO")).json() == {
        "error": "UNKNOWN_TYPE"
    }
    assert post(_login(_sid(), 7, "2026-12-10T22:37:00+06:00")).json() == {
        "error": "UNKNOWN_SESSION"
    }
    assert post(_transfer(sid, 8, "2026-12-10T22:38:00+06:00", account_id="A-999")).json() == {
        "error": "UNKNOWN_ACCOUNT"
    }


# --- response shape ----------------------------------------------------------


def test_non_money_event_returns_plain_ack():
    sid = _sid()
    post(_start(sid))
    r = post(_login(sid, 2, "2026-12-10T22:32:00+06:00"))
    assert r.json() == {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def test_session_end_returns_plain_ack():
    sid = _sid()
    post(_start(sid))
    r = post({"session_id": sid, "seq": 2, "type": "SESSION_END", "ts": "2026-12-10T23:00:00+06:00", "received_at": BASE_TS})
    assert r.json() == {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}
