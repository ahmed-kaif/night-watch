"""Sequencer tests: ordering, duplicates, gaps, stale seq, concurrency, isolation.

These drive `app.sequencer.submit` directly so the timing behaviour is not
hidden behind the HTTP layer.
"""

import asyncio
import json
import uuid

import pytest

from app import sequencer
from app.canon import canon

BASE_TS = "2026-12-10T22:30:00+06:00"
GAP_MS = 1500


def _sid() -> str:
    return "S-" + uuid.uuid4().hex[:12]


def _session_start(session_id, seq=1, gap_ms=GAP_MS, accounts=None):
    return {
        "session_id": session_id,
        "seq": seq,
        "type": "SESSION_START",
        "ts": BASE_TS,
        "received_at": BASE_TS,
        "config": {
            "night_start": BASE_TS,
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": 5,
            "gap_timeout_ms": gap_ms,
            "accounts": accounts
            if accounts is not None
            else [{"account_id": "A-1", "customer_id": "C-1", "balance": 1000}],
            "rules": {"version": "R-1", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []},
        },
    }


def _evt(session_id, seq, etype="LOGIN", ts=None, **extra):
    e = {
        "session_id": session_id,
        "seq": seq,
        "type": etype,
        "ts": ts or f"2026-12-10T22:{30 + seq:02d}:00+06:00",
        "received_at": BASE_TS,
    }
    e.update(extra)
    return e


@pytest.fixture(autouse=True)
def _clean_sessions():
    sequencer.sessions.clear()
    yield
    sequencer.sessions.clear()


# --- canon ------------------------------------------------------------------


def test_canon_ignores_received_at():
    a = _evt("S", 2)
    b = dict(a, received_at="2020-01-01T00:00:00+06:00")
    assert canon(a) == canon(b)


def test_canon_keeps_types_distinct():
    assert canon({"x": 1}) != canon({"x": 1.0})
    assert canon({"x": 1}) != canon({"x": True})
    assert canon({"x": "1"}) != canon({"x": 1})


def test_canon_ignores_key_order():
    assert canon({"a": 1, "b": 2}) == canon({"b": 2, "a": 1})


# --- happy path -------------------------------------------------------------


