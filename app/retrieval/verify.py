"""Read the best candidates before listing them: drop pages that refuse access, and prefer pages
whose own text answers the query. Pages read here stay in the snapshot cache, so /inspect is quick."""
import asyncio
import re
import time
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

from app.context import focus
from app.context import service as context
from app.contracts import Result
from app.core import deadline

CHECKED = 10          # candidates read per request
SECONDS = 7.0
HUGE = 3_000_000     # bytes of text; judging such a page takes too long
RESERVE_SECONDS = 6.0  # for judging the pages and replying
# Posts, homework answers and uploads: rarely the source of a fact.
WEAK = re.compile(r"(?:^|\.)(?:linkedin|youtube|facebook|instagram|threads|reddit|quora|scribd|chegg|brainly|"
                  r"coursehero|studocu|numerade|cliffsnotes|collegesidekick|huggingface|pinterest|tiktok|x|"
                  r"twitter|medium|soapoperanetwork)\.\w+(?:\.\w+)?$")
# Lists that rank products for a commission, or that give no evidence of their own.
SPONSORED = re.compile(r"\bwe (?:may )?earn (?:a |an )?(?:affiliate )?commissions?\b|\baffiliate (?:links?|commissions?)\b|"
                       r"\bsponsored (?:post|content)\b", re.I)
OWN_TEST = re.compile(r"\bI (?:ran|tested|measured|counted|benchmarked|timed)\b|\bwe (?:ran|measured|benchmarked|timed)\b", re.I)
SUPERSEDED = re.compile(r"\bis not updated\b|\b(?:superseded|replaced) by\b|\bno longer (?:in force|current|maintained)\b", re.I)
WRITES_ABOUT = re.compile(r"DocketPDF|amicus|petition|/brief|lawreview|law-review|viewcontent|casebrief|/wex/|summary/", re.I)
BIRTH = re.compile(r"\bborn\b[^.]{0,80}\b1[0-9]\d\d\b|\([^()]{0,60}\b1[0-9]\d\d ?[–-] ?(?:[^()]{0,30}\b[12]\d\d\d)?")
RULING = re.compile(r"\bdelivered the opinion of the court\b|\bopinion of the court\b|"
                    r"\bbefore\b.{5,120}\bcircuit judges?\b|\bsyllabus\b", re.I | re.S)
BUSY = asyncio.Semaphore(12)
_running: set[asyncio.Task] = set()  # pages still loading may finish and be cached


@dataclass(frozen=True)
class Found:
    result: Result
    relevance: float
    snippet: str = ""

    def official(self, query: str) -> bool:
        """The host is named after what is asked about, or is a government or court."""
        host = (urlsplit(self.result.url).hostname or "").lower()
        name = re.sub(r"\.(?:com|co|org|net|gov|ac|edu)(?=\.\w\w$)", "", host).split(".")
        name = name[-2] if len(name) > 1 else ""
        asked = {w for w in re.findall(r"\w+", query.casefold()) if w not in focus.STOP}
        return host.endswith(".gov") or name in asked or any(
            len(word) >= 5 and name.startswith(word) and len(name) - len(word) <= 9 for word in asked)

    def trust(self, query: str) -> float:
        if WEAK.search(urlsplit(self.result.url).hostname or ""):
            return min(self.result.trust, .3)
        return max(self.result.trust, .85) if self.official(query) else self.result.trust


def share(text: str, asked: list[str]) -> float:
    """How much of the query, as words and neighbouring pairs, the text holds. 0 to 1."""
    if not asked:
        return 0.0
    there = focus.terms(text)
    words, pairs = set(there), set(zip(there, there[1:]))
    wanted, joined = set(asked), set(zip(asked, asked[1:]))
    return (sum(t in words for t in wanted) + .7 * sum(p in pairs for p in joined)) / (
        len(wanted) + .7 * len(joined))


