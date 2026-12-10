# Ticket 03: rule ordering, disabled rules, stop, default and the multi-match policy
# (SPEC section 7, Evaluation; open question 1; PLAN 5.3).
import asyncio
import json

import pytest

from app.compiler import compile_ruleset
from app.evaluator import Ctx, evaluate_ruleset

DEFAULT = {"decision": "APPROVE", "reason": "NONE"}
TRUE: dict = {"all": []}  # empty all: always matches
FALSE: dict = {"any": []}  # empty any: never matches


def rule(id: str, decision: str, reason: str = "NONE", *, when: dict = TRUE,
         stop: bool = False, enabled: bool = True, freeze: bool = False, priority: int = 10) -> dict:
    return {
        "id": id, "priority": priority, "enabled": enabled, "when": when,
        "then": {"decision": decision, "reason": reason, "freeze": freeze}, "stop": stop,
    }


def run(*rules: dict, default: dict = DEFAULT) -> dict:
    ctx = Ctx(evt={}, history=[], balance_before=0, confirmed_fraud=set(), feature=lambda name: None)
    return evaluate_ruleset({"default": default, "rules": list(rules)}, ctx)


def test_ties_on_priority_broken_by_id_codepoint_not_locale():
    # Locale order puts "R-é" before "R-z"; codepoint order (U+00E9 > U+007A) puts it after.
    text = "If anything at all, hold it as an account takeover."
    answer = json.dumps({"when": TRUE, "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER"}, "stop": False})

    async def llm(system: str, t: str) -> str:
        return answer

    ruleset = {
        "version": "T", "default": DEFAULT,
        "rules": [{"id": i, "priority": 10, "enabled": True, "text": text} for i in ("R-é", "R-z", "R-Z")],
    }
    out = asyncio.run(compile_ruleset(ruleset, llm=llm))

    assert [r["id"] for r in out["rules"]] == ["R-Z", "R-z", "R-é"]


def test_matched_rules_follow_evaluation_order():
    r = run(rule("A", "HOLD", "SCAM_BENEFICIARY"), rule("B", "HOLD", "MULE_ACCOUNT"))

    assert r["matched_rules"] == ["A", "B"]
    assert r["reason_codes"] == ["SCAM_BENEFICIARY", "MULE_ACCOUNT"]


def test_disabled_rule_never_matches():
    r = run(rule("A", "DECLINE", "ACCOUNT_TAKEOVER", enabled=False, stop=True, freeze=True))

    assert r["decision"] == "APPROVE"
    assert r["matched_rules"] == []
    assert r["freeze_requested"] is False


def test_matching_stop_rule_skips_later_matching_rules():
    r = run(rule("A", "HOLD", "MULE_ACCOUNT", stop=True), rule("B", "DECLINE", "ACCOUNT_TAKEOVER"))

    assert r["decision"] == "HOLD"
    assert r["matched_rules"] == ["A"]
    assert r["reason_codes"] == ["MULE_ACCOUNT"]


def test_non_matching_stop_rule_has_no_effect():
    r = run(rule("A", "HOLD", "MULE_ACCOUNT", when=FALSE, stop=True), rule("B", "DECLINE", "ACCOUNT_TAKEOVER"))

    assert r["decision"] == "DECLINE"
    assert r["matched_rules"] == ["B"]


def test_disabled_stop_rule_has_no_effect():
    r = run(rule("A", "HOLD", "MULE_ACCOUNT", stop=True, enabled=False), rule("B", "DECLINE", "ACCOUNT_TAKEOVER"))

    assert r["matched_rules"] == ["B"]


def test_no_match_gives_the_rulesets_own_default_decision_and_reason():
    r = run(rule("A", "DECLINE", "ACCOUNT_TAKEOVER", when=FALSE),
            default={"decision": "HOLD", "reason": "SCAM_BENEFICIARY"})

    assert r["decision"] == "HOLD"
    assert r["reason_codes"] == ["SCAM_BENEFICIARY"]
    assert r["matched_rules"] == []
    assert r["freeze_requested"] is False


