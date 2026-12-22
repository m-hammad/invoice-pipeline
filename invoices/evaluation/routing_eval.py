"""Phase 3 on a run's predictions: build the confidence tables and choose the threshold on
`dev` (`invoices calibrate`), then measure routing on `test` (`invoices route-report`).

"Field error rate among auto-approved invoices" = wrong fields / scored fields over the
invoices that would be auto-approved (scored as in compare.py). The rate over all 14 fields,
counting correctly empty ones as right, is reported too; it is lower.
"""

from __future__ import annotations

import csv
import json
import math
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from invoices.confidence import ConfidenceTables, DocText, DocumentSignals, document_signals
from invoices.config import Settings
from invoices.documents import SourceDocument
from invoices.evaluation.metrics import count_waiting, require_finished
from invoices.evaluation.report import pct, table
from invoices.evaluation.runner import latest_rows, read_rows
from invoices.normalize import normalize_invoice
from invoices.routing import Calibration, Decision, decide, extractor_identity, hard_reasons
from invoices.schema import ROUTED_FIELDS, DocumentRecord, ExtractedInvoice
from invoices.validation import Validation, duplicate_key, validate

TextFor = Callable[[DocumentRecord], DocText]


@dataclass
class Prepared:
    row: dict[str, Any]
    record: DocumentRecord
    validation: Validation | None
    signals: DocumentSignals | None
    hard: list[str]

    @property
    def marks(self) -> dict[str, bool | None]:
        return self.row["comparison"]["fields"]


def ocr_text_for(settings: Settings) -> TextFor:
    from invoices.ocr import cached_document_text

    def text_for(record: DocumentRecord) -> DocText:
        doc = SourceDocument.from_path(settings.dataset_dir / record.file, record.doc_id)
        text = cached_document_text(
            doc,
            settings.ocr_cache_dir,
            lang=settings.ocr_lang,
            dpi=settings.ocr_dpi,
            command=settings.tesseract_cmd,
        )
        return DocText(text.text, text.source)

    return text_for


def prepare(
    run_dir: Path, records: list[DocumentRecord], settings: Settings, text_for: TextFor
) -> tuple[dict[str, Any], list[Prepared]]:
    info = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    by_id = {r.doc_id: r for r in records}
    rows = [row for row in latest_rows(read_rows(run_dir)) if row["doc_id"] in by_id]
    require_finished(run_dir, count_waiting(info, records, rows))
    known: set[tuple[str, str]] = set()
    prepared = []
    for row in rows:  # sorted by doc_id: the order invoices "arrived" in
        record = by_id[row["doc_id"]]
        if not row["ok"]:
            prepared.append(
                Prepared(row, record, None, None, hard_reasons(None, row["error_kind"] or "error"))
            )
            continue
        invoice = normalize_invoice(ExtractedInvoice.model_validate(row["extracted"]))
        validation = validate(invoice, tolerance=settings.amount_tolerance, known_invoices=known)
        if invoice.supplier_name and invoice.invoice_number:
            known.add(duplicate_key(invoice))
        signals = document_signals(
            invoice, validation, text_for(record), settings.text_match_min_score
        )
        hard = hard_reasons(validation, None, signals)
        prepared.append(Prepared(row, record, validation, signals, hard))
    return info, prepared


def observations(items: list[Prepared]) -> list[tuple[str, str, bool]]:
    """(field, cell, right?) for every field of every successful extraction. A field left
    empty when the truth is empty counts as right here: that is a correct answer too."""
    out = []
    for item in items:
        if item.signals is None:
            continue
        for name in ROUTED_FIELDS:
            mark = item.marks.get(name)
            out.append((name, item.signals.cell(name), mark is not False))
    return out


def wilson_upper(errors: int, n: int, z: float = 1.96) -> float | None:
    if n == 0:
        return None
    p = errors / n
    centre = p + z * z / (2 * n)
    margin = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return min(1.0, (centre + margin) / (1 + z * z / n))


