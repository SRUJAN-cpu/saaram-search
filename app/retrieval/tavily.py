"""Public discovery via the fixed Tavily Search API."""
import asyncio
import json
import os
import re
from datetime import date, datetime
from email.utils import parsedate_to_datetime

import httpx

from app.contracts import Error, ErrorReply, unsupported
from app.core import deadline
from app.core.security import Blocked, validate_destination
from app.retrieval.discovery import SearchCandidate

_ENDPOINT = "https://api.tavily.com/search"
_LIMIT = 20
_TIMEOUT = 10.0
_MAX_BYTES = 1_048_576


def _failure(message: str) -> ErrorReply:
    return ErrorReply(error=Error(code="internal", message=message))


def _provider_day(value: object) -> str | None:
    """Accept complete provider dates only. Never mine dates from titles or URLs."""
    if not isinstance(value, str):
        return None
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            return date.fromisoformat(value).isoformat()
        if re.match(r"\d{4}-\d{2}-\d{2}[T ]\d\d:", value):
            return datetime.fromisoformat(value).date().isoformat()
        if re.fullmatch(r"(?:[A-Za-z]{3}, )?\d{1,2} [A-Za-z]{3} \d{4} \d\d:\d\d:\d\d (?:GMT|UTC|[+-]\d{4})", value):
            return parsedate_to_datetime(value).date().isoformat()
    except (ValueError, OverflowError):
        return None
    return None


def _candidates(body: bytearray) -> list[SearchCandidate]:
    payload = json.loads(body)
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        raise ValueError("Missing results")
    candidates = []
    for item in payload["results"][:_LIMIT]:
        if not isinstance(item, dict):
            continue
        try:
            candidate = SearchCandidate(
                url=item.get("url"),
                title=item.get("title"),
                snippet=item.get("content"),
                relevance_score=item.get("score"),
                date=_provider_day(item.get("published_date")),
            )
        except ValueError:
            continue
        candidates.append(candidate)
    if payload["results"] and not candidates:
        raise ValueError("No valid candidates")
    return candidates


class TavilyProvider:
    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None):
        self._transport = transport

    async def search(
        self, query: str, *, search_url: str | None
    ) -> list[SearchCandidate] | ErrorReply:
        if search_url is not None:
            return unsupported()
        # server.py loads .env after importing routes. Read the key only when needed.
        key = os.getenv("TAVILY_API_KEY", "").strip()
        if not key:
            return unsupported()

        try:
            budget = deadline.current.get(None)
            seconds = min(_TIMEOUT, budget.remaining()) if budget else _TIMEOUT
            async with asyncio.timeout(seconds):
                target = await validate_destination(_ENDPOINT)
                # Pin the connection while retaining the API hostname for TLS and HTTP.
                url = target.url.copy_with(host=target.addresses[0])
                headers = {
                    "Host": target.url.host,
                    "Authorization": f"Bearer {key}",
                    "Accept-Encoding": "identity",
                }
                payload = {
                    "query": query,
                    "search_depth": "basic",
                    "max_results": _LIMIT,
                    "include_raw_content": False,
                    "include_answer": False,
                    "include_published_date": True,
                }
                async with httpx.AsyncClient(
                    transport=self._transport, timeout=seconds,
                    trust_env=False, follow_redirects=False,
                ) as client:
                    async with client.stream(
                        "POST", url, headers=headers, json=payload,
                        extensions={"sni_hostname": target.url.host},
                    ) as response:
                        if response.status_code in (401, 403) or response.is_redirect:
                            raise Blocked
                        if response.status_code == 429:
                            return _failure("Public search rate limited")
                        if response.status_code != 200:
                            return _failure("Public search failed")
                        if response.headers.get("content-encoding", "identity").lower() != "identity":
                            return _failure("Unexpected search response encoding")
                        body = bytearray()
                        async for chunk in response.aiter_bytes():
                            if len(body) + len(chunk) > _MAX_BYTES:
                                return _failure("Search response too large")
                            body.extend(chunk)
                return _candidates(body)
        except Blocked:
            return ErrorReply(error=Error(code="blocked", message="Public search blocked"))
        except (TimeoutError, httpx.TimeoutException):
            return _failure("Public search timed out")
        except (httpx.HTTPError, OSError, ValueError, RecursionError):
            return _failure("Public search failed")
