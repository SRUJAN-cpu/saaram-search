import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest
from lxml import html

from app.core.security import Blocked, validate_browser_request, validate_destination


def test_fixture_only(fictional_search, local_transport):
    url, = fictional_search("indigo")
    assert fictional_search("missing") == []
    with httpx.Client(transport=local_transport, trust_env=False) as client:
        assert html.fromstring(client.get(url).content).findtext("h1") == "Moonloom"
        with pytest.raises(ValueError):
            client.get("https://example.org/")
    with pytest.raises(Blocked):
        asyncio.run(validate_destination(url))


@pytest.mark.parametrize("raw", [
    "file:///a", "ftp://example.org/", "https://name:password@example.org/",
    "http://[::1]", "http://127.0.0.1", "http://169.254.169.254/",
    "http://[::ffff:127.0.0.1]/", "http://224.0.0.1/", "http://100.64.0.1",
    "http://10.0.0.1/", "http://[fd00::1]/", "https://example.org:0/",
    "http://[64:ff9b::7f00:1]/", "http://[64:ff9b::a00:1]/", "http://[64:ff9b::a9fe:a9fe]/",
    "http://[64:ff9b::6440:1]/", "http://[64:ff9b:1::808:808]/",
])
def test_blocked(raw):
    with pytest.raises(Blocked):
        asyncio.run(validate_browser_request(raw))


def test_each_hop(monkeypatch):
    async def check():
        public = (None, None, None, None, ("8.8.8.8", 443))
        private = (None, None, None, None, ("192.168.1.1", 443))
        dns = AsyncMock(return_value=[public])
        monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", dns)
        origin = "https://example.org"
        start = await validate_destination(origin, credential_origin=origin)
        assert start.addresses == ("8.8.8.8",)
        assert (await validate_destination("/next", redirect_from=start)).url.path == "/next"
        for other in ("//other.example", "http://example.org", "https://example.org:444"):
            with pytest.raises(Blocked):
                await validate_destination(other, redirect_from=start, credential_origin=origin)
        dns.return_value = [public, private]
        with pytest.raises(Blocked):
            await validate_destination("/again", redirect_from=start)
        with pytest.raises(Blocked):
            await validate_browser_request(origin + "/script")
        dns.side_effect = OSError()
        with pytest.raises(Blocked):
            await validate_destination(origin)
    asyncio.run(check())


def test_nat64_is_judged_by_its_ipv4_address():
    found = asyncio.run(validate_destination("https://[64:ff9b::808:808]/"))
    assert found.addresses == ("64:ff9b::808:808",)
