# Built-in facts, event paths and the facts object (SPEC section 8), tested
# through the evaluator seam: compiled ruleset + context in, result out.
import copy

from app.evaluator import Ctx, evaluate_ruleset
from tests.night0_brain import SEQ6

BUILTINS = [
    "account.balance",
    "txn.hour",
    "txn.geo_is_home",
    "txn.amount_pct_of_monthly_avg",
    "counterparty.is_new",
    "counterparty.first_seen_days",
    "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
]
TRANSFER_ONLY = [
    "counterparty.is_new",
    "counterparty.first_seen_days",
    "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
]

CUSTOMER = {
    "id": "C-113", "segment": "SALARIED", "age_band": "26-35", "avg_monthly_out": 30000,
    "home_geo": "Rajshahi", "account_age_days": 1460, "last_active_days": 1,
}


def rule(rid: str, when: dict, enabled: bool = True, stop: bool = False, decision: str = "HOLD") -> dict:
    return {
        "id": rid, "priority": 10, "enabled": enabled, "when": when,
        "then": {"decision": decision, "reason": "NONE", "freeze": False}, "stop": stop,
    }


def ruleset(*rules: dict) -> dict:
    return {"default": {"decision": "APPROVE", "reason": "NONE"}, "rules": list(rules)}


def reads(*keywords: str) -> dict:
    """A ruleset with one enabled rule that reads every keyword (never matches)."""
    when = {"all": [{"fact": k, "op": "is_missing"} for k in keywords] + [{"any": []}]}
    return ruleset(rule("R-1", when))


def ctx_for(evt: dict, history=(), balance: int = 80000, confirmed_fraud=frozenset()) -> Ctx:
    return Ctx(evt=evt, history=list(history), balance_before=balance,
               confirmed_fraud=set(confirmed_fraud), feature=lambda name: None)


def transfer(**changes) -> dict:
    evt = copy.deepcopy(SEQ6["event"])
    evt.update(changes)
    return evt


def event(evt_type: str, **fields) -> dict:
    return {"session_id": "S-1", "seq": 9, "ts": "2026-12-10T23:20:00+06:00", "type": evt_type,
            "customer": CUSTOMER, "account_id": "A-113", "amount": 15000, **fields}


def facts(evt: dict, rules: dict | None = None, history=(), balance: int = 80000,
          confirmed_fraud=frozenset()) -> dict:
    ctx = ctx_for(evt, history, balance, confirmed_fraud)
    return evaluate_ruleset(rules or reads(*BUILTINS), ctx)["facts"]


def beneficiary_add(seq: int, ts: str, payee: str = "X-771", customer_id: str = "C-113") -> dict:
    return {"session_id": "S-1", "seq": seq, "ts": ts, "type": "BENEFICIARY_ADD",
            "customer": {**CUSTOMER, "id": customer_id},
            "beneficiary": {"account_id": payee, "bank": "Eastern Bank", "name": "Rakib Traders"}}


# --- money-out built-ins ----------------------------------------------------

def test_money_out_builtins_on_a_transfer():
    f = facts(transfer())  # 15000 at 23:20 from Dhaka, home Rajshahi, avg 30000

    assert f["account.balance"] == 80000
    assert f["txn.hour"] == 23
    assert f["txn.geo_is_home"] is False
    assert f["txn.amount_pct_of_monthly_avg"] == 50


def test_geo_is_home_true_when_geo_matches():
    assert facts(transfer(geo="Rajshahi"))["txn.geo_is_home"] is True


def test_amount_pct_rounds_down_and_guards_zero_average():
    customer = {**CUSTOMER, "avg_monthly_out": 7}
    assert facts(transfer(amount=10, customer=customer))["txn.amount_pct_of_monthly_avg"] == 142

    customer = {**CUSTOMER, "avg_monthly_out": 0}
    assert facts(transfer(amount=15000, customer=customer))["txn.amount_pct_of_monthly_avg"] == 1500000


def test_hour_is_dhaka_hour_of_ts():
    assert facts(transfer(ts="2026-12-11T00:05:00+06:00"))["txn.hour"] == 0


def test_money_out_builtins_on_other_money_out_types():
    for evt in (
        event("MFS_CASHOUT", agent_id="AG-1", geo="Rajshahi"),
        event("CARD_TXN", card_id="K-1", merchant={"id": "M", "category": "x", "country": "BD"},
              entry_mode="POS"),
        event("BILL_PAY", biller_category="UTILITY"),
    ):
        f = facts(evt)
        assert f["account.balance"] == 80000, evt["type"]
        assert f["txn.hour"] == 23, evt["type"]
        assert f["txn.amount_pct_of_monthly_avg"] == 50, evt["type"]
        assert all(f[k] is None for k in TRANSFER_ONLY), evt["type"]

    assert facts(event("MFS_CASHOUT", agent_id="AG-1", geo="Rajshahi"))["txn.geo_is_home"] is True


def test_geo_is_home_missing_on_money_out_without_geo():
    assert facts(event("BILL_PAY", biller_category="UTILITY"))["txn.geo_is_home"] is None
    assert facts(transfer(geo=None))["txn.geo_is_home"] is None


def test_geo_is_home_ignores_extra_geo_on_types_without_one():
    card = event("CARD_TXN", card_id="K-1", merchant={"id": "M", "category": "x", "country": "BD"},
                 entry_mode="POS", geo="Rajshahi")
    assert facts(card)["txn.geo_is_home"] is None


