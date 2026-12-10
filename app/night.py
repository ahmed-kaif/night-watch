"""Night state, the ledger and the decision pipeline (SPEC.md section 6).

One :class:`Night` holds everything that belongs to one session: the accounts
and their available balances, the open holds, the per-hour hold capacity, the
payees the analysts have confirmed as fraudsters, the full event history, and
the live ruleset.

P1 (the Edge layer) calls :meth:`Night.process` strictly one event at a time
per session, in seq order. This module never thinks about ordering,
duplicates or gaps.
"""

from dataclasses import dataclass, field
from typing import Any, Optional

from .features import compute_feature
from .timeutil import hour_key

# The plain ACK every non-money event gets.
ACK: dict[str, Any] = {
    "decision": "ACK",
    "reason_codes": ["NONE"],
    "matched_rules": [],
    "actions": [],
}

# Money coming in. Money going out is every other event type with an amount.
MONEY_IN = ("SALARY_CREDIT", "REMITTANCE_IN")
MONEY_OUT = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")


def ack() -> dict[str, Any]:
    """A fresh ACK body. Never share a mutable dict."""
    return {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [],
            "actions": []}


@dataclass
class Account:
    customer_id: str
    available: int
    frozen: bool = False


@dataclass
class Hold:
    account_id: str
    amount: int
    open: bool = True
    internal_to: Optional[str] = None


