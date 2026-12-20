"""Hermetic seam unit tests for real CostProfile model routing, triage, and ambiguity escalation.

Verifies ($0.00 spend, zero network I/O):
1. BALANCED clean articles execute primary/triage (`gemini-4-hydrogen`) without wasting escalation calls.
2. BALANCED ambiguous intermediate score bands escalate to `gemini-4-neon` and merge grounded findings.
3. ULTRA executes full 3-tier routing: `gemini-4-hydrogen` triage -> `gemini-4-neon` primary -> `gemini-4-carbon`
   deep verification escalation, with accurate per-model SQLite TokenUsage attribution.
4. Explicitly injected providers stay isolated (zero ambient env override).
5. OFFLINE profile makes zero LLM calls even when API keys are set.
"""

from __future__ import annotations

import json
import re
from typing import Any, List, Tuple
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from credence.config import COST_PROFILES, CostProfile
from credence.ingestion.extractor import ExtractedContent
from credence.ingestion.hasher import compute_content_sha256, compute_simhash
from credence.ingestion.snapshot import DualCaptureResult
from credence.models import TokenUsage
from credence.pipeline.adapters import GeminiProvider
from credence.pipeline.evaluator import evaluate_snapshot
from credence.taxonomy_loader import TaxonomyRegistry

_MODEL_URL_RE = re.compile(r"/models/([^:/]+):generateContent")


def _make_snapshot(
    text: str, title: str = "Civic Infrastructure Report", byline: str = "Elena Vasquez"
) -> DualCaptureResult:
    return DualCaptureResult(
        url="https://civic-example.org/water-plan",
        content_sha256=compute_content_sha256(text),
        simhash_64=compute_simhash(text),
        raw_html=f"<html><body><h1>{title}</h1><p>{text}</p></body></html>",
        extracted=ExtractedContent(
            url="https://civic-example.org/water-plan",
            title=title,
            byline=byline,
            clean_text=text,
            word_count=len(text.split()),
            has_accountability_links=True,
            accountability_links=["/ethics"],
        ),
    )


def _mock_gemini_response(
    payload_obj: dict[str, Any], prompt_tok: int = 80, comp_tok: int = 25, think_tok: int = 10
) -> MagicMock:
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {
        "candidates": [{"content": {"parts": [{"text": json.dumps(payload_obj)}]}}],
        "usageMetadata": {
            "promptTokenCount": prompt_tok,
            "candidatesTokenCount": comp_tok,
            "thoughtsTokenCount": think_tok,
        },
    }
    return resp


def _extract_model_and_level(call: Any) -> Tuple[str, str]:
    url = call.args[0] if call.args else call.kwargs["url"]
    match = _MODEL_URL_RE.search(str(url))
    assert match is not None, f"Unexpected Gemini URL: {url}"
    thinking_cfg = call.kwargs["json"]["generationConfig"].get("thinkingConfig", {})
    return match.group(1), str(thinking_cfg.get("thinkingLevel", ""))


@pytest.mark.unit
@pytest.mark.asyncio
async def test_evaluate_snapshot_balanced_clean_skips_escalation(
    test_registry: TaxonomyRegistry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """BALANCED clean pass uses gemini-4-hydrogen for triage/primary and does not call gemini-4-neon."""
    monkeypatch.setenv("GEMINI_API_KEY", "fake-balanced-key")
    snap = _make_snapshot(
        "The regional water authority published verified aquifer recharge readings from three monitoring wells."
    )
    clean_resp = _mock_gemini_response({"is_satire": False, "violations": []})

    with patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=clean_resp) as mock_post:
        report = await evaluate_snapshot(
            snap,
            reg=test_registry,
            sign_result=False,
            profile_override=COST_PROFILES[CostProfile.BALANCED],
        )

    calls = [_extract_model_and_level(c) for c in mock_post.call_args_list]
    assert len(calls) >= 2
    assert calls[0] == ("gemini-4-hydrogen", "minimal")
    assert all(m == "gemini-4-hydrogen" and lvl == "medium" for m, lvl in calls[1:])
    assert not any(m == "gemini-4-neon" for m, _ in calls)
    assert report.evaluation_model == "gemini-4-hydrogen"
    assert report.quota_preserved is False


