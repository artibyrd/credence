"""Hermetic unit tests for defensive LLM JSON parsing in credence.pipeline.subagents."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from credence.pipeline.subagents import (
    parse_cluster_response,
    parse_satire_response,
    parse_specialist_response,
    validate_all_violations,
)
from credence.taxonomy_loader import TaxonomyRegistry

pytestmark = pytest.mark.unit


def _make_cluster(cluster_id: str = "SPJ_SOURCING") -> SimpleNamespace:
    return SimpleNamespace(cluster_id=cluster_id)


def test_parse_cluster_response_handles_null_quote_without_crashing_article(
    test_registry: TaxonomyRegistry,
) -> None:
    """Reproduces the live gemma3:27b Track B failure where quote_or_element is JSON null."""
    raw = json.dumps(
        {
            "specialist_name": "SPJ_SOURCING_auditor",
            "domain": "JOURNALISTIC_ETHICS",
            "violations": [
                {
                    "rule_id": "SPJ-1.3",
                    "severity": 3,
                    "confidence": 0.8,
                    "quote_or_element": None,
                    "reasoning": None,
                    "line_or_selector": None,
                },
                {
                    "rule_id": "SPJ-1.1",
                    "severity": 4,
                    "confidence": 0.9,
                    "quote_or_element": "Sources said the bridge would reopen Friday.",
                    "reasoning": "Unnamed source claim without corroboration.",
                    "line_or_selector": None,
                },
            ],
            "summary": None,
        }
    )

    report = parse_cluster_response(
        raw,
        cluster=_make_cluster("SPJ_SOURCING"),
        domain_name="JOURNALISTIC_ETHICS",
        reg=test_registry,
    )

    assert report.specialist_name == "SPJ_SOURCING_auditor"
    assert report.summary == ""
    assert len(report.violations) == 2
    assert report.violations[0].quote_or_element == ""
    assert report.violations[0].reasoning == ""

    validated = validate_all_violations(
        report.violations,
        raw_text="Sources said the bridge would reopen Friday.",
        raw_html="<p>Sources said the bridge would reopen Friday.</p>",
    )
    assert validated[0].is_grounded is False
    assert validated[1].is_grounded is True


def test_parse_specialist_response_coerces_nulls_and_skips_non_dict_violations(
    test_registry: TaxonomyRegistry,
) -> None:
    """Ensure null fields, out-of-range numbers, and non-dict list entries degrade safely."""
    raw = json.dumps(
        {
            "specialist_name": None,
            "violations": [
                "not-a-dict",
                None,
                {
                    "rule_id": None,
                    "severity": None,
                    "confidence": None,
                    "quote_or_element": None,
                    "reasoning": None,
                    "line_or_selector": 42,
                },
                {
                    "rule_id": "SPJ-1.2",
                    "severity": "bad-int",
                    "confidence": 1.8,
                    "quote_or_element": "Actual quote",
                    "reasoning": "Valid explanation",
                },
            ],
            "summary": None,
        }
    )

    report = parse_specialist_response(raw, catalog_id="spj_ethics", reg=test_registry)

    assert report.specialist_name == "spj_ethics_auditor"
    assert report.summary == ""
    assert len(report.violations) == 2
    assert report.violations[0].rule_id == ""
    assert report.violations[0].quote_or_element == ""
    assert report.violations[0].line_or_selector == "42"
    assert 1 <= report.violations[0].severity <= 5
    assert 0.0 <= report.violations[0].confidence <= 1.0
    assert report.violations[1].confidence == 1.0
    assert report.violations[1].quote_or_element == "Actual quote"


@pytest.mark.parametrize("raw_payload", ["[]", '"plain string"', '{"violations": null}', '{"violations": "bad"}'])
def test_parse_cluster_and_specialist_handle_non_dict_or_null_violations(
    raw_payload: str,
    test_registry: TaxonomyRegistry,
) -> None:
    """Malformed top-level shapes or null violations arrays never raise AttributeError/TypeError."""
    cluster_report = parse_cluster_response(
        raw_payload,
        cluster=_make_cluster("IEP_FALLACIES"),
        domain_name="LOGICAL_FALLACIES",
        reg=test_registry,
    )
    specialist_report = parse_specialist_response(raw_payload, catalog_id="spj_ethics", reg=test_registry)

    assert cluster_report.violations == []
    assert specialist_report.violations == []


def test_parse_satire_response_handles_null_fields_and_non_dict_payload() -> None:
    """Satire parser degrades cleanly when optional/typed fields are JSON null or non-dict."""
    null_fields = json.dumps(
        {
            "is_satire": True,
            "confidence": None,
            "classification": None,
            "satire_cues_found": None,
            "notes": None,
        }
    )
    verdict = parse_satire_response(null_fields)
    assert verdict.is_satire is True
    assert verdict.confidence == 1.0
    assert verdict.classification == "NEWS_ARTICLE"
    assert verdict.satire_cues_found == []

    fallback = parse_satire_response("[]")
    assert fallback.is_satire is False
    assert fallback.classification == "NEWS_ARTICLE"
