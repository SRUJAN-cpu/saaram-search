"""Short, exact excerpts for one query. Pure functions, no I/O.

An excerpt's ID is its slice's ID plus the unit numbers it holds, e.g. table-1a2b~0-2.7, so /open can
rebuild it from the page alone. The text is always the page's own; nothing is reworded.
"""
import math
import re
from collections import Counter
from dataclasses import dataclass, replace

from app.context import temporal
from app.context.slicing import Piece, count_tokens, one_line, shorten, split_text

EXCERPT_TOKENS = 180
FOCUSED_TOKENS = 80    # avoid cutting already compact evidence
WHOLE_TOKENS = 340      # fallback threshold without a body match
MERGED_TOKENS = 380     # a page up to this size is offered as one slice
SMALL_PAGE = 1500       # all slices of a page up to this size are listed, when they are few
MAX_SMALL = 6
MAX_OUTLINE = 2
TITLE_CHARS = 60
TABULAR = re.compile(r"\b(?:balance sheets?|statements? of|medals?|table|standings|rankings?|"
                     r"population|census|total|inventor(?:y|ies)|pric(?:e|es|ing)|paid|costs?|fees?|releases?)\b", re.I)
SHARE = re.compile(r"\b(?:share|proportion|fraction|ratio|percentage|percent of)\b", re.I)
TOTAL_ROW = re.compile(r"^\s*\|?\s*(?:grand total|total|overall|all (?:regions|areas|categories))\s*\|", re.I)
QUALIFIER = re.compile(r"\b(?:except(?:ions?)?|exempt(?:ions?|ed)?|unless|excluding|only if|"
                       r"does not apply|subject to|provided that|however|waived)\b", re.I)
FIGURE = re.compile(r"(?<![\d.,])(?!(?:1[89]|20)\d\d(?![\d,]))\d")  # any number but a lone year
STOP = frozenset("a an and any are as at be by can did do does for from give had has have how i in into is it "
                 "its last many me most much my of on or our says that the their them these they this those to "
                 "was we were what when where which who whom whose why will with you your".split())
SENTENCE = re.compile(r"(?<=[.!?])[\"”’')\]]*\s+(?=[\"“‘'(\[]?[A-Z0-9])")
ABBREVIATION = re.compile(r"(?:\b(?:v|vs|no|nos|inc|corp|co|mr|mrs|ms|dr|st|u\.s|u\.\ss|f|supp|cir|id|cf|see|art|"
                          r"sec|ed|al|jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)|\b[a-z])\.$", re.I)


CASE = re.compile(r"^.{3,90}?\bv\.? .{3,90}?(?:\(\D{0,20}\d{4}\)|\d+ (?:U\. ?S\.|F\.\S*) \d+)[,:;]?\s*")


# Why somebody asks, not what about.
FILLER = re.compile(r"\b(?:(?:launch|production|readiness|adoption|vendor|architecture) )?(?:review|evaluation|assessment)\b", re.I)
VERSIONS = re.compile(r"\b(?:newest|latest|most recent|releases?|versions?|series)\b", re.I)
OWN_WORDS = re.compile(r"\bwe (?:now |therefore |thus )?(?:hold|conclude)\b", re.I)
SYLLABUS = re.compile(r"\W*Held\s?[:.]")  # the reporter's summary, which is not part of the opinion
US_CITED = re.compile(r"\b\d{1,3} U\. ?S\. \d{1,4}\b")


def core(query: str) -> str:
    """What to look for inside a page. A case's name and citation choose the page, not the passage."""
    query = FILLER.sub(" ", query) if terms(FILLER.sub(" ", query)) else query
    rest = re.sub(r"\b(?:majority|dissenting|concurring) opinion\b|\b(?:RFC|PEP) ?\d+\b", " ", CASE.sub("", query))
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