@pytest.mark.unit
@pytest.mark.asyncio
async def test_evaluate_snapshot_balanced_ambiguous_band_escalates_to_neon(
    test_registry: TaxonomyRegistry,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """BALANCED escalates ambiguous intermediate scores (12..45) to gemini-4-neon and merges findings."""
    monkeypatch.setenv("GEMINI_API_KEY", "fake-balanced-key")
    quote_primary = "Insiders insisted the reservoir failed safety tests."
    quote_escalated = "Officials declined to publish any inspection records."
    snap = _make_snapshot(
        f"County budget hearing update. {quote_primary} {quote_escalated} Residents requested a public review."
    )

    recorded_calls: List[Tuple[str, str]] = []

    async def _fake_post(url: str, *args: Any, **kwargs: Any) -> MagicMock:
        match = _MODEL_URL_RE.search(url)
        assert match is not None
        model_id = match.group(1)
        level = kwargs["json"]["generationConfig"]["thinkingConfig"]["thinkingLevel"]
        prompt_text = kwargs["json"]["contents"][0]["parts"][0]["text"]
        recorded_calls.append((model_id, level))

        if "is_satire" in prompt_text:
            return _mock_gemini_response(
                {"is_satire": False, "classification": "NEWS_ARTICLE", "satire_cues_found": []}
            )
        if model_id == "gemini-4-hydrogen" and "SPJ-1.1" in prompt_text:
            # 1 grounded SPJ-1.1 (sev 3, conf 0.9, weight 1.2 -> raw=3.24 -> calibrated=23.7 in [12, 45])
            return _mock_gemini_response(
                {
                    "violations": [
                        {
                            "rule_id": "SPJ-1.1",
                            "severity": 3,
                            "confidence": 0.90,
                            "quote_or_element": quote_primary,
                            "reasoning": "Unsourced insider claim.",
                        }
                    ]
                }
            )
        if model_id == "gemini-4-neon" and "SPJ-1.1" in prompt_text:
            return _mock_gemini_response(
                {
                    "violations": [
                        {
                            "rule_id": "SPJ-1.2",
                            "severity": 3,
                            "confidence": 0.92,
                            "quote_or_element": quote_escalated,
                            "reasoning": "Missing primary documentation.",
                        }
                    ]
                }
            )
        return _mock_gemini_response({"violations": []})

    with patch("httpx.AsyncClient.post", new_callable=AsyncMock, side_effect=_fake_post):
        report = await evaluate_snapshot(
            snap,
            reg=test_registry,
            session=db_session,
            sign_result=False,
            profile_override=COST_PROFILES[CostProfile.BALANCED],
        )

    models_called = [m for m, _ in recorded_calls]
    assert recorded_calls[0] == ("gemini-4-hydrogen", "minimal")
    assert "gemini-4-hydrogen" in models_called[1:]
    assert ("gemini-4-neon", "medium") in recorded_calls
    assert report.evaluation_model == "gemini-4-neon"
    assert {v.rule_id for v in report.violations} >= {"SPJ-1.1", "SPJ-1.2"}
    assert all(v.is_grounded for v in report.violations)

    usage_rows = (await db_session.exec(select(TokenUsage))).all()
    assert any(r.model_name == "gemini-4-hydrogen" and not r.was_escalated for r in usage_rows)
    assert any(r.model_name == "gemini-4-neon" and r.was_escalated for r in usage_rows)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_evaluate_snapshot_ultra_routes_triage_primary_and_deep_escalation(
    test_registry: TaxonomyRegistry,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ULTRA executes hydrogen triage (low) -> neon primary (high) -> carbon deep verification (high)."""
    monkeypatch.setenv("GEMINI_API_KEY", "fake-ultra-key")
    snap = _make_snapshot(
        "Independent municipal engineers reviewed water pressure sensors across twelve neighborhoods on Tuesday."
    )
    clean_resp = _mock_gemini_response({"is_satire": False, "violations": []})

    with patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=clean_resp) as mock_post:
        report = await evaluate_snapshot(
            snap,
            reg=test_registry,
            session=db_session,
            sign_result=False,
            profile_override=COST_PROFILES[CostProfile.ULTRA],
        )

    calls = [_extract_model_and_level(c) for c in mock_post.call_args_list]
    assert calls[0] == ("gemini-4-hydrogen", "low")
    assert ("gemini-4-neon", "high") in calls
    assert ("gemini-4-carbon", "high") in calls
    assert report.evaluation_model == "gemini-4-carbon"
    assert report.tokens_used > 0

    usage_rows = (await db_session.exec(select(TokenUsage))).all()
    assert any(r.model_name == "gemini-4-hydrogen" and r.caller == "evaluator_triage" for r in usage_rows)
    assert any(r.model_name == "gemini-4-neon" and not r.was_escalated for r in usage_rows)
    assert any(r.model_name == "gemini-4-carbon" and r.was_escalated for r in usage_rows)


@pytest.mark.unit
@pytest.mark.asyncio
async def test_evaluate_snapshot_injected_provider_and_offline_profile_isolation(
    test_registry: TaxonomyRegistry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Injected providers are never overridden by profile model IDs; OFFLINE makes zero LLM calls."""
    monkeypatch.setenv("GEMINI_API_KEY", "fake-ambient-key")
    snap = _make_snapshot("Municipal council approved the routine street resurfacing schedule on Monday.")
    clean_resp = _mock_gemini_response({"is_satire": False, "violations": []})

    injected = GeminiProvider(api_key="injected-key", model_name="gemini-helium")
    with (
        patch("credence.pipeline.evaluator.get_llm_provider") as mock_resolver,
        patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=clean_resp) as mock_post,
    ):
        report = await evaluate_snapshot(
            snap,
            reg=test_registry,
            sign_result=False,
            profile_override=COST_PROFILES[CostProfile.ULTRA],
            provider=injected,
        )
        assert mock_resolver.call_count == 0
        calls = [_extract_model_and_level(c) for c in mock_post.call_args_list]
        assert all(model_id == "gemini-helium" for model_id, _ in calls)
        assert report.evaluation_model == "gemini-helium"

    # OFFLINE profile makes zero LLM calls even with ambient GEMINI_API_KEY set
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=clean_resp) as mock_post_off:
        off_report = await evaluate_snapshot(
            snap,
            reg=test_registry,
            sign_result=False,
            profile_override=COST_PROFILES[CostProfile.OFFLINE],
        )
        assert mock_post_off.await_count == 0
        assert off_report.quota_preserved is True
        assert off_report.evaluation_method.startswith("offline_structural_heuristic")


