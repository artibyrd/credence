"""Configuration, cost profile presets, and environment settings for Credence."""

import os
from enum import Enum
from pathlib import Path
from typing import Any, ClassVar, Dict, Optional

from pydantic import BaseModel, Field, model_validator
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict


class CostProfile(str, Enum):
    """Operational cost profiles mapped to Gemini subscription tiers."""

    OFFLINE = "offline"
    FREE = "free"
    ECONOMY = "economy"
    BALANCED = "balanced"
    ULTRA = "ultra"


class NodeRole(str, Enum):
    """Operational node roles in the sovereign mesh topology."""

    EVALUATOR = "evaluator"  # Active LLM multi-agent auditing engine
    SERVING = "serving"  # Zero-token static public serving node ($0.00 cloud spend)
    HYBRID = "hybrid"  # Standard dynamic auto-switching node


class ExhaustionStrategy(str, Enum):
    """Behavior when LLM token governor budget or upstream quota is exhausted."""

    HEURISTIC_FALLBACK = "heuristic_fallback"  # Fall back to offline structural heuristics (25% cap)
    SERVING_MODE = "serving_mode"  # Switch to static serving mode (zero novel audits)
    DEFER = "defer"  # Defer novel articles to pending queue


# Versioned Offline Structural Heuristics Engine
HEURISTIC_ENGINE_VERSION: str = "v1.1.0"
HEURISTIC_MAX_CONFIDENCE_CEILING: float = 0.25


class CostProfileConfig(BaseModel):
    """Configuration definition for an operational cost profile."""

    profile: CostProfile
    name: str
    description: str
    target_tier: str
    primary_model: str
    escalation_model: str
    triage_model: str
    default_thinking_budget: int = Field(ge=0, description="Legacy thinking tokens allocated per subagent")
    escalation_thinking_budget: int = Field(ge=0, description="Legacy thinking tokens on ambiguous scores")
    default_thinking_level: str = Field(
        default="minimal",
        description="Qualitative Gemini 3.8/4 thinkingLevel per subagent (minimal | low | medium | high)",
    )
    escalation_thinking_level: str = Field(
        default="minimal",
        description="Qualitative Gemini 3.8/4 thinkingLevel on ambiguity escalation (minimal | low | medium | high)",
    )
    triage_thinking_level: str = Field(
        default="minimal",
        description="Qualitative Gemini 3.8/4 thinkingLevel for lightweight triage passes (minimal | low | medium | high)",
    )
    max_tokens_per_hour: int = Field(gt=0)
    max_tokens_per_day: int = Field(gt=0)
    max_daily_budget_usd: float = Field(ge=0.0)
    max_article_words: int = Field(gt=0)
    concurrency_limit: int = Field(gt=0)
    enable_deep_verification: bool = False
    peer_hunger: str = Field(default="active", description="P2P mesh peering appetite: lean | active | voracious")
    target_peer_degree: int = Field(default=4, ge=1, description="Target Watts-Strogatz peer degree k")
    max_peer_connections: int = Field(default=48, ge=2, description="Upper bound peer connection ceiling")