def judge(snapshot, found: Found, query: str) -> float | None:
    """None when the page is no use to a reader without an account."""
    pieces = snapshot.document.pieces
    codes = {warning.code for warning in snapshot.warnings}
    if snapshot.status >= 400 or codes & {"login_required", "not_found"} or sum(
            piece.tokens for piece in pieces) < 40:
        return None
    asked = focus.terms(query)
    best, _ = focus.outline(pieces, query)
    host = urlsplit(found.result.url)
    head = " ".join([found.result.title, re.sub(r"[/_+.-]", " ", unquote(host.netloc + host.path)),
                     pieces[0].title, pieces[0].content[:700]])
    about = share(head, asked)
    answer = share(f"{best[0].title}\n{best[0].content}", asked) if best else 0.0
    score = .45 * answer + .35 * about
    if focus.CASE.match(query):
        # The ruling itself, not a page or a later case that mentions it.
        name = focus.terms(query[:len(query) - len(focus.CASE.sub("", query))])
        opening = " ".join(piece.content for piece in pieces[:4])[:9000]
        score += .25 * share(f"{head} {opening}", name)
        if WRITES_ABOUT.search(found.result.url):
            score -= .35
        elif RULING.search(opening) and share(opening, name) > .5 and sum(p.tokens for p in pieces) > 1500:
            score += .4
    if best and focus.TABULAR.search(query) and best[0].kind == "table":
        score += .15
    text = " ".join(piece.content for piece in pieces)[:20000]
    if SPONSORED.search(text):
        score -= .4
    if SUPERSEDED.search(text[:3000]):
        score -= .4
    if re.search(r"\btests?|tested|benchmark|compare", query, re.I) and OWN_TEST.search(text):
        score += .3
    if re.search(r"\bbirth|\bborn\b", query) and best:
        score += .2 * bool(BIRTH.search(best[0].content))
    if query.isascii() and best:
        letters = [c for c in best[0].content if c.isalpha()]
        score -= .3 * (sum(not c.isascii() for c in letters) > .2 * len(letters))
    return score


async def read(url: str):
    async with BUSY:
        try:
            return await context.load(url, scripts=False)
        except Exception:  # any refusal only means that this page is not a good source
            return False


async def verify(query: str, candidates: list[Found], *, keep_locked: bool = False) -> list[tuple[float, Found]]:
    """Best first. Unusable pages are left out unless nothing else is left."""
    first = candidates[:CHECKED]
    if deadline.current.get(None) is None:  # outside a request there is no time budget to spend
        return await asyncio.to_thread(order, query, first, [None] * len(first), keep_locked)
    tasks = [asyncio.create_task(read(item.result.url)) for item in first]
    for task in tasks:
        _running.add(task)
        task.add_done_callback(_running.discard)
    if tasks:
        limit = min(SECONDS, max(0.0, deadline.current.get().remaining() - RESERVE_SECONDS))
        await asyncio.wait(tasks, timeout=limit)
    return await asyncio.to_thread(order, query, first, [
        task.result() if task.done() and not task.cancelled() else None for task in tasks], keep_locked,
        time.monotonic() + max(0.0, deadline.current.get().remaining() - 3))


def order(query: str, items: list[Found], pages: list, keep_locked: bool = False,
          stop: float = float("inf")) -> list[tuple[float, Found]]:
    """pages: a snapshot, None for not known in time, False for unreadable. No page is judged after `stop`."""
    good, poor = [], []
    for place, (item, page) in enumerate(zip(items, pages)):
        base = item.relevance
        if WEAK.search(urlsplit(item.result.url).hostname or "") or re.search(
                r"/(?:Talk|User|Draft|User_talk):", item.result.url):
            base -= .3
        elif item.official(query):
            base += .15
        if page is None or page and (page.size > HUGE or time.monotonic() > stop):
            asked = focus.terms(query)
            guess = .3 * share(f"{item.result.title}\n{item.snippet}", asked)
            good.append((base + guess, -place, item))
        elif page is False or (fit := judge(page, item, query)) is None:
            poor.append((base, -place, item))
        else:
            good.append((base + fit, -place, item))
    chosen = sorted(good, key=lambda row: row[:2], reverse=True)
    if keep_locked or not chosen:
        chosen += sorted(poor, key=lambda row: row[:2], reverse=True)
    return [(score, item) for score, _, item in chosen]
