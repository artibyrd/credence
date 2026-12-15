"""Unit tests for SSRF egress containment, DNS-rebinding pinning, and mesh_tools redaction.

Covers Wave 1 Plan A Slice 3 (`P1-4` and `P0-2`):
- Strict IP blocklist (CGNAT 100.64.0.0/10, IPv4-mapped IPv6, 6to4, NAT64, link-local, RFC 1918, loopback).
- Fail-closed DNS resolution when `require_resolvable=True` and empty-result rejection.
- Single-resolution `resolve_and_pin_ip` with all-record validation (zero TOCTOU double lookup).
- Zero-TOCTOU `_PinnedIPAsyncTransport` pinning connect host while preserving `Host` and TLS `sni_hostname`.
- Hop-by-hop redirect SSRF blocking and `capture_webpage_fastpath` pinning/fail-closed behavior.
- `mesh_tools.py` SSRF rejection (`node_url` / `seed_url`) and non-JSON upstream body redaction.
"""

from __future__ import annotations

import ipaddress
import json
import socket
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from mcp.server.mcpserver import MCPServer
from starlette.requests import Request

from credence.config import settings
from credence.ingestion import security as ingestion_security
from credence.ingestion.security import (
    create_safe_async_client,
    is_blocked_ip,
    is_safe_domain,
    is_safe_url,
    resolve_and_pin_ip,
    validate_safe_url,
)
from credence.ingestion.snapshot import capture_webpage_fastpath
from credence.mesh.discovery import BootstrapDiscovery
from credence.server.mcp.mesh_tools import _register_mesh_tools


def _addrinfo_v4(ip: str, port: int = 443) -> tuple[Any, ...]:
    return (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (ip, port))


def _addrinfo_v6(ip: str, port: int = 443) -> tuple[Any, ...]:
    return (socket.AF_INET6, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (ip, port, 0, 0))


# ---------------------------------------------------------------------------
# Cycle 1: IP blocklist, fail-closed DNS, and single-resolution pinning
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.parametrize(
    "blocked_ip",
    [
        "127.0.0.1",
        "10.0.0.1",
        "172.16.0.1",
        "192.168.1.1",
        "169.254.169.254",
        "0.0.0.0",
        "100.64.0.1",  # RFC 6598 CGNAT start
        "100.100.100.200",  # Cloud metadata in CGNAT space
        "100.127.255.254",  # RFC 6598 CGNAT end
        "198.18.0.1",  # Benchmarking
        "224.0.0.1",  # Multicast
        "::1",
        "::",
        "fe80::1",
        "fc00::1",
        "fd12:3456:789a::1",
        "::ffff:127.0.0.1",  # IPv4-mapped IPv6 loopback
        "::ffff:169.254.169.254",  # IPv4-mapped IPv6 cloud metadata
        "::ffff:10.0.0.1",  # IPv4-mapped IPv6 RFC 1918
        "::ffff:100.64.0.1",  # IPv4-mapped IPv6 CGNAT
        "2002:7f00:0001::1",  # 6to4 embedding 127.0.0.1
        "64:ff9b::169.254.169.254",  # NAT64 well-known prefix embedding metadata IP
    ],
)
def test_is_blocked_ip_rejects_non_global_cgnat_and_mapped_ipv6(blocked_ip: str) -> None:
    """CGNAT, IPv4-mapped IPv6, 6to4, NAT64, link-local, and RFC 1918 IPs must all be blocked."""
    assert is_blocked_ip(ipaddress.ip_address(blocked_ip)) is True


@pytest.mark.unit
@pytest.mark.parametrize(
    "public_ip",
    [
        "93.184.216.34",
        "1.1.1.1",
        "8.8.8.8",
        "2606:2800:220:1:248:1893:25c8:1946",
    ],
)
def test_is_blocked_ip_allows_global_public_ips(public_ip: str) -> None:
    """Globally routable public IPv4 and IPv6 addresses are permitted."""
    assert is_blocked_ip(ipaddress.ip_address(public_ip)) is False


