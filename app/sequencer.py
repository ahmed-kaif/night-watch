"""Per-session sequencing: ordering, duplicates, gaps, stored replies.

Responsibilities (PLAN.md §3.4):
  * process events of one session strictly in `seq` order;
  * hold a request open while an earlier seq is missing, up to
    `config.gap_timeout_ms` (1500 ms), then give the missing slot(s) up;
  * answer duplicates with the stored first response, byte for byte;
  * answer a different payload for a known seq with 409 PAYLOAD_MISMATCH;
  * answer a late copy of a given-up seq with 409 STALE_SEQ;
  * keep sessions isolated from each other.

One `Session` per `session_id`; sessions never share state.
"""

import asyncio
import copy
import logging
from dataclasses import dataclass, field

from .canon import canon
from .validate import TYPE_FIELDS

log = logging.getLogger("sequencer")

# Session lifetime after SESSION_END is stored.
SESSION_TTL_S = 1800

# Result shape: (status, body)
Result = tuple[int, dict]

ACK_BODY = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def ack() -> Result:
    """A fresh ACK result. Never share the dict itself."""
    return (
        200,
        {
            "decision": "ACK",
            "reason_codes": ["NONE"],
            "matched_rules": [],
            "actions": [],
        },
    )


def err(status: int, code: str) -> Result:
    return (status, {"error": code})


@dataclass
class Session:
    night: object | None = None
    gap_s: float = 1.5
    next_seq: int = 1
    # seq -> (canon, result) for every processed seq, including 422s.
    stored: dict[int, tuple[str, Result]] = field(default_factory=dict)
    # seq -> (event, canon, future) for events waiting for their turn.
    pending: dict[int, tuple[dict, str, asyncio.Future]] = field(default_factory=dict)
    busy: bool = False
    gap_handle: asyncio.TimerHandle | None = None
    ended: bool = False


sessions: dict[str, Session] = {}


def _pump(s: Session) -> None:
    """Advance the session if possible. Never blocks."""
    if s.busy:
        return
    if s.next_seq in s.pending:
        if s.gap_handle is not None:
            s.gap_handle.cancel()
            s.gap_handle = None
        s.busy = True
        asyncio.create_task(_run(s))
    elif s.pending and s.gap_handle is None:
        # A hole: wait for the missing seq, up to gap_s.
        loop = asyncio.get_running_loop()
        s.gap_handle = loop.call_later(s.gap_s, _give_up, s)


async def _run(s: Session) -> None:
    """Process pending events in seq order until the next hole."""
    try:
        while s.next_seq in s.pending:
            evt, c, fut = s.pending[s.next_seq]
            try:
                result = await _process(s, evt)
            except Exception:
                log.exception("event failed session processing")
                result = err(500, "INTERNAL")
            s.stored[s.next_seq] = (c, result)
            del s.pending[s.next_seq]
            if not fut.done():
                fut.set_result(result)
            s.next_seq += 1
    finally:
        s.busy = False
        _pump(s)


async def _process(s: Session, evt: dict) -> Result:
    """Hand the event to the night's pipeline (P2's interface)."""
    if s.night is None:
        # seq 1 is SESSION_START; create_night returns (night, result).
        from .night import create_night

        night, result = await create_night(evt)
        s.night = night
        if result[0] == 200:
            s.gap_s = _gap_seconds(evt)
        return result

    if evt.get("type") == "SESSION_END":
        s.ended = True
        _schedule_expiry(evt.get("session_id"))

    return await s.night.process(evt)


def _gap_seconds(evt: dict) -> float:
    cfg = evt.get("config") or {}
    ms = cfg.get("gap_timeout_ms")
    if type(ms) is int and ms >= 0:
        return ms / 1000.0
    return 1.5


def _snapshot(evt: dict) -> dict:
    """A deep-enough copy of an event for duplicate comparison.

    The pipeline is free to annotate the event it receives (a cached
    timestamp, for example). Those annotations must not change how a later
    copy of the same delivery is recognised, so the canon is computed from
    a snapshot taken before the event is handed over.
    """
    return copy.deepcopy(evt)


