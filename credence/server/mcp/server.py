"""FastMCP 2.0 Server Factory for Credence."""

from __future__ import annotations

from mcp.server.mcpserver import MCPServer

from credence import __version__
from credence.server.mcp.admin_tools import _register_admin_tools
from credence.server.mcp.consensus_tools import _register_consensus_tools
from credence.server.mcp.cost_tools import _register_cost_tools_and_resources
from credence.server.mcp.eval_tools import _register_eval_tools
from credence.server.mcp.feed_tools import _register_feed_management_tools, _register_feed_sync_tools
from credence.server.mcp.governance_tools import _register_governance_tools
from credence.server.mcp.merit_tools import _register_merit_and_analytics_resources, _register_merit_and_analytics_tools
from credence.server.mcp.mesh_tools import _register_mesh_tools
from credence.server.mcp.prompts import _register_prompts
from credence.server.mcp.query_tools import _register_query_tools
from credence.server.mcp.resources import _register_subject_resources, _register_taxonomy_resources

PUBLIC_HTTP_MCP_TOOLS: frozenset[str] = frozenset(
    {
        "credence_browse_audits",
        "credence_check_url",
        "credence_compare_models",
        "credence_evaluate_text",
        "credence_generate_badge",
        "credence_get_audit",
        "credence_get_bounties",
        "credence_get_consensus",
        "credence_get_domain_rankings",
        "credence_get_epistemic_weather",
        "credence_get_health_status",
        "credence_get_leaderboard",
        "credence_get_mesh_network_health",
        "credence_get_mesh_stats",
        "credence_get_node_merit",
        "credence_get_publisher_analytics",
        "credence_get_quota_status",
        "credence_get_revision_history",
        "credence_get_rfc",
        "credence_get_taxonomy_analytics",
        "credence_list_rfcs",
        "credence_verify_and_anchor",
        "credence_verify_attestation",
    }
)


def create_mcp_server(transport_mode: str = "http") -> MCPServer:
    """Instantiate and configure the Credence FastMCP server with least-privilege transport gating."""
    normalized_mode = (transport_mode or "http").strip().lower()
    is_stdio = normalized_mode == "stdio"

    server = MCPServer(
        name="credence",
        instructions="Autonomous Epistemic Evaluation Engine, FastMCP Server, and Trust Network.",
        version=__version__,
    )
    _register_eval_tools(server, transport_mode=normalized_mode, include_privileged=is_stdio)
    _register_query_tools(server, transport_mode=normalized_mode)
    _register_consensus_tools(server)
    _register_merit_and_analytics_tools(server)
    _register_cost_tools_and_resources(server, transport_mode=normalized_mode, include_privileged=is_stdio)
    _register_governance_tools(server, transport_mode=normalized_mode, include_privileged=is_stdio)

    if is_stdio:
        _register_mesh_tools(server, transport_mode=normalized_mode)
        _register_feed_sync_tools(server, transport_mode=normalized_mode)
        _register_feed_management_tools(server, transport_mode=normalized_mode)
        _register_admin_tools(server, transport_mode=normalized_mode)

    _register_taxonomy_resources(server, transport_mode=normalized_mode)
    _register_subject_resources(server)
    _register_merit_and_analytics_resources(server)
    _register_prompts(server)

    if not is_stdio:
        registered = {t.name for t in server._tool_manager.list_tools()}
        disallowed = registered - PUBLIC_HTTP_MCP_TOOLS
        if disallowed:
            raise RuntimeError(f"Disallowed tools registered on non-stdio MCP surface: {sorted(disallowed)}")

    return server
