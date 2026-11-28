"""Canonical Topic Entropy & Astroturfing Detection Engine.

Implements inv-topic-entropy-defense:
    H_penalized = H_norm * (1.0 - C_top3) * MATTR_W
    Canonical astroturf quarantine threshold: ASTROTURF_ENTROPY_THRESHOLD = 0.30

Consumed by feeds/health.py, subjects/weather.py, subjects/analytics.py,
pipeline/heuristics/benchmark.py, and future Roadmap #6 (ASTRO-GUARD).
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from typing import FrozenSet, Optional, Sequence, Set

ASTROTURF_ENTROPY_THRESHOLD: float = 0.30
_MATTR_MIN_TOKENS: int = 20
_MATTR_SCALE_FACTOR: float = 1.1

DEFAULT_STOP_WORDS: FrozenSet[str] = frozenset(
    {
        "a",
        "about",
        "after",
        "also",
        "an",
        "and",
        "are",
        "at",
        "be",
        "been",
        "being",
        "but",
        "by",
        "could",
        "did",
        "do",
        "does",
        "for",
        "from",
        "had",
        "has",
        "have",
        "in",
        "into",
        "is",
        "it",
        "its",
        "more",
        "new",
        "not",
        "of",
        "on",
        "one",
        "or",
        "our",
        "over",
        "said",
        "should",
        "that",
        "the",
        "their",
        "them",
        "these",
        "they",
        "this",
        "those",
        "to",
        "up",
        "was",
        "we",
        "were",
        "will",
        "with",
        "would",
        "you",
        "your",
    }
)


@dataclass(frozen=True)
class TopicEntropyResult:
    """Itemized result of canonical penalized Shannon topic entropy analysis."""

    h_penalized: float
    h_normalized: float
    c_top3: float
    mattr: float
    token_count: int
    unique_token_count: int


def _compute_scaled_mattr(tokens: Sequence[str], unique_count: int, window_size: int) -> float:
    """Compute length-invariant Moving-Average Type-Token Ratio scaled into [0.0, 1.0].

    Uses an O(N) sliding window over fixed chunks of ``window_size`` content tokens
    so vocabulary richness remains invariant to corpus length (eliminating Heaps' Law
    false positives on longform journalism and 50+ article feeds).
    """
    total = len(tokens)
    if total < _MATTR_MIN_TOKENS:
        return 1.0

    effective_window = max(1, window_size)
    if total < effective_window:
        raw_mattr = unique_count / total
        return min(1.0, raw_mattr * _MATTR_SCALE_FACTOR)

    window_counts = Counter(tokens[:effective_window])
    ttr_sum = len(window_counts) / effective_window
    num_windows = total - effective_window + 1

    for idx in range(effective_window, total):
        leaving = tokens[idx - effective_window]
        entering = tokens[idx]
        window_counts[leaving] -= 1
        if window_counts[leaving] == 0:
            del window_counts[leaving]
        window_counts[entering] += 1
        ttr_sum += len(window_counts) / effective_window

    raw_mattr = ttr_sum / num_windows
    return min(1.0, raw_mattr * _MATTR_SCALE_FACTOR)


def compute_penalized_topic_entropy(
    texts: Sequence[str],
    *,
    stop_words: Optional[Set[str]] = None,
    min_word_length: int = 3,
    min_tokens: int = 20,
    mattr_window: int = 50,
    default_below_min_tokens: float = 0.5,
) -> TopicEntropyResult:
    """Compute penalized Shannon topic entropy with C_top3 and length-invariant MATTR.

    Formula:
        H_penalized = H_norm * (1.0 - C_top3) * MATTR_W

    Args:
        texts: Sequence of article bodies, summaries, or titles.
        stop_words: Optional custom stop-word set. Defaults to ``DEFAULT_STOP_WORDS``.
        min_word_length: Minimum alphabetic token length (inclusive, default 3).
        min_tokens: Minimum content token threshold below which ``default_below_min_tokens``
            is returned for ``h_penalized``.
        mattr_window: Sliding window length W for Moving-Average TTR (default 50).
        default_below_min_tokens: Fallback ``h_penalized`` when ``token_count < min_tokens``.

    Returns:
        Frozen ``TopicEntropyResult`` with rounded component metrics in [0.0, 1.0].
    """
    fallback = round(min(1.0, max(0.0, default_below_min_tokens)), 3)
    if not texts:
        return TopicEntropyResult(
            h_penalized=fallback,
            h_normalized=0.0,
            c_top3=0.0,
            mattr=1.0,
            token_count=0,
            unique_token_count=0,
        )

    active_stop_words: FrozenSet[str] | Set[str] = DEFAULT_STOP_WORDS if stop_words is None else stop_words
    min_len = max(1, min_word_length)
    max_len = max(15, min_len)
    token_pattern = re.compile(rf"\b[a-z]{{{min_len},{max_len}}}\b")

    all_tokens: list[str] = []
    for text in texts:
        if not text:
            continue
        words = token_pattern.findall(text.lower())
        all_tokens.extend(w for w in words if w not in active_stop_words)

    total = len(all_tokens)
    if total == 0:
        return TopicEntropyResult(
            h_penalized=fallback,
            h_normalized=0.0,
            c_top3=0.0,
            mattr=1.0,
            token_count=0,
            unique_token_count=0,
        )

    counts = Counter(all_tokens)
    unique_count = len(counts)

    top_3_counts = sum(cnt for _, cnt in counts.most_common(3))
    c_top3 = top_3_counts / total

    if unique_count <= 1:
        h_norm = 0.0
    else:
        shannon_h = -sum((cnt / total) * math.log2(cnt / total) for cnt in counts.values())
        h_norm = shannon_h / math.log2(unique_count)

    mattr = _compute_scaled_mattr(all_tokens, unique_count, mattr_window)

    if total < min_tokens:
        h_penalized = fallback
    else:
        h_penalized = min(1.0, max(0.0, h_norm * (1.0 - c_top3) * mattr))

    return TopicEntropyResult(
        h_penalized=round(h_penalized, 3),
        h_normalized=round(min(1.0, max(0.0, h_norm)), 3),
        c_top3=round(min(1.0, max(0.0, c_top3)), 3),
        mattr=round(min(1.0, max(0.0, mattr)), 3),
        token_count=total,
        unique_token_count=unique_count,
    )


def compute_topic_entropy(texts: Sequence[str]) -> float:
    """Convenience float wrapper returning rounded H_penalized in [0.0, 1.0]."""
    return compute_penalized_topic_entropy(texts).h_penalized


def is_astroturf_flagged(
    texts: Sequence[str],
    *,
    threshold: float = ASTROTURF_ENTROPY_THRESHOLD,
    min_articles: int = 5,
) -> bool:
    """Return True when corpus exhibits astroturfing entropy collapse below threshold."""
    if len(texts) < min_articles:
        return False
    return compute_penalized_topic_entropy(texts).h_penalized < threshold


__all__ = [
    "ASTROTURF_ENTROPY_THRESHOLD",
    "DEFAULT_STOP_WORDS",
    "TopicEntropyResult",
    "compute_penalized_topic_entropy",
    "compute_topic_entropy",
    "is_astroturf_flagged",
]
