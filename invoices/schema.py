"""The invoice data model.

Two shapes of the same invoice:

- `ExtractedInvoice` is what an extractor returns. Its JSON schema is sent to the model
  (structured outputs), so the field descriptions are part of the prompt. Amounts are plain
  numbers and dates are strings, because that is what a model can produce.
- `Invoice` is the canonical form: dates are `date`, amounts are `Decimal`. Ground truth is
  stored in this form, and every prediction is normalized into it before comparing
  (see `invoices.normalize`).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Currency = Literal["PKR", "USD"]

# The 13 single-value fields. Line items are scored separately.
HEADER_FIELDS: tuple[str, ...] = (
    "supplier_name",
    "supplier_address",
    "supplier_ntn",
    "supplier_strn",
    "supplier_tax_id",
    "invoice_number",
    "invoice_date",
    "due_date",
    "currency",
    "subtotal",
    "tax",
    "discount",
    "total",
)
AMOUNT_FIELDS: tuple[str, ...] = ("subtotal", "tax", "discount", "total")
DATE_FIELDS: tuple[str, ...] = ("invoice_date", "due_date")
TAX_ID_FIELDS: tuple[str, ...] = ("supplier_ntn", "supplier_strn", "supplier_tax_id")
# Routing and Phase 3 error rates treat the line items as one more field (right only when every
# line is right), so an invoice has 14 "fields".
ROUTED_FIELDS: tuple[str, ...] = (*HEADER_FIELDS, "line_items")


# --- What a model returns ------------------------------------------------------------------------


class ExtractedLineItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: str = Field(description="The line's description, exactly as printed.")
    quantity: float | None = Field(description="Quantity as a plain number.")
    unit_price: float | None = Field(
        description="Price per unit as a plain number, without currency or separators."
    )
    amount: float | None = Field(
        description="The line amount as printed (before tax), as a plain number."
    )


class ExtractedInvoice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    supplier_name: str | None = Field(
        description="The business that issued the invoice and is owed the money. Never the "
        "buyer ('Bill to', 'Customer')."
    )
    supplier_address: str | None = Field(
        description="The supplier's postal address on one line, its lines joined with ', '. "
        "No phone, email or website."
    )
    supplier_ntn: str | None = Field(
        description="The supplier's NTN (National Tax Number) exactly as printed, or null."
    )
    supplier_strn: str | None = Field(
        description="The supplier's STRN (Sales Tax Registration Number) exactly as printed, "
        "or null."
    )
    supplier_tax_id: str | None = Field(
        description="Any other tax number of the supplier ('Tax ID', 'TIN', 'VAT No.') "
        "exactly as printed, or null."
    )
    invoice_number: str | None = Field(
        description="The invoice number as printed, without a label such as 'No.' or '#'."
    )
    invoice_date: str | None = Field(description="Invoice date as YYYY-MM-DD.")
    due_date: str | None = Field(description="Payment due date as YYYY-MM-DD, or null.")
    currency: Currency | None = Field(
        description="PKR for Pakistani rupees (Rs, Rs., PKR), USD for US dollars ($, US$, USD)."
    )
    line_items: list[ExtractedLineItem] = Field(
        description="Every billed line, in order, across all pages. Not subtotal, tax, "
        "discount or total rows."
    )
    subtotal: float | None = Field(description="Subtotal as printed, as a plain number.")
    tax: float | None = Field(description="Tax amount as printed; 0 if the invoice shows none.")
    discount: float | None = Field(
        description="Discount amount as printed (a positive number); 0 if none."
    )
    total: float | None = Field(
        description="Total amount due as printed, even if it doesn't add up."
    )


def empty_extraction() -> ExtractedInvoice:
    """An extraction with every field missing (the 'empty' extractor's output)."""
    return ExtractedInvoice(
        supplier_name=None,
        supplier_address=None,
        supplier_ntn=None,
        supplier_strn=None,
        supplier_tax_id=None,
        invoice_number=None,
        invoice_date=None,
        due_date=None,
        currency=None,
        line_items=[],
        subtotal=None,
        tax=None,
        discount=None,
        total=None,
    )


# --- Canonical form ---------------------------------------------------------------------------


class LineItem(BaseModel):
    description: str
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    amount: Decimal | None = None


class Invoice(BaseModel):
    supplier_name: str | None = None
    supplier_address: str | None = None
    supplier_ntn: str | None = None
    supplier_strn: str | None = None
    supplier_tax_id: str | None = None
    invoice_number: str | None = None
    invoice_date: date | None = None
    due_date: date | None = None
    currency: Currency | None = None
    line_items: list[LineItem] = Field(default_factory=list)
    subtotal: Decimal | None = None
    tax: Decimal | None = None
    discount: Decimal | None = None
    total: Decimal | None = None

    def to_extracted(self) -> ExtractedInvoice:
        """The same values in the extractor's shape (used by the oracle extractor)."""

        def num(value: Decimal | None) -> float | None:
            return None if value is None else float(value)

        return ExtractedInvoice(
            supplier_name=self.supplier_name,
            supplier_address=self.supplier_address,
            supplier_ntn=self.supplier_ntn,
            supplier_strn=self.supplier_strn,
            supplier_tax_id=self.supplier_tax_id,
            invoice_number=self.invoice_number,
            invoice_date=self.invoice_date.isoformat() if self.invoice_date else None,
            due_date=self.due_date.isoformat() if self.due_date else None,
            currency=self.currency,
            line_items=[
                ExtractedLineItem(
                    description=item.description,
                    quantity=num(item.quantity),
                    unit_price=num(item.unit_price),
                    amount=num(item.amount),
                )
                for item in self.line_items
            ],
            subtotal=num(self.subtotal),
            tax=num(self.tax),
            discount=num(self.discount),
            total=num(self.total),
        )


# --- One document of an evaluation set ---------------------------------------------------------

Kind = Literal["clean_pdf", "photo"]


class DocumentRecord(BaseModel):
    """A document and its ground truth: one JSON file per document in the data set."""

    doc_id: str
    split: str  # "dev", "test", or "feedback" for test cases made from corrections
    file: str  # path relative to the data set folder
    media_type: Literal["application/pdf", "image/jpeg", "image/png"]
    kind: Kind
    layout: str
    pages: int
    photo_strength: Literal["light", "medium", "heavy"] | None = None
    # Deliberate difficulties: math_error, missing_tax_ids, handwritten_note,
    # prompt_injection, duplicate (see invoices.synth.sample).
    edge_cases: list[str] = Field(default_factory=list)
    duplicate_of: str | None = None
    invoice: Invoice
