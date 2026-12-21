# Release Lifecycle — Credence Project Overlay

Self-contained Credence release-lifecycle policy. Applies automatically on top of `release-lifecycle` when `antigravity-customizations` is installed, and serves as a standalone Credence release runbook on any agent harness.

---

## Overrides

- **PR & Live Dev Before Mk1 Eyeball:** Feature-branch commits, version sync (`just sync-version`), `just pr-create`, CI monitoring, live Dev probing, and emitting/appending `walkthrough.md` (visual-first `pr-brief` human review surface) are **prerequisites** to requesting Mk1 Eyeball—never pause before opening PRs and writing `walkthrough.md`. Mk1 Eyeball strictly gates `just pr-merge`, release tags, and production rollout.
- **Changelog & Roadmap Paths:** Canonical release records live in `credence-docs/docs/changelog.md` (with `## [X.Y.Z]` heading) and `credence-docs/docs/roadmap.md` (strictly forward-looking; completed items removed), NOT only in root `CHANGELOG.md` / `ROADMAP.md`.
- **Bare Semver Argument Format:** Always pass bare semver (`2.23.0`, without a leading `v`) to `just sync-version <version>` and `just release <version> "<msg>"` because `credence/just/release.just` prepends `v` to tags and manifest strings automatically.
- **3-Repo Topological Merge Order:** When merging a Credence PR triad into `main`, ALWAYS merge strictly in this order:
  1. `credence-docs` first (because `credence`'s `deploy-edge.yml` immediately clones `credence-docs/main` to publish Production Cloudflare Pages)
  2. `credence-agent` second
  3. `credence` third
  *(If `antigravity-customizations` also has upstream changes for the milestone, merge `antigravity-customizations` before the Credence triad.)*

---

## Extensions

### 1. 7-Manifest Synchronization & Ed25519 Attestations (`just sync-version`)
Add the `## [X.Y.Z]` section to `credence-docs/docs/changelog.md` **before** running `just sync-version <X.Y.Z>` so its built-in `test_ecosystem_version_parity` check and Ed25519 attestation signing succeed in one pass. Before staging a release PR or tagging a release, run `just sync-version <X.Y.Z>` (from `credence/`), which atomically synchronizes all 7 ecosystem manifests and re-signs documentation attestations:
1. `credence/pyproject.toml`
2. `credence/credence/__init__.py`
3. `credence-docs/app.js` (`CURRENT_ECOSYSTEM_VERSION`)
4. `credence/web/assets/credence-workstation.js` (`CREDENCE_VERSION`) & `credence-widget.js`
5. `credence-agent/plugin.json`
6. Multi-domain HTML version badges (`web/` + `credence-docs/`)
7. Open Graph cards (`og-card.svg` -> `og-card.png` rendered via `just render-assets`)
8. Change-scoped Ed25519 documentation attestations (`poetry run credence audit-docs --verify-changed --base main` -> merges only modified/verified files into `credence-docs/assets/attestations.json`, preserving untouched files' prior `verified_version` and receipts; sets `last_edited` only when a file's body `content_sha256` actually changed)

### 2. Branch-Scoped Docs Verification, Pre-PR QA, Staged PR Triad & Live Dev Verification Gate
Execute the full Credence workflow chain prior to requesting human Mk1 Eyeball sign-off (`inv-mk1-eyeball`):

```bash
# 1. Discover docs/blogs impacted by branch changes (+ resolved 4-tier fresh-reader personas)
just docs-impact

# 2. Update impacted docs/blogs and run calibrated fresh-reader passes

# 3. Sync standalone overlays if credence-agent/overrides/ changed
just sync-overlays

# 4. Synchronize all 7 version manifests & re-sign branch-edited docs/blogs
just sync-version <X.Y.Z>

# 5. Explicitly stamp any reviewed-unchanged impacted docs at the bumped version
just docs-verify docs/<reviewed-unchanged>.md

# 6. Full parallel pre-commit QA gate (lint, unit, docs, terraform, agent-check)
just check

# 7. Open staged PR triad with required [vX.Y.Z] <type>(<scope>): <summary> title upfront
#    (Note: validate-pr reads the pull_request event title payload; editing a title later via
#    gh pr edit does not refresh a rerun—pushing a new commit triggers a fresh synchronize check)
just pr-create "[vX.Y.Z] <type>(<scope>): <imperative summary>"

# 8. Monitor Dev CI/CD (deploy-dev.yml) and probe live Dev Cloud Run + Edge endpoints
just ci-watch
just cloud-probe credence-dev dev
```

- **Selective Full-Read Sweeps:** Never stamp untouched docs on routine feature or `/learn` PRs. Use `just docs-staleness` and the `docs-verification` skill to run selective, persona-calibrated Full-Read sweeps when desired, finishing with `poetry run credence audit-docs --verify-all --confirm-full-read`.

- **Playwright Live Dev Gate:** For any UI, documentation engine (`app.js`), or workstation change, run headless Playwright verification against live Dev (`https://dev.credence.run/docs/`, `https://dev.credence.run/`) asserting zero `pageerror` exceptions, substantive `#doc-content` rendering, and scrolled lazy-loaded `<img>` completeness before presenting `walkthrough.md`.
- **Cloudflare Secret Centralization:** `CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ACCOUNT_ID` live exclusively in `artibyrd/credence`. Pushing isolated commits to `credence-docs` requires dispatching `credence`'s Dev workflow to preview edge changes.
- **Push-and-Delegate CI/CD (Protected `main` Tag-Only Release):** Always run `just sync-version <X.Y.Z>` on the feature branch **before** opening/merging the PR triad (never post-merge on branch-protected `main`). After `just pr-merge`, switch to `main`, pull merged commits across all three repos, and run `just --yes release <X.Y.Z> "<msg>"`, which verifies clean synced trees, runs `just check`, tags `v<X.Y.Z>`, and pushes ONLY the `v<X.Y.Z>` tags in topological order (`credence-docs` -> `credence-agent` -> `credence`) so `credence`'s `release.yml` clones the matching `credence-docs` tag. Monitor with `gh run watch` instead of running manual local production deploys; when probing production docs, follow the canonical 301 redirect (`curl -sSL https://credence.run/docs/` -> `https://docs.credence.run/`).
- **Dev & Production Blog/Doc Probes:** On **Dev**, probe and link rendered pages via `https://dev.credence.run/blog/<slug>` (blogs) and `https://dev.credence.run/docs/<path>` (docs/cookbooks—never `docs.dev.credence.run` or `dev.docs.credence.run`), and explicitly list every newly added/refreshed Dev URL in both PR descriptions and `walkthrough.md`. On **Production**, probe live blog essays via their clean slug redirect (`curl -sSL https://docs.credence.run/blog/<slug>` -> `https://blog.credence.run/<slug>`, never `*.md` on `docs.credence.run`), API health via `https://credence.run/api/health`, and resealed static catalogs via `https://credence.report/reports.json` and `https://credence.nexus/genesis_attestations.json`.

### 3. Split `/learn` Delivery (Upstream `antigravity-customizations` + Credence Triad)
When a `/learn` retrospective produces approved learnings across both the upstream plugin suite and Credence:
1. **Upstream First (`antigravity-customizations`):** Cut a feature/fix branch in `antigravity-customizations`, verify zero Credence coupling and zero local paths, run its independent `just check` (`validate_customizations.py` + `unittest` + `agy plugin validate --strict`), push and open a standalone PR using standard conventional titles (never `[vX.Y.Z]` Credence triad tags and never routed through `just pr-create`), and merge it **first** after Mk1 Eyeball sign-off.
2. **Downstream Credence Triad Lean Patch (`vX.Y.Z+1`):** Apply Credence-specific `/learn` changes and prune any overlay lines graduated upstream, run `just sync-overlays`, `just check`, `just sync-version <X.Y.Z+1>`, open the staged PR triad via `just pr-create` (cross-linking the upstream PR), verify Dev, get Mk1 Eyeball sign-off, merge (`just pr-merge`), and tag/release (`just release`).
3. **Upstream-Only Short-Circuit:** If all approved `/learn` items live in `antigravity-customizations` with zero Credence triad changes, ship the standalone upstream PR and skip a no-op Credence `vX.Y.Z+1` release.

### 4. Museum Invariant for Walkthrough & Plan Artifacts (`inv-artifact-curation`)
- Append new milestones (`# Milestone M+1: ...`) to `implementation_plan.md` and `walkthrough.md`; never overwrite earlier milestone history.

---

## Disabled / Not Applicable

- **Manual Local Production Deploys Post-Push:** Do not run `just cloud-deploy-prod` or `just edge-deploy` after pushing a release tag; GitHub Actions CI/CD handles authoritative production deployments.
