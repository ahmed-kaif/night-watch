import asyncio
import json
import os
import time

import pytest

from app.compiler import compile_ruleset
from tests.night0_brain import ATO_02_COMPILED, ATO_03_COMPILED, R1, R1_COMPILED, R2, R2_COMPILED


def fake_llm(answers: dict, delay: float = 0.0):
    """An LLM stand-in: rule text -> raw reply text."""
    calls = []

    async def llm(system: str, text: str) -> str:
        calls.append(text)
        await asyncio.sleep(delay)
        return answers[text]

    llm.calls = calls
    return llm


NIGHT0_ANSWERS = {
    R1["rules"][0]["text"]: json.dumps(ATO_02_COMPILED),
    R2["rules"][0]["text"]: json.dumps(ATO_02_COMPILED),
    R2["rules"][1]["text"]: json.dumps(ATO_03_COMPILED),
}


def test_night0_rulesets_compile_to_published_json():
    llm = fake_llm(NIGHT0_ANSWERS)

    assert asyncio.run(compile_ruleset(R1, llm=llm)) == R1_COMPILED
    assert asyncio.run(compile_ruleset(R2, llm=llm)) == R2_COMPILED


def test_rules_sorted_by_priority_then_id_codepoint():
    text = R2["rules"][1]["text"]
    ruleset = {
        "version": "T",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [
            {"id": "b", "priority": 10, "enabled": True, "text": text},
            {"id": "Z", "priority": 10, "enabled": False, "text": text},
            {"id": "a", "priority": 5, "enabled": True, "text": text},
        ],
    }

    out = asyncio.run(compile_ruleset(ruleset, llm=fake_llm(NIGHT0_ANSWERS)))

    assert [r["id"] for r in out["rules"]] == ["a", "Z", "b"]
    assert [r["enabled"] for r in out["rules"]] == [True, False, True]


def test_llm_reply_without_freeze_gets_freeze_false():
    reply = {k: v for k, v in ATO_03_COMPILED.items()}
    reply["then"] = {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER"}
    ruleset = {**R2, "rules": [R2["rules"][1]]}

    out = asyncio.run(compile_ruleset(ruleset, llm=fake_llm({R2["rules"][1]["text"]: json.dumps(reply)})))

    assert out["rules"][0]["then"] == {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False}


@pytest.mark.parametrize("reply", [
    "not json",
    "[]",
    '{"when": {"all": []}, "then": {"decision": "BLOCK", "reason": "NONE"}, "stop": true}',
    '{"when": {}, "then": {"decision": "HOLD", "reason": "NONE"}, "stop": true}',
    '{"when": {"op": "eq", "value": 1}, "then": {"decision": "HOLD", "reason": "NONE"}, "stop": true}',
    '{"when": {"any": [{"fact": "event.amount", "op": "over", "value": 1}]}, "then": {"decision": "HOLD", "reason": "NONE"}, "stop": true}',
    '{"when": {"not": [{"fact": "event.amount", "op": "eq", "value": 1}]}, "then": {"decision": "HOLD", "reason": "NONE"}, "stop": true}',
])
def test_unusable_llm_reply_fails_the_ruleset(reply):
    answers = dict(NIGHT0_ANSWERS, **{R2["rules"][1]["text"]: reply})

    assert asyncio.run(compile_ruleset(R2, llm=fake_llm(answers))) is None


def test_llm_error_fails_the_ruleset():
    async def broken(system, text):
        raise RuntimeError("provider down")

    assert asyncio.run(compile_ruleset(R2, llm=broken)) is None


def test_compile_does_not_block_the_event_loop():
    async def scenario():
        ticks = 0

        async def ticker():
            nonlocal ticks
            while True:
                ticks += 1
                await asyncio.sleep(0.01)

        t = asyncio.create_task(ticker())
        start = time.perf_counter()
        out = await compile_ruleset(R2, llm=fake_llm(NIGHT0_ANSWERS, delay=0.2))
        elapsed = time.perf_counter() - start
        t.cancel()
        return out, ticks, elapsed

    out, ticks, elapsed = asyncio.run(scenario())

    assert out == R2_COMPILED
    assert ticks >= 10          # other work ran while compiling
    assert elapsed < 0.35       # the two rules were translated in parallel


# Calls the real LLM. On demand: LLM_API_KEY=... python -m pytest -q -k live
@pytest.mark.skipif(not os.environ.get("LLM_API_KEY"), reason="LLM_API_KEY not set")
def test_live_llm_compiles_night0_to_published_json():
    assert asyncio.run(compile_ruleset(R1)) == R1_COMPILED
    assert asyncio.run(compile_ruleset(R2)) == R2_COMPILED
