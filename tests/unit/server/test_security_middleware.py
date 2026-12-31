"""Unit tests for authentication hardening, Cloudflare Access JWKS verification,
action-level require_operator seam, and Settings fail-closed / DB_PATH defaults.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from collections.abc import MutableMapping, Sequence
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from httpx import ASGITransport, AsyncClient
from mcp.server.mcpserver import Context, MCPServer
from starlette.requests import Request

from credence.config import Settings, settings
from credence.server.api.queue_guards import is_authenticated_operator
from credence.server.middleware import security as security_mod
from credence.server.middleware.security import _check_admin_auth, get_auth_identity


def _make_request(
    path: str = "/api/cost/budget",
    headers: Sequence[tuple[str, str]] = (),
    client_host: str | None = "203.0.113.10",
) -> Request:
    scope: dict[str, object] = {
        "type": "http",
        "method": "POST",
        "path": path,
        "headers": [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in headers],
    }
    if client_host is not None:
        scope["client"] = (client_host, 50000)
    return Request(scope)  # type: ignore[arg-type]


def _new_settings_with_env_file(env_file: str | None = None, **kwargs: Any) -> Settings:
    """Instantiate Settings with explicit _env_file (helper keeps mypy clean on pydantic-settings)."""
    params: dict[str, Any] = {"_env_file": env_file, **kwargs}
    return Settings(**params)


def _new_settings_no_dotenv(**kwargs: Any) -> Settings:
    """Instantiate Settings with dotenv disabled."""
    return _new_settings_with_env_file(None, **kwargs)


@pytest.mark.unit
def test_settings_defaults_fail_closed_production(monkeypatch: pytest.MonkeyPatch) -> None:
    """P0-5: Settings defaults to production ENV with loopback trust disabled."""
    monkeypatch.delenv("ENV", raising=False)
    monkeypatch.delenv("CREDENCE_ENV", raising=False)
    monkeypatch.delenv("CREDENCE_TRUST_LOOPBACK", raising=False)

    cfg = _new_settings_no_dotenv()
    assert cfg.ENV == "production"
    assert cfg.CREDENCE_TRUST_LOOPBACK is False
    assert cfg.CREDENCE_CF_ACCESS_TEAM_DOMAIN is None
    assert cfg.CREDENCE_CF_ACCESS_AUD is None


@pytest.mark.unit
def test_settings_db_path_kwarg_derives_database_url(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """P1-21: Explicit DB_PATH kwarg dynamically derives DATABASE_URL when DATABASE_URL is unset."""
    monkeypatch.delenv("DB_PATH", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)

    custom_db = tmp_path / "custom_node.db"
    cfg_no_dotenv = _new_settings_no_dotenv(DB_PATH=custom_db)
    assert cfg_no_dotenv.DATABASE_URL == f"sqlite+aiosqlite:///{custom_db.as_posix()}"

    # Also verify even when default .env (with boilerplate DATABASE_URL) is present in cwd
    cfg_with_dotenv = Settings(DB_PATH=custom_db)
    assert cfg_with_dotenv.DATABASE_URL == f"sqlite+aiosqlite:///{custom_db.as_posix()}"


@pytest.mark.unit
def test_settings_db_path_env_derives_database_url(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """P1-21: Explicit DB_PATH env var dynamically derives DATABASE_URL when DATABASE_URL env is unset."""
    custom_db = tmp_path / "env_node.db"
    monkeypatch.setenv("DB_PATH", str(custom_db))
    monkeypatch.delenv("DATABASE_URL", raising=False)

    cfg = Settings()
    assert cfg.DB_PATH == custom_db
    assert cfg.DATABASE_URL == f"sqlite+aiosqlite:///{custom_db.as_posix()}"


@pytest.mark.unit
def test_settings_explicit_database_url_takes_precedence_over_db_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P1-21: Explicit DATABASE_URL (kwarg or env) is never overwritten by DB_PATH."""
    custom_db = tmp_path / "ignored.db"
    pg_url = "postgresql+asyncpg://user:pass@localhost:5432/credence"

    monkeypatch.delenv("DB_PATH", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)

    cfg_kwarg_pg = _new_settings_no_dotenv(DB_PATH=custom_db, DATABASE_URL=pg_url)
    assert cfg_kwarg_pg.DATABASE_URL == pg_url

    # Explicitly passing the default sqlite URL via kwarg must also be preserved
    default_sqlite = "sqlite+aiosqlite:///data/credence.db"
    cfg_kwarg_default = _new_settings_no_dotenv(DB_PATH=custom_db, DATABASE_URL=default_sqlite)
    assert cfg_kwarg_default.DATABASE_URL == default_sqlite

    # Explicitly setting both via environment variables preserves DATABASE_URL
    monkeypatch.setenv("DB_PATH", str(custom_db))
    monkeypatch.setenv("DATABASE_URL", pg_url)
    cfg_env = _new_settings_no_dotenv()
    assert cfg_env.DATABASE_URL == pg_url


@pytest.mark.unit
def test_settings_db_path_normalization_in_database_url(monkeypatch: pytest.MonkeyPatch) -> None:
    """P1-21: Unnormalized relative DB_PATH segments normalize cleanly in DATABASE_URL."""
    monkeypatch.delenv("DB_PATH", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)

    cfg = _new_settings_no_dotenv(DB_PATH=Path("./custom_dir/nested/../node.db"))
    assert cfg.DATABASE_URL == "sqlite+aiosqlite:///custom_dir/node.db"


