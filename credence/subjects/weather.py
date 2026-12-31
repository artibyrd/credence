"""Macro Epistemic Weather, Community Bounties, and Publisher Profiles.

Governed by Invariant 8: Universal 4-Way Feature Parity.
Architecture: Decoupled Weather & Forensic Profiling Engine (<480 LOC).
"""

from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import case
from sqlmodel import col, func, select
from sqlmodel.ext.asyncio.session import AsyncSession

from credence.identity import GENESIS_NODE_PUBLIC_KEY_HEX
from credence.ingestion.extractor import extract_root_domain
from credence.models import Audit, FeedItem, Snapshot, Violation, public_audit_clause, utc_now
from credence.pipeline.entropy import (
    ASTROTURF_ENTROPY_THRESHOLD,
    compute_penalized_topic_entropy,
)
from credence.pipeline.entropy import (
    compute_topic_entropy as compute_topic_entropy,
)
from credence.pipeline.scoring import classify_verdict
from credence.subjects.models import (
    BountyItem,
    CategoryWeather,
    EpistemicWeatherReport,
    ForensicSourcingMetrics,
    PublisherAnalyticsProfile,
    PublisherTrendBucket,
)
from credence.taxonomy_loader import registry


def determine_trust_band(dci_score: float) -> str:
    """Map DCI score to standard trust classification bands."""
    if dci_score >= 90.0:
        return "HIGH_INTEGRITY"
    if dci_score >= 80.0:
        return "RELIABLE"
    if dci_score >= 65.0:
        return "MONITORED"
    if dci_score >= 45.0:
        return "WATCHLIST"
    return "DECEPTIVE"


def _weather_condition_label(score: float) -> str:
    """Map a [0, 100] epistemic weather health score to a condition label."""
    if score >= 80.0:
        return "CLEAR_SKIES"
    if score >= 60.0:
        return "PARTLY_CLOUDY"
    return "STORMY"


async def get_global_epistemic_weather(
    session: AsyncSession,
) -> EpistemicWeatherReport:
    """Compute ecosystem-wide macro epistemic weather strictly from observed public audits and subjects."""
    from credence.subjects.registry import get_subject_registry

    clean_case = case((col(Audit.suspicion_score) <= 20.0, 1), else_=0)
    stmt_audits = select(
        func.count(col(Audit.id)),
        func.avg(col(Audit.suspicion_score)),
        func.coalesce(func.sum(clean_case), 0),
    ).where(public_audit_clause())
    res = (await session.exec(stmt_audits)).one()
    total_audits = int(res[0] or 0)

    if total_audits <= 0:
        return EpistemicWeatherReport(
            global_weather_score=0.0,
            weather_condition="UNMEASURED",
            total_web_audits=0,
            categories=[
                CategoryWeather(
                    category_name="All Audited Web",
                    health_score=0.0,
                    status_label="UNMEASURED",
                    total_audited=0,
                    clean_percentage=0.0,
                )
            ],
            generated_at=utc_now().isoformat(),
        )

    avg_susp = float(res[1] or 0.0)
    total_clean = int(res[2] or 0)
    weather_score = round(max(0.0, min(100.0, 100.0 - avg_susp)), 1)
    condition = _weather_condition_label(weather_score)
    overall_clean_pct = round((total_clean / total_audits) * 100.0, 1)

    stmt_cats = (
        select(
            col(FeedItem.subject_id),
            func.count(col(Audit.id)),
            func.avg(col(Audit.suspicion_score)),
            func.coalesce(func.sum(clean_case), 0),
        )
        .select_from(Audit)
        .join(Snapshot, col(Audit.snapshot_id) == col(Snapshot.id), isouter=True)
        .join(FeedItem, col(FeedItem.item_url) == col(Snapshot.url), isouter=True)
        .where(public_audit_clause())
        .group_by(col(FeedItem.subject_id))
    )
    cat_rows = list((await session.exec(stmt_cats)).all())
    has_named_subject = any(bool((row[0] or "").strip()) for row in cat_rows)

    categories: List[CategoryWeather] = []
    if not has_named_subject:
        categories.append(
            CategoryWeather(
                category_name="All Audited Web",
                health_score=weather_score,
                status_label=condition,
                total_audited=total_audits,
                clean_percentage=overall_clean_pct,
            )
        )
    else:
        subj_reg = get_subject_registry()
        for raw_subj, cnt_val, avg_val, cln_val in cat_rows:
            cnt = int(cnt_val or 0)
            if cnt <= 0:
                continue
            subj_str = (raw_subj or "").strip()
            if subj_str:
                subj_obj = subj_reg.get_subject(subj_str)
                cat_name = subj_obj.title if (subj_obj and subj_obj.title) else subj_str
            else:
                cat_name = "Uncategorized Web"
            cat_avg = float(avg_val or 0.0)
            cat_health = round(max(0.0, min(100.0, 100.0 - cat_avg)), 1)
            cat_clean_pct = round((int(cln_val or 0) / cnt) * 100.0, 1)
            categories.append(
                CategoryWeather(
                    category_name=cat_name,
                    health_score=cat_health,
                    status_label=_weather_condition_label(cat_health),
                    total_audited=cnt,
                    clean_percentage=cat_clean_pct,
                )
            )
        categories.sort(key=lambda c: (-c.total_audited, c.category_name))

    return EpistemicWeatherReport(
        global_weather_score=weather_score,
        weather_condition=condition,
        total_web_audits=total_audits,
        categories=categories,
        generated_at=utc_now().isoformat(),
    )


