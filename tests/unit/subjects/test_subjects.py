"""Unit tests for Credence Subject Registry and Empirical Domain Expertise Engine."""

from datetime import datetime, timezone

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from credence.subjects.expertise import (
    DomainMetrics,
    compute_effective_weight,
    compute_subject_expertise,
    get_node_subject_expertise,
    record_domain_evaluation,
    slash_domain_expertise,
)
from credence.subjects.registry import (
    classify_subject,
    get_subject_registry,
)


@pytest.mark.unit
def test_subject_registry_catalogs_loading():
    """Verify built-in subject catalogs are loaded with hierarchy."""
    registry = get_subject_registry()
    subjects = registry.list_subjects()

    assert len(subjects) >= 4
    subject_ids = {s.subject_id for s in subjects}

    assert "apiculture" in subject_ids
    assert "apiculture.equipment" in subject_ids
    assert "veterinary.canine" in subject_ids
    assert "scientific.clinical" in subject_ids
    assert "journalism.news" in subject_ids

    # Check hierarchy
    apiculture_equip = registry.get_subject("apiculture.equipment")
    assert apiculture_equip is not None
    assert apiculture_equip.parent_id == "apiculture"

    tree = registry.get_hierarchy_tree()
    assert len(tree) >= 4
    root_ids = {node["subject_id"] for node in tree}
    assert "apiculture" in root_ids


@pytest.mark.unit
def test_semantic_subject_classification():
    """Verify topic text classification maps to correct subject namespaces."""
    # 1. Beekeeping / Apiary article
    beekeeper_text = (
        "The new ultra-ventilated bee suit offers maximum sting resistance with a brass zipper "
        "and reinforced veil for working aggressive honeybee hives and queen inspection."
    )
    subj, conf = classify_subject(beekeeper_text)
    assert subj in ("apiculture", "apiculture.equipment")
    assert conf >= 0.50

    # 2. Canine veterinary article
    canine_text = (
        "Selecting the right harness and leash for puppy behavioral training prevents tracheal damage "
        "and improves obedience in young canines."
    )
    subj, conf = classify_subject(canine_text)
    assert "veterinary.canine" in subj
    assert conf >= 0.50

    # 3. Clinical trial / Oncology article
    clinical_text = (
        "A double-blind randomized controlled trial of 450 oncology patients evaluated the therapeutic "
        "efficacy and p-value statistical significance of the novel immunotherapy."
    )
    subj, conf = classify_subject(clinical_text, schema_types=["ScholarlyArticle"])
    assert "scientific.clinical" in subj
    assert conf >= 0.60


@pytest.mark.unit
def test_empirical_expertise_mathematical_formula():
    """Verify 4-factor empirical expertise equation without diplomas."""
    # 1. Zero evaluations -> baseline 0.05
    empty_metrics = DomainMetrics(evaluations_count=0)
    assert compute_subject_expertise(empty_metrics) == 0.05

    # 2. Flawless 25 evaluations with high concordance and grounding
    now = datetime.now(timezone.utc)
    expert_metrics = DomainMetrics(
        evaluations_count=25,
        median_deviations_sum=0.0,  # 0 deviation -> concordance = 1.0
        grounded_quotes_count=50,
        total_quotes_count=50,  # 100% grounding -> 1.0
        unique_domains_count=5,  # Anti-Sybil domain entropy -> 1.0
        slashing_count=0,
        first_evaluated_at=datetime.fromtimestamp(now.timestamp() - 35 * 86400, tz=timezone.utc),
        last_evaluated_at=now,  # 35 days -> longevity = 1.0
    )
    # Expected: 0.40(1.0) + 0.35(1.0) + 0.15(1.0) + 0.10(1.0) = 1.0
    assert compute_subject_expertise(expert_metrics) == 1.0

    # 3. Partial experience node (5 evals)
    partial_metrics = DomainMetrics(
        evaluations_count=5,
        median_deviations_sum=10.0,
        grounded_quotes_count=8,
        total_quotes_count=10,
        slashing_count=0,
    )
    partial_score = compute_subject_expertise(partial_metrics)
    assert 0.30 <= partial_score <= 0.70

    # 4. Slashing penalty: 1 slash cuts score by 50%
    expert_slashed_1 = DomainMetrics(
        evaluations_count=25,
        median_deviations_sum=0.0,
        grounded_quotes_count=50,
        total_quotes_count=50,
        unique_domains_count=5,
        slashing_count=1,
        first_evaluated_at=datetime.fromtimestamp(now.timestamp() - 35 * 86400, tz=timezone.utc),
        last_evaluated_at=now,
    )
    assert compute_subject_expertise(expert_slashed_1) == pytest.approx(0.50, rel=0.05)


