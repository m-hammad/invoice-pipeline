"""The ERP API's request and response bodies."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class SupplierIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    address: str | None = None
    ntn: str | None = None
    strn: str | None = None
    tax_id: str | None = None


class BillLineIn(BaseModel):
    description: str
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    amount: Decimal | None = None


class BillIn(BaseModel):
    supplier: SupplierIn
    invoice_number: str = Field(min_length=1, max_length=100)
    invoice_date: date
    due_date: date | None = None
    currency: Literal["PKR", "USD"]
    subtotal: Decimal | None = None
    tax: Decimal = Decimal("0.00")
    discount: Decimal = Decimal("0.00")
    total: Decimal
    lines: list[BillLineIn] = Field(default_factory=list)
    source_document_id: int | None = None
    approved_by: Literal["auto", "reviewer"]


class BillOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    supplier_id: int
    invoice_number: str
    invoice_date: date
    currency: str
    total: Decimal
    approved_by: str
    source_document_id: int | None
    created_at: datetime
