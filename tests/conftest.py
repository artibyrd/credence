"""Pytest Configuration and Fixtures for Credence Test Suite."""

from pathlib import Path
from typing import AsyncGenerator

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool
from sqlmodel.ext.asyncio.session import AsyncSession

from credence.cache.distributed import reset_state_store
from credence.db import init_db
from credence.taxonomy_loader import TaxonomyRegistry

_AMBIENT_LLM_KEY_VARS = (
    "ANTHROPIC_API_KEY",
    "CREDENCE_GEMINI_API_KEY",
    "CREDENCE_LLM_PROVIDER",
    "CREDENCE_MODEL_API_KEY",
    "DEEPSEEK_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "OLLAMA_BASE_URL",
    "OLLAMA_HOST",
    "OPENAI_API_KEY",
    "OPENAI_COMPATIBLE_BASE_URL",
    "OPENROUTER_API_KEY",
    "VERTEX_BEARER_TOKEN",
)

_AMBIENT_LLM_SETTINGS_ATTRS = (
    "ANTHROPIC_API_KEY",
    "CREDENCE_GEMINI_API_KEY",
    "CREDENCE_LLM_PROVIDER",
    "CREDENCE_MODEL_API_KEY",
    "DEEPSEEK_API_KEY",
    "GEMINI_API_KEY",
    "OLLAMA_BASE_URL",
    "OLLAMA_HOST",
    "OPENAI_API_KEY",
)


_AMBIENT_SECURITY_VARS = (
    "CREDENCE_CRON_AUDIENCE",
    "CREDENCE_CRON_SERVICE_ACCOUNT_EMAIL",
    "CREDENCE_EDGE_ORIGIN_SECRET",
)


@pytest.fixture(autouse=True)
def isolate_static_web_catalog_exports(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Redirect default export_catalog_to_disk(output_dir=None) away from tracked web/*.json files."""
    import credence.germinate as germinate_mod

    isolated_report_dir = tmp_path_factory.mktemp("web_catalog_export") / "credence.report"
    monkeypatch.setattr(germinate_mod, "DEFAULT_WEB_REPORT_DIR", isolated_report_dir)


@pytest.fixture(autouse=True)
def auto_hermetic_unit_env(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Scrub ambient security/allowlist vars across all offline tiers and LLM env vars during unit tests."""
    from credence.config import settings

    # Scrub ambient security & trust-anchor vars across every non-e2e test tier (unit + offline integration)
    if request.node.get_closest_marker("e2e") is None:
        monkeypatch.delenv("CREDENCE_TRUSTED_WORKER_PUBKEYS", raising=False)
        monkeypatch.setattr(settings, "CREDENCE_TRUSTED_WORKER_PUBKEYS", "")
        for var in _AMBIENT_SECURITY_VARS:
            monkeypatch.delenv(var, raising=False)
            monkeypatch.setattr(settings, var, None)

    if request.node.get_closest_marker("unit") is not None:
        for var in _AMBIENT_LLM_KEY_VARS:
            monkeypatch.delenv(var, raising=False)
        for attr in _AMBIENT_LLM_SETTINGS_ATTRS:
            monkeypatch.setattr(settings, attr, None)


@pytest.fixture(autouse=True)
def reset_governor_state():
    """Reset distributed state store and in-memory rate limiters before and after each test."""
    from credence.server.api.queue_guards import reset_public_enqueue_rate_limit
    from credence.server.api.queue_trust import (
        reset_public_anchor_rate_limit,
        reset_public_claim_rate_limit,
    )
    from credence.server.middleware.rate_limit import reset_rate_limiters

    reset_state_store()
    reset_rate_limiters()
    reset_public_enqueue_rate_limit()
    reset_public_claim_rate_limit()
    reset_public_anchor_rate_limit()
    yield
    reset_rate_limiters()
    reset_public_enqueue_rate_limit()
    reset_public_claim_rate_limit()
    reset_public_anchor_rate_limit()


@pytest.fixture
def fixtures_dir() -> Path:
    """Return path to test fixtures directory."""
    return Path(__file__).resolve().parent / "fixtures" / "html"


@pytest.fixture
def clean_html(fixtures_dir: Path) -> str:
    """Return contents of clean news article fixture."""
    return (fixtures_dir / "clean_article.html").read_text(encoding="utf-8")


@pytest.fixture
def satire_html(fixtures_dir: Path) -> str:
    """Return contents of satire news article fixture."""
    return (fixtures_dir / "satire_article.html").read_text(encoding="utf-8")


@pytest.fixture
def deceptive_html(fixtures_dir: Path) -> str:
    """Return contents of deceptive UI page fixture."""
    return (fixtures_dir / "deceptive_page.html").read_text(encoding="utf-8")


@pytest.fixture
def fallacious_html(fixtures_dir: Path) -> str:
    """Return contents of fallacious op-ed fixture."""
    return (fixtures_dir / "fallacious_op_ed.html").read_text(encoding="utf-8")


@pytest.fixture
def test_registry() -> TaxonomyRegistry:
    """Return a fresh TaxonomyRegistry loaded with standard catalogs."""
    reg = TaxonomyRegistry()
    reg.load_all()
    return reg


@pytest.fixture
async def async_engine() -> AsyncGenerator[AsyncEngine, None]:
    """Provide an isolated in-memory SQLite async engine for tests."""
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        echo=False,
        future=True,
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    await init_db(engine)
    yield engine
    await engine.dispose()


@pytest.fixture
async def db_session(async_engine: AsyncEngine) -> AsyncGenerator[AsyncSession, None]:
    """Provide an isolated async database session for unit tests."""
    session_factory = async_sessionmaker(
        bind=async_engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )
    async with session_factory() as session:
        yield session


@pytest.fixture(autouse=True)
async def auto_isolated_db(async_engine: AsyncEngine) -> AsyncGenerator[None, None]:
    """Ensure credence.db._engine points to the isolated in-memory test engine for all tests."""
    import credence.db

    old_engine = credence.db._engine
    credence.db._engine = async_engine
    yield
    credence.db._engine = old_engine
