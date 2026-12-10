# Night Watch — Implementation Plan (3 people, parallel, FastAPI)

Read with [SPEC.md](../SPEC.md). Problem PDFs and Night 0 are in [problem_set/](../problem_set/). Spec sections are referenced as §n.

Stack: **Python 3.11 + FastAPI + uvicorn**, one process, **one worker**, all state in memory, everything `async` on one event loop.
Dependencies (`requirements.txt`, already in repo): `fastapi`, `uvicorn[standard]`, `pydantic`, `httpx`, `pytest`, plus the LLM SDK of P3's provider (async client).
Deploy uses the repo's `Dockerfile` (Python 3.12, uvicorn default = 1 worker). Locally use Python 3.11+ (`uv` or Homebrew). macOS system Python 3.9 is too old.

**Change from the initial scaffold:** `AGENTS.md` said "models in app/schemas.py". Not for `/decide`: see trap 1. `app/logic.py` and `app/schemas.py` are replaced by the module layout in Section 2.

Owners:
- **P1 — Edge**: HTTP app, validation, sequencer (order / duplicates / gaps), replay harness, deploy, README.
- **P2 — Bank**: night state, ledger, decision pipeline, holds, verdicts, freezes, all features (`f.*`).
- **P3 — Brain**: rule compiler (English to JSON), condition evaluator, built-in facts, `facts` output, explanation.

Nobody edits another owner's files. Integration only through the interfaces in Section 2.

---

## 0. FastAPI traps (everyone reads this)

1. **No Pydantic models on `/decide`.** FastAPI auto-validation returns its own 422 body, which is always wrong here. Take `request: Request`, read `await request.body()`, parse with `json.loads` yourself.
2. **One worker only.** `--workers 1`. Several workers = several separate memories = broken sessions.
3. **`bool` is a subclass of `int` in Python.** `isinstance(True, int)` is `True`. Always use `type(x) is int` for integers and a `json_type()` helper for comparisons (Section 2.1). Also `{1, True}` is a one-element set: key distinct sets by `(json_type(v), v)`.
4. `json.loads` accepts `NaN` / `Infinity`. Reject them: `json.loads(raw, parse_constant=_reject)` → `MALFORMED_JSON`.
5. `1.0` parses as `float`. `amount: 1.0` is not an integer → `INVALID_FIELD`. Use `type(x) is int`.
6. Never block the event loop: no `time.sleep`, no sync HTTP client for the LLM. Use `asyncio` and the async SDK client.
7. Return bodies with `JSONResponse(status_code=..., content=...)`. `None` serializes to `null`.

---

## 1. Timeline (today, BST)

| Time | P1 | P2 | P3 |
|---|---|---|---|
| 18:30–18:45 | Replace scaffold with stubs of Section 2 (delete `logic.py`, `schemas.py`), push. Repo exists, all are collaborators | Read §6, §8 features | Get LLM API key, read §7 |
| 18:45–19:15 | `main.py`, `validate.py` | `night.py` skeleton + ledger | Compiler prompt + first LLM call on Night 0 rules |
| 19:15–19:30 | Deploy stub; `/health` live over HTTPS | | |
| 19:30–20:30 | `sequencer.py`, replay harness | `features.py` (data-driven table), verdicts, hold capacity | `evaluator.py`, `facts.py`, compiler validation + cache |
| 20:30 | **Integration 1**: Night 0 replay passes end to end | | |
| 20:30–21:15 | Synthetic tests: duplicates, stale, gap, invalid | Synthetic tests: INTERNAL, verdicts, freeze, capacity | Rephrase Night 0 rules 10 ways, check compiled output |
| 21:15 | **Integration 2**, redeploy | | |
| 21:30 | **Code freeze.** Final deploy. Health + replay against live URL | | Record explanation video (P3 + P2) |
| 21:45 | **Submit form** (P1). Nobody pushes or redeploys after | | |

Rule: anything not working by 21:15 is cut, not fixed.

---

## 2. Repo layout and interfaces

```
night-watch/
  SPEC.md               source of truth (problem distilled)
  AGENTS.md / CLAUDE.md agent instructions
  docs/PLAN.md          this file
  problem_set/          official PDFs + Night 0 json
  requirements.txt
  Dockerfile            CMD uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}  (1 worker: never add --workers)
  README.md             setup, run, stack, AI tools used, credits
  app/
    __init__.py
    main.py             P1  FastAPI app, /health, /decide, body parse, response writing
    validate.py         P1  shape and type validation, 400 codes
    sequencer.py        P1  per-session ordering, duplicates, gaps, stored replies
    canon.py            P1  canonical JSON for payload comparison
    jsontypes.py        P1  json_type(), is_int(), MISSING helpers (shared, read-only for others)
    timeutil.py         P2  ts helpers (shared, read-only for others)
    night.py            P2  Night class: state + async process(evt)
    features.py         P2  every f.* feature
    compiler.py         P3  async compile_ruleset(rules_json)
    prompt.py           P3  LLM system prompt + few-shot
    evaluator.py        P3  evaluate_ruleset(ruleset, ctx)
    facts.py            P3  get_fact(keyword, ctx), built-ins, facts output
    explain.py          P3  explanation string
  scripts/
    replay.py           P1  replays a night JSON file against a base URL
  tests/
    test_api.py         pytest (health, 404) — extend with one test per error code
    nights/             night0.json + synthetic night files (same format as Night 0)
```

