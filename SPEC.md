# Night Watch — Build Spec (Mission 01)

Source: `problem_set/Night_Watch_Problem_Statement.pdf`, `problem_set/Night_Watch_Rule_Language.pdf`, `problem_set/Night_Watch_Night_0.json`.
Deadline: **10:00 PM today**. No commits or redeploys after. Service must stay up until **12 Dec, 10:00 PM** (48 h evaluation).

Submit: base URL, GitHub repo (public or shared), explanation video (tie-break only).

---

## 1. What we build

One HTTP service, two endpoints:

| Method | Path | Response |
|---|---|---|
| GET | `/health` | `200 {"status":"ok"}` (grader waits up to 90 s, cold start OK) |
| POST | `/decide` | One event in, one decision out (JSON) |

The grader streams many simulated "nights" (sessions) at once. For each event we must:
1. Put it in its correct place in its night's order (by `seq`).
2. Keep per-night state: balances, holds, freezes, full event history.
3. Compile English rules into exact rules (keyword table) and evaluate them.
4. Return the one correct response synchronously, within **8 s**.

State is per `session_id`, in memory. Nothing carries between nights. No frontend.

## 2. Scoring weights (where to spend time)

| Dimension | Marks |
|---|---|
| Facts & features | 18 |
| Rule engine | 14 |
| Concurrency | 12 |
| Out-of-order handling | 12 |
| Consequences (Taka) | 12 |
| Ledger | 10 |
| Idempotency | 9 |
| Validation | 7 |
| Isolation | 6 |

Each graded field is one check: HTTP status/error code, `decision`, `reason_codes`, `matched_rules`, `actions`, `balance_after`, each value in `facts`. `explanation` is **not** scored. Graded against our own night (one mistake is not counted again on later events).

Ranking: total score, then Taka saved, then video.

## 3. Request

Envelope (every event): `session_id` (string), `seq` (int, 1..N), `type` (string), `ts` (timestamp), `received_at` (timestamp, never used by rules or pipeline).

Timestamps: `YYYY-MM-DDTHH:MM:SS+06:00`, whole seconds. `ts` strictly increases with `seq`.
Unknown extra fields may appear: ignore them.

| type | Fields besides envelope |
|---|---|
| SESSION_START | `config` |
| SESSION_END | – |
| RULES_UPDATE | `rules` (complete new ruleset) |
| LOGIN | customer, device_id, geo, success |
| DEVICE_CHANGE | customer, old_device_id, new_device_id |
| SIM_SWAP | customer |
| PASSWORD_RESET | customer, device_id, method |
| BENEFICIARY_ADD | customer, beneficiary |
| ANALYST_VERDICT | ref_seq, verdict |
| TRANSFER | customer, account_id, amount, rail, device_id, geo, counterparty, memo (optional) |
| MFS_CASHOUT | customer, account_id, amount, agent_id, geo, memo (optional) |
| CARD_TXN | customer, account_id, amount, card_id, merchant, entry_mode |
| BILL_PAY | customer, account_id, amount, biller_category |
| SALARY_CREDIT | customer, account_id, amount, source |
| REMITTANCE_IN | customer, account_id, amount, source_country |

All listed fields required except `memo` (absent or null OK).

Blocks:
- `customer`: `id` (C-…), `segment` ∈ {STUDENT, SALARIED, BUSINESS, ELDERLY, EXPAT_FAMILY, GENERAL}, `age_band` ∈ {18-25, 26-35, 36-45, 46-59, 60+}, `account_age_days` int, `last_active_days` int, `avg_monthly_out` int (can be 0), `home_geo` string.
- `counterparty`: `account_id` (A-… or X-…), `bank`, `name`, `first_seen` (YYYY-MM-DD or null; key required).
- `beneficiary`: `account_id`, `bank`, `name`.
- `merchant`: `id`, `category`, `country`.
- `config`: `night_start`, `night_end`, `hold_capacity_per_hour` int, `gap_timeout_ms` int (1500 always), `accounts` [{account_id, customer_id, balance}], `rules` (ruleset).

