"""The public path end to end: search, read the candidates, list only what holds up."""
import json

import pytest

from app.context import account
from app.retrieval import service, wikipedia
from app.retrieval.discovery import SearchCandidate
from app.retrieval.verify import Found
from app.contracts import Result
from tests.context.conftest import served, web
from tests.context.test_context import call

PAGE = "<title>{0}</title><h1>{0}</h1><p>{1}</p>" + "<p>More about this and that, at some length.</p>" * 9


@pytest.fixture
def results(web, monkeypatch):
    listed = []

    async def search(query, *, search_url):
        return listed

    monkeypatch.setattr(service.discovery.public, "search", search)
    return listed


def find(query="when was the loom shuttle patented", **extra):
    return call(("/find", dict(query=query, role=None, freshness=None) | extra))[0]["results"]


def add(web, results, url, page, score):
    web[url] = page
    results.append(SearchCandidate(url=url, title="Loom", relevance_score=score))


def test_blocked_pages_go_and_answers_come_first(web, results):
    add(web, results, "https://locked.example/a", served(status=403), .95)
    add(web, results, "https://vague.example/a", PAGE.format("Loom", "Looms are wide."), .9)
    add(web, results, "https://good.example/a",
        PAGE.format("Loom shuttle", "The loom shuttle was patented in 1733."), .7)
    reply = find()
    assert [r["url"] for r in reply] == ["https://good.example/a", "https://vague.example/a"]
    assert len(json.dumps(reply)) < 600


def test_only_locked_pages_are_still_listed(web, results):
    add(web, results, "https://locked.example/a", served(status=403), .95)
    assert len(find()) == 1


def test_wikipedia_is_added_and_optional(web, results):
    base = "https://en.wikipedia.org/wiki/Flying_shuttle"
    web[base] = PAGE.format("Flying shuttle", "The loom shuttle was patented in 1733 by John Kay.")
    words = "loom shuttle patented"
    for text in (words, words.replace(" ", " OR ")):
        url = wikipedia.API + wikipedia.urlencode({"action": "query", "list": "search", "format": "json",
                                                   "srlimit": 4, "srsearch": text})
        web[url] = served(json.dumps({"query": {"search": [{"title": "Flying shuttle"}]}}).encode(), "application/json")
    assert [r["url"] for r in find()] == [base]
    web[url] = served(b"not json", "application/json")
    assert find() == []


@pytest.mark.parametrize("url,query,official", [
    ("https://developers.cloudflare.com/x", "Cloudflare Workers paid plan", True),
    ("https://www.djangoproject.com/x", "Django latest LTS", True),
    ("https://go.dev/x", "newest Go release", True),
    ("https://golang.example.app/x", "newest Go release", False),
    ("https://www.nps.gov/x", "statue", True),
    ("https://cloudflare-deals.example.com/x", "Cloudflare", False),
])
def test_official_hosts(url, query, official):
    item = Found(Result(url=url, title="t", date=None, trust=.5, why="w"), .5)
    assert item.official(query) == official


def test_huge_pages_are_listed_without_being_judged(web, results, monkeypatch):
    monkeypatch.setattr("app.retrieval.verify.HUGE", 10)
    monkeypatch.setattr("app.retrieval.verify.judge", lambda *a: pytest.fail("Judged a huge page"))
    add(web, results, "https://good.example/a", PAGE.format("Loom", "Looms are wide."), .7)
    assert len(find()) == 1


def test_real_test_beats_paid_list(web, results):
    add(web, results, "https://list.example/a", PAGE.format(
        "The best loom for a small shop", "The best loom for a small shop, each based on a real test. We may earn a commission."), .9)
    add(web, results, "https://weaver.example/a", PAGE.format(
        "Five looms", "I ran five looms in a small shop for a month and counted every broken thread."), .6)
    assert find("best loom for a small shop, based on a real test")[0]["url"] == "https://weaver.example/a"


def test_ruling_beats_pages_about_it(web, results):
    name = "Loom v. Yarn, 536 F.3d 853"
    add(web, results, "https://blog.example/case", PAGE.format(name, "The court held that weaving is protected speech."), .95)
    add(web, results, "https://court.example/case", f"<title>{name}</title><p>{name}</p><p>JUDGE SILK delivered the opinion of the Court.</p>"
        + "<p>The parties dispute the facts of the case at length.</p>" * 160 + "<p>We hold that weaving is protected speech.</p>", .6)
    reply = find(name + " (8th Cir. 2008) weaving is protected speech")
    assert reply[0]["url"] == "https://court.example/case"
