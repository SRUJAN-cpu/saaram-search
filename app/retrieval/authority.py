"""Bounded source evidence from visible page text. No query or provider score."""
import re
from collections import Counter
from dataclasses import dataclass
from urllib.parse import urlsplit

from app.context.slicing import Document

LIMIT = 20_000
SPONSORED = re.compile(
    r"\bwe (?:may )?earn (?:a |an )?(?:affiliate )?commissions?\b|\baffiliate (?:links?|commissions?)\b|"
    r"\bsponsored (?:post|content)\b", re.I)
PROMISE = re.compile(r"\b(?:scientifically proven|guaranteed results?|best ever|miracle cure|"
                     r"100% guaranteed|experts agree|risk.free|unbeatable|proven to work)\b", re.I)
PITCH = re.compile(r"\b(?:buy now|click here|limited time|top \d+|best deals?|order now|"
                   r"exclusive offer|discount code|don't miss)\b", re.I)
NOTICE = re.compile(r"\b(?:notice|bulletin|directive|ordinance|advisory|order)\b", re.I)
ISSUER = re.compile(r"\b(?:issued|signed|published|authorized) by\s+[\w-]+(?:\s+[\w-]+){0,5}", re.I)
DOCS = re.compile(r"\b(?:documentation|developer guide|api reference|reference manual|release notes)\b", re.I)
METHOD = re.compile(r"\b(?:we|i) (?:measured|tested|ran|benchmarked|timed|surveyed|collected|randomized)\b", re.I)
DATA = re.compile(r"\b\d+(?:\.\d+)?(?:%(?!\s*(?:off|discount|saving|guaranteed))|\s*(?:ms|seconds?|samples?|participants?|trials?|"
                  r"observations?|patients?|runs?|jobs?|requests?|devices?|respondents?)\b)|\bn\s*=\s*\d+", re.I)
OBSERVATION = re.compile(r"\bfor (?:a|one|two|three|several|\d+) (?:hours?|days?|weeks?|months?)\b"
                         r".{0,100}\b(?:counted|recorded|logged|tracked)\b", re.I)
PAPER = re.compile(r"\b(?:abstract|original research|research article)\b", re.I)
IDENTIFIER = re.compile(r"\b10\.\d{4,9}/[\w./-]+|\b(?:report|publication) (?:no\.? |number )?[\w-]*\d", re.I)
WORD = re.compile(r"\w+")
SITE_SUFFIX = re.compile(r"-?(?:s|lang|language|project|foundation|docs?|inc|corp|hq|software|js|io)")


def named_site(url: str, heading: str) -> bool:
    """A host and publisher name agree. This alone earns no trust."""
    host = (urlsplit(url).hostname or "").lower().split(".")
    if len(host) < 2:
        return False
    name = host[-3] if len(host) > 2 and host[-2] in ("co", "com", "org", "gov", "ac") else host[-2]
    return any(name == word or (name.startswith(word) and SITE_SUFFIX.fullmatch(name[len(word):]))
               for word in WORD.findall(heading.casefold()) if len(word) >= 2)


@dataclass(frozen=True)
class Evidence:
    trust: float
    reason: str
    phrases: frozenset[tuple[str, ...]] = frozenset()
    figures: tuple[str, ...] = ()
    negations: int = 0

    def duplicate(self, other: "Evidence") -> bool:
        # A changed figure can be the very distinction the reader needs.
        if not self.phrases or not other.phrases or self.figures != other.figures or self.negations != other.negations:
            return False
        shared = len(self.phrases & other.phrases)
        return shared >= .8 * max(len(self.phrases), len(other.phrases))


def assess(document: Document, url: str, prior: float = .5) -> Evidence:
    parts, remaining = [], LIMIT
    for piece in document.pieces:
        if remaining <= 0:
            break
        if piece.kind == "section":
            parts.append(piece.content[:remaining])
            remaining -= len(parts[-1]) + 1
    text = "\n".join(parts)
    lead = text[:2400]
    heading = document.pieces[0].title if document.pieces else ""
    reasons = ["configured host rating"] if prior != .5 else []
    trust = prior
    issuer = ISSUER.search(lead)
    if (NOTICE.search(lead) and issuer and not PITCH.search(lead) and
            (named_site(url, issuer[0]) or re.search(r"\b(?:effective|issued on)\s+\d", lead, re.I))):
        trust += .31
        reasons.append("notice with named issuer")
    if (DOCS.search(heading) and named_site(url, heading)
            and re.search(r"\b(?:our API|version \d|parameters?|endpoints?|installation|changelog)\b", text, re.I)):
        trust += .26
        reasons.append("publisher-matched documentation")
    # Keep methods and outcomes local so an unrelated sale percentage
    # elsewhere on the page cannot turn a review into a study.
    measured = observed = False
    for method in METHOD.finditer(text):
        nearby = text[method.start():method.end() + 320]
        if DATA.search(nearby):
            measured = True
            break
        if OBSERVATION.search(nearby):
            observed = True
    paper = (PAPER.search(lead) and IDENTIFIER.search(text)
             and re.search(r"\bmethods?\b", text, re.I) and re.search(r"\bresults?\b", text, re.I))
    if measured or paper:
        trust += .32
        reasons.append("measured study with figures" if measured else "publication ID, methods and results")
    elif observed:
        trust += .24
        reasons.append("test duration and observations")

    words = WORD.findall(text.casefold())
    counts = Counter(zip(words, words[1:], words[2:]))
    # Check dense repeated phrases within paragraphs, ignoring repeated headers
    # and standalone boilerplate shared by separate sections.
    repeated = False
    for line in text.splitlines():
        tokens = WORD.findall(line.casefold())
        if len(tokens) >= 18:
            local_counts = Counter(zip(tokens, tokens[1:], tokens[2:]))
            if max(local_counts.values()) >= max(4, len(tokens) / 12):
                repeated = True
                break
    if repeated or (PITCH.search(text) and len(words) >= 24 and len(counts) < len(words) * .5):
        trust -= .36
        reasons.append("dense phrase repetition")
    if SPONSORED.search(text):
        trust -= .28
        reasons.append("affiliate or sponsored disclosure")
    if PROMISE.search(text) and not (measured or paper or IDENTIFIER.search(text)):
        trust -= .28 if PITCH.search(text) else .15
        reasons.append("promotional claim without visible support")
    # Avoid merging long pages based only on a common introduction.
    phrases = frozenset()
    if remaining > 0 and len(counts) >= 25 and len(parts) == len(document.pieces):
        phrases = frozenset(zip(words, words[1:], words[2:], words[3:], words[4:]))
    figures = tuple(re.findall(r"[+−-]?\d+(?:[.,]\d+)*%?", text))
    return Evidence(round(max(0, min(1, trust)), 2), ", ".join(reasons) or "neutral source evidence",
                    phrases, figures, sum(w in {"no", "not", "never", "without", "cannot"} for w in words))
