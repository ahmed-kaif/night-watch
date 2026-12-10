import asyncio
import json
import os
import re
import time

import pytest

from app import compiler
from app.compiler import compile_ruleset
from app.facts import KNOWN
from app.prompt import SYSTEM_PROMPT
from tests.night0_brain import ATO_02_COMPILED, ATO_03_COMPILED, R1, R1_COMPILED, R2, R2_COMPILED


def test_prompt_names_every_builtin_and_history_feature():
    keywords = set(re.findall(r"\b[a-z_]+\.[a-z_0-9]+\b", SYSTEM_PROMPT))
    assert KNOWN <= keywords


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


# Calls the real LLM. On demand: python -m pytest -q -m live
@pytest.mark.live
@pytest.mark.skipif(not os.environ.get("LLM_API_KEY"), reason="LLM_API_KEY not set")
def test_live_llm_compiles_night0_to_published_json():
    assert asyncio.run(compile_ruleset(R1)) == R1_COMPILED
    assert asyncio.run(compile_ruleset(R2)) == R2_COMPILED


# ---- Ticket 05: output validation and the 422 path ----

ALWAYS_TRUE = {"all": []}
APPROVE_TEXT = "If it matches, approve it with no fraud reason and keep checking the rest."


def ruleset_of(*rules: tuple[str, bool]) -> dict:
    """A ruleset of (text, enabled) rules with ids A, B, ... in that order."""
    return {
        "version": "T",
        "default": {"decision": "APPROVE", "reason": "NONE"},
        "rules": [{"id": chr(65 + i), "priority": i + 1, "enabled": enabled, "text": text}
                  for i, (text, enabled) in enumerate(rules)],
    }


def compile_one(text: str, reply) -> dict | None:
    """Compile a one-rule ruleset whose LLM reply is `reply` (dict -> JSON); return its rule or None."""
    raw = reply if type(reply) is str else json.dumps(reply)
    out = asyncio.run(compile_ruleset(ruleset_of((text, True)), llm=fake_llm({text: raw})))
    return None if out is None else out["rules"][0]


def reply_with(when=ALWAYS_TRUE, decision="APPROVE", reason="NONE", freeze=False, stop=False) -> dict:
    return {"when": when, "then": {"decision": decision, "reason": reason, "freeze": freeze}, "stop": stop}


@pytest.mark.parametrize("text, then, stop", [
    ("If the amount is 5 or more, approve it with no fraud reason and keep checking the rest.",
     {"decision": "APPROVE", "reason": "NONE", "freeze": False}, False),
    ("If the amount is 5 or more, hold it for the analysts as mule activity, and don't check any further rules.",
     {"decision": "HOLD", "reason": "MULE_ACTIVITY", "freeze": False}, True),
    ("Decline it as a social engineering scam and freeze the account when the amount is 5 or more. "
     "Once that matches, don't check any further rules.",
     {"decision": "DECLINE", "reason": "SOCIAL_ENGINEERING_SCAM", "freeze": True}, True),
    ("Hold it as card testing and keep checking the rest, if the amount is 5 or more.",
     {"decision": "HOLD", "reason": "CARD_TESTING", "freeze": False}, False),
    ("If the amount is 5 or more then decline it as a dormant reactivation, and keep checking the rest.",
     {"decision": "DECLINE", "reason": "DORMANT_REACTIVATION", "freeze": False}, False),
    ("If the amount is 5 or more, decline it as an account takeover, freeze the account, and don’t check any further rules.",
     {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True}, True),
])
def test_outcome_read_from_text_wins_over_llm(text, then, stop):
    wrong = reply_with(decision="HOLD", reason="CARD_TESTING", freeze=False, stop=not stop)
    if then["decision"] == "HOLD":
        wrong["then"] = {"decision": "APPROVE", "reason": "NONE", "freeze": False}

    rule = compile_one(text, wrong)

    assert rule["then"] == then
    assert rule["stop"] is stop


def test_freeze_forced_off_unless_decline():
    text = "If the amount is 5 or more, hold it as mule activity and freeze the account, and keep checking the rest."

    rule = compile_one(text, reply_with(decision="HOLD", reason="MULE_ACTIVITY", freeze=True))

    assert rule["then"] == {"decision": "HOLD", "reason": "MULE_ACTIVITY", "freeze": False}


