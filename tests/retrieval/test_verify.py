"""The public path end to end: search, read the candidates, list only what holds up."""
import json

import pytest

from app.context import account
from app.retrieval import service, wikipedia
from app.retrieval.discovery import SearchCandidate
from app.retrieval.authority import named_site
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
    assert [r["url"] for r in reply] == ["https://good.example/a"]
    assert len(json.dumps(reply)) < 600


def test_only_locked_pages_are_still_listed(web, results):
    add(web, results, "https://locked.example/a", served(status=403), .95)
    assert len(find()) == 1


def test_wikipedia_is_added_and_optional(web, results):
    base = "https://en.wikipedia.org/wiki/Flying_shuttle"
    web[base] = PAGE.format("Flying shuttle", "The loom shuttle was patented in 1733 by John Kay.")
    url = wikipedia.API + wikipedia.urlencode({"action": "query", "list": "search", "format": "json",
                                               "srlimit": 4, "srsearch": "loom shuttle patented"})
    web[url] = served(json.dumps({"query": {"search": [{"title": "Flying shuttle"}]}}).encode(), "application/json")
    assert [r["url"] for r in find()] == [base]
    web[url] = served(b"not json", "application/json")
    assert find() == []


@pytest.mark.parametrize("url,query,official", [
    ("https://developers.cloudflare.com/x", "Cloudflare Workers paid plan", True),
    ("https://www.djangoproject.com/x", "Django latest LTS", True),
    ("https://go.dev/x", "newest Go release", True),
    ("https://golang.example.app/x", "newest Go release", False),
    ("https://www.nps.gov/x", "statue", False),
    ("https://cloudflare-deals.example.com/x", "Cloudflare", False),
])
def test_publisher_name_matches_host(url, query, official):
    assert named_site(url, query) == official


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


def test_a_described_person_is_looked_up(web, results, monkeypatch):
    from app.retrieval import wikipedia

    async def titles(search):
        return ["Loom Tower", "Ada Weaver"] if search.startswith("Ada Weaver") else []

    monkeypatch.setattr(wikipedia, "titles", titles)
    web["https://en.wikipedia.org/wiki/Ada_Weaver"] = PAGE.format(
        "Ada Weaver", "Ada Weaver (3 May 1801 – 9 June 1870) was an engineer. She was born in 1801 in Leeds and "
        "built the Loom Tower, which is named for her. " + "She also wrote about bridges and looms. " * 8)
    add(web, results, "https://towers.example/a", PAGE.format(
        "Loom Tower", "The Loom Tower is named after the engineer Ada Weaver. " + "It is tall and made of iron. " * 12), .8)
    reply = find("birth year of the engineer the Loom Tower is named for")
    assert reply[0]["url"] == "https://en.wikipedia.org/wiki/Ada_Weaver"


def test_a_guessed_page_that_cannot_be_read_is_not_listed(web, results, monkeypatch):
    from app.retrieval import wikipedia

    async def titles(search):
        return ["Ada Weaver"]

    monkeypatch.setattr(wikipedia, "titles", titles)
    web["https://en.wikipedia.org/wiki/Ada_Weaver"] = served(status=404)
    add(web, results, "https://towers.example/a", PAGE.format(
        "Loom Tower", "The Loom Tower is named after the engineer Ada Weaver. " + "It is tall and made of iron. " * 12), .8)
    assert [r["url"] for r in find("birth year of the engineer the Loom Tower is named for")] == ["https://towers.example/a"]
def test_distinct_evidence_survives_candidate_and_result_cutoffs(web, results):
    for i in range(12):
        add(web, results, f"https://loom.example/rates/{i}", PAGE.format(
            "Loom rental prices", f"Loom rental prices are 20 per day at location {i}."), .96 - i / 100)
    url = "https://returns.example/rules"
    web[url] = PAGE.format("Deposit refunds", "Deposit refunds are processed after seven days.")
    results.append(SearchCandidate(url=url, title="Deposit refunds", relevance_score=.49))
    reply = find("Loom rental prices and deposit refunds")
    assert url in [item["url"] for item in reply[:2]]
    assert len(reply) <= 3
    assert len([u for u, _ in web["seen"] if "wikipedia" not in u]) <= 10


def test_comparison_prefers_evidence_over_repeated_mentions(web, results):
    for i in range(3):
        add(web, results, f"https://guide.example/{i}", PAGE.format(
            "Saffron pricing", f"Saffron pricing for monthly visitors in region {i} varies."), .93)
    url = "https://indigo.example/prices"
    add(web, results, url, PAGE.format("Pricing", "Indigo costs fifteen credits monthly."), .44)
    assert url in [r["url"] for r in find("Compare Saffron and Indigo pricing")[:2]]