Local run: `uvicorn app.main:app --reload --port 8000` (reload only locally).

### 2.1 Shared helpers

`jsontypes.py` (P1, first 10 minutes):
```python
def json_type(x):
    if x is None: return "null"
    if type(x) is bool: return "boolean"
    if type(x) in (int, float): return "number"
    if type(x) is str: return "string"
    if type(x) is list: return "array"
    if type(x) is dict: return "object"
    return "other"

def is_int(x):  return type(x) is int          # rejects True, 1.0, "1"
def is_str(x):  return type(x) is str
```

`timeutil.py` (P2, first 10 minutes):
```python
from datetime import datetime, date
def ts_sec(ts: str) -> int:   return int(datetime.fromisoformat(ts).timestamp())
def dhaka_hour(ts: str) -> int: return int(ts[11:13])     # ts is always +06:00
def dhaka_date(ts: str) -> str: return ts[:10]
def hour_key(ts: str) -> str:   return ts[:13]            # capacity bucket "2026-12-10T23"
def days_between(d1: str, d2: str) -> int:                # d2 - d1, YYYY-MM-DD
    return (date.fromisoformat(d2) - date.fromisoformat(d1)).days
```

### 2.2 Result shape (every layer returns this)
```python
Result = tuple[int, dict]       # (status, body)
(200, {...}) | (400, {"error": "MISSING_FIELD"}) | (409, {...}) | (422, {"error": "COMPILATION_FAILED"})
ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}
```
Always return a **fresh copy** of ACK (`dict(ACK, reason_codes=["NONE"], ...)` or a function), never a shared mutable dict.

### 2.3 P1 → P2
```python
# night.py
async def create_night(start_evt: dict) -> tuple["Night", Result]   # Result is ACK or 422

class Night:
    accounts: dict[str, Account]        # Account: customer_id, available, frozen
    async def process(self, evt: dict) -> Result   # evt valid, new, in seq order
```
P1 calls `night.process` strictly one event at a time per session, in seq order. P2 never thinks about ordering.

### 2.4 P2 → P3
```python
# compiler.py
async def compile_ruleset(rules_json: dict) -> dict | None
# -> {"default": {"decision","reason"}, "rules": [Compiled, ...]}  or None on failure
# Compiled = {"id","priority","enabled","when","then":{"decision","reason","freeze"},"stop"}
# rules sorted by (priority, id)  — Python str compare is codepoint order

# evaluator.py
def evaluate_ruleset(ruleset: dict, ctx: "Ctx") -> dict
# -> {"decision", "reason_codes", "matched_rules", "freeze_requested", "facts"}

# Ctx built by P2 (dataclass in evaluator.py):
@dataclass
class Ctx:
    evt: dict
    history: list[dict]            # earlier processed events of this night, seq order (excludes evt)
    balance_before: int            # available balance of evt["account_id"] before this event
    confirmed_fraud: set[str]      # payee account ids with FRAUD verdict
    feature: Callable[[str], Any]  # P2's features bound to (evt, history); MISSING = None

# explain.py
def explain(decision, reason_codes, matched_rules, facts) -> str
```

Missing value convention: **`None` = missing or null** everywhere. Output `null` in JSON.

---

## 3. P1 — Edge (app, validation, sequencer, deploy)

### 3.1 `main.py`
```python
app = FastAPI()

@app.get("/health")
async def health(): return {"status": "ok"}

@app.post("/decide")
async def decide(request: Request):
    raw = await request.body()
    try:
        evt = json.loads(raw, parse_constant=_reject)     # _reject raises ValueError
    except Exception:
        return err(400, "MALFORMED_JSON")
    if type(evt) is not dict:
        return err(400, "MALFORMED_JSON")
    bad = validate_shape(evt)
    if bad: return JSONResponse(status_code=bad[0], content=bad[1])
    status, body = await sequencer.submit(evt)
    return JSONResponse(status_code=status, content=body)
```
- Wrap `decide` body in `try/except Exception` → log, return 500 JSON. Never fake an ACK.
- Add exception handler for `RequestValidationError` returning 400 `MALFORMED_JSON` (safety net; should never fire).
- Log one line per request (session, seq, type, status) to stdout. No body logging (speed).

