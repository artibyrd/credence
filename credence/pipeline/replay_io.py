"""Baseline Loading, Synthetic Filtering, and Snapshot Ingestion for Longitudinal Replay.

Domain-agnostic IO layer for `credence.pipeline.replay`:
- Loads historical baselines from `reports.json`, local SQLite `.db`, and `--urls-file`.
- Enforces strict default synthetic-domain and dummy-hash filtering (`is_synthetic_record`).
- Resolves archived HTML DOM snapshots from `data/snapshots/` (`resolve_archived_snapshot`).
- Performs SSRF-safe live re-fetch with explicit `HTTP_404` and `BOT_WALL` tagging (`fetch_live_snapshot`).
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple
from urllib.parse import urlparse

from credence.config import settings
from credence.ingestion.extractor import extract_clean_content
from credence.ingestion.hasher import compute_content_sha256, compute_simhash
from credence.ingestion.security import MAX_INGESTION_PAYLOAD_BYTES, create_safe_async_client, validate_safe_url
from credence.ingestion.snapshot import DualCaptureResult, capture_webpage_fastpath
from credence.pipeline.replay_report import BaselineRecord

SYNTHETIC_DOMAINS: frozenset[str] = frozenset(
    {
        "civic-tribune.org",
        "example.com",
        "example.net",
        "example.org",
        "local-herald.com",
        "localhost",
    }
)
SYNTHETIC_TLDS: Tuple[str, ...] = (".fake", ".invalid", ".localhost", ".test")

VALID_SHA256_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_REPEATED_HEX_DUMMY_RE = re.compile(r"^sha256:(?:([0-9a-f])\1{3}){4,}")
_SEQUENTIAL_HEX_MARKERS: Tuple[str, ...] = (
    "0123456789abcdef0123456789abcdef",
    "0a1b2c3d4e5f60718293",
)

_BOT_WALL_MARKERS: Tuple[str, ...] = (
    "just a moment...",
    "attention required! | cloudflare",
    "enable javascript and cookies to continue",
    "checking if the site connection is secure",
    "please verify you are a human",
    "access to this page has been denied",
    "pardon our interruption",
)


def _normalize_domain(host_or_url: str) -> str:
    raw = (host_or_url or "").strip().lower()
    if "://" in raw:
        parsed = urlparse(raw)
        host = (parsed.hostname or "").lower()
    else:
        host = raw.split("/")[0].split(":")[0].lower()
    return host


def _domain_matches(record_domain: str, filter_domains: Sequence[str]) -> bool:
    if not filter_domains:
        return True
    rec = _normalize_domain(record_domain)
    rec_bare = rec.removeprefix("www.")
    for flt in filter_domains:
        norm = _normalize_domain(flt)
        if not norm:
            continue
        if rec == norm or rec_bare == norm.removeprefix("www."):
            return True
    return False


def is_synthetic_record(record: BaselineRecord) -> bool:
    """Return True when a baseline record is a synthetic fixture, fake domain, or dummy hash."""
    url = (record.url or "").strip()
    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        return True

    host = (parsed.hostname or record.domain or "").strip().lower()
    if not host:
        return True
    if any(host.endswith(tld) for tld in SYNTHETIC_TLDS):
        return True
    bare = host.removeprefix("www.")
    if bare in SYNTHETIC_DOMAINS or any(bare.endswith(f".{sd}") for sd in SYNTHETIC_DOMAINS):
        return True

    sha = (record.content_sha256 or "").strip().lower()
    if sha:
        if not VALID_SHA256_RE.match(sha):
            return True
        if _REPEATED_HEX_DUMMY_RE.match(sha):
            return True
        hex_part = sha.removeprefix("sha256:")
        if any(marker in hex_part for marker in _SEQUENTIAL_HEX_MARKERS):
            return True

    return False


def _load_records_from_json(path: Path) -> List[BaselineRecord]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    raw_items = payload.get("reports", []) if isinstance(payload, dict) else payload
    if not isinstance(raw_items, list):
        raise ValueError(f"Baseline JSON '{path}' must contain a list or a 'reports' list.")

    records: List[BaselineRecord] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or item.get("id") or "").strip()
        if not url:
            continue
        domain = _normalize_domain(str(item.get("domain") or url))
        violations = item.get("violations") or []
        rule_ids = sorted(
            {str(v.get("rule_id")).strip() for v in violations if isinstance(v, dict) and v.get("rule_id")}
        )
        raw_score = item.get("suspicion_score")
        records.append(
            BaselineRecord(
                url=url,
                domain=domain,
                title=str(item.get("title") or ""),
                byline=str(item.get("byline") or ""),
                content_sha256=str(item.get("content_sha256") or ""),
                suspicion_score=float(raw_score) if raw_score is not None else None,
                suspicion_density=float(item.get("suspicion_density") or 0.0),
                classification=str(item["classification"]) if item.get("classification") else None,
                is_satire=bool(item.get("is_satire", False)),
                evaluation_model=str(item["evaluation_model"]) if item.get("evaluation_model") else None,
                evaluation_method=str(item["evaluation_method"]) if item.get("evaluation_method") else None,
                rule_ids=rule_ids,
                article_text=str(item.get("article_text") or ""),
            )
        )
    return records


def _load_records_from_sqlite(path: Path) -> List[BaselineRecord]:
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    try:
        cur = conn.cursor()
        rows = cur.execute(
            """
            SELECT s.url, s.title, s.byline, s.content_sha256,
                   a.id AS audit_id, a.suspicion_score, a.suspicion_density,
                   a.classification, a.is_satire, a.evaluation_model, a.evaluation_method
            FROM snapshot s
            LEFT JOIN audit a ON a.id = (
                SELECT a2.id FROM audit a2 WHERE a2.snapshot_id = s.id
                ORDER BY a2.audited_at DESC, a2.id DESC LIMIT 1
            )
            ORDER BY s.captured_at DESC, s.id DESC
            """
        ).fetchall()

        records: List[BaselineRecord] = []
        for row in rows:
            audit_id = row["audit_id"]
            rule_ids: List[str] = []
            if audit_id is not None:
                v_rows = cur.execute(
                    "SELECT DISTINCT rule_id FROM violation WHERE audit_id = ?", (audit_id,)
                ).fetchall()
                rule_ids = sorted(str(v["rule_id"]) for v in v_rows if v["rule_id"])
            url = str(row["url"] or "").strip()
            if not url:
                continue
            records.append(
                BaselineRecord(
                    url=url,
                    domain=_normalize_domain(url),
                    title=str(row["title"] or ""),
                    byline=str(row["byline"] or ""),
                    content_sha256=str(row["content_sha256"] or ""),
                    suspicion_score=float(row["suspicion_score"]) if row["suspicion_score"] is not None else None,
                    suspicion_density=float(row["suspicion_density"] or 0.0),
                    classification=str(row["classification"]) if row["classification"] else None,
                    is_satire=bool(row["is_satire"]) if row["is_satire"] is not None else False,
                    evaluation_model=str(row["evaluation_model"]) if row["evaluation_model"] else None,
                    evaluation_method=str(row["evaluation_method"]) if row["evaluation_method"] else None,
                    rule_ids=rule_ids,
                )
            )
        return records
    finally:
        conn.close()


def load_baseline_records(
    *,
    baseline_path: Optional[Path] = None,
    urls_file: Optional[Path] = None,
    domains: Optional[Sequence[str]] = None,
    include_synthetic: bool = False,
    limit: Optional[int] = None,
) -> Tuple[List[BaselineRecord], int, int]:
    """Load and filter baseline records from JSON/SQLite and/or a targeted URLs file."""
    raw_records: List[BaselineRecord] = []
    if baseline_path is not None and baseline_path.exists():
        if baseline_path.suffix.lower() in (".db", ".sqlite", ".sqlite3"):
            raw_records = _load_records_from_sqlite(baseline_path)
        else:
            raw_records = _load_records_from_json(baseline_path)
    elif baseline_path is not None and urls_file is None:
        raise FileNotFoundError(f"Baseline file not found: {baseline_path}")

    if urls_file is not None:
        if not urls_file.exists():
            raise FileNotFoundError(f"URLs file not found: {urls_file}")
        by_url = {r.url.rstrip("/"): r for r in raw_records}
        target_records: List[BaselineRecord] = []
        for line in urls_file.read_text(encoding="utf-8").splitlines():
            url = line.strip()
            if not url or url.startswith("#"):
                continue
            existing = by_url.get(url.rstrip("/"))
            if existing is not None:
                target_records.append(existing)
            else:
                target_records.append(BaselineRecord(url=url, domain=_normalize_domain(url)))
        raw_records = target_records

    total_loaded = len(raw_records)
    filtered_synthetic = 0
    selected: List[BaselineRecord] = []
    for rec in raw_records:
        if not include_synthetic and is_synthetic_record(rec):
            filtered_synthetic += 1
            continue
        if domains and not _domain_matches(rec.domain, domains):
            continue
        selected.append(rec)

    if limit is not None and limit >= 0:
        selected = selected[:limit]

    return selected, total_loaded, filtered_synthetic


_CANONICAL_LINK_RE = re.compile(
    r'<link[^>]+rel=["\']canonical["\'][^>]+href=["\']([^"\']+)["\']|'
    r'<link[^>]+href=["\']([^"\']+)["\'][^>]+rel=["\']canonical["\']|'
    r'<meta[^>]+property=["\']og:url["\'][^>]+content=["\']([^"\']+)["\']|'
    r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:url["\']',
    re.IGNORECASE,
)


def _normalize_url_key(url: str) -> str:
    return (url or "").strip().lower().rstrip("/")


def build_snapshot_index(snapshot_dir: Optional[Path] = None) -> Dict[str, Path]:
    """Index archived HTML files by full hex SHA-256, >=8-char prefix, and canonical/og:url."""
    root = snapshot_dir or settings.SNAPSHOT_DIR
    index: Dict[str, Path] = {}
    if not root.exists():
        return index

    for html_file in sorted(root.rglob("*.html")):
        stem = html_file.stem.strip().lower()
        clean = stem.removeprefix("sha256:")
        if clean:
            index[clean] = html_file
            index[f"sha256:{clean}"] = html_file
        try:
            head = html_file.read_text(encoding="utf-8", errors="replace")[:32768]
            m = _CANONICAL_LINK_RE.search(head)
            if m:
                canon_url = next((g for g in m.groups() if g), "")
                url_key = _normalize_url_key(canon_url)
                if url_key and f"url:{url_key}" not in index:
                    index[f"url:{url_key}"] = html_file
        except OSError:
            continue
    return index


def find_archived_snapshot_path(
    record: BaselineRecord,
    *,
    snapshot_index: Optional[Dict[str, Path]] = None,
    snapshot_dir: Optional[Path] = None,
) -> Optional[Path]:
    """Locate the archived HTML file path for a baseline record by SHA-256 or canonical URL."""
    idx = snapshot_index if snapshot_index is not None else build_snapshot_index(snapshot_dir)
    sha = (record.content_sha256 or "").strip().lower()
    match_path: Optional[Path] = None

    if sha:
        hex_sha = sha.removeprefix("sha256:")
        match_path = idx.get(hex_sha) or idx.get(sha)
        if match_path is None:
            for key, candidate in idx.items():
                if key.startswith("url:"):
                    continue
                key_hex = key.removeprefix("sha256:")
                if len(key_hex) >= 8 and hex_sha.startswith(key_hex):
                    match_path = candidate
                    break

    if match_path is None and record.url:
        match_path = idx.get(f"url:{_normalize_url_key(record.url)}")

    if match_path is None or not match_path.exists():
        return None
    return match_path


def resolve_archived_snapshot(
    record: BaselineRecord,
    *,
    snapshot_index: Optional[Dict[str, Path]] = None,
    snapshot_dir: Optional[Path] = None,
) -> Optional[DualCaptureResult]:
    """Load an archived HTML DOM snapshot matching a baseline record's content_sha256."""
    match_path = find_archived_snapshot_path(record, snapshot_index=snapshot_index, snapshot_dir=snapshot_dir)
    if match_path is None:
        return None

    raw_html = match_path.read_text(encoding="utf-8", errors="replace")
    extracted = extract_clean_content(raw_html, url=record.url)
    if not extracted.title and record.title:
        extracted.title = record.title
    if not extracted.byline and record.byline:
        extracted.byline = record.byline

    content_hash = compute_content_sha256(extracted.clean_text)
    simhash_hex = compute_simhash(extracted.clean_text)
    return DualCaptureResult(
        url=record.url,
        content_sha256=content_hash,
        simhash_64=simhash_hex,
        raw_html=raw_html,
        extracted=extracted,
        dom_file_path=str(match_path),
    )


