"""Check every destination before connecting. The caller must pin a returned IP."""
import asyncio
import socket
from dataclasses import dataclass
from ipaddress import IPv4Address, ip_address, ip_network

import httpx


class Blocked(ValueError):
    pass


@dataclass(frozen=True)
class Destination:
    url: httpx.URL
    addresses: tuple[str, ...]


def parse_url(raw: str) -> httpx.URL:
    if "\\" in raw or any(c.isspace() or ord(c) < 32 for c in raw):
        raise Blocked
    try:
        url = httpx.URL(raw)
    except (ValueError, httpx.InvalidURL) as exc:
        raise Blocked from exc
    if (url.scheme not in ("http", "https") or not url.host or url.userinfo
            or "%" in url.host or url.port == 0):
        raise Blocked
    return url


NAT64 = ip_network("64:ff9b::/96")


def public(address: str) -> bool:
    ip = ip_address(address)
    if ip.version == 6 and ip in NAT64 and "%" not in address:
        # IPv6-only networks reach IPv4 sites this way. Judge the IPv4 address inside.
        return public(str(IPv4Address(int(ip) & 0xFFFFFFFF)))
    if not ip.is_global or ip.is_multicast or ip.is_reserved or "%" in address:
        return False
    if ip.version == 6:
        return (ip in ip_network("2000::/3") and not ip.sixtofour
                and not ip.teredo and ip not in ip_network("3fff::/20"))
    return ip not in ip_network("192.0.0.0/24")


async def validate_destination(raw: str, *, redirect_from: Destination | None = None,
                               credential_origin: str | None = None) -> Destination:
    """Also used for browser subrequests. credential_origin must be trusted independently."""
    if redirect_from:
        if "\\" in raw or any(c.isspace() or ord(c) < 32 for c in raw):
            raise Blocked
        try:
            raw = str(redirect_from.url.join(raw))
        except (ValueError, httpx.InvalidURL) as exc:
            raise Blocked from exc
    url = parse_url(raw)
    if credential_origin is not None:
        origin = parse_url(credential_origin)
        if url.scheme != "https" or (url.scheme, url.netloc) != (origin.scheme, origin.netloc):
            raise Blocked
    try:
        records = await asyncio.get_running_loop().getaddrinfo(
            url.raw_host.decode("ascii"), url.port or (443 if url.scheme == "https" else 80),
            type=socket.SOCK_STREAM,
        )
        addresses = tuple(dict.fromkeys(record[4][0] for record in records))
        if not addresses or not all(map(public, addresses)):
            raise Blocked
    except (OSError, ValueError):
        raise Blocked from None
    return Destination(url, addresses)


async def validate_browser_request(raw: str, *, credential_origin: str | None = None):
    return await validate_destination(raw, credential_origin=credential_origin)