@pytest.mark.unit
@pytest.mark.parametrize(
    "unsafe_url",
    [
        "http://100.64.0.1/internal",
        "http://[::ffff:127.0.0.1]/admin",
        "http://[::ffff:169.254.169.254]/latest/meta-data/",
        "http://[::ffff:100.64.0.1]/secret",
        "http://[64:ff9b::169.254.169.254]/latest/meta-data/",
        "http://localhost./admin",
        "http://metadata.google.internal./computeMetadata/v1/",
        "http://sub.localhost/secret",
        "http://127.1/admin",
        "http://0x7f.0.0.1/admin",
        "http://example.com\r\nX-Injected: 1/",
    ],
)
def test_is_safe_url_blocks_evasion_variants(unsafe_url: str) -> None:
    """Trailing-dot hostnames, shorthand numeric IPs, CGNAT, and mapped IPv6 URLs are blocked."""
    assert is_safe_url(unsafe_url, allow_local=False) is False


@pytest.mark.unit
def test_is_safe_domain_fails_closed_when_require_resolvable_and_dns_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """DNS resolution errors must fail closed when require_resolvable=True."""

    def _raise_gaierror(*args: Any, **kwargs: Any) -> list[Any]:
        raise socket.gaierror("NXDOMAIN")

    monkeypatch.setattr(socket, "getaddrinfo", _raise_gaierror)

    assert is_safe_domain("unresolvable.example.com", require_resolvable=True) is False
    assert is_safe_url("https://unresolvable.example.com/article", require_resolvable=True) is False
    with pytest.raises(ValueError):
        validate_safe_url("https://unresolvable.example.com/article", require_resolvable=True)


@pytest.mark.unit
def test_is_safe_domain_rejects_empty_addrinfo(monkeypatch: pytest.MonkeyPatch) -> None:
    """Empty DNS result list must fail closed instead of falling through as safe."""
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **kw: [])
    assert is_safe_domain("empty-dns.example.com", require_resolvable=True) is False
    assert is_safe_domain("empty-dns.example.com", require_resolvable=False) is False


@pytest.mark.unit
def test_resolve_and_pin_ip_single_dns_lookup_no_toctou(monkeypatch: pytest.MonkeyPatch) -> None:
    """resolve_and_pin_ip must call socket.getaddrinfo exactly once (zero double-lookup TOCTOU)."""
    calls: list[tuple[Any, ...]] = []

    def _fake_getaddrinfo(host: str, port: Any, *args: Any, **kwargs: Any) -> list[tuple[Any, ...]]:
        calls.append((host, port))
        if len(calls) == 1:
            return [_addrinfo_v4("93.184.216.34", port or 443)]
        return [_addrinfo_v4("169.254.169.254", port or 443)]

    monkeypatch.setattr(socket, "getaddrinfo", _fake_getaddrinfo)

    pinned_ip, orig_host = resolve_and_pin_ip("https://rebind-check.example/page", allow_local=False)
    assert pinned_ip == "93.184.216.34"
    assert orig_host == "rebind-check.example"
    assert len(calls) == 1, f"Expected exactly 1 DNS lookup, got {len(calls)}"


