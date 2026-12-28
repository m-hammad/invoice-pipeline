from datetime import date
from decimal import Decimal

import pytest

from invoices.normalize import (
    clean_invoice_number,
    id_key,
    parse_amount,
    parse_currency,
    parse_date,
    parse_quantity,
    text_key,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1,24,560.80", Decimal("124560.80")),
        ("Rs. 7,63,161.75/-", Decimal("763161.75")),
        ("$ 11,775.91", Decimal("11775.91")),
        ("(250.00)", Decimal("-250.00")),
        (1234.5, Decimal("1234.50")),
        ("", None),
        ("n/a", None),
    ],
)
def test_parse_amount(raw, expected):
    assert parse_amount(raw) == expected


@pytest.mark.parametrize(
    ("raw", "shown"),
    [
        ("50", "50"),
        (100.0, "100"),
        ("1,000", "1000"),
        ("12.50", "12.5"),
        (0.125, "0.125"),
        (0, "0"),
    ],
)
def test_a_quantity_is_shown_in_plain_digits_and_read_back(raw, shown):
    quantity = parse_quantity(raw)
    assert str(quantity) == shown  # not 5E+1
    assert parse_quantity(shown) == quantity


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2025-09-30", date(2025, 9, 30)),
        ("12.03.2025", date(2025, 3, 12)),
        ("04 June 2025", date(2025, 6, 4)),
        ("14/02/2026", date(2026, 2, 14)),
        ("3rd Sept 2026", date(2026, 9, 3)),
        ("not a date", None),
    ],
)
def test_parse_date(raw, expected):
    assert parse_date(raw) == expected


def test_keys_and_labels():
    assert text_key("Halvero  Office-Solutions.") == "halvero office solutions"
    assert id_key("12-10-6390-094-25") == "121063900942" + "5"
    assert clean_invoice_number("Invoice No. HO-INV-0242") == "HO-INV-0242"
    assert parse_currency("Rs.") == "PKR"
    assert parse_currency("US$") == "USD"
