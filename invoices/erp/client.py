"""The pipeline's client for the ERP API."""

from __future__ import annotations

from typing import Any

import httpx

from invoices.config import Settings
from invoices.schema import Invoice


class ErpError(Exception):
    pass


class ErpConflictError(ErpError):
    """The bill clashes with what the ERP has (409); the message is the ERP's reason: a duplicate,
    this document's bill with other values, or a supplier name with another NTN."""


class ErpUnavailableError(ErpError):
    """The ERP can't be reached or failed: try again later."""


class ErpRejectedError(ErpError):
    """The ERP refused the bill's content (a 4xx other than 409)."""


def bill_payload(invoice: Invoice, document_id: int, approved_by: str) -> dict[str, Any]:
    def money(value):
        return None if value is None else str(value)

    return {
        "supplier": {
            "name": invoice.supplier_name,
            "address": invoice.supplier_address,
            "ntn": invoice.supplier_ntn,
            "strn": invoice.supplier_strn,
            "tax_id": invoice.supplier_tax_id,
        },
        "invoice_number": invoice.invoice_number,
        "invoice_date": invoice.invoice_date.isoformat() if invoice.invoice_date else None,
        "due_date": invoice.due_date.isoformat() if invoice.due_date else None,
        "currency": invoice.currency,
        "subtotal": money(invoice.subtotal),
        "tax": money(invoice.tax) or "0.00",
        "discount": money(invoice.discount) or "0.00",
        "total": money(invoice.total),
        "lines": [
            {
                "description": i.description,
                "quantity": money(i.quantity),
                "unit_price": money(i.unit_price),
                "amount": money(i.amount),
            }
            for i in invoice.line_items
        ],
        "source_document_id": document_id,
        "approved_by": approved_by,
    }


def _detail(response: httpx.Response) -> str | None:
    """The ERP's reason for a refusal (ids and field names only, never invoice values)."""
    try:
        detail = response.json().get("detail")
    except ValueError:
        return None
    return detail if isinstance(detail, str) else None


def post_bill(
    settings: Settings, payload: dict[str, Any], transport: httpx.BaseTransport | None = None
) -> int:
    """Create the bill; returns its ERP id."""
    headers = {"Authorization": f"Bearer {settings.erp_api_token}"}
    try:
        with httpx.Client(
            base_url=settings.erp_url, timeout=10, headers=headers, transport=transport
        ) as client:
            response = client.post("/bills", json=payload)
    except httpx.HTTPError as exc:
        raise ErpUnavailableError(type(exc).__name__) from exc
    if response.status_code == 409:
        raise ErpConflictError(_detail(response) or "it clashes with what the ERP has")
    if response.status_code >= 500:
        raise ErpUnavailableError(f"HTTP {response.status_code}")
    if response.status_code >= 400:
        raise ErpRejectedError(f"HTTP {response.status_code}")
    return int(response.json()["id"])
