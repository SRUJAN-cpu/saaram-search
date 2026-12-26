"""Run a page's scripts in a browser that has no network of its own.

Every request the page makes is intercepted and answered by the checked, IP-pinned fetcher.
Anything not intercepted meets a dead proxy, so a gap fails closed. With an account, the browser
never holds its cookies: the fetcher adds them, for that site only, and the page may only read.
"""
import asyncio
import os

from app.context import fetch as web
from app.core import deadline
from app.core.security import Blocked, parse_url

MAX_REQUESTS = 120
MAX_TOTAL_BYTES = 24 * 1024 * 1024
MAX_SECONDS = 10.0
MAX_SCROLLS = 25
QUIET_SECONDS = 0.4  # no request in flight for this long counts as finished
RESERVE_SECONDS = 3.0  # left for parsing and the reply
SKIP = {"image", "media", "font", "websocket", "eventsource", "manifest", "ping", "texttrack"}
PASS_ON = ("accept", "content-type", "x-requested-with", "origin", "referer")
DROP_HEADERS = {"content-encoding", "content-length", "transfer-encoding", "set-cookie",
                "connection", "keep-alive"}
ARGS = ["--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
        "--webrtc-ip-handling-policy=disable_non_proxied_udp", "--disable-background-networking"]
NO_SIDE_CHANNELS = "for (const n of ['RTCPeerConnection', 'webkitRTCPeerConnection', 'WebTransport'])" \
                   " { try { delete window[n] } catch {} }"
# Chart.js and Highcharts keep the exact plotted values; write them next to the drawing as a table.
CHART_VALUES = """() => {
  const put = (host, title, head, rows) => {
    if (!host || !rows.length) return;
    const table = document.createElement('table');
    table.setAttribute('data-saaram-chart', '');
    const line = (cells, tag) => { const tr = document.createElement('tr');
      for (const c of cells) { const e = document.createElement(tag);
        e.textContent = c == null ? '' : typeof c === 'object' ? JSON.stringify(c) : String(c);
        tr.append(e); } table.append(tr); };
    const caption = document.createElement('caption'); caption.textContent = title || 'Chart';
    table.append(caption); line(head, 'th');
    for (const r of rows.slice(0, 2000)) line(r, 'td');
    host.after(table);
  };
  try { for (const c of Object.values(window.Chart?.instances ?? {})) {
    const { labels = [], datasets = [] } = c.data; const t = c.options?.plugins?.title?.text;
    const n = Math.max(labels.length, ...datasets.map(d => d.data.length));
    put(c.canvas, [t].flat().join(' ') || c.canvas.getAttribute('aria-label'),
        ['', ...datasets.map(d => d.label ?? 'Value')],
        Array.from({ length: n }, (_, i) => [labels[i], ...datasets.map(d => d.data[i])]));
  } } catch {}
  try { for (const c of window.Highcharts?.charts ?? []) { if (!c) continue;
    // Match categories explicitly. A missing point must not shift later values.
    const s = c.series.filter(x => x.visible);
    const rows = [], byCategory = new Map();
    s.forEach((series, column) => {
      const occurrences = new Map();
      for (const point of series.data.slice(0, 2000)) {
        if (!point) continue;
        const label = point.category ?? point.name;
        const index = occurrences.get(label) ?? 0;
        occurrences.set(label, index + 1);
        const group = byCategory.get(label) ?? [];
        let row = label == null ? null : group[index];
        if (!row) {
          if (rows.length >= 2000) continue;
          row = [label, ...s.map(() => null)];
          rows.push(row);
          group.push(row);
          byCategory.set(label, group);
        }
        row[column + 1] = point.y;
      }
    });
    put(c.renderTo, c.title?.textStr, ['', ...s.map(x => x.name)], rows);
  } } catch {}
}"""

slots = asyncio.Semaphore(2)


class Unavailable(Exception):
    """Scripts were not run. The message is a constant and safe to return."""


