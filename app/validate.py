"""Shape and type validation for POST /decide.

Returns the first problem found, as a `(status, body)` tuple, or `None` when
the event is well formed. No session knowledge here: `UNKNOWN_SESSION` and
`UNKNOWN_ACCOUNT` are decided by the sequencer (PLAN.md §3.2).

Check order (first hit wins):
  1. envelope present      -> MISSING_FIELD
  2. known type            -> UNKNOWN_TYPE
  3. required fields       -> MISSING_FIELD
  4. types / values        -> INVALID_FIELD
"""

import re
from datetime import date, datetime

from .jsontypes import is_bool, is_int, is_str

# Result shape used across the app: (status, body)
Result = tuple[int, dict]

TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

EVENT_TYPES = (
    "SESSION_START",
    "SESSION_END",
    "RULES_UPDATE",
    "LOGIN",
    "DEVICE_CHANGE",
    "SIM_SWAP",
    "PASSWORD_RESET",
    "BENEFICIARY_ADD",
    "ANALYST_VERDICT",
    "TRANSFER",
    "MFS_CASHOUT",
    "CARD_TXN",
    "BILL_PAY",
    "SALARY_CREDIT",
    "REMITTANCE_IN",
)

RAILS = ("NPSB", "BEFTN", "RTGS", "INTERNAL")
ENTRY_MODES = ("ONLINE", "POS")
VERDICTS = ("FRAUD", "LEGIT")
SEGMENTS = ("STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL")
AGE_BANDS = ("18-25", "26-35", "36-45", "46-59", "60+")

ENVELOPE_FIELDS = ("session_id", "seq", "type", "ts", "received_at")

# Required fields per type (SPEC §3). `memo` is always optional.
TYPE_FIELDS = {
    "SESSION_START": ("config",),
    "SESSION_END": (),
    "RULES_UPDATE": ("rules",),
    "LOGIN": ("customer", "device_id", "geo", "success"),
    "DEVICE_CHANGE": ("customer", "old_device_id", "new_device_id"),
    "SIM_SWAP": ("customer",),
    "PASSWORD_RESET": ("customer", "device_id", "method"),
    "BENEFICIARY_ADD": ("customer", "beneficiary"),
    "ANALYST_VERDICT": ("ref_seq", "verdict"),
    "TRANSFER": (
        "customer",
        "account_id",
        "amount",
        "rail",
        "device_id",
        "geo",
        "counterparty",
    ),
    "MFS_CASHOUT": ("customer", "account_id", "amount", "agent_id", "geo"),
    "CARD_TXN": ("customer", "account_id", "amount", "card_id", "merchant", "entry_mode"),
    "BILL_PAY": ("customer", "account_id", "amount", "biller_category"),
    "SALARY_CREDIT": ("customer", "account_id", "amount", "source"),
    "REMITTANCE_IN": ("customer", "account_id", "amount", "source_country"),
}

CUSTOMER_FIELDS = (
    "id",
    "segment",
    "age_band",
    "account_age_days",
    "last_active_days",
    "avg_monthly_out",
    "home_geo",
)
COUNTERPARTY_FIELDS = ("account_id", "bank", "name")
BENEFICIARY_FIELDS = ("account_id", "bank", "name")
MERCHANT_FIELDS = ("id", "category", "country")
CONFIG_FIELDS = (
    "night_start",
    "night_end",
    "hold_capacity_per_hour",
    "gap_timeout_ms",
    "accounts",
    "rules",
)

# Block fields that must be objects.
BLOCK_FIELDS = ("customer", "counterparty", "merchant", "beneficiary", "config")

# Plain string fields.
STR_FIELDS = {
    "account_id",
    "device_id",
    "geo",
    "agent_id",
    "card_id",
    "method",
    "source",
    "source_country",
    "biller_category",
    "old_device_id",
    "new_device_id",
    "id",
    "bank",
    "name",
    "home_geo",
    "biller_category",
}


def _err(code: str, status: int = 400) -> Result:
    return (status, {"error": code})


MISSING = lambda: _err("MISSING_FIELD")
INVALID = lambda: _err("INVALID_FIELD")


def _missing(obj: dict, key: str) -> bool:
    """Field absent or explicitly null."""
    return key not in obj or obj[key] is None


def _valid_ts(v) -> bool:
    if not is_str(v) or not TS_RE.match(v):
        return False
    try:
        datetime.fromisoformat(v)
    except ValueError:
        return False
    return True


def _valid_date(v) -> bool:
    if not is_str(v) or not DATE_RE.match(v):
        return False
    try:
        date.fromisoformat(v)
    except ValueError:
        return False
    return True


def _check_customer(c: dict) -> Result | None:
    if type(c) is not dict:
        return INVALID()
    for f in CUSTOMER_FIELDS:
        if _missing(c, f):
            return MISSING()
    if c["segment"] not in SEGMENTS:
        return INVALID()
    if c["age_band"] not in AGE_BANDS:
        return INVALID()
    for f in ("account_age_days", "last_active_days", "avg_monthly_out"):
        if not is_int(c[f]) or c[f] < 0:
            return INVALID()
    if not is_str(c["id"]) or not is_str(c["home_geo"]):
        return INVALID()
    return None


def _check_counterparty(cp: dict) -> Result | None:
    if type(cp) is not dict:
        return INVALID()
    for f in COUNTERPARTY_FIELDS:
        if _missing(cp, f):
            return MISSING()
    # The key itself must be present; the value may be null.
    if "first_seen" not in cp:
        return MISSING()
    for f in COUNTERPARTY_FIELDS:
        if not is_str(cp[f]):
            return INVALID()
    fs = cp["first_seen"]
    if fs is not None and not _valid_date(fs):
        return INVALID()
    return None


