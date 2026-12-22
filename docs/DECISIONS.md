# Decisions

Newest phases last. Each entry: the decision, why, and the alternatives rejected.

## Phase 1: synthetic data and the yardstick

### PyMuPDF's Story renderer instead of WeasyPrint
- **Why:** it lays out the same Jinja2 HTML/CSS templates, needs no GTK/Pango (WeasyPrint's
  native dependencies are awkward on Windows), and is the library already used to read PDFs.
- **Rejected:** WeasyPrint (native libraries), ReportLab (positions everything by hand),
  wkhtmltopdf (archived). **Cost:** Story has no CSS floats, so layouts use tables.

### Ground truth is what is printed
- Invoices with deliberate arithmetic errors keep their wrong totals as the truth. Extraction
  should report the document; noticing that it doesn't add up is the validation step's job.
- **Rejected:** "correct" totals as truth: that would reward a model for silently changing a
  supplier's document.

### How a field counts as right
- Names and addresses: equal after case, punctuation and spacing are removed. Tax IDs and
  invoice numbers: equal on letters and digits. Dates, currency, amounts (to the cent): equal.
  Tax and discount: empty means 0. Line items: one-to-one exact matches, in any order.
- A field is **scored** only when the truth or the prediction has a value. Otherwise an
  extractor that returns nothing would get credit for every correctly empty field, and the
  harness check "empty extractor = 0%" would fail.
- **Rejected:** fuzzy text scores (they hide real misreadings); counting empty-empty pairs.

### Fixed splits with a guard
- A seeded shuffle gives `dev` (60%) and `test` (40%); edge cases get quotas in both splits so
  each appears in each. `invoices evaluate --split test` refuses real extractors without
  `--final`.
- **Rejected:** random splits per run (results would move between runs); no guard (too easy to
  tune on test by accident).

### Harness self-check
- An oracle extractor (returns the ground truth) must score 100% and an empty one 0%
  (`reports/phase1/`). This catches scoring bugs before any model is involved.

## Phase 2: the Claude extractor

### `with_raw_response.parse` so stop_reason is checked first
- `messages.parse` validates the JSON inside the call, so a cut-off answer raises a validation
  error before `stop_reason` can be seen. The raw response gives the body first: refusal and
  max_tokens are handled, then the parsed model is read.
- **Rejected:** catching the validation error (it can't tell "cut off" from "wrong shape").

### Refusal fallbacks on, costed per attempt
- `fallbacks: "default"` (beta header `server-side-fallback-2026-07-01`) lets the API retry a
  refused request on the model Anthropic picks. Cost sums `usage.iterations` at each model's
  price from `config/prices.toml`. A model missing from that file is priced at the highest
  known rates, so cost is never under-reported.

### Recorded responses, keyed by file hash
- `--record` saves raw API bodies under `tests/fixtures/recordings/<sha256>.json`; the replay
  extractor feeds them through the same `interpret()` as live calls. Tests and CI never call
  a paid API. The CI fixture currently has hand-made **mock** responses (marked `mock`, zero
  usage) until real recordings are approved.

### Photos resized to a 1,568 px long edge
- Fewer image tokens and smaller uploads; invoice text stays readable at that size.

### Testing on a Claude plan through Claude Code (`claude-code`)
- **Decision:** a second Claude extractor runs each document through the Claude Code CLI
  (`claude -p`) on a Claude Pro plan, so the extraction can be tested without API
  credits. The Pro plan includes no API credits, so the SDK extractor can't run on it.
- **Same inputs as the API extractor:** model, effort, prompt (`claude/v1`), document blocks
  and JSON schema.
- **Reported separately, because it differs:** Claude Code returns the JSON through its own
  StructuredOutput tool rather than the API's structured outputs, adds some context of its
  own, and has no server-side refusal fallback. Its cost column is the API-equivalent from
  `config/prices.toml`; nothing is charged per call. Each call records how full the plan's
  5-hour and weekly windows were.
- **Safety:** it refuses to start unless `claude auth status` shows a claude.ai sign-in, and
  runs without API-key or parent-session variables, so it can't bill an API key (`--bare` is
  avoided because it reads only API keys). No tools, no MCP servers, no saved sessions, an
  empty working folder (no project CLAUDE.md in the prompt), prompt caching off.
