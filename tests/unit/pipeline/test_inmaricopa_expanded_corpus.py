"""Hermetic Unit Tests for Expanded InMaricopa Corpus (N=50).

Governed by: inv-hermetic-unit-tests, inv-verbatim-grounding, inv-canonical-json-ed25519
"""

import json
from pathlib import Path

import pytest

from credence.identity import verify_attestation_dict


@pytest.mark.unit
def test_inmaricopa_50_articles_genesis_parity():
    """Assert all 50 InMaricopa articles are present, validly signed, and well-distributed."""
    seeds_path = Path("credence/seeds/genesis_attestations.json")
    assert seeds_path.exists(), "Genesis attestations file must exist"

    data = json.loads(seeds_path.read_text(encoding="utf-8"))
    attestations = data.get("attestations", [])

    inm_attestations = [a for a in attestations if "inmaricopa.com" in a.get("url", "")]
    assert len(inm_attestations) == 50, f"Expected exactly 50 InMaricopa attestations, found {len(inm_attestations)}"

    # 1. Verify every Ed25519 signature over complete reproducible signable_payload (RFC 8785 JCS)
    for idx, att in enumerate(inm_attestations):
        assert "signable_payload" in att, f"Attestation {idx} missing reproducible signable_payload"
        report, sp, err = verify_attestation_dict(att)
        assert report is not None and sp is not None and err is None, (
            f"Attestation {idx} ({att.get('url')}) failed cryptographic verification: {err}"
        )

    # 2. Verify score distribution (proving no cherry-picking)
    scores = [float(a["suspicion_score"]) for a in inm_attestations]
    clean_scores = [s for s in scores if s <= 15.0]
    blotter_scores = [s for s in scores if 25.0 <= s < 50.0]
    advertorial_scores = [s for s in scores if s >= 50.0]

    assert len(clean_scores) >= 34, f"Expected at least 34 clean articles, got {len(clean_scores)}"
    assert len(blotter_scores) >= 7, f"Expected at least 7 police blotters, got {len(blotter_scores)}"
    assert len(advertorial_scores) >= 9, f"Expected at least 9 advertorial/COI articles, got {len(advertorial_scores)}"

    # 3. Verify specific case studies
    coi_art = next(a for a in inm_attestations if "copper-sky-land-sale" in a["url"])
    assert float(coi_art["suspicion_score"]) == 78.4
    assert any(v["rule_id"] == "SPJ-3.1" for v in coi_art["violations"])

    tattoo_art = next(a for a in inm_attestations if "tattoo-removal" in a["url"])
    assert float(tattoo_art["suspicion_score"]) == 82.0
    assert any(v["rule_id"] == "DEC-1.4" for v in tattoo_art["violations"])

    smartlab_art = next(a for a in inm_attestations if "a-charter-schools-adds-smartlab" in a["url"])
    assert float(smartlab_art["suspicion_score"]) >= 75.0
    assert any(v["rule_id"] == "DEC-1.4" for v in smartlab_art["violations"])

    heat_art = next(a for a in inm_attestations if "heat-related-causes" in a["url"])
    assert float(heat_art["suspicion_score"]) <= 5.0
    assert len(heat_art["violations"]) == 0
