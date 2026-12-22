"""What every extractor returns, and the two kinds of failure."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from invoices.documents import SourceDocument
from invoices.schema import ExtractedInvoice


class TransientExtractionError(Exception):
    """A temporary problem (rate limit, overload, timeout, network): worth retrying later."""


@dataclass
class ExtractionResult:
    """The outcome of one extraction. A failed one keeps its usage and cost: a refused or
    cut-off answer is still paid for."""

    extracted: ExtractedInvoice | None
    error_kind: str | None = None  # refusal, max_tokens, invalid_output, api_error, ...
    error: str | None = None  # a short reason, never document content
    latency_s: float = 0.0
    usage: dict[str, Any] = field(default_factory=dict)
    cost_usd: float = 0.0
    model: str | None = None  # the model that produced the answer (a fallback may differ)
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.extracted is not None and self.error_kind is None

    @classmethod
    def failure(cls, kind: str, reason: str, **kwargs: Any) -> ExtractionResult:
        return cls(extracted=None, error_kind=kind, error=reason, **kwargs)


class Extractor(Protocol):
    name: str

    def info(self) -> dict[str, Any]:
        """Settings recorded with every result: extractor, model, effort, prompt version."""
        ...

    def extract(self, doc: SourceDocument) -> ExtractionResult: ...
