# P3 ticket 07: the compiler translates unseen wording correctly.
#
# Calls the real LLM, so it is not part of the fast offline run (pytest.ini skips
# the "live" mark). Run on demand:  python -m pytest -m live tests/test_rephrasings.py
#
# Seam: English ruleset in, compiled ruleset out. Every case states the full
# expected body, so a compiled rule that adds or drops a said condition fails.
import asyncio
import os

import pytest

from app.compiler import compile_ruleset
from app.facts import KNOWN
from tests.night0_brain import ATO_02_COMPILED, ATO_03_COMPILED

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(not os.environ.get("LLM_API_KEY"), reason="LLM_API_KEY not set"),
]

OUT4 = "(transfers, MFS cash-outs, card payments or bill payments)"


def compile_body(text: str) -> dict | None:
    """Compile a one-rule ruleset with the real LLM; return the rule body or None (422)."""
    ruleset = {
        "version": "T",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [{"id": "R", "priority": 1, "enabled": True, "text": text}],
    }
    out = asyncio.run(compile_ruleset(ruleset))
    if out is None:
        return None
    rule = out["rules"][0]
    return {"when": rule["when"], "then": rule["then"], "stop": rule["stop"]}


def leaf(fact, op, value=None):
    return {"fact": fact, "op": op, "value": value}


def body(when, decision, reason, freeze=False, stop=False):
    return {"when": when, "then": {"decision": decision, "reason": reason, "freeze": freeze}, "stop": stop}


# ---- About 10 rephrasings of each Night 0 rule: identical compiled JSON ----

ATO_02_TEXTS = [
    # outcome first
    "Decline it as an account takeover, freeze the account and don't check any further rules when all of these are "
    "true: the customer's SIM was swapped 60 minutes ago or less, it's a transfer to a payee they have never paid "
    f"before, and either the amount is 50000 Taka or more or the account sent 1 or more outgoing payments {OUT4} in "
    "the 10 minutes before this one.",
    # spoken list, outcome last
    "Watch for three things: the customer's latest SIM swap was no more than 60 minutes ago; it's a transfer to a "
    "payee this customer has never paid before; and either the amount is at least 50000 Taka or the same account "
    f"already made at least 1 outgoing payment {OUT4} in the 10 minutes before this one. When all three hold, "
    "decline it as an account takeover and freeze the account, and don't check any further rules.",
    # two sentences, outcome in the middle
    "Decline it as an account takeover and freeze the account if the customer's SIM swap happened 60 minutes ago or "
    "less and this is a transfer to a payee the customer has never paid before, and on top of both of those either "
    f"the amount is 50000 Taka or more or the number of outgoing payments {OUT4} from the same account in the 10 "
    "minutes before this one is 1 or more. Don't check any further rules once that matches.",
    # stop said before the outcome
    "Don't check any further rules after this one matches. It matches when the customer's SIM was swapped 60 minutes "
    "ago or less, the transfer goes to a payee they have never paid before, and either the amount is at least 50000 "
    f"Taka or the account has sent at least 1 outgoing payment {OUT4} in the 10 minutes before this one. Then decline "
    "it as an account takeover and freeze the account.",
    # "both ... and ..." for the top-level group
    "If both the customer's SIM was swapped 60 minutes ago or less and it's a transfer to a never-before-paid payee, "
    "and also either the amount is 50000 Taka or more or the account made 1 or more outgoing payments "
    f"{OUT4} in the 10 minutes before this one, decline it as an account takeover, freeze the account, and don't "
    "check any further rules.",
    # minutes said from the other side
    "When no more than 60 minutes have passed since the customer's latest SIM swap, and the transfer goes to a payee "
    "this customer has never paid before, and either the amount is 50000 Taka or more or there was at least 1 "
    f"outgoing payment {OUT4} from the same account in the 10 minutes before this one: decline it as an account "
    "takeover and freeze the account. Don't check any further rules.",
    # "all of these" list with the "either" spelled as "any one of these"
    "Decline it as an account takeover and freeze the account when all of these hold: the customer's SIM was swapped "
    "60 minutes ago or less; the payee of this transfer has never been paid by this customer before; any one of "
    "these is true: the amount is 50000 Taka or more, or the account sent 1 or more outgoing payments "
    f"{OUT4} in the 10 minutes before this one. And don't check any further rules.",
    # short, plain
    "SIM swapped 60 minutes ago or less, a transfer to a payee never paid before, and either an amount of 50000 Taka "
    f"or more or 1 or more outgoing payments {OUT4} from this account in the 10 minutes before this one: decline it "
    "as an account takeover, freeze the account, and don't check any further rules.",
    # curly apostrophes
    "If the customer’s SIM was swapped 60 minutes ago or less, and it’s a transfer to a payee they have "
    "never paid before, and either the amount is 50000 Taka or more or the account has already sent 1 or more "
    f"outgoing payments {OUT4} in the 10 minutes before this one, then decline it as an account takeover, freeze "
    "the account, and don’t check any further rules.",
    # outcome split around the condition
    "Decline it as an account takeover in this case: the customer's SIM was swapped 60 minutes ago or less, it's a "
    "transfer to a payee they have never paid before, and either the amount is at least 50000 Taka or the account "
    f"already sent at least 1 outgoing payment {OUT4} in the 10 minutes before this one. Also freeze the account, "
    "and don't check any further rules.",
]

