"""Safe HTTP fetcher. Every hop is validated, then connected to by its validated IP address."""
import asyncio
import re
import zlib
from dataclasses import dataclass, field

import httpx

from app.core import deadline
from app.core.security import Blocked, Destination, validate_destination

MAX_BYTES = 8 * 1024 * 1024  # downloaded and decompressed
MAX_HOPS = 5
LOOKUP_TRIES = 3
REDIRECTS = (301, 302, 303, 307, 308)
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; SaaramSearch/0.1)",
    "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.5",
    "Accept-Language": "en;q=0.9,*;q=0.5",
    "Accept-Encoding": "gzip",
}
# Wikimedia asks clients to say where they can be read about. Some other sites refuse a name with an address in it.
WIKIMEDIA = {"User-Agent": "Mozilla/5.0 (compatible; SaaramSearch/0.1; +https://github.com/SRUJAN-cpu/saaram-search)"}


class FetchError(Exception):
    """The page could not be retrieved. The message is a constant and safe to return."""


@dataclass(frozen=True)
class Raw:
    url: str
    status: int
    headers: httpx.Headers
    body: bytes
    truncated: bool


@dataclass(frozen=True)
class Page:
    url: str
    status: int
    media_type: str
    text: str
    truncated: bool
    body: bytes = field(default=b"", repr=False)


def new_client() -> httpx.AsyncClient:
    # One client per fetch, so cookies never cross requests. trust_env=False ignores proxies.
    return httpx.AsyncClient(trust_env=False, follow_redirects=False)


def pinned_request(client: httpx.AsyncClient, target: Destination, address: str,
                   method: str = "GET", headers=None, content: bytes | None = None) -> httpx.Request:
    """Connect to the checked address; keep the real name for Host, SNI and certificates."""
    return client.build_request(
        method, target.url.copy_with(host=address, fragment=None), content=content,
        headers=HEADERS | (WIKIMEDIA if target.url.host.endswith(".wikipedia.org") else {}) | (headers or {}) | {"Host": target.url.netloc.decode("ascii")},
        extensions={"sni_hostname": target.url.raw_host.decode("ascii")},
        timeout=min(10.0, deadline.current.get().remaining()),
    )


async def send(client: httpx.AsyncClient, target: Destination, **options) -> httpx.Response:
    for address in target.addresses:
        try:
            return await client.send(pinned_request(client, target, address, **options),
                                     stream=True)
        except (httpx.ConnectError, httpx.ConnectTimeout):
            continue
    raise FetchError("Could not connect to the site")


async def read_body(response: httpx.Response) -> tuple[bytes, bool]:
    """Read at most MAX_BYTES. Decompression is bounded too, so a gzip bomb cannot expand."""
    encoding = response.headers.get("content-encoding", "identity").strip().lower()
    if encoding not in ("identity", "", "gzip", "x-gzip"):
        raise FetchError("Unsupported content encoding")
    unzip = zlib.decompressobj(31) if "gzip" in encoding else None
    body = bytearray()
    received = 0
    async for chunk in response.aiter_raw():
        deadline.current.get().remaining()
        received += len(chunk)
        try:
            body += unzip.decompress(chunk, MAX_BYTES + 1 - len(body)) if unzip else chunk
        except zlib.error:
            raise FetchError("Damaged response body") from None
        if len(body) > MAX_BYTES or received > MAX_BYTES:
            return bytes(body[:MAX_BYTES]), True
    return bytes(body), bool(unzip and not unzip.eof and body)


def decode(body: bytes, content_type: str) -> str:
    declared = re.search(r"charset\s*=\s*[\"']?([\w.:-]+)", content_type, re.I)
    meta = re.search(rb"<meta[^>]{0,200}charset\s*=\s*[\"']?([\w.:-]+)", body[:4096], re.I)
    names = [declared and declared[1], meta and meta[1].decode("ascii", "ignore"), "utf-8"]
    if body.startswith(b"\xef\xbb\xbf"):
        names = ["utf-8-sig"]
    elif body.startswith((b"\xff\xfe", b"\xfe\xff")):
        names = ["utf-16"]
    for name in filter(None, names):
        try:
            # A body cut at the size limit can end inside a character; tolerate only that.
            return body.decode(name)
        except UnicodeDecodeError as exc:
            if exc.start >= len(body) - 4:
                return body.decode(name, "ignore")
        except (LookupError, ValueError):
            continue
    return body.decode("cp1252", "replace")


async def check(raw: str, redirect_from: Destination | None = None) -> Destination:
    """The shared policy check, retried when only the name lookup failed.

    The policy reports both cases as Blocked. A failed lookup carries the OSError as its context;
    a forbidden address never does, and is never retried.
    """
    for attempt in range(LOOKUP_TRIES):
        try:
            return await validate_destination(raw, redirect_from=redirect_from)
        except Blocked as exc:
            if not isinstance(exc.__context__, OSError):
                raise
        await asyncio.sleep(min(0.3 * (attempt + 1), deadline.current.get().remaining()))
    raise FetchError("Could not look up the site's address")


async def fetch_raw(raw: str, session=None, **options) -> Raw:
    """Raises Blocked (policy), FetchError (site) or TimeoutError. Only GET follows redirects.

    With a session (account.Session), its cookies go to its own origin only, and a form post
    may be answered by a redirect, which is then followed as a plain GET without the body.
    """
    target = await check(raw)
    async with new_client() as client:
        for _ in range(MAX_HOPS + 1):
            try:
                cookies = session.header(target.url) if session else {}
                response = await send(client, target, **options | {
                    "headers": (options.get("headers") or {}) | cookies})
                try:
                    if session:
                        session.store(response, target.url)
                    location = response.headers.get("location")
                    if response.status_code in REDIRECTS and location:
                        client.cookies.clear()
                        if options.get("method", "GET") != "GET":
                            if session is None or response.status_code not in (301, 302, 303):
                                raise FetchError("Unexpected redirect")
                            options = {}
                        target = await check(location, redirect_from=target)
                        continue
                    body, truncated = await read_body(response)
                finally:
                    await response.aclose()
            except httpx.HTTPError:
                raise FetchError("Could not read the page") from None
            return Raw(str(target.url), response.status_code, response.headers, body, truncated)
    raise FetchError("Too many redirects")


async def fetch(raw: str, session=None, **options) -> Page:
    got = await fetch_raw(raw, session, **options)
    content_type = got.headers.get("content-type", "")
    media_type = content_type.partition(";")[0].strip().lower()
    text = "" if media_type == "application/pdf" else decode(got.body, content_type)
    return Page(got.url, got.status, media_type, text, got.truncated, got.body)
