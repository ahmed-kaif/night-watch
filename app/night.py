"""Night state and the decision pipeline.

OWNER: P2. This is the P1 stub that satisfies the interface in PLAN.md §2.3
so the edge can be developed and tested on its own. P2 replaces the bodies
without changing these signatures.
"""

from dataclasses import dataclass, field

Result = tuple[int, dict]


@dataclass
class Account:
    customer_id: str
    available: int
    frozen: bool = False


@dataclass
class Hold:
    account_id: str
    amount: int
    open: bool
    internal_to: str | None


class Night:
    def __init__(self):
        self.accounts: dict[str, Account] = {}
        self.holds: dict[int, Hold] = {}
        self.capacity_used: dict[str, int] = {}
        self.capacity_per_hour: int = 0
        self.confirmed_fraud: set[str] = set()
        self.history: list[dict] = []
        self.by_seq: dict[int, dict] = {}
        self.default: dict = {"decision": "APPROVE", "reason": "NONE"}
        self.ruleset: dict | None = None

    async def process(self, evt: dict) -> Result:
        """Process one validated, in-order event."""
        self.history.append(evt)
        self.by_seq[evt["seq"]] = evt
        return (
            200,
            {
                "decision": "ACK",
                "reason_codes": ["NONE"],
                "matched_rules": [],
                "actions": [],
            },
        )


async def create_night(start_evt: dict) -> tuple[Night, Result]:
    """Build the night from a SESSION_START event."""
    n = Night()
    cfg = start_evt.get("config") or {}
    for a in cfg.get("accounts") or []:
        n.accounts[a["account_id"]] = Account(a["customer_id"], a["balance"])
    n.capacity_per_hour = cfg.get("hold_capacity_per_hour", 0) or 0
    n.default = (cfg.get("rules") or {}).get("default", {"decision": "APPROVE", "reason": "NONE"})
    n.history.append(start_evt)
    n.by_seq[start_evt["seq"]] = start_evt
    return n, (
        200,
        {
            "decision": "ACK",
            "reason_codes": ["NONE"],
            "matched_rules": [],
            "actions": [],
        },
    )
