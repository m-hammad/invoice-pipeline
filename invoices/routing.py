"""Routing: auto-approve an invoice, or send it to a person.

An invoice is auto-approved only when
  1. the extraction succeeded,
  2. every validation check passed (or didn't apply),
  3. the calibration file was made for the extractor in use,
  4. the document has text (a text layer or OCR) to check the values against,
  5. every field's signal pattern has enough examples on `dev` to judge it, and
  6. every field's confidence is at least the threshold chosen on `dev`.
Anything else goes to review, with the reasons listed for the reviewer. Missing evidence (no
text, a pattern dev hasn't seen enough) sends an invoice to review; it is never confidence.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from invoices.confidence import ConfidenceTables, DocumentSignals
from invoices.validation import Validation

AUTO_APPROVED = "auto_approved"
NEEDS_REVIEW = "needs_review"
# The settings that change an extractor's error pattern; a calibration only fits these.
IDENTITY_KEYS = ("extractor", "model", "effort", "prompt_version")


def extractor_identity(info: dict[str, Any]) -> dict[str, Any]:
    return {key: info.get(key) for key in IDENTITY_KEYS if info.get(key) is not None}


@dataclass
class Calibration:
    extractor: dict[str, Any]
    tables: ConfidenceTables
    threshold: float | None
    target_field_error_rate: float
    built_from: dict[str, Any] = field(default_factory=dict)

    def fits(self, extractor_info: dict[str, Any]) -> bool:
        return extractor_identity(extractor_info) == extractor_identity(self.extractor)

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "extractor": self.extractor,
            "threshold": self.threshold,
            "target_field_error_rate": self.target_field_error_rate,
            "built_from": self.built_from,
            "tables": self.tables.to_dict(),
        }
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> Calibration | None:
        if not path.exists():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls(
            extractor=data["extractor"],
            tables=ConfidenceTables.from_dict(data["tables"]),
            threshold=data["threshold"],
            target_field_error_rate=data["target_field_error_rate"],
            built_from=data.get("built_from", {}),
        )


@dataclass
class Decision:
    status: str
    reasons: list[str]
    field_confidence: dict[str, float | None]

    @property
    def min_confidence(self) -> float | None:
        values = list(self.field_confidence.values())
        return None if not values or None in values else min(v for v in values if v is not None)


def hard_reasons(
    validation: Validation | None,
    extraction_error: str | None,
    signals: DocumentSignals | None = None,
) -> list[str]:
    """Reasons that send an invoice to review whatever the confidence."""
    if extraction_error:
        return [f"extraction failed: {extraction_error}"]
    assert validation is not None
    reasons = [
        f"check failed: {c.name}" + (f" ({c.message})" if c.message else "")
        for c in validation.failed
    ]
    if signals is not None and signals.source == "none":
        reasons.append("no text to check the values against (no text layer and no OCR text)")
    return reasons


def decide(
    *,
    validation: Validation | None,
    signals: DocumentSignals | None,
    calibration: Calibration | None,
    extractor_info: dict[str, Any],
    extraction_error: str | None = None,
) -> Decision:
    reasons = hard_reasons(validation, extraction_error, signals)
    confidences: dict[str, float | None] = {}
    if calibration is None:
        reasons.append("no calibration file: every invoice is reviewed")
    elif not calibration.fits(extractor_info):
        reasons.append("the calibration was made for another extractor setting")
    elif signals is not None:
        confidences = calibration.tables.field_confidences(signals)
        unknown = sorted(n for n, c in confidences.items() if c is None)
        if unknown:
            reasons.append(f"too few dev examples to judge: {', '.join(unknown)}")
        if calibration.threshold is None:
            reasons.append("no threshold met the error target on dev")
        else:
            threshold = calibration.threshold
            low = sorted(n for n, c in confidences.items() if c is not None and c < threshold)
            if low:
                reasons.append(f"low confidence: {', '.join(low)}")
    status = NEEDS_REVIEW if reasons else AUTO_APPROVED
    rounded = {k: None if v is None else round(v, 4) for k, v in confidences.items()}
    return Decision(status, reasons, rounded)