def routing_stats(items: list[Prepared], approved: list[Prepared]) -> dict[str, Any]:
    scored = sum(1 for p in approved for m in p.marks.values() if m is not None)
    wrong = sum(1 for p in approved for m in p.marks.values() if m is False)
    all_fields = len(ROUTED_FIELDS) * len(approved)
    return {
        "documents": len(items),
        "auto_approved": len(approved),
        "auto_share": len(approved) / len(items) if items else None,
        "fields_scored": scored,
        "fields_wrong": wrong,
        "error_rate": wrong / scored if scored else None,
        "error_rate_upper95": wilson_upper(wrong, scored),
        "error_rate_all_fields": wrong / all_fields if all_fields else None,
        "invoices_with_errors": sum(1 for p in approved if False in p.marks.values()),
    }


def min_confidences(items: list[Prepared], tables: ConfidenceTables) -> list[float | None]:
    """Each invoice's lowest field confidence; None when no threshold can auto-approve it (a
    hard reason, or a field whose pattern has too few dev examples)."""
    out: list[float | None] = []
    for p in items:
        if p.hard or p.signals is None:
            out.append(None)
            continue
        values = list(tables.field_confidences(p.signals).values())
        out.append(None if None in values else min(v for v in values if v is not None))
    return out


def sweep(items: list[Prepared], tables: ConfidenceTables) -> list[dict[str, Any]]:
    confidences = min_confidences(items, tables)
    points = []
    for threshold in sorted({c for c in confidences if c is not None}):
        approved = [
            p for p, c in zip(items, confidences, strict=True) if c is not None and c >= threshold
        ]
        points.append({"threshold": threshold, **routing_stats(items, approved)})
    return points


def choose(points: list[dict[str, Any]], target: float) -> dict[str, Any] | None:
    """The lowest threshold (the most automation) whose error rate meets the target."""
    meeting = [p for p in points if p["error_rate"] is not None and p["error_rate"] <= target]
    return min(meeting, key=lambda p: p["threshold"]) if meeting else None


def chart(
    points: list[dict[str, Any]],
    chosen: dict[str, Any] | None,
    target: float,
    path: Path,
    title: str,
) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    ink, muted, series, accent = "#1f2328", "#6e7781", "#2f6db5", "#b5472f"
    xs = [p["auto_share"] * 100 for p in points if p["error_rate"] is not None]
    ys = [p["error_rate"] * 100 for p in points if p["error_rate"] is not None]
    fig, ax = plt.subplots(figsize=(7.2, 4.2), dpi=150)
    ax.plot(xs, ys, color=series, linewidth=2, marker="o", markersize=4, zorder=3)
    ax.axhline(target * 100, color=muted, linewidth=1.2, linestyle="--", zorder=2)
    ax.text(1, target * 100, f" target {target * 100:.0f}%", color=muted, va="bottom", fontsize=9)
    if chosen:
        cx, cy = chosen["auto_share"] * 100, chosen["error_rate"] * 100
        ax.scatter([cx], [cy], s=90, color=accent, zorder=4, edgecolor="white", linewidth=2)
        ax.annotate(
            f"chosen: threshold {chosen['threshold']:.3f}\n{cx:.0f}% auto-approved, "
            f"{cy:.2f}% fields wrong",
            (cx, cy),
            textcoords="offset points",
            xytext=(-10, 18),
            ha="right",
            fontsize=9,
            color=ink,
        )
    ax.set_xlabel("Invoices auto-approved (%)", color=ink)
    ax.set_ylabel("Fields wrong among auto-approved (%)", color=ink)
    ax.set_title(title, color=ink, fontsize=11, loc="left")
    ax.set_xlim(0, 100)
    ax.set_ylim(bottom=0)
    ax.grid(True, color="#d8dee4", linewidth=0.6)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(muted)
    ax.tick_params(colors=muted)
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path)
    plt.close(fig)


def review_reasons(decisions: list[Decision]) -> Counter[str]:
    counts: Counter[str] = Counter()
    for d in decisions:
        for reason in d.reasons:
            counts[
                reason.split(" (")[0]
                if reason.startswith("check failed")
                else "low confidence"
                if reason.startswith("low confidence")
                else "too few dev examples to judge a field"
                if reason.startswith("too few dev examples")
                else reason
            ] += 1
    return counts


