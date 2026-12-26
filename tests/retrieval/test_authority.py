"""Offline end-to-end tests with invented publishers and identical provider listings."""
import pytest

from tests.retrieval.test_verify import add, find, results, web


def article(title, body):
    return f"<h1>{title}</h1><p>{body}</p>"


def test_signed_notice_beats_promotional_review(web, results):
    query = "Orchid harbor access rules"
    add(web, results, "https://orchid.example/review", article(query,
        "Official review! " + (query + " ") * 9 + "Guaranteed best ever! Buy now!"), .99)
    add(web, results, "https://port.example/bulletin", article("Public notice 17",
        "Issued by Port Authority. Orchid harbor access rules require badges after dark. "
        "Effective 2024-02-01."), .52)
    top = find(query)[0]
    assert top["url"].endswith("/bulletin")
    assert top["trust"] > .5 and "notice" in top["why"]


def test_measurements_beat_repetitive_listicle(web, results):
    query = "Willow filter efficiency"
    add(web, results, "https://reviews.example/best", article(query,
        ("Top 10 Willow filter efficiency picks. " * 8) + "Sponsored content."), .98)
    add(web, results, "https://field.example/report", article("Field experiment",
        "We measured Willow filter efficiency across 120 samples under controlled conditions. "
        "The median reduction was 82% compared with the control group."), .57)
    top = find(query)[0]
    assert top["url"].endswith("/report")
    assert top["trust"] > .5 and "measured" in top["why"]


@pytest.mark.parametrize("text,reason", [
    ("Orchid filter ratings " * 10, "repetition"),
    ("Orchid filter ratings are scientifically proven to be the best ever. Buy now!", "support"),
    ("Orchid filter ratings are our top picks. We may earn affiliate commissions.", "affiliate"),
])
def test_low_trust_has_specific_evidence(web, results, text, reason):
    add(web, results, "https://orchid.example/a", article("Orchid filter ratings", text), .99)
    first = find("Orchid filter ratings")[0]
    assert first["trust"] < .5 and reason in first["why"]


def test_first_party_docs_score_independent_of_query_and_provider(web, results):
    url = "https://docs.willow.example/reference"
    html = article("Willow API reference",
                   "Our API accepts signed requests. Version 4.1 supports a timeout parameter in seconds.")
    add(web, results, url, html, .99)
    a = find("Willow API timeout")[0]
    results.clear()
    add(web, results, url, html, .22)
    b = find("signed requests parameter")[0]
    assert a["trust"] == b["trust"] > .5
    assert "documentation" in a["why"]


def test_copies_collapse_but_changed_measurements_survive(web, results):
    text = ("Willow filter efficiency reached 82% during the winter trial. "
            "The laboratory recorded hourly readings from each device across three locations. "
            "After cleaning the instruments the technicians repeated all observations under identical conditions. "
            "They excluded damaged samples before calculating the final seasonal averages.")
    for path, prefix, body, score in [
        ("original", "Research report", text, .91),
        ("copy", "Daily digest", "From our archive. " + text + " Read more.", .89),
        ("other", "Revised report", text.replace("82%", "63%"), .82),
    ]:
        add(web, results, "https://lab.example/" + path, article(prefix, body), score)
    urls = [r["url"].split("/")[-1] for r in find("Willow filter efficiency")]
    assert urls == ["original", "other"]


def test_publication_requires_methods_and_results(web, results):
    for label, text, score in [
        ("digest", "Original research, DOI 10.1234/loom. We tested it and it works.", .92),
        ("article", "Abstract. DOI 10.1234/loom. Methods included a blind trial. Results showed lower wear.", .69),
    ]:
        add(web, results, "https://library.example/" + label,
            article("Fiber wear", "Fiber wear in cotton. " + text), score)
    reply = find("Fiber wear")
    assert reply[0]["url"].endswith("/article")
    assert "publication ID" in reply[0]["why"]
    assert reply[1]["trust"] == .5


@pytest.mark.parametrize("host", ["academy.edu", "office.gov", "medium.com", "willow.example"])
def test_domain_and_provider_score_alone_never_establish_trust(web, results, host):
    add(web, results, f"https://{host}/page", article("Willow trials",
        "We tested it. Willow trials are discussed in our magazine."), .99)
    assert find("Willow trials")[0]["trust"] == .5


def test_promotional_percentage_is_not_a_measurement(web, results):
    add(web, results, "https://sale.example/a", article("Official notice",
        "Issued by Sale Club. We tested Willow filters. Buy now for 50% off! Guaranteed results!"), .99)
    top = find("Willow filters")[0]
    assert top["trust"] < .5
    assert "measured" not in top["why"] and "named issuer" not in top["why"]
