"""Deterministic ranking of metadata only. No page requests or model calls."""
import os
import re
from datetime import date, datetime, timezone
from typing import Annotated
from urllib.parse import unquote_plus, urlsplit

from pydantic import Field

from app.context import temporal
from app.contracts import FindReply, FindRequest, Model, Result
from app.core.config import LIMITS
from app.retrieval.discovery import SearchCandidate
from app.retrieval.roles import Intent, intent_for
from app.retrieval.selection import complements

Unit = Annotated[float, Field(ge=0, le=1)]


class RankingConfig(Model):
    authority_weight: Unit = 0.2
    freshness_weight: Unit = 0.1
    role_title_weight: Unit = 0.12
    role_snippet_weight: Unit = 0.08
    role_passage_weight: Unit = 0.24
    recent_days: int = Field(default=90, gt=0)
    authority_by_host: dict[str, Unit] = Field(default_factory=dict)

    @classmethod
    def from_env(cls):
        return cls.model_validate_json(os.getenv("SAARAM_RANKING_JSON", "{}"))


def _identity(url: str):
    parts = urlsplit(url)
    # Keep path case, repeated parameters, query order and client-side routes.
    params = []
    for pair in parts.query.split("&"):
        key = unquote_plus(pair.partition("=")[0]).casefold()
        if key.startswith("utm_") or key in {"gclid", "fbclid", "msclkid"}:
            continue
        if pair:
            params.append(pair)
    fragment = parts.fragment if parts.fragment.startswith(("/", "!")) else ""
    port = parts.port or (443 if parts.scheme == "https" else 80)
    return (parts.scheme, parts.hostname, port, parts.path or "/", tuple(params), fragment)


def _mirror(item: SearchCandidate):
    title = " ".join((item.title or "").casefold().split())
    text = " ".join((item.snippet or "").casefold().split())
    if title and len(text) >= 80:
        return title, text, item.date
    return None


def _authority(host: str, config: RankingConfig) -> tuple[float, str]:
    if host in config.authority_by_host:
        return config.authority_by_host[host], "Configured host rating"
    return 0.5, "Unrated host, neutral trust"


_HISTORY = re.compile(
    r"\b(?:histor(?:y|ic|ical|ically)|archiv(?:e|es|ed|al)|legacy|original|previous|"
    r"older|vintage|as[- ]of|back in|last year|before|at the time|(?:version |v)\d+(?:\.\d+)*)\b",
    re.I,
)


def historical(query: str, today: date) -> bool:
    years = re.findall(r"\b(1\d{3}|20\d{2})s?\b", query, re.I)
    return bool(_HISTORY.search(query)) or any(int(year) < today.year for year in years)


def age_window(request: FindRequest, today: date, config: RankingConfig) -> int | None:
    query = request.query
    if historical(query, today):
        return None
    if request.freshness:
        return request.freshness.max_age_days
    if re.search(r"\b(latest|current|recent|today|newest|updated)\b", query, re.I):
        return config.recent_days
    return None


def freshness_signal(day: str | None, today: date, window: int | None) -> tuple[int, str]:
    if day is None:
        return 0, "Date unknown"
    evidence = f"Provider date {day}"
    if window is None:
        return 0, evidence
    age = (today - date.fromisoformat(day)).days
    if age < 0:
        return 0, evidence + " (future date)"
    if age <= window:
        return 1, evidence + " (within age window)"
    return -1, evidence + " (outside age window)"


def role_evidence(
    item: SearchCandidate, role: Intent, config: RankingConfig,
) -> tuple[float, str]:
    title = role.evidence(item.title)
    snippet = role.evidence(item.snippet)
    bonus = config.role_title_weight * title + config.role_snippet_weight * snippet
    if not bonus:
        return 0.0, ""
    return bonus, f". Role coverage {title:.0%} in title, {snippet:.0%} in snippet"


def rank(
    request: FindRequest, candidates: list[SearchCandidate], *,
    config: RankingConfig, today: date | None = None,
) -> FindReply:
    today = today or datetime.now(timezone.utc).date()
    window = age_window(request, today, config)
    terms = set(re.findall(r"\w+", request.query.casefold()))
    role = intent_for(request.role)
    signals = [role_evidence(item, role, config) for item in candidates]
    # A 1.0 vs 0.5 position gap would swamp even a full role match. Reduce it
    # only when role evidence differentiates otherwise unscored candidates.
    ordinal_only = all(item.relevance_score is None for item in candidates)
    different_matches = len({bonus for bonus, _ in signals}) > 1
    position_weight = 0.05 if ordinal_only and different_matches else 1.0
    target = temporal.cutoff(request.query, today)
    ranked = []
    for position, item in enumerate(candidates, start=1):
        bonus, role_reason = signals[position - 1]
        host = urlsplit(item.url).hostname or ""
        trust, authority = _authority(host, config)
        freshness, timing = freshness_signal(item.date, today, window)
        relevance = item.relevance_score
        if relevance is None:
            relevance = position_weight / position
            evidence = f"Provider position {position}"
        else:
            label = "Search term coverage" if request.source else "Provider relevance"
            evidence = f"{label} {relevance:.3f}"
        score = (relevance + config.authority_weight * (trust - 0.5)
                 + config.freshness_weight * freshness + bonus)
        metadata = f"{item.title or ''} {item.snippet or ''}".casefold()
        status = temporal.timing(metadata, target)
        score += status.score + .4 * temporal.version_match(request.query, item.title or "")
        if status.reason:
            timing += f". {status.reason}"
        matches = terms.intersection(re.findall(r"\w+", metadata))
        if matches:
            evidence += f". Title or snippet matches {len(matches)}/{len(terms)} query terms"
        result = Result(
            url=item.url, title=((item.title or "").strip() or host)[:512],
            date=item.date, trust=trust, why=f"{evidence}{role_reason}. {authority}. {timing}.",
        )
        ranked.append((score, item, result))

    # Sort first so a weaker duplicate cannot hide stronger evidence. Ties are stable.
    seen_urls = set()
    seen_mirrors = set()
    reply = FindReply(results=[])
    ranked.sort(key=lambda row: row[0], reverse=True)
    unique = []
    for _, item, result in ranked:
        identity = _identity(item.url)
        mirror = _mirror(item)
        if identity in seen_urls or (mirror and mirror in seen_mirrors):
            continue
        unique.append((item, result))
        seen_urls.add(identity)
        if mirror:
            seen_mirrors.add(mirror)
    # Reserve complementary candidates before verification, after deduplication.
    picks = complements(request.query, [
        f"{item.title or ''} {item.snippet or ''}" for item, _ in unique
    ])
    order = [0, *picks] if unique else []
    order.extend(i for i in range(1, len(unique)) if i not in picks)
    for i in order:
        trial = FindReply(results=[*reply.results, unique[i][1]])
        if len(trial.model_dump_json().encode("utf-8")) > LIMITS["/find"]:
            continue
        reply = trial
        if len(reply.results) == 10:
            break
    return reply
