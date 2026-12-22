# Error analysis

1414 wrong fields in 120 documents.

| Field | Wrong | in clean PDFs | in photos |
|---|---|---|---|
| supplier_name | 120 | 62 | 58 |
| supplier_address | 120 | 62 | 58 |
| invoice_number | 120 | 62 | 58 |
| invoice_date | 120 | 62 | 58 |
| due_date | 120 | 62 | 58 |
| currency | 120 | 62 | 58 |
| subtotal | 120 | 62 | 58 |
| total | 120 | 62 | 58 |
| line_items | 120 | 62 | 58 |
| tax | 97 | 47 | 50 |
| supplier_ntn | 84 | 41 | 43 |
| supplier_strn | 84 | 41 | 43 |
| discount | 39 | 19 | 20 |
| supplier_tax_id | 30 | 17 | 13 |

## Examples (first 60)

| Doc | Kind | Photo | Edge cases | Field | Expected | Predicted | Failure |
|---|---|---|---|---|---|---|---|
| inv-0001 | clean_pdf |  |  | supplier_name | Varnoss Office Solutions | (empty) |  |
| inv-0001 | clean_pdf |  |  | supplier_address | Godown 37, Warehouse Lane 19, Islamabad | (empty) |  |
| inv-0001 | clean_pdf |  |  | supplier_ntn | 9174427-4 | (empty) |  |
| inv-0001 | clean_pdf |  |  | supplier_strn | 03-46-3129-165-59 | (empty) |  |
| inv-0001 | clean_pdf |  |  | invoice_number | INV-2026-00126 | (empty) |  |
| inv-0001 | clean_pdf |  |  | invoice_date | 2026-07-31 | (empty) |  |
| inv-0001 | clean_pdf |  |  | due_date | 2026-08-14 | (empty) |  |
| inv-0001 | clean_pdf |  |  | currency | PKR | (empty) |  |
| inv-0001 | clean_pdf |  |  | subtotal | 107380.00 | (empty) |  |
| inv-0001 | clean_pdf |  |  | tax | 17180.80 | (empty) |  |
| inv-0001 | clean_pdf |  |  | total | 124560.80 | (empty) |  |
| inv-0001 | clean_pdf |  |  | line_items | 2 lines | 0 lines |  |
| inv-0004 | clean_pdf |  |  | supplier_name | Ivoreen Enterprises | (empty) |  |
| inv-0004 | clean_pdf |  |  | supplier_address | Godown 8, Warehouse Lane 20, Quetta | (empty) |  |
| inv-0004 | clean_pdf |  |  | supplier_ntn | 2982181-3 | (empty) |  |
| inv-0004 | clean_pdf |  |  | supplier_strn | 17-01-0463-279-63 | (empty) |  |
| inv-0004 | clean_pdf |  |  | invoice_number | 0000442 | (empty) |  |
| inv-0004 | clean_pdf |  |  | invoice_date | 2025-06-04 | (empty) |  |
| inv-0004 | clean_pdf |  |  | due_date | 2025-07-04 | (empty) |  |
| inv-0004 | clean_pdf |  |  | currency | PKR | (empty) |  |
| inv-0004 | clean_pdf |  |  | subtotal | 652275.00 | (empty) |  |
| inv-0004 | clean_pdf |  |  | tax | 110886.75 | (empty) |  |
| inv-0004 | clean_pdf |  |  | total | 763161.75 | (empty) |  |
| inv-0004 | clean_pdf |  |  | line_items | 5 lines | 0 lines |  |
| inv-0008 | clean_pdf |  |  | supplier_name | Mirvaan & Sons | (empty) |  |
| inv-0008 | clean_pdf |  |  | supplier_address | 213-D, Street 10, Block G, Quetta | (empty) |  |
| inv-0008 | clean_pdf |  |  | supplier_ntn | 5753417-0 | (empty) |  |
| inv-0008 | clean_pdf |  |  | supplier_strn | 17-45-3553-573-34 | (empty) |  |
| inv-0008 | clean_pdf |  |  | invoice_number | B-0316/2025 | (empty) |  |
| inv-0008 | clean_pdf |  |  | invoice_date | 2025-11-27 | (empty) |  |
| inv-0008 | clean_pdf |  |  | due_date | 2025-12-12 | (empty) |  |
| inv-0008 | clean_pdf |  |  | currency | PKR | (empty) |  |
| inv-0008 | clean_pdf |  |  | subtotal | 124585.00 | (empty) |  |
| inv-0008 | clean_pdf |  |  | tax | 22425.30 | (empty) |  |
| inv-0008 | clean_pdf |  |  | total | 147010.30 | (empty) |  |
| inv-0008 | clean_pdf |  |  | line_items | 3 lines | 0 lines |  |
| inv-0010 | clean_pdf |  |  | supplier_name | Quorvan Steel Works | (empty) |  |
| inv-0010 | clean_pdf |  |  | supplier_address | Plot 88, Sector 26-B, Industrial Area, Quetta | (empty) |  |
| inv-0010 | clean_pdf |  |  | supplier_ntn | 3225417-4 | (empty) |  |
| inv-0010 | clean_pdf |  |  | supplier_strn | 1741287477252 | (empty) |  |
| inv-0010 | clean_pdf |  |  | invoice_number | INV-2025-00092 | (empty) |  |
| inv-0010 | clean_pdf |  |  | invoice_date | 2025-01-11 | (empty) |  |
| inv-0010 | clean_pdf |  |  | due_date | 2025-02-25 | (empty) |  |
| inv-0010 | clean_pdf |  |  | currency | PKR | (empty) |  |
| inv-0010 | clean_pdf |  |  | subtotal | 1918756.00 | (empty) |  |
| inv-0010 | clean_pdf |  |  | tax | 345376.08 | (empty) |  |
| inv-0010 | clean_pdf |  |  | total | 2264132.08 | (empty) |  |
| inv-0010 | clean_pdf |  |  | line_items | 12 lines | 0 lines |  |
| inv-0012 | photo | heavy | math_error | supplier_name | Varnoss Office Solutions | (empty) |  |
| inv-0012 | photo | heavy | math_error | supplier_address | Godown 37, Warehouse Lane 19, Islamabad | (empty) |  |
| inv-0012 | photo | heavy | math_error | supplier_ntn | 9174427-4 | (empty) |  |
| inv-0012 | photo | heavy | math_error | supplier_strn | 03-46-3129-165-59 | (empty) |  |
| inv-0012 | photo | heavy | math_error | invoice_number | INV-2025-00129 | (empty) |  |
| inv-0012 | photo | heavy | math_error | invoice_date | 2025-03-10 | (empty) |  |
| inv-0012 | photo | heavy | math_error | due_date | 2025-03-25 | (empty) |  |
| inv-0012 | photo | heavy | math_error | currency | PKR | (empty) |  |
| inv-0012 | photo | heavy | math_error | subtotal | 485985.00 | (empty) |  |
| inv-0012 | photo | heavy | math_error | tax | 87477.30 | (empty) |  |
| inv-0012 | photo | heavy | math_error | total | 573462.30 | (empty) |  |
| inv-0012 | photo | heavy | math_error | line_items | 3 lines | 0 lines |  |
