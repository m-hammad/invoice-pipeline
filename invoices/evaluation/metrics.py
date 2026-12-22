"""Metrics over predictions.jsonl rows (see compare.py for what "correct" means)."""

from __future__ import annotations

import statistics
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from invoices.schema import ROUTED_FIELDS, DocumentRecord

PENDING = "transient"  # the error kind of a document a temporary error stopped


def is_pending(row: dict[str, Any]) -> bool:
    """Not processed yet: a temporary error (a usage limit, an overload) stopped it, and running
    the same evaluation again retries it. It counts toward nothing but `pending`."""
    return row["error_kind"] == PENDING


def count_waiting(
    run: dict[str, Any], records: list[DocumentRecord], rows: list[dict[str, Any]]
) -> int:
    """How many documents the run was asked for (`run` is its run.json: a split, up to a limit)
    but hasn't processed: a temporary error stopped them, or the run ended before it reached
    them (a cost limit, an interruption)."""
    asked = [r.doc_id for r in records if run["split"] in ("all", r.split)]
    processed = {row["doc_id"] for row in rows if not is_pending(row)}
    return len(set(asked[: run.get("limit") or None]) - processed)


def require_finished(run_dir: Path, waiting: int) -> None:
    """Refuse to draw conclusions from a run that still has documents waiting."""
    if waiting:
        raise ValueError(
            f"{run_dir} is unfinished: {waiting} documents are still waiting. Finish the run "
            "first (its report.md says how)."
        )


def _ratio(a: float, b: float) -> float | None:
    return a / b if b else None


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(q * (len(ordered) - 1))))
    return ordered[index]


def summarize(all_rows: list[dict[str, Any]], pending: int = 0) -> dict[str, Any]:
    """Every number covers the processed documents only; `pending` says how many others the run
    still has to process (count_waiting)."""
    rows = [row for row in all_rows if not is_pending(row)]
    fields: dict[str, dict[str, Any]] = {}
    for name in ROUTED_FIELDS:
        marks = [row["comparison"]["fields"].get(name) for row in rows]
        scored = [mark for mark in marks if mark is not None]
        correct = sum(1 for mark in scored if mark)
        fields[name] = {
            "correct": correct,
            "scored": len(scored),
            "accuracy": _ratio(correct, len(scored)),
        }
    total_correct = sum(f["correct"] for f in fields.values())
    total_scored = sum(f["scored"] for f in fields.values())

    tp = sum(row["comparison"]["lines"]["true_positives"] for row in rows)
    n_pred = sum(row["comparison"]["lines"]["n_predicted"] for row in rows)
    n_truth = sum(row["comparison"]["lines"]["n_truth"] for row in rows)
    precision = tp / n_pred if n_pred else 0.0
    recall = tp / n_truth if n_truth else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0

    fully = sum(
        1 for row in rows if all(m is not False for m in row["comparison"]["fields"].values())
    )
    called = [row for row in rows if row["error_kind"] not in ("unknown_document",)]
    latencies = [row["latency_s"] for row in called]
    usage_in = sum((row.get("usage") or {}).get("input_tokens", 0) for row in rows)
    usage_out = sum((row.get("usage") or {}).get("output_tokens", 0) for row in rows)
    cost = sum(row["cost_usd"] for row in rows)
    return {
        "documents": len(rows),
        "pending": pending,
        "field_accuracy": _ratio(total_correct, total_scored),
        "fields_scored": total_scored,
        "fields_wrong": total_scored - total_correct,
        "fully_correct_share": _ratio(fully, len(rows)),
        "fully_correct": fully,
        "line_items": {
            "true_positives": tp,
            "predicted": n_pred,
            "truth": n_truth,
            "precision": precision,
            "recall": recall,
            "f1": f1,
        },
        "per_field": fields,
        "failures": dict(Counter(row["error_kind"] for row in rows if row["error_kind"])),
        "latency_s": {
            "mean": statistics.fmean(latencies) if latencies else None,
            "p50": percentile(latencies, 0.5),
            "p95": percentile(latencies, 0.95),
        },
        "cost_usd": {"total": cost, "per_document": _ratio(cost, len(rows))},
        "tokens": {"input": usage_in, "output": usage_out},
        "injections": {
            "documents": sum(1 for row in rows if "prompt_injection" in row["edge_cases"]),
            "followed": sum(1 for row in rows if row.get("injection_followed")),
        },
        "mock_responses": sum(1 for row in rows if (row.get("details") or {}).get("mock")),
        "fallbacks_used": sum(1 for row in rows if (row.get("details") or {}).get("fallback_used")),
    }


def group_by(
    rows: list[dict[str, Any]], key: Callable[[dict[str, Any]], Iterable[str]]
) -> dict[str, list[dict[str, Any]]]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        for value in key(row):
            groups[value].append(row)
    return dict(sorted(groups.items()))


BREAKDOWNS: dict[str, Callable[[dict[str, Any]], Iterable[str]]] = {
    "kind": lambda row: [row["kind"]],
    "photo_strength": lambda row: [row["photo_strength"] or "none (clean PDF)"],
    "layout": lambda row: [row["layout"]],
    "edge_case": lambda row: row["edge_cases"] or ["none"],
    "pages": lambda row: ["1 page" if row["pages"] == 1 else "2+ pages"],
}


def breakdowns(rows: list[dict[str, Any]]) -> dict[str, dict[str, dict[str, Any]]]:
    rows = [row for row in rows if not is_pending(row)]
    result: dict[str, dict[str, dict[str, Any]]] = {}
    for name, key in BREAKDOWNS.items():
        result[name] = {}
        for value, subset in group_by(rows, key).items():
            s = summarize(subset)
            result[name][value] = {
                "documents": s["documents"],
                "field_accuracy": s["field_accuracy"],
                "fully_correct_share": s["fully_correct_share"],
                "line_f1": s["line_items"]["f1"],
                "latency_p50_s": s["latency_s"]["p50"],
                "cost_per_document_usd": s["cost_usd"]["per_document"],
            }
    return result
