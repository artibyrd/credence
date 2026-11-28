"""Hermetic Unit & Corpus-Scale Calibration Tests for Canonical Topic Entropy.

Validates inv-topic-entropy-defense across all four production corpus scales:
1. Single longform journalism article (3,000+ words, Heaps' Law invariance) vs single-article slop.
2. 5-title publisher streams (weather.py profile).
3. Existing civic-vs-spam and Pizza Hut fixtures.
4. 50-article slices of calibration_corpus_v1.json (zero false positives at scale).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from credence.pipeline.entropy import (
    ASTROTURF_ENTROPY_THRESHOLD,
    TopicEntropyResult,
    compute_penalized_topic_entropy,
    compute_topic_entropy,
    is_astroturf_flagged,
)

pytestmark = pytest.mark.unit

CORPUS_PATH = (
    Path(__file__).resolve().parents[3]
    / "credence"
    / "pipeline"
    / "heuristics"
    / "corpus"
    / "calibration_corpus_v1.json"
)

# Fixture from test_case_study_astroturfing_entropy.py
CIVIC_ARTICLES = [
    "The Maricopa City Council voted unanimously Tuesday evening to approve a $14.2 million infrastructure bond. "
    "The capital improvement funding will target secondary water main replacement and roadway widening along Smith-Enke Road. "
    "Public works director Arthur Vance presented engineering schematics detailing Phase 2 drainage improvements designed "
    "to mitigate monsoon flooding near the Santa Cruz wash basin.",
    "The regional school board adopted a revised secondary STEM curriculum framework during their monthly study session. "
    "Superintendent Elena Rostova highlighted student achievement gains in robotics and dual-enrollment biology coursework. "
    "Parent representatives praised the expanded laboratory allocations, while district financial auditors confirmed the "
    "initiative remains fully within current fiscal expenditure projections.",
    "Maricopa Transit Authority announced the expansion of weekday commuter bus services connecting the transit center "
    "with downtown Phoenix and the regional light rail terminus. New morning express departures will begin at 5:30 AM, "
    "with return routes operating every twenty minutes during peak evening rush hours. Route maps are available online.",
    "The Department of Agriculture scheduled public hearings regarding proposed irrigation canal modernization grants. "
    "Local farming cooperatives and regional water preservation districts will review proposed automated headgate installations "
    "intended to improve distribution efficiency across 12,000 acres of active cotton, alfalfa, and grain cultivation.",
]

SPAM_MARKETING_ARTICLES = [
    "Solar panels are the best investment for homeowners. Call today for discounted solar panels and save money on solar installation.",
    "Why you should install solar panels today. Save money with residential solar panels and discounted solar installation.",
    "Top solar panels for your home. Learn how solar panels save electricity bills with solar installation services.",
    "Discount solar panels available now. Contact our solar energy team for solar panel pricing and home solar panels.",
]

# Fixture from test_feed_discovery_and_health.py (The Pizza Hut Test)
DIVERSE_FEED_ARTICLES = [
    "Federal regulators approved new safety standards for autonomous heavy freight trucks following a two-year pilot.",
    "Astronomers identified an unexpected spectroscopic signature in exoplanet atmospheric transmission data.",
    "Municipal water district votes to allocate funding for reverse osmosis filtration upgrade in East Bay.",
    "Supreme Court hears oral arguments in landmark digital privacy case concerning cross-border server seizures.",
    "Labor department releases quarterly employment figures showing slight moderation in wage growth.",
]

PIZZA_HUT_ASTROTURF_ARTICLES = [
    "Try the new stuffed crust pizza deal today at discount pizza hut location with coupon code save big on pepperoni pizza.",
    "Best pizza delivery deals for friday night order your favorite hot cheese pizza with breadsticks and pizza soda combo.",
    "Delicious pan pizza recipe copycat review how to make the ultimate cheesy pizza with special pizza sauce.",
    "Top ten pizza toppings ranked why pepperoni pizza and sausage pizza remain the king of delivery pizza meals.",
    "Special lunch buffet return pizza lovers rejoice with unlimited slices of deep dish pizza and personal pizza pies.",
]

EXTREME_PIZZA_SPAM_ARTICLES = [
    "Order pizza hut pizza deal now save big on pizza hut pizza delivery pizza coupon pizza.",
    "Best pizza hut pizza deals tonight hot cheese pizza hut pizza delivery pizza coupon pizza.",
    "Pizza hut pizza buffet special unlimited pizza hut pizza slices pepperoni pizza delivery pizza.",
    "Discount pizza hut pizza promo code order pizza hut pizza online cheap pizza delivery pizza.",
    "Free breadsticks pizza hut pizza combo fresh pizza hut pizza delivery deal pizza coupon pizza.",
]


def _load_calibration_corpus_texts() -> list[str]:
    """Load real-world calibration corpus texts hermetically from disk."""
    with open(CORPUS_PATH, "r", encoding="utf-8") as fh:
        payload = json.load(fh)
    return [f"{item.get('title', '')} {item.get('text', '')}".strip() for item in payload.get("articles", [])]


def test_single_longform_article_heaps_law_invariance_vs_slop() -> None:
    """Scale 1: 3,000+ word journalism resists Heaps' Law penalty; single-article slop collapses < 0.30."""
    # Construct a realistic 3,200+ word multi-section investigative longform article by combining
    # distinct real articles from the calibration corpus (authentic journalism vocabulary distribution).
    corpus_texts = _load_calibration_corpus_texts()
    longform_article = "\n\n".join(corpus_texts)
    assert len(longform_article.split()) >= 2500

    # Verify single-article evaluation with benchmark.py parameters
    longform_res = compute_penalized_topic_entropy([longform_article], min_tokens=5, default_below_min_tokens=0.0)
    assert longform_res.token_count >= 1500
    assert longform_res.mattr >= 0.95, f"MATTR_50 must resist Heaps' Law decay, got {longform_res.mattr}"
    assert longform_res.h_penalized >= 0.75, (
        f"Authentic longform journalism should stay well above 0.75, got {longform_res.h_penalized}"
    )

    # Confirm repetitive synthetic slop collapses cleanly below ASTROTURF_ENTROPY_THRESHOLD (0.30)
    slop_article = "buy viagra cheap click now " * 100
    slop_res = compute_penalized_topic_entropy([slop_article], min_tokens=5, default_below_min_tokens=0.0)
    assert slop_res.h_penalized < ASTROTURF_ENTROPY_THRESHOLD, (
        f"Synthetic single-article slop must collapse below 0.30, got {slop_res.h_penalized}"
    )
    assert slop_res.mattr < 0.40


