"""Every ``f.*`` feature of the keyword table (SPEC.md section 8).

One data-driven table and one generic engine. A feature is computed from the
night's history: every valid, non-duplicate event already processed, in seq
order, whatever decision it got.

The rules of the table (Rule Language section 1.6):

* A past event counts only if it has the same value as the current event at
  the feature's key. If the current event has no value there, the feature is
  missing. A past event with no value there never counts.
* "In the W minutes before this event (both ends included)" means its ``ts``
  lies in ``[t - W, t]``.
* Minutes "since" are whole minutes, rounded down.
* The current event counts only for the features marked ``incl``.
* Anything the table does not define counts as missing. Never invent it.
"""

from .timeutil import ts_sec

try:  # app/jsontypes.py is owned by P1; fall back so this module stands alone.
    from .jsontypes import is_int, json_type
except ImportError:  # pragma: no cover - only until P1 lands jsontypes.py

    def json_type(x):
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

    def is_int(x):
        return type(x) is int


# The four money-out event types. "Outgoing payments" in the desk's words.
OUT = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")

# How to read the key of an event. The key is the thing a past event must
# share with the current event to count.
KEY = {
    "account": lambda e: e.get("account_id"),
    "customer": lambda e: (e.get("customer") or {}).get("id"),
    "card": lambda e: e.get("card_id"),
    "device": lambda e: e.get("device_id"),
    "payee": lambda e: (e.get("counterparty") or {}).get("account_id"),
}


def _amt(e):
    return e.get("amount")


def _first_seen_missing(e):
    return (e.get("counterparty") or {}).get("first_seen") is None


def _big_amount(e):
    return is_int(_amt(e)) and _amt(e) >= 10000


def _small_amount(e):
    return is_int(_amt(e)) and _amt(e) <= 100


def _login_failed(e):
    return e.get("success") is False


def _login_ok(e):
    return e.get("success") is True


# Each feature: what is counted or measured, which event types count, the
# filter (if any), the key that is shared with the current event, the window in
# minutes (None = no window), and whether the current event counts too.
#
# kind:
#   count    number of matching past events (0 if none)
#   sum      sum of their amounts (0 if none)
#   max      largest of their amounts (missing if none)
#   distinct number of different values (values of different types differ)
#   latest   a field of the latest matching event (missing if none)
#   since    whole minutes since the latest matching event (missing if none)
F = {
    "f.agents_90m": dict(
        kind="distinct", of=lambda e: e.get("agent_id"),
        types=("MFS_CASHOUT",), key="account", win=90, incl=True),
    "f.bills_20m": dict(
        kind="count", types=("BILL_PAY",), key="account", win=20),
    "f.card_30m": dict(
        kind="count", types=("CARD_TXN",), key="card", win=30),
    "f.card_cnt_5m": dict(
        kind="count", types=("CARD_TXN",), key="card", win=5),
    "f.card_count_10m": dict(
        kind="count", types=("CARD_TXN",), key="card", win=10),
    "f.card_max_120m": dict(
        kind="max", types=("CARD_TXN",), key="card", win=120, incl=True),
    "f.card_max_30m": dict(
        kind="max", types=("CARD_TXN",), key="card", win=30),
    "f.card_txn_15m": dict(
        kind="count", types=("CARD_TXN",), key="card", win=15),
    "f.cash_count_60m": dict(
        kind="count", types=("MFS_CASHOUT",), key="customer", win=60),
    "f.cash_max_45m": dict(
        kind="max", types=("MFS_CASHOUT",), key="account", win=45),
    "f.cashouts_10m": dict(
        kind="count", types=("MFS_CASHOUT",), key="account", win=10),
    "f.cp_senders_30m": dict(
        kind="distinct", of=lambda e: e.get("account_id"),
        types=("TRANSFER",), key="payee", win=30, incl=True),
    "f.cust_amt_60m": dict(
        kind="sum", types=("TRANSFER", "LOGIN"), key="customer", win=60),
    "f.dev_big_60m": dict(
        kind="count", types=("TRANSFER", "MFS_CASHOUT"), key="device",
        win=60, filter=_big_amount),
    "f.dev_fail_30m": dict(
        kind="count", types=("LOGIN",), key="device", win=30,
        filter=_login_failed),
    "f.dev_people_60m": dict(
        kind="distinct", of=lambda e: (e.get("customer") or {}).get("id"),
        types=("LOGIN", "TRANSFER"), key="device", win=60),
    "f.devices_60m": dict(
        kind="distinct", of=lambda e: e.get("device_id"),
        types=("LOGIN",), key="customer", win=60),
    "f.failed_25m": dict(
        kind="count", types=("LOGIN",), key="customer", win=25,
        filter=_login_failed),
    "f.last_memo": dict(
        kind="latest", of=lambda e: e.get("memo"),
        types=("TRANSFER",), key="account"),
    "f.last_out_memo": dict(
        kind="latest", of=lambda e: e.get("memo"),
        types=("TRANSFER", "MFS_CASHOUT"), key="account"),
    "f.last_reset_method": dict(
        kind="latest", of=lambda e: e.get("method"),
        types=("PASSWORD_RESET",), key="customer"),
    "f.mins_since_device_change": dict(
        kind="since", types=("DEVICE_CHANGE",), key="customer"),
    "f.mins_since_fail": dict(
        kind="since", types=("LOGIN",), key="customer", filter=_login_failed),
    "f.mins_since_login": dict(
        kind="since", types=("LOGIN",), key="customer", filter=_login_ok),
    "f.mins_since_out": dict(
        kind="since", types=OUT, key="account"),
    "f.mins_since_reset": dict(
        kind="since", types=("PASSWORD_RESET",), key="customer"),
    "f.mins_since_sim_swap": dict(
        kind="since", types=("SIM_SWAP",), key="customer"),
    "f.new_device": dict(
        kind="latest", of=lambda e: e.get("new_device_id"),
        types=("DEVICE_CHANGE",), key="customer"),
    "f.out_cnt_60m": dict(
        kind="count", types=OUT, key="account", win=60),
    "f.out_new_sum_90m": dict(
        kind="sum", types=("TRANSFER",), key="account", win=90,
        filter=_first_seen_missing),
    "f.out_sum_30m_inc": dict(
        kind="sum", types=OUT, key="account", win=30, incl=True),
    "f.payers_60m": dict(
        kind="distinct", of=lambda e: e.get("account_id"),
        types=("TRANSFER",), key="payee", win=60),
    "f.senders_15m": dict(
        kind="distinct", of=lambda e: e.get("account_id"),
        types=("TRANSFER",), key="payee", win=15, incl=True),
    "f.senders_to_cp_60m": dict(
        kind="distinct", of=lambda e: e.get("account_id"),
        types=("TRANSFER",), key="payee", win=60, incl=True),
    "f.small_card_10m": dict(
        kind="count", types=("CARD_TXN",), key="card", win=10,
        filter=_small_amount),
    "f.tr_max_60m": dict(
        kind="max", types=("TRANSFER",), key="account", win=60),
}

