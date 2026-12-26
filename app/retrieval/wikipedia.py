"""Second public source: Wikipedia's own search API. No key, no account."""
import asyncio
import json
import re
from urllib.parse import quote, urlencode

from app.context import fetch as web
from app.context.focus import STOP
from app.core import deadline
from app.core.security import Blocked
from app.retrieval.discovery import SearchCandidate

API = "https://en.wikipedia.org/w/api.php?"
ARTICLE = "https://en.wikipedia.org/wiki/"
SECONDS = 4.0
RELEVANCE = 0.6  # the API gives an order, not a score
# Filings and rulings are primary documents; an encyclopedia is not the source to cite.
PRIMARY = re.compile(r"\b10-[KQ]\b|\bannual report\b|\bv\.? .{3,80}\d{4}\)|\brelease (?:notes|log)\b|\bpricing\b|\bpaid plan\b", re.I)


async def titles(search: str) -> list[str]:
    page = await web.fetch(API + urlencode({"action": "query", "list": "search", "format": "json",
                                            "srlimit": 4, "srsearch": search}))
    found = json.loads(page.text)["query"]["search"] if page.status == 200 else []
    return [row["title"] for row in found if isinstance(row.get("title"), str)]


async def search(query: str) -> list[SearchCandidate]:
    """Never raises: this source is optional."""
    if PRIMARY.search(query) or deadline.current.get(None) is None:
        return []
    words = [w for w in re.findall(r"\w+", query) if w.lower() not in STOP][:16]
    if not words:
        return []
    try:
        async with asyncio.timeout(SECONDS):
            every, some = await asyncio.gather(titles(" ".join(words)), titles(" OR ".join(words)))
    except (web.FetchError, Blocked, TimeoutError, ValueError, KeyError, TypeError, AttributeError):
        return []
    mixed = [title for pair in zip(every + [""] * 4, some + [""] * 4) for title in pair if title]
    return [SearchCandidate(url=ARTICLE + quote(title.replace(" ", "_"), safe="()',:!*"), title=title,
                            relevance_score=RELEVANCE - .01 * place)
            for place, title in enumerate(dict.fromkeys(mixed))][:5]
