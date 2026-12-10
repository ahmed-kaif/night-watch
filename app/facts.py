# Facts: resolve one keyword of the rule language for the current event, and
# build the `facts` object of a money-event response (SPEC section 8).
# Convention: None means "missing or null".
from datetime import date, datetime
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
    if keyword not in BUILTINS or evt.get("type") not in MONEY_OUT:
        return None
    if keyword == "account.balance":
        return ctx.balance_before
    if keyword == "txn.hour":
        return dhaka_hour(evt["ts"])
    if keyword == "txn.geo_is_home":
        # Only TRANSFER and MFS_CASHOUT carry a geo; on other types it is an ignored extra field.
        geo = evt.get("geo") if evt["type"] in ("TRANSFER", "MFS_CASHOUT") else None
        return geo == evt["customer"]["home_geo"] if type(geo) is str else None
    if keyword == "txn.amount_pct_of_monthly_avg":
        return evt["amount"] * 100 // max(1, evt["customer"]["avg_monthly_out"])
    if evt["type"] != "TRANSFER":
        return None
    payee = evt["counterparty"]
    if keyword == "counterparty.is_new":
        return payee["first_seen"] is None
    if keyword == "counterparty.first_seen_days":
        if payee["first_seen"] is None:
            return None
        return days_between(payee["first_seen"], dhaka_date(evt["ts"]))
    if keyword == "counterparty.confirmed_fraud":
        return payee["account_id"] in ctx.confirmed_fraud
    if keyword == "counterparty.mins_since_beneficiary_add":
        # Latest earlier add of this payee by this customer; history is in seq order.
        for past in reversed(ctx.history):
            if (past.get("type") == "BENEFICIARY_ADD"
                    and past["customer"]["id"] == evt["customer"]["id"]
                    and past["beneficiary"]["account_id"] == payee["account_id"]):
                return (ts_sec(evt["ts"]) - ts_sec(past["ts"])) // 60
    return None


# Temporary copies of PLAN section 2.1 timeutil.py helpers: replace with
# `from app.timeutil import ...` once P2's timeutil.py lands. ts is always +06:00.
def dhaka_hour(ts: str) -> int:
    return int(ts[11:13])


def dhaka_date(ts: str) -> str:
    return ts[:10]


def ts_sec(ts: str) -> int:
    return int(datetime.fromisoformat(ts).timestamp())


def days_between(d1: str, d2: str) -> int:  # d2 - d1, YYYY-MM-DD
    return (date.fromisoformat(d2) - date.fromisoformat(d1)).days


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
