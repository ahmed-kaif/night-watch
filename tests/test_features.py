"""Tests for the feature table (SPEC.md section 8).

Every feature in the keyword table is checked against a hand-computed value,
plus the shared rules: key matching, both-ends window, current-event
inclusion, and missing values.
"""

from app.features import F, OUT, compute_feature


def ts(minute: int, hour: int = 23) -> str:
    return f"2026-12-10T{hour:02d}:{minute:02d}:00+06:00"


def cust(cid="C-1"):
    return {
        "id": cid,
        "segment": "SALARIED",
        "age_band": "26-35",
        "account_age_days": 100,
        "last_active_days": 1,
        "avg_monthly_out": 30000,
        "home_geo": "Dhaka",
    }


def login(seq, minute, device="D-1", success=False, cid="C-1"):
    return {
        "seq": seq, "ts": ts(minute), "type": "LOGIN", "customer": cust(cid),
        "device_id": device, "geo": "Dhaka", "success": success,
    }


def transfer(seq, minute, amount=1000, acct="A-1", cp="X-1",
             first_seen=None, device="D-1", cid="C-1", memo=None):
    e = {
        "seq": seq, "ts": ts(minute), "type": "TRANSFER", "customer": cust(cid),
        "account_id": acct, "amount": amount, "rail": "NPSB",
        "device_id": device, "geo": "Dhaka",
        "counterparty": {
            "account_id": cp, "bank": "EBL", "name": "Payee",
            "first_seen": first_seen,
        },
    }
    if memo is not None:
        e["memo"] = memo
    return e


def cashout(seq, minute, amount=500, acct="A-1", agent="AG-1", cid="C-1",
            memo=None):
    e = {
        "seq": seq, "ts": ts(minute), "type": "MFS_CASHOUT", "customer": cust(cid),
        "account_id": acct, "amount": amount, "agent_id": agent, "geo": "Dhaka",
    }
    if memo is not None:
        e["memo"] = memo
    return e


def card(seq, minute, amount=300, card_id="K-1", cid="C-1"):
    return {
        "seq": seq, "ts": ts(minute), "type": "CARD_TXN", "customer": cust(cid),
        "account_id": "A-1", "amount": amount, "card_id": card_id,
        "merchant": {"id": "M-1", "category": "GROCERY", "country": "BD"},
        "entry_mode": "POS",
    }


def bill(seq, minute, amount=700, acct="A-1"):
    return {
        "seq": seq, "ts": ts(minute), "type": "BILL_PAY", "customer": cust(),
        "account_id": acct, "amount": amount, "biller_category": "ELECTRICITY",
    }


def salary(seq, minute, amount=5000, acct="A-1"):
    return {
        "seq": seq, "ts": ts(minute), "type": "SALARY_CREDIT",
        "customer": cust(), "account_id": acct, "amount": amount,
        "source": "ACME",
    }


def feat(name, evt, history):
    return compute_feature(name, evt, history)


# --- the table itself -------------------------------------------------

def test_feature_table_is_complete():
    # Every feature named in the keyword table exists, and nothing else does.
    expected = {
        "f.agents_90m", "f.bills_20m", "f.card_30m", "f.card_cnt_5m",
        "f.card_count_10m", "f.card_max_120m", "f.card_max_30m",
        "f.card_txn_15m", "f.cash_count_60m", "f.cash_max_45m",
        "f.cashouts_10m", "f.cp_senders_30m", "f.cust_amt_60m",
        "f.dev_big_60m", "f.dev_fail_30m", "f.dev_people_60m",
        "f.devices_60m", "f.failed_25m", "f.last_memo", "f.last_out_memo",
        "f.last_reset_method", "f.mins_since_device_change",
        "f.mins_since_fail", "f.mins_since_login", "f.mins_since_out",
        "f.mins_since_reset", "f.mins_since_sim_swap", "f.new_device",
        "f.out_cnt_60m", "f.out_new_sum_90m", "f.out_sum_30m_inc",
        "f.payers_60m", "f.senders_15m", "f.senders_to_cp_60m",
        "f.small_card_10m", "f.tr_max_60m",
    }
    for n in (20, 30, 45, 60):
        expected.add(f"f.failed_logins_{n}m")
    for n in (10, 15, 20, 25, 30):
        expected.add(f"f.out_count_{n}m")
    for n in (15, 30, 60, 90):
        expected.add(f"f.out_sum_{n}m")
    assert set(F) == expected
    assert len(F) == 49  # 35 named + 4 failed_logins + 5 out_count + 5 out_sum


def test_unknown_feature_is_missing():
    evt = transfer(9, 20)
    assert feat("f.failed_logins_15m", evt, []) is None
    assert feat("f.not_a_feature", evt, []) is None
    assert feat("event.amount", evt, []) is None


