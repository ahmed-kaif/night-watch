"""Edge tests: health, routing, and every validation error code."""

import copy
import json
import uuid

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.validate import validate_shape

client = TestClient(app)

BASE_TS = "2026-12-10T22:30:00+06:00"


def _sid() -> str:
    """A fresh session id per call so tests never share night state."""
    return "S-" + uuid.uuid4().hex[:12]


def _session_start(session_id=None, seq=1):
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
            "gap_timeout_ms": 1500,
            "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 1000}],
            "rules": {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []},
        },
    }


def _login(seq=2, session_id=None, ts="2026-12-10T22:31:00+06:00"):
    return {
        "session_id": session_id or _sid(),
        "seq": seq,
        "type": "LOGIN",
        "ts": ts,
        "received_at": ts,
        "customer": {
            "id": "C-1",
            "segment": "SALARIED",
            "age_band": "26-35",
            "account_age_days": 100,
            "last_active_days": 1,
            "avg_monthly_out": 5000,
            "home_geo": "Rajshahi",
        },
        "device_id": "D-1",
        "geo": "Dhaka",
        "success": False,
    }


def _transfer(seq=2, session_id=None, amount=100, account_id="A-1", rail="NPSB", ts="2026-12-10T22:31:00+06:00"):
    """A complete TRANSFER event."""
    evt = _login(seq=seq, session_id=session_id, ts=ts)
    evt["type"] = "TRANSFER"
    evt.update(
        {
            "account_id": account_id,
            "amount": amount,
            "rail": rail,
            "counterparty": {"account_id": "X-1", "bank": "Bank", "name": "Someone", "first_seen": None},
        }
    )
    evt.pop("success", None)
    return evt


def post(evt):
    return client.post("/decide", content=json.dumps(evt), headers={"content-type": "application/json"})


def post_raw(raw: bytes):
    return client.post("/decide", content=raw, headers={"content-type": "application/json"})


# --- health and routing -----------------------------------------------------


def test_health():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_unknown_route():
    r = client.get("/nope")
    assert r.status_code == 404
    assert "error" in r.json()


# --- MALFORMED_JSON ---------------------------------------------------------


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"not json",
        b"[1,2,3]",
        b'"a string"',
        b"123",
        b"null",
        b'{"a": NaN}',
        b'{"a": Infinity}',
        b'{"a": -Infinity}',
        b'{"a": 1,}',
    ],
)
def test_malformed_json(raw):
    r = post_raw(raw)
    assert r.status_code == 400
    assert r.json() == {"error": "MALFORMED_JSON"}


# --- MISSING_FIELD ----------------------------------------------------------


@pytest.mark.parametrize("field", ["session_id", "seq", "type", "ts", "received_at"])
def test_missing_envelope(field):
    evt = _session_start()
    del evt[field]
    r = post(evt)
    assert r.status_code == 400
    assert r.json() == {"error": "MISSING_FIELD"}


def test_null_envelope_field_is_missing():
    evt = _session_start()
    evt["seq"] = None
    r = post(evt)
    assert r.status_code == 400
    assert r.json() == {"error": "MISSING_FIELD"}


def test_missing_config():
    evt = _session_start()
    del evt["config"]
    r = post(evt)
    assert r.status_code == 400
    assert r.json() == {"error": "MISSING_FIELD"}


@pytest.mark.parametrize("field", ["device_id", "geo", "success", "customer"])
def test_missing_type_field(field):
    post(_session_start())
    evt = _login(seq=2)
    del evt[field]
    r = post(evt)
    assert r.status_code == 400
    assert r.json() == {"error": "MISSING_FIELD"}


def test_missing_amount():
    sid = _sid()
    post(_session_start(sid))
    evt = _transfer(seq=2, session_id=sid)
    evt["amount"] = None
    r = post(evt)
    assert r.status_code == 400
    assert r.json() == {"error": "MISSING_FIELD"}


def test_counterparty_first_seen_key_required():
    sid = _sid()
    post(_session_start(sid))
    evt = _transfer(seq=2, session_id=sid)
    del evt["counterparty"]["first_seen"]
    r = post(evt)
    assert r.status_code == 400
    assert r.json() == {"error": "MISSING_FIELD"}


def test_counterparty_first_seen_null_is_allowed():
    sid = _sid()
    post(_session_start(sid))
    evt = _transfer(seq=2, session_id=sid)
    r = post(evt)
    assert r.status_code == 200


# --- UNKNOWN_TYPE -----------------------------------------------------------


