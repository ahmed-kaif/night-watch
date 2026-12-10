# Rule compiler: English ruleset -> compiled ruleset (SPEC section 7).
# One LLM call per rule text, all rules of a ruleset in parallel. Any rule that
# cannot be compiled fails the whole ruleset (caller answers 422).
# Results are cached by rule text, and concurrent compiles of one text share one call.
import asyncio
import copy
import json
import logging
import os
import re
from typing import Awaitable, Callable

import httpx

from app.prompt import SYSTEM_PROMPT

log = logging.getLogger("compiler")

# The desk's fixed outcome words (rule language, "Outcome words") -> enum value.
# These maps are also the allowed enums. "it" is part of the decision phrase so a
# condition like "if all of these hold" is not read as HOLD.
DECISION_WORDS = {"approve it": "APPROVE", "hold it": "HOLD", "decline it": "DECLINE"}
REASON_WORDS = {
    "account takeover": "ACCOUNT_TAKEOVER",
    "mule activity": "MULE_ACTIVITY",
    "social engineering scam": "SOCIAL_ENGINEERING_SCAM",
    "card testing": "CARD_TESTING",
    "dormant reactivation": "DORMANT_REACTIVATION",
    "no fraud reason": "NONE",
}
STOP_WORDS = {"don't check any further rules": True, "keep checking the rest": False}
DECISIONS = set(DECISION_WORDS.values())
REASONS = set(REASON_WORDS.values())

OPS = {"eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing"}

Llm = Callable[[str, str], Awaitable[str]]

# Hard limit on the LLM work for one rule text, retry included. A call that fails
# faster than FAST_FAIL_S (connection reset, 5xx) is tried once more within what is
# left of the limit; a timeout or a slow failure is not.
LLM_TIMEOUT_S = float(os.environ.get("LLM_TIMEOUT", "6"))
FAST_FAIL_S = 2.0


async def call_llm(system: str, text: str) -> str:
    """One chat completion from an OpenAI-compatible endpoint, configured by environment."""
    if not os.environ.get("LLM_API_KEY"):
        raise RuntimeError("LLM_API_KEY is not set")
    base_url = os.environ.get("LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    async with httpx.AsyncClient(timeout=LLM_TIMEOUT_S) as client:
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
# Groups around a leaf. The rule language allows "at most 5 levels of nesting" (1.1)
# without saying whether "not" or the leaf counts, so allow one more: wrongly rejecting
# a legal rule costs a 422 and the whole ruleset, a deeper tree costs nothing.
MAX_NESTING = 6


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


def with_null_is_missing(cond):
    """The condition with every is_missing value set to null. The value is ignored
    (rule language 1.4), so this keeps one text = one compiled JSON. Input must be valid."""
    for group in ("all", "any"):
        if group in cond:
            return {group: [with_null_is_missing(c) for c in cond[group]]}
    if "not" in cond:
        return {"not": with_null_is_missing(cond["not"])}
    return {**cond, "value": None} if cond["op"] == "is_missing" else cond


# Outcome phrase reader: the outcome words may appear anywhere in the text. Quoted
# values are removed first so a memo word like "decline" is never read as an outcome.
QUOTED = re.compile(r'["\u201c][^"\u201d]*["\u201d]')
FREEZE = re.compile(r"\bfreez(e|es|ing) the account\b")


def only_match(words: dict, text: str):
    """The one value whose phrase occurs in text as whole words; None if none or several."""
    values = {v for phrase, v in words.items() if re.search(rf"\b{re.escape(phrase)}\b", text)}
    return values.pop() if len(values) == 1 else None


def read_outcome(text: str) -> dict:
    """decision / reason / freeze / stop read from the rule text; None where not readable."""
    plain = QUOTED.sub(" ", text).replace("\u2019", "'").lower()
    return {
        "decision": only_match(DECISION_WORDS, plain),
        "reason": only_match(REASON_WORDS, plain),
        "freeze": FREEZE.search(plain) is not None,  # never unreadable: not said means false
        "stop": only_match(STOP_WORDS, plain),
    }


def parse_rule(reply: str, text: str) -> dict | None:
    """Turn the LLM reply into {when, then, stop}, or None if it is unusable.
    The outcome read from the text wins over the LLM's; a disagreement is logged."""
    try:
        data = json.loads(reply)
    except ValueError:
        return None
    if type(data) is not dict:
        return None
    when, then = data.get("when"), data.get("then")
    if not is_condition(when) or type(then) is not dict:
        return None
    from_llm = {"decision": then.get("decision"), "reason": then.get("reason"),
                "freeze": then.get("freeze") is True, "stop": data.get("stop")}
    from_text = read_outcome(text)
    outcome = {k: from_llm[k] if from_text[k] is None else from_text[k] for k in from_llm}
    if any(from_text[k] is not None and from_text[k] != from_llm[k] for k in from_llm):
        log.warning("phrase reader and LLM disagree on %r: text %s, LLM %s", text, from_text, from_llm)
    decision, reason, stop = outcome["decision"], outcome["reason"], outcome["stop"]
    if decision not in DECISIONS or reason not in REASONS or type(stop) is not bool:
        return None
    freeze = outcome["freeze"] and decision == "DECLINE"
    return {"when": with_null_is_missing(when), "then": {"decision": decision, "reason": reason, "freeze": freeze}, "stop": stop}


_cache: dict[str, dict] = {}                # rule text -> compiled {when, then, stop}
_inflight: dict[str, asyncio.Task] = {}     # rule text -> compile running now


def clear_cache() -> None:
    _cache.clear()
    _inflight.clear()


async def ask_llm(text: str, llm: Llm) -> str | None:
    """The LLM's reply for one rule text, or None after a timeout or a failed retry."""
    loop = asyncio.get_running_loop()
    start = loop.time()
    for attempt in (1, 2):
        left = start + LLM_TIMEOUT_S - loop.time()
        try:
            return await asyncio.wait_for(llm(SYSTEM_PROMPT, text), left)
        except Exception:  # a timeout lands here at the limit, so it is never retried
            log.exception("LLM call failed (attempt %d) for rule text %r", attempt, text)
            if loop.time() - start >= FAST_FAIL_S:
                return None
    return None


async def compile_uncached(text: str, llm: Llm) -> dict | None:
    reply = await ask_llm(text, llm)
    if reply is None:
        return None
    rule = parse_rule(reply, text)
    if rule is None:
        log.warning("unusable LLM reply for rule text %r: %r", text, reply)
    return rule


async def compile_shared(text: str, llm: Llm) -> dict | None:
    """The one compile of a text that concurrent callers share: caches a success, then
    leaves the in-flight table. Never raises, so no waiter gets a 500."""
    try:
        rule = await compile_uncached(text, llm)
    except Exception:
        log.exception("compile failed for rule text %r", text)
        rule = None
    finally:
        if _inflight.get(text) is asyncio.current_task():
            del _inflight[text]
    if rule is not None:
        _cache[text] = rule
    return rule


async def compile_text(text: str, llm: Llm) -> dict | None:
    """Compiled rule body for one text. Cached on success only, so a failure is tried
    again by the next ruleset that uses the text. Callers get their own copy."""
    rule = _cache.get(text)
    if rule is None:
        task = _inflight.get(text)
        if task is None or task.get_loop() is not asyncio.get_running_loop():  # stale loop
            task = _inflight[text] = asyncio.ensure_future(compile_shared(text, llm))
        # shield: a cancelled request must not cancel the compile other nights wait on
        rule = await asyncio.shield(task)
    return None if rule is None else copy.deepcopy(rule)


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