def test_outcome_words_inside_quoted_values_are_ignored():
    text = ('If the memo contains any of these, ignoring case: "decline", "freeze the account", "mule activity", '
            'then approve it with no fraud reason and keep checking the rest.')

    rule = compile_one(text, reply_with(decision="APPROVE", reason="NONE"))

    assert rule["then"] == {"decision": "APPROVE", "reason": "NONE", "freeze": False}
    assert rule["stop"] is False


def test_llm_outcome_used_when_text_has_no_outcome_words():
    rule = compile_one("If the amount is 5 or more.", reply_with(decision="HOLD", reason="MULE_ACTIVITY", stop=True))

    assert rule["then"] == {"decision": "HOLD", "reason": "MULE_ACTIVITY", "freeze": False}
    assert rule["stop"] is True


def test_disagreement_between_reader_and_llm_is_logged(caplog):
    text = "If the amount is 5 or more, hold it as mule activity, and keep checking the rest."

    with caplog.at_level("WARNING", logger="compiler"):
        compile_one(text, reply_with(decision="DECLINE", reason="MULE_ACTIVITY"))

    assert any("disagree" in r.getMessage() for r in caplog.records)


def nest(depth: int) -> dict:
    """A condition with `depth` groups around one leaf."""
    cond = {"fact": "event.amount", "op": "gte", "value": 1}
    for _ in range(depth):
        cond = {"all": [cond]}
    return cond


@pytest.mark.parametrize("when", [
    {"fact": "event.amount", "op": "gte", "value": 1.5},
    {"fact": "event.amount", "op": "gt", "value": "7000"},
    {"fact": "event.amount", "op": "lt", "value": True},
    {"fact": "event.amount", "op": "lte", "value": None},
    {"fact": "event.rail", "op": "in", "value": "RTGS"},
    {"fact": "event.rail", "op": "not_in", "value": 1},
    {"fact": "event.memo", "op": "contains_any", "value": "gift"},
    {"fact": "event.amount", "op": "between", "value": [1, 2]},
    {"fact": "event.amount", "op": "gte"},
    {"any": [{"fact": "event.amount", "op": "gte", "value": 1}, {"fact": "event.amount", "op": "gte", "value": 1.0}]},
    nest(7),
])
def test_invalid_condition_fails_the_ruleset(when):
    assert compile_one(APPROVE_TEXT, reply_with(when=when)) is None


@pytest.mark.parametrize("when", [
    nest(6),
    {"fact": "event.amount", "op": "gte", "value": -12345678901234},
    {"fact": "event.rail", "op": "in", "value": []},
    {"fact": "event.memo", "op": "contains_any", "value": ["", "gift"]},
    {"fact": "event.memo", "op": "is_missing", "value": None},
    {"fact": "event.memo", "op": "eq", "value": "7000"},
    {"not": {"any": []}},
])
def test_valid_condition_compiles(when):
    assert compile_one(APPROVE_TEXT, reply_with(when=when))["when"] == when


@pytest.mark.parametrize("value", [True, "null", 0, ["x"]])
def test_is_missing_value_is_always_null_in_the_compiled_rule(value):
    """The value of is_missing is ignored, so one rule text always gives one compiled JSON."""
    when = {"not": {"all": [{"fact": "event.memo", "op": "is_missing", "value": value}]}}
    assert compile_one(APPROVE_TEXT, reply_with(when=when))["when"] == {
        "not": {"all": [{"fact": "event.memo", "op": "is_missing", "value": None}]}}


def test_is_missing_without_a_value_gets_null():
    when = {"fact": "event.memo", "op": "is_missing"}
    assert compile_one(APPROVE_TEXT, reply_with(when=when))["when"] == {
        "fact": "event.memo", "op": "is_missing", "value": None}


@pytest.mark.parametrize("then", [
    {"decision": "BLOCK", "reason": "NONE"},
    {"decision": "HOLD", "reason": "FRAUD"},
])
def test_bad_enum_from_llm_fails_when_text_has_no_outcome(then):
    assert compile_one("If the amount is 5 or more.", {"when": ALWAYS_TRUE, "then": then, "stop": False}) is None


