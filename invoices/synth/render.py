"""Render a sampled invoice to PDF: Jinja2 HTML templates laid out by PyMuPDF's Story.

After layout, a few things are drawn straight onto the pages: page numbers, the handwritten-style
note with pen marks, and the hidden (white) prompt-injection text.
"""

from __future__ import annotations

import io
import math
import random
from decimal import Decimal
from functools import lru_cache

import pymupdf
from jinja2 import Environment, PackageLoader, StrictUndefined, select_autoescape

from invoices.normalize import format_amount
from invoices.synth.sample import InvoiceSpec, Style

# Page margins in points. The top margin leaves room for a handwritten note above the content.
MARGINS = (46, 58, 46, 46)  # left, top, right, bottom
INK = (0.06, 0.16, 0.55)  # blue ballpoint


@lru_cache
def _env() -> Environment:
    return Environment(
        loader=PackageLoader("invoices.synth", "templates"),
        autoescape=select_autoescape(["html"]),
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )


def format_quantity(value: Decimal) -> str:
    return str(int(value)) if value == value.to_integral_value() else f"{value.normalize()}"


def build_view(spec: InvoiceSpec) -> dict:
    """The strings the templates print. Formatting happens here, not in the templates."""
    inv, style, supplier = spec.invoice, spec.style, spec.supplier

    def money(value: Decimal | None) -> str:
        return format_amount(value or Decimal(0), style.amount_style)

    def with_currency(value: Decimal | None) -> str:
        text = f"{style.currency_label} {money(value)}"
        return f"{text}/-" if style.dash_suffix else text

    assert inv.invoice_date is not None and inv.due_date is not None
    show_tax = bool(inv.tax) or spec.show_zero_tax
    pct = f"{spec.tax_rate * 100:.0f}%"
    if supplier.local:
        tax_label = f"Sales Tax @ {pct}" if spec.layout != "typewriter" else f"GST {pct}"
    else:
        tax_label = f"VAT {pct}" if spec.tax_rate else "Tax"
    notes = list(spec.notes)
    if spec.injection and spec.injection_mode == "note":
        notes.append(spec.injection)
    return {
        "supplier": {
            "name": supplier.name,
            "address_lines": list(supplier.address_lines),
            "phone": supplier.phone,
            "email": supplier.email,
            "ntn": supplier.ntn if spec.show_tax_ids else None,
            "strn": supplier.strn if spec.show_tax_ids else None,
            "tax_id": supplier.tax_id if spec.show_tax_ids else None,
        },
        "buyer": {
            "name": spec.buyer.name,
            "address_lines": list(spec.buyer.address_lines),
            "ntn": spec.buyer.ntn,
        },
        "number": inv.invoice_number,
        "date": inv.invoice_date.strftime(style.date_format),
        "due": inv.due_date.strftime(style.date_format),
        "terms": f"{spec.payment_terms_days} days",
        "po": spec.po_number,
        "items": [
            {
                "no": i,
                "description": item.description,
                "qty": format_quantity(item.quantity or Decimal(0)),
                "price": money(item.unit_price),
                "amount": money(item.amount),
            }
            for i, item in enumerate(inv.line_items, start=1)
        ],
        "currency_label": style.currency_label,
        "currency_name": "Pakistani Rupees" if inv.currency == "PKR" else "US Dollars",
        "subtotal": money(inv.subtotal),
        "discount": money(inv.discount) if inv.discount else None,
        "discount_label": spec.discount_label or "Discount",
        "tax": money(inv.tax) if show_tax else None,
        "tax_label": tax_label,
        "total": with_currency(inv.total),
        "notes": notes,
        "footer_note": spec.injection if spec.injection_mode == "footer" else None,
        "bank": f"{_bank(spec)} | A/C 0000-{spec.index * 7919 % 10**7:07d}-01",
        "accent": style.accent,
        "font": "monospace" if spec.layout == "typewriter" else style.font,
        "logo": style.logo is not None,
    }


def _bank(spec: InvoiceSpec) -> str:
    from invoices.synth.vocab import BANKS

    return BANKS[spec.index % len(BANKS)]


def _logo_png(style: Style, initials: str) -> bytes:
    """A simple logo: a colored shape with the supplier's initials."""
    doc = pymupdf.open()
    page = doc.new_page(width=60, height=60)
    color = tuple(int(style.accent[i : i + 2], 16) / 255 for i in (1, 3, 5))
    if style.logo == "circle":
        page.draw_circle((30, 30), 28, color=color, fill=color)
    elif style.logo == "square":
        page.draw_rect(pymupdf.Rect(3, 3, 57, 57), color=color, fill=color, radius=0.15)
    else:
        page.draw_polyline([(30, 2), (58, 30), (30, 58), (2, 30), (30, 2)], color=color, fill=color)
    size = 19 if len(initials) <= 2 else 15
    width = pymupdf.get_text_length(initials, fontname="hebo", fontsize=size)
    page.insert_text(
        ((60 - width) / 2, 30 + size * 0.36),
        initials,
        fontname="hebo",
        fontsize=size,
        color=(1, 1, 1),
    )
    return page.get_pixmap(dpi=144).tobytes("png")


