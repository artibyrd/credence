"""Hermetic seam unit tests for Plan 8 empirical calibration and grounding fixes.

Validates ($0.00 spend, zero network I/O):
1. Strict emitted G=1.00 invariant: evaluate_snapshot strips ungrounded LLM findings
   from AuditReport.violations before returning.
2. Fallback byline extraction (class*=byline, meta author, JSON-LD, date rejection)
   and full-DOM accountability link detection in extract_clean_content.
3. Specialist prompt calibration directives (DOM accountability status, Use-Mention
   Distinction, SPJ-4.2 body-extraction scope, single-source blotter vs. digest).
4. Single-source law-enforcement / arrest blotter heuristic detection (SPJ-1.3) and
   independent-corroboration suppression guard.
"""

from __future__ import annotations

import json
from typing import Optional

import pytest

from credence.config import COST_PROFILES, CostProfile
from credence.ingestion.extractor import (
    ExtractedContent,
    extract_accountability_links,
    extract_clean_content,
    extract_fallback_byline,
)
from credence.ingestion.hasher import compute_content_sha256, compute_simhash
from credence.ingestion.snapshot import DualCaptureResult
from credence.pipeline.adapters import BaseLLMProvider, LLMResponse
from credence.pipeline.evaluator import evaluate_snapshot
from credence.pipeline.heuristics.ethics import check_spj_heuristics
from credence.pipeline.subagents import build_cluster_specialist_prompt
from credence.taxonomy_loader import TaxonomyRegistry


class _MixedGroundingProvider(BaseLLMProvider):
    """Stub provider returning one verbatim quote and one fabricated quote."""

    def __init__(self, real_quote: str) -> None:
        self.model_name = "stub-mixed-grounding"
        self.real_quote = real_quote

    def has_credentials(self) -> bool:
        return True

    async def generate(
        self,
        prompt: str,
        system_instruction: Optional[str] = None,
        thinking_budget: Optional[int] = None,
        temperature: float = 0.1,
        thinking_level: Optional[str] = None,
    ) -> LLMResponse:
        if "is_satire" in prompt:
            return LLMResponse(
                text='{"is_satire": false, "confidence": 0.99, "classification": "NEWS_ARTICLE", "satire_cues_found": []}',
                prompt_tokens=100,
                completion_tokens=40,
                thinking_tokens=0,
                provider_name="stub",
                model_name=self.model_name,
            )
        if "SPJ-3.1" in prompt:
            payload = {
                "violations": [
                    {
                        "rule_id": "SPJ-3.1",
                        "severity": 4,
                        "confidence": 0.95,
                        "quote_or_element": self.real_quote,
                        "reasoning": "Grounded COI quote.",
                    },
                    {
                        "rule_id": "SPJ-3.2",
                        "severity": 4,
                        "confidence": 0.90,
                        "quote_or_element": "This fabricated quote never appeared anywhere on the page.",
                        "reasoning": "Hallucinated citation that must be stripped.",
                    },
                ]
            }
            return LLMResponse(
                text=json.dumps(payload),
                prompt_tokens=150,
                completion_tokens=80,
                thinking_tokens=0,
                provider_name="stub",
                model_name=self.model_name,
            )
        return LLMResponse(
            text='{"violations": []}',
            prompt_tokens=100,
            completion_tokens=10,
            thinking_tokens=0,
            provider_name="stub",
            model_name=self.model_name,
        )


@pytest.mark.unit
@pytest.mark.asyncio
async def test_evaluate_snapshot_emits_only_grounded_violations(test_registry: TaxonomyRegistry) -> None:
    """AuditReport.violations must strictly enforce G=1.00 by excluding ungrounded LLM findings."""
    real_quote = "The developer financed the outlet while serving on the zoning board."
    body = f"County reporting note. {real_quote} Residents attended Tuesday's hearing."
    extracted = ExtractedContent(
        url="https://civic-example.org/zoning-vote",
        title="Zoning Board Vote",
        byline="Jane Reporter",
        clean_text=body,
        word_count=len(body.split()),
        has_accountability_links=True,
        accountability_links=["/ethics", "/contact"],
    )
    snap = DualCaptureResult(
        url=extracted.url,
        content_sha256=compute_content_sha256(body),
        simhash_64=compute_simhash(body),
        raw_html=f"<html><body><p>{body}</p><footer><a href='/ethics'>Ethics</a></footer></body></html>",
        extracted=extracted,
    )

    report = await evaluate_snapshot(
        snap,
        reg=test_registry,
        sign_result=False,
        profile_override=COST_PROFILES[CostProfile.BALANCED],
        provider=_MixedGroundingProvider(real_quote=real_quote),
    )

    assert len(report.violations) >= 1
    assert all(v.is_grounded for v in report.violations)
    assert any(v.rule_id == "SPJ-3.1" for v in report.violations)
    assert not any("fabricated quote" in v.quote_or_element for v in report.violations)