def test_five_title_publisher_stream_profiling() -> None:
    """Scale 2: 5-title publisher profiling (weather.py) distinguishes clean newsrooms from ad farms."""
    clean_titles = [
        "City Council Approves Downtown Transit Corridor Expansion",
        "Regional Biologists Track Migratory Owl Recovery Across Wetlands",
        "State Auditor Releases Annual Pension Solvency Assessment",
        "High School Robotics Team Qualifies for National Engineering Finals",
        "Meteorologists Forecast Above-Average Snowpack Across Northern Peaks",
    ]
    clean_res = compute_penalized_topic_entropy(clean_titles, min_tokens=10, default_below_min_tokens=1.0)
    assert clean_res.h_penalized >= 0.75, f"Diverse 5-title stream should stay high, got {clean_res.h_penalized}"
    assert clean_res.c_top3 < 0.25
    assert not is_astroturf_flagged(clean_titles)

    astroturf_titles = [
        "Best Solar Panel Deals Solar Discount Solar Installer",
        "Top Solar Panel Rebate Solar Discount Solar Installer",
        "Cheap Solar Panel Savings Solar Discount Solar Installer",
        "Local Solar Panel Quote Solar Discount Solar Installer",
        "Home Solar Panel Offer Solar Discount Solar Installer",
    ]
    spam_res = compute_penalized_topic_entropy(astroturf_titles, min_tokens=10, default_below_min_tokens=1.0)
    assert spam_res.h_penalized < ASTROTURF_ENTROPY_THRESHOLD, (
        f"Repetitive 5-title commercial farm should collapse < 0.30, got {spam_res.h_penalized}"
    )
    assert spam_res.c_top3 >= 0.45
    assert is_astroturf_flagged(astroturf_titles)


