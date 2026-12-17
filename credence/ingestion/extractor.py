"""HTML parsing and clean text/markdown extraction using Trafilatura.

Extracts:
- Clean prose and structured markdown.
- Metadata: title, author/byline, publication date, site name.
- Satire and parody cues from meta tags, Schema.org types, and masthead keywords.
- Outbound hyperlinks for citation verification.
"""

from __future__ import annotations

import html as html_lib
import ipaddress
import json
import re
from typing import List, Optional
from urllib.parse import urlparse

import trafilatura
from pydantic import BaseModel, Field
from trafilatura.settings import use_config

_MULTI_PART_PUBLIC_SUFFIXES: frozenset[str] = frozenset(
    {
        "co.jp",
        "co.nz",
        "co.uk",
        "co.za",
        "com.au",
        "com.br",
        "com.cn",
        "com.mx",
        "com.sg",
        "edu.au",
        "gov.au",
        "gov.uk",
        "net.au",
        "org.au",
        "org.uk",
    }
)

# Configure Trafilatura for rigorous extraction
_traf_config = use_config()
_traf_config.set("DEFAULT", "EXTRACTION_TIMEOUT", "10")


class ExtractedContent(BaseModel):
    """Structured extraction result from HTML markup."""

    url: str = Field(default="", description="Source URL")
    title: Optional[str] = Field(default=None, description="Extracted article/page title")
    byline: Optional[str] = Field(default=None, description="Author or organization byline")
    site_name: Optional[str] = Field(default=None, description="Publisher or domain title")
    date: Optional[str] = Field(default=None, description="Publication timestamp string")
    clean_text: str = Field(default="", description="Cleaned, unformatted plain text")
    clean_markdown: str = Field(default="", description="Structured markdown representation")
    word_count: int = Field(default=0, description="Total word count in clean text")
    char_count: int = Field(default=0, description="Total character count in clean text")
    is_satire_cue: bool = Field(default=False, description="Detected explicit satire or humor metadata/badges")
    satire_cue_reasons: List[str] = Field(default_factory=list, description="Specific satire indicators detected")
    outbound_links: List[str] = Field(default_factory=list, description="External URLs cited in the content")
    is_editorial_update: bool = Field(
        default=False, description="Detected explicit correction or editorial update notice"
    )
    editorial_notices: List[str] = Field(default_factory=list, description="Extracted correction or retraction notices")
    is_dom_camouflage: bool = Field(
        default=False, description="Detected adversarial text hidden inside ignored elements"
    )
    camouflage_reasons: List[str] = Field(default_factory=list, description="Reasons for DOM camouflage detection")
    has_accountability_links: bool = Field(
        default=False,
        description="True when full HTML DOM exposes publisher contact, ethics, about, or corrections channels",
    )
    accountability_links: List[str] = Field(
        default_factory=list,
        description="Sample DOM accountability/corrections/contact links detected prior to body-only extraction",
    )


# Regex patterns for detecting explicit satire cues in HTML, mastheads, or metadata
_SATIRE_META_PATTERNS = [
    re.compile(r'itemtype=["\']https?://schema\.org/(SatiricalArticle|Humor)["\']', re.IGNORECASE),
    re.compile(r'["\'](@type|genre)["\']\s*:\s*["\'](SatiricalArticle|Humor|Satire|Parody)["\']', re.IGNORECASE),
    re.compile(
        r"<meta\s+[^>]*\b(satire|parody|satirical|humor\s+site|fake\s+news)\b[^>]*>",
        re.IGNORECASE,
    ),
    re.compile(
        r"<title>[^<]*\b(satire|parody|satirical|fake\s+news\s+you\s+can\s+trust)\b[^<]*</title>",
        re.IGNORECASE,
    ),
    re.compile(
        r'class=["\'][^"\']*\b(satire-tag|badge-satire|humor-category|satire-indicator)\b[^"\']*["\']',
        re.IGNORECASE,
    ),
    re.compile(r'href=["\'][^"\']*/(satire|humor|parody|comedy)/?["\']', re.IGNORECASE),
    re.compile(
        r"<footer>.*?\b(satirical|parody|fictitious|satire)\b.*?</footer>",
        re.IGNORECASE | re.DOTALL,
    ),
    re.compile(
        r"<(div|section|p)[^>]*\b(disclaimer|about-us|site-description)\b[^>]*>.*?\b(satire|satirical|parody|fictitious|humor\s+publication)\b.*?</\1>",
        re.IGNORECASE | re.DOTALL,
    ),
]