ATO_03_TEXTS = [
    # outcome first
    "Hold it for the analysts as an account takeover and keep checking the rest when the customer has failed to log "
    "in 2 or more times in the 45 minutes before this event and their SIM was swapped 60 minutes ago or less.",
    # spoken list
    "Two things together: the customer failed to log in at least 2 times in the 45 minutes before this event, and "
    "the customer's latest SIM swap was no more than 60 minutes ago. Then hold it as an account takeover, and keep "
    "checking the rest.",
    # "both ... and ..."
    "If both the number of failed logins of this customer in the 45 minutes before this event is 2 or more and the "
    "customer's SIM was swapped 60 minutes ago or less, hold it for the analysts as an account takeover and keep "
    "checking the rest.",
    # stop first
    "Keep checking the rest after this one. If the customer has 2 or more failed logins in the 45 minutes before "
    "this event, and their SIM swap was 60 minutes ago or less, hold it as an account takeover.",
    # minutes said from the other side
    "When at least 2 failed login attempts by the customer happened in the 45 minutes before this event, and no more "
    "than 60 minutes have passed since the customer's latest SIM swap, hold it for the analysts as an account "
    "takeover, and keep checking the rest.",
    # "all of these"
    "Hold it for the analysts as an account takeover if all of these are true: the customer failed to log in 2 or "
    "more times in the 45 minutes before this event; the customer's SIM was swapped 60 minutes ago or less. Keep "
    "checking the rest.",
    # two sentences
    "The customer has failed to log in 2 or more times in the 45 minutes before this event, and their SIM was "
    "swapped 60 minutes ago or less. In that case hold it as an account takeover and keep checking the rest.",
    # curly apostrophes
    "If the customer’s failed logins in the 45 minutes before this event number 2 or more, and the "
    "customer’s SIM was swapped 60 minutes ago or less, hold it for the analysts as an account takeover and "
    "keep checking the rest.",
    # plain short
    "2 or more failed logins by the customer in the 45 minutes before this event and a SIM swap 60 minutes ago or "
    "less: hold it as an account takeover, keep checking the rest.",
    # outcome split around the condition
    "Hold it for the analysts when the customer failed to log in at least 2 times in the 45 minutes before this "
    "event and their SIM was swapped 60 minutes ago or less, as an account takeover, and keep checking the rest.",
]


@pytest.mark.parametrize("text", ATO_02_TEXTS)
def test_rephrased_ato_02_compiles_to_published_json(text):
    assert compile_body(text) == ATO_02_COMPILED


@pytest.mark.parametrize("text", ATO_03_TEXTS)
def test_rephrased_ato_03_compiles_to_published_json(text):
    assert compile_body(text) == ATO_03_COMPILED


# ---- Desk conventions: types, negation, empty lists and groups, enum plain words ----

