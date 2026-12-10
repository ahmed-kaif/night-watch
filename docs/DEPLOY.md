# Deploy checklist (P1)

The service keeps every night in memory, so the host matters more than usual.

## Rules

1. **One instance, one worker.** State is per `session_id` in RAM. A second
   worker is a second, disconnected memory. Never start uvicorn with
   `--workers N` (N > 1). The `Dockerfile` CMD has no `--workers` flag — keep
   it that way.
2. **Always on.** No autosleep, no scale-to-zero. A sleeping tier that
   restarts mid-night loses that night's state and every check on it fails.
3. **Never restart between 22:00 and the end of the evaluation window.** The
   service must stay up until **12 Dec, 22:00**.
4. **Restart only when nothing is in flight**, and only if it must be.

## Hosts

| Host | Setup |
|---|---|
| Railway | New project -> Deploy from repo. One replica, no sleep. |
| Fly.io | One machine, `fly scale count 1`, no autosuspend (`fly scale` with `auto_stop_machines = false`). |
| Render | **Paid** web service. The free tier sleeps and loses state. |

## Environment variables

| Name | Purpose |
|---|---|
| `PORT` | Port the platform assigns. The CMD reads `${PORT:-8000}`. |
| `LLM_API_KEY` | API key for the rule compiler (P3). |
| `LLM_MODEL` | Model id for the rule compiler (P3). |
| `MULTI_POLICY` | How to combine several matched rules: `severe` (default), `first`, `last`. |

Never commit these. Set them in the platform's secret store.

## Build

```bash
docker build -t night-watch .
docker run --rm -p 8000:8000 -e PORT=8000 night-watch
```

The image is `python:3.12-slim`, installs `requirements.txt`, copies `app/`
and runs:

```
uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}
```

## Verify a deploy

```bash
# 1. health
curl -i https://<url>/health
#    -> 200 {"status":"ok"}

# 2. the full night replay
python scripts/replay.py tests/nights/night0.json https://<url>
#    -> every delivery PASS
```

The replay rewrites `session_id` to a random value on every run, so it can be
run repeatedly against the same deployment without colliding with itself.

If the replay reports failures on money events only, the rule engine (P2/P3)
is the problem, not the edge. If it reports `400`/`409` errors, the edge is
the problem.