@pytest.mark.unit
@pytest.mark.asyncio
async def test_evaluate_snapshot_preserves_non_gemini_vendor_defaults_under_ultra(
    test_registry: TaxonomyRegistry,
) -> None:
    """Anthropic-only and Ollama-only envs stay on their vendor defaults under ULTRA (no Gemini ID leak)."""
    snap = _make_snapshot("County water engineers published the annual reservoir capacity ledger on Wednesday.")

    # 1. Anthropic-only environment under ULTRA profile
    claude_resp = MagicMock()
    claude_resp.status_code = 200
    claude_resp.json.return_value = {
        "content": [{"text": json.dumps({"is_satire": False, "violations": []})}],
        "usage": {"input_tokens": 120, "output_tokens": 30},
    }
    with (
        patch.dict("os.environ", {"ANTHROPIC_API_KEY": "ant-only-key"}, clear=True),
        patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=claude_resp) as mock_post,
    ):
        report = await evaluate_snapshot(
            snap,
            reg=test_registry,
            sign_result=False,
            profile_override=COST_PROFILES[CostProfile.ULTRA],
        )
        assert mock_post.await_count > 0
        sent_models = {call.kwargs["json"]["model"] for call in mock_post.call_args_list}
        assert all(not m.startswith("gemini-") for m in sent_models)
        assert report.quota_preserved is False
        assert not (report.evaluation_model or "").startswith("gemini-")

    # 2. Ollama-only environment under BALANCED profile
    ollama_resp = MagicMock()
    ollama_resp.status_code = 200
    ollama_resp.json.return_value = {
        "response": json.dumps({"is_satire": False, "violations": []}),
        "prompt_eval_count": 110,
        "eval_count": 25,
    }
    with (
        patch.dict(
            "os.environ", {"OLLAMA_HOST": "http://localhost:11434", "OLLAMA_MODEL": "deepseek-r1:14b"}, clear=True
        ),
        patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=ollama_resp) as mock_post_oll,
    ):
        report_oll = await evaluate_snapshot(
            snap,
            reg=test_registry,
            sign_result=False,
            profile_override=COST_PROFILES[CostProfile.BALANCED],
        )
        assert mock_post_oll.await_count > 0
        sent_models_oll = {call.kwargs["json"]["model"] for call in mock_post_oll.call_args_list}
        assert sent_models_oll == {"deepseek-r1:14b"}
        assert report_oll.quota_preserved is False
        assert report_oll.evaluation_model == "deepseek-r1:14b"
