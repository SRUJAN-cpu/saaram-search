"""Offline web: DNS and HTTP are replaced, all pages are invented."""
import asyncio

import httpx
import pytest

from app.context import fetch, service


def served(content=b"", kind="text/html", status=200, **headers):
    return status, {"content-type": kind} | headers, content


@pytest.fixture
def web(monkeypatch):
    """Serve `pages` (URL -> HTML, served(...) or a function of the request) through the real fetcher."""
    pages, seen = {}, []

    async def resolve(host, port, type):
        address = {"inside.example": "10.0.0.1", "127.0.0.1": host,
                   "localhost": "127.0.0.1"}.get(host, "8.8.8.8")
        return [(None, None, None, None, (address, port))]

    def respond(request):
        assert request.url.host == "8.8.8.8", "must connect to the validated address"
        url = f"{request.url.scheme}://{request.headers['host']}{request.url.raw_path.decode()}"
        assert request.extensions["sni_hostname"] == request.headers["host"].split(":")[0]
        seen.append((url, request))
        page = pages.get(url, served(status=404))
        if callable(page):
            page = page(request)
        if isinstance(page, str):
            page = served(page.encode(), "text/html; charset=utf-8")
        status, headers, content = page
        # A stream keeps the bytes encoded, as a real server would send them.
        return httpx.Response(status, headers=headers, stream=httpx.ByteStream(content))

    monkeypatch.setattr(service, "snapshots", service.Snapshots())
    monkeypatch.setattr(fetch, "new_client", lambda: httpx.AsyncClient(
        transport=httpx.MockTransport(respond), trust_env=False, follow_redirects=False))
    monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo",
                        lambda self, host, port, type: resolve(host, port, type))
    pages["seen"] = seen
    return pages
