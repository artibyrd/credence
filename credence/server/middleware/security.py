from __future__ import annotations

import base64
import json
import math
import os
import re
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypeGuard

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from credence.config import settings

_ANONYMOUS_IDENTITY: dict[str, Any] = {
    "authenticated": False,
    "role": "ANONYMOUS",
    "identity": None,
    "method": None,
}
_LOOPBACK_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "::1", "localhost", "testclient"})
_PROXY_FORWARDING_HEADERS: tuple[str, ...] = (
    "x-forwarded-for",
    "forwarded",
    "cf-connecting-ip",
    "x-real-ip",
)

# Cloudflare Access & Google OIDC RS256 JWKS verification constants
_CF_TEAM_DOMAIN_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.cloudflareaccess\.com$")
_GOOGLE_OIDC_JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
_GOOGLE_OIDC_ISSUERS: frozenset[str] = frozenset({"accounts.google.com", "https://accounts.google.com"})
_AUDIENCE_SPLIT_RE = re.compile(r"[,|\s]+")
_B64URL_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_CF_JWT_MAX_BYTES = 16_384
_CF_JWT_CLOCK_LEEWAY_SECONDS = 30.0
_JWKS_CACHE_TTL_SECONDS = 300.0
_JWKS_MIN_REFRESH_INTERVAL_SECONDS = 60.0
_JWKS_FETCH_TIMEOUT_SECONDS = 3.0
_JWKS_MAX_RESPONSE_BYTES = 131_072


@dataclass
class _JwksCacheEntry:
    keys: list[dict[str, Any]]
    fetched_at: float | None
    last_attempt_at: float


class OperatorAuthError(PermissionError):
    """Raised when an operator-gated action is invoked without verified OPERATOR credentials."""


_JWKS_LOCK = threading.Lock()
_JWKS_CACHE: dict[str, _JwksCacheEntry] = {}


def clear_cf_access_jwks_cache() -> None:
    """Clear the cached Cloudflare Access / Google OIDC JWKS entries (primarily for tests/key rotation)."""
    with _JWKS_LOCK:
        _JWKS_CACHE.clear()


def clear_google_oidc_jwks_cache() -> None:
    """Clear the cached Google OIDC JWKS entry."""
    with _JWKS_LOCK:
        _JWKS_CACHE.pop(_GOOGLE_OIDC_JWKS_URL, None)


def _get_header(headers: Any, name: str) -> str:
    """Read an HTTP header case-insensitively from Starlette Headers or a plain dict."""
    if not headers:
        return ""
    if isinstance(headers, dict):
        target = name.lower()
        for key, value in headers.items():
            if str(key).lower() == target:
                return str(value or "")
        return ""
    value = headers.get(name, "")
    return str(value or "")


def _has_header(headers: Any, name: str) -> bool:
    """Return True if an HTTP header key is present (even if empty)."""
    if not headers:
        return False
    target = name.lower()
    return any(str(k).lower() == target for k in headers)


def _is_loopback_trust_enabled() -> bool:
    """Return True only when CREDENCE_TRUST_LOOPBACK is explicitly opted in."""
    if settings.CREDENCE_TRUST_LOOPBACK:
        return True
    env_flag = os.getenv("CREDENCE_TRUST_LOOPBACK", "").strip().lower()
    return env_flag in ("1", "true")


def _has_proxy_forwarding_headers(headers: Any) -> bool:
    """Return True if the request carries proxy-forwarding headers (indicating a remote client)."""
    return any(bool(_get_header(headers, hdr).strip()) for hdr in _PROXY_FORWARDING_HEADERS)


def _b64url_decode(segment: str) -> bytes:
    """Strictly decode an unpadded RFC 7515 base64url segment."""
    if not segment or not _B64URL_RE.fullmatch(segment):
        raise ValueError("Invalid base64url segment")
    pad = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode((segment + pad).encode("ascii"))


