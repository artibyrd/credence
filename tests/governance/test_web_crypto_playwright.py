"""Headless Playwright behavioral verification for P0-6: Real WebCrypto UI & <credence-badge>.

Exercises real Chromium WebCrypto (`window.crypto.subtle`) against an ephemeral local HTTP
server serving `credence/web/` — proving valid Genesis-signed reports verify, 1-byte-tampered
reports fail closed (`❌ SIGNATURE MISMATCH`), unknown-key signers are visually flagged as
untrusted, unsigned CAS fallbacks compare real SHA-256 digests, and `<credence-badge>` boots
fail-closed (`UNVERIFIED`, `score: null`, `isHashMatch: false`).
"""

from __future__ import annotations

import base64
import copy
import hashlib
import http.server
import json
import re
import socketserver
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import AsyncGenerator, Generator

import pytest
from playwright.async_api import Page, async_playwright

from credence.identity import (
    extract_signable_payload,
    load_or_create_node_identity,
    sign_audit_report,
)
from credence.pipeline.schemas import AuditReport

REPO_ROOT = Path(__file__).resolve().parents[2]
WEB_DIR = REPO_ROOT / "web"
DOCS_DIR = REPO_ROOT.parent / "credence-docs"

_BADGE_HARNESS_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <title>Credence Badge Behavioral Harness</title>
  <script type="module" src="/assets/credence-widget.js"></script>
</head>
<body>
  <div id="mount">
    <credence-badge id="b-empty"></credence-badge>
    <credence-badge id="b-spoof" status="VERIFIED" score="100.0"></credence-badge>
    <credence-badge id="b-valid"></credence-badge>
    <credence-badge id="b-tampered"></credence-badge>
    <credence-badge id="b-untrusted"></credence-badge>
    <credence-badge id="b-docs"></credence-badge>
  </div>
