import asyncio
import json
import time
from unittest.mock import AsyncMock

import httpx
import pytest

from app.contracts import ErrorReply, FindRequest, unsupported
from app.core import deadline
from app.core.security import Blocked, Destination
from app.retrieval import service, tavily
from app.retrieval.discovery import SearchCandidate

KEY = "fake-test-key"
API = "https://api.tavily.com/search"


@pytest.fixture(autouse=True)
def resolver(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", KEY)
    resolve = AsyncMock(return_value=Destination(httpx.URL(API), ("8.8.8.8",)))
    monkeypatch.setattr(tavily, "validate_destination", resolve)
    return resolve


def run(handler, *, source=None):
    provider = tavily.TavilyProvider(transport=httpx.MockTransport(handler))
    return asyncio.run(provider.search("  ಸಾರ  ", search_url=source))


def test_public_request(resolver, caplog):
    calls = []

    def handler(req):
        calls.append(req)
        assert req.method == "POST"
        assert str(req.url) == "https://8.8.8.8/search"
        assert req.headers["host"] == req.extensions["sni_hostname"] == "api.tavily.com"
        assert req.headers["authorization"] == f"Bearer {KEY}"
        assert "cookie" not in req.headers
        assert json.loads(req.content) == {
            "query": "  ಸಾರ  ", "search_depth": "basic", "max_results": 20,
            "include_raw_content": False, "include_answer": False,
            "include_published_date": True,
        }
        return httpx.Response(200, json={"answer": "discard", "results": [
            {"title": "First", "url": "https://example.org/a", "score": 0.12,
             "content": "Excerpt", "raw_content": "discard"},
            {"url": "file:///bad"},
            {"url": "https://example.org/b", "score": 0.96},
        ]})

    result = run(handler)
    assert result == [
        SearchCandidate(url="https://example.org/a", title="First",
                        snippet="Excerpt", relevance_score=0.12),
        SearchCandidate(url="https://example.org/b", relevance_score=0.96),
    ]
    assert "trust" not in result[0].model_dump()
    assert len(calls) == 1
    resolver.assert_awaited_once_with(API)
    assert KEY not in caplog.text


@pytest.mark.parametrize("target", ["", "opaque"])
def test_seeded_never_contacts_tavily(target, resolver):
    body = FindRequest(contract="agent-search/1", query="secret", role=None,
                       freshness=None, source={"search_url": target})
    assert isinstance(service.discovery.public, tavily.TavilyProvider)
    assert asyncio.run(service.find(body)) == unsupported()
    assert run(lambda req: pytest.fail("Unexpected network"), source=target) == unsupported()
    resolver.assert_not_awaited()


def test_absent_key(monkeypatch, resolver):
    monkeypatch.delenv("TAVILY_API_KEY")
    assert run(lambda req: pytest.fail("Unexpected network")) == unsupported()
    resolver.assert_not_awaited()


def test_denied_dns(resolver):
    resolver.side_effect = Blocked()
    assert run(lambda req: pytest.fail("Unexpected network")).error.code == "blocked"


@pytest.mark.parametrize("status,code", [
    (302, "blocked"), (401, "blocked"), (403, "blocked"),
    (429, "internal"), (503, "internal"),
])
def test_status(status, code, caplog):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(status, text=KEY, headers={"Location": "https://example.org/"})

    result = run(handler)
    assert len(calls) == 1
    assert result.error.code == code
    assert KEY not in result.model_dump_json() + caplog.text


@pytest.mark.parametrize("failure", [httpx.ReadTimeout, httpx.ConnectError])
def test_transport_failure(failure, caplog):
    def handler(request):
        raise failure(KEY)

    result = run(handler)
    assert result.error.code == "internal"
    assert KEY not in caplog.text + result.model_dump_json()
    assert ("timed out" in result.error.message) == (failure == httpx.ReadTimeout)


def test_deadline_covers_dns(resolver):
    async def slow(url):
        await asyncio.sleep(2)

    resolver.side_effect = slow
    token = deadline.current.set(deadline.Deadline(time.monotonic() + 0.05))
    try:
        result = run(lambda req: pytest.fail("Unexpected network"))
        assert result.error.code == "internal"
        assert "timed out" in result.error.message
    finally:
        deadline.current.reset(token)


@pytest.mark.parametrize("body", [
    b"not-json", b"{}", b'{"results":{}}', b'{"results":[null,{}]}',
    b" " * (tavily._MAX_BYTES + 1) + b'{"results":[]}',
], ids=["invalid-json", "missing", "wrong-type", "bad-items", "oversize"])
def test_malformed_or_oversized(body):
    result = run(lambda req: httpx.Response(200, content=body))
    assert isinstance(result, ErrorReply) and result.error.code == "internal"


@pytest.mark.parametrize("count", [0, 21])
def test_count(count):
    rows = [{"url": f"https://example.org/{i}"} for i in range(count)]
    result = run(lambda req: httpx.Response(200, json={"results": rows}))
    assert [item.url for item in result] == [row["url"] for row in rows[:20]]


def test_service_uses_configured_provider_without_account(monkeypatch):
    calls = []

    def handler(req):
        calls.append(req)
        assert json.loads(req.content)["query"] == "public query"
        assert b"private-marker" not in req.content
        assert "private-marker" not in str(req.headers.raw)
        return httpx.Response(200, json={"results": []})

    monkeypatch.setattr(service.discovery.public, "_transport", httpx.MockTransport(handler))
    request = FindRequest(
        contract="agent-search/1", query="public query", role=None, freshness=None,
        account=dict.fromkeys(["username", "password", "cookie", "login_url"], "private-marker"),
    )
    assert asyncio.run(service.find(request)).model_dump() == {"results": []}
    assert len(calls) == 1


def test_nonempty_tavily_to_find(monkeypatch):
    rows = [
        {"url": "https://example.org/old", "title": "Archive", "score": 0.6},
        {"url": "https://example.org/new", "title": "Update", "score": 0.8,
         "published_date": "2025-06-01", "content": "Indigo report"},
    ]
    transport = httpx.MockTransport(lambda req: httpx.Response(200, json={"results": rows}))
    monkeypatch.setattr(service.discovery.public, "_transport", transport)
    request = FindRequest(contract="agent-search/1", query="indigo", role=None, freshness=None)
    reply = asyncio.run(service.find(request))
    assert [row.title for row in reply.results] == ["Update", "Archive"]
    assert [row.date for row in reply.results] == ["2025-06-01", None]
    assert [row.trust for row in reply.results] == [0.5, 0.5]
    assert "relevance_score" not in reply.model_dump_json()
