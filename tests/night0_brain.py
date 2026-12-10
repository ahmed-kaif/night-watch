# Shared Night 0 data for the P3 (Brain) tests: rulesets as sent, the compiled
# form published in the rule language document, and the seq 6 transfer.
import copy
import json
from pathlib import Path

NIGHT0 = json.loads(
    (Path(__file__).resolve().parent.parent / "problem_set" / "Night_Watch_Night_0.json").read_text()
)
DELIVERIES = {d["event"]["seq"]: d for d in NIGHT0["deliveries"]}

R1 = DELIVERIES[1]["event"]["config"]["rules"]
R2 = DELIVERIES[5]["event"]["rules"]
SEQ6 = DELIVERIES[6]
HISTORY_BEFORE_SEQ6 = [DELIVERIES[s]["event"] for s in (1, 2, 3, 4, 5)]

# Rule language document, section 1.7 (R-2). "freeze" is always present in our
# compiled form; the document leaves it out when it is false.
ATO_02_COMPILED = {
    "when": {"all": [
        {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
        {"fact": "counterparty.is_new", "op": "eq", "value": True},
        {"any": [
            {"fact": "event.amount", "op": "gte", "value": 50000},
            {"fact": "f.out_count_10m", "op": "gte", "value": 1},
        ]},
    ]},
    "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True},
    "stop": True,
}
ATO_03_COMPILED = {
    "when": {"all": [
        {"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
        {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
    ]},
    "then": {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False},
    "stop": False,
}


def compiled(rule: dict, body: dict) -> dict:
    """Merge a ruleset rule's id / priority / enabled with its compiled body."""
    return {"id": rule["id"], "priority": rule["priority"], "enabled": rule["enabled"], **copy.deepcopy(body)}


R1_COMPILED = {
    "default": R1["default"],
    "rules": [compiled(R1["rules"][0], ATO_02_COMPILED)],
}
R2_COMPILED = {
    "default": R2["default"],
    "rules": [compiled(R2["rules"][0], ATO_02_COMPILED), compiled(R2["rules"][1], ATO_03_COMPILED)],
}

# Feature values P2's feature engine gives for seq 6 (SPEC section 11).
SEQ6_FEATURES = {"f.mins_since_sim_swap": 15, "f.out_count_10m": 0, "f.failed_logins_45m": 2}
