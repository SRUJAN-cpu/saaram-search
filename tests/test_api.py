import asyncio
import time
from unittest.mock import AsyncMock

import httpx
import pytest

from app.api.routes import app, context, retrieval
from app.contracts import (
    FindRequest, FindReply, InspectRequest, InspectReply, OpenRequest, OpenReply,
)
from app.core import deadline
from app.core.config import LIMITS
from app.core.security import Blocked

base = dict(contract="agent-search/1")
url = "https://example.org/"
cases = [
    ("/find", retrieval, "find", FindRequest, dict(query="q", role=None, freshness=None),
     FindReply, dict(results=[dict(url=url, title="", date=None, trust=0.5, why="")])),
    ("/inspect", context, "inspect", InspectRequest, dict(query="q", url=url),
     InspectReply, dict(outline=[dict(slice_id="a", title="", tokens=0, kind="table")], warnings=[])),
    ("/open", context, "open_slice", OpenRequest, dict(url=url, slice_id="a"),
     OpenReply, dict(slice_id="a", kind="table", content="", date=None, warnings=[])),
]


def post(path, **kwargs):
    async def call():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://127.0.0.1") as client:
            return await client.post(path, **kwargs)
    return asyncio.run(call())


def error(response, code):
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json"
    assert set(response.json()) == {"error"}
    detail = response.json()["error"]
    assert set(detail) == {"code", "message"} and detail["code"] == code
    assert isinstance(detail["message"], str)


@pytest.mark.parametrize("path,module,name,req,fields,model,data", cases)
def test_routes(monkeypatch, path, module, name, req, fields, model, data):
    body = base | fields
    error(post(path, json=body), "unsupported")
    reply = model(**data)
    mock = AsyncMock(return_value=reply)
    monkeypatch.setattr(module, name, mock)
    assert post(path, json=body).json() == data
    mock.assert_awaited_once_with(req(**body))
    gap = LIMITS[path] - len(reply.model_dump_json().encode())
    for extra in (0, 1):
        text = "ಕ" + "a"*(gap - 3 + extra)
        if path == "/find":
            reply.results[0].title = text
        elif path == "/inspect":
            reply.outline[0].title = text
        else:
            reply.content = text
        response = post(path, json=body)
        if extra:
            error(response, "internal")
        else:
            assert len(response.content) == LIMITS[path]


def test_invalid():
    error(post("/find/", json=base), "unsupported")
    error(post("/find", json=base), "unsupported")
    error(post("/find", content=b"{", headers={"Content-Type":"application/json"}), "unsupported")


def test_echo(monkeypatch):
    wrong = OpenReply(**(cases[2][-1] | dict(slice_id="b")))
    monkeypatch.setattr(context, "open_slice", AsyncMock(return_value=wrong))
    error(post("/open", json=base | cases[2][4]), "internal")


@pytest.mark.parametrize("exc,code", [(Blocked, "blocked"), (RuntimeError, "internal")])
def test_private(monkeypatch, caplog, exc, code):
    secret = "private-marker"
    account = dict.fromkeys(["username", "password", "login_url", "cookie"], secret)
    body = base | cases[0][4] | dict(account=account, source=dict(search_url="opaque"))
    mock = AsyncMock(side_effect=exc(secret))
    monkeypatch.setattr(retrieval, "find", mock)
    response = post("/find", json=body)
    error(response, code)
    assert secret not in response.text + caplog.text + repr(mock.await_args)
    assert mock.await_args.args[0].account.cookie.get_secret_value() == secret


def test_timeout(monkeypatch):
    async def slow(request):
        await asyncio.sleep(1)
    monkeypatch.setattr(retrieval, "find", slow)
    monkeypatch.setattr(deadline.Deadline, "start", lambda: deadline.Deadline(time.monotonic()+0.03))
    error(post("/find", json=base | cases[0][4]), "internal")