def _const_time_eq(left: str, right: str) -> bool:
    """Compare two strings in constant time over UTF-8 bytes (safe for arbitrary non-ASCII input)."""
    return secrets.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def _is_finite_number(value: Any) -> TypeGuard[int | float]:
    """Return True iff value is an int/float (excluding bool) and finite."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _validate_cf_team_domain(raw_domain: str | None) -> str | None:
    """Validate and normalize a Cloudflare Access team domain strictly against SSRF/injection."""
    if not raw_domain or not isinstance(raw_domain, str):
        return None
    normalized = raw_domain.strip().lower()
    if not _CF_TEAM_DOMAIN_RE.fullmatch(normalized):
        return None
    return normalized


def _fetch_jwks_url(url: str) -> list[dict[str, Any]]:
    """Fetch RSA JWKS JSON from a trusted HTTPS URL (bounded timeout/size, redirects disabled)."""
    try:
        resp = httpx.get(url, timeout=_JWKS_FETCH_TIMEOUT_SECONDS, follow_redirects=False)
        if resp.status_code != 200 or len(resp.content) > _JWKS_MAX_RESPONSE_BYTES:
            return []
        data = resp.json()
        if not isinstance(data, dict) or not isinstance(data.get("keys"), list):
            return []
        return [k for k in data["keys"] if isinstance(k, dict)]
    except Exception:
        return []


def _fetch_cf_access_jwks(team_domain: str) -> list[dict[str, Any]]:
    """Fetch Cloudflare Access RSA JWKS from the validated team domain (bounded, no redirects)."""
    valid_domain = _validate_cf_team_domain(team_domain)
    if not valid_domain:
        return []
    return _fetch_jwks_url(f"https://{valid_domain}/cdn-cgi/access/certs")


def _fetch_google_oidc_jwks() -> list[dict[str, Any]]:
    """Fetch Google OAuth2 v3 RSA JWKS certs (bounded, no redirects)."""
    return _fetch_jwks_url(_GOOGLE_OIDC_JWKS_URL)


def _find_rsa_jwk(keys: list[dict[str, Any]], kid: str) -> dict[str, Any] | None:
    """Locate an exact matching RSA signing JWK by kid (never falling back to first key)."""
    for jwk in keys:
        if jwk.get("kid") != kid:
            continue
        if jwk.get("kty") != "RSA":
            continue
        use = jwk.get("use")
        if use is not None and use != "sig":
            continue
        alg = jwk.get("alg")
        if alg is not None and alg != "RS256":
            continue
        return jwk
    return None


def _get_cached_rsa_jwk(
    cache_key: str,
    kid: str,
    fetcher: Callable[[], list[dict[str, Any]]],
) -> dict[str, Any] | None:
    """Resolve an RSA JWK from bounded TTL cache with unknown-kid refresh rate limiting."""
    mono_now = time.monotonic()
    should_fetch = False

    with _JWKS_LOCK:
        entry = _JWKS_CACHE.get(cache_key)
        if entry is not None:
            within_ttl = entry.fetched_at is not None and (mono_now - entry.fetched_at) < _JWKS_CACHE_TTL_SECONDS
            if within_ttl and entry.keys:
                matched = _find_rsa_jwk(entry.keys, kid)
                if matched is not None:
                    return matched
            # Prevent unknown-kid or outage refetch amplification within cooldown window
            if (mono_now - entry.last_attempt_at) < _JWKS_MIN_REFRESH_INTERVAL_SECONDS:
                return None
            entry.last_attempt_at = mono_now
            should_fetch = True
        else:
            _JWKS_CACHE[cache_key] = _JwksCacheEntry(keys=[], fetched_at=None, last_attempt_at=mono_now)
            should_fetch = True

    if not should_fetch:
        return None

    fetched_keys = fetcher()
    finish_now = time.monotonic()
    with _JWKS_LOCK:
        existing = _JWKS_CACHE.get(cache_key)
        if fetched_keys:
            _JWKS_CACHE[cache_key] = _JwksCacheEntry(
                keys=fetched_keys,
                fetched_at=finish_now,
                last_attempt_at=finish_now,
            )
            return _find_rsa_jwk(fetched_keys, kid)
        if existing is not None:
            existing.last_attempt_at = finish_now
        return None


def _get_cf_access_jwk(team_domain: str, kid: str) -> dict[str, Any] | None:
    """Resolve a Cloudflare Access RSA JWK from bounded TTL cache."""
    return _get_cached_rsa_jwk(team_domain, kid, lambda: _fetch_cf_access_jwks(team_domain))


def _get_google_oidc_jwk(kid: str) -> dict[str, Any] | None:
    """Resolve a Google OIDC RSA JWK from bounded TTL cache."""
    return _get_cached_rsa_jwk(_GOOGLE_OIDC_JWKS_URL, kid, _fetch_google_oidc_jwks)


def _rsa_public_key_from_jwk(jwk: dict[str, Any]) -> rsa.RSAPublicKey:
    """Construct a 2048+ bit RSA public key from JWK n/e fields."""
    n_raw = jwk.get("n")
    e_raw = jwk.get("e")
    if not isinstance(n_raw, str) or not isinstance(e_raw, str):
        raise ValueError("Missing RSA JWK n/e parameters")
    n_int = int.from_bytes(_b64url_decode(n_raw), byteorder="big", signed=False)
    e_int = int.from_bytes(_b64url_decode(e_raw), byteorder="big", signed=False)
    if n_int.bit_length() < 2048 or e_int <= 1 or e_int % 2 == 0:
        raise ValueError("Weak or invalid RSA public key parameters")
    return rsa.RSAPublicNumbers(e=e_int, n=n_int).public_key()


def _verify_cf_access_jwt(token: str, allowed_emails: set[str]) -> str | None:
    """Cryptographically verify a Cloudflare Access RS256 JWT and return verified operator email."""
    team_domain = _validate_cf_team_domain(settings.CREDENCE_CF_ACCESS_TEAM_DOMAIN)
    expected_aud = (settings.CREDENCE_CF_ACCESS_AUD or "").strip()
    if not team_domain or not expected_aud or not allowed_emails:
        return None
    if not token or len(token) > _CF_JWT_MAX_BYTES:
        return None

    parts = token.split(".")
    if len(parts) != 3 or not all(parts):
        return None

    try:
        header = json.loads(_b64url_decode(parts[0]).decode("utf-8"))
        payload = json.loads(_b64url_decode(parts[1]).decode("utf-8"))
        signature = _b64url_decode(parts[2])
    except Exception:
        return None

    if not isinstance(header, dict) or not isinstance(payload, dict):
        return None

    # Strict RS256 algorithm pinning and non-empty kid requirement
    alg = header.get("alg")
    kid = header.get("kid")
    if not isinstance(alg, str) or alg != "RS256":
        return None
    if not isinstance(kid, str) or not kid.strip():
        return None

    jwk = _get_cf_access_jwk(team_domain, kid)
    if jwk is None:
        return None

    try:
        public_key = _rsa_public_key_from_jwk(jwk)
        signing_input = f"{parts[0]}.{parts[1]}".encode("ascii")
        public_key.verify(signature, signing_input, padding.PKCS1v15(), hashes.SHA256())
    except (InvalidSignature, ValueError, TypeError):
        return None

    # Validate issuer
    expected_iss = f"https://{team_domain}"
    iss = payload.get("iss")
    if not isinstance(iss, str) or not _const_time_eq(iss, expected_iss):
        return None

    # Validate audience (supports str or list[str])
    raw_aud = payload.get("aud")
    if isinstance(raw_aud, str):
        aud_ok = _const_time_eq(raw_aud, expected_aud)
    elif isinstance(raw_aud, list):
        aud_ok = any(isinstance(a, str) and _const_time_eq(a, expected_aud) for a in raw_aud)
    else:
        aud_ok = False
    if not aud_ok:
        return None

    # Validate temporal claims: require exp and sane nbf/iat (at least one of nbf/iat required)
    now = time.time()
    exp = payload.get("exp")
    if not _is_finite_number(exp) or now > float(exp) + _CF_JWT_CLOCK_LEEWAY_SECONDS:
        return None

    has_nbf = "nbf" in payload
    has_iat = "iat" in payload
    if not (has_nbf or has_iat):
        return None
    if has_nbf:
        nbf = payload.get("nbf")
        if not _is_finite_number(nbf) or float(nbf) > now + _CF_JWT_CLOCK_LEEWAY_SECONDS or float(nbf) > float(exp):
            return None
    if has_iat:
        iat = payload.get("iat")
        if not _is_finite_number(iat) or float(iat) > now + _CF_JWT_CLOCK_LEEWAY_SECONDS or float(iat) > float(exp):
            return None

    # Extract email strictly from verified JWT claims (never raw HTTP headers)
    raw_email = payload.get("email")
    if not isinstance(raw_email, str):
        return None
    verified_email = raw_email.strip().lower()
    if not verified_email or verified_email not in allowed_emails:
        return None
    return verified_email


def verify_google_oidc_jwt(
    token: str,
    expected_email: str | None,
    expected_audience: str | None,
    *,
    jwks_keys: list[dict[str, Any]] | None = None,
) -> str | None:
    """Cryptographically verify a Google OIDC RS256 Bearer JWT (e.g. Cloud Scheduler).

    Returns the verified lowercased service account email when all cryptographic and claim
    checks succeed, or None (fail-closed) on any mismatch or missing configuration.
    """
    clean_email = (expected_email or "").strip().lower()
    allowed_audiences = [aud for aud in _AUDIENCE_SPLIT_RE.split((expected_audience or "").strip()) if aud]
    if not clean_email or not allowed_audiences:
        return None
    if not token or len(token) > _CF_JWT_MAX_BYTES:
        return None

    parts = token.split(".")
    if len(parts) != 3 or not all(parts):
        return None

    try:
        header = json.loads(_b64url_decode(parts[0]).decode("utf-8"))
        payload = json.loads(_b64url_decode(parts[1]).decode("utf-8"))
        signature = _b64url_decode(parts[2])
    except Exception:
        return None

    if not isinstance(header, dict) or not isinstance(payload, dict):
        return None

    alg = header.get("alg")
    kid = header.get("kid")
    if not isinstance(alg, str) or alg != "RS256":
        return None
    if not isinstance(kid, str) or not kid.strip():
        return None

    jwk = _find_rsa_jwk(jwks_keys, kid) if jwks_keys is not None else _get_google_oidc_jwk(kid)
    if jwk is None:
        return None

    try:
        public_key = _rsa_public_key_from_jwk(jwk)
        signing_input = f"{parts[0]}.{parts[1]}".encode("ascii")
        public_key.verify(signature, signing_input, padding.PKCS1v15(), hashes.SHA256())
    except (InvalidSignature, ValueError, TypeError):
        return None

    iss = payload.get("iss")
    if not isinstance(iss, str) or iss not in _GOOGLE_OIDC_ISSUERS:
        return None

    raw_aud = payload.get("aud")
    if isinstance(raw_aud, str):
        aud_ok = any(_const_time_eq(raw_aud, allowed) for allowed in allowed_audiences)
    elif isinstance(raw_aud, list):
        aud_ok = any(
            isinstance(a, str) and any(_const_time_eq(a, allowed) for allowed in allowed_audiences) for a in raw_aud
        )
    else:
        aud_ok = False
    if not aud_ok:
        return None

    if payload.get("email_verified") is not True:
        return None

    raw_email = payload.get("email")
    if not isinstance(raw_email, str):
        return None
    verified_email = raw_email.strip().lower()
    if not verified_email or not _const_time_eq(verified_email, clean_email):
        return None

    now = time.time()
    exp = payload.get("exp")
    if not _is_finite_number(exp) or now > float(exp) + _CF_JWT_CLOCK_LEEWAY_SECONDS:
        return None

    iat = payload.get("iat")
    if not _is_finite_number(iat) or float(iat) > now + _CF_JWT_CLOCK_LEEWAY_SECONDS or float(iat) > float(exp):
        return None

    if "nbf" in payload:
        nbf = payload.get("nbf")
        if not _is_finite_number(nbf) or float(nbf) > now + _CF_JWT_CLOCK_LEEWAY_SECONDS or float(nbf) > float(exp):
            return None

    return verified_email


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Enforce security headers and zero-cache policies across API responses."""

    async def dispatch(self, request: Request, call_next) -> Response:
        response: Response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        return response


