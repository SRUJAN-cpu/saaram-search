"""Second public source: Wikipedia's own search API. No key, no account."""
import asyncio
import json
import re
import time
from urllib.parse import quote, urlencode

from app.context import fetch as web
from app.context.focus import STOP, as_of, terms
from app.core import deadline
from app.core.security import Blocked
from app.retrieval.discovery import SearchCandidate

API = "https://en.wikipedia.org/w/api.php?"
ARTICLE = "https://en.wikipedia.org/wiki/"
SECONDS = 4.0
RELEVANCE = 0.6  # the API gives an order, not a score
# Filings and rulings are primary documents; an encyclopedia is not the source to cite.
PRIMARY = re.compile(r"\b10-[KQ]\b|\bannual report\b|\bv\.? .{3,80}\d{4}\)|\brelease (?:notes|log)\b|\bpricing\b|\bpaid plan\b", re.I)


PAUSE = 60.0
_paused_until = 0.0  # Wikipedia asked us to slow down


async def titles(search: str) -> list[str]:
    global _paused_until
    if time.monotonic() < _paused_until:
        return []
    page = await web.fetch(API + urlencode({"action": "query", "list": "search", "format": "json",
                                            "srlimit": 4, "srsearch": search}))
    if page.status == 429:
        _paused_until = time.monotonic() + PAUSE
    found = json.loads(page.text)["query"]["search"] if page.status == 200 else []
    return [row["title"] for row in found if isinstance(row.get("title"), str)]


def subject(query: str) -> str:
    """The longest run of names and years: "2018 FIFA World Cup" in "2018 FIFA World Cup final standings"."""
    runs = re.findall(r"(?:\b(?:(?:d[’'])?[A-Z][\w’'.-]*|\d{4})(?:\s+(?:of |the )*|$))+", query)
    best = max(runs, key=lambda run: len(run.split()), default="").strip()
    return best if len(best.split()) > 1 else ""


async def search(query: str) -> list[SearchCandidate]:
    """Never raises: this source is optional."""
    if PRIMARY.search(query) or as_of(query) or deadline.current.get(None) is None:
        return []
    words = [w for w in re.findall(r"\w+", query) if w.lower() not in STOP][:16]
    if not words:
        return []
    name = subject(query)
    try:  # one search per question: the free service refuses clients that ask more
        async with asyncio.timeout(SECONDS):
            found = await titles(name or " ".join(words))
    except (web.FetchError, Blocked, TimeoutError, ValueError, KeyError, TypeError, AttributeError):
        found = []
    asked = set(terms(query))
    found = [title for title in found if asked & set(terms(title))]  # else it only shares common words
    # The article of that very name needs no search. It counts only once it was read.
    direct = [name] if name else []
    return [SearchCandidate(url=address(title), title=title, relevance_score=RELEVANCE - .01 * place)
            for place, title in enumerate(dict.fromkeys(direct + found))][:4]


def address(title: str) -> str:
    return ARTICLE + quote(title.strip().replace(" ", "_"), safe="()',:!*")
