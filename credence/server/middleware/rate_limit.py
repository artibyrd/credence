"""Rate limiting, rightmost-hop client IP extraction, and request governance for Credence Server."""

from __future__ import annotations

import hmac
import ipaddress
import os
import time
from collections import OrderedDict, deque
from typing import Any, Deque, Optional

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from credence.config import settings

EXEMPT_RATE_LIMIT_PATHS: frozenset[str] = frozenset(
    {
        "/api/health",
        "/health",
    }
)


def _normalize_ip_token(raw: str) -> Optional[str]:
    """Parse and canonicalize an IPv4/IPv6 token (stripping optional port and IPv4-mapped IPv6 prefix)."""
    token = (raw or "").strip()
    if not token:
        return None

    candidate = token
    if candidate.startswith("["):
        closing = candidate.find("]")
        if closing == -1:
            return None
        remainder = candidate[closing + 1 :]
        if remainder and (not remainder.startswith(":") or not remainder[1:].isdigit()):
            return None
        candidate = candidate[1:closing]
    elif candidate.count(":") == 1:
        host_part, port_part = candidate.rsplit(":", 1)
        if port_part.isdigit():
            candidate = host_part

    try:
        ip_obj = ipaddress.ip_address(candidate)
    except ValueError:
        return None

    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
        ip_obj = ip_obj.ipv4_mapped
    return ip_obj.compressed


def resolve_trusted_proxy_hops() -> int:
    """Resolve the number of trusted reverse-proxy hops appending to X-Forwarded-For.

    - Explicit ``settings.TRUSTED_PROXY_HOPS`` or ``TRUSTED_PROXY_HOPS`` env var takes precedence
      (clamped to >= 0; bool/invalid -> 0).
    - On Google Cloud Run (``K_SERVICE`` set), defaults to 1 (Google Front End rightmost hop).
    - Otherwise defaults to 0 (direct client connection; never trust client-supplied X-Forwarded-For).
    """
    configured: Any = settings.TRUSTED_PROXY_HOPS
    if configured is None:
        env_raw = (os.getenv("TRUSTED_PROXY_HOPS") or "").strip()
        if env_raw:
            configured = env_raw
    if configured is not None:
        if isinstance(configured, bool):
            return 0
        try:
            return max(0, int(configured))
        except (TypeError, ValueError):
            return 0
    if (os.getenv("K_SERVICE") or "").strip():
        return 1
    return 0


def _get_single_header(headers: Any, name: str) -> Optional[str]:
    """Return a single HTTP header value if present exactly once, else None (fail-closed on duplicates)."""
    if headers is None:
        return None
    if hasattr(headers, "getlist"):
        values = [v for v in headers.getlist(name) if isinstance(v, str)]
        if len(values) != 1:
            return None
        return values[0]
    if isinstance(headers, dict):
        target = name.lower()
        matches = [v for k, v in headers.items() if str(k).lower() == target and isinstance(v, str)]
        if len(matches) != 1:
            return None
        return matches[0]
    val = headers.get(name)
    return val if isinstance(val, str) else None


def _extract_authenticated_edge_client_ip(headers: Any) -> Optional[str]:
    """Extract validated CF-Connecting-IP iff X-Credence-Edge-Auth matches CREDENCE_EDGE_ORIGIN_SECRET."""
    expected_raw = settings.CREDENCE_EDGE_ORIGIN_SECRET
    expected = expected_raw.strip() if isinstance(expected_raw, str) else ""
    if not expected:
        return None

    supplied_raw = _get_single_header(headers, "x-credence-edge-auth")
    supplied = supplied_raw.strip() if isinstance(supplied_raw, str) else ""
    if not supplied:
        return None

    if not hmac.compare_digest(supplied.encode("utf-8"), expected.encode("utf-8")):
        return None

    cf_ip_raw = _get_single_header(headers, "cf-connecting-ip")
    if not cf_ip_raw:
        return None
    return _normalize_ip_token(cf_ip_raw)


def extract_client_ip(request: Request) -> str:
    """Extract canonical client IP via edge-authenticated CF-Connecting-IP or rightmost-hop XFF (fail-closed)."""
    client = getattr(request, "client", None)
    raw_peer = client.host if client is not None and client.host else ""
    peer_ip = _normalize_ip_token(raw_peer) or (raw_peer.strip() if raw_peer.strip() else "unknown")

    headers = getattr(request, "headers", None)
    if headers is None:
        return peer_ip

    # N3 Option A: Trust validated CF-Connecting-IP strictly when edge origin secret matches
    edge_client_ip = _extract_authenticated_edge_client_ip(headers)
    if edge_client_ip is not None:
        return edge_client_ip

    trusted_hops = resolve_trusted_proxy_hops()
    if trusted_hops <= 0:
        return peer_ip

    if hasattr(headers, "getlist"):
        raw_values = [v for v in headers.getlist("x-forwarded-for") if isinstance(v, str)]
    else:
        single = headers.get("x-forwarded-for", "")
        raw_values = [single] if isinstance(single, str) and single else []

    if not raw_values:
        return peer_ip

    # Preserve blank comma-separated slots so malformed or truncated proxy chains fail closed to peer_ip
    parts = [segment.strip() for header_val in raw_values for segment in header_val.split(",")]
    if not any(parts) or len(parts) < trusted_hops:
        return peer_ip

    hop_token = parts[-trusted_hops]
    normalized = _normalize_ip_token(hop_token)
    return normalized if normalized is not None else peer_ip