class Gate:
    """Answers the browser's requests; the page itself comes from the copy already fetched."""

    def __init__(self, page: web.Page, budget: deadline.Deadline, session=None):
        self.page, self.budget, self.session = page, budget, session
        self.requests = self.bytes = self.pending = 0
        self.changed = asyncio.get_running_loop().time()
        self.origin = self.origin_of(page.url)

    @staticmethod
    def origin_of(url: str):
        parsed = parse_url(url)
        return parsed.scheme, parsed.netloc

    async def quiet(self, stop: float):
        """Return once nothing has been in flight for a moment, or at `stop`."""
        clock = asyncio.get_running_loop().time
        self.changed = clock()
        while clock() < stop and (self.pending or clock() - self.changed < QUIET_SECONDS):
            await asyncio.sleep(0.05)

    async def handle(self, route):
        self.pending += 1
        try:
            await self.answer(route)
        except asyncio.CancelledError:
            raise
        except Exception:  # Blocked, FetchError, TimeoutError, or the browser is closing
            try:
                await route.abort()
            except Exception:
                pass
        finally:
            self.pending -= 1
            self.changed = asyncio.get_running_loop().time()

    async def answer(self, route):
        deadline.current.set(self.budget)
        request = route.request
        document = request.resource_type == "document"
        if document and request.frame.parent_frame is not None or request.resource_type in SKIP:
            return await route.abort()
        if document and request.url == self.page.url and request.method == "GET":
            return await route.fulfill(status=200, content_type="text/html; charset=utf-8",
                                       body=self.page.text)
        self.requests += 1
        if self.requests > MAX_REQUESTS or self.bytes > MAX_TOTAL_BYTES:
            raise Blocked
        # Reads may go anywhere public. Other methods stay on the page's own site.
        own_site = self.origin_of(request.url) == self.origin
        may_post = own_site and self.session is None
        if request.method != "GET" and not (request.method == "POST" and may_post):
            raise Blocked
        headers = {k: v for k, v in request.headers.items() if k in PASS_ON}
        got = await web.fetch_raw(request.url, self.session, method=request.method,
                                  headers=headers, content=request.post_data_buffer)
        self.bytes += len(got.body)
        await route.fulfill(status=got.status, body=got.body, headers={
            k: v for k, v in got.headers.items() if k not in DROP_HEADERS})


async def settle(tab, gate: Gate, seconds: float) -> bool:
    """Wait for quiet, then scroll while that keeps adding content. True if more was coming."""
    clock = asyncio.get_running_loop().time
    stop = clock() + seconds
    size = -1
    for _ in range(MAX_SCROLLS):
        await gate.quiet(stop)
        # Completion requires a quiet interval and a stable second measurement.
        if clock() >= stop:
            return True
        now = await tab.evaluate("() => document.body.innerText.length")
        if clock() >= stop:
            return True
        if now <= size:
            return False
        size = now
        await tab.evaluate("() => window.scrollTo(0, document.body.scrollHeight)")
    return True


async def render(page: web.Page, session=None) -> tuple[str, str, bool]:
    """Return (HTML after scripts ran, final URL, whether more was still loading). Raises Unavailable; never Blocked."""
    try:
        from playwright.async_api import TimeoutError as BrowserTimeout, async_playwright
    except ImportError:
        raise Unavailable("It may need JavaScript, and no browser is installed.") from None
    budget = deadline.current.get()
    async with slots:
        seconds = min(MAX_SECONDS, budget.remaining() - RESERVE_SECONDS)
        if seconds < 2:
            raise Unavailable("It may need JavaScript, and there was no time left to run it.")
        source = None
        stop = asyncio.get_running_loop().time() + seconds
        try:
            async with asyncio.timeout(seconds + 1), async_playwright() as driver:
                browser = await driver.chromium.launch(
                    executable_path=os.getenv("CHROMIUM_PATH") or None, args=ARGS,
                    chromium_sandbox=True,
                    proxy={"server": "http://127.0.0.1:9", "bypass": "<-loopback>"})
                try:
                    context = await browser.new_context(
                        service_workers="block", accept_downloads=False,
                        user_agent=web.HEADERS["User-Agent"])
                    await context.add_init_script(NO_SIDE_CHANNELS)
                    await context.route_web_socket("**/*", lambda socket: socket.close())
                    gate = Gate(page, budget, session)
                    await context.route("**/*", gate.handle)
                    tab = await context.new_page()
                    context.on("page", lambda extra: asyncio.ensure_future(extra.close()))
                    # Launch time counts too. Reserve time to read the DOM and
                    # close Chromium even if navigation or page scripts stall.
                    try:
                        async with asyncio.timeout_at(stop - .5):
                            await tab.goto(page.url, wait_until="domcontentloaded", timeout=seconds * 700)
                            remaining = stop - asyncio.get_running_loop().time()
                            more = await settle(tab, gate, min(seconds - 2, remaining - .75))
                            await tab.evaluate(CHART_VALUES)
                    except (TimeoutError, BrowserTimeout):
                        more = True
                    source, address = await tab.content(), tab.url
                finally:
                    await browser.close()
        except asyncio.CancelledError:
            raise
        except Exception:
            if source is None:
                raise Unavailable("It may need JavaScript, and running it failed.") from None
            # A cleanup failure must not erase an already captured DOM.
            more = True
    if len(source.encode("utf-8", "ignore")) > web.MAX_BYTES:
        raise Unavailable("It grew past the size limit when its scripts ran.")
    return source, address, more