@pytest.mark.unit
def test_resolve_and_pin_ip_rejects_if_any_returned_record_is_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Multi-record DNS answers containing a blocked IP after a public IP must be rejected."""
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *a, **kw: [
            _addrinfo_v4("93.184.216.34", 443),
            _addrinfo_v4("169.254.169.254", 443),
        ],
    )

    with pytest.raises(ValueError, match="blocked"):
        resolve_and_pin_ip("https://mixed-records.example/page", allow_local=False)


@pytest.mark.unit
def test_resolve_and_pin_ip_fails_closed_on_dns_error_and_non_http_scheme(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """resolve_and_pin_ip raises ValueError (never raw OSError) on DNS error and rejects non-HTTP schemes."""

    def _raise_gaierror(*args: Any, **kwargs: Any) -> list[Any]:
        raise socket.gaierror("Temporary failure in name resolution")

    monkeypatch.setattr(socket, "getaddrinfo", _raise_gaierror)

    with pytest.raises(ValueError):
        resolve_and_pin_ip("https://nxdomain.example/page", allow_local=False)

    with pytest.raises(ValueError):
        resolve_and_pin_ip("file:///etc/passwd", allow_local=True)

    with pytest.raises(ValueError):
        resolve_and_pin_ip("text://inline", allow_local=True)


# ---------------------------------------------------------------------------
# Cycle 2: Zero-TOCTOU Pinned-IP Transport, Redirects & Snapshot Fastpath
# ---------------------------------------------------------------------------


@pytest.mark.unit
@pytest.mark.asyncio
async def test_pinned_transport_prevents_dns_rebinding_and_preserves_host_and_sni(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """create_safe_async_client resolves DNS once, connects to pinned IP, and preserves Host + TLS SNI."""
    dns_calls: list[str] = []

    def _rebinding_getaddrinfo(host: str, port: Any, *args: Any, **kwargs: Any) -> list[tuple[Any, ...]]:
        dns_calls.append(host)
        if len(dns_calls) == 1:
            return [_addrinfo_v4("93.184.216.34", port or 443)]
        return [_addrinfo_v4("169.254.169.254", port or 443)]

    monkeypatch.setattr(socket, "getaddrinfo", _rebinding_getaddrinfo)

    captured_requests: list[httpx.Request] = []

    def _mock_handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append(request)
        return httpx.Response(200, text="ok")

    inner = httpx.MockTransport(_mock_handler)
    async with create_safe_async_client(transport=inner, allow_local=False) as client:
        resp = await client.get("https://evil-rebind.example/article?p=1")

    assert resp.status_code == 200
    assert str(resp.url) == "https://evil-rebind.example/article?p=1"
    assert len(dns_calls) == 1, f"Expected single DNS resolution, saw {len(dns_calls)}"
    assert len(captured_requests) == 1

    wire_req = captured_requests[0]
    assert wire_req.url.host == "93.184.216.34"
    assert str(wire_req.url) == "https://93.184.216.34/article?p=1"
    assert wire_req.headers["host"] == "evil-rebind.example"
    assert wire_req.extensions.get("sni_hostname") == "evil-rebind.example"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_pinned_transport_handles_ipv6_and_non_default_port(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """IPv6 pinned targets are bracketed in URL while preserving Host:port and portless SNI."""
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, *a, **kw: [_addrinfo_v6("2606:2800:220:1:248:1893:25c8:1946", port or 8443)],
    )

    captured: list[httpx.Request] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, text="ipv6-ok")

    async with create_safe_async_client(transport=httpx.MockTransport(_handler)) as client:
        resp = await client.get("https://ipv6-peer.example:8443/feed")

    assert resp.status_code == 200
    wire_req = captured[0]
    assert str(wire_req.url) == "https://[2606:2800:220:1:248:1893:25c8:1946]:8443/feed"
    assert wire_req.headers["host"] == "ipv6-peer.example:8443"
    assert wire_req.extensions.get("sni_hostname") == "ipv6-peer.example"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_pinned_transport_isolates_sni_and_pins_each_redirect_hop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each redirect hop resolves DNS once, pins its own IP, and never leaks prior SNI to HTTP hops."""
    dns_calls: list[str] = []
    dns_map = {
        "hop1.example": "93.184.216.34",
        "hop2.example": "1.1.1.1",
    }

    def _getaddrinfo(host: str, port: Any, *args: Any, **kwargs: Any) -> list[tuple[Any, ...]]:
        dns_calls.append(host)
        ip = dns_map[host]
        return [_addrinfo_v4(ip, port or 80)]

    monkeypatch.setattr(socket, "getaddrinfo", _getaddrinfo)

    captured: list[httpx.Request] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        if len(captured) == 1:
            return httpx.Response(302, headers={"Location": "http://hop2.example/final"})
        return httpx.Response(200, text="done")

    async with create_safe_async_client(transport=httpx.MockTransport(_handler)) as client:
        resp = await client.get("https://hop1.example/start")

    assert resp.status_code == 200
    assert dns_calls == ["hop1.example", "hop2.example"]
    assert len(captured) == 2

    hop1, hop2 = captured
    assert hop1.url.host == "93.184.216.34"
    assert hop1.headers["host"] == "hop1.example"
    assert hop1.extensions.get("sni_hostname") == "hop1.example"

    assert hop2.url.host == "1.1.1.1"
    assert hop2.headers["host"] == "hop2.example"
    assert "sni_hostname" not in hop2.extensions


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "redirect_location",
    [
        "http://169.254.169.254/latest/meta-data/",
        "http://100.64.0.1/internal",
        "http://[::ffff:127.0.0.1]/admin",
        "https://rebind-hop2.example/secret",
        "https://nxdomain-hop2.example/secret",
        "file:///etc/passwd",
    ],
)
async def test_pinned_transport_blocks_unsafe_redirect_hops(
    monkeypatch: pytest.MonkeyPatch,
    redirect_location: str,
) -> None:
    """Redirects to metadata/CGNAT/mapped-IPv6/rebound/NXDOMAIN/file targets abort before hop 2 connects."""

    def _getaddrinfo(host: str, port: Any, *args: Any, **kwargs: Any) -> list[tuple[Any, ...]]:
        if host == "safe-hop1.example":
            return [_addrinfo_v4("93.184.216.34", port or 443)]
        if host == "rebind-hop2.example":
            return [_addrinfo_v4("10.0.0.1", port or 443)]
        raise socket.gaierror("NXDOMAIN")

    monkeypatch.setattr(socket, "getaddrinfo", _getaddrinfo)

    captured: list[httpx.Request] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(302, headers={"Location": redirect_location})

    async with create_safe_async_client(transport=httpx.MockTransport(_handler)) as client:
        with pytest.raises(ValueError):
            await client.get("https://safe-hop1.example/jump")

    assert len(captured) == 1, "Unsafe hop 2 must never be sent to the inner transport"


