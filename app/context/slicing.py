"""Turn a page into sections, tables and charts with stable IDs. Pure functions, no I/O."""
import hashlib
import json
import logging
import re
import time
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from io import BytesIO
from urllib.parse import urljoin, urlsplit

from lxml import etree, html

MAX_TOKENS = 700        # target ceiling for one section
MAX_TABLE_TOKENS = 1500
CHART_MARK = "data-saaram-chart"  # set by render.py on tables of recovered chart values
MAX_SPAN = 50           # colspan/rowspan expansion guard
TITLE_CHARS = 160
SPANNED = "\0"  # marks the second and later copies of a merged cell while a table is read
OPENING = {"$", "€", "£", "¥", "₹", "(", "$(", "($"}
CLOSING = {")", "%", ")%", "%)"}

HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
DROP = {"script", "style", "noscript", "template", "nav", "iframe", "object", "button", "select",
        "head"}
BLOCK = {"address", "article", "aside", "blockquote", "body", "dd", "details", "dialog", "div",
         "dl", "dt", "fieldset", "figcaption", "figure", "footer", "form", "header", "hr", "li",
         "main", "ol", "p", "section", "summary", "ul", "tr", "td", "th", "tbody", "thead",
         "tfoot", "caption", "center"} | HEADINGS
CHART_HINT = re.compile(r"\b(chart|graph|plot|histogram|diagram)\b", re.I)
HIDDEN_STYLE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden", re.I)


def count_tokens(text: str) -> int:
    """The engine's one token measure: UTF-8 bytes / 4, rounded up. An estimate, not a model's
    exact count; used for every size the engine reports so numbers are comparable."""
    return (len(text.encode("utf-8")) + 3) // 4


@dataclass(frozen=True)
class Piece:
    slice_id: str
    kind: str
    title: str
    content: str
    tokens: int


@dataclass(frozen=True)
class Document:
    pieces: tuple[Piece, ...]
    date: str | None
    hidden_text: str
    has_password_field: bool = False
    script_count: int = 0
    next_page: str | None = None
    truncated: bool = False
    published: str | None = None
    modified: str | None = None