def test_empty_ruleset_gives_default():
    r = run()

    assert (r["decision"], r["reason_codes"], r["matched_rules"]) == ("APPROVE", ["NONE"], [])


def test_default_policy_most_severe_wins():
    r = run(rule("A", "HOLD", "MULE_ACCOUNT"), rule("B", "DECLINE", "ACCOUNT_TAKEOVER"), rule("C", "APPROVE"))

    assert r["decision"] == "DECLINE"
    assert r["matched_rules"] == ["A", "B", "C"]


def test_reasons_deduplicated_none_removed_in_evaluation_order():
    r = run(
        rule("A", "APPROVE", "NONE"),
        rule("B", "HOLD", "MULE_ACCOUNT"),
        rule("C", "HOLD", "SCAM_BENEFICIARY"),
        rule("D", "DECLINE", "MULE_ACCOUNT"),
    )

    assert r["reason_codes"] == ["MULE_ACCOUNT", "SCAM_BENEFICIARY"]


def test_reasons_fall_back_to_none_when_every_match_has_none():
    r = run(rule("A", "APPROVE", "NONE"), rule("B", "HOLD", "NONE"))

    assert r["decision"] == "HOLD"
    assert r["reason_codes"] == ["NONE"]


THREE_MATCHES = (rule("A", "HOLD", "MULE_ACCOUNT"), rule("B", "DECLINE", "ACCOUNT_TAKEOVER"), rule("C", "APPROVE"))


@pytest.mark.parametrize("policy,decision", [("severe", "DECLINE"), ("first", "HOLD"), ("last", "APPROVE")])
def test_policy_switchable_by_environment(monkeypatch, policy, decision):
    monkeypatch.setenv("MULTI_POLICY", policy)

    r = run(*THREE_MATCHES)

    assert r["decision"] == decision
    # Only the decision depends on the policy; ids and reasons always list every match.
    assert r["matched_rules"] == ["A", "B", "C"]
    assert r["reason_codes"] == ["MULE_ACCOUNT", "ACCOUNT_TAKEOVER"]


def test_unknown_policy_falls_back_to_most_severe_with_a_warning(monkeypatch, caplog):
    monkeypatch.setenv("MULTI_POLICY", "random")

    assert run(*THREE_MATCHES)["decision"] == "DECLINE"
    assert "MULTI_POLICY" in caplog.text


def test_freeze_requested_when_matched_decline_rule_has_freeze():
    r = run(rule("A", "HOLD", "MULE_ACCOUNT"), rule("B", "DECLINE", "ACCOUNT_TAKEOVER", freeze=True))

    assert r["freeze_requested"] is True


def test_freeze_on_a_non_decline_rule_is_ignored():
    r = run(rule("A", "HOLD", "MULE_ACCOUNT", freeze=True))

    assert r["freeze_requested"] is False


def test_freeze_on_unmatched_or_disabled_decline_rule_is_ignored():
    r = run(
        rule("A", "DECLINE", "ACCOUNT_TAKEOVER", freeze=True, when=FALSE),
        rule("B", "DECLINE", "ACCOUNT_TAKEOVER", freeze=True, enabled=False),
        rule("C", "DECLINE", "ACCOUNT_TAKEOVER"),
    )

    assert r["decision"] == "DECLINE"
    assert r["freeze_requested"] is False


def test_freeze_requested_under_first_policy_even_when_decline_is_not_the_decision(monkeypatch):
    # PLAN 5.3: the evaluator reports any matched DECLINE rule with freeze, whatever the policy.
    # P2 applies the freeze only when the final decision is DECLINE (SPEC section 6, step 6).
    monkeypatch.setenv("MULTI_POLICY", "first")

    r = run(rule("A", "HOLD", "MULE_ACCOUNT"), rule("B", "DECLINE", "ACCOUNT_TAKEOVER", freeze=True))

    assert r["decision"] == "HOLD"
    assert r["freeze_requested"] is True
