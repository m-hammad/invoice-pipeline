"""Per-field confidence from signals outside the model, calibrated on `dev`.

The model's own sense of certainty is not used. Each field gets three signals:

- source:  where the document text came from: the PDF's text layer or OCR.
- in_text: does the extracted value appear in that text? yes / no / na (nothing to look for).
- rule:    did the validation checks that involve this field pass? pass / fail / none.

On `dev`, every (field group, source, in_text, rule) cell gets the share of fields that were
right in it. That share, smoothed toward the group's overall accuracy when a cell has few
examples, is the confidence. It is a lookup table anyone can read, not a model.

A cell with fewer than MIN_CELL_EXAMPLES dev examples has no confidence at all (None): dev says
too little about it, so the field goes to review. Missing evidence never counts as confidence.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from rapidfuzz import fuzz

from invoices.normalize import format_amount, id_key, text_key
from invoices.schema import ROUTED_FIELDS, Invoice
from invoices.validation import Validation

FIELD_GROUPS: dict[str, str] = {
    "supplier_name": "text",
    "supplier_address": "text",
    "supplier_ntn": "id",
    "supplier_strn": "id",
    "supplier_tax_id": "id",
    "invoice_number": "id",
    "invoice_date": "date",
    "due_date": "date",
    "currency": "currency",
    "subtotal": "amount",
    "tax": "amount",
    "discount": "amount",
    "total": "amount",
    "line_items": "lines",
}
SMOOTHING = 2.0  # pseudo-examples pulling a cell toward its group's overall accuracy
MIN_CELL_EXAMPLES = 5  # fewer dev examples than this: no confidence, the field goes to review
DATE_FORMATS = (
    "%Y-%m-%d",
    "%d/%m/%Y",
    "%d-%m-%Y",
    "%d.%m.%Y",
    "%d/%m/%y",
    "%d %B %Y",
    "%d %b %Y",
    "%B %d, %Y",
    "%b %d, %Y",
    "%d-%b-%Y",
    "%d-%b-%y",
    "%d %b, %Y",
    "%d %B, %Y",
)
CURRENCY_WORDS = {"PKR": ("pkr", "rs", "rupee", "₨"), "USD": ("usd", "$", "us dollar")}


# --- Looking for a value in the document text -----------------------------------------------------


@dataclass
class DocText:
    raw: str
    source: str  # text_layer, ocr or none

    def __post_init__(self) -> None:
        if not self.raw.strip():
            self.source = "none"  # no text at all: nothing to check the values against
        lowered = self.raw.lower()
        self.words = re.sub(r"\s+", " ", lowered)
        # "1, 24,560 .80" (OCR spacing) -> "1,24,560.80"
        joined = re.sub(r"(?<=\d)\s+(?=[.,]\d)", "", self.words)
        self.numbers = re.sub(r"(?<=\d[.,])\s+(?=\d)", "", joined)
        self.key = text_key(self.raw)
        self.id_lines = id_lines(self.raw)


def contains_number(haystack: str, needle: str) -> bool:
    """`needle` occurs in `haystack` as a whole number or date: "1,24,560" is not found in
    "1,24,560.80", and "4 june 2025" is not found in "14 june 2025"."""
    pattern = rf"(?<!\d)(?<!\d[.,]){re.escape(needle)}(?!\d|[.,]\d)"
    return re.search(pattern, haystack) is not None


def id_lines(raw: str) -> list[list[str]]:
    """Each line's words as ID keys. ':' and '#' split words too ("No:INV-7" -> NO, INV7)."""
    return [
        [key for key in (id_key(word) for word in re.split(r"[\s:#]+", line)) if key]
        for line in raw.splitlines()
    ]


def contains_id(lines: list[list[str]], key: str) -> bool:
    """`key` is a whole word, or whole neighbouring words on one line (OCR can split an ID:
    "1234567 - 8"). So "0000123" is not found in "Tel: 021-0000 123"."""
    for words in lines:
        for start in range(len(words)):
            joined = ""
            for word in words[start:]:
                joined += word
                if joined == key:
                    return True
                if not key.startswith(joined):
                    break
    return False


def amount_variants(value: Decimal) -> set[str]:
    value = abs(value)
    variants = {format_amount(value, style) for style in ("plain", "grouped", "lakh")}
    if value == value.to_integral_value():
        variants |= {v[:-3] for v in variants}  # without ".00"
    return variants


def date_variants(value: date) -> set[str]:
    out = set()
    for fmt in DATE_FORMATS:
        text = value.strftime(fmt).lower()
        out.add(text)
        out.add(re.sub(r"^0(\d)", r"\1", text))  # 04 June 2025 -> 4 june 2025
    day = value.day
    suffix = "th" if 11 <= day <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
    out.add(f"{day}{suffix} {value.strftime('%B %Y').lower()}")
    out |= {v.replace("sep ", "sept ") for v in out if "sep " in v}
    return out


