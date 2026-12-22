"""reports/phase5/comparison.md: Claude vs the local model on the same documents."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from invoices.evaluation.compare_runs import compare_runs, load_metrics
from invoices.evaluation.metrics import require_finished
from invoices.evaluation.report import num, pct, table

PRIVACY = [
    [
        "Where the document goes",
        "Anthropic's API (sent over HTTPS)",
        "Nowhere: OCR and model run on this machine",
    ],
    [
        "Data retention",
        "Per the API's data policy for the account",
        "Only what this project stores (uploads volume, database)",
    ],
    ["Needs internet", "Yes", "Only to download the model once"],
    [
        "Cost per document",
        "Measured from token usage and config/prices.toml",
        "No API cost (electricity and hardware not counted)",
    ],
]


CLOSE = 0.02  # the local model is "close" when its field accuracy is within 2 points of Claude's
KINDS = {"clean_pdf": "clean PDFs", "photo": "photos"}


def _accuracy(payload: dict[str, Any], kind: str) -> float | None:
    return payload["breakdowns"]["kind"].get(kind, {}).get("field_accuracy")


def recommendation(claude: dict[str, Any], local: dict[str, Any]) -> list[str]:
    """Which kind of client each option suits, worded from the two runs' numbers only."""
    near, behind, detail = [], [], []
    for kind, label in KINDS.items():
        c, lo = _accuracy(claude, kind), _accuracy(local, kind)
        if c is None or lo is None:
            continue
        (near if lo >= c - CLOSE else behind).append(label)
        detail.append(f"{label} {pct(lo)} against Claude's {pct(c)}")
    cost = num(claude["metrics"]["cost_usd"]["per_document"], "${:.4f}")
    if claude["run"]["extractor"].get("billing"):
        cost += " (API-equivalent)"
    machine = (local["run"].get("machine") or {}).get("processor") or "this machine"
    local_fit = "whose invoices must stay on their own servers"
    if near and behind:
        local_fit += f" and arrive mostly as {' and '.join(near)}"
    elif behind:
        local_fit += ", and who accept that more invoices go to a person"
    claude_fit = "that can send invoices to a hosted service"
    claude_fit += (
        f" and receive {' and '.join(behind)}: Claude was clearly more accurate there"
        if behind
        else ": accuracy was close, so Claude's case is no model server to run, not accuracy"
    )
    return [
        "## Recommendation",
        "",
        'Worded from the numbers above. "Close" means the local model\'s field accuracy was '
        f"within {CLOSE * 100:.0f} points of Claude's.",
        "",
        f"- **Claude** suits clients {claude_fit}. About {cost} per invoice and "
        f"{num(claude['metrics']['latency_s']['p50'], '{:.1f}')} s each (p50).",
        f"- **The local model** suits clients {local_fit}. Field accuracy: "
        f"{'; '.join(detail) or 'n/a'}. No API cost; "
        f"{num(local['metrics']['latency_s']['p50'], '{:.1f}')} s per invoice (p50) on {machine}.",
        "",
    ]


def comparison_report(claude_dir: Path, local_dir: Path) -> str:
    runs = [claude_dir, local_dir]
    for run in runs:
        require_finished(run, load_metrics(run)["metrics"].get("pending", 0))
    lines = [compare_runs(runs, "Phase 5: Claude vs a local model"), "## By document kind", ""]
    rows = []
    for run in runs:
        payload = load_metrics(run)
        name = payload["run"]["extractor"]["extractor"]
        for kind, g in payload["breakdowns"]["kind"].items():
            rows.append(
                [
                    name,
                    kind,
                    str(g["documents"]),
                    pct(g["field_accuracy"]),
                    pct(g["fully_correct_share"]),
                    pct(g["line_f1"]),
                    num(g["latency_p50_s"]),
                ]
            )
    lines += [
        table(
            [
                "Extractor",
                "Kind",
                "Docs",
                "Field acc.",
                "Fully correct",
                "Line F1",
                "p50 latency (s)",
            ],
            rows,
        ),
        "",
    ]
    machine = load_metrics(local_dir)["run"].get("machine") or {}
    if machine:
        lines += [
            f"Local-model latency was measured on {machine.get('processor') or 'this CPU'} "
            f"({machine.get('cpus')} logical CPUs, {machine.get('platform')}), without a "
            "GPU. Claude latency includes the network round trip.",
            "",
        ]
    lines += [
        "## Privacy and running costs",
        "",
        table(["", "Claude (hosted)", "Local model (Ollama)"], PRIVACY),
        "",
    ]
    lines += recommendation(load_metrics(claude_dir), load_metrics(local_dir))
    return "\n".join(lines)