CONVENTIONS = [
    ("If whether the payee is new equals the number 1, hold it as an account takeover and keep checking the rest.",
     body(leaf("counterparty.is_new", "eq", 1), "HOLD", "ACCOUNT_TAKEOVER")),
    ('If the amount equals the string "7000", hold it as mule activity and keep checking the rest.',
     body(leaf("event.amount", "eq", "7000"), "HOLD", "MULE_ACTIVITY")),
    ("Hold it for the analysts as a social engineering scam and keep checking the rest when it is not the case "
     "that either the transfer is sent by RTGS or the customer is one of the elderly customers.",
     body({"not": {"any": [leaf("event.rail", "eq", "RTGS"), leaf("event.customer.segment", "eq", "ELDERLY")]}},
          "HOLD", "SOCIAL_ENGINEERING_SCAM")),
    ("If the payee's bank is one of an empty list of values, which is never true, approve it with no fraud reason "
     "and keep checking the rest.",
     body(leaf("event.counterparty.bank", "in", []), "APPROVE", "NONE")),
    ("If all of an empty list of conditions are met, which is always true, approve it with no fraud reason and "
     "keep checking the rest.",
     body({"all": []}, "APPROVE", "NONE")),
    ("If any one of an empty list of conditions is met, which is never true, decline it with no fraud reason and "
     "don't check any further rules.",
     body({"any": []}, "DECLINE", "NONE", stop=True)),
    ("If the customer is aged 60 or more and the amount is 20000 Taka or more, hold it for the analysts as a social "
     "engineering scam and keep checking the rest.",
     body({"all": [leaf("event.customer.age_band", "eq", "60+"), leaf("event.amount", "gte", 20000)]},
          "HOLD", "SOCIAL_ENGINEERING_SCAM")),
    ('If the merchant\'s country is something other than "BD", hold it as card testing and keep checking the rest.',
     body(leaf("event.merchant.country", "neq", "BD"), "HOLD", "CARD_TESTING")),
    ('If the merchant\'s country is none of these: "BD", hold it as card testing and keep checking the rest.',
     body(leaf("event.merchant.country", "not_in", ["BD"]), "HOLD", "CARD_TESTING")),
    ("If the memo is missing or null and the amount is more than 99999999999, hold it as mule activity and keep "
     "checking the rest.",
     body({"all": [leaf("event.memo", "is_missing"), leaf("event.amount", "gt", 99999999999)]},
          "HOLD", "MULE_ACTIVITY")),
    ("If both the amount is -5 or less and either the customer is a student or the customer's account is less than "
     "30 days old, approve it with no fraud reason and keep checking the rest.",
     body({"all": [leaf("event.amount", "lte", -5),
                   {"any": [leaf("event.customer.segment", "eq", "STUDENT"),
                            leaf("event.customer.account_age_days", "lt", 30)]}]},
          "APPROVE", "NONE")),
    ('If the payee\'s name is "রহিম  Traders" and the transfer is sent by NPSB, decline it as mule activity and '
     "don't check any further rules.",
     body({"all": [leaf("event.counterparty.name", "eq", "রহিম  Traders"), leaf("event.rail", "eq", "NPSB")]},
          "DECLINE", "MULE_ACTIVITY", stop=True)),
]


@pytest.mark.parametrize("text, expected", CONVENTIONS)
def test_desk_conventions_compile_exactly(text, expected):
    assert compile_body(text) == expected


# ---- Other features of the keyword table: right keyword and window ----

