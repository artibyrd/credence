"""SQLModel Database Models for Credence.

Defines schemas for:
- Snapshot: Captured webpage metadata, DOM/screenshot paths, and cryptographic hashes.
- Audit: Evaluated suspicion scores, satire flags, and attestation signatures.
- Violation: Granular rule violations linked to exact cited quotes and evidence.
- TokenUsage: In-database token consumption, thinking tokens, and cost tracking.
"""

from datetime import datetime, timezone
from enum import Enum
from typing import Any, List, Optional

from sqlalchemy import or_
from sqlmodel import Field, Relationship, SQLModel, col

REMOTE_WORKER_ANCHOR_METHOD = "fastmcp_remote_worker_anchor"
MESH_UNVERIFIED_CONTRIBUTOR_METHOD = "mesh_unverified_contributor"
MEMPOOL_UNANCHORED_PROVISIONAL_METHOD = "worker_unanchored_provisional"
NON_AUTHORITATIVE_AUDIT_METHODS: frozenset[str] = frozenset(
    {
        REMOTE_WORKER_ANCHOR_METHOD,
        MESH_UNVERIFIED_CONTRIBUTOR_METHOD,
        MEMPOOL_UNANCHORED_PROVISIONAL_METHOD,
    }
)


def utc_now() -> datetime:
    """Return current UTC timestamp."""
    return datetime.now(timezone.utc)


def public_audit_clause() -> Any:
    """SQLModel WHERE clause excluding non-authoritative single-key remote anchor receipts."""
    return or_(
        col(Audit.evaluation_method).is_(None),
        col(Audit.evaluation_method).notin_(NON_AUTHORITATIVE_AUDIT_METHODS),
    )


class Snapshot(SQLModel, table=True):
    """Stores metadata and content hashes for a dual-captured webpage snapshot."""

    id: Optional[int] = Field(default=None, primary_key=True)
    url: str = Field(index=True, description="Target canonical URL")
    captured_at: datetime = Field(default_factory=utc_now, description="UTC snapshot timestamp")
    content_sha256: str = Field(index=True, description="Normalized text SHA-256 hash")
    simhash_64: str = Field(index=True, description="Hex representation of 64-bit SimHash")
    dom_file_path: Optional[str] = Field(default=None, description="Relative path to stored HTML DOM dump")
    screenshot_file_path: Optional[str] = Field(
        default=None, description="Relative path to stored visual screenshot PNG"
    )
    clean_text_length: int = Field(default=0, description="Length of cleaned extracted text")
    word_count: int = Field(default=0, description="Extracted text word count")
    title: Optional[str] = Field(default=None, description="Page title")
    byline: Optional[str] = Field(default=None, description="Author byline if detected")
    site_name: Optional[str] = Field(default=None, description="Publisher or site name")
    is_satire_cue: bool = Field(default=False, description="Whether snapshot contained explicit satire metadata cues")

    # Revision Chaining & Temporal Differentials
    parent_snapshot_id: Optional[int] = Field(
        default=None, foreign_key="snapshot.id", index=True, description="Parent snapshot ID for revision chaining"
    )
    revision_index: int = Field(default=1, description="Sequential revision index for this URL")
    content_diff: Optional[str] = Field(
        default=None, description="JSON serialized line/token diff from parent snapshot"
    )
    token_drift: float = Field(default=0.0, description="Normalized semantic drift from parent snapshot (0.0-1.0)")
    is_editorial_update: bool = Field(
        default=False, description="Whether snapshot contained explicit editorial correction notes"
    )

    # Relationships
    audits: List["Audit"] = Relationship(
        back_populates="snapshot",
        cascade_delete=True,
    )