def test_unknown_type():
    evt = _session_start()
    evt["type"] = "FOO"
    r = post(evt)
    assert r.status_code == 400
    assert r.json() == {"error": "UNKNOWN_TYPE"}


def test_type_wrong_case_is_unknown():
    evt = _session_start()
    evt["type"] = "session_start"
    r = post(evt)
    assert r.status_code == 400
    assert r.json() == {"error": "UNKNOWN_TYPE"}


# --- INVALID_FIELD ----------------------------------------------------------


@pytest.mark.parametrize("amount", [0, -5, 1.0, "100", True, None])
def test_invalid_amount(amount):
    sid = _sid()
    post(_session_start(sid))
    evt = _transfer(seq=2, session_id=sid, amount=amount)
    r = post(evt)
    if amount is None:
        assert r.json() == {"error": "MISSING_FIELD"}
    else:
        assert r.status_code == 400
        assert r.json() == {"error": "INVALID_FIELD"}


@pytest.mark.parametrize("seq", [0, -1, 1.0, "1", True])
def test_invalid_seq(seq):
    evt = _session_start()
    evt["seq"] = seq
    r = post(evt)
    assert r.status_code == 400
    assert r.json() == {"error": "INVALID_FIELD"}


@pytest.mark.parametrize(
    "ts",
    [
        "2026-12-10T22:30:00",
        "2026-12-10 22:30:00",
        "2026-13-10T22:30:00+06:00",
        "2026-12-10T25:30:00+06:00",
        "2026-12-10T22:30:00+05:00",
        "2026-12-10T22:30:00.5+06:00",
        12345,
    ],
)
def test_invalid_timestamp(ts):
    evt = _session_start()
    evt["ts"] = ts
    r = post(evt)
    assert r.status_code == 400
    assert r.json() == {"error": "INVALID_FIELD"}


@pytest.mark.parametrize("rail", ["NPS", "internal", "CARD", 7])
def test_invalid_rail(rail):
    sid = _sid()
    post(_session_start(sid))
    evt = _transfer(seq=2, session_id=sid)
    evt["rail"] = rail
    r = post(evt)
    assert r.status_code == 400
    assert r.json() == {"error": "INVALID_FIELD"}


@pytest.mark.parametrize("verdict", ["fraud", "MAYBE"])
def test_invalid_verdict(verdict):
    sid = _sid()
    post(_session_start(sid))
    evt = _login(seq=2, session_id=sid)
    evt["type"] = "ANALYST_VERDICT"
    evt.update({"ref_seq": 2, "verdict": verdict})
    r = post(evt)
    assert r.status_code == 400
    assert r.json() == {"error": "INVALID_FIELD"}


def test_invalid_entry_mode():
    sid = _sid()
    post(_session_start(sid))
    evt = _login(seq=2, session_id=sid)
    evt["type"] = "CARD_TXN"
    evt.update(
        {
            "account_id": "A-1",
            "amount": 100,
            "card_id": "CARD-1",
            "merchant": {"id": "M-1", "category": "FOOD", "country": "BD"},
            "entry_mode": "ONLINE_STORE",
        }
    )
    r = post(evt)
    assert r.status_code == 400
    assert r.json() == {"error": "INVALID_FIELD"}


@pytest.mark.parametrize("success", [1, 0, "true", "false"])
def test_invalid_success(success):
    sid = _sid()
    post(_session_start(sid))
    evt = _login(seq=2, session_id=sid)
    evt["success"] = success
    r = post(evt)
    assert r.status_code == 400
    assert r.json() == {"error": "INVALID_FIELD"}


def test_invalid_customer_segment():
    sid = _sid()
    post(_session_start(sid))
    evt = _login(seq=2, session_id=sid)
    evt["customer"]["segment"] = "RICH"
    r = post(evt)
    assert r.status_code == 400
    assert r.json() == {"error": "INVALID_FIELD"}


def test_invalid_customer_age_band():
    sid = _sid()
    post(_session_start(sid))
    evt = _login(seq=2, session_id=sid)
    evt["customer"]["age_band"] = "61+"
    r = post(evt)
    assert r.status_code == 400
    assert r.json() == {"error": "INVALID_FIELD"}


def test_invalid_account_age_days():
    sid = _sid()
    post(_session_start(sid))
    evt = _login(seq=2, session_id=sid)
    evt["customer"]["account_age_days"] = -1
    r = post(evt)
    assert r.status_code == 400
    assert r.json() == {"error": "INVALID_FIELD"}