def squeeze(text: str) -> str:
    lines = (re.sub(r"[^\S\n]+", " ", line).strip() for line in text.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def one_line(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def is_hidden(node) -> bool:
    return node.get("hidden") is not None or bool(HIDDEN_STYLE.search(node.get("style") or ""))


MENU = re.compile(r"(?:^|[\s_-])(?:navbox|navbar|breadcrumbs?|mw-editsection|mw-portlet(?:-lang)?|"
                  r"interlanguage-link|skip-link|cookie-(?:banner|consent|notice))(?:$|[\s_-])", re.I)


def is_menu(node) -> bool:
    """Links around the content, by their stated role or a widely used class name."""
    if node.get("role") in ("navigation", "banner", "contentinfo", "search", "menu", "menubar"):
        return not node.xpath(".//h1|.//main|.//article")
    return bool(MENU.search(node.get("class") or "")) and not node.xpath(".//h1|.//main|.//article")


def is_chrome(node) -> bool:
    """A site-wide banner or footer, not the heading or notes of an article."""
    if any(parent.tag in ("main", "article", "section") for parent in node.iterancestors()):
        return False
    return not node.xpath(".//h1|.//main|.//article")


class Walker:
    """Flatten the tree, in document order, to (type, ...) blocks."""

    def __init__(self):
        self.blocks = []
        self.inline = []
        self.hidden = []

    def flush(self):
        text = squeeze("".join(self.inline))
        self.inline = []
        if text:
            self.blocks.append(("text", text))

    def add(self, text):
        if text:
            self.inline.append(re.sub(r"\s+", " ", text))

    def children(self, node):
        self.add(node.text)
        for child in node:
            self.visit(child)
            self.add(child.tail)

    def visit(self, node):
        tag = node.tag
        if not isinstance(tag, str):
            return
        if tag in DROP or tag in ("header", "footer") and is_chrome(node) or is_menu(node):
            self.inline.append(" ")  # never join the words on both sides
            return
        if is_hidden(node):
            self.hidden.append(one_line(" ".join(node.itertext())))
        elif tag in HEADINGS:
            self.flush()
            title = one_line(" ".join(node.itertext()))
            if title:
                self.blocks.append(("heading", int(tag[1]), title))
        elif tag == "br":
            self.inline.append("\n")
        elif tag == "pre":
            self.flush()
            text = "".join(node.itertext()).strip("\n")
            if text.strip():
                self.blocks.append(("text", text))
        elif tag == "table" and is_data_table(node):
            self.flush()
            caption = node.find("caption")
            title = accessible_text(caption) if caption is not None else ""
            rows, headers, notes = table_rows(node)
            kind = "chart" if node.get(CHART_MARK) is not None else "table"
            if len(rows) == 1 and kind == "table" and not title:
                # One row is a heading or a line of text set as a table.
                self.blocks.append(("text", " ".join(dict.fromkeys(filter(None, rows[0])))))
            elif rows:
                self.blocks.append((kind, title, rows, headers, notes))
        elif tag in ("canvas", "svg", "img") or node.get("role") in ("img", "graphics-document"):
            labels = chart_labels(node)
            if not labels:
                return
            text = "\n".join(labels)
            if (tag == "canvas" or CHART_HINT.search(text) or node.get("role") == "graphics-document"
                    or (tag == "svg" and len(labels) > 2)
                    or (node.get("role") == "img" and len(labels) > 1)
                    or node.xpath(".//*[@aria-valuenow or @aria-valuetext]")):
                self.flush()
                self.blocks.append(("chart", labels[0], text))
            elif tag != "svg":
                self.inline.append(f" [Image: {text}] ")
        elif tag in BLOCK or tag == "table":
            self.flush()
            if tag == "li":
                self.inline.append("- ")
            self.children(node)
            if self.inline == ["- "]:
                self.inline = []
            self.flush()
        else:
            self.children(node)


def accessible_text(node) -> str:
    """Read visible descendants without script text, CSS or geometry attributes."""
    if node.tag in DROP or node.tag in ("style", "defs") or is_hidden(node) or node.get("aria-hidden") == "true":
        return ""
    pieces = [node.text or ""]
    for child in node:
        pieces.extend((accessible_text(child), child.tail or ""))
    return one_line(" ".join(pieces))


def referenced(node, attribute):
    ids = (node.get(attribute) or "").split()[:16]
    return [text for key in ids for target in node.xpath("id($key)", key=key)
            if (text := accessible_text(target))]


def chart_labels(node) -> list[str]:
    """Explicit source strings only. Keep point names with their accessible values."""
    labels = []

    def visit(item):
        if (item.tag in DROP or item.tag in ("style", "defs") or is_hidden(item)
                or item.get("aria-hidden") == "true"):
            return
        names = referenced(item, "aria-labelledby")
        label = item.get("aria-label") or item.get("alt")
        if label:
            names.append(label)
        value = item.get("aria-valuetext") or item.get("aria-valuenow")
        if value:
            names.append(value)
        if names:
            labels.append(one_line(" ".join(names)))
        labels.extend(referenced(item, "aria-describedby"))
        if item.tag in ("text", "title", "desc"):
            labels.append(accessible_text(item))
            return
        if item.text and item.text.strip():
            labels.append(one_line(item.text))
        for child in item:
            visit(child)
            if child.tail and child.tail.strip():
                labels.append(one_line(child.tail))

    visit(node)
    return [label for label in labels if label]


def is_data_table(node) -> bool:
    """Layout tables are read as ordinary text."""
    if node.get("role") in ("presentation", "none") or node.xpath(".//table"):
        return False
    return any(len(row.xpath("./td|./th")) > 1 for row in node.iter("tr"))


def span(cell, name) -> int:
    value = cell.get(name) or ""
    return min(MAX_SPAN, max(1, int(value))) if re.fullmatch(r"[0-9]{1,4}", value) else 1


def cell_text(cell) -> str:
    walker = Walker()
    walker.children(cell)
    walker.flush()
    return one_line(" ".join(block[-1] for block in walker.blocks if isinstance(block[-1], str)))


def table_rows(node) -> tuple[list[list[str]], int, list[str]]:
    """Rows with merged cells repeated, so every value keeps its row and column labels.

    Columns that exist only for layout (empty, a lone $ or a closing bracket) are folded away.
    """
    rows, carry = [], {}
    headers = 0
    notes = referenced(node, "aria-describedby")
    # Explicit footnote links refer to elements in this document only.
    targets = node.xpath(".//sup/a[starts-with(@href, '#')]/@href | "
                         ".//a[@role='doc-noteref' and starts-with(@href, '#')]/@href")
    for ref in list(dict.fromkeys(targets))[:16]:
        for target in node.xpath("id($key)", key=ref[1:]):
            if node not in target.iterancestors():
                notes.append(accessible_text(target))
    previous = None
    for tr in node.iter("tr"):
        group = tr.getparent()
        if group is not previous:
            carry = {}
            previous = group
        if is_hidden(tr) or is_hidden(group):
            continue
        cells = tr.xpath("./td|./th")
        if group.tag == "tfoot" and len(cells) == 1:
            notes.append(cell_text(cells[0]))
            continue
        head = group.tag == "thead" or all(
            cell.tag == "th" and cell.get("scope") not in ("row", "rowgroup") for cell in cells)
        row, column = [], 0

        def fill():
            nonlocal column
            while column in carry:
                text, left = carry.pop(column)
                row.append(text)
                if left > 1:
                    following[column] = (text, left - 1)
                column += 1

        following = {}
        for cell in cells:
            fill()
            text, down = cell_text(cell), span(cell, "rowspan")
            if cell.get("rowspan") == "0":
                down = MAX_SPAN  # through this row group, within the existing span limit
            for copy in range(span(cell, "colspan")):
                row.append(SPANNED + text if copy else text)
                if down > 1:
                    following[column] = (text, down - 1)
                column += 1
                if len(row) >= 500:
                    break
        fill()
        carry = following
        if any(cell.strip(SPANNED) for cell in row):
            if head and headers == len(rows):
                headers += 1
            rows.append(row)
    return fold_columns(rows), headers, list(dict.fromkeys(filter(None, notes)))


def fold_columns(rows: list[list[str]]) -> list[list[str]]:
    width = max(map(len, rows), default=0)
    columns = [[row[i] if i < len(row) else "" for row in rows] for i in range(width)]
    folded = []
    for column in columns:
        if not any(cell and not cell.startswith(SPANNED) for cell in column):
            if folded or not any(column):
                continue  # only the tail of merged cells, or nothing at all
        if folded and (joined := fold(folded[-1], column)):
            folded[-1] = joined
        else:
            folded.append(column)
    return [[cell.lstrip(SPANNED) for cell in row] for row in zip(*folded)] if folded else []


def fold(left: list[str], right: list[str]) -> list[str] | None:
    """Join a column with its neighbour when one of them only carries signs or merged tails."""
    joined, evidence = [], False
    for a, b in zip(left, right):
        if not b or b.startswith(SPANNED):
            evidence |= bool(b)
            joined.append(a)
        elif not a or a.startswith(SPANNED):
            joined.append(b)
        elif a in OPENING:
            evidence = True
            joined.append(a + b)
        elif b in CLOSING:
            evidence = True
            joined.append(a + b if b == "%" or "(" in a else a)
        else:
            return None
    return joined if evidence else None


def split_text(text: str, limit: int, separators=("\n\n", "\n", ". ", " ")) -> list[str]:
    """Split at paragraph, line, sentence, then word boundaries. Nothing is dropped."""
    size = limit * 4
    if len(text.encode()) <= size:
        return [text]
    for level, separator in enumerate(separators):
        if separator not in text:
            continue
        parts, current, length = [], [], 0
        pieces = text.split(separator)
        for index, piece in enumerate(pieces):
            if index < len(pieces) - 1:
                piece += separator
            weight = len(piece.encode())
            if current and length + weight > size:
                parts.append("".join(current))
                current, length = [], 0
            current.append(piece)
            length += weight
        parts.append("".join(current))
        # Finer separators only, so recursion is at most four deep.
        finer = separators[level + 1:]
        return [out for part in parts if part for out in split_text(part, limit, finer)]
    step = max(1, size // 4)  # at most four bytes per character
    return [text[i:i + step] for i in range(0, len(text), step)]


def format_row(row) -> str:
    return "| " + " | ".join(cell.replace("|", "\\|") for cell in row) + " |"


def split_table(rows, headers) -> list[str]:
    """Markdown tables. A long table repeats its header in each part."""
    width = max(map(len, rows))
    rows = [row + [""] * (width - len(row)) for row in rows]
    head = []
    if headers:
        head = [format_row(row) for row in rows[:headers]]
        head.append("|" + " --- |" * width)
        rows = rows[headers:]
    base = sum(count_tokens(line + "\n") for line in head)
    parts, current, used = [], [], base
    for row in rows:
        line = format_row(row)
        weight = count_tokens(line + "\n")
        if current and used + weight > MAX_TABLE_TOKENS:
            parts.append("\n".join(head + current))
            current, used = [], base
        current.append(line)
        used += weight
    if current or not parts:
        parts.append("\n".join(head + current))
    # A single enormous row still must not exceed the reply limit.
    return [out for part in parts for out in split_text(part, MAX_TABLE_TOKENS * 4)]


UNIT_LINE = re.compile(r"^(?:\(?in\s+|\(?units?\s*[:(]|\(?values? in\s+)|"
                       r"\b(?:thousands|millions|billions|percent|per capita)\b", re.I)


def caption_of(pending: list[str]) -> list[str]:
    """Short lines right above a table: its name and units, e.g. "(In millions)"."""
    lines = [line.strip() for line in "\n".join(pending[-6:]).split("\n") if line.strip()]
    found = []
    for line in reversed(lines[-4:]):
        if len(line) > 140 or line.endswith((".", ";")) or line.isdigit():
            break
        found.append(line)
    return found[::-1]


def build_pieces(blocks, page_title: str) -> tuple[Piece, ...]:
    path: list[tuple[int, str]] = []
    drafts: list[tuple[str, str, str]] = []
    pending: list[str] = []

    def heading() -> str:
        return " > ".join(title for _, title in path[-3:]) or page_title or "Untitled"

    def parts(kind, title, contents):
        for number, content in enumerate(contents, 1):
            suffix = ""
            if len(contents) > 1:
                # The opening words tell an agent which part to open.
                suffix = f" (part {number} of {len(contents)})"
                if kind == "section":
                    suffix += f": {shorten(one_line(content[:400]), 60)}"
            drafts.append((kind, shorten(title, TITLE_CHARS - len(suffix)) + suffix, content))

    def close_section():
        if pending:
            parts("section", heading(), [part.strip("\n") for part in
                                         split_text("\n\n".join(pending), MAX_TOKENS)])
            pending.clear()

    for block in blocks:
        if block[0] == "heading":
            close_section()
            while path and path[-1][0] >= block[1]:
                path.pop()
            path.append((block[1], block[2]))
            # Keep the exact heading in the content, also when no text follows it.
            pending.append(block[2])
        elif block[0] == "text":
            pending.append(block[1])
        elif isinstance(block[2], list):
            above = caption_of(pending) if block[0] == "table" else []
            # Caption units must survive /open even on later table parts.
            if block[0] == "table" and block[1] and count_tokens(block[1]) <= 80:
                above = [block[1], *(line for line in above if line != block[1] and UNIT_LINE.search(line))]
            named = [line for line in above if line not in heading()]
            # Keep oversized note sets once rather than multiplying them
            # across every table part. They remain searchable as sections.
            notes = block[4]
            if sum(count_tokens(note) for note in notes) <= 100:
                above.extend(notes)
                notes = []
            close_section()
            title = f"{block[0].title()}: {heading()}"
            if named:
                title += " > " + ", ".join(named)
            parts(block[0], block[1] or title,
                  ["\n".join(["\n".join(above), "", part]) if above else part
                   for part in split_table(block[2], block[3])])
            if notes:
                parts("section", (block[1] or title) + " > Notes", split_text("\n".join(notes), MAX_TOKENS))
        else:
            close_section()
            parts("chart", block[1], split_text(block[2], MAX_TOKENS))
    close_section()

    seen: Counter = Counter()
    pieces = []
    for kind, title, content in drafts:
        if not content.strip():
            continue
        # From content alone: the same text has the same ID on any later fetch, for any query.
        digest = hashlib.sha256(f"{kind}\0{title}\0{content}".encode()).hexdigest()[:16]
        seen[digest] += 1
        suffix = f"-{seen[digest]}" if seen[digest] > 1 else ""
        pieces.append(Piece(f"{kind}-{digest}{suffix}", kind, title, content,
                            count_tokens(content)))
    return tuple(pieces)


def shorten(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def as_day(value) -> str | None:
    match = re.match(r"\s*([0-9]{4}-[0-9]{2}-[0-9]{2})(?![0-9])", value) if isinstance(value, str) else None
    try:
        return date.fromisoformat(match[1]).isoformat() if match else None
    except ValueError:
        return None


MONTHS = "January February March April May June July August September October November December"
MONTH = "|".join(f"{name}|{name[:3]}" for name in MONTHS.split())
LABELLED_DATE = re.compile(
    r"\b(updated|modified|revised|reviewed|published|posted)(?:\s+on)?\s*:?\s+"
    rf"([0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}|[0-9]{{1,2}}\s+(?:{MONTH})\.?,?\s+[0-9]{{4}}"
    rf"|(?:{MONTH})\.?\s+[0-9]{{1,2}},?\s+[0-9]{{4}})\b", re.I)


def written_day(value: str) -> str | None:
    """Unambiguous written dates only. 03/04/2026 is never guessed."""
    if day := as_day(value):
        return day
    words = re.sub(r"[.,]", " ", value).split()
    if len(words) != 3:
        return None
    month, day = (words[1], words[0]) if words[0].isdigit() else (words[0], words[1])
    try:
        return datetime.strptime(f"{day} {month[:3]} {words[2]}", "%d %b %Y").date().isoformat()
    except ValueError:
        return None


def page_dates(root, text: str = "") -> tuple[str | None, str | None]:
    """Date the page states about itself: modified first, then published. Never guessed."""
    declared = {"modified": [], "published": []}
    for meta in root.iter("meta"):
        name = (meta.get("property") or meta.get("name") or meta.get("itemprop") or "").lower()
        if name in ("article:modified_time", "og:updated_time", "last-modified", "datemodified",
                    "dcterms.modified"):
            declared["modified"].append(meta.get("content"))
        elif name in ("article:published_time", "datepublished", "date", "dcterms.date",
                      "dc.date", "citation_publication_date"):
            declared["published"].append(meta.get("content"))
    for script in root.xpath("//script[@type='application/ld+json']"):
        try:
            data = json.loads(script.text or "")
        except (ValueError, RecursionError):
            continue
        items = data if isinstance(data, list) else [data]
        for item in items:
            graph = item.get("@graph") if isinstance(item, dict) else None
            for entry in graph if isinstance(graph, list) else [item]:
                if isinstance(entry, dict):
                    declared["modified"].append(entry.get("dateModified"))
                    declared["published"].append(entry.get("datePublished"))
    for node in root.iter("time"):
        name = (node.get("itemprop") or "").lower()
        if name in ("datemodified", "datepublished"):
            declared[name.removeprefix("date")].append(node.get("datetime"))
    for match in LABELLED_DATE.finditer(text):
        kind = "published" if match[1].lower() in ("published", "posted") else "modified"
        declared[kind].append(written_day(match[2]))
    def first(kind):
        return next((day for value in declared[kind] if (day := as_day(value))), None)

    return first("published"), first("modified")


def clean(text: str) -> str:
    """Drop only characters that XML and JSON consumers cannot carry."""
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]", "", text)


NEXT_TEXT = re.compile(r"(?:next(?: page)?|older(?: posts)?)\s*[›»→>]*", re.I)


def next_page(root, base: str) -> str | None:
    """Same-site link to the following page, when the page offers one."""
    for link in root.xpath("//link[@href]|//a[@href]"):
        rel = (link.get("rel") or "").lower().split()
        if "next" not in rel and not (
                link.tag == "a" and NEXT_TEXT.fullmatch(one_line(" ".join(link.itertext())))):
            continue
        try:
            url = urlsplit(urljoin(base, link.get("href").strip()))._replace(fragment="")
        except ValueError:
            continue
        here = urlsplit(base)
        if (url.scheme, url.netloc) == (here.scheme, here.netloc) and url != here._replace(fragment=""):
            return url.geturl()
    return None


def parse_html(text: str, base: str = "") -> Document:
    parser = html.HTMLParser(encoding="utf-8", remove_comments=True, remove_pis=True,
                             no_network=True)
    try:
        root = html.document_fromstring(clean(text).encode(), parser=parser)
    except (etree.ParserError, etree.XMLSyntaxError):
        return Document((), None, "", False, 0)
    title = one_line(root.findtext(".//title") or "")
    walker = Walker()
    for body in root.iter("body"):
        walker.children(body)
        walker.flush()
        break
    visible = "\n".join(block[-1] for block in walker.blocks if isinstance(block[-1], str))
    published, modified = page_dates(root, visible)
    return Document(build_pieces(walker.blocks, title), modified or published,
                    "\n".join(filter(None, walker.hidden)),
                    bool(root.xpath("//input[translate(@type,'PASWORD','pasword')='password']")),
                    len(root.xpath("//script")), next_page(root, base),
                    published=published, modified=modified)


def parse_text(text: str, markdown: bool = False) -> Document:
    blocks, buffer, fenced = [], [], False

    def flush():
        body = "\n".join(buffer).strip("\n")
        if body.strip():
            blocks.append(("text", body))
        buffer.clear()

    for line in clean(text).replace("\r\n", "\n").split("\n"):
        fenced ^= line.lstrip().startswith("```")
        match = re.match(r"(#{1,6})[ \t]+(\S.*)", line) if markdown and not fenced else None
        if match:
            flush()
            blocks.append(("heading", len(match[1]), match[2].strip()))
        else:
            buffer.append(line)
    flush()
    return Document(build_pieces(blocks, ""), None, "")


def parse_pdf(body: bytes, stop: float) -> Document:
    """One section per page. `stop` is a time.monotonic() value; later pages are left out."""
    from pypdf import PdfReader  # optional dependency

    logging.getLogger("pypdf").setLevel(logging.CRITICAL + 1)  # its messages quote file content
    blocks, cut = [], False
    reader = PdfReader(BytesIO(body))
    for number, page in enumerate(reader.pages, 1):
        if time.monotonic() > stop:
            cut = True
            break
        text = squeeze(clean(page.extract_text() or ""))
        text = re.sub(r"(?<=[a-z])-[ \t]*\n(?=[a-z])", "", text)  # words broken at a line end
        if text:
            blocks += [("heading", 1, f"Page {number}"), ("text", text)]
    return Document(build_pieces(blocks, ""), None, "", truncated=cut)
