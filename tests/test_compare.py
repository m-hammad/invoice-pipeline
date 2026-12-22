from decimal import Decimal

from invoices.evaluation.compare import compare
from invoices.schema import Invoice, LineItem


def truth() -> Invoice:
    return Invoice(
        supplier_name="Halvero Office Solutions",
        supplier_ntn="1757894-8",
        invoice_number="HO-INV-0242",
        currency="PKR",
        line_items=[
            LineItem(
                description="Packing Tape",
                quantity=Decimal(2),
                unit_price=Decimal("10.00"),
                amount=Decimal("20.00"),
            ),
            LineItem(
                description="Mouse",
                quantity=Decimal(1),
                unit_price=Decimal("5.00"),
                amount=Decimal("5.00"),
            ),
        ],
        subtotal=Decimal("25.00"),
        tax=Decimal("0.00"),
        discount=Decimal("0.00"),
        total=Decimal("25.00"),
    )


def test_identical_invoice_is_fully_correct():
    result = compare(truth(), truth())
    assert result.fully_correct
    assert result.lines.true_positives == 2


def test_empty_prediction_scores_nothing():
    result = compare(truth(), Invoice())
    assert all(ok is False for ok in result.scored.values())
    assert "tax" not in result.scored  # 0 vs nothing: nothing to read, not scored


def test_formatting_differences_are_ignored():
    pred = truth().model_copy(
        update={
            "supplier_name": "HALVERO OFFICE SOLUTIONS.",
            "supplier_ntn": "17578948",
            "tax": None,
            "line_items": list(reversed(truth().line_items)),
        }
    )
    assert compare(truth(), pred).fully_correct


def test_invented_value_is_wrong():
    pred = truth().model_copy(update={"supplier_tax_id": "X-1"})
    result = compare(truth(), pred)
    assert result.fields["supplier_tax_id"] is False
    assert result.fields["supplier_strn"] is None


def test_line_items_need_every_line():
    pred = truth().model_copy(update={"line_items": truth().line_items[:1]})
    result = compare(truth(), pred)
    assert result.fields["line_items"] is False
    assert result.lines.true_positives == 1
