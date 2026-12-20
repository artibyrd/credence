# PR Brief — Credence Project Overlay

Self-contained Credence pull-request titling, scoping, and review-brief policy. Applies automatically on top of `pr-brief` when `antigravity-customizations` is installed, and serves as a standalone Credence PR standard on any agent harness.

---

## Overrides

- **PR-Before-Mk1-Eyeball Rule (Mandatory Review Surface):** Never pause on a dirty working tree or unpushed feature branch to request Mk1 Eyeball review. Always commit verified changes on the feature branch, synchronize version manifests and docs, push and open the staged Triad PRs (`just pr-create`), watch GitHub Actions (`CI` + `deploy-dev.yml`) to green, verify live Dev endpoints, and emit or append `# Milestone M+1` to `walkthrough.md` (using the visual-first `pr-brief` human review surface) **before** requesting Mk1 Eyeball sign-off. PRs provide the digestible human review surface and exercise live Dev deployment; human approval gates **merging to `main`, release tagging, and production deployment**.
- **No Agent Self-Checking of Mk1 Eyeball Boxes:** Agents MUST NEVER edit the action-owned `Mk1 Eyeball Gate` sticky PR comment (`<!-- mk1-eyeball-gate -->`) to check (`[x]`) review boxes on the reviewer's behalf; only the human reviewer checks those boxes in GitHub before authorizing `just pr-merge`.
- **Mandatory Credence PR Title Format:** Every Credence pull request title MUST strictly follow:
  `[vX.Y.Z] <type>(<scope>): <imperative summary>`
  Example: `[v2.23.0] feat(governance): adopt skill overlay architecture and Gemini 4 models`
- **Allowed Commit & PR Types:** `feat`, `fix`, `docs`, `refactor`, `test`, `ci`, `chore`, `perf`.
- **Strict 6-Scope Taxonomy:** CI (`validate-pr`) and the local `commit-msg` hook (`credence-agent/scripts/install_hooks.py`) enforce exactly these 6 scopes:
  - `(governance)`: Invariant audits, skill/overlay updates, knowledge governance, policies.
  - `(forensics)`: Evidence extraction, DOM hashing, scrubber heuristics, parser guards.
  - `(mesh)`: P2P gossip, Watts-Strogatz clustering, consensus aggregation, Sybil defense.
  - `(crypto)`: Ed25519 signatures, RFC 8785 canonical JSON, node identity envelopes.
  - `(ui)`: Web workstations, CSS styling, components, TUI, CLI formatting.
  - `(ops)`: CI/CD workflows, Terraform, Cloud Run deployments, Dockerfiles, Justfiles.

---

## Extensions

### 1. Triad Lockstep PRs, Bidirectional Docs Review & Merge Order Callout
For cross-repo milestones touching `credence-docs`, `credence-agent`, and `credence`, prohibit single-repo PR dropouts on cross-plane features. Synchronize changes across all affected repos and perform bidirectional documentation review (`test_docs_schema_and_blueprint_staleness_guard`) whenever models, heuristics, or invariants change. Every PR description MUST include:
- **Triad PR Links:** Direct links to sibling PRs across all touched repos, plus an **Upstream Companion PR** link whenever a milestone or `/learn` pass also modifies `artibyrd/antigravity-customizations`.
- **Explicit Topological Merge Order:** `credence-docs` -> `credence-agent` -> `credence` (plus `antigravity-customizations` **first** if modified—keeping `antigravity-customizations` on standard conventional PR titles without `[vX.Y.Z]` triad tags and strictly free of Credence-specific prose or code).
- **Live Dev Verification Links (Explicit Per-Doc List):** Clickable links to the verified `deploy-dev.yml` Cloud Run health endpoint (`https://credence-dev-wukzqiyqbq-uc.a.run.app/health` and `https://dev.credence.run/api/health`), preview edge surfaces (`https://dev.credence.run/`, `https://dev.credence.run/docs/`), **and an explicit bulleted list of every Newly Added and Refreshed doc/blog linked directly to its rendered Dev URL** (`https://dev.credence.run/blog/<slug>` for blog essays, `https://dev.credence.run/docs/<path>` for docs/cookbooks/guides—never `docs.dev.credence.run`, `dev.docs.credence.run`, or raw `.md` files) in **both** the PR description and `walkthrough.md`.

### 2. Required Verification Checklist in PR Body
Include exact command outcomes for:
- `just check` (lint, hermetic unit tests, docs Gates 1–18, Terraform validate, `agent-check`)
- `just sync-overlays` / standalone overlay parity (if `credence-agent/overrides/` changed)
- `just check-models` (if model catalog, adapters, or cost profiles changed)
- `agy plugin validate --strict credence-agent` (when `agy` is installed)

---

## Disabled / Not Applicable

- None. All base `pr-brief` visual-first structure and Merge Danger callouts apply in full.