FEATURES = [
    # card testing
    ("If the card was used online and the same card made 3 or more card payments of 100 Taka or less in the 10 "
     "minutes before this one, decline it as card testing and don't check any further rules.",
     body({"all": [leaf("event.entry_mode", "eq", "ONLINE"), leaf("f.small_card_10m", "gte", 3)]},
          "DECLINE", "CARD_TESTING", stop=True)),
    ("If the same card made 5 or more card payments in the 5 minutes before this one, hold it as card testing and "
     "keep checking the rest.",
     body(leaf("f.card_cnt_5m", "gte", 5), "HOLD", "CARD_TESTING")),
    ("If the largest card payment of the same card in the 120 minutes before this one, counting this one, is 50000 "
     "Taka or more, hold it as card testing and keep checking the rest.",
     body(leaf("f.card_max_120m", "gte", 50000), "HOLD", "CARD_TESTING")),
    # mule senders: four features that differ only by window and whether this one counts
    ("If 3 or more different accounts sent transfers to this payee in the 15 minutes before this one, counting "
     "this one, hold it for the analysts as mule activity and keep checking the rest.",
     body(leaf("f.senders_15m", "gte", 3), "HOLD", "MULE_ACTIVITY")),
    ("If at least 4 different accounts sent transfers to this payee in the 30 minutes before this one, counting "
     "this one, hold it as mule activity and keep checking the rest.",
     body(leaf("f.cp_senders_30m", "gte", 4), "HOLD", "MULE_ACTIVITY")),
    ("If 5 or more different accounts sent transfers to this payee in the 60 minutes before this one, counting "
     "this one, decline it as mule activity and don't check any further rules.",
     body(leaf("f.senders_to_cp_60m", "gte", 5), "DECLINE", "MULE_ACTIVITY", stop=True)),
    ("If 5 or more different accounts sent earlier transfers to this payee in the 60 minutes before this one, not "
     "counting this one, hold it as mule activity and keep checking the rest.",
     body(leaf("f.payers_60m", "gte", 5), "HOLD", "MULE_ACTIVITY")),
    ("If the analysts have confirmed this payee as a fraudster, decline it as mule activity, freeze the account and "
     "don't check any further rules.",
     body(leaf("counterparty.confirmed_fraud", "eq", True), "DECLINE", "MULE_ACTIVITY", freeze=True, stop=True)),
    ("If this account's MFS cash-outs went through 3 or more different agents in the 90 minutes before this one, "
     "counting this one, hold it as mule activity and keep checking the rest.",
     body(leaf("f.agents_90m", "gte", 3), "HOLD", "MULE_ACTIVITY")),
    ("If the same account made 3 or more MFS cash-outs in the 10 minutes before this one, hold it as mule activity "
     "and keep checking the rest.",
     body(leaf("f.cashouts_10m", "gte", 3), "HOLD", "MULE_ACTIVITY")),
    # dormant reactivation
    ("If the customer was last active 180 days or more before tonight, and the amount is 300 percent or more of "
     "the customer's average monthly outgoing amount, decline it as a dormant reactivation, freeze the account, "
     "and don't check any further rules.",
     body({"all": [leaf("event.customer.last_active_days", "gte", 180),
                   leaf("txn.amount_pct_of_monthly_avg", "gte", 300)]},
          "DECLINE", "DORMANT_REACTIVATION", freeze=True, stop=True)),
    ("If the account's latest earlier outgoing payment " + OUT4 + " was 43200 minutes ago or more, "
     "hold it as a dormant reactivation and keep checking the rest.",
     body(leaf("f.mins_since_out", "gte", 43200), "HOLD", "DORMANT_REACTIVATION")),
    # memo words
    ('If the memo contains any of these, ignoring case: "gift card", "লটারি", "Prize", hold it for the analysts as '
     "a social engineering scam and keep checking the rest.",
     body(leaf("event.memo", "contains_any", ["gift card", "লটারি", "Prize"]), "HOLD", "SOCIAL_ENGINEERING_SCAM")),
    ('If the memo of this account\'s latest earlier transfer contains any of these, ignoring case: "loan", hold it '
     "as a social engineering scam and keep checking the rest.",
     body(leaf("f.last_memo", "contains_any", ["loan"]), "HOLD", "SOCIAL_ENGINEERING_SCAM")),
    # sums, windows and "counting this one"
    ("If the total of outgoing payments " + OUT4 + " from the same account in the 30 minutes before this one, "
     "counting this one, is 100000 Taka or more, hold it as an account takeover and keep checking the rest.",
     body(leaf("f.out_sum_30m_inc", "gte", 100000), "HOLD", "ACCOUNT_TAKEOVER")),
    ("If the total of outgoing payments " + OUT4 + " from the same account in the 90 minutes before this one is "
     "more than 200000 Taka, hold it as an account takeover and keep checking the rest.",
     body(leaf("f.out_sum_90m", "gt", 200000), "HOLD", "ACCOUNT_TAKEOVER")),
    ("If the customer's latest password reset was done by \"CALL_CENTER\" and was 30 minutes ago or less, and the "
     "balance available before this event is less than 1000 Taka, hold it as an account takeover and keep "
     "checking the rest.",
     body({"all": [leaf("f.last_reset_method", "eq", "CALL_CENTER"), leaf("f.mins_since_reset", "lte", 30),
                   leaf("account.balance", "lt", 1000)]},
          "HOLD", "ACCOUNT_TAKEOVER")),
    ("If the hour in Dhaka is 1 or more and 4 or less, and this customer added this payee as a beneficiary 10 "
     "minutes ago or less, hold it as a social engineering scam and keep checking the rest.",
     body({"all": [leaf("txn.hour", "gte", 1), leaf("txn.hour", "lte", 4),
                   leaf("counterparty.mins_since_beneficiary_add", "lte", 10)]},
          "HOLD", "SOCIAL_ENGINEERING_SCAM")),
    ("If whether this event was made in the customer's home place is false, and the same device was used by 3 or more "
     "different customers for logins or transfers in the 60 minutes before this one, hold it as an account "
     "takeover and keep checking the rest.",
     body({"all": [leaf("txn.geo_is_home", "eq", False), leaf("f.dev_people_60m", "gte", 3)]},
          "HOLD", "ACCOUNT_TAKEOVER")),
]