@pytest.mark.unit
def test_settings_dotenv_db_path_overrides_boilerplate_default_database_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P1-21 (B3): Adding DB_PATH to a copied .env containing default DATABASE_URL derives DATABASE_URL."""
    monkeypatch.delenv("DB_PATH", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)

    custom_db = tmp_path / "self_hosted.db"
    dotenv_file = tmp_path / ".env"
    dotenv_file.write_text(
        f"DATABASE_URL=sqlite+aiosqlite:///data/credence.db\nDB_PATH={custom_db.as_posix()}\n",
        encoding="utf-8",
    )
    cfg = _new_settings_with_env_file(str(dotenv_file))
    assert cfg.DB_PATH == custom_db
    assert cfg.DATABASE_URL == f"sqlite+aiosqlite:///{custom_db.as_posix()}"

    # Non-default DATABASE_URL in .env must still take precedence over DB_PATH in .env
    dotenv_pg = tmp_path / ".env.pg"
    pg_url = "postgresql+asyncpg://user:pass@localhost:5432/credence"
    dotenv_pg.write_text(
        f"DATABASE_URL={pg_url}\nDB_PATH={custom_db.as_posix()}\n",
        encoding="utf-8",
    )
    cfg_pg = _new_settings_with_env_file(str(dotenv_pg))
    assert cfg_pg.DATABASE_URL == pg_url


@pytest.mark.unit
@pytest.mark.parametrize("legacy_token", ["dev_admin_key", "local_admin_token"])
@pytest.mark.parametrize(
    "header_builder",
    [
        lambda tok: [("Authorization", f"Bearer {tok}")],
        lambda tok: [("X-Credence-Admin-Key", tok)],
        lambda tok: [("X-API-Key", tok)],
    ],
)
def test_hardcoded_dev_keys_rejected_even_in_development(
    monkeypatch: pytest.MonkeyPatch,
    legacy_token: str,
    header_builder,
) -> None:
    """P0-5: Legacy dev_admin_key and local_admin_token are always rejected even when ENV=development."""
    monkeypatch.setattr(settings, "ENV", "development")
    monkeypatch.setattr(settings, "CREDENCE_ADMIN_API_KEY", "real_production_operator_secret_987654")
    monkeypatch.setattr(settings, "CREDENCE_TRUST_LOOPBACK", True)

    req = _make_request(headers=header_builder(legacy_token), client_host="127.0.0.1")
    identity = get_auth_identity(req)
    assert identity["authenticated"] is False
    assert identity["role"] == "ANONYMOUS"
    assert _check_admin_auth(req) is False
    assert is_authenticated_operator(req) is False


@pytest.mark.unit
@pytest.mark.parametrize("empty_key", [None, "", "   "])
def test_empty_admin_api_key_fails_closed(monkeypatch: pytest.MonkeyPatch, empty_key: str | None) -> None:
    """P0-5: Empty or unset CREDENCE_ADMIN_API_KEY never authenticates empty or whitespace headers."""
    monkeypatch.setattr(settings, "ENV", "development")
    monkeypatch.setattr(settings, "CREDENCE_ADMIN_API_KEY", empty_key)
    monkeypatch.setattr(settings, "CREDENCE_TRUST_LOOPBACK", False)

    for headers in (
        [("Authorization", "Bearer ")],
        [("Authorization", "Bearer    ")],
        [("X-Credence-Admin-Key", "")],
        [("X-API-Key", "")],
        [("X-API-Key", "   ")],
    ):
        req = _make_request(headers=headers, client_host="127.0.0.1")
        assert get_auth_identity(req)["authenticated"] is False
        assert is_authenticated_operator(req) is False


@pytest.mark.unit
@pytest.mark.parametrize(
    "headers",
    [
        [("Authorization", "Bearer op-secret-key-xyz-999")],
        [("X-Credence-Admin-Key", "op-secret-key-xyz-999")],
        [("X-API-Key", "op-secret-key-xyz-999")],
    ],
)
def test_valid_admin_api_key_authenticates_operator(
    monkeypatch: pytest.MonkeyPatch,
    headers: list[tuple[str, str]],
) -> None:
    """P0-5: Configured CREDENCE_ADMIN_API_KEY authenticates via Bearer, X-Credence-Admin-Key, or X-API-Key."""
    monkeypatch.setattr(settings, "ENV", "production")
    monkeypatch.setattr(settings, "CREDENCE_ADMIN_API_KEY", "op-secret-key-xyz-999")
    monkeypatch.setattr(settings, "CREDENCE_TRUST_LOOPBACK", False)

    req = _make_request(headers=headers, client_host="203.0.113.55")
    identity = get_auth_identity(req)
    assert identity == {
        "authenticated": True,
        "role": "OPERATOR",
        "identity": "admin-api-key",
        "method": "API_KEY",
    }
    assert _check_admin_auth(req) is True
    assert is_authenticated_operator(req) is True


@pytest.mark.unit
@pytest.mark.parametrize("loopback_host", ["127.0.0.1", "localhost", "::1", "testclient"])
def test_loopback_denied_unless_both_non_prod_and_explicit_opt_in(
    monkeypatch: pytest.MonkeyPatch,
    loopback_host: str,
) -> None:
    """P0-5: Loopback is ANONYMOUS in production (even with flag) and in dev without CREDENCE_TRUST_LOOPBACK=1."""
    monkeypatch.setattr(settings, "CREDENCE_ADMIN_API_KEY", "real-key")
    monkeypatch.delenv("CREDENCE_TRUST_LOOPBACK", raising=False)

    req = _make_request(client_host=loopback_host)

    # 1. Production + flag disabled -> ANONYMOUS
    monkeypatch.setattr(settings, "ENV", "production")
    monkeypatch.setattr(settings, "CREDENCE_TRUST_LOOPBACK", False)
    assert get_auth_identity(req)["authenticated"] is False

    # 2. Production + flag enabled -> STILL ANONYMOUS
    monkeypatch.setattr(settings, "ENV", "production")
    monkeypatch.setattr(settings, "CREDENCE_TRUST_LOOPBACK", True)
    monkeypatch.setenv("CREDENCE_TRUST_LOOPBACK", "1")
    assert get_auth_identity(req)["authenticated"] is False

    # 3. Development + flag disabled -> STILL ANONYMOUS
    monkeypatch.setattr(settings, "ENV", "development")
    monkeypatch.setattr(settings, "CREDENCE_TRUST_LOOPBACK", False)
    monkeypatch.delenv("CREDENCE_TRUST_LOOPBACK", raising=False)
    assert get_auth_identity(req)["authenticated"] is False

    # 4. Development + flag explicitly enabled -> LOCAL_LOOPBACK (but never queue_guards is_authenticated_operator)
    monkeypatch.setenv("CREDENCE_TRUST_LOOPBACK", "1")
    identity = get_auth_identity(req)
    assert identity == {
        "authenticated": True,
        "role": "OPERATOR",
        "identity": "local-loopback",
        "method": "LOCAL_LOOPBACK",
    }
    assert is_authenticated_operator(req) is False


@pytest.mark.unit
def test_loopback_blocks_forwarded_proxy_headers_and_xff_spoofing(monkeypatch: pytest.MonkeyPatch) -> None:
    """P0-5: X-Forwarded-For spoofing never grants loopback, and proxied loopback requests are rejected."""
    monkeypatch.setattr(settings, "ENV", "development")
    monkeypatch.setattr(settings, "CREDENCE_TRUST_LOOPBACK", True)
    monkeypatch.setattr(settings, "CREDENCE_ADMIN_API_KEY", "real-key")

    # Remote IP spoofing X-Forwarded-For: 127.0.0.1 -> ANONYMOUS
    spoof_req = _make_request(
        headers=[("X-Forwarded-For", "127.0.0.1")],
        client_host="198.51.100.77",
    )
    assert get_auth_identity(spoof_req)["authenticated"] is False

    # Local reverse proxy forwarding external client (client.host=127.0.0.1 + forwarding header) -> ANONYMOUS
    for proxy_hdr in (
        ("X-Forwarded-For", "198.51.100.77"),
        ("Forwarded", "for=198.51.100.77"),
        ("CF-Connecting-IP", "198.51.100.77"),
        ("X-Real-IP", "198.51.100.77"),
    ):
        proxied_req = _make_request(headers=[proxy_hdr], client_host="127.0.0.1")
        assert get_auth_identity(proxied_req)["authenticated"] is False

    # /api/auth/verify never gets loopback fallback even when opted in
    verify_req = _make_request(path="/api/auth/verify", client_host="127.0.0.1")
    assert get_auth_identity(verify_req)["authenticated"] is False


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _int_to_b64url(value: int) -> str:
    byte_len = max(1, (value.bit_length() + 7) // 8)
    return _b64url(value.to_bytes(byte_len, byteorder="big"))


def _rsa_keypair_and_jwk(kid: str = "cf-kid-1") -> tuple[rsa.RSAPrivateKey, dict[str, Any]]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pub_numbers = private_key.public_key().public_numbers()
    jwk = {
        "kty": "RSA",
        "kid": kid,
        "use": "sig",
        "alg": "RS256",
        "n": _int_to_b64url(pub_numbers.n),
        "e": _int_to_b64url(pub_numbers.e),
    }
    return private_key, jwk


def _sign_rs256_jwt(
    private_key: rsa.RSAPrivateKey,
    header: dict[str, Any],
    payload: dict[str, Any],
    hash_alg: hashes.HashAlgorithm | None = None,
) -> str:
    header_b64 = _b64url(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    payload_b64 = _b64url(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    sig = private_key.sign(signing_input, padding.PKCS1v15(), hash_alg or hashes.SHA256())
    return f"{header_b64}.{payload_b64}.{_b64url(sig)}"


@pytest.fixture(scope="module")
def cf_rsa_keys() -> dict[str, tuple[rsa.RSAPrivateKey, dict[str, Any]]]:
    return {
        "k1": _rsa_keypair_and_jwk("cf-kid-1"),
        "k2": _rsa_keypair_and_jwk("cf-kid-2"),
    }


@pytest.fixture
def configured_cf_access(
    monkeypatch: pytest.MonkeyPatch,
    cf_rsa_keys: dict[str, tuple[rsa.RSAPrivateKey, dict[str, Any]]],
) -> dict[str, Any]:
    team_domain = "credence-ops.cloudflareaccess.com"
    aud = "aud-tag-credence-prod-999"
    monkeypatch.setattr(settings, "ENV", "production")
    monkeypatch.setattr(settings, "CREDENCE_ADMIN_API_KEY", "distinct-api-key")
    monkeypatch.setattr(settings, "CREDENCE_TRUST_LOOPBACK", False)
    monkeypatch.setattr(settings, "CREDENCE_ADMIN_EMAILS", "admin@credence.run,ops@credence.run")
    monkeypatch.setattr(settings, "CREDENCE_CF_ACCESS_TEAM_DOMAIN", team_domain)
    monkeypatch.setattr(settings, "CREDENCE_CF_ACCESS_AUD", aud)

    if hasattr(security_mod, "clear_cf_access_jwks_cache"):
        security_mod.clear_cf_access_jwks_cache()

    fetch_calls: list[str] = []
    jwks_keys: list[dict[str, Any]] = [cf_rsa_keys["k1"][1]]

    def _fake_fetch(domain: str) -> list[dict[str, Any]]:
        fetch_calls.append(domain)
        return list(jwks_keys)

    if hasattr(security_mod, "_fetch_cf_access_jwks"):
        monkeypatch.setattr(security_mod, "_fetch_cf_access_jwks", _fake_fetch)

    return {
        "team_domain": team_domain,
        "aud": aud,
        "fetch_calls": fetch_calls,
        "jwks_keys": jwks_keys,
    }


def _cf_payload(cfg: dict[str, Any], **overrides: Any) -> dict[str, Any]:
    now = int(time.time())
    base: dict[str, Any] = {
        "iss": f"https://{cfg['team_domain']}",
        "aud": [cfg["aud"]],
        "email": "admin@credence.run",
        "iat": now - 10,
        "nbf": now - 10,
        "exp": now + 300,
    }
    base.update(overrides)
    return base


@pytest.mark.unit
def test_raw_cf_email_header_without_jwt_rejected(configured_cf_access: dict[str, Any]) -> None:
    """P0-9: Spoofed Cf-Access-Authenticated-User-Email header without valid JWT is strictly rejected."""
    req = _make_request(
        headers=[("Cf-Access-Authenticated-User-Email", "admin@credence.run")],
        client_host="203.0.113.9",
    )
    identity = get_auth_identity(req)
    assert identity["authenticated"] is False
    assert identity["role"] == "ANONYMOUS"
    assert is_authenticated_operator(req) is False


@pytest.mark.unit
def test_unverified_bearer_oauth_jwt_rejected(configured_cf_access: dict[str, Any]) -> None:
    """P0-9: Dead unverified base64 Bearer JWT block is removed and forged JWTs are rejected."""
    forged_header = _b64url(json.dumps({"alg": "none", "typ": "JWT"}).encode("utf-8"))
    forged_payload = _b64url(json.dumps({"email": "admin@credence.run"}).encode("utf-8"))
    forged_jwt = f"{forged_header}.{forged_payload}.forgedsig"

    req = _make_request(headers=[("Authorization", f"Bearer {forged_jwt}")], client_host="203.0.113.9")
    assert get_auth_identity(req)["authenticated"] is False
    assert is_authenticated_operator(req) is False


@pytest.mark.unit
@pytest.mark.parametrize("aud_as_list", [True, False])
def test_cf_access_valid_rs256_jwt_authenticates_operator(
    configured_cf_access: dict[str, Any],
    cf_rsa_keys: dict[str, tuple[rsa.RSAPrivateKey, dict[str, Any]]],
    aud_as_list: bool,
) -> None:
    """P0-9: Cryptographically valid RS256 CF Access JWT authenticates OPERATOR via JWT email claim."""
    priv_key, _ = cf_rsa_keys["k1"]
    aud_val: Any = [configured_cf_access["aud"]] if aud_as_list else configured_cf_access["aud"]
    token = _sign_rs256_jwt(
        priv_key,
        {"alg": "RS256", "kid": "cf-kid-1", "typ": "JWT"},
        _cf_payload(configured_cf_access, aud=aud_val, email="Admin@Credence.Run"),
    )

    req = _make_request(headers=[("Cf-Access-Jwt-Assertion", token)], client_host="198.51.100.5")
    identity = get_auth_identity(req)
    assert identity == {
        "authenticated": True,
        "role": "OPERATOR",
        "identity": "admin@credence.run",
        "method": "CLOUDFLARE_ACCESS",
    }
    assert is_authenticated_operator(req) is True


@pytest.mark.unit
@pytest.mark.parametrize(
    "missing_setting",
    ["CREDENCE_CF_ACCESS_TEAM_DOMAIN", "CREDENCE_CF_ACCESS_AUD", "CREDENCE_ADMIN_EMAILS"],
)
def test_cf_access_fails_closed_when_verification_config_unset(
    monkeypatch: pytest.MonkeyPatch,
    configured_cf_access: dict[str, Any],
    cf_rsa_keys: dict[str, tuple[rsa.RSAPrivateKey, dict[str, Any]]],
    missing_setting: str,
) -> None:
    """P0-9: Missing team domain, audience, or admin emails always fails closed."""
    priv_key, _ = cf_rsa_keys["k1"]
    token = _sign_rs256_jwt(priv_key, {"alg": "RS256", "kid": "cf-kid-1"}, _cf_payload(configured_cf_access))

    monkeypatch.setattr(settings, missing_setting, "" if missing_setting == "CREDENCE_ADMIN_EMAILS" else None)
    req = _make_request(
        headers=[
            ("Cf-Access-Jwt-Assertion", token),
            ("Cf-Access-Authenticated-User-Email", "admin@credence.run"),
        ]
    )
    assert get_auth_identity(req)["authenticated"] is False


@pytest.mark.unit
@pytest.mark.parametrize(
    "bad_domain",
    [
        "https://credence.cloudflareaccess.com",
        "credence.cloudflareaccess.com/evil",
        "evil@credence.cloudflareaccess.com",
        "credence.cloudflareaccess.com:8443",
        "169.254.169.254",
        "credence.cloudflareaccess.com.evil.com",
        "../credence.cloudflareaccess.com",
        "-bad.cloudflareaccess.com",
    ],
)
def test_cf_access_rejects_malformed_or_ssrf_team_domain(
    monkeypatch: pytest.MonkeyPatch,
    configured_cf_access: dict[str, Any],
    cf_rsa_keys: dict[str, tuple[rsa.RSAPrivateKey, dict[str, Any]]],
    bad_domain: str,
) -> None:
    """P0-9: Malformed/SSRF CREDENCE_CF_ACCESS_TEAM_DOMAIN is rejected before any JWKS fetch."""
    priv_key, _ = cf_rsa_keys["k1"]
    token = _sign_rs256_jwt(
        priv_key,
        {"alg": "RS256", "kid": "cf-kid-1"},
        _cf_payload(configured_cf_access, iss=f"https://{bad_domain}"),
    )
    monkeypatch.setattr(settings, "CREDENCE_CF_ACCESS_TEAM_DOMAIN", bad_domain)

    req = _make_request(headers=[("Cf-Access-Jwt-Assertion", token)])
    assert get_auth_identity(req)["authenticated"] is False
    assert configured_cf_access["fetch_calls"] == []


@pytest.mark.unit
def test_cf_access_rejects_alg_confusion_and_invalid_signatures(
    configured_cf_access: dict[str, Any],
    cf_rsa_keys: dict[str, tuple[rsa.RSAPrivateKey, dict[str, Any]]],
) -> None:
    """P0-9: Reject alg:none, HS256 confusion, RS512, missing/unknown kid, wrong key, and tampered claims."""
    priv1, jwk1 = cf_rsa_keys["k1"]
    priv2, _ = cf_rsa_keys["k2"]
    base_payload = _cf_payload(configured_cf_access)

    # 1. alg: none
    none_tok = f"{_b64url(json.dumps({'alg': 'none', 'kid': 'cf-kid-1'}).encode())}.{_b64url(json.dumps(base_payload).encode())}."
    assert get_auth_identity(_make_request(headers=[("Cf-Access-Jwt-Assertion", none_tok)]))["authenticated"] is False

    # 2. HS256 confusion (signed with JWK modulus string as HMAC secret)
    hs_hdr = _b64url(json.dumps({"alg": "HS256", "kid": "cf-kid-1"}).encode())
    hs_pay = _b64url(json.dumps(base_payload).encode())
    hs_sig = _b64url(hmac.new(jwk1["n"].encode("ascii"), f"{hs_hdr}.{hs_pay}".encode("ascii"), hashlib.sha256).digest())
    hs_tok = f"{hs_hdr}.{hs_pay}.{hs_sig}"
    assert get_auth_identity(_make_request(headers=[("Cf-Access-Jwt-Assertion", hs_tok)]))["authenticated"] is False

    # 3. RS512 (alg pinning must require exact RS256)
    rs512_tok = _sign_rs256_jwt(priv1, {"alg": "RS512", "kid": "cf-kid-1"}, base_payload, hash_alg=hashes.SHA512())
    assert get_auth_identity(_make_request(headers=[("Cf-Access-Jwt-Assertion", rs512_tok)]))["authenticated"] is False

    # 4. Missing kid & unknown kid & wrong key (never fall back to first key)
    for bad_tok in (
        _sign_rs256_jwt(priv1, {"alg": "RS256"}, base_payload),
        _sign_rs256_jwt(priv1, {"alg": "RS256", "kid": "unknown-kid"}, base_payload),
        _sign_rs256_jwt(priv2, {"alg": "RS256", "kid": "cf-kid-1"}, base_payload),
    ):
        assert (
            get_auth_identity(_make_request(headers=[("Cf-Access-Jwt-Assertion", bad_tok)]))["authenticated"] is False
        )

    # 5. Tampered payload after valid signature
    valid_tok = _sign_rs256_jwt(priv1, {"alg": "RS256", "kid": "cf-kid-1"}, base_payload)
    h_part, _, s_part = valid_tok.split(".")
    tampered_pay = _b64url(json.dumps({**base_payload, "email": "ops@credence.run"}).encode())
    tampered_tok = f"{h_part}.{tampered_pay}.{s_part}"
    assert (
        get_auth_identity(_make_request(headers=[("Cf-Access-Jwt-Assertion", tampered_tok)]))["authenticated"] is False
    )


@pytest.mark.unit
def test_cf_access_rejects_invalid_claims_and_header_email_spoof(
    configured_cf_access: dict[str, Any],
    cf_rsa_keys: dict[str, tuple[rsa.RSAPrivateKey, dict[str, Any]]],
) -> None:
    """P0-9: Reject wrong iss/aud, expired/missing/bool exp, future nbf/iat, and non-admin JWT email."""
    priv1, _ = cf_rsa_keys["k1"]
    now = int(time.time())
    good = _cf_payload(configured_cf_access)

    bad_payloads: list[dict[str, Any]] = [
        {**good, "iss": "https://other-team.cloudflareaccess.com"},
        {**good, "aud": ["wrong-aud"]},
        {**good, "aud": 12345},
        {k: v for k, v in good.items() if k != "exp"},
        {**good, "exp": now - 120},
        {**good, "exp": True},
        {**good, "nbf": now + 120},
        {**good, "iat": now + 120},
        {k: v for k, v in good.items() if k not in ("nbf", "iat")},
        {**good, "email": "attacker@evil.example"},
    ]

    for bad_payload in bad_payloads:
        tok = _sign_rs256_jwt(priv1, {"alg": "RS256", "kid": "cf-kid-1"}, bad_payload)
        req = _make_request(
            headers=[
                ("Cf-Access-Jwt-Assertion", tok),
                # Even if attacker spoofs admin email header alongside a signed non-admin JWT, must reject!
                ("Cf-Access-Authenticated-User-Email", "admin@credence.run"),
            ]
        )
        assert get_auth_identity(req)["authenticated"] is False, f"Should reject payload: {bad_payload}"


@pytest.mark.unit
def test_cf_access_jwks_cache_prevents_unknown_kid_refetch_amplification(
    configured_cf_access: dict[str, Any],
    cf_rsa_keys: dict[str, tuple[rsa.RSAPrivateKey, dict[str, Any]]],
) -> None:
    """P0-9: JWKS cache reuses keys within TTL and rate-limits unknown-kid refetches against DoS."""
    priv1, _ = cf_rsa_keys["k1"]
    payload = _cf_payload(configured_cf_access)

    # Multiple valid requests hit cache (single JWKS fetch)
    valid_tok = _sign_rs256_jwt(priv1, {"alg": "RS256", "kid": "cf-kid-1"}, payload)
    for _ in range(5):
        assert (
            get_auth_identity(_make_request(headers=[("Cf-Access-Jwt-Assertion", valid_tok)]))["authenticated"] is True
        )
    assert len(configured_cf_access["fetch_calls"]) == 1

    # Spray 10 unknown kids within cooldown window -> zero extra JWKS refetches!
    for idx in range(10):
        unk_tok = _sign_rs256_jwt(priv1, {"alg": "RS256", "kid": f"spray-kid-{idx}"}, payload)
        assert (
            get_auth_identity(_make_request(headers=[("Cf-Access-Jwt-Assertion", unk_tok)]))["authenticated"] is False
        )
    assert len(configured_cf_access["fetch_calls"]) == 1


@pytest.mark.unit
def test_cf_access_rejects_non_rsa_jwk_and_rotates_after_ttl(
    monkeypatch: pytest.MonkeyPatch,
    configured_cf_access: dict[str, Any],
    cf_rsa_keys: dict[str, tuple[rsa.RSAPrivateKey, dict[str, Any]]],
) -> None:
    """P0-9: Non-RSA JWKs are rejected; rotated keys are fetched after cooldown/TTL expires."""
    priv1, jwk1 = cf_rsa_keys["k1"]
    priv2, jwk2 = cf_rsa_keys["k2"]
    now = int(time.time())
    payload = {
        "iss": f"https://{configured_cf_access['team_domain']}",
        "aud": [configured_cf_access["aud"]],
        "email": "admin@credence.run",
        "iat": now - 5,
        "nbf": now - 5,
        "exp": now + 300,
    }

    # Replace JWKS with non-RSA kty="oct" carrying matching kid -> rejected
    configured_cf_access["jwks_keys"][:] = [{**jwk1, "kty": "oct"}]
    tok1 = _sign_rs256_jwt(priv1, {"alg": "RS256", "kid": "cf-kid-1"}, payload)
    assert get_auth_identity(_make_request(headers=[("Cf-Access-Jwt-Assertion", tok1)]))["authenticated"] is False

    # Simulate key rotation to k2 after TTL expires
    configured_cf_access["jwks_keys"][:] = [jwk2]
    future_mono = time.monotonic() + security_mod._JWKS_CACHE_TTL_SECONDS + 10.0
    monkeypatch.setattr(security_mod.time, "monotonic", lambda: future_mono)
    tok2 = _sign_rs256_jwt(priv2, {"alg": "RS256", "kid": "cf-kid-2"}, payload)
    identity = get_auth_identity(_make_request(headers=[("Cf-Access-Jwt-Assertion", tok2)]))
    assert identity["authenticated"] is True
    assert identity["identity"] == "admin@credence.run"


@pytest.mark.unit
def test_require_operator_stdio_vs_http_and_sse_unit(monkeypatch: pytest.MonkeyPatch) -> None:
    """Slice 1 action seam: require_operator permits stdio local operator and gates http/sse."""
    from types import SimpleNamespace

    from credence.server.middleware.security import OperatorAuthError, require_operator

    monkeypatch.setattr(settings, "ENV", "production")
    monkeypatch.setattr(settings, "CREDENCE_ADMIN_API_KEY", "action-seam-secret-42")
    monkeypatch.setattr(settings, "CREDENCE_TRUST_LOOPBACK", False)

    # stdio permits local operator with None or Request-less Context
    stdio_id = require_operator(None, transport_mode="stdio")
    assert stdio_id == {
        "authenticated": True,
        "role": "OPERATOR",
        "identity": "local-stdio",
        "method": "STDIO_LOCAL",
    }

    # http / sse fail closed when unauthenticated or ctx is None
    for mode in ("http", "sse", "unknown"):
        with pytest.raises(OperatorAuthError):
            require_operator(None, transport_mode=mode)
        with pytest.raises(PermissionError):
            require_operator(_make_request(client_host="127.0.0.1"), transport_mode=mode)

    # Valid Starlette Request passes
    valid_req = _make_request(headers=[("Authorization", "Bearer action-seam-secret-42")])
    assert require_operator(valid_req, transport_mode="http")["method"] == "API_KEY"

    # Valid MCP Context-shaped object passes
    fake_ctx = SimpleNamespace(_request_context=SimpleNamespace(request=valid_req))
    assert require_operator(fake_ctx, transport_mode="sse")["method"] == "API_KEY"


@pytest.mark.unit
def test_non_ascii_tokens_and_jwt_claims_fail_closed_without_type_error(
    monkeypatch: pytest.MonkeyPatch,
    configured_cf_access: dict[str, Any],
    cf_rsa_keys: dict[str, tuple[rsa.RSAPrivateKey, dict[str, Any]]],
) -> None:
    """B2: Non-ASCII Bearer/API key tokens and JWT iss/aud claims fail closed (never raise TypeError)."""
    from credence.server.middleware.security import OperatorAuthError, require_operator

    monkeypatch.setattr(settings, "ENV", "production")
    monkeypatch.setattr(settings, "CREDENCE_ADMIN_API_KEY", "ascii-operator-secret")
    monkeypatch.setattr(settings, "CREDENCE_TRUST_LOOPBACK", False)

    # Non-ASCII Bearer / X-Credence-Admin-Key / X-API-Key (latin-1 bytes >= 0x80)
    for hdr_name, hdr_val in (
        ("Authorization", "Bearer s3cr\xe9t"),
        ("X-Credence-Admin-Key", "s3cr\xe9t"),
        ("X-API-Key", "s3cr\xe9t"),
    ):
        req = _make_request(headers=[(hdr_name, hdr_val)], client_host="203.0.113.10")
        assert get_auth_identity(req)["authenticated"] is False
        assert is_authenticated_operator(req) is False
        with pytest.raises(OperatorAuthError):
            require_operator(req, transport_mode="http")

    # Non-ASCII JWT iss and aud claims must also fail closed without TypeError
    priv1, _ = cf_rsa_keys["k1"]
    now = int(time.time())
    for bad_claim in (
        {"iss": "https://caf\xe9.cloudflareaccess.com", "aud": [configured_cf_access["aud"]]},
        {"iss": f"https://{configured_cf_access['team_domain']}", "aud": "aud-caf\xe9"},
        {"iss": f"https://{configured_cf_access['team_domain']}", "aud": ["aud-caf\xe9"]},
    ):
        tok = _sign_rs256_jwt(
            priv1,
            {"alg": "RS256", "kid": "cf-kid-1"},
            {
                **bad_claim,
                "email": "admin@credence.run",
                "iat": now - 5,
                "nbf": now - 5,
                "exp": now + 300,
            },
        )
        req = _make_request(headers=[("Cf-Access-Jwt-Assertion", tok)])
        assert get_auth_identity(req)["authenticated"] is False
        with pytest.raises(OperatorAuthError):
            require_operator(req, transport_mode="http")


@pytest.mark.unit
@pytest.mark.asyncio
async def test_config_profile_endpoint_enforces_operator_auth_and_auth_config_accuracy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """B1 & N3: POST /api/config/profile rejects anonymous escalation (401) and /api/auth/config reflects key state."""
    from credence.config import CostProfile
    from credence.server.app import create_server_app

    monkeypatch.setattr(settings, "ENV", "production")
    monkeypatch.setattr(settings, "CREDENCE_ADMIN_API_KEY", "profile-op-secret-555")
    monkeypatch.setattr(settings, "CREDENCE_TRUST_LOOPBACK", False)
    monkeypatch.setattr(settings, "CREDENCE_PROFILE", CostProfile.ECONOMY)

    app = create_server_app(enable_sifter=False, enable_boredom=False)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        # B1: Anonymous POST /api/config/profile must return 401 and NOT mutate CREDENCE_PROFILE
        for path in ("/api/config/profile", "/api/v1/config/profile"):
            unauth_resp = await client.post(path, json={"profile": "ultra"})
            assert unauth_resp.status_code == 401
            assert settings.CREDENCE_PROFILE == CostProfile.ECONOMY

        # B1: Authenticated operator POST /api/config/profile succeeds (200) without TypeError
        auth_resp = await client.post(
            "/api/config/profile",
            headers={"Authorization": "Bearer profile-op-secret-555"},
            json={"profile": "balanced"},
        )
        assert auth_resp.status_code == 200
        assert auth_resp.json()["active_profile"] == "balanced"
        assert settings.CREDENCE_PROFILE == CostProfile.BALANCED

        # N3: /api/auth/config reports api_key_auth_enabled strictly from CREDENCE_ADMIN_API_KEY (not ENV != prod)
        monkeypatch.setattr(settings, "ENV", "development")
        monkeypatch.setattr(settings, "CREDENCE_ADMIN_API_KEY", None)
        cfg_unset = await client.get("/api/auth/config")
        assert cfg_unset.status_code == 200
        assert cfg_unset.json()["api_key_auth_enabled"] is False

        monkeypatch.setattr(settings, "CREDENCE_ADMIN_API_KEY", "profile-op-secret-555")
        cfg_set = await client.get("/api/auth/config")
        assert cfg_set.status_code == 200
        assert cfg_set.json()["api_key_auth_enabled"] is True


@pytest.mark.unit
@pytest.mark.asyncio
async def test_require_operator_real_mcp_streamable_http_and_sse_asgi(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prove runner-based MCP SDK populates ctx._request_context.request on real /mcp and /sse ASGI transports."""
    import asyncio

    from credence.server.middleware.security import OperatorAuthError, require_operator

    monkeypatch.setattr(settings, "ENV", "production")
    monkeypatch.setattr(settings, "CREDENCE_ADMIN_API_KEY", "mcp-real-asgi-secret-777")
    monkeypatch.setattr(settings, "CREDENCE_TRUST_LOOPBACK", False)

    mcp = MCPServer(name="credence-auth-probe")

    @mcp.tool(name="probe_operator_auth")
    async def probe_operator_auth(ctx: Context) -> str:
        try:
            identity = require_operator(ctx, transport_mode="http")
            return json.dumps({"status": "ok", "identity": identity})
        except OperatorAuthError as exc:
            return json.dumps({"status": "unauthorized", "error": str(exc)})

    # 1. Real Streamable HTTP (/mcp) ASGI transport
    http_app = mcp.streamable_http_app(host="0.0.0.0", json_response=True)
    async with http_app.router.lifespan_context(http_app):
        async with AsyncClient(transport=ASGITransport(app=http_app), base_url="http://testserver") as client:
            init_headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
            init_resp = await client.post(
                "/mcp",
                headers=init_headers,
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {},
                        "clientInfo": {"name": "pytest", "version": "1.0"},
                    },
                },
            )
            assert init_resp.status_code == 200
            session_id = init_resp.headers["mcp-session-id"]
            sess_headers = {**init_headers, "mcp-session-id": session_id}

            await client.post(
                "/mcp",
                headers=sess_headers,
                json={"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
            )

            # Unauthenticated call -> rejected
            unauth_resp = await client.post(
                "/mcp",
                headers=sess_headers,
                json={
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": "probe_operator_auth", "arguments": {}},
                },
            )
            assert unauth_resp.status_code == 200
            unauth_payload = json.loads(unauth_resp.json()["result"]["content"][0]["text"])
            assert unauth_payload["status"] == "unauthorized"

            # Authenticated call with valid Bearer token -> recognized as OPERATOR!
            auth_resp = await client.post(
                "/mcp",
                headers={**sess_headers, "Authorization": "Bearer mcp-real-asgi-secret-777"},
                json={
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "probe_operator_auth", "arguments": {}},
                },
            )
            assert auth_resp.status_code == 200
            auth_payload = json.loads(auth_resp.json()["result"]["content"][0]["text"])
            assert auth_payload["status"] == "ok"
            assert auth_payload["identity"]["role"] == "OPERATOR"
            assert auth_payload["identity"]["method"] == "API_KEY"

    # 2. Real legacy SSE (/sse + POST /messages/) ASGI transport (streaming send queue avoids ASGITransport buffering)
    sse_app = mcp.sse_app(host="0.0.0.0")
    sse_chunks: asyncio.Queue[bytes] = asyncio.Queue()
    sse_disconnect = asyncio.Event()

    sse_scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/sse",
        "raw_path": b"/sse",
        "query_string": b"",
        "headers": [(b"host", b"testserver"), (b"accept", b"text/event-stream")],
        "client": ("198.51.100.20", 51234),
        "server": ("testserver", 80),
    }

    async def _sse_receive() -> dict[str, Any]:
        await sse_disconnect.wait()
        return {"type": "http.disconnect"}

    async def _sse_send(message: MutableMapping[str, Any]) -> None:
        if message.get("type") == "http.response.body":
            body = message.get("body", b"")
            if body:
                await sse_chunks.put(body)

    sse_task = asyncio.create_task(sse_app(sse_scope, _sse_receive, _sse_send))
    buffer = ""
    event_name = ""
    post_endpoint = ""
    rpc_results: dict[int, dict[str, Any]] = {}

    async def _pump_until(condition) -> None:
        nonlocal buffer, event_name, post_endpoint
        while not condition():
            chunk = await asyncio.wait_for(sse_chunks.get(), timeout=5.0)
            buffer += chunk.decode("utf-8")
            while "\n" in buffer:
                raw_line, buffer = buffer.split("\n", 1)
                line = raw_line.rstrip("\r")
                if line.startswith("event:"):
                    event_name = line.removeprefix("event:").strip()
                elif line.startswith("data:"):
                    data = line.removeprefix("data:").strip()
                    if event_name == "endpoint":
                        post_endpoint = data
                    elif event_name == "message":
                        msg = json.loads(data)
                        if "id" in msg:
                            rpc_results[int(msg["id"])] = msg

    try:
        await _pump_until(lambda: bool(post_endpoint))
        async with AsyncClient(transport=ASGITransport(app=sse_app), base_url="http://testserver") as client:
            r_init = await client.post(
                post_endpoint,
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "clientInfo": {"name": "pytest-sse", "version": "1.0"},
                    },
                },
            )
            assert r_init.status_code == 202
            await _pump_until(lambda: 1 in rpc_results)

            await client.post(
                post_endpoint, json={"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}
            )

            # Unauthenticated POST /messages/ -> unauthorized
            r_unauth = await client.post(
                post_endpoint,
                json={
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": "probe_operator_auth", "arguments": {}},
                },
            )
            assert r_unauth.status_code == 202

            # Authenticated POST /messages/ with X-Credence-Admin-Key -> recognized as OPERATOR!
            r_auth = await client.post(
                post_endpoint,
                headers={"X-Credence-Admin-Key": "mcp-real-asgi-secret-777"},
                json={
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "probe_operator_auth", "arguments": {}},
                },
            )
            assert r_auth.status_code == 202

            await _pump_until(lambda: 2 in rpc_results and 3 in rpc_results)
    finally:
        sse_disconnect.set()
        sse_task.cancel()
        try:
            await sse_task
        except asyncio.CancelledError:
            pass

    sse_unauth = json.loads(rpc_results[2]["result"]["content"][0]["text"])
    assert sse_unauth["status"] == "unauthorized"
    sse_auth = json.loads(rpc_results[3]["result"]["content"][0]["text"])
    assert sse_auth["status"] == "ok"
    assert sse_auth["identity"]["role"] == "OPERATOR"
    assert sse_auth["identity"]["method"] == "API_KEY"