def test_one_bad_rule_fails_the_whole_ruleset():
    good = APPROVE_TEXT
    bad = "If it does not match, hold it as mule activity and keep checking the rest."
    ruleset = ruleset_of((good, True), (bad, False))
    llm = fake_llm({good: json.dumps(reply_with()), bad: json.dumps(reply_with(when=nest(7)))})

    assert asyncio.run(compile_ruleset(ruleset, llm=llm)) is None


def test_hold_as_a_condition_verb_is_not_read_as_the_decision():
    text = ("If all of these hold: the amount is 5 or more and the rail is RTGS, "
            "then decline it as card testing, freezing the account, and don't check any further rules.")

    rule = compile_one(text, reply_with(decision="HOLD", reason="CARD_TESTING"))

    assert rule["then"] == {"decision": "DECLINE", "reason": "CARD_TESTING", "freeze": True}
    assert rule["stop"] is True


def test_mixed_quote_marks_are_still_stripped():
    text = ("If the memo contains any of these, ignoring case: \u201cdecline it\", "
            "then approve it with no fraud reason and keep checking the rest.")

    rule = compile_one(text, reply_with())

    assert rule["then"]["decision"] == "APPROVE"


@pytest.mark.parametrize("llm_then, llm_stop", [
    ({"decision": "HOLD", "reason": "NONE", "freeze": False}, True),
    ({"decision": "HOLD", "reason": "CARD_TESTING", "freeze": False}, False),
    ({"decision": "HOLD", "reason": "NONE", "freeze": True}, False),
])
def test_any_outcome_disagreement_is_logged(caplog, llm_then, llm_stop):
    text = "If the amount is 5 or more, hold it with no fraud reason, and keep checking the rest."

    with caplog.at_level("WARNING", logger="compiler"):
        compile_one(text, {"when": ALWAYS_TRUE, "then": llm_then, "stop": llm_stop})

    assert any("disagree" in r.getMessage() for r in caplog.records)


# ---- Ticket 06: cache, shared in-flight compiles, timeout and latency ----


SIX_TEXTS = [
    "If the amount is 5 or more, approve it with no fraud reason and keep checking the rest.",
    "If the amount is 5 or more, hold it for the analysts as mule activity, and don't check any further rules.",
    "If the rail is RTGS, decline it as a social engineering scam and freeze the account, "
    "and don't check any further rules.",
    "If the amount is more than 100000, hold it as card testing and keep checking the rest.",
    "If the customer's segment is ELDERLY, decline it as a dormant reactivation, and keep checking the rest.",
    "If the memo contains any of these, ignoring case: \"otp\", \"pin\", then decline it as an account "
    "takeover and don't check any further rules.",
]


def test_second_compile_of_the_same_text_makes_no_llm_call():
    llm = fake_llm(NIGHT0_ANSWERS)

    for _ in range(2):
        assert asyncio.run(compile_ruleset(R1, llm=llm)) == R1_COMPILED
        assert asyncio.run(compile_ruleset(R2, llm=llm)) == R2_COMPILED

    assert sorted(llm.calls) == sorted(NIGHT0_ANSWERS)  # each text once


def test_ten_concurrent_compiles_of_the_same_text_make_one_llm_call():
    llm = fake_llm(NIGHT0_ANSWERS, delay=0.05)

    async def scenario():
        return await asyncio.gather(*(compile_ruleset(R2, llm=llm) for _ in range(10)))

    outs = asyncio.run(scenario())

    assert outs == [R2_COMPILED] * 10
    assert sorted(llm.calls) == sorted(r["text"] for r in R2["rules"])


def test_cached_rule_is_not_shared_between_rulesets():
    llm = fake_llm(NIGHT0_ANSWERS)
    first = asyncio.run(compile_ruleset(R2, llm=llm))
    first["rules"][0]["when"]["all"].clear()

    assert asyncio.run(compile_ruleset(R2, llm=llm)) == R2_COMPILED


def test_slow_llm_call_times_out_and_is_not_retried(monkeypatch):
    monkeypatch.setattr(compiler, "LLM_TIMEOUT_S", 0.1)
    llm = fake_llm(NIGHT0_ANSWERS, delay=1.0)
    start = time.perf_counter()

    assert asyncio.run(compile_ruleset(R1, llm=llm)) is None
    assert time.perf_counter() - start < 0.9
    assert len(llm.calls) == 1