# The keyword table defines one feature per listed window and no others.
for _n in (20, 30, 45, 60):
    F[f"f.failed_logins_{_n}m"] = dict(
        kind="count", types=("LOGIN",), key="customer", win=_n,
        filter=_login_failed)
for _n in (10, 15, 20, 25, 30):
    F[f"f.out_count_{_n}m"] = dict(
        kind="count", types=OUT, key="account", win=_n)
for _n in (15, 30, 60, 90):
    F[f"f.out_sum_{_n}m"] = dict(
        kind="sum", types=OUT, key="account", win=_n)


def _event_sec(e):
    """Epoch seconds of an event, cached on the event itself."""
    t = e.get("_t")
    if t is None:
        t = ts_sec(e["ts"])
        e["_t"] = t
    return t


def _candidates(evt, history, d, kv, t):
    """Past events that count for this feature, in seq order."""
    key_of = KEY[d["key"]]
    types = d["types"]
    win = d.get("win")
    low = t - win * 60 if win is not None else None
    flt = d.get("filter")
    incl = d.get("incl", False)

    out = []
    for e in history:
        if e.get("type") not in types:
            continue
        # A past event with no value at the key never counts.
        pv = key_of(e)
        if pv is None or (json_type(pv), pv) != (json_type(kv), kv):
            continue
        if flt is not None and not flt(e):
            continue
        if low is not None:
            et = _event_sec(e)
            if not (low <= et <= t):
                continue
        out.append(e)

    if incl:
        # The current event counts if it qualifies.
        if evt.get("type") in types:
            if flt is None or flt(evt):
                if low is None or low <= t <= t:
                    out.append(evt)
    return out


def compute_feature(name, evt, history, cache=None):
    """Value of feature ``name`` for ``evt``, or ``None`` if missing.

    ``history`` is every valid, non-duplicate event already processed in this
    night, in seq order, excluding ``evt`` itself.
    """
    if cache is not None and name in cache:
        return cache[name]

    value = _compute(name, evt, history)
    if cache is not None:
        cache[name] = value
    return value


def _compute(name, evt, history):
    d = F.get(name)
    if d is None:
        return None  # not in the keyword table: missing

    kv = KEY[d["key"]](evt)
    if kv is None:
        return None  # current event has no value at the key

    t = _event_sec(evt)
    cands = _candidates(evt, history, d, kv, t)

    kind = d["kind"]

    if kind == "count":
        return len(cands)

    if kind == "sum":
        total = 0
        for e in cands:
            a = _amt(e)
            if is_int(a):
                total += a
        return total

    if kind == "max":
        best = None
        for e in cands:
            a = _amt(e)
            if is_int(a) and (best is None or a > best):
                best = a
        return best

    if kind == "distinct":
        seen = set()
        for e in cands:
            v = d["of"](e)
            if v is None:
                continue
            seen.add((json_type(v), v))
        return len(seen)

    if kind == "latest":
        if not cands:
            return None
        return d["of"](cands[-1])

    if kind == "since":
        if not cands:
            return None
        return (t - _event_sec(cands[-1])) // 60

    return None
