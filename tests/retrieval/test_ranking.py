import asyncio
import json
from datetime import date
from unittest.mock import AsyncMock

import httpx
import pytest

from app.api.routes import app
from app.contracts import FindReply, FindRequest
from app.retrieval import service
from app.retrieval.discovery import Discovery, SearchCandidate
from app.retrieval.ranking import RankingConfig, rank
from app.retrieval.tavily import _candidates


def request(query="indigo", days=None):
    return FindRequest(
        contract="agent-search/1", query=query, role=None,
        freshness={"max_age_days": days} if days else None,
    )


def ranked(items, query="indigo", days=None, **settings):
    return rank(request(query, days), items, config=RankingConfig(**settings),
                today=date(2026, 6, 10)).results


def test_fixture_find_http(fictional_search, corpus, monkeypatch):
    provider = AsyncMock()
    url, = fictional_search("indigo")
    provider.search.return_value = [
        SearchCandidate(url=url, title="Moonloom", snippet=corpus[url], relevance_score=0.9),
        SearchCandidate(url=url + "#intro", relevance_score=0.2),
    ]
    monkeypatch.setattr(service, "discovery", Discovery(public=provider))
    monkeypatch.setenv("SAARAM_RANKING_JSON", '{"authority_by_host":{"127.0.0.1":0.75}}')

    async def post():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url="http://127.0.0.1") as client:
            return await client.post("/find", json=request().model_dump())

    response = asyncio.run(post())
    assert response.status_code == 200
    assert set(response.json()) == {"results"}
    row, = response.json()["results"]
    assert set(row) == {"url", "title", "date", "trust", "why"}
    assert (row["url"], row["title"], row["date"]) == (url, "Moonloom", None)
    assert row["trust"] == 0.75
    assert "0.900" in row["why"] and "Configured host" in row["why"]
    assert "1/1 query terms" in row["why"]
    assert len(row["why"]) <= 300
    provider.search.assert_awaited_once_with("indigo", search_url=None)


def test_url_identity_and_best_duplicate():
    urls = [
        "https://EXAMPLE.org:443/a?id=3&utm_source=x#note",
        "https://example.org/a?id=3",
        "https://example.org/a?id=4",
        "https://example.org/A?id=3",
        "https://example.org/a?id=3#/history",
    ]
    items = [SearchCandidate(url=url, relevance_score=score)
             for url, score in zip(urls, [0.1, 0.9, 0.8, 0.7, 0.6])]
    assert [row.url for row in ranked(items)] == urls[1:]
    assert items[0].relevance_score == 0.1


def test_mirrors_need_strong_evidence(corpus):
    first, second = corpus
    text = "Indigo workshop material list. " * 4
    main = SearchCandidate(url=first, title="Report", snippet=text)
    mirror = SearchCandidate(url=second, title="REPORT", snippet=text.upper())
    assert len(ranked([main, mirror])) == 1
    for change in ({"date": "2025-02-01"}, {"snippet": "other"}, {"title": "Edition 2"}):
        assert len(ranked([main, mirror.model_copy(update=change)])) == 2


def test_authority_is_separate_from_relevance():
    items = [
        SearchCandidate(url="https://agency.gov.example/a", relevance_score=0.8),
        SearchCandidate(url="https://agency.gov/b", relevance_score=0.79),
        SearchCandidate(url="https://blog.example/c", relevance_score=0.1),
    ]
    assert all(result.trust == .5 for result in ranked(items))
    results = ranked(items, authority_by_host={"agency.gov": .65})
    assert results[0].url == items[1].url
    assert results[1].trust == results[2].trust == 0.5
    assert results[0].trust == 0.65
    assert ranked(items, authority_by_host={"agency.gov": .65}, authority_weight=0)[0].url == items[0].url
    assert ranked(items, authority_by_host={"agency.gov": 0.2})[0].url == items[0].url


@pytest.fixture
def editions(corpus):
    old, new = corpus
    return [SearchCandidate(url=old, date="2010-05-01", relevance_score=0.9),
            SearchCandidate(url=new, date="2026-06-03", relevance_score=0.85)]


@pytest.mark.parametrize("query", [
    "1990s regulations", "2010 regulations", "historical regulations", "archived report", "original edition",
    "as of May 2010", "version 3.5", "history of indigo",
])
def test_historical_request_disables_age_adjustments(editions, query):
    rows = ranked(editions, query, days=7)
    assert rows[0].date == "2010-05-01"
    assert all("age window" not in row.why for row in rows)
    assert rows[0].trust == rows[1].trust


def test_window_and_weights(editions):
    assert ranked(editions)[0].date == "2010-05-01"
    assert ranked(editions, "past 7 days", days=7)[0].date == "2026-06-03"
    assert ranked(editions, days=7)[0].date == "2026-06-03"
    assert ranked(editions, "latest regulations")[0].date == "2026-06-03"
    assert ranked(editions, "latest regulations", recent_days=6)[0].date == "2010-05-01"
    assert ranked(editions, days=7, freshness_weight=0)[0].date == "2010-05-01"


def test_unknown_and_future_are_neutral(editions):
    items = [SearchCandidate(url="https://example.org/2010-05-01", title="2023-08-10",
                             snippet="2022-05-01", relevance_score=0.85),
             SearchCandidate(url="https://example.org/f", date="2030-01-01", relevance_score=0.85)]
    results = ranked(items + editions, days=7)
    assert [r.date for r in results] == ["2026-06-03", None, "2030-01-01", "2010-05-01"]


@pytest.mark.parametrize("reported,expected", [
    ("2020-02-29", "2020-02-29"), ("2024-01-02T10:00:00Z", "2024-01-02"),
    ("Mon, 06 May 2024 14:00:00 GMT", "2024-05-06"),
    ("2023-02-29", None), ("yesterday", None), ("2020", None), (None, None),
])
def test_only_complete_reported_dates(reported, expected):
    payload = {"results": [{"url": "https://example.org/2025", "published_date": reported}]}
    item, = _candidates(bytearray(json.dumps(payload), "utf-8"))
    assert item.date == expected


def test_top_ten_and_utf8_cap(corpus):
    base = next(iter(corpus))
    items = [SearchCandidate(url=base + "/" + str(i), title="ಸಾರ" * 500,
                             relevance_score=0.8) for i in range(15)]
    oversized = SearchCandidate(url=base + "/" + "ಕ" * 23000, relevance_score=1)
    reply = FindReply(results=ranked([oversized, *items]))
    assert [row.url for row in reply.results] == [item.url for item in items[:10]]
    assert len(reply.model_dump_json().encode()) <= 65536