def calibrate(
    run_dir: Path,
    records: list[DocumentRecord],
    settings: Settings,
    out_dir: Path,
    text_for: TextFor,
) -> dict[str, Any]:
    info, items = prepare(run_dir, records, settings, text_for)
    if info["split"] != "dev":
        raise ValueError("Calibrate on a dev run only: thresholds are never tuned on test.")
    tables = ConfidenceTables.fit(observations(items))
    points = sweep(items, tables)
    chosen = choose(points, settings.target_field_error_rate)
    calibration = Calibration(
        extractor=extractor_identity(info["extractor"]),
        tables=tables,
        threshold=chosen["threshold"] if chosen else None,
        target_field_error_rate=settings.target_field_error_rate,
        built_from={
            "run": run_dir.as_posix(),
            "split": info["split"],
            "dataset_fingerprint": info.get("dataset_fingerprint"),
            "documents": len(items),
            "created": datetime.now(UTC).isoformat(timespec="seconds"),
        },
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    calibration.save(out_dir / "calibration.json")
    with (out_dir / "threshold-sweep.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(points[0]) if points else ["threshold"])
        writer.writeheader()
        writer.writerows(points)
    chart(
        points,
        chosen,
        settings.target_field_error_rate,
        out_dir / "threshold.png",
        "Auto-approval vs field errors on dev (one point per threshold)",
    )
    decisions = [
        decide(
            validation=p.validation,
            signals=p.signals,
            calibration=calibration,
            extractor_info=info["extractor"],
            extraction_error=None if p.row["ok"] else p.row["error_kind"],
        )
        for p in items
    ]
    (out_dir / "calibration.md").write_text(
        calibration_report(info, calibration, chosen, items, decisions, run_dir), encoding="utf-8"
    )
    return {"chosen": chosen, "points": len(points)}


def calibration_report(
    info: dict[str, Any],
    calibration: Calibration,
    chosen: dict[str, Any] | None,
    items: list[Prepared],
    decisions: list[Decision],
    run_dir: Path,
) -> str:
    target = calibration.target_field_error_rate
    lines = [
        "# Phase 3: confidence calibration and threshold (dev)",
        "",
        f"Generated by `invoices calibrate` from `{run_dir.as_posix()}` "
        f"({info['extractor'].get('extractor')}, split `dev`, {len(items)} documents, data set "
        f"`{info.get('dataset_fingerprint')}`).",
        "",
        "Confidence comes from signals outside the model (does the value appear in the "
        "document text, do the checks on it pass, text layer or OCR), turned into the share "
        "of fields that were right with the same signals on dev. The threshold is the lowest "
        f"one whose field error rate among auto-approved invoices is at most {pct(target)}.",
        "",
        "These dev numbers are in-sample (tables and threshold were fitted on the same "
        "documents). The honest figure is the test run: `reports/phase3/test-routing.md`.",
        "",
    ]
    if chosen is None:
        lines += [
            f"**No threshold met the {pct(target)} target on dev: every invoice goes to review.**",
            "",
        ]
    else:
        lines += [
            table(
                ["Result on dev", "Value"],
                [
                    ["Threshold (minimum field confidence)", f"{chosen['threshold']:.4f}"],
                    [
                        "Invoices auto-approved",
                        f"{pct(chosen['auto_share'])} "
                        f"({chosen['auto_approved']}/{chosen['documents']})",
                    ],
                    [
                        "Field error rate among auto-approved (scored fields)",
                        f"{pct(chosen['error_rate'], 2)} ({chosen['fields_wrong']}/"
                        f"{chosen['fields_scored']}), 95% upper bound "
                        f"{pct(chosen['error_rate_upper95'], 2)}",
                    ],
                    ["Same over all 14 fields", pct(chosen["error_rate_all_fields"], 2)],
                    [
                        "Auto-approved invoices with any wrong field",
                        str(chosen["invoices_with_errors"]),
                    ],
                ],
            ),
            "",
        ]
    lines += ["![Threshold trade-off](threshold.png)", "", "## Why invoices go to review (dev)", ""]
    reasons = review_reasons(decisions)
    lines += [table(["Reason", "Invoices"], [[r, str(n)] for r, n in reasons.most_common()]), ""]
    lines += [
        "## Confidence table",
        "",
        "Cell = text source | value found in text | checks on the field. "
        "n = fields with that pattern on dev.",
        "",
    ]
    rows = []
    for group, cells in calibration.tables.to_dict()["cells"].items():
        for key, cell in cells.items():
            rows.append(
                [
                    group,
                    key,
                    str(cell["n"]),
                    pct(cell["correct"] / cell["n"]),
                    "too few" if cell["confidence"] is None else f"{cell['confidence']:.3f}",
                ]
            )
    lines += [table(["Group", "Cell", "n", "Right", "Confidence"], rows), ""]
    lines += ["Every threshold tried is in `threshold-sweep.csv`.", ""]
    return "\n".join(lines)


def route_report(
    run_dir: Path,
    records: list[DocumentRecord],
    settings: Settings,
    calibration: Calibration,
    out_path: Path,
    text_for: TextFor,
) -> dict[str, Any]:
    info, items = prepare(run_dir, records, settings, text_for)
    decisions = [
        decide(
            validation=p.validation,
            signals=p.signals,
            calibration=calibration,
            extractor_info=info["extractor"],
            extraction_error=None if p.row["ok"] else p.row["error_kind"],
        )
        for p in items
    ]
    approved = [p for p, d in zip(items, decisions, strict=True) if d.status == "auto_approved"]
    stats = routing_stats(items, approved)
    lines = [
        f"# Phase 3: routing on `{info['split']}`",
        "",
        f"Generated by `invoices route-report` from `{run_dir.as_posix()}` with "
        f"`{settings.calibration_path.name}` (threshold "
        f"{calibration.threshold if calibration.threshold is not None else 'none'}, chosen on "
        f"dev from `{calibration.built_from.get('run')}`). Nothing here was tuned on this split.",
        "",
        table(
            ["Metric", "Value"],
            [
                [
                    "Invoices auto-approved",
                    f"{pct(stats['auto_share'])} ({stats['auto_approved']}/{stats['documents']})",
                ],
                [
                    "Field error rate among auto-approved (scored fields)",
                    f"{pct(stats['error_rate'], 2)} "
                    f"({stats['fields_wrong']}/{stats['fields_scored']}), "
                    f"95% upper bound {pct(stats['error_rate_upper95'], 2)}",
                ],
                ["Same over all 14 fields", pct(stats["error_rate_all_fields"], 2)],
                ["Target", pct(calibration.target_field_error_rate)],
                ["Auto-approved invoices with any wrong field", str(stats["invoices_with_errors"])],
            ],
        ),
        "",
        "## By document kind",
        "",
    ]
    kind_rows = []
    for kind in ("clean_pdf", "photo"):
        subset = [p for p in items if p.record.kind == kind]
        sub_ok = [p for p in approved if p.record.kind == kind]
        s = routing_stats(subset, sub_ok)
        kind_rows.append([kind, str(s["documents"]), pct(s["auto_share"]), pct(s["error_rate"], 2)])
    lines += [
        table(["Kind", "Docs", "Auto-approved", "Field error rate (auto-approved)"], kind_rows),
        "",
        "## Edge cases",
        "",
    ]
    edge_rows = []
    for case in (
        "math_error",
        "missing_tax_ids",
        "handwritten_note",
        "prompt_injection",
        "duplicate",
    ):
        subset = [p for p in items if case in p.record.edge_cases]
        auto = [p for p in subset if p in approved]
        edge_rows.append(
            [
                case,
                str(len(subset)),
                str(len(auto)),
                str(sum(1 for p in auto if False in p.marks.values())),
            ]
        )
    lines += [
        table(
            ["Edge case", "Docs", "Auto-approved", "Auto-approved with a wrong field"], edge_rows
        ),
        "",
        "## Why invoices go to review",
        "",
    ]
    lines += [
        table(
            ["Reason", "Invoices"],
            [[r, str(n)] for r, n in review_reasons(decisions).most_common()],
        ),
        "",
    ]
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines), encoding="utf-8")
    (out_path.with_suffix(".json")).write_text(json.dumps(stats, indent=2), encoding="utf-8")
    return stats
