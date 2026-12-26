from app.retrieval import citations


def test_places_come_from_the_citation_alone():
    urls = [item.url for item in citations.search("Loom v. Yarn, 384 U.S. 43 (1966) opinion")]
    assert urls[0] == "https://www.law.cornell.edu/supremecourt/text/384/43"
    assert "usrep384043" in urls[1]
    assert citations.search("Loom v. Yarn, 536 F.3d 853 (8th Cir. 2008)")[0].url == "https://openjurist.org/536/f3d/853"
    assert citations.search("Loom prices in the U.S. 2024") == []
