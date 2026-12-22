from invoices.evaluation.report import write_report
from invoices.evaluation.runner import read_rows, run_evaluation
from invoices.extractors import make_extractor
from invoices.extractors.base import ExtractionResult, TransientExtractionError
from invoices.synth.generate import load_records


def _run(settings, extractor_name, out):
    records = load_records(settings.dataset_dir)
    extractor = make_extractor(extractor_name, settings, records=records)
    run_evaluation(extractor, records, settings.dataset_dir, out, run_info={"split": "all"})
    return write_report(out, records)


def test_oracle_scores_everything(settings, tmp_path):
    metrics = _run(settings, "oracle", tmp_path / "oracle")
    assert metrics["field_accuracy"] == 1.0
    assert metrics["fully_correct_share"] == 1.0
    assert metrics["line_items"]["f1"] == 1.0
    assert (tmp_path / "oracle" / "report.md").exists()


def test_empty_scores_nothing(settings, tmp_path):
    metrics = _run(settings, "empty", tmp_path / "empty")
    assert metrics["field_accuracy"] == 0.0
    assert metrics["fully_correct_share"] == 0.0
    assert metrics["line_items"]["recall"] == 0.0


class Flaky:
    """Fails with a temporary error on the first call for each document."""

    name = "flaky"

    def __init__(self, records):
        self.oracle = make_extractor("oracle", None, records=records)
        self.seen: set[str] = set()

    def info(self):
        return {"extractor": self.name}

    def extract(self, doc) -> ExtractionResult:
        if doc.doc_id not in self.seen:
            self.seen.add(doc.doc_id)
            raise TransientExtractionError("overloaded")
        return self.oracle.extract(doc)


def test_resume_retries_temporary_failures(settings, tmp_path):
    records = load_records(settings.dataset_dir)[:4]
    flaky = Flaky(records)
    out = tmp_path / "flaky"
    run_evaluation(flaky, records, settings.dataset_dir, out, run_info={"split": "all"})
    assert all(row["error_kind"] == "transient" for row in read_rows(out))
    run_evaluation(flaky, records, settings.dataset_dir, out, run_info={"split": "all"})
    metrics = write_report(out, records)
    assert metrics["fully_correct_share"] == 1.0


def test_cost_limit_stops_early(settings, tmp_path):
    records = load_records(settings.dataset_dir)[:5]

    class Paid:
        name = "paid"

        def info(self):
            return {"extractor": "paid"}

        def extract(self, doc):
            return ExtractionResult.failure("api_error", "x", cost_usd=0.5)

    summary = run_evaluation(
        Paid(),
        records,
        settings.dataset_dir,
        tmp_path / "paid",
        run_info={"split": "all"},
        max_cost_usd=1.0,
    )
    assert summary["stopped_for_cost"]
    assert summary["done"] == 2
