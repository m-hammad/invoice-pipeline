# data/

Everything in this folder except this file is git-ignored.

| Folder / file | What it is | How it gets here |
|---|---|---|
| `synthetic/` | The synthetic invoices: `docs/`, ground truth in `truth/`, `manifest.csv`, `dataset.json` | `uv run invoices generate` (about 2 minutes, 52 MB) |
| `uploads/` | Documents uploaded to the pipeline (a Docker volume in Compose) | the upload page or `POST /api/documents` |
| `feedback/` | Test cases made from reviewers' corrections | `uv run invoices export-feedback` |
| `ocr-cache/` | Cached Tesseract output, so repeated runs don't redo OCR | Phase 3 and 5 commands |
| `pipeline.db` | SQLite database for running the pipeline without Docker | `uv run invoices migrate` |
| `raw/` | Downloaded third-party data. Nothing in this project needs it yet. | by hand |

Never put real invoices with personal data here and then commit them: `.gitignore` keeps this
folder out of Git, and uploads are only kept for review.
