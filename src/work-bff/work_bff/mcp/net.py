"""Where MCP traffic may go.

Two rules (W2 D18, T14, T16):

- The person's papaia token and identity headers go only to internal hosts: container names
  without a dot, or hosts the operator lists in WORK_MCP_INTERNAL_HOSTS. The catalogue cannot
  change that list.
- External servers and their authorization servers are reached over HTTPS only, at public
  addresses only. The host is resolved once, every address must be public, and the connection
  goes to exactly the checked address (no second lookup a changed DNS answer could redirect),
  while TLS still checks the certificate against the host name.
"""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable
from urllib.parse import urlsplit

import anyio
import httpx

from work_bff.mcp.model import McpError

Resolver = Callable[[str, int], list[str]]


def host_matches(host: str, entries: tuple[str, ...]) -> bool:
    host = host.lower().rstrip(".")
    for entry in entries:
        if entry.startswith("."):
            if host.endswith(entry) or host == entry[1:]:
                return True
        elif host == entry.rstrip("."):
            return True
    return False


def is_internal_url(url: str, extra_hosts: tuple[str, ...]) -> bool:
    """True for container names without a dot and for the operator's internal hosts."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    if not host or parts.scheme not in ("http", "https"):
        return False
    if "." not in host and ":" not in host and host != "localhost":
        return True
    return host_matches(host, extra_hosts)


def system_resolver(host: str, port: int) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise McpError("host_unknown", host, 422) from exc
    return [str(info[4][0]) for info in infos]


def is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


async def public_address(host: str, port: int, resolver: Resolver) -> str:
    addresses = await anyio.to_thread.run_sync(resolver, host, port)
    if not addresses:
        raise McpError("host_unknown", host, 422)
    for address in addresses:
        if not is_public(address):
            raise McpError("host_not_allowed", host, 422)
    return addresses[0]


class ExternalTransport(httpx.AsyncBaseTransport):
    """HTTPS to public addresses only, pinned to the address that was checked."""

    def __init__(self, inner: httpx.AsyncBaseTransport, resolver: Resolver) -> None:
        self._inner = inner
        self._resolver = resolver

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        url = request.url
        if url.scheme != "https":
            raise McpError("https_required", str(url.host), 422)
        host = url.host
        address = await public_address(host, url.port or 443, self._resolver)
        # The Host header was set from the name when the request was built; the TLS handshake
        # names the host too, so the certificate is checked against it, not the address.
        request.url = url.copy_with(host=address)
        request.extensions = {**request.extensions, "sni_hostname": host}
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()