def in_text(name: str, value: Any, text: DocText, min_score: int) -> str:
    if text.source == "none":
        return "na"
    group = FIELD_GROUPS[name]
    if group == "lines":
        if not value:
            return "na"
        amounts = [item.amount for item in value if item.amount is not None]
        if not amounts:
            return "no"
        found = all(
            any(contains_number(text.numbers, v) for v in amount_variants(a)) for a in amounts
        )
        return "yes" if found else "no"
    if value is None or value == "":
        return "na"
    if group == "amount":
        if value == 0:
            return "na"
        variants = amount_variants(value)
        return "yes" if any(contains_number(text.numbers, v) for v in variants) else "no"
    if group == "date":
        variants = date_variants(value)
        return "yes" if any(contains_number(text.words, v) for v in variants) else "no"
    if group == "currency":
        return "yes" if any(w in text.words for w in CURRENCY_WORDS.get(value, ())) else "no"
    if group == "id":
        key = id_key(value)
        return "yes" if key and contains_id(text.id_lines, key) else "no"
    score = fuzz.partial_ratio(text_key(value), text.key)
    return "yes" if score >= min_score else "no"


# --- Signals --------------------------------------------------------------------------------------


@dataclass
class FieldSignals:
    in_text: str
    rule: str


@dataclass
class DocumentSignals:
    source: str
    fields: dict[str, FieldSignals] = field(default_factory=dict)

    def cell(self, name: str) -> str:
        s = self.fields[name]
        return f"{self.source}|{s.in_text}|{s.rule}"

    def to_dict(self) -> dict[str, Any]:
        return {"source": self.source, "fields": {k: asdict(v) for k, v in self.fields.items()}}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DocumentSignals:
        return cls(data["source"], {k: FieldSignals(**v) for k, v in data["fields"].items()})


def document_signals(
    invoice: Invoice, validation: Validation, text: DocText, min_score: int = 90
) -> DocumentSignals:
    signals = DocumentSignals(source=text.source)
    for name in ROUTED_FIELDS:
        signals.fields[name] = FieldSignals(
            in_text=in_text(name, getattr(invoice, name), text, min_score),
            rule=validation.rule_state(name),
        )
    return signals


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 4)


# --- Calibration tables --------------------------------------------------------------------------


@dataclass
class Cell:
    correct: int = 0
    n: int = 0


@dataclass
class ConfidenceTables:
    """group -> cell key -> counts, and each group's overall accuracy."""

    cells: dict[str, dict[str, Cell]] = field(default_factory=dict)
    prior: dict[str, float] = field(default_factory=dict)

    @classmethod
    def fit(cls, observations: list[tuple[str, str, bool]]) -> ConfidenceTables:
        """observations: (field name, cell key, was the field right)."""
        tables = cls()
        totals: dict[str, Cell] = {}
        for name, key, correct in observations:
            group = FIELD_GROUPS[name]
            cell = tables.cells.setdefault(group, {}).setdefault(key, Cell())
            total = totals.setdefault(group, Cell())
            for c in (cell, total):
                c.n += 1
                c.correct += int(correct)
        tables.prior = {g: (t.correct + 1) / (t.n + 2) for g, t in totals.items()}
        return tables

    def confidence(self, name: str, key: str) -> float | None:
        """The field's confidence; None when dev has too few examples of its cell (an
        unseen cell has none)."""
        group = FIELD_GROUPS[name]
        cell = self.cells.get(group, {}).get(key)
        return None if cell is None else self.confidence_for(group, cell)

    def field_confidences(self, signals: DocumentSignals) -> dict[str, float | None]:
        return {name: self.confidence(name, signals.cell(name)) for name in signals.fields}

    def to_dict(self) -> dict[str, Any]:
        return {
            "prior": self.prior,
            "cells": {
                g: {
                    k: {**asdict(c), "confidence": _round(self.confidence_for(g, c))}
                    for k, c in sorted(cells.items())
                }
                for g, cells in sorted(self.cells.items())
            },
        }

    def confidence_for(self, group: str, cell: Cell) -> float | None:
        if cell.n < MIN_CELL_EXAMPLES:
            return None
        prior = self.prior.get(group, 0.5)
        return (cell.correct + SMOOTHING * prior) / (cell.n + SMOOTHING)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ConfidenceTables:
        return cls(
            cells={
                g: {k: Cell(c["correct"], c["n"]) for k, c in cells.items()}
                for g, cells in data["cells"].items()
            },
            prior=dict(data["prior"]),
        )
