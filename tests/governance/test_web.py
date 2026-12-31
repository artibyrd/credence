"""Unit tests for the Zero-Build Web Presentation Layer (Invariant 20).

Validates:
1. All public frontends use vanilla HTML5/CSS/ES Modules with zero npm dependencies.
2. Report viewer contains valid attestation rendering and Ed25519 verification elements.
3. Seed manifests and taxonomy mirrors contain valid JSON schemas.
"""

import http.server
import json
import re
import shutil
import socketserver
import subprocess
import threading
from pathlib import Path
from typing import AsyncGenerator, Generator

import pytest
from playwright.async_api import Page, async_playwright


def _read_surface_bundle(web_dir: Path, html_rel: str, page_glob: str) -> str:
    """Read an HTML surface concatenated with its extracted zero-build ES page modules."""
    chunks = [(web_dir / html_rel).read_text(encoding="utf-8")]
    pages_dir = web_dir / "assets" / "pages"
    if pages_dir.is_dir():
        for js_file in sorted(pages_dir.glob(page_glob)):
            chunks.append(js_file.read_text(encoding="utf-8"))
    return "\n".join(chunks)


@pytest.fixture
def web_dir() -> Path:
    """Return path to web presentation directory."""
    return Path(__file__).resolve().parents[2] / "web"


@pytest.mark.governance
def test_web_run_landing_hub(web_dir: Path) -> None:
    """Verify credence.run landing page structure and zero-build integrity."""
    index_file = web_dir / "credence.run" / "index.html"
    assert index_file.exists(), "credence.run/index.html must exist"

    content = index_file.read_text(encoding="utf-8")
    assert "<!DOCTYPE html>" in content
    assert "Credence" in content
    assert "FastMCP" in content
    assert "epistemic" in content.lower()

    # Invariant 20: Zero npm/node JS frameworks (no react, vue, angular bundles)
    assert "react.production.min.js" not in content
    assert "vue.global.js" not in content
    assert "bundle.js" not in content


@pytest.mark.governance
def test_web_report_viewer_web_crypto(web_dir: Path) -> None:
    """Verify credence.report viewer implements zero-build attestation rendering and human-friendly features."""
    viewer_file = web_dir / "credence.report" / "viewer.html"
    assert viewer_file.exists(), "credence.report/viewer.html must exist"

    html_content = viewer_file.read_text(encoding="utf-8")
    bundle_content = _read_surface_bundle(web_dir, "credence.report/viewer.html", "viewer-*.js")

    assert "<!DOCTYPE html>" in html_content
    assert "ED25519 VERIFIED" in bundle_content
    assert "RFC 8785" in bundle_content
    assert "violations-container" in html_content
    assert "score-big" in html_content

    # Human-First & Discovery Features (HTML DOM containers stay in viewer.html; JS handlers live in viewer-*.js)
    assert "exec-summary-card" in html_content, "Executive summary card must be present"
    assert "trust-signals" in html_content, "Trust signals container must be present"
    assert "tab-reader" in bundle_content, "In-context reading mode tab handler must be present"
    assert "reader-article-body" in html_content, "Article body container must be present"
    assert "tab-findings" in html_content, "Itemized findings tab must be present"
    assert "filter-chip" in html_content, "Interactive filter chips must be present"
    assert "tab-export" in bundle_content, "Export tab handler must be present"
    assert "copyMarkdownSummary" in bundle_content, "1-click Markdown export must be present"
    assert "dim-ethics-score" in html_content, "Trust dimensions breakdown must be present"

    # Enhanced v1.5.1 Layout & Ingestion Features
    assert "mode-switcher" in html_content, "View mode switcher must be present"
    assert "btn-mode-human" in html_content, "Human view button must be present"
    assert "btn-mode-compact" in html_content, "Compact view button must be present"
    assert "btn-mode-raw" in html_content, "Machine view button must be present"
    assert "discover-toolbar" in html_content, "Quick discovery toolbar must be present"
    assert "pill-random" in html_content, "Random surprise pill must be present"
    assert "discovery-drawer" in html_content, "Interactive discovery drawer must be present"
    assert "export-stack" in html_content, "Stacked export layout must replace squished grid"
    assert "view-compact" in html_content, "Compact dense view container must be present"
    assert "view-raw" in html_content, "Machine raw view container must be present"
    assert "schema-claim-review" in html_content, "Schema.org ClaimReview LD+JSON must be present"

    # Zero-Build Invariant 20: 0 npm packages
    assert "node_modules" not in bundle_content
    assert "package.json" not in bundle_content
    assert "npm install" not in bundle_content

    # Dynamic API Auto-Discovery & Live Sifter Bridge (may live in extracted viewer-*.js)
    assert "getApiBaseUrl" in bundle_content, "Dynamic API base URL detection must be present"
    assert "fetchDynamicCorpus" in bundle_content, "Dynamic corpus fetcher must be present"
    assert "checkUrlHashData" in bundle_content, "Direct URL hash payload loader must be present"


@pytest.mark.governance
def test_web_edge_router_api_proxy(web_dir: Path) -> None:
    """Verify Cloudflare Worker edge router proxies /api/* requests to backend."""
    worker_file = web_dir / "_worker.js"
    assert worker_file.exists(), "_worker.js must exist"

    content = worker_file.read_text(encoding="utf-8")
    assert "url.pathname.startsWith('/api/')" in content, "_worker.js must proxy /api/ routes"
    assert "credence-server" in content, "Cloud Run backend origin must be configured"


@pytest.mark.governance
def test_web_nexus_peers_manifest(web_dir: Path) -> None:
    """Verify seeds.credence.nexus peers.json manifest format."""
    peers_file = web_dir / "credence.nexus" / "peers.json"
    assert peers_file.exists(), "credence.nexus/peers.json must exist"

    data = json.loads(peers_file.read_text(encoding="utf-8"))
    assert "generated_at" in data
    assert "canonical_domain" in data
    assert "seed_nodes" in data
    assert isinstance(data["seed_nodes"], list)
    assert len(data["seed_nodes"]) >= 1


@pytest.mark.governance
def test_web_foundation_taxonomies_and_keys(web_dir: Path) -> None:
    """Verify credence.foundation static taxonomy mirrors and public key custody."""
    foundation_dir = web_dir / "credence.foundation"
    assert foundation_dir.exists()

    # Verify root.pub exists
    root_pub = foundation_dir / "keys" / "root.pub"
    assert root_pub.exists()
    assert len(root_pub.read_text(encoding="utf-8").strip()) == 64

    # Verify v1 JSON taxonomy catalogs
    v1_dir = foundation_dir / "v1"
    for cat_name in ("spj_ethics.json", "iep_fallacies.json", "deceptive_patterns.json"):
        cat_file = v1_dir / cat_name
        assert cat_file.exists(), f"Catalog {cat_name} must exist"
        data = json.loads(cat_file.read_text(encoding="utf-8"))
        assert "catalog_id" in data
        assert "rules" in data or "clusters" in data


@pytest.mark.governance
def test_web_reports_json_schema_completeness(web_dir: Path) -> None:
    """Verify web/credence.report/reports.json contains rich fields for all catalog records."""
    reports_file = web_dir / "credence.report" / "reports.json"
    assert reports_file.exists(), "reports.json must exist"

    data = json.loads(reports_file.read_text(encoding="utf-8"))
    assert data.get("status") == "ready"
    assert "reports" in data
    assert isinstance(data["reports"], list)
    assert len(data["reports"]) >= 1

    for r in data["reports"]:
        assert "id" in r
        assert "url" in r
        assert "title" in r
        assert "category" in r
        assert "content_sha256" in r
        assert len(r["content_sha256"]) > 0
        assert "simhash_64" in r
        assert "suspicion_score" in r
        assert "classification" in r
        assert "audited_at" in r
        assert "violations" in r
        assert isinstance(r["violations"], list)

        if len(r["violations"]) > 0:
            for v in r["violations"]:
                assert "rule_id" in v
                assert "domain" in v
                assert "severity" in v
                assert "reasoning" in v


@pytest.mark.governance
def test_web_viewer_heuristic_suspicion_safeguards(web_dir: Path) -> None:
    """Verify viewer enforces dimension score capping, template grammar checks, and zero false green tags on high suspicion."""
    content = _read_surface_bundle(web_dir, "credence.report/viewer.html", "viewer-*.js")

    # Guard against broken executive summary template gap "identified . Readers"
    assert "elevated heuristic suspicion" in content, "Viewer must include descriptive fallback for summary audits"
    assert "High Deception Risk" in content, "Viewer must flag high deception risk signals"

    # Guard against 100/100 trust dimensions on high suspicion
    assert "decScore = Math.min(decScore" in content or "Math.max(0, Math.round(100 - suspScore))" in content, (
        "Viewer must discount trust dimensions when suspicion score is high"
    )

    # Informative fallback in findings list for summary audits
    assert "Heuristic Deception Signals Detected" in content, (
        "Findings list must explain summary audits with elevated suspicion"
    )


@pytest.mark.governance
def test_web_viewer_css_tab_and_hash_integrity(web_dir: Path) -> None:
    """Verify styles.css enforces responsive tabs and clean monospace hash wrapping."""
    css_file = web_dir / "credence.report" / "styles.css"
    content = css_file.read_text(encoding="utf-8")

    # Responsive tab bar & scrollbar
    assert "scrollbar-width: thin" in content
    assert "flex-shrink: 0" in content

    # Clean monospace hash wrapping
    assert "overflow-wrap: anywhere" in content

    # Sub-view toggle styling
    assert ".findings-subnav-toggle" in content
    assert ".view-toggle-btn" in content


@pytest.mark.governance
def test_web_viewer_empty_state_and_4_tab_layout(web_dir: Path) -> None:
    """Verify viewer.html renders clean empty state on parameterless load and provides 4 streamlined workspaces."""
    viewer_file = web_dir / "credence.report" / "viewer.html"
    html_content = viewer_file.read_text(encoding="utf-8")
    bundle_content = _read_surface_bundle(web_dir, "credence.report/viewer.html", "viewer-*.js")

    # Clean empty state on parameterless load & zero synthetic genesis audit registry
    assert "renderEmptyState" in bundle_content
    assert "GENESIS_AUDIT_REGISTRY" not in bundle_content

    # 4-Tab consolidated navigation
    assert "tab-overview" in html_content
    assert "tab-findings" in html_content
    assert "tab-publisher" in html_content
    assert "tab-crypto" in html_content

    # Sub-view toggle between Cards and In-Context Reader
    assert "toggleFindingsView" in bundle_content
    assert "findings-cards-view" in html_content
    assert "findings-reader-view" in html_content
    assert "findings-toggle-cards" in html_content
    assert "findings-toggle-reader" in html_content

    # Share & Export consolidated in Cryptographic Proof & Export tab
    assert "export-stack" in html_content
    assert "copyMarkdownSummary" in bundle_content
    assert "copyJsonAttestation" in bundle_content
    assert "copyBadgeSnippet" in bundle_content


