"""CORS Configuration & Headers for Credence Server."""

from __future__ import annotations

import os
from typing import Any

from starlette.middleware.cors import CORSMiddleware


def resolve_cors_policy() -> tuple[list[str], bool]:
    """Resolve (allow_origins, allow_credentials) without ever combining '*' with credentials.

    - When `CREDENCE_CORS_ALLOW_ORIGINS` specifies explicit non-wildcard origins (comma-separated),
      enables credentials strictly for those origins.
    - Otherwise (default or if `*` is present), permits wildcard public read access with
      `allow_credentials=False`.
    """
    raw = os.getenv("CREDENCE_CORS_ALLOW_ORIGINS", "").strip()
    if raw:
        origins = [origin.strip() for origin in raw.split(",") if origin.strip()]
        if origins and "*" not in origins and all(origin.lower() != "null" for origin in origins):
            return origins, True
    return ["*"], False


def setup_cors(app: Any) -> None:
    """Configure spec-compliant cross-origin headers for zero-build web and API surfaces."""
    allow_origins, allow_credentials = resolve_cors_policy()
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allow_origins,
        allow_credentials=allow_credentials,
        allow_methods=["*"],
        allow_headers=["*"],
    )