def get_auth_identity(request: Any) -> dict[str, Any]:
    """Inspect request headers and return verified operator authentication metadata."""
    headers = getattr(request, "headers", {})
    auth_header = _get_header(headers, "authorization")
    admin_key_header = _get_header(headers, "x-credence-admin-key")
    api_key_header = _get_header(headers, "x-api-key")
    cf_jwt = _get_header(headers, "cf-access-jwt-assertion").strip()

    explicit_token_supplied = False
    token = ""
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
        explicit_token_supplied = True
    elif _has_header(headers, "authorization"):
        # Non-Bearer Authorization header is rejected fail-closed (never falls back to loopback)
        explicit_token_supplied = True
    elif _has_header(headers, "x-credence-admin-key"):
        token = admin_key_header.strip()
        explicit_token_supplied = True
    elif _has_header(headers, "x-api-key"):
        token = api_key_header.strip()
        explicit_token_supplied = True

    # 1. Mode 1: Direct Admin API Key verification (fail closed, zero dev-key fallbacks)
    expected_key = (settings.CREDENCE_ADMIN_API_KEY or "").strip()
    if explicit_token_supplied:
        if token and expected_key and _const_time_eq(token, expected_key):
            return {"authenticated": True, "role": "OPERATOR", "identity": "admin-api-key", "method": "API_KEY"}
        return dict(_ANONYMOUS_IDENTITY)

    # 2. Mode 2: Cryptographically verified Cloudflare Access RS256 JWKS JWT assertion
    if cf_jwt:
        if settings.CREDENCE_ADMIN_EMAILS:
            allowed_emails = {e.strip().lower() for e in settings.CREDENCE_ADMIN_EMAILS.split(",") if e.strip()}
            verified_email = _verify_cf_access_jwt(cf_jwt, allowed_emails)
            if verified_email:
                return {
                    "authenticated": True,
                    "role": "OPERATOR",
                    "identity": verified_email,
                    "method": "CLOUDFLARE_ACCESS",
                }
        # Explicit CF Access JWT failed verification or config unset -> fail closed immediately
        return dict(_ANONYMOUS_IDENTITY)

    # 3. Explicit Local Loopback Opt-In (strictly requires ENV != production AND CREDENCE_TRUST_LOOPBACK=1)
    env_name = (settings.ENV or "production").strip().lower()
    if env_name != "production" and _is_loopback_trust_enabled() and not _has_proxy_forwarding_headers(headers):
        client_host = getattr(request.client, "host", "") if hasattr(request, "client") and request.client else ""
        if client_host in _LOOPBACK_HOSTS:
            path = getattr(request.url, "path", "") if hasattr(request, "url") else getattr(request, "path", "")
            if path in ("/api/auth/verify", "/api/v1/auth/verify"):
                return dict(_ANONYMOUS_IDENTITY)
            return {"authenticated": True, "role": "OPERATOR", "identity": "local-loopback", "method": "LOCAL_LOOPBACK"}

    return dict(_ANONYMOUS_IDENTITY)