Enums: `rail` ∈ {NPSB, BEFTN, RTGS, INTERNAL} (on INTERNAL, `counterparty.account_id` is another A- account of the night); `entry_mode` ∈ {ONLINE, POS}; `verdict` ∈ {FRAUD, LEGIT}. `amount` = positive integer Taka.

## 4. Response

Valid event → HTTP 200:

```json
{
  "decision": "APPROVE | HOLD | DECLINE | ACK",
  "reason_codes": ["..."],
  "matched_rules": ["rule id", "..."],
  "actions": [] or [{"type":"FREEZE","account_id":"A-…"}],
  "balance_after": 65000,          // money events only
  "facts": { "keyword": value },   // events that reached the rule engine
  "explanation": "string"          // money events, not scored
}
```

Every non-money event (including SESSION_START, RULES_UPDATE, SESSION_END, LOGIN, ANALYST_VERDICT…) returns exactly:

```json
{"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}
```

Rules:
- `decision`: APPROVE/HOLD/DECLINE for money-out; APPROVE for money-in; ACK otherwise.
- `reason_codes`: from matched rules (order matters), or one system code. `["NONE"]` when nothing to report.
- `matched_rules`: rule ids in evaluation order. `[]` if none or rules not evaluated.
- `balance_after`: available balance of `account_id` after this event.
- `facts`: value of **every** fact/feature that an **enabled** rule of the live ruleset reads, for this event, `null` if missing. Do not echo `event.*` fields. Do not include disabled rules' facts.

### Errors: status + `{"error":"CODE"}`

| Status | Code | When |
|---|---|---|
| 400 | MALFORMED_JSON | Body not valid JSON, or not a JSON object |
| 400 | MISSING_FIELD | Required field absent or null |
| 400 | INVALID_FIELD | Wrong type or impossible value (non-int / non-positive amount, unknown rail/enum, malformed timestamp…) |
| 400 | UNKNOWN_TYPE | `type` not an event type |
| 400 | UNKNOWN_SESSION | `session_id` had no SESSION_START |
| 400 | UNKNOWN_ACCOUNT | Money event `account_id`, or INTERNAL transfer `counterparty.account_id`, not in `config.accounts` |
| 409 | PAYLOAD_MISMATCH | Known `seq` arrives with different payload |
| 409 | STALE_SEQ | Event arrives after night already moved past its `seq` without it |
| 422 | COMPILATION_FAILED | Could not compile SESSION_START / RULES_UPDATE rules. Never the expected answer. |

- Each invalid test event has exactly one problem.
- A 400 changes no state, is not stored, does not take its seq's turn (valid version may come later, or never).
- A 422 does take its seq's turn; a duplicate of it gets the same 422.
- Any other status or non-JSON body = all checks on that event fail.

## 5. Ordering, duplicates, gaps

