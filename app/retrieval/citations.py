"""Places that publish a cited document (a US ruling, an RFC, a PEP), worked out from the citation.

These are only candidates: verify.py reads each one and drops those that do not hold the ruling."""
import re

from app.context import focus
from app.retrieval.discovery import SearchCandidate

US = re.compile(r"\b(\d{1,3}) U\. ?S\. (\d{1,4})\b")
RFC = re.compile(r"\bRFC ?(\d{3,5})\b", re.I)
PEP = re.compile(r"\bPEP ?(\d{1,4})\b", re.I)
FEDERAL = re.compile(r"\b(\d{1,4}) F\. ?([23])d (\d{1,4})\b")
RELEVANCE = 0.8
LOCALE = re.compile(r"(//[^/]+)/(?:[a-z]{2}(?:[-_][a-z]{2})?)/", re.I)
# Where projects list their own releases.
RELEASES = {
    "python": "https://www.python.org/downloads/", "go": "https://go.dev/doc/devel/release",
    "golang": "https://go.dev/doc/devel/release", "ruby": "https://www.ruby-lang.org/en/downloads/releases/",
    "rust": "https://doc.rust-lang.org/stable/releases.html", "node": "https://nodejs.org/en/about/previous-releases",
    "django": "https://docs.djangoproject.com/en/stable/releases/", "php": "https://www.php.net/releases/",
    "sqlite": "https://www.sqlite.org/chronology.html", "postgresql": "https://www.postgresql.org/support/versioning/",
    "kubernetes": "https://kubernetes.io/releases/", "rails": "https://rubyonrails.org/category/releases",
    "java": "https://www.java.com/releases/", "mysql": "https://dev.mysql.com/doc/relnotes/mysql/en/",
    "redis": "https://redis.io/docs/latest/operate/oss_and_stack/stack-with-enterprise/release-notes/",
    "debian": "https://www.debian.org/releases/", "ubuntu": "https://wiki.ubuntu.com/Releases"}


def english(urls: list[str]) -> list[str]:
    """The English address of pages that were only found in another language."""
    found = [LOCALE.sub(r"\1/en/", url) for url in urls if (m := LOCALE.search(url))
             and not re.search(r"/(?:en|us|uk)(?:[-_]..)?/$", m[0], re.I)]
    return [url for url in dict.fromkeys(found) if url not in urls][:1]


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
    elif found := RFC.search(query):
        urls = [f"https://www.rfc-editor.org/rfc/rfc{int(found[1])}.html"]
    elif found := PEP.search(query):
        urls = [f"https://peps.python.org/pep-{int(found[1]):04d}/"]
    elif focus.as_of(query) or re.search(r"\b(?:newest|latest|most recent)\b.*\b(?:release|version|series)", query, re.I):
        names = [word for word in re.findall(r"\w+", query.casefold()) if word in RELEASES]
        return [SearchCandidate(url=RELEASES[name], title=f"{name.title()} releases", relevance_score=RELEVANCE)
                for name in names[:1]]
    title = query.partition(found[0])[0].strip(" ,") + f", {found[0]}" if urls else None
    return [SearchCandidate(url=url, title=title, relevance_score=RELEVANCE) for url in urls]