def _check_beneficiary(b: dict) -> Result | None:
    if type(b) is not dict:
        return INVALID()
    for f in BENEFICIARY_FIELDS:
        if _missing(b, f):
            return MISSING()
    for f in BENEFICIARY_FIELDS:
        if not is_str(b[f]):
            return INVALID()
    return None


def _check_merchant(m: dict) -> Result | None:
    if type(m) is not dict:
        return INVALID()
    for f in MERCHANT_FIELDS:
        if _missing(m, f):
            return MISSING()
    for f in MERCHANT_FIELDS:
        if not is_str(m[f]):
            return INVALID()
    return None


def _check_config(cfg: dict) -> Result | None:
    if type(cfg) is not dict:
        return INVALID()
    for f in CONFIG_FIELDS:
        if _missing(cfg, f):
            return MISSING()
    for f in ("night_start", "night_end"):
        if not _valid_ts(cfg[f]):
            return INVALID()
    for f in ("hold_capacity_per_hour", "gap_timeout_ms"):
        if not is_int(cfg[f]) or cfg[f] < 0:
            return INVALID()
    accounts = cfg["accounts"]
    if type(accounts) is not list:
        return INVALID()
    for a in accounts:
        if type(a) is not dict:
            return INVALID()
        if _missing(a, "account_id") or _missing(a, "customer_id") or _missing(a, "balance"):
            return MISSING()
        if not is_str(a["account_id"]) or not is_str(a["customer_id"]):
            return INVALID()
        if not is_int(a["balance"]):
            return INVALID()
    if type(cfg["rules"]) is not dict:
        return INVALID()
    return None


def _check_ruleset(rules) -> Result | None:
    """A ruleset must be a dict with a `default` and a `rules` list."""
    if type(rules) is not dict:
        return INVALID()
    if "default" not in rules or "rules" not in rules:
        return MISSING()
    d = rules["default"]
    if type(d) is not dict:
        return INVALID()
    if _missing(d, "decision") or _missing(d, "reason"):
        return MISSING()
    if not is_str(d["decision"]) or not is_str(d["reason"]):
        return INVALID()
    rl = rules["rules"]
    if type(rl) is not list:
        return INVALID()
    for r in rl:
        if type(r) is not dict:
            return INVALID()
        for f in ("id", "priority", "enabled", "text"):
            if _missing(r, f):
                return MISSING()
        if not is_str(r["id"]) or not is_str(r["text"]):
            return INVALID()
        if not is_int(r["priority"]):
            return INVALID()
        if not is_bool(r["enabled"]):
            return INVALID()
    return None


def validate_shape(evt: dict) -> Result | None:
    """Validate an event envelope and its per-type fields.

    Returns `None` when valid, otherwise the `(status, body)` error to send.
    """
    # 1. Envelope present.
    for f in ENVELOPE_FIELDS:
        if _missing(evt, f):
            return MISSING()

    # 2. Known type.
    etype = evt["type"]
    if not is_str(etype) or etype not in EVENT_TYPES:
        return _err("UNKNOWN_TYPE")

    # 3. Required fields of the type.
    for f in TYPE_FIELDS[etype]:
        if _missing(evt, f):
            return MISSING()

    # 4. Types and values.
    if not is_str(evt["session_id"]):
        return INVALID()
    if not is_int(evt["seq"]) or evt["seq"] < 1:
        return INVALID()
    if not _valid_ts(evt["ts"]) or not _valid_ts(evt["received_at"]):
        return INVALID()

    for f in ("customer", "counterparty", "merchant", "beneficiary", "config"):
        if f in evt and evt[f] is not None and type(evt[f]) is not dict:
            return INVALID()

    if "memo" in evt and evt["memo"] is not None and not is_str(evt["memo"]):
        return INVALID()

    for f in STR_FIELDS:
        if f in evt and evt[f] is not None and not is_str(evt[f]):
            return INVALID()

    if "amount" in evt and evt["amount"] is not None:
        if not is_int(evt["amount"]) or evt["amount"] <= 0:
            return INVALID()

    if "success" in evt and evt["success"] is not None and not is_bool(evt["success"]):
        return INVALID()

    if "rail" in evt and evt["rail"] is not None and evt["rail"] not in RAILS:
        return INVALID()
    if "entry_mode" in evt and evt["entry_mode"] is not None and evt["entry_mode"] not in ENTRY_MODES:
        return INVALID()
    if "verdict" in evt and evt["verdict"] is not None and evt["verdict"] not in VERDICTS:
        return INVALID()
    if "ref_seq" in evt and evt["ref_seq"] is not None:
        if not is_int(evt["ref_seq"]) or evt["ref_seq"] < 1:
            return INVALID()

    if "customer" in evt and evt["customer"] is not None:
        bad = _check_customer(evt["customer"])
        if bad:
            return bad
    if "counterparty" in evt and evt["counterparty"] is not None:
        bad = _check_counterparty(evt["counterparty"])
        if bad:
            return bad
    if "beneficiary" in evt and evt["beneficiary"] is not None:
        bad = _check_beneficiary(evt["beneficiary"])
        if bad:
            return bad
    if "merchant" in evt and evt["merchant"] is not None:
        bad = _check_merchant(evt["merchant"])
        if bad:
            return bad
    if "config" in evt and evt["config"] is not None:
        bad = _check_config(evt["config"])
        if bad:
            return bad

    if etype == "RULES_UPDATE":
        bad = _check_ruleset(evt["rules"])
        if bad:
            return bad

    return None
