import asyncio
import re
from dataclasses import replace
from datetime import datetime, timezone

from app.context import focus
from app.context.focus import terms
from app.contracts import ErrorReply, FindReply, FindRequest
from app.core import deadline
from app.retrieval import citations, people, wikipedia
from app.retrieval.benchmark import BenchmarkProvider
from app.retrieval.discovery import Discovery, SearchCandidate
from app.retrieval.ranking import RankingConfig, age_window, rank, role_evidence
from app.retrieval.roles import intent_for, subject_query
from app.retrieval.selection import complements
from app.retrieval.tavily import TavilyProvider
from app.retrieval.verify import CHECKED, Found, share, verify

MAX_RESULTS = 3       # every result costs the reader tokens
TITLE_CHARS = 60
TABLE_CLOSE = .75      # one good table is enough
CLEAR, CLOSE = .8, .5  # with a best score this clear, results below half of it are left out
MEASURED = re.compile(r"measured study|test duration")
SECOND_LOOK = 7.5      # seconds that must be left
EXTRA = 4             # places kept for the second source and for citations

discovery = Discovery(public=TavilyProvider(), benchmark=BenchmarkProvider())


async def find(request: FindRequest) -> FindReply | ErrorReply:
    config = RankingConfig.from_env()
    active = discovery
    if request.source and request.account and isinstance(active.benchmark, BenchmarkProvider):
        # Keep the account request-local and inaccessible to the public provider.
        active = replace(active, benchmark=BenchmarkProvider(request.account))
    public = request.source is None and isinstance(active.public, TavilyProvider)
    guessed = set()
    seeded = request.source is not None and isinstance(active.benchmark, BenchmarkProvider)
    if public:
        # A Talk page is about the article, which is what a reader needs.
        candidates, extra = await asyncio.gather(active.discover(request),
                                                 wikipedia.search(request.query))
        if isinstance(candidates, ErrorReply):
            if not extra or candidates.error.code == "unsupported":
                return candidates
            candidates = []
        candidates = [item.model_copy(update={"url": item.url.replace("/wiki/Talk:", "/wiki/")}) for item in candidates]
        known = {item.url for item in candidates}
        other = [SearchCandidate(url=url, title=request.query[:60], relevance_score=citations.RELEVANCE)
                 for url in citations.english([item.url for item in candidates])] if request.query.isascii() else []
        guessed = {item.url for item in other}
        if name := wikipedia.subject(request.query):
            guessed.add(wikipedia.address(name))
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
    return await checked(request, candidates, reply, config=config, keep_locked=seeded, guessed=guessed)


async def checked(request: FindRequest, candidates: list[SearchCandidate], reply: FindReply, *,
                  config: RankingConfig, keep_locked: bool,
                  guessed: set[str] = frozenset()) -> FindReply:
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
    best = [row for row in best if row[1].passage or row[1].result.url not in guessed]
    if not keep_locked and best and deadline.current.get(None) and deadline.current.get().remaining() > SECOND_LOOK:
        seen = {item.result.url for _, item in best}
        more = [item for item in await people.search(query, [(f.result.title, f.passage) for _, f in best])
                if item.url not in seen]
        if more:
            again = rank(request, more, config=config).results
            # These were looked up because they document the very person, so they start ahead.
            looked = await verify(query, [Found(item, .6, authority_weight=config.authority_weight) for item in again], seconds=3.5, unread=False)
            best += [row for row in looked if row[1].passage]  # a guessed address counts only once it was read
            best.sort(key=lambda row: -row[0])
    results = []
    if (until := focus.as_of(query)) and best and focus.begun(best[0][1].passage, until):
        best = [row for row in best if focus.begun(row[1].passage, until)]
    if best and not keep_locked and (top := best[0][1].authority) and MEASURED.search(top.reason):
        # Somebody measured it, so lists that earn commissions add nothing.
        best = [row for row in best if not (row[1].authority and "sponsored" in row[1].authority.reason)]
    # Only read passages can earn an extra slot, never an unverified snippet.
    picks = complements(request.query, [
        item.body if not item.timing.excluded and score > 0 and item.trust > .3 else ""
        for score, item in best
    ], limit=MAX_RESULTS - 1)
    close = TABLE_CLOSE if focus.TABULAR.search(query) else CLOSE
    minimum = close * best[0][0] if best and best[0][0] >= CLEAR and not keep_locked else 0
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
            # An answer about a release is dated by that release, not by when the list was last edited.
            "date": until and focus.dated(item.passage, until) or old.date,
            "why": why[:300]}))
    return FindReply(results=results)