### 3.2 `validate.py` — `validate_shape(evt) -> Result | None` (no session knowledge)
Check order (first hit wins):
1. Envelope: `session_id`, `seq`, `type`, `ts`, `received_at` absent or `None` → `MISSING_FIELD`.
2. `type` not one of the 15 types → `UNKNOWN_TYPE`.
3. Required fields of the type (SPEC §3 table) absent or `None` → `MISSING_FIELD`. Nested: `customer` 7 fields, `counterparty.{account_id,bank,name}`, `counterparty` must **contain key** `first_seen` (value may be `None`), `beneficiary.{account_id,bank,name}`, `merchant.{id,category,country}`, `config.{night_start,night_end,hold_capacity_per_hour,gap_timeout_ms,accounts,rules}`. `memo` optional.
4. Types / values → `INVALID_FIELD`:
   - `session_id` str; `seq` `is_int` and ≥ 1; `ts`, `received_at`, `night_start`, `night_end` match `^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00$` and `datetime.fromisoformat` succeeds.
   - `amount` `is_int` and > 0.
   - Enums: `rail` {NPSB, BEFTN, RTGS, INTERNAL}, `entry_mode` {ONLINE, POS}, `verdict` {FRAUD, LEGIT}, `customer.segment`, `customer.age_band`.
   - `success` `type(x) is bool`. `ref_seq` `is_int` ≥ 1. `customer.account_age_days`, `last_active_days`, `avg_monthly_out` `is_int` ≥ 0.
   - Id / text fields `is_str`: `account_id`, `device_id`, `geo`, `agent_id`, `card_id`, `method`, `source`, `source_country`, `biller_category`, `old_device_id`, `new_device_id`, all block strings. `memo` str if present and not `None`. `first_seen` `None` or `YYYY-MM-DD` that `date.fromisoformat` accepts.
   - Block fields (`customer`, `counterparty`, `merchant`, `beneficiary`, `config`) must be `dict`, else `INVALID_FIELD`.
   - `config.accounts` list of dicts `{account_id str, customer_id str, balance is_int}`; `hold_capacity_per_hour`, `gap_timeout_ms` `is_int` ≥ 0. `config.rules` / `rules` must be dict (never validate deeper).

Session checks (`UNKNOWN_SESSION`, `UNKNOWN_ACCOUNT`) live in the sequencer.

### 3.3 `canon.py`
```python
def canon(evt):
    e = {k: v for k, v in evt.items() if k != "received_at"}
    return json.dumps(e, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
```
`received_at` excluded (network metadata; SPEC open question 2). `json.dumps` keeps `1`, `1.0`, `true` distinct.

### 3.4 `sequencer.py` — Out-of-order (12) + Idempotency (9) + Concurrency (12)

```python
@dataclass
class Session:
    night: Night | None = None
    gap_s: float = 1.5                      # config.gap_timeout_ms / 1000
    next_seq: int = 1
    stored: dict[int, tuple[str, Result]] = field(default_factory=dict)        # seq -> (canon, result), incl. 422
    pending: dict[int, tuple[dict, str, asyncio.Future]] = field(default_factory=dict)
    busy: bool = False
    gap_handle: asyncio.TimerHandle | None = None

sessions: dict[str, Session] = {}
```

`async def submit(evt) -> Result`:
1. `type == "SESSION_START"`:
   - Session exists → duplicate check (step 4 / 5): same canon → stored or pending result, else 409 `PAYLOAD_MISMATCH`.
   - Else: create `Session` **before any await** (a concurrent duplicate must see it). Put seq 1 in `pending` with a Future, `busy = True`, `night, result = await create_night(evt)`, store seq 1, `next_seq = 2`, set Future result, `busy = False`, `pump()`. Return result.
2. Session missing → 400 `UNKNOWN_SESSION`.
3. `account_id` present and not in `night.accounts` → 400 `UNKNOWN_ACCOUNT`. TRANSFER with `rail == "INTERNAL"` and `counterparty.account_id` not in accounts → 400 `UNKNOWN_ACCOUNT`. (If `night` is still being created, await the seq 1 Future first.)
4. `seq in stored`: canon equal → return stored result. Else 409 `PAYLOAD_MISMATCH`.
5. `seq in pending`: canon equal → `return await asyncio.shield(fut)` (same Future, same answer). Else 409.
6. `seq < next_seq` (slot given up) → 409 `STALE_SEQ`.
7. `fut = loop.create_future()`, add to `pending`, `pump()`, `return await fut`.

