"""Read supplied benchmark search pages without guessing an endpoint or parameter."""
import asyncio
import json
from urllib.parse import urlencode, urljoin, urlsplit

import httpx
from lxml import etree, html

from app.context import account as accounts
from app.context import fetch as web
from app.context.slicing import as_day
from app.contracts import Account, Error, ErrorReply, unsupported
from app.core.security import Blocked
from app.retrieval.discovery import SearchCandidate
from app.retrieval.roles import coverage, role_terms


def _token(origin: str) -> str:
    """The run's code in <site>-<token>.sites.hack.produck.dev."""
    return urlsplit(origin).hostname.partition(".")[0].rpartition("-")[2]


def _sister(origin: str, url: str) -> bool:
    """Results live on other test sites of the same run, which share its token."""
    other = accounts.origin_of(url)
    return bool(other) and _token(other) == _token(origin)


def _same_site(origin: str, url: str) -> str:
    if accounts.origin_of(url) != origin:
        raise Blocked
    return url


async def _read(client, session, url, body=None, content_type=None):
    """Apply same-origin checks before each hop, including search form redirects."""
    for _ in range(web.MAX_HOPS + 1):
        target = await web.check(_same_site(session.origin, url))
        headers = session.header(target.url)
        if body is not None:
            headers["Content-Type"] = content_type
        response = await web.send(client, target, method="GET" if body is None else "POST",
                                  headers=headers, content=body)
        try:
            session.store(response, target.url)
            client.cookies.clear()
            if response.status_code in web.REDIRECTS and response.headers.get("location"):
                if body is not None and response.status_code in (307, 308):
                    raise Blocked
                url = urljoin(url, response.headers["location"])
                body = None
                continue
            if response.status_code in (401, 403):
                raise Blocked
            if response.status_code != 200:
                raise web.FetchError("Search failed")
            data, truncated = await web.read_body(response)
            if truncated:
                raise web.FetchError("Search response too large")
            kind = response.headers.get("content-type", "")
            return web.Page(url, 200, kind.partition(";")[0].strip().lower(),
                            web.decode(data, kind), False)
        finally:
            await response.aclose()
    raise web.FetchError("Too many redirects")


def _search_form(root, page_url, query):
    for form in root.iter("form"):
        inputs = [n for n in form.iter("input") if n.get("name") and "disabled" not in n.attrib]
        if form.xpath('.//input[@type="password"]') or any(n.type == "password" for n in inputs):
            continue
        fields = [n for n in inputs if n.type == "search" or n.get("role") == "searchbox"]
        if not fields:
            labels = [n.text_content().strip().casefold() for n in form.iter("button")]
            labels.extend((n.value or "").casefold() for n in inputs if n.type == "submit")
            if form.get("role") == "search" or form.xpath("ancestor::search") or "search" in labels:
                fields = [n for n in inputs if n.type == "text"]
        if len(fields) != 1:
            continue
        field = fields[0]
        values = [(n.name, n.value or "") for n in inputs if n.type == "hidden" and n.name != field.name]
        encoded = urlencode([*values, (field.name, query)])
        action = urljoin(page_url, form.get("action") or page_url)
        method = (form.get("method") or "get").lower()  # the HTML default
        if method == "get":
            return urlsplit(action)._replace(query=encoded, fragment="").geturl(), None
        encoding = "application/x-www-form-urlencoded"
        if method == "post" and form.get("enctype", encoding).lower() == encoding:
            return action, encoded.encode("ascii"), encoding
    return None


def _openapi_search(spec, origin, query):
    """Narrow OpenAPI 3 subset: one declared search operation, one text input."""
    if not str(spec["openapi"]).startswith("3.") or "servers" in spec:
        raise ValueError("Unsupported OpenAPI version or server override")
    operations = []
    for path, entry in spec["paths"].items():
        if not path.startswith("/") or any(c in path for c in "{}?#"):
            continue
        for method in ("get", "post"):
            op = entry.get(method, {})
            if op.get("operationId") != "search":
                continue
            if "servers" in op or "servers" in entry or entry.get("parameters"):
                raise ValueError("Unsupported search operation")
            target = origin + path
            if method == "get":
                param, = op["parameters"]
                if param["in"] != "query" or param["schema"]["type"] != "string":
                    raise ValueError("Expected one query string")
                operations.append((target + "?" + urlencode({param["name"]: query}), None))
            else:
                schema = op["requestBody"]["content"]["application/json"]["schema"]
                (name, field), = schema["properties"].items()
                if op.get("parameters") or schema["type"] != "object" or field["type"] != "string":
                    raise ValueError("Expected one JSON string")
                operations.append((target, json.dumps({name: query}).encode(), "application/json"))
    operation, = operations
    return operation