_EDITORIAL_NOTICE_PATTERNS = [
    re.compile(
        r"<(div|section|aside|p)[^>]*\b(correction|update-notice|retraction|editor-note|clarification)\b[^>]*>(.*?)</\1>",
        re.IGNORECASE | re.DOTALL,
    ),
    re.compile(
        r"<(div|section|p)[^>]*>.*?\b(Correction:\s|Editor's Note:\s|Updated:\sAn earlier version|Clarification:\s).*?</\1>",
        re.IGNORECASE | re.DOTALL,
    ),
]


def strip_ignored_elements(html: str) -> tuple[str, bool, List[str]]:
    """Sanitize HTML by stripping score badges and ignored elements to prevent rescore loops.

    Enforces SEC-1.1 Camouflage Guard:
    - Strips <credence-badge> Web Components and .credence-badge classes.
    - Strips elements marked with data-credence-ignore='true' or data-credence-widget='true'.
    - If non-badge [data-credence-ignore] elements contain >150 chars of visible text, flags SEC-1.1 camouflage.
    """
    if not html:
        return "", False, []

    is_camouflage = False
    camouflage_reasons: List[str] = []

    # 1. Strip explicit <credence-badge> custom elements (self-closing or container)
    cleaned = re.sub(r"<credence-badge\b[^>]*>.*?</credence-badge>", " ", html, flags=re.IGNORECASE | re.DOTALL)
    cleaned = re.sub(r"<credence-badge\b[^>]*/>", " ", cleaned, flags=re.IGNORECASE)

    # 2. Check and strip elements with data-credence-ignore="true" or data-credence-widget="true"
    ignore_pattern = re.compile(
        r"<([a-zA-Z0-9_-]+)\s+[^>]*\b(data-credence-ignore|data-credence-widget)=[\"']true[\"'][^>]*>(.*?)</\1>",
        re.IGNORECASE | re.DOTALL,
    )

    def _sanitize_and_check(match: re.Match) -> str:
        nonlocal is_camouflage
        tag = match.group(1).lower()
        content = match.group(3)
        # Strip child HTML tags to inspect inner plain text length
        inner_text = re.sub(r"<[^>]+>", " ", content).strip()
        # If tag is not a standard badge class and contains substantial text, flag camouflage
        if tag not in ("credence-badge", "span") and len(inner_text) > 150:
            is_camouflage = True
            preview = inner_text[:80].replace("\n", " ")
            camouflage_reasons.append(
                f"SEC-1.1: Intentional DOM Camouflage detected in <{tag} data-credence-ignore> ({len(inner_text)} chars): '{preview}...'"
            )
        return " "

    cleaned = ignore_pattern.sub(_sanitize_and_check, cleaned)

    # 3. Strip .credence-badge and .credence-badge-container elements
    cleaned = re.sub(
        r"<([a-zA-Z0-9_-]+)\s+[^>]*\bclass=[\"'][^\"']*\b(credence-badge|credence-badge-container)\b[^\"']*[\"'][^>]*>(.*?)</\1>",
        " ",
        cleaned,
        flags=re.IGNORECASE | re.DOTALL,
    )

    return cleaned, is_camouflage, camouflage_reasons


def extract_editorial_notices(html: str) -> List[str]:
    """Extract explicit correction, update, or retraction notices from HTML markup."""
    if not html:
        return []

    raw_candidates: List[str] = []
    for pattern in _EDITORIAL_NOTICE_PATTERNS:
        for match in pattern.finditer(html):
            raw_text = re.sub(r"<[^>]+>", " ", match.group(0)).strip()
            clean_notice = re.sub(r"\s+", " ", raw_text)
            if clean_notice and len(clean_notice) > 10:
                raw_candidates.append(clean_notice[:500])

    if not raw_candidates and any(k in html for k in ["Correction:", "Editor's Note:", "Clarification:"]):
        for line in html.splitlines():
            s_line = re.sub(r"<[^>]+>", " ", line).strip()
            s_line = re.sub(r"\s+", " ", s_line)
            if any(k in s_line for k in ["Correction:", "Editor's Note:", "Clarification:"]) and len(s_line) > 10:
                raw_candidates.append(s_line[:500])

    # Deduplicate and prefer inner, more specific notices
    notices: List[str] = []
    for cand in sorted(raw_candidates, key=len):
        if not any(existing in cand for existing in notices):
            notices.append(cand)

    return notices


def detect_satire_cues(html: str) -> tuple[bool, List[str]]:
    """Scan raw HTML markup for explicit satire/parody declarations and metadata."""
    if not html:
        return False, []

    reasons: List[str] = []
    for pattern in _SATIRE_META_PATTERNS:
        match = pattern.search(html)
        if match:
            matched_str = match.group(0)[:100].replace("\n", " ").strip()
            reasons.append(f"Found satire marker: {matched_str}")

    return len(reasons) > 0, reasons


