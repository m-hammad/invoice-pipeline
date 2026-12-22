"""Compare one normalized prediction with the ground truth, field by field.

Rules (also in docs/DECISIONS.md):

- Names and addresses: equal after lower-casing and dropping punctuation and extra spaces.
- Tax IDs and invoice numbers: equal on letters and digits (separators are formatting).
- Dates, currency: equal values. Amounts: equal to the cent.
- Tax and discount: null means 0 (an invoice that shows none has none).
- A field is *scored* only when the truth or the prediction has a value. When both are empty
  there was nothing to read and nothing invented, so the pair is left out; otherwise an extractor
  that returns nothing would get credit for every empty field.
- Line items match one-to-one, in any order: a predicted line is a true positive when its
  description and its quantity, unit price and amount all equal an unmatched truth line's.
  As a routed field, "line_items" is right only when every line is right and none is extra.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from decimal import Decimal
from typing import Any

from invoices.normalize import amount_or_zero, id_key, text_key
from invoices.schema import HEADER_FIELDS, Invoice, LineItem

TEXT_FIELDS = ("supplier_name", "supplier_address")
ID_FIELDS = ("supplier_ntn", "supplier_strn", "supplier_tax_id", "invoice_number")
ZERO_DEFAULT_FIELDS = ("tax", "discount")


def comparable(name: str, value: Any) -> Any:
    """The value in the form the rules compare; None (or "") when the field is empty."""
    if name in ZERO_DEFAULT_FIELDS:
        amount = amount_or_zero(value)
        return None if amount == 0 else amount
    if value is None:
        return None
    if name in TEXT_FIELDS:
        return text_key(value) or None
    if name in ID_FIELDS:
        return id_key(value) or None
    return value


def line_key(item: LineItem) -> tuple:
    return (text_key(item.description), item.quantity, item.unit_price, item.amount)


@dataclass
class LineMatch:
    n_truth: int
    n_predicted: int
    true_positives: int

    @property
    def all_correct(self) -> bool:
        return self.true_positives == self.n_truth == self.n_predicted


def match_lines(truth: list[LineItem], predicted: list[LineItem]) -> LineMatch:
    remaining: dict[tuple, int] = {}
    for item in truth:
        key = line_key(item)
        remaining[key] = remaining.get(key, 0) + 1
    hits = 0
    for item in predicted:
        key = line_key(item)
        if remaining.get(key, 0) > 0:
            remaining[key] -= 1
            hits += 1
    return LineMatch(len(truth), len(predicted), hits)


@dataclass
class Comparison:
    # field -> True/False, or None when the field is not scored (both sides empty)
    fields: dict[str, bool | None] = field(default_factory=dict)
    lines: LineMatch = field(default_factory=lambda: LineMatch(0, 0, 0))

    @property
    def scored(self) -> dict[str, bool]:
        return {name: ok for name, ok in self.fields.items() if ok is not None}

    @property
    def wrong_fields(self) -> list[str]:
        return [name for name, ok in self.fields.items() if ok is False]

    @property
    def fully_correct(self) -> bool:
        return not self.wrong_fields

    def to_dict(self) -> dict[str, Any]:
        return {"fields": self.fields, "lines": asdict(self.lines)}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Comparison:
        return cls(fields=dict(data["fields"]), lines=LineMatch(**data["lines"]))


def compare(truth: Invoice, predicted: Invoice) -> Comparison:
    result = Comparison()
    for name in HEADER_FIELDS:
        expected = comparable(name, getattr(truth, name))
        got = comparable(name, getattr(predicted, name))
        result.fields[name] = None if expected is None and got is None else expected == got
    result.lines = match_lines(truth.line_items, predicted.line_items)
    if result.lines.n_truth or result.lines.n_predicted:
        result.fields["line_items"] = result.lines.all_correct
    else:
        result.fields["line_items"] = None
    return result


def describe_difference(name: str, truth: Invoice, predicted: Invoice) -> tuple[str, str]:
    """(expected, predicted) as short strings, for error analysis of synthetic documents."""
    if name == "line_items":
        return (f"{len(truth.line_items)} lines", f"{len(predicted.line_items)} lines")

    def show(value: Any) -> str:
        if value is None:
            return "(empty)"
        if isinstance(value, Decimal):
            return f"{value:.2f}"
        return str(value)

    return show(getattr(truth, name)), show(getattr(predicted, name))
