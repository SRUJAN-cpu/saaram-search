"""Short, exact excerpts for one query. Pure functions, no I/O.

An excerpt's ID is its slice's ID plus the unit numbers it holds, e.g. table-1a2b~0-2.7, so /open can
rebuild it from the page alone. The text is always the page's own; nothing is reworded.
"""
import math
import re
from collections import Counter
from dataclasses import dataclass, replace

from app.context.slicing import Piece, count_tokens, one_line, shorten

EXCERPT_TOKENS = 220
WHOLE_TOKENS = 340      # slices up to this size are offered whole
MERGED_TOKENS = 380     # a page up to this size is offered as one slice
SMALL_PAGE = 1500       # all slices of a page up to this size are listed, when they are few
MAX_SMALL = 6
MAX_OUTLINE = 2
TITLE_CHARS = 80
TABULAR = re.compile(r"\b(?:balance sheets?|statements? of|medals?|table|standings|rankings?|"
                     r"population|census|total|inventor(?:y|ies)|pric(?:e|es|ing)|paid|costs?|fees?|releases?)\b", re.I)
FIGURE = re.compile(r"(?<![\d.,])(?!(?:1[89]|20)\d\d(?![\d,]))\d")  # any number but a lone year
STOP = frozenset("a an and any are as at be by can did do does for from give had has have how i in into is it "
                 "its last many me most much my of on or our says that the their them these they this those to "
                 "was we were what when where which who whom whose why will with you your".split())
SENTENCE = re.compile(r"(?<=[.!?])[\"”’')\]]*\s+(?=[\"“‘'(\[]?[A-Z0-9])")
ABBREVIATION = re.compile(r"(?:\b(?:v|vs|no|nos|inc|corp|co|mr|mrs|ms|dr|st|u\.s|u\.\ss|f|supp|cir|id|cf|see|art|"
                          r"sec|ed|al|jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)|\b[a-z])\.$", re.I)


CASE = re.compile(r"^.{3,90}?\bv\.? .{3,90}?(?:\(\D{0,20}\d{4}\)|\d+ (?:U\. ?S\.|F\.\S*) \d+)[,:;]?\s*")


def core(query: str) -> str:
    """What to look for inside a page. A case's name and citation choose the page, not the passage."""
    rest = re.sub(r"\b(?:majority|dissenting|concurring) opinion\b", " ", CASE.sub("", query))
    return rest if len(terms(rest)) >= 3 else query


def stem(word: str) -> str:
    """Join related English forms: release, released; orthodox, orthodoxy; politics, political."""
    if len(word) >= 7 and word.isalpha():
        return word[:6]
    for ending in ("ies", "es", "ed", "s"):
        if word.endswith(ending) and len(word) - len(ending) >= 4 and not word.endswith("ss"):
            base = word[:-len(ending)] + ("y" if ending == "ies" else "")
            return base.rstrip("e")
    return word.rstrip("e") if len(word) > 4 else word


def terms(text: str) -> list[str]:
    return [stem(w) for w in re.findall(r"\w+", text.casefold().replace("’", "").replace("'", ""))
            if w not in STOP]


