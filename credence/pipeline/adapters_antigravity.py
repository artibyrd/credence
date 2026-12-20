"""Local Antigravity CLI (`agy`) LLM Provider for Credence.

Routes `"antigravity-harness"` models (Gemini 3.8 Flash, Gemini 4 Hydrogen/Argon/Neon/Carbon,
Claude Sonnet/Opus 5.5, GPT-OSS 120B) directly through the local `agy --print --output-format json`
harness at $0.00 out-of-pocket external API billing.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
from typing import Optional

from credence.pipeline.adapters_base import BaseLLMProvider, LLMResponse
from credence.pipeline.model_registry import normalize_model_id

_LEVEL_SUFFIX_MAP = {
    "minimal": "low",
    "low": "low",
    "medium": "medium",
    "high": "high",
}

_DEFAULT_AGY_LEVEL = {
    "claude-opus-5-5": "high",
    "claude-sonnet-5-5": "medium",
    "gemini-3.8-flash": "medium",
    "gemini-4-argon": "medium",
    "gemini-4-carbon": "high",
    "gemini-4-hydrogen": "low",
    "gemini-4-neon": "medium",
    "gemini-helium": "high",
    "gpt-oss-120b": "medium",
}


def resolve_antigravity_cli_model(model_name: str, thinking_level: Optional[str] = None) -> str:
    """Map a canonical Credence model ID and thinking_level to an `agy --model` identifier."""
    clean = normalize_model_id(model_name).lower()
    if any(clean.endswith(sfx) for sfx in ("-low", "-medium", "-high", "-xhigh")):
        return clean
    if clean == "gpt-oss-120b":
        return "gpt-oss-120b-medium"
    if thinking_level:
        mapped = _LEVEL_SUFFIX_MAP.get(thinking_level.strip().lower(), "medium")
    else:
        mapped = _DEFAULT_AGY_LEVEL.get(clean, "medium")
    return f"{clean}-{mapped}"


class AntigravityCLIProvider(BaseLLMProvider):
    """Local Antigravity CLI (`agy`) provider executing models via local harness agents ($0.00 API cost)."""

    def __init__(
        self,
        model_name: str = "gemini-4-hydrogen",
        *,
        agy_bin: Optional[str] = None,
        timeout_sec: float = 180.0,
    ) -> None:
        self.model_name = model_name
        self.agy_bin = agy_bin or shutil.which("agy") or ""
        self.timeout_sec = timeout_sec

    def has_credentials(self) -> bool:
        return bool(self.agy_bin)

    async def generate(
        self,
        prompt: str,
        system_instruction: Optional[str] = None,
        thinking_budget: Optional[int] = None,
        temperature: float = 0.1,
        thinking_level: Optional[str] = None,
    ) -> LLMResponse:
        if not self.agy_bin:
            raise ValueError("Antigravity CLI ('agy') was not found on PATH.")

        agy_model = resolve_antigravity_cli_model(self.model_name, thinking_level=thinking_level)
        full_prompt = f"{system_instruction}\n\n{prompt}" if system_instruction else prompt

        proc = await asyncio.create_subprocess_exec(
            self.agy_bin,
            "--model",
            agy_model,
            "--output-format",
            "json",
            "--disable-slash-commands",
            f"--print={full_prompt}",
            cwd=tempfile.gettempdir(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=self.timeout_sec)
        except asyncio.TimeoutError as exc:
            proc.kill()
            await proc.communicate()
            raise RuntimeError(f"Antigravity CLI timed out after {self.timeout_sec}s for '{agy_model}'.") from exc

        if proc.returncode != 0:
            err_msg = stderr.decode("utf-8", errors="replace").strip()[:240]
            raise RuntimeError(f"Antigravity CLI error (rc={proc.returncode}) for '{agy_model}': {err_msg}")

        raw_out = stdout.decode("utf-8", errors="replace").strip()
        # Parse final JSON object line in case any diagnostic prefix precedes stdout
        json_line = raw_out.splitlines()[-1] if raw_out else "{}"
        payload = json.loads(json_line)
        if payload.get("status") not in (None, "SUCCESS"):
            raise RuntimeError(f"Antigravity CLI non-success status for '{agy_model}': {payload.get('status')}")

        text = str(payload.get("response", ""))
        usage = payload.get("usage") or {}
        in_tok = int(usage.get("input_tokens", len(full_prompt) // 4))
        out_tok = int(usage.get("output_tokens", len(text) // 4))
        think_tok = int(usage.get("thinking_tokens", 0))
        duration = payload.get("duration_seconds")

        return LLMResponse(
            text=text,
            prompt_tokens=in_tok,
            completion_tokens=out_tok,
            thinking_tokens=think_tok,
            provider_name="antigravity",
            model_name=self.model_name,
            duration_seconds=float(duration) if duration is not None else None,
        )


__all__ = [
    "AntigravityCLIProvider",
    "resolve_antigravity_cli_model",
]