def test_fast_failure_is_retried_once():
    text = R1["rules"][0]["text"]
    calls = []

    async def flaky(system, t):
        calls.append(t)
        if len(calls) == 1:
            raise RuntimeError("connection reset")
        return NIGHT0_ANSWERS[t]

    assert asyncio.run(compile_ruleset(R1, llm=flaky)) == R1_COMPILED
    assert calls == [text, text]


def test_second_fast_failure_gives_up():
    calls = []

    async def broken(system, t):
        calls.append(t)
        raise RuntimeError("provider down")

    assert asyncio.run(compile_ruleset(R1, llm=broken)) is None
    assert len(calls) == 2


def test_retry_gets_only_what_is_left_of_the_time_limit(monkeypatch):
    monkeypatch.setattr(compiler, "LLM_TIMEOUT_S", 0.3)
    calls = []

    async def fail_then_hang(system, t):
        calls.append(t)
        if len(calls) == 1:
            await asyncio.sleep(0.2)
            raise RuntimeError("connection reset")
        await asyncio.sleep(5)

    start = time.perf_counter()

    assert asyncio.run(compile_ruleset(R1, llm=fail_then_hang)) is None
    assert time.perf_counter() - start < 0.45
    assert len(calls) == 2


def test_unexpected_error_fails_the_ruleset_instead_of_raising(monkeypatch):
    def boom(reply, text):
        raise KeyError("bug")

    monkeypatch.setattr(compiler, "parse_rule", boom)

    assert asyncio.run(compile_ruleset(R1, llm=fake_llm(NIGHT0_ANSWERS))) is None


def test_compile_left_running_by_a_closed_loop_is_started_again():
    llm = fake_llm(NIGHT0_ANSWERS, delay=0.05)

    async def abandon():
        asyncio.ensure_future(compile_ruleset(R1, llm=llm))
        await asyncio.sleep(0)  # the shared compile is registered, then this loop closes

    asyncio.run(abandon())

    assert asyncio.run(compile_ruleset(R1, llm=llm)) == R1_COMPILED


def test_slow_failure_is_not_retried(monkeypatch):
    monkeypatch.setattr(compiler, "FAST_FAIL_S", 0.05)
    calls = []

    async def slow_broken(system, t):
        calls.append(t)
        await asyncio.sleep(0.1)
        raise RuntimeError("502 after a while")

    assert asyncio.run(compile_ruleset(R1, llm=slow_broken)) is None
    assert len(calls) == 1


@pytest.mark.parametrize("first", ["raise", "timeout", "unusable"])
def test_failed_translation_is_not_cached(monkeypatch, first):
    monkeypatch.setattr(compiler, "LLM_TIMEOUT_S", 0.1)
    calls = []
    failing = True

    async def llm(system, t):
        calls.append(t)
        if failing:
            if first == "raise":
                raise RuntimeError("provider down")
            if first == "timeout":
                await asyncio.sleep(1)
            return "not json"
        return NIGHT0_ANSWERS[t]

    assert asyncio.run(compile_ruleset(R1, llm=llm)) is None
    failing = False
    before = len(calls)

    assert asyncio.run(compile_ruleset(R1, llm=llm)) == R1_COMPILED
    assert len(calls) == before + 1


def test_cancelled_waiter_does_not_cancel_the_shared_compile():
    llm = fake_llm(NIGHT0_ANSWERS, delay=0.1)

    async def scenario():
        first = asyncio.create_task(compile_ruleset(R1, llm=llm))
        second = asyncio.create_task(compile_ruleset(R1, llm=llm))
        await asyncio.sleep(0.02)
        first.cancel()
        return await second

    assert asyncio.run(scenario()) == R1_COMPILED
    assert len(llm.calls) == 1


# Calls the real LLM. On demand: python -m pytest -q -m live
@pytest.mark.live
@pytest.mark.skipif(not os.environ.get("LLM_API_KEY"), reason="LLM_API_KEY not set")
def test_live_cold_compile_of_six_rules_is_under_six_seconds():
    ruleset = ruleset_of(*((t, True) for t in SIX_TEXTS))
    start = time.perf_counter()

    out = asyncio.run(compile_ruleset(ruleset))

    elapsed = time.perf_counter() - start
    assert out is not None
    assert elapsed < 6, f"cold compile took {elapsed:.2f} s"
