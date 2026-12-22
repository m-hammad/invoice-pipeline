"""The background job run by the RQ worker for each uploaded document:

    preprocess -> extract -> normalize -> validate -> confidence -> route

Temporary errors (rate limits, overloads, timeouts) are retried by RQ after the delays in
JOB_RETRY_INTERVALS_S; anything else ends in `failed` with a reason. Logs carry document ids,
statuses, timings and costs, never invoice contents.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path

from rq import get_current_job
from sqlalchemy import select
from sqlalchemy.orm import Session

from invoices.confidence import DocText, document_signals
from invoices.config import Settings, get_settings
from invoices.db.models import (
    APPROVED,
    AUTO_APPROVED,
    FAILED,
    NEEDS_REVIEW,
    PROCESSING,
    QUEUED,
    Document,
)
from invoices.db.session import session_scope
from invoices.documents import SourceDocument, UnreadableDocumentError
from invoices.erp.client import (
    ErpConflictError,
    ErpRejectedError,
    ErpUnavailableError,
    bill_payload,
    post_bill,
)
from invoices.extractors import Extractor, TransientExtractionError, make_extractor
from invoices.logging_setup import configure_logging
from invoices.normalize import normalize_invoice
from invoices.routing import Calibration, decide
from invoices.schema import Invoice
from invoices.validation import duplicate_key, validate

log = logging.getLogger(__name__)
TextFor = Callable[[SourceDocument], DocText]


# --- Per-process caches (the worker handles many jobs) ------------------------------------------


@lru_cache
def cached_extractor(name: str) -> Extractor:
    return make_extractor(name, get_settings())


_calibration: dict[str, tuple[float, Calibration | None]] = {}


def load_calibration(path: Path) -> Calibration | None:
    """The calibration file, reloaded when it changes on disk."""
    mtime = path.stat().st_mtime if path.exists() else -1.0
    cached = _calibration.get(str(path))
    if cached is None or cached[0] != mtime:
        _calibration[str(path)] = (mtime, Calibration.load(path))
    return _calibration[str(path)][1]


def pipeline_text(settings: Settings) -> TextFor:
    from invoices.ocr import OcrUnavailableError, document_text

    def text_for(doc: SourceDocument) -> DocText:
        try:
            text = document_text(
                doc, lang=settings.ocr_lang, dpi=settings.ocr_dpi, command=settings.tesseract_cmd
            )
        except OcrUnavailableError:
            return DocText("", "none")  # no OCR here, so the invoice goes to review
        return DocText(text.text, text.source)

    return text_for


# --- Steps ----------------------------------------------------------------------------------------


def known_invoice_keys(session: Session, exclude_id: int) -> set[tuple[str, str]]:
    keys = session.scalars(
        select(Document.invoice_key).where(
            Document.id != exclude_id,
            Document.invoice_key.is_not(None),
            Document.status.in_([AUTO_APPROVED, APPROVED, NEEDS_REVIEW]),
        )
    )
    return {tuple(key.split("|", 1)) for key in keys if key}  # type: ignore[misc]


def start(settings: Settings, document_id: int) -> SourceDocument | None:
    """Mark the document processing and load its file (preprocessing: type and readability
    were checked at upload; orientation and resizing happen when the extractor reads it)."""
    with session_scope(settings.database_url) as session:
        doc = session.get(Document, document_id)
        if doc is None or doc.status not in (QUEUED, PROCESSING):
            return None  # deleted, or already processed by an earlier run of this job
        doc.status = PROCESSING
        doc.attempts += 1
        doc.failure_reason = None
        path, media_type = doc.storage_path, doc.media_type
    return SourceDocument(
        data=Path(path).read_bytes(), media_type=media_type, doc_id=str(document_id)
    )


def run_pipeline(
    document_id: int,
    settings: Settings,
    extractor: Extractor,
    calibration: Calibration | None,
    text_for: TextFor,
    on_erp_unavailable: Callable[[], None] | None = None,
    erp_transport=None,
) -> str:
    """Process one document and return its new status. Raises TransientExtractionError for the
    caller (the RQ job) to retry."""
    source = start(settings, document_id)
    if source is None:
        return "skipped"
    started = time.perf_counter()
    result = extractor.extract(source)
    info = extractor.info()
    with session_scope(settings.database_url) as session:
        doc = session.get(Document, document_id)
        assert doc is not None
        doc.extractor = info
        doc.usage = result.usage
        doc.cost_usd = result.cost_usd
        doc.latency_s = result.latency_s
        if doc.status != PROCESSING:  # a reviewer handled it while the model was working
            log.info("document %d: already %s, result not applied", document_id, doc.status)
            return doc.status
        if not result.ok or result.extracted is None:
            doc.status = FAILED
            doc.failure_reason = f"extraction failed ({result.error_kind}): {result.error}"
            doc.review_reasons = [doc.failure_reason]
            log.warning("document %d: extraction failed (%s)", document_id, result.error_kind)
            return FAILED
        invoice = normalize_invoice(result.extracted)
        validation = validate(
            invoice,
            tolerance=settings.amount_tolerance,
            known_invoices=known_invoice_keys(session, document_id),
        )
        signals = document_signals(
            invoice, validation, text_for(source), settings.text_match_min_score
        )
        decision = decide(
            validation=validation, signals=signals, calibration=calibration, extractor_info=info
        )
        doc.extraction = result.extracted.model_dump(mode="json")
        doc.invoice = invoice.model_dump(mode="json")
        doc.checks = validation.to_dict()
        doc.signals = signals.to_dict()
        doc.confidence = decision.field_confidence
        doc.review_reasons = decision.reasons
        doc.invoice_key = (
            "|".join(duplicate_key(invoice))
            if invoice.supplier_name and invoice.invoice_number
            else None
        )
        doc.status = decision.status
        log.info(
            "document %d: %s in %.1fs (%d checks failed, cost $%.4f)",
            document_id,
            decision.status,
            time.perf_counter() - started,
            len(validation.failed),
            result.cost_usd,
        )
    if decision.status == AUTO_APPROVED:
        return send_to_erp(document_id, settings, on_erp_unavailable, erp_transport)
    return decision.status


def send_to_erp(
    document_id: int,
    settings: Settings,
    on_unavailable: Callable[[], None] | None = None,
    transport=None,
) -> str:
    """Post an auto-approved invoice to the ERP. If the ERP is down, `on_unavailable` schedules
    a retry (the extraction is not repeated)."""
    with session_scope(settings.database_url) as session:
        doc = session.get(Document, document_id)
        if doc is None or doc.status != AUTO_APPROVED or doc.erp_bill_id is not None:
            return doc.status if doc else "missing"
        invoice = Invoice.model_validate(doc.invoice)
        try:
            doc.erp_bill_id = post_bill(settings, bill_payload(invoice, doc.id, "auto"), transport)
            log.info("document %d: posted to the ERP as bill %d", document_id, doc.erp_bill_id)
        except ErpUnavailableError as exc:
            log.warning("document %d: ERP unavailable (%s), will retry", document_id, exc)
            if on_unavailable is None:
                raise
            on_unavailable()
        except (ErpConflictError, ErpRejectedError) as exc:
            doc.status = NEEDS_REVIEW
            doc.review_reasons = [*(doc.review_reasons or []), f"ERP refused the bill: {exc}"]
            log.warning("document %d: ERP refused the bill", document_id)
        return doc.status


# --- RQ entry points ------------------------------------------------------------------------------


def _retries_left() -> int:
    job = get_current_job()
    return int(job.retries_left or 0) if job is not None else 0


def _mark(settings: Settings, document_id: int, status: str, reason: str) -> None:
    with session_scope(settings.database_url) as session:
        doc = session.get(Document, document_id)
        if doc is not None:
            doc.status = status
            doc.failure_reason = reason
            if status == FAILED:
                doc.review_reasons = [reason]


def process_document(document_id: int) -> str:
    settings = get_settings()
    configure_logging(settings.log_level)
    from invoices.pipeline.queue import enqueue_erp_post, get_queue

    try:
        return run_pipeline(
            document_id,
            settings,
            cached_extractor(settings.extractor),
            load_calibration(settings.calibration_path),
            pipeline_text(settings),
            on_erp_unavailable=lambda: enqueue_erp_post(get_queue(settings), document_id, settings),
        )
    except TransientExtractionError as exc:
        if _retries_left() > 0:
            _mark(settings, document_id, QUEUED, f"temporary error ({exc}); retrying")
            log.warning("document %d: temporary error (%s), retrying", document_id, exc)
            raise
        _mark(settings, document_id, FAILED, f"temporary error ({exc}), gave up after retries")
        return FAILED
    except UnreadableDocumentError as exc:
        _mark(settings, document_id, FAILED, f"unreadable document: {exc}")
        return FAILED
    except Exception as exc:  # never log the message: it could quote invoice content
        log.error("document %d: unexpected %s", document_id, type(exc).__name__)
        _mark(settings, document_id, FAILED, f"unexpected error ({type(exc).__name__})")
        return FAILED


def post_to_erp(document_id: int) -> str:
    settings = get_settings()
    configure_logging(settings.log_level)
    try:
        return send_to_erp(document_id, settings)
    except ErpUnavailableError:
        if _retries_left() > 0:
            raise
        reason = "the ERP could not be reached"
    except Exception as exc:  # raised, RQ would log its message, which could quote the invoice
        log.error("document %d: unexpected %s", document_id, type(exc).__name__)
        reason = f"unexpected error while posting to the ERP ({type(exc).__name__})"
    with session_scope(settings.database_url) as session:
        doc = session.get(Document, document_id)
        if doc is not None:
            doc.status = NEEDS_REVIEW
            doc.review_reasons = [*(doc.review_reasons or []), reason]
    return NEEDS_REVIEW
