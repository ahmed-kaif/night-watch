"""Replay a night file against a running service.

Usage:
    python scripts/replay.py <night.json> [base_url]

Delivers every event of the file. Deliveries that belong to the same
out-of-order wave are sent concurrently (staggered 0-100 ms in listed
order); everything else is sent one at a time, awaiting each.

Compares the HTTP status and every body field except `explanation`.
For `facts`, each expected key must be present with the expected value.
"""

import asyncio
import copy
import json
import random
import sys
import uuid

import httpx


def load(path: str) -> dict:
    with open(path) as f:
        return json.load(f)


def rewrite_session(night: dict) -> dict:
    """Give the run a fresh session id so replays never collide."""
    night = copy.deepcopy(night)
    sid = "REPLAY-" + uuid.uuid4().hex[:12]
    for d in night.get("deliveries") or []:
        e = d.get("event") or {}
        if "session_id" in e:
            e["session_id"] = sid
    return night


def waves(night: dict) -> list[list[dict]]:
    """Group deliveries into send groups.

    Only an out-of-order wave is sent concurrently. Everything else is
    sent one at a time, each awaited before the next, so the session is
    built up in order.
    """
    groups: list[list[dict]] = []
    current: list[dict] = []
    current_key: object = None
    for d in night.get("deliveries") or []:
        if d.get("wave") == "ooo":
            key = ("ooo", d.get("block"))
        else:
            key = ("seq", d.get("event", {}).get("seq"))
        if key != current_key:
            if current:
                groups.append(current)
            current = []
            current_key = key
        current.append(d)
    if current:
        groups.append(current)
    return groups


async def send_group(client: httpx.AsyncClient, base: str, group: list[dict]) -> list[dict]:
    """Send one group. Out-of-order waves go out concurrently."""
    if len(group) == 1 or group[0].get("wave") != "ooo":
        # Sequential: send and await each one before the next.
        out = []
        for d in group:
            r = await client.post(f"{base}/decide", json=d["event"])
            out.append({"delivery": d, "status": r.status_code, "body": _safe_json(r)})
        return out

    async def one(d):
        await asyncio.sleep(random.uniform(0, 0.1))
        r = await client.post(f"{base}/decide", json=d["event"])
        return {"delivery": d, "status": r.status_code, "body": _safe_json(r)}

    return list(await asyncio.gather(*(one(d) for d in group)))


def _safe_json(r: httpx.Response):
    try:
        return r.json()
    except Exception:
        return {"__raw__": r.text}


def compare(expected: dict, status: int, body) -> list[str]:
    """Return a list of mismatch descriptions (empty means PASS)."""
    problems: list[str] = []
    exp_status = expected.get("status", 200)
    if status != exp_status:
        problems.append(f"status: expected {exp_status}, got {status}")
    exp_body = expected.get("body")
    if exp_body is None:
        return problems
    if not isinstance(body, dict):
        problems.append(f"body: expected object, got {body!r}")
        return problems

    for key, want in exp_body.items():
        if key == "explanation":
            continue
        if key not in body:
            problems.append(f"{key}: missing (expected {want!r})")
            continue
        got = body[key]
        if key == "facts":
            if not isinstance(got, dict):
                problems.append(f"facts: expected object, got {got!r}")
                continue
            for fk, fv in (want or {}).items():
                if fk not in got:
                    problems.append(f"facts.{fk}: missing (expected {fv!r})")
                elif got[fk] != fv:
                    problems.append(f"facts.{fk}: expected {fv!r}, got {got[fk]!r}")
            continue
        if got != want:
            problems.append(f"{key}: expected {want!r}, got {got!r}")
    return problems


async def run(path: str, base: str) -> int:
    night = rewrite_session(load(path))
    failures = 0
    total = 0
    async with httpx.AsyncClient(timeout=30.0) as client:
        try:
            hr = await client.get(f"{base}/health")
            if hr.status_code != 200:
                print(f"HEALTH FAIL status={hr.status_code} body={hr.text}")
                failures += 1
            else:
                print("HEALTH OK")
        except Exception as e:
            print(f"HEALTH FAIL {e}")
            return 1

        for group in waves(night):
            results = await send_group(client, base, group)
            for res in results:
                total += 1
                d = res["delivery"]
                seq = (d.get("event") or {}).get("seq")
                problems = compare(d, res["status"], res["body"])
                if problems:
                    failures += 1
                    print(f"FAIL seq={seq} status={res['status']}")
                    for p in problems:
                        print(f"      {p}")
                else:
                    print(f"PASS seq={seq} status={res['status']}")

    print(f"\n{total - failures}/{total} passed")
    return 1 if failures else 0


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    path = sys.argv[1]
    base = sys.argv[2] if len(sys.argv) > 2 else "http://localhost:8000"
    base = base.rstrip("/")
    return asyncio.run(run(path, base))


if __name__ == "__main__":
    raise SystemExit(main())