class Night:
    """The state of one session and the rules that apply to it."""

    def __init__(self, accounts, default, capacity_per_hour, ruleset=None):
        self.accounts: dict[str, Account] = accounts
        self.default: dict[str, str] = default
        self.capacity_per_hour: int = capacity_per_hour
        self.ruleset: Optional[dict] = ruleset
        self.holds: dict[int, Hold] = {}
        self.capacity_used: dict[str, int] = {}
        self.confirmed_fraud: set[str] = set()
        self.history: list[dict] = []
        self.by_seq: dict[int, dict] = {}

    # -- construction ----------------------------------------------------

    @classmethod
    def from_config(cls, config, ruleset=None):
        accounts = {
            a["account_id"]: Account(a["customer_id"], a["balance"])
            for a in config["accounts"]
        }
        rules = config["rules"]
        return cls(accounts, rules["default"], config["hold_capacity_per_hour"],
                   ruleset)

    # -- processing ------------------------------------------------------

    async def process(self, evt: dict) -> tuple[int, dict]:
        """Process one valid, new event that has reached its turn.

        Returns ``(status, body)``. The body is stored under the event's seq
        by the caller.
        """
        etype = evt["type"]

        if etype == "RULES_UPDATE":
            status, body = await self._rules_update(evt)
        elif etype == "ANALYST_VERDICT":
            status, body = self._analyst_verdict(evt)
        elif etype in MONEY_IN:
            status, body = self._money_in(evt)
        elif etype in MONEY_OUT:
            status, body = self._money_out(evt)
        else:
            status, body = 200, ack()

        # History and by_seq are updated after the result is computed, so a
        # feature never sees the event that is being decided.
        self.history.append(evt)
        self.by_seq[evt["seq"]] = evt
        return status, body

    async def _rules_update(self, evt):
        compiled = await self._compile(evt["rules"])
        if compiled is None:
            # The previous ruleset stays in force.
            return 422, {"error": "COMPILATION_FAILED"}
        self.ruleset = compiled
        self.default = evt["rules"]["default"]
        return 200, ack()

    def _analyst_verdict(self, evt):
        ref_seq = evt["ref_seq"]
        verdict = evt["verdict"]

        hold = self.holds.get(ref_seq)
        if hold is not None and hold.open:
            if verdict == "FRAUD":
                # The reservation goes back to the sender.
                self.accounts[hold.account_id].available += hold.amount
                hold.open = False
            else:
                # LEGIT: the reservation becomes the final debit. The balance
                # was already reduced when the hold was taken.
                hold.open = False
                if hold.internal_to and hold.internal_to in self.accounts:
                    self.accounts[hold.internal_to].available += hold.amount

        # A FRAUD verdict on a transfer marks its payee as a fraudster for
        # the rest of the night, whatever we decided about that transfer.
        target = self.by_seq.get(ref_seq)
        if target is not None and target.get("type") == "TRANSFER":
            if verdict == "FRAUD":
                cp = target.get("counterparty") or {}
                payee = cp.get("account_id")
                if payee is not None:
                    self.confirmed_fraud.add(payee)

        return 200, ack()

    def _money_in(self, evt):
        acct = self.accounts[evt["account_id"]]
        # Money coming in is always credited, even into a frozen account.
        acct.available += evt["amount"]
        return 200, {
            "decision": "APPROVE",
            "reason_codes": ["NONE"],
            "matched_rules": [],
            "actions": [],
            "balance_after": acct.available,
            "facts": {},
            "explanation": "APPROVE: money in, no rules applied.",
        }

    def _money_out(self, evt):
        acct = self.accounts[evt["account_id"]]
        amount = evt["amount"]

        # Step 2: frozen account.
        if acct.frozen:
            return 200, self._system_body(
                "DECLINE", "ACCOUNT_FROZEN", acct.available,
                "DECLINE: the account is frozen.")

        # Step 3: not enough money.
        if acct.available < amount:
            return 200, self._system_body(
                "DECLINE", "INSUFFICIENT_FUNDS", acct.available,
                "DECLINE: not enough available balance.")

        # Step 4: the rule engine.
        result = self._evaluate(evt, acct.available)

        decision = result["decision"]
        reasons = list(result["reason_codes"])
        matched = list(result["matched_rules"])
        facts = result["facts"]

        # Step 5: hold capacity.
        if decision == "HOLD":
            bucket = hour_key(evt["ts"])
            if self.capacity_used.get(bucket, 0) >= self.capacity_per_hour:
                # The hold becomes an approval and does not use capacity.
                decision, reasons = "APPROVE", ["HOLD_CAPACITY_EXCEEDED"]
            else:
                self.capacity_used[bucket] = self.capacity_used.get(bucket, 0) + 1

        # Step 6: freeze.
        actions = []
        if decision == "DECLINE" and result["freeze_requested"]:
            actions = [{"type": "FREEZE", "account_id": evt["account_id"]}]
            acct.frozen = True

        # Step 7: apply the money effect.
        internal_to = None
        if evt["type"] == "TRANSFER" and evt.get("rail") == "INTERNAL":
            internal_to = evt["counterparty"]["account_id"]

        if decision == "APPROVE":
            acct.available -= amount
            if internal_to and internal_to in self.accounts:
                self.accounts[internal_to].available += amount
        elif decision == "HOLD":
            acct.available -= amount
            self.holds[evt["seq"]] = Hold(
                evt["account_id"], amount, True,
                internal_to if internal_to in self.accounts else None)

        body = {
            "decision": decision,
            "reason_codes": reasons,
            "matched_rules": matched,
            "actions": actions,
            "balance_after": acct.available,
            "facts": facts,
            "explanation": self._explain(decision, reasons, matched, facts),
        }
        return 200, body

    # -- helpers ---------------------------------------------------------

    def _system_body(self, decision, reason, balance, explanation):
        """A body for pipeline steps 2 and 3, which never reach the rules."""
        return {
            "decision": decision,
            "reason_codes": [reason],
            "matched_rules": [],
            "actions": [],
            "balance_after": balance,
            "facts": {},
            "explanation": explanation,
        }

    def _evaluate(self, evt, balance_before):
        """Run the live ruleset, or fall back to the default."""
        if self.ruleset is None:
            # The ruleset could not be compiled: every event that reaches the
            # rule engine gets the default.
            return {
                "decision": self.default["decision"],
                "reason_codes": [self.default["reason"]],
                "matched_rules": [],
                "freeze_requested": False,
                "facts": {},
            }

        ctx = self._make_ctx(evt, balance_before)
        result = evaluate_ruleset(self.ruleset, ctx)
        return {
            "decision": result["decision"],
            "reason_codes": result["reason_codes"],
            "matched_rules": result["matched_rules"],
            "freeze_requested": result["freeze_requested"],
            "facts": result["facts"],
        }

    def _make_ctx(self, evt, balance_before):
        cache: dict[str, Any] = {}
        # The evaluator gets a snapshot of the history, not the live list, so
        # that it cannot see the event being decided once it is appended.
        history = list(self.history)

        def feature(name):
            return compute_feature(name, evt, history, cache)

        return Ctx(evt, history, balance_before,
                   set(self.confirmed_fraud), feature)

    async def _compile(self, rules_json):
        compiled = await compile_ruleset(rules_json)
        return compiled

    @staticmethod
    def _explain(decision, reasons, matched, facts):
        if matched:
            head = f"{decision} by {', '.join(matched)} ({', '.join(reasons)})"
        else:
            head = f"{decision} ({', '.join(reasons)})"
        if facts:
            pairs = ", ".join(f"{k}={v}" for k, v in facts.items())
            return f"{head}; facts: {pairs}."
        return f"{head}."


async def create_night(start_evt: dict) -> tuple[Night, tuple[int, dict]]:
    """Create the night of a SESSION_START event.

    Returns the night and the result of the SESSION_START itself: the plain
    ACK, or 422 when the ruleset could not be compiled. A failed compile
    still leaves a night with its config and accounts but no rules.
    """
    config = start_evt["config"]
    compiled = await compile_ruleset(config["rules"])
    night = Night.from_config(config, compiled)
    night.history.append(start_evt)
    night.by_seq[start_evt["seq"]] = start_evt

    if compiled is None:
        return night, (422, {"error": "COMPILATION_FAILED"})
    return night, (200, ack())


# P3 owns these two modules. They are imported here, at call time, so this
# module can be loaded and tested with a stub before P3's code lands.
async def compile_ruleset(rules_json):
    from .compiler import compile_ruleset as _compile
    return await _compile(rules_json)


def evaluate_ruleset(ruleset, ctx):
    from .evaluator import evaluate_ruleset as _evaluate
    return _evaluate(ruleset, ctx)


@dataclass
class Ctx:
    """What the evaluator needs to judge one event (docs/PLAN.md 2.4)."""
    evt: dict
    history: list[dict]
    balance_before: int
    confirmed_fraud: set
    feature: Any = field(default=None)