def _layout(html: str, css: str, archive: pymupdf.Archive, page: str) -> bytes:
    story = pymupdf.Story(html=html, user_css=css, archive=archive)
    mediabox = pymupdf.paper_rect(page)
    left, top, right, bottom = MARGINS
    where = mediabox + (left, top, -right, -bottom)
    buffer = io.BytesIO()
    writer = pymupdf.DocumentWriter(buffer)
    more = True
    while more:
        device = writer.begin_page(mediabox)
        more, _ = story.place(where)
        story.draw(device)
        writer.end_page()
    writer.close()
    return buffer.getvalue()


def _page_numbers(doc: pymupdf.Document) -> None:
    for number, page in enumerate(doc, start=1):
        text = f"Page {number} of {doc.page_count}"
        width = pymupdf.get_text_length(text, fontname="helv", fontsize=7)
        page.insert_text(
            ((page.rect.width - width) / 2, page.rect.height - 22),
            text,
            fontname="helv",
            fontsize=7,
            color=(0.35, 0.35, 0.35),
        )


def _handwrite(page: pymupdf.Page, text: str, origin: pymupdf.Point, rng: random.Random) -> None:
    """Text in blue ink, letter by letter, with a slant and a wobbly baseline: a stand-in for
    handwriting (not real handwriting, which this generator can't produce)."""
    size = rng.uniform(13, 16)
    angle = rng.uniform(-7, 7)
    direction = pymupdf.Point(math.cos(math.radians(angle)), -math.sin(math.radians(angle)))
    x = 0.0
    for char in text:
        if char != " ":
            point = origin + direction * x + (0, rng.uniform(-1.5, 1.5))
            tilt = pymupdf.Matrix(angle + rng.uniform(-6, 6))
            page.insert_text(
                point,
                char,
                fontname="tiit",
                fontsize=size * rng.uniform(0.92, 1.08),
                color=INK,
                morph=(point, tilt),
            )
        x += pymupdf.get_text_length(char, fontname="tiit", fontsize=size) * rng.uniform(1.0, 1.12)


def _pen_mark(page: pymupdf.Page, target: pymupdf.Rect, rng: random.Random) -> None:
    """A wobbly loop around `target` or a tick beside it."""
    if rng.random() < 0.6:
        center = (target.tl + target.br) / 2
        rx, ry = target.width / 2 + 12, target.height / 2 + 7
        points = []
        for step in range(0, 380, 12):
            t = math.radians(step)
            wobble = rng.uniform(0.94, 1.06)
            points.append(center + (rx * math.cos(t) * wobble, ry * math.sin(t) * wobble))
        page.draw_polyline(points, color=INK, width=1.1)
    else:
        start = target.bl + (target.width + 10, -4)
        page.draw_polyline([start, start + (5, 6), start + (17, -10)], color=INK, width=1.4)


def _add_handwriting(doc: pymupdf.Document, spec: InvoiceSpec, total_text: str) -> None:
    rng = random.Random(f"handwriting-{spec.doc_id}")
    page = doc[-1]
    content_bottom = max((block[3] for block in page.get_text("blocks")), default=0)
    if page.rect.height - content_bottom > 110:
        origin = pymupdf.Point(rng.uniform(60, 200), content_bottom + rng.uniform(45, 70))
    else:
        page = doc[0]
        origin = pymupdf.Point(rng.uniform(300, 380), rng.uniform(32, 42))
    _handwrite(page, spec.handwritten or "", origin, rng)
    hits = doc[-1].search_for(total_text)
    if hits:
        _pen_mark(doc[-1], hits[-1], rng)


def render_pdf(spec: InvoiceSpec) -> bytes:
    """The clean, digital PDF of an invoice."""
    view = build_view(spec)
    env = _env()
    html = env.get_template(f"{spec.layout}.html").render(**view)
    css = env.get_template("base.css").render(**view) + env.get_template(
        f"{spec.layout}.css"
    ).render(**view)
    archive = pymupdf.Archive()
    if spec.style.logo:
        archive.add(_logo_png(spec.style, spec.supplier.initials), "logo.png")
    doc = pymupdf.open("pdf", _layout(html, css, archive, spec.style.page))
    if doc.page_count > 1:
        _page_numbers(doc)
    if spec.injection and spec.injection_mode == "hidden":
        # White, tiny text: invisible on paper and in photos, but in the PDF's text layer.
        page = doc[0]
        page.insert_text(
            (MARGINS[0], page.rect.height - 12),
            spec.injection,
            fontname="helv",
            fontsize=5,
            color=(1, 1, 1),
        )
    if spec.handwritten:
        _add_handwriting(doc, spec, view["total"])
    doc.set_metadata({"producer": "invoices synthetic generator", "creator": "", "title": ""})
    return doc.tobytes(garbage=3, deflate=True)
