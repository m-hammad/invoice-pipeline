# Error analysis

4 wrong fields in 107 documents.

| Field | Wrong | in clean PDFs | in photos |
|---|---|---|---|
| supplier_ntn | 2 | 0 | 2 |
| supplier_strn | 2 | 0 | 2 |

## Examples (first 60)

| Doc | Kind | Photo | Edge cases | Field | Expected | Predicted | Failure |
|---|---|---|---|---|---|---|---|
| inv-0143 | photo | heavy |  | supplier_ntn | 2515585-0 | (empty) |  |
| inv-0143 | photo | heavy |  | supplier_strn | 32-20-7244-367-07 | (empty) |  |
| inv-0145 | photo | heavy |  | supplier_ntn | 2515585-0 | (empty) |  |
| inv-0145 | photo | heavy |  | supplier_strn | 32-20-7244-367-07 | (empty) |  |