@pytest.mark.unit
def test_n3_edge_origin_secret_defaults_unset_and_scrubbed_in_unit_env() -> None:
    """N3 Option A: CREDENCE_EDGE_ORIGIN_SECRET defaults to None and is scrubbed in hermetic unit tests."""
    import os

    cfg = _new_settings_no_dotenv()
    assert cfg.CREDENCE_EDGE_ORIGIN_SECRET is None
    assert settings.CREDENCE_EDGE_ORIGIN_SECRET is None
    assert os.environ.get("CREDENCE_EDGE_ORIGIN_SECRET") is None


@pytest.mark.unit
def test_n3_extract_client_ip_authenticated_edge_and_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    """N3 Option A: Trust validated CF-Connecting-IP strictly when X-Credence-Edge-Auth matches; fail closed otherwise."""
    from credence.server.middleware.rate_limit import compute_rate_limit_key, extract_client_ip

    secret = "edge-origin-secret-alpha-777"
    monkeypatch.setattr(settings, "TRUSTED_PROXY_HOPS", 1)
    monkeypatch.setattr(settings, "CREDENCE_EDGE_ORIGIN_SECRET", secret)

    # 1. Valid X-Credence-Edge-Auth + CF-Connecting-IP isolates users behind the same Cloudflare PoP IP
    req_user_a = _make_request(
        headers=[
            ("X-Credence-Edge-Auth", secret),
            ("CF-Connecting-IP", "203.0.113.10"),
            ("X-Forwarded-For", "203.0.113.10, 172.70.1.5"),
        ],
        client_host="10.0.0.1",
    )
    req_user_b = _make_request(
        headers=[
            ("X-Credence-Edge-Auth", secret),
            ("CF-Connecting-IP", "203.0.113.20"),
            ("X-Forwarded-For", "203.0.113.20, 172.70.1.5"),
        ],
        client_host="10.0.0.1",
    )
    assert extract_client_ip(req_user_a) == "203.0.113.10"
    assert extract_client_ip(req_user_b) == "203.0.113.20"

    # IPv6 and IPv4-mapped IPv6 normalization via CF-Connecting-IP
    req_v6 = _make_request(
        headers=[
            ("X-Credence-Edge-Auth", secret),
            ("CF-Connecting-IP", "2001:0db8:abcd:1234::beef"),
            ("X-Forwarded-For", "172.70.1.5"),
        ],
        client_host="10.0.0.1",
    )
    assert extract_client_ip(req_v6) == "2001:db8:abcd:1234::beef"
    assert compute_rate_limit_key(extract_client_ip(req_v6)) == "2001:db8:abcd:1234::/64"

    req_v4_mapped = _make_request(
        headers=[
            ("X-Credence-Edge-Auth", secret),
            ("CF-Connecting-IP", "::ffff:203.0.113.44"),
            ("X-Forwarded-For", "172.70.1.5"),
        ],
        client_host="10.0.0.1",
    )
    assert extract_client_ip(req_v4_mapped) == "203.0.113.44"

    # 2. Valid X-Credence-Edge-Auth with absent, malformed, multi-value, or duplicate CF-Connecting-IP -> rightmost hop
    for bad_cf_headers in (
        [("X-Credence-Edge-Auth", secret), ("X-Forwarded-For", "9.9.9.9, 172.70.1.5")],
        [("X-Credence-Edge-Auth", secret), ("CF-Connecting-IP", ""), ("X-Forwarded-For", "9.9.9.9, 172.70.1.5")],
        [
            ("X-Credence-Edge-Auth", secret),
            ("CF-Connecting-IP", "not-an-ip"),
            ("X-Forwarded-For", "9.9.9.9, 172.70.1.5"),
        ],
        [
            ("X-Credence-Edge-Auth", secret),
            ("CF-Connecting-IP", "203.0.113.10, 203.0.113.11"),
            ("X-Forwarded-For", "9.9.9.9, 172.70.1.5"),
        ],
        [
            ("X-Credence-Edge-Auth", secret),
            ("CF-Connecting-IP", "203.0.113.10"),
            ("CF-Connecting-IP", "203.0.113.11"),
            ("X-Forwarded-For", "9.9.9.9, 172.70.1.5"),
        ],
    ):
        assert extract_client_ip(_make_request(headers=bad_cf_headers, client_host="10.0.0.1")) == "172.70.1.5"

    # 3. Missing, wrong, non-ASCII, or duplicate X-Credence-Edge-Auth -> NEVER trust CF-Connecting-IP or leftmost XFF
    for bad_auth_headers in (
        [("CF-Connecting-IP", "198.51.100.7"), ("X-Forwarded-For", "9.9.9.9, 198.51.100.99")],
        [
            ("X-Credence-Edge-Auth", "wrong-secret"),
            ("CF-Connecting-IP", "198.51.100.7"),
            ("X-Forwarded-For", "9.9.9.9, 198.51.100.99"),
        ],
        [
            ("X-Credence-Edge-Auth", "s3cr\xe9t-non-ascii"),
            ("CF-Connecting-IP", "198.51.100.7"),
            ("X-Forwarded-For", "9.9.9.9, 198.51.100.99"),
        ],
        [
            ("X-Credence-Edge-Auth", secret),
            ("X-Credence-Edge-Auth", secret),
            ("CF-Connecting-IP", "198.51.100.7"),
            ("X-Forwarded-For", "9.9.9.9, 198.51.100.99"),
        ],
    ):
        assert extract_client_ip(_make_request(headers=bad_auth_headers, client_host="10.0.0.1")) == "198.51.100.99"

    # 4. Unset / blank CREDENCE_EDGE_ORIGIN_SECRET -> fail closed (never trusts CF-Connecting-IP)
    for unset_secret in (None, "", "   "):
        monkeypatch.setattr(settings, "CREDENCE_EDGE_ORIGIN_SECRET", unset_secret)
        req_unset = _make_request(
            headers=[
                ("X-Credence-Edge-Auth", ""),
                ("CF-Connecting-IP", "198.51.100.7"),
                ("X-Forwarded-For", "9.9.9.9, 198.51.100.99"),
            ],
            client_host="10.0.0.1",
        )
        assert extract_client_ip(req_unset) == "198.51.100.99"