SAME = {"birth": ("born",), "namesake": ("named",), "founded": ("established",), "indigent": ("poor",), "supplied": ("provided",), "segregated": ("separate", "segregation"), "racially": ("race",), "standings": ("ranking",)}
MONTHS = {m: i for i, m in enumerate(
    "jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
DATED = re.compile(r"\b(\d{4})-(\d\d)-(\d\d)\b|\b(\d{1,2}) ([A-Z][a-z]{2})[a-z]*\.?,? (\d{4})\b"
                   r"|\b([A-Z][a-z]{2})[a-z]*\.? (\d{1,2}),? (\d{4})\b"
                   r"|\b(\d{4})-(\d\d)\b(?!-)|\b([A-Z][a-z]{2})[a-z]*\.? (\d{4})\b")
ENDING = re.compile(r"\b(?:end|eol|support(?:ed)?|expir\w*|until|latest|last|final)\b", re.I)
BEFORE = re.compile(r"\b(?:previous to|before|preceding|prior to) (?:the )?(?:newest|latest|most recent|current)\b", re.I)
AS_OF = re.compile(r"\bas of ([A-Z]?\w+ \w+,? \w+|\d{4}-\d\d-\d\d)")
BORN = re.compile(r"\bborn\b[^.]{0,80}\b1[0-9]\d\d\b|\((?:[^()]{0,40}\b)?1[0-9]\d\d ?[–-]|"
                  r"\b1\d\d\d ?[–-] ?(?:[A-Z][a-z]+ \d{1,2},? |\d{1,2} [A-Z][a-z]+ )(?:1\d|20)\d\d\)")
LIFESPAN = re.compile(r"\b1\d\d\d ?[–-] ?(?:[A-Z][a-z]+ \d{1,2},? |\d{1,2} [A-Z][a-z]+ )(?:1\d|20)\d\d\)|\([^()]{0,60}\b1\d\d\d ?[–-] ?(?:[^()]{0,30}\b)?(?:1\d|20)\d\d\)|\bBorn: \d")
FIRST = re.compile(r"\b(?:initial|first|original)\b", re.I)
HELD = re.compile(r"\b(?:we|court)\b[^.]{0,40}\b(?:hold|holds|held|conclude)\b|\bit is (?:so ordered|unconstitutional)\b", re.I)


EVENTS = {"found": "found(?:ed|ing)|establish", "establish": "found(?:ed|ing)|establish", "open": r"\bopen(?:ed|ing|s)\b",
          "launch": "launch", "dedicat": "dedicat", "inaugurat": "inaugurat", "complet": "complet", "built": "built|complet"}


def event_in(query: str) -> re.Pattern | None:
    if not re.search(r"\b(?:year|when|date)\b", query, re.I):
        return None
    verb = next((EVENTS[word] for word in EVENTS if re.search(rf"\b{word}", query, re.I)), None)
    return verb and re.compile(rf"(?:{verb})(?:[^.]|(?<=\b[a-z][a-z][a-z])\.){{0,50}}?\b1\d\d\d\b|(?:{verb})(?:[^.]|(?<=\b[a-z][a-z][a-z])\.){{0,50}}?\b20\d\d\b|"
                               rf"\b(?:1\d|20)\d\d\b(?:[^.]|(?<=\b[a-z][a-z][a-z])\.){{0,60}}(?:{verb})", re.I)


def first_year(pieces, query: str, event: re.Pattern | None) -> str:
    """The year of the event itself: the earliest founding, else the year that the page repeats most."""
    if not event:
        return ""
    years = Counter(year for piece in pieces for match in event.finditer(f"{piece.title}\n{piece.content}")
                    for year in re.findall(r"\b(?:1\d|20)\d\d\b", match[0]))
    if re.search(r"\b(?:found|establish)", query, re.I):
        return min(years, default="")
    top = years.most_common(2)
    return top[0][0] if top and (len(top) == 1 or top[0][1] > top[1][1]) else ""


def event_mark(text: str, mark: float, weights) -> float:
    if not weights.event or not weights.event.search(text):
        return mark
    return mark * 1.5 + (14 if weights.since and weights.since in text else 6)


def day_in(text: str) -> tuple[int, int, int] | None:
    """The first unambiguous date in the text."""
    for m in DATED.finditer(text):
        if m[1]:
            return int(m[1]), int(m[2]), int(m[3])
        if m[10]:
            if 1 <= int(m[11]) <= 12 and 1900 < int(m[10]) < 2100:
                return int(m[10]), int(m[11]), 0
            continue
        if m[12]:
            if month := MONTHS.get(m[12].lower()):
                return int(m[13]), month, 0
            continue
        month = MONTHS.get((m[5] or m[7]).lower())
        if month:
            return (int(m[6]), month, int(m[4])) if m[5] else (int(m[9]), month, int(m[8]))
    return None


def as_of(query: str) -> tuple[int, int, int] | None:
    if not VERSIONS.search(query):
        return None
    if temporal.AS_OF.search(query):
        day = temporal.cutoff(query)
        return day_in(day) if day else None
    match = AS_OF.search(query)  # retain month-only release queries
    return day_in(match[1]) if match else None


CHANGES = re.compile(r"\b(?:changes?|changed|corrections?|reallocat\w+)\b", re.I)
REFERENCE = re.compile(r"(?:^|\n)[-\s]*(?:↑|\^ )|\bRetrieved \d{1,2} \w+ \d{4}\b")
QUOTATION = re.compile(r'“[^”\n]+”|"[^"\n]+"')


def units(content: str) -> list[tuple[int, int]]:
    """Stable source offsets. Keep rows and short quoted passages intact."""
    found, at = [], 0

    def add(start: int, end: int):
        # Leave room on either side of a match in a long unpunctuated record.
        text = content[start:end]
        if count_tokens(text) <= EXCERPT_TOKENS:
            found.append((start, end))
            return
        for chunk in split_text(text, EXCERPT_TOKENS // 4, (" ",)):
            found.append((start, start + len(chunk)))
            start += len(chunk)

    for line in content.split("\n"):
        end = at + len(line)
        if line.startswith("|"):
            found.append((at, end))
        elif line.strip():
            start = at
            if len(line) > 240:
                quotes = iter(QUOTATION.finditer(line))
                quote = next(quotes, None)
                for gap in SENTENCE.finditer(line):
                    while quote and quote.end() <= gap.start():
                        quote = next(quotes, None)
                    stop = gap.start() + len(gap[0].rstrip())
                    if quote and quote.start() < stop < quote.end():
                        continue
                    if not ABBREVIATION.search(line[max(start - at, gap.start() - 12):gap.start()]):
                        add(start, at + stop)
                        start = at + gap.end()
            add(start, end)
        at = end + 1
    return found


def is_rows(texts: list[str]) -> bool:
    """Tables, and statements that a PDF gives as short lines of label and numbers."""
    if any(re.match(r"\|(?: --- \|)+$", text) for text in texts[:8]):
        return True
    if len(texts) > 3 and sum(text.startswith("| ") for text in texts) > .7 * len(texts):
        return True
    short = [t for t in texts if len(t) < 140]
    numeric = sum(bool(re.search(r"[A-Za-z].*\d[\d,.]*\)?%?\s*$", t)) for t in short)
    return len(texts) > 8 and len(short) > .8 * len(texts) and numeric > .4 * len(texts)


def head_rows(texts: list[str]) -> int:
    """How many leading units name the table, its units and its columns."""
    for number, text in enumerate(texts):
        if re.match(r"\|(?: --- \|)+$", text):
            return number + 1
    count = 0
    for text in texts[:7]:
        if (text.startswith("| ") and re.search(r" \| [−+-]?\d+(?:\.\d+)?%? \|", text)
                and not re.search(r"\b(?:19|20)\d\d\b", text)):
            break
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
    before: bool = False        # the one before the newest
    marks: tuple = ()           # capitals such as LTS that a row has to carry
    ruling: bool = False
    holding: bool = False       # the query asks for what was held
    birth: bool = False
    share: bool = False
    standard: bool = False      # the query cites an RFC: rules there run over several sentences
    event: re.Pattern | None = None  # "year opened": a sentence with that verb and a year
    since: str = ""             # the first year of such a sentence, when the query asks for a founding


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
    return Weights(word, pair, as_of(query), bool(FIRST.search(query)),
                   bool(BEFORE.search(query)), tuple(re.findall(r"\b(?:LTS|GA|ESR)\b", query)))


def value(found: list[str], weights: Weights) -> float:
    return (sum(weights.word[t] for t in set(found) if t in weights.word)
            + 1.2 * sum(weights.pair[p] for p in set(zip(found, found[1:])) if p in weights.pair))


def asked_by_name(text: str, weights: Weights) -> bool:
    """Every word of the row's label is in the query, and the row has figures."""
    label, _, rest = text.removeprefix("| ").partition(" | ")
    if not rest and (row := re.match(r"([A-Za-z][A-Za-z ,&’'—-]*?)\s+(?:[A-Z]{1,2}\s+)?(\$?\(?\d.*)", text)):
        label, rest = row[1], row[2]  # a PDF gives "Inventory K 1,161 1,552"
    while re.fullmatch(r"\W*(?:\d*|[A-Z])\W*", label) and " | " in rest:  # a rank or group before the name
        label, _, rest = rest.partition(" | ")
    words = terms(label)
    return bool(words) and all(word in weights.word for word in words) and bool(FIGURE.search(rest))


def row_fit(text: str, weights: Weights) -> float:
    """A row fits when its own label is what was asked for, and it has figures."""
    label = terms(re.sub(r"\d[\d,.]*", " ", text.partition(" | ")[0] if text.startswith("| ") and
                         re.search(r"[A-Za-z]{2}", text.partition(" | ")[0]) else text))
    if not label:
        return .3
    known = sum(t in weights.word for t in label) / len(label)
    return (.3 + .7 * known) * ((1.7 if known == 1 else 1.2) if FIGURE.search(text) else .35)


def days_of(texts: list[str]) -> list:
    """The day each line is about, without the columns that say when something ends."""
    head = next((text for text, below in zip(texts, texts[1:]) if re.match(r"\|(?: --- \|)+$", below)), "")
    names = head.split(" | ")

    def day_of(text: str):
        cells = text.split(" | ")
        if len(names) > 1 and len(cells) == len(names):
            text = " | ".join(cell for cell, name in zip(cells, names) if not ENDING.search(name))
        return day_in(text)

    return [day_of(text) for text in texts]


def dated(content: str, until: tuple[int, int, int]) -> str | None:
    """The full day of the newest entry up to that day, as YYYY-MM-DD."""
    texts = [content[a:b] for a, b in units(content)]
    day = max((day for day in days_of(texts) if day and day <= until), default=None)
    return "{:04d}-{:02d}-{:02d}".format(*day) if day and day[1] and day[2] else None


def begun(content: str, until: tuple[int, int, int]) -> bool:
    """Whether some row or line is dated up to that day by something other than an end date."""
    texts = [content[a:b] for a, b in units(content)]
    return any(day and day <= until for day in days_of(texts))


def releases(pieces, weights: Weights) -> set[int]:
    """The section about the release that is asked for, on a page with one section per release."""
    if not weights.until or not weights.first:
        return set()
    days = {}
    for place, piece in enumerate(pieces):
        opening = one_line(piece.content[:120])
        if piece.kind == "section" and START.search(opening) and (day := day_in(opening)) and day <= weights.until:
            if not weights.marks or all(mark in opening for mark in weights.marks):
                days[place] = day
    order = sorted(set(days.values()), reverse=True)[weights.before:][:1]
    return {place for place, day in days.items() if day in order}


def up_to(texts: list[str], scores: list[float], weights: Weights) -> list[float]:
    """For "newest as of a date": the newest dated rows up to that day, first releases if asked."""
    days = days_of(texts)
    fits = [bool(day) and day <= weights.until and (not weights.first or bool(START.search(text)))
            for day, text in zip(days, texts)]
    if weights.marks and any(ok and all(m in t for m in weights.marks) for ok, t in zip(fits, texts)):
        fits = [ok and all(m in t for m in weights.marks) for ok, t in zip(fits, texts)]
    known = sorted({day for day, ok in zip(days, fits) if ok}, reverse=True)[weights.before:][:1 if weights.first else 3]
    if not known:
        return scores
    top = 40.0 - 3 * min(8, weights.until[0] - known[0][0])  # one part of a long list may only hold old ones
    return [top - 4 * known.index(day) if ok and day in known else 0.0 for day, ok in zip(days, fits)]


# 3.4 or 3.4.0, not 3.4.1 and not 3.4.0-rc1
START = re.compile(r"(?<![\d.])\d+\.\d+(?:\.0)?(?![\d.]*\d)(?!-?(?:rc|preview|beta|alpha|[ab]\d))", re.I)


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


def held(weights: Weights, own: bool) -> float:
    return (3.2 if own else 1.4) if weights.holding else 1.1


def excerpt(piece: Piece, weights: Weights) -> tuple[float, Piece]:
    """(score, best short part). The score is comparable between slices of one page."""
    texts = [piece.content[a:b] for a, b in units(piece.content)]
    title = value(terms(piece.title), weights)
    if not texts:
        return 0.0, piece
    found = [terms(text) for text in texts]
    size = [count_tokens(text) + 1 for text in texts]
    rows = is_rows(texts)
    # A heading may echo the entire question. Reward terms occurring together
    # in a substantive line of the body, independently of the heading.
    heading = piece.title.rsplit(" > ", 1)[-1]
    matches = [
        value(words, weights) if text != heading and not REFERENCE.search(text) and (
            len(text.split()) >= 5 or FIGURE.search(text)) else 0
        for text, words in zip(texts, found)
    ] if not rows else []
    body = max(matches, default=0)
    whole_limit = FOCUSED_TOKENS if body else WHOLE_TOKENS
    if piece.tokens <= whole_limit and not rows:
        words = [t for text in found for t in text]
        mark = value(words, weights)
        mark = event_mark(piece.content, mark, weights)
        if weights.ruling and any(HELD.search(text) for text in texts):
            mark *= held(weights, any(OWN_WORDS.search(text) for text in texts)) if not any(SYLLABUS.match(text) for text in texts) else .5
        if len(texts) > 15 and sum(len(text.split()) < 5 for text in texts) > .7 * len(texts):
            mark *= .5  # a list of contents names everything and says nothing
        if texts and all(REFERENCE.search(text) or not terms(text) for text in texts[-1:]):
            mark *= .3  # a footnote names the subject and says nothing about it
        return mark + .35 * title + .5 * body, piece

    if rows:
        head = head_rows(texts)
        while head and not texts[head - 1].startswith("| --- |") and sum(size[:head]) > EXCERPT_TOKENS * .6:
            head -= 1
        room = EXCERPT_TOKENS - sum(size[:head])
        scores = [value(words, weights) * row_fit(text, weights) for words, text in zip(found, texts)]
        if weights.until:
            scores = up_to(texts, scores, weights)
        keep = []
        ranked = sorted(range(head, len(texts)), key=lambda i: (-scores[i], i))
        # Reserve the denominator immediately after the best match. Retaining
        # it for context should not increase the table's relevance score.
        denominator = None
        if weights.share and not weights.until and ranked and scores[ranked[0]] > 0:
            denominator = next((i for i in reversed(range(head, len(texts)))
                                if TOTAL_ROW.match(texts[i]) and FIGURE.search(texts[i])), None)
            if denominator is not None and denominator != ranked[0]:
                ranked.remove(denominator)
                ranked.insert(1, denominator)
        for i in ranked:
            if i != denominator:
                if scores[i] <= 0:
                    break
                if keep and scores[i] < .4 * scores[keep[0]] and (weights.until or not asked_by_name(texts[i], weights)):
                    continue
            # A wide matching row is indivisible. Keep its column names
            # and the complete row even if it exceeds the soft target.
            if not keep or size[i] <= room:
                keep.append(i)
                room -= size[i]
        matched = bool(keep)
        # Rows right around the best match show what it belongs to.
        around = [keep[0] - 1, keep[0] + 1] if keep and not weights.until else [] if keep else range(head, len(texts))
        for i in around:
            if head <= i < len(texts) and i not in keep and size[i] <= room:
                keep.append(i)
                room -= size[i]
        numbers = sorted({*range(head), *keep})
        best = sorted((scores[i] for i in keep), reverse=True)
        top = value([t for i in range(head) for t in found[i]], weights)
        score = 1.2 * sum(best[:1]) + .5 * sum(best[1:3]) + .5 * top
        if weights.share and piece.kind == "table" and not weights.until and piece.tokens <= EXCERPT_TOKENS:
            return score + .35 * title, piece
        level = sum(scores[i] >= .8 * scores[keep[0]] for i in range(head, len(texts))) if matched else 0
        # When most rows fit equally well, the question is about all of them.
        if piece.tokens <= (WHOLE_TOKENS if not matched or level > .5 * (len(texts) - head)
                            else FOCUSED_TOKENS) and not weights.until:
            return score + .35 * title, piece
    else:
        best, numbers = (-1.0, 0), [0]
        for start in range(len(texts)):
            used, words, strongest = 0, [], 0
            for end in range(start, len(texts)):
                if used + size[end] > EXCERPT_TOKENS and used:
                    break
                used += size[end]
                words += found[end]
                strongest = max(strongest, matches[end])
                mark = value(words, weights) + (.2 if weights.standard else .5) * strongest
                if texts[end].rstrip().endswith(":") and end + 1 < len(texts):
                    mark *= .7  # it stops where the explanation starts
                if end > start and found[start] and "_" in found[start][0] and found[start][0] in weights.word:
                    mark = mark * 1.6 + 4  # the entry that defines SOME_SETTING
                if weights.birth and any(BORN.search(texts[i]) for i in range(start, end + 1)):
                    mark = mark * 1.3 + 4
                if weights.event:
                    mark = event_mark("\n".join(texts[start:end + 1]), mark, weights)
                if weights.ruling and any(HELD.search(texts[i]) for i in range(start, end + 1)):
                    mark *= held(weights, any(OWN_WORDS.search(texts[i]) for i in range(start, end + 1)))
                if weights.ruling and any(SYLLABUS.match(texts[i]) for i in range(start, end + 1)):
                    mark *= .4
                if (mark, -used) > best:
                    best, numbers = (mark, -used), list(range(start, end + 1))
        # Keep adjacent conditions and antecedents without filling the
        # budget with unrelated neighbours. Opinions may need more context.
        used = sum(size[i] for i in numbers)
        limit = EXCERPT_TOKENS * (1.2 if weights.ruling else .65)  # a holding needs its reasons
        # Include nearby qualifications with the intervening source text intact.
        if body and not weights.ruling and not weights.standard:
            for step in (1, -1):
                edge = numbers[-1] if step == 1 else numbers[0]
                for distance in (2, 1):
                    end = edge + step * distance
                    if 0 <= end < len(texts) and QUALIFIER.search(texts[end]):
                        extra = list(range(edge + step, end + step, step))
                        cost = sum(size[i] for i in extra)
                        if used + cost <= EXCERPT_TOKENS:
                            numbers = sorted(numbers + extra)
                            used += cost
                            break
        grew = True
        while grew:
            grew = False
            for i in (numbers[-1] + 1, numbers[0] - 1):
                if 0 <= i < len(texts) and used + size[i] <= limit:
                    numbers = sorted([*numbers, i])
                    used += size[i]
                    grew = weights.ruling or weights.standard or not body
        score = best[0]
    part = cut(piece, spec(numbers)) if len(numbers) < len(texts) else None
    return score + .35 * title, part or piece


def outline(pieces: tuple[Piece, ...], query: str, complete: bool = False) -> tuple[list[Piece], bool]:
    """Best first, and whether anything was left out. With complete=True a small page is not shortened."""
    ruling = bool(CASE.match(query))
    holding = bool(re.search(r"\bh[oe]ld(?:s|ing)?\b|\bconclu", query, re.I))
    target = temporal.cutoff(query)
    standard = bool(re.search(r"\bRFC ?\d{3,5}\b", query, re.I))
    query = core(query)
    if not VERSIONS.search(query):
        query = temporal.AS_OF.sub(" ", query)
    weights = replace(weigh(pieces, query), ruling=ruling, holding=holding, event=event_in(query),
                      standard=standard, share=bool(SHARE.search(query)),
                      since=first_year(pieces, query, event_in(query)),
                      birth=bool(re.search(r"\bbirth|\bborn\b", query)))
    small = sum(piece.tokens for piece in pieces) <= SMALL_PAGE
    newest = releases(pieces, weights)
    # A page of prices or limits is opened for its figures, also when the query only names the product.
    named = " ".join(piece.title for piece in pieces[:4])
    figures = re.search(r"\b(?:pricing|quotas?|limits)\b", named, re.I)
    tabular = bool(TABULAR.search(query) or figures)
    opinion = next((place for place, piece in enumerate(pieces) if weights.ruling and re.search(
        r"\bdelivered the opinion of the court\b", piece.content, re.I)), 0)
    scored, priced = [], 0
    times = {}
    requested_version = temporal.VERSION.search(query)
    for place, piece in enumerate(pieces):
        score, part = excerpt(piece, weights)
        if tabular and (piece.kind == "table" or "Page " == piece.title[:5] and is_rows(
                [piece.content[a:b] for a, b in units(piece.content)])):
            score *= 1.9  # figures are asked for, and rows hold them
            if not weights.until and any(asked_by_name(line, weights) for line in part.content.split("\n")):
                score *= 1.5
        if figures and re.search(r"[$€£]\s?\d", part.content) and "pricing" in figures[0].lower():
            score = (score * 1.3 + 4) * (1.8 if place < 6 else 1)  # the main prices come first
            if part.kind == "table":
                priced += 1
                score = score * 2.5 + 10 if priced == 1 else score  # the plan itself, before add-ons and examples
        if figures and place < 20 and part.kind == "table" and FIGURE.search(part.content):
            score += 6
        brief = not small and part.tokens < 25 and part.kind == "section"
        if (brief and not FIGURE.search(part.content)) or re.search(r"\[Page\]", part.content[:300]):
            score *= .4  # a bare heading, or the running head of a printed page
        if part.kind == "table" and re.search(r"\bfinal\b.*\b(?:standings|ranking)", query, re.I) and re.search(
                r"\bGroup [A-P]\b", part.title + part.content[:80]):
            score *= .5  # a table of one group is not the final one
        if part.tokens < 25 and piece.kind == "section" and any(
                other.kind == "table" and all(line in other.content for line in piece.content.split("\n"))
                for other in pieces[place + 1:place + 3]):
            score *= .4  # the caption of the table that follows, which repeats it
        if weights.birth and place < 4 and LIFESPAN.search(part.content[:1200]):
            score = score * 2 + 10  # the opening of a page about a person
        if place in newest:
            score = 40.0  # the section of that very release
        if part.kind == "table" and CHANGES.search(piece.title) and not re.search(r"\bchang", query, re.I):
            score *= .4  # corrections to a table are not the table
        if brief and len(part.content.split("\n")) < 3 and not re.search(r"[.:!?]\W*$", part.content):
            score *= .4
        if REFERENCE.search(part.content):
            score *= .4  # footnotes repeat the subject, also in the caption of a table
        if place < opinion:
            score *= .4  # the summary before the opinion is not the ruling's own words
        if requested_version:
            score *= 1 + .6 * temporal.version_match(query, piece.title)
        if score > 0 and target and piece.kind == "section":
            status = temporal.timing(piece.content, target)
            if status.excluded:
                score *= .1
            elif status.start:
                times[place] = status.start
                score *= 1.25
        scored.append((-score, place, piece if small and complete else part))
    if times:
        latest = max(times.values())
        scored = [(score * 1.25 if times.get(i) == latest else score, i, part)
                  for score, i, part in scored]
    scored.sort(key=lambda row: row[:2])
    ranked = [piece for _, _, piece in scored]
    if small and len(ranked) <= MAX_SMALL:
        return ranked, False
    top = -scored[0][0] if scored else 0
    chosen = [piece for (score, _, _), piece in zip(scored[:MAX_OUTLINE], ranked) if -score >= .6 * top]
    return chosen, True


def short_title(piece: Piece) -> str:
    return shorten(one_line(piece.title), TITLE_CHARS)
