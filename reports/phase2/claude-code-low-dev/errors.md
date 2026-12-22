# Error analysis

867 wrong fields in 180 documents.

| Field | Wrong | in clean PDFs | in photos |
|---|---|---|---|
| supplier_name | 73 | 38 | 35 |
| supplier_address | 73 | 38 | 35 |
| invoice_number | 73 | 38 | 35 |
| invoice_date | 73 | 38 | 35 |
| due_date | 73 | 38 | 35 |
| currency | 73 | 38 | 35 |
| subtotal | 73 | 38 | 35 |
| total | 73 | 38 | 35 |
| line_items | 73 | 38 | 35 |
| tax | 60 | 31 | 29 |
| supplier_ntn | 55 | 28 | 27 |
| supplier_strn | 55 | 28 | 27 |
| discount | 23 | 11 | 12 |
| supplier_tax_id | 17 | 9 | 8 |

## Examples (first 60)

| Doc | Kind | Photo | Edge cases | Field | Expected | Predicted | Failure |
|---|---|---|---|---|---|---|---|
| inv-0143 | photo | heavy |  | supplier_ntn | 2515585-0 | (empty) |  |
| inv-0143 | photo | heavy |  | supplier_strn | 32-20-7244-367-07 | (empty) |  |
| inv-0145 | photo | heavy |  | supplier_ntn | 2515585-0 | (empty) |  |
| inv-0145 | photo | heavy |  | supplier_strn | 32-20-7244-367-07 | (empty) |  |
| inv-0172 | photo | light |  | supplier_name | Wendrix Engineering Works | (empty) | transient |
| inv-0172 | photo | light |  | supplier_address | Office 23, 10th Floor, City Tower, Main Road, Lahore | (empty) | transient |
| inv-0172 | photo | light |  | supplier_ntn | 2616573-6 | (empty) | transient |
| inv-0172 | photo | light |  | supplier_strn | 17-31-6267-208-11 | (empty) | transient |
| inv-0172 | photo | light |  | invoice_number | SI/26-27/0684 | (empty) | transient |
| inv-0172 | photo | light |  | invoice_date | 2026-09-29 | (empty) | transient |
| inv-0172 | photo | light |  | due_date | 2026-11-28 | (empty) | transient |
| inv-0172 | photo | light |  | currency | PKR | (empty) | transient |
| inv-0172 | photo | light |  | subtotal | 3544176.00 | (empty) | transient |
| inv-0172 | photo | light |  | tax | 637951.68 | (empty) | transient |
| inv-0172 | photo | light |  | total | 4182127.68 | (empty) | transient |
| inv-0172 | photo | light |  | line_items | 26 lines | 0 lines | transient |
| inv-0174 | clean_pdf |  |  | supplier_name | Zarvento Office Solutions | (empty) | transient |
| inv-0174 | clean_pdf |  |  | supplier_address | House 210, Street 26, Phase 1, Faisalabad | (empty) | transient |
| inv-0174 | clean_pdf |  |  | supplier_ntn | 5448220-0 | (empty) | transient |
| inv-0174 | clean_pdf |  |  | supplier_strn | 03-70-3815-367-56 | (empty) | transient |
| inv-0174 | clean_pdf |  |  | invoice_number | INV-2026-00794 | (empty) | transient |
| inv-0174 | clean_pdf |  |  | invoice_date | 2026-03-13 | (empty) | transient |
| inv-0174 | clean_pdf |  |  | due_date | 2026-04-12 | (empty) | transient |
| inv-0174 | clean_pdf |  |  | currency | PKR | (empty) | transient |
| inv-0174 | clean_pdf |  |  | subtotal | 835936.00 | (empty) | transient |
| inv-0174 | clean_pdf |  |  | tax | 135421.63 | (empty) | transient |
| inv-0174 | clean_pdf |  |  | discount | 83593.60 | (empty) | transient |
| inv-0174 | clean_pdf |  |  | total | 887764.03 | (empty) | transient |
| inv-0174 | clean_pdf |  |  | line_items | 7 lines | 0 lines | transient |
| inv-0176 | clean_pdf |  | math_error | supplier_name | Sarvoni Components Ltd. | (empty) | transient |
| inv-0176 | clean_pdf |  | math_error | supplier_address | 16 Harbour Road, Block 25, Singapore | (empty) | transient |
| inv-0176 | clean_pdf |  | math_error | supplier_tax_id | SG669632027 | (empty) | transient |
| inv-0176 | clean_pdf |  | math_error | invoice_number | SC-INV-0780 | (empty) | transient |
| inv-0176 | clean_pdf |  | math_error | invoice_date | 2025-06-05 | (empty) | transient |
| inv-0176 | clean_pdf |  | math_error | due_date | 2025-07-05 | (empty) | transient |
| inv-0176 | clean_pdf |  | math_error | currency | USD | (empty) | transient |
| inv-0176 | clean_pdf |  | math_error | subtotal | 5464.61 | (empty) | transient |
| inv-0176 | clean_pdf |  | math_error | total | 5464.61 | (empty) | transient |
| inv-0176 | clean_pdf |  | math_error | line_items | 8 lines | 0 lines | transient |
| inv-0178 | clean_pdf |  |  | supplier_name | Marvessa Distributors | (empty) | transient |
| inv-0178 | clean_pdf |  |  | supplier_address | 139-A, Street 6, Block E, Multan | (empty) | transient |
| inv-0178 | clean_pdf |  |  | supplier_ntn | 1338912-4 | (empty) | transient |
| inv-0178 | clean_pdf |  |  | supplier_strn | 17-77-6750-415-46 | (empty) | transient |
| inv-0178 | clean_pdf |  |  | invoice_number | B-0729/2026 | (empty) | transient |
| inv-0178 | clean_pdf |  |  | invoice_date | 2026-07-19 | (empty) | transient |
| inv-0178 | clean_pdf |  |  | due_date | 2026-09-02 | (empty) | transient |
| inv-0178 | clean_pdf |  |  | currency | PKR | (empty) | transient |
| inv-0178 | clean_pdf |  |  | subtotal | 388370.00 | (empty) | transient |
| inv-0178 | clean_pdf |  |  | tax | 69906.60 | (empty) | transient |
| inv-0178 | clean_pdf |  |  | total | 458276.60 | (empty) | transient |
| inv-0178 | clean_pdf |  |  | line_items | 5 lines | 0 lines | transient |
| inv-0179 | clean_pdf |  |  | supplier_name | Korvex Distributors | (empty) | transient |
| inv-0179 | clean_pdf |  |  | supplier_address | House 123, Street 31, Phase 8, Islamabad | (empty) | transient |
| inv-0179 | clean_pdf |  |  | supplier_ntn | 4443146-1 | (empty) | transient |
| inv-0179 | clean_pdf |  |  | supplier_strn | 32-11-4645-606-30 | (empty) | transient |
| inv-0179 | clean_pdf |  |  | invoice_number | KD-INV-0407 | (empty) | transient |
| inv-0179 | clean_pdf |  |  | invoice_date | 2026-01-29 | (empty) | transient |
| inv-0179 | clean_pdf |  |  | due_date | 2026-03-30 | (empty) | transient |
| inv-0179 | clean_pdf |  |  | currency | PKR | (empty) | transient |
| inv-0179 | clean_pdf |  |  | subtotal | 33685.00 | (empty) | transient |
