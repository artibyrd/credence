"""FastMCP Tool & Resource Definitions for Credence."""

from __future__ import annotations

import json
import logging
from typing import Any, Optional

import httpx
from mcp.server.mcpserver import Context, MCPServer

from credence.ingestion import security as ingestion_security
from credence.server.middleware.security import OperatorAuthError, require_operator

logger = logging.getLogger("credence.server.mcp")


def _guard_operator(ctx: Optional[Context], transport_mode: str) -> Optional[str]:
    """Enforce action-level operator authorization for outbound mesh discovery/submission tools."""
    try:
        require_operator(ctx, transport_mode=transport_mode, allow_loopback=False)
        return None
    except OperatorAuthError as exc:
        return json.dumps({"status": "unauthorized", "error": str(exc)}, indent=2)


def _validate_mesh_http_endpoint(url: str, *, allow_local: bool) -> str:
    """Validate that a mesh endpoint or seed URL is HTTP(S) and safe/resolvable."""
    clean_url = ingestion_security.validate_safe_url_syntax(url, allow_local=allow_local, http_only=True)
    return ingestion_security.validate_safe_url(clean_url, allow_local=allow_local, require_resolvable=True)


def _format_mesh_response(resp: httpx.Response) -> str:
    """Serialize valid JSON upstream responses while redacting arbitrary non-JSON bodies."""
    media_type = resp.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media_type == "application/json":
        try:
            return json.dumps(
                {
                    "status_code": resp.status_code,
                    "response": resp.json(),
                },
                indent=2,
            )
        except ValueError:
            pass
    return json.dumps(
        {
            "status_code": resp.status_code,
            "error": f"Upstream node returned non-JSON response (HTTP {resp.status_code}).",
        },
        indent=2,
    )


async def _post_mesh_payload(
    clean_endpoint: str,
    path_suffix: str,
    payload: Any,
    *,
    timeout: float,
    allow_local: bool,
) -> str:
    """POST a JSON payload to a pre-validated endpoint through the DNS-pinned SSRF-safe AsyncClient."""
    from credence.config import settings

    submit_url = f"{clean_endpoint.rstrip('/')}{path_suffix}"
    api_key = (settings.CREDENCE_ADMIN_API_KEY or "").strip()
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else None
    try:
        async with ingestion_security.create_safe_async_client(timeout=timeout, allow_local=allow_local) as client:
            resp = await client.post(submit_url, json=payload, headers=headers)
    except ValueError as exc:
        return json.dumps({"status": "rejected", "error": str(exc)}, indent=2)

    return _format_mesh_response(resp)


def _register_mesh_tools(server: MCPServer, transport_mode: str = "stdio") -> None:
    """Register P2P mesh discovery and attestation submission tools (operator-gated)."""
    allow_local = transport_mode == "stdio"

    @server.tool(
        name="credence_get_seed_nodes",
        description="Retrieve verified active P2P bootstrap seed nodes from seeds.credence.nexus or fallback sources.",
    )
    async def get_seed_nodes(
        seed_url: Optional[str] = None,
        ctx: Optional[Context] = None,
    ) -> str:
        if (auth_err := _guard_operator(ctx, transport_mode)) is not None:
            return auth_err
        from credence.config import settings
        from credence.mesh.discovery import BootstrapDiscovery

        target_seed_url = (seed_url if seed_url is not None else settings.DEFAULT_SEED_URL).strip()
        try:
            clean_seed_url = _validate_mesh_http_endpoint(target_seed_url, allow_local=allow_local)
        except ValueError as exc:
            return json.dumps({"status": "rejected", "error": str(exc)}, indent=2)

        discovery = BootstrapDiscovery(seed_url=clean_seed_url, allow_local=allow_local)
        peer_urls = await discovery.discover_peers()
        return json.dumps(
            {
                "canonical_seed_url": discovery.seed_url,
                "discovered_peers_count": len(peer_urls),
                "peer_urls": peer_urls,
            },
            indent=2,
        )

    @server.tool(
        name="credence_submit_mesh_attestation",
        description="Submit a cryptographically signed AuditReport to a remote Credence mesh node.",
    )
    async def submit_mesh_attestation(
        report_json: str,
        node_url: Optional[str] = None,
        ctx: Optional[Context] = None,
    ) -> str:
        if (auth_err := _guard_operator(ctx, transport_mode)) is not None:
            return auth_err
        from credence.config import settings

        endpoint = node_url or settings.CREDENCE_SENTINEL_NODE_URL or "http://127.0.0.1:8000"
        try:
            clean_endpoint = _validate_mesh_http_endpoint(endpoint, allow_local=allow_local)
        except ValueError as exc:
            return json.dumps({"status": "rejected", "error": str(exc)}, indent=2)

        try:
            payload = json.loads(report_json) if isinstance(report_json, str) else report_json
        except Exception as e:
            return json.dumps({"error": f"Invalid JSON payload: {e}"})

        return await _post_mesh_payload(
            clean_endpoint,
            "/api/mesh/submit-attestation",
            payload,
            timeout=30.0,
            allow_local=allow_local,
        )

    @server.tool(
        name="credence_submit_mesh_batch",
        description="Submit a batch of cryptographically signed AuditReports to a remote Credence mesh node.",
    )
    async def submit_mesh_batch(
        batch_json: str,
        node_url: Optional[str] = None,
        ctx: Optional[Context] = None,
    ) -> str:
        if (auth_err := _guard_operator(ctx, transport_mode)) is not None:
            return auth_err
        from credence.config import settings

        endpoint = node_url or settings.CREDENCE_SENTINEL_NODE_URL or "http://127.0.0.1:8000"
        try:
            clean_endpoint = _validate_mesh_http_endpoint(endpoint, allow_local=allow_local)
        except ValueError as exc:
            return json.dumps({"status": "rejected", "error": str(exc)}, indent=2)

        try:
            payload = json.loads(batch_json) if isinstance(batch_json, str) else batch_json
        except Exception as e:
            return json.dumps({"error": f"Invalid JSON batch payload: {e}"})

        return await _post_mesh_payload(
            clean_endpoint,
            "/api/mesh/submit-batch",
            payload,
            timeout=45.0,
            allow_local=allow_local,
        )
