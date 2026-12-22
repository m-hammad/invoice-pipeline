"""Two reference extractors that check the evaluation harness itself (Phase 1):
the oracle returns the ground truth (should score 100%), the empty one returns nothing
(should score 0%)."""

from __future__ import annotations

from invoices.documents import SourceDocument
from invoices.extractors.base import ExtractionResult
from invoices.schema import DocumentRecord, empty_extraction


class OracleExtractor:
    name = "oracle"

    def __init__(self, records: list[DocumentRecord]) -> None:
        self._truth = {record.doc_id: record.invoice for record in records}

    def info(self) -> dict:
        return {"extractor": self.name}

    def extract(self, doc: SourceDocument) -> ExtractionResult:
        invoice = self._truth.get(doc.doc_id)
        if invoice is None:
            return ExtractionResult.failure("unknown_document", "no ground truth for this id")
        return ExtractionResult(extracted=invoice.to_extracted(), model="oracle")


class EmptyExtractor:
    name = "empty"

    def info(self) -> dict:
        return {"extractor": self.name}

    def extract(self, doc: SourceDocument) -> ExtractionResult:
        return ExtractionResult(extracted=empty_extraction(), model="empty")
