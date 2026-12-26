"""A second look: who the first pages say the question is about, and where that person is documented.

"The engineer the tower is named for" does not hold a name to search for, but the pages it finds do.
Only addresses come from here. verify.py reads each page and ranks it like any other."""
import re
import unicodedata
from collections import Counter

from app.context.focus import as_of, terms
from app.retrieval.discovery import SearchCandidate
from app.retrieval import wikipedia

ASKS = re.compile(r"\bbirth|\bborn\b|\bbiograph|\blaureate", re.I)
PRIZES = {"chemistry": "chemistry", "physics": "physics", "medicine": "medicine", "physiology": "medicine",
          "penicillin": "medicine", "peace": "peace", "literature": "literature", "economic": "economic-sciences"}
WORD = r"(?:[A-Z][^\W\d_]+(?:[-’'][A-Z][^\W\d_]+)*|(?:[A-Z]\.)+)"
NAME = re.compile(rf"\b{WORD}(?: (?:de |von |van |der |da |di |la )?{WORD}){{1,3}}")
# Words of places, bodies and page furniture. A run that holds one is not a person's name.
THING = re.compile(r"\b(?:University|College|School|Institute|Academy|Society|Museum|Bridge|Tower|River|Park|Prize|Nobel|"
                   r"Medal|Award|Observatory|Telescope|Center|Centre|Foundation|Committee|Cross|Company|Street|Avenue|"
                   r"City|County|State|States|United|Kingdom|Columbia|America|American|British|French|German|Swiss|"
                   r"New|North|South|East|West|Royal|National|International|World|War|Space|Physics|Chemistry|Medicine|"
                   r"Physiology|Peace|Encyclopedia|History|Questions|Answers|Read|More|Image|Photo|Table|Contents|"
                   r"The|This|In|On|At|For|From|When|Who|What|His|Her|January|February|March|April|May|June|July|"
                   r"August|September|October|November|December|Church|Hall|House|Library|Press|Times|News|Day|Mountains?|Mount|Strait|Coast|Lake|Island|Mighty|Landmark|Gallery|Convention|Student|Biography|Gaelic|Country|Date|Place|Institut|Main|Article|Free|See|Also)\b")
LEAD = re.compile(r"^(?:(?:Where|Was|Is|Sir|Lord|Dr\.?|Baron|Physicist|Chemist|Architect|Engineer|Father|Mother|Born|"
                  r"President|Professor|Explorer|Laureate|How|Why|Did|Meet|About) )+")
NEAR = re.compile(r"\b(?:born|named (?:after|for|in honou?r of)|designed by|founder|laureate|architect|engineer|explorer)\b", re.I)
AWARDED = re.compile(r"\bNobel\b[^.\n]{0,60}?\b(19\d\d|20[0-2]\d)\b|\b(19\d\d|20[0-2]\d) Nobel\b")
RELEVANCE = 0.8


def named(query: str, pages: list[tuple[str, str]]) -> list[str]:
    """People in (title, passage) of the best pages, the likeliest first."""
    asked, votes, spelled = set(terms(query)), Counter(), {}
    for place, (title, passage) in enumerate(pages[:5]):
        weight, found = 1 / (1 + .5 * place), Counter()
        for text, base in ((title, 2.0), (passage, 1.0)):
            for match in NAME.finditer(text):
                name = LEAD.sub("", " ".join(re.sub(r"\.(?=[A-Z])", ". ", match[0]).split()))
                if " " not in name or THING.search(name) or all(term in asked for term in terms(name)):
                    continue
                around = text[max(0, match.start() - 50):match.end() + 40]
                surname = plain(name.split()[-1])
                score = base + 1.5 * bool(NEAR.search(around))
                found[surname] = max(found[surname], score)
                spelled.setdefault(surname, Counter())[name] += weight * score
        for surname, score in found.items():
            votes[surname] += weight * score
    return [spelled[surname].most_common(1)[0][0] for surname, _ in votes.most_common(2)]


def plain(word: str) -> str:
    text = unicodedata.normalize("NFKD", word)
    return re.sub(r"[^a-z-]", "", "".join(c for c in text if not unicodedata.combining(c)).casefold())


def prize_pages(query: str, names: list[str], pages: list[tuple[str, str]]) -> list[str]:
    """The Nobel Foundation's own pages for a laureate and for the prize of that year."""
    field = next((PRIZES[word] for word in re.findall(r"[a-z]+", query.casefold()) if word in PRIZES), None)
    if not field or "nobel" not in query.casefold():
        return []
    years = Counter(m[1] or m[2] for title, passage in pages[:5] for m in AWARDED.finditer(f"{title}. {passage}"))
    if not years:
        return []
    top = years.most_common(1)[0][1]
    likely = [max(years)] if re.search(r"\blater\b", query) else [
        year for year, count in years.most_common(2) if count >= .3 * top]  # each is read, and wrong years hold no answer
    return [f"https://www.nobelprize.org/prizes/{field}/{year}/{page}/" for year in likely for page in
            [f"{slug}/facts" for name in names[:1] for slug in dict.fromkeys(
                (plain(name.split()[-1]), "-".join(filter(None, map(plain, name.split())))))] + ["summary"]]


async def search(query: str, pages: list[tuple[str, str]]) -> list[SearchCandidate]:
    """Never raises: this look is optional."""
    names = named(query, pages) if ASKS.search(query) else []
    found = [SearchCandidate(url=url, title="NobelPrize.org", relevance_score=RELEVANCE)
             for url in prize_pages(query, names, pages)]
    if names:  # addresses by name; the wrong ones do not exist or do not fit, and are not listed
        name = names[0]
        hint = next((w for w in ("explorer", "architect", "engineer", "physicist", "chemist") if w in query.casefold()), "")
        pages_of = [name] + [f"{name} ({hint})"] * bool(hint)
        found = [SearchCandidate(url=wikipedia.address(title), title=name, relevance_score=RELEVANCE)
                 for title in pages_of] + found
    if release := release_notes(query, pages):
        found.append(SearchCandidate(url=release, title="Release notes", relevance_score=RELEVANCE))
    return found


NOTES = {"django": "https://docs.djangoproject.com/en/{0}/releases/{0}/", "go": "https://go.dev/doc/go{0}",
         "python": "https://docs.python.org/3/whatsnew/{0}.html", "postgresql": "https://www.postgresql.org/docs/release/{0}/"}


def release_notes(query: str, pages: list[tuple[str, str]]) -> str | None:
    """The project's own notes of the release that the pages name."""
    if not as_of(query) or not pages:
        return None
    name = next((word for word in re.findall(r"\w+", query.casefold()) if word in NOTES), None)
    version = re.search(r"(?<![\d.])(\d+\.\d+)(?:\.0)?(?![\d.]*\d)", pages[0][1])
    return NOTES[name].format(version[1]) if name and version else None
