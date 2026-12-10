# Evaluator: run a compiled ruleset against one money-out event (SPEC section 7).
from dataclasses import dataclass
from typing import Any, Callable

from app.facts import collect_facts, get_fact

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
    return False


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
        # Multi-match policy (SPEC open question 1): most severe decision wins.
        decision = max((r["then"]["decision"] for r in matched), key=SEVERITY.__getitem__)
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