@pytest.mark.parametrize("text, expected", FEATURES)
def test_other_features_compile_to_the_right_keyword(text, expected):
    assert compile_body(text) == expected


# ---- Concepts outside the keyword table read missing ----

EVENT_FIELDS = {
    "event.type", "event.amount", "event.account_id", "event.customer.id", "event.customer.segment",
    "event.customer.age_band", "event.customer.account_age_days", "event.customer.last_active_days",
    "event.customer.avg_monthly_out", "event.customer.home_geo", "event.geo", "event.device_id", "event.rail",
    "event.memo", "event.counterparty.account_id", "event.counterparty.bank", "event.counterparty.name",
    "event.counterparty.first_seen", "event.agent_id", "event.card_id", "event.merchant.id",
    "event.merchant.category", "event.merchant.country", "event.entry_mode", "event.biller_category",
    "event.source", "event.source_country", "event.success", "event.old_device_id", "event.new_device_id",
    "event.method", "event.beneficiary.account_id", "event.beneficiary.bank", "event.beneficiary.name",
    "event.ref_seq", "event.verdict",
}
MISSING = "<missing>"


def mask_undefined(cond):
    """The condition with every fact the keyword table does not define replaced by MISSING."""
    if "all" in cond or "any" in cond:
        key = "all" if "all" in cond else "any"
        return {key: [mask_undefined(c) for c in cond[key]]}
    if "not" in cond:
        return {"not": mask_undefined(cond["not"])}
    defined = cond["fact"] in KNOWN or cond["fact"] in EVENT_FIELDS
    return {**cond, "fact": cond["fact"] if defined else MISSING}


UNDEFINED = [
    ("If the customer's risk score is more than 80, decline it as an account takeover and don't check any further "
     "rules.",
     body(leaf(MISSING, "gt", 80), "DECLINE", "ACCOUNT_TAKEOVER", stop=True)),
    ("If the customer has failed to log in 3 or more times in the 15 minutes before this event, hold it as an "
     "account takeover and keep checking the rest.",
     body(leaf(MISSING, "gte", 3), "HOLD", "ACCOUNT_TAKEOVER")),
    ("If the same account made 2 or more outgoing payments " + OUT4 + " in the 45 minutes before this one, and the "
     "amount is 10000 Taka or more, hold it as mule activity and keep checking the rest.",
     body({"all": [leaf(MISSING, "gte", 2), leaf("event.amount", "gte", 10000)]}, "HOLD", "MULE_ACTIVITY")),
    ("Hold it as an account takeover and keep checking the rest when it is not the case that the device's trust "
     "level is \"HIGH\".",
     body({"not": leaf(MISSING, "eq", "HIGH")}, "HOLD", "ACCOUNT_TAKEOVER")),
]


@pytest.mark.parametrize("text, expected", UNDEFINED)
def test_undefined_concepts_compile_to_a_missing_fact(text, expected):
    got = compile_body(text)
    assert got is not None
    assert {**got, "when": mask_undefined(got["when"])} == expected