def test_verified_page_date_breaks_tie_without_making_up_dates(web, results):
    from datetime import datetime, timezone
    today = datetime.now(timezone.utc).date().isoformat()
    for label, day, score in [("old", "2017-02-03", .94), ("new", today, .83)]:
        add(web, results, f"https://plant.example/{label}",
            f'<meta property="article:modified_time" content="{day}">' +
            PAGE.format("Cotton water limits", f"Cotton water limits at the {label} site apply daily."), score)
    reply = find("cotton water limits", freshness={"max_age_days": 30})
    assert reply[0]["url"].endswith("/new")
    assert reply[0]["date"] == today
    assert find("2017 cotton water limits", freshness={"max_age_days": 30})[0]["url"].endswith("/old")


def test_role_survives_verification_on_identical_topic(web, results):
    for label, words, score in [("a", "Designer", .9), ("b", "Operator", .78)]:
        url = f"https://press.example/{label}"
        web[url] = PAGE.format("Press setup", f"The press setup handbook covers weekly checks at line {label}.")
        results.append(SearchCandidate(url=url, title="Press setup", snippet=words,
                                       relevance_score=score))
    assert find("press setup", role="Designer")[0]["url"].endswith("/a")
    assert find("press setup", role="Operator")[0]["url"].endswith("/b")


def test_claim_supported_in_body_beats_keyword_title(web, results):
    query = "cotton shuttle maintenance interval"
    url = "https://example.org/teaser"
    web[url] = PAGE.format("Storefront", "Browse our collection of aprons and hats.")
    results.append(SearchCandidate(url=url, title=query, snippet=query, relevance_score=.99))
    add(web, results, "https://manual.example/schedule",
        "<h1>Service manual</h1><p>Cotton shuttle maintenance interval is six weeks.</p>", .65)
    reply = find(query)
    assert reply[0]["url"].endswith("/schedule")
    assert "teaser" not in str(reply)


def test_explicit_archive_can_be_the_correct_citation(web, results):
    old = "https://example.org/legacy"
    add(web, results, old, PAGE.format("2016 permit schedule",
        "Archived 2016 permit schedule. This policy was superseded by the new rules."), .87)
    add(web, results, "https://example.org/current",
        PAGE.format("Permit schedule", "See the archived 2016 permit schedule for former rates."), .68)
    assert find("archived 2016 permit schedule")[0]["url"] == old


def test_department_in_longer_role_changes_the_selected_source(web, results):
    for topic in ("pricing cost", "security model isolation"):
        url = "https://example.org/" + topic.split()[0]
        web[url] = PAGE.format("Cloth service", f"Cloth service {topic} for the hosted service.")
        results.append(SearchCandidate(url=url, title=topic, relevance_score=.8))
    assert find("Cloth service", role="finance analyst")[0]["url"].endswith("/pricing")
    assert find("Cloth service", role="security lead")[0]["url"].endswith("/security")


def test_unread_page_is_not_described_as_read(web, results):
    add(web, results, "https://locked.example/a", served(status=403), .95)
    assert find()[0]["why"].startswith("Search listing")


@pytest.mark.parametrize("role,expected", [
    ("Finance analyst", "a"),
    ("Platform engineering", "b"),
    ("Security architect", "c"),
    ("Legal counsel", "d"),
    ("Site reliability engineer", "e"),
    ("I need to estimate monthly spend and overages", "a"),
])
def test_information_need_changes_verified_winner(web, results, role, expected):
    # Identical listings. Only the page bodies contain the decision evidence.
    documents = {
        "a": "Each seat is $18 per month. Additional usage is billed per unit.",
        "b": "The API accepts 30 requests per second. Payloads cannot exceed 5 MB.",
        "c": "Records are encrypted at rest. Only signed tokens can access the tenant.",
        "d": "Termination requires written notice. Liability is capped by the agreement.",
        "e": "Guaranteed uptime is 99.9 percent. Failover restores service in ten minutes.",
    }
    for key, body in documents.items():
        assert role.lower() not in body.lower()
        add(web, results, "https://example.org/" + key, PAGE.format("Orchid Cloud", body), .88)
    reply = find("Orchid Cloud launch review", role=role)
    assert reply[0]["url"].endswith("/" + expected)
    assert "match" in reply[0]["why"] and len(reply[0]["why"]) <= 300
    assert len([u for u, _ in web["seen"] if u.startswith("https://example.org/")]) == 5


