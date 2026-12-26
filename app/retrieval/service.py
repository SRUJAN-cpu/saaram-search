import asyncio
from dataclasses import replace
from datetime import datetime, timezone

from app.context.focus import terms
from app.contracts import ErrorReply, FindReply, FindRequest
from app.retrieval import citations, wikipedia
from app.retrieval.benchmark import BenchmarkProvider
from app.retrieval.discovery import Discovery, SearchCandidate
from app.retrieval.ranking import RankingConfig, age_window, rank, role_evidence
from app.retrieval.roles import intent_for, subject_query
from app.retrieval.selection import complements
from app.retrieval.tavily import TavilyProvider
from app.retrieval.verify import CHECKED, Found, share, verify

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
    return await checked(request, candidates, reply, config=config, keep_locked=seeded)


async def checked(request: FindRequest, candidates: list[SearchCandidate], reply: FindReply, *,
                  config: RankingConfig, keep_locked: bool) -> FindReply:
    """Read the leading pages, then list only the few that hold up."""
    source = {}
    for item in candidates:
        current = source.get(item.url)
        if current is None or (item.relevance_score or 0) > (current.relevance_score or 0):
            source[item.url] = item
    role = intent_for(request.role)
    query = subject_query(request, role)
    window = age_window(request, datetime.now(timezone.utc).date(), config)
    found = []
    for place, result in enumerate(reply.results):
        item = source[result.url]
        score = item.relevance_score if item.relevance_score is not None else 1 / (place + 1)
        bonus, _ = role_evidence(item, role, config)
        base = .35 * score - .01 * place + bonus
        found.append(Found(result, base, item.snippet or "", window=window, authority_weight=config.authority_weight,
                           freshness_weight=config.freshness_weight, intent=role,
                           passage_weight=config.role_passage_weight))
    best = await verify(query, found, keep_locked=keep_locked)
    results = []
    # Only read passages can earn an extra slot, never an unverified snippet.
    picks = complements(request.query, [
        item.body if not item.timing.excluded and score > 0 and item.trust > .3 else ""
        for score, item in best
    ], limit=MAX_RESULTS - 1)
    minimum = CLOSE * best[0][0] if best and best[0][0] >= CLEAR and not keep_locked else 0
    order = [0, *picks] if best else []
    order.extend(i for i, (score, _) in enumerate(best)
                 if i and i not in picks and (not minimum or score >= minimum))
    asked = terms(query)
    for index in order[:MAX_RESULTS]:
        _, item = best[index]
        old = item.result
        title = old.title if len(old.title) <= TITLE_CHARS else old.title[:TITLE_CHARS - 1].rstrip() + "…"
        evidence = "Page text" if item.passage else "Search listing"
        if item.timing.reason:
            evidence += f", {item.timing.reason}"
        if item.need:
            evidence += f" ({item.need})"
        reason = item.authority.reason if item.authority else (
            "configured host rating" if old.trust != .5 else "unverified source")
        match = share(item.passage or f"{old.title} {item.snippet}", asked)
        why = f"{evidence}, term match {match:.0%}. Trust reflects {reason}."
        results.append(old.model_copy(update={
            "title": title, "trust": item.trust,
            "why": why[:300]}))
    return FindReply(results=results)
