import asyncio
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from app.contracts import FindRequest
from app.retrieval import service
from app.retrieval.discovery import Discovery, SearchCandidate, SearchProvider
from app.retrieval.ranking import RankingConfig, rank


def make_request(query, role, **kwargs):
    return FindRequest(contract="agent-search/1", query=query, role=role,
                       freshness=None, **kwargs)


@pytest.mark.parametrize("seeded", [False, True])
@pytest.mark.parametrize("role,suffix", [
    (None, ""), ("  ", ""), ("  Field\n  Engineer  ", " Field Engineer"),
])
def test_discovery_keeps_query_and_source(seeded, role, suffix):
    provider = AsyncMock(spec=SearchProvider)
    provider.search.return_value = []
    source = {"search_url": "opaque?keep=%20"} if seeded else None
    body = make_request("  ಸಾರ  ", role, **({"source": source} if seeded else {}))
    before = body.model_dump_json()
    discovery = Discovery(benchmark=provider) if seeded else Discovery(public=provider)
    assert asyncio.run(discovery.discover(body)) == []
    provider.search.assert_awaited_once_with(
        "  ಸಾರ  " + suffix, search_url=source["search_url"] if seeded else None
    )
    assert body.model_dump_json() == before


@pytest.mark.parametrize("query,role_a,role_b,title_a,snippet_b", [
    ("orchard irrigation", "grower", "technician",
     "Grower guide to irrigation schedules", "Technician guide to servicing pumps"),
    ("museum lighting", "curator", "electrician",
     "Curator checklist for fragile exhibits", "Wiring specifications for an electrician"),
    ("release plan", "software developer", "product manager",
     "Software developer deployment steps", "Product manager checklist for launch"),
])
def test_role_changes_first_result_with_identical_candidates(
    monkeypatch, query, role_a, role_b, title_a, snippet_b
):
    items = [
        SearchCandidate(url="https://a.example/guide", title=title_a, relevance_score=0.82),
        SearchCandidate(url="https://b.example/guide", title=query, snippet=snippet_b,
                        relevance_score=0.78),
    ]
    provider = AsyncMock(spec=SearchProvider)
    provider.search.return_value = items
    monkeypatch.setattr(service, "discovery", Discovery(public=provider))
    monkeypatch.delenv("SAARAM_RANKING_JSON", raising=False)
    for role, expected in [(None, 0), (role_a, 0), (role_b, 1)]:
        body = make_request(query, role)
        reply = asyncio.run(service.find(body))
        assert reply.results[0].url == items[expected].url
        assert all(row.trust == 0.5 for row in reply.results)
        assert all(len(row.why) <= 300 for row in reply.results)
        assert ("Role coverage" in reply.results[0].why) == bool(role)
        provider.search.assert_awaited_with(query if role is None else f"{query} {role}",
                                            search_url=None)
    assert provider.search.await_count == 3
    assert [item.relevance_score for item in items] == [0.82, 0.78]


def test_null_role_preserves_exact_baseline(corpus):
    first, second = corpus
    items = [SearchCandidate(url=first, title="Indigo thread", relevance_score=0.7),
             SearchCandidate(url=second, title="Dyer guide", relevance_score=0.65)]
    reply = rank(make_request("indigo", None), items,
                 config=RankingConfig(role_title_weight=1, role_snippet_weight=1))
    assert reply.model_dump() == {"results": [
        dict(url=first, title="Indigo thread", date=None, trust=0.5,
             why="Provider relevance 0.700. Title or snippet matches 1/1 query terms. "
                 "Unrated host, neutral trust. Date unknown."),
        dict(url=second, title="Dyer guide", date=None, trust=0.5,
             why="Provider relevance 0.650. Unrated host, neutral trust. Date unknown."),
    ]}


