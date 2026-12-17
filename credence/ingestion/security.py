"""Security, URI Validation & SSRF Guard for Network Ingestion.

Ensures that arbitrary URL inputs provided to the evaluation pipeline, feed parser,
or Playwright dual-capture engine cannot be abused to perform Server-Side Request Forgery
(SSRF) attacks against private infrastructure or cloud metadata endpoints (e.g. 169.254.169.254).

Governed by Invariant 7 (Network Ingestion SSRF Guard & Billion Laughs Defense).
"""

from __future__ import annotations

import ipaddress
import re
import socket
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlparse

import httpx

_BLOCKED_HOSTNAMES = {
    "0",
    "0.0.0.0",  # noqa: S104
    "::",
    "::1",
    "instance-data",
    "internal",
    "local",
    "localhost",
    "metadata",
    "metadata.google.internal",
}

_VALID_DOMAIN_REGEX = re.compile(r"^(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,}$")
_NUMERIC_OR_HEX_HOST_REGEX = re.compile(r"^(?:\d+|0x[0-9a-f]+)(?:\.(?:\d+|0x[0-9a-f]+))*$")
_NAT64_WELL_KNOWN = ipaddress.IPv6Network("64:ff9b::/96")
_NAT64_LOCAL = ipaddress.IPv6Network("64:ff9b:1::/48")
MAX_INGESTION_PAYLOAD_BYTES = 10_485_760  # 10 MB maximum payload cap


