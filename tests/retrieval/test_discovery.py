import asyncio
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from app.contracts import Error, ErrorReply, FindReply, FindRequest, unsupported
from app.retrieval import service
from app.retrieval.discovery import Discovery, SearchCandidate, SearchProvider


def request(query="indigo", **kwargs):
    return FindRequest(
        contract="agent-search/1", query=query, role=None, freshness=None, **kwargs
    )


@pytest.mark.parametrize("target", [None, "", "opaque value", "untouched?x=%20&y=1"])
def test_selection_and_privacy(target):
    public = AsyncMock(spec=SearchProvider)
    benchmark = AsyncMock(spec=SearchProvider)
    selected, other = (public, benchmark) if target is None else (benchmark, public)
    selected.search.return_value = []
    fields = {} if target is None else {"source": {"search_url": target}}
    account = dict.fromkeys(("username", "password", "login_url", "cookie"), "private")
    body = request("  ಸಾರ  ", account=account, **fields)
    assert asyncio.run(Discovery(public, benchmark).discover(body)) == []
    selected.search.assert_awaited_once_with("  ಸಾರ  ", search_url=target)
    other.search.assert_not_awaited()


@pytest.mark.parametrize("benchmark", [True, False])
def test_missing_provider_never_falls_back(benchmark, monkeypatch):
    other = AsyncMock(spec=SearchProvider)
    discovery = Discovery(public=other) if benchmark else Discovery(benchmark=other)
    monkeypatch.setattr(service, "discovery", discovery)
    body = request(source={"search_url": "opaque"}) if benchmark else request()
    assert asyncio.run(service.find(body)) == unsupported()
    other.search.assert_not_awaited()


@pytest.fixture
def fixture_provider(fictional_search) -> SearchProvider:
    class FixtureProvider:
        async def search(self, query, *, search_url):
            return [SearchCandidate(url=url) for url in fictional_search(query)]

    return FixtureProvider()


def test_fixture_discovery(fixture_provider, fictional_search, corpus, monkeypatch):
    discovery = Discovery(public=fixture_provider)
    monkeypatch.setattr(service, "discovery", discovery)
    candidates = asyncio.run(discovery.discover(request("h1")))
    assert [item.url for item in candidates] == list(corpus)
    assert asyncio.run(service.find(request("missing"))) == FindReply(results=[])
    reply = asyncio.run(service.find(request()))
    assert [row.url for row in reply.results] == fictional_search("indigo")


def test_provider_error(monkeypatch):
    provider = AsyncMock(spec=SearchProvider)
    error = ErrorReply(error=Error(code="blocked", message="Destination blocked"))
    provider.search.return_value = error
    monkeypatch.setattr(service, "discovery", Discovery(benchmark=provider))
    assert asyncio.run(service.find(request(source={"search_url": "opaque"}))) == error


@pytest.mark.parametrize("fields", [
    {"url": "file:///private"},
    {"url": "https://example.org", "date": "2025-02-29"},
    {"url": "https://example.org", "trust": 1},
])
def test_candidate_validation(fields):
    with pytest.raises(ValidationError):
        SearchCandidate(**fields)

@pytest.mark.parametrize("target", [None, "opaque benchmark source"])
def test_fixture_by_source(target, fixture_provider, corpus):
    if target is None:
        discovery = Discovery(public=fixture_provider)
        body = request("KITE")
    else:
        discovery = Discovery(benchmark=fixture_provider)
        body = request("KITE", source={"search_url": target})

    expected, = [url for url, document in corpus.items() if "Skyfold" in document]
    assert asyncio.run(discovery.discover(body)) == [SearchCandidate(url=expected)]


def test_concurrent_sources_keep_metadata_and_order(corpus):
    first, second = corpus
    items = [
        SearchCandidate(url=second, title="Skyfold", snippet="Paper kite workshop."),
        SearchCandidate(url=first, title="Moonloom", date="2024-02-29"),
    ]
    public = AsyncMock(spec=SearchProvider)
    benchmark = AsyncMock(spec=SearchProvider)
    public.search.return_value = items
    benchmark.search.return_value = items[::-1]
    discovery = Discovery(public=public, benchmark=benchmark)

    async def run_both():
        return await asyncio.gather(
            discovery.discover(request("same")),
            discovery.discover(request("same", source={"search_url": "opaque"})),
        )

    assert asyncio.run(run_both()) == [items, items[::-1]]