`pump()` — schedule as a task so it never runs twice:
```python
def pump(s):
    if s.busy: return
    if s.gap_handle: s.gap_handle.cancel(); s.gap_handle = None
    if s.next_seq in s.pending:
        s.busy = True
        asyncio.create_task(_run(s))
    elif s.pending:                                   # hole: later event waiting
        s.gap_handle = loop.call_later(s.gap_s, _give_up, s)

async def _run(s):
    try:
        while s.next_seq in s.pending:
            evt, c, fut = s.pending[s.next_seq]
            try:
                result = await s.night.process(evt)
            except Exception:
                log; result = (500, {"error": "INTERNAL"})
            s.stored[s.next_seq] = (c, result)
            del s.pending[s.next_seq]
            if not fut.done(): fut.set_result(result)
            s.next_seq += 1
    finally:
        s.busy = False
        pump(s)

def _give_up(s):
    s.gap_handle = None
    if s.pending and s.next_seq not in s.pending:
        s.next_seq = min(s.pending)                   # given-up seqs: < next_seq and not stored
    pump(s)
```
Notes:
- Gap timer starts when the hole is detected; cancelled and restarted whenever `pump` runs. A compiling RULES_UPDATE is `busy`, not a hole, so no timer runs during compile.
- Given-up seqs are `< next_seq` and not in `stored` → later copies get `STALE_SEQ`.
- Duplicate copies share the original Future: same answer, even while the first is still waiting.
- Sessions never share state → Isolation marks.
- Memory: drop a session 30 min after its SESSION_END is stored (`loop.call_later(1800, sessions.pop, sid, None)`).

### 3.5 `scripts/replay.py`
`python scripts/replay.py <night.json> [base_url]` with `httpx.AsyncClient`:
- Rewrite `session_id` to a random one per run.
- Walk `deliveries`. Consecutive deliveries with `wave == "ooo"` and same `block` are sent concurrently (`asyncio.gather`, stagger 0–100 ms in listed order). Others one by one, awaiting each.
- Compare `status` and every body field except `explanation`; for `facts` compare each expected key. Print PASS / FAIL with diff.

### 3.6 Deploy (19:15)
- Always-on single instance (Railway / Fly with 1 machine always running / Render paid). No autosleep, max 1 instance (state is in memory).
- Build from `Dockerfile`. Do not add `--workers`.
- Env: `PORT`, `LLM_API_KEY`, `LLM_MODEL`, `MULTI_POLICY`.
- Verify: `curl https://<url>/health`, then `python scripts/replay.py problem_set/Night_Watch_Night_0.json https://<url>`.

### 3.7 README (P1, 21:15)
Setup, run, stack, LLM provider + model, AI coding assistants used (list every one), credits.

---

## 4. P2 — Bank (night, ledger, pipeline, features)

### 4.1 `create_night(start_evt)`
```python
@dataclass
class Account: customer_id: str; available: int; frozen: bool = False
@dataclass
class Hold: account_id: str; amount: int; open: bool; internal_to: str | None

n.accounts = {a["account_id"]: Account(a["customer_id"], a["balance"]) for a in config["accounts"]}
n.holds: dict[int, Hold] = {}
n.capacity_used: dict[str, int] = {}
n.capacity_per_hour = config["hold_capacity_per_hour"]
n.confirmed_fraud: set[str] = set()
n.history: list[dict] = []                # processed valid events, seq order
n.by_seq: dict[int, dict] = {}
n.default = config["rules"]["default"]
n.ruleset = await compile_ruleset(config["rules"])     # None -> 422, night still exists, default only
n.history.append(start_evt)
return n, (ACK if n.ruleset else (422, {"error": "COMPILATION_FAILED"}))
```

### 4.2 `Night.process(evt)` by type
Append `evt` to `history` and `by_seq` **after** computing the result (features see only earlier events).

- `RULES_UPDATE`: `r = await compile_ruleset(evt["rules"])`. ok → `self.ruleset = r`, `self.default = evt["rules"]["default"]`, ACK. Fail → keep previous, 422.
- `ANALYST_VERDICT` (§6):
  - `h = self.holds.get(ref_seq)`; if `h and h.open`:
    - FRAUD: `acct.available += h.amount`; `h.open = False`.
    - LEGIT: `h.open = False` (reservation becomes the debit); if `h.internal_to`: credit that account.
  - If `by_seq.get(ref_seq)` is a TRANSFER and verdict FRAUD: `confirmed_fraud.add(its counterparty.account_id)`, whatever we decided.
  - ACK.
- `SALARY_CREDIT`, `REMITTANCE_IN`: `available += amount` (even if frozen). Body: APPROVE, `["NONE"]`, `[]`, `[]`, `balance_after`, `explanation`. No `facts`.
- `TRANSFER`, `MFS_CASHOUT`, `CARD_TXN`, `BILL_PAY`: pipeline 4.3.
- Everything else (LOGIN, SIM_SWAP, …, SESSION_END): ACK.

