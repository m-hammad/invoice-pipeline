"""Run an extractor over a data set split and save every prediction.

Output folder (one per run, e.g. reports/phase2/claude-low-dev50/):
  run.json            settings, data set fingerprint, document count
  predictions.jsonl   one line per document: the extraction, its scoring, latency, usage, cost

Lines are written as documents finish, so an interrupted run resumes where it stopped (documents
that failed with a temporary error are tried again). A cost limit stops a paid run early.
"""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from invoices.documents import SourceDocument, UnreadableDocumentError
from invoices.evaluation.compare import compare
from invoices.evaluation.injection import injection_followed
from invoices.evaluation.metrics import is_pending
from invoices.extractors.base import ExtractionResult, Extractor, TransientExtractionError
from invoices.normalize import normalize_invoice
from invoices.schema import DocumentRecord, Invoice

log = logging.getLogger(__name__)
PREDICTIONS = "predictions.jsonl"


class RunMismatchError(RuntimeError):
    pass


def score_row(record: DocumentRecord, result: ExtractionResult) -> dict[str, Any]:
    """One predictions.jsonl line. A failed extraction is scored as an empty one."""
    predicted = normalize_invoice(result.extracted) if result.ok and result.extracted else Invoice()
    comparison = compare(record.invoice, predicted)
    return {
        "doc_id": record.doc_id,
        "split": record.split,
        "kind": record.kind,
        "layout": record.layout,
        "photo_strength": record.photo_strength,
        "edge_cases": record.edge_cases,
        "pages": record.pages,
        "ok": result.ok,
        "error_kind": result.error_kind,
        "error": result.error,
        "latency_s": round(result.latency_s, 3),
        "cost_usd": round(result.cost_usd, 6),
        "model": result.model,
        "usage": result.usage,
        "details": result.details,
        "extracted": result.extracted.model_dump() if result.extracted else None,
        "comparison": comparison.to_dict(),
        "injection_followed": (
            injection_followed(record.invoice, predicted)
            if "prompt_injection" in record.edge_cases and result.ok
            else None
        ),
    }


def extract_one(extractor: Extractor, record: DocumentRecord, dataset_dir: Path) -> dict[str, Any]:
    try:
        doc = SourceDocument.from_path(dataset_dir / record.file, doc_id=record.doc_id)
        result = extractor.extract(doc)
    except TransientExtractionError as exc:
        result = ExtractionResult.failure("transient", str(exc))
    except UnreadableDocumentError as exc:
        result = ExtractionResult.failure("unreadable", str(exc))
    return score_row(record, result)


def read_rows(out_dir: Path) -> list[dict[str, Any]]:
    path = out_dir / PREDICTIONS
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


# What must match for a run folder to be continued (the limit may grow: dev10 -> dev50).
RESUME_KEYS = {
    "extractor": "extractor setting",
    "dataset_fingerprint": "data set (it was generated again)",
    "split": "split",
}


def latest_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The last line per document (a resumed run may have retried some)."""
    latest: dict[str, dict[str, Any]] = {}
    for row in rows:
        latest[row["doc_id"]] = row
    return [latest[key] for key in sorted(latest)]


def run_evaluation(
    extractor: Extractor,
    records: list[DocumentRecord],
    dataset_dir: Path,
    out_dir: Path,
    *,
    run_info: dict[str, Any],
    workers: int = 1,
    resume: bool = True,
    max_cost_usd: float | None = None,
    progress: Callable[[int, int, float], None] | None = None,
) -> dict[str, Any]:
    """Extract every record not yet done; returns a summary of the run (not the metrics)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    info = {**run_info, "extractor": extractor.info(), "n_documents": len(records)}
    run_path = out_dir / "run.json"
    if resume and run_path.exists():
        previous = json.loads(run_path.read_text(encoding="utf-8"))
        for key, what in RESUME_KEYS.items():  # a folder holds one run: never mix two
            if previous.get(key) != info.get(key):
                raise RunMismatchError(
                    f"{out_dir} holds a run with another {what}. Use another --out folder, "
                    "or --no-resume to start this one again."
                )
    if not resume:
        (out_dir / PREDICTIONS).unlink(missing_ok=True)
    info["started_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    run_path.write_text(json.dumps(info, indent=2), encoding="utf-8")

    done = {row["doc_id"]: row for row in latest_rows(read_rows(out_dir))}
    todo = [r for r in records if r.doc_id not in done or is_pending(done[r.doc_id])]
    spent = sum(row["cost_usd"] for row in done.values())
    lock = threading.Lock()
    finished = len(records) - len(todo)
    waiting = 0  # tried now, but stopped by a temporary error: not done
    stopped_for_cost = False

    with (
        (out_dir / PREDICTIONS).open("a", encoding="utf-8") as handle,
        ThreadPoolExecutor(max_workers=max(workers, 1)) as pool,
    ):
        pending: set[Future] = set()
        queue = list(todo)
        while queue or pending:
            while queue and len(pending) < max(workers, 1):
                if max_cost_usd is not None and spent >= max_cost_usd:
                    stopped_for_cost = True
                    queue.clear()
                    break
                pending.add(pool.submit(extract_one, extractor, queue.pop(0), dataset_dir))
            if not pending:
                break
            completed, pending = wait(pending, return_when=FIRST_COMPLETED)
            for future in completed:
                row = future.result()
                with lock:
                    handle.write(json.dumps(row) + "\n")
                    handle.flush()
                    spent += row["cost_usd"]
                    finished += 1
                    waiting += is_pending(row)
                if progress:
                    progress(finished, len(records), spent)
    summary = {
        "documents": len(records),
        "done": finished - waiting,
        "cost_usd": round(spent, 4),
        "stopped_for_cost": stopped_for_cost,
    }
    if stopped_for_cost:
        log.warning("Stopped early: the cost limit of $%.2f was reached.", max_cost_usd)
    return summary
