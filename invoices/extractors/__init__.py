"""Extractors: the pipeline picks one by name (the EXTRACTOR setting)."""

from __future__ import annotations

from typing import Any

from invoices.config import Settings
from invoices.extractors.base import ExtractionResult, Extractor, TransientExtractionError
from invoices.schema import DocumentRecord

__all__ = ["ExtractionResult", "Extractor", "TransientExtractionError", "make_extractor"]

REFERENCE_EXTRACTORS = ("oracle", "empty")
PAID_EXTRACTORS = ("claude",)
# Claude Code on a Claude plan: uses the plan's usage limits, no per-call charges
PLAN_EXTRACTORS = ("claude-code",)


def make_extractor(
    name: str,
    settings: Settings,
    *,
    records: list[DocumentRecord] | None = None,
    **overrides: Any,
) -> Extractor:
    if name == "oracle":
        from invoices.extractors.simple import OracleExtractor

        return OracleExtractor(records or [])
    if name == "empty":
        from invoices.extractors.simple import EmptyExtractor

        return EmptyExtractor()
    if name == "claude":
        from invoices.extractors.claude import ClaudeExtractor

        return ClaudeExtractor(settings, **overrides)
    if name == "claude-code":
        from invoices.extractors.claude_code import ClaudeCodeExtractor

        return ClaudeCodeExtractor(settings, **overrides)
    if name == "replay":
        from invoices.extractors.replay import ReplayExtractor

        return ReplayExtractor(
            overrides.get("recordings_dir") or settings.recordings_dir, settings.prices_path
        )
    if name == "ollama":
        from invoices.extractors.local import OllamaExtractor

        return OllamaExtractor(settings, **overrides)
    raise ValueError(
        f"Unknown extractor '{name}'. Choose oracle, empty, claude, claude-code, replay or ollama."
    )