def _parse(page, query, submit):
    if page.media_type.endswith("json") or page.text.lstrip().startswith(("{", "[")):
        data = json.loads(page.text)
        if submit and isinstance(data, dict) and "openapi" in data:
            try:
                return _openapi_search(data, accounts.origin_of(page.url), query), []
            except (AttributeError, KeyError, TypeError) as exc:
                raise ValueError("Invalid search description") from exc
        rows = data.get("results") if isinstance(data, dict) else data
        if not isinstance(rows, list):
            raise ValueError("Unknown search response")
        return None, rows
    if page.media_type not in ("text/html", "application/xhtml+xml", ""):
        raise ValueError("Unexpected search response type")
    root = html.document_fromstring(page.text.encode(), parser=html.HTMLParser(encoding="utf-8"))
    if submit and (form := _search_form(root, page.url, query)):
        return form, []
    if accounts.shows_login(page):
        raise Blocked
    for node in root.xpath("//nav|//footer|//form|//script|//style|//*[@hidden]"):
        node.drop_tree()
    containers = root.xpath("//main|//*[@role='main']") or [root]
    rows = []
    for link in containers[0].xpath(".//a[@href]")[:500]:
        text = " ".join(link.text_content().split()) or link.get("title")
        if not text or link.get("href", "").startswith("#"):
            continue
        group = next(link.iterancestors("article", "li"), None)
        snippet = " ".join(group.text_content().split())[:1500] if group is not None else None
        times = group.xpath(".//time/@datetime") if group is not None else []
        rows.append(dict(url=link.get("href"), title=text, snippet=snippet,
                         date=times[0] if len(times) == 1 else None))
    return None, rows


def _candidates(rows, page, query, origin):
    terms = role_terms(query)
    candidates = []
    for row in rows[:500]:
        if not isinstance(row, dict) or not isinstance(row.get("url"), str) or not row["url"]:
            continue
        try:
            url = urljoin(page.url, row["url"])
            if not _sister(origin, url) or url == page.url:
                continue
            title, snippet = row.get("title"), row.get("snippet")
            score = coverage(terms, f"{title or ''} {snippet or ''}")
            candidates.append(SearchCandidate(url=url, title=title, snippet=snippet,
                                              relevance_score=score, date=as_day(row.get("date"))))
        except ValueError:
            continue
    return candidates


class BenchmarkProvider:
    def __init__(self, account: Account | None = None):
        self._account = account

    async def search(self, query: str, *, search_url: str | None) -> list[SearchCandidate] | ErrorReply:
        if not search_url or not search_url.lower().startswith(("https://", "http://")):
            return unsupported()
        try:
            origin = accounts.origin_of(search_url)
            if not origin or "-" not in urlsplit(origin).hostname.split(".")[0].strip("-"):
                raise Blocked
            session = accounts.sessions.get(search_url, self._account)
            if session and self._account:
                await accounts.ensure(session, self._account)
            else:
                session = accounts.Session(origin, "")
            async with web.new_client() as client:
                page = await _read(client, session, search_url)
                form, rows = await asyncio.to_thread(_parse, page, query, True)
                if form:
                    page = await _read(client, session, *form)
                    _, rows = await asyncio.to_thread(_parse, page, query, False)
            return await asyncio.to_thread(_candidates, rows, page, query, origin)
        except Blocked:
            return ErrorReply(error=Error(code="blocked", message="Benchmark search blocked"))
        except (web.FetchError, httpx.HTTPError, ValueError, etree.LxmlError, RecursionError):
            return ErrorReply(error=Error(code="internal", message="Benchmark search failed"))