class Audit(SQLModel, table=True):
    """Stores full audit report, suspicion score, satire verdict, and cryptographic signature."""

    id: Optional[int] = Field(default=None, primary_key=True)
    snapshot_id: int = Field(foreign_key="snapshot.id", index=True)
    audited_at: datetime = Field(default_factory=utc_now, index=True, description="UTC audit timestamp")
    content_sha256: str = Field(index=True, description="SHA-256 of snapshot content")

    # Scoring & Calibration
    suspicion_score: float = Field(default=0.0, description="Calibrated suspicion score from 0.0 to 100.0")
    suspicion_density: float = Field(default=0.0, description="Violations per 1,000 words")
    confidence_score: float = Field(default=1.0, description="Aggregate evaluation confidence (0.0 to 1.0)")
    classification: str = Field(
        default="CLEAN", description="Verdict classification band (e.g. CLEAN, SUSPICIOUS, DECEPTIVE, SATIRE_PARODY)"
    )
    score_delta: Optional[float] = Field(
        default=None, description="Suspicion score delta compared to parent revision (S_t - S_{t-1})"
    )
    violations_added_count: int = Field(
        default=0, description="Number of newly introduced violations compared to parent"
    )
    violations_resolved_count: int = Field(default=0, description="Number of resolved violations compared to parent")

    # Satire & Poe's Law Safeguards
    is_satire: bool = Field(default=False, index=True, description="True if content is comedic/satirical parody")
    content_type: str = Field(
        default="NEWS_ARTICLE",
        description="Content type category (e.g. NEWS_ARTICLE, OPINION, SATIRE_PARODY, ADVERTORIAL)",
    )
    satire_notes: Optional[str] = Field(default=None, description="Satire classification explanation or guidance")

    # Mesh & Attestation Signatures
    node_pubkey: Optional[str] = Field(default=None, description="Ed25519 public key of evaluating node")
    node_signature: Optional[str] = Field(
        default=None, description="Ed25519 cryptographic signature of attestation JSON"
    )
    taxonomies_used_json: str = Field(default="{}", description="JSON map of {catalog_id: catalog_hash}")
    quota_preserved: bool = Field(
        default=False, description="True if audit fell back to offline heuristics to preserve token quota"
    )
    evaluation_method: str = Field(
        default="llm_multi_agent",
        index=True,
        description="Method used for evaluation (llm_multi_agent or offline_structural_heuristic)",
    )
    evaluation_model: Optional[str] = Field(
        default=None, description="Exact cognitive model or engine used (e.g. gemini-3.7-flash, antigravity_pro)"
    )
    taxonomy_root_hash: Optional[str] = Field(
        default=None, index=True, description="Composite SHA-256 root hash of active taxonomy suite"
    )
    sourcing_ratios_json: str = Field(
        default="{}", description="JSON map of publisher sourcing ratios (R_byline, R_single, R_COI, ASI, DCI)"
    )

    # Relationships
    snapshot: Optional[Snapshot] = Relationship(back_populates="audits")
    violations: List["Violation"] = Relationship(
        back_populates="audit",
        cascade_delete=True,
    )


class Violation(SQLModel, table=True):
    """Stores an itemized violation citing specific taxonomy rules and grounded excerpts."""

    id: Optional[int] = Field(default=None, primary_key=True)
    audit_id: int = Field(foreign_key="audit.id", index=True)
    rule_id: str = Field(index=True, description="Rule code (e.g. SPJ-1.1, FALLACY-2.2, DP-1.1)")
    rule_uri: str = Field(index=True, description="Full namespaced rule URI")
    domain: str = Field(index=True, description="Root taxonomy domain (e.g. JOURNALISTIC_ETHICS)")
    cluster_id: str = Field(description="Thematic cluster ID")
    severity: int = Field(ge=1, le=5, description="Rule violation severity (1 to 5)")
    confidence: float = Field(ge=0.0, le=1.0, default=1.0, description="Agent confidence in this violation")
    quote_or_element: str = Field(description="Exact grounded excerpt from text or DOM element")
    reasoning: str = Field(description="Justification connecting the quote to the violated rule")
    line_or_selector: Optional[str] = Field(default=None, description="Source line number or DOM CSS selector")

    # Relationships
    audit: Optional[Audit] = Relationship(back_populates="violations")


