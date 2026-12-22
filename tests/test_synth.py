from collections import Counter
from decimal import Decimal

import pymupdf

from invoices.documents import SourceDocument
from invoices.normalize import format_amount
from invoices.synth.generate import load_records
from invoices.synth.render import render_pdf
from invoices.synth.sample import LAYOUTS, sample_specs


def test_sampling_is_deterministic_and_split():
    a = sample_specs(60, seed=3, dev_share=0.6, photo_share=0.5)
    b = sample_specs(60, seed=3, dev_share=0.6, photo_share=0.5)
    assert [s.invoice for s in a] == [s.invoice for s in b]
    assert Counter(s.split for s in a) == {"dev": 36, "test": 24}
    assert {s.layout for s in a} == set(LAYOUTS)


def test_ground_truth_adds_up_except_math_errors():
    for spec in sample_specs(120, seed=5, dev_share=0.6, photo_share=0.4):
        inv = spec.invoice
        lines = sum(item.amount for item in inv.line_items)
        adds_up = lines == inv.subtotal and inv.subtotal - inv.discount + inv.tax == inv.total
        assert adds_up != ("math_error" in spec.edge_cases), spec.doc_id


def test_missing_tax_ids_have_none():
    specs = sample_specs(200, seed=11, dev_share=0.6, photo_share=0.4)
    missing = [s for s in specs if "missing_tax_ids" in s.edge_cases]
    assert missing
    for spec in missing:
        inv = spec.invoice
        assert (
            inv.supplier_ntn is None and inv.supplier_strn is None and inv.supplier_tax_id is None
        )


def test_pdf_text_layer_shows_printed_values():
    spec = sample_specs(6, seed=1, dev_share=0.5, photo_share=0.0)[0]
    text = pymupdf.open("pdf", render_pdf(spec))[0].get_text()
    assert spec.invoice.invoice_number in text
    assert spec.invoice.line_items[0].description in text


def test_amount_formats():
    assert format_amount(Decimal("1234567.5"), "lakh") == "12,34,567.50"
    assert format_amount(Decimal("1234567.5"), "grouped") == "1,234,567.50"
    assert format_amount(Decimal("999.5"), "lakh") == "999.50"


def test_generated_files_open(tiny_dataset):
    records = load_records(tiny_dataset)
    assert len(records) == 10
    kinds = {r.kind for r in records}
    assert kinds == {"clean_pdf", "photo"}
    for record in records:
        doc = SourceDocument.from_path(tiny_dataset / record.file)
        assert doc.media_type == record.media_type
        assert doc.page_count == record.pages
        if record.kind == "photo":
            assert doc.text_layer() is None  # photos have no text layer
