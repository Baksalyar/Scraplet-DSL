from __future__ import annotations

import ipaddress
import socket
import warnings
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlparse

import httpx

_ALLOWED_SCHEMES = frozenset({"http", "https"})


@dataclass(frozen=True)
class FetchResult:
    body: str
    status: int
    final_url: str
    headers: Mapping[str, str]


class Fetcher(Protocol):
    def fetch(
        self, url: str, *, timeout: float | None = None, headers: Mapping[str, str] | None = None
    ) -> FetchResult:
        raise NotImplementedError


class HttpxFetcher:
    def __init__(
        self,
        *,
        timeout: float = 20.0,
        max_bytes: int = 2_000_000,
        max_redirects: int = 5,
        allow_domains: tuple[str, ...] | None = None,
        block_private_networks: bool = True,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        if allow_domains is None:
            warnings.warn(
                "HttpxFetcher allows all public http(s) hosts when allow_domains is unset; "
                "configure allow_domains to restrict egress",
                UserWarning,
                stacklevel=2,
            )
        self._timeout = timeout
        self._max_bytes = max_bytes
        self._max_redirects = max_redirects
        self._allow_domains = allow_domains
        self._block_private_networks = block_private_networks
        self._headers = headers or {}

    def fetch(
        self, url: str, *, timeout: float | None = None, headers: Mapping[str, str] | None = None
    ) -> FetchResult:
        effective_timeout = self._timeout if timeout is None else timeout

        # Host-configured headers take precedence over untrusted adapter values.
        request_headers = httpx.Headers(headers)
        request_headers.update(self._headers)

        # Validate the initial URL (scheme + allowlist) before opening any
        # socket. This prevents contacting hosts that the caller has not
        # explicitly permitted.
        self._validate_url(url)

        with httpx.Client(
            headers=request_headers,
            timeout=effective_timeout,
            follow_redirects=False,
        ) as client:
            request = client.build_request("GET", url)
            response = client.send(request, stream=True)
            try:
                # Walk redirects manually so that every Location is validated
                # against the allowlist and the redirect cap before the client
                # issues the next request.
                redirects_followed = 0
                while _is_redirect(response) and response.next_request is not None:
                    if redirects_followed >= self._max_redirects:
                        raise httpx.HTTPError(f"too many redirects (>{self._max_redirects})")
                    next_request = response.next_request
                    next_url = str(next_request.url)
                    self._validate_url(next_url)
                    response.close()
                    response = client.send(next_request, stream=True)
                    redirects_followed += 1

                # HTTP status codes are data, not errors: a 404/410/500 response
                # is returned as a normal FetchResult so adapter logic can branch
                # on the status (via save_status_as). Only transport-level and
                # policy failures (scheme/host/redirect/size/UTF-8/timeout) raise.
                # Stream the body so we never buffer more than `max_bytes`
                # into memory and we can abort the request early on oversize
                # responses.
                body_bytes = self._read_bounded_body(response)
                try:
                    content = body_bytes.decode("utf-8")
                except UnicodeDecodeError as exc:
                    raise httpx.HTTPError(f"response is not valid UTF-8: {exc}") from exc

                resp_headers = {key.lower(): value for key, value in response.headers.items()}
                status = response.status_code
                final_url = str(response.url)
            finally:
                response.close()

        return FetchResult(
            body=content,
            status=status,
            final_url=final_url,
            headers=resp_headers,
        )

    def _validate_url(self, url: str) -> None:
        """Reject URLs whose scheme is unsupported or whose host is not
        in the allowlist (when an allowlist is configured)."""
        parsed = urlparse(url)
        scheme = (parsed.scheme or "").lower()
        if scheme not in _ALLOWED_SCHEMES:
            raise httpx.HTTPError(f"unsupported URL scheme: {scheme!r}")
        host = (parsed.hostname or "").lower()
        if not host:
            raise httpx.HTTPError(f"URL is missing a host: {url!r}")
        if self._allow_domains is not None and not _host_allowed(host, self._allow_domains):
            raise httpx.HTTPError(f"domain not allowed: {host}")
        if self._block_private_networks and _host_resolves_to_private_network(host):
            raise httpx.HTTPError(f"host resolves to a private or local network: {host}")

    def _read_bounded_body(self, response: httpx.Response) -> bytes:
        """Read the response body in chunks, aborting when `max_bytes` is
        exceeded. The connection is closed as soon as the limit trips so the
        server is not allowed to keep streaming."""
        chunks: list[bytes] = []
        total = 0
        for chunk in response.iter_bytes():
            if not chunk:
                continue
            total += len(chunk)
            if total > self._max_bytes:
                raise httpx.HTTPError(f"response too large (>{self._max_bytes} bytes)")
            chunks.append(chunk)
        return b"".join(chunks)


def _is_redirect(response: httpx.Response) -> bool:
    return response.status_code in {301, 302, 303, 307, 308} and "location" in response.headers


def _host_allowed(host: str, allow_domains: tuple[str, ...]) -> bool:
    normalized = host.lower().strip(".")
    for domain in allow_domains:
        candidate = domain.lower().strip(".")
        if normalized == candidate or normalized.endswith(f".{candidate}"):
            return True
    return False


def _host_resolves_to_private_network(host: str) -> bool:
    try:
        addresses = {ipaddress.ip_address(host)}
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise httpx.HTTPError(f"failed to resolve host: {host}") from exc
        addresses = {ipaddress.ip_address(info[4][0]) for info in infos}

    return any(_is_private_or_local_address(address) for address in addresses)


def _is_private_or_local_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return (
        address.is_private
        or address.is_loopback
        or address.is_link_local
        or address.is_multicast
        or address.is_reserved
        or address.is_unspecified
    )
