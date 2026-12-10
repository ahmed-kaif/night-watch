from app.evaluator import Ctx, evaluate_ruleset
from app.explain import explain
from tests.night0_brain import HISTORY_BEFORE_SEQ6, R2_COMPILED, SEQ6, SEQ6_FEATURES


def seq6_ctx() -> Ctx:
    return Ctx(
        evt=SEQ6["event"],
        history=HISTORY_BEFORE_SEQ6,
        balance_before=80000,
        confirmed_fraud=set(),
        feature=lambda name: SEQ6_FEATURES.get(name),
    )


def test_night0_seq6_holds_by_ato_03():
    r = evaluate_ruleset(R2_COMPILED, seq6_ctx())

    assert r["decision"] == "HOLD"
    assert r["reason_codes"] == ["ACCOUNT_TAKEOVER"]
    assert r["matched_rules"] == ["R-ATO-03"]
    assert r["freeze_requested"] is False


def test_night0_seq6_facts_are_the_four_published_values():
    r = evaluate_ruleset(R2_COMPILED, seq6_ctx())

    assert r["facts"] == SEQ6["body"]["facts"]
    assert list(r["facts"]) == list(SEQ6["body"]["facts"])


def test_night0_seq6_explanation():
    r = evaluate_ruleset(R2_COMPILED, seq6_ctx())

    line = explain(r["decision"], r["reason_codes"], r["matched_rules"], r["facts"])

    assert line == SEQ6["body"]["explanation"]


def test_no_match_gives_default():
    ctx = seq6_ctx()
    ctx.feature = lambda name: None  # no SIM swap, no failed logins

    r = evaluate_ruleset(R2_COMPILED, ctx)

    assert r["decision"] == "APPROVE"
    assert r["reason_codes"] == ["NONE"]
    assert r["matched_rules"] == []
    assert r["freeze_requested"] is False
    assert r["facts"] == {
        "f.mins_since_sim_swap": None,
        "counterparty.is_new": True,
        "f.out_count_10m": None,
        "f.failed_logins_45m": None,
    }


def test_matching_stop_rule_ends_evaluation_and_requests_freeze():
    ctx = seq6_ctx()
    ctx.feature = lambda name: {**SEQ6_FEATURES, "f.out_count_10m": 1}.get(name)

    r = evaluate_ruleset(R2_COMPILED, ctx)

    assert r["decision"] == "DECLINE"
    assert r["matched_rules"] == ["R-ATO-02"]
    assert r["freeze_requested"] is True
    assert "f.failed_logins_45m" in r["facts"]  # facts include rules after a stop


def test_explain_default_and_system_code():
    assert explain("APPROVE", ["NONE"], [], {}) == "APPROVE by default."
    assert explain("DECLINE", ["ACCOUNT_FROZEN"], [], {}) == "DECLINE: ACCOUNT_FROZEN."