async def get_community_bounties(
    session: AsyncSession,
    limit: int = 20,
) -> List[BountyItem]:
    """Retrieve community verification quests for breaking or unaudited feed items."""
    stmt = (
        select(FeedItem)
        .where(FeedItem.processing_status.in_(["pending", "specialist_needed"]))  # type: ignore[attr-defined]
        .order_by(col(FeedItem.discovered_at).desc())
        .limit(limit)
    )
    items = list((await session.exec(stmt)).all())

    bounties: List[BountyItem] = []
    for item in items:
        urgency = "HIGH" if item.subject_id.startswith("journalism") else "MEDIUM"
        bounties.append(
            BountyItem(
                bounty_id=f"bounty-{item.id}",
                title=item.title or "Unaudited Wire Article",
                url=item.item_url,
                subject=item.subject_id,
                bounty_type="UNVERIFIED_BREAKING_NEWS",
                urgency=urgency,
                node_audits_count=1 if item.processing_status == "specialist_needed" else 0,
                target_consensus_nodes=4,
            )
        )
    return bounties


def generate_publisher_svg_badge(
    domain: str,
    dci_score: Optional[float] = None,
    status: str = "VERIFIED CLEAN",
    style: str = "pill",
    theme: str = "dark",
    is_unlocked: Optional[bool] = None,
) -> str:
    """Generate an embeddable SVG trust badge for newsrooms with Cyber Dark styling (fail-closed on UNAUDITED)."""
    from credence.mesh.badges import generate_svg_badge

    if dci_score is None or status.strip().upper() == "UNAUDITED":
        return generate_svg_badge(
            badge_id="publisher_unaudited",
            node_alias=domain,
            score_or_val="UNAUDITED",
            style=style,
            theme=theme,
            custom_title=f"Credence • {domain}",
            is_unlocked=False,
        )

    pct_str = f"{dci_score:.1f}%" if dci_score != int(dci_score) else f"{int(dci_score)}%"
    band_key = "pristine" if dci_score >= 85.0 else ("moderate" if dci_score >= 50.0 else "deceptive")
    return generate_svg_badge(
        badge_id=band_key,
        node_alias=domain,
        score_or_val=f"{pct_str} {status}",
        style=style,
        theme=theme,
        custom_title=f"Credence • {domain}",
        is_unlocked=is_unlocked,
    )