COST_PROFILES: Dict[CostProfile, CostProfileConfig] = {
    CostProfile.OFFLINE: CostProfileConfig(
        profile=CostProfile.OFFLINE,
        name="Offline / Sovereign Air-Gapped [EXPERIMENTAL]",
        description="Deterministic structural heuristics and pattern matching at $0.00 cost [EXPERIMENTAL / BENCHMARK ONLY].",
        target_tier="Local Structural Heuristics Only (Zero Cloud - Experimental)",
        primary_model="offline-heuristic",
        escalation_model="offline-heuristic",
        triage_model="offline-heuristic",
        default_thinking_budget=0,
        escalation_thinking_budget=0,
        default_thinking_level="minimal",
        escalation_thinking_level="minimal",
        triage_thinking_level="minimal",
        max_tokens_per_hour=1,
        max_tokens_per_day=1,
        max_daily_budget_usd=0.00,
        max_article_words=5000,
        concurrency_limit=1,
        enable_deep_verification=False,
        peer_hunger="lean",
        target_peer_degree=2,
        max_peer_connections=8,
    ),
    CostProfile.FREE: CostProfileConfig(
        profile=CostProfile.FREE,
        name="Free / Zero-Marginal-Cost",
        description="Strict zero-spend budget enforcing Gemini API Free Tier limits (15 RPM / 1M TPM) with minimal thinking on Gemini 4 Hydrogen.",
        target_tier="Gemini API Free Tier (Zero-Cost)",
        primary_model="gemini-4-hydrogen",
        escalation_model="gemini-4-hydrogen",
        triage_model="gemini-4-hydrogen",
        default_thinking_budget=0,
        escalation_thinking_budget=0,
        default_thinking_level="minimal",
        escalation_thinking_level="minimal",
        triage_thinking_level="minimal",
        max_tokens_per_hour=50_000,
        max_tokens_per_day=250_000,
        max_daily_budget_usd=0.00,
        max_article_words=1500,
        concurrency_limit=1,
        enable_deep_verification=False,
        peer_hunger="lean",
        target_peer_degree=2,
        max_peer_connections=12,
    ),
    CostProfile.ECONOMY: CostProfileConfig(
        profile=CostProfile.ECONOMY,
        name="Economy / Conservative Developer (Default)",
        description="Most conservative fully functional profile pairing Gemini 4 Hydrogen low-level thinking with strict 15 cent/day ceiling.",
        target_tier="Gemini Pay-As-You-Go ($0.15/day Max Budget)",
        primary_model="gemini-4-hydrogen",
        escalation_model="gemini-4-hydrogen",
        triage_model="gemini-4-hydrogen",
        default_thinking_budget=512,
        escalation_thinking_budget=1024,
        default_thinking_level="low",
        escalation_thinking_level="low",
        triage_thinking_level="minimal",
        max_tokens_per_hour=50_000,
        max_tokens_per_day=300_000,
        max_daily_budget_usd=0.15,
        max_article_words=2500,
        concurrency_limit=2,
        enable_deep_verification=False,
        peer_hunger="lean",
        target_peer_degree=2,
        max_peer_connections=16,
    ),
    CostProfile.BALANCED: CostProfileConfig(
        profile=CostProfile.BALANCED,
        name="Balanced / Developer Standard",
        description="Standard pay-as-you-go developer profile pairing Gemini 4 Hydrogen medium thinking with Gemini 4 Neon ambiguity escalation.",
        target_tier="Gemini Pay-As-You-Go ($0.15/$0.60 per 1M)",
        primary_model="gemini-4-hydrogen",
        escalation_model="gemini-4-neon",
        triage_model="gemini-4-hydrogen",
        default_thinking_budget=2048,
        escalation_thinking_budget=4096,
        default_thinking_level="medium",
        escalation_thinking_level="medium",
        triage_thinking_level="minimal",
        max_tokens_per_hour=100_000,
        max_tokens_per_day=1_000_000,
        max_daily_budget_usd=0.50,
        max_article_words=3000,
        concurrency_limit=3,
        enable_deep_verification=False,
        peer_hunger="active",
        target_peer_degree=4,
        max_peer_connections=48,
    ),
    CostProfile.ULTRA: CostProfileConfig(
        profile=CostProfile.ULTRA,
        name="Ultra / Newsroom Fidelity",
        description="Maximum epistemic depth pairing Gemini 4 Neon high reasoning, Gemini 4 Carbon escalation, and Gemini 4 Hydrogen triage for long-form articles.",
        target_tier="Gemini Advanced / Ultra / Newsroom Desk",
        primary_model="gemini-4-neon",
        escalation_model="gemini-4-carbon",
        triage_model="gemini-4-hydrogen",
        default_thinking_budget=8192,
        escalation_thinking_budget=16384,
        default_thinking_level="high",
        escalation_thinking_level="high",
        triage_thinking_level="low",
        max_tokens_per_hour=2_000_000,
        max_tokens_per_day=10_000_000,
        max_daily_budget_usd=5.00,
        max_article_words=10000,
        concurrency_limit=8,
        enable_deep_verification=True,
        peer_hunger="voracious",
        target_peer_degree=8,
        max_peer_connections=128,
    ),
}