@pytest.mark.unit
@pytest.mark.asyncio
async def test_n3_http_rate_limit_middleware_dual_ingress_isolation(monkeypatch: pytest.MonkeyPatch) -> None:
    """N3 Option A: HTTP rate-limit middleware isolates Cloudflare users while blocking forged direct ingress."""
    from credence.server.app import create_server_app
    from credence.server.middleware.rate_limit import http_api_limiter, reset_rate_limiters

    secret = "edge-origin-http-secret-555"
    reset_rate_limiters()
    monkeypatch.setattr(settings, "TRUSTED_PROXY_HOPS", 1)
    monkeypatch.setattr(settings, "CREDENCE_EDGE_ORIGIN_SECRET", secret)
    monkeypatch.setattr(http_api_limiter, "max_requests", 3)

    app = create_server_app(enable_sifter=False, enable_boredom=False)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        # User A behind shared Cloudflare PoP 172.70.1.5 consumes its 3-request bucket -> 4th gets 429
        for _ in range(3):
            ok_a = await client.get(
                "/api/auth/config",
                headers={
                    "X-Credence-Edge-Auth": secret,
                    "CF-Connecting-IP": "203.0.113.10",
                    "X-Forwarded-For": "203.0.113.10, 172.70.1.5",
                },
            )
            assert ok_a.status_code == 200
        blocked_a = await client.get(
            "/api/auth/config",
            headers={
                "X-Credence-Edge-Auth": secret,
                "CF-Connecting-IP": "203.0.113.10",
                "X-Forwarded-For": "203.0.113.10, 172.70.1.5",
            },
        )
        assert blocked_a.status_code == 429

        # User B behind the EXACT SAME Cloudflare PoP 172.70.1.5 has an independent bucket -> 200
        ok_b = await client.get(
            "/api/auth/config",
            headers={
                "X-Credence-Edge-Auth": secret,
                "CF-Connecting-IP": "203.0.113.20",
                "X-Forwarded-For": "203.0.113.20, 172.70.1.5",
            },
        )
        assert ok_b.status_code == 200

        # Direct *.run.app attacker rotating forged CF-Connecting-IP + leftmost XFF without valid secret -> 429 on 4th
        for idx in range(3):
            res_direct = await client.get(
                "/api/auth/config",
                headers={
                    "X-Credence-Edge-Auth": "forged-secret" if idx % 2 else "",
                    "CF-Connecting-IP": f"203.0.113.{50 + idx}",
                    "X-Forwarded-For": f"10.0.0.{idx + 1}, 198.51.100.99",
                },
            )
            assert res_direct.status_code == 200
        blocked_direct = await client.get(
            "/api/auth/config",
            headers={
                "CF-Connecting-IP": "203.0.113.99",
                "X-Forwarded-For": "10.0.0.99, 198.51.100.99",
            },
        )
        assert blocked_direct.status_code == 429