### 4.3 Money-out pipeline (exact order, §6)
```python
acct = self.accounts[evt["account_id"]]
if acct.frozen:                 -> DECLINE ["ACCOUNT_FROZEN"],     [], [], balance_after=acct.available
if acct.available < amount:     -> DECLINE ["INSUFFICIENT_FUNDS"], [], [], balance_after=acct.available
cache = {}
ctx = Ctx(evt, self.history, acct.available, self.confirmed_fraud,
          feature=lambda name: compute_feature(name, evt, self.history, cache))
if self.ruleset: r = evaluate_ruleset(self.ruleset, ctx)
else: r = {"decision": self.default["decision"], "reason_codes": [self.default["reason"]],
           "matched_rules": [], "freeze_requested": False, "facts": {}}
# step 5
decision, reasons = r["decision"], r["reason_codes"]
if decision == "HOLD":
    k = hour_key(evt["ts"])
    if self.capacity_used.get(k, 0) >= self.capacity_per_hour:
        decision, reasons = "APPROVE", ["HOLD_CAPACITY_EXCEEDED"]
    else:
        self.capacity_used[k] = self.capacity_used.get(k, 0) + 1
# step 6
actions = [{"type": "FREEZE", "account_id": evt["account_id"]}] if decision == "DECLINE" and r["freeze_requested"] else []
if actions: acct.frozen = True
# step 7
internal_to = evt["counterparty"]["account_id"] if evt["type"] == "TRANSFER" and evt["rail"] == "INTERNAL" else None
if decision == "APPROVE":
    acct.available -= amount
    if internal_to: self.accounts[internal_to].available += amount
elif decision == "HOLD":
    acct.available -= amount
    self.holds[evt["seq"]] = Hold(evt["account_id"], amount, True, internal_to)
body = {decision, reason_codes, matched_rules, actions, balance_after: acct.available, facts: r["facts"], explanation}
```
No `await` inside the pipeline: it runs atomically on the event loop, so concurrent requests cannot double-spend.

