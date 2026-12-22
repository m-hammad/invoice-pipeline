"""Replays recorded Claude responses (by the document's SHA-256), with no model and no cost.

Tests, CI and demos use it, so they never make a paid call. The recorded body goes through the
same `interpret` function as a live response.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from invoices.documents import SourceDocument
from invoices.extractors.base import ExtractionResult
from invoices.extractors.claude import interpret, parse_recorded
from invoices.extractors.pricing import load_prices


class ReplayExtractor:
    name = "replay"

    def __init__(self, recordings_dir: Path, prices_path: Path) -> None:
        self.recordings_dir = recordings_dir
        self.prices = load_prices(prices_path)

    def info(self) -> dict[str, Any]:
        return {"extractor": self.name, "recordings": self.recordings_dir.as_posix()}

    def extract(self, doc: SourceDocument) -> ExtractionResult:
        path = self.recordings_dir / f"{doc.sha256}.json"
        if not path.exists():
            return ExtractionResult.failure("no_recording", "no recorded response for this file")
        recording = json.loads(path.read_text(encoding="utf-8"))
        body = recording["response"]
        result = interpret(
            body,
            latency_s=float(recording.get("latency_s") or 0.0),
            requested_model=recording.get("model") or body.get("model") or "unknown",
            prices=self.prices,
            parse=lambda: parse_recorded(body),
        )
        result.details["recorded"] = True
        result.details["mock"] = bool(recording.get("mock"))
        return result