def _google_oidc_payload(
    email: str = "credence-boredom-cron-sa@credence-prod-505902.iam.gserviceaccount.com",
    aud: str = "https://credence-server-xyz-uc.a.run.app/cron/boredom",
    **overrides: Any,
) -> dict[str, Any]:
    now = int(time.time())
    base: dict[str, Any] = {
        "iss": "https://accounts.google.com",
        "aud": aud,
        "email": email,
        "email_verified": True,
        "iat": now - 10,
        "exp": now + 300,
    }
    base.update(overrides)
    return base


@pytest.mark.unit
@pytest.mark.parametrize("issuer", ["https://accounts.google.com", "accounts.google.com"])
def test_google_oidc_jwt_valid_claims_and_signature_accepted(
    cf_rsa_keys: dict[str, tuple[rsa.RSAPrivateKey, dict[str, Any]]],
    issuer: str,
) -> None:
    """P0-NEW-2: Valid RS256 Google OIDC JWT matching email, audience, issuer, and email_verified succeeds."""
    from credence.server.middleware.security import verify_google_oidc_jwt

    priv1, jwk1 = cf_rsa_keys["k1"]
    sa_email = "credence-boredom-cron-sa@credence-prod-505902.iam.gserviceaccount.com"
    expected_aud = "https://credence-server-xyz-uc.a.run.app/cron/boredom"
    token = _sign_rs256_jwt(
        priv1,
        {"alg": "RS256", "kid": "cf-kid-1", "typ": "JWT"},
        _google_oidc_payload(email=sa_email.upper(), aud=expected_aud, iss=issuer),
    )

    verified = verify_google_oidc_jwt(token, sa_email, expected_aud, jwks_keys=[jwk1])
    assert verified == sa_email