### 4.4 `features.py` — Facts & features (18 marks)
Data-driven: one table, one generic engine.
```python
OUT = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")
KEY = {
    "account":  lambda e: e.get("account_id"),
    "customer": lambda e: (e.get("customer") or {}).get("id"),
    "card":     lambda e: e.get("card_id"),
    "device":   lambda e: e.get("device_id"),
    "payee":    lambda e: (e.get("counterparty") or {}).get("account_id"),
}
amt = lambda e: e.get("amount")
F = {
 "f.agents_90m":       dict(kind="distinct", of=lambda e: e.get("agent_id"), types=("MFS_CASHOUT",), key="account", win=90, incl=True),
 "f.bills_20m":        dict(kind="count", types=("BILL_PAY",), key="account", win=20),
 "f.card_30m":         dict(kind="count", types=("CARD_TXN",), key="card", win=30),
 "f.card_cnt_5m":      dict(kind="count", types=("CARD_TXN",), key="card", win=5),
 "f.card_count_10m":   dict(kind="count", types=("CARD_TXN",), key="card", win=10),
 "f.card_max_120m":    dict(kind="max", types=("CARD_TXN",), key="card", win=120, incl=True),
 "f.card_max_30m":     dict(kind="max", types=("CARD_TXN",), key="card", win=30),
 "f.card_txn_15m":     dict(kind="count", types=("CARD_TXN",), key="card", win=15),
 "f.cash_count_60m":   dict(kind="count", types=("MFS_CASHOUT",), key="customer", win=60),
 "f.cash_max_45m":     dict(kind="max", types=("MFS_CASHOUT",), key="account", win=45),
 "f.cashouts_10m":     dict(kind="count", types=("MFS_CASHOUT",), key="account", win=10),
 "f.cp_senders_30m":   dict(kind="distinct", of=lambda e: e.get("account_id"), types=("TRANSFER",), key="payee", win=30, incl=True),
 "f.cust_amt_60m":     dict(kind="sum", types=("TRANSFER", "LOGIN"), key="customer", win=60),
 "f.dev_big_60m":      dict(kind="count", types=("TRANSFER", "MFS_CASHOUT"), key="device", win=60, filter=lambda e: is_int(amt(e)) and amt(e) >= 10000),
 "f.dev_fail_30m":     dict(kind="count", types=("LOGIN",), key="device", win=30, filter=lambda e: e.get("success") is False),
 "f.dev_people_60m":   dict(kind="distinct", of=lambda e: (e.get("customer") or {}).get("id"), types=("LOGIN", "TRANSFER"), key="device", win=60),
 "f.devices_60m":      dict(kind="distinct", of=lambda e: e.get("device_id"), types=("LOGIN",), key="customer", win=60),
 "f.failed_25m":       dict(kind="count", types=("LOGIN",), key="customer", win=25, filter=lambda e: e.get("success") is False),
 "f.last_memo":        dict(kind="latest", of=lambda e: e.get("memo"), types=("TRANSFER",), key="account"),
 "f.last_out_memo":    dict(kind="latest", of=lambda e: e.get("memo"), types=("TRANSFER", "MFS_CASHOUT"), key="account"),
 "f.last_reset_method":dict(kind="latest", of=lambda e: e.get("method"), types=("PASSWORD_RESET",), key="customer"),
 "f.mins_since_device_change": dict(kind="since", types=("DEVICE_CHANGE",), key="customer"),
 "f.mins_since_fail":  dict(kind="since", types=("LOGIN",), key="customer", filter=lambda e: e.get("success") is False),
 "f.mins_since_login": dict(kind="since", types=("LOGIN",), key="customer", filter=lambda e: e.get("success") is True),
 "f.mins_since_out":   dict(kind="since", types=OUT, key="account"),
 "f.mins_since_reset": dict(kind="since", types=("PASSWORD_RESET",), key="customer"),
 "f.mins_since_sim_swap": dict(kind="since", types=("SIM_SWAP",), key="customer"),
 "f.new_device":       dict(kind="latest", of=lambda e: e.get("new_device_id"), types=("DEVICE_CHANGE",), key="customer"),
 "f.out_cnt_60m":      dict(kind="count", types=OUT, key="account", win=60),
 "f.out_new_sum_90m":  dict(kind="sum", types=("TRANSFER",), key="account", win=90, filter=lambda e: (e.get("counterparty") or {}).get("first_seen") is None),
 "f.out_sum_30m_inc":  dict(kind="sum", types=OUT, key="account", win=30, incl=True),
 "f.payers_60m":       dict(kind="distinct", of=lambda e: e.get("account_id"), types=("TRANSFER",), key="payee", win=60),
 "f.senders_15m":      dict(kind="distinct", of=lambda e: e.get("account_id"), types=("TRANSFER",), key="payee", win=15, incl=True),
 "f.senders_to_cp_60m":dict(kind="distinct", of=lambda e: e.get("account_id"), types=("TRANSFER",), key="payee", win=60, incl=True),
 "f.small_card_10m":   dict(kind="count", types=("CARD_TXN",), key="card", win=10, filter=lambda e: is_int(amt(e)) and amt(e) <= 100),
 "f.tr_max_60m":       dict(kind="max", types=("TRANSFER",), key="account", win=60),
}
for n in (20, 30, 45, 60):
    F[f"f.failed_logins_{n}m"] = dict(kind="count", types=("LOGIN",), key="customer", win=n, filter=lambda e: e.get("success") is False)
for n in (10, 15, 20, 25, 30):
    F[f"f.out_count_{n}m"] = dict(kind="count", types=OUT, key="account", win=n)
for n in (15, 30, 60, 90):
    F[f"f.out_sum_{n}m"] = dict(kind="sum", types=OUT, key="account", win=n)
```
`compute_feature(name, evt, history, cache)`:
1. `name in cache` → return it. `d = F.get(name)`; none → `None` (unknown feature = missing).
2. `kv = KEY[d["key"]](evt)`; `kv is None` → `None`.
3. `t = ts_sec(evt["ts"])`. Candidates = `history` (+ `[evt]` if `incl`) where `e["type"] in types`, `KEY[key](e) == kv` with same `json_type` (past with no key value never counts), `filter(e)` passes, and if `win`: `t - win*60 <= ts_sec(e["ts"]) <= t`.
4. Reduce:
   - count → `len` (0 if none).
   - sum → sum of `amount` where `is_int` (0 if none).
   - max → max `amount`; none → `None`.
   - distinct → `len({(json_type(v), v) for v in values if v is not None})`; 0 if none.
   - latest → last candidate (history is seq order); `of(last)`; none → `None`.
   - since → last candidate; `(t - ts_sec(last["ts"])) // 60`; none → `None`.
5. Store in `cache`.

Speed: precompute `ts_sec` once per event (store as `evt["_t"]` in a private copy, or a parallel list). Nights are small, linear scan is fine.

### 4.5 P2 tests (`tests/nights/*.json`, same format as Night 0)
INTERNAL approve credits receiver; HOLD then LEGIT / FRAUD; verdict on non-hold; capacity 1 with 2 HOLDs same hour; freeze then later DECLINE ACCOUNT_FROZEN; insufficient funds; credit into frozen account.

---

## 5. P3 — Brain (compiler, evaluator, facts)