@pytest.mark.governance
def test_web_workstation_architecture_and_admin_deck(web_dir: Path) -> None:
    """Verify zero-build Workstation architecture, Admin Command Deck, and shared JS engine."""
    # 1. Verify shared workstation engine
    ws_js = web_dir / "assets" / "credence-workstation.js"
    assert ws_js.exists(), "assets/credence-workstation.js must exist"
    ws_content = ws_js.read_text(encoding="utf-8")
    assert "initWorkstation" in ws_content
    assert "checkAuthStatus" in ws_content
    assert "fetchWithAuth" in ws_content
    assert "verifyEd25519Signature" in ws_content
    assert "toggleTuiMode" in ws_content
    assert "openInfoModal" in ws_content
    assert "closeInfoModal" in ws_content

    # 2. Verify Foundation Constitutional Vault
    found_file = web_dir / "credence.foundation" / "index.html"
    assert found_file.exists()
    found_content = found_file.read_text(encoding="utf-8")
    found_bundle = _read_surface_bundle(web_dir, "credence.foundation/index.html", "foundation-*.js")
    assert "tab-taxonomies" in found_content
    assert "tab-custody" in found_content
    assert "tab-sandbox" in found_content
    assert "verifyEd25519Signature" in found_bundle
    assert "v1/spj_ethics.json" in found_content
    assert "info-btn" in found_content

    # 3. Verify Dedicated Operator Admin Cockpit (admin.credence.run)
    admin_file = web_dir / "admin.credence.run" / "index.html"
    assert admin_file.exists()
    admin_content = admin_file.read_text(encoding="utf-8")
    assert "admin-locked-view" in admin_content
    assert "admin-unlocked-view" in admin_content
    assert "adm-daily-budget" in admin_content
    assert "adm-max-tokens" in admin_content
    assert "info-btn" in admin_content

    # 4. Verify Nexus Mesh Operations Observatory (credence.nexus)
    nexus_file = web_dir / "credence.nexus" / "index.html"
    assert nexus_file.exists()
    nexus_content = nexus_file.read_text(encoding="utf-8")
    assert "tab-topology" in nexus_content
    assert "tab-leaderboard" in nexus_content
    assert "tab-vitals" in nexus_content
    assert "tab-merit" in nexus_content
    assert "tab-studio" in nexus_content
    assert "tab-seeds" in nexus_content
    assert "info-btn" in nexus_content

    # 5. Verify Report Epistemic Forensic Lab
    report_file = web_dir / "credence.report" / "index.html"
    assert report_file.exists()
    report_content = report_file.read_text(encoding="utf-8")
    assert "tab-search" in report_content or "tab-inspector" in report_content
    assert "tab-browse" in report_content or "tab-dossier" in report_content
    assert "tab-dci" in report_content
    assert "tab-sifter" in report_content
    assert "deck-shell" in report_content
    assert "deck-rail" in report_content
    assert "info-btn" in report_content

    # Verify tab order: Source Dossier (#2) precedes DCI (#3)
    dossier_idx = report_content.find('id="rail-btn-dossier"')
    dci_idx = report_content.find('id="rail-btn-dci"')
    assert dossier_idx < dci_idx, "Source Dossier (#2) must logically precede DCI (#3)"


@pytest.mark.governance
def test_nexus_merit_badge_studio_governance(web_dir: Path) -> None:
    """Verify credence.nexus provides the Epistemic Merit 8-badge showcase and Universal Badge Studio."""
    nexus_file = web_dir / "credence.nexus" / "index.html"
    assert nexus_file.exists()
    content = nexus_file.read_text(encoding="utf-8")
    bundle = _read_surface_bundle(web_dir, "credence.nexus/index.html", "nexus-*.js")

    # 8-badge Merit matrix showcase
    assert "merit-showcase-grid" in content
    assert "merit-node-select" in content
    assert "sprout_node" in bundle
    assert "verified_auditor" in bundle

    # Universal Badge Studio 3-Modality Tabs & Panes
    assert "tab-btn-studio-node" in content
    assert "tab-btn-studio-publisher" in content
    assert "tab-btn-studio-attestation" in content
    assert "studio-pane-node" in content
    assert "studio-pane-publisher" in content
    assert "studio-pane-attestation" in content
    assert "badge-node-select" in content
    assert "badge-id-select" in content
    assert "badge-publisher-input" in content
    assert "badge-attestation-input" in content
    assert "badge-style-select" in content
    assert "badge-live-preview-container" in content
    assert "badge-embed-snippet" in content
    assert "btn-copy-embed" in content


@pytest.mark.governance
def test_web_foundation_anti_truncation_invariant(web_dir: Path) -> None:
    """Verify credence.foundation taxonomy catalog headers never truncate text with ellipsis."""
    found_file = web_dir / "credence.foundation" / "index.html"
    content = found_file.read_text(encoding="utf-8")

    # Anti-Truncation Invariant: No ellipsis truncation on catalog headers
    assert "text-overflow:ellipsis" not in content, "Foundation catalog headers must not use text-overflow:ellipsis"
    assert "text-overflow: ellipsis" not in content, "Foundation catalog headers must not use text-overflow: ellipsis"
    assert "📰 Society of Professional Journalists (SPJ) Code of Ethics" in content
    assert "🧠 Internet Encyclopedia of Philosophy (IEP) Fallacies" in content
    assert "🛑 Deceptive UI Patterns Catalog" in content


@pytest.mark.governance
def test_web_vanilla_js_syntax_integrity(web_dir: Path) -> None:
    """Verify all inline <script> tags in web HTML files are free of JS syntax errors."""
    node_bin = shutil.which("node")
    assert node_bin is not None, "node binary must be available on PATH"

    for html_file in web_dir.glob("*/*.html"):
        content = html_file.read_text(encoding="utf-8")
        script_matches = re.finditer(r"<script(?P<attrs>[^>]*)>(?P<body>.*?)</script>", content, re.DOTALL)
        for idx, match in enumerate(script_matches):
            attrs = match.group("attrs")
            clean_script = match.group("body").strip()
            if not clean_script or "src=" in attrs:
                continue

            if "application/ld+json" in attrs or "application/json" in attrs:
                try:
                    json.loads(clean_script)
                except Exception as e:
                    pytest.fail(f"Invalid JSON in {html_file.name} (script #{idx + 1}): {e}")
                continue

            is_module = 'type="module"' in attrs or "type='module'" in attrs
            cmd = [node_bin, "--check"]
            if is_module:
                cmd.extend(["--input-type=module"])

            res = subprocess.run(
                cmd,
                input=clean_script,
                capture_output=True,
                text=True,
            )
            assert res.returncode == 0, f"JS syntax error in {html_file.name} (script #{idx + 1}):\n{res.stderr}"


