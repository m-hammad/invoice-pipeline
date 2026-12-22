"""Hand-made "recorded" responses for the CI fixture, in the Messages API's shape.

They are clearly marked `"mock": true` and carry zero usage, so they never produce a cost or
latency figure. They exist to exercise the replay path, the scoring and the failure handling in
CI. Real recordings replace them with `invoices evaluate --extractor claude --record ...` once
paid calls are approved.

Variants by position: exact answer, wrong total, missing last line, refusal, cut-off answer.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

from invoices.documents import SourceDocument
from invoices.synth.generate import load_records

VARIANTS = ("exact", "wrong_total", "missing_line", "refusal", "max_tokens")
ZERO_USAGE = {
    "input_tokens": 0,
    "output_tokens": 0,
    "cache_creation_input_tokens": 0,
    "cache_read_input_tokens": 0,
}


def mock_body(answer: dict[str, Any] | None, variant: str, model: str) -> dict[str, Any]:
    body: dict[str, Any] = {
        "id": f"msg_mock_{variant}",
        "type": "message",
        "role": "assistant",
        "model": model,
        "stop_sequence": None,
        "usage": ZERO_USAGE,
    }
    if variant == "refusal":
        return {
            **body,
            "content": [],
            "stop_reason": "refusal",
            "stop_details": {"type": "refusal", "category": None},
        }
    text = json.dumps(answer)
    if variant == "max_tokens":
        return {
            **body,
            "content": [{"type": "text", "text": text[: len(text) // 2]}],
            "stop_reason": "max_tokens",
        }
    return {**body, "content": [{"type": "text", "text": text}], "stop_reason": "end_turn"}


def write_mock_recordings(dataset_dir: Path, recordings_dir: Path, model: str) -> list[str]:
    recordings_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for i, record in enumerate(load_records(dataset_dir)):
        variant = VARIANTS[i % len(VARIANTS)]
        answer = record.invoice.to_extracted().model_dump()
        if variant == "wrong_total":
            answer["total"] = float(Decimal(str(answer["total"])) + Decimal("100"))
        elif variant == "missing_line" and len(answer["line_items"]) > 1:
            answer["line_items"] = answer["line_items"][:-1]
        doc = SourceDocument.from_path(dataset_dir / record.file, record.doc_id)
        recording = {
            "doc_sha256": doc.sha256,
            "extractor": "claude",
            "model": model,
            "mock": True,
            "variant": variant,
            "note": "Hand-made test response for CI, not real model output.",
            "latency_s": 0.0,
            "response": mock_body(answer, variant, model),
        }
        path = recordings_dir / f"{doc.sha256}.json"
        path.write_text(json.dumps(recording, indent=1), encoding="utf-8")
        written.append(f"{record.doc_id}: {variant}")
    return written