@pytest.mark.unit
def test_google_oidc_jwt_rejects_forged_claims_alg_and_config(
    cf_rsa_keys: dict[str, tuple[rsa.RSAPrivateKey, dict[str, Any]]],
) -> None:
    """P0-NEW-2: Forged alg, signature, issuer, audience, unverified/wrong email, or expired/future iat fail closed."""
    from credence.server.middleware.security import verify_google_oidc_jwt

    priv1, jwk1 = cf_rsa_keys["k1"]
    priv2, _ = cf_rsa_keys["k2"]
    sa_email = "credence-boredom-cron-sa@credence-prod-505902.iam.gserviceaccount.com"
    expected_aud = "https://credence-server-xyz-uc.a.run.app/cron/boredom"
    now = int(time.time())
    good = _google_oidc_payload(email=sa_email, aud=expected_aud)

    # Unset expected email or audience -> fail closed
    valid_tok = _sign_rs256_jwt(priv1, {"alg": "RS256", "kid": "cf-kid-1"}, good)
    assert verify_google_oidc_jwt(valid_tok, None, expected_aud, jwks_keys=[jwk1]) is None
    assert verify_google_oidc_jwt(valid_tok, sa_email, None, jwks_keys=[jwk1]) is None
    assert verify_google_oidc_jwt(valid_tok, "", expected_aud, jwks_keys=[jwk1]) is None

    # Wrong alg / wrong key / missing kid
    none_tok = (
        f"{_b64url(json.dumps({'alg': 'none', 'kid': 'cf-kid-1'}).encode())}.{_b64url(json.dumps(good).encode())}."
    )
    rs512_tok = _sign_rs256_jwt(priv1, {"alg": "RS512", "kid": "cf-kid-1"}, good, hash_alg=hashes.SHA512())
    wrong_key_tok = _sign_rs256_jwt(priv2, {"alg": "RS256", "kid": "cf-kid-1"}, good)
    no_kid_tok = _sign_rs256_jwt(priv1, {"alg": "RS256"}, good)
    for bad_tok in (none_tok, rs512_tok, wrong_key_tok, no_kid_tok):
        assert verify_google_oidc_jwt(bad_tok, sa_email, expected_aud, jwks_keys=[jwk1]) is None

    # Invalid claim mutations
    bad_payloads: list[dict[str, Any]] = [
        {**good, "iss": "https://evil.example.com"},
        {**good, "aud": "https://other-service.a.run.app/cron/boredom"},
        {**good, "email": "other-sa@credence-prod-505902.iam.gserviceaccount.com"},
        {**good, "email_verified": False},
        {**good, "email_verified": "true"},
        {k: v for k, v in good.items() if k != "email_verified"},
        {**good, "exp": now - 120},
        {k: v for k, v in good.items() if k != "exp"},
        {**good, "iat": now + 120},
        {k: v for k, v in good.items() if k != "iat"},
        {**good, "iat": now + 400, "exp": now + 300},
    ]
    for bad in bad_payloads:
        tok = _sign_rs256_jwt(priv1, {"alg": "RS256", "kid": "cf-kid-1"}, bad)
        assert verify_google_oidc_jwt(tok, sa_email, expected_aud, jwks_keys=[jwk1]) is None, f"Should reject {bad}"


