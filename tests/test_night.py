"""Tests for the night state, the ledger and the decision pipeline.

P3's compiler and evaluator are stubbed here, so this suite runs without an
LLM key. The stub evaluator implements the documented contract: it walks the
compiled rules in order, skips disabled rules, stops on a matched ``stop``
rule, and reports every matched rule.
"""

import asyncio

import pytest

from app import night as night_mod
from app.night import create_night


def run(coro):
    """Run an async test body without needing an asyncio pytest plugin."""
    return asyncio.run(coro)


# --------------------------------------------------------------------------
# Stubs for P3's modules
# --------------------------------------------------------------------------

class StubCompiler:
    """Returns a pre-baked compiled ruleset, or None to force a failure."""

    def __init__(self, result=None, fail=False):
        self.result = result
        self.fail = fail
        self.calls = []

    async def compile_ruleset(self, rules_json):
        self.calls.append(rules_json)
        if self.fail:
            return None
        if self.result is not None:
            return self.result
        return {
            "default": rules_json["default"],
            "rules": [
                {
                    "id": r["id"],
                    "priority": r["priority"],
                    "enabled": r["enabled"],
                    "when": r.get("when", {"fact": "event.amount", "op": "gte",
                                           "value": 0}),
                    "then": r.get("then", {"decision": "DECLINE",
                                           "reason": "MULE_ACTIVITY",
                                           "freeze": False}),
                    "stop": r.get("stop", False),
                }
                for r in rules_json["rules"]
            ],
        }


def make_ctx(decision="APPROVE", reason="NONE", freeze=False, matched=(),
             facts=None, stop=False, cond=None):
    """A compiled rule."""
    return {
        "id": "R-1",
        "priority": 10,
        "enabled": True,
        "when": cond or {"fact": "event.amount", "op": "gte", "value": 0},
        "then": {"decision": decision, "reason": reason, "freeze": freeze},
        "stop": stop,
    }


