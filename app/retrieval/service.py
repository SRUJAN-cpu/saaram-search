import asyncio
from dataclasses import replace
from urllib.parse import urlsplit

from app.contracts import ErrorReply, FindReply, FindRequest
from app.retrieval import wikipedia
from app.retrieval.benchmark import BenchmarkProvider
from app.retrieval.discovery import Discovery, SearchCandidate
from app.retrieval.ranking import RankingConfig, rank
from app.retrieval.tavily import TavilyProvider
from app.retrieval.verify import Found, verify

MAX_RESULTS = 5       # every result costs the reader tokens
TITLE_CHARS = 90

discovery = Discovery(public=TavilyProvider(), benchmark=BenchmarkProvider())


async def find(request: FindRequest) -> FindReply | ErrorReply:
    config = RankingConfig.from_env()
    active = discovery
    if request.source and request.account and isinstance(active.benchmark, BenchmarkProvider):
        # Keep the account request-local and inaccessible to the public provider.
        active = replace(active, benchmark=BenchmarkProvider(request.account))
    public = request.source is None and isinstance(active.public, TavilyProvider)
    seeded = request.source is not None and isinstance(active.benchmark, BenchmarkProvider)
    if public:
        candidates, extra = await asyncio.gather(active.discover(request),
                                                 wikipedia.search(request.query))
        if isinstance(candidates, ErrorReply):
            if not extra or candidates.error.code == "unsupported":
                return candidates
            candidates = []
        known = {item.url for item in candidates}
        candidates = candidates + [item for item in extra if item.url not in known]
    else:
        candidates = await active.discover(request)
    if isinstance(candidates, ErrorReply):
        return candidates
    reply = rank(request, candidates, config=config)
    if not (public or seeded):
        return reply
    return await checked(request, candidates, reply, keep_locked=seeded)


async def checked(request: FindRequest, candidates: list[SearchCandidate], reply: FindReply, *,
                  keep_locked: bool) -> FindReply:
    """Read the leading pages, then list only the few that hold up."""
    source = {item.url: item for item in candidates}
    query = f"{request.query} {request.role}" if request.role else request.query
    found = []
    for place, result in enumerate(reply.results):
        item = source[result.url]
        score = item.relevance_score if item.relevance_score is not None else 1 / (place + 1)
        found.append(Found(result, .35 * score + .3 * (result.trust - .5) - .01 * place,
                           item.snippet or ""))
    best = await verify(query, found, keep_locked=keep_locked)
    results = []
    for score, item in best[:MAX_RESULTS]:
        old = item.result
        title = old.title if len(old.title) <= TITLE_CHARS else old.title[:TITLE_CHARS - 1].rstrip() + "…"
        host = urlsplit(old.url).hostname or ""
        results.append(old.model_copy(update={
            "title": title, "trust": item.trust(query),
            "why": f"{'Official or primary source' if item.official(query) else host}, "
                   f"match {min(1.0, max(0.0, score)):.2f}"}))
    return FindReply(results=results)