def _extract_http_request(ctx_or_request: Any) -> Any:
    """Extract an HTTP Request object from either a Starlette Request or an MCP Context."""
    if ctx_or_request is None:
        return None
    if (
        hasattr(ctx_or_request, "_request_context")
        or "request_context" in getattr(ctx_or_request, "__dict__", {})
        or hasattr(type(ctx_or_request), "request_context")
    ):
        req_ctx = getattr(ctx_or_request, "_request_context", None)
        if req_ctx is None:
            try:
                req_ctx = getattr(ctx_or_request, "request_context", None)
            except (AttributeError, ValueError):
                req_ctx = None
        return getattr(req_ctx, "request", None) if req_ctx is not None else None
    return ctx_or_request


def require_operator(
    ctx_or_request: Any,
    transport_mode: str = "http",
    *,
    allow_loopback: bool = True,
) -> dict[str, Any]:
    """Shared action-level authorization seam for REST routes and privileged MCP tools.

    - `stdio`: permits local operator sessions (unless an HTTP Request was explicitly attached).
    - `http` / `sse` (and any other transport): requires verified OPERATOR credentials.

    Raises:
        OperatorAuthError (PermissionError): if credentials are missing or invalid.
    """
    normalized_mode = (transport_mode or "http").strip().lower()
    http_request = _extract_http_request(ctx_or_request)

    if normalized_mode == "stdio" and not isinstance(http_request, Request):
        return {
            "authenticated": True,
            "role": "OPERATOR",
            "identity": "local-stdio",
            "method": "STDIO_LOCAL",
        }

    if http_request is None:
        raise OperatorAuthError("Unauthorized: Verified OPERATOR credentials required")

    identity = get_auth_identity(http_request)
    is_valid = bool(identity.get("authenticated", False) and identity.get("role") == "OPERATOR")
    if is_valid and not allow_loopback and identity.get("method") == "LOCAL_LOOPBACK":
        is_valid = False
    if not is_valid:
        raise OperatorAuthError("Unauthorized: Verified OPERATOR credentials required")
    return identity