</body>
</html>
"""


class _QuietWebHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(WEB_DIR), **kwargs)

    def do_GET(self):
        if self.path.split("?")[0] == "/__badge_harness.html":
            body = _BADGE_HARNESS_HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        return super().do_GET()

    def end_headers(self):
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        super().end_headers()

    def log_message(self, format, *args):
        pass


class _ReusableTCPServer(socketserver.TCPServer):
    allow_reuse_address = True


@pytest.fixture(scope="module")
def web_server() -> Generator[str, None, None]:
    """Serve `credence/web/` on an ephemeral localhost port for Playwright tests."""
    server = _ReusableTCPServer(("127.0.0.1", 0), _QuietWebHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{port}"
    server.shutdown()
    server.server_close()


@pytest.fixture
async def browser_page() -> AsyncGenerator[Page, None]:
    """Launch headless Chromium with clean page context and guaranteed teardown."""
    async with async_playwright() as p:
        browser = await p.chromium.launch(
            headless=True,
            args=[
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--disable-gpu",
                "--disable-setuid-sandbox",
            ],
        )
        page = await browser.new_page(viewport={"width": 1280, "height": 800})
        try:
            yield page
        finally:
            await page.close()
            await browser.close()


def _b64url_json(obj: dict) -> str:
    raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _load_first_signed_catalog_report() -> dict:
    reports_data = json.loads((WEB_DIR / "credence.report" / "reports.json").read_text(encoding="utf-8"))
    return copy.deepcopy(reports_data["reports"][0])


def _make_ephemeral_self_signed_report(tmp_path: Path) -> tuple[dict, str]:
    identity = load_or_create_node_identity(tmp_path / "ephemeral_sovereign.key")
    report = AuditReport(
        url="https://sovereign-node.example.org/independent-audit",
        content_sha256="sha256:" + "a" * 64,
        simhash_64="0x1122334455667788",
        audited_at=datetime(2026, 8, 28, 12, 0, 0, tzinfo=timezone.utc),
        suspicion_score=9.5,
        suspicion_density=1.2,
        confidence_score=0.96,
        classification="CLEAN",
        is_satire=False,
        content_type="NEWS_ARTICLE",
        violations=[],
        taxonomies_used={"spj_ethics": "sha256:test"},
        quota_preserved=False,
        evaluation_method="llm_multi_agent",
    )
    signed = sign_audit_report(report, identity)
    sp = extract_signable_payload(signed)
    return (
        {
            **sp,
            "id": sp["url"],
            "title": "Sovereign Node Signed Audit",
            "signable_payload": copy.deepcopy(sp),
            "node_pubkey": signed.node_pubkey,
            "node_signature": signed.node_signature,
        },
        identity.public_key_hex,
    )


@pytest.mark.governance
@pytest.mark.integration
@pytest.mark.asyncio
async def test_viewer_html_real_ed25519_valid_tampered_untrusted_and_unsigned(
    browser_page: Page,
    web_server: str,
    tmp_path: Path,
) -> None:
    """Verify viewer.html renders real WebCrypto verdicts for valid, 1-byte tampered, untrusted, and unsigned reports."""
    pageerrors: list[str] = []
    browser_page.on("pageerror", lambda err: pageerrors.append(str(err)))

    valid_report = _load_first_signed_catalog_report()

    # 1. Valid Genesis-signed report loaded via reports.json query param
    await browser_page.goto(
        f"{web_server}/credence.report/viewer.html?q={valid_report['content_sha256']}",
        wait_until="domcontentloaded",
    )
    await browser_page.wait_for_function(
        """() => {
            const el = document.getElementById('signature-status');
            return el && el.dataset.verifyState && el.dataset.verifyState !== 'verifying';
        }""",
        timeout=10_000,
    )
    sig_text_valid = (await browser_page.inner_text("#signature-status")).strip()
    assert "✅ ED25519 VERIFIED" in sig_text_valid, f"Expected valid Genesis badge, got: {sig_text_valid!r}"
    score_text = (await browser_page.inner_text("#suspicion-score")).strip()
    assert score_text == f"{float(valid_report['signable_payload']['suspicion_score']):.1f}"

    # 2. 1-byte tampered signed report (suspicion_score mutated after signing)
    tampered = copy.deepcopy(valid_report)
    tampered["suspicion_score"] = 6.1
    tampered["signable_payload"]["suspicion_score"] = 6.1
    await browser_page.goto(
        f"{web_server}/credence.report/viewer.html#data={_b64url_json(tampered)}",
        wait_until="domcontentloaded",
    )
    await browser_page.wait_for_function(
        """() => {
            const el = document.getElementById('signature-status');
            return el && el.dataset.verifyState === 'mismatch';
        }""",
        timeout=10_000,
    )
    sig_text_tampered = (await browser_page.inner_text("#signature-status")).strip()
    assert "❌ SIGNATURE MISMATCH" in sig_text_tampered
    assert "ED25519 VERIFIED" not in sig_text_tampered

    # 3. Unknown-key self-signed report must visibly flag untrusted signer (never Genesis verified)
    self_signed, ephemeral_pub = _make_ephemeral_self_signed_report(tmp_path)
    await browser_page.goto(
        f"{web_server}/credence.report/viewer.html#data={_b64url_json(self_signed)}",
        wait_until="domcontentloaded",
    )
    await browser_page.wait_for_function(
        """() => {
            const el = document.getElementById('signature-status');
            return el && el.dataset.verifyState === 'verified-untrusted';
        }""",
        timeout=10_000,
    )
    sig_text_untrusted = (await browser_page.inner_text("#signature-status")).strip()
    assert "UNTRUSTED SIGNER" in sig_text_untrusted
    assert ephemeral_pub[:8] in sig_text_untrusted
    assert "✅ ED25519 VERIFIED" not in sig_text_untrusted

    # 4. Unsigned report with matching CAS hash vs mismatched vs absent source text
    prose = "Independent forensic article text for CAS verification."
    good_sha = "sha256:" + hashlib.sha256(prose.encode("utf-8")).hexdigest()
    unsigned_match = {
        "url": "https://unsigned.example.org/cas-match",
        "title": "Unsigned CAS Match",
        "content_sha256": good_sha,
        "suspicion_score": 5.0,
        "suspicion_density": 0.0,
        "classification": "CLEAN",
        "violations": [],
        "article_text": prose,
    }
    await browser_page.goto(
        f"{web_server}/credence.report/viewer.html#data={_b64url_json(unsigned_match)}",
        wait_until="domcontentloaded",
    )
    await browser_page.wait_for_function(
        "() => document.getElementById('signature-status')?.dataset.verifyState === 'unsigned-cas-match'",
        timeout=10_000,
    )
    assert "⚠️ UNSIGNED — CAS HASH MATCH" in (await browser_page.inner_text("#signature-status"))

    unsigned_mismatch = {**unsigned_match, "article_text": prose + " TAMPERED"}
    await browser_page.goto(
        f"{web_server}/credence.report/viewer.html#data={_b64url_json(unsigned_mismatch)}",
        wait_until="domcontentloaded",
    )
    await browser_page.wait_for_function(
        "() => document.getElementById('signature-status')?.dataset.verifyState === 'unsigned-cas-mismatch'",
        timeout=10_000,
    )
    assert "❌ CAS HASH MISMATCH" in (await browser_page.inner_text("#signature-status"))

    # 5. Split-view outer-field spoof (outer suspicion_score mutated while signable_payload stays intact) -> ❌ SIGNATURE MISMATCH
    split_spoof = copy.deepcopy(valid_report)
    split_spoof["suspicion_score"] = 0.0
    await browser_page.goto(
        f"{web_server}/credence.report/viewer.html#data={_b64url_json(split_spoof)}",
        wait_until="domcontentloaded",
    )
    await browser_page.wait_for_function(
        "() => document.getElementById('signature-status')?.dataset.verifyState === 'mismatch'",
        timeout=10_000,
    )
    assert "❌ SIGNATURE MISMATCH" in (await browser_page.inner_text("#signature-status"))

    # 6. Missing verifier module -> fail-closed ❌ VERIFICATION UNAVAILABLE (never fake signed badge)
    await browser_page.evaluate(
        """(rep) => {
            const orig = window.CredenceWS;
            window.CredenceWS = {};
            try {
                window.location.hash = 'data=' + rep;
            } finally {
                window._savedCredenceWS = orig;
            }
        }""",
        _b64url_json(valid_report),
    )
    await browser_page.wait_for_function(
        "() => document.getElementById('signature-status')?.dataset.verifyState === 'unavailable'",
        timeout=10_000,
    )
    unavail_text = (await browser_page.inner_text("#signature-status")).strip()
    assert "❌ VERIFICATION UNAVAILABLE" in unavail_text
    assert "SIGNED" not in unavail_text
    assert "VERIFIED" not in unavail_text
    await browser_page.evaluate("() => { if (window._savedCredenceWS) window.CredenceWS = window._savedCredenceWS; }")

    # 7. B4 DOM XSS regression: attacker-supplied #data= with <img onerror=...> across all report fields must NOT execute JS
    xss_img = '<img src=x onerror="window.__credenceXssCount=(window.__credenceXssCount||0)+1">'
    xss_payload = {
        "url": "https://attacker.example/xss-probe",
        "title": f"Probe {xss_img}",
        "content_sha256": "sha256:" + "0" * 64,
        "suspicion_score": 82.0,
        "suspicion_density": 9.5,
        "classification": f"DECEPTIVE {xss_img}",
        "article_text": f"Quoted body text {xss_img} end.",
        "violations": [
            {
                "rule_id": f"SPJ-1 {xss_img}",
                "domain": f"JOURNALISTIC_ETHICS {xss_img}",
                "rule_uri": f"javascript:alert(1) {xss_img}",
                "severity": f"5 {xss_img}",
                "quote_or_element": f"Quoted body text {xss_img}",
                "reasoning": f"Reason {xss_img}",
            },
            {
                "rule_id": f"FALLACY-1 {xss_img}",
                "domain": "LOGICAL_FALLACY",
                "rule_uri": f"https://credence.foundation/rule/{xss_img}",
                "severity": 4,
                "quote_or_element": "end.",
                "reasoning": "Summary check",
            },
        ],
    }
    await browser_page.evaluate("() => { window.__credenceXssCount = 0; }")
    await browser_page.goto(
        f"{web_server}/credence.report/viewer.html#data={_b64url_json(xss_payload)}",
        wait_until="domcontentloaded",
    )
    await browser_page.wait_for_function(
        "() => document.querySelectorAll('#violations-container .violation-card').length === 2",
        timeout=10_000,
    )
    await browser_page.evaluate("() => { if (window.inspectFinding) window.inspectFinding(0); }")
    await browser_page.wait_for_timeout(150)
    xss_count = await browser_page.evaluate("() => window.__credenceXssCount || 0")
    assert xss_count == 0, f"B4 DOM XSS regression: onerror handler executed {xss_count} time(s)"
    viol_html = await browser_page.inner_html("#violations-container")
    assert "javascript:alert(1)" not in viol_html, "Non-http(s) javascript: rule_uri must be blocked"

    assert pageerrors == [], f"Unexpected pageerror exceptions in viewer.html: {pageerrors}"


@pytest.mark.governance
@pytest.mark.integration
@pytest.mark.asyncio
async def test_report_index_html_real_ed25519_and_unsigned_cas_branches(
    browser_page: Page,
    web_server: str,
    tmp_path: Path,
) -> None:
    """Verify credence.report/index.html auto-runs WebCrypto verification via real UI clicks and URL searches."""
    pageerrors: list[str] = []
    browser_page.on("pageerror", lambda err: pageerrors.append(str(err)))

    reports_payload = json.loads((WEB_DIR / "credence.report" / "reports.json").read_text(encoding="utf-8"))
    valid_report = copy.deepcopy(reports_payload["reports"][0])
    self_signed, ephemeral_pub = _make_ephemeral_self_signed_report(tmp_path)

    tampered = copy.deepcopy(valid_report)
    tampered["url"] = "https://tampered.example.org/mutated-score"
    tampered["id"] = tampered["url"]
    tampered["suspicion_score"] = 6.1
    tampered["signable_payload"]["suspicion_score"] = 6.1

    prose = "Exact verified source prose for index.html CAS check."
    real_sha = "sha256:" + hashlib.sha256(prose.encode("utf-8")).hexdigest()
    unsigned_match = {
        "url": "https://unsigned.example.org/cas-match",
        "title": "Unsigned CAS Match",
        "content_sha256": real_sha,
        "suspicion_score": 4.0,
        "classification": "CLEAN",
        "violations": [],
        "article_text": prose,
    }
    unsigned_mismatch = {
        "url": "https://unsigned.example.org/cas-mismatch",
        "title": "Unsigned CAS Mismatch",
        "content_sha256": real_sha,
        "suspicion_score": 4.0,
        "classification": "CLEAN",
        "violations": [],
        "article_text": prose + "!",
    }
    unsigned_bad_sha = {
        "url": "https://unsigned.example.org/cas-badsha",
        "title": "Unsigned Malformed SHA",
        "content_sha256": "not-valid-hex",
        "suspicion_score": 4.0,
        "classification": "CLEAN",
        "violations": [],
        "article_text": prose,
    }
    unsigned_unchecked = {
        "url": "https://unsigned.example.org/cas-empty",
        "title": "Unsigned Missing Source Text",
        "content_sha256": real_sha,
        "suspicion_score": 4.0,
        "classification": "CLEAN",
        "violations": [],
        "article_text": "",
    }

    augmented_catalog = {
        **reports_payload,
        "reports": [
            *reports_payload["reports"],
            tampered,
            self_signed,
            unsigned_match,
            unsigned_mismatch,
            unsigned_bad_sha,
            unsigned_unchecked,
        ],
    }

    async def _serve_augmented_reports(route):
        await route.fulfill(
            status=200,
            content_type="application/json; charset=utf-8",
            body=json.dumps(augmented_catalog),
        )

    await browser_page.route("**/credence.report/reports.json*", _serve_augmented_reports)

    await browser_page.goto(f"{web_server}/credence.report/index.html", wait_until="domcontentloaded")
    await browser_page.wait_for_function(
        "() => Boolean(window.CredenceWS && window.CredenceWS.verifyAuditReport && window._catalogLoaded === true)",
        timeout=10_000,
    )

    async def _submit_url_search(url: str, expected_state: str) -> str:
        await browser_page.fill("#query", url)
        await browser_page.click('form button[type="submit"]')
        await browser_page.wait_for_function(
            "(expected) => document.getElementById('crypto-verify-result')?.dataset.verifyState === expected",
            arg=expected_state,
            timeout=10_000,
        )
        assert await browser_page.is_visible("#crypto-verify-result"), (
            f"#crypto-verify-result must be visible in inspector for {url}"
        )
        return (await browser_page.inner_text("#crypto-verify-result")).strip()

    # 1. Real user click on signed catalog .selection-card (B5 + B6, delegated data-inspect-url)
    await browser_page.click('.selection-card[data-inspect-url*="copper-sky-land-sale-is-no-scandal"]')
    await browser_page.wait_for_function(
        "() => document.getElementById('crypto-verify-result')?.dataset.verifyState === 'verified-trusted'",
        timeout=10_000,
    )
    assert await browser_page.is_visible("#crypto-verify-result")
    overlap_res = (await browser_page.inner_text("#crypto-verify-result")).strip()
    assert "✅ ED25519 VERIFIED" in overlap_res, f"Expected ED25519 VERIFIED on card click, got: {overlap_res!r}"
    diff_chip = (await browser_page.inner_text("#insp-diff-crypto-chip")).strip()
    assert "Ed25519 Verified" in diff_chip
    overlap_viols = await browser_page.inner_text("#insp-violations-list")
    overlap_quotes = await browser_page.inner_text("#insp-quotes-list")
    overlap_badge = (await browser_page.inner_text("#insp-badge")).strip()
    assert "Your candidate won. Now you are searching for a scandal that does not exist." in overlap_viols
    assert "InMaricopa Staff" in overlap_quotes
    assert "Councilmember Vincent Manfredi voted" not in overlap_viols
    assert "By Staff Reporter" not in overlap_viols
    assert "DECEPTIVE • 3 VIOLATIONS" not in overlap_badge

    # Verify the Deep Spectrum "Run Live Signature Proof" button works cleanly when clicked
    await browser_page.click("#step-lens-spectrum")
    await browser_page.click("#btn-webcrypto-verify-action")
    await browser_page.wait_for_function(
        "() => document.getElementById('crypto-verify-result')?.dataset.verifyState === 'verified-trusted'",
        timeout=10_000,
    )
    await browser_page.click("#step-lens-surface")

    # 2. 1-byte tampered signed report via real URL search submit -> ❌ SIGNATURE MISMATCH
    res_tampered = await _submit_url_search(tampered["url"], "mismatch")
    assert "❌ SIGNATURE MISMATCH" in res_tampered
    assert "ED25519 VERIFIED" not in res_tampered
    assert "CAS Verification Passed" not in res_tampered
    tampered_chip = (await browser_page.inner_text("#insp-diff-crypto-chip")).strip()
    assert "Signature Mismatch" in tampered_chip
    assert "Ed25519 Signed" not in tampered_chip

    # 3. Unknown-key self-signed report via real URL search submit -> ⚠️ ED25519 VALID — UNTRUSTED SIGNER
    res_untrusted = await _submit_url_search(self_signed["url"], "verified-untrusted")
    assert "UNTRUSTED SIGNER" in res_untrusted
    assert ephemeral_pub[:8] in res_untrusted
    assert "✅ ED25519 VERIFIED" not in res_untrusted

    # 4a. Unsigned CAS match via real URL search submit
    res_cas_match = await _submit_url_search(str(unsigned_match["url"]), "unsigned-cas-match")
    assert "⚠️ UNSIGNED — CAS HASH MATCH" in res_cas_match
    assert "CAS Verification Passed" not in res_cas_match

    # 4b. Unsigned CAS mismatch (tampered text & malformed sha) via real URL search submit
    res_cas_mismatch = await _submit_url_search(str(unsigned_mismatch["url"]), "unsigned-cas-mismatch")
    assert "❌ CAS HASH MISMATCH" in res_cas_mismatch

    res_bad_sha = await _submit_url_search(str(unsigned_bad_sha["url"]), "unsigned-cas-mismatch")
    assert "❌ CAS HASH MISMATCH" in res_bad_sha

    # 4c. Unsigned missing source text via real URL search submit -> ⚠️ UNSIGNED — HASH NOT CHECKED
    res_cas_unchecked = await _submit_url_search(str(unsigned_unchecked["url"]), "unsigned-unchecked")
    assert "⚠️ UNSIGNED — HASH NOT CHECKED" in res_cas_unchecked

    assert pageerrors == [], f"Unexpected pageerror exceptions in index.html: {pageerrors}"


@pytest.mark.governance
@pytest.mark.integration
@pytest.mark.asyncio
async def test_credence_badge_widget_fail_closed_and_real_webcrypto(
    browser_page: Page,
    web_server: str,
    tmp_path: Path,
) -> None:
    """Verify <credence-badge> boots fail-closed (UNVERIFIED) and transitions only after real WebCrypto Ed25519 verification."""
    pageerrors: list[str] = []
    browser_page.on("pageerror", lambda err: pageerrors.append(str(err)))

    valid_report = _load_first_signed_catalog_report()
    tampered_report = copy.deepcopy(valid_report)
    tampered_report["suspicion_score"] = 6.1
    tampered_report["signable_payload"]["suspicion_score"] = 6.1
    self_signed, ephemeral_pub = _make_ephemeral_self_signed_report(tmp_path)

    docs_receipt = None
    docs_att_file = DOCS_DIR / "assets" / "attestations.json"
    if docs_att_file.is_file():
        docs_manifest = json.loads(docs_att_file.read_text(encoding="utf-8"))
        docs_receipt = next(iter(docs_manifest.values()))

    await browser_page.goto(f"{web_server}/__badge_harness.html", wait_until="networkidle")
    await browser_page.wait_for_function("() => Boolean(customElements.get('credence-badge'))", timeout=10_000)

    # 1. Empty badge and attribute-spoofed badge MUST stay fail-closed UNVERIFIED
    for badge_id in ("b-empty", "b-spoof"):
        snap = await browser_page.evaluate(
            """(id) => {
                const el = document.getElementById(id);
                const pill = el.shadowRoot.getElementById('badgePill');
                return {
                    status: el.state.status,
                    score: el.state.score,
                    isHashMatch: el.state.isHashMatch,
                    pillText: pill ? pill.textContent.trim() : '',
                };
            }""",
            badge_id,
        )
        assert snap["status"] == "UNVERIFIED", f"{badge_id} must boot UNVERIFIED, got {snap}"
        assert snap["score"] is None, f"{badge_id} score must be null when unverified, got {snap}"
        assert snap["isHashMatch"] is False
        assert "UNVERIFIED" in snap["pillText"]
        assert re.search(r"(?<!UN)VERIFIED", snap["pillText"]) is None
        assert "100.0" not in snap["pillText"]

    # 2. D3 Cross-URL receipt replay defense: genuine Genesis receipt mounted on unrelated host/path MUST show OTHER_URL
    await browser_page.evaluate(
        """(rep) => {
            const el = document.getElementById('b-valid');
            // Even if embedding page spoofs url="..." to match the receipt, window.location is the sole anchor
            el.setAttribute('url', rep.url);
            el.setAttribute('receipt', JSON.stringify(rep));
        }""",
        valid_report,
    )
    await browser_page.wait_for_function(
        "() => document.getElementById('b-valid').state.status === 'OTHER_URL'",
        timeout=10_000,
    )
    replay_snap = await browser_page.evaluate(
        """() => {
            const el = document.getElementById('b-valid');
            return {
                status: el.state.status,
                isUrlMatch: el.state.isUrlMatch,
                signatureValid: el.state.signatureValid,
                trustedSigner: el.state.trustedSigner,
                pillText: el.shadowRoot.getElementById('badgePill').textContent.trim(),
            };
        }"""
    )
    assert replay_snap["status"] == "OTHER_URL"
    assert replay_snap["isUrlMatch"] is False
    assert replay_snap["signatureValid"] is True
    assert replay_snap["trustedSigner"] is True
    assert "VERIFIED · OTHER URL" in replay_snap["pillText"]
    assert "Clean · VERIFIED" not in replay_snap["pillText"]

    # 3. 1-byte tampered receipt -> fails closed as SIGNATURE_MISMATCH
    await browser_page.evaluate(
        "(rep) => document.getElementById('b-tampered').setAttribute('receipt', JSON.stringify(rep))",
        tampered_report,
    )
    await browser_page.wait_for_function(
        "() => document.getElementById('b-tampered').state.status === 'SIGNATURE_MISMATCH'",
        timeout=10_000,
    )
    tampered_snap = await browser_page.evaluate(
        """() => {
            const el = document.getElementById('b-tampered');
            return {
                status: el.state.status,
                score: el.state.score,
                signatureValid: el.state.signatureValid,
                trustedSigner: el.state.trustedSigner,
                pillText: el.shadowRoot.getElementById('badgePill').textContent.trim(),
            };
        }"""
    )
    assert tampered_snap["status"] == "SIGNATURE_MISMATCH"
    assert tampered_snap["score"] is None
    assert tampered_snap["signatureValid"] is False
    assert tampered_snap["trustedSigner"] is False
    assert "SIGNATURE MISMATCH" in tampered_snap["pillText"]

    # 4. Unknown-key self-signed receipt -> UNTRUSTED_SIGNER
    await browser_page.evaluate(
        "(rep) => document.getElementById('b-untrusted').setAttribute('receipt', JSON.stringify(rep))",
        self_signed,
    )
    await browser_page.wait_for_function(
        "() => document.getElementById('b-untrusted').state.status === 'UNTRUSTED_SIGNER'",
        timeout=10_000,
    )
    untrusted_snap = await browser_page.evaluate(
        """() => {
            const el = document.getElementById('b-untrusted');
            return {
                status: el.state.status,
                signatureValid: el.state.signatureValid,
                trustedSigner: el.state.trustedSigner,
                pillText: el.shadowRoot.getElementById('badgePill').textContent.trim(),
            };
        }"""
    )
    assert untrusted_snap["status"] == "UNTRUSTED_SIGNER"
    assert untrusted_snap["signatureValid"] is True
    assert untrusted_snap["trustedSigner"] is False
    assert "UNTRUSTED SIGNER" in untrusted_snap["pillText"]
    assert ephemeral_pub[:8] in untrusted_snap["pillText"]

    # 5. URL-bound AuditReport verification on matching origin+path (via hermetic page.route, zero external network)
    widget_js_bytes = (WEB_DIR / "assets" / "credence-widget.js").read_bytes()

    async def _serve_routed_badge_page(route):
        req_url = route.request.url
        if req_url.endswith("/assets/credence-widget.js"):
            await route.fulfill(status=200, content_type="application/javascript; charset=utf-8", body=widget_js_bytes)
            return
        await route.fulfill(status=200, content_type="text/html; charset=utf-8", body=_BADGE_HARNESS_HTML)

    await browser_page.route("https://inmaricopa.com/**", _serve_routed_badge_page)
    await browser_page.route("https://miracle-pills.example/**", _serve_routed_badge_page)
    await browser_page.route("https://docs.credence.run/**", _serve_routed_badge_page)
    await browser_page.route("https://dev.credence.run/**", _serve_routed_badge_page)

    await browser_page.goto(valid_report["url"], wait_until="networkidle")
    await browser_page.wait_for_function("() => Boolean(customElements.get('credence-badge'))", timeout=10_000)
    await browser_page.evaluate(
        "(rep) => document.getElementById('b-valid').setAttribute('receipt', JSON.stringify(rep))",
        valid_report,
    )
    await browser_page.wait_for_function(
        "() => document.getElementById('b-valid').state.status === 'VERIFIED'",
        timeout=10_000,
    )
    matched_snap = await browser_page.evaluate(
        """() => {
            const el = document.getElementById('b-valid');
            return {
                status: el.state.status,
                score: el.state.score,
                isUrlMatch: el.state.isUrlMatch,
                signatureValid: el.state.signatureValid,
                trustedSigner: el.state.trustedSigner,
                pillText: el.shadowRoot.getElementById('badgePill').textContent.trim(),
            };
        }"""
    )
    assert matched_snap["status"] == "VERIFIED"
    assert matched_snap["isUrlMatch"] is True
    assert matched_snap["signatureValid"] is True
    assert matched_snap["trustedSigner"] is True
    expected_trust = round(100.0 - float(valid_report["signable_payload"]["suspicion_score"]), 1)
    assert matched_snap["score"] == expected_trust
    assert "Clean · VERIFIED" in matched_snap["pillText"]
    assert "OTHER URL" not in matched_snap["pillText"]

    # 6. Cross-domain replay of genuine propublica.org Genesis receipt onto miracle-pills.example -> OTHER_URL
    reports_data = json.loads((WEB_DIR / "credence.report" / "reports.json").read_text(encoding="utf-8"))
    propublica_report = next(
        (r for r in reports_data["reports"] if "propublica.org" in str(r.get("url", ""))),
        valid_report,
    )
    await browser_page.goto("https://miracle-pills.example/miracle-cure", wait_until="networkidle")
    await browser_page.wait_for_function("() => Boolean(customElements.get('credence-badge'))", timeout=10_000)
    await browser_page.evaluate(
        """(rep) => {
            const el = document.getElementById('b-valid');
            el.setAttribute('url', rep.url);
            el.setAttribute('receipt', JSON.stringify(rep));
        }""",
        propublica_report,
    )
    await browser_page.wait_for_function(
        "() => document.getElementById('b-valid').state.status === 'OTHER_URL'",
        timeout=10_000,
    )
    cross_snap = await browser_page.evaluate(
        """() => {
            const el = document.getElementById('b-valid');
            return {
                status: el.state.status,
                isUrlMatch: el.state.isUrlMatch,
                pillText: el.shadowRoot.getElementById('badgePill').textContent.trim(),
            };
        }"""
    )
    assert cross_snap["status"] == "OTHER_URL"
    assert cross_snap["isUrlMatch"] is False
    assert "VERIFIED · OTHER URL" in cross_snap["pillText"]
    assert "Clean · VERIFIED" not in cross_snap["pillText"]

    # 7. Valid docs self-audit receipt on matching docs.credence.run slug -> VERIFIED,
    #    1-byte tampered docs receipt -> SIGNATURE_MISMATCH, and removeAttribute -> UNVERIFIED
    if docs_receipt is not None:
        doc_slug = str(docs_receipt["origin_url"]).split("#", 1)[-1]
        await browser_page.goto(f"https://docs.credence.run/agentic/{doc_slug}", wait_until="networkidle")
        await browser_page.wait_for_function("() => Boolean(customElements.get('credence-badge'))", timeout=10_000)
        await browser_page.evaluate(
            "(rep) => document.getElementById('b-docs').setAttribute('receipt', JSON.stringify(rep))",
            docs_receipt,
        )
        await browser_page.wait_for_function(
            "() => document.getElementById('b-docs').state.status === 'VERIFIED'",
            timeout=10_000,
        )
        docs_url_match = await browser_page.evaluate("() => document.getElementById('b-docs').state.isUrlMatch")
        assert docs_url_match is True

        # 7b. Dev preview docs host (dev.credence.run/docs/...) MUST verify cleanly while wrong slug stays OTHER_URL
        await browser_page.goto(f"https://dev.credence.run/docs/agentic/{doc_slug}", wait_until="networkidle")
        await browser_page.wait_for_function("() => Boolean(customElements.get('credence-badge'))", timeout=10_000)
        await browser_page.evaluate(
            "(rep) => document.getElementById('b-docs').setAttribute('receipt', JSON.stringify(rep))",
            docs_receipt,
        )
        await browser_page.wait_for_function(
            "() => document.getElementById('b-docs').state.status === 'VERIFIED'",
            timeout=10_000,
        )

        await browser_page.goto("https://dev.credence.run/docs/agentic/unrelated-slug", wait_until="networkidle")
        await browser_page.wait_for_function("() => Boolean(customElements.get('credence-badge'))", timeout=10_000)
        await browser_page.evaluate(
            "(rep) => document.getElementById('b-docs').setAttribute('receipt', JSON.stringify(rep))",
            docs_receipt,
        )
        await browser_page.wait_for_function(
            "() => document.getElementById('b-docs').state.status === 'OTHER_URL'",
            timeout=10_000,
        )

        await browser_page.goto(f"https://docs.credence.run/agentic/{doc_slug}", wait_until="networkidle")
        await browser_page.wait_for_function("() => Boolean(customElements.get('credence-badge'))", timeout=10_000)

        tampered_docs = {**docs_receipt, "suspicion_score": 1.0}
        await browser_page.evaluate(
            "(rep) => document.getElementById('b-docs').setAttribute('receipt', JSON.stringify(rep))",
            tampered_docs,
        )
        await browser_page.wait_for_function(
            "() => document.getElementById('b-docs').state.status === 'SIGNATURE_MISMATCH'",
            timeout=10_000,
        )
        await browser_page.evaluate("() => document.getElementById('b-docs').removeAttribute('receipt')")
        reset_status = await browser_page.evaluate("() => document.getElementById('b-docs').state.status")
        assert reset_status == "UNVERIFIED"

    assert pageerrors == [], f"Unexpected pageerror exceptions in credence-widget.js: {pageerrors}"