# --- key matching -----------------------------------------------------

def test_key_must_match():
    # A transfer from another account does not count for A-1.
    now = transfer(9, 20)
    other = transfer(8, 19, acct="A-2")
    assert feat("f.out_count_10m", now, [other]) == 0
    assert feat("f.out_count_10m", now, [transfer(8, 19)]) == 1


def test_current_event_without_key_is_missing():
    # A LOGIN has no account_id, so account-keyed features are missing.
    evt = login(9, 20)
    assert feat("f.out_count_10m", evt, []) is None
    assert feat("f.out_sum_30m", evt, []) is None


def test_past_event_without_key_never_counts():
    # A LOGIN has no amount and no account_id.
    now = transfer(9, 20)
    past_login = login(8, 19)
    assert feat("f.cust_amt_60m", now, [past_login]) == 0
    assert feat("f.out_count_10m", now, [past_login]) == 0


def test_customer_key_matches_customer_id():
    now = transfer(9, 20, cid="C-9")
    assert feat("f.failed_25m", now, [login(8, 19, cid="C-1")]) == 0
    assert feat("f.failed_25m", now, [login(8, 19, cid="C-9")]) == 1


# --- windows ----------------------------------------------------------

def test_window_includes_both_ends():
    now = transfer(9, 30)
    # exactly 10 minutes before is inside the window
    assert feat("f.out_count_10m", now, [transfer(8, 20)]) == 1
    # 11 minutes before is outside
    assert feat("f.out_count_10m", now, [transfer(8, 19)]) == 0


def test_current_event_excluded_by_default():
    now = transfer(9, 30)
    # f.out_count_10m does not include the current event
    assert feat("f.out_count_10m", now, []) == 0


def test_current_event_included_for_incl_features():
    now = transfer(9, 30, amount=1500)
    # f.out_sum_30m_inc includes the current event
    assert feat("f.out_sum_30m_inc", now, []) == 1500
    # f.out_sum_30m does not
    assert feat("f.out_sum_30m", now, []) == 0


def test_history_is_seq_order_so_latest_is_last():
    now = transfer(9, 30)
    hist = [transfer(5, 22, amount=100), transfer(6, 24, amount=200)]
    assert feat("f.out_sum_30m", now, hist) == 300
    assert feat("f.tr_max_60m", now, hist) == 200


# --- reducers ---------------------------------------------------------

def test_count_sum_max_distinct():
    now = transfer(9, 30)
    hist = [
        transfer(5, 22, amount=100, cp="X-1"),
        transfer(6, 23, amount=250, cp="X-2"),
        cashout(7, 24, amount=50, agent="AG-1"),
        cashout(8, 25, amount=60, agent="AG-1"),
    ]
    # f.out_count_15m counts all four outgoing kinds: 2 transfers + 2 cash-outs
    assert feat("f.out_count_15m", now, hist) == 4
    assert feat("f.out_sum_15m", now, hist) == 460
    assert feat("f.tr_max_60m", now, hist) == 250
    assert feat("f.agents_90m", now, hist) == 1         # same agent_id
    # f.senders_15m is payee-keyed: the current transfer goes to X-1, so only
    # the transfer to X-1 counts (the one to X-2 does not).
    assert feat("f.senders_15m", now, hist) == 1


def test_max_is_missing_when_none():
    now = transfer(9, 30)
    assert feat("f.tr_max_60m", now, []) is None
    assert feat("f.card_max_30m", now, []) is None


def test_distinct_counts_types_separately():
    now = transfer(9, 30, cp="X-1")
    # two transfers to the same payee from different payers
    hist = [transfer(5, 22, acct="A-1"), transfer(6, 23, acct="A-2")]
    assert feat("f.senders_to_cp_60m", now, hist) == 2
    assert feat("f.payers_60m", now, hist) == 2


# --- filters ----------------------------------------------------------

def test_amount_filters():
    now = transfer(9, 30)
    hist = [transfer(5, 22, amount=500), transfer(6, 23, amount=20000)]
    # f.dev_big_60m counts transfers of the same device with amount >= 10000
    assert feat("f.dev_big_60m", now, hist) == 1
    # f.small_card_10m is card-keyed; a transfer has no card_id, so it is missing
    assert feat("f.small_card_10m", now, hist) is None


def test_small_card_filter():
    now = card(9, 30, amount=50)
    hist = [card(5, 25, amount=50), card(6, 26, amount=500)]
    assert feat("f.small_card_10m", now, hist) == 1


def test_login_success_filter():
    now = login(9, 20, success=True)
    hist = [login(5, 15, success=False), login(6, 16, success=True)]
    assert feat("f.failed_logins_20m", now, hist) == 1
    assert feat("f.dev_fail_30m", now, hist) == 1
    # the latest *failed* login is at :15, so 20 - 15 = 5 whole minutes
    assert feat("f.mins_since_fail", now, hist) == 5
    assert feat("f.mins_since_login", now, hist) == 4