class StubEvaluator:
    """Mimics the evaluator contract described in docs/PLAN.md 5.3."""

    def __init__(self, rules):
        self.rules = rules          # list of compiled rules
        self.seen_ctx = []

    def evaluate_ruleset(self, ruleset, ctx):
        self.seen_ctx.append(ctx)
        matched = []
        for r in self.rules:
            if not r.get("enabled", True):
                continue
            if self._hits(r["when"], ctx):
                matched.append(r)
                if r.get("stop"):
                    break
        facts = {r["when"]["fact"]: ctx.feature(r["when"]["fact"])
                 for r in self.rules
                 if r.get("enabled", True) and "fact" in r.get("when", {})}
        if not matched:
            d = ruleset["default"]
            return {"decision": d["decision"],
                    "reason_codes": [d["reason"]],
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

    @staticmethod
    def _hits(cond, ctx):
        if "all" in cond:
            return all(StubEvaluator._hits(c, ctx) for c in cond["all"])
        if "any" in cond:
            return any(StubEvaluator._hits(c, ctx) for c in cond["any"])
        if "not" in cond:
            return not StubEvaluator._hits(cond["not"], ctx)
        v = StubEvaluator._value(cond["fact"], ctx)
        if v is None:
            return False
        op, val = cond["op"], cond.get("value")
        if op == "eq":
            return v == val
        if op == "neq":
            return v != val
        if op == "gte":
            return isinstance(v, (int, float)) and v >= val
        if op == "lte":
            return isinstance(v, (int, float)) and v <= val
        if op == "gt":
            return isinstance(v, (int, float)) and v > val
        if op == "lt":
            return isinstance(v, (int, float)) and v < val
        if op == "in":
            return v in val
        if op == "not_in":
            return v not in val
        if op == "is_missing":
            return v is None
        return False

    @staticmethod
    def _value(name, ctx):
        """event.<path> comes from the event; f.* comes from P2's features."""
        if name.startswith("event."):
            v = ctx.evt
            for part in name[len("event."):].split("."):
                if not isinstance(v, dict):
                    return None
                v = v.get(part)
            return v
        return ctx.feature(name)


@pytest.fixture
def stub(monkeypatch):
    """Install the stub compiler and evaluator for the duration of a test."""
    compiler = StubCompiler()
    evaluator = StubEvaluator([])

    async def fake_compile(rules_json):
        return await compiler.compile_ruleset(rules_json)

    def fake_evaluate(ruleset, ctx):
        return evaluator.evaluate_ruleset(ruleset, ctx)

    monkeypatch.setattr(night_mod, "compile_ruleset", fake_compile)
    monkeypatch.setattr(night_mod, "evaluate_ruleset", fake_evaluate)
    return compiler, evaluator


# --------------------------------------------------------------------------
# Fixtures
# --------------------------------------------------------------------------

def cfg(accounts=None, capacity=5, rules=None):
    return {
        "night_start": "2026-12-10T22:30:00+06:00",
        "night_end": "2026-12-11T04:00:00+06:00",
        "hold_capacity_per_hour": capacity,
        "gap_timeout_ms": 1500,
        "accounts": accounts if accounts is not None else [
            {"account_id": "A-1", "customer_id": "C-1", "balance": 100000},
            {"account_id": "A-2", "customer_id": "C-2", "balance": 50000},
        ],
        "rules": rules if rules is not None else {
            "version": "R-1",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [],
        },
    }


def start_event(accounts=None, capacity=5, rules=None, seq=1):
    return {
        "session_id": "S-1", "seq": seq,
        "received_at": "2026-12-10T22:30:00+06:00",
        "ts": "2026-12-10T22:30:00+06:00",
        "type": "SESSION_START", "config": cfg(accounts, capacity, rules),
    }


def cust(cid="C-1"):
    return {"id": cid, "segment": "SALARIED", "age_band": "26-35",
            "account_age_days": 100, "last_active_days": 1,
            "avg_monthly_out": 30000, "home_geo": "Dhaka"}


def transfer(seq, amount, ts="2026-12-10T23:00:00+06:00", acct="A-1",
             rail="NPSB", cp="X-1", cid="C-1"):
    return {
        "session_id": "S-1", "seq": seq, "received_at": ts, "ts": ts,
        "type": "TRANSFER", "customer": cust(cid), "account_id": acct,
        "amount": amount, "rail": rail, "device_id": "D-1", "geo": "Dhaka",
        "counterparty": {"account_id": cp, "bank": "EBL", "name": "Payee",
                         "first_seen": None},
    }


def cashout(seq, amount, ts="2026-12-10T23:00:00+06:00", acct="A-1"):
    return {
        "session_id": "S-1", "seq": seq, "received_at": ts, "ts": ts,
        "type": "MFS_CASHOUT", "customer": cust(), "account_id": acct,
        "amount": amount, "agent_id": "AG-1", "geo": "Dhaka",
    }


def salary(seq, amount, ts="2026-12-10T23:00:00+06:00", acct="A-1"):
    return {
        "session_id": "S-1", "seq": seq, "received_at": ts, "ts": ts,
        "type": "SALARY_CREDIT", "customer": cust(), "account_id": acct,
        "amount": amount, "source": "ACME",
    }


def verdict(seq, ref_seq, v, ts="2026-12-10T23:10:00+06:00"):
    return {
        "session_id": "S-1", "seq": seq, "received_at": ts, "ts": ts,
        "type": "ANALYST_VERDICT", "ref_seq": ref_seq, "verdict": v,
    }


# --------------------------------------------------------------------------
# create_night
# --------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_create_night_accounts_and_defaults(stub):
    n, (status, body) = await create_night(start_event())
    assert status == 200
    assert body == {"decision": "ACK", "reason_codes": ["NONE"],
                    "matched_rules": [], "actions": []}
    assert n.accounts["A-1"].available == 100000
    assert n.accounts["A-1"].frozen is False
    assert n.capacity_per_hour == 5
    assert n.default == {"decision": "APPROVE", "reason": "NONE"}
    # The SESSION_START is already in the history.
    assert len(n.history) == 1


@pytest.mark.asyncio
async def test_create_night_failed_compile_keeps_the_night(stub):
    compiler, _ = stub
    compiler.fail = True
    n, (status, body) = await create_night(start_event())
    assert status == 422
    assert body == {"error": "COMPILATION_FAILED"}
    # The night exists with its accounts but no rules.
    assert n.accounts["A-1"].available == 100000
    assert n.ruleset is None


@pytest.mark.asyncio
async def test_ack_bodies_are_not_shared(stub):
    _, (s1, b1) = await create_night(start_event())
    _, (s2, b2) = await create_night(start_event())
    b1["reason_codes"].append("X")
    assert b2["reason_codes"] == ["NONE"]


# --------------------------------------------------------------------------
# Money in
# --------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_money_in_credits_and_approves(stub):
    n, _ = await create_night(start_event())
    status, body = await n.process(salary(2, 5000))
    assert status == 200
    assert body["decision"] == "APPROVE"
    assert body["reason_codes"] == ["NONE"]
    assert body["matched_rules"] == []
    assert body["actions"] == []
    assert body["balance_after"] == 105000
    assert body["facts"] == {}
    assert n.accounts["A-1"].available == 105000


@pytest.mark.asyncio
async def test_money_in_into_a_frozen_account(stub):
    n, _ = await create_night(start_event())
    n.accounts["A-1"].frozen = True
    _, body = await n.process(salary(2, 5000))
    assert body["decision"] == "APPROVE"
    assert body["balance_after"] == 105000


# --------------------------------------------------------------------------
# Money out: steps 2, 3, 7
# --------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_approve_debits_the_account(stub):
    n, _ = await create_night(start_event())
    _, body = await n.process(transfer(2, 15000))
    assert body["decision"] == "APPROVE"
    assert body["balance_after"] == 85000
    assert n.accounts["A-1"].available == 85000


@pytest.mark.asyncio
async def test_insufficient_funds(stub):
    n, _ = await create_night(start_event())
    _, body = await n.process(transfer(2, 200000))
    assert body["decision"] == "DECLINE"
    assert body["reason_codes"] == ["INSUFFICIENT_FUNDS"]
    assert body["matched_rules"] == []
    assert body["actions"] == []
    assert body["balance_after"] == 100000
    assert body["facts"] == {}
    # Nothing changed.
    assert n.accounts["A-1"].available == 100000


@pytest.mark.asyncio
async def test_frozen_account_declines_money_out(stub):
    n, _ = await create_night(start_event())
    n.accounts["A-1"].frozen = True
    _, body = await n.process(transfer(2, 15000))
    assert body["decision"] == "DECLINE"
    assert body["reason_codes"] == ["ACCOUNT_FROZEN"]
    assert body["matched_rules"] == []
    assert body["actions"] == []
    assert body["balance_after"] == 100000


@pytest.mark.asyncio
async def test_internal_transfer_credits_the_receiver(stub):
    n, _ = await create_night(start_event())
    _, body = await n.process(transfer(2, 15000, rail="INTERNAL", cp="A-2"))
    assert body["decision"] == "APPROVE"
    assert body["balance_after"] == 85000
    assert n.accounts["A-1"].available == 85000
    assert n.accounts["A-2"].available == 65000


# --------------------------------------------------------------------------
# Money out: the rule engine, holds, capacity, freeze
# --------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_hold_reserves_the_amount(stub):
    compiler, evaluator = stub
    evaluator.rules = [make_ctx(decision="HOLD", reason="ACCOUNT_TAKEOVER",
                                cond={"fact": "event.amount", "op": "gte",
                                      "value": 10000})]
    n, _ = await create_night(start_event())
    _, body = await n.process(transfer(2, 15000))
    assert body["decision"] == "HOLD"
    assert body["reason_codes"] == ["ACCOUNT_TAKEOVER"]
    assert body["matched_rules"] == ["R-1"]
    assert body["actions"] == []
    assert body["balance_after"] == 85000
    # The hold is open and the reservation is recorded.
    assert n.holds[2].open is True
    assert n.holds[2].amount == 15000


@pytest.mark.asyncio
async def test_hold_capacity_converts_the_second_hold(stub):
    compiler, evaluator = stub
    evaluator.rules = [make_ctx(decision="HOLD", reason="ACCOUNT_TAKEOVER",
                                cond={"fact": "event.amount", "op": "gte",
                                      "value": 10000})]
    n, _ = await create_night(start_event(capacity=1))
    _, b1 = await n.process(transfer(2, 15000))
    _, b2 = await n.process(transfer(3, 15000))
    assert b1["decision"] == "HOLD"
    assert b2["decision"] == "APPROVE"
    assert b2["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]
    # matched_rules does not change.
    assert b2["matched_rules"] == ["R-1"]
    # The converted hold is not a hold, and does not use capacity.
    assert 3 not in n.holds
    assert n.capacity_used["2026-12-10T23"] == 1
    # It was approved, so it debited.
    assert b2["balance_after"] == 70000


@pytest.mark.asyncio
async def test_hold_capacity_is_per_hour(stub):
    compiler, evaluator = stub
    evaluator.rules = [make_ctx(decision="HOLD", reason="ACCOUNT_TAKEOVER",
                                cond={"fact": "event.amount", "op": "gte",
                                      "value": 10000})]
    n, _ = await create_night(start_event(capacity=1))
    _, b1 = await n.process(transfer(2, 15000, ts="2026-12-10T23:10:00+06:00"))
    _, b2 = await n.process(transfer(3, 15000, ts="2026-12-11T00:10:00+06:00"))
    assert b1["decision"] == "HOLD"
    assert b2["decision"] == "HOLD"       # a new hour, new capacity
    assert n.capacity_used["2026-12-10T23"] == 1
    assert n.capacity_used["2026-12-11T00"] == 1


@pytest.mark.asyncio
async def test_hold_capacity_does_not_come_back_after_a_verdict(stub):
    compiler, evaluator = stub
    evaluator.rules = [make_ctx(decision="HOLD", reason="ACCOUNT_TAKEOVER",
                                cond={"fact": "event.amount", "op": "gte",
                                      "value": 10000})]
    n, _ = await create_night(start_event(capacity=1))
    _, _ = await n.process(transfer(2, 15000, ts="2026-12-10T23:10:00+06:00"))
    await n.process(verdict(3, 2, "LEGIT", ts="2026-12-10T23:20:00+06:00"))
    _, b3 = await n.process(transfer(4, 15000, ts="2026-12-10T23:30:00+06:00"))
    assert b3["decision"] == "APPROVE"
    assert b3["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]


@pytest.mark.asyncio
async def test_freeze_action_and_later_money_out(stub):
    compiler, evaluator = stub
    evaluator.rules = [make_ctx(decision="DECLINE", reason="ACCOUNT_TAKEOVER",
                                freeze=True,
                                cond={"fact": "event.amount", "op": "gte",
                                      "value": 10000})]
    n, _ = await create_night(start_event())
    _, b1 = await n.process(transfer(2, 15000))
    assert b1["decision"] == "DECLINE"
    assert b1["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]
    assert n.accounts["A-1"].frozen is True
    # A later money-out from the frozen account is declined at step 2.
    _, b2 = await n.process(transfer(3, 15000))
    assert b2["decision"] == "DECLINE"
    assert b2["reason_codes"] == ["ACCOUNT_FROZEN"]
    assert b2["actions"] == []
    assert b2["matched_rules"] == []


@pytest.mark.asyncio
async def test_decline_without_freeze_has_no_action(stub):
    compiler, evaluator = stub
    evaluator.rules = [make_ctx(decision="DECLINE", reason="MULE_ACTIVITY",
                                freeze=False,
                                cond={"fact": "event.amount", "op": "gte",
                                      "value": 10000})]
    n, _ = await create_night(start_event())
    _, body = await n.process(transfer(2, 15000))
    assert body["decision"] == "DECLINE"
    assert body["actions"] == []
    assert n.accounts["A-1"].frozen is False
    assert body["balance_after"] == 100000


@pytest.mark.asyncio
async def test_no_rules_uses_the_default(stub):
    compiler, evaluator = stub
    compiler.result = {"default": {"decision": "HOLD", "reason": "NONE"},
                        "rules": []}
    n, _ = await create_night(start_event())
    _, body = await n.process(transfer(2, 15000))
    assert body["decision"] == "HOLD"
    assert body["reason_codes"] == ["NONE"]
    assert body["matched_rules"] == []


@pytest.mark.asyncio
async def test_failed_compile_night_uses_the_default(stub):
    compiler, evaluator = stub
    compiler.fail = True
    n, (status, _) = await create_night(start_event())
    assert status == 422
    _, body = await n.process(transfer(2, 15000))
    assert body["decision"] == "APPROVE"
    assert body["reason_codes"] == ["NONE"]
    assert body["matched_rules"] == []


# --------------------------------------------------------------------------
# Analyst verdicts
# --------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_fraud_verdict_releases_the_reservation(stub):
    compiler, evaluator = stub
    evaluator.rules = [make_ctx(decision="HOLD", reason="ACCOUNT_TAKEOVER",
                                cond={"fact": "event.amount", "op": "gte",
                                      "value": 10000})]
    n, _ = await create_night(start_event())
    await n.process(transfer(2, 15000))
    assert n.accounts["A-1"].available == 85000
    status, body = await n.process(verdict(3, 2, "FRAUD"))
    assert status == 200
    assert body == {"decision": "ACK", "reason_codes": ["NONE"],
                    "matched_rules": [], "actions": []}
    # The reservation went back.
    assert n.accounts["A-1"].available == 100000
    assert n.holds[2].open is False


@pytest.mark.asyncio
async def test_legit_verdict_captures_the_reservation(stub):
    compiler, evaluator = stub
    evaluator.rules = [make_ctx(decision="HOLD", reason="ACCOUNT_TAKEOVER",
                                cond={"fact": "event.amount", "op": "gte",
                                      "value": 10000})]
    n, _ = await create_night(start_event())
    await n.process(transfer(2, 15000))
    await n.process(verdict(3, 2, "LEGIT"))
    # The debit stands.
    assert n.accounts["A-1"].available == 85000
    assert n.holds[2].open is False


@pytest.mark.asyncio
async def test_legit_verdict_credits_an_internal_receiver(stub):
    compiler, evaluator = stub
    evaluator.rules = [make_ctx(decision="HOLD", reason="ACCOUNT_TAKEOVER",
                                cond={"fact": "event.amount", "op": "gte",
                                      "value": 10000})]
    n, _ = await create_night(start_event())
    await n.process(transfer(2, 15000, rail="INTERNAL", cp="A-2"))
    assert n.accounts["A-2"].available == 50000     # not credited yet
    await n.process(verdict(3, 2, "LEGIT"))
    assert n.accounts["A-2"].available == 65000     # credited on LEGIT


@pytest.mark.asyncio
async def test_fraud_verdict_on_an_internal_transfer_does_not_credit(stub):
    compiler, evaluator = stub
    evaluator.rules = [make_ctx(decision="HOLD", reason="ACCOUNT_TAKEOVER",
                                cond={"fact": "event.amount", "op": "gte",
                                      "value": 10000})]
    n, _ = await create_night(start_event())
    await n.process(transfer(2, 15000, rail="INTERNAL", cp="A-2"))
    await n.process(verdict(3, 2, "FRAUD"))
    assert n.accounts["A-2"].available == 50000     # never credited
    assert n.accounts["A-1"].available == 100000    # released


@pytest.mark.asyncio
async def test_verdict_on_a_non_hold_has_no_money_effect(stub):
    n, _ = await create_night(start_event())
    await n.process(transfer(2, 15000))          # approved, not a hold
    await n.process(verdict(3, 2, "FRAUD"))
    assert n.accounts["A-1"].available == 85000   # unchanged


@pytest.mark.asyncio
async def test_verdict_on_an_unknown_seq_has_no_money_effect(stub):
    n, _ = await create_night(start_event())
    status, body = await n.process(verdict(2, 99, "FRAUD"))
    assert status == 200
    assert body["decision"] == "ACK"
    assert n.accounts["A-1"].available == 100000


@pytest.mark.asyncio
async def test_fraud_verdict_marks_the_payee_as_a_fraudster(stub):
    n, _ = await create_night(start_event())
    await n.process(transfer(2, 15000, cp="X-9"))
    await n.process(verdict(3, 2, "FRAUD"))
    assert "X-9" in n.confirmed_fraud


@pytest.mark.asyncio
async def test_fraud_verdict_marks_the_payee_even_when_approved(stub):
    n, _ = await create_night(start_event())
    await n.process(transfer(2, 15000, cp="X-9"))     # approved, not held
    await n.process(verdict(3, 2, "FRAUD"))
    assert "X-9" in n.confirmed_fraud


@pytest.mark.asyncio
async def test_repeated_verdict_changes_nothing_more(stub):
    compiler, evaluator = stub
    evaluator.rules = [make_ctx(decision="HOLD", reason="ACCOUNT_TAKEOVER",
                                cond={"fact": "event.amount", "op": "gte",
                                      "value": 10000})]
    n, _ = await create_night(start_event())
    await n.process(transfer(2, 15000))
    await n.process(verdict(3, 2, "FRAUD"))
    await n.process(verdict(4, 2, "FRAUD"))
    assert n.accounts["A-1"].available == 100000


# --------------------------------------------------------------------------
# RULES_UPDATE
# --------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_rules_update_replaces_the_ruleset(stub):
    compiler, evaluator = stub
    n, _ = await create_night(start_event())
    status, body = await n.process({
        "session_id": "S-1", "seq": 2,
        "received_at": "2026-12-10T23:00:00+06:00",
        "ts": "2026-12-10T23:00:00+06:00", "type": "RULES_UPDATE",
        "rules": {"version": "R-2",
                  "default": {"decision": "APPROVE", "reason": "NONE"},
                  "rules": []},
    })
    assert status == 200
    assert body["decision"] == "ACK"
    assert n.ruleset["default"]["decision"] == "APPROVE"


@pytest.mark.asyncio
async def test_failed_rules_update_keeps_the_previous_ruleset(stub):
    compiler, evaluator = stub
    n, _ = await create_night(start_event())
    before = n.ruleset
    compiler.fail = True
    status, body = await n.process({
        "session_id": "S-1", "seq": 2,
        "received_at": "2026-12-10T23:00:00+06:00",
        "ts": "2026-12-10T23:00:00+06:00", "type": "RULES_UPDATE",
        "rules": {"version": "R-2",
                  "default": {"decision": "DECLINE", "reason": "NONE"},
                  "rules": []},
    })
    assert status == 422
    assert body == {"error": "COMPILATION_FAILED"}
    assert n.ruleset == before
    assert n.default["decision"] == "APPROVE"


# --------------------------------------------------------------------------
# History and other event types
# --------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_non_money_events_get_the_plain_ack(stub):
    n, _ = await create_night(start_event())
    status, body = await n.process({
        "session_id": "S-1", "seq": 2,
        "received_at": "2026-12-10T23:00:00+06:00",
        "ts": "2026-12-10T23:00:00+06:00", "type": "LOGIN",
        "customer": cust(), "device_id": "D-1", "geo": "Dhaka",
        "success": False,
    })
    assert status == 200
    assert body == {"decision": "ACK", "reason_codes": ["NONE"],
                    "matched_rules": [], "actions": []}


@pytest.mark.asyncio
async def test_history_grows_in_seq_order(stub):
    n, _ = await create_night(start_event())
    await n.process(salary(2, 100))
    await n.process(transfer(3, 100))
    assert [e["seq"] for e in n.history] == [1, 2, 3]
    assert set(n.by_seq) == {1, 2, 3}


@pytest.mark.asyncio
async def test_the_event_being_decided_is_not_in_its_own_history(stub):
    n, _ = await create_night(start_event())
    await n.process(transfer(2, 100))
    # The transfer is in the history only after it was decided.
    assert n.history[-1]["seq"] == 2


@pytest.mark.asyncio
async def test_features_see_earlier_events_only(stub):
    compiler, evaluator = stub
    n, _ = await create_night(start_event())
    await n.process(cashout(2, 100))
    await n.process(cashout(3, 100))
    ctx = evaluator.seen_ctx[-1]
    # When the second cash-out is decided, the first one is already in the
    # history. The current event is not in its own history yet, so it is not
    # counted: the feature sees 1, not 2.
    assert ctx.feature("f.cashouts_10m") == 1
    # The history the evaluator was given holds only earlier events.
    assert [e["seq"] for e in ctx.history] == [1, 2]



@pytest.mark.asyncio
async def test_p2_passes_the_evaluator_reasons_through_untouched(stub):
    # The multi-match policy lives entirely in P3's evaluator. P2 copies the
    # reason codes verbatim: it never dedupes them and never drops NONE.
    compiler, evaluator = stub
    evaluator.rules = [
        make_ctx(decision="HOLD", reason="ACCOUNT_TAKEOVER",
                 cond={"fact": "event.amount", "op": "gte", "value": 1}),
        make_ctx(decision="HOLD", reason="ACCOUNT_TAKEOVER",
                 cond={"fact": "event.amount", "op": "gte", "value": 1}),
    ]
    evaluator.rules[1]["id"] = "R-2"
    n, _ = await create_night(start_event())
    _, body = await n.process(transfer(2, 15000))
    # Both reasons are kept, in evaluation order, duplicates and all.
    assert body["reason_codes"] == ["ACCOUNT_TAKEOVER", "ACCOUNT_TAKEOVER"]
    assert body["matched_rules"] == ["R-1", "R-2"]


# --------------------------------------------------------------------------
# The 422 paths still take their seq's turn
# --------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_a_failed_rules_update_still_takes_its_turn(stub):
    compiler, evaluator = stub
    n, _ = await create_night(start_event())
    compiler.fail = True
    status, body = await n.process({
        "session_id": "S-1", "seq": 2,
        "received_at": "2026-12-10T23:00:00+06:00",
        "ts": "2026-12-10T23:00:00+06:00", "type": "RULES_UPDATE",
        "rules": {"version": "R-2",
                  "default": {"decision": "DECLINE", "reason": "NONE"},
                  "rules": []},
    })
    assert status == 422
    # The seq still took its turn: it is in the history and in by_seq.
    assert 2 in n.by_seq
    assert [e["seq"] for e in n.history] == [1, 2]


@pytest.mark.asyncio
async def test_a_failed_rules_update_does_not_touch_the_default(stub):
    compiler, evaluator = stub
    n, _ = await create_night(start_event())
    before_ruleset, before_default = n.ruleset, dict(n.default)
    compiler.fail = True
    await n.process({
        "session_id": "S-1", "seq": 2,
        "received_at": "2026-12-10T23:00:00+06:00",
        "ts": "2026-12-10T23:00:00+06:00", "type": "RULES_UPDATE",
        "rules": {"version": "R-2",
                  "default": {"decision": "DECLINE", "reason": "NONE"},
                  "rules": []},
    })
    assert n.ruleset == before_ruleset
    assert n.default == before_default


@pytest.mark.asyncio
async def test_create_night_records_the_start_in_by_seq(stub):
    n, _ = await create_night(start_event())
    assert 1 in n.by_seq
    assert n.by_seq[1]["type"] == "SESSION_START"


@pytest.mark.asyncio
async def test_a_verdict_on_a_failed_rules_update_does_nothing(stub):
    compiler, evaluator = stub
    n, _ = await create_night(start_event())
    compiler.fail = True
    await n.process({
        "session_id": "S-1", "seq": 2,
        "received_at": "2026-12-10T23:00:00+06:00",
        "ts": "2026-12-10T23:00:00+06:00", "type": "RULES_UPDATE",
        "rules": {"version": "R-2",
                  "default": {"decision": "DECLINE", "reason": "NONE"},
                  "rules": []},
    })
    await n.process(verdict(3, 2, "FRAUD"))
    assert n.accounts["A-1"].available == 100000
    assert n.confirmed_fraud == set()


# --------------------------------------------------------------------------
# facts on the responses that never reached the rule engine
# --------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_money_in_carries_facts_balance_after_and_explanation(stub):
    n, _ = await create_night(start_event())
    _, body = await n.process(salary(2, 5000))
    assert body["facts"] == {}
    assert body["balance_after"] == 105000
    assert isinstance(body["explanation"], str) and body["explanation"]


@pytest.mark.asyncio
async def test_frozen_and_insufficient_funds_carry_facts_and_explanation(stub):
    n, _ = await create_night(start_event())
    n.accounts["A-1"].frozen = True
    _, body = await n.process(transfer(2, 15000))
    assert body["facts"] == {}
    assert body["balance_after"] == 100000
    assert isinstance(body["explanation"], str) and body["explanation"]


@pytest.mark.asyncio
async def test_a_ruleset_that_reads_no_facts_sends_empty_facts(stub):
    compiler, evaluator = stub
    # No enabled rule reads a fact, so the facts object is empty.
    n, _ = await create_night(start_event())
    _, body = await n.process(transfer(2, 15000))
    assert body["facts"] == {}


@pytest.mark.asyncio
async def test_a_hold_converted_to_approve_keeps_its_facts(stub):
    # A HOLD converted to APPROVE at step 5 did reach the rule engine, so it
    # must carry full facts.
    compiler, evaluator = stub
    evaluator.rules = [make_ctx(decision="HOLD", reason="ACCOUNT_TAKEOVER",
                                cond={"fact": "f.out_count_10m", "op": "gte",
                                      "value": 0})]
    n, _ = await create_night(start_event(capacity=0))
    _, body = await n.process(transfer(2, 15000))
    assert body["decision"] == "APPROVE"
    assert body["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]
    assert body["facts"] == {"f.out_count_10m": 0}


@pytest.mark.asyncio
async def test_freeze_requested_is_independent_of_the_decision(stub):
    # freeze_requested stays "any matched DECLINE rule with freeze: true",
    # so step 6 works under every multi-match policy.
    compiler, evaluator = stub
    evaluator.rules = [make_ctx(decision="HOLD", reason="ACCOUNT_TAKEOVER",
                                freeze=True,
                                cond={"fact": "event.amount", "op": "gte",
                                      "value": 10000})]
    n, _ = await create_night(start_event())
    _, body = await n.process(transfer(2, 15000))
    # The decision is HOLD, so no freeze happens even though a rule asked.
    assert body["decision"] == "HOLD"
    assert body["actions"] == []
    assert n.accounts["A-1"].frozen is False

# --------------------------------------------------------------------------
# Edge cases around the verdict and the ruleset
# --------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_verdict_on_a_future_seq_has_no_money_effect(stub):
    n, _ = await create_night(start_event())
    status, body = await n.process(verdict(2, 50, "FRAUD"))
    assert status == 200
    assert body["decision"] == "ACK"
    assert n.accounts["A-1"].available == 100000


@pytest.mark.asyncio
async def test_verdict_on_a_non_money_event_has_no_money_effect(stub):
    n, _ = await create_night(start_event())
    await n.process({
        "session_id": "S-1", "seq": 2,
        "received_at": "2026-12-10T23:00:00+06:00",
        "ts": "2026-12-10T23:00:00+06:00", "type": "LOGIN",
        "customer": cust(), "device_id": "D-1", "geo": "Dhaka",
        "success": True,
    })
    await n.process(verdict(3, 2, "FRAUD"))
    # A LOGIN is not a transfer, so no payee is marked.
    assert n.confirmed_fraud == set()
    assert n.accounts["A-1"].available == 100000


@pytest.mark.asyncio
async def test_a_second_hold_of_the_same_account_is_a_separate_hold(stub):
    compiler, evaluator = stub
    evaluator.rules = [make_ctx(decision="HOLD", reason="ACCOUNT_TAKEOVER",
                                cond={"fact": "event.amount", "op": "gte",
                                      "value": 10000})]
    n, _ = await create_night(start_event(capacity=5))
    await n.process(transfer(2, 10000))
    await n.process(transfer(3, 20000))
    assert set(n.holds) == {2, 3}
    assert n.holds[2].amount == 10000
    assert n.holds[3].amount == 20000
    assert n.accounts["A-1"].available == 70000


@pytest.mark.asyncio
async def test_two_accounts_hold_independently(stub):
    compiler, evaluator = stub
    evaluator.rules = [make_ctx(decision="HOLD", reason="ACCOUNT_TAKEOVER",
                                cond={"fact": "event.amount", "op": "gte",
                                      "value": 10000})]
    n, _ = await create_night(start_event(capacity=5))
    await n.process(transfer(2, 10000, acct="A-1"))
    await n.process(transfer(3, 10000, acct="A-2", cp="X-2"))
    assert n.accounts["A-1"].available == 90000
    assert n.accounts["A-2"].available == 40000
    # A verdict on one hold leaves the other open.
    await n.process(verdict(4, 2, "FRAUD"))
    assert n.holds[2].open is False
    assert n.holds[3].open is True


@pytest.mark.asyncio
async def test_a_freeze_only_affects_its_own_account(stub):
    compiler, evaluator = stub
    evaluator.rules = [make_ctx(decision="DECLINE", reason="ACCOUNT_TAKEOVER",
                                freeze=True,
                                cond={"fact": "event.amount", "op": "gte",
                                      "value": 10000})]
    n, _ = await create_night(start_event())
    await n.process(transfer(2, 15000, acct="A-1"))
    assert n.accounts["A-1"].frozen is True
    assert n.accounts["A-2"].frozen is False
    # The other account still works.
    _, body = await n.process(transfer(3, 15000, acct="A-2", cp="X-2"))
    assert body["decision"] == "DECLINE"
    assert body["actions"] == [{"type": "FREEZE", "account_id": "A-2"}]


@pytest.mark.asyncio
async def test_a_hold_is_not_a_freeze(stub):
    compiler, evaluator = stub
    evaluator.rules = [make_ctx(decision="HOLD", reason="ACCOUNT_TAKEOVER",
                                cond={"fact": "event.amount", "op": "gte",
                                      "value": 10000})]
    n, _ = await create_night(start_event())
    await n.process(transfer(2, 15000))
    assert n.accounts["A-1"].frozen is False
    # A held event does not freeze anything.
    _, body = await n.process(transfer(3, 15000))
    assert body["decision"] == "HOLD"
    assert body["actions"] == []


@pytest.mark.asyncio
async def test_the_amount_is_a_whole_positive_integer(stub):
    n, _ = await create_night(start_event())
    _, body = await n.process(transfer(2, 1))
    assert body["balance_after"] == 99999


@pytest.mark.asyncio
async def test_the_balance_is_available_not_the_opening_balance(stub):
    n, _ = await create_night(start_event())
    await n.process(salary(2, 5000))
    _, body = await n.process(transfer(3, 1000))
    assert body["balance_after"] == 104000
