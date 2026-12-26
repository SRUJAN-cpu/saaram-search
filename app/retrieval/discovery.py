"""Source discovery only. Provider protocols and credentials stay outside routing."""
from dataclasses import dataclass
from typing import Protocol

from pydantic import Field, field_validator

from app.contracts import Day, ErrorReply, FindRequest, Model, unsupported
from app.core.security import parse_url
from app.retrieval.roles import discovery_query


class SearchCandidate(Model):
    """Unranked metadata. URL syntax validation does not authorize a fetch."""

    url: str = Field(repr=False)
    title: str | None = None
    snippet: str | None = None
    date: Day | None = None
    relevance_score: float | None = None  # Provider relevance only, never source trust.

    @field_validator("url")
    @classmethod
    def validate_url(cls, value: str) -> str:
        parse_url(value)
        return value


class SearchProvider(Protocol):
    async def search(
        self, query: str, *, search_url: str | None
    ) -> list[SearchCandidate] | ErrorReply:
        """Return candidates in provider order. Treat the supplied URL as opaque."""
        ...


@dataclass(frozen=True)
class Discovery:
    public: SearchProvider | None = None
    benchmark: SearchProvider | None = None

    async def discover(self, request: FindRequest) -> list[SearchCandidate] | ErrorReply:
        source = request.source
        provider = self.benchmark if source is not None else self.public
        if provider is None:
            return unsupported()

        # The public interface never receives credentials. Site sessions are request-local.
        return await provider.search(
            discovery_query(request), search_url=source.search_url if source is not None else None
        )
