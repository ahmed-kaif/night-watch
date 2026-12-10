# Facts: resolve one keyword of the rule language for the current event, and
# build the `facts` object of a money-event response (SPEC section 8).
# Convention: None means "missing or null".
from typing import Any

MONEY_OUT = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")

BUILTINS = {
    "account.balance",
    "txn.hour",
    "txn.geo_is_home",
    "txn.amount_pct_of_monthly_avg",
    "counterparty.is_new",
    "counterparty.first_seen_days",
    "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
}

# Every feature keyword of the table (SPEC section 8). P2 computes them; this
# set only decides which names belong in the facts object.
FEATURES = {
    "f.agents_90m", "f.bills_20m", "f.card_30m", "f.card_cnt_5m", "f.card_count_10m",
    "f.card_max_120m", "f.card_max_30m", "f.card_txn_15m", "f.cash_count_60m",
    "f.cash_max_45m", "f.cashouts_10m", "f.cp_senders_30m", "f.cust_amt_60m",
    "f.dev_big_60m", "f.dev_fail_30m", "f.dev_people_60m", "f.devices_60m",
    "f.failed_25m", "f.last_memo", "f.last_out_memo", "f.last_reset_method",
    "f.mins_since_device_change", "f.mins_since_fail", "f.mins_since_login",
    "f.mins_since_out", "f.mins_since_reset", "f.mins_since_sim_swap", "f.new_device",
    "f.out_cnt_60m", "f.out_new_sum_90m", "f.out_sum_30m_inc", "f.payers_60m",
    "f.senders_15m", "f.senders_to_cp_60m", "f.small_card_10m", "f.tr_max_60m",
    *(f"f.failed_logins_{n}m" for n in (20, 30, 45, 60)),
    *(f"f.out_count_{n}m" for n in (10, 15, 20, 25, 30)),
    *(f"f.out_sum_{n}m" for n in (15, 30, 60, 90)),
}

KNOWN = BUILTINS | FEATURES


def get_fact(keyword: str, ctx) -> Any:
    evt = ctx.evt
    if keyword.startswith("event."):
        return _event_path(evt, keyword[len("event."):])
    if keyword.startswith("f."):
        return ctx.feature(keyword) if keyword in FEATURES else None
    if keyword == "counterparty.is_new":
        if evt.get("type") != "TRANSFER":
            return None
        return (evt.get("counterparty") or {}).get("first_seen") is None
    return None


def _event_path(evt: dict, path: str) -> Any:
    value: Any = evt
    for step in path.split("."):
        if type(value) is not dict:
            return None
        value = value.get(step)
    return value


def fact_names(cond: dict, out: list[str]) -> None:
    """Append every fact keyword read by a condition, in reading order."""
    if "all" in cond or "any" in cond:
        for child in cond["all"] if "all" in cond else cond["any"]:
            fact_names(child, out)
    elif "not" in cond:
        fact_names(cond["not"], out)
    else:
        out.append(cond["fact"])


def collect_facts(ruleset: dict, ctx) -> dict:
    """Every table keyword read by an enabled rule, even after a stop."""
    names: list[str] = []
    for rule in ruleset["rules"]:
        if rule["enabled"]:
            fact_names(rule["when"], names)
    facts: dict = {}
    for name in names:
        if name in KNOWN and name not in facts:
            facts[name] = get_fact(name, ctx)
    return facts
