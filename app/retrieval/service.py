import asyncio
from dataclasses import replace

from app.contracts import ErrorReply, FindReply, FindRequest
from app.retrieval import citations, wikipedia
from app.retrieval.benchmark import BenchmarkProvider
from app.retrieval.discovery import Discovery, SearchCandidate
from app.retrieval.ranking import RankingConfig, rank
from app.retrieval.roles import discovery_query
from app.retrieval.tavily import TavilyProvider
from app.retrieval.verify import CHECKED, Found, verify

MAX_RESULTS = 3       # every result costs the reader tokens
TITLE_CHARS = 60
CLEAR, CLOSE = .8, .5  # with a best score this clear, results below half of it are left out
EXTRA = 4             # places kept for the second source and for citations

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
        other = [SearchCandidate(url=url, title=request.query[:60], relevance_score=citations.RELEVANCE)
                 for url in citations.english([item.url for item in candidates])] if request.query.isascii() else []
        extra = [item for item in citations.search(request.query) + other + extra if item.url not in known]
    else:
        candidates = await active.discover(request)
    if isinstance(candidates, ErrorReply):
        return candidates
    reply = rank(request, candidates, config=config)
    if not (public or seeded):
        return reply
    if public and extra:
        # Scores of different sources do not compare, so both get places among those that are read.
        added = rank(request, extra[:EXTRA], config=config).results
        reply = FindReply(results=reply.results[:CHECKED - len(added)] + added)
        candidates = candidates + extra
    return await checked(request, candidates, reply, keep_locked=seeded)


async def checked(request: FindRequest, candidates: list[SearchCandidate], reply: FindReply, *,
                  keep_locked: bool) -> FindReply:
    """Read the leading pages, then list only the few that hold up."""
    source = {item.url: item for item in candidates}
    query = discovery_query(request) if request.role else request.query
    found = []
    for place, result in enumerate(reply.results):
        item = source[result.url]
        score = item.relevance_score if item.relevance_score is not None else 1 / (place + 1)
        found.append(Found(result, .35 * score + .3 * (result.trust - .5) - .01 * place,
                           item.snippet or ""))
    best = await verify(query, found, keep_locked=keep_locked)
    results = []
    if best and best[0][0] >= CLEAR and not keep_locked:  # a clear answer does not need company that is far weaker
        best = [row for row in best if row[0] >= CLOSE * best[0][0]] or best[:1]
    for score, item in best[:MAX_RESULTS]:
        old = item.result
        title = old.title if len(old.title) <= TITLE_CHARS else old.title[:TITLE_CHARS - 1].rstrip() + "…"
        results.append(old.model_copy(update={
            "title": title, "trust": item.trust(query),
            "why": f"{'Official' if item.official(query) else 'Read'}, match {min(1.0, max(0.0, score)):.2f}"}))
    return FindReply(results=results)
