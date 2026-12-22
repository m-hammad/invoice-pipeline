import pytest

from invoices.confidence import DocText
from invoices.evaluation.phase5 import comparison_report, recommendation
from invoices.evaluation.readme import results_section
from invoices.evaluation.report import write_report
from invoices.evaluation.routing_eval import prepare
from invoices.evaluation.runner import RunMismatchError, read_rows, run_evaluation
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
    first = run_evaluation(flaky, records, settings.dataset_dir, out, run_info={"split": "all"})
    assert all(row["error_kind"] == "transient" for row in read_rows(out))
    assert first["done"] == 0  # all four were tried, none is processed
    again = run_evaluation(flaky, records, settings.dataset_dir, out, run_info={"split": "all"})
    assert again["done"] == 4
    metrics = write_report(out, records)
    assert metrics["fully_correct_share"] == 1.0


def test_waiting_documents_are_counted_not_scored(settings, tmp_path):
    records = load_records(settings.dataset_dir)[:4]
    flaky = Flaky(records)
    out = tmp_path / "reports" / "phase2" / "flaky"
    for batch in (records[:2], records[:2], records):  # the last run leaves two documents waiting
        run_evaluation(flaky, batch, settings.dataset_dir, out, run_info={"split": "all"})
    metrics = write_report(out, records)
    assert (metrics["documents"], metrics["pending"]) == (2, 2)
    assert metrics["field_accuracy"] == 1.0 and metrics["failures"] == {}  # not 50%
    assert "INCOMPLETE RUN" in (out / "report.md").read_text(encoding="utf-8")
    section = results_section(tmp_path)
    assert "| flaky " not in section  # no row in the README until the run finishes
    assert "(2 processed, 2 waiting)" in section


def test_resume_refuses_another_data_set(settings, tmp_path):
    records = load_records(settings.dataset_dir)[:2]
    oracle = make_extractor("oracle", None, records=records)
    out = tmp_path / "run"
    first = {"split": "all", "dataset_fingerprint": "aaa"}
    run_evaluation(oracle, records, settings.dataset_dir, out, run_info=first)
    with pytest.raises(RunMismatchError, match="data set"):
        again = {"split": "all", "dataset_fingerprint": "bbb"}  # generated again since
        run_evaluation(oracle, records, settings.dataset_dir, out, run_info=again)


def test_a_limited_run_is_complete_at_its_limit(settings, tmp_path):
    records = load_records(settings.dataset_dir, "dev")[:2]
    oracle = make_extractor("oracle", None, records=records)
    run_info = {"split": "dev", "limit": 2}
    run_evaluation(oracle, records, settings.dataset_dir, tmp_path, run_info=run_info)
    metrics = write_report(tmp_path, load_records(settings.dataset_dir))  # as `invoices report`
    assert (metrics["documents"], metrics["pending"]) == (2, 0)


def test_cost_limit_stops_early(settings, tmp_path):
    records = load_records(settings.dataset_dir)[:5]
    out = tmp_path / "reports" / "phase2" / "paid"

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
        out,
        run_info={"split": "all", "limit": 5},
        max_cost_usd=1.0,
    )
    assert summary["stopped_for_cost"]
    assert summary["done"] == 2
    metrics = write_report(out, records)
    assert (metrics["documents"], metrics["pending"]) == (2, 3)  # three were never reached
    assert "INCOMPLETE RUN" in (out / "report.md").read_text(encoding="utf-8")
    assert "| paid " not in results_section(tmp_path)  # no README row until it finishes
    with pytest.raises(ValueError, match="waiting"):  # and no calibration on it
        prepare(out, records, settings, lambda record: DocText("", "none"))
    with pytest.raises(ValueError, match="waiting"):  # nor a recommendation
        comparison_report(out, out)


def _payload(pdf, photo, cost=0.0, p50=8.0, processor=None):
    return {
        "metrics": {"cost_usd": {"per_document": cost}, "latency_s": {"p50": p50}},
        "breakdowns": {
            "kind": {"clean_pdf": {"field_accuracy": pdf}, "photo": {"field_accuracy": photo}}
        },
        "run": {"extractor": {}, "machine": {"processor": processor} if processor else {}},
    }


def test_recommendation_follows_the_numbers():
    claude = _payload(0.99, 0.98, cost=0.037, p50=7.1)
    mixed = "\n".join(recommendation(claude, _payload(0.985, 0.80, p50=40.0, processor="cpu-x")))
    assert "arrive mostly as clean PDFs" in mixed and "receive photos" in mixed
    assert "photos 80.0% against Claude's 98.0%" in mixed and "on cpu-x" in mixed
    close = "\n".join(recommendation(claude, _payload(0.99, 0.975)))
    assert "accuracy was close" in close and "arrive mostly" not in close