class TokenUsage(SQLModel, table=True):
    """Stores token consumption, thinking tokens, and estimated USD cost per subagent call."""

    id: Optional[int] = Field(default=None, primary_key=True)
    timestamp: datetime = Field(default_factory=utc_now, index=True, description="UTC timestamp of API call")
    model_name: str = Field(index=True, description="Gemini model identifier (e.g. gemini-3.7-flash)")
    prompt_tokens: int = Field(default=0, description="Input prompt token count")
    completion_tokens: int = Field(default=0, description="Output candidate token count")
    thinking_tokens: int = Field(default=0, description="Reasoning/thinking token count")
    total_tokens: int = Field(default=0, description="Total tokens consumed")
    estimated_cost_usd: float = Field(default=0.0, description="Estimated cost in USD")
    caller: str = Field(default="specialist", index=True, description="Subagent caller name")
    was_escalated: bool = Field(default=False, description="Whether this call was an escalated evaluation")


class PeerMetric(SQLModel, table=True):
    """Stores observed peer node quality metrics and reputation history."""

    id: Optional[int] = Field(default=None, primary_key=True)
    node_pubkey: str = Field(index=True, unique=True, description="Ed25519 public key hex of the peer node")
    node_alias: str = Field(default="credence-node", description="Human-readable node label")
    ws_url: str = Field(description="WebSocket endpoint URL for the peer")
    last_seen: datetime = Field(
        default_factory=utc_now, index=True, description="Last successful communication timestamp"
    )
    first_seen: datetime = Field(default_factory=utc_now, description="First recorded appearance of node identity")
    total_heartbeats_sent: int = Field(default=0, description="Total ping/heartbeat attempts")
    successful_heartbeats: int = Field(default=0, description="Successful pong/heartbeat responses")
    average_latency_ms: float = Field(default=100.0, description="Exponential moving average latency in milliseconds")
    total_attestations_evaluated: int = Field(default=0, description="Number of consensus rounds participated in")
    median_score_deviations_sum: float = Field(
        default=0.0, description="Accumulated absolute deviation from robust median"
    )
    grounded_citations_count: int = Field(default=0, description="Verified verbatim cited quotes")
    total_citations_count: int = Field(default=0, description="Total cited quotes submitted by peer")
    has_valid_catalog_hashes: bool = Field(default=True, description="True if peer runs matching taxonomy versions")
    quality_score: float = Field(default=0.5, description="Composite calculated quality score (0.0 to 1.0)")
    is_seed_candidate: bool = Field(
        default=False, index=True, description="True if node qualifies as a top seed candidate"
    )
    team_tag: Optional[str] = Field(default=None, index=True, description="Federation team / organization tag")
    tokens_seeded_count: int = Field(default=0, description="Total LLM tokens saved for peers via adopted attestations")
    attestations_seeded_count: int = Field(default=0, description="Total signed audits adopted by peers")
    galileo_discoveries_count: int = Field(default=0, description="Consensus-shifting grounded detections")
    traffic_class: str = Field(
        default="STANDARD", description="P2P Traffic Class: FAST_LANE, STANDARD, CHOKED, QUARANTINED"
    )
    ip_subnet: Optional[str] = Field(
        default=None, index=True, description="Normalized /24 or /48 network prefix for Sybil clustering"
    )
    badges_unlocked_json: str = Field(default="[]", description="JSON list of earned badge IDs and award metadata")


class Subject(SQLModel, table=True):
    """Stores registered hierarchical subject namespaces and evaluation taxonomy mappings."""

    id: Optional[int] = Field(default=None, primary_key=True)
    subject_id: str = Field(
        index=True, unique=True, description="Hierarchical namespace ID (e.g. apiculture.equipment)"
    )
    title: str = Field(description="Human-readable subject title")
    description: str = Field(default="", description="Subject scope explanation")
    parent_id: Optional[str] = Field(default=None, index=True, description="Parent subject namespace ID")
    is_active: bool = Field(default=True, index=True, description="Whether subject is active for classification")
    created_at: datetime = Field(default_factory=utc_now, index=True, description="UTC registration timestamp")