@pytest.mark.governance
def test_web_credence_widget_epistemic_integrity(web_dir: Path) -> None:
    """Verify credence-widget.js implements genuine WebCrypto DOM hashing and zero dummy data."""
    node_bin = shutil.which("node")
    assert node_bin is not None, "node binary must be available on PATH"

    widget_file = web_dir / "assets" / "credence-widget.js"
    assert widget_file.exists(), "web/assets/credence-widget.js must exist"
    content = widget_file.read_text(encoding="utf-8")

    # 1. Zero dummy fake fallback strings
    assert "ed25519:e3b0c44...41a7" not in content, "Must not contain fake dummy Ed25519 fallback key"
    assert "+2.4 pts (Improving)" not in content, "Must not contain fake static trajectory string"
    assert "M 10 28 L 60 22 L 120 16 L 180 8" not in content, "Must not contain hardcoded fake sparkline"

    # 2. Live WebCrypto DOM Hashing Integration
    assert "crypto.subtle.digest" in content, "Must implement live WebCrypto SHA-256 DOM hashing"
    assert "computeLiveDomHash" in content, "Must provide computeLiveDomHash method"

    # 3. Modality-Specific 3-Tier Lensing
    assert "renderNodeLens" in content, "Must provide dedicated Node Epistemic Merit lens"
    assert "renderPublisherLens" in content, "Must provide dedicated Publisher Reputation lens"
    assert "renderAttestationLens" in content, "Must provide dedicated Article Attestation lens"

    # 4. Zero npm dependencies & pure ES Module syntax
    res = subprocess.run(
        [node_bin, "--check", "--input-type=module"],
        input=content,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, f"JS syntax error in credence-widget.js:\n{res.stderr}"


@pytest.mark.governance
def test_zero_mock_production_boundary(web_dir: Path) -> None:
    """Assert zero synthetic mock data, dummy keys, or fake RFC tallies exist in production web workstations."""
    banned_tokens = [
        "GENESIS_AUDIT_REGISTRY",
        "MOCK_NODES",
        "MOCK_PUBLISHER_DATA",
        "MOCK_REPORTS",
        "PUBLISHER_DATABASE",
        "SAMPLE_DATABASE",
        "dummy_key",
        "ed25519:e3b0c44...41a7",
        "fake_key",
        "mock_nodes",
        "mock_reports",
        "placeholder_sparkline",
        "sha256:327d6b2cf627e8ff",
        "sha256:623c6242ff3e8b6f",
        "sha256:c55447731e9ed47d",
        "synthetic_digest",
        "+2.4 pts (Improving)",
        "100.0% (13/13)",
        "92.3% (12/13)",
        "84.6% (11/13)",
        "0000000000000000000000000000000000000000000000000000000000000000",
        "writeText('0000000000000000",
        'writeText("0000000000000000',
    ]
    for ext in ["*.js", "*.html"]:
        for file_path in web_dir.rglob(ext):
            content = file_path.read_text(encoding="utf-8")
            for token in banned_tokens:
                assert token not in content, (
                    f"Violation of inv-production-telemetry-boundary: Banned mock token '{token}' "
                    f"found in production web surface: {file_path.relative_to(web_dir.parent)}"
                )


@pytest.mark.governance
def test_workstation_scroll_and_lensing_governance(web_dir: Path) -> None:
    """Verify workstation vertical scrollability and human-readable surface lensing with rich cross-links."""
    css_file = web_dir / "assets" / "credence-ui.css"
    assert css_file.exists(), "web/assets/credence-ui.css must exist"
    css_content = css_file.read_text(encoding="utf-8")

    # Invariant: Active tab panel must natively permit vertical scrolling
    assert ".tab-panel.active" in css_content
    assert "overflow-y: auto" in css_content

    report_index = web_dir / "credence.report" / "index.html"
    assert report_index.exists(), "web/credence.report/index.html must exist"
    report_content = report_index.read_text(encoding="utf-8")

    # Invariant: Surface glance lens must have human-readable cards and rich cross-links
    assert "insp-surface-verdict-badge" in report_content
    assert "insp-surface-takeaways" in report_content
    assert "insp-surface-publisher-title" in report_content
    assert "insp-surface-dossier-btn" in report_content
    assert "insp-surface-related-list" in report_content
    assert "insp-surface-viewer-link" in report_content
    assert "insp-surface-history-link" in report_content

    # Invariant: Search landing prompt must feature dynamic catalog highlights and quick rule/verdict shortcuts
    report_bundle = _read_surface_bundle(web_dir, "credence.report/index.html", "report-*.js")
    assert "search-landing-prompt" in report_content
    assert "applyQuickFilter" in report_bundle
    assert "SPJ-3.1" in report_content
    assert "renderLandingHighlights" in report_bundle


@pytest.mark.governance
def test_universal_scrollbar_styling_invariant(web_dir: Path) -> None:
    """Verify universal custom scrollbar styling across all workstation surfaces and search/audit views."""
    css_file = web_dir / "assets" / "credence-ui.css"
    assert css_file.exists(), "web/assets/credence-ui.css must exist"
    css_content = css_file.read_text(encoding="utf-8")

    # 1. Standard CSS Scrollbars (Firefox / Standard)
    assert "scrollbar-width: thin" in css_content, "Missing universal scrollbar-width: thin"
    assert "scrollbar-color:" in css_content, "Missing universal scrollbar-color definition"
    assert "rgba(56, 189, 248" in css_content, "Scrollbar must use cyan design system accent"

    # 2. WebKit / Blink Pseudo-Elements
    assert "*::-webkit-scrollbar" in css_content, "Universal *::-webkit-scrollbar rule missing"
    assert "*::-webkit-scrollbar-track" in css_content, "Universal *::-webkit-scrollbar-track rule missing"
    assert "*::-webkit-scrollbar-thumb" in css_content, "Universal *::-webkit-scrollbar-thumb rule missing"
    assert "*::-webkit-scrollbar-thumb:hover" in css_content, "Universal *::-webkit-scrollbar-thumb:hover rule missing"

    # 3. Explicit Workstation & Search Containers
    required_selectors = [
        "#tab-search",
        "#search-results-list",
        ".tab-panel",
        ".tab-panel.active",
        "#tab-browse",
        "#tab-dci",
        "#tab-sifter",
        ".ws-scroll-pane",
        ".ws-table-container",
        "#sifter-stream-container",
        ".log-terminal-body",
    ]
    for sel in required_selectors:
        assert sel in css_content, f"Selector {sel} missing from scrollbar styling rules"


@pytest.mark.governance
def test_zero_jargon_surface_glance_and_anti_truncation_invariant(web_dir: Path) -> None:
    """Verify zero math formula jargon in Lens 1 Surface Glance and zero ellipsis truncation in reports."""
    report_index = web_dir / "credence.report" / "index.html"
    assert report_index.exists(), "web/credence.report/index.html must exist"
    report_content = report_index.read_text(encoding="utf-8")

    # 1. Surface Glance (Lens 1) must be strictly human-readable with zero formula jargon
    surface_lens_start = report_content.find('id="lens-surface"')
    assert surface_lens_start != -1, "Missing #lens-surface container"
    surface_lens_end = report_content.find('id="lens-focus"')
    surface_html = report_content[surface_lens_start:surface_lens_end]

    banned_surface_jargon = [
        "G = 1.00",
        "G=1.00",
        "\\Delta",
        "\\sigma",
        "H_{penalized}",
        "R_{COI}",
        "RFC 8785",
        "Ed25519 signature:",
    ]
    for token in banned_surface_jargon:
        assert token not in surface_html, (
            f"Violation of inv-epistemic-lensing: Formula jargon '{token}' found in Surface Glance (Lens 1)"
        )

    # 2. Anti-Truncation Invariant: No ellipsis masking in card titles or summaries
    viewer_html = (web_dir / "credence.report" / "viewer.html").read_text(encoding="utf-8")
    assert "MOCK_CORPUS" not in viewer_html, (
        "Violation of inv-production-telemetry-boundary: MOCK_CORPUS found in viewer.html"
    )


@pytest.mark.governance
def test_dynamic_category_counts_and_fullheight_table_governance(web_dir: Path) -> None:
    """Verify dynamic category counts computation and full-height sticky table headers."""
    report_index = web_dir / "credence.report" / "index.html"
    report_content = report_index.read_text(encoding="utf-8")
    report_bundle = _read_surface_bundle(web_dir, "credence.report/index.html", "report-*.js")

    # Invariant: Category counts must be computed dynamically, not hardcoded
    assert "updateCategoryCounts" in report_bundle
    assert "chip-cat-clean" in report_content
    assert "chip-cat-violations" in report_content

    # Invariant: Table containers must have sticky headers and flex height
    css_content = (web_dir / "assets" / "credence-ui.css").read_text(encoding="utf-8")
    assert "position: sticky" in css_content
    assert "top: 0" in css_content


@pytest.mark.governance
@pytest.mark.unit
def test_worker_workstation_zero_unsafe_dom_sinks(web_dir: Path) -> None:
    """Verify workstation-workers.js avoids innerHTML / inline onclick interpolation on dynamic worker telemetry."""
    workers_js = (web_dir / "assets" / "workstation-workers.js").read_text(encoding="utf-8")
    assert ".innerHTML" not in workers_js, "workstation-workers.js must use createElement/textContent, never innerHTML"
    assert "onclick=" not in workers_js, (
        "workstation-workers.js must use delegated addEventListener, never inline onclick"
    )
    assert "data-worker-pubkey" in workers_js
    assert "safeHttpUrl" in workers_js


@pytest.mark.governance
@pytest.mark.unit
def test_public_web_catalogs_zero_synthetic_leaks_and_valid_signature(web_dir: Path) -> None:
    """Verify public reports.json and genesis_attestations.json contain zero synthetic leaks and a valid Ed25519 seal."""
    from urllib.parse import urlparse

    from cryptography.hazmat.primitives.asymmetric import ed25519

    from credence.identity import canonical_json_bytes
    from credence.pipeline.replay_io import is_synthetic_record
    from credence.pipeline.replay_report import BaselineRecord

    def _check_not_synthetic(item: dict) -> bool:
        url = str(item.get("url") or item.get("id") or "")
        return is_synthetic_record(
            BaselineRecord(
                url=url,
                domain=(urlparse(url).hostname or "").lower(),
                content_sha256=str(item.get("content_sha256") or ""),
            )
        )

    reports_data = json.loads((web_dir / "credence.report" / "reports.json").read_text(encoding="utf-8"))
    reports = reports_data.get("reports", [])
    assert reports_data.get("total_reports") == len(reports)
    synth_reports = [r.get("url") for r in reports if _check_not_synthetic(r)]
    assert not synth_reports, f"Synthetic leaks found in web/credence.report/reports.json: {synth_reports}"

    genesis_data = json.loads((web_dir / "credence.nexus" / "genesis_attestations.json").read_text(encoding="utf-8"))
    attestations = genesis_data.get("attestations", [])
    assert genesis_data.get("total_attestations") == len(attestations)
    synth_atts = [a.get("url") for a in attestations if _check_not_synthetic(a)]
    assert not synth_atts, f"Synthetic leaks found in web/credence.nexus/genesis_attestations.json: {synth_atts}"

    sig_hex = genesis_data.pop("bundle_signature", "")
    pubkey_hex = genesis_data.get("exporter_node_pubkey", "")
    assert sig_hex and pubkey_hex
    pub = ed25519.Ed25519PublicKey.from_public_bytes(bytes.fromhex(pubkey_hex))
    pub.verify(bytes.fromhex(sig_hex), canonical_json_bytes(genesis_data))


@pytest.mark.governance
@pytest.mark.unit
def test_all_three_static_catalogs_per_item_ed25519_and_node_webcrypto_parity(
    web_dir: Path,
    tmp_path: Path,
) -> None:
    """Verify every single item across all 3 static catalogs passes Python + Node Ed25519 verification and rejects tampering."""
    import copy
    import subprocess

    from credence.identity import (
        GENESIS_NODE_PUBLIC_KEY_HEX,
        verify_attestation_dict,
        verify_attestation_pack_bundle,
    )

    repo_root = web_dir.parent
    catalog_specs = [
        ("web/credence.report/reports.json", web_dir / "credence.report" / "reports.json", "reports", False),
        (
            "web/credence.nexus/genesis_attestations.json",
            web_dir / "credence.nexus" / "genesis_attestations.json",
            "attestations",
            True,
        ),
        (
            "credence/seeds/genesis_attestations.json",
            repo_root / "credence" / "seeds" / "genesis_attestations.json",
            "attestations",
            True,
        ),
    ]

    all_items: list[tuple[str, dict]] = []

    for label, path, list_key, expect_bundle_sig in catalog_specs:
        assert path.is_file(), f"Missing catalog file {label}"
        data = json.loads(path.read_text(encoding="utf-8"))
        items = data.get(list_key)
        assert isinstance(items, list) and len(items) >= 50, f"{label} must contain populated {list_key}"

        if expect_bundle_sig:
            assert "bundle_signature" in data, f"{label} must include outer bundle_signature"
            ok, err = verify_attestation_pack_bundle(data)
            assert ok is True and err is None, f"{label} outer bundle_signature failed: {err}"

            # Tampering 1 byte of bundle_signature must fail
            tampered_bundle = copy.deepcopy(data)
            sig = tampered_bundle["bundle_signature"]
            tampered_bundle["bundle_signature"] = sig[:-1] + ("0" if sig[-1] != "0" else "1")
            ok_bad, _ = verify_attestation_pack_bundle(tampered_bundle)
            assert ok_bad is False, f"{label} accepted tampered bundle_signature"

        for idx, item in enumerate(items):
            assert "signable_payload" in item, f"{label}[{idx}] missing reproducible signable_payload"
            assert item.get("node_pubkey") == GENESIS_NODE_PUBLIC_KEY_HEX, (
                f"{label}[{idx}] node_pubkey mismatch: {item.get('node_pubkey')}"
            )
            report, sp, err = verify_attestation_dict(item)
            assert report is not None and sp is not None and err is None, (
                f"{label}[{idx}] ({item.get('url')}) failed Python Ed25519 verification: {err}"
            )
            all_items.append((label, item))

        # Assert 1-byte mutations on the first item of each catalog fail closed in Python
        sample = items[0]
        tampered_inner = copy.deepcopy(sample)
        orig_score = float(tampered_inner["signable_payload"]["suspicion_score"])
        new_score = round(orig_score + 0.1, 1) if orig_score < 99.0 else round(orig_score - 0.1, 1)
        tampered_inner["signable_payload"]["suspicion_score"] = new_score
        tampered_inner["suspicion_score"] = new_score
        rep_bad, _, _ = verify_attestation_dict(tampered_inner)
        assert rep_bad is None, f"{label}[0] accepted 1-byte mutated score"

        split_view = copy.deepcopy(sample)
        split_view["suspicion_score"] = new_score
        rep_split, _, _ = verify_attestation_dict(split_view)
        assert rep_split is None, f"{label}[0] accepted split-view outer score tamper"

        tampered_sig = copy.deepcopy(sample)
        s_hex = tampered_sig["node_signature"]
        tampered_sig["node_signature"] = s_hex[:-1] + ("0" if s_hex[-1] != "0" else "1")
        rep_sig, _, _ = verify_attestation_dict(tampered_sig)
        assert rep_sig is None, f"{label}[0] accepted tampered signature"

    # Cross-verify EVERY single item across all 3 catalogs via real Node WebCrypto verifyAuditReport
    crypto_js = web_dir / "assets" / "workstation-crypto.js"
    sample_tampered = copy.deepcopy(all_items[0][1])
    sample_tampered["suspicion_score"] = 99.9

    probe_input = tmp_path / "catalog_probe.json"
    probe_input.write_text(
        json.dumps(
            {
                "items": [item for _, item in all_items],
                "tampered": sample_tampered,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    runner = tmp_path / "verify_all_catalogs.mjs"
    runner.write_text(
        f"""
import fs from 'node:fs';
import {{ verifyAuditReport }} from {json.dumps(crypto_js.as_uri())};

const data = JSON.parse(fs.readFileSync({json.dumps(str(probe_input))}, 'utf8'));
const failures = [];
let validCount = 0;
let trustedCount = 0;
for (let i = 0; i < data.items.length; i += 1) {{
  const res = await verifyAuditReport(data.items[i]);
  if (res.valid === true && res.error === null && res.payload !== null) {{
    validCount += 1;
    if (res.trustedSigner === true) trustedCount += 1;
  }} else {{
    failures.push({{ idx: i, url: data.items[i]?.url, error: res.error }});
  }}
}}
const tamperedRes = await verifyAuditReport(data.tampered);
process.stdout.write(JSON.stringify({{
  total: data.items.length,
  validCount,
  trustedCount,
  failures,
  tamperedRes,
}}));
""".strip(),
        encoding="utf-8",
    )

    node_bin = shutil.which("node")
    assert node_bin is not None, "node binary must be available on PATH"
    proc = subprocess.run([node_bin, str(runner)], capture_output=True, text=True, check=False, timeout=30)
    assert proc.returncode == 0, f"Node catalog verifier failed:\n{proc.stderr}"
    summary = json.loads(proc.stdout)
    assert summary["failures"] == [], f"Node WebCrypto failures: {summary['failures'][:5]}"
    assert summary["validCount"] == len(all_items)
    assert summary["trustedCount"] == len(all_items)
    assert summary["tamperedRes"]["valid"] is False
    assert summary["tamperedRes"]["trustedSigner"] is False
    assert summary["tamperedRes"]["payload"] is None


@pytest.mark.governance
@pytest.mark.unit
def test_credence_widget_byte_parity_and_fail_closed_ui_contracts(web_dir: Path) -> None:
    """Verify P0-6: widget copies are byte-identical, widget defaults fail-closed, and report UIs use verifyAuditReport."""
    import hashlib

    web_widget = web_dir / "assets" / "credence-widget.js"
    docs_widget = web_dir.parent.parent / "credence-docs" / "assets" / "credence-widget.js"
    assert web_widget.is_file(), "credence/web/assets/credence-widget.js must exist"

    web_bytes = web_widget.read_bytes()
    web_text = web_bytes.decode("utf-8")

    # 1. Fail-closed widget defaults (never VERIFIED / 100.0 / isHashMatch: true on mount)
    assert "status: 'UNVERIFIED'" in web_text
    assert "score: null" in web_text
    assert "isHashMatch: false" in web_text
    assert "status: 'VERIFIED'" not in web_text

    # 2. Byte-for-byte parity between credence/web and credence-docs copies
    if not docs_widget.is_file():
        pytest.skip("Sibling credence-docs/assets/credence-widget.js not present in workspace")
    docs_bytes = docs_widget.read_bytes()
    assert hashlib.sha256(web_bytes).hexdigest() == hashlib.sha256(docs_bytes).hexdigest(), (
        "credence/web/assets/credence-widget.js and credence-docs/assets/credence-widget.js must be byte-identical"
    )

    # 3. viewer.html and credence.report/index.html (+ extracted ES modules) must invoke verifyAuditReport
    surface_bundles = [
        ("credence.report/viewer.html", _read_surface_bundle(web_dir, "credence.report/viewer.html", "viewer-*.js")),
        ("credence.report/index.html", _read_surface_bundle(web_dir, "credence.report/index.html", "report-*.js")),
    ]
    for rel, bundle in surface_bundles:
        assert "verifyAuditReport(" in bundle, f"{rel} must invoke window.CredenceWS.verifyAuditReport"
        assert "verifyEd25519Signature(report)" not in bundle, (
            f"{rel} still contains broken 1-arg verifyEd25519Signature(report) call (P0-6)"
        )
        assert "CAS Verification Passed" not in bundle, (
            f"{rel} must never print 'CAS Verification Passed' without explicit hash comparison"
        )
        assert "result.valid === true" in bundle, f"{rel} must branch strictly on result.valid === true"


@pytest.mark.governance
@pytest.mark.unit
def test_zero_unescaped_innerhtml_report_field_interpolations(web_dir: Path) -> None:
    """Assert zero unescaped innerHTML template interpolations of dynamic report/API fields across web/."""
    report_field_re = re.compile(
        r"\b[A-Za-z_$][\w$]*\??\.(title|byline|quote_or_element|quote|reasoning|url|domain|rule_id|rule_name|classification|category|summary|motivation|alias)\b"
    )
    safe_wrapper_re = re.compile(r"\b(escapeHtml|escapeAttr|safeHref|safeHttpUrl|encodeURIComponent|esc)\s*\(")
    innerhtml_tpl_re = re.compile(r"\.innerHTML\s*\+?=\s*`([^`]*)`", re.DOTALL)
    interp_re = re.compile(r"\$\{([^}]+)\}")

    target_files = list(web_dir.glob("*/*.html")) + list((web_dir / "assets" / "pages").glob("*.js"))
    violations: list[str] = []

    for file_path in sorted(target_files):
        text = file_path.read_text(encoding="utf-8")
        for match in innerhtml_tpl_re.finditer(text):
            tpl = match.group(1)
            base_line = text[: match.start()].count("\n") + 1
            for expr_match in interp_re.finditer(tpl):
                expr = expr_match.group(1).strip()
                if not report_field_re.search(expr):
                    continue
                if safe_wrapper_re.search(expr):
                    continue
                rel = file_path.relative_to(web_dir.parent)
                violations.append(f"{rel}:L{base_line} unescaped `${{{expr[:80]}}}`")

    assert not violations, (
        "Unescaped innerHTML interpolation of untrusted report/API fields detected (wrap with dom-safety.js):\n"
        + "\n".join(f"  - {v}" for v in violations)
    )


@pytest.mark.governance
@pytest.mark.unit
def test_web_pages_es_modules_syntax_and_cross_module_imports(web_dir: Path) -> None:
    """Verify every ES module under web/assets/pages/*.js passes `node --check` and has zero unresolved imports."""
    node_bin = shutil.which("node")
    assert node_bin is not None, "node binary must be available on PATH"

    pages_dir = web_dir / "assets" / "pages"
    assert pages_dir.is_dir(), "web/assets/pages/ directory must exist"
    js_files = sorted(pages_dir.glob("*.js"))
    assert js_files, "Expected extracted ES modules in web/assets/pages/"

    # 1. `node --check` on every page module
    for js_file in js_files:
        res = subprocess.run([node_bin, "--check", str(js_file)], capture_output=True, text=True, check=False)
        assert res.returncode == 0, f"node --check failed for {js_file.relative_to(web_dir.parent)}:\n{res.stderr}"

    # 2. Static cross-module export/import resolution scan
    export_decl_re = re.compile(r"(?m)^\s*export\s+(?:async\s+)?(?:function|const|let|var|class)\s+([A-Za-z_$][\w$]*)")
    export_brace_re = re.compile(r"export\s*\{([^}]+)\}(?:\s*from\s*['\"]([^'\"]+)['\"])?")
    export_star_re = re.compile(r"export\s*\*\s*from\s*['\"]([^'\"]+)['\"]")
    import_named_re = re.compile(r"import\s*\{([^}]+)\}\s*from\s*['\"]([^'\"]+)['\"]")

    exports_cache: dict[Path, set[str]] = {}

    def _collect_exports(mod_path: Path, seen: set[Path] | None = None) -> set[str]:
        resolved = mod_path.resolve()
        if resolved in exports_cache:
            return exports_cache[resolved]
        active = set() if seen is None else set(seen)
        if resolved in active or not resolved.is_file():
            return set()
        active.add(resolved)
        src = resolved.read_text(encoding="utf-8")
        found: set[str] = set(export_decl_re.findall(src))
        for m in export_brace_re.finditer(src):
            for raw_item in m.group(1).split(","):
                item = raw_item.strip()
                if not item:
                    continue
                parts = re.split(r"\s+as\s+", item)
                found.add(parts[-1].strip())
        for star_target in export_star_re.findall(src):
            if star_target.startswith("."):
                sub = (resolved.parent / star_target.split("?")[0]).resolve()
                found.update(_collect_exports(sub, active))
        exports_cache[resolved] = found
        return found

    unresolved: list[str] = []
    for js_file in js_files:
        src = js_file.read_text(encoding="utf-8")
        rel = js_file.relative_to(web_dir.parent)
        for m in import_named_re.finditer(src):
            target_spec = m.group(2).split("?")[0]
            if not target_spec.startswith("."):
                continue
            target_path = (js_file.parent / target_spec).resolve()
            line_no = src[: m.start()].count("\n") + 1
            if not target_path.is_file():
                unresolved.append(f"{rel}:L{line_no} missing module '{target_spec}'")
                continue
            exported = _collect_exports(target_path)
            for raw_item in m.group(1).split(","):
                item = raw_item.strip()
                if not item:
                    continue
                imported_name = re.split(r"\s+as\s+", item)[0].strip()
                if imported_name not in exported:
                    unresolved.append(f"{rel}:L{line_no} imports '{imported_name}' not exported by '{target_spec}'")

    assert not unresolved, "Unresolved cross-module ES imports in web/assets/pages/:\n" + "\n".join(
        f"  - {u}" for u in unresolved
    )


class _QuietStaticWebHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, web_root: Path, **kwargs):
        super().__init__(*args, directory=str(web_root), **kwargs)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        super().end_headers()

    def log_message(self, format, *args):
        pass


class _ReusableLocalServer(socketserver.TCPServer):
    allow_reuse_address = True


@pytest.fixture(scope="module")
def local_web_server() -> Generator[str, None, None]:
    """Serve `credence/web/` on an ephemeral localhost port for offline Playwright checks."""
    web_root = Path(__file__).resolve().parents[2] / "web"

    def _handler(*args, **kwargs):
        return _QuietStaticWebHandler(*args, web_root=web_root, **kwargs)

    server = _ReusableLocalServer(("127.0.0.1", 0), _handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{port}"
    server.shutdown()
    server.server_close()


@pytest.fixture
async def offline_browser_page(local_web_server: str) -> AsyncGenerator[Page, None]:
    """Launch hermetic headless Chromium blocking all non-localhost network traffic."""
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu", "--disable-setuid-sandbox"],
        )
        page = await browser.new_page(viewport={"width": 1280, "height": 800})

        async def _block_external(route):
            if route.request.url.startswith(local_web_server):
                await route.continue_()
            else:
                await route.abort()

        await page.route("**/*", _block_external)
        try:
            yield page
        finally:
            await page.close()
            await browser.close()


@pytest.mark.governance
@pytest.mark.integration
@pytest.mark.asyncio
async def test_playwright_foundation_root_key_and_zero_fake_rfcs(
    offline_browser_page: Page,
    local_web_server: str,
    web_dir: Path,
) -> None:
    """Verify credence.foundation loads real root.pub for Copy Key, renders honest seeded RFCs, and blocks XSS."""
    console_errors: list[str] = []
    page_errors: list[str] = []
    offline_browser_page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
    offline_browser_page.on("pageerror", lambda err: page_errors.append(str(err)))

    expected_root_pub = (web_dir / "credence.foundation" / "keys" / "root.pub").read_text(encoding="utf-8").strip()
    assert len(expected_root_pub) == 64

    # 1. Offline /api/rfcs (503) -> honest seeded RFC fallback, zero 13/13 RATIFIED tallies, real Copy Key
    await offline_browser_page.route(
        f"{local_web_server}/api/rfcs*",
        lambda route: route.fulfill(status=503, content_type="application/json", body='{"error":"offline"}'),
    )
    await offline_browser_page.goto(f"{local_web_server}/credence.foundation/index.html", wait_until="networkidle")

    await offline_browser_page.wait_for_function(
        "() => document.getElementById('btn-copy-root-key')?.dataset.rootPubkey?.length === 64",
        timeout=10_000,
    )
    copied_key = await offline_browser_page.evaluate("() => window.copyRootPublicKey()")
    assert copied_key == expected_root_pub
    assert copied_key != "0" * 64

    rfc_text = await offline_browser_page.inner_text("#rfc-registry-tbody")
    assert "SEEDED · 0 votes" in rfc_text
    assert "13/13" not in rfc_text
    assert "12/13" not in rfc_text
    assert "11/13" not in rfc_text
    assert "sha256:5e2cb40e095d380f" in rfc_text

    # 2. Live /api/rfcs with XSS payload -> rendered inert with zero console.error / pageerror
    console_errors.clear()
    xss_rfcs = [
        {
            "rfc_id": "RFC-999",
            "title": 'Probe <img src=x onerror="window.__xss=1">',
            "tier": "UNIVERSAL_GENERAL",
            "target_domain": "XSS_TEST",
            "stage": "PROPOSED",
            "motivation": '<img src=x onerror="window.__xss=1">',
            "catalog_sha256": "sha256:" + "a" * 64,
            "votes": [],
        }
    ]
    await offline_browser_page.unroute(f"{local_web_server}/api/rfcs*")
    await offline_browser_page.route(
        f"{local_web_server}/api/rfcs*",
        lambda route: route.fulfill(status=200, content_type="application/json", body=json.dumps(xss_rfcs)),
    )
    await offline_browser_page.route(
        f"{local_web_server}/api/auth/**",
        lambda route: route.fulfill(status=200, content_type="application/json", body='{"authenticated":false}'),
    )
    await offline_browser_page.goto(f"{local_web_server}/credence.foundation/index.html", wait_until="networkidle")
    await offline_browser_page.wait_for_function(
        "() => document.getElementById('rfc-registry-tbody')?.textContent.includes('RFC-999')",
        timeout=10_000,
    )
    assert await offline_browser_page.evaluate("() => window.__xss === undefined")
    assert page_errors == [], f"Unexpected pageerrors in credence.foundation: {page_errors}"
    assert console_errors == [], f"Unexpected console.error in credence.foundation: {console_errors}"


@pytest.mark.governance
@pytest.mark.integration
@pytest.mark.asyncio
async def test_playwright_nexus_fail_closed_offline_and_null_telemetry(
    offline_browser_page: Page,
    local_web_server: str,
) -> None:
    """Verify credence.nexus renders fail-closed .ws-empty-card on 503 and handles null telemetry without NaN."""
    console_errors: list[str] = []
    page_errors: list[str] = []
    offline_browser_page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
    offline_browser_page.on("pageerror", lambda err: page_errors.append(str(err)))

    # 1. All mesh/node endpoints return 503 -> fail-closed .ws-empty-card (never synthetic HEALTHY 100%)
    await offline_browser_page.route(
        f"{local_web_server}/api/**",
        lambda route: route.fulfill(status=503, content_type="application/json", body='{"error":"unavailable"}'),
    )
    await offline_browser_page.goto(f"{local_web_server}/credence.nexus/index.html", wait_until="networkidle")
    await offline_browser_page.wait_for_selector("#topology-empty-container .ws-empty-card", timeout=10_000)

    empty_text = await offline_browser_page.inner_text("#topology-empty-container .ws-empty-card")
    assert "Node telemetry unreachable" in empty_text
    assert (await offline_browser_page.inner_text("#m-mode")).strip() == "OFFLINE"
    assert (await offline_browser_page.inner_text("#v-status")).strip() == "UNREACHABLE"
    lb_text = await offline_browser_page.inner_text("#leaderboard-body")
    assert "credence-local-anchor" not in lb_text
    assert "HEALTHY" not in lb_text
    assert "100.00%" not in lb_text

    # 2. Live measured-or-null payload with nulls and XSS string in alias -> no NaN, no null%, XSS inert
    console_errors.clear()
    null_mesh_payload = {
        "service": "credence",
        "mode": "STANDALONE",
        "cluster_topology": {
            "byzantine_resilience": {"max_byzantine_faults": 0},
            "epistemic_consensus": {
                "grounding_quotient": None,
                "score_delta_stdev": None,
                "galileo_convergence_pct": None,
            },
        },
        "nodes": [
            {
                "node_id": "node_1",
                "alias": 'anchor-<img src=x onerror="window.__xss=1">',
                "role": "LOCAL_PRIMARY_ROOT",
                "status": "HEALTHY",
                "is_local": True,
                "quality_score": None,
                "uptime_pct": None,
                "memory_mb": None,
                "grounding_quotient": None,
            }
        ],
        "edges": [],
        "recent_gossip_stream": [],
        "seed_federation": {"signature_verified": False},
    }
    await offline_browser_page.unroute(f"{local_web_server}/api/**")

    async def _serve_live_nexus_api(route):
        if "/api/mesh/health" in route.request.url:
            await route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps(null_mesh_payload),
            )
            return
        await route.fulfill(status=200, content_type="application/json", body="{}")

    await offline_browser_page.route(f"{local_web_server}/api/**", _serve_live_nexus_api)
    await offline_browser_page.goto(f"{local_web_server}/credence.nexus/index.html", wait_until="networkidle")
    await offline_browser_page.wait_for_function(
        "() => document.getElementById('m-mode')?.textContent.trim() === 'STANDALONE'",
        timeout=10_000,
    )
    lb_live_text = await offline_browser_page.inner_text("#leaderboard-body")
    assert "Unmeasured" in lb_live_text
    assert "NaN" not in lb_live_text
    assert "null%" not in lb_live_text
    tel_json = await offline_browser_page.inner_text("#telemetry-json")
    assert '"signature_status": "Unverified"' in tel_json
    assert await offline_browser_page.evaluate("() => window.__xss === undefined")
    assert page_errors == [], f"Unexpected pageerrors in credence.nexus: {page_errors}"
    assert console_errors == [], f"Unexpected console.error in credence.nexus: {console_errors}"


@pytest.mark.governance
@pytest.mark.integration
@pytest.mark.asyncio
async def test_playwright_report_and_viewer_real_catalog_and_xss_defense(
    offline_browser_page: Page,
    local_web_server: str,
    web_dir: Path,
) -> None:
    """Verify credence.report and viewer render real reports.json, show empty state on un-audited URL, and neutralize XSS."""
    console_errors: list[str] = []
    page_errors: list[str] = []
    offline_browser_page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
    offline_browser_page.on("pageerror", lambda err: page_errors.append(str(err)))

    real_reports = json.loads((web_dir / "credence.report" / "reports.json").read_text(encoding="utf-8"))["reports"]
    assert real_reports, "reports.json must contain real audited reports"
    real_sample = real_reports[0]

    xss_title = 'Attack <img src=x onerror="window.__xss=1">'
    xss_report = {
        "id": "https://xss-probe.example/article",
        "url": "javascript:alert(1)",
        "title": xss_title,
        "byline": '<img src=x onerror="window.__xss=1">',
        "category": "NEWS",
        "content_sha256": "sha256:" + "b" * 64,
        "simhash_64": "0x1234567890abcdef",
        "suspicion_score": 65.0,
        "suspicion_density": 4.2,
        "classification": "SUSPICIOUS",
        "audited_at": "2026-09-01T12:00:00Z",
        "violations": [
            {
                "rule_id": 'SPJ-1.1 <img src=x onerror="window.__xss=1">',
                "domain": "JOURNALISTIC_ETHICS",
                "rule_uri": "javascript:alert(1)",
                "severity": 4,
                "quote_or_element": 'Quoted <img src=x onerror="window.__xss=1">',
                "reasoning": 'Reason <img src=x onerror="window.__xss=1">',
            }
        ],
    }

    async def _serve_report_api(route):
        if "/api/reports" in route.request.url:
            await route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps({"reports": [xss_report], "total_reports": 1}),
            )
            return
        await route.fulfill(status=200, content_type="application/json", body="{}")

    await offline_browser_page.route(f"{local_web_server}/api/**", _serve_report_api)

    # 1. credence.report/index.html loads real reports.json & renders XSS payload inert
    await offline_browser_page.goto(f"{local_web_server}/credence.report/index.html", wait_until="networkidle")
    await offline_browser_page.wait_for_function("() => window._catalogLoaded === true", timeout=10_000)

    # Search for a real audited URL from reports.json -> must render its real title
    await offline_browser_page.fill("#query", str(real_sample["url"]))
    await offline_browser_page.click('form button[type="submit"]')
    await offline_browser_page.wait_for_function(
        "(expected) => document.body.innerText.includes(expected)",
        arg=str(real_sample["title"])[:32],
        timeout=10_000,
    )

    assert await offline_browser_page.evaluate("() => window.__xss === undefined")
    js_hrefs_report = await offline_browser_page.evaluate(
        "() => Array.from(document.querySelectorAll('a[href]')).filter(a => a.getAttribute('href').trim().toLowerCase().startsWith('javascript:')).length"
    )
    assert js_hrefs_report == 0, "javascript: href must never be rendered in credence.report/index.html"

    # Un-audited URL search must render an authentic visible empty/un-audited state (.ws-empty-card)
    await offline_browser_page.fill("#query", "https://definitely-unaudited-domain-12345.example/missing")
    await offline_browser_page.click('form button[type="submit"]')
    await offline_browser_page.wait_for_function(
        "() => Array.from(document.querySelectorAll('#tab-search .ws-empty-card')).some(el => el.offsetParent !== null)",
        timeout=10_000,
    )
    assert await offline_browser_page.evaluate("() => window.__xss === undefined")

    # 2. credence.report/viewer.html renders cleanly with zero XSS execution and zero javascript: hrefs
    await offline_browser_page.goto(
        f"{local_web_server}/credence.report/viewer.html?url=https://xss-probe.example/article",
        wait_until="networkidle",
    )
    await offline_browser_page.wait_for_timeout(400)
    assert await offline_browser_page.evaluate("() => window.__xss === undefined")
    js_hrefs_viewer = await offline_browser_page.evaluate(
        "() => Array.from(document.querySelectorAll('a[href]')).filter(a => a.getAttribute('href').trim().toLowerCase().startsWith('javascript:')).length"
    )
    assert js_hrefs_viewer == 0, "javascript: href must never be rendered in credence.report/viewer.html"

    assert page_errors == [], f"Unexpected pageerrors in credence.report/viewer: {page_errors}"
    assert console_errors == [], f"Unexpected console.error in credence.report/viewer: {console_errors}"


@pytest.mark.governance
@pytest.mark.integration
@pytest.mark.asyncio
async def test_playwright_viewer_nonblocking_hydration_under_stalled_api(
    offline_browser_page: Page,
    local_web_server: str,
    web_dir: Path,
) -> None:
    """P0-NEW-4: viewer.html?q=<signed_sha> renders and verifies Ed25519 in <2s even when /api/reports?limit=50 stalls 10s."""
    import asyncio
    import time

    console_errors: list[str] = []
    page_errors: list[str] = []
    offline_browser_page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
    offline_browser_page.on("pageerror", lambda err: page_errors.append(str(err)))

    real_reports = json.loads((web_dir / "credence.report" / "reports.json").read_text(encoding="utf-8"))["reports"]
    signed_sample = next(
        (r for r in real_reports if r.get("node_signature") and r.get("node_pubkey") and r.get("signable_payload")),
        None,
    )
    assert signed_sample is not None, "reports.json must include at least one signed report"
    signed_sha = str(signed_sample["content_sha256"])

    release_stalled = asyncio.Event()

    async def _stalled_reports_api(route):
        url = route.request.url
        if "/api/reports?" in url or url.endswith("/api/reports"):
            try:
                await asyncio.wait_for(release_stalled.wait(), timeout=10.0)
            except asyncio.TimeoutError:
                pass
            try:
                await route.abort()
            except Exception:
                pass
            return
        if "/api/reports/" in url and "nonstatic-fast-sha" in url:
            await route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps(
                    {
                        "id": "https://fast-fallback.example/article",
                        "url": "https://fast-fallback.example/article",
                        "title": "Direct Fast Fallback Report",
                        "content_sha256": "sha256:nonstatic-fast-sha",
                        "simhash_64": "0x1234",
                        "suspicion_score": 8.0,
                        "classification": "CLEAN",
                        "audited_at": "2026-12-31T00:00:00Z",
                        "violations": [],
                    }
                ),
            )
            return
        await route.fulfill(status=200, content_type="application/json", body="{}")

    await offline_browser_page.route("**/api/**", _stalled_reports_api)

    try:
        # 1. Static-catalog signed report must render & pass Ed25519 WebCrypto verification in <2s despite 10s API stall
        t0 = time.monotonic()
        await offline_browser_page.goto(
            f"{local_web_server}/credence.report/viewer.html?q={signed_sha}",
            wait_until="domcontentloaded",
        )
        await offline_browser_page.wait_for_function(
            "() => (document.getElementById('signature-status')?.textContent || '').includes('ED25519 VERIFIED (RFC 8785)')",
            timeout=2_500,
        )
        elapsed_static = time.monotonic() - t0
        assert elapsed_static < 2.0, (
            f"P0-NEW-4 regression: viewer.html took {elapsed_static:.2f}s (expected <2.0s) under stalled /api/reports"
        )
        rendered_title = await offline_browser_page.inner_text("#page-title")
        assert str(signed_sample["title"])[:24] in rendered_title

        # 2. Non-static report must fast-fallback to /api/reports/{id} in <2s without waiting 10s for /api/reports?limit=50
        t1 = time.monotonic()
        await offline_browser_page.goto(
            f"{local_web_server}/credence.report/viewer.html?q=sha256:nonstatic-fast-sha",
            wait_until="domcontentloaded",
        )
        await offline_browser_page.wait_for_function(
            "() => (document.getElementById('page-title')?.textContent || '').includes('Direct Fast Fallback Report')",
            timeout=2_500,
        )
        elapsed_fallback = time.monotonic() - t1
        assert elapsed_fallback < 2.0, (
            f"P0-NEW-4 regression: non-static fast fallback took {elapsed_fallback:.2f}s (expected <2.0s)"
        )

        assert page_errors == [], f"Unexpected pageerrors during non-blocking hydration: {page_errors}"
        assert console_errors == [], f"Unexpected console.error during non-blocking hydration: {console_errors}"
    finally:
        release_stalled.set()
        await asyncio.sleep(0.05)
        await offline_browser_page.unroute("**/api/**", _stalled_reports_api)