def test_role_cues_do_not_replace_subject(web, results):
    add(web, results, "https://example.org/other", PAGE.format("Unrelated gallery",
        "Monthly subscription fees and usage charges. Discounted rates per seat."), .99)
    add(web, results, "https://example.org/right", PAGE.format("Orchid Cloud",
        "Orchid Cloud users pay $10 per month."), .65)
    assert find("Orchid Cloud launch review", role="Finance")[0]["url"].endswith("/right")


def test_role_evidence_in_a_later_section_is_distinct_from_shared_intro(web, results):
    common = PAGE.format("Northlake rental", "Northlake rental is open daily for reservations.")
    for path, text in [("hours", "Opening hours are from nine to five."),
                       ("plans", "Additional seats are billed per unit each month.")]:
        add(web, results, f"https://example.org/{path}", common + f"<h2>Notes</h2><p>{text}</p>", .8)
    reply = find("Northlake rental", role="budget owner")
    assert reply[0]["url"].endswith("/plans")
    assert "pricing" in reply[0]["why"]


def test_semantic_ranking_can_be_disabled(web, results, monkeypatch):
    monkeypatch.setenv("SAARAM_RANKING_JSON", json.dumps(
        dict(role_title_weight=0, role_snippet_weight=0, role_passage_weight=0)))
    for path, text in [("hours", "Opening hours are from nine to five."),
                       ("plans", "Additional seats are billed per unit each month.")]:
        add(web, results, f"https://example.org/{path}", PAGE.format("Northlake rental", text), .8)
    assert find("Northlake rental", role="finance")[0]["url"].endswith("/hours")


def test_repeated_page_heading_cannot_substitute_for_a_claim(web, results):
    query = "Orchid cooling interval"
    add(web, results, "https://guide.example/index",
        PAGE.format(query, "Visit the directory for links to our other articles."), .99)
    add(web, results, "https://guide.example/manual",
        PAGE.format("Maintenance", "Orchid cooling interval is 18 minutes after shutdown."), .61)
    reply = find(query)
    assert reply[0]["url"].endswith("/manual")


def test_shared_comparison_heading_does_not_cover_missing_subject(web, results):
    heading = "Coral and Jade delivery times"
    for n in range(3):
        add(web, results, f"https://shop.example/coral-{n}",
            PAGE.format(heading, f"Coral delivery takes {n + 2} days in district {n}."), .94)
    url = "https://shop.example/jade"
    add(web, results, url, PAGE.format("Shipping", "Jade delivery takes seven days."), .55)
    reply = find(heading)
    assert url in [item["url"] for item in reply[:2]]


def test_wikipedia_is_left_alone_after_it_asks_us_to_slow_down(web, results, monkeypatch):
    monkeypatch.setattr(wikipedia, "_paused_until", 0.0)
    url = wikipedia.API + wikipedia.urlencode({"action": "query", "list": "search", "format": "json",
                                               "srlimit": 4, "srsearch": "loom shuttle patented"})
    web[url] = served(b"slow down", "text/plain", status=429)
    find()
    find()
    assert [address for address, _ in web["seen"]].count(url) == 1
    monkeypatch.setattr(wikipedia, "_paused_until", 0.0)


@pytest.mark.parametrize("reverse", [False, True])
def test_role_evidence_after_eight_sections_survives_listing_order(web, results, reverse):
    intro = "<h1>Orchid Cloud</h1><p>Orchid Cloud provides shared services for teams worldwide.</p>"
    chapters = "".join(f"<h2>Chapter {n}</h2><p>Background on regional installations.</p>" for n in range(10))
    for key, text in [
        ("a", "Records are encrypted at rest. Only signed tokens can access tenant data."),
        ("b", "Monthly pricing is $18 per seat. Additional usage is billed per unit."),
    ]:
        add(web, results, f"https://fixture.example/{key}", intro + chapters +
            "<h2>Policy</h2><p>" + "Additional notes. " * 45 + text + "</p>", .86)
    if reverse:
        results.reverse()
    for role, expected in [("Finance", "b"), ("Security", "a")]:
        first = find("Orchid Cloud", role=role)[0]
        assert first["url"].endswith("/" + expected)


def test_duration_in_body_can_rely_on_subject_in_heading(web, results):
    for key, title, body, score in [
        ("permit", "Harbor permit duration", "Valid for twelve months from the day of issue. Renewal must be requested in writing.", .88),
        ("index", "Harbor guide", "Harbor permit information is available from our help desk. Visit the directory.", .79),
    ]:
        url = "https://fixture.example/" + key
        web[url] = f"<h1>{title}</h1><p>{body}</p>"
        results.append(SearchCandidate(url=url, title=title, relevance_score=score))
    assert find("Harbor permit duration")[0]["url"].endswith("/permit")
