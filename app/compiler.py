# Rule compiler: English ruleset -> compiled ruleset (SPEC section 7).
# One LLM call per rule text, all rules of a ruleset in parallel. Any rule that
# cannot be compiled fails the whole ruleset (caller answers 422).
import asyncio
import json
import logging
import os
from typing import Awaitable, Callable

import httpx

from app.prompt import SYSTEM_PROMPT

log = logging.getLogger("compiler")

DECISIONS = {"APPROVE", "HOLD", "DECLINE"}
REASONS = {
    "ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM",
    "CARD_TESTING", "DORMANT_REACTIVATION", "NONE",
}

OPS = {"eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing"}

Llm = Callable[[str, str], Awaitable[str]]


async def call_llm(system: str, text: str) -> str:
    """One chat completion from an OpenAI-compatible endpoint, configured by environment."""
    if not os.environ.get("LLM_API_KEY"):
        raise RuntimeError("LLM_API_KEY is not set")
    base_url = os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    timeout = float(os.environ.get("LLM_TIMEOUT", "6"))
    async with httpx.AsyncClient(timeout=timeout) as client:
        r = await client.post(
            f"{base_url}/chat/completions",
            headers={"Authorization": f"Bearer {os.environ['LLM_API_KEY']}"},
            json={
                "model": os.environ.get("LLM_MODEL", "gpt-4.1-mini"),
                "temperature": 0,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": text},
                ],
            },
        )
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"]


NUMERIC_OPS = {"gt", "gte", "lt", "lte"}
LIST_OPS = {"in", "not_in", "contains_any"}
MAX_NESTING = 5  # groups around a leaf; "at most 5 levels of nesting" (rule language 1.1)


def group_depth(cond) -> int | None:
    """Number of all / any / not groups on the deepest path, or None if the tree is malformed.
    A leaf must use a known op with a value of the right type, so a bad tree fails at
    compile time (422), never at evaluation."""
    if type(cond) is not dict:
        return None
    if "all" in cond or "any" in cond:
        children = cond["all"] if "all" in cond else cond["any"]
        if type(children) is not list:
            return None
        depths = []
        for child in children:
            d = group_depth(child)
            if d is None:
                return None
            depths.append(d)
        return 1 + max(depths, default=0)
    if "not" in cond:
        inner = group_depth(cond["not"])
        return None if inner is None else 1 + inner
    op = cond.get("op")
    if type(cond.get("fact")) is not str or op not in OPS:
        return None
    if op == "is_missing":
        return 0
    if "value" not in cond:
        return None
    value = cond["value"]
    if op in NUMERIC_OPS and type(value) is not int:  # bool is not int here; floats rejected
        return None
    if op in LIST_OPS and type(value) is not list:
        return None
    return 0


def is_condition(cond) -> bool:
    """A well-formed condition with at most MAX_NESTING groups on any path."""
    depth = group_depth(cond)
    return depth is not None and depth <= MAX_NESTING


def parse_rule(reply: str) -> dict | None:
    """Turn the LLM reply into {when, then, stop}, or None if it is unusable."""
    try:
        data = json.loads(reply)
    except ValueError:
        return None
    if type(data) is not dict:
        return None
    when, then, stop = data.get("when"), data.get("then"), data.get("stop")
    if not is_condition(when) or type(then) is not dict or type(stop) is not bool:
        return None
    decision, reason = then.get("decision"), then.get("reason")
    if decision not in DECISIONS or reason not in REASONS:
        return None
    freeze = then.get("freeze") is True and decision == "DECLINE"
    return {"when": when, "then": {"decision": decision, "reason": reason, "freeze": freeze}, "stop": stop}


async def compile_text(text: str, llm: Llm) -> dict | None:
    try:
        reply = await llm(SYSTEM_PROMPT, text)
    except Exception:
        log.exception("LLM call failed")
        return None
    rule = parse_rule(reply)
    if rule is None:
        log.warning("unusable LLM reply for rule text %r: %r", text, reply)
    return rule


async def compile_ruleset(rules_json: dict, llm: Llm | None = None) -> dict | None:
    """Compiled ruleset {"default", "rules"} sorted by (priority, id), or None on failure."""
    llm = llm or call_llm
    rules = rules_json["rules"]
    bodies = await asyncio.gather(*(compile_text(r["text"], llm) for r in rules))
    compiled = []
    for r, body in zip(rules, bodies):
        if body is None:
            return None
        compiled.append({"id": r["id"], "priority": r["priority"], "enabled": r["enabled"], **body})
    compiled.sort(key=lambda r: (r["priority"], r["id"]))  # str compare = codepoint order
    return {"default": rules_json["default"], "rules": compiled}
