---
title: Release Changelog
description: Version history, release notes, and milestone accomplishments across
  the Credence network.
since_version: v1.0.0
verified_version: v2.32.0
last_verified: 2026-12-20
---

# Release Changelog

All notable changes to the **Credence** network and documentation are documented here following [Semantic Versioning](https://semver.org/).

## [2.35.3] - 2027-01-01

### Changed
- **Semver Normalization & Sandbox-Split Release Tooling (`credence/just/{release,vcs,quality}.just`, `credence-agent/overrides/release-lifecycle.md`)**:
  - Normalized optional leading `v` prefixes (`vX.Y.Z` → `X.Y.Z`) with strict semver validation across `just sync-version`, `just git-tag`, `just tag-push`, and `just release`, corrected the `just/quality.just` next-step hint, and demoted the manual bare-semver warning out of `release-lifecycle.md` into Tier 2 governance tests.
  - Extracted `just tag-push <version>` to push annotated tags in topological order (`credence-docs` → `credence-agent` → `credence`), allowing local QA and tagging to run strictly inside a terminal sandbox while isolating remote tag pushes.
- **PR Staging `--body-file` & Tempfile Hygiene (`credence-agent/scripts/manage_pr.py`, `credence/just/vcs.just`)**:
  - Added optional `--body-file` support to `manage_pr.py` (`create`/`update`) and `just pr-create`/`pr-update`, replaced tracked-repo `.pr_body_tmp.md` writes with `tempfile.NamedTemporaryFile` outside git repos, and updated the stale `FastAPI` description to `Starlette`.

### Fixed
- **Offline Test Tier Security Scrubbing & Heuristic Version Alignment (`credence/tests/conftest.py`, `credence/tests/unit/test_conftest_isolation.py`, `credence/tests/integration/test_zero_key_ux.py`)**:
  - Extended `_AMBIENT_SECURITY_VARS` and `CREDENCE_TRUSTED_WORKER_PUBKEYS` scrubbing in `tests/conftest.py` to all non-`e2e` test tiers (`unit` and offline `integration`), and updated `tests/integration/test_zero_key_ux.py` with `pytestmark = pytest.mark.integration` and canonical `HEURISTIC_ENGINE_VERSION` assertions.

## [2.35.2] - 2027-01-01

### Security
- **Trust-Anchored Mempool Quorum & Anti-Pre-Stuffing Defense (`P0-S2-1`, `credence/config.py`, `credence/models.py`, `credence/server/api/{queue,queue_guards,queue_trust,queue_persistence,worker_telemetry}.py`, `credence/server/mcp/eval_tools.py`)**:
  - Added `CREDENCE_TRUSTED_WORKER_PUBKEYS` configuration and cohesive `queue_trust.py` companion module resolving sovereign trust anchors (verified operator submission, `CREDENCE_TRUSTED_WORKER_PUBKEYS`, node Ed25519 identity, Genesis key, or graduated veteran volunteers with `consensus_evaluations_count >= 5`, `quality_score >= 0.75`, concordant mean deviation `<= 15.0`, and zero slashes/grounding rejections).
  - Gated mempool consensus finalization so jobs finalize only when both model-family quorum and at least one trust-anchored participant are present; unanchored 3-key Sybil rounds remain `pending` (`is_consensus_ready=False`, `awaiting_trust_anchor=True`, zero materialized `Audit` rows, zero telemetry/graduation credit) and `credence_check_url` requires `verdict.get("trust_anchored") is True`.
  - Isolated authoritative consensus computation strictly to trust-anchored participants (`"trust_anchored": True`), added `MEMPOOL_UNANCHORED_PROVISIONAL_METHOD` (`worker_unanchored_provisional`) to `NON_AUTHORITATIVE_AUDIT_METHODS` for unanchored newcomer materialization, and immediately slashed unanchored severe outliers (`deviation >= 40.0`) so pre-stuffed Sybils can neither outvote trusted anchors nor leak smears to `/api/reports` or graduate.
  - Added anti-lockout claim/submit rescue allowing trust-anchored workers to claim awaiting-anchor jobs even after unanchored workers fill quorum or claim their model family, capped unanchored staged/leased slots per job at `compute_effective_quorum(job)`, and enforced a per-IP sliding-window claim rate limit (`PUBLIC_CLAIM_LIMIT_PER_MIN = 60`) for unanchored callers.
- **Bounded `credence_verify_and_anchor` Violations & Rate Limit (`P1`, `credence/server/mcp/{anchor_service,eval_tools}.py`)**:
  - Enforced `MAX_ANCHOR_VIOLATIONS = 100` (returning `status="rejected"` on oversized lists) and a `20/min` per-IP sliding-window rate limit (`PUBLIC_ANCHOR_LIMIT_PER_MIN = 20`, returning `status="rate_limited"`) for unauthenticated remote HTTP callers.

### Tests
- Added end-to-end ASGI/MCP regression tests covering the 3-key Sybil quorum attack, pre-stuffing smear + lockout rescue + Sybil slashing, zero Sybil graduation loop, honest volunteer graduation, per-IP claim rate limiting, and `credence_verify_and_anchor` violation/rate caps; scrubbed `CREDENCE_TRUSTED_WORKER_PUBKEYS` and reset claim/anchor limiters in `tests/conftest.py`; aligned existing mempool consensus tests to provide trusted anchors.

## [2.35.1] - 2027-01-01

### Fixed
- **Hermetic Static Web Catalog Test Isolation & Cron OIDC Env Scrubbing (`credence/germinate.py`, `credence/tests/conftest.py`, `credence/tests/unit/test_conftest_isolation.py`)**:
  - Extracted `DEFAULT_WEB_REPORT_DIR` in `credence/germinate.py` and added an `autouse` fixture in `tests/conftest.py` redirecting `export_catalog_to_disk(output_dir=None)` into an isolated temporary directory so parallel test runs and multi-agent swarms can never dirty tracked `web/credence.report/reports.json` or `web/credence.nexus/genesis_attestations.json`.
  - Added `CREDENCE_CRON_AUDIENCE` and `CREDENCE_CRON_SERVICE_ACCOUNT_EMAIL` to `_AMBIENT_SECURITY_VARS` in `tests/conftest.py`, verified by `tests/unit/test_conftest_isolation.py`.

### Changed
- **Cloud Run Ops Skill Alignment (`credence-agent/skills/cloudrun-ops/SKILL.md`)**:
  - Removed stale `145ms -> 413.8 audits/min` synthetic capacity velocity guidance contradicted by `v2.35.0` `P1-2`, aligned hermetic ASGI testing notes with zero-internal-mocking, fixed duplicate section numbering, and documented Cloudflare multi-env `wrangler versions secret put --env=""`, Cloud Run Gen2 pipe-delimited `CREDENCE_CRON_AUDIENCE`, and live probe pacing.

## [2.35.0] - 2026-12-31

### Security
- **Operator-Gated Mesh Ingestion & Quorum Enforcement (`P0-NEW-1`, `credence/server/api/mesh.py`, `credence/models.py`, `credence/cli/commands/mesh.py`, `credence/server/mcp/mesh_tools.py`)**:
  - Gated `POST /api/mesh/submit`, `/api/mesh/submit-attestation`, and `/api/mesh/submit-batch` behind `_check_admin_auth(request)` (returning `401` with guidance to use `/api/queue/claim` -> `/api/queue/submit` for volunteer nodes), enforced `validate_violation_safety`, score/classification consistency, `audited_at` skew bounds (`+5 min` / `-365 d`), canonical `evaluation_method` allowlisting, and `MAX_MESH_BATCH_SIZE = 50` without headerless `_MockRequest`.
  - Added `MESH_UNVERIFIED_CONTRIBUTOR_METHOD` to `NON_AUTHORITATIVE_AUDIT_METHODS`, updated CLI/MCP mesh tools to forward `CREDENCE_ADMIN_API_KEY`, and removed the hardcoded `"inmaricopa"` default feed fallback from `cli/commands/mesh.py`.
- **Fail-Closed Cloud Scheduler OIDC Auth on `/cron/boredom` (`P0-NEW-2`, `credence/server/middleware/security.py`, `credence/server/app.py`, `credence/server/api/system.py`)**:
  - Added `verify_google_oidc_jwt` (RS256 against Google JWKS with TTL cache, cooldown guard, `iss`/`email_verified`/`email`/`exp`/`iat` checks, and multi-audience `[,|\s]+` allowlist) and `_check_cron_or_admin_auth(request)`.
  - Restricted `/cron/boredom` to `POST`/`OPTIONS` only and enforced fail-closed auth at handler entry.
- **REST Route & Database Hardening (`P1-3`, `credence/server/app.py`, `credence/server/api/{database,feeds,audits,domains}.py`)**:
  - Gated `/api/db/export-pack` behind `_check_admin_auth(request)` and `POST`/`OPTIONS` only; enforced `.resolve().is_relative_to(CREDENCE_BACKUP_DIR.resolve())` containment on `/api/db/restore` (`400` on traversal).
  - Removed `GET` from state-mutating routes (`/api/cost/budget`, `/api/audit`, `/api/germinate`, `/api/roots/expand`, `/api/boredom/cycle`, `/api/feeds/sentinel`), guarded malformed `int()`/`CostProfile(...)` query params to return `400`, made `GET /api/domain/reputation/{domain}` strictly read-only, and gated `POST /api/domain/appeal/{domain}` behind operator auth with real `AuditJob` enqueuing.
- **Fail-Closed Publisher SVG Badges (`P0-NEW-3`, `credence/server/api/analytics.py`)**:
  - Normalized domain lookups via exact publisher SQLite analytics and failed closed to a grey `UNAUDITED` SVG badge whenever zero public audits exist, eliminating the legacy `85% CLEAN` fallback on unaudited and low-DCI domains.
- **Admin Cockpit Extraction & Docs Defense-in-Depth (`P1-1`, `P1-6`, `credence/web/admin.credence.run/index.html`, `credence/web/assets/pages/admin-init.js`, `credence-docs/modules/{formatters,doc-loader}.js`)**:
  - Extracted inline script from `admin.credence.run/index.html` into zero-`innerHTML` `web/assets/pages/admin-init.js` (484 LOC), removed hardcoded `InMaricopa.com` and stale `Gemini 3.7` labels, wired dynamic daemon/node/cache telemetry, enforced `if (!res.ok)` error handling, and switched export-pack to `POST`.
  - Wrapped restored inline HTML tags with `sanitizeHtml(...)` in `credence-docs/modules/formatters.js` and applied `CSS.escape(...)` to anchor selectors in `credence-docs/modules/doc-loader.js`.

### Performance
- **Bounded Production SQL Queries & Non-Blocking Viewer Hydration (`P0-NEW-4`, `credence/models.py`, `credence/db.py`, `credence/server/api/audits.py`, `credence/mesh/{merit,topology,stats}.py`, `credence/web/assets/pages/{viewer-catalog,viewer-init}.js`)**:
  - Added `index=True` and idempotent `CREATE INDEX IF NOT EXISTS` in `init_db()` for `feeditem(discovered_at)`, `feeditem(processing_status)`, and `audit(evaluation_method)`.
  - Replaced unbounded full-table ORM scans with SQL `ROW_NUMBER()` deduplicated `LIMIT`, `COUNT(*)`, `CASE`, and `GROUP BY` aggregations across `audits.py`, `merit.py`, `topology.py`, and `stats.py`.
  - Updated `viewer.html` to hydrate immediately from `./reports.json` while refreshing `/api/reports?limit=50` asynchronously under a 2.5 s `AbortController` timeout.

### Fixed
- **Honest Telemetry & Working Autonomous Feed Eviction (`P1-2`, `P1-4`, `credence/subjects/weather.py`, `credence/server/api/system.py`, `credence/mesh/merit.py`, `credence/feeds/sifter.py`)**:
  - Removed fabricated `"Science & Health"` (`weather_score - 5.0`) weather rows, hardcoded `145.0 ms` / `413.8 evals/min` stats, hardcoded `connected_peers_count` floors, and synthetic `00..00` leaderboard fallbacks.
  - Hydrated real `AuditReport` inputs inside `feeds/sifter.py:run_sifting_cycle` so feeds scoring below $F_j = 0.40$ actually evict to quarantine.
- **Follow-Up N3 Edge Origin Secret & Cron OIDC Infra Wiring (`P1-5`, `credence/terraform/{secret_manager,cloud_run}.tf`, `credence/.github/workflows/{deploy-backend,deploy-dev}.yml`)**:
  - Declared `credence-edge-origin-secret` in Terraform with `secretAccessor` IAM and wired conditional Cloud Run mounting plus pipe-delimited `CREDENCE_CRON_AUDIENCE` and `CREDENCE_CRON_SERVICE_ACCOUNT_EMAIL` in Dev and Prod workflows.

## [2.33.1] - 2026-12-20

### Fixed
- **CLI Stdin Piping for `credence evaluate` (`credence/cli/dispatch.py`, `tests/unit/cli/test_cli_evaluate_stdin.py`)**:
  - Wired `credence evaluate` to read piped text from `sys.stdin` whenever the positional `text` argument is omitted or `-` is passed, and exit cleanly with code `2` and an actionable message on empty/TTY stdin instead of raising `AttributeError`.
  - Added 4 hermetic unit tests in `tests/unit/cli/test_cli_evaluate_stdin.py`.

### Changed
- **PR Brief & Release Lifecycle Overlays (`credence-agent/overrides/`, synced to `credence/.agents/overrides/`)**:
  - Updated `overrides/pr-brief.md` to require an explicit bulleted list of every Newly Added and Refreshed doc/blog linked directly to its rendered Dev URL (`https://dev.credence.run/blog/<slug>` and `https://dev.credence.run/docs/<path>`) in both PR descriptions and `walkthrough.md`, and updated the QA checklist gate range to `Gates 1–18`.
  - Updated `overrides/release-lifecycle.md` with exact Dev rendered blog/doc URL conventions and a `validate-pr` reminder that conventional PR titles must be passed upfront (or followed by a `synchronize` push after `gh pr edit`).

## [2.33.0] - 2026-12-20

### Added
- **New Research Essays & Open-Weights Benchmarking Cookbook (`credence-docs`)**:
  - Published [`blog/the-grounding-paradox-open-weights-on-real-news.md`](https://blog.credence.run/the-grounding-paradox-open-weights-on-real-news) (*The Grounding Paradox: Why 100% Verbatim Citations Don't Stop a 70B Model from Flunking ProPublica*), unpacking the `v2.32.0` dual-track Colab GPU benchmark results across 6 quantized Ollama models (`8B`–`70.6B`) and the `ollama/deepseek-r1:14b` reasoning breakthrough.
  - Published [`blog/auditing-our-own-receipts.md`](https://blog.credence.run/auditing-our-own-receipts) (*Auditing Our Own Receipts: How Cold-Start Adversarial Verification Caught What 560 Unit Tests Missed*), documenting the `v2.32.0` retraction, AST write-sink guard, cross-vendor routing fix, and mutation-tested entropy parity regexes.
  - Published [`docs/cookbooks/colab-gpu-open-weights-benchmarking.md`](https://docs.credence.run/docs/cookbooks/colab-gpu-open-weights-benchmarking) (*Cookbook: Zero-API-Spend Open-Weights Benchmarking on Google Colab GPUs*), a reproducible 12-cell Ollama + `colab-mcp` runbook for Track A and Track B sweeps with mandatory `runtime.unassign()` teardown.
  - Registered all three publications in `credence-docs/app.js` and hardened all four new/refreshed docs through a multi-pass `fresh-reader` top-down cascade (`senior-engineer` + `junior-engineer` + live code accuracy verification).

### Fixed
- **Null-Safe LLM Violation Parsing (`credence/pipeline/subagents.py`, `credence/tests/unit/pipeline/test_subagents.py`)**:
  - Extracted defensive JSON extraction and field-coercion helpers (`_extract_json_dict`, `_coerce_violation_finding`) across `parse_cluster_response`, `parse_specialist_response`, and `parse_satire_response` (keeping `subagents.py` at 472 LOC `< 500`) so JSON `null` citations (`"quote_or_element": null`, observed live on `ollama/gemma3:27b` during Track B `track_b_01`), null `reasoning`/`summary`/`confidence`, or non-dict list entries degrade cleanly into `is_grounded=False` rejections instead of crashing the 14-cluster article pass into offline heuristic fallback.
  - Added 7 hermetic unit tests in `tests/unit/pipeline/test_subagents.py`.

### Changed
- **Operational Skills & Sovereign Air-Gap Documentation (`credence-agent`, `credence-docs`)**:
  - Updated `credence-agent/skills/invariant-audit/SKILL.md` (documenting Shift-Left Gates 17 & 18) and `credence-agent/skills/epistemic-benchmark/SKILL.md` (adding the Dual-Track Open-Weights Colab/Ollama Protocol and `resolve_compatible_model_id` guard).
  - Updated `credence-docs/docs/roadmap.md` (retiring remaining `gemini-3.8-flash` / `~3.8s` references and adding Horizon 2 Item `#12` for Open-Weights Reasoning Volunteer Worker Calibration) and refreshed `credence-docs/docs/portability/local-llm-airgap.md` around empirically calibrated `ollama/deepseek-r1:14b`, `OLLAMA_BASE_URL` / `OLLAMA_MODEL`, `systemd` + macOS + offline `.tgz`/wheelhouse procedures, and honest `2/6` control-review guidance.

## [2.32.0] - 2026-12-20

### Added
- **Live Colab GPU Open-Weights Volunteer-Worker Benchmark (`data/benchmarks/tournament_v2_32_open_weights.json`, `credence`)**:
  - Executed a live dual-track open-weights benchmark via Ollama `0.40.25` across `NVIDIA L4` (`23,034 MiB`) and `NVIDIA A100-SXM4-40GB` (`40,960 MiB`) GPUs (`$0.00` external API spend) covering 6 quantized models (`ollama/llama3.1:8b`, `ollama/gemma3:12b`, `ollama/qwen2.5:14b`, `ollama/deepseek-r1:14b`, `ollama/gemma3:27b`, and `ollama/llama3.3:70b-instruct-q3_K_M`).
  - Evaluated both **Track A** (`calibration_corpus_v1.json`, `N=104` synthetic LLM-labeled corpus at `batch_size=1` `single_article_ms` + 24-article `batch_size=4` probe) and **Track B** (real archived DOM replay cohort `N=12`: `6` `inmaricopa.com` + `6` investigative controls across `themarkup.org`, `www.npr.org`, and `www.propublica.org`, 180 full multi-agent calls per model), establishing that reasoning-distilled `ollama/deepseek-r1:14b` achieves the highest open-weights `RuleMicroF1` (`0.3784`) and strongest real-DOM separation (`InMaricopaMean=57.72` vs. `ControlsMean=34.23`, `FP>LOW=2/6`, Spearman $\rho=0.5552$), whereas non-reasoning open-weights models (`llama3.1:8b`, `gemma3:12b`, `gemma3:27b`, `llama3.3:70b`) collapse to `6/6` control false positives.
- **Evidence Integrity Shift-Left Gates (`credence/tests/governance/test_docs_integrity.py`)**:
  - Added static AST/path governance gate asserting zero test files under `credence/tests/` write into `data/benchmarks/`.
  - Added `entropy.py` ↔ `credence-docs/docs/invariants.md` formula-constant parity gate verifying `ASTROTURF_ENTROPY_THRESHOLD`, `_MATTR_MIN_TOKENS`, `_MATTR_SCALE_FACTOR`, `mattr_window`, and `default_below_min_tokens` stay synchronized.

### Fixed
- **Live Profile Model Routing, Fail-Closed Spend Cap & `agy models` Catalog Gate (`P1-15`, `P1-16`, `P1-17`, `P2-1`, `credence`)**:
  - Extended `get_llm_provider(provider_override, model_id)` in `credence/pipeline/adapters.py` (with cross-vendor isolation via `resolve_compatible_model_id` in `adapters_thinking.py`) and wired `evaluate_snapshot` + `evaluator_routing.py` so `COST_PROFILES` (`primary_model`, `triage_model`, `escalation_model`) execute live for Gemini/Antigravity/Vertex while preserving vendor defaults for Anthropic, OpenAI, Ollama, and DeepSeek.
  - Hardened `compute_call_cost_usd` in `credence/pipeline/cross_model_scoring.py` to fail closed on unpriced models when dispatching to billable API venues (`allow_unpriced=False`).
  - Updated `credence/pipeline/model_registry.py` (`gemini-helium` registered; `"antigravity-harness"` removed from rotated-off `gemini-3.8-flash`, `gemini-4-argon`, `gpt-oss-120b`), extended `credence models check --live` to inspect `agy models` alongside the Gemini REST API, aligned `COST_PROFILES` (`FREE`/`ECONOMY`/`BALANCED`) and worker CLI default onto `google/gemini-4-hydrogen`, and expanded `credence check --profile` and `credence evaluate --profile` to accept all 5 profiles (`offline`, `free`, `economy`, `balanced`, `ultra`).

### Changed
- **Benchmark Provenance Integrity, Case-Study Reconciliation & Docs Parity (`P0-7`, `P1-11`–`P1-14`, `P1-18`, `P1-19`, `credence`, `credence-docs`, `credence-agent`)**:
  - Relabeled `data/benchmarks/model_garden_tournament_results.json` (`"run_mode": "illustrative_projection"` with explicit `projection_notice`) and refactored `test_cross_model_benchmark.py` and `test_thinking_token_benchmark.py` as deterministic unit-test projections isolated strictly to `tmp_path`.
  - Annotated `data/benchmarks/tournament_v2_26_results.json` with `corpus_label`, `latency_methodology_note`, and per-model `latency_metric` (`amortized_batch_ms` vs. `single_article_ms`) without mutating any measured metrics.
  - Rewrote `blog/the-pareto-frontier-of-truth.md`, `docs/protocols/cross-model-pareto-benchmark.md`, and `blog/case-study-the-heuristic-ceiling.md` to retract `v2.19.0` projection claims and lead with authentic `v2.26.0` Antigravity + `v2.32.0` Colab GPU open-weights measurements.
  - Reconciled `blog/conflict-of-pun-terest.md` and `modules/case-study.js` programmatically against `web/credence.report/reports.json` (`50` signed `inmaricopa.com` reports, `80.1` catalog DCI, `84.0%` named bylines / `16.0%` generic staff, real `content_sha256` digests, zero-ellipsis verbatim quotes, and real Ed25519 `signable_payload` + `node_signature` receipts).
  - Synced `docs/quickstart-worker.md`, `credence/README.md`, and `credence-agent/skills/epistemic-benchmark/SKILL.md` onto `google/gemini-4-hydrogen` and `v2.32.0` open-weights guidance; aligned `docs/invariants.md` and 4 entropy docs with exact `entropy.py` constants; and qualified all remaining `92.3%` references across `credence-docs/` as theoretical ceilings.

## [2.31.1] - 2026-12-19

### Changed
- **Wave 2 Plan D `/learn` Ops, Secret Preflight & Web Guardrails (`credence`, `credence-agent`)**:
  - Expanded `credence-agent/skills/cloudrun-ops/SKILL.md` with a 3-part GCP Secret Manager readiness preflight and interactive `$SHELL` detection.
  - Updated `credence-agent/overrides/architecture-review.md` (synced to `credence/.agents/overrides/architecture-review.md`) and `credence-agent/skills/invariant-audit/SKILL.md` to codify inline HTML `<script>` coverage in the 1,000-LOC safety rail and `web/assets/pages/dom-safety.js`.

## [2.31.0] - 2026-12-19

### Security
- **Zero-Mock Web Surfaces, DOM XSS Defense & Inline-Script Anti-God-File Rail (`P0-8`, `P1-9`, `P1-10`, `credence`)**:
  - Purged all fabricated web datasets across `credence.report/{index,viewer,history}.html`, `credence.nexus/index.html`, and `credence.foundation/index.html`; added `web/assets/pages/dom-safety.js`, neutralized 32+ `innerHTML` XSS sinks, extracted 6,238+ lines of inline scripts into 28 zero-npm ES modules under `web/assets/pages/`, and extended `test_1000_loc_anti_god_file_safety_rail` to cover inline `<script>` tags.
- **Cloudflare Edge Origin-Secret & Dual-Ingress Client-IP Attribution (`Follow-Up N3`, `credence`)**:
  - Hardened `web/_worker.js` and `credence/server/middleware/rate_limit.py` with constant-time `X-Credence-Edge-Auth` verification (`CREDENCE_EDGE_ORIGIN_SECRET`) and explicit `TRUSTED_PROXY_HOPS=1` pinning in deploy workflows.

### Fixed
- **Measured-or-Null Backend Telemetry & AST Literal Gate (`P0-8`, `credence`)**: Replaced hardcoded telemetry literals in `system.py`, `topology.py`, and `stats.py` with measured-or-null DB/crypto helpers backed by `tests/governance/test_production_telemetry_boundary.py`.
- **Hosted One-Line Installer GitHub Source (`P1-20`, `credence`)**: Updated `web/credence.run/install.sh` to install from `git+https://github.com/artibyrd/credence` with `git` availability checks.

## [2.30.1] - 2026-12-19

### Changed
- **Wave 1 Plan C `/learn` Governance & Crypto Testing Hygiene (`credence`, `credence-agent`)**:
  - Added `test_zero_hardcoded_absolute_tool_paths_in_tests` in `tests/governance/test_architecture_governance.py`, synced `invariant-audit` and `architecture-review` overlays with fail-closed `<credence-badge>` and WebCrypto Playwright contracts.

## [2.30.0] - 2026-12-19

### Security
- **RFC 8785 JCS Parity, Deep `verifyAuditReport`, Root Key Unification & CLI `credence verify` (`P0-10`, `P1-7`, `P1-8`, `credence`, `credence-docs`)**:
  - Aligned `credence/identity.py::canonical_json_bytes` and `web/assets/workstation-crypto.js::canonicalizeJson` on RFC 8785 ES6 formatting with Python-vs-Node parity tests, unified `root.pub` (`9580dc91...`), and fixed `credence verify` CLI dispatch and exit codes.
- **Pack & Germination Signature Enforcement & Resealed Static Catalogs (`P1-6`, `P1-7`, `credence`)**:
  - Enforced per-item and bundle Ed25519 signature verification across `packs.py` and `germinate.py` and resealed all 3 static catalogs (`reports.json` 74 items, `web/credence.nexus/genesis_attestations.json` 76 items, `credence/seeds/genesis_attestations.json` 55 items).
- **Fail-Closed WebCrypto UI, `<credence-badge>` Hardening & Headless Playwright Behavioral Gates (`P0-6`, `credence`, `credence-docs`)**:
  - Wired fail-closed `verifyAuditReport` across `viewer.html`, `index.html`, and `<credence-badge>` (`UNVERIFIED` default, cross-URL replay guard `OTHER_URL`) backed by `tests/governance/test_web_crypto_playwright.py`.

## [2.29.1] - 2026-12-16

### Changed
- **Wave 1 Plan B `/learn` Governance & Ops Hygiene (`credence`, `credence-agent`)**:
  - Tightened `test_all_audit_queries_enforce_public_audit_clause` to cover `.join(Audit)` / `.outerjoin(Audit)` and updated `mesh-cluster` and `cloudrun-ops` skills.

## [2.29.0] - 2026-12-16

### Security
- **Mempool Public Quorum Floor, Pre-Consensus Staging, Server-Side Score Verification & Proxy-Safe Rate Limits (`P0-3`, `credence`)**:
  - Enforced `>= 3` workers across `>= 2` distinct model families, staged pre-consensus submissions on `AuditJob.staged_submissions_json`, added `validate_score_and_classification_consistency`, and mounted `HttpRateLimitMiddleware` with rightmost untrusted proxy hop extraction.
- **Galileo Verified Authority Maturity Gate & `seen_domains_json` Deduplication (`P0-4`, `credence`)**:
  - Added Empirical Bayes maturity ramp (`EXPERTISE_MATURITY_EVALS = 20`), earned Galileo authority gates (`evaluations_count >= 25`, `unique_domains_count >= 5`, `days_active >= 14`), and deduplicated FQDN tracking in `DomainMetric.seen_domains_json`.
- **Remote Anchor Isolation, Pre-Quorum Prompt Isolation & Model-Slug Binding (`P1-2`, `P1-3`, `P1-5`, `ADR-0001`, `credence`)**:
  - Isolated remote anchors under `public_audit_clause()`, wrapped worker-authored MCP fields in `<untrusted_source_text>`, and enforced lease-to-submit model binding + `credence worker --no-fetch` (`P2-2`).

## [2.28.1] - 2026-12-16

### Fixed
- **Hermetic Unit Test Settings-Singleton & Provider Isolation (`credence`)**: Extended `auto_hermetic_unit_env` in `tests/conftest.py` to scrub all ambient LLM provider env vars and pre-loaded `settings` attributes during `@pytest.mark.unit` runs.

## [2.28.0] - 2026-12-15

### Security
- **Transport-Agnostic Auth Seam, Strict `security.py` & Cloudflare Access JWKS (`P0-5`, `P0-9`, `credence`)**:
  - Deleted hardcoded dev admin key fallbacks, defaulted `Settings.ENV = "production"`, implemented RS256 JWKS verification for `Cf-Access-Jwt-Assertion`, and unified action-level `require_operator`.
- **Least-Privilege HTTP/SSE vs. `stdio` MCP Tool Surfaces, Paid-LLM Gating & CORS (`P0-1`, `P1-1`, `credence`)**:
  - Split `create_mcp_server(transport_mode=...)` to expose only the 23-tool `PUBLIC_HTTP_MCP_TOOLS` allowlist over HTTP/SSE, restricted anonymous HTTP `credence_check_url` to cache-or-enqueue, and hardened CORS policy.
- **Egress SSRF Prevention & Fail-Closed DNS-Rebinding Pinning (`P0-2`, `P1-4`, `credence`)**:
  - Hardened `credence/ingestion/security.py` and `snapshot.py` with single-lookup DNS pinning (`_PinnedIPAsyncTransport`), non-global IPv4/IPv6 blocking, and safe async client enforcement across mesh discovery and MCP tools.

### Fixed
- **Dynamic `DB_PATH` → `DATABASE_URL` Sync (`P1-21`, `credence`)**: Added `Settings` model validator and `_DefaultAwareDotEnvSource` so overriding `DB_PATH` dynamically derives `DATABASE_URL`.

## [2.27.3] - 2026-12-13

### Changed
- **External Onboarding Documentation `fresh-reader` Audit, Lexicon Modernization & ADR-0001 (`credence`, `credence-docs`, `credence-agent`)**:
  - Completed Pass 2 cold-start audit across all 6 onboarding docs, modernized `terminology-and-ontology-lexicon.md` and `domain-modeling.md`, and added `docs/adr/0001-remote-mcp-verify-and-anchor-signature-boundary.md`.

## [2.27.2] - 2026-12-13

### Changed
- **Upstream-Aware `/learn` Routing & Split Patch Delivery (`credence-agent`, `credence`, `credence-docs`)**:
  - Codified Gate 0 portability routing, Overlay Promotion & Pruning, and Split `/learn` Delivery across governance overlays and docs.

## [2.27.1] - 2026-12-12

### Changed
- **Plan 8 `/learn` Retrospective Skill & Overlay Updates (`credence-agent`, `credence`)**:
  - Codified emitted $G=1.00$ filtering, Body-vs-DOM calibration boundaries, two-stage `credence replay` regression gates, and canonical production probe paths.

## [2.27.0] - 2026-12-12

### Added
- **Reusable Domain-Agnostic Longitudinal Replay Engine & CLI (`credence`, `credence-agent`)**:
  - Added `credence replay` (`credence/pipeline/replay.py`, `replay_io.py`, `replay_report.py`, `just replay`) with synthetic-record filtering, SHA-256 + canonical URL archived snapshot lookup, Spearman rank correlation, and Plan 4 `MATTR` entropy verification.

### Fixed
- **Strict Emitted $G = 1.00$ Grounding, Calibration Remediation & Public Catalog Hygiene (`credence`, `credence-docs`)**:
  - Filtered `AuditReport.violations` to emit strictly grounded (`is_grounded=True`) findings, added fallback byline extraction and full-DOM accountability link detection, purged synthetic test leaks from `reports.json` (`85 -> 74`) and `genesis_attestations.json` (`1,862 -> 76`), and added the `v2.19 -> v2.27.0` replay addendum to `conflict-of-pun-terest.md`.

## [2.26.3] - 2026-12-12

### Fixed
- **Hermetic Unit Test API-Key Isolation (`credence`)**: Added `auto_hermetic_unit_env` in `tests/conftest.py` and regression gate `test_hermetic_unit_env_scrubs_ambient_llm_keys`.

## [2.26.2] - 2026-12-12

### Changed
- **Synthetic Fixture Nomenclature, 1,000-LOC Rail Naming & Tier 0 Demotion (`credence`, `credence-agent`, `credence-docs`)**:
  - Renamed `"Golden 12"` to `"synthetic fixture benchmark suite"`, renamed `test_500_loc_ceiling_invariant` to `test_1000_loc_anti_god_file_safety_rail`, demoted `inv-dual-env-least-privilege-cicd` from Tier 0, and replaced hardcoded benchmark User-Agent with dynamic `__version__`.

## [2.26.1] - 2026-12-11

### Added
- **Local-First Antigravity Benchmark Policy & Protected-`main` Release Tag Gate (`credence`, `credence-agent`)**:
  - Added `just benchmark-tournament`, modularized `credence/pipeline/cross_model_scoring.py`, and enforced tag-only releases on branch-protected `main`.

## [2.26.0] - 2026-11-28

### Added
- **Local Antigravity CLI Provider & Live 9-Model Benchmark (`credence`, `credence-docs`, `credence-agent`)**:
  - Added `AntigravityCLIProvider` (`adapters_antigravity.py`) as the default `$0.00` `--venue auto` harness, refactored `cross_model_benchmark.py` with `SpendCapExceededError`, and recorded the live 9-model Antigravity sweep in `data/benchmarks/tournament_v2_26_results.json`.

## [2.25.1] - 2026-11-28

### Added
- **Action-Owned Mk1 Eyeball PR Gate & Alphabetical Ordering Gate (`credence`, `credence-docs`, `credence-agent`)**:
  - Added `.github/workflows/mk1-eyeball-gate.yml`, enabled Ruff `RUF022` + `test_constant_string_sets_alphabetically_sorted`, and fixed untracked-file detection in `just commit`.

## [2.25.0] - 2026-11-28

### Added
- **Canonical Length-Invariant Topic Entropy Engine (`credence`, `credence-docs`, `credence-agent`)**:
  - Added `credence/pipeline/entropy.py` (`ASTROTURF_ENTROPY_THRESHOLD = 0.30`, $\text{MATTR}_{W=50}$ scaled $1.1\times$) and consolidated 4 callers (`feeds/health.py`, `subjects/weather.py`, `subjects/analytics.py`, `pipeline/heuristics/benchmark.py`).

## [2.24.1] - 2026-11-26

### Changed
- **PR-Before-Mk1-Eyeball Governance Alignment & `.venv` Preflight Resilience (`credence`, `credence-agent`, `credence-docs`)**:
  - Aligned `inv-mk1-eyeball` and `inv-commit-before-deploy` for feature-branch PR staging prior to human sign-off, and hardened `quality.just` / `release.just` / `preflight.just` against relocated virtualenv shebangs.

## [2.24.0] - 2026-11-26

### Added
- **Galileo Rule Attack Vector Mitigation & Rolling-Window Expertise Hardening (`credence`, `credence-docs`)**:
  - Added rolling-window concordance, divergence acceleration dampening, automated `slash_domain_expertise()`, and Vector 15 cartel tests; delegated mempool consensus directly to `BayesianConsensusAggregator.compute_consensus`.

## [2.23.1] - 2026-11-23

### Added
- **Deterministic Version-Bump & PR-Title Parity Gate (`credence`, `credence-agent`)**:
  - Added `credence/scripts/validate_pr.py` (wired into GitHub Actions `ci.yml` `validate-pr-conventions`) and `validate_triad_version_parity` in `credence-agent/scripts/manage_pr.py` to hard-fail on every PR branch whenever `branch_version <= main_version`, `[vX.Y.Z]` PR titles diverge from manifest versions, or triad manifests drift across repos.
  - Added unit tests in `credence/tests/governance/test_validate_pr.py` covering all branch types (`feat/*`, `fix/*`, `docs/*`, `ci/*`, `hotfix/*`, `release/*`), title mismatches, and triad drift.
- **Documentation Prose Readability Guardrail (`credence-agent`, `credence`)**:
  - Recorded the plain-English readability standard in `credence-agent/overrides/knowledge-governance.md` (and synced `credence/.agents/overrides/knowledge-governance.md`), discouraging walls of comma-separated inline code snippets in prose and table cells.

### Fixed
- **Hermetic `test_cli_germinate` Fixture Isolation (`credence`)**: Added optional `output_dir` support to `cli_germinate` and redirected `tests/unit/cli/test_cli.py::test_cli_germinate` to `tmp_path` so running unit tests never mutates tracked `web/credence.report/reports.json` or `web/credence.nexus/genesis_attestations.json`.
- **Silent `credence-docs` CI Checkout Failure (`credence`)**: Replaced the failing `actions/checkout@v4` `path: ../credence-docs` step (previously swallowed by `continue-on-error: true`) in `ci.yml` and `release.yml` with a deterministic sibling `git clone` step, and aligned `manage_pr.py` PR staging order to push `credence-docs` before `credence`.

## [2.23.0] - 2026-11-23

### Added
- **Gemini 4 & 3.8 `thinkingLevel` Adapter Contract & Model Lifecycle Gate (`credence`)**:
  - Added canonical `credence/pipeline/model_registry.py` centralizing active, deprecated, and retired model metadata, `supported_surfaces`, `thinking_mode` (`level` vs. `budget`), pricing, and sunset dates.
  - Added `compute_thinking_config`, `compute_thinking_level_from_budget`, and `compute_thinking_budget_from_level` in `credence/pipeline/adapters.py` enforcing strict mutual exclusion between `thinkingLevel` (Gemini 4 / 3.8) and `thinkingBudget` (legacy 2.5 / 3.7).
  - Added `credence models check` (`--live` optional) and `just check-models`, plus offline Tier 2 gate `test_model_catalog_freshness_and_sunset_dates` inside `just check`.
- **Self-Contained Skill Overlays & Featured Documentation (`credence-agent`, `credence-docs`)**:
  - Authored 6 self-contained, harness-agnostic overlays in `credence-agent/overrides/` (`architecture-review.md`, `bootstrap-approvals.md`, `domain-modeling.md`, `knowledge-governance.md`, `pr-brief.md`, `release-lifecycle.md`) synced into `credence/.agents/overrides/` via `just sync-overlays` with Tier 2 checksum parity.
  - Published featured guide `docs/agentic/08-antigravity-customizations-and-skill-overlays.md` (*"Optimized for Antigravity, compatible with other harnesses"*) and dark-theme Vector SVG `antigravity-customizations-overlay-architecture.svg` (SHA-256 parity synced to `credence/web/assets/illustrations/`).
- **Platform-Agnostic Hygiene Gates (`credence`, `credence-agent`, `credence-docs`)**:
  - Added `.gemini/` and `.cursor/` ignore entries across all three repositories and Tier 2 gates (`test_zero_tracked_vendor_ide_dotfolders`, `test_zero_machine_local_paths_in_governance_files`).

### Changed
- **Antigravity-Aligned `COST_PROFILES` & Derived Pricing (`credence`)**: Aligned all 4 active cost profiles (`FREE`/`ECONOMY`: `gemini-3.8-flash`; `BALANCED`: `gemini-3.8-flash` + `gemini-4-neon`; `ULTRA`: `gemini-4-neon` + `gemini-4-carbon` + `gemini-4-hydrogen`), derived `MODEL_PRICING_PER_MILLION` directly from `model_registry.py`, and retired legacy `gemini-2.0-flash-lite`, `gemini-2.5-flash-lite`, `gemini-3.7-flash`, and `gemini-1.5-pro` from active defaults ahead of the Dec 1, 2026 cutover.
- **Native Antigravity Plugin Layout & Governance Modernization (`credence-agent`, `credence`)**:
  - Consolidated 6 retained Credence domain skills into `credence-agent/skills/` and moved plugin rules to `credence-agent/rules/AGENTS.md` (passing `agy plugin validate --strict` with 0 errors and 0 warnings).
  - Adopted generalized `antigravity-customizations` workflow patterns (`architecture-review` Deep Modules with a 1,000-LOC anti-god-file rail, harness-neutral off-repo scratch scripts for `inv-clean-scratch-scripts`, vertical-slice TDD alignment for `inv-cart-before-horse`, and dynamic No-Spicy-Prefixes `bootstrap-approvals`).
  - Removed hardcoded machine-local paths across `AGENTS.md`, `just/vcs.just`, `docs_audit.py`, `generate_illustrations.py`, and `credence-agent/README.md`.

### Removed
- Removed duplicated `.agents/skills/` copies across `credence/`, `credence-docs/`, and umbrella root, duplicate `architecture-governance`/`bootstrap-approvals`/`knowledge-governance` skills in `credence-agent`, and obsolete `credence/scripts/bootstrap_approvals.py`.

## [2.22.1] - 2026-11-22

### Added
- **Shift-Left Governance Gates (Gates 15 & 16)**:
  - Added `test_deploy_workflows_strip_workers_config_before_pages_deploy` in `tests/governance/test_docs_integrity.py` asserting both `deploy-dev.yml` and `deploy-edge.yml` strip Workers-mode `_worker.js` and `wrangler.toml` with `--commit-dirty=true` prior to Cloudflare Pages deployment.
  - Added `test_zero_raw_html_arrow_or_bullet_entities_in_docs` to enforce Unicode arrows (`→`) and bullets (`•`) over raw HTML arrow/bullet entities across all documentation and blog markdown prose.

### Changed
- **Cross-Repo PR Merge Ordering (`credence-agent`)**: Updated `scripts/manage_pr.py` with explicit `MERGE_ORDER = ("credence-docs", "credence-agent", "credence")` so Production `deploy-edge.yml` always clones newly merged `credence-docs/main`.
- **Living Governance & Progressive Skills (`/learn` Retrospective)**:
  - Clarified `inv-artifact-curation` in `AGENTS.md` (explicitly naming `implementation_plan.md` and `walkthrough.md` as append-only ledgers while staying under the 800-token budget).
  - Updated and synchronized `architecture-governance`, `cloudrun-ops`, and `mesh-cluster` skills across all repository mirrors (Safe DOM Construction, Platform Neutrality & Plain-English Spec Guides, Lazy-Image Playwright checks, Artifact Ledger Governance, cross-repo merge & Workers-vs-Pages stripping rules, and Open Mempool / FastMCP trust boundary guardrails).

## [2.22.0] - 2026-11-22

### Added
- **FastMCP 2.0 Epistemic Brake, Genuine `stdio` Transport & Dual HTTP Mounts**:
  - Wired `credence serve --mcp` and `--transport stdio` to genuine stdin/stdout JSON-RPC execution with zero stdout contamination, alongside simultaneous Streamable HTTP (`/mcp`) and legacy SSE (`/sse`) server mounts.
  - Implemented cache-first lookup and 25-second adaptive mempool wait window in `credence_check_url` (active on hosted coordinators with online workers; instant local execution in standalone `stdio` mode).
  - Hardened `credence_verify_and_anchor` with transport-aware cryptographic trust boundaries: coordinator sovereign key signing is disabled for untrusted remote callers, requiring valid Ed25519 `worker_pubkey` + `worker_signature` matching a real server-captured `Snapshot` and $G=1.00$ verbatim grounding.
- **Open Epistemic Mempool & Hardened Security Guardrails**:
  - Implemented `/api/queue/enqueue`, `/api/queue/claim`, `/api/queue/submit`, and `/api/queue/stats` Starlette REST endpoints with atomic `asyncio.Lock` claim serialization and bounded completion event caches.
  - Enforced coordinator-side SSRF-safe, rate-limited, 10 MB-capped Trafilatura fastpath capture on public `http(s)://` enqueues and fail-closed $G=1.00$ grounding verification on submit.
  - Enforced Ed25519 proof-of-possession signatures (`claim_timestamp` + `claim_signature`, 300s window) on `/api/queue/claim`, server-side canonical model family resolution, cross-URL/SHA replay checks, active lease enforcement, and duplicate-worker pass blocking.
  - Added 180-second soft lease reclamation and 15-second tight lease slicing for Priority 1 interactive FastMCP queries.
- **Distributed Volunteer Worker Daemon (`uvx --from git+https://github.com/artibyrd/credence credence worker`)**:
  - Implemented platform-agnostic multi-model worker daemon in `credence/worker/daemon.py` supporting Google Gemini (`x-goog-api-key` header), Anthropic Claude, OpenAI, DeepSeek, Ollama (`OLLAMA_HOST`/`OLLAMA_BASE_URL`), Vertex AI, and any OpenAI-compatible endpoint (`CREDENCE_MODEL_API_KEY`).
  - Fixed multi-model evaluation in `evaluator.py` so non-Gemini providers execute genuine LLM pipelines without requiring `GEMINI_API_KEY`, reporting authentic token usage (`tokens_donated`).
  - Added Self-Serve Affinity (`--affinity`), `--key-file`, `--once`, and bounded `--concurrency` execution.
- **Multi-Model Bayesian Consensus Quorum (`BayesianConsensusAggregator`)**:
  - Wired real `BayesianConsensusAggregator` with worker quality weighting ($Q_w$) and Galileo Rule override scoped to each job's verified submissions, and removed destructive startup audit deduplication in `db.py` so multi-model passes persist intact.
- **Contributor Telemetry, Safe DOM Leaderboards & All 10 Achievement Badges (`credence.nexus`)**:
  - Added zero-XSS (`createElement`/`textContent`) fail-closed Worker Leaderboard and Dossier modal (`#worker/{pubkey}`) with zero mock fallback arrays or dev URL leaks.
  - Implemented full award evaluation for all 10 registered worker badges (`first_bounty`, `speed_demon`, `bounty_hunter`, `bounty_legend`, `diversity_champion`, `model_pioneer`, `night_owl`, `weekend_warrior`, `precision_striker`, `iron_worker`) and dynamic vector SVG profile badges (`/api/badge/worker/{pubkey}.svg`).
  - Wired grounding rejection slashing into `compute_worker_quality_score()`.
- **Identity Key Custody & Migration CLI**:
  - Added `credence key show`, `credence key export`, `credence key import` (supporting both positional file paths and `-i`), and `credence key generate` commands, plus `CREDENCE_NODE_KEY_PEM` injection.

## [2.17.4] - 2026-08-26

### Added
- **Shift-Left Web Governance Gates & Demotion Highway (`tests/governance/test_web.py`)**:
  - Added `test_zero_jargon_surface_glance_and_anti_truncation_invariant` statically asserting zero formula notation in Lens 1 Surface Glance and zero client-side mock dictionaries (`MOCK_CORPUS`) in production viewers.
  - Added `test_dynamic_category_counts_and_fullheight_table_governance` asserting dynamic category counts derivation (`updateCategoryCounts()`) and sticky table headers.
  - Added `test_universal_scrollbar_styling_invariant` statically asserting universal custom scrollbar styles across all workstation containers.
- **Workstation Viewport & Epistemic Lensing Skill Standard (`architecture-governance`)**:
  - Formulated Section 13 covering vertical flex scrolling mechanics, universal scrollbar styling, epistemic lensing semantic separation, and dynamic count calculation.
- **Sharpened Core Invariants (`AGENTS.md`)**:
  - Sharpened `inv-mk1-eyeball` requiring live Dev deployment and browser validation proof before Mk1 review.
  - Sharpened `inv-zero-build-standards` and `inv-epistemic-lensing` with universal scrollbars and zero-jargon surface lensing boundaries.

## [2.17.3] - 2026-08-26

### Added
- **Universal Custom Scrollbar Styling & Governance Contract (`credence-ui.css`, `test_web.py`)**:
  - Extended sleek 6px cyan-accented custom scrollbars across all scrollable containers and tab panels (`*`, `html`, `body`, `.tab-panel`, `.tab-panel.active`, `#tab-search`, `#search-results-list`, `.ws-scroll-pane`, `.ws-table-container`, `#sifter-stream-container`).
  - Added shift-left governance test `test_universal_scrollbar_styling_invariant` in `tests/governance/test_web.py` to prevent unstyled scrollbar regressions.
- **Contextual Cross-Linking & Human-Readable Surface Lensing (`credence.report/index.html`)**:
  - Removed all mathematical notation and formula jargon ($G=1.00$, $\Delta St$) from Surface Glance (Lens 1) in favor of clear qualitative takeaways and plain-English executive verdicts.
  - Implemented interactive contextual cross-linking hub with direct Publisher Dossier links, related audits list with 1-click inspect, standalone verification certificate links, and revision diff timeline links.
  - Converted Search Landing screen into an interactive exploration hub with 4 featured case studies, publisher profile quick chips, and forensic issue filter shortcuts.

### Fixed
- **Workstation Tab Panel Vertical Scrolling Invariant (`credence-ui.css`, `test_web.py`)**:
  - Restored vertical mouse wheel scrolling across multi-card workstation tabs by setting `.tab-panel.active` to `display: flex !important; flex-direction: column; height: 100%; min-height: 0; overflow-y: auto; overflow-x: hidden;`.
  - Added automated 7-view Playwright scroll matrix assertion in `test_workstation_scroll_and_lensing_governance`.
- **Dynamic Category Filter Counts & Full-Height Viewports (`credence.report/index.html`)**:
  - Implemented dynamic database category counts `updateCategoryCounts()` (`All Audits (20)`, `Clean Wire (5)`, `Flagged Violations (12)`, `Satire (2)`, `Local (6)`).
  - Maximized vertical viewport height for DCI Honor Roll and Sifter Ingestion Stream.
  - Realigned Publisher Dossier header with top-right DCI Hero Score and stacked action buttons.

## [2.17.2] - 2026-08-25

### Fixed
- **InMaricopa Forensic Case Study ReferenceError (`credence-docs/app.js`)**:
  - Corrected JavaScript identifier casing typo on widget invocation from `setupInmaricopaCaseStudyWidget();` to `setupInMaricopaCaseStudyWidget();`, resolving production outage and "Error Loading Document" failure on `https://blog.credence.run/conflict-of-pun-terest`.
  - Added math- and code-aware markdown table cell splitting in `app.js` to preserve mathematical formulas containing pipe characters (`|`) without breaking GFM table column alignment.
  - Added newline formatting separation after hero SVG illustration in `blog/conflict-of-pun-terest.md` to prevent DOM block tag nesting issues.
- **Shift-Left Interactive Widget Mount Integrity Gate (Gate 2)**:
  - Enhanced `test_all_registered_playgrounds_have_active_dom_mounts` in `tests/governance/test_docs_integrity.py` to assert that all interactive widget and laboratory mount handlers invoked in `loadDocument()` match declared and exported function signatures in `app.js`.

## [2.17.1] - 2026-08-25

### Added
- **Curated Workspace Scratch Space & Archival Lifecycle (`inv-clean-scratch-scripts`)**:
  - Transitioned scratch script storage from ephemeral brain directories to a curated, reusable workspace root `/scratch/` folder.
  - Implemented multi-session modification provenance tracking in script headers (`# Created Session ID: <id>`, `# Modified Session IDs: [<id>, ...]`).
  - Added structured archival lifecycle (`/scratch/archive/`) to preserve historical exploration context while preventing active workspace root clutter.

## [2.17.0] - 2026-08-25

### Added
- **Dual-Optimized Living Invariant Canon Architecture (`invariants.md`)**:
  - Implemented dual-view layout delivering human-readable explanations, "Why It Matters" rationale callouts, and KaTeX/LaTeX display math on the surface, paired with expandable Agent Deontic HUDs (`<details class="agent-translation">`) specifying machine-executable MUST/FORBIDDEN rules and trigger scopes.
- **Two-Tier Portability Scope Classification & Starter Pack Exporter (`app.js`, `styles.css`)**:
  - Cleanly partitioned invariants into `🌐 Universal Agentic Standards` (37 rules) and `🔬 Credence Domain Standards` (20 rules).
  - Built interactive scope filter bar (`[All]`, `[🌐 Universal]`, `[🔬 Domain]`) with 1-click `📦 Export Universal Agentic Starter Pack` clipboard generator.

## [2.16.8] - 2026-08-25

### Added
- **Anti-Headless Leading H1 Integrity Gate (Gate 9)**: Added automated shift-left test `test_all_articles_and_docs_have_leading_h1_title_headers` in `tests/governance/test_docs_integrity.py` asserting that all 194 markdown documents begin with an `# <Title>` header matching their frontmatter.
- **Defensive Client-Side Title Synthesis (`credence-docs/app.js`)**: Updated `parseMarkdown()` in `app.js` to automatically synthesize `<h1>${frontmatter.title}</h1>` if a document body omits a top-level H1 header.
- **Anti-Headless Article Law (`inv-article-h1-header`)**: Codified invariant across `AGENTS.md` and `architecture-governance/SKILL.md`.

### Fixed
- Added leading `# <Title>` headers across 24 previously headless articles and documentation guides (including `blog/the-pizza-hut-problem.md`).
- Clarified Functional Bugfix vs Declarative Learning Patch lifecycle gates in `knowledge-governance/SKILL.md`.

## [2.16.7] - 2026-08-25

### Fixed
- **Zero-Hash Clean URL Routing & Canonical Slugs (`credence-docs/app.js` & `_worker.js`)**:
  - Eliminated legacy hash-based routing (`#blog/...` and `#docs/...`) in favor of pure, clean URL path slugs across all documentation and blog essays (e.g. `https://blog.credence.run/the-pizza-hut-problem` and `https://docs.credence.run/protocols/scoring`).
  - Added `resolveDocument()`, `getCanonicalDocUrl()`, and `getCleanRelativePath()` to decouple path resolution from fragment identifiers, reserving `#hash` strictly for in-page section DOM anchors.
  - Implemented zero-reload internal client transitions via HTML5 `history.pushState` and `popstate` event listening.
  - Added Cloudflare Pages SPA rules (`_redirects` with `/* /index.html 200` and `404.html`) and edge proxy fallback in `web/_worker.js`.
  - Converted all 30 workstation modal knowledge topic URLs and static landing links to clean path canonical URLs.
  - Added dynamic `<base>` tag injection in `index.html` to support nested clean paths and dev preview isolation without broken asset resolution.

## [2.14.1] - 2026-08-23

### Fixed
- **Dynamic Manifest Cache-Busting & Zero-Cache Invariant (`web/_worker.js` & `app.js`)**:
  - Excluded `.json` dynamic manifest files (`attestations.json`, `reports.json`, `genesis_attestations.json`) from Cloudflare Edge 7-day static media caching headers, guaranteeing strict `Cache-Control: no-cache, no-store, must-revalidate`.
  - Added cache-busting query parameter (`?v=${CURRENT_ECOSYSTEM_VERSION}`) and `{ cache: 'no-cache' }` to `fetch('assets/attestations.json')` in `app.js`, eliminating stale browser disk cache reuse for attested badges across release cycles.
  - Updated fallback default state and automated widget synchronization in `just sync-version`.

### Changed
- **Inline Multi-Repo / Loop Command Prohibition (`inv-clean-scratch-scripts`)**: Explicitly banned inline multiline shell loops (`for r in ...`) when requesting user approval (`BypassSandbox: true`), mandating standalone brain scratch scripts or pre-approved `just` recipes to preserve Mk1 approval legibility.
- **Codified CLI 3-Tier Subpackage Modularity Pattern**: Documented modular subpackage pattern (`helpers.py`, `dispatch.py`, `main.py`) in architecture governance skill to enforce the 500 LOC Ceiling Law permanently.

## [2.14.0] - 2026-08-23

### Added
- **Restored Interactive Playground 13 (Content Evolution Lab)**: Live in-browser text modification simulator tracking token drift, SimHash-64 Hamming distance ($d_H \ge 4$), and real-time score velocity ($\Delta S$) across editorial revisions.
- **Restored Interactive Playground 14 (Adversarial Badge Lab)**: "Break the Badge" zero-build sandbox testing in-browser WebCrypto DOM text hashing (`crypto.subtle.digest("SHA-256")`), Ed25519 RFC 8785 signature verification, cross-domain replay rejection, and 150-char scrubber limit camouflage defenses.
- **5 Shift-Left Automated Integrity Test Gates (`tests/governance/test_docs_integrity.py`)**:
  1. `test_docs_attestation_and_manifest_version_parity`: Asserts all docs frontmatter and `attestations.json` match canonical `pyproject.toml` version with valid Ed25519 signatures.
  2. `test_all_registered_playgrounds_have_active_dom_mounts`: Asserts all interactive playgrounds have real DOM containers and active `app.js` mount hooks.
  3. `test_docs_cli_commands_and_flags_validity`: Validates all CLI commands and options in documentation against the active `credence` argparse tree.
  4. `test_docs_justfile_recipes_exist`: Asserts all `just <recipe>` calls in documentation point to valid modular Justfile recipes.
  5. `test_zero_hardcoded_invariant_counts_in_docs`: Enforces dynamic Living Canon naming ("The Invariant Bible") with zero hardcoded numbers.
- **Dynamic Docs Self-Auditing & Attestation Automation**: Integrated `credence audit-docs --update` directly into `just sync-version`, ensuring every subsequent release automatically audits, timestamps, and cryptographically signs the entire documentation catalog.

### Fixed
- **Playground Route Mounting in `app.js`**: Connected `mountContentEvolutionLab()` and `mountBadgeSecurityLab()` inside `handleRoute()`, resolving blank container rendering on `#docs/lab-content-evolution` and `#docs/lab-badge-security`.
- **Dynamic Version Resolution in `docs_audit.py`**: Replaced static `CURRENT_VERSION = "v2.1.1"` with dynamic import of `credence.__version__`.
- **Ecosystem-Wide Attestation Refresh**: Re-evaluated, re-scored, and signed all 188+ documentation and blog articles with Ed25519 receipts at `v2.14.0`.

---

## [2.11.1] - 2026-08-23

### Continuous Learning Patch: Plain-English Copy, Edge HTMLRewriter & Callout Parser Governance
- **Public-Facing Copy & Jargon Boundary Invariant**:
  - Codified Section 7 in `architecture-governance` mandating plain-English copy for top-of-funnel social cards, landing pages, and embeds, reserving internal constants ($G=1.00$, $H<0.30$, $3f+1$) strictly for deep forensic modals.
- **Dynamic Origin-Aware Edge Open Graph Proxying**:
  - Documented Section 8 in `architecture-governance` for Cloudflare Workers streaming `HTMLRewriter` metadata rewriting.
- **Brand Identity & Favicon Suite Standardization**:
  - Codified Section 9 in `architecture-governance` establishing the Cyan Gradient Glow Checkmark Shield and universal favicon assets.
- **Interactive Diagram Ergonomics**:
  - Codified Section 10 in `architecture-governance` enforcing vertical flowchart layouts and in-place zoom/lightbox controls.
- **Dev Staging Version Bump Invariant**:
  - Documented Section 12.1 in `knowledge-governance` requiring 7-manifest version synchronization prior to Dev staging deployments.
- **Multi-Line Markdown Callout Parser Invariant**:
  - Documented Section 13 in `knowledge-governance` and Section 5 in `invariant-audit` for contiguous block slurping and recursive AST evaluation.

---

## [2.11.0] - 2026-08-23

### The Wetware Chronicles Redux Series, Social Sharing Engine & Diagram Lightbox
- **The Wetware Chronicles Redux Series Expansion**:
  - Re-authored 5 cornerstone classics and authored 7 new architectural essays (*The Myth of the 100-Agent Swarm*, *The Demotion Highway*, *The Mock-Data Trap*, *The 500-Line Ceiling*, *The Anti-Truncation Crusade*, *Pining for the Fjords*, and *The Four-Way Parity Quest*) exploring human/agent pair programming under Rule SPJ-42.0.
- **Interactive Diagram Pan-to-Scroll & Fullscreen Lightbox**:
  - Built an in-place zoom/drag-to-pan toolbar (`0.75x` to `3.0x`) and `<dialog>` lightbox modal in `credence-docs/app.js` with mousewheel zooming, touch panning, and keyboard shortcuts.
- **Universal WCAG 2.1 AA/AAA Dark Mermaid Palette**:
  - Enforced `#1e293b` dark slate fills and `#38bdf8` sky-cyan borders across all flowchart nodes, subgraphs (`#090d16`), and sequence diagrams in `styles.css`.
- **Sovereign Open-Standard Social Embeds Engine**:
  - Added complete Open Graph protocol (`og:*`) and Schema.org ClaimReview metadata across all 11 web surfaces, dynamic client-side meta updating in `app.js`, origin-aware edge rewriting in `_worker.js`, and redesigned plain-English 1200x630 `og-card.png`.
- **Unified Checkmark Shield Logo & Favicon Suite**:
  - Designed canonical cyan gradient glow checkmark shield logo (`assets/logo.svg`), vector favicon (`assets/favicon.svg`), raster favicon (`assets/favicon.png`), and Apple Touch icon (`assets/apple-touch-icon.png`) across all 11 web surfaces.
- **Markdown Callout & Multi-Line Blockquote Hardening**:
  - Refactored `parseMarkdown()` in `credence-docs/app.js` to slurp all contiguous blockquote lines and recursively parse markdown AST structures (headings, numbered/unordered lists, paragraphs, bold, and math), eliminating premature HTML flushes and raw `>` text leaks.
- **Automated Docs Zero-Leak Integrity Gate**:
  - Hardened `test_javascript_markdown_parser_runtime_integrity` in `tests/governance/test_docs_integrity.py` to scan all 189 documentation and blog files in Node.js, asserting 0 unrendered blockquote leaks.

---

## [2.0.2] - 2026-08-20

### Documentation Rendering Resilience, Engine Hardening & Shift-Left Integrity Gates
- **Zero-Build Documentation Engine Hardening (`app.js`)**:
  - Implemented dual-format container callout directive support for `:::(note|tip|info|warning|caution|important|danger) [Title] ... :::` in `credence-docs/app.js`, eliminating raw directive leakage across markdown parsers.
- **Documentation Standardization & Entity Escaping**:
  - Standardized introduction callout in `docs/intro.md` to GitHub alert callout format (`> [!NOTE]`).
  - Escaped angle brackets in raw HTML code cards in `docs/invariants.md` (`&lt;untrusted_source_text&gt;` and `&lt;service&gt;.run.app`) to prevent DOM tag swallowing.
- **Shift-Left Rendering Integrity Test Gates**:
  - Added `test_no_unrendered_directives_or_malformed_alerts` to detect non-standard directive tokens, unclosed `:::tabs` containers, and invalid alert keywords during pre-commit gates.
  - Added `test_full_docs_markdown_rendering_pipeline` to simulate the full zero-build rendering pipeline on all 80+ documents in CI.
  - Added `test_app_js_directive_and_alert_resilience` and `test_raw_html_code_entity_escaping` to guarantee ongoing parser and document hygiene.

## [2.0.1] - 2026-08-20

### Canonical Lexicon & Progressive Architecture Governance Patch
- **Canonical Lexicon Governance**:
  - Codified the 5 Cohesive Thematic Families (Botanical Network, Optical & Forensic Grounding, Meteorological Epistemics, Sovereign Governance, Self-Regulating Engine/FinOps) and 3 Complexity Tiers in `.agents/skills/knowledge-governance/SKILL.md`.
  - Disambiguated metric nomenclature: Domain Credence Index (DCI) for longitudinal publisher trust vs. Subject Expertise ($E_i$) for decentralized mesh nodes.
- **Modular Subpackage Architecture for Starlette & FastMCP Servers**:
  - Formalized standard decoupling across `credence/server/api/`, `credence/server/mcp/`, `credence/server/middleware/`, `credence/server/lifespan.py`, and lean `credence/server/app.py` (<150 LOC) in `.agents/skills/architecture-governance/SKILL.md`.
- **Multi-Plane Live Deployment Verification Gate**:
  - Documented automated live probing procedures across Cloud Run dev/prod instances and Cloudflare Edge custom domains with cache-busting headers in `.agents/skills/cloudrun-ops/SKILL.md`.

## [2.0.0] - 2026-08-20

### Major Release: Complete Architecture Modularization, 500 LOC Ceiling Law & compute_* Ontology
- **The 500 LOC Ceiling Law**:
  - Modularized all monolithic files across `credence/cli/`, `credence/server/`, `credence/tui/`, `credence/mesh/`, and `credence/subjects/` so no Python file exceeds 500 lines of code.
  - Shift-left AST integrity test gate `test_500_loc_ceiling_invariant` enforces zero LOC regressions in <0.05s.
- **Canonical `compute_*` Calculation Ontology**:
  - Standardized all mathematical routines and formula transformations onto pure `compute_*` naming (`compute_topic_entropy`, `compute_subject_expertise`, `compute_longevity_days`, `compute_half_life_uptime`, `compute_consensus`, `compute_mesh_stats`).
  - Shift-left AST integrity test gate `test_compute_naming_ontology_invariant` bans legacy `calculate_*` and `calc_*` prefixes across codebase and test suites.

## [1.21.7] - 2026-08-20

### Ecosystem Documentation Deduplication & Living Canon Synchronization
- **Documentation Deduplication & Single Source of Truth**:
  - Completely removed the redundant 114-file legacy mirror in `credence/docs/`, establishing **`credence-docs/` as the single canonical source of truth** across the entire ecosystem.
- **Ecosystem-Wide Documentation Audit**:
  - Verified and synchronized all 162 markdown files across `credence-docs/docs/` and `credence-docs/blog/` to `verified_version: v1.21.7`.
  - Codified **Invariant 41** (Symmetric 4-Pillar Navigation & Zero-Cache Multi-Domain Edge Routing) in the Living Canon of System Invariants.
  - Updated operator guides, topology diagrams, and roadmap foundations with the 18-domain Cloudflare Edge Router matrix and zero-cache CDN policies.
- **Server Telemetry Baseline Optimization**:
  - Made memory pressure alert thresholds configurable (`CREDENCE_MEMORY_ALERT_MB`, default `1800.0` MB) in `ServerTelemetryTracker.get_snapshot()` to prevent local multi-test memory allocations from tripping false degraded alerts.
- **7-Manifest Parity Sync**:
  - Synchronized canonical semantic version `v1.21.7` across all 7 ecosystem manifests.

## [1.21.6] - 2026-08-20

### Multi-Domain Routing Audit & Universal Zero-Cache Edge Configuration
- **Sovereign Blog & Subdomain Routing**:
  - Bound `blog.credence.run` and `dev.blog.credence.run` to the Cloudflare Workers Edge Router with dynamic zero-cache proxying to `credence-docs.pages.dev`, resolving stale edge POP cache.
  - Added dedicated root seed routing for `seeds.credence.nexus` (`peers.json`) and root public key routing for `keys.credence.foundation` (`root.pub`).
- **Universal Zero-Cache Policy**:
  - Enforced `Cache-Control: public, max-age=0, must-revalidate` across all static HTML, JS, and JSON assets in `_worker.js` to guarantee instantaneous global propagation.
- **7-Manifest Parity Sync**:
  - Synchronized canonical semantic version `v1.21.6` across all 7 ecosystem manifests.

## [1.21.5] - 2026-08-20

### Symmetric 4-Pillar Footer Architecture & Centered Visual Balance
- **Redundancy Elimination & 4-Pillar Alignment**:
  - Re-architected global footer navigation into 4 balanced pillars with exactly 4 purposeful, non-redundant links per column:
    1. **🌐 Sovereign Network**: `Platform Home` (`credence.run`), `Audit Explorer` (`credence.report`), `Mesh Directory` (`credence.nexus`), `Root Key Custody` (`credence.foundation`).
    2. **🎮 Interactive & Tools**: `Zero-Build Playgrounds`, `Multi-Mode Report Viewer`, `FastMCP Server Integration`, `P2P Seed Manifest`.
    3. **📘 Knowledge & Canon**: `The Invariant Bible`, `Sovereign Blog & Essays`, `Topic Index & Directory`, `Roadmap & Horizons`.
    4. **⚖️ Governance & Source**: `GitHub Repository`, `Release Changelog`, `Root Public Key (root.pub)`, `Apache-2.0 License`.
- **Docs 2x2 Grid Centering & Card Containment**:
  - Encapsulated `.docs-main .footer-col` in balanced card containment panels with subtle borders and centered `.footer-grid` container (`max-width: 760px; margin: 0 auto;`).
  - Symmetrically centered `.footer-bottom` copyright anchor.
- **7-Manifest Parity Sync**:
  - Synchronized canonical semantic version `v1.21.5` across all 7 ecosystem manifests.

## [1.21.4] - 2026-08-20

### Redundant Footer Bottom Nav Removal & Automated Cloudflare Edge Cache Invalidation
- **Redundant Secondary Footer Cleanup**:
  - Removed secondary duplicate footer links (`.footer-bottom-links`) across all 5 sovereign web surfaces and documentation runtime, preserving a clean, uncrowded copyright baseline.
- **Automated Cloudflare Edge Cache Purging**:
  - Integrated automated Cloudflare zone cache purging (`purge_everything: true`) directly into the CI/CD edge deployment workflow (`deploy-edge.yml`) to guarantee immediate cache invalidation and eliminate stale CDN responses on `docs.credence.run`.
- **7-Manifest Parity Sync**:
  - Synchronized canonical semantic version `v1.21.4` across all 7 ecosystem manifests.

## [1.21.3] - 2026-08-20

### 5-Link Canonical Header Standardization & Symmetric Footer Harmonization
- **Universal 5-Link Header Navigation**:
  - Standardized the primary header navigation across all 5 sovereign web surfaces (`credence.run`, `docs.credence.run`, `credence.report`, `credence.nexus`, `credence.foundation`) to strictly contain the 5 canonical root surfaces:
    1. **Home** (`https://credence.run`)
    2. **Docs** (`https://docs.credence.run`)
    3. **Reports** (`https://credence.report`)
    4. **Nexus** (`https://credence.nexus`)
    5. **Foundation** (`https://credence.foundation`)
- **Harmonized 4-Column Footer Navigation**:
  - Relocated secondary header links (`Playgrounds`, `Blog`, `GitHub`) to the global 4-column footer alongside `The Invariant Bible`, `Master Sitemap`, `Changelog`, and `Roadmap`.
  - Enforced CSS container queries (`@container (max-width: 820px)`) and dedicated 2x2 grid layout inside documentation reading containers (`.docs-main .footer-grid`) to prevent column wrapping.
- **Automated Cross-Domain Navigation Test Gates**:
  - Updated `test_cross_domain_consistent_navigation_and_footers` in `tests/test_docs_rendering.py` to assert exact 5-link header navigation across all domains.
- **7-Manifest Parity Sync**:
  - Synchronized canonical semantic version `v1.21.3` across all 7 ecosystem manifests.

## [1.21.2] - 2026-08-20

### Ecosystem UI Streamlining, Invariant Canon Decoupling & Markdown Rendering Hardening
- **Universal Navigation & Footer Streamlining**:
  - Standardized cross-domain 6-link header navigation (`Home`, `Docs`, `Playgrounds`, `Blog`, `Reports`, `GitHub`) across all 5 sovereign web surfaces (`credence.run`, `docs.credence.run`, `credence.nexus`, `credence.report`, `credence.foundation`).
  - Streamlined global 4-column footer to 4 balanced links per column, eliminating multi-line column wrapping across all viewport breakpoints.
- **Invariant Bible Canon Decoupling**:
  - Removed hardcoded invariant count references ("36/38 Invariants") across all web surfaces, sitemaps, footers, and documentation in favor of the canonical living designation **The Invariant Bible**.
- **Markdown Parsing & Rendering Hardening**:
  - Hardened `app.js` markdown parser state machine to detect and unindent code fences with leading whitespace.
  - Normalized all indented code blocks across documentation guides and forensic blog essays.
  - Reorganized the Universal Feature Parity Matrix into 4 categorized 4-column tables to eliminate horizontal scrolling.
  - Refactored Morning Epistemic Digest walkthrough tabs into 4 concise interface panes (`🖥️ CLI Terminal`, `⚡ FastMCP 2.0`, `📟 Textual TUI`, `📄 Export & JSON`) with `nowrap` horizontal scrolling.
- **Automated Docs Rendering & Fence Integrity Tests**:
  - Expanded `tests/test_docs_integrity.py` with `test_all_markdown_code_fences_and_syntax` to statically verify delimiter hygiene and zero indented fences across all documentation files.
  - Expanded `tests/test_docs_rendering.py` with comprehensive iteration over all `DOCS_REGISTRY` routes and updated cross-domain navigation consistency assertions.
- **7-Manifest Parity Sync**:
  - Synchronized canonical semantic version `v1.21.2` across all 7 ecosystem manifests.

## [1.21.1] - 2026-08-19

### Mermaid Diagram Modernization, MCP Integration & CI Guardrails
- **Mermaid MCP Server Integration**:
  - Integrated `mcp-mermaid` (`generate_mermaid_diagram`) for dynamic AST parsing, SVG verification, and rendering.
- **Ecosystem-Wide Diagram Modernization**:
  - Audited and elevated 114+ Mermaid diagrams across all blog essays, technical blueprints, protocols, and operator walkthroughs.
  - Standardized modern semantic shapes (`[(Database)]`, `([Endpoint])`, `{"Decision"}`), subgraphs, activation lifelines, and `stateDiagram-v2` transitions.
  - Eliminated parser anti-patterns including unquoted comparison operators (`<`, `>`), invalid embedded markdown links, and literal `\n` linebreaks.
- **Shift-Left CI Integrity Guardrails (`tests/test_docs_integrity.py`)**:
  - Expanded `test_mermaid_diagram_syntax_integrity` with strict balanced delimiter validation (`[]`, `()`, `{}`, `""`), subgraph closure checks, linebreak hygiene, and dark slate WCAG 2.1 AA contrast assertions.
- **7-Manifest Parity Sync**:
  - Synchronized canonical semantic version `v1.21.1` across all 7 ecosystem manifests.

## [1.21.0] - 2026-08-19

### Dual-Soil Boredom Ingestion, Soft Quarantine & The BuzzFeed News Doctrine
- **Dual-Soil Autonomous Boredom Engine (`credence/feeds/boredom.py`, `credence/feeds/roots.py`)**:
  - Introduced configurable Epistemic Allocation Ratio $\rho \in [0.0, 1.0]$ balancing Positive Soil Expansion ($\rho = 0.60$) with Adversarial Inoculation ($1 - \rho = 0.40$).
  - Implemented Highest Random Weight (HRW) Rendezvous Hashing for adversarial targets, eliminating the "Swarm Stampede" problem and cutting mesh duplicate evaluation tokens by $92.3\%$.
  - Integrated Zero-Token Slop Triage Gate ($H < 0.30$ and Citation Centrality $\ge 2$) in candidate extraction, filtering $98.3\%$ of ephemeral SEO spam farms with $0$ LLM tokens spent.
- **Domain Reputation & Soft Quarantine Backoff (`credence/feeds/reputation.py`, `credence/models.py`)**:
  - Added `DomainReputationRecord` model to track domain-level trust ($0.0 \dots 100.0$), consecutive clean/deceptive runs, and backoff factors.
  - Implemented Asymmetric Bayesian Scoring: severe violations slash reputation immediately ($\Delta R = -15.0 \times \text{Severity}$), while recovery is earned incrementally ($\Delta R = +5.0 \times (1 - \text{Suspicion}/100)$).
  - Soft Blacklist (`QUARANTINED_PROBATION`): Replaced blind hard-deletion with exponential polling backoff ($T_{\text{poll}} \times 2^{\min(\text{deceptions}, 6)}$ up to $64.0\times$ / $7\text{ days}$).
- **The BuzzFeed News Doctrine (Asymmetric Epistemic Recovery)**:
  - Formalized Invariant 40 and EPEP-17: Quarantined domains retain a verifiable path to redemption via low-frequency Lazarus sampling probes.
  - Required $k=5$ consecutive clean audits ($G=1.00, \text{Suspicion} \le 15.0$) across $\ge 2$ distinct subject namespaces to graduate to `PROBATIONARY_RECOVERY`, neutralizing Trojan whitelist attacks.
- **13-Node Watts-Strogatz Mesh Simulation Suite (`credence/experiments/mesh_boredom_study.py`, `tests/test_mesh_cluster.py`)**:
  - Added 4 hermetic distributed cluster tests verifying adversarial inoculation, mesh-wide quarantine backoff, BuzzFeed Doctrine redemption, and Byzantine Sybil cartel defense ($N=13, f=4$).
- **Universal 4-Way Feature Parity**:
  - CLI: `credence domain reputation [domain]`, `credence domain blacklist`, `credence domain appeal <domain>`, `credence boredom --ratio <float>`.
  - FastMCP 2.0: Tools `credence_get_domain_reputation`, `credence_get_domain_quarantine`, `credence_appeal_domain_quarantine`. Resources: `credence://domain/{domain}/reputation`, `credence://domain/quarantine`.
  - REST API: `GET /api/domain/reputation/{domain}`, `GET /api/domain/quarantine`, `POST /api/domain/appeal/{domain}`, `POST /api/boredom/cycle`.
- **Publications & Case Studies**:
  - Published EPEP-17: [`Domain Reputation, Soft Quarantine & Redemption (EPEP-17)`](#docs/protocols/reputation-quarantine-and-redemption).
  - Published Case Study 1: [`The BuzzFeed News Doctrine`](#blog/the-buzzfeed-news-doctrine).
  - Published Case Study 2: [`Gazing into the Abyss: Hunting Disinformation Without Drowning in Slop`](#blog/gazing-into-the-abyss-adversarial-boredom).

## [1.20.0] - 2026-08-19

### Ministry of Silly Protocols & The Wetware Chronicles (Rule SPJ-42.0)
- **The Wetware Chronicles 16-Essay Sovereign Master Series (`credence-docs/blog/`)**:
  - Published complete satirical-empiricism essay collection certified under Rule `SPJ-42.0`.
  - Codified the **Battlestar Galactica Adama Doctrine** and the *"DRADIS is blind, switching to Mark 1 Eyeball"* visual verification invariant (`the-mk1-eyeball-invariant.md`).
  - Documented how production scars birthed Tier-0 invariants (`scar-tissue-as-architecture.md`) and published first-person AI memoirs on the 4,000-token thinking trance, subagent parenthood, the zero-npm dependency cull, and *The Serious Joy of Play*.
- **Pythonic Aerospace & Avian Calibration Constants (`credence/constants.py`)**:
  - Network diagnostic packet airspeed velocity calibrated against unladen swallow constants (`AFRICAN_OR_EUROPEAN_SWALLOW_VELOCITY_FPS = 33.0`).
  - Scale-to-zero container standby state officially certified as "Not Dead, Just Resting" (`PARROT_RESTING_STATUS = "PINING_FOR_THE_FJORDS"`).
  - Transient consensus election retries governed by canonical Holy Hand Grenade integer (`HOLY_HAND_GRENADE_COUNTDOWN = 3`).
- **Roadmap & Socratic Knowledge Governance Evolution (`docs/roadmap.md`, `SKILL.md`)**:
  - Added ASTRO-GUARD Dynamic Astroturf Defense Daemon ($H < 0.30$) to Horizon 1.
  - Added "DRADIS-is-Blind" Visual Verification Mode and Wasm client-side evaluators to Horizon 2.
  - Added FastMCP 2.0 Adversarial Socratic Interrogation Tool (`credence_grill_plan`) and live Philanthropy Odometers to Horizon 3.
  - Codified the 4-round Socratic Architecture Pre-Mortem in `knowledge-governance/SKILL.md`.

## [1.19.0] - 2026-08-19

### Bicameral Testing, Environment Verification & Autonomous Experimentation
- **Automated Dual-Tier Environment Verification Gate (`credence/experiments/env_verifier.py`, `just config-verify`)**:
  - Probes live Dev and Prod endpoints to validate controlled independent variables (Cost Profile differentiation, 512 vs 4,096 thinking token budgets, storage isolation, and non-colliding Ed25519 root identities).
- **Bicameral Differential Shadow Auditing Engine (`credence/experiments/shadow_audit.py`, `just experiment shadow-audit`)**:
  - Calculates Epistemic Divergence ($\Delta S = |S_{\text{dev}} - S_{\text{prod}}|$) and proves an empirical **83.3% FinOps inference cost reduction** across the Golden 12 benchmark fixtures by filtering benign reporting at stage 1 before invoking 4k thinking.
- **Sovereign White-Label Federation Bridge & Byzantine Fault Simulator (`credence/experiments/federation_bridge.py`, `just experiment federation-bridge`)**:
  - Validates cross-organization RFC 8785 canonical JSON attestation signing and exchange, Highest Random Weight (HRW) rendezvous feed partitioning, and $3f+1$ Byzantine Sybil fault isolation.
- **Hermetic Adversarial Fuzzing Test Suite (`tests/test_adversarial_fuzzing.py`, `tests/test_experiments_harness.py`)**:
  - Added comprehensive in-memory unit tests for Billion Laughs XML entity expansion defense, SSRF IPv6/metadata filters, prompt injection container bounds, and cryptographic signature tamper rejection.
- **Operational Guides & Sovereign Case Studies (`credence-docs/`)**:
  - Published `bicameral-testing-and-experiments.md` operator handbook.
  - Published `case-study-dual-tier-finops.md` empirical FinOps study.
  - Published `case-study-astroturfing-entropy.md` forensic astroturfing analysis.

## [1.18.2] - 2026-08-19

### Multi-Domain Dev & Edge Router Subdomain Bindings
- **Cloudflare Edge Router Multi-Domain Subdomain Bindings (`web/wrangler.toml`)**:
  - Bound explicit Cloudflare zone `routes` across all 4 zones for both apex and dev subdomains (`credence.run/*`, `mcp.credence.run/*`, `dev.credence.run/*`, `mcp.dev.credence.run/*`, `*.credence.nexus/*`, `*.credence.foundation/*`, `*.credence.report/*`).
  - Eliminates Cloudflare HTTP 522 connection timeout errors when accessing `dev.credence.run` by ensuring the Edge Worker intercepts subdomains before origin resolution.
- **Dynamic Backend Target Resolution (`web/_worker.js`, `web/wrangler.toml`)**:
  - Synchronized dev and prod Cloud Run backend fallback URLs (`DEV_BACKEND_URL` and `PROD_BACKEND_URL`), routing all `dev.*` API traffic directly to `credence-dev` in project `credence-dev-495173`.
- **Commit-Before-Deploy Pipeline Enforcement (`AGENTS.md`, `Justfile`)**:
  - Integrated automated preflight check in `Justfile` deploy recipes preventing accidental cloud builds or deployments with uncommitted working-tree modifications.

## [1.18.1] - 2026-08-19

### Dual-GCP Operational Invariants & Container Robustness
- **Cloud Run Startup Probe Optimization (`terraform/cloud_run.tf`)**:
  - Configured `failure_threshold = 30`, `period_seconds = 2`, `timeout_seconds = 2`, and `initial_delay_seconds = 0`, providing a 60s grace window for initial background node germination (sowing 26 preset feed subscriptions across 4 tiers) while detecting HTTP readiness within ~1.5–2.0s once Uvicorn starts listening.
- **Universal Multi-Cloud Dockerfile (`Dockerfile`)**:
  - Replaced BuildKit-specific cache mounts with standard Poetry multi-stage installation (`RUN poetry install --without dev --no-root` followed by `RUN poetry install --without dev` and `compileall`), guaranteeing 100% build compatibility across Cloud Build default builders, local Docker, and GitHub Actions.
- **Cloud Monitoring Filter & Log-Based Alert Invariants (`terraform/monitoring.tf`)**:
  - Added required `AND resource.type="uptime_url"` constraint to global HTTP uptime check alert filter.
  - Implemented custom log-based metric `google_logging_metric.scheduler_job_failures` (`resource.type="cloud_scheduler_job" AND (severity>=ERROR OR jsonPayload.status!="SUCCESS")`) for Cloud Scheduler alerting, avoiding unpopulated GCP system metric descriptor 404 validation errors.
- **Progressive Subsystem Skills Expansion (`.agents/skills/`)**:
  - Updated `cloudrun-ops` with container startup probe sizing, Dockerfile compatibility, and monitoring filter invariants.
  - Updated `white-label-ops` with dual-project state isolation, secret import patterns, and sequential launch parity deployment workflows.

## [1.18.0] - 2026-08-19

### Sovereign Multi-Environment & Vendor-Agnostic Planetary Deployment
- **Dual-Project GCP Hard Isolation & Single-Project Partitioning (`terraform/`)**:
  - Engineered polymorphic Terraform infrastructure supporting **Dual-Project Hard Isolation** (`credence-dev-XXXXX` and `credence-prod-505902`), **Single-Project Service Partitioning**, and **Standalone Single-Environment** deployments with zero code changes.
  - Basic Dev environment scales to zero on 512MiB RAM / 1 vCPU with a $5.00/mo cap, while Production operates on 1024–2048MiB RAM with full SRE telemetry and a $15.00/mo cap.
  - Cloudflare Anycast DNS automation provisioning `dev.` subdomains (`dev.credence.run`, `dev.credence.nexus`, `dev.credence.foundation`, `dev.credence.report`) when `enable_dev_subdomains = true`.
- **Turn-Key Platform & Vendor-Agnostic Self-Hosting**:
  - **1-Command Docker Compose (`docker-compose.yml`)**: Basic Sovereign Node with embedded SQLite WAL and local CAS filesystem on `http://localhost:8000`.
  - **Planetary Sovereign Cluster (`docker-compose.prod.yml`)**: Full self-hosted cluster with Credence + PostgreSQL 16 + MinIO S3 CAS + Valkey Redis state store.
  - **Kubernetes Orchestration (`k8s/deployment.yaml`)**: Generic declarative Deployment and Service manifest for Kubernetes (AWS EKS, GKE, Bare Metal k3s).
- **High-Efficiency Storage & State Abstraction (`credence/`)**:
  - **Multi-Dialect SQL (`credence/db.py`)**: `AsyncAdaptedQueuePool` for PostgreSQL (`pool_size=20, max_overflow=30, pool_pre_ping=True`), `NullPool` for SQLite WAL.
  - **Content-Addressable Storage (CAS) (`credence/storage/`)**: Local POSIX disk and Cloudflare R2 / S3 drivers enforcing strict write-once SHA-256 keys (`cas/sha256/<hash>.<ext>`).
  - **Distributed State Store (`credence/cache/distributed.py`)**: Redis and in-memory state store with atomic Lua token metering, RSS deduplication locks, and live runtime budget overrides.
- **5 Cost Profiles & Autonomous Cost Optimizer (`credence/config.py`, `credence/pipeline/cost_optimizer.py`)**:
  - Added 5 operational profiles: `OFFLINE` ($0.00), `FREE` ($0.00), `ECONOMY` ($0.15/d default), `BALANCED` ($0.50/d), `ULTRA` ($5.00/d).
  - Autonomous Cost Optimizer analyzing rolling 72-hour usage metrics to recommend transparent profile upgrades/downgrades.
  - Integrated Emergency Brake (`pull_emergency_brake` / `release_emergency_brake`) forcing immediate offline evaluation ($0 cost).
- **Zero-Build Multi-Domain Edge Routing (`web/_worker.js`)**:
  - Cloudflare Anycast worker routing `dev.*` subdomains to Dev Cloud Run backend and canonical domains to Prod Cloud Run backend.
  - Tiered caching: short-lived private caching (`max-age=60`) on dev audit reports vs 30-day immutable public caching on production.
- **Synchronized Dual-Target Release CI/CD Pipeline (`.github/workflows/`)**:
  - Added `.github/workflows/deploy-dev.yml` and updated `.github/workflows/deploy-backend.yml` for sequential Dev $\rightarrow$ Health Gate $\rightarrow$ Prod launch parity.
- **Multi-Tier Automated Test Suites & Documentation Expansion**:
  - Added 7 new test suites (`test_multi_env_routing.py`, `test_env_subdomain_dispatch.py`, `test_terraform_var_matrix.py`, `test_docker_compose_config.py`, `test_fastmcp_multi_env_telemetry.py`, `test_ssrf_multi_env_guards.py`, `test_dev_to_prod_state_isolation.py`).
  - Published 19 comprehensive documentation assets across Operations Guides, Technical Blueprints, Cookbooks, and Sovereign Essays.

## [1.16.0] - 2026-08-19

### Autonomous Boredom Engine & Epistemic Root Expansion
- **Autonomous Boredom Engine (`credence/feeds/boredom.py`)**:
  - Introduced the `BoredomEngine` and `BoredomDaemon` that convert idle node compute and token headroom into autonomous epistemic discovery.
  - Implemented `run_boredom_cycle` with Token Safety Governor gating (enforcing rolling 24-hour headroom $\ge 30\%$ and circuit breaker integrity).
  - Built opportunistic prioritized FIFO pending queue digestion with Mesh Effort Avoidance: checks local database and peer mesh attestations first to adopt signed reports at **0 tokens ($0.00)** before executing novel LLM audits.
  - Broadcasts signed Ed25519 `AuditRecord` attestations across the 13-node Watts-Strogatz P2P mesh relay upon completing novel audits.
- **Epistemic Root Expansion & Citation Soil (`credence/feeds/roots.py`)**:
  - Implemented `extract_root_candidates` to extract cited outbound domains from verified clean articles ($\text{Suspicion Score} \le 25.0, G = 1.00$).
  - Added strict SSRF and network security containment (`is_safe_url`), rejecting loopback, RFC 1918 private subnets, cloud metadata (`169.254.169.254`), and social network noise.
  - Implemented `expand_roots` to autonomously probe candidate domains for RSS/Atom/JSON feeds, auto-register new `FeedSubscriptionRecord` roots, and harvest initial `FeedItemRecord` items.
  - Built `get_root_tree` providing hierarchical JSON trees of active roots and citation soil.
- **Universal 4-Way Feature Parity**:
  - **FastMCP 2.0 (`credence/server/app.py`)**:
    - Tools: `credence_expand_roots`, `credence_trigger_boredom_cycle`, `credence_get_root_candidates`.
    - Resources: `credence://roots/tree`, `credence://roots/candidates`, `credence://boredom/status`.
    - REST API: `POST /api/roots/expand`, `GET /api/roots/tree`, `GET /api/roots/candidates`, `POST /api/boredom/cycle`, `GET /api/boredom/status`.
    - Starlette lifespan integration: launches `BoredomDaemon` in background when enabled.
  - **CLI (`credence/cli/main.py`)**:
    - Added commands: `credence expand-roots`, `credence boredom`, `credence roots [tree|candidates]`.
  - **Zero-Build Web UI (`web/credence.report/index.html` & `web/credence.run/index.html`)**:
    - Added live Epistemic Root Network & Boredom Engine telemetry section and spotlight cards.
- **The Invariant Bible Canonization**:
  - Retitled canonical invariants to **"The Invariant Bible: Living Canon of System-Wide Invariants & Protocols"**, eliminating static fixed count references across all documentation and web surfaces.
  - Formalized Invariant 39: *Opportunistic Boredom Ingestion & Epistemic Root Expansion Invariant*.
- **Documentation & Sovereign Blog**:
  - Published sovereign blog essay: [`The Boredom Engine & Expanding Roots`](#blog/the-boredom-engine-and-expanding-roots).
  - Published formal protocol specification: [`Epistemic Protocol Specification: Boredom Engine & Root Expansion (EPEP-16)`](#docs/protocols/boredom-and-root-expansion).
- **Hermetic Test Suites & Mesh Cluster Verification**:
  - Added `tests/test_roots.py` (candidate extraction, SSRF rejection, feed discovery, root trees).
  - Added `tests/test_boredom.py` (boredom cycle execution, token governor gating, background daemon).
  - Added `test_mesh_cluster_boredom_work_sharing` and `test_mesh_cluster_boredom_root_partitioning` in `tests/test_mesh_cluster.py`.

## [1.15.3] - 2026-08-19

### Epistemic Report Viewer: Default Load Randomization & 4-Workspace Layout Redesign
- **Default Load Randomization (`web/credence.report/viewer.html`)**:
  - Replaced static deterministic selection (`dynamicCorpus[0]`) on default initial loads with uniform corpus randomization (`Math.random() * dynamicCorpus.length`), ensuring readers encounter a fresh, diverse forensic audit upon every fresh page load while preserving explicit query parameters (`?q=...`) and hash payloads (`#data=...`).
- **4-Workspace Streamlined Navigation Architecture (`viewer.html` & `styles.css`)**:
  - Eliminated horizontal tab overflow and scrolling by consolidating 6 verbose horizontal tabs into 4 focused, high-density workspaces:
    1. **`📊 Audit Overview`**: Executive Briefing, Epistemic Trust Dimensions (SPJ, IEP, Deceptive UI), and Snapshot & Provenance Metadata.
    2. **`🚨 Findings & Reader`**: Unified investigative workspace featuring an interactive segmented switch (`toggleFindingsView`) between `[ 📋 Itemized Cards ]` (category filters & search) and `[ 📖 In-Context Article Reader ]` (interactive highlight markers & inspector sidebar).
    3. **`📰 Publisher Trends`**: Domain Epistemic Index (DEI), Forensic Sourcing Ratios, Longitudinal SVG trend timeline, and Top Violated Rules table.
    4. **`🔐 Proof & Export`**: W3C WebCrypto Verification (RFC 8785 Ed25519 signatures & mesh status) combined with full Share & Export stack (Markdown summaries, JSON attestations, and web embed badges).
  - Maintained complete backwards compatibility in `switchTab()` for legacy tab IDs (`tab-reader`, `tab-export`).
- **Automated Web Regression Gate (`tests/test_web.py`)**:
  - Added `test_web_viewer_randomized_default_selection_and_4_tab_layout` verifying default randomization, 4-tab DOM structure, sub-view toggling, and attestation export capabilities.

## [1.15.2] - 2026-08-19

### CI/CD Hardening & Workflow Resilience
- **Shift-Left Test Marker Static Gate (`tests/test_docs_integrity.py`)**:
  - Added `test_hermetic_unit_test_markers_invariant` to statically inspect the AST of all test suites during `just check`, verifying that no test marked `@pytest.mark.unit` imports Playwright or invokes `capture_webpage`.
- **Atomic Release Preflight Cleanliness Guard (`Justfile`)**:
  - Added working-tree cleanliness preflights (`git diff --quiet` and `git diff --cached --quiet`) to the `release` recipe, preventing partial or unstaged tagging desynchronization.
- **Workflow Timeout Bounds Across All Pipelines (`.github/workflows/*.yml`)**:
  - Enforced strict 5-minute timeout bounds on CI test gates, Terraform verification, and Edge Router deployment, and 10-minute timeout bounds on container build and Cloud Run deployment workflows.
- **Local & Remote Pytest Execution Parity (`Justfile`)**:
  - Aligned `just test unit` to execute `poetry run pytest tests/ -m "unit" --durations=10`, guaranteeing identical hermetic unit execution locally and in CI.
- **Knowledge Governance & Sovereign Invariants (`AGENTS.md`)**:
  - Persisted the *Hermetic Unit Test Isolation & Zero-Browser CI* and *Atomic Release Working-Tree Cleanliness* universal non-negotiable invariants via `/learn`.

## [1.15.1] - 2026-08-19

### Epistemic Audit Viewer & Catalog Integrity Fixes
- **Epistemic Trust Dimension & Signal Consistency (`web/credence.report/viewer.html`)**:
  - Resolved logic contradictions where summary-level or shallow audit items without itemized violation records incorrectly rendered 100/100 trust dimensions and false green `✓ Clean Sourcing`, `✓ Valid Logic`, `✓ Clean Design` badges beneath elevated suspicion scores (e.g. 92.5 High Deception).
  - Derived dimension scores and risk signal pills directly from aggregate suspicion score ($S$) and classification band when itemized violations are omitted or in summary view.
  - Added proportionate dimension penalties on high deception scores so primary trust dimensions reflect the severity of the verdict.
- **Executive Summary Grammar Bug Fix (`viewer.html`)**:
  - Repaired broken template string gap (`"identified . Readers"`) by introducing descriptive heuristic suspicion fallbacks when `findings` array is empty on an elevated suspicion score.
- **Itemized Findings Fallback & Zero-Count Defense**:
  - Replaced false "✓ No Violations Detected" status on elevated suspicion reports with an informative card explaining heuristic and aggregate signal derivation.
- **UI & Layout Integrity (`web/credence.report/styles.css` & `viewer.html`)**:
  - Replaced rigid tab padding and hidden overflow in `.tabs-nav` with responsive spacing, `flex-shrink: 0`, and styled thin scrollbars, eliminating clipping on the `🔐 Cryptographic Proof` tab.
  - Fixed multi-line monospace wrapping for `Content SHA-256` in `.meta-table td.val` with `overflow-wrap: anywhere; word-break: break-all;` and ensured complete fallbacks for `SimHash-64`.
- **Enriched Web Catalog Export (`credence/germinate.py` & `reports.json`)**:
  - Updated `export_web_catalog()` to export complete record structures (including `content_sha256`, `simhash_64`, `suspicion_density`, `confidence_score`, `article_text`, and itemized `violations: [...]`), ensuring static hydration has zero data gaps.

### Documentation & Routing Fixes
- **Unified Master Documentation & Sovereign Blog Registry**:
  - Merged all 4 blog categories into the master `DOCS_REGISTRY` array in `app.js`, resolving an edge case where standalone `BLOG_REGISTRY` entries failed to resolve in `loadDocument()`.
  - Fixed blog routing fallback in `loadDocument` so unresolved routes default to the flagship case study (`blog/conflict-of-pun-terest.md`) instead of falling back to the last technical reference specification (`docs/invariants.md`).
- **Relative Asset Links Audit**:
  - Repaired 27 relative image paths to vector assets (`assets/tui/*.svg`) across tutorials, walkthroughs, and integrations.
- **Shift-Left Automated Integrity Tests**:
  - Enhanced `test_docs_registry_parity` in `tests/test_docs_integrity.py` to assert that all 109 document and blog IDs in `DOCS_REGISTRY` map to distinct paths and resolve cleanly.
  - Added `test_web_reports_json_schema_completeness`, `test_web_viewer_heuristic_suspicion_safeguards`, and `test_web_viewer_css_tab_and_hash_integrity` to `tests/test_web.py`.

## [1.15.0] - 2026-08-19

### Observability & Operator Workstation
- **Credence Node & Mesh Health, Telemetry & Scored Pages Dashboard**:
  - **First-Person Node Operator View ("My Node at a Glance")**: Prominent hero status panel answering the 4 fundamental operator questions: *What is my server doing?* (runtime, memory RSS vs 850 MB ceiling, token headroom), *How many articles have I processed?* (lifetime & today counts, average suspicion score $\overline{S}$, verbatim grounding $G=1.00$), *What connections do I maintain in the mesh?* (active peers, seed connectivity, $3f+1$ Byzantine safety margin), and *What compute savings has my node realized?* (tokens and USD avoided via BitTorrent work-sharing).
  - **Zero-Build Web Dashboard (`web/credence.nexus/dashboard.html`)**: Interactive vanilla HTML5/ES Modules dashboard with 5 modular tabs (**Overview, Sources & Domains, Categories & Rules, P2P Mesh Swarm, SRE & Telemetry**), live endpoint switcher (`Local Node` $\leftrightarrow$ `Custom Node` $\leftrightarrow$ `Demo Swarm`), and configurable auto-refresh polling (Off, 1s, 3s, 5s, 10s).
  - **Terminal CLI Workstation (`credence stats`)**: Full-featured CLI command rendering operator summary panels, SRE telemetry tables, and recent audit tickers, with `--breakdown` for publisher domain trust bands and content category distributions, `--watch` for continuous live terminal monitoring, and `--json` for machine-readable JSON exports.
  - **Textual TUI Workstation Telemetry**: Integrated real-time node activity, BitTorrent compute savings odometers, and SRE percentile gauges into the full-screen terminal IDE.
  - **FastMCP 2.0 & REST Protocol Parity**: Registered FastMCP tool `credence_get_mesh_stats` and resource `credence://mesh/stats`, alongside REST routes `GET /api/v1/mesh/stats` and `GET /api/mesh/stats`.
  - **New Blueprint & Sovereign Engineering Essay**:
    - **Technical Blueprint (`docs/blueprints/node-and-mesh-telemetry-dashboard.md`)**: Complete architectural specification for node operator observability, metric aggregation formulas, and zero-build web dashboards.
    - **Engineering Essay (`blog/real-time-mesh-observability.md`)**: Sovereign design philosophy for observing decentralized epistemic swarms without centralized cloud loggers or SaaS telemetry.
  - **Automated Test Gate (`tests/test_dashboard.py`)**: 100% automated test coverage across metric aggregations, REST API schemas, FastMCP tool/resource serialization, CLI execution, and zero-npm web asset integrity.

### Performance & Compute Plane
- **Cloud Run Scale-to-Zero Container Cold Start Optimization (81.2% Faster)**:
  - **Dynamic Startup CPU Boost (`startup_cpu_boost = true`)**: Enabled Google Cloud Run v2 Startup CPU Boost to allocate 2–4 vCPUs during container boot, halving CPU-bound CPython AST parsing and module import evaluation at $0.00 idle cost.
  - **Direct Virtualenv Execution**: Eliminated Poetry CLI process wrapper overhead (~1,000ms) by putting `/app/.venv/bin` in `PATH` and invoking `credence serve` directly.
  - **Build-Time Bytecode Precompilation (`compileall`)**: Precompiled all `.py` files to `.pyc` during Docker build and removed `PYTHONDONTWRITEBYTECODE=1` in production container images to eliminate runtime AST compilation.
  - **Dynamic Lazy Import Deferral**: Deferred top-level imports of heavy scraping and reasoning subtrees (`trafilatura`, `dateparser`, `playwright`, `DualCaptureResult`, `ExtractedContent`, `audit_url`, `evaluate_snapshot`, `BayesianConsensusAggregator`) into tool handlers, dropping core server module import latency by 49% (from 2,860ms to 1,460ms).
  - **Aggressive HTTP Readiness Probing**: Configured 2-second HTTP probe against `/health` with a 1-second initial delay, cutting probe detection lag from up to 10s down to ~1.5–2.0s.
  - **Execution Environment Gen 2**: Enforced Second Generation execution environment for dedicated Linux kernel performance and faster filesystem paging.

### Documentation & User Experience
- **Collapsible Sidebar Navigation (`credence-docs`)**:
  - Upgraded documentation portal navigation to semantic HTML5 `<details class="sidebar-group">` with custom animated chevrons, category item count badges, and `localStorage` state persistence across the 15 categories and 84 documents.
  - Added smart active auto-expansion: automatically expands the category containing the current document while keeping others neatly tucked.
  - Added intelligent search expansion: typing in `#doc-search` automatically reveals all matching categories and collapses non-matching ones.
  - Added a "Toggle All" quick toolbar button for expanding or collapsing all categories with one click.
- **Documentation Freshness Audit & Version Provenance Badges**:
  - Audited all 107 Markdown documents in `docs/` and `blog/` to ensure zero obsolete flags, model names, or deprecated commands.
  - Enriched all documentation frontmatter with `since_version`, `verified_version: "v1.15.0"`, and `last_verified: "2026-08-19"`.
  - Added visual provenance badges to `.doc-metadata-bar` in `app.js` and `styles.css` rendering glowing `✅ Verified in v1.15.0` and `📦 Added in vX.X.X` tags with audit date tooltips.
  - Added automated test assertion in `test_docs_integrity.py` (`test_all_markdown_files_valid_frontmatter`) to ensure all future documentation maintains `since_version` and `verified_version` fields.
- **New Operational Blueprints & Engineering Essays**:
  - **Cloud Run Scale-to-Zero Blueprint (`docs/blueprints/cloudrun-scale-to-zero-cold-start-optimization.md`)**: Comprehensive technical guide detailing the 5-pillar serverless cold start framework, microVM allocation, import graphs, and performance metrics.
  - **Taming the 10-Second Cold Start Essay (`blog/taming-the-10-second-cold-start-scale-to-zero.md`)**: Forensic teardown of Python serverless boot bottlenecks, unmasking the silent Poetry tax, and unlocking sub-2.5s scale-to-zero cold starts.
  - Updated `deployment-cloudrun.md`, `topic-index.md`, and `cloudrun-ops` operational skill.

### Knowledge Governance & Invariant Scalability Architecture
- **3-Tier Invariant Scalability Framework**:
  - Restructured `AGENTS.md` into high-density **Tier 0 Universal Core Invariants (P0 Non-Negotiables)** (<800 tokens, 62% token reduction), eliminating cognitive oatmeal and attention dilution.
  - Stratified subsystem-specific runbooks into **Tier 1 Progressive Subsystem Skills** (`.agents/skills/`), loading playbooks dynamically on-demand.
  - Shifted mechanical syntax, version parity, and formatting rules into **Tier 2 Shift-Left Automated Integrity Tests** (`tests/test_docs_integrity.py`), executing in <0.3s during `just check`.
  - Maintained canonical reference catalog and mathematical proofs in **Tier 3 Reference Specifications** (`docs/invariants.md`).
- **New Blueprint & Engineering Essay**:
  - **Invariant Scalability Blueprint (`docs/blueprints/invariant-scalability-and-knowledge-governance.md`)**: Architectural blueprint detailing the 3-tier hierarchy, cognitive failure modes of flat rulebooks, and token budget governance.
  - **Scaling Invariants Without Prompt Bloat Essay (`blog/scaling-system-invariants-without-prompt-bloat.md`)**: Engineering essay exploring attention dilution in AI coding agents and shift-left deterministic test gates.
  - Updated `AGENTS.md` across all 4 ecosystem repositories, `.agents/skills/knowledge-governance/SKILL.md`, and master `docs/topic-index.md`.

## [1.14.1] - 2026-08-19

### Added
- **New Showcase Articles & Operational Handbooks**:
  - **CI/CD Acceleration Post-Mortem (`blog/from-860mb-to-2mb-sub-40s-cicd-pipeline.md`)**: Forensic breakdown of unmocked socket timeouts, 99.7% build upload reduction, and `pytest-xdist` parallelization.
  - **Pipeline & Build Optimization Handbook (`docs/operations/pipeline-and-build-optimization.md`)**: Comprehensive operational reference for workstation tuning, Docker BuildKit caching, and Cloud Build concurrency.
  - **The 3-Plane Sovereign Architecture (`blog/the-three-plane-architecture.md`)**: In-depth essay on decoupling Cloudflare Edge (zero-npm), Cloud Run Compute (scale-to-zero), and Terraform Infrastructure for $0.00 idle cost.
  - **Swarm Rendezvous Hashing (`docs/mesh-engineering/rendezvous-hashing-feed-partitioning.md`)**: Mathematical and protocol guide to Highest Random Weight (HRW) Rendezvous Hashing (`compute_feed_affinity`) and 92.3% compute savings.
  - **Zero-Touch Node Germination (`docs/protocols/zero-touch-germination-and-swarm-ignition.md`)**: Autonomous node lifecycle, Ed25519 identity minting, genesis inoculation at $0.00 token cost, and burst auditing.
  - **DEI & Sourcing Forensics Blueprint (`docs/blueprints/domain-epistemic-index-and-sourcing-forensics.md`)**: Mathematical formulas for composite $DEI$, 5 standardized Trust Bands, and 4 Forensic Sourcing Ratios ($R_{\text{byline}}$, $R_{\text{single}}$, $R_{\text{COI}}$, $ASI$).
- **Search Registry & Topic Index Synchronization**:
  - Registered all new guides in `DOCS_REGISTRY` and `BLOG_REGISTRY` in `app.js` with comprehensive keyword arrays for instant `/` search.
  - Synchronized master `docs/topic-index.md` and `docs/sitemap.md` across the ecosystem.
- **Knowledge Governance & System Invariants**:
  - Added semantic version tag verification invariant, build context payload exclusion invariant (<5MB), and shell pipefail stream safety invariants to `AGENTS.md` and `.agents/skills/cloudrun-ops/SKILL.md`.

## [1.14.0] - 2026-08-19

### Optimized & Accelerated
- **Ecosystem CI/CD & Pipeline Acceleration (Lint ➔ Test ➔ Build ➔ Deploy)**:
  - **Pytest Parallelization (`pytest-xdist`)**: Integrated `pytest -n auto` to execute hermetic unit tests concurrently across CPU cores, reducing test suite duration by **65%** (from 81s down to 28s).
  - **Feed Pre-Flight Network Timeout Elimination**: Mocked `fetch_and_parse_feed` in CLI test suites to remove an unmocked 10.7-second live HTTP socket timeout.
  - **Concurrent Mesh Cluster Lifecycle**: Replaced sequential relay lifecycle loops with `asyncio.gather` for parallel WebSocket server startup and teardown.
  - **Build Context & Upload Reduction (99.4% lighter)**: Configured `.dockerignore` and `.gcloudignore` to drop upload payload and Docker build context from **861 MB down to 2.1 MB**.
  - **Lean Production Containers**: Configured `Dockerfile` to build runtime containers using `poetry install --without dev` and BuildKit cache mounts.
  - **Concurrent Cloud Build & CI/CD**: Parallelized quality and test gates in `cloudbuild.yaml` with `waitFor: ['-']`, pruned unneeded Playwright browser downloads from unit CI jobs, and optimized `just tf validate` with cached `.terraform` state inspection.

## [1.13.0] - 2026-08-19

### Added
- **Ecosystem Master Sitemap (`docs/sitemap.md`)**:
  - Comprehensive visual and categorical directory indexing all 5 sovereign domains (`credence.run`, `docs.credence.run`, `blog.credence.run`, `credence.report`, `credence.nexus`, `credence.foundation`), 12 zero-build interactive playgrounds, 38 system invariants, 17 investigative essays, and 72 documentation guides.
  - Registered in `DOCS_REGISTRY` in `app.js` with instant search keywords and Mermaid ecosystem relationship map.
- **Cross-Domain Unified Header Navigation (`.credence-nav`)**:
  - Harmonized navigation header across all 5 domains with instant links to Home, Docs, Playgrounds, Blog, Reports, Nexus, Foundation, Sitemap, and GitHub.
- **Rich 4-Column Ecosystem Footer (`.credence-footer`)**:
  - Implemented 4-column structured footer layout (Sovereign Domains, Interactive & Tools, Knowledge & Proofs, Governance & Source) across all 5 domain web entrypoints and dynamically appended to documentation articles.
- **Automated Regression Prevention Suites**:
  - Added `test_sitemap_integrity_and_route_coverage` in `test_docs_integrity.py` to assert 100% sitemap route coverage.
  - Added `test_cross_domain_consistent_navigation_and_footers` in `test_docs_rendering.py` to audit live header navigation, footer structure, and static domain templates.

## [1.12.5] - 2026-08-19

### Changed
- **Taxonomy Rule Explorer Redesign & Complete Rule Catalog**:
  - Replaced the cramped, dual-scrolling table in Widget 6 of `docs/playground.md` with an expansive, responsive **Rule Card List** adhering to Invariant 38 (Zero Scrollbars & Natural Document Flow).
  - Expanded the rule database from 9 mock samples to all **46 authentic taxonomy rules** across SPJ Journalistic Ethics (12), IEP Logical Fallacies (21), Deceptive UI Patterns (9), Financial Disclosures (1), Medical Claims (1), Election Integrity (1), and Governance Conflicts (1).
  - Added multi-dimensional filtering (Catalog Chips + Severity Dropdown + Real-Time Search) with 8-card pagination and 1-click canonical URI copying.
  - Replaced `<textarea readonly>` in Widget 11 (ClaimReview Generator) with an auto-height preformatted `<pre>` container.

## [1.12.4] - 2026-08-19

### Fixed
- **Inline HTML Tag Preservation in Markdown Parser**:
  - Enhanced `formatInline` in `app.js` to mask and preserve valid inline HTML tags (`<a>`, `<span>`, `<code>`, `<mark>`, etc.) before HTML entity escaping, preventing literal tag leaks in custom callout boxes (e.g. `<a href="...">` and `<code>` in the live verification channels card).
  - Formatted live verification link channels in `blog/conflict-of-pun-terest.md` as clean single-line blocks.
  - Added regression test `test_no_raw_html_tag_leaks` targeting `blog/conflict-of-pun-terest` and verifying zero leaked `&lt;a href` tags.

## [1.12.3] - 2026-08-18

### Fixed
- **Balanced-Brace LaTeX Parser & Full Symbol Expansion**:
  - Replaced regular expression-based fraction matching in `formatMath` (`app.js`) with an iterative balanced-brace recursive parser, properly handling nested subscripts (e.g. `\frac{N_{named}}{N_{total}}` $\to$ `(N₍named₎ / N₍total₎)`).
  - Added support for `\mathbb{R}` ($\to \mathbb{R}$), `\mathbb{I}` ($\to \mathbb{I}$), `\min`, `\max`, `\tau`, `\leftarrow`, `\rightarrow`, `\leftrightarrow`, `\parallel` ($\to \parallel$), `\overline`, and `\pmod`.
  - Added escaped curly set braces (`\{...\} ` $\to$ `{...}`) and graceful fallback filtering for any unknown raw LaTeX backslashes.
  - Verified site-wide zero math errors across all 98 documentation pages in headless Chromium via Playwright.
- **Zero Scrollbars on Attestation Receipts**:
  - Replaced the scrollable `<textarea>` with an auto-height preformatted `<pre>` element for canonical RFC 8785 attestation JSON receipts.

## [1.12.2] - 2026-08-18

### Changed
- **Eliminated Nested Vertical Scrollbars & Enhanced Document Layout**:
  - Restructured `blog/conflict-of-pun-terest.md` to follow a clean, human-first progression from high-level civic context and aggregate DEI profile up front down to deep-dive forensic pillar evidence and interactive simulators.
  - Removed cramped `max-height: 560px` and inner vertical scrolling from `.article-preview-pane` in `styles.css` so DOM article previews expand naturally.
  - Replaced the fixed raw attestation receipt textarea with an expandable `<details>` accordion section, preventing multi-scrollbar clutter in the forensic workbench.
- **Enhanced Zero-Build Mathematical Typography & LaTeX Parser**:
  - Expanded `formatMath` in `app.js` with operators and formatting cleanups (`\cdot`, `\land`, `\lor`, `\implies`, `\iff`, `\quad`, `\qquad`, `\sqrt`, `\bar`, `\hat`, `\mathbf`, `\mathrm`, `\subset`, `\subseteq`, `\forall`, `\exists`, `\infty`).
  - Simplified and standardized mathematical formulas for the Domain Epistemic Index ($DEI$) and Sourcing Ratios ($R_{\text{byline}}$, $R_{\text{COI}}$, $ASI$, $R_{\text{single}}$) with full variable definitions.

## [1.12.1] - 2026-08-18

### Added
- **Rich Interactive Publisher Analytics Dashboard**:
  - Replaced static ASCII formatting with a high-contrast, responsive glassmorphic publisher profile card on `blog.credence.run` and `docs.credence.run`.
  - Added dual-mode tab switcher toggling seamlessly between **Visual Dashboard** and **Raw Canonical ASCII / JSON** views.
  - Added visual Domain Epistemic Index (DEI) score meter with interactive 4-zone spectrum track and real-time position marker.
  - Added interactive progress meters for the 4 primary forensic ratios: Byline Transparency ($R_{\text{byline}}$), Single-Source Blotter Reliance ($R_{\text{single}}$), Conflict of Interest Exposure ($R_{\text{COI}}$), and Advertorial Separation Index ($ASI$).
  - Added interactive codified rule violation rows for `SPJ-3.3`, `AST-1.1`, `SPJ-3.1`, `DEC-1.4`, and `SPJ-1.1` with frequency badges and direct catalog links.
- **Exhaustive Epistemic Data Interpretation Guide**:
  - Added comprehensive educational section *"How to Read & Interpret Credence Epistemic Data"* explaining structural journalistic ethics vs. binary fact-checking.
  - Detailed mathematical derivations and real-world interpretations of the Domain Epistemic Index (DEI), trust bands, and forensic sourcing ratios.
  - Clarified Suspicion Score calibration ($S \in [0, 100]$) and the Zero-Hallucination Grounding Invariant ($G=1.00$) with exact DOM quotation proofs.
- **Live Continuous Monitoring & Anti-Cherry-Picking Channels**:
  - Added live real-time verification section with links to live publisher analytics on `credence.report`, production REST API endpoints (`GET /api/analytics/publisher/inmaricopa.com`), FastMCP dynamic resources (`credence://analytics/publisher/inmaricopa.com`), and CLI verification commands.

## [1.12.0] - 2026-08-18

### Added
- **Aggregate Public Publisher Analytics & Longitudinal Trend Visualization**:
  - Implemented `get_publisher_analytics(session, domain)` and `list_all_publishers_summary(session)` in `credence/subjects/analytics.py`.
  - Added composite **Domain Epistemic Index ($DEI$)**, 5 standardized Trust Bands (`HIGH_INTEGRITY`, `RELIABLE`, `MIXED`, `POOR`, `DECEPTIVE`), and **Forensic Sourcing Ratios**:
    - **Byline Transparency Ratio ($R_{\text{byline}}$)**: Proportion of published articles containing verified human bylines.
    - **Single-Source Reliance Ratio ($R_{\text{single}}$)**: Frequency of articles relying on a single uncorroborated press release (`SPJ-1.1`, `SPJ-1.2`).
    - **Conflict Disclosure Rate ($R_{\text{COI}}$)**: Rate of explicit conflict of interest disclosures for municipal/commercial coverage (`SPJ-3.1`, `SPJ-3.2`).
    - **Advertorial Separation Index ($ASI$)**: Separation metric isolating disguised native advertorials (`SPJ-3.3`, `DEC-1.4`, `AST-1.1`).
  - Added monthly longitudinal trend buckets (`period_label`, `audits_count`, `avg_suspicion`, `avg_dei`, `violations_count`).
- **Universal 4-Way Interface Parity for Publisher Analytics**:
  - **FastMCP 2.0 Tools & Resources**: Added tool `credence_get_publisher_analytics` and live resources `credence://analytics/publishers` and `credence://analytics/publisher/{domain}`.
  - **Starlette REST API Gateway**: Added endpoints `GET /api/analytics/publishers` and `GET /api/analytics/publisher/{domain:path}` with CORS support.
  - **CLI Workstation**: Added `credence rankings outlet <domain>` terminal dashboard and `credence export-analytics <domain> --format [json|csv] -o <file>`.
  - **Zero-Build Web UI**: Added interactive **Publisher Analytics & Trends** tab on `credence.report/viewer.html` with zero-build inline SVG trendline charts and 1-click clipboard export.
- **InMaricopa Exurban Civic News Monopoly Case Study & Interactive Forensics Workbench**:
  - Sowed `https://inmaricopa.com/feed/` into preset feed catalogs (`PRESET_FEED_CATALOGS["regional-civic"]`).
  - Created hermetic benchmark test suite `tests/test_inmaricopa_casestudy.py` validating the 4 forensic case study pillars ($R_{\text{COI}}$, $ASI$, $R_{\text{multi-source}}$, and $DEI$).
  - Published editorial investigative whitepaper `blog/conflict-of-pun-terest.md` (*"Conflict of Pun-terest: 347 Reasons Why Maricopa's Publisher-Politician Problem Fails the Epistemic Smell Test"*).
  - Embedded **Interactive Forensic Epistemic Workbench** with 5 real article presets, clickable verbatim grounding highlights, dynamic reform simulator sliders, and RFC 8785 Ed25519 canonical receipt downloads.
- **Sovereign Blog Categorization & Prominent Playgrounds**:
  - Reorganized sovereign blog into 4 distinct thematic tracks (*Investigative Case Studies & Field Forensics*, *Consensus Mathematics & Game Theory*, *Agentic Architecture & Sovereign AI*, and *Homelab Ops & Infrastructure*).
  - Promoted *Conflict of Pun-terest* to the pinned #1 featured landing dispatch on `blog.credence.run`.
  - Surfaced *Interactive Playgrounds* prominently across docs navigation, sidebar, topic index, and landing pages.

## [1.11.0] - 2026-08-18

### Added
- **Interactive Zero-Build Playground Overhaul (12 Live Simulators)**:
  - Expanded in-browser zero-build simulator suite to 12 fully interactive tools running 100% client-side with zero backend dependencies:
    - **4 New Interactive Simulators**:
      - *The Galileo Rule Consensus Engine Simulator*: Interactive Sybil cartel defense demonstrating how domain-weighted medians and $G=1.00$ grounded evidence protect consensus truth against ungrounded bot swarms.
      - *In-Browser Epistemic Heuristic Text Scanner*: Live headline and copy parser that detects clickbait hooks, ungrounded superlatives, fake urgency, and weasel attributions in real time with color-coded highlighted spans.
      - *Schema.org `ClaimReview` & RFC 8785 Receipt Generator*: Live form outputting Google Search-ready ClaimReview JSON-LD and signed `.credence.json` canonical envelopes with 1-click clipboard copy and file download.
      - *Token Governor & 30% Headroom Circuit Breaker*: Interactive quota gauge simulating token burn and visual state transitions into `$0.00` offline heuristic preservation mode.
    - **Upgraded & Polished Existing Widgets (1–8)**:
      - *13-Node Mesh Gossip*: Clickable nodes with real-time **Node Inspector Card** ($Q_i$, peer link topology).
      - *SimHash-64 & Bit-Diff Matrix*: Graphical **64-Bit Differential Grid** rendering 64 color-coded tiles (green for match, red for flip) with 3 scenario presets.
      - *Verbatim Grounding Tester ($G=1.00$)*: Live DOM text preview highlighting matching substrings in glowing cyan, with an "Inject Paraphrase" test button.
      - *Saturation Curve Calculator*: Interactive **SVG Calibration Curve Plot** ($y = 100(1-e^{-x/12})$) with crosshairs dynamically tracking slider adjustments.
      - *WebCrypto Verifier*: Added "Tamper Payload" button to demonstrate instant cryptographic signature rejection.
      - *Taxonomy Explorer*: Added domain filter chips (`All`, `SPJ Journalism`, `IEP Fallacies`, `Deceptive UI`, `Domain Specific`).
      - *Multi-Model Comparator*: Added adjustable Thinking Token Budget slider (0 to 16,384 tokens).
      - *Feed Sifter Simulator*: Added "Investigative Feed" vs "Astroturfing Pivot ($H < 0.30$)" presets with immediate quarantine alerts.
- **Documentation Progressive Disclosure & Anti-Firehose Architecture**:
  - Completely redesigned `credence.run` web landing page and `credence/README.md` to eliminate cognitive overload, Greek formula firehoses ($Q_i, E_i$), and internal enum constants on first-contact surfaces.
  - Introduced human-first value propositions, 30-second interactive terminal quickstarts, and plain-English explanations of the 4 Pillars of Grounded Truth.
  - Overhauled documentation gateway (`docs/intro.md`) with a "Choose Your Path" matrix and streamlined 3-step quickstart (`docs/quickstart.md`).
- **Master Concept Directory & Topic Index ("No Marble Left in the Oatmeal")**:
  - Published master Topic Index & Quick Reference cheat sheet (`docs/topic-index.md`) categorizing all CLI subcommands, configuration settings, AI integration configs, cost profiles, taxonomy catalogs, math proofs, and self-hosting runbooks.
  - Added "Next Steps & Related Marbles" cross-navigation footers across core documentation pages.
- **Client-Side Multi-Term Search Engine in `app.js`**:
  - Added rich `keywords` and 1-line `desc` metadata to every registered guide in `DOCS_REGISTRY`.
  - Upgraded `setupSearch()` to search across titles, descriptions, categories, and keywords simultaneously with multi-term query matching and automatic suppression of empty category headers.
- **Knowledge Governance & System Invariants**:
  - Added the **Documentation Progressive Disclosure & Search Indexing (Anti-Firehose & Anti-Oatmeal)** Invariant to `AGENTS.md` across all 4 ecosystem repositories.
  - Expanded `knowledge-governance/SKILL.md` with the 5-level progressive disclosure hierarchy and concept searchability checklist.

## [1.10.0] - 2026-08-18

### Added
- **Dual-Tier SRE Observability & Discord Webhook Integration**:
  - Implemented the **"Guy in His Basement" Easy Mode** (`monitoring_tier = "simple"`, default):
    - 3 Essential Failure Guardrails: Service Outage (global HTTP `/health` uptime probe), 5xx Error Spikes ($>5$ in 5m), and Container Memory Pressure ($>85\%$ RAM).
    - First-class Discord & Powercord incoming webhook integration (`discord_webhook_url`) using native GCP `webhook_tokenauth` channels.
    - Automated budget alert integration at 50%, 80%, and 100% of the $15.00/mo cap.
  - Implemented the **Advanced Production Tier** (`monitoring_tier = "advanced"`):
    - Log-based error metric (`credence_error_logs`), P95 request latency degradation alert ($>5000\text{ms}$), CPU saturation alert ($>90\%$), and Cloud Scheduler feed publisher failure monitor.
  - Upgraded SRE Telemetry Dashboard with multi-chart visual grid.
- **Interface Telemetry Loopback Protocol (ITLP-v1)**:
  - Added thread-safe in-memory `ServerTelemetryTracker` aggregating rolling 5-minute request distributions (Total, 2xx, 3xx, 4xx, 5xx), memory consumption (`resource.getrusage`), and latency percentiles.
  - Added Starlette `TelemetryMiddleware` and enriched `/health` and `/api/health` REST endpoints with real-time telemetry and active alert diagnostics.
  - Added FastMCP 2.0 tool `credence_get_health_status` and resource `credence://node/health` for agent self-awareness.
  - Added Terminal CLI commands `credence health` and `credence alerts` with Rich diagnostic panels.
  - Upgraded Textual TUI with live Header Alert Status Badge (`🟢 Healthy` / `🟡 High Memory` / `🔴 ⚠️ 5xx Spike Detected`) and dedicated `🚨 Ops & Alerts` tab (Key `8`).
- **Comprehensive Documentation & Published Articles**:
  - Featured Blog Essay: *"Interface Telemetry Loopback: Closing the Circuit Between Cloud SRE, Local TUIs, and AI Agents"*.
  - Blog Essay: *"Basement Ops: Zero-Bloat Cloud Monitoring, Discord Webhooks & TUI Telemetry for Sovereign Nodes"*.
  - Protocol Specification: `ITLP-v1` (*Interface Telemetry Loopback Protocol*).
  - Hands-On Tutorial: `Tutorial 13: Dual-Tier Cloud Monitoring, Discord Webhooks & Interface Telemetry`.
  - Updated GCP Cloud Run Deployment Guides.

## [1.9.0] - 2026-08-18

### Added
- **Two-Phase Epistemic Leaderboard, Sovereign Mesh Merit & Closed-Loop Network Routing**:
  - Implemented **Phase 1 (Sovereign Mesh Node Merit)**:
    - 5-level Epistemic Tier progression (`SPROUT` $\to$ `SIFTER` $\to$ `AUDITOR` $\to$ `SPECIALIST` $\to$ `ROOT_ANCHOR`) rooted in cryptographic merit and empirical domain expertise.
    - 8 cryptographically verifiable Epistemic Merit Badges (`sprout_node`, `sifter_pioneer`, `verified_auditor`, `domain_specialist`, `philanthropic_relay`, `root_seed_candidate`, `galileo_pioneer`, `sybil_shield`).
    - Shields.io-compatible dynamic SVG badge generator (`generate_svg_badge`) and publisher trust badges (`generate_publisher_svg_badge`).
    - 24-hour operator maintenance grace period with smooth half-life uptime decay ($\tau=24\text{h}$).
    - 4-level deterministic tie-breaking (Metric Score $\to$ Tokens Seeded $\to$ First Seen $\to$ Public Key Hex).
    - Multi-category leaderboards (`quality`, `subjects`, `philanthropy`, `galileo`, `teams`).
    - Closed-loop network routing with 4 Traffic Shaping Classes (`FAST_LANE` = 500 msgs/s, `STANDARD` = 50 msgs/s, `CHOKED` = 1 msg/s, `QUARANTINED` = 0 msgs/s).
    - Rate-limiting, /24 subnet clustering to prevent Sybil collusion, and zero-cost attestation caching gate (`should_adopt_attestation`).
  - Implemented **Phase 2 (Global Web Epistemic Intelligence)**:
    - Domain Epistemic Index ($DEI$) calculator with trust banding (`HIGH_INTEGRITY`, `RELIABLE`, `MIXED`, `LOW_INTEGRITY`, `DECEPTIVE`).
    - Domain Rankings: Epistemic Honor Roll (most trusted domains) vs Deception Hotlist (Wall of Shame) vs Astroturf Detection Alerts.
    - Top 10 Violated Rules Aggregator across all audited snapshot violations with representative grounded excerpts.
    - Macro Global Epistemic Weather Barometer and Category Integrity Dials.
    - Community Verification Bounties for breaking and unaudited wire stories.
  - **Universal 4-Surface Integration Parity**:
    - **CLI**: `credence leaderboard`, `credence merit`, `credence badge export`, `credence rankings`, `credence bounties`.
    - **FastMCP 2.0**: 6 tools (`credence_get_leaderboard`, `credence_get_node_merit`, `credence_get_domain_rankings`, `credence_get_taxonomy_analytics`, `credence_get_epistemic_weather`, `credence_get_bounties`) and 7 resources (`credence://leaderboard/...`, `credence://merit/...`, `credence://rankings/...`, `credence://weather/...`, `credence://bounties`).
    - **Textual TUI**: New `🏆 Leaderboard` tab (`tab_leaderboard`) with dual-panel mesh rankings, local merit profile, and unlocked badges.
    - **Zero-Build Web UI**: Interactive multi-tab leaderboards and SVG badge embedder on `credence.nexus`, plus DEI Honor Roll/Wall of Shame on `credence.report`.
    - **Justfile**: Added `just leaderboard`, `just merit`, `just rankings`, `just weather`.
  - **Hermetic Testing**: Added 5 dedicated test suites with 100% network-free pass (`test_merit_edge_cases.py`, `test_merit_and_leaderboards.py`, `test_adversarial_gamification.py`, `test_web_analytics.py`, `test_leaderboard_interfaces.py`).

## [1.8.0] - 2026-08-18

### Added
- **Cloud Run Deployment Hardening, Multi-Plane Operations & Parameterized Justfile**:
  - Refactored `Justfile` into canonical parameterized recipe families (`preflight [tool]`, `test [suite]`, `serve [transport]`, `gcp [action]`, `edge [action]`, `pipeline [action]`, `tf [action]`, `deploy [target]`) with automated toolchain prerequisites (`(preflight "gcloud")`, `(preflight "wrangler")`, `(preflight "gh")`, `(preflight "terraform")`).
  - Added dedicated Google Cloud Run deployment workflow (`.github/workflows/deploy-backend.yml`) with Workload Identity Federation support, automated health verification, and clear fallback skip notices when secrets are unconfigured.
  - Aligned `cloudbuild.yaml` and Terraform Cloud Run service definitions (`gcr.io/credence-prod-505902/credence-server:latest`) with 1Gi memory limits for headless browser stability.
  - Upgraded lifespan auto-germination in `credence/server/app.py` to non-blocking background execution, ensuring instant sub-100ms HTTP readiness on cold boot.
  - Added high-leverage operator workflows: `just check` (6-step pre-commit QA gate in <90s), `just ignite` (zero-touch dev onboarding), `just doctor` (multi-plane health diagnostic across Agent, Compute, Edge, and Infra planes), and `just gcp probe` / `just gcp germinate`.
  - Upgraded Cloud Run deployment to live serving revision `00005-dn7` with 100% green health probes and remote Miracle-Gro germination verification.
- **Knowledge Governance & Progressive Skills Architecture (`/remember`)**:
  - Implemented `knowledge-governance` skill (`.agents/skills/knowledge-governance/SKILL.md`) enforcing the 4-tier knowledge taxonomy and preventing attention dilution in `AGENTS.md`.
  - Implemented `cloudrun-ops` skill (`.agents/skills/cloudrun-ops/SKILL.md`) extracting multi-step GCP Cloud Run deployment and rollback runbooks into on-demand progressive disclosure.
  - Pruned and distilled `AGENTS.md` across all ecosystem repositories into a crisp, high-density invariant contract (<1,000 tokens) with a clean progressive skills index.
  - Updated agent configuration to mandate explicit declaration of the target Semantic Version about to be released when presenting walkthroughs.

## [1.7.0] - 2026-08-18

### Added
- **Automated Textual TUI Vector Exporter & Documentation Integration**:
  - Built automated headless SVG export engine (`tools/export_tui_assets.py` & `just generate-tui-assets`) generating 11 vector terminal captures across all 7 tabs, modal dialogs, and 3 view modes (`Rich`, `Compact`, `Raw JSON`).
  - Added native zero-build Markdown `![alt](url)` image parser in `app.js` and responsive elevated styling in `styles.css`.
  - Upgraded all 4 feature walkthroughs (`01-auditing-webpages-and-text.md`, `02-zero-trust-feed-sifting.md`, `03-p2p-mesh-consensus.md`, `04-morning-digest-briefings.md`) with rich **📟 Textual TUI Workstation** tabs, step-by-step keybinding instructions, and embedded vector SVGs.
  - Completely overhauled the TUI Workstation Deep Dive guide (`docs/integrations/tui-workstation.md`) with layout anatomy diagrams, global keybinding tables, and 4-way view mode comparison tabs.
- **Mermaid Diagram Audit, High-Density Replacements & Accessibility Elevation**:
  - Audited all 83 Mermaid diagrams across the ecosystem, pruning 10 low-information/filler flowcharts and replacing them with high-density structured components (Comparison Matrices, Adversarial Threat Cards, Governance Indexes, and Action Tables).
  - Built a framed diagram window display engine (`.mermaid-window`, `.mermaid-window-header`, `.window-dot`) with semantic ARIA roles.
  - Enforced strict **WCAG 2.1 AA/AAA anti-light-on-light contrast rules** (`fill: #f8fafc !important;` on `#0f172a`/`#1e293b` slate with amber-guarded sequence notes).
  - Added accessible 2px offset `:focus-visible` glow rings across all interactive controls.

## [1.6.0] - 2026-08-18

### Added
- **Autonomous Node Germination & Miracle-Gro Ignition Engine (`credence/germinate.py`)**:
  - Implemented `credence germinate` (and `just germinate`) providing a 5-step rapid node ignition lifecycle:
    - **Phase 1: Epistemic Genesis**: Verifies or generates local Ed25519 identity keypair.
    - **Phase 2: Peer Mesh Inoculation**: Imports signed Genesis seed attestations (`genesis_attestations.json`) with Ed25519 signature and taxonomy verification at **$0.00 token cost**.
    - **Phase 3: Soil Preparation**: Sows 24 preset categorized feed subscriptions across 4 tiers with Rendezvous hashing affinity.
    - **Phase 4: Miracle-Gro Sifting Burst**: Evaluates novel articles and produces signed local attestations within governor headroom limits.
    - Phase 5: Web Hydration: Auto-exports `reports.json` for immediate Zero-Build Web UI parity.
  - Added dedicated CLI command with botanical Rich progress tree rendering (`🌱`, `🔑`, `🌐`, `💧`, `⚡`, `🌳`) and telemetry summary table.
  - Added Starlette `POST /api/germinate` REST API endpoint and zero-touch background auto-germination on blank node startup.
  - Added Genesis Attestation Pack (`web/credence.nexus/genesis_attestations.json`).
  - Added hermetic unit test suite (`tests/test_germinate.py`).
- **Swarm Rendezvous Partitioning & 13-Node Mesh Hardening**:
  - Implemented Highest Random Weight (HRW) feed affinity sorting (`compute_feed_affinity`) in Miracle-Gro burst, preventing swarm dogpiling across concurrent nodes.
  - Implemented atomic commit/rollback sub-transactions in seeding and Genesis inoculation, eliminating multi-node database race conditions.
  - Added `test_13_node_concurrent_swarm_germination_and_mesh_cross_adoption` to `tests/test_mesh_cluster.py`.
- **New Documentation & Sovereign Dispatches**:
  - **Engineering Guide**: `docs/mesh-engineering/featherweight-swarm-testing.md` (Low-resource 13-node simulation in <150MB RAM).
  - **Blog Dispatch**: `blog/testing-13-node-swarms-on-a-raspberry-pi.md` (The Featherweight Mesh Architecture on edge hardware).
  - **Tutorial 11**: `docs/tutorials/11-autonomous-node-germination-and-swarm-ignition.md` (Hands-on cold-start guide).
  - **Blog Dispatch**: `blog/miracle-gro-for-truth-nodes.md` (Architectural essay on solving the Cold-Start Ghost Town problem).
  - **Protocol Specification**: `docs/protocols/node-germination-lifecycle.md` (Formal mathematical specification of 5-phase germination & HRW partitioning).
- **Unified CI/CD Deployment Pipeline & CLI Visibility**:
  - Added automated Cloudflare Worker Edge deployment workflow (`.github/workflows/deploy-edge.yml`) on push to `main` (`web/**`).
  - Added single-command deployment recipes in `Justfile`: `just deploy-edge`, `just deploy-backend`, and `just deploy-all`.
  - Added terminal-native pipeline and edge observability recipes: `just pipeline-status`, `just pipeline-watch`, `just edge-status`, `just edge-logs`, and `just edge-login`.
  - Formalized the 3 Delivery Planes (Edge Plane, Compute Plane, Infra Plane) in documentation and ecosystem invariants (`AGENTS.md`).

## [1.5.2] - 2026-08-18

### Added
- **Autonomous Epistemic Feed Sifter & Real-Time Ingestion Bridge**:
  - **Live Feed Ingestion Execution (`credence/feeds/worker.py`)**:
    - Wired novel article discovery directly to `audit_url` evaluation pipeline, creating `SnapshotRecord`, `AuditRecord`, and `ViolationRecord` entities in SQLite upon discovery.
    - Added auto-bootstrapping of preset feed subscriptions if subscription catalog is empty.
  - **Unified Starlette Server with REST API Gateway (`credence/server/app.py` & `credence/cli/main.py`)**:
    - Expanded server runtime to combine FastMCP 2.0 SSE transport with Starlette REST API endpoints:
      - `GET /health` & `GET /api/health`: Service health and version status.
      - `GET /api/reports`: Paginated, categorized query endpoint (`recent`, `best`, `worst`, `satire`, `random`).
      - `GET /api/reports/{identifier}`: Reconstitutes full `AuditReport` entity with snapshot metadata and itemized violations from SQLite.
      - `POST /api/audit`: Live on-demand evaluation endpoint for arbitrary target URLs.
      - `GET /api/sifter/status`: Real-time telemetry on active feed subscriptions, discovered articles, audited counts, and token savings.
      - `POST /api/sifter/cycle`: Trigger immediate sifting pass.
      - `GET /api/feeds/stream`: Stream recent discovered feed items.
    - Added `--sifter` flag to `credence serve` and ASGI lifespan management for background `SifterDaemon`.
    - Added `--once` flag to `credence sifter` for single-cycle execution in cron or batch environments.
    - Added `credence export-catalog` CLI subcommand exporting SQLite database state to static `reports.json` catalog.
  - **Cloudflare Worker Edge Router REST Proxying (`web/_worker.js`)**:
    - Added transparent reverse proxying for `/api/*` and `/health` requests across all hosted domains to Google Cloud Run backend with full CORS headers.
  - **Zero-Build Web UI Dynamic Auto-Discovery (`credence.report/viewer.html` & `index.html`)**:
    - Implemented dynamic API base detection auto-switching between local `http://localhost:8000` during local development and `/api` on production.
    - Added async dynamic corpus fetching from `/api/reports`, falling back gracefully to static `reports.json` and embedded scenarios.
    - Connected live on-demand URL auditing directly in search/inspect inputs with animated status feedback.
    - Added live feed audits stream container to `index.html`.
  - **Zero-GCP Portability & Seed Automation**:
    - Added `just seed-reports`, `just serve-sifter`, `just sifter-once`, and `just export-catalog` recipes.
    - Documented 100% self-hosted, air-gapped local execution without commercial cloud lock-in in `docs/portability/multi-cloud-deployment.md`.

## [1.5.1] - 2026-08-18

### Added
- **Multi-Display Mode Switcher & Machine-Ingestible Options across 4 Interfaces**:
  - **Zero-Build Web UI (`credence.report/viewer.html`)**:
    - Implemented 3-way Display Mode Switcher (`[🧠 Human]`, `[⚡ Compact]`, `[🤖 Machine (JSON)]`) with URL query parameter sync (`?view=human|compact|raw`).
    - Added `[⚡ Compact]` view: dense single-screen epistemic breakdown with quick-scan verdict and tabular findings.
    - Added `[🤖 Machine (JSON)]` view: full-width canonical RFC 8785 JSON inspector with pretty/minified formatting toggle and 1-click cURL API snippet.
    - Embedded dynamic Schema.org `ClaimReview` JSON-LD into DOM `<head>` on every report render for autonomous AI agent scraping and search engine crawler ingestion.
  - **Rich Terminal CLI (`credence/cli/main.py`)**:
    - Added universal `--format {human,compact,json,ndjson,tsv}` flag across `credence audit`, `credence lookup`, and `credence report`.
    - Compact format outputs concise score, density, confidence, and single-line findings; NDJSON outputs newline-delimited JSON stream; TSV outputs tab-separated tabular data for pipeline scripting.
  - **FastMCP 2.0 Server (`credence/server/app.py`)**:
    - Added `credence://reports/{identifier}/compact` resource providing token-efficient LLM briefings.
    - Added `credence://reports/{identifier}/raw` resource returning raw signed RFC 8785 JSON attestations.
    - Enhanced `credence_get_audit` tool with `format` parameter supporting `human`, `compact`, `json`, `ndjson`, and `tsv`.
  - **Textual TUI Workstation (`credence/tui/app.py`)**:
    - Added `v` keyboard shortcut to cycle live inspector view modes between Rich Human Executive Briefing, Compact Dense Summary, and Raw JSON Attestation.
- **Categorical Epistemic Audit Discovery & Stream Explorer**:
  - **Zero-Build Web UI (`credence.report/index.html` & `viewer.html`)**:
    - Added Quick Discovery Toolbar with filter pills (`Recent`, `Surprise Me (Random)`, `Top Clean 0–15`, `Most Flagged 70+`, `Satire Showcase`).
    - Built slide-down Discovery Drawer (`#discovery-drawer`) rendering category cards for 1-click loading without needing a known URL or hash.
  - **Rich Terminal CLI (`credence/cli/main.py`)**:
    - Added `credence report browse [--category {recent,best,worst,satire,random}] [--limit N] [--format FMT] [--open]` subcommand.
    - Added discovery convenience flags to `credence lookup` (`--best`, `--worst`, `--satire`, `--random`).
  - **FastMCP 2.0 Server (`credence/server/app.py`)**:
    - Registered `credence_browse_audits` tool querying SQLite by category with configurable limits and formats.
    - Registered `credence://reports/explore/{category}` streaming resource.
  - **Textual TUI Workstation (`credence/tui/app.py`)**:
    - Added `r` keyboard shortcut to select and load a random audit report from local database history.

### Changed
- **Stacked Share & Export Layout (`credence.report/viewer.html`)**:
  - Replaced cramped 3-column horizontal export grid with full-width vertically stacked cards (`.export-stack`, `.export-card-stacked`) featuring horizontal action headers, 1-click copy buttons, and full-width syntax-highlighted previews for Markdown, RFC 8785 JSON, and SVG Trust Badges.

---

## [1.5.0] - 2026-08-18

### Added
- **Human-Centered Epistemic Report Viewer across 4 Interfaces**:
  - **Zero-Build Web UI (`credence.report/viewer.html`)**:
    - Built interactive in-context reading mode rendering snapshot article prose with color-coded highlight markers (`.hl-ethics`, `.hl-fallacy`, `.hl-deceptive`) and tooltip citations.
    - Added Executive Epistemic Briefing card with plain-English human takeaways and 3-signal indicators (Ethics, Logic, Deceptive Design).
    - Added 5 interactive tabs: Overview & Metrics, In-Context Reading Mode, Itemized Findings (with real-time search & domain filter chips), Cryptographic Proof (W3C WebCrypto Ed25519 validation), and Share & Export (1-click Markdown copier, JSON download, SVG trust badge).
    - Preserved 100% Zero-Build standard (vanilla HTML5, CSS Custom Properties, native ES Modules, zero npm dependencies).
  - **Textual TUI Workstation (`credence/tui/app.py`)**:
    - Built Dual-Pane Inspector Split: left pane for filterable specialist findings table and right pane for in-context cited excerpts, severity badges, and reasoning.
    - Added Executive Summary panel at the top of the inspector with human takeaways.
    - Added live search filter input updating findings dynamically on keystrokes.
    - Added keyboard shortcuts: `o` (open in web browser), `e` (export Markdown report to disk), and `f` (focus filter input).
  - **Rich Terminal CLI (`credence/cli/main.py`)**:
    - Prepend Executive Epistemic Briefing panel and visual Epistemic Trust Dimensions breakdown meters (`[████████████████████] Clean`).
    - Added `--open` browser flag to `credence audit` and `credence lookup` subcommands.
    - Added `credence report view <identifier> [--format {terminal,markdown,json}] [--open]` subcommand.
  - **FastMCP 2.0 Server (`credence/server/app.py`)**:
    - Added `format: str = "json"` (`json`, `markdown`, `human`) parameter to `credence_get_audit`.
    - Registered `credence://reports/{identifier}/human` resource returning conversational Markdown briefings.
    - Registered `explain_audit_report_prompt` prompt template instructing AI agents how to explain audit reports in plain English.
  - **FastMCP Text Evaluation Persistence**:
    - Persisted `SnapshotRecord`, `AuditRecord`, and `ViolationRecord` to SQLite with `text://inline` pseudo-URLs for all text evaluations to ensure cache lookup parity with live URL audits.
  - **Universal Invariant Codification**:
    - Codified *FastMCP Text Evaluation Persistence Invariant* and *Human-First In-Context Report Presentation Invariant* in `AGENTS.md`.

---

## [1.4.0] - 2026-08-18

### Added
- **Reusable Live Rotating & Mutating E2E Test Suite (`just test-live`)**:
  - Implemented `tests/e2e/live_corpus.py` Stratified Master Corpus with deterministic daily seed rotation (`YYYY-MM-DD` / `CREDENCE_LIVE_SEED`) across 5 epistemic categories (Reference, Satire, Wire News, Tech Media, Syndicated RSS).
  - Implemented `tests/e2e/test_live_rotating_suite.py` gauntlet testing CLI live audits, RSS feed quality ($F_j$), real-time dynamic article extraction, FastMCP 2.0 remote SSE tool invocation, and 13-node Watts-Strogatz P2P mesh BitTorrent work-sharing (92.3% compute savings) with Byzantine ungrounded smear slashing.
- **6-Tier Testing Strategy & Verification Architecture Documentation**:
  - Published comprehensive testing guide (`docs/protocols/testing-strategy.md` and `docs/testing-strategy.md`) detailing the 6 verification tiers, isolation guarantees, and operational test recipes.
- **Hands-On Tutorial 10: Running the Reusable Live Rotating E2E & Byzantine Mesh Gauntlet**:
  - Created step-by-step developer tutorial (`docs/tutorials/10-reusable-live-e2e-and-mesh-gauntlet.md`) for operating live seed mutation, dynamic feed sifting, and P2P mesh chaos testing.
- **Editorial Blog Essay: The 6-Tier Verification Pyramid**:
  - Published high-assurance testing essay (`blog/the-six-tier-pyramid-of-decentralized-truth.md`) exploring why static benchmarks fail in AI verification, how deterministic hashing prevents overfitting, and how zero-npm Playwright guarantees multi-decade stability.
- **Anti-Tampering & FastMCP SSE Resilience**:
  - Added anti-tampering assertions ensuring modifying signed audit fields causes Ed25519 verification rejection.
  - Added error-handling verification for invalid tool calls over remote FastMCP 2.0 SSE session streams.

- **Sovereign In-Repo Roadmap & Known Issues Backlog**:
  - Authored `docs/roadmap.md` and published to docs portal (`docs/roadmap.md`), establishing a local, in-tree Markdown source of truth for observed edge cases, live mitigations, and thematic future backlog items for autonomous AI agents.
- **Crawler Resilience & Syndicated Date Parsing**:
  - Added multi-format epoch timestamp fallback (seconds & milliseconds) to `credence/feeds/parser.py` date extraction.
  - Hardened Playwright browser context in `credence/ingestion/snapshot.py` with standard locale and transient network retry fallback.

### Fixed
- **Engine Resilience & Bug Fixes**:
  - Persisted `evaluation_method` in `AuditRecord` SQLModel and added SQLite automatic schema migration in `init_db()`.
  - Refined XML entity expansion regex in `safe_parse_xml` to strictly match `<!DOCTYPE` and `<!ENTITY>` declarations without false-flagging text containing "system".
  - Added `NullPool` and active event loop binding to async SQLite engine to eliminate event loop closure leaks across sequential tests.
  - Converted Playwright live rendering test suite to native `async_playwright` with zero event loop thread pollution.
  - Improved satire detection regexes in `credence/ingestion/extractor.py` to be attribute-order agnostic for modern hydration DOMs.

---

## [1.3.0] - 2026-08-18

### Added
- **36 Invariants Reference Catalog & Deep Linking**:
  - Expanded `docs/invariants.md` to 36 machine-verifiable invariants across 4 pillars with individual DOM IDs (`#invariant-1` to `#invariant-36`) and pillar architecture flowcharts.
  - Implemented sub-anchor routing in `app.js` with smooth auto-scrolling and glowing cyan highlighting.
  - Systematically linked all invariant mentions across all 74 catalog documents.
  - Added automated static integrity tests (`test_all_invariant_link_anchors_exist`) and Playwright browser tests (`test_invariant_deep_linking_and_scrolling`).
- **Rich Frontmatter Metadata & Zero-Build Faceted Search Engine**:
  - Standardized frontmatter metadata schema (`tags`, `interfaces`, `invariants`, `difficulty`, `read_time`).
  - Added interactive top-of-article metadata badge rows for rapid jumping to related interfaces and invariants.
  - Added keyboard search shortcuts (`/` or `Ctrl+K` to focus, `Esc` to clear) and interactive sidebar filter pills (**All**, **Invariants**, **Agentic**, **FastMCP**, **Tutorials**).
- **Dedicated "Agentic Engineering & Antigravity Workflows" Documentation Category**:
  - **[01. Antigravity Pair-Programming](agentic/01-antigravity-pair-programming-paradigm.md)**: Research phase, Planning Mode, background task orchestration, reactive messaging, and "Mk1 Eyeball" human gating.
  - **[02. /learn & Invariant Synthesis](agentic/02-continuous-learning-and-invariant-synthesis.md)**: Codifying post-mortems and edge-case discoveries into machine-verifiable rules in `AGENTS.md` and automated tests.
  - **[03. Hermetic Testing & Zero-npm](agentic/03-hermetic-testing-and-zero-npm-guardrails.md)**: In-memory SQLite fixtures, Playwright DOM/SVG geometry contracts, and Zero-npm longevity.
  - **[04. Multi-Model Pareto & Token Governor](agentic/04-multi-model-pareto-and-token-governance.md)**: Gemini 3.7 Flash 4k thinking token sweet spot ($0.075/1M), 30% offline circuit breakers, and prompt boundary defense.
  - **[05. FastMCP & 4-Way Parity](agentic/05-fastmcp-dual-transport-and-four-way-parity.md)**: Dual stdio/SSE FastMCP 2.0 transports, reverse proxy security, and 4-way synchronous interface parity.
  - **[Blog Essay: Architecting Sovereign AI with Google Antigravity](../blog/architecting-sovereign-ai-with-google-antigravity.md)**: High-assurance agentic engineering narrative.
- **Formalized Milestone Completion & Multi-Repo Git Push Lifecycle**:
  - Codified the 5-step milestone completion protocol: Present Walkthrough $\to$ Request "Mk1 Eyeball" Approval $\to$ Changelog & Version Sync $\to$ Multi-Repo Push (`just push-all`) $\to$ `/learn` Retrospective.

---

## [1.2.0] - 2026-08-18

### Added
- **GCP-Style Tabbed Interface Switching (`:::tabs` / `=== Tab Name`)**:
  - Implemented zero-build, accessible, dark glassmorphism tabbed container components in `app.js` and `styles.css` matching Google Cloud Platform documentation ergonomics.
  - Added semantic WAI-ARIA tab contracts (`role="tablist"`, `role="tab"`, `role="tabpanel"`) and animated active cyan indicator styling.
  - Retained clipboard copy button integration inside individual tabbed code blocks.
- **Global Cross-Document Preference Persistence (`localStorage`)**:
  - Automatically persists user-selected interface modality (**CLI**, **FastMCP 2.0**, **Python SDK**, **Zero-Build Web UI**, or **Textual TUI**) to `localStorage`.
  - As users navigate across documentation and walkthrough pages, matching tab groups automatically switch to the preferred interface with smart fuzzy matching.
- **4 New Comprehensive Feature Walkthrough Articles**:
  - **[Feature Walkthrough 01: Webpage & Prose Epistemic Auditing](walkthroughs/01-auditing-webpages-and-text.md)**: Multi-interface guide for auditing URLs and raw text against SPJ, IEP fallacies, and deceptive UI patterns.
  - **[Feature Walkthrough 02: Zero-Trust Feed Autodiscovery & Sifting](walkthroughs/02-zero-trust-feed-sifting.md)**: End-to-end guide for dynamic feed discovery, pre-flight topic entropy audits, and background sifter daemons.
  - **[Feature Walkthrough 03: P2P Mesh Gossip & Bayesian Consensus](walkthroughs/03-p2p-mesh-consensus.md)**: Complete guide to node identity generation, Watts-Strogatz peering, and Galileo Rule weighted medians.
  - **[Feature Walkthrough 04: Daily Morning Epistemic Briefings](walkthroughs/04-morning-digest-briefings.md)**: Compiling 24-hour executive intelligence briefings, Markdown newsletters, and FastMCP dynamic streams.
- **Documentation-Wide Visual Density & Anti-Wall-of-Text Overhaul**:
  - Added 22 new Mermaid architecture and sequence flowcharts, 18 comparison tables, and 25 styled callouts across 28 articles.
  - 100% of all 68 documentation and blog articles now satisfy the $\ge 2.0$ visuals per 500 words invariant.
- **Automated Tab Persistence & Navigation Regression Tests**:
  - Added `test_tabbed_interface_switching_and_persistence` in `tests/test_docs_rendering.py` validating tab switching, active panel swaps, `localStorage` saves, and multi-page persistence.

---

## [1.1.1] - 2026-08-18

### Added
- **Zero-Build Mermaid.js Engine Integration**: Vendored standalone zero-build Mermaid v10.9.1 engine (`assets/mermaid.min.js`) into `credence-docs/` and `credence/web/assets/`, enabling native SVG rendering for all 24+ architecture, protocol sequence, and mesh topology diagrams.
- **Dark Aesthetic Diagram Theme**: Configured dark palette (`#0d121f` container, `#38bdf8` cyan glow borders, `#f8fafc` typography) matching the Credence design system.
- **Copy to Clipboard Buttons**: Added animated one-click copy buttons and uppercase language tags (`BASH`, `PYTHON`, `YAML`, `JSON`, `TEXT`) across all fenced code blocks.
- **GitHub Alert Callouts Styling**: Added distinctive dark glassmorphism containers and icons for `> [!NOTE]`, `> [!TIP]`, `> [!IMPORTANT]`, `> [!WARNING]`, and `> [!CAUTION]`.
- **Automated Live Rendering Test Suite**: Created `tests/test_docs_rendering.py` with Playwright + headless Chromium verifying zero unrendered Mermaid diagrams, zero raw HTML tag leaks, full interactivity across all 8 playground widgets, and 0 console errors across all documentation pages.
- **Extended Static Integrity Suite**: Updated `tests/test_docs_integrity.py` with static Mermaid syntax validation and complete DOM element coverage for all 8 playground widgets.

### Fixed
- **Markdown Block Parsing Precedence**: Overhauled `parseMarkdown` in `app.js` to prioritize code block fences before HTML tag inspection, eliminating raw HTML tag leaks (`&lt;/div&gt;`, `&lt;textarea&gt;`) inside code samples and interactive widgets.
- **LaTeX Math & Currency Formatting**: Corrected regex evaluation ordering in `formatMath` to prevent operator prefix collisions (`\left` transforming to `≤ft`) and unescaped currency strings (`\$18,291.00`).
- **Interactive Playground Layouts**: Enhanced `.interactive-widget` container styling in `styles.css` with responsive flexbox layouts and real-time state feedback across all 8 simulator widgets.
- **Content Security Policy Alignment**: Updated `index.html` CSP `connect-src` to permit Cloudflare Web Analytics beacons (`cloudflareinsights.com`).

---

## [1.1.0] - 2026-08-18

### Added
- **Zero-Trust Dynamic Feed Discovery**: Zero-dependency HTML `<link rel="alternate">` parser and well-known endpoint prober (`discover_feed_endpoints`) for autonomous RSS 2.0, Atom 1.0, and JSON Feed discovery without brittle static whitelists.
- **Pre-Flight Forensic Audit & Shannon Topic Entropy ($H_{\text{topic}}$)**: Pre-ingestion forensic auditor calculating Shannon entropy penalized by top-token concentration ratio ($C_{\text{top3}}$) to mathematically detect commercial takeovers, sponsored native ads, and astroturfing pivots (The "Pizza Hut Problem").
- **Dynamic Feed Quality Scoring ($F_j$) & Autonomous Eviction**: 4-factor composite feed health index ($F_j = 0.35(1 - \bar{S}/100) + 0.25G + 0.20H + 0.20T$) with automated probation ($<0.70$) and mesh-wide eviction quarantine ($<0.40$).
- **Real-Time Feed Sifter Daemon**: Background async sifter daemon with jitter scheduling, conditional HTTP 304 caching, and Rendezvous Hashing (HRW) P2P mesh work-sharing yielding 92.3% compute savings at $0.00 token cost.
- **Morning Epistemic Digest Briefing Engine**: Automated daily briefings aggregating the past 24 hours of evaluated coverage into Clean Journalism, Rhetorical Fallacies, Deceptive Flags, Satire Alerts, and Compute Savings metrics.
- **Universal 4-Interface Synchronous Parity**:
  - **CLI**: Added `feed discover`, `feed inspect`, `feed health`, `feed bootstrap-presets`, `sifter`, and `digest`.
  - **FastMCP 2.0**: Added `credence_discover_feeds`, `credence_inspect_feed_health`, `credence_generate_digest` tools and `credence://digest/morning` resource.
  - **Textual TUI**: Added Morning Digest tab (`tab_digest`) and live dynamic quality ranking table columns.
  - **Zero-Build Web UI**: Added Section 8 interactive Feed Quality & Astroturfing Simulator in `docs/playground.md`.
- **Tutorial 09 & Sovereign Blog Essay**: Published [Tutorial 09: Zero-Trust Feed Sifter & Morning Digest](tutorials/09-zero-trust-feed-sifter-digest.md) and [The Pizza Hut Problem & Topic Entropy](../blog/the-pizza-hut-problem.md).
- **Cloudflare Multi-Domain Edge Hardening & Performance**:
  - Provisioned **HTTP/3 (QUIC)**, **Early Hints (103)**, and **0-RTT connection resumption** across all 4 production zones (`credence.run`, `credence.nexus`, `credence.foundation`, `credence.report`).
  - Strict SSL/TLS enforcement, automatic HTTPS rewrites, and zero-latency P2P SRV routing via Terraform IaC ([`terraform/cloudflare.tf`](https://github.com/artibyrd/credence/blob/main/terraform/cloudflare.tf)).
  - AI Crawler policy governance with unhindered coding assistant access (Claude Desktop, Cursor, Antigravity) and zero-build edge routing.
- **Architectural Boundary Blueprint & Municipal Governance Catalog**:
  - Published [Managing Customizations vs. Core Upstream](operations/customizations-and-upstream-sovereignty.md) establishing strict 4-tier boundaries between Upstream Core, Gitignored Database State, Local Overlays, and Sovereign Deployments.
  - Added universal [Local News & Municipal Governance](https://github.com/artibyrd/credence/blob/main/credence/subjects/catalogs/municipal_governance.yaml) semantic subject catalog (`journalism.news.municipal_governance`) with conflict-of-interest detection rubrics.

---

## [1.0.1] - 2026-08-17

### Added
- **Multi-Cloud Production Deployment**: Provisioned and live-verified GCP Cloud Run v2 (`credence-server`) and Cloudflare multi-domain edge routing.
- **FastMCP 2.0 Live SSE Endpoint**: Real-time Server-Sent Events streaming on `https://mcp.credence.run/sse` with session assignment and CORS preflight handling.
- **Zero-Build Multi-Domain Edge Router**: Cloudflare Worker (`_worker.js`) routing across `credence.run`, `credence.nexus`, `credence.foundation`, and `credence.report` with 0 npm dependencies.
- **Air-Gapped Genesis Root Key Ceremony**: Generated network root Ed25519 keypair and published canonical RFC 8785 signed `peers.json` and pinned `root.pub`.
- **Streamlined Operator Justfile Recipes**: Added `just gcp-build`, `just tf-plan`, `just tf-apply`, and `just seed-sync` for one-command deployment.
- **Hermetic Documentation Integrity Test Suite**: Added `tests/test_docs_integrity.py` validating 47 docs, 7 interactive widgets, and zero-npm compliance in <0.1s.
- **Platform Portability Specifications**: 5 comprehensive specifications for multi-model adapters (Claude 3.7 Sonnet, GPT-4o, DeepSeek-R1, local Ollama) and multi-cloud deployment (AWS, Azure, Hetzner, K8s).
- **Interactive Model Cost Comparator**: Section 7 in `docs/playground.md` for real-time model cost, latency, and sovereignty trade-off analysis.

### Changed
- **Hostname-Aware Dynamic Routing**: Decoupled `docs.credence.run` (technical documentation portal) and `blog.credence.run` (sovereign editorial publication) within a unified zero-build engine.
- **Token Safety Governor**: Updated model tiering to pin `gemini-3.7-flash` as primary reasoning engine across `BALANCED` and `ULTRA` profiles with thinking token budgets ($1,024 \dots 16,384$).

### Fixed
- **Transport Security Host Header Validation**: Configured `TransportSecuritySettings` on FastMCP SSE app to allow public domain proxies and Cloudflare CDN headers without `Invalid Host` rejections.
- **Asset Boundary Protection**: Configured `.assetsignore` and `binding = "ASSETS"` in `web/wrangler.toml` to prevent Cloudflare Worker build errors.

---

## [1.0.0] - 2026-08-17

### Added
- **Core Ingestion & Dual Capture**: Playwright Chromium headless engine and Trafilatura content extraction with memory-safe concurrency gates and SSRF defense.
- **Epistemic Scoring & Saturation Math**: 4-specialist evaluation pipeline (Truth, Harm, Fallacies, Deceptive Patterns) with exponential saturation scoring.
- **Verbatim Grounding Validator**: Whitespace-insensitive character-offset citation verification ($G=1.0$) with 50% slash penalty on hallucinated quotes.
- **P2P Mesh Network Engine**: 13-node Watts-Strogatz small-world gossip diffusion, Bayesian consensus aggregator, and Byzantine fault tolerance ($3f+1$).
- **The Galileo Rule**: Asymmetric evidence weighting preventing Sybil cartels from overriding verified domain authorities.
- **Zero-Build Web UI & Textual TUI**: Vanilla HTML5/ES modules web suite and interactive terminal workstation (`credence tui`).
- **Golden 12 Benchmark Suite**: Multi-profile cross-entropy and accuracy evaluation suite (`just benchmark`).