def test_invalid_customer_block_type():
    sid = _sid()
    post(_session_start(sid))
    evt = _login(seq=2, session_id=sid)
    evt["customer"] = "C-1"
    r = post(evt)
    assert r.status_code == 400
    assert r.json() == {"error": "INVALID_FIELD"}


def test_invalid_memo_type():
    sid = _sid()
    post(_session_start(sid))
    evt = _login(seq=2, session_id=sid)
    evt["memo"] = 12
    r = post(evt)
    assert r.status_code == 400
    assert r.json() == {"error": "INVALID_FIELD"}


def test_memo_optional_and_null_ok():
    sid = _sid()
    post(_session_start(sid))
    evt = _login(seq=2, session_id=sid)
    evt["memo"] = None
    r = post(evt)
    assert r.status_code == 200


def test_unknown_extra_fields_ignored():
    sid = _sid()
    post(_session_start(sid))
    evt = _login(seq=2, session_id=sid)
    evt["something_new"] = {"a": 1}
    r = post(evt)
    assert r.status_code == 200


# --- UNKNOWN_SESSION / UNKNOWN_ACCOUNT --------------------------------------


def test_unknown_session():
    evt = _login(seq=2, session_id="S-NEVER")
    r = post(evt)
    assert r.status_code == 400
    assert r.json() == {"error": "UNKNOWN_SESSION"}


