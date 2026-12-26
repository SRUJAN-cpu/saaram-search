"""Read the best candidates before listing them: drop pages that refuse access, and prefer pages
whose own text answers the query. Pages read here stay in the snapshot cache, so /inspect is quick."""
import asyncio
import re
import time
from dataclasses import dataclass, replace
from datetime import date, datetime, timezone
from urllib.parse import unquote, urlsplit

from app.context import focus
from app.context import service as context
from app.contracts import Result
from app.core import deadline
from app.retrieval.ranking import freshness_signal, historical
from app.retrieval.roles import Intent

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
LIFE = re.compile(r"\([^()]{0,80}\b1[0-9]\d\d ?[–-] ?[^()]{0,30}\d{4}[^()]{0,40}\)[^.]{0,40}\b(?:was|is) an? ")
RULING = re.compile(r"\bdelivered the opinion of the court\b|\bopinion of the court\b|"
                    r"\bbefore\b.{5,120}\bcircuit judges?\b|\bsyllabus\b", re.I | re.S)
BUSY = asyncio.Semaphore(12)
_running: set[asyncio.Task] = set()  # pages still loading may finish and be cached


@dataclass(frozen=True)
class Found:
    result: Result
    relevance: float
    snippet: str = ""
    note: float = 0.0  # trust learnt from reading the page, 0 when nothing was
    passage: str = ""
    window: int | None = None
    freshness_weight: float = 0.0
    intent: Intent | None = None
    passage_weight: float = 0.0
    need: str = ""

    def official(self, query: str) -> bool:
        """The host is named after what is asked about, or is a government or court."""
        host = (urlsplit(self.result.url).hostname or "").lower()
        name = re.sub(r"\.(?:com|co|org|net|gov|ac|edu)(?=\.\w\w$)", "", host).split(".")
        name = name[-2] if len(name) > 1 else ""
        asked = {w for w in re.findall(r"\w+", query.casefold()) if w not in focus.STOP}
        if name == "rfc-editor" and "rfc" in asked or name in ("amazon", "awsstatic") and "aws" in asked and not (
                host.startswith("builder.") or "community" in host):
            return True
        if name in ("nobelprize", "nobel") and "nobel" in asked:
            return True
        return host.endswith(".gov") or name in asked or any(
            name.startswith(word) and SITE_OF.fullmatch(name[len(word):]) for word in asked)

    def trust(self, query: str) -> float:
        if WEAK.search(urlsplit(self.result.url).hostname or ""):
            return min(self.result.trust, .3)
        if self.note:
            return self.note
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


# ruby-lang, djangoproject, nobelprize: the thing itself. Not patentcourt or cloudchipr.
SITE_OF = re.compile(r"-?(?:s|lang|language|project|foundation|prize|docs?|inc|corp|hq|sql|status|software|js|io)")
# Drafts, mirrors and the pages of an older version than the one that is asked about.
COPY = re.compile(r"//(?:www\d|draft|staging|beta|dev-?docs|mirror)\.|/draft/", re.I)
OLD = re.compile(r"/docs?/v?(\d+(?:\.\d+)*)/")
FOREIGN = re.compile(r"[?&]hl=(?!en)|//[^/]+/(?:[a-z]{2}[-_][a-z]{2}|[a-z]{2})/", re.I)
ENGLISH = re.compile(r"//[^/]+/(?:en(?:-[a-z]{2})?|us|uk)/", re.I)


def reading(snapshot, query: str) -> float:
    text = " ".join(piece.content for piece in snapshot.document.pieces)[:20000]
    if SPONSORED.search(text) or (SUPERSEDED.search(text[:3000]) and not historical(query, datetime.now(timezone.utc).date())):
        return .2
    return .7 if OWN_TEST.search(text) else 0.0


