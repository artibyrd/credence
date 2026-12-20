"""Live Model Catalog Drift Probes (Gemini REST API & Antigravity CLI `agy models`).

Companion module to `credence.pipeline.model_registry` providing optional live network/CLI
catalog discovery while keeping offline Tier 2 model governance strictly hermetic ($0.00).
"""

from __future__ import annotations

import asyncio
import re
import shutil
from typing import Any, Iterable, List, Mapping, Optional, Tuple

import httpx

GEMINI_MODELS_LIST_URL = "https://generativelanguage.googleapis.com/v1beta/models"

_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]")
_AGY_EFFORT_SUFFIX_RE = re.compile(r"-(?:minimal|low|medium|high|xhigh)$")
_AGY_MODEL_SLUG_RE = re.compile(r"^[a-z][a-z0-9]*(?:[./:-][a-z0-9]+)+$")


def strip_agy_effort_suffix(model_slug: str) -> str:
    """Strip trailing Antigravity effort variant suffixes (`-low`/`-medium`/`-high`/`-xhigh`)."""
    return _AGY_EFFORT_SUFFIX_RE.sub("", model_slug.strip().lower())


def parse_agy_models_output(raw_stdout: str) -> List[str]:
    """Parse `agy models` stdout into sorted, deduplicated base model IDs.

    Strips ANSI sequences and `\\r` spinner frames, extracts valid lowercase model slugs,
    and normalizes effort-suffixed variants (e.g. `gemini-4-neon-high` -> `gemini-4-neon`).
    """
    from credence.pipeline.model_registry import normalize_model_id

    cleaned = _ANSI_ESCAPE_RE.sub("", raw_stdout)
    discovered: set[str] = set()

    for raw_line in cleaned.splitlines():
        visible = raw_line.split("\r")[-1].strip()
        if not visible:
            continue
        parts = visible.split()
        slug_token = parts[0]
        if not _AGY_MODEL_SLUG_RE.match(slug_token):
            continue
        base_id = normalize_model_id(strip_agy_effort_suffix(slug_token))
        if base_id:
            discovered.add(base_id)

    return sorted(discovered)


async def fetch_live_gemini_models(api_key: str, timeout: float = 15.0) -> List[str]:
    """Query the live Gemini REST API models endpoint and return normalized generative Gemini model IDs."""
    if not api_key:
        raise ValueError("A Gemini API key is required for live model catalog checks.")

    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.get(GEMINI_MODELS_LIST_URL, headers={"x-goog-api-key": api_key})
        if resp.status_code != 200:
            raise RuntimeError(f"Gemini models API error ({resp.status_code}): {resp.text[:200]}")
        payload = resp.json()

    discovered: List[str] = []
    for entry in payload.get("models", []):
        model_id = str(entry.get("name", "")).removeprefix("models/").strip()
        if not model_id.startswith("gemini-"):
            continue
        methods = entry.get("supportedGenerationMethods")
        if methods is not None and "generateContent" not in methods:
            continue
        discovered.append(model_id)
    return sorted(set(discovered))


async def fetch_live_agy_models(
    agy_bin: Optional[str] = None,
    timeout: float = 15.0,
) -> List[str]:
    """Query the local Antigravity CLI (`agy models`) and return normalized base model IDs."""
    binary = agy_bin or shutil.which("agy")
    if not binary:
        raise FileNotFoundError("Antigravity CLI ('agy') not found on PATH.")

    proc = await asyncio.create_subprocess_exec(
        binary,
        "models",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout_bytes, stderr_bytes = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError as exc:
        proc.kill()
        await proc.communicate()
        raise RuntimeError(f"agy models timed out after {timeout:.1f}s.") from exc

    stdout_text = stdout_bytes.decode("utf-8", errors="replace")
    stderr_text = stderr_bytes.decode("utf-8", errors="replace")

    if proc.returncode != 0:
        combined = [line.strip() for line in (stderr_text + "\n" + stdout_text).splitlines() if line.strip()]
        diagnostic = next((line for line in reversed(combined) if "Failed to start" in line or "read-only" in line), "")
        if not diagnostic:
            diagnostic = combined[-1] if combined else "non-zero exit with empty output"
        raise RuntimeError(f"agy models failed (rc={proc.returncode}): {diagnostic[:240]}")

    return parse_agy_models_output(stdout_text)


def compute_live_catalog_drift(
    live_models: Iterable[str],
    profiles: Optional[Mapping[Any, Any]] = None,
) -> Tuple[List[str], List[str]]:
    """Compute newly released and missing active Gemini models relative to the live API catalog."""
    from credence.config import COST_PROFILES, CostProfile
    from credence.pipeline.model_registry import MODEL_REGISTRY, get_model_spec, normalize_model_id

    live_set = {normalize_model_id(m) for m in live_models}
    new_models = sorted(m for m in live_set if m not in MODEL_REGISTRY)

    active_profiles = COST_PROFILES if profiles is None else profiles
    active_gemini_ids = set()
    for prof_key, cfg in active_profiles.items():
        if prof_key == CostProfile.OFFLINE:
            continue
        for role_attr in ("primary_model", "escalation_model", "triage_model"):
            spec = get_model_spec(getattr(cfg, role_attr))
            if spec and "gemini-api" in spec.supported_surfaces:
                active_gemini_ids.add(spec.model_id)

    missing_models = sorted(m for m in active_gemini_ids if m not in live_set)
    return new_models, missing_models


def compute_agy_catalog_drift(
    live_agy_models: Iterable[str],
    profiles: Optional[Mapping[Any, Any]] = None,
    default_models: Optional[Mapping[str, str]] = None,
) -> Tuple[List[str], List[str]]:
    """Compute newly available and missing active profile/default models relative to live `agy models`."""
    from credence.config import COST_PROFILES, CostProfile
    from credence.pipeline.model_registry import MODEL_REGISTRY, _discover_default_models, normalize_model_id

    live_set = {normalize_model_id(strip_agy_effort_suffix(m)) for m in live_agy_models if m and m.strip()}
    new_models = sorted(m for m in live_set if m not in MODEL_REGISTRY)

    active_profiles = COST_PROFILES if profiles is None else profiles
    active_defaults = _discover_default_models() if default_models is None else default_models

    required_models: set[str] = set()
    for prof_key, cfg in active_profiles.items():
        prof_name = prof_key.value if hasattr(prof_key, "value") else str(prof_key)
        if prof_key == CostProfile.OFFLINE or prof_name == "offline":
            continue
        for role_attr in ("primary_model", "escalation_model", "triage_model"):
            norm = normalize_model_id(getattr(cfg, role_attr))
            if norm != "offline-heuristic":
                required_models.add(norm)

    for raw_default in active_defaults.values():
        norm = normalize_model_id(raw_default)
        if norm != "offline-heuristic":
            required_models.add(norm)

    missing_models = sorted(m for m in required_models if m not in live_set)
    return new_models, missing_models


__all__ = [
    "GEMINI_MODELS_LIST_URL",
    "compute_agy_catalog_drift",
    "compute_live_catalog_drift",
    "fetch_live_agy_models",
    "fetch_live_gemini_models",
    "parse_agy_models_output",
    "strip_agy_effort_suffix",
]