def test_login_ignores_extra_account_id():
    sid = _sid()
    assert post(_session_start(sid)).status_code == 200
    event = _login(session_id=sid)
    event["account_id"] = "A-UNLISTED"

    response = post(event)
    assert response.status_code == 200
    assert response.json() == {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def test_unknown_account():
    sid = _sid()
    post(_session_start(sid))
    evt = _transfer(seq=2, session_id=sid, account_id="A-999")
    r = post(evt)
    assert r.status_code == 400
    assert r.json() == {"error": "UNKNOWN_ACCOUNT"}


def test_unknown_internal_counterparty_account():
    sid = _sid()
    post(_session_start(sid))
    evt = _transfer(seq=2, session_id=sid, rail="INTERNAL")
    evt["counterparty"]["account_id"] = "A-999"
    r = post(evt)
    assert r.status_code == 400
    assert r.json() == {"error": "UNKNOWN_ACCOUNT"}


def test_internal_transfer_to_known_account_ok():
    sid = _sid()
    post(_session_start(sid))
    evt = _transfer(seq=2, session_id=sid, rail="INTERNAL")
    evt["counterparty"]["account_id"] = "A-1"
    r = post(evt)
    assert r.status_code == 200


# --- state is untouched by a 400 -------------------------------------------


def test_bad_event_does_not_take_its_turn():
    sid = _sid()
    post(_session_start(sid))
    bad = _transfer(seq=2, session_id=sid)
    bad["amount"] = "x"
    r = post(bad)
    assert r.status_code == 400

    # A valid seq 2 still works afterwards.
    r = post(_transfer(seq=2, session_id=sid))
    assert r.status_code == 200


# --- unit level: validate_shape returns None for a good event --------------


def test_validate_shape_ok():
    assert validate_shape(_session_start()) is None


def test_validate_shape_reports_first_problem():
    evt = _session_start()
    evt["type"] = "NOPE"
    status, body = validate_shape(evt)
    assert status == 400
    assert body == {"error": "UNKNOWN_TYPE"}


def test_config_account_shape():
    evt = _session_start()
    evt["config"]["accounts"] = [{"account_id": "A-1", "customer_id": "C-1", "balance": 10.5}]
    status, body = validate_shape(evt)
    assert body == {"error": "INVALID_FIELD"}


def test_config_accounts_missing_balance():
    evt = _session_start()
    evt["config"]["accounts"] = [{"account_id": "A-1", "customer_id": "C-1"}]
    status, body = validate_shape(evt)
    assert body == {"error": "MISSING_FIELD"}


def test_ruleset_must_be_dict():
    evt = _session_start()
    evt["config"]["rules"] = []
    status, body = validate_shape(evt)
    assert body == {"error": "INVALID_FIELD"}


# --- every string field is type checked -------------------------------------


def _event(etype):
    """A complete, valid event of the given type."""
    customer = {
        "id": "C-1",
        "segment": "SALARIED",
        "age_band": "26-35",
        "account_age_days": 100,
        "last_active_days": 1,
        "avg_monthly_out": 5000,
        "home_geo": "Rajshahi",
    }
    cp = {"account_id": "X-1", "bank": "B", "name": "N", "first_seen": None}
    e = {
        "session_id": "S",
        "seq": 2,
        "type": etype,
        "ts": "2026-12-10T22:32:00+06:00",
        "received_at": BASE_TS,
    }
    if etype == "LOGIN":
        e.update({"customer": customer, "device_id": "D-1", "geo": "Dhaka", "success": False})
    elif etype == "DEVICE_CHANGE":
        e.update({"customer": customer, "old_device_id": "D-1", "new_device_id": "D-2"})
    elif etype == "SIM_SWAP":
        e.update({"customer": customer})
    elif etype == "PASSWORD_RESET":
        e.update({"customer": customer, "device_id": "D-1", "method": "SMS"})
    elif etype == "BENEFICIARY_ADD":
        e.update({"customer": customer, "beneficiary": {"account_id": "X-1", "bank": "B", "name": "N"}})
    elif etype == "ANALYST_VERDICT":
        e.update({"ref_seq": 2, "verdict": "FRAUD"})
    elif etype == "TRANSFER":
        e.update(
            {
                "customer": customer,
                "account_id": "A-1",
                "amount": 100,
                "rail": "NPSB",
                "device_id": "D-1",
                "geo": "Dhaka",
                "counterparty": cp,
            }
        )
    elif etype == "MFS_CASHOUT":
        e.update({"customer": customer, "account_id": "A-1", "amount": 100, "agent_id": "AG-1", "geo": "Dhaka"})
    elif etype == "CARD_TXN":
        e.update(
            {
                "customer": customer,
                "account_id": "A-1",
                "amount": 100,
                "card_id": "CD-1",
                "merchant": {"id": "M-1", "category": "FOOD", "country": "BD"},
                "entry_mode": "POS",
            }
        )
    elif etype == "BILL_PAY":
        e.update({"customer": customer, "account_id": "A-1", "amount": 100, "biller_category": "UTILITY"})
    elif etype == "SALARY_CREDIT":
        e.update({"customer": customer, "account_id": "A-1", "amount": 100, "source": "EMPLOYER"})
    elif etype == "REMITTANCE_IN":
        e.update({"customer": customer, "account_id": "A-1", "amount": 100, "source_country": "SAUDI"})
    return e


STR_FIELDS_BY_TYPE = {
    "LOGIN": ["device_id", "geo"],
    "DEVICE_CHANGE": ["old_device_id", "new_device_id"],
    "PASSWORD_RESET": ["device_id", "method"],
    "TRANSFER": ["account_id", "device_id", "geo"],
    "MFS_CASHOUT": ["account_id", "agent_id", "geo"],
    "CARD_TXN": ["account_id", "card_id"],
    "BILL_PAY": ["account_id", "biller_category"],
    "SALARY_CREDIT": ["account_id", "source"],
    "REMITTANCE_IN": ["account_id", "source_country"],
}


@pytest.mark.parametrize("etype", sorted(STR_FIELDS_BY_TYPE))
def test_string_fields_reject_non_strings(etype):
    for field in STR_FIELDS_BY_TYPE[etype]:
        evt = _event(etype)
        evt[field] = 12345
        status, body = validate_shape(evt)
        assert body == {"error": "INVALID_FIELD"}, f"{etype}.{field}"


@pytest.mark.parametrize(
    "etype,path",
    [
        ("TRANSFER", ("counterparty", "bank")),
        ("CARD_TXN", ("merchant", "category")),
        ("BENEFICIARY_ADD", ("beneficiary", "name")),
        ("LOGIN", ("customer", "id")),
    ],
)
def test_nested_string_fields_reject_non_strings(etype, path):
    evt = _event(etype)
    evt[path[0]][path[1]] = 12345
    status, body = validate_shape(evt)
    assert body == {"error": "INVALID_FIELD"}


@pytest.mark.parametrize("etype", sorted(STR_FIELDS_BY_TYPE))
def test_valid_events_of_every_type_pass(etype):
    assert validate_shape(_event(etype)) is None


@pytest.mark.parametrize("field", ["account_age_days", "last_active_days", "avg_monthly_out"])
@pytest.mark.parametrize("value", [-1, 1.5, "10", True])
def test_customer_int_fields(field, value):
    evt = _event("LOGIN")
    evt["customer"][field] = value
    status, body = validate_shape(evt)
    assert body == {"error": "INVALID_FIELD"}


@pytest.mark.parametrize("value", [0, 1])
def test_avg_monthly_out_may_be_zero(value):
    evt = _event("LOGIN")
    evt["customer"]["avg_monthly_out"] = value
    assert validate_shape(evt) is None
