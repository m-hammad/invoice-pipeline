# Error analysis

2092 wrong fields in 180 documents.

| Field | Wrong | in clean PDFs | in photos |
|---|---|---|---|
| supplier_name | 180 | 102 | 78 |
| supplier_address | 180 | 102 | 78 |
| invoice_number | 180 | 102 | 78 |
| invoice_date | 180 | 102 | 78 |
| due_date | 180 | 102 | 78 |
| currency | 180 | 102 | 78 |
| subtotal | 180 | 102 | 78 |
| total | 180 | 102 | 78 |
| line_items | 180 | 102 | 78 |
| tax | 137 | 77 | 60 |
| supplier_ntn | 119 | 68 | 51 |
| supplier_strn | 119 | 68 | 51 |
| supplier_tax_id | 52 | 29 | 23 |
| discount | 45 | 22 | 23 |

## Examples (first 60)

| Doc | Kind | Photo | Edge cases | Field | Expected | Predicted | Failure |
|---|---|---|---|---|---|---|---|
| inv-0002 | clean_pdf |  |  | supplier_name | Amberlo Technologies Pte. Ltd. | (empty) |  |
| inv-0002 | clean_pdf |  |  | supplier_address | 165 Harbour Road, Block 12, Shenzhen, China | (empty) |  |
| inv-0002 | clean_pdf |  |  | supplier_tax_id | CN-841890884 | (empty) |  |
| inv-0002 | clean_pdf |  |  | invoice_number | SI/26-27/0183 | (empty) |  |
| inv-0002 | clean_pdf |  |  | invoice_date | 2026-10-07 | (empty) |  |
| inv-0002 | clean_pdf |  |  | due_date | 2026-10-22 | (empty) |  |
| inv-0002 | clean_pdf |  |  | currency | USD | (empty) |  |
| inv-0002 | clean_pdf |  |  | subtotal | 7728.38 | (empty) |  |
| inv-0002 | clean_pdf |  |  | total | 7728.38 | (empty) |  |
| inv-0002 | clean_pdf |  |  | line_items | 7 lines | 0 lines |  |
| inv-0003 | clean_pdf |  |  | supplier_name | Halvero Office Solutions | (empty) |  |
| inv-0003 | clean_pdf |  |  | supplier_address | Shop 178, Ground Floor, Halvero Trade Centre, Rawalpindi | (empty) |  |
| inv-0003 | clean_pdf |  |  | supplier_ntn | 1757894-8 | (empty) |  |
| inv-0003 | clean_pdf |  |  | supplier_strn | 12-10-6390-094-25 | (empty) |  |
| inv-0003 | clean_pdf |  |  | invoice_number | HO-INV-0242 | (empty) |  |
| inv-0003 | clean_pdf |  |  | invoice_date | 2025-09-30 | (empty) |  |
| inv-0003 | clean_pdf |  |  | due_date | 2025-10-07 | (empty) |  |
| inv-0003 | clean_pdf |  |  | currency | PKR | (empty) |  |
| inv-0003 | clean_pdf |  |  | subtotal | 191080.00 | (empty) |  |
| inv-0003 | clean_pdf |  |  | tax | 31833.93 | (empty) |  |
| inv-0003 | clean_pdf |  |  | discount | 3821.60 | (empty) |  |
| inv-0003 | clean_pdf |  |  | total | 219092.33 | (empty) |  |
| inv-0003 | clean_pdf |  |  | line_items | 4 lines | 0 lines |  |
| inv-0005 | clean_pdf |  |  | supplier_name | Quorvan Steel Works | (empty) |  |
| inv-0005 | clean_pdf |  |  | supplier_address | Plot 88, Sector 26-B, Industrial Area, Quetta | (empty) |  |
| inv-0005 | clean_pdf |  |  | supplier_ntn | 3225417-4 | (empty) |  |
| inv-0005 | clean_pdf |  |  | supplier_strn | 1741287477252 | (empty) |  |
| inv-0005 | clean_pdf |  |  | invoice_number | INV-2026-00090 | (empty) |  |
| inv-0005 | clean_pdf |  |  | invoice_date | 2026-05-03 | (empty) |  |
| inv-0005 | clean_pdf |  |  | due_date | 2026-06-02 | (empty) |  |
| inv-0005 | clean_pdf |  |  | currency | PKR | (empty) |  |
| inv-0005 | clean_pdf |  |  | subtotal | 2001201.00 | (empty) |  |
| inv-0005 | clean_pdf |  |  | tax | 360216.18 | (empty) |  |
| inv-0005 | clean_pdf |  |  | total | 2361417.18 | (empty) |  |
| inv-0005 | clean_pdf |  |  | line_items | 11 lines | 0 lines |  |
| inv-0006 | clean_pdf |  |  | supplier_name | Delvane Supplies | (empty) |  |
| inv-0006 | clean_pdf |  |  | supplier_address | Office 16, 5th Floor, City Tower, Main Road, Multan | (empty) |  |
| inv-0006 | clean_pdf |  |  | supplier_ntn | 6916499-5 | (empty) |  |
| inv-0006 | clean_pdf |  |  | supplier_strn | 32-19-9993-981-37 | (empty) |  |
| inv-0006 | clean_pdf |  |  | invoice_number | DS-INV-0100 | (empty) |  |
| inv-0006 | clean_pdf |  |  | invoice_date | 2026-05-27 | (empty) |  |
| inv-0006 | clean_pdf |  |  | due_date | 2026-06-03 | (empty) |  |
| inv-0006 | clean_pdf |  |  | currency | PKR | (empty) |  |
| inv-0006 | clean_pdf |  |  | subtotal | 208725.00 | (empty) |  |
| inv-0006 | clean_pdf |  |  | tax | 33709.09 | (empty) |  |
| inv-0006 | clean_pdf |  |  | discount | 10436.25 | (empty) |  |
| inv-0006 | clean_pdf |  |  | total | 231997.84 | (empty) |  |
| inv-0006 | clean_pdf |  |  | line_items | 2 lines | 0 lines |  |
| inv-0007 | clean_pdf |  |  | supplier_name | Nolvik Traders | (empty) |  |
| inv-0007 | clean_pdf |  |  | supplier_address | Godown 3, Warehouse Lane 11, Rawalpindi | (empty) |  |
| inv-0007 | clean_pdf |  |  | supplier_ntn | 7054400-6 | (empty) |  |
| inv-0007 | clean_pdf |  |  | supplier_strn | 17-19-0952-567-55 | (empty) |  |
| inv-0007 | clean_pdf |  |  | invoice_number | INV-2025-00118 | (empty) |  |
| inv-0007 | clean_pdf |  |  | invoice_date | 2025-01-10 | (empty) |  |
| inv-0007 | clean_pdf |  |  | due_date | 2025-03-11 | (empty) |  |
| inv-0007 | clean_pdf |  |  | currency | PKR | (empty) |  |
| inv-0007 | clean_pdf |  |  | subtotal | 463340.00 | (empty) |  |
| inv-0007 | clean_pdf |  |  | tax | 83311.20 | (empty) |  |
| inv-0007 | clean_pdf |  |  | discount | 500.00 | (empty) |  |
| inv-0007 | clean_pdf |  |  | total | 546151.20 | (empty) |  |
