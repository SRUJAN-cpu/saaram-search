"""Offline policy versions. Dates, documents and domains are fictional."""
import pytest

from app.context.slicing import parse_html
from tests.context.test_context import inspect, open_
from tests.retrieval.test_verify import add, find, results, web


def policy(text, metadata=""):
    return metadata + f"<h1>Harbor permit rules</h1><p>{text}</p>"


@pytest.mark.parametrize("query,expected", [
    ("Harbor permit rules as of 2023-12-31", "original"),
    ("Harbor permit rules AS OF January 1, 2024", "amended"),
    ("Harbor permit rules as-of 1 June 2024", "temporary"),
    ("Harbor permit rules as of 2024-07-01", "amended"),
    ("current Harbor permit rules", "amended"),
    ("Harbor permit rules as of 2099-01-01", "future"),
])
def test_applicability_over_provider_order(web, results, query, expected):
    for name, body, relevance in [
        ("future", "Published 2024-01-01. Effective 2099-01-01. Limit 90.", .99),
        ("original", "Effective 2019-01-01. Superseded by version 2 on 2024-01-01. Limit 12.", .94),
        ("temporary", "Effective 2024-06-01. Repealed on 2024-07-01. Limit 5.", .86),
        ("amended", "Amended 2023-11-15. Effective 2024-01-01. Suspended from 2024-06-01 until 2024-07-01. Limit 20.", .63),
    ]:
        add(web, results, "https://port.example/" + name, policy(body), relevance)
    first = find(query)[0]
    assert first["url"].endswith("/" + expected)
    assert first["date"] == ("2024-01-01" if expected == "future" else None)


def test_publication_and_update_are_separate_from_effect(web, results):
    html = policy("Effective 2020-06-01. Limit 24.",
                  '<meta property="article:published_time" content="2020-01-01">'
                  '<meta property="article:modified_time" content="2026-05-02">')
    doc = parse_html(html)
    assert doc.published == "2020-01-01"
    assert doc.modified == doc.date == "2026-05-02"
    add(web, results, "https://port.example/earlier", html, .65)
    add(web, results, "https://port.example/later", policy("Published 2025-01-01. Limit 12."), .99)
    first = find("Harbor permit rules as of 2021-01-01")[0]
    assert first["url"].endswith("/earlier") and first["date"] == "2026-05-02"


def test_latest_applicable_amendment_and_future_section(web):
    url = "https://port.example/versions"
    web[url] = "<h1>Handbook</h1>" + "".join(
        f"<h2>Harbor permit rules {name}</h2><p>{text}</p>" for name, text in [
            ("original", "Effective 2020-01-01. Limit 12."),
            ("revised", "Amendment effective 2022-02-02. Limit 24."),
            ("proposed", "Amended 2023-04-04. Effective 2099-01-01. Limit 36."),
        ])
    for day, limit in [("2021-01-01", 12), ("2023-05-01", 24), ("2099-01-01", 36)]:
        first = inspect(url, query=f"Harbor permit rules as of {day}")["outline"][0]
        opened = open_(first["slice_id"], url)
        assert f"Limit {limit}." in opened["content"]
        assert opened["date"] is None


def test_pinned_version_beats_newer_edition(web, results):
    for version, score in [("2.10", .99), ("2.1", .58)]:
        add(web, results, "https://port.example/" + version,
            f"<h1>Harbor version {version}</h1><p>Harbor permit renewal rules for this edition.</p>", score)
    assert find("Harbor version 2.1 permit renewal")[0]["url"].endswith("/2.1")


def test_incomplete_or_invalid_dates_are_not_invented():
    from app.context.temporal import cutoff, timing

    for query in ("as of 2023-02-29", "as of June 2022", "as of 03/04/2021"):
        assert cutoff(query) is None
    assert not timing("Amended 2024-01-01. Effective 2024-02-31.", "2024-01-02").start
    assert not timing("Not suspended on 2023-01-01.", "2024-01-01").excluded


def test_intervals_and_reinstatement():
    from app.context.temporal import timing

    text = "Effective 2020-01-01. Suspended 2021-01-01. Reinstated on 2022-01-01."
    assert timing(text, "2021-01-01").excluded
    assert not timing(text, "2022-01-01").excluded
    assert not timing("Valid through 2024-02-29", "2024-02-29").excluded
    assert timing("Valid through 2024-02-29", "2024-03-01").excluded


@pytest.mark.parametrize("notice", [
    "This policy is superseded by the updated edition.",
    "This policy is currently suspended.",
])
def test_undated_status_beats_old_start_for_current_request_only(web, results, notice):
    add(web, results, "https://port.example/old", policy("Effective 2020-01-01. " + notice), .99)
    add(web, results, "https://port.example/live", policy("Harbor permit rules apply at the dock."), .63)
    assert find("current Harbor permit rules")[0]["url"].endswith("/live")
    assert find("Harbor permit rules as of 2020-04-01")[0]["url"].endswith("/old")


def test_announced_replacement_does_not_invalidate_current_edition(web, results):
    add(web, results, "https://port.example/live",
        policy("Effective 2020-01-01. Superseded by version 3 on 2099-01-01."), .62)
    add(web, results, "https://port.example/new", policy("Effective 2099-01-01."), .99)
    assert find("current Harbor permit rules")[0]["url"].endswith("/live")
