"""The review step: the form a reviewer edits, the corrections it produces, and approval."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from invoices.config import Settings
from invoices.db.models import APPROVED, Correction, Document
from invoices.erp.client import bill_payload, post_bill
from invoices.normalize import (
    clean_invoice_number,
    clean_text,
    parse_amount,
    parse_currency,
    parse_date,
    parse_quantity,
)
from invoices.schema import HEADER_FIELDS, Invoice, LineItem
from invoices.validation import duplicate_key

log = logging.getLogger(__name__)
LINE_PARTS = ("description", "quantity", "unit_price", "amount")
REQUIRED_FOR_APPROVAL = ("supplier_name", "invoice_number", "invoice_date", "currency", "total")
BLANK_LINES = 2  # empty rows offered for lines the extractor missed


def show(value: Any) -> str:
    """A value as the form shows it (and as corrections store it)."""
    if value is None:
        return ""
    if isinstance(value, Decimal):
        return str(value)
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def invoice_to_form(invoice: Invoice) -> dict[str, Any]:
    form: dict[str, Any] = {name: show(getattr(invoice, name)) for name in HEADER_FIELDS}
    form["lines"] = [
        {part: show(getattr(item, part)) for part in LINE_PARTS} for item in invoice.line_items
    ]
    form["lines"] += [dict.fromkeys(LINE_PARTS, "") for _ in range(BLANK_LINES)]
    return form


def raw_form(form: Mapping[str, str]) -> dict[str, Any]:
    """The reviewer's text as typed, to show the form again with its problems."""
    shown: dict[str, Any] = {name: form.get(name, "") for name in HEADER_FIELDS}
    lines = []
    index = 0
    while f"line-{index}-description" in form:
        lines.append({part: form.get(f"line-{index}-{part}", "") for part in LINE_PARTS})
        index += 1
    shown["lines"] = lines + [dict.fromkeys(LINE_PARTS, "") for _ in range(BLANK_LINES)]
    return shown


PARSERS = {
    "invoice_number": clean_invoice_number,
    "invoice_date": parse_date,
    "due_date": parse_date,
    "currency": parse_currency,
    "subtotal": parse_amount,
    "tax": parse_amount,
    "discount": parse_amount,
    "total": parse_amount,
}


def form_to_invoice(form: Mapping[str, str]) -> tuple[Invoice, list[str]]:
    """The reviewer's values, parsed. Returns (invoice, problems); a problem is a field whose
    text can't be read or a required field left empty."""
    values: dict[str, Any] = {}
    problems: list[str] = []
    for name in HEADER_FIELDS:
        raw = (form.get(name) or "").strip()
        value = PARSERS.get(name, clean_text)(raw) if raw else None
        if raw and value is None:
            problems.append(f"{name}: can't read '{raw[:40]}'")
        values[name] = value
    lines = []
    index = 0
    while f"line-{index}-description" in form:
        raw = {part: (form.get(f"line-{index}-{part}") or "").strip() for part in LINE_PARTS}
        index += 1
        if not raw["description"] and not raw["amount"]:
            continue  # an empty row, or a line the reviewer cleared to delete it
        item = LineItem(
            description=clean_text(raw["description"]) or "",
            quantity=parse_quantity(raw["quantity"]) if raw["quantity"] else None,
            unit_price=parse_amount(raw["unit_price"]) if raw["unit_price"] else None,
            amount=parse_amount(raw["amount"]) if raw["amount"] else None,
        )
        for part in ("quantity", "unit_price", "amount"):
            if raw[part] and getattr(item, part) is None:
                problems.append(f"line {index} {part}: can't read '{raw[part][:20]}'")
        lines.append(item)
    values["line_items"] = lines
    for name in REQUIRED_FOR_APPROVAL:
        if values.get(name) in (None, ""):
            problems.append(f"{name} is required")
    if not lines:
        problems.append("at least one line item is required")
    return Invoice(**values), problems


def diff(old: Invoice, new: Invoice) -> list[tuple[str, str, str]]:
    """(field, old value, new value) for every field the reviewer changed."""
    changes = []
    for name in HEADER_FIELDS:
        a, b = show(getattr(old, name)), show(getattr(new, name))
        if a != b:
            changes.append((name, a, b))
    for i in range(max(len(old.line_items), len(new.line_items))):
        a_item = old.line_items[i] if i < len(old.line_items) else None
        b_item = new.line_items[i] if i < len(new.line_items) else None
        for part in LINE_PARTS:
            a = show(getattr(a_item, part)) if a_item else ""
            b = show(getattr(b_item, part)) if b_item else ""
            if a != b:
                changes.append((f"line_items[{i}].{part}", a, b))
    return changes


def approve(
    session: Session, doc: Document, invoice: Invoice, settings: Settings, transport=None
) -> int:
    """Post the reviewed invoice to the ERP, then save it and the corrections. Raises an
    ErpError (nothing is saved) if the ERP refuses or can't be reached."""
    old = Invoice.model_validate(doc.invoice) if doc.invoice else Invoice()
    bill_id = post_bill(settings, bill_payload(invoice, doc.id, "reviewer"), transport)
    now = datetime.now(UTC)
    changes = diff(old, invoice)
    for name, before, after in changes:
        doc.corrections.append(
            Correction(
                field=name, old_value=before or None, new_value=after or None, created_at=now
            )
        )
    doc.invoice = invoice.model_dump(mode="json")
    doc.invoice_key = "|".join(duplicate_key(invoice))
    doc.status = APPROVED
    doc.reviewed_at = now
    doc.erp_bill_id = bill_id
    doc.failure_reason = None
    log.info(
        "document %d: approved by a reviewer with %d corrections, ERP bill %d",
        doc.id,
        len(changes),
        bill_id,
    )
    return bill_id
