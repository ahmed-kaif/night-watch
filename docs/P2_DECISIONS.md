# P2 — Bank layer: resolved decisions

Answers to the open questions, agreed by the team. Recorded here so the
code walkthrough has one source of truth. `SPEC.md` stays the source of truth
for the spec itself; this file records what we decided where the spec was
silent.

Branch: `feature/p2-bank`. Files owned by P2: `app/timeutil.py`,
`app/features.py`, `app/night.py`.

---

## 1. Multi-match with no `stop` — most severe wins

**Decision:** the most severe matched decision wins (DECLINE > HOLD > APPROVE).

This is a **best guess, not a settled fact.** Nothing in the problem
statement or the rule language settles it. Three things point this way:

- The desk can say "keep checking the rest". That only makes sense if a
  later rule can escalate the outcome. Under last-wins a later APPROVE could
  quietly undo a HOLD, which is odd for a fraud engine.
- Under first-wins, "keep checking" would only add reason codes.
- Step 6 says "final decision is DECLINE and any matched DECLINE rule has
  freeze". That wording assumes several rules can match and be combined.

**Ownership:** the switch lives in P3's `evaluate_ruleset`, so there is one
knob. `MULTI_POLICY` env var, default `severe`; `first` and `last` are the
alternatives. Allowed values must be documented at the top of
`app/evaluator.py`.

**Reason codes:** keep them as all matched reasons in evaluation order.
The statement says reason codes come "from the matched rules. Order matters."

The de-duplication and the "drop NONE" choice are a second guess stacked on
the first. They are a **sub-option** of the policy, not part of it: a
`severe` vs `severe_keepdup` style switch is cheap insurance. P3 should
decide; the organisers' clarification channel, if there is one, is worth
asking this single question — it is worth more marks than anything else here.

**P2's obligation:** P2 copies `decision`, `reason_codes`, `matched_rules`,
`freeze_requested` and `facts` out of the evaluator **verbatim**. It never
dedupes reasons, never drops `NONE`, and never reads the env var. So P2 is
correct under every policy.

**`freeze_requested` is independent of the policy:** it stays "any matched
DECLINE rule with `freeze: true`", which follows the statement literally.
P2's step 6 (`decision == "DECLINE"` and `freeze_requested`) then works
under every policy.

---

## 2. `f.last_memo` and `f.last_out_memo` — the latest event's memo

**Decision:** the latest event is picked **first**, then its memo is read.
"Missing if there is none, or if that event has no `event.memo`."

A memo-less latest transfer gives **missing**. The code never falls back to
an older memo. `f.last_memo` counts TRANSFER only; `f.last_out_memo` counts
TRANSFER and MFS_CASHOUT.

**The trap:** an empty string `""` is *present*. Test `is None`, never
falsiness. `""` is returned as `""`, not as missing.

---

## 3. `facts` on responses that never reached the rule engine — `{}`

**Decision:** send `{}`.

The statement says these responses "may omit facts or send `{}`", so both
are safe; `{}` is the cleaner choice.

`balance_after` and `explanation` still ride along on all of them, because
both are required on every money event.

Two cases need no special path and also send `{}`:

- a failed SESSION_START compile, where no rules exist;
- a ruleset whose enabled rules read no facts.

A HOLD converted to APPROVE at step 5 **did** reach the rule engine, so it
carries full facts — including those of rules after a `stop`, which
`collect_facts` already covers.

---

## 4. Duplicate comparison excludes `received_at` — confirmed

**Decision:** compare everything except `received_at`.

`received_at` is network metadata and is never used by any rule or pipeline
step. The risk is lopsided: a duplicate can arrive with a different
`received_at` and must still replay the stored answer, whereas a grader
building a PAYLOAD_MISMATCH test would almost certainly change `amount` or
another real field.

Keep `1`, `1.0` and `true` distinct in the comparison, as `canon.py` does.

**Owner:** P1.

---

## 5. A stored 422 still takes its seq's turn — P2's fix

**Decision:** the night records the turn.

Both failure paths (failed SESSION_START compile, failed RULES_UPDATE) still
append to `history` and `by_seq`. This is harmless for features, because
none of them read RULES_UPDATE. It keeps `by_seq` consistent and means a
verdict pointing at that seq correctly does nothing.

`create_night` records the SESSION_START in **both** `history` and
`by_seq`.

A failed update must **not** touch `self.default` or `self.ruleset`: the
previous ruleset stays in force.

The stored 422 used for duplicate replay lives in P1's `stored[seq]`, not in
P2's `by_seq`.

---

## 6. `MULTI_POLICY` — P3 owns it, P2 never reads it

**Decision:** the switch belongs in `evaluate_ruleset`, so there is exactly
one knob. P2 only consumes `decision`, `reason_codes`, `matched_rules`,
`freeze_requested` and `facts`.

See §1 for the policy itself and the `freeze_requested` guarantee.

---

## Still open, outside P2

- The organiser clarification on §1, if a channel exists before the deadline.

Closed since this file was written:

- P3's `facts.py` now implements all eight built-in facts, not just
  `counterparty.is_new` (PR #6, `p3/04-facts`).
- P1's `main.py` now serves `/decide` (PR #8, `kaif/edge`).

## Interfaces P2 now takes from P3's files

- `Ctx` is imported from `app/evaluator.py` (in `Night._make_ctx`), as
  PLAN 2.4 says. `night.py` no longer keeps a second copy of the dataclass.
- `explanation` comes from `app/explain.py`. It is not scored, but there is
  now one implementation instead of two.

## Synthetic night coverage

PLAN 4.5 asks for `tests/nights/*.json` in Night 0's format. Only the shared
`tests/nights/night0.json` fixture is kept on purpose. The P2 cases (INTERNAL
credit, HOLD -> LEGIT/FRAUD, verdict on a non-hold, hold capacity, freeze,
insufficient funds, credit into a frozen account) are asserted directly in
`tests/test_night.py`, and `tests/test_integration.py` drives Night 0 through
the whole edge. A second JSON fixture would replay the same assertions through
`scripts/replay.py` without adding coverage.