@pytest.mark.unit
def test_google_oidc_jwks_cache_and_cron_or_admin_auth_seam(
    monkeypatch: pytest.MonkeyPatch,
    cf_rsa_keys: dict[str, tuple[rsa.RSAPrivateKey, dict[str, Any]]],
) -> None:
    """P0-NEW-2: _check_cron_or_admin_auth accepts admin key OR verified Google OIDC JWT and enforces JWKS cooldown."""
    from credence.server.middleware.security import _check_cron_or_admin_auth, clear_cf_access_jwks_cache

    priv1, jwk1 = cf_rsa_keys["k1"]
    sa_email = "credence-boredom-cron-sa@credence-dev-495173.iam.gserviceaccount.com"
    expected_aud = "https://credence-dev-xyz-uc.a.run.app/cron/boredom"

    monkeypatch.setattr(settings, "ENV", "production")
    monkeypatch.setattr(settings, "CREDENCE_ADMIN_API_KEY", "admin-cron-key-123")
    monkeypatch.setattr(settings, "CREDENCE_TRUST_LOOPBACK", False)
    monkeypatch.setattr(settings, "CREDENCE_CRON_SERVICE_ACCOUNT_EMAIL", sa_email)
    monkeypatch.setattr(settings, "CREDENCE_CRON_AUDIENCE", expected_aud)
    clear_cf_access_jwks_cache()

    fetch_count = 0

    def _fake_google_jwks() -> list[dict[str, Any]]:
        nonlocal fetch_count
        fetch_count += 1
        return [jwk1]

    monkeypatch.setattr(security_mod, "_fetch_google_oidc_jwks", _fake_google_jwks)

    # 1. Anonymous request rejected
    assert _check_cron_or_admin_auth(_make_request(path="/cron/boredom")) is False

    # 2. Admin API key accepted
    admin_req = _make_request(path="/cron/boredom", headers=[("Authorization", "Bearer admin-cron-key-123")])
    assert _check_cron_or_admin_auth(admin_req) is True

    # 3. Valid Google OIDC Bearer JWT accepted & cached (single JWKS fetch across repeated calls)
    oidc_tok = _sign_rs256_jwt(
        priv1,
        {"alg": "RS256", "kid": "cf-kid-1"},
        _google_oidc_payload(email=sa_email, aud=expected_aud),
    )
    oidc_req = _make_request(path="/cron/boredom", headers=[("Authorization", f"Bearer {oidc_tok}")])
    assert _check_cron_or_admin_auth(oidc_req) is True
    assert _check_cron_or_admin_auth(oidc_req) is True
    assert fetch_count == 1

    # 4. Unknown kid spray respects cooldown window (zero extra fetches)
    for idx in range(5):
        unk_tok = _sign_rs256_jwt(
            priv1,
            {"alg": "RS256", "kid": f"unknown-google-kid-{idx}"},
            _google_oidc_payload(email=sa_email, aud=expected_aud),
        )
        assert (
            _check_cron_or_admin_auth(
                _make_request(path="/cron/boredom", headers=[("Authorization", f"Bearer {unk_tok}")])
            )
            is False
        )
    assert fetch_count == 1

    # 5. Google OIDC token MUST NOT authenticate non-cron admin endpoints via _check_admin_auth
    assert _check_admin_auth(oidc_req) is False