class DomainMetric(SQLModel, table=True):
    """Stores observed empirical domain expertise metrics for a node within a specific subject."""

    id: Optional[int] = Field(default=None, primary_key=True)
    node_pubkey: str = Field(index=True, description="Ed25519 public key hex of the node")
    subject_id: str = Field(index=True, description="Subject namespace ID (e.g. apiculture.equipment)")
    evaluations_count: int = Field(default=0, description="Total audits completed in this subject")
    median_deviations_sum: float = Field(default=0.0, description="Cumulative deviation from domain robust median")
    grounded_quotes_count: int = Field(default=0, description="Verbatim grounded technical citations")
    total_quotes_count: int = Field(default=0, description="Total citations submitted in this domain")
    unique_domains_count: int = Field(default=1, description="Number of distinct origin FQDNs evaluated in this domain")
    seen_domains_json: str = Field(
        default="[]",
        description="JSON list of distinct normalized origin FQDNs evaluated in this subject",
    )
    slashing_count: int = Field(default=0, description="Number of times expertise was slashed for hallucinations")
    expertise_score: float = Field(default=0.05, description="Empirical expertise score E_i(subject) from 0.05 to 1.0")
    recent_deviations_json: str = Field(
        default="[]",
        description="JSON-serialized rolling window of the last 20 absolute consensus deviations",
    )
    consecutive_zero_dampening: int = Field(
        default=0,
        description="Count of consecutive evaluations where Galileo dampening reached 0.0",
    )
    first_evaluated_at: datetime = Field(default_factory=utc_now, description="First evaluation timestamp in domain")
    last_evaluated_at: datetime = Field(default_factory=utc_now, description="Most recent evaluation timestamp")


class FeedSubscription(SQLModel, table=True):
    """Stores syndicated RSS/Atom/JSON feed subscriptions and polling metadata."""

    id: Optional[int] = Field(default=None, primary_key=True)
    feed_url: str = Field(index=True, unique=True, description="Syndicated feed URL (RSS, Atom, or JSON)")
    title: str = Field(default="", description="Human-readable feed title")
    feed_format: str = Field(default="rss", description="Feed format: rss, atom, or json")
    subject_tag: str = Field(default="journalism.news", index=True, description="Default subject namespace tag")
    priority_tier: int = Field(
        default=2, ge=1, le=4, description="Priority tier (1=Breaking/Volatile, 2=News, 3=Blogs, 4=Satire)"
    )
    etag: Optional[str] = Field(default=None, description="HTTP ETag header for conditional requests")
    last_modified: Optional[str] = Field(default=None, description="HTTP Last-Modified header for conditional requests")
    polling_interval_seconds: int = Field(default=900, description="Polling interval in seconds")
    last_polled_at: Optional[datetime] = Field(default=None, description="UTC timestamp of last poll")
    is_active: bool = Field(default=True, index=True, description="Whether feed polling is active")
    is_satire: bool = Field(default=False, description="True if feed is a dedicated satire publication")
    is_sentinel: bool = Field(
        default=False,
        index=True,
        description="True if feed is in Sentinel Mode for high-frequency prioritized scanning",
    )
    sentinel_interval_seconds: int = Field(
        default=300, ge=60, description="High-frequency polling interval in seconds when in Sentinel Mode"
    )
    created_at: datetime = Field(default_factory=utc_now, index=True, description="Subscription creation timestamp")


class FeedItem(SQLModel, table=True):
    """Stores discovered syndicated feed items, processing status, and mesh adoption records."""

    id: Optional[int] = Field(default=None, primary_key=True)
    item_url: str = Field(index=True, unique=True, description="Target article URL")
    feed_id: Optional[int] = Field(default=None, foreign_key="feedsubscription.id", index=True)
    title: str = Field(default="", description="Article headline title")
    subject_id: str = Field(default="journalism.news", index=True, description="Classified subject namespace")
    published_at: Optional[datetime] = Field(default=None, description="Article published timestamp")
    discovered_at: datetime = Field(default_factory=utc_now, index=True, description="Feed item discovery timestamp")
    processing_status: str = Field(
        default="pending",
        index=True,
        description="Status: pending, mesh_adopted, evaluated, skipped, failed, specialist_needed",
    )
    adopted_from_node: Optional[str] = Field(
        default=None, description="Node pubkey whose signed attestation was adopted at 0 token cost"
    )
    tokens_saved: int = Field(default=0, description="Estimated LLM tokens saved via zero-token mesh adoption")