def compute_rate_limit_key(client_ip: str) -> str:
    """Compute canonical rate-limit bucket key (normalizing IPv6 hosts to their /64 prefix)."""
    token = (client_ip or "unknown").strip() or "unknown"
    try:
        ip_obj = ipaddress.ip_address(token)
    except ValueError:
        return token
    if isinstance(ip_obj, ipaddress.IPv6Address):
        if ip_obj.ipv4_mapped is not None:
            return ip_obj.ipv4_mapped.compressed
        return ipaddress.IPv6Network((ip_obj, 64), strict=False).compressed
    return ip_obj.compressed


class ServerRateLimiter:
    """Per-client sliding-window in-memory rate limiter with bounded key memory."""

    def __init__(
        self,
        max_requests: int = 60,
        window_seconds: float = 60.0,
        max_chars: int = 100_000,
        max_clients: int = 4096,
    ) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.max_chars = max_chars
        self.max_clients = max(1, int(max_clients))
        self._buckets: OrderedDict[str, Deque[float]] = OrderedDict()

    def reset(self) -> None:
        """Clear all tracked per-client sliding-window buckets."""
        self._buckets.clear()

    def _evict_if_needed(self, now: float) -> None:
        if len(self._buckets) < self.max_clients:
            return
        stale_keys = [key for key, dq in self._buckets.items() if not dq or (now - dq[-1]) >= self.window_seconds]
        for key in stale_keys:
            self._buckets.pop(key, None)
        while len(self._buckets) >= self.max_clients:
            self._buckets.popitem(last=False)

    def check(self, payload_length: int = 0, client_id: str = "default", cost: int = 1) -> None:
        if payload_length > self.max_chars:
            raise ValueError(
                f"Payload size ({payload_length} chars) exceeds maximum safety limit ({self.max_chars} chars)."
            )
        key = (client_id or "default").strip() or "default"
        units = max(1, int(cost))
        now = time.monotonic()

        bucket = self._buckets.get(key)
        if bucket is None:
            self._evict_if_needed(now)
            bucket = deque()
            self._buckets[key] = bucket
        else:
            self._buckets.move_to_end(key)

        while bucket and (now - bucket[0]) >= self.window_seconds:
            bucket.popleft()

        if len(bucket) + units > self.max_requests:
            raise RuntimeError(f"Rate limit exceeded ({self.max_requests} requests per {self.window_seconds}s).")

        for _ in range(units):
            bucket.append(now)

    def check_and_record(
        self, client_id: str = "", cost: int = 1, payload_length: int = 0, *args: Any, **kwargs: Any
    ) -> tuple[bool, str]:
        """Check if client is within rate limits and record call."""
        try:
            self.check(payload_length=payload_length, client_id=client_id or "default", cost=cost)
            return True, "OK"
        except Exception as e:
            return False, str(e)


class HttpRateLimitMiddleware(BaseHTTPMiddleware):
    """Per-client HTTP rate limiting middleware backed by ServerRateLimiter."""

    def __init__(self, app: Any, limiter: Optional[ServerRateLimiter] = None) -> None:
        super().__init__(app)
        self.limiter = limiter or http_api_limiter

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if request.method == "OPTIONS" or request.url.path in EXEMPT_RATE_LIMIT_PATHS:
            return await call_next(request)

        client_ip = extract_client_ip(request)
        bucket_key = compute_rate_limit_key(client_ip)
        allowed, _ = self.limiter.check_and_record(client_id=bucket_key)
        if not allowed:
            return JSONResponse(
                {"error": "Rate limit exceeded; retry shortly"},
                status_code=429,
                headers={"Retry-After": str(max(1, int(self.limiter.window_seconds)))},
            )
        return await call_next(request)


# Global HTTP and tool limiters
http_api_limiter = ServerRateLimiter(
    max_requests=settings.HTTP_RATE_LIMIT_PER_MIN,
    window_seconds=60.0,
    max_chars=10_485_760,
)
eval_limiter = ServerRateLimiter(max_requests=30, window_seconds=60.0, max_chars=150_000)
query_limiter = ServerRateLimiter(max_requests=120, window_seconds=60.0, max_chars=20_000)
consensus_limiter = ServerRateLimiter(max_requests=60, window_seconds=60.0, max_chars=500_000)
feed_sync_limiter = ServerRateLimiter(max_requests=20, window_seconds=60.0, max_chars=50_000)
feed_mgmt_limiter = ServerRateLimiter(max_requests=60, window_seconds=60.0, max_chars=10_000)
cost_limiter = ServerRateLimiter(max_requests=120, window_seconds=60.0, max_chars=10_000)

_ALL_LIMITERS = (
    http_api_limiter,
    eval_limiter,
    query_limiter,
    consensus_limiter,
    feed_sync_limiter,
    feed_mgmt_limiter,
    cost_limiter,
)


def reset_rate_limiters() -> None:
    """Clear all in-memory server rate-limiter buckets (used by hermetic test fixtures)."""
    for limiter in _ALL_LIMITERS:
        limiter.reset()
