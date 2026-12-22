"""The CI evaluation: replay the committed (mock) recordings over the committed fixture."""

from pathlib import Path

from invoices.config import PROJECT_ROOT
from invoices.evaluation.report import write_report
from invoices.evaluation.runner import run_evaluation
from invoices.extractors.replay import ReplayExtractor
from invoices.synth.generate import load_records

FIXTURE = PROJECT_ROOT / "tests" / "fixtures"


def test_replay_fixture(tmp_path: Path):
    records = load_records(FIXTURE / "dataset")
    extractor = ReplayExtractor(FIXTURE / "recordings", PROJECT_ROOT / "config" / "prices.toml")
    run_evaluation(extractor, records, FIXTURE / "dataset", tmp_path, run_info={"split": "all"})
    metrics = write_report(tmp_path, records)

    assert metrics["documents"] == 10
    assert metrics["failures"] == {"refusal": 2, "max_tokens": 2}
    assert metrics["mock_responses"] == 10
    assert metrics["cost_usd"]["total"] == 0  # mocks carry no usage
    assert 2 <= metrics["fully_correct"] < 10
    assert 0 < metrics["field_accuracy"] < 1
    assert "MOCK RESPONSES" in (tmp_path / "report.md").read_text(encoding="utf-8")
