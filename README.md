# Night Watch — Mission 01

A real-time fraud decisioning API for a simulated night of banking activity.
The grader streams many concurrent "nights" (sessions); for every event the
service returns one decision — `APPROVE`, `HOLD`, `DECLINE` or `ACK`.

## Endpoints

| Method | Path | Response |
|---|---|---|
| `GET` | `/health` | `200 {"status":"ok"}` |
| `POST` | `/decide` | one event in, one decision out (JSON) |

## Setup

```bash
python3.12 -m venv .venv          # Python 3.11+ required
source .venv/bin/activate
pip install -r requirements.txt
```

Run locally:

```bash
uvicorn app.main:app --reload --port 8000
```

Tests:

```bash
python -m pytest -q
```

Replay a night file against a running service:

```bash
python scripts/replay.py tests/nights/night0.json http://localhost:8000
```

## Tech stack

Python 3.12 · FastAPI · Uvicorn · Docker. One process, one worker, all state
in memory. No database, no auth, no frontend.

> **Single worker only.** The service keeps every night in memory, so a second
> worker would be a second, disconnected memory. Never start uvicorn with
> `--workers N` (N > 1).

## Architecture

```
POST /decide
  parse JSON (raw body)          -> 400 MALFORMED_JSON
  validate envelope + fields     -> 400 MISSING_FIELD / INVALID_FIELD / UNKNOWN_TYPE
  session lookup                 -> 400 UNKNOWN_SESSION
  duplicate / stale check        -> 409 PAYLOAD_MISMATCH / STALE_SEQ
  reorder buffer per session     -> hold until the gap fills or 1500 ms pass
  process in seq order           -> money pipeline / rule engine
  reply
```

Modules:

| Module | Owner | Purpose |
|---|---|---|
| `app/main.py` | Edge | HTTP layer, body parsing, error responses |
| `app/validate.py` | Edge | envelope and per-type field validation |
| `app/sequencer.py` | Edge | per-session ordering, gaps, duplicates, stored replies |
| `app/canon.py` | Edge | canonical JSON for duplicate comparison |
| `app/jsontypes.py` | Edge | strict JSON type helpers (`bool` is not an `int`) |
| `app/night.py` | Bank | night state, ledger, decision pipeline |
| `app/features.py` | Bank | every `f.*` feature |
| `app/compiler.py` | Brain | English rule text -> compiled JSON rule |
| `app/evaluator.py` | Brain | condition evaluation |
| `app/facts.py` | Brain | built-in facts and the `facts` output |
| `app/explain.py` | Brain | human-readable explanation |

`app/jsontypes.py` and `app/timeutil.py` are shared and read-only for the
other owners.

### Why the body is parsed by hand

FastAPI validates Pydantic models automatically and answers `422` with its own
body. That body is never a correct answer for this API, so `/decide` takes the
raw `Request`, reads the bytes and parses them with `json.loads`. `NaN` and
`Infinity` are rejected explicitly.

## Deployment

Always-on single instance with in-memory state (Railway, Fly.io with one
machine, or a paid Render instance). **No autosleep** — a sleeping tier that
restarts mid-night loses the running night's state.

```bash
docker build -t night-watch .
docker run -p 8000:8000 -e PORT=8000 night-watch
```

Environment variables: `PORT`, `LLM_API_KEY`, `LLM_MODEL`, `MULTI_POLICY`.

Verify a deploy:

```bash
curl https://<url>/health
python scripts/replay.py tests/nights/night0.json https://<url>
```

See [docs/DEPLOY.md](docs/DEPLOY.md) for the full checklist.

## AI tools used

- **Claude Code (Anthropic Claude Code CLI)** — implementation of the edge
  layer (validation, sequencing, replay harness) and the test suite.

## Credits

Problem statement and rule language: the Night Watch organizer.
