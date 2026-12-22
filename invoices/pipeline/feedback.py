"""Turn reviewed documents into test cases: `invoices export-feedback`.

Every document a person approved becomes a test case whose ground truth is the reviewed
invoice; `corrections.csv` lists what was changed. Evaluate on them with (PowerShell)
    $env:DATASET_DIR = "data/feedback"
    uv run invoices evaluate --extractor claude --split feedback --final
The folder is git-ignored: uploaded invoices may contain personal data.
"""

from __future__ import annotations

import csv
import json
import shutil
from pathlib import Path

from sqlalchemy import select

from invoices.config import Settings
from invoices.db.models import APPROVED, Document
from invoices.db.session import session_scope
from invoices.documents import SourceDocument
from invoices.schema import DocumentRecord, Invoice
from invoices.synth.generate import fingerprint, write_manifest

EXTENSIONS = {"application/pdf": "pdf", "image/jpeg": "jpg", "image/png": "png"}


def export_feedback(settings: Settings, out_dir: Path) -> int:
    if out_dir.exists():
        shutil.rmtree(out_dir)
    (out_dir / "docs").mkdir(parents=True)
    (out_dir / "truth").mkdir()
    records: list[DocumentRecord] = []
    with (
        session_scope(settings.database_url) as session,
        (out_dir / "corrections.csv").open("w", newline="", encoding="utf-8") as handle,
    ):
        writer = csv.writer(handle)
        writer.writerow(["doc_id", "field", "old_value", "new_value", "corrected_at"])
        query = (
            select(Document)
            .where(Document.status == APPROVED, Document.reviewed_at.is_not(None))
            .order_by(Document.id)
        )
        for doc in session.scalars(query):
            doc_id = f"fb-{doc.id:05d}"
            file = f"docs/{doc_id}.{EXTENSIONS[doc.media_type]}"
            shutil.copyfile(doc.storage_path, out_dir / file)
            source = SourceDocument.from_path(out_dir / file, doc_id)
            record = DocumentRecord(
                doc_id=doc_id,
                split="feedback",
                file=file,
                media_type=doc.media_type,  # type: ignore[arg-type]
                kind="clean_pdf" if source.text_layer() else "photo",
                layout="uploaded",
                pages=source.page_count,
                edge_cases=["corrected"] if doc.corrections else [],
                invoice=Invoice.model_validate(doc.invoice),
            )
            (out_dir / "truth" / f"{doc_id}.json").write_text(
                record.model_dump_json(indent=2), encoding="utf-8"
            )
            records.append(record)
            for c in doc.corrections:
                writer.writerow(
                    [doc_id, c.field, c.old_value, c.new_value, c.created_at.isoformat()]
                )
    write_manifest(out_dir, records)
    (out_dir / "dataset.json").write_text(
        json.dumps(
            {
                "source": "documents approved in the review screen",
                "n_documents": len(records),
                "fingerprint": fingerprint(records),
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return len(records)