class _DefaultAwareDotEnvSource(PydanticBaseSettingsSource):
    """Prevent boilerplate default DATABASE_URL in .env from shadowing an explicit DB_PATH override."""

    def __init__(
        self,
        settings_cls: type[BaseSettings],
        inner: PydanticBaseSettingsSource,
        default_db_url: str,
    ) -> None:
        super().__init__(settings_cls)
        self._inner = inner
        self._default_db_url = default_db_url

    def get_field_value(self, field: Any, field_name: str) -> tuple[Any, str, bool]:
        return self._inner.get_field_value(field, field_name)

    def __call__(self) -> dict[str, Any]:
        data = dict(self._inner())
        prior = self.current_state
        db_path_explicit = any(k.lower() == "db_path" for k in prior) or any(k.lower() == "db_path" for k in data)
        db_url_explicit = any(k.lower() == "database_url" for k in prior)
        if db_path_explicit and not db_url_explicit:
            for key in list(data):
                if key.lower() == "database_url" and str(data[key]).strip() == self._default_db_url:
                    data.pop(key, None)
        return data


class Settings(BaseSettings):
    """Application settings with .env file support and environment variable overrides."""

    _DEFAULT_DATABASE_URL: ClassVar[str] = "sqlite+aiosqlite:///data/credence.db"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Core environment & paths
    ENV: str = "production"
    DATA_DIR: Path = Path("data")
    DB_PATH: Path = Path("data/credence.db")
    DATABASE_URL: str = f"sqlite+aiosqlite:///{Path('data/credence.db')}"
    SNAPSHOT_DIR: Path = Path("data/snapshots")
    NODE_KEY_PATH: Path = Path("data/node_identity.key")
    TAXONOMY_DIR: Path = Path("credence/taxonomies")

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Allow explicit DB_PATH overrides to derive DATABASE_URL even when .env has the default URL."""
        return (
            init_settings,
            env_settings,
            _DefaultAwareDotEnvSource(settings_cls, dotenv_settings, cls._DEFAULT_DATABASE_URL),
            file_secret_settings,
        )

    @model_validator(mode="after")
    def _sync_database_url_from_db_path(self) -> "Settings":
        """Derive DATABASE_URL from DB_PATH whenever DB_PATH is explicitly overridden without DATABASE_URL."""
        if "DB_PATH" in self.model_fields_set and (
            "DATABASE_URL" not in self.model_fields_set or not self.DATABASE_URL.strip()
        ):
            normalized = Path(os.path.normpath(self.DB_PATH))
            self.DATABASE_URL = f"sqlite+aiosqlite:///{normalized.as_posix()}"
        return self

    # Node Identity and Authoritative Server Naming
    NODE_ALIAS: Optional[str] = None
    SERVER_NAME: Optional[str] = None

    @property
    def effective_node_alias(self) -> str:
        """Resolve authoritative node alias / server name across multi-environment deployments."""
        import os

        explicit = (
            self.NODE_ALIAS
            or self.SERVER_NAME
            or os.getenv("CREDENCE_SERVER_NAME")
            or os.getenv("NODE_ALIAS")
            or os.getenv("SERVER_NAME")
        )
        if explicit:
            return explicit

        gcp_project = os.getenv("GOOGLE_CLOUD_PROJECT") or os.getenv("GCP_PROJECT_ID") or ""
        env = (self.ENV or os.getenv("CREDENCE_ENV") or "").lower()

        if "prod" in gcp_project or env == "production":
            return "credence-prod-us-central1"
        if "dev" in gcp_project or env in ("development", "staging"):
            return "credence-dev-us-central1"

        return "credence-local-anchor"

    # Cloud & Blob Storage Configuration (Local Filesystem or S3 / Cloudflare R2 / GCS)
    STORAGE_BACKEND: str = "local"
    S3_BUCKET_NAME: Optional[str] = None
    S3_ENDPOINT_URL: Optional[str] = None
    S3_ACCESS_KEY_ID: Optional[str] = None
    S3_SECRET_ACCESS_KEY: Optional[str] = None
    S3_REGION_NAME: str = "auto"
    CREDENCE_BACKUP_BUCKET: Optional[str] = None
    CREDENCE_BACKUP_DIR: Path = Path("data/backups")
    CREDENCE_BACKUP_ENABLED: bool = True
    CREDENCE_BOREDOM_ENABLED: bool = True
    CREDENCE_SIFTER_ENABLED: bool = False

    @property
    def effective_backup_bucket(self) -> Optional[str]:
        """Resolve effective Google Cloud Storage or S3 backup bucket."""
        if self.CREDENCE_BACKUP_BUCKET:
            return self.CREDENCE_BACKUP_BUCKET
        import os

        gcs_env = os.getenv("GCS_BACKUP_BUCKET") or os.getenv("CREDENCE_BACKUP_BUCKET")
        if gcs_env:
            return gcs_env
        gcp_project = os.getenv("GOOGLE_CLOUD_PROJECT") or os.getenv("GCP_PROJECT_ID")
        if gcp_project:
            return f"{gcp_project}-seeds-nexus"
        return None

    @property
    def effective_storage_backend(self) -> str:
        """Resolve active storage backend: gcs | s3 | local."""
        if self.STORAGE_BACKEND and self.STORAGE_BACKEND != "local":
            return self.STORAGE_BACKEND
        import os

        if os.getenv("K_SERVICE") or os.getenv("GOOGLE_CLOUD_PROJECT") or os.getenv("GCP_PROJECT_ID"):
            return "gcs"
        if self.S3_BUCKET_NAME or os.getenv("AWS_EXECUTION_ENV"):
            return "s3"
        return "local"

    # Distributed Cache & State Store (Redis / Valkey)
    REDIS_URL: Optional[str] = None

    # Administrative Security & Alert Webhooks
    CREDENCE_ADMIN_API_KEY: Optional[str] = None
    CREDENCE_ADMIN_EMAILS: str = ""
    CREDENCE_TRUSTED_WORKER_PUBKEYS: str = ""  # Comma-separated 64-hex Ed25519 pubkeys trusted as consensus anchors
    CREDENCE_TRUST_LOOPBACK: bool = False
    CREDENCE_EDGE_ORIGIN_SECRET: Optional[str] = None
    CREDENCE_CRON_SERVICE_ACCOUNT_EMAIL: Optional[str] = None
    CREDENCE_CRON_AUDIENCE: Optional[str] = None
    CREDENCE_CF_ACCESS_TEAM_DOMAIN: Optional[str] = None
    CREDENCE_CF_ACCESS_AUD: Optional[str] = None
    CREDENCE_OAUTH_GOOGLE_CLIENT_ID: Optional[str] = None
    CREDENCE_OAUTH_GITHUB_CLIENT_ID: Optional[str] = None
    DISCORD_ALERT_WEBHOOK_URL: Optional[str] = None
    SLACK_ALERT_WEBHOOK_URL: Optional[str] = None

    # Playwright Snapshotting Configuration
    HEADLESS_BROWSER: bool = True
    PLAYWRIGHT_TIMEOUT_MS: int = 15000
    BROWSER_TIMEOUT_MS: int = 15000
    MAX_CONCURRENT_SNAPSHOTS: int = 1  # Memory-safe concurrency gate

    # Active Cost & Operational Profile (Defaults to ECONOMY)
    CREDENCE_PROFILE: CostProfile = CostProfile.ECONOMY

    # Multi-Agent & Platform-Agnostic LLM Models
    CREDENCE_MODEL_API_KEY: Optional[str] = None
    CREDENCE_LLM_PROVIDER: Optional[str] = None
    CREDENCE_GEMINI_API_KEY: Optional[str] = None
    GEMINI_API_KEY: Optional[str] = None
    ANTHROPIC_API_KEY: Optional[str] = None
    OPENAI_API_KEY: Optional[str] = None
    DEEPSEEK_API_KEY: Optional[str] = None
    OLLAMA_HOST: Optional[str] = None
    OLLAMA_BASE_URL: Optional[str] = None
    DEFAULT_SPECIALIST_MODEL: str = "gemini-4-hydrogen"
    DEFAULT_WORKER_MODEL: str = "google/gemini-4-hydrogen"
    DEFAULT_TRIAGE_MODEL: str = "gemini-4-hydrogen"
    DEFAULT_THINKING_LEVEL: str = "low"
    ESCALATION_THINKING_LEVEL: str = "low"
    DEFAULT_THINKING_BUDGET: int = 512
    ESCALATION_THINKING_BUDGET: int = 1024

    # Token Safety Governor & Circuit Breaker
    MAX_TOKENS_PER_HOUR: int = 50_000
    MAX_TOKENS_PER_DAY: int = 300_000
    MAX_DAILY_BUDGET_USD: float = 0.15
    ENABLE_CIRCUIT_BREAKER: bool = True

    # Sovereign Node Role & Exhaustion Strategies
    CREDENCE_NODE_ROLE: NodeRole = Field(default=NodeRole.SERVING)
    CREDENCE_EXHAUSTION_STRATEGY: ExhaustionStrategy = Field(default=ExhaustionStrategy.SERVING_MODE)
    CREDENCE_SENTINEL_ENABLED: bool = Field(default=False)
    CREDENCE_AUTO_RESCORE_HEURISTICS: bool = True
    HEURISTIC_ENGINE_VERSION: str = HEURISTIC_ENGINE_VERSION
    HEURISTIC_MAX_CONFIDENCE_CEILING: float = HEURISTIC_MAX_CONFIDENCE_CEILING

    def model_post_init(self, __context: Any) -> None:
        """Apply production vs development default server topologies."""
        import os

        env_val = (self.ENV or os.getenv("CREDENCE_ENV") or "").lower()
        gcp_project = (os.getenv("GOOGLE_CLOUD_PROJECT") or os.getenv("GCP_PROJECT_ID") or "").lower()
        is_prod = "prod" in gcp_project or env_val == "production"

        explicit_role = os.getenv("CREDENCE_NODE_ROLE")
        if not explicit_role:
            self.CREDENCE_NODE_ROLE = NodeRole.SERVING if is_prod else NodeRole.HYBRID

        explicit_ex = os.getenv("CREDENCE_EXHAUSTION_STRATEGY")
        if not explicit_ex:
            self.CREDENCE_EXHAUSTION_STRATEGY = (
                ExhaustionStrategy.SERVING_MODE if is_prod else ExhaustionStrategy.HEURISTIC_FALLBACK
            )

        explicit_sent = os.getenv("CREDENCE_SENTINEL_ENABLED")
        if explicit_sent is None:
            self.CREDENCE_SENTINEL_ENABLED = not is_prod

    # P2P Mesh & MCP Networking
    MESH_ENABLED: bool = True
    MESH_HOST: str = "0.0.0.0"  # noqa: S104
    MESH_PORT: int = 8765
    PEER_SEEDS: str = ""  # Comma-separated list of peer ws://host:port endpoints
    CONSENSUS_THRESHOLD: float = 0.66
    RATE_LIMIT_MSGS_PER_SEC: int = 50
    HTTP_RATE_LIMIT_PER_MIN: int = 300
    TRUSTED_PROXY_HOPS: Optional[int] = None
    MEMPOOL_GALILEO_ESCALATION_ENABLED: bool = True
    MCP_HOST: str = "0.0.0.0"  # noqa: S104
    MCP_PORT: int = 8000

    # Canonical Domain Endpoints & P2P Bootstrapping
    DEFAULT_SEED_URL: str = "https://seeds.credence.nexus/peers.json"
    CANONICAL_MCP_URL: str = "https://mcp.credence.run/sse"
    CANONICAL_TAXONOMY_URL: str = "https://taxonomies.credence.foundation"
    CANONICAL_REPORT_URL: str = "https://credence.report"
    CREDENCE_SENTINEL_NODE_URL: str = "https://credence.run"
    TRUSTED_ROOT_PUBKEY: Optional[str] = None
    ENABLE_LOCAL_DISCOVERY: bool = True
    DISCOVERY_BEACON_PORT: int = 8766
    DISCOVERY_TIMEOUT_SEC: float = 2.0

    def get_profile_config(self) -> CostProfileConfig:
        """Retrieve the CostProfileConfig for the active CREDENCE_PROFILE."""
        cfg = COST_PROFILES.get(self.CREDENCE_PROFILE, COST_PROFILES[CostProfile.ECONOMY]).model_copy()
        if self.MAX_TOKENS_PER_HOUR != 50_000:
            cfg.max_tokens_per_hour = self.MAX_TOKENS_PER_HOUR
        if self.MAX_TOKENS_PER_DAY != 300_000:
            cfg.max_tokens_per_day = self.MAX_TOKENS_PER_DAY
        if self.MAX_DAILY_BUDGET_USD != 0.15:
            cfg.max_daily_budget_usd = self.MAX_DAILY_BUDGET_USD
        return cfg


settings = Settings()