_ACCOUNTABILITY_LINK_RE = re.compile(
    r'<a\b[^>]*href=["\']([^"\']*(?:correction|ethics|editorial|standards|retraction|contact|about|feedback|mailto:)[^"\']*)["\']',
    re.IGNORECASE,
)

_META_AUTHOR_PATTERNS = (
    re.compile(
        r'<meta\b[^>]*\b(?:name|property)=["\'](?:author|article:author|parsely-author|sailthru\.author)["\'][^>]*\bcontent=["\']([^"\']+)["\']',
        re.IGNORECASE,
    ),
    re.compile(
        r'<meta\b[^>]*\bcontent=["\']([^"\']+)["\'][^>]*\b(?:name|property)=["\'](?:author|article:author|parsely-author|sailthru\.author)["\']',
        re.IGNORECASE,
    ),
)

_JSON_LD_RE = re.compile(
    r'<script\b[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
    re.IGNORECASE | re.DOTALL,
)

_REL_AUTHOR_RE = re.compile(
    r'<a\b[^>]*\brel=["\'][^"\']*\bauthor\b[^"\']*["\'][^>]*>(.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)

_BYLINE_ELEMENT_RE = re.compile(
    r'<([a-z0-9]+)\b[^>]*(?:class=["\'][^"\']*\b(?:byline|author-name|article-author)\b[^"\']*["\']|itemprop=["\']author["\'])[^>]*>(.*?)</\1>',
    re.IGNORECASE | re.DOTALL,
)

_DATE_ONLY_RE = re.compile(
    r"^(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+\d{1,2},?\s+\d{4}|\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{2,4})$",
    re.IGNORECASE,
)


def _clean_byline_candidate(raw: str) -> Optional[str]:
    text = html_lib.unescape(re.sub(r"<[^>]+>", " ", raw or ""))
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"^(?:by|written by|reported by)\s*[:\-]?\s*", "", text, flags=re.IGNORECASE).strip()
    if not text or len(text) < 3 or len(text) > 100:
        return None
    if text.startswith("@") or "http://" in text or "https://" in text:
        return None
    if _DATE_ONLY_RE.match(text):
        return None
    if not any(ch.isalpha() for ch in text):
        return None
    return text


def _extract_json_ld_author(obj: object) -> Optional[str]:
    if isinstance(obj, list):
        for item in obj:
            found = _extract_json_ld_author(item)
            if found:
                return found
        return None
    if not isinstance(obj, dict):
        return None
    author = obj.get("author")
    if isinstance(author, str):
        return _clean_byline_candidate(author)
    if isinstance(author, dict):
        name = author.get("name")
        if isinstance(name, str):
            return _clean_byline_candidate(name)
    if isinstance(author, list):
        names: List[str] = []
        for entry in author:
            if isinstance(entry, str):
                cleaned = _clean_byline_candidate(entry)
                if cleaned:
                    names.append(cleaned)
            elif isinstance(entry, dict) and isinstance(entry.get("name"), str):
                cleaned = _clean_byline_candidate(entry["name"])
                if cleaned:
                    names.append(cleaned)
        if names:
            return ", ".join(dict.fromkeys(names))
    graph = obj.get("@graph")
    if isinstance(graph, list):
        return _extract_json_ld_author(graph)
    return None


def extract_fallback_byline(html: str) -> Optional[str]:
    """Extract author byline from standard meta, JSON-LD, rel=author, or byline DOM elements."""
    if not html:
        return None

    for pat in _META_AUTHOR_PATTERNS:
        m = pat.search(html)
        if m:
            cleaned = _clean_byline_candidate(m.group(1))
            if cleaned:
                return cleaned

    for blk in _JSON_LD_RE.findall(html):
        try:
            parsed = json.loads(blk)
        except Exception:
            continue
        found = _extract_json_ld_author(parsed)
        if found:
            return found

    rel_matches = _REL_AUTHOR_RE.findall(html)
    if rel_matches:
        names = [c for raw in rel_matches if (c := _clean_byline_candidate(raw))]
        if names:
            return ", ".join(dict.fromkeys(names))

    for _, inner in _BYLINE_ELEMENT_RE.findall(html):
        cleaned = _clean_byline_candidate(inner)
        if cleaned:
            return cleaned

    return None


def extract_accountability_links(html: str) -> List[str]:
    """Detect publisher accountability, ethics, contact, or corrections channels in full HTML DOM."""
    if not html:
        return []
    matches = {m.strip() for m in _ACCOUNTABILITY_LINK_RE.findall(html) if m.strip()}
    return sorted(matches)[:12]