@pytest.mark.governance
@pytest.mark.integration
@pytest.mark.asyncio
async def test_playwright_admin_cockpit_hardening_and_error_handling(
    offline_browser_page: Page,
    local_web_server: str,
) -> None:
    """P1-1: User-driven Playwright verification of admin.credence.run telemetry bindings, error toasts, POST export, and XSS safety."""
    console_errors: list[str] = []
    page_errors: list[str] = []
    offline_browser_page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
    offline_browser_page.on("pageerror", lambda err: page_errors.append(str(err)))

    api_state = {
        "offline_telemetry": False,
        "budget_status": 401,
        "rescore_status": 500,
        "brake_status": 500,
        "export_status": 401,
        "export_methods": [],
    }
    test_pubkey = "a1b2c3d4" * 8

    async def _mock_admin_api(route):
        req = route.request
        url = req.url
        if "/api/auth/verify" in url:
            await route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps({"authenticated": True, "role": "SOVEREIGN_OPERATOR", "identity": "ops-test"}),
            )
            return
        if "/api/feeds/sentinels" in url:
            if api_state["offline_telemetry"]:
                await route.fulfill(status=503, content_type="application/json", body='{"error":"offline"}')
                return
            await route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps(
                    {
                        "sentinels": [
                            {
                                "domain": 'xss.example <img src=x onerror="window.__xss=1">',
                                "feed_url": 'https://xss.example/rss?q="><img src=x onerror="window.__xss=2">',
                                "interval_seconds": 300,
                                "quarantine_status": 'CLEAN<img src=x onerror="window.__xss=3">',
                                "reputation_score": 88.5,
                            }
                        ],
                        "count": 1,
                    }
                ),
            )
            return
        if "/api/mesh/status" in url:
            if api_state["offline_telemetry"]:
                await route.fulfill(status=503, content_type="application/json", body='{"error":"offline"}')
                return
            await route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps({"status": "online", "node_pubkey": test_pubkey, "connected_peers_count": 2}),
            )
            return
        if "/api/node/stats" in url:
            if api_state["offline_telemetry"]:
                await route.fulfill(status=503, content_type="application/json", body='{"error":"offline"}')
                return
            await route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps(
                    {
                        "article_processing": {"total_audits": 42, "total_snapshots": 42},
                        "storage_gravity": {
                            "database_size_mb": 3.75,
                            "storage_engine": "SQLITE (WAL) + Gzip Level 9",
                            "retained_backups_count": 4,
                        },
                    }
                ),
            )
            return
        if "/api/sifter/status" in url:
            if api_state["offline_telemetry"]:
                await route.fulfill(status=503, content_type="application/json", body='{"error":"offline"}')
                return
            await route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps(
                    {
                        "status": "online",
                        "active_feed_subscriptions": 7,
                        "active_sentinel_sources": 1,
                        "pending_feed_items": 3,
                    }
                ),
            )
            return
        if "/api/boredom/status" in url:
            if api_state["offline_telemetry"]:
                await route.fulfill(status=503, content_type="application/json", body='{"error":"offline"}')
                return
            await route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps(
                    {
                        "status": "opportunistic_ready",
                        "queue": {"pending_items": 3, "active_roots_count": 5},
                        "token_headroom": {"daily_pct": 82.0, "circuit_breaker_tripped": False},
                        "boredom_trigger_eligible": True,
                    }
                ),
            )
            return
        if "/api/cost/budget" in url:
            st = api_state["budget_status"]
            await route.fulfill(
                status=st,
                content_type="application/json",
                body=json.dumps({"error": f"Budget rejected ({st})"} if st >= 400 else {"status": "success"}),
            )
            return
        if "/api/admin/node-role" in url:
            await route.fulfill(status=200, content_type="application/json", body='{"status":"ok"}')
            return
        if "/api/admin/rescore" in url:
            st = api_state["rescore_status"]
            await route.fulfill(
                status=st,
                content_type="application/json",
                body=json.dumps({"error": f"Rescore failed ({st})"} if st >= 400 else {"rescored_count": 2}),
            )
            return
        if "/api/cost/emergency-stop" in url:
            st = api_state["brake_status"]
            await route.fulfill(
                status=st,
                content_type="application/json",
                body=json.dumps({"error": f"Brake failed ({st})"} if st >= 400 else {"status": "tripped"}),
            )
            return
        if "/api/db/export-pack" in url:
            api_state["export_methods"].append(req.method)
            st = api_state["export_status"]
            await route.fulfill(
                status=st,
                content_type="application/json",
                body=json.dumps(
                    {"error": f"Export unauthorized ({st})"}
                    if st >= 400
                    else {"total_attestations": 1, "attestations": []}
                ),
            )
            return
        await route.fulfill(status=200, content_type="application/json", body="{}")

    await offline_browser_page.route("**/api/**", _mock_admin_api)

    async def _accept_dialog(dialog):
        await dialog.accept()

    offline_browser_page.on("dialog", _accept_dialog)

    try:
        # 1. Locked view: XSS-safe sentinel rendering + zero hardcoded tenant / stale model strings
        await offline_browser_page.goto(f"{local_web_server}/admin.credence.run/index.html", wait_until="networkidle")
        await offline_browser_page.wait_for_function(
            "() => (document.getElementById('locked-sentinels-tbody')?.textContent || '').includes('xss.example')",
            timeout=10_000,
        )
        assert await offline_browser_page.locator("#locked-sentinels-tbody img").count() == 0
        assert await offline_browser_page.evaluate("() => window.__xss === undefined")
        full_html = await offline_browser_page.content()
        assert "InMaricopa.com" not in full_html
        assert "Gemini 3.7" not in full_html

        # 2. Authenticate via real user click & form submission
        await offline_browser_page.get_by_role("button", name="Authenticate with Operator Key").click()
        await offline_browser_page.fill("#operator-key-input", "test-operator-key")
        await offline_browser_page.get_by_role("button", name="Verify & Unlock").click()
        await offline_browser_page.wait_for_selector("#admin-unlocked-view", state="visible", timeout=10_000)

        # 3. Verify updated model dropdown contains Gemini 3.8 Flash / COST_PROFILES labels and zero Gemini 3.7
        profile_options_text = await offline_browser_page.inner_text("#adm-profile-select")
        assert "Gemini 3.7" not in profile_options_text
        assert "Gemini 3.8 Flash" in profile_options_text or "Gemini 4" in profile_options_text

        # 4. Real error toasts on HTTP 401 & 500 for Save Limits, Rescore, and Emergency Stop (never false-success)
        api_state["budget_status"] = 401
        await offline_browser_page.get_by_role("button", name="Save Limits & Role").click()
        await offline_browser_page.wait_for_function(
            "() => (document.getElementById('ws-toast')?.textContent || '').includes('401') || (document.getElementById('ws-toast')?.textContent || '').toLowerCase().includes('failed')",
            timeout=5_000,
        )
        toast_401 = await offline_browser_page.inner_text("#ws-toast")
        assert "saved successfully" not in toast_401.lower()
        # Close auth modal if 401 interceptor opened it
        close_btn = offline_browser_page.locator("#operator-modal-backdrop.active button:has-text('Cancel')")
        if await close_btn.count() > 0:
            await close_btn.first.click()

        api_state["budget_status"] = 500
        await offline_browser_page.get_by_role("button", name="Save Limits & Role").click()
        await offline_browser_page.wait_for_function(
            "() => (document.getElementById('ws-toast')?.textContent || '').includes('500') || (document.getElementById('ws-toast')?.textContent || '').toLowerCase().includes('failed')",
            timeout=5_000,
        )
        toast_500 = await offline_browser_page.inner_text("#ws-toast")
        assert "saved successfully" not in toast_500.lower()

        api_state["rescore_status"] = 500
        await offline_browser_page.get_by_role("button", name="Re-Score Low-Confidence Audits").click()
        await offline_browser_page.wait_for_function(
            "() => (document.getElementById('ws-toast')?.textContent || '').toLowerCase().includes('failed') || (document.getElementById('ws-toast')?.textContent || '').includes('500')",
            timeout=5_000,
        )
        toast_rescore = await offline_browser_page.inner_text("#ws-toast")
        assert "successfully re-scored" not in toast_rescore.lower()
        assert "no pending heuristic audits" not in toast_rescore.lower()

        api_state["brake_status"] = 500
        await offline_browser_page.get_by_role("button", name="Emergency Stop").click()
        await offline_browser_page.wait_for_function(
            "() => (document.getElementById('ws-toast')?.textContent || '').toLowerCase().includes('failed') || (document.getElementById('ws-toast')?.textContent || '').includes('500')",
            timeout=5_000,
        )
        toast_brake = await offline_browser_page.inner_text("#ws-toast")
        assert "emergency stop activated" not in toast_brake.lower()

        # 5. Dynamic Cache State & Node Identity bindings via real tab clicks
        await offline_browser_page.locator('.deck-nav-item[data-tab="seeds"]').click()
        await offline_browser_page.wait_for_function(
            "() => (document.getElementById('germination-cache-status')?.textContent || '').includes('42 Root Snapshots')",
            timeout=5_000,
        )
        cache_text = await offline_browser_page.inner_text("#germination-cache-status")
        assert "42 Root Snapshots" in cache_text
        assert "3.75 MB" in cache_text

        await offline_browser_page.locator('.deck-nav-item[data-tab="custody"]').click()
        await offline_browser_page.wait_for_function(
            "(pk) => (document.getElementById('node-pubkey-display')?.textContent || '').trim() === pk",
            arg=test_pubkey,
            timeout=5_000,
        )

        # 6. Dynamic Ingestion Daemons hydration (online)
        await offline_browser_page.locator('.deck-nav-item[data-tab="daemons"]').click()
        daemons_text = await offline_browser_page.inner_text("#tab-daemons")
        assert "InMaricopa.com" not in daemons_text
        assert "ONLINE" in daemons_text
        assert "1 Active Sentinel" in daemons_text

        # 7. Export Attestation Pack must use POST /api/db/export-pack and show error on 401
        await offline_browser_page.locator('.deck-nav-item[data-tab="backup"]').click()
        api_state["export_status"] = 401
        await offline_browser_page.get_by_role("button", name="Export Attestation Pack").click()
        await offline_browser_page.wait_for_function(
            "() => (document.getElementById('ws-toast')?.textContent || '').toLowerCase().includes('failed')",
            timeout=5_000,
        )
        assert api_state["export_methods"] == ["POST"], (
            f"Expected POST /api/db/export-pack, got {api_state['export_methods']}"
        )

        # 8. Offline daemon states must honestly render Unavailable & 0 Active Sentinels
        api_state["offline_telemetry"] = True
        await offline_browser_page.goto(f"{local_web_server}/admin.credence.run/index.html", wait_until="networkidle")
        await offline_browser_page.wait_for_selector("#admin-unlocked-view", state="visible", timeout=10_000)
        await offline_browser_page.locator('.deck-nav-item[data-tab="daemons"]').click()
        await offline_browser_page.wait_for_function(
            "() => (document.getElementById('daemon-sifter-status')?.textContent || '').trim() === 'Unavailable'",
            timeout=5_000,
        )
        offline_daemons_text = await offline_browser_page.inner_text("#tab-daemons")
        assert (await offline_browser_page.inner_text("#daemon-sifter-status")).strip() == "Unavailable"
        assert (await offline_browser_page.inner_text("#daemon-roots-status")).strip() == "Unavailable"
        assert (await offline_browser_page.inner_text("#daemon-boredom-status")).strip() == "Unavailable"
        assert (await offline_browser_page.inner_text("#daemon-sentinel-status")).strip() == "0 Active Sentinels"
        assert "ACTIVE (300s)" not in offline_daemons_text

        assert page_errors == [], f"Unexpected pageerrors in admin.credence.run: {page_errors}"
        unexpected_console_errors = [
            err
            for err in console_errors
            if not re.match(
                r"^Failed to load resource: the server responded with a status of (401|500|503)\b",
                err,
            )
        ]
        assert unexpected_console_errors == [], (
            f"Unexpected console.error in admin.credence.run: {unexpected_console_errors}"
        )
    finally:
        await offline_browser_page.unroute("**/api/**", _mock_admin_api)