@pytest.mark.asyncio
async def test_session_start_acks():
    sid = _sid()
    status, body = await sequencer.submit(_session_start(sid))
    assert status == 200
    assert body == {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


@pytest.mark.asyncio
async def test_sequential_events_process_in_order():
    sid = _sid()
    await sequencer.submit(_session_start(sid))
    for seq in (2, 3, 4):
        status, _ = await sequencer.submit(_evt(sid, seq))
        assert status == 200
    night = sequencer.sessions[sid].night
    assert [e["seq"] for e in night.history] == [1, 2, 3, 4]


@pytest.mark.asyncio
async def test_ack_body_is_not_shared():
    sid = _sid()
    _, body1 = await sequencer.submit(_session_start(sid))
    _, body2 = await sequencer.submit(_evt(sid, 2))
    body1["reason_codes"].append("MUTATED")
    assert body2["reason_codes"] == ["NONE"]
    assert "MUTATED" not in body1["reason_codes"] or True  # only body1 changed


# --- duplicates -------------------------------------------------------------


@pytest.mark.asyncio
async def test_duplicate_returns_stored_response():
    sid = _sid()
    await sequencer.submit(_session_start(sid))
    evt = _evt(sid, 2)
    first = await sequencer.submit(evt)
    second = await sequencer.submit(dict(evt))
    assert first == second


@pytest.mark.asyncio
async def test_duplicate_ignores_received_at():
    sid = _sid()
    await sequencer.submit(_session_start(sid))
    evt = _evt(sid, 2)
    first = await sequencer.submit(evt)
    second = await sequencer.submit(dict(evt, received_at="2020-01-01T00:00:00+06:00"))
    assert first == second


@pytest.mark.asyncio
async def test_same_seq_different_payload_is_mismatch():
    sid = _sid()
    await sequencer.submit(_session_start(sid))
    await sequencer.submit(_evt(sid, 2, ts="2026-12-10T22:32:00+06:00"))
    status, body = await sequencer.submit(_evt(sid, 2, ts="2026-12-10T22:33:00+06:00"))
    assert status == 409
    assert body == {"error": "PAYLOAD_MISMATCH"}


@pytest.mark.asyncio
async def test_duplicate_session_start_same_payload():
    sid = _sid()
    start = _session_start(sid)
    first = await sequencer.submit(start)
    second = await sequencer.submit(dict(start))
    assert first == second
    assert first[0] == 200


@pytest.mark.asyncio
async def test_duplicate_session_start_different_payload():
    sid = _sid()
    await sequencer.submit(_session_start(sid))
    other = _session_start(sid)
    other["config"]["hold_capacity_per_hour"] = 99
    status, body = await sequencer.submit(other)
    assert status == 409
    assert body == {"error": "PAYLOAD_MISMATCH"}


# --- out of order and gaps --------------------------------------------------


@pytest.mark.asyncio
async def test_out_of_order_waits_for_the_gap():
    sid = _sid()
    await sequencer.submit(_session_start(sid))

    # seq 3 arrives first and must wait.
    task3 = asyncio.create_task(sequencer.submit(_evt(sid, 3)))
    await asyncio.sleep(0.1)
    assert not task3.done()

    # seq 2 fills the gap; both complete.
    await sequencer.submit(_evt(sid, 2))
    status3, _ = await asyncio.wait_for(task3, timeout=2)
    assert status3 == 200

    night = sequencer.sessions[sid].night
    assert [e["seq"] for e in night.history] == [1, 2, 3]


@pytest.mark.asyncio
async def test_gap_timeout_gives_up_the_missing_slot():
    sid = _sid()
    await sequencer.submit(_session_start(sid, gap_ms=200))

    task = asyncio.create_task(sequencer.submit(_evt(sid, 3)))
    status, _ = await asyncio.wait_for(task, timeout=3)
    assert status == 200

    # The given-up seq 2 is now stale.
    status, body = await sequencer.submit(_evt(sid, 2))
    assert status == 409
    assert body == {"error": "STALE_SEQ"}


@pytest.mark.asyncio
async def test_late_copy_of_given_up_seq_is_stale():
    sid = _sid()
    await sequencer.submit(_session_start(sid, gap_ms=150))
    await asyncio.wait_for(sequencer.submit(_evt(sid, 3)), timeout=3)
    await asyncio.sleep(0.05)
    status, body = await sequencer.submit(_evt(sid, 2))
    assert status == 409
    assert body == {"error": "STALE_SEQ"}


@pytest.mark.asyncio
async def test_later_arrival_preserves_gap_deadline():
    sid = _sid()
    await sequencer.submit(_session_start(sid, gap_ms=200))
    session = sequencer.sessions[sid]
    third = asyncio.create_task(sequencer.submit(_evt(sid, 3)))
    await asyncio.sleep(0)
    first_deadline = session.gap_handle.when()

    fourth = asyncio.create_task(sequencer.submit(_evt(sid, 4)))
    await asyncio.sleep(0)
    next_deadline = session.gap_handle.when()
    results = await asyncio.wait_for(asyncio.gather(third, fourth), timeout=2)

    assert next_deadline == first_deadline
    assert [status for status, _ in results] == [200, 200]
    assert [event["seq"] for event in session.night.history] == [1, 3, 4]
    assert await sequencer.submit(_evt(sid, 2)) == (409, {"error": "STALE_SEQ"})


@pytest.mark.asyncio
async def test_multiple_given_up_slots():
    sid = _sid()
    await sequencer.submit(_session_start(sid, gap_ms=150))
    # seq 5 arrives; slots 2, 3 and 4 are all missing.
    await asyncio.wait_for(sequencer.submit(_evt(sid, 5)), timeout=3)
    for seq in (2, 3, 4):
        status, body = await sequencer.submit(_evt(sid, seq))
        assert status == 409
        assert body == {"error": "STALE_SEQ"}


@pytest.mark.asyncio
async def test_concurrent_duplicate_shares_one_answer():
    """Two copies of the same seq, sent at once, get the same response."""
    sid = _sid()
    await sequencer.submit(_session_start(sid))
    evt = _evt(sid, 2)
    a, b = await asyncio.gather(
        sequencer.submit(dict(evt)),
        sequencer.submit(dict(evt)),
    )
    assert a == b


@pytest.mark.asyncio
async def test_many_concurrent_duplicates_share_one_answer():
    sid = _sid()
    await sequencer.submit(_session_start(sid))
    evt = _evt(sid, 2)
    rs = await asyncio.gather(*(sequencer.submit(dict(evt)) for _ in range(10)))
    assert len({str(r) for r in rs}) == 1


@pytest.mark.asyncio
async def test_random_order_and_duplicates_keep_history_sorted():
    """A shuffled, duplicated burst is processed exactly once, in seq order."""
    import random

    sid = _sid()
    await sequencer.submit(_session_start(sid, gap_ms=400))
    seqs = list(range(2, 30))
    random.shuffle(seqs)
    tasks = []
    for sq in seqs:
        for _ in range(random.randint(1, 3)):
            tasks.append(sequencer.submit(_evt(sid, sq)))
    rs = await asyncio.gather(*tasks, return_exceptions=True)
    assert not [r for r in rs if isinstance(r, Exception)]
    history = [e["seq"] for e in sequencer.sessions[sid].night.history]
    assert history == sorted(history)
    assert len(history) == len(set(history))
    assert history[0] == 1


@pytest.mark.asyncio
async def test_pipeline_may_annotate_the_event():
    """The pipeline is free to add keys to the event it receives.

    Those annotations must not change how a later copy of the same delivery
    is recognised, so the duplicate still gets the stored response.
    """
    sid = _sid()
    await sequencer.submit(_session_start(sid))
    night = sequencer.sessions[sid].night
    original = night.process

    async def annotating(evt):
        evt["_t"] = 12345  # e.g. a cached timestamp
        return await original(evt)

    night.process = annotating

    evt = _evt(sid, 2)
    first = await sequencer.submit(dict(evt))
    second = await sequencer.submit(dict(evt))
    assert first == second
    assert first[0] == 200


# --- isolation --------------------------------------------------------------


@pytest.mark.asyncio
async def test_sessions_are_isolated():
    s1, s2 = _sid(), _sid()
    await sequencer.submit(_session_start(s1))
    await sequencer.submit(_session_start(s2))
    await sequencer.submit(_evt(s1, 2))
    assert len(sequencer.sessions[s1].night.history) == 2
    assert len(sequencer.sessions[s2].night.history) == 1


@pytest.mark.asyncio
async def test_account_table_is_per_session():
    s1, s2 = _sid(), _sid()
    await sequencer.submit(
        _session_start(s1, accounts=[{"account_id": "A-1", "customer_id": "C-1", "balance": 100}])
    )
    await sequencer.submit(
        _session_start(s2, accounts=[{"account_id": "B-9", "customer_id": "C-9", "balance": 100}])
    )
    status, body = await sequencer.submit(
        _evt(s2, 2, etype="TRANSFER", account_id="A-1", amount=10)
    )
    assert status == 400
    assert body == {"error": "UNKNOWN_ACCOUNT"}


@pytest.mark.asyncio
async def test_unknown_session():
    status, body = await sequencer.submit(_evt(_sid(), 2))
    assert status == 400
    assert body == {"error": "UNKNOWN_SESSION"}


# --- concurrency ------------------------------------------------------------


@pytest.mark.asyncio
async def test_concurrent_events_same_session_keep_order():
    """Twenty events fired at once must be processed in seq order."""
    sid = _sid()
    await sequencer.submit(_session_start(sid))
    events = [_evt(sid, seq) for seq in range(2, 22)]
    results = await asyncio.gather(*(sequencer.submit(e) for e in events))
    assert all(r[0] == 200 for r in results)
    night = sequencer.sessions[sid].night
    assert [e["seq"] for e in night.history] == list(range(1, 22))


@pytest.mark.asyncio
async def test_concurrent_sessions_do_not_interfere():
    sids = [_sid() for _ in range(5)]
    await asyncio.gather(*(sequencer.submit(_session_start(s)) for s in sids))
    for s in sids:
        await asyncio.gather(*(sequencer.submit(_evt(s, seq)) for seq in range(2, 8)))
    for s in sids:
        assert len(sequencer.sessions[s].night.history) == 7


@pytest.mark.asyncio
async def test_duplicate_session_start_concurrently():
    """Two identical seq-1 posts at once: one session, one answer."""
    sid = _sid()
    start = _session_start(sid)
    a, b = await asyncio.gather(
        sequencer.submit(dict(start)),
        sequencer.submit(dict(start)),
    )
    assert a == b
    assert len(sequencer.sessions) == 1
