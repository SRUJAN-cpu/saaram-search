"""Places that publish the text of a US ruling, worked out from its citation.

These are only candidates: verify.py reads each one and drops those that do not hold the ruling."""
import re

from app.retrieval.discovery import SearchCandidate

US = re.compile(r"\b(\d{1,3}) U\. ?S\. (\d{1,4})\b")
FEDERAL = re.compile(r"\b(\d{1,4}) F\. ?([23])d (\d{1,4})\b")
RELEVANCE = 0.8


def search(query: str) -> list[SearchCandidate]:
    urls = []
    if found := US.search(query):
        volume, page = int(found[1]), int(found[2])
        name = f"usrep{volume:03d}{page:03d}"
        urls = [f"https://www.law.cornell.edu/supremecourt/text/{volume}/{page}",
                f"https://tile.loc.gov/storage-services/service/ll/usrep/usrep{volume:03d}/{name}/{name}.pdf"]
    elif found := FEDERAL.search(query):
        urls = [f"https://openjurist.org/{found[1]}/f{found[2]}d/{found[3]}",
                f"https://law.justia.com/cases/federal/appellate-courts/F{found[2]}/{found[1]}/{found[3]}/"]
    title = query.partition(found[0])[0].strip(" ,") + f", {found[0]}" if urls else None
    return [SearchCandidate(url=url, title=title, relevance_score=RELEVANCE) for url in urls]