async def get_publisher_analytics(
    session: AsyncSession,
    domain: str,
) -> Optional[PublisherAnalyticsProfile]:
    """Calculate deep aggregate public analytics, forensic sourcing metrics, and trend timelines for a news outlet."""
    clean_domain = extract_root_domain(domain)
    if not clean_domain or clean_domain == "unknown-domain":
        return None

    stmt = (
        select(Audit, Snapshot)
        .join(Snapshot, col(Audit.snapshot_id) == col(Snapshot.id))
        .where(public_audit_clause(), col(Snapshot.url).ilike(f"%{clean_domain}%"))
        .order_by(col(Audit.audited_at).asc(), col(Audit.id).asc())
    )
    rows = list((await session.exec(stmt)).all())

    # Deduplicate matched audits to keep the latest canonical audit per distinct article URL
    latest_by_url: Dict[str, Tuple[Audit, Optional[Snapshot]]] = {}
    for audit, snap in rows:
        target_url = snap.url if snap and snap.url else audit.content_sha256
        root_dom = extract_root_domain(target_url)
        if root_dom == clean_domain:
            latest_by_url[target_url] = (audit, snap)

    matched_audits: List[Audit] = [a for a, _ in latest_by_url.values()]
    matched_snapshots: List[Snapshot] = [s for _, s in latest_by_url.values() if s is not None]

    if not matched_audits:
        return None

    total_audits = len(matched_audits)
    avg_suspicion = sum(a.suspicion_score for a in matched_audits) / max(1, total_audits)
    avg_density = sum(a.suspicion_density for a in matched_audits) / max(1, total_audits)
    avg_confidence = sum(a.confidence_score for a in matched_audits) / max(1, total_audits)

    clean_count = sum(1 for a in matched_audits if a.suspicion_score <= 15.0 and not a.is_satire)
    suspicious_count = sum(1 for a in matched_audits if 15.0 < a.suspicion_score <= 70.0 and not a.is_satire)
    deceptive_count = sum(1 for a in matched_audits if a.suspicion_score > 70.0 and not a.is_satire)
    satire_count = sum(1 for a in matched_audits if a.is_satire)

    # Sourcing & Byline transparency
    byline_count = sum(1 for s in matched_snapshots if s.byline and len(s.byline.strip()) > 2)
    byline_ratio = round(byline_count / max(1, len(matched_snapshots)), 3) if matched_snapshots else 0.5

    # Topic entropy & token concentration
    titles = [s.title for s in matched_snapshots if s.title]
    entropy_res = compute_penalized_topic_entropy(
        titles,
        min_tokens=10,
        default_below_min_tokens=1.0,
    )
    topic_entropy = entropy_res.h_penalized
    top_token_conc = entropy_res.c_top3

    is_astroturf = topic_entropy < ASTROTURF_ENTROPY_THRESHOLD and total_audits >= 5

    # Violations analysis
    all_violations: List[Violation] = []
    audit_ids = [a.id for a in matched_audits if a.id is not None]
    if audit_ids:
        stmt_v = select(Violation).where(col(Violation.audit_id).in_(audit_ids))
        all_violations = list((await session.exec(stmt_v)).all())

    def _clean_domain_str(val: Any) -> str:
        if isinstance(val, (list, tuple)):
            return str(val[0]) if val else "GENERAL"
        return str(val) if val else "GENERAL"

    violations_by_domain: Dict[str, int] = dict(Counter(_clean_domain_str(v.domain) for v in all_violations))

    rule_counts = Counter(v.rule_id for v in all_violations)
    rule_domains = {v.rule_id: _clean_domain_str(v.domain) for v in all_violations}
    registry.load_all()
    top_rules: List[Dict[str, Any]] = []
    for rule_id, count in rule_counts.most_common(10):
        rule_obj = registry.get_rule(rule_id)
        name = rule_obj.name if rule_obj else rule_id
        dom = rule_domains.get(rule_id, "GENERAL")
        top_rules.append(
            {
                "rule_id": rule_id,
                "name": name,
                "domain": dom,
                "violations_count": count,
                "frequency_pct": round((count / total_audits) * 100.0, 1),
            }
        )

    # Forensic sourcing ratios
    single_source_audits = set()
    coi_violation_audits = set()
    advertorial_violation_audits = set()

    for v in all_violations:
        if v.rule_id in ("SPJ-1.1", "SPJ-1.6", "SPJ-1.2"):
            single_source_audits.add(v.audit_id)
        if v.rule_id in ("SPJ-3.1", "SPJ-3.2"):
            coi_violation_audits.add(v.audit_id)
        if v.rule_id in ("DEC-1.4", "SPJ-3.3", "AST-1.1", "DP-1.2"):
            advertorial_violation_audits.add(v.audit_id)

    single_source_ratio = round(len(single_source_audits) / max(1, total_audits), 3)
    coi_disclosure_rate = round(1.0 - (len(coi_violation_audits) / max(1, total_audits)), 3)
    adv_sep_index = round(max(0.0, 100.0 - ((len(advertorial_violation_audits) / max(1, total_audits)) * 100.0)), 1)

    sourcing_metrics = ForensicSourcingMetrics(
        byline_transparency_ratio=byline_ratio,
        single_source_reliance_ratio=single_source_ratio,
        conflict_disclosure_rate=coi_disclosure_rate,
        advertorial_separation_index=adv_sep_index,
    )

    # DCI Calculation
    dci = 100.0 - ((0.50 * avg_suspicion) + (0.30 * min(50.0, avg_density)) + (0.20 * (1.0 - byline_ratio) * 100.0))
    dci = round(min(100.0, max(0.0, dci)), 1)
    trust_band = determine_trust_band(dci)

    # Badges
    badges = []
    if dci >= 85.0 and total_audits >= 3:
        badges.append("🛡️ High Integrity")
    elif dci >= 65.0:
        badges.append("✅ Reliable Newsroom")
    elif dci < 40.0:
        badges.append("🛑 Deceptive Patterns")

    if byline_ratio >= 0.90:
        badges.append("✍️ Byline Transparent")
    if is_astroturf:
        badges.append("📢 Astroturf Alert")
    if coi_disclosure_rate < 0.60:
        badges.append("⚠️ Governance COI Scrutiny")

    # Time-series trend timeline (grouped by date/week)
    buckets: Dict[str, List[Audit]] = defaultdict(list)
    for a in matched_audits:
        if a.audited_at:
            period = a.audited_at.strftime("%Y-%m-%d")
        else:
            period = "2026-08-18"
        buckets[period].append(a)

    trend_timeline: List[PublisherTrendBucket] = []
    for period in sorted(buckets.keys()):
        b_audits = buckets[period]
        b_avg_susp = sum(x.suspicion_score for x in b_audits) / max(1, len(b_audits))
        b_dei = round(max(0.0, min(100.0, 100.0 - b_avg_susp)), 1)
        # Count violations in bucket
        b_ids = [x.id for x in b_audits if x.id is not None]
        b_viols = sum(1 for v in all_violations if v.audit_id in b_ids)
        trend_timeline.append(
            PublisherTrendBucket(
                period_label=period,
                audits_count=len(b_audits),
                avg_suspicion=round(b_avg_susp, 1),
                avg_dci=b_dei,
                violations_count=b_viols,
            )
        )

    # Representative flagged quotes
    flagged_quotes: List[Dict[str, str]] = []
    sorted_violations = sorted(all_violations, key=lambda v: (-v.severity, len(v.quote_or_element)), reverse=False)
    for v in sorted_violations[:5]:
        flagged_quotes.append(
            {
                "rule_id": v.rule_id,
                "domain": v.domain,
                "severity": str(v.severity),
                "quote": v.quote_or_element[:140] + "..." if len(v.quote_or_element) > 140 else v.quote_or_element,
                "reasoning": v.reasoning[:160] + "..." if len(v.reasoning) > 160 else v.reasoning,
            }
        )

    # Representative clean articles
    clean_articles: List[Dict[str, str]] = []
    clean_matched = [a for a in matched_audits if a.suspicion_score <= 15.0]
    for ca in clean_matched[:5]:
        snap_title = "Untitled Article"
        snap_url = ca.content_sha256
        for s in matched_snapshots:
            if s.id == ca.snapshot_id:
                snap_title = s.title or snap_title
                snap_url = s.url or snap_url
                break
        clean_articles.append(
            {
                "title": snap_title,
                "url": snap_url,
                "suspicion_score": f"{ca.suspicion_score:.1f}",
                "audited_at": ca.audited_at.isoformat() if ca.audited_at else "",
            }
        )

    first_audit = matched_audits[0].audited_at.isoformat() if matched_audits[0].audited_at else None
    last_audit = matched_audits[-1].audited_at.isoformat() if matched_audits[-1].audited_at else None

    # All matched audited articles for full public transparency
    snap_map: Dict[int, Snapshot] = {s.id: s for s in matched_snapshots if s.id is not None}
    recent_articles: List[Dict[str, Any]] = []
    for a in reversed(matched_audits):
        target_snap: Optional[Snapshot] = snap_map.get(a.snapshot_id) if a.snapshot_id is not None else None
        target_url = target_snap.url if target_snap else a.content_sha256
        raw_title = target_snap.title if (target_snap and target_snap.title) else ""
        clean_title = raw_title
        if not clean_title or clean_title.startswith("Mesh Submission:") or clean_title.startswith("http"):
            from urllib.parse import unquote, urlparse

            try:
                slug_part = (clean_title.replace("Mesh Submission:", "").strip() if clean_title else "") or target_url
                slug = urlparse(slug_part).path.rstrip("/").split("/")[-1]
                if "." in slug:
                    slug = slug.rsplit(".", 1)[0]
                if slug and len(slug) > 2:
                    clean_title = unquote(slug).replace("-", " ").replace("_", " ").strip().title()
                else:
                    clean_title = f"Article from {clean_domain}"
            except Exception:
                clean_title = "Audited Article"

        source_label = "P2P Mesh"
        if a.evaluation_method:
            em = a.evaluation_method.lower()
            if any(k in em for k in ("sifter", "sentinel", "rss")):
                source_label = "Sentinel Feed"
            elif "genesis" in em:
                source_label = "Genesis Seeder"
            elif "cli" in em or "manual" in em:
                source_label = "CLI / Manual"

        if source_label == "P2P Mesh" and (
            (
                a.node_pubkey
                and ("genesis" in a.node_pubkey.lower() or a.node_pubkey.lower() == GENESIS_NODE_PUBLIC_KEY_HEX.lower())
            )
            or (
                target_url
                and any(
                    s in target_url.lower()
                    for s in (
                        "copper-sky",
                        "pigmentation",
                        "landlords",
                        "bicyclist",
                        "overpass",
                        "battery",
                        "scan-now",
                        "airdrop",
                    )
                )
            )
        ):
            source_label = "Genesis Seeder"

        recent_articles.append(
            {
                "id": a.id,
                "url": target_url,
                "title": clean_title,
                "source": source_label,
                "score": f"{a.suspicion_score:.1f}",
                "suspicion_score": a.suspicion_score,
                "classification": classify_verdict(a.suspicion_score, a.is_satire),
                "confidence_score": a.confidence_score,
                "date": a.audited_at.strftime("%Y-%m-%d") if a.audited_at else "2026-08-20",
                "audited_at": a.audited_at.isoformat() if a.audited_at else "",
                "content_sha256": a.content_sha256,
            }
        )

    return PublisherAnalyticsProfile(
        domain=clean_domain,
        dci_score=dci,
        trust_band=trust_band,
        avg_suspicion=round(avg_suspicion, 1),
        avg_violation_density=round(avg_density, 1),
        confidence_score=round(avg_confidence, 2),
        total_audits=total_audits,
        clean_audits_count=clean_count,
        suspicious_audits_count=suspicious_count,
        deceptive_audits_count=deceptive_count,
        satire_audits_count=satire_count,
        topic_entropy=topic_entropy,
        top_token_concentration=top_token_conc,
        is_astroturf_flagged=is_astroturf,
        sourcing_metrics=sourcing_metrics,
        violations_by_domain=violations_by_domain,
        top_violated_rules=top_rules,
        trend_timeline=trend_timeline,
        representative_flagged_quotes=flagged_quotes,
        representative_clean_articles=clean_articles,
        recent_audited_articles=recent_articles,
        badges=badges,
        first_audited_at=first_audit,
        last_audited_at=last_audit,
        generated_at=utc_now().isoformat(),
    )


