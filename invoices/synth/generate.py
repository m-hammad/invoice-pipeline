"""Generate the synthetic data set: documents, one ground-truth JSON per document, a manifest.

data/synthetic/
  docs/inv-0001.pdf | .jpg | .png    the documents
  truth/inv-0001.json                 ground truth (a DocumentRecord)
  manifest.csv                        one row per document (split, kind, layout, edge cases)
  dataset.json                        seed, size and a fingerprint of the ground truth
"""

from __future__ import annotations

import csv
import hashlib
import json
import shutil
from collections.abc import Callable
from pathlib import Path

from invoices.schema import DocumentRecord
from invoices.synth.photo import photo_document
from invoices.synth.render import render_pdf
from invoices.synth.sample import InvoiceSpec, sample_specs

GENERATOR_VERSION = "1.0"
EXTENSIONS = {"application/pdf": "pdf", "image/jpeg": "jpg", "image/png": "png"}


def build_document(spec: InvoiceSpec) -> tuple[bytes, str]:
    """The file for one spec: (bytes, media type)."""
    pdf = render_pdf(spec)
    if spec.kind == "clean_pdf":
        return pdf, "application/pdf"
    assert spec.photo_strength is not None
    return photo_document(pdf, spec.photo_strength, seed=spec.doc_id)


def page_count(data: bytes, media_type: str) -> int:
    if media_type != "application/pdf":
        return 1
    import pymupdf

    return pymupdf.open("pdf", data).page_count


def record_for(spec: InvoiceSpec, file: str, media_type: str, pages: int) -> DocumentRecord:
    return DocumentRecord(
        doc_id=spec.doc_id,
        split=spec.split,
        file=file,
        media_type=media_type,  # type: ignore[arg-type]
        kind=spec.kind,  # type: ignore[arg-type]
        layout=spec.layout,
        pages=pages,
        photo_strength=spec.photo_strength,  # type: ignore[arg-type]
        edge_cases=list(spec.edge_cases),
        duplicate_of=spec.duplicate_of,
        invoice=spec.invoice,
    )


def fingerprint(records: list[DocumentRecord]) -> str:
    """A short hash of the ground truth: two data sets with the same fingerprint have the same
    answers, whatever machine rendered them."""
    digest = hashlib.sha256()
    for record in sorted(records, key=lambda r: r.doc_id):
        digest.update(record.model_dump_json().encode())
    return digest.hexdigest()[:12]


def generate_dataset(
    out_dir: Path,
    n: int,
    seed: int,
    dev_share: float,
    photo_share: float,
    progress: Callable[[int, int], None] | None = None,
) -> list[DocumentRecord]:
    """Write a fresh data set to `out_dir` (replacing what was there)."""
    if out_dir.exists():
        shutil.rmtree(out_dir)
    (out_dir / "docs").mkdir(parents=True)
    (out_dir / "truth").mkdir()
    specs = sample_specs(n, seed, dev_share, photo_share)
    records = []
    for i, spec in enumerate(specs, start=1):
        data, media_type = build_document(spec)
        file = f"docs/{spec.doc_id}.{EXTENSIONS[media_type]}"
        (out_dir / file).write_bytes(data)
        record = record_for(spec, file, media_type, page_count(data, media_type))
        (out_dir / "truth" / f"{spec.doc_id}.json").write_text(
            record.model_dump_json(indent=2), encoding="utf-8"
        )
        records.append(record)
        if progress:
            progress(i, len(specs))
    write_manifest(out_dir, records)
    info = {
        "generator_version": GENERATOR_VERSION,
        "seed": seed,
        "n_documents": n,
        "dev_share": dev_share,
        "photo_share": photo_share,
        "fingerprint": fingerprint(records),
    }
    (out_dir / "dataset.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
    return records


def write_manifest(out_dir: Path, records: list[DocumentRecord]) -> None:
    with (out_dir / "manifest.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "doc_id",
                "split",
                "file",
                "kind",
                "layout",
                "pages",
                "photo_strength",
                "edge_cases",
                "duplicate_of",
                "n_line_items",
                "currency",
            ]
        )
        for r in records:
            writer.writerow(
                [
                    r.doc_id,
                    r.split,
                    r.file,
                    r.kind,
                    r.layout,
                    r.pages,
                    r.photo_strength or "",
                    ";".join(r.edge_cases),
                    r.duplicate_of or "",
                    len(r.invoice.line_items),
                    r.invoice.currency,
                ]
            )


class DatasetMissingError(RuntimeError):
    pass


def load_records(dataset_dir: Path, split: str | None = None) -> list[DocumentRecord]:
    """Ground truth for a data set, sorted by document id; `split` filters ("all" = every one)."""
    truth_dir = dataset_dir / "truth"
    if not truth_dir.is_dir():
        raise DatasetMissingError(
            f"No data set in {dataset_dir}. Create it first: uv run invoices generate"
        )
    records = [
        DocumentRecord.model_validate_json(path.read_text(encoding="utf-8"))
        for path in sorted(truth_dir.glob("*.json"))
    ]
    if split and split != "all":
        records = [r for r in records if r.split == split]
    return records


def dataset_info(dataset_dir: Path) -> dict:
    path = dataset_dir / "dataset.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"fingerprint": fingerprint(load_records(dataset_dir))}
