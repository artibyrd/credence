"""Hermetic unit tests for `credence evaluate` argument and stdin dispatch."""

from __future__ import annotations

import argparse
import io
from unittest.mock import AsyncMock, patch

import pytest

from credence.cli.dispatch import dispatch_command

pytestmark = pytest.mark.unit


def _make_evaluate_args(text: str | None = None, profile: str = "offline", fmt: str = "json") -> argparse.Namespace:
    return argparse.Namespace(command="evaluate", text=text, profile=profile, format=fmt)


def test_evaluate_reads_piped_stdin_when_positional_text_omitted(monkeypatch: pytest.MonkeyPatch) -> None:
    """`cat draft.txt | credence evaluate` reads text from non-TTY stdin."""
    fake_stdin = io.StringIO("Local council approved the road budget on Tuesday.\n")
    monkeypatch.setattr("sys.stdin", fake_stdin)

    mock_audit = AsyncMock(return_value=object())
    with patch("credence.cli.dispatch.cli_audit", new=mock_audit):
        dispatch_command(_make_evaluate_args(text=None))

    mock_audit.assert_awaited_once_with(
        "Local council approved the road budget on Tuesday.",
        profile="offline",
        output_format="json",
    )


def test_evaluate_reads_stdin_when_dash_argument_passed(monkeypatch: pytest.MonkeyPatch) -> None:
    """`credence evaluate -` explicitly reads standalone text from stdin."""
    fake_stdin = io.StringIO("Explicit dash stdin payload.\n")
    monkeypatch.setattr("sys.stdin", fake_stdin)

    mock_audit = AsyncMock(return_value=object())
    with patch("credence.cli.dispatch.cli_audit", new=mock_audit):
        dispatch_command(_make_evaluate_args(text="-"))

    mock_audit.assert_awaited_once_with(
        "Explicit dash stdin payload.",
        profile="offline",
        output_format="json",
    )


def test_evaluate_exits_cleanly_on_empty_stdin(monkeypatch: pytest.MonkeyPatch) -> None:
    """Missing text and empty/TTY stdin exits cleanly with code 2 instead of AttributeError."""
    fake_stdin = io.StringIO("   \n")
    monkeypatch.setattr("sys.stdin", fake_stdin)

    mock_audit = AsyncMock(return_value=object())
    with patch("credence.cli.dispatch.cli_audit", new=mock_audit):
        with pytest.raises(SystemExit) as exc_info:
            dispatch_command(_make_evaluate_args(text=None))

    assert exc_info.value.code == 2
    mock_audit.assert_not_awaited()


def test_evaluate_uses_positional_text_without_touching_stdin(monkeypatch: pytest.MonkeyPatch) -> None:
    """Positional text argument is passed directly without consuming stdin."""
    fake_stdin = io.StringIO("Ignored stdin content")
    monkeypatch.setattr("sys.stdin", fake_stdin)

    mock_audit = AsyncMock(return_value=object())
    with patch("credence.cli.dispatch.cli_audit", new=mock_audit):
        dispatch_command(_make_evaluate_args(text="Direct argument text."))

    mock_audit.assert_awaited_once_with(
        "Direct argument text.",
        profile="offline",
        output_format="json",
    )
