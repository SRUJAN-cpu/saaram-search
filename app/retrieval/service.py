from dataclasses import replace

from app.contracts import ErrorReply, FindReply, FindRequest
from app.retrieval.benchmark import BenchmarkProvider
from app.retrieval.discovery import Discovery
from app.retrieval.ranking import RankingConfig, rank
from app.retrieval.tavily import TavilyProvider

discovery = Discovery(public=TavilyProvider(), benchmark=BenchmarkProvider())


async def find(request: FindRequest) -> FindReply | ErrorReply:
    config = RankingConfig.from_env()
    active = discovery
    if request.source and request.account and isinstance(active.benchmark, BenchmarkProvider):
        # Keep the account request-local and inaccessible to the public provider.
        active = replace(active, benchmark=BenchmarkProvider(request.account))
    candidates = await active.discover(request)
    if isinstance(candidates, ErrorReply):
        return candidates
    return rank(request, candidates, config=config)
