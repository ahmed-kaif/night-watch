"""Night Watch HTTP service.

Two endpoints (SPEC §1):
  GET  /health  -> 200 {"status":"ok"}
  POST /decide  -> one event in, one decision out

The body of /decide is parsed by hand. FastAPI's automatic validation would
return its own 422 body, which is never a correct answer here (PLAN.md §0).
"""

import json
import logging
import sys

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from . import sequencer
from .validate import validate_shape

logging.basicConfig(
    level=logging.INFO,
    stream=sys.stdout,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
log = logging.getLogger("api")

# A real event is well under 100 kB (the ruleset text is the biggest part).
# The limit only guards against a runaway body.
MAX_BODY_BYTES = 4 * 1024 * 1024

app = FastAPI()


def error(status: int, code: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": code})


@app.exception_handler(RequestValidationError)
async def on_invalid(request: Request, exc: RequestValidationError):
    # Safety net: /decide never uses FastAPI's model validation.
    return error(400, "MALFORMED_JSON")


@app.exception_handler(HTTPException)
async def on_http(request: Request, exc: HTTPException):
    return error(exc.status_code, str(exc.detail))


@app.exception_handler(Exception)
async def on_crash(request: Request, exc: Exception):
    log.exception("unhandled error")
    return error(500, "INTERNAL_ERROR")


@app.get("/health")
async def health():
    return {"status": "ok"}


def _reject(name: str):
    raise ValueError(f"invalid JSON constant: {name}")


@app.post("/decide")
async def decide(request: Request):
    try:
        raw = await request.body()
        if len(raw) > MAX_BODY_BYTES:
            return error(400, "MALFORMED_JSON")
        try:
            evt = json.loads(raw, parse_constant=_reject)
        except Exception:
            return error(400, "MALFORMED_JSON")
        if type(evt) is not dict:
            return error(400, "MALFORMED_JSON")

        bad = validate_shape(evt)
        if bad is not None:
            return JSONResponse(status_code=bad[0], content=bad[1])

        status, body = await sequencer.submit(evt)
        log.info(
            "session=%s seq=%s type=%s status=%s",
            evt.get("session_id"),
            evt.get("seq"),
            evt.get("type"),
            status,
        )
        return JSONResponse(status_code=status, content=body)
    except Exception:
        log.exception("decide failed")
        return error(500, "INTERNAL_ERROR")