def test_all_builtins_missing_on_non_money_out_events():
    for evt in (event("SALARY_CREDIT", source="ACME"), event("LOGIN", device_id="D", geo="Dhaka", success=True)):
        f = facts(evt)
        assert f == {k: None for k in BUILTINS}, evt["type"]


# --- transfer-only built-ins ------------------------------------------------

def test_new_payee():
    assert facts(transfer())["counterparty.is_new"] is True
    cp = {**SEQ6["event"]["counterparty"], "first_seen": "2026-01-01"}
    assert facts(transfer(counterparty=cp))["counterparty.is_new"] is False


def test_first_seen_days_missing_when_first_seen_null():
    assert facts(transfer())["counterparty.first_seen_days"] is None


def test_first_seen_days_counts_dhaka_calendar_days():
    cp = {**SEQ6["event"]["counterparty"], "first_seen": "2026-12-01"}
    assert facts(transfer(counterparty=cp))["counterparty.first_seen_days"] == 9


def test_first_seen_days_across_a_dhaka_date_boundary():
    # 00:10 Dhaka on Dec 11 is still Dec 10 in UTC: the Dhaka date counts.
    cp = {**SEQ6["event"]["counterparty"], "first_seen": "2026-12-10"}
    late = transfer(counterparty=cp, ts="2026-12-10T23:59:59+06:00")
    early = transfer(counterparty=cp, ts="2026-12-11T00:10:00+06:00")

    assert facts(late)["counterparty.first_seen_days"] == 0
    assert facts(early)["counterparty.first_seen_days"] == 1


def test_confirmed_fraud():
    assert facts(transfer())["counterparty.confirmed_fraud"] is False
    assert facts(transfer(), confirmed_fraud={"X-771"})["counterparty.confirmed_fraud"] is True
    assert facts(transfer(), confirmed_fraud={"X-999"})["counterparty.confirmed_fraud"] is False


def test_mins_since_beneficiary_add_missing_when_never_added():
    other = [beneficiary_add(2, "2026-12-10T23:00:00+06:00", payee="X-999"),
             beneficiary_add(3, "2026-12-10T23:01:00+06:00", customer_id="C-999")]
    assert facts(transfer(), history=other)["counterparty.mins_since_beneficiary_add"] is None


def test_mins_since_beneficiary_add_uses_latest_add_and_rounds_down():
    history = [
        beneficiary_add(2, "2026-12-10T22:00:00+06:00"),
        beneficiary_add(3, "2026-12-10T23:05:01+06:00"),  # latest: 14 min 59 s before 23:20:00
        beneficiary_add(4, "2026-12-10T23:10:00+06:00", payee="X-999"),
        beneficiary_add(5, "2026-12-10T23:15:00+06:00", customer_id="C-999"),
    ]
    assert facts(transfer(), history=history)["counterparty.mins_since_beneficiary_add"] == 14


def test_mins_since_beneficiary_add_across_midnight():
    history = [beneficiary_add(2, "2026-12-10T23:58:00+06:00")]
    evt = transfer(ts="2026-12-11T00:03:30+06:00")
    assert facts(evt, history=history)["counterparty.mins_since_beneficiary_add"] == 5


# --- event dotted paths -----------------------------------------------------

def test_event_paths_absent_or_null_are_missing_empty_string_present():
    rs = ruleset(rule("R-1", {"fact": "event.memo", "op": "eq", "value": ""}))

    def decide(evt):
        return evaluate_ruleset(rs, ctx_for(evt))["decision"]

    assert decide(transfer(memo="")) == "HOLD"
    assert decide(transfer(memo=None)) == "APPROVE"
    evt = transfer()
    del evt["memo"]
    assert decide(evt) == "APPROVE"


def test_event_paths_missing_checks():
    def missing(path, evt):
        rs = ruleset(rule("R-1", {"fact": path, "op": "is_missing"}))
        return evaluate_ruleset(rs, ctx_for(evt))["decision"] == "HOLD"

    evt = transfer(memo="", tags=["a", "b"])
    assert not missing("event.memo", evt)
    assert not missing("event.counterparty.bank", evt)
    assert missing("event.counterparty.first_seen", evt)  # null
    assert missing("event.counterparty.nope", evt)
    assert missing("event.amount.value", evt)  # path through a number
    assert missing("event.tags.0", evt)  # lists are not addressable


# --- the facts object -------------------------------------------------------

def test_facts_object_rules_after_stop_disabled_event_fields_unknown_names():
    rs = ruleset(
        rule("R-1", {"fact": "event.amount", "op": "gte", "value": 1}, stop=True, decision="DECLINE"),
        rule("R-2", {"all": [
            {"fact": "account.balance", "op": "gt", "value": 0},
            {"fact": "unknown:risk_score", "op": "gt", "value": 5},
            {"fact": "f.failed_logins_15m", "op": "gte", "value": 1},
            {"not": {"fact": "txn.geo_is_home", "op": "eq", "value": True}},
        ]}),
        rule("R-3", {"fact": "txn.hour", "op": "gte", "value": 0}, enabled=False),
        rule("R-4", {"any": [
            {"fact": "account.balance", "op": "lt", "value": 0},
            {"fact": "counterparty.first_seen_days", "op": "lt", "value": 3},
        ]}),
    )

    r = evaluate_ruleset(rs, ctx_for(transfer()))

    assert r["matched_rules"] == ["R-1"]
    assert r["facts"] == {
        "account.balance": 80000,
        "txn.geo_is_home": False,
        "counterparty.first_seen_days": None,
    }
    assert list(r["facts"]) == ["account.balance", "txn.geo_is_home", "counterparty.first_seen_days"]