def extract_outbound_links(html: str) -> List[str]:
    """Extract unique outbound HTTP/HTTPS links from HTML body."""
    links = set(re.findall(r'href=["\'](https?://[^"\'\s>]+)["\']', html, re.IGNORECASE))
    return sorted(links)


def extract_clean_content(html: str, url: str = "") -> ExtractedContent:
    """Extract clean text, markdown, and rich metadata from an HTML document."""
    if not html or not html.strip():
        return ExtractedContent(url=url)

    # 1. Sanitize HTML against score badges & ignored elements (Rescore Avoidance Invariant)
    sanitized_html, is_dom_camouflage, camouflage_reasons = strip_ignored_elements(html)

    # 2. Extract editorial notices
    editorial_notices = extract_editorial_notices(html)
    is_editorial_update = len(editorial_notices) > 0

    # 3. Use Trafilatura to extract structured metadata
    metadata = trafilatura.extract_metadata(sanitized_html, default_url=url)

    # 4. Extract clean markdown format
    clean_markdown = (
        trafilatura.extract(
            sanitized_html,
            url=url,
            output_format="markdown",
            include_links=True,
            include_images=False,
            include_tables=True,
            config=_traf_config,
        )
        or ""
    )

    # 5. Extract plain text
    clean_text = (
        trafilatura.extract(
            sanitized_html,
            url=url,
            output_format="txt",
            include_links=False,
            include_tables=True,
            config=_traf_config,
        )
        or clean_markdown
    )

    # Snippet fallback if Trafilatura returned empty on short markup
    if not clean_text or not clean_text.strip():
        raw_stripped = re.sub(r"<[^>]+>", " ", sanitized_html)
        clean_text = re.sub(r"\s+", " ", raw_stripped).strip()
        clean_markdown = clean_markdown or clean_text

    # 6. Detect satire cues
    is_satire_cue, satire_reasons = detect_satire_cues(html)

    # 7. Extract links & DOM accountability channels
    outbound_links = extract_outbound_links(sanitized_html)
    accountability_links = extract_accountability_links(html)
    has_accountability_links = len(accountability_links) > 0

    # 8. Compute word and character counts
    words = clean_text.split()
    word_count = len(words)
    char_count = len(clean_text)

    # 9. Assemble metadata
    title = metadata.title if metadata and metadata.title else None
    byline = metadata.author if metadata and metadata.author else None
    if not byline:
        byline = extract_fallback_byline(html)
    site_name = metadata.sitename if metadata and metadata.sitename else None
    date = metadata.date if metadata and metadata.date else None

    # Fallback to HTML title tag if metadata is missing
    if not title:
        title_match = re.search(r"<title[^>]*>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)
        if title_match:
            title = title_match.group(1).strip()

    return ExtractedContent(
        url=url,
        title=title,
        byline=byline,
        site_name=site_name,
        date=date,
        clean_text=clean_text,
        clean_markdown=clean_markdown,
        word_count=word_count,
        char_count=char_count,
        is_satire_cue=is_satire_cue,
        satire_cue_reasons=satire_reasons,
        outbound_links=outbound_links,
        is_editorial_update=is_editorial_update,
        editorial_notices=editorial_notices,
        is_dom_camouflage=is_dom_camouflage,
        camouflage_reasons=camouflage_reasons,
        has_accountability_links=has_accountability_links,
        accountability_links=accountability_links,
    )


def extract_root_domain(url: str) -> str:
    """Extract canonical registrable root domain from a URL or bare FQDN (handling case, port, subdomains, and trailing dots)."""
    if not url or not isinstance(url, str):
        return "unknown-domain"
    raw = url.strip()
    if not raw or raw.lower().startswith(("text://", "file://", "sha256:", "data:", "javascript:")):
        return "unknown-domain"

    try:
        target = raw if "://" in raw else f"https://{raw}"
        parsed = urlparse(target)
        host = (parsed.hostname or "").strip().lower().rstrip(".")
    except Exception:
        return "unknown-domain"

    if not host or host == "unknown-domain":
        return "unknown-domain"

    try:
        ip_obj = ipaddress.ip_address(host)
        if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
            return ip_obj.ipv4_mapped.compressed
        return ip_obj.compressed
    except ValueError:
        pass

    try:
        host = host.encode("idna").decode("ascii").lower()
    except UnicodeError:
        return "unknown-domain"

    labels = [lbl for lbl in host.split(".") if lbl]
    if not labels:
        return "unknown-domain"
    if len(labels) <= 2:
        return ".".join(labels)
    if ".".join(labels[-2:]) in _MULTI_PART_PUBLIC_SUFFIXES and len(labels) >= 3:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])