SAME = {"birth": ("born",), "namesake": ("named",), "founded": ("established",)}
MONTHS = {m: i for i, m in enumerate(
    "jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
DATED = re.compile(r"\b(\d{4})-(\d\d)-(\d\d)\b|\b(\d{1,2}) ([A-Z][a-z]{2})[a-z]*\.?,? (\d{4})\b"
                   r"|\b([A-Z][a-z]{2})[a-z]*\.? (\d{1,2}),? (\d{4})\b")
AS_OF = re.compile(r"\bas of ([A-Z]?\w+ \w+,? \w+|\d{4}-\d\d-\d\d)")
BORN = re.compile(r"\bborn\b[^.]{0,80}\b1[0-9]\d\d\b|\((?:[^()]{0,40}\b)?1[0-9]\d\d ?[–-]")
FIRST = re.compile(r"\b(?:initial|first|original)\b", re.I)
HELD = re.compile(r"\b(?:we|court)\b[^.]{0,40}\b(?:hold|holds|held|conclude)\b|\bit is (?:so ordered|unconstitutional)\b", re.I)


def day_in(text: str) -> tuple[int, int, int] | None:
    """The first unambiguous date in the text."""
    for m in DATED.finditer(text):
        if m[1]:
            return int(m[1]), int(m[2]), int(m[3])
        month = MONTHS.get((m[5] or m[7]).lower())
        if month:
            return (int(m[6]), month, int(m[4])) if m[5] else (int(m[9]), month, int(m[8]))
    return None


def as_of(query: str) -> tuple[int, int, int] | None:
    match = AS_OF.search(query)
    return day_in(match[1]) if match else None


def units(content: str) -> list[tuple[int, int]]:
    """(start, end) of each line; long lines are cut into sentences."""
    found, at = [], 0
    for line in content.split("\n"):
        end = at + len(line)
        if line.strip():
            start = at
            if len(line) > 240 and not line.startswith("|"):
                for gap in SENTENCE.finditer(line):
                    if not ABBREVIATION.search(line[start - at:gap.start()][-12:]):
                        found.append((start, at + gap.start() + len(gap[0].rstrip())))
                        start = at + gap.end()
            found.append((start, end))
        at = end + 1
    return found


def is_rows(texts: list[str]) -> bool:
    """Tables, and statements that a PDF gives as short lines of label and numbers."""
    if any(re.match(r"\|(?: --- \|)+$", text) for text in texts[:8]):
        return True
    short = [t for t in texts if len(t) < 140]
    numeric = sum(bool(re.search(r"[A-Za-z].*\d[\d,.]*\)?%?\s*$", t)) for t in short)
    return len(texts) > 8 and len(short) > .8 * len(texts) and numeric > .4 * len(texts)


def head_rows(texts: list[str]) -> int:
    """How many leading units name the table, its units and its columns."""
    for number, text in enumerate(texts[:8]):
        if re.match(r"\|(?: --- \|)+$", text):
            return number + 1
    count = 0
    for text in texts[:7]:
        if re.search(r"[A-Za-z].*\s\$?\(?\d{1,3}(?:,\d{3})+|[A-Za-z].*\s\d+(?:\s+\d+){2,}", text):
            break
        count += 1
    return min(count, 6)


@dataclass(frozen=True)
class Weights:
    word: dict
    pair: dict
    until: tuple | None = None  # "as of" date in the query: later rows do not count
    first: bool = False         # the query asks for initial releases
    ruling: bool = False
    birth: bool = False


def weigh(pieces, query: str) -> Weights:
    """Rarer on this page means more telling. Neighbouring query words count as phrases."""
    asked = terms(query)
    asked += [stem(w) for word, others in SAME.items() if stem(word) in asked for w in others]
    words, pairs = Counter(), Counter()
    for piece in pieces:
        there = terms(f"{piece.title}\n{piece.content}")
        words.update(set(there))
        pairs.update(set(zip(there, there[1:])))
    size = len(pieces) + 1
    word = {t: math.log(1 + size / (.5 + words[t])) ** 1.3 for t in set(asked) if words[t]}
    pair = {p: math.log(1 + size / (.5 + pairs[p])) ** 1.3
            for p in set(zip(asked, asked[1:])) if pairs[p]}
    return Weights(word, pair, as_of(query), bool(FIRST.search(query)))


def value(found: list[str], weights: Weights) -> float:
    return (sum(weights.word[t] for t in set(found) if t in weights.word)
            + 1.2 * sum(weights.pair[p] for p in set(zip(found, found[1:])) if p in weights.pair))


def row_fit(text: str, weights: Weights) -> float:
    """A row fits when its own label is what was asked for, and it has figures."""
    label = terms(re.sub(r"\d[\d,.]*", " ", text.partition(" | ")[0] if text.startswith("| ") and
                         re.search(r"[A-Za-z]{2}", text.partition(" | ")[0]) else text))
    if not label:
        return .3
    known = sum(t in weights.word for t in label) / len(label)
    return (.3 + .7 * known) * ((1.7 if known == 1 else 1.2) if FIGURE.search(text) else .35)


def up_to(texts: list[str], scores: list[float], weights: Weights) -> list[float]:
    """For "newest as of a date": the newest dated rows up to that day, first releases if asked."""
    days = [day_in(text) for text in texts]
    known = sorted({day for day, text in zip(days, texts) if day and day <= weights.until and (
        not weights.first or START.search(text))}, reverse=True)[:6]
    if not known:
        return scores
    return [0.0 if day and day > weights.until else
            score + 12 - known.index(day) if day in known and (not weights.first or START.search(text))
            else score * .5 for text, day, score in zip(texts, days, scores)]


START = re.compile(r"(?<![\d.])\d+\.\d+(?:\.0)?(?![\d.]*\d)")  # 3.4 or 3.4.0, not 3.4.1


def spec(numbers: list[int]) -> str:
    runs = []
    for number in numbers:
        if runs and number == runs[-1][1] + 1:
            runs[-1][1] = number
        else:
            runs.append([number, number])
    return ".".join(str(a) if a == b else f"{a}-{b}" for a, b in runs)


def cut(piece: Piece, chosen: str) -> Piece | None:
    """The excerpt an ID names, or None when it does not fit this slice."""
    if not re.fullmatch(r"\d{1,5}(?:-\d{1,5})?(?:\.\d{1,5}(?:-\d{1,5})?){0,30}", chosen):
        return None
    spans, parts, last = units(piece.content), [], -1
    for run in chosen.split("."):
        first, _, final = run.partition("-")
        first, final = int(first), int(final or first)
        if not last < first <= final < len(spans):
            return None
        parts.append(piece.content[spans[first][0]:spans[final][1]])
        last = final
    content = "\n".join(parts)
    return replace(piece, slice_id=f"{piece.slice_id}~{chosen}", content=content,
                   tokens=count_tokens(content))


def excerpt(piece: Piece, weights: Weights) -> tuple[float, Piece]:
    """(score, best short part). The score is comparable between slices of one page."""
    texts = [piece.content[a:b] for a, b in units(piece.content)]
    title = value(terms(piece.title), weights)
    if not texts:
        return 0.0, piece
    found = [terms(text) for text in texts]
    size = [count_tokens(text) + 1 for text in texts]
    rows = is_rows(texts)
    if piece.tokens <= WHOLE_TOKENS and not rows:
        words = [t for text in found for t in text]
        return value(words, weights) + .35 * title, piece

    if rows:
        head = head_rows(texts)
        while head and sum(size[:head]) > EXCERPT_TOKENS * .6:
            head -= 1
        room = EXCERPT_TOKENS - sum(size[:head])
        scores = [value(words, weights) * row_fit(text, weights) for words, text in zip(found, texts)]
        if weights.until:
            scores = up_to(texts, scores, weights)
        keep, covered = [], Counter()
        for i in sorted(range(head, len(texts)), key=lambda i: (-scores[i], i)):
            if scores[i] <= 0 or keep and scores[i] < .3 * scores[keep[0]]:
                break
            if size[i] <= room:
                keep.append(i)
                room -= size[i]
                covered.update(found[i])
        # Rows right around the best match show what it belongs to.
        for i in ([keep[0] - 1, keep[0] + 1] if keep else range(head, len(texts))):
            if head <= i < len(texts) and i not in keep and size[i] <= room:
                keep.append(i)
                room -= size[i]
        numbers = sorted({*range(head), *keep})
        best = sorted((scores[i] for i in keep), reverse=True)
        top = value([t for i in range(head) for t in found[i]], weights)
        score = 1.2 * sum(best[:1]) + .5 * sum(best[1:3]) + .5 * top
        if piece.tokens <= WHOLE_TOKENS:
            return score + .35 * title, piece
    else:
        best, numbers = (-1.0, 0), [0]
        for start in range(len(texts)):
            used, words = 0, []
            for end in range(start, len(texts)):
                if used + size[end] > EXCERPT_TOKENS and used:
                    break
                used += size[end]
                words += found[end]
                mark = value(words, weights)
                if weights.birth and any(BORN.search(texts[i]) for i in range(start, end + 1)):
                    mark = mark * 1.3 + 4
                if weights.ruling and any(HELD.search(texts[i]) for i in range(start, end + 1)):
                    mark *= 1.15
                if (mark, -used) > best:
                    best, numbers = (mark, -used), list(range(start, end + 1))
        # Use what is left of the budget on the sentences around it.
        used = sum(size[i] for i in numbers)
        grew = True
        while grew:
            grew = False
            for i in (numbers[-1] + 1, numbers[0] - 1):
                if 0 <= i < len(texts) and used + size[i] <= EXCERPT_TOKENS * .8:
                    numbers = sorted([*numbers, i])
                    used += size[i]
                    grew = True
        score = best[0]
    part = cut(piece, spec(numbers)) if len(numbers) < len(texts) else None
    return score + .35 * title, part or piece


def outline(pieces: tuple[Piece, ...], query: str, complete: bool = False) -> tuple[list[Piece], bool]:
    """Best first, and whether anything was left out. With complete=True a small page is not shortened."""
    ruling = bool(CASE.match(query))
    query = core(query)
    weights = replace(weigh(pieces, query), ruling=ruling,
                      birth=bool(re.search(r"\bbirth|\bborn\b", query)))
    small = sum(piece.tokens for piece in pieces) <= SMALL_PAGE
    tabular = bool(TABULAR.search(query))
    scored = []
    for place, piece in enumerate(pieces):
        score, part = excerpt(piece, weights)
        if tabular and (piece.kind == "table" or "Page " == piece.title[:5] and is_rows(
                [piece.content[a:b] for a, b in units(piece.content)])):
            score *= 1.9  # figures are asked for, and rows hold them
        scored.append((-score, place, piece if small and complete else part))
    scored.sort(key=lambda row: row[:2])
    ranked = [piece for _, _, piece in scored]
    if small and len(ranked) <= MAX_SMALL:
        return ranked, False
    top = -scored[0][0] if scored else 0
    chosen = [piece for (score, _, _), piece in zip(scored[:MAX_OUTLINE], ranked) if -score >= .35 * top]
    return chosen, True


def short_title(piece: Piece) -> str:
    return shorten(one_line(piece.title), TITLE_CHARS)