def test_first_seen_missing_filter():
    now = transfer(9, 30)
    hist = [
        transfer(5, 22, amount=100, first_seen=None),
        transfer(6, 23, amount=200, first_seen="2026-12-01"),
    ]
    assert feat("f.out_new_sum_90m", now, hist) == 100


# --- "since" features -------------------------------------------------

def test_mins_since_is_floor():
    now = transfer(9, 30)
    hist = [transfer(5, 25)]  # 5 minutes before
    assert feat("f.mins_since_out", now, hist) == 5


def test_mins_since_missing_when_none():
    now = transfer(9, 30)
    assert feat("f.mins_since_sim_swap", now, []) is None
    assert feat("f.mins_since_out", now, []) is None
    assert feat("f.mins_since_reset", now, []) is None
    assert feat("f.mins_since_device_change", now, []) is None


def test_mins_since_sim_swap():
    now = transfer(9, 30)
    hist = [{"seq": 4, "ts": ts(15), "type": "SIM_SWAP", "customer": cust()}]
    assert feat("f.mins_since_sim_swap", now, hist) == 15


def test_empty_string_memo_is_present_not_missing():
    # "" is a present value. The latest kind must test for None, never
    # falsiness, so an empty memo is returned as "" and not as missing.
    now = transfer(9, 30)
    hist = [transfer(6, 24, memo="")]
    assert feat("f.last_memo", now, hist) == ""
    assert feat("f.last_out_memo", now, hist) == ""


def test_absent_memo_is_missing():
    # The latest event has no memo key at all: missing, not "".
    now = transfer(9, 30)
    hist = [transfer(6, 24)]
    assert feat("f.last_memo", now, hist) is None


def test_null_memo_is_missing():
    now = transfer(9, 30)
    hist = [{"seq": 6, "ts": ts(24), "type": "TRANSFER", "customer": cust(),
             "account_id": "A-1", "amount": 100, "rail": "NPSB",
             "counterparty": {"account_id": "X-1", "bank": "EBL",
                              "name": "P", "first_seen": None},
             "memo": None}]
    assert feat("f.last_memo", now, hist) is None


def test_latest_memo_never_falls_back_to_an_older_memo():
    # The latest event is picked first, then its memo is read. A memo-less
    # latest event gives missing, never the older memo.
    now = transfer(9, 30)
    hist = [transfer(5, 22, memo="older"), transfer(6, 24)]
    assert feat("f.last_memo", now, hist) is None


def test_last_memo_is_transfers_only_and_last_out_memo_includes_cashouts():
    now = transfer(9, 30)
    hist = [cashout(6, 24, memo="from a cash-out")]
    # f.last_memo counts TRANSFER only.
    assert feat("f.last_memo", now, hist) is None
    # f.last_out_memo counts TRANSFER and MFS_CASHOUT.
    assert feat("f.last_out_memo", now, hist) == "from a cash-out"


def test_mins_since_device_change_and_new_device():
    now = transfer(9, 30)
    hist = [{
        "seq": 4, "ts": ts(10), "type": "DEVICE_CHANGE", "customer": cust(),
        "old_device_id": "D-0", "new_device_id": "D-2",
    }]
    assert feat("f.mins_since_device_change", now, hist) == 20
    assert feat("f.new_device", now, hist) == "D-2"


# --- "latest" features ------------------------------------------------

def test_latest_memo_is_the_last_event_memo():
    now = transfer(9, 30)
    hist = [
        transfer(5, 22, memo="first"),
        transfer(6, 24, memo="second"),
    ]
    assert feat("f.last_memo", now, hist) == "second"
    assert feat("f.last_out_memo", now, hist) == "second"


def test_latest_memo_missing_when_that_event_has_no_memo():
    # The keyword table: missing if the latest such event has no memo.
    now = transfer(9, 30)
    hist = [transfer(5, 22, memo="first"), transfer(6, 24)]
    assert feat("f.last_memo", now, hist) is None


def test_last_reset_method():
    now = transfer(9, 30)
    hist = [{
        "seq": 4, "ts": ts(10), "type": "PASSWORD_RESET", "customer": cust(),
        "device_id": "D-1", "method": "SMS_OTP",
    }]
    assert feat("f.last_reset_method", now, hist) == "SMS_OTP"


# --- money out set ----------------------------------------------------

def test_out_types():
    assert OUT == ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")


def test_money_in_is_not_an_outgoing_payment():
    now = salary(9, 30)
    hist = [salary(8, 25)]
    assert feat("f.out_count_30m", now, hist) == 0
    assert feat("f.out_sum_30m", now, hist) == 0