class DomainReputation(SQLModel, table=True):
    """Stores observed domain-level reputation, quarantine status, and BuzzFeed Doctrine redemption metrics."""

    id: Optional[int] = Field(default=None, primary_key=True)
    domain: str = Field(index=True, unique=True, description="Normalized lowercased domain name (FQDN)")
    reputation_score: float = Field(
        default=50.0, ge=0.0, le=100.0, description="Calibrated domain trust score from 0.0 to 100.0 (default 50.0)"
    )
    audits_count: int = Field(default=0, description="Total audits completed for articles on this domain")
    clean_audits_count: int = Field(default=0, description="Total audits with suspicion score <= 20.0")
    deceptive_audits_count: int = Field(default=0, description="Total audits with suspicion score >= 60.0")
    consecutive_clean_count: int = Field(default=0, description="Current run of consecutive clean audits")
    consecutive_deceptive_count: int = Field(default=0, description="Current run of consecutive deceptive audits")
    status: str = Field(
        default="NEUTRAL",
        index=True,
        description="Reputation status: TRUSTED, NEUTRAL, SUSPICIOUS, QUARANTINED_PROBATION, PROBATIONARY_RECOVERY",
    )
    is_sentinel: bool = Field(default=False, index=True, description="True if domain is marked as a sentinel source")
    polling_backoff_factor: float = Field(
        default=1.0, description="Multiplier for syndicated feed polling interval (1.0x to 64.0x)"
    )
    distinct_clean_subjects_json: str = Field(
        default="[]", description="JSON list of distinct subject IDs cleared during probation"
    )
    redemption_progress_pct: float = Field(
        default=0.0, ge=0.0, le=100.0, description="Progress percentage towards graduating from probation"
    )
    first_seen_at: datetime = Field(default_factory=utc_now, description="Timestamp of first encounter")
    last_audited_at: datetime = Field(default_factory=utc_now, index=True, description="Timestamp of most recent audit")
    quarantined_at: Optional[datetime] = Field(default=None, description="Timestamp when domain entered quarantine")
    graduated_at: Optional[datetime] = Field(default=None, description="Timestamp when domain graduated from probation")


class EpistemicTier(str, Enum):
    SPROUT = "SPROUT"
    SIFTER = "SIFTER"
    AUDITOR = "AUDITOR"
    SPECIALIST = "SPECIALIST"
    ROOT_ANCHOR = "ROOT_ANCHOR"