### 5.1 `compiler.py` — `async compile_ruleset(rules_json)`
1. Compile each rule's `text` → `{"when", "then", "stop"}` in **parallel**: `await asyncio.gather(*(compile_text(r["text"]) for r in rules))`.
2. Cache `dict[text, compiled]`: the grader replays the same texts across many nights. Also cache in-flight: `dict[text, asyncio.Task]` so 10 concurrent nights with the same text make one LLM call.
3. LLM call via async client, temperature 0, JSON-only output, `asyncio.wait_for(..., 6)`. One retry only if the first failed in < 2 s.
4. Validate output (fail → compile failure):
   - condition tree only `fact/op/value`, `all`, `any`, `not`; depth ≤ 5.
   - `op` in {eq, neq, gt, gte, lt, lte, in, not_in, contains_any, is_missing}.
   - `gt/gte/lt/lte` value `is_int`; `in/not_in/contains_any` value `list`.
   - `then.decision` in {APPROVE, HOLD, DECLINE}; `then.reason` in 5 families + NONE; `freeze` bool (force `False` unless DECLINE); `stop` bool.
   - `fact` any str. Unknown concepts allowed (read missing); prompt tells model to write `unknown:<words>`.
5. Any rule fails → return `None` (→ 422). Else merge with `id`, `priority`, `enabled`, sort by `(priority, id)`, return `{"default": rules_json["default"], "rules": [...]}`.

### 5.2 `prompt.py` — system prompt content
- Exact compiled-rule JSON schema (§7).
- Full keyword list: event fields, built-in facts, every feature with one-line meaning (copy the §8 rows incl. window and key, so "failed to log in ... in the 45 minutes before" → `f.failed_logins_45m`; a window not in the table → `unknown:`).
- Phrase → operator table and all desk conventions (§7): "X or more" / "at least" = gte, "more than" = gt, "X or less" / "no more than" = lte, "less than" = lt, "it is not the case that" = not, "is missing or null" = is_missing, "the number 1" = number, `the string "7000"` = string, "is one of" = in, "is none of" = not_in, "contains any of these, ignoring case" = contains_any, empty list wording, enum plain words → exact enum ("aged 60 or more" → `"60+"` with eq).
- Outcome words → decision / reason / freeze / stop.
- "Outgoing payments (transfers, MFS cash-outs, card payments or bill payments)" → OUT features.
- "a transfer to a payee they have never paid before" → `counterparty.is_new eq true` only (Night 0). Few-shot: both Night 0 rulesets with exact compiled JSON from §7.
- "Never add conditions that are not said. Never drop a said condition. Output JSON only."

### 5.3 `evaluator.py` — `evaluate_ruleset(ruleset, ctx)`
```python
matched = []
for r in ruleset["rules"]:                 # already sorted
    if not r["enabled"]: continue
    if eval_cond(r["when"], ctx):
        matched.append(r)
        if r["stop"]: break
facts = collect_facts(ruleset, ctx)        # all enabled rules, even after a stop
if not matched:
    decision, reasons, ids = default["decision"], [default["reason"]], []
else: policy below
freeze_requested = any(r["then"]["decision"] == "DECLINE" and r["then"].get("freeze") for r in matched)
```
**Multi-match policy (SPEC open question 1), `MULTI_POLICY` env, default `severe`:**
- `decision` = most severe matched (DECLINE > HOLD > APPROVE).
- `reason_codes` = matched reasons in evaluation order, de-duplicated, `NONE` removed; empty → `["NONE"]`.
- `matched_rules` = all matched ids in evaluation order.
- `first` / `last` alternatives implemented behind the same env var.

`eval_cond(c, ctx)`:
- `all` → `all(...)` (empty True). `any` → `any(...)` (empty False). `not` → `not eval_cond(...)`.
- Leaf: `v = get_fact(c["fact"], ctx)`; `op = c["op"]`; `val = c.get("value")`.
  - `is_missing`: `v is None`.
  - else `v is None` → False.
  - `eq` / `neq`: `json_type(v) != json_type(val)` → False; else `v == val` / `v != val`.
  - `gt/gte/lt/lte`: both `json_type == "number"`, else False.
  - `in` / `not_in`: `val` list; match = any `json_type(el) == json_type(v) and el == v`. `in` → match; `not_in` → not match. Empty: in False, not_in True.
  - `contains_any`: `json_type(v) == "string"`; `norm = lambda s: unicodedata.normalize("NFC", s).lower()`; any `json_type(el) == "string" and norm(el) in norm(v)`. Empty list False. `""` element matches any present string.
- Python ints are unbounded: >32-bit values just work.