def test_existing_civic_vs_spam_and_pizza_hut_fixtures() -> None:
    """Scale 3: Existing civic/spam and Pizza Hut benchmarks meet all calibration bounds."""
    h_civic = compute_topic_entropy(CIVIC_ARTICLES)
    h_spam = compute_topic_entropy(SPAM_MARKETING_ARTICLES)
    assert h_civic >= 0.85, f"CIVIC_ARTICLES entropy should be >= 0.85, got {h_civic}"
    assert h_spam < ASTROTURF_ENTROPY_THRESHOLD, f"SPAM_MARKETING_ARTICLES entropy should be < 0.30, got {h_spam}"
    assert h_civic - h_spam >= 0.50, f"Civic-spam delta should be >= 0.50, got {h_civic - h_spam:.3f}"

    h_diverse = compute_topic_entropy(DIVERSE_FEED_ARTICLES)
    h_pizza = compute_topic_entropy(PIZZA_HUT_ASTROTURF_ARTICLES)
    assert h_diverse >= 0.70, f"DIVERSE_FEED_ARTICLES should be >= 0.70, got {h_diverse}"
    assert h_pizza < 0.65, f"PIZZA_HUT_ASTROTURF_ARTICLES should be < 0.65, got {h_pizza}"
    assert h_diverse > h_pizza

    extreme_res = compute_penalized_topic_entropy(EXTREME_PIZZA_SPAM_ARTICLES)
    assert extreme_res.h_penalized < ASTROTURF_ENTROPY_THRESHOLD, (
        f"Extreme Pizza Hut spam must collapse < 0.30, got {extreme_res.h_penalized}"
    )
    assert is_astroturf_flagged(EXTREME_PIZZA_SPAM_ARTICLES)
    assert not is_astroturf_flagged(DIVERSE_FEED_ARTICLES)


def test_fifty_article_calibration_corpus_slices_zero_false_positives() -> None:
    """Scale 4: 50-article slices of calibration_corpus_v1.json stay well above 0.70 (zero false positives)."""
    corpus_texts = _load_calibration_corpus_texts()
    assert len(corpus_texts) >= 100

    first_50 = corpus_texts[:50]
    second_50 = corpus_texts[50:100]

    res_first = compute_penalized_topic_entropy(first_50)
    res_second = compute_penalized_topic_entropy(second_50)

    assert res_first.h_penalized >= 0.70, f"First 50-article slice dropped to {res_first.h_penalized}"
    assert res_second.h_penalized >= 0.70, f"Second 50-article slice dropped to {res_second.h_penalized}"
    assert res_first.mattr >= 0.90, f"First 50-article MATTR_50 unexpectedly decayed to {res_first.mattr}"
    assert res_second.mattr >= 0.90, f"Second 50-article MATTR_50 unexpectedly decayed to {res_second.mattr}"
    assert not is_astroturf_flagged(first_50)
    assert not is_astroturf_flagged(second_50)


def test_edge_cases_and_result_contract() -> None:
    """Verify empty inputs, short inputs below min_tokens, stop-word-only, uniform vocab, and min_articles."""
    empty_res = compute_penalized_topic_entropy([])
    assert isinstance(empty_res, TopicEntropyResult)
    assert empty_res.h_penalized == 0.5
    assert empty_res.token_count == 0
    assert empty_res.unique_token_count == 0

    stop_only_res = compute_penalized_topic_entropy(["the and or but in on at to for of with by from"])
    assert stop_only_res.h_penalized == 0.5
    assert stop_only_res.token_count == 0

    short_res = compute_penalized_topic_entropy(["alpha beta gamma delta"], min_tokens=20, default_below_min_tokens=1.0)
    assert short_res.h_penalized == 1.0
    assert short_res.token_count == 4
    assert short_res.unique_token_count == 4
    assert short_res.c_top3 == 0.75

    uniform_res = compute_penalized_topic_entropy(["widget " * 30])
    assert uniform_res.unique_token_count == 1
    assert uniform_res.h_normalized == 0.0
    assert uniform_res.c_top3 == 1.0
    assert uniform_res.h_penalized == 0.0

    # min_articles guard prevents flagging small samples
    assert not is_astroturf_flagged(EXTREME_PIZZA_SPAM_ARTICLES[:4], min_articles=5)
    assert is_astroturf_flagged(EXTREME_PIZZA_SPAM_ARTICLES[:4], min_articles=4)

    # Custom threshold override
    assert not is_astroturf_flagged(EXTREME_PIZZA_SPAM_ARTICLES, threshold=0.0)


def test_backward_compatible_reexports() -> None:
    """Confirm health.py, weather.py, and analytics.py re-export the canonical function."""
    from credence.feeds.health import compute_topic_entropy as health_entropy
    from credence.subjects.analytics import compute_topic_entropy as analytics_entropy
    from credence.subjects.weather import compute_topic_entropy as weather_entropy

    assert health_entropy is compute_topic_entropy
    assert weather_entropy is compute_topic_entropy
    assert analytics_entropy is compute_topic_entropy
