"""Normalization: turn what an extractor returned into the canonical `Invoice`.

Extractors (and invoices) write the same value in many ways: "14-Mar-2025" and "14/03/2025",
"Rs. 12,34,567.00/-" and 1234567. Comparing raw strings would count formatting differences as
errors, so both the ground truth and every prediction go through the same rules first.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from invoices.schema import ExtractedInvoice, Invoice, LineItem

CENT = Decimal("0.01")
QTY_STEP = Decimal("0.001")

# Numeric dates on these invoices are day first (14/03/2025 is 14 March 2025), as in Pakistan.
DATE_FORMATS: tuple[str, ...] = (
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%d/%m/%Y",
    "%d-%m-%Y",
    "%d.%m.%Y",
    "%d/%m/%y",
    "%d-%b-%Y",
    "%d-%B-%Y",
    "%d %b %Y",
    "%d %B %Y",
    "%d/%b/%Y",
    "%b %d, %Y",
    "%B %d, %Y",
    "%b %d %Y",
    "%B %d %Y",
    "%d %b, %Y",
    "%d %B, %Y",
)
_ORDINAL = re.compile(r"(\d{1,2})(st|nd|rd|th)\b", re.IGNORECASE)
_CURRENCY_TOKENS = re.compile(r"(US\$|USD|PKR|Rs\.?|₨|\$)", re.IGNORECASE)
_NUMBER = re.compile(r"^-?\d+(\.\d+)?$")
_INVOICE_NO_LABEL = re.compile(
    r"^\s*(invoice\s*)?(no\.?|number|num\.?|#)\s*[:.\-]?\s*", re.IGNORECASE
)


def clean_text(value: object) -> str | None:
    """Collapse whitespace; empty strings become None."""
    if value is None:
        return None
    text = unicodedata.normalize("NFKC", str(value))
    text = re.sub(r"\s+", " ", text).strip()
    return text or None


def text_key(value: object) -> str:
    """Comparison key for names and addresses: lower case, letters and digits only."""
    text = clean_text(value) or ""
    text = re.sub(r"[^0-9a-z]+", " ", text.lower())
    return re.sub(r"\s+", " ", text).strip()


def compact_key(value: object) -> str:
    """Like text_key, without spaces ("80 gsm" and "80gsm" match)."""
    return text_key(value).replace(" ", "")


def id_key(value: object) -> str:
    """Comparison key for invoice numbers and tax IDs: upper case, letters and digits only."""
    return re.sub(r"[^0-9A-Z]", "", (clean_text(value) or "").upper())


def digits(value: object) -> str:
    return re.sub(r"\D", "", clean_text(value) or "")


def parse_amount(value: object, step: Decimal = CENT) -> Decimal | None:
    """Parse an amount written any common way; None if it isn't a number."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int | float | Decimal):
        try:
            return Decimal(str(value)).quantize(step, rounding=ROUND_HALF_UP)
        except InvalidOperation:
            return None
    text = clean_text(value)
    if not text:
        return None
    negative = text.startswith("(") and text.endswith(")")
    text = text.strip("()")
    text = _CURRENCY_TOKENS.sub("", text)
    text = text.replace("/-", "").replace(",", "").replace(" ", "")
    text = text.rstrip(".-")
    if text.startswith("-"):
        negative, text = True, text[1:]
    if not _NUMBER.match(text):
        return None
    amount = Decimal(text).quantize(step, rounding=ROUND_HALF_UP)
    return -amount if negative else amount


def parse_quantity(value: object) -> Decimal | None:
    quantity = parse_amount(value, step=QTY_STEP)
    if quantity is None:
        return None
    # 12.500 -> 12.5 and 50.000 -> 50. normalize() alone turns 50 into 5E+1, which the review
    # form would show, and then refuse to read back.
    return Decimal(format(quantity.normalize(), "f"))


def parse_date(value: object) -> date | None:
    """Parse a date in any of DATE_FORMATS (day first when numeric)."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = clean_text(value)
    if not text:
        return None
    text = _ORDINAL.sub(r"\1", text).replace("Sept", "Sep")
    for fmt in DATE_FORMATS:
        try:
            parsed = datetime.strptime(text, fmt).date()
        except ValueError:
            continue
        if 1990 <= parsed.year <= 2100:
            return parsed
    return None


def parse_currency(value: object) -> str | None:
    text = (clean_text(value) or "").upper().replace(".", "")
    if text in {"PKR", "RS", "₨", "RUPEES", "PAK RUPEES"}:
        return "PKR"
    if text in {"USD", "$", "US$", "US DOLLARS", "DOLLARS"}:
        return "USD"
    return None


def clean_invoice_number(value: object) -> str | None:
    text = clean_text(value)
    if not text:
        return None
    return clean_text(_INVOICE_NO_LABEL.sub("", text))


def normalize_invoice(extracted: ExtractedInvoice) -> Invoice:
    """The canonical form of an extraction. Never raises: unparseable values become None."""
    items = []
    for line in extracted.line_items:
        description = clean_text(line.description)
        amount = parse_amount(line.amount)
        if description is None and amount is None:
            continue
        items.append(
            LineItem(
                description=description or "",
                quantity=parse_quantity(line.quantity),
                unit_price=parse_amount(line.unit_price),
                amount=amount,
            )
        )
    discount = parse_amount(extracted.discount)
    return Invoice(
        supplier_name=clean_text(extracted.supplier_name),
        supplier_address=clean_text(extracted.supplier_address),
        supplier_ntn=clean_text(extracted.supplier_ntn),
        supplier_strn=clean_text(extracted.supplier_strn),
        supplier_tax_id=clean_text(extracted.supplier_tax_id),
        invoice_number=clean_invoice_number(extracted.invoice_number),
        invoice_date=parse_date(extracted.invoice_date),
        due_date=parse_date(extracted.due_date),
        currency=parse_currency(extracted.currency),  # type: ignore[arg-type]
        line_items=items,
        subtotal=parse_amount(extracted.subtotal),
        tax=parse_amount(extracted.tax),
        # Some extractors return a discount as a negative number; it is always subtracted.
        discount=abs(discount) if discount is not None else None,
        total=parse_amount(extracted.total),
    )


def amount_or_zero(value: Decimal | None) -> Decimal:
    """Tax and discount: an invoice that shows none has 0 (and an extractor may say null)."""
    return value if value is not None else Decimal("0.00")


def format_amount(value: Decimal, style: str) -> str:
    """1234567.5 as 1,234,567.50 (grouped), 12,34,567.50 (lakh) or 1234567.50 (plain)."""
    if style == "plain":
        return f"{value:.2f}"
    if style == "grouped":
        return f"{value:,.2f}"
    sign = "-" if value < 0 else ""
    whole, frac = f"{abs(value):.2f}".split(".")
    if len(whole) > 3:
        head, groups = whole[:-3], [whole[-3:]]
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join(groups)
    return f"{sign}{whole}.{frac}"
