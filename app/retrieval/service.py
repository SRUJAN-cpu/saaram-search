from app.contracts import ErrorReply, FindReply, FindRequest
from app.retrieval.discovery import Discovery
from app.retrieval.ranking import RankingConfig, rank
from app.retrieval.tavily import TavilyProvider

discovery = Discovery(public=TavilyProvider())


async def find(request: FindRequest) -> FindReply | ErrorReply:
    config = RankingConfig.from_env()
    candidates = await discovery.discover(request)
    if isinstance(candidates, ErrorReply):
        return candidates
    return rank(request, candidates, config=config)
