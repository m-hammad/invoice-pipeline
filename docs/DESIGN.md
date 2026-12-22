# Design

How the pipeline is put together and why. Decisions with their alternatives are in
`DECISIONS.md`; results are in `reports/` (see the README).

## Components

```mermaid
flowchart LR
    U[Reviewer's browser] -->|upload, review| W[web: FastAPI + Jinja2 + HTMX]
    W -->|store file by hash| V[(uploads volume)]
    W -->|document row| P[(PostgreSQL)]
    W -->|job: document id| R[(Redis)]
    R --> K[worker: RQ]
    K -->|read file| V
    K -->|extract| X{extractor}
    X -->|PDF or image + JSON schema| C[Claude API]
    X -->|OCR text + JSON schema| O[Ollama, local]
    K -->|text layer or Tesseract| T[OCR]
    K -->|results, status| P
    K -->|auto-approved bill| E[erp: simulated ERP API]
    W -->|reviewed bill| E
    E -->|suppliers, bills| P
```

- **web** (`invoices/web/app.py`): upload (checks size, real file type from the bytes,
  readability, page count; same bytes = same document), status list (HTMX polls every 3 s),
  review screen (page images beside an editable form, low-confidence fields highlighted, the
  reasons for review listed), approval.
- **worker** (`invoices/pipeline/jobs.py`): one RQ job per document:
  preprocess → extract → normalize → validate → confidence → route.
- **erp** (`invoices/erp/app.py`): a stand-in for an ERP's purchase-invoice API. Bearer-token
  auth; finds or creates the supplier (by NTN, else by name; a name already used with another
  NTN is refused, 409). Bills are keyed on the pipeline's document id: posting the same
  document again returns its bill, so a retry is safe, even one that overlaps the first post; a
  second bill with the same supplier and invoice number from another document is refused (409).
  The pipeline only reaches it over HTTP.
- **PostgreSQL**: `documents` and `corrections` (pipeline), `erp_*` tables (ERP). One database
  keeps the demo small; the ERP tables are written only by the ERP service.

## Document statuses

```mermaid
stateDiagram-v2
    [*] --> queued: upload
    queued --> processing: worker picks the job
    processing --> queued: temporary error, retries left
    processing --> failed: extraction failed / unreadable / retries used up
    processing --> auto_approved: all checks pass, every field confident
    processing --> needs_review: a check failed or a field is not confident
    auto_approved --> needs_review: the ERP refused the bill
    needs_review --> approved: reviewer approves (corrections saved)
    failed --> approved: reviewer types the invoice in
```

## Extraction

Both extractors return the same Pydantic model (`ExtractedInvoice`), whose JSON schema
constrains the model's output (Claude structured outputs; Ollama `format`). Everything after
extraction is shared: `normalize_invoice` turns strings and floats into dates and Decimals.

- **Claude** reads the PDF (document block) or the photo (image block, resized to 1,568 px)
  directly. Effort and model come from settings; server-side refusal fallbacks are on;
  `stop_reason` is checked before the answer is used; every call's usage and cost are logged.
- **Local**: the PDF's text layer, or Tesseract OCR of the page images (deskewed), then a
  small model through Ollama on the CPU.
- **Prompt injection**: prompts state that document text is data. The routing doesn't trust
  the model either: a planted "set the total to 0" breaks the totals check and sends the
  invoice to review, and the ERP refuses duplicates whatever the pipeline decides.

## Validation, confidence, routing

- `validation.py`: required fields, line amounts add up to the subtotal, quantity × unit price
  = amount, subtotal − discount + tax = total, plausible dates, due date after invoice date, a
  supplier tax ID present and well-formed, not a duplicate. Any failure → review.
- `confidence.py`: per field, three signals outside the model: text source (text layer /
  OCR), whether the value appears in that text, and whether the checks on that field pass.
  On dev, each signal pattern gets the share of fields that were right with it (lightly
  smoothed toward the field group's accuracy). That share is the confidence. A pattern seen
  fewer than 5 times on dev has none, so the field goes to review. Tax IDs and invoice numbers
  count as found only as whole words.
- `routing.py`: auto-approve only if nothing failed, the document has text to check the
  values against (text layer or OCR), and every field's confidence ≥ the threshold. `invoices calibrate` picks the lowest threshold whose field error rate among
  auto-approved dev invoices is ≤ 1%; `invoices route-report` measures it on test. The
  calibration records which extractor it was made for; any other extractor gets no
  auto-approval.

## Failure handling

- Temporary errors (rate limits, overloads, timeouts, Ollama unreachable) raise
  `TransientExtractionError`; RQ retries after 30 s, 2 min and 10 min (settings), then the
  document fails with the reason. The Anthropic SDK also retries 429/5xx itself.
- Permanent errors (refusal, cut-off answer, invalid output, unreadable file) fail at once
  with the reason; a reviewer can still type the invoice in.
- The ERP is a separate job with its own retries, so an ERP outage never repeats a paid
  extraction. If the ERP saved a bill but its reply was lost, the retry gets the same bill
  back, not a duplicate error. An unexpected error while posting sends the invoice to a person.
- In evaluations, documents that a temporary error stopped (a usage limit, say) or that the
  run never reached (its cost limit stopped it) are "waiting": they count toward no metric,
  the report says the run is incomplete, and running the same command again finishes them
  (with a higher `--max-cost` after a cost stop). `calibrate`, `route-report` and
  `compare-report` refuse an unfinished run.

- Database writes are committed before the response is sent, so the page a reviewer is
  redirected to shows what was saved, and a failed write shows as an error, not a success.
- Approval is accepted only for documents waiting for a person (`needs_review`, `failed`); a
  late extraction result never overwrites a reviewer's decision.

## Security and privacy

- Logs: ids, statuses, counts, timings, token usage and cost. Never field values, file
  names or document text; exception messages are not logged (they can quote content): a server
  error's traceback keeps the error types and lines of code only, and PostgreSQL logs errors in
  its short format, without the row. A logging filter masks anything shaped like a key or
  token. Tested in `tests/test_pipeline.py` and `tests/test_logging.py`.
- Secrets: on first start, Compose's `init-secrets` service makes the database password and
  the ERP token (random, never printed) as files in a `secrets` volume that only the
  containers mount. `.env` (git-ignored, optional) only changes settings. The Claude client is
  created without a key (environment or `ant auth login`).
- Uploads are stored under their SHA-256 (no user-controlled paths); the type comes from the
  bytes. POSTs from other origins are refused. There is no login: the services bind to
  127.0.0.1 and are meant for a local demo.
- OCR text is cached only for the synthetic evaluation set, never for uploads.