def judge(snapshot, found: Found, query: str) -> tuple[float, str] | None:
    """(score, its best passage), or None when the page is no use to a reader without an account."""
    pieces = snapshot.document.pieces
    codes = {warning.code for warning in snapshot.warnings}
    if snapshot.status >= 400 or codes & {"login_required", "not_found"} or not pieces:
        return None
    asked = focus.terms(query)
    short = sum(piece.tokens for piece in pieces) < 40
    if short and share(" ".join(p.content for p in pieces), asked) < .5:
        return None
    best, _ = focus.outline(pieces, query)
    host = urlsplit(found.result.url)
    head = " ".join([found.result.title, re.sub(r"[/_+.-]", " ", unquote(host.netloc + host.path)),
                     pieces[0].title, pieces[0].content[:700]])
    about = share(head, asked)
    answer = share(f"{best[0].title}\n{best[0].content}", asked) if best else 0.0
    score = .45 * answer + .35 * about
    # A matching title alone is poor citation evidence.
    if asked and best and not share(best[0].content, asked):
        score -= .4
    if focus.CASE.match(query):
        # The ruling itself, not a page or a later case that mentions it.
        name = focus.terms(query[:len(query) - len(focus.CASE.sub("", query))])
        opening = " ".join(piece.content for piece in pieces[:4])[:9000]
        score += .25 * share(f"{head} {opening}", name)
        if WRITES_ABOUT.search(found.result.url):
            score -= .35
        elif RULING.search(opening) and share(opening, name) > .5 and sum(p.tokens for p in pieces) > 1500:
            score += .4
    if best and focus.TABULAR.search(query):
        score += .15 if best[0].kind == "table" else 0 if focus.FIGURE.search(best[0].content) and re.search(
            r"\d,\d{3}", best[0].content) else -.2
    if FOREIGN.search(found.result.url) and not ENGLISH.search(found.result.url) and query.isascii():
        score -= .3
    if COPY.search(found.result.url):
        score -= .15
    if (old := OLD.search(found.result.url)) and re.search(r"\b\d+(?:\.\d+)*\b", query) and not re.search(
            rf"\b{re.escape(old[1])}\b", query):
        score -= .25
    if best and best[0].tokens < 15 and answer < .5:
        score -= .3
    subject = set(focus.terms(re.sub(r"\(.*?\)", "", found.result.title)))
    if "wikipedia.org/wiki/" in found.result.url and subject and subject <= set(asked):
        score += .3  # the article about the very thing that is asked for
    if re.search(r"\bannual report\b|\b10-?K\b", query, re.I) and re.search(
            r"10-?q|[1-4]q[_-]?\d\d|q[1-4]", found.result.url + " " + found.result.title, re.I):
        score -= .4  # a quarterly report
    year, other = (re.search(pattern, text.replace("_", " "), re.I) for pattern, text in (
        (r"(20\d\d) annual report", query),
        (r"annual[ -]?report[ -]?(20\d\d)", f"{found.result.url} {found.result.title}")))
    if year and other and year[1] != other[1]:
        score -= .3
    until = focus.as_of(query)
    if until and best and not focus.begun(best[0].content, until):
        score -= .2  # nothing dated from before the day that is asked about
    text = " ".join(piece.content for piece in pieces)[:20000]
    if SPONSORED.search(text):
        score -= .4
    if SUPERSEDED.search(text[:3000]) and not historical(query, datetime.now(timezone.utc).date()):
        score -= .4
    if re.search(r"\btests?|tested|benchmark|compare", query, re.I) and OWN_TEST.search(text):
        score += .3
    if re.search(r"\bbirth|\bborn\b", query) and best:
        score += .2 * bool(BIRTH.search(best[0].content))
        lead = " ".join(piece.content for piece in pieces[:3])[:1500]
        score += .35 * bool(LIFE.search(lead))  # a page about the person, not one that mentions them
    if query.isascii() and best:
        letters = [c for c in best[0].content if c.isalpha()]
        score -= .3 * (sum(not c.isascii() for c in letters) > .2 * len(letters))
    return score, best[0].content if best else ""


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


def passage_evidence(item: Found, query: str, passage: str, page) -> tuple[float, str, str]:
    """Check a bounded set of sections on a page that covers the subject."""
    fallback = (0.0, "", passage)
    if not item.intent or not item.intent.needs or not item.passage_weight:
        return fallback
    pieces = page.document.pieces
    opening = pieces[0]
    subject = f"{opening.title} {opening.content[:1200]} {passage[:2400]}"
    if share(subject, focus.terms(query)) < .25:
        return fallback

    # Score sections separately. A word in a footer cannot complete a match in the lead.
    sections = [passage[:2400], *(piece.content[:700] for piece in pieces[:8])]
    strongest = fallback
    for text in sections:
        score, hint = item.intent.match(text)
        if item.passage_weight * score > strongest[0]:
            strongest = (item.passage_weight * score, hint, text)
        if score == 1:
            break
    return strongest


def order(query: str, items: list[Found], pages: list, keep_locked: bool = False,
          stop: float = float("inf")) -> list[tuple[float, Found]]:
    """pages: a snapshot, None for not known in time, False for unreadable. No page is judged after `stop`."""
    good, poor = [], []
    today = datetime.now(timezone.utc).date()
    for place, (item, page) in enumerate(zip(items, pages)):
        base = item.relevance
        if page and page.status < 400 and page.document.date:
            item = replace(item, result=item.result.model_copy(update={"date": page.document.date}))
        age, _ = freshness_signal(item.result.date, today, item.window)
        base += age * item.freshness_weight
        if page and item.window and any(w.code == "outdated" for w in page.warnings):
            base -= 2 * item.freshness_weight
        if WEAK.search(urlsplit(item.result.url).hostname or "") or re.search(
                r"/(?:Talk|User|Draft|User_talk):", item.result.url):
            base -= .3
        elif item.official(query):
            base += .15
        if page is None or page and (page.size > HUGE or time.monotonic() > stop):
            asked = focus.terms(query)
            guess = .3 * share(f"{item.result.title}\n{item.snippet}", asked)
            if "tile.loc.gov" in item.result.url and focus.US_CITED.search(query):
                guess = .9  # the official text, only too long to read in time
            good.append((base + guess, -place, item))
        elif page is False or (fit := judge(page, item, query)) is None:
            poor.append((base, -place, item))
        else:
            bonus, need, evidence = passage_evidence(item, query, fit[1], page)
            checked = replace(item, note=reading(page, query), passage=evidence, need=need)
            good.append((base + fit[0] + bonus, -place, checked))
    chosen = sorted(good, key=lambda row: row[:2], reverse=True)
    if keep_locked or not chosen:
        chosen += sorted(poor, key=lambda row: row[:2], reverse=True)
    seen, kept = set(), []
    for score, place, item in chosen:  # mirrors and other addresses of one page
        key = item.passage or item.result.url
        if key not in seen:
            seen.add(key)
            kept.append((score, item))
    return kept
