# One short human-readable line per money event. Not scored.
import json

SYSTEM_CODES = {"ACCOUNT_FROZEN", "INSUFFICIENT_FUNDS", "HOLD_CAPACITY_EXCEEDED"}


def explain(decision: str, reason_codes: list[str], matched_rules: list[str], facts: dict) -> str:
    if matched_rules:
        line = f"{decision} by {', '.join(matched_rules)} ({', '.join(reason_codes)})"
    elif any(code in SYSTEM_CODES for code in reason_codes):
        line = f"{decision}: {', '.join(reason_codes)}"
    else:
        line = f"{decision} by default"
    if facts:
        shown = ", ".join(f"{k}={json.dumps(v, ensure_ascii=False)}" for k, v in facts.items())
        line += f"; facts: {shown}"
    return line + "."
