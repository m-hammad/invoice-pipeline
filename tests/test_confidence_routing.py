from datetime import date
from decimal import Decimal

from invoices.confidence import ConfidenceTables, DocText, DocumentSignals, FieldSignals, in_text
from invoices.documents import SourceDocument
from invoices.evaluation.routing_eval import calibrate, route_report
from invoices.evaluation.runner import run_evaluation
from invoices.extractors import make_extractor
from invoices.extractors.base import ExtractionResult
from invoices.routing import Calibration, decide
from invoices.schema import ROUTED_FIELDS
from invoices.synth.generate import load_records
from invoices.validation import validate


def test_values_are_found_in_text():
    text = DocText(
        "Invoice No: HO-INV-0242\nDate: 04 June 2025\nTotal Rs. 1,24,560.80/-\n"
        "Halvero Office Solutions",
        "text_layer",
    )
    assert in_text("total", Decimal("124560.80"), text, 90) == "yes"
    assert in_text("total", Decimal("124560.00"), text, 90) == "no"
    assert in_text("invoice_date", date(2025, 6, 4), text, 90) == "yes"
    assert in_text("invoice_number", "HOINV0242", text, 90) == "yes"
    assert in_text("supplier_name", "Halvero Office Solution", text, 90) == "yes"
    assert in_text("supplier_name", "Trusted Vendor Ltd", text, 90) == "no"
    assert in_text("currency", "PKR", text, 90) == "yes"
    assert in_text("discount", Decimal("0"), text, 90) == "na"


def test_missing_evidence_is_never_confidence():
    obs = [("total", "text_layer|yes|pass", True)] * 50 + [("total", "ocr|no|pass", False)] * 6
    obs += [("total", "ocr|yes|fail", True)]
    tables = ConfidenceTables.fit(obs)
    assert tables.confidence("total", "text_layer|yes|pass") > 0.95
    low = tables.confidence("total", "ocr|no|pass")
    assert low is not None and low < 0.4  # six wrong examples, pulled toward the group's accuracy
    assert tables.confidence("total", "ocr|yes|fail") is None  # one example: too few to judge
    assert tables.confidence("total", "none|na|pass") is None  # never seen on dev


def test_missing_evidence_goes_to_review():
    obs = [(n, "text_layer|yes|pass", True) for n in ROUTED_FIELDS for _ in range(20)]
    cal = Calibration({"extractor": "claude"}, ConfidenceTables.fit(obs), 0.0, 0.01)
    info, validation = {"extractor": "claude"}, validate(_valid_invoice())
    unseen = DocumentSignals("ocr", {n: FieldSignals("yes", "pass") for n in ROUTED_FIELDS})
    d = decide(validation=validation, signals=unseen, calibration=cal, extractor_info=info)
    assert d.status == "needs_review"  # even at threshold 0
    assert d.reasons[0].startswith("too few dev examples") and d.min_confidence is None
    no_text = DocumentSignals("none", {n: FieldSignals("na", "pass") for n in ROUTED_FIELDS})
    d = decide(validation=validation, signals=no_text, calibration=cal, extractor_info=info)
    assert d.status == "needs_review" and any(r.startswith("no text") for r in d.reasons)
    assert DocText(" \n", "ocr").source == "none"  # OCR that found nothing is no text either


def test_ids_are_matched_as_whole_words():
    text = DocText("Invoice No:INV-2025-0042\nTel: 021-0000 123\nNTN 1234567 - 8", "ocr")
    assert in_text("invoice_number", "INV-2025-0042", text, 90) == "yes"
    assert in_text("supplier_ntn", "1234567-8", text, 90) == "yes"  # split by OCR, one line
    assert in_text("invoice_number", "0000123", text, 90) == "no"  # inside a phone number


def _signals(in_text_value: str) -> DocumentSignals:
    return DocumentSignals(
        "text_layer", {n: FieldSignals(in_text_value, "pass") for n in ROUTED_FIELDS}
    )


def test_decide():
    obs = [(n, "text_layer|yes|pass", True) for n in ROUTED_FIELDS for _ in range(20)]
    obs += [(n, "text_layer|no|pass", n != "total") for n in ROUTED_FIELDS for _ in range(5)]
    cal = Calibration({"extractor": "claude", "model": "m"}, ConfidenceTables.fit(obs), 0.9, 0.01)
    info = {"extractor": "claude", "model": "m", "max_tokens": 5}
    validation = validate(_valid_invoice())
    assert (
        decide(
            validation=validation, signals=_signals("yes"), calibration=cal, extractor_info=info
        ).status
        == "auto_approved"
    )
    low = decide(
        validation=validation, signals=_signals("no"), calibration=cal, extractor_info=info
    )
    assert low.status == "needs_review" and "total" in low.reasons[0]
    other = decide(
        validation=validation,
        signals=_signals("yes"),
        calibration=cal,
        extractor_info={"extractor": "ollama"},
    )
    assert other.status == "needs_review"
    assert (
        decide(
            validation=None,
            signals=None,
            calibration=cal,
            extractor_info=info,
            extraction_error="refusal",
        ).status
        == "needs_review"
    )


def _valid_invoice():
    from tests.test_validation import good

    return good()


class Noisy:
    """The oracle, except that every third document gets a wrong total."""

    name = "noisy"

    def __init__(self, records):
        self.oracle = make_extractor("oracle", None, records=records)
        self.order = {r.doc_id: i for i, r in enumerate(records)}

    def info(self):
        return {"extractor": "noisy"}

    def extract(self, doc: SourceDocument) -> ExtractionResult:
        result = self.oracle.extract(doc)
        if self.order[doc.doc_id] % 3 == 0:
            result.extracted.total = (result.extracted.total or 0) + 50
        return result


def test_calibrate_then_route(settings, tmp_path):
    records = load_records(settings.dataset_dir)

    def text_for(record):
        doc = SourceDocument.from_path(settings.dataset_dir / record.file)
        layer = doc.text_layer()
        return DocText(layer, "text_layer") if layer else DocText("", "none")

    noisy = Noisy(records)
    run_evaluation(
        noisy, records, settings.dataset_dir, tmp_path / "dev", run_info={"split": "dev"}
    )
    result = calibrate(tmp_path / "dev", records, settings, tmp_path / "phase3", text_for)
    assert (tmp_path / "phase3" / "calibration.json").exists()
    assert (tmp_path / "phase3" / "threshold.png").exists()
    assert result["points"] >= 1
    cal = Calibration.load(tmp_path / "phase3" / "calibration.json")
    stats = route_report(tmp_path / "dev", records, settings, cal, tmp_path / "route.md", text_for)
    # a wrong total breaks totals_add_up, so those invoices never reach auto-approval
    assert stats["fields_wrong"] == 0