async def fetch_live_snapshot(url: str) -> Tuple[Optional[DualCaptureResult], str, Optional[str]]:
    """Fetch a live webpage via SSRF-safe HTTP client with explicit HTTP_404/BOT_WALL tagging."""
    try:
        clean_url = validate_safe_url(url, allow_local=False)
    except Exception as exc:
        return None, "ERROR", f"Unsafe or invalid URL: {exc}"

    try:
        async with create_safe_async_client(
            timeout=15.0,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36 (Credence/2.27)"
                ),
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            },
        ) as client:
            async with client.stream("GET", clean_url) as resp:
                status = resp.status_code
                if status in (404, 410):
                    return None, "HTTP_404", f"HTTP {status}"
                if status in (401, 403, 429):
                    return None, "BOT_WALL", f"HTTP {status}"
                if status >= 400:
                    return None, "ERROR", f"HTTP {status}"

                chunks: List[bytes] = []
                total_bytes = 0
                async for chunk in resp.aiter_bytes():
                    total_bytes += len(chunk)
                    if total_bytes > MAX_INGESTION_PAYLOAD_BYTES:
                        return None, "ERROR", f"Payload exceeded {MAX_INGESTION_PAYLOAD_BYTES} bytes"
                    chunks.append(chunk)
                raw_html = b"".join(chunks).decode(resp.encoding or "utf-8", errors="replace")
    except Exception as exc:
        return None, "ERROR", str(exc)

    lower_html = raw_html.lower()
    extracted = extract_clean_content(raw_html, url=clean_url)
    word_count = len(extracted.clean_text.split())

    if word_count < 80 and any(marker in lower_html for marker in _BOT_WALL_MARKERS):
        return None, "BOT_WALL", "Bot challenge or anti-scraping wall detected"

    if word_count >= 50:
        return (
            DualCaptureResult(
                url=clean_url,
                content_sha256=compute_content_sha256(extracted.clean_text),
                simhash_64=compute_simhash(extracted.clean_text),
                raw_html=raw_html,
                extracted=extracted,
            ),
            "OK",
            None,
        )

    try:
        snap = await capture_webpage_fastpath(clean_url, save_artifacts=False, force_playwright=True)
        if len(snap.extracted.clean_text.split()) < 30 and any(
            marker in snap.raw_html.lower() for marker in _BOT_WALL_MARKERS
        ):
            return None, "BOT_WALL", "Bot challenge persisted after browser render"
        return snap, "OK", None
    except Exception as exc:
        if word_count > 0:
            return (
                DualCaptureResult(
                    url=clean_url,
                    content_sha256=compute_content_sha256(extracted.clean_text),
                    simhash_64=compute_simhash(extracted.clean_text),
                    raw_html=raw_html,
                    extracted=extracted,
                ),
                "OK",
                None,
            )
        return None, "ERROR", f"Live capture failed: {exc}"


__all__ = [
    "SYNTHETIC_DOMAINS",
    "SYNTHETIC_TLDS",
    "VALID_SHA256_RE",
    "build_snapshot_index",
    "fetch_live_snapshot",
    "find_archived_snapshot_path",
    "is_synthetic_record",
    "load_baseline_records",
    "resolve_archived_snapshot",
]
