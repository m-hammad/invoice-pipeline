"""Validation rules: checks an extracted invoice must pass before it can skip human review.

Each check says which fields it involves, so its result is also a confidence signal for those
fields (see confidence.py). Every failed check is a reason to send the invoice to review.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from invoices.normalize import amount_or_zero, id_key, text_key
from invoices.schema import Invoice

NTN_PATTERN = re.compile(r"^\d{7}-?\d$")  # 7 digits and a check digit, e.g. 1757894-8
STRN_DIGITS = 13  # e.g. 12-10-6390-094-25
REQUIRED = ("supplier_name", "invoice_number", "invoice_date", "currency", "total")
EARLIEST_DATE = date(2000, 1, 1)


@dataclass
class Check:
    name: str
    passed: bool | None  # None: the check doesn't apply (a value it needs is missing)
    fields: tuple[str, ...]
    message: str = ""


@dataclass
class Validation:
    checks: list[Check] = field(default_factory=list)

    @property
    def failed(self) -> list[Check]:
        return [c for c in self.checks if c.passed is False]

    @property
    def ok(self) -> bool:
        return not self.failed

    def rule_state(self, name: str) -> str:
        """'fail' if any check on this field failed, 'pass' if one passed, else 'none'."""
        states = [c.passed for c in self.checks if name in c.fields and c.passed is not None]
        if False in states:
            return "fail"
        return "pass" if states else "none"

    def to_dict(self) -> list[dict]:
        return [
            {"name": c.name, "passed": c.passed, "fields": list(c.fields), "message": c.message}
            for c in self.checks
        ]


def _close(a: Decimal, b: Decimal, tolerance: Decimal) -> bool:
    return abs(a - b) <= tolerance


def validate(
    invoice: Invoice,
    *,
    tolerance: Decimal = Decimal("1.00"),
    today: date | None = None,
    known_invoices: set[tuple[str, str]] | None = None,
) -> Validation:
    """Run every check. `known_invoices` holds (supplier key, invoice number key) pairs already
    in the ERP or pipeline, for the duplicate check."""
    today = today or date.today()
    checks: list[Check] = []

    missing = [name for name in REQUIRED if getattr(invoice, name) in (None, "")]
    if not invoice.line_items:
        missing.append("line_items")
    checks.append(
        Check(
            "required_fields",
            not missing,
            tuple(missing),
            f"missing: {', '.join(missing)}" if missing else "",
        )
    )

    amounts = [item.amount for item in invoice.line_items]
    if invoice.subtotal is not None and amounts and None not in amounts:
        line_sum = sum(amounts, Decimal(0))
        ok = _close(line_sum, invoice.subtotal, tolerance)
        checks.append(
            Check(
                "line_items_sum",
                ok,
                ("line_items", "subtotal"),
                "" if ok else "line amounts don't add up to the subtotal",
            )
        )
    else:
        checks.append(Check("line_items_sum", None, ("line_items", "subtotal")))

    priced = [i for i in invoice.line_items if None not in (i.quantity, i.unit_price, i.amount)]
    if priced:
        bad = sum(1 for i in priced if not _close(i.quantity * i.unit_price, i.amount, tolerance))  # type: ignore[operator]
        checks.append(
            Check(
                "line_amounts",
                bad == 0,
                ("line_items",),
                f"{bad} line(s) where quantity x unit price != amount" if bad else "",
            )
        )
    else:
        checks.append(Check("line_amounts", None, ("line_items",)))

    if invoice.subtotal is not None and invoice.total is not None:
        expected = invoice.subtotal - amount_or_zero(invoice.discount) + amount_or_zero(invoice.tax)
        ok = _close(expected, invoice.total, tolerance)
        checks.append(
            Check(
                "totals_add_up",
                ok,
                ("subtotal", "discount", "tax", "total"),
                "" if ok else "subtotal - discount + tax != total",
            )
        )
    else:
        checks.append(Check("totals_add_up", None, ("subtotal", "discount", "tax", "total")))

    if invoice.invoice_date is not None:
        ok = EARLIEST_DATE <= invoice.invoice_date <= today
        checks.append(
            Check(
                "invoice_date_plausible",
                ok,
                ("invoice_date",),
                "" if ok else "invoice date is in the future or before 2000",
            )
        )
    else:
        checks.append(Check("invoice_date_plausible", None, ("invoice_date",)))

    if invoice.invoice_date is not None and invoice.due_date is not None:
        ok = invoice.due_date >= invoice.invoice_date
        checks.append(
            Check(
                "due_after_invoice",
                ok,
                ("invoice_date", "due_date"),
                "" if ok else "due date is before the invoice date",
            )
        )
    else:
        checks.append(Check("due_after_invoice", None, ("invoice_date", "due_date")))

    ids = (invoice.supplier_ntn, invoice.supplier_strn, invoice.supplier_tax_id)
    checks.append(
        Check(
            "tax_id_present",
            any(ids),
            ("supplier_ntn", "supplier_strn", "supplier_tax_id"),
            "" if any(ids) else "no supplier tax ID",
        )
    )
    if invoice.supplier_ntn:
        ok = bool(NTN_PATTERN.match(invoice.supplier_ntn.replace(" ", "")))
        checks.append(
            Check(
                "ntn_format",
                ok,
                ("supplier_ntn",),
                "" if ok else "NTN is not 7 digits and a check digit",
            )
        )
    if invoice.supplier_strn:
        ok = len(re.sub(r"\D", "", invoice.supplier_strn)) == STRN_DIGITS
        checks.append(
            Check(
                "strn_format", ok, ("supplier_strn",), "" if ok else "STRN does not have 13 digits"
            )
        )

    if known_invoices is not None and invoice.supplier_name and invoice.invoice_number:
        key = duplicate_key(invoice)
        dup = key in known_invoices
        checks.append(
            Check(
                "not_duplicate",
                not dup,
                ("invoice_number",),
                "same supplier and invoice number already received" if dup else "",
            )
        )
    return Validation(checks)


def duplicate_key(invoice: Invoice) -> tuple[str, str]:
    return (text_key(invoice.supplier_name), id_key(invoice.invoice_number))
