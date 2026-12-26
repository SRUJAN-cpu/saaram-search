import asyncio

from fastapi import FastAPI, Response
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException

from app.context import service as context
from app.contracts import (
    Error, ErrorReply, FindReply, FindRequest, InspectReply, InspectRequest,
    OpenReply, OpenRequest, unsupported,
)
from app.core import deadline, logging
from app.core.config import LIMITS
from app.core.security import Blocked
from app.retrieval import service as retrieval

app = FastAPI(redirect_slashes=False, docs_url=None, redoc_url=None, openapi_url=None)


def json_reply(reply, limit=65536):
    body = reply.model_dump_json().encode("utf-8")
    if len(body) > limit:
        raise ValueError("Reply too large")
    return Response(body, media_type="application/json")


@app.exception_handler(RequestValidationError)
@app.exception_handler(HTTPException)
async def invalid(request, exc):
    return json_reply(unsupported())


async def guard(scope, receive, send, app):
    started = False

    async def tracked_send(message):
        nonlocal started
        if message["type"] == "http.response.start":
            started = True
        await send(message)

    budget = deadline.Deadline.start()
    token = deadline.current.set(budget)
    try:
        async with asyncio.timeout(budget.remaining()):
            return await app(scope, receive, tracked_send)
    except Blocked:
        response = json_reply(ErrorReply(error=Error(code="blocked", message="Destination blocked")))
    except Exception as exc:
        logging.failure(timed_out=isinstance(exc, TimeoutError))
        response = json_reply(ErrorReply(error=Error(code="internal", message="Request failed")))
    finally:
        deadline.current.reset(token)
    if not started:
        await response(scope, receive, send)


class Boundary:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            return await guard(scope, receive, send, self.app)
        return await self.app(scope, receive, send)


app.add_middleware(Boundary)


def checked(path, reply, expected):
    model = ErrorReply if isinstance(reply, ErrorReply) else expected
    return json_reply(model.model_validate(reply), LIMITS[path])


@app.post("/find")
async def find(request: FindRequest):
    return checked("/find", await retrieval.find(request), FindReply)


@app.post("/inspect")
async def inspect(request: InspectRequest):
    return checked("/inspect", await context.inspect(request), InspectReply)


@app.post("/open")
async def open_slice(request: OpenRequest):
    reply = await context.open_slice(request)
    if not isinstance(reply, ErrorReply) and (
        not isinstance(reply, OpenReply) or reply.slice_id != request.slice_id
    ):
        raise ValueError("Unexpected slice")
    return checked("/open", reply, OpenReply)