def _give_up(s: Session) -> None:
    """The gap timer fired: skip the missing slot(s) and continue."""
    s.gap_handle = None
    if s.pending and s.next_seq not in s.pending:
        s.next_seq = min(s.pending)
    _pump(s)


def _schedule_expiry(session_id: str | None) -> None:
    if not session_id:
        return
    loop = asyncio.get_running_loop()
    loop.call_later(SESSION_TTL_S, sessions.pop, session_id, None)


async def submit(evt: dict) -> Result:
    """Accept one event for its session and return the response."""
    sid = evt["session_id"]
    seq = evt["seq"]
    etype = evt["type"]

    if etype == "SESSION_START":
        return await _start_session(evt)

    s = sessions.get(sid)
    if s is None:
        return err(400, "UNKNOWN_SESSION")

    # The night may still be compiling its ruleset; wait for seq 1 to land.
    if s.night is None:
        pend = s.pending.get(1)
        if pend is not None:
            await asyncio.shield(pend[2])

    if s.night is None:
        return err(400, "UNKNOWN_SESSION")

    # Account checks need the night's account table.
    bad = _check_accounts(s.night, evt)
    if bad is not None:
        return bad

    # The canon is taken from a snapshot, so a later mutation of the event
    # by the pipeline cannot change how duplicates are recognised.
    snapshot = _snapshot(evt)
    c = canon(snapshot)

    if seq in s.stored:
        prev_c, prev_result = s.stored[seq]
        if prev_c == c:
            return prev_result
        return err(409, "PAYLOAD_MISMATCH")

    if seq in s.pending:
        _evt, prev_c, fut = s.pending[seq]
        if prev_c == c:
            return await asyncio.shield(fut)
        return err(409, "PAYLOAD_MISMATCH")

    if seq < s.next_seq:
        # The slot was given up (or already passed) without this event.
        return err(409, "STALE_SEQ")

    loop = asyncio.get_running_loop()
    fut: asyncio.Future = loop.create_future()
    s.pending[seq] = (evt, c, fut)
    _pump(s)
    return await fut


async def _start_session(evt: dict) -> Result:
    """Handle seq 1. The session must exist before any await."""
    sid = evt["session_id"]
    seq = evt["seq"]
    c = canon(_snapshot(evt))

    s = sessions.get(sid)
    if s is not None:
        if seq in s.stored:
            prev_c, prev_result = s.stored[seq]
            if prev_c == c:
                return prev_result
            return err(409, "PAYLOAD_MISMATCH")
        if seq in s.pending:
            _evt, prev_c, fut = s.pending[seq]
            if prev_c == c:
                return await asyncio.shield(fut)
            return err(409, "PAYLOAD_MISMATCH")
        if seq < s.next_seq:
            return err(409, "STALE_SEQ")

    s = sessions.get(sid)
    if s is None:
        s = Session()
        sessions[sid] = s
    loop = asyncio.get_running_loop()
    fut: asyncio.Future = loop.create_future()
    s.pending[seq] = (evt, c, fut)
    s.busy = True

    # Compile the ruleset without blocking the event loop.
    from .night import create_night

    try:
        night, result = await create_night(evt)
    except Exception:
        log.exception("SESSION_START failed")
        result = err(500, "INTERNAL")
        night = None
    s.night = night
    if night is not None:
        s.gap_s = _gap_seconds(evt)
    s.stored[seq] = (c, result)
    del s.pending[seq]
    if not fut.done():
        fut.set_result(result)
    s.next_seq = max(s.next_seq, seq + 1)
    s.busy = False
    _pump(s)
    return result


def _check_accounts(night, evt: dict) -> Result | None:
    """UNKNOWN_ACCOUNT for unknown money accounts and INTERNAL payees."""
    if "account_id" not in TYPE_FIELDS[evt["type"]]:
        return None
    accounts = getattr(night, "accounts", None)
    if not accounts:
        return None
    acct = evt.get("account_id")
    if acct is not None and acct not in accounts:
        return err(400, "UNKNOWN_ACCOUNT")
    if evt.get("type") == "TRANSFER" and evt.get("rail") == "INTERNAL":
        cp = (evt.get("counterparty") or {}).get("account_id")
        if cp is not None and cp not in accounts:
            return err(400, "UNKNOWN_ACCOUNT")
    return None
