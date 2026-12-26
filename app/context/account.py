"""Log in to a benchmark test site with the account a request supplies.

The organiser's guide says test sites are https://<site>-<token>.sites.hack.produck.dev and an
account is only for the site it came with. So an account is used only when the page and its
login_url share one such origin. Values are never logged, returned or sent anywhere else.
"""
import asyncio
import hashlib
import hmac
import re
import secrets
import time
from collections import OrderedDict
from urllib.parse import urlencode, urljoin

import httpx
from lxml import etree, html

from app.context import fetch as web
from app.contracts import Account
from app.core.security import Blocked, parse_url

TEST_SITE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.sites\.hack\.produck\.dev")
SESSION_SECONDS = 900
MAX_SESSIONS = 32
RETRY_SECONDS = 60  # do not hammer a site that refused the account
_process_key = secrets.token_bytes(32)


def origin_of(raw: str) -> str | None:
    """The origin of a benchmark test site, else None."""
    try:
        url = parse_url(raw)
    except Blocked:
        return None
    if url.scheme != "https" or url.port is not None or not TEST_SITE.fullmatch(url.host):
        return None
    return f"https://{url.host}"


class Session:
    """Cookies for exactly one origin. Has no repr of its contents."""

    def __init__(self, origin: str, key: str):
        self.origin, self.key = origin, key
        self.created = time.monotonic()
        self.logged_in = False
        self.failed_at = float("-inf")
        self._cookies: dict[str, str] = {}

    def covers(self, url: httpx.URL) -> bool:
        return f"{url.scheme}://{url.netloc.decode('ascii')}" == self.origin

    def header(self, url: httpx.URL) -> dict[str, str]:
        if not self._cookies or not self.covers(url):
            return {}
        return {"Cookie": "; ".join(f"{k}={v}" for k, v in self._cookies.items())}

    def load(self, raw: str) -> bool:
        """Accept a Cookie header value such as "a=1; b=2"."""
        for part in raw.split(";"):
            name, separator, value = part.strip().partition("=")
            if separator:
                self._set(name, value)
        return bool(self._cookies)

    def store(self, response: httpx.Response, url: httpx.URL):
        if not self.covers(url):
            return
        for line in response.headers.get_list("set-cookie"):
            first, *attributes = line.split(";")
            name, separator, value = first.strip().partition("=")
            gone = any(re.fullmatch(r"max-age\s*=\s*(?:0|-\d+)", a.strip(), re.I)
                       for a in attributes)
            if gone:
                self._cookies.pop(name, None)
            elif separator:
                self._set(name, value)

    def _set(self, name: str, value: str):
        if (re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]{1,128}", name) and len(value) <= 4096
                and len(self._cookies) < 40 and re.fullmatch(r"[\x20-\x7e]*", value)):
            self._cookies[name] = value


def session_key(origin: str, account: Account) -> str:
    """Different accounts never share a key. Keyed per process, so it reveals nothing."""
    parts = (origin, *(getattr(account, name).get_secret_value()
                       for name in ("username", "password", "login_url", "cookie")))
    message = b"".join(len(p.encode()).to_bytes(4, "big") + p.encode() for p in parts)
    return hmac.new(_process_key, message, hashlib.sha256).hexdigest()


def login_form(page: web.Page, username: str, password: str) -> tuple[str, bytes] | None:
    """(action URL, encoded body) of the page's login form, with its hidden fields kept."""
    try:
        root = html.document_fromstring(page.text.encode("utf-8", "ignore"),
                                        parser=html.HTMLParser(encoding="utf-8"))
    except (etree.ParserError, etree.XMLSyntaxError):
        return None
    for form in root.iter("form"):
        inputs = [node for node in form.iter("input") if node.get("name")]
        secret = [n for n in inputs if (n.get("type") or "").lower() == "password"]
        names = [n for n in inputs if (n.get("type") or "text").lower() in ("text", "email", "tel")]
        if len(secret) != 1 or not names:
            continue
        likely = [n for n in names if re.search(r"user|email|login|name", n.get("name"), re.I)]
        fields = [(n.get("name"), n.get("value") or "") for n in inputs
                  if (n.get("type") or "").lower() == "hidden"]
        fields += [((likely or names)[0].get("name"), username), (secret[0].get("name"), password)]
        return urljoin(page.url, (form.get("action") or "").strip()), urlencode(fields).encode()
    return None


def shows_login(page: web.Page) -> bool:
    return bool(re.search(r"<input[^>]{0,500}type\s*=\s*[\"']?password", page.text, re.I))


async def log_in(session: Session, account: Account) -> None:
    """Leaves session.logged_in False when the site does not accept the account."""
    username = account.username.get_secret_value()
    password = account.password.get_secret_value()
    page = await web.fetch(account.login_url.get_secret_value(), session=session)
    form = login_form(page, username, password)
    if form is None:
        if page.status < 400 and not shows_login(page) and session.header(httpx.URL(session.origin)):
            session.logged_in = True  # the supplied cookie was enough
            return
        form = (account.login_url.get_secret_value(),
                urlencode({"username": username, "password": password}).encode())
    action, body = form
    if origin_of(action) != session.origin:
        return  # never post the password to another site
    done = await web.fetch(action, session=session, method="POST", content=body, headers={
        "Content-Type": "application/x-www-form-urlencoded",
        "Origin": session.origin, "Referer": page.url})
    session.logged_in = (done.status < 400 and not shows_login(done)
                         and bool(session.header(httpx.URL(session.origin))))


class Sessions:
    def __init__(self):
        self.items: OrderedDict[str, Session] = OrderedDict()

    def get(self, url: str, account: Account | None) -> Session | None:
        """None when no account applies to this page; it is then fetched anonymously."""
        origin = origin_of(url)
        if account is None or origin is None:
            return None
        if origin_of(account.login_url.get_secret_value()) != origin:
            return None
        key = session_key(origin, account)
        found = self.items.get(key)
        if found is None or time.monotonic() - found.created > SESSION_SECONDS:
            found = self.items[key] = Session(origin, key)
            found.load(account.cookie.get_secret_value())
        self.items.move_to_end(key)
        while len(self.items) > MAX_SESSIONS:
            self.items.popitem(last=False)
        return found


sessions = Sessions()
_locks: OrderedDict[str, asyncio.Lock] = OrderedDict()


async def ensure(session: Session, account: Account) -> None:
    """Log in once per session, even when many requests arrive together."""
    lock = _locks.setdefault(session.key, asyncio.Lock())
    while len(_locks) > 4 * MAX_SESSIONS:
        _locks.popitem(last=False)
    async with lock:
        if session.logged_in or time.monotonic() - session.failed_at < RETRY_SECONDS:
            return
        supplied = dict(session._cookies)
        try:
            await log_in(session, account)
        except (web.FetchError, Blocked):
            pass  # the page itself may still be readable
        if not session.logged_in:
            session.failed_at = time.monotonic()
            session._cookies = supplied


async def renew(session: Session, account: Account) -> None:
    """The site showed a login form to a session that had worked: log in again, once."""
    session.logged_in = False
    session._cookies.clear()
    session.load(account.cookie.get_secret_value())
    await ensure(session, account)
