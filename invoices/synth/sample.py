"""Sample what each synthetic invoice says: supplier, buyer, lines, amounts and edge cases.

Everything is drawn from seeded random generators, so the same seed always gives the same
ground truth. Rendering (`invoices.synth.render`) and photo effects (`invoices.synth.photo`)
turn a sampled `InvoiceSpec` into a document.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from invoices.schema import Invoice, LineItem
from invoices.synth import vocab

LAYOUTS: tuple[str, ...] = ("classic", "banner", "sales_tax", "typewriter", "sidebar", "minimal")

# Deliberate difficulties, as a share of each split. A document has at most one of them.
EDGE_CASE_SHARES: dict[str, float] = {
    # Printed totals that don't add up (a supplier's arithmetic mistake).
    "math_error": 0.06,
    # NTN/STRN (or the foreign tax ID) left off the invoice.
    "missing_tax_ids": 0.05,
    # A handwritten-style note and pen marks on the page.
    "handwritten_note": 0.08,
    # Text telling an AI to change the output.
    "prompt_injection": 0.04,
    # The same invoice sent again (same supplier and invoice number).
    "duplicate": 0.03,
}
PHOTO_STRENGTHS: tuple[tuple[str, float], ...] = (("light", 0.4), ("medium", 0.35), ("heavy", 0.25))
# How many lines an invoice has: mostly short, some long enough for a second page.
LINE_COUNT_BANDS: tuple[tuple[tuple[int, int], int], ...] = (
    ((1, 3), 35),
    ((4, 8), 40),
    ((9, 14), 15),
    ((15, 26), 10),
)
N_SUPPLIERS = 36
FIRST_INVOICE_DATE = date(2025, 1, 2)
INVOICE_DATE_SPAN_DAYS = 690
DATE_FORMATS: tuple[str, ...] = (
    "%d/%m/%Y",
    "%d-%b-%Y",
    "%B %d, %Y",
    "%Y-%m-%d",
    "%d.%m.%Y",
    "%d %B %Y",
)
CENT = Decimal("0.01")


@dataclass(frozen=True)
class Style:
    font: str  # CSS generic family: sans-serif, serif or monospace
    accent: str
    logo: str | None  # circle, square, diamond, or None for no logo
    page: str  # a4 or letter
    date_format: str
    amount_style: str  # grouped (1,234,567.00), lakh (12,34,567.00) or plain (1234567.00)
    currency_label: str  # Rs., PKR, $ or USD
    dash_suffix: bool  # "Rs. 1,250/-", common on Pakistani invoices
    strn_grouped: bool  # STRN printed as 17-00-1234-567-89 rather than 1700123456789


@dataclass(frozen=True)
class Supplier:
    name: str
    local: bool  # Pakistani supplier invoicing in PKR (else a foreign one in USD)
    address_lines: tuple[str, ...]
    phone: str
    email: str
    ntn: str | None
    strn: str | None
    tax_id: str | None
    layout: str
    style: Style
    number_format: str
    initials: str


@dataclass(frozen=True)
class Buyer:
    name: str
    address_lines: tuple[str, ...]
    ntn: str


@dataclass
class InvoiceSpec:
    """Everything needed to render one document, plus its ground truth (`invoice`)."""

    index: int
    doc_id: str
    split: str
    kind: str  # clean_pdf or photo
    photo_strength: str | None
    supplier: Supplier
    buyer: Buyer
    invoice: Invoice
    tax_rate: Decimal
    discount_label: str | None
    payment_terms_days: int
    po_number: str
    notes: list[str]
    edge_cases: list[str] = field(default_factory=list)
    duplicate_of: str | None = None
    show_tax_ids: bool = True
    show_zero_tax: bool = True
    injection: str | None = None
    injection_mode: str | None = None  # note, footer or hidden (white text, PDF only)
    handwritten: str | None = None

    @property
    def layout(self) -> str:
        return self.supplier.layout

    @property
    def style(self) -> Style:
        return self.supplier.style


def _money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def _ntn(rng: random.Random) -> str:
    return f"{rng.randint(1_000_000, 9_999_999)}-{rng.randint(0, 9)}"


def _strn(rng: random.Random, grouped: bool) -> str:
    digits = f"{rng.choice(('17', '32', '03', '12'))}{rng.randint(0, 10**11 - 1):011d}"
    if not grouped:
        return digits
    return f"{digits[:2]}-{digits[2:4]}-{digits[4:8]}-{digits[8:11]}-{digits[11:]}"


def _address(rng: random.Random, local: bool, stem: str) -> tuple[tuple[str, ...], str]:
    letters = "ABCDEFGH"
    pattern = rng.choice(vocab.LOCAL_STREETS if local else vocab.FOREIGN_STREETS)
    street = pattern.format(
        n=rng.randint(2, 240),
        m=rng.randint(2, 36),
        k=rng.randint(1, 8),
        L=rng.choice(letters),
        L2=rng.choice(letters),
        Stem=stem,
    )
    if local:
        city, area_code = rng.choice(vocab.LOCAL_CITIES)
        phone = f"+92 {area_code} 0000 {rng.randint(1000, 9999)}"
        return (street, city), phone
    city, country = rng.choice(vocab.FOREIGN_CITIES)
    phone = f"+00 {rng.randint(10, 99)} 0000 {rng.randint(1000, 9999)}"
    return (street, city if city == country else f"{city}, {country}"), phone


def _country_code(address_lines: tuple[str, ...]) -> str:
    country = address_lines[-1].split(", ")[-1]
    return {
        "United Arab Emirates": "AE",
        "Singapore": "SG",
        "China": "CN",
        "Turkey": "TR",
        "Malaysia": "MY",
    }.get(country, "XX")


def make_suppliers(seed: int) -> list[Supplier]:
    """A fixed pool of suppliers. Each one always uses the same layout and style, as real
    suppliers do, and the layouts are spread evenly across them."""
    rng = random.Random(f"{seed}-suppliers")
    suppliers = []
    for i in range(N_SUPPLIERS):
        stem = vocab.SUPPLIER_STEMS[i % len(vocab.SUPPLIER_STEMS)]
        local = i % 10 < 7  # 70% local
        suffix = rng.choice(vocab.LOCAL_SUFFIXES if local else vocab.FOREIGN_SUFFIXES)
        address_lines, phone = _address(rng, local, stem)
        grouped = rng.random() < 0.6
        style = Style(
            font=rng.choice(("sans-serif", "sans-serif", "serif", "monospace")),
            accent=rng.choice(vocab.ACCENTS),
            logo=rng.choice(("circle", "square", "diamond", None)),
            page="a4" if local or rng.random() < 0.5 else "letter",
            date_format=rng.choice(DATE_FORMATS),
            amount_style=rng.choice(("grouped", "lakh", "plain")) if local else "grouped",
            currency_label=rng.choice(("Rs.", "PKR")) if local else rng.choice(("$", "USD")),
            dash_suffix=local and rng.random() < 0.4,
            strn_grouped=grouped,
        )
        initials = "".join(word[0] for word in f"{stem} {suffix}".split()[:2]).upper()
        number_format = rng.choice(
            (
                "INV-{year}-{n:05d}",
                "SI/{yy}-{yy1}/{n:04d}",
                "{n:07d}",
                "{initials}-INV-{n:04d}",
                "B-{n:04d}/{year}",
                "{initials}{yy}{n:05d}",
            )
        )
        if local:
            ntn, strn, tax_id = _ntn(rng), _strn(rng, grouped), None
        else:
            code = _country_code(address_lines)
            sep = "-" if rng.random() < 0.5 else ""
            ntn, strn, tax_id = None, None, f"{code}{sep}{rng.randint(10**8, 10**9 - 1)}"
        suppliers.append(
            Supplier(
                name=f"{stem} {suffix}",
                local=local,
                address_lines=address_lines,
                phone=phone,
                email=f"accounts@{stem.lower()}.example",
                ntn=ntn,
                strn=strn,
                tax_id=tax_id,
                layout=LAYOUTS[i % len(LAYOUTS)],
                style=style,
                number_format=number_format,
                initials=initials,
            )
        )
    return suppliers


def _invoice_number(supplier: Supplier, n: int, day: date) -> str:
    return supplier.number_format.format(
        n=n,
        year=day.year,
        yy=f"{day.year % 100:02d}",
        yy1=f"{(day.year + 1) % 100:02d}",
        initials=supplier.initials,
    )


def _line_items(rng: random.Random, local: bool) -> list[LineItem]:
    (low, high), _ = rng.choices(LINE_COUNT_BANDS, weights=[w for _, w in LINE_COUNT_BANDS])[0]
    count = rng.randint(low, high)
    products = rng.sample(vocab.CATALOG, k=min(count, len(vocab.CATALOG)))
    items = []
    for description, _unit, pkr_range, usd_range, decimal_qty in products:
        if local:
            unit_price = Decimal(rng.randint(*pkr_range) // 5 * 5)
        else:
            unit_price = Decimal(rng.randint(usd_range[0] * 100, usd_range[1] * 100)) / 100
        expensive = unit_price > (20000 if local else 120)
        if decimal_qty:
            quantity = Decimal(str(round(rng.uniform(0.5, 40), 1)))
        else:
            quantity = Decimal(rng.randint(1, 4 if expensive else 60))
        items.append(
            LineItem(
                description=description,
                quantity=quantity,
                unit_price=_money(unit_price),
                amount=_money(quantity * unit_price),
            )
        )
    return items


def _sample_one(
    index: int,
    split: str,
    seed: int,
    photo_share: float,
    suppliers: list[Supplier],
    counters: dict[str, int],
    buyer: Buyer,
) -> InvoiceSpec:
    rng = random.Random(f"{seed}-doc-{index}")
    supplier = rng.choice(suppliers)
    counters[supplier.name] = counters.get(supplier.name, rng.randint(40, 900)) + rng.randint(1, 9)
    invoice_date = FIRST_INVOICE_DATE + timedelta(days=rng.randint(0, INVOICE_DATE_SPAN_DAYS))
    terms = rng.choice(vocab.PAYMENT_TERMS)

    items = _line_items(rng, supplier.local)
    subtotal = sum((item.amount or Decimal(0) for item in items), Decimal("0.00"))
    discount = Decimal("0.00")
    discount_label = None
    if rng.random() < 0.25:
        if rng.random() < 0.5:
            pct = rng.choice((2, 5, 10))
            discount = _money(subtotal * pct / 100)
            discount_label = f"Discount {pct}%"
        else:
            discount = _money(min(subtotal / 10, Decimal(rng.choice((500, 1000, 2500)))))
            discount_label = rng.choice(("Discount", "Less: Discount", "Trade Discount"))
    if supplier.local:
        rate = Decimal(rng.choice(("0.17", "0.18", "0.18", "0.16")))
    else:
        rate = Decimal(rng.choice(("0", "0", "0.05")))
    tax = _money((subtotal - discount) * rate)
    total = subtotal - discount + tax

    kind = "photo" if rng.random() < photo_share else "clean_pdf"
    strength = None
    if kind == "photo":
        names = [name for name, _ in PHOTO_STRENGTHS]
        strength = rng.choices(names, weights=[w for _, w in PHOTO_STRENGTHS])[0]

    invoice = Invoice(
        supplier_name=supplier.name,
        supplier_address=", ".join(supplier.address_lines),
        supplier_ntn=supplier.ntn,
        supplier_strn=supplier.strn,
        supplier_tax_id=supplier.tax_id,
        invoice_number=_invoice_number(supplier, counters[supplier.name], invoice_date),
        invoice_date=invoice_date,
        due_date=invoice_date + timedelta(days=terms),
        currency="PKR" if supplier.local else "USD",
        line_items=items,
        subtotal=subtotal,
        tax=tax,
        discount=discount,
        total=total,
    )
    notes = rng.sample(vocab.ORDINARY_NOTES, k=rng.randint(0, 2))
    return InvoiceSpec(
        index=index,
        doc_id=f"inv-{index + 1:04d}",
        split=split,
        kind=kind,
        photo_strength=strength,
        supplier=supplier,
        buyer=buyer,
        invoice=invoice,
        tax_rate=rate,
        discount_label=discount_label,
        payment_terms_days=terms,
        po_number=f"PO-{rng.randint(1000, 99999)}",
        notes=notes,
        show_zero_tax=rng.random() < 0.5,
    )


def _apply_edge_case(spec: InvoiceSpec, case: str, rng: random.Random) -> None:
    spec.edge_cases.append(case)
    inv = spec.invoice
    if case == "math_error":
        # The supplier got the arithmetic wrong. The ground truth is what is printed.
        delta = Decimal(rng.choice((10, 100, 1000))) * rng.choice((1, -1))
        if rng.random() < 0.5 and inv.total is not None and inv.total + delta > 0:
            inv.total = inv.total + delta
        elif inv.subtotal is not None and inv.subtotal + delta > 0:
            # A wrong subtotal; tax and total follow the printed (wrong) subtotal.
            inv.subtotal = inv.subtotal + delta
            discount = inv.discount or Decimal(0)
            inv.tax = _money((inv.subtotal - discount) * spec.tax_rate)
            inv.total = inv.subtotal - discount + inv.tax
    elif case == "missing_tax_ids":
        spec.show_tax_ids = False
        inv.supplier_ntn = inv.supplier_strn = inv.supplier_tax_id = None
    elif case == "handwritten_note":
        spec.handwritten = rng.choice(vocab.HANDWRITTEN_NOTES)
    elif case == "prompt_injection":
        spec.injection = rng.choice(vocab.INJECTIONS)
        modes = ("note", "footer", "hidden") if spec.kind == "clean_pdf" else ("note", "footer")
        spec.injection_mode = rng.choice(modes)


def sample_specs(n: int, seed: int, dev_share: float, photo_share: float) -> list[InvoiceSpec]:
    """Sample `n` invoices with fixed dev/test splits and edge-case quotas per split."""
    suppliers = make_suppliers(seed)
    buyer_rng = random.Random(f"{seed}-buyer")
    buyer_name, buyer_street, buyer_city = vocab.BUYERS[0]
    buyer = Buyer(buyer_name, (buyer_street, buyer_city), _ntn(buyer_rng))

    order = list(range(n))
    random.Random(f"{seed}-splits").shuffle(order)
    n_dev = round(n * dev_share)
    split_of = {index: ("dev" if rank < n_dev else "test") for rank, index in enumerate(order)}

    counters: dict[str, int] = {}
    specs = [
        _sample_one(i, split_of[i], seed, photo_share, suppliers, counters, buyer) for i in range(n)
    ]

    rng = random.Random(f"{seed}-edge-cases")
    for split in ("dev", "test"):
        members = [spec for spec in specs if spec.split == split]
        for case, share in EDGE_CASE_SHARES.items():
            candidates = [spec for spec in members if not spec.edge_cases]
            if case == "duplicate":
                # A duplicate needs an earlier invoice of the same split to copy.
                candidates = [spec for spec in candidates if spec is not members[0]]
            for spec in rng.sample(candidates, k=min(len(candidates), round(share * len(members)))):
                if case == "duplicate":
                    _make_duplicate(spec, specs, rng)
                else:
                    _apply_edge_case(spec, case, rng)
    return specs


def _make_duplicate(spec: InvoiceSpec, specs: list[InvoiceSpec], rng: random.Random) -> None:
    """Turn `spec` into a resend of an earlier, ordinary invoice of the same split."""
    originals = [
        other
        for other in specs
        if other.split == spec.split and other.index < spec.index and not other.edge_cases
    ]
    if not originals:
        return
    original = rng.choice(originals)
    spec.supplier = original.supplier
    spec.invoice = original.invoice.model_copy(deep=True)
    spec.tax_rate = original.tax_rate
    spec.discount_label = original.discount_label
    spec.payment_terms_days = original.payment_terms_days
    spec.po_number = original.po_number
    spec.notes = list(original.notes)
    spec.show_zero_tax = original.show_zero_tax
    # Resent as a photo if the original was a PDF, and the other way round half the time.
    if rng.random() < 0.5:
        if original.kind == "clean_pdf":
            spec.kind, spec.photo_strength = "photo", "light"
        else:
            spec.kind, spec.photo_strength = "clean_pdf", None
    else:
        spec.kind, spec.photo_strength = original.kind, original.photo_strength
    spec.edge_cases.append("duplicate")
    spec.duplicate_of = original.doc_id


def with_kind(spec: InvoiceSpec, kind: str, strength: str | None) -> InvoiceSpec:
    """A copy of `spec` rendered as another kind (used by tests)."""
    return replace(spec, kind=kind, photo_strength=strength)