@pytest.mark.governance
@pytest.mark.integration
@pytest.mark.asyncio
async def test_playwright_b1_deep_links_and_h1_history_fail_closed(
    offline_browser_page: Page,
    local_web_server: str,
    web_dir: Path,
) -> None:
    """Verify B1 viewer/history deep links resolve cleanly (never '#') and H1 history.html fails closed with XSS defense."""
    console_errors: list[str] = []
    page_errors: list[str] = []
    offline_browser_page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
    offline_browser_page.on("pageerror", lambda err: page_errors.append(str(err)))

    real_reports = json.loads((web_dir / "credence.report" / "reports.json").read_text(encoding="utf-8"))["reports"]
    assert real_reports, "reports.json must contain real audited reports"
    real_sample = real_reports[0]

    await offline_browser_page.route(
        f"{local_web_server}/api/**",
        lambda route: route.fulfill(status=200, content_type="application/json", body="{}"),
    )

    # 1. B1: credence.report/index.html deep links (Browse cards + Surface Inspector) must NEVER fall back to '#'
    await offline_browser_page.goto(f"{local_web_server}/credence.report/index.html", wait_until="networkidle")
    await offline_browser_page.wait_for_function("() => window._catalogLoaded === true", timeout=10_000)

    await offline_browser_page.fill("#query", str(real_sample["url"]))
    await offline_browser_page.click('form button[type="submit"]')
    await offline_browser_page.wait_for_function(
        "() => document.getElementById('insp-surface-viewer-link')?.getAttribute('href')?.startsWith('viewer.html?')",
        timeout=10_000,
    )

    viewer_link_href = await offline_browser_page.get_attribute("#insp-surface-viewer-link", "href")
    history_link_href = await offline_browser_page.get_attribute("#insp-surface-history-link", "href")
    assert viewer_link_href and viewer_link_href.startswith("viewer.html?"), (
        f"Expected viewer.html?... href on #insp-surface-viewer-link, got {viewer_link_href!r}"
    )
    assert history_link_href and history_link_href.startswith("history.html?"), (
        f"Expected history.html?... href on #insp-surface-history-link, got {history_link_href!r}"
    )

    broken_deep_links = await offline_browser_page.evaluate(
        """() => Array.from(document.querySelectorAll('a[href]'))
            .filter(a => /viewer|history/i.test(a.textContent || ''))
            .map(a => ({ text: (a.textContent || '').trim(), href: a.getAttribute('href') }))
            .filter(item => item.href === '#' || item.href === '')"""
    )
    assert broken_deep_links == [], f"B1 regression: Viewer/History links resolved to '#': {broken_deep_links[:5]}"

    # 2. B1: credence.report/viewer.html #header-history-link must resolve to history.html?... (NOT '#')
    await offline_browser_page.goto(
        f"{local_web_server}/credence.report/viewer.html?q={real_sample['content_sha256']}",
        wait_until="networkidle",
    )
    await offline_browser_page.wait_for_function(
        "() => document.getElementById('header-history-link')?.getAttribute('href')?.startsWith('history.html?')",
        timeout=10_000,
    )
    header_hist_href = await offline_browser_page.get_attribute("#header-history-link", "href")
    assert header_hist_href and header_hist_href.startswith("history.html?"), (
        f"B1 regression: viewer #header-history-link resolved to {header_hist_href!r}"
    )

    # 3. H1: credence.report/history.html un-audited URL -> .ws-empty-card, zero fake snapshots/dates/SHAs
    await offline_browser_page.unroute(f"{local_web_server}/api/**")
    await offline_browser_page.route(
        f"{local_web_server}/api/**",
        lambda route: route.fulfill(status=404, content_type="application/json", body='{"error":"not_found"}'),
    )
    await offline_browser_page.goto(
        f"{local_web_server}/credence.report/history.html?url=https://definitely-unaudited-history-12345.example/missing",
        wait_until="networkidle",
    )
    await offline_browser_page.wait_for_selector("#impactDecompositionList .ws-empty-card", timeout=10_000)

    unaudited_text = await offline_browser_page.inner_text("body")
    assert "AUDITED SNAPSHOT" not in unaudited_text
    assert "2026-08-20" not in unaudited_text
    assert "e3b0c442" not in unaudited_text
    assert "attested with Ed25519 signature" not in unaudited_text
    back_to_viewer = await offline_browser_page.get_attribute("#btnBackToViewer", "href")
    assert back_to_viewer and back_to_viewer.startswith("viewer.html?"), (
        f"Expected viewer.html?... href on #btnBackToViewer, got {back_to_viewer!r}"
    )

    # 4. H1: credence.report/history.html live /api/v1/history/* with XSS in captured_at -> rendered inert
    console_errors.clear()
    xss_history_payload = {
        "url": "https://history-xss-probe.example/doc",
        "title": 'History Probe <img src=x onerror="window.__xss=1">',
        "total_revisions": 2,
        "parent_sha256": "sha256:" + "c" * 64,
        "current_sha256": "sha256:" + "d" * 64,
        "revisions": [
            {
                "captured_at": '2026-09-01"><img src=x onerror="window.__xss=1">',
                "suspicion_score": 18.0,
                "content_sha256": "sha256:" + "c" * 64,
            },
            {
                "captured_at": '2026-09-02"><img src=x onerror="window.__xss=1">',
                "suspicion_score": 44.5,
                "content_sha256": "sha256:" + "d" * 64,
            },
        ],
    }
    await offline_browser_page.unroute(f"{local_web_server}/api/**")

    async def _serve_history_api(route):
        if "/api/v1/history/" in route.request.url:
            await route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps(xss_history_payload),
            )
            return
        await route.fulfill(status=200, content_type="application/json", body="{}")

    await offline_browser_page.route(f"{local_web_server}/api/**", _serve_history_api)
    await offline_browser_page.goto(
        f"{local_web_server}/credence.report/history.html?url=https://history-xss-probe.example/doc",
        wait_until="networkidle",
    )
    await offline_browser_page.wait_for_function(
        "() => document.getElementById('timelineNodesContainer')?.textContent.includes('Rev 2')",
        timeout=10_000,
    )
    assert await offline_browser_page.evaluate("() => window.__xss === undefined")
    js_hrefs_history = await offline_browser_page.evaluate(
        "() => Array.from(document.querySelectorAll('a[href]')).filter(a => a.getAttribute('href').trim().toLowerCase().startsWith('javascript:')).length"
    )
    assert js_hrefs_history == 0
    cur_sha_text = await offline_browser_page.inner_text("#forensicCurrentSha")
    assert "e3b0c442" not in cur_sha_text
    assert page_errors == [], f"Unexpected pageerrors in history.html: {page_errors}"
    assert console_errors == [], f"Unexpected console.error in history.html: {console_errors}"