- **Rejected:** typing results in by hand in a chat (not reproducible); paying for API calls
  just to test.

## Phase 3: validation, confidence and routing

### Confidence is a calibrated lookup table, not the model's opinion
- Signals: text source × "value found in the document text" × "checks on this field pass".
  Each pattern's share of right fields on dev, smoothed toward the group's accuracy, is the
  confidence. Anyone can read the table in `reports/phase3/calibration.md`.
- **Rejected:** the model's self-reported confidence (not calibrated, and the document could
  talk it up); a logistic regression (harder to explain, little data per field).

### Hard rules before thresholds
- Any failed check sends the invoice to review whatever the confidence; the threshold only
  decides among invoices that pass every check.

### Threshold chosen on dev for ≤ 1% field errors
- The lowest threshold (most automation) whose error rate among auto-approved dev invoices is
  ≤ 1% (scored fields, the stricter count). Test is measured once with that threshold, with a
  95% Wilson upper bound because the counts are small.

## Phase 4: the pipeline

### The ERP behind its own API, enforcing duplicates
- The pipeline posts bills over HTTP with a bearer token, as it would to a real ERP; the ERP
  refuses a second bill with the same supplier and invoice number (409).
- **Rejected:** writing ERP tables from the pipeline (no boundary; duplicates only caught in
  one place).

### RQ with retries only for temporary errors; the ERP post is its own job
- Rate limits, overloads and timeouts are retried (30 s, 2 min, 10 min); refusals and bad
  files fail at once with a reason. If the ERP is down, only the posting is retried, never the
  paid extraction.
- **Rejected:** Celery (more moving parts for one queue); retrying every exception.

### Uploads stored by hash, type from bytes
- Same bytes → same document (no second extraction). Files are named by SHA-256, so the
  user's file name never becomes a path. POSTs from other origins are refused.

### HTMX vendored, not from a CDN
- `htmx.min.js` 2.0.11 is served by the app (see `invoices/web/static/VENDORED.md`): works
  offline and no third party sees the review screen being used.

### Commit before the response is sent
- The database session is a FastAPI dependency with `scope="function"`, so it commits when the
  route returns, before the response goes out (checked in the installed FastAPI 0.168.3
  source). With the default scope the commit ran after the response: in the end-to-end run, a
  reviewer's redirected page could still show the old status, and a failed commit would have
  looked like success. Tests check the order for the approve route and the ERP's `POST /bills`.
- **Rejected:** calling `session.commit()` by hand in every route (easy to forget in a new one).

### Only documents waiting for a person can be approved
- The review screen accepts an approval only for `needs_review` or `failed` documents, and the
  worker doesn't apply its result to a document a reviewer handled while the model was
  working. Otherwise a slow extraction could overwrite a reviewer's approval.

## Phase 5: local model

### Tesseract text, then a small model on the CPU
- This machine has no NVIDIA GPU and 16 GB RAM, so the default is `qwen3.5:4b` (3.3 GB) with
  thinking off; `qwen3.5:2b` (2.7 GB) is the faster fallback. OCR uses page-segmentation
  mode 6 (keeps table rows on one line) after a projection-profile deskew.
- **Rejected:** a vision model reading the photo (much slower on a CPU); 7B+ models (too slow
  and too large for the free memory).

## Phase 6: CI and docs

### CI evaluates on a committed fixture with recorded responses
- 10 synthetic documents (1.2 MB) and their recordings are committed, so CI runs the whole
  evaluation path with no secrets and no cost.

### README numbers are generated
- `invoices readme-results` rebuilds the results section from `reports/**/metrics.json`;
  each row names its file. Hand-typed numbers can drift from the reports; generated ones can't.

### Not done (optional in the plan)
- Message Batches API (50% cheaper, hours of latency), the SROIE real-world check and
  two-pass agreement were left out; they were optional in the plan.