def _check_admin_auth(request: Any) -> bool:
    """Verify administrator Bearer token, API key header, or verified Cloudflare Access JWT."""
    info = get_auth_identity(request)
    return bool(info.get("authenticated", False) and info.get("role") == "OPERATOR")


def _check_cron_or_admin_auth(request: Any) -> bool:
    """Verify either operator admin credentials OR a verified Google Cloud Scheduler OIDC Bearer JWT."""
    if _check_admin_auth(request):
        return True

    headers = getattr(request, "headers", {})
    auth_header = _get_header(headers, "authorization")
    if not auth_header.lower().startswith("bearer "):
        return False

    token = auth_header[7:].strip()
    if not token:
        return False

    verified_email = verify_google_oidc_jwt(
        token,
        expected_email=settings.CREDENCE_CRON_SERVICE_ACCOUNT_EMAIL,
        expected_audience=settings.CREDENCE_CRON_AUDIENCE,
    )
    return verified_email is not None


__all__ = [
    "OperatorAuthError",
    "SecurityHeadersMiddleware",
    "_check_admin_auth",
    "_check_cron_or_admin_auth",
    "clear_cf_access_jwks_cache",
    "clear_google_oidc_jwks_cache",
    "get_auth_identity",
    "require_operator",
    "verify_google_oidc_jwt",
]