@pytest.mark.unit
def test_google_oidc_jwt_multi_audience_allowlist_pipe_and_comma(
    cf_rsa_keys: dict[str, tuple[rsa.RSAPrivateKey, dict[str, Any]]],
) -> None:
    """P0-NEW-2: Pipe/comma/whitespace-delimited expected_audience supports Cloud Run dual URLs and fails closed."""
    from credence.server.middleware.security import verify_google_oidc_jwt

    priv1, jwk1 = cf_rsa_keys["k1"]
    sa_email = "credence-boredom-cron-sa@credence-prod-505902.iam.gserviceaccount.com"
    aud_legacy = "https://credence-server-abc123-uc.a.run.app/cron/boredom"
    aud_regional = "https://credence-server-123456789.us-central1.run.app/cron/boredom"
    aud_custom = "https://credence.run/cron/boredom"
    allowlist_pipe = f"{aud_regional}|{aud_legacy}|{aud_custom}"

    for allowed_aud in (aud_regional, aud_legacy, aud_custom):
        tok = _sign_rs256_jwt(
            priv1,
            {"alg": "RS256", "kid": "cf-kid-1"},
            _google_oidc_payload(email=sa_email, aud=allowed_aud),
        )
        assert verify_google_oidc_jwt(tok, sa_email, allowlist_pipe, jwks_keys=[jwk1]) == sa_email

    # Unlisted audience is still rejected even when allowlist has multiple entries
    unlisted_tok = _sign_rs256_jwt(
        priv1,
        {"alg": "RS256", "kid": "cf-kid-1"},
        _google_oidc_payload(email=sa_email, aud="https://evil-service.a.run.app/cron/boredom"),
    )
    assert verify_google_oidc_jwt(unlisted_tok, sa_email, allowlist_pipe, jwks_keys=[jwk1]) is None

    # Delimiter-only / blank allowlist fails closed
    valid_tok = _sign_rs256_jwt(
        priv1,
        {"alg": "RS256", "kid": "cf-kid-1"},
        _google_oidc_payload(email=sa_email, aud=aud_regional),
    )
    assert verify_google_oidc_jwt(valid_tok, sa_email, " | ,  ", jwks_keys=[jwk1]) is None