def test_weights_and_unique_terms(monkeypatch, corpus):
    first, second = corpus
    items = [SearchCandidate(url=first, title="Pilot pilot pilot", relevance_score=0.81),
             SearchCandidate(url=second, snippet="Test-pilot", relevance_score=0.80)]
    body = make_request("safety", "test PILOT pilot")
    for title, snippet, winner in [(0.3, 0, first), (0, 0.2, second), (0, 0, first)]:
        monkeypatch.setenv("SAARAM_RANKING_JSON",
                           f'{{"role_title_weight":{title},"role_snippet_weight":{snippet}}}')
        reply = rank(body, items, config=RankingConfig.from_env())
        assert reply.results[0].url == winner
        if title:
            assert "50% in title" in reply.results[0].why
        if snippet:
            assert "100% in snippet" in reply.results[0].why
    with pytest.raises(ValidationError):
        RankingConfig(role_title_weight=-0.1)


def test_role_without_scores_and_unicode(corpus):
    first, second = corpus
    items = [SearchCandidate(url=first, title="Workshop"),
             SearchCandidate(url=second, snippet="ಶಿಕ್ಷಕ")]
    for role, expected in [(None, first), ("ಶಿಕ್ಷಕ", second), ("ಶಿಕ್ಷಕಿ", first)]:
        reply = rank(make_request("classes", role), items, config=RankingConfig())
        assert reply.results[0].url == expected


def test_role_does_not_change_freshness_or_match_url():
    items = [SearchCandidate(url="https://example.org/current", date="2005-01-01",
                             relevance_score=0.8),
             SearchCandidate(url="https://example.org/b", relevance_score=0.81)]
    reply = rank(make_request("manual", "current reviewer"), items, config=RankingConfig())
    assert reply.results[0].url == items[1].url
    assert all("age window" not in row.why and "Role coverage" not in row.why
               for row in reply.results)


def test_unmatched_role_keeps_ordinal_baseline():
    items = [SearchCandidate(url="https://example.org/first"),
             SearchCandidate(url="https://college.edu/second")]
    baseline = rank(make_request("course", None), items, config=RankingConfig())
    assert rank(make_request("course", "designer"), items, config=RankingConfig()) == baseline


@pytest.mark.parametrize("role,winner", [
    ("budget owner", 0), ("security architect", 1), ("privacy officer", 2),
])
def test_indirect_evidence_in_titles_and_snippets(role, winner):
    rows = [
        ("Harbor entry fees", "Membership dues are charged per visitor each month."),
        ("Harbor access controls", "All visitors must authenticate with a badge."),
        ("Harbor retention policy", "Visitor records are deleted on request with consent."),
    ]
    items = [SearchCandidate(url=f"https://example.org/{i}", title=t, snippet=s,
                             relevance_score=.81 - .01 * i) for i, (t, s) in enumerate(rows)]
    reply = rank(make_request("Harbor admission", role), items, config=RankingConfig())
    assert reply.results[0].url == items[winner].url
    assert all(item.trust == .5 for item in reply.results)


@pytest.mark.parametrize("role,hints", [
    ("finance team", {"pricing", "billing"}),
    ("security architect", {"access", "controls", "encryption"}),
    ("I need to check uptime and recovery", {"uptime", "recovery"}),
    ("Evaluate charges per user", {"pricing", "billing"}),
])
def test_intent_hints_are_bounded_and_do_not_multiply_searches(role, hints):
    body = make_request("Zephyr workspace launch review", role)
    provider = AsyncMock(spec=SearchProvider)
    provider.search.return_value = []
    asyncio.run(Discovery(public=provider).discover(body))
    provider.search.assert_awaited_once()
    sent, = provider.search.await_args.args
    assert sent.startswith("Zephyr workspace ")
    assert hints <= set(sent.split())
    assert len(sent.split()) <= 6
    assert body.query == "Zephyr workspace launch review"


def test_repetition_does_not_create_new_evidence():
    from app.retrieval.roles import intent_for

    intent = intent_for("budget owner")
    assert intent.evidence("fees " * 500) == intent.evidence("fees")
    assert intent.evidence("fees per month") > intent.evidence("fees")
    assert intent.evidence("budget owner") == 0
