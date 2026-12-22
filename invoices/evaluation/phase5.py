"""reports/phase5/comparison.md: Claude vs the local model on the same documents."""

from __future__ import annotations

from pathlib import Path

from invoices.evaluation.compare_runs import compare_runs, load_metrics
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


def comparison_report(claude_dir: Path, local_dir: Path) -> str:
    runs = [claude_dir, local_dir]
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
    return "\n".join(lines)