@pytest.mark.unit
def test_effective_authority_weight_beekeeper_vs_dogwalker():
    """Verify subject-weighted authority weight formula W_i(subject)."""
    # Beekeeper evaluating apiary equipment
    beekeeper_weight = compute_effective_weight(
        node_pubkey="beekeeper_node",
        subject_id="apiculture.equipment",
        base_quality=0.95,
        expertise_score=0.98,
    )
    # W = 0.20 * 0.95 + 0.80 * 0.98 = 0.19 + 0.784 = 0.974
    assert beekeeper_weight == pytest.approx(0.974, rel=0.01)

    # Dog walker evaluating apiary equipment (unproven in apiculture)
    dogwalker_weight = compute_effective_weight(
        node_pubkey="dogwalker_node",
        subject_id="apiculture.equipment",
        base_quality=0.95,
        expertise_score=0.05,
    )
    # W = 0.20 * 0.95 + 0.80 * 0.05 = 0.19 + 0.04 = 0.23
    assert dogwalker_weight == pytest.approx(0.23, rel=0.01)

    # Reversal: On canine care, dog walker has high weight
    dogwalker_canine_weight = compute_effective_weight(
        node_pubkey="dogwalker_node",
        subject_id="veterinary.canine",
        base_quality=0.95,
        expertise_score=0.96,
    )
    assert dogwalker_canine_weight >= 0.95


@pytest.mark.asyncio
async def test_domain_metrics_database_record_and_slashing(db_session: AsyncSession):
    """Verify recording audits in SQLite and executing domain slashing."""
    pubkey = "test_beekeeper_pubkey_123"
    subject = "apiculture.equipment"

    # 1. Record first evaluation
    rec1 = await record_domain_evaluation(
        session=db_session,
        node_pubkey=pubkey,
        subject_id=subject,
        median_deviation=1.5,
        grounded_quotes=5,
        total_quotes=5,
    )
    assert rec1.evaluations_count == 1
    assert rec1.expertise_score > 0.05

    # 2. Query expertise
    exp = await get_node_subject_expertise(db_session, pubkey, subject)
    assert exp == rec1.expertise_score

    # 3. Test parent subject fallback query
    exp_child = await get_node_subject_expertise(db_session, pubkey, "apiculture.equipment.veils")
    assert exp_child == pytest.approx(rec1.expertise_score * 0.85, rel=0.05)

    # 4. Slash expertise on hallucination
    initial_exp = rec1.expertise_score
    slashed = await slash_domain_expertise(db_session, pubkey, subject)
    assert slashed is not None
    assert slashed.slashing_count == 1
    assert slashed.expertise_score < initial_exp


@pytest.mark.unit
@pytest.mark.asyncio
async def test_vector_18_domain_deduplication_normalization_cap_and_corrupt_json(db_session: AsyncSession):
    """Vector 18 (P0-4): Repeated FQDNs (subdomain/case/port/trailing-dot) stay unique_domains_count==1, cap at 50, and survive malformed JSON."""
    import json

    from credence.ingestion.extractor import extract_root_domain

    # Root domain normalization across URLs, bare FQDNs, subdomains, ports, case, trailing dot, multi-part TLD
    assert extract_root_domain("https://WWW.Example.COM:8443./story") == "example.com"
    assert extract_root_domain("blog.example.com:443.") == "example.com"
    assert extract_root_domain("a.b.EXAMPLE.com") == "example.com"
    assert extract_root_domain("https://news.bbc.co.uk/world") == "bbc.co.uk"
    assert extract_root_domain("text://inline") == "unknown-domain"

    pubkey = "vector18_dedup_worker_" + "a" * 42
    subject = "apiculture.equipment"

    # 5 evaluations on variants of the SAME root FQDN -> unique_domains_count MUST stay 1
    same_fqdn_variants = (
        "example.com",
        "WWW.EXAMPLE.COM",
        "https://blog.example.com:8443/article-3",
        "news.Example.com.",
        "a.b.example.com:443",
    )
    rec = None
    for variant in same_fqdn_variants:
        rec = await record_domain_evaluation(
            session=db_session,
            node_pubkey=pubkey,
            subject_id=subject,
            median_deviation=0.0,
            grounded_quotes=2,
            total_quotes=2,
            origin_fqdn=variant,
        )
    assert rec is not None
    assert rec.evaluations_count == 5
    assert rec.unique_domains_count == 1
    assert json.loads(rec.seen_domains_json) == ["example.com"]

    # Adding a genuinely distinct root domain increments to 2 (deterministic sorted serialization)
    rec2 = await record_domain_evaluation(
        session=db_session,
        node_pubkey=pubkey,
        subject_id=subject,
        median_deviation=0.0,
        grounded_quotes=2,
        total_quotes=2,
        origin_fqdn="https://science.bbc.co.uk/bees",
    )
    assert rec2.unique_domains_count == 2
    assert json.loads(rec2.seen_domains_json) == ["bbc.co.uk", "example.com"]

    # Corrupt seen_domains_json recovers cleanly without raising
    rec2.seen_domains_json = "{corrupted-json"
    db_session.add(rec2)
    await db_session.commit()
    rec_recovered = await record_domain_evaluation(
        session=db_session,
        node_pubkey=pubkey,
        subject_id=subject,
        median_deviation=0.0,
        grounded_quotes=2,
        total_quotes=2,
        origin_fqdn="third-source.org",
    )
    assert rec_recovered.unique_domains_count == 1
    assert json.loads(rec_recovered.seen_domains_json) == ["third-source.org"]

    # Cap stored FQDNs at 50 distinct domains
    for idx in range(60):
        rec_cap = await record_domain_evaluation(
            session=db_session,
            node_pubkey=pubkey,
            subject_id=subject,
            median_deviation=0.0,
            grounded_quotes=1,
            total_quotes=1,
            origin_fqdn=f"publisher-{idx:02d}.org",
        )
    assert len(json.loads(rec_cap.seen_domains_json)) == 50
    assert rec_cap.unique_domains_count == 50