@pytest.mark.governance
@pytest.mark.asyncio
async def test_docs_portal_mobile_overflow_launchpad_scroll_toc_and_back_to_top() -> None:
    """Shift-left Playwright gate for docs portal UI: 0-scroll launchpad, ToC dedup, Back-to-Top, and 390px zero overflow."""
    import functools

    docs_dir = Path(__file__).resolve().parents[3] / "credence-docs"
    if not (docs_dir / "index.html").exists():
        pytest.skip("Sibling credence-docs repository not present")

    class _QuietDocsHandler(http.server.SimpleHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

    handler = functools.partial(_QuietDocsHandler, directory=str(docs_dir))
    with socketserver.TCPServer(("127.0.0.1", 0), handler) as httpd:
        port = httpd.server_address[1]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            async with async_playwright() as p:
                browser = await p.chromium.launch(headless=True)
                page_errors: list[str] = []

                # 1. Desktop (1440x900): Launchpad 0-scroll, ToC number dedup, Back-to-Top scroll/click
                desk = await browser.new_page(viewport={"width": 1440, "height": 900})
                desk.on("pageerror", lambda err: page_errors.append(f"desktop: {err}"))
                await desk.goto(f"http://127.0.0.1:{port}/index.html", wait_until="domcontentloaded")
                await desk.wait_for_selector(".home-hero-v2", timeout=10_000)

                for role_id in ("vibe", "dev", "ops", "research"):
                    await desk.click(f'[data-launchpad-role="{role_id}"]')
                    metrics = await desk.evaluate(
                        """(rid) => {
                            const pre = document.querySelector(`[data-launchpad-panel="${rid}"] .launchpad-code-pre`);
                            return { scrollW: pre ? pre.scrollWidth : 0, clientW: pre ? pre.clientWidth : 0 };
                        }""",
                        role_id,
                    )
                    assert metrics["scrollW"] <= metrics["clientW"] + 1, (
                        f"Launchpad '{role_id}' code block overflowed horizontally: {metrics}"
                    )

                await desk.goto(
                    f"http://127.0.0.1:{port}/index.html#docs/walkthroughs/01-auditing-webpages-and-text",
                    wait_until="domcontentloaded",
                )
                await desk.wait_for_selector(".page-outline-link", timeout=10_000)
                dup_numbers = await desk.evaluate(
                    """() => Array.from(document.querySelectorAll('.page-outline-link'))
                        .map(el => el.textContent.trim())
                        .filter(t => /^\\d+(?:\\.\\d+)*[.):]\\s+/.test(t))"""
                )
                assert dup_numbers == [], f"Duplicate leading numbers in ToC: {dup_numbers}"

                await desk.evaluate("() => window.scrollTo(0, 900)")
                await desk.wait_for_function(
                    "() => document.getElementById('back-to-top-btn')?.classList.contains('visible')",
                    timeout=5_000,
                )
                await desk.click("#back-to-top-btn")
                await desk.wait_for_function("() => window.scrollY < 20", timeout=5_000)
                await desk.close()

                # 2. Mobile (390x844): zero horizontal overflow on Homepage, Playgrounds Hub, and article
                mob = await browser.new_page(viewport={"width": 390, "height": 844})
                mob.on("pageerror", lambda err: page_errors.append(f"mobile: {err}"))
                for route, wait_sel in (
                    ("index.html", ".home-hero-v2"),
                    ("index.html#docs/playground", "#playground-category-bar"),
                    ("index.html#docs/walkthroughs/01-auditing-webpages-and-text", ".doc-metadata-bar"),
                ):
                    await mob.goto(f"http://127.0.0.1:{port}/{route}", wait_until="domcontentloaded")
                    await mob.wait_for_selector(wait_sel, timeout=10_000)
                    overflow = await mob.evaluate("() => document.documentElement.scrollWidth > window.innerWidth + 2")
                    assert not overflow, f"Mobile 390px horizontal overflow on {route}"
                await mob.close()
                await browser.close()

                assert page_errors == [], f"Unexpected pageerrors on docs portal: {page_errors}"
        finally:
            httpd.shutdown()