class AuditJob(SQLModel, table=True):
    """Represents an audit job in the Open Epistemic Mempool queue."""

    id: Optional[int] = Field(default=None, primary_key=True)
    job_id: str = Field(index=True, unique=True, description="UUID string identifying the queued job")
    url: str = Field(index=True, description="Target canonical URL")
    content_sha256: str = Field(index=True, description="Normalized text SHA-256 hash")
    normalized_text: str = Field(default="", description="Normalized prose or cleaned text content for evaluation")
    priority: int = Field(
        default=2, index=True, description="Job priority: 1=Interactive/FastMCP, 2=Default, 3=Feed/Batch"
    )
    client_affinity: Optional[str] = Field(
        default=None, index=True, description="Client ID for self-serve affinity filtering"
    )
    subject_id: Optional[str] = Field(
        default=None, index=True, description="Optional subject namespace tag for domain-weighted consensus"
    )
    target_quorum: int = Field(default=3, description="Target quorum of distinct model family evaluations")
    is_operator_enqueued: bool = Field(default=False, description="True iff enqueued by an authenticated operator")
    enqueued_by_pubkey: Optional[str] = Field(
        default=None, index=True, description="Optional Ed25519 pubkey of caller who enqueued the job"
    )
    status: str = Field(default="pending", index=True, description="Status: pending, claimed, completed, failed")
    active_leases_json: str = Field(
        default="[]",
        description="JSON list of active leases: [{lease_id, worker_pubkey, model_family, expires_at}]",
    )
    completed_models_json: str = Field(
        default="[]", description="JSON list of completed model families: [family1, family2, ...]"
    )
    completed_workers_json: str = Field(
        default="[]", description="JSON list of worker pubkeys that already submitted passes on this job"
    )
    staged_submissions_json: str = Field(
        default="[]",
        description="JSON list of verified worker submissions staged until consensus quorum finalizes",
    )
    is_consensus_ready: bool = Field(
        default=False, index=True, description="True when target quorum or required passes have converged"
    )
    consensus_verdict_json: Optional[str] = Field(default=None, description="Serialized ConsensusVerdict JSON if ready")
    created_at: datetime = Field(default_factory=utc_now, index=True, description="UTC creation timestamp")
    completed_at: Optional[datetime] = Field(default=None, description="UTC completion timestamp")


class WorkerRecord(SQLModel, table=True):
    """Represents a volunteer compute worker contributing to the epistemic mempool."""

    id: Optional[int] = Field(default=None, primary_key=True)
    worker_pubkey: str = Field(index=True, unique=True, description="Ed25519 public key hex of the worker")
    worker_alias: str = Field(default="volunteer-worker", description="Human-readable worker label")
    model_family: str = Field(default="general", index=True, description="Declared or observed base model family")
    model_slug: str = Field(default="google/gemini-4-hydrogen", description="Most recent model URI / slug")
    total_completed: int = Field(default=0, description="Total audits completed by worker")
    tokens_donated: int = Field(default=0, description="Estimated total tokens donated")
    bounties_cleared: int = Field(default=0, description="Number of mempool bounties fulfilled")
    consensus_anchors_count: int = Field(default=0, description="Audits that successfully served as consensus anchors")
    grounded_violations_count: int = Field(default=0, description="Total verbatim-grounded violations cited")
    grounding_rejections_count: int = Field(
        default=0, description="Total ungrounded submissions rejected by coordinator"
    )
    distinct_models_json: str = Field(
        default="[]", description="JSON list of distinct canonical model families contributed by this worker"
    )
    fastest_turnaround_sec: Optional[float] = Field(
        default=None, description="Fastest verified claim-to-submit turnaround time in seconds"
    )
    weekend_completed_count: int = Field(default=0, description="Audits completed during UTC Saturday/Sunday")
    night_owl_completed_count: int = Field(default=0, description="Audits completed during UTC 00:00-05:59")
    pioneer_families_count: int = Field(
        default=0, description="Number of model families first introduced to this coordinator by this worker"
    )
    quality_score: float = Field(default=0.50, description="Calculated worker quality score (0.0 to 1.0)")
    recent_deviations_json: str = Field(
        default="[]",
        description="JSON-serialized rolling window of the last 20 worker deviations from quorum medians",
    )
    consensus_evaluations_count: int = Field(
        default=0,
        description="Total finalized mempool consensus evaluations recorded for baseline deviation tracking",
    )
    median_deviations_sum: float = Field(
        default=0.0,
        description="Cumulative absolute deviation from finalized mempool quorum medians",
    )
    divergence_slashes_count: int = Field(
        default=0,
        description="Count of automated divergence slashes applied to the worker",
    )
    consecutive_zero_dampening: int = Field(
        default=0,
        description="Consecutive zero-dampening streak for automated escalation",
    )
    first_seen: datetime = Field(default_factory=utc_now, description="First recorded active timestamp")
    last_seen: datetime = Field(
        default_factory=utc_now, index=True, description="Most recent heartbeat/claim/submit timestamp"
    )
    badges_unlocked_json: str = Field(default="[]", description="JSON list of earned badge IDs")