async def list_all_publishers_summary(
    session: AsyncSession,
) -> List[Dict[str, Any]]:
    """List summary analytics for all audited publishers in SQLite."""
    stmt = (
        select(Audit, Snapshot)
        .join(Snapshot, col(Audit.snapshot_id) == col(Snapshot.id), isouter=True)
        .where(public_audit_clause())
    )
    rows = list((await session.exec(stmt)).all())
    if not rows:
        return []

    domain_audits: Dict[str, List[Audit]] = defaultdict(list)
    for audit, snap in rows:
        target_url = snap.url if snap and snap.url else audit.content_sha256
        domain = extract_root_domain(target_url)
        if domain in ("unknown-domain", "text://inline", ""):
            continue
        domain_audits[domain].append(audit)

    summaries: List[Dict[str, Any]] = []
    for domain, audits in domain_audits.items():
        total = len(audits)
        avg_susp = sum(a.suspicion_score for a in audits) / max(1, total)
        dei = round(max(0.0, min(100.0, 100.0 - avg_susp)), 1)
        summaries.append(
            {
                "domain": domain,
                "total_audits": total,
                "dci_score": dei,
                "trust_band": determine_trust_band(dei),
                "avg_suspicion": round(avg_susp, 1),
                "last_audited_at": audits[-1].audited_at.isoformat() if audits[-1].audited_at else None,
            }
        )

    summaries.sort(key=lambda s: (-s["total_audits"], -s["dci_score"]))
    return summaries
