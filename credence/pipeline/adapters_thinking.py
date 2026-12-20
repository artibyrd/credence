"""Gemini Thinking Configuration Helpers (`thinkingLevel` vs. legacy `thinkingBudget`).

Companion module to `credence.pipeline.adapters` enforcing mutual exclusivity between
Gemini 3.8 / Gemini 4 qualitative `thinkingLevel` and legacy integer `thinkingBudget`.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from credence.pipeline.model_registry import (
    VALID_THINKING_LEVELS,
    compute_thinking_mode,
    get_model_spec,
    normalize_model_id,
)

_PROVIDER_SURFACES: Dict[str, frozenset[str]] = {
    "gemini": frozenset({"gemini-api"}),
    "antigravity": frozenset({"antigravity-harness"}),
    "vertex": frozenset({"vertex-model-garden"}),
    "anthropic": frozenset({"anthropic"}),
    "openai": frozenset({"openai"}),
    "ollama": frozenset({"ollama"}),
    "deepseek": frozenset({"openai"}),
    "openai_compatible": frozenset({"openai", "ollama", "vertex-model-garden"}),
}


def resolve_compatible_model_id(provider_key: str, model_id: Optional[str]) -> Optional[str]:
    """Return `model_id` only when servable by `provider_key`, else `None` (preserve vendor default)."""
    if not model_id or not model_id.strip():
        return None
    raw = model_id.strip()
    norm = normalize_model_id(raw)
    if norm.lower() == "offline-heuristic":
        return None

    spec = get_model_spec(norm)
    allowed = _PROVIDER_SURFACES.get(provider_key, frozenset())
    if spec is not None:
        if provider_key == "deepseek":
            compatible = spec.family.startswith("deepseek/")
        elif provider_key == "openai":
            compatible = "openai" in spec.supported_surfaces and not spec.family.startswith("deepseek/")
        elif provider_key == "openai_compatible":
            compatible = bool(spec.supported_surfaces & allowed) and not spec.family.startswith(
                ("google/", "anthropic/")
            )
        else:
            compatible = bool(spec.supported_surfaces & allowed)
        if not compatible:
            return None
        return norm if provider_key in ("gemini", "antigravity") else raw

    # Unregistered / custom model IDs: still block obvious proprietary cross-vendor leaks.
    lower = norm.lower()
    if lower.startswith("gemini-") and provider_key not in ("gemini", "antigravity", "vertex"):
        return None
    if lower.startswith("claude-") and provider_key not in ("anthropic", "antigravity", "vertex"):
        return None
    return norm if provider_key in ("gemini", "antigravity") else raw


_THINKING_LEVEL_TO_BUDGET: Dict[str, int] = {
    "minimal": 0,
    "low": 1024,
    "medium": 4096,
    "high": 8192,
}


def compute_thinking_level_from_budget(thinking_budget: int) -> str:
    """Deterministically map a legacy integer thinking budget to a Gemini qualitative thinkingLevel."""
    if thinking_budget < 0:
        raise ValueError(f"thinking_budget must be >= 0, got {thinking_budget}")
    if thinking_budget == 0:
        return "minimal"
    if thinking_budget <= 1024:
        return "low"
    if thinking_budget <= 4096:
        return "medium"
    return "high"


def compute_thinking_budget_from_level(thinking_level: str) -> int:
    """Deterministically map a qualitative thinkingLevel back to an integer thinkingBudget for budget-only models."""
    candidate = thinking_level.strip().lower()
    if candidate not in _THINKING_LEVEL_TO_BUDGET:
        allowed = ", ".join(sorted(VALID_THINKING_LEVELS))
        raise ValueError(f"Unsupported thinking_level '{thinking_level}'. Must be one of: {allowed}.")
    return _THINKING_LEVEL_TO_BUDGET[candidate]


def compute_thinking_config(
    model_name: str,
    thinking_budget: Optional[int] = None,
    thinking_level: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Compute a mutually exclusive Gemini `thinkingConfig` payload (`thinkingLevel` OR `thinkingBudget`).

    Consults `model_registry.py`'s `thinking_mode`:
    - `"level"` (Gemini 3.8, Gemini 4 & Helium): emits ONLY `{"thinkingLevel": ...}`, never `thinkingBudget`.
    - `"budget"` (Gemini 2.5 / 3.5 / 3.7): emits ONLY `{"thinkingBudget": N}`, never `thinkingLevel`
      (explicit `thinking_level` maps back to budget: minimal->omit, low->1024, medium->4096, high->8192).
    - `"none"`: returns `None`.
    """
    if thinking_budget is not None and thinking_budget < 0:
        raise ValueError(f"thinking_budget must be >= 0, got {thinking_budget}")

    normalized_level: Optional[str] = None
    if thinking_level is not None:
        candidate = thinking_level.strip().lower()
        if candidate not in VALID_THINKING_LEVELS:
            allowed = ", ".join(sorted(VALID_THINKING_LEVELS))
            raise ValueError(f"Unsupported thinking_level '{thinking_level}'. Must be one of: {allowed}.")
        normalized_level = candidate

    mode = compute_thinking_mode(model_name)
    if mode == "none":
        return None

    if mode == "level":
        if normalized_level is not None:
            return {"thinkingLevel": normalized_level}
        if thinking_budget is not None:
            return {"thinkingLevel": compute_thinking_level_from_budget(thinking_budget)}
        return {"thinkingLevel": "medium"}

    # mode == "budget" (budget-only models: Gemini 2.5 / 3.5 / 3.7, DeepSeek R1)
    if normalized_level is not None:
        mapped_budget = compute_thinking_budget_from_level(normalized_level)
        return {"thinkingBudget": mapped_budget} if mapped_budget > 0 else None
    if thinking_budget is not None and thinking_budget > 0:
        return {"thinkingBudget": int(thinking_budget)}
    return None


__all__ = [
    "compute_thinking_budget_from_level",
    "compute_thinking_config",
    "compute_thinking_level_from_budget",
    "resolve_compatible_model_id",
]
