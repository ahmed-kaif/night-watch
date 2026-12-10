import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

app = FastAPI()
log = logging.getLogger("api")


def error(status: int, message: str) -> JSONResponse:
    # TODO: match the error shape in the problem statement
    return JSONResponse(status_code=status, content={"error": message})


@app.exception_handler(RequestValidationError)
async def on_invalid(request: Request, exc: RequestValidationError):
    return error(400, "invalid request")  # FastAPI default is 422; check the spec


@app.exception_handler(HTTPException)
async def on_http(request: Request, exc: HTTPException):
    return error(exc.status_code, str(exc.detail))


@app.exception_handler(Exception)
async def on_crash(request: Request, exc: Exception):
    log.exception("unhandled error")
    return error(500, "internal error")


@app.get("/health")
def health():
    return {"status": "ok"}
