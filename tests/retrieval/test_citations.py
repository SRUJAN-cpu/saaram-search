from app.retrieval import citations


def test_places_come_from_the_citation_alone():
    urls = [item.url for item in citations.search("Loom v. Yarn, 384 U.S. 43 (1966) opinion")]
    assert urls[0] == "https://www.law.cornell.edu/supremecourt/text/384/43"
    assert "usrep384043" in urls[1]
    assert citations.search("Loom v. Yarn, 536 F.3d 853 (8th Cir. 2008)")[0].url == "https://openjurist.org/536/f3d/853"
    assert citations.search("Loom prices in the U.S. 2024") == []


def test_release_pages_and_english_addresses():
    assert citations.search("latest Go release as of March 1 2025")[0].url == "https://go.dev/doc/devel/release"
    assert citations.search("go to the market") == []
    assert citations.english(["https://a.example/zh_cn/x"]) == ["https://a.example/en/x"]
    assert citations.english(["https://a.example/en/x", "https://a.example/docs/x"]) == []


def test_official_means_the_thing_itself():
    from app.contracts import Result
    from app.retrieval.verify import Found
    def official(url, query):
        return Found(Result(url=url, title="t", date=None, trust=.5, why="w"), .5).official(query)
    assert official("https://www.ruby-lang.org/en/", "newest Ruby")
    assert not official("https://patentcourt.org/x", "patent claim")


def test_a_balance_sheet_date_is_not_a_version_question():
    from app.context import focus
    assert focus.as_of("10-K total assets as of December 31, 2022") is None
    assert focus.as_of("newest release as of June 1 2025") == (2025, 6, 1)