- `seq = 1` always SESSION_START, sent alone; grader waits for our ACK.
- `seq = N` is SESSION_END.
- Several nights run at the same time. Keep state per session. Serialize processing per session.
- Events may arrive out of order, twice, late, or never.
- **Process in seq order.** If event `k` arrives and `k-1` has not been processed, hold the request open (don't answer yet) until the gap is filled or `gap_timeout_ms` (1500 ms) passes. On timeout, give up the missing slot(s) and process `k`.
- Out-of-order wave stagger is at most 100 ms, so 1500 ms wait is enough for a real reorder.
- **Duplicate** (same seq, same payload): return exactly the stored first response (same status and body), even if rules changed since.
- Same seq, different payload: 409 PAYLOAD_MISMATCH.
- Late copy of a given-up seq (arrives ≥ 4 s after slot was given up): 409 STALE_SEQ.
- Must answer every request within 8 s including held-back ones.

## 6. Bank mechanics

Money-in: SALARY_CREDIT, REMITTANCE_IN. Money-out: every other type with `amount` (TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY).

Available balance = opening balance − approved debits − open hold reservations + credits.

### Decision pipeline (every valid, new money event)
First step that produces a response ends it, except steps 5–7 always follow step 4.

1. **Money in**: credit amount; APPROVE, `["NONE"]`. No rules. (Credited even into a frozen account.)
2. **Frozen**: account frozen → DECLINE `["ACCOUNT_FROZEN"]`.
3. **Funds**: available balance < amount → DECLINE `["INSUFFICIENT_FUNDS"]`.
4. **Rule engine**: evaluate live ruleset.
5. **Hold capacity**: decision HOLD and this hour's capacity used up → APPROVE, `["HOLD_CAPACITY_EXCEEDED"]`; `matched_rules` unchanged.
6. **Freeze**: final decision DECLINE and any matched DECLINE rule has `freeze: true` → `actions = [{"type":"FREEZE","account_id":<account_id>}]`, account frozen for rest of night. Else `actions = []`.
7. **Apply and store**: apply money effect, set `balance_after`, store response under seq.

Steps 2 and 3 responses: `matched_rules: []`, `actions: []`, stored like any other.

Money effects:
- APPROVE debits amount. HOLD reserves it (lowers available). DECLINE changes nothing.
- Approved INTERNAL transfer credits receiving A- account immediately. Held one credits only on LEGIT verdict.

### Hold capacity
Max `hold_capacity_per_hour` final HOLDs per Dhaka clock hour of the held event's `ts`. Converted HOLDs don't count. Capacity never comes back within that hour.

### Analyst verdict (`ref_seq`, `verdict`)
- If stored decision for `ref_seq` was HOLD and still open: FRAUD releases reservation back; LEGIT captures it as final debit (and credits receiver on INTERNAL).
- Otherwise no money effect (not a HOLD, already resolved, never processed, given up, future seq, non-money event).
- FRAUD on a TRANSFER marks its `counterparty.account_id` as confirmed fraud for the rest of the night, whatever we decided on that transfer.
- Response is always plain ACK.

## 7. Rule language

Ruleset JSON: `{version, default: {decision, reason}, rules: [{id, priority, enabled, text}]}`. Only `text` is English.

Compiled rule:
```json
{ "id": "...", "when": <condition>, "then": {"decision","reason","freeze"}, "stop": bool }
```
Condition: `{fact, op, value}` | `{all:[...]}` | `{any:[...]}` | `{not: c}`. Max 5 levels.

### Evaluation
- Skip `enabled: false`.
- Order: `priority` ascending, ties by `id` ascending codepoint.
- Each matching rule appends its `id` to `matched_rules` and its reason to `reason_codes`. If matched rule has `stop`, end.
- Final decision: **open question, see §10.** Night 0 only shows one match.
- No match → ruleset `default` decision and reason, `matched_rules: []`.
- Failed SESSION_START compile → night runs with no rules (default always). Failed RULES_UPDATE → previous ruleset stays.

### Operators
| op | True when |
|---|---|
| eq / neq | Same JSON type and equal / not equal. Strings exact. |
| gt, gte, lt, lte | Fact is a number, numeric compare |
| in / not_in | Fact equals one / none of array elements (different type never equals). Empty: in false, not_in true |
| contains_any | Fact is string; after NFC + lowercase both sides, contains any element as substring. Empty array false. Empty-string element matches any present string |
| is_missing | Fact missing or null |

Every op except `is_missing` is **false** if fact missing, null or wrong type (including `neq` and `not_in`). `not` then flips it to true — intended. Booleans are not numbers. Numbers may exceed 32 bits.

### How desk speaks (parser conventions)
- "X or more" / "at least X" = gte. "X or less" / "no more than X" = lte. "more than X" = gt. "less than X" = lt.
- "is not equal to" / "is something other than" = neq. "it is not the case that …" = not. "is missing or null" = is_missing.
- "is one of" = in. "is none of" = not_in. "contains any of these, ignoring case" = contains_any.
- "both … and", "either … or", "all of these", "any one of these", "three things: …" = grouping.
- Numbers in digits exactly. Quoted strings exact. Type named when differs: "the number 1", "the string \"7000\"".
- Enum plain words: "sent by RTGS", "elderly customers", "aged 60 or more" = "60+".
- Outcome words: approve / hold / decline; "as an account takeover" etc.; "with no fraud reason" = NONE; "and freeze the account" = freeze; "don't check any further rules" = stop true; "keep checking the rest" = stop false.
- Outgoing payments always said with four kinds (transfers, MFS cash-outs, card payments, bill payments).
- A rule may mention something not in keyword table (risk score, unsupported window) → that fact is **missing**. Never compute it.
- Desk text decides, not memo or reason code. Don't add own fraud checks.

## 8. Facts (keyword table)

### Event fields `event.<path>`
Any dotted path of current event. Absent or null = missing. `""` is present.

### Built-in facts
| Fact | Type | Value |
|---|---|---|
| account.balance | int | Available balance before this event. Money-out only |
| txn.hour | int | Dhaka hour of `ts`, 0–23. Money-out only |
| txn.geo_is_home | bool | `geo === customer.home_geo`. Money-out with geo; else missing |
| txn.amount_pct_of_monthly_avg | int | `floor(amount*100 / max(1, avg_monthly_out))`. Money-out only |
| counterparty.is_new | bool | `first_seen === null`. TRANSFER only |
| counterparty.first_seen_days | int | Days between `first_seen` and event date, Dhaka calendar. Missing if null. TRANSFER only |
| counterparty.confirmed_fraud | bool | Payee had FRAUD verdict on earlier transfer. TRANSFER only |
| counterparty.mins_since_beneficiary_add | int | Whole minutes since customer last added this payee (beneficiary.account_id = counterparty.account_id). Missing if never. TRANSFER only |

### Features `f.<name>`
History = every valid, non-duplicate event already processed in this night, in seq order, any decision. Window "W minutes before" = `ts ∈ [t−W, t]` (both ends). "Minutes since" = floor. Key: past event counts only if same key value as current; current has no key value → feature missing. "Out" = TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY. Current event excluded unless marked **incl**.

| Feature | Kind | Events | Key | Window | Filter / notes | Empty |
|---|---|---|---|---|---|---|
| f.agents_90m | distinct agent_id | MFS_CASHOUT | account_id | 90 | **incl** | 0 |
| f.bills_20m | count | BILL_PAY | account_id | 20 | | 0 |
| f.card_30m | count | CARD_TXN | card_id | 30 | | 0 |
| f.card_cnt_5m | count | CARD_TXN | card_id | 5 | | 0 |
| f.card_count_10m | count | CARD_TXN | card_id | 10 | | 0 |
| f.card_max_120m | max amount | CARD_TXN | card_id | 120 | **incl** | missing |
| f.card_max_30m | max amount | CARD_TXN | card_id | 30 | | missing |
| f.card_txn_15m | count | CARD_TXN | card_id | 15 | | 0 |
| f.cash_count_60m | count | MFS_CASHOUT | customer.id | 60 | | 0 |
| f.cash_max_45m | max amount | MFS_CASHOUT | account_id | 45 | | missing |
| f.cashouts_10m | count | MFS_CASHOUT | account_id | 10 | | 0 |
| f.cp_senders_30m | distinct account_id | TRANSFER | counterparty.account_id | 30 | **incl** | 0 |
| f.cust_amt_60m | sum amount | TRANSFER, LOGIN | customer.id | 60 | skip no amount | 0 |
| f.dev_big_60m | count | TRANSFER, MFS_CASHOUT | device_id | 60 | amount ≥ 10000 | 0 |
| f.dev_fail_30m | count | LOGIN | device_id | 30 | success = false | 0 |
| f.dev_people_60m | distinct customer.id | LOGIN, TRANSFER | device_id | 60 | | 0 |
| f.devices_60m | distinct device_id | LOGIN | customer.id | 60 | | 0 |
| f.failed_25m | count | LOGIN | customer.id | 25 | success = false | 0 |
| f.failed_logins_{20,30,45,60}m | count | LOGIN | customer.id | N | success = false | 0 |
| f.last_memo | latest memo | TRANSFER | account_id | – | missing if none / no memo | missing |
| f.last_out_memo | latest memo | TRANSFER, MFS_CASHOUT | account_id | – | | missing |
| f.last_reset_method | latest method | PASSWORD_RESET | customer.id | – | | missing |
| f.mins_since_device_change | minutes since latest | DEVICE_CHANGE | customer.id | – | | missing |
| f.mins_since_fail | minutes since latest | LOGIN | customer.id | – | success = false | missing |
| f.mins_since_login | minutes since latest | LOGIN | customer.id | – | success = true | missing |
| f.mins_since_out | minutes since latest | out | account_id | – | | missing |
| f.mins_since_reset | minutes since latest | PASSWORD_RESET | customer.id | – | | missing |
| f.mins_since_sim_swap | minutes since latest | SIM_SWAP | customer.id | – | | missing |
| f.new_device | latest new_device_id | DEVICE_CHANGE | customer.id | – | | missing |
| f.out_cnt_60m | count | out | account_id | 60 | | 0 |
| f.out_count_{10,15,20,25,30}m | count | out | account_id | N | | 0 |
| f.out_new_sum_90m | sum amount | TRANSFER | account_id | 90 | first_seen missing or null | 0 |
| f.out_sum_30m_inc | sum amount | out | account_id | 30 | **incl** | 0 |
| f.out_sum_{15,30,60,90}m | sum amount | out | account_id | N | | 0 |
| f.payers_60m | distinct account_id | TRANSFER | counterparty.account_id | 60 | | 0 |
| f.senders_15m | distinct account_id | TRANSFER | counterparty.account_id | 15 | **incl** | 0 |
| f.senders_to_cp_60m | distinct account_id | TRANSFER | counterparty.account_id | 60 | **incl** | 0 |
| f.small_card_10m | count | CARD_TXN | card_id | 10 | amount ≤ 100 | 0 |
| f.tr_max_60m | max amount | TRANSFER | account_id | 60 | | missing |

Any other window (e.g. `f.failed_logins_15m`) is undefined → missing.
Features are computed only for events that reach step 4. A new rule's feature sees all history from before the RULES_UPDATE.

## 9. Architecture

```
POST /decide
  parse JSON ─ 400 MALFORMED_JSON
  validate envelope + type + fields ─ 400
  session lookup ─ 400 UNKNOWN_SESSION (except SESSION_START)
  duplicate check (stored seq) ─ same → stored reply; differs → 409
  stale check (seq given up / already passed) ─ 409 STALE_SEQ
  enqueue in session reorder buffer; await own turn (gap timer 1500 ms)
  process in seq order:
    SESSION_START → create night, compile rules
    RULES_UPDATE → compile rules
    ANALYST_VERDICT → resolve hold
    money event → pipeline §6
    other → ACK
    append to history, store response
  reply
```

Modules (one owner each):
1. **server + validation + errors** — HTTP layer, all 400 codes, field type checks per event type.
2. **sequencer** — per-session reorder buffer, gap timeout, duplicates, stale, stored responses, per-session serialization.
3. **ledger + pipeline** — balances, holds, freezes, hold capacity per hour, verdicts, INTERNAL credits.
4. **rule compiler** — English → compiled JSON rule (LLM with keyword table in prompt, temperature 0, cache by text; validate keywords/ops; fall back to 422 on failure). Compile all rules of a ruleset in parallel; must finish in < 8 s.
5. **evaluator + features** — condition evaluation with strict types, built-in facts, every feature in §8, `facts` output.

Hosting: always-on single instance (in-memory state must survive the full 48 h; a restart wipes running nights). Health OK with cold start, but sleeping free tiers that restart mid-night lose state.

## 9a. Why we need an LLM (or a parser)

Rules arrive as plain English sentences, for example:

> "If the customer's SIM was swapped 60 minutes ago or less, and it's a transfer to a payee they have never paid before, ... then decline it as an account takeover, freeze the account, and don't check any further rules."

The engine cannot run a sentence. It needs the rule as data:

```json
{ "when": { "all": [
    { "fact": "f.mins_since_sim_swap", "op": "lte", "value": 60 },
    { "fact": "counterparty.is_new", "op": "eq", "value": true } ] },
  "then": { "decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": true },
  "stop": true }
```

Turning the sentence into that JSON is the only step that needs language understanding. Everything else (ordering, balances, features, evaluation) is ordinary code.

The wording changes between rulesets and hidden nights use rules we have never seen, so a fixed regex is brittle. Plan: regex for the outcome part (fixed words: decline / hold / approve, reason, freeze, stop), LLM for the condition part, results cached by rule text. If the compile fails we answer 422 and the night continues with the default decision.

## 10. Open questions (decide or test fast)

0. **Missing doc.** Problem statement refers to a third file, *Night Watch Participant Guidelines* (conduct + submission form). Not in `problem_set/`. Get it from official channel.
1. **Final decision with multiple matches, no stop.** Not stated anywhere in either PDF (checked raw text). Options: last matched rule wins; most severe wins (DECLINE > HOLD > APPROVE); first matched wins. `reason_codes` = reasons of all matched rules in order. Pick one, document it, keep easy to change.
2. **Payload comparison for duplicates.** Compare full event excluding `received_at`? Safer: compare everything except `received_at`.
3. **Timeout behavior of an out-of-order event when gap is never filled:** after 1500 ms, process it; missing seqs are "given up" and later copies get STALE_SEQ.
4. **Validation order** when an event is a duplicate of a stored seq but also invalid: grader says one problem per invalid event, so order rarely matters. Default: JSON → envelope → type → session → fields → account → duplicate/stale.
5. **Rule compiler approach**: LLM (needs API key and latency budget) vs hand-written pattern parser (fast, deterministic, brittle on new wording). Recommend LLM + cache + validation.
6. **`txn.hour` and hold-capacity hour** use the `ts` local time (+06:00), so just read the HH part of `ts`.
7. **SESSION_START already exists** (new seq 1 on existing session, different payload) → 409 PAYLOAD_MISMATCH via duplicate rule.

## 11. Night 0 check (P-03)

Expected seq 6 TRANSFER 15000 from A-113 (balance 80000):
- Rules R-2 live. R-ATO-02: sim swap 15 min ≤ 60 ✓, is_new ✓, amount 15000 < 50000 ✗, out_count_10m 0 ✗ → no match.
- R-ATO-03: failed_logins_45m = 2 (seq 2 at 22:40 is outside 45 min of 23:20? 23:20 − 45 = 22:35 → inside; seq 3 at 23:03 inside) ✓, sim swap ✓ → HOLD ACCOUNT_TAKEOVER.
- Response: HOLD, `["ACCOUNT_TAKEOVER"]`, `["R-ATO-03"]`, `[]`, balance_after 65000, facts `{f.mins_since_sim_swap:15, counterparty.is_new:true, f.out_count_10m:0, f.failed_logins_45m:2}`.
- Seq 3 and 4 arrive as order [4, 3]: seq 4 must wait for seq 3.

Use this file as first test: replay deliveries in order (concurrently within `ooo` waves), compare status + body.