### 5.4 `facts.py` — `get_fact(keyword, ctx)`
- `event.<path>`: walk dotted path through dicts on `ctx.evt`; absent / `None` / non-dict step → `None`. Lists not addressable.
- Built-ins (money-out only, else `None`; `is_out = evt["type"] in OUT`):
  - `account.balance` → `ctx.balance_before`.
  - `txn.hour` → `dhaka_hour(evt["ts"])`.
  - `txn.geo_is_home` → if `is_str(evt.get("geo"))`: `evt["geo"] == evt["customer"]["home_geo"]`; else `None`.
  - `txn.amount_pct_of_monthly_avg` → `amount * 100 // max(1, avg_monthly_out)`.
  - TRANSFER only: `counterparty.is_new` → `first_seen is None`; `counterparty.first_seen_days` → `days_between(first_seen, dhaka_date(evt["ts"]))` (`None` if null); `counterparty.confirmed_fraud` → `cp in ctx.confirmed_fraud`; `counterparty.mins_since_beneficiary_add` → latest BENEFICIARY_ADD in history with same `customer.id` and `beneficiary.account_id == cp`, `(t - t_add) // 60`; none → `None`.
- `f.*` → `ctx.feature(name)`.
- Anything else → `None`.

`collect_facts(ruleset, ctx)`: walk every **enabled** rule's condition, collect fact names, skip `event.*` and names not in the keyword table (`KNOWN = BUILTINS | set(F)`), return `{name: get_fact(name, ctx)}` (`None` → `null`).

### 5.5 `explain.py`
`"<DECISION> by <ids> (<reasons>); facts: k=v, ..."`, or `"<DECISION>: <system code>"`, or `"<DECISION> by default"`. Not scored; keep short.

### 5.6 P3 tests
- Compile both Night 0 rulesets; diff against the exact JSON in §7.
- 10 rephrasings of each (outcome first, "three things", negations, "the number 1", empty list) → identical output.
- Evaluator cases: missing fact with neq → False, `not` of it → True; `True` vs `1` never equal; contains_any NFC; empty all / any.
- Time a cold compile of a 6-rule ruleset: must be < 6 s.

---

## 6. Integration checklist (20:30 and 21:15)

1. `uvicorn app.main:app --port 8000`, `python scripts/replay.py problem_set/Night_Watch_Night_0.json http://localhost:8000` → all 7 deliveries PASS (seq 6: HOLD, balance 65000, 4 facts).
2. Send seq 6 again → identical response.
3. Send seq 6 with amount changed → 409 PAYLOAD_MISMATCH.
4. Night with seq 3 missing: seq 4 answers after ~1.5 s; later seq 3 → 409 STALE_SEQ.
5. 30 concurrent TRANSFERs on one account with balance for 10 → exactly 10 APPROVE.
6. Two sessions at once with the same account ids → no leakage.
7. Each 400 code once (bad JSON, `[]` body, `NaN` body, missing amount, amount `-5`, amount `1.0`, amount `true`, type `FOO`, unknown session, unknown account).
8. Same against the deployed URL.

## 7. Submission (P1, by 21:45)
Base URL, GitHub repo (public), explanation video link. Then **no more pushes or redeploys** until 12 Dec 22:00. Keep the host's billing / credit alive for 48 h.

---

## 8. P1 status (edge is done)

Built and committed on branch `kaif/edge`:

| File | What it does |
|---|---|
| `app/main.py` | `/health`, `/decide` (raw body parse), error responses, request logging |
| `app/validate.py` | `validate_shape(evt) -> Result | None`, all 400 codes except the session ones |
| `app/sequencer.py` | per-session ordering, gap timeout, duplicates, stale seq, stored replies |
| `app/canon.py` | `canon(evt)` — canonical JSON, `received_at` excluded |
| `app/jsontypes.py` | `json_type`, `is_int`, `is_str`, `is_bool` (shared, read-only for others) |
| `scripts/replay.py` | replays a night file against a base URL |
| `docs/DEPLOY.md` | deploy checklist |

`app/night.py` currently holds a **P1 stub** of P2's interface so the edge can be
tested alone. P2 replaces the bodies; the signatures must not change:

```python
async def create_night(start_evt: dict) -> tuple[Night, Result]   # ACK or 422
class Night:
    accounts: dict[str, Account]        # Account: customer_id, available, frozen
    async def process(self, evt: dict) -> Result
```

What the edge guarantees to P2/P3:

- `night.process(evt)` is called **strictly one event at a time per session, in
  seq order**. The event is already validated and already checked against
  `night.accounts`.
- A 400 never reaches `process`; it changes no state and does not take its
  seq's turn.
- A 422 **does** take its seq's turn: `process` returns it, the edge stores it,
  and a duplicate of that seq gets the same 422 back.
- `Night` may have `await`s in `process` (e.g. compiling a ruleset). The edge
  holds the session's turn while that happens; no other event of that session
  is processed in the meantime.
- The edge never mutates the event dict. `process` **may** add its own keys
  (a cached timestamp, for example): the edge computes `canon()` from a
  snapshot taken before the event is handed over, so duplicate detection is
  unaffected by what the pipeline does to the event.

`MULTI_POLICY` (P3) is read from the environment; default `severe`.

