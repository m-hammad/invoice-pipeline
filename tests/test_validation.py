from datetime import date
from decimal import Decimal

from invoices.schema import Invoice, LineItem
from invoices.validation import duplicate_key, validate


def good() -> Invoice:
    return Invoice(
        supplier_name="Kelmora Traders",
        supplier_ntn="1757894-8",
        supplier_strn="12-10-6390-094-25",
        invoice_number="KT-0042",
        invoice_date=date(2025, 3, 1),
        due_date=date(2025, 3, 31),
        currency="PKR",
        line_items=[
            LineItem(
                description="Tape",
                quantity=Decimal(2),
                unit_price=Decimal("50.00"),
                amount=Decimal("100.00"),
            ),
            LineItem(
                description="Mouse",
                quantity=Decimal(1),
                unit_price=Decimal("900.00"),
                amount=Decimal("900.00"),
            ),
        ],
        subtotal=Decimal("1000.00"),
        discount=Decimal("0.00"),
        tax=Decimal("170.00"),
        total=Decimal("1170.00"),
    )


def failed(invoice: Invoice, **kwargs) -> set[str]:
    return {c.name for c in validate(invoice, today=date(2026, 1, 1), **kwargs).failed}


def test_good_invoice_passes():
    assert failed(good()) == set()


def test_totals_that_dont_add_up_fail():
    assert failed(good().model_copy(update={"total": Decimal("1270.00")})) == {"totals_add_up"}
    assert "line_items_sum" in failed(good().model_copy(update={"subtotal": Decimal("990.00")}))


def test_line_arithmetic():
    lines = good().line_items
    lines[0] = lines[0].model_copy(update={"quantity": Decimal(3)})
    assert failed(good().model_copy(update={"line_items": lines})) == {"line_amounts"}


def test_dates_and_tax_ids():
    assert failed(good().model_copy(update={"due_date": date(2025, 2, 1)})) == {"due_after_invoice"}
    assert failed(
        good().model_copy(update={"invoice_date": date(2027, 1, 1), "due_date": date(2027, 2, 1)})
    ) == {"invoice_date_plausible"}
    no_ids = good().model_copy(update={"supplier_ntn": None, "supplier_strn": None})
    assert failed(no_ids) == {"tax_id_present"}
    assert failed(good().model_copy(update={"supplier_ntn": "12345"})) == {"ntn_format"}


def test_missing_required_and_duplicates():
    assert "required_fields" in failed(good().model_copy(update={"total": None}))
    assert failed(good(), known_invoices={duplicate_key(good())}) == {"not_duplicate"}


def test_rule_state_for_confidence():
    validation = validate(
        good().model_copy(update={"total": Decimal("1.00")}), today=date(2026, 1, 1)
    )
    assert validation.rule_state("total") == "fail"
    assert validation.rule_state("line_items") == "pass"
    assert validation.rule_state("supplier_name") == "none"