@pytest.mark.unit
def test_fallback_byline_and_accountability_link_extraction() -> None:
    """extract_clean_content recovers bylines from class*=byline/JSON-LD/meta and detects DOM accountability links."""
    byline_html = """
    <html>
      <head><title>Privacy Audit</title></head>
      <body>
        <header><a href="/about">About</a><a href="/ethics">Ethics</a></header>
        <div class="article-header">
          <div class="byline">By Alex Rivera and Samira Patel</div>
        </div>
        <article>
          <p>Independent researchers tested forty consumer portals for opt-out compliance across state privacy statutes.</p>
          <p>The audit documented broken consent banners and shared findings with state regulators before publication.</p>
        </article>
      </body>
    </html>
    """
    ext = extract_clean_content(byline_html, url="https://investigative-news.org/privacy-audit")
    assert ext.byline is not None and "Alex Rivera" in ext.byline and "Samira Patel" in ext.byline
    assert ext.has_accountability_links is True
    assert "/ethics" in ext.accountability_links

    # Directly verify fallback byline on custom component markup missed by Trafilatura
    spa_html = '<html><body><span class="story-card byline">By Jordan Alvarez</span></body></html>'
    assert extract_fallback_byline(spa_html) == "Jordan Alvarez"

    # Date-only byline elements must be ignored, while JSON-LD author succeeds
    jsonld_html = """
    <html><head>
      <script type="application/ld+json">{"@type": "NewsArticle", "author": {"@type": "Person", "name": "Morgan Lee"}}</script>
    </head><body><span class="byline">August 20, 2026</span></body></html>
    """
    assert extract_fallback_byline(jsonld_html) == "Morgan Lee"

    date_only_html = (
        '<html><body><span class="byline">August 20, 2026</span><span class="byline">By&nbsp;</span></body></html>'
    )
    assert extract_fallback_byline(date_only_html) is None
    assert extract_accountability_links("<html><body><a href='/corrections'>Corrections</a></body></html>") == [
        "/corrections"
    ]


@pytest.mark.unit
def test_cluster_specialist_prompt_includes_calibration_directives(test_registry: TaxonomyRegistry) -> None:
    """Specialist prompt surfaces DOM accountability links and mandatory calibration directives."""
    clusters = test_registry.get_granular_evaluation_clusters(max_rules_per_cluster=6)
    extracted = ExtractedContent(
        url="https://newsroom.org/dark-patterns-investigation",
        title="How Subscription Sites Use Dark Patterns",
        byline="Jordan Kim",
        clean_text="Our investigation documented deceptive dark patterns across retail checkout flows.",
        word_count=11,
        has_accountability_links=True,
        accountability_links=["/about", "/ethics"],
    )
    prompt = build_cluster_specialist_prompt(clusters[0], extracted, domain_name="JOURNALISTIC_ETHICS")
    assert "Present in full DOM (/about, /ethics)" in prompt
    assert "Use-Mention Distinction" in prompt
    assert "Body-Only Extraction Scope (`SPJ-4.2`)" in prompt
    assert "Single-Source Blotter vs. News Digest" in prompt


@pytest.mark.unit
def test_single_source_police_blotter_heuristic_and_corroboration_guard(test_registry: TaxonomyRegistry) -> None:
    """Single-source agency/arrest blotter triggers SPJ-1.3, while corroborated reporting does not."""
    blotter_text = (
        "A bicyclist died after a highway crash Sunday night. "
        "The State Department of Public Safety said a pickup struck the rider near milepost 169. "
        "The driver was arrested on suspicion of driving under the influence, DPS said."
    )
    ext_blotter = ExtractedContent(
        url="https://local-news.org/crash-brief",
        title="Bicyclist dead after highway crash",
        byline="Taylor Reporter",
        clean_text=blotter_text,
        word_count=len(blotter_text.split()),
    )
    findings = check_spj_heuristics(ext_blotter, f"<html><body><p>{blotter_text}</p></body></html>", test_registry)
    assert any(f.rule_id == "SPJ-1.3" for f in findings)

    corroborated_text = (
        blotter_text + " A defense attorney for the driver disputed the preliminary account, "
        "and an eyewitness told reporters the roadway lighting was out."
    )
    ext_corr = ExtractedContent(
        url="https://local-news.org/crash-followup",
        title="Witnesses and defense attorney weigh in on highway crash",
        byline="Taylor Reporter",
        clean_text=corroborated_text,
        word_count=len(corroborated_text.split()),
    )
    corr_findings = check_spj_heuristics(
        ext_corr, f"<html><body><p>{corroborated_text}</p></body></html>", test_registry
    )
    assert not any(f.rule_id == "SPJ-1.3" for f in corr_findings)