def is_blocked_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Check if an IP address is private, loopback, link-local, CGNAT, non-global, or reserved.

    Unwraps IPv4-mapped IPv6, 6to4, Teredo, and NAT64 embeddings so IPv6 encodings of
    private/metadata IPv4 ranges cannot bypass SSRF checks.

    Args:
        ip_obj: The IPv4 or IPv6 address object to evaluate.

    Returns:
        True if the IP falls into a restricted/non-global network range, False otherwise.
    """
    if isinstance(ip_obj, ipaddress.IPv6Address):
        if ip_obj.ipv4_mapped is not None:
            return is_blocked_ip(ip_obj.ipv4_mapped)
        if ip_obj.sixtofour is not None and is_blocked_ip(ip_obj.sixtofour):
            return True
        if ip_obj.teredo is not None and (is_blocked_ip(ip_obj.teredo[0]) or is_blocked_ip(ip_obj.teredo[1])):
            return True
        if ip_obj in _NAT64_WELL_KNOWN:
            embedded_v4 = ipaddress.IPv4Address(int(ip_obj) & 0xFFFFFFFF)
            if is_blocked_ip(embedded_v4):
                return True
        if ip_obj in _NAT64_LOCAL:
            return True

    return (
        not ip_obj.is_global
        or ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_reserved
        or ip_obj.is_multicast
        or ip_obj.is_unspecified
    )


def _is_disallowed_hostname_literal(normalized_host: str) -> bool:
    """Return True if a normalized hostname matches blocked internal names or IP-mimic notations."""
    if not normalized_host or "%" in normalized_host:
        return True
    if normalized_host in _BLOCKED_HOSTNAMES or normalized_host.endswith((".internal", ".localhost")):
        return True
    return bool(
        normalized_host.isdigit()
        or normalized_host.startswith(("0x", "0X"))
        or re.match(r"^0\d+", normalized_host)
        or _NUMERIC_OR_HEX_HOST_REGEX.match(normalized_host)
    )


def _to_ascii_hostname(normalized_host: str) -> Optional[str]:
    """Convert Unicode/IDN hostname to ASCII A-label representation, or None if invalid."""
    try:
        return normalized_host.encode("idna").decode("ascii")
    except UnicodeError:
        return None


def _parse_and_validate_url_syntax(
    url: str,
    *,
    allow_local: bool = False,
    http_only: bool = False,
) -> Tuple[str, str, str, Optional[int], Optional[ipaddress.IPv4Address | ipaddress.IPv6Address]]:
    """Validate URL syntax, scheme, blocked hostnames, and IP literals without performing DNS.

    Returns:
        Tuple of ``(clean_url, raw_hostname, normalized_host, port, ip_literal_or_none)``.
        For non-HTTP ``text://`` or ``file://`` schemes (when permitted), ``raw_hostname`` and
        ``normalized_host`` are empty strings.

    Raises:
        ValueError: If the URL is malformed, uses a disallowed scheme, or targets a blocked host/IP.
    """
    if not url or any(ch in url for ch in ("\r", "\n", "\x00")):
        raise ValueError(f"Target URL '{url}' is empty or contains illegal control characters.")

    clean_url = url.strip()
    parsed = urlparse(clean_url)
    scheme = parsed.scheme.lower()

    if not http_only:
        if scheme == "text":
            return clean_url, "", "", None, None
        if scheme == "file":
            if allow_local:
                return clean_url, "", "", None, None
            raise ValueError(f"Target URL '{url}' uses disallowed 'file://' scheme.")

    if scheme not in ("http", "https"):
        raise ValueError(f"Target URL '{url}' uses unsupported scheme '{scheme}'.")

    raw_hostname = parsed.hostname
    if not raw_hostname:
        raise ValueError(f"Target URL '{url}' is missing a valid hostname.")

    normalized_host = raw_hostname.strip().lower().rstrip(".")
    if not normalized_host:
        raise ValueError(f"Target URL '{url}' has an empty normalized hostname.")

    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError(f"Target URL '{url}' contains an invalid port.") from exc

    ip_literal: Optional[ipaddress.IPv4Address | ipaddress.IPv6Address] = None
    try:
        ip_literal = ipaddress.ip_address(normalized_host)
    except ValueError:
        ip_literal = None

    if allow_local:
        return clean_url, raw_hostname, normalized_host, port, ip_literal

    if ip_literal is not None:
        if is_blocked_ip(ip_literal):
            raise ValueError(f"Target URL '{url}' resolves to blocked IP address '{ip_literal}'.")
        return clean_url, raw_hostname, normalized_host, port, ip_literal

    if _is_disallowed_hostname_literal(normalized_host):
        raise ValueError(f"Target URL '{url}' targets a blocked hostname or numeric IP alias.")

    return clean_url, raw_hostname, normalized_host, port, None


def is_safe_domain(hostname: str, require_resolvable: bool = False) -> bool:
    """Resolve and validate a domain name against SSRF blocklists.

    Args:
        hostname: The domain hostname string to evaluate.
        require_resolvable: If True, fails closed whenever active DNS resolution fails.

    Returns:
        True if hostname resolves safely to public IPs, False otherwise.
    """
    normalized = hostname.strip().lower().rstrip(".")
    if _is_disallowed_hostname_literal(normalized):
        return False

    try:
        addr_info = socket.getaddrinfo(normalized, None, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, OSError):
        if require_resolvable:
            return False
        ascii_host = _to_ascii_hostname(normalized)
        return bool(ascii_host and _VALID_DOMAIN_REGEX.match(ascii_host))

    if not addr_info:
        return False

    for _, _, _, _, sockaddr in addr_info:
        ip_raw = str(sockaddr[0]).split("%", 1)[0]
        try:
            ip = ipaddress.ip_address(ip_raw)
        except ValueError:
            return False
        if is_blocked_ip(ip):
            return False
    return True


def is_safe_url(url: str, allow_local: bool = False, require_resolvable: bool = False) -> bool:
    """Validate whether a candidate URL is safe for network ingestion.

    Args:
        url: The candidate URL string to evaluate.
        allow_local: If True, permits loopback/private IPs (used in hermetic test fixtures).
        require_resolvable: If True, requires active DNS resolution (fails closed on DNS error).

    Returns:
        True if URL is safe, False otherwise.
    """
    try:
        _clean, _raw_host, normalized_host, _port, ip_literal = _parse_and_validate_url_syntax(
            url,
            allow_local=allow_local,
            http_only=False,
        )
    except ValueError:
        return False

    if not normalized_host or allow_local or ip_literal is not None:
        return True

    return is_safe_domain(normalized_host, require_resolvable=require_resolvable)


def validate_safe_url(url: str, allow_local: bool = False, require_resolvable: bool = False) -> str:
    """Validate URL safety, returning the sanitized URL or raising ValueError.

    Args:
        url: The candidate URL string.
        allow_local: If True, permits loopback/private IPs for mock testing.
        require_resolvable: If True, requires active DNS resolution.

    Returns:
        The stripped, validated URL string.

    Raises:
        ValueError: If the URL is unsafe, malformed, or resolves to a blocked address.
    """
    if not is_safe_url(url, allow_local=allow_local, require_resolvable=require_resolvable):
        raise ValueError(f"Target URL '{url}' is unsafe or resolves to a blocked private/metadata network address.")
    return url.strip()


def resolve_and_pin_ip(url: str, allow_local: bool = False) -> Tuple[str, str]:
    """Perform single-resolution DNS pinning to prevent DNS rebinding attacks.

    Performs at most ONE ``socket.getaddrinfo`` lookup per call, validates EVERY returned
    address against ``is_blocked_ip`` when ``allow_local`` is False, and fails closed
    with ``ValueError`` on DNS errors, empty results, or non-HTTP(S) schemes.

    Args:
        url: Target HTTP/HTTPS URL string to resolve and pin.
        allow_local: If True, permits loopback/private IPs.

    Returns:
        A tuple of ``(pinned_ip_address, original_hostname)``.

    Raises:
        ValueError: If URL is non-HTTP(S), hostname cannot be resolved, or any resolved IP is blocked.
    """
    clean_url, raw_hostname, normalized_host, port, ip_literal = _parse_and_validate_url_syntax(
        url,
        allow_local=allow_local,
        http_only=True,
    )

    if allow_local:
        if normalized_host in ("localhost", "127.0.0.1"):
            return "127.0.0.1", raw_hostname
        if normalized_host == "::1":
            return "::1", raw_hostname

    if ip_literal is not None:
        return str(ip_literal), raw_hostname

    parsed = urlparse(clean_url)
    target_port = port or (443 if parsed.scheme.lower() == "https" else 80)

    try:
        addr_info = socket.getaddrinfo(normalized_host, target_port, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, OSError) as exc:
        raise ValueError(f"Unable to resolve host '{raw_hostname}' (fail-closed DNS): {exc}") from exc

    if not addr_info:
        raise ValueError(f"Unable to resolve host '{raw_hostname}' to any IP address.")

    validated_ips: list[str] = []
    for _, _, _, _, sockaddr in addr_info:
        ip_raw = str(sockaddr[0]).split("%", 1)[0]
        try:
            ip = ipaddress.ip_address(ip_raw)
        except ValueError as exc:
            raise ValueError(f"Resolved invalid IP '{ip_raw}' for host '{raw_hostname}'.") from exc
        if not allow_local and is_blocked_ip(ip):
            raise ValueError(f"Resolved IP '{ip_raw}' for host '{raw_hostname}' is in a blocked network range.")
        validated_ips.append(str(ip))

    return validated_ips[0], raw_hostname


def validate_safe_url_syntax(url: str, allow_local: bool = False, *, http_only: bool = False) -> str:
    """Validate URL syntax, scheme, blocked hostnames, and IP literals without performing DNS.

    Use this before handing an HTTP(S) URL to ``create_safe_async_client``, whose
    ``_PinnedIPAsyncTransport`` performs the single authoritative DNS resolution and IP pin
    at connect time (avoiding double-resolution TOCTOU windows).

    Raises:
        ValueError: If the URL is malformed, uses an illegal scheme, or targets a blocked host/IP.
    """
    clean_url, _raw_host, _norm_host, _port, _ip_literal = _parse_and_validate_url_syntax(
        url,
        allow_local=allow_local,
        http_only=http_only,
    )
    return clean_url


class _PinnedIPAsyncTransport(httpx.AsyncBaseTransport):
    """Async HTTP transport enforcing single-resolution DNS IP pinning on every request hop.

    Rewrites the outgoing transport request host to the validated pinned IP literal while
    preserving the original ASCII/IDNA ``Host`` header and TLS ``sni_hostname`` extension
    without mutating the caller's ``httpx.Request`` (so relative redirects, cookies, and
    ``response.url`` remain intact and SNI never leaks across redirect hops).
    """

    def __init__(
        self,
        *,
        allow_local: bool = False,
        inner_transport: Optional[httpx.AsyncBaseTransport] = None,
        verify: Any = True,
        limits: Optional[httpx.Limits] = None,
        trust_env: bool = False,
    ) -> None:
        self._allow_local = allow_local
        self._inner: httpx.AsyncBaseTransport = (
            inner_transport
            if inner_transport is not None
            else httpx.AsyncHTTPTransport(
                verify=verify,
                limits=limits if limits is not None else httpx.Limits(max_keepalive_connections=0),
                trust_env=trust_env,
            )
        )

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        """Resolve and pin target IP once, then forward pinned request to inner transport."""
        pinned_ip, _orig_host = resolve_and_pin_ip(str(request.url), allow_local=self._allow_local)

        formatted_ip = f"[{pinned_ip}]" if ":" in pinned_ip else pinned_ip
        pinned_url = request.url.copy_with(host=formatted_ip)

        ascii_orig_host = request.url.raw_host.decode("ascii")
        host_for_header = f"[{ascii_orig_host}]" if ":" in ascii_orig_host else ascii_orig_host
        default_port = 443 if request.url.scheme == "https" else 80
        if request.url.port is not None and request.url.port != default_port:
            host_header = f"{host_for_header}:{request.url.port}"
        else:
            host_header = host_for_header

        pinned_headers = httpx.Headers(request.headers)
        pinned_headers["host"] = host_header

        pinned_extensions = dict(request.extensions)
        if request.url.scheme == "https":
            pinned_extensions["sni_hostname"] = ascii_orig_host
        else:
            pinned_extensions.pop("sni_hostname", None)

        pinned_request = httpx.Request(
            method=request.method,
            url=pinned_url,
            headers=pinned_headers,
            stream=request.stream,
            extensions=pinned_extensions,
        )
        return await self._inner.handle_async_request(pinned_request)

    async def aclose(self) -> None:
        """Close the wrapped inner transport."""
        await self._inner.aclose()


def create_safe_async_client(
    timeout: float = 10.0,
    allow_local: bool = False,
    headers: Optional[Dict[str, str]] = None,
    **kwargs: Any,
) -> httpx.AsyncClient:
    """Create an AsyncClient with zero-TOCTOU DNS-pinned transport and redirect SSRF guards.

    Every initial request and redirect hop resolves DNS at most once inside
    ``_PinnedIPAsyncTransport`` via ``resolve_and_pin_ip``, pins the socket destination to the
    validated IP, and preserves ``Host`` and TLS ``sni_hostname``.

    Args:
        timeout: Request timeout in seconds.
        allow_local: If True, permits local/private IPs.
        headers: Default HTTP headers.
        **kwargs: Additional parameters forwarded to ``httpx.AsyncClient`` (``mounts`` is rejected).

    Returns:
        Configured ``httpx.AsyncClient`` with pinned-IP transport and redirect interception.
    """
    if "mounts" in kwargs:
        raise ValueError("Custom mounts are not permitted on SSRF-safe AsyncClient.")

    async def _on_response(response: httpx.Response) -> None:
        if response.is_redirect or response.status_code in (301, 302, 303, 307, 308):
            location = response.headers.get("Location")
            if location:
                resolved_target = str(response.url.join(location))
                validate_safe_url_syntax(resolved_target, allow_local=allow_local, http_only=True)

    raw_event_hooks = kwargs.pop("event_hooks", None) or {}
    request_hooks = list(raw_event_hooks.get("request", []))
    response_hooks = list(raw_event_hooks.get("response", [])) + [_on_response]

    inner_transport = kwargs.pop("transport", None)
    verify = kwargs.pop("verify", True)
    limits = kwargs.pop("limits", None)
    trust_env = kwargs.pop("trust_env", False)
    follow_redirects = kwargs.pop("follow_redirects", True)

    pinned_transport = _PinnedIPAsyncTransport(
        allow_local=allow_local,
        inner_transport=inner_transport,
        verify=verify,
        limits=limits,
        trust_env=trust_env,
    )

    client_headers = headers or {"User-Agent": "Credence-Security-Ingester/2.0"}

    return httpx.AsyncClient(
        timeout=timeout,
        follow_redirects=follow_redirects,
        headers=client_headers,
        transport=pinned_transport,
        trust_env=trust_env,
        event_hooks={"request": request_hooks, "response": response_hooks},
        **kwargs,
    )