@pytest.mark.unit
def test_create_safe_async_client_rejects_custom_mounts() -> None:
    """Custom mounts cannot be supplied to bypass the DNS-pinned transport."""
    with pytest.raises(ValueError, match="mounts"):
        create_safe_async_client(mounts={"https://": httpx.MockTransport(lambda req: httpx.Response(200))})


@pytest.mark.unit
@pytest.mark.asyncio
async def test_capture_webpage_fastpath_uses_pinned_ip_single_dns_resolution(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """capture_webpage_fastpath resolves DNS once and connects via the pinned IP."""
    dns_calls: list[str] = []

    def _rebinding_getaddrinfo(host: str, port: Any, *args: Any, **kwargs: Any) -> list[tuple[Any, ...]]:
        dns_calls.append(host)
        if len(dns_calls) == 1:
            return [_addrinfo_v4("93.184.216.34", port or 443)]
        return [_addrinfo_v4("169.254.169.254", port or 443)]

    monkeypatch.setattr(socket, "getaddrinfo", _rebinding_getaddrinfo)

    captured: list[httpx.Request] = []
    article_body = (
        "<html><body><article><h1>Verified Dispatch</h1><p>" + ("Evidence " * 70) + "</p></article></body></html>"
    )

    def _handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, text=article_body, headers={"Content-Type": "text/html; charset=utf-8"})

    real_factory = ingestion_security.create_safe_async_client

    def _factory_with_mock(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(_handler)
        return real_factory(*args, **kwargs)

    monkeypatch.setattr(ingestion_security, "create_safe_async_client", _factory_with_mock)

    result = await capture_webpage_fastpath(
        "https://article.example/news",
        save_artifacts=False,
        allow_playwright_fallback=False,
    )

    assert result.url == "https://article.example/news"
    assert len(dns_calls) == 1, f"Expected single DNS lookup during fastpath capture, saw {len(dns_calls)}"
    assert len(captured) == 1
    assert captured[0].url.host == "93.184.216.34"
    assert captured[0].headers["host"] == "article.example"
    assert captured[0].extensions.get("sni_hostname") == "article.example"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_capture_webpage_fastpath_fails_closed_without_playwright_fallback_on_dns_or_redirect_ssrf(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """DNS failure or SSRF redirect in fastpath raises ValueError and never falls back to Playwright."""
    playwright_mock = AsyncMock(side_effect=AssertionError("Playwright fallback must not run on SSRF/DNS failure"))
    monkeypatch.setattr("credence.ingestion.snapshot.capture_webpage", playwright_mock)

    # Case 1: Unresolvable host (DNS error -> fail closed)
    def _nxdomain(*args: Any, **kwargs: Any) -> list[Any]:
        raise socket.gaierror("NXDOMAIN")

    monkeypatch.setattr(socket, "getaddrinfo", _nxdomain)
    with pytest.raises(ValueError):
        await capture_webpage_fastpath(
            "https://unresolvable-ssrf.example/story",
            save_artifacts=False,
            allow_playwright_fallback=True,
        )
    assert playwright_mock.await_count == 0

    # Case 2: Public hop 1 redirects to cloud metadata IP
    def _public_hop1(host: str, port: Any, *args: Any, **kwargs: Any) -> list[tuple[Any, ...]]:
        if host == "redirect-trap.example":
            return [_addrinfo_v4("93.184.216.34", port or 443)]
        raise socket.gaierror("NXDOMAIN")

    monkeypatch.setattr(socket, "getaddrinfo", _public_hop1)
    real_factory = ingestion_security.create_safe_async_client

    def _redirect_factory(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(
            lambda req: httpx.Response(302, headers={"Location": "http://169.254.169.254/latest/meta-data/"})
        )
        return real_factory(*args, **kwargs)

    monkeypatch.setattr(ingestion_security, "create_safe_async_client", _redirect_factory)
    with pytest.raises(ValueError):
        await capture_webpage_fastpath(
            "https://redirect-trap.example/story",
            save_artifacts=False,
            allow_playwright_fallback=True,
        )
    assert playwright_mock.await_count == 0


# ---------------------------------------------------------------------------
# Cycle 3: P0-2 mesh_tools.py SSRF containment & non-JSON body redaction
# ---------------------------------------------------------------------------


def _make_operator_ctx(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Build a minimal MCP Context carrying a verified HTTP operator Bearer token."""
    monkeypatch.setattr(settings, "CREDENCE_ADMIN_API_KEY", "slice3-operator-secret-key")
    monkeypatch.setattr(settings, "ENV", "production")
    monkeypatch.setattr(settings, "CREDENCE_TRUST_LOOPBACK", False)
    req = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/mcp",
            "headers": [
                (b"host", b"credence.example"),
                (b"authorization", b"Bearer slice3-operator-secret-key"),
            ],
            "client": ("198.51.100.10", 51234),
        }
    )
    return SimpleNamespace(request_context=SimpleNamespace(request=req))


def _get_registered_mesh_tool(transport_mode: str, tool_name: str) -> Any:
    server = MCPServer("test-mesh-ssrf")
    _register_mesh_tools(server, transport_mode=transport_mode)
    return server._tool_manager._tools[tool_name].fn


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "tool_name,payload_kwarg",
    [
        ("credence_submit_mesh_attestation", {"report_json": '{"ok": true}'}),
        ("credence_submit_mesh_batch", {"batch_json": '[{"ok": true}]'}),
    ],
)
@pytest.mark.parametrize(
    "unsafe_endpoint",
    [
        "http://169.254.169.254",
        "http://10.0.0.1:8000",
        "http://100.64.0.1:8000",
        "http://[::ffff:127.0.0.1]:8000",
        "http://127.0.0.1:8000",
        "https://nxdomain-mesh-peer.example",
        "file:///etc/passwd",
    ],
)
async def test_mesh_submit_tools_reject_ssrf_and_unresolvable_endpoints_on_http(
    monkeypatch: pytest.MonkeyPatch,
    tool_name: str,
    payload_kwarg: dict[str, str],
    unsafe_endpoint: str,
) -> None:
    """Operator-authorized HTTP mesh submitters reject metadata/private/CGNAT/loopback/NXDOMAIN/file targets."""
    ctx = _make_operator_ctx(monkeypatch)
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **kw: (_ for _ in ()).throw(socket.gaierror("NXDOMAIN")))

    outbound_called = False

    def _forbid_client(*args: Any, **kwargs: Any) -> Any:
        nonlocal outbound_called
        outbound_called = True
        raise AssertionError("Outbound HTTP client must not be constructed for blocked endpoint")

    monkeypatch.setattr(ingestion_security, "create_safe_async_client", _forbid_client)
    monkeypatch.setattr(httpx, "AsyncClient", _forbid_client)

    fn = _get_registered_mesh_tool("http", tool_name)
    raw = await fn(node_url=unsafe_endpoint, ctx=ctx, **payload_kwarg)
    data = json.loads(raw)

    assert data.get("status") == "rejected"
    assert outbound_called is False


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "unsafe_seed_url",
    [
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1/peers.json",
        "http://100.64.0.1/peers.json",
        "http://127.0.0.1:8000/peers.json",
        "file:///etc/passwd",
        "/etc/passwd",
        "https://nxdomain-seeds.example/peers.json",
    ],
)
async def test_get_seed_nodes_rejects_ssrf_local_paths_and_unresolvable_hosts(
    monkeypatch: pytest.MonkeyPatch,
    unsafe_seed_url: str,
) -> None:
    """credence_get_seed_nodes rejects SSRF targets, filesystem paths, and unresolvable DNS on HTTP."""
    ctx = _make_operator_ctx(monkeypatch)
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **kw: (_ for _ in ()).throw(socket.gaierror("NXDOMAIN")))

    discover_mock = AsyncMock(side_effect=AssertionError("BootstrapDiscovery must not run for rejected seed_url"))
    monkeypatch.setattr(BootstrapDiscovery, "discover_peers", discover_mock)

    fn = _get_registered_mesh_tool("http", "credence_get_seed_nodes")
    raw = await fn(seed_url=unsafe_seed_url, ctx=ctx)
    data = json.loads(raw)

    assert data.get("status") == "rejected"
    assert discover_mock.await_count == 0


@pytest.mark.unit
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "tool_name,payload_kwarg",
    [
        ("credence_submit_mesh_attestation", {"report_json": '{"attestation": 1}'}),
        ("credence_submit_mesh_batch", {"batch_json": '[{"attestation": 1}]'}),
    ],
)
@pytest.mark.parametrize(
    "status_code,content_type,secret_body",
    [
        (500, "text/html; charset=utf-8", "<html>SECRET_IAM_TOKEN_XYZ_999</html>"),
        (200, "text/plain", "SECRET_METADATA_LEAK_ABC"),
        (502, "application/json", "NOT_VALID_JSON_SECRET_DUMP_777"),
    ],
)
async def test_mesh_submit_tools_redact_non_json_upstream_bodies(
    monkeypatch: pytest.MonkeyPatch,
    tool_name: str,
    payload_kwarg: dict[str, str],
    status_code: int,
    content_type: str,
    secret_body: str,
) -> None:
    """Non-JSON or malformed upstream responses never leak raw response text to callers."""
    ctx = _make_operator_ctx(monkeypatch)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, *a, **kw: [_addrinfo_v4("93.184.216.34", port or 443)],
    )

    captured: list[httpx.Request] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(status_code, text=secret_body, headers={"Content-Type": content_type})

    real_factory = ingestion_security.create_safe_async_client

    def _factory_with_mock(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(_handler)
        return real_factory(*args, **kwargs)

    monkeypatch.setattr(ingestion_security, "create_safe_async_client", _factory_with_mock)

    fn = _get_registered_mesh_tool("http", tool_name)
    raw = await fn(node_url="https://peer.example", ctx=ctx, **payload_kwarg)
    data = json.loads(raw)

    assert data["status_code"] == status_code
    assert "error" in data
    assert secret_body not in raw
    assert "SECRET_" not in raw
    assert len(captured) == 1
    assert captured[0].url.host == "93.184.216.34"
    assert captured[0].headers["host"] == "peer.example"
    assert captured[0].extensions.get("sni_hostname") == "peer.example"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_mesh_submit_tools_return_valid_json_and_block_redirect_ssrf(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Valid JSON upstream responses succeed via pinned transport; redirect to metadata is rejected."""
    ctx = _make_operator_ctx(monkeypatch)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, *a, **kw: [_addrinfo_v4("93.184.216.34", port or 443)],
    )
    real_factory = ingestion_security.create_safe_async_client

    # 1. Valid JSON response succeeds
    def _ok_factory(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(
            lambda req: httpx.Response(
                200,
                json={"accepted": True, "peer": "mesh-node-1"},
                headers={"Content-Type": "application/json; charset=utf-8"},
            )
        )
        return real_factory(*args, **kwargs)

    monkeypatch.setattr(ingestion_security, "create_safe_async_client", _ok_factory)
    fn = _get_registered_mesh_tool("http", "credence_submit_mesh_attestation")
    ok_data = json.loads(await fn(report_json='{"id": "att-1"}', node_url="https://peer.example", ctx=ctx))
    assert ok_data == {"status_code": 200, "response": {"accepted": True, "peer": "mesh-node-1"}}

    # 2. 307 redirect to cloud metadata is rejected cleanly
    redirect_reqs: list[httpx.Request] = []

    def _redirect_handler(req: httpx.Request) -> httpx.Response:
        redirect_reqs.append(req)
        return httpx.Response(307, headers={"Location": "http://169.254.169.254/latest/meta-data/"})

    def _redirect_factory(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(_redirect_handler)
        return real_factory(*args, **kwargs)

    monkeypatch.setattr(ingestion_security, "create_safe_async_client", _redirect_factory)
    rej_data = json.loads(await fn(report_json='{"id": "att-2"}', node_url="https://peer.example", ctx=ctx))
    assert rej_data.get("status") == "rejected"
    assert len(redirect_reqs) == 1


@pytest.mark.unit
@pytest.mark.asyncio
async def test_mesh_tools_stdio_allows_loopback_http_but_still_rejects_file_scheme(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """In local stdio mode, loopback HTTP node_url is permitted while non-HTTP schemes remain rejected."""
    real_factory = ingestion_security.create_safe_async_client
    captured: list[httpx.Request] = []

    def _local_factory(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        def _handler(req: httpx.Request) -> httpx.Response:
            captured.append(req)
            return httpx.Response(200, json={"accepted": True})

        kwargs["transport"] = httpx.MockTransport(_handler)
        return real_factory(*args, **kwargs)

    monkeypatch.setattr(ingestion_security, "create_safe_async_client", _local_factory)

    submit_fn = _get_registered_mesh_tool("stdio", "credence_submit_mesh_attestation")
    ok_data = json.loads(await submit_fn(report_json='{"local": true}', node_url="http://127.0.0.1:8000"))
    assert ok_data == {"status_code": 200, "response": {"accepted": True}}
    assert len(captured) == 1
    assert captured[0].url.host == "127.0.0.1"

    file_data = json.loads(await submit_fn(report_json='{"local": true}', node_url="file:///etc/passwd"))
    assert file_data.get("status") == "rejected"

    seed_fn = _get_registered_mesh_tool("stdio", "credence_get_seed_nodes")
    seed_file_data = json.loads(await seed_fn(seed_url="file:///etc/passwd"))
    assert seed_file_data.get("status") == "rejected"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_bootstrap_discovery_seed_fetch_blocks_redirect_ssrf(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """BootstrapDiscovery._discover_from_seed_file uses create_safe_async_client and blocks SSRF redirects."""
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, *a, **kw: [_addrinfo_v4("93.184.216.34", port or 443)],
    )
    real_factory = ingestion_security.create_safe_async_client
    captured: list[httpx.Request] = []

    def _redirect_handler(req: httpx.Request) -> httpx.Response:
        captured.append(req)
        return httpx.Response(302, headers={"Location": "http://169.254.169.254/latest/meta-data/"})

    def _factory(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(_redirect_handler)
        return real_factory(*args, **kwargs)

    monkeypatch.setattr(ingestion_security, "create_safe_async_client", _factory)

    discovery = BootstrapDiscovery(seed_url="https://seeds-hop1.example/peers.json", enable_local_beacon=False)
    with pytest.raises(ValueError):
        await discovery._discover_from_seed_file("https://seeds-hop1.example/peers.json")

    assert len(captured) == 1
