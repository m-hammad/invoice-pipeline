"""Tables. The pipeline owns `documents` and `corrections`; the simulated ERP owns the `erp_*`
tables and is only reached through its HTTP API (invoices/erp), as a real ERP would be."""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import JSON, Date, DateTime, ForeignKey, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JSON, list[Any]: JSON}


# Document statuses
QUEUED = "queued"
PROCESSING = "processing"
AUTO_APPROVED = "auto_approved"
NEEDS_REVIEW = "needs_review"
APPROVED = "approved"
FAILED = "failed"
STATUSES = (QUEUED, PROCESSING, AUTO_APPROVED, NEEDS_REVIEW, APPROVED, FAILED)


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(primary_key=True)
    sha256: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    filename: Mapped[str] = mapped_column(String(255))  # shown to reviewers, never logged
    media_type: Mapped[str] = mapped_column(String(40))
    size_bytes: Mapped[int]
    storage_path: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(20), index=True, default=QUEUED)
    failure_reason: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(default=0)
    # Results of each pipeline step, kept for the review screen and for audits.
    extractor: Mapped[dict[str, Any] | None]
    extraction: Mapped[dict[str, Any] | None]  # what the extractor returned
    invoice: Mapped[dict[str, Any] | None]  # normalized values (what the reviewer edits)
    checks: Mapped[list[Any] | None]
    signals: Mapped[dict[str, Any] | None]
    confidence: Mapped[dict[str, Any] | None]
    review_reasons: Mapped[list[Any] | None]
    usage: Mapped[dict[str, Any] | None]
    cost_usd: Mapped[float | None]
    latency_s: Mapped[float | None]
    # supplier + invoice number, normalized: finds duplicates across documents
    invoice_key: Mapped[str | None] = mapped_column(String(300), index=True)
    erp_bill_id: Mapped[int | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    corrections: Mapped[list[Correction]] = relationship(
        back_populates="document", cascade="all, delete-orphan", order_by="Correction.id"
    )


class Correction(Base):
    """One field a reviewer changed: the raw material for new test cases."""

    __tablename__ = "corrections"

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), index=True)
    field: Mapped[str] = mapped_column(String(80))
    old_value: Mapped[str | None] = mapped_column(Text)
    new_value: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    document: Mapped[Document] = relationship(back_populates="corrections")


class ErpSupplier(Base):
    __tablename__ = "erp_suppliers"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    name_key: Mapped[str] = mapped_column(String(255), unique=True)
    address: Mapped[str | None] = mapped_column(Text)
    ntn: Mapped[str | None] = mapped_column(String(40))
    strn: Mapped[str | None] = mapped_column(String(40))
    tax_id: Mapped[str | None] = mapped_column(String(60))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ErpBill(Base):
    __tablename__ = "erp_bills"
    __table_args__ = (UniqueConstraint("supplier_id", "invoice_number_key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("erp_suppliers.id"), index=True)
    invoice_number: Mapped[str] = mapped_column(String(100))
    invoice_number_key: Mapped[str] = mapped_column(String(100))
    invoice_date: Mapped[date] = mapped_column(Date)
    due_date: Mapped[date | None] = mapped_column(Date)
    currency: Mapped[str] = mapped_column(String(3))
    subtotal: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    tax: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    discount: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    total: Mapped[Decimal] = mapped_column(Numeric(14, 2))
    source_document_id: Mapped[int | None]
    approved_by: Mapped[str] = mapped_column(String(20))  # "auto" or "reviewer"
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    lines: Mapped[list[ErpBillLine]] = relationship(
        cascade="all, delete-orphan", order_by="ErpBillLine.line_no"
    )


class ErpBillLine(Base):
    __tablename__ = "erp_bill_lines"

    id: Mapped[int] = mapped_column(primary_key=True)
    bill_id: Mapped[int] = mapped_column(ForeignKey("erp_bills.id"), index=True)
    line_no: Mapped[int]
    description: Mapped[str] = mapped_column(Text)
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(14, 3))
    unit_price: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
