> [!IMPORTANT]
> **Classification:** 🏛️ **Historical Artifact** (*"That belongs in a museum!"*)
> **Status:** Accepted | **Recorded:** 2026-12-13
> **Purpose:** Records why `credence_verify_and_anchor` requires caller-supplied Ed25519 worker signatures over server-captured snapshots on unauthenticated remote MCP while allowing zero-config local signing in `stdio` mode.

# ADR-0001: Remote MCP `credence_verify_and_anchor` Signature Trust Boundary

On unauthenticated remote MCP endpoints (`/mcp` and `/sse`), the coordinator disables signing `credence_verify_and_anchor` submissions with its own sovereign Ed25519 node key and instead requires callers to supply a valid `worker_pubkey` and `worker_signature` matching a server-captured `Snapshot` (with $G=1.00$ verbatim quote grounding). By contrast, local `stdio` sessions and authenticated operators may sign directly with the local node key against a server-captured `Snapshot` (or `text://inline`).

This split protects the public attestation catalog from spoofing and Sybil poisoning: if an unauthenticated remote client could submit arbitrary claims and have the public coordinator sign them with its sovereign key, any attacker could mint authoritative-looking receipts for fabricated scores or altered text.

## Considered Options

- **Allow unauthenticated remote self-attestation under the coordinator's sovereign key:** Rejected because it turns the public coordinator into a signing oracle for untrusted callers.
- **Remove `credence_verify_and_anchor` from MCP entirely:** Rejected because local `stdio` and authenticated operator workflows legitimately benefit from anchoring in-chat evaluations with zero extra key setup.

## Consequences

- Interactive users connected to the public hosted remote MCP endpoint should use `credence_check_url` and `credence_evaluate_text` rather than `credence_verify_and_anchor`.
- First-time engineers testing `credence_verify_and_anchor` against the public remote server without a worker key receive a rejection by design, which onboarding docs explicitly call out.
