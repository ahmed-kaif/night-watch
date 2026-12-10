# Evaluator: run a compiled ruleset against one money-out event (SPEC section 7).
import logging
import os
import unicodedata
from dataclasses import dataclass
from typing import Any, Callable

from app.facts import collect_facts, get_fact

log = logging.getLogger(__name__)

SEVERITY = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}


@dataclass
class Ctx:
    evt: dict
    history: list[dict]            # earlier processed events of this night, seq order (excludes evt)
    balance_before: int            # available balance of evt["account_id"] before this event
    confirmed_fraud: set[str]      # payee account ids with FRAUD verdict
    feature: Callable[[str], Any]  # P2's features bound to (evt, history); missing = None


def json_type(x: Any) -> str:
    # Temporary copy of PLAN section 2.1: replace with `from app.jsontypes import json_type`
    # once P1's jsontypes.py lands. bool is a subclass of int in Python: check it first.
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


def eval_cond(cond: dict, ctx: Ctx) -> bool:
    if "all" in cond:
        return all(eval_cond(c, ctx) for c in cond["all"])
    if "any" in cond:
        return any(eval_cond(c, ctx) for c in cond["any"])
    if "not" in cond:
        return not eval_cond(cond["not"], ctx)

    fact = get_fact(cond["fact"], ctx)
    op, value = cond["op"], cond.get("value")
    if op == "is_missing":
        return fact is None
    if fact is None:
        return False
    if op in ("eq", "neq"):
        if json_type(fact) != json_type(value):
            return False
        return fact == value if op == "eq" else fact != value
    if op in ("gt", "gte", "lt", "lte"):
        if json_type(fact) != "number" or json_type(value) != "number":
            return False
        if op == "gt":
            return fact > value
        if op == "gte":
            return fact >= value
        if op == "lt":
            return fact < value
        return fact <= value
    if op in ("in", "not_in"):
        kind = json_type(fact)
        if type(value) is not list or kind in ("array", "object"):
            return False  # rule values are scalar lists: a list or object fact is the wrong type
        same_type = [el for el in value if json_type(el) == kind]
        if value and not same_type:
            return False  # fact type matches no element: wrong type, false for in and not_in (SPEC 7)
        found = fact in same_type
        return found if op == "in" else not found
    if op == "contains_any":
        if json_type(fact) != "string" or type(value) is not list:
            return False
        text = _nfc_lower(fact)
        return any(json_type(el) == "string" and _nfc_lower(el) in text for el in value)
    return False


def _nfc_lower(s: str) -> str:
    return unicodedata.normalize("NFC", s).lower()


def _combine_decisions(decisions: list[str]) -> str:
    """Multi-match policy (SPEC open question 1), chosen by MULTI_POLICY (PLAN 5.3).

    severe (default, also for an unknown value): DECLINE > HOLD > APPROVE.
    first / last: the decision of the first / last matched rule in evaluation order.
    """
    policy = os.environ.get("MULTI_POLICY", "severe")
    if policy == "first":
        return decisions[0]
    if policy == "last":
        return decisions[-1]
    if policy != "severe":
        log.warning("unknown MULTI_POLICY %r: using severe", policy)
    return max(decisions, key=SEVERITY.__getitem__)


def evaluate_ruleset(ruleset: dict, ctx: Ctx) -> dict:
    matched = []
    for rule in ruleset["rules"]:  # already sorted by (priority, id)
        if not rule["enabled"]:
            continue
        if eval_cond(rule["when"], ctx):
            matched.append(rule)
            if rule["stop"]:
                break

    if matched:
        decision = _combine_decisions([r["then"]["decision"] for r in matched])
        reasons = []
        for r in matched:
            reason = r["then"]["reason"]
            if reason != "NONE" and reason not in reasons:
                reasons.append(reason)
        reasons = reasons or ["NONE"]
    else:
        decision = ruleset["default"]["decision"]
        reasons = [ruleset["default"]["reason"]]

    return {
        "decision": decision,
        "reason_codes": reasons,
        "matched_rules": [r["id"] for r in matched],
        "freeze_requested": any(r["then"]["decision"] == "DECLINE" and r["then"]["freeze"] for r in matched),
        "facts": collect_facts(ruleset, ctx),
    }
